import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const ts = require("typescript");

function loadDeclarations(relPath, wantedNames, scriptKind = ts.ScriptKind.TSX) {
  const url = new URL(relPath, import.meta.url);
  const source = readFileSync(url, "utf8");
  const parsed = ts.createSourceFile(url.pathname, source, ts.ScriptTarget.Latest, true, scriptKind);
  const wanted = new Set(wantedNames);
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
  return Object.fromEntries(
    wantedNames.map((name) => [name, context[name] ?? context.exports[name]]),
  );
}

test("mapStageCoreResult renders the 6-field Reasoning outcome and transition without legacy fields", () => {
  const { mapStageCoreResult } = loadDeclarations(
    "../src/ResearchOverview.tsx",
    ["dispositionNames", "record", "text", "rows", "pick", "mapStageCoreResult"],
  );
  assert.equal(typeof mapStageCoreResult, "function");

  const mapped = mapStageCoreResult({
    stage: "reasoning",
    status: "accepted",
    epoch: 2,
    source: { outcome_ref: "out-r10" },
    reason: null,
    content: {
      essence: "Adapter A improves stability under shift.",
      big_picture: "Shift robustness depends on variance damping.",
      reframing: "Focus on tail variance instead of mean accuracy.",
      key_findings: [
        { statement: "Tail variance dropped by 32%.", evidence_refs: ["ev-1", "ev-2"] },
      ],
      cruxes: [
        { problem: "Calibration drift on small sets", why_critical: "Blocks deployment" },
      ],
      question_impacts: [
        { question_ref: "q-root", statement: "Narrows root uncertainty." },
      ],
    },
    transition: {
      kind: "complete_quest",
      human_decision: { decision: "confirmed", reason: "Evidence suffices" },
      deliverables: [{ version_ref: "ver-1", title: "Final report", path: "report.md" }],
    },
  });

  const labels = Array.from(mapped.sections.map((section) => section.label));
  assert.deepEqual(labels, [
    "核心判断",
    "全局理解",
    "认知重构",
    "关键发现",
    "核心症结",
    "问题影响",
    "收口/推进方式",
    "收口审批结果",
    "拟交付成果",
  ]);
  assert.equal(mapped.sections[0].items[0].text, "Adapter A improves stability under shift.");
  assert.equal(mapped.sections[3].items[0].text, "Tail variance dropped by 32%.");
  assert.deepEqual(JSON.parse(JSON.stringify(mapped.sections[3].items[0].details)), { evidence_refs: ["ev-1", "ev-2"] });
  assert.equal(mapped.sections[4].items[0].title, "Calibration drift on small sets");
  assert.equal(mapped.sections[4].items[0].text, "Blocks deployment");
  assert.equal(mapped.sections[5].items[0].title, "q-root");
  assert.equal(mapped.sections[6].items[0].text, "建议结题确认");
  assert.ok(!labels.includes("父问题关联"));
  assert.ok(!labels.includes("证据支持情况"));
  assert.ok(!labels.includes("因果归因"));
  assert.equal("missing_evidence" in mapped.supplementary, false);
  assert.equal("research_synthesis" in mapped.supplementary, false);
});

test("autonomousStatusCopy handles direct, deepfetch, and null without crashing or forced-DeepFetch copy", () => {
  const { autonomousStatusCopy } = loadDeclarations(
    "../src/main.tsx",
    ["autonomousStatusCopy"],
  );
  assert.equal(typeof autonomousStatusCopy, "function");

  const nullCopy = autonomousStatusCopy(null);
  assert.match(nullCopy, /等待/);

  const directNullDf = autonomousStatusCopy({
    status: "pending",
    acquisition_mode: "direct",
    deepfetch: null,
    human_request: null,
    content_acceptance: { status: "not_attempted" },
  });
  assert.match(directNullDf, /direct/);
  assert.doesNotMatch(directNullDf, /强制/);

  const deepfetchNull = autonomousStatusCopy({
    status: "pending",
    acquisition_mode: "deepfetch",
    deepfetch: null,
    human_request: null,
    content_acceptance: { status: "not_attempted" },
  });
  assert.doesNotMatch(deepfetchNull, /强制/);

  const deepfetchRunning = autonomousStatusCopy({
    status: "running",
    acquisition_mode: "deepfetch",
    deepfetch: { required: true, status: "running" },
    human_request: null,
    content_acceptance: { status: "not_attempted" },
  });
  assert.match(deepfetchRunning, /DeepFetch 正在运行/);
  assert.doesNotMatch(deepfetchRunning, /强制/);

  const deepfetchDone = autonomousStatusCopy({
    status: "running",
    acquisition_mode: "deepfetch",
    deepfetch: { required: true, status: "succeeded" },
    human_request: null,
    content_acceptance: { status: "not_attempted" },
  });
  assert.match(deepfetchDone, /DeepFetch 已形成快照/);

  const ready = autonomousStatusCopy({
    status: "ready_for_reasoning_resume",
    acquisition_mode: "direct",
    deepfetch: null,
    human_request: null,
    content_acceptance: { status: "accepted" },
  });
  assert.match(ready, /可以恢复/);
});

test("ResearchLibrary avoids dangling separator when disposition is absent and translates r9-t10 labels", () => {
  const { humanLabel } = loadDeclarations(
    "../src/ResearchLibrary.tsx",
    ["humanLabel"],
  );
  assert.equal(humanLabel("next_cycle", "zh"), "建议进入下一轮");
  assert.equal(humanLabel("next_cycle", "en"), "Propose next cycle");
  assert.equal(humanLabel("complete_quest", "zh"), "建议结题确认");
  assert.equal(humanLabel("complete_quest", "en"), "Propose quest completion");
  assert.equal(humanLabel("direct", "zh"), "直达路线");
  assert.equal(humanLabel("deepfetch", "en"), "DeepFetch");

  const libSource = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(
    libSource,
    /\{humanLabel\(text\(item\.stage\), language\)\} · \{humanLabel\(text\(item\.disposition\), language\)\}/,
  );
  assert.match(libSource, /\["essence","核心判断","Core judgment"\]/);
  assert.match(libSource, /\["big_picture","全局理解","Big picture"\]/);
  assert.match(libSource, /\["reframing","认知重构","Reframing"\]/);
  assert.match(libSource, /record\.key_findings/);
  assert.match(libSource, /record\.cruxes/);
  assert.match(libSource, /record\.question_impacts/);
  assert.doesNotMatch(libSource, /result_state|scan_complete|content_base64|returned_bytes/);
});

test("QuestionTree furthestAcceptedStageResultCopy handles omitted or null disposition", () => {
  const { furthestAcceptedStageResultCopy } = loadDeclarations(
    "../src/QuestionTree.tsx",
    ["furthestAcceptedStageResultCopy"],
  );
  assert.equal(typeof furthestAcceptedStageResultCopy, "function");

  assert.equal(
    furthestAcceptedStageResultCopy({
      furthest_accepted_stage_result: {
        status: "accepted",
        source: "stage_projection",
        stage: "Reasoning",
        kind: "ScientificOutcome",
        result_ref: "out-1",
      },
    }),
    "ScientificOutcome · accepted",
  );
  assert.equal(
    furthestAcceptedStageResultCopy({
      furthest_accepted_stage_result: {
        status: "accepted",
        source: "stage_projection",
        stage: "Reasoning",
        kind: "ScientificOutcome",
        result_ref: "out-1",
        disposition: null,
      },
    }),
    "ScientificOutcome · accepted",
  );
  assert.equal(
    furthestAcceptedStageResultCopy({
      furthest_accepted_stage_result: {
        status: "accepted",
        source: "stage_projection",
        stage: "Bundle",
        kind: "BundleReport",
        result_ref: "rep-1",
        disposition: "realized",
      },
    }),
    "BundleReport · accepted · realized",
  );
});

test("ResearchOverview and main.tsx drop legacy Reasoning disposition and CandidateCompletion checks", () => {
  const overviewSource = readFileSync(new URL("../src/ResearchOverview.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(overviewSource, /OverviewFinding\s*=\s*\{[^}]*disposition:/);
  assert.doesNotMatch(overviewSource, /OverviewReasoningSkeleton\s*=\s*\{[^}]*disposition_label/);
  assert.doesNotMatch(overviewSource, /finding\.disposition/);

  const mainSource = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(mainSource, /acceptance\.disposition/);
  assert.doesNotMatch(mainSource, /transition\.kind === "CandidateCompletion"/);
  assert.doesNotMatch(mainSource, /transition\?\.kind === "CandidateCompletion"/);
  assert.doesNotMatch(mainSource, /强制 DeepFetch/);
});

test("direct creation card renders from transition.created_question_ref and DeepFetch checkpoint wait stays non-direct", () => {
  const { autonomousStatusCopy } = loadDeclarations(
    "../src/main.tsx",
    ["autonomousStatusCopy"],
  );
  const directCopy = autonomousStatusCopy(null, "question_direct_01");
  assert.match(directCopy, /direct/);
  assert.match(directCopy, /question_direct_01/);
  assert.match(directCopy, /跳过文献深检索/);

  const waitCopy = autonomousStatusCopy(null, null);
  assert.match(waitCopy, /等待/);
  assert.doesNotMatch(waitCopy, /direct/);

  const mainSource = readFileSync(new URL("../src/main.tsx", import.meta.url), "utf8");
  assert.match(
    mainSource,
    /const createdQuestionRef = typeof transition\?\.created_question_ref === "string"/,
  );
  assert.match(
    mainSource,
    /const showAutonomous = autonomousCreation !== null \|\| checkpoint !== null \|\| createdQuestionRef !== null;/,
  );
  assert.match(
    mainSource,
    /const autonomousDirect = autonomousCreation\?\.acquisition_mode === "direct"\s*\|\|\s*\(autonomousCreation === null && checkpoint === null && createdQuestionRef !== null\);/,
  );
});
