<script setup>
import { onBeforeUnmount, onMounted, ref } from "vue";
import AppShell from "@/layout/AppShell.vue";
import DecisionHistoryView from "@/views/DecisionHistoryView.vue";
import { checkSession, setUnauthorizedHandler } from "@/utils/api";

const authState = ref("checking"); // "checking" | "authenticated" | "unauthorized" | "error"
const authMessage = ref("");
const selectedRunId = ref("");
let redirectTimer = null;

const buildLoginRedirectUrl = () => {
  const nextTarget = `${window.location.pathname}${window.location.search}`;
  const safeNext = nextTarget.startsWith("/history") ? nextTarget : "/history";
  return `/?next=${encodeURIComponent(safeNext)}`;
};

const goToLogin = () => {
  if (redirectTimer) {
    clearTimeout(redirectTimer);
    redirectTimer = null;
  }
  window.location.replace(buildLoginRedirectUrl());
};

const triggerUnauthorized = (message) => {
  if (authState.value === "unauthorized") return;
  authState.value = "unauthorized";
  authMessage.value = message || "请先登录工作台后再访问决策历史。";
  redirectTimer = window.setTimeout(() => {
    goToLogin();
  }, 1500);
};

const verifySession = async () => {
  authState.value = "checking";
  authMessage.value = "";
  try {
    const result = await checkSession();
    if (result.authenticated) {
      authState.value = "authenticated";
    } else {
      triggerUnauthorized(result.message || "未检测到有效会话，正在跳转至登录页…");
    }
  } catch (error) {
    authState.value = "error";
    authMessage.value = error?.message || "无法校验工作台会话状态，请确认服务可用。";
  }
};

onMounted(() => {
  setUnauthorizedHandler(triggerUnauthorized);
  verifySession();
});

onBeforeUnmount(() => {
  if (redirectTimer) {
    clearTimeout(redirectTimer);
  }
});
</script>

<template>
  <!-- Checking session -->
  <div v-if="authState === 'checking'" class="dc-guard-page" data-testid="auth-checking">
    <div class="mold-card dc-guard-card">
      <div class="dc-guard-logo">DC</div>
      <h1 class="dc-guard-title">正在校验工作台会话…</h1>
      <p class="dc-guard-desc">决策历史受本地工作台鉴权保护，校验通过后自动加载。</p>
    </div>
  </div>

  <!-- Unauthenticated / Forbidden Interception -->
  <div v-else-if="authState === 'unauthorized'" class="dc-guard-page" data-testid="auth-unauthorized">
    <div class="mold-card dc-guard-card">
      <div class="dc-guard-icon is-warn">
        <el-icon :size="24"><Lock /></el-icon>
      </div>
      <h1 class="dc-guard-title">未登录或访问受限</h1>
      <p class="dc-guard-desc">{{ authMessage }}</p>
      <p class="dc-guard-sub">正在自动跳转到工作台登录页，登录成功后将返回当前决策历史页面。</p>
      <div class="flex items-center justify-center gap-2 mt-4">
        <el-button type="primary" data-testid="go-login-btn" @click="goToLogin">
          前往登录
        </el-button>
      </div>
    </div>
  </div>

  <!-- Service unreachable while checking session -->
  <div v-else-if="authState === 'error'" class="dc-guard-page" data-testid="auth-error">
    <div class="mold-card dc-guard-card">
      <div class="dc-guard-icon is-danger">
        <el-icon :size="24"><WarningFilled /></el-icon>
      </div>
      <h1 class="dc-guard-title">无法连接工作台服务</h1>
      <p class="dc-guard-desc">{{ authMessage }}</p>
      <div class="flex items-center justify-center gap-2 mt-4">
        <el-button type="primary" @click="verifySession">重试连接</el-button>
        <el-button @click="goToLogin">返回工作台首页</el-button>
      </div>
    </div>
  </div>

  <!-- Authenticated PyMold Workspace -->
  <AppShell v-else :selected-run-id="selectedRunId">
    <DecisionHistoryView @select-run="(id) => (selectedRunId = id)" />
  </AppShell>
</template>

<style scoped>
.dc-guard-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--mold-bg);
}

.dc-guard-card {
  width: 100%;
  max-width: 420px;
  padding: 32px 28px;
  text-align: center;
}

.dc-guard-logo {
  width: 46px;
  height: 46px;
  margin: 0 auto 14px;
  border-radius: 12px;
  background: linear-gradient(135deg, #3b82f6 0%, #1d4ed8 100%);
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 16px;
}

.dc-guard-icon {
  width: 48px;
  height: 48px;
  margin: 0 auto 14px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.dc-guard-icon.is-warn {
  background: var(--mold-warning-soft);
  color: var(--mold-warning);
}

.dc-guard-icon.is-danger {
  background: var(--mold-danger-soft);
  color: var(--mold-danger);
}

.dc-guard-title {
  margin: 0 0 8px;
  font-size: 17px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-guard-desc {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--mold-text-secondary);
}

.dc-guard-sub {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--mold-text-muted);
}
</style>
