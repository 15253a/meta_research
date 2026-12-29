import { expect, test, type Page } from "@playwright/test";
import { mkdir, readFile } from "node:fs/promises";
import { extname, join, resolve } from "node:path";

const WEB_ROOT =
  process.env.META_RESEARCH_WEB_DIST ??
  resolve(import.meta.dirname, "../../src/meta_research/web_dist");
const SCREENSHOT_DIR = process.env.META_RESEARCH_QA_SCREENSHOT_DIR || "";

async function maybeShot(page: Page, filename: string, fullPage = false) {
  if (!SCREENSHOT_DIR) return;
  await mkdir(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({ path: join(SCREENSHOT_DIR, filename), fullPage });
}

function contentTypeFor(filePath: string): string {
  switch (extname(filePath)) {
    case ".js":
      return "application/javascript; charset=utf-8";
    case ".css":
      return "text/css; charset=utf-8";
    case ".svg":
      return "image/svg+xml";
    case ".html":
      return "text/html; charset=utf-8";
    default:
      return "application/octet-stream";
  }
}

async function runA11yAndLayoutAudit(page: Page, label: string) {
  const result = await page.evaluate(() => {
    const global = {
      lang: document.documentElement.lang || "",
      title: document.title || "",
      viewport: document.querySelector('meta[name="viewport"]')?.getAttribute("content") || "",
      horizontalOverflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
    };

    const isVisible = (el: Element): boolean => {
      const style = window.getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity) === 0) return false;
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };

    const orphanedInputs = Array.from(document.querySelectorAll("input, select, textarea"))
      .filter((el) => {
        if (!isVisible(el)) return false;
        if ((el as HTMLInputElement).type === "hidden") return false;
        if (el.closest("[hidden], [inert], details:not([open])")) return false;
        const id = el.id;
        const hasForLabel = Boolean(id && document.querySelector(`label[for="${CSS.escape(id)}"]`));
        const hasAria = Boolean(el.getAttribute("aria-label") || el.getAttribute("aria-labelledby"));
        return !hasForLabel && !hasAria && !el.closest("label");
      })
      .map((el) => ({
        tag: el.tagName,
        id: el.id,
        name: el.getAttribute("name"),
        placeholder: el.getAttribute("placeholder"),
      }));

    const parseRgba = (str: string): [number, number, number, number] | null => {
      const m = str.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
      if (!m) return null;
      return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
    };
    const composite = (fg: [number, number, number, number], bg: [number, number, number]): [number, number, number] => {
      const a = fg[3];
      return [
        Math.round(fg[0] * a + bg[0] * (1 - a)),
        Math.round(fg[1] * a + bg[1] * (1 - a)),
        Math.round(fg[2] * a + bg[2] * (1 - a)),
      ];
    };
    const effectiveBg = (el: Element): [number, number, number] => {
      const chain: [number, number, number, number][] = [];
      let cur: Element | null = el;
      while (cur) {
        const parsed = parseRgba(window.getComputedStyle(cur).backgroundColor);
        if (parsed && parsed[3] > 0) chain.unshift(parsed);
        cur = cur.parentElement;
      }
      let rgb: [number, number, number] = [244, 246, 251];
      for (const layer of chain) rgb = composite(layer, rgb);
      return rgb;
    };
    const lum = ([r, g, b]: [number, number, number]) => {
      const [rl, gl, bl] = [r, g, b].map((v) => {
        const n = v / 255;
        return n <= 0.03928 ? n / 12.92 : Math.pow((n + 0.055) / 1.055, 2.4);
      });
      return 0.2126 * rl + 0.7152 * gl + 0.0722 * bl;
    };
    const ratio = (c1: [number, number, number], c2: [number, number, number]) => {
      const l1 = lum(c1);
      const l2 = lum(c2);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    };

    const contrastFailures: { selector: string; text: string; ratio: number }[] = [];
    const checkSelectors = [
      "[data-testid='runtime-status'] h2",
      "[data-testid='status-home-bundle-escalation']",
      "[data-testid='bundle-escalation-notice']",
      "[data-testid='status-home-authoritative-blocks'] button",
      "[data-testid='timeline-target-neutral-callout']",
      "[data-testid='timeline-target-technical-blocker']",
      "[data-testid='delivery-confirmation-card'] button",
      "[data-testid='human-request-modal'] button[data-testid='modal-high-risk-accept-btn']",
    ];
    for (const selector of checkSelectors) {
      for (const el of Array.from(document.querySelectorAll(selector))) {
        if (!isVisible(el) || el.closest("details:not([open])")) continue;
        const style = window.getComputedStyle(el);
        const fg = parseRgba(style.color);
        if (!fg) continue;
        const bg = effectiveBg(el);
        const fgRgb = composite(fg, bg);
        const r = ratio(fgRgb, bg);
        if (r < 4.5) {
          contrastFailures.push({
            selector,
            text: (el.textContent || "").trim().slice(0, 40),
            ratio: Number(r.toFixed(2)),
          });
        }
      }
    }

    return { global, orphanedInputs, contrastFailures };
  });

  expect(result.global.lang, `${label}: html[lang]`).toBe("zh-CN");
  expect(result.global.title.length, `${label}: document.title`).toBeGreaterThan(0);
  expect(result.global.viewport, `${label}: viewport meta`).not.toContain("user-scalable=no");
  expect(result.global.horizontalOverflowPx, `${label}: zero horizontal overflow`).toBeLessThanOrEqual(1);
  expect(result.orphanedInputs, `${label}: zero orphaned form inputs`).toEqual([]);
  expect(result.contrastFailures, `${label}: WCAG AA contrast >= 4.5:1 on key controls`).toEqual([]);
}

function attachErrorGuards(page: Page) {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(String(err));
  });
  return {
    assertClean(label: string) {
      expect(consoleErrors, `${label}: zero console.error`).toEqual([]);
      expect(pageErrors, `${label}: zero uncaught pageerror / unhandled rejection`).toEqual([]);
    },
  };
}

test("View 1 & 4a: HomeHall Overview shows running elapsed, 4+2 chips, neutral escalation, and whole-card authoritative block lock", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const blockActionCalls: { block_id: string; action: string; expected_generation: number }[] = [];
  let releaseUnlock!: () => void;
  const unlockGate = new Promise<void>((resolve) => {
    releaseUnlock = resolve;
  });
  let blockResolved = false;

  const nowIso = new Date().toISOString();
  const startedIso = new Date(Date.now() - 12 * 60_000 - 35_000).toISOString();
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  snapshot.authoritative_blocks = [];
  snapshot.human_collaboration.human_requests.items = [];

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        headers: { "Set-Cookie": "meta_research_csrf=qa-token; Path=/" },
        body: JSON.stringify(body),
      });

    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: blockResolved ? 15 : 14,
        revision_domain: snapshot.revision_domain ?? "qa-domain-1",
        observed_at: nowIso,
        updated_at: nowIso,
        state: "running",
        phase: "bundle",
        current_task: {
          kind: "target",
          title: "多队列稳健性消融与误差校准",
          run_ref: "tr_qa_01",
          target_ref: "t_run_1",
          status: "running",
          started_at: startedIso,
        },
        waiting_reason: null,
        pending_requests: 1,
        foreground: snapshot.research_control.foreground,
        bundle_summary: {
          total: 7,
          counts: {
            committed: 2,
            running: 1,
            pending: 1,
            semantic_barrier: 1,
            technical_blocker: 1,
            cancelled: 1,
          },
          report_accepted: false,
          skipped: false,
          escalation: {
            kind: "scope_adjustment",
            reason: "原始对照组缺失队列 C 的时间对齐字段，建议在综合阶段确认是否缩小比较范围",
            details: "其余 2 个队列已完成可复现评测并交付完整指标。",
            suggested_changes: "将队列 C 拆分至下一轮补充清洗。",
          },
          notes: null,
        },
        authoritative_blocks: blockResolved
          ? []
          : [
              {
                block_id: "target:t_tech_1:target_rejection_limit_reached",
                scope_kind: "target",
                scope_ref: "t_tech_1",
                target_ref: "t_tech_1",
                run_ref: "tr_tech_1",
                block_reason: "target_rejection_limit_reached",
                generation: 3,
                allowed_actions: ["acknowledge_and_continue", "reset_retry_budget"],
                summary: "Target paused after consecutive rejections",
                summary_zh: "工作项连续校验未通过，已暂停等待人工确认",
                action_hint_zh: "请确认已排除输入路径或格式问题后，再选择继续推进或重置重试配额。",
              },
            ],
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/snapshot") {
      return json({ ...snapshot, revision: blockResolved ? 15 : 14 });
    }
    if (url.pathname === "/api/v1/authoritative-blocks/actions" && req.method() === "POST") {
      const payload = JSON.parse(req.postData() || "{}");
      blockActionCalls.push(payload);
      await unlockGate;
      blockResolved = true;
      return json({
        status: "resolved",
        block_id: payload.block_id,
        scope_kind: payload.scope_kind,
        scope_ref: payload.scope_ref,
        run_ref: payload.run_ref ?? null,
        target_ref: payload.target_ref ?? null,
        resource_key: null,
        block_reason: "target_rejection_limit_reached",
        action: payload.action,
        previous_generation: 3,
        generation: 4,
        resolved_at: Math.floor(Date.now() / 1000),
      });
    }
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname === "/api/v1/research-timeline/quests") {
      return json({
        schema_ref: "meta-research/timeline-quests/v1",
        status: "ready",
        items: [{ quest_ref: snapshot.research_control.foreground.quest_ref, goal: snapshot.research_space.current_quest.goal }],
        next_offset: null,
      });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });

    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/");

  await expect(page.getByTestId("home-hall-view")).toBeVisible();
  await expect(page.getByTestId("current-task-elapsed")).toContainText("已持续运行");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("共 7 项");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText(/已交付\s*2/);
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText(/科学障碍\s*1/);
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText(/执行遇阻\s*1/);
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText(/已取消\s*1/);

  const escalation = page.getByTestId("status-home-bundle-escalation");
  await expect(escalation).toContainText("原始对照组缺失队列 C");
  await expect(escalation).toHaveAttribute("data-tone", "neutral");

  const blockList = page.getByTestId("status-home-authoritative-blocks");
  const blockCard = blockList.locator("[data-submitting]").first();
  const btn1 = blockCard.getByRole("button", { name: "确认并继续" });
  const btn2 = blockCard.getByRole("button", { name: "重置重试配额并继续" });
  await expect(btn1).toBeEnabled();
  await expect(btn2).toBeEnabled();

  // P1-08: Hover primary authoritative-block button and assert WCAG AA contrast >= 4.5:1
  await btn1.hover();
  const hoverContrast = await btn1.evaluate((el) => {
    const parseRgb = (str: string): [number, number, number] => {
      const m = str.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
      return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [0, 0, 0];
    };
    const lum = (rgb: [number, number, number]) => {
      const [r, g, b] = rgb.map((v) => {
        const c = v / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const cs = getComputedStyle(el);
    const l1 = lum(parseRgb(cs.color));
    const l2 = lum(parseRgb(cs.backgroundColor));
    return {
      color: cs.color,
      bg: cs.backgroundColor,
      ratio: (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05),
    };
  });
  expect(hoverContrast.ratio, `Primary block hover contrast (${hoverContrast.color} on ${hoverContrast.bg})`).toBeGreaterThanOrEqual(4.5);

  await runA11yAndLayoutAudit(page, "HomeHall-Running-1440");
  await maybeShot(page, "01-homehall-running-1440.png", true);

  // Click action 1 -> ENTIRE card locks immediately, sibling button 2 is disabled!
  await btn1.click();
  await expect(blockCard).toHaveAttribute("data-submitting", "true");
  await expect(blockCard.getByRole("button", { name: "正在提交…" })).toBeDisabled();
  await expect(btn2).toBeDisabled();
  expect(blockActionCalls).toHaveLength(1);
  expect(blockActionCalls[0]).toMatchObject({ action: "acknowledge_and_continue", expected_generation: 3 });

  releaseUnlock();
  await expect(blockList.locator("[data-submitting]")).toHaveCount(0);

  // P1-07: Mobile 390x844 above-the-fold priority & zero overflow
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  const titleBox = await page.locator("#current-task-title").boundingBox();
  const elapsedBox = await page.getByTestId("current-task-elapsed").boundingBox();
  const distBox = await page.getByTestId("status-home-bundle-distribution").boundingBox();
  expect(titleBox && titleBox.y + titleBox.height, "Mobile 390px current task heading above 844px").toBeLessThanOrEqual(844);
  expect(elapsedBox && elapsedBox.y + elapsedBox.height, "Mobile 390px elapsed timer above 844px").toBeLessThanOrEqual(844);
  expect(distBox && distBox.y + distBox.height, "Mobile 390px 4+2 chips above 844px").toBeLessThanOrEqual(844);

  await runA11yAndLayoutAudit(page, "HomeHall-Running-390");
  await maybeShot(page, "01b-homehall-running-390.png", true);

  errors.assertClean("View 1 HomeHall");
});

test("View 5: Completion Confirmation Card distinguishes awaiting_quest_completion from completed, prevents double-click, and survives reload with pending_quest_completion=null", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const decisionCalls: unknown[] = [];
  let releaseDecision!: () => void;
  const decisionGate = new Promise<void>((resolve) => {
    releaseDecision = resolve;
  });
  // #10 regression: POST first returns human_confirmed (async verification), then status/snapshot advances to ended.
  let completionStage: "awaiting" | "verifying" | "ended" = "awaiting";

  const nowIso = new Date().toISOString();
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const questRef = "q_qa_1";
  snapshot.research_control.foreground = {
    quest_ref: questRef,
    stage: "reasoning",
    question_ref: "qn_qa_1",
    cycle_ref: "c_qa_3",
    status: "active",
  };
  snapshot.research_space.current_quest.quest_ref = questRef;
  snapshot.authoritative_blocks = [];
  snapshot.human_collaboration.human_requests.items = [];

  const makeCompletion = (stage: "awaiting" | "verifying" | "ended") => ({
    context_ref: "qctx_qa_001",
    status:
      stage === "ended"
        ? "ended"
        : stage === "verifying"
          ? "human_confirmed"
          : "awaiting_human_confirmation",
    quest: { quest_ref: questRef, status: stage === "ended" ? "ended" : "active" },
    candidate_completion_ref: "cand_qa_001",
    candidate_completion_hash: "cand_hash_qa_001",
    candidate_completion: {
      title: "跨队列特征校准与可复现验证研究已完成全部核心里程碑",
      rationale: "三组独立队列均完成稳健性检验，主要指标较基线提升且全部原始产物与复现脚手架已归档。",
      deliverables: [
        { version_ref: "av_report_1", title: "最终综合研究报告.md", path: "report/final_report.md" },
        { version_ref: "av_table_1", title: "全队列指标汇总表.csv", path: "metrics/summary.csv" },
      ],
    },
    source: { quest_ref: questRef, cycle_ref: "c_qa_3", scientific_outcome_ref: "out_qa_3" },
    goal_revision: {
      goal_revision_ref: "goal_rev_qa_2",
      background:
        "本项目面向多中心时序观测数据，旨在排查跨设备漂移对特征泛化的真实影响。\n\n背景补充：前期已排除了采样率失配假设，当前聚焦归一化策略与低信噪比样本的边界条件。",
      goal: {
        goal: "评估并验证跨队列特征校准方案的稳健性与泛化边界",
        completion_criteria: "至少完成 3 个独立队列的对照评测、消融分析并输出可复现综合报告。",
      },
    },
    human_confirmation: {
      status: stage === "awaiting" ? "preview_ready" : "confirmed",
      preview: { status: "current", ref: "prev_qa_1", hash: "prev_hash_qa_1" },
      decision: stage === "awaiting" ? null : { decision: "confirmed", decided_at: nowIso },
    },
    domain_acceptance: { status: stage === "ended" ? "accepted" : "not_attempted" },
    ending_transition: null,
    successor_cycle: null,
    pending_guidance: { has_pending: false, pending_count: 0, items: [] },
  });

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        headers: { "Set-Cookie": "meta_research_csrf=qa-token; Path=/" },
        body: JSON.stringify(body),
      });

    if (url.pathname === "/api/v1/status") {
      const isEnded = completionStage === "ended";
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: completionStage === "ended" ? 23 : completionStage === "verifying" ? 22 : 21,
        revision_domain: snapshot.revision_domain ?? "qa-domain-2",
        observed_at: nowIso,
        updated_at: nowIso,
        state: isEnded ? "completed" : "awaiting_quest_completion",
        current_task: {
          kind: "stage",
          title: "研究判断",
          run_ref: "sr_qa_3",
          target_ref: null,
          status: "completed",
        },
        waiting_reason: null,
        pending_requests: 0,
        foreground: {
          quest_ref: questRef,
          stage: "reasoning",
          question_ref: "qn_qa_1",
          cycle_ref: "c_qa_3",
          status: isEnded ? "completed" : "active",
        },
        pending_quest_completion: isEnded
          ? null
          : {
              quest_ref: questRef,
              source_outcome_ref: "out_qa_3",
              candidate_completion_ref: "cand_qa_001",
              context_ref: "qctx_qa_001",
              decision: completionStage === "verifying" ? "confirmed" : null,
            },
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/snapshot") {
      return json({
        ...snapshot,
        revision: completionStage === "ended" ? 23 : completionStage === "verifying" ? 22 : 21,
        quest_completion: { status: "ready", current: makeCompletion(completionStage) },
      });
    }
    if (url.pathname === "/api/v1/quest-completions/current") {
      return json(makeCompletion(completionStage));
    }
    if (url.pathname === "/api/v1/quest-completions/qctx_qa_001/decision" && req.method() === "POST") {
      decisionCalls.push(JSON.parse(req.postData() || "{}"));
      await decisionGate;
      completionStage = "verifying";
      return json(makeCompletion("verifying"));
    }
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });

    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/");

  const card = page.getByTestId("delivery-confirmation-card");
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute("data-card-state", "awaiting_quest_completion");
  await expect(card).toContainText("待你确认结题");
  await expect(card).toContainText("最终综合研究报告.md");
  await expect(card).toContainText("跨设备漂移");

  await runA11yAndLayoutAudit(page, "Completion-Awaiting-1440");
  await maybeShot(page, "05-completion-awaiting-1440.png", true);

  const confirmBtn = card.getByRole("button", { name: "确认交付并结束研究" });
  const rejectBtn = card.getByRole("button", { name: "暂不结题，继续研究" });
  await confirmBtn.click();
  await expect(card.getByRole("button", { name: "正在确认…" })).toBeDisabled();
  await expect(rejectBtn).toBeDisabled();
  expect(decisionCalls).toHaveLength(1);

  releaseDecision();
  await expect(card).toHaveAttribute("data-card-state", "advancing");
  await expect(card).toContainText("核验归档中");

  // Backend finishes async verification -> status & snapshot advance from human_confirmed to ended
  completionStage = "ended";
  await page.evaluate(() => {
    window.dispatchEvent(new Event("online"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(card).toHaveAttribute("data-card-state", "completed");
  await expect(card).toContainText("已确认结题");

  // P1-03: Reload after completion when status.pending_quest_completion === null
  await page.reload({ waitUntil: "domcontentloaded" });
  const reloadedCard = page.getByTestId("delivery-confirmation-card");
  await expect(reloadedCard).toBeVisible();
  await expect(reloadedCard).toHaveAttribute("data-card-state", "completed");
  await expect(reloadedCard).toContainText("已确认结题");
  await expect(reloadedCard).toContainText("最终综合研究报告.md");

  await runA11yAndLayoutAudit(page, "Completion-Ended-1440");
  errors.assertClean("View 5 Completion Confirmation");
});

test("View 2: P1 Overview Timeline displays 4+2 badges, non-red semantic_barrier/pending, neutral escalation, exact trailing-zero metrics, and Goal background", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const questRef = snapshot.research_control.foreground.quest_ref;
  const questionRef = snapshot.research_control.foreground.question_ref;
  const cycleRef = snapshot.research_control.foreground.cycle_ref;

  snapshot.human_collaboration.human_requests.items = [];
  snapshot.human_collaboration.human_requests.waiting = { scope: "none", safe_meaningful_runnable_exists: true };
  snapshot.research_space.current_quest.background =
    "本课题基于跨实验台多模态采集样本，需同时兼顾定量精确指标与定性结构核查，并保留完整来源追溯。";
  snapshot.readiness.checks = [{ name: "database", status: "ready" }];
  snapshot.health_alerts = [];
  snapshot.authoritative_blocks = [];

  const overviewPayload = {
    schema_ref: "meta-research/research-overview/v1",
    status: "ready",
    quest_ref: questRef,
    question_ref: questionRef,
    cycle_ref: cycleRef,
    cycle_ordinal: 2,
    foreground: snapshot.research_control.foreground,
    findings: {
      quest: [{ quest_ref: questRef, question_ref: questionRef, cycle_ref: cycleRef, cycle_ordinal: 1, epoch: 1, text: "第一轮已确认归一化漂移为主因。", text_field: "essence", source: { outcome_ref: "out_1" } }],
      question: [],
      cycle: [],
    },
    cycles: [
      {
        cycle_ref: cycleRef,
        question_ref: questionRef,
        ordinal: 2,
        idea: {
          candidates: [
            { key: "cand_norm", title: "分位点稳健归一化路线", summary: "针对长尾离群样本抑制幅值偏移" },
          ],
        },
        plan: {
          work_briefs: [
            { key: "b_eval", title: "多队列对照评测与尾零精度复核", metric_keys: ["Macro-F1", "ECE"] },
          ],
        },
        bundle_summary: {
          total: 5,
          counts: { committed: 1, semantic_barrier: 1, technical_blocker: 1, cancelled: 1, running: 0, pending: 1 },
          report_accepted: true,
          skipped: false,
          escalation: {
            kind: "scope_adjustment",
            reason: "切片 B2 标签口径与前期定义不一致，需研究判断决定是否单独建模",
            details: "基线对照已交付可复现结果。",
            suggested_changes: "将切片 B2 转为下一轮独立子问题。",
          },
          notes: "已完成本轮全部可控工作项收口。",
        },
        reasoning: {
          transition_label: "进入下一轮聚焦验证",
          key_findings_count: 3,
          cruxes_count: 1,
          essence: "稳健归一化在主队列显著领先，切片 B2 的语义前提偏差已明确边界。",
        },
        stages: {
          idea: [{ stage: "idea", status: "accepted", epoch: 1, source: { outcome_ref: "idea_1" } }],
          plan: [{ stage: "plan", status: "accepted", epoch: 1, source: { outcome_ref: "plan_1" } }],
          bundle: [{ stage: "bundle", status: "report_accepted", epoch: 1, source: { outcome_ref: "bundle_1" } }],
          reasoning: [{ stage: "reasoning", status: "accepted", epoch: 1, source: { outcome_ref: "reason_1" } }],
        },
        targets: [
          {
            target_ref: "t_qa_commit",
            target_key: "主队列稳健归一化对照",
            status: "committed",
            commit_ref: "cm_1",
            metrics_rows: [
              {
                run_key: "r1",
                method_label: "QuantileNorm-v2",
                metrics: [
                  { key: "Macro-F1", value_text: "0.8500" },
                  { key: "ECE", value_text: "0.0210" },
                ],
                verdict: "优于基线",
                evaluation_status: "measurement_accepted",
              },
              {
                run_key: "r2",
                method_label: "Baseline-ZScore",
                metrics: [
                  { key: "Macro-F1", value_text: "0.7810" },
                  { key: "ECE", value_text: "0.0490" },
                ],
                verdict: "基准对照",
                evaluation_status: "measurement_accepted",
              },
            ],
            metrics_rows_total: 6,
            metrics_rows_truncated: true,
            research_note_excerpt: "三折交叉验证方差下降 34%，全部尾零精度已由原始评测文件核对。",
          },
          {
            target_ref: "t_qa_sem",
            target_key: "切片 B2 标签一致性核查",
            status: "semantic_barrier",
            blocker: { code: "target_semantic_change_required", summary_zh: "切片 B2 存在双峰标注口径，与当前统一假设不兼容" },
          },
          {
            target_ref: "t_qa_tech",
            target_key: "高并发仿真器压力运行",
            status: "technical_blocker",
            blocker: { code: "target_worker_crash", summary_zh: "外部仿真进程因显存不足意外退出" },
          },
          {
            target_ref: "t_qa_cancel",
            target_key: "旧线性插值对照备选",
            status: "cancelled",
            blocker: { code: "target_cancelled", summary_zh: "主路线已显著收敛，本备选按计划取消" },
          },
          {
            target_ref: "t_qa_auth_wait",
            target_key: "全队列 4 卡高风险消融",
            status: "pending",
            blocker: { code: "target_high_risk_authorization_required", summary_zh: "等待人类批准高风险单次执行授权" },
          },
        ],
      },
    ],
    reason: null,
  };

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown) => route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/research-overview") return json(overviewPayload);
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname === "/api/v1/research-timeline/quests") {
      return json({
        schema_ref: "meta-research/timeline-quests/v1",
        status: "ready",
        items: [{ quest_ref: questRef, goal: snapshot.research_space.current_quest.goal }],
        next_offset: null,
      });
    }
    if (url.pathname === "/api/v1/research-library/questions") {
      return json({
        status: "ready",
        items: [{ question_ref: questionRef, name: "跨队列特征归一化稳健性验证", status: "active", summary_source: "reasoning" }],
        next_offset: null,
      });
    }
    if (url.pathname.includes("/timeline-summaries")) {
      return json({
        schema_ref: "meta-research/timeline-summaries/v1",
        quest_ref: questRef,
        revision: 3,
        observed_at: Math.floor(Date.now() / 1000),
        nodes: [
          { node_key: `question:${questionRef}`, kind: "question", status: "ready", summary_kind: "process", summary: "正在推进多队列稳健归一化验证与边界切片排查。", sources: [] },
          { node_key: `cycle:${cycleRef}`, kind: "cycle", status: "ready", summary_kind: "tentative_finding", summary: "主队列稳健归一化显著提升，切片 B2 存在语义标签偏差待综合评估。", sources: [] },
        ],
      });
    }
    if (url.pathname.includes("/root-sessions")) {
      return json({
        schema_ref: "meta-research/root-sessions/v1",
        status: "ready",
        quest_ref: questRef,
        limited: false,
        active_session_refs: [],
        sessions: [
          {
            session_ref: "rs_bundle_qa",
            root_session_ref: "rs_bundle_qa",
            kind: "stage",
            stage: "bundle",
            quest_ref: questRef,
            question_ref: questionRef,
            cycle_ref: cycleRef,
            title: "执行与证据 · 主控会话",
            short_title: "执行与证据",
            status: "completed",
            is_current: true,
            is_executing: false,
            operations: [],
          },
        ],
      });
    }
    if (url.pathname.includes("/goal/history")) {
      return json({
        items: [
          {
            goal_revision_ref: "goal_rev_qa_1",
            sequence: 1,
            origin: "initialization",
            goal: snapshot.research_space.current_quest.goal,
            background: snapshot.research_space.current_quest.background,
            completion_criteria: snapshot.research_space.current_quest.completion_criteria,
          },
        ],
        next_offset: null,
      });
    }
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshot.revision ?? 30,
        revision_domain: snapshot.revision_domain,
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "running",
        current_task: null,
        waiting_reason: null,
        pending_requests: 0,
        foreground: snapshot.research_control.foreground,
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], nodes: [], active_session_refs: [], limited: false, cycles: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?workspace=1");

  const timeline = page.getByTestId("pane-timeline");
  await expect(timeline).toBeVisible();
  await expect(timeline.getByTestId("bundle-escalation-notice")).toContainText("范围调整");
  await expect(timeline.getByTestId("bundle-escalation-notice")).toHaveAttribute("data-tone", "neutral");

  // Exact trailing zeros visible inline + honest run-record count
  await expect(timeline).toContainText("0.8500");
  await expect(timeline).toContainText("0.0210");
  await expect(timeline).toContainText("共 6 条运行记录，已载入 2 条，当前展示 2 条");

  // P1-02: pending target awaiting high-risk authorization MUST stay pending & neutral
  const authWaitTarget = timeline.locator('[data-target-ref="t_qa_auth_wait"]');
  await expect(authWaitTarget).toHaveAttribute("data-status", "pending");
  await expect(authWaitTarget.getByTestId("timeline-target-technical-blocker")).toHaveCount(0);
  await expect(authWaitTarget).toContainText("等待人类批准高风险单次执行授权");

  // Semantic barrier neutral (zero red blocker)
  const semTarget = timeline.locator('[data-target-ref="t_qa_sem"]');
  await expect(semTarget).toHaveAttribute("data-status", "semantic_barrier");
  await expect(semTarget.getByTestId("timeline-target-neutral-callout")).toContainText("科学障碍说明");
  await expect(semTarget.getByTestId("timeline-target-technical-blocker")).toHaveCount(0);

  // Technical blocker keeps red blocker callout
  const techTarget = timeline.locator('[data-target-ref="t_qa_tech"]');
  await expect(techTarget).toHaveAttribute("data-status", "technical_blocker");
  await expect(techTarget.getByTestId("timeline-target-technical-blocker")).toContainText("执行遇阻说明");

  // Goal anchor shows 含背景 and opens GoalHistoryDialog with full background
  const goalStrip = page.getByTestId("goal-anchor-strip");
  await expect(goalStrip).toContainText("含背景");
  await goalStrip.getByRole("button", { name: /目标历史|含背景|演进/ }).first().click();
  await expect(page.getByTestId("goal-history-dialog")).toContainText("跨实验台多模态采集样本");
  await page.keyboard.press("Escape");

  await runA11yAndLayoutAudit(page, "Overview-Timeline-1440");
  await maybeShot(page, "02-overview-timeline-1440.png", false);

  await page.setViewportSize({ width: 800, height: 900 });
  await runA11yAndLayoutAudit(page, "Overview-Timeline-800");
  errors.assertClean("View 2 Overview Timeline");
});

test("View 3: ResearchLibrary shows Route-B counts, summary_source, directory breadcrumbs/focus, folded JSON, and soft refreshRevision reload", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  snapshot.human_collaboration.human_requests.items = [];
  snapshot.human_collaboration.human_requests.waiting = { scope: "none", safe_meaningful_runnable_exists: true };
  snapshot.research_assets.items = [];
  snapshot.research_assets.total_count = 12;

  let datasetFetchCount = 0;
  let snapshotRevision = snapshot.revision ?? 10;

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown) =>
      route.fulfill({
        contentType: "application/json",
        headers: { "Set-Cookie": "meta_research_csrf=qa-token; Path=/" },
        body: JSON.stringify(body),
      });

    if (url.pathname === "/api/v1/snapshot") {
      return json({
        ...snapshot,
        revision: snapshotRevision,
        research_assets: { ...snapshot.research_assets, revision: snapshotRevision },
      });
    }
    if (url.pathname === "/api/v1/research-assets") return json({ ...snapshot.research_assets, revision: snapshotRevision });
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshotRevision,
        revision_domain: snapshot.revision_domain,
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "running",
        current_task: null,
        waiting_reason: null,
        pending_requests: 0,
        foreground: snapshot.research_control.foreground,
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname === "/api/v1/research-library/questions") {
      return json({
        items: [
          {
            question_ref: "qn_1",
            name: "跨设备信号漂移成因分析",
            stage: "reasoning",
            disposition: "completed",
            summary: "已通过三组队列交叉对比定位主漂移因子。",
            summary_source: "reasoning",
          },
          {
            question_ref: "qn_2",
            name: "低信噪比切片补充清洗方案",
            stage: "idea",
            summary: "拟验证分位点截断与去噪滤波对边界切片的影响。",
            summary_source: "objective",
          },
        ],
        next_offset: null,
        query_revision: "qrev_q1",
      });
    }
    if (url.pathname === "/api/v1/research-library/datasets") {
      datasetFetchCount += 1;
      return json({
        items: [
          {
            dataset_ref: "ds_cohort_a",
            name: datasetFetchCount > 1 ? "多中心临床队列数据集（已同步更新）" : "多中心临床队列数据集",
            summary: "包含 3 个中心的原始时序与校准标注目录。",
            source: "/data/external/cohort_a",
            custody: "linked_local",
            source_count: 2,
            derived_count: 3,
            reference_count: 5,
            reader: {
              operation_id: "research_memory.content.read",
              arguments: { source_ref: "ds_cohort_a", version_ref: "av_ds_1" },
            },
          },
        ],
        next_offset: null,
        query_revision: "qrev_ds1",
      });
    }
    if (url.pathname === "/api/v1/research-content") {
      const entryPath = url.searchParams.get("entry_path");
      if (!entryPath) {
        return json({
          kind: "directory",
          entry_path: null,
          custody: "linked_local",
          subtree_bytes: 2_516_582,
          access_path: null,
          access_path_omitted_reason: "subtree_exceeds_limit",
          total: 2,
          items: [
            {
              kind: "directory",
              path: "src",
              size: 1_572_864,
              reader: { operation_id: "research_memory.content.read", arguments: { source_ref: "ds_cohort_a", version_ref: "av_ds_1", entry_path: "src" } },
            },
            {
              kind: "file",
              path: "README.md",
              size: 1_420,
              reader: { operation_id: "research_memory.content.read", arguments: { source_ref: "ds_cohort_a", version_ref: "av_ds_1", entry_path: "README.md" } },
            },
          ],
          next_offset: null,
        });
      }
      if (entryPath === "src") {
        return json({
          kind: "directory",
          entry_path: "src",
          custody: "linked_local",
          subtree_bytes: 1_572_864,
          access_path: "/data/external/cohort_a/src",
          total: 1,
          items: [
            {
              kind: "file",
              path: "src/preprocess.py",
              size: 4_096,
              reader: { operation_id: "research_memory.content.read", arguments: { source_ref: "ds_cohort_a", version_ref: "av_ds_1", entry_path: "src/preprocess.py" } },
            },
          ],
          next_offset: null,
        });
      }
      return json({
        kind: "file",
        entry_path: entryPath,
        custody: "linked_local",
        total_bytes: 4_096,
        text: "# preprocess.py\ndef normalize_signal(x):\n    return (x - x.mean()) / (x.std() + 1e-6)\n",
        complete: true,
        next_offset: null,
      });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?workspace=1&panel=research-assets");

  const workspace = page.getByTestId("research-library-workspace");
  await expect(workspace).toBeVisible();

  await expect(workspace).toContainText("研究判断");
  await expect(workspace).toContainText("问题目标");
  const firstDetails = workspace.locator("details").first();
  await expect(firstDetails).not.toHaveAttribute("open", "");

  await workspace.getByTestId("p3-tab-datasets").click();
  await expect(workspace.getByTestId("library-route-b-counts")).toContainText("来源 2");
  await expect(workspace.getByTestId("library-route-b-counts")).toContainText("派生 3");
  await expect(workspace.getByTestId("library-route-b-counts")).toContainText("引用 5");

  await workspace.getByRole("button", { name: "阅读原文" }).click();
  const reader = page.getByTestId("p3-content-reader");
  await expect(reader).toBeVisible();
  const meta = reader.getByTestId("library-content-meta");
  await expect(meta).toContainText("本地外链");
  await expect(meta).toContainText("2.40 MB");
  await expect(reader.getByTestId("library-access-path-omitted")).toContainText("子目录");

  // Drill into src/ -> verify breadcrumb and heading focus (P2-02)
  await reader.getByRole("button", { name: /src/ }).first().click();
  const crumb = reader.getByTestId("library-dir-breadcrumb");
  await expect(crumb).toBeVisible();
  await expect(crumb).toContainText("返回上一级目录");
  await expect(reader).toContainText("src/preprocess.py");
  await expect(reader.locator("h3, h4").first()).toBeFocused();

  await runA11yAndLayoutAudit(page, "ResearchLibrary-Subdir-1440");
  await maybeShot(page, "03-research-library-1440.png", false);

  // Parent snapshot revision bump while focus is inside search box:
  // Soft reload must update list WITHOUT destroying reader state or stealing focus!
  const searchInput = workspace.getByTestId("p3-search-input");
  await searchInput.focus();
  snapshotRevision += 1;
  await page.evaluate(() => {
    window.dispatchEvent(new Event("online"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(workspace).toContainText("多中心临床队列数据集（已同步更新）");
  await expect(crumb).toBeVisible();
  await expect(reader).toContainText("src/preprocess.py");
  await expect(searchInput).toBeFocused();

  // Navigate back up one level using breadcrumb button -> focus returns to heading
  await crumb.getByRole("button", { name: /返回上一级目录/ }).click();
  await expect(reader).toContainText("README.md");
  await expect(reader.locator("h3, h4").first()).toBeFocused();

  errors.assertClean("View 3 ResearchLibrary");
});

test("View 4b: High-Risk Authorization renders pure natural language, folds raw JSON/64-hex, and restores Escape focus", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const original = snapshot.human_collaboration.human_requests.items[0];
  const highRiskReq = {
    ...original,
    request_ref: "hr_high_risk_qa_1",
    kind: "capability_authorization",
    obligation: "请决定是否批准本次高风险单次研究任务执行授权。",
    required_authorization: {
      capability: "execute_high_risk_target",
      scope: {
        authorization_mode: "single_target",
        quest_ref: snapshot.research_control.foreground.quest_ref,
        stage_request_ref: "sr_bundle_qa_1",
        graph_ref: "graph_qa_1",
        target_ref: "t_qa_auth_wait",
        target_spec_hash: "b".repeat(64),
      },
    },
    target_assertion: {
      schema_ref: "meta-research/root-agent-human-request-target/v1",
      condition: {
        schema_ref: "meta-research/target-execution-assertion/v1",
        target_ref: "t_qa_auth_wait",
        risk_class: "high",
      },
      help_context: {
        background:
          "当前工作来自已接受的研究计划。\n实验目的：在独立算力节点执行全队列 4 卡消融验证并输出可复现指标。\n约束：仅写入受控产物目录，不改动原始挂载数据集。",
        problem: "当前精确工作被标记为高风险（4 卡长时间算力占用），执行前需要单次授权。",
        requested_delivery: "请决定为当前精确工作授予或拒绝单次执行授权。",
        impact: "授权并通过精确绑定检查后可恢复当前工作；其他独立普通工作继续推进。",
      },
    },
    responses: [],
    evaluation: null,
    disposition: null,
    direct_waiters: [],
  };
  snapshot.human_collaboration.human_requests.items = [highRiskReq];
  snapshot.human_collaboration.human_requests.waiting = { scope: "local", other_blockers: [], safe_meaningful_runnable_exists: true };
  snapshot.human_collaboration.companion.messages = [];
  snapshot.human_collaboration.companion.agent_proposals = [];

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown) => route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname.includes("/handoff")) {
      return json({ request_ref: highRiskReq.request_ref, revision: highRiskReq.revision, is_current: true, sections: [] });
    }
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshot.revision ?? 30,
        revision_domain: snapshot.revision_domain,
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "waiting_human",
        current_task: null,
        waiting_reason: null,
        pending_requests: 1,
        foreground: snapshot.research_control.foreground,
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?workspace=1&panel=permission-request");

  const outer = page.getByTestId("human-request-modal");
  await expect(outer).toBeVisible();
  await expect(outer).toContainText("高风险单次授权");
  await expect(outer).toContainText("高风险单次研究任务执行");
  await expect(outer).toContainText("全队列 4 卡消融验证");
  await expect(outer).toContainText("同意后");
  await expect(outer).toContainText("拒绝后");
  // 64-hex hash must NOT be visible before expanding 技术详情
  const visibleOuterText = await outer.innerText();
  expect(visibleOuterText).not.toContain("b".repeat(32));

  await runA11yAndLayoutAudit(page, "HumanRequest-HighRisk-1440");
  await maybeShot(page, "04-human-request-high-risk-1440.png", false);

  const acceptBtn = outer.getByTestId("modal-high-risk-accept-btn");
  await acceptBtn.click();
  const review = page.getByRole("dialog", { name: "审阅正式回应" });
  await expect(review).toBeVisible();
  await expect(review).toContainText("高风险单次授权");
  await expect(review).toContainText("高风险单次研究任务执行");
  await expect(review).toContainText("全队列 4 卡消融验证");
  const visibleReviewText = await review.innerText();
  expect(visibleReviewText).not.toContain("b".repeat(32));

  await runA11yAndLayoutAudit(page, "HumanRequest-HighRisk-Review-1440");

  // Escape closes secondary review dialog and returns focus cleanly to Accept button
  await page.keyboard.press("Escape");
  await expect(review).toBeHidden();
  await expect(outer).toBeVisible();
  await expect(acceptBtn).toBeFocused();

  errors.assertClean("View 4b High-Risk Authorization");
});

test("View 6: QuestionTree, P4 Wide-Screen Writing (Route A honest single session), and Persistent Companion Markdown pass QA & A11y", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const questRef = snapshot.research_control.foreground.quest_ref;
  const questionRef = snapshot.research_control.foreground.question_ref;

  snapshot.human_collaboration.human_requests.items = [];
  const companionScopeRef =
    snapshot.human_collaboration.companion.scope_ref || `quest:${questRef}`;
  snapshot.human_collaboration.companion.scope_ref = companionScopeRef;
  snapshot.human_collaboration.companion.messages = [
    {
      message_ref: "cmp_qa_1:user",
      scope_ref: companionScopeRef,
      role: "user",
      content: "帮我总结本轮关键发现",
      status: "completed",
      created_at: Math.floor(Date.now() / 1000) - 60,
      native_session_generation: 1,
    },
    {
      message_ref: "cmp_qa_1:assistant",
      scope_ref: companionScopeRef,
      role: "assistant",
      content: "### 本轮核心进展\n\n- **稳健归一化**在主队列提升至 `0.8500`\n- 切片 B2 存在语义前提差异，建议下轮拆题核查",
      status: "completed",
      created_at: Math.floor(Date.now() / 1000) - 30,
      native_session_generation: 1,
    },
  ];
  snapshot.human_collaboration.companion.native_session_generation = 1;
  snapshot.human_collaboration.companion.can_start_new_session = true;

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-qa.test") return route.abort();
    const json = (body: unknown) => route.fulfill({ contentType: "application/json", body: JSON.stringify(body) });
    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh", codex_fast_mode: false });
    if (url.pathname.endsWith("/runtime-conditions")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        text: JSON.stringify({ time_budget: "24h", literature: { mode: "oa_only" } }, null, 2),
        revision: "e".repeat(64),
        research_style: "balanced",
        literature_configuration: { mode: "oa_only", library_entry_url: "", institution_required: false },
        stage_models: { idea: "gpt-5.4", plan: "gpt-5.4", bundle: "gpt-5.4", target: "gpt-5.4", reasoning: "gpt-5.4" },
      });
    }
    if (url.pathname.endsWith("/research-time")) {
      return json({
        quest_ref: snapshot.research_control.foreground.quest_ref,
        revision: "f".repeat(64),
        approved_seconds: 86400,
        active_seconds: 5400,
        remaining_seconds: 81000,
        status: "within_budget",
      });
    }
    if (url.pathname === "/api/v1/codex/account") {
      return json({
        status: "authenticated",
        account: { email: "researcher@example.edu", plan: "pro" },
        login: null,
        quota: null,
      });
    }
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    if (url.pathname === "/api/v1/companion/files") {
      return json({
        files: [
          {
            workspace_ref: "ws_1",
            path: "deliverables/draft_v1.md",
            bytes: 1280,
            sha256: "c".repeat(64),
            readable: true,
            download_url: "/api/v1/companion/files/content?path=deliverables/draft_v1.md",
          },
        ],
        offset: 0,
        next_offset: null,
        limits: { max_bytes: 67_108_864 },
      });
    }
    if (url.pathname.includes("/companion/files/content")) {
      return route.fulfill({ contentType: "text/markdown; charset=utf-8", body: "# 初稿标题\n\n这是来自真实工作空间文件的正文内容。" });
    }
    if (url.pathname.includes(`/questions/${questionRef}/evidence`)) {
      return json({
        status: "ready",
        binding: { request_ref: "req_1", context_pack_ref: "cp_1", evidence_reference_revision: 1, question_receipt_ref: "qr_1" },
        items: [
          {
            evidence_ref: "ev_1",
            role: { receipt: { receipt_ref: "rr_1" } },
            asset: {
              display_name: "临床队列基线表.csv",
              media_type: "text/csv",
              integrity: "verified",
              availability: "available",
              content_hash: "d".repeat(64),
              receipt: { receipt_ref: "ar_1" },
            },
          },
        ],
      });
    }
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshot.revision ?? 30,
        revision_domain: snapshot.revision_domain,
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "running",
        current_task: null,
        waiting_reason: null,
        pending_requests: 0,
        foreground: snapshot.research_control.foreground,
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  // 1. P2 Question Tree + Persistent Right Companion
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?variant=A&view=questions&panel=question-tree");
  await expect(page.getByTestId("question-tree")).toBeVisible();
  const companion = page.getByTestId("pane-companion");
  await expect(companion).toBeVisible();
  await expect(companion).toContainText("本轮核心进展");
  await expect(companion.locator("strong").first()).toContainText("稳健归一化");
  await runA11yAndLayoutAudit(page, "QuestionTree-And-Companion-1440");
  await maybeShot(page, "06a-question-tree-companion-1440.png", false);

  // Switch Companion composer to 指导与材料 mode
  await companion.getByTestId("companion-mode-steering").click();
  await expect(companion.getByTestId("companion-steering-composer")).toBeVisible();
  await runA11yAndLayoutAudit(page, "Companion-Steering-1440");

  // 2. Navigate to P4 Writing Studio -> Right Global Companion automatically hides for wide-screen editing!
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "写作" }).click();
  await expect(page.getByTestId("pane-companion")).toHaveCount(0);
  await expect(page.locator("#mr-main-content")).toContainText("写作");
  await runA11yAndLayoutAudit(page, "WritingStudio-Wide-1440");
  await maybeShot(page, "06b-writing-studio-1440.png", false);

  // 3. Open Settings Center modal and verify accessibility & Escape close
  await page.getByRole("button", { name: "修改配置" }).click();
  const settingsDialog = page.getByRole("dialog").first();
  await expect(settingsDialog).toBeVisible();
  await runA11yAndLayoutAudit(page, "SettingsCenter-Modal-1440");
  await maybeShot(page, "06c-settings-center-1440.png", false);
  await page.keyboard.press("Escape");
  await expect(settingsDialog).toBeHidden();

  // 4. #17 regression: At 800px narrow viewport on Question Tree, Companion is accessible via slide-over drawer and Escape restores focus
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "问题树" }).click();
  await page.setViewportSize({ width: 800, height: 900 });
  const openCompanionBtn = page.getByRole("button", { name: "展开研究助手" }).first();
  await openCompanionBtn.click();
  const mobileDrawer = page.getByTestId("mobile-companion-drawer");
  await expect(mobileDrawer).toBeVisible();
  await expect(mobileDrawer).toContainText("本轮核心进展");
  await runA11yAndLayoutAudit(page, "Mobile-Companion-Drawer-800");
  await page.keyboard.press("Escape");
  await expect(mobileDrawer).toBeHidden();
  await expect(openCompanionBtn).toBeFocused();

  // 5. R2-1 regression: ?companion=1 drawer close clears URL & survives reload; popstate back/forward syncs mobile drawer
  await page.goto("http://r9-qa.test/?variant=A&view=questions&panel=question-tree&companion=1");
  await expect(page.getByTestId("question-tree")).toBeVisible();
  await expect(mobileDrawer).toBeVisible();
  await mobileDrawer.getByRole("button", { name: "隐藏研究助手" }).click();
  await expect(mobileDrawer).toBeHidden();
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);

  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("question-tree")).toBeVisible();
  await expect(mobileDrawer).toHaveCount(0);
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);

  // Build same-document history entries: library (no companion=1) -> question-tree with companion=1
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "研究资料" }).click();
  await expect(page.getByTestId("research-library-workspace")).toBeVisible();
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);

  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "问题树" }).click();
  await expect(page.getByTestId("question-tree")).toBeVisible();
  await page.getByRole("button", { name: "与助手讨论此题" }).first().click();
  await expect(mobileDrawer).toBeVisible();
  expect(new URL(page.url()).searchParams.get("companion")).toBe("1");

  // Browser Back (popstate) back to library without companion=1 auto-closes mobile drawer
  await page.goBack();
  await expect(page.getByTestId("research-library-workspace")).toBeVisible();
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);
  await expect(mobileDrawer).toBeHidden();

  // Browser Forward (popstate) back to question-tree with companion=1 auto-reopens mobile drawer
  await page.goForward();
  await expect(page.getByTestId("question-tree")).toBeVisible();
  expect(new URL(page.url()).searchParams.get("companion")).toBe("1");
  await expect(mobileDrawer).toBeVisible();

  // Close drawer, reopen via floating/header button (does not write companion=1), then browser Back still closes drawer
  await page.keyboard.press("Escape");
  await expect(mobileDrawer).toBeHidden();
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);
  await page.getByRole("button", { name: "展开研究助手" }).first().click();
  await expect(mobileDrawer).toBeVisible();
  expect(new URL(page.url()).searchParams.has("companion")).toBe(false);
  await page.goBack();
  await expect(page.getByTestId("research-library-workspace")).toBeVisible();
  await expect(mobileDrawer).toBeHidden();

  errors.assertClean("View 6 Tree + Writing + Companion");
});
