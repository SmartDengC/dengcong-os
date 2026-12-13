import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class PublicationError(ValueError):
    """Safe, actionable publication or managed cognition error."""


class RecoveryRequired(PublicationError):
    """The managed Git version and publication ledger cannot be reconciled by a reader."""


class SnapshotChanged(PublicationError):
    """The active reference moved while it was being verified."""


class SkillMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)


class SkillSection(BaseModel):
    heading: str
    content: str
    status: str = "legacy_unreviewed"
    published_rule_refs: list[dict] | None = None


class SkillSnapshot(BaseModel):
    metadata: SkillMetadata
    sections: list[SkillSection]
    content_sha256: str
    git_commit: str | None = None
    matches_git_commit: bool = False
    source_mode: str = "legacy"
    version_id: str | None = None
    version_number: int | None = None

    def version_metadata(self) -> dict:
        fields = {"content_sha256", "git_commit", "matches_git_commit", "source_mode"}
        if self.source_mode == "managed":
            fields.update({"version_id", "version_number"})
        return self.model_dump(include=fields)


@dataclass(frozen=True)
class SectionSpan:
    heading: str
    start: int
    end: int


FRONT_MATTER = re.compile(rb"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?\n", re.S | re.M)
FENCE = re.compile(rb"^ {0,3}(\x60{3,}|~{3,})(.*)$")


def skill_layout(raw: bytes) -> tuple[SkillMetadata, list[SectionSpan]]:
    front = FRONT_MATTER.match(raw)
    if front is None:
        raise ValueError("SKILL.md 缺少有效 YAML front matter")
    metadata = SkillMetadata.model_validate(yaml.safe_load(front[1]))
    sections = []
    heading, start, offset = "概述", front.end(), front.end()
    fence = None
    for line in raw[front.end():].splitlines(keepends=True):
        content = line.rstrip(b"\r\n")
        marker = FENCE.fullmatch(content)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif fence is None and content.startswith(b"## "):
            sections.append(SectionSpan(heading, start, offset))
            heading = content[3:].decode().strip()
            start = offset + len(line)
        offset += len(line)
    sections.append(SectionSpan(heading, start, len(raw)))
    return metadata, sections


def parse_skill_bytes(raw: bytes) -> SkillSnapshot:
    # Decode the complete input once so invalid UTF-8 cannot hide in delimiters.
    raw.decode("utf-8")
    metadata, spans = skill_layout(raw)
    sections = [
        SkillSection(heading=span.heading, content="\n".join(raw[span.start:span.end].decode().splitlines()).strip())
        for span in spans if raw[span.start:span.end].strip()
    ]
    if not sections:
        raise ValueError("SKILL.md 正文为空")
    return SkillSnapshot(metadata=metadata, sections=sections, content_sha256=hashlib.sha256(raw).hexdigest())


def load_skill(path: Path) -> SkillSnapshot:
    raw = path.read_bytes()
    snapshot = parse_skill_bytes(raw)
    try:
        def git(*args: str) -> bytes:
            return subprocess.check_output(
                ["git", "-C", str(path.parent), *args], stderr=subprocess.DEVNULL, timeout=5,
            )
        root = Path(git("rev-parse", "--show-toplevel").decode().strip())
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        snapshot.git_commit = git("rev-parse", "HEAD").decode().strip()
        snapshot.matches_git_commit = git("show", f"{snapshot.git_commit}:{rel}") == raw
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return snapshot


def search_sections(snapshot: SkillSnapshot, query: str, limit: int = 5) -> list[SkillSection]:
    if not query.strip() or not 1 <= limit <= 20:
        raise ValueError("查询不能为空，limit 必须在 1 到 20 之间")
    terms = set(query.casefold().split())

    def score(section: SkillSection) -> int:
        return sum(3 * section.heading.casefold().count(term) + section.content.casefold().count(term) for term in terms)

    return [section for section in sorted(snapshot.sections, key=score, reverse=True) if score(section) > 0]
