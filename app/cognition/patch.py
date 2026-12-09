"""Apply one reviewed literal edit inside one Markdown section."""
import difflib
import re
from uuid import NAMESPACE_URL, uuid5

from app.cognition.repository import MAX_RULE_REFS, MAX_SKILL_BYTES, RuleRef, Version, canonical, digest
from app.cognition.service import FENCE, PublicationError, parse_skill_bytes, skill_layout

STRUCTURAL_LINE = re.compile(r"^\s*(?:#{1,6}\s|---\s*$|~~~|\x60{3,}|>?\s*<!--)", re.M)
UNSAFE_TEXT = re.compile(r"<[!/?a-z][^>\n]*>|javascript\s*:|file\s*:|\.\.[/\\]|!\[[^\]]*\]\(", re.I)


def safe_rule(value: str) -> None:
    from app.evolution.service import EvolutionError, _redact, _reject_review_instructions

    if (not value.strip() or UNSAFE_TEXT.search(value) or STRUCTURAL_LINE.search(value)
            or _redact(value) != value
            or any(not char.isprintable() and char not in "\n\t" for char in value)):
        raise PublicationError("Candidate contains unsafe text or Markdown structure")
    try:
        _reject_review_instructions({"rule": value})
    except EvolutionError:
        raise PublicationError("Candidate contains a governance override instruction") from None


def _ordinary_text(body: bytes, start: int, end: int) -> bool:
    position = 0
    fence = None
    for line in body.splitlines(keepends=True):
        marker = FENCE.fullmatch(line.rstrip(b"\r\n"))
        if (marker or fence) and position < end and position + len(line) > start:
            return False
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        position += len(line)
    return True


def apply_rule(version: Version, *, proposal_id: str, candidate: dict) -> tuple[bytes, list[RuleRef]]:
    from app.evolution.service import EvolutionError, _redact, _reject_review_instructions

    if candidate.get("proposal_type") not in {"refine", "exception"}:
        raise PublicationError("Unsupported proposal type; submit a precisely located replacement")
    heading, old, new = (candidate.get(key) for key in ("target_heading", "old_rule", "proposed_rule"))
    if not all(isinstance(value, str) and value.strip() for value in (heading, old, new)):
        raise PublicationError("Conflict: a heading and exact old and new rule are required")
    if len(old) > 1200 or len(new) > 1200:
        raise PublicationError("Candidate rule exceeds the size limit")
    safe_rule(new)
    _, sections = skill_layout(version.raw)
    targets = [section for section in sections if section.heading == heading]
    if len(targets) != 1:
        raise PublicationError("Conflict: target heading is missing or ambiguous")
    target = targets[0]
    body = version.raw[target.start:target.end]
    plain = old.replace("\r\n", "\n").encode()
    variants = {plain, plain.replace(b"\n", b"\r\n")}
    matches = [(match.start(), len(variant)) for variant in variants
               for match in re.finditer(b"(?=" + re.escape(variant) + b")", body)]
    if len(matches) != 1:
        raise PublicationError("Conflict: old rule must appear exactly once in the target section")
    start, length = matches[0]
    if not _ordinary_text(body, start, start + length):
        raise PublicationError("Conflict: the old rule overlaps a code fence")
    line_end = body.find(b"\n", start)
    current = body[start:start + length]
    crlf = b"\r\n" in current or (line_end > 0 and body[line_end - 1:line_end] == b"\r")
    replacement = new.encode().replace(b"\n", b"\r\n") if crlf else new.encode()
    start += target.start
    end = start + length
    if replacement == version.raw[start:end]:
        raise PublicationError("Publication has no change")
    updated = version.raw[:start] + replacement + version.raw[end:]
    if len(updated) > MAX_SKILL_BYTES:
        raise PublicationError("Proposed Skill exceeds the managed size limit")
    containing_start = version.raw.rfind(b"\n", 0, start) + 1
    containing_end = version.raw.find(b"\n", end)
    containing_end = len(version.raw) if containing_end < 0 else containing_end
    old_lines = version.raw[containing_start:containing_end].decode()
    new_lines = updated[containing_start:containing_end + len(replacement) - length].decode()
    old_risks = UNSAFE_TEXT.findall(old_lines)
    if _redact(new_lines) != new_lines or any(risk not in old_risks for risk in UNSAFE_TEXT.findall(new_lines)):
        raise PublicationError("Candidate would introduce unsafe surrounding Markdown")
    try:
        _reject_review_instructions({"result": new_lines})
    except EvolutionError:
        raise PublicationError("Candidate would introduce a governance override instruction") from None
    before = parse_skill_bytes(version.raw)
    after = parse_skill_bytes(updated)
    if before.metadata != after.metadata or [part.heading for part in before.sections] != [
        part.heading for part in after.sections
    ]:
        raise PublicationError("Conflict: candidate changes the Skill structure")
    rule_id = uuid5(NAMESPACE_URL, canonical([heading, digest(version.raw[start:end])]).decode())
    delta = len(replacement) - length
    refs = []
    for ref in version.manifest.active_rule_refs:
        if ref.end <= start:
            refs.append(ref)
        elif ref.start >= end:
            refs.append(ref.model_copy(update={"start": ref.start + delta, "end": ref.end + delta}))
        elif ref.start == start and ref.end == end:
            rule_id = ref.rule_id
        else:
            raise PublicationError("Conflict: the edit overlaps a previously published rule")
    refs.append(RuleRef(rule_id=rule_id, proposal_id=proposal_id, heading=heading, start=start,
                        end=start + len(replacement), content_sha256=digest(replacement)))
    if len(refs) > MAX_RULE_REFS:
        raise PublicationError("Managed active rule reference limit exceeded")
    return updated, sorted(refs, key=lambda ref: ref.start)


def diff_text(before: bytes, after: bytes) -> str:
    lines = difflib.unified_diff(
        before.decode().splitlines(keepends=True), after.decode().splitlines(keepends=True),
        fromfile="current/SKILL.md", tofile="proposed/SKILL.md",
    )
    return "".join(line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n" for line in lines)


def terminal_text(value: str) -> str:
    return "".join(char if char.isprintable() or char == "\n" else f"\\u{ord(char):04x}" for char in value)
