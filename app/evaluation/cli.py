"""Local operator CLI for private decision evaluation."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from app.agent.service import ChatModel
from app.cognition.patch import terminal_text
from app.cognition.service import PublicationError
from app.evaluation import calibration, dataset, runner, scoring
from app.evaluation.models import CaseInput, EvaluationError, FrozenEvidence, Label, Rubric, fingerprint
from app.evaluation.store import configured_evaluation, reason_text, require_evaluation, require_model_calls
from app.time_format import format_timestamps

WRITES = {
    "init", "import-decision", "import-case", "confirm-case", "create-dataset", "freeze-dataset",
    "run", "resume", "label-prospective", "review", "submit-feedback", "retire-case",
}


def _print(value: dict) -> None:
    print(terminal_text(json.dumps(format_timestamps(value), ensure_ascii=False, indent=2)))


def _terminal() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise EvaluationError("Use a private interactive terminal")


def _confirm(action: str, target: str, plan: dict, *, reason: str | None = None) -> str:
    reason = reason_text(input("Reason: ") if reason is None else reason)
    command = f"{action} {target} {fingerprint(plan)}"
    if input(f"Type '{command}' to confirm: ") != command:
        raise EvaluationError("Operation cancelled")
    return reason


def _model():
    require_model_calls()
    try:
        return ChatModel.from_env()
    except ValueError:
        raise EvaluationError("Configured evaluation model unavailable; check authorization and model settings") from None


def _document(path: Path, model):
    return dataset.validate(model, dataset.load_json(path))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    for name in ("cases", "runs"):
        sub = commands.add_parser(name)
        sub.add_argument("--limit", type=int, default=20)
    imported = commands.add_parser("import-case")
    imported.add_argument("--file", type=Path, required=True)
    imported.add_argument("--revises")
    imported.add_argument("--source-run")
    historical = commands.add_parser("import-decision")
    historical.add_argument("memory_id")
    historical.add_argument("--question", required=True)
    historical.add_argument("--group", required=True)
    show = commands.add_parser("case-show")
    show.add_argument("case_id")
    show.add_argument("--show-label", action="store_true")
    confirm = commands.add_parser("confirm-case")
    confirm.add_argument("case_id")
    confirm.add_argument("--label", type=Path)
    collection = commands.add_parser("create-dataset")
    collection.add_argument("--name", required=True)
    collection.add_argument("--purpose", choices=["development", "holdout", "prospective"], required=True)
    collection.add_argument("--case", action="append", required=True)
    collection.add_argument("--bundle", type=Path)
    collection.add_argument("--revises")
    freeze = commands.add_parser("freeze-dataset")
    freeze.add_argument("dataset_id")
    for name in ("run-preview", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--dataset", required=True)
        sub.add_argument("--version", required=True)
        sub.add_argument("--context-mode", choices=["cognition_only", "frozen_context"], default="cognition_only")
        sub.add_argument("--repeats", type=int, default=1)
        sub.add_argument("--max-calls", type=int)
        if name == "run":
            sub.add_argument("--request-id")
    for name in ("resume", "report", "calibration-preview"):
        sub = commands.add_parser(name)
        sub.add_argument("run_id")
        if name == "report":
            sub.add_argument("--show-private", action="store_true")
    comparison = commands.add_parser("compare")
    comparison.add_argument("run_a_id")
    comparison.add_argument("run_b_id")
    comparison.add_argument("--show-pairs", action="store_true")
    prospective = commands.add_parser("label-prospective")
    prospective.add_argument("case_id")
    prospective.add_argument("--file", type=Path, required=True)
    review = commands.add_parser("review")
    review.add_argument("result_id")
    review.add_argument("--file", type=Path, required=True)
    feedback = commands.add_parser("submit-feedback")
    feedback.add_argument("result_id")
    retirement = commands.add_parser("retire-case")
    retirement.add_argument("case_id")
    return parser


def _bundle(path: Path | None) -> dict:
    if path is None:
        return {}
    raw = dataset.load_json(path)
    if not isinstance(raw, dict) or len(raw) > 50 or any(not isinstance(rows, list) or len(rows) > 8 for rows in raw.values()):
        raise EvaluationError("Bundle must map case revision IDs to at most eight fixed evidence entries")
    return {key: [dataset.validate(FrozenEvidence, item) for item in entries] for key, entries in raw.items()}


def _dataset_commands(store, name, args):
    if name == "init":
        plan = {"schema_revision": 1, "dialect": store.engine.dialect.name}
        _print(plan)
        store.migrate(_confirm(name, "1", plan))
        return {"initialized": True, **plan}
    if name == "cases":
        return {"cases": dataset.cases(store, args.limit)}
    if name == "case-show":
        if args.show_label:
            _terminal()
        return dataset.case_show(store, args.case_id, show_label=args.show_label)
    if name in {"import-case", "import-decision"}:
        if name == "import-case":
            value = _document(args.file, CaseInput)
            source, run_source, previous = None, args.source_run, args.revises
        else:
            value = dataset.decision_draft(store, args.memory_id, question=args.question, group_id=args.group)
            source, run_source, previous = args.memory_id, None, None
        plan = {"case": value.model_dump(mode="json"), "source": source, "source_run": run_source, "revises": previous}
        _print(plan)
        _confirm(name, source or previous or "draft", plan)
        return dataset.import_case(store, value, source_memory_id=source, source_run_id=run_source, revises=previous)
    if name == "confirm-case":
        draft = dataset.case_show(store, args.case_id, show_label=True)
        override = _document(args.label, Label) if args.label else None
        plan = {"draft": draft, "label_override": override.model_dump(mode="json") if override else None}
        _print(plan)
        reason = _confirm(name, args.case_id, plan)
        return dataset.confirm_case(store, args.case_id, reason, expected=fingerprint(draft), label_override=override)
    if name == "create-dataset":
        packages = _bundle(args.bundle)
        plan = {"name": args.name, "purpose": args.purpose, "cases": args.case, "revises": args.revises,
                "packages": {key: [part.model_dump(mode="json") for part in parts] for key, parts in packages.items()}}
        _print(plan)
        _confirm(name, args.revises or args.purpose, plan)
        return dataset.create_dataset(store, name=args.name, purpose=args.purpose, case_ids=args.case,
                                      packages=packages, revises=args.revises)
    if name == "freeze-dataset":
        plan = dataset.dataset_show(store, args.dataset_id, private=True)
        _print(plan)
        reason = _confirm(name, args.dataset_id, plan)
        signed = {key: value for key, value in plan.items() if key not in {"review_contents", "dataset_hash", "frozen_at"}}
        return dataset.freeze_dataset(store, args.dataset_id, reason, expected=fingerprint(signed))
    if name == "label-prospective":
        shown = dataset.case_show(store, args.case_id)
        case_info = {key: value for key, value in shown.items() if key != "label_confirmed"}
        label = _document(args.file, Label)
        plan = {"case": shown, "label": label.model_dump(mode="json")}
        _print(plan)
        reason = _confirm(name, args.case_id, plan)
        return dataset.label_prospective(store, args.case_id, label, reason, expected=fingerprint(case_info))
    if name == "retire-case":
        shown = dataset.case_show(store, args.case_id)
        _print(shown)
        return calibration.retire_case(store, args.case_id, _confirm(name, args.case_id, shown))
    raise EvaluationError("Unsupported dataset command")


def _run_commands(store, name, args):
    if name in {"run-preview", "run"}:
        model = _model() if name == "run" else SimpleNamespace(
            model=os.getenv("DENGCONG_LLM_MODEL", "unconfigured"),
            endpoint=os.getenv("DENGCONG_LLM_URL", "unconfigured"),
        )
        identity = runner.model_identity(model)
        plan = runner.plan_run(store, args.dataset, args.version, identity,
                               context_mode=args.context_mode, repeats=args.repeats, max_calls=args.max_calls)
        if name == "run-preview":
            return plan
        _print(plan)
        reason = _confirm(name, args.dataset, plan)
        row = runner.prepare(store, plan, reason, request_id=args.request_id)
        return asyncio.run(runner.execute(store, row["run_id"], model, identity))
    if name == "resume":
        model = _model()
        approval = runner.approval_for_resume(store, args.run_id)
        _print(approval)
        _confirm(name, args.run_id, approval)
        return asyncio.run(runner.execute(store, args.run_id, model, runner.model_identity(model), approval=approval))
    if name == "runs":
        return {"runs": runner.list_runs(store, args.limit)}
    if name == "report":
        if args.show_private:
            _terminal()
        return scoring.report(store, args.run_id, private=args.show_private)
    if name == "compare":
        if args.show_pairs:
            _terminal()
        return scoring.compare(store, args.run_a_id, args.run_b_id, private=args.show_pairs)
    if name == "calibration-preview":
        _terminal()
        return calibration.calibration_preview(store, args.run_id)
    target = calibration.target_view(store, args.result_id)
    if name == "review":
        rubric = _document(args.file, Rubric)
        plan = {"target": target, "rubric": rubric.model_dump(mode="json")}
        _print(plan)
        _confirm(name, args.result_id, plan, reason=rubric.reason)
        return calibration.review(store, args.result_id, rubric, expected=fingerprint(target))
    if name == "submit-feedback":
        _print(target)
        body = input("Enter your own calibration feedback: ").strip()
        plan = {"target": target, "feedback": body}
        _print(plan)
        _confirm(name, args.result_id, plan)
        return calibration.submit_feedback(store, args.result_id, body, expected=fingerprint(target))
    raise EvaluationError("Unsupported evaluation command")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    name = args.command
    try:
        if name in WRITES:
            require_evaluation()
            _terminal()
        store = configured_evaluation()
        if name in {"init", "cases", "case-show", "import-case", "import-decision", "confirm-case",
                    "create-dataset", "freeze-dataset", "label-prospective", "retire-case"}:
            result = _dataset_commands(store, name, args)
        else:
            result = _run_commands(store, name, args)
        _print(result)
        return int(name in {"run", "resume"} and result["status"] != "completed")
    except (EvaluationError, PublicationError, EOFError, KeyboardInterrupt) as error:
        message = str(error) if isinstance(error, (EvaluationError, PublicationError)) else "Operation cancelled"
        print(terminal_text(message), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
