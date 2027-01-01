"""Personal history, not authoritative cognition. Local single-user MVP."""
import os
from datetime import date, datetime, timezone
from functools import lru_cache
from uuid import uuid4

from sqlalchemy import JSON, Date, Index, String, Text, bindparam, create_engine, func, inspect, literal, or_, select, union_all
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.database import BusinessRecordColumns
from app.schema_migration import upgrade_business_tables, upgrade_legacy_feedback_table
from app.time_format import beijing_time


class Base(DeclarativeBase):
    pass


class Memory(BusinessRecordColumns, Base):
    __tablename__ = 'personal_memory'
    __table_args__ = (Index(
        'ix_personal_memory_live_order', 'kind', 'DELETED', 'occurred_on', 'CREATE_TIME', 'SEQUENCE', 'ID',
    ),
        {"comment": "个人经历、决策及反馈记忆"},
    )
    id: Mapped[str] = mapped_column('ID', String(64), primary_key=True, comment="记忆记录编号，保留历史编号长度")
    kind: Mapped[str] = mapped_column(String(24), index=True, comment="经历、历史决策或反馈")
    title: Mapped[str] = mapped_column(String(250), comment="记忆标题")
    body: Mapped[str] = mapped_column(Text, comment="记忆正文")
    source: Mapped[str] = mapped_column(String(250), comment="记忆的录入或导入入口")
    status: Mapped[str] = mapped_column(String(32), index=True, comment="记忆证据状态")
    occurred_on: Mapped[date] = mapped_column(Date, comment="经历、决策或反馈的发生日期")
    details: Mapped[dict] = mapped_column(JSON, default=dict, comment="各类记忆的结构化补充信息")


def _clean(value: str, name: str, maximum: int) -> str:
    value = value.strip()
    if not value or len(value) > maximum:
        raise ValueError(f'{name} must contain 1–{maximum} characters')
    return value


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def configured_engine() -> Engine:
    url = os.environ.get('DENGCONG_DATABASE_URL')
    if not url:
        raise ValueError('Set DENGCONG_DATABASE_URL before using memory tools')
    return engine_for(url)


def serialize(row: Memory) -> dict:
    return dict(id=row.id, kind=row.kind, title=row.title, body=row.body,
                source=row.source, status=row.status, occurred_on=row.occurred_on.isoformat(),
                created_at=row.create_time.isoformat(), details=row.details)


def get_live_feedback(session: Session, feedback_id: str) -> Memory | None:
    return session.scalar(select(Memory).where(
        Memory.id == feedback_id, Memory.kind == "feedback", Memory.deleted == 0,
    ))


class MemoryStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    def initialize(self) -> None:
        with self.engine.begin() as connection:
            if inspect(connection).has_table(Memory.__tablename__):
                upgrade_legacy_feedback_table(connection, Memory.__table__)
                upgrade_business_tables(connection, (Memory.__table__,))
            else:
                Base.metadata.create_all(connection)

    def add(self, *, kind: str, title: str, body: str, source: str,
            occurred_on: date, details: dict | None = None, record_id: str | None = None,
            session: Session | None = None) -> dict:
        if kind not in ('experience', 'decision', 'feedback'):
            raise ValueError('Invalid memory kind')
        title, body, source = (_clean(title, 'title', 250), _clean(body, 'body', 12000),
                               _clean(source, 'source', 250))
        details = details or {}
        if kind == 'decision':
            options, selected = details.get('options'), details.get('selected')
            if not isinstance(options, list) or not options or not all(isinstance(x, str) and x.strip() for x in options) or not isinstance(selected, str) or selected not in options:
                raise ValueError('Decision requires options and selected option')
        status = {'experience': 'user_recorded', 'decision': 'confirmed_decision', 'feedback': 'pending_review'}[kind]
        values = dict(kind=kind, title=title, body=body, source=source, status=status,
                      occurred_on=occurred_on, details=details)
        record_id = _clean(record_id, 'id', 64) if record_id else str(uuid4())

        def existing_result(row: Memory) -> dict:
            if row.deleted or any(getattr(row, key) != value for key, value in values.items()):
                raise ValueError('Existing ID has different content; refusing to overwrite')
            return serialize(row)

        def save(active: Session) -> dict:
            existing = active.get(Memory, record_id)
            if existing is not None:
                return existing_result(existing)
            now = datetime.now(timezone.utc)
            recorded_at = beijing_time(now).replace(microsecond=0)
            actor = source[:64]
            row = Memory(id=record_id, create_time=recorded_at, update_time=recorded_at, sequence=now.microsecond,
                         create_user=actor, update_user=actor, **values)
            active.add(row)
            active.flush()
            return serialize(row)

        if session is not None:
            return save(session)
        try:
            with Session(self.engine) as local, local.begin():
                return save(local)
        except IntegrityError:
            # A concurrent writer can insert the same idempotent ID after the initial read.
            with Session(self.engine) as session:
                existing = session.get(Memory, record_id)
                if existing is None:
                    raise
                return existing_result(existing)

    def search(self, query: str, limit: int = 5, kind: str | None = None) -> list[dict]:
        query = _clean(query, 'query', 250)
        if not 1 <= limit <= 20:
            raise ValueError('limit must be between 1 and 20')
        if kind not in (None, 'experience', 'decision', 'feedback'):
            raise ValueError('Invalid memory kind')
        stmt = select(Memory).where(
            Memory.deleted == 0,
            or_(Memory.title.icontains(query, autoescape=True), Memory.body.icontains(query, autoescape=True)),
        )
        if kind:
            stmt = stmt.where(Memory.kind == kind)
        stmt = stmt.order_by(*_ORDER).limit(limit)
        with Session(self.engine) as session:
            return [serialize(row) for row in session.scalars(stmt)]

    def search_groups(self, groups: list[tuple[str, str]], limit: int) -> list[dict]:
        """Retrieve ordered evidence groups without caching queries or personal data."""
        if not groups:
            return []
        if len(groups) > 16 or not 1 <= limit <= 20:
            raise ValueError("Invalid group count or evidence limit")
        params = {"per_group": limit}
        for index, (term, kind) in enumerate(groups):
            if kind not in ("decision", "experience"):
                raise ValueError("Invalid evidence kind")
            # Match icontains(autoescape=True) when binding values after compilation.
            term = _clean(term, "query", 250)
            params[f"term_{index}"] = term.replace("/", "//").replace("%", "/%").replace("_", "/_")
            params[f"kind_{index}"] = kind
        with Session(self.engine) as session:
            return [serialize(row) for row in session.scalars(_group_query(len(groups)), params)]


_ORDER = (Memory.occurred_on.desc(), Memory.create_time.desc(), Memory.sequence.desc(), Memory.id.desc())


@lru_cache(maxsize=16)
def _group_query(count: int):
    """Cache only the parameterized SQL shape. Limit IDs before loading full bodies."""
    branches = []
    for index in range(count):
        term = bindparam(f"term_{index}")
        matches = or_(Memory.title.icontains(term, escape="/"), Memory.body.icontains(term, escape="/"))
        # SQLite requires a subquery around each ordered and limited UNION branch.
        hits = (select(Memory.id).where(Memory.deleted == 0, Memory.kind == bindparam(f"kind_{index}"), matches)
                .order_by(*_ORDER).limit(bindparam("per_group")).subquery())
        branches.append(select(literal(index).label("position"), hits.c.id))
    groups = union_all(*branches).subquery()
    first = (select(groups.c.id, func.min(groups.c.position).label("position"))
             .group_by(groups.c.id).subquery())
    return select(Memory).join(first, Memory.id == first.c.id).order_by(first.c.position, *_ORDER)
