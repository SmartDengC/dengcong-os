<script setup>
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import ConclusionContent from "@/components/ConclusionContent.vue";
import SpeakButton from "@/components/SpeakButton.vue";
import {
  clearIdempotentRequestId,
  getIdempotentRequestId,
  submitDecisionFeedback,
} from "@/utils/api";
import {
  confidenceLabel,
  formatBeijingTime,
  modeLabel,
  modeTone,
  safeExternalUrl,
  shortId,
  sourceLabel,
  statusLabel,
  statusTone,
  todayBeijingDate,
  webSearchNote,
} from "@/utils/format";

const props = defineProps({
  runId: { type: String, default: "" },
  detail: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: "" },
  submittedFeedback: { type: Object, default: null },
});

const emit = defineEmits(["retry", "refresh", "feedback-submitted"]);

const expandedSections = ref(["rationale", "risks"]);
const expandedMeta = ref([]);
const expandedSources = ref([]);

const formRef = ref(null);
const draftsByRun = new Map();

const feedbackForm = reactive({
  title: "",
  feedback: "",
  occurred_on: todayBeijingDate(),
  confirmed: false,
});

const feedbackState = reactive({
  submitting: false,
  statusText: "",
  statusType: "", // "" | "info" | "success" | "error"
  errorMessage: "",
  receipt: null,
});

const syncDraftForRun = (nextRunId, prevRunId) => {
  if (prevRunId) {
    draftsByRun.set(prevRunId, {
      title: feedbackForm.title,
      feedback: feedbackForm.feedback,
      occurred_on: feedbackForm.occurred_on,
      confirmed: feedbackForm.confirmed,
      statusText: feedbackState.statusText,
      statusType: feedbackState.statusType,
      errorMessage: feedbackState.errorMessage,
      receipt: feedbackState.receipt,
    });
  }

  const saved = nextRunId ? draftsByRun.get(nextRunId) : null;
  if (saved) {
    feedbackForm.title = saved.title;
    feedbackForm.feedback = saved.feedback;
    feedbackForm.occurred_on = saved.occurred_on || todayBeijingDate();
    feedbackForm.confirmed = saved.confirmed;
    feedbackState.statusText = saved.statusText;
    feedbackState.statusType = saved.statusType;
    feedbackState.errorMessage = saved.errorMessage;
    feedbackState.receipt = saved.receipt || props.submittedFeedback || null;
  } else {
    feedbackForm.title = "";
    feedbackForm.feedback = "";
    feedbackForm.occurred_on = todayBeijingDate();
    feedbackForm.confirmed = false;
    feedbackState.statusText = props.submittedFeedback ? "反馈已提交，等待审核。" : "";
    feedbackState.statusType = props.submittedFeedback ? "success" : "";
    feedbackState.errorMessage = "";
    feedbackState.receipt = props.submittedFeedback || null;
  }
  feedbackState.submitting = false;
};

watch(
  () => props.runId,
  (nextId, prevId) => {
    syncDraftForRun(nextId, prevId);
    expandedSections.value = ["rationale", "risks"];
    expandedMeta.value = [];
    expandedSources.value = [];
  },
  { immediate: true },
);

watch(
  () => props.submittedFeedback,
  (val) => {
    if (val && !feedbackState.receipt) {
      feedbackState.receipt = val;
      feedbackState.statusText = "反馈已提交，等待审核。";
      feedbackState.statusType = "success";
    }
  },
);

const judgment = computed(() => props.detail?.judgment || null);
const inputs = computed(() => props.detail?.inputs || {});
const sourceEntries = computed(() => {
  const sources = props.detail?.sources;
  if (!sources || typeof sources !== "object") return [];
  return Object.entries(sources).map(([key, value]) => ({
    key,
    label: sourceLabel(key),
    status: value?.status || "unknown",
    items: Array.isArray(value?.items) ? value.items : [],
    note: key === "web_search" ? webSearchNote(value) : "",
  }));
});

const judgmentPoints = computed(() => {
  const j = judgment.value;
  if (!j) return [];
  const defs = [
    { key: "rationale", label: "理由" },
    { key: "risks", label: "风险" },
    { key: "alternatives", label: "备选方案" },
    { key: "uncertainties", label: "不确定性" },
  ];
  return defs
    .filter((d) => Array.isArray(j[d.key]) && j[d.key].length > 0)
    .map((d) => ({ ...d, items: j[d.key] }));
});

const totalEvidenceCount = computed(() =>
  sourceEntries.value.reduce((acc, entry) => acc + entry.items.length, 0),
);

const cleanForSpeech = (text) =>
  String(text || "")
    .replace(/```[\s\S]*?```/g, "")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .trim();

const fullSpeakText = computed(() => {
  const parts = [];
  if (inputs.value.question) {
    parts.push(`原始问题：${cleanForSpeech(inputs.value.question)}`);
  }
  if (judgment.value?.conclusion) {
    parts.push(`结论：${cleanForSpeech(judgment.value.conclusion)}`);
  }
  for (const section of judgmentPoints.value) {
    if (section.items.length) {
      parts.push(`${section.label}：${section.items.map(cleanForSpeech).join("；")}`);
    }
  }
  return parts.join("\n\n");
});

const sectionSpeakText = (section) =>
  (section?.items || []).map(cleanForSpeech).filter(Boolean).join("\n\n");

const feedbackStatusPill = computed(() => {
  if (feedbackState.submitting) {
    return { text: "提交中", tone: "primary" };
  }
  if (feedbackState.receipt) {
    const code = feedbackState.receipt.status || "pending_review";
    return {
      text: `${statusLabel(code)} (${code})`,
      tone: statusTone(code),
    };
  }
  if (feedbackState.statusType === "error") {
    return { text: "提交失败 · 已保留输入", tone: "danger" };
  }
  return { text: "待填写反馈", tone: "neutral" };
});

const copyText = async (text, label) => {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(String(text));
    ElMessage.success(`已复制${label}`);
  } catch {
    ElMessage.warning("浏览器未允许写入剪贴板");
  }
};

const handleSubmitFeedback = async () => {
  if (!props.runId || feedbackState.submitting) return;

  const title = feedbackForm.title.trim();
  const feedback = feedbackForm.feedback.trim();
  const occurredOn = String(feedbackForm.occurred_on || "").trim();

  if (!title) {
    feedbackState.statusType = "error";
    feedbackState.errorMessage = "请填写反馈标题。";
    feedbackState.statusText = feedbackState.errorMessage;
    return;
  }
  if (!feedback) {
    feedbackState.statusType = "error";
    feedbackState.errorMessage = "请填写反馈正文。";
    feedbackState.statusText = feedbackState.errorMessage;
    return;
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(occurredOn)) {
    feedbackState.statusType = "error";
    feedbackState.errorMessage = "请选择有效的发生日期（YYYY-MM-DD）。";
    feedbackState.statusText = feedbackState.errorMessage;
    return;
  }
  if (!feedbackForm.confirmed) {
    feedbackState.statusType = "error";
    feedbackState.errorMessage = "请先勾选确认框，确认提交进入待审核队列。";
    feedbackState.statusText = feedbackState.errorMessage;
    return;
  }

  const basePayload = {
    title,
    feedback,
    occurred_on: occurredOn,
    confirmed: true,
    run_id: props.runId,
  };
  const requestId = getIdempotentRequestId(`feedback:${props.runId}`, basePayload);
  const payload = { ...basePayload, request_id: requestId };

  feedbackState.submitting = true;
  feedbackState.errorMessage = "";
  feedbackState.statusType = "info";
  feedbackState.statusText = "正在提交反馈…";

  try {
    const result = await submitDecisionFeedback(payload);
    feedbackState.receipt = result;
    feedbackState.statusType = "success";
    feedbackState.statusText = "反馈已提交，等待审核。";
    feedbackState.errorMessage = "";
    emit("feedback-submitted", { runId: props.runId, feedback: result });
    ElMessage.success("反馈已提交，状态：待审核 (pending_review)");
  } catch (error) {
    const text =
      error?.code === "forbidden"
        ? "当前无法提交反馈。请检查系统运维中的反馈与认知进化开关。"
        : error?.message || "反馈提交失败，请重试。";
    feedbackState.statusType = "error";
    feedbackState.errorMessage = text;
    feedbackState.statusText = text;
    // Keep all user inputs AND idempotent request_id intact for direct retry.
  } finally {
    feedbackState.submitting = false;
  }
};

const handleNewFeedbackDraft = () => {
  if (props.runId) {
    clearIdempotentRequestId(`feedback:${props.runId}`);
  }
  feedbackForm.title = "";
  feedbackForm.feedback = "";
  feedbackForm.occurred_on = todayBeijingDate();
  feedbackForm.confirmed = false;
  feedbackState.receipt = null;
  feedbackState.statusText = "";
  feedbackState.statusType = "";
  feedbackState.errorMessage = "";
};

const openFeedbackInWorkbench = () => {
  const id = feedbackState.receipt?.id;
  if (!id) return;
  window.location.assign(`/?view=feedback&id=${encodeURIComponent(id)}`);
};

const evidenceItemHeading = (item) => {
  const sourceTitle =
    item?.source?.heading || item?.source?.filename || item?.source?.title || item?.kind || "";
  return [item?.id, sourceTitle].filter(Boolean).join(" · ");
};
</script>

<template>
  <section class="mold-card dc-detail-pane" data-testid="history-detail-pane">
    <!-- Pane Header -->
    <header class="dc-detail-header">
      <div class="flex items-center gap-2.5 min-w-0 flex-wrap">
        <h2 class="dc-detail-title">运行详情</h2>
        <span
          v-if="detail"
          class="mold-pill"
          :class="`is-${modeTone(detail.mode)}`"
          data-testid="detail-mode-badge"
        >
          <span class="mold-pill-dot" />
          {{ detail.mode === "twin" ? "数字分身 · 模拟，非本人实际决定" : "辅助决策 · 辅助分析" }}
        </span>
      </div>

      <div v-if="runId" class="flex items-center gap-1.5 shrink-0">
        <SpeakButton
          v-if="fullSpeakText"
          :text="fullSpeakText"
          label="全文"
          :source-key="`run:${runId}:full`"
          show-text
          button-text="朗读全文"
        />
        <span class="mold-code-cell mold-tabular" :title="runId" data-testid="detail-run-id">
          {{ shortId(runId, 12) }}
        </span>
        <el-tooltip content="复制完整运行 ID" placement="top" :show-after="300">
          <button
            type="button"
            class="mold-action-icon is-edit"
            aria-label="复制完整运行 ID"
            @click="copyText(runId, '运行 ID')"
          >
            <el-icon :size="15"><DocumentCopy /></el-icon>
          </button>
        </el-tooltip>
        <el-tooltip content="重新读取详情" placement="top" :show-after="300">
          <button
            type="button"
            class="mold-action-icon is-view"
            aria-label="重新读取详情"
            :disabled="loading"
            @click="emit('refresh')"
          >
            <el-icon :size="15"><Refresh /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </header>

    <!-- Scrollable Body -->
    <div class="dc-detail-body">
      <!-- Loading -->
      <div v-if="loading" class="dc-detail-state" data-testid="detail-loading">
        <el-skeleton :rows="6" animated />
      </div>

      <!-- Error -->
      <div v-else-if="error" class="dc-detail-state is-center" data-testid="detail-error">
        <el-icon :size="32" class="text-[var(--mold-danger)] mb-2"><WarningFilled /></el-icon>
        <div class="text-14px font-600 text-[var(--mold-danger)] mb-1">运行详情加载失败</div>
        <div class="text-12.5px text-[var(--mold-text-secondary)] mb-3 max-w-360px">
          {{ error }}
        </div>
        <el-button size="small" type="primary" plain @click="emit('retry')">
          <el-icon class="mr-1"><RefreshRight /></el-icon>
          重试加载
        </el-button>
      </div>

      <!-- Empty selection -->
      <div v-else-if="!detail" class="dc-detail-state is-center" data-testid="detail-empty">
        <el-icon :size="34" class="text-[var(--mold-text-muted)] mb-2"><Memo /></el-icon>
        <div class="text-13.5px font-500 text-[var(--mold-text-secondary)]">
          选择左侧一条决策运行查看完整内容
        </div>
        <div class="text-12px text-[var(--mold-text-muted)] mt-1">
          支持查阅结论、理由、风险、证据快照并独立提交本人反馈
        </div>
      </div>

      <!-- Loaded Detail Content -->
      <div v-else class="dc-detail-sections">
        <!-- Quick Meta Strip -->
        <div class="dc-meta-strip">
          <div class="dc-meta-chip">
            <span class="dc-meta-chip-label">创建时间</span>
            <span class="dc-meta-chip-value mold-tabular" data-testid="detail-created-at">
              {{ formatBeijingTime(detail.created_at) }}
            </span>
          </div>
          <div class="dc-meta-chip">
            <span class="dc-meta-chip-label">置信度</span>
            <span class="dc-meta-chip-value">{{ confidenceLabel(judgment?.confidence) }}</span>
          </div>
          <div class="dc-meta-chip">
            <span class="dc-meta-chip-label">保存状态</span>
            <span class="dc-meta-chip-value text-[var(--mold-success)]">已保存</span>
          </div>
          <div class="dc-meta-chip">
            <span class="dc-meta-chip-label">证据条数</span>
            <span class="dc-meta-chip-value mold-tabular">{{ totalEvidenceCount }} 条</span>
          </div>
        </div>

        <!-- Question & Context -->
        <div v-if="inputs.question" class="dc-block" data-testid="detail-question-section">
          <div class="dc-block-head">
            <span class="dc-block-title">原始问题与上下文</span>
            <div class="flex items-center gap-1.5 flex-wrap">
              <span
                v-if="inputs.include_knowledge !== undefined"
                class="mold-pill"
                :class="inputs.include_knowledge ? 'is-primary' : 'is-neutral'"
              >
                {{ inputs.include_knowledge ? "含知识库检索" : "未检索知识库" }}
              </span>
              <SpeakButton
                :text="cleanForSpeech(inputs.question)"
                label="原始问题"
                :source-key="`run:${runId}:question`"
              />
            </div>
          </div>
          <p class="dc-question-text">{{ inputs.question }}</p>
          <div v-if="Array.isArray(inputs.keywords) && inputs.keywords.length" class="dc-keyword-row">
            <span class="text-12px text-[var(--mold-text-muted)]">关键词：</span>
            <el-tag
              v-for="(kw, idx) in inputs.keywords"
              :key="idx"
              size="small"
              effect="plain"
              type="info"
            >
              {{ kw }}
            </el-tag>
          </div>
        </div>

        <!-- Conclusion -->
        <div v-if="judgment?.conclusion" class="dc-block is-highlight" data-testid="detail-conclusion">
          <div class="dc-block-head">
            <span class="dc-block-title">结论</span>
            <div class="flex items-center gap-1.5">
              <span class="text-12px text-[var(--mold-text-muted)]">
                {{ modeLabel(detail.mode) }}
              </span>
              <SpeakButton
                :text="cleanForSpeech(judgment.conclusion)"
                label="结论"
                :source-key="`run:${runId}:conclusion`"
              />
            </div>
          </div>
          <ConclusionContent :text="judgment.conclusion" />
        </div>

        <!-- Rationale, Risks, Alternatives, Uncertainties -->
        <div v-if="judgmentPoints.length" class="dc-block" data-testid="detail-points">
          <el-collapse v-model="expandedSections" class="dc-collapse">
            <el-collapse-item
              v-for="section in judgmentPoints"
              :key="section.key"
              :name="section.key"
              :data-testid="`detail-section-${section.key}`"
            >
              <template #title>
                <div class="flex items-center justify-between gap-2 w-full pr-2">
                  <div class="flex items-center gap-2 min-w-0">
                    <span class="font-600 text-13.5px text-[var(--mold-text)]">{{ section.label }}</span>
                    <span class="dc-count-badge mold-tabular">{{ section.items.length }}</span>
                  </div>
                  <SpeakButton
                    :text="sectionSpeakText(section)"
                    :label="section.label"
                    :source-key="`run:${runId}:${section.key}`"
                  />
                </div>
              </template>
              <ul class="dc-point-list">
                <li v-for="(point, pIdx) in section.items" :key="pIdx" class="dc-point-item">
                  <ConclusionContent :text="point" />
                </li>
              </ul>
            </el-collapse-item>
          </el-collapse>
        </div>

        <!-- Evidence Sources -->
        <div v-if="sourceEntries.length" class="dc-block" data-testid="detail-evidence">
          <el-collapse v-model="expandedSources" class="dc-collapse">
            <el-collapse-item name="evidence">
              <template #title>
                <div class="flex items-center gap-2">
                  <span class="font-600 text-13.5px text-[var(--mold-text)]">证据来源</span>
                  <span class="dc-count-badge mold-tabular">{{ totalEvidenceCount }} 条</span>
                </div>
              </template>

              <div class="dc-source-list">
                <div v-for="source in sourceEntries" :key="source.key" class="dc-source-group">
                  <div class="dc-source-head">
                    <div class="flex items-center gap-2">
                      <strong class="text-13px text-[var(--mold-text)]">{{ source.label }}</strong>
                      <span class="text-12px text-[var(--mold-text-muted)] mold-tabular">
                        {{ source.items.length }} 条
                      </span>
                    </div>
                    <span class="mold-pill" :class="`is-${statusTone(source.status)}`">
                      <span class="mold-pill-dot" />
                      {{ statusLabel(source.status) }}
                    </span>
                  </div>

                  <p v-if="source.note" class="text-12px text-[var(--mold-text-muted)] mt-1.5 mb-0">
                    {{ source.note }}
                  </p>

                  <div v-if="source.items.length" class="dc-evidence-items">
                    <details
                      v-for="item in source.items"
                      :key="item.id"
                      class="dc-evidence-item"
                    >
                      <summary class="dc-evidence-summary">
                        {{ evidenceItemHeading(item) }}
                      </summary>
                      <div class="dc-evidence-text">
                        {{ item.text }}{{ item.truncated ? "\n（文本已截断）" : "" }}
                      </div>
                      <a
                        v-if="source.key === 'web_search' && safeExternalUrl(item.source?.url)"
                        :href="safeExternalUrl(item.source?.url)"
                        target="_blank"
                        rel="noopener noreferrer"
                        class="dc-ext-link"
                      >
                        打开来源网页
                      </a>
                    </details>
                  </div>
                </div>
              </div>
            </el-collapse-item>
          </el-collapse>
        </div>

        <!-- Run Metadata -->
        <div class="dc-block" data-testid="detail-metadata">
          <el-collapse v-model="expandedMeta" class="dc-collapse">
            <el-collapse-item name="metadata">
              <template #title>
                <span class="font-600 text-13.5px text-[var(--mold-text)]">运行信息与元数据</span>
              </template>
              <el-descriptions :column="1" border size="small" class="dc-desc">
                <el-descriptions-item label="运行 ID">
                  <span class="font-mono text-12px break-all">{{ detail.run_id }}</span>
                </el-descriptions-item>
                <el-descriptions-item label="创建时间">
                  <span class="mold-tabular">{{ formatBeijingTime(detail.created_at) }}</span>
                </el-descriptions-item>
                <el-descriptions-item label="决策模式">
                  {{ modeLabel(detail.mode) }}（{{ detail.is_simulation ? "模拟" : "分析" }}）
                </el-descriptions-item>
                <el-descriptions-item label="置信度">
                  {{ confidenceLabel(judgment?.confidence) }}
                </el-descriptions-item>
                <el-descriptions-item
                  v-if="detail.sources?.cognition?.version?.version_id"
                  label="使用版本"
                >
                  <span class="font-mono text-12px">
                    {{ detail.sources.cognition.version.version_id }}
                  </span>
                </el-descriptions-item>
                <el-descriptions-item v-if="detail.cognition_git_commit" label="认知提交">
                  <span class="font-mono text-12px">{{ detail.cognition_git_commit }}</span>
                </el-descriptions-item>
                <el-descriptions-item
                  v-if="detail.sources?.cognition?.version?.content_sha256 || detail.cognition_hash"
                  label="认知哈希"
                >
                  <span class="font-mono text-12px break-all">
                    {{ detail.sources?.cognition?.version?.content_sha256 || detail.cognition_hash }}
                  </span>
                </el-descriptions-item>
              </el-descriptions>
            </el-collapse-item>
          </el-collapse>
        </div>

        <!-- Independent Feedback Section -->
        <div class="dc-block dc-feedback-card" data-testid="detail-feedback-section">
          <div class="dc-block-head">
            <div class="flex items-center gap-2 flex-wrap">
              <span class="dc-block-title">提交本人反馈</span>
              <span
                class="mold-pill"
                :class="`is-${feedbackStatusPill.tone}`"
                data-testid="feedback-status-pill"
              >
                <span class="mold-pill-dot" />
                {{ feedbackStatusPill.text }}
              </span>
            </div>
            <span class="text-12px text-[var(--mold-text-muted)]">
              仅记录为待审核证据，不自动修改正式认知
            </span>
          </div>

          <!-- Submitted Receipt -->
          <div
            v-if="feedbackState.receipt"
            class="dc-receipt-box"
            data-testid="feedback-receipt"
          >
            <div class="flex items-center justify-between gap-2 flex-wrap mb-2">
              <div class="flex items-center gap-2">
                <el-icon class="text-[var(--mold-success)]"><CircleCheckFilled /></el-icon>
                <strong class="text-13.5px text-[var(--mold-text)]">
                  {{ feedbackState.statusText || "反馈已提交，等待审核。" }}
                </strong>
              </div>
              <span class="mold-pill is-warning">
                <span class="mold-pill-dot" />
                {{ statusLabel(feedbackState.receipt.status) }} · {{ feedbackState.receipt.status }}
              </span>
            </div>

            <div class="dc-receipt-meta">
              <div class="dc-receipt-full">
                <span>反馈 ID：</span>
                <code class="font-mono text-12px break-all">{{ feedbackState.receipt.id }}</code>
              </div>
              <div class="dc-receipt-full">
                <span>标题：</span>
                <span>{{ feedbackState.receipt.title }}</span>
              </div>
              <div>
                <span>发生日期：</span>
                <span class="mold-tabular">{{ feedbackState.receipt.occurred_on }}</span>
              </div>
              <div v-if="feedbackState.receipt.created_at">
                <span>提交时间：</span>
                <span class="mold-tabular">
                  {{ formatBeijingTime(feedbackState.receipt.created_at) }}
                </span>
              </div>
            </div>

            <div class="flex items-center gap-2 mt-3 flex-wrap">
              <el-button
                size="small"
                type="primary"
                plain
                data-testid="open-feedback-btn"
                @click="openFeedbackInWorkbench"
              >
                查看这条反馈
              </el-button>
              <el-button size="small" @click="handleNewFeedbackDraft">
                补充新反馈
              </el-button>
            </div>
          </div>

          <!-- Feedback Form -->
          <form
            ref="formRef"
            class="dc-feedback-form"
            data-testid="feedback-form"
            @submit.prevent="handleSubmitFeedback"
          >
            <div class="dc-form-grid">
              <div class="dc-field">
                <label class="dc-label" for="dc-fb-title">标题</label>
                <el-input
                  id="dc-fb-title"
                  v-model="feedbackForm.title"
                  name="title"
                  maxlength="250"
                  placeholder="简短概括你的实际选择"
                  :disabled="feedbackState.submitting"
                  clearable
                />
              </div>

              <div class="dc-field">
                <label class="dc-label" for="dc-fb-date">发生日期</label>
                <el-date-picker
                  id="dc-fb-date"
                  v-model="feedbackForm.occurred_on"
                  name="occurred_on"
                  type="date"
                  value-format="YYYY-MM-DD"
                  format="YYYY-MM-DD"
                  placeholder="选择发生日期"
                  :clearable="false"
                  :disabled="feedbackState.submitting"
                  class="w-full"
                />
              </div>
            </div>

            <div class="dc-field">
              <label class="dc-label" for="dc-fb-body">反馈正文</label>
              <el-input
                id="dc-fb-body"
                v-model="feedbackForm.feedback"
                name="feedback"
                type="textarea"
                :rows="4"
                maxlength="2000"
                show-word-limit
                placeholder="你最后怎么选？实际结果怎样？"
                :disabled="feedbackState.submitting"
              />
            </div>

            <div class="dc-confirm-row">
              <el-checkbox
                v-model="feedbackForm.confirmed"
                name="confirmed"
                :disabled="feedbackState.submitting"
                data-testid="feedback-confirm-checkbox"
              >
                我确认提交这段反馈，进入待审核队列
              </el-checkbox>
            </div>

            <div class="flex items-center justify-between gap-3 flex-wrap">
              <el-button
                type="primary"
                native-type="submit"
                :loading="feedbackState.submitting"
                data-testid="feedback-submit-btn"
              >
                <el-icon v-if="!feedbackState.submitting" class="mr-1"><Promotion /></el-icon>
                {{ feedbackState.submitting ? "正在提交反馈…" : "提交反馈" }}
              </el-button>

              <p
                v-if="feedbackState.statusText && !feedbackState.receipt"
                role="status"
                class="dc-form-status"
                :class="`is-${feedbackState.statusType || 'info'}`"
                data-testid="feedback-status-message"
              >
                {{ feedbackState.statusText }}
              </p>
            </div>
          </form>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dc-detail-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.dc-detail-header {
  flex-shrink: 0;
  padding: 14px 18px;
  border-bottom: 1px solid var(--mold-border);
  background: var(--mold-surface);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.dc-detail-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-detail-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 18px 22px;
}

.dc-detail-state {
  padding: 20px 8px;
}

.dc-detail-state.is-center {
  min-height: 280px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
}

.dc-detail-sections {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dc-meta-strip {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 10px;
}

.dc-meta-chip {
  padding: 10px 12px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  border: 1px solid var(--mold-border);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.dc-meta-chip-label {
  font-size: 11.5px;
  color: var(--mold-text-muted);
}

.dc-meta-chip-value {
  font-size: 13px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-block {
  padding: 14px 16px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  border: 1px solid var(--mold-border);
}

.dc-block.is-highlight {
  background: linear-gradient(180deg, var(--mold-surface-subtle) 0%, var(--mold-surface) 100%);
  border-color: var(--mold-primary-border);
}

.dc-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.dc-block-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-question-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--mold-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.dc-keyword-row {
  margin-top: 10px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dc-collapse {
  border: none;
  --el-collapse-header-height: 40px;
  --el-collapse-border-color: var(--mold-border);
}

.dc-collapse :deep(.el-collapse-item__header) {
  background: transparent;
  padding: 0;
}

.dc-collapse :deep(.el-collapse-item__wrap) {
  background: transparent;
  border-bottom: none;
}

.dc-collapse :deep(.el-collapse-item__content) {
  padding: 6px 0 8px;
}

.dc-count-badge {
  font-size: 11.5px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.dc-point-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-point-item {
  font-size: 13.5px;
  line-height: 1.65;
}

.dc-source-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.dc-source-group {
  padding: 10px 12px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  border: 1px solid var(--mold-border);
}

.dc-source-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dc-evidence-items {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-evidence-item {
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface);
  padding: 7px 10px;
}

.dc-evidence-summary {
  cursor: pointer;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--mold-text);
  list-style-position: inside;
}

.dc-evidence-text {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--mold-border);
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--mold-text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}

.dc-ext-link {
  display: inline-block;
  margin-top: 6px;
  font-size: 12px;
  color: var(--mold-primary);
  text-decoration: underline;
}

.dc-feedback-card {
  background: var(--mold-surface-subtle);
}

.dc-receipt-box {
  margin-bottom: 14px;
  padding: 12px 14px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  border: 1px solid #a7f3d0;
}

.dc-receipt-meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 14px;
  font-size: 12.5px;
  color: var(--mold-text-secondary);
}

.dc-receipt-full {
  grid-column: 1 / -1;
}

.dc-feedback-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.dc-form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 168px;
  gap: 12px;
}

.dc-field :deep(.el-date-editor.el-input),
.dc-field :deep(.el-date-editor.el-input__wrapper) {
  width: 100%;
}

@media (max-width: 720px) {
  .dc-form-grid {
    grid-template-columns: 1fr;
  }
}

.dc-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.dc-label {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--mold-text-secondary);
}

.dc-confirm-row {
  padding: 8px 12px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface);
  border: 1px solid var(--mold-border);
}

.dc-form-status {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
}

.dc-form-status.is-error {
  color: var(--mold-danger);
}

.dc-form-status.is-success {
  color: var(--mold-success);
}

.dc-form-status.is-info {
  color: var(--mold-text-secondary);
}
</style>
