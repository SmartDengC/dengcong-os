"""Evaluation contracts and additive database tables."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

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


class EvaluationSchema(EvaluationBase):
    __tablename__ = "evaluation_schema_revision"
    revision: Mapped[int] = mapped_column(primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000))


class Case(EvaluationBase):
    __tablename__ = "evaluation_cases"
    __table_args__ = (UniqueConstraint("case_id", "revision"),
                      CheckConstraint("purpose IN ('development','holdout','prospective')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(36), index=True)
    revision: Mapped[int]
    purpose: Mapped[str] = mapped_column(String(16))
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(400))
    source_type: Mapped[str] = mapped_column(String(16))
    source_memory_id: Mapped[str | None] = mapped_column(String(64), index=True)
    source_run_id: Mapped[str | None] = mapped_column(String(64), index=True)
    scenario_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    problem: Mapped[dict] = mapped_column(JSON)
    problem_hash: Mapped[str] = mapped_column(String(64))
    question_key: Mapped[str] = mapped_column(String(64), index=True)
    known_contaminated: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmation_reason: Mapped[str | None] = mapped_column(String(1000))


class CaseLabel(EvaluationBase):
    __tablename__ = "evaluation_labels"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id), unique=True)
    content: Mapped[dict] = mapped_column(JSON)
    label_hash: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(24))
    operator: Mapped[str | None] = mapped_column(String(24))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Dataset(EvaluationBase):
    __tablename__ = "evaluation_datasets"
    __table_args__ = (UniqueConstraint("dataset_id", "revision"),
                      CheckConstraint("purpose IN ('development','holdout','prospective')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(36), index=True)
    revision: Mapped[int]
    name: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(16))
    frozen_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmation_reason: Mapped[str | None] = mapped_column(String(1000))


class DatasetItem(EvaluationBase):
    __tablename__ = "evaluation_dataset_items"
    __table_args__ = (UniqueConstraint("dataset_revision_id", "case_revision_id"),
                      UniqueConstraint("dataset_revision_id", "position"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_revision_id: Mapped[str] = mapped_column(ForeignKey(Dataset.id), index=True)
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id))
    label_id: Mapped[str | None] = mapped_column(ForeignKey(CaseLabel.id))
    position: Mapped[int]
    evidence: Mapped[list[dict]] = mapped_column(JSON)


class Run(EvaluationBase):
    __tablename__ = "evaluation_runs"
    __table_args__ = (
        CheckConstraint("status IN ('prepared','running','completed','partial','failed','cancelled')"),
        CheckConstraint("calls_used >= 0"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    dataset_revision_id: Mapped[str] = mapped_column(ForeignKey(Dataset.id), index=True)
    plan: Mapped[dict] = mapped_column(JSON)
    plan_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    calls_used: Mapped[int]
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(1000))
    error_code: Mapped[str | None] = mapped_column(String(40))


class Result(EvaluationBase):
    __tablename__ = "evaluation_results"
    __table_args__ = (UniqueConstraint("run_id", "item_id", "repeat_index"),
                      CheckConstraint("attempt_count >= 0 AND repeat_index >= 0"),
                      CheckConstraint("status IN ('queued','predicted','failed','contaminated')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(Run.id), index=True)
    item_id: Mapped[str] = mapped_column(ForeignKey(DatasetItem.id))
    repeat_index: Mapped[int]
    attempt_count: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    prediction: Mapped[dict | None] = mapped_column(JSON)
    context: Mapped[dict | None] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(40))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Attempt(EvaluationBase):
    __tablename__ = "evaluation_attempts"
    __table_args__ = (UniqueConstraint("result_id", "number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), index=True)
    number: Mapped[int]
    context_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    error_code: Mapped[str | None] = mapped_column(String(40))


class Review(EvaluationBase):
    __tablename__ = "evaluation_reviews"
    __table_args__ = (UniqueConstraint("result_id", "revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), index=True)
    revision: Mapped[int]
    rubric_version: Mapped[int]
    rubric: Mapped[dict] = mapped_column(JSON)
    operator: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Exposure(EvaluationBase):
    __tablename__ = "evaluation_exposures"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_revision_id: Mapped[str] = mapped_column(ForeignKey(Case.id), index=True)
    result_id: Mapped[str | None] = mapped_column(ForeignKey(Result.id))
    action: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeedbackBridge(EvaluationBase):
    __tablename__ = "evaluation_feedback_bridge"
    result_id: Mapped[str] = mapped_column(ForeignKey(Result.id), primary_key=True)
    feedback_id: Mapped[str] = mapped_column(String(64), unique=True)
    request_id: Mapped[str] = mapped_column(String(64), unique=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
