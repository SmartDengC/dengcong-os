import {api, latest} from "./api.js";
import {byId, clear, element, formValue, message, resultList, status, time} from "./ui.js";

export function createQuestions() {
  const target = byId("question-history-list");
  const filters = byId("question-history-search");
  const previous = byId("question-history-prev");
  const next = byId("question-history-next");
  const page = byId("question-history-page");
  let request;
  let query = "";

  function leave() {
    request?.abort();
    request = null;
    clear(target);
    previous.hidden = next.hidden = page.hidden = true;
    previous.onclick = next.onclick = null;
    status("question-history-status", "");
  }

  async function load(offset = 0) {
    request?.abort();
    const loading = new AbortController();
    request = loading;
    const isLatest = latest("questions");
    const current = () => isLatest() && !loading.signal.aborted;
    const pageSize = Number(formValue(filters, "limit"));
    const previousOffset = Math.max(0, offset - pageSize);
    const params = new URLSearchParams({limit: pageSize, offset});
    if (query) params.set("q", query);
    previous.hidden = next.hidden = page.hidden = true;
    message(target, "正在读取提问记录…");
    try {
      const data = await api("/questions?" + params, undefined, loading.signal);
      if (!current()) return;
      if (offset > 0 && data.questions.length === 0) return load(previousOffset);
      function go(page) {
        status("question-history-status", "");
        load(page);
      }
      let mutating = false;
      async function changeRecord(button, path, body, note, nextOffset) {
        if (!current() || mutating) return;
        mutating = true;
        button.disabled = previous.disabled = next.disabled = true;
        try {
          await api(path, body);
          if (!current()) return;
          status("question-history-status", note, "success");
          await load(nextOffset);
        } catch (error) {
          if (current()) status("question-history-status", error.message, "error");
        } finally {
          mutating = false;
          if (current()) button.disabled = previous.disabled = next.disabled = false;
        }
      }
      resultList(target, data.questions, (parent, item) => {
        const entry = element("article", null, "row question-record");
        const content = element("div");
        content.append(element("small", time(item.created_at)), element("p", item.question, "text-block"));
        const path = "/questions/" + encodeURIComponent(item.id);
        const actions = element("div", null, "actions");
        const copy = element("button", "复制", "subtle");
        copy.type = "button";
        copy.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(item.question);
            if (current()) status("question-history-status", "已复制问题。", "success");
          } catch (_) {
            if (current()) status("question-history-status", "无法访问剪贴板，请选中问题手动复制。", "error");
          }
        });
        const edit = element("button", "编辑", "subtle");
        edit.type = "button";
        const editor = element("form", null, "form-stack question-editor");
        editor.hidden = true;
        const label = element("label", "编辑问题");
        const field = element("textarea");
        field.name = "question";
        field.required = true;
        field.maxLength = 2000;
        field.rows = 4;
        label.append(field);
        const controls = element("div", null, "actions");
        const save = element("button", "保存修改", "primary");
        save.type = "submit";
        const cancel = element("button", "取消", "subtle");
        cancel.type = "button";
        controls.append(save, cancel);
        editor.append(label, controls);
        edit.addEventListener("click", () => {
          field.value = item.question;
          editor.hidden = false;
          edit.hidden = true;
          status("question-history-status", "");
          field.focus();
        });
        cancel.addEventListener("click", () => {
          editor.hidden = true;
          edit.hidden = false;
          edit.focus();
        });
        editor.addEventListener("submit", event => {
          event.preventDefault();
          const question = field.value.trim();
          if (!question) {
            status("question-history-status", "请输入问题正文。", "error");
            field.focus();
            return;
          }
          changeRecord(save, path + "/edit", {question}, "提问记录已更新。", offset);
        });
        const remove = element("button", "删除", "subtle");
        remove.type = "button";
        remove.addEventListener("click", () => {
          if (mutating || !window.confirm("删除这条提问记录？")) return;
          changeRecord(remove, path + "/delete", {}, "提问记录已删除。",
            data.questions.length === 1 ? previousOffset : offset);
        });
        content.append(editor);
        actions.append(copy, edit, remove);
        entry.append(content, actions);
        parent.append(entry);
      }, query ? "没有匹配的提问记录。" : "暂无提问记录。");
      previous.hidden = offset === 0;
      next.hidden = data.next_offset === null;
      page.textContent = "第 " + (Math.floor(offset / pageSize) + 1) + " 页";
      page.hidden = data.questions.length === 0;
      previous.disabled = next.disabled = false;
      previous.onclick = () => go(previousOffset);
      next.onclick = () => go(data.next_offset);
    } catch (error) {
      if (current()) message(target, error.message, true);
    }
  }

  function search() {
    query = formValue(filters, "q").trim();
    status("question-history-status", "");
    load();
  }
  filters.addEventListener("submit", event => {
    event.preventDefault();
    search();
  });
  filters.elements.limit.addEventListener("change", search);

  return {load, leave, reset() {
    leave();
    query = "";
    filters.reset();
  }};
}
