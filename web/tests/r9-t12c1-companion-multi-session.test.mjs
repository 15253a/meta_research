import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import test from "node:test";

test("pure companionMultiSessionState helpers exist and handle multi-session, /side, backfill, and stale-fetch race guard", async () => {
  const mod = await import("../src/companionMultiSessionState.ts");

  assert.equal(typeof mod.parseWritingSlashCommand, "function");
  assert.deepEqual(mod.parseWritingSlashCommand("/side"), { kind: "side", prompt: "" });
  assert.deepEqual(mod.parseWritingSlashCommand("/side   核对表 1 误差棒"), {
    kind: "side",
    prompt: "核对表 1 误差棒",
  });
  assert.deepEqual(mod.parseWritingSlashCommand("/btw check table 2"), {
    kind: "side",
    prompt: "check table 2",
  });
  assert.deepEqual(mod.parseWritingSlashCommand("/fork 独立摘要稿"), {
    kind: "fork",
    title: "独立摘要稿",
  });
  assert.deepEqual(mod.parseWritingSlashCommand("/fork"), {
    kind: "fork",
    title: "",
  });
  assert.deepEqual(mod.parseWritingSlashCommand("/new"), { kind: "new" });
  assert.equal(mod.parseWritingSlashCommand("请修改第三段结论"), null);

  assert.equal(typeof mod.appendBackfillToMainInput, "function");
  assert.equal(
    mod.appendBackfillToMainInput("", "建议补充表 1 置信区间。"),
    "建议补充表 1 置信区间。",
  );
  assert.equal(
    mod.appendBackfillToMainInput("先改摘要：", "建议补充表 1 置信区间。"),
    "先改摘要：\n\n建议补充表 1 置信区间。",
  );

  assert.equal(typeof mod.mergeSessionMessagesMap, "function");
  const latest = { s1: 2, s2: 1 };
  const initial = { s1: [{ message_ref: "m-new:user", role: "user", content: "newest" }] };
  const afterStale = mod.mergeSessionMessagesMap(
    initial,
    "s1",
    [{ message_ref: "m-old:user", role: "user", content: "stale" }],
    1,
    latest,
  );
  assert.equal(afterStale, initial, "stale response (seq 1 < 2) must be dropped");

  const afterFresh = mod.mergeSessionMessagesMap(
    initial,
    "s2",
    [{ message_ref: "m-s2:user", role: "user", content: "session 2" }],
    1,
    latest,
  );
  assert.equal(afterFresh.s1.length, 1);
  assert.equal(afterFresh.s2[0].content, "session 2");

  assert.equal(typeof mod.resolveDefaultSelectedSessionRef, "function");
  const sessions = [
    { session_ref: "s-primary", session_kind: "assistant", is_primary: true, is_busy: true },
    { session_ref: "s-second", session_kind: "assistant", is_primary: false, is_busy: false },
  ];
  assert.equal(mod.resolveDefaultSelectedSessionRef(sessions, null), "s-primary");
  assert.equal(mod.resolveDefaultSelectedSessionRef(sessions, "s-second"), "s-second");
  assert.equal(mod.resolveDefaultSelectedSessionRef(sessions, "s-deleted"), "s-primary");
});

test("api.ts, companionAdapters.ts, and writingAdapters.ts wire real multi-session & /side while keeping snapshot honest", () => {
  const apiSource = readFileSync(resolve(import.meta.dirname, "../src/api.ts"), "utf8");
  assert.match(apiSource, /"DELETE"/);
  assert.match(apiSource, /fetchCompanionSessions/);
  assert.match(apiSource, /createCompanionSession/);
  assert.match(apiSource, /updateCompanionSession/);
  assert.match(apiSource, /fetchCompanionSessionMessages/);
  assert.match(apiSource, /fetchWritingSideSession/);
  assert.match(apiSource, /sendWritingSideMessage/);
  assert.match(apiSource, /clearWritingSideSession/);
  assert.match(apiSource, /forkWritingSideSession/);

  const writingAdaptersSource = readFileSync(
    resolve(import.meta.dirname, "../src/features/writing/writingAdapters.ts"),
    "utf8",
  );
  assert.match(writingAdaptersSource, /MULTI_SESSION_WRITING_ADAPTER/);
  assert.match(writingAdaptersSource, /REAL_SIDE_CHANNEL_SEAM/);
  assert.match(writingAdaptersSource, /supportsManualRefresh:\s*false/);
  assert.match(writingAdaptersSource, /mode:\s*"writing_inputs_materialization"/);

  const companionAdaptersSource = readFileSync(
    resolve(import.meta.dirname, "../src/features/companion/companionAdapters.ts"),
    "utf8",
  );
  assert.match(companionAdaptersSource, /adaptMultiSessionSeam/);
});
