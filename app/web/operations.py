"""Workbench schema, question history, and the ledger for explicit writes."""
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import CheckConstraint, DateTime, String, bindparam, func, inspect, literal, select, true, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.cognition.repository import canonical, digest
from app.cognition.service import PublicationError
from app.cognition.store import PublicationStore
from app.evolution.service import save_decision
from app.evolution.store import _time
from app.memory.service import Memory, get_live_feedback, serialize
from app.time_format import BEIJING, format_beijing_time
from app.web.models import WebBase, WebQuestion
from app.web.pymold_query import QueryBody, QueryCondition, apply_query_body
from app.web.security import WebError

SCHEMA_REVISION = 6
QUESTION_ACTOR = "local_web_session"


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


def _migrate_question_revision_four(bind):
    # The old schema uses a NULL question to mark deleted submissions.
    for statement in (
        'RENAME COLUMN id TO "ID"',
        'RENAME COLUMN question TO "QUESTION"',
        'RENAME COLUMN created_at TO "CREATE_TIME"',
        'ADD COLUMN "ENABLE" INTEGER NOT NULL DEFAULT 1',
        'ADD COLUMN "SEQUENCE" INTEGER NOT NULL DEFAULT 0',
        'ADD COLUMN "REMARK" TEXT',
        'ADD COLUMN "UPDATE_TIME" TIMESTAMP WITH TIME ZONE',
        'ADD COLUMN "CREATE_USER" VARCHAR(64)',
        'ADD COLUMN "UPDATE_USER" VARCHAR(64)',
        'ADD COLUMN "DELETED" INTEGER NOT NULL DEFAULT 0',
        'ADD COLUMN "PLAN_DATE" DATE',
    ):
        bind.exec_driver_sql(f"ALTER TABLE web_questions {statement}")
    bind.exec_driver_sql(
        'UPDATE web_questions SET "UPDATE_TIME" = "CREATE_TIME", '
        '"DELETED" = CASE WHEN "QUESTION" IS NULL THEN 1 ELSE 0 END'
    )


def _migrate_question_revision_five(bind):
    # Keep submission order inside a second after dropping subsecond precision.
    if bind.dialect.name == "postgresql":
        bind.exec_driver_sql(
            'UPDATE web_questions SET "SEQUENCE" = MOD(EXTRACT(MICROSECONDS FROM "CREATE_TIME")::integer, 1000000) '
            'WHERE "SEQUENCE" = 0'
        )
        bind.exec_driver_sql(
            'ALTER TABLE web_questions '
            'ALTER COLUMN "CREATE_TIME" TYPE TIMESTAMP(0) WITHOUT TIME ZONE '
            """USING date_trunc('second', "CREATE_TIME" AT TIME ZONE 'Asia/Shanghai'), """
            'ALTER COLUMN "UPDATE_TIME" TYPE TIMESTAMP(0) WITHOUT TIME ZONE '
            """USING date_trunc('second', "UPDATE_TIME" AT TIME ZONE 'Asia/Shanghai')"""
        )
    else:
        # SQLite stored the previous UTC timestamps as text without an offset.
        rows = bind.exec_driver_sql('SELECT "CREATE_TIME", "UPDATE_TIME", "SEQUENCE", "ID" FROM web_questions').all()
        values = []
        for created_at, updated_at, sequence, question_id in rows:
            created = datetime.fromisoformat(created_at)
            updated = format_beijing_time(datetime.fromisoformat(updated_at)) if updated_at is not None else None
            values.append((format_beijing_time(created), updated, sequence or created.microsecond, question_id))
        if values:
            bind.exec_driver_sql(
                'UPDATE web_questions SET "CREATE_TIME" = ?, "UPDATE_TIME" = ?, "SEQUENCE" = ? WHERE "ID" = ?', values,
            )
    bind.exec_driver_sql("DROP INDEX IF EXISTS ix_web_questions_created_at_id")
    bind.exec_driver_sql(
        'CREATE INDEX ix_web_questions_created_at_sequence_id ON web_questions ("CREATE_TIME", "SEQUENCE", "ID")'
    )


def _migrate_feedback_revision_six(bind, tables, attempt_table):
    postgres = bind.dialect.name == "postgresql"
    update_type = "TIMESTAMP(0) WITHOUT TIME ZONE" if postgres else "DATETIME"
    for table in (Memory.__table__, attempt_table):
        name = table.name
        if name not in tables:
            continue
        columns = {column["name"] for column in inspect(bind).get_columns(name)}
        if set(table.c.keys()) <= columns:
            # The memory initializer already uses the new mapping on a fresh database.
            continue
        if not {"id", "created_at"} <= columns:
            raise WebError(503, "schema_unavailable", "反馈管理数据库版本不受支持。")
        memory = table is Memory.__table__
        deleted_check = "" if memory else (
            ' CONSTRAINT ck_analysis_deleted_inactive CHECK ("DELETED" = 0 OR active_slot IS NULL)'
        )
        for statement in (
            'RENAME COLUMN id TO "ID"',
            'RENAME COLUMN created_at TO "CREATE_TIME"',
            'ADD COLUMN "ENABLE" INTEGER NOT NULL DEFAULT 1',
            'ADD COLUMN "SEQUENCE" INTEGER NOT NULL DEFAULT 0',
            'ADD COLUMN "REMARK" TEXT',
            f'ADD COLUMN "UPDATE_TIME" {update_type}',
            'ADD COLUMN "CREATE_USER" VARCHAR(64)',
            'ADD COLUMN "UPDATE_USER" VARCHAR(64)',
            'ADD COLUMN "DELETED" INTEGER NOT NULL DEFAULT 0' + deleted_check,
        ):
            bind.exec_driver_sql(f"ALTER TABLE {name} {statement}")
        actor = "COALESCE(NULLIF(SUBSTR(source, 1, 64), ''), 'legacy_migration')" if memory else "'local_web_session'"
        bind.exec_driver_sql(f'UPDATE {name} SET "CREATE_USER" = {actor}, "UPDATE_USER" = {actor}')
        if postgres:
            bind.exec_driver_sql(
                f'UPDATE {name} SET "SEQUENCE" = MOD(EXTRACT(MICROSECONDS FROM "CREATE_TIME")::integer, 1000000)'
            )
            bind.exec_driver_sql(
                f'ALTER TABLE {name} ALTER COLUMN "CREATE_TIME" TYPE TIMESTAMP(0) WITHOUT TIME ZONE '
                """USING date_trunc('second', "CREATE_TIME" AT TIME ZONE 'Asia/Shanghai')"""
            )
            bind.exec_driver_sql(f'UPDATE {name} SET "UPDATE_TIME" = "CREATE_TIME"')
            if not memory:
                bind.exec_driver_sql(f'ALTER TABLE {name} ALTER COLUMN "ID" TYPE VARCHAR(64)')
        else:
            rows = bind.exec_driver_sql(f'SELECT "ID", "CREATE_TIME" FROM {name}').all()
            values = []
            for row_id, raw_time in rows:
                created_at = datetime.fromisoformat(raw_time)
                values.append({"row_id": row_id, "created": created_at, "sequence": created_at.microsecond})
            if values:
                # Use the same SQLite datetime encoding as new rows so equal seconds sort by SEQUENCE.
                created = bindparam("created", type_=table.c.CREATE_TIME.type)
                bind.execute(table.update().where(table.c.ID == bindparam("row_id")).values(
                    CREATE_TIME=created, UPDATE_TIME=created, SEQUENCE=bindparam("sequence"),
                ), values)
        for index in table.indexes:
            index.create(bind, checkfirst=True)
        if not memory:
            bind.exec_driver_sql("DROP INDEX IF EXISTS ix_web_analysis_attempts_feedback_id")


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
                if revisions != target_revisions and bind.dialect.name == "sqlite":
                    # The default sqlite driver transaction mode does not begin on DDL.
                    if not bind.connection.driver_connection.in_transaction:
                        bind.exec_driver_sql("BEGIN")
                if WebQuestion.__tablename__ in tables and 5 not in revisions:
                    if 4 not in revisions:
                        _migrate_question_revision_four(bind)
                    _migrate_question_revision_five(bind)
                if 6 not in revisions:
                    _migrate_feedback_revision_six(bind, tables, AnalysisAttempt.__table__)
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
    if session.get(WebSchema, 5) is None:
        raise WebError(503, "migration_required", "请先完成提问记录的工作台迁移。")


def require_feedback_schema(session):
    if session.get(WebSchema, 6) is None:
        raise WebError(503, "migration_required", "请先完成反馈管理的工作台迁移。")


def record_question(engine, submission_id, question):
    with Session(engine) as session:
        _require_question_schema(session)
        now = datetime.now(timezone.utc)
        session.add(WebQuestion(
            id=submission_id, question=question, create_time=now, update_time=now,
            create_user=QUESTION_ACTOR, update_user=QUESTION_ACTOR, sequence=now.microsecond,
        ))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            if session.get(WebQuestion, submission_id) is None:
                raise
            raise WebError(409, "submission_already_received", "这次提问已提交，请查看提问记录。") from None


def _question_date_boundary(day, dialect):
    midnight = datetime.combine(day, time.min, tzinfo=BEIJING)
    bound = literal(midnight, type_=WebQuestion.create_time.type)
    # Migrated SQLite rows omit the fractional suffix used by SQLAlchemy's datetime bind.
    return func.datetime(bound) if dialect == "sqlite" else bound


def list_questions(engine, limit, offset, query=None, *, created_on: date | None = None):
    with Session(engine) as session:
        _require_question_schema(session)
        conditions = [QueryCondition("deleted", "eq", 0)]
        if created_on is not None:
            dialect = engine.dialect.name
            conditions.append(QueryCondition("create_time", "ge", _question_date_boundary(created_on, dialect)))
            if created_on < date.max:
                following_day = created_on + timedelta(days=1)
                conditions.append(QueryCondition("create_time", "lt", _question_date_boundary(following_day, dialect)))

        order_fields = ("create_time", "sequence", "id")
        query_body = QueryBody(
            conditions=tuple(conditions), keyword=query, keyword_fields=("question",),
            order_by=tuple(f"-{field}" for field in order_fields),
        )
        filtered = apply_query_body(
            select(WebQuestion.id, WebQuestion.question, WebQuestion.create_time, WebQuestion.sequence),
            WebQuestion, query_body,
        )
        # Adapt PyMold BaseRepository.custom_query's filter-before-pagination to the existing offset API.
        page = filtered.offset(offset).limit(limit + 1).subquery()
        totals = (filtered.order_by(None)
                  .with_only_columns(func.count().label("total"), maintain_column_froms=True).subquery())
        # One statement gives the count and page the same snapshot, including when the page is empty.
        result = session.execute(select(page, totals.c.total).select_from(totals.outerjoin(page, true()))
                                 .order_by(*(page.c[field].desc() for field in order_fields))).all()
        rows = [row for row in result if row.id is not None]
        return {
            "questions": [{"id": row.id, "question": row.question, "created_at": _time(row.create_time)}
                          for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
            "total": result[0].total,
        }


def update_question(engine, question_id, question):
    with Session(engine) as session, session.begin():
        _require_question_schema(session)
        result = session.execute(update(WebQuestion)
                                 .where(WebQuestion.id == question_id, WebQuestion.deleted == 0)
                                 .values(question=question, update_time=datetime.now(timezone.utc),
                                         update_user=QUESTION_ACTOR))
        if result.rowcount == 0:
            raise WebError(404, "not_found", "未找到提问记录。")


def delete_question(engine, question_id):
    with Session(engine) as session, session.begin():
        _require_question_schema(session)
        # Clear the text but retain the submission ID so a delayed retry cannot restore it.
        result = session.execute(update(WebQuestion)
                                 .where(WebQuestion.id == question_id, WebQuestion.deleted == 0)
                                 .values(question=None, deleted=1, update_time=datetime.now(timezone.utc),
                                         update_user=QUESTION_ACTOR))
        if result.rowcount == 0 and session.get(WebQuestion, question_id) is None:
            raise WebError(404, "not_found", "未找到提问记录。")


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
                if kind == "feedback":
                    require_feedback_schema(session)
                elif session.get(WebSchema, 1) is None:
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
            require_feedback_schema(session)
            entry = session.get(WebOperation, request_id, with_for_update=True)
            row = self.services.record_feedback(
                **payload, request_id="WEB-" + request_id, source="web_local_owner", session=session,
            )
            self._complete(entry, row["id"])
            return row

    def get_feedback(self, object_id):
        with Session(self.engine) as session:
            require_feedback_schema(session)
            row = get_live_feedback(session, object_id)
            if row is None:
                raise WebError(503, "receipt_unavailable", "反馈凭据暂不可用。")
            return {**serialize(row), "created_at": _time(row.create_time)}
