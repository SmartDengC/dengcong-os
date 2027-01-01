<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import CognitionDetailPane from "@/components/CognitionDetailPane.vue";
import MoldTable from "@/components/MoldTable.vue";
import {
  getCognitionCurrent,
  getCognitionVersionDetail,
  listCognitionVersions,
  searchCognition,
} from "@/utils/api";
import {
  cognitionOperationLabel,
  cognitionSourceModeLabel,
  formatBeijingTime,
  shortId,
  statusLabel,
  statusTone,
} from "@/utils/format";

const props = defineProps({
  initialVersionId: { type: String, default: "" },
});

const emit = defineEmits(["navigate-evolution"]);

const VERSION_LIMIT_OPTIONS = [10, 20, 50];

const tableRef = ref(null);

// Current official version
const currentData = ref(null);
const currentLoading = ref(false);
const currentError = ref("");

// Version history
const versions = ref([]);
const versionsLimit = ref(20);
const versionsLoading = ref(false);
const versionsError = ref("");

// Right pane state
const activeTab = ref(props.initialVersionId ? "version" : "search");
const activeVersionId = ref("");
const activeVersionDetail = ref(null);
const versionDetailLoading = ref(false);
const versionDetailError = ref("");

// Search cognition state
const searchQuery = ref("");
const searchLimit = ref(5);
const searchLoading = ref(false);
const searchError = ref("");
const searchResult = ref(null);
const hasSearched = ref(false);

let isActive = true;
let viewRevision = 0;

let currentController = null;
let currentSeq = 0;

let versionsController = null;
let versionsSeq = 0;

let detailController = null;
let detailSeq = 0;

let searchController = null;
let searchSeq = 0;

const columns = [
  { key: "version_number", title: "版本", width: 78, tooltip: false },
  { key: "state", title: "状态", width: 100, tooltip: false },
  { key: "operation_type", title: "变更类型", width: 88, tooltip: false },
  { key: "created_at", title: "发布时间", minWidth: 148, tooltip: false },
];

const sourceMode = computed(() => currentData.value?.source_mode || "");
const isLegacy = computed(() => sourceMode.value === "legacy");

const currentVersionLabel = computed(() => {
  if (!currentData.value) return "—";
  if (currentData.value.version_number) return `V${currentData.value.version_number}`;
  return currentData.value.source_mode === "legacy" ? "旧版 Skill" : "—";
});

const currentMetaRows = computed(() => {
  const c = currentData.value;
  if (!c) return [];
  return [
    { key: "version_id", label: "版本 ID", value: c.version_id },
    { key: "git_commit", label: "提交哈希", value: c.git_commit },
    { key: "content_sha256", label: "内容哈希", value: c.content_sha256 },
  ].filter((item) => Boolean(item.value));
});

const abortCurrent = () => {
  if (currentController) {
    currentController.abort();
    currentController = null;
  }
  currentSeq++;
};

const abortVersions = () => {
  if (versionsController) {
    versionsController.abort();
    versionsController = null;
  }
  versionsSeq++;
};

const abortDetail = () => {
  if (detailController) {
    detailController.abort();
    detailController = null;
  }
  detailSeq++;
};

const abortSearch = () => {
  if (searchController) {
    searchController.abort();
    searchController = null;
  }
  searchSeq++;
};

const highlightCurrentRow = (id) => {
  nextTick(() => {
    const target = versions.value.find((item) => item.version_id === id) || null;
    tableRef.value?.setCurrentRow(target);
  });
};

const copyText = async (value, label = "内容") => {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(String(value));
    ElMessage.success(`已复制${label}`);
  } catch {
    ElMessage.warning("当前环境不支持自动复制，请手动选择复制。");
  }
};

const loadVersions = async () => {
  abortVersions();
  const controller = new AbortController();
  versionsController = controller;
  const seq = versionsSeq;
  const rev = viewRevision;

  versionsLoading.value = true;
  versionsError.value = "";

  try {
    const result = await listCognitionVersions({
      limit: versionsLimit.value,
      signal: controller.signal,
    });
    if (
      seq !== versionsSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    versions.value = Array.isArray(result?.versions) ? result.versions : [];
    if (activeVersionId.value) {
      highlightCurrentRow(activeVersionId.value);
    }
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== versionsSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    versions.value = [];
    versionsError.value = error?.message || "无法获取版本历史。";
  } finally {
    if (seq === versionsSeq) {
      versionsLoading.value = false;
      versionsController = null;
    }
  }
};

const loadVersionDetail = async (versionId, { switchTab = true } = {}) => {
  if (!versionId) {
    abortDetail();
    activeVersionId.value = "";
    activeVersionDetail.value = null;
    versionDetailError.value = "";
    versionDetailLoading.value = false;
    return;
  }

  if (switchTab) {
    activeTab.value = "version";
  }

  const switching = activeVersionId.value !== versionId;
  if (switching) {
    activeVersionDetail.value = null;
  }

  abortDetail();
  const controller = new AbortController();
  detailController = controller;
  const seq = detailSeq;
  const rev = viewRevision;

  activeVersionId.value = versionId;
  versionDetailLoading.value = true;
  versionDetailError.value = "";
  highlightCurrentRow(versionId);

  try {
    const result = await getCognitionVersionDetail(versionId, {
      signal: controller.signal,
    });
    if (
      seq !== detailSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    activeVersionDetail.value = result;
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== detailSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    versionDetailError.value = error?.message || "读取版本详情失败。";
  } finally {
    if (seq === detailSeq) {
      versionDetailLoading.value = false;
      detailController = null;
    }
  }
};

const loadCurrentAndVersions = async ({ preferredVersionId = "" } = {}) => {
  abortCurrent();
  abortVersions();

  const controller = new AbortController();
  currentController = controller;
  const seq = currentSeq;
  const rev = viewRevision;

  currentLoading.value = true;
  currentError.value = "";

  try {
    const result = await getCognitionCurrent({ signal: controller.signal });
    if (
      seq !== currentSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    currentData.value = result;

    if (result?.source_mode === "legacy") {
      versions.value = [];
      versionsError.value = "";
      versionsLoading.value = false;
      if (preferredVersionId) {
        activeVersionId.value = "";
        activeVersionDetail.value = null;
      }
      return;
    }

    await loadVersions();
    if (preferredVersionId && isActive && rev === viewRevision) {
      await loadVersionDetail(preferredVersionId, { switchTab: true });
    }
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== currentSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    currentError.value = error?.message || "无法读取当前正式认知版本。";
  } finally {
    if (seq === currentSeq) {
      currentLoading.value = false;
      currentController = null;
    }
  }
};

const handleSearchSubmit = async () => {
  const query = searchQuery.value.trim();
  if (!query) return;

  abortSearch();
  const controller = new AbortController();
  searchController = controller;
  const seq = searchSeq;
  const rev = viewRevision;

  activeTab.value = "search";
  searchLoading.value = true;
  searchError.value = "";
  hasSearched.value = true;

  try {
    const result = await searchCognition({
      query,
      limit: searchLimit.value,
      signal: controller.signal,
    });
    if (
      seq !== searchSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    searchResult.value = result;
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== searchSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    searchResult.value = null;
    searchError.value = error?.message || "检索认知章节失败。";
  } finally {
    if (seq === searchSeq) {
      searchLoading.value = false;
      searchController = null;
    }
  }
};

const handleSearchClear = () => {
  abortSearch();
  searchQuery.value = "";
  searchError.value = "";
  searchResult.value = null;
  searchLoading.value = false;
  hasSearched.value = false;
};

const handleLimitChange = (val) => {
  const parsed = Number(val);
  if (!VERSION_LIMIT_OPTIONS.includes(parsed)) return;
  versionsLimit.value = parsed;
  if (!isLegacy.value) {
    loadVersions();
  }
};

const handleRowSelect = (row) => {
  if (!row?.version_id) return;
  if (row.version_id === activeVersionId.value && activeVersionDetail.value) {
    activeTab.value = "version";
    return;
  }
  loadVersionDetail(row.version_id, { switchTab: true });
};

const selectVersion = (versionId) => {
  isActive = true;
  if (!versionId) return;
  loadVersionDetail(versionId, { switchTab: true });
};

const refresh = () => {
  isActive = true;
  const tasks = [loadCurrentAndVersions()];
  if (activeVersionId.value && !isLegacy.value) {
    tasks.push(loadVersionDetail(activeVersionId.value, { switchTab: false }));
  }
  return Promise.all(tasks);
};

const setActive = (active) => {
  const next = Boolean(active);
  if (!next) {
    leave();
    return;
  }
  isActive = true;
};

const leave = () => {
  isActive = false;
  viewRevision++;
  abortCurrent();
  abortVersions();
  abortDetail();
  abortSearch();
  currentLoading.value = false;
  versionsLoading.value = false;
  versionDetailLoading.value = false;
  searchLoading.value = false;
};

const reset = () => {
  leave();
  currentData.value = null;
  currentError.value = "";
  versions.value = [];
  versionsLimit.value = 20;
  versionsError.value = "";
  activeTab.value = "search";
  activeVersionId.value = "";
  activeVersionDetail.value = null;
  versionDetailError.value = "";
  searchQuery.value = "";
  searchLimit.value = 5;
  searchError.value = "";
  searchResult.value = null;
  hasSearched.value = false;
};

defineExpose({
  selectVersion,
  refresh,
  setActive,
  leave,
  reset,
});

onMounted(() => {
  isActive = true;
  loadCurrentAndVersions({
    preferredVersionId: props.initialVersionId || "",
  });
});

onBeforeUnmount(() => {
  leave();
});
</script>

<template>
  <div class="mold-split-page" data-testid="cognition-page">
    <!-- Left Column: Current Official Version + Version History -->
    <div class="mold-split-left">
      <section class="mold-card dc-cog-current-card" aria-label="当前正式版本" data-testid="cognition-current-card">
        <div class="mold-card-toolbar">
          <div class="dc-cog-toolbar-left">
            <h2 class="mold-card-title">当前正式版本</h2>
            <span
              v-if="currentData"
              class="mold-pill"
              :class="isLegacy ? 'is-neutral' : 'is-primary'"
              data-testid="cognition-source-mode"
            >
              <span class="mold-pill-dot" />
              {{ cognitionSourceModeLabel(currentData.source_mode) }}
            </span>
            <span
              v-if="currentData && typeof currentData.matches_git_commit === 'boolean'"
              class="mold-pill"
              :class="currentData.matches_git_commit ? 'is-success' : 'is-warning'"
            >
              <span class="mold-pill-dot" />
              {{ currentData.matches_git_commit ? "与提交一致" : "未匹配提交" }}
            </span>
          </div>

          <el-tooltip content="刷新当前版本" placement="top" :show-after="300">
            <button
              type="button"
              class="mold-action-icon is-view"
              aria-label="刷新当前版本"
              :disabled="currentLoading || versionsLoading"
              data-testid="cognition-refresh-btn"
              @click="refresh"
            >
              <el-icon :size="16"><Refresh /></el-icon>
            </button>
          </el-tooltip>
        </div>

        <div v-if="currentLoading && !currentData" class="dc-cog-current-loading" role="status">
          <el-skeleton :rows="3" animated />
        </div>

        <div v-else-if="currentError && !currentData" class="dc-cog-current-error" role="alert" data-testid="cognition-current-error">
          <span class="dc-cog-error-text">{{ currentError }}</span>
          <el-button size="small" type="primary" plain @click="loadCurrentAndVersions()">重试</el-button>
        </div>

        <div v-else-if="currentData" class="dc-cog-current-body">
          <div v-if="currentError" class="dc-cog-current-error" role="alert">
            <span class="dc-cog-error-text">{{ currentError }}</span>
            <el-button size="small" type="danger" plain @click="loadCurrentAndVersions()">重试</el-button>
          </div>

          <div class="dc-cog-version-hero">
            <span class="dc-cog-hero-label">生效版本</span>
            <strong class="dc-cog-hero-value mold-tabular" data-testid="cognition-current-version">
              {{ currentVersionLabel }}
            </strong>
          </div>

          <dl class="dc-cog-current-meta">
            <div v-for="item in currentMetaRows" :key="item.key" class="dc-cog-current-row">
              <dt>{{ item.label }}</dt>
              <dd>
                <code class="dc-cog-mono dc-cog-current-val" :title="item.value">{{ shortId(item.value, 16) }}</code>
                <el-tooltip :content="`复制完整${item.label}`" placement="top" :show-after="300">
                  <button
                    type="button"
                    class="mold-action-icon is-edit dc-cog-copy-btn"
                    :aria-label="`复制${item.label}`"
                    @click="copyText(item.value, item.label)"
                  >
                    <el-icon :size="13"><DocumentCopy /></el-icon>
                  </button>
                </el-tooltip>
              </dd>
            </div>
          </dl>
        </div>
      </section>

      <section class="mold-card mold-table-card" aria-label="版本历史" data-testid="cognition-versions-card">
        <div class="mold-card-toolbar">
          <div class="dc-cog-toolbar-left">
            <h2 class="mold-card-title">版本历史</h2>
            <span v-if="!isLegacy" class="mold-hint-pill mold-tabular" data-testid="cognition-versions-count">
              {{ versions.length }} 个版本
            </span>
          </div>

          <div v-if="!isLegacy" class="dc-cog-toolbar-right">
            <el-select
              :model-value="versionsLimit"
              size="small"
              class="dc-cog-limit-select"
              aria-label="显示版本数"
              data-testid="cognition-versions-limit"
              @update:model-value="handleLimitChange"
            >
              <el-option
                v-for="size in VERSION_LIMIT_OPTIONS"
                :key="size"
                :label="`最近 ${size} 条`"
                :value="size"
              />
            </el-select>
          </div>
        </div>

        <div v-if="isLegacy" class="dc-cog-legacy-notice" data-testid="cognition-legacy-notice">
          <el-icon :size="24" class="dc-cog-notice-icon"><InfoFilled /></el-icon>
          <div class="dc-cog-notice-title">当前使用旧版 Skill。</div>
          <div class="dc-cog-notice-sub">受管模式启用后可查版本历史与规则溯源。</div>
        </div>

        <MoldTable
          v-else
          ref="tableRef"
          :columns="columns"
          :data="versions"
          row-key="version_id"
          :loading="versionsLoading"
          :error="versionsError"
          error-title="版本历史加载失败"
          empty-test-id="cognition-versions-empty"
          error-test-id="cognition-versions-error"
          :show-pagination="false"
          :action-width="56"
          highlight-current-row
          empty-text="暂无版本历史记录。"
          empty-subtext="完成初始化或发布正式版本后，历史记录会展示在这里。"
          @row-click="handleRowSelect"
          @retry="loadVersions"
        >
          <template #cell-version_number="{ row }">
            <span class="dc-cog-row-ver mold-tabular" data-testid="cognition-row-version">
              V{{ row.version_number }}
            </span>
          </template>

          <template #cell-state="{ row }">
            <span
              class="mold-pill"
              :class="`is-${statusTone(row.state)}`"
              data-testid="cognition-row-state"
            >
              <span class="mold-pill-dot" />
              {{ statusLabel(row.state) }}
            </span>
          </template>

          <template #cell-operation_type="{ row }">
            <span class="dc-cog-row-op">
              {{ cognitionOperationLabel(row.operation_type) }}
            </span>
          </template>

          <template #cell-created_at="{ row }">
            <span class="mold-tabular dc-cog-row-time">
              {{ formatBeijingTime(row.created_at) }}
            </span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看版本详情" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看版本详情"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Column: Search & Version Detail Tabs -->
    <div class="mold-split-right">
      <CognitionDetailPane
        v-model:active-tab="activeTab"
        v-model:search-query="searchQuery"
        v-model:search-limit="searchLimit"
        :source-mode="sourceMode"
        :version-id="activeVersionId"
        :version-detail="activeVersionDetail"
        :version-loading="versionDetailLoading"
        :version-error="versionDetailError"
        :search-loading="searchLoading"
        :search-error="searchError"
        :search-result="searchResult"
        :has-searched="hasSearched"
        @search-submit="handleSearchSubmit"
        @search-clear="handleSearchClear"
        @retry-version="loadVersionDetail(activeVersionId, { switchTab: true })"
        @navigate-evolution="(proposalId) => emit('navigate-evolution', proposalId)"
      />
    </div>
  </div>
</template>

<style scoped>
.mold-split-page {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(450px, 45%) minmax(0, 55%);
  gap: 14px;
  overflow: hidden;
}

.mold-split-left {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.mold-split-right {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.dc-cog-current-card {
  flex-shrink: 0;
  padding: 14px 16px;
}

.mold-table-card {
  flex: 1;
  min-height: 0;
  padding: 14px 12px 12px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mold-table-card :deep(.mold-table .el-table__cell .cell) {
  padding-left: 8px;
  padding-right: 8px;
}

.mold-card-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.dc-cog-toolbar-left,
.dc-cog-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mold-card-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--mold-text);
}

.mold-hint-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.dc-cog-limit-select {
  width: 108px;
}

.dc-cog-current-loading {
  padding: 6px 0;
}

.dc-cog-current-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid var(--mold-danger);
  border-radius: var(--mold-radius-md);
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
  font-size: 12.5px;
}

.dc-cog-error-text {
  min-width: 0;
  overflow-wrap: anywhere;
}

.dc-cog-current-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-cog-version-hero {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
}

.dc-cog-hero-label {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-cog-hero-value {
  font-size: 19px;
  font-weight: 700;
  color: var(--mold-text);
  letter-spacing: -0.02em;
}

.dc-cog-current-meta {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-cog-current-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.5px;
}

.dc-cog-current-row dt {
  color: var(--mold-text-secondary);
  flex-shrink: 0;
}

.dc-cog-current-row dd {
  margin: 0;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.dc-cog-current-val {
  font-size: 12px;
  color: var(--mold-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-cog-copy-btn {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.dc-cog-mono {
  font-family: var(--mold-font-mono);
}

.dc-cog-legacy-notice {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 6px;
  padding: 36px 20px;
  border: 1px dashed var(--mold-border-strong);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
}

.dc-cog-notice-icon {
  color: var(--mold-text-muted);
}

.dc-cog-notice-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-cog-notice-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 280px;
  line-height: 1.5;
}

.dc-cog-row-ver {
  font-weight: 600;
  color: var(--mold-text);
}

.dc-cog-row-op {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.dc-cog-row-time {
  font-size: 12px;
  color: var(--mold-text-secondary);
}

@media (max-width: 1080px) {
  .mold-split-page {
    grid-template-columns: 1fr;
    overflow-y: auto;
  }

  .mold-split-left {
    min-height: 400px;
  }

  .mold-split-right {
    min-height: 480px;
  }
}
</style>
