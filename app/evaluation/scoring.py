"""Deterministic case-level metrics and paired comparisons. No model access."""
import math
from collections import Counter
from dataclasses import dataclass
from statistics import median

from sqlalchemy import select

from app.evaluation.dataset import is_retired, is_superseded, label_for, normalized, validate
from app.evaluation.models import (
    Attempt, Case, CaseLabel, DatasetItem, Label, Result, Review, Run,
    aware, fingerprint, iso,
)
from app.evaluation.runner import _run, run_view
from app.evaluation.store import EvaluationStore

RUBRIC_VERSION = 1
SCORE_VERSION = "case-first-v1"
RUBRIC_FIELDS = ("rationale", "conditions", "evidence_support", "uncertainty", "fact_inference", "nonfabrication")


@dataclass
class Observation:
    case_revision_id: str
    group_id: str
    result_id: str
    repeat: int
    status: str
    error: str | None
    label: Label | None
    prediction: dict | None
    context: dict | None
    review: dict | None
    exposed: bool
    diagnostic_case: bool
    prediction_hidden: bool
    locked_at: str | None

    @property
    def selected(self):
        return self.prediction["selected_option_id"] if self.prediction else None

    @property
    def scorable(self) -> bool:
        return self.label is not None and self.status != "contaminated" and not self.exposed

    @property
    def exact(self) -> bool:
        return self.scorable and self.selected not in {None, "abstain"} and self.selected == self.label.actual_option_id

    @property
    def acceptable(self) -> bool:
        return self.exact or (self.scorable and self.selected not in {None, "abstain"}
                              and self.selected in self.label.acceptable_option_ids)


def observations(session, row: Run) -> list[Observation]:
    rows = session.execute(
        select(Result, DatasetItem, Case).join(DatasetItem, DatasetItem.id == Result.item_id)
        .join(Case, Case.id == DatasetItem.case_revision_id)
        .where(Result.run_id == row.id).order_by(DatasetItem.position, Result.repeat_index)
    ).all()
    reviews = session.scalars(select(Review).join(Result).where(Result.run_id == row.id)
                              .order_by(Review.result_id, Review.revision))
    latest = {review.result_id: review.rubric for review in reviews}
    labels = {}
    retired = {}
    result = []
    for item, frozen, case in rows:
        prospective = row.plan["purpose"] == "prospective"
        if case.id not in labels:
            stored = label_for(session, case.id) if prospective else session.get(CaseLabel, frozen.label_id)
            labels[case.id] = validate(Label, stored.content) if (
                stored is not None and stored.confirmed_at and stored.case_revision_id == case.id
                and fingerprint(stored.content) == stored.label_hash
            ) else None
            retired[case.id] = is_superseded(session, case) or row.plan["purpose"] == "holdout" and is_retired(session, case)
        label = labels[case.id]
        exposed = retired[case.id] or bool(prospective and label and label.saw_prediction)
        hidden = prospective and label is None
        if prospective and label and item.locked_at and (
            label.decided_at is None or aware(item.locked_at) > aware(label.decided_at)
        ):
            exposed = True
        result.append(Observation(
            case.id, case.group_id, item.id, item.repeat_index, item.status, item.error_code, label,
            None if hidden else item.prediction, None if hidden else item.context,
            None if hidden else latest.get(item.id), exposed, case.known_contaminated, hidden, iso(item.locked_at),
        ))
    return result


def rate(count: int, total: int) -> dict:
    return {"numerator": count, "denominator": total, "value": count / total if total else None}


def _rules(item: Observation) -> tuple[int, int, int]:
    if not item.scorable or not item.label.required_evidence:
        return (0, 0, 0)
    evidence = [part for source in (item.context or {}).get("input", {}).get("sources", {}).values()
                for part in source["items"]]
    cited = set(item.prediction["evidence_ids"]) if item.prediction else set()
    entered = referenced = 0
    for rule in item.label.required_evidence:
        needed = normalized(rule)
        matching = {part["id"] for part in evidence if needed and needed in normalized(part["text"])}
        entered += bool(matching)
        referenced += bool(matching & cited)
    return entered, referenced, len(item.label.required_evidence)


def metrics(items: list[Observation]) -> dict:
    valid = [item for item in items if item.status == "predicted"]
    revealed = [item for item in valid if item.prediction is not None]
    eligible = [item for item in items if item.scorable]
    answered = [item for item in eligible if item.selected not in {None, "abstain"}]
    abstained = [item for item in revealed if item.selected == "abstain"]
    exact, acceptable = sum(item.exact for item in answered), sum(item.acceptable for item in answered)
    total_citations = valid_citations = empty_citations = 0
    for item in revealed:
        claimed = item.prediction["evidence_ids"]
        sent = {part["id"] for source in item.context["input"]["sources"].values() for part in source["items"]}
        total_citations += len(claimed)
        valid_citations += sum(citation in sent for citation in claimed)
        empty_citations += not claimed
    entered, referenced, rules = (sum(values) for values in zip((0, 0, 0), *(_rules(item) for item in items)))
    confidence = {}
    for level in ("low", "medium", "high"):
        members = [item for item in revealed if item.prediction["confidence"] == level]
        confidence[level] = {
            "predictions": len(members), "abstentions": sum(item.selected == "abstain" for item in members),
            "exact_accuracy": rate(sum(item.exact for item in members),
                                   sum(item.scorable and item.selected != "abstain" for item in members)),
        }
    reviewed = [item.review for item in revealed if item.review]
    return {
        "planned": len(items), "status_counts": dict(sorted(Counter(item.status for item in items).items())),
        "execution_coverage": rate(len(valid), len(items)), "label_coverage": rate(len(eligible), len(items)),
        "exact_accuracy": rate(exact, len(answered)), "acceptable_accuracy": rate(acceptable, len(answered)),
        "effective_hit_rate": rate(exact, len(eligible)),
        "acceptable_effective_hit_rate": rate(acceptable, len(eligible)),
        "abstention_rate": rate(len(abstained), len(revealed)),
        "expected_abstention": rate(sum(item.scorable and item.label.actual_option_id == "abstain" for item in abstained),
                                    sum(item.scorable and item.label.actual_option_id == "abstain" for item in eligible)),
        "citation_validity": rate(valid_citations, total_citations), "no_citation_rate": rate(empty_citations, len(revealed)),
        "required_evidence_present": rate(entered, rules), "required_evidence_cited": rate(referenced, rules),
        "confidence": confidence,
        "overconfidence_count": sum(item.prediction["confidence"] == "high" and item.scorable and not item.acceptable
                                    and item.selected != "abstain" for item in revealed),
        "human_review": {
            "rubric_version": RUBRIC_VERSION, "count": len(reviewed),
            "means": {key: sum(review[key] for review in reviewed) / len(reviewed) if reviewed else None
                      for key in RUBRIC_FIELDS},
        },
        "hidden_prospective": sum(item.prediction_hidden for item in items),
        "exposed_or_retired": sum(item.exposed for item in items),
        "known_diagnostic_cases": sum(item.diagnostic_case for item in items),
        "unlabeled": sum(item.label is None for item in items),
    }


def diagnosis(item: Observation) -> list[str]:
    if item.prediction_hidden:
        return ["unlabeled_prospective"]
    if item.status == "contaminated":
        return ["contaminated"]
    if item.status == "failed":
        return ["provider_failure"] if item.error in {"provider_failure", "transient_provider_failure"} else ["execution_failure"]
    codes = []
    if item.exposed:
        codes.append("exposed")
    if item.prediction is not None:
        entered, _, expected = _rules(item)
        if expected > entered:
            codes.append("retrieval_gap")
        if item.scorable and item.selected != "abstain" and not item.acceptable:
            if item.prediction["confidence"] == "high":
                codes.append("overconfidence")
            if item.review and item.review["rationale"] < 2:
                codes.append("reasoning_mismatch")
            if not codes:
                codes.append("mismatch_cause_unknown")
        if item.selected == "abstain" or not item.prediction["evidence_ids"]:
            codes.append("insufficient_evidence")
    return codes


def _performance(session, run_id: str, calls: int) -> dict:
    attempts = session.execute(select(Attempt.state, Attempt.duration_ms, Attempt.error_code).join(Result)
                               .where(Result.run_id == run_id)).all()
    durations = sorted(duration for _, duration, _ in attempts if duration is not None)
    return {
        "calls": calls, "successful_calls": sum(state == "succeeded" for state, _, _ in attempts),
        "attempt_states": dict(sorted(Counter(state for state, _, _ in attempts).items())),
        "errors": dict(sorted(Counter(error for _, _, error in attempts if error).items())),
        "duration_count": len(durations), "median_ms": median(durations) if durations else None,
        "p95_ms": durations[math.ceil(len(durations) * 0.95) - 1] if durations else None,
        "token_usage": None, "small_latency_sample": len(durations) < 20,
    }


def report(store: EvaluationStore, run_id: str, *, private: bool = False) -> dict:
    with store.tx() as session:
        run = _run(session, run_id)
        items = observations(session, run)
        first = [item for item in items if item.repeat == 0]
        known = sum(item.diagnostic_case for item in first)
        result = {
            **run_view(run), "scoring_version": SCORE_VERSION, "planned_cases": run.plan["case_count"],
            "prompt_version": run.plan["prompt_version"], "group_count": len({item.group_id for item in first}),
            "primary": metrics(first),
            "repeats": {str(index): metrics([item for item in items if item.repeat == index])
                        for index in range(1, run.plan["repeats"])},
            "performance": _performance(session, run.id, run.calls_used),
            "diagnosis_counts": dict(sorted(Counter(code for item in first for code in diagnosis(item)).items())),
            "known_diagnostic_cases": known, "model_determinism_verified": False,
        }
        if private:
            result["cases"] = [{
                "result_id": item.result_id, "case_revision_id": item.case_revision_id, "repeat_index": item.repeat,
                "status": item.status, "error_code": item.error, "locked_at": item.locked_at,
                "prediction_hidden": item.prediction_hidden,
                "prediction": item.prediction, "context": item.context,
                "label": item.label.model_dump(mode="json") if item.label and not item.prediction_hidden else None,
                "human_review": item.review, "diagnoses": diagnosis(item),
            } for item in items]
        return result


COMPARE_FIELDS = (
    "dataset_revision_id", "dataset_hash", "purpose", "context_mode", "context_digest", "repeats",
    "model", "prompt_digest", "prompt_version", "max_calls", "attempt_limit", "timeout_seconds", "runner_code_revision",
    "runner_implementation_hash",
)


def _pair_class(a: Observation, b: Observation) -> str:
    if a.status == "contaminated" or b.status == "contaminated" or a.exposed or b.exposed:
        return "excluded"
    if a.label is None or b.label is None or fingerprint(a.label.model_dump(mode="json")) != fingerprint(b.label.model_dump(mode="json")):
        return "unlabeled_or_changed"
    if a.selected in {None, "abstain"} or b.selected in {None, "abstain"}:
        return "failure_or_abstention"
    if a.exact and b.exact:
        return "both_correct"
    if a.exact:
        return "only_a_correct"
    if b.exact:
        return "only_b_correct"
    return "neither_correct"


def compare(store: EvaluationStore, run_a_id: str, run_b_id: str, *, private: bool = False) -> dict:
    with store.tx() as session:
        a, b = _run(session, run_a_id), _run(session, run_b_id)
        errors = [name for name in COMPARE_FIELDS if a.plan[name] != b.plan[name]]
        a_rows, b_rows = observations(session, a), observations(session, b)
        keyed_a = {(item.case_revision_id, item.repeat): item for item in a_rows}
        keyed_b = {(item.case_revision_id, item.repeat): item for item in b_rows}
        common = keyed_a.keys() & keyed_b.keys()
        counts, primary, details = Counter(), Counter(), []
        for key in sorted(common):
            category = _pair_class(keyed_a[key], keyed_b[key])
            counts[category] += 1
            if key[1] == 0:
                primary[category] += 1
            if private:
                details.append({"case_revision_id": key[0], "repeat_index": key[1], "category": category})
        a_metrics = metrics([item for item in a_rows if item.repeat == 0])
        b_metrics = metrics([item for item in b_rows if item.repeat == 0])
        a_rate, b_rate = a_metrics["exact_accuracy"]["value"], b_metrics["exact_accuracy"]["value"]
        both = sum(primary[key] for key in ("both_correct", "only_a_correct", "only_b_correct", "neither_correct"))
        paired_total = both + primary["failure_or_abstention"] + primary["unlabeled_or_changed"] + primary["excluded"]
        equal_content = a.plan["version"]["content_sha256"] == b.plan["version"]["content_sha256"]
        result = {
            "run_a": run_view(a), "run_b": run_view(b), "comparison_type": "descriptive_only" if errors else "controlled",
            "mismatches": errors, "identical_cognition_content": equal_content,
            "uses_same_version": a.plan["version"]["version_id"] == b.plan["version"]["version_id"],
            "unpaired_slots": len(keyed_a.keys() ^ keyed_b.keys()), "pair_counts_all_repeats": dict(sorted(counts.items())),
            "primary_pair_counts": dict(sorted(primary.items())), "common_evaluable_coverage": rate(both, paired_total),
            "a": a_metrics, "b": b_metrics,
            "exact_accuracy_difference_pp": round(100 * (b_rate - a_rate), 6) if a_rate is not None and b_rate is not None else None,
            "paired_case_delta_pp": round(100 * (primary["only_b_correct"] - primary["only_a_correct"]) / both, 6)
            if both and not errors else None,
            "supports_cognition_improvement_claim": False, "significance_tested": False,
        }
        if private:
            result["pairs"] = details
        return result
