<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";
import MoldTable from "@/components/MoldTable.vue";
import { searchMemory } from "@/utils/api";
import {
  MEMORY_KIND_OPTIONS,
  formatBeijingTime,
  memoryKindLabel,
  memoryKindTone,
  statusLabel,
  statusTone,
} from "@/utils/format";

const emit = defineEmits(["navigate-history"]);

const LIMIT_OPTIONS = [5, 10, 20];

const tableRef = ref(null);
const query = ref("");
const kindFilter = ref("");
const limit = ref(10);

const rows = ref([]);
const loading = ref(false);
const error = ref("");
const hasSearched = ref(false);
const selectedRecord = ref(null);

let isActive = true;
let viewRevision = 0;
let controller = null;
let requestSeq = 0;

const columns = [
  { key: "title", title: "标题", minWidth: 180, tooltip: false },
  { key: "kind", title: "类型", width: 92, tooltip: false },
  { key: "occurred_on", title: "发生日期", width: 108, tooltip: false },
];

const hasFilters = computed(() => Boolean(query.value.trim() || kindFilter.value || hasSearched.value));

const abortPending = () => {
  if (controller) {
    controller.abort();
    controller = null;
  }
  requestSeq++;
};

const highlightRow = (id) => {
  nextTick(() => {
    const target = rows.value.find((item) => item.id === id) || null;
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
    const result = await searchMemory({
      query: q,
      kind: kindFilter.value,
      limit: limit.value,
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
    const items = Array.isArray(result?.matches) ? result.matches : [];
    rows.value = items;
    if (selectedRecord.value) {
      const stillPresent = items.find((item) => item.id === selectedRecord.value.id) || null;
      selectedRecord.value = stillPresent || items[0] || null;
    } else {
      selectedRecord.value = items[0] || null;
    }
    if (selectedRecord.value) {
      highlightRow(selectedRecord.value.id);
    }
  } catch (err) {
    if (err?.name === "AbortError" || seq !== requestSeq || rev !== viewRevision) return;
    rows.value = [];
    selectedRecord.value = null;
    error.value = err?.message || "检索长期记忆失败。";
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      controller = null;
    }
  }
};

const handleClear = () => {
  abortPending();
  query.value = "";
  kindFilter.value = "";
  rows.value = [];
  error.value = "";
  loading.value = false;
  hasSearched.value = false;
  selectedRecord.value = null;
};

const handleKindChange = (val) => {
  kindFilter.value = val || "";
  if (query.value.trim() && hasSearched.value) {
    handleSearch();
  }
};

const handleLimitChange = (val) => {
  const parsed = Number(val);
  if (!LIMIT_OPTIONS.includes(parsed)) return;
  limit.value = parsed;
  if (query.value.trim() && hasSearched.value) {
    handleSearch();
  }
};

const handleRowSelect = (row) => {
  if (!row) return;
  selectedRecord.value = row;
  highlightRow(row.id);
};

const setActive = (active) => {
  if (!active) {
    leave();
    return;
  }
  isActive = true;
};

const leave = () => {
  isActive = false;
  viewRevision++;
  abortPending();
  loading.value = false;
};

const reset = () => {
  leave();
  limit.value = 10;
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
  <div class="mold-split-page" data-testid="memory-page">
    <!-- Left Column: Search Form + Memory Results Table -->
    <div class="mold-split-left">
      <section class="mold-card mold-filter-card" aria-label="记忆检索条件">
        <form
          class="mold-filter-row"
          data-testid="memory-filter-form"
          @submit.prevent="handleSearch"
        >
          <el-input
            v-model="query"
            placeholder="搜索历史决策、经历或反馈"
            maxlength="250"
            clearable
            class="dc-mem-query"
            data-testid="memory-query-input"
            @clear="handleClear"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-select
            :model-value="kindFilter"
            placeholder="全部类型"
            clearable
            class="dc-mem-kind"
            aria-label="记录类型"
            data-testid="memory-kind-select"
            @update:model-value="handleKindChange"
          >
            <el-option label="全部" value="" />
            <el-option
              v-for="opt in MEMORY_KIND_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-select
            :model-value="limit"
            class="dc-mem-limit"
            aria-label="返回条数"
            data-testid="memory-limit-select"
            @update:model-value="handleLimitChange"
          >
            <el-option
              v-for="opt in LIMIT_OPTIONS"
              :key="opt"
              :label="`${opt} 条`"
              :value="opt"
            />
          </el-select>

          <el-button
            type="primary"
            native-type="submit"
            :loading="loading"
            :disabled="!query.trim() || loading"
            data-testid="memory-submit-btn"
          >
            查询
          </el-button>

          <el-button
            v-if="hasFilters"
            :disabled="loading"
            @click="handleClear"
          >
            重置
          </el-button>
        </form>
      </section>

      <section class="mold-card mold-table-card" aria-label="记忆检索结果">
        <div class="mold-card-toolbar">
          <div class="dc-mem-toolbar-left">
            <h2 class="mold-card-title">匹配记录</h2>
            <span v-if="hasSearched" class="mold-hint-pill mold-tabular" data-testid="memory-count-badge">
              {{ rows.length }} 条匹配
            </span>
          </div>
        </div>

        <MoldTable
          ref="tableRef"
          :columns="columns"
          :data="rows"
          row-key="id"
          :loading="loading"
          :error="error"
          error-title="记忆检索失败"
          empty-test-id="memory-list-empty"
          error-test-id="memory-list-error"
          :show-pagination="false"
          :action-width="56"
          highlight-current-row
          :empty-text="hasSearched ? '没有匹配的记忆。' : '输入关键词检索长期记忆证据。'"
          :empty-subtext="
            hasSearched
              ? '请尝试更换关键词或记录类型后再查。'
              : '历史决定和未审核反馈均作为证据展示。'
          "
          @row-click="handleRowSelect"
          @retry="handleSearch"
        >
          <template #cell-title="{ row }">
            <div class="dc-mem-row-title" :title="row.title">{{ row.title }}</div>
          </template>

          <template #cell-kind="{ row }">
            <span class="mold-pill" :class="`is-${memoryKindTone(row.kind)}`">
              <span class="mold-pill-dot" />
              {{ memoryKindLabel(row.kind) }}
            </span>
          </template>

          <template #cell-occurred_on="{ row }">
            <span class="mold-tabular dc-mem-row-date">{{ row.occurred_on || "—" }}</span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看正文" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看正文"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Column: Memory Evidence Detail -->
    <div class="mold-split-right">
      <section class="mold-card dc-mem-detail-card" aria-label="记忆证据详情" data-testid="memory-detail-pane">
        <div class="dc-mem-detail-head">
          <div class="dc-mem-detail-heading">
            <h2 class="dc-mem-section-title">记忆证据详情</h2>
            <span
              v-if="selectedRecord"
              class="mold-pill"
              :class="`is-${memoryKindTone(selectedRecord.kind)}`"
            >
              <span class="mold-pill-dot" />
              {{ memoryKindLabel(selectedRecord.kind) }}
            </span>
          </div>
          <span class="mold-hint-pill">仅作为证据展示</span>
        </div>

        <div class="dc-mem-detail-scroll">
          <div v-if="!selectedRecord" class="dc-mem-empty">
            <el-icon :size="30" class="dc-mem-empty-icon"><Collection /></el-icon>
            <div class="dc-mem-empty-title">选择一条记忆记录</div>
            <div class="dc-mem-empty-sub">在左侧检索并点击记录，查看完整正文、来源与时间元数据。</div>
          </div>

          <div v-else class="dc-mem-content">
            <header class="dc-mem-meta-block">
              <h3 class="dc-mem-title">{{ selectedRecord.title }}</h3>
              <div class="dc-mem-badges">
                <span class="mold-pill" :class="`is-${statusTone(selectedRecord.status)}`">
                  <span class="mold-pill-dot" />
                  {{ statusLabel(selectedRecord.status) }}
                </span>
                <span v-if="selectedRecord.source" class="mold-hint-pill">
                  来源：{{ selectedRecord.source }}
                </span>
              </div>
            </header>

            <dl class="dc-mem-meta-list">
              <div class="dc-mem-meta-row">
                <dt>发生日期</dt>
                <dd class="mold-tabular">{{ selectedRecord.occurred_on || "—" }}</dd>
              </div>
              <div v-if="selectedRecord.created_at" class="dc-mem-meta-row">
                <dt>记录时间</dt>
                <dd class="mold-tabular">{{ formatBeijingTime(selectedRecord.created_at) }}</dd>
              </div>
              <div v-if="selectedRecord.id" class="dc-mem-meta-row">
                <dt>记录 ID</dt>
                <dd>
                  <code class="dc-mem-mono">{{ selectedRecord.id }}</code>
                  <button
                    type="button"
                    class="mold-action-icon is-edit dc-mem-copy-btn"
                    aria-label="复制记录 ID"
                    @click="copyText(selectedRecord.id, '记录 ID')"
                  >
                    <el-icon :size="13"><DocumentCopy /></el-icon>
                  </button>
                </dd>
              </div>
            </dl>

            <section class="dc-mem-body-section">
              <div class="dc-mem-body-head">
                <h4 class="dc-mem-subtitle">正文内容</h4>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-mem-copy-btn"
                  aria-label="复制正文"
                  @click="copyText(selectedRecord.body, '正文')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </div>
              <div class="dc-mem-body">{{ selectedRecord.body }}</div>
            </section>

            <section v-if="selectedRecord.details?.run_id" class="dc-mem-sub-section">
              <h4 class="dc-mem-subtitle">关联决策</h4>
              <button
                type="button"
                class="dc-mem-link-row"
                @click="emit('navigate-history', selectedRecord.details.run_id)"
              >
                <span class="dc-mem-link-label">查看关联决策</span>
                <el-icon class="dc-mem-link-arrow"><ArrowRight /></el-icon>
              </button>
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

.mold-filter-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-mem-query {
  flex: 1;
  min-width: 170px;
}

.dc-mem-kind {
  width: 112px;
}

.dc-mem-limit {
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

.dc-mem-toolbar-left,
.dc-mem-detail-heading,
.dc-mem-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mold-card-title,
.dc-mem-section-title {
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

.dc-mem-row-title {
  color: var(--mold-text);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-mem-row-date {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.dc-mem-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 18px;
}

.dc-mem-detail-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--mold-border);
  flex-wrap: wrap;
}

.dc-mem-detail-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 14px;
  padding-right: 4px;
}

.dc-mem-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 56px 20px;
  color: var(--mold-text-secondary);
}

.dc-mem-empty-icon {
  color: var(--mold-text-muted);
}

.dc-mem-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-mem-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 320px;
  line-height: 1.5;
}

.dc-mem-content {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-mem-meta-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-mem-title {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  line-height: 1.4;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-mem-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-mem-meta-row {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
  font-size: 12.5px;
}

.dc-mem-meta-row dt {
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-mem-meta-row dd {
  margin: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--mold-text);
}

.dc-mem-mono {
  font-family: var(--mold-font-mono);
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-mem-copy-btn {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.dc-mem-body-section,
.dc-mem-sub-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--mold-border);
}

.dc-mem-body-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.dc-mem-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-mem-body {
  padding: 12px 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text);
  font-size: 13.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.dc-mem-link-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  color: var(--mold-text);
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
}

.dc-mem-link-row:hover {
  background: var(--mold-surface-hover);
  border-color: var(--mold-primary-border);
}

.dc-mem-link-arrow {
  color: var(--mold-text-muted);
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
