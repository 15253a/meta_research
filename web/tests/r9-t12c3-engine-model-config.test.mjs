import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { test } from "node:test";

const SRC_ROOT = fileURLToPath(new URL("../src", import.meta.url));

test("#12c-3 stageModelConfig pure helpers: engine-agnostic discovery, custom input detection, validation, and degraded copy", async () => {
  const mod = await import("../src/features/modals/stageModelConfig.ts");

  // Generic model ID validation (accepts non-gpt/custom models, rejects blanks/whitespace/control chars/>160)
  assert.equal(mod.isValidModelId("gpt-9.0-aurora"), true);
  assert.equal(mod.isValidModelId("claude-opus-4-6"), true);
  assert.equal(mod.isValidModelId("org/custom-model:v2"), true);
  assert.equal(mod.isValidModelId(""), false);
  assert.equal(mod.isValidModelId("   "), false);
  assert.equal(mod.isValidModelId("bad model"), false);
  assert.equal(mod.isValidModelId("bad\nmodel"), false);
  assert.equal(mod.isValidModelId("a".repeat(161)), false);

  // Non-Codex catalog normalization & header formatting
  const claudeCatalog = {
    engine_id: "claude",
    engine_display_name: "Claude Code",
    engine_status: "ready",
    observed_version: "2.4.0",
    source: "live",
    degraded: false,
    degraded_reason: null,
    observed_at: 1000,
    default_model: "claude-opus-4-6",
    models: [
      { model_id: "claude-opus-4-6", display_name: "Claude Opus 4.6", supported_reasoning_levels: ["low", "high", "max"] },
      { model_id: "claude-sonnet-4-5", display_name: "Claude Sonnet 4.5", supported_reasoning_levels: ["low", "high"] },
    ],
  };
  const discovered = mod.normalizeDiscoveredModels(claudeCatalog, ["claude-sonnet-4-5"]);
  assert.deepEqual(
    discovered.map((m) => m.model_id),
    ["claude-opus-4-6", "claude-sonnet-4-5"],
  );
  assert.equal(mod.describeEngineHeader(claudeCatalog), "Claude Code · v2.4.0");
  assert.equal(mod.describeCatalogDegradedNotice(claudeCatalog), null);
  assert.equal(mod.isCustomModelValue("claude-opus-4-6", discovered), false);
  assert.equal(mod.isCustomModelValue("claude-preview-2027", discovered), true);

  // Offline/degraded fallback never locks custom input and surfaces honest notice
  const offlineCatalog = {
    engine_id: "codex",
    engine_display_name: "Codex CLI",
    engine_status: "unavailable",
    observed_version: null,
    source: "fallback",
    degraded: true,
    degraded_reason: "offline",
    observed_at: null,
    default_model: null,
    models: [],
  };
  assert.equal(mod.isCustomModelValue("gpt-9.0-aurora", []), true);
  const notice = mod.describeCatalogDegradedNotice(offlineCatalog);
  assert.ok(notice && notice.includes("自定义"), `Expected degraded custom-input notice, got: ${notice}`);

  // Stage model validation catches blank stage while allowing unseen custom names
  assert.deepEqual(
    mod.validateStageModels({
      idea: "claude-opus-4-6",
      plan: "claude-sonnet-4-5",
      bundle: "custom-model-v9",
      target: "gpt-9.0-aurora",
      reasoning: "claude-opus-4-6",
    }),
    { valid: true, invalidStages: [] },
  );
  assert.deepEqual(
    mod.validateStageModels({
      idea: "claude-opus-4-6",
      plan: "   ",
      bundle: "custom-model-v9",
      target: "gpt-9.0-aurora",
      reasoning: "claude-opus-4-6",
    }),
    { valid: false, invalidStages: ["plan"] },
  );
});

test("#12c-3 SettingsCenterModal & api.ts remove locked-list disabled traps and wire dynamic refresh + custom model input", () => {
  const apiSrc = readFileSync(join(SRC_ROOT, "api.ts"), "utf8");
  const modalSrc = readFileSync(join(SRC_ROOT, "features/modals/SettingsCenterModal.tsx"), "utf8");

  assert.match(apiSrc, /\/api\/v1\/runtime\/models/, "api.ts must call /api/v1/runtime/models");
  assert.match(apiSrc, /fetchRuntimeModels/, "api.ts must export fetchRuntimeModels");
  assert.match(apiSrc, /model_catalog\?:/, "QuestRuntimeConditions must type optional model_catalog");

  assert.doesNotMatch(
    modalSrc,
    /推理强度固定为最高档/,
    "SettingsCenterModal must replace stale fixed-highest-effort copy with adaptive engine-agnostic copy",
  );
  assert.doesNotMatch(
    modalSrc,
    /（暂不可选）/,
    "SettingsCenterModal must not mark custom/unlisted stage models as unselectable",
  );
  assert.match(modalSrc, /刷新模型列表/, "SettingsCenterModal must offer on-demand model catalog refresh");
  assert.match(modalSrc, /CUSTOM_MODEL_OPTION/, "SettingsCenterModal must support custom model input mode");
});
