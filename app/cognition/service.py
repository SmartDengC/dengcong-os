from pathlib import Path
import hashlib
import re
import subprocess
import yaml
from pydantic import BaseModel, ConfigDict, Field

class SkillMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)

class SkillSection(BaseModel):
    heading: str
    content: str
    status: str = "legacy_unreviewed"

class SkillSnapshot(BaseModel):
    metadata: SkillMetadata
    sections: list[SkillSection]
    content_sha256: str
    git_commit: str | None = None
    matches_git_commit: bool = False

def load_skill(path: Path) -> SkillSnapshot:
    raw = path.read_bytes()
    content = raw.decode("utf-8")
    match = re.match(r"\A---\s*\n(.*?)\n---[ \t]*\r?\n(.*)\Z", content, re.S)
    if not match:
        raise ValueError("SKILL.md 缺少有效 YAML front matter")
    metadata = SkillMetadata.model_validate(yaml.safe_load(match[1]))
    sections = []
    heading, lines = "概述", []
    fence = None
    for line in match[2].splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            if fence is None:
                fence = marker[1][0]
            elif fence == marker[1][0]:
                fence = None
        if fence is None and line.startswith("## "):
            if "\n".join(lines).strip():
                sections.append(SkillSection(heading=heading, content="\n".join(lines).strip()))
            heading, lines = line[3:].strip(), []
        else:
            lines.append(line)
    if "\n".join(lines).strip():
        sections.append(SkillSection(heading=heading, content="\n".join(lines).strip()))
    if not sections:
        raise ValueError("SKILL.md 正文为空")
    commit, matches = None, False
    try:
        root = Path(subprocess.check_output(["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"], stderr=subprocess.DEVNULL, text=True).strip())
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True).strip()
        stored = subprocess.check_output(["git", "-C", str(root), "show", f"{commit}:{rel}"], stderr=subprocess.DEVNULL)
        matches = stored == raw
    except (OSError, subprocess.CalledProcessError, ValueError):
        pass
    return SkillSnapshot(metadata=metadata, sections=sections, content_sha256=hashlib.sha256(raw).hexdigest(), git_commit=commit, matches_git_commit=matches)

def search_sections(snapshot: SkillSnapshot, query: str, limit: int = 5) -> list[SkillSection]:
    if not query.strip() or not 1 <= limit <= 20:
        raise ValueError("查询不能为空，limit 必须在 1 到 20 之间")
    terms = set(query.casefold().split())
    def score(section: SkillSection) -> int:
        return sum(3 * section.heading.casefold().count(t) + section.content.casefold().count(t) for t in terms)
    return [s for s in sorted(snapshot.sections, key=score, reverse=True) if score(s)>0][:limit]
