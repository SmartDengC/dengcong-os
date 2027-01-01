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

from app.database import BusinessAuditColumns, BusinessRecordColumns

from app.cognition.errors import PublicationConflict, PublicationUnavailable, ReviewRequired
from app.cognition.repository import GitRepository, Manifest, Version, canonical, digest
from app.cognition.service import PublicationError, RecoveryRequired
from app.evolution.models import CognitionProposal, CognitionReviewEvent, EvolutionBase
from app.evolution.store import TRUSTED_REVIEWERS
from app.memory.service import Memory
from app.schema_migration import upgrade_business_tables, upgrade_legacy_feedback_table

ADVISORY_LOCK = 0x44454E47434F4E47


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PublicationBase(DeclarativeBase):
    pass


class SchemaRevision(BusinessAuditColumns, PublicationBase):
    __tablename__ = "cognition_schema_revision"
    __table_args__ = {"comment": "受管认知数据库迁移记录"}
    revision: Mapped[int] = mapped_column(primary_key=True, comment="认知数据库结构修订号")
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="迁移生效的原始时刻")
    reason: Mapped[str | None] = mapped_column(String(1000), comment="执行迁移的理由")


class ApprovalBinding(BusinessAuditColumns, PublicationBase):
    __tablename__ = "cognition_approval_bindings"
    __table_args__ = {"comment": "人工审批与候选内容及基线的绑定"}
    review_event_id: Mapped[str] = mapped_column(ForeignKey(CognitionReviewEvent.id), primary_key=True, comment="对应的人工审批事件主键")
    proposal_digest: Mapped[str] = mapped_column(String(64), comment="人工审批时核对的候选内容摘要")
    base_git_commit: Mapped[str] = mapped_column(String(64), comment="人工审批时核对的基线 Git 提交")
    base_content_sha256: Mapped[str] = mapped_column(String(64), comment="人工审批时核对的基线正文摘要")


class PublicationOperation(BusinessRecordColumns, PublicationBase):
    __tablename__ = "cognition_publication_operations"
    __table_args__ = (
        CheckConstraint("state IN ('prepared','ref_updated','finalized','conflict','cancelled','recovery_required')"),
        CheckConstraint(
            "(state IN ('prepared','ref_updated','recovery_required') AND active_slot IS NOT NULL AND active_slot=1)"
            " OR (state IN ('finalized','conflict','cancelled') AND active_slot IS NULL)"
        ),
        {"comment": "认知发布和回退操作流水"},
    )

    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="发布操作编号")
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, comment="用于重放识别的发布计划指纹")
    active_slot: Mapped[int | None] = mapped_column(unique=True, comment="未结操作占用的唯一槽位")
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id), comment="发布的候选规则编号")
    expected_git_commit: Mapped[str | None] = mapped_column(String(40), comment="执行前预期的 Git 提交")
    new_git_commit: Mapped[str | None] = mapped_column(String(40), comment="本操作生成的 Git 提交")
    plan_digest: Mapped[str] = mapped_column(String(64), comment="经确认的发布或回退计划摘要")
    manifest: Mapped[dict] = mapped_column(JSON, comment="待写入 Git 的版本清单")
    state: Mapped[str] = mapped_column(String(24), comment="发布操作状态机位置")
    reason: Mapped[str] = mapped_column(String(1000), comment="本人填写的发布理由")
    recovery_reason: Mapped[str | None] = mapped_column(String(1000), comment="本次人工恢复的理由")
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="完成恢复的原始时刻")
    source_path: Mapped[str | None] = mapped_column(String(4096), comment="初次导入时的源文件路径")
    error_code: Mapped[str | None] = mapped_column(String(64), comment="可安全展示的操作错误码")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="发布操作预留的原始时刻")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="最近一次发布状态变更的原始时刻")


class CognitionVersion(BusinessRecordColumns, PublicationBase):
    __tablename__ = "cognition_versions"
    __table_args__ = {"comment": "Git 受管认知版本的数据库投影"}

    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="认知版本编号")
    version_number: Mapped[int] = mapped_column(unique=True, comment="单调递增的认知版本序号")
    git_commit: Mapped[str] = mapped_column(String(40), unique=True, comment="保存该认知版本的 Git 提交")
    content_sha256: Mapped[str] = mapped_column(String(64), comment="该版本认知正文摘要")
    manifest_sha256: Mapped[str] = mapped_column(String(64), comment="该版本清单摘要")
    parent_version_id: Mapped[str | None] = mapped_column(ForeignKey("cognition_versions.ID"), comment="上一版本编号")
    operation_id: Mapped[str] = mapped_column(ForeignKey(PublicationOperation.id), unique=True, comment="创建此版本的发布操作编号")
    operation_type: Mapped[str] = mapped_column(String(16), comment="初始导入、发布或回退类型")
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id), unique=True, comment="构成版本来源的候选规则编号")
    rollback_target_version_id: Mapped[str | None] = mapped_column(ForeignKey("cognition_versions.ID"), comment="回退操作所选择的目标版本编号")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="版本投影写入的原始时刻")


class CognitionState(BusinessAuditColumns, PublicationBase):
    __tablename__ = "cognition_state"
    __table_args__ = (
        CheckConstraint('"ID" = 1 AND active_version_id <> pending_version_id'),
        {"comment": "正式认知及待生效认知的指针"},
    )

    id: Mapped[int] = mapped_column("ID", primary_key=True, autoincrement=False, comment="单例状态主键，固定为 1")
    active_version_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionVersion.id), comment="当前正式生效的认知版本编号")
    pending_version_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionVersion.id), comment="等待单独授权生效的认知版本编号")
    generation: Mapped[int] = mapped_column(default=1, nullable=False, comment="指针更新使用的乐观锁版本")
    __mapper_args__ = {"version_id_col": generation}


class StateOperation(BusinessRecordColumns, PublicationBase):
    __tablename__ = "cognition_state_operations"
    __table_args__ = (
        CheckConstraint("action IN ('activate','withdraw')"),
        CheckConstraint("state IN ('prepared','activated','withdrawn','cancelled')"),
        {"comment": "认知生效或撤销待生效版本操作"},
    )

    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="状态切换操作编号")
    action: Mapped[str] = mapped_column(String(16), comment="待生效版本的生效或撤销命令")
    state: Mapped[str] = mapped_column(String(16), comment="状态切换事务的当前阶段")
    version_id: Mapped[str] = mapped_column(ForeignKey(CognitionVersion.id), comment="目标待生效版本编号")
    expected_git_commit: Mapped[str | None] = mapped_column(String(40), comment="执行前预期的 Git 提交")
    new_git_commit: Mapped[str] = mapped_column(String(40), comment="执行后预期的 Git 提交")
    plan_digest: Mapped[str] = mapped_column(String(64), comment="本人核对并确认的状态切换计划摘要")
    actor: Mapped[str] = mapped_column(String(32), comment="已授权的操作人或入口")
    reason: Mapped[str] = mapped_column(String(1000), comment="本人填写的状态切换理由")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="状态切换操作预留的原始时刻")
    recovery_reason: Mapped[str | None] = mapped_column(String(1000), comment="人工处理卡住操作的理由")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), comment="状态切换或恢复结束的原始时刻")


class PublicationEvent(BusinessRecordColumns, PublicationBase):
    __tablename__ = "cognition_publication_events"
    __table_args__ = (
        UniqueConstraint("operation_id", "action"),
        {"comment": "认知发布、生效及导出审计事件"},
    )

    id: Mapped[str] = mapped_column("ID", String(36), primary_key=True, comment="认知治理事件编号")
    operation_id: Mapped[str | None] = mapped_column(ForeignKey(PublicationOperation.id), comment="关联发布操作编号")
    version_id: Mapped[str] = mapped_column(ForeignKey(CognitionVersion.id), index=True, comment="本事件关联的认知版本编号")
    action: Mapped[str] = mapped_column(String(16), comment="可信业务逻辑记录的事件类型")
    previous_version_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionVersion.id), comment="事件发生前的认知版本编号")
    proposal_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionProposal.id), comment="关联的认知候选编号")
    review_event_id: Mapped[str | None] = mapped_column(ForeignKey(CognitionReviewEvent.id), comment="对应的人工审核事件编号")
    actor: Mapped[str] = mapped_column(String(32), comment="记录此事件的可信操作入口")
    reason: Mapped[str] = mapped_column(String(1000), comment="触发该事件的人工理由")
    export_sha256: Mapped[str | None] = mapped_column(String(64), comment="导出内容摘要")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), comment="审计事件产生的原始时刻")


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
        raise ReviewRequired("Proposal is not approved for publication")
    if session.scalar(select(CognitionVersion.id).where(CognitionVersion.proposal_id == proposal_id)):
        raise PublicationConflict("Proposal has already been published")
    if row.base_git_commit != baseline.commit or row.base_cognition_hash != baseline.manifest.content_sha256:
        raise PublicationConflict("Proposal baseline changed; reanalysis and review are required")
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
        raise ReviewRequired("A new approval with a bound proposal digest is required")
    review, binding = reviews[0]
    fingerprint = proposal_digest(row)
    if (binding.proposal_digest != fingerprint or binding.base_git_commit != baseline.commit
            or binding.base_content_sha256 != baseline.manifest.content_sha256
            or review.created_at != row.reviewed_at or not review.reason.strip()):
        raise ReviewRequired("Proposal content or approval no longer matches the reviewed record")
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
            raise PublicationUnavailable("Publication database unavailable; check migration and connectivity") from None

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
                        raise PublicationConflict("A publication operation is already running")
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
                raise PublicationUnavailable("Publication database coordination unavailable") from None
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
                    raise PublicationConflict("A publication operation is already running") from None
                yield None
            finally:
                os.close(descriptor)
        else:
            raise PublicationError("Unsupported publication database dialect")

    def migrate(self, reason: str | None = None, *, repo: GitRepository | None = None) -> None:
        with self.lock() as connection:
            try:
                with (connection.begin() if connection is not None else self.engine.begin()) as transaction:
                    bind = connection if connection is not None else transaction
                    tables = set(inspect(bind).get_table_names())
                    if not {"personal_memory", "decision_runs", "cognition_proposals",
                            "cognition_review_events"}.issubset(tables):
                        raise PublicationError("Initialize V0.5 memory and evolution before V0.6")
                    if upgrade_legacy_feedback_table(bind, Memory.__table__):
                        upgrade_business_tables(bind, (Memory.__table__,))
                    revisions = (set(bind.execute(select(SchemaRevision.__table__.c.revision)).scalars())
                                 if SchemaRevision.__tablename__ in tables else set())
                    if revisions == {1, 2}:
                        if not set(PublicationBase.metadata.tables) <= tables:
                            raise RecoveryRequired("Missing managed state tables")
                        state_columns = {column["name"] for column in inspect(bind).get_columns("cognition_state")}
                        state_id = '"ID"' if "ID" in state_columns else "id"
                        if bind.exec_driver_sql(f"SELECT {state_id} FROM cognition_state").scalar_one_or_none() != 1:
                            raise RecoveryRequired("Missing managed state")
                        upgrade_business_tables(
                            bind, (*EvolutionBase.metadata.sorted_tables, *PublicationBase.metadata.sorted_tables),
                            legacy_only=True,
                        )
                        return
                    if revisions and revisions != {1}:
                        raise PublicationError("Unsupported publication schema revision")
                    proposal_columns = {column["name"] for column in inspect(bind).get_columns("cognition_proposals")}
                    if revisions == {1} or "ID" not in proposal_columns:
                        # The v2 initializer needs the current IDs for its queries and foreign keys.
                        upgrade_business_tables(bind, (
                            *EvolutionBase.metadata.sorted_tables,
                            *(table for table in PublicationBase.metadata.sorted_tables if table.name in tables),
                        ), legacy_only=True)
                    PublicationBase.metadata.create_all(bind)
                    if not revisions and bind.dialect.name == "postgresql":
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
                    with Session(bind) as session:
                        if self.active(session):
                            raise RecoveryRequired("Resolve pending writes before migration")
                        latest = self.latest(session)
                        if latest and repo is None:
                            raise RecoveryRequired("Migration requires the managed repository")
                        if repo is not None:
                            head = repo.head(permit_missing=True)
                            if head != (latest.git_commit if latest else None):
                                raise RecoveryRequired("Migration baseline mismatch")
                            if head:
                                for version in repo.chain(head):
                                    self.check_projection(session, version, session.get(
                                        CognitionVersion, str(version.manifest.version_id)))
                                if repo.head() != head:
                                    raise RecoveryRequired("Migration baseline changed")
                        active_id = latest.id if latest else None
                    bind.execute(CognitionState.__table__.insert().values(ID=1, active_version_id=active_id))
                    for revision in sorted({1, 2} - revisions):
                        bind.execute(SchemaRevision.__table__.insert().values(
                            revision=revision, applied_at=utc_now(), reason=reason))
            except SQLAlchemyError:
                raise PublicationError("Publication migration failed; check backup and database permissions") from None

    @staticmethod
    def active(session: Session) -> PublicationOperation | None:
        return session.scalar(select(PublicationOperation).where(PublicationOperation.active_slot == 1))

    @staticmethod
    def ensure_ready(session: Session) -> None:
        if session.scalar(select(SchemaRevision.revision).where(SchemaRevision.revision == 2)) is None:
            raise PublicationError("Run the revision 2 publication migration before using managed cognition")

    @staticmethod
    def update_state(op: PublicationOperation, state: str, error: str | None = None) -> None:
        op.state = state
        op.active_slot = 1 if state in {"prepared", "ref_updated", "recovery_required"} else None
        op.error_code = error
        op.updated_at = utc_now()

    def latest(self, session: Session) -> CognitionVersion | None:
        return session.scalar(select(CognitionVersion).order_by(CognitionVersion.version_number.desc()).limit(1))

    @staticmethod
    def pointers(session):
        state = session.get(CognitionState, 1)
        if state is None:
            raise RecoveryRequired("Cognition state is missing")
        return state

    def formal(self, session):
        key = self.pointers(session).active_version_id
        if key is None:
            return None
        row = session.get(CognitionVersion, key)
        if row is None:
            raise RecoveryRequired("Missing active version")
        return row

    def next_number(self, session):
        if self.pointers(session).pending_version_id:
            raise PublicationConflict("Activate or withdraw the pending version first")
        latest = self.latest(session)
        return latest.version_number + 1 if latest else 1

    @staticmethod
    def switching(session):
        return session.scalar(select(StateOperation).where(StateOperation.state == "prepared"))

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
        # A publication number can be skipped only by an explicitly withdrawn sibling.
        parent = session.get(CognitionVersion, row.parent_version_id) if row.parent_version_id else None
        if row.parent_version_id and (not parent or parent.git_commit != manifest.parent_git_commit):
            raise RecoveryRequired("Missing publication parent")
        previous_number = parent.version_number if parent else 0
        gap = row.version_number - previous_number - 1
        if gap:
            skipped = session.scalars(select(CognitionVersion.id).where(
                CognitionVersion.version_number > previous_number,
                CognitionVersion.version_number < row.version_number,
                CognitionVersion.parent_version_id == row.parent_version_id,
                CognitionVersion.id.in_(select(StateOperation.version_id).where(
                    StateOperation.action == "withdraw", StateOperation.state == "withdrawn")),
            )).all()
            if len(skipped) != gap:
                raise RecoveryRequired("Unexplained publication sequence gap")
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
            raise RecoveryRequired("recovery_required: Git version does not match the prepared operation")
        version_id = str(manifest.version_id)
        existing = session.get(CognitionVersion, version_id)
        if op.state == "finalized":
            self.check_projection(session, version, existing)
            return
        if existing is not None:
            raise RecoveryRequired("recovery_required: prepared version already exists with an incomplete ledger")
        previous = self.formal(session)
        if manifest.version_number != self.next_number(session):
            raise RecoveryRequired("Unexpected publication sequence")
        if (previous.git_commit if previous else None) != op.expected_git_commit:
            raise RecoveryRequired("recovery_required: expected database predecessor is missing")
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
                raise RecoveryRequired("recovery_required: the reviewed proposal changed")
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
        self.pointers(session).pending_version_id = version_id
        self.update_state(op, "finalized")


def as_id(value) -> str | None:
    return str(value) if value is not None else None


def manifest_for(operation: PublicationOperation) -> Manifest:
    return Manifest.model_validate_json(canonical(operation.manifest))
