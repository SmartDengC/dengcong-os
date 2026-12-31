"""Run or inspect the loopback-bound workbench."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path
from uuid import UUID

import uvicorn
from sqlalchemy.exc import SQLAlchemyError

from app.application import services
from app.cognition.repository import safe_absolute
from app.cognition.service import PublicationError
from app.ops.health import backup_manifest, status
from app.time_format import format_timestamps
from app.web.operations import SCHEMA_REVISION, migrate, pending, reconcile
from app.web.security import WebConfig, WebError
from app.web.server import LOGGER, create_app


def _write(value):
    print(json.dumps(format_timestamps(value), ensure_ascii=False, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "init", "doctor", "backup-manifest", "pending"):
        commands.add_parser(name)
    commands.add_parser("reconcile").add_argument("request_id", type=UUID)
    restore = commands.add_parser("restore-verify")
    restore.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            config = WebConfig.from_env()
            handler = logging.StreamHandler()
            LOGGER.addHandler(handler)
            LOGGER.setLevel(logging.INFO)
            LOGGER.propagate = False
            uvicorn.run(create_app(config), host=config.host, port=config.port, workers=1,
                        access_log=False, proxy_headers=False, server_header=False,
                        timeout_keep_alive=5, log_level="warning")
        elif args.command in {"init", "reconcile"}:
            if os.getenv("DENGCONG_ENABLE_WEB") != "1":
                raise ValueError("Web is disabled; set DENGCONG_ENABLE_WEB=1")
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise ValueError("This operation requires a local interactive terminal")
            engine = services.engine_factory()
            if args.command == "init":
                _write({"schema_revision": SCHEMA_REVISION, "database_dialect": engine.dialect.name})
                confirmation = f"init web-schema-{SCHEMA_REVISION}"
                if input(f"Type '{confirmation}' to confirm: ") != confirmation:
                    raise ValueError("Operation cancelled")
                migrate(engine)
                _write({"initialized": True, "schema_revision": SCHEMA_REVISION})
            else:
                request_id = str(args.request_id)
                confirmation = f"reconcile {request_id}"
                if input(f"Stop Web and check existing history first. Type '{confirmation}': ") != confirmation:
                    raise ValueError("Operation cancelled")
                _write(reconcile(engine, request_id))
        elif args.command == "doctor":
            value = status()
            _write(value)
            return int(not value["ready"])
        elif args.command == "backup-manifest":
            _write(backup_manifest())
        elif args.command == "pending":
            _write({"operations": pending(services.engine_factory())})
        else:
            path = safe_absolute(args.manifest.absolute())
            if not path.is_file() or path.stat().st_size > 8192:
                raise ValueError("Invalid backup manifest")
            try:
                evidence = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                raise ValueError("Invalid backup manifest") from None
            actual = backup_manifest()
            if not isinstance(evidence, dict) or any(evidence.get(key) != actual[key]
                                                    for key in ("format", "version", "schema", "inventory")):
                raise ValueError("Restored database and Git do not match the backup manifest")
            _write({"verified": True, **actual})
    except (ValueError, PublicationError, WebError, SQLAlchemyError, EOFError, KeyboardInterrupt) as error:
        if isinstance(error, WebError):
            message = error.message
        elif isinstance(error, (KeyboardInterrupt, EOFError)):
            message = "Operation cancelled"
        elif isinstance(error, SQLAlchemyError):
            message = "Database unavailable; check local configuration and migration"
        else:
            message = str(error)
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
