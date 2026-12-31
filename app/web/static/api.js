import {byId} from "./ui.js";

const state = {csrf: null, epoch: 0, receipt: new WeakMap()};
const views = new Map();
let expired;

export function onExpired(handler) { expired = handler; }
export function setCsrf(token) { state.csrf = token; }
export function getCsrf() { return state.csrf; }
export function sessionGuard() {
  const epoch = state.epoch;
  return () => epoch === state.epoch;
}

// A slot represents a replaceable view. A → B → A must discard both earlier requests.
export function latest(slot) {
  const ticket = Symbol();
  views.set(slot, ticket);
  return () => views.get(slot) === ticket;
}

export function leavePage() { views.clear(); }

export function endSession() {
  leavePage();
  state.epoch++;
  state.csrf = null;
  state.receipt = new WeakMap();
}

export function forgetRevision(form) { state.receipt.delete(form); }

export async function api(path, body, signal, {audio = false} = {}) {
  const epoch = state.epoch;
  const headers = {Accept: audio ? "audio/mpeg, application/json" : "application/json"};
  const options = {credentials: "same-origin", cache: "no-store", headers, signal};
  if (body !== undefined) {
    options.method = "POST"; options.body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
    if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
  }
  const response = await fetch("/api/v1" + path, options);
  const wantsAudio = audio && response.ok;
  if (wantsAudio && response.headers.get("Content-Type") !== "audio/mpeg") {
    throw new Error("服务端未返回可播放的音频。");
  }
  const data = await (wantsAudio ? response.blob() : response.json());
  if (epoch !== state.epoch) throw new Error("会话已更新。");
  if (response.status === 401 && path !== "/auth/login" && path !== "/auth/session") expired("会话已失效，请重新登录。");
  if (!response.ok) {
    const error = new Error(data.error?.message || "请求失败。");
    error.code = data.error?.code;
    error.status = response.status;
    throw error;
  }
  return data;
}
export function revisionKey(form, payload) {
  const signature = JSON.stringify(payload);
  const previous = state.receipt.get(form);
  if (previous && previous.signature === signature) return previous.key;
  const key = crypto.randomUUID();
  state.receipt.set(form, {signature, key});
  return key;
}
export function bindForm(formOrId, run, onError, guard = sessionGuard) {
  const form = typeof formOrId === "string" ? byId(formOrId) : formOrId;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type='submit'],button:not([type])");
    if (button.disabled || form.hidden) return;
    const current = guard();
    button.disabled = true; form.setAttribute("aria-busy", "true");
    try { await run(form, current); }
    catch (error) { if (current()) onError(error); }
    finally { button.disabled = false; form.removeAttribute("aria-busy"); }
  });
}
