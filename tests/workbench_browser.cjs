// Optional smoke test: node tests/workbench_browser.cjs [unpacked-wheel/app/web/static]
// Requires playwright-core and a local Chrome. All requests are intercepted.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");

async function test(browser) {
  const root = process.argv[2] || path.resolve(__dirname, "../app/web/static");
  const page = await browser.newPage();
  page.setDefaultTimeout(4000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const old = Promise.withResolvers(), verify = Promise.withResolvers();
  let checks = 0, writes = 0;
  const status = "approved_pending_publication";
  const phrase = "发布待生效版本 v2";
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const key = url.pathname.replace(/^\/api\/v1/, "");
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (key === "/" || key.startsWith("/static/")) {
      return route.fulfill({path: path.join(root, key === "/" ? "index.html" : path.basename(key)),
        headers: {"Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self'"}});
    }
    switch (key) {
      case "/auth/session": return reply({}, 401);
      case "/auth/challenge": case "/auth/login": return reply({csrf_token: "mock"});
      case "/auth/logout": return reply({});
      case "/system/status": return reply({ready: true, checks: {}, capabilities: {}});
      case "/decisions": return reply(request.method() === "GET" ? {runs: [], next_offset: null}
        : {mode: "assistant", judgment: {conclusion: "模拟结论"}, sources: {}});
      case "/evaluation/runs": return reply({runs: [{run_id: "ev", purpose: "模拟评估", status: "ok"}]});
      case "/evaluation/runs/ev/report": return reply({purpose: "模拟评估",
        primary: {exact_accuracy: {value: 0.8, numerator: 4, denominator: 5}}});
      case "/cognition/proposals": return reply({proposals: ["a", "b"].map(proposal_id => ({proposal_id, status}))});
      case "/cognition/proposals/a": await old.promise; return reply({status, candidate: {proposed_rule: "方案A"}});
      case "/cognition/proposals/b": return reply({status, candidate: {proposed_rule: "方案B"}});
      case "/cognition/proposals/a/publication-plan":
      case "/cognition/proposals/b/publication-plan":
        return reply({current_version_number: 1, version_number: 2, plan_digest: "f".repeat(64),
          diff: "模拟差异", next_offset: null, confirmation_text: phrase});
      case "/auth/governance/verify":
        checks++;
        await verify.promise;
        return reply({confirmation_token: "mock"});
      case "/cognition/proposals/a/publish":
        if (++writes === 1) return reply({error: {code: "verification_required", message: "确认失效"}}, 403);
        return reply({state: "recovery_required"});
      case "/cognition/publications": return reply({status: "recovery_required", operation_id: "op"});
      case "/cognition/publications/op/recovery-plan":
        return reply({recovery_action: "finalize", operation_type: "activate", version_number: 2,
          confirmation_text: "恢复 v2", recovery_digest: "d".repeat(64)});
      default: errors.push(key); return reply({}, 404);
    }
  });

  const nav = name => page.click('nav [data-view="' + name + '"]');
  const contains = (selector, hasText) => page.locator(selector).filter({hasText}).waitFor();
  const form = page.locator("#publication-form");
  async function submit() {
    await page.click("#preview");
    await form.locator("[name=confirmation]").fill(phrase);
    await form.locator("[name=reason]").fill("模拟理由");
    await form.locator("[name=credential]").fill("mock");
    await form.evaluate(node => { node.requestSubmit(); node.requestSubmit(); });
  }
  await page.goto("http://127.0.0.1:8765/");
  await page.fill("#token", "mock");
  await page.click("#login-form button");
  await contains("#summary-evaluation", "80.0%");
  await nav("decision");
  await page.fill("#decision-form [name=question]", "模拟问题");
  await page.check("#decision-form [name=consent]");
  await page.click("#decision-form button.primary");
  await contains("#decision-result", "模拟结论");
  await nav("evolution");
  const proposals = page.locator("#proposal-list button");
  const pending = page.waitForRequest("**/proposals/a");
  await proposals.first().click();
  await pending;
  await proposals.nth(1).click();
  await contains("#proposal-detail", "方案B");
  const finished = page.waitForEvent("requestfinished", r => r.url().endsWith("/proposals/a"));
  old.resolve();
  await finished;
  const checking = page.waitForRequest("**/governance/verify");
  await submit();
  await checking;
  await contains("#proposal-detail", "方案B");
  await proposals.first().click();
  await contains("#proposal-detail", "方案A");
  verify.resolve();
  await page.waitForSelector("#publication-form:not([aria-busy])", {state: "attached"});
  assert.deepEqual([checks, writes], [1, 0]);
  await submit();
  await contains("#governance-status", "重新");
  assert(await form.isHidden());
  await submit();
  await contains("#governance-status", "核对恢复计划");
  await page.click("#publication-result button");
  await contains("#proposal-diff", "补记已授权的生效操作");
  await nav("evaluation");
  await page.click("#evaluation-list button");
  await contains("#evaluation-detail", "80.0%");
  await page.click("#logout");
  await page.waitForSelector("#login-view");
  assert.deepEqual([checks, writes], [3, 2]);
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN ||
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"});
  try { await test(browser); console.log("Workbench browser smoke passed"); }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
