import assert from "node:assert/strict";
import test from "node:test";
import {
  findAuthoritativeBlocksForStage,
  formatBlockActionLabelZh,
  resolveAuthoritativeBlockWithRefresh,
} from "../src/runtimeAlerts.ts";

test("authoritative blocks filter and action label formatting work without hard_block", () => {
  const blocks = [
    {
      block_id: "target:t1:target_rejection_limit_reached",
      scope_kind: "target",
      scope_ref: "t1",
      target_ref: "t1",
      run_ref: "tr_1",
      block_reason: "target_rejection_limit_reached",
      generation: 2,
      allowed_actions: ["acknowledge_and_continue"],
      summary: "Target paused",
      summary_zh: "工位已暂停",
      action_hint_zh: "确认后继续",
    },
    {
      block_id: "resource:provider:codex:default:rate_limited",
      scope_kind: "resource",
      scope_ref: "provider:codex:default",
      resource_key: "provider:codex:default",
      block_reason: "rate_limited",
      generation: 1,
      allowed_actions: ["reset_retry_budget"],
      summary: "Resource paused",
      summary_zh: "共享资源熔断",
      action_hint_zh: "恢复后重置",
    },
  ];
  assert.equal(findAuthoritativeBlocksForStage(blocks, "plan").length, 1);
  assert.equal(findAuthoritativeBlocksForStage(blocks, "bundle").length, 2);
  assert.equal(formatBlockActionLabelZh("acknowledge_and_continue"), "确认并继续");
  assert.equal(formatBlockActionLabelZh("reset_retry_budget"), "重置重试配额并继续");
});

test("resolveAuthoritativeBlockWithRefresh sends expected_generation and refreshes automatically on 409", async () => {
  const block = {
    block_id: "stage:run_1:stage_rejection_limit_reached",
    scope_kind: "stage",
    scope_ref: "run_1",
    run_ref: "run_1",
    block_reason: "stage_rejection_limit_reached",
    generation: 4,
    allowed_actions: ["acknowledge_and_continue"],
    summary: "Stage paused",
    summary_zh: "阶段暂停",
    action_hint_zh: "点击确认",
  };
  let refreshed = 0;
  let capturedPayload = null;
  const ok = await resolveAuthoritativeBlockWithRefresh(
    block,
    "acknowledge_and_continue",
    async () => { refreshed += 1; },
    async (payload) => {
      capturedPayload = payload;
      return {
        status: "resolved",
        block_id: block.block_id,
        scope_kind: "stage",
        scope_ref: "run_1",
        run_ref: "run_1",
        target_ref: null,
        resource_key: null,
        block_reason: block.block_reason,
        action: payload.action,
        previous_generation: 4,
        generation: 5,
        resolved_at: 1000,
      };
    },
  );
  assert.equal(refreshed, 1);
  assert.equal(capturedPayload.expected_generation, 4);
  assert.equal(ok?.generation, 5);

  let staleRefreshed = 0;
  const staleErr = Object.assign(new Error("resource.conflict"), { httpStatus: 409 });
  const staleRes = await resolveAuthoritativeBlockWithRefresh(
    block,
    "acknowledge_and_continue",
    async () => { staleRefreshed += 1; },
    async () => { throw staleErr; },
  );
  assert.equal(staleRes, null);
  assert.equal(staleRefreshed, 1);
});
