import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import test from "node:test";

test("pure writingSnapshotState helpers format timestamps, delta notices, and locked labels cleanly", async () => {
  const mod = await import("../src/writingSnapshotState.ts");

  assert.equal(typeof mod.formatSnapshotObservedAt, "function");
  const formatted = mod.formatSnapshotObservedAt("2026-12-29T13:45:00Z");
  assert.ok(formatted.length >= 10 && !formatted.includes("NaN"), `unexpected format: ${formatted}`);
  assert.equal(mod.formatSnapshotObservedAt(null), "未建立基准");

  assert.equal(typeof mod.describeSnapshotRefreshOutcome, "function");
  const changed = mod.describeSnapshotRefreshOutcome({
    refreshed: true,
    snapshot: {
      snapshot_ref: "wsnap_abc123def456",
      observed_at: "2026-12-29T14:00:00Z",
      quest_ref: "quest_1",
      availability: "accepted_scientific_content",
      question_count: 2,
      cycle_count: 3,
      locked_materials_count: 1,
      locked_materials: [],
      visible_work_materials_count: 1,
      has_pending_refresh: true,
    },
    previous_snapshot_ref: "wsnap_old000000001",
    delta: {
      previous_snapshot_ref: "wsnap_old000000001",
      snapshot_ref: "wsnap_abc123def456",
      previous_observed_at: "2026-12-29T13:00:00Z",
      observed_at: "2026-12-29T14:00:00Z",
      goal_changed: true,
      added_questions: [{ question_ref: "q2" }],
      updated_questions: [],
      added_cycles: [{ cycle_ref: "c2" }],
      updated_cycles: [],
      added_visible_work_materials: [],
      removed_visible_work_materials: [],
      locked_materials_unchanged: true,
      removed_locked_materials: [],
      has_changes: true,
    },
  });
  assert.match(changed, /目标已更新/);
  assert.match(changed, /新增 1 个问题/);
  assert.match(changed, /新增 1 轮/);
  assert.match(changed, /下一轮/);

  const unchanged = mod.describeSnapshotRefreshOutcome({
    refreshed: true,
    snapshot: {
      snapshot_ref: "wsnap_abc123def456",
      observed_at: "2026-12-29T14:05:00Z",
      quest_ref: "quest_1",
      availability: "accepted_scientific_content",
      question_count: 2,
      cycle_count: 3,
      locked_materials_count: 1,
      locked_materials: [],
      visible_work_materials_count: 1,
      has_pending_refresh: true,
    },
    previous_snapshot_ref: "wsnap_old000000001",
    delta: {
      previous_snapshot_ref: "wsnap_old000000001",
      snapshot_ref: "wsnap_abc123def456",
      previous_observed_at: "2026-12-29T13:00:00Z",
      observed_at: "2026-12-29T14:05:00Z",
      goal_changed: false,
      added_questions: [],
      updated_questions: [],
      added_cycles: [],
      updated_cycles: [],
      added_visible_work_materials: [],
      removed_visible_work_materials: [],
      locked_materials_unchanged: true,
      removed_locked_materials: [],
      has_changes: false,
    },
  });
  assert.match(unchanged, /无新增研究变动|已是最新/);
});

test("api.ts, writingAdapters.ts, and WritingStudioView.tsx wire real T0 lightweight snapshot and manual refresh", () => {
  const apiSource = readFileSync(resolve(import.meta.dirname, "../src/api.ts"), "utf8");
  assert.match(apiSource, /refreshWritingSessionSnapshot/);
  assert.match(apiSource, /\/snapshot\/refresh/);
  assert.match(apiSource, /human_collaboration\.companion_writing_snapshot_refreshed/);
  assert.match(apiSource, /writing_snapshot\?:/);

  const adaptersSource = readFileSync(
    resolve(import.meta.dirname, "../src/features/writing/writingAdapters.ts"),
    "utf8",
  );
  assert.match(adaptersSource, /export const T0_LIGHTWEIGHT_SNAPSHOT_SEAM/);
  assert.match(adaptersSource, /mode:\s*"t0_lightweight_manifest"/);
  assert.match(adaptersSource, /supportsManualRefresh:\s*true/);
  assert.match(adaptersSource, /refreshWritingSessionSnapshot/);

  const studioSource = readFileSync(
    resolve(import.meta.dirname, "../src/features/writing/WritingStudioView.tsx"),
    "utf8",
  );
  assert.match(studioSource, /snapshotSeam\s*=\s*T0_LIGHTWEIGHT_SNAPSHOT_SEAM/);
  assert.match(studioSource, /p4-snapshot-badge-btn/);
  assert.match(studioSource, /p4-snapshot-refresh-btn/);
  assert.match(studioSource, /p4-snapshot-popover/);
  assert.doesNotMatch(
    studioSource,
    /以只读副本挂载至工作空间/,
    "Old writing-inputs pre-copy explanation must be removed from WritingStudioView",
  );
  assert.doesNotMatch(
    studioSource,
    /手选挂载材料（writing-inputs\/）/,
    "Old writing-inputs launch summary label must be removed from WritingStudioView",
  );
  // Razor P1 #5 regression: cross-Quest scope switch must abort in-flight refresh, clear fetchedWritingSessions,
  // and guard stale refresh responses with scopeEpochRef.
  assert.match(studioSource, /scopeEpochRef/);
  assert.match(studioSource, /snapshotRefreshAbortRef/);
  assert.match(studioSource, /setFetchedWritingSessions\(\[\]\)/);
  assert.match(apiSource, /signal\?: AbortSignal/);
});
