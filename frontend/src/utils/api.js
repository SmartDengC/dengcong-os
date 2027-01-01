const authState = {
  csrf: null,
  onUnauthorized: null,
};

const receipts = new Map();

export class ApiError extends Error {
  constructor(message, { status = 0, code = "request_failed", retryable = false, requestId = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryable = retryable;
    this.requestId = requestId;
  }
}

export function setUnauthorizedHandler(handler) {
  authState.onUnauthorized = handler;
}

export function setCsrfToken(token) {
  authState.csrf = token || null;
}

export function clearAuthState() {
  authState.csrf = null;
  receipts.clear();
}

function generateUuid() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/**
 * Generates an idempotent request_id UUID bound to (scopeKey, payload).
 * Retrying with identical payload reuses the exact UUID; changing any field allocates a fresh UUID.
 */
export function getIdempotentRequestId(scopeKey, payload) {
  const signature = JSON.stringify(payload);
  const existing = receipts.get(scopeKey);
  if (existing && existing.signature === signature) {
    return existing.key;
  }
  const key = generateUuid();
  receipts.set(scopeKey, { signature, key });
  return key;
}

export function clearIdempotentRequestId(scopeKey) {
  receipts.delete(scopeKey);
}

export async function apiRequest(path, { body, signal, notifyUnauthorized = true } = {}) {
  const headers = {
    Accept: "application/json",
  };
  const options = {
    credentials: "same-origin",
    cache: "no-store",
    headers,
    signal,
  };

  if (body !== undefined) {
    options.method = "POST";
    options.body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
    if (authState.csrf) {
      headers["X-CSRF-Token"] = authState.csrf;
    }
  }

  let response;
  try {
    response = await fetch(`/api/v1${path}`, options);
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError("网络连接失败，请确认本地工作台服务正在运行。", {
      status: 0,
      code: "network_error",
      retryable: true,
    });
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (response.status === 401) {
    authState.csrf = null;
    const msg = data?.error?.message || "未登录或会话已失效，请先登录工作台。";
    if (notifyUnauthorized && typeof authState.onUnauthorized === "function") {
      authState.onUnauthorized(msg);
    }
    throw new ApiError(msg, {
      status: 401,
      code: data?.error?.code || "authentication_required",
      requestId: data?.error?.request_id || null,
    });
  }

  if (!response.ok) {
    throw new ApiError(data?.error?.message || `请求失败（HTTP ${response.status}）。`, {
      status: response.status,
      code: data?.error?.code || "request_failed",
      retryable: Boolean(data?.error?.retryable),
      requestId: data?.error?.request_id || null,
    });
  }

  return data;
}

export async function checkSession() {
  try {
    const result = await apiRequest("/auth/session", { notifyUnauthorized: false });
    setCsrfToken(result?.csrf_token);
    return { authenticated: true, csrfToken: result?.csrf_token };
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      setCsrfToken(null);
      return { authenticated: false, message: error.message };
    }
    throw error;
  }
}

export async function logoutSession() {
  await apiRequest("/auth/logout", { body: {} });
  clearAuthState();
}

export async function listDecisionRuns({ limit = 20, offset = 0, signal } = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  return apiRequest(`/decisions?${params.toString()}`, { signal });
}

export async function getDecisionRunDetail(runId, { signal } = {}) {
  return apiRequest(`/decisions/${encodeURIComponent(runId)}`, { signal });
}

export async function submitDecisionFeedback(payload, { signal } = {}) {
  return apiRequest("/feedback", { body: payload, signal });
}

export async function listQuestions({ q = "", date = "", limit = 20, offset = 0, signal } = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const trimmedQ = typeof q === "string" ? q.trim() : "";
  const trimmedDate = typeof date === "string" ? date.trim() : "";
  if (trimmedQ) params.set("q", trimmedQ);
  if (trimmedDate) params.set("date", trimmedDate);
  return apiRequest(`/questions?${params.toString()}`, { signal });
}

export async function editQuestion(id, question, { signal } = {}) {
  return apiRequest(`/questions/${encodeURIComponent(id)}/edit`, {
    body: { question },
    signal,
  });
}

export async function deleteQuestion(id, { signal } = {}) {
  return apiRequest(`/questions/${encodeURIComponent(id)}/delete`, {
    body: {},
    signal,
  });
}

export async function listFeedback({ q = "", status = "", limit = 20, offset = 0, signal } = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const trimmedQ = typeof q === "string" ? q.trim() : "";
  const trimmedStatus = typeof status === "string" ? status.trim() : "";
  if (trimmedQ) params.set("q", trimmedQ);
  if (trimmedStatus) params.set("status", trimmedStatus);
  return apiRequest(`/feedback?${params.toString()}`, { signal });
}

export async function getFeedbackDetail(id, { limit = 10, offset = 0, signal } = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  return apiRequest(`/feedback/${encodeURIComponent(id)}?${params.toString()}`, { signal });
}

export async function startFeedbackAnalysis(
  id,
  { request_id, authorize_model, reanalyze },
  { signal } = {},
) {
  return apiRequest(`/feedback/${encodeURIComponent(id)}/analyses`, {
    body: {
      request_id,
      authorize_model: Boolean(authorize_model),
      reanalyze: Boolean(reanalyze),
    },
    signal,
  });
}
