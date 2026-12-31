"""Local operator commands for cognition publication."""
import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID

from app.cognition import export
from app.cognition.patch import diff_text, terminal_text
from app.cognition.publication import configured_service, version_metadata
from app.cognition.repository import canonical, digest
from app.cognition.service import PublicationError
from app.time_format import format_timestamps


def _print(data: dict) -> None:
    print(terminal_text(json.dumps(format_timestamps(data), ensure_ascii=False, indent=2)))


def _identifier(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise PublicationError("A full UUID is required") from None


def _gate(name="DENGCONG_ENABLE_PUBLICATION") -> None:
    if os.getenv(name) != "1":
        raise PublicationError(f"Write operation disabled; set {name}=1")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PublicationError("An interactive local terminal is required")


def _confirm(action: str, target: str, fingerprint: str) -> str:
    reason = input("Reason: ").strip()
    if not 1 <= len(reason) <= 1000:
        raise PublicationError("A reason of 1–1000 characters is required")
    confirmation = f"{action} {target} {fingerprint}"
    if input(f"Type '{confirmation}' to confirm: ") != confirmation:
        raise PublicationError("Operation cancelled")
    return reason


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "current", "doctor"):
        commands.add_parser(name)
    bootstrap = commands.add_parser("bootstrap")
    bootstrap.add_argument("--source", type=Path, required=True)
    bootstrap.add_argument("--preview", action="store_true")
    versions = commands.add_parser("versions")
    versions.add_argument("--limit", type=int, default=20)
    for name in ("show", "preview", "publish", "recover", "rollback-preview", "rollback",
                 "activate-preview", "activate", "withdraw-preview", "withdraw"):
        commands.add_parser(name).add_argument("id", type=_identifier)
    for name in ("export-preview", "export"):
        command = commands.add_parser(name)
        command.add_argument("--heading", action="append", default=[])
        if name == "export":
            command.add_argument("--staging", type=Path, required=True)
    args = parser.parse_args(argv)
    action = args.command
    try:
        if action == "init":
            _gate()
            service = configured_service()
            store = service.store
            value = {"schema_revision": 2, "database_dialect": store.engine.dialect.name}
            _print(value)
            reason = _confirm("init", "2", digest(canonical(value)))
            from app.cognition.publication import PublicationService

            PublicationService._validate_reason(reason)
            store.migrate(reason, repo=service.repo)
            _print({"initialized": True, **value})
            return 0
        write = action in {"publish", "recover", "rollback", "activate", "withdraw"} or (action == "bootstrap" and not args.preview)
        if write:
            _gate()
        if action == "export":
            _gate("DENGCONG_ENABLE_SKILL_EXPORT")
        service = configured_service()
        if action == "current":
            _print(version_metadata(service.current()))
        elif action == "versions":
            _print({"versions": service.versions(args.limit)})
        elif action == "show":
            _print(service.detail(args.id, local=True))
        elif action == "doctor":
            result = service.doctor()
            _print(result)
            return int(result["status"] == "recovery_required")
        elif action in {"activate", "withdraw", "activate-preview", "withdraw-preview"}:
            plan = service.transition_plan(action.removesuffix("-preview"), args.id)
            _print(plan)
            if write:
                reason = _confirm(action, args.id, plan["plan_digest"])
                _print(service.transition(action, args.id, plan["plan_digest"], reason))
        elif action == "recover":
            plan = service.operation_info(args.id)
            _print(plan)
            reason = _confirm("recover", args.id, digest(canonical(plan)))
            _print(service.recover(args.id, plan, reason))
        elif action in {"export-preview", "export"}:
            plan = export.preview(service, args.heading)
            _print({"version_id": plan.version_id, "source_sha256": plan.source_sha256,
                    "export_sha256": digest(plan.raw), "plan_digest": plan.fingerprint})
            print(terminal_text(plan.raw.decode()), end="")
            if action == "export":
                stage = export.destination(service, args.staging)
                _print({"staging": str(stage)})
                fingerprint = digest(canonical({"plan": plan.fingerprint, "staging": str(stage)}))
                reason = _confirm("export", plan.version_id, fingerprint)
                _print(export.write_export(service, plan, stage, reason))
        else:
            if action == "bootstrap":
                plan = service.bootstrap_plan(args.source)
                target = plan.source_git_commit
                _print({"target_repository": str(service.repo.path), "matches_source_git": True,
                        "legacy_rules": "legacy_unreviewed"})
            elif action in {"rollback", "rollback-preview"}:
                plan = service.rollback_plan(args.id)
                target = args.id
            else:
                plan = service.preview(args.id)
                target = args.id
            _print(plan.display())
            print(terminal_text(diff_text(plan.before, plan.raw)), end="")
            if write:
                reason = _confirm(action, target, plan.fingerprint)
                _print(service.execute(plan, reason))
    except (PublicationError, EOFError, KeyboardInterrupt, argparse.ArgumentTypeError) as error:
        message = str(error) if isinstance(error, (PublicationError, argparse.ArgumentTypeError)) else "Operation cancelled"
        print(terminal_text(message), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
