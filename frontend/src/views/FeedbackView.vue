<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import FeedbackDetailPane from "@/components/FeedbackDetailPane.vue";
import MoldTable from "@/components/MoldTable.vue";
import {
  clearIdempotentRequestId,
  getFeedbackDetail,
  getIdempotentRequestId,
  listFeedback,
  startFeedbackAnalysis,
} from "@/utils/api";
import {
  ANALYSIS_STATUS_OPTIONS,
  analysisStatusLabel,
  analysisStatusTone,
} from "@/utils/format";

const props = defineProps({
  initialFeedbackId: { type: String, default: "" },
});

const emit = defineEmits(["select-feedback", "navigate-history", "navigate-evolution"]);

const DETAIL_PAGE_LIMIT = 10;
const POLL_INTERVAL_MS = 1000;
const PAGE_SIZES = [10, 20, 50];

const tableRef = ref(null);
const rows = ref([]);
const listLoading = ref(false);
const listError = ref("");

const draftFilters = reactive({
  q: "",
  status: "",
});

const appliedFilters = reactive({
  q: "",
  status: "",
});

const pagination = reactive({
  offset: 0,
  pageSize: 20,
  nextOffset: null,
});

const activeFeedbackId = ref("");
const activeDetail = ref(null);
const detailLoading = ref(false);
const detailError = ref("");
const detailOffset = ref(0);
const currentAnalysisStatus = ref("unanalysed");

const authorized = ref(false);
const submitting = ref(false);
const analysisStatusText = ref("");
const analysisStatusKind = ref("");

let isActive = true;
let listController = null;
let listRequestSeq = 0;
let detailController = null;
let detailRequestSeq = 0;
let submitController = null;
let pollTimer = null;
let viewRevision = 0;

const columns = [
  { key: "title", title: "标题", minWidth: 180, tooltip: false },
  { key: "analysis_status", title: "分析状态", width: 112, tooltip: false },
  { key: "occurred_on", title: "发生日期", width: 108, tooltip: false },
];

const hasFilters = computed(
  () =>
    Boolean(
      draftFilters.q.trim() ||
        draftFilters.status ||
        appliedFilters.q ||
        appliedFilters.status,
    ),
);

const pageState = computed(() => ({
  pageNum: Math.floor(pagination.offset / pagination.pageSize) + 1,
  pageSize: pagination.pageSize,
  hasPrev: pagination.offset > 0,
  hasNext: pagination.nextOffset !== null,
  loadedCount: rows.value.length,
  totalCount: null,
}));

const stopPolling = () => {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer);
    pollTimer = null;
  }
};

const abortList = () => {
  if (listController) {
    listController.abort();
    listController = null;
  }
  listRequestSeq++;
};

const abortDetail = () => {
  stopPolling();
  if (detailController) {
    detailController.abort();
    detailController = null;
  }
  detailRequestSeq++;
};

const abortSubmit = () => {
  if (submitController) {
    submitController.abort();
    submitController = null;
  }
};

const highlightCurrentRow = (id) => {
  nextTick(() => {
    const target = rows.value.find((item) => item.id === id) || null;
    tableRef.value?.setCurrentRow(target);
  });
};

const syncRowStatus = (id, status) => {
  if (!id || !status) return;
  const target = rows.value.find((item) => item.id === id);
  if (target && target.analysis_status !== status) {
    target.analysis_status = status;
  }
};

const loadDetail = async (id, { offset = 0, previousStatus = "unanalysed", isPoll = false } = {}) => {
  stopPolling();
  if (!id) {
    abortDetail();
    activeFeedbackId.value = "";
    activeDetail.value = null;
    detailError.value = "";
    detailOffset.value = 0;
    currentAnalysisStatus.value = "unanalysed";
    detailLoading.value = false;
    emit("select-feedback", "");
    return;
  }

  const switchingFeedback = activeFeedbackId.value !== id;
  if (switchingFeedback) {
    abortSubmit();
    submitting.value = false;
    authorized.value = false;
    analysisStatusText.value = "";
    analysisStatusKind.value = "";
    activeDetail.value = null;
    currentAnalysisStatus.value = "unanalysed";
  }

  abortDetail();
  const controller = new AbortController();
  detailController = controller;
  const seq = detailRequestSeq;
  const rev = viewRevision;

  activeFeedbackId.value = id;
  detailOffset.value = offset;
  detailError.value = "";
  if (!isPoll) {
    detailLoading.value = true;
  }
  if (switchingFeedback) {
    emit("select-feedback", id);
  }
  highlightCurrentRow(id);

  try {
    const result = await getFeedbackDetail(id, {
      limit: DETAIL_PAGE_LIMIT,
      offset,
      signal: controller.signal,
    });
    if (
      seq !== detailRequestSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }

    const latest = Array.isArray(result?.attempts) ? result.attempts[0] : null;
    const resolvedStatus =
      offset === 0 ? latest?.status || "unanalysed" : previousStatus;

    activeDetail.value = result;
    currentAnalysisStatus.value = resolvedStatus;
    if (offset === 0) {
      syncRowStatus(id, resolvedStatus);
    }

    const isAttemptActive =
      offset === 0 && Boolean(latest && ["queued", "running"].includes(latest.status));
    if (isAttemptActive) {
      analysisStatusText.value = analysisStatusLabel(latest.status);
      analysisStatusKind.value = "info";
      pollTimer = window.setTimeout(() => {
        if (
          isActive &&
          rev === viewRevision &&
          seq === detailRequestSeq &&
          activeFeedbackId.value === id &&
          detailOffset.value === 0
        ) {
          loadDetail(id, { offset: 0, previousStatus: resolvedStatus, isPoll: true });
        }
      }, POLL_INTERVAL_MS);
    } else if (offset === 0 && analysisStatusKind.value === "info") {
      analysisStatusText.value = "";
      analysisStatusKind.value = "";
    }
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== detailRequestSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    detailError.value = error?.message || "读取反馈详情失败。";
  } finally {
    if (seq === detailRequestSeq) {
      detailLoading.value = false;
      detailController = null;
    }
  }
};

const loadList = async ({ offset = pagination.offset, preferredFeedbackId = "" } = {}) => {
  abortList();
  const controller = new AbortController();
  listController = controller;
  const seq = listRequestSeq;
  const rev = viewRevision;
  const safeOffset = Math.max(0, offset);

  listLoading.value = true;
  listError.value = "";

  try {
    const result = await listFeedback({
      q: appliedFilters.q,
      status: appliedFilters.status,
      limit: pagination.pageSize,
      offset: safeOffset,
      signal: controller.signal,
    });
    if (
      seq !== listRequestSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }

    const items = Array.isArray(result?.feedback) ? result.feedback : [];
    rows.value = items;
    pagination.offset = safeOffset;
    pagination.nextOffset =
      result?.next_offset === null || result?.next_offset === undefined
        ? null
        : result.next_offset;

    if (preferredFeedbackId) {
      await loadDetail(preferredFeedbackId, { offset: 0 });
      return;
    }

    if (activeFeedbackId.value) {
      highlightCurrentRow(activeFeedbackId.value);
    }
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== listRequestSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    rows.value = [];
    pagination.nextOffset = null;
    listError.value = error?.message || "无法获取反馈列表。";
  } finally {
    if (seq === listRequestSeq) {
      listLoading.value = false;
      listController = null;
    }
  }
};

const handleSearchSubmit = () => {
  appliedFilters.q = draftFilters.q.trim();
  appliedFilters.status = draftFilters.status;
  loadList({ offset: 0 });
};

const handleKeywordClear = () => {
  draftFilters.q = "";
  appliedFilters.q = "";
  loadList({ offset: 0 });
};

const handleStatusChange = (val) => {
  draftFilters.status = val || "";
  appliedFilters.q = draftFilters.q.trim();
  appliedFilters.status = draftFilters.status;
  loadList({ offset: 0 });
};

const handleResetFilters = () => {
  draftFilters.q = "";
  draftFilters.status = "";
  appliedFilters.q = "";
  appliedFilters.status = "";
  loadList({ offset: 0 });
};

const handlePagePrev = () => {
  if (pagination.offset <= 0) return;
  loadList({ offset: Math.max(0, pagination.offset - pagination.pageSize) });
};

const handlePageNext = () => {
  if (pagination.nextOffset === null) return;
  loadList({ offset: pagination.nextOffset });
};

const handlePageSizeChange = (nextSize) => {
  const parsed = Number(nextSize);
  if (!PAGE_SIZES.includes(parsed)) return;
  pagination.pageSize = parsed;
  loadList({ offset: 0 });
};

const handleRowSelect = (row) => {
  if (!row?.id) return;
  if (row.id === activeFeedbackId.value && detailOffset.value === 0 && activeDetail.value) {
    return;
  }
  loadDetail(row.id, { offset: 0 });
};

const handleAttemptsPrev = () => {
  if (!activeFeedbackId.value || detailOffset.value <= 0) return;
  const nextOffset = Math.max(0, detailOffset.value - DETAIL_PAGE_LIMIT);
  loadDetail(activeFeedbackId.value, {
    offset: nextOffset,
    previousStatus: currentAnalysisStatus.value,
  });
};

const handleAttemptsNext = () => {
  const nextOffset = activeDetail.value?.next_offset;
  if (!activeFeedbackId.value || nextOffset === null || nextOffset === undefined) return;
  loadDetail(activeFeedbackId.value, {
    offset: nextOffset,
    previousStatus: currentAnalysisStatus.value,
  });
};

const handleSubmitAnalysis = async ({ reanalyze }) => {
  const id = activeFeedbackId.value;
  if (!id || !authorized.value || submitting.value || !isActive) return;

  const basePayload = {
    feedback: id,
    authorize_model: true,
    reanalyze: Boolean(reanalyze),
  };
  const requestId = getIdempotentRequestId("feedback-analysis", basePayload);

  abortSubmit();
  const controller = new AbortController();
  submitController = controller;
  const rev = viewRevision;

  submitting.value = true;
  analysisStatusText.value = "正在提交分析请求…";
  analysisStatusKind.value = "info";

  try {
    await startFeedbackAnalysis(
      id,
      {
        request_id: requestId,
        authorize_model: true,
        reanalyze: Boolean(reanalyze),
      },
      { signal: controller.signal },
    );
    if (
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive ||
      activeFeedbackId.value !== id
    ) {
      return;
    }
    clearIdempotentRequestId("feedback-analysis");
    authorized.value = false;
    await loadDetail(id, { offset: 0 });
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      rev !== viewRevision ||
      activeFeedbackId.value !== id
    ) {
      return;
    }
    // Keep idempotent request_id intact so identical retry reuses the same UUID.
    analysisStatusText.value = error?.message || "发起分析失败。";
    analysisStatusKind.value = "error";
  } finally {
    if (submitController === controller) {
      submitController = null;
    }
    if (rev === viewRevision) {
      submitting.value = false;
    }
  }
};

const selectFeedback = (id) => {
  isActive = true;
  if (!id) {
    if (activeFeedbackId.value) {
      loadDetail(activeFeedbackId.value, {
        offset: detailOffset.value,
        previousStatus: currentAnalysisStatus.value,
      });
    }
    return;
  }
  loadDetail(id, { offset: 0 });
};

const refresh = () => {
  isActive = true;
  const listPromise = loadList({ offset: pagination.offset });
  if (activeFeedbackId.value) {
    return Promise.all([
      listPromise,
      loadDetail(activeFeedbackId.value, {
        offset: detailOffset.value,
        previousStatus: currentAnalysisStatus.value,
      }),
    ]);
  }
  return listPromise;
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
  stopPolling();
  abortDetail();
  abortList();
  abortSubmit();
  listLoading.value = false;
  detailLoading.value = false;
  submitting.value = false;
  authorized.value = false;
  analysisStatusText.value = "";
  analysisStatusKind.value = "";
};

const reset = () => {
  leave();
  draftFilters.q = "";
  draftFilters.status = "";
  appliedFilters.q = "";
  appliedFilters.status = "";
  pagination.offset = 0;
  pagination.pageSize = 20;
  pagination.nextOffset = null;
  rows.value = [];
  listError.value = "";
  activeFeedbackId.value = "";
  activeDetail.value = null;
  detailError.value = "";
  detailOffset.value = 0;
  currentAnalysisStatus.value = "unanalysed";
};

defineExpose({
  selectFeedback,
  refresh,
  setActive,
  leave,
  reset,
});

onMounted(() => {
  isActive = true;
  loadList({
    offset: 0,
    preferredFeedbackId: props.initialFeedbackId || "",
  });
});

onBeforeUnmount(() => {
  leave();
});
</script>

<template>
  <div class="mold-split-page" data-testid="feedback-page">
    <!-- Left Master Column: Filter + Table + Offset Pagination -->
    <div class="mold-split-left">
      <section class="mold-card mold-filter-card" aria-label="反馈筛选">
        <form
          class="mold-filter-row"
          data-testid="feedback-filter-form"
          @submit.prevent="handleSearchSubmit"
        >
          <el-input
            v-model="draftFilters.q"
            placeholder="搜索反馈标题或正文"
            maxlength="250"
            clearable
            class="mold-filter-keyword"
            data-testid="feedback-filter-keyword"
            @clear="handleKeywordClear"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-select
            :model-value="draftFilters.status"
            placeholder="全部状态"
            clearable
            class="mold-filter-status"
            aria-label="分析状态筛选"
            data-testid="feedback-filter-status"
            @update:model-value="handleStatusChange"
          >
            <el-option label="全部" value="" />
            <el-option
              v-for="opt in ANALYSIS_STATUS_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-button
            type="primary"
            native-type="submit"
            :disabled="listLoading"
            data-testid="feedback-filter-submit"
          >
            搜索
          </el-button>

          <el-button
            v-if="hasFilters"
            :disabled="listLoading"
            data-testid="feedback-filter-reset"
            @click="handleResetFilters"
          >
            重置
          </el-button>
        </form>
      </section>

      <section class="mold-card mold-table-card" aria-label="反馈列表">
        <div class="mold-card-toolbar">
          <div class="dc-fb-toolbar-left">
            <h2 class="mold-card-title">反馈列表</h2>
            <span class="mold-hint-pill mold-tabular" data-testid="feedback-count-badge">
              {{ rows.length }} 条可见
            </span>
          </div>

          <el-tooltip content="刷新列表" placement="top" :show-after="300">
            <button
              type="button"
              class="mold-action-icon is-view"
              aria-label="刷新列表"
              :disabled="listLoading"
              data-testid="feedback-refresh-btn"
              @click="refresh"
            >
              <el-icon :size="16"><Refresh /></el-icon>
            </button>
          </el-tooltip>
        </div>

        <MoldTable
          ref="tableRef"
          :columns="columns"
          :data="rows"
          row-key="id"
          :loading="listLoading"
          :error="listError"
          error-title="反馈列表加载失败"
          empty-test-id="feedback-list-empty"
          error-test-id="feedback-list-error"
          pagination-test-id="feedback-pagination"
          :page="pageState"
          :page-sizes="PAGE_SIZES"
          :action-width="56"
          highlight-current-row
          :empty-text="hasFilters ? '没有匹配的反馈记录。' : '暂无反馈记录。'"
          :empty-subtext="
            hasFilters
              ? '请调整关键词或分析状态后再试。'
              : '在决策历史或双模式决策中提交反馈后，记录会展示在这里。'
          "
          @row-click="handleRowSelect"
          @page-prev="handlePagePrev"
          @page-next="handlePageNext"
          @page-size-change="handlePageSizeChange"
          @retry="loadList({ offset: pagination.offset })"
        >
          <template #cell-title="{ row }">
            <div class="dc-fb-row-title" :title="row.title" data-testid="feedback-row-title">
              {{ row.title }}
            </div>
          </template>

          <template #cell-analysis_status="{ row }">
            <span
              class="mold-pill"
              :class="`is-${analysisStatusTone(row.analysis_status)}`"
              data-testid="feedback-row-status"
            >
              <span class="mold-pill-dot" />
              {{ analysisStatusLabel(row.analysis_status) }}
            </span>
          </template>

          <template #cell-occurred_on="{ row }">
            <span class="mold-tabular dc-fb-row-date">
              {{ row.occurred_on || "—" }}
            </span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看详情" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看详情"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Detail Column -->
    <div class="mold-split-right">
      <FeedbackDetailPane
        :feedback-id="activeFeedbackId"
        :detail="activeDetail"
        :loading="detailLoading"
        :error="detailError"
        :offset="detailOffset"
        :analysis-status="currentAnalysisStatus"
        v-model:authorized="authorized"
        :submitting="submitting"
        :analysis-status-text="analysisStatusText"
        :analysis-status-kind="analysisStatusKind"
        @retry="
          loadDetail(activeFeedbackId, {
            offset: detailOffset,
            previousStatus: currentAnalysisStatus,
          })
        "
        @navigate-history="(runId) => emit('navigate-history', runId)"
        @navigate-evolution="(proposalId) => emit('navigate-evolution', proposalId)"
        @attempts-prev="handleAttemptsPrev"
        @attempts-next="handleAttemptsNext"
        @submit-analysis="handleSubmitAnalysis"
      />
    </div>
  </div>
</template>

<style scoped>
.mold-split-page {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(480px, 47%) minmax(0, 53%);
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
  min-width: 170px;
}

.mold-filter-status {
  width: 132px;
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

.dc-fb-toolbar-left {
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

.dc-fb-row-title {
  color: var(--mold-text);
  font-weight: 500;
  line-height: 1.45;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-fb-row-date {
  font-size: 12.5px;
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
