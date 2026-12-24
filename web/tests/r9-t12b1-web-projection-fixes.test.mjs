import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const ts = require("typescript");

function loadDeclarations(relPath, wantedNames, extraContext = {}) {
  const url = new URL(relPath, import.meta.url);
  const source = readFileSync(url, "utf8");
  const parsed = ts.createSourceFile(url.pathname, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const wanted = new Set(wantedNames);
  const nodes = parsed.statements.filter((node) => {
    if (ts.isFunctionDeclaration(node) && node.name && wanted.has(node.name.text)) return true;
    if (ts.isVariableStatement(node)) {
      return node.declarationList.declarations.some(
        (decl) => ts.isIdentifier(decl.name) && wanted.has(decl.name.text),
      );
    }
    return false;
  });
  const exportLines = wantedNames
    .map((name) => `if (typeof ${name} !== "undefined") exports.${name} = ${name};`)
    .join("\n");
  const code = ts.transpileModule(
    nodes.map((node) => node.getText(parsed)).join("\n") + "\n" + exportLines,
    {
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.React,
      },
    },
  ).outputText;
  const context = { exports: {}, module: { exports: {} }, React, ...extraContext };
  runInNewContext(code, context, { filename: url.pathname });
  return Object.fromEntries(
    wantedNames.map((name) => [name, context[name] ?? context.exports[name]]),
  );
}

function scanFrontendCopyGates(files) {
  const findings = [];
  const rules = [
    {
      id: "legacy_target_status_array",
      regex: /\[\s*["']blocked["']\s*,\s*["']failed["']\s*,\s*["']fenced["']\s*,\s*["']replan_required["']\s*\]/,
    },
    { id: "jargon_advancement_engine", regex: /Advancement Engine/ },
    { id: "jargon_stage_run_request", regex: /StageRunRequest/ },
    { id: "jargon_accepted_formal_plan_binding", regex: /AcceptedFormalPlanBinding/ },
    { id: "jargon_bundle_exhaustion", regex: /BundleExhaustion/ },
    { id: "narrowed_bundle_label", regex: /实验与证据/ },
    { id: "narrowed_plan_label", regex: /验证计划/ },
    { id: "narrowed_target_task", regex: /实验任务/ },
    { id: "narrowed_target_artifact", regex: /实验产物/ },
  ];
  for (const [name, content] of Object.entries(files)) {
    for (const rule of rules) {
      if (rule.regex.test(content)) {
        findings.push(`${name}:${rule.id}`);
      }
    }
  }
  return findings;
}

test("D24 WritingRequest pagination preserves appended pages across parent snapshot polling refreshes", () => {
  const { mergeWritingAssetsInventory } = loadDeclarations(
    "../src/WritingRequest.tsx",
    ["mergeWritingAssetsInventory"],
  );
  assert.equal(
    typeof mergeWritingAssetsInventory,
    "function",
    "WritingRequest.tsx must export mergeWritingAssetsInventory to protect appended pages from polling resets",
  );

  const mkItem = (idx) => ({
    version_ref: `asset_v${idx}`,
    content_hash: `hash_${idx}`,
    version_number: 1,
    display_name: `doc-${idx}.md`,
  });

  // Page 1 initially loaded from snapshot (offset 0, limit 2, total 5, has_more true)
  const page1Initial = {
    revision: 10,
    inventory_revision: 7,
    offset: 0,
    limit: 2,
    total_count: 5,
    has_more: true,
    items: [mkItem(1), mkItem(2)],
  };

  // User clicked "更多材料" twice so inventory now holds items 1..5 and has_more=false
  const afterPagination = {
    ...page1Initial,
    has_more: false,
    items: [mkItem(1), mkItem(2), mkItem(3), mkItem(4), mkItem(5)],
  };

  // Parent polling arrives with a newer snapshot revision (12) carrying only page 1 (same inventory_revision 7)
  const polledPage1 = {
    revision: 12,
    inventory_revision: 7,
    offset: 0,
    limit: 2,
    total_count: 5,
    has_more: true,
    items: [mkItem(1), mkItem(2)],
  };

  const merged = mergeWritingAssetsInventory(afterPagination, polledPage1, false);
  assert.deepEqual(
    Array.from(merged.items.map((item) => item.version_ref)),
    ["asset_v1", "asset_v2", "asset_v3", "asset_v4", "asset_v5"],
    "parent polling refresh must preserve appended pages in exact order",
  );
  assert.equal(merged.has_more, false, "exhausted pagination must not reset back to has_more=true on poll");
  assert.equal(merged.revision, 12);

  // Stale out-of-order poll (older revision 9) must also never wipe appended pages
  const stalePoll = { ...polledPage1, revision: 9 };
  const afterStale = mergeWritingAssetsInventory(merged, stalePoll, false);
  assert.equal(afterStale.items.length, 5);
  assert.equal(afterStale.revision, 12);

  // Scope switch or genuine inventory_revision change resets cleanly to fresh page 1
  const newInventory = { ...polledPage1, revision: 13, inventory_revision: 8, items: [mkItem(10), mkItem(11)] };
  const afterNewInventory = mergeWritingAssetsInventory(merged, newInventory, false);
  assert.deepEqual(Array.from(afterNewInventory.items.map((i) => i.version_ref)), ["asset_v10", "asset_v11"]);
  assert.equal(afterNewInventory.has_more, true);

  const afterScopeChange = mergeWritingAssetsInventory(merged, polledPage1, true);
  assert.deepEqual(Array.from(afterScopeChange.items.map((i) => i.version_ref)), ["asset_v1", "asset_v2"]);

  // Ensure WritingRequest.tsx no longer blindly executes setInventory(assets) on poll
  const writingSrc = readFileSync(new URL("../src/WritingRequest.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(writingSrc, /useEffect\(\(\)\s*=>\s*\{\s*setInventory\(assets\);\s*\},\s*\[assets\]\)/);
});

test("Bundle escalation is promoted to primary result sections with neutral semantics (never folded or red failure)", () => {
  const { mapStageCoreResult, BundleSkeletonStrip } = loadDeclarations(
    "../src/ResearchOverview.tsx",
    ["dispositionNames", "record", "text", "rows", "pick", "mapStageCoreResult", "BundleSkeletonStrip"],
  );
  assert.equal(typeof mapStageCoreResult, "function");

  const mapped = mapStageCoreResult({
    stage: "bundle",
    status: "report_accepted",
    epoch: 1,
    source: {},
    reason: null,
    content: {
      disposition: "close_bundle",
      formal_plan_ref: "plan_1",
      brief_reports: [{ brief_key: "b1", execution: "partial", note: "Data slice missing" }],
      notes: "Closing bundle cleanly.",
      target_outcomes: [
        { target_ref: "t1", label: "Baseline check", status: "semantic_barrier", summary: "Label mismatch" },
      ],
      escalation: {
        kind: "scope_adjustment",
        reason: "Primary corpus lacks required annotations.",
        details: "Suggest narrowing scope or acquiring supplemental corpus.",
      },
    },
  });

  // Escalation MUST be in primary sections, NOT demoted to supplementary
  assert.equal("escalation" in mapped.supplementary, false, "escalation must not stay folded in supplementary");
  const escSection = mapped.sections.find(
    (section) =>
      section.items.some(
        (item) =>
          (item.text && item.text.includes("Primary corpus lacks required annotations.")) ||
          (item.title && item.title.includes("Primary corpus lacks required annotations.")),
      ),
  );
  assert.ok(escSection, "escalation must be promoted into primary sections");
  assert.doesNotMatch(escSection.label, /失败|错误|报错/, "escalation label must remain neutral");

  // BundleSkeletonStrip renders 4+2 distribution & neutral escalation in timeline primary area
  assert.equal(typeof BundleSkeletonStrip, "function", "BundleSkeletonStrip must be defined in ResearchOverview.tsx");
  const html = renderToStaticMarkup(
    React.createElement(BundleSkeletonStrip, {
      bundleSummary: {
        total: 4,
        counts: {
          committed: 1,
          semantic_barrier: 1,
          technical_blocker: 0,
          cancelled: 1,
          running: 1,
          pending: 0,
        },
        report_accepted: true,
        skipped: false,
        escalation: {
          kind: "scope_adjustment",
          reason: "Primary corpus lacks required annotations.",
          details: "Suggest narrowing scope.",
        },
        notes: "Closing bundle cleanly.",
      },
    }),
  );
  assert.match(html, /Primary corpus lacks required annotations\./);
  assert.match(html, /data-tone="neutral"/);
  assert.doesNotMatch(html, /data-blocked="true"|timeline-target-blocker|%/);
});

test("Goal background is extracted and rendered across StatusHome, QuestGoalEvolution, ReturnSummary, and GoalHistory (and cleanly omitted when empty)", () => {
  const { completionCardCopy } = loadDeclarations("../src/StatusHome.tsx", ["completionCardCopy"]);
  const withBg = completionCardCopy({
    candidate_completion: {},
    goal_revision: {
      background: "Initial field-study context for longitudinal analysis.",
      goal: { goal: "Evaluate longitudinal trend", completion_criteria: "Cover 3 cohorts" },
    },
  });
  assert.equal(withBg.background, "Initial field-study context for longitudinal analysis.");

  const emptyBg = completionCardCopy({
    candidate_completion: {},
    goal_revision: {
      background: "   ",
      goal: { goal: "Evaluate longitudinal trend", completion_criteria: "Cover 3 cohorts", background: "" },
    },
  });
  assert.equal(emptyBg.background, null);

  // QuestGoalEvolution renders non-empty background and omits empty background
  const { historyRows, GoalRows, resolveGoalBackground } = loadDeclarations(
    "../src/QuestGoalEvolution.tsx",
    ["resolveGoalBackground", "historyRows", "GoalRows"],
  );
  assert.equal(typeof resolveGoalBackground, "function");
  const rows = historyRows({
    offset: 0,
    next_offset: null,
    items: [
      {
        goal_revision_ref: "goal_rev_0",
        sequence: 0,
        background: "Initial corpus context.",
        goal: { goal: "Goal v1", completion_criteria: "Criteria v1" },
      },
      {
        goal_revision_ref: "goal_rev_1",
        sequence: 1,
        background: "",
        goal: { goal: "Goal v2", completion_criteria: "Criteria v2" },
      },
    ],
  });
  assert.equal(rows[0].background, "Initial corpus context.");
  assert.equal(rows[1].background, null);

  const evolutionHtml = renderToStaticMarkup(
    React.createElement(GoalRows, { rows, current: "goal_rev_1" }),
  );
  assert.match(evolutionHtml, /研究背景/);
  assert.match(evolutionHtml, /Initial corpus context\./);
  const emptyOnlyHtml = renderToStaticMarkup(
    React.createElement(GoalRows, { rows: [rows[1]], current: "goal_rev_1" }),
  );
  assert.doesNotMatch(emptyOnlyHtml, /研究背景/);

  // ReturnSummary & GoalHistory in main.tsx wire background
  const mainSrc = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(mainSrc, /quest\.background|resolveGoalBackground\(quest/);
  assert.match(mainSrc, /revision\.background|resolveGoalBackground\(revision/);
});

test("No fake completion rate, canonical 4+2 bundle counts, and 5 distinct objective phase states", () => {
  const { summarizeBundleTargetCounts, researchProductCopy, bundleFactRows, activityStatusCopy } =
    loadDeclarations("../src/main.tsx", [
      "isRunBlocked",
      "canonicalBundleTargetStatus",
      "summarizeBundleTargetCounts",
      "formatBundleTargetDistributionText",
      "researchProductCopy",
      "bundleFactRows",
      "activityStatusCopy",
    ]);

  assert.equal(typeof summarizeBundleTargetCounts, "function", "main.tsx must compute canonical 4+2 counts");

  const bundleStage = {
    eligibility: { status: "eligible", cycle_ref: "cycle_1", formal_plan_ref: "plan_1" },
    stage_run_request: { request_ref: "req_1", status: "issued" },
    run: { run_ref: "run_1", status: "running" },
    disposition: { status: "in_progress", report_disposition: null },
    target_graph: {
      status: "accepted",
      graph_ref: "graph_1",
      frontier: ["t_pending"],
      targets: [
        { target_ref: "t_commit", target_key: "k1", status: "committed", spec_hash: "h1", dependency_refs: [] },
        { target_ref: "t_sem", target_key: "k2", status: "semantic_barrier", spec_hash: "h2", dependency_refs: [] },
        { target_ref: "t_tech", target_key: "k3", status: "technical_blocker", spec_hash: "h3", dependency_refs: [] },
        { target_ref: "t_cancel", target_key: "k4", status: "cancelled", spec_hash: "h4", dependency_refs: [] },
        { target_ref: "t_run", target_key: "k5", status: "running", spec_hash: "h5", dependency_refs: [] },
        { target_ref: "t_pending", target_key: "k6", status: "pending", spec_hash: "h6", dependency_refs: [] },
      ],
    },
    target_commits: [{ target_ref: "t_commit", commit_ref: "c1", target_spec_hash: "h1" }],
    baseline_pool: [],
    stage_commit: null,
  };

  const counts = summarizeBundleTargetCounts(bundleStage);
  assert.deepEqual({ ...counts }, {
    committed: 1,
    semantic_barrier: 1,
    technical_blocker: 1,
    cancelled: 1,
    running: 1,
    pending: 1,
  });

  const product = researchProductCopy({ kind: "Bundle", projection: bundleStage });
  assert.doesNotMatch(product.title + product.detail, /5 个研究目标仍未形成最终结果|1\/6|%/);
  assert.match(product.detail, /科学障碍 1/);
  assert.match(product.detail, /执行遇阻 1/);
  assert.match(product.detail, /已取消 1/);

  const factRows = bundleFactRows(bundleStage, "target-closure");
  const closureRow = factRows.find((row) => row.slot === "target-closure");
  assert.ok(closureRow);
  assert.doesNotMatch(closureRow.title, /已完成 1\/6/);
  assert.notEqual(closureRow.status, "partial_blocked");

  assert.equal(activityStatusCopy("semantic_barrier"), "遇到科学障碍");
  assert.equal(activityStatusCopy("technical_blocker"), "执行遇阻");
  assert.equal(activityStatusCopy("cancelled"), "已取消");

  // StatusHome state map must distinguish all 5 objective phase states
  const { states } = loadDeclarations("../src/StatusHome.tsx", ["states"]);
  for (const key of [
    "running",
    "awaiting_bundle_synthesis",
    "awaiting_reasoning",
    "awaiting_quest_completion",
    "completed",
  ]) {
    assert.ok(typeof states[key] === "string" && states[key].length > 0, `StatusHome missing state label for ${key}`);
  }
  assert.notEqual(states.awaiting_quest_completion, states.completed);
});

test("Frontend general-research copy & protocol-jargon gate passes (with negative self-check)", () => {
  // Negative self-check: dirty samples MUST be intercepted by the gate.
  const dirty = scanFrontendCopyGates({
    "dirty.tsx":
      'const bad = ["blocked", "failed", "fenced", "replan_required"]; ' +
      '"由 Advancement Engine 签发 StageRunRequest 和 AcceptedFormalPlanBinding 的 BundleExhaustion 实验与证据 验证计划 实验任务 实验产物"',
  });
  assert.equal(dirty.length, 9, `scanner must catch all 9 dirty patterns, caught: ${dirty.join(",")}`);

  // Actual frontend consumer files must pass clean.
  const targetFiles = [
    "Spectrum.tsx",
    "StatusHome.tsx",
    "ResearchOverview.tsx",
    "runtimeAlerts.ts",
    "main.tsx",
  ];
  const loaded = Object.fromEntries(
    targetFiles.map((name) => [
      name,
      readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8"),
    ]),
  );
  const violations = scanFrontendCopyGates(loaded);
  assert.deepEqual(violations, [], `Frontend copy/jargon/status violations found: ${violations.join(", ")}`);
});

test("Review P1 #1: workspace Bundle projection consumes homomorphic bundle_summary and canonical_status even when raw producer status is legacy blocked/running", () => {
  const { summarizeBundleTargetCounts, researchProductCopy, bundleFactRows } = loadDeclarations(
    "../src/main.tsx",
    [
      "isRunBlocked",
      "canonicalBundleTargetStatus",
      "summarizeBundleTargetCounts",
      "formatBundleTargetDistributionText",
      "researchProductCopy",
      "bundleFactRows",
    ],
  );

  // Realistic bundle_stage.query_current() payload where legacy `status` is still "running"/"blocked"/"ready"
  // while homomorphic `canonical_status` and `bundle_summary` carry exact 4+2 states.
  const realShapeBundle = {
    eligibility: { status: "eligible", cycle_ref: "cycle_1", formal_plan_ref: "plan_1" },
    stage_run_request: { request_ref: "req_1", status: "issued" },
    run: { run_ref: "run_1", status: "running" },
    disposition: { status: "partial_blocked", report_disposition: null },
    bundle_summary: {
      total: 4,
      counts: {
        committed: 1,
        semantic_barrier: 1,
        technical_blocker: 1,
        cancelled: 1,
        running: 0,
        pending: 0,
      },
      report_accepted: false,
      skipped: false,
      escalation: null,
      notes: null,
    },
    target_graph: {
      status: "accepted",
      graph_ref: "graph_1",
      frontier: [],
      targets: [
        { target_ref: "t_commit", target_key: "k1", status: "committed", canonical_status: "committed", spec_hash: "h1", dependency_refs: [] },
        { target_ref: "t_sem", target_key: "k2", status: "blocked", canonical_status: "semantic_barrier", spec_hash: "h2", dependency_refs: [] },
        { target_ref: "t_tech", target_key: "k3", status: "blocked", canonical_status: "technical_blocker", spec_hash: "h3", dependency_refs: [] },
        { target_ref: "t_cancel", target_key: "k4", status: "running", canonical_status: "cancelled", spec_hash: "h4", dependency_refs: [] },
      ],
    },
    target_commits: [{ target_ref: "t_commit", commit_ref: "c1", target_spec_hash: "h1" }],
    baseline_pool: [],
    stage_commit: null,
  };

  // Both with bundle_summary present AND when falling back to target.canonical_status alone:
  const expected = {
    committed: 1,
    semantic_barrier: 1,
    technical_blocker: 1,
    cancelled: 1,
    running: 0,
    pending: 0,
  };
  assert.deepEqual({ ...summarizeBundleTargetCounts(realShapeBundle) }, expected);
  assert.deepEqual(
    { ...summarizeBundleTargetCounts({ ...realShapeBundle, bundle_summary: null }) },
    expected,
    "fallback counting must read canonical_status instead of misclassifying legacy blocked/running as pending/running",
  );

  const product = researchProductCopy({ kind: "Bundle", projection: realShapeBundle });
  assert.match(product.detail, /已交付 1/);
  assert.match(product.detail, /科学障碍 1/);
  assert.match(product.detail, /执行遇阻 1/);
  assert.match(product.detail, /已取消 1/);
  assert.doesNotMatch(product.detail, /运行中|待启动/);

  const factRows = bundleFactRows(realShapeBundle, "target-closure");
  const closureRow = factRows.find((row) => row.slot === "target-closure");
  assert.ok(closureRow);
  assert.equal(closureRow.status, "settled");
});

test("Review P1 #2: WritingRequest pagination blocks cross-revision page splicing in both poll/response orders", () => {
  const { appendWritingAssetsPage } = loadDeclarations("../src/WritingRequest.tsx", [
    "appendWritingAssetsPage",
  ]);
  assert.equal(
    typeof appendWritingAssetsPage,
    "function",
    "WritingRequest.tsx must export appendWritingAssetsPage enforcing 3-way inventory_revision match",
  );

  const mkItem = (id) => ({
    version_ref: `asset_${id}`,
    content_hash: `hash_${id}`,
    version_number: 1,
    display_name: `file-${id}.md`,
  });

  // Case A: normal same-revision pagination (req=7, cur=7, next=7) appends page 3 cleanly
  const rev7Pages12 = {
    revision: 10,
    inventory_revision: 7,
    offset: 0,
    limit: 2,
    total_count: 6,
    has_more: true,
    items: [mkItem("r7_1"), mkItem("r7_2"), mkItem("r7_3"), mkItem("r7_4")],
  };
  const rev7Page3 = {
    revision: 10,
    inventory_revision: 7,
    offset: 4,
    limit: 2,
    total_count: 6,
    has_more: false,
    items: [mkItem("r7_5"), mkItem("r7_6")],
  };
  const appended = appendWritingAssetsPage(rev7Pages12, rev7Page3, 7);
  assert.deepEqual(
    Array.from(appended.items.map((i) => i.version_ref)),
    ["asset_r7_1", "asset_r7_2", "asset_r7_3", "asset_r7_4", "asset_r7_5", "asset_r7_6"],
  );
  assert.equal(appended.has_more, false);
  assert.equal(appended.offset, 0);

  // Case B: poll arrived FIRST with rev 8 page 1, THEN page-3 request (started at rev 7) returns rev 8 page 3.
  // Must NOT splice rev 8 page 3 onto rev 8 page 1 (which would skip page 2 and deadlock offset).
  const rev8Page1 = {
    revision: 12,
    inventory_revision: 8,
    offset: 0,
    limit: 2,
    total_count: 7,
    has_more: true,
    items: [mkItem("r8_1"), mkItem("r8_2")],
  };
  const rev8Page3 = {
    revision: 12,
    inventory_revision: 8,
    offset: 4,
    limit: 2,
    total_count: 7,
    has_more: true,
    items: [mkItem("r8_5"), mkItem("r8_6")],
  };
  const afterPollFirst = appendWritingAssetsPage(rev8Page1, rev8Page3, 7);
  assert.deepEqual(
    Array.from(afterPollFirst.items.map((i) => i.version_ref)),
    ["asset_r8_1", "asset_r8_2"],
    "must not append rev-7-offset page 3 onto rev-8 page 1",
  );
  assert.equal(afterPollFirst.inventory_revision, 8);

  // Case C: page-3 response arrived FIRST with rev 8, BEFORE poll updated current (still rev 7).
  // Must NOT splice rev-8 page 3 into rev-7 pages 1-2 or overwrite inventory_revision to 8.
  const afterPageFirst = appendWritingAssetsPage(rev7Pages12, rev8Page3, 7);
  assert.deepEqual(
    Array.from(afterPageFirst.items.map((i) => i.version_ref)),
    ["asset_r7_1", "asset_r7_2", "asset_r7_3", "asset_r7_4"],
    "must not splice rev-8 page 3 into rev-7 pages 1-2",
  );
  assert.equal(afterPageFirst.inventory_revision, 7, "must not stamp rev 8 onto mixed rev-7 list");

  // Case D: stale rev-7 page-3 response arriving after poll moved current to rev 8.
  const afterStaleOld = appendWritingAssetsPage(rev8Page1, rev7Page3, 7);
  assert.deepEqual(Array.from(afterStaleOld.items.map((i) => i.version_ref)), ["asset_r8_1", "asset_r8_2"]);
});

test("Review P1 #3: ExperimentLogs translates all underlying Harness execution statuses and never leaks raw enums", () => {
  const { targetStatus } = loadDeclarations("../src/ExperimentLogs.tsx", [
    "EXECUTION_STATUS_LABELS",
    "TARGET_STATUS_LABELS",
    "targetStatus",
  ]);
  assert.equal(typeof targetStatus, "function");

  const baseTarget = {
    target_ref: "t1",
    target_key: "k1",
    spec_hash: "h1",
    dependency_refs: [],
    status: "running",
    canonical_status: "running",
  };

  // All 7 valid ar_harness_runs.status values must translate to natural Chinese (never raw English)
  for (const [raw, expected] of [
    ["admitting", "准备启动"],
    ["admitted", "待启动"],
    ["running", "运行中"],
    ["suspended", "已暂停"],
    ["executed", "已结束"],
    ["failed", "执行失败"],
    ["revoked", "已替换"],
  ]) {
    assert.equal(targetStatus(baseTarget, raw), expected, `executionStatus=${raw} must translate cleanly`);
  }

  // Unknown executionStatus must fall back neutrally, never echoing raw enum
  const unknownExec = targetStatus(baseTarget, "unexpected_raw_enum");
  assert.equal(unknownExec, "状态待确认");
  assert.doesNotMatch(unknownExec, /unexpected_raw_enum/);

  // Without executionStatus, Target research status reads canonical_status first and falls back neutrally
  assert.equal(
    targetStatus({ ...baseTarget, status: "blocked", canonical_status: "semantic_barrier", blocker: { code: "target_semantic_change_required" } }),
    "遇到科学障碍",
  );
  assert.equal(
    targetStatus({ ...baseTarget, status: "running", canonical_status: "cancelled" }),
    "已取消",
  );
  assert.equal(
    targetStatus({ ...baseTarget, status: "unknown_protocol_enum", canonical_status: undefined }),
    "状态待确认",
  );
});
