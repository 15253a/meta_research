import { expect, test, type Page, type Locator } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { extname, resolve } from "node:path";
import type { PublicSnapshot } from "../src/api.js";
import type { RootOperation, RootSession, RootSessions } from "../src/rootSessionsApi.js";
import type { RuntimeStatus } from "../src/runtimeStatusApi.js";

test.setTimeout(120_000);
const sourceTime = Date.parse("2026-09-09T18:47:15+08:00") / 1_000;
const message = (text: string, thread = "native-root") => JSON.stringify({ type: "item.completed", thread_id: thread, item: { type: "agent_message", text } }) + "\n";

// All requests are intercepted: the built UI starts no research service.
async function openWorkspace(page: Page) {
  await page.goto("http://research-trace.test/?workspace=1");
  await page.locator(".research-existing-details > summary").click();
  for (const summary of await page.locator(".stage-root-sessions > summary").all()) await summary.click();
}

async function pauseAt(log: Locator, offset: number) {
  await log.focus();
  await log.press("Home");
  await expect(log.locator("..").getByRole("button", { name: "回到最新输出 ↓", exact: true })).toBeVisible();
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(0);
  await log.evaluate((node, top) => { node.scrollTop = top; }, offset);
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(offset);
}

async function fixture(page: Page) {
  const snapshot: PublicSnapshot = JSON.parse(await readFile(new URL("./snapshot-before.json", import.meta.url), "utf8"));
  const foreground = snapshot.research_control.foreground!;
  const operation = (ref: string, label: string, offset: number, status: RootOperation["status"] = "completed"): RootOperation => ({ operation_ref: ref, label, phase: ref, status, created_at: sourceTime + offset, updated_at: sourceTime + offset });
  const session = (ref: string, kind: RootSession["kind"], title: string, status: RootSession["status"], operations: RootOperation[], current = true): RootSession => ({
    session_ref: ref, root_session_ref: ref, kind, title, status, is_executing: status === "executing", is_current: current,
    stage: kind === "stage" || kind === "target" ? "bundle" : null, related_stages: kind === "acquisition" ? [] : ["bundle"], scope_label: kind === "acquisition" ? "Quest 共享" : "当前轮",
    owner_session_ref: kind === "target" ? "session-bundle" : null, run_ref: `run-${ref}`, target_ref: kind === "target" ? `target-${ref}` : null,
    cycle_ref: kind === "acquisition" ? null : foreground.cycle_ref, question_ref: kind === "acquisition" ? null : foreground.question_ref,
    created_at: sourceTime, updated_at: sourceTime, operations,
  });
  const bundle = session("session-bundle", "stage", "Bundle", "waiting", [operation("primary", "初始方案", 0), operation("review", "复核方案", 10), operation("dispatch-1", "安排实验", 20)]);
  const target1 = session("session-t1", "target", "Target T1 · 验证基线", "executing", [operation("target-turn-1", "实验执行", 30, "executing")]);
  const target2 = session("session-t2", "target", "Target T2 · 对照实验", "executing", [operation("target-turn-2", "实验执行", 40, "executing")]);
  target1.short_title = "Target T1"; target2.short_title = "Target T2";
  const acquisition = session("session-acquisition", "acquisition", "Acquisition · 获取资料", "executing", []);
  const history = session("session-history", "stage", "Idea · 上一轮", "completed", [operation("idea-primary", "形成候选", -100)], false);
  history.cycle_ref = "previous-cycle"; history.stage = "idea";
  const catalog: RootSessions = { schema_ref: "meta-research/root-sessions/v1", quest_ref: foreground.quest_ref, observed_at: sourceTime + 1_547,
    sessions: [bundle, target1, target2, acquisition, history], active_session_refs: [target1.session_ref, target2.session_ref, acquisition.session_ref], limited: false, reasons: [] };
  for (const stage of ["idea", "plan", "reasoning"]) {
    const own = session(`session-${stage}`, "stage", stage[0].toUpperCase() + stage.slice(1), "completed", [operation(`${stage}-current`, "研究", 0)]);
    own.stage = stage; own.related_stages = [stage]; catalog.sessions.push(own);
  }
  const initialization = session("session-deepfetch-init", "deepfetch", "DeepFetch", "completed", []);
  initialization.cycle_ref = null; initialization.stage = null; initialization.related_stages = [];
  initialization.creation_context_kind = "quest_initialization";
  initialization.scope_label = "Quest 初始化"; catalog.sessions.push(initialization);
  snapshot.human_collaboration!.human_requests.items = [];
  const initialTargetWorker = snapshot.readiness.checks.find(check => check.name === "target_run_worker")!;
  initialTargetWorker.status = "ready"; delete initialTargetWorker.reason;
  snapshot.bundle_stage!.run = null; snapshot.bundle_stage!.target_graph.targets = []; snapshot.bundle_stage!.target_graph.frontier = [];
  const output = new Map<string, string>([
    ["primary", message("Bundle 已形成初始研究方案。") + message("CHILD_PRIVATE_CONVERSATION", "child-thread") + JSON.stringify({ type: "item.completed", item: { type: "reasoning", text: "HIDDEN_REASONING" } }) + "\n"],
    ["review", message("同一 Bundle 会话已完成复核。")], ["dispatch-1", message("现在等待两个 Target 的证据。")],
    ["target-turn-1", message("T1 正在执行基线实验。")], ["target-turn-2", message("T2 正在执行对照实验。")], ["idea-primary", message("上一轮 Idea 已完成。")],
  ]);
  const sourceIdentities = new Map<string, { transport_invocation_hash: string; phase: string }>();
  const state = { runtimeStatus: null as RuntimeStatus | null, statusFailed: false, listFailed: false, outputFailed: false, staleOnce: false, listReads: 0, outputReads: 0, outputSessionRefs: [] as string[], offsets: [] as { ref: string; after: number }[] };
  const errors: string[] = [], writes: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const webRoot = process.env.META_RESEARCH_WEB_DIST ?? resolve(import.meta.dirname, "../../src/meta_research/web_dist");
  await page.route("**/*", async route => {
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== "http://research-trace.test") return route.abort();
    if (request.method() !== "GET") { writes.push(request.method() + " " + url.pathname); return route.abort(); }
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (url.pathname === "/api/v1/status" && state.runtimeStatus) return json(state.runtimeStatus, state.statusFailed ? 503 : 200);
    if (url.pathname === "/api/v1/snapshot") return json(snapshot);
    if (url.pathname === "/api/v1/events") return route.fulfill({ contentType: "text/event-stream", body: "event: snapshot.required\ndata: {}\n\n" });
    if (url.pathname === "/api/v1/research-overview") return json({ schema_ref: "meta-research/research-overview/v1", ...foreground, status: "ready", cycle_ordinal: 1, foreground, findings: { quest: [], question: [], cycle: [] }, cycles: [], reason: null });
    if (url.pathname.endsWith("/root-sessions")) { state.listReads += 1; return json(catalog, state.listFailed ? 503 : 200); }
    const raw = url.pathname.match(/\/root-sessions\/([^/]+)\/output$/);
    if (raw) {
      state.outputReads += 1; state.outputSessionRefs.push(raw[1]);
      if (state.outputFailed) return json({}, 503);
      if (state.staleOnce) { state.staleOnce = false; return json({ detail: { code: "root_session_output_cursor_stale" } }, 409); }
      const item = catalog.sessions.find(item => item.session_ref === raw[1]), ref = url.searchParams.get("operation_ref")!;
      if (!item) return json({ detail: { code: "root_session_not_found" } }, 404);
      const op = item.operations.find(op => op.operation_ref === ref)!, bytes = Buffer.from(output.get(ref) ?? "");
      const start = Number(url.searchParams.get("after") ?? 0);
      state.offsets.push({ ref, after: start });
      let end = Math.min(bytes.length, start + 65536);
      while (end < bytes.length && (bytes[end] & 0xc0) === 0x80) end -= 1;
      return json({ schema_ref: "meta-research/root-session-output/v1", quest_ref: catalog.quest_ref, session_ref: item.session_ref, operation_ref: ref,
        ...sourceIdentities.get(ref),
        stream_ref: `root-output:${item.session_ref}:${ref}`, status: ["completed", "failed"].includes(op.status) ? "terminal" : op.status === "executing" ? "live" : "waiting",
        native_session_ref: "native-root", text: bytes.subarray(start, end).toString(), offset: start, next_offset: end, source_bytes: bytes.length,
        has_more: end < bytes.length, source_caught_up: end >= bytes.length, source_updated_at: sourceTime, observed_at: sourceTime + 1_547 });
    }
    if (url.pathname.startsWith("/api/")) return route.abort();
    if (url.pathname !== "/" && !/^\/assets\/[\w.-]+$/.test(url.pathname)) return route.abort();
    const file = resolve(webRoot, url.pathname === "/" ? "index.html" : `.${url.pathname}`);
    return route.fulfill({ contentType: extname(file) === ".js" ? "application/javascript" : extname(file) === ".css" ? "text/css" : "text/html", body: await readFile(file) });
  });
  return { snapshot, catalog, bundle, target1, target2, acquisition, history, output, sourceIdentities, state, errors, writes, operation };
}

for (const identity of ["same", "different-hash", "different-phase", "missing"] as const) {
  test(`recovery records distinguish ${identity} signed invocation identities`, async ({ page }, testInfo) => {
    const f = await fixture(page);
    f.bundle.operations = [f.operation("original-unit", "接续调用", 10), f.operation("replayed-unit", "接续调用", 20)];
    const original = { transport_invocation_hash: "a".repeat(64), phase: "target-batch-1" };
    f.sourceIdentities.set("original-unit", original);
    if (identity !== "missing") f.sourceIdentities.set("replayed-unit", identity === "same" ? original
      : identity === "different-phase" ? { ...original, phase: "target-batch-2" }
      : { ...original, transport_invocation_hash: "b".repeat(64) });
    for (const ref of ["original-unit", "replayed-unit"]) f.output.set(ref, message("准备结果仍是技术阻塞，不能启动训练。"));
    await openWorkspace(page);
    const trace = page.locator("#research-activity");
    await trace.getByLabel("选择查看的会话").selectOption(f.bundle.session_ref);
    const originalOutput = trace.locator('[data-operation-ref="original-unit"]');
    const replayedOutput = trace.locator('[data-operation-ref="replayed-unit"]');
    await expect(originalOutput).toContainText("准备结果仍是技术阻塞");
    await expect(replayedOutput).toContainText("准备结果仍是技术阻塞");
    const label = "恢复时读回的原调用记录";
    await expect(originalOutput.getByText(label, { exact: true })).toHaveCount(0);
    if (identity === "same") {
      await expect(replayedOutput.getByText(label, { exact: true })).toBeVisible();
      await expect(replayedOutput).toContainText("这是已有调用的记录，并非新发起的调用。");
      await replayedOutput.screenshot({ path: testInfo.outputPath("original-call-record-label.png") });
    } else {
      await expect(replayedOutput.getByText(label, { exact: true })).toHaveCount(0);
    }
    await trace.getByText("执行详情与历史分页", { exact: true }).click();
    await expect(trace.locator(".root-operation-details")).toHaveCount(2);
    await expect(trace.getByRole("navigation", { name: /执行 [12] 历史分页/ })).toHaveCount(2);
    expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
  });
}

test("waiting output shows a stable last record and resumes its elapsed clock only when executing", async ({ page }) => {
  const f = await fixture(page);
  f.target1.is_executing = false;
  f.target1.status = "waiting";
  f.target1.operations[0].status = "waiting";
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await trace.getByLabel("选择查看的会话").selectOption(f.target1.session_ref);
  const clock = trace.locator(".research-execution-clock");
  await expect(clock).toContainText("等待继续");
  await expect(clock).toContainText("最后记录于");
  await expect(clock).not.toContainText("距上次执行记录");
  f.target1.is_executing = true;
  f.target1.status = "executing";
  f.target1.operations[0].status = "executing";
  await expect(clock).toContainText("执行中");
  await expect(clock).toContainText("距上次执行记录");
  const seconds = Number(await clock.locator("b").innerText());
  await expect.poll(async () => Number(await clock.locator("b").innerText())).toBeGreaterThan(seconds);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("incomplete older history does not erase a verified executing Target", async ({ page }) => {
  const f = await fixture(page);
  f.catalog.limited = true;
  f.catalog.reasons = [{ code: "deepfetch_root_operation_unavailable" }, { code: "root_session_operations_limited" }];
  f.target1.limited = true;
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace.locator(".root-session-heading")).toContainText("正在执行");
  await expect(trace.locator(".root-session-heading")).not.toContainText("状态待确认");
  await expect(trace.locator(".research-execution-clock")).toContainText("执行中");
  await expect(trace).toContainText("部分会话记录未完整载入");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("a live output tail keeps readable records and clears its writing notice automatically", async ({ page }, testInfo) => {
  const f = await fixture(page);
  f.target1.output_pending = true;
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  const writing = trace.getByText("当前输出仍在写入，已有记录可继续阅读；新内容会自动更新。", { exact: true });
  await expect(writing).toBeVisible();
  await expect(trace).toContainText("T1 正在执行基线实验。");
  await expect(trace).not.toContainText("部分会话记录未完整载入");
  await expect(trace.getByRole("button", { name: "重新读取", exact: true })).toHaveCount(0);
  await trace.screenshot({ path: testInfo.outputPath("live-tail-writing.png") });
  f.target1.output_pending = false;
  f.output.set("target-turn-1", f.output.get("target-turn-1")! + message("同一输出流已自然补齐。"));
  await expect(writing).toHaveCount(0);
  await expect(trace).toContainText("同一输出流已自然补齐。");
  await expect(trace).toContainText("T1 正在执行基线实验。");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("a pending live tail preserves independent read errors and retry controls", async ({ page }) => {
  const f = await fixture(page);
  f.target1.output_pending = true;
  f.target1.limited = true;
  f.catalog.limited = true;
  f.catalog.reasons = [{ code: "root_session_operations_limited" }];
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(trace).toContainText("当前输出仍在写入");
  await expect(trace).toContainText("部分会话记录未完整载入");
  const reads = f.state.listReads;
  await trace.getByRole("button", { name: "重新读取", exact: true }).click();
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads);
  f.state.listFailed = true;
  await expect(trace).toContainText("会话暂时无法更新，保留已读取记录。");
  await expect(trace).not.toContainText("当前输出仍在写入");
  await expect(trace).toContainText("T1 正在执行基线实验。");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("current output follows an executing Target instead of its waiting stage and supports parallel roots", async ({ page }) => {
  const f = await fixture(page);
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  await expect(trace).not.toContainText("现在等待两个 Target 的证据。");
  const targetRings = trace.locator(".root-parallel-targets .root-running-spinner");
  const selectedRing = trace.locator(".root-session-select .root-running-spinner");
  await expect(targetRings).toHaveCount(2);
  await expect(selectedRing).toHaveCSS("animation-play-state", "running");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(selectedRing).toHaveCSS("animation-name", "none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await trace.locator('button[data-session-ref="session-t2"]').click();
  await expect(trace).toContainText("T2 正在执行对照实验。");
  await trace.getByRole("button", { name: "返回当前执行", exact: true }).click();
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  f.target1.is_executing = false; f.target1.status = "completed";
  f.catalog.active_session_refs = [f.target2.session_ref, f.acquisition.session_ref];
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target2.session_ref);
  await expect(targetRings).toHaveCount(1);
  await expect(trace.locator('button[data-session-ref="session-t2"] .root-running-spinner')).toBeVisible();
  f.target2.is_executing = false; f.target2.status = "completed";
  f.acquisition.is_executing = false; f.acquisition.status = "waiting";
  f.catalog.active_session_refs = [];
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.bundle.session_ref);
  await expect(trace.locator(".root-session-heading")).toContainText("等待继续");
  await expect(trace.locator('.root-session-heading [data-executing="true"]')).toHaveCount(0);
  await expect(targetRings).toHaveCount(0);
  await expect(selectedRing).toHaveCount(0);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("real executing roots remain current when foreground advances ahead or has no active Cycle", async ({ page }) => {
  const f = await fixture(page);
  const nextForeground = { ...f.snapshot.research_control.foreground!, stage: "Plan", cycle_ref: "new-planning-cycle" };
  f.snapshot.research_control.foreground = nextForeground;
  f.target2.is_executing = false; f.target2.status = "completed";
  f.acquisition.is_executing = false; f.acquisition.status = "waiting";
  f.catalog.active_session_refs = [f.target1.session_ref];
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(page.getByTestId("current-cycle-overview")).toHaveAttribute("data-cycle-ref", nextForeground.cycle_ref);
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  await expect(trace.locator(".root-session-heading")).toContainText("历史轮次");
  f.snapshot.research_control.foreground = null; f.snapshot.revision += 1;
  await expect(page.getByTestId("current-cycle-overview")).toHaveCount(0);
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("delegated children stay under their exact independent Target root as lifecycle updates preserve history reading", async ({ page }, testInfo) => {
  const f = await fixture(page);
  const child = (ref: string, parent: string, status: string) => ({
    session_ref: ref, native_session_ref: `native-${ref}`, parent_native_session_ref: `native-${parent}`,
    parent_session_ref: parent, operation_ref: "target-turn-1", provider: "codex", status,
    updated_at: sourceTime + 40, label: "子智能体",
  });
  const first = child("child-running", f.target1.session_ref, "starting");
  const failed = child("child-failed", f.target1.session_ref, "failed");
  Object.assign(f.target1, { children: [first, failed, child("foreign-child", f.target2.session_ref, "running")] });
  Object.assign(f.target2, { children: [child("child-cancelled", f.target2.session_ref, "cancelled"), child("child-unknown", f.target2.session_ref, "unknown")] });
  const oldTarget: RootSession = { ...f.target1, session_ref: "historical-target", root_session_ref: "historical-target", cycle_ref: "previous-cycle", is_current: false,
    status: "completed", is_executing: false, operations: [f.operation("historical-target-output", "历史实验", -100)] };
  const historical = child("historical-child", oldTarget.session_ref, "running");
  Object.assign(oldTarget, { children: [historical] });
  f.catalog.sessions.push(oldTarget);
  f.output.set("historical-target-output", Array.from({ length: 90 }, (_, index) => message(`历史公开记录 ${index}：保留此次实验的观察与说明。`)).join(""));
  await openWorkspace(page);
  const bundle = page.locator('.spectrum-stage[data-stage="bundle"]'), trace = page.locator("#research-activity");
  await expect(bundle.locator(".stage-root-count")).toHaveText("4 个根 session");
  await bundle.locator(`button[data-session-ref="${f.target1.session_ref}"]`).click();
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  const rows = trace.getByRole("region", { name: "委派子智能体" });
  await expect(rows.locator("[data-child-session-ref]")).toHaveCount(2);
  await expect(rows.locator('[data-child-session-ref="child-running"]')).toContainText("正在启动");
  await expect(rows.locator('[data-child-session-ref="child-failed"]')).toContainText("已失败");
  await expect(rows).not.toContainText("foreign-child");
  first.status = "running";
  await expect(rows.locator('[data-child-session-ref="child-running"]')).toContainText("正在运行");
  first.status = "completed";
  await expect(rows.locator('[data-child-session-ref="child-running"]')).toContainText("已完成");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  await expect(trace).not.toContainText("CHILD_PRIVATE_CONVERSATION");
  await bundle.locator(`button[data-session-ref="${f.target2.session_ref}"]`).click();
  await expect(rows.locator("[data-child-session-ref]")).toHaveCount(2);
  await expect(rows).toContainText("已取消"); await expect(rows).toContainText("未知 · 待核实");
  await expect(rows.locator('[data-child-session-ref="child-running"]')).toHaveCount(0);
  await bundle.locator(".stage-root-history > summary").click();
  await bundle.locator('button[data-session-ref="historical-target"]').click();
  await expect(trace).toContainText("历史公开记录 89");
  const scroll = trace.locator(".root-session-scroll");
  await pauseAt(scroll, 150);
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  const position = await scroll.evaluate(node => node.scrollTop);
  expect(position).toBeGreaterThan(0);
  historical.status = "failed";
  await expect(rows.locator('[data-child-session-ref="historical-child"]')).toContainText("已失败");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", oldTarget.session_ref);
  expect(await scroll.evaluate(node => node.scrollTop)).toBe(position);
  await expect(trace).toContainText("历史公开记录 89");
  await bundle.locator(`button[data-session-ref="${f.target1.session_ref}"]`).click();
  await expect(rows.locator('[data-child-session-ref="child-running"]')).toContainText("已完成");
  await trace.locator(".root-session-heading").scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("delegated-children-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: testInfo.outputPath("delegated-children-mobile.png"), fullPage: true });
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("long research sessions stay bounded and live polls request only newly appended bytes", async ({ page }) => {
  const f = await fixture(page);
  f.bundle.operations = Array.from({ length: 1000 }, (_, index) => f.operation(`history-${index}`, `探索 ${index}`, index));
  for (const operation of f.bundle.operations) f.output.set(operation.operation_ref, message(operation.label));
  await openWorkspace(page);
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-bundle"]').click();
  const timeline = page.locator(".root-session-conversation");
  await expect(timeline.locator(".root-operation")).toHaveCount(4);
  await expect(timeline).toContainText("探索 999");
  const beforeReads = f.state.outputReads;
  await timeline.getByRole("button", { name: /读取更早工作/ }).click();
  await expect(timeline).toContainText("探索 995");
  await expect(timeline).not.toContainText("探索 999");
  await expect(timeline.locator(".root-operation")).toHaveCount(4);
  await expect.poll(() => f.state.outputReads).toBeGreaterThan(beforeReads);
  await timeline.getByRole("button", { name: "回到最新输出 ↓" }).click();
  await expect(timeline).toContainText("探索 999");
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t1"]').click();
  await expect(timeline).toContainText("T1 正在执行基线实验。");
  const originalBytes = Buffer.byteLength(f.output.get("target-turn-1")!);
  await expect.poll(() => f.state.offsets.filter(item => item.ref === "target-turn-1").length).toBeGreaterThan(1);
  {
    const offsets = f.state.offsets.filter(item => item.ref === "target-turn-1");
    expect(offsets[0].after).toBe(0);
    expect(offsets.at(-1)!.after).toBe(originalBytes);
  }
  f.output.set("target-turn-1", f.output.get("target-turn-1") + message("新尝试仍然不确定，保留当前范围继续调查。"));
  await expect(timeline).toContainText("新尝试仍然不确定，保留当前范围继续调查。");
  await expect(timeline).toContainText("T1 正在执行基线实验。");
  expect(f.errors).toEqual([]);
  expect(f.writes).toEqual([]);
});

test("accepted execution with pending evaluation exposes seven separate research facts", async ({ page }, testInfo) => {
  const f = await fixture(page);
  const target = { target_ref: "target-run-only", target_key: "局部调查", target_run_ref: "target-work-1", spec_hash: "s".repeat(64), dependency_refs: [], status: "committed", blocker: null };
  f.snapshot.bundle_stage!.target_graph.targets = [target];
  f.snapshot.bundle_stage!.target_graph.status = "accepted";
  const accepted = { status: "realized", commit_ref: "commit-run-only", target_ref: target.target_ref, target_run_ref: target.target_run_ref!,
    evaluation_attempt_ref: "", target_spec_hash: target.spec_hash, closure_hash: "c".repeat(64), result_disposition: "uncertain",
    closure: { root_measurement: { evaluation_status: "pending", formal_entities: [{ variant_run_ref: "actual-run-1", evaluation_attempt_ref: null }], result_asset: { version_ref: "observations-v1" } } } };
  f.snapshot.bundle_stage!.target_commits = [accepted];
  await openWorkspace(page);
  const card = page.getByRole("region", { name: "当前研究工作状态" });
  await expect(card).toBeVisible();
  await card.getByText("查看输入、产物与交接", { exact: true }).click();
  await expect(card).toContainText("执行已记录 · 评价待办");
  await expect(card).toContainText("研究记录已接纳 · 结果不确定");
  await expect(card.locator(".target-research-facts dt")).toHaveText(["输入", "实际执行", "产物", "评价", "接纳", "交接", "求助"]);
  await expect(card).not.toContainText("技术执行受阻");
  await expect(card.locator("pre")).toHaveCount(0);
  await card.getByText("查看精确输入、产物与交接来源", { exact: true }).click();
  await expect(card.locator("pre")).toContainText("actual-run-1");
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("target-facts-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("target-facts-mobile.png"), fullPage: true });
  expect(f.errors).toEqual([]);
  expect(f.writes).toEqual([]);
});

test("accepted work without an overall classification shows its evaluation and exact metric sources", async ({ page }, testInfo) => {
  const f = await fixture(page);
  const target = { target_ref: "target-unclassified", target_key: "保留实际测量", target_run_ref: "target-work-unclassified", spec_hash: "u".repeat(64), dependency_refs: [], status: "committed", blocker: null };
  f.snapshot.bundle_stage!.target_graph.targets = [target];
  f.snapshot.bundle_stage!.target_graph.status = "accepted";
  f.snapshot.bundle_stage!.target_commits = [{
    status: "realized", commit_ref: "commit-unclassified", target_ref: target.target_ref,
    target_run_ref: target.target_run_ref, evaluation_attempt_ref: "evaluation-completed",
    target_spec_hash: target.spec_hash, closure_hash: "d".repeat(64),
    closure: { root_measurement: {
      execution_status: "executed", evaluation_status: "completed",
      metrics: { observed_loss: 0.25, validation_accuracy: null },
      formal_entities: [{ variant_run_ref: "actual-run-unclassified", evaluation_attempt_ref: "evaluation-completed", evaluation_status: "completed" }],
      result_asset: { asset_ref: "measured-result", version_ref: "measured-result:v2" },
    } },
  }];
  await openWorkspace(page);
  const card = page.getByRole("region", { name: "当前研究工作状态" });
  await expect(card.locator("header > p")).toHaveText("研究记录已接纳");
  await card.getByText("查看输入、产物与交接", { exact: true }).click();
  await expect(card.locator(".target-research-facts > div").filter({ has: page.getByText("接纳", { exact: true }) }).locator("dd")).toHaveText("研究记录已接纳");
  await expect(card).toContainText("已形成评价记录");
  await expect(card).not.toContainText("结果不确定");
  await expect(card).not.toContainText("技术执行受阻");
  await card.getByText("查看精确输入、产物与交接来源", { exact: true }).click();
  await expect(card.locator("pre")).toContainText('"observed_loss": 0.25');
  await expect(card.locator("pre")).toContainText('"validation_accuracy": null');
  await expect(card.locator("pre")).toContainText('"evaluation_attempt_ref": "evaluation-completed"');
  await expect(card.locator("pre")).toContainText('"version_ref": "measured-result:v2"');
  await expect(card.locator("pre")).toContainText('"commit_ref": "commit-unclassified"');
  await expect(card.locator("pre")).toContainText(target.spec_hash);
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("unclassified-target-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await card.scrollIntoViewIfNeeded();
  await page.screenshot({ path: testInfo.outputPath("unclassified-target-mobile.png"), fullPage: true });
  expect(f.errors).toEqual([]);
  expect(f.writes).toEqual([]);
});

test("current Target facts reflect an exact live worker failure while preserving other runs and recorded output", async ({ page }) => {
  const f = await fixture(page);
  const foreground = f.snapshot.research_control.foreground!;
  foreground.status = "active";
  f.snapshot.bundle_stage!.target_graph.targets = [f.target1, f.target2].map(session => ({
    target_ref: session.target_ref!, target_run_ref: session.run_ref!, target_key: session.title,
    spec_hash: "s".repeat(64), dependency_refs: [], status: "running", blocker: null,
  }));
  f.state.runtimeStatus = {
    schema_ref: "meta-research/runtime-status/v1", revision: f.snapshot.revision + 1,
    observed_at: new Date().toISOString(), updated_at: new Date().toISOString(), foreground,
    state: "failed", waiting_reason: "研究推进暂时受阻", pending_requests: 0,
    current_task: { kind: "target", title: f.target1.title, target_ref: f.target1.target_ref, run_ref: f.target1.run_ref, status: "finalizing" },
    health: { status: "unavailable", checks: [{ name: "target_run_worker", status: "unavailable", reason: { code: "target_root_artifact_storage_unavailable" } }] },
  };
  await openWorkspace(page);
  const card = page.getByRole("region", { name: "当前研究工作状态" });
  const activity = page.getByRole("region", { name: "研究光谱" }).locator('.spectrum-stage[data-stage="bundle"]');
  const trace = page.locator("#research-activity");
  await expect(card.locator("header > p")).toHaveText("Target 推进受阻");
  await expect(trace.getByTestId("research-current-worker-blocker")).toContainText("Target 推进受阻");
  await expect(trace).not.toContainText("Target 启动受阻");
  await activity.locator('button[data-session-ref="session-t2"]').click();
  await expect(card.locator("header > p")).toHaveText("Target 正在开展工作");
  await activity.locator('button[data-session-ref="session-t1"]').click();
  await expect(card.locator("header > p")).toHaveText("Target 推进受阻");
  await expect(trace).toContainText("T1 正在执行基线实验。");
  f.state.runtimeStatus.current_task!.run_ref = "different-run";
  await expect(card.locator("header > p")).toHaveText("Target 正在开展工作");
  f.state.runtimeStatus.current_task!.run_ref = f.target1.run_ref;
  await expect(card.locator("header > p")).toHaveText("Target 推进受阻");
  f.state.runtimeStatus.state = "paused";
  await expect(card.locator("header > p")).toHaveText("研究已暂停，保留 Target 记录");
  await expect(trace).toContainText("T1 正在执行基线实验。");
  await activity.locator('button[data-session-ref="session-t2"]').click();
  await expect(card.locator("header > p")).toHaveText("Target 正在开展工作");
  await activity.locator('button[data-session-ref="session-t1"]').click();
  await expect(card.locator("header > p")).toHaveText("研究已暂停，保留 Target 记录");
  f.state.statusFailed = true;
  await expect(card.locator("header > p")).toHaveText("Target 执行状态待确认");
  await expect(trace.locator(".root-session-heading")).toContainText("状态待确认 · 上次正在执行");
  await expect(trace).toContainText("T1 正在执行基线实验。");
  f.state.statusFailed = false;
  f.snapshot.revision = f.state.runtimeStatus.revision + 1;
  f.snapshot.observed_at = new Date().toISOString();
  await openWorkspace(page);
  await expect(card.locator("header > p")).toHaveText("Target 正在开展工作");
  expect(f.errors).toEqual([]);
  expect(f.writes).toEqual([]);
});

for (const [code, summary] of [
  ["target_root_artifact_storage_unavailable", "Target 正在重试，上次入库受阻"],
  ["provider_transport_unavailable", "Target 正在重试，上次推进受阻"],
]) test(`active Target retry distinguishes retained ${code} from a stopped finalizer`, async ({ page }) => {
  const f = await fixture(page);
  const foreground = f.snapshot.research_control.foreground!;
  foreground.status = "active"; f.target1.stage = "bundle"; f.target2.stage = "bundle";
  f.snapshot.bundle_stage!.target_graph.targets = [f.target1, f.target2].map(session => ({
    target_ref: session.target_ref!, target_run_ref: session.run_ref!, target_key: session.title,
    spec_hash: "s".repeat(64), dependency_refs: [], status: "running", blocker: null,
  }));
  f.state.runtimeStatus = {
    schema_ref: "meta-research/runtime-status/v1", revision: f.snapshot.revision + 1,
    observed_at: new Date().toISOString(), updated_at: new Date().toISOString(), foreground,
    state: "failed", waiting_reason: "研究推进暂时受阻", pending_requests: 0,
    current_task: { kind: "target", title: f.target1.title, target_ref: f.target1.target_ref, run_ref: f.target1.run_ref, status: "running" },
    health: { status: "unavailable", checks: [{ name: "target_run_worker", status: "unavailable", reason: { code } }] },
  };
  await openWorkspace(page);
  const card = page.getByRole("region", { name: "当前研究工作状态" });
  const trace = page.locator("#research-activity");
  const blocker = trace.getByTestId("research-current-worker-blocker");
  await expect(card.locator("header > p")).toHaveText(summary);
  await expect(blocker).toContainText(summary); await expect(blocker).toContainText(code);
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t2"]').click();
  await expect(card.locator("header > p")).toHaveText("Target 正在开展工作");
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t1"]').click();
  await expect(card.locator("header > p")).toHaveText(summary);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  f.state.runtimeStatus.current_task!.status = "finalizing";
  f.target1.is_executing = false; f.target1.status = "waiting";
  f.catalog.active_session_refs = f.catalog.active_session_refs.filter(ref => ref !== f.target1.session_ref);
  await expect(card.locator("header > p")).toHaveText("Target 推进受阻");
  await expect(blocker).toContainText("Target 推进受阻"); await expect(blocker).toContainText(code);
  await expect(trace).toContainText("T1 正在执行基线实验。");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("root sessions preserve continuous work, parallel activity, historical scope and failure recovery", async ({ page }, testInfo) => {
  const f = await fixture(page);
  await openWorkspace(page);
  const spectrum = page.getByRole("region", { name: "研究光谱" });
  const activity = spectrum.locator('.spectrum-stage[data-stage="bundle"]');
  await expect(spectrum.locator(".spectrum-stage")).toHaveCount(4);
  for (const [stage, count] of Object.entries({ idea: 2, plan: 2, bundle: 4 })) {
    const card = spectrum.locator(`.spectrum-stage[data-stage="${stage}"]`);
    await expect(card.locator(".stage-root-count")).toHaveText(`${count} 个根 session`);
    await expect(card.locator('.stage-root-links').first().locator('button[data-session-ref="session-acquisition"]')).toHaveCount(1);
  }
  for (const text of ["Bundle", "Target T1", "Target T2", "Acquisition"]) await expect(activity).toContainText(text);
  await expect(page.locator('.root-session-list, .root-current-activity')).toHaveCount(0);
  await expect(spectrum.locator('button button')).toHaveCount(0);
  await expect(activity).not.toContainText("DeepFetch");
  await expect(spectrum.locator('.spectrum-stage[data-stage="reasoning"] .stage-root-count')).toHaveText("3 个根 session 入口 · 2 个已建立 · 1 个待启动");
  const trace = page.locator("#research-activity");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await activity.locator('button[data-session-ref="session-bundle"]').click();
  const timeline = trace.getByRole("region", { name: "Bundle 会话", exact: true });
  for (const text of ["等待继续", "Bundle 已形成初始研究方案。", "同一 Bundle 会话已完成复核。", "现在等待两个 Target 的证据。"]) await expect(timeline).toContainText(text);
  await expect(timeline.locator(".root-operation-time")).toHaveText([/初始方案/, /复核方案/, /安排实验/]);
  await expect(trace.getByRole("button", { name: /^(当前输出|主任务输出|审查输出|审查与调度)$/ })).toHaveCount(0);
  await expect(timeline).not.toContainText("CHILD_PRIVATE_CONVERSATION"); await expect(timeline).not.toContainText("HIDDEN_REASONING");
  await expect(timeline.getByText(/其他原始记录/)).toHaveCount(0);
  const completedClock = timeline.locator(".research-execution-clock").first();
  await expect(completedClock).toContainText("输出已结束"); const clockText = await completedClock.innerText(), reads = f.state.listReads;
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads); await expect(completedClock).toHaveText(clockText);
  f.bundle.operations.push(f.operation("target-batch-2", "根据证据接续", 50)); f.output.set("target-batch-2", message("后续调用已接在同一 Bundle 会话。"));
  await expect(timeline).toContainText("后续调用已接在同一 Bundle 会话。");
  await expect(activity.locator('button[data-session-ref="session-bundle"]')).toHaveAttribute("aria-pressed", "true");
  await activity.locator('button[data-session-ref="session-t2"]').click(); await expect(trace).toContainText("T2 正在执行对照实验。"); await expect(trace).not.toContainText("T1 正在执行基线实验。");
  const liveClock = trace.locator(".research-execution-clock"); await expect(liveClock).toContainText("距上次执行记录");
  const seconds = Number(await liveClock.locator("b").innerText()); await expect.poll(async () => Number(await liveClock.locator("b").innerText())).toBeGreaterThan(seconds);
  f.state.staleOnce = true; await expect.poll(() => f.state.staleOnce).toBe(false); await expect(trace).toContainText("T2 正在执行对照实验。");
  const idea = spectrum.locator('.spectrum-stage[data-stage="idea"]');
  await idea.locator('.spectrum-stage-open').click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-idea');
  const plan = spectrum.locator('.spectrum-stage[data-stage="plan"]');
  await plan.locator('.spectrum-stage-open').click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-plan');
  const reasoning = spectrum.locator('.spectrum-stage[data-stage="reasoning"]');
  await reasoning.locator('.spectrum-stage-open').click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-reasoning');
  await expect(reasoning.locator('button[data-session-ref="session-deepfetch-init"]')).toHaveCount(0);
  await reasoning.locator('button[data-root-role="deepfetch"]').click();
  await expect(trace).toContainText("Reasoning 尚未建立由本阶段发起的 DeepFetch 根会话。");
  await expect(trace.locator(".root-session-conversation")).toHaveCount(0);
  await reasoning.locator('button[data-session-ref="session-acquisition"]').click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-acquisition');
  await plan.locator('button[data-session-ref="session-acquisition"]').click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-acquisition');
  await expect(plan.locator('button[data-session-ref="session-acquisition"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(reasoning.locator('button[data-session-ref="session-acquisition"]')).toHaveAttribute('aria-pressed', 'false');
  await idea.locator(".stage-root-history > summary").click(); await idea.locator('button[data-session-ref="session-history"]').click();
  await expect(trace.locator(".root-session-heading")).toContainText("历史轮次"); await expect(trace).toContainText("上一轮 Idea 已完成。");
  const worker = f.snapshot.readiness.checks.find(check => check.name === "bundle_stage_worker")!;
  worker.status = "unavailable"; worker.reason = { code: "bundle_fixture_failure" }; f.snapshot.revision += 1;
  await expect(trace.getByTestId("research-current-worker-blocker")).toContainText("bundle_fixture_failure"); await expect(trace).toContainText("上一轮 Idea 已完成。");
  worker.status = "ready"; delete worker.reason; f.snapshot.revision += 1; await expect(trace.getByTestId("research-current-worker-blocker")).toHaveCount(0);
  const targetWorker = f.snapshot.readiness.checks.find(check => check.name === "target_run_worker")!;
  targetWorker.status = "unavailable"; targetWorker.reason = { code: "target_measurement_domain_authority_invalid" }; f.snapshot.revision += 1;
  await expect(trace.getByTestId("research-current-worker-blocker")).toContainText("Target 推进受阻");
  await expect(trace.getByTestId("research-current-worker-blocker")).toContainText("target_measurement_domain_authority_invalid");
  await expect(trace).toContainText("上一轮 Idea 已完成。");
  targetWorker.status = "ready"; delete targetWorker.reason; f.snapshot.revision += 1;
  await expect(trace.getByTestId("research-current-worker-blocker")).toHaveCount(0);
  await trace.getByRole("button", { name: "返回当前执行" }).click(); await expect(trace).toContainText("T1 正在执行基线实验。");
  await activity.locator('button[data-session-ref="session-t1"]').click(); await expect(trace).toContainText("T1 正在执行基线实验。");
  f.state.outputFailed = true; await expect(trace).toContainText("记录暂时无法更新，已保留上次内容"); await expect(trace).toContainText("T1 正在执行基线实验。");
  f.state.outputFailed = false; await trace.getByRole("button", { name: "重试", exact: true }).click(); await expect(trace).not.toContainText("记录暂时无法更新，已保留上次内容");
  f.state.listFailed = true; await expect(trace.locator(".root-session-heading")).toContainText("状态待确认"); await expect(activity).toContainText("上次记录");
  f.state.listFailed = false; await trace.getByRole("button", { name: "重新读取", exact: true }).click(); await expect(trace.locator(".root-session-heading")).not.toContainText("状态待确认");
  await page.setViewportSize({ width: 1440, height: 960 }); await page.locator("main.lumen-main").evaluate(node => { node.scrollTop = 0; }); await page.screenshot({ path: testInfo.outputPath("root-sessions-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 }); expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.locator("main.lumen-main").evaluate(node => { node.scrollTop = 0; }); await page.screenshot({ path: testInfo.outputPath("root-sessions-mobile.png"), fullPage: true }); expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("large calls retain an explicit path to older bytes and resume the latest page", async ({ page }) => {
  const f = await fixture(page); f.catalog.sessions = [f.bundle]; f.catalog.active_session_refs = [];
  f.bundle.operations = [f.operation("large-call", "较长研究调用", 0)];
  f.output.set("large-call", message("这次调用最早的公开记录。") + " ".repeat(8 * 1024 * 1024 + 65536) + "\n" + message("这次调用最新的公开记录。"));
  await openWorkspace(page); const trace = page.locator("#research-activity");
  await expect(trace).toContainText("这次调用最新的公开记录。", { timeout: 60_000 }); await expect(trace).toContainText("前文已收起 · 查看更早内容"); await expect(trace).not.toContainText("这次调用最早的公开记录。");
  await trace.getByText("执行详情与历史分页", { exact: true }).click(); await trace.getByRole("button", { name: "最早记录", exact: true }).click();
  await expect(trace).toContainText("这次调用最早的公开记录。"); await expect(trace).not.toContainText("这次调用最新的公开记录。");
  await trace.getByRole("button", { name: "下一页", exact: true }).click(); await expect(trace.getByRole("button", { name: "上一页", exact: true })).toBeEnabled();
  await trace.getByRole("button", { name: "返回最新记录", exact: true }).click(); await expect(trace).toContainText("这次调用最新的公开记录。"); expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("manual history keeps its session and reading position through background Stage and Cycle changes", async ({ page }) => {
  const f = await fixture(page);
  const oldBundle: RootSession = { ...f.bundle, session_ref: "session-bundle-old", root_session_ref: "session-bundle-old", is_current: false,
    status: "completed", created_at: sourceTime - 100, operations: [f.operation("old-bundle-operation", "早先安排", -100)] };
  f.output.set("old-bundle-operation", message("同轮旧 Bundle 根会话记录。") + Array.from({ length: 60 }, (_, index) => message(`已记录的研究步骤 ${index}。`)).join(""));
  f.catalog.sessions.unshift(oldBundle);
  await openWorkspace(page);
  const card = page.locator('.spectrum-stage[data-stage="bundle"]'), trace = page.locator('#research-activity');
  await expect(card.locator('.stage-root-count')).toHaveText('5 个根 session');
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', f.target1.session_ref);
  await card.locator('button[data-session-ref="session-bundle-old"]').click();
  await expect(trace).toContainText('同轮旧 Bundle 根会话记录。');
  const reads = f.state.listReads;
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads);
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', 'session-bundle-old');
  const log = trace.getByRole("log");
  await pauseAt(log, 240);
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  f.snapshot.research_control.foreground!.stage = "Plan"; f.snapshot.revision += 1;
  await expect(page.locator('.spectrum-stage[data-stage="plan"]')).toHaveAttribute("aria-current", "step");
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', oldBundle.session_ref);
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  const nextCycle = "next-cycle";
  const next: RootSession = { ...f.bundle, session_ref: "session-next-plan", root_session_ref: "session-next-plan", stage: "plan", cycle_ref: nextCycle, created_at: sourceTime + 100,
    status: "executing", is_executing: true, operations: [f.operation("next-bundle-operation", "新一轮安排", 100, "executing")] };
  f.output.set("next-bundle-operation", message("新一轮 Plan 根会话记录。"));
  f.catalog.sessions.push(next);
  f.snapshot.research_control.foreground!.cycle_ref = nextCycle; f.snapshot.revision += 1;
  await expect(page.getByTestId("current-cycle-overview")).toHaveAttribute("data-cycle-ref", nextCycle);
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', oldBundle.session_ref);
  await expect(trace).toContainText('同轮旧 Bundle 根会话记录。');
  oldBundle.operations.push(f.operation("late-history-operation", "补充记录", 120));
  f.output.set("late-history-operation", message("后台补充的历史工作记录。"));
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads + 1);
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  await expect(trace).not.toContainText("后台补充的历史工作记录。");
  await trace.getByRole('button', { name: '返回当前执行' }).click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', next.session_ref);
  await expect(trace).toContainText('新一轮 Plan 根会话记录。');
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("temporarily unreadable selected history retains loaded output and scroll instead of changing sessions", async ({ page }, testInfo) => {
  const f = await fixture(page);
  f.history.status = "waiting"; f.history.operations[0].status = "waiting";
  f.output.set("idea-primary", message("上一轮 Idea 已完成。") + Array.from({ length: 60 }, (_, index) => message(`历史证据 ${index}。`)).join(""));
  await openWorkspace(page);
  const trace = page.locator("#research-activity"), idea = page.locator('.spectrum-stage[data-stage="idea"]');
  await idea.locator(".stage-root-history > summary").click();
  await idea.locator('button[data-session-ref="session-history"]').click();
  await expect(trace).toContainText("上一轮 Idea 已完成。");
  const log = trace.getByRole("log");
  await pauseAt(log, 240);
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  f.catalog.sessions = f.catalog.sessions.filter(item => item.session_ref !== f.history.session_ref);
  await expect(trace).toContainText("所选根会话暂不可读取");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.history.session_ref);
  await expect(trace).toContainText("上一轮 Idea 已完成。");
  await expect(trace.locator(".root-session-heading")).toContainText("状态待确认");
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  await page.screenshot({ path: testInfo.outputPath("unreadable-history-retained.png"), fullPage: true });
  f.catalog.sessions.push(f.history);
  await expect(trace).not.toContainText("所选根会话暂不可读取");
  await expect(trace.locator(".root-session-heading")).not.toContainText("状态待确认");
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  await trace.getByRole("button", { name: "返回当前执行" }).click();
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("switching roots restores a session's operation page, byte page, loaded output and scroll", async ({ page }) => {
  const f = await fixture(page);
  f.bundle.operations = Array.from({ length: 9 }, (_, index) => f.operation(`reading-${index}`, `历史工作 ${index}`, index));
  for (const op of f.bundle.operations) f.output.set(op.operation_ref, message(op.label));
  f.output.set("reading-1", message("历史调用的第一页。") + " ".repeat(65536) + "\n" + message("历史调用的第二页。"));
  f.output.set("reading-2", message("历史工作 2") + Array.from({ length: 20 }, (_, index) => message(`已有研究说明 ${index}。`)).join(""));
  await openWorkspace(page);
  const trace = page.locator("#research-activity"), bundleButton = page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-bundle"]');
  await bundleButton.click();
  await expect(trace).toContainText("历史工作 8");
  await trace.getByRole("button", { name: /读取更早工作/ }).click();
  await expect(trace).toContainText("历史工作 1");
  const call = trace.locator('[data-operation-ref="reading-1"]');
  const paging = trace.locator('[data-operation-details-ref="reading-1"]');
  await expect(call).toContainText("历史调用的第二页。");
  await trace.getByText("执行详情与历史分页", { exact: true }).click();
  await paging.getByRole("button", { name: "最早记录", exact: true }).click();
  await expect(call).toContainText("历史调用的第一页。");
  await expect(call).not.toContainText("历史调用的第二页。");
  const log = trace.getByRole("log");
  await pauseAt(log, 120);
  const readingPosition = await log.evaluate(node => node.scrollTop);
  expect(readingPosition).toBeGreaterThan(0);
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t2"]').click();
  await expect(trace).toContainText("T2 正在执行对照实验。");
  f.state.outputFailed = true;
  await bundleButton.click();
  await expect(trace).toContainText("历史工作 1");
  await expect(trace).not.toContainText("历史工作 8");
  await expect(call).toContainText("历史调用的第一页。");
  await expect(call).not.toContainText("历史调用的第二页。");
  await expect(paging.getByRole("button", { name: "返回最新记录", exact: true })).toBeVisible();
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(readingPosition);
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("returning current resumes latest output after manually reading the executing root's older work", async ({ page }) => {
  const f = await fixture(page);
  f.target1.operations = Array.from({ length: 9 }, (_, index) => f.operation(`target-history-${index}`, `Target 步骤 ${index}`, index, index === 8 ? "executing" : "completed"));
  for (const op of f.target1.operations) f.output.set(op.operation_ref, message(op.label));
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(trace).toContainText("Target 步骤 8");
  await trace.getByRole("button", { name: /读取更早工作/ }).click();
  await expect(trace).toContainText("Target 步骤 1");
  await expect(trace).not.toContainText("Target 步骤 8");
  await expect(trace.getByRole("button", { name: "返回当前执行" })).toBeVisible();
  await trace.getByRole("button", { name: "返回当前执行" }).click();
  await expect(trace).toContainText("Target 步骤 8");
  await expect(trace.getByRole("button", { name: "跟随最新输出 ✓" })).toBeVisible();
  await expect(trace.getByRole("button", { name: "返回当前执行" })).toHaveCount(0);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("expanding older public messages pins the Session and keeps its expanded window across root and Cycle changes", async ({ page }) => {
  const f = await fixture(page);
  f.output.set("target-turn-1", Array.from({ length: 100 }, (_, index) => message(`较早公开步骤 ${index}。`)).join(""));
  await openWorkspace(page);
  const trace = page.locator("#research-activity"), log = trace.getByRole("log");
  await expect(trace).toContainText("较早公开步骤 99。");
  await expect(trace).not.toContainText("较早公开步骤 0。");
  await trace.getByRole("button", { name: /显示更早的输出/ }).click();
  await expect(trace).toContainText("较早公开步骤 0。");
  await expect(trace.getByRole("button", { name: "返回当前执行" })).toBeVisible();
  await pauseAt(log, 240);
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  await expect(trace).toContainText("较早公开步骤 0。");
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t2"]').click();
  await expect(trace).toContainText("T2 正在执行对照实验。");
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t1"]').click();
  await expect(trace).toContainText("较早公开步骤 0。");
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  f.snapshot.research_control.foreground!.cycle_ref = "advanced-cycle"; f.snapshot.revision += 1;
  await expect(page.getByTestId("current-cycle-overview")).toHaveAttribute("data-cycle-ref", "advanced-cycle");
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("较早公开步骤 0。");
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("paused in-call history keeps its readable page when appended bytes exceed the live window and resumes on return current", async ({ page }) => {
  const f = await fixture(page);
  const initial = Array.from({ length: 100 }, (_, index) => message(`已读公开步骤 ${index}。`)).join("");
  f.output.set("target-turn-1", initial);
  await openWorkspace(page);
  const trace = page.locator("#research-activity"), log = trace.getByRole("log");
  await expect(trace).toContainText("已读公开步骤 99。");
  await trace.getByRole("button", { name: /显示更早的输出/ }).click();
  await expect(trace).toContainText("已读公开步骤 0。");
  await pauseAt(log, 240);
  const reads = f.state.listReads;
  f.output.set("target-turn-1", initial + " ".repeat(600 * 1024) + "\n" + Array.from({ length: 100 }, (_, index) => message(`后台追加公开步骤 ${index}。`)).join(""));
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads + 1);
  await expect(trace).toContainText("已读公开步骤 0。");
  await expect(trace).not.toContainText("后台追加公开步骤 99。");
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(240);
  await expect(trace).toContainText("正在回看");
  await trace.getByRole("button", { name: "返回当前执行" }).click();
  await expect(trace).toContainText("后台追加公开步骤 99。", { timeout: 20_000 });
  await expect(trace.getByRole("button", { name: "跟随最新输出 ✓" })).toBeVisible();
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("explicit retry clears a recovered output warning after scrolling it into a frozen reading view", async ({ page }) => {
  const f = await fixture(page);
  f.output.set("target-turn-2", Array.from({ length: 100 }, (_, index) => message(`第二根已读公开步骤 ${index}。`)).join(""));
  await openWorkspace(page);
  await page.locator('.spectrum-stage[data-stage="bundle"] button[data-session-ref="session-t2"]').click();
  const trace = page.locator("#research-activity"), log = trace.getByRole("log");
  await expect(trace).toContainText("第二根已读公开步骤 99。");
  f.state.outputFailed = true;
  await expect(trace).toContainText("记录暂时无法更新，已保留上次内容。");
  const retry = trace.getByRole("button", { name: "重试", exact: true });
  await pauseAt(log, 0);
  await retry.scrollIntoViewIfNeeded();
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  const position = await log.evaluate(node => node.scrollTop);
  const reads = f.state.outputReads;
  f.output.set("target-turn-2", f.output.get("target-turn-2") + message("恢复后新增公开说明。"));
  f.state.outputFailed = false;
  await retry.click();
  await expect.poll(() => f.state.outputReads, { timeout: 3_000 }).toBeGreaterThan(reads);
  await expect(trace).not.toContainText("记录暂时无法更新，已保留上次内容。");
  await expect(trace).toContainText("第二根已读公开步骤 99。");
  await expect(trace).not.toContainText("恢复后新增公开说明。");
  await expect(trace.getByRole("button", { name: "回到最新输出 ↓" })).toBeVisible();
  await expect.poll(() => log.evaluate(node => node.scrollTop)).toBe(position);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("an unstarted Reasoning role stays in its chosen Cycle and Quest changes clear old reading state", async ({ page }) => {
  const f = await fixture(page);
  const original = { ...f.snapshot.research_control.foreground!, stage: "Reasoning" };
  const main = f.catalog.sessions.find(item => item.session_ref === "session-reasoning")!;
  f.snapshot.research_control.foreground!.stage = "Reasoning";
  f.catalog.sessions = f.catalog.sessions.filter(item => item.session_ref !== main.session_ref);
  await openWorkspace(page);
  const trace = page.locator("#research-activity"), reasoning = page.locator('.spectrum-stage[data-stage="reasoning"]');
  await reasoning.locator('button[data-root-role="deepfetch"]').click();
  await expect(trace).toContainText("Reasoning 尚未建立由本阶段发起的 DeepFetch 根会话。");
  const nextMain: RootSession = { ...main, session_ref: "next-reasoning", root_session_ref: "next-reasoning", cycle_ref: "next-cycle" };
  const nextDeepFetch: RootSession = { ...nextMain, session_ref: "next-deepfetch", root_session_ref: "next-deepfetch", kind: "deepfetch", owner_session_ref: nextMain.session_ref,
    creation_context_kind: "autonomous_question_creation", operations: [f.operation("next-deepfetch-op", "下一轮检索", 1)] };
  f.output.set("next-deepfetch-op", message("另一轮 DeepFetch 对话。"));
  f.catalog.sessions.push(nextMain, nextDeepFetch);
  f.snapshot.research_control.foreground = { ...original, stage: "Plan", cycle_ref: "next-cycle" }; f.snapshot.revision += 1;
  await expect(page.getByTestId("current-cycle-overview")).toHaveAttribute("data-cycle-ref", "next-cycle");
  await expect(trace.getByRole("region", { name: "DeepFetch 待启动会话", exact: true })).toBeVisible();
  await expect(trace).not.toContainText("另一轮 DeepFetch 对话。");
  const originalDeepFetch: RootSession = { ...nextDeepFetch, session_ref: "original-deepfetch", root_session_ref: "original-deepfetch", cycle_ref: original.cycle_ref,
    owner_session_ref: main.session_ref, operations: [f.operation("original-deepfetch-op", "原轮次检索", 2)] };
  f.output.set("original-deepfetch-op", message("原轮次的真实 DeepFetch 对话。"));
  f.catalog.sessions.push(main, originalDeepFetch);
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", originalDeepFetch.session_ref);
  await expect(trace).toContainText("原轮次的真实 DeepFetch 对话。");
  const nextQuest = "quest-new-scope";
  f.snapshot.research_control.quest_ref = nextQuest;
  f.snapshot.research_control.foreground = { ...original, quest_ref: nextQuest, stage: "Bundle" }; f.snapshot.revision += 1;
  f.catalog.quest_ref = nextQuest; f.catalog.sessions = [f.target1];
  f.output.set("target-turn-1", message("新 Quest 的真实执行记录。"));
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target1.session_ref);
  await expect(trace).toContainText("新 Quest 的真实执行记录。");
  await expect(trace).not.toContainText("原轮次的真实 DeepFetch 对话。");
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("Reasoning keeps three roles, excludes unrelated DeepFetch roots and binds pending roles only to their real owner", async ({ page }, testInfo) => {
  const f = await fixture(page);
  const foreground = f.snapshot.research_control.foreground!;
  const main = f.catalog.sessions.find(item => item.session_ref === "session-reasoning")!;
  f.catalog.sessions = f.catalog.sessions.filter(item => item.session_ref !== main.session_ref);
  const init = f.catalog.sessions.find(item => item.session_ref === "session-deepfetch-init")!;
  const manual: RootSession = { ...init, session_ref: "manual-deepfetch", root_session_ref: "manual-deepfetch", creation_context_kind: "manual_question_creation", scope_label: "手动创建问题" };
  const wrongOwner: RootSession = { ...init, session_ref: "wrong-owner-deepfetch", root_session_ref: "wrong-owner-deepfetch", creation_context_kind: "autonomous_question_creation",
    stage: "reasoning", related_stages: ["reasoning"], cycle_ref: foreground.cycle_ref, question_ref: foreground.question_ref, owner_session_ref: "session-plan" };
  const oldMain: RootSession = { ...main, session_ref: "historical-reasoning", root_session_ref: "historical-reasoning", cycle_ref: "old-cycle", is_current: false };
  const historical: RootSession = { ...wrongOwner, session_ref: "historical-reasoning-deepfetch", root_session_ref: "historical-reasoning-deepfetch", cycle_ref: "old-cycle", owner_session_ref: oldMain.session_ref, question_ref: null,
    operations: [f.operation("historical-reasoning-deepfetch-op", "历史检索资料", -80)] };
  f.output.set("historical-reasoning-deepfetch-op", message("由历史 Reasoning 发起的 DeepFetch 对话。"));
  const wrongCycle: RootSession = { ...wrongOwner, session_ref: "wrong-cycle-deepfetch", root_session_ref: "wrong-cycle-deepfetch", owner_session_ref: oldMain.session_ref };
  f.catalog.sessions.push(manual, wrongOwner, oldMain, historical, wrongCycle);
  await openWorkspace(page);
  const card = page.locator('.spectrum-stage[data-stage="reasoning"]'), trace = page.locator('#research-activity');
  const current = card.getByRole('group', { name: 'Reasoning 本轮根会话', exact: true });
  await expect(card.locator('.stage-root-count')).toHaveText('3 个根 session 入口 · 1 个已建立 · 2 个待启动');
  await expect(current.locator('button')).toHaveCount(3);
  for (const root of [init, manual, wrongOwner, wrongCycle]) await expect(card.locator(`button[data-session-ref="${root.session_ref}"]`)).toHaveCount(0);
  await expect(current.locator(`button[data-session-ref="${historical.session_ref}"]`)).toHaveCount(0);
  await card.locator('.spectrum-stage-open').click();
  await expect(trace.getByRole('region', { name: 'Reasoning 待启动会话', exact: true })).toContainText('当前轮尚未建立 Reasoning 根会话。');
  await current.locator('button[data-root-role="deepfetch"]').click();
  await expect(trace.getByRole('region', { name: 'DeepFetch 待启动会话', exact: true })).toContainText('Reasoning 尚未建立由本阶段发起的 DeepFetch 根会话。');
  await expect(trace.locator('.root-session-conversation')).toHaveCount(0);
  await page.locator('main.lumen-main').evaluate(node => { node.scrollTop = 0; });
  await page.screenshot({ path: testInfo.outputPath('reasoning-pending-roles.png'), fullPage: true });

  // The child alone cannot prove that it belongs to the missing Reasoning parent.
  const deepfetch: RootSession = { ...wrongOwner, session_ref: 'actual-reasoning-deepfetch', root_session_ref: 'actual-reasoning-deepfetch', owner_session_ref: main.session_ref,
    question_ref: null, scope_label: 'Reasoning · 创建问题', status: 'executing', is_executing: true, operations: [f.operation('reasoning-deepfetch-op', '检索资料', 80, 'executing')] };
  f.output.set('reasoning-deepfetch-op', message('由当前 Reasoning 发起的实际 DeepFetch 对话。'));
  f.catalog.sessions.push(deepfetch); f.catalog.limited = true;
  const reads = f.state.listReads;
  await expect.poll(() => f.state.listReads).toBeGreaterThan(reads);
  await expect(card.locator('.stage-root-count')).toContainText('其余状态待确认');
  await expect(trace.getByRole('region', { name: 'DeepFetch 待启动会话', exact: true })).toContainText('正在确认此入口的根会话状态。');
  await expect(trace.locator('.root-session-conversation')).toHaveCount(0);

  f.catalog.sessions.push(main); f.catalog.limited = false;
  await expect(card.locator('.stage-root-count')).toHaveText('3 个根 session 入口 · 3 个已建立 · 0 个待启动');
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', deepfetch.session_ref);
  await expect(trace).toContainText('由当前 Reasoning 发起的实际 DeepFetch 对话。');
  await expect.poll(() => f.state.outputSessionRefs.includes(deepfetch.session_ref)).toBe(true);
  expect(f.state.outputSessionRefs.some(ref => [init.session_ref, manual.session_ref, wrongOwner.session_ref, wrongCycle.session_ref].includes(ref))).toBe(false);

  // A later root never steals the selection which was resolved from the pending role.
  const second = { ...deepfetch, session_ref: 'later-reasoning-deepfetch', root_session_ref: 'later-reasoning-deepfetch', created_at: sourceTime + 90, operations: [] };
  f.catalog.sessions.unshift(second);
  await expect(card.locator('.stage-root-count')).toHaveText('3 个根 session 入口 · 4 个已建立 · 0 个待启动');
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', deepfetch.session_ref);
  await card.locator('.stage-root-history > summary').click();
  await card.locator(`button[data-session-ref="${historical.session_ref}"]`).click();
  await expect(trace.locator('.root-session-conversation')).toHaveAttribute('data-session-ref', historical.session_ref);
  await expect(trace.locator('.root-session-heading')).toContainText('历史轮次');
  await expect(trace).toContainText("由历史 Reasoning 发起的 DeepFetch 对话。");
  await expect.poll(() => f.state.outputSessionRefs.includes(historical.session_ref)).toBe(true);
  expect(f.state.outputSessionRefs.some(ref => [init.session_ref, manual.session_ref, wrongOwner.session_ref, wrongCycle.session_ref].includes(ref))).toBe(false);
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});

test("provider child limits keep active working strip, spinners and completed run duration visible", async ({ page }, testInfo) => {
  const f = await fixture(page);
  f.catalog.limited = true;
  f.catalog.reasons = [{ code: "child_session_observation_limited" }];
  f.target1.operations[0].created_at = sourceTime - 600;
  f.target1.operations[0].updated_at = sourceTime - 600;
  f.target2.is_executing = false;
  f.target2.status = "completed";
  f.target2.operations[0].status = "completed";
  f.target2.operations[0].created_at = sourceTime - 754;
  f.target2.operations[0].updated_at = sourceTime;
  f.acquisition.is_executing = false;
  f.acquisition.status = "waiting";
  f.catalog.active_session_refs = [f.target1.session_ref];
  await openWorkspace(page);
  const trace = page.locator("#research-activity");
  await expect(trace.locator(".root-working-now")).toBeVisible();
  await expect(trace.locator(`.root-working-now button[data-working-session-ref="${f.target1.session_ref}"] .root-running-spinner`)).toBeVisible();
  await expect(trace.locator(".root-session-heading .root-running-spinner")).toBeVisible();
  await expect(trace.locator(".root-session-heading")).toContainText("正在执行");
  await expect(trace.locator(".root-session-heading")).not.toContainText("状态待确认");
  await expect(trace.locator(".research-execution-clock")).toContainText("执行中");
  await expect(trace.locator(".research-execution-clock")).toContainText("已运行");
  await expect(trace.locator(".research-execution-clock")).toContainText("距上次执行记录");
  await trace.screenshot({ path: testInfo.outputPath("working-target1.png") });
  await trace.locator(`button[data-session-ref="${f.target2.session_ref}"]`).click();
  await expect(trace.locator(".root-session-conversation")).toHaveAttribute("data-session-ref", f.target2.session_ref);
  await expect(trace.locator(`.root-working-now button[data-working-session-ref="${f.target1.session_ref}"] .root-running-spinner`)).toBeVisible();
  await expect(trace.locator(".root-session-heading")).toContainText("已完成");
  await expect(trace.locator(".root-session-heading")).not.toContainText("状态待确认");
  await expect(trace.locator(".research-execution-clock")).toContainText("输出已结束");
  await expect(trace.locator(".research-execution-clock")).toContainText("上次运行 12 分 34 秒");
  await trace.screenshot({ path: testInfo.outputPath("completed-target2-while-target1-working.png") });
  expect(f.errors).toEqual([]); expect(f.writes).toEqual([]);
});
