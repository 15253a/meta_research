import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";

const WEB_ROOT =
  process.env.META_RESEARCH_WEB_DIST ??
  resolve(import.meta.dirname, "../../src/meta_research/web_dist");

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

async function auditLayoutAndInputs(page: Page, label: string) {
  const report = await page.evaluate(() => {
    const horizontalOverflowPx = Math.max(
      0,
      document.documentElement.scrollWidth - window.innerWidth,
    );
    const isVisible = (el: Element): boolean => {
      const style = window.getComputedStyle(el);
      if (
        style.display === "none" ||
        style.visibility === "hidden" ||
        parseFloat(style.opacity) === 0
      ) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };
    const orphanedInputs = Array.from(
      document.querySelectorAll("input, select, textarea"),
    )
      .filter((el) => {
        if (!isVisible(el)) return false;
        if ((el as HTMLInputElement).type === "hidden") return false;
        if (el.closest("[hidden], [inert], details:not([open])")) return false;
        const id = el.id;
        const hasFor = Boolean(
          id && document.querySelector(`label[for="${CSS.escape(id)}"]`),
        );
        const hasAria = Boolean(
          el.getAttribute("aria-label") || el.getAttribute("aria-labelledby"),
        );
        return !hasFor && !hasAria && !el.closest("label");
      })
      .map((el) => el.getAttribute("data-testid") || el.tagName);
    return { horizontalOverflowPx, orphanedInputs };
  });
  expect(report.horizontalOverflowPx, `${label}: horizontal overflow must be 0`).toBe(0);
  expect(report.orphanedInputs, `${label}: every visible form control must have a label`).toEqual([]);
}

test("#12c-2 Chrome L1: P4 T0 lightweight snapshot launch, keyboard popover, single-session idempotent manual refresh, and busy guard", async ({
  page,
  context,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  const baseSnapshot = JSON.parse(
    await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"),
  );
  const questRef: string = baseSnapshot.research_control.foreground.quest_ref;
  const scopeRef = `quest:${questRef}`;
  const nowSec = Math.floor(Date.now() / 1000);

  const lockedAsset = {
    asset_ref: "asset_tpl000000001",
    version_ref: "asset_version_tpl000000001",
    content_hash: "a".repeat(64),
    manifest_hash: "b".repeat(64),
    display_name: "nature-manuscript-template.docx",
    media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    source_kind: "file",
    custody_mode: "managed",
    integrity: "verified",
    size_bytes: 48200,
    created_at: nowSec - 1200,
  };

  type MockSnapshot = {
    snapshot_ref: string;
    observed_at: string;
    quest_ref: string;
    question_ref: string | null;
    goal_revision_ref: string | null;
    availability: string;
    question_count: number;
    cycle_count: number;
    locked_materials_count: number;
    locked_materials: Array<{
      version_ref: string;
      asset_ref: string | null;
      role: string;
      display_name: string;
      media_type: string | null;
      custody: string | null;
    }>;
    visible_work_materials_count: number;
    has_pending_refresh: boolean;
  };

  type MockSession = {
    session_ref: string;
    scope_ref: string;
    session_kind: "assistant" | "writing" | "side";
    title: string | null;
    status: "open" | "closed";
    is_primary: boolean;
    parent_session_ref: string | null;
    forked_from_session_ref: string | null;
    native_session_generation: number;
    native_session_ref: string | null;
    is_busy: boolean;
    active_turn_count: number;
    turn_count: number;
    message_count: number;
    can_start_new_session: boolean;
    switch_block_reason: string | null;
    writing_config: Record<string, unknown> | null;
    writing_snapshot: MockSnapshot | null;
    has_auth_error: boolean;
    last_error_code: string | null;
    active_side_session: MockSession | null;
    created_at: number;
    updated_at: number;
  };

  const w1T0: MockSnapshot = {
    snapshot_ref: "wsnap_alpha0000001",
    observed_at: "2026-12-29T10:00:00Z",
    quest_ref: questRef,
    question_ref: null,
    goal_revision_ref: "goal_rev_000000000001",
    availability: "accepted_scientific_content",
    question_count: 1,
    cycle_count: 2,
    locked_materials_count: 1,
    locked_materials: [
      {
        version_ref: lockedAsset.version_ref,
        asset_ref: lockedAsset.asset_ref,
        role: "document_template",
        display_name: lockedAsset.display_name,
        media_type: lockedAsset.media_type,
        custody: "managed",
      },
    ],
    visible_work_materials_count: 1,
    has_pending_refresh: false,
  };

  const w2T0: MockSnapshot = {
    snapshot_ref: "wsnap_beta00000002",
    observed_at: "2026-12-29T09:15:00Z",
    quest_ref: questRef,
    question_ref: null,
    goal_revision_ref: "goal_rev_000000000001",
    availability: "accepted_scientific_content",
    question_count: 1,
    cycle_count: 1,
    locked_materials_count: 0,
    locked_materials: [],
    visible_work_materials_count: 1,
    has_pending_refresh: false,
  };

  const sessions: MockSession[] = [
    {
      session_ref: "companion_session_w1",
      scope_ref: scopeRef,
      session_kind: "writing",
      title: "Nature 主稿",
      status: "open",
      is_primary: false,
      parent_session_ref: null,
      forked_from_session_ref: null,
      native_session_generation: 1,
      native_session_ref: "nat-w1",
      is_busy: false,
      active_turn_count: 0,
      turn_count: 1,
      message_count: 2,
      can_start_new_session: true,
      switch_block_reason: null,
      writing_config: {
        document_type: "paper",
        include_presentation: false,
        task_scope: "full_document",
        output_directory: "deliverables/paper-w1",
        model: { kind: "current" },
        materials: [{ version_ref: lockedAsset.version_ref, role: "document_template" }],
        basis_observed_at: w1T0.observed_at,
        snapshot_ref: w1T0.snapshot_ref,
      },
      writing_snapshot: { ...w1T0 },
      has_auth_error: false,
      last_error_code: null,
      active_side_session: null,
      created_at: nowSec - 600,
      updated_at: nowSec - 120,
    },
    {
      session_ref: "companion_session_w2",
      scope_ref: scopeRef,
      session_kind: "writing",
      title: "组会汇报 PPT",
      status: "open",
      is_primary: false,
      parent_session_ref: null,
      forked_from_session_ref: null,
      native_session_generation: 1,
      native_session_ref: "nat-w2",
      is_busy: true,
      active_turn_count: 1,
      turn_count: 1,
      message_count: 2,
      can_start_new_session: false,
      switch_block_reason: "companion_session_busy",
      writing_config: {
        document_type: "presentation",
        include_presentation: true,
        task_scope: "full_document",
        output_directory: "deliverables/presentation-w2",
        model: { kind: "current" },
        materials: [],
        basis_observed_at: w2T0.observed_at,
        snapshot_ref: w2T0.snapshot_ref,
      },
      writing_snapshot: { ...w2T0 },
      has_auth_error: false,
      last_error_code: null,
      active_side_session: null,
      created_at: nowSec - 900,
      updated_at: nowSec - 30,
    },
  ];

  const messagesBySession: Record<string, Array<Record<string, unknown>>> = {
    companion_session_w1: [
      {
        message_ref: "int-w1-1:user",
        interaction_ref: "int-w1-1",
        session_ref: "companion_session_w1",
        role: "user",
        display_message: "请撰写 Nature 主稿第一版。",
        content:
          "请撰写 Nature 主稿第一版。\n\n写作任务（普通助手会话）：\n" +
          JSON.stringify({
            document_type: "paper",
            include_presentation: false,
            task_scope: "full_document",
            requirements: "请撰写 Nature 主稿第一版。",
            output_directory: "deliverables/paper-w1",
            model: { kind: "current" },
            writing_snapshot: {
              snapshot_ref: w1T0.snapshot_ref,
              observed_at: w1T0.observed_at,
            },
            materials: [
              {
                version_ref: lockedAsset.version_ref,
                role: "document_template",
                display_name: lockedAsset.display_name,
              },
            ],
          }),
        created_at: nowSec - 500,
        native_session_generation: 1,
      },
      {
        message_ref: "int-w1-1:assistant",
        interaction_ref: "int-w1-1",
        session_ref: "companion_session_w1",
        role: "assistant",
        status: "completed",
        content: "已依据 T0 轻快照按需读取模板与研究结论，初稿已写入 `deliverables/paper-w1/main.tex`。",
        created_at: nowSec - 420,
        native_session_generation: 1,
      },
    ],
    companion_session_w2: [
      {
        message_ref: "int-w2-1:user",
        interaction_ref: "int-w2-1",
        session_ref: "companion_session_w2",
        role: "user",
        display_message: "制作组会汇报 PPT。",
        content: "制作组会汇报 PPT。",
        created_at: nowSec - 200,
        native_session_generation: 1,
      },
    ],
  };

  let refreshPostCount = 0;
  let lastRefreshIdempotencyKey: string | null = null;
  let newSessionSeq = 3;

  await context.addCookies([
    {
      name: "meta_research_csrf",
      value: "csrf-t12c2-token",
      url: "http://r9-t12c2.test/",
    },
  ]);

  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    const json = (payload: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify(payload),
      });

    if (url.pathname === "/api/v1/events") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream; charset=utf-8",
        body: ": keepalive\n\n",
      });
    }
    if (url.pathname === "/api/v1/snapshot") {
      const snap = structuredClone(baseSnapshot);
      snap.human_collaboration.companion = {
        ...(snap.human_collaboration.companion ?? {}),
        scope_ref: scopeRef,
        session_ref: sessions[0].session_ref,
        sessions,
        messages: messagesBySession[sessions[0].session_ref] ?? [],
        workspace_path: "/tmp/quest-ws",
      };
      snap.research_assets = {
        items: [lockedAsset],
        total_count: 1,
        offset: 0,
        limit: 50,
        has_more: false,
      };
      return json(snap);
    }
    if (url.pathname === "/api/v1/companion/sessions" && method === "GET") {
      return json({ scope_ref: scopeRef, sessions });
    }
    if (url.pathname === "/api/v1/companion/sessions" && method === "POST") {
      const ref = `companion_session_w${newSessionSeq++}`;
      const created: MockSession = {
        session_ref: ref,
        scope_ref: scopeRef,
        session_kind: "writing",
        title: "新写作会话",
        status: "open",
        is_primary: false,
        parent_session_ref: null,
        forked_from_session_ref: null,
        native_session_generation: 1,
        native_session_ref: null,
        is_busy: false,
        active_turn_count: 0,
        turn_count: 0,
        message_count: 0,
        can_start_new_session: true,
        switch_block_reason: null,
        writing_config: null,
        writing_snapshot: null,
        has_auth_error: false,
        last_error_code: null,
        active_side_session: null,
        created_at: nowSec,
        updated_at: nowSec,
      };
      sessions.unshift(created);
      messagesBySession[ref] = [];
      return json(created, 201);
    }
    const msgsMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/messages$/);
    if (msgsMatch && method === "GET") {
      const sref = decodeURIComponent(msgsMatch[1]);
      const sess = sessions.find((s) => s.session_ref === sref) ?? sessions[0];
      return json({
        session: sess,
        turns: [],
        messages: messagesBySession[sref] ?? [],
        has_more: false,
        next_before_ordinal: null,
      });
    }
    const sideMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/side$/);
    if (sideMatch && method === "GET") {
      return json({
        parent_session_ref: decodeURIComponent(sideMatch[1]),
        side_session: null,
        turns: [],
        messages: [],
        has_more: false,
        next_before_ordinal: null,
      });
    }
    const refreshMatch = url.pathname.match(
      /^\/api\/v1\/companion\/sessions\/([^/]+)\/snapshot\/refresh$/,
    );
    if (refreshMatch && method === "POST") {
      const sref = decodeURIComponent(refreshMatch[1]);
      refreshPostCount += 1;
      lastRefreshIdempotencyKey = route.request().headers()["idempotency-key"] ?? null;
      // Add slight delay to observe loading/disabled state and verify double-click lock
      await new Promise((r) => setTimeout(r, 120));
      const target = sessions.find((s) => s.session_ref === sref);
      if (!target || !target.writing_snapshot) {
        return json({ detail: { code: "writing_snapshot_not_initialized" } }, 409);
      }
      const prevRef = target.writing_snapshot.snapshot_ref;
      const prevObs = target.writing_snapshot.observed_at;
      const updatedSnap: MockSnapshot = {
        ...target.writing_snapshot,
        snapshot_ref: "wsnap_refreshed001",
        observed_at: "2026-12-29T13:30:00Z",
        goal_revision_ref: "goal_rev_000000000002",
        question_count: 2,
        cycle_count: 3,
        has_pending_refresh: true,
      };
      target.writing_snapshot = updatedSnap;
      if (target.writing_config) {
        target.writing_config.basis_observed_at = updatedSnap.observed_at;
        target.writing_config.snapshot_ref = updatedSnap.snapshot_ref;
      }
      return json({
        session: target,
        snapshot: updatedSnap,
        previous_snapshot_ref: prevRef,
        delta: {
          previous_snapshot_ref: prevRef,
          snapshot_ref: updatedSnap.snapshot_ref,
          previous_observed_at: prevObs,
          observed_at: updatedSnap.observed_at,
          goal_changed: true,
          previous_goal_revision_ref: "goal_rev_000000000001",
          goal_revision_ref: "goal_rev_000000000002",
          added_questions: [{ question_ref: "question_new000000002" }],
          updated_questions: [],
          added_cycles: [{ cycle_ref: "cycle_new000000003" }],
          updated_cycles: [],
          added_visible_work_materials: [],
          removed_visible_work_materials: [],
          locked_materials_unchanged: true,
          removed_locked_materials: [],
          has_changes: true,
        },
        refreshed: true,
        replayed: false,
      });
    }
    if (url.pathname === "/api/v1/companion/messages" && method === "POST") {
      const body = JSON.parse(route.request().postData() ?? "{}");
      const targetRef = body.session_ref ?? sessions[0].session_ref;
      const target = sessions.find((s) => s.session_ref === targetRef);
      if (target && body.writing_request) {
        const launchSnap: MockSnapshot = {
          snapshot_ref: "wsnap_launch000003",
          observed_at: "2026-12-29T13:45:00Z",
          quest_ref: questRef,
          question_ref: null,
          goal_revision_ref: "goal_rev_000000000002",
          availability: "accepted_scientific_content",
          question_count: 2,
          cycle_count: 3,
          locked_materials_count: (body.writing_request.materials ?? []).length,
          locked_materials: (body.writing_request.materials ?? []).map((m: { version_ref: string; role: string }) => ({
            version_ref: m.version_ref,
            asset_ref: lockedAsset.asset_ref,
            role: m.role,
            display_name: lockedAsset.display_name,
            media_type: lockedAsset.media_type,
            custody: "managed",
          })),
          visible_work_materials_count: 1,
          has_pending_refresh: false,
        };
        target.writing_snapshot = launchSnap;
        target.turn_count = 1;
        target.message_count = 2;
        messagesBySession[targetRef] = [
          {
            message_ref: "int-launch:user",
            interaction_ref: "int-launch",
            session_ref: targetRef,
            role: "user",
            display_message: body.message,
            content: body.message,
            created_at: nowSec,
            native_session_generation: 1,
          },
        ];
      }
      return json(
        {
          interaction_ref: "int-launch",
          session_ref: targetRef,
          assistant_status: "queued",
        },
        202,
      );
    }
    if (url.pathname === "/api/v1/companion/files") {
      return json({ files: [], offset: 0, next_offset: null });
    }
    if (url.pathname.startsWith("/api/")) {
      return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    }
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  // 1) Navigate to P4 Writing at 1440px and verify real T0 snapshot badge + zero writing-inputs/ copy
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-t12c2.test/?view=questions&panel=question-tree");
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "写作" }).click();
  await expect(page.getByTestId("p4-writing-studio")).toBeVisible();
  const badgeBtn = page.getByTestId("p4-snapshot-badge-btn");
  await expect(badgeBtn).toBeVisible();
  await expect(badgeBtn).toContainText("T0 基准");
  await expect(badgeBtn).toContainText("锁定 1");

  // 2) Open T0 snapshot popover via keyboard (a11y) and inspect manifest details (zero 64-hex!)
  await badgeBtn.focus();
  await page.keyboard.press("Enter");
  const popover = page.getByTestId("p4-snapshot-popover");
  await expect(popover).toBeVisible();
  await expect(popover.getByTestId("p4-snapshot-ref")).toHaveText("wsnap_alpha0000001");
  await expect(popover).toContainText("基准稳定（未漂移）");
  await expect(popover).toContainText("nature-manuscript-template.docx");
  await expect(popover).toContainText("按需只读");
  const popoverText = await popover.innerText();
  expect(popoverText).not.toMatch(/[0-9a-f]{64}/);
  await auditLayoutAndInputs(page, "P4-T0-Snapshot-Popover-1440");

  // 3) Click manual refresh twice rapidly -> double-click guard fires ONLY 1 POST with Idempotency-Key!
  const refreshBtn = page.getByTestId("p4-snapshot-refresh-btn");
  await expect(refreshBtn).toBeEnabled();
  await Promise.all([refreshBtn.click(), refreshBtn.click()]);

  await expect(popover.getByTestId("p4-snapshot-ref")).toHaveText("wsnap_refreshed001");
  await expect(popover).toContainText("已刷新 · 待下一轮同步");
  await expect(popover.getByTestId("p4-snapshot-feedback")).toContainText("目标已更新");
  await expect(popover.getByTestId("p4-snapshot-feedback")).toContainText("新增 1 个问题");
  await expect(popover.getByTestId("p4-snapshot-feedback")).toContainText("新增 1 轮研究");
  expect(refreshPostCount).toBe(1);
  expect(lastRefreshIdempotencyKey).toBeTruthy();

  // 4) Switch to sibling parallel writing session W2 -> W2 snapshot UNCHANGED & refresh disabled while busy!
  await page.getByTestId("p4-session-switcher").click();
  await page.getByTestId("p4-session-item-companion_session_w2").click();
  await expect(page.getByTestId("p4-snapshot-refresh-btn")).toBeDisabled();
  await page.getByTestId("p4-snapshot-badge-btn").click();
  await expect(page.getByTestId("p4-snapshot-ref")).toHaveText("wsnap_beta00000002");
  await expect(page.getByTestId("p4-snapshot-popover")).toContainText("基准稳定（未漂移）");

  // 5) Open a new writing session launch card -> verify zero writing-inputs/ pre-copy copy & lock material launch!
  await page.getByTestId("p4-new-session-btn").click();
  await expect(page.getByTestId("p4-launch-card")).toBeVisible();
  await page.getByTestId("p4-materials-fold-toggle").click();
  const launchText = await page.getByTestId("p4-launch-card").innerText();
  expect(launchText).not.toContain("writing-inputs/");
  expect(launchText).toContain("按需只读");

  // 6) Verify 800px compact viewport has zero horizontal overflow & clean accessibility
  await page.setViewportSize({ width: 800, height: 900 });
  await page.getByTestId("p4-session-switcher").click();
  await page.getByTestId("p4-session-item-companion_session_w1").click();
  await expect(page.getByTestId("p4-snapshot-badge-btn")).toBeVisible();
  await auditLayoutAndInputs(page, "P4-T0-Snapshot-800");

  expect(consoleErrors, `console errors: ${consoleErrors.join("; ")}`).toEqual([]);
  expect(pageErrors, `page errors: ${pageErrors.join("; ")}`).toEqual([]);
});

test("#12c-2 Razor #5 Chrome L1: switching Quest mid-refresh aborts stale POST and never contaminates Quest B session list", async ({
  page,
  context,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(String(err)));

  const baseSnapshot = JSON.parse(
    await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"),
  );
  const questA = "quest_alpha000001";
  const questB = "quest_beta0000002";
  const nowSec = Math.floor(Date.now() / 1000);
  let activeQuest = questA;
  let releaseDelayedRefresh!: () => void;
  const refreshInFlight = new Promise<void>((resolveReady) => {
    releaseDelayedRefresh = resolveReady;
  });
  let refreshStartedResolve!: () => void;
  const refreshStarted = new Promise<void>((r) => {
    refreshStartedResolve = r;
  });

  const makeSession = (questRef: string, ref: string, title: string, snapRef: string) => ({
    session_ref: ref,
    scope_ref: `quest:${questRef}`,
    session_kind: "writing" as const,
    title,
    status: "open" as const,
    is_primary: false,
    parent_session_ref: null,
    forked_from_session_ref: null,
    native_session_generation: 1,
    native_session_ref: `nat-${ref}`,
    is_busy: false,
    active_turn_count: 0,
    turn_count: 1,
    message_count: 2,
    can_start_new_session: true,
    switch_block_reason: null,
    writing_config: {
      document_type: "report",
      include_presentation: false,
      task_scope: "full_document",
      output_directory: `deliverables/${ref}`,
      model: { kind: "current" },
      materials: [],
      basis_observed_at: "2026-12-29T10:00:00Z",
      snapshot_ref: snapRef,
    },
    writing_snapshot: {
      snapshot_ref: snapRef,
      observed_at: "2026-12-29T10:00:00Z",
      quest_ref: questRef,
      question_ref: null,
      goal_revision_ref: "goal_rev_000000000001",
      availability: "accepted_scientific_content",
      question_count: 1,
      cycle_count: 1,
      locked_materials_count: 0,
      locked_materials: [],
      visible_work_materials_count: 0,
      has_pending_refresh: false,
    },
    has_auth_error: false,
    last_error_code: null,
    active_side_session: null,
    created_at: nowSec - 300,
    updated_at: nowSec - 10,
  });

  const sessionA = makeSession(questA, "companion_session_qa1", "Quest A 专属论文", "wsnap_qa0000000001");
  const sessionB = makeSession(questB, "companion_session_qb1", "Quest B 专属报告", "wsnap_qb0000000002");

  await context.addCookies([
    { name: "meta_research_csrf", value: "csrf-t12c2-cross", url: "http://r9-t12c2-race.test/" },
  ]);

  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    const json = (payload: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify(payload),
      });

    if (url.pathname === "/api/v1/events") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream; charset=utf-8",
        body: ": keepalive\n\n",
      });
    }
    if (url.pathname === "/api/v1/snapshot") {
      const snap = structuredClone(baseSnapshot);
      const curSess = activeQuest === questA ? sessionA : sessionB;
      snap.research_control.foreground.quest_ref = activeQuest;
      snap.research_space.current_quest.quest_ref = activeQuest;
      snap.human_collaboration.companion = {
        ...(snap.human_collaboration.companion ?? {}),
        scope_ref: `quest:${activeQuest}`,
        session_ref: curSess.session_ref,
        sessions: [curSess],
        messages: [
          {
            message_ref: `${curSess.session_ref}:m1`,
            interaction_ref: `${curSess.session_ref}:i1`,
            session_ref: curSess.session_ref,
            role: "assistant",
            status: "completed",
            content: `${curSess.title} 正文`,
            created_at: nowSec - 10,
            native_session_generation: 1,
          },
        ],
        workspace_path: `/tmp/${activeQuest}`,
      };
      return json(snap);
    }
    if (url.pathname === "/api/v1/companion/sessions" && method === "GET") {
      const reqScope = url.searchParams.get("scope_ref");
      const list = reqScope === `quest:${questA}` ? [sessionA] : [sessionB];
      return json({ scope_ref: reqScope, sessions: list });
    }
    const msgsMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/messages$/);
    if (msgsMatch && method === "GET") {
      const sref = decodeURIComponent(msgsMatch[1]);
      const sess = sref === sessionA.session_ref ? sessionA : sessionB;
      return json({
        session: sess,
        turns: [],
        messages: [
          {
            message_ref: `${sref}:m1`,
            interaction_ref: `${sref}:i1`,
            session_ref: sref,
            role: "assistant",
            status: "completed",
            content: `${sess.title} 正文`,
            created_at: nowSec - 10,
            native_session_generation: 1,
          },
        ],
        has_more: false,
        next_before_ordinal: null,
      });
    }
    if (url.pathname.endsWith("/side") && method === "GET") {
      return json({
        parent_session_ref: sessionA.session_ref,
        side_session: null,
        turns: [],
        messages: [],
        has_more: false,
        next_before_ordinal: null,
      });
    }
    if (url.pathname === `/api/v1/companion/sessions/${sessionA.session_ref}/snapshot/refresh` && method === "POST") {
      refreshStartedResolve();
      await refreshInFlight;
      return json({
        session: {
          ...sessionA,
          writing_snapshot: {
            ...sessionA.writing_snapshot,
            snapshot_ref: "wsnap_qa_stale0009",
            observed_at: "2026-12-29T14:00:00Z",
            has_pending_refresh: true,
          },
        },
        snapshot: {
          ...sessionA.writing_snapshot,
          snapshot_ref: "wsnap_qa_stale0009",
          observed_at: "2026-12-29T14:00:00Z",
          has_pending_refresh: true,
        },
        previous_snapshot_ref: sessionA.writing_snapshot.snapshot_ref,
        delta: { has_changes: true, goal_changed: true },
        refreshed: true,
      });
    }
    if (url.pathname === "/api/v1/companion/files") {
      return json({ files: [], offset: 0, next_offset: null });
    }
    if (url.pathname.startsWith("/api/")) {
      return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    }
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-t12c2-race.test/?view=questions&panel=question-tree");
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "写作" }).click();
  await expect(page.getByTestId("p4-session-switcher")).toContainText("Quest A 专属论文");

  // Start refresh in Quest A and wait until the POST is in flight.
  await page.getByTestId("p4-snapshot-refresh-btn").click();
  await refreshStarted;

  // Switch backend active Quest to Quest B and trigger snapshot reload while Quest A refresh is still pending!
  activeQuest = questB;
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByTestId("p4-session-switcher")).toContainText("Quest B 专属报告");

  // Release Quest A's stale refresh response -> MUST NOT contaminate Quest B!
  releaseDelayedRefresh();
  await page.waitForTimeout(250);
  await expect(page.getByTestId("p4-session-switcher")).toContainText("Quest B 专属报告");
  await expect(page.getByTestId("p4-session-switcher")).not.toContainText("Quest A 专属论文");
  await page.getByTestId("p4-snapshot-badge-btn").click();
  await expect(page.getByTestId("p4-snapshot-ref")).toHaveText("wsnap_qb0000000002");

  expect(consoleErrors, `console errors: ${consoleErrors.join("; ")}`).toEqual([]);
  expect(pageErrors, `page errors: ${pageErrors.join("; ")}`).toEqual([]);
});
