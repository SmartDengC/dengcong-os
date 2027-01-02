"""Durable Web analysis attempts and a bounded worker for the workbench process."""
import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, String, UniqueConstraint, case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column

from app.agent.service import ModelReadTimeout, model_read_timeout_seconds
from app.runtime_settings import analysis_hourly_calls
from app.cognition.repository import canonical, digest
from app.cognition.service import PublicationError
from app.cognition.store import PublicationStore, utc_now
from app.database import BusinessAuditColumns, BusinessRecordColumns
from app.evolution.models import CognitionProposal
from app.evolution.store import AnalysisFailure, EvolutionError, _time
from app.memory.service import Memory, get_live_feedback, serialize
from app.web.models import WebBase
from app.web.operations import QUESTION_ACTOR, require_feedback_schema
from app.web.pymold_query import QueryBody, QueryCondition, apply_query_body
from app.web.security import WebError

ACTIVE = ("queued", "running")
STATUSES = (*ACTIVE, "candidate", "no_change", "insufficient_evidence", "failed", "interrupted", "unanalysed")
WORKER_LOCK = 0x44434F53414E4C
DEFAULT_PROBLEM = ("analysis_failed", "分析失败。请核对证据和配置后重试。")
PROBLEMS = {
    "invalid_model_schema": "模型在修正后仍未返回所需格式。",
    "invalid_evidence": "候选引用未通过证据校验。",
    "model_unavailable": "模型服务当前不可用。",
    "model_timeout": "模型调用超时，已发起的调用计入预算。",
    "stale_baseline": "认知基线已变化，请按当前版本重新分析。",
    "budget_exhausted": "分析调用预算用完。请稍后明确授权后再试。",
    "analysis_busy": "另一个入口正在分析该反馈，请稍后重试。",
    "interrupted": "服务重启时分析中断。再次调用模型需要本人授权。",
}


class AnalysisAttempt(BusinessRecordColumns, WebBase):
    __tablename__ = "web_analysis_attempts"
    __table_args__ = (
        UniqueConstraint("active_slot"),
        CheckConstraint("(active_slot IS NOT NULL) = (state IN ('queued', 'running'))"),
        CheckConstraint('"DELETED" = 0 OR active_slot IS NULL', name="ck_analysis_deleted_inactive"),
        Index("ix_web_analysis_attempts_feedback_order", "feedback_id", "DELETED", "CREATE_TIME", "SEQUENCE", "ID"),
        {"comment": "反馈分析尝试"},
    )
    id: Mapped[str] = mapped_column("ID", String(64), primary_key=True, comment="分析尝试编号，同时作为分析请求幂等键")
    feedback_id: Mapped[str] = mapped_column(String(64), comment="被分析的反馈编号")
    signature: Mapped[str] = mapped_column(String(64), comment="分析请求内容摘要")
    reanalyze: Mapped[bool] = mapped_column(comment="是否经授权重新分析")
    state: Mapped[str] = mapped_column(String(24), comment="任务排队、执行或终态")
    active_slot: Mapped[int | None] = mapped_column(comment="活跃分析占用的唯一槽位")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="分析结束的原始时刻")
    proposal_id: Mapped[str | None] = mapped_column(String(36), comment="分析生成的候选规则编号")
    error_code: Mapped[str | None] = mapped_column(String(40), comment="分析错误码")
    report: Mapped[dict | None] = mapped_column(JSON, comment="分析报告与校验痕迹")


class AnalysisCall(BusinessAuditColumns, WebBase):
    """Immutable budget ledger. Retain exact timestamps and the composite charge key."""

    __tablename__ = "web_analysis_calls"
    __table_args__ = {"comment": "单次模型分析调用的计费流水"}
    attempt_id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="消耗预算的分析尝试编号")
    ordinal: Mapped[int] = mapped_column(primary_key=True, comment="本次分析中的调用顺序")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, comment="预算计算使用的模型调用原始时刻")


def attempt_view(row):
    return {
        "attempt_id": row.id, "feedback_id": row.feedback_id, "status": row.state, "proposal_id": row.proposal_id,
        "created_at": _time(row.create_time), "finished_at": _time(row.finished_at), "reanalyze": row.reanalyze,
        "report": row.report, "error": ({"code": row.error_code,
                                       "message": PROBLEMS.get(row.error_code, DEFAULT_PROBLEM[1])}
                                      if row.error_code else None),
    }


def _feedback(session, feedback_id):
    row = get_live_feedback(session, feedback_id)
    if row is None:
        raise WebError(404, "not_found", "未找到反馈。")
    return row


def _attempt_order(model):
    return model.create_time.desc(), model.sequence.desc(), model.id.desc()


def _feedback_query(query, status):
    latest = aliased(AnalysisAttempt)
    newest = (
        select(latest.state).where(latest.feedback_id == Memory.id, latest.deleted == 0)
        .order_by(*_attempt_order(latest)).limit(1).correlate(Memory).scalar_subquery()
    )
    has_proposal = select(CognitionProposal.id).where(CognitionProposal.feedback_id == Memory.id).exists()
    state = func.coalesce(newest, case((has_proposal, "candidate"), else_="unanalysed"))
    statement = select(Memory, state)
    if status:
        statement = statement.where(state == status)
    return apply_query_body(statement, Memory, QueryBody(
        conditions=(QueryCondition("deleted", "eq", 0), QueryCondition("kind", "eq", "feedback")),
        keyword=query, keyword_fields=("title", "body"), order_by=("-create_time", "-sequence", "id"),
    ))


class AnalysisStore:
    def __init__(self, engine):
        self.engine = engine

    def check_schema(self):
        with Session(self.engine) as session:
            require_feedback_schema(session)

    def list_feedback(self, query, status, limit, offset):
        with Session(self.engine) as session:
            require_feedback_schema(session)
            rows = session.execute(_feedback_query(query, status).offset(offset).limit(limit + 1)).all()
            return {"feedback": [
                {"id": row.id, "title": row.title, "status": row.status, "analysis_status": state,
                 "occurred_on": row.occurred_on.isoformat(), "created_at": _time(row.create_time)}
                for row, state in rows[:limit]
            ], "next_offset": offset + limit if len(rows) > limit and offset + limit <= 10000 else None}

    def detail(self, feedback_id, limit, offset):
        with Session(self.engine) as session:
            require_feedback_schema(session)
            feedback = serialize(_feedback(session, feedback_id))
            attempts = session.scalars(
                select(AnalysisAttempt).where(AnalysisAttempt.feedback_id == feedback_id, AnalysisAttempt.deleted == 0)
                .order_by(*_attempt_order(AnalysisAttempt)).offset(offset).limit(limit + 1)
            ).all()
            proposals = session.execute(
                select(CognitionProposal.id, CognitionProposal.status).where(CognitionProposal.feedback_id == feedback_id)
                .order_by(CognitionProposal.created_at.desc(), CognitionProposal.id).offset(offset).limit(limit + 1)
            ).all()
            return {
                "feedback": feedback, "attempts": [attempt_view(row) for row in attempts[:limit]],
                "proposals": [{"proposal_id": key, "status": state} for key, state in proposals[:limit]],
                "next_offset": offset + limit if max(len(attempts), len(proposals)) > limit else None,
            }

    def get(self, feedback_id, attempt_id):
        with Session(self.engine) as session:
            require_feedback_schema(session)
            _feedback(session, feedback_id)
            row = session.get(AnalysisAttempt, attempt_id)
            if row is None or row.deleted or row.feedback_id != feedback_id:
                raise WebError(404, "not_found", "未找到该分析记录。")
            return {**attempt_view(row), "model_calls": self._calls(session, attempt_id)}

    def reserve(self, attempt_id, feedback_id, reanalyze):
        signature = digest(canonical({"feedback_id": feedback_id, "reanalyze": reanalyze}))
        with Session(self.engine) as session:
            require_feedback_schema(session)
            _feedback(session, feedback_id)
            row = session.get(AnalysisAttempt, attempt_id)
            if row is None:
                now = utc_now()
                row = AnalysisAttempt(id=attempt_id, feedback_id=feedback_id, reanalyze=reanalyze,
                                      signature=signature, state="queued", active_slot=1, sequence=now.microsecond,
                                      create_time=now, update_time=now, create_user=QUESTION_ACTOR,
                                      update_user=QUESTION_ACTOR)
                session.add(row)
                try:
                    session.commit()
                    return attempt_view(row), True
                except IntegrityError:
                    session.rollback()
                    row = session.get(AnalysisAttempt, attempt_id)
                    if row is None:
                        raise WebError(409, "analysis_busy", "已有反馈分析在运行。", retryable=True) from None
            if row.signature != signature:
                raise WebError(409, "idempotency_conflict", "此请求编号已用于其他内容。")
            if row.deleted:
                raise WebError(404, "not_found", "未找到该分析记录。")
            return attempt_view(row), False

    def interrupt(self):
        with Session(self.engine) as session, session.begin():
            require_feedback_schema(session)
            now = utc_now()
            session.execute(update(AnalysisAttempt).where(AnalysisAttempt.state.in_(ACTIVE)).values(
                state="interrupted", active_slot=None, finished_at=now, error_code="interrupted",
                update_time=now, update_user=QUESTION_ACTOR,
            ))

    def start(self, attempt_id):
        with Session(self.engine) as session, session.begin():
            row = session.get(AnalysisAttempt, attempt_id, with_for_update=True)
            if row is None or row.deleted or row.state != "queued":
                return False
            row.state = "running"
            row.update_time, row.update_user = utc_now(), QUESTION_ACTOR
            return True

    @staticmethod
    def _calls(session, attempt_id):
        return session.scalar(select(func.count()).select_from(AnalysisCall).where(
            AnalysisCall.attempt_id == attempt_id,
        ))

    def charge(self, attempt_id, hourly_limit):
        with Session(self.engine) as session, session.begin():
            row = session.get(AnalysisAttempt, attempt_id, with_for_update=True)
            now = utc_now()
            hourly = session.scalar(select(func.count()).select_from(AnalysisCall).where(
                AnalysisCall.started_at > now - timedelta(hours=1),
            ))
            calls = self._calls(session, attempt_id)
            if row is None or row.deleted or row.state != "running" or calls >= 3 or hourly >= hourly_limit:
                raise AnalysisFailure("budget_exhausted", PROBLEMS["budget_exhausted"])
            session.add(AnalysisCall(attempt_id=attempt_id, ordinal=calls + 1, started_at=now))

    @staticmethod
    def _finish(row, trace, result, error):
        row.state = result["outcome"] if result else "failed"
        row.proposal_id = result.get("proposal_id") if result else None
        report = {**trace}
        if result and row.state != "candidate":
            report["result"] = result
        row.report, row.error_code = report, error
        row.active_slot, row.finished_at = None, utc_now()
        row.update_time, row.update_user = row.finished_at, QUESTION_ACTOR

    def finish(self, attempt_id, trace, *, result=None, error=None):
        with Session(self.engine) as session, session.begin():
            row = session.get(AnalysisAttempt, attempt_id, with_for_update=True)
            if row is not None and not row.deleted and row.state == "running":
                self._finish(row, trace, result, error)

    def save_candidate(self, attempt_id, trace, services, **data):
        publication = PublicationStore(self.engine)
        with publication.lock() as connection, publication.tx(connection) as session:
            row = session.get(AnalysisAttempt, attempt_id, with_for_update=True)
            if row is None or row.deleted or row.state != "running":
                raise EvolutionError("Analysis is no longer active")
            _feedback(session, row.feedback_id)
            snapshot = services.snapshot_loader()
            if snapshot.content_sha256 != data["cognition_hash"] or snapshot.git_commit != data["git_commit"]:
                raise AnalysisFailure("stale_baseline", PROBLEMS["stale_baseline"])
            result = services.evolution().insert_proposal(session, **data)
            self._finish(row, trace, result, None)
            return result


class MeteredModel:
    def __init__(self, model, charge: Callable[[], None]):
        self.model = model
        self.charge = charge
        self.timeout_seconds = model_read_timeout_seconds() + 5

    async def generate(self, system, payload):
        await asyncio.to_thread(self.charge)
        try:
            return await asyncio.wait_for(self.model.generate(system, payload), timeout=self.timeout_seconds)
        except (TimeoutError, ModelReadTimeout):
            raise AnalysisFailure("model_timeout", PROBLEMS["model_timeout"]) from None


async def run_analysis(store, services, attempt):
    attempt_id = attempt["attempt_id"]
    if not await asyncio.to_thread(store.start, attempt_id):
        return
    trace = {}
    try:
        result = await services.propose_cognition_update(
            attempt["feedback_id"], reanalyze=attempt["reanalyze"], repair=True, trace=trace,
            model_wrapper=lambda model: MeteredModel(
                model, lambda: store.charge(attempt_id, analysis_hourly_calls()),
            ),
            save_candidate=lambda **data: store.save_candidate(attempt_id, trace, services, **data),
        )
    except AnalysisFailure as error:
        await asyncio.to_thread(store.finish, attempt_id, trace, error=error.code)
    except PublicationError:
        await asyncio.to_thread(store.finish, attempt_id, trace, error="analysis_busy")
    except Exception:
        await asyncio.to_thread(store.finish, attempt_id, trace, error=DEFAULT_PROBLEM[0])
    else:
        await asyncio.to_thread(store.finish, attempt_id, trace, result=result)
