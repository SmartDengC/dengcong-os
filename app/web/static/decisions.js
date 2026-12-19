import {api, bindForm, latest, revisionKey, sessionGuard} from "./api.js";
import {byId, checked, clear, detail, element, formValue, message, meta, mode, pill, resultList,
        row, rowButton, short, status, time} from "./ui.js";

export function createDecisions(navigate) {
  const state = {run: null, next: null, abort: null};
  const QUESTION_PAGE_SIZE = 20;
  let questionHistoryLoad;
  const sourceNames = {cognition: "认知", memory: "记忆", knowledge: "知识", web_search: "联网搜索"};
  function webSearchNote(source) {
    if (source.status === "empty") return "没有找到相关网页。";
    if (source.status !== "unavailable") return "";
    const reason = source.version?.error;
    if (reason === "unsupported_provider") return "联网搜索需要配置 DeepSeek 官方 API。";
    if (reason === "timeout") return "DeepSeek 搜索超时，本次未纳入网页证据。";
    const code = source.version?.http_status;
    if (code === 401) return "DeepSeek 搜索鉴权失败，请检查 API Key。";
    if (code === 402) return "DeepSeek 搜索账户余额不足。";
    if (code === 429) return "DeepSeek 搜索请求过多，请稍后重试。";
    return "联网搜索暂不可用，本次未纳入网页证据。";
  }

  function webSourceLink(container, href) {
    if (!container || !href) return;
    let url;
    try { url = new URL(href); } catch (_) { return; }
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return;
    const link = element("a", "打开来源网页");
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    container.append(link);
  }
  function renderHistoryList(target, runs) {
    resultList(target, runs, (parent, run) => {
      rowButton(parent, mode(run.mode), time(run.created_at) + " · " + short(run.cognition_git_commit || run.run_id), () => {
        navigate("history", run.run_id);
      });
    }, "没有已保存的决策。");
  }
  function conclusion(value) {
    const container = element("div", null, "conclusion");
    const lines = value.split(/\r?\n/);
    const heading = /^\s*(#{1,6})\s+(.+)$/;
    const listItem = /^\s*([-+*]|\d+[.)])\s+(.+)$/;
    const fence = /^\s*```/;
    const cells = (line) => line.trim().replace(/^\||(?<!\\)\|$/g, "").split(/(?<!\\)\|/)
      .map((cell) => cell.trim().replace(/\\\|/g, "|"));
    function inline(tag, text) {
      const node = element(tag);
      text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/).forEach((part, index) => {
        if (index % 2 === 0) node.append(document.createTextNode(part));
        else if (part.startsWith("`")) node.append(element("code", part.slice(1, -1)));
        else node.append(element("strong", part.slice(2, -2)));
      });
      return node;
    }
    const tableStart = (i) => {
      if (!lines[i]?.includes("|") || !lines[i + 1]?.includes("|")) return false;
      const separators = cells(lines[i + 1]);
      return separators.length === cells(lines[i]).length && separators.every((cell) => /^:?-{3,}:?$/.test(cell));
    };
    for (let i = 0; i < lines.length;) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      const title = heading.exec(line);
      const item = listItem.exec(line);
      if (fence.test(line)) {
        const code = [];
        for (i++; i < lines.length && !fence.test(lines[i]); i++) code.push(lines[i]);
        if (i < lines.length) i++;
        const block = element("pre");
        block.append(element("code", code.join("\n")));
        container.append(block);
      } else if (title) {
        container.append(inline("h" + Math.min(6, title[1].length + 3), title[2]));
        i++;
      } else if (tableStart(i)) {
        const headings = cells(line);
        const wrap = element("div", null, "conclusion-table");
        wrap.tabIndex = 0;
        wrap.setAttribute("role", "region");
        wrap.setAttribute("aria-label", "结论表格");
        const table = element("table");
        const header = table.createTHead().insertRow();
        for (const name of headings) {
          const cell = inline("th", name);
          cell.scope = "col";
          header.append(cell);
        }
        const body = table.createTBody();
        for (i += 2; i < lines.length && lines[i].includes("|") && !tableStart(i); i++) {
          const row = cells(lines[i]);
          if (row.length !== headings.length) break;
          body.insertRow().append(...row.map((value) => inline("td", value)));
        }
        wrap.append(table);
        container.append(wrap);
      } else if (item) {
        const ordered = /^\d/.test(item[1]);
        const list = element(ordered ? "ol" : "ul");
        if (ordered) list.start = parseInt(item[1], 10);
        for (; i < lines.length; i++) {
          const next = listItem.exec(lines[i]);
          if (!next || /^\d/.test(next[1]) !== ordered) break;
          list.append(inline("li", next[2]));
        }
        container.append(list);
      } else {
        const paragraph = [line];
        for (i++; i < lines.length && lines[i].trim() && !heading.test(lines[i]) &&
             !listItem.test(lines[i]) && !fence.test(lines[i]) && !tableStart(i); i++) {
          paragraph.push(lines[i]);
        }
        container.append(inline("p", paragraph.join("\n")));
      }
    }
    return container;
  }

  function judgment(target, data, saved = Boolean(data.run_id)) {
    clear(target);
    const analysis = data.judgment;
    target.append(pill(data.mode === "twin" ? "模拟，非本人实际决定" : "辅助分析"));
    if (data.inputs?.question) {
      target.append(element("h3", "原始问题"), element("p", data.inputs.question, "text-block"));
    }
    target.append(element("h3", "结论"), conclusion(analysis.conclusion));
    meta(target, [["置信度", analysis.confidence], ["保存状态", saved ? "已保存" : "未保存"],
      ["运行 ID", data.run_id], ["使用版本", data.sources.cognition?.version?.version_id],
      ["认知哈希", data.sources.cognition?.version?.content_sha256 || data.cognition_hash]]);
    for (const [key, name] of [["rationale", "理由"], ["alternatives", "备选方案"], ["risks", "风险"], ["uncertainties", "不确定性"]]) {
      if (analysis[key]?.length) detail(target, name, analysis[key].join("\n"));
    }
    target.append(element("h3", "证据来源"));
    for (const [key, source] of Object.entries(data.sources)) {
      row(target, sourceNames[key] || key, source.items.length + " 条", pill(source.status));
      if (key === "web_search") {
        const note = webSearchNote(source);
        if (note) target.append(element("p", note, "metadata"));
      }
      for (const item of source.items) {
        const itemDetail = detail(target,
          item.id + " · " + (item.source?.heading || item.source?.filename || item.source?.title || item.kind),
          item.text + (item.truncated ? "\n（文本已截断）" : ""));
        if (key === "web_search") webSourceLink(itemDetail, item.source?.url);
      }
    }
  }
  async function history(offset = 0) {
    const current = latest("history-list");
    if (!state.run) message(byId("history-detail"), "选择一条运行查看详情。");
    const target = byId("history-list");
    message(target, "正在读取历史…");
    try {
      const result = await api("/decisions?limit=20&offset=" + offset);
      if (!current()) return;
      resultList(target, result.runs, (node, item) => rowButton(node, mode(item.mode),
        time(item.created_at) + " · " + short(item.run_id), () => loadHistoryDetail(item.run_id)), "没有已保存的决策。");
      state.next = result.next_offset;
      byId("history-next").hidden = state.next === null;
    } catch (error) { if (current()) message(target, error.message, true); }
  }
  async function loadHistoryDetail(id) {
    latest("feedback-save");
    const current = latest("history-detail");
    state.run = null;
    const form = byId("feedback-form");
    form.reset(); form.hidden = true;
    status("feedback-status", "");
    byId("open-feedback").hidden = true;
    byId("open-feedback").onclick = null;
    const target = byId("history-detail");
    message(target, "正在读取运行详情…");
    try {
      const result = await api("/decisions/" + id);
      if (!current()) return;
      judgment(target, result);
      state.run = id;
      form.elements.occurred_on.value = new Intl.DateTimeFormat("sv-SE").format(new Date());
      form.hidden = false;
    } catch (error) { if (current()) message(target, error.message, true); }
  }
  function showDecisionResult(result) {
    const target = byId("decision-result");
    judgment(target, result);
    if (!result.draft_id && !result.run_id) return;

    const actions = element("div", null, "actions");
    const button = element("button", result.run_id ? "提交反馈" : "保存本次结果", "subtle");
    const notice = element("p", null, "status");
    notice.setAttribute("role", "status");
    button.type = "button";
    actions.append(button, notice);
    target.prepend(actions);
    button.addEventListener("click", async () => {
      if (result.run_id) {
        navigate("history", result.run_id);
        return;
      }
      button.disabled = true;
      notice.textContent = "正在保存…";
      try {
        const saved = await api("/decisions/drafts/" + result.draft_id + "/save", {authorize_save: true});
        if (actions.isConnected) {
          showDecisionResult(saved);
          status("decision-status", "结果已保存。可直接提交反馈。", "success");
        }
      } catch (error) {
        notice.textContent = error.message;
        notice.dataset.state = "error";
      } finally {
        button.disabled = false;
      }
    });
  }

  async function loadQuestionHistory(offset = 0) {
    questionHistoryLoad?.abort();
    const load = new AbortController();
    questionHistoryLoad = load;
    const target = byId("question-history-list");
    const prev = byId("question-history-prev"), next = byId("question-history-next");
    prev.hidden = next.hidden = true;
    message(target, "正在读取提问记录…");
    try {
      const data = await api("/questions?limit=" + QUESTION_PAGE_SIZE + "&offset=" + offset, undefined, load.signal);
      if (load.signal.aborted) return;
      const previousOffset = Math.max(0, offset - QUESTION_PAGE_SIZE);
      resultList(target, data.questions, (parent, item) => {
        const entry = element("article", null, "row");
        const remove = element("button", "删除", "subtle");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!window.confirm("删除这条提问记录？")) return;
          const current = sessionGuard();
          remove.disabled = true;
          try {
            await api("/questions/" + item.id + "/delete", {});
            if (!current() || load.signal.aborted) return;
            status("question-history-status", "提问记录已删除。", "success");
            await loadQuestionHistory(data.questions.length === 1 ? previousOffset : offset);
          } catch (error) {
            if (current()) status("question-history-status", error.message, "error");
            remove.disabled = false;
          }
        });
        const content = element("div");
        content.append(element("small", time(item.created_at)), element("p", item.question, "text-block"));
        entry.append(content, remove);
        parent.append(entry);
      }, "暂无提问记录。");
      prev.hidden = offset === 0;
      next.hidden = data.next_offset === null;
      prev.onclick = () => loadQuestionHistory(previousOffset);
      next.onclick = () => loadQuestionHistory(data.next_offset);
    } catch (error) {
      if (!load.signal.aborted) message(target, error.message, true);
    }
  }

  byId("question-history").addEventListener("toggle", () => {
    if (byId("question-history").open) {
      status("question-history-status", "");
      loadQuestionHistory();
    }
  });
  bindForm("decision-form", async (form, current) => {
    const save = checked(form, "save");
    const payload = {question: formValue(form, "question"), mode: formValue(form, "mode"),
      keywords: formValue(form, "keywords").split(/[,，]/u).map((item) => item.trim()).filter(Boolean),
      include_knowledge: checked(form, "include_knowledge"), enable_web_search: checked(form, "enable_web_search"),
      save_run: save, prepare_save: !save,
      authorize_save: save, authorize_model: checked(form, "consent")};
    if (save) payload.request_id = revisionKey(form, payload);
    payload.submission_id = crypto.randomUUID();
    state.abort = new AbortController();
    byId("cancel-decision").hidden = false;
    status("decision-status", "正在运行决策…");
    try {
      const result = await api("/decisions", payload, state.abort.signal);
      if (!current() || state.abort.signal.aborted) return;
      showDecisionResult(result);
      status("decision-status", result.run_id ? "结果已保存。可在决策历史中查看。" : "决策完成。问题可在提问记录中查看。", "success");
    } finally {
      if (current()) {
        state.abort = null; byId("cancel-decision").hidden = true;
        if (byId("question-history").open) loadQuestionHistory();
      }
    }
  }, (error) => status("decision-status", error.name === "AbortError" ? "已停止等待。可在提问记录中核对提交情况。" : error.message, "error"));
  byId("cancel-decision").addEventListener("click", () => state.abort?.abort());
  byId("history-next").addEventListener("click", () => history(state.next ?? 0));
  bindForm("feedback-form", async (form, current) => {
    if (!state.run) return;
    const payload = {title: formValue(form, "title"), feedback: formValue(form, "feedback"), occurred_on: formValue(form, "occurred_on"),
      confirmed: checked(form, "confirmed"), run_id: state.run};
    payload.request_id = revisionKey(form, payload);
    const result = await api("/feedback", payload);
    if (!current()) return;
    status("feedback-status", "已保存反馈。", "success");
    const open = byId("open-feedback");
    open.hidden = false;
    open.onclick = () => navigate("feedback", result.id);
  }, (error) => status("feedback-status", error.message, "error"), () => latest("feedback-save"));


  function reset() {
    state.abort?.abort();
    state.abort = null;
    state.run = state.next = null;
    questionHistoryLoad?.abort();
    byId("question-history").open = false;
    clear(byId("question-history-list"));
    status("question-history-status", "");
    status("decision-status", "");
    status("feedback-status", "");
    byId("cancel-decision").hidden = true;
    byId("history-next").hidden = true;
    byId("open-feedback").onclick = null;
  }
  return {history, loadHistoryDetail, renderHistoryList, reset};
}
