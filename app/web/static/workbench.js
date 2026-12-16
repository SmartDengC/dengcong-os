"use strict";

const byId = (id) => document.getElementById(id);
const state = {csrf: null, epoch: 0, run: null, proposal: null, next: null, abort: null, receipt: new WeakMap(), feedback: null, feedbackPage: 0, feedbackNext: null, poll: null, plan: null};
const QUESTION_PAGE_SIZE = 20;
let questionHistoryLoad;
const labels = {ok: "正常", unavailable: "不可用", degraded: "部分可用", not_tested: "未探测",
  not_configured: "未配置", recovery_required: "需恢复", skipped: "已跳过", empty: "无匹配",
  pending_review: "待审核", approved_pending_publication: "待发布", published: "曾发布", rejected: "已拒绝", stale: "已过期"};
const analysisLabels = {unanalysed: "未分析", queued: "排队中", running: "分析中", candidate: "已生成候选",
  no_change: "无需修改", insufficient_evidence: "证据不足", failed: "分析失败", interrupted: "分析中断"};
const sourceNames = {cognition: "认知", memory: "记忆", knowledge: "知识", web_search: "联网搜索"};
const checkNames = {database: "数据库", core_schema: "核心数据表", publication_schema: "发布账本",
  evaluation_schema: "评估数据表", web_schema: "工作台迁移", cognition: "正式认知", model: "模型服务", knowledge: "SuperMew"};
const mode = (id) => id === "twin" ? "数字分身" : "辅助决策";
const short = (text) => text ? String(text).slice(0, 12) : "—";
const time = (text) => text ? new Date(text).toLocaleString("zh-CN", {hour12: false}) : "—";
const formatRate = (rate) => rate && rate.value !== null
  ? String((100 * rate.value).toFixed(1)) + "%（" + rate.numerator + "/" + rate.denominator + "）"
  : "未评估" + (rate ? "（" + rate.numerator + "/" + rate.denominator + "）" : "");

function element(tag, text, classname) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (classname) node.className = classname;
  return node;
}
function setText(id, text) { byId(id).textContent = String(text); }
function clear(node) { node.replaceChildren(); node.classList.remove("empty", "error"); }
function message(node, value, error = false) {
  clear(node);
  node.classList.add(error ? "error" : "empty");
  node.textContent = value;
}
function status(id, text, variant = "") {
  const node = byId(id);
  node.textContent = text;
  node.dataset.state = variant;
}
function detail(parent, name, content) {
  if (!content) return;
  const box = element("details", null, "detail");
  box.append(element("summary", name), element("p", content, "text-block"));
  parent.append(box);
}
function meta(parent, values) {
  const list = element("dl", null, "meta-list");
  for (const [key, value] of values) {
    if (value !== undefined && value !== null && value !== "") list.append(element("dt", key), element("dd", value));
  }
  parent.append(list);
}
function row(parent, text, secondary, extra) {
  const item = element("div", null, "row");
  const name = element("div");
  name.append(element("strong", text));
  if (secondary) name.append(element("small", secondary));
  item.append(name);
  if (extra) item.append(extra);
  parent.append(item);
}
function resultList(parent, entries, render, empty = "暂无记录。") {
  clear(parent);
  if (!entries || entries.length === 0) {
    message(parent, empty);
    return;
  }
  entries.forEach((entry) => render(parent, entry));
}
function rowButton(parent, name, description, action) {
  const button = element("button", null, "row-button");
  button.type = "button";
  button.append(element("strong", name), element("small", description));
  button.addEventListener("click", action);
  parent.append(button);
}
function pill(value) {
  const node = element("span", labels[value] || value, "pill");
  node.dataset.ok = String(value === "ok");
  return node;
}

async function api(path, body, signal) {
  const epoch = state.epoch;
  const headers = {Accept: "application/json"};
  const options = {credentials: "same-origin", cache: "no-store", headers, signal};
  if (body !== undefined) {
    options.method = "POST"; options.body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
    if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
  }
  const response = await fetch("/api/v1" + path, options);
  const data = await response.json();
  if (epoch !== state.epoch) throw new Error("会话已更新。");
  if (response.status === 401 && path !== "/auth/login" && path !== "/auth/session") resetSession("会话已失效，请重新登录。");
  if (!response.ok) throw new Error(data.error?.message || "请求失败。");
  return data;
}
function resetSession(note = "") {
  state.epoch++;
  state.abort?.abort();
  questionHistoryLoad?.abort();
  byId("question-history").open = false;
  clear(byId("question-history-list"));
  status("question-history-status", "");
  clearTimeout(state.poll);
  state.feedback = null; state.plan = null;
  state.abort = null;
  state.csrf = null; state.run = null; state.proposal = null; state.next = null; state.receipt = new WeakMap();
  byId("workspace").hidden = true;
  byId("login-view").hidden = false;
  byId("token").value = "";
  for (const form of document.querySelectorAll("#workspace form")) form.reset();
  for (const id of ["decision-result", "history-detail", "proposal-detail", "proposal-diff", "version-detail",
    "cognition-results", "memory-results", "knowledge-results", "evaluation-detail", "compare-detail",
    "feedback-list", "feedback-detail", "publication-result"]) {
    message(byId(id), "暂无可展示的内容。");
  }
  byId("feedback-form").hidden = true;
  for (const id of ["preview", "review-form", "publication-form", "analysis-form", "open-feedback"]) byId(id).hidden = true;
  for (const id of ["analysis-status", "governance-status"]) status(id, "");
  status("login-status", note, note ? "error" : "");
}
function openWorkspace() {
  byId("login-view").hidden = true;
  byId("workspace").hidden = false;
  byId("token").value = "";
  navigate("overview");
}
function revisionKey(form, payload) {
  const signature = JSON.stringify(payload);
  const previous = state.receipt.get(form);
  if (previous && previous.signature === signature) return previous.key;
  const key = crypto.randomUUID();
  state.receipt.set(form, {signature, key});
  return key;
}
function formValue(form, name) { return form.elements.namedItem(name).value; }
function checked(form, name) { return form.elements.namedItem(name).checked; }
function bindForm(id, run, onError) {
  const form = byId(id);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type='submit'],button:not([type])");
    if (button.disabled) return;
    button.disabled = true; form.setAttribute("aria-busy", "true");
    try { await run(form); }
    catch (error) { onError(error); }
    finally { button.disabled = false; form.removeAttribute("aria-busy"); }
  });
}

function healthRows(target, value) {
  clear(target);
  for (const [name, check] of Object.entries(value.checks)) row(target, checkNames[name] || name, null, pill(check.status));
}
function renderHistoryList(target, runs) {
  resultList(target, runs, (parent, run) => {
    rowButton(parent, mode(run.mode), time(run.created_at) + " · " + short(run.cognition_git_commit || run.run_id), () => {
      navigate("history"); loadHistoryDetail(run.run_id);
    });
  }, "没有已保存的决策。");
}
async function overview() {
  const [health, history, pending, approved, evaluations] = await Promise.allSettled([
    api("/system/status"), api("/decisions?limit=5"), api("/cognition/proposals?status=pending_review&limit=50"),
    api("/cognition/proposals?status=approved_pending_publication&limit=50"), api("/evaluation/runs?limit=1"),
  ]);
  if (health.status === "fulfilled") {
    const value = health.value;
    setText("summary-version", value.version?.version_number ? "V" + value.version.version_number :
      value.version?.source_mode === "legacy" ? "旧版 Skill" : "不可用");
    setText("summary-hash", value.version?.content_sha256 ? "SHA " + short(value.version.content_sha256) : "未读取正式版本");
    setText("summary-health", value.ready ? "就绪" : "需检查");
    setText("summary-time", time(value.observed_at));
    healthRows(byId("overview-health"), value);
  } else {
    setText("summary-health", "不可用");
    message(byId("overview-health"), health.reason.message, true);
  }
  if (history.status === "fulfilled") renderHistoryList(byId("recent-runs"), history.value.runs);
  else message(byId("recent-runs"), history.reason.message, true);
  const count = (record) => record.status === "fulfilled"
    ? (record.value.proposals.length === 50 ? "50+" : record.value.proposals.length) : "—";
  setText("summary-proposals", count(pending) + " / " + count(approved));
  const latest = evaluations.status === "fulfilled" ? evaluations.value.runs[0] : null;
  setText("summary-evaluation", evaluations.status === "rejected" ? "不可用" : "未评估");
  setText("summary-coverage", "暂无覆盖率");
  if (latest) {
    try {
      const value = await api("/evaluation/runs/" + latest.run_id + "/report");
      setText("summary-evaluation", formatRate(value.primary.exact_accuracy));
      setText("summary-coverage", "覆盖率 " + formatRate(value.primary.execution_coverage));
    } catch (_) { setText("summary-evaluation", "不可用"); }
  }
}
function conclusion(value) {
  const container = element("div", null, "conclusion");
  const lines = value.split(/\r?\n/);
  const heading = /^\s*(#{1,6})\s+(.+)$/;
  const listItem = /^\s*([-+*]|\d+[.)])\s+(.+)$/;
  const fence = /^\s*```/;
  const cells = (line) => line.trim().replace(/^\||(?<!\\)\|$/g, "").split(/(?<!\\)\|/)
    .map((cell) => cell.trim().replace(/\\\|/g, "|"));
  function inline(tag, text) {
    const node = element(tag);
    text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).forEach((part, index) => {
      if (index % 2 === 0) node.append(document.createTextNode(part));
      else if (part.startsWith("`")) node.append(element("code", part.slice(1, -1)));
      else node.append(element("strong", part.slice(2, -2)));
    });
    return node;
  }
  const tableStart = (i) => {
    if (!lines[i]?.includes("|") || !lines[i + 1]?.includes("|")) return false;
    const separators = cells(lines[i + 1]);
    return separators.length === cells(lines[i]).length && separators.every((cell) => /^:?-{3,}:?$/.test(cell));
  };
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const title = heading.exec(line);
    const item = listItem.exec(line);
    if (fence.test(line)) {
      const code = [];
      for (i++; i < lines.length && !fence.test(lines[i]); i++) code.push(lines[i]);
      if (i < lines.length) i++;
      const block = element("pre");
      block.append(element("code", code.join("\n")));
      container.append(block);
    } else if (title) {
      container.append(inline("h" + Math.min(6, title[1].length + 3), title[2]));
      i++;
    } else if (tableStart(i)) {
      const headings = cells(line);
      const wrap = element("div", null, "conclusion-table");
      wrap.tabIndex = 0;
      wrap.setAttribute("role", "region");
      wrap.setAttribute("aria-label", "结论表格");
      const table = element("table");
      const header = table.createTHead().insertRow();
      for (const name of headings) {
        const cell = inline("th", name);
        cell.scope = "col";
        header.append(cell);
      }
      const body = table.createTBody();
      for (i += 2; i < lines.length && lines[i].includes("|") && !tableStart(i); i++) {
        const row = cells(lines[i]);
        if (row.length !== headings.length) break;
        body.insertRow().append(...row.map((value) => inline("td", value)));
      }
      wrap.append(table);
      container.append(wrap);
    } else if (item) {
      const ordered = /^\d/.test(item[1]);
      const list = element(ordered ? "ol" : "ul");
      if (ordered) list.start = parseInt(item[1], 10);
      for (; i < lines.length; i++) {
        const next = listItem.exec(lines[i]);
        if (!next || /^\d/.test(next[1]) !== ordered) break;
        list.append(inline("li", next[2]));
      }
      container.append(list);
    } else {
      const paragraph = [line];
      for (i++; i < lines.length && lines[i].trim() && !heading.test(lines[i]) &&
           !listItem.test(lines[i]) && !fence.test(lines[i]) && !tableStart(i); i++) {
        paragraph.push(lines[i]);
      }
      container.append(inline("p", paragraph.join("\n")));
    }
  }
  return container;
}

function judgment(target, data, saved = Boolean(data.run_id)) {
  clear(target);
  const analysis = data.judgment;
  target.append(pill(data.mode === "twin" ? "模拟，非本人实际决定" : "辅助分析"));
  if (data.inputs?.question) {
    target.append(element("h3", "原始问题"), element("p", data.inputs.question, "text-block"));
  }
  target.append(element("h3", "结论"), conclusion(analysis.conclusion));
  meta(target, [["置信度", analysis.confidence], ["保存状态", saved ? "已保存" : "未保存"],
    ["运行 ID", data.run_id], ["使用版本", data.sources.cognition?.version?.version_id],
    ["认知哈希", data.sources.cognition?.version?.content_sha256 || data.cognition_hash]]);
  for (const [key, name] of [["rationale", "理由"], ["alternatives", "备选方案"], ["risks", "风险"], ["uncertainties", "不确定性"]]) {
    if (analysis[key]?.length) detail(target, name, analysis[key].join("\n"));
  }
  target.append(element("h3", "证据来源"));
  for (const [key, source] of Object.entries(data.sources)) {
    row(target, sourceNames[key] || key, source.items.length + " 条", pill(source.status));
    for (const item of source.items) {
      detail(target, item.id + " · " + (item.source?.heading || item.source?.filename || item.kind),
        item.text + (item.truncated ? "\n（文本已截断）" : ""));
    }
  }
}
async function history(offset = 0) {
  const target = byId("history-list");
  message(target, "正在读取历史…");
  try {
    const result = await api("/decisions?limit=20&offset=" + offset);
    resultList(target, result.runs, (node, item) => rowButton(node, mode(item.mode),
      time(item.created_at) + " · " + short(item.run_id), () => loadHistoryDetail(item.run_id)), "没有已保存的决策。");
    state.next = result.next_offset;
    byId("history-next").hidden = state.next === null;
  } catch (error) { message(target, error.message, true); }
}
async function loadHistoryDetail(id) {
  state.run = null;
  const form = byId("feedback-form");
  form.reset(); form.hidden = true;
  status("feedback-status", "");
  byId("open-feedback").hidden = true;
  byId("open-feedback").onclick = null;
  const target = byId("history-detail");
  message(target, "正在读取运行详情…");
  try {
    judgment(target, await api("/decisions/" + id));
    state.run = id;
    form.elements.occurred_on.value = new Intl.DateTimeFormat("sv-SE").format(new Date());
    form.hidden = false;
  } catch (error) { message(target, error.message, true); }
}
async function cognition() {
  const version = byId("cognition-version"), list = byId("version-list");
  const current = await api("/cognition/current");
  clear(version);
  meta(version, [["读取模式", current.source_mode], ["版本", current.version_number],
    ["提交", current.git_commit], ["内容哈希", current.content_sha256]]);
  if (current.source_mode === "legacy") { message(list, "当前使用旧版 Skill。受管模式启用后可查版本历史。"); return; }
  try {
    const data = await api("/cognition/versions");
    resultList(list, data.versions, (parent, item) => rowButton(parent, "版本 " + item.version_number,
      item.operation_type + " · " + short(item.git_commit), async () => {
        const target = byId("version-detail");
        try {
          const loaded = await api("/cognition/versions/" + item.version_id);
          clear(target);
          meta(target, [["版本 ID", loaded.version_id], ["源提交", loaded.git_commit],
            ["当前生效", loaded.active ? "是" : "否"], ["规则引用数", loaded.active_rule_ref_count],
            ["发布时间", time(loaded.created_at)]]);
        } catch (error) { message(target, error.message, true); }
      }));
  } catch (error) { message(list, error.message, true); }
}
async function feedbackList(offset = 0) {
  const list = byId("feedback-list"), form = byId("feedback-search");
  const params = new URLSearchParams({offset});
  for (const field of ["q", "status"]) {
    if (formValue(form, field).trim()) params.set(field, formValue(form, field).trim());
  }
  const result = await api("/feedback?" + params);
  resultList(list, result.feedback, (parent, item) => rowButton(parent, item.title,
    analysisLabels[item.analysis_status] + " · " + item.occurred_on, () => feedbackDetail(item.id)));
  state.feedbackPage = offset;
  state.feedbackNext = result.next_offset;
  byId("feedback-prev").hidden = offset === 0;
  byId("feedback-next").hidden = result.next_offset === null;
}
function showFeedback(id) {
  navigate("feedback");
  return feedbackDetail(id);
}
async function feedbackDetail(id, offset = 0, previousStatus = "unanalysed") {
  state.feedback = id;
  clearTimeout(state.poll);
  const node = byId("feedback-detail"), form = byId("analysis-form");
  form.hidden = true;
  try {
    const result = await api("/feedback/" + encodeURIComponent(id) + "?offset=" + offset);
    if (state.feedback !== id || byId("view-feedback").hidden) return;
    const latest = result.attempts[0];
    const analysisStatus = offset === 0 ? latest?.status || "unanalysed" : previousStatus;
    const candidates = new Map(result.proposals.map((item) => [item.proposal_id, item.status]));
    clear(node);
    node.append(element("h3", result.feedback.title), element("p", result.feedback.body, "text-block"));
    meta(node, [["发生日期", result.feedback.occurred_on], ["分析状态", analysisLabels[analysisStatus] || analysisStatus]]);
    if (analysisStatus === "no_change") node.append(element("p", "本次分析未生成候选规则。"));
    if (result.decision) rowButton(node, "查看关联决策", mode(result.decision.mode), () => {
      navigate("history"); loadHistoryDetail(result.decision.run_id);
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
        rowButton(node, "查看候选", labels[proposalStatus] || proposalStatus, () => showProposal(proposalId));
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
      state.poll = setTimeout(() => feedbackDetail(id), 1000);
    } else {
      status("analysis-status", "");
    }
  } catch (error) {
    if (state.feedback === id) message(node, error.message, true);
  }
}
function showProposal(id) {
  navigate("evolution");
  return loadProposal(id);
}
function prepareGovernance(target) {
  byId("publication-form").reset();
  byId("publication-form").hidden = true;
  state.plan = null;
  clear(byId("publication-result"));
  status("governance-status", "");
  clear(target);
}
async function loadProposal(id) {
  state.proposal = id;
  const view = byId("proposal-detail");
  byId("preview").hidden = true;
  byId("review-form").reset();
  byId("review-form").hidden = true;
  prepareGovernance(byId("proposal-diff"));
  try {
    const record = await api("/cognition/proposals/" + id);
    if (state.proposal !== id) return;
    clear(view);
    meta(view, [["状态", labels[record.status] || record.status], ["当前生效", record.effective ? "是" : "否"],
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
      if (state.proposal !== id) return;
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
  } catch (error) { if (state.proposal === id) message(view, error.message, true); }
}
async function proposals() {
  const filter = byId("proposal-filter").value, target = byId("proposal-list");
  message(target, "正在读取候选规则…");
  try {
    const response = await api("/cognition/proposals" + (filter ? "?status=" + encodeURIComponent(filter) : ""));
    resultList(target, response.proposals, (parent, item) => rowButton(parent, labels[item.status] || item.status,
      time(item.created_at), () => loadProposal(item.proposal_id)));
  } catch (error) { message(target, error.message, true); }
}
function showConfirmation(action, id, digest, phrase) {
  state.plan = {action, id, digest};
  setText("confirmation-phrase", phrase);
  setText("confirm-publication", action === "publish" ? "确认发布" : "确认恢复");
  byId("publication-form").hidden = false;
}
async function openRecovery() {
  state.proposal = null;
  byId("review-form").reset();
  byId("review-form").hidden = true;
  byId("preview").hidden = true;
  message(byId("proposal-detail"), "发布恢复");
  const target = byId("proposal-diff");
  prepareGovernance(target);
  try {
    const status = await api("/cognition/publications");
    if (status.status !== "recovery_required") { message(target, "没有待恢复的发布操作。"); return; }
    if (!status.operation_id) { message(target, "Git 和数据库需要核对，当前没有可执行的恢复计划。", true); return; }
    const id = status.operation_id;
    const plan = await api("/cognition/publications/" + id + "/recovery-plan");
    const description = {cancel: "取消尚未更新 Git 的发布操作", finalize: "补齐已写入 Git 版本的数据库投影",
      blocked: "当前状态无法安全恢复", closed: "此操作已经结束"};
    meta(target, [["目标版本", plan.version_number], ["恢复动作", description[plan.recovery_action]],
      ["当前 Git 提交", plan.head], ["预期前序", plan.expected_git_commit], ["准备提交", plan.new_git_commit]]);
    if (["cancel", "finalize"].includes(plan.recovery_action)) {
      showConfirmation("recover", id, plan.recovery_digest, plan.confirmation_text);
    }
  } catch (error) { message(target, error.message, true); }
}
function reportMetrics(target, data) {
  clear(target);
  meta(target, [["集合类型", data.purpose], ["运行状态", data.status], ["样本数", data.planned_cases],
    ["模型执行覆盖率", formatRate(data.primary.execution_coverage)], ["标签覆盖率", formatRate(data.primary.label_coverage)],
    ["精确选择一致率", formatRate(data.primary.exact_accuracy)], ["有效命中率", formatRate(data.primary.effective_hit_rate)],
    ["弃答率", formatRate(data.primary.abstention_rate)]]);
  for (const [code, count] of Object.entries(data.diagnosis_counts || {})) row(target, code, "出现 " + count + " 次");
}
async function evaluations() {
  const list = byId("evaluation-list");
  const result = await api("/evaluation/runs");
  for (const name of ["a", "b"]) {
    const select = byId("compare-form").elements[name];
    select.replaceChildren(new Option("选择运行", ""));
    for (const item of result.runs) select.add(new Option(short(item.run_id) + " · " + item.purpose, item.run_id));
  }
  resultList(list, result.runs, (parent, item) => rowButton(parent, item.purpose + " · " + item.status,
    time(item.requested_at) + " · " + short(item.run_id), async () => {
      const target = byId("evaluation-detail");
      try { reportMetrics(target, await api("/evaluation/runs/" + item.run_id + "/report")); }
      catch (error) { message(target, error.message, true); }
    }), "尚无评估运行。");
}
async function system() {
  const data = await api("/system/status");
  healthRows(byId("system-health"), data);
  byId("system-health").append(element("p", "检查时间 " + time(data.observed_at), "metadata"));
  const flags = byId("system-flags");
  clear(flags);
  meta(flags, Object.entries(data.capabilities).map(([key, value]) => [key, value ? "启用" : "关闭"]));
}
const loaders = {overview, history, feedback: feedbackList, cognition, evolution: proposals, evaluation: evaluations, system};
const errors = {overview: "overview-health", history: "history-list", cognition: "cognition-version",
  feedback: "feedback-list", evolution: "proposal-list", evaluation: "evaluation-list", system: "system-health"};
function setMenu(open) {
  byId("navigation").classList.toggle("open", open);
  byId("nav-overlay").hidden = !open;
  byId("menu").setAttribute("aria-expanded", String(open));
}
function navigate(name) {
  if (!byId("view-" + name)) return;
  if (name !== "feedback") clearTimeout(state.poll);
  for (const node of document.querySelectorAll("[data-page]")) node.hidden = node.id !== "view-" + name;
  for (const button of document.querySelectorAll("nav [data-view]")) {
    if (button.dataset.view === name) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  const active = document.querySelector("nav [aria-current='page']");
  setText("crumb", active ? active.textContent.trim().slice(1) : "");
  setMenu(false);
  window.scrollTo(0, 0);
  if (loaders[name]) Promise.resolve(loaders[name]()).catch((error) => message(byId(errors[name]), error.message, true));
}
for (const button of document.querySelectorAll("[data-view]")) button.addEventListener("click", () => navigate(button.dataset.view));
byId("menu").addEventListener("click", () => setMenu(byId("menu").getAttribute("aria-expanded") !== "true"));
byId("nav-overlay").addEventListener("click", () => setMenu(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && byId("menu").getAttribute("aria-expanded") === "true") {
    setMenu(false); byId("menu").focus();
  }
});
function applyTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  byId("theme").textContent = dark ? "浅色" : "深色";
  byId("theme").setAttribute("aria-pressed", String(dark));
}
try { applyTheme(localStorage.getItem("dcos_theme") === "dark"); }
catch (_) { applyTheme(false); }
byId("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme !== "dark";
  applyTheme(dark);
  try { localStorage.setItem("dcos_theme", dark ? "dark" : "light"); } catch (_) { /* optional preference */ }
});
byId("logout").addEventListener("click", async () => {
  try { await api("/auth/logout", {}); resetSession(); }
  catch (error) { message(byId("system-health"), error.message, true); navigate("system"); }
});
bindForm("login-form", async () => {
  status("login-status", "正在登录…");
  const challenge = await api("/auth/challenge");
  state.csrf = challenge.csrf_token;
  const token = byId("token").value;
  byId("token").value = "";
  const auth = await api("/auth/login", {token});
  state.csrf = auth.csrf_token; openWorkspace();
}, (error) => { state.csrf = null; byId("token").value = ""; status("login-status", error.message, "error"); });
function showDecisionResult(result) {
  const target = byId("decision-result");
  judgment(target, result);
  if (!result.draft_id && !result.run_id) return;

  const actions = element("div", null, "actions");
  const button = element("button", result.run_id ? "提交反馈" : "保存本次结果", "subtle");
  const notice = element("p", null, "status");
  notice.setAttribute("role", "status");
  button.type = "button";
  actions.append(button, notice);
  target.prepend(actions);
  button.addEventListener("click", async () => {
    if (result.run_id) {
      navigate("history");
      await loadHistoryDetail(result.run_id);
      return;
    }
    button.disabled = true;
    notice.textContent = "正在保存…";
    try {
      const saved = await api("/decisions/drafts/" + result.draft_id + "/save", {authorize_save: true});
      if (actions.isConnected) {
        showDecisionResult(saved);
        status("decision-status", "结果已保存。可直接提交反馈。", "success");
      }
    } catch (error) {
      notice.textContent = error.message;
      notice.dataset.state = "error";
    } finally {
      button.disabled = false;
    }
  });
}

async function loadQuestionHistory(offset = 0) {
  questionHistoryLoad?.abort();
  const load = new AbortController();
  questionHistoryLoad = load;
  const target = byId("question-history-list");
  const prev = byId("question-history-prev"), next = byId("question-history-next");
  prev.hidden = next.hidden = true;
  message(target, "正在读取提问记录…");
  try {
    const data = await api("/questions?limit=" + QUESTION_PAGE_SIZE + "&offset=" + offset, undefined, load.signal);
    if (load.signal.aborted) return;
    const previousOffset = Math.max(0, offset - QUESTION_PAGE_SIZE);
    resultList(target, data.questions, (parent, item) => {
      const entry = element("article", null, "row");
      const remove = element("button", "删除", "subtle");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        if (!window.confirm("删除这条提问记录？")) return;
        const epoch = state.epoch;
        remove.disabled = true;
        try {
          await api("/questions/" + item.id + "/delete", {});
          status("question-history-status", "提问记录已删除。", "success");
          await loadQuestionHistory(data.questions.length === 1 ? previousOffset : offset);
        } catch (error) {
          if (epoch === state.epoch) status("question-history-status", error.message, "error");
          remove.disabled = false;
        }
      });
      const content = element("div");
      content.append(element("small", time(item.created_at)), element("p", item.question, "text-block"));
      entry.append(content, remove);
      parent.append(entry);
    }, "暂无提问记录。");
    prev.hidden = offset === 0;
    next.hidden = data.next_offset === null;
    prev.onclick = () => loadQuestionHistory(previousOffset);
    next.onclick = () => loadQuestionHistory(data.next_offset);
  } catch (error) {
    if (!load.signal.aborted) message(target, error.message, true);
  }
}

byId("question-history").addEventListener("toggle", () => {
  if (byId("question-history").open) {
    status("question-history-status", "");
    loadQuestionHistory();
  }
});
bindForm("decision-form", async (form) => {
  const save = checked(form, "save");
  const payload = {question: formValue(form, "question"), mode: formValue(form, "mode"),
    keywords: formValue(form, "keywords").split(/[,，]/u).map((item) => item.trim()).filter(Boolean),
    include_knowledge: checked(form, "include_knowledge"), enable_web_search: checked(form, "enable_web_search"),
    save_run: save, prepare_save: !save,
    authorize_save: save, authorize_model: checked(form, "consent")};
  if (save) payload.request_id = revisionKey(form, payload);
  payload.submission_id = crypto.randomUUID();
  state.abort = new AbortController();
  byId("cancel-decision").hidden = false;
  status("decision-status", "正在运行决策…");
  try {
    const result = await api("/decisions", payload, state.abort.signal);
    showDecisionResult(result);
    status("decision-status", result.run_id ? "结果已保存。可在决策历史中查看。" : "决策完成。问题可在提问记录中查看。", "success");
  } finally {
    state.abort = null; byId("cancel-decision").hidden = true;
    if (byId("question-history").open) loadQuestionHistory();
  }
}, (error) => status("decision-status", error.name === "AbortError" ? "已停止等待。可在提问记录中核对提交情况。" : error.message, "error"));
byId("cancel-decision").addEventListener("click", () => state.abort?.abort());
byId("history-next").addEventListener("click", () => history(state.next ?? 0));
bindForm("feedback-form", async (form) => {
  const payload = {title: formValue(form, "title"), feedback: formValue(form, "feedback"), occurred_on: formValue(form, "occurred_on"),
    confirmed: checked(form, "confirmed"), run_id: state.run};
  payload.request_id = revisionKey(form, payload);
  const result = await api("/feedback", payload);
  status("feedback-status", "已保存反馈。", "success");
  const open = byId("open-feedback");
  open.hidden = false;
  open.onclick = () => showFeedback(result.id);
}, (error) => status("feedback-status", error.message, "error"));

bindForm("feedback-search", () => feedbackList(), (error) => message(byId("feedback-list"), error.message, true));
function pageFeedback(offset) {
  feedbackList(offset).catch((error) => message(byId("feedback-list"), error.message, true));
}
byId("feedback-prev").addEventListener("click", () => pageFeedback(Math.max(0, state.feedbackPage - 20)));
byId("feedback-next").addEventListener("click", () => pageFeedback(state.feedbackNext));
bindForm("analysis-form", async (form) => {
  const key = state.feedback;
  if (!key) return;
  const payload = {authorize_model: checked(form, "authorize"), reanalyze: form.dataset.reanalyze === "true"};
  payload.request_id = revisionKey(form, {...payload, feedback: key});
  await api("/feedback/" + encodeURIComponent(key) + "/analyses", payload);
  state.receipt.delete(form);
  form.reset();
  await feedbackDetail(key);
}, (error) => status("analysis-status", error.message, "error"));

byId("proposal-filter").addEventListener("change", proposals);
bindForm("review-form", async (form) => {
  const id = state.proposal;
  if (!id) return;
  const token = formValue(form, "credential");
  form.elements.credential.value = "";
  const payload = {decision: formValue(form, "decision"), reason: formValue(form, "reason"),
    digest: form.dataset.digest, baseline_version_id: form.dataset.baseline};
  payload.request_id = revisionKey(form, {...payload, proposal: id});
  await api("/auth/governance/verify", {token, action: "review"});
  await api("/cognition/proposals/" + id + "/review", payload);
  await loadProposal(id);
  await proposals();
  status("governance-status", payload.decision === "approve" ? "批准成功，等待本人发布。" : "候选已拒绝。", "success");
}, (error) => status("governance-status", error.message, "error"));

byId("preview").addEventListener("click", async () => {
  const target = byId("proposal-diff"), id = state.proposal;
  if (!id) return;
  prepareGovernance(target);
  message(target, "正在读取完整发布差异…");
  try {
    const path = "/cognition/proposals/" + id + "/publication-plan";
    const plan = await api(path);
    let diff = plan.diff, next = plan.next_offset;
    while (next !== null) {
      const page = await api(path + "?offset=" + next + "&digest=" + plan.plan_digest);
      diff += page.diff; next = page.next_offset;
    }
    if (state.proposal !== id) return;
    clear(target);
    meta(target, [["当前版本", "v" + plan.current_version_number], ["目标版本", "v" + plan.version_number],
      ["旧哈希", plan.previous_sha256], ["新哈希", plan.content_sha256], ["计划摘要", plan.plan_digest]]);
    target.append(element("pre", diff, "diff"));
    showConfirmation("publish", id, plan.plan_digest, plan.confirmation_text);
  } catch (error) { if (state.proposal === id) message(target, error.message, true); }
});
byId("recovery-open").addEventListener("click", openRecovery);
bindForm("publication-form", async (form) => {
  if (!state.plan) return;
  const {action, id, digest} = state.plan, token = formValue(form, "credential");
  form.elements.credential.value = "";
  const payload = {digest, reason: formValue(form, "reason"), confirmation_text: formValue(form, "confirmation")};
  payload.request_id = revisionKey(form, {...payload, action, id});
  const confirmation = await api("/auth/governance/verify", {token, action, target: id, digest});
  const path = action === "publish" ? "/cognition/proposals/" + id + "/publish" : "/cognition/publications/" + id + "/recover";
  const receipt = await api(path, {...payload, confirmation_token: confirmation.confirmation_token});
  if (["recovery_required", "prepared", "ref_updated"].includes(receipt.state)) {
    form.hidden = true;
    status("governance-status", "检测到部分提交，请打开发布恢复核对操作。", "error");
    return;
  }
  if (receipt.state === "in_progress") {
    status("governance-status", "此操作已提交，等待结果。请检查发布恢复或版本列表。");
    return;
  }
  if (receipt.state === "failed") throw new Error("此操作未完成，请重新预览或检查发布恢复。");
  form.hidden = true;
  byId("preview").hidden = true;
  state.plan = null;
  form.reset();
  status("governance-status", receipt.state === "cancelled" ? "未完成的发布已取消。" : "操作完成。", "success");
  const output = byId("publication-result");
  clear(output);
  const version = receipt.result?.version;
  if (version) {
    meta(output, [["正式版本", "v" + version.version_number], ["Git 提交", version.git_commit],
      ["版本 ID", version.version_id]]);
    rowButton(output, "查看新版本", "v" + version.version_number, () => navigate("cognition"));
  }
  await proposals();
}, (error) => status("governance-status", error.message, "error"));

function searchResults(id, targetId, build, render, empty) {
  const target = byId(targetId);
  bindForm(id, async (form) => {
    message(target, "正在查询…");
    const [path, payload] = build(form);
    const data = await api(path, payload);
    resultList(target, data.matches, render, empty);
  }, (error) => message(target, error.message, true));
}
searchResults("cognition-form", "cognition-results",
  (form) => ["/cognition/search?query=" + encodeURIComponent(formValue(form, "query"))],
  (parent, item) => detail(parent, item.heading + " · " + item.status, item.content), "没有匹配的认知章节。");
searchResults("memory-form", "memory-results",
  (form) => ["/memory?query=" + encodeURIComponent(formValue(form, "query")) +
    (formValue(form, "kind") ? "&kind=" + encodeURIComponent(formValue(form, "kind")) : "")],
  (parent, item) => {
    row(parent, item.title, item.kind + " · " + (labels[item.status] || item.status) + " · " + item.source);
    detail(parent, "查看正文 · " + item.occurred_on, item.body);
  }, "没有匹配的记忆。");
searchResults("knowledge-form", "knowledge-results", (form) => ["/knowledge/search", {query: formValue(form, "query")}],
  (parent, item) => detail(parent, (item.filename || item.source_id) + (item.chunk_id ? " · " + item.chunk_id : ""),
    item.text), "知识库可用，但没有匹配片段。");
bindForm("compare-form", async (form) => {
  const target = byId("compare-detail");
  message(target, "正在比较…");
  const query = new URLSearchParams({a: formValue(form, "a"), b: formValue(form, "b")});
  const data = await api("/evaluation/compare?" + query);
  clear(target);
  meta(target, [["比较方式", data.comparison_type === "controlled" ? "受控配对" : "描述性比较"],
    ["共同可评估覆盖率", formatRate(data.common_evaluable_coverage)], ["设置差异", data.mismatches.join("、") || "无"],
    ["A 有效命中率", formatRate(data.a.effective_hit_rate)], ["B 有效命中率", formatRate(data.b.effective_hit_rate)],
    ["一致率差（百分点）", data.exact_accuracy_difference_pp ?? "未评估"]]);
}, (error) => message(byId("compare-detail"), error.message, true));
byId("refresh").addEventListener("click", () => system().catch((error) => message(byId("system-health"), error.message, true)));
api("/auth/session").then((value) => { state.csrf = value.csrf_token; openWorkspace(); }).catch(() => resetSession());