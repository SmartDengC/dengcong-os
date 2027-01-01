import {api, bindForm, endSession, getCsrf, latest, leavePage, onExpired, sessionGuard, setCsrf} from "./api.js";
import {byId, clear, detail, element, formValue, labels, message, meta, pill, resultList,
        row, rowButton, setText, short, status, time} from "./ui.js";
import {createDecisions} from "./decisions.js";
import {createGovernance} from "./governance.js";
import {evaluations, formatRate} from "./evaluation.js";
import {createReadAloud} from "./read-aloud.js";
import {createQuestions} from "./questions.js";
import {createModelConfig} from "./model-config.js";

const readAloud = createReadAloud();
const questions = createQuestions();
const decisions = createDecisions(navigate, readAloud);
const governance = createGovernance(navigate);
const modelConfig = createModelConfig(refreshHealth);
const {history, renderHistoryList} = decisions;
const {feedbackList, proposals} = governance;
const checkNames = {database: "数据库", core_schema: "核心数据表", publication_schema: "发布账本",
  evaluation_schema: "评估数据表", web_schema: "工作台迁移", cognition: "正式认知", model: "模型服务", knowledge: "SuperMew"};
const capabilityNames = {
  web: "Web 工作台", model_context: "模型上下文", feedback: "反馈写入",
  evolution: "认知进化", publication: "认知发布", skill_export: "Skill 导出",
  evaluation: "认知评估", evaluation_model_calls: "评估模型调用", web_governance: "Web 治理审批",
};
const pymoldState = {
  instance: null,
  questionsInstance: null,
  feedbackInstance: null,
  cognitionInstance: null,
  evolutionInstance: null,
  memoryInstance: null,
  knowledgeInstance: null,
  evaluationInstance: null,
  modulePromise: null,
  cssPromise: null,
  mountPromise: null,
  questionsMountPromise: null,
  feedbackMountPromise: null,
  cognitionMountPromise: null,
  evolutionMountPromise: null,
  memoryMountPromise: null,
  knowledgeMountPromise: null,
  evaluationMountPromise: null,
  failed: false,
  active: false,
  questionsActive: false,
  feedbackActive: false,
  cognitionActive: false,
  evolutionActive: false,
  memoryActive: false,
  knowledgeActive: false,
  evaluationActive: false,
  preloadScheduled: false,
};
onExpired(resetSession);
function resetPymold() {
  pymoldState.active = false;
  pymoldState.questionsActive = false;
  pymoldState.feedbackActive = false;
  pymoldState.cognitionActive = false;
  pymoldState.evolutionActive = false;
  pymoldState.memoryActive = false;
  pymoldState.knowledgeActive = false;
  pymoldState.evaluationActive = false;
  for (const key of ["instance", "questionsInstance", "feedbackInstance", "cognitionInstance",
                     "evolutionInstance", "memoryInstance", "knowledgeInstance", "evaluationInstance"]) {
    if (pymoldState[key]) {
      try { pymoldState[key].reset(); } catch (_) { /* ignore */ }
      try { pymoldState[key].unmount(); } catch (_) { /* ignore */ }
      pymoldState[key] = null;
    }
  }
  pymoldState.mountPromise = null;
  pymoldState.questionsMountPromise = null;
  pymoldState.feedbackMountPromise = null;
  pymoldState.cognitionMountPromise = null;
  pymoldState.evolutionMountPromise = null;
  pymoldState.memoryMountPromise = null;
  pymoldState.knowledgeMountPromise = null;
  pymoldState.evaluationMountPromise = null;
  for (const name of ["history", "questions", "feedback", "cognition", "evolution", "memory", "knowledge", "evaluation"]) {
    const mount = byId(`pymold-${name}-mount`);
    if (mount) clear(mount);
    const loading = byId(`pymold-${name}-loading`);
    if (loading) loading.hidden = false;
  }
}
function ensurePymoldCss() {
  if (pymoldState.cssPromise) return pymoldState.cssPromise;
  const existing = document.querySelector('link[data-pymold-css="1"]');
  if (existing) {
    pymoldState.cssPromise = Promise.resolve();
    return pymoldState.cssPromise;
  }
  pymoldState.cssPromise = new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "/static/pymold/pymold.css";
    link.dataset.pymoldCss = "1";
    link.addEventListener("load", () => resolve(), {once: true});
    link.addEventListener("error", () => {
      link.remove();
      pymoldState.cssPromise = null;
      reject(new Error("无法加载新版决策历史样式。"));
    }, {once: true});
    document.head.append(link);
  });
  return pymoldState.cssPromise;
}
function loadPymoldModule() {
  if (pymoldState.modulePromise) return pymoldState.modulePromise;
  pymoldState.modulePromise = Promise.all([
    ensurePymoldCss(),
    import("/static/pymold/embed.js"),
  ]).then(([, mod]) => {
    if (typeof mod?.mountDecisionHistory !== "function") {
      throw new Error("新版决策历史模块缺少挂载入口。");
    }
    return mod;
  }).catch((error) => {
    pymoldState.modulePromise = null;
    pymoldState.failed = true;
    throw error;
  });
  return pymoldState.modulePromise;
}
function schedulePymoldPreload() {
  if (pymoldState.preloadScheduled || pymoldState.failed || pymoldState.modulePromise) return;
  pymoldState.preloadScheduled = true;
  const run = () => {
    if (byId("workspace").hidden || pymoldState.failed || pymoldState.modulePromise) return;
    loadPymoldModule().catch(() => { /* silently fall back to legacy when opened */ });
  };
  if (typeof window.requestIdleCallback === "function") {
    window.requestIdleCallback(run, {timeout: 1500});
  } else {
    window.setTimeout(run, 400);
  }
}
function setHistoryLayoutMode(isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle("is-history-pymold", isPymold);
  if (content) content.classList.toggle("is-history-pymold", isPymold);
  byId("history-pymold-wrap").hidden = !isPymold;
  byId("history-legacy-wrap").hidden = isPymold;
}
function ensurePymoldHistory(initialRunId = "") {
  if (pymoldState.instance) {
    pymoldState.instance.setCsrfToken(getCsrf());
    pymoldState.instance.setActive(true);
    if (initialRunId) pymoldState.instance.selectRun(initialRunId);
    byId("pymold-history-loading").hidden = true;
    return Promise.resolve(pymoldState.instance);
  }
  if (pymoldState.mountPromise) return pymoldState.mountPromise;
  const mount = byId("pymold-history-mount");
  const loading = byId("pymold-history-loading");
  loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.mountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    clear(mount);
    const instance = mod.mountDecisionHistory(mount, {
      csrfToken: getCsrf(),
      initialRunId: initialRunId || "",
      syncUrl: pymoldState.active,
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
    });
    pymoldState.instance = instance;
    loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.mountPromise = null;
  });
  return pymoldState.mountPromise;
}
function setQuestionsLayoutMode(isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle("is-questions-pymold", isPymold);
  if (content) content.classList.toggle("is-questions-pymold", isPymold);
  const wrap = byId("questions-pymold-wrap");
  const legacy = byId("questions-legacy-wrap");
  if (wrap) wrap.hidden = !isPymold;
  if (legacy) legacy.hidden = isPymold;
}
function ensurePymoldQuestions() {
  if (pymoldState.questionsInstance) {
    pymoldState.questionsInstance.setCsrfToken(getCsrf());
    pymoldState.questionsInstance.refresh();
    byId("pymold-questions-loading").hidden = true;
    return Promise.resolve(pymoldState.questionsInstance);
  }
  if (pymoldState.questionsMountPromise) return pymoldState.questionsMountPromise;
  const mount = byId("pymold-questions-mount");
  const loading = byId("pymold-questions-loading");
  loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.questionsMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountQuestionRecords !== "function") {
      throw new Error("新版提问记录模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountQuestionRecords(mount, {
      csrfToken: getCsrf(),
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
    });
    pymoldState.questionsInstance = instance;
    loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.questionsMountPromise = null;
  });
  return pymoldState.questionsMountPromise;
}
function setFeedbackLayoutMode(isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle("is-feedback-pymold", isPymold);
  if (content) content.classList.toggle("is-feedback-pymold", isPymold);
  const wrap = byId("feedback-pymold-wrap");
  const legacy = byId("feedback-legacy-wrap");
  if (wrap) wrap.hidden = !isPymold;
  if (legacy) legacy.hidden = isPymold;
}
function ensurePymoldFeedback(initialFeedbackId = "") {
  if (pymoldState.feedbackInstance) {
    pymoldState.feedbackInstance.setCsrfToken(getCsrf());
    pymoldState.feedbackInstance.setActive(true);
    if (initialFeedbackId) {
      pymoldState.feedbackInstance.selectFeedback(initialFeedbackId);
    } else {
      pymoldState.feedbackInstance.refresh();
    }
    const loading = byId("pymold-feedback-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.feedbackInstance);
  }
  if (pymoldState.feedbackMountPromise) return pymoldState.feedbackMountPromise;
  const mount = byId("pymold-feedback-mount");
  const loading = byId("pymold-feedback-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.feedbackMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountFeedback !== "function") {
      throw new Error("新版反馈管理模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountFeedback(mount, {
      csrfToken: getCsrf(),
      initialFeedbackId: initialFeedbackId || "",
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
      onNavigateHistory: (runId) => navigate("history", runId),
      onNavigateEvolution: (proposalId) => navigate("evolution", proposalId),
    });
    if (!pymoldState.feedbackActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.feedbackInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.feedbackMountPromise = null;
  });
  return pymoldState.feedbackMountPromise;
}
function setCognitionLayoutMode(isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle("is-cognition-pymold", isPymold);
  if (content) content.classList.toggle("is-cognition-pymold", isPymold);
  const wrap = byId("cognition-pymold-wrap");
  const legacy = byId("cognition-legacy-wrap");
  if (wrap) wrap.hidden = !isPymold;
  if (legacy) legacy.hidden = isPymold;
}
function ensurePymoldCognition(initialVersionId = "") {
  if (pymoldState.cognitionInstance) {
    pymoldState.cognitionInstance.setCsrfToken(getCsrf());
    pymoldState.cognitionInstance.setActive(true);
    if (initialVersionId) {
      pymoldState.cognitionInstance.selectVersion(initialVersionId);
    } else {
      pymoldState.cognitionInstance.refresh();
    }
    const loading = byId("pymold-cognition-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.cognitionInstance);
  }
  if (pymoldState.cognitionMountPromise) return pymoldState.cognitionMountPromise;
  const mount = byId("pymold-cognition-mount");
  const loading = byId("pymold-cognition-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.cognitionMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountCognition !== "function") {
      throw new Error("新版个人认知模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountCognition(mount, {
      csrfToken: getCsrf(),
      initialVersionId: initialVersionId || "",
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
      onNavigateEvolution: (proposalId) => navigate("evolution", proposalId),
    });
    if (!pymoldState.cognitionActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.cognitionInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.cognitionMountPromise = null;
  });
  return pymoldState.cognitionMountPromise;
}
function setEvolutionLayoutMode(isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle("is-evolution-pymold", isPymold);
  if (content) content.classList.toggle("is-evolution-pymold", isPymold);
  const wrap = byId("evolution-pymold-wrap");
  const legacy = byId("evolution-legacy-wrap");
  if (wrap) wrap.hidden = !isPymold;
  if (legacy) legacy.hidden = isPymold;
}
function ensurePymoldEvolution(initialProposalId = "") {
  if (pymoldState.evolutionInstance) {
    pymoldState.evolutionInstance.setCsrfToken(getCsrf());
    pymoldState.evolutionInstance.setActive(true);
    if (initialProposalId) {
      pymoldState.evolutionInstance.selectProposal(initialProposalId);
    } else {
      pymoldState.evolutionInstance.refresh();
    }
    const loading = byId("pymold-evolution-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.evolutionInstance);
  }
  if (pymoldState.evolutionMountPromise) return pymoldState.evolutionMountPromise;
  const mount = byId("pymold-evolution-mount");
  const loading = byId("pymold-evolution-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.evolutionMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountEvolution !== "function") {
      throw new Error("新版认知进化模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountEvolution(mount, {
      csrfToken: getCsrf(),
      initialProposalId: initialProposalId || "",
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
    });
    if (!pymoldState.evolutionActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.evolutionInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.evolutionMountPromise = null;
  });
  return pymoldState.evolutionMountPromise;
}
function setPymoldSimpleLayout(name, isPymold) {
  const main = document.querySelector("main");
  const content = document.querySelector(".content");
  if (main) main.classList.toggle(`is-${name}-pymold`, isPymold);
  if (content) content.classList.toggle(`is-${name}-pymold`, isPymold);
  const wrap = byId(`${name}-pymold-wrap`);
  const legacy = byId(`${name}-legacy-wrap`);
  if (wrap) wrap.hidden = !isPymold;
  if (legacy) legacy.hidden = isPymold;
}
function ensurePymoldMemory() {
  if (pymoldState.memoryInstance) {
    pymoldState.memoryInstance.setCsrfToken(getCsrf());
    pymoldState.memoryInstance.setActive(true);
    const loading = byId("pymold-memory-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.memoryInstance);
  }
  if (pymoldState.memoryMountPromise) return pymoldState.memoryMountPromise;
  const mount = byId("pymold-memory-mount");
  const loading = byId("pymold-memory-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.memoryMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountMemory !== "function") {
      throw new Error("新版长期记忆模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountMemory(mount, {
      csrfToken: getCsrf(),
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
      onNavigateHistory: (runId) => navigate("history", runId),
    });
    if (!pymoldState.memoryActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.memoryInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.memoryMountPromise = null;
  });
  return pymoldState.memoryMountPromise;
}
function ensurePymoldKnowledge() {
  if (pymoldState.knowledgeInstance) {
    pymoldState.knowledgeInstance.setCsrfToken(getCsrf());
    pymoldState.knowledgeInstance.setActive(true);
    const loading = byId("pymold-knowledge-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.knowledgeInstance);
  }
  if (pymoldState.knowledgeMountPromise) return pymoldState.knowledgeMountPromise;
  const mount = byId("pymold-knowledge-mount");
  const loading = byId("pymold-knowledge-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.knowledgeMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountKnowledge !== "function") {
      throw new Error("新版知识检索模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountKnowledge(mount, {
      csrfToken: getCsrf(),
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
    });
    if (!pymoldState.knowledgeActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.knowledgeInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.knowledgeMountPromise = null;
  });
  return pymoldState.knowledgeMountPromise;
}
function ensurePymoldEvaluation() {
  if (pymoldState.evaluationInstance) {
    pymoldState.evaluationInstance.setCsrfToken(getCsrf());
    pymoldState.evaluationInstance.setActive(true);
    pymoldState.evaluationInstance.refresh();
    const loading = byId("pymold-evaluation-loading");
    if (loading) loading.hidden = true;
    return Promise.resolve(pymoldState.evaluationInstance);
  }
  if (pymoldState.evaluationMountPromise) return pymoldState.evaluationMountPromise;
  const mount = byId("pymold-evaluation-mount");
  const loading = byId("pymold-evaluation-loading");
  if (loading) loading.hidden = false;
  const currentSession = sessionGuard();
  pymoldState.evaluationMountPromise = loadPymoldModule().then((mod) => {
    if (!currentSession()) return null;
    if (typeof mod?.mountEvaluation !== "function") {
      throw new Error("新版认知评估模块缺少挂载入口。");
    }
    clear(mount);
    const instance = mod.mountEvaluation(mount, {
      csrfToken: getCsrf(),
      onUnauthorized: (msg) => resetSession(msg || "会话已失效，请重新登录。"),
    });
    if (!pymoldState.evaluationActive) {
      instance.leave();
      instance.setActive(false);
    }
    pymoldState.evaluationInstance = instance;
    if (loading) loading.hidden = true;
    return instance;
  }).finally(() => {
    pymoldState.evaluationMountPromise = null;
  });
  return pymoldState.evaluationMountPromise;
}
function clearExtraPymoldLayouts(except = "") {
  for (const name of ["memory", "knowledge", "evaluation"]) {
    if (name !== except) setPymoldSimpleLayout(name, false);
  }
}
function setStickyFooter(enabled) {
  const main = document.querySelector("main");
  if (main) main.classList.toggle("is-sticky-footer", Boolean(enabled));
}
function resetSession(note = "") {
  readAloud.reset({clearCache: true});
  questions.reset();
  resetPymold();
  endSession();
  status("logout-status", "");
  decisions.reset();
  governance.leave();
  modelConfig.reset();
  setHistoryLayoutMode(false);
  setQuestionsLayoutMode(false);
  setFeedbackLayoutMode(false);
  setCognitionLayoutMode(false);
  setEvolutionLayoutMode(false);
  clearExtraPymoldLayouts();
  setStickyFooter(false);
  byId("dev-sync-panel").hidden = true;
  status("dev-sync-status", "");
  for (const id of ["recent-runs", "history-list", "proposal-list", "version-list", "evaluation-list",
                    "overview-health", "system-health", "system-flags", "cognition-version"]) clear(byId(id));
  for (const select of byId("compare-form").querySelectorAll("select")) select.replaceChildren();
  for (const id of ["summary-version", "summary-hash", "summary-health", "summary-time", "summary-proposals",
                    "summary-evaluation", "summary-coverage"]) setText(id, "—");
  byId("workspace").hidden = true;
  byId("login-view").hidden = false;
  byId("token").value = "";
  for (const form of document.querySelectorAll("#workspace form")) form.reset();
  for (const id of ["history-detail", "proposal-detail", "proposal-diff", "version-detail",
    "cognition-results", "memory-results", "knowledge-results", "evaluation-detail", "compare-detail",
    "feedback-list", "feedback-detail", "publication-result"]) {
    message(byId(id), "暂无可展示的内容。");
  }
  for (const id of ["preview", "review-form", "publication-form", "analysis-form"]) byId(id).hidden = true;
  for (const id of ["analysis-status", "governance-status"]) status(id, "");
  status("login-status", note, note ? "error" : "");
}
function safeNextPath() {
  const raw = new URLSearchParams(window.location.search).get("next");
  if (!raw || !raw.startsWith("/") || raw.startsWith("//")) return null;
  try {
    const target = new URL(raw, window.location.origin);
    if (target.origin !== window.location.origin) return null;
    if (target.pathname === "/history" || target.pathname === "/history/legacy") {
      return `${target.pathname}${target.search}${target.hash}`;
    }
  } catch (_) {
    return null;
  }
  return null;
}

function historyUrl(id, {legacy = false} = {}) {
  const base = legacy ? "/history/legacy" : "/history";
  return id ? base + "?run_id=" + encodeURIComponent(id) : base;
}

function replaceLocation(path) {
  const current = `${window.location.pathname}${window.location.search}`;
  if (current === path) return;
  try {
    window.history.replaceState({}, "", path);
  } catch (_) { /* ignore history restrictions */ }
}

function openWorkspace() {
  byId("login-view").hidden = true;
  byId("workspace").hidden = false;
  byId("token").value = "";
  const nextPath = safeNextPath();
  if (nextPath) {
    replaceLocation(nextPath);
  }
  const params = new URLSearchParams(window.location.search);
  const runId = params.get("run_id") || params.get("id") || undefined;
  if (window.location.pathname === "/history/legacy") {
    navigate("history", runId, {legacy: true});
    return;
  }
  if (window.location.pathname === "/history") {
    navigate("history", runId, {legacy: false});
    return;
  }
  const requested = params.get("view");
  const legacy = params.get("legacy") === "1";
  if (requested === "history") {
    navigate("history", runId, {legacy});
    schedulePymoldPreload();
    return;
  }
  if (requested && byId("view-" + requested)) {
    navigate(requested, runId, {legacy});
    schedulePymoldPreload();
    return;
  }
  navigate("overview");
  schedulePymoldPreload();
}
function healthRows(target, value) {
  clear(target);
  for (const [name, check] of Object.entries(value.checks)) row(target, checkNames[name] || name, null, pill(check.status));
}
async function overview() {
  const current = latest("overview");
  const [health, history, pending, approved, evaluations] = await Promise.allSettled([
    api("/system/status"), api("/decisions?limit=5"), api("/cognition/proposals?status=pending_review&limit=50"),
    api("/cognition/proposals?status=approved_pending_publication&limit=50"), api("/evaluation/runs?limit=1"),
  ]);
  if (!current()) return;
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
  const latestRun = evaluations.status === "fulfilled" ? evaluations.value.runs[0] : null;
  setText("summary-evaluation", evaluations.status === "rejected" ? "不可用" : "未评估");
  setText("summary-coverage", "暂无覆盖率");
  if (latestRun) {
    try {
      const value = await api("/evaluation/runs/" + latestRun.run_id + "/report");
      if (!current()) return;
      setText("summary-evaluation", formatRate(value.primary.exact_accuracy));
      setText("summary-coverage", "覆盖率 " + formatRate(value.primary.execution_coverage));
    } catch (_) { if (current()) setText("summary-evaluation", "不可用"); }
  }
}
async function cognition() {
  const visible = latest("cognition");
  const version = byId("cognition-version"), list = byId("version-list");
  const current = await api("/cognition/current");
  if (!visible()) return;
  clear(version);
  meta(version, [["读取模式", current.source_mode], ["版本", current.version_number],
    ["提交", current.git_commit], ["内容哈希", current.content_sha256]]);
  if (current.source_mode === "legacy") { message(list, "当前使用旧版 Skill。受管模式启用后可查版本历史。"); return; }
  try {
    const data = await api("/cognition/versions");
    if (!visible()) return;
    resultList(list, data.versions, (parent, item) => rowButton(parent, "版本 " + item.version_number,
      (labels[item.state] || item.operation_type) + " · " + short(item.git_commit), async () => {
        const selected = latest("version-detail");
        const target = byId("version-detail");
        try {
          const loaded = await api("/cognition/versions/" + item.version_id);
          if (!selected()) return;
          clear(target);
          meta(target, [["版本 ID", loaded.version_id], ["源提交", loaded.git_commit],
            ["当前生效", loaded.active ? "是" : "否"], ["规则引用数", loaded.active_rule_ref_count],
            ["发布时间", time(loaded.created_at)]]);
        } catch (error) { if (selected()) message(target, error.message, true); }
      }));
  } catch (error) { if (visible()) message(list, error.message, true); }
}
async function refreshHealth() {
  const current = latest("system-health");
  let data;
  try { data = await api("/system/status"); }
  catch (error) {
    if (current()) message(byId("system-health"), error.message, true);
    return;
  }
  if (!current()) return;
  healthRows(byId("system-health"), data);
  byId("system-health").append(element("p", "检查时间 " + time(data.observed_at), "metadata"));
  const flags = byId("system-flags");
  clear(flags);
  meta(flags, Object.entries(data.capabilities || {}).map(([key, value]) => [capabilityNames[key] || key, value ? "启用" : "关闭"]));
}
async function refreshDevSync() {
  const current = latest("dev-sync");
  const panel = byId("dev-sync-panel");
  try {
    const info = await api("/system/dev-sync");
    if (!current()) return;
    panel.hidden = !info.enabled;
    if (info.enabled) {
      setText("dev-sync-target", info.target_db || "测试库");
      byId("dev-sync-run").disabled = false;
    }
  } catch (_) {
    if (current()) panel.hidden = true;
  }
}
async function system() {
  await Promise.allSettled([refreshHealth(), modelConfig.load(), refreshDevSync()]);
}
const loaders = {overview, history, questions: questions.load, feedback: feedbackList, cognition,
  evolution: proposals, evaluation: evaluations, system};
const errors = {overview: "overview-health", history: "history-list", questions: "question-history-list", cognition: "cognition-version",
  feedback: "feedback-list", evolution: "proposal-list", evaluation: "evaluation-list", system: "system-health"};
function setMenu(open) {
  byId("navigation").classList.toggle("open", open);
  byId("nav-overlay").hidden = !open;
  byId("menu").setAttribute("aria-expanded", String(open));
}
function showLegacyHistory(id) {
  setHistoryLayoutMode(false);
  pymoldState.active = false;
  pymoldState.instance?.setActive(false);
  replaceLocation(historyUrl(id, {legacy: true}));
  const current = latest("navigation");
  history().catch((error) => {
    if (current()) message(byId("history-list"), error.message, true);
  });
  if (id) decisions.loadHistoryDetail(id);
}
function showLegacyQuestions() {
  setQuestionsLayoutMode(false);
  pymoldState.questionsActive = false;
  const current = latest("questions");
  questions.load().catch((error) => {
    if (current()) message(byId("question-history-list"), error.message, true);
  });
}
function showLegacyFeedback(id) {
  setFeedbackLayoutMode(false);
  pymoldState.feedbackActive = false;
  pymoldState.feedbackInstance?.leave();
  pymoldState.feedbackInstance?.setActive(false);
  const current = latest("feedback");
  feedbackList().catch((error) => {
    if (current()) message(byId("feedback-list"), error.message, true);
  });
  if (id) governance.feedbackDetail(id);
}
function showLegacyCognition() {
  setCognitionLayoutMode(false);
  pymoldState.cognitionActive = false;
  pymoldState.cognitionInstance?.leave();
  pymoldState.cognitionInstance?.setActive(false);
  const current = latest("cognition");
  cognition().catch((error) => {
    if (current()) message(byId("cognition-version"), error.message, true);
  });
}
function showLegacyEvolution(id) {
  setEvolutionLayoutMode(false);
  pymoldState.evolutionActive = false;
  pymoldState.evolutionInstance?.leave();
  pymoldState.evolutionInstance?.setActive(false);
  const current = latest("evolution");
  proposals().catch((error) => {
    if (current()) message(byId("proposal-list"), error.message, true);
  });
  if (id) governance.loadProposal(id);
}
function showLegacyMemory() {
  setPymoldSimpleLayout("memory", false);
  pymoldState.memoryActive = false;
  pymoldState.memoryInstance?.leave();
  pymoldState.memoryInstance?.setActive(false);
}
function showLegacyKnowledge() {
  setPymoldSimpleLayout("knowledge", false);
  pymoldState.knowledgeActive = false;
  pymoldState.knowledgeInstance?.leave();
  pymoldState.knowledgeInstance?.setActive(false);
}
function showLegacyEvaluation() {
  setPymoldSimpleLayout("evaluation", false);
  pymoldState.evaluationActive = false;
  pymoldState.evaluationInstance?.leave();
  pymoldState.evaluationInstance?.setActive(false);
  const current = latest("evaluation");
  evaluations().catch((error) => {
    if (current()) message(byId("evaluation-list"), error.message, true);
  });
}
function navigate(name, id, {legacy = false} = {}) {
  if (!byId("view-" + name)) return;
  readAloud.reset();
  questions.leave();
  if (pymoldState.questionsActive && name !== "questions") {
    pymoldState.questionsInstance?.leave();
  }
  if (pymoldState.feedbackActive && name !== "feedback") {
    pymoldState.feedbackInstance?.leave();
    pymoldState.feedbackInstance?.setActive(false);
    pymoldState.feedbackActive = false;
  }
  if (pymoldState.cognitionActive && name !== "cognition") {
    pymoldState.cognitionInstance?.leave();
    pymoldState.cognitionInstance?.setActive(false);
    pymoldState.cognitionActive = false;
  }
  if (pymoldState.evolutionActive && name !== "evolution") {
    pymoldState.evolutionInstance?.leave();
    pymoldState.evolutionInstance?.setActive(false);
    pymoldState.evolutionActive = false;
  }
  for (const extra of ["memory", "knowledge", "evaluation"]) {
    if (pymoldState[extra + "Active"] && name !== extra) {
      pymoldState[extra + "Instance"]?.leave();
      pymoldState[extra + "Instance"]?.setActive(false);
      pymoldState[extra + "Active"] = false;
    }
  }
  clearExtraPymoldLayouts(name);
  governance.leave();
  leavePage();
  const current = latest("navigation");
  for (const node of document.querySelectorAll("[data-page]")) node.hidden = node.id !== "view-" + name;
  for (const button of document.querySelectorAll("nav [data-view]")) {
    if (button.dataset.view === name) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  const active = document.querySelector("nav [aria-current='page']");
  setText("crumb", active ? active.textContent.trim() : "");
  setMenu(false);
  window.scrollTo(0, 0);
  setStickyFooter(name === "overview" || name === "decision");
  if (name === "history") {
    pymoldState.questionsActive = false;
    setQuestionsLayoutMode(false);
    setFeedbackLayoutMode(false);
    setCognitionLayoutMode(false);
    setEvolutionLayoutMode(false);
    if (legacy || pymoldState.failed) {
      showLegacyHistory(id);
      return;
    }
    pymoldState.active = true;
    setHistoryLayoutMode(true);
    const activeRunId = id || pymoldState.instance?.getSelectedRunId() || "";
    replaceLocation(historyUrl(activeRunId, {legacy: false}));
    ensurePymoldHistory(id || "").catch(() => {
      if (current() && pymoldState.active) showLegacyHistory(id);
    });
    return;
  }
  if (name === "questions") {
    pymoldState.active = false;
    pymoldState.instance?.setActive(false);
    setHistoryLayoutMode(false);
    setFeedbackLayoutMode(false);
    setCognitionLayoutMode(false);
    setEvolutionLayoutMode(false);
    replaceLocation("/?view=questions");
    if (legacy || pymoldState.failed) {
      showLegacyQuestions();
      return;
    }
    pymoldState.questionsActive = true;
    setQuestionsLayoutMode(true);
    ensurePymoldQuestions().catch(() => {
      if (current() && pymoldState.questionsActive) showLegacyQuestions();
    });
    return;
  }
  if (name === "feedback") {
    pymoldState.active = false;
    pymoldState.questionsActive = false;
    pymoldState.instance?.setActive(false);
    setHistoryLayoutMode(false);
    setQuestionsLayoutMode(false);
    setCognitionLayoutMode(false);
    setEvolutionLayoutMode(false);
    replaceLocation(id ? "/?view=feedback&id=" + encodeURIComponent(id) : "/?view=feedback");
    if (legacy || pymoldState.failed) {
      showLegacyFeedback(id);
      return;
    }
    pymoldState.feedbackActive = true;
    setFeedbackLayoutMode(true);
    ensurePymoldFeedback(id || "").catch(() => {
      if (current() && pymoldState.feedbackActive) showLegacyFeedback(id);
    });
    return;
  }
  if (name === "cognition") {
    pymoldState.active = false;
    pymoldState.questionsActive = false;
    pymoldState.instance?.setActive(false);
    setHistoryLayoutMode(false);
    setQuestionsLayoutMode(false);
    setFeedbackLayoutMode(false);
    setEvolutionLayoutMode(false);
    replaceLocation(id ? "/?view=cognition&id=" + encodeURIComponent(id) : "/?view=cognition");
    if (legacy || pymoldState.failed) {
      showLegacyCognition();
      return;
    }
    pymoldState.cognitionActive = true;
    setCognitionLayoutMode(true);
    ensurePymoldCognition(id || "").catch(() => {
      if (current() && pymoldState.cognitionActive) showLegacyCognition();
    });
    return;
  }
  if (name === "evolution") {
    pymoldState.active = false;
    pymoldState.questionsActive = false;
    pymoldState.instance?.setActive(false);
    setHistoryLayoutMode(false);
    setQuestionsLayoutMode(false);
    setFeedbackLayoutMode(false);
    setCognitionLayoutMode(false);
    replaceLocation(id ? "/?view=evolution&id=" + encodeURIComponent(id) : "/?view=evolution");
    if (legacy || pymoldState.failed) {
      showLegacyEvolution(id);
      return;
    }
    pymoldState.evolutionActive = true;
    setEvolutionLayoutMode(true);
    ensurePymoldEvolution(id || "").catch(() => {
      if (current() && pymoldState.evolutionActive) showLegacyEvolution(id);
    });
    return;
  }
  if (name === "memory" || name === "knowledge" || name === "evaluation") {
    pymoldState.active = false;
    pymoldState.questionsActive = false;
    pymoldState.instance?.setActive(false);
    setHistoryLayoutMode(false);
    setQuestionsLayoutMode(false);
    setFeedbackLayoutMode(false);
    setCognitionLayoutMode(false);
    setEvolutionLayoutMode(false);
    replaceLocation("/?view=" + encodeURIComponent(name));
    const fallback = name === "memory" ? showLegacyMemory : name === "knowledge" ? showLegacyKnowledge : showLegacyEvaluation;
    const ensure = name === "memory" ? ensurePymoldMemory : name === "knowledge" ? ensurePymoldKnowledge : ensurePymoldEvaluation;
    if (legacy || pymoldState.failed) {
      fallback();
      return;
    }
    pymoldState[name + "Active"] = true;
    setPymoldSimpleLayout(name, true);
    ensure().catch(() => {
      if (current() && pymoldState[name + "Active"]) fallback();
    });
    return;
  }
  pymoldState.active = false;
  pymoldState.questionsActive = false;
  pymoldState.feedbackActive = false;
  pymoldState.cognitionActive = false;
  pymoldState.evolutionActive = false;
  pymoldState.memoryActive = false;
  pymoldState.knowledgeActive = false;
  pymoldState.evaluationActive = false;
  pymoldState.instance?.setActive(false);
  setHistoryLayoutMode(false);
  setQuestionsLayoutMode(false);
  setFeedbackLayoutMode(false);
  setCognitionLayoutMode(false);
  setEvolutionLayoutMode(false);
  clearExtraPymoldLayouts();
  replaceLocation(name === "overview" ? "/" : "/?view=" + encodeURIComponent(name));
  if (loaders[name]) loaders[name]().catch((error) => {
    if (current()) message(byId(errors[name]), error.message, true);
  });
}
byId("history-open-legacy")?.addEventListener("click", () => {
  navigate("history", pymoldState.instance?.getSelectedRunId() || undefined, {legacy: true});
});
for (const name of ["feedback", "cognition", "evolution", "memory", "knowledge", "evaluation"]) {
  byId(`${name}-open-legacy`)?.addEventListener("click", () => {
    navigate(name, undefined, {legacy: true});
  });
  byId(`${name}-open-pymold`)?.addEventListener("click", () => {
    pymoldState.failed = false;
    navigate(name, undefined, {legacy: false});
  });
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
  const button = byId("logout");
  if (button.disabled) return;
  const current = sessionGuard();
  button.disabled = true;
  status("logout-status", "正在退出…");
  try { await api("/auth/logout", {}); resetSession(); }
  catch (error) {
    if (!current()) return;
    status("logout-status", "退出失败。" + error.message, "error");
  } finally { button.disabled = false; }
});
bindForm("login-form", async () => {
  latest("login");
  status("login-status", "正在登录…");
  const challenge = await api("/auth/challenge");
  setCsrf(challenge.csrf_token);
  const token = byId("token").value;
  byId("token").value = "";
  const auth = await api("/auth/login", {token});
  setCsrf(auth.csrf_token); openWorkspace();
}, (error) => { setCsrf(null); byId("token").value = ""; status("login-status", error.message, "error"); });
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
byId("refresh").addEventListener("click", system);
byId("dev-sync-run").addEventListener("click", async () => {
  const button = byId("dev-sync-run");
  if (button.disabled || !window.confirm("这将用生产库数据全量覆盖当前测试数据库及本地认知仓库（不会修改生产），确认继续？")) return;
  const current = sessionGuard();
  button.disabled = true;
  status("dev-sync-status", "正在从生产库同步数据与认知仓库…");
  try {
    const result = await api("/system/dev-sync", {confirmed: true});
    if (!current()) return;
    const version = result.version_number ? ` · 正式版本 v${result.version_number}` : "";
    status("dev-sync-status",
      `同步完成：${result.tables_synced} 张表、${result.rows_synced} 行${version} · ${result.duration_ms} ms。`, "success");
    await refreshHealth();
  } catch (error) {
    if (current()) status("dev-sync-status", error.message, "error");
  } finally {
    if (current()) button.disabled = false;
  }
});
const sessionCheck = latest("login");
api("/auth/session").then((value) => {
  if (!sessionCheck()) return;
  setCsrf(value.csrf_token);
  openWorkspace();
}).catch(() => { if (sessionCheck()) resetSession(); });
