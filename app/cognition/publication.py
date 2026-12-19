"""Owner-confirmed Git publication and recovery, plus consistent read access."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import yaml
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.cognition.activation import Activation
from app.cognition.recovery import Recovery
from app.cognition.errors import PublicationConflict, PublicationNotFound
from app.cognition.patch import apply_rule, diff_text, terminal_text
from app.cognition.repository import (
    MAX_SKILL_BYTES, GitRepository, Manifest, RuleRef, Version, canonical, digest, safe_absolute,
)
from app.cognition.service import PublicationError, RecoveryRequired, SnapshotChanged, load_skill, parse_skill_bytes
from app.cognition.store import (
    CognitionVersion, PublicationEvent, PublicationOperation, PublicationStore, as_id, manifest_for,
    publication_approval, utc_now,
)
from app.memory.service import configured_engine

Operation = Literal["bootstrap", "publish", "rollback"]


@dataclass(frozen=True)
class Plan:
    action: Operation
    raw: bytes = field(repr=False)
    before: bytes = field(repr=False, default=b"")
    expected_commit: str | None = None
    parent_version_id: str | None = None
    version_number: int = 1
    refs: tuple[RuleRef, ...] = ()
    proposal_id: str | None = None
    proposal_digest: str | None = None
    review_event_id: str | None = None
    rollback_version_id: str | None = None
    source_path: str | None = None
    source_git_commit: str | None = None
    review_metadata: dict | None = field(repr=False, default=None)
    current_number: int | None = None

    def description(self) -> dict:
        return {
            "protocol": 2, "operation_type": self.action, "expected_git_commit": self.expected_commit,
            "parent_version_id": self.parent_version_id, "version_number": self.version_number,
            "previous_sha256": digest(self.before) if self.expected_commit else None,
            "content_sha256": digest(self.raw), "proposal_id": self.proposal_id,
            "proposal_digest": self.proposal_digest, "review_event_id": self.review_event_id,
            "rollback_target_version_id": self.rollback_version_id, "source_git_commit": self.source_git_commit,
            "active_rule_refs": [ref.model_dump(mode="json") for ref in self.refs],
        }

    @property
    def fingerprint(self) -> str:
        return digest(canonical({**self.description(), "source_path": self.source_path}))

    def display(self, *, protocol: bool = False) -> dict:
        diff = terminal_text(diff_text(self.before, self.raw))
        if protocol:
            limit = 12_000
            metadata = self.description()
            refs = metadata.pop("active_rule_refs")
            return {
                **metadata, "plan_digest": self.fingerprint, "diff": diff[:limit],
                "truncated": len(diff) > limit, "effective": False, "preview_only": True,
                "active_rule_ref_count": len(refs),
            }
        return {
            **self.description(), "plan_digest": self.fingerprint, "source_path": self.source_path,
            "review_only_metadata": self.review_metadata, "effective": False, "preview_only": True,
        }


def version_metadata(version: Version) -> dict:
    manifest = version.manifest
    return {
        "version_id": str(manifest.version_id), "version_number": manifest.version_number,
        "git_commit": version.commit, "content_sha256": manifest.content_sha256,
        "source_mode": "managed", "operation_type": manifest.operation_type,
        "parent_version_id": as_id(manifest.parent_version_id),
        "rollback_target_version_id": as_id(manifest.rollback_target_version_id),
        "proposal_id": manifest.proposal_id, "created_at": manifest.created_at.isoformat(),
    }


def cognition_mode() -> str:
    value = os.environ.get("DENGCONG_COGNITION_MODE", "legacy")
    if value not in {"legacy", "managed"}:
        raise PublicationError("DENGCONG_COGNITION_MODE must be legacy or managed")
    return value


def configured_store() -> PublicationStore:
    try:
        return PublicationStore(configured_engine())
    except (ValueError, SQLAlchemyError):
        raise PublicationError("Configure the publication database first") from None


def configured_service() -> "PublicationService":
    path = os.environ.get("DENGCONG_COGNITION_REPO")
    if not path:
        raise PublicationError("Configure the dedicated private cognition repository")
    return PublicationService(GitRepository(Path(path)), configured_store())


def get_active_snapshot():
    if cognition_mode() == "managed":
        return configured_service().current().snapshot()
    path = os.environ.get("DENGCONG_SKILL_PATH")
    if not path:
        raise PublicationError("Configure DENGCONG_SKILL_PATH for legacy cognition")
    try:
        return load_skill(Path(path).expanduser().resolve())
    except (OSError, ValueError, yaml.YAMLError):
        raise PublicationError("Legacy cognition is unavailable") from None


def load_evaluation_snapshot(version_id: str):
    if cognition_mode() != "managed":
        raise PublicationError("Evaluation requires managed cognition")
    return configured_service().historical_snapshot(version_id)


class PublicationService(Activation, Recovery):
    def __init__(self, repo: GitRepository, store: PublicationStore):
        self.repo = repo
        self.store = store

    def current(self, *, connection=None) -> Version:
        with self.store.tx(connection) as session:
            return self._current(session)

    def _current(self, session, *, allow_empty: bool = False, read=None) -> Version | None:
        self.store.ensure_ready(session)
        head = self.repo.head(permit_missing=allow_empty)
        if self.store.active(session) is not None or self.store.switching(session) is not None:
            raise RecoveryRequired("recovery_required: a publication operation is incomplete; run doctor")
        row = self.store.formal(session)
        if row is None and head is None:
            if allow_empty:
                return None
            raise PublicationConflict("No version has been activated")
        if head is None or row is None or row.git_commit != head:
            raise RecoveryRequired("recovery_required: managed Git ref and database do not agree")
        version = (read or self.repo.read)(head)
        self.store.check_projection(session, version, row)
        if self.repo.head() != head:
            raise SnapshotChanged("Managed version changed during the read; retry")
        return version

    def _ancestor(self, version_id: str, current: Version, session) -> Version:
        for version in self.repo.chain(current.commit):
            version_ref = str(version.manifest.version_id)
            self.store.check_projection(session, version, session.get(CognitionVersion, version_ref))
            if version_ref == version_id:
                return version
        raise PublicationNotFound("Version is not on the managed ancestry")

    def historical_snapshot(self, version_id: str):
        """Pin a formal ancestor or the verified pending version for read-only evaluation."""
        try:
            selected = str(UUID(version_id))
        except (ValueError, AttributeError, TypeError):
            raise PublicationError("A full managed version UUID is required") from None
        with self.store.tx() as session:
            current = self._current(session, allow_empty=True)
            if self.store.pointers(session).pending_version_id == selected:
                pinned = self._pending(session)
            elif current:
                pinned = self._ancestor(selected, current, session)
            else:
                raise PublicationNotFound("No formal version")
            if self.repo.head() != (current.commit if current else None):
                raise SnapshotChanged("Managed version changed during the read; retry")
            return pinned.snapshot()

    def versions(self, limit: int = 20) -> list[dict]:
        if not 1 <= limit <= 50:
            raise PublicationError("limit must be between 1 and 50")
        with self.store.tx() as session:
            read = self.repo.reader()
            current = self._current(session, allow_empty=True, read=read)
            pointers = self.store.pointers(session)
            rows = session.scalars(
                select(CognitionVersion).order_by(CognitionVersion.version_number.desc()).limit(limit),
            )
            result = []
            for row in rows:
                version = read(row.git_commit)
                self.store.check_projection(session, version, row)
                result.append({**version_metadata(version), "state": self._version_state(session, pointers, row.id)})
            if self.repo.head() != (current.commit if current else None):
                raise SnapshotChanged("Managed version changed during the read; retry")
            return result

    def detail(self, version_id: str, *, local: bool = False) -> dict:
        with self.store.tx() as session:
            current = self._current(session, allow_empty=True)
            version = self._verified_version(session, version_id)
            event = session.scalar(select(PublicationEvent).where(
                PublicationEvent.operation_id == str(version.manifest.operation_id),
            ))
            result = {**version_metadata(version), "active": current is not None and version.commit == current.commit,
                      "state": self._version_state(session, self.store.pointers(session), version_id),
                      "event_id": event.id, "review_event_id": event.review_event_id,
                      "active_rule_refs": [ref.model_dump(mode="json", exclude={"start", "end"})
                                           for ref in version.manifest.active_rule_refs[:50]],
                      "active_rule_ref_count": len(version.manifest.active_rule_refs)}
            if local:
                result["local_audit"] = {"actor": event.actor, "reason": event.reason,
                                         "created_at": event.created_at.isoformat()}
                result["active_rule_refs"] = [ref.model_dump(mode="json", exclude={"start", "end"})
                                              for ref in version.manifest.active_rule_refs]
            return result

    def bootstrap_plan(self, source: Path, *, connection=None) -> Plan:
        source = safe_absolute(source)
        if not source.is_file() or self.repo.path in source.parents or source.parent == self.repo.path:
            raise PublicationError("Bootstrap requires an existing separate legacy Skill file")
        with self.store.tx(connection) as session:
            if self._current(session, allow_empty=True) is not None:
                raise PublicationConflict("Managed cognition has already been initialized")
            number = self.store.next_number(session)
        try:
            with source.open("rb") as file:
                raw = file.read(MAX_SKILL_BYTES + 1)
            if len(raw) > MAX_SKILL_BYTES:
                raise PublicationError("Bootstrap Skill exceeds the size limit")
            snapshot = load_skill(source)
            parse_skill_bytes(raw)
        except (OSError, ValueError, yaml.YAMLError):
            raise PublicationError("Bootstrap source is not a valid bounded Skill") from None
        if not snapshot.matches_git_commit or snapshot.content_sha256 != digest(raw):
            raise PublicationError("Bootstrap requires a committed and unchanged legacy Skill")
        return Plan("bootstrap", raw, version_number=number, source_path=str(source), source_git_commit=snapshot.git_commit)

    def preview(self, proposal_id: str, *, connection=None) -> Plan:
        with self.store.tx(connection) as session:
            baseline = self._current(session)
            proposal, review, signature = publication_approval(session, proposal_id, baseline)
            raw, refs = apply_rule(baseline, proposal_id=proposal_id, candidate=proposal.content)
            return Plan(
                "publish", raw, baseline.raw, baseline.commit, str(baseline.manifest.version_id),
                self.store.next_number(session), tuple(refs), proposal_id, signature, review.id,
                current_number=baseline.manifest.version_number,
                review_metadata={name: proposal.content.get(name)
                                 for name in ("conditions", "rationale", "uncertainties")},
            )

    def rollback_plan(self, version_id: str, *, connection=None) -> Plan:
        with self.store.tx(connection) as session:
            current = self._current(session)
            target = self._ancestor(version_id, current, session)
            if current.commit == target.commit:
                raise PublicationConflict("Rollback target is already active")
            return Plan(
                "rollback", target.raw, current.raw, current.commit, str(current.manifest.version_id),
                self.store.next_number(session), tuple(target.manifest.active_rule_refs),
                current_number=current.manifest.version_number,
                rollback_version_id=version_id,
            )

    def _regenerate(self, plan: Plan, connection) -> Plan:
        if plan.action == "bootstrap":
            return self.bootstrap_plan(Path(plan.source_path), connection=connection)
        if plan.action == "publish":
            return self.preview(plan.proposal_id, connection=connection)
        return self.rollback_plan(plan.rollback_version_id, connection=connection)

    def execute(self, confirmation: Plan, reason: str) -> dict:
        self._validate_reason(reason)
        with self.store.lock() as connection:
            with self.store.tx(connection) as session:
                self.store.ensure_ready(session)
                prior = session.scalar(select(PublicationOperation).where(
                    PublicationOperation.idempotency_key == confirmation.fingerprint,
                ))
                if prior is not None and prior.state == "finalized":
                    version = self.repo.read(prior.new_git_commit)
                    self.store.check_projection(session, version, session.get(CognitionVersion, str(version.manifest.version_id)))
                    return self._published(version)
            plan = self._regenerate(confirmation, connection)
            if plan.fingerprint != confirmation.fingerprint:
                raise PublicationConflict("Publication changed after confirmation; preview it again")
            with self.store.tx(connection) as session:
                if self.store.active(session) is not None or self.store.switching(session) is not None:
                    raise RecoveryRequired("recovery_required: an earlier operation is incomplete")
                op = session.scalar(select(PublicationOperation).where(
                    PublicationOperation.idempotency_key == plan.fingerprint,
                ))
                if op is None:
                    operation_id, now = str(uuid4()), utc_now()
                    m = Manifest.model_validate_json(canonical({
                        "version_id": str(uuid4()), "version_number": plan.version_number,
                        "operation_id": operation_id, "operation_type": plan.action,
                        "parent_version_id": plan.parent_version_id, "parent_git_commit": plan.expected_commit,
                        "content_sha256": digest(plan.raw), "proposal_id": plan.proposal_id,
                        "proposal_digest": plan.proposal_digest, "review_event_id": plan.review_event_id,
                        "rollback_target_version_id": plan.rollback_version_id,
                        "active_rule_refs": [ref.model_dump(mode="json") for ref in plan.refs],
                        "created_at": now.isoformat(), "source_git_commit": plan.source_git_commit,
                        "source_sha256": digest(plan.raw) if plan.action == "bootstrap" else None,
                    }))
                    op = PublicationOperation(
                        id=operation_id, idempotency_key=plan.fingerprint, expected_git_commit=plan.expected_commit,
                        proposal_id=plan.proposal_id, plan_digest=plan.fingerprint, manifest=m.model_dump(mode="json"),
                        state="prepared", active_slot=1, reason=reason, created_at=now, updated_at=now,
                        source_path=plan.source_path,
                    )
                    session.add(op)
                else:
                    operation_id, m = op.id, manifest_for(op)
                    op.reason = reason
                    self.store.update_state(op, "prepared")
            if plan.action == "bootstrap":
                self.repo.initialize()
            version = self.repo.build(m, plan.raw)
            with self.store.tx(connection) as session:
                op = session.get(PublicationOperation, operation_id)
                if op.new_git_commit is not None and op.new_git_commit != version.commit:
                    raise RecoveryRequired("recovery_required: rebuilt commit differs from the prepared commit")
                op.new_git_commit = version.commit
                op.updated_at = utc_now()
            with self.store.tx(connection) as session:
                if self.repo.head() != plan.expected_commit:
                    raise RecoveryRequired("Publication baseline changed during build")
                self.store.finalize(session, session.get(PublicationOperation, operation_id), version)
                return self._published(version)

    @staticmethod
    def _published(version):
        # Original publication receipt remains stable after later activation or withdrawal.
        return {**version_metadata(version), "state": "published_pending_activation",
                "active_version_id": as_id(version.manifest.parent_version_id),
                "pending_version_id": str(version.manifest.version_id)}

    @staticmethod
    def _validate_reason(reason: str) -> None:
        from app.evolution.service import safe_text
        if not 1 <= len(reason.strip()) <= 1000 or safe_text(reason.strip(), 1000) != reason.strip():
            raise PublicationError("A safe review reason of 1–1000 characters is required")

    def publication_receipt(self, plan_digest: str) -> dict | None:
        with self.store.tx() as session:
            operation = session.scalar(select(PublicationOperation).where(
                PublicationOperation.idempotency_key == plan_digest,
            ))
            if operation is None:
                return None
            result = {"operation_id": operation.id, "state": operation.state, "error_code": operation.error_code}
            if operation.state == "finalized":
                version = self._verified_version(session, operation.manifest["version_id"])
                published = self._published(version)
                result.update(published, version=version_metadata(version))
            return result

    def backup_inventory(self):
        with self.store.lock() as connection, self.store.tx(connection) as session:
            self._current(session, allow_empty=True)
            self._pending(session)
            pointers = self.store.pointers(session)
            entries = []
            for row in session.scalars(select(CognitionVersion).order_by(CognitionVersion.version_number)):
                version = self.repo.read(row.git_commit)
                self.store.check_projection(session, version, row)
                entries.append((row.id, row.git_commit, row.manifest_sha256,
                                self._version_state(session, pointers, row.id)))
            return {"active_version_id": pointers.active_version_id,
                    "pending_version_id": pointers.pending_version_id,
                    "version_count": len(entries), "ledger_sha256": digest(canonical(entries))}

    def doctor(self) -> dict:
        try:
            with self.store.tx() as session:
                self.store.ensure_ready(session)
                active = self.store.active(session) or self.store.switching(session)
                if active:
                    try:
                        actual = self.repo.head(permit_missing=True)
                    except PublicationError:
                        actual = None
                    return {"status": "recovery_required", "operation_id": active.id, "actual_git_commit": actual,
                            "state": active.state, "error_code": getattr(active, "error_code", None),
                            "expected_git_commit": active.expected_git_commit, "new_git_commit": active.new_git_commit}
                current = self._current(session, allow_empty=True)
                pending = self._pending(session)
                info = {"pending_version_id": str(pending.manifest.version_id) if pending else None,
                        "pending_git_commit": pending.commit if pending else None}
                if current is None:
                    return {"status": "uninitialized", **info}
                count = 0
                for version in self.repo.chain(current.commit):
                    self.store.check_projection(session, version, session.get(CognitionVersion, str(version.manifest.version_id)))
                    count += 1
                if self.repo.head() != current.commit:
                    raise SnapshotChanged("Managed version changed during doctor; retry")
                return {"status": "ok", "versions_verified": count, **info, **version_metadata(current)}
        except PublicationError as error:
            return {"status": "recovery_required", "message": str(error)}
