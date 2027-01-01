<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import EvolutionDetailPane from "@/components/EvolutionDetailPane.vue";
import MoldTable from "@/components/MoldTable.vue";
import {
  clearIdempotentRequestId,
  executeGovernanceAction,
  getCognitionCurrent,
  getIdempotentRequestId,
  getProposalDetail,
  getPublicationPlanPage,
  getPublicationsStatus,
  getRecoveryPlan,
  getVersionTransitionPlan,
  listProposals,
  reviewProposal,
  verifyGovernance,
} from "@/utils/api";
import {
  GOVERNANCE_RECEIPT_MESSAGES,
  PROPOSAL_STATUS_OPTIONS,
  effectiveStatusLabel,
  effectiveStatusTone,
  formatBeijingTime,
  statusLabel,
  statusTone,
} from "@/utils/format";

const props = defineProps({
  initialProposalId: { type: String, default: "" },
});

const LIMIT_OPTIONS = [10, 20, 50];

const tableRef = ref(null);
const rows = ref([]);
const listLoading = ref(false);
const listError = ref("");
const statusFilter = ref("");
const listLimit = ref(20);

// Detail pane state
const viewMode = ref("proposal"); // "proposal" | "recovery"
const activeProposalId = ref("");
const activeProposal = ref(null);
const proposalLoading = ref(false);
const proposalError = ref("");
const baselineReady = ref(false);
const baselineVersionId = ref("");

// Recovery state
const recoveryLoading = ref(false);
const recoveryError = ref("");
const publicationsStatus = ref(null);
const recoveryPlan = ref(null);

// Plan preview & diff state
const planLoading = ref(false);
const planError = ref("");
const planMeta = ref([]);
const planDiff = ref("");
const activePlan = ref(null); // { action, id, digest, phrase }

// Governance status & receipt
const governanceStatusText = ref("");
const governanceStatusKind = ref(""); // "" | "info" | "success" | "error"
const publicationResult = ref(null);

// Independent Review form state
const reviewDecision = ref("");
const reviewReason = ref("");
const reviewCredential = ref("");
const reviewSubmitting = ref(false);

// Independent Confirm form state
const confirmText = ref("");
const confirmReason = ref("");
const confirmCredential = ref("");
const confirmSubmitting = ref(false);

let isActive = true;
let viewRevision = 0;

let listController = null;
let listSeq = 0;

let govController = null;
let govSeq = 0;

const columns = [
  { key: "status", title: "状态", width: 108, tooltip: false },
  { key: "effective_status", title: "生效", width: 78, tooltip: false },
  { key: "created_at", title: "创建时间", minWidth: 148, tooltip: false },
];

const abortList = () => {
  if (listController) {
    listController.abort();
    listController = null;
  }
  listSeq++;
};

const abortGov = () => {
  if (govController) {
    govController.abort();
    govController = null;
  }
  govSeq++;
};

const clearReviewForm = () => {
  reviewDecision.value = "";
  reviewReason.value = "";
  reviewCredential.value = "";
  reviewSubmitting.value = false;
  clearIdempotentRequestId("governance-review");
};

const clearConfirmForm = () => {
  confirmText.value = "";
  confirmReason.value = "";
  confirmCredential.value = "";
  confirmSubmitting.value = false;
  activePlan.value = null;
  clearIdempotentRequestId("governance-confirm");
};

const clearPlanPreview = () => {
  planLoading.value = false;
  planError.value = "";
  planMeta.value = [];
  planDiff.value = "";
  clearConfirmForm();
};

const prepareGovernance = () => {
  abortGov();
  const controller = new AbortController();
  govController = controller;
  const seq = govSeq;
  const rev = viewRevision;

  clearPlanPreview();
  publicationResult.value = null;
  governanceStatusText.value = "";
  governanceStatusKind.value = "";

  return {
    controller,
    seq,
    rev,
    isCurrent: () =>
      isActive &&
      rev === viewRevision &&
      seq === govSeq &&
      !controller.signal.aborted,
  };
};

const highlightCurrentRow = (id) => {
  nextTick(() => {
    const target = rows.value.find((item) => item.proposal_id === id) || null;
    tableRef.value?.setCurrentRow(target);
  });
};

const showRecoveryNotice = () => {
  governanceStatusText.value = "操作尚未完成，请核对恢复计划。";
  governanceStatusKind.value = "error";
  publicationResult.value = { recoveryNotice: true };
};

const handleGovernanceError = (error, { isCurrent }) => {
  if (!isCurrent()) return;
  if (
    error?.status === 409 ||
    ["verification_required", "recovery_required"].includes(error?.code)
  ) {
    clearPlanPreview();
    baselineReady.value = false;
    baselineVersionId.value = "";
    clearReviewForm();
    if (error?.code === "recovery_required") {
      showRecoveryNotice();
      return;
    }
    governanceStatusText.value = `${error?.message || "状态已变化。"} 请重新选择并预览。`;
    governanceStatusKind.value = "error";
    return;
  }
  governanceStatusText.value = error?.message || "治理操作失败。";
  governanceStatusKind.value = "error";
};

const loadProposals = async () => {
  abortList();
  const controller = new AbortController();
  listController = controller;
  const seq = listSeq;
  const rev = viewRevision;

  listLoading.value = true;
  listError.value = "";

  try {
    const result = await listProposals({
      status: statusFilter.value,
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
    rows.value = Array.isArray(result?.proposals) ? result.proposals : [];
    if (viewMode.value === "proposal" && activeProposalId.value) {
      highlightCurrentRow(activeProposalId.value);
    }
  } catch (error) {
    if (
      error?.name === "AbortError" ||
      seq !== listSeq ||
      rev !== viewRevision
    ) {
      return;
    }
    rows.value = [];
    listError.value = error?.message || "无法获取候选规则列表。";
  } finally {
    if (seq === listSeq) {
      listLoading.value = false;
      listController = null;
    }
  }
};

const loadProposal = async (id, { note = "" } = {}) => {
  if (!id) {
    resetProposalSelection();
    return;
  }

  viewMode.value = "proposal";
  publicationsStatus.value = null;
  recoveryPlan.value = null;
  recoveryError.value = "";
  recoveryLoading.value = false;

  const switching = activeProposalId.value !== id;
  if (switching) {
    activeProposal.value = null;
  }
  activeProposalId.value = id;
  baselineReady.value = false;
  baselineVersionId.value = "";
  clearReviewForm();

  const guard = prepareGovernance();
  proposalLoading.value = true;
  proposalError.value = "";
  if (note) {
    governanceStatusText.value = note;
    governanceStatusKind.value = "success";
  }
  highlightCurrentRow(id);

  try {
    const record = await getProposalDetail(id, { signal: guard.controller.signal });
    if (!guard.isCurrent()) return;
    activeProposal.value = record;

    if (record?.status === "pending_review") {
      const baseline = await getCognitionCurrent({ signal: guard.controller.signal });
      if (!guard.isCurrent()) return;
      if (
        baseline?.git_commit === record.base_git_commit &&
        baseline?.content_sha256 === record.base_cognition_hash &&
        baseline?.version_id
      ) {
        baselineReady.value = true;
        baselineVersionId.value = baseline.version_id;
      } else {
        baselineReady.value = false;
        baselineVersionId.value = "";
        governanceStatusText.value = "认知基线已变化，请重新分析关联反馈。";
        governanceStatusKind.value = "info";
      }
    }
  } catch (error) {
    if (error?.name === "AbortError" || !guard.isCurrent()) return;
    proposalError.value = error?.message || "读取候选详情失败。";
  } finally {
    if (guard.seq === govSeq) {
      proposalLoading.value = false;
      govController = null;
    }
  }
};

const handlePreviewPublication = async () => {
  const id = activeProposalId.value;
  if (!id || viewMode.value !== "proposal") return;

  const guard = prepareGovernance();
  planLoading.value = true;
  planError.value = "";

  try {
    const first = await getPublicationPlanPage(id, {
      offset: 0,
      signal: guard.controller.signal,
    });
    if (!guard.isCurrent()) return;

    let diff = first?.diff || "";
    let next = first?.next_offset;
    const digest = first?.plan_digest || "";

    while (next !== null && next !== undefined) {
      const page = await getPublicationPlanPage(id, {
        offset: next,
        digest,
        signal: guard.controller.signal,
      });
      if (!guard.isCurrent()) return;
      diff += page?.diff || "";
      next = page?.next_offset;
    }

    planMeta.value = [
      { label: "当前版本", value: `v${first.current_version_number}` },
      { label: "目标版本", value: `v${first.version_number}` },
      { label: "旧哈希", value: first.previous_sha256, mono: true, copyable: true },
      { label: "新哈希", value: first.content_sha256, mono: true, copyable: true },
      { label: "计划摘要", value: digest, mono: true, copyable: true },
    ];
    planDiff.value = diff;
    activePlan.value = {
      action: "publish",
      id,
      digest,
      phrase: first.confirmation_text,
    };
  } catch (error) {
    if (error?.name === "AbortError" || !guard.isCurrent()) return;
    planError.value = error?.message || "读取发布差异失败。";
  } finally {
    if (guard.seq === govSeq) {
      planLoading.value = false;
      govController = null;
    }
  }
};

const handleOpenRecovery = async () => {
  viewMode.value = "recovery";
  activeProposalId.value = "";
  activeProposal.value = null;
  proposalError.value = "";
  proposalLoading.value = false;
  baselineReady.value = false;
  baselineVersionId.value = "";
  clearReviewForm();
  highlightCurrentRow("");

  const guard = prepareGovernance();
  publicationsStatus.value = null;
  recoveryPlan.value = null;
  recoveryError.value = "";
  recoveryLoading.value = true;

  try {
    const pubStatus = await getPublicationsStatus({ signal: guard.controller.signal });
    if (!guard.isCurrent()) return;
    publicationsStatus.value = pubStatus;

    if (pubStatus?.pending_version_id) {
      return;
    }
    if (pubStatus?.status !== "recovery_required") {
      return;
    }
    if (!pubStatus?.operation_id) {
      return;
    }

    const opId = pubStatus.operation_id;
    const plan = await getRecoveryPlan(opId, { signal: guard.controller.signal });
    if (!guard.isCurrent()) return;
    recoveryPlan.value = plan;

    if (["cancel", "finalize"].includes(plan?.recovery_action)) {
      activePlan.value = {
        action: "recover",
        id: opId,
        digest: plan.recovery_digest,
        phrase: plan.confirmation_text,
      };
    }
  } catch (error) {
    if (error?.name === "AbortError" || !guard.isCurrent()) return;
    recoveryError.value = error?.message || "无法读取发布状态与恢复信息。";
  } finally {
    if (guard.seq === govSeq) {
      recoveryLoading.value = false;
      govController = null;
    }
  }
};

const handlePreviewTransition = async (action) => {
  const id = publicationsStatus.value?.pending_version_id;
  if (!id || !["activate", "withdraw"].includes(action)) return;

  const guard = prepareGovernance();
  planLoading.value = true;
  planError.value = "";

  try {
    const plan = await getVersionTransitionPlan(id, action, {
      signal: guard.controller.signal,
    });
    if (!guard.isCurrent()) return;

    planMeta.value = [
      { label: "目标版本", value: `v${plan.version_number}` },
      { label: "内容摘要", value: plan.content_sha256, mono: true, copyable: true },
      {
        label: "操作",
        value: action === "activate" ? "切换正式认知" : "撤销待生效版本，保留正式认知",
      },
    ];
    activePlan.value = {
      action,
      id,
      digest: plan.plan_digest,
      phrase: plan.confirmation_text,
    };
  } catch (error) {
    if (error?.name === "AbortError" || !guard.isCurrent()) return;
    planError.value = error?.message || "读取操作计划失败。";
  } finally {
    if (guard.seq === govSeq) {
      planLoading.value = false;
      govController = null;
    }
  }
};

const handleReviewSubmit = async () => {
  const id = activeProposalId.value;
  const record = activeProposal.value;
  if (!id || !record || !baselineReady.value || reviewSubmitting.value) return;

  // Read and immediately wipe the governance credential from reactive state.
  const token = reviewCredential.value;
  reviewCredential.value = "";

  const basePayload = {
    decision: reviewDecision.value,
    reason: reviewReason.value.trim(),
    digest: record.proposal_digest,
    baseline_version_id: baselineVersionId.value,
  };
  const requestId = getIdempotentRequestId("governance-review", {
    ...basePayload,
    proposal: id,
  });

  const controller = new AbortController();
  abortGov();
  govController = controller;
  const seq = govSeq;
  const rev = viewRevision;
  const isCurrent = () =>
    isActive &&
    rev === viewRevision &&
    seq === govSeq &&
    activeProposalId.value === id &&
    !controller.signal.aborted;

  reviewSubmitting.value = true;
  governanceStatusText.value = "正在校验治理凭证并提交审核…";
  governanceStatusKind.value = "info";

  try {
    await verifyGovernance(
      { token, action: "review" },
      { signal: controller.signal },
    );
    if (!isCurrent()) return;

    await reviewProposal(
      id,
      { request_id: requestId, ...basePayload },
      { signal: controller.signal },
    );
    if (!isCurrent()) return;

    clearIdempotentRequestId("governance-review");
    const note =
      basePayload.decision === "approve"
        ? "批准成功，等待本人发布。"
        : "候选已拒绝。";
    await Promise.all([loadProposal(id, { note }), loadProposals()]);
  } catch (error) {
    if (error?.name === "AbortError" || !isCurrent()) return;
    handleGovernanceError(error, { isCurrent });
  } finally {
    if (govController === controller) {
      govController = null;
    }
    if (rev === viewRevision) {
      reviewSubmitting.value = false;
    }
  }
};

const handleConfirmSubmit = async () => {
  const plan = activePlan.value;
  if (!plan || confirmSubmitting.value) return;

  // Read and immediately wipe the governance credential from reactive state.
  const token = confirmCredential.value;
  confirmCredential.value = "";

  const text = confirmText.value;
  const reason = confirmReason.value.trim();

  if (text !== plan.phrase) {
    governanceStatusText.value = "请完整输入预览中的确认文本。";
    governanceStatusKind.value = "error";
    return;
  }

  const basePayload = {
    digest: plan.digest,
    reason,
    confirmation_text: text,
  };
  const requestId = getIdempotentRequestId("governance-confirm", {
    ...basePayload,
    action: plan.action,
    id: plan.id,
  });

  const controller = new AbortController();
  abortGov();
  govController = controller;
  const seq = govSeq;
  const rev = viewRevision;
  const isCurrent = () =>
    isActive &&
    rev === viewRevision &&
    seq === govSeq &&
    !controller.signal.aborted;

  confirmSubmitting.value = true;
  governanceStatusText.value = "正在校验治理凭证并执行操作…";
  governanceStatusKind.value = "info";

  try {
    const confirmation = await verifyGovernance(
      {
        token,
        action: plan.action,
        target: plan.id,
        digest: plan.digest,
      },
      { signal: controller.signal },
    );
    if (!isCurrent()) return;

    const receipt = await executeGovernanceAction(
      plan.action,
      plan.id,
      {
        request_id: requestId,
        ...basePayload,
        confirmation_token: confirmation.confirmation_token,
      },
      { signal: controller.signal },
    );
    if (!isCurrent()) return;

    clearIdempotentRequestId("governance-confirm");
    clearConfirmForm();

    if (["recovery_required", "prepared", "ref_updated"].includes(receipt?.state)) {
      showRecoveryNotice();
      return;
    }
    if (receipt?.state === "in_progress") {
      governanceStatusText.value = "此操作已提交，等待结果。请检查发布恢复或版本列表。";
      governanceStatusKind.value = "info";
      return;
    }
    if (receipt?.state === "failed") {
      throw new Error("此操作未完成，请重新预览或检查发布恢复。");
    }

    governanceStatusText.value =
      GOVERNANCE_RECEIPT_MESSAGES[receipt?.state] || "操作完成。";
    governanceStatusKind.value = "success";

    const version = receipt?.result?.version;
    if (version) {
      publicationResult.value = { version };
    }
    if (viewMode.value === "proposal" && activeProposalId.value) {
      await Promise.all([
        loadProposal(activeProposalId.value, {
          note: governanceStatusText.value,
        }),
        loadProposals(),
      ]);
      if (version) {
        publicationResult.value = { version };
      }
    } else {
      await loadProposals();
    }
  } catch (error) {
    if (error?.name === "AbortError" || !isCurrent()) return;
    handleGovernanceError(error, { isCurrent });
  } finally {
    if (govController === controller) {
      govController = null;
    }
    if (rev === viewRevision) {
      confirmSubmitting.value = false;
    }
  }
};

const resetProposalSelection = () => {
  abortGov();
  viewMode.value = "proposal";
  activeProposalId.value = "";
  activeProposal.value = null;
  proposalLoading.value = false;
  proposalError.value = "";
  baselineReady.value = false;
  baselineVersionId.value = "";
  clearReviewForm();
  clearPlanPreview();
  publicationResult.value = null;
  governanceStatusText.value = "";
  governanceStatusKind.value = "";
  highlightCurrentRow("");
};

const handleStatusFilterChange = (val) => {
  statusFilter.value = val || "";
  resetProposalSelection();
  loadProposals();
};

const handleLimitChange = (val) => {
  const parsed = Number(val);
  if (!LIMIT_OPTIONS.includes(parsed)) return;
  listLimit.value = parsed;
  loadProposals();
};

const handleRowSelect = (row) => {
  if (!row?.proposal_id) return;
  if (
    viewMode.value === "proposal" &&
    row.proposal_id === activeProposalId.value &&
    activeProposal.value
  ) {
    return;
  }
  loadProposal(row.proposal_id);
};

const selectProposal = (id) => {
  isActive = true;
  if (!id) return;
  loadProposal(id);
};

const refresh = () => {
  isActive = true;
  const tasks = [loadProposals()];
  if (viewMode.value === "proposal" && activeProposalId.value) {
    tasks.push(loadProposal(activeProposalId.value));
  } else if (viewMode.value === "recovery") {
    tasks.push(handleOpenRecovery());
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
  abortList();
  abortGov();
  listLoading.value = false;
  proposalLoading.value = false;
  recoveryLoading.value = false;
  clearReviewForm();
  clearPlanPreview();
  governanceStatusText.value = "";
  governanceStatusKind.value = "";
};

const reset = () => {
  leave();
  statusFilter.value = "";
  listLimit.value = 20;
  rows.value = [];
  listError.value = "";
  viewMode.value = "proposal";
  activeProposalId.value = "";
  activeProposal.value = null;
  proposalError.value = "";
  baselineReady.value = false;
  baselineVersionId.value = "";
  publicationsStatus.value = null;
  recoveryPlan.value = null;
  recoveryError.value = "";
  publicationResult.value = null;
};

defineExpose({
  selectProposal,
  openRecovery: handleOpenRecovery,
  refresh,
  setActive,
  leave,
  reset,
});

onMounted(() => {
  isActive = true;
  loadProposals();
  if (props.initialProposalId) {
    loadProposal(props.initialProposalId);
  }
});

onBeforeUnmount(() => {
  leave();
});
</script>

<template>
  <div class="mold-split-page" data-testid="evolution-page">
    <!-- Left Column: Filter + Proposals Table -->
    <div class="mold-split-left">
      <section class="mold-card mold-filter-card" aria-label="候选筛选与恢复入口">
        <div class="mold-filter-row">
          <el-select
            :model-value="statusFilter"
            placeholder="全部状态"
            clearable
            class="dc-evo-status-select"
            aria-label="候选状态筛选"
            data-testid="evolution-filter-status"
            @update:model-value="handleStatusFilterChange"
          >
            <el-option label="全部" value="" />
            <el-option
              v-for="opt in PROPOSAL_STATUS_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-select
            :model-value="listLimit"
            class="dc-evo-limit-select"
            aria-label="显示条数"
            data-testid="evolution-filter-limit"
            @update:model-value="handleLimitChange"
          >
            <el-option
              v-for="opt in LIMIT_OPTIONS"
              :key="opt"
              :label="`最近 ${opt} 条`"
              :value="opt"
            />
          </el-select>

          <el-button
            class="dc-evo-recovery-btn"
            :type="viewMode === 'recovery' ? 'primary' : 'default'"
            :plain="viewMode !== 'recovery'"
            data-testid="evolution-recovery-open"
            @click="handleOpenRecovery"
          >
            待生效版本与恢复
          </el-button>
        </div>
      </section>

      <section class="mold-card mold-table-card" aria-label="候选规则列表">
        <div class="mold-card-toolbar">
          <div class="dc-evo-toolbar-left">
            <h2 class="mold-card-title">候选规则</h2>
            <span class="mold-hint-pill mold-tabular" data-testid="evolution-count-badge">
              {{ rows.length }} 条可见
            </span>
          </div>

          <el-tooltip content="刷新列表" placement="top" :show-after="300">
            <button
              type="button"
              class="mold-action-icon is-view"
              aria-label="刷新列表"
              :disabled="listLoading"
              data-testid="evolution-refresh-btn"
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
          row-key="proposal_id"
          :loading="listLoading"
          :error="listError"
          error-title="候选规则加载失败"
          empty-test-id="evolution-list-empty"
          error-test-id="evolution-list-error"
          :show-pagination="false"
          :action-width="56"
          highlight-current-row
          :empty-text="statusFilter ? '该状态下暂无候选规则。' : '暂无候选规则。'"
          empty-subtext="在反馈管理中发起分析生成候选规则后，记录会展示在这里。"
          @row-click="handleRowSelect"
          @retry="loadProposals"
        >
          <template #cell-status="{ row }">
            <span
              class="mold-pill"
              :class="`is-${statusTone(row.status)}`"
              data-testid="evolution-row-status"
            >
              <span class="mold-pill-dot" />
              {{ statusLabel(row.status) }}
            </span>
          </template>

          <template #cell-effective_status="{ row }">
            <span
              class="mold-pill"
              :class="`is-${effectiveStatusTone(row)}`"
            >
              <span class="mold-pill-dot" />
              {{ effectiveStatusLabel(row) }}
            </span>
          </template>

          <template #cell-created_at="{ row }">
            <span class="mold-tabular dc-evo-row-time">
              {{ formatBeijingTime(row.created_at) }}
            </span>
          </template>

          <template #action="{ row }">
            <el-tooltip content="查看候选详情" placement="top" :show-after="300">
              <button
                type="button"
                class="mold-action-icon is-view"
                aria-label="查看候选详情"
                @click.stop="handleRowSelect(row)"
              >
                <el-icon :size="15"><View /></el-icon>
              </button>
            </el-tooltip>
          </template>
        </MoldTable>
      </section>
    </div>

    <!-- Right Column: Proposal Detail, Audit Trail, Review & Confirm Forms -->
    <div class="mold-split-right">
      <EvolutionDetailPane
        v-model:review-decision="reviewDecision"
        v-model:review-reason="reviewReason"
        v-model:review-credential="reviewCredential"
        v-model:confirm-text="confirmText"
        v-model:confirm-reason="confirmReason"
        v-model:confirm-credential="confirmCredential"
        :view-mode="viewMode"
        :proposal-id="activeProposalId"
        :proposal="activeProposal"
        :proposal-loading="proposalLoading"
        :proposal-error="proposalError"
        :baseline-ready="baselineReady"
        :recovery-loading="recoveryLoading"
        :recovery-error="recoveryError"
        :publications-status="publicationsStatus"
        :recovery-plan="recoveryPlan"
        :plan-loading="planLoading"
        :plan-error="planError"
        :plan-meta="planMeta"
        :plan-diff="planDiff"
        :active-plan="activePlan"
        :governance-status-text="governanceStatusText"
        :governance-status-kind="governanceStatusKind"
        :publication-result="publicationResult"
        :review-submitting="reviewSubmitting"
        :confirm-submitting="confirmSubmitting"
        @retry-proposal="loadProposal(activeProposalId)"
        @preview-publication="handlePreviewPublication"
        @open-recovery="handleOpenRecovery"
        @preview-transition="handlePreviewTransition"
        @submit-review="handleReviewSubmit"
        @submit-confirm="handleConfirmSubmit"
      />
    </div>
  </div>
</template>

<style scoped>
.mold-split-page {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(450px, 43%) minmax(0, 57%);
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

.dc-evo-status-select {
  width: 122px;
}

.dc-evo-limit-select {
  width: 112px;
}

.dc-evo-recovery-btn {
  margin-left: auto;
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

.dc-evo-toolbar-left {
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

.dc-evo-row-time {
  font-size: 12px;
  color: var(--mold-text-secondary);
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
    min-height: 520px;
  }

  .dc-evo-recovery-btn {
    margin-left: 0;
  }
}
</style>
