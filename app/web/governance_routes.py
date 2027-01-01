"""V1.1 routes for feedback analysis and human governance."""
import asyncio
import os
from contextlib import ExitStack, asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID

from pydantic import StringConstraints
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Route

from app.cognition.publication import cognition_mode
from app.cognition.service import PublicationError
from app.cognition.store import PublicationStore
from app.evolution.service import checked_id, require_evolution
from app.evolution.store import EvolutionError
from app.web.analysis import STATUSES, WORKER_LOCK, AnalysisStore, run_analysis
from app.web.governance import GovernanceJournal, publication_plan, recovery_plan
from app.web.security import WebError, forbidden
from app.web.server import Body, body, domain_error, identifier, invalid, number, output, parameter

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class Analyse(Body):
    request_id: UUID
    authorize_model: bool = False
    reanalyze: bool = False


class VerifyGovernance(Body):
    token: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    action: Literal["review", "publish", "recover", "activate", "withdraw"]
    target: UUID | None = None
    digest: Digest | None = None


class Review(Body):
    request_id: UUID
    decision: Literal["approve", "reject"]
    reason: Reason
    digest: Digest
    baseline_version_id: UUID


class Confirm(Body):
    request_id: UUID
    reason: Reason
    digest: Digest
    confirmation_text: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    confirmation_token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]


def governance_routes(services, security):
    config = security.config
    jobs = set()
    worker = None

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal worker
        with ExitStack() as stack:
            if config.governance_hash is not None and os.getenv("DENGCONG_ENABLE_WEB_GOVERNANCE") == "1":
                try:
                    engine = services.engine_factory()
                    stack.enter_context(PublicationStore(engine).lock(
                        advisory_key=WORKER_LOCK, file_suffix="web-analysis-worker",
                    ))
                    analysis = AnalysisStore(engine)
                    await asyncio.to_thread(analysis.interrupt)
                    worker = analysis
                except (WebError, PublicationError, SQLAlchemyError, ValueError):
                    stack.close()
            try:
                yield
            finally:
                worker = None
                for task in jobs:
                    task.cancel()
                if jobs:
                    await asyncio.gather(*jobs, return_exceptions=True)

    async def feedback_index(request):
        status = parameter(request, "status", max_length=24, required=False)
        if status is not None and status not in STATUSES:
            raise invalid()
        search = parameter(request, "q", required=False)
        limit = number(request, "limit", 20, 1, 50)
        offset = number(request, "offset", 0, 0, 10000)
        return output(await asyncio.to_thread(
            lambda: AnalysisStore(services.engine_factory()).list_feedback(search, status, limit, offset),
        ))

    async def feedback_detail(request):
        key = checked_id(request.path_params["id"], "feedback ID")
        limit = number(request, "limit", 10, 1, 20)
        offset = number(request, "offset", 0, 0, 10000)

        def load():
            result = AnalysisStore(services.engine_factory()).detail(key, limit, offset)
            run_id = (result["feedback"]["details"] or {}).get("run_id")
            try:
                result["decision"] = services.get_run(run_id) if run_id else None
            except EvolutionError as error:
                if str(error) != "Decision run not found":
                    raise
                result["decision"] = None
            return result

        return output(await asyncio.to_thread(load))

    async def start_analysis(request):
        security.require_governance()
        data = await body(request, Analyse)
        if not data.authorize_model or os.getenv("DENGCONG_ENABLE_MODEL_CONTEXT") != "1":
            raise forbidden()
        require_evolution()
        if worker is None:
            await asyncio.to_thread(lambda: AnalysisStore(services.engine_factory()).check_schema())
            raise WebError(503, "analysis_unavailable", "分析执行器不可用，请检查迁移与服务配置。", retryable=True)
        analysis = worker
        attempt, created = await asyncio.to_thread(
            analysis.reserve, str(data.request_id), checked_id(request.path_params["id"], "feedback ID"), data.reanalyze,
        )
        if created:
            task = asyncio.create_task(run_analysis(analysis, services, attempt, config.analysis_hourly_calls))
            jobs.add(task)
            task.add_done_callback(jobs.discard)
        return output(attempt, 202 if attempt["status"] in ("queued", "running") else 200)

    async def analysis_detail(request):
        key = checked_id(request.path_params["id"], "feedback ID")
        attempt = identifier(request.path_params["attempt"])
        return output(await asyncio.to_thread(lambda: AnalysisStore(services.engine_factory()).get(key, attempt)))

    async def verify_governance(request):
        security.require_governance()
        value = await body(request, VerifyGovernance)
        if value.action != "review" and (value.target is None or value.digest is None):
            raise invalid()
        return output(security.verify_governance(
            request.state.session_key, value.token, value.action,
            str(value.target) if value.target else "", value.digest or "",
        ))

    async def review(request):
        security.require_governance()
        require_evolution()
        if cognition_mode() != "managed":
            raise forbidden()
        data = await body(request, Review)
        key = identifier(request.path_params["id"])
        payload = data.model_dump(mode="json", exclude={"request_id"})
        journal = await asyncio.to_thread(GovernanceJournal, services)
        request_id = str(data.request_id)
        previous = await asyncio.to_thread(journal.existing, request_id, "review", key, payload)
        if previous is not None:
            return output(previous)
        age = security.require_review(request.state.session_key)
        return output(await asyncio.to_thread(journal.review, request_id, key, payload, age))

    async def publication_preview(request):
        key = identifier(request.path_params["id"])
        offset = number(request, "offset", 0, 0, 2_000_000)
        expected = parameter(request, "digest", max_length=64, required=False)
        # The first page and later pages use the same immutable plan digest.
        return output(await asyncio.to_thread(
            lambda: publication_plan(services.publication_factory().preview(key), offset, expected),
        ))

    async def publications(_request):
        value = await asyncio.to_thread(lambda: services.publication_factory().doctor())
        return output({key: value[key] for key in (
            "status", "operation_id", "state", "error_code", "actual_git_commit", "expected_git_commit",
            "new_git_commit", "version_id", "version_number", "pending_version_id", "pending_git_commit",
        ) if key in value})

    async def transition_preview(request):
        security.require_governance()
        key = identifier(request.path_params["id"])
        action = "activate" if request.url.path.endswith("/activation-plan") else "withdraw"
        return output(await asyncio.to_thread(lambda: services.publication_factory().transition_plan(action, key)))

    async def recovery_preview(request):
        key = identifier(request.path_params["id"])
        return output(await asyncio.to_thread(lambda: recovery_plan(services.publication_factory().recovery_preview(key))))

    async def receipt(request):
        key = identifier(request.path_params["id"])
        return output(await asyncio.to_thread(lambda: GovernanceJournal(services).receipt(key)))

    async def write(request, action):
        security.require_governance()
        if cognition_mode() != "managed" or os.getenv("DENGCONG_ENABLE_PUBLICATION") != "1":
            raise forbidden()
        data = await body(request, Confirm)
        key = identifier(request.path_params["id"])
        request_id = str(data.request_id)
        payload = data.model_dump(mode="json", exclude={"request_id", "confirmation_token"})
        journal = await asyncio.to_thread(GovernanceJournal, services)
        if await asyncio.to_thread(journal.existing, request_id, action, key, payload) is not None:
            return output(await asyncio.to_thread(journal.receipt, request_id))

        service = await asyncio.to_thread(services.publication_factory)
        if action == "publish":
            plan = await asyncio.to_thread(service.preview, key)
            fingerprint, text = plan.fingerprint, f"发布待生效版本 v{plan.version_number}"
        elif action in ("activate", "withdraw"):
            plan = await asyncio.to_thread(service.transition_plan, action, key)
            fingerprint, text = plan["plan_digest"], plan["confirmation_text"]
        else:
            plan = await asyncio.to_thread(service.recovery_preview, key)
            if plan["recovery_action"] not in {"cancel", "finalize"}:
                raise WebError(409, "recovery_blocked", "无法安全执行该恢复计划。请查看诊断信息。")
            preview = recovery_plan(plan)
            fingerprint, text = preview["recovery_digest"], preview["confirmation_text"]
        if data.digest != fingerprint:
            raise WebError(409, "stale_plan", "操作计划已变化，请重新预览。")
        if data.confirmation_text != text:
            raise WebError(400, "invalid_confirmation", "请完整输入预览中的确认文本。")
        age = security.consume_confirmation(request.state.session_key, data.confirmation_token, action, key, fingerprint)

        def execute():
            if not journal.reserve(request_id, action, key, payload, age):
                return journal.receipt(request_id)
            try:
                if action == "publish":
                    service.execute(plan, data.reason)
                    result = service.publication_receipt(fingerprint)
                elif action in ("activate", "withdraw"):
                    result = service.transition(action, key, fingerprint, data.reason,
                                                request_id=request_id, actor="web_owner")
                else:
                    result = service.recover(key, plan, data.reason)
                    if result["state"] == "published_pending_activation":
                        version = {k: v for k, v in result.items() if k != "state"}
                        result = {**result, "version": version, "operation_id": key}
            except Exception as error:
                failure = domain_error(error)
                try:
                    observed = journal.receipt(request_id)
                except (PublicationError, SQLAlchemyError):
                    # Keep the authorized operation recoverable when its outcome cannot be verified.
                    raise failure from None
                if observed["state"] in {"prepared", "ref_updated", "recovery_required"}:
                    return {**observed, "state": "recovery_required"}
                if observed["state"] in {"finalized", "cancelled", "activated", "withdrawn", "published_pending_activation"}:
                    return journal.complete(request_id, observed["result"])
                journal.complete(request_id, {"state": "failed", "error_code": failure.code})
                raise failure from None
            return journal.complete(request_id, result)

        return output(await asyncio.to_thread(execute))

    async def publish(request):
        return await write(request, "publish")

    async def activate(request):
        return await write(request, "activate")

    async def withdraw(request):
        return await write(request, "withdraw")

    async def recover(request):
        return await write(request, "recover")

    routes = [Route("/api/v1" + path, endpoint, methods=[method]) for method, path, endpoint in (
        ("GET", "/feedback", feedback_index),
        ("GET", "/feedback/{id}", feedback_detail),
        ("POST", "/feedback/{id}/analyses", start_analysis),
        ("GET", "/feedback/{id}/analyses/{attempt}", analysis_detail),
        ("POST", "/auth/governance/verify", verify_governance),
        ("POST", "/cognition/proposals/{id}/review", review),
        ("GET", "/cognition/proposals/{id}/publication-plan", publication_preview),
        ("POST", "/cognition/proposals/{id}/publish", publish),
        ("GET", "/cognition/publications", publications),
        ("GET", "/cognition/versions/{id}/activation-plan", transition_preview),
        ("GET", "/cognition/versions/{id}/withdrawal-plan", transition_preview),
        ("POST", "/cognition/versions/{id}/activate", activate),
        ("POST", "/cognition/versions/{id}/withdraw", withdraw),
        ("GET", "/cognition/publications/{id}/recovery-plan", recovery_preview),
        ("POST", "/cognition/publications/{id}/recover", recover),
        ("GET", "/governance/operations/{id}", receipt),
    )]
    return routes, lifespan
