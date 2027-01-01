<script setup>
import { computed } from "vue";
import {
  analysisStatusLabel,
  analysisStatusTone,
  formatBeijingTime,
  modeLabel,
  modeTone,
  statusLabel,
  statusTone,
} from "@/utils/format";

const props = defineProps({
  feedbackId: { type: String, default: "" },
  detail: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: "" },
  offset: { type: Number, default: 0 },
  analysisStatus: { type: String, default: "unanalysed" },
  authorized: { type: Boolean, default: false },
  submitting: { type: Boolean, default: false },
  analysisStatusText: { type: String, default: "" },
  analysisStatusKind: { type: String, default: "" }, // "" | "info" | "success" | "error"
});

const emit = defineEmits([
  "retry",
  "navigate-history",
  "navigate-evolution",
  "attempts-prev",
  "attempts-next",
  "update:authorized",
  "submit-analysis",
]);

const ANALYSIS_FIELD_LABELS = [
  ["assessment", "分析判断"],
  ["conditions", "适用条件"],
  ["uncertainties", "不确定性"],
];

const formatFieldValue = (value) => {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) {
    return value
      .flat()
      .filter((item) => item !== null && item !== undefined && String(item).trim() !== "")
      .map((item) => String(item))
      .join("\n");
  }
  const text = String(value);
  return text.trim() ? text : "";
};

const feedback = computed(() => props.detail?.feedback || null);
const attempts = computed(() =>
  Array.isArray(props.detail?.attempts) ? props.detail.attempts : [],
);
const proposals = computed(() =>
  Array.isArray(props.detail?.proposals) ? props.detail.proposals : [],
);
const latestAttempt = computed(() => attempts.value[0] || null);
const isLatestActive = computed(
  () =>
    props.offset === 0 &&
    Boolean(latestAttempt.value && ["queued", "running"].includes(latestAttempt.value.status)),
);
const reanalyze = computed(() =>
  Boolean(latestAttempt.value || proposals.value.length > 0),
);
const submitLabel = computed(() => {
  const latestStatus = latestAttempt.value?.status;
  if (latestStatus === "failed" || latestStatus === "interrupted") return "重试分析";
  return reanalyze.value ? "重新分析" : "分析反馈";
});

const hasPrevAttempts = computed(() => props.offset > 0);
const hasNextAttempts = computed(
  () => props.detail?.next_offset !== null && props.detail?.next_offset !== undefined,
);

const attemptAnalysisFields = (attempt) => {
  const analysis = attempt?.report?.analysis;
  if (!analysis || typeof analysis !== "object") return [];
  return ANALYSIS_FIELD_LABELS.map(([key, label]) => ({
    key,
    label,
    text: formatFieldValue(analysis[key]),
  })).filter((entry) => entry.text);
};

const attemptRationale = (attempt) =>
  formatFieldValue(attempt?.report?.result?.rationale);

const mergedCandidates = computed(() => {
  const map = new Map();
  for (const item of proposals.value) {
    if (item?.proposal_id) {
      map.set(item.proposal_id, item.status ?? null);
    }
  }
  for (const attempt of attempts.value) {
    if (attempt?.proposal_id && !map.has(attempt.proposal_id)) {
      map.set(attempt.proposal_id, null);
    }
  }
  return Array.from(map.entries()).map(([proposalId, status]) => ({
    proposalId,
    status,
  }));
});

const handleSubmit = () => {
  if (!props.authorized || props.submitting || isLatestActive.value || props.offset > 0) {
    return;
  }
  emit("submit-analysis", { reanalyze: reanalyze.value });
};
</script>

<template>
  <section class="mold-card dc-fb-detail-card" aria-label="反馈详情" data-testid="feedback-detail-pane">
    <div class="dc-fb-detail-head">
      <div class="dc-fb-detail-heading">
        <h2 class="dc-fb-section-title">反馈详情</h2>
        <span
          v-if="feedback"
          class="mold-pill"
          :class="`is-${analysisStatusTone(analysisStatus)}`"
          data-testid="feedback-detail-status"
        >
          <span class="mold-pill-dot" />
          {{ analysisStatusLabel(analysisStatus) }}
        </span>
      </div>
      <span v-if="loading && detail" class="mold-hint-pill" role="status">
        刷新中…
      </span>
    </div>

    <div class="dc-fb-detail-scroll">
      <!-- Empty state -->
      <div v-if="!feedbackId && !loading && !error" class="dc-fb-empty" data-testid="feedback-detail-empty">
        <el-icon :size="30" class="dc-fb-empty-icon"><ChatLineSquare /></el-icon>
        <div class="dc-fb-empty-title">选择一条反馈</div>
        <div class="dc-fb-empty-sub">在左侧列表中点击反馈记录，查看正文、分析报告与关联候选规则。</div>
      </div>

      <!-- Initial loading state -->
      <div v-else-if="loading && !detail" class="dc-fb-loading" role="status" data-testid="feedback-detail-loading">
        <el-skeleton :rows="6" animated />
      </div>

      <!-- Initial error state -->
      <div v-else-if="error && !detail" class="dc-fb-empty is-error" data-testid="feedback-detail-error">
        <el-icon :size="30" class="dc-fb-error-icon"><WarningFilled /></el-icon>
        <div class="dc-fb-empty-title is-danger">读取反馈详情失败</div>
        <div class="dc-fb-empty-sub">{{ error }}</div>
        <el-button size="small" type="primary" plain data-testid="feedback-detail-retry" @click="emit('retry')">
          <el-icon class="mr-1"><RefreshRight /></el-icon>
          重试
        </el-button>
      </div>

      <!-- Loaded content -->
      <div v-else-if="feedback" class="dc-fb-content">
        <div v-if="error" class="dc-fb-banner is-error" role="alert">
          <span>{{ error }}</span>
          <el-button size="small" type="danger" plain @click="emit('retry')">重试</el-button>
        </div>

        <!-- Top feedback info -->
        <header class="dc-fb-meta-block">
          <h3 class="dc-fb-title" data-testid="feedback-detail-title">{{ feedback.title }}</h3>
          <div class="dc-fb-meta-row mold-tabular">
            <span>发生日期：<strong>{{ feedback.occurred_on || "—" }}</strong></span>
            <span v-if="feedback.created_at" class="dc-fb-meta-sep">·</span>
            <span v-if="feedback.created_at">
              记录时间：{{ formatBeijingTime(feedback.created_at) }}
            </span>
          </div>
          <div class="dc-fb-body" data-testid="feedback-detail-body">{{ feedback.body }}</div>
          <div v-if="analysisStatus === 'no_change'" class="dc-fb-banner is-neutral" data-testid="feedback-no-change-notice">
            本次分析未生成候选规则。
          </div>
        </header>

        <!-- Associated decision -->
        <section v-if="detail.decision" class="dc-fb-section">
          <h4 class="dc-fb-subtitle">关联决策</h4>
          <button
            type="button"
            class="dc-fb-link-row"
            data-testid="feedback-view-decision-btn"
            @click="emit('navigate-history', detail.decision.run_id)"
          >
            <div class="dc-fb-link-main">
              <span class="dc-fb-link-label">查看关联决策</span>
              <span class="mold-pill" :class="`is-${modeTone(detail.decision.mode)}`">
                <span class="mold-pill-dot" />
                {{ modeLabel(detail.decision.mode) }}
              </span>
            </div>
            <el-icon class="dc-fb-link-arrow"><ArrowRight /></el-icon>
          </button>
        </section>

        <!-- Analysis attempts -->
        <section class="dc-fb-section" data-testid="feedback-attempts-section">
          <div class="dc-fb-section-head">
            <h4 class="dc-fb-subtitle">分析记录</h4>
            <span v-if="offset > 0" class="mold-hint-pill mold-tabular">
              较早记录（offset {{ offset }}）
            </span>
          </div>

          <div v-if="!attempts.length" class="dc-fb-muted-box" data-testid="feedback-attempts-empty">
            暂无分析尝试。
          </div>

          <ul v-else class="dc-fb-attempt-list">
            <li
              v-for="attempt in attempts"
              :key="attempt.attempt_id"
              class="dc-fb-attempt-card"
              data-testid="feedback-attempt-item"
            >
              <div class="dc-fb-attempt-head">
                <span class="mold-pill" :class="`is-${analysisStatusTone(attempt.status)}`">
                  <span class="mold-pill-dot" />
                  {{ analysisStatusLabel(attempt.status) }}
                </span>
                <time class="dc-fb-attempt-time mold-tabular" :datetime="attempt.created_at">
                  {{ formatBeijingTime(attempt.created_at) }}
                </time>
              </div>

              <div v-if="attempt.error?.message" class="dc-fb-banner is-error dc-fb-attempt-error" role="alert">
                {{ attempt.error.message }}
              </div>

              <dl
                v-if="attemptAnalysisFields(attempt).length || attemptRationale(attempt)"
                class="dc-fb-report"
              >
                <div
                  v-for="field in attemptAnalysisFields(attempt)"
                  :key="field.key"
                  class="dc-fb-report-item"
                >
                  <dt>{{ field.label }}</dt>
                  <dd>{{ field.text }}</dd>
                </div>
                <div v-if="attemptRationale(attempt)" class="dc-fb-report-item">
                  <dt>分析结论</dt>
                  <dd>{{ attemptRationale(attempt) }}</dd>
                </div>
              </dl>
            </li>
          </ul>

          <div v-if="hasPrevAttempts || hasNextAttempts" class="dc-fb-attempt-pager">
            <el-button
              v-if="hasPrevAttempts"
              size="small"
              :disabled="loading"
              data-testid="feedback-attempts-prev"
              @click="emit('attempts-prev')"
            >
              <el-icon><ArrowLeft /></el-icon>
              较新的分析
            </el-button>
            <el-button
              v-if="hasNextAttempts"
              size="small"
              :disabled="loading"
              data-testid="feedback-attempts-next"
              @click="emit('attempts-next')"
            >
              更早的分析
              <el-icon><ArrowRight /></el-icon>
            </el-button>
          </div>
        </section>

        <!-- Associated candidate rules -->
        <section v-if="mergedCandidates.length" class="dc-fb-section" data-testid="feedback-candidates-section">
          <h4 class="dc-fb-subtitle">关联候选规则</h4>
          <div class="dc-fb-candidate-list">
            <button
              v-for="candidate in mergedCandidates"
              :key="candidate.proposalId"
              type="button"
              class="dc-fb-link-row"
              data-testid="feedback-view-candidate-btn"
              @click="emit('navigate-evolution', candidate.proposalId)"
            >
              <div class="dc-fb-link-main">
                <span class="dc-fb-link-label">查看候选</span>
                <span
                  v-if="candidate.status"
                  class="mold-pill"
                  :class="`is-${statusTone(candidate.status)}`"
                >
                  <span class="mold-pill-dot" />
                  {{ statusLabel(candidate.status) }}
                </span>
                <span v-else class="mold-pill is-neutral">—</span>
              </div>
              <el-icon class="dc-fb-link-arrow"><ArrowRight /></el-icon>
            </button>
          </div>
        </section>

        <!-- Active polling indicator (when queued/running at offset === 0) -->
        <section
          v-if="isLatestActive"
          class="dc-fb-section dc-fb-analysis-active"
          role="status"
          data-testid="feedback-analysis-active"
        >
          <div class="dc-fb-active-row">
            <el-icon class="is-loading dc-fb-spinner" :size="16"><Loading /></el-icon>
            <span class="dc-fb-active-text">
              {{ analysisStatusLabel(latestAttempt.status) }}，正在自动刷新结果…
            </span>
          </div>
          <p
            v-if="analysisStatusText && analysisStatusKind === 'error'"
            class="dc-fb-status-msg is-error"
            role="alert"
          >
            {{ analysisStatusText }}
          </p>
        </section>

        <!-- Start / retry / reanalyze form -->
        <section
          v-else-if="offset === 0"
          class="dc-fb-section dc-fb-form-section"
          data-testid="feedback-analysis-form-section"
        >
          <form
            class="dc-fb-analysis-form"
            data-testid="feedback-analysis-form"
            @submit.prevent="handleSubmit"
          >
            <el-checkbox
              :model-value="authorized"
              :disabled="submitting"
              data-testid="feedback-authorize-checkbox"
              @update:model-value="(val) => emit('update:authorized', Boolean(val))"
            >
              <span class="dc-fb-checkbox-label">允许将反馈及关联证据发送给已配置模型</span>
            </el-checkbox>

            <div class="dc-fb-form-actions">
              <el-button
                type="primary"
                native-type="submit"
                :loading="submitting"
                :disabled="!authorized || submitting"
                data-testid="feedback-start-analysis-btn"
              >
                {{ submitLabel }}
              </el-button>
            </div>

            <p
              v-if="analysisStatusText"
              class="dc-fb-status-msg"
              :class="`is-${analysisStatusKind || 'info'}`"
              role="status"
              data-testid="feedback-analysis-status"
            >
              {{ analysisStatusText }}
            </p>
          </form>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dc-fb-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 18px;
}

.dc-fb-detail-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--mold-border);
}

.dc-fb-detail-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.dc-fb-section-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-fb-detail-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 14px;
  padding-right: 4px;
}

.dc-fb-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 56px 20px;
  color: var(--mold-text-secondary);
}

.dc-fb-empty-icon {
  color: var(--mold-text-muted);
}

.dc-fb-error-icon {
  color: var(--mold-danger);
}

.dc-fb-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-fb-empty-title.is-danger {
  color: var(--mold-danger);
}

.dc-fb-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.dc-fb-loading {
  padding: 12px 4px;
}

.dc-fb-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.dc-fb-meta-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-fb-title {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  line-height: 1.4;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-fb-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.dc-fb-meta-row strong {
  color: var(--mold-text);
  font-weight: 600;
}

.dc-fb-meta-sep {
  color: var(--mold-border-strong);
}

.dc-fb-body {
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

.dc-fb-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--mold-radius-md);
  font-size: 13px;
  line-height: 1.5;
}

.dc-fb-banner.is-neutral {
  border: 1px solid var(--mold-border);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
}

.dc-fb-banner.is-error {
  border: 1px solid var(--mold-danger);
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
}

.dc-fb-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--mold-border);
}

.dc-fb-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-fb-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-fb-muted-box {
  padding: 12px 14px;
  border: 1px dashed var(--mold-border-strong);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
  font-size: 13px;
}

.dc-fb-link-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  color: var(--mold-text);
  font-size: 13.5px;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.dc-fb-link-row:hover {
  background: var(--mold-surface-subtle);
  border-color: var(--mold-primary-border);
}

.dc-fb-link-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.dc-fb-link-label {
  font-weight: 600;
  color: var(--mold-text);
}

.dc-fb-link-arrow {
  color: var(--mold-text-muted);
  flex-shrink: 0;
}

.dc-fb-attempt-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-fb-attempt-card {
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-fb-attempt-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.dc-fb-attempt-time {
  font-size: 12px;
  color: var(--mold-text-muted);
}

.dc-fb-attempt-error {
  margin: 0;
}

.dc-fb-report {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-fb-report-item {
  padding: 8px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
}

.dc-fb-report-item dt {
  font-size: 12px;
  font-weight: 600;
  color: var(--mold-text-secondary);
  margin-bottom: 4px;
}

.dc-fb-report-item dd {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--mold-text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.dc-fb-attempt-pager {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-fb-candidate-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-fb-analysis-active {
  padding: 12px 14px;
  border: 1px solid var(--mold-primary-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-primary-soft);
}

.dc-fb-active-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 500;
  color: var(--mold-primary);
}

.dc-fb-spinner {
  flex-shrink: 0;
}

.dc-fb-analysis-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
}

.dc-fb-analysis-form :deep(.el-checkbox) {
  height: auto;
  align-items: flex-start;
  white-space: normal;
}

.dc-fb-analysis-form :deep(.el-checkbox__input) {
  margin-top: 2px;
}

.dc-fb-checkbox-label {
  font-size: 13px;
  line-height: 1.45;
  color: var(--mold-text);
  white-space: normal;
}

.dc-fb-form-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dc-fb-status-msg {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--mold-text-secondary);
}

.dc-fb-status-msg.is-error {
  color: var(--mold-danger);
}

.dc-fb-status-msg.is-success {
  color: var(--mold-success);
}

.dc-fb-status-msg.is-info {
  color: var(--mold-primary);
}

.mold-hint-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}
</style>
