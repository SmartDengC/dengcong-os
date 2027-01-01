"""Audit and idempotency for human Web governance operations."""
from datetime import datetime, timedelta

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.cognition.patch import diff_text, terminal_text
from app.cognition.repository import canonical, digest
from app.cognition.review import managed_review
from app.cognition.store import utc_now
from app.evolution.service import _redact, safe_text
from app.evolution.store import _time
from app.web.operations import WebBase, WebSchema
from app.web.security import WebError


def require_schema(session):
    if session.get(WebSchema, 2) is None:
        raise WebError(503, "migration_required", "请先完成 V1.1 工作台迁移。")


class GovernanceOperation(WebBase):
    __tablename__ = "web_governance_operations"
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    action: Mapped[str] = mapped_column(String(12))
    actor: Mapped[str] = mapped_column(String(32))
    target: Mapped[str] = mapped_column(String(36), index=True)
    digest: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(1000))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSON)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def publication_plan(plan, offset, expected_digest):
    if (offset and expected_digest is None) or (expected_digest and expected_digest != plan.fingerprint):
        raise WebError(409, "stale_plan", "发布计划已变化，请重新预览。")
    diff = terminal_text(diff_text(plan.before, plan.raw))
    # Apply redaction before dividing the Diff to protect values crossing a page boundary.
    diff = _redact(diff)
    end = offset + 32000
    description = plan.description()
    description.pop("active_rule_refs")
    return {
        **description, "current_version_number": plan.current_number, "plan_digest": plan.fingerprint,
        "confirmation_text": f"发布待生效版本 v{plan.version_number}", "diff": diff[offset:end],
        "next_offset": end if end < len(diff) else None,
    }


def recovery_plan(view):
    return {**view, "confirmation_text": f"恢复 v{view['version_number']}",
            "recovery_digest": digest(canonical(view))}


class GovernanceJournal:
    def __init__(self, services):
        self.services = services
        self.engine = services.engine_factory()

    @staticmethod
    def _signature(action, target, payload):
        return digest(canonical({"action": action, "target": target, "payload": payload}))

    @staticmethod
    def _check(row, signature):
        if row.signature != signature:
            raise WebError(409, "idempotency_conflict", "此请求编号已用于其他内容。")

    @staticmethod
    def _record(request_id, action, target, signature, payload, verified_age):
        reason = payload["reason"]
        if safe_text(reason, 1000) != reason:
            raise WebError(400, "unsafe_reason", "理由中包含不可保存的内容。")
        now = utc_now()
        return GovernanceOperation(
            request_id=request_id, action=action, actor="web_owner", target=target,
            digest=payload["digest"], signature=signature, reason=reason,
            verified_at=now - timedelta(seconds=verified_age), created_at=now,
        )

    @staticmethod
    def _view(row):
        return {
            "request_id": row.request_id, "action": row.action, "target": row.target,
            "created_at": _time(row.created_at), "state": "in_progress" if row.result is None else row.result["state"],
            "result": row.result,
        }

    def existing(self, request_id, action, target, payload):
        with Session(self.engine) as session:
            require_schema(session)
            row = session.get(GovernanceOperation, request_id)
            if row is None:
                return None
            self._check(row, self._signature(action, target, payload))
            return self._view(row)

    def receipt(self, request_id):
        with Session(self.engine) as session:
            require_schema(session)
            row = session.get(GovernanceOperation, request_id)
            if row is None:
                raise WebError(404, "not_found", "未找到该治理操作。")
            result = self._view(row)
            action, target, fingerprint = row.action, row.target, row.digest
        if result["result"] is None and action == "publish":
            observed = self.services.publication_factory().publication_receipt(fingerprint)
            if observed is not None:
                result.update(state=observed["state"], result=observed)
        if result["result"] is None and action in ("activate", "withdraw"):
            observed = self.services.publication_factory().state_receipt(request_id)
            if observed:
                result.update(state=observed["state"], result=observed)
        if result["result"] is None and action == "recover":
            observed = self.services.publication_factory().operation_info(target)
            if observed["state"] in {"finalized", "cancelled", "activated", "recovery_required"}:
                result.update(state=observed["state"], result=observed)
        return result

    def reserve(self, request_id, action, target, payload, verified_age):
        signature = self._signature(action, target, payload)
        with Session(self.engine) as session:
            require_schema(session)
            session.add(self._record(request_id, action, target, signature, payload, verified_age))
            try:
                session.commit()
                return True
            except IntegrityError:
                session.rollback()
                row = session.get(GovernanceOperation, request_id)
                if row is None:
                    raise
                self._check(row, signature)
                return False

    def complete(self, request_id, result):
        with Session(self.engine) as session, session.begin():
            row = session.get(GovernanceOperation, request_id, with_for_update=True)
            row.result, row.finished_at = result, utc_now()
            return self._view(row)

    def review(self, request_id, target, payload, verified_age):
        signature = self._signature("review", target, payload)
        publication = self.services.publication_factory()
        with managed_review(publication) as review:
            session = review.session
            require_schema(session)
            row = session.get(GovernanceOperation, request_id)
            if row is not None:
                self._check(row, signature)
                return self._view(row)
            proposal = review.record(
                self.services.evolution(), target, payload["decision"], payload["reason"], payload["digest"],
                web_baseline_id=payload["baseline_version_id"],
            )
            row = self._record(request_id, "review", target, signature, payload, verified_age)
            session.add(row)
            row.result = {"state": proposal["status"], "proposal_id": target,
                          "review_event_id": proposal["review_event_id"]}
            row.finished_at = utc_now()
            return self._view(row)
