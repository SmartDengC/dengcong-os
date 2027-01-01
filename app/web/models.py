"""Shared workbench metadata and the existing question record mapping."""
from datetime import date

from sqlalchemy import Date, Index, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.database import BusinessRecordColumns


class WebBase(DeclarativeBase):
    pass


class WebQuestion(BusinessRecordColumns, WebBase):
    __tablename__ = "web_questions"
    __table_args__ = (
        Index("ix_web_questions_created_at_sequence_id", "CREATE_TIME", "SEQUENCE", "ID"),
        {"comment": "工作台提问与计划日期"},
    )
    question: Mapped[str | None] = mapped_column("QUESTION", String(2000), comment="用户提交的问题正文")
    plan_date: Mapped[date | None] = mapped_column("PLAN_DATE", Date, comment="用户为该问题设置的计划日期")
