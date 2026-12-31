<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import MoldTable from "@/components/MoldTable.vue";
import { deleteQuestion, editQuestion, listQuestions } from "@/utils/api";
import { formatBeijingTime } from "@/utils/format";

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const PAGE_SIZES = [10, 20, 50, 100];

const emit = defineEmits(["count-change"]);

const tableRef = ref(null);
const viewRoot = ref(null);
const isCompact = ref(false);

const rows = ref([]);
const loading = ref(false);
const saving = ref(false);
const listError = ref("");
const notice = ref(null); // { text: string, tone: "success" | "danger" }

const draftFilters = reactive({
  keyword: "",
  date: "",
});

const appliedFilters = reactive({
  keyword: "",
  date: "",
});

const pagination = reactive({
  pageNum: 1,
  pageSize: 20,
  nextOffset: null,
  total: null, // integer when backend returns `total`, null otherwise
});

const detailDialog = reactive({
  visible: false,
  row: null,
});

const editDialog = reactive({
  visible: false,
  row: null,
  text: "",
  error: "",
});

const editInputRef = ref(null);

let activeController = null;
let requestSeq = 0;
let viewRevision = 0;
let resizeObserver = null;

const busy = computed(() => loading.value || saving.value);

const hasDraftFilters = computed(
  () => Boolean(draftFilters.keyword.trim() || draftFilters.date),
);

const hasAppliedFilters = computed(
  () => Boolean(appliedFilters.keyword || appliedFilters.date),
);

const columns = computed(() => [
  {
    key: "created_at",
    title: isCompact.value ? "提问时间" : "提问时间（北京时间）",
    width: isCompact.value ? 98 : 182,
    tooltip: false,
  },
  {
    key: "question",
    title: "问题",
    minWidth: isCompact.value ? 120 : 280,
    tooltip: false,
  },
]);

const pageState = computed(() => ({
  pageNum: pagination.pageNum,
  pageSize: pagination.pageSize,
  hasPrev: pagination.pageNum > 1,
  hasNext: pagination.nextOffset !== null,
  loadedCount: rows.value.length,
  totalCount: pagination.total,
}));

const totalPages = computed(() => {
  if (pagination.total === null) return null;
  return Math.max(1, Math.ceil(pagination.total / pagination.pageSize));
});

const pagerTotal = computed(() => {
  if (pagination.total === null) return 0;
  return Math.max(1, pagination.total);
});

const isEmptyPagination = computed(() => pagination.total === 0);

const sanitizeDate = (value) => {
  if (!value || typeof value !== "string") return "";
  const trimmed = value.trim();
  return DATE_RE.test(trimmed) ? trimmed : "";
};

const clearNotice = () => {
  notice.value = null;
};

const showNotice = (text, tone = "success") => {
  notice.value = { text, tone };
  if (tone === "success") {
    ElMessage.success(text);
  } else {
    ElMessage.error(text);
  }
};

const abortActive = () => {
  if (activeController) {
    activeController.abort();
    activeController = null;
  }
};

const load = async ({ pageNum = pagination.pageNum, keepNotice = false } = {}) => {
  abortActive();
  const controller = new AbortController();
  activeController = controller;
  const seq = ++requestSeq;
  const safePage = Math.max(1, pageNum);
  const offset = (safePage - 1) * pagination.pageSize;

  if (!keepNotice) clearNotice();
  loading.value = true;
  listError.value = "";

  try {
    const result = await listQuestions({
      q: appliedFilters.keyword,
      date: appliedFilters.date,
      limit: pagination.pageSize,
      offset,
      signal: controller.signal,
    });
    if (seq !== requestSeq || controller.signal.aborted) return;

    const list = Array.isArray(result?.questions) ? result.questions : [];
    const total =
      typeof result?.total === "number" && Number.isFinite(result.total)
        ? Math.max(0, Math.floor(result.total))
        : null;

    if (offset > 0 && list.length === 0) {
      const targetPage =
        total !== null
          ? Math.max(1, Math.ceil(total / pagination.pageSize))
          : Math.max(1, safePage - 1);
      if (targetPage !== safePage) {
        return load({ pageNum: targetPage, keepNotice });
      }
    }

    rows.value = list;
    pagination.pageNum = safePage;
    pagination.nextOffset =
      result?.next_offset === null || result?.next_offset === undefined
        ? null
        : result.next_offset;
    pagination.total = total;
    emit("count-change", { loaded: list.length, total });
  } catch (error) {
    if (error?.name === "AbortError" || seq !== requestSeq) return;
    rows.value = [];
    pagination.nextOffset = null;
    listError.value = error?.message || "读取提问记录失败。";
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      activeController = null;
    }
  }
};

const applySearchAndLoad = () => {
  appliedFilters.keyword = draftFilters.keyword.trim();
  appliedFilters.date = sanitizeDate(draftFilters.date);
  draftFilters.date = appliedFilters.date;
  load({ pageNum: 1 });
};

const handleSearchSubmit = () => {
  applySearchAndLoad();
};

const handleDateChange = (value) => {
  draftFilters.date = sanitizeDate(value);
  applySearchAndLoad();
};

const handleKeywordClear = () => {
  draftFilters.keyword = "";
  applySearchAndLoad();
};

const handleClearAll = () => {
  draftFilters.keyword = "";
  draftFilters.date = "";
  applySearchAndLoad();
};

const handlePageChange = (nextPage) => {
  const safePage = Math.max(1, Number(nextPage) || 1);
  if (safePage === pagination.pageNum && !listError.value) return;
  load({ pageNum: safePage });
};

const handlePagePrev = () => {
  if (pagination.pageNum <= 1) return;
  load({ pageNum: pagination.pageNum - 1 });
};

const handlePageNext = () => {
  if (pagination.nextOffset === null) return;
  load({ pageNum: pagination.pageNum + 1 });
};

const handlePageSizeChange = (nextSize) => {
  const parsed = Number(nextSize);
  if (!PAGE_SIZES.includes(parsed)) return;
  pagination.pageSize = parsed;
  load({ pageNum: 1 });
};

const openDetail = (row) => {
  if (!row) return;
  detailDialog.row = row;
  detailDialog.visible = true;
};

const openEdit = (row) => {
  if (!row || saving.value) return;
  detailDialog.visible = false;
  editDialog.row = row;
  editDialog.text = row.question || "";
  editDialog.error = "";
  editDialog.visible = true;
  clearNotice();
  nextTick(() => {
    editInputRef.value?.focus?.();
  });
};

const closeEdit = () => {
  if (saving.value) return;
  editDialog.visible = false;
  editDialog.row = null;
  editDialog.text = "";
  editDialog.error = "";
};

const handleCopy = async (row) => {
  if (!row) return;
  const rev = viewRevision;
  try {
    await navigator.clipboard.writeText(row.question || "");
    if (rev === viewRevision) showNotice("已复制问题。", "success");
  } catch {
    if (rev === viewRevision) {
      showNotice("无法访问剪贴板，请打开详情后手动复制。", "danger");
    }
  }
};

const handleSaveEdit = async () => {
  if (!editDialog.row || saving.value) return;
  const trimmed = editDialog.text.trim();
  if (!trimmed) {
    editDialog.error = "请输入问题正文。";
    editInputRef.value?.focus?.();
    return;
  }

  const rev = viewRevision;
  const targetId = editDialog.row.id;
  saving.value = true;
  editDialog.error = "";
  clearNotice();

  try {
    await editQuestion(targetId, trimmed);
    if (rev !== viewRevision) return;
    editDialog.visible = false;
    editDialog.row = null;
    editDialog.text = "";
    showNotice("提问记录已更新。", "success");
    await load({ pageNum: pagination.pageNum, keepNotice: true });
  } catch (error) {
    if (rev !== viewRevision) return;
    editDialog.error = error?.message || "更新提问记录失败。";
  } finally {
    if (rev === viewRevision) saving.value = false;
  }
};

const handleDelete = async (row) => {
  if (!row || busy.value) return;
  try {
    await ElMessageBox.confirm("删除这条提问记录？", "确认删除", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      type: "warning",
      confirmButtonClass: "el-button--danger",
    });
  } catch {
    return;
  }

  const rev = viewRevision;
  saving.value = true;
  clearNotice();

  try {
    await deleteQuestion(row.id);
    if (rev !== viewRevision) return;
    if (detailDialog.row?.id === row.id) {
      detailDialog.visible = false;
      detailDialog.row = null;
    }
    const targetPage =
      rows.value.length === 1 && pagination.pageNum > 1
        ? pagination.pageNum - 1
        : pagination.pageNum;
    showNotice("提问记录已删除。", "success");
    await load({ pageNum: targetPage, keepNotice: true });
  } catch (error) {
    if (rev !== viewRevision) return;
    showNotice(error?.message || "删除提问记录失败。", "danger");
  } finally {
    if (rev === viewRevision) saving.value = false;
  }
};

const refresh = () => load({ pageNum: pagination.pageNum });

const leave = () => {
  viewRevision++;
  abortActive();
  requestSeq++;
  loading.value = false;
  saving.value = false;
  clearNotice();
  detailDialog.visible = false;
  editDialog.visible = false;
};

const reset = () => {
  leave();
  draftFilters.keyword = "";
  draftFilters.date = "";
  appliedFilters.keyword = "";
  appliedFilters.date = "";
  pagination.pageNum = 1;
  pagination.pageSize = 20;
  pagination.nextOffset = null;
  pagination.total = null;
  rows.value = [];
  listError.value = "";
  detailDialog.row = null;
  editDialog.row = null;
  editDialog.text = "";
  editDialog.error = "";
};

defineExpose({ load: refresh, refresh, leave, reset });

onMounted(() => {
  if (typeof ResizeObserver !== "undefined" && viewRoot.value) {
    resizeObserver = new ResizeObserver(([entry]) => {
      if (entry?.contentRect?.width) {
        isCompact.value = entry.contentRect.width < 680;
      }
    });
    resizeObserver.observe(viewRoot.value);
  }
  load({ pageNum: 1 });
});

onUnmounted(() => {
  abortActive();
  resizeObserver?.disconnect();
  resizeObserver = null;
});
</script>

<template>
  <div ref="viewRoot" class="mold-questions-page" data-testid="question-records-page">
    <!-- Filter bar: Keyword + Clearable Beijing Date + Search Action (NO page size here) -->
    <section class="mold-card mold-filter-card" aria-label="提问记录筛选">
      <form
        class="mold-question-filters"
        data-testid="question-filter-form"
        @submit.prevent="handleSearchSubmit"
      >
        <div class="mold-filter-field mold-filter-keyword">
          <label class="mold-filter-label" for="question-filter-keyword">关键词</label>
          <el-input
            id="question-filter-keyword"
            v-model="draftFilters.keyword"
            placeholder="搜索问题正文"
            maxlength="250"
            clearable
            :disabled="saving"
            data-testid="question-filter-keyword"
            @clear="handleKeywordClear"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
        </div>

        <div class="mold-filter-field mold-filter-date">
          <label class="mold-filter-label" for="question-filter-date">
            日期
            <span class="mold-filter-tz">北京时间</span>
          </label>
          <el-date-picker
            id="question-filter-date"
            v-model="draftFilters.date"
            type="date"
            format="YYYY-MM-DD"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            clearable
            :editable="true"
            :disabled="saving"
            aria-label="筛选日期（北京时间）"
            class="mold-date-picker"
            data-testid="question-filter-date"
            @change="handleDateChange"
          />
        </div>

        <div class="mold-filter-actions">
          <el-button
            type="primary"
            native-type="submit"
            :disabled="saving"
            data-testid="question-filter-submit"
          >
            <el-icon class="mr-1"><Search /></el-icon>
            搜索
          </el-button>
          <el-button
            v-if="hasDraftFilters || hasAppliedFilters"
            :disabled="saving"
            data-testid="question-filter-clear"
            @click="handleClearAll"
          >
            清空
          </el-button>
        </div>
      </form>
    </section>

    <!-- Single table with independently scrollable body & fixed bottom pagination -->
    <section class="mold-card mold-table-card" aria-label="提问记录列表">
      <div class="mold-card-toolbar">
        <div class="mold-toolbar-left">
          <h2 class="mold-card-title">提问列表</h2>
          <span class="mold-hint-pill mold-tabular" data-testid="question-count-badge">
            <template v-if="pagination.total !== null">
              共 {{ pagination.total }} 条
            </template>
            <template v-else>
              本页 {{ rows.length }} 条
            </template>
          </span>
          <span
            v-if="appliedFilters.date"
            class="mold-pill is-primary mold-tabular"
            data-testid="question-active-date-pill"
          >
            {{ appliedFilters.date }}（北京时间）
          </span>
          <span
            v-if="notice"
            class="mold-pill"
            :class="`is-${notice.tone}`"
            role="status"
            data-testid="question-notice"
          >
            <span class="mold-pill-dot" />
            {{ notice.text }}
          </span>
        </div>

        <div class="mold-toolbar-right">
          <el-tooltip content="刷新列表" placement="top" :show-after="300">
            <button
              type="button"
              class="mold-action-icon is-view"
              aria-label="刷新列表"
              :disabled="busy"
              data-testid="question-refresh-btn"
              @click="refresh"
            >
              <el-icon :size="16"><Refresh /></el-icon>
            </button>
          </el-tooltip>
        </div>
      </div>

      <MoldTable
        ref="tableRef"
        :class="{ 'is-compact-questions': isCompact }"
        :columns="columns"
        :data="rows"
        row-key="id"
        :loading="loading"
        :error="listError"
        error-title="提问记录加载失败"
        empty-test-id="questions-list-empty"
        error-test-id="questions-list-error"
        pagination-test-id="questions-pagination"
        :page="pageState"
        :page-sizes="PAGE_SIZES"
        :action-width="isCompact ? 110 : 140"
        :highlight-current-row="false"
        :empty-text="hasAppliedFilters ? '没有匹配的提问记录。' : '暂无提问记录。'"
        :empty-subtext="
          hasAppliedFilters
            ? '请尝试调整关键词或清空日期筛选。'
            : '在双模式决策中发起提问后，记录会展示在这里。'
        "
        @row-click="openDetail"
        @retry="refresh"
      >
        <template #cell-created_at="{ row }">
          <time
            class="mold-tabular mold-time-cell"
            :datetime="row.created_at"
            data-testid="question-row-time"
          >
            {{ formatBeijingTime(row.created_at) }}
          </time>
        </template>

        <template #cell-question="{ row }">
          <div class="mold-question-cell" data-testid="question-row-text">
            {{ row.question }}
          </div>
        </template>

        <template #action="{ row }">
          <div class="mold-row-actions">
            <el-tooltip content="查看详情" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看详情"
                :disabled="busy"
                data-testid="question-action-view"
                @click.stop="openDetail(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
            <el-tooltip content="复制" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="复制"
                :disabled="busy"
                data-testid="question-action-copy"
                @click.stop="handleCopy(row)"
              >
                <el-icon :size="15"><DocumentCopy /></el-icon>
              </button>
            </el-tooltip>
            <el-tooltip content="编辑" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-edit"
                aria-label="编辑"
                :disabled="busy"
                data-testid="question-action-edit"
                @click.stop="openEdit(row)"
              >
                <el-icon :size="15"><EditPen /></el-icon>
              </button>
            </el-tooltip>
            <el-tooltip content="删除" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-delete"
                aria-label="删除"
                :disabled="busy"
                data-testid="question-action-delete"
                @click.stop="handleDelete(row)"
              >
                <el-icon :size="15"><Delete /></el-icon>
              </button>
            </el-tooltip>
          </div>
        </template>

        <!-- Unified bottom pagination group: page numbers, prev/next, and page size -->
        <template #pagination>
          <div class="mold-pagination-summary mold-tabular" data-testid="questions-pagination-summary">
            <template v-if="pagination.total !== null">
              共 <strong class="mold-summary-strong">{{ pagination.total }}</strong> 条
              <span class="mold-summary-sep">·</span>
              第 <strong class="mold-summary-strong">{{ pagination.pageNum }}</strong> / {{ totalPages }} 页
            </template>
            <template v-else>
              本页 <strong class="mold-summary-strong">{{ rows.length }}</strong> 条
              <span class="mold-summary-sep">·</span>
              第 <strong class="mold-summary-strong">{{ pagination.pageNum }}</strong> 页
            </template>
          </div>

          <div
            class="mold-pagination-group"
            role="group"
            aria-label="提问记录分页"
            data-testid="questions-pagination-group"
          >
            <el-pagination
              v-if="pagination.total !== null"
              size="small"
              background
              layout="prev, pager, next"
              :current-page="pagination.pageNum"
              :page-size="pagination.pageSize"
              :total="pagerTotal"
              :pager-count="5"
              :disabled="busy || !!listError || isEmptyPagination"
              :hide-on-single-page="false"
              data-testid="questions-pager"
              @current-change="handlePageChange"
            />
            <div v-else class="mold-fallback-pager" data-testid="questions-fallback-pager">
              <el-button
                size="small"
                :disabled="busy || !!listError || pagination.pageNum <= 1"
                data-testid="questions-prev-btn"
                @click="handlePagePrev"
              >
                <el-icon><ArrowLeft /></el-icon>
                上一页
              </el-button>
              <span
                class="mold-fallback-page-num mold-tabular"
                aria-current="page"
                data-testid="questions-current-page"
              >
                {{ pagination.pageNum }}
              </span>
              <el-button
                size="small"
                :disabled="busy || !!listError || pagination.nextOffset === null"
                data-testid="questions-next-btn"
                @click="handlePageNext"
              >
                下一页
                <el-icon><ArrowRight /></el-icon>
              </el-button>
            </div>

            <el-select
              :model-value="pagination.pageSize"
              size="small"
              class="mold-pagesize-select"
              aria-label="每页条数"
              :disabled="busy"
              data-testid="questions-page-size"
              @update:model-value="handlePageSizeChange"
            >
              <el-option
                v-for="size in PAGE_SIZES"
                :key="size"
                :label="`${size} 条/页`"
                :value="size"
              />
            </el-select>
          </div>
        </template>
      </MoldTable>
    </section>

    <!-- Full question detail dialog -->
    <el-dialog
      v-model="detailDialog.visible"
      title="提问详情"
      width="min(640px, 92vw)"
      append-to-body
      data-testid="question-detail-dialog"
    >
      <template v-if="detailDialog.row">
        <p class="mold-dialog-time mold-tabular">
          提问时间（北京时间）：{{ formatBeijingTime(detailDialog.row.created_at) }}
        </p>
        <div class="mold-dialog-question" data-testid="question-detail-text">
          {{ detailDialog.row.question }}
        </div>
      </template>
      <template #footer>
        <div class="mold-dialog-footer">
          <el-button
            :disabled="!detailDialog.row || busy"
            @click="handleCopy(detailDialog.row)"
          >
            复制
          </el-button>
          <el-button
            type="primary"
            plain
            :disabled="!detailDialog.row || busy"
            @click="openEdit(detailDialog.row)"
          >
            编辑
          </el-button>
          <el-button @click="detailDialog.visible = false">关闭</el-button>
        </div>
      </template>
    </el-dialog>

    <!-- Edit question dialog -->
    <el-dialog
      v-model="editDialog.visible"
      title="编辑问题"
      width="min(640px, 92vw)"
      append-to-body
      :close-on-click-modal="!saving"
      :close-on-press-escape="!saving"
      :show-close="!saving"
      data-testid="question-edit-dialog"
    >
      <form class="mold-edit-form" @submit.prevent="handleSaveEdit">
        <label class="mold-filter-label" for="question-edit-textarea">问题正文</label>
        <el-input
          id="question-edit-textarea"
          ref="editInputRef"
          v-model="editDialog.text"
          type="textarea"
          :rows="6"
          maxlength="2000"
          show-word-limit
          :disabled="saving"
          placeholder="请输入问题正文"
          data-testid="question-edit-textarea"
        />
        <p v-if="editDialog.error" class="mold-edit-error" role="alert">
          {{ editDialog.error }}
        </p>
      </form>
      <template #footer>
        <div class="mold-dialog-footer">
          <el-button :disabled="saving" @click="closeEdit">取消</el-button>
          <el-button
            type="primary"
            :loading="saving"
            data-testid="question-edit-save"
            @click="handleSaveEdit"
          >
            保存修改
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.mold-questions-page {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.mold-filter-card {
  flex-shrink: 0;
  padding: 12px 16px;
}

.mold-question-filters {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}

.mold-filter-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.mold-filter-keyword {
  flex: 1 1 240px;
  max-width: 440px;
}

.mold-filter-date {
  flex: 0 0 196px;
}

.mold-filter-date :deep(.el-date-editor.el-input),
.mold-filter-date :deep(.el-date-editor.el-input__wrapper),
.mold-date-picker {
  --el-date-editor-width: 100%;
  width: 100% !important;
  max-width: 100%;
  box-sizing: border-box;
}

.mold-filter-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mold-text);
  line-height: 1.3;
}

.mold-filter-tz {
  font-size: 11px;
  font-weight: 500;
  color: var(--mold-text-muted);
  background: var(--mold-surface-hover);
  padding: 0 5px;
  border-radius: 4px;
}

.mold-filter-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.mold-table-card {
  flex: 1;
  min-height: 0;
  padding: 14px 14px 12px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mold-card-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.mold-toolbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.mold-toolbar-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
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

.mold-time-cell {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
  white-space: nowrap;
}

.is-compact-questions .mold-time-cell {
  font-size: 11.5px;
  line-height: 1.35;
  white-space: normal;
  word-break: keep-all;
}

.is-compact-questions :deep(.mold-row-actions) {
  gap: 2px;
}

.is-compact-questions :deep(.mold-action-icon) {
  width: 24px;
  height: 24px;
}

.is-compact-questions :deep(.el-table__cell .cell) {
  padding-left: 6px;
  padding-right: 6px;
}

.mold-question-cell {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
  color: var(--mold-text);
  line-height: 1.5;
}

.mold-pagination-summary {
  font-size: 12.5px;
  color: var(--mold-text-secondary);
  white-space: nowrap;
}

.mold-summary-strong {
  color: var(--mold-text);
  font-weight: 600;
}

.mold-summary-sep {
  margin: 0 6px;
  color: var(--mold-border-strong);
}

.mold-pagination-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
  margin-left: auto;
}

.mold-pagination-group :deep(.el-pagination) {
  --el-pagination-bg-color: var(--mold-surface);
  --el-pagination-button-bg-color: var(--mold-surface-subtle);
  --el-pagination-button-color: var(--mold-text);
  --el-pagination-button-disabled-bg-color: var(--mold-surface-subtle);
  --el-pagination-button-disabled-color: var(--mold-text-muted);
  --el-pagination-hover-color: var(--mold-primary);
  padding: 0;
  flex-wrap: wrap;
  row-gap: 4px;
}

.mold-pagination-group :deep(.el-pagination.is-background .el-pager li:not(.is-disabled).is-active) {
  background-color: var(--mold-primary);
  color: #fff;
}

.mold-pagination-group :deep(.el-pagination.is-background .el-pager li:not(.is-active):not(.is-disabled)),
.mold-pagination-group :deep(.el-pagination.is-background .btn-prev:not(:disabled)),
.mold-pagination-group :deep(.el-pagination.is-background .btn-next:not(:disabled)) {
  background-color: var(--mold-surface-subtle);
  color: var(--mold-text);
}

.mold-pagination-group :deep(.el-pagination.is-background .btn-prev:disabled),
.mold-pagination-group :deep(.el-pagination.is-background .btn-next:disabled),
.mold-pagination-group :deep(.el-pagination.is-background .el-pager li.is-disabled) {
  background-color: var(--mold-surface-subtle);
  color: var(--mold-text-muted);
}

.mold-fallback-pager {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.mold-fallback-page-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 24px;
  padding: 0 8px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-primary);
  color: #fff;
  font-size: 12px;
  font-weight: 600;
}

.mold-pagesize-select {
  width: 98px;
  flex-shrink: 0;
}

.mold-dialog-time {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.mold-dialog-question {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--mold-text);
  line-height: 1.65;
  max-height: 55vh;
  overflow-y: auto;
  padding: 12px 14px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  border: 1px solid var(--mold-border);
}

.mold-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.mold-edit-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mold-edit-error {
  margin: 0;
  font-size: 12.5px;
  color: var(--mold-danger);
}

@media (max-width: 720px) {
  .mold-filter-card {
    padding: 12px;
  }

  .mold-filter-keyword {
    flex: 1 1 100%;
    max-width: none;
  }

  .mold-filter-date {
    flex: 1 1 160px;
  }

  .mold-filter-actions {
    flex: 0 0 auto;
  }

  .mold-table-card {
    padding: 12px 10px 10px;
  }

  .mold-pagination-group {
    margin-left: 0;
    width: 100%;
    justify-content: space-between;
  }
}
</style>
