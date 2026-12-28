import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import {
  contrastRatio,
  MR_TOKEN_CONTRAST_MATRIX,
} from "../src/design-system/lib/contrast.ts";

const WEB_ROOT = fileURLToPath(new URL("..", import.meta.url));
const DS_ROOT = join(WEB_ROOT, "src", "design-system");
const WEB_DIST_ROOT = join(WEB_ROOT, "..", "src", "meta_research", "web_dist");

function collectFiles(dir, exts = [".ts", ".tsx", ".css"]) {
  if (!existsSync(dir)) return [];
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...collectFiles(full, exts));
    } else if (exts.some((ext) => entry.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

/** Mechanical copy, typography-floor, and Markdown-safety gate for the design system. */
function scanDesignSystemGates(filesByRelPath) {
  const findings = [];
  const rules = [
    { id: "narrowed_bundle_label", regex: /实验与证据/ },
    { id: "narrowed_plan_label", regex: /验证计划/ },
    { id: "narrowed_target_task", regex: /实验任务/ },
    { id: "narrowed_target_artifact", regex: /实验产物/ },
    { id: "jargon_advancement_engine", regex: /Advancement Engine/ },
    { id: "jargon_stage_run_request", regex: /StageRunRequest/ },
    { id: "jargon_accepted_formal_plan_binding", regex: /AcceptedFormalPlanBinding/ },
    { id: "jargon_bundle_exhaustion", regex: /BundleExhaustion/ },
    { id: "sub_12px_tailwind", regex: /text-\[\s*(?:[0-9]|10|11)(?:\.[0-9]+)?px\s*\]/ },
    { id: "sub_12px_css", regex: /font-size\s*:\s*(?:[0-9]|10|11)(?:\.[0-9]+)?px/ },
    { id: "raw_html_markdown", regex: /rehype-raw|dangerouslySetInnerHTML/ },
  ];
  for (const [rel, content] of Object.entries(filesByRelPath)) {
    for (const rule of rules) {
      if (rule.regex.test(content)) {
        findings.push(`${rel}:${rule.id}`);
      }
    }
  }
  return findings;
}

test("WCAG AA contrast matrix enforces >= 4.5:1 for normal and hover pairs (with negative self-check)", () => {
  // Negative self-check: low-contrast pair must fall below 4.5:1
  assert.ok(contrastRatio("#8C929C", "#F6F6F3") < 4.5, "contrastRatio negative sample must fail WCAG AA");

  assert.ok(MR_TOKEN_CONTRAST_MATRIX.length >= 18);
  for (const pair of MR_TOKEN_CONTRAST_MATRIX) {
    const normalRatio = contrastRatio(pair.fg, pair.bg);
    assert.ok(
      normalRatio >= 4.5,
      `Normal contrast failed WCAG AA for ${pair.id} (${pair.fg} on ${pair.bg}): ${normalRatio.toFixed(2)}:1`,
    );
    if (pair.hoverFg && pair.hoverBg) {
      const hoverRatio = contrastRatio(pair.hoverFg, pair.hoverBg);
      assert.ok(
        hoverRatio >= 4.5,
        `Hover contrast failed WCAG AA for ${pair.id} (${pair.hoverFg} on ${pair.hoverBg}): ${hoverRatio.toFixed(2)}:1`,
      );
    }
  }
});

test("Design-system semantic helpers enforce non-red barrier/pending/escalation and 5 completion phases", async () => {
  const semantic = await import("../src/design-system/mr/semantic.ts");

  assert.equal(semantic.TARGET_STATUS_META.semantic_barrier.tone, "barrier");
  assert.notEqual(semantic.TARGET_STATUS_META.semantic_barrier.tone, "blocker");
  assert.equal(semantic.TARGET_STATUS_META.pending.tone, "pending");
  assert.notEqual(semantic.TARGET_STATUS_META.pending.tone, "blocker");
  assert.equal(semantic.TARGET_STATUS_META.technical_blocker.tone, "blocker");
  assert.equal(semantic.TARGET_STATUS_META.committed.tone, "committed");
  assert.equal(semantic.TARGET_STATUS_META.running.tone, "running");
  assert.equal(semantic.TARGET_STATUS_META.cancelled.tone, "cancelled");

  assert.equal(semantic.BUNDLE_ESCALATION_TONE, "escalation");
  assert.notEqual(semantic.BUNDLE_ESCALATION_TONE, "blocker");

  // All 6 real HumanRequestItem["kind"] must be mapped
  const expectedKinds = [
    "library_reconnect",
    "external_material_api_access",
    "offline_action",
    "capability_authorization",
    "research_time_extension",
    "system_operation_help",
  ];
  for (const kind of expectedKinds) {
    assert.ok(semantic.HUMAN_REQUEST_KIND_META[kind]?.label, `Missing HumanRequest kind metadata: ${kind}`);
  }

  // Exact metric preservation helper must keep trailing zeros verbatim
  const normalized = semantic.normalizeMetricRows([
    {
      run_key: "run_1",
      method_label: "方案 A",
      metrics: [
        { key: "accuracy", value_text: "0.8500" },
        { key: "loss", value_text: "1.000" },
        { key: "delta", value_text: "-0.0040" },
      ],
      verdict: "优于基线",
    },
    {
      run_key: "run_2",
      method_label: "纯定性复核",
      metrics: [],
      verdict: "覆盖完整",
    },
  ]);
  assert.equal(normalized[0].metrics[0].value_text, "0.8500");
  assert.equal(normalized[0].metrics[1].value_text, "1.000");
  assert.equal(normalized[0].metrics[2].value_text, "-0.0040");
  assert.deepEqual(normalized[1].metrics, []);

  // 5 completion phases must stay distinct; awaiting uses caution (amber), never committed (green)
  assert.equal(semantic.QUEST_COMPLETION_PHASE_META.awaiting.tone, "caution");
  assert.equal(semantic.QUEST_COMPLETION_PHASE_META.verifying.tone, "running");
  assert.equal(semantic.QUEST_COMPLETION_PHASE_META.ended.tone, "committed");
  assert.equal(semantic.QUEST_COMPLETION_PHASE_META.rejected.tone, "cancelled");
  assert.equal(semantic.QUEST_COMPLETION_PHASE_META.stale.tone, "cancelled");

  // High-risk single-target vs general capability natural-language differentiation
  const singleTarget = semantic.describeHighRiskAuthorization(
    { capability: "execute_high_risk_target", scope: { authorization_mode: "single_target" } },
    {
      obligation: "在受控隔离目录运行外部基准工具",
      target_assertion: {
        help_context: {
          background: "复现基线仿真脚本",
          problem: "需向外部公开镜像拉取依赖包",
          impact: "仅放行当前单个工作项执行一次，不外溢到后续轮次。",
        },
      },
    },
  );
  assert.equal(singleTarget.tagLabel, "高风险单次授权");
  assert.ok(singleTarget.scopePoints.some((p) => p.includes("复现基线仿真脚本")));
  assert.ok(singleTarget.ifApproved.includes("单个工作项"));

  const generalCap = semantic.describeHighRiskAuthorization(
    {
      capability: "external_api_call",
      scope: { endpoint: "https://api.crossref.org/works", duration: "仅当前问题周期", exclusions: "禁止上传私有数据" },
    },
    { obligation: "查询文献 DOI 元数据" },
  );
  assert.equal(generalCap.tagLabel, "专项能力授权");
  assert.ok(generalCap.scopePoints.some((p) => p.includes("api.crossref.org")));
  assert.ok(generalCap.scopePoints.some((p) => p.includes("禁止上传私有数据")));

  // Whole-card lock controller prevents concurrent double-click on same block_id
  const lock = semantic.createBlockCardLockController();
  assert.equal(lock.tryAcquire("blk_1", "acknowledge_and_continue"), true);
  assert.equal(lock.isCardLocked("blk_1"), true);
  assert.equal(lock.tryAcquire("blk_1", "reset_retry_budget"), false);
  assert.equal(lock.tryAcquire("blk_2", "acknowledge_and_continue"), true);
  lock.release("blk_1");
  assert.equal(lock.isCardLocked("blk_1"), false);
  assert.equal(lock.isCardLocked("blk_2"), true);

  // Single-level directory breadcrumbs & custody helpers
  const crumbs = semantic.buildDirectoryBreadcrumbs("eeg-v2", "subjects/sub-01");
  assert.deepEqual(
    crumbs.map((c) => [c.label, c.entryPath, c.isCurrent]),
    [
      ["eeg-v2", null, false],
      ["subjects", "subjects", false],
      ["sub-01", "subjects/sub-01", true],
    ],
  );
  assert.match(semantic.describeCustody("linked_local"), /linked_local/);
  assert.equal(semantic.describeCustodyShort("linked_local"), "本地外链");
  assert.equal(semantic.describeCustodyShort("managed"), "受管副本");
  assert.equal(semantic.describeEscalationKind("scope_tradeoff"), "范围与收益权衡");
  assert.match(semantic.describeAccessPathOmittedReason("subtree_exceeds_limit"), /子目录/);
});

test("Design system exports all required UI primitives and 11 MR element modules", () => {
  const requiredUi = [
    "badge.tsx",
    "breadcrumb.tsx",
    "button.tsx",
    "card.tsx",
    "checkbox.tsx",
    "collapsible.tsx",
    "dialog.tsx",
    "dropdown-menu.tsx",
    "input.tsx",
    "markdown-content.tsx",
    "progress.tsx",
    "scroll-area.tsx",
    "select.tsx",
    "separator.tsx",
    "sheet.tsx",
    "skeleton.tsx",
    "switch.tsx",
    "tabs.tsx",
    "textarea.tsx",
    "tooltip.tsx",
  ];
  for (const file of requiredUi) {
    assert.ok(existsSync(join(DS_ROOT, "ui", file)), `Missing UI primitive: ui/${file}`);
  }

  const requiredMr = [
    "meta-trace.tsx",
    "runtime-pulse.tsx",
    "semantic.ts",
    "spectrum-stage-rail.tsx",
    "recorder-summary-node.tsx",
    "stage-skeleton-block.tsx",
    "target-outcome.tsx",
    "exact-metrics-table.tsx",
    "human-request.tsx",
    "authoritative-block-card.tsx",
    "quest-completion-card.tsx",
    "companion-workspace.tsx",
    "library-asset.tsx",
    "technical-details-fold.tsx",
  ];
  for (const file of requiredMr) {
    assert.ok(existsSync(join(DS_ROOT, "mr", file)), `Missing MR domain element: mr/${file}`);
  }

  assert.ok(existsSync(join(DS_ROOT, "specimen", "SpecimenApp.tsx")), "Missing dev-only SpecimenApp");
});

test("Design-system files pass copy, 12px typography floor, and Markdown-safety gates (with negative self-check)", () => {
  const dirty = scanDesignSystemGates({
    "dirty.tsx":
      'const a = "实验与证据"; const b = "StageRunRequest"; const c = "text-[11px]"; const d = "dangerouslySetInnerHTML";',
  });
  assert.ok(dirty.includes("dirty.tsx:narrowed_bundle_label"));
  assert.ok(dirty.includes("dirty.tsx:jargon_stage_run_request"));
  assert.ok(dirty.includes("dirty.tsx:sub_12px_tailwind"));
  assert.ok(dirty.includes("dirty.tsx:raw_html_markdown"));

  const files = collectFiles(DS_ROOT);
  assert.ok(files.length >= 30, `Expected full design-system module tree, got ${files.length} files`);
  const loaded = Object.fromEntries(
    files.map((full) => [relative(DS_ROOT, full).replace(/\\/g, "/"), readFileSync(full, "utf8")]),
  );
  const violations = scanDesignSystemGates(loaded);
  assert.deepEqual(violations, [], `Design-system gate violations: ${violations.join(", ")}`);
});

test("Dev-only specimen route is strictly serve-only and absent from production web_dist", () => {
  const viteConfig = readFileSync(join(WEB_ROOT, "vite.config.ts"), "utf8");
  assert.match(viteConfig, /apply:\s*["']serve["']/);
  assert.match(viteConfig, /mr-dev-only-specimen/);

  assert.ok(!existsSync(join(WEB_ROOT, "prototypes")), "Forbidden web/prototypes/ directory must not exist");

  if (existsSync(WEB_DIST_ROOT)) {
    const distFiles = collectFiles(WEB_DIST_ROOT, [".html", ".js", ".css"]);
    for (const full of distFiles) {
      const content = readFileSync(full, "utf8");
      assert.ok(
        !content.includes("mr-specimen-gallery-root") && !content.includes("SpecimenApp"),
        `Production web_dist artifact leaked dev-only specimen code: ${full}`,
      );
    }
  }
});
