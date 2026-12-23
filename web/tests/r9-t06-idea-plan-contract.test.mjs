import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const ts = require("typescript");

function loadMapStageCoreResult() {
  const url = new URL("../src/ResearchOverview.tsx", import.meta.url);
  const source = readFileSync(url, "utf8");
  const parsed = ts.createSourceFile(url.pathname, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const wanted = new Set(["dispositionNames", "record", "text", "rows", "pick", "mapStageCoreResult"]);
  const nodes = parsed.statements.filter((node) => {
    if (ts.isFunctionDeclaration(node) && node.name && wanted.has(node.name.text)) return true;
    if (ts.isVariableStatement(node)) {
      return node.declarationList.declarations.some(
        (decl) => ts.isIdentifier(decl.name) && wanted.has(decl.name.text),
      );
    }
    return false;
  });
  const code = ts.transpileModule(
    nodes.map((node) => node.getText(parsed)).join("\n"),
    {
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.React,
      },
    },
  ).outputText;
  const context = { exports: {}, module: { exports: {} } };
  runInNewContext(code, context, { filename: url.pathname });
  return context.mapStageCoreResult ?? context.exports.mapStageCoreResult;
}

test("mapStageCoreResult handles flat IdeaSet, NoViableCandidate, and 3-block Plan without crashing", () => {
  const mapStageCoreResult = loadMapStageCoreResult();
  assert.equal(typeof mapStageCoreResult, "function");

  const ideaSet = mapStageCoreResult({
    stage: "idea",
    status: "accepted",
    epoch: 1,
    source: {},
    reason: null,
    content: {
      kind: "IdeaSet",
      candidates: [
        { key: "idea_a", direction: "Route A", rationale: "Strong signal", unknowns: "Tail risk", evidence_refs: [] },
      ],
      recommendation: "Prefer idea_a.",
      no_viable: null,
      notes: "",
    },
  });
  assert.equal(ideaSet.sections[0].label, "候选思路");
  assert.equal(ideaSet.sections[0].items[0].title, "Route A");
  assert.equal(ideaSet.sections[1].items[0].text, "Prefer idea_a.");

  const noViable = mapStageCoreResult({
    stage: "idea",
    status: "accepted",
    epoch: 1,
    source: {},
    reason: null,
    content: {
      kind: "NoViableCandidate",
      candidates: null,
      recommendation: null,
      no_viable: {
        summary: "No feasible direction.",
        considered: [{ approach: "Direct tuning", why_unviable: "Missing signal" }],
        overturn_conditions: ["New dataset"],
        evidence_refs: [],
      },
      notes: "",
    },
  });
  assert.ok(noViable.sections.some((s) => s.label === "暂无可推进路线" && s.items[0].text === "No feasible direction."));
  assert.ok(noViable.sections.some((s) => s.label === "已评估路线" && s.items[0].title === "Direct tuning"));

  const plan = mapStageCoreResult({
    stage: "plan",
    status: "accepted",
    epoch: 1,
    source: {},
    reason: null,
    content: {
      rationale: "Focus on ob_1 within appetite.",
      obligations: [
        { key: "ob_1", statement: "Check baseline", minimum_support: "1 run", status: "gap", evidence_uses: [], gap_reason: "Pending" },
      ],
      work_briefs: [
        { key: "brief_1", obligation_keys: ["ob_1"], goal: "Run baseline", design_and_constraints: "Fixed split", idea_refs: ["idea_a"] },
      ],
      gap_set: ["ob_1"],
      bundle_disposition: "work_required",
      selected_evidence_bindings: [],
    },
  });
  assert.ok(plan.sections.some((s) => s.label === "本轮取舍说明" && s.items[0].text === "Focus on ob_1 within appetite."));
  assert.ok(plan.sections.some((s) => s.label === "需要回答什么" && s.items[0].text === "Check baseline"));
  assert.ok(plan.sections.some((s) => s.label === "验证安排" && s.items[0].text === "Run baseline"));
});

test("no_new_work_required card reports scheduling status instead of claiming coverage", () => {
  const mainSource = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.ok(mainSource.includes("本轮暂不派发新工作任务"));
  assert.ok(!mainSource.includes("现有证据已经覆盖问题"));
  assert.ok(!mainSource.includes("没有新的验证缺口"));
  assert.ok(mainSource.includes("acceptance.gap_count"));
});
