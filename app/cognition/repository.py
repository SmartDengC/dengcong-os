"""Validated objects in a dedicated bare Git repository."""
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache, partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.cognition.errors import PublicationUnavailable
from app.cognition.service import PublicationError, SkillSnapshot, parse_skill_bytes, skill_layout

ACTIVE_REF = "refs/heads/cognition-active"
OWNERSHIP = "dengcong-cognition-repository"
MAX_SKILL_BYTES = 524_288
MAX_RULE_REFS = 512
OID = re.compile(r"[0-9a-f]{40}")
Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Commit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class RuleRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rule_id: UUID
    proposal_id: str = Field(min_length=1, max_length=64)
    heading: str = Field(min_length=1, max_length=250)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    content_sha256: Hex


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    version_id: UUID
    version_number: int = Field(ge=1)
    operation_id: UUID
    operation_type: Literal["bootstrap", "publish", "rollback"]
    parent_version_id: UUID | None
    parent_git_commit: Commit | None
    content_sha256: Hex
    proposal_id: str | None
    proposal_digest: Hex | None
    review_event_id: str | None
    rollback_target_version_id: UUID | None
    active_rule_refs: list[RuleRef] = Field(max_length=MAX_RULE_REFS)
    created_at: datetime
    actor: Literal["local_operator"] = "local_operator"
    source_git_commit: Commit | None = None
    source_sha256: Hex | None = None


@dataclass(frozen=True)
class Version:
    commit: str
    manifest: Manifest
    raw: bytes
    manifest_hash: str

    def snapshot(self) -> SkillSnapshot:
        result = parse_skill_bytes(self.raw)
        result.source_mode = "managed"
        result.git_commit = self.commit
        result.matches_git_commit = True
        result.version_id = str(self.manifest.version_id)
        result.version_number = self.manifest.version_number
        for section in result.sections:
            refs = [ref.model_dump(mode="json", exclude={"start", "end"})
                    for ref in self.manifest.active_rule_refs if section.heading == ref.heading]
            if refs:
                section.published_rule_refs = refs
        return result


def safe_absolute(path: Path) -> Path:
    if not path.is_absolute() or ".." in path.parts:
        raise PublicationError("An absolute path without traversal is required")
    if any(component.is_symlink() for component in (path, *path.parents)):
        raise PublicationError("Symlinks are prohibited")
    return path


class GitRepository:
    def __init__(self, path: Path):
        self.path = safe_absolute(path)
        if not self.path.name or not self.path.parent.is_dir():
            raise PublicationError("A dedicated repository with an existing parent is required")
        if any((parent / ".git").exists() or (parent / ".git").is_symlink()
               or ((parent / "HEAD").is_file() and (parent / "objects").is_dir())
               for parent in self.path.parents):
            raise PublicationError("The private cognition repository must be outside other Git repositories")

    @staticmethod
    def _git(args: list[str], *, data: bytes | None = None, date: str | None = None,
             optional: bool = False) -> bytes | None:
        binary = shutil.which("git", path=os.defpath)
        if binary is None:
            raise PublicationError("Git is unavailable")
        env = {
            "PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
        }
        if date is not None:
            env.update(GIT_AUTHOR_NAME="DengCong OS", GIT_AUTHOR_EMAIL="local@dengcong.invalid",
                       GIT_COMMITTER_NAME="DengCong OS", GIT_COMMITTER_EMAIL="local@dengcong.invalid",
                       GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        try:
            completed = subprocess.run(
                [binary, "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgSign=false",
                 "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args],
                env=env, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise PublicationUnavailable("Git operation unavailable") from None
        if completed.returncode:
            if optional and completed.returncode == 1:
                return None
            raise PublicationError("Git operation failed; inspect repository consistency")
        return completed.stdout

    def git(self, *args: str, **kwargs) -> bytes | None:
        return self._git([f"--git-dir={self.path}", *args], **kwargs)

    def validate_path(self, *, permit_missing: bool = False) -> None:
        safe_absolute(self.path)
        if not self.path.exists():
            if permit_missing:
                return
            raise PublicationError("Managed cognition repository has not been initialized")
        marker = self.path / OWNERSHIP
        if not marker.is_file() or marker.is_symlink() or marker.stat().st_size != 15 or marker.read_bytes() != b"dengcong-os-v1\n":
            raise PublicationError("Repository is not a dedicated DengCong cognition repository")
        for relative in ("config", "HEAD", "objects", "objects/info", "objects/pack", "refs", "refs/heads", "packed-refs", ACTIVE_REF):
            if (self.path / relative).is_symlink():
                raise PublicationError("Managed repository contains a symlink")
        if (self.path / "objects/info/alternates").exists():
            raise PublicationError("Managed repository cannot use alternate object storage")
        if self.git("rev-parse", "--is-bare-repository") != b"true\n":
            raise PublicationError("Managed repository must be bare")
        refs = self.git("for-each-ref", "--format=%(refname)").decode().splitlines()
        if any(ref != ACTIVE_REF for ref in refs) or self.git("remote").strip():
            raise PublicationError("Managed repository contains unrelated refs or remotes")
        if self.git("symbolic-ref", "-q", ACTIVE_REF, optional=True) is not None:
            raise PublicationError("Managed active ref cannot be symbolic")

    def initialize(self) -> None:
        self.validate_path(permit_missing=True)
        if self.path.exists():
            return
        try:
            self.path.mkdir(mode=0o700)
            self._git(["init", "--bare", "--template=", "--object-format=sha1",
                       "--initial-branch=cognition-active", str(self.path)])
            with (self.path / OWNERSHIP).open("xb") as marker:
                marker.write(b"dengcong-os-v1\n")
        except OSError:
            raise PublicationError("Could not create the dedicated cognition repository") from None
        self.validate_path()

    def head(self, *, permit_missing: bool = False) -> str | None:
        self.validate_path(permit_missing=permit_missing)
        if not self.path.exists():
            return None
        raw = self.git("rev-parse", "--verify", "--quiet", ACTIVE_REF, optional=True)
        if raw is None:
            if (self.path / ACTIVE_REF).exists() or self.git("for-each-ref", "--format=%(refname)").strip():
                raise PublicationError("Managed active ref is invalid")
            return None
        oid = raw.decode("ascii").strip()
        if not OID.fullmatch(oid):
            raise PublicationError("Managed ref is not a supported object ID")
        return oid

    def _read_object(self, oid: str) -> Version:
        if not OID.fullmatch(oid) or self.git("cat-file", "-t", oid) != b"commit\n":
            raise PublicationError("Managed version is not a valid commit")
        entries = self.git("ls-tree", oid).splitlines()
        if len(entries) != 2 or {
            entry.split(b"\t")[1] for entry in entries if entry.startswith(b"100644 blob ")
        } != {b"SKILL.md", b"manifest.json"}:
            raise PublicationError("Managed commit contains unexpected paths or modes")
        inputs = {}
        for name in ("SKILL.md", "manifest.json"):
            reference = f"{oid}:{name}"
            if int(self.git("cat-file", "-s", reference)) > MAX_SKILL_BYTES:
                raise PublicationError("Managed object exceeds the size limit")
            inputs[name] = self.git("cat-file", "blob", reference)
        raw, metadata = inputs["SKILL.md"], inputs["manifest.json"]
        try:
            manifest = Manifest.model_validate_json(metadata)
            if canonical(manifest.model_dump(mode="json")) != metadata:
                raise ValueError
            parse_skill_bytes(raw)
            _, sections = skill_layout(raw)
        except (ValidationError, ValueError, yaml.YAMLError):
            raise PublicationError("Managed Skill or manifest is invalid") from None
        parents = self.git("rev-list", "--parents", "-n", "1", oid).decode().split()[1:]
        if parents != ([manifest.parent_git_commit] if manifest.parent_git_commit else []):
            raise PublicationError("Managed commit parent does not match its manifest")
        bootstrap = manifest.operation_type == "bootstrap"
        publish = manifest.operation_type == "publish"
        rollback = manifest.operation_type == "rollback"
        if (
            manifest.content_sha256 != digest(raw)
            or manifest.created_at.utcoffset() is None or manifest.created_at.utcoffset().total_seconds() != 0
            or bootstrap != (not parents)
            or bootstrap != (manifest.parent_version_id is None)
            or any(publish != bool(value) for value in
                   (manifest.proposal_id, manifest.proposal_digest, manifest.review_event_id))
            or rollback != bool(manifest.rollback_target_version_id)
            or bootstrap != bool(manifest.source_sha256)
            or (bootstrap and (manifest.source_sha256 != manifest.content_sha256 or manifest.active_rule_refs
                               or manifest.source_git_commit is None))
            or (not bootstrap and manifest.source_git_commit is not None)
        ):
            raise PublicationError("Managed manifest does not match its version")
        if publish and sum(ref.proposal_id == manifest.proposal_id for ref in manifest.active_rule_refs) != 1:
            raise PublicationError("Published rule is missing from the active rule references")
        seen_rules = set()
        last_end = 0
        for rule in sorted(manifest.active_rule_refs, key=lambda item: item.start):
            spans = [section for section in sections if section.heading == rule.heading]
            if (rule.rule_id in seen_rules or rule.start < last_end or rule.end <= rule.start
                    or len(spans) != 1 or not spans[0].start <= rule.start < rule.end <= spans[0].end
                    or digest(raw[rule.start:rule.end]) != rule.content_sha256):
                raise PublicationError("Active rule reference does not match Skill bytes")
            seen_rules.add(rule.rule_id)
            last_end = rule.end
        return Version(oid, manifest, raw, digest(metadata))

    def read(self, oid: str) -> Version:
        return self._read(oid, self._read_object)

    def reader(self):
        """One traversal only. Bound memory even when walking the entire ancestry."""
        load = lru_cache(maxsize=4)(self._read_object)
        return partial(self._read, load=load)

    @staticmethod
    def _read(oid, load) -> Version:
        version = load(oid)
        if version.manifest.parent_git_commit is not None:
            parent = load(version.manifest.parent_git_commit)
            if (parent.manifest.version_id != version.manifest.parent_version_id
                    or parent.manifest.version_number >= version.manifest.version_number):
                raise PublicationError("Managed version sequence is invalid")
        return version

    def chain(self, head: str):
        read = self.reader()
        oid = head
        while oid:
            version = read(oid)
            yield version
            oid = version.manifest.parent_git_commit

    def build(self, manifest: Manifest, raw: bytes) -> Version:
        blob = self.git("hash-object", "-w", "--stdin", data=raw).strip()
        metadata = canonical(manifest.model_dump(mode="json"))
        manifest_oid = self.git("hash-object", "-w", "--stdin", data=metadata).strip()
        tree = self.git("mktree", data=b"100644 blob " + blob + b"\tSKILL.md\n100644 blob "
                        + manifest_oid + b"\tmanifest.json\n").decode().strip()
        parent = ["-p", manifest.parent_git_commit] if manifest.parent_git_commit else []
        commit = self.git(
            "commit-tree", tree, *parent, "-m", f"Cognition {manifest.version_number}: {manifest.operation_type}",
            date=manifest.created_at.isoformat(timespec="seconds"),
        ).decode().strip()
        version = self.read(commit)
        # Keep the newly written objects reachable to maintenance without creating another ref.
        parent_exclusion = f"^{manifest.parent_git_commit}\n" if manifest.parent_git_commit else ""
        packed = self.git("pack-objects", "--revs", str(self.path / "objects/pack/pack"),
                          data=f"{commit}\n{parent_exclusion}".encode()).decode().strip()
        if not OID.fullmatch(packed):
            raise PublicationError("Could not retain prepared Git objects")
        keep = self.path / "objects" / "pack" / f"pack-{packed}.keep"
        try:
            with keep.open("xb") as file:
                file.write(b"DengCong OS publication objects\n")
        except FileExistsError:
            if keep.is_symlink() or not keep.is_file():
                raise PublicationError("Invalid Git object retention marker") from None
        return version

    def advance(self, commit: str, expected: str | None) -> None:
        if not OID.fullmatch(commit) or (expected is not None and not OID.fullmatch(expected)):
            raise PublicationError("Invalid Git compare-and-swap operands")
        self.git("update-ref", "--no-deref", ACTIVE_REF, commit, expected or "0" * 40)
