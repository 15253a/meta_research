import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import {
  createBlockCardLockController,
  describeQuestCompletionState,
} from "../src/runtimeAlerts.ts";
import {
  mergeOverviewTimelineTargets,
  targetResearchFacts,
} from "../src/targetResearchFacts.ts";
import {
  buildDirectoryBreadcrumbs,
  describeAccessPathOmittedReason,
  describeCustody,
  describeHighRiskAuthorization,
  describeSummarySource,
  formatByteSize,
} from "../src/design-system/mr/semantic.ts";
import { contrastRatio } from "../src/design-system/lib/contrast.ts";

const SRC_ROOT = fileURLToPath(new URL("../src", import.meta.url));

function readSrc(relPath) {
  return readFileSync(join(SRC_ROOT, relPath), "utf8");
}

function listProductionFiles(dir, root = SRC_ROOT) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) {
      if (name === "specimen") continue;
      out.push(...listProductionFiles(full, root));
    } else if (name.endsWith(".ts") || name.endsWith(".tsx") || name.endsWith(".css")) {
      out.push({ rel: relative(root, full).replace(/\\/g, "/"), content: readFileSync(full, "utf8") });
    }
  }
  return out;
}

test("Production codebase has zero workbench-preview leftovers, zero raw HTML injection, and preserves >= 12px typography", () => {
  assert.equal(
    existsSync(join(SRC_ROOT, "design-system", "workbench-preview")),
    false,
    "workbench-preview dev directory must be deleted before #12b-2c handoff",
  );
  const viteConfig = readFileSync(new URL("../vite.config.ts", import.meta.url), "utf8");
  assert.doesNotMatch(viteConfig, /workbench-preview|PREVIEW_HTML|\/preview/, "vite.config.ts must not retain /preview route");

  const files = listProductionFiles(SRC_ROOT);
  assert.ok(files.length >= 50, `expected >= 50 production source files, found ${files.length}`);

  const findings = [];
  for (const { rel, content } of files) {
    if (/workbench-preview|design-system\/specimen/.test(content)) {
      findings.push(`${rel}:forbidden_preview_import`);
    }
    if (/dangerouslySetInnerHTML|rehype-raw|rehypeRaw/.test(content)) {
      findings.push(`${rel}:unsafe_html_rendering`);
    }
    if (/text-\[(?:[1-9]|10|11)px\]/.test(content)) {
      findings.push(`${rel}:sub_12px_font_class`);
    }
  }
  assert.deepEqual(findings, [], `Production static quality gate violations: ${findings.join(", ")}`);
});

test("ResearchLibrary wires refreshRevision, listVersionRef, humanExpandedRef, directory breadcrumbs, and Route-B metadata", () => {
  const libView = readSrc("features/research-library/ResearchLibraryView.tsx");
  const reader = readSrc("features/research-library/ResearchContentReader.tsx");
  const combined = `${libView}\n${reader}`;

  // refreshRevision soft-refresh + pagination race guard
  assert.match(libView, /refreshRevision/, "ResearchLibraryView must react to data.refreshRevision");
  assert.match(libView, /listVersionRef/, "ResearchLibraryView must guard pagination with listVersionRef");
  assert.match(libView, /humanExpandedRef/, "ResearchLibraryView must preserve expanded human pagination with humanExpandedRef");
  assert.match(libView, /visibilityBusyRef/, "ResearchLibraryView must guard visibility toggles against double-submit");

  // Pure helpers behavior
  const rootCrumbs = buildDirectoryBreadcrumbs("训练代码仓", null);
  assert.equal(rootCrumbs.length, 1);
  assert.equal(rootCrumbs[0].entryPath, null);
  assert.equal(rootCrumbs[0].isCurrent, true);

  const deepCrumbs = buildDirectoryBreadcrumbs("训练代码仓", "src/models/vit");
  assert.deepEqual(
    deepCrumbs.map((c) => ({ label: c.label, entryPath: c.entryPath, isCurrent: c.isCurrent })),
    [
      { label: "训练代码仓", entryPath: null, isCurrent: false },
      { label: "src", entryPath: "src", isCurrent: false },
      { label: "models", entryPath: "src/models", isCurrent: false },
      { label: "vit", entryPath: "src/models/vit", isCurrent: true },
    ],
  );

  assert.equal(formatByteSize(512), "512 B");
  assert.equal(formatByteSize(2048), "2.0 KB");
  assert.equal(formatByteSize(5 * 1024 * 1024), "5.00 MB");
  assert.match(describeSummarySource("reasoning"), /研究判断/);
  assert.match(describeSummarySource("objective"), /问题目标/);
  assert.match(describeCustody("linked_local"), /本地外链|linked_local/);
  assert.match(describeAccessPathOmittedReason("subtree_exceeds_limit"), /子目录/);

  for (const field of [
    "source_count",
    "derived_count",
    "reference_count",
    "summary_source",
    "subtree_bytes",
    "custody",
    "access_path_omitted_reason",
  ]) {
    assert.ok(combined.includes(field), `ResearchLibrary module must consume and surface ${field}`);
  }
  assert.match(reader, /返回上一级目录/, "ResearchContentReader must expose parent directory button");
  assert.match(libView, /技术详情/, "ResearchLibraryView must fold raw JSON inside 技术详情");
});

test("AuthoritativeBlock whole-card lock, 409 refresh handling, and generation persistence stay intact", () => {
  const lock = createBlockCardLockController();
  const block1 = "target:t1:target_rejection_limit_reached";
  const block2 = "resource:provider:codex:default:rate_limited";

  assert.equal(lock.tryAcquire(block1, "acknowledge_and_continue"), true);
  assert.equal(lock.isCardLocked(block1), true);
  assert.equal(lock.tryAcquire(block1, "acknowledge_and_continue"), false);
  assert.equal(lock.tryAcquire(block1, "reset_retry_budget"), false);
  assert.equal(lock.isCardLocked(block2), false);
  assert.equal(lock.tryAcquire(block2, "reset_retry_budget"), true);
  lock.release(block1);
  assert.equal(lock.isCardLocked(block1), false);
  assert.equal(lock.isCardLocked(block2), true);

  const hookSrc = readSrc("app/useAuthoritativeBlocks.ts");
  assert.match(hookSrc, /createBlockCardLockController/);
  assert.match(hookSrc, /submittedBlockGens/);
  assert.match(hookSrc, /result === null/, "useAuthoritativeBlocks must handle 409 (null result) honestly");
  assert.match(hookSrc, /该阻塞项状态已变化/);

  const cardListSrc = readSrc("features/overview/AuthoritativeBlockList.tsx");
  assert.match(cardListSrc, /data-submitting=/, "AuthoritativeBlockList must expose data-submitting attribute");
  assert.match(cardListSrc, /isCardLocked/, "AuthoritativeBlockList must lock the whole card");
});

test("High-risk vs general capability authorization contracts, key stability, Escape focus return, and OptionalNote disabled forwarding", () => {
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
        background: "全队列 4 卡消融验证。\n约束：仅写入受控产物目录，不改原始数据集。",
        problem: "当前精确工作被标记为高风险，执行前需单次授权。",
        requested_delivery: "请决定为当前精确工作授予或拒绝单次执行授权。",
        impact: "授权并通过精确绑定检查后可恢复当前工作；其他独立普通工作继续推进。",
      },
    },
  };

  const describedHighRisk = describeHighRiskAuthorization(realHighRiskAuth, realHighRiskRequest);
  assert.equal(describedHighRisk.tagLabel, "高风险单次授权");
  assert.equal(describedHighRisk.capabilityLabel, "高风险单次研究任务执行");
  assert.ok(describedHighRisk.scopePoints.some((p) => p.includes("全队列 4 卡消融验证")));
  assert.ok(!describedHighRisk.scopePoints.some((p) => /授权时限|明确排除项|作用对象/.test(p)));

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
  assert.equal(describedGeneral.tagLabel, "专项能力授权");
  assert.equal(describedGeneral.capabilityLabel, "受控外部网络访问");
  assert.ok(describedGeneral.scopePoints.some((p) => p.includes("api.arxiv.org")));
  assert.doesNotMatch(describedGeneral.ifDeclined, /本次高风险单次任务/);

  const modalSrc = readSrc("features/modals/HumanRequestModal.tsx");
  assert.match(modalSrc, /describeHighRiskAuthorization/);
  assert.match(modalSrc, /key=\{selected\.request_ref\}/, "Detail view key must be selected.request_ref without revision");
  assert.doesNotMatch(modalSrc, /key=\{`\$\{selected\.request_ref\}:\$\{selected\.revision\}`\}/);
  assert.match(modalSrc, /技术详情/);
  assert.match(modalSrc, /disabled=\{disabled\}/, "OptionalNote / form textarea must forward disabled prop");
});

test("Timeline 4+2 terminal statuses keep pending auth/coordination and semantic_barrier non-red, and 5-state completion works cleanly", () => {
  const merged = mergeOverviewTimelineTargets({
    overviewTargets: [
      {
        target_ref: "t_commit",
        target_key: "baseline_eval",
        status: "committed",
        metrics_rows: [
          { method_label: "Method-A", metrics: [{ key: "F1", value_text: "0.8500" }], verdict: "优于对照" },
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
    liveGraphTargets: [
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
  assert.equal(byRef.t_auth_wait.canonicalStatus, "pending");
  assert.equal(byRef.t_auth_wait.blocked, false);
  assert.match(byRef.t_auth_wait.status, /授权/);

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

  // 5-state completion projection
  assert.equal(describeQuestCompletionState({ status: "awaiting_human_confirmation" }).phase, "awaiting");
  assert.equal(describeQuestCompletionState({ status: "rejected" }).phase, "rejected");
  assert.equal(describeQuestCompletionState({ status: "stale" }).phase, "stale");
  assert.equal(describeQuestCompletionState({ status: "human_confirmed" }).phase, "verifying");
  assert.equal(describeQuestCompletionState({ status: "ended" }).phase, "ended");

  // Completion hook applies POST response immediately and supports archived read-only GET when pending_quest_completion is null
  const completionHook = readSrc("app/useQuestCompletion.ts");
  assert.match(completionHook, /const updated = await decideQuestCompletion/);
  assert.match(completionHook, /setLocalCompletion\(updated\)/);
  assert.match(completionHook, /isCompletedState && foregroundQuestRef/);
  assert.match(completionHook, /fetchCurrentQuestCompletion/);

  // QuestionTree hash folding & keyboard guard; LiveStream non-remount key
  const treeSrc = readSrc("features/question-tree/QuestionTreeView.tsx");
  assert.match(treeSrc, /event\.target\s*!==\s*event\.currentTarget/);
  assert.match(treeSrc, /技术详情/);
  const streamSrc = readSrc("features/overview/LiveStreamPane.tsx");
  assert.doesNotMatch(streamSrc, /manualSelection \? "selected" : "current"/);
});

test("Route A writing & companion honest seams and WCAG AA focus rules are in place", () => {
  const writingAdapters = readSrc("features/writing/writingAdapters.ts");
  assert.match(writingAdapters, /WritingSessionCapabilityAdapter/);
  assert.match(writingAdapters, /WritingSideChannelSeam/);
  assert.match(writingAdapters, /WritingSnapshotSeam/);

  const companionAdapters = readSrc("features/companion/companionAdapters.ts");
  assert.match(companionAdapters, /CompanionSessionListSeam/);

  const workbenchCss = readSrc("design-system/workbench.css");
  assert.match(workbenchCss, /select:focus-visible/, "workbench.css must cover native <select> keyboard focus ring");
  assert.match(workbenchCss, /data-research-motion="still"/, "workbench.css must honor still-motion freeze");

  const tokensCss = readSrc("design-system/tokens.css");
  const getToken = (name) => {
    const m = tokensCss.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`));
    assert.ok(m, `tokens.css must define ${name}`);
    return m[1];
  };
  const ink = getToken("--mr-ink");
  const inkMuted = getToken("--mr-ink-muted");
  const canvas = getToken("--mr-canvas");
  const surface = getToken("--mr-surface");
  const focus = getToken("--mr-accent");

  // Negative self-check
  assert.ok(contrastRatio("#6d788e", "#f4f6fb") < 4.5);
  // Active tokens pass AA/AAA
  assert.ok(contrastRatio(ink, surface) >= 7.0);
  assert.ok(contrastRatio(inkMuted, surface) >= 4.5);
  assert.ok(contrastRatio(inkMuted, canvas) >= 4.5);
  assert.ok(contrastRatio(focus, surface) >= 3.0);
});

test("Razor review regressions: hidden material isolation, multi-cycle target binding, restore payload, async 202 commit, download guard, baseline 5-section drilldown, and shell status/responsive companion", () => {
  // #1: Hidden materials must block Companion review and never derive visible guidance text from hidden metadata
  const composerSrc = readSrc("features/companion/CompanionComposer.tsx");
  assert.match(composerSrc, /hasHiddenMaterials/);
  assert.match(composerSrc, /人类留存材料（暂对研究隐藏）/);
  const libViewSrc = readSrc("features/research-library/ResearchLibraryView.tsx");
  assert.match(libViewSrc, /人类留存材料（暂对研究隐藏）/);
  // #6 & #16: Upload encoding lock + softRefresh abort & load-more guard
  assert.match(libViewSrc, /encodingUpload/);
  assert.match(libViewSrc, /softRefreshAbortRef/);
  // #15: Baseline 5-section drilldown (runs, evaluations, attempts, metrics, artifacts)
  for (const sec of ['"attempts"', '"metrics"', '"artifacts"']) {
    assert.ok(libViewSrc.includes(sec), `ResearchLibraryView must expose baseline ${sec} drilldown`);
  }

  // #2 & #7: QuestCreationModal dirty-basis adoption, close guard, and no stale materialReceiver cache
  const creationSrc = readSrc("features/modals/QuestCreationModal.tsx");
  assert.match(creationSrc, /adoptDirtyDraftBasis/);
  assert.doesNotMatch(creationSrc, /const \[materialReceiver,\s*setMaterialReceiver\]/);

  // #3: AssetCustodyDrawer never falls back to filteredItems[0] when explicit selectedRef is loading
  const custodySrc = readSrc("features/research-library/AssetCustodyDrawer.tsx");
  assert.match(custodySrc, /selectedRef !== null\s*\?\s*\(view\.items\.find/);

  // #4: SettingsCenterModal telemetry confirmation checks frozen endpoint mismatch
  const settingsSrc = readSrc("features/modals/SettingsCenterModal.tsx");
  assert.match(settingsSrc, /telemetryEndpointMismatch/);
  assert.match(settingsSrc, /frozenTelemetryEndpoint/);

  // #5: WritingStudioView resets rekey panel on scopeRef/session/generation switch
  const writingSrc = readSrc("features/writing/WritingStudioView.tsx");
  assert.match(writingSrc, /setRekeyPopoverOpen\(false\)/);
  assert.match(writingSrc, /\[scopeRef,\s*effectiveSelectedSessionRef,\s*effectiveGeneration\]/);

  // #8: QuestionTreeView restore passes target_question_ref alongside prune_record_ref
  const treeSrc = readSrc("features/question-tree/QuestionTreeView.tsx");
  assert.match(treeSrc, /target_question_ref:\s*controlDialog\.rootQuestionRef/);

  // #9: ManualQuestionModal separates proposalConfirmed vs questionCommitted on HTTP 202
  const manualSrc = readSrc("features/question-tree/ManualQuestionModal.tsx");
  assert.match(manualSrc, /isQuestionCommittedState/);
  assert.match(manualSrc, /awaitingCommit/);

  // #10: useQuestCompletion uses monotonic rank so human_confirmed never shadows ended
  const completionSrc = readSrc("app/useQuestCompletion.ts");
  assert.match(completionSrc, /completionStatusRank/);

  // #11: companionAdapters picks the newest (last) cycle matching question and gates bundle_stage targets by cycle_ref
  const compAdaptersSrc = readSrc("features/companion/companionAdapters.ts");
  assert.match(compAdaptersSrc, /\.reverse\(\)\s*\.find\(/);
  assert.match(compAdaptersSrc, /bundleStageCycleRef === cycleRef/);

  // #12: OverviewWorkspace distinguishes local clicks from external URL route sync
  const overviewSrc = readSrc("features/overview/OverviewWorkspace.tsx");
  assert.match(overviewSrc, /syncStageUrlLocally/);

  // #13 & #17: AppShell handles waiting/failed/awaiting_reasoning/awaiting_bundle_synthesis & mobile companion drawer
  const shellSrc = readSrc("app/AppShell.tsx");
  assert.match(shellSrc, /awaiting_bundle_synthesis/);
  assert.match(shellSrc, /mobile-companion-drawer/);

  // #14: ResearchContentReader excludes selections & non-downloadable source_ref from downloadHref
  const readerSrc = readSrc("features/research-library/ResearchContentReader.tsx");
  assert.match(readerSrc, /bodyMeta\?\.kind !== "selections"/);
  assert.match(readerSrc, /literature_snapshot_/);

  // #18: response-time workspace spec uses workspace-live-overview everywhere
  const perfSpec = readFileSync(new URL("./response-time/workspace.spec.ts", import.meta.url), "utf8");
  assert.doesNotMatch(perfSpec, /current-cycle-overview/);

  // #19: useWorkbenchData scopes question history pagination to overview page
  const dataHookSrc = readSrc("app/useWorkbenchData.ts");
  assert.match(dataHookSrc, /route\.nav === "overview" \? activeQuestRef : null/);
});

test("R2-1 regression: AppShell syncs mobile companion drawer on popstate and clears companionFocused on close without collapsing desktop rail", () => {
  const shellSrc = readSrc("app/AppShell.tsx");
  assert.match(
    shellSrc,
    /const onPopState = \(\) => \{[\s\S]*?setMobileCompanionOpen\(next\.companionFocused\)[\s\S]*?if \(next\.companionFocused\)\s*\{\s*setCompanionOpen\(true\);\s*\}/,
    "onPopState must sync mobileCompanionOpen and only expand desktop companionOpen when companionFocused is true",
  );
  assert.doesNotMatch(
    shellSrc,
    /setCompanionOpen\(\s*next\.companionFocused\s*\)/,
    "onPopState must never collapse desktop companionOpen via setCompanionOpen(next.companionFocused)",
  );
  assert.match(
    shellSrc,
    /const closeMobileCompanion = React\.useCallback\(\(\) => \{[\s\S]*?companionFocused:\s*false[\s\S]*?"replace"[\s\S]*?\},\s*\[updateRoute\]\);/,
    "closeMobileCompanion must clear companionFocused with history replace",
  );
});
