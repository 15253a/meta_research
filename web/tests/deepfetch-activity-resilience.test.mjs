import assert from "node:assert/strict";
import test from "node:test";
import {
  MAX_DEEPFETCH_DISPLAY_EVENTS,
  deriveCurrentWorkSummary,
  formatClock,
  formatDeepFetchFreshness,
  mergeDeepFetchLedger,
  normalizeDeepFetchEvents,
} from "../src/deepfetchActivity.ts";

test("formatDeepFetchFreshness formats recent, seconds, minutes, and heartbeat liveness", () => {
  const nowMs = 1_700_000_200_000;
  const nowSec = nowMs / 1000;

  assert.equal(
    formatDeepFetchFreshness({ active: false, lastActivityAt: nowSec - 1, nowMs }),
    "",
  );
  assert.equal(
    formatDeepFetchFreshness({ active: true, nowMs }),
    "",
  );
  assert.equal(
    formatDeepFetchFreshness({ active: true, lastActivityAt: nowSec - 2, nowMs }),
    "刚刚更新",
  );
  assert.equal(
    formatDeepFetchFreshness({ active: true, lastActivityAt: nowSec - 19, nowMs }),
    "19 秒前更新",
  );
  assert.equal(
    formatDeepFetchFreshness({ active: true, lastActivityAt: nowSec - 125, nowMs }),
    "2 分 5 秒前更新",
  );
  assert.equal(
    formatDeepFetchFreshness({
      active: true,
      lastActivityAt: nowSec - 20,
      heartbeatAt: nowSec - 10,
      nowMs,
    }),
    "10 秒前更新 · 后台运行中",
  );
  assert.equal(
    formatDeepFetchFreshness({
      active: true,
      lastActivityAt: nowSec - 50,
      heartbeatAt: nowSec - 50,
      nowMs,
    }),
    "50 秒前更新",
  );
  // Client stdout-byte growth advances liveness even if server timestamps are older.
  assert.equal(
    formatDeepFetchFreshness({
      active: true,
      lastActivityAt: nowSec - 90,
      lastStdoutAt: nowSec - 90,
      heartbeatAt: nowSec - 12,
      clientLastActivityMs: nowMs - 1_500,
      nowMs,
    }),
    "刚刚更新 · 后台运行中",
  );
});

test("deriveCurrentWorkSummary covers queued, running, completed, failed, accepting, and terminal states", () => {
  assert.equal(
    deriveCurrentWorkSummary([], "queued", true),
    "已加入队列，等待启动检索容器",
  );
  assert.equal(
    deriveCurrentWorkSummary([], "running", true),
    "正在启动检索会话并准备工具",
  );
  assert.equal(
    deriveCurrentWorkSummary(
      [{ sequence: 1, category: "web_search", status: "running", label: "正在通过 OpenAlex 检索文献" }],
      "running",
      true,
    ),
    "正在通过 OpenAlex 检索文献",
  );
  assert.equal(
    deriveCurrentWorkSummary(
      [{ sequence: 2, category: "web_search", status: "completed", label: "OpenAlex 文献检索完成" }],
      "running",
      true,
    ),
    "OpenAlex 文献检索完成，正在推进下一步",
  );
  assert.equal(
    deriveCurrentWorkSummary(
      [{ sequence: 3, category: "web_search", status: "failed", label: "OpenAlex 命令未成功，正在调整检索方式" }],
      "running",
      true,
    ),
    "OpenAlex 命令未成功，正在调整检索方式，正在调整策略",
  );
  assert.equal(
    deriveCurrentWorkSummary(
      [{ sequence: 4, category: "session", status: "completed", label: "DeepFetch 当前检索轮次已完成" }],
      "accepting",
      true,
    ),
    "正在整理并接纳检索到的文献与全文",
  );
  assert.equal(
    deriveCurrentWorkSummary([], "succeeded", false),
    "补充检索已完成",
  );
  assert.equal(
    deriveCurrentWorkSummary([], "failed", false),
    "补充检索未完成",
  );
  assert.equal(
    deriveCurrentWorkSummary([], "cancelled", false),
    "补充检索已取消",
  );
});

test("mergeDeepFetchLedger merges monotonically and records observedAtMsBySequence clocks", () => {
  const t1 = 1_700_000_001_000;
  const t2 = 1_700_000_008_000;
  let ledger = {
    streamKey: "req-1:att-1",
    items: normalizeDeepFetchEvents([]),
    entering: [],
    observedAtMsBySequence: {},
  };

  ledger = mergeDeepFetchLedger(
    ledger,
    "req-1:att-1",
    [
      { sequence: 2, category: "analysis", status: "running", label: "正在分析与规划下一步" },
      { sequence: 1, category: "session", status: "completed", label: "DeepFetch 会话已启动" },
    ],
    t1,
  );
  assert.deepEqual(ledger.items.map((e) => e.sequence), [1, 2]);
  assert.deepEqual(ledger.observedAtMsBySequence, { 1: t1, 2: t1 });
  assert.equal(formatClock(t1).length, 8);

  // Re-merging identical snapshot stays reference-stable.
  assert.equal(mergeDeepFetchLedger(ledger, "req-1:att-1", ledger.items, t2), ledger);

  // Adding sequence 3 preserves prior timestamps and assigns t2 only to new sequence 3.
  ledger = mergeDeepFetchLedger(
    ledger,
    "req-1:att-1",
    [
      { sequence: 1, category: "session", status: "completed", label: "DeepFetch 会话已启动" },
      { sequence: 2, category: "analysis", status: "running", label: "正在分析与规划下一步" },
      { sequence: 3, category: "web_search", status: "running", label: "正在通过 OpenAlex 检索文献" },
    ],
    t2,
  );
  assert.deepEqual(ledger.items.map((e) => e.sequence), [1, 2, 3]);
  assert.deepEqual(ledger.observedAtMsBySequence, { 1: t1, 2: t1, 3: t2 });

  // Overflowing beyond MAX_DEEPFETCH_DISPLAY_EVENTS prunes evicted keys cleanly.
  const bulk = Array.from({ length: MAX_DEEPFETCH_DISPLAY_EVENTS + 5 }, (_, idx) => ({
    sequence: idx + 1,
    category: "analysis",
    status: "completed",
    label: `Step ${idx + 1}`,
  }));
  const capped = mergeDeepFetchLedger(ledger, "req-1:att-1", bulk, t2 + 1000);
  assert.equal(capped.items.length, MAX_DEEPFETCH_DISPLAY_EVENTS);
  assert.equal(capped.items[0].sequence, 6);
  assert.equal(capped.observedAtMsBySequence?.[1], undefined);
  assert.equal(capped.observedAtMsBySequence?.[6], t2 + 1000);

  // Switching attempt/streamKey resets items, entering, and observedAtMsBySequence.
  const switched = mergeDeepFetchLedger(capped, "req-1:att-2", [
    { sequence: 10, category: "session", status: "completed", label: "DeepFetch 会话已启动" },
  ], t2 + 2000);
  assert.equal(switched.streamKey, "req-1:att-2");
  assert.deepEqual(switched.items.map((e) => e.sequence), [10]);
  assert.deepEqual(switched.observedAtMsBySequence, {});
});

test("mergeDeepFetchLedger stays reference-stable when evicted or >60 events do not alter the visible window", () => {
  const events65 = Array.from({ length: 65 }, (_, i) => ({
    sequence: i + 1,
    category: "analysis",
    status: "completed",
    label: `Event ${i + 1}`,
  }));
  const initial = {
    streamKey: "req:att",
    items: normalizeDeepFetchEvents(events65),
    entering: [],
  };
  assert.equal(initial.items.length, MAX_DEEPFETCH_DISPLAY_EVENTS);
  assert.equal(initial.items[0].sequence, 6);
  // Re-merging full 65 events (including evicted 1..5) must return the exact same ledger object.
  assert.equal(mergeDeepFetchLedger(initial, "req:att", events65), initial);
  // Merging an older snapshot (1..3) outside the 6..65 window must also return previous unchanged.
  assert.equal(mergeDeepFetchLedger(initial, "req:att", events65.slice(0, 3)), initial);
});
