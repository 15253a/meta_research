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
