"""Local evolution records. The legacy memory table keeps its own initializer."""
from datetime import datetime
from typing import Literal

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.database import BusinessRecordColumns

from app.memory.service import Memory

ProposalStatus = Literal["pending_review", "approved_pending_publication", "rejected", "stale", "published"]
ReviewAction = Literal["approve", "reject"]


class EvolutionBase(DeclarativeBase):
    pass


class DecisionRun(BusinessRecordColumns, EvolutionBase):
    __tablename__ = "decision_runs"
    __table_args__ = (
        CheckConstraint("mode IN ('assistant', 'twin')"),
        {"comment": "保存的决策运行"},
    )

    id: Mapped[str] = mapped_column("ID", String(64), primary_key=True, comment="决策运行编号")
    mode: Mapped[str] = mapped_column(String(16), comment="辅助决策或数字分身模式")
    inputs: Mapped[dict] = mapped_column(JSON, comment="提交的问题、选项和检索设置")
    judgment: Mapped[dict] = mapped_column(JSON, comment="决策结论、理由和风险")
    sources: Mapped[dict] = mapped_column(JSON, comment="本次决策使用的证据快照")
    cognition_hash: Mapped[str | None] = mapped_column(String(64), comment="所用认知正文摘要")
    cognition_git_commit: Mapped[str | None] = mapped_column(String(64), comment="所用认知 Git 提交")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="决策运行写入的原始时刻")


class CognitionProposal(BusinessRecordColumns, EvolutionBase):
    __tablename__ = "cognition_proposals"
    __table_args__ = (
        UniqueConstraint("feedback_id", "base_cognition_hash", "analysis_version"),
        CheckConstraint("status IN ('pending_review', 'approved_pending_publication', 'rejected', 'stale')"),
        {"comment": "反馈生成的认知候选规则"},
    )

    id: Mapped[str] = mapped_column("ID", String(64), primary_key=True, comment="候选规则编号")
    feedback_id: Mapped[str] = mapped_column(ForeignKey(Memory.id), comment="生成候选的反馈编号")
    run_id: Mapped[str | None] = mapped_column(ForeignKey(DecisionRun.id), comment="反馈关联的决策运行编号")
    content: Mapped[dict] = mapped_column(JSON, comment="候选规则、改动理由和适用条件")
    evidence_refs: Mapped[list[dict]] = mapped_column(JSON, comment="校验通过的证据引用")
    source_statuses: Mapped[dict] = mapped_column(JSON, comment="生成时各证据源的状态")
    base_cognition_hash: Mapped[str] = mapped_column(String(64), comment="分析基线认知正文摘要")
    base_git_commit: Mapped[str | None] = mapped_column(String(64), comment="分析基线 Git 提交")
    analysis_version: Mapped[int] = mapped_column(comment="同一反馈的分析版本")
    status: Mapped[str] = mapped_column(String(32), index=True, comment="由治理业务逻辑维护的候选状态")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="候选生成的原始时刻")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="适用的人工审核时刻")


class CognitionReviewEvent(BusinessRecordColumns, EvolutionBase):
    __tablename__ = "cognition_review_events"
    __table_args__ = {"comment": "候选规则人工审核事件"}

    id: Mapped[str] = mapped_column("ID", String(64), primary_key=True, comment="人工审核事件编号")
    proposal_id: Mapped[str] = mapped_column(ForeignKey(CognitionProposal.id), index=True, comment="受审核的候选规则编号")
    action: Mapped[str] = mapped_column(String(16), comment="人工审核决定，批准或拒绝")
    previous_status: Mapped[str] = mapped_column(String(32), comment="审核前的候选状态")
    new_status: Mapped[str] = mapped_column(String(32), comment="审核后的候选状态")
    reviewer: Mapped[str] = mapped_column(String(32), comment="已验证的人工审核入口")
    reason: Mapped[str] = mapped_column(String(1000), comment="本人填写的审核理由")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="审核事件的原始时刻")
