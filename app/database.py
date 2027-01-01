"""Common columns for new business tables."""
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.time_format import BEIJING, beijing_time


class BeijingTimestamp(TypeDecorator):
    """Store a Beijing wall-clock time at second precision."""

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        # Let SQLAlchemy adapt the selected type without dropping PostgreSQL's DDL precision.
        return TIMESTAMP(precision=0) if dialect.name == "postgresql" else DateTime()

    def process_bind_param(self, value, dialect):
        if value is not None:
            return beijing_time(value).replace(tzinfo=None, microsecond=0)

    def process_result_value(self, value, dialect):
        if value is not None:
            return value.replace(tzinfo=BEIJING)


CREATION_FIELDS = ("created_at", "applied_at", "requested_at", "started_at", "confirmed_at")
UPDATE_FIELDS = ("updated_at", "reviewed_at", "finished_at", "recovered_at", "confirmed_at", "frozen_at", "locked_at")
ACTOR_FIELDS = ("actor", "operator", "reviewer")


def _first_value(values, fields):
    return next((values.get(field) for field in fields if values.get(field) is not None), None)


def creation_time(values, fallback):
    return _first_value(values, ("CREATE_TIME", *CREATION_FIELDS)) or fallback


def audit_actor(values):
    actor = _first_value(values, ACTOR_FIELDS)
    return actor[:64] if actor else None


def _default_create_time(context):
    return creation_time(context.get_current_parameters(), datetime.now(timezone.utc))


def _default_sequence(context):
    created = creation_time(context.get_current_parameters(), None)
    return created.microsecond if created else 0


def _default_actor(context):
    return audit_actor(context.get_current_parameters())


def _default_update_time(context):
    values = context.get_current_parameters()
    if context.isupdate:
        return max((beijing_time(values[field]) for field in UPDATE_FIELDS if values.get(field)),
                   default=datetime.now(timezone.utc))
    return creation_time(values, datetime.now(timezone.utc))


class BusinessAuditColumns:
    """Common metadata for records with an existing primary key of their own."""

    enable: Mapped[int] = mapped_column("ENABLE", Integer, server_default=text("1"), comment="通用启用标志，1 为启用")
    sequence: Mapped[int] = mapped_column(
        "SEQUENCE", Integer, server_default=text("0"), default=_default_sequence, comment="同秒排序使用的原始创建微秒",
    )
    remark: Mapped[str | None] = mapped_column("REMARK", Text, comment="记录备注")
    create_time: Mapped[datetime] = mapped_column(
        "CREATE_TIME", BeijingTimestamp(), default=_default_create_time, comment="创建时间，北京时间，精确到秒",
    )
    update_time: Mapped[datetime | None] = mapped_column(
        "UPDATE_TIME", BeijingTimestamp(), default=_default_update_time, onupdate=_default_update_time,
        comment="最近更新时间，北京时间，精确到秒",
    )
    create_user: Mapped[str | None] = mapped_column(
        "CREATE_USER", String(64), default=_default_actor, comment="创建记录的操作人或入口",
    )
    update_user: Mapped[str | None] = mapped_column(
        "UPDATE_USER", String(64), default=_default_actor, comment="最近更新记录的操作人或入口",
    )
    deleted: Mapped[int] = mapped_column(
        "DELETED", Integer, server_default=text("0"), comment="逻辑删除标志，0 为正常，1 为已删除",
    )


class BusinessRecordColumns(BusinessAuditColumns):
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="记录主键")
