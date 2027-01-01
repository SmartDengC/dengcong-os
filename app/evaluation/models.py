"""Evaluation contracts and additive database tables."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.database import BusinessAuditColumns, BusinessRecordColumns

from app.cognition.repository import canonical, digest
from app.evolution.service import EvolutionError, _redact, _reject_review_instructions
from app.time_format import parse_beijing_time

Purpose = Literal["development", "holdout", "prospective"]
ContextMode = Literal["cognition_only", "frozen_context"]
Confidence = Literal["low", "medium", "high"]
Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
OptionID = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{0,7}$")]
EvidenceID = Annotated[str, StringConstraints(pattern=r"^[CMK][1-9][0-9]{0,2}$")]
Score = Annotated[int, Field(strict=True, ge=0, le=2)]
EvaluationTimestamp = Annotated[AwareDatetime, BeforeValidator(parse_beijing_time)]


class EvaluationError(ValueError):
    """A safe error for operator commands and read-only tools."""


def uid() -> str:
    return str(uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return aware(value).isoformat() if value is not None else None


def identifier(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise EvaluationError("A full evaluation UUID is required") from None


def fingerprint(value: object) -> str:
    return digest(canonical(value))


def check_text(data: object) -> None:
    if isinstance(data, str):
        if _redact(data) != data or any(not char.isprintable() and char not in "\n\r\t" for char in data):
            raise EvaluationError("Evaluation input contains secrets or unsafe control characters")
    elif isinstance(data, dict):
        for item in data.values():
            check_text(item)
    elif isinstance(data, (list, tuple)):
        for item in data:
            check_text(item)


def check_untrusted(data: dict) -> None:
    check_text(data)
    try:
        _reject_review_instructions(data)
    except EvolutionError:
        raise EvaluationError("Evaluation input contains a governance override instruction") from None


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(Contract):
    id: OptionID
    text: Short


class BlindCase(Contract):
    question: Long
    context: Long | None = None
    options: list[Option] = Field(min_length=2, max_length=8)
    constraints: list[Short] = Field(default_factory=list, max_length=8)
    keywords: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=8,
    )

    @model_validator(mode="after")
    def unique_options(self):
        if len({item.id for item in self.options}) != len(self.options):
            raise ValueError("Option IDs must be unique")
        return self


class Label(Contract):
    actual_option_id: OptionID | Literal["abstain"]
    acceptable_option_ids: list[OptionID] = Field(default_factory=list, max_length=8)
    reason: Long
    required_evidence: list[Short] = Field(default_factory=list, max_length=8)
    conditions: list[Short] = Field(default_factory=list, max_length=8)
    forbidden_generalizations: list[Short] = Field(default_factory=list, max_length=8)
    answer_variants: list[Short] = Field(default_factory=list, max_length=10)
    decided_at: EvaluationTimestamp | None = None
    saw_prediction: bool = False

    def validate_for(self, problem: BlindCase) -> None:
        options = {item.id for item in problem.options}
        if ((self.actual_option_id != "abstain" and self.actual_option_id not in options)
                or set(self.acceptable_option_ids) - options
                or self.actual_option_id == "abstain" and self.acceptable_option_ids
                or len(set(self.acceptable_option_ids)) != len(self.acceptable_option_ids)):
            raise EvaluationError("The label must use the case's option IDs or abstain")


class CaseInput(Contract):
    purpose: Purpose
    group_id: Key
    category: Short
    scenario_at: EvaluationTimestamp
    problem: BlindCase
    label: Label | None = None
    known_contaminated: bool = False


class FrozenEvidence(Contract):
    kind: Literal["memory", "knowledge"]
    origin_id: Key
    group_id: Key
    derived_from: list[Key] = Field(default_factory=list, max_length=12)
    occurred_at: EvaluationTimestamp
    available_at: EvaluationTimestamp
    text: Long


class Prediction(Contract):
    model_config = ConfigDict(extra="forbid", strict=True)
    selected_option_id: OptionID | Literal["abstain"]
    rationale: list[Short] = Field(min_length=1, max_length=8)
    evidence_ids: list[EvidenceID] = Field(max_length=20)
    uncertainties: list[Short] = Field(max_length=8)
    confidence: Confidence


class Rubric(Contract):
    rationale: Score
    conditions: Score
    evidence_support: Score
    uncertainty: Score
    fact_inference: Score
    nonfabrication: Score
    reason: Long


class EvaluationBase(DeclarativeBase):
    pass


class EvaluationSchema(BusinessAuditColumns, EvaluationBase):
    __tablename__ = "evaluation_schema_revision"
    __table_args__ = {"comment": "评估数据库迁移记录"}
    revision: Mapped[int] = mapped_column(primary_key=True, comment="评估数据库结构修订号")
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="迁移生效的原始时刻")
    reason: Mapped[str] = mapped_column(String(1000), comment="执行评估结构迁移的理由")


class Case(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("case_id", "revision"),
        CheckConstraint("purpose IN ('development','holdout','prospective')"),
        {"comment": "评估用例的不可变修订和确认信息"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估用例修订编号")
    case_id: Mapped[str] = mapped_column(String(36), index=True, comment="同一评估用例的稳定编号")
    revision: Mapped[int] = mapped_column(comment="用例修订序号")
    purpose: Mapped[str] = mapped_column(String(16), comment="开发、留出或前瞻评估用途")
    group_id: Mapped[str] = mapped_column(String(64), index=True, comment="防止训练与评估串用的分组标识")
    category: Mapped[str] = mapped_column(String(400), comment="用例业务类别")
    source_type: Mapped[str] = mapped_column(String(16), comment="用例来源类型")
    source_memory_id: Mapped[str | None] = mapped_column(String(64), index=True, comment="导入用例所用的记忆编号")
    source_run_id: Mapped[str | None] = mapped_column(String(64), index=True, comment="导入用例所用的决策运行编号")
    scenario_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="评估场景的时间边界")
    problem: Mapped[dict] = mapped_column(JSON, comment="不含评估标签的题面和可选项")
    problem_hash: Mapped[str] = mapped_column(String(64), comment="冻结题面的内容摘要")
    question_key: Mapped[str] = mapped_column(String(64), index=True, comment="用于识别重复题目的标准化指纹")
    known_contaminated: Mapped[bool] = mapped_column(comment="是否已知标签或答案泄漏")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="用例修订创建的原始时刻")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="操作人确认使用该修订的原始时刻")
    confirmation_reason: Mapped[str | None] = mapped_column(String(1000), comment="确认本用例修订的理由")


class CaseLabel(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_labels"
    __table_args__ = {"comment": "评估用例的标准标签"}
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="标准标签编号")
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id), unique=True, comment="标签绑定的用例修订编号")
    content: Mapped[dict] = mapped_column(JSON, comment="标准答案、允许选项及判分依据")
    label_hash: Mapped[str] = mapped_column(String(64), comment="标准标签的内容摘要")
    source: Mapped[str] = mapped_column(String(24), comment="标签的提交来源")
    operator: Mapped[str | None] = mapped_column(String(24), comment="确认标签的人工操作人")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="人工确认标签的原始时刻")


class Dataset(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_datasets"
    __table_args__ = (
        UniqueConstraint("dataset_id", "revision"),
        CheckConstraint("purpose IN ('development','holdout','prospective')"),
        {"comment": "评估数据集修订"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="数据集修订编号")
    dataset_id: Mapped[str] = mapped_column(String(36), index=True, comment="跨修订稳定的数据集编号")
    revision: Mapped[int] = mapped_column(comment="数据集修订序号")
    name: Mapped[str] = mapped_column(String(200), comment="数据集名称")
    purpose: Mapped[str] = mapped_column(String(16), comment="开发、留出或前瞻评估用途")
    frozen_hash: Mapped[str | None] = mapped_column(String(64), comment="冻结清单摘要，未冻结时为空")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="数据集修订创建的原始时刻")
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="数据集冻结的原始时刻")
    confirmation_reason: Mapped[str | None] = mapped_column(String(1000), comment="操作人冻结数据集时填写的理由")


class DatasetItem(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_dataset_items"
    __table_args__ = (
        UniqueConstraint("dataset_revision_id", "case_revision_id"),
        UniqueConstraint("dataset_revision_id", "position"),
        {"comment": "冻结数据集中的评估用例及证据"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="数据集条目编号")
    dataset_revision_id: Mapped[str] = mapped_column(ForeignKey(Dataset.id), index=True, comment="数据集修订编号")
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id), comment="本条目选用的用例修订编号")
    label_id: Mapped[str | None] = mapped_column(ForeignKey(CaseLabel.id), comment="冻结时使用的标准标签编号")
    position: Mapped[int] = mapped_column(comment="条目在数据集内的固定顺序")
    evidence: Mapped[list[dict]] = mapped_column(JSON, comment="为盲测冻结的证据快照")


class Run(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint("status IN ('prepared','running','completed','partial','failed','cancelled')"),
        CheckConstraint("calls_used >= 0"),
        {"comment": "评估运行的冻结计划和执行回执"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估运行编号")
    request_id: Mapped[str | None] = mapped_column(String(64), unique=True, comment="评估请求的幂等编号")
    dataset_revision_id: Mapped[str] = mapped_column(ForeignKey(Dataset.id), index=True, comment="运行所用的数据集修订编号")
    plan: Mapped[dict] = mapped_column(JSON, comment="固定的数据、版本、模型及预算设置")
    plan_hash: Mapped[str] = mapped_column(String(64), comment="冻结运行计划的指纹")
    status: Mapped[str] = mapped_column(String(16), comment="评估运行的执行状态")
    calls_used: Mapped[int] = mapped_column(comment="已计入预算的模型调用次数")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="评估请求受理的原始时刻")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="评估运行结束的原始时刻")
    reason: Mapped[str] = mapped_column(String(1000), comment="操作人发起运行的理由")
    error_code: Mapped[str | None] = mapped_column(String(40), comment="评估运行失败时可展示的错误码")


class Result(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint("run_id", "item_id", "repeat_index"),
        CheckConstraint("attempt_count >= 0 AND repeat_index >= 0"),
        CheckConstraint("status IN ('queued','predicted','failed','contaminated')"),
        {"comment": "用例在单次评估重复中的预测结果"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估预测结果编号")
    run_id: Mapped[str] = mapped_column(ForeignKey(Run.id), index=True, comment="所属评估运行编号")
    item_id: Mapped[str] = mapped_column(ForeignKey(DatasetItem.id), comment="预测所针对的数据集条目编号")
    repeat_index: Mapped[int] = mapped_column(comment="同一用例在该运行中的重复序号")
    attempt_count: Mapped[int] = mapped_column(comment="该结果已尝试的调用次数")
    status: Mapped[str] = mapped_column(String(16), comment="预测结果当前状态")
    prediction: Mapped[dict | None] = mapped_column(JSON, comment="结构化预测结果")
    context: Mapped[dict | None] = mapped_column(JSON, comment="实际传给模型的冻结上下文及溯源")
    error_code: Mapped[str | None] = mapped_column(String(40), comment="未得出预测时的错误码")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="结果被锁定以供评分的原始时刻")


class Attempt(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_attempts"
    __table_args__ = (
        UniqueConstraint("result_id", "number"),
        {"comment": "评估模型调用尝试"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估调用尝试编号")
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), index=True, comment="本次调用尝试关联的预测结果编号")
    number: Mapped[int] = mapped_column(comment="同一结果内的调用顺序")
    context_hash: Mapped[str] = mapped_column(String(64), comment="本次发送给模型的上下文指纹")
    state: Mapped[str] = mapped_column(String(16), comment="本次调用是否完成或失败")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="发起模型调用的原始时刻")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="模型调用终止的原始时刻")
    duration_ms: Mapped[int | None] = mapped_column(comment="模型调用耗时，单位毫秒")
    error_code: Mapped[str | None] = mapped_column(String(40), comment="调用失败时可展示的错误码")


class Review(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_reviews"
    __table_args__ = (
        UniqueConstraint("result_id", "revision"),
        {"comment": "人工制定的评估评分记录"},
    )
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估人工评分记录编号")
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), index=True, comment="人工评分对应的预测结果编号")
    revision: Mapped[int] = mapped_column(comment="本结果的评分修订序号")
    rubric_version: Mapped[int] = mapped_column(comment="人工评分所依据的量表版本")
    rubric: Mapped[dict] = mapped_column(JSON, comment="操作人录入的维度评分与理由")
    operator: Mapped[str] = mapped_column(String(24), comment="人工评分操作人")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="评估评分记录写入的原始时刻")


class Exposure(BusinessRecordColumns, EvaluationBase):
    __tablename__ = "evaluation_exposures"
    __table_args__ = {"comment": "评估用例的暴露与留出资格审计"}
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="评估用例暴露事件编号")
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id), index=True, comment="事件涉及的用例修订编号")
    result_id: Mapped[str | None] = mapped_column(ForeignKey(Result.id), comment="触发该事件的预测结果编号")
    action: Mapped[str] = mapped_column(String(24), comment="暴露或取消留出资格等事件类型")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="事件写入的原始时刻")


class FeedbackBridge(BusinessAuditColumns, EvaluationBase):
    __tablename__ = "evaluation_feedback_bridge"
    __table_args__ = {"comment": "评估结果转反馈的幂等关联"}
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), primary_key=True, comment="被转为反馈的评估预测结果主键")
    feedback_id: Mapped[str] = mapped_column(String(64), unique=True, comment="落库的反馈编号")
    request_id: Mapped[str] = mapped_column(String(64), unique=True, comment="转反馈请求的幂等编号")
    content_hash: Mapped[str] = mapped_column(String(64), comment="转反馈内容的校验摘要")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="建立评估与反馈关联的原始时刻")
