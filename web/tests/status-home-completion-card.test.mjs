import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const ts = require("typescript");
const path = new URL("../src/StatusHome.tsx", import.meta.url);
const source = readFileSync(path, "utf8");
const parsed = ts.createSourceFile(path.pathname, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const targetFn = parsed.statements.find(
  node => ts.isFunctionDeclaration(node) && node.name?.text === "completionCardCopy",
);
assert.ok(targetFn, "completionCardCopy helper missing from StatusHome.tsx");
const javascript = ts.transpileModule(targetFn.getText(parsed), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;

function extractCopy(completionView) {
  const context = { exports: {} };
  runInNewContext(javascript, context, { filename: path.pathname });
  return context.exports.completionCardCopy(completionView);
}

test("completionCardCopy unwraps object goal_revision.goal without passing an object into React children", () => {
  const realBackendShape = {
    context_ref: "ctx-1",
    status: "awaiting_human",
    quest: { quest_ref: "quest-1", status: "active" },
    candidate_completion: {
      rationale: "All obligations satisfied.",
      deliverables: [],
    },
    source: { quest_ref: "quest-1", cycle_ref: "cycle-1", scientific_outcome_ref: "out-1" },
    goal_revision: {
      goal_revision_ref: "goal-rev-1",
      goal: {
        goal: "Measure causal probe generalization across splits.",
        completion_criteria: "All 3 splits evaluated with confidence intervals.",
      },
    },
    human_confirmation: { status: "preview_ready", preview: { status: "current", ref: "p-1", hash: "h-1" }, decision: null },
    domain_acceptance: { status: "not_attempted" },
  };
  const copy = extractCopy(realBackendShape);
  assert.equal(typeof copy.title, "string");
  assert.equal(copy.title, "Measure causal probe generalization across splits.");
  assert.equal(copy.completionCriteria, "All 3 splits evaluated with confidence intervals.");

  const html = renderToStaticMarkup(
    React.createElement(
      "section",
      null,
      React.createElement("h2", null, copy.title),
      copy.completionCriteria ? React.createElement("p", null, "完成标准：", copy.completionCriteria) : null,
    ),
  );
  assert.match(html, /Measure causal probe generalization across splits\./);
  assert.match(html, /All 3 splits evaluated with confidence intervals\./);
});

test("completionCardCopy falls back cleanly when goal_revision.goal is empty or absent", () => {
  const copy = extractCopy({
    candidate_completion: {},
    goal_revision: {},
  });
  assert.equal(copy.title, "研究成果已整理完成，请核对后决定是否结束项目");
  assert.equal(copy.completionCriteria, null);
});
