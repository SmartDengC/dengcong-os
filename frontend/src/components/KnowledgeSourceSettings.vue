<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { getKnowledgeSource, removeKnowledgeSource, saveKnowledgeProxy, saveKnowledgeSource, syncKnowledgeSource } from "@/utils/api";
import { formatBeijingTime } from "@/utils/format";

const props = defineProps({ active: Boolean });
const emit = defineEmits(["synced"]);

const MAX_SOURCES = 8;
const emptySource = () => ({ kind: "local", directory: "", url: "", branch: "", subdirectory: "" });

const drawerOpen = ref(false);
const form = ref(emptySource());
const tokenInput = ref("");
const clearToken = ref(false);
const proxyChoice = ref("env");
const proxyUrl = ref("");
const state = ref(null);
const selectedId = ref("");
const busy = ref("");
const error = ref("");
const notice = ref("");
const proxyStatus = ref("");

let request = null;
let timer = null;

const sources = computed(() => state.value?.sources || []);
const selected = computed(() => sources.value.find((source) => source.id === selectedId.value) || null);
const isEditing = computed(() => Boolean(selectedId.value && selected.value));
const canAddMore = computed(() => sources.value.length < MAX_SOURCES);
const syncLabel = computed(() => (form.value.kind === "github" ? "同步最新文档" : "刷新文档"));
const isSyncing = computed(() => busy.value === "sync" || Boolean(state.value?.syncing));
const canSync = computed(
  () => !busy.value && !state.value?.syncing && (form.value.kind !== "github" || Boolean(form.value.url.trim())),
);
const repoChanged = computed(() => {
  if (form.value.kind !== "github" || !selected.value?.config) return false;
  return form.value.url.trim().replace(/\/$/, "") !== (selected.value.config.url || "").replace(/\/$/, "");
});
const showClearToken = computed(
  () => form.value.kind === "github" && selected.value?.github_token?.source === "ui" && !repoChanged.value,
);
const tokenHint = computed(() => {
  if (form.value.kind !== "github") return "";
  const access = selected.value?.github_token;
  if (!isEditing.value || !access || repoChanged.value) {
    return repoChanged.value
      ? "更换仓库地址后，请重新填写该仓库的只读 Token。留空不会沿用上一地址的令牌。"
      : "私有仓库填写只读 Token。公开仓库可以留空。令牌按仓库地址保存，不写入同步状态。";
  }
  if (access.configured) {
    const where = access.source === "ui" ? "界面" : "环境变量";
    const hint = access.hint ? `（${access.hint}）` : "";
    return `读取凭据来自${where}${hint}。留空保持不变，不会回显明文。同一仓库的知识源共用此令牌。`;
  }
  return "尚未配置读取凭据。私有仓库请填写只读 Token，公开仓库可以留空。";
});
const proxySummary = computed(() => {
  const proxy = state.value?.github_proxy;
  if (!proxy) return "正在读取同步代理…";
  if (proxy.error && proxy.choice !== "env") return proxy.error;
  const via = proxy.source === "ui" ? "界面配置" : proxy.source === "env" ? "环境变量" : "默认直连";
  const effect = proxy.effective ? proxy.effective : "直连";
  return proxy.error ? `${proxy.error} 当前生效：${effect}（${via}）。` : `当前生效：${effect}（${via}）。`;
});

const triggerTone = computed(() => {
  if (isSyncing.value) return "is-warning";
  if (!state.value || !sources.value.length) return "is-neutral";
  if (sources.value.some((item) => Boolean(item.error))) return "is-danger";
  if (sources.value.some((item) => !item.active)) return "is-warning";
  return "is-success";
});

const triggerLabel = computed(() => {
  if (!state.value) return "知识源设置";
  if (!sources.value.length) return "配置知识源";
  return `知识源 · ${sources.value.length}`;
});

function sourceLabel(config) {
  if (!config) return "未命名知识源";
  if (config.kind === "local") return config.directory || "服务器知识根目录";
  return config.url.replace(/^https:\/\/github\.com\//, "");
}

function sourceMeta(config) {
  if (!config || config.kind !== "github") return "";
  return [config.branch || "默认分支", config.subdirectory || "仓库根目录"].join(" · ");
}

function sourceTone(source) {
  if (source?.error) return "is-danger";
  if (source?.active) return "is-success";
  return "is-warning";
}

function sourceStatusText(source) {
  if (source?.error) return "同步失败";
  if (source?.active) return `${source.active.documents} 篇文档`;
  return "待同步";
}

function selectSource(id) {
  selectedId.value = id;
  const target = sources.value.find((source) => source.id === id);
  form.value = { ...emptySource(), ...target?.config };
  tokenInput.value = "";
  clearToken.value = false;
  if (!id && sources.value.length) form.value.kind = "github";
  notice.value = "";
  error.value = "";
}

function applyProxy(proxy) {
  proxyChoice.value = proxy?.choice || "env";
  proxyUrl.value = proxy?.choice === "url" ? proxy.url || "" : "";
}

function startAdd() {
  if (!canAddMore.value || busy.value) return;
  selectSource("");
}

function openDrawer() {
  drawerOpen.value = true;
  if (props.active && !request) load(true);
}

function cancel() {
  request?.abort();
  request = null;
  clearTimeout(timer);
  timer = null;
  busy.value = "";
}

function poll() {
  clearTimeout(timer);
  timer = null;
  if (state.value?.syncing && props.active) {
    timer = setTimeout(() => load(false), 1200);
  }
}

async function load(fill = true) {
  if (request) return;
  const controller = new AbortController();
  request = controller;
  if (fill && drawerOpen.value) busy.value = "load";
  try {
    const data = await getKnowledgeSource(controller.signal);
    if (controller.signal.aborted) return;
    state.value = data;
    if (fill) {
      selectSource(selected.value?.id || sources.value[0]?.id || "");
      applyProxy(data.github_proxy);
    }
  } catch (err) {
    if (!controller.signal.aborted && drawerOpen.value) {
      error.value = err?.message || "无法读取知识源设置。";
    }
  } finally {
    if (request === controller) {
      request = null;
      if (busy.value === "load") busy.value = "";
      poll();
    }
  }
}

async function save(sync) {
  if (busy.value || state.value?.syncing) return;
  if (form.value.kind === "github" && !form.value.url.trim()) {
    error.value = "请填写 GitHub 仓库地址。";
    return;
  }
  if (clearToken.value && tokenInput.value.trim()) {
    error.value = "不能同时填写新令牌并清除已保存令牌。";
    return;
  }
  clearTimeout(timer);
  timer = null;
  request?.abort();
  const controller = new AbortController();
  request = controller;
  busy.value = sync ? "sync" : "save";
  error.value = "";
  notice.value = "";
  try {
    const payload =
      form.value.kind === "local"
        ? { kind: "local", directory: form.value.directory.trim() }
        : {
            kind: "github",
            url: form.value.url.trim(),
            branch: form.value.branch.trim(),
            subdirectory: form.value.subdirectory.trim(),
            github_token: tokenInput.value,
            clear_github_token: clearToken.value,
          };
    const saved = await saveKnowledgeSource(selectedId.value, payload, controller.signal);
    if (controller.signal.aborted) return;
    state.value = saved;
    selectSource(saved.saved_source_id);
    if (sync) {
      const synced = await syncKnowledgeSource(selectedId.value, selected.value.config, controller.signal);
      if (controller.signal.aborted) return;
      state.value = synced;
      notice.value = "文档同步完成。";
      emit("synced");
    } else {
      notice.value = "设置已保存，同步成功后启用。";
    }
  } catch (err) {
    if (!controller.signal.aborted) {
      error.value = err?.message || "保存或同步失败。";
      request = null;
      await load(false);
    }
  } finally {
    if (request === controller) {
      request = null;
      busy.value = "";
      poll();
    }
  }
}

async function saveProxy() {
  if (busy.value || state.value?.syncing) return;
  if (proxyChoice.value === "url" && !proxyUrl.value.trim()) {
    proxyStatus.value = "请填写 HTTP(S) 代理地址，或改选直连。";
    return;
  }
  clearTimeout(timer);
  timer = null;
  request?.abort();
  const controller = new AbortController();
  request = controller;
  busy.value = "proxy";
  proxyStatus.value = "";
  try {
    const data = await saveKnowledgeProxy(
      { choice: proxyChoice.value, url: proxyChoice.value === "url" ? proxyUrl.value.trim() : "" },
      controller.signal,
    );
    if (controller.signal.aborted) return;
    state.value = data;
    applyProxy(data.github_proxy);
    proxyStatus.value = data.github_proxy?.error || "同步代理已保存，下次同步时生效。";
  } catch (err) {
    if (!controller.signal.aborted) proxyStatus.value = err?.message || "保存同步代理失败。";
  } finally {
    if (request === controller) {
      request = null;
      busy.value = "";
      poll();
    }
  }
}

async function remove() {
  const id = selectedId.value;
  if (!id || busy.value || state.value?.syncing) return;
  if (!window.confirm("移除此知识源及其本地检索快照？")) return;
  cancel();
  const controller = new AbortController();
  request = controller;
  busy.value = "remove";
  error.value = "";
  notice.value = "";
  try {
    const data = await removeKnowledgeSource(id, controller.signal);
    if (controller.signal.aborted) return;
    state.value = data;
    selectSource(sources.value[0]?.id || "");
    notice.value = "知识源已移除。";
    emit("synced");
  } catch (err) {
    if (!controller.signal.aborted) error.value = err?.message || "移除知识源失败。";
  } finally {
    if (request === controller) {
      request = null;
      busy.value = "";
    }
  }
}

onMounted(() => {
  if (props.active) load(true);
});

watch(
  () => props.active,
  (active) => {
    if (!active) {
      cancel();
      drawerOpen.value = false;
      error.value = "";
      notice.value = "";
    } else {
      load(true);
    }
  },
);

onBeforeUnmount(cancel);
</script>

<template>
  <button
    type="button"
    class="dc-ks-trigger"
    data-testid="knowledge-source-open"
    :aria-expanded="drawerOpen"
    @click="openDrawer"
  >
    <el-icon :size="14" class="dc-ks-trigger-icon"><Setting /></el-icon>
    <span>{{ triggerLabel }}</span>
    <span class="dc-ks-dot" :class="triggerTone" aria-hidden="true" />
  </button>

  <el-drawer
    v-model="drawerOpen"
    title="知识源管理"
    direction="rtl"
    size="min(540px, 94vw)"
    append-to-body
    class="dc-ks-drawer"
    data-testid="knowledge-source-drawer"
  >
    <div class="dc-ks-body">
      <p v-if="state?.credentials_error" class="dc-ks-note is-warn" role="status">{{ state.credentials_error }}</p>
      <!-- Configured Sources List -->
      <section class="dc-ks-section" aria-label="已配置的知识源">
        <div class="dc-ks-section-head">
          <div class="dc-ks-section-title-wrap">
            <h3 class="dc-ks-section-title">已配置的知识源</h3>
            <span class="dc-ks-count mold-tabular">{{ sources.length }} / {{ MAX_SOURCES }}</span>
          </div>
          <el-button
            size="small"
            plain
            :disabled="!canAddMore || Boolean(busy)"
            data-testid="knowledge-source-add"
            @click="startAdd"
          >
            <el-icon class="mr-1"><Plus /></el-icon>
            添加知识源
          </el-button>
        </div>

        <div v-if="!sources.length" class="dc-ks-empty">
          尚未配置知识源，请在下方添加服务器目录或 GitHub 仓库。
        </div>

        <ul v-else class="dc-ks-list" role="listbox" aria-label="知识源列表">
          <li v-for="source in sources" :key="source.id">
            <button
              type="button"
              class="dc-ks-item"
              :class="{ 'is-selected': source.id === selectedId }"
              :disabled="Boolean(busy)"
              :data-testid="`knowledge-source-item-${source.id}`"
              @click="selectSource(source.id)"
            >
              <div class="dc-ks-item-top">
                <span class="dc-ks-kind-pill">
                  {{ source.config.kind === "github" ? "GitHub" : "服务器目录" }}
                </span>
                <span class="dc-ks-status-pill" :class="sourceTone(source)">
                  <span class="dc-ks-status-dot" aria-hidden="true" />
                  {{ sourceStatusText(source) }}
                </span>
              </div>
              <div class="dc-ks-item-title">{{ sourceLabel(source.config) }}</div>
              <div v-if="source.config.kind === 'github'" class="dc-ks-item-sub">
                {{ sourceMeta(source.config) }}
              </div>
              <div v-if="source.active" class="dc-ks-item-meta mold-tabular">
                <span>{{ formatBeijingTime(source.active.synced_at) }}</span>
                <code v-if="source.active.config.kind === 'github'" class="dc-ks-sha">
                  {{ source.active.revision.slice(0, 12) }}
                </code>
              </div>
              <div v-if="source.error" class="dc-ks-item-err">{{ source.error }}</div>
            </button>
          </li>
        </ul>
      </section>

      <!-- Edit / Add Source Form -->
      <section class="dc-ks-section dc-ks-form-section" aria-label="知识源配置表单">
        <div class="dc-ks-section-head">
          <h3 class="dc-ks-section-title">{{ isEditing ? "编辑知识源" : "添加知识源" }}</h3>
          <span v-if="selected?.github_authenticated" class="dc-ks-auth-pill">已配置读取凭据</span>
        </div>

        <form class="dc-ks-form" @submit.prevent="save(false)">
          <div class="dc-ks-field">
            <label class="dc-ks-label">来源类型</label>
            <el-select
              v-model="form.kind"
              class="dc-ks-control"
              :disabled="Boolean(busy)"
              data-testid="knowledge-source-kind"
            >
              <el-option label="服务器目录" value="local" />
              <el-option label="GitHub 仓库" value="github" />
            </el-select>
          </div>

          <template v-if="form.kind === 'local'">
            <div class="dc-ks-field">
              <label class="dc-ks-label">文档目录</label>
              <el-input
                v-model="form.directory"
                :disabled="Boolean(busy)"
                maxlength="1024"
                clearable
                placeholder="留空使用服务器知识根目录"
                data-testid="knowledge-source-directory"
              />
              <p v-if="state && !state.local_available" class="dc-ks-hint">
                部署方需先设置服务器知识根目录（DENGCONG_KNOWLEDGE_LOCAL_ROOT）。
              </p>
            </div>
          </template>

          <template v-else>
            <div class="dc-ks-field">
              <label class="dc-ks-label">仓库地址</label>
              <el-input
                v-model="form.url"
                :disabled="Boolean(busy)"
                maxlength="160"
                clearable
                placeholder="https://github.com/owner/repo"
                data-testid="knowledge-source-url"
              />
            </div>

            <div class="dc-ks-field-row">
              <div class="dc-ks-field">
                <label class="dc-ks-label">分支</label>
                <el-input
                  v-model="form.branch"
                  :disabled="Boolean(busy)"
                  maxlength="250"
                  clearable
                  placeholder="默认分支"
                  data-testid="knowledge-source-branch"
                />
              </div>
              <div class="dc-ks-field">
                <label class="dc-ks-label">文档子目录</label>
                <el-input
                  v-model="form.subdirectory"
                  :disabled="Boolean(busy)"
                  maxlength="500"
                  clearable
                  placeholder="仓库根目录"
                  data-testid="knowledge-source-subdir"
                />
              </div>
            </div>

            <div class="dc-ks-field">
              <label class="dc-ks-label">只读 Token</label>
              <el-input
                v-model="tokenInput"
                type="password"
                show-password
                :disabled="Boolean(busy)"
                maxlength="512"
                autocomplete="new-password"
                placeholder="留空保持已保存的令牌"
                data-testid="knowledge-source-token"
              />
              <p class="dc-ks-note">{{ tokenHint }}</p>
              <el-checkbox
                v-if="showClearToken"
                v-model="clearToken"
                :disabled="Boolean(busy)"
                data-testid="knowledge-source-clear-token"
              >
                清除界面中保存的令牌，改回环境变量
              </el-checkbox>
            </div>
          </template>

          <p v-if="selected?.active" class="dc-ks-active-summary" data-testid="knowledge-source-status">
            当前生效：{{ selected.active.documents }} 篇文档 · {{ formatBeijingTime(selected.active.synced_at) }}
            <template v-if="selected.active.config.kind === 'github'">
              · <code class="dc-ks-sha">{{ selected.active.revision.slice(0, 12) }}</code>
            </template>
          </p>
          <p v-else-if="isEditing" class="dc-ks-active-summary" data-testid="knowledge-source-status">
            此知识源尚未同步，同步成功后可用于检索。
          </p>

          <div
            v-if="busy === 'load' || isSyncing || error || notice || selected?.error"
            class="dc-ks-banner"
            :class="{
              'is-danger': Boolean(error || (!notice && !isSyncing && selected?.error)),
              'is-success': Boolean(notice && !error && !isSyncing),
              'is-info': busy === 'load' || isSyncing,
            }"
            role="status"
          >
            {{
              busy === "load"
                ? "正在读取设置…"
                : isSyncing
                  ? "正在同步文档，完成后自动启用…"
                  : error || notice || selected?.error
            }}
          </div>

          <div class="dc-ks-actions">
            <el-button
              type="primary"
              :loading="isSyncing"
              :disabled="!canSync"
              data-testid="knowledge-source-sync"
              @click="save(true)"
            >
              {{ syncLabel }}
            </el-button>
            <el-button
              native-type="submit"
              :disabled="Boolean(busy) || Boolean(state?.syncing)"
            >
              保存设置
            </el-button>
            <el-button
              v-if="isEditing"
              type="danger"
              plain
              class="dc-ks-remove-btn"
              :disabled="Boolean(busy) || Boolean(state?.syncing)"
              data-testid="knowledge-source-remove"
              @click="remove"
            >
              移除
            </el-button>
          </div>
        </form>
      </section>

      <section class="dc-ks-section dc-ks-proxy" aria-label="GitHub 同步代理">
        <div class="dc-ks-section-head">
          <h3 class="dc-ks-section-title">GitHub 同步代理</h3>
        </div>
        <p class="dc-ks-note">对所有 GitHub 知识源生效。跟随环境变量时使用部署配置；选择直连则不走代理。</p>
        <div class="dc-ks-field">
          <label class="dc-ks-label">代理方式</label>
          <el-select
            v-model="proxyChoice"
            class="dc-ks-control"
            :disabled="Boolean(busy)"
            data-testid="knowledge-proxy-choice"
          >
            <el-option label="跟随环境变量" value="env" />
            <el-option label="直连" value="direct" />
            <el-option label="指定 HTTP(S) 代理" value="url" />
          </el-select>
        </div>
        <div v-if="proxyChoice === 'url'" class="dc-ks-field">
          <label class="dc-ks-label">代理地址</label>
          <el-input
            v-model="proxyUrl"
            :disabled="Boolean(busy)"
            maxlength="300"
            clearable
            placeholder="http://127.0.0.1:7890"
            data-testid="knowledge-proxy-url"
          />
        </div>
        <p class="dc-ks-note" data-testid="knowledge-proxy-summary">{{ proxySummary }}</p>
        <p v-if="proxyStatus" class="dc-ks-note" data-testid="knowledge-proxy-status" role="status">{{ proxyStatus }}</p>
        <div class="dc-ks-actions">
          <el-button
            :loading="busy === 'proxy'"
            :disabled="Boolean(busy) || Boolean(state?.syncing)"
            data-testid="knowledge-proxy-save"
            @click="saveProxy"
          >
            保存代理
          </el-button>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.dc-ks-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 10px;
  border-radius: var(--mold-radius-sm);
  border: 1px solid var(--mold-border);
  background: var(--mold-surface);
  color: var(--mold-text-secondary);
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.dc-ks-trigger:hover {
  background: var(--mold-surface-hover);
  border-color: var(--mold-border-strong);
  color: var(--mold-text);
}

.dc-ks-trigger-icon {
  color: var(--mold-text-muted);
}

.dc-ks-trigger:hover .dc-ks-trigger-icon {
  color: var(--mold-text-secondary);
}

.dc-ks-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--mold-text-muted);
  flex-shrink: 0;
}

.dc-ks-dot.is-success {
  background: var(--mold-success);
}

.dc-ks-dot.is-warning {
  background: var(--mold-warning);
}

.dc-ks-dot.is-danger {
  background: var(--mold-danger);
}

.dc-ks-dot.is-primary {
  background: var(--mold-primary);
}
</style>

<style>
.dc-ks-drawer.el-drawer {
  background: var(--mold-surface);
  color: var(--mold-text);
}

.dc-ks-drawer .el-drawer__header {
  margin-bottom: 0;
  padding: 16px 20px;
  border-bottom: 1px solid var(--mold-border);
  color: var(--mold-text);
}

.dc-ks-drawer .el-drawer__title {
  font-size: 15.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-ks-drawer .el-drawer__body {
  padding: 18px 20px 24px;
  overflow-y: auto;
}

.dc-ks-body {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.dc-ks-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-ks-form-section,
.dc-ks-proxy {
  padding-top: 18px;
  border-top: 1px solid var(--mold-border);
}

.dc-ks-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.dc-ks-section-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dc-ks-section-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-ks-count {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.dc-ks-auth-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  color: var(--mold-success);
  background: var(--mold-success-soft);
}

.dc-ks-empty {
  padding: 18px 14px;
  border: 1px dashed var(--mold-border-strong);
  border-radius: var(--mold-radius-md);
  color: var(--mold-text-secondary);
  font-size: 12.5px;
  text-align: center;
}

.dc-ks-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-ks-item {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 11px 13px;
  border-radius: var(--mold-radius-md);
  border: 1px solid var(--mold-border);
  background: var(--mold-surface-subtle);
  color: var(--mold-text);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.dc-ks-item:hover:not(:disabled) {
  border-color: var(--mold-border-strong);
  background: var(--mold-surface-hover);
}

.dc-ks-item.is-selected {
  border-color: var(--mold-primary);
  background: var(--mold-primary-soft);
}

.dc-ks-item:disabled {
  opacity: 0.7;
  cursor: not-allowed;
}

.dc-ks-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dc-ks-kind-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 4px;
  background: var(--mold-surface);
  border: 1px solid var(--mold-border);
  color: var(--mold-text-secondary);
}

.dc-ks-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--mold-text-secondary);
}

.dc-ks-status-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
}

.dc-ks-status-pill.is-success {
  color: var(--mold-success);
}

.dc-ks-status-pill.is-warning {
  color: var(--mold-warning);
}

.dc-ks-status-pill.is-danger {
  color: var(--mold-danger);
}

.dc-ks-item-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-ks-item-sub {
  font-size: 12px;
  color: var(--mold-text-secondary);
  overflow-wrap: anywhere;
}

.dc-ks-item-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11.5px;
  color: var(--mold-text-muted);
}

.dc-ks-item-err {
  font-size: 12px;
  color: var(--mold-danger);
  overflow-wrap: anywhere;
}

.dc-ks-sha {
  font-family: var(--mold-font-mono);
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--mold-surface);
  border: 1px solid var(--mold-border);
  color: var(--mold-text-secondary);
}

.dc-ks-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.dc-ks-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.dc-ks-field-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.dc-ks-label {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--mold-text-secondary);
}

.dc-ks-control {
  width: 100%;
}

.dc-ks-hint {
  margin: 0;
  font-size: 12px;
  color: var(--mold-warning);
  line-height: 1.5;
}

.dc-ks-note {
  margin: 0;
  font-size: 12px;
  color: var(--mold-text-secondary);
  line-height: 1.5;
}

.dc-ks-note.is-warn {
  color: var(--mold-warning);
}

.dc-ks-field .el-checkbox {
  height: auto;
  margin-top: 2px;
  white-space: normal;
  align-items: flex-start;
}

.dc-ks-active-summary {
  margin: 0;
  font-size: 12px;
  color: var(--mold-text-secondary);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.dc-ks-banner {
  padding: 9px 12px;
  border-radius: var(--mold-radius-sm);
  font-size: 12.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  border: 1px solid var(--mold-border);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
}

.dc-ks-banner.is-info {
  background: var(--mold-primary-soft);
  border-color: var(--mold-primary-border);
  color: var(--mold-primary);
}

.dc-ks-banner.is-success {
  background: var(--mold-success-soft);
  border-color: transparent;
  color: var(--mold-success);
}

.dc-ks-banner.is-danger {
  background: var(--mold-danger-soft);
  border-color: transparent;
  color: var(--mold-danger);
}

.dc-ks-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 4px;
}

.dc-ks-actions .el-button + .el-button {
  margin-left: 0;
}

.dc-ks-drawer .el-button.dc-ks-remove-btn {
  margin-left: auto;
  color: var(--mold-danger);
  background: var(--mold-danger-soft);
  border-color: color-mix(in srgb, var(--mold-danger) 35%, transparent);
}

.dc-ks-drawer .el-button.dc-ks-remove-btn:hover:not(.is-disabled),
.dc-ks-drawer .el-button.dc-ks-remove-btn:focus-visible:not(.is-disabled) {
  color: #ffffff;
  background: var(--mold-danger);
  border-color: var(--mold-danger);
}

.dc-ks-drawer .el-input__wrapper,
.dc-ks-drawer .el-select__wrapper {
  background: var(--mold-surface-subtle);
  box-shadow: 0 0 0 1px var(--mold-border) inset;
}

.dc-ks-drawer .el-input__wrapper.is-focus,
.dc-ks-drawer .el-select__wrapper.is-focused {
  box-shadow: 0 0 0 1px var(--mold-primary) inset;
}

@media (max-width: 520px) {
  .dc-ks-field-row {
    grid-template-columns: 1fr;
  }
}
</style>
