import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const ts = require("typescript");

function loadDeclarations(relativePath, names, extraContext = {}) {
  const sourceUrl = new URL(relativePath, import.meta.url);
  const source = readFileSync(sourceUrl, "utf8");
  const parsed = ts.createSourceFile(
    sourceUrl.pathname,
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  const wanted = new Set(names);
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
  const context = {
    exports: {},
    React,
    useId: () => "understanding-title",
    ...extraContext,
  };
  runInNewContext(code, context, { filename: sourceUrl.pathname });
  return { ...context, ...context.exports };
}

function emptyUnderstanding() {
  return {
    material_composition: [],
    work_already_done: [],
    claims_and_conditions: [],
    conflicts: [],
    gaps: [],
    unfinished_questions: [],
  };
}

function makeBasis(overrides = {}) {
  return {
    basis_ref: "basis-1",
    basis_hash: "a".repeat(64),
    kind: "prepared",
    freshness: "current",
    understanding: emptyUnderstanding(),
    sources: [],
    corrections: [],
    search_assessment: null,
    ...overrides,
  };
}

const { CreationUnderstanding, custodyStatus } = loadDeclarations(
  "../src/CreationUnderstanding.tsx",
  ["understandingFields", "sourceKind", "custodyStatus", "CreationUnderstanding"],
);

test("CreationUnderstanding hides empty buckets and keeps exact Chinese labels for populated ones", () => {
  const basis = makeBasis({
    understanding: {
      ...emptyUnderstanding(),
      material_composition: [{
        ref: "s1",
        text: "包含训练脚本和日志目录。",
        kind: "reported_work",
        conditions: [],
        sources: [{ material_key: "ref-1", location: "README.md" }],
      }],
      gaps: [{
        ref: "s2",
        text: "尚未给出消融实验对比。",
        kind: "agent_inference",
        conditions: ["仅基于当前目录"],
        sources: [],
      }],
    },
    sources: [{
      material_key: "ref-1",
      relative_path: "/data/project",
      selection_reason: null,
      source: { kind: "material_reference", reference_ref: "ref-1" },
      custody: null,
      binding: null,
      intake_state: null,
      coverage: { kind: "partial", unread_description: "未读完子目录" },
    }],
  });

  const html = renderToStaticMarkup(React.createElement(CreationUnderstanding, { basis }));
  assert.match(html, /<h3>资料构成<\/h3>/);
  assert.match(html, /<h3>证据缺口<\/h3>/);
  assert.doesNotMatch(html, /<h3>已完成工作<\/h3>/);
  assert.doesNotMatch(html, /<h3>已有结论与条件<\/h3>/);
  assert.doesNotMatch(html, /<h3>冲突<\/h3>/);
  assert.doesNotMatch(html, /<h3>尚未解决的问题<\/h3>/);
  assert.doesNotMatch(html, /当前资料未形成这一项结论/);
  assert.match(html, /<small>资料报告 · \/data\/project README\.md<\/small>/);
  assert.match(html, /<small>系统推断<\/small>/);
  assert.doesNotMatch(html, /<small>系统推断\s*·/);
});

test("CreationUnderstanding renders a single empty-state line when all six buckets are empty", () => {
  const html = renderToStaticMarkup(React.createElement(CreationUnderstanding, { basis: makeBasis() }));
  assert.doesNotMatch(html, /quest-understanding-grid/);
  assert.match(html, /<p class="quest-understanding-empty-note">当前尚未从挂载资料形成结构化要点。<\/p>/);
});

test("custodyStatus uses calm host-direct copy for unselected originals while preserving selected statuses", () => {
  assert.equal(
    custodyStatus({
      material_key: "m-ref",
      relative_path: "/data/repo",
      selection_reason: null,
      source: { kind: "material_reference", reference_ref: "m-ref" },
      custody: null,
      binding: null,
      intake_state: null,
      coverage: { kind: "partial", unread_description: "" },
    }),
    "原件保留在原路径，研究全流程只读可用。",
  );
  assert.equal(
    custodyStatus({
      material_key: "m-orig",
      relative_path: "notes.md",
      selection_reason: null,
      source: { kind: "original_file", reference_ref: "m-ref", path: "notes.md", observation_ref: "obs-1" },
      custody: null,
      binding: null,
      intake_state: null,
      coverage: { kind: "read", unread_description: "" },
    }),
    "原件保留在原路径，研究全流程只读可用。",
  );
  assert.equal(
    custodyStatus({
      material_key: "m-managed",
      relative_path: "notes.md",
      selection_reason: "保留原始数据",
      custody: "managed",
      binding: { version_ref: "v1" },
      intake_state: "accepted",
      coverage: { kind: "read", unread_description: "" },
    }),
    "已由系统保管选中的精确版本。",
  );
  assert.equal(
    custodyStatus({
      material_key: "m-linked",
      relative_path: "notes.md",
      selection_reason: "本地引用",
      custody: "linked_local",
      binding: { version_ref: "v2" },
      intake_state: "accepted",
      coverage: { kind: "read", unread_description: "" },
    }),
    "已建立选中版本的本地引用；来源变化会影响后续读取。",
  );
  assert.equal(
    custodyStatus({
      material_key: "m-pending",
      relative_path: "notes.md",
      selection_reason: "待入库",
      intake_state: "pending",
      coverage: { kind: "read", unread_description: "" },
    }),
    "已选择保管，正式接纳尚未完成。",
  );
  assert.equal(
    custodyStatus({
      material_key: "m-failed",
      relative_path: "notes.md",
      selection_reason: "入库失败",
      intake_state: "failed",
      coverage: { kind: "read", unread_description: "" },
    }),
    "正式接纳失败，尚未完成保管。",
  );
});

test("CreationUnderstanding omits blank 原资料 label when correction.original_sources is empty", () => {
  const basis = makeBasis({
    kind: "literature_revised",
    corrections: [{
      prior_statement_ref: "s1",
      disposition: "qualified",
      explanation: "已有文献补充了适用边界。",
      original_sources: [],
      literature_sources: [{ paper_id: "arxiv:2501.00001", locator: "Section 3" }],
    }],
  });
  const html = renderToStaticMarkup(React.createElement(CreationUnderstanding, { basis }));
  assert.doesNotMatch(html, /原资料：/);
  assert.match(html, /文献：arxiv:2501\.00001 · Section 3/);
});

test("error copy maps cover creation_understanding_invalid, creation_revision_invalid, and creation_reassessment_invalid", () => {
  const { messageFor } = loadDeclarations("../src/QuestCreation.tsx", ["messageFor"]);
  const { errorDetail } = loadDeclarations("../src/ManualCreation.tsx", ["errorDetail"]);
  const { generationFailureCopy } = loadDeclarations("../src/FirstQuestionProgress.tsx", ["generationFailureCopy"]);

  for (const code of [
    "creation_understanding_invalid",
    "creation_revision_invalid",
    "creation_reassessment_invalid",
  ]) {
    const questMsg = messageFor(code);
    assert.ok(questMsg && !questMsg.includes(code), `QuestCreation messageFor should map ${code}`);

    const manualMsg = errorDetail({ code }).message;
    assert.ok(manualMsg && manualMsg !== code, `ManualCreation errorDetail should map ${code}`);

    const progressMsg = generationFailureCopy(code);
    assert.ok(
      progressMsg && progressMsg !== "本次准备未能完成，请根据运行记录和原因代码检查后再重试。",
      `FirstQuestionProgress generationFailureCopy should map ${code}`,
    );
  }
});

test("FirstQuestionProgress failureBannerDetails merges notice and failure into one alert without duplicate retry copy", () => {
  const { failureBannerDetails } = loadDeclarations(
    "../src/FirstQuestionProgress.tsx",
    [
      "preparationRetryBlocked",
      "preparationReconciliationCopy",
      "deepfetchRequiresSuccessorBasis",
      "generationFailureCopy",
      "failureBannerDetails",
    ],
  );

  // Material understanding failure (r3 creation_understanding_invalid)
  const prepFail = failureBannerDetails({
    failed: true,
    preparationBlocked: false,
    generation: null,
    deepfetch: {
      request_ref: "df-1",
      status: "failed",
      run: null,
      preparation: { ref: "prep-1", retry_permitted: true },
      failure: { code: "creation_understanding_invalid" },
    },
  });
  assert.equal(prepFail.code, "creation_understanding_invalid");
  assert.match(prepFail.message, /资料初步理解结果格式校验未通过/);
  assert.match(prepFail.message, /目标、材料和已有草稿仍保留/);
  assert.equal((prepFail.message.match(/重试|重新生成/g) ?? []).length, 1);

  // Non-retryable DeepFetch failure guides successor DraftRevision without retry phrasing
  const hardFail = failureBannerDetails({
    failed: true,
    preparationBlocked: false,
    generation: null,
    deepfetch: {
      request_ref: "df-2",
      status: "failed",
      run: { attempt_ref: "att-1", provider_operation_retry_permitted: false },
      failure: { code: "codex_deepfetch_timeout" },
    },
  });
  assert.equal(hardFail.code, "codex_deepfetch_timeout");
  assert.match(hardFail.message, /当前记录不会自动重试/);
  assert.doesNotMatch(hardFail.message, /重新点击“生成第一个问题”/);

  // Unmapped retryable DeepFetch code avoids duplicate retry wording
  const unmappedFail = failureBannerDetails({
    failed: true,
    preparationBlocked: false,
    generation: null,
    deepfetch: {
      request_ref: "df-3",
      status: "failed",
      run: { attempt_ref: "att-2", provider_operation_retry_permitted: true },
      failure: { code: "some_brand_new_code" },
    },
  });
  assert.equal((unmappedFail.message.match(/重试|重新点击/g) ?? []).length, 1);
});

test("mergeDeepFetchLedger stays reference-stable when evicted or >60 events do not alter the visible window", () => {
  const { normalizeDeepFetchEvents, mergeDeepFetchLedger } = loadDeclarations(
    "../src/FirstQuestionProgress.tsx",
    ["MAX_DEEPFETCH_DISPLAY_EVENTS", "normalizeDeepFetchEvents", "mergeDeepFetchLedger"],
  );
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
  assert.equal(initial.items.length, 60);
  assert.equal(initial.items[0].sequence, 6);
  // Re-merging full 65 events (including evicted 1..5) must return the exact same ledger object!
  assert.equal(mergeDeepFetchLedger(initial, "req:att", events65), initial);
  // Merging an older snapshot (1..3) outside the 6..65 window must also return previous unchanged!
  assert.equal(mergeDeepFetchLedger(initial, "req:att", events65.slice(0, 3)), initial);
});
