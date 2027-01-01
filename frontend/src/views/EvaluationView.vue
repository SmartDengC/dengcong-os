<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import MoldTable from "@/components/MoldTable.vue";
import {
  compareEvaluationRuns,
  getEvaluationReport,
  listEvaluationRuns,
} from "@/utils/api";
import {
  formatBeijingTime,
  formatEvalRate,
  shortId,
  statusLabel,
  statusTone,
} from "@/utils/format";

const LIMIT_OPTIONS = [10, 20, 50];

const PAIR_COUNT_LABELS = {
  both_correct: "双方均正确",
  only_a_correct: "仅 A 正确",
  only_b_correct: "仅 B 正确",
  neither_correct: "双方均未命中",
  failure_or_abstention: "失败或弃答",
  unlabeled_or_changed: "未标注或标签变化",
  excluded: "已排除",
};

const tableRef = ref(null);
const rows = ref([]);
const listLimit = ref(20);
const listLoading = ref(false);
const listError = ref("");

// Right pane tab: "report" | "compare"
const activeTab = ref("report");

// Selected report state
const activeRunId = ref("");
const reportData = ref(null);
const reportLoading = ref(false);
const reportError = ref("");

// A/B compare state
const runA = ref("");
const runB = ref("");
const compareData = ref(null);
const compareLoading = ref(false);
const compareError = ref("");

let isActive = true;
let viewRevision = 0;

let listController = null;
let listSeq = 0;

let reportController = null;
let reportSeq = 0;

let compareController = null;
let compareSeq = 0;

const columns = [
  { key: "purpose", title: "集合类型", minWidth: 100, tooltip: false },
  { key: "status", title: "状态", width: 98, tooltip: false },
  { key: "requested_at", title: "请求时间", minWidth: 148, tooltip: false },
];

const reportMetrics = computed(() => {
  const p = reportData.value?.primary;
  if (!p) return [];
  return [
    { key: "execution_coverage", label: "模型执行覆盖率", value: formatEvalRate(p.execution_coverage) },
    { key: "label_coverage", label: "标签覆盖率", value: formatEvalRate(p.label_coverage) },
    { key: "exact_accuracy", label: "精确选择一致率", value: formatEvalRate(p.exact_accuracy) },
    { key: "effective_hit_rate", label: "有效命中率", value: formatEvalRate(p.effective_hit_rate) },
    { key: "abstention_rate", label: "弃答率", value: formatEvalRate(p.abstention_rate) },
  ];
});

const diagnosisEntries = computed(() => {
  const counts = reportData.value?.diagnosis_counts;
  if (!counts || typeof counts !== "object") return [];
  return Object.entries(counts).map(([code, count]) => ({ code, count }));
});

const pairCountEntries = computed(() => {
  const counts = compareData.value?.primary_pair_counts;
  if (!counts || typeof counts !== "object") return [];
  return Object.entries(counts).map(([key, count]) => ({
    key,
    label: PAIR_COUNT_LABELS[key] || key,
    count,
  }));
});

const abortList = () => {
  if (listController) {
    listController.abort();
    listController = null;
  }
  listSeq++;
};

const abortReport = () => {
  if (reportController) {
    reportController.abort();
    reportController = null;
  }
  reportSeq++;
};

const abortCompare = () => {
  if (compareController) {
    compareController.abort();
    compareController = null;
  }
  compareSeq++;
};

const highlightRow = (id) => {
  nextTick(() => {
    const target = rows.value.find((item) => item.run_id === id) || null;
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

const loadRuns = async () => {
  abortList();
  const controller = new AbortController();
  listController = controller;
  const seq = listSeq;
  const rev = viewRevision;

  listLoading.value = true;
  listError.value = "";

  try {
    const result = await listEvaluationRuns({
      limit: listLimit.value,
      signal: controller.signal,
    });
    if (
      seq !== listSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    const items = Array.isArray(result?.runs) ? result.runs : [];
    rows.value = items;
    if (activeRunId.value) {
      highlightRow(activeRunId.value);
    }
  } catch (err) {
    if (err?.name === "AbortError" || seq !== listSeq || rev !== viewRevision) return;
    rows.value = [];
    listError.value = err?.message || "无法获取评估运行列表。";
  } finally {
    if (seq === listSeq) {
      listLoading.value = false;
      listController = null;
    }
  }
};

const loadReport = async (runId) => {
  if (!runId) return;
  activeTab.value = "report";

  const switching = activeRunId.value !== runId;
  if (switching) {
    reportData.value = null;
  }
  activeRunId.value = runId;

  abortReport();
  const controller = new AbortController();
  reportController = controller;
  const seq = reportSeq;
  const rev = viewRevision;

  reportLoading.value = true;
  reportError.value = "";
  highlightRow(runId);

  try {
    const data = await getEvaluationReport(runId, { signal: controller.signal });
    if (
      seq !== reportSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    reportData.value = data;
  } catch (err) {
    if (err?.name === "AbortError" || seq !== reportSeq || rev !== viewRevision) return;
    reportError.value = err?.message || "读取评估报告失败。";
  } finally {
    if (seq === reportSeq) {
      reportLoading.value = false;
      reportController = null;
    }
  }
};

const handleCompare = async () => {
  if (!runA.value || !runB.value) return;

  abortCompare();
  const controller = new AbortController();
  compareController = controller;
  const seq = compareSeq;
  const rev = viewRevision;

  activeTab.value = "compare";
  compareLoading.value = true;
  compareError.value = "";

  try {
    const data = await compareEvaluationRuns(runA.value, runB.value, {
      signal: controller.signal,
    });
    if (
      seq !== compareSeq ||
      rev !== viewRevision ||
      controller.signal.aborted ||
      !isActive
    ) {
      return;
    }
    compareData.value = data;
  } catch (err) {
    if (err?.name === "AbortError" || seq !== compareSeq || rev !== viewRevision) return;
    compareData.value = null;
    compareError.value = err?.message || "版本比较失败。";
  } finally {
    if (seq === compareSeq) {
      compareLoading.value = false;
      compareController = null;
    }
  }
};

const handleLimitChange = (val) => {
  const parsed = Number(val);
  if (!LIMIT_OPTIONS.includes(parsed)) return;
  listLimit.value = parsed;
  loadRuns();
};

const handleRowSelect = (row) => {
  if (!row?.run_id) return;
  if (row.run_id === activeRunId.value && reportData.value) {
    activeTab.value = "report";
    return;
  }
  loadReport(row.run_id);
};

const refresh = () => {
  isActive = true;
  const tasks = [loadRuns()];
  if (activeRunId.value) {
    tasks.push(loadReport(activeRunId.value));
  }
  return Promise.all(tasks);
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
  abortList();
  abortReport();
  abortCompare();
  listLoading.value = false;
  reportLoading.value = false;
  compareLoading.value = false;
};

const reset = () => {
  leave();
  listLimit.value = 20;
  rows.value = [];
  listError.value = "";
  activeTab.value = "report";
  activeRunId.value = "";
  reportData.value = null;
  reportError.value = "";
  runA.value = "";
  runB.value = "";
  compareData.value = null;
  compareError.value = "";
};

defineExpose({
  refresh,
  setActive,
  leave,
  reset,
});

onMounted(() => {
  isActive = true;
  loadRuns();
});

onBeforeUnmount(() => {
  leave();
});
</script>

<template>
  <div class="mold-split-page" data-testid="evaluation-page">
    <!-- Left Column: Evaluation Runs List -->
    <div class="mold-split-left">
      <section class="mold-card mold-table-card" aria-label="评估运行列表">
        <div class="mold-card-toolbar">
          <div class="dc-eval-toolbar-left">
            <h2 class="mold-card-title">评估运行</h2>
            <span class="mold-hint-pill mold-tabular" data-testid="evaluation-count-badge">
              {{ rows.length }} 条
            </span>
          </div>

          <div class="dc-eval-toolbar-right">
            <el-select
              :model-value="listLimit"
              size="small"
              class="dc-eval-limit"
              aria-label="显示条数"
              @update:model-value="handleLimitChange"
            >
              <el-option
                v-for="opt in LIMIT_OPTIONS"
                :key="opt"
                :label="`最近 ${opt} 条`"
                :value="opt"
              />
            </el-select>

            <el-tooltip content="刷新列表" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="刷新列表"
                :disabled="listLoading"
                @click="refresh"
              >
                <el-icon :size="16"><Refresh /></el-icon>
              </button>
            </el-tooltip>
          </div>
        </div>

        <MoldTable
          ref="tableRef"
          :columns="columns"
          :data="rows"
          row-key="run_id"
          :loading="listLoading"
          :error="listError"
          error-title="评估运行加载失败"
          empty-test-id="evaluation-list-empty"
          error-test-id="evaluation-list-error"
          :show-pagination="false"
          :action-width="56"
          highlight-current-row
          empty-text="尚无评估运行。"
          empty-subtext="评估执行、标签确认和评分保留在本地 CLI。"
          @row-click="handleRowSelect"
          @retry="loadRuns"
        >
          <template #cell-purpose="{ row }">
            <div class="dc-eval-row-purpose">
              <strong>{{ row.purpose }}</strong>
              <code class="dc-eval-mono">{{ shortId(row.run_id, 10) }}</code>
            </div>
          </template>

          <template #cell-status="{ row }">
            <span class="mold-pill" :class="`is-${statusTone(row.status)}`">
              <span class="mold-pill-dot" />
              {{ statusLabel(row.status) }}
            </span>
          </template>

          <template #cell-requested_at="{ row }">
            <span class="mold-tabular dc-eval-row-time">
              {{ formatBeijingTime(row.requested_at) }}
            </span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看评估报告" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看评估报告"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Column: Report / A-B Compare Tabs -->
    <div class="mold-split-right">
      <section class="mold-card dc-eval-detail-card" aria-label="评估报告与比较" data-testid="evaluation-detail-pane">
        <div class="dc-eval-tabs-head" role="tablist" aria-label="评估视图切换">
          <button
            type="button"
            role="tab"
            class="dc-eval-tab"
            :class="{ 'is-active': activeTab === 'report' }"
            :aria-selected="activeTab === 'report'"
            data-testid="evaluation-tab-report"
            @click="activeTab = 'report'"
          >
            <el-icon :size="15"><DataAnalysis /></el-icon>
            <span>评估报告</span>
          </button>

          <button
            type="button"
            role="tab"
            class="dc-eval-tab"
            :class="{ 'is-active': activeTab === 'compare' }"
            :aria-selected="activeTab === 'compare'"
            data-testid="evaluation-tab-compare"
            @click="activeTab = 'compare'"
          >
            <el-icon :size="15"><ScaleToOriginal /></el-icon>
            <span>版本 A/B 比较</span>
          </button>
        </div>

        <!-- Report Tab -->
        <div v-show="activeTab === 'report'" class="dc-eval-panel-body" role="tabpanel">
          <div class="dc-eval-scroll">
            <div v-if="!activeRunId && !reportLoading && !reportError" class="dc-eval-empty">
              <el-icon :size="30" class="dc-eval-empty-icon"><DataAnalysis /></el-icon>
              <div class="dc-eval-empty-title">选择一条评估运行</div>
              <div class="dc-eval-empty-sub">查看已完成评估的覆盖率、分子分母与诊断分布。</div>
            </div>

            <div v-else-if="reportLoading && !reportData" class="dc-eval-loading" role="status">
              <el-skeleton :rows="6" animated />
            </div>

            <div v-else-if="reportError && !reportData" class="dc-eval-empty is-error">
              <el-icon :size="30" class="dc-eval-error-icon"><WarningFilled /></el-icon>
              <div class="dc-eval-empty-title is-danger">读取评估报告失败</div>
              <div class="dc-eval-empty-sub">{{ reportError }}</div>
              <el-button size="small" type="primary" plain @click="loadReport(activeRunId)">重试</el-button>
            </div>

            <div v-else-if="reportData" class="dc-eval-content">
              <header class="dc-eval-report-head">
                <div class="dc-eval-title-group">
                  <h3 class="dc-eval-title">{{ reportData.purpose }}</h3>
                  <span class="mold-pill" :class="`is-${statusTone(reportData.status)}`">
                    <span class="mold-pill-dot" />
                    {{ statusLabel(reportData.status) }}
                  </span>
                </div>
                <span class="mold-hint-pill mold-tabular">样本数 {{ reportData.planned_cases }}</span>
              </header>

              <dl class="dc-eval-meta-list">
                <div class="dc-eval-meta-row">
                  <dt>运行 ID</dt>
                  <dd>
                    <code class="dc-eval-mono">{{ reportData.run_id }}</code>
                    <button
                      type="button"
                      class="mold-action-icon is-edit dc-eval-copy-btn"
                      aria-label="复制运行 ID"
                      @click="copyText(reportData.run_id, '运行 ID')"
                    >
                      <el-icon :size="13"><DocumentCopy /></el-icon>
                    </button>
                  </dd>
                </div>
                <div v-if="reportData.version?.version_number" class="dc-eval-meta-row">
                  <dt>认知版本</dt>
                  <dd class="mold-tabular">V{{ reportData.version.version_number }}</dd>
                </div>
                <div v-if="reportData.requested_at" class="dc-eval-meta-row">
                  <dt>请求时间</dt>
                  <dd class="mold-tabular">{{ formatBeijingTime(reportData.requested_at) }}</dd>
                </div>
                <div v-if="reportData.finished_at" class="dc-eval-meta-row">
                  <dt>完成时间</dt>
                  <dd class="mold-tabular">{{ formatBeijingTime(reportData.finished_at) }}</dd>
                </div>
              </dl>

              <section class="dc-eval-sub-section">
                <h4 class="dc-eval-subtitle">聚合指标</h4>
                <div class="dc-eval-kpi-grid">
                  <div v-for="metric in reportMetrics" :key="metric.key" class="dc-eval-kpi-card">
                    <span class="dc-eval-kpi-label">{{ metric.label }}</span>
                    <strong class="dc-eval-kpi-value mold-tabular">{{ metric.value }}</strong>
                  </div>
                </div>
              </section>

              <section v-if="diagnosisEntries.length" class="dc-eval-sub-section">
                <h4 class="dc-eval-subtitle">诊断分布</h4>
                <ul class="dc-eval-diag-list">
                  <li v-for="item in diagnosisEntries" :key="item.code" class="dc-eval-diag-row">
                    <code class="dc-eval-mono">{{ item.code }}</code>
                    <span class="mold-hint-pill mold-tabular">出现 {{ item.count }} 次</span>
                  </li>
                </ul>
              </section>
            </div>
          </div>
        </div>

        <!-- Compare Tab -->
        <div v-show="activeTab === 'compare'" class="dc-eval-panel-body" role="tabpanel">
          <form
            class="dc-eval-compare-form"
            data-testid="evaluation-compare-form"
            @submit.prevent="handleCompare"
          >
            <el-select
              v-model="runA"
              placeholder="选择运行 A"
              class="dc-eval-compare-select"
              aria-label="运行 A"
              data-testid="evaluation-compare-a"
            >
              <el-option
                v-for="item in rows"
                :key="item.run_id"
                :label="`${shortId(item.run_id)} · ${item.purpose}`"
                :value="item.run_id"
              />
            </el-select>

            <el-select
              v-model="runB"
              placeholder="选择运行 B"
              class="dc-eval-compare-select"
              aria-label="运行 B"
              data-testid="evaluation-compare-b"
            >
              <el-option
                v-for="item in rows"
                :key="item.run_id"
                :label="`${shortId(item.run_id)} · ${item.purpose}`"
                :value="item.run_id"
              />
            </el-select>

            <el-button
              type="primary"
              native-type="submit"
              :loading="compareLoading"
              :disabled="!runA || !runB || compareLoading"
              data-testid="evaluation-compare-submit"
            >
              比较
            </el-button>
          </form>

          <div class="dc-eval-scroll">
            <div v-if="compareLoading" class="dc-eval-loading" role="status">
              <el-skeleton :rows="5" animated />
            </div>

            <div v-else-if="compareError" class="dc-eval-empty is-error">
              <el-icon :size="28" class="dc-eval-error-icon"><WarningFilled /></el-icon>
              <div class="dc-eval-empty-title is-danger">比较失败</div>
              <div class="dc-eval-empty-sub">{{ compareError }}</div>
            </div>

            <div v-else-if="!compareData" class="dc-eval-empty">
              <el-icon :size="28" class="dc-eval-empty-icon"><ScaleToOriginal /></el-icon>
              <div class="dc-eval-empty-title">选择两次运行进行 A/B 比较</div>
              <div class="dc-eval-empty-sub">支持受控配对检查与描述性指标对比，结果不自动声明认知提升。</div>
            </div>

            <div v-else class="dc-eval-content" data-testid="evaluation-compare-result">
              <div class="dc-eval-report-head">
                <span
                  class="mold-pill"
                  :class="compareData.comparison_type === 'controlled' ? 'is-success' : 'is-warning'"
                >
                  <span class="mold-pill-dot" />
                  {{ compareData.comparison_type === "controlled" ? "受控配对" : "描述性比较" }}
                </span>
                <span class="mold-hint-pill">
                  {{ compareData.uses_same_version ? "同一版本" : "不同版本" }}
                </span>
              </div>

              <div class="dc-eval-kpi-grid">
                <div class="dc-eval-kpi-card">
                  <span class="dc-eval-kpi-label">共同可评估覆盖率</span>
                  <strong class="dc-eval-kpi-value mold-tabular">
                    {{ formatEvalRate(compareData.common_evaluable_coverage) }}
                  </strong>
                </div>
                <div class="dc-eval-kpi-card">
                  <span class="dc-eval-kpi-label">一致率差（百分点）</span>
                  <strong class="dc-eval-kpi-value mold-tabular">
                    {{ compareData.exact_accuracy_difference_pp ?? "未评估" }}
                  </strong>
                </div>
                <div class="dc-eval-kpi-card">
                  <span class="dc-eval-kpi-label">A 有效命中率</span>
                  <strong class="dc-eval-kpi-value mold-tabular">
                    {{ formatEvalRate(compareData.a?.effective_hit_rate) }}
                  </strong>
                </div>
                <div class="dc-eval-kpi-card">
                  <span class="dc-eval-kpi-label">B 有效命中率</span>
                  <strong class="dc-eval-kpi-value mold-tabular">
                    {{ formatEvalRate(compareData.b?.effective_hit_rate) }}
                  </strong>
                </div>
              </div>

              <dl class="dc-eval-meta-list">
                <div class="dc-eval-meta-row">
                  <dt>设置差异</dt>
                  <dd>{{ (compareData.mismatches || []).join("、") || "无" }}</dd>
                </div>
                <div v-if="compareData.paired_case_delta_pp !== null && compareData.paired_case_delta_pp !== undefined" class="dc-eval-meta-row">
                  <dt>配对样本差</dt>
                  <dd class="mold-tabular">{{ compareData.paired_case_delta_pp }} pp</dd>
                </div>
                <div class="dc-eval-meta-row">
                  <dt>认知内容一致</dt>
                  <dd>{{ compareData.identical_cognition_content ? "是" : "否" }}</dd>
                </div>
              </dl>

              <section v-if="pairCountEntries.length" class="dc-eval-sub-section">
                <h4 class="dc-eval-subtitle">主配对分布</h4>
                <ul class="dc-eval-diag-list">
                  <li v-for="item in pairCountEntries" :key="item.key" class="dc-eval-diag-row">
                    <span>{{ item.label }}</span>
                    <span class="mold-hint-pill mold-tabular">{{ item.count }}</span>
                  </li>
                </ul>
              </section>
            </div>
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
  grid-template-columns: minmax(430px, 44%) minmax(0, 56%);
  gap: 14px;
  overflow: hidden;
}

.mold-split-left,
.mold-split-right {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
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

.dc-eval-toolbar-left,
.dc-eval-toolbar-right,
.dc-eval-title-group {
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

.dc-eval-limit {
  width: 108px;
}

.mold-hint-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.dc-eval-row-purpose {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.dc-eval-row-purpose strong {
  color: var(--mold-text);
  font-weight: 600;
  font-size: 13px;
}

.dc-eval-mono {
  font-family: var(--mold-font-mono);
  font-size: 11.5px;
  color: var(--mold-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dc-eval-row-time {
  font-size: 12px;
  color: var(--mold-text-secondary);
}

.dc-eval-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 0;
}

.dc-eval-tabs-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 16px 0;
  border-bottom: 1px solid var(--mold-border);
}

.dc-eval-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 12px 11px;
  border: 0;
  background: transparent;
  color: var(--mold-text-secondary);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
}

.dc-eval-tab:hover {
  color: var(--mold-text);
}

.dc-eval-tab.is-active {
  color: var(--mold-primary);
  font-weight: 600;
  border-bottom-color: var(--mold-primary);
}

.dc-eval-panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 14px 18px 16px;
  gap: 12px;
}

.dc-eval-compare-form {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-eval-compare-select {
  flex: 1;
  min-width: 150px;
}

.dc-eval-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.dc-eval-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 52px 20px;
  color: var(--mold-text-secondary);
}

.dc-eval-empty-icon {
  color: var(--mold-text-muted);
}

.dc-eval-error-icon {
  color: var(--mold-danger);
}

.dc-eval-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-eval-empty-title.is-danger {
  color: var(--mold-danger);
}

.dc-eval-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.dc-eval-loading {
  padding: 12px 4px;
}

.dc-eval-content {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-eval-report-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.dc-eval-title {
  margin: 0;
  font-size: 16.5px;
  font-weight: 650;
  color: var(--mold-text);
}

.dc-eval-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-eval-meta-row {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
  font-size: 12.5px;
}

.dc-eval-meta-row dt {
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-eval-meta-row dd {
  margin: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--mold-text);
}

.dc-eval-copy-btn {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.dc-eval-sub-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--mold-border);
}

.dc-eval-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-eval-kpi-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.dc-eval-kpi-card {
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dc-eval-kpi-label {
  font-size: 12px;
  color: var(--mold-text-secondary);
}

.dc-eval-kpi-value {
  font-size: 14.5px;
  font-weight: 650;
  color: var(--mold-text);
}

.dc-eval-diag-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-eval-diag-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface);
  font-size: 13px;
}

@media (max-width: 1080px) {
  .mold-split-page {
    grid-template-columns: 1fr;
    overflow-y: auto;
  }

  .mold-split-left {
    min-height: 360px;
  }

  .mold-split-right {
    min-height: 460px;
  }
}

@media (max-width: 560px) {
  .dc-eval-kpi-grid {
    grid-template-columns: 1fr;
  }
}
</style>
