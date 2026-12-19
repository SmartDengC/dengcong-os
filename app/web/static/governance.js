import {api, bindForm, forgetRevision, latest, revisionKey} from "./api.js";
import {byId, checked, clear, detail, element, formValue, labels, message, meta, mode, resultList,
        row, rowButton, setText, status, time} from "./ui.js";

export function createGovernance(navigate) {
  const state = {proposal: null, plan: null, feedback: null, feedbackPage: 0, feedbackNext: null, poll: null};
  let selection = () => false;
  let feedbackSelection = () => false;
  const analysisLabels = {unanalysed: "未分析", queued: "排队中", running: "分析中", candidate: "已生成候选",
    no_change: "无需修改", insufficient_evidence: "证据不足", failed: "分析失败", interrupted: "分析中断"};
  async function feedbackList(offset = 0) {
    const current = latest("feedback-list");
    const list = byId("feedback-list"), form = byId("feedback-search");
    const params = new URLSearchParams({offset});
    for (const field of ["q", "status"]) {
      if (formValue(form, field).trim()) params.set(field, formValue(form, field).trim());
    }
    let result;
    try { result = await api("/feedback?" + params); }
    catch (error) { if (current()) message(list, error.message, true); return; }
    if (!current()) return;
    resultList(list, result.feedback, (parent, item) => rowButton(parent, item.title,
      analysisLabels[item.analysis_status] + " · " + item.occurred_on, () => feedbackDetail(item.id)));
    state.feedbackPage = offset;
    state.feedbackNext = result.next_offset;
    byId("feedback-prev").hidden = offset === 0;
    byId("feedback-next").hidden = result.next_offset === null;
  }
  async function feedbackDetail(id, offset = 0, previousStatus = "unanalysed") {
    const current = latest("feedback-detail");
    feedbackSelection = current;
    if (state.feedback !== id) {
      byId("analysis-form").reset();
      message(byId("feedback-detail"), "正在读取反馈…");
      status("analysis-status", "");
    }
    state.feedback = id;
    clearTimeout(state.poll);
    const node = byId("feedback-detail"), form = byId("analysis-form");
    form.hidden = true;
    try {
      const result = await api("/feedback/" + encodeURIComponent(id) + "?offset=" + offset);
      if (!current() || byId("view-feedback").hidden) return;
      const latest = result.attempts[0];
      const analysisStatus = offset === 0 ? latest?.status || "unanalysed" : previousStatus;
      const candidates = new Map(result.proposals.map((item) => [item.proposal_id, item.status]));
      clear(node);
      node.append(element("h3", result.feedback.title), element("p", result.feedback.body, "text-block"));
      meta(node, [["发生日期", result.feedback.occurred_on], ["分析状态", analysisLabels[analysisStatus] || analysisStatus]]);
      if (analysisStatus === "no_change") node.append(element("p", "本次分析未生成候选规则。"));
      if (result.decision) rowButton(node, "查看关联决策", mode(result.decision.mode), () => {
        navigate("history", result.decision.run_id);
      });
      node.append(element("h3", "分析记录"));
      if (!result.attempts.length) node.append(element("p", "暂无分析尝试。"));
      for (const attempt of result.attempts) {
        const label = analysisLabels[attempt.status];
        row(node, label, time(attempt.created_at));
        if (attempt.error) node.append(element("p", attempt.error.message));
        for (const [key, value] of Object.entries(attempt.report?.analysis || {})) {
          const names = {assessment: "分析判断", conditions: "适用条件", uncertainties: "不确定性"};
          if (value && names[key]) detail(node, names[key], [value].flat().join("\n"));
        }
        detail(node, "分析结论", attempt.report?.result?.rationale);
        if (attempt.proposal_id && !candidates.has(attempt.proposal_id)) candidates.set(attempt.proposal_id, null);
      }
      if (candidates.size) {
        node.append(element("h3", "关联候选规则"));
        for (const [proposalId, proposalStatus] of candidates) {
          rowButton(node, "查看候选", labels[proposalStatus] || proposalStatus, () => navigate("evolution", proposalId));
        }
      }
      if (offset > 0) rowButton(node, "较新的分析", "", () => feedbackDetail(id, Math.max(0, offset - 10), analysisStatus));
      if (result.next_offset !== null) rowButton(node, "更早的分析", "", () => feedbackDetail(id, result.next_offset, analysisStatus));
      if (offset > 0) return;
      const active = latest && ["queued", "running"].includes(latest.status);
      form.dataset.reanalyze = String(Boolean(latest || result.proposals.length));
      form.hidden = Boolean(active);
      setText("start-analysis", latest?.status === "failed" || latest?.status === "interrupted"
        ? "重试分析" : form.dataset.reanalyze === "true" ? "重新分析" : "分析反馈");
      if (active) {
        status("analysis-status", analysisLabels[latest.status]);
        state.poll = setTimeout(() => { if (current()) feedbackDetail(id); }, 1000);
      } else {
        status("analysis-status", "");
      }
    } catch (error) {
      if (current()) message(node, error.message, true);
    }
  }
  function prepareGovernance(target) {
    selection = latest("governance");
    byId("publication-form").reset();
    byId("publication-form").hidden = true;
    state.plan = null;
    clear(byId("publication-result"));
    status("governance-status", "");
    clear(target);
    return selection;
  }
  function effectiveLabel(record) {
    if (record.status !== "published") return "否";
    if (record.effective_status === "active") return "是";
    if (record.effective_status === "inactive") return "否";
    return "待核验";
  }

  async function loadProposal(id, note = "") {
    state.proposal = id;
    const view = byId("proposal-detail");
    byId("preview").hidden = true;
    byId("review-form").reset();
    byId("review-form").hidden = true;
    const current = prepareGovernance(byId("proposal-diff"));
    message(view, "正在读取候选…");
    if (note) status("governance-status", note, "success");
    try {
      const record = await api("/cognition/proposals/" + id);
      if (!current()) return;
      clear(view);
      meta(view, [["状态", labels[record.status] || record.status], ["当前生效", effectiveLabel(record)],
        ["基线提交", record.base_git_commit]]);
      const fields = [["old_rule", "原规则"], ["proposed_rule", "建议内容"], ["rationale", "理由"],
        ["conditions", "适用条件"], ["uncertainties", "不确定性"], ["confidence", "置信度"]];
      for (const [key, name] of fields) {
        if (record.candidate?.[key]) detail(view, name, [record.candidate[key]].flat().join("\n"));
      }
      for (const evidence of record.evidence_refs || []) {
        detail(view, ["证据", evidence.evidence_id, evidence.source?.heading].filter(Boolean).join(" · "), evidence.text);
      }
      for (const audit of record.review_events || []) {
        detail(view, [audit.action === "approve" ? "批准" : audit.action === "reject" ? "拒绝" : "基线失效",
          audit.reviewer, time(audit.created_at)].join(" · "), audit.reason);
      }
      const form = byId("review-form");
      if (record.status === "pending_review") {
        const baseline = await api("/cognition/current");
        if (!current()) return;
        if (baseline.git_commit === record.base_git_commit && baseline.content_sha256 === record.base_cognition_hash
            && baseline.version_id) {
          form.dataset.digest = record.proposal_digest;
          form.dataset.baseline = baseline.version_id;
          form.hidden = false;
        } else {
          status("governance-status", "认知基线已变化，请重新分析关联反馈。");
        }
      }
      byId("preview").hidden = record.status !== "approved_pending_publication";
    } catch (error) { if (current()) message(view, error.message, true); }
  }
  async function proposals() {
    const current = latest("proposals");
    const filter = byId("proposal-filter").value, target = byId("proposal-list");
    message(target, "正在读取候选规则…");
    try {
      const response = await api("/cognition/proposals" + (filter ? "?status=" + encodeURIComponent(filter) : ""));
      if (!current()) return;
      resultList(target, response.proposals, (parent, item) => rowButton(parent, labels[item.status] || item.status,
        time(item.created_at), () => loadProposal(item.proposal_id)));
    } catch (error) { if (current()) message(target, error.message, true); }
  }
  function showConfirmation(action, id, digest, phrase) {
    state.plan = {action, id, digest, phrase};
    setText("confirmation-phrase", phrase);
    setText("confirm-publication", ({publish:"确认发布", activate:"确认生效", withdraw:"确认撤销", recover:"确认恢复"})[action]);
    byId("publication-form").hidden = false;
  }
  async function openRecovery() {
    state.proposal = null;
    byId("review-form").reset();
    byId("review-form").hidden = true;
    byId("preview").hidden = true;
    message(byId("proposal-detail"), "待生效版本与恢复");
    const target = byId("proposal-diff");
    const current = prepareGovernance(target);
    try {
      const status = await api("/cognition/publications");
      if (!current()) return;
      if (status.pending_version_id) {
        const id = status.pending_version_id;
        meta(target, [["正式版本", status.version_number ? "v" + status.version_number : "尚未生效"],
          ["待生效版本 ID", id], ["待生效提交", status.pending_git_commit]]);
        const choose = async (action, path) => {
          const current = prepareGovernance(target);
          try {
            const plan = await api("/cognition/versions/" + id + "/" + path);
            if (!current()) return;
            meta(target, [["目标版本", "v" + plan.version_number], ["内容摘要", plan.content_sha256],
              ["操作", action === "activate" ? "切换正式认知" : "撤销待生效版本，保留正式认知"]]);
            showConfirmation(action, id, plan.plan_digest, plan.confirmation_text);
          } catch (error) { if (current()) message(target, error.message, true); }
        };
        rowButton(target, "预览生效", "需单独确认", () => choose("activate", "activation-plan"));
        rowButton(target, "预览撤销", "保留版本历史", () => choose("withdraw", "withdrawal-plan"));
        return;
      }
      if (status.status !== "recovery_required") { message(target, "没有待生效版本或待恢复操作。"); return; }
      if (!status.operation_id) { message(target, "Git 和数据库需要核对，当前没有可执行的恢复计划。", true); return; }
      const id = status.operation_id;
      const plan = await api("/cognition/publications/" + id + "/recovery-plan");
      if (!current()) return;
      const description = {cancel: "取消未完成的操作", finalize: plan.operation_type === "activate" ? "补记已授权的生效操作" : "补记发布，仍需单独生效",
        blocked: "当前状态无法安全恢复", closed: "此操作已经结束"};
      meta(target, [["目标版本", plan.version_number], ["恢复动作", description[plan.recovery_action]],
        ["当前 Git 提交", plan.head], ["预期前序", plan.expected_git_commit], ["准备提交", plan.new_git_commit]]);
      if (["cancel", "finalize"].includes(plan.recovery_action)) {
        showConfirmation("recover", id, plan.recovery_digest, plan.confirmation_text);
      }
    } catch (error) { if (current()) message(target, error.message, true); }
  }
  bindForm("feedback-search", () => feedbackList(), (error) => message(byId("feedback-list"), error.message, true));
  function pageFeedback(offset) {
    feedbackList(offset).catch((error) => message(byId("feedback-list"), error.message, true));
  }
  byId("feedback-prev").addEventListener("click", () => pageFeedback(Math.max(0, state.feedbackPage - 20)));
  byId("feedback-next").addEventListener("click", () => pageFeedback(state.feedbackNext));
  bindForm("analysis-form", async (form, current) => {
    const key = state.feedback;
    if (!key) return;
    const payload = {authorize_model: checked(form, "authorize"), reanalyze: form.dataset.reanalyze === "true"};
    payload.request_id = revisionKey(form, {...payload, feedback: key});
    await api("/feedback/" + encodeURIComponent(key) + "/analyses", payload);
    if (!current()) return;
    forgetRevision(form);
    form.reset();
    await feedbackDetail(key);
  }, (error) => status("analysis-status", error.message, "error"), () => feedbackSelection);

  byId("proposal-filter").addEventListener("change", () => {
    resetProposal();
    proposals();
  });
  bindForm("review-form", async (form, current) => {
    const id = state.proposal;
    if (!current() || !id) return;
    const token = formValue(form, "credential");
    form.elements.credential.value = "";
    const payload = {decision: formValue(form, "decision"), reason: formValue(form, "reason"),
      digest: form.dataset.digest, baseline_version_id: form.dataset.baseline};
    payload.request_id = revisionKey(form, {...payload, proposal: id});
    await api("/auth/governance/verify", {token, action: "review"});
    if (!current()) return;
    await api("/cognition/proposals/" + id + "/review", payload);
    if (!current()) return;
    const note = payload.decision === "approve" ? "批准成功，等待本人发布。" : "候选已拒绝。";
    await Promise.all([loadProposal(id, note), proposals()]);
  }, governanceError, () => selection);

  byId("preview").addEventListener("click", async () => {
    const target = byId("proposal-diff"), id = state.proposal;
    if (!id) return;
    const current = prepareGovernance(target);
    message(target, "正在读取完整发布差异…");
    try {
      const path = "/cognition/proposals/" + id + "/publication-plan";
      const plan = await api(path);
      if (!current()) return;
      let diff = plan.diff, next = plan.next_offset;
      while (next !== null) {
        const page = await api(path + "?offset=" + next + "&digest=" + plan.plan_digest);
        if (!current()) return;
        diff += page.diff; next = page.next_offset;
      }
      if (!current()) return;
      clear(target);
      meta(target, [["当前版本", "v" + plan.current_version_number], ["目标版本", "v" + plan.version_number],
        ["旧哈希", plan.previous_sha256], ["新哈希", plan.content_sha256], ["计划摘要", plan.plan_digest]]);
      target.append(element("pre", diff, "diff"));
      showConfirmation("publish", id, plan.plan_digest, plan.confirmation_text);
    } catch (error) { if (current()) message(target, error.message, true); }
  });
  byId("recovery-open").addEventListener("click", openRecovery);
  bindForm("publication-form", async (form, current) => {
    if (!current() || !state.plan) return;
    const {action, id, digest} = state.plan, token = formValue(form, "credential");
    form.elements.credential.value = "";
    const payload = {digest, reason: formValue(form, "reason"), confirmation_text: formValue(form, "confirmation")};
    if (payload.confirmation_text !== state.plan.phrase) throw new Error("请完整输入预览中的确认文本。");
    payload.request_id = revisionKey(form, {...payload, action, id});
    const confirmation = await api("/auth/governance/verify", {token, action, target: id, digest});
    if (!current()) return;
    const path = action === "publish" ? "/cognition/proposals/" + id + "/publish" :
      action === "recover" ? "/cognition/publications/" + id + "/recover" : "/cognition/versions/" + id + "/" + action;
    const receipt = await api(path, {...payload, confirmation_token: confirmation.confirmation_token});
    if (!current()) return;
    state.plan = null;
    form.hidden = true;
    form.reset();
    if (["recovery_required", "prepared", "ref_updated"].includes(receipt.state)) {
      recoveryNotice();
      return;
    }
    if (receipt.state === "in_progress") {
      status("governance-status", "此操作已提交，等待结果。请检查发布恢复或版本列表。");
      return;
    }
    if (receipt.state === "failed") throw new Error("此操作未完成，请重新预览或检查发布恢复。");
    byId("preview").hidden = true;
    status("governance-status", ({cancelled:"未完成的操作已取消。", published_pending_activation:"已发布，尚未生效。请单独确认生效。", activated:"正式认知已切换。", withdrawn:"已撤销待生效版本。"})[receipt.state] || "操作完成。", "success");
    const output = byId("publication-result");
    clear(output);
    const version = receipt.result?.version;
    if (version) {
      meta(output, [["待生效版本", "v" + version.version_number], ["Git 提交", version.git_commit],
        ["版本 ID", version.version_id]]);
      rowButton(output, "管理待生效版本", "v" + version.version_number, openRecovery);
    }
    await proposals();
  }, governanceError, () => selection);


  function recoveryNotice() {
    status("governance-status", "操作尚未完成，请核对恢复计划。", "error");
    const result = byId("publication-result");
    clear(result);
    rowButton(result, "查看恢复计划", "仅预览，不执行恢复", openRecovery);
  }
  function governanceError(error) {
    if (error.status === 409 || ["verification_required", "recovery_required"].includes(error.code)) {
      prepareGovernance(byId("proposal-diff"));
      byId("review-form").hidden = true;
      byId("review-form").reset();
      if (error.code === "recovery_required") return recoveryNotice();
      status("governance-status", error.message + " 请重新选择并预览。", "error");
      return;
    }
    status("governance-status", error.message, "error");
  }
  function resetProposal() {
    state.proposal = null;
    prepareGovernance(byId("proposal-diff"));
    byId("review-form").reset();
    byId("review-form").hidden = true;
    byId("preview").hidden = true;
    message(byId("proposal-detail"), "选择候选查看正文与审核记录。");
  }
  function leave() {
    clearTimeout(state.poll);
    state.feedback = null;
    message(byId("feedback-detail"), "选择一条反馈。");
    byId("feedback-prev").hidden = byId("feedback-next").hidden = true;
    byId("analysis-form").reset();
    byId("analysis-form").hidden = true;
    status("analysis-status", "");
    resetProposal();
  }
  return {feedbackList, feedbackDetail, proposals, loadProposal, leave};
}
