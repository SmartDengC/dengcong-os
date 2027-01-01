import { safeExternalUrl } from "@/utils/format";

const HEADING_RE = /^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$/;
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`~]*)[^\n]*$/;
const HR_RE = /^ {0,3}(?:(\*[ \t]*){3,}|(-[ \t]*){3,}|(_[ \t]*){3,})$/;
const BLOCKQUOTE_RE = /^ {0,3}> ?/;
const LIST_ITEM_RE = /^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$/;
const TASK_RE = /^\[([ xX])\][ \t]+(.*)$/;
const HTML_COMMENT_RE = /<!--[\s\S]*?-->/g;
const TABLE_SEP_CELL_RE = /^:?-{1,}:?$/;
const TRAILING_PUNCT_RE = /[.,;:!?'")\]}]+$/;

function stripComments(line) {
  if (!line.includes("<!--")) return line;
  return line.replace(HTML_COMMENT_RE, "");
}

function splitTableCells(line) {
  return line
    .trim()
    .replace(/^\||(?<!\\)\|$/g, "")
    .split(/(?<!\\)\|/)
    .map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

function isTableStart(lines, index) {
  if (!lines[index]?.includes("|") || !lines[index + 1]?.includes("|")) return false;
  const headers = splitTableCells(lines[index]);
  const separators = splitTableCells(lines[index + 1]);
  return (
    headers.length > 0 &&
    separators.length === headers.length &&
    separators.every((cell) => TABLE_SEP_CELL_RE.test(cell))
  );
}

function tableAlignment(cell) {
  const left = cell.startsWith(":");
  const right = cell.endsWith(":");
  if (left && right) return "center";
  if (right) return "right";
  return "left";
}

function parseFrontmatter(lines) {
  if (lines[0]?.trim() !== "---") return null;
  let end = -1;
  for (let i = 1; i < Math.min(lines.length, 40); i++) {
    if (lines[i].trim() === "---") {
      end = i;
      break;
    }
  }
  if (end < 2) return null;
  const entries = [];
  for (let i = 1; i < end; i++) {
    const raw = lines[i];
    if (!raw.trim()) continue;
    const listItem = raw.match(/^[ \t]+-[ \t]+(.+)$/);
    if (listItem && entries.length) {
      const prev = entries[entries.length - 1];
      prev.value = prev.value ? `${prev.value}、${listItem[1].trim()}` : listItem[1].trim();
      continue;
    }
    const kv = raw.match(/^([A-Za-z0-9_\u4e00-\u9fff-]+)[ \t]*:[ \t]*(.*)$/);
    if (!kv) return null;
    entries.push({ key: kv[1], value: kv[2].trim().replace(/^["']|["']$/g, "") });
  }
  if (!entries.length) return null;
  return { entries, nextIndex: end + 1 };
}

function findClosingDelimiter(text, start, delim) {
  let pos = start;
  while (pos < text.length) {
    const idx = text.indexOf(delim, pos);
    if (idx === -1) return -1;
    if (text[idx - 1] !== "\\") return idx;
    pos = idx + 1;
  }
  return -1;
}

function readLinkDestination(text, openParenIndex) {
  let depth = 0;
  for (let i = openParenIndex + 1; i < text.length; i++) {
    const ch = text[i];
    if (ch === "\\" && i + 1 < text.length) {
      i++;
      continue;
    }
    if (ch === "(") depth++;
    else if (ch === ")") {
      if (depth === 0) {
        const raw = text.slice(openParenIndex + 1, i).trim();
        const spaceIdx = raw.search(/\s/);
        const url = spaceIdx > 0 ? raw.slice(0, spaceIdx) : raw;
        return { url: url.replace(/^<|>$/g, ""), endIndex: i };
      }
      depth--;
    }
  }
  return null;
}

function trimBareUrl(raw) {
  let url = raw;
  while (TRAILING_PUNCT_RE.test(url)) {
    if (url.endsWith(")")) {
      const opens = (url.match(/\(/g) || []).length;
      const closes = (url.match(/\)/g) || []).length;
      if (closes <= opens) break;
    }
    url = url.slice(0, -1);
  }
  return url;
}

function isWordChar(ch) {
  return Boolean(ch && /[A-Za-z0-9]/.test(ch));
}

export function parseInlineMarkdown(input, depth = 0) {
  const text = String(input || "");
  if (!text || depth > 8) return text ? [{ type: "text", text }] : [];
  const tokens = [];
  let plain = "";

  const flush = () => {
    if (plain) {
      tokens.push({ type: "text", text: plain });
      plain = "";
    }
  };

  let i = 0;
  while (i < text.length) {
    const ch = text[i];

    // Escaped markdown punctuation
    if (ch === "\\" && i + 1 < text.length && /[\\`*_{}[\]()#+\-.!~|<>]/.test(text[i + 1])) {
      plain += text[i + 1];
      i += 2;
      continue;
    }

    // Inline code span (supports single or multiple backticks)
    if (ch === "`") {
      let tickEnd = i;
      while (tickEnd < text.length && text[tickEnd] === "`") tickEnd++;
      const ticks = text.slice(i, tickEnd);
      const close = text.indexOf(ticks, tickEnd);
      if (close !== -1) {
        flush();
        tokens.push({ type: "code", text: text.slice(tickEnd, close) });
        i = close + ticks.length;
        continue;
      }
    }

    // Image ![alt](url)
    if (ch === "!" && text[i + 1] === "[") {
      const closeBracket = findClosingDelimiter(text, i + 2, "]");
      if (closeBracket !== -1 && text[closeBracket + 1] === "(") {
        const dest = readLinkDestination(text, closeBracket + 1);
        if (dest) {
          flush();
          tokens.push({
            type: "image",
            alt: text.slice(i + 2, closeBracket).trim(),
            url: safeExternalUrl(dest.url),
          });
          i = dest.endIndex + 1;
          continue;
        }
      }
    }

    // Link [label](url)
    if (ch === "[") {
      let bracketDepth = 1;
      let j = i + 1;
      while (j < text.length && bracketDepth > 0) {
        if (text[j] === "\\" && j + 1 < text.length) {
          j += 2;
          continue;
        }
        if (text[j] === "[") bracketDepth++;
        else if (text[j] === "]") bracketDepth--;
        j++;
      }
      if (bracketDepth === 0 && text[j] === "(") {
        const dest = readLinkDestination(text, j);
        if (dest) {
          flush();
          const label = text.slice(i + 1, j - 1);
          tokens.push({
            type: "link",
            url: safeExternalUrl(dest.url),
            tokens: parseInlineMarkdown(label, depth + 1),
          });
          i = dest.endIndex + 1;
          continue;
        }
      }
    }

    // Autolink <https://...>
    if (ch === "<") {
      const auto = text.slice(i).match(/^<(https?:\/\/[^\s<>]+)>/);
      if (auto) {
        const safe = safeExternalUrl(auto[1]);
        if (safe) {
          flush();
          tokens.push({ type: "link", url: safe, tokens: [{ type: "text", text: auto[1] }] });
          i += auto[0].length;
          continue;
        }
      }
    }

    // Bare URL https://... or http://...
    if ((ch === "h" || ch === "H") && /^https?:\/\//i.test(text.slice(i))) {
      const prev = i > 0 ? text[i - 1] : "";
      if (!isWordChar(prev)) {
        const match = text.slice(i).match(/^https?:\/\/[^\s<>"'`\u3000-\u303f\uff00-\uffef\u4e00-\u9fff]+/i);
        if (match) {
          const url = trimBareUrl(match[0]);
          const safe = safeExternalUrl(url);
          if (safe) {
            flush();
            tokens.push({ type: "link", url: safe, tokens: [{ type: "text", text: url }] });
            i += url.length;
            continue;
          }
        }
      }
    }

    // Bold + Italic ***text***
    if (text.startsWith("***", i)) {
      const close = findClosingDelimiter(text, i + 3, "***");
      if (close > i + 3) {
        flush();
        tokens.push({
          type: "strong",
          tokens: [{ type: "em", tokens: parseInlineMarkdown(text.slice(i + 3, close), depth + 1) }],
        });
        i = close + 3;
        continue;
      }
    }

    // Bold **text** or __text__
    if (text.startsWith("**", i) || (text.startsWith("__", i) && !isWordChar(text[i - 1]))) {
      const delim = text.slice(i, i + 2);
      const close = findClosingDelimiter(text, i + 2, delim);
      if (close > i + 2 && (delim === "**" || !isWordChar(text[close + 2]))) {
        flush();
        tokens.push({ type: "strong", tokens: parseInlineMarkdown(text.slice(i + 2, close), depth + 1) });
        i = close + 2;
        continue;
      }
    }

    // Strikethrough ~~text~~
    if (text.startsWith("~~", i)) {
      const close = findClosingDelimiter(text, i + 2, "~~");
      if (close > i + 2) {
        flush();
        tokens.push({ type: "del", tokens: parseInlineMarkdown(text.slice(i + 2, close), depth + 1) });
        i = close + 2;
        continue;
      }
    }

    // Highlight ==text==
    if (text.startsWith("==", i) && text[i + 2] !== "=" && text[i + 2] !== " ") {
      const close = findClosingDelimiter(text, i + 2, "==");
      if (close > i + 2 && text[close - 1] !== " ") {
        flush();
        tokens.push({ type: "mark", tokens: parseInlineMarkdown(text.slice(i + 2, close), depth + 1) });
        i = close + 2;
        continue;
      }
    }

    // Italic *text* or _text_
    if (
      (ch === "*" && text[i + 1] !== "*" && text[i + 1] !== " ") ||
      (ch === "_" && text[i + 1] !== "_" && text[i + 1] !== " " && !isWordChar(text[i - 1]))
    ) {
      const close = findClosingDelimiter(text, i + 1, ch);
      if (
        close > i + 1 &&
        text[close - 1] !== " " &&
        (ch === "*" || !isWordChar(text[close + 1]))
      ) {
        flush();
        tokens.push({ type: "em", tokens: parseInlineMarkdown(text.slice(i + 1, close), depth + 1) });
        i = close + 1;
        continue;
      }
    }

    plain += ch;
    i++;
  }

  flush();
  return tokens;
}

function indentWidth(raw) {
  let width = 0;
  for (const ch of raw) width += ch === "\t" ? 2 : 1;
  return width;
}

function parseList(lines, startIndex) {
  const firstMatch = LIST_ITEM_RE.exec(lines[startIndex]);
  const baseIndent = indentWidth(firstMatch[1]);
  const ordered = /^\d/.test(firstMatch[2]);
  const start = ordered ? parseInt(firstMatch[2], 10) : 1;
  const items = [];
  let i = startIndex;

  while (i < lines.length) {
    const match = LIST_ITEM_RE.exec(lines[i]);
    if (!match) break;
    const width = indentWidth(match[1]);
    if (width < baseIndent) break;
    if (width > baseIndent) {
      if (!items.length) break;
      const nested = parseList(lines, i);
      items[items.length - 1].children.push(nested.block);
      i = nested.nextIndex;
      continue;
    }
    if (/^\d/.test(match[2]) !== ordered) break;
    let body = stripComments(match[3]);
    let checked = null;
    const task = TASK_RE.exec(body);
    if (task) {
      checked = task[1].toLowerCase() === "x";
      body = task[2];
    }
    items.push({ tokens: parseInlineMarkdown(body), checked, children: [] });
    i++;
    // Handle nested indented lines or continuation lines inside this item
    while (i < lines.length && lines[i].trim()) {
      const nextList = LIST_ITEM_RE.exec(lines[i]);
      if (nextList) {
        const nextWidth = indentWidth(nextList[1]);
        if (nextWidth > baseIndent) {
          const nested = parseList(lines, i);
          items[items.length - 1].children.push(nested.block);
          i = nested.nextIndex;
          continue;
        }
        break;
      }
      if (
        HEADING_RE.test(lines[i]) ||
        FENCE_RE.test(lines[i]) ||
        BLOCKQUOTE_RE.test(lines[i]) ||
        HR_RE.test(lines[i])
      ) {
        break;
      }
      if (/^[ \t]+/.test(lines[i])) {
        items[items.length - 1].tokens.push({ type: "break" });
        items[items.length - 1].tokens.push(...parseInlineMarkdown(stripComments(lines[i].trim())));
        i++;
        continue;
      }
      break;
    }
  }

  return { block: { type: "list", ordered, start, items }, nextIndex: i };
}

function parseBlocks(lines, { allowFrontmatter = false } = {}) {
  const blocks = [];
  let i = 0;

  if (allowFrontmatter) {
    const fm = parseFrontmatter(lines);
    if (fm) {
      blocks.push({ type: "frontmatter", entries: fm.entries });
      i = fm.nextIndex;
    }
  }

  while (i < lines.length) {
    const rawLine = lines[i];
    if (!rawLine.trim()) {
      i++;
      continue;
    }

    // Standalone multi-line or single-line HTML comment
    if (rawLine.trim().startsWith("<!--")) {
      let commentClosed = rawLine.includes("-->");
      const cleaned = stripComments(rawLine).trim();
      if (commentClosed && !cleaned) {
        i++;
        continue;
      }
      if (!commentClosed) {
        for (i++; i < lines.length; i++) {
          if (lines[i].includes("-->")) {
            i++;
            break;
          }
        }
        continue;
      }
    }

    // Fenced code block (``` or ~~~)
    const fence = FENCE_RE.exec(rawLine);
    if (fence) {
      const marker = fence[1];
      const lang = fence[2] || "";
      const codeLines = [];
      for (i++; i < lines.length; i++) {
        const endMatch = FENCE_RE.exec(lines[i]);
        if (endMatch && endMatch[1][0] === marker[0] && endMatch[1].length >= marker.length && !endMatch[2]) {
          i++;
          break;
        }
        codeLines.push(lines[i]);
      }
      blocks.push({ type: "code", lang, text: codeLines.join("\n") });
      continue;
    }

    // Math block $$ ... $$
    if (rawLine.trim().startsWith("$$")) {
      const trimmed = rawLine.trim();
      if (trimmed.length > 4 && trimmed.endsWith("$$")) {
        blocks.push({ type: "math", text: trimmed.slice(2, -2).trim() });
        i++;
        continue;
      }
      const mathLines = [];
      const firstRest = trimmed.slice(2).trim();
      if (firstRest) mathLines.push(firstRest);
      for (i++; i < lines.length; i++) {
        if (lines[i].trim().endsWith("$$")) {
          const lastPart = lines[i].trim().slice(0, -2).trim();
          if (lastPart) mathLines.push(lastPart);
          i++;
          break;
        }
        mathLines.push(lines[i]);
      }
      blocks.push({ type: "math", text: mathLines.join("\n") });
      continue;
    }

    // Heading
    const heading = HEADING_RE.exec(rawLine);
    if (heading) {
      blocks.push({
        type: "heading",
        level: heading[1].length,
        tokens: parseInlineMarkdown(stripComments(heading[2])),
      });
      i++;
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(rawLine)) {
      blocks.push({ type: "hr" });
      i++;
      continue;
    }

    // Blockquote
    if (BLOCKQUOTE_RE.test(rawLine)) {
      const quoteLines = [];
      while (i < lines.length && BLOCKQUOTE_RE.test(lines[i])) {
        quoteLines.push(lines[i].replace(BLOCKQUOTE_RE, ""));
        i++;
      }
      blocks.push({ type: "blockquote", blocks: parseBlocks(quoteLines) });
      continue;
    }

    // GFM pipe table
    if (isTableStart(lines, i)) {
      const headers = splitTableCells(lines[i]).map((cell) => parseInlineMarkdown(stripComments(cell)));
      const alignments = splitTableCells(lines[i + 1]).map(tableAlignment);
      const rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|") && !isTableStart(lines, i); i++) {
        const row = splitTableCells(lines[i]);
        if (!row.length) break;
        const normalized = headers.map((_, idx) => parseInlineMarkdown(stripComments(row[idx] || "")));
        rows.push(normalized);
      }
      blocks.push({ type: "table", alignments, headers, rows });
      continue;
    }

    // List
    if (LIST_ITEM_RE.test(rawLine)) {
      const parsed = parseList(lines, i);
      blocks.push(parsed.block);
      i = parsed.nextIndex;
      continue;
    }

    // Paragraph
    const paragraphLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !HEADING_RE.test(lines[i]) &&
      !FENCE_RE.test(lines[i]) &&
      !HR_RE.test(lines[i]) &&
      !BLOCKQUOTE_RE.test(lines[i]) &&
      !LIST_ITEM_RE.test(lines[i]) &&
      !lines[i].trim().startsWith("$$") &&
      !isTableStart(lines, i)
    ) {
      const cleaned = stripComments(lines[i]);
      if (cleaned.trim()) paragraphLines.push(cleaned);
      i++;
    }
    if (paragraphLines.length) {
      const tokens = [];
      paragraphLines.forEach((pLine, idx) => {
        if (idx > 0) tokens.push({ type: "break" });
        tokens.push(...parseInlineMarkdown(pLine));
      });
      blocks.push({ type: "paragraph", tokens });
    }
  }

  return blocks;
}

export function parseMarkdown(value) {
  if (!value) return [];
  const lines = String(value).replace(/\r\n?/g, "\n").split("\n");
  return parseBlocks(lines, { allowFrontmatter: true });
}
