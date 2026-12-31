<script setup>
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import { logoutSession } from "@/utils/api";

const props = defineProps({
  selectedRunId: { type: String, default: "" },
});

const collapsed = ref(false);
const loggingOut = ref(false);

const navGroups = [
  {
    label: "日常工作",
    items: [
      { key: "overview", title: "概览", icon: "Odometer", href: "/?view=overview" },
      { key: "decision", title: "双模式决策", icon: "Compass", href: "/?view=decision" },
      { key: "questions", title: "提问记录", icon: "ChatDotSquare", href: "/?view=questions" },
      { key: "history", title: "决策历史", icon: "Clock", href: "/history", active: true, badge: "LR" },
      { key: "feedback", title: "反馈管理", icon: "Finished", href: "/?view=feedback" },
    ],
  },
  {
    label: "认知与证据",
    items: [
      { key: "cognition", title: "个人认知", icon: "Collection", href: "/?view=cognition" },
      { key: "evolution", title: "认知进化", icon: "Share", href: "/?view=evolution" },
      { key: "memory", title: "长期记忆", icon: "Notebook", href: "/?view=memory" },
      { key: "knowledge", title: "知识检索", icon: "Search", href: "/?view=knowledge" },
      { key: "evaluation", title: "认知评估", icon: "DataAnalysis", href: "/?view=evaluation" },
    ],
  },
  {
    label: "管理",
    items: [
      { key: "system", title: "系统运维", icon: "Setting", href: "/?view=system" },
    ],
  },
];

const legacyUrl = computed(() => {
  if (props.selectedRunId) {
    return `/history/legacy?run_id=${encodeURIComponent(props.selectedRunId)}`;
  }
  return "/history/legacy";
});

const navigateHref = (href, active) => {
  if (active) return;
  window.location.assign(href);
};

const handleLogout = async () => {
  if (loggingOut.value) return;
  loggingOut.value = true;
  try {
    await logoutSession();
    window.location.assign("/");
  } catch (error) {
    ElMessage.error(error?.message || "退出登录失败");
  } finally {
    loggingOut.value = false;
  }
};
</script>

<template>
  <div class="mold-shell" :class="{ 'is-collapsed': collapsed }">
    <!-- PyMold Dark Slate Sidebar -->
    <aside class="mold-sidebar">
      <div class="mold-brand" @click="navigateHref('/?view=overview', false)">
        <div class="mold-brand-logo">
          <span>DC</span>
        </div>
        <div v-if="!collapsed" class="mold-brand-text">
          <div class="mold-brand-name">DengCong OS</div>
          <div class="mold-brand-sub">个人认知与决策系统</div>
        </div>
      </div>

      <nav class="mold-nav" aria-label="工作台导航">
        <template v-for="group in navGroups" :key="group.label">
          <div v-if="!collapsed" class="mold-nav-group">{{ group.label }}</div>
          <button
            v-for="item in group.items"
            :key="item.key"
            type="button"
            class="mold-nav-item"
            :class="{ 'is-active': item.active }"
            :aria-current="item.active ? 'page' : undefined"
            @click="navigateHref(item.href, item.active)"
          >
            <el-icon :size="17" class="shrink-0">
              <component :is="item.icon" />
            </el-icon>
            <span v-if="!collapsed" class="truncate flex-1 text-left">{{ item.title }}</span>
            <span v-if="!collapsed && item.badge" class="mold-nav-tag">
              {{ item.badge }}
            </span>
          </button>
        </template>
      </nav>

      <div class="mold-sidebar-footer">
        <button type="button" class="mold-collapse-btn" @click="collapsed = !collapsed">
          <el-icon :size="16">
            <Expand v-if="collapsed" />
            <Fold v-else />
          </el-icon>
          <span v-if="!collapsed">收起侧栏</span>
        </button>
      </div>
    </aside>

    <!-- Main Area -->
    <div class="mold-main-wrap">
      <header class="mold-topbar">
        <div class="flex items-center gap-2.5 min-w-0">
          <span class="mold-topbar-title">决策历史</span>
          <span class="mold-layout-badge is-primary">LR-SPLIT</span>
          <span class="mold-layout-badge is-neutral hidden sm:inline-flex">PyMold Vue 3</span>
        </div>

        <div class="flex items-center gap-2">
          <a
            :href="legacyUrl"
            class="mold-legacy-link"
            data-testid="switch-legacy-link"
          >
            <el-icon :size="14"><Back /></el-icon>
            <span>切换旧版</span>
          </a>

          <el-button
            size="small"
            plain
            :loading="loggingOut"
            data-testid="logout-btn"
            @click="handleLogout"
          >
            退出
          </el-button>
        </div>
      </header>

      <main class="mold-content">
        <slot />
      </main>
    </div>
  </div>
</template>

<style scoped>
.mold-shell {
  display: flex;
  width: 100%;
  height: 100vh;
  overflow: hidden;
  background: var(--mold-bg);
}

.mold-sidebar {
  width: var(--mold-sidebar-width);
  flex-shrink: 0;
  background: var(--mold-sidebar-bg);
  color: var(--mold-sidebar-text);
  display: flex;
  flex-direction: column;
  transition: width 0.2s ease;
  border-right: 1px solid rgba(148, 163, 184, 0.12);
}

.mold-shell.is-collapsed .mold-sidebar {
  width: var(--mold-sidebar-collapsed);
}

.mold-brand {
  height: var(--mold-topbar-height);
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 16px;
  cursor: pointer;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}

.mold-brand-logo {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: linear-gradient(135deg, #3b82f6 0%, #1d4ed8 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 13px;
  letter-spacing: 0.03em;
  flex-shrink: 0;
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.35);
}

.mold-brand-name {
  font-size: 15px;
  font-weight: 700;
  color: #f8fafc;
  line-height: 1.2;
}

.mold-brand-sub {
  font-size: 11px;
  color: #94a3b8;
  margin-top: 1px;
}

.mold-nav {
  flex: 1;
  padding: 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  overflow-y: auto;
}

.mold-nav-group {
  padding: 10px 10px 6px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: #64748b;
}

.mold-nav-group:first-child {
  padding-top: 4px;
}

.mold-nav-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--mold-sidebar-text);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.mold-nav-item:hover {
  background: rgba(255, 255, 255, 0.06);
  color: #f8fafc;
}

.mold-nav-item.is-active {
  background: var(--mold-primary);
  color: var(--mold-sidebar-text-active);
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.28);
}

.mold-nav-tag {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.14);
  color: rgba(255, 255, 255, 0.9);
}

.mold-sidebar-footer {
  padding: 10px;
  border-top: 1px solid rgba(148, 163, 184, 0.12);
}

.mold-collapse-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 8px;
  border: none;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.04);
  color: #94a3b8;
  font-size: 12.5px;
  cursor: pointer;
}

.mold-collapse-btn:hover {
  background: rgba(255, 255, 255, 0.09);
  color: #f8fafc;
}

.mold-main-wrap {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mold-topbar {
  height: var(--mold-topbar-height);
  flex-shrink: 0;
  background: var(--mold-surface);
  border-bottom: 1px solid var(--mold-border);
  padding: 0 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.mold-topbar-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--mold-text);
}

.mold-layout-badge {
  font-family: var(--mold-font-mono);
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.mold-layout-badge.is-primary {
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
}

.mold-layout-badge.is-neutral {
  background: var(--mold-surface-hover);
  color: var(--mold-text-secondary);
}

.mold-legacy-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 11px;
  border-radius: 7px;
  border: 1px solid var(--mold-border);
  background: var(--mold-surface);
  color: var(--mold-text-secondary);
  font-size: 12.5px;
  font-weight: 500;
  text-decoration: none;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.mold-legacy-link:hover {
  border-color: var(--mold-primary-border);
  background: var(--mold-primary-soft);
  color: var(--mold-primary);
}

.mold-content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 16px 20px;
}

@media (max-width: 768px) {
  .mold-sidebar {
    width: var(--mold-sidebar-collapsed);
  }
}
</style>
