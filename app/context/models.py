from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.service import Evidence

Source = Literal["cognition", "memory", "knowledge"]
Status = Literal["ok", "empty", "skipped", "unauthorized", "unavailable", "recovery_required"]
Task = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
Keywords = Annotated[list[Keyword], Field(max_length=8)]
Purpose = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
Limit = Annotated[int, Field(ge=1, le=20, strict=True)]


class ContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    task: Task
    keywords: Keywords = Field(default_factory=list)
    purpose: Purpose | None = None
    include_memory: bool = False
    include_knowledge: bool = False
    include_full_evidence: bool = False
    limit: Limit = 5


class VersionInfo(BaseModel):
    version_id: str
    version_number: int
    git_commit: str
    content_sha256: str
    source_mode: Literal["managed"] = "managed"


class VersionResult(BaseModel):
    status: Literal["ok", "unavailable", "recovery_required"]
    version: VersionInfo | None = None


class EvidenceResult(BaseModel):
    status: Status
    items: list[Evidence] = Field(default_factory=list)


class ContextWarning(BaseModel):
    code: Literal["unauthorized", "unavailable", "recovery_required", "response_truncated"]
    source: Source | Literal["full_evidence"] | None = None


class ContextResult(BaseModel):
    version: VersionInfo | None = None
    sources: dict[Source, EvidenceResult]
    warnings: list[ContextWarning] = Field(default_factory=list)
