#!/usr/bin/env bash
# Sync production database and cognition Git repository (read-only) to the dev environment.
# Production DB (dengcong-os) and cognition repo are never modified.
set -euo pipefail

SSH_HOST="${DENGCONG_SYNC_SSH_HOST:-ubuntu@132.232.242.223}"
PG_CONTAINER="${DENGCONG_SYNC_PG_CONTAINER:-trading-data-postgres-1}"
PROD_DB="${DENGCONG_SYNC_PROD_DB:-dengcong-os}"
DEV_DB="${DENGCONG_SYNC_DEV_DB:-dengcong-os-dev}"
REMOTE_APP_DIR="${DENGCONG_SYNC_REMOTE_APP_DIR:-\$HOME/github/dengcong-os}"
REMOTE_COG_REPO="${DENGCONG_SYNC_REMOTE_COG_REPO:-/home/ubuntu/dengcong-cognition-restored.git}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SNAPSHOT_DIR="$REPO_ROOT/private/dev-snapshot"
MANIFEST_FILE="$SNAPSHOT_DIR/manifest.json"

# Hard safety guard: never allow overwriting the production database.
if [[ -z "$DEV_DB" || "$DEV_DB" == "$PROD_DB" || "$DEV_DB" == "postgres" || "$DEV_DB" == "template0" || "$DEV_DB" == "template1" ]]; then
  echo "Refusing unsafe target database: '$DEV_DB'" >&2
  exit 1
fi

if [[ ! -f "$REPO_ROOT/.env" ]]; then
  echo "Missing $REPO_ROOT/.env" >&2
  exit 1
fi

LOCAL_COG_REPO="$(
  "$REPO_ROOT/.venv/bin/python" - "$REPO_ROOT/.env" <<'PY'
import sys
from pathlib import Path
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        if k.strip() == "DENGCONG_COGNITION_REPO":
            print(v.strip().strip("'\""))
            break
PY
)"

if [[ -z "$LOCAL_COG_REPO" || "$LOCAL_COG_REPO" == "/" || "$LOCAL_COG_REPO" == "$HOME" ]]; then
  echo "Unsafe or empty DENGCONG_COGNITION_REPO in .env: '$LOCAL_COG_REPO'" >&2
  exit 1
fi

mkdir -p "$SNAPSHOT_DIR"
chmod 700 "$SNAPSHOT_DIR"

echo "[1/4] Generating read-only production backup manifest..."
ssh -o BatchMode=yes -o ConnectTimeout=10 "$SSH_HOST" \
  "cd $REMOTE_APP_DIR && \"\$HOME/github/dengcong-os/.venv/bin/python\" -c '
import json, os
from pathlib import Path
for line in Path(\".env\").read_text(encoding=\"utf-8\").splitlines():
    s = line.strip()
    if s and not s.startswith(\"#\") and \"=\" in s:
        k, v = s.split(\"=\", 1)
        os.environ.setdefault(k.strip(), v.strip().strip(\"\\x27\\\"\"))
from app.ops.health import backup_manifest
print(json.dumps(backup_manifest(), ensure_ascii=False, indent=2))
'" > "$MANIFEST_FILE.tmp"
chmod 600 "$MANIFEST_FILE.tmp"
mv "$MANIFEST_FILE.tmp" "$MANIFEST_FILE"

echo "[2/4] Cloning production DB '$PROD_DB' -> '$DEV_DB' inside container '$PG_CONTAINER'..."
ssh -o BatchMode=yes -o ConnectTimeout=10 "$SSH_HOST" bash -s -- "$PG_CONTAINER" "$PROD_DB" "$DEV_DB" <<'SH'
set -euo pipefail
CONTAINER="$1"
PROD_DB="$2"
DEV_DB="$3"

if [[ "$DEV_DB" == "$PROD_DB" || -z "$DEV_DB" ]]; then
  echo "Abort: target DB matches production DB" >&2
  exit 1
fi

PG_USER="$(docker exec "$CONTAINER" printenv POSTGRES_USER)"
PG_USER="${PG_USER:-postgres}"

EXISTS="$(docker exec "$CONTAINER" psql -U "$PG_USER" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$DEV_DB'")"
if [[ "$EXISTS" != "1" ]]; then
  docker exec "$CONTAINER" psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$DEV_DB\" OWNER \"$PG_USER\";"
fi

# Terminate stale connections to the dev database only.
docker exec "$CONTAINER" psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DEV_DB' AND pid <> pg_backend_pid();" >/dev/null

# Stream read-only pg_dump from production DB directly into dev DB (same PG 17 engine).
DUMP_FILE="/tmp/dengcong-sync-$$.dump"
trap 'docker exec "$CONTAINER" rm -f "$DUMP_FILE" >/dev/null 2>&1 || true' EXIT
docker exec "$CONTAINER" pg_dump -U "$PG_USER" -d "$PROD_DB" -Fc --no-owner --no-privileges -f "$DUMP_FILE"
docker exec "$CONTAINER" pg_restore -U "$PG_USER" -d "$DEV_DB" --clean --if-exists --no-owner --no-privileges "$DUMP_FILE"
docker exec "$CONTAINER" rm -f "$DUMP_FILE"
echo "DB_CLONE_OK: $PROD_DB -> $DEV_DB"
SH

echo "[3/4] Mirroring production cognition repo -> $LOCAL_COG_REPO ..."
STAGE_DIR="$(mktemp -d "$(dirname "$LOCAL_COG_REPO")/.cognition-sync.XXXXXX")"
OLD_DIR=""
cleanup_stage() {
  rm -rf "$STAGE_DIR"
  if [[ -n "$OLD_DIR" && -d "$OLD_DIR" && ! -d "$LOCAL_COG_REPO" ]]; then
    mv "$OLD_DIR" "$LOCAL_COG_REPO"
  fi
}
trap cleanup_stage EXIT

ssh -o BatchMode=yes -o ConnectTimeout=10 "$SSH_HOST" \
  "tar -C '$REMOTE_COG_REPO' --exclude='._*' --exclude='.DS_Store' -cf - ." \
  | tar -C "$STAGE_DIR" -xf -

if [[ ! -f "$STAGE_DIR/HEAD" || ! -f "$STAGE_DIR/dengcong-cognition-repository" ]]; then
  echo "Pulled cognition repository looks incomplete; aborting before replacing $LOCAL_COG_REPO" >&2
  exit 1
fi
chmod 700 "$STAGE_DIR"

if [[ -d "$LOCAL_COG_REPO" ]]; then
  OLD_DIR="$(mktemp -u "$(dirname "$LOCAL_COG_REPO")/.cognition-old.XXXXXX")"
  mv "$LOCAL_COG_REPO" "$OLD_DIR"
fi
mv "$STAGE_DIR" "$LOCAL_COG_REPO"
STAGE_DIR=""
if [[ -n "$OLD_DIR" ]]; then
  rm -rf "$OLD_DIR"
  OLD_DIR=""
fi

echo "[4/4] Verifying local DB + cognition repo parity against production manifest..."
"$REPO_ROOT/.venv/bin/python" - "$REPO_ROOT/.env" "$MANIFEST_FILE" <<'PY'
import json, os, sys
from pathlib import Path
from urllib.parse import urlsplit
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))
db_name = urlsplit(os.environ.get("DENGCONG_DATABASE_URL", "")).path.lstrip("/")
if db_name == "dengcong-os":
    raise SystemExit("Refusing to verify against production DB 'dengcong-os'; point local .env to 'dengcong-os-dev' first.")
from app.web import cli
rc = cli.main(["restore-verify", "--manifest", sys.argv[2]])
if rc != 0:
    raise SystemExit(rc)
PY
echo "SYNC_COMPLETE"
