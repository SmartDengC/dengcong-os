<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";
import MoldTable from "@/components/MoldTable.vue";
import MarkdownContent from "@/components/MarkdownContent.vue";
import KnowledgeSourceSettings from "@/components/KnowledgeSourceSettings.vue";
import { searchKnowledge } from "@/utils/api";
import { safeExternalUrl } from "@/utils/format";

const TOP_K_OPTIONS = [3, 5, 8, 10];

const tableRef = ref(null);
const query = ref("");
const topK = ref(5);

const rows = ref([]);
const provider = ref("");
const unavailableSources = ref(0);
const relaxed = ref(false);
const sourceActive = ref(true);
const providerNames = { local: "服务器目录", github: "GitHub", multiple: "多个知识源", supermew: "SuperMew" };
const loading = ref(false);
const error = ref("");
const hasSearched = ref(false);
const selectedChunk = ref(null);

const displayText = computed(
  () => selectedChunk.value?.context_text || selectedChunk.value?.text || "",
);

const displayLineEnd = computed(
  () => selectedChunk.value?.context_line_end || selectedChunk.value?.line_end,
);

const isExpanded = computed(
  () =>
    Boolean(
      selectedChunk.value?.line_end &&
        displayLineEnd.value &&
        displayLineEnd.value > selectedChunk.value.line_end,
    ),
);

const displaySourceUrl = computed(() => {
  const url = selectedChunk.value?.context_source_url || selectedChunk.value?.source_url;
  return url?.startsWith("https://github.com/") ? safeExternalUrl(url) : null;
});

const isMarkdownChunk = computed(() =>
  Boolean(selectedChunk.value && !/\.txt$/i.test(selectedChunk.value.filename || "")),
);

let isActive = true;
let viewRevision = 0;
let controller = null;
let requestSeq = 0;

const columns = [
  { key: "label", title: "来源文档", minWidth: 180, tooltip: false },
  { key: "page_number", title: "位置", width: 90, tooltip: false },
  { key: "score", title: "相关度", width: 80, tooltip: false },
];

const abortPending = () => {
  if (controller) {
    controller.abort();
    controller = null;
  }
  requestSeq++;
};

const highlightRow = (rowKey) => {
  nextTick(() => {
    const target = rows.value.find((item) => item._key === rowKey) || null;
    tableRef.value?.setCurrentRow(target);
  });
};

const formatScore = (score) => {
  if (typeof score !== "number" || Number.isNaN(score)) return "—";
  return score.toFixed(3);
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

const handleSearch = async () => {
  const q = query.value.trim();
  if (!q) return;

  abortPending();
  const nextController = new AbortController();
  controller = nextController;
  const seq = requestSeq;
  const rev = viewRevision;

  loading.value = true;
  error.value = "";
  hasSearched.value = true;

  try {
    const result = await searchKnowledge({
      query: q,
      top_k: topK.value,
      signal: nextController.signal,
    });
    if (
      seq !== requestSeq ||
      rev !== viewRevision ||
      nextController.signal.aborted ||
      !isActive
    ) {
      return;
    }
    provider.value = result?.provider || "";
    relaxed.value = result?.relaxed === true;
    unavailableSources.value = result?.unavailable_sources || 0;
    const items = Array.isArray(result?.matches) ? result.matches : [];
    rows.value = items.map((item, idx) => ({
      ...item,
      _key: `${item.source_id || "src"}-${item.chunk_id || idx}-${idx}`,
      label: item.filename || item.source_id || `片段 ${idx + 1}`,
    }));
    selectedChunk.value = rows.value[0] || null;
    if (selectedChunk.value) {
      highlightRow(selectedChunk.value._key);
    }
  } catch (err) {
    if (err?.name === "AbortError" || seq !== requestSeq || rev !== viewRevision) return;
    rows.value = [];
    selectedChunk.value = null;
    error.value = err?.message || "知识检索失败。";
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      controller = null;
    }
  }
};

const handleClear = () => {
  query.value = "";
  clearResults();
};

const clearResults = () => {
  abortPending();
  rows.value = [];
  provider.value = "";
  unavailableSources.value = 0;
  relaxed.value = false;
  error.value = "";
  loading.value = false;
  hasSearched.value = false;
  selectedChunk.value = null;
};

const handleRowSelect = (row) => {
  if (!row) return;
  selectedChunk.value = row;
  highlightRow(row._key);
};

const setActive = (active) => {
  if (!active) {
    leave();
    return;
  }
  isActive = true;
  sourceActive.value = true;
};

const leave = () => {
  isActive = false;
  sourceActive.value = false;
  viewRevision++;
  abortPending();
  loading.value = false;
};

const reset = () => {
  leave();
  topK.value = 5;
  handleClear();
};

defineExpose({
  setActive,
  leave,
  reset,
});

onBeforeUnmount(() => {
  leave();
});
</script>

<template>
  <div class="mold-split-page" data-testid="knowledge-page">
    <div class="mold-split-left">
      <section class="mold-card mold-filter-card" aria-label="知识库检索条件">
        <form
          class="dc-kn-form"
          data-testid="knowledge-filter-form"
          @submit.prevent="handleSearch"
        >
          <el-input
            v-model="query"
            type="textarea"
            :rows="2"
            placeholder="输入问题或关键词"
            maxlength="2000"
            data-testid="knowledge-query-input"
          />
          <div class="dc-kn-form-bar">
            <KnowledgeSourceSettings :active="sourceActive" @synced="clearResults" />
            <div class="dc-kn-actions">
              <el-select
                v-model="topK"
                size="small"
                class="dc-kn-topk"
                aria-label="返回片段数"
                data-testid="knowledge-topk-select"
              >
                <el-option
                  v-for="k in TOP_K_OPTIONS"
                  :key="k"
                  :label="`Top ${k}`"
                  :value="k"
                />
              </el-select>
              <el-button
                v-if="query || hasSearched"
                size="small"
                :disabled="loading"
                @click="handleClear"
              >
                清空
              </el-button>
              <el-button
                type="primary"
                size="small"
                native-type="submit"
                :loading="loading"
                :disabled="!query.trim() || loading"
                data-testid="knowledge-submit-btn"
              >
                检索
              </el-button>
            </div>
          </div>
        </form>
      </section>

      <section class="mold-card mold-table-card" aria-label="知识检索片段列表">
        <div class="mold-card-toolbar">
          <div class="dc-kn-toolbar-left">
            <h2 class="mold-card-title">检索片段</h2>
            <span v-if="hasSearched" class="mold-hint-pill mold-tabular" data-testid="knowledge-count-badge">
              {{ rows.length }} 条匹配
            </span>
          </div>
          <span v-if="relaxed" class="mold-hint-pill">扩展匹配</span>
          <span v-if="provider" class="mold-pill is-primary">
            <span class="mold-pill-dot" />
            {{ providerNames[provider] || provider }}
          </span>
        </div>

        <p v-if="unavailableSources" role="status">有 {{ unavailableSources }} 个知识源暂不可读，当前展示其余来源。</p>
        <MoldTable
          ref="tableRef"
          :columns="columns"
          :data="rows"
          row-key="_key"
          :loading="loading"
          :error="error"
          error-title="知识检索失败"
          empty-test-id="knowledge-list-empty"
          error-test-id="knowledge-list-error"
          :show-pagination="false"
          :action-width="56"
          highlight-current-row
          :empty-text="hasSearched ? '知识库可用，但没有匹配片段。' : '尚未发起知识库检索。'"
          :empty-subtext="
            hasSearched
              ? '请调整查询语句或增大 Top K 后重试。'
              : '输入问题或关键词后点击「检索」。'
          "
          @row-click="handleRowSelect"
          @retry="handleSearch"
        >
          <template #cell-label="{ row }">
            <div class="dc-kn-row-label" :title="row.label">{{ row.label }}</div>
            <small v-if="provider === 'multiple' && row.source_url?.startsWith('https://github.com/')">
              {{ row.source_url.split("/").slice(3, 5).join("/") }}
            </small>
          </template>

          <template #cell-page_number="{ row }">
            <span class="mold-tabular dc-kn-row-meta">{{ row.line_start ? `第 ${row.line_start} 行` : row.page_number ?? "—" }}</span>
          </template>

          <template #cell-score="{ row }">
            <span class="mold-tabular dc-kn-row-meta">{{ formatScore(row.score) }}</span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看片段" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看片段"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Column: Selected Chunk Detail -->
    <div class="mold-split-right">
      <section class="mold-card dc-kn-detail-card" aria-label="知识片段详情" data-testid="knowledge-detail-pane">
        <div class="dc-kn-detail-head">
          <div class="dc-kn-detail-heading">
            <h2 class="dc-kn-section-title">片段详情</h2>
            <span v-if="selectedChunk && typeof selectedChunk.score === 'number'" class="mold-pill is-success mold-tabular">
              <span class="mold-pill-dot" />
              相关度 {{ formatScore(selectedChunk.score) }}
            </span>
          </div>
          <el-button
            v-if="displayText"
            size="small"
            plain
            @click="copyText(displayText, '片段文本')"
          >
            <el-icon class="mr-1"><DocumentCopy /></el-icon>
            复制片段
          </el-button>
        </div>

        <div class="dc-kn-detail-scroll">
          <div v-if="!selectedChunk" class="dc-kn-empty">
            <el-icon :size="30" class="dc-kn-empty-icon"><Search /></el-icon>
            <div class="dc-kn-empty-title">选择一条检索片段</div>
            <div class="dc-kn-empty-sub">选择左侧的检索结果，查看正文与文档来源。</div>
          </div>

          <div v-else class="dc-kn-content">
            <h3 class="dc-kn-title">{{ selectedChunk.label }}</h3>

            <dl class="dc-kn-meta-list">
              <div v-if="selectedChunk.heading" class="dc-kn-meta-row">
                <dt>章节</dt>
                <dd>{{ selectedChunk.heading }}</dd>
              </div>
              <div v-if="selectedChunk.line_start" class="dc-kn-meta-row">
                <dt>行号</dt>
                <dd class="mold-tabular">
                  <span>{{ selectedChunk.line_start }}–{{ displayLineEnd }}</span>
                  <span v-if="isExpanded" class="mold-hint-pill">
                    {{
                      selectedChunk.line_start === selectedChunk.line_end
                        ? `命中第 ${selectedChunk.line_start} 行`
                        : `命中第 ${selectedChunk.line_start}–${selectedChunk.line_end} 行`
                    }}
                  </span>
                </dd>
              </div>
              <div v-if="displaySourceUrl" class="dc-kn-meta-row">
                <dt>原文</dt>
                <dd><a class="dc-kn-link" :href="displaySourceUrl" target="_blank" rel="noopener noreferrer">在 GitHub 查看</a></dd>
              </div>
              <div class="dc-kn-meta-row">
                <dt>来源 ID</dt>
                <dd>
                  <code class="dc-kn-mono" :title="selectedChunk.source_id">{{ selectedChunk.source_id }}</code>
                  <button
                    type="button"
                    class="mold-action-icon is-edit dc-kn-copy-btn"
                    aria-label="复制来源 ID"
                    @click="copyText(selectedChunk.source_id, '来源 ID')"
                  >
                    <el-icon :size="13"><DocumentCopy /></el-icon>
                  </button>
                </dd>
              </div>
              <div v-if="selectedChunk.chunk_id" class="dc-kn-meta-row">
                <dt>片段 ID</dt>
                <dd>
                  <code class="dc-kn-mono" :title="selectedChunk.chunk_id">{{ selectedChunk.chunk_id }}</code>
                  <button
                    type="button"
                    class="mold-action-icon is-edit dc-kn-copy-btn"
                    aria-label="复制片段 ID"
                    @click="copyText(selectedChunk.chunk_id, '片段 ID')"
                  >
                    <el-icon :size="13"><DocumentCopy /></el-icon>
                  </button>
                </dd>
              </div>
              <div v-if="selectedChunk.document_version_id" class="dc-kn-meta-row">
                <dt>文档版本</dt>
                <dd><code class="dc-kn-mono">{{ selectedChunk.document_version_id }}</code></dd>
              </div>
              <div v-if="selectedChunk.page_number !== null && selectedChunk.page_number !== undefined" class="dc-kn-meta-row">
                <dt>页码</dt>
                <dd class="mold-tabular">{{ selectedChunk.page_number }}</dd>
              </div>
            </dl>

            <section class="dc-kn-body-section">
              <div class="dc-kn-body-head">
                <h4 class="dc-kn-subtitle">片段正文</h4>
                <span class="mold-hint-pill">{{ isMarkdownChunk ? "Markdown" : "纯文本" }}</span>
              </div>
              <div class="dc-kn-body" :class="{ 'is-markdown': isMarkdownChunk }" data-testid="knowledge-chunk-body">
                <MarkdownContent v-if="isMarkdownChunk" :text="displayText" />
                <template v-else>{{ displayText }}</template>
              </div>
            </section>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.mold-split-page {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(470px, 47%) minmax(0, 53%);
  gap: 14px;
  overflow: hidden;
}

.mold-split-left,
.mold-split-right {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.mold-filter-card {
  flex-shrink: 0;
  padding: 12px 14px;
}

.dc-kn-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-kn-form-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.dc-kn-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dc-kn-topk {
  width: 84px;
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

.dc-kn-toolbar-left,
.dc-kn-detail-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mold-card-title,
.dc-kn-section-title {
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

.dc-kn-row-label {
  color: var(--mold-text);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-kn-row-meta {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.dc-kn-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 18px;
}

.dc-kn-detail-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--mold-border);
  flex-wrap: wrap;
}

.dc-kn-detail-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 14px;
  padding-right: 4px;
}

.dc-kn-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 56px 20px;
  color: var(--mold-text-secondary);
}

.dc-kn-empty-icon {
  color: var(--mold-text-muted);
}

.dc-kn-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-kn-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.dc-kn-content {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-kn-title {
  margin: 0;
  font-size: 16.5px;
  font-weight: 650;
  line-height: 1.4;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-kn-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-kn-meta-row {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
  font-size: 12.5px;
}

.dc-kn-meta-row dt {
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-kn-meta-row dd {
  margin: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--mold-text);
}

.dc-kn-mono {
  font-family: var(--mold-font-mono);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-kn-copy-btn {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.dc-kn-body-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--mold-border);
}

.dc-kn-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-kn-link {
  color: var(--mold-primary);
  text-decoration: none;
}

.dc-kn-link:hover {
  color: var(--mold-primary-hover);
  text-decoration: underline;
}

.dc-kn-body-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dc-kn-body {
  padding: 14px 16px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text);
  font-size: 13.5px;
  line-height: 1.72;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.dc-kn-body.is-markdown {
  white-space: normal;
}

@media (max-width: 1080px) {
  .mold-split-page {
    grid-template-columns: 1fr;
    overflow-y: auto;
  }

  .mold-split-left {
    min-height: 380px;
  }

  .mold-split-right {
    min-height: 440px;
  }
}
</style>
