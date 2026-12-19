"""Workbench schema, question history, and the ledger for explicit writes."""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, Index, String, inspect, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.cognition.repository import canonical, digest
from app.cognition.service import PublicationError
from app.cognition.store import PublicationStore
from app.evolution.service import save_decision
from app.evolution.store import _time
from app.memory.service import Memory, serialize
from app.web.security import WebError

SCHEMA_REVISION = 3


class WebBase(DeclarativeBase):
    pass


class WebSchema(WebBase):
    __tablename__ = "web_schema_revision"
    revision: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(32))


class WebOperation(WebBase):
    __tablename__ = "web_operations"
    __table_args__ = (
        CheckConstraint("kind IN ('decision','feedback')"),
        CheckConstraint("state IN ('pending','completed','failed')"),
        CheckConstraint("(state = 'completed') = (object_id IS NOT NULL)"),
    )
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    signature: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16), index=True)
    object_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebQuestion(WebBase):
    __tablename__ = "web_questions"
    __table_args__ = (Index("ix_web_questions_created_at_id", "created_at", "id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def migrate(engine) -> None:
    from app.web.analysis import AnalysisAttempt, AnalysisCall
    from app.web.governance import GovernanceOperation

    try:
        with PublicationStore(engine).lock(advisory_key=0x44434F53574542, file_suffix="web-migration") as connection:
            with (connection.begin() if connection is not None else engine.begin()) as transaction:
                bind = connection if connection is not None else transaction
                tables = set(inspect(bind).get_table_names())
                if not {"personal_memory", "decision_runs", "cognition_proposals", "evaluation_schema_revision",
                        "cognition_schema_revision"}.issubset(tables):
                    raise WebError(503, "migration_required", "请先完成现有认知和评估数据库迁移。")
                if any(bind.exec_driver_sql(statement).scalar() != 1 for statement in (
                    "SELECT 1 FROM cognition_schema_revision WHERE revision=2",
                    "SELECT revision FROM evaluation_schema_revision WHERE revision=1",
                )):
                    raise WebError(503, "migration_required", "现有数据库版本不符合要求。")
                target_revisions = set(range(1, SCHEMA_REVISION + 1))
                if WebSchema.__tablename__ in tables:
                    revisions = set(bind.execute(select(WebSchema.__table__.c.revision)).scalars())
                    if revisions != set(range(1, len(revisions) + 1)) or not revisions <= target_revisions:
                        raise WebError(503, "schema_unavailable", "工作台数据库版本不受支持。")
                else:
                    revisions = set()
                WebBase.metadata.create_all(bind, tables=[
                    WebSchema.__table__, WebOperation.__table__, AnalysisAttempt.__table__,
                    AnalysisCall.__table__, GovernanceOperation.__table__, WebQuestion.__table__,
                ])
                for revision in sorted(target_revisions - revisions):
                    bind.execute(WebSchema.__table__.insert().values(
                        revision=revision, created_at=datetime.now(timezone.utc), actor="local_operator",
                    ))
    except (SQLAlchemyError, PublicationError):
        raise WebError(503, "migration_failed", "无法完成工作台迁移，请检查数据库与迁移权限。") from None


def _require_question_schema(session):
    if session.get(WebSchema, 3) is None:
        raise WebError(503, "migration_required", "请先完成提问记录的工作台迁移。")


def record_question(engine, submission_id, question):
    with Session(engine) as session:
        _require_question_schema(session)
        session.add(WebQuestion(id=submission_id, question=question, created_at=datetime.now(timezone.utc)))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            if session.get(WebQuestion, submission_id) is None:
                raise
            raise WebError(409, "submission_already_received", "这次提问已提交，请查看提问记录。") from None


def list_questions(engine, limit, offset, query=None):
    with Session(engine) as session:
        _require_question_schema(session)
        stmt = select(WebQuestion).where(WebQuestion.question.is_not(None))
        if query:
            stmt = stmt.where(WebQuestion.question.icontains(query, autoescape=True))
        rows = session.scalars(stmt
                               .order_by(WebQuestion.created_at.desc(), WebQuestion.id.desc())
                               .offset(offset).limit(limit + 1)).all()
        return {
            "questions": [{"id": row.id, "question": row.question, "created_at": _time(row.created_at)}
                          for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }


def update_question(engine, question_id, question):
    with Session(engine) as session, session.begin():
        _require_question_schema(session)
        result = session.execute(update(WebQuestion)
                                 .where(WebQuestion.id == question_id, WebQuestion.question.is_not(None))
                                 .values(question=question))
        if result.rowcount == 0:
            raise WebError(404, "not_found", "未找到提问记录。")


def delete_question(engine, question_id):
    with Session(engine) as session, session.begin():
        _require_question_schema(session)
        row = session.get(WebQuestion, question_id)
        if row is None:
            raise WebError(404, "not_found", "未找到提问记录。")
        # Clear the text but retain the submission ID so a delayed retry cannot restore it.
        row.question = None


def pending(engine) -> list[dict]:
    with Session(engine) as session:
        rows = session.scalars(select(WebOperation).where(WebOperation.state == "pending")
                               .order_by(WebOperation.created_at, WebOperation.request_id).limit(50))
        return [{"request_id": row.request_id, "kind": row.kind, "created_at": _time(row.created_at)} for row in rows]


def reconcile(engine, request_id: str) -> dict:
    """Close an uncommitted attempt after the operator checks transport and history."""
    with Session(engine) as session, session.begin():
        row = session.get(WebOperation, request_id, with_for_update=True)
        if row is None:
            raise WebError(404, "not_found", "没有该写入记录。")
        if row.state != "pending":
            raise WebError(409, "operation_closed", "该写入记录已经关闭。")
        row.state, row.finished_at = "failed", datetime.now(timezone.utc)
        return {"request_id": request_id, "state": "failed"}


class Journal:
    def __init__(self, services):
        self.services = services
        self.engine = services.engine_factory()

    def reserve(self, request_id: str, kind: str, data: dict) -> str | None:
        signature = digest(canonical(data))
        with Session(self.engine) as session:
            try:
                if session.get(WebSchema, 1) is None:
                    raise WebError(503, "migration_required", "请先执行工作台显式迁移。")
                session.add(WebOperation(
                    request_id=request_id, kind=kind, signature=signature, actor="local_web_session",
                    state="pending", created_at=datetime.now(timezone.utc),
                ))
                session.commit()
                return None
            except IntegrityError:
                session.rollback()
                existing = session.get(WebOperation, request_id)
                if existing is None:
                    raise
                if existing.kind != kind or existing.signature != signature:
                    raise WebError(409, "idempotency_conflict", "此请求编号已用于其他内容。") from None
                if existing.state == "completed":
                    return existing.object_id
                raise WebError(409, "operation_already_attempted",
                               "此请求已尝试或结果待确认。请先检查历史记录或本地运维状态。") from None

    def reject(self, request_id: str):
        with Session(self.engine) as session, session.begin():
            entry = session.get(WebOperation, request_id, with_for_update=True)
            if entry is not None and entry.state == "pending":
                entry.state, entry.finished_at = "failed", datetime.now(timezone.utc)

    @staticmethod
    def _complete(entry, object_id):
        if entry is None or entry.state != "pending":
            raise WebError(409, "operation_already_attempted", "该写入请求已结束。")
        entry.state, entry.object_id, entry.finished_at = "completed", object_id, datetime.now(timezone.utc)

    def save(self, request_id, request, result):
        with Session(self.engine) as session, session.begin():
            entry = session.get(WebOperation, request_id, with_for_update=True)
            run_id = save_decision(self.services.evolution(), request, result, session=session)
            self._complete(entry, run_id)
        return self.services.get_run(run_id)

    def save_draft(self, draft_id, request, result):
        signature = digest(canonical({"draft_id": draft_id}))
        with Session(self.engine) as session:
            try:
                with session.begin():
                    if session.get(WebSchema, 1) is None:
                        raise WebError(503, "migration_required", "请先执行工作台显式迁移。")
                    entry = WebOperation(request_id=draft_id, kind="decision", signature=signature,
                                         actor="local_web_session", state="pending",
                                         created_at=datetime.now(timezone.utc))
                    session.add(entry)
                    session.flush()
                    run_id = save_decision(self.services.evolution(), request, result, session=session)
                    self._complete(entry, run_id)
            except IntegrityError:
                existing = session.get(WebOperation, draft_id)
                if existing is None:
                    raise
                if existing.kind != "decision" or existing.signature != signature or existing.state != "completed":
                    raise WebError(409, "idempotency_conflict", "该保存编号已用于其他请求。") from None
                run_id = existing.object_id
        return self.services.get_run(run_id)

    def feedback(self, request_id, payload):
        with Session(self.engine) as session, session.begin():
            entry = session.get(WebOperation, request_id, with_for_update=True)
            row = self.services.record_feedback(
                **payload, request_id="WEB-" + request_id, source="web_local_owner", session=session,
            )
            self._complete(entry, row["id"])
            return row

    def get_feedback(self, object_id):
        with Session(self.engine) as session:
            row = session.get(Memory, object_id)
            if row is None or row.kind != "feedback":
                raise WebError(503, "receipt_unavailable", "反馈凭据暂不可用。")
            return {**serialize(row), "created_at": _time(row.created_at)}
