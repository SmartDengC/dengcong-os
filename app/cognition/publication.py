"""Owner-confirmed Git publication and recovery, plus consistent read access."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import yaml
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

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

    def description(self) -> dict:
        return {
            "operation_type": self.action, "expected_git_commit": self.expected_commit,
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


class PublicationService:
    def __init__(self, repo: GitRepository, store: PublicationStore):
        self.repo = repo
        self.store = store

    def current(self, *, connection=None) -> Version:
        with self.store.tx(connection) as session:
            return self._current(session)

    def _current(self, session, *, allow_empty: bool = False) -> Version | None:
        self.store.ensure_ready(session)
        head = self.repo.head(permit_missing=allow_empty)
        if self.store.active(session) is not None:
            raise RecoveryRequired("recovery_required: a publication operation is incomplete; run doctor")
        row = self.store.latest(session)
        if allow_empty and row is None and head is None:
            return None
        if head is None or row is None or row.git_commit != head:
            raise RecoveryRequired("recovery_required: managed Git ref and database do not agree")
        version = self.repo.read(head)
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
        raise PublicationError("Version is not on the managed ancestry")

    def historical_snapshot(self, version_id: str):
        """Read a validated historical snapshot without moving the active ref."""
        try:
            selected = str(UUID(version_id))
        except (ValueError, AttributeError, TypeError):
            raise PublicationError("A full managed version UUID is required") from None
        with self.store.tx() as session:
            current = self._current(session)
            pinned = self._ancestor(selected, current, session)
            if self.repo.head() != current.commit:
                raise PublicationError("Managed version changed during the read; retry")
            return pinned.snapshot()

    def versions(self, limit: int = 20) -> list[dict]:
        if not 1 <= limit <= 50:
            raise PublicationError("limit must be between 1 and 50")
        with self.store.tx() as session:
            current = self._current(session)
            rows = session.scalars(
                select(CognitionVersion).order_by(CognitionVersion.version_number.desc()).limit(limit),
            )
            result = []
            for row in rows:
                version = self.repo.read(row.git_commit)
                self.store.check_projection(session, version, row)
                result.append(version_metadata(version))
            if self.repo.head() != current.commit:
                raise PublicationError("Managed version changed during the read; retry")
            return result

    def detail(self, version_id: str, *, local: bool = False) -> dict:
        with self.store.tx() as session:
            current = self._current(session)
            version = self._ancestor(version_id, current, session)
            event = session.scalar(select(PublicationEvent).where(
                PublicationEvent.operation_id == str(version.manifest.operation_id),
            ))
            result = {**version_metadata(version), "active": version.commit == current.commit,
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
                raise PublicationError("Managed cognition has already been initialized")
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
        return Plan("bootstrap", raw, source_path=str(source), source_git_commit=snapshot.git_commit)

    def preview(self, proposal_id: str, *, connection=None) -> Plan:
        with self.store.tx(connection) as session:
            baseline = self._current(session)
            proposal, review, signature = publication_approval(session, proposal_id, baseline)
            raw, refs = apply_rule(baseline, proposal_id=proposal_id, candidate=proposal.content)
            return Plan(
                "publish", raw, baseline.raw, baseline.commit, str(baseline.manifest.version_id),
                baseline.manifest.version_number + 1, tuple(refs), proposal_id, signature, review.id,
                review_metadata={name: proposal.content.get(name)
                                 for name in ("conditions", "rationale", "uncertainties")},
            )

    def rollback_plan(self, version_id: str, *, connection=None) -> Plan:
        with self.store.tx(connection) as session:
            current = self._current(session)
            target = self._ancestor(version_id, current, session)
            if current.commit == target.commit:
                raise PublicationError("Rollback target is already active")
            return Plan(
                "rollback", target.raw, current.raw, current.commit, str(current.manifest.version_id),
                current.manifest.version_number + 1, tuple(target.manifest.active_rule_refs),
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
                    return version_metadata(version)
            plan = self._regenerate(confirmation, connection)
            if plan.fingerprint != confirmation.fingerprint:
                raise PublicationError("Publication changed after confirmation; preview it again")
            with self.store.tx(connection) as session:
                if self.store.active(session) is not None:
                    raise PublicationError("recovery_required: an earlier operation is incomplete")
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
                    raise PublicationError("recovery_required: rebuilt commit differs from the prepared commit")
                op.new_git_commit = version.commit
            try:
                self.repo.advance(version.commit, plan.expected_commit)
            except PublicationError:
                actual = self.repo.head()
                with self.store.tx(connection) as session:
                    op = session.get(PublicationOperation, operation_id)
                    if actual == plan.expected_commit:
                        self.store.update_state(op, "conflict", "git_ref_not_updated")
                    else:
                        self.store.update_state(op, "recovery_required", "git_cas_conflict")
                raise PublicationError("Git compare-and-swap failed; run doctor") from None
            with self.store.tx(connection) as session:
                self.store.update_state(session.get(PublicationOperation, operation_id), "ref_updated")
            with self.store.tx(connection) as session:
                self.store.finalize(session, session.get(PublicationOperation, operation_id), version)
            if self.current(connection=connection).commit != version.commit:
                raise PublicationError("recovery_required: unable to verify the published version")
            return version_metadata(version)

    @staticmethod
    def _validate_reason(reason: str) -> None:
        from app.evolution.service import safe_text
        if not 1 <= len(reason.strip()) <= 1000 or safe_text(reason.strip(), 1000) != reason.strip():
            raise PublicationError("A safe review reason of 1–1000 characters is required")

    def operation_info(self, operation_id: str) -> dict:
        with self.store.tx() as session:
            operation = session.get(PublicationOperation, operation_id)
            if operation is None:
                raise PublicationError("Publication operation not found")
            return {
                "operation_id": operation_id, "plan_digest": operation.plan_digest, "state": operation.state,
                "expected_git_commit": operation.expected_git_commit, "new_git_commit": operation.new_git_commit,
                "operation_type": operation.manifest["operation_type"], "error_code": operation.error_code,
                "head": self.repo.head(permit_missing=True),
            }

    def publication_receipt(self, plan_digest: str) -> dict | None:
        with self.store.tx() as session:
            operation = session.scalar(select(PublicationOperation).where(
                PublicationOperation.idempotency_key == plan_digest,
            ))
            if operation is None:
                return None
            result = {"operation_id": operation.id, "state": operation.state, "error_code": operation.error_code}
            if operation.state == "finalized":
                current = self._current(session)
                version = self._ancestor(operation.manifest["version_id"], current, session)
                result["version"] = version_metadata(version)
            return result

    def recovery_preview(self, operation_id: str) -> dict:
        with self.store.tx() as session:
            self.store.ensure_ready(session)
            op = session.get(PublicationOperation, operation_id)
            if op is None or op.manifest["operation_type"] != "publish":
                raise PublicationError("Publication operation not found")
            head = self.repo.head(permit_missing=True)
            return {
                "operation_id": op.id, "plan_digest": op.plan_digest, "head": head, "state": op.state,
                "expected_git_commit": op.expected_git_commit, "new_git_commit": op.new_git_commit,
                "version_number": op.manifest["version_number"],
                "recovery_action": self._recovery_action(session, op, head),
            }

    def _recovery_action(self, session, op, head):
        if op.active_slot is None:
            return "closed"
        previous = self.store.latest(session)
        if (previous.git_commit if previous else None) != op.expected_git_commit:
            return "blocked"
        if head == op.expected_git_commit:
            if previous is not None:
                self.store.check_projection(session, self.repo.read(head), previous)
            return "cancel"
        if head is None or head != op.new_git_commit:
            return "blocked"
        version = self.repo.read(head)
        if (str(version.manifest.operation_id) != op.id or op.manifest != version.manifest.model_dump(mode="json")
                or version.manifest.parent_git_commit != op.expected_git_commit):
            return "blocked"
        if previous is not None:
            self.store.check_projection(session, self.repo.read(previous.git_commit), previous)
        return "finalize"

    def doctor(self) -> dict:
        try:
            with self.store.tx() as session:
                self.store.ensure_ready(session)
                active = self.store.active(session)
                if active:
                    try:
                        actual = self.repo.head(permit_missing=True)
                    except PublicationError:
                        actual = None
                    return {"status": "recovery_required", "operation_id": active.id, "actual_git_commit": actual,
                            "state": active.state, "error_code": active.error_code,
                            "expected_git_commit": active.expected_git_commit, "new_git_commit": active.new_git_commit}
                current = self._current(session, allow_empty=True)
                if current is None:
                    return {"status": "uninitialized"}
                count = 0
                for version in self.repo.chain(current.commit):
                    self.store.check_projection(session, version, session.get(CognitionVersion, str(version.manifest.version_id)))
                    count += 1
                if self.repo.head() != current.commit:
                    raise PublicationError("Managed version changed during doctor; retry")
                return {"status": "ok", "versions_verified": count, **version_metadata(current)}
        except PublicationError as error:
            return {"status": "recovery_required", "message": str(error)}

    def recover(self, operation_id: str, expected: dict, reason: str) -> dict:
        self._validate_reason(reason)
        with self.store.lock() as connection:
            reconciliation_started = False
            try:
                with self.store.tx(connection) as session:
                    op = session.get(PublicationOperation, operation_id)
                    if op is None:
                        raise PublicationError("Publication operation not found")
                    head = self.repo.head(permit_missing=True)
                    if op.plan_digest != expected["plan_digest"]:
                        raise PublicationError("Recovery plan changed; review it again")
                    if op.state == "finalized":
                        for version in self.repo.chain(head) if head else ():
                            self.store.check_projection(
                                session, version, session.get(CognitionVersion, str(version.manifest.version_id)),
                            )
                            if version.commit == op.new_git_commit:
                                return {"state": "finalized", **version_metadata(version)}
                        raise PublicationError("recovery_required: finalized version is no longer an ancestor")
                    if head != expected["head"] or op.state != expected["state"]:
                        raise PublicationError("Recovery plan changed; review it again")
                    if "recovery_action" in expected:
                        action = self._recovery_action(session, op, head)
                        if action not in ("cancel", "finalize") or action != expected["recovery_action"]:
                            raise PublicationError("Recovery plan changed; review it again")
                    if op.active_slot is None:
                        return {"operation_id": operation_id, "state": op.state}
                    reconciliation_started = True
                    if head == op.expected_git_commit:
                        row = self.store.latest(session)
                        if head is not None:
                            self.store.check_projection(session, self.repo.read(head), row)
                        elif row is not None:
                            raise PublicationError("recovery_required: an unexpected database predecessor exists")
                        self.store.update_state(op, "cancelled", "owner_cancelled_before_ref_update")
                        op.recovery_reason, op.recovered_at = reason, utc_now()
                        return {"operation_id": operation_id, "state": "cancelled"}
                    for version in self.repo.chain(head) if head else ():
                        if str(version.manifest.operation_id) == operation_id:
                            if self.repo.head() != head:
                                raise PublicationError("recovery_required: managed ref changed during recovery")
                            self.store.finalize(session, op, version)
                            op.recovery_reason, op.recovered_at = reason, utc_now()
                            return {"state": "finalized", **version_metadata(version)}
                        self.store.check_projection(
                            session, version, session.get(CognitionVersion, str(version.manifest.version_id)),
                        )
                    raise PublicationError("recovery_required: managed ref does not contain the prepared operation")
            except PublicationError as error:
                if reconciliation_started or str(error).startswith("recovery_required:"):
                    with self.store.tx(connection) as session:
                        op = session.get(PublicationOperation, operation_id)
                        if op is not None and op.active_slot:
                            self.store.update_state(op, "recovery_required", "reconciliation_blocked")
                if reconciliation_started and not str(error).startswith("recovery_required:"):
                    raise PublicationError("recovery_required: prepared operation could not be reconciled") from None
                raise
