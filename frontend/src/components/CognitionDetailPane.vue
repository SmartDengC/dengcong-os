<script setup>
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import ConclusionContent from "@/components/ConclusionContent.vue";
import {
  cognitionOperationLabel,
  cognitionSectionStatusLabel,
  formatBeijingTime,
  shortId,
  statusLabel,
  statusTone,
} from "@/utils/format";

const props = defineProps({
  activeTab: { type: String, default: "search" }, // "search" | "version"
  sourceMode: { type: String, default: "" },
  versionId: { type: String, default: "" },
  versionDetail: { type: Object, default: null },
  versionLoading: { type: Boolean, default: false },
  versionError: { type: String, default: "" },
  searchQuery: { type: String, default: "" },
  searchLimit: { type: Number, default: 5 },
  searchLoading: { type: Boolean, default: false },
  searchError: { type: String, default: "" },
  searchResult: { type: Object, default: null },
  hasSearched: { type: Boolean, default: false },
});

const emit = defineEmits([
  "update:activeTab",
  "update:searchQuery",
  "update:searchLimit",
  "search-submit",
  "search-clear",
  "retry-version",
  "navigate-evolution",
]);

const SEARCH_LIMIT_OPTIONS = [5, 10, 20];
const expandedMatches = ref(new Set());

const matches = computed(() =>
  Array.isArray(props.searchResult?.matches) ? props.searchResult.matches : [],
);

const activeRuleRefs = computed(() =>
  Array.isArray(props.versionDetail?.active_rule_refs)
    ? props.versionDetail.active_rule_refs
    : [],
);

const activeRuleRefTotal = computed(() => {
  const count = props.versionDetail?.active_rule_ref_count;
  return typeof count === "number" ? count : activeRuleRefs.value.length;
});

const versionMetaIds = computed(() => {
  const v = props.versionDetail;
  if (!v) return [];
  return [
    { key: "version_id", label: "版本 ID", value: v.version_id },
    { key: "git_commit", label: "源提交", value: v.git_commit },
    { key: "content_sha256", label: "内容哈希", value: v.content_sha256 },
    { key: "parent_version_id", label: "父版本 ID", value: v.parent_version_id },
    {
      key: "rollback_target_version_id",
      label: "回滚目标版本",
      value: v.rollback_target_version_id,
    },
    { key: "event_id", label: "发布事件 ID", value: v.event_id },
    { key: "review_event_id", label: "审核事件 ID", value: v.review_event_id },
  ].filter((item) => Boolean(item.value));
});

watch(
  () => props.searchResult,
  (result) => {
    const next = new Set();
    const list = Array.isArray(result?.matches) ? result.matches : [];
    const defaultOpen = Math.min(list.length, 3);
    for (let i = 0; i < defaultOpen; i++) {
      next.add(i);
    }
    expandedMatches.value = next;
  },
);

const toggleMatch = (idx) => {
  const next = new Set(expandedMatches.value);
  if (next.has(idx)) next.delete(idx);
  else next.add(idx);
  expandedMatches.value = next;
};

const isMatchExpanded = (idx) => expandedMatches.value.has(idx);

const copyText = async (value, label = "内容") => {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(String(value));
    ElMessage.success(`已复制${label}`);
  } catch {
    ElMessage.warning("当前环境不支持自动复制，请手动选择复制。");
  }
};

const handleSearchSubmit = () => {
  if (!props.searchQuery.trim() || props.searchLoading) return;
  emit("search-submit");
};
</script>

<template>
  <section
    class="mold-card dc-cog-detail-card"
    aria-label="认知检索与版本详情"
    data-testid="cognition-detail-pane"
  >
    <!-- Tabs Header -->
    <div class="dc-cog-tabs-head" role="tablist" aria-label="认知右侧视图">
      <button
        type="button"
        role="tab"
        class="dc-cog-tab"
        :class="{ 'is-active': activeTab === 'search' }"
        :aria-selected="activeTab === 'search'"
        data-testid="cognition-tab-search"
        @click="emit('update:activeTab', 'search')"
      >
        <el-icon :size="15"><Search /></el-icon>
        <span>检索认知</span>
        <span v-if="hasSearched && !searchLoading && !searchError" class="dc-cog-tab-badge mold-tabular">
          {{ matches.length }}
        </span>
      </button>

      <button
        type="button"
        role="tab"
        class="dc-cog-tab"
        :class="{ 'is-active': activeTab === 'version' }"
        :aria-selected="activeTab === 'version'"
        data-testid="cognition-tab-version"
        @click="emit('update:activeTab', 'version')"
      >
        <el-icon :size="15"><Document /></el-icon>
        <span>版本详情</span>
        <span v-if="versionDetail?.version_number" class="dc-cog-tab-badge mold-tabular">
          V{{ versionDetail.version_number }}
        </span>
      </button>
    </div>

    <!-- Search Tab -->
    <div
      v-show="activeTab === 'search'"
      class="dc-cog-panel-body"
      role="tabpanel"
      data-testid="cognition-search-panel"
    >
      <form
        class="dc-cog-search-form"
        data-testid="cognition-search-form"
        @submit.prevent="handleSearchSubmit"
      >
        <el-input
          :model-value="searchQuery"
          placeholder="输入要检索的认知主题"
          maxlength="250"
          clearable
          class="dc-cog-search-input"
          data-testid="cognition-search-input"
          @update:model-value="(val) => emit('update:searchQuery', val)"
          @clear="emit('search-clear')"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <el-select
          :model-value="searchLimit"
          class="dc-cog-search-limit"
          aria-label="返回条数"
          data-testid="cognition-search-limit"
          @update:model-value="(val) => emit('update:searchLimit', Number(val))"
        >
          <el-option
            v-for="opt in SEARCH_LIMIT_OPTIONS"
            :key="opt"
            :label="`${opt} 条`"
            :value="opt"
          />
        </el-select>

        <el-button
          type="primary"
          native-type="submit"
          :loading="searchLoading"
          :disabled="!searchQuery.trim() || searchLoading"
          data-testid="cognition-search-submit"
        >
          查询
        </el-button>
      </form>

      <div class="dc-cog-scroll">
        <div v-if="searchLoading" class="dc-cog-loading" role="status" data-testid="cognition-search-loading">
          <el-skeleton :rows="5" animated />
        </div>

        <div v-else-if="searchError" class="dc-cog-empty is-error" data-testid="cognition-search-error">
          <el-icon :size="28" class="dc-cog-error-icon"><WarningFilled /></el-icon>
          <div class="dc-cog-empty-title is-danger">检索认知失败</div>
          <div class="dc-cog-empty-sub">{{ searchError }}</div>
          <el-button
            v-if="searchQuery.trim()"
            size="small"
            type="primary"
            plain
            @click="emit('search-submit')"
          >
            <el-icon class="mr-1"><RefreshRight /></el-icon>
            重试
          </el-button>
        </div>

        <div v-else-if="!hasSearched" class="dc-cog-empty" data-testid="cognition-search-idle">
          <el-icon :size="28" class="dc-cog-empty-icon"><Search /></el-icon>
          <div class="dc-cog-empty-title">检索当前正式认知章节</div>
          <div class="dc-cog-empty-sub">输入关键词查询生效版本中的相关章节、状态及关联候选规则。</div>
        </div>

        <div v-else-if="!matches.length" class="dc-cog-empty" data-testid="cognition-search-empty">
          <el-icon :size="28" class="dc-cog-empty-icon"><Document /></el-icon>
          <div class="dc-cog-empty-title">没有匹配的认知章节。</div>
          <div class="dc-cog-empty-sub">尝试更换更短的关键词后再检索。</div>
        </div>

        <div v-else class="dc-cog-results" data-testid="cognition-search-results">
          <div class="dc-cog-results-meta">
            <span class="mold-hint-pill mold-tabular">
              共匹配 {{ matches.length }} 个章节
            </span>
            <span v-if="searchResult?.version?.version_number" class="mold-hint-pill mold-tabular">
              来自 V{{ searchResult.version.version_number }}
            </span>
            <span v-if="searchResult?.content_sha256" class="dc-cog-mono-hint mold-tabular">
              SHA {{ shortId(searchResult.content_sha256) }}
            </span>
          </div>

          <ul class="dc-cog-match-list">
            <li
              v-for="(item, idx) in matches"
              :key="`${item.heading}-${idx}`"
              class="dc-cog-match-card"
              data-testid="cognition-match-item"
            >
              <button
                type="button"
                class="dc-cog-match-head"
                :aria-expanded="isMatchExpanded(idx)"
                @click="toggleMatch(idx)"
              >
                <div class="dc-cog-match-title-row">
                  <el-icon class="dc-cog-chevron" :class="{ 'is-open': isMatchExpanded(idx) }">
                    <ArrowRight />
                  </el-icon>
                  <span class="dc-cog-match-title">{{ item.heading }}</span>
                </div>
                <span class="mold-pill" :class="`is-${statusTone(item.status)}`">
                  <span class="mold-pill-dot" />
                  {{ cognitionSectionStatusLabel(item.status) }}
                </span>
              </button>

              <div v-show="isMatchExpanded(idx)" class="dc-cog-match-body">
                <ConclusionContent :text="item.content" />

                <div
                  v-if="Array.isArray(item.published_rule_refs) && item.published_rule_refs.length"
                  class="dc-cog-ref-block"
                >
                  <div class="dc-cog-ref-heading">关联已发布规则（{{ item.published_rule_refs.length }}）</div>
                  <div class="dc-cog-ref-chips">
                    <button
                      v-for="refItem in item.published_rule_refs"
                      :key="refItem.rule_id"
                      type="button"
                      class="dc-cog-ref-chip"
                      @click="emit('navigate-evolution', refItem.proposal_id)"
                    >
                      <span class="dc-cog-mono">{{ shortId(refItem.rule_id, 8) }}</span>
                      <span>查看候选</span>
                      <el-icon :size="12"><ArrowRight /></el-icon>
                    </button>
                  </div>
                </div>
              </div>
            </li>
          </ul>
        </div>
      </div>
    </div>

    <!-- Version Detail Tab -->
    <div
      v-show="activeTab === 'version'"
      class="dc-cog-panel-body"
      role="tabpanel"
      data-testid="cognition-version-detail-panel"
    >
      <div class="dc-cog-scroll">
        <div v-if="!versionId && !versionLoading && !versionError" class="dc-cog-empty" data-testid="cognition-version-empty">
          <el-icon :size="28" class="dc-cog-empty-icon"><Document /></el-icon>
          <div class="dc-cog-empty-title">
            {{ sourceMode === "legacy" ? "旧版 Skill 模式无版本详情" : "选择一个版本" }}
          </div>
          <div class="dc-cog-empty-sub">
            {{
              sourceMode === "legacy"
                ? "受管模式启用后，可在左侧版本历史中选择版本查看元数据与规则引用。"
                : "在左侧版本历史中点击任意版本，查看完整元数据、提交哈希与已发布规则引用。"
            }}
          </div>
        </div>

        <div v-else-if="versionLoading && !versionDetail" class="dc-cog-loading" role="status" data-testid="cognition-version-loading">
          <el-skeleton :rows="6" animated />
        </div>

        <div v-else-if="versionError && !versionDetail" class="dc-cog-empty is-error" data-testid="cognition-version-error">
          <el-icon :size="28" class="dc-cog-error-icon"><WarningFilled /></el-icon>
          <div class="dc-cog-empty-title is-danger">读取版本详情失败</div>
          <div class="dc-cog-empty-sub">{{ versionError }}</div>
          <el-button size="small" type="primary" plain data-testid="cognition-version-retry" @click="emit('retry-version')">
            <el-icon class="mr-1"><RefreshRight /></el-icon>
            重试
          </el-button>
        </div>

        <div v-else-if="versionDetail" class="dc-cog-version-content" data-testid="cognition-version-detail">
          <div v-if="versionError" class="dc-cog-banner is-error" role="alert">
            <span>{{ versionError }}</span>
            <el-button size="small" type="danger" plain @click="emit('retry-version')">重试</el-button>
          </div>

          <header class="dc-cog-version-head">
            <div class="dc-cog-version-title-group">
              <h3 class="dc-cog-version-title mold-tabular">
                版本 V{{ versionDetail.version_number }}
              </h3>
              <span class="mold-pill" :class="`is-${statusTone(versionDetail.state)}`">
                <span class="mold-pill-dot" />
                {{ statusLabel(versionDetail.state) }}
              </span>
              <span v-if="versionDetail.active" class="mold-pill is-success">
                <span class="mold-pill-dot" />
                当前生效
              </span>
            </div>
            <span v-if="versionLoading" class="mold-hint-pill" role="status">刷新中…</span>
          </header>

          <dl class="dc-cog-kpi-grid">
            <div class="dc-cog-kpi-item">
              <dt>变更类型</dt>
              <dd>{{ cognitionOperationLabel(versionDetail.operation_type) }}</dd>
            </div>
            <div class="dc-cog-kpi-item">
              <dt>规则引用数</dt>
              <dd class="mold-tabular">{{ activeRuleRefTotal }}</dd>
            </div>
            <div class="dc-cog-kpi-item dc-cog-kpi-wide">
              <dt>发布时间</dt>
              <dd class="mold-tabular">{{ formatBeijingTime(versionDetail.created_at) }}</dd>
            </div>
          </dl>

          <section v-if="versionDetail.proposal_id" class="dc-cog-sub-section">
            <h4 class="dc-cog-subtitle">来源候选</h4>
            <button
              type="button"
              class="dc-cog-link-row"
              data-testid="cognition-version-proposal-btn"
              @click="emit('navigate-evolution', versionDetail.proposal_id)"
            >
              <div class="dc-cog-link-main">
                <span class="dc-cog-link-label">查看候选</span>
                <span class="dc-cog-mono dc-cog-link-id">{{ shortId(versionDetail.proposal_id, 16) }}</span>
              </div>
              <el-icon class="dc-cog-link-arrow"><ArrowRight /></el-icon>
            </button>
          </section>

          <section class="dc-cog-sub-section">
            <h4 class="dc-cog-subtitle">版本标识与溯源</h4>
            <dl class="dc-cog-meta-list">
              <div v-for="item in versionMetaIds" :key="item.key" class="dc-cog-meta-row">
                <dt>{{ item.label }}</dt>
                <dd>
                  <code class="dc-cog-mono dc-cog-meta-val" :title="item.value">{{ item.value }}</code>
                  <el-tooltip :content="`复制${item.label}`" placement="top" :show-after="300">
                    <button
                      type="button"
                      class="mold-action-icon is-edit dc-cog-copy-btn"
                      :aria-label="`复制${item.label}`"
                      @click="copyText(item.value, item.label)"
                    >
                      <el-icon :size="13"><DocumentCopy /></el-icon>
                    </button>
                  </el-tooltip>
                </dd>
              </div>
            </dl>
          </section>

          <section class="dc-cog-sub-section" data-testid="cognition-rule-refs-section">
            <div class="dc-cog-sub-head">
              <h4 class="dc-cog-subtitle">生效规则引用</h4>
              <span class="mold-hint-pill mold-tabular">{{ activeRuleRefTotal }} 条</span>
            </div>

            <div
              v-if="activeRuleRefTotal > activeRuleRefs.length"
              class="dc-cog-banner is-neutral"
            >
              仅展示前 {{ activeRuleRefs.length }} 条引用，共 {{ activeRuleRefTotal }} 条。
            </div>

            <div v-if="!activeRuleRefs.length" class="dc-cog-muted-box">
              该版本暂无已发布的规则引用记录。
            </div>

            <ul v-else class="dc-cog-rule-list">
              <li
                v-for="refItem in activeRuleRefs"
                :key="refItem.rule_id"
                class="dc-cog-rule-card"
                data-testid="cognition-rule-ref-item"
              >
                <div class="dc-cog-rule-top">
                  <span class="dc-cog-rule-heading">{{ refItem.heading }}</span>
                  <button
                    v-if="refItem.proposal_id"
                    type="button"
                    class="dc-cog-ref-chip"
                    @click="emit('navigate-evolution', refItem.proposal_id)"
                  >
                    <span>查看候选</span>
                    <el-icon :size="12"><ArrowRight /></el-icon>
                  </button>
                </div>
                <div class="dc-cog-rule-meta mold-tabular">
                  <span>规则 ID：<code class="dc-cog-mono">{{ shortId(refItem.rule_id, 12) }}</code></span>
                  <span class="dc-cog-meta-sep">·</span>
                  <span>SHA <code class="dc-cog-mono">{{ shortId(refItem.content_sha256, 12) }}</code></span>
                </div>
              </li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dc-cog-detail-card {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 0;
}

.dc-cog-tabs-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 16px 0;
  border-bottom: 1px solid var(--mold-border);
  background: var(--mold-surface);
}

.dc-cog-tab {
  position: relative;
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
  transition: color 0.15s ease, border-color 0.15s ease;
}

.dc-cog-tab:hover {
  color: var(--mold-text);
}

.dc-cog-tab.is-active {
  color: var(--mold-primary);
  font-weight: 600;
  border-bottom-color: var(--mold-primary);
}

.dc-cog-tab-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.dc-cog-tab.is-active .dc-cog-tab-badge {
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
}

.dc-cog-panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 14px 18px 16px;
  gap: 12px;
}

.dc-cog-search-form {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-cog-search-input {
  flex: 1;
  min-width: 180px;
}

.dc-cog-search-limit {
  width: 86px;
}

.dc-cog-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.dc-cog-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 52px 20px;
  color: var(--mold-text-secondary);
}

.dc-cog-empty-icon {
  color: var(--mold-text-muted);
}

.dc-cog-error-icon {
  color: var(--mold-danger);
}

.dc-cog-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-cog-empty-title.is-danger {
  color: var(--mold-danger);
}

.dc-cog-empty-sub {
  font-size: 12.5px;
  color: var(--mold-text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.dc-cog-loading {
  padding: 12px 4px;
}

.dc-cog-results {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-cog-results-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-cog-mono-hint {
  font-family: var(--mold-font-mono);
  font-size: 11.5px;
  color: var(--mold-text-muted);
}

.dc-cog-match-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dc-cog-match-card {
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  overflow: hidden;
}

.dc-cog-match-head {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 14px;
  border: 0;
  background: var(--mold-surface-subtle);
  color: var(--mold-text);
  cursor: pointer;
  text-align: left;
  transition: background-color 0.15s ease;
}

.dc-cog-match-head:hover {
  background: var(--mold-surface-hover);
}

.dc-cog-match-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.dc-cog-chevron {
  color: var(--mold-text-muted);
  transition: transform 0.15s ease;
  flex-shrink: 0;
}

.dc-cog-chevron.is-open {
  transform: rotate(90deg);
}

.dc-cog-match-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-cog-match-body {
  padding: 12px 14px;
  border-top: 1px solid var(--mold-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.dc-cog-ref-block {
  padding-top: 10px;
  border-top: 1px dashed var(--mold-border-strong);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-cog-ref-heading {
  font-size: 12px;
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-cog-ref-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.dc-cog-ref-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid var(--mold-primary-border);
  border-radius: 999px;
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: opacity 0.15s ease, border-color 0.15s ease;
}

.dc-cog-ref-chip:hover {
  border-color: var(--mold-primary);
}

.dc-cog-version-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.dc-cog-version-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.dc-cog-version-title-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-cog-version-title {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  color: var(--mold-text);
}

.dc-cog-kpi-grid {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.dc-cog-kpi-item {
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
}

.dc-cog-kpi-wide {
  grid-column: 1 / -1;
}

.dc-cog-kpi-item dt {
  font-size: 11.5px;
  color: var(--mold-text-muted);
  margin-bottom: 4px;
}

.dc-cog-kpi-item dd {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-cog-sub-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--mold-border);
}

.dc-cog-sub-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dc-cog-subtitle {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-cog-link-row {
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

.dc-cog-link-row:hover {
  background: var(--mold-surface-subtle);
  border-color: var(--mold-primary-border);
}

.dc-cog-link-main {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-cog-link-label {
  font-weight: 600;
}

.dc-cog-link-id {
  font-size: 12px;
  color: var(--mold-text-secondary);
}

.dc-cog-link-arrow {
  color: var(--mold-text-muted);
  flex-shrink: 0;
}

.dc-cog-meta-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-cog-meta-row {
  display: grid;
  grid-template-columns: 104px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: var(--mold-radius-sm);
  background: var(--mold-surface-subtle);
}

.dc-cog-meta-row dt {
  font-size: 12px;
  color: var(--mold-text-secondary);
  font-weight: 500;
}

.dc-cog-meta-row dd {
  margin: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.dc-cog-meta-val {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--mold-text);
}

.dc-cog-copy-btn {
  flex-shrink: 0;
  width: 24px;
  height: 24px;
}

.dc-cog-mono {
  font-family: var(--mold-font-mono);
}

.dc-cog-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border-radius: var(--mold-radius-md);
  font-size: 12.5px;
  line-height: 1.5;
}

.dc-cog-banner.is-neutral {
  border: 1px solid var(--mold-border);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
}

.dc-cog-banner.is-error {
  border: 1px solid var(--mold-danger);
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
}

.dc-cog-muted-box {
  padding: 12px 14px;
  border: 1px dashed var(--mold-border-strong);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  color: var(--mold-text-secondary);
  font-size: 13px;
}

.dc-cog-rule-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dc-cog-rule-card {
  padding: 10px 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dc-cog-rule-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.dc-cog-rule-heading {
  font-size: 13px;
  font-weight: 600;
  color: var(--mold-text);
  overflow-wrap: anywhere;
}

.dc-cog-rule-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11.5px;
  color: var(--mold-text-muted);
}

.dc-cog-meta-sep {
  color: var(--mold-border-strong);
}

.mold-hint-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

@media (max-width: 560px) {
  .dc-cog-meta-row {
    grid-template-columns: 1fr;
    gap: 4px;
  }
}
</style>
