import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
import { mergeOverviewTimelineTargets, targetResearchFacts } from "../src/targetResearchFacts.ts";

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
  const context = {
    exports: {},
    module: { exports: {} },
    React,
    useState: React.useState,
    useRef: React.useRef,
    useEffect: React.useEffect,
    ...extraContext,
  };
  runInNewContext(code, context, { filename: url.pathname });
  return Object.fromEntries(
    wantedNames.map((name) => [name, context[name] ?? context.exports[name]]),
  );
}

function relativeLuminance(hex) {
  const clean = hex.replace("#", "");
  const rgb = [0, 2, 4].map((i) => parseInt(clean.slice(i, i + 2), 16) / 255);
  const lin = rgb.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
}

function contrastRatio(fgHex, bgHex) {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

test("ResearchLibrary wires refreshRevision with soft-refresh and renders Route-B counts, summary_source, directory breadcrumbs, and folded technical details", () => {
  const src = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");

  // 1. refreshRevision MUST be included in the fetch effect dependency array
  assert.match(
    src,
    /\[[^\]]*refreshRevision[^\]]*\]/,
    "ResearchLibrary useEffect must depend on refreshRevision so parent refreshes reload content",
  );

  // 2. Directory breadcrumbs & byte formatting helpers must exist and behave accurately
  const { buildDirectoryBreadcrumbs, formatByteSize, describeSummarySource, describeCustody, describeAccessPathOmittedReason } =
    loadDeclarations("../src/ResearchLibrary.tsx", [
      "buildDirectoryBreadcrumbs",
      "formatByteSize",
      "describeSummarySource",
      "describeCustody",
      "describeAccessPathOmittedReason",
    ]);

  assert.equal(typeof buildDirectoryBreadcrumbs, "function", "buildDirectoryBreadcrumbs must be defined");
  const rootCrumbs = buildDirectoryBreadcrumbs("训练代码仓", null);
  assert.equal(rootCrumbs.length, 1);
  assert.equal(rootCrumbs[0].entryPath, null);
  assert.equal(rootCrumbs[0].isCurrent, true);

  const deepCrumbs = buildDirectoryBreadcrumbs("训练代码仓", "src/models/vit");
  assert.deepEqual(
    Array.from(deepCrumbs.map((c) => ({ label: c.label, entryPath: c.entryPath, isCurrent: c.isCurrent }))),
    [
      { label: "训练代码仓", entryPath: null, isCurrent: false },
      { label: "src", entryPath: "src", isCurrent: false },
      { label: "models", entryPath: "src/models", isCurrent: false },
      { label: "vit", entryPath: "src/models/vit", isCurrent: true },
    ],
  );

  assert.equal(typeof formatByteSize, "function", "formatByteSize must be defined");
  assert.equal(formatByteSize(512), "512 B");
  assert.equal(formatByteSize(2048), "2.0 KB");
  assert.equal(formatByteSize(5 * 1024 * 1024), "5.00 MB");

  assert.equal(typeof describeSummarySource, "function", "describeSummarySource must be defined");
  assert.match(describeSummarySource("reasoning", "zh"), /研究判断/);
  assert.match(describeSummarySource("objective", "zh"), /问题目标/);

  assert.equal(typeof describeCustody, "function", "describeCustody must be defined");
  assert.match(describeCustody("linked_local", "zh"), /本地外链|linked_local/);

  assert.equal(typeof describeAccessPathOmittedReason, "function", "describeAccessPathOmittedReason must be defined");
  assert.match(describeAccessPathOmittedReason("subtree_exceeds_limit", "zh"), /子目录/);

  // 3. ResearchLibrary must display Route-B 3 topology counts & summary_source & directory metadata fields
  for (const field of ["source_count", "derived_count", "reference_count", "summary_source", "subtree_bytes", "custody", "access_path_omitted_reason"]) {
    assert.ok(src.includes(field), `ResearchLibrary.tsx must consume and display ${field}`);
  }
  assert.match(src, /返回上一级目录|上级目录/, "Directory browser must expose a parent-directory navigation control");
  assert.match(src, /<summary>.*技术详情.*<\/summary>/, "Card bottom raw JSON must be folded inside 技术详情");
});

test("AuthoritativeBlock card locks ALL actions on the same block card during submission and blocks synchronous double-click re-entry", async () => {
  const { createBlockCardLockController } = loadDeclarations("../src/runtimeAlerts.ts", [
    "createBlockCardLockController",
  ]);
  assert.equal(
    typeof createBlockCardLockController,
    "function",
    "runtimeAlerts.ts must export createBlockCardLockController for whole-card authoritative block locking",
  );

  const lock = createBlockCardLockController();
  const block1 = "target:t1:target_rejection_limit_reached";
  const block2 = "resource:provider:codex:default:rate_limited";

  assert.equal(lock.isCardLocked(block1), false);
  assert.equal(lock.isActionPending(block1, "acknowledge_and_continue"), false);

  // Acquiring action A locks the entire block1 card (including sibling actions)
  assert.equal(lock.tryAcquire(block1, "acknowledge_and_continue"), true);
  assert.equal(lock.isCardLocked(block1), true);
  assert.equal(lock.isActionPending(block1, "acknowledge_and_continue"), true);
  assert.equal(lock.isActionPending(block1, "reset_retry_budget"), false);

  // Re-entry on same action OR sibling action on same card MUST be synchronously rejected
  assert.equal(lock.tryAcquire(block1, "acknowledge_and_continue"), false);
  assert.equal(lock.tryAcquire(block1, "reset_retry_budget"), false);

  // A different block card stays independent and usable
  assert.equal(lock.isCardLocked(block2), false);
  assert.equal(lock.tryAcquire(block2, "reset_retry_budget"), true);
  assert.equal(lock.isCardLocked(block2), true);

  // Releasing block1 unlocks block1 only
  lock.release(block1);
  assert.equal(lock.isCardLocked(block1), false);
  assert.equal(lock.isCardLocked(block2), true);

  // Both StatusHome and RootConversations must disable sibling buttons using whole-card lock (not single block_id:action key)
  const statusHomeSrc = readFileSync(new URL("../src/StatusHome.tsx", import.meta.url), "utf8");
  const rootConvSrc = readFileSync(new URL("../src/RootConversations.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(
    statusHomeSrc,
    /disabled=\{unlockBusyKey === `\$\{block\.block_id\}:\$\{action\}`\}/,
    "StatusHome must lock the entire authoritative block card, not just a single button",
  );
  assert.doesNotMatch(
    rootConvSrc,
    /disabled=\{unlockBusyKey === `\$\{block\.block_id\}:\$\{action\}`\}/,
    "RootConversations must lock the entire authoritative block card, not just a single button",
  );
});

test("High-risk and general capability authorizations in HumanCollaboration match real backend contracts, use pure natural language, and fold raw JSON into 技术详情", () => {
  const { describeHighRiskAuthorization, HumanResponseReview, OptionalNote } = loadDeclarations(
    "../src/HumanCollaboration.tsx",
    ["isRecord", "describeHighRiskAuthorization", "HumanResponseReview", "OptionalNote"],
    {
      durationLabel: (s) => `${s} 秒`,
    },
  );

  assert.equal(
    typeof describeHighRiskAuthorization,
    "function",
    "HumanCollaboration.tsx must define describeHighRiskAuthorization for natural-language authorization summaries",
  );

  // 1. Real backend single-Target high-risk contract (bundle_contract.py:139 + semantic_owner_gateway.py:1815)
  const realHighRiskAuth = {
    capability: "execute_high_risk_target",
    scope: {
      authorization_mode: "single_target",
      quest_ref: "q_real_1",
      stage_request_ref: "sr_real_1",
      graph_ref: "g_real_1",
      target_ref: "t_real_1",
      target_spec_hash: "a".repeat(64),
    },
  };
  const realHighRiskRequest = {
    request_ref: "hr_demo_001",
    revision: 2,
    obligation: "请决定是否批准本次高风险单次研究任务执行授权。",
    target_assertion: {
      schema_ref: "meta-research/root-agent-human-request-target/v1",
      help_context: {
        background: "当前工作来自已接受的研究计划。\n实验目的：全队列 4 卡消融验证。\n约束：仅写入受控产物目录，不改原始数据集。",
        problem: "当前精确工作被标记为高风险，执行前需单次授权。",
        requested_delivery: "请决定为当前精确工作授予或拒绝单次执行授权。",
        impact: "授权并通过精确绑定检查后可恢复当前工作；其他独立普通工作继续推进。",
      },
    },
  };

  const describedHighRisk = describeHighRiskAuthorization(realHighRiskAuth, realHighRiskRequest);
  assert.equal(describedHighRisk.tagLabel, "高风险单次授权");
  assert.equal(describedHighRisk.capabilityLabel, "高风险单次研究任务执行");
  assert.ok(describedHighRisk.scopePoints.some((p) => p.includes("全队列 4 卡消融验证")), "Must surface help_context.background from real request");
  assert.ok(describedHighRisk.scopePoints.some((p) => p.includes("高风险，执行前需单次授权")), "Must surface help_context.problem");
  assert.ok(describedHighRisk.ifApproved.includes("其他独立普通工作继续推进") || describedHighRisk.scopePoints.some((p) => p.includes("其他独立普通工作继续推进")));
  // Must NOT fabricate missing duration/destination/exclusions
  assert.ok(!describedHighRisk.scopePoints.some((p) => /授权时限|明确排除项|作用对象/.test(p)));

  // 2. Real backend general capability_authorization contract
  const generalAuth = {
    capability: "external_network_access",
    scope: {
      schema_ref: "meta-research/root-human-request-capability-scope/v1",
      destination: "api.arxiv.org",
      duration: "1 小时",
      exclusions: ["禁止上传本地样本"],
    },
  };
  const describedGeneral = describeHighRiskAuthorization(generalAuth, {
    obligation: "需访问公开文献元数据接口以补齐引用核验。",
  });
  assert.equal(describedGeneral.tagLabel, "专项能力授权", "General capability authorization must NOT be mislabeled as 高风险单次授权");
  assert.equal(describedGeneral.capabilityLabel, "受控外部网络访问");
  assert.ok(describedGeneral.scopePoints.some((p) => p.includes("api.arxiv.org")));
  assert.ok(describedGeneral.scopePoints.some((p) => p.includes("1 小时")));
  assert.ok(describedGeneral.scopePoints.some((p) => p.includes("禁止上传本地样本")));
  assert.doesNotMatch(describedGeneral.ifDeclined, /本次高风险单次任务/, "General capability decline consequence must not claim high-risk single target");

  // Render HumanResponseReview statically with REAL contract and verify raw JSON & 64-hex hash stay strictly inside <details>技术详情</details>
  const html = renderToStaticMarkup(
    React.createElement(HumanResponseReview, {
      request: realHighRiskRequest,
      response: {
        decision: "provided",
        note: "仅允许在独立工位执行本次消融。",
        facts: { authorization: realHighRiskAuth },
      },
      pending: false,
      onClose: () => {},
      onConfirm: () => {},
    }),
  );

  assert.match(html, /高风险单次研究任务执行/, "Natural-language authorization heading must appear in primary review view");
  assert.match(html, /全队列 4 卡消融验证/, "Real help_context background must appear in primary view");
  const outsideDetails = html.replace(/<details[\s\S]*?<\/details>/g, "");
  assert.doesNotMatch(
    outsideDetails,
    /"capability"|"target_spec_hash"|execute_high_risk_target|aaaaaaaaaaaaaaaa/,
    "Raw authorization JSON, protocol keys, and 64-hex target_spec_hash must be folded inside 技术详情",
  );
  assert.match(html, /<details[^>]*>\s*<summary>技术详情<\/summary>[\s\S]*execute_high_risk_target[\s\S]*<\/details>/);

  // PermissionForm must use authDescription.tagLabel instead of hardcoded 高风险单次授权
  const hcSrc = readFileSync(new URL("../src/HumanCollaboration.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(hcSrc, /<span className="hc-auth-tag">高风险单次授权<\/span>/, "PermissionForm must render dynamic tagLabel, not hardcoded 高风险单次授权");

  // OptionalNote must pass disabled prop through to textarea
  const disabledNoteHtml = renderToStaticMarkup(
    React.createElement(OptionalNote, {
      value: "test",
      onChange: () => {},
      placeholder: "remark",
      disabled: true,
    }),
  );
  assert.match(disabledNoteHtml, /<textarea[^>]*disabled=""/, "OptionalNote must disable textarea when disabled=true");
});

test("Timeline 4+2 terminal statuses keep semantic_barrier neutral (never red error) and surface exact metrics truncation", () => {
  const merged = mergeOverviewTimelineTargets({
    overviewTargets: [
      {
        target_ref: "t_commit",
        target_key: "baseline_eval",
        status: "committed",
        metrics_rows: [
          {
            method_label: "Method-A",
            metrics: [{ key: "F1", value_text: "0.8500" }],
            verdict: "优于对照",
          },
        ],
        metrics_rows_total: 7,
        metrics_rows_truncated: true,
      },
      {
        target_ref: "t_sem",
        target_key: "split_alignment",
        status: "semantic_barrier",
        blocker: { code: "target_semantic_change_required", summary_zh: "对照组标签分布与假设前提不一致" },
      },
      {
        target_ref: "t_tech",
        target_key: "cuda_run",
        status: "technical_blocker",
        blocker: { code: "target_worker_crash", summary_zh: "运行进程意外退出" },
      },
      {
        target_ref: "t_cancel",
        target_key: "redundant_branch",
        status: "cancelled",
        blocker: { code: "target_cancelled", summary_zh: "已被更优路线替代" },
      },
      {
        target_ref: "t_auth_wait",
        target_key: "high_risk_sweep",
        status: "pending",
        blocker: { code: "target_high_risk_authorization_required", summary_zh: "等待人类批准高风险单次执行授权" },
      },
    ],
    graphTargets: [
      {
        target_ref: "t_auth_wait",
        target_key: "high_risk_sweep",
        status: "blocked",
        canonical_status: "pending",
        spec_hash: "h_auth",
        dependency_refs: [],
        blocker: { code: "target_high_risk_authorization_required", summary_zh: "等待人类批准高风险单次执行授权" },
      },
    ],
    cycleRef: "c1",
    questionRef: "q1",
    paused: false,
  });

  const byRef = Object.fromEntries(merged.map((t) => [t.ref, t]));
  assert.equal(byRef.t_commit.canonicalStatus, "committed");
  assert.equal(byRef.t_sem.canonicalStatus, "semantic_barrier");
  assert.equal(byRef.t_tech.canonicalStatus, "technical_blocker");
  assert.equal(byRef.t_cancel.canonicalStatus, "cancelled");
  // P1-02: pending + target_high_risk_authorization_required must stay pending (NOT red technical_blocker!)
  assert.equal(byRef.t_auth_wait.canonicalStatus, "pending");
  assert.equal(byRef.t_auth_wait.blocked, false);
  assert.match(byRef.t_auth_wait.status, /授权/);

  // targetResearchFacts must recognize canonical_status="semantic_barrier" cleanly
  const semFacts = targetResearchFacts({
    target_ref: "t_sem",
    target_key: "split_alignment",
    status: "blocked",
    canonical_status: "semantic_barrier",
    spec_hash: "h1",
    dependency_refs: [],
  });
  assert.equal(semFacts.technicalFailure, false);
  assert.match(semFacts.summary, /科学障碍|研究调整/);

  // TargetExactMetricsBlock must NOT paint semantic_barrier, cancelled, or pending auth-wait with red .timeline-target-blocker
  const { TargetExactMetricsBlock } = loadDeclarations("../src/ResearchOverview.tsx", [
    "TargetExactMetricsBlock",
  ]);
  const semHtml = renderToStaticMarkup(React.createElement(TargetExactMetricsBlock, { target: byRef.t_sem }));
  assert.match(semHtml, /科学障碍说明/);
  assert.doesNotMatch(semHtml, /class="timeline-target-blocker"|受阻说明/);

  const authWaitHtml = renderToStaticMarkup(React.createElement(TargetExactMetricsBlock, { target: byRef.t_auth_wait }));
  assert.doesNotMatch(authWaitHtml, /class="timeline-target-blocker"/, "High-risk authorization wait must NOT render red technical blocker box");
  assert.match(authWaitHtml, /等待人类批准高风险单次执行授权/);

  const techHtml = renderToStaticMarkup(React.createElement(TargetExactMetricsBlock, { target: byRef.t_tech }));
  assert.match(techHtml, /class="timeline-target-blocker"/);

  const commitHtml = renderToStaticMarkup(React.createElement(TargetExactMetricsBlock, { target: byRef.t_commit }));
  assert.match(commitHtml, /0\.8500/, "Exact trailing zeros must be preserved verbatim");
  // P2-01: Honest run-record count disclosing total, loaded, and currently displayed rows
  assert.match(commitHtml, /共 7 条运行记录，已载入 1 条，当前展示 1 条/, "Truncated backend metrics rows must disclose total, loaded, and displayed counts honestly");
});

test("Overview distinguishes awaiting_quest_completion from completed and QuestionTree folds hashes & protects child button keyboard activation", () => {
  const { describeQuestCompletionState } = loadDeclarations("../src/runtimeAlerts.ts", [
    "describeQuestCompletionState",
  ]);
  const { cycleRuntime } = loadDeclarations("../src/ResearchOverview.tsx", [
    "stageNames",
    "cycleRuntime",
  ], { describeQuestCompletionState });

  const baseSnapshot = {
    research_control: {
      status: "ready",
      foreground: {
        quest_ref: "q_1",
        question_ref: "qn_1",
        cycle_ref: "c_1",
        stage: "reasoning",
        status: "active",
        grant_status: "active",
        epoch: 1,
      },
      managed_runs: [],
    },
    reasoning_stage: {
      eligibility: { cycle_ref: "c_1", question_ref: "qn_1" },
      stage_run_request: { cycle_ref: "c_1", epoch: 1 },
      run: { run_ref: "r_1", status: "completed" },
    },
    quest_completion: {
      status: "ready",
      current: {
        context_ref: "qc_1",
        status: "awaiting_human",
        human_confirmation: { status: "preview_ready", preview: { status: "current" }, decision: null },
      },
    },
  };

  const pendingRuntime = cycleRuntime(baseSnapshot);
  assert.equal(pendingRuntime.state, "awaiting_quest_completion");
  assert.match(pendingRuntime.label, /待人类确认结题/);

  const endedRuntime = cycleRuntime({
    ...baseSnapshot,
    quest_completion: {
      status: "ready",
      current: {
        context_ref: "qc_1",
        status: "ended",
        human_confirmation: { status: "confirmed", preview: { status: "current" }, decision: { decision: "confirmed" } },
      },
    },
  });
  assert.equal(endedRuntime.state, "completed");
  assert.match(endedRuntime.label, /已完成/);

  // QuestionTree EvidenceInspector must fold 64-hex content_hash into 技术详情
  const { EvidenceInspector } = loadDeclarations("../src/QuestionTree.tsx", ["EvidenceInspector"]);
  const sha64 = "a".repeat(64);
  const evidenceHtml = renderToStaticMarkup(
    React.createElement(EvidenceInspector, {
      value: {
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
              content_hash: sha64,
              receipt: { receipt_ref: "ar_1" },
            },
          },
        ],
      },
    }),
  );
  assert.match(evidenceHtml, /临床队列基线表\.csv/);
  const outsideEvidenceDetails = evidenceHtml.replace(/<details[\s\S]*?<\/details>/g, "");
  assert.doesNotMatch(outsideEvidenceDetails, new RegExp(sha64), "64-hex hash must be folded inside 技术详情");
  assert.match(evidenceHtml, /<details[^>]*>\s*<summary>技术详情<\/summary>/);

  // QuestionTree keyboard handler must ignore Enter/Space fired on child buttons
  const treeSrc = readFileSync(new URL("../src/QuestionTree.tsx", import.meta.url), "utf8");
  assert.match(treeSrc, /event\.target\s*!==\s*event\.currentTarget/);

  // RootConversations must NOT key RootSessionTimeline on manualSelection (which remounts on scroll-up)
  const rootConvSrc = readFileSync(new URL("../src/RootConversations.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(rootConvSrc, /manualSelection \? "selected" : "current"/);
});

test("Global WCAG AA design tokens, focus contrast, and select:focus-visible coverage pass (with negative self-check)", () => {
  // Negative self-check: old failing tokens MUST fail WCAG AA / SC 1.4.11 checks
  assert.ok(contrastRatio("#6d788e", "#f4f6fb") < 4.5, "Old --ink-muted on mist was below AA 4.5:1");
  assert.ok(contrastRatio("#f27858", "#ffffff") < 3.0, "Old --focus coral on white was below SC 1.4.11 3.0:1");

  const shellCss = readFileSync(new URL("../src/shell.css", import.meta.url), "utf8");
  const token = (name) => {
    const m = shellCss.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`));
    assert.ok(m, `shell.css must define ${name}`);
    return m[1];
  };

  const ink = token("--ink");
  const inkMuted = token("--ink-muted");
  const mist = token("--mist");
  const paper = token("--paper");
  const focus = token("--focus");

  assert.ok(contrastRatio(ink, paper) >= 7.0, "--ink on paper must exceed AAA 7:1");
  assert.ok(contrastRatio(inkMuted, paper) >= 4.5, `--ink-muted (${inkMuted}) on paper must pass AA 4.5:1`);
  assert.ok(contrastRatio(inkMuted, mist) >= 4.5, `--ink-muted (${inkMuted}) on mist must pass AA 4.5:1`);
  assert.ok(contrastRatio(focus, paper) >= 3.0, `--focus (${focus}) on paper must pass SC 1.4.11 3.0:1`);
  assert.ok(contrastRatio(focus, mist) >= 3.0, `--focus (${focus}) on mist must pass SC 1.4.11 3.0:1`);

  // Global focus-visible rule must cover select elements
  assert.match(shellCss, /select:focus-visible/, "shell.css global focus-visible rule must cover <select>");

  // StatusHome CSS must style delivery confirmation card and distinguish awaiting_quest_completion vs completed
  const statusHomeCss = readFileSync(new URL("../src/status-home.css", import.meta.url), "utf8");
  assert.match(statusHomeCss, /\.status-home-delivery-card/, "status-home.css must style .status-home-delivery-card");
  assert.match(statusHomeCss, /awaiting_quest_completion/, "status-home.css must distinctly style awaiting_quest_completion");
  assert.match(statusHomeCss, /\[data-state=completed\]|\[data-state="completed"\]/, "status-home.css must distinctly style completed");

  // P1-08: StatusHome primary authoritative-block button hover must preserve dark background (not light surface-hover with white text)
  assert.match(
    statusHomeCss,
    /\.status-home\s+\.authoritative-block-actions\s+button:first-child:hover/,
    "status-home.css must explicitly preserve dark background on primary authoritative-block button hover",
  );
});

test("Post-review regressions: 5-state quest completion projection, library pagination race guard, and authoritative block 409/generation lock", () => {
  // P1-04: 5-state quest completion projection (never conflate rejected / stale / verifying / ended / awaiting)
  const { describeQuestCompletionState } = loadDeclarations("../src/runtimeAlerts.ts", [
    "describeQuestCompletionState",
  ]);
  assert.equal(typeof describeQuestCompletionState, "function", "runtimeAlerts.ts must export describeQuestCompletionState");

  const awaiting = describeQuestCompletionState({
    status: "awaiting_human_confirmation",
    human_confirmation: { status: "preview_ready", decision: null },
  });
  assert.equal(awaiting.phase, "awaiting");
  assert.equal(awaiting.cardState, "awaiting_quest_completion");

  const rejected = describeQuestCompletionState({
    status: "rejected",
    human_confirmation: { status: "rejected", decision: { decision: "rejected" } },
  });
  assert.equal(rejected.phase, "rejected");
  assert.notEqual(rejected.cardState, "advancing", "Rejected completion must NEVER display advancing/verifying state");
  assert.doesNotMatch(rejected.badgeText, /核验|归档/);

  const stale = describeQuestCompletionState({
    status: "stale",
    human_confirmation: { status: "stale", decision: null },
  });
  assert.equal(stale.phase, "stale");
  assert.notEqual(stale.cardState, "awaiting_quest_completion", "Stale completion must NOT display awaiting confirmation");

  const verifying = describeQuestCompletionState({
    status: "human_confirmed",
    human_confirmation: { status: "confirmed", decision: { decision: "confirmed" } },
  });
  assert.equal(verifying.phase, "verifying");
  assert.equal(verifying.cardState, "advancing");

  const ended = describeQuestCompletionState({
    status: "ended",
    human_confirmation: { status: "confirmed", decision: { decision: "confirmed" } },
  });
  assert.equal(ended.phase, "ended");
  assert.equal(ended.cardState, "completed");

  // P1-04 in cycleRuntime: rejected/stale fall back to foreground; confirmed-not-ended shows verifying; mismatched quest_ref ignored
  const { cycleRuntime } = loadDeclarations("../src/ResearchOverview.tsx", [
    "stageNames",
    "cycleRuntime",
  ], { describeQuestCompletionState });
  const baseSnap = {
    research_control: {
      status: "ready",
      foreground: { quest_ref: "q_active", question_ref: "qn_1", cycle_ref: "c_1", stage: "reasoning", status: "active", grant_status: "active", epoch: 1 },
      managed_runs: [],
    },
    reasoning_stage: {
      eligibility: { cycle_ref: "c_1", question_ref: "qn_1" },
      stage_run_request: { cycle_ref: "c_1", epoch: 1 },
      run: { run_ref: "r_1", status: "running" },
    },
  };
  assert.equal(
    cycleRuntime({ ...baseSnap, quest_completion: { status: "ready", current: { status: "human_confirmed", quest: { quest_ref: "q_active" }, human_confirmation: { status: "confirmed", decision: { decision: "confirmed" } } } } }).state,
    "advancing",
    "Confirmed-pending-verification completion must project advancing, not awaiting_quest_completion",
  );
  assert.equal(
    cycleRuntime({ ...baseSnap, quest_completion: { status: "ready", current: { status: "stale", quest: { quest_ref: "q_active" }, human_confirmation: { status: "stale", decision: null } } } }).state,
    "running",
    "Stale completion must fall back to active foreground stage",
  );
  assert.equal(
    cycleRuntime({ ...baseSnap, quest_completion: { status: "ready", current: { status: "ended", quest: { quest_ref: "q_older" }, human_confirmation: { status: "confirmed", decision: { decision: "confirmed" } } } } }).state,
    "running",
    "Ended completion from an older quest must NOT mark the active quest as completed",
  );

  // P1-05: ResearchLibrary must guard load-more against soft-refresh races with listVersionRef
  const libSrc = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");
  assert.match(libSrc, /listVersionRef/, "ResearchLibrary must track listVersionRef to invalidate stale pagination responses on refresh");
  assert.match(libSrc, /humanExpandedRef/, "ResearchLibrary must preserve expanded human pagination against background refreshRevision overwrites");

  // P1-06: Block submission handles 409 (null result) honestly and locks submitted generation; ReasoningFollowupDock applies POST view
  const statusHomeSrc = readFileSync(new URL("../src/StatusHome.tsx", import.meta.url), "utf8");
  const rootConvSrc = readFileSync(new URL("../src/RootConversations.tsx", import.meta.url), "utf8");
  const mainSrc = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(statusHomeSrc, /submittedBlockGens/, "StatusHome must retain submitted block generation lock until authority clears or advances it");
  assert.match(statusHomeSrc, /result === null/, "StatusHome must handle 409 (null result) without claiming submission succeeded");
  assert.match(rootConvSrc, /submittedBlockGens/, "RootConversations must retain submitted block generation lock until authority clears or advances it");
  assert.match(rootConvSrc, /result === null/, "RootConversations must handle 409 (null result) without claiming submission succeeded");
  assert.match(mainSrc, /const updated = await decideQuestCompletion/, "ReasoningFollowupDock must apply POST-returned QuestCompletionView immediately");
});
