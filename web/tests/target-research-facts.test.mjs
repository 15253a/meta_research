import assert from "node:assert/strict";
import test from "node:test";
import { mergeOverviewTimelineTargets, observedTargetRetry, selectTarget, targetIsExecuting, targetResearchFacts } from "../src/targetResearchFacts.ts";

const target = { target_ref: "target:1", target_key: "trial", target_run_ref: "work:1", spec_hash: "hash:1", dependency_refs: [], status: "committed" };
const commit = (measurement) => ({ target_ref: "target:1", target_run_ref: "work:1", target_spec_hash: "hash:1", commit_ref: "commit:1",
  closure: { root_measurement: measurement, research_notes: [{ version_ref: "note:v1" }] } });

test("accepted work without an overall classification retains evaluation, missing metrics and exact sources", () => {
  const measurement = { execution_status: "executed", evaluation_status: "pending",
    metrics: { observed_loss: 0.25, validation_accuracy: null },
    formal_entities: [{ variant_run_ref: "run:1", evaluation_attempt_ref: null }],
    result_asset: { asset_ref: "observations", version_ref: "observations:v2" } };
  const accepted = commit(measurement);
  {
    const facts = targetResearchFacts(target, accepted);
    assert.equal(facts.summary, "研究记录已接纳");
    assert.equal(facts.result, null);
    assert.equal(facts.facts.find(item => item.label === "接纳").text, "研究记录已接纳");
    assert.equal(facts.pendingEvaluation, true);
    assert.equal(facts.technicalFailure, false);
    assert.equal(facts.facts.find(item => item.label === "评价").text, "执行已记录 · 评价待办");
    assert.equal(facts.sources.root_measurement.execution_status, "executed");
    assert.equal(facts.sources.root_measurement.evaluation_status, "pending");
    assert.equal(facts.sources.root_measurement.metrics, undefined);
    assert.equal(facts.sources.commit_ref, "commit:1");
    assert.equal(facts.sources.target_spec_hash, "hash:1");
    assert.deepEqual(facts.readableAssets, [
      { versionRef: "observations:v2", label: "读取结果原文" },
      { versionRef: "note:v1", label: "读取交接说明" },
    ]);
  }
});

test("snapshot scientific numbers are never presented as exact technical source values", () => {
  // response.json has already rounded this integer before the projection sees it.
  const measurement = JSON.parse('{"metrics":{"bootstrap_seed":14748774831839608929},"metrics_hash":"exact-metrics-hash","execution_status":"executed","result_document":{"seed":14748774831839608929},"result_asset":{"version_ref":"result:v1","source_bytes_sha256":"exact-original-hash"},"formal_entities":[{"variant_run_ref":"run:1","evaluation_attempt_ref":"eval:1","metrics":{"seed":14748774831839608929}}]}');
  const accepted = commit(measurement);
  accepted.closure.target_root_manifest = { manifest_ref: "manifest:1", payload_hash: "manifest-hash", entries: [{ path: "result.json", role: "result", content_hash: "exact-original-hash", binding: { version_ref: "result:v1" }, metadata: { seed: measurement.metrics.bootstrap_seed } }] };
  accepted.closure.research_notes[0].metadata = { seed: measurement.metrics.bootstrap_seed };
  const facts = targetResearchFacts(target, accepted);
  const displayed = JSON.stringify({ sources: facts.sources, notes: facts.notes });
  assert.ok(!displayed.includes("14748774831839609000"));
  assert.ok(!displayed.includes('"metrics":'));
  assert.equal(facts.sources.root_measurement.metrics_hash, "exact-metrics-hash");
  assert.equal(facts.sources.result_asset.source_bytes_sha256, "exact-original-hash");
  assert.equal(facts.sources.manifest.entries[0].content_hash, "exact-original-hash");
  assert.equal(facts.sources.root_measurement.formal_entities[0].evaluation_attempt_ref, "eval:1");
  assert.ok(facts.readableAssets.some(asset => asset.versionRef === "result:v1"));
});

test("accepted run-only work keeps its evaluation pending and out of technical failure", () => {
  const facts = targetResearchFacts(target, commit({ execution_status: "executed", evaluation_status: "pending", formal_entities: [{ variant_run_ref: "run:1", evaluation_attempt_ref: null }] }));
  assert.equal(facts.pendingEvaluation, true);
  assert.equal(facts.technicalFailure, false);
  assert.deepEqual(facts.runRefs, ["run:1"]);
  assert.deepEqual(facts.attemptRefs, []);
  assert.equal(facts.summary, "研究记录已接纳");
  assert.match(facts.facts.find(item => item.label === "评价").text, /评价待办/);
});

test("mixed work retains pending evaluation even when another execution has an attempt", () => {
  const facts = targetResearchFacts(target, commit({ formal_entities: [{ variant_run_ref: "run:1", evaluation_attempt_ref: "eval:1" }, { variant_run_ref: "run:2", evaluation_attempt_ref: null }] }));
  assert.equal(facts.pendingEvaluation, true);
  assert.deepEqual(facts.attemptRefs, ["eval:1"]);
  assert.match(facts.facts.find(item => item.label === "评价").text, /部分已评价/);
});

test("failed evaluation is displayed separately from the accepted research record and runs are counted once", () => {
  const facts = targetResearchFacts(target, commit({ formal_entities: [
    { variant_run_ref: "run:1", evaluation_attempt_ref: "eval:1", evaluation_status: "completed" },
    { variant_run_ref: "run:1", evaluation_attempt_ref: "eval:2", evaluation_status: "failed", metric_result_ref: null },
  ] }));
  assert.deepEqual(facts.runRefs, ["run:1"]);
  assert.equal(facts.failedAttempts, 1);
  assert.equal(facts.technicalFailure, false);
  assert.match(facts.facts.find(item => item.label === "评价").text, /1 项评价执行失败.*重试/);
  assert.equal(facts.summary, "研究记录已接纳");
});

test("a Target process and empty metrics cannot fabricate an actual method execution or evaluation", () => {
  const facts = targetResearchFacts({ ...target, status: "running" }, commit({ metrics: {}, formal_entities: [] }));
  assert.deepEqual(facts.runRefs, []);
  assert.deepEqual(facts.attemptRefs, []);
  assert.match(facts.facts.find(item => item.label === "实际执行").text, /方法执行待记录/);
  assert.match(facts.facts.find(item => item.label === "评价").text, /尚无可确认/);
});

test("mismatched historical commits cannot mark current execution accepted", () => {
  const facts = targetResearchFacts({ ...target, target_run_ref: "work:2", status: "technical_blocker" }, commit({ variant_run_ref: "run:1", evaluation_attempt_ref: "eval:1" }));
  assert.equal(facts.technicalFailure, true);
  assert.deepEqual(facts.runRefs, []);
  assert.match(facts.summary, /技术执行受阻/);
});

test("a changed Target spec never borrows the old run's accepted assets", () => {
  const facts = targetResearchFacts({ ...target, spec_hash: "hash:2" }, commit({ variant_run_ref: "run:1" }));
  assert.deepEqual(facts.runRefs, []);
  assert.equal(facts.sources.commit_ref, undefined);
});

test("human waiting is target scoped and preserves recorded responses for handoff", () => {
  const request = { request_ref: "request:1", target_assertion: { target_ref: "target:1" }, status: "open", obligation: "请判断投入范围", responses: [{ note: "先完成局部核验" }] };
  const facts = targetResearchFacts(target, undefined, [request, { ...request, request_ref: "other", target_assertion: { target_ref: "target:2" } }]);
  assert.match(facts.summary, /待人类答复/);
  assert.equal(facts.sources.human_requests.length, 1);
  assert.equal(facts.sources.human_requests[0].responses[0].note, "先完成局部核验");
});

test("research coordination is shown as adjustment rather than technical failure", () => {
  const facts = targetResearchFacts({ ...target, status: "semantic_barrier", blocker: { code: "target_semantic_change_required" } });
  assert.equal(facts.technicalFailure, false);
  assert.equal(facts.summary, "等待研究调整");
});

const workerFailure = {
  state: "failed",
  current_task: { kind: "target", target_ref: "target:1", run_ref: "work:1" },
  health: { checks: [{ name: "target_run_worker", status: "unavailable", reason: { code: "target_root_artifact_storage_unavailable" } }] },
};

test("an exact live Target worker failure overrides a still-running frontier without inventing accepted work", () => {
  const facts = targetResearchFacts({ ...target, status: "running" }, undefined, [], workerFailure);
  assert.equal(facts.summary, "Target 推进受阻");
  assert.equal(facts.technicalFailure, true);
  assert.equal(facts.result, "研究结果尚未接纳");
  assert.deepEqual(facts.artifactRefs, []);
});

test("runtime failures never leak into another Target, another Run, or accepted research facts", () => {
  for (const observation of [
    { ...workerFailure, current_task: { ...workerFailure.current_task, target_ref: "target:other" } },
    { ...workerFailure, current_task: { ...workerFailure.current_task, run_ref: "work:old" } },
    { ...workerFailure, current_task: { ...workerFailure.current_task, run_ref: null } },
    { ...workerFailure, state: "running" },
    { ...workerFailure, health: { checks: [{ name: "bundle_stage_worker", status: "unavailable" }] } },
    null,
  ]) {
    const facts = targetResearchFacts({ ...target, status: "running" }, undefined, [], observation);
    assert.equal(facts.summary, "Target 执行状态待确认");
    assert.equal(facts.technicalFailure, false);
  }
  const accepted = targetResearchFacts(target, commit({ formal_entities: [] }), [], workerFailure);
  assert.match(accepted.summary, /研究记录已接纳/);
  assert.equal(accepted.technicalFailure, false);
});

test("a paused current Target keeps its records and never pauses another Run or an accepted result", () => {
  const paused = { ...workerFailure, state: "paused" };
  const facts = targetResearchFacts({ ...target, status: "running" }, undefined, [], paused);
  assert.equal(facts.summary, "研究已暂停，保留 Target 记录");
  assert.equal(facts.technicalFailure, false);
  assert.equal(facts.sources.target_run_ref, "work:1");
  assert.deepEqual(facts.artifactRefs, []);
  assert.equal(targetResearchFacts({ ...target, target_run_ref: "work:other", status: "running" }, undefined, [], paused).summary, "Target 执行状态待确认");
  assert.match(targetResearchFacts(target, commit({}), [], paused).summary, /研究记录已接纳/);
});

const retryStatus = { ...workerFailure, current_task: { ...workerFailure.current_task, status: "running" },
  foreground: { quest_ref: "quest:1", cycle_ref: "cycle:1", question_ref: "question:1", stage: "bundle", status: "active" } };
const retryRoots = { quest_ref: "quest:1", limited: false, active_session_refs: ["session:1"], sessions: [{ session_ref: "session:1",
  kind: "target", stage: "bundle", cycle_ref: "cycle:1", question_ref: "question:1", target_ref: "target:1", run_ref: "work:1",
  is_current: true, is_executing: true, status: "executing" }] };

test("an exact active retry retains the previous error without presenting the Target as stalled", () => {
  const retry = observedTargetRetry(retryStatus, retryRoots);
  const facts = targetResearchFacts({ ...target, status: "running" }, undefined, [], retryStatus, retry);
  assert.equal(facts.summary, "Target 正在重试，上次入库受阻");
  assert.equal(facts.technicalFailure, true);
  assert.deepEqual(facts.artifactRefs, []);
  const otherFailure = { ...retryStatus, health: { checks: [{ ...workerFailure.health.checks[0], reason: { code: "provider_transport_unavailable" } }] } };
  assert.equal(observedTargetRetry(otherFailure, retryRoots).summary, "Target 正在重试，上次推进受阻");
  assert.match(targetResearchFacts(target, commit({}), [], retryStatus, retry).summary, /已接纳/);
  assert.equal(targetResearchFacts({ ...target, target_run_ref: "work:other", status: "running" }, undefined, [], retryStatus, retry).summary, "Target 执行状态待确认");
});

test("finalizing, uncertain or mismatched sessions cannot claim an active retry", () => {
  assert.equal(observedTargetRetry({ ...retryStatus, current_task: { ...retryStatus.current_task, status: "finalizing" } }, retryRoots), null);
  assert.equal(observedTargetRetry({ ...retryStatus, state: "paused" }, retryRoots), null);
  for (const roots of [null, { ...retryRoots, limited: true }, { ...retryRoots, quest_ref: "quest:other" },
    { ...retryRoots, active_session_refs: [] }, ...[
      { run_ref: "work:old" }, { target_ref: "target:other" }, { cycle_ref: "cycle:old" },
      { question_ref: "question:other" }, { is_current: false }, { is_executing: false }, { status: "waiting" },
    ].map(change => ({ ...retryRoots, sessions: [{ ...retryRoots.sessions[0], ...change }] }))]) {
    assert.equal(observedTargetRetry(retryStatus, roots), null);
  }
});

const execution = { target_ref: "target:1", target_run_ref: "work:1", root_session_ref: "root:1", attempt_ref: "attempt:1", attempt_generation: 1, fence_ref: "fence:1", status: "running" };
const liveTarget = { ...target, status: "running", current_execution: execution };
const exactRoots = { ...retryRoots, sessions: [{ ...retryRoots.sessions[0], root_session_ref: "root:1" }] };
test("precise execution wins over stale graph state while explicit historical selection remains readable", () => {
  const stopped = { ...liveTarget, target_ref: "old", current_execution: { ...execution, target_ref: "old", status: "stopped" } };
  assert.equal(selectTarget([stopped, liveTarget], null, exactRoots, retryStatus.foreground), liveTarget);
  assert.equal(selectTarget([stopped, liveTarget], "old", exactRoots, retryStatus.foreground), stopped);
  assert.match(targetResearchFacts(stopped).summary, /执行已停止.*尚未接纳/);
  assert.equal(targetResearchFacts(liveTarget).summary, "Target 正在开展工作");
  assert.match(targetResearchFacts({ ...liveTarget, current_execution: { ...execution, status: "completed" } }).summary, /执行已结束.*尚未接纳/);
  assert.match(targetResearchFacts(liveTarget, commit({})).summary, /已接纳/);
});
test("default execution requires the exact current root and foreground scope, including legacy evidence", () => {
  assert.equal(targetIsExecuting(liveTarget, exactRoots, retryStatus.foreground), true);
  assert.equal(targetIsExecuting({ ...target, status: "running" }, exactRoots, retryStatus.foreground), true);
  for (const roots of [null, { ...exactRoots, limited: true }, { ...exactRoots, quest_ref: "other" }, { ...exactRoots, active_session_refs: [] },
    ...[{ root_session_ref: "old" }, { run_ref: "old" }, { cycle_ref: "old" }, { question_ref: "old" }, { is_current: false }, { is_executing: false }, { status: "completed" }]
      .map(change => ({ ...exactRoots, sessions: [{ ...exactRoots.sessions[0], ...change }] }))]) {
    assert.equal(targetIsExecuting(liveTarget, roots, retryStatus.foreground), false);
  }
  for (const status of ["completed", "stopped", "pending", "failed", "unavailable"]) assert.equal(targetIsExecuting({ ...liveTarget, current_execution: { ...execution, status } }, exactRoots, retryStatus.foreground), false);
});

test("r9 #09: cancelled overview target carrying blocker details stays cancelled instead of blocked", () => {
  const entries = mergeOverviewTimelineTargets({
    cycleRef: "cycle:1",
    questionRef: "question:1",
    paused: false,
    overviewTargets: [
      {
        target_ref: "target:cancel1",
        target_key: "cancelled-high-risk",
        status: "cancelled",
        blocker: { code: "authorization_declined", summary_zh: "人类拒绝高风险执行" },
      },
    ],
    liveGraphTargets: [],
    liveCommits: [],
    sessions: [],
    recordedNodes: [],
  });
  assert.equal(entries.length, 1);
  assert.equal(entries[0].status, "已取消");
  assert.equal(entries[0].blocked, false);
  assert.equal(entries[0].executing, false);
});

