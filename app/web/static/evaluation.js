import {api, bindForm, latest} from "./api.js";
import {byId, clear, formValue, message, meta, resultList, row, rowButton, short, time} from "./ui.js";

export const formatRate = (rate) => rate && rate.value !== null
  ? String((100 * rate.value).toFixed(1)) + "%（" + rate.numerator + "/" + rate.denominator + "）"
  : "未评估" + (rate ? "（" + rate.numerator + "/" + rate.denominator + "）" : "");

function reportMetrics(target, data) {
  clear(target);
  meta(target, [["集合类型", data.purpose], ["运行状态", data.status], ["样本数", data.planned_cases],
    ["模型执行覆盖率", formatRate(data.primary.execution_coverage)], ["标签覆盖率", formatRate(data.primary.label_coverage)],
    ["精确选择一致率", formatRate(data.primary.exact_accuracy)], ["有效命中率", formatRate(data.primary.effective_hit_rate)],
    ["弃答率", formatRate(data.primary.abstention_rate)]]);
  for (const [code, count] of Object.entries(data.diagnosis_counts || {})) row(target, code, "出现 " + count + " 次");
}
export async function evaluations() {
  const current = latest("evaluation-list");
  const list = byId("evaluation-list");
  message(byId("evaluation-detail"), "选择一条运行查看覆盖率和分母。");
  clear(byId("compare-detail"));
  const result = await api("/evaluation/runs");
  if (!current()) return;
  for (const name of ["a", "b"]) {
    const select = byId("compare-form").elements[name];
    select.replaceChildren(new Option("选择运行", ""));
    for (const item of result.runs) select.add(new Option(short(item.run_id) + " · " + item.purpose, item.run_id));
  }
  resultList(list, result.runs, (parent, item) => rowButton(parent, item.purpose + " · " + item.status,
    time(item.requested_at) + " · " + short(item.run_id), async () => {
      const target = byId("evaluation-detail");
      const selected = latest("evaluation-report");
      message(target, "正在读取评估报告…");
      try {
        const data = await api("/evaluation/runs/" + item.run_id + "/report");
        if (selected()) reportMetrics(target, data);
      }
      catch (error) { if (selected()) message(target, error.message, true); }
    }), "尚无评估运行。");
}
bindForm("compare-form", async (form, current) => {
  const target = byId("compare-detail");
  message(target, "正在比较…");
  const query = new URLSearchParams({a: formValue(form, "a"), b: formValue(form, "b")});
  const data = await api("/evaluation/compare?" + query);
  if (!current()) return;
  clear(target);
  meta(target, [["比较方式", data.comparison_type === "controlled" ? "受控配对" : "描述性比较"],
    ["共同可评估覆盖率", formatRate(data.common_evaluable_coverage)], ["设置差异", data.mismatches.join("、") || "无"],
    ["A 有效命中率", formatRate(data.a.effective_hit_rate)], ["B 有效命中率", formatRate(data.b.effective_hit_rate)],
    ["一致率差（百分点）", data.exact_accuracy_difference_pp ?? "未评估"]]);
}, (error) => message(byId("compare-detail"), error.message, true), () => latest("compare"));
