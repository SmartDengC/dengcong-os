"""Separate draft questions from labels and freeze immutable, grouped datasets."""
import json
import os
import unicodedata
from datetime import datetime, time, timezone
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import func, select

from app.cognition.repository import safe_absolute
from app.cognition.service import PublicationError
from app.evaluation.models import (
    BlindCase, Case, CaseInput, CaseLabel, Dataset, DatasetItem, EvaluationError, Exposure, FrozenEvidence,
    Label, Result, aware, check_text, check_untrusted, fingerprint, identifier, iso, uid, utcnow,
)
from app.evaluation.store import EvaluationStore, reason_text
from app.evolution.models import DecisionRun
from app.memory.service import Memory

MAX_FILE = 524_288
MAX_CASES = 50


def normalized(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def load_json(path: Path):
    try:
        path = safe_absolute(path.absolute())
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            import stat

            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise EvaluationError("Evaluation import requires a regular file")
            raw = stream.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise EvaluationError("Evaluation file exceeds the size limit")
        return json.loads(raw.decode("utf-8"), parse_constant=lambda _name: None)
    except (OSError, UnicodeError, ValueError, PublicationError) as error:
        if isinstance(error, EvaluationError):
            raise
        raise EvaluationError("Could not read a bounded UTF-8 evaluation JSON file") from None


def validate(model, raw):
    try:
        return model.model_validate(raw)
    except ValidationError:
        raise EvaluationError("Input does not match the strict evaluation schema") from None


def _case(session, case_revision_id: str) -> Case:
    row = session.get(Case, identifier(case_revision_id))
    if row is None:
        raise EvaluationError("Evaluation case revision not found")
    return row


def _dataset(session, dataset_revision_id: str) -> Dataset:
    row = session.get(Dataset, identifier(dataset_revision_id))
    if row is None:
        raise EvaluationError("Evaluation dataset revision not found")
    return row


def label_for(session, case_revision_id: str) -> CaseLabel | None:
    return session.scalar(select(CaseLabel).where(CaseLabel.case_revision_id == case_revision_id))


def _case_view(row: Case) -> dict:
    return {
        "case_revision_id": row.id, "case_id": row.case_id, "revision": row.revision, "purpose": row.purpose,
        "group_id": row.group_id, "category": row.category, "source_type": row.source_type,
        "source_memory_id": row.source_memory_id, "source_run_id": row.source_run_id,
        "scenario_at": iso(row.scenario_at), "problem": row.problem, "problem_hash": row.problem_hash,
        "known_contaminated": row.known_contaminated, "confirmed_at": iso(row.confirmed_at),
    }


def case_show(store: EvaluationStore, case_revision_id: str, *, show_label: bool = False) -> dict:
    with store.tx() as session:
        row = _case(session, case_revision_id)
        label = label_for(session, row.id)
        return {
            **_case_view(row), "label_confirmed": bool(label and label.confirmed_at),
            **({"label": label.content if label else None} if show_label else {}),
        }


def cases(store: EvaluationStore, limit: int) -> list[dict]:
    if not 1 <= limit <= MAX_CASES:
        raise EvaluationError("limit must be 1–50")
    with store.tx() as session:
        rows = session.scalars(select(Case).order_by(Case.created_at.desc(), Case.id).limit(limit))
        return [{key: value for key, value in _case_view(row).items() if key != "problem"} for row in rows]


def decision_draft(store: EvaluationStore, memory_id: str, *, question: str, group_id: str) -> CaseInput:
    with store.tx() as session:
        row = session.get(Memory, memory_id)
        if row is None or row.kind != "decision" or row.status != "confirmed_decision":
            raise EvaluationError("Only a confirmed historical decision can be imported as a draft")
        options, actual = row.details.get("options"), row.details.get("selected")
        if (not isinstance(options, list) or not 2 <= len(options) <= 8 or actual not in options
                or not all(isinstance(option, str) for option in options)
                or len(set(options)) != len(options)):
            raise EvaluationError("Historical decision does not define unique supported options")
        return validate(CaseInput, {
            "purpose": "development", "group_id": group_id, "category": "历史决策",
            # A date-only historical record cannot authorize evidence that became available later that day.
            "scenario_at": datetime.combine(row.occurred_on, time.min, tzinfo=timezone.utc),
            "known_contaminated": True,
            "problem": {"question": question, "options": [
                {"id": chr(65 + index), "text": value} for index, value in enumerate(options)
            ]},
            "label": {"actual_option_id": chr(65 + options.index(actual)),
                      "reason": "请本人核对并填写当时的实际理由。"},
        })


def import_case(store: EvaluationStore, value: CaseInput, *, source_memory_id: str | None = None,
                source_run_id: str | None = None, revises: str | None = None) -> dict:
    data = value.problem.model_dump(mode="json")
    check_untrusted(data)
    check_text(value.category)
    if value.label:
        value.label.validate_for(value.problem)
        check_text(value.label.model_dump(mode="json"))
    if value.purpose == "prospective" and value.label is not None:
        raise EvaluationError("Prospective labels must be recorded after a prediction is locked")
    if source_memory_id and (value.purpose != "development" or not value.known_contaminated):
        raise EvaluationError("Imported historical decisions are available only for diagnosis")
    with store.write() as session:
        if source_memory_id:
            source = session.get(Memory, source_memory_id)
            if source is None or source.kind != "decision" or source.status != "confirmed_decision":
                raise EvaluationError("Historical decision source is not confirmed")
        if source_run_id and session.get(DecisionRun, source_run_id) is None:
            raise EvaluationError("Linked decision run not found")
        previous = _case(session, revises) if revises else None
        if previous and value.group_id != previous.group_id:
            raise EvaluationError("A case revision must retain its event group")
        if previous and (source_memory_id, source_run_id) != (previous.source_memory_id, previous.source_run_id):
            if source_memory_id is not None or source_run_id is not None:
                raise EvaluationError("A case revision cannot replace its historical sources")
            source_memory_id, source_run_id = previous.source_memory_id, previous.source_run_id
        if source_memory_id and (value.purpose != "development" or not value.known_contaminated):
            raise EvaluationError("Imported historical decisions remain diagnostic")
        case_id = previous.case_id if previous else uid()
        latest = session.scalar(select(func.max(Case.revision)).where(Case.case_id == case_id))
        if previous and previous.revision != latest:
            raise EvaluationError("Revise the latest case revision")
        row = Case(
            id=uid(), case_id=case_id, revision=(latest or 0) + 1, purpose=value.purpose, group_id=value.group_id,
            category=value.category,
            source_type="memory" if source_memory_id else "decision_run" if source_run_id else "operator",
            source_memory_id=source_memory_id, source_run_id=source_run_id,
            scenario_at=aware(value.scenario_at), problem=data, problem_hash=fingerprint(data),
            question_key=fingerprint(normalized(value.problem.question)), known_contaminated=value.known_contaminated,
            created_at=utcnow(),
        )
        session.add(row)
        session.flush()
        if value.label:
            label = value.label.model_dump(mode="json")
            session.add(CaseLabel(id=uid(), case_revision_id=row.id, content=label, label_hash=fingerprint(label),
                                  source="historical_draft" if source_memory_id else "operator_draft"))
        return _case_view(row)


def confirm_case(store: EvaluationStore, case_revision_id: str, reason: str, *, expected: str,
                 label_override: Label | None = None) -> dict:
    reason = reason_text(reason)
    with store.write() as session:
        row = _case(session, case_revision_id)
        draft = label_for(session, row.id)
        current = {**_case_view(row), "label_confirmed": bool(draft and draft.confirmed_at),
                   "label": draft.content if draft else None}
        if row.confirmed_at is not None or fingerprint(current) != expected:
            raise EvaluationError("Case has changed or already been confirmed")
        if row.purpose == "prospective":
            if draft is not None or label_override is not None:
                raise EvaluationError("Prospective cases cannot be labeled before prediction")
        else:
            if label_override is None and (draft is None or draft.source == "historical_draft"):
                raise EvaluationError("Supply the actual operator-verified label and rationale")
            label = label_override or validate(Label, draft.content)
            label.validate_for(validate(BlindCase, row.problem))
            check_text(label.model_dump(mode="json"))
            if label.saw_prediction or label.decided_at and aware(label.decided_at) > utcnow():
                raise EvaluationError("Confirm an independently recorded choice with a valid decision time")
            if draft is None:
                draft = CaseLabel(id=uid(), case_revision_id=row.id, source="operator")
                session.add(draft)
            draft.content = label.model_dump(mode="json")
            draft.label_hash = fingerprint(draft.content)
            draft.confirmed_at, draft.operator = utcnow(), "local_operator"
        row.confirmed_at, row.confirmation_reason = utcnow(), reason
        return _case_view(row)


def create_dataset(store: EvaluationStore, *, name: str, purpose: str, case_ids: list[str],
                   packages: dict[str, list[FrozenEvidence]] | None = None, revises: str | None = None) -> dict:
    check_text(name)
    if (purpose not in {"development", "holdout", "prospective"} or not 1 <= len(name.strip()) <= 200
            or not 1 <= len(case_ids) <= MAX_CASES or len(set(case_ids)) != len(case_ids)):
        raise EvaluationError("A dataset needs a purpose, name, and 1–50 distinct case revisions")
    packages = packages or {}
    if set(packages) - set(case_ids) or any(len(entries) > 8 for entries in packages.values()):
        raise EvaluationError("Frozen evidence must belong to case revisions in this dataset, at most eight each")
    with store.write() as session:
        previous = _dataset(session, revises) if revises else None
        if previous and (previous.purpose != purpose or not previous.frozen_hash):
            raise EvaluationError("Revise a frozen dataset without changing its purpose")
        dataset_id = previous.dataset_id if previous else uid()
        latest = session.scalar(select(func.max(Dataset.revision)).where(Dataset.dataset_id == dataset_id))
        if previous and previous.revision != latest:
            raise EvaluationError("Revise the latest frozen dataset")
        row = Dataset(id=uid(), dataset_id=dataset_id, revision=(latest or 0) + 1, name=name.strip(),
                      purpose=purpose, created_at=utcnow())
        session.add(row)
        session.flush()
        for index, case_id in enumerate(case_ids):
            case = _case(session, case_id)
            retired = is_retired(session, case)
            if case.purpose != purpose and not (purpose == "development" and case.purpose == "holdout" and retired):
                raise EvaluationError("Case purpose does not match dataset split")
            items = [item.model_dump(mode="json") for item in packages.get(case_id, [])]
            check_untrusted({"items": items})
            session.add(DatasetItem(id=uid(), dataset_revision_id=row.id, case_revision_id=case.id,
                                    position=index, evidence=items))
        return {"dataset_revision_id": row.id, "dataset_id": row.dataset_id, "revision": row.revision}


def items_for(session, dataset_revision_id: str):
    return session.execute(
        select(DatasetItem, Case).join(Case, Case.id == DatasetItem.case_revision_id)
        .where(DatasetItem.dataset_revision_id == dataset_revision_id).order_by(DatasetItem.position)
    ).all()


def _same_event(first: Case, second: Case) -> bool:
    return (
        first.group_id == second.group_id or first.question_key == second.question_key
        or bool(first.source_memory_id and first.source_memory_id == second.source_memory_id)
        or bool(first.source_run_id and first.source_run_id == second.source_run_id)
    )


def is_retired(session, case: Case) -> bool:
    related = session.scalars(select(Case).join(Exposure, Exposure.case_revision_id == Case.id)
                              .where(Exposure.action == "retired"))
    return any(_same_event(case, item) for item in related)


def is_superseded(session, case: Case) -> bool:
    return session.scalar(select(Case.id).where(
        Case.case_id == case.case_id, Case.revision > case.revision, Case.confirmed_at.is_not(None),
    ).limit(1)) is not None


def frozen_evidence(case: Case, raw_items: list[dict], *, excluded: set[str] | None = None) -> list[FrozenEvidence]:
    if len(raw_items) > 8:
        raise EvaluationError("Frozen evidence exceeds the case limit")
    result = [validate(FrozenEvidence, item) for item in raw_items]
    sources = {value for value in (case.group_id, case.source_memory_id, case.source_run_id) if value}
    sources |= excluded or set()
    origins = set()
    for entry in result:
        identity = {entry.origin_id, entry.group_id, *entry.derived_from}
        if (sources & identity or entry.available_at > min(aware(case.scenario_at), utcnow())
                or entry.occurred_at > entry.available_at or entry.origin_id in origins):
            raise EvaluationError("Frozen evidence is related, duplicate, or unavailable at the case time")
        origins.add(entry.origin_id)
    return result


def snapshot_dataset(session, row: Dataset, *, freezing: bool = False) -> dict:
    parts = []
    pairs = items_for(session, row.id)
    if not 1 <= len(pairs) <= MAX_CASES:
        raise EvaluationError("A frozen dataset needs 1–50 cases")
    known = {key for _, case in pairs for key in (case.group_id, case.source_memory_id, case.source_run_id) if key}
    for item, case in pairs:
        label = label_for(session, case.id) if freezing and row.purpose != "prospective" else (
            session.get(CaseLabel, item.label_id) if item.label_id else None
        )
        if case.confirmed_at is None or fingerprint(case.problem) != case.problem_hash:
            raise EvaluationError("Confirm the unchanged case revision before freezing")
        if row.purpose != "prospective" and (label is None or label.confirmed_at is None
                or label.case_revision_id != case.id or fingerprint(label.content) != label.label_hash):
            raise EvaluationError("Dataset needs unchanged, operator-confirmed labels")
        if freezing and row.purpose == "holdout" and (case.known_contaminated or is_retired(session, case)):
            raise EvaluationError("A contaminated or retired case cannot enter a holdout dataset")
        entries = frozen_evidence(case, item.evidence, excluded=known)
        for entry in entries:
            if entry.kind == "memory":
                source = session.get(Memory, entry.origin_id)
                if source and (source.kind == "feedback" or aware(source.created_at) > entry.available_at):
                    raise EvaluationError("Frozen memory cannot use feedback or predate the recorded source")
                if session.get(DecisionRun, entry.origin_id):
                    raise EvaluationError("A model decision run is not a confirmed frozen memory source")
        parts.append({
            "case_revision_id": case.id, "case_hash": case.problem_hash, "group_id": case.group_id,
            "source_memory_id": case.source_memory_id, "source_run_id": case.source_run_id,
            "scenario_at": iso(case.scenario_at), "known_contaminated": case.known_contaminated,
            "label_id": label.id if label else None, "label_hash": label.label_hash if label else None,
            "evidence_hash": fingerprint(item.evidence), "evidence_count": len(item.evidence),
        })
    return {"dataset_revision_id": row.id, "dataset_id": row.dataset_id, "revision": row.revision,
            "name": row.name, "purpose": row.purpose, "cases": parts}


def dataset_show(store: EvaluationStore, dataset_revision_id: str, *, private: bool = False) -> dict:
    with store.tx() as session:
        row = _dataset(session, dataset_revision_id)
        if row.frozen_hash:
            data = snapshot_dataset(session, row)
            if row.frozen_hash != fingerprint(data):
                raise EvaluationError("Frozen dataset no longer matches its digest")
        elif private:
            data = snapshot_dataset(session, row, freezing=True)
        else:
            raise EvaluationError("Freeze the dataset first")
        if private:
            data["review_contents"] = [
                {"case_revision_id": case.id, "problem": case.problem, "frozen_evidence": item.evidence}
                for item, case in items_for(session, row.id)
            ]
        return {**data, "dataset_hash": row.frozen_hash, "frozen_at": iso(row.frozen_at)}


def freeze_dataset(store: EvaluationStore, dataset_revision_id: str, reason: str, *, expected: str) -> dict:
    reason = reason_text(reason)
    with store.write() as session:
        row = _dataset(session, dataset_revision_id)
        if row.frozen_hash:
            raise EvaluationError("Dataset revision is immutable once frozen")
        data = snapshot_dataset(session, row, freezing=True)
        if fingerprint(data) != expected:
            raise EvaluationError("Dataset or labels changed after review")
        other = session.execute(
            select(Dataset.purpose, Case).join(DatasetItem, DatasetItem.dataset_revision_id == Dataset.id)
            .join(Case, Case.id == DatasetItem.case_revision_id)
            .where(Dataset.frozen_hash.is_not(None), Dataset.purpose != row.purpose)
        ).all()
        pairs = items_for(session, row.id)
        seen = []
        for (item, case), metadata in zip(pairs, data["cases"]):
            if is_superseded(session, case) or any(_same_event(case, prior) for prior in seen):
                raise EvaluationError("Use one current case per event group, question, or source within a dataset")
            seen.append(case)
            for purpose, existing in other:
                if _same_event(case, existing) and not (
                    row.purpose == "development" and purpose == "holdout" and is_retired(session, existing)
                ):
                    raise EvaluationError("Duplicate question or event group overlaps another split")
            item.label_id = metadata["label_id"]
        row.frozen_hash, row.frozen_at, row.confirmation_reason = expected, utcnow(), reason
        return {"dataset_revision_id": row.id, "dataset_hash": expected, "count": len(pairs)}


def label_prospective(store: EvaluationStore, case_revision_id: str, label: Label, reason: str, *, expected: str) -> dict:
    reason = reason_text(reason)
    check_text(label.model_dump(mode="json"))
    with store.write() as session:
        case = _case(session, case_revision_id)
        if case.purpose != "prospective" or case.confirmed_at is None or label_for(session, case.id):
            raise EvaluationError("Only a confirmed unlabeled prospective case may be labeled")
        if fingerprint(_case_view(case)) != expected:
            raise EvaluationError("Prospective case changed after review")
        first = session.scalar(
            select(Result).join(DatasetItem, DatasetItem.id == Result.item_id)
            .where(DatasetItem.case_revision_id == case.id, Result.status == "predicted")
            .order_by(Result.locked_at, Result.id).limit(1)
        )
        now = utcnow()
        if first is None or label.decided_at is None or not aware(first.locked_at) <= label.decided_at <= now:
            raise EvaluationError("Lock a prediction first and record the actual later decision time")
        label.validate_for(validate(BlindCase, case.problem))
        content = label.model_dump(mode="json")
        label_id = uid()
        session.add(CaseLabel(id=label_id, case_revision_id=case.id, content=content, label_hash=fingerprint(content),
                              source="prospective_operator", operator="local_operator", confirmed_at=now))
        session.add(Exposure(id=uid(), case_revision_id=case.id, result_id=first.id,
                             action="saw_prediction" if label.saw_prediction else "label_confirmed", created_at=now))
        return {"case_revision_id": case.id, "label_id": label_id, "label_hash": fingerprint(content)}
