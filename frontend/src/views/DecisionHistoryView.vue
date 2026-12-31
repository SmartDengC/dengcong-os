<script setup>
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import DecisionDetailPane from "@/components/DecisionDetailPane.vue";
import MoldTable from "@/components/MoldTable.vue";
import { getDecisionRunDetail, listDecisionRuns } from "@/utils/api";
import { formatBeijingTime, modeLabel, modeTone, shortId, statusLabel } from "@/utils/format";

const props = defineProps({
  initialRunId: { type: String, default: "" },
  syncUrl: { type: Boolean, default: true },
});

const emit = defineEmits(["select-run"]);

const tableRef = ref(null);
const rawRuns = ref([]);
const listLoading = ref(false);
const listError = ref("");

const pagination = reactive({
  pageNum: 1,
  pageSize: 20,
  nextOffset: null,
});

const filters = reactive({
  keyword: "",
  mode: "",
});

const activeRunId = ref("");
const activeDetail = ref(null);
const detailLoading = ref(false);
const detailError = ref("");

// Cache loaded run summaries (question preview) & session feedback receipts by run_id
const feedbackByRun = reactive({});
const questionPreviewByRun = reactive({});

let listRequestSeq = 0;
let detailRequestSeq = 0;

const columns = [
  { key: "mode", title: "模式", width: 96, tooltip: false },
  { key: "created_at", title: "创建时间", width: 152, tooltip: false },
  { key: "run_id", title: "运行 / 认知版本", minWidth: 214, tooltip: false },
];

const hasActiveFilters = computed(
  () => Boolean(filters.keyword.trim() || filters.mode),
);

const filteredRuns = computed(() => {
  const kw = filters.keyword.trim().toLowerCase();
  const selectedMode = filters.mode;
  return rawRuns.value.filter((run) => {
    if (selectedMode && run.mode !== selectedMode) return false;
    if (!kw) return true;
    const preview = questionPreviewByRun[run.run_id] || "";
    const haystack = [
      run.run_id,
      run.cognition_git_commit,
      run.cognition_hash,
      run.created_at,
      modeLabel(run.mode),
      preview,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(kw);
  });
});

const pageState = computed(() => {
  const offset = (pagination.pageNum - 1) * pagination.pageSize;
  const isLastPage = pagination.nextOffset === null;
  return {
    pageNum: pagination.pageNum,
    pageSize: pagination.pageSize,
    hasPrev: pagination.pageNum > 1,
    hasNext: pagination.nextOffset !== null,
    loadedCount: filteredRuns.value.length,
    totalCount: !hasActiveFilters.value && isLastPage ? offset + rawRuns.value.length : null,
  };
});

const updateUrlRunId = (runId) => {
  if (!props.syncUrl) return;
  try {
    const url = new URL(window.location.href);
    if (runId) {
      url.searchParams.set("run_id", runId);
    } else {
      url.searchParams.delete("run_id");
    }
    window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  } catch {
    // Ignore history API restrictions
  }
};

const selectRowHighlight = (runId) => {
  nextTick(() => {
    const target = filteredRuns.value.find((item) => item.run_id === runId) || null;
    tableRef.value?.setCurrentRow(target);
  });
};

const loadDetail = async (runId) => {
  if (!runId) {
    activeRunId.value = "";
    activeDetail.value = null;
    detailError.value = "";
    emit("select-run", "");
    updateUrlRunId("");
    return;
  }

  const seq = ++detailRequestSeq;
  activeRunId.value = runId;
  activeDetail.value = null;
  detailError.value = "";
  detailLoading.value = true;
  emit("select-run", runId);
  updateUrlRunId(runId);
  selectRowHighlight(runId);

  try {
    const result = await getDecisionRunDetail(runId);
    if (seq !== detailRequestSeq) return;
    activeDetail.value = result;
    if (result?.inputs?.question) {
      questionPreviewByRun[runId] = result.inputs.question;
    }
  } catch (error) {
    if (seq !== detailRequestSeq) return;
    detailError.value = error?.message || "读取运行详情失败。";
  } finally {
    if (seq === detailRequestSeq) {
      detailLoading.value = false;
    }
  }
};

const loadList = async ({ pageNum = pagination.pageNum, preferredRunId = "" } = {}) => {
  const seq = ++listRequestSeq;
  const safePage = Math.max(1, pageNum);
  const offset = (safePage - 1) * pagination.pageSize;

  listLoading.value = true;
  listError.value = "";

  try {
    const result = await listDecisionRuns({
      limit: pagination.pageSize,
      offset,
    });
    if (seq !== listRequestSeq) return;

    const runs = Array.isArray(result?.runs) ? result.runs : [];
    rawRuns.value = runs;
    pagination.pageNum = safePage;
    pagination.nextOffset = result?.next_offset ?? null;

    if (preferredRunId) {
      await loadDetail(preferredRunId);
      return;
    }

    const currentStillVisible =
      activeRunId.value && runs.some((item) => item.run_id === activeRunId.value);
    if (currentStillVisible) {
      selectRowHighlight(activeRunId.value);
    } else if (runs.length > 0) {
      await loadDetail(runs[0].run_id);
    } else {
      await loadDetail("");
    }
  } catch (error) {
    if (seq !== listRequestSeq) return;
    rawRuns.value = [];
    pagination.nextOffset = null;
    listError.value = error?.message || "无法获取决策历史列表。";
  } finally {
    if (seq === listRequestSeq) {
      listLoading.value = false;
    }
  }
};

const handleRowSelect = (row) => {
  if (!row?.run_id) return;
  if (row.run_id === activeRunId.value && activeDetail.value) return;
  loadDetail(row.run_id);
};

const handleCopyRunId = async (row) => {
  if (!row?.run_id) return;
  try {
    await navigator.clipboard.writeText(row.run_id);
    ElMessage.success("已复制运行 ID");
  } catch {
    ElMessage.warning("浏览器未允许写入剪贴板");
  }
};

const handlePagePrev = () => {
  if (pagination.pageNum <= 1) return;
  loadList({ pageNum: pagination.pageNum - 1 });
};

const handlePageNext = () => {
  if (pagination.nextOffset === null) return;
  loadList({ pageNum: pagination.pageNum + 1 });
};

const handlePageSizeChange = (nextSize) => {
  pagination.pageSize = nextSize;
  loadList({ pageNum: 1 });
};

const handleResetFilters = () => {
  filters.keyword = "";
  filters.mode = "";
};

const handleFeedbackSubmitted = ({ runId, feedback }) => {
  if (runId && feedback) {
    feedbackByRun[runId] = feedback;
  }
};

const selectRun = (runId) => {
  if (!runId) {
    if (!activeRunId.value && rawRuns.value.length > 0) {
      loadDetail(rawRuns.value[0].run_id);
    }
    return;
  }
  if (runId === activeRunId.value && activeDetail.value) {
    emit("select-run", runId);
    updateUrlRunId(runId);
    selectRowHighlight(runId);
    return;
  }
  loadDetail(runId);
};

const refresh = () => loadList({ pageNum: pagination.pageNum });

defineExpose({ selectRun, refresh });

onMounted(() => {
  const params = new URLSearchParams(window.location.search);
  const initialRunId = props.initialRunId || params.get("run_id") || "";
  loadList({ pageNum: 1, preferredRunId: initialRunId });
});
</script>

<template>
  <div class="mold-split-page" data-testid="decision-history-page">
    <!-- Left Master Column: Filter + Table + Pinned Bottom Pagination -->
    <div class="mold-split-left">
      <section class="mold-card mold-filter-card">
        <div class="mold-filter-row">
          <el-input
            v-model="filters.keyword"
            placeholder="筛选运行 ID / 认知提交 / 问题关键词"
            clearable
            class="mold-filter-keyword"
            data-testid="filter-keyword"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-select
            v-model="filters.mode"
            placeholder="全部模式"
            clearable
            class="mold-filter-mode"
            data-testid="filter-mode"
          >
            <el-option label="辅助决策" value="assistant" />
            <el-option label="数字分身" value="twin" />
          </el-select>

          <el-button
            v-if="hasActiveFilters"
            size="default"
            @click="handleResetFilters"
          >
            重置
          </el-button>
        </div>
      </section>

      <section class="mold-card mold-table-card">
        <div class="mold-card-toolbar">
          <div class="flex items-center gap-2 flex-wrap">
            <h2 class="mold-card-title">已保存运行</h2>
            <span class="mold-hint-pill mold-tabular">
              {{ filteredRuns.length }} 条可见
            </span>
          </div>

          <div class="flex items-center gap-1.5">
            <el-tooltip content="刷新列表" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="刷新列表"
                :disabled="listLoading"
                data-testid="refresh-list-btn"
                @click="loadList({ pageNum: pagination.pageNum })"
              >
                <el-icon :size="16"><Refresh /></el-icon>
              </button>
            </el-tooltip>
          </div>
        </div>

        <MoldTable
          ref="tableRef"
          :columns="columns"
          :data="filteredRuns"
          row-key="run_id"
          :loading="listLoading"
          :error="listError"
          :page="pageState"
          :action-width="88"
          highlight-current-row
          :empty-text="hasActiveFilters ? '当前筛选条件下没有匹配记录' : '没有已保存的决策。'"
          :empty-subtext="
            hasActiveFilters
              ? '请清空关键词或模式筛选后再查看本页数据。'
              : '在双模式决策中保存运行后，记录会展示在这里。'
          "
          @row-click="handleRowSelect"
          @view="handleRowSelect"
          @copy="handleCopyRunId"
          @page-prev="handlePagePrev"
          @page-next="handlePageNext"
          @page-size-change="handlePageSizeChange"
          @retry="loadList({ pageNum: pagination.pageNum })"
        >
          <template #cell-mode="{ row }">
            <span class="mold-pill" :class="`is-${modeTone(row.mode)}`">
              <span class="mold-pill-dot" />
              {{ modeLabel(row.mode) }}
            </span>
          </template>

          <template #cell-created_at="{ row }">
            <span class="mold-tabular text-12.5px text-[var(--mold-text)]">
              {{ formatBeijingTime(row.created_at) }}
            </span>
          </template>

          <template #cell-run_id="{ row }">
            <div class="dc-run-version-cell">
              <div class="dc-id-pair">
                <span class="dc-sr-only">运行 ID </span>
                <span
                  class="mold-code-cell mold-tabular dc-run-id"
                  :title="`运行 ID：${row.run_id}`"
                >
                  {{ shortId(row.run_id, 12) }}
                </span>
                <span class="dc-id-sep" aria-hidden="true">/</span>
                <span class="dc-sr-only">认知版本 </span>
                <span
                  v-if="row.cognition_git_commit || row.cognition_hash"
                  class="dc-version-id font-mono mold-tabular"
                  :title="`认知版本：${row.cognition_git_commit || row.cognition_hash}`"
                >
                  {{ shortId(row.cognition_git_commit || row.cognition_hash, 12) }}
                </span>
                <span
                  v-else
                  class="dc-version-id dc-version-empty"
                  title="无认知版本"
                >
                  —
                </span>
              </div>
              <span
                v-if="feedbackByRun[row.run_id]"
                class="mold-pill is-warning !py-0 !px-1.5 !text-11px shrink-0"
              >
                <span class="mold-pill-dot" />
                {{ statusLabel(feedbackByRun[row.run_id].status) }}
              </span>
            </div>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Detail Column -->
    <div class="mold-split-right">
      <DecisionDetailPane
        :run-id="activeRunId"
        :detail="activeDetail"
        :loading="detailLoading"
        :error="detailError"
        :submitted-feedback="activeRunId ? feedbackByRun[activeRunId] || null : null"
        @retry="loadDetail(activeRunId)"
        @refresh="loadDetail(activeRunId)"
        @feedback-submitted="handleFeedbackSubmitted"
      />
    </div>
  </div>
</template>

<style scoped>
.mold-split-page {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(430px, 48.5%) minmax(0, 51.5%);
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

.mold-filter-keyword {
  flex: 1;
  min-width: 180px;
}

.mold-filter-mode {
  width: 124px;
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

.dc-run-version-cell {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 6px;
  min-width: 0;
}

.dc-id-pair {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: nowrap;
  white-space: nowrap;
  line-height: 1.4;
}

.dc-run-id {
  padding: 1px 5px;
  flex-shrink: 0;
}

.dc-id-sep {
  color: var(--mold-border-strong);
  font-size: 11.5px;
  user-select: none;
  flex-shrink: 0;
}

.dc-version-id {
  font-size: 11.5px;
  color: var(--mold-text-secondary);
  flex-shrink: 0;
}

.dc-version-empty {
  color: var(--mold-text-muted);
}

.dc-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.mold-card-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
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

@media (max-width: 1080px) {
  .mold-split-page {
    grid-template-columns: 1fr;
    overflow-y: auto;
  }

  .mold-split-left {
    min-height: 440px;
  }

  .mold-split-right {
    min-height: 520px;
  }
}
</style>
