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

    // WCAG 2.1 contrast check on key visible badges and primary headings/buttons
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
      ".status-state",
      ".bundle-count-chip",
      ".escalation-callout",
      ".authoritative-block-card b",
      ".authoritative-block-actions button",
      ".research-timeline-target-state[data-status]",
      ".timeline-target-callout",
      ".library-badge",
      ".library-count-pill",
      ".hc-auth-tag",
      ".delivery-btn-primary",
      ".delivery-btn-secondary",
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
  expect(result.contrastFailures, `${label}: WCAG AA contrast >= 4.5:1 on key badges/controls`).toEqual([]);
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

test("View 1 & 4a: StatusHome Overview shows running elapsed, 4+2 chips, neutral escalation, and whole-card authoritative block lock", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const blockActionCalls: { block_id: string; action: string; expected_generation: number }[] = [];
  let releaseUnlock!: () => void;
  const unlockGate = new Promise<void>((resolve) => {
    releaseUnlock = resolve;
  });
  let blockResolved = false;

  const nowIso = new Date().toISOString();
  const startedIso = new Date(Date.now() - 12 * 60_000 - 35_000).toISOString();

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
        revision_domain: "qa-domain-1",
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
        foreground: {
          quest_ref: "q_qa_1",
          stage: "bundle",
          question_ref: "qn_qa_1",
          cycle_ref: "c_qa_1",
          status: "active",
        },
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
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/host-resources") return json({ status: "ready", cpu_percent: 28, memory_used_gb: 14.2, memory_total_gb: 64, gpus: [] });
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [] });

    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/");

  await expect(page.getByTestId("current-task-elapsed")).toContainText("已持续运行");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("共 7 项");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("已交付 2");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("科学障碍 1");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("执行遇阻 1");
  await expect(page.getByTestId("status-home-bundle-distribution")).toContainText("已取消 1");

  const escalation = page.getByTestId("status-home-bundle-escalation");
  await expect(escalation).toContainText("原始对照组缺失队列 C");
  await expect(escalation).toHaveAttribute("data-tone", "neutral");

  // Authoritative block card whole-card lock test
  const blockList = page.getByTestId("status-home-authoritative-blocks");
  const blockCard = blockList.locator(".authoritative-block-card").first();
  const btn1 = blockCard.getByRole("button", { name: "确认并继续" });
  const btn2 = blockCard.getByRole("button", { name: "重置重试配额并继续" });
  await expect(btn1).toBeEnabled();
  await expect(btn2).toBeEnabled();

  // P1-08: Hover primary authoritative-block button and assert computed WCAG AA contrast >= 4.5:1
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
  expect(hoverContrast.ratio, `Primary authoritative-block hover contrast (${hoverContrast.color} on ${hoverContrast.bg}) must be >= 4.5`).toBeGreaterThanOrEqual(4.5);

  await runA11yAndLayoutAudit(page, "StatusHome-Running-1440");
  await maybeShot(page, "01-overview-running-blocks-1440.png", true);

  // Click action 1 -> ENTIRE card locks immediately, sibling button 2 is disabled!
  await btn1.click();
  await expect(blockCard).toHaveAttribute("data-submitting", "true");
  await expect(blockCard.getByRole("button", { name: "正在提交…" })).toBeDisabled();
  await expect(btn2).toBeDisabled();
  expect(blockActionCalls).toHaveLength(1);
  expect(blockActionCalls[0]).toMatchObject({ action: "acknowledge_and_continue", expected_generation: 3 });

  releaseUnlock();
  await expect(blockList).toHaveCount(0);

  // P1-07: Mobile 390x844 first-screen priority & zero overlap with language switcher
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  const titleBox = await page.locator("#current-task-title").boundingBox();
  const elapsedBox = await page.getByTestId("current-task-elapsed").boundingBox();
  const distBox = await page.getByTestId("status-home-bundle-distribution").boundingBox();
  expect(titleBox && titleBox.y + titleBox.height, "Mobile 390px current task heading must fit above the 844px fold").toBeLessThanOrEqual(844);
  expect(elapsedBox && elapsedBox.y + elapsedBox.height, "Mobile 390px elapsed duration must fit above the 844px fold").toBeLessThanOrEqual(844);
  expect(distBox && distBox.y + distBox.height, "Mobile 390px 4+2 distribution chips must fit above the 844px fold").toBeLessThanOrEqual(844);

  const langBox = await page.locator(".status-home .output-language-control").boundingBox();
  const stageBoxes = await page.locator(".spectrum-stage").evaluateAll((nodes) =>
    nodes.map((n) => {
      const r = n.getBoundingClientRect();
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
    }),
  );
  expect(langBox, "StatusHome must expose in-flow OutputLanguageControl").not.toBeNull();
  for (const sb of stageBoxes) {
    const overlaps =
      langBox!.x < sb.right &&
      langBox!.x + langBox!.width > sb.left &&
      langBox!.y < sb.bottom &&
      langBox!.y + langBox!.height > sb.top;
    expect(overlaps, "OutputLanguageControl must never overlap any spectrum stage card").toBe(false);
  }

  await runA11yAndLayoutAudit(page, "StatusHome-Running-390");
  await maybeShot(page, "01b-overview-running-390.png", true);

  errors.assertClean("View 1 StatusHome");
});

test("View 5: Completion Confirmation Card distinguishes awaiting_quest_completion from completed and prevents double-click", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const decisionCalls: unknown[] = [];
  let releaseDecision!: () => void;
  const decisionGate = new Promise<void>((resolve) => {
    releaseDecision = resolve;
  });
  let isEnded = false;

  const nowIso = new Date().toISOString();
  const makeCompletion = (ended: boolean) => ({
    context_ref: "qctx_qa_001",
    status: ended ? "ended" : "awaiting_human_confirmation",
    quest: { quest_ref: "q_qa_1", status: ended ? "ended" : "active" },
    candidate_completion_ref: "cand_qa_001",
    candidate_completion: {
      title: "跨队列特征校准与可复现验证研究已完成全部核心里程碑",
      rationale: "三组独立队列均完成稳健性检验，主要指标较基线提升且全部原始产物与复现脚手架已归档。",
      deliverables: [
        { version_ref: "av_report_1", title: "最终综合研究报告.md", path: "report/final_report.md" },
        { version_ref: "av_table_1", title: "全队列指标汇总表.csv", path: "metrics/summary.csv" },
      ],
    },
    source: { quest_ref: "q_qa_1", cycle_ref: "c_qa_3", scientific_outcome_ref: "out_qa_3" },
    goal_revision: {
      goal_revision_ref: "goal_rev_qa_2",
      background:
        "本项目面向多中心时序观测数据，旨在排查跨设备漂移对特征泛化的真实影响。\n\n背景补充：前期已排除了采样率失配假设，当前聚焦归一化策略与低信噪比样本的边界条件，所有结论需附可复现数据版本与定性/定量双重核验记录。",
      goal: {
        goal: "评估并验证跨队列特征校准方案的稳健性与泛化边界",
        completion_criteria: "至少完成 3 个独立队列的对照评测、消融分析并输出可复现综合报告。",
      },
    },
    human_confirmation: {
      status: ended ? "confirmed" : "preview_ready",
      preview: { status: "current", ref: "prev_qa_1", hash: "prev_hash_qa_1" },
      decision: ended ? { decision: "confirmed", decided_at: nowIso } : null,
    },
    domain_acceptance: { status: ended ? "accepted" : "not_attempted" },
    pending_guidance: { has_pending: false, pending_count: 0 },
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
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: isEnded ? 22 : 21,
        revision_domain: "qa-domain-2",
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
          quest_ref: "q_qa_1",
          stage: "reasoning",
          question_ref: "qn_qa_1",
          cycle_ref: "c_qa_3",
          status: isEnded ? "completed" : "active",
        },
        // Real backend runtime_status.py clears pending_quest_completion to null once ended!
        pending_quest_completion: isEnded
          ? null
          : {
              quest_ref: "q_qa_1",
              source_outcome_ref: "out_qa_3",
              candidate_completion_ref: "cand_qa_001",
              context_ref: "qctx_qa_001",
              decision: null,
            },
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/quest-completions/current") {
      return json(makeCompletion(isEnded));
    }
    if (url.pathname === "/api/v1/quest-completions/qctx_qa_001/decision" && req.method() === "POST") {
      decisionCalls.push(JSON.parse(req.postData() || "{}"));
      await decisionGate;
      isEnded = true;
      return json(makeCompletion(true));
    }
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/host-resources") return json({ status: "ready", cpu_percent: 12, memory_used_gb: 8.1, memory_total_gb: 64, gpus: [] });
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [] });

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

  const awaitingBadgeBg = await page
    .locator('[data-testid="runtime-status"] .status-state')
    .evaluate((el) => getComputedStyle(el).backgroundColor);

  await runA11yAndLayoutAudit(page, "Completion-Awaiting-1440");
  await maybeShot(page, "05a-completion-awaiting-1440.png", true);

  // Double-click protection: rapid click sends exactly 1 POST while buttons lock
  const confirmBtn = card.getByRole("button", { name: "确认交付并结束研究" });
  const rejectBtn = card.getByRole("button", { name: "继续研究，重新评估" });
  await confirmBtn.click();
  await expect(card.getByRole("button", { name: "正在确认…" })).toBeDisabled();
  await expect(rejectBtn).toBeDisabled();
  expect(decisionCalls).toHaveLength(1);

  releaseDecision();
  await expect(card).toHaveAttribute("data-card-state", "completed");
  await expect(card).toContainText("已确认结题");

  // P1-03: Reload after completion when status.pending_quest_completion === null -> archived deliverables card MUST remain!
  await page.reload({ waitUntil: "domcontentloaded" });
  const reloadedCard = page.getByTestId("delivery-confirmation-card");
  await expect(reloadedCard).toBeVisible();
  await expect(reloadedCard).toHaveAttribute("data-card-state", "completed");
  await expect(reloadedCard).toContainText("已确认结题");
  await expect(reloadedCard).toContainText("最终综合研究报告.md");

  const completedBadgeBg = await page
    .locator('[data-testid="runtime-status"] .status-state')
    .evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(completedBadgeBg, "awaiting_quest_completion and completed must be visually distinct").not.toBe(awaitingBadgeBg);
  await expect(page.getByTestId("runtime-status")).toContainText("本次研究已完成");
  await expect(page.getByTestId("runtime-status")).not.toContainText("等待你审阅下方结题确认卡");

  await runA11yAndLayoutAudit(page, "Completion-Ended-1440");
  await maybeShot(page, "05b-completion-ended-1440.png", true);
  errors.assertClean("View 5 Completion Confirmation");
});

test("View 2: Timeline displays 4+2 badges, non-red semantic_barrier, neutral escalation, trailing-zero metrics, and Goal background", async ({ page }) => {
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
      question: [{ quest_ref: questRef, question_ref: questionRef, cycle_ref: cycleRef, cycle_ordinal: 1, epoch: 1, text: "局部校准在低信噪比切片上显著降低方差。", text_field: "essence", source: { outcome_ref: "out_1" } }],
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
            { key: "cand_align", title: "时域相位对齐路线", summary: "在特征提取前对齐跨设备采样延迟" },
          ],
        },
        plan: {
          work_briefs: [
            { key: "b_eval", title: "多队列对照评测与尾零精度复核", metric_keys: ["Macro-F1", "ECE"] },
            { key: "b_check", title: "低信噪比切片边界核查", metric_keys: ["Recall@5"] },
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
            drilldown: { research_note_version_ref: "av_note_1", result_asset_version_ref: "av_res_1" },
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
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/events" || url.pathname.includes("projection/stream")) {
      return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    }
    if (url.pathname === "/api/v1/research-timeline/quests" || url.pathname === "/api/v1/research-library/quests" || url.pathname === "/api/v1/quests") {
      return json({
        schema_ref: "meta-research/timeline-quests/v1",
        status: "ready",
        items: [{ quest_ref: questRef, goal: snapshot.research_space.current_quest.goal }],
        next_offset: null,
      });
    }
    if (url.pathname === "/api/v1/research-timeline/questions" || url.pathname === "/api/v1/research-library/questions") {
      return json({
        status: "ready",
        items: [{ question_ref: questionRef, name: "跨队列特征归一化稳健性验证", status: "active", summary_source: "reasoning" }],
        next_offset: null,
      });
    }
    if (url.pathname.includes("/timeline-summaries")) {
      return json({
        status: "ready",
        quest_ref: questRef,
        observed_at: Math.floor(Date.now() / 1000),
        nodes: {
          [`question:${questionRef}`]: { status: "ready", summary_kind: "process", summary: "正在推进多队列稳健归一化验证与边界切片排查。", sources: [] },
          [`cycle:${cycleRef}`]: { status: "ready", summary_kind: "tentative_finding", summary: "主队列稳健归一化显著提升，切片 B2 存在语义标签偏差待综合评估。", sources: [] },
        },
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
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: 30,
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
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], nodes: {}, active_session_refs: [], limited: false, cycles: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?workspace=1");

  const timeline = page.getByRole("region", { name: "研究时间线", exact: true });
  await expect(timeline).toBeVisible();
  await expect(timeline.getByTestId("bundle-escalation-notice")).toContainText("范围调整");
  await expect(timeline.getByTestId("bundle-escalation-notice")).toHaveAttribute("data-tone", "neutral");

  // Exact trailing zeros visible inline without clicking + P2-01 honest run-record count
  await expect(timeline).toContainText("0.8500");
  await expect(timeline).toContainText("0.0210");
  await expect(timeline).toContainText("共 6 条运行记录，已载入 2 条，当前展示 2 条");

  // P1-02: Pending target awaiting high-risk authorization MUST stay pending & neutral (NOT red technical_blocker)
  const authWaitTarget = timeline.locator('[data-target-ref="t_qa_auth_wait"]');
  await expect(authWaitTarget).toHaveAttribute("data-status", "pending");
  await expect(authWaitTarget.locator(".timeline-target-blocker")).toHaveCount(0);
  await expect(authWaitTarget).toContainText("等待人类批准高风险单次执行授权");

  // Semantic barrier rendered neutrally (NOT red .timeline-target-blocker)
  const semTarget = timeline.locator('[data-target-ref="t_qa_sem"]');
  await expect(semTarget).toHaveAttribute("data-status", "semantic_barrier");
  await expect(semTarget.locator(".timeline-target-callout[data-tone='semantic_barrier']")).toContainText("科学障碍说明");
  await expect(semTarget.locator(".timeline-target-blocker")).toHaveCount(0);

  // Technical blocker keeps red blocker callout
  const techTarget = timeline.locator('[data-target-ref="t_qa_tech"]');
  await expect(techTarget).toHaveAttribute("data-status", "technical_blocker");
  await expect(techTarget.locator(".timeline-target-blocker")).toContainText("执行遇阻说明");

  // Goal evolution shows background hint and comfortable expanded view
  const goalBox = page.getByLabel("研究目标版本");
  await expect(goalBox).toContainText("含背景");
  await goalBox.locator("summary").first().click();
  await expect(goalBox).toContainText("跨实验台多模态采集样本");

  await runA11yAndLayoutAudit(page, "Workspace-Timeline-1440");
  await maybeShot(page, "02-workspace-timeline-1440.png", false);

  // Scroll timeline directly onto Bundle skeleton + escalation + exact metrics table
  await timeline.scrollIntoViewIfNeeded();
  await timeline.getByTestId("timeline-bundle-skeleton").scrollIntoViewIfNeeded();
  await page.waitForTimeout(150);
  await maybeShot(page, "02b-workspace-timeline-targets-1440.png", false);

  // Scroll the timeline scroll container so t_qa_commit exact metrics table sits at the top of the pane
  await timeline.locator('[data-target-ref="t_qa_commit"]').evaluate((el) => {
    el.scrollIntoView({ block: "start", behavior: "instant" });
  });
  await page.waitForTimeout(150);
  await maybeShot(page, "02c-workspace-timeline-metrics-1440.png", false);

  await page.setViewportSize({ width: 800, height: 900 });
  await runA11yAndLayoutAudit(page, "Workspace-Timeline-800");
  errors.assertClean("View 2 Timeline");
});

test("View 3: ResearchLibrary shows Route-B counts, summary_source, directory breadcrumbs/metadata, folded JSON, and soft refreshRevision reload", async ({ page }) => {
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
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/events" || url.pathname.includes("projection/stream")) {
      return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    }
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
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?panel=research-assets");

  const dialog = page.locator(".asset-dialog");
  await expect(dialog).toBeVisible();

  // Questions tab: summary_source badges & folded technical details
  await expect(dialog).toContainText("摘要来源：研究判断");
  await expect(dialog).toContainText("摘要来源：问题目标");
  const firstCardDetails = dialog.locator(".library-card").first().locator("details.tech-details-fold");
  await expect(firstCardDetails).not.toHaveAttribute("open", "");

  // Datasets tab: Route-B 3 counts + directory browsing + breadcrumb back
  await dialog.getByRole("tab", { name: "数据集", exact: true }).click();
  await expect(dialog.getByTestId("library-route-b-counts")).toContainText("来源 2");
  await expect(dialog.getByTestId("library-route-b-counts")).toContainText("派生 3");
  await expect(dialog.getByTestId("library-route-b-counts")).toContainText("引用 5");

  await dialog.getByRole("button", { name: "阅读原文" }).click();
  const meta = dialog.getByTestId("library-content-meta");
  await expect(meta).toContainText("本地外链目录（linked_local）");
  await expect(meta).toContainText("2.40 MB");
  await expect(dialog.getByTestId("library-access-path-omitted")).toContainText("子目录");
  await expect(dialog.locator(".library-dir-row", { hasText: "src/" })).toContainText("1.50 MB");
  await expect(dialog.locator(".library-dir-row", { hasText: "README.md" })).toContainText("1.4 KB");

  // Drill into src/ -> verify breadcrumb, right-pane heading focus (P2-02), and return to parent
  await dialog.getByRole("button", { name: "src/", exact: true }).click();
  const crumb = dialog.getByTestId("library-dir-breadcrumb");
  await expect(crumb).toBeVisible();
  await expect(crumb).toContainText("返回上一级目录");
  await expect(dialog.locator(".library-dir-row", { hasText: "src/preprocess.py" })).toContainText("4.0 KB");
  await expect(dialog.locator(".library-original h4")).toBeFocused();

  await runA11yAndLayoutAudit(page, "ResearchLibrary-Subdir-1440");
  await maybeShot(page, "03-research-library-directory-1440.png", false);

  // Trigger a parent snapshot revision bump while focus is on the search box:
  // ResearchLibrary must soft-reload left list WITHOUT destroying right-pane directory OR stealing focus!
  const searchInput = dialog.locator(".library-search input");
  await searchInput.focus();
  snapshotRevision += 1;
  await page.evaluate(() => {
    window.dispatchEvent(new Event("online"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(dialog).toContainText("多中心临床队列数据集（已同步更新）");
  await expect(crumb).toBeVisible();
  await expect(dialog.locator(".library-dir-item-btn", { hasText: "src/preprocess.py" })).toBeVisible();
  await expect(searchInput).toBeFocused();

  // Navigate back up one level using breadcrumb button -> focus moves cleanly to directory heading
  await crumb.getByRole("button", { name: /返回上一级目录/ }).click();
  await expect(dialog.locator(".library-dir-item-btn", { hasText: "README.md" })).toBeVisible();
  await expect(dialog.getByTestId("library-dir-breadcrumb")).toHaveCount(0);
  await expect(dialog.locator(".library-original h4")).toBeFocused();

  // Press Escape -> modal closes cleanly
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  errors.assertClean("View 3 ResearchLibrary");
});

test("View 4b: High-Risk Authorization renders pure natural language, folds raw JSON, and preserves Escape focus return", async ({ page }) => {
  const errors = attachErrorGuards(page);
  const snapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const original = snapshot.human_collaboration.human_requests.items[0];
  // P1-01: Real backend execute_high_risk_target contract (bundle_contract.py:139 + semantic_owner_gateway.py:1815)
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
    if (url.pathname === "/api/v1/preferences") return json({ output_language: "zh" });
    if (url.pathname === "/api/v1/events" || url.pathname.includes("projection/stream")) {
      return route.fulfill({ contentType: "text/event-stream", body: ": qa\n\n" });
    }
    if (url.pathname.includes("/handoff")) {
      return json({ request_ref: highRiskReq.request_ref, revision: highRiskReq.revision, is_current: true, sections: [] });
    }
    if (url.pathname.startsWith("/api/")) return json({ status: "ready", items: [], sessions: [], cycles: [] });
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-qa.test/?workspace=1&panel=permission-request");

  const outer = page.getByRole("dialog", { name: "需要你处理的事项", exact: true });
  await expect(outer).toBeVisible();
  await expect(outer).toContainText("高风险单次授权");
  await expect(outer).toContainText("高风险单次研究任务执行");
  await expect(outer).toContainText("全队列 4 卡消融验证");
  await expect(outer).toContainText("同意后：");
  await expect(outer).toContainText("拒绝后：");
  // Raw JSON & 64-hex target_spec_hash stay folded inside collapsed <details>
  await expect(outer.locator(".hc-auth-summary-card details.tech-details-fold")).not.toHaveAttribute("open", "");
  await expect(outer.locator(".hc-auth-summary-card details.tech-details-fold pre")).toBeHidden();

  await runA11yAndLayoutAudit(page, "HumanCollab-HighRisk-Card-1440");
  await maybeShot(page, "04a-human-collab-high-risk-1440.png", false);

  // Click Accept -> secondary review modal opens with pure natural language + folded raw JSON
  const acceptBtn = outer.getByRole("button", { name: "接受", exact: true });
  await acceptBtn.click();
  const review = page.getByRole("dialog", { name: "审阅正式回应", exact: true });
  await expect(review).toBeVisible();
  await expect(review).toContainText("高风险单次授权");
  await expect(review).toContainText("高风险单次研究任务执行");
  await expect(review).toContainText("全队列 4 卡消融验证");
  await expect(review.locator("details.tech-details-fold")).not.toHaveAttribute("open", "");
  // Raw JSON <pre> inside collapsed details must NOT be visible before expanding
  await expect(review.locator("details.tech-details-fold pre")).toBeHidden();

  await runA11yAndLayoutAudit(page, "HumanCollab-HighRisk-Review-1440");
  await maybeShot(page, "04b-human-collab-high-risk-review-1440.png", false);

  // Escape closes review modal and restores focus cleanly to Accept button
  await page.keyboard.press("Escape");
  await expect(review).toBeHidden();
  await expect(outer).toBeVisible();
  await expect(acceptBtn).toBeFocused();

  errors.assertClean("View 4b High-Risk Authorization");
});
