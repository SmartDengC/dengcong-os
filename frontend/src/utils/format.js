const LOCAL_DATETIME_RE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
const NAIVE_ISO_RE = /T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/;

const beijingFormatter = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

export function formatBeijingTime(text) {
  if (!text) return "—";
  const value = String(text).trim();
  if (!value) return "—";
  if (LOCAL_DATETIME_RE.test(value)) return value;
  const normalized = NAIVE_ISO_RE.test(value) ? `${value}Z` : value;
  const date = new Date(normalized);
  return Number.isNaN(date.valueOf()) ? "—" : beijingFormatter.format(date);
}

export function todayBeijingDate() {
  return formatBeijingTime(new Date().toISOString()).slice(0, 10);
}

export function modeLabel(mode) {
  return mode === "twin" ? "数字分身" : "辅助决策";
}

export function modeTone(mode) {
  return mode === "twin" ? "warning" : "primary";
}

export function shortId(text, length = 12) {
  if (!text) return "—";
  const value = String(text);
  return value.length > length ? value.slice(0, length) : value;
}

export const SOURCE_NAMES = {
  cognition: "认知",
  memory: "记忆",
  knowledge: "知识",
  web_search: "联网搜索",
};

export function sourceLabel(key) {
  return SOURCE_NAMES[key] || key;
}

export const ANALYSIS_STATUS_LABELS = {
  unanalysed: "未分析",
  queued: "排队中",
  running: "分析中",
  candidate: "已生成候选",
  no_change: "无需修改",
  insufficient_evidence: "证据不足",
  failed: "分析失败",
  interrupted: "分析中断",
};

export const ANALYSIS_STATUS_OPTIONS = Object.entries(ANALYSIS_STATUS_LABELS).map(
  ([value, label]) => ({ value, label }),
);

export function analysisStatusLabel(value) {
  if (!value) return "—";
  return ANALYSIS_STATUS_LABELS[value] || value;
}

export function analysisStatusTone(value) {
  if (value === "candidate") return "success";
  if (value === "queued" || value === "running") return "primary";
  if (value === "insufficient_evidence") return "warning";
  if (value === "failed" || value === "interrupted") return "danger";
  return "neutral";
}

export const COGNITION_SOURCE_MODE_LABELS = {
  managed: "受管模式",
  legacy: "旧版 Skill",
};

export function cognitionSourceModeLabel(value) {
  if (!value) return "—";
  return COGNITION_SOURCE_MODE_LABELS[value] || value;
}

export const COGNITION_OPERATION_LABELS = {
  bootstrap: "初始化",
  publish: "发布",
  rollback: "回滚",
};

export function cognitionOperationLabel(value) {
  if (!value) return "—";
  return COGNITION_OPERATION_LABELS[value] || value;
}

export const COGNITION_SECTION_STATUS_LABELS = {
  legacy_unreviewed: "旧版未审核",
};

export function cognitionSectionStatusLabel(value) {
  if (!value) return "—";
  return COGNITION_SECTION_STATUS_LABELS[value] || STATUS_LABELS[value] || value;
}

export const PROPOSAL_STATUS_OPTIONS = [
  { value: "pending_review", label: "待审核" },
  { value: "approved_pending_publication", label: "待发布" },
  { value: "published", label: "曾发布" },
  { value: "rejected", label: "已拒绝" },
  { value: "stale", label: "已过期" },
];

export function effectiveStatusLabel(record) {
  if (!record || record.status !== "published") return "否";
  if (record.effective_status === "active") return "是";
  if (record.effective_status === "inactive") return "否";
  return "待核验";
}

export function effectiveStatusTone(record) {
  if (!record || record.status !== "published") return "neutral";
  if (record.effective_status === "active") return "success";
  if (record.effective_status === "inactive") return "neutral";
  return "warning";
}

export function reviewActionLabel(action) {
  if (action === "approve") return "批准";
  if (action === "reject") return "拒绝";
  return "基线失效";
}

export function reviewActionTone(action) {
  if (action === "approve") return "success";
  if (action === "reject") return "danger";
  return "warning";
}

export const GOVERNANCE_CONFIRM_LABELS = {
  publish: "确认发布",
  activate: "确认生效",
  withdraw: "确认撤销",
  recover: "确认恢复",
};

export const GOVERNANCE_RECEIPT_MESSAGES = {
  cancelled: "未完成的操作已取消。",
  published_pending_activation: "已发布，尚未生效。请单独确认生效。",
  activated: "正式认知已切换。",
  withdrawn: "已撤销待生效版本。",
};

export const MEMORY_KIND_LABELS = {
  decision: "历史决策",
  experience: "经历",
  feedback: "反馈",
};

export const MEMORY_KIND_OPTIONS = Object.entries(MEMORY_KIND_LABELS).map(
  ([value, label]) => ({ value, label }),
);

export function memoryKindLabel(kind) {
  if (!kind) return "—";
  return MEMORY_KIND_LABELS[kind] || kind;
}

export function memoryKindTone(kind) {
  if (kind === "decision") return "primary";
  if (kind === "feedback") return "warning";
  return "neutral";
}

export function formatEvalRate(rate) {
  if (!rate) return "未评估";
  if (rate.value !== null && rate.value !== undefined) {
    return `${(100 * rate.value).toFixed(1)}%（${rate.numerator}/${rate.denominator}）`;
  }
  return `未评估（${rate.numerator}/${rate.denominator}）`;
}

export const STATUS_LABELS = {
  active: "生效中",
  published_pending_activation: "待生效",
  withdrawn: "已撤销",
  historical: "历史版本",
  ok: "正常",
  unavailable: "不可用",
  degraded: "部分可用",
  not_tested: "未探测",
  not_configured: "未配置",
  recovery_required: "需恢复",
  skipped: "已跳过",
  empty: "无匹配",
  pending_review: "待审核",
  approved_pending_publication: "待发布",
  published: "曾发布",
  rejected: "已拒绝",
  stale: "已过期",
  ...ANALYSIS_STATUS_LABELS,
};

export function statusLabel(value) {
  if (!value) return "—";
  return STATUS_LABELS[value] || value;
}

export function statusTone(value) {
  if (value === "ok" || value === "active" || value === "candidate") return "success";
  if (value === "queued" || value === "running") return "primary";
  if (
    value === "unavailable" ||
    value === "recovery_required" ||
    value === "rejected" ||
    value === "failed" ||
    value === "interrupted"
  ) {
    return "danger";
  }
  if (
    value === "degraded" ||
    value === "not_configured" ||
    value === "pending_review" ||
    value === "approved_pending_publication" ||
    value === "published_pending_activation" ||
    value === "insufficient_evidence"
  ) {
    return "warning";
  }
  return "neutral";
}

export function confidenceLabel(value) {
  const map = { high: "高", medium: "中", low: "低" };
  return map[value] || value || "—";
}

export function webSearchNote(source) {
  if (!source) return "";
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

export function safeExternalUrl(href) {
  if (!href) return null;
  try {
    const url = new URL(href);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
      return null;
    }
    return url.href;
  } catch {
    return null;
  }
}

/**
 * Splits inline enumerated points like "（1）... (2)... (3)..." or "第一点、... 第二点、..."
 * identically to DengCong OS legacy decisions.js, preserving inline code spans.
 */
function splitListLine(line) {
  const marker =
    /(`+)[^`]*\1|(^|[\s：:。；;！？!?])(?:[（(]([1-9]\d?)[)）]|([1-9]\d?)(?:[、．)]|\.(?=\s))|第([一二三四五六七八九十]|[1-9]\d?)点[、：:.．]?|(•))/g;
  const points = [];
  for (const match of line.matchAll(marker)) {
    const [token, code, boundary, parenthesized, numbered, ordinal, bullet] = match;
    if (code) continue;
    const num = parenthesized || numbered || ordinal;
    const chineseNumber = "一二三四五六七八九十".indexOf(num);
    points.push({
      start: match.index + boundary.length,
      end: match.index + token.length,
      number: bullet ? null : chineseNumber >= 0 ? chineseNumber + 1 : Number(num),
    });
  }
  if (!points.length) return [line];
  const lead = line.slice(0, points[0].start).trimEnd();
  if (lead.trim() && points.length < 2) return [line];
  if (
    !points.every((point, i) =>
      i === 0 ||
      (point.number === null
        ? points[i - 1].number === null
        : points[i - 1].number !== null && point.number === points[i - 1].number + 1),
    )
  ) {
    return [line];
  }
  const items = points.map((point, i) => line.slice(point.end, points[i + 1]?.start).trim());
  if (items.some((item) => !item)) return [line];
  return [
    ...(lead.trim() ? [lead] : []),
    ...items.map((item, i) => `${points[i].number === null ? "-" : `${points[i].number}.`} ${item}`),
  ];
}

export function parseInlineTokens(text) {
  if (!text) return [];
  const parts = String(text).split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/);
  return parts
    .map((part, index) => {
      if (!part) return null;
      if (index % 2 === 0) return { type: "text", text: part };
      if (part.startsWith("`")) return { type: "code", text: part.slice(1, -1) };
      return { type: "strong", text: part.slice(2, -2) };
    })
    .filter(Boolean);
}

/**
 * Pure-data Markdown block parser (zero HTML rendering) mirroring decisions.js.
 */
export function parseConclusion(value) {
  if (!value) return [];
  const heading = /^\s*(#{1,6})\s+(.+)$/;
  const listItem = /^\s*([-+*]|\d+[.)])\s+(.+)$/;
  const fence = /^\s*```/;
  let inCode = false;
  const lines = String(value)
    .split(/\r?\n/)
    .flatMap((line) => {
      if (fence.test(line)) {
        inCode = !inCode;
        return [line];
      }
      return inCode || heading.test(line) || line.includes("|") ? [line] : splitListLine(line);
    });

  const cells = (line) =>
    line
      .trim()
      .replace(/^\||(?<!\\)\|$/g, "")
      .split(/(?<!\\)\|/)
      .map((cell) => cell.trim().replace(/\\\|/g, "|"));

  const tableStart = (i) => {
    if (!lines[i]?.includes("|") || !lines[i + 1]?.includes("|")) return false;
    const separators = cells(lines[i + 1]);
    return (
      separators.length === cells(lines[i]).length &&
      separators.every((cell) => /^:?-{3,}:?$/.test(cell))
    );
  };

  const blocks = [];
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const title = heading.exec(line);
    const item = listItem.exec(line);

    if (fence.test(line)) {
      const code = [];
      for (i++; i < lines.length && !fence.test(lines[i]); i++) {
        code.push(lines[i]);
      }
      if (i < lines.length) i++;
      blocks.push({ type: "code", text: code.join("\n") });
    } else if (title) {
      blocks.push({
        type: "heading",
        level: Math.min(6, title[1].length + 3),
        tokens: parseInlineTokens(title[2]),
      });
      i++;
    } else if (tableStart(i)) {
      const headers = cells(lines[i]).map((cell) => parseInlineTokens(cell));
      const rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && !tableStart(i); i++) {
        const rowCells = cells(lines[i]);
        if (rowCells.length !== headers.length) break;
        rows.push(rowCells.map((cell) => parseInlineTokens(cell)));
      }
      blocks.push({ type: "table", headers, rows });
    } else if (item) {
      const ordered = /^\d/.test(item[1]);
      const start = ordered ? parseInt(item[1], 10) : 1;
      const items = [];
      for (; i < lines.length; i++) {
        const next = listItem.exec(lines[i]);
        if (!next || /^\d/.test(next[1]) !== ordered) break;
        items.push(parseInlineTokens(next[2]));
      }
      blocks.push({ type: "list", ordered, start, items });
    } else {
      const paragraph = [line];
      for (
        i++;
        i < lines.length &&
        lines[i].trim() &&
        !heading.test(lines[i]) &&
        !listItem.test(lines[i]) &&
        !fence.test(lines[i]) &&
        !tableStart(i);
        i++
      ) {
        paragraph.push(lines[i]);
      }
      blocks.push({
        type: "paragraph",
        tokens: parseInlineTokens(paragraph.join("\n")),
      });
    }
  }
  return blocks;
}
