"""Human scoring and an atomic bridge into the existing pending-feedback workflow."""
from sqlalchemy import func, select

from app.evaluation.dataset import _case, label_for
from app.evaluation.models import (
    Case, DatasetItem, EvaluationError, Exposure, FeedbackBridge, Result, Review, Rubric, Run,
    check_untrusted, fingerprint, identifier, uid, utcnow,
)
from app.evaluation.scoring import RUBRIC_VERSION, report
from app.evaluation.store import EvaluationStore, reason_text, require_evaluation
from app.evolution.service import EvolutionError, require_evolution
from app.memory.service import MemoryStore
from app.runtime_settings import flag

GUIDANCE = {
    "retrieval_gap": "检查预期规则是否检索到，或是否被截断。",
    "reasoning_mismatch": "核对理由和适用条件，区分规则冲突与解释偏差。",
    "overconfidence": "检查证据不足时是否应给出更低置信度或弃答。",
    "mismatch_cause_unknown": "比较本人价值排序与实际证据，暂不推断规则缺失。",
    "insufficient_evidence": "检查现有证据能否支持选择或合理弃答。",
    "provider_failure": "检查模型可用性及调用预算。",
    "execution_failure": "核对模型输出格式、选项及引用。",
    "contaminated": "排除泄漏样本，用未见题复测。",
    "exposed": "保留诊断记录，独立测量改用新的未见案例。",
    "unlabeled_prospective": "等本人独立记录真实选择。",
}


def _target(session, result_id):
    result = session.get(Result, identifier(result_id))
    if result is None or result.status != "predicted":
        raise EvaluationError("A locked prediction is required")
    item = session.get(DatasetItem, result.item_id)
    case = session.get(Case, item.case_revision_id)
    run = session.get(Run, result.run_id)
    if run.plan["purpose"] == "prospective":
        label = label_for(session, case.id)
        if label is None or label.confirmed_at is None:
            raise EvaluationError("Confirm the prospective label before viewing or reviewing this prediction")
    return result, case, run


def target_view(store: EvaluationStore, result_id: str) -> dict:
    with store.tx() as session:
        result, case, run = _target(session, result_id)
        return {"result_id": result.id, "case_revision_id": case.id, "run_id": run.id,
                "purpose": run.plan["purpose"], "prediction": result.prediction,
                "context_hash": fingerprint(result.context["input"])}


def review(store: EvaluationStore, result_id: str, rubric: Rubric, *, expected: str) -> dict:
    content = rubric.model_dump(mode="json")
    check_untrusted(content)
    reason_text(rubric.reason)
    with store.write() as session:
        result, case, run = _target(session, result_id)
        current = {"result_id": result.id, "case_revision_id": case.id, "run_id": run.id,
                   "purpose": run.plan["purpose"], "prediction": result.prediction,
                   "context_hash": fingerprint(result.context["input"])}
        if fingerprint(current) != expected:
            raise EvaluationError("Prediction changed after review")
        revision = session.scalar(select(func.max(Review.revision)).where(Review.result_id == result.id))
        identifier = uid()
        session.add(Review(id=identifier, result_id=result.id, revision=(revision or 0) + 1,
                           rubric_version=RUBRIC_VERSION, rubric=content, operator="local_operator", created_at=utcnow()))
        return {"review_id": identifier, "revision": (revision or 0) + 1}


def retire_case(store: EvaluationStore, case_revision_id: str, reason: str) -> dict:
    reason_text(reason)
    with store.write() as session:
        case = _case(session, case_revision_id)
        if case.purpose != "holdout":
            raise EvaluationError("Only a holdout case can be retired")
        if session.scalar(select(Exposure.id).where(
            Exposure.case_revision_id == case.id, Exposure.action == "retired",
        ).limit(1)) is not None:
            return {"case_revision_id": case.id, "retired": True}
        session.add(Exposure(id=uid(), case_revision_id=case.id, action="retired", created_at=utcnow()))
        return {"case_revision_id": case.id, "retired": True}


def calibration_preview(store: EvaluationStore, run_id: str) -> dict:
    snapshot = report(store, run_id, private=True)
    return {
        "run_id": run_id, "observations": [{
            "result_id": item["result_id"], "case_revision_id": item["case_revision_id"],
            "prediction": item["prediction"], "label": item["label"],
            "context": item["context"], "observed_status": item["status"],
            "suggestions": [GUIDANCE[code] for code in item["diagnoses"]], "requires_human_confirmation": True,
        } for item in snapshot["cases"] if item["diagnoses"]],
    }


def submit_feedback(store: EvaluationStore, result_id: str, body: str, *, expected: str) -> dict:
    require_evaluation()
    if not flag("feedback"):
        raise EvaluationError("V0.5 feedback writes are disabled")
    try:
        require_evolution()
    except EvolutionError as error:
        raise EvaluationError(str(error)) from None
    body = body.strip()
    if not 1 <= len(body) <= 2000:
        raise EvaluationError("Supply 1–2000 characters of your own feedback")
    check_untrusted({"feedback": body})
    with store.write() as session:
        result, case, run = _target(session, result_id)
        current = {"result_id": result.id, "case_revision_id": case.id, "run_id": run.id,
                   "purpose": run.plan["purpose"], "prediction": result.prediction,
                   "context_hash": fingerprint(result.context["input"])}
        if fingerprint(current) != expected:
            raise EvaluationError("Feedback target changed after confirmation")
        existing = session.get(FeedbackBridge, result.id)
        signature = fingerprint(body)
        if existing is not None:
            if existing.content_hash != signature:
                raise EvaluationError("This evaluation result already has different confirmed feedback")
            return {"feedback_id": existing.feedback_id, "status": "pending_review", "reused": True}
        request_id = fingerprint(["evaluation_feedback", result.id])
        details = {
            "feedback_type": "evaluation_calibration", "request_id": request_id,
            "evaluation": {"run_id": run.id, "result_id": result.id, "case_id": case.case_id,
                           "case_revision_id": case.id, "case_revision": case.revision},
        }
        memory = MemoryStore(store.engine).add(
            kind="feedback", title="人工评估校准反馈", body=body, source="owner_cli_evaluation",
            occurred_on=utcnow().date(), details=details, record_id="EV-" + request_id[:61], session=session,
        )
        session.add(FeedbackBridge(result_id=result.id, feedback_id=memory["id"], request_id=request_id,
                                   content_hash=signature, created_at=utcnow()))
        if run.plan["purpose"] == "holdout":
            session.add(Exposure(id=uid(), case_revision_id=case.id, result_id=result.id,
                                 action="retired", created_at=utcnow()))
        return {"feedback_id": memory["id"], "status": memory["status"], "reused": False}
