import { createApp, h, ref } from "vue";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import "element-plus/dist/index.css";
import "virtual:uno.css";

import "./styles/tokens.css";
import "./styles/global.css";

import CognitionView from "./views/CognitionView.vue";
import DecisionHistoryView from "./views/DecisionHistoryView.vue";
import EvaluationView from "./views/EvaluationView.vue";
import EvolutionView from "./views/EvolutionView.vue";
import FeedbackView from "./views/FeedbackView.vue";
import KnowledgeView from "./views/KnowledgeView.vue";
import MemoryView from "./views/MemoryView.vue";
import QuestionRecordsView from "./views/QuestionRecordsView.vue";
import { clearAuthState, setCsrfToken, setUnauthorizedHandler } from "./utils/api";

export function mountDecisionHistory(
  container,
  {
    csrfToken = null,
    initialRunId = "",
    syncUrl = false,
    onUnauthorized = null,
    onSelectRun = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);
  const runIdRef = ref(initialRunId || "");
  const syncUrlRef = ref(Boolean(syncUrl));

  const Root = {
    name: "EmbeddedDecisionHistory",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(DecisionHistoryView, {
            ref: viewRef,
            initialRunId: runIdRef.value,
            syncUrl: syncUrlRef.value,
            onSelectRun: (id) => {
              runIdRef.value = id || "";
              if (typeof onSelectRun === "function") {
                onSelectRun(id || "");
              }
            },
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      syncUrlRef.value = Boolean(active);
    },
    selectRun(runId) {
      runIdRef.value = runId || "";
      viewRef.value?.selectRun(runId || "");
    },
    refresh() {
      viewRef.value?.refresh();
    },
    getSelectedRunId() {
      return runIdRef.value;
    },
    reset() {
      clearAuthState();
      runIdRef.value = "";
    },
    unmount() {
      app.unmount();
    },
  };
}

export function mountQuestionRecords(
  container,
  {
    csrfToken = null,
    onUnauthorized = null,
    onCountChange = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedQuestionRecords",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(QuestionRecordsView, {
            ref: viewRef,
            onCountChange: (payload) => {
              if (typeof onCountChange === "function") {
                onCountChange(payload);
              }
            },
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    load() {
      viewRef.value?.load();
    },
    refresh() {
      viewRef.value?.refresh();
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      app.unmount();
    },
  };
}

export function mountFeedback(
  container,
  {
    csrfToken = null,
    initialFeedbackId = "",
    onUnauthorized = null,
    onNavigateHistory = null,
    onNavigateEvolution = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedFeedback",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(FeedbackView, {
            ref: viewRef,
            initialFeedbackId: initialFeedbackId || "",
            onNavigateHistory: (runId) => {
              if (typeof onNavigateHistory === "function") {
                onNavigateHistory(runId);
              }
            },
            onNavigateEvolution: (proposalId) => {
              if (typeof onNavigateEvolution === "function") {
                onNavigateEvolution(proposalId);
              }
            },
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    selectFeedback(id) {
      viewRef.value?.selectFeedback(id || "");
    },
    refresh() {
      return viewRef.value?.refresh();
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}

export function mountCognition(
  container,
  {
    csrfToken = null,
    initialVersionId = "",
    onUnauthorized = null,
    onNavigateEvolution = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedCognition",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(CognitionView, {
            ref: viewRef,
            initialVersionId: initialVersionId || "",
            onNavigateEvolution: (proposalId) => {
              if (typeof onNavigateEvolution === "function") {
                onNavigateEvolution(proposalId);
              }
            },
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    selectVersion(versionId) {
      viewRef.value?.selectVersion(versionId || "");
    },
    refresh() {
      return viewRef.value?.refresh();
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}

export function mountEvolution(
  container,
  {
    csrfToken = null,
    initialProposalId = "",
    onUnauthorized = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedEvolution",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(EvolutionView, {
            ref: viewRef,
            initialProposalId: initialProposalId || "",
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    selectProposal(proposalId) {
      viewRef.value?.selectProposal(proposalId || "");
    },
    openRecovery() {
      return viewRef.value?.openRecovery();
    },
    refresh() {
      return viewRef.value?.refresh();
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}

export function mountMemory(
  container,
  {
    csrfToken = null,
    onUnauthorized = null,
    onNavigateHistory = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedMemory",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(MemoryView, {
            ref: viewRef,
            onNavigateHistory: (runId) => {
              if (typeof onNavigateHistory === "function") {
                onNavigateHistory(runId);
              }
            },
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}

export function mountKnowledge(
  container,
  {
    csrfToken = null,
    onUnauthorized = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedKnowledge",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(KnowledgeView, {
            ref: viewRef,
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}

export function mountEvaluation(
  container,
  {
    csrfToken = null,
    onUnauthorized = null,
  } = {},
) {
  setCsrfToken(csrfToken);
  setUnauthorizedHandler(onUnauthorized);

  const viewRef = ref(null);

  const Root = {
    name: "EmbeddedEvaluation",
    setup() {
      return () =>
        h("div", { class: "pymold-embed-root" }, [
          h(EvaluationView, {
            ref: viewRef,
          }),
        ]);
    },
  };

  const app = createApp(Root);
  app.use(ElementPlus, { locale: zhCn });
  for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
    app.component(key, component);
  }
  app.mount(container);

  return {
    setCsrfToken(token) {
      setCsrfToken(token);
    },
    setActive(active) {
      viewRef.value?.setActive(active);
    },
    refresh() {
      return viewRef.value?.refresh();
    },
    leave() {
      viewRef.value?.leave();
    },
    reset() {
      clearAuthState();
      viewRef.value?.reset();
    },
    unmount() {
      viewRef.value?.leave();
      app.unmount();
    },
  };
}
