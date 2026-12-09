"""Personal history, not authoritative cognition. Local single-user MVP."""
import os
from datetime import date, datetime, timezone
from functools import lru_cache
from uuid import uuid4

from sqlalchemy import JSON, Date, DateTime, String, Text, create_engine, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


class Memory(Base):
    __tablename__ = 'personal_memory'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(24), index=True)
    title: Mapped[str] = mapped_column(String(250))
    body: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(250))
    status: Mapped[str] = mapped_column(String(32), index=True)
    occurred_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict] = mapped_column(JSON, default=dict)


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
                created_at=row.created_at.isoformat(), details=row.details)


class MemoryStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    def initialize(self) -> None:
        Base.metadata.create_all(self.engine)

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
            if any(getattr(row, key) != value for key, value in values.items()):
                raise ValueError('Existing ID has different content; refusing to overwrite')
            return serialize(row)

        def save(active: Session) -> dict:
            existing = active.get(Memory, record_id)
            if existing is not None:
                return existing_result(existing)
            row = Memory(id=record_id, created_at=datetime.now(timezone.utc), **values)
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
        stmt = select(Memory).where(or_(Memory.title.icontains(query, autoescape=True),
                                       Memory.body.icontains(query, autoescape=True)))
        if kind:
            stmt = stmt.where(Memory.kind == kind)
        stmt = stmt.order_by(Memory.occurred_on.desc(), Memory.created_at.desc(), Memory.id).limit(limit)
        with Session(self.engine) as session:
            return [serialize(row) for row in session.scalars(stmt)]
