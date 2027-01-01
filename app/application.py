"""Shared application services for the trusted STDIO adapter and local workbench."""
import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.engine import Engine

from app.agent import graph as agent_graph
from app.agent.service import ChatModel, Mode, Model, Request
from app.cognition.publication import PublicationService, cognition_mode, configured_service, get_active_snapshot
from app.cognition.service import PublicationError, SkillSnapshot, search_sections
from app.context.models import ContextRequest
from app.context.policy import ClientPolicy
from app.context.service import ContextService
from app.evaluation.runner import list_runs
from app.evaluation.scoring import compare, report
from app.evolution.graph import propose
from app.evolution.models import DecisionRun, ProposalStatus
from app.evolution.service import (
    checked_id, current_snapshot, record_evolution_feedback, require_evolution, save_decision,
)
from app.evolution.store import EvolutionError, EvolutionStore, _time
from app.knowledge.local import LocalKnowledgeProvider, configured_provider
from app.knowledge.provider import KnowledgeProvider
from app.memory.service import MemoryStore, configured_engine


@dataclass(frozen=True)
class Services:
    engine_factory: Callable[[], Engine] = configured_engine
    snapshot_loader: Callable[[], SkillSnapshot] = get_active_snapshot
    publication_factory: Callable[[], PublicationService] = configured_service
    model_factory: Callable[[], Model] = ChatModel.from_env
    knowledge_factory: Callable[[], KnowledgeProvider] = configured_provider
    decider: Callable[[Request, Model], Awaitable[dict]] | None = None
    evaluation_factory: object = None

    def evolution(self) -> EvolutionStore:
        return EvolutionStore(self.engine_factory())

    def _evaluation(self):
        if self.evaluation_factory is not None:
            return self.evaluation_factory()
        from app.evaluation.store import EvaluationStore
        return EvaluationStore(self.engine_factory())

    def get_profile(self) -> dict:
        snapshot = self.snapshot_loader()
        result = {
            "metadata": snapshot.metadata.model_dump(),
            "sections": [part.model_dump(exclude_none=True) for part in snapshot.sections if part.heading == "身份卡"],
            "content_sha256": snapshot.content_sha256,
        }
        if snapshot.source_mode == "managed":
            result["version"] = snapshot.version_metadata()
        return result

    def search_cognition(self, query: str, limit: int = 5) -> dict:
        snapshot = self.snapshot_loader()
        result = {
            "matches": [part.model_dump(exclude_none=True) for part in search_sections(snapshot, query, limit)],
            "content_sha256": snapshot.content_sha256,
        }
        if snapshot.source_mode == "managed":
            result["version"] = snapshot.version_metadata()
        return result

    def get_cognition_version(self) -> dict:
        return self.snapshot_loader().version_metadata()

    def _managed_context_snapshot(self):
        if cognition_mode() != "managed":
            raise PublicationError("Personal context requires managed cognition")
        return self.publication_factory().current().snapshot()

    def _context(self) -> ContextService:
        return ContextService(self._managed_context_snapshot, self.engine_factory, self.knowledge_factory)

    async def get_personal_context(self, request: ContextRequest, client: ClientPolicy) -> dict:
        return (await self._context().query(request, client)).model_dump(mode="json")

    async def get_managed_cognition_version(self, client: ClientPolicy) -> dict:
        return (await self._context().version(client)).model_dump(mode="json")

    def search_memory(self, query: str, limit: int = 5, *, kind: str | None = None) -> dict:
        return {"matches": MemoryStore(self.engine_factory()).search(query, limit, kind=kind)}

    def record_feedback(self, title: str, feedback: str, occurred_on: str, run_id: str | None = None,
                        feedback_type: str | None = None, request_id: str | None = None,
                        *, source: str = "mcp_client_unverified", session=None) -> dict:
        if os.environ.get("DENGCONG_ENABLE_FEEDBACK") != "1":
            raise ValueError("Feedback writes disabled; owner must enable them explicitly")
        if any(value is not None for value in (run_id, feedback_type, request_id)):
            require_evolution()
            try:
                feedback_date = date.fromisoformat(occurred_on)
            except ValueError:
                raise EvolutionError("occurred_on must be an ISO calendar date") from None
            return record_evolution_feedback(
                self.evolution(), title=title, feedback=feedback, occurred_on=feedback_date,
                run_id=run_id, feedback_type=feedback_type, request_id=request_id, source=source, session=session,
            )
        return MemoryStore(self.engine_factory()).add(kind="feedback", title=title, body=feedback, source=source,
                                                      occurred_on=date.fromisoformat(occurred_on))

    async def search_knowledge(self, query: str, top_k: int = 5, *, include_context: bool = False) -> dict:
        provider = await asyncio.to_thread(self.knowledge_factory)
        if isinstance(provider, LocalKnowledgeProvider):
            result = await provider.search_details(query, top_k, include_context=include_context)
            return {
                "provider": result.provider,
                "matches": [
                    {**chunk.model_dump(exclude_none=True), **result.context.get(chunk.chunk_id or "", {})}
                    for chunk in result.matches
                ],
                "relaxed": result.relaxed,
                "unavailable_sources": result.unavailable_sources,
                "revision": result.revision,
            }
        chunks = await provider.search(query, top_k)
        return {"provider": getattr(provider, "provider", "supermew"), "matches": [
            chunk.model_dump(exclude={"heading", "line_start", "line_end", "source_url"}) for chunk in chunks
        ]}

    async def predict(self, request: Request) -> dict:
        model = self.model_factory()
        if self.decider is not None:
            return await self.decider(request, model)
        return await agent_graph.decide(
            request, model, snapshot_loader=self.snapshot_loader,
            engine_factory=self.engine_factory, knowledge_factory=self.knowledge_factory,
        )

    async def decision(self, question: str, keywords: list[str] | None, include_knowledge: bool,
                       mode: Mode, save_run: bool = False) -> dict:
        if save_run:
            require_evolution()
        try:
            request = Request(question=question, mode=mode, keywords=keywords or [], include_knowledge=include_knowledge)
            result = await self.predict(request)
        except PublicationError:
            raise
        except (RuntimeError, ValueError):
            if not save_run:
                raise
            raise EvolutionError("Decision workflow or model unavailable") from None
        if not save_run:
            return result
        run_id = await asyncio.to_thread(save_decision, self.evolution(), request, result)
        return {**result, "run_id": run_id}

    def get_run(self, run_id: str) -> dict:
        return self.evolution().get_run(checked_id(run_id, "run_id"))

    def list_decision_runs(self, limit: int, offset: int) -> dict:
        if not 1 <= limit <= 50 or not 0 <= offset <= 10000:
            raise ValueError("Invalid decision history page")
        with self.evolution()._session() as session:
            rows = session.execute(
                select(DecisionRun.id, DecisionRun.mode, DecisionRun.created_at,
                       DecisionRun.cognition_hash, DecisionRun.cognition_git_commit)
                .order_by(DecisionRun.created_at.desc(), DecisionRun.id).offset(offset).limit(limit + 1),
            ).all()
        return {
            "runs": [{
                "run_id": row.id, "mode": row.mode, "created_at": _time(row.created_at),
                "cognition_hash": row.cognition_hash, "cognition_git_commit": row.cognition_git_commit,
            } for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit and offset + limit <= 10000 else None,
        }

    async def propose_cognition_update(self, feedback_id: str, *, reanalyze=False, repair=False,
                                       trace=None, save_candidate=None, model_wrapper=None) -> dict:
        require_evolution()
        try:
            model = self.model_factory()
        except ValueError:
            raise EvolutionError("Evolution model unavailable; check model configuration and authorization") from None
        if model_wrapper is not None:
            model = model_wrapper(model)
        snapshot_loader = self.snapshot_loader if repair else current_snapshot
        return await propose(feedback_id, self.evolution(), model, snapshot_loader, reanalyze=reanalyze,
                             repair=repair, trace=trace, save_candidate=save_candidate)

    def list_cognition_proposals(self, status: ProposalStatus | None = None, limit: int = 10) -> dict:
        return {"proposals": self.evolution().list_proposals(status, limit)}

    def get_cognition_proposal(self, proposal_id: str) -> dict:
        return self.evolution().get_proposal(checked_id(proposal_id, "proposal_id"))

    def list_cognition_versions(self, limit: int = 20) -> dict:
        return {"versions": self.publication_factory().versions(limit)}

    def get_cognition_version_detail(self, version_id) -> dict:
        return self.publication_factory().detail(str(version_id))

    def preview_cognition_publication(self, proposal_id: str) -> dict:
        return self.publication_factory().preview(checked_id(proposal_id, "proposal_id")).display(protocol=True)

    def list_evaluation_runs(self, limit: int = 20) -> dict:
        return {"runs": list_runs(self._evaluation(), limit)}

    def get_evaluation_report(self, run_id) -> dict:
        return report(self._evaluation(), str(run_id))

    def compare_evaluation_runs(self, run_a_id, run_b_id) -> dict:
        return compare(self._evaluation(), str(run_a_id), str(run_b_id))


# Look up bound factory methods at call time so CLI and existing integrations can inject providers.
services = Services(model_factory=lambda: ChatModel.from_env(), knowledge_factory=configured_provider)
