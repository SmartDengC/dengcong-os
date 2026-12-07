"""Persistence for snapshots, proposals, and atomic review events."""
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import inspect, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.evolution.models import (
    CognitionProposal, CognitionReviewEvent, DecisionRun, EvolutionBase, ProposalStatus, ReviewAction,
)
from app.memory.service import Memory, serialize as serialize_memory


class EvolutionError(ValueError):
    """A safe error suitable for the CLI or MCP transport."""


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
            if not inspect(self.engine).has_table(Memory.__tablename__):
                raise EvolutionError("Initialize the existing memory tables with app.memory.cli init first")
            EvolutionBase.metadata.create_all(self.engine)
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
                 cognition_hash: str | None, cognition_git_commit: str | None) -> str:
        run_id = str(uuid4())
        with self._session() as session:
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
            row = session.get(Memory, feedback_id)
            if row is None or row.kind != "feedback":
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

    def add_proposal(
        self, *, feedback_id: str, run_id: str | None, cognition_hash: str, git_commit: str | None,
        analysis_version: int, candidate: dict, evidence_refs: list[dict], source_statuses: dict,
    ) -> dict:
        query = self._for_baseline(feedback_id, cognition_hash, analysis_version)
        try:
            with Session(self.engine) as session, session.begin():
                row = CognitionProposal(
                    id=str(uuid4()), feedback_id=feedback_id, run_id=run_id,
                    base_cognition_hash=cognition_hash, base_git_commit=git_commit,
                    analysis_version=analysis_version, content=candidate, evidence_refs=evidence_refs,
                    source_statuses=source_statuses, status="pending_review", created_at=datetime.now(timezone.utc),
                )
                session.add(row)
                session.flush()
                return _proposal(row)
        except IntegrityError:
            # Read the winner using a new transaction after the failed insert rolls back.
            with self._session() as session:
                row = session.scalar(query)
                if row is None:
                    raise EvolutionError("Could not persist the proposal") from None
                return _proposal(row)
        except SQLAlchemyError:
            raise EvolutionError("Could not persist the proposal") from None

    def list_proposals(self, status: ProposalStatus | None, limit: int) -> list[dict]:
        if not 1 <= limit <= 50:
            raise EvolutionError("limit must be between 1 and 50")
        query = select(CognitionProposal)
        if status is not None:
            query = query.where(CognitionProposal.status == status)
        query = query.order_by(CognitionProposal.created_at.desc(), CognitionProposal.id).limit(limit)
        with self._session() as session:
            return [_proposal(row) for row in session.scalars(query)]

    def get_proposal(self, proposal_id: str) -> dict:
        with self._session() as session:
            row = session.get(CognitionProposal, proposal_id)
            if row is None:
                raise EvolutionError("Cognition proposal not found")
            events = select(CognitionReviewEvent).where(CognitionReviewEvent.proposal_id == proposal_id)
            events = events.order_by(CognitionReviewEvent.created_at, CognitionReviewEvent.id)
            return {**_proposal(row), "review_events": [_event(event) for event in session.scalars(events)]}

    def review(self, proposal_id: str, action: ReviewAction, reason: str,
               *, current_cognition_hash: str | None = None) -> dict:
        reason = reason.strip()
        if not 1 <= len(reason) <= 1000 or action not in ("approve", "reject"):
            raise EvolutionError("A valid review action and a reason of 1–1000 characters are required")
        if action == "approve" and not current_cognition_hash:
            raise EvolutionError("Current cognition is required for approval")
        with self._session() as session:
            row = session.get(CognitionProposal, proposal_id)
            if row is None:
                raise EvolutionError("Cognition proposal not found")
            if row.status != "pending_review":
                raise EvolutionError("Only pending proposals can be reviewed")
            if action == "reject":
                status, audit_action = "rejected", action
            elif current_cognition_hash != row.base_cognition_hash:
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
            session.add(CognitionReviewEvent(
                id=str(uuid4()), proposal_id=proposal_id, action=audit_action,
                previous_status="pending_review", new_status=status, reviewer="local_cli",
                reason=reason[:1000], created_at=now,
            ))
            return _proposal(row)
