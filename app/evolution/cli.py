"""Owner-operated local evolution migration and review."""
import argparse
import json
import sys

from app.evolution.service import checked_id, configured_store, current_snapshot, require_evolution, safe_text
from app.evolution.store import EvolutionError


def _show(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create only the evolution tables and indexes in the selected database")
    list_parser = commands.add_parser("list")
    list_parser.add_argument("--status", choices=["pending_review", "approved_pending_publication", "rejected", "stale"])
    list_parser.add_argument("--limit", type=int, default=10)
    for command in ("show", "approve", "reject"):
        commands.add_parser(command).add_argument("proposal_id")
    args = parser.parse_args(argv)

    try:
        if args.command in ("approve", "reject"):
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise EvolutionError("Review requires an interactive local terminal")
            require_evolution()
        store = configured_store()
        if args.command == "init":
            store.initialize()
            _show({"initialized": True})
        elif args.command == "list":
            _show({"proposals": store.list_proposals(args.status, args.limit)})
        else:
            proposal_id = checked_id(args.proposal_id, "proposal_id")
            proposal = store.get_proposal(proposal_id)
            _show(proposal)
            if args.command == "show":
                return 0
            if proposal["status"] != "pending_review":
                raise EvolutionError("Only pending proposals can be reviewed")
            reason = input("Review reason: ").strip()
            if not 1 <= len(reason) <= 1000:
                raise EvolutionError("Review reason must contain 1–1000 characters")
            confirmation = f"{args.command} {proposal_id}"
            if input(f"Type '{confirmation}' to confirm: ") != confirmation:
                raise EvolutionError("Review cancelled")
            cognition_hash = current_snapshot().content_sha256 if args.command == "approve" else None
            reviewed = store.review(
                proposal_id, args.command, safe_text(reason, 1000), current_cognition_hash=cognition_hash,
            )
            _show(reviewed)
            if reviewed["status"] == "stale":
                print("Skill content changed. Run proposal analysis again before approval.", file=sys.stderr)
                return 1
    except (EvolutionError, EOFError, KeyboardInterrupt) as error:
        message = str(error) if isinstance(error, EvolutionError) else "Review cancelled"
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
