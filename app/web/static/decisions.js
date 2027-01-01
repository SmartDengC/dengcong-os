import {api, bindForm, latest, revisionKey, sessionGuard} from "./api.js";
import {createSpeakButton} from "./read-aloud.js";
import {byId, checked, clear, detail, element, formValue, message, meta, mode, pill, resultList,
        row, rowButton, short, status, time} from "./ui.js";

function cleanForSpeech(text) {
  return String(text || "")
    .replace(/```[\s\S]*?```/g, "")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .trim();
}

function splitListLine(line) {
  const marker = /(`+)[^`]*\1|(^|[\s：:。；;！？!?])(?:[（(]([1-9]\d?)[)）]|([1-9]\d?)(?:[、．)]|\.(?=\s))|第([一二三四五六七八九十]|[1-9]\d?)点[、：:.．]?|(•))/g;
  const points = [];
  for (const match of line.matchAll(marker)) {
    const [token, code, boundary, parenthesized, numbered, ordinal, bullet] = match;
    if (code) continue;
    const number = parenthesized || numbered || ordinal;
    const chineseNumber = "一二三四五六七八九十".indexOf(number);
    points.push({start: match.index + boundary.length, end: match.index + token.length,
      number: bullet ? null : chineseNumber >= 0 ? chineseNumber + 1 : Number(number)});
  }
  if (!points.length) return [line];
  const lead = line.slice(0, points[0].start).trimEnd();
  // Require a sequence for inline markers so an isolated "(1)" remains prose.
  if (lead.trim() && points.length < 2) return [line];
  if (!points.every((point, i) => i === 0 || (point.number === null
    ? points[i - 1].number === null : points[i - 1].number !== null && point.number === points[i - 1].number + 1))) {
    return [line];
  }
  const items = points.map((point, i) => line.slice(point.end, points[i + 1]?.start).trim());
  if (items.some(item => !item)) return [line];
  return [...(lead.trim() ? [lead] : []),
    ...items.map((item, i) => `${points[i].number === null ? "-" : points[i].number + "."} ${item}`)];
}

export function createDecisions(navigate, readAloud = null) {
  const state = {historyRun: null, next: null, abort: null};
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
    const heading = /^\s*(#{1,6})\s+(.+)$/;
    const listItem = /^\s*([-+*]|\d+[.)])\s+(.+)$/;
    const fence = /^\s*```/;
    let inCode = false;
    const lines = value.split(/\r?\n/).flatMap(line => {
      if (fence.test(line)) {
        inCode = !inCode;
        return [line];
      }
      return inCode || heading.test(line) || line.includes("|") ? [line] : splitListLine(line);
    });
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

  function judgment(target, data) {
    clear(target);
    const analysis = data.judgment;
    const keyPrefix = `wb:${data.run_id || data.draft_id || "result"}`;
    const speakAction = (text, label, sourceKey) => readAloud?.toggle(text, label, sourceKey);
    const pointDefs = [["rationale", "理由"], ["risks", "风险"], ["alternatives", "备选方案"], ["uncertainties", "不确定性"]];
    const fullParts = [];
    if (data.inputs?.question) fullParts.push(`原始问题：${cleanForSpeech(data.inputs.question)}`);
    if (analysis.conclusion) fullParts.push(`结论：${cleanForSpeech(analysis.conclusion)}`);
    for (const [key, name] of pointDefs) {
      if (analysis[key]?.length) fullParts.push(`${name}：${analysis[key].map(cleanForSpeech).join("；")}`);
    }
    const topRow = element("div", null, "dc-heading-row");
    topRow.style.marginBlockStart = "0";
    topRow.append(pill(data.mode === "twin" ? "模拟，非本人实际决定" : "辅助分析"));
    if (readAloud && fullParts.length) {
      topRow.append(createSpeakButton(fullParts.join("\n\n"), "全文", `${keyPrefix}:full`,
        {onClick: speakAction, showText: true, buttonText: "朗读全文"}));
    }
    target.append(topRow);
    const conclusionHead = element("div", null, "dc-heading-row");
    conclusionHead.append(element("h3", "结论"));
    if (readAloud && analysis.conclusion) {
      conclusionHead.append(createSpeakButton(cleanForSpeech(analysis.conclusion), "结论",
        `${keyPrefix}:conclusion`, {onClick: speakAction}));
    }
    target.append(conclusionHead, conclusion(analysis.conclusion));
    for (const [key, name] of pointDefs) {
      if (!analysis[key]?.length) continue;
      const section = element("details", null, "detail");
      section.open = key === "rationale" || key === "risks";
      const list = element("ul", null, "decision-points");
      for (const point of analysis[key]) {
        const item = element("li");
        item.append(conclusion(point));
        list.append(item);
      }
      const summary = element("summary");
      const summaryText = element("span", name);
      summary.append(summaryText);
      if (readAloud) {
        summary.classList.add("has-speak");
        summary.append(createSpeakButton(analysis[key].map(cleanForSpeech).join("\n\n"), name,
          `${keyPrefix}:${key}`, {onClick: speakAction}));
      }
      section.append(summary, list);
      target.append(section);
    }
    const questionNode = detail(target, "原始问题", data.inputs?.question);
    const questionSummary = questionNode?.querySelector("summary");
    if (readAloud && data.inputs?.question && questionSummary) {
      questionSummary.classList.add("has-speak");
      questionSummary.append(createSpeakButton(cleanForSpeech(data.inputs.question), "原始问题",
        `${keyPrefix}:question`, {onClick: speakAction}));
    }
    const evidence = element("details", null, "detail");
    evidence.append(element("summary", "证据来源"));
    for (const [key, source] of Object.entries(data.sources)) {
      row(evidence, sourceNames[key] || key, source.items.length + " 条", pill(source.status));
      if (key === "web_search") {
        const note = webSearchNote(source);
        if (note) evidence.append(element("p", note, "metadata"));
      }
      for (const item of source.items) {
        const itemDetail = detail(evidence,
          item.id + " · " + (item.source?.heading || item.source?.filename || item.source?.title || item.kind),
          item.text + (item.truncated ? "\n（文本已截断）" : ""));
        if (key === "web_search") webSourceLink(itemDetail, item.source?.url);
      }
    }
    const metadata = element("details", null, "detail");
    metadata.append(element("summary", "运行信息"));
    meta(metadata, [["置信度", analysis.confidence], ["保存状态", data.run_id ? "已保存" : "未保存"],
      ["运行 ID", data.run_id], ["使用版本", data.sources.cognition?.version?.version_id],
      ["认知哈希", data.sources.cognition?.version?.content_sha256 || data.cognition_hash]]);
    target.append(evidence, metadata);
  }
  function showFeedback(target, runId) {
    const form = byId("decision-feedback-template").content.firstElementChild.cloneNode(true);
    const notice = form.querySelector("[role='status']");
    const open = form.querySelector("button[type='button']");
    form.elements.occurred_on.value = time(new Date().toISOString()).slice(0, 10);
    target.replaceChildren(form);
    bindForm(form, async (form, current) => {
      const payload = {title: formValue(form, "title"), feedback: formValue(form, "feedback"),
        occurred_on: formValue(form, "occurred_on"), confirmed: checked(form, "confirmed"), run_id: runId};
      payload.request_id = revisionKey(form, payload);
      notice.textContent = "正在提交反馈…";
      notice.dataset.state = "";
      open.hidden = true;
      const result = await api("/feedback", payload);
      if (!current()) return;
      notice.textContent = "反馈已提交，等待审核。";
      notice.dataset.state = "success";
      open.hidden = false;
      open.onclick = () => navigate("feedback", result.id);
    }, (error) => {
      notice.textContent = error.code === "forbidden"
        ? "当前无法提交反馈。请检查系统运维中的反馈与认知进化开关。" : error.message;
      notice.dataset.state = "error";
    }, () => {
      const current = sessionGuard();
      return () => current() && form.isConnected;
    });
    return form;
  }
  async function history(offset = 0) {
    const current = latest("history-list");
    if (!state.historyRun) message(byId("history-detail"), "选择一条运行查看详情。");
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
    const current = latest("history-detail");
    state.historyRun = null;
    byId("history-feedback").replaceChildren();
    const target = byId("history-detail");
    message(target, "正在读取运行详情…");
    try {
      const result = await api("/decisions/" + id);
      if (!current()) return;
      judgment(target, result);
      state.historyRun = id;
      showFeedback(byId("history-feedback"), id);
      if (window.location.pathname === "/history/legacy") {
        try {
          window.history.replaceState({}, "", "/history/legacy?run_id=" + encodeURIComponent(id));
        } catch (_) { /* ignore history restrictions */ }
      }
    } catch (error) { if (current()) message(target, error.message, true); }
  }
  function showDecisionResult(result) {
    byId("decision-result-panel").hidden = false;
    judgment(byId("decision-result"), result);
    const actions = byId("decision-result-actions");
    const feedback = byId("decision-feedback");
    actions.replaceChildren();
    feedback.replaceChildren();
    status("decision-save-status", "");
    if (result.run_id) {
      status("decision-save-status", "结果已保存。", "success");
      const form = showFeedback(feedback, result.run_id);
      const button = element("button", "填写反馈", "subtle");
      button.type = "button";
      button.addEventListener("click", () => form.elements.title.focus());
      actions.append(button);
      return;
    }
    if (!result.draft_id) return;
    status("decision-save-status", "保存结果后可填写反馈。");
    const button = element("button", "保存本次结果", "primary");
    button.type = "button";
    actions.append(button);
    button.addEventListener("click", async () => {
      button.disabled = true;
      status("decision-save-status", "正在保存…");
      try {
        const saved = await api("/decisions/drafts/" + result.draft_id + "/save", {authorize_save: true});
        if (!button.isConnected) return;
        const restoreFocus = !byId("view-decision").hidden &&
          [button, document.body].includes(document.activeElement);
        showDecisionResult(saved);
        if (restoreFocus) actions.querySelector("button").focus();
      } catch (error) {
        if (!button.isConnected) return;
        const text = error.code === "decision_draft_unavailable" ? "本次未保存结果已不可用。请核对问题后重新运行。"
          : error.code === "forbidden" ? "当前无法保存。请检查系统运维中的认知进化开关。" : error.message;
        status("decision-save-status", text, "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  bindForm("decision-form", async (form, current) => {
    const save = checked(form, "save");
    const payload = {question: formValue(form, "question"), mode: formValue(form, "mode"),
      keywords: formValue(form, "keywords").split(/[,，]/u).map((item) => item.trim()).filter(Boolean),
      include_knowledge: checked(form, "include_knowledge"), enable_web_search: checked(form, "enable_web_search"),
      save_run: save, prepare_save: !save,
      authorize_save: save, authorize_model: checked(form, "consent")};
    if (save) payload.request_id = revisionKey(form, payload);
    payload.submission_id = crypto.randomUUID();
    form.elements.consent.checked = false;
    state.abort = new AbortController();
    byId("cancel-decision").hidden = false;
    status("decision-status", "正在运行决策…");
    try {
      const result = await api("/decisions", payload, state.abort.signal);
      if (!current() || state.abort.signal.aborted) return;
      if (save) form.elements.save.checked = false;
      showDecisionResult(result);
      status("decision-status", "");
      if (!byId("view-decision").hidden) byId("decision-result-title").focus();
    } finally {
      if (current()) {
        state.abort = null; byId("cancel-decision").hidden = true;
      }
    }
  }, (error) => {
    const text = error.name === "AbortError" ? "已停止等待。可在提问记录中核对提交情况。"
      : error.code === "forbidden" ? "当前无法运行。请检查系统运维中的模型授权与相关功能开关。" : error.message;
    status("decision-status", text, "error");
  });
  byId("cancel-decision").addEventListener("click", () => state.abort?.abort());
  byId("history-next").addEventListener("click", () => history(state.next ?? 0));
  byId("history-open-pymold")?.addEventListener("click", () => {
    navigate("history", state.historyRun || undefined, {legacy: false});
  });

  function reset() {
    state.abort?.abort();
    state.abort = null;
    state.historyRun = state.next = null;
    status("decision-status", "");
    status("decision-save-status", "");
    byId("cancel-decision").hidden = true;
    byId("decision-options").open = false;
    byId("decision-result-panel").hidden = true;
    for (const id of ["decision-result", "decision-result-actions", "decision-feedback", "history-feedback"]) clear(byId(id));
    byId("history-next").hidden = true;
  }
  return {history, loadHistoryDetail, renderHistoryList, reset};
}
