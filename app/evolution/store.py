"""Persistence for snapshots, proposals, and atomic review events."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, inspect, literal, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.evolution.models import (
    CognitionProposal, CognitionReviewEvent, DecisionRun, EvolutionBase, ProposalStatus, ReviewAction,
)
from app.memory.service import Memory, get_live_feedback, serialize as serialize_memory
from app.schema_migration import upgrade_business_tables, upgrade_legacy_feedback_table


class EvolutionError(ValueError):
    """A safe error suitable for the CLI or MCP transport."""


class AnalysisFailure(EvolutionError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


TRUSTED_REVIEWERS = ("local_cli", "web_owner")


def _time(value: datetime | None) -> str | None:
    if value is None:
        return None
    # SQLite returns naive datetimes even for timezone-aware columns.
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _proposal(row: CognitionProposal) -> dict:
    return {
        "outcome": "candidate", "proposal_id": row.id, "feedback_id": row.feedback_id,
        "run_id": row.run_id, "candidate": row.content, "status": row.status,
        "effective": False, "evidence_refs": row.evidence_refs, "source_statuses": row.source_statuses,
        "base_cognition_hash": row.base_cognition_hash, "base_git_commit": row.base_git_commit,
        "analysis_version": row.analysis_version, "created_at": _time(row.created_at),
        "reviewed_at": _time(row.reviewed_at),
    }


def _event(row: CognitionReviewEvent) -> dict:
    return {
        "event_id": row.id, "action": row.action, "previous_status": row.previous_status,
        "new_status": row.new_status, "reviewer": row.reviewer, "reason": row.reason,
        "created_at": _time(row.created_at),
    }


class EvolutionStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    def initialize(self) -> None:
        try:
            with self.engine.begin() as connection:
                tables = set(inspect(connection).get_table_names())
                if Memory.__tablename__ not in tables:
                    raise EvolutionError("Initialize the existing memory tables with app.memory.cli init first")
                if upgrade_legacy_feedback_table(connection, Memory.__table__):
                    upgrade_business_tables(connection, (Memory.__table__,))
                upgrade_business_tables(
                    connection, (table for table in EvolutionBase.metadata.sorted_tables if table.name in tables),
                    legacy_only=True,
                )
                EvolutionBase.metadata.create_all(connection)
        except SQLAlchemyError:
            raise EvolutionError("Evolution migration failed; check the selected database and permissions") from None

    @contextmanager
    def _session(self):
        try:
            with Session(self.engine) as session, session.begin():
                yield session
        except SQLAlchemyError:
            raise EvolutionError("Evolution database operation failed; check configuration and migration") from None

    def save_run(self, *, mode: str, inputs: dict, judgment: dict, sources: dict,
                 cognition_hash: str | None, cognition_git_commit: str | None, session: Session | None = None) -> str:
        run_id = str(uuid4())
        with (nullcontext(session) if session is not None else self._session()) as session:
            session.add(DecisionRun(
                id=run_id, mode=mode, inputs=inputs, judgment=judgment, sources=sources,
                cognition_hash=cognition_hash, cognition_git_commit=cognition_git_commit,
                created_at=datetime.now(timezone.utc),
            ))
        return run_id

    def get_run(self, run_id: str) -> dict:
        with self._session() as session:
            row = session.get(DecisionRun, run_id)
            if row is None:
                raise EvolutionError("Decision run not found")
            return {
                "run_id": row.id, "mode": row.mode, "is_simulation": row.mode == "twin",
                "inputs": row.inputs, "judgment": row.judgment, "sources": row.sources,
                "cognition_hash": row.cognition_hash, "cognition_git_commit": row.cognition_git_commit,
                "created_at": _time(row.created_at),
            }

    def get_feedback(self, feedback_id: str) -> dict:
        with self._session() as session:
            row = get_live_feedback(session, feedback_id)
            if row is None:
                raise EvolutionError("Feedback not found")
            return serialize_memory(row)

    @staticmethod
    def _for_baseline(feedback_id: str, cognition_hash: str, analysis_version: int):
        return select(CognitionProposal).where(
            CognitionProposal.feedback_id == feedback_id,
            CognitionProposal.base_cognition_hash == cognition_hash,
            CognitionProposal.analysis_version == analysis_version,
        )

    def find_proposal(self, feedback_id: str, cognition_hash: str, analysis_version: int) -> dict | None:
        with self._session() as session:
            row = session.scalar(self._for_baseline(feedback_id, cognition_hash, analysis_version))
            return _proposal(row) if row is not None else None

    def find_managed_proposal(self, feedback_id: str, cognition_hash: str, git_commit: str) -> dict | None:
        with self._session() as session:
            query = select(CognitionProposal).where(
                CognitionProposal.feedback_id == feedback_id, CognitionProposal.base_cognition_hash == cognition_hash,
                CognitionProposal.base_git_commit == git_commit,
            ).order_by(CognitionProposal.analysis_version.desc()).limit(1)
            row = session.scalar(query)
            return _proposal(row) if row is not None else None

    def next_analysis_version(self, feedback_id: str, cognition_hash: str) -> int:
        with self._session() as session:
            maximum = session.scalar(select(func.max(CognitionProposal.analysis_version)).where(
                CognitionProposal.feedback_id == feedback_id, CognitionProposal.base_cognition_hash == cognition_hash,
            ))
            return (maximum or 0) + 1

    def add_proposal(
        self, *, feedback_id: str, run_id: str | None, cognition_hash: str, git_commit: str | None,
        analysis_version: int, candidate: dict, evidence_refs: list[dict], source_statuses: dict,
    ) -> dict:
        query = self._for_baseline(feedback_id, cognition_hash, analysis_version)
        try:
            with Session(self.engine) as session, session.begin():
                return self.insert_proposal(
                    session, feedback_id=feedback_id, run_id=run_id, cognition_hash=cognition_hash,
                    git_commit=git_commit, analysis_version=analysis_version, candidate=candidate,
                    evidence_refs=evidence_refs, source_statuses=source_statuses,
                )
        except IntegrityError:
            # Read the winner using a new transaction after the failed insert rolls back.
            with self._session() as session:
                row = session.scalar(query)
                if row is None:
                    raise EvolutionError("Could not persist the proposal") from None
                if row.base_git_commit != git_commit:
                    raise EvolutionError("A different analysis took this revision; retry reanalysis") from None
                return _proposal(row)
        except SQLAlchemyError:
            raise EvolutionError("Could not persist the proposal") from None

    @staticmethod
    def insert_proposal(session, *, feedback_id, run_id, cognition_hash, git_commit,
                        analysis_version, candidate, evidence_refs, source_statuses):
        row = CognitionProposal(
            id=str(uuid4()), feedback_id=feedback_id, run_id=run_id,
            base_cognition_hash=cognition_hash, base_git_commit=git_commit,
            analysis_version=analysis_version, content=candidate, evidence_refs=evidence_refs,
            source_statuses=source_statuses, status="pending_review", created_at=datetime.now(timezone.utc),
        )
        session.add(row)
        session.flush()
        return _proposal(row)

    def list_proposals(self, status: ProposalStatus | None, limit: int) -> list[dict]:
        if not 1 <= limit <= 50:
            raise EvolutionError("limit must be between 1 and 50")
        with self._session() as session:
            published = self._published_expression(session)
            query = select(CognitionProposal, published)
            if status == "published":
                query = query.where(published)
            elif status is not None:
                query = query.where(CognitionProposal.status == status, ~published)
            query = query.order_by(CognitionProposal.created_at.desc(), CognitionProposal.id).limit(limit)
            rows = [(_proposal(row), bool(flag)) for row, flag in session.execute(query)]
        return self._serialize_statuses(rows)

    @staticmethod
    def _published_expression(session: Session):
        from app.cognition.store import CognitionVersion

        if session.bind.dialect.name == "postgresql":
            return CognitionProposal.status == "published"
        if inspect(session.connection()).has_table(CognitionVersion.__tablename__):
            return select(CognitionVersion.id).where(CognitionVersion.proposal_id == CognitionProposal.id).exists()
        return literal(False)

    @staticmethod
    def _serialize_statuses(rows) -> list[dict]:
        active_ids = None
        if any(published for _, published in rows):
            from app.cognition.publication import cognition_mode, configured_service
            from app.cognition.service import PublicationError

            try:
                if cognition_mode() == "managed":
                    manifest = configured_service().current().manifest
                    active_ids = {ref.proposal_id for ref in manifest.active_rule_refs}
                else:
                    active_ids = set()
            except PublicationError:
                pass
        results = []
        for result, published in rows:
            if published:
                effective = active_ids is not None and result["proposal_id"] in active_ids
                result.update(status="published", effective=effective,
                              effective_status="unknown" if active_ids is None else "active" if effective else "inactive")
            results.append(result)
        return results

    def get_proposal(self, proposal_id: str) -> dict:
        with self._session() as session:
            published = self._published_expression(session)
            item = session.execute(select(CognitionProposal, published).where(CognitionProposal.id == proposal_id)).first()
            if item is None:
                raise EvolutionError("Cognition proposal not found")
            events = select(CognitionReviewEvent).where(CognitionReviewEvent.proposal_id == proposal_id)
            events = events.order_by(CognitionReviewEvent.created_at, CognitionReviewEvent.id)
            history = [_event(event) for event in session.scalars(events)]
            view = (_proposal(item[0]), bool(item[1]))
        return {**self._serialize_statuses([view])[0], "review_events": history}

    def review(self, proposal_id: str, action: ReviewAction, reason: str,
               *, current_cognition_hash: str | None = None, current_git_commit: str | None = None,
               reviewed_digest: str | None = None, session: Session | None = None,
               web_owner: bool = False) -> dict:
        reason = reason.strip()
        if not 1 <= len(reason) <= 1000 or action not in ("approve", "reject"):
            raise EvolutionError("A valid review action and a reason of 1–1000 characters are required")
        if action == "approve" and not current_cognition_hash:
            raise EvolutionError("Current cognition is required for approval")
        with (nullcontext(session) if session is not None else self._session()) as session:
            row = session.get(CognitionProposal, proposal_id, with_for_update=True)
            if row is None:
                raise EvolutionError("Cognition proposal not found")
            if row.status != "pending_review":
                raise EvolutionError("Only pending proposals can be reviewed")
            if web_owner or current_git_commit is not None:
                from app.cognition.store import proposal_digest

                if reviewed_digest is None or reviewed_digest != proposal_digest(row):
                    raise EvolutionError("Proposal content changed after review; show it again")
            if web_owner and (
                not current_git_commit or current_git_commit != row.base_git_commit
                or current_cognition_hash != row.base_cognition_hash
            ):
                raise EvolutionError("Proposal baseline changed; reanalysis is required")
            if action == "reject":
                status, audit_action = "rejected", action
            elif (current_cognition_hash != row.base_cognition_hash
                  or (current_git_commit is not None and current_git_commit != row.base_git_commit)):
                status, audit_action = "stale", "mark_stale"
                reason = "Skill content changed since analysis. " + reason
            else:
                status, audit_action = "approved_pending_publication", action

            now = datetime.now(timezone.utc)
            changed = session.execute(
                update(CognitionProposal).where(
                    CognitionProposal.id == proposal_id, CognitionProposal.status == "pending_review",
                ).values(status=status, reviewed_at=now)
            )
            if changed.rowcount != 1:
                raise EvolutionError("Proposal has already been reviewed")
            event = CognitionReviewEvent(
                id=str(uuid4()), proposal_id=proposal_id, action=audit_action,
                previous_status="pending_review", new_status=status, reviewer="web_owner" if web_owner else "local_cli",
                reason=reason[:1000], created_at=now,
            )
            session.add(event)
            if status == "approved_pending_publication" and current_git_commit is not None:
                from app.cognition.store import ApprovalBinding, proposal_digest

                session.flush()
                session.add(ApprovalBinding(
                    review_event_id=event.id, proposal_digest=proposal_digest(row),
                    base_git_commit=current_git_commit, base_content_sha256=current_cognition_hash,
                ))
            result = _proposal(row)
            if web_owner:
                result["review_event_id"] = event.id
            return result
