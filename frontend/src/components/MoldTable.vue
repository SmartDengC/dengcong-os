<script setup>
import { ref } from "vue";

const props = defineProps({
  columns: { type: Array, required: true },
  data: { type: Array, default: () => [] },
  rowKey: { type: String, default: "run_id" },
  loading: { type: Boolean, default: false },
  error: { type: String, default: "" },
  errorTitle: { type: String, default: "决策历史加载失败" },
  highlightCurrentRow: { type: Boolean, default: true },
  showPagination: { type: Boolean, default: true },
  showActions: { type: Boolean, default: true },
  actionWidth: { type: Number, default: 88 },
  fillHeight: { type: Boolean, default: true },
  emptyTestId: { type: String, default: "history-list-empty" },
  errorTestId: { type: String, default: "history-list-error" },
  paginationTestId: { type: String, default: "history-pagination" },
  page: {
    type: Object,
    default: () => ({
      pageNum: 1,
      pageSize: 20,
      hasPrev: false,
      hasNext: false,
      loadedCount: 0,
      totalCount: null,
    }),
  },
  pageSizes: {
    type: Array,
    default: () => [10, 20, 50],
  },
  emptyText: { type: String, default: "没有已保存的决策。" },
  emptySubtext: { type: String, default: "在双模式决策中保存运行后，记录会显示在这里。" },
});

const emit = defineEmits([
  "current-change",
  "row-click",
  "page-prev",
  "page-next",
  "page-size-change",
  "retry",
  "view",
  "copy",
]);

const tableRef = ref(null);

const setCurrentRow = (row) => {
  tableRef.value?.setCurrentRow(row);
};

defineExpose({ setCurrentRow });
</script>

<template>
  <div class="mold-table-wrap" :class="{ 'is-fill': fillHeight }">
    <div class="mold-table-body">
      <el-table
        ref="tableRef"
        v-loading="loading"
        :data="error ? [] : data"
        :row-key="rowKey"
        :highlight-current-row="highlightCurrentRow"
        :height="fillHeight ? '100%' : undefined"
        class="mold-table w-full"
        @current-change="(row) => emit('current-change', row)"
        @row-click="(row) => emit('row-click', row)"
      >
        <el-table-column
          v-for="col in columns"
          :key="col.key"
          :prop="col.key"
          :label="col.title"
          :width="col.width"
          :min-width="col.minWidth || 100"
          :align="col.align || 'left'"
          :show-overflow-tooltip="col.tooltip !== false"
        >
          <template #default="{ row }">
            <slot :name="`cell-${col.key}`" :row="row" :value="row[col.key]">
              <span>{{ row[col.key] ?? "—" }}</span>
            </slot>
          </template>
        </el-table-column>

        <el-table-column
          v-if="showActions"
          label="操作"
          :width="actionWidth"
          fixed="right"
          align="center"
          header-align="center"
          class-name="mold-action-col"
        >
          <template #default="{ row }">
            <slot name="action" :row="row">
              <div class="mold-row-actions">
                <el-tooltip content="查看详情" placement="top" :show-after="300">
                  <button
                    type="button"
                    class="mold-action-icon is-view"
                    aria-label="查看详情"
                    @click.stop="emit('view', row)"
                  >
                    <el-icon :size="15"><View /></el-icon>
                  </button>
                </el-tooltip>
                <el-tooltip content="复制运行 ID" placement="top" :show-after="300">
                  <button
                    type="button"
                    class="mold-action-icon is-edit"
                    aria-label="复制运行 ID"
                    @click.stop="emit('copy', row)"
                  >
                    <el-icon :size="15"><DocumentCopy /></el-icon>
                  </button>
                </el-tooltip>
              </div>
            </slot>
          </template>
        </el-table-column>

        <template #empty>
          <div v-if="error" class="mold-empty is-error" :data-testid="errorTestId">
            <el-icon :size="30" class="text-[var(--mold-danger)] mb-2"><WarningFilled /></el-icon>
            <div class="text-13.5px font-500 text-[var(--mold-danger)] mb-1">{{ errorTitle }}</div>
            <div class="text-12.5px text-[var(--mold-text-secondary)] mb-3 max-w-320px">
              {{ error }}
            </div>
            <el-button size="small" type="primary" plain @click="emit('retry')">
              <el-icon class="mr-1"><RefreshRight /></el-icon>
              重新加载
            </el-button>
          </div>
          <div v-else class="mold-empty" :data-testid="emptyTestId">
            <el-icon :size="30" class="text-[var(--mold-text-muted)] mb-2"><Document /></el-icon>
            <div class="text-13.5px font-500 text-[var(--mold-text-secondary)]">{{ emptyText }}</div>
            <div v-if="emptySubtext" class="text-12px text-[var(--mold-text-muted)] mt-1">
              {{ emptySubtext }}
            </div>
          </div>
        </template>
      </el-table>
    </div>

    <!-- PyMold pinned-bottom pagination bar -->
    <div v-if="showPagination" class="mold-pagination" :data-testid="paginationTestId">
      <slot name="pagination" :page="page" :page-sizes="pageSizes" :loading="loading">
        <span class="text-12.5px text-[var(--mold-text-muted)] mold-tabular">
          <template v-if="page.totalCount !== null">
            共 <strong class="text-[var(--mold-text)] font-600">{{ page.totalCount }}</strong> 条
          </template>
          <template v-else>
            本页 <strong class="text-[var(--mold-text)] font-600">{{ page.loadedCount }}</strong> 条
          </template>
          <span class="mx-1.5 text-[var(--mold-border-strong)]">·</span>
          第 <strong class="text-[var(--mold-text)] font-600">{{ page.pageNum }}</strong> 页
        </span>

        <div class="mold-pagination-controls">
          <el-select
            :model-value="page.pageSize"
            size="small"
            class="mold-pagesize-select"
            aria-label="每页条数"
            @update:model-value="(size) => emit('page-size-change', size)"
          >
            <el-option
              v-for="size in pageSizes"
              :key="size"
              :label="`${size} 条/页`"
              :value="size"
            />
          </el-select>

          <el-button-group size="small">
            <el-button
              :disabled="!page.hasPrev || loading"
              data-testid="pagination-prev"
              @click="emit('page-prev')"
            >
              <el-icon><ArrowLeft /></el-icon>
              上一页
            </el-button>
            <el-button
              :disabled="!page.hasNext || loading"
              data-testid="pagination-next"
              @click="emit('page-next')"
            >
              下一页
              <el-icon><ArrowRight /></el-icon>
            </el-button>
          </el-button-group>
        </div>
      </slot>
    </div>
  </div>
</template>

<style scoped>
.mold-table-wrap {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.mold-table-wrap.is-fill {
  flex: 1;
}

.mold-table-body {
  --mold-scrollbar-lane: 10px;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding-right: var(--mold-scrollbar-lane);
}

/* Keep the vertical scrollbar in the reserved outer lane so it never overlays fixed-right actions. */
.mold-table-body :deep(.el-table),
.mold-table-body :deep(.el-table__inner-wrapper),
.mold-table-body :deep(.el-table__body-wrapper),
.mold-table-body :deep(.el-scrollbar) {
  overflow: visible;
  min-height: 0;
}

.mold-table-body :deep(.el-table__body-wrapper) {
  display: flex;
  flex-direction: column;
}

.mold-table-body :deep(.el-scrollbar) {
  flex: 1;
  height: 100%;
}

.mold-table-body :deep(.el-scrollbar__wrap) {
  height: 100%;
  min-height: 0;
}

.mold-table-body :deep(.el-table__header-wrapper) {
  flex-shrink: 0;
  overflow: hidden;
}

.mold-table-body :deep(.el-scrollbar__bar.is-vertical) {
  right: calc(var(--mold-scrollbar-lane) * -1 + 2px);
  width: 6px;
}

.mold-table-body :deep(.el-scrollbar__bar.is-horizontal) {
  left: 0;
  right: 0;
}

.mold-table-body :deep(.mold-action-col .cell) {
  display: flex;
  align-items: center;
  justify-content: center;
}

.mold-pagination {
  flex-shrink: 0;
  margin-top: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 12px 4px 2px;
  border-top: 1px solid var(--mold-border);
}

.mold-pagination-controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mold-pagesize-select {
  width: 96px;
}

.mold-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 36px 16px;
  text-align: center;
  line-height: 1.5;
}
</style>
