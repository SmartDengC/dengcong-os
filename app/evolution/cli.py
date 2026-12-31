"""Owner-operated local evolution migration and review."""
import argparse
import asyncio
import json
import sys

from app.agent.service import ChatModel
from app.cognition.publication import cognition_mode, configured_service
from app.cognition.review import managed_review
from app.cognition.service import PublicationError
from app.cognition.store import reviewed_data_digest
from app.evolution.graph import propose

from app.evolution.service import checked_id, configured_store, current_snapshot, require_evolution, safe_text
from app.evolution.store import EvolutionError
from app.time_format import format_timestamps


def _show(value: dict) -> None:
    print(json.dumps(format_timestamps(value), ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create only the evolution tables and indexes in the selected database")
    list_parser = commands.add_parser("list")
    list_parser.add_argument("--status", choices=["pending_review", "approved_pending_publication", "rejected", "stale", "published"])
    list_parser.add_argument("--limit", type=int, default=10)
    for command in ("show", "approve", "reject"):
        commands.add_parser(command).add_argument("proposal_id")
    commands.add_parser("reanalyze").add_argument("feedback_id")
    args = parser.parse_args(argv)

    try:
        if args.command in ("approve", "reject"):
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise EvolutionError("Review requires an interactive local terminal")
            require_evolution()
        if args.command == "reanalyze":
            require_evolution()
            try:
                model = ChatModel.from_env()
            except ValueError:
                raise EvolutionError("Evolution model configuration or authorization is unavailable") from None
            _show(asyncio.run(propose(args.feedback_id, configured_store(), model, current_snapshot, reanalyze=True)))
            return 0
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
            reason = safe_text(reason, 1000)
            if cognition_mode() == "managed":
                with managed_review(configured_service()) as review:
                    reviewed = review.record(store, proposal_id, args.command, reason, reviewed_data_digest(proposal))
            else:
                snapshot = current_snapshot() if args.command == "approve" else None
                reviewed = store.review(proposal_id, args.command, reason,
                                        current_cognition_hash=snapshot.content_sha256 if snapshot else None)
            _show(reviewed)
            if reviewed["status"] == "stale":
                print("Skill content changed. Run proposal analysis again before approval.", file=sys.stderr)
                return 1
    except (EvolutionError, PublicationError, EOFError, KeyboardInterrupt) as error:
        message = str(error) if isinstance(error, (EvolutionError, PublicationError)) else "Review cancelled"
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
