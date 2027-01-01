<script setup>
import { computed } from "vue";
import { ElMessage } from "element-plus";
import ConclusionContent from "@/components/ConclusionContent.vue";
import {
  GOVERNANCE_CONFIRM_LABELS,
  effectiveStatusLabel,
  effectiveStatusTone,
  formatBeijingTime,
  reviewActionLabel,
  reviewActionTone,
  shortId,
  statusLabel,
  statusTone,
} from "@/utils/format";

const props = defineProps({
  viewMode: { type: String, default: "proposal" }, // "proposal" | "recovery"
  proposalId: { type: String, default: "" },
  proposal: { type: Object, default: null },
  proposalLoading: { type: Boolean, default: false },
  proposalError: { type: String, default: "" },
  baselineReady: { type: Boolean, default: false },

  recoveryLoading: { type: Boolean, default: false },
  recoveryError: { type: String, default: "" },
  publicationsStatus: { type: Object, default: null },
  recoveryPlan: { type: Object, default: null },

  planLoading: { type: Boolean, default: false },
  planError: { type: String, default: "" },
  planMeta: { type: Array, default: () => [] },
  planDiff: { type: String, default: "" },
  activePlan: { type: Object, default: null }, // { action, id, digest, phrase }

  governanceStatusText: { type: String, default: "" },
  governanceStatusKind: { type: String, default: "" }, // "" | "info" | "success" | "error"
  publicationResult: { type: Object, default: null }, // { version?, recoveryNotice? }

  reviewDecision: { type: String, default: "" },
  reviewReason: { type: String, default: "" },
  reviewCredential: { type: String, default: "" },
  reviewSubmitting: { type: Boolean, default: false },

  confirmText: { type: String, default: "" },
  confirmReason: { type: String, default: "" },
  confirmCredential: { type: String, default: "" },
  confirmSubmitting: { type: Boolean, default: false },
});

const emit = defineEmits([
  "retry-proposal",
  "preview-publication",
  "open-recovery",
  "preview-transition",
  "update:reviewDecision",
  "update:reviewReason",
  "update:reviewCredential",
  "submit-review",
  "update:confirmText",
  "update:confirmReason",
  "update:confirmCredential",
  "submit-confirm",
]);

const CANDIDATE_FIELDS = [
  ["old_rule", "原规则"],
  ["proposed_rule", "建议内容"],
  ["rationale", "理由"],
  ["conditions", "适用条件"],
  ["uncertainties", "不确定性"],
  ["confidence", "置信度"],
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

const candidateEntries = computed(() => {
  const candidate = props.proposal?.candidate;
  if (!candidate || typeof candidate !== "object") return [];
  return CANDIDATE_FIELDS.map(([key, label]) => ({
    key,
    label,
    text: formatFieldValue(candidate[key]),
  })).filter((entry) => entry.text);
});

const evidenceRefs = computed(() =>
  Array.isArray(props.proposal?.evidence_refs) ? props.proposal.evidence_refs : [],
);

const reviewEvents = computed(() =>
  Array.isArray(props.proposal?.review_events) ? props.proposal.review_events : [],
);

const canReview = computed(
  () => props.viewMode === "proposal" && props.proposal?.status === "pending_review" && props.baselineReady,
);

const canPreviewPublication = computed(
  () => props.viewMode === "proposal" && props.proposal?.status === "approved_pending_publication",
);

const confirmButtonLabel = computed(
  () => GOVERNANCE_CONFIRM_LABELS[props.activePlan?.action] || "确认执行",
);

const recoveryActionDesc = computed(() => {
  const plan = props.recoveryPlan;
  if (!plan) return "";
  const map = {
    cancel: "取消未完成的操作",
    finalize:
      plan.operation_type === "activate"
        ? "补记已授权的生效操作"
        : "补记发布，仍需单独生效",
    blocked: "当前状态无法安全恢复",
    closed: "此操作已经结束",
  };
  return map[plan.recovery_action] || plan.recovery_action || "—";
});

const diffLines = computed(() => {
  if (!props.planDiff) return [];
  return props.planDiff.split("\n").map((text, index) => {
    let kind = "ctx";
    if (text.startsWith("+++") || text.startsWith("---")) kind = "file";
    else if (text.startsWith("@@")) kind = "hunk";
    else if (text.startsWith("+")) kind = "add";
    else if (text.startsWith("-")) kind = "del";
    return { index, text, kind };
  });
});

const isConfirmValid = computed(() => {
  if (!props.activePlan) return false;
  return Boolean(
    props.confirmText.trim() &&
      props.confirmReason.trim() &&
      props.confirmCredential,
  );
});

const isReviewValid = computed(() =>
  Boolean(
    props.reviewDecision &&
      props.reviewReason.trim() &&
      props.reviewCredential,
  ),
);

const copyText = async (value, label = "内容") => {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(String(value));
    ElMessage.success(`已复制${label}`);
  } catch {
    ElMessage.warning("当前环境不支持自动复制，请手动选择复制。");
  }
};

const handleReviewSubmit = () => {
  if (!canReview.value || !isReviewValid.value || props.reviewSubmitting) return;
  emit("submit-review");
};

const handleConfirmSubmit = () => {
  if (!props.activePlan || !isConfirmValid.value || props.confirmSubmitting) return;
  emit("submit-confirm");
};
</script>

<template>
  <section
    class="mold-card dc-evo-detail-card"
    aria-label="候选详情与治理操作"
    data-testid="evolution-detail-pane"
  >
    <div class="dc-evo-detail-head">
      <div class="dc-evo-detail-heading">
        <h2 class="dc-evo-section-title">
          {{ viewMode === "recovery" ? "待生效版本与恢复" : "候选与审核记录" }}
        </h2>
        <template v-if="viewMode === 'proposal' && proposal">
          <span
            class="mold-pill"
            :class="`is-${statusTone(proposal.status)}`"
            data-testid="evolution-detail-status"
          >
            <span class="mold-pill-dot" />
            {{ statusLabel(proposal.status) }}
          </span>
          <span
            class="mold-pill"
            :class="`is-${effectiveStatusTone(proposal)}`"
            data-testid="evolution-detail-effective"
          >
            <span class="mold-pill-dot" />
            生效：{{ effectiveStatusLabel(proposal) }}
          </span>
        </template>
      </div>
      <span
        v-if="(proposalLoading && proposal) || recoveryLoading || planLoading"
        class="mold-hint-pill"
        role="status"
      >
        加载中…
      </span>
    </div>

    <div class="dc-evo-detail-scroll">
      <!-- Global governance status banner -->
      <div
        v-if="governanceStatusText"
        class="dc-evo-banner"
        :class="`is-${governanceStatusKind || 'info'}`"
        role="status"
        data-testid="evolution-governance-status"
      >
        <span>{{ governanceStatusText }}</span>
      </div>

      <!-- Publication / Recovery receipt result -->
      <section
        v-if="publicationResult"
        class="dc-evo-result-box"
        data-testid="evolution-publication-result"
      >
        <template v-if="publicationResult.recoveryNotice">
          <button
            type="button"
            class="dc-evo-link-row"
            data-testid="evolution-view-recovery-btn"
            @click="emit('open-recovery')"
          >
            <div class="dc-evo-link-main">
              <span class="dc-evo-link-label">查看恢复计划</span>
              <span class="dc-evo-link-sub">仅预览，不执行恢复</span>
            </div>
            <el-icon class="dc-evo-link-arrow"><ArrowRight /></el-icon>
          </button>
        </template>

        <template v-else-if="publicationResult.version">
          <dl class="dc-evo-meta-list">
            <div class="dc-evo-meta-row">
              <dt>待生效版本</dt>
              <dd class="mold-tabular">v{{ publicationResult.version.version_number }}</dd>
            </div>
            <div v-if="publicationResult.version.git_commit" class="dc-evo-meta-row">
              <dt>Git 提交</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="publicationResult.version.git_commit">
                  {{ publicationResult.version.git_commit }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制 Git 提交"
                  @click="copyText(publicationResult.version.git_commit, 'Git 提交')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
            <div v-if="publicationResult.version.version_id" class="dc-evo-meta-row">
              <dt>版本 ID</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="publicationResult.version.version_id">
                  {{ publicationResult.version.version_id }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制版本 ID"
                  @click="copyText(publicationResult.version.version_id, '版本 ID')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
          </dl>

          <button
            type="button"
            class="dc-evo-link-row"
            data-testid="evolution-manage-pending-btn"
            @click="emit('open-recovery')"
          >
            <div class="dc-evo-link-main">
              <span class="dc-evo-link-label">管理待生效版本</span>
              <span class="dc-evo-link-sub mold-tabular">v{{ publicationResult.version.version_number }}</span>
            </div>
            <el-icon class="dc-evo-link-arrow"><ArrowRight /></el-icon>
          </button>
        </template>
      </section>

      <!-- Recovery View Mode -->
      <template v-if="viewMode === 'recovery'">
        <div v-if="recoveryLoading && !publicationsStatus && !recoveryPlan" class="dc-evo-loading" role="status">
          <el-skeleton :rows="5" animated />
        </div>

        <div v-else-if="recoveryError" class="dc-evo-empty is-error" data-testid="evolution-recovery-error">
          <el-icon :size="28" class="dc-evo-error-icon"><WarningFilled /></el-icon>
          <div class="dc-evo-empty-title is-danger">读取发布状态失败</div>
          <div class="dc-evo-empty-sub">{{ recoveryError }}</div>
          <el-button size="small" type="primary" plain @click="emit('open-recovery')">
            <el-icon class="mr-1"><RefreshRight /></el-icon>
            重试
          </el-button>
        </div>

        <div v-else-if="publicationsStatus?.pending_version_id && !planMeta.length" class="dc-evo-stack" data-testid="evolution-pending-block">
          <dl class="dc-evo-meta-list">
            <div class="dc-evo-meta-row">
              <dt>正式版本</dt>
              <dd class="mold-tabular">
                {{ publicationsStatus.version_number ? `v${publicationsStatus.version_number}` : "尚未生效" }}
              </dd>
            </div>
            <div class="dc-evo-meta-row">
              <dt>待生效版本 ID</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="publicationsStatus.pending_version_id">
                  {{ publicationsStatus.pending_version_id }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制待生效版本 ID"
                  @click="copyText(publicationsStatus.pending_version_id, '待生效版本 ID')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
            <div v-if="publicationsStatus.pending_git_commit" class="dc-evo-meta-row">
              <dt>待生效提交</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="publicationsStatus.pending_git_commit">
                  {{ publicationsStatus.pending_git_commit }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制待生效提交"
                  @click="copyText(publicationsStatus.pending_git_commit, '待生效提交')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
          </dl>

          <div class="dc-evo-action-grid">
            <button
              type="button"
              class="dc-evo-link-row"
              data-testid="evolution-preview-activate-btn"
              @click="emit('preview-transition', 'activate')"
            >
              <div class="dc-evo-link-main">
                <span class="dc-evo-link-label">预览生效</span>
                <span class="dc-evo-link-sub">需单独确认</span>
              </div>
              <el-icon class="dc-evo-link-arrow"><ArrowRight /></el-icon>
            </button>

            <button
              type="button"
              class="dc-evo-link-row"
              data-testid="evolution-preview-withdraw-btn"
              @click="emit('preview-transition', 'withdraw')"
            >
              <div class="dc-evo-link-main">
                <span class="dc-evo-link-label">预览撤销</span>
                <span class="dc-evo-link-sub">保留版本历史</span>
              </div>
              <el-icon class="dc-evo-link-arrow"><ArrowRight /></el-icon>
            </button>
          </div>
        </div>

        <div v-else-if="recoveryPlan" class="dc-evo-stack" data-testid="evolution-recovery-plan">
          <div
            class="dc-evo-banner"
            :class="['cancel', 'finalize'].includes(recoveryPlan.recovery_action) ? 'is-warning' : 'is-error'"
          >
            <span>恢复动作：<strong>{{ recoveryActionDesc }}</strong></span>
          </div>
          <dl class="dc-evo-meta-list">
            <div class="dc-evo-meta-row">
              <dt>目标版本</dt>
              <dd class="mold-tabular">{{ recoveryPlan.version_number ?? "—" }}</dd>
            </div>
            <div v-if="recoveryPlan.head" class="dc-evo-meta-row">
              <dt>当前 Git 提交</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="recoveryPlan.head">
                  {{ recoveryPlan.head }}
                </code>
              </dd>
            </div>
            <div v-if="recoveryPlan.expected_git_commit" class="dc-evo-meta-row">
              <dt>预期前序</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="recoveryPlan.expected_git_commit">
                  {{ recoveryPlan.expected_git_commit }}
                </code>
              </dd>
            </div>
            <div v-if="recoveryPlan.new_git_commit" class="dc-evo-meta-row">
              <dt>准备提交</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="recoveryPlan.new_git_commit">
                  {{ recoveryPlan.new_git_commit }}
                </code>
              </dd>
            </div>
          </dl>
        </div>

        <div
          v-else-if="publicationsStatus?.status === 'recovery_required' && !publicationsStatus?.operation_id"
          class="dc-evo-banner is-error"
          role="alert"
        >
          Git 和数据库需要核对，当前没有可执行的恢复计划。
        </div>

        <div
          v-else-if="publicationsStatus && !planMeta.length"
          class="dc-evo-muted-box"
          data-testid="evolution-recovery-clean"
        >
          没有待生效版本或待恢复操作。
        </div>
      </template>

      <!-- Proposal View Mode -->
      <template v-else>
        <div
          v-if="!proposalId && !proposalLoading && !proposalError"
          class="dc-evo-empty"
          data-testid="evolution-detail-empty"
        >
          <el-icon :size="30" class="dc-evo-empty-icon"><Connection /></el-icon>
          <div class="dc-evo-empty-title">选择一条候选规则</div>
          <div class="dc-evo-empty-sub">在左侧列表中选择候选规则查看建议内容、证据、审核记录或发起人工治理操作。</div>
        </div>

        <div v-else-if="proposalLoading && !proposal" class="dc-evo-loading" role="status" data-testid="evolution-detail-loading">
          <el-skeleton :rows="6" animated />
        </div>

        <div v-else-if="proposalError && !proposal" class="dc-evo-empty is-error" data-testid="evolution-detail-error">
          <el-icon :size="30" class="dc-evo-error-icon"><WarningFilled /></el-icon>
          <div class="dc-evo-empty-title is-danger">读取候选详情失败</div>
          <div class="dc-evo-empty-sub">{{ proposalError }}</div>
          <el-button size="small" type="primary" plain data-testid="evolution-detail-retry" @click="emit('retry-proposal')">
            <el-icon class="mr-1"><RefreshRight /></el-icon>
            重试
          </el-button>
        </div>

        <div v-else-if="proposal" class="dc-evo-stack" data-testid="evolution-proposal-content">
          <div v-if="proposalError" class="dc-evo-banner is-error" role="alert">
            <span>{{ proposalError }}</span>
            <el-button size="small" type="danger" plain @click="emit('retry-proposal')">重试</el-button>
          </div>

          <!-- Meta summary -->
          <dl class="dc-evo-meta-list">
            <div v-if="proposal.proposal_id" class="dc-evo-meta-row">
              <dt>候选 ID</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="proposal.proposal_id">
                  {{ proposal.proposal_id }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制候选 ID"
                  @click="copyText(proposal.proposal_id, '候选 ID')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
            <div v-if="proposal.base_git_commit" class="dc-evo-meta-row">
              <dt>基线提交</dt>
              <dd>
                <code class="dc-evo-mono dc-evo-meta-val" :title="proposal.base_git_commit">
                  {{ shortId(proposal.base_git_commit, 20) }}
                </code>
                <button
                  type="button"
                  class="mold-action-icon is-edit dc-evo-copy-btn"
                  aria-label="复制基线提交"
                  @click="copyText(proposal.base_git_commit, '基线提交')"
                >
                  <el-icon :size="13"><DocumentCopy /></el-icon>
                </button>
              </dd>
            </div>
          </dl>

          <!-- Candidate rule fields -->
          <section v-if="candidateEntries.length" class="dc-evo-sub-section">
            <h3 class="dc-evo-subtitle">候选建议内容</h3>
            <div class="dc-evo-field-cards">
              <article
                v-for="entry in candidateEntries"
                :key="entry.key"
                class="dc-evo-field-card"
                :class="`is-${entry.key}`"
              >
                <div class="dc-evo-field-label">{{ entry.label }}</div>
                <ConclusionContent v-if="entry.key === 'old_rule' || entry.key === 'proposed_rule'" :text="entry.text" />
                <div v-else class="dc-evo-field-text">{{ entry.text }}</div>
              </article>
            </div>
          </section>

          <!-- Evidence references -->
          <section v-if="evidenceRefs.length" class="dc-evo-sub-section">
            <h3 class="dc-evo-subtitle">证据引用（{{ evidenceRefs.length }}）</h3>
            <ul class="dc-evo-list">
              <li
                v-for="(evidence, idx) in evidenceRefs"
                :key="evidence.evidence_id || idx"
                class="dc-evo-item-card"
              >
                <div class="dc-evo-item-head">
                  <span class="dc-evo-item-title">
                    {{ ["证据", evidence.evidence_id, evidence.source?.heading].filter(Boolean).join(" · ") }}
                  </span>
                </div>
                <div class="dc-evo-field-text">{{ evidence.text }}</div>
              </li>
            </ul>
          </section>

          <!-- Review audit events -->
          <section v-if="reviewEvents.length" class="dc-evo-sub-section">
            <h3 class="dc-evo-subtitle">审核记录（{{ reviewEvents.length }}）</h3>
            <ul class="dc-evo-list">
              <li
                v-for="(audit, idx) in reviewEvents"
                :key="idx"
                class="dc-evo-item-card"
              >
                <div class="dc-evo-item-head">
                  <div class="dc-evo-item-badges">
                    <span class="mold-pill" :class="`is-${reviewActionTone(audit.action)}`">
                      <span class="mold-pill-dot" />
                      {{ reviewActionLabel(audit.action) }}
                    </span>
                    <span v-if="audit.reviewer" class="dc-evo-reviewer">{{ audit.reviewer }}</span>
                  </div>
                  <time class="dc-evo-item-time mold-tabular" :datetime="audit.created_at">
                    {{ formatBeijingTime(audit.created_at) }}
                  </time>
                </div>
                <div v-if="audit.reason" class="dc-evo-field-text">{{ audit.reason }}</div>
              </li>
            </ul>
          </section>

          <!-- Independent Human Review Form -->
          <section
            v-if="canReview"
            class="dc-evo-sub-section"
            data-testid="evolution-review-section"
          >
            <div class="dc-evo-form-head">
              <h3 class="dc-evo-subtitle">人工审核</h3>
              <span class="mold-pill is-warning">
                <span class="mold-pill-dot" />
                需独立授权
              </span>
            </div>
            <form
              class="dc-evo-gov-form"
              data-testid="evolution-review-form"
              @submit.prevent="handleReviewSubmit"
            >
              <label class="dc-evo-label">
                <span>审核决定</span>
                <el-select
                  :model-value="reviewDecision"
                  placeholder="请选择"
                  :disabled="reviewSubmitting"
                  data-testid="evolution-review-decision"
                  @update:model-value="(val) => emit('update:reviewDecision', val || '')"
                >
                  <el-option label="批准" value="approve" />
                  <el-option label="拒绝" value="reject" />
                </el-select>
              </label>

              <label class="dc-evo-label">
                <span>本人审核理由</span>
                <el-input
                  type="textarea"
                  :rows="3"
                  maxlength="1000"
                  show-word-limit
                  :model-value="reviewReason"
                  :disabled="reviewSubmitting"
                  placeholder="说明批准或拒绝的依据"
                  data-testid="evolution-review-reason"
                  @update:model-value="(val) => emit('update:reviewReason', val)"
                />
              </label>

              <label class="dc-evo-label">
                <span>治理凭证</span>
                <el-input
                  type="password"
                  maxlength="128"
                  autocomplete="off"
                  show-password
                  :model-value="reviewCredential"
                  :disabled="reviewSubmitting"
                  placeholder="输入本人治理凭证（仅本次校验使用）"
                  data-testid="evolution-review-credential"
                  @update:model-value="(val) => emit('update:reviewCredential', val)"
                />
              </label>

              <div class="dc-evo-form-actions">
                <el-button
                  type="primary"
                  native-type="submit"
                  :loading="reviewSubmitting"
                  :disabled="!isReviewValid || reviewSubmitting"
                  data-testid="evolution-review-submit"
                >
                  提交审核
                </el-button>
              </div>
            </form>
          </section>

          <!-- Preview publication diff button -->
          <section
            v-if="canPreviewPublication"
            class="dc-evo-sub-section"
          >
            <div class="dc-evo-form-actions">
              <el-button
                :loading="planLoading"
                :disabled="planLoading"
                data-testid="evolution-preview-diff-btn"
                @click="emit('preview-publication')"
              >
                查看发布差异
              </el-button>
            </div>
          </section>
        </div>
      </template>

      <!-- Plan preview metadata + diff -->
      <section
        v-if="planError"
        class="dc-evo-banner is-error dc-evo-plan-spacer"
        role="alert"
      >
        {{ planError }}
      </section>

      <section
        v-if="planMeta.length || planDiff"
        class="dc-evo-sub-section dc-evo-plan-spacer"
        data-testid="evolution-plan-preview"
      >
        <h3 class="dc-evo-subtitle">操作计划预览</h3>
        <dl v-if="planMeta.length" class="dc-evo-meta-list">
          <div v-for="item in planMeta" :key="item.label" class="dc-evo-meta-row">
            <dt>{{ item.label }}</dt>
            <dd>
              <code v-if="item.mono" class="dc-evo-mono dc-evo-meta-val" :title="item.value">
                {{ item.value }}
              </code>
              <span v-else class="mold-tabular">{{ item.value }}</span>
              <button
                v-if="item.copyable"
                type="button"
                class="mold-action-icon is-edit dc-evo-copy-btn"
                :aria-label="`复制${item.label}`"
                @click="copyText(item.value, item.label)"
              >
                <el-icon :size="13"><DocumentCopy /></el-icon>
              </button>
            </dd>
          </div>
        </dl>

        <div
          v-if="diffLines.length"
          class="dc-evo-diff"
          role="region"
          aria-label="发布差异"
          data-testid="evolution-diff-viewer"
        >
          <div
            v-for="line in diffLines"
            :key="line.index"
            class="dc-evo-diff-line"
            :class="`is-${line.kind}`"
          >
            {{ line.text || " " }}
          </div>
        </div>
      </section>

      <!-- Independent confirmation form (publish / activate / withdraw / recover) -->
      <section
        v-if="activePlan"
        class="dc-evo-sub-section dc-evo-plan-spacer"
        data-testid="evolution-confirm-section"
      >
        <div class="dc-evo-form-head">
          <h3 class="dc-evo-subtitle">独立授权确认</h3>
          <span class="mold-pill is-warning">
            <span class="mold-pill-dot" />
            不可绕过人工校验
          </span>
        </div>

        <form
          class="dc-evo-gov-form"
          data-testid="evolution-confirm-form"
          @submit.prevent="handleConfirmSubmit"
        >
          <label class="dc-evo-label">
            <span class="dc-evo-confirm-label-row">
              <span>输入确认文本</span>
              <code class="dc-evo-phrase" data-testid="evolution-confirm-phrase">{{ activePlan.phrase }}</code>
            </span>
            <el-input
              maxlength="100"
              autocomplete="off"
              :model-value="confirmText"
              :disabled="confirmSubmitting"
              placeholder="请完整输入上方确认文本"
              data-testid="evolution-confirm-input"
              @update:model-value="(val) => emit('update:confirmText', val)"
            />
          </label>

          <label class="dc-evo-label">
            <span>本人操作理由</span>
            <el-input
              type="textarea"
              :rows="3"
              maxlength="1000"
              show-word-limit
              :model-value="confirmReason"
              :disabled="confirmSubmitting"
              placeholder="说明执行此操作的理由"
              data-testid="evolution-confirm-reason"
              @update:model-value="(val) => emit('update:confirmReason', val)"
            />
          </label>

          <label class="dc-evo-label">
            <span>治理凭证</span>
            <el-input
              type="password"
              maxlength="128"
              autocomplete="off"
              show-password
              :model-value="confirmCredential"
              :disabled="confirmSubmitting"
              placeholder="输入本人治理凭证（仅本次校验使用）"
              data-testid="evolution-confirm-credential"
              @update:model-value="(val) => emit('update:confirmCredential', val)"
            />
          </label>

          <div class="dc-evo-form-actions">
            <el-button
              type="primary"
              native-type="submit"
              :loading="confirmSubmitting"
              :disabled="!isConfirmValid || confirmSubmitting"
              data-testid="evolution-confirm-submit"
            >
              {{ confirmButtonLabel }}
            </el-button>
          </div>
        </form>
      </section>
    </div>
  </section>
</template>

<style scoped>
.dc-evo-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 18px;
}

.dc-evo-detail-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--mold-border);
}

.dc-evo-detail-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.dc-evo-section-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-evo-detail-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-top: 14px;
  padding-right: 4px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-evo-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-evo-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 52px 20px;
  color: var(--mold-text-secondary);
}

.dc-evo-empty-icon {
  color: var(--mold-text-muted);
}

.dc-evo-error-icon {
  color: var(--mold-danger);
}

.dc-evo-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-evo-empty-title.is-danger {
  color: var(--mold-danger);
}

.dc-evo-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.dc-evo-loading {
  padding: 8px 4px;
}

.dc-evo-banner {
  padding: 10px 12px;
  border-radius: var(--mold-radius-md);
  font-size: 13px;
  line-height: 1.5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.dc-evo-banner.is-info {
  border: 1px solid var(--mold-primary-border);
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
}

.dc-evo-banner.is-success {
  border: 1px solid var(--mold-success);
  background: var(--mold-success-soft);
  color: var(--mold-success);
}

.dc-evo-banner.is-warning {
  border: 1px solid var(--mold-warning);
  background: var(--mold-warning-soft);
  color: var(--mold-warning);
}

.dc-evo-banner.is-error {
  border: 1px solid var(--mold-danger);
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
}

.dc-evo-result-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
}

.dc-evo-sub-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--mold-border);
}

.dc-evo-plan-spacer {
  margin-top: 2px;
}

.dc-evo-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-evo-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.dc-evo-meta-row {
  display: grid;
  grid-template-columns: 104px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
  font-size: 12.5px;
}

.dc-evo-meta-row dt {
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-evo-meta-row dd {
  margin: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--mold-text);
}

.dc-evo-meta-val {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}

.dc-evo-mono {
  font-family: var(--mold-font-mono);
}

.dc-evo-copy-btn {
  width: 22px;
  height: 22px;
  flex-shrink: 0;
}

.dc-evo-field-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-evo-field-card {
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-evo-field-card.is-proposed_rule {
  border-color: var(--mold-primary-border);
  background: var(--mold-primary-soft);
}

.dc-evo-field-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-evo-field-card.is-proposed_rule .dc-evo-field-label {
  color: var(--mold-primary);
}

.dc-evo-field-text {
  font-size: 13px;
  line-height: 1.6;
  color: var(--mold-text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.dc-evo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-evo-item-card {
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-evo-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-evo-item-badges {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.dc-evo-item-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-evo-reviewer {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--mold-text-secondary);
}

.dc-evo-item-time {
  font-size: 11.5px;
  color: var(--mold-text-muted);
}

.dc-evo-action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.dc-evo-link-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  color: var(--mold-text);
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.dc-evo-link-row:hover {
  background: var(--mold-surface-hover);
  border-color: var(--mold-primary-border);
}

.dc-evo-link-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.dc-evo-link-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-evo-link-sub {
  font-size: 12px;
  color: var(--mold-text-muted);
}

.dc-evo-link-arrow {
  color: var(--mold-text-muted);
  flex-shrink: 0;
}

.dc-evo-form-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-evo-gov-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
}

.dc-evo-label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-evo-confirm-label-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.dc-evo-phrase {
  font-family: var(--mold-font-mono);
  font-size: 12px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--mold-warning-soft);
  border: 1px solid var(--mold-warning);
  color: var(--mold-warning);
  user-select: all;
}

.dc-evo-form-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.dc-evo-diff {
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  overflow-x: auto;
  max-height: 420px;
  overflow-y: auto;
  font-family: var(--mold-font-mono);
  font-size: 12px;
  line-height: 1.55;
  padding: 6px 0;
}

.dc-evo-diff-line {
  padding: 0 12px;
  white-space: pre;
  color: var(--mold-text);
}

.dc-evo-diff-line.is-add {
  background: var(--mold-success-soft);
  color: var(--mold-success);
}

.dc-evo-diff-line.is-del {
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
}

.dc-evo-diff-line.is-hunk {
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
  font-weight: 600;
}

.dc-evo-diff-line.is-file {
  color: var(--mold-text-secondary);
  font-weight: 600;
}

.dc-evo-muted-box {
  padding: 14px;
  border: 1px dashed var(--mold-border-strong);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
  font-size: 13px;
}

.mold-hint-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

@media (max-width: 600px) {
  .dc-evo-meta-row {
    grid-template-columns: 1fr;
    gap: 4px;
  }

  .dc-evo-action-grid {
    grid-template-columns: 1fr;
  }
}
</style>
