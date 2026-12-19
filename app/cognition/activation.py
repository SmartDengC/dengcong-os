"""Only confirmed activation may move the formal Git ref."""
from uuid import uuid4

from sqlalchemy import select

from app.cognition.errors import PublicationConflict, PublicationNotFound, RecoveryRequired
from app.cognition.repository import canonical, digest
from app.cognition.store import CognitionVersion, StateOperation, utc_now


class Activation:
    def _verified_version(self, session, key):
        row = session.get(CognitionVersion, key)
        if row is None:
            raise PublicationNotFound("Unknown version")
        version = self.repo.read(row.git_commit)
        self.store.check_projection(session, version, row)
        return version

    def _pending(self, session):
        state = self.store.pointers(session)
        if not state.pending_version_id:
            return None
        version = self._verified_version(session, state.pending_version_id)
        active = self.store.formal(session)
        if session.scalar(select(StateOperation.id).where(
                StateOperation.version_id == state.pending_version_id,
                StateOperation.state.in_(("withdrawn", "activated")))):
            raise RecoveryRequired("Pending version already has a terminal decision")
        if (version.manifest.parent_git_commit != (active.git_commit if active else None)
                or self.store.latest(session).id != state.pending_version_id):
            raise RecoveryRequired("Pending baseline mismatch")
        return version

    def _transition(self, session, action, key):
        state = self.store.pointers(session)
        if action not in ("activate", "withdraw") or not key or key != state.pending_version_id:
            raise PublicationConflict("Version is not pending")
        version = self._pending(session)
        label = "生效" if action == "activate" else "撤销"
        data = {
            "action": action, "version_id": key, "version_number": version.manifest.version_number,
            "content_sha256": version.manifest.content_sha256, "git_commit": version.commit,
            "active_version_id": state.active_version_id, "expected_git_commit": version.manifest.parent_git_commit,
            "generation": state.generation, "confirmation_text": f"{label} v{version.manifest.version_number}",
        }
        return {**data, "plan_digest": digest(canonical(data))}

    def transition_plan(self, action, key):
        with self.store.tx() as session:
            self._current(session, allow_empty=True)
            return self._transition(session, action, key)

    def transition(self, action, key, fingerprint, reason, *, request_id=None, actor="local_cli"):
        self._validate_reason(reason)
        request_id = request_id or str(uuid4())
        with self.store.lock() as connection:
            with self.store.tx(connection) as session:
                self.store.ensure_ready(session)
                prior = session.get(StateOperation, request_id)
                if prior:
                    if (prior.action, prior.version_id, prior.plan_digest, prior.reason, prior.actor) != (
                            action, key, fingerprint, reason, actor):
                        raise PublicationConflict("Request already used")
                    return self._state_receipt(prior)
                self._current(session, allow_empty=True)
                plan = self._transition(session, action, key)
                if fingerprint != plan["plan_digest"]:
                    raise PublicationConflict("Confirmation expired")
                op = StateOperation(id=request_id, action=action, version_id=key, state="prepared",
                                    expected_git_commit=plan["expected_git_commit"], new_git_commit=plan["git_commit"],
                                    actor=actor, reason=reason, created_at=utc_now(), plan_digest=fingerprint)
                session.add(op)
                if action == "withdraw":
                    self.store.pointers(session).pending_version_id = None
                    op.state, op.finished_at = "withdrawn", utc_now()
                    return self._state_receipt(op)
            # Persist human intent before CAS. Recovery never calls advance.
            self.repo.advance(plan["git_commit"], plan["expected_git_commit"])
            with self.store.tx(connection) as session:
                return self._finish_activation(session, session.get(StateOperation, request_id))

    def _finish_activation(self, session, op):
        plan = self._transition(session, "activate", op.version_id)
        if (op.action != "activate" or op.state != "prepared" or op.plan_digest != plan["plan_digest"]
                or op.new_git_commit != plan["git_commit"] or op.expected_git_commit != plan["expected_git_commit"]
                or self.repo.head() != op.new_git_commit):
            raise RecoveryRequired("Activation intent or Git ref mismatch")
        state = self.store.pointers(session)
        state.active_version_id, state.pending_version_id = op.version_id, None
        op.state, op.finished_at = "activated", utc_now()
        return self._state_receipt(op)

    @staticmethod
    def _state_receipt(op):
        return {"state": op.state, "operation_id": op.id, "version_id": op.version_id,
                "operation_type": op.action, "plan_digest": op.plan_digest}

    def state_receipt(self, request_id):
        with self.store.tx() as session:
            op = session.get(StateOperation, request_id)
            return self._state_receipt(op) if op else None

    @staticmethod
    def _version_state(session, pointers, key):
        if pointers.active_version_id == key:
            return "active"
        if pointers.pending_version_id == key:
            return "published_pending_activation"
        withdrawn = session.scalar(select(StateOperation.id).where(
            StateOperation.version_id == key, StateOperation.state == "withdrawn"))
        return "withdrawn" if withdrawn else "historical"
