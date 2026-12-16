"use strict";

const byId = (id) => document.getElementById(id);
const state = {csrf: null, epoch: 0, run: null, proposal: null, next: null, abort: null, receipt: new WeakMap()};
const labels = {ok: "正常", unavailable: "不可用", degraded: "部分可用", not_tested: "未探测",
  not_configured: "未配置", recovery_required: "需恢复", skipped: "已跳过", empty: "无匹配",
  pending_review: "待审核", approved_pending_publication: "待发布", published: "曾发布", rejected: "已拒绝", stale: "已过期"};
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
  state.abort = null;
  state.csrf = null; state.run = null; state.proposal = null; state.next = null; state.receipt = new WeakMap();
  byId("workspace").hidden = true;
  byId("login-view").hidden = false;
  byId("token").value = "";
  for (const form of document.querySelectorAll("#workspace form")) form.reset();
  for (const id of ["decision-result", "history-detail", "proposal-detail", "proposal-diff", "version-detail",
    "cognition-results", "memory-results", "knowledge-results", "evaluation-detail", "compare-detail"]) {
    message(byId(id), "暂无可展示的内容。");
  }
  byId("feedback-form").hidden = true;
  byId("preview").hidden = true;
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
function judgment(target, data, saved = Boolean(data.run_id)) {
  clear(target);
  const analysis = data.judgment;
  target.append(pill(data.mode === "twin" ? "模拟，非本人实际决定" : "辅助分析"));
  if (data.inputs?.question) {
    target.append(element("h3", "原始问题"), element("p", data.inputs.question, "text-block"));
  }
  target.append(element("h3", "结论"), element("p", analysis.conclusion, "text-block"));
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
async function proposals() {
  const filter = byId("proposal-filter").value;
  const target = byId("proposal-list");
  message(target, "正在读取候选规则…");
  try {
    const response = await api("/cognition/proposals" + (filter ? "?status=" + encodeURIComponent(filter) : ""));
    resultList(target, response.proposals, (parent, item) => rowButton(parent, labels[item.status] || item.status,
      time(item.created_at) + " · " + short(item.proposal_id), async () => {
        const view = byId("proposal-detail");
        byId("preview").hidden = true;
        clear(byId("proposal-diff"));
        try {
          const record = await api("/cognition/proposals/" + item.proposal_id);
          clear(view);
          meta(view, [["状态", labels[record.status] || record.status], ["当前生效", record.effective ? "是" : "否"],
            ["候选 ID", record.proposal_id], ["基线提交", record.base_git_commit]]);
          for (const [key, name] of [["old_rule", "原规则"], ["proposed_rule", "建议内容"],
            ["rationale", "理由"], ["conditions", "适用条件"]]) {
            if (record.candidate?.[key]) detail(view, name, [record.candidate[key]].flat().join("\n"));
          }
          for (const audit of record.review_events || []) detail(view, audit.action + " · " + time(audit.created_at), audit.reason);
          state.proposal = item.proposal_id;
          byId("preview").hidden = record.status !== "approved_pending_publication";
        } catch (error) { message(view, error.message, true); }
      }));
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
const loaders = {overview, history, cognition, evolution: proposals, evaluation: evaluations, system};
const errors = {overview: "overview-health", history: "history-list", cognition: "cognition-version",
  evolution: "proposal-list", evaluation: "evaluation-list", system: "system-health"};
function setMenu(open) {
  byId("navigation").classList.toggle("open", open);
  byId("nav-overlay").hidden = !open;
  byId("menu").setAttribute("aria-expanded", String(open));
}
function navigate(name) {
  if (!byId("view-" + name)) return;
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
bindForm("decision-form", async (form) => {
  const save = checked(form, "save");
  const payload = {question: formValue(form, "question"), mode: formValue(form, "mode"),
    keywords: formValue(form, "keywords").split(/[,，]/u).map((item) => item.trim()).filter(Boolean),
    include_knowledge: checked(form, "include_knowledge"), enable_web_search: checked(form, "enable_web_search"),
    save_run: save, authorize_save: save, authorize_model: checked(form, "consent")};
  if (save) payload.request_id = revisionKey(form, payload);
  state.abort = new AbortController();
  byId("cancel-decision").hidden = false;
  status("decision-status", "正在运行决策…");
  try {
    const result = await api("/decisions", payload, state.abort.signal);
    judgment(byId("decision-result"), result);
    status("decision-status", result.run_id ? "结果已保存。可在决策历史中查看。" : "决策完成，未保存。", "success");
  } finally {
    state.abort = null; byId("cancel-decision").hidden = true;
  }
}, (error) => status("decision-status", error.name === "AbortError" ? "已停止等待。若请求保存，请先核对历史。" : error.message, "error"));
byId("cancel-decision").addEventListener("click", () => state.abort?.abort());
byId("history-next").addEventListener("click", () => history(state.next ?? 0));
bindForm("feedback-form", async (form) => {
  const payload = {title: formValue(form, "title"), feedback: formValue(form, "feedback"), occurred_on: formValue(form, "occurred_on"),
    confirmed: checked(form, "confirmed"), run_id: state.run};
  payload.request_id = revisionKey(form, payload);
  const result = await api("/feedback", payload);
  status("feedback-status", "已进入待审核队列 · " + short(result.id), "success");
}, (error) => status("feedback-status", error.message, "error"));
byId("proposal-filter").addEventListener("change", proposals);
byId("preview").addEventListener("click", async () => {
  const target = byId("proposal-diff");
  message(target, "正在读取发布差异…");
  try {
    const diff = await api("/cognition/proposals/" + state.proposal + "/preview");
    clear(target);
    meta(target, [["旧哈希", diff.previous_sha256], ["新哈希", diff.content_sha256], ["计划摘要", diff.plan_digest]]);
    target.append(element("pre", diff.diff, "diff"));
    if (diff.truncated) target.append(element("p", "差异已截断。使用本地 CLI 查看完整预览。"));
  } catch (error) { message(target, error.message, true); }
});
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
