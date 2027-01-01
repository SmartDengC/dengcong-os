"""Explicit evaluation migration and short transaction helpers."""
import os
from contextlib import contextmanager

from sqlalchemy import inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.cognition.service import PublicationError
from app.cognition.store import PublicationStore
from app.evaluation.models import EvaluationBase, EvaluationError, EvaluationSchema, check_text, fingerprint, utcnow
from app.memory.service import configured_engine
from app.schema_migration import upgrade_business_tables


def require_evaluation() -> None:
    if os.getenv("DENGCONG_ENABLE_EVALUATION") != "1":
        raise EvaluationError("Evaluation writes disabled; set DENGCONG_ENABLE_EVALUATION=1")


def require_model_calls() -> None:
    require_evaluation()
    if os.getenv("DENGCONG_ENABLE_EVALUATION_MODEL_CALLS") != "1":
        raise EvaluationError("Evaluation model calls disabled; set DENGCONG_ENABLE_EVALUATION_MODEL_CALLS=1")
    if os.getenv("DENGCONG_ENABLE_MODEL_CONTEXT") != "1":
        raise EvaluationError("Existing model-context authorization is required")


def reason_text(reason: str) -> str:
    reason = reason.strip()
    check_text(reason)
    if not 1 <= len(reason) <= 1000:
        raise EvaluationError("A reason of 1–1000 characters is required")
    return reason


def configured_evaluation() -> "EvaluationStore":
    try:
        return EvaluationStore(configured_engine())
    except (ValueError, SQLAlchemyError):
        raise EvaluationError("Evaluation database configuration unavailable") from None


class EvaluationStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    @contextmanager
    def lock(self, scope: str = "dataset"):
        key = int(fingerprint(["dengcong-evaluation", scope])[:16], 16) & ((1 << 63) - 1)
        try:
            with PublicationStore(self.engine).lock(advisory_key=key, file_suffix=f"evaluation-{key:x}") as connection:
                yield connection
        except PublicationError:
            raise EvaluationError("Evaluation is busy or the database lock is unavailable") from None

    @contextmanager
    def tx(self, connection=None):
        try:
            with Session(connection if connection is not None else self.engine) as session, session.begin():
                if session.scalar(select(EvaluationSchema.revision).where(EvaluationSchema.revision == 1)) is None:
                    raise EvaluationError("Run the explicit V0.7 evaluation migration first")
                yield session
        except SQLAlchemyError:
            raise EvaluationError("Evaluation database operation failed; check configuration and migration") from None

    @contextmanager
    def write(self):
        with self.lock() as connection, self.tx(connection) as session:
            yield session

    def migrate(self, reason: str) -> None:
        reason = reason_text(reason)
        with self.lock() as connection:
            try:
                with (connection.begin() if connection is not None else self.engine.begin()) as transaction:
                    bind = connection if connection is not None else transaction
                    tables = set(inspect(bind).get_table_names())
                    if not {"personal_memory", "decision_runs", "cognition_schema_revision"}.issubset(tables):
                        raise EvaluationError("Initialize the V0.6 schema before migrating evaluation")
                    table = EvaluationSchema.__table__
                    if not bind.exec_driver_sql("SELECT 1 FROM cognition_schema_revision WHERE revision = 1").scalar():
                        raise EvaluationError("The expected V0.6 schema revision is missing")
                    revisions = set(bind.execute(table.select().with_only_columns(table.c.revision)).scalars()) if table.name in tables else set()
                    if revisions and revisions != {1}:
                        raise EvaluationError("Unsupported evaluation schema revision")
                    EvaluationBase.metadata.create_all(bind)
                    if not revisions:
                        bind.execute(table.insert().values(revision=1, applied_at=utcnow(), reason=reason))
                    else:
                        upgrade_business_tables(bind, EvaluationBase.metadata.sorted_tables, legacy_only=True)
            except SQLAlchemyError:
                raise EvaluationError("Evaluation migration failed") from None
