import { createApp, h, ref } from "vue";
import ElementPlus from "element-plus";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import * as ElementPlusIconsVue from "@element-plus/icons-vue";
import "element-plus/dist/index.css";
import "virtual:uno.css";

import "./styles/tokens.css";
import "./styles/global.css";

import DecisionHistoryView from "./views/DecisionHistoryView.vue";
import FeedbackView from "./views/FeedbackView.vue";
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
