import {api, bindForm, latest, sessionGuard} from "./api.js";
import {byId, checked, formValue, setText, status, time} from "./ui.js";

const FLAGS = ["model_context", "feedback", "evolution", "evaluation_model_calls"];
const FLAG_COPY = {
  model_context: "允许把选中的认知、记忆和知识发给已配置模型。每次决策和分析仍需单独授权。",
  feedback: "允许提交待审核反馈。",
  evolution: "允许保存决策，并写入进化相关记录。",
  evaluation_model_calls: "允许认知评估向模型发请求。需要同时打开模型上下文。",
};
const SOURCE_LABELS = {ui: "界面配置", env: "环境变量", default: "默认值", unconfigured: "未配置"};
const VOICE = /^[A-Za-z0-9_-]{1,64}$/;

function sourceText(source) {
  return SOURCE_LABELS[source] || source;
}

export function createRuntimeSettings(onUpdated) {
  const form = byId("runtime-settings-form");
  const resetButton = byId("runtime-settings-reset");
  const confirmBox = byId("runtime-enable-confirm");
  const confirmCheck = byId("runtime-confirm-check");
  const governanceField = byId("runtime-governance-field");
  const clearKey = byId("runtime-clear-key");
  const fileError = byId("runtime-settings-file-error");
  let loaded = null;

  function setBadge(text, tone) {
    const node = byId("runtime-settings-source");
    node.textContent = text;
    node.dataset.tone = tone;
  }

  function enabling() {
    if (!loaded) return [];
    return FLAGS.filter((name) => form.elements[name].checked && !loaded.flags[name].enabled);
  }

  function updateConfirm() {
    const needed = enabling().length > 0;
    confirmBox.hidden = !needed;
    const governance = Boolean(loaded?.governance_enabled);
    confirmCheck.hidden = !needed || governance;
    governanceField.hidden = !needed || !governance;
    if (!needed) {
      form.elements.confirm_enable.checked = false;
      form.elements.governance_token.value = "";
    }
  }

  function render(data) {
    loaded = data;
    const overlay = Boolean(data.config_file_exists) && !data.error;
    setBadge(data.error ? "需检查" : overlay ? "界面配置" : "环境变量",
      data.error ? "bad" : overlay ? "info" : "neutral");
    resetButton.hidden = !data.config_file_exists;
    fileError.hidden = !data.error;
    if (data.error) {
      fileError.dataset.state = "error";
      fileError.textContent = data.error;
    }
    for (const name of FLAGS) {
      const item = data.flags[name];
      form.elements[name].checked = Boolean(item.enabled);
      setText(`runtime-source-${name}`, `${FLAG_COPY[name]} 当前来源：${sourceText(item.source)}。`);
    }
    form.elements.voice.value = data.tts.voice || "mimo_default";
    form.elements.analysis_hourly_calls.value = String(data.analysis?.hourly_calls ?? 30);
    const callsSource = sourceText(data.analysis?.source || "default");
    byId("runtime-analysis-hint").textContent = `3–300，默认 30。当前来源：${callsSource}。保存后，下一次分析计费即按新上限计算。`;
    form.elements.api_key.value = "";
    form.elements.clear_api_key.checked = false;
    form.elements.confirm_enable.checked = false;
    form.elements.governance_token.value = "";
    const hint = data.tts.api_key_hint ? `（当前：${data.tts.api_key_hint}）` : "";
    const keySource = sourceText(data.tts.api_key_source);
    byId("runtime-key-hint").textContent = data.tts.api_key_configured
      ? `朗读密钥来自${keySource}${hint}。留空保持不变，不会回显明文。`
      : "尚未配置朗读密钥。留空则继续使用环境变量；环境变量也没有时，MiMo 朗读不可用。";
    byId("runtime-voice-hint").textContent = `音色来自${sourceText(data.tts.voice_source)}。只使用字母、数字、下划线或短横线。`;
    clearKey.hidden = data.tts.api_key_source !== "ui";
    setText("runtime-updated-note", data.updated_at ? `最近保存：${time(data.updated_at)}` : "");
    updateConfirm();
  }

  async function load() {
    const current = latest("runtime-settings");
    try {
      const data = await api("/system/runtime-settings");
      if (!current()) return;
      render(data);
    } catch (error) {
      if (current()) status("runtime-settings-status", error.message, "error");
    }
  }

  for (const name of FLAGS) {
    form.elements[name].addEventListener("change", () => {
      if (name === "model_context" && !form.elements.model_context.checked && form.elements.evaluation_model_calls.checked) {
        form.elements.evaluation_model_calls.checked = false;
        status("runtime-settings-status", "已同时关闭评估模型调用，因为它依赖模型上下文。");
      }
      if (name === "evaluation_model_calls" && form.elements.evaluation_model_calls.checked && !form.elements.model_context.checked) {
        form.elements.evaluation_model_calls.checked = false;
        status("runtime-settings-status", "评估模型调用需要同时打开模型上下文。", "error");
      }
      updateConfirm();
    });
  }

  bindForm(form, async (_form, current) => {
    const voice = formValue(form, "voice").trim() || "mimo_default";
    const calls = Number(form.elements.analysis_hourly_calls.value);
    if (!Number.isInteger(calls) || calls < 3 || calls > 300) {
      status("runtime-settings-status", "分析每小时调用上限须为 3 到 300 的整数。", "error");
      form.elements.analysis_hourly_calls.focus();
      return;
    }
    if (!VOICE.test(voice)) {
      status("runtime-settings-status", "音色仅支持字母、数字、下划线和短横线，最长 64 个字符。", "error");
      form.elements.voice.focus();
      return;
    }
    const apiKey = form.elements.api_key.value;
    const clearApiKey = checked(form, "clear_api_key");
    if (clearApiKey && apiKey.trim()) {
      status("runtime-settings-status", "不能同时填写新密钥并清除已保存密钥。", "error");
      return;
    }
    if (form.elements.evaluation_model_calls.checked && !form.elements.model_context.checked) {
      status("runtime-settings-status", "评估模型调用需要同时打开模型上下文。", "error");
      return;
    }
    const opening = enabling();
    if (opening.length && loaded?.governance_enabled) {
      const token = form.elements.governance_token.value;
      if (!token) {
        status("runtime-settings-status", "打开这些开关前，请先填写治理口令。", "error");
        form.elements.governance_token.focus();
        return;
      }
      await api("/auth/governance/verify", {token, action: "review"});
      if (!current()) return;
    } else if (opening.length && !checked(form, "confirm_enable")) {
      status("runtime-settings-status", "打开模型、反馈、进化或评估调用前，请勾选确认。", "error");
      form.elements.confirm_enable.focus();
      return;
    }
    status("runtime-settings-status", "正在保存功能开关与朗读配置…");
    const result = await api("/system/runtime-settings", {
      flags: Object.fromEntries(FLAGS.map((name) => [name, form.elements[name].checked])),
      tts: {voice, api_key: apiKey, clear_api_key: clearApiKey},
      analysis_hourly_calls: calls,
      confirm_enable: checked(form, "confirm_enable"),
    });
    if (!current()) return;
    render(result);
    status("runtime-settings-status", "已保存并立即生效。", "success");
    onUpdated?.();
  }, (error) => status("runtime-settings-status", error.message, "error"));

  resetButton.addEventListener("click", async () => {
    if (resetButton.disabled || !window.confirm("删除界面保存的功能开关、分析限额和朗读配置，恢复为环境变量？")) return;
    const current = sessionGuard();
    resetButton.disabled = true;
    status("runtime-settings-status", "正在恢复环境变量…");
    try {
      const result = await api("/system/runtime-settings/reset", {});
      if (!current()) return;
      render(result);
      status("runtime-settings-status", "已恢复为环境变量。", "success");
      onUpdated?.();
    } catch (error) {
      if (current()) status("runtime-settings-status", error.message, "error");
    } finally {
      if (current() && loaded) resetButton.hidden = !loaded.config_file_exists;
    }
  });

  function reset() {
    loaded = null;
    form.reset();
    confirmBox.hidden = true;
    clearKey.hidden = true;
    fileError.hidden = true;
    resetButton.hidden = true;
    setBadge("—", "neutral");
    status("runtime-settings-status", "");
    setText("runtime-updated-note", "");
  }

  return {load, reset};
}
