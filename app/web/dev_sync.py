"""Guarded one-way sync from production DB + cognition repo into the local dev database."""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from sqlalchemy import MetaData, create_engine

from app.cognition.repository import safe_absolute
from app.web.security import WebError

PROD_DB_NAME = "dengcong-os"
DEFAULT_DEV_DB = "dengcong-os-dev"
DEFAULT_SSH_HOST = "ubuntu@132.232.242.223"
DEFAULT_REMOTE_COG_REPO = "/home/ubuntu/dengcong-cognition-restored.git"


def _db_name(url: str) -> str:
    try:
        return urlsplit(url.strip()).path.lstrip("/")
    except ValueError:
        return ""


def _psycopg_url(url: str) -> str:
    value = url.strip()
    if value.startswith("postgresql+psycopg://"):
        return "postgresql://" + value.removeprefix("postgresql+psycopg://")
    return value


def _allowed_dev_db() -> str:
    name = os.getenv("DENGCONG_DEV_SYNC_TARGET_DB", DEFAULT_DEV_DB).strip() or DEFAULT_DEV_DB
    if name in {PROD_DB_NAME, "postgres", "template0", "template1"}:
        return ""
    return name


def dev_sync_status() -> dict:
    flag = os.getenv("DENGCONG_ENABLE_DEV_SYNC") == "1"
    target_url = os.getenv("DENGCONG_DATABASE_URL", "").strip()
    source_url = os.getenv("DENGCONG_PROD_DATABASE_URL", "").strip()
    target_db = _db_name(target_url)
    source_db = _db_name(source_url)
    allowed_db = _allowed_dev_db()
    cog_repo = os.getenv("DENGCONG_COGNITION_REPO", "").strip()
    safe_target = bool(allowed_db and target_db == allowed_db and target_db != PROD_DB_NAME)
    distinct = bool(source_db and target_db and source_db != target_db)
    enabled = bool(flag and safe_target and source_url and distinct and cog_repo)
    return {
        "enabled": enabled,
        "target_db": target_db if safe_target else None,
        "source_configured": bool(source_url and distinct),
        "cognition_repo_configured": bool(cog_repo),
    }


def _sync_cognition_repo(local_repo_raw: str) -> None:
    ssh_host = os.getenv("DENGCONG_SYNC_SSH_HOST", DEFAULT_SSH_HOST).strip() or DEFAULT_SSH_HOST
    remote_repo = os.getenv("DENGCONG_SYNC_REMOTE_COG_REPO", DEFAULT_REMOTE_COG_REPO).strip() or DEFAULT_REMOTE_COG_REPO
    local_repo = safe_absolute(Path(local_repo_raw).expanduser())
    if str(local_repo) in {"/", str(Path.home())}:
        raise WebError(400, "invalid_cognition_repo", "本地认知仓库路径不安全，已拒绝同步。")

    stage = Path(tempfile.mkdtemp(prefix=".cognition-sync-", dir=local_repo.parent))
    backup = None
    try:
        ssh_proc = subprocess.Popen(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_host,
                f"tar -C {shlex.quote(remote_repo)} --exclude='._*' --exclude='.DS_Store' -cf - .",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert ssh_proc.stdout is not None
        tar_proc = subprocess.run(
            ["tar", "-C", str(stage), "-xf", "-"],
            stdin=ssh_proc.stdout,
            capture_output=True,
            timeout=60,
        )
        ssh_proc.stdout.close()
        ssh_err = ssh_proc.stderr.read().decode("utf-8", errors="ignore") if ssh_proc.stderr else ""
        ssh_rc = ssh_proc.wait(timeout=10)
        if ssh_rc != 0 or tar_proc.returncode != 0:
            raise WebError(
                503, "cognition_sync_failed",
                "无法从服务器拉取生产认知仓库，请检查 SSH 免密登录或仓库路径。",
                retryable=True,
            )
        if not (stage / "HEAD").is_file() or not (stage / "dengcong-cognition-repository").is_file():
            raise WebError(503, "cognition_sync_invalid", "拉取的认知仓库内容不完整，已保留原本地仓库。")
        os.chmod(stage, 0o700)
        if local_repo.exists():
            backup = local_repo.parent / f".cognition-old-{os.getpid()}"
            if backup.exists():
                shutil.rmtree(backup)
            local_repo.rename(backup)
        stage.rename(local_repo)
        stage = None
        if backup is not None and backup.exists():
            shutil.rmtree(backup)
            backup = None
        _ = ssh_err
    except WebError:
        raise
    except (OSError, subprocess.SubprocessError):
        raise WebError(503, "cognition_sync_failed", "同步认知仓库时发生异常。", retryable=True) from None
    finally:
        if backup is not None and backup.exists() and not local_repo.exists():
            backup.rename(local_repo)
        if stage is not None and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def sync_prod_to_dev(services) -> dict:
    info = dev_sync_status()
    if not info["enabled"]:
        raise WebError(403, "forbidden", "当前环境未启用生产数据同步，或目标不是受允许的测试数据库。")
    started = monotonic()
    source_url = os.environ["DENGCONG_PROD_DATABASE_URL"].strip()
    target_url = os.environ["DENGCONG_DATABASE_URL"].strip()
    tables_synced, rows_synced = _sync_database(source_url, target_url)
    _sync_cognition_repo(os.environ["DENGCONG_COGNITION_REPO"].strip())

    try:
        version_info = services.publication_factory().doctor()
    except Exception:
        raise WebError(503, "sync_verify_failed", "数据已同步，但本地认知仓库一致性校验未通过。") from None
    if version_info.get("status") != "ok":
        raise WebError(503, "sync_verify_failed", "数据已同步，但本地认知状态异常，请刷新健康检查。")

    return {
        "ok": True,
        "target_db": info["target_db"],
        "tables_synced": tables_synced,
        "rows_synced": rows_synced,
        "version_number": version_info.get("version_number"),
        "git_commit": (version_info.get("git_commit") or "")[:12],
        "duration_ms": round((monotonic() - started) * 1000),
    }


def _sync_database(source_url: str, target_url: str) -> tuple[int, int]:
    target_db = _db_name(target_url)
    source_db = _db_name(source_url)
    if not target_db or target_db != _allowed_dev_db() or target_db == source_db:
        raise WebError(403, "forbidden", "已拒绝：目标数据库不能是生产库。")

    # Reflect schema & FK order from source (read-only).
    src_engine = create_engine(source_url, pool_pre_ping=True, hide_parameters=True)
    dst_engine = create_engine(target_url, pool_pre_ping=True, hide_parameters=True)
    try:
        src_meta = MetaData()
        dst_meta = MetaData()
        with src_engine.connect() as sconn:
            src_meta.reflect(bind=sconn, schema="public")
        with dst_engine.connect() as dconn:
            dst_meta.reflect(bind=dconn, schema="public")
    finally:
        src_engine.dispose()
        dst_engine.dispose()

    def schema_columns(metadata, dialect):
        return {
            table.name: {column.name: (column.type.compile(dialect=dialect), column.computed is not None)
                         for column in table.columns}
            for table in metadata.tables.values()
        }

    src_tables = schema_columns(src_meta, src_engine.dialect)
    dst_tables = schema_columns(dst_meta, dst_engine.dialect)
    if not src_tables:
        raise WebError(503, "source_empty", "生产库未检测到数据表，已取消同步。")
    if src_tables != dst_tables:
        raise WebError(
            409, "schema_mismatch",
            "生产库与测试库表结构不一致，请先对齐表结构或使用本地脚本全量重建。",
        )

    # COPY binary values are positional. Use the same named columns even if a
    # migrated table and a freshly created table have different physical orders.
    ordered = {
        table.name: sql.SQL("{} ({})").format(
            sql.Identifier("public", table.name),
            sql.SQL(", ").join(sql.Identifier(column.name) for column in table.columns if column.computed is None),
        )
        for table in src_meta.sorted_tables
    }
    rows_synced = 0
    try:
        with psycopg.connect(_psycopg_url(source_url), connect_timeout=10) as sconn:
            sconn.read_only = True
            with sconn.transaction():
                with sconn.cursor() as scur:
                    scur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    snapshots: dict[str, bytes] = {}
                    for name, columns in ordered.items():
                        buf = bytearray()
                        with scur.copy(sql.SQL("COPY {} TO STDOUT (FORMAT BINARY)").format(columns)) as cp:
                            for chunk in cp:
                                buf.extend(chunk)
                        snapshots[name] = bytes(buf)

        with psycopg.connect(_psycopg_url(target_url), connect_timeout=10) as dconn:
            with dconn.transaction():
                with dconn.cursor() as dcur:
                    dcur.execute("SELECT current_database()")
                    if dcur.fetchone() != (target_db,):
                        raise WebError(403, "forbidden", "实际连接的数据库与允许的测试库不符，已取消同步。")
                    truncate_list = sql.SQL(", ").join(sql.Identifier("public", name) for name in ordered)
                    dcur.execute(
                        sql.SQL("TRUNCATE TABLE {} RESTART IDENTITY CASCADE").format(truncate_list),
                    )
                    for name, columns in ordered.items():
                        with dcur.copy(sql.SQL("COPY {} FROM STDIN (FORMAT BINARY)").format(columns)) as cp:
                            cp.write(snapshots[name])
                        dcur.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier("public", name)))
                        row = dcur.fetchone()
                        rows_synced += int(row[0]) if row else 0
    except psycopg.Error:
        raise WebError(503, "db_sync_failed", "数据库同步失败，测试库事务已回滚。", retryable=True) from None

    return len(ordered), rows_synced
