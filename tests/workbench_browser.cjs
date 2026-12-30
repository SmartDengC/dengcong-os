// Optional smoke test: node tests/workbench_browser.cjs [unpacked-wheel/app/web/static]
// Requires playwright-core and a local Chrome. All requests are intercepted.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");

async function test(browser) {
  const root = process.argv[2] || path.resolve(__dirname, "../app/web/static");
  const page = await browser.newPage();
  page.setDefaultTimeout(4000);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", {value: {
      writeText: async text => { window.testClipboard = text; },
    }});
    const speech = {spoken: [], current: null, cancels: 0, localVoice: true};
    window.testSpeech = speech;
    Object.defineProperty(window, "speechSynthesis", {value: {
      getVoices: () => [
        {lang: "zh-CN", localService: false, default: true},
        ...(speech.localVoice ? [{lang: "zh-CN", localService: true}] : []),
      ],
      speak: utterance => {
        speech.current = utterance;
        speech.spoken.push({text: utterance.text, local: utterance.voice.localService});
      },
      cancel: () => { speech.cancels++; },
    }});
    window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
    const mimo = {plays: 0, stops: 0};
    window.testMimo = mimo;
    window.Audio = class {
      constructor(src) { this.src = src; }
      async play() {
        if (++mimo.plays === 1) throw new DOMException("Autoplay blocked", "NotAllowedError");
        mimo.src = this.src;
      }
      pause() { mimo.stops++; }
    };
  });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const old = Promise.withResolvers(), verify = Promise.withResolvers();
  let checks = 0, writes = 0, mimoRequests = 0;
  let decisionRequests = 0, saveRequests = 0;
  let modelConfig = {
    source: "env", config_file_exists: false, protocol: "openai",
    endpoint: "https://api.deepseek.com/chat/completions", scheme: "https",
    model: "deepseek-chat", api_key_configured: true, api_key_hint: "sk-••••1234",
    read_timeout_seconds: 60, allow_http: false, model_context_enabled: true,
    web_search_supported: true, updated_at: null, status: "not_tested",
  };
  const feedbackRequests = [];
  const status = "approved_pending_publication";
  const phrase = "发布待生效版本 v2";
  let records = Array.from({length: 21}, (_, i) => ({
    id: "question-" + i, question: i === 20 ? "可复用问题\n第二行" : "历史问题 " + i,
    created_at: "2026-12-19T00:00:00Z",
  }));
  const decision = {
    mode: "assistant",
    judgment: {
      conclusion: [
        "模拟结论。按优先级做：（1）建立评测台账（W1）。 (2)先做只读试点。 (3)沉淀工具链。",
        "",
        "复盘安排：第一点、核对数据。第二点、更新记录。",
        "",
        "版本 1.2，见附注 (1)。保留 `(1) code (2) code`。",
        "",
        "```text",
        "(1) code (2) code",
        "```",
      ].join("\n"),
      rationale: ["第一条理由", "第二条理由"],
      alternatives: ["第一点、方案甲。第二点、方案乙。"],
    },
    sources: {},
  };
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const key = url.pathname.replace(/^\/api\/v1/, "");
    const reply = (json, status = 200) => route.fulfill({json, status});
    if (key === "/" || key.startsWith("/static/")) {
      return route.fulfill({path: path.join(root, key === "/" ? "index.html" : path.basename(key)),
        headers: {"Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self'; img-src 'self'; media-src blob:"}});
    }
    switch (key) {
      case "/auth/session": return reply({}, 401);
      case "/auth/challenge": case "/auth/login": return reply({csrf_token: "mock"});
      case "/auth/logout": return reply({});
      case "/system/status": return reply({ready: true, checks: {database: {status: "ok"}, model: {status: "not_tested"}}, capabilities: {web: true, model_context: true}});
      case "/system/model-config":
        if (request.method() === "GET") return reply(modelConfig);
        {
          const body = request.postDataJSON();
          assert.equal(body.protocol, "anthropic");
          assert.equal(body.endpoint, "http://gateway.example.test/v1/messages");
          assert.equal(body.allow_http, true);
          modelConfig = {
            ...modelConfig,
            source: "ui",
            config_file_exists: true,
            protocol: body.protocol,
            endpoint: body.endpoint,
            scheme: "http",
            model: body.model,
            api_key_configured: true,
            api_key_hint: "sk-••••7890",
            read_timeout_seconds: body.read_timeout_seconds,
            allow_http: true,
            web_search_supported: false,
            updated_at: "2026-12-30T16:00:00Z",
            status: "not_tested",
          };
          return reply(modelConfig);
        }
      case "/system/model-config/test":
        assert.deepEqual(request.postDataJSON(), {authorize_test: true});
        return reply({ok: true, protocol: "anthropic", model: modelConfig.model, latency_ms: 42});
      case "/system/model-config/reset":
        modelConfig = {...modelConfig, source: "env", config_file_exists: false, protocol: "openai", scheme: "https",
          endpoint: "https://api.deepseek.com/chat/completions", model: "deepseek-chat", allow_http: false,
          web_search_supported: true, updated_at: null};
        return reply(modelConfig);
      case "/speech/mimo":
        mimoRequests++;
        assert.equal(request.headers()["x-csrf-token"], "mock");
        assert.deepEqual(request.postDataJSON(), {text: "核对数据。", authorize_mimo: true});
        return route.fulfill({body: "ID3mock-audio", contentType: "audio/mpeg"});
      case "/decisions": {
        if (request.method() === "GET") return reply({runs: [{run_id: "run", mode: "twin"}], next_offset: null});
        const payload = request.postDataJSON();
        decisionRequests++;
        assert.equal(payload.authorize_model, true);
        assert.equal(payload.authorize_save, payload.save_run);
        assert.equal(payload.prepare_save, !payload.save_run);
        return reply({...decision, inputs: {question: payload.question},
          ...(payload.save_run ? {run_id: "pre-saved-run"} : {draft_id: "draft"})});
      }
      case "/decisions/drafts/draft/save":
        assert.deepEqual(request.postDataJSON(), {authorize_save: true});
        if (++saveRequests === 1) return reply({error: {message: "暂时无法保存"}}, 503);
        return reply({...decision, run_id: "saved-run", inputs: {question: "模拟问题"}});
      case "/decisions/run": return reply({...decision, mode: "twin", run_id: "run"});
      case "/feedback":
        feedbackRequests.push(request.postDataJSON());
        if (feedbackRequests.length === 1) return reply({error: {code: "forbidden"}}, 403);
        return reply({id: "feedback", status: "pending_review"});
      case "/questions": {
        const q = url.searchParams.get("q") || "";
        const limit = Number(url.searchParams.get("limit"));
        const offset = Number(url.searchParams.get("offset"));
        const matches = records.filter(item => item.question.includes(q));
        return reply({questions: matches.slice(offset, offset + limit),
          next_offset: matches.length > offset + limit ? offset + limit : null});
      }
      case "/questions/question-20/edit":
        records.find(item => item.id === "question-20").question = request.postDataJSON().question;
        return reply({updated: true});
      case "/questions/question-20/delete":
        records = records.filter(item => item.id !== "question-20");
        return reply({deleted: true});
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
  const sessionCheck = page.waitForEvent("requestfinished", request => request.url().endsWith("/auth/session"));
  await page.goto("http://127.0.0.1:8765/");
  await sessionCheck;
  await page.waitForFunction(() => !document.querySelector("#login-form button").disabled);
  await page.fill("#token", "mock");
  await page.click("#login-form button");
  await contains("#summary-evaluation", "80.0%");
  await nav("decision");
  await page.fill("#decision-form [name=question]", "模拟问题");
  await page.check("#decision-form [name=consent]");
  await page.click("#decision-form button.primary");
  await contains("#decision-result", "模拟结论");
  async function checkDecisionPoints(selector) {
    const result = page.locator(selector);
    assert.deepEqual(await result.locator(".conclusion > ol > li").allTextContents(),
      ["建立评测台账（W1）。", "先做只读试点。", "沉淀工具链。", "核对数据。", "更新记录。", "方案甲。", "方案乙。"]);
    assert.deepEqual(await result.locator(".decision-points > li > .conclusion > p").allTextContents(),
      ["第一条理由", "第二条理由"]);
    assert.equal(await result.locator(".conclusion > pre").textContent(), "(1) code (2) code");
    await contains(selector + " .conclusion > p", "版本 1.2，见附注 (1)。");
  }
  await checkDecisionPoints("#decision-result");
  assert.equal(await page.locator("#decision-form [name=consent]").isChecked(), false);
  assert.equal(await page.locator("#decision-feedback form").count(), 0);
  const save = page.getByRole("button", {name: "保存本次结果"});
  await save.click();
  await contains("#decision-save-status", "暂时无法保存");
  assert.equal(await page.locator("#decision-feedback form").count(), 0);
  await save.click();
  await contains("#decision-save-status", "结果已保存");
  assert.deepEqual([decisionRequests, saveRequests], [1, 2]);
  await page.getByRole("button", {name: "填写反馈"}).click();
  const inlineFeedback = page.locator("#decision-feedback form");
  const title = inlineFeedback.locator("[name=title]");
  assert.equal(await title.evaluate(node => document.activeElement === node), true);
  await title.fill("实际选择");
  await inlineFeedback.locator("[name=feedback]").fill("先试点，再评估");
  const feedbackSubmit = inlineFeedback.getByRole("button", {name: "提交反馈", exact: true});
  await feedbackSubmit.click();
  assert.equal(feedbackRequests.length, 0);
  await inlineFeedback.locator("[name=confirmed]").check();
  await feedbackSubmit.click();
  await contains("#decision-feedback [role=status]", "当前无法提交反馈");
  assert.equal(await title.inputValue(), "实际选择");
  await feedbackSubmit.click();
  await contains("#decision-feedback [role=status]", "等待审核");
  assert.deepEqual(feedbackRequests[0], feedbackRequests[1]);
  assert.equal(feedbackRequests[1].run_id, "saved-run");
  assert.equal(feedbackRequests[1].confirmed, true);
  assert.equal(await page.locator("nav [data-view=decision]").getAttribute("aria-current"), "page");
  const readButton = page.locator("#read-aloud-toggle");
  await readButton.waitFor({state: "hidden"});
  await page.locator("#decision-result .conclusion > ol > li").first().evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  });
  await readButton.click();
  assert.deepEqual(await page.evaluate(() => window.testSpeech.spoken),
    [{text: "建立评测台账（W1）。", local: true}]);
  await contains("#read-aloud-toggle", "停止朗读");
  await readButton.click();
  assert.equal(await page.evaluate(() => window.testSpeech.cancels), 1);
  await page.evaluate(() => { window.testSpeech.localVoice = false; });
  await readButton.click();
  await contains("#read-aloud-status", "没有找到匹配的本地语音");
  assert.equal(await page.evaluate(() => window.testSpeech.spoken.length), 1);
  await page.evaluate(() => { window.testSpeech.localVoice = true; });
  await readButton.click();
  await nav("history");
  await readButton.waitFor({state: "hidden"});
  assert.equal(await page.evaluate(() => window.testSpeech.cancels), 2);
  await page.click("#history-list button");
  await contains("#history-detail", "模拟结论");
  await page.locator("#history-feedback form").waitFor();
  await checkDecisionPoints("#history-detail");
  assert.equal(mimoRequests, 0);
  await page.locator("#history-detail .conclusion > ol > li").filter({hasText: "核对数据。"}).evaluate(node => {
    const range = document.createRange();
    range.selectNodeContents(node);
    window.getSelection().removeAllRanges();
    window.getSelection().addRange(range);
  });
  const mimoButton = page.locator("#mimo-read-aloud");
  await mimoButton.click();
  await contains("#mimo-read-aloud", "播放 MiMo 音频");
  await mimoButton.click();
  await page.waitForFunction(() => window.testMimo.src?.startsWith("blob:"));
  assert.equal(mimoRequests, 1);
  await nav("questions");
  await mimoButton.waitFor({state: "hidden"});
  assert.equal(await page.evaluate(() => window.testMimo.stops), 1);
  const questions = page.locator("#question-history-list article");
  const search = page.locator("#question-history-search");
  await contains("#question-history-page", "第 1 页");
  assert.equal(await questions.count(), 20);
  assert.deepEqual(await search.locator("option").evaluateAll(items => items.map(item => item.value)),
    ["10", "20", "50", "100"]);
  await page.click("#question-history-next");
  await contains("#question-history-page", "第 2 页");
  await search.locator("select").selectOption("10");
  await contains("#question-history-page", "第 1 页");
  assert.equal(await questions.count(), 10);
  await search.locator("[name=q]").fill("可复用");
  await search.getByRole("button", {name: "搜索"}).click();
  await contains("#question-history-list article", "可复用问题");
  assert.equal(await questions.count(), 1);
  await questions.first().getByRole("button", {name: "复制"}).click();
  await contains("#question-history-status", "已复制");
  assert.equal(await page.evaluate(() => window.testClipboard), "可复用问题\n第二行");
  await questions.first().getByRole("button", {name: "编辑", exact: true}).click();
  await questions.first().locator("textarea").fill("可复用问题（已修改）");
  await questions.first().getByRole("button", {name: "保存修改"}).click();
  await contains("#question-history-list article", "已修改");
  page.once("dialog", dialog => dialog.accept());
  await questions.first().getByRole("button", {name: "删除"}).click();
  await contains("#question-history-list", "没有匹配的提问记录");
  await nav("decision");
  await page.fill("#decision-form [name=question]", "直接保存的模拟问题");
  await page.click("#decision-options summary");
  await page.check("#decision-form [name=save]");
  await page.check("#decision-form [name=consent]");
  await page.click("#decision-form button.primary");
  await contains("#decision-result", "直接保存的模拟问题");
  await page.locator("#decision-feedback form").waitFor();
  assert.equal(await title.inputValue(), "");
  assert.equal(await page.locator("#decision-form [name=save]").isChecked(), false);
  assert.deepEqual([decisionRequests, saveRequests], [2, 2]);
  const desktopViewport = page.viewportSize();
  await page.setViewportSize({width: 390, height: 844});
  await page.getByRole("button", {name: "填写反馈"}).click();
  assert.equal(await title.evaluate(node => document.activeElement === node), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await page.setViewportSize(desktopViewport);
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
  await nav("system");
  assert.equal(await page.locator("#crumb").textContent(), "系统运维");
  await contains("#model-config-source", "环境变量");
  await page.check('#model-config-form input[name="protocol"][value="anthropic"]');
  await page.fill('#model-config-form [name="endpoint"]', "http://gateway.example.test/v1/messages");
  await page.locator("#model-http-warning").waitFor({state: "visible"});
  await page.check('#model-config-form [name="allow_http"]');
  await page.fill('#model-config-form [name="model"]', "claude-sonnet-4-5");
  await page.fill('#model-config-form [name="api_key"]', "sk-ant-1234567890");
  await page.fill('#model-config-form [name="read_timeout_seconds"]', "90");
  await page.click('#model-config-form button[type="submit"]');
  await contains("#model-config-status", "已保存并立即生效");
  await contains("#model-config-protocol", "Anthropic");
  await contains("#model-config-scheme", "HTTP");
  assert.equal(await page.locator('#model-config-form [name="api_key"]').inputValue(), "");
  await page.click("#model-config-test");
  await contains("#model-config-status", "42 ms");
  page.once("dialog", dialog => dialog.accept());
  await page.click("#model-config-reset");
  await contains("#model-config-status", "恢复使用环境变量");
  await contains("#model-config-protocol", "OpenAI");
  await page.click("#logout");
  await page.waitForSelector("#login-view");
  assert.equal(await page.locator("#decision-feedback form, #history-feedback form").count(), 0);
  assert.deepEqual([checks, writes], [3, 2]);
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN ||
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"});
  try { await test(browser); console.log("Workbench browser smoke passed"); }
  finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
