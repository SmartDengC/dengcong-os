<script setup>
import { computed, h } from "vue";
import { parseMarkdown } from "@/utils/markdown";

const props = defineProps({
  text: { type: String, default: "" },
});

const blocks = computed(() => parseMarkdown(props.text));

function renderInline(tokens) {
  if (!Array.isArray(tokens)) return [];
  return tokens.map((tok, idx) => {
    switch (tok.type) {
      case "break":
        return h("br", { key: idx });
      case "code":
        return h("code", { key: idx, class: "dc-md-inline-code" }, tok.text);
      case "strong":
        return h("strong", { key: idx }, renderInline(tok.tokens));
      case "em":
        return h("em", { key: idx }, renderInline(tok.tokens));
      case "del":
        return h("del", { key: idx }, renderInline(tok.tokens));
      case "mark":
        return h("mark", { key: idx, class: "dc-md-mark" }, renderInline(tok.tokens));
      case "link":
        return tok.url
          ? h(
              "a",
              {
                key: idx,
                class: "dc-md-link",
                href: tok.url,
                target: "_blank",
                rel: "noopener noreferrer",
              },
              renderInline(tok.tokens),
            )
          : h("span", { key: idx, class: "dc-md-link-muted" }, renderInline(tok.tokens));
      case "image": {
        const label = tok.alt ? `图片：${tok.alt}` : "图片";
        return tok.url
          ? h(
              "a",
              {
                key: idx,
                class: "dc-md-image-link",
                href: tok.url,
                target: "_blank",
                rel: "noopener noreferrer",
              },
              label,
            )
          : h("span", { key: idx, class: "dc-md-image-badge" }, label);
      }
      default:
        return tok.text;
    }
  });
}

function renderList(block, key) {
  const tag = block.ordered ? "ol" : "ul";
  const attrs = {
    key,
    class: ["dc-md-list", block.ordered ? "is-ordered" : "is-bullet"],
    ...(block.ordered && block.start !== 1 ? { start: block.start } : {}),
  };
  return h(
    tag,
    attrs,
    block.items.map((item, idx) => {
      const children = [];
      if (item.checked !== null) {
        children.push(
          h("input", {
            type: "checkbox",
            class: "dc-md-checkbox",
            checked: item.checked,
            disabled: true,
            "aria-label": item.checked ? "已完成" : "未完成",
          }),
        );
      }
      children.push(...renderInline(item.tokens));
      if (item.children?.length) {
        children.push(...item.children.map((child, cIdx) => renderList(child, cIdx)));
      }
      return h("li", { key: idx, class: item.checked !== null ? "is-task" : undefined }, children);
    }),
  );
}

function renderBlock(block, key) {
  switch (block.type) {
    case "frontmatter":
      return h(
        "dl",
        { key, class: "dc-md-frontmatter" },
        block.entries.map((entry, idx) =>
          h("div", { key: idx, class: "dc-md-fm-row" }, [
            h("dt", entry.key),
            h("dd", entry.value || "—"),
          ]),
        ),
      );
    case "heading": {
      const tag = `h${Math.min(6, Math.max(1, block.level || 3))}`;
      return h(tag, { key, class: ["dc-md-heading", `is-h${block.level}`] }, renderInline(block.tokens));
    }
    case "code":
      return h("div", { key, class: "dc-md-code-wrap" }, [
        block.lang ? h("div", { class: "dc-md-code-head" }, [h("span", { class: "dc-md-code-lang" }, block.lang)]) : null,
        h("pre", { class: "dc-md-code-block" }, [h("code", block.text)]),
      ]);
    case "math":
      return h("pre", { key, class: "dc-md-math-block" }, block.text);
    case "hr":
      return h("hr", { key, class: "dc-md-hr" });
    case "blockquote":
      return h(
        "blockquote",
        { key, class: "dc-md-quote" },
        block.blocks.map((child, idx) => renderBlock(child, idx)),
      );
    case "table":
      return h(
        "div",
        { key, class: "dc-md-table-scroll", tabindex: 0, role: "region", "aria-label": "文档表格" },
        [
          h("table", { class: "dc-md-table" }, [
            h("thead", [
              h(
                "tr",
                block.headers.map((header, idx) =>
                  h(
                    "th",
                    { key: idx, scope: "col", style: { textAlign: block.alignments[idx] || "left" } },
                    renderInline(header),
                  ),
                ),
              ),
            ]),
            h(
              "tbody",
              block.rows.map((row, rIdx) =>
                h(
                  "tr",
                  { key: rIdx },
                  row.map((cell, cIdx) =>
                    h(
                      "td",
                      { key: cIdx, style: { textAlign: block.alignments[cIdx] || "left" } },
                      renderInline(cell),
                    ),
                  ),
                ),
              ),
            ),
          ]),
        ],
      );
    case "list":
      return renderList(block, key);
    default:
      return h("p", { key, class: "dc-md-paragraph" }, renderInline(block.tokens));
  }
}

</script>

<template>
  <div class="dc-markdown">
    <component :is="renderBlock(block, idx)" v-for="(block, idx) in blocks" :key="idx" />
  </div>
</template>

<style scoped>
.dc-markdown {
  font-size: 13.5px;
  line-height: 1.72;
  color: var(--mold-text);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.dc-markdown :deep(:first-child) {
  margin-top: 0;
}

.dc-markdown > :deep(:last-child) {
  margin-bottom: 0;
}

.dc-markdown :deep(.dc-md-paragraph) {
  margin: 0 0 10px;
}

.dc-markdown :deep(.dc-md-heading) {
  margin: 14px 0 8px;
  font-weight: 650;
  line-height: 1.4;
  color: var(--mold-text);
}

.dc-markdown :deep(.dc-md-heading.is-h1) {
  font-size: 17px;
  padding-bottom: 5px;
  border-bottom: 1px solid var(--mold-border);
}

.dc-markdown :deep(.dc-md-heading.is-h2) {
  font-size: 15.5px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--mold-border);
}

.dc-markdown :deep(.dc-md-heading.is-h3) {
  font-size: 14.5px;
}

.dc-markdown :deep(.dc-md-heading.is-h4),
.dc-markdown :deep(.dc-md-heading.is-h5),
.dc-markdown :deep(.dc-md-heading.is-h6) {
  font-size: 13.5px;
  color: var(--mold-text-secondary);
}

.dc-markdown :deep(.dc-md-list) {
  margin: 4px 0 10px;
  padding-left: 22px;
}

.dc-markdown :deep(.dc-md-list.is-bullet) {
  list-style: disc;
}

.dc-markdown :deep(.dc-md-list.is-ordered) {
  list-style: decimal;
}

.dc-markdown :deep(.dc-md-list .dc-md-list) {
  margin: 4px 0 4px;
}

.dc-markdown :deep(.dc-md-list li) {
  margin-bottom: 4px;
}

.dc-markdown :deep(.dc-md-list li.is-task) {
  list-style: none;
  margin-left: -18px;
}

.dc-markdown :deep(.dc-md-checkbox) {
  margin: 0 6px 0 0;
  vertical-align: middle;
}

.dc-markdown :deep(.dc-md-link) {
  color: var(--mold-primary);
  text-decoration: none;
  border-bottom: 1px solid transparent;
  transition: border-color 0.15s ease, color 0.15s ease;
}

.dc-markdown :deep(.dc-md-link:hover) {
  color: var(--mold-primary-hover);
  border-bottom-color: currentColor;
}

.dc-markdown :deep(.dc-md-link-muted) {
  color: var(--mold-text-secondary);
  text-decoration: underline dotted;
}

.dc-markdown :deep(.dc-md-image-link),
.dc-markdown :deep(.dc-md-image-badge) {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 12px;
  background: var(--mold-surface-hover);
  border: 1px solid var(--mold-border);
  color: var(--mold-text-secondary);
  text-decoration: none;
}

.dc-markdown :deep(.dc-md-image-link) {
  color: var(--mold-primary);
  background: var(--mold-primary-soft);
  border-color: var(--mold-primary-border);
}

.dc-markdown :deep(.dc-md-image-link:hover) {
  text-decoration: underline;
}

.dc-markdown :deep(.dc-md-inline-code) {
  font-family: var(--mold-font-mono);
  font-size: 12px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--mold-surface-hover);
  border: 1px solid var(--mold-border);
  color: var(--mold-text);
}

.dc-markdown :deep(.dc-md-code-wrap) {
  margin: 10px 0;
  border-radius: var(--mold-radius-md);
  border: 1px solid var(--mold-border);
  background: var(--mold-surface);
  overflow: hidden;
}

.dc-markdown :deep(.dc-md-code-head) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 5px 12px;
  border-bottom: 1px solid var(--mold-border);
  background: var(--mold-surface-hover);
}

.dc-markdown :deep(.dc-md-code-lang) {
  font-family: var(--mold-font-mono);
  font-size: 11px;
  line-height: 1.2;
  color: var(--mold-text-secondary);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.dc-markdown :deep(.dc-md-code-block) {
  margin: 0;
  padding: 12px 14px;
  font-family: var(--mold-font-mono);
  font-size: 12px;
  line-height: 1.6;
  overflow-x: auto;
  white-space: pre;
  color: var(--mold-text);
}

.dc-markdown :deep(.dc-md-math-block) {
  margin: 10px 0;
  padding: 10px 14px;
  border-radius: var(--mold-radius-md);
  border: 1px dashed var(--mold-border-strong);
  background: var(--mold-surface);
  font-family: var(--mold-font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  overflow-x: auto;
  white-space: pre-wrap;
  color: var(--mold-text-secondary);
}

.dc-markdown :deep(.dc-md-quote) {
  margin: 10px 0;
  padding: 8px 12px;
  border-left: 3px solid var(--mold-primary);
  border-radius: 0 var(--mold-radius-sm) var(--mold-radius-sm) 0;
  background: var(--mold-surface);
  color: var(--mold-text-secondary);
}

.dc-markdown :deep(.dc-md-hr) {
  margin: 14px 0;
  border: none;
  border-top: 1px solid var(--mold-border);
}

.dc-markdown :deep(.dc-md-frontmatter) {
  margin: 0 0 12px;
  padding: 8px 12px;
  border-radius: var(--mold-radius-sm);
  border: 1px solid var(--mold-border);
  background: var(--mold-surface);
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 4px 14px;
  font-size: 12px;
}

.dc-markdown :deep(.dc-md-fm-row) {
  display: flex;
  gap: 6px;
  min-width: 0;
}

.dc-markdown :deep(.dc-md-fm-row dt) {
  color: var(--mold-text-muted);
  font-weight: 500;
  flex-shrink: 0;
}

.dc-markdown :deep(.dc-md-fm-row dd) {
  margin: 0;
  color: var(--mold-text-secondary);
  overflow-wrap: anywhere;
}

.dc-markdown :deep(.dc-md-table-scroll) {
  overflow-x: auto;
  margin: 10px 0;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface);
}

.dc-markdown :deep(.dc-md-table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

.dc-markdown :deep(.dc-md-table th),
.dc-markdown :deep(.dc-md-table td) {
  padding: 8px 10px;
  border-bottom: 1px solid var(--mold-border);
  vertical-align: top;
}

.dc-markdown :deep(.dc-md-table th) {
  background: var(--mold-surface-hover);
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-markdown :deep(.dc-md-table tr:last-child td) {
  border-bottom: none;
}

.dc-markdown :deep(del) {
  color: var(--mold-text-muted);
}

.dc-markdown :deep(.dc-md-mark) {
  padding: 0 3px;
  border-radius: 3px;
  background: var(--mold-warning-soft);
  color: var(--mold-text);
}

.dc-markdown :deep(strong) {
  font-weight: 650;
}
</style>
