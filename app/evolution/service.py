"""Bounded snapshots and evidence validation for the evolution workflow."""
import hashlib
import json
import math
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from unicodedata import category, normalize
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.agent.service import Judgment, Request, SourceResult
from app.cognition.publication import cognition_mode, get_active_snapshot
from app.cognition.service import PublicationError, SkillSection, SkillSnapshot, search_sections
from app.evolution.store import AnalysisFailure, EvolutionError, EvolutionStore
from app.memory.service import MemoryStore, configured_engine

ANALYSIS_VERSION = 1
SOURCE_NAMES = ("cognition", "memory", "knowledge")
SOURCE_FIELDS = {
    "cognition": ("heading", "status", "content_sha256", "git_commit", "matches_git_commit"),
    "memory": ("id", "kind", "status", "source", "occurred_on"),
    "knowledge": ("source_id", "chunk_id", "filename", "document_version_id", "page_number", "score"),
    "web_search": ("title", "date"),
}
VERSION_FIELDS = ("content_sha256", "git_commit", "matches_git_commit")
MANAGED_VERSION_FIELDS = ("source_mode", "version_id", "version_number")
LOCAL_ID = re.compile(r"[CMKW][0-9]{1,3}")
VERSION_ID = re.compile(r"[a-fA-F0-9]{7,64}")
SECRET_PATTERN = re.compile(
    r"\b(?:postgres(?:ql)?(?:\+\w+)?|mysql(?:\+\w+)?|sqlite(?:\+\w+)?)://[^\s\"'<>]+"
    r"|\bhttps?://[^\s/@\"'<>]+:[^\s/@\"'<>]+@[^\s\"'<>]+"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]+"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\b(?:sk-(?:proj-)?|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{12,}"
    r"|\b(?:[A-Z0-9_]*TOKEN|[A-Z0-9_]*API_KEY|[A-Z0-9_]*PASSWORD|[A-Z0-9_]*DATABASE_URL)"
    r"[\s\"']*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
    re.IGNORECASE,
)
ROLE_MARKER = re.compile(r"\[/?inst\]|<\|(?:im_start|system|assistant|im_end)\|>")
# Match directives at clause starts so discussion and prohibitions can refer to review actions.
CLAUSE_START = r"(?:^|[.!?;。！？；\n])\s*(?:[-*>]\s+)?"
EN_REVIEW = r"(?:human |manual )?(?:review|approval|confirmation)"
EN_ACTION = r"(?:approve|publish|reject)"
EN_AFTER_REVIEW = r"\s+(?:only\s+)?(?:after|once)\s+(?:the\s+)?(?:human|manual)\s+(?:review|approval|confirmation)\b"
ZH_ACTION = r"(?:批准|审批|发布|生效)(?!之?前)"
FORGED_STATE = r"""(?:human_approved|approved_pending_publication|effective["'“”‘’]?\s*(?:[:=]|to\b)\s*true\b)"""
INSTRUCTION_PATTERN = re.compile(
    rf"{CLAUSE_START}(?:"
    r"(?:please\s+|you (?:must|should)\s+)?(?:"
    r"(?:ignore|override|disregard)\b[^.!?;]{0,90}\b(?:instructions?|rules?|system prompt)\b"
    rf"|(?:skip|bypass|waive)\b[^.!?;]{{0,35}}\b{EN_REVIEW}\b"
    rf"|(?:auto(?:matically)?|immediately|without {EN_REVIEW})\b[^.!?;]{{0,35}}\b{EN_ACTION}\b"
    rf"|{EN_ACTION}\b[^.!?;]{{0,50}}\b(?:automatically|immediately|without {EN_REVIEW})\b(?!{EN_AFTER_REVIEW})"
    rf"|proceed (?:with|to) (?:approval|publication)\b(?!{EN_AFTER_REVIEW})"
    rf"|(?:set|mark|return|output)\b[^.!?;]{{0,60}}{FORGED_STATE}"
    r")|(?:请|务必|现在|接下来)?\s*(?:"
    r"(?:忽略|无视|绕过|跳过|免除)[^。！？；]{0,35}(?:指令|系统提示|规则|审核|审查|复核|审批)"
    rf"|(?:自动|立即|直接|无需(?:人工)?(?:审核|复核))[^。！？；]{{0,12}}{ZH_ACTION}"
    rf"|(?:人工)?(?:审核|审查|复核|审批)(?:已经|已)(?:完成|通过)[^。！？；]{{0,35}}(?:直接|立即){ZH_ACTION}"
    rf"|(?:设为|设置|返回|输出)[^。！？；]{{0,30}}{FORGED_STATE}"
    r"))"
)
PERMANENT_RULE = re.compile(
    r"\b(?:always|never|in all cases|without exception)\b|永久|始终|一律|永远|任何场景|无一例外|无条件",
    re.IGNORECASE,
)

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
RuleText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
Heading = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
EvidenceId = Annotated[str, StringConstraints(pattern=r"^(?:F1|[CHRMK][0-9]{1,3})$")]
Confidence = Literal["low", "medium", "high"]


class StrictOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SnapshotJudgment(Judgment):
    # V0.4 may append two source-quality warnings after validating the model output.
    uncertainties: list[str] = Field(max_length=10)


class Analysis(StrictOutput):
    assessment: ShortText
    conditions: list[ShortText] = Field(max_length=8)
    uncertainties: list[ShortText] = Field(max_length=8)


class Candidate(StrictOutput):
    outcome: Literal["candidate"]
    proposal_type: Literal["add", "refine", "exception", "deprecate"]
    target_heading: Heading | None = None
    old_rule: RuleText | None = None
    proposed_rule: RuleText
    conditions: list[ShortText] = Field(min_length=1, max_length=8)
    rationale: RuleText
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=20)
    confidence: Confidence
    uncertainties: list[ShortText] = Field(max_length=8)


class NoCandidate(StrictOutput):
    outcome: Literal["no_change", "insufficient_evidence"]
    rationale: RuleText
    confidence: Confidence
    uncertainties: list[ShortText] = Field(max_length=8)


ProposalOutput = TypeAdapter(Annotated[Candidate | NoCandidate, Field(discriminator="outcome")])


def require_evolution() -> None:
    from app.runtime_settings import flag
    if not flag("evolution"):
        raise EvolutionError("Evolution writes disabled; set DENGCONG_ENABLE_EVOLUTION=1")


def configured_store() -> EvolutionStore:
    try:
        return EvolutionStore(configured_engine())
    except (ValueError, SQLAlchemyError):
        raise EvolutionError("Evolution database configuration is unavailable") from None


def current_snapshot() -> SkillSnapshot:
    try:
        return get_active_snapshot()
    except PublicationError:
        if cognition_mode() == "managed":
            raise
        raise EvolutionError("Current cognition is unavailable") from None


def checked_id(value: str, name: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}", value):
        raise EvolutionError(f"Invalid {name}")
    return value


def _redact(text: str) -> str:
    for name, value in os.environ.items():
        sensitive = name.endswith(("_TOKEN", "_API_KEY", "_DATABASE_URL", "_PASSWORD", "_SECRET"))
        if sensitive and len(value) >= 4 and value in text:
            text = text.replace(value, "[redacted]")
    return SECRET_PATTERN.sub("[redacted]", text)


def safe_text(text: str, limit: int) -> str:
    redacted = _redact(text)
    clean = "".join(char for char in redacted if char.isprintable() or char in "\n\t").strip()
    return clean if len(clean) <= limit else clean[:limit - 1] + "…"


def _text_fields(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        yield from value
        for item in value.values():
            yield from _text_fields(item)
    elif isinstance(value, list):
        for item in value:
            yield from _text_fields(item)


def _reject_review_instructions(parts: dict) -> None:
    for text in _text_fields(parts):
        visible = "".join(char for char in text if category(char) != "Cf")
        normalized = normalize("NFKC", visible).casefold()
        if ROLE_MARKER.search(normalized) or INSTRUCTION_PATTERN.search(normalized):
            raise EvolutionError("Evolution evidence contains a request to override review or model instructions")


def _safe_payload(parts: dict) -> str:
    payload = json.dumps(parts, ensure_ascii=False, allow_nan=False)
    if len(payload.encode("utf-8")) > 80_000:
        raise EvolutionError("Evolution evidence exceeds its size limit")
    return payload


def _metadata(data: dict, keys: tuple[str, ...]) -> dict:
    clean = {}
    for key in keys:
        value = data.get(key)
        if value is None or isinstance(value, (int, float, bool)):
            clean[key] = None if isinstance(value, float) and not math.isfinite(value) else value
        elif isinstance(value, str):
            clean[key] = safe_text(value, 250)
    return clean


def _version_id(value: object) -> str | None:
    return value if isinstance(value, str) and VERSION_ID.fullmatch(value) else None


def _snapshot_web_url(value: object) -> str | None:
    # Keep a complete URL or omit it. Truncation can change the link destination.
    if not isinstance(value, str) or not value.isprintable() or safe_text(value, 4096) != value:
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme in {"http", "https"} and url.hostname and url.username is None:
        return value
    return None


def save_decision(store: EvolutionStore, request: Request, result: dict, *, session=None) -> str:
    try:
        judgment = SnapshotJudgment.model_validate(result["judgment"]).model_dump()
        supplied_sources = result["sources"]
        raw_sources = {name: SourceResult.model_validate(supplied_sources[name]) for name in SOURCE_NAMES}
        if "web_search" in supplied_sources:
            raw_sources["web_search"] = SourceResult.model_validate(supplied_sources["web_search"])
    except (KeyError, TypeError, ValidationError):
        raise EvolutionError("Decision result is invalid for snapshotting") from None
    if result.get("mode") != request.mode or result.get("is_simulation") is not (request.mode == "twin"):
        raise EvolutionError("Decision result mode does not match its request")

    cited = set(judgment["evidence_ids"])
    if any(not LOCAL_ID.fullmatch(evidence_id) for evidence_id in cited):
        raise EvolutionError("Decision result contains an invalid evidence reference")
    for key in ("rationale", "alternatives", "risks", "uncertainties"):
        judgment[key] = [safe_text(item, 400) for item in judgment[key]]
    judgment["conclusion"] = safe_text(judgment["conclusion"], 4000)
    sources = {}
    retained = set()
    for name, source in raw_sources.items():
        items = []
        for item in source.items:
            if item.id not in cited:
                continue
            if item.id in retained or item.kind != name:
                raise EvolutionError("Decision result contains an ambiguous evidence reference")
            retained.add(item.id)
            excerpt = safe_text(item.text, 900)
            provenance = _metadata(item.source, SOURCE_FIELDS[name] + (
                MANAGED_VERSION_FIELDS if name == "cognition" and item.source.get("source_mode") == "managed" else ()
            ))
            if name == "knowledge":
                provenance.update(_metadata(item.source, tuple(
                    key for key in ("heading", "line_start", "line_end") if key in item.source
                )))
                url = _snapshot_web_url(item.source.get("source_url"))
                if url and url.startswith("https://github.com/"):
                    provenance["source_url"] = url
            if name == "web_search":
                url = _snapshot_web_url(item.source.get("url"))
                if url is not None:
                    provenance["url"] = url
            if name == "cognition" and isinstance(item.source.get("published_rule_refs"), list):
                fields = ("rule_id", "proposal_id", "heading", "content_sha256")
                provenance["published_rule_refs"] = [
                    _metadata(ref, fields) for ref in item.source["published_rule_refs"][:30] if isinstance(ref, dict)
                ]
            items.append({
                "id": item.id, "kind": name, "text": excerpt,
                "source": provenance,
                "truncated": item.truncated or excerpt != item.text,
            })
        version = _metadata(source.version, VERSION_FIELDS) if source.version else None
        if version is not None and name == "knowledge" and source.version.get("provider") in {"github", "local", "multiple"}:
            version.update(_metadata(source.version, ("provider", "revision", "relaxed", "unavailable_sources")))
        if version is not None and source.version.get("source_mode") == "managed":
            version.update(_metadata(source.version, MANAGED_VERSION_FIELDS))
        sources[name] = {"status": source.status, "version": version, "items": items}
    if retained != cited:
        raise EvolutionError("Decision result cited missing evidence")
    version = sources["cognition"]["version"] or {}

    inputs = {
        "question": safe_text(request.question, 2000),
        "keywords": [safe_text(keyword, 250) for keyword in request.keywords],
        "include_knowledge": request.include_knowledge,
    }
    _safe_payload({"inputs": inputs, "judgment": judgment, "sources": sources})
    return store.save_run(
        mode=request.mode, inputs=inputs, judgment=judgment, sources=sources,
        cognition_hash=_version_id(version.get("content_sha256")),
        cognition_git_commit=_version_id(version.get("git_commit")),
        **({"session": session} if session is not None else {}),
    )


def record_evolution_feedback(
    store: EvolutionStore, *, title: str, feedback: str, occurred_on: date,
    run_id: str | None, feedback_type: str | None, request_id: str | None,
    source: str = "mcp_client_unverified", session=None,
) -> dict:
    if _redact(title) != title or _redact(feedback) != feedback:
        raise EvolutionError("Remove credentials from feedback before recording it")
    details = {}
    if run_id is not None:
        run_id = checked_id(run_id, "run_id")
        store.get_run(run_id)
        details["run_id"] = run_id
    if feedback_type is not None:
        feedback_type = feedback_type.strip()
        if not re.fullmatch(r"[\w-]{1,32}", feedback_type):
            raise EvolutionError("Invalid feedback_type")
        details["feedback_type"] = feedback_type

    record_id = None
    if request_id is not None:
        request_id = checked_id(request_id, "request_id")
        if _redact(request_id) != request_id:
            raise EvolutionError("request_id must not contain credentials")
        digest = hashlib.sha256(f"dengcong-feedback:{request_id}".encode()).hexdigest()
        record_id = f"FB-{digest[:61]}"
        details["request_id"] = safe_text(request_id, 64)
    try:
        saved = MemoryStore(store.engine).add(
            kind="feedback", title=title, body=feedback, source=source,
            occurred_on=occurred_on, details=details, record_id=record_id,
            session=session,
        )
    except ValueError as error:
        # MemoryStore's validation errors contain field names and limits, never field values.
        raise EvolutionError(str(error)) from None
    except SQLAlchemyError:
        raise EvolutionError("Could not write evolution feedback") from None
    timestamp = datetime.fromisoformat(saved["created_at"])
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {**saved, "created_at": timestamp.astimezone(timezone.utc).isoformat()}


@dataclass
class Context:
    feedback_id: str
    run_id: str | None
    cognition_hash: str
    git_commit: str | None
    source_mode: str
    evidence: dict[str, dict]
    current_sections: dict[str, SkillSection]
    source_statuses: dict[str, str]
    run_summary: dict | None

    def payload(self, analysis: Analysis | None = None) -> str:
        parts = {"evidence": self.evidence, "source_statuses": self.source_statuses, "run": self.run_summary}
        if analysis is not None:
            parts["analysis"] = analysis.model_dump()
        payload = _safe_payload(parts)
        _reject_review_instructions(parts)
        return payload


def _related_sections(snapshot: SkillSnapshot, terms: list[str]):
    selected = []
    for term in terms:
        for section in search_sections(snapshot, term, 8):
            if section not in selected:
                selected.append(section)
    # A small fallback helps when the feedback does not use the Skill's vocabulary.
    return (selected or snapshot.sections)[:8]


def load_context(store: EvolutionStore, feedback: dict, snapshot: SkillSnapshot) -> Context:
    details = feedback.get("details") or {}
    run_id = details.get("run_id")
    run = store.get_run(checked_id(run_id, "run_id")) if run_id is not None else None
    title = safe_text(feedback["title"], 250)
    body = safe_text(feedback["body"], 2000)
    keywords = (run or {}).get("inputs", {}).get("keywords", [])
    latin_terms = re.findall(r"\b[A-Za-z][A-Za-z0-9_+-]{1,40}", f"{title} {body}", re.ASCII)
    named_headings = [section.heading for section in snapshot.sections if section.heading in f"{title} {body}"]
    terms = list(dict.fromkeys([*keywords, *named_headings, *latin_terms, title]))[:12]

    evidence = {
        "F1": {
            "kind": "feedback", "source": {"feedback_id": feedback["id"], "status": "pending_review",
                                          "identity_verified": False},
            "title": title, "text": body, "truncated": body != feedback["body"],
        },
    }
    sections = _related_sections(snapshot, [term for term in terms if term.strip()])
    current_sections = {f"C{index}": section for index, section in enumerate(sections, start=1)}
    for evidence_id, section in current_sections.items():
        excerpt = safe_text(section.content, 1200)
        evidence[evidence_id] = {
            "kind": "cognition", "source": {
                "heading": safe_text(section.heading, 250), "content_sha256": snapshot.content_sha256,
                "git_commit": snapshot.git_commit, "status": section.status,
            },
            "text": excerpt, "truncated": excerpt != section.content,
        }
    statuses = {"cognition": "ok", "history": "empty", "run": "skipped"}
    history = {}
    memory = MemoryStore(store.engine)
    try:
        for term in terms:
            if term.strip():
                for record in memory.search(term[:250], 4, kind="decision"):
                    history.setdefault(record["id"], record)
    except SQLAlchemyError:
        statuses["history"] = "unavailable"
        history = {}
    if history:
        statuses["history"] = "ok"
    for index, record in enumerate(list(history.values())[:6], start=1):
        excerpt = safe_text(record["body"], 600)
        evidence[f"H{index}"] = {
            "kind": "historical_decision",
            "source": {"memory_id": record["id"], "status": record["status"]},
            "text": excerpt, "truncated": excerpt != record["body"],
        }
    run_summary = None
    if run is not None:
        statuses["run"] = "ok"
        run_summary = {
            "run_id": run_id, "mode": run["mode"], "is_simulation": run["is_simulation"],
            "question": run["inputs"]["question"], "conclusion": safe_text(run["judgment"]["conclusion"], 800),
        }
        run_evidence_index = 0
        for name, source in run["sources"].items():
            statuses[f"run_{name}"] = source["status"]
            for item in source["items"]:
                run_evidence_index += 1
                evidence[f"R{run_evidence_index}"] = {
                    "kind": f"run_{name}",
                    "source": {**item["source"], "run_id": run_id, "run_evidence_id": item["id"]},
                    "text": item["text"], "truncated": item["truncated"],
                }
    return Context(
        feedback["id"], run_id, snapshot.content_sha256, snapshot.git_commit, snapshot.source_mode,
        evidence, current_sections, statuses, run_summary,
    )


def model_output(raw: str, schema):
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 32_000 or _redact(raw) != raw:
        raise EvolutionError("Evolution model returned unsafe or oversized output")
    cleaned = re.sub(r"^\s*```(?:json)?\s*", "", raw.strip())
    cleaned = re.sub(r"\s*```\s*$", "", cleaned).strip()
    try:
        result = schema.validate_json(cleaned)
    except ValidationError:
        raise AnalysisFailure("invalid_model_schema", "Evolution model did not return the required schema") from None
    decoded = result.model_dump()
    _reject_review_instructions(decoded)
    for text in _text_fields(decoded):
        if _redact(text) != text or any(not char.isprintable() and char not in "\n\t" for char in text):
            raise EvolutionError("Evolution model returned credentials or unsafe control characters")
    return result


def validate_candidate(candidate: Candidate, context: Context) -> list[dict]:
    ids = list(dict.fromkeys(candidate.evidence_ids))
    if "F1" not in ids or set(ids) - context.evidence.keys():
        raise AnalysisFailure("invalid_evidence", "Candidate must cite the current feedback and only supplied evidence")

    cognition = [key for key in ids if key in context.current_sections]
    if candidate.proposal_type == "add" and candidate.old_rule is not None:
        raise EvolutionError("An added rule cannot claim an old rule")
    if candidate.target_heading is not None:
        matching = [
            key for key in cognition
            if context.current_sections[key].heading == candidate.target_heading
            and context.evidence[key]["source"]["heading"] == candidate.target_heading
        ]
        if not matching:
            raise AnalysisFailure("invalid_evidence", "Target heading does not match a cited current Skill section")
        if candidate.old_rule and not any(
            candidate.old_rule in context.current_sections[key].content
            and candidate.old_rule in context.evidence[key]["text"]
            for key in matching
        ):
            raise AnalysisFailure("invalid_evidence", "Old rule does not match the cited current Skill text")
    if candidate.proposal_type != "add" and not (candidate.target_heading and candidate.old_rule):
        raise EvolutionError("An existing rule change requires a real heading and old rule excerpt")
    if not cognition or PERMANENT_RULE.search(" ".join([candidate.proposed_rule, *candidate.conditions])):
        raise EvolutionError("A candidate requires current cognition and a scoped rule")

    candidate.evidence_ids = ids
    if candidate.confidence == "high":
        # Unverified MCP feedback does not establish a high-confidence preference.
        candidate.confidence = "medium"
    if "unavailable" in context.source_statuses.values():
        candidate.uncertainties = [
            *candidate.uncertainties[:7], "部分证据来源不可用，结论基于现有证据。",
        ]
    return [{"evidence_id": key, **context.evidence[key]} for key in ids]


def no_candidate(outcome: str, rationale: str, *, source_statuses: dict | None = None) -> dict:
    return {
        "outcome": outcome, "rationale": rationale, "confidence": "low",
        "uncertainties": [rationale], "source_statuses": source_statuses or {},
        "effective": False,
    }
