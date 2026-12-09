"""Explicit allowlisted local export. Never sends data or writes to a Git repository."""
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.cognition.publication import PublicationService
from app.cognition.repository import canonical, digest, safe_absolute
from app.cognition.service import PublicationError, parse_skill_bytes, skill_layout
from app.cognition.store import PublicationEvent, utc_now

PRIVATE = re.compile(
    r"https?://|mailto:|file:|(?:^|\s)[~/][^\s]+[/\\]|"
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"\b(?:\+?\d[\s()-]*){9,}\b|"
    r"\b(?:DEC-\d+|internal[- ]only|confidential|private key)\b|"
    r"(?:内部项目|内网地址|私有地址|私人反馈|审核理由|私有证据)|"
    r"<[!/?a-z][^>\n]*>|!\[[^\]]*\]\(",
    re.I | re.M,
)


@dataclass(frozen=True)
class ExportPlan:
    version_id: str
    git_commit: str
    source_sha256: str
    headings: tuple[str, ...]
    raw: bytes

    @property
    def fingerprint(self) -> str:
        return digest(canonical({
            "version": self.version_id, "commit": self.git_commit, "headings": self.headings,
            "source": self.source_sha256, "output": digest(self.raw),
        }))


def preview(service: PublicationService, headings: list[str], *, connection=None) -> ExportPlan:
    from app.evolution.service import _redact

    if not 1 <= len(headings) <= 30 or len(set(headings)) != len(headings) or any(
        not heading.strip() or len(heading) > 250 or any(not char.isprintable() for char in heading)
        for heading in headings
    ):
        raise PublicationError("Supply a nonempty list of unique, safe public headings")
    version = service.current(connection=connection)
    _, sections = skill_layout(version.raw)
    parts = [
        "---\nname: dengcong-public-skill\ndescription: Public cognition excerpts reviewed for export.\n---\n"
    ]
    for heading in headings:
        matches = [section for section in sections if section.heading == heading and
                   section.start < section.end and version.raw[section.start:section.end].strip()]
        if len(matches) != 1 or matches[0] == sections[0]:
            raise PublicationError("Export heading is unknown, ambiguous, or has no explicit section")
        section = matches[0]
        body = version.raw[section.start:section.end].decode().strip()
        content = f"## {heading}\n{body}\n"
        if PRIVATE.search(content) or _redact(content) != content or any(
            not char.isprintable() and char not in "\n\r\t" for char in content
        ):
            raise PublicationError("Export contains possible personal, internal, or secret data")
        parts.append(content)
    raw = "\n".join(parts).encode()
    parse_skill_bytes(raw)
    return ExportPlan(str(version.manifest.version_id), version.commit, version.manifest.content_sha256,
                      tuple(headings), raw)


def destination(service: PublicationService, stage: Path) -> Path:
    stage = safe_absolute(stage)
    if not stage.is_dir() or any((folder / ".git").exists() or (folder / ".git").is_symlink()
                                 for folder in (stage, *stage.parents)):
        raise PublicationError("Export requires an existing independent staging directory outside Git worktrees")
    repo = service.repo.path
    if stage == repo or repo in stage.parents or stage in repo.parents:
        raise PublicationError("Export destination overlaps the private cognition repository")
    if any((folder / "HEAD").is_file() and (folder / "objects").is_dir()
           for folder in (stage, *stage.parents)):
        raise PublicationError("Export destination is inside a bare Git repository")
    legacy = os.getenv("DENGCONG_SKILL_PATH")
    if legacy and (stage / "SKILL.md").resolve() == Path(legacy).expanduser().resolve():
        raise PublicationError("Export destination is the legacy Skill")
    return stage


def write_export(service: PublicationService, plan: ExportPlan, stage: Path, reason: str) -> dict:
    service._validate_reason(reason)
    stage = destination(service, stage)
    with service.store.lock() as connection:
        checked = preview(service, list(plan.headings), connection=connection)
        if checked.fingerprint != plan.fingerprint:
            raise PublicationError("Export plan changed after confirmation")
        directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in stage.parts[1:]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            temporary = f".dengcong-export-{uuid4()}"
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
            created = False
            inode = os.fstat(descriptor)
            try:
                with os.fdopen(descriptor, "wb") as file:
                    file.write(plan.raw)
                    file.flush()
                    os.fsync(file.fileno())
                with service.store.tx(connection) as session:
                    session.add(PublicationEvent(
                        id=str(uuid4()), version_id=plan.version_id, action="export",
                        actor="local_operator", reason=reason, export_sha256=digest(plan.raw), created_at=utc_now(),
                    ))
                    session.flush()
                    os.link(temporary, "SKILL.md", src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    created = True
                    os.fsync(directory)
            except BaseException:
                if created:
                    try:
                        current = os.stat("SKILL.md", dir_fd=directory, follow_symlinks=False)
                        if stat.S_ISREG(current.st_mode) and (current.st_dev, current.st_ino) == (inode.st_dev, inode.st_ino):
                            os.unlink("SKILL.md", dir_fd=directory)
                    except FileNotFoundError:
                        pass
                raise
            finally:
                os.unlink(temporary, dir_fd=directory)
        except OSError:
            raise PublicationError("Export could not be written safely; existing files are preserved") from None
        finally:
            os.close(directory)
    return {"version_id": plan.version_id, "source_sha256": plan.source_sha256,
            "export_sha256": digest(plan.raw), "exported": True}
