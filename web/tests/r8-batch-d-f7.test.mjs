import assert from "node:assert/strict";
import test from "node:test";
import { TARGET_OBSERVATION_INTERVAL_MS } from "../src/activeTargetStatus.ts";
import {
  findHardBlockAlerts,
  formatSubmissionRevisionBanner,
  matchesWorkerCheck,
} from "../src/runtimeAlerts.ts";
import {
  extractExactMetricRows,
  mergeOverviewTimelineTargets,
} from "../src/targetResearchFacts.ts";
import {
  publicMessageContent,
  summarizeOperationLabel,
} from "../src/readableOutputModel.ts";

test("F7: TARGET_OBSERVATION_INTERVAL_MS is reduced from 30s to 5s", () => {
  assert.equal(TARGET_OBSERVATION_INTERVAL_MS, 5_000);
});

test("F7: matchesWorkerCheck and findHardBlockAlerts handle both bundle_stage and bundle_stage_worker with Chinese plain warnings", () => {
  assert.equal(matchesWorkerCheck("bundle_stage", "bundle", true), true);
  assert.equal(matchesWorkerCheck("bundle_stage_worker", "bundle", true), true);
  assert.equal(matchesWorkerCheck("target_root_lifecycle", "bundle", true), true);
  assert.equal(matchesWorkerCheck("writing_worker", "bundle", true), false);

  const alerts = findHardBlockAlerts(
    [
      {
        name: "bundle_stage",
        status: "unavailable",
        reason: { code: "codex_contract_failure_detail_code_invalid" },
      },
    ],
    { stage: "bundle", status: "active" },
  );
  assert.equal(alerts.length, 1);
  assert.equal(alerts[0].check_name, "bundle_stage");
  assert.equal(alerts[0].reason_code, "codex_contract_failure_detail_code_invalid");
  assert.ok(!alerts[0].reason_zh.includes("codex_contract_failure"), "primary warning must be plain Chinese");
  assert.ok(alerts[0].action_zh.length > 0);
});

test("F7: formatSubmissionRevisionBanner surfaces 6-rejection warning with >=3 warn severity", () => {
  const warn = formatSubmissionRevisionBanner({
    scope: "target",
    target_ref: "target:1",
    run_ref: "run:1",
    stage: "bundle",
    title: "fold0_baselines_and_structure_diagnosis",
    rejection_count: 6,
    warning_level: "warn",
    last_code: "baseline_method_version_content_conflict",
    last_reason_zh: "方法合同字段与已登记基线不一致",
  });
  assert.ok(warn);
  assert.equal(warn.severity, "warn");
  assert.match(warn.text, /交卷校验修正中（第 6 次）· 卡点：方法合同字段与已登记基线不一致/);

  const info = formatSubmissionRevisionBanner({
    scope: "stage",
    target_ref: null,
    run_ref: "run:2",
    stage: "plan",
    title: "验证计划",
    rejection_count: 2,
    warning_level: "info",
    last_code: "plan_reuse_material_ref_invalid",
    last_reason_zh: "复用材料引用超出有效范围",
  });
  assert.ok(info);
  assert.equal(info.severity, "info");
  assert.equal(info.operatorRequired, false);

  const paused = formatSubmissionRevisionBanner({
    scope: "target",
    target_ref: "target:1",
    run_ref: "run:1",
    stage: "bundle",
    title: "fold0_baselines_and_structure_diagnosis",
    rejection_count: 8,
    warning_level: "warn",
    disposition: "operator_required",
    operator_required: true,
    last_code: "target_formal_implementation_selection_required",
    last_reason_zh: "正式运行未申报对应实现代码路径",
  });
  assert.ok(paused);
  assert.equal(paused.severity, "warn");
  assert.equal(paused.operatorRequired, true);
  assert.match(paused.text, /等待人工确认后继续/);
  assert.ok(!paused.text.includes("交卷校验修正中"));
  assert.match(paused.detail ?? "", /确认解除暂停/);
});

test("F7: exact 4-decimal string metrics and 64-bit integers are preserved verbatim across Cycle 1 + Cycle 2 without snapshot.bundle_stage", () => {
  const cycle1Target = {
    target_ref: "target:cycle1",
    target_key: "fold0_baselines_and_structure_diagnosis",
    ordinal: 1,
    status: "committed",
    commit_ref: "commit:c1",
    target_run_ref: "run:c1",
    metrics_rows: [
      {
        run_key: "fold0-official-baselines",
        method_label: "DeepLIFT (Zeros)",
        attempt_key: "deeplift-zeros",
        metrics: [
          { key: "CPD", value_text: "0.1672" },
          { key: "AUP", value_text: "0.9355" },
          { key: "AUR", value_text: "0.3340" },
          { key: "exact_seed", value_text: "14748774831839608929" },
        ],
        summary: "Matches official reference to 4 decimals.",
        verdict: "baseline_verified",
      },
      {
        run_key: "fold0-local-temporal-ablation",
        method_label: "DeepLIFT + Window 5",
        attempt_key: "deeplift-w5",
        metrics: [
          { key: "CPD", value_text: "0.0796" },
          { key: "AUP", value_text: "0.9065" },
          { key: "AUR", value_text: "0.4998" },
        ],
        summary: "AUR +0.1658 over baseline.",
        verdict: "improved",
      },
    ],
    research_note_excerpt: "Window-5 raises DeepLIFT AUR from 0.3340 to 0.4998.",
    drilldown: {
      cycle_ref: "cycle:1",
      question_ref: "question:1",
      target_ref: "target:cycle1",
      run_ref: "run:c1",
      session_ref: "session:c1_t1",
      research_note_version_ref: "asset_ver:note1",
      result_asset_version_ref: "asset_ver:res1",
    },
  };
  const rows = extractExactMetricRows(cycle1Target.metrics_rows);
  assert.equal(rows.length, 2);
  assert.equal(rows[0].metrics.find(m => m.key === "AUR")?.value_text, "0.3340");
  assert.equal(rows[0].metrics.find(m => m.key === "exact_seed")?.value_text, "14748774831839608929");
  assert.equal(rows[1].metrics.find(m => m.key === "AUR")?.value_text, "0.4998");

  // Even when snapshot.bundle_stage has moved on to Cycle 2 (undefined for Cycle 1), Cycle 1 target persists!
  const merged = mergeOverviewTimelineTargets({
    overviewTargets: [cycle1Target],
    liveGraphTargets: [],
    liveCommits: [],
    sessions: [],
    recordedNodes: [],
    cycleRef: "cycle:1",
    questionRef: "question:1",
    paused: false,
    sessionsUnavailable: false,
  });
  assert.equal(merged.length, 1);
  assert.equal(merged[0].label, "fold0_baselines_and_structure_diagnosis");
  assert.equal(merged[0].status, "结果已接纳");
  assert.equal(merged[0].metricsRows.length, 2);
  assert.equal(merged[0].metricsRows[0].metrics.find(m => m.key === "AUR")?.value_text, "0.3340");
  assert.equal(merged[0].sessionRef, "session:c1_t1");
  assert.equal(merged[0].researchNoteVersionRef, "asset_ver:note1");
});

test("F7: live output labels humanize raw tool names, multi-line shell commands, and structured submissions", () => {
  assert.equal(
    summarizeOperationLabel({ kind: "tool", name: "research_graph.literature.list", status: "completed" }),
    "查阅文献库",
  );
  assert.equal(
    summarizeOperationLabel({ kind: "tool", name: "research_memory.content.read", status: "completed" }),
    "读取研究材料",
  );
  const cmdLabel = summarizeOperationLabel({
    kind: "command",
    command: "bash -lc 'python3 scripts/run_ablation.py --fold 0\necho done'",
    status: "completed",
  });
  assert.ok(!cmdLabel.includes("\n"));
  assert.ok(cmdLabel.includes("run_ablation.py"));

  const structured = publicMessageContent(
    JSON.stringify({
      action: "complete_bundle",
      candidates: [{ title: "窗口 5 局部时序聚合" }],
    }),
  );
  assert.equal(structured.structured, true);
  assert.equal(structured.action, "complete_bundle");
  assert.ok(structured.body && structured.body.includes("完成"));
});
