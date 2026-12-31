export const byId = (id) => document.getElementById(id);
export const labels = {active: "生效中", published_pending_activation: "待生效", withdrawn: "已撤销", historical: "历史版本", ok: "正常", unavailable: "不可用", degraded: "部分可用", not_tested: "未探测",
  not_configured: "未配置", recovery_required: "需恢复", skipped: "已跳过", empty: "无匹配",
  pending_review: "待审核", approved_pending_publication: "待发布", published: "曾发布", rejected: "已拒绝", stale: "已过期"};
export const mode = (id) => id === "twin" ? "数字分身" : "辅助决策";
export const short = (text) => text ? String(text).slice(0, 12) : "—";
const localDateTime = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
const beijingFormatter = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
export function time(text) {
  if (!text) return "—";
  if (localDateTime.test(text)) return text;
  const timestamp = /T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(text) ? text + "Z" : text;
  const date = new Date(timestamp);
  return Number.isNaN(date.valueOf()) ? "—" : beijingFormatter.format(date);
}
export function element(tag, text, classname) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (classname) node.className = classname;
  return node;
}
export function setText(id, text) { byId(id).textContent = String(text); }
export function clear(node) { node.replaceChildren(); node.classList.remove("empty", "error"); }
export function message(node, value, error = false) {
  clear(node);
  node.classList.add(error ? "error" : "empty");
  node.textContent = value;
}
export function status(id, text, variant = "") {
  const node = byId(id);
  node.textContent = text;
  node.dataset.state = variant;
}
export function detail(parent, name, content) {
  if (!content) return;
  const box = element("details", null, "detail");
  box.append(element("summary", name), element("p", content, "text-block"));
  parent.append(box);
  return box;
}
export function meta(parent, values) {
  const list = element("dl", null, "meta-list");
  for (const [key, value] of values) {
    if (value !== undefined && value !== null && value !== "") list.append(element("dt", key), element("dd", value));
  }
  parent.append(list);
}
export function row(parent, text, secondary, extra) {
  const item = element("div", null, "row");
  const name = element("div");
  name.append(element("strong", text));
  if (secondary) name.append(element("small", secondary));
  item.append(name);
  if (extra) item.append(extra);
  parent.append(item);
}
export function resultList(parent, entries, render, empty = "暂无记录。") {
  clear(parent);
  if (!entries || entries.length === 0) {
    message(parent, empty);
    return;
  }
  entries.forEach((entry) => render(parent, entry));
}
export function rowButton(parent, name, description, action) {
  const button = element("button", null, "row-button");
  button.type = "button";
  button.append(element("strong", name), element("small", description));
  button.addEventListener("click", action);
  parent.append(button);
}
export function pill(value) {
  const node = element("span", labels[value] || value, "pill");
  node.dataset.ok = String(value === "ok");
  if (value === "ok" || value === "active") node.dataset.tone = "good";
  else if (value === "unavailable" || value === "recovery_required" || value === "rejected") node.dataset.tone = "bad";
  else if (value === "degraded" || value === "not_configured" || value === "pending_review" ||
           value === "approved_pending_publication" || value === "published_pending_activation") node.dataset.tone = "warn";
  else node.dataset.tone = "neutral";
  return node;
}

export function formValue(form, name) { return form.elements.namedItem(name).value; }
export function checked(form, name) { return form.elements.namedItem(name).checked; }
