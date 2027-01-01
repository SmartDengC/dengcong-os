<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

const props = defineProps({
  text: { type: String, default: "" },
  label: { type: String, default: "朗读" },
  sourceKey: { type: String, required: true },
  showText: { type: Boolean, default: false },
  buttonText: { type: String, default: "朗读" },
});

const status = ref("idle");

const isActive = computed(() =>
  ["loading", "playing", "paused", "needs_play"].includes(status.value),
);

const isLoading = computed(() => status.value === "loading");

const tooltipText = computed(() => {
  if (isLoading.value) return `正在生成${props.label}音频，点击取消`;
  if (isActive.value) return `停止朗读${props.label}`;
  return `朗读${props.label}（MiMo TTS，文本将发送至小米）`;
});

const syncFromState = (detail) => {
  if (
    detail &&
    detail.sourceKey === props.sourceKey &&
    ["loading", "playing", "paused", "needs_play"].includes(detail.status)
  ) {
    status.value = detail.status;
  } else {
    status.value = "idle";
  }
};

const handleStateEvent = (event) => {
  syncFromState(event?.detail);
};

const handleClick = (event) => {
  event.preventDefault();
  event.stopPropagation();
  const content = String(props.text || "").trim();
  if (!content) return;
  document.dispatchEvent(
    new CustomEvent("dengcong:speak", {
      detail: {
        text: content,
        label: props.label,
        sourceKey: props.sourceKey,
        toggle: true,
      },
    }),
  );
};

onMounted(() => {
  document.addEventListener("dengcong:read-aloud-state", handleStateEvent);
  if (window.dengcongReadAloud?.getState) {
    syncFromState(window.dengcongReadAloud.getState());
  }
});

onBeforeUnmount(() => {
  document.removeEventListener("dengcong:read-aloud-state", handleStateEvent);
});
</script>

<template>
  <el-tooltip v-if="text" :content="tooltipText" placement="top" :show-after="300">
    <button
      type="button"
      class="dc-vue-speak-btn"
      :class="{
        'is-active': isActive,
        'is-loading': isLoading,
        'is-labeled': showText,
      }"
      :aria-label="isActive ? `停止朗读${label}` : `朗读${label}`"
      :aria-pressed="isActive ? 'true' : 'false'"
      :data-testid="`speak-btn-${sourceKey}`"
      @pointerdown.stop
      @click.stop="handleClick"
    >
      <svg
        v-if="!isActive"
        viewBox="0 0 24 24"
        aria-hidden="true"
        class="dc-vue-speak-icon"
      >
        <path d="M11 5L6 9H2v6h4l5 4V5z" />
        <path d="M15.54 8.46a5 5 0 0 1 0 7.07" />
        <path d="M19.07 4.93a10 10 0 0 1 0 14.14" />
      </svg>
      <svg
        v-else
        viewBox="0 0 24 24"
        aria-hidden="true"
        class="dc-vue-speak-icon"
      >
        <rect class="is-fill" x="6" y="6" width="12" height="12" rx="2" />
      </svg>
      <span v-if="showText">{{ isActive ? "停止" : buttonText }}</span>
    </button>
  </el-tooltip>
</template>

<style scoped>
.dc-vue-speak-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 0;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--mold-text-secondary);
  cursor: pointer;
  flex-shrink: 0;
  transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}

.dc-vue-speak-btn:hover {
  background: var(--mold-surface-hover);
  color: var(--mold-primary);
}

.dc-vue-speak-btn.is-active {
  background: var(--mold-primary-soft, #eef3ff);
  border-color: var(--mold-primary-border, #bfd3ff);
  color: var(--mold-primary);
}

.dc-vue-speak-btn.is-loading {
  animation: dc-vue-speak-pulse 1.1s ease-in-out infinite;
}

.dc-vue-speak-btn.is-labeled {
  width: auto;
  height: 28px;
  gap: 5px;
  padding: 0 9px;
  font-size: 12px;
  font-weight: 500;
  border-color: var(--mold-border);
  background: var(--mold-surface-subtle);
}

.dc-vue-speak-btn.is-labeled.is-active {
  border-color: var(--mold-primary-border, #bfd3ff);
  background: var(--mold-primary-soft, #eef3ff);
  color: var(--mold-primary);
}

.dc-vue-speak-icon {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.dc-vue-speak-icon .is-fill {
  fill: currentColor;
  stroke: none;
}

@keyframes dc-vue-speak-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.45; }
}
</style>
