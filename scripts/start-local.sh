#!/usr/bin/env bash
# Start the local DengCong OS workbench using .env and the project virtualenv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

if [[ ! -f "$REPO_ROOT/.env" ]]; then
  echo "Missing $REPO_ROOT/.env" >&2
  exit 1
fi

if [[ ! -x "$REPO_ROOT/.venv/bin/python" ]]; then
  echo "Missing virtualenv python at $REPO_ROOT/.venv/bin/python" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
source "$REPO_ROOT/.env"
set +a

# Safety guard: prevent accidentally running local dev against the production DB.
DB_NAME="$("$REPO_ROOT/.venv/bin/python" -c 'import os; from urllib.parse import urlsplit; print(urlsplit(os.environ.get("DENGCONG_DATABASE_URL", "")).path.lstrip("/"))')"
if [[ "$DB_NAME" == "dengcong-os" && "${ALLOW_PROD_DB:-0}" != "1" ]]; then
  echo "Refusing to start local workbench against production DB 'dengcong-os'." >&2
  echo "Switch DENGCONG_DATABASE_URL in .env to 'dengcong-os-dev' (or set ALLOW_PROD_DB=1 if intentional)." >&2
  exit 1
fi

HOST="${DENGCONG_WEB_HOST:-127.0.0.1}"
PORT="${DENGCONG_WEB_PORT:-8765}"
echo "Starting local DengCong OS workbench at http://${HOST}:${PORT}/ (DB: ${DB_NAME:-unknown})"
exec "$REPO_ROOT/.venv/bin/python" -m app.web.cli serve
