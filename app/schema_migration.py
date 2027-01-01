"""In-place upgrade of legacy records to the common business columns."""
from datetime import datetime, timezone

from sqlalchemy import bindparam, inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateColumn, SetColumnComment, SetTableComment

from app.database import ACTOR_FIELDS, CREATION_FIELDS, UPDATE_FIELDS, audit_actor, creation_time
from app.time_format import beijing_time


AUDIT_COLUMNS = (
    "ENABLE", "SEQUENCE", "REMARK", "CREATE_TIME", "UPDATE_TIME", "CREATE_USER", "UPDATE_USER", "DELETED",
)
SQLITE_UNSET_CREATE_TIME = "'__migration_create_time_unset__'"


def _backfill_audit(bind, table, added_at):
    keys = list(table.primary_key.columns)
    source_names = dict.fromkeys((*CREATION_FIELDS, *UPDATE_FIELDS, *ACTOR_FIELDS))
    sources = [table.c[name] for name in source_names if name in table.c]
    rows = bind.execute(select(*keys, *sources)).mappings()
    values = []
    for row in rows:
        updates = [beijing_time(row[name]) for name in UPDATE_FIELDS if row.get(name)]
        created = creation_time(row, min(updates, default=added_at))
        modified = max([beijing_time(created), *updates])
        actor = audit_actor(row) or "legacy_migration"
        values.append({
            **{f"pk_{column.name}": row[column.name] for column in keys},
            "audit_created": created, "audit_modified": modified, "audit_sequence": created.microsecond,
            "audit_actor": actor,
        })
    if values:
        bind.execute(
            table.update().where(*(column == bindparam(f"pk_{column.name}") for column in keys)).values(
                CREATE_TIME=bindparam("audit_created"), UPDATE_TIME=bindparam("audit_modified"),
                SEQUENCE=bindparam("audit_sequence"), CREATE_USER=bindparam("audit_actor"),
                UPDATE_USER=bindparam("audit_actor"),
            ),
            values,
        )


def upgrade_business_tables(bind, tables, *, legacy_only=False):
    """Keep table identities and primary keys; PostgreSQL and SQLite keep FK targets on a rename."""
    quote = bind.dialect.identifier_preparer.quote
    inspector = inspect(bind)
    added_at = datetime.now(timezone.utc).replace(microsecond=0)
    for table in tables:
        name = quote(table.name)
        columns = {column["name"] for column in inspector.get_columns(table.name)}
        if legacy_only and columns == set(table.c.keys()):
            continue
        if bind.dialect.name == "sqlite" and not bind.connection.driver_connection.in_transaction:
            bind.exec_driver_sql("BEGIN")
        if "ID" in table.c and "ID" not in columns:
            # Columns already named ID by an earlier revision take no action here.
            key = next(column for column in table.primary_key if column.name == "ID")
            legacy = next(candidate for candidate in ("id", "request_id") if candidate in columns)
            bind.exec_driver_sql(f'ALTER TABLE {name} RENAME COLUMN {quote(legacy)} TO {quote(key.name)}')
        needs_backfill = "CREATE_TIME" not in columns
        for field in AUDIT_COLUMNS:
            if field in columns:
                continue
            definition = str(CreateColumn(table.c[field]).compile(dialect=bind.dialect))
            if field == "CREATE_TIME":
                if bind.dialect.name == "sqlite":
                    # SQLite requires a constant default to add NOT NULL to a populated table.
                    definition += f" DEFAULT {SQLITE_UNSET_CREATE_TIME}"
                else:
                    definition = definition.removesuffix(" NOT NULL")
            bind.exec_driver_sql(f"ALTER TABLE {name} ADD COLUMN {definition}")
        if needs_backfill:
            _backfill_audit(bind, table, added_at)
            if bind.dialect.name == "postgresql":
                bind.exec_driver_sql(f'ALTER TABLE {name} ALTER COLUMN "CREATE_TIME" SET NOT NULL')
            else:
                # Preserve the same insert requirement as a fresh SQLite table without rebuilding it.
                trigger = quote(f"require_{table.name}_create_time")
                bind.exec_driver_sql(
                    f'CREATE TRIGGER {trigger} BEFORE INSERT ON {name} '
                    f'WHEN NEW."CREATE_TIME" = {SQLITE_UNSET_CREATE_TIME} '
                    "BEGIN SELECT RAISE(ABORT, 'CREATE_TIME is required'); END"
                )
        if bind.dialect.supports_comments:
            bind.execute(SetTableComment(table))
            for column in table.columns:
                bind.execute(SetColumnComment(column))


def upgrade_legacy_feedback_table(bind, table):
    """Apply the revision 6 shape to an existing memory or analysis table."""
    name = table.name
    postgres = bind.dialect.name == "postgresql"
    update_type = "TIMESTAMP(0) WITHOUT TIME ZONE" if postgres else "DATETIME"
    columns = {column["name"] for column in inspect(bind).get_columns(name)}
    if set(table.c.keys()) <= columns:
        return False
    if not {"id", "created_at"} <= columns:
        raise SQLAlchemyError("Unsupported legacy feedback schema")
    memory = name == "personal_memory"
    deleted_check = "" if memory else (
        ' CONSTRAINT ck_analysis_deleted_inactive CHECK ("DELETED" = 0 OR active_slot IS NULL)'
    )
    if not postgres and not bind.connection.driver_connection.in_transaction:
        bind.exec_driver_sql("BEGIN")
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
    return True
