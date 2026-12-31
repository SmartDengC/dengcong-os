<script setup>
import { computed } from "vue";
import { parseConclusion } from "@/utils/format";

const props = defineProps({
  text: { type: String, default: "" },
});

const blocks = computed(() => parseConclusion(props.text));
</script>

<template>
  <div class="dc-conclusion">
    <template v-for="(block, idx) in blocks" :key="idx">
      <pre v-if="block.type === 'code'" class="dc-code-block"><code>{{ block.text }}</code></pre>

      <component :is="`h${block.level}`" v-else-if="block.type === 'heading'" class="dc-heading">
        <template v-for="(tok, tIdx) in block.tokens" :key="tIdx">
          <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
          <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
          <template v-else>{{ tok.text }}</template>
        </template>
      </component>

      <div
        v-else-if="block.type === 'table'"
        class="dc-table-scroll"
        tabindex="0"
        role="region"
        aria-label="结论表格"
      >
        <table class="dc-md-table">
          <thead>
            <tr>
              <th v-for="(header, hIdx) in block.headers" :key="hIdx" scope="col">
                <template v-for="(tok, tIdx) in header" :key="tIdx">
                  <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
                  <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
                  <template v-else>{{ tok.text }}</template>
                </template>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rIdx) in block.rows" :key="rIdx">
              <td v-for="(cell, cIdx) in row" :key="cIdx">
                <template v-for="(tok, tIdx) in cell" :key="tIdx">
                  <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
                  <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
                  <template v-else>{{ tok.text }}</template>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <ol v-else-if="block.type === 'list' && block.ordered" :start="block.start" class="dc-list">
        <li v-for="(item, iIdx) in block.items" :key="iIdx">
          <template v-for="(tok, tIdx) in item" :key="tIdx">
            <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
            <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
            <template v-else>{{ tok.text }}</template>
          </template>
        </li>
      </ol>

      <ul v-else-if="block.type === 'list'" class="dc-list">
        <li v-for="(item, iIdx) in block.items" :key="iIdx">
          <template v-for="(tok, tIdx) in item" :key="tIdx">
            <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
            <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
            <template v-else>{{ tok.text }}</template>
          </template>
        </li>
      </ul>

      <p v-else class="dc-paragraph">
        <template v-for="(tok, tIdx) in block.tokens" :key="tIdx">
          <code v-if="tok.type === 'code'" class="dc-inline-code">{{ tok.text }}</code>
          <strong v-else-if="tok.type === 'strong'">{{ tok.text }}</strong>
          <template v-else>{{ tok.text }}</template>
        </template>
      </p>
    </template>
  </div>
</template>

<style scoped>
.dc-conclusion {
  font-size: 13.5px;
  line-height: 1.7;
  color: var(--mold-text);
  word-break: break-word;
}

.dc-paragraph {
  margin: 0 0 10px;
  white-space: pre-wrap;
}

.dc-paragraph:last-child,
.dc-list:last-child,
.dc-code-block:last-child {
  margin-bottom: 0;
}

.dc-heading {
  margin: 12px 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--mold-text);
}

.dc-list {
  margin: 4px 0 10px;
  padding-left: 20px;
}

.dc-list li {
  margin-bottom: 4px;
}

.dc-inline-code {
  font-family: var(--mold-font-mono);
  font-size: 12px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--mold-surface-hover);
  border: 1px solid var(--mold-border);
}

.dc-code-block {
  margin: 8px 0 10px;
  padding: 12px 14px;
  border-radius: var(--mold-radius-md);
  background: var(--mold-surface-subtle);
  border: 1px solid var(--mold-border);
  font-family: var(--mold-font-mono);
  font-size: 12px;
  line-height: 1.55;
  overflow-x: auto;
  white-space: pre;
}

.dc-table-scroll {
  overflow-x: auto;
  margin: 8px 0 12px;
  border: 1px solid var(--mold-border);
  border-radius: var(--mold-radius-md);
}

.dc-md-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

.dc-md-table th,
.dc-md-table td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--mold-border);
}

.dc-md-table th {
  background: var(--mold-surface-subtle);
  font-weight: 600;
  color: var(--mold-text-secondary);
}

.dc-md-table tr:last-child td {
  border-bottom: none;
}
</style>
