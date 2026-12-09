"""Local evolution records. The legacy memory table keeps its own initializer."""
from datetime import datetime
from typing import Literal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.memory.service import Memory

ProposalStatus = Literal["pending_review", "approved_pending_publication", "rejected", "stale", "published"]
ReviewAction = Literal["approve", "reject"]


class EvolutionBase(DeclarativeBase):
    pass


class DecisionRun(EvolutionBase):
    __tablename__ = "decision_runs"
    __table_args__ = (CheckConstraint("mode IN ('assistant', 'twin')"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    inputs: Mapped[dict] = mapped_column(JSON)
    judgment: Mapped[dict] = mapped_column(JSON)
    sources: Mapped[dict] = mapped_column(JSON)
    cognition_hash: Mapped[str | None] = mapped_column(String(64))
    cognition_git_commit: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CognitionProposal(EvolutionBase):
    __tablename__ = "cognition_proposals"
    __table_args__ = (
        UniqueConstraint("feedback_id", "base_cognition_hash", "analysis_version"),
        CheckConstraint("status IN ('pending_review', 'approved_pending_publication', 'rejected', 'stale')"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    feedback_id: Mapped[str] = mapped_column(ForeignKey(Memory.id))
    run_id: Mapped[str | None] = mapped_column(ForeignKey(DecisionRun.id))
    content: Mapped[dict] = mapped_column(JSON)
    evidence_refs: Mapped[list[dict]] = mapped_column(JSON)
    source_statuses: Mapped[dict] = mapped_column(JSON)
    base_cognition_hash: Mapped[str] = mapped_column(String(64))
    base_git_commit: Mapped[str | None] = mapped_column(String(64))
    analysis_version: Mapped[int]
    status: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CognitionReviewEvent(EvolutionBase):
    __tablename__ = "cognition_review_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(ForeignKey(CognitionProposal.id), index=True)
    action: Mapped[str] = mapped_column(String(16))
    previous_status: Mapped[str] = mapped_column(String(32))
    new_status: Mapped[str] = mapped_column(String(32))
    reviewer: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
