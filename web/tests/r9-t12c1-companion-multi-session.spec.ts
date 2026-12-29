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
  expect(
    report.horizontalOverflowPx,
    `${label}: horizontal overflow must be 0`,
  ).toBe(0);
  expect(
    report.orphanedInputs,
    `${label}: every visible form control must have a label`,
  ).toEqual([]);
}

test("#12c-1 Chrome L1: Companion & P4 Writing multi-session parallel switching, per-session model/rekey isolation, and /side full closed loop", async ({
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

  // Stateful mock backend faithful to #12c-1 HTTP contract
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
    has_auth_error: boolean;
    last_error_code: string | null;
    active_side_session: MockSession | null;
    created_at: number;
    updated_at: number;
  };

  type MockMessage = {
    message_ref: string;
    scope_ref: string;
    session_ref: string;
    session_kind: "assistant" | "writing" | "side";
    ordinal: number;
    role: "user" | "assistant";
    content: string;
    display_message?: string;
    status: "queued" | "processing" | "completed" | "failed";
    created_at: number;
    reason?: { code?: string } | null;
    native_session_generation: number;
    native_session_ref: string | null;
  };

  let seq = 10;
  const sessions: MockSession[] = [
    {
      session_ref: "companion_session_a1",
      scope_ref: scopeRef,
      session_kind: "assistant",
      title: "主研究助手",
      status: "open",
      is_primary: true,
      parent_session_ref: null,
      forked_from_session_ref: null,
      native_session_generation: 1,
      native_session_ref: "native-a1",
      is_busy: true, // Actively running in background!
      active_turn_count: 1,
      turn_count: 1,
      message_count: 2,
      can_start_new_session: false,
      switch_block_reason: "companion_session_busy",
      writing_config: null,
      has_auth_error: false,
      last_error_code: null,
      active_side_session: null,
      created_at: nowSec - 120,
      updated_at: nowSec - 5,
    },
    {
      session_ref: "companion_session_w1",
      scope_ref: scopeRef,
      session_kind: "writing",
      title: "主论文初稿",
      status: "open",
      is_primary: false,
      parent_session_ref: null,
      forked_from_session_ref: null,
      native_session_generation: 1,
      native_session_ref: "native-w1",
      is_busy: true, // Actively writing in parallel!
      active_turn_count: 1,
      turn_count: 1,
      message_count: 2,
      can_start_new_session: false,
      switch_block_reason: "companion_session_busy",
      writing_config: {
        document_type: "paper",
        include_presentation: false,
        task_scope: "full_document",
        output_directory: "deliverables/paper-w1",
        model: {
          kind: "task_api",
          endpoint: "https://writer-a.example/v1/responses",
          model: "writer-a-pro",
          protocol: "openai_responses",
          api_key_ref: "writing-" + "a".repeat(32),
        },
        materials: [],
        basis_observed_at: nowSec - 100,
      },
      has_auth_error: true,
      last_error_code: "authentication_failed",
      active_side_session: null,
      created_at: nowSec - 100,
      updated_at: nowSec - 2,
    },
  ];

  const messagesBySession: Record<string, MockMessage[]> = {
    companion_session_a1: [
      {
        message_ref: "turn_a1_1:user",
        scope_ref: scopeRef,
        session_ref: "companion_session_a1",
        session_kind: "assistant",
        ordinal: 1,
        role: "user",
        content: "请帮我核对消融实验 A 的收敛曲线。",
        status: "completed",
        created_at: nowSec - 40,
        native_session_generation: 1,
        native_session_ref: "native-a1",
      },
      {
        message_ref: "turn_a1_1:assistant",
        scope_ref: scopeRef,
        session_ref: "companion_session_a1",
        session_kind: "assistant",
        ordinal: 1,
        role: "assistant",
        content: "正在后台检索消融曲线日志…",
        status: "processing",
        created_at: nowSec - 35,
        native_session_generation: 1,
        native_session_ref: "native-a1",
      },
    ],
    companion_session_w1: [
      {
        message_ref: "turn_w1_1:user",
        scope_ref: scopeRef,
        session_ref: "companion_session_w1",
        session_kind: "writing",
        ordinal: 1,
        role: "user",
        display_message: "请起草主论文引言与实验章节。",
        content: "请起草主论文引言与实验章节。",
        status: "completed",
        created_at: nowSec - 80,
        native_session_generation: 1,
        native_session_ref: "native-w1",
      },
      {
        message_ref: "turn_w1_1:assistant",
        scope_ref: scopeRef,
        session_ref: "companion_session_w1",
        session_kind: "writing",
        ordinal: 1,
        role: "assistant",
        content: "外部写作模型返回 401 authentication_failed，请原地更新密钥后继续。",
        status: "failed",
        reason: { code: "authentication_failed" },
        created_at: nowSec - 70,
        native_session_generation: 1,
        native_session_ref: "native-w1",
      },
    ],
  };

  const sideSessionByParent: Record<string, MockSession | null> = {};
  const sideMessagesByParent: Record<string, MockMessage[]> = {};
  let mainMessagePostCount = 0;
  let sideMessagePostCount = 0;
  let sideClearDeleteCount = 0;
  let sideForkPostCount = 0;
  let snapshotRevision = 10;

  const buildSnapshot = () => {
    const snap = structuredClone(baseSnapshot);
    snap.revision = ++snapshotRevision;
    snap.authoritative_blocks = [];
    snap.human_collaboration.human_requests.items = [];
    snap.human_collaboration.companion = {
      ...snap.human_collaboration.companion,
      status: "ready",
      scope_ref: scopeRef,
      session_ref: "companion_session_a1",
      session_kind: "assistant",
      title: "主研究助手",
      native_session_generation: 1,
      native_session_ref: "native-a1",
      can_start_new_session: false,
      switch_block_reason: "companion_session_busy",
      workspace_ref: "init_ws_demo123456",
      workspace_path: "/tmp/mr-demo/init_ws_demo123456",
      native_sessions: [
        { generation: 1, native_session_ref: "native-a1", created_at: nowSec - 120 },
      ],
      sessions: sessions.filter(
        (s) => s.session_kind !== "side" && s.status === "open",
      ),
      messages: [
        ...messagesBySession.companion_session_a1,
        ...messagesBySession.companion_session_w1,
      ],
      soft_constraints: [],
      agent_proposals: [],
    };
    return snap;
  };

  await context.addCookies([
    {
      name: "meta_research_csrf",
      value: "test-csrf-token",
      domain: "r9-t12c1.test",
      path: "/",
    },
  ]);

  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://r9-t12c1.test") return route.abort();
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    if (url.pathname === "/api/v1/snapshot") return json(buildSnapshot());
    if (url.pathname === "/api/v1/events") {
      return route.fulfill({ contentType: "text/event-stream", body: ": ok\n\n" });
    }
    if (url.pathname === "/api/v1/status") {
      return json({
        schema_ref: "meta-research/runtime-status/v1",
        revision: snapshotRevision,
        revision_domain: "durable_feed",
        observed_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        state: "running",
        current_task: null,
        waiting_reason: null,
        pending_requests: 0,
        foreground: { quest_ref: questRef, question_ref: "question_q1", cycle_ref: "cycle_c1", stage: "reasoning" },
        health: { status: "ready", checks: [{ name: "database", status: "ready" }] },
      });
    }
    if (url.pathname === "/api/v1/preferences") {
      return json({ output_language: "zh", codex_fast_mode: false });
    }
    if (url.pathname === "/api/v1/companion/files") {
      return json({
        files: [
          {
            workspace_ref: "init_ws_demo123456",
            path: "deliverables/paper-w1/draft.md",
            bytes: 420,
            sha256: "b".repeat(64),
            readable: true,
            download_url: "/api/v1/companion/files/content?path=deliverables/paper-w1/draft.md",
          },
        ],
        offset: 0,
        next_offset: null,
      });
    }

    // List sessions
    if (url.pathname === "/api/v1/companion/sessions" && req.method() === "GET") {
      const kind = url.searchParams.get("kind") ?? "all";
      const filtered = sessions.filter(
        (s) =>
          s.status === "open" &&
          s.session_kind !== "side" &&
          (kind === "all" || s.session_kind === kind),
      );
      return json({ scope_ref: scopeRef, sessions: filtered });
    }

    // Create session (NEVER blocked by busy sibling!)
    if (url.pathname === "/api/v1/companion/sessions" && req.method() === "POST") {
      const body = req.postDataJSON() as { session_kind?: "assistant" | "writing"; title?: string };
      const kind = body.session_kind ?? "assistant";
      seq += 1;
      const ref = `companion_session_${kind}_${seq}`;
      const created: MockSession = {
        session_ref: ref,
        scope_ref: scopeRef,
        session_kind: kind,
        title: body.title ?? (kind === "writing" ? `新写作会话 ${seq}` : `研究助手 ${seq}`),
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
        has_auth_error: false,
        last_error_code: null,
        active_side_session: null,
        created_at: nowSec + seq,
        updated_at: nowSec + seq,
      };
      sessions.unshift(created);
      messagesBySession[ref] = [];
      return json(created, 201);
    }

    // Rename / Archive session
    const patchMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)$/);
    if (patchMatch && req.method() === "PATCH") {
      const targetRef = decodeURIComponent(patchMatch[1]);
      const body = req.postDataJSON() as { title?: string; status?: "open" | "closed" };
      const target = sessions.find((s) => s.session_ref === targetRef);
      if (!target) return json({ detail: { code: "companion_session_not_found" } }, 404);
      if (body.title !== undefined) target.title = body.title;
      if (body.status !== undefined) target.status = body.status;
      target.updated_at = nowSec + ++seq;
      return json(target);
    }

    // Fetch per-session messages
    const msgListMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/messages$/);
    if (msgListMatch && req.method() === "GET") {
      const targetRef = decodeURIComponent(msgListMatch[1]);
      const target = sessions.find((s) => s.session_ref === targetRef);
      if (!target) return json({ detail: { code: "companion_session_not_found" } }, 404);
      return json({
        session: target,
        turns: [],
        messages: messagesBySession[targetRef] ?? [],
        has_more: false,
        next_before_ordinal: null,
      });
    }

    // Send main companion/writing message
    if (url.pathname === "/api/v1/companion/messages" && req.method() === "POST") {
      mainMessagePostCount += 1;
      const body = req.postDataJSON() as { session_ref?: string; message: string };
      const targetRef = body.session_ref ?? "companion_session_a1";
      const target = sessions.find((s) => s.session_ref === targetRef);
      const interactionRef = `interaction_${++seq}`;
      const list = (messagesBySession[targetRef] ??= []);
      const ordinal = Math.floor(list.length / 2) + 1;
      list.push(
        {
          message_ref: `${interactionRef}:user`,
          scope_ref: scopeRef,
          session_ref: targetRef,
          session_kind: target?.session_kind ?? "assistant",
          ordinal,
          role: "user",
          content: body.message,
          status: "completed",
          created_at: nowSec + seq,
          native_session_generation: 1,
          native_session_ref: `native-${targetRef}`,
        },
        {
          message_ref: `${interactionRef}:assistant`,
          scope_ref: scopeRef,
          session_ref: targetRef,
          session_kind: target?.session_kind ?? "assistant",
          ordinal,
          role: "assistant",
          content: `已在会话 ${targetRef} 完成回复：${body.message}`,
          status: "completed",
          created_at: nowSec + seq + 1,
          native_session_generation: 1,
          native_session_ref: `native-${targetRef}`,
        },
      );
      if (target) {
        target.turn_count = ordinal;
        target.message_count = list.length;
      }
      return json(
        {
          interaction_ref: interactionRef,
          session_ref: targetRef,
          native_session_generation: 1,
          assistant_status: "completed",
        },
        202,
      );
    }

    // SSE stream for individual turn
    const streamMatch = url.pathname.match(/^\/api\/v1\/companion\/messages\/([^/]+)\/stream$/);
    if (streamMatch) {
      const turnRef = decodeURIComponent(streamMatch[1]);
      return route.fulfill({
        contentType: "text/event-stream",
        body: `data: ${JSON.stringify({ turn_ref: turnRef, status: "processing", text: "正在流式处理…" })}\n\n`,
      });
    }

    // /side GET
    const sideMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/side$/);
    if (sideMatch && req.method() === "GET") {
      const parentRef = decodeURIComponent(sideMatch[1]);
      return json({
        parent_session_ref: parentRef,
        side_session: sideSessionByParent[parentRef] ?? null,
        turns: [],
        messages: sideMessagesByParent[parentRef] ?? [],
        has_more: false,
        next_before_ordinal: null,
      });
    }

    // /side DELETE (clear / burn)
    if (sideMatch && req.method() === "DELETE") {
      sideClearDeleteCount += 1;
      const parentRef = decodeURIComponent(sideMatch[1]);
      const prev = sideSessionByParent[parentRef] ?? null;
      sideSessionByParent[parentRef] = null;
      sideMessagesByParent[parentRef] = [];
      const parent = sessions.find((s) => s.session_ref === parentRef);
      if (parent) parent.active_side_session = null;
      return json({
        parent_session_ref: parentRef,
        cleared: Boolean(prev),
        cleared_session_ref: prev?.session_ref ?? null,
      });
    }

    // /side POST message
    const sideMsgMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/side\/messages$/);
    if (sideMsgMatch && req.method() === "POST") {
      sideMessagePostCount += 1;
      const parentRef = decodeURIComponent(sideMsgMatch[1]);
      const body = req.postDataJSON() as { message: string };
      let side = sideSessionByParent[parentRef];
      if (!side) {
        seq += 1;
        side = {
          session_ref: `companion_session_side_${seq}`,
          scope_ref: scopeRef,
          session_kind: "side",
          title: "旁支 /side",
          status: "open",
          is_primary: false,
          parent_session_ref: parentRef,
          forked_from_session_ref: null,
          native_session_generation: 1,
          native_session_ref: `native-side-${seq}`,
          is_busy: false,
          active_turn_count: 0,
          turn_count: 0,
          message_count: 0,
          can_start_new_session: true,
          switch_block_reason: null,
          writing_config: null,
          has_auth_error: false,
          last_error_code: null,
          active_side_session: null,
          created_at: nowSec + seq,
          updated_at: nowSec + seq,
        };
        sideSessionByParent[parentRef] = side;
        const parent = sessions.find((s) => s.session_ref === parentRef);
        if (parent) parent.active_side_session = side;
      }
      const list = (sideMessagesByParent[parentRef] ??= []);
      const interactionRef = `side_turn_${++seq}`;
      const ordinal = Math.floor(list.length / 2) + 1;
      list.push(
        {
          message_ref: `${interactionRef}:user`,
          scope_ref: scopeRef,
          session_ref: side.session_ref,
          session_kind: "side",
          ordinal,
          role: "user",
          content: body.message,
          status: "completed",
          created_at: nowSec + seq,
          native_session_generation: 1,
          native_session_ref: side.native_session_ref,
        },
        {
          message_ref: `${interactionRef}:assistant`,
          scope_ref: scopeRef,
          session_ref: side.session_ref,
          session_kind: "side",
          ordinal,
          role: "assistant",
          content: `只读核对结论：表 1 稳健归一化读数为 0.8500（响应：${body.message}）。`,
          status: "completed",
          created_at: nowSec + seq + 1,
          native_session_generation: 1,
          native_session_ref: side.native_session_ref,
        },
      );
      side.turn_count = ordinal;
      side.message_count = list.length;
      return json(
        {
          interaction_ref: interactionRef,
          session_ref: side.session_ref,
          native_session_generation: 1,
          assistant_status: "completed",
        },
        202,
      );
    }

    // /side POST fork -> promote to standalone formal writing session
    const sideForkMatch = url.pathname.match(/^\/api\/v1\/companion\/sessions\/([^/]+)\/side\/fork$/);
    if (sideForkMatch && req.method() === "POST") {
      sideForkPostCount += 1;
      const parentRef = decodeURIComponent(sideForkMatch[1]);
      const side = sideSessionByParent[parentRef];
      const parent = sessions.find((s) => s.session_ref === parentRef);
      if (!side || !parent) {
        return json({ detail: { code: "companion_side_not_found" } }, 409);
      }
      const promoted: MockSession = {
        ...side,
        session_kind: "writing",
        parent_session_ref: null,
        forked_from_session_ref: parentRef,
        title: `${parent.title ?? "写作"} · 独立分支`,
        native_session_generation: 2,
        native_session_ref: null,
        writing_config: parent.writing_config,
        updated_at: nowSec + ++seq,
      };
      sessions.unshift(promoted);
      messagesBySession[promoted.session_ref] = (sideMessagesByParent[parentRef] ?? []).map((m) => ({
        ...m,
        session_kind: "writing" as const,
      }));
      sideSessionByParent[parentRef] = null;
      sideMessagesByParent[parentRef] = [];
      parent.active_side_session = null;
      return json(promoted);
    }

    if (url.pathname.startsWith("/api/")) {
      return json({ status: "ready", items: [], sessions: [], cycles: [], nodes: [] });
    }
    const file = resolve(WEB_ROOT, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: contentTypeFor(file), body: await readFile(file) });
  });

  // ── Part 1: Companion Sidebar Multi-Session Parallel Switch & Rename (1440px) ──
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.goto("http://r9-t12c1.test/?view=questions&panel=question-tree");
  const companion = page.getByTestId("pane-companion");
  await expect(companion).toBeVisible();
  await expect(companion.getByTestId("companion-session-switcher")).toContainText("主研究助手");

  // Session A1 is actively processing, yet `+ 新建对话` MUST stay enabled and create parallel Session A2!
  const newCompanionBtn = companion.getByTestId("companion-new-session-btn");
  await expect(newCompanionBtn).toBeEnabled();
  await newCompanionBtn.click();
  await expect(companion.getByTestId("companion-session-switcher")).toContainText("研究助手");
  await expect(companion.getByTestId("companion-session-switcher")).toContainText("+1 并行");

  // Rename Session A2 inline
  await companion.getByTestId("companion-rename-btn").click();
  await companion.getByTestId("companion-rename-input").fill("平行查证线程");
  await companion.getByRole("button", { name: "保存" }).click();
  await expect(companion.getByTestId("companion-session-switcher")).toContainText("平行查证线程");

  // Send a message in Session A2 while Session A1 stays running in parallel!
  const companionInput = companion.locator("textarea").first();
  await companionInput.fill("检查基线数据集版本");
  await companionInput.press("Enter");
  await expect(companion).toContainText("检查基线数据集版本");
  await auditLayoutAndInputs(page, "Companion-MultiSession-1440");

  // ── Part 2: P4 Writing Studio Multi-Session Parallel & Per-Session Model/Rekey Isolation ──
  await page.getByRole("navigation", { name: "主导航" }).getByRole("button", { name: "写作" }).click();
  await expect(page.getByTestId("pane-companion")).toHaveCount(0);
  await expect(page.getByTestId("p4-writing-studio")).toBeVisible();
  await expect(page.getByTestId("p4-session-switcher")).toContainText("主论文初稿");
  // W1 has 401 auth error -> re-key button surfaces caution label
  await expect(page.getByTestId("p4-model-rekey-btn")).toContainText("密钥异常 · 原地更新");

  // Verify honest `writing-inputs/` boundary disclosure (no fake #12c-2 T0 refresh!)
  await page.getByTestId("p4-route-boundary-btn").click();
  const boundaryPanel = page.getByTestId("p4-route-boundary-panel");
  await expect(boundaryPanel).toBeVisible();
  await expect(boundaryPanel).toContainText("writing-inputs/");
  await expect(boundaryPanel).toContainText("#12c-2");
  await page.getByTestId("p4-route-boundary-btn").click();

  // While W1 is actively busy, type a W1 follow-up draft, switch to W2, verify draft isolation, and switch back!
  await page.getByTestId("p4-chat-input").fill("W1 专属改稿草稿（绝不能串到 W2）");

  // While W1 is actively busy, click `+ 新建会话` -> creates W2 with zero companion_session_busy & isolated model state!
  await expect(page.getByTestId("p4-new-session-btn")).toBeEnabled();
  await page.getByTestId("p4-new-session-btn").click();
  await expect(page.getByTestId("p4-launch-card")).toBeVisible();
  await expect(page.getByTestId("p4-model-rekey-btn")).toContainText("当前研究模型");
  await expect(page.getByTestId("p4-session-switcher")).toContainText("+1 并行");

  // Switch W2 into conversation view or open `/side` on W2 to verify W1's draft never leaks into W2
  await page.getByTestId("p4-side-toggle-btn").click();
  const w2SideInput = page.getByTestId("p4-side-thread-pane").first().getByTestId("p4-side-input");
  await expect(w2SideInput).toHaveValue("");
  await w2SideInput.fill("W2 专属旁支草稿");

  // Switch back to W1 -> W1 follow-up draft is restored verbatim, and W1 `/side` does NOT show W2's side draft!
  await page.getByTestId("p4-session-switcher").click();
  await page.getByTestId("p4-session-item-companion_session_w1").click();
  await expect(page.getByTestId("p4-session-switcher")).toContainText("主论文初稿");
  await expect(page.getByTestId("p4-model-rekey-btn")).toContainText("密钥异常 · 原地更新");
  await expect(page.getByTestId("p4-chat-input")).toHaveValue("W1 专属改稿草稿（绝不能串到 W2）");
  await expect(page.getByTestId("p4-side-thread-pane").first().getByTestId("p4-side-input")).toHaveValue("");
  await page.getByTestId("p4-side-toggle-btn").click();
  await page.getByTestId("p4-chat-input").fill("");

  await page.getByTestId("p4-rename-btn").click();
  await page.getByTestId("p4-rename-input").fill("ICML 主论文稿");
  await page.getByRole("button", { name: "保存" }).click();
  await expect(page.getByTestId("p4-session-switcher")).toContainText("ICML 主论文稿");

  // ── Part 3: `/side` Read-Only Closed Loop (Slash Trigger -> Backfill -> Clear/Burn -> /fork) ──
  const mainPostsBeforeSide = mainMessagePostCount;
  const mainInput = page.getByTestId("p4-chat-input");
  await mainInput.fill("/side 核对表 1 稳健归一化数值");
  await mainInput.press("Enter");

  // Side pane opens cleanly, sends to /side API, NEVER calls main /messages!
  const sidePane = page.getByTestId("p4-side-thread-pane").first();
  await expect(sidePane).toBeVisible();
  expect(sideMessagePostCount).toBe(1);
  expect(mainMessagePostCount).toBe(mainPostsBeforeSide);
  await expect(sidePane).toContainText("只读核对结论：表 1 稳健归一化读数为 0.8500");
  await auditLayoutAndInputs(page, "P4-Writing-With-Side-1440");

  // 3a) Backfill to main input box WITHOUT auto-sending!
  await sidePane.getByTestId("p4-side-backfill-btn").first().click();
  await expect(mainInput).toHaveValue(/只读核对结论：表 1 稳健归一化读数为 0\.8500/);
  await expect(mainInput).toBeFocused();
  expect(mainMessagePostCount).toBe(mainPostsBeforeSide);

  // 3b) Clear / burn `/side`
  await sidePane.getByTestId("p4-side-clear-btn").click();
  expect(sideClearDeleteCount).toBe(1);
  await expect(sidePane).toContainText("临时只读旁支 · 与主写作真正并行");

  // 3c) Ask again in `/side` and `/fork` into standalone formal writing session!
  const sideInput = sidePane.getByTestId("p4-side-input");
  await sideInput.fill("试写一段新摘要备选方案");
  await sideInput.press("Enter");
  expect(sideMessagePostCount).toBe(2);
  await expect(sidePane).toContainText("试写一段新摘要备选方案");

  await sidePane.getByTestId("p4-side-fork-btn").click();
  expect(sideForkPostCount).toBe(1);
  await expect(page.getByTestId("p4-session-switcher")).toContainText("ICML 主论文稿 · 独立分支");
  await expect(page.getByTestId("p4-main-canvas")).toContainText("试写一段新摘要备选方案");
  // Side pane closes automatically after fork; reopening shows a clean empty slot on the promoted session
  await expect(page.getByTestId("p4-side-thread-pane")).toHaveCount(0);

  // ── Part 4: Narrow viewport (800px) zero overflow & Sheet `/side` fallback ──
  await page.setViewportSize({ width: 800, height: 900 });
  await page.getByTestId("p4-side-toggle-btn").click();
  await expect(page.getByTestId("p4-side-thread-pane").last()).toBeVisible();
  await auditLayoutAndInputs(page, "P4-Writing-With-Side-800");
  await page.keyboard.press("Escape");

  expect(consoleErrors, "Zero console.error expected").toEqual([]);
  expect(pageErrors, "Zero uncaught pageerror expected").toEqual([]);
});
