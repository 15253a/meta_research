import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import {
  appendWritingAssetsPage,
  mergeWritingAssetsInventory,
} from "../src/writingAssetsPagination.ts";

function collectTsFiles(dir, rootDir) {
  const results = {};
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      if (entry === "specimen") continue;
      Object.assign(results, collectTsFiles(full, rootDir));
    } else if ((entry.endsWith(".ts") || entry.endsWith(".tsx")) && !(dir === rootDir && entry === "api.ts")) {
      const rel = relative(rootDir, full).replace(/\\/g, "/");
      results[rel] = readFileSync(full, "utf8");
    }
  }
  return results;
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

test("D24 writingAssetsPagination preserves appended pages across parent snapshot polling refreshes", () => {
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
});

test("Review P1 #2: writingAssetsPagination blocks cross-revision page splicing in both poll/response orders", () => {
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

test("Frontend general-research copy & protocol-jargon gate passes (with negative self-check)", () => {
  // Negative self-check: dirty samples MUST be intercepted by the gate.
  const dirty = scanFrontendCopyGates({
    "dirty.tsx":
      'const bad = ["blocked", "failed", "fenced", "replan_required"]; ' +
      '"由 Advancement Engine 签发 StageRunRequest 和 AcceptedFormalPlanBinding 的 BundleExhaustion 实验与证据 验证计划 实验任务 实验产物"',
  });
  assert.equal(dirty.length, 9, `scanner must catch all 9 dirty patterns, caught: ${dirty.join(",")}`);

  // Scan ALL production frontend TS/TSX modules under web/src/ (excluding dev-only specimen).
  const srcRoot = fileURLToPath(new URL("../src", import.meta.url));
  const loaded = collectTsFiles(srcRoot, srcRoot);
  assert.ok(Object.keys(loaded).length >= 50, `expected >= 50 production TS/TSX files scanned, got ${Object.keys(loaded).length}`);
  const violations = scanFrontendCopyGates(loaded);
  assert.deepEqual(violations, [], `Frontend copy/jargon/status violations found: ${violations.join(", ")}`);
});
