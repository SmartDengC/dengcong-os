import {api, bindForm, latest, sessionGuard} from "./api.js";
import {byId, checked, formValue, setText, status, time} from "./ui.js";

const ENDPOINT_EXAMPLES = {
  openai: "https://api.openai.com/v1/chat/completions",
  anthropic: "https://api.anthropic.com/v1/messages",
};

const ENDPOINT_HINTS = {
  openai: "支持 http:// 和 https://，OpenAI 协议地址需以 /chat/completions 结尾（例如 https://api.deepseek.com/chat/completions）。",
  anthropic: "支持 http:// 和 https://，Anthropic 协议地址需以 /messages 结尾（例如 https://api.anthropic.com/v1/messages）。",
};

const MODEL_EXAMPLES = {
  openai: "deepseek-chat / gpt-4.1",
  anthropic: "claude-sonnet-4-5",
};

const SOURCE_LABELS = {
  ui: "界面配置",
  env: "环境变量",
  unconfigured: "未配置",
};

const STATUS_LABELS = {
  not_tested: "未探测",
  not_configured: "未配置",
  unavailable: "需检查",
};

function parseEndpoint(raw) {
  const value = raw.trim();
  if (!value) return null;
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    const scheme = parsed.protocol.slice(0, -1);
    const defaultPort = scheme === "https" ? "443" : "80";
    const port = parsed.port && parsed.port !== defaultPort ? ":" + parsed.port : "";
    const host = parsed.hostname.toLowerCase();
    const isLocal = host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]" ||
      /^10\./.test(host) || /^192\.168\./.test(host) || /^172\.(1[6-9]|2\d|3[0-1])\./.test(host);
    return {scheme, origin: `${scheme}://${host}${port}`, isLocal, host};
  } catch (_) {
    return null;
  }
}

function setBadge(id, text, tone = "neutral") {
  const node = byId(id);
  node.textContent = text;
  node.dataset.tone = tone;
  node.dataset.ok = String(tone === "good");
}

export function createModelConfig(onUpdated) {
  const form = byId("model-config-form");
  const testButton = byId("model-config-test");
  const resetButton = byId("model-config-reset");
  const schemeTag = byId("model-endpoint-scheme");
  const endpointHint = byId("model-endpoint-hint");
  const httpWarning = byId("model-http-warning");
  const httpWarningText = byId("model-http-warning-text");
  const keyHint = byId("model-key-hint");
  let saved = null;

  function currentProtocol() {
    return formValue(form, "protocol") === "anthropic" ? "anthropic" : "openai";
  }

  function updateProtocolHints() {
    const protocol = currentProtocol();
    form.elements.endpoint.placeholder = ENDPOINT_EXAMPLES[protocol];
    form.elements.model.placeholder = MODEL_EXAMPLES[protocol];
    endpointHint.textContent = ENDPOINT_HINTS[protocol];
  }

  function updateEndpointState() {
    const parsed = parseEndpoint(form.elements.endpoint.value);
    if (!parsed) {
      schemeTag.hidden = true;
      httpWarning.hidden = true;
      updateKeyHint(null);
      return;
    }
    schemeTag.hidden = false;
    schemeTag.textContent = parsed.scheme.toUpperCase();
    schemeTag.dataset.scheme = parsed.scheme;
    if (parsed.scheme === "http") {
      httpWarning.hidden = false;
      httpWarningText.textContent = parsed.isLocal
        ? "当前为本地/内网 HTTP 地址。明文传输仅建议用于可信内网或同机网关。"
        : "当前为公网 HTTP 明文地址，API Key 与请求内容可能被监听。保存前请勾选确认可信网络环境。";
    } else {
      httpWarning.hidden = true;
      form.elements.allow_http.checked = false;
    }
    updateKeyHint(parsed);
  }

  function updateKeyHint(parsed) {
    const savedParsed = saved?.endpoint ? parseEndpoint(saved.endpoint) : null;
    const sameOrigin = Boolean(saved?.api_key_configured && parsed && savedParsed && parsed.origin === savedParsed.origin);
    if (sameOrigin) {
      const hint = saved.api_key_hint ? `（当前：${saved.api_key_hint}）` : "";
      keyHint.textContent = `当前域名已保存密钥${hint}，留空可保持不变；填入新值将覆盖。`;
      form.elements.api_key.placeholder = "留空以保留已保存的 API Key";
    } else if (saved?.api_key_configured && parsed) {
      keyHint.textContent = "接口域名已变更，为防止密钥误发给其他服务，请重新填写 API Key。";
      form.elements.api_key.placeholder = "为新域名填入 API Key";
    } else if (saved?.api_key_configured) {
      const hint = saved.api_key_hint ? `（当前：${saved.api_key_hint}）` : "";
      keyHint.textContent = `已保存密钥${hint}，密钥仅以 0600 权限保存在服务端，不会回显明文。`;
      form.elements.api_key.placeholder = "留空以保留已保存的 API Key";
    } else {
      keyHint.textContent = "密钥仅以 0600 权限保存在服务端，不会回显明文。";
      form.elements.api_key.placeholder = "填入模型服务 API Key";
    }
  }

  function renderSummary(data) {
    saved = data;
    setBadge("model-config-source", SOURCE_LABELS[data.source] || data.source,
      data.source === "ui" ? "info" : data.source === "env" ? "neutral" : "warn");
    setBadge("model-config-protocol", data.source === "unconfigured" ? "未选协议"
      : data.protocol === "anthropic" ? "Anthropic" : "OpenAI", "neutral");
    if (data.scheme) {
      setBadge("model-config-scheme", data.scheme.toUpperCase(), data.scheme === "https" ? "good" : "warn");
    } else {
      setBadge("model-config-scheme", "无协议", "neutral");
    }
    setBadge("model-config-status-pill", STATUS_LABELS[data.status] || data.status,
      data.status === "not_tested" ? "good" : data.status === "unavailable" ? "bad" : "warn");
    resetButton.hidden = !data.config_file_exists;
    testButton.disabled = !data.model_context_enabled || data.status !== "not_tested";
    setText("model-context-flag-note", data.model_context_enabled
      ? "模型上下文开关：已启用"
      : "模型上下文开关：未启用（需在服务端环境变量设置 DENGCONG_ENABLE_MODEL_CONTEXT=1）");
    setText("model-web-search-note", data.web_search_supported
      ? "联网搜索：支持（DeepSeek 官方 HTTPS 接口）"
      : "联网搜索：不可用（仅 OpenAI 协议 + DeepSeek 官方 HTTPS 接口支持）");
    setText("model-updated-note", data.updated_at ? `最近保存：${time(data.updated_at)}` : "");
  }

  function fillForm(data) {
    const protocol = data.protocol === "anthropic" ? "anthropic" : "openai";
    form.elements.protocol.value = protocol;
    form.elements.endpoint.value = data.endpoint || "";
    form.elements.model.value = data.model || "";
    form.elements.read_timeout_seconds.value = String(data.read_timeout_seconds || 60);
    form.elements.api_key.value = "";
    form.elements.allow_http.checked = Boolean(data.allow_http);
    updateProtocolHints();
    updateEndpointState();
  }

  async function load() {
    const current = latest("model-config");
    try {
      const data = await api("/system/model-config");
      if (!current()) return;
      renderSummary(data);
      fillForm(data);
    } catch (error) {
      if (current()) status("model-config-status", error.message, "error");
    }
  }

  for (const radio of form.querySelectorAll('input[name="protocol"]')) {
    radio.addEventListener("change", () => {
      updateProtocolHints();
      updateEndpointState();
    });
  }
  form.elements.endpoint.addEventListener("input", updateEndpointState);

  bindForm(form, async (_form, current) => {
    const protocol = currentProtocol();
    const endpoint = formValue(form, "endpoint").trim();
    const parsed = parseEndpoint(endpoint);
    if (!parsed) {
      status("model-config-status", "请输入有效的 http:// 或 https:// 接口地址。", "error");
      form.elements.endpoint.focus();
      return;
    }
    const isHttp = parsed.scheme === "http";
    const allowHttp = isHttp ? checked(form, "allow_http") : false;
    if (isHttp && !parsed.isLocal && !allowHttp) {
      status("model-config-status", "使用公网 HTTP 明文地址前，请勾选确认可信网络环境。", "error");
      form.elements.allow_http.focus();
      return;
    }
    const timeout = Number(formValue(form, "read_timeout_seconds"));
    if (!Number.isInteger(timeout) || timeout < 10 || timeout > 240) {
      status("model-config-status", "读取超时需为 10–240 秒之间的整数。", "error");
      form.elements.read_timeout_seconds.focus();
      return;
    }
    const payload = {
      protocol,
      endpoint,
      model: formValue(form, "model").trim(),
      api_key: formValue(form, "api_key").trim(),
      read_timeout_seconds: timeout,
      allow_http: allowHttp,
    };
    status("model-config-status", "正在保存模型配置…");
    const result = await api("/system/model-config", payload);
    if (!current()) return;
    form.elements.api_key.value = "";
    renderSummary(result);
    fillForm(result);
    status("model-config-status", "模型配置已保存并立即生效。", "success");
    onUpdated?.();
  }, (error) => status("model-config-status", error.message, "error"));

  testButton.addEventListener("click", async () => {
    if (testButton.disabled) return;
    const current = sessionGuard();
    testButton.disabled = true;
    status("model-config-status", "正在向已保存模型发送最小连通性探测…");
    try {
      const result = await api("/system/model-config/test", {authorize_test: true});
      if (!current()) return;
      const protocolLabel = result.protocol === "anthropic" ? "Anthropic" : "OpenAI";
      status("model-config-status", `连接成功（${protocolLabel} · ${result.model} · ${result.latency_ms} ms）。`, "success");
    } catch (error) {
      if (current()) status("model-config-status", error.message, "error");
    } finally {
      if (current() && saved) testButton.disabled = !saved.model_context_enabled || saved.status !== "not_tested";
    }
  });

  resetButton.addEventListener("click", async () => {
    if (resetButton.disabled || !window.confirm("删除界面保存的模型配置并恢复使用服务端环境变量？")) return;
    const current = sessionGuard();
    resetButton.disabled = true;
    status("model-config-status", "正在恢复环境变量配置…");
    try {
      const result = await api("/system/model-config/reset", {});
      if (!current()) return;
      renderSummary(result);
      fillForm(result);
      status("model-config-status", "已移除界面覆盖配置，恢复使用环境变量。", "success");
      onUpdated?.();
    } catch (error) {
      if (current()) status("model-config-status", error.message, "error");
    } finally {
      if (current() && saved) resetButton.disabled = !saved.config_file_exists;
    }
  });

  function reset() {
    saved = null;
    form.reset();
    schemeTag.hidden = true;
    httpWarning.hidden = true;
    resetButton.hidden = true;
    status("model-config-status", "");
    updateProtocolHints();
  }

  return {load, reset};
}
