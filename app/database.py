"""Common columns for new business tables."""
from datetime import datetime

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


class BusinessRecordColumns:
    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True)
    enable: Mapped[int] = mapped_column("ENABLE", Integer, server_default=text("1"))
    sequence: Mapped[int] = mapped_column("SEQUENCE", Integer, server_default=text("0"))
    remark: Mapped[str | None] = mapped_column("REMARK", Text)
    create_time: Mapped[datetime] = mapped_column("CREATE_TIME", BeijingTimestamp())
    update_time: Mapped[datetime | None] = mapped_column("UPDATE_TIME", BeijingTimestamp())
    create_user: Mapped[str | None] = mapped_column("CREATE_USER", String(64))
    update_user: Mapped[str | None] = mapped_column("UPDATE_USER", String(64))
    deleted: Mapped[int] = mapped_column("DELETED", Integer, server_default=text("0"))
