"""Reconcile only the exact operation confirmed by its owner. Never write Git refs."""
from app.cognition.errors import PublicationConflict, PublicationNotFound, RecoveryRequired
from app.cognition.store import PublicationOperation, StateOperation, utc_now


class Recovery:
    def _recovery_plan(self, session, operation_id):
        self.store.ensure_ready(session)
        head = self.repo.head(permit_missing=True)
        op = session.get(StateOperation, operation_id)
        if op:
            if op.action != "activate":
                raise PublicationNotFound("Withdrawal has no recovery operation")
            kind = op.action
            number = self._verified_version(session, op.version_id).manifest.version_number
            stamp = op.created_at
            if op.state != "prepared":
                action = "closed"
            elif (kind != "activate" or self.store.active(session) or
                  self._transition(session, kind, op.version_id)["plan_digest"] != op.plan_digest):
                action = "blocked"
            elif head == op.expected_git_commit:
                action = "cancel"
            else:
                action = "finalize" if head == op.new_git_commit else "blocked"
        else:
            op = session.get(PublicationOperation, operation_id)
            if not op:
                raise PublicationNotFound("Publication operation not found")
            stamp = op.updated_at
            kind, number = op.manifest["operation_type"], op.manifest["version_number"]
            if not op.active_slot:
                action = "closed"
            elif head != op.expected_git_commit or self.store.switching(session):
                action = "blocked"
            else:
                action = "finalize" if op.new_git_commit else "cancel"
        if action != "closed":
            previous = self.store.formal(session)
            if (previous.git_commit if previous else None) != op.expected_git_commit:
                action = "blocked"
            if previous:
                self._verified_version(session, previous.id)
        return {"operation_id": op.id, "plan_digest": op.plan_digest, "head": head, "state": op.state,
                "attempt_at": stamp.isoformat(),
                "operation_type": kind, "version_number": number, "recovery_action": action,
                "expected_git_commit": op.expected_git_commit, "new_git_commit": op.new_git_commit}

    def recovery_preview(self, operation_id):
        with self.store.tx() as session:
            return self._recovery_plan(session, operation_id)

    operation_info = recovery_preview

    def recover(self, operation_id, expected, reason):
        self._validate_reason(reason)
        with self.store.lock() as connection, self.store.tx(connection) as session:
            plan = self._recovery_plan(session, operation_id)
            if plan["plan_digest"] != expected["plan_digest"]:
                raise PublicationConflict("Recovery plan changed")
            switching = plan["operation_type"] == "activate"
            op = session.get(StateOperation if switching else PublicationOperation, operation_id)
            if plan["recovery_action"] == "closed":
                if switching:
                    return self._state_receipt(op)
                if op.state == "finalized":
                    return self._published(self._verified_version(session, op.manifest["version_id"]))
                return {"operation_id": operation_id, "state": op.state}
            if plan["recovery_action"] == "blocked":
                raise RecoveryRequired("recovery_required: unexpected Git or database state")
            if expected != plan or self.repo.head(permit_missing=True) != plan["head"]:
                raise PublicationConflict("Recovery plan changed; review it again")
            op.recovery_reason = reason
            if switching:
                if plan["recovery_action"] == "finalize":
                    return self._finish_activation(session, op)
                op.state, op.finished_at = "cancelled", utc_now()
                # Retire confirmations generated before the cancelled attempt.
                self.store.pointers(session).generation += 1
                return self._state_receipt(op)
            op.recovered_at = utc_now()
            if plan["recovery_action"] == "cancel":
                self.store.update_state(op, "cancelled", "owner_cancelled_before_build")
                return {"operation_id": op.id, "state": op.state}
            version = self.repo.read(op.new_git_commit)
            self.store.finalize(session, op, version)
            return self._published(version)
