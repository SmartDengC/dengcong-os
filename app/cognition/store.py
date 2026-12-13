"""Publication ledger. Git holds the version bytes, the database holds their audit."""
import fcntl
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from sqlalchemy import (
    JSON, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, inspect, select, text,
)
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.cognition.repository import Manifest, Version, canonical, digest
from app.cognition.service import PublicationError, RecoveryRequired
from app.evolution.models import CognitionProposal, CognitionReviewEvent
from app.evolution.store import TRUSTED_REVIEWERS

ADVISORY_LOCK = 0x44454E47434F4E47


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PublicationBase(DeclarativeBase):
    pass


class SchemaRevision(PublicationBase):
    __tablename__ = "cognition_schema_revision"
    revision: Mapped[int] = mapped_column(primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(1000))


class ApprovalBinding(PublicationBase):
    __tablename__ = "cognition_approval_bindings"
    review_event_id: Mapped[str] = mapped_column(ForeignKey(CognitionReviewEvent.id), primary_key=True)
    proposal_digest: Mapped[str] = mapped_column(String(64))
    base_git_commit: Mapped[str] = mapped_column(String(64))
    base_content_sha256: Mapped[str] = mapped_column(String(64))


class PublicationOperation(PublicationBase):
    __tablename__ = "cognition_publication_operations"
    __table_args__ = (
        CheckConstraint("state IN ('prepared','ref_updated','finalized','conflict','cancelled','recovery_required')"),
        CheckConstraint(
            "(state IN ('prepared','ref_updated','recovery_required') AND active_slot IS NOT NULL AND active_slot=1)"
            " OR (state IN ('finalized','conflict','cancelled') AND active_slot IS NULL)"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    active_slot: Mapped[int | None] = mapped_column(unique=True)
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id))
    expected_git_commit: Mapped[str | None] = mapped_column(String(40))
    new_git_commit: Mapped[str | None] = mapped_column(String(40))
    plan_digest: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(1000))
    recovery_reason: Mapped[str | None] = mapped_column(String(1000))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_path: Mapped[str | None] = mapped_column(String(4096))
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CognitionVersion(PublicationBase):
    __tablename__ = "cognition_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version_number: Mapped[int] = mapped_column(unique=True)
    git_commit: Mapped[str] = mapped_column(String(40), unique=True)
    content_sha256: Mapped[str] = mapped_column(String(64))
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    parent_version_id: Mapped[str | None] = mapped_column(ForeignKey("cognition_versions.id"))
    operation_id: Mapped[str] = mapped_column(ForeignKey(PublicationOperation.id), unique=True)
    operation_type: Mapped[str] = mapped_column(String(16))
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id), unique=True)
    rollback_target_version_id: Mapped[str | None] = mapped_column(ForeignKey("cognition_versions.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PublicationEvent(PublicationBase):
    __tablename__ = "cognition_publication_events"
    __table_args__ = (UniqueConstraint("operation_id", "action"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey(PublicationOperation.id))
    version_id: Mapped[str] = mapped_column(ForeignKey(CognitionVersion.id), index=True)
    action: Mapped[str] = mapped_column(String(16))
    previous_version_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionVersion.id))
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id))
    review_event_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionReviewEvent.id))
    actor: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(1000))
    export_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def reviewed_data_digest(view: dict) -> str:
    keys = ("proposal_id", "feedback_id", "run_id", "candidate", "evidence_refs", "source_statuses",
            "base_git_commit", "base_cognition_hash", "analysis_version")
    return digest(canonical({key: view[key] for key in keys}))


def proposal_digest(row: CognitionProposal) -> str:
    return reviewed_data_digest({
        "proposal_id": row.id, "feedback_id": row.feedback_id, "run_id": row.run_id,
        "candidate": row.content, "evidence_refs": row.evidence_refs, "source_statuses": row.source_statuses,
        "base_git_commit": row.base_git_commit, "base_cognition_hash": row.base_cognition_hash,
        "analysis_version": row.analysis_version,
    })


def publication_approval(session: Session, proposal_id: str, baseline: Version):
    row = session.get(CognitionProposal, proposal_id)
    if row is None or row.status != "approved_pending_publication":
        raise PublicationError("Proposal is not approved for publication")
    if session.scalar(select(CognitionVersion.id).where(CognitionVersion.proposal_id == proposal_id)):
        raise PublicationError("Proposal has already been published")
    if row.base_git_commit != baseline.commit or row.base_cognition_hash != baseline.manifest.content_sha256:
        raise PublicationError("Proposal baseline changed; reanalysis and review are required")
    reviews = session.execute(
        select(CognitionReviewEvent, ApprovalBinding).join(
            ApprovalBinding, ApprovalBinding.review_event_id == CognitionReviewEvent.id,
        ).where(
            CognitionReviewEvent.proposal_id == row.id, CognitionReviewEvent.action == "approve",
            CognitionReviewEvent.previous_status == "pending_review",
            CognitionReviewEvent.new_status == "approved_pending_publication",
            CognitionReviewEvent.reviewer.in_(TRUSTED_REVIEWERS),
        )
    ).all()
    if len(reviews) != 1:
        raise PublicationError("A new approval with a bound proposal digest is required")
    review, binding = reviews[0]
    fingerprint = proposal_digest(row)
    if (binding.proposal_digest != fingerprint or binding.base_git_commit != baseline.commit
            or binding.base_content_sha256 != baseline.manifest.content_sha256
            or review.created_at != row.reviewed_at or not review.reason.strip()):
        raise PublicationError("Proposal content or approval no longer matches the reviewed record")
    return row, review, fingerprint


class PublicationStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    @contextmanager
    def tx(self, connection: Connection | None = None):
        try:
            with Session(connection if connection is not None else self.engine) as session, session.begin():
                yield session
        except SQLAlchemyError:
            raise PublicationError("Publication database unavailable; check migration and connectivity") from None

    @contextmanager
    def lock(self, *, advisory_key: int = ADVISORY_LOCK, file_suffix: str = "publication"):
        if self.engine.dialect.name == "postgresql":
            try:
                with self.engine.connect() as connection:
                    locked = connection.execute(
                        text("SELECT pg_try_advisory_lock(:key)"), {"key": advisory_key},
                    ).scalar_one()
                    connection.commit()
                    if not locked:
                        raise PublicationError("A publication operation is already running")
                    try:
                        yield connection
                    finally:
                        try:
                            if connection.in_transaction():
                                connection.rollback()
                            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": advisory_key})
                            connection.commit()
                        except SQLAlchemyError:
                            connection.invalidate()
            except SQLAlchemyError:
                raise PublicationError("Publication database coordination unavailable") from None
        elif self.engine.dialect.name == "sqlite":
            database = self.engine.url.database
            if not database or database == ":memory:":
                raise PublicationError("Publication testing requires a file-based SQLite database")
            lock_file = Path(f"{Path(database).resolve()}.{file_suffix}.lock")
            try:
                descriptor = os.open(lock_file, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            except OSError:
                raise PublicationError("Cannot open the SQLite publication lock") from None
            try:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise PublicationError("A publication operation is already running") from None
                yield None
            finally:
                os.close(descriptor)
        else:
            raise PublicationError("Unsupported publication database dialect")

    def migrate(self, reason: str | None = None) -> None:
        with self.lock() as connection:
            try:
                with (connection.begin() if connection is not None else self.engine.begin()) as transaction:
                    bind = connection if connection is not None else transaction
                    tables = set(inspect(bind).get_table_names())
                    if not {"personal_memory", "decision_runs", "cognition_proposals",
                            "cognition_review_events"}.issubset(tables):
                        raise PublicationError("Initialize V0.5 memory and evolution before V0.6")
                    PublicationBase.metadata.create_all(bind)
                    revisions = set(bind.execute(select(SchemaRevision.__table__.c.revision)).scalars())
                    if revisions == {1}:
                        return
                    if revisions:
                        raise PublicationError("Unsupported publication schema revision")
                    if bind.dialect.name == "postgresql":
                        checks = inspect(bind).get_check_constraints("cognition_proposals")
                        legacy = [check for check in checks if "approved_pending_publication" in check["sqltext"]
                                  and "pending_review" in check["sqltext"]]
                        if len(legacy) != 1:
                            raise PublicationError("Cannot identify the legacy proposal state constraint")
                        constraint = bind.dialect.identifier_preparer.quote_identifier(legacy[0]["name"])
                        bind.exec_driver_sql(f"ALTER TABLE cognition_proposals DROP CONSTRAINT {constraint}")
                        bind.exec_driver_sql(
                            "ALTER TABLE cognition_proposals ADD CONSTRAINT cognition_proposal_status_v06 "
                            "CHECK (status IN ('pending_review','approved_pending_publication','rejected','stale','published'))"
                        )
                    bind.execute(SchemaRevision.__table__.insert().values(revision=1, applied_at=utc_now(), reason=reason))
            except SQLAlchemyError:
                raise PublicationError("Publication migration failed; check backup and database permissions") from None

    @staticmethod
    def active(session: Session) -> PublicationOperation | None:
        return session.scalar(select(PublicationOperation).where(PublicationOperation.active_slot == 1))

    @staticmethod
    def ensure_ready(session: Session) -> None:
        if session.get(SchemaRevision, 1) is None:
            raise PublicationError("Run the V0.6 publication migration before using managed cognition")

    @staticmethod
    def update_state(op: PublicationOperation, state: str, error: str | None = None) -> None:
        op.state = state
        op.active_slot = 1 if state in {"prepared", "ref_updated", "recovery_required"} else None
        op.error_code = error
        op.updated_at = utc_now()

    def latest(self, session: Session) -> CognitionVersion | None:
        return session.scalar(select(CognitionVersion).order_by(CognitionVersion.version_number.desc()).limit(1))

    def check_projection(self, session: Session, version: Version, row: CognitionVersion | None) -> None:
        manifest = version.manifest
        operation = session.get(PublicationOperation, str(manifest.operation_id))
        if (
            row is None or row.id != str(manifest.version_id) or row.git_commit != version.commit
            or row.version_number != manifest.version_number or row.content_sha256 != manifest.content_sha256
            or row.manifest_sha256 != version.manifest_hash or row.operation_id != str(manifest.operation_id)
            or row.operation_type != manifest.operation_type or row.proposal_id != manifest.proposal_id
            or row.parent_version_id != as_id(manifest.parent_version_id)
            or row.rollback_target_version_id != as_id(manifest.rollback_target_version_id)
            or operation is None or operation.state != "finalized" or operation.new_git_commit != version.commit
            or operation.expected_git_commit != manifest.parent_git_commit or operation.active_slot is not None
            or operation.plan_digest != operation.idempotency_key
            or operation.manifest != manifest.model_dump(mode="json")
        ):
            raise RecoveryRequired("recovery_required: Git and database versions disagree")
        event = session.scalar(select(PublicationEvent).where(
            PublicationEvent.operation_id == row.operation_id, PublicationEvent.action == row.operation_type,
        ))
        if (event is None or event.version_id != row.id or event.previous_version_id != row.parent_version_id
                or event.proposal_id != row.proposal_id or event.review_event_id != manifest.review_event_id
                or event.actor != manifest.actor or event.reason != operation.reason):
            raise RecoveryRequired("recovery_required: publication event is missing or inconsistent")

    def finalize(self, session: Session, op: PublicationOperation, version: Version) -> None:
        manifest = version.manifest
        if (str(manifest.operation_id) != op.id or op.manifest != manifest.model_dump(mode="json")
                or op.new_git_commit != version.commit or op.expected_git_commit != manifest.parent_git_commit
                or op.proposal_id != manifest.proposal_id):
            raise PublicationError("recovery_required: Git version does not match the prepared operation")
        version_id = str(manifest.version_id)
        existing = session.get(CognitionVersion, version_id)
        if op.state == "finalized":
            self.check_projection(session, version, existing)
            return
        if existing is not None:
            raise PublicationError("recovery_required: prepared version already exists with an incomplete ledger")
        previous = self.latest(session)
        if (previous.git_commit if previous else None) != op.expected_git_commit:
            raise PublicationError("recovery_required: expected database predecessor is missing")
        if manifest.proposal_id is not None:
            proposal = session.get(CognitionProposal, manifest.proposal_id)
            event = session.get(CognitionReviewEvent, manifest.review_event_id)
            binding = session.get(ApprovalBinding, manifest.review_event_id)
            if (proposal is None or proposal.status != "approved_pending_publication" or event is None
                    or event.proposal_id != proposal.id or event.action != "approve"
                    or event.previous_status != "pending_review" or event.new_status != "approved_pending_publication"
                    or event.reviewer not in TRUSTED_REVIEWERS or event.created_at != proposal.reviewed_at
                    or not event.reason.strip()
                    or binding is None or binding.proposal_digest != manifest.proposal_digest
                    or binding.base_git_commit != op.expected_git_commit
                    or previous is None or binding.base_content_sha256 != previous.content_sha256
                    or proposal_digest(proposal) != manifest.proposal_digest):
                raise PublicationError("recovery_required: the reviewed proposal changed")
            if session.bind.dialect.name == "postgresql":
                proposal.status = "published"
        session.add(CognitionVersion(
            id=version_id, version_number=manifest.version_number, git_commit=version.commit,
            content_sha256=manifest.content_sha256, manifest_sha256=version.manifest_hash,
            parent_version_id=as_id(manifest.parent_version_id), operation_id=op.id,
            operation_type=manifest.operation_type, proposal_id=manifest.proposal_id,
            rollback_target_version_id=as_id(manifest.rollback_target_version_id), created_at=manifest.created_at,
        ))
        session.flush()
        session.add(PublicationEvent(
            id=str(uuid4()), operation_id=op.id, version_id=version_id, action=manifest.operation_type,
            previous_version_id=as_id(manifest.parent_version_id), proposal_id=manifest.proposal_id,
            review_event_id=manifest.review_event_id, actor=manifest.actor, reason=op.reason,
            created_at=utc_now(),
        ))
        self.update_state(op, "finalized")


def as_id(value) -> str | None:
    return str(value) if value is not None else None


def manifest_for(operation: PublicationOperation) -> Manifest:
    return Manifest.model_validate_json(canonical(operation.manifest))
