import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const ts = require("typescript");

function loadDeclarations(relPath, names, extraContext = {}) {
  const url = new URL(relPath, import.meta.url);
  const source = readFileSync(url, "utf8");
  const parsed = ts.createSourceFile(
    url.pathname,
    source,
    ts.ScriptTarget.Latest,
    true,
    relPath.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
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
  const context = { exports: {}, ...extraContext };
  runInNewContext(code, context, { filename: url.pathname });
  return context;
}

class FakeProductError extends Error {
  constructor(code, httpStatus) {
    super(code);
    this.code = code;
    this.httpStatus = httpStatus;
  }
}

test("isPermanentHumanResponseRejection clears IndexedDB on budget stale 409, conflict, and deterministic 18-codes, but retains transient 503", () => {
  const ctx = loadDeclarations("../src/api.ts", ["isPermanentHumanResponseRejection"], {
    ProductError: FakeProductError,
  });
  const fn = ctx.isPermanentHumanResponseRejection ?? ctx.exports.isPermanentHumanResponseRejection;
  assert.equal(typeof fn, "function");

  for (const code of [
    "quest_time_budget_revision_stale",
    "research_time_approval_request_mismatch",
    "research_time_approval_invalid",
    "research_time_approval_request_invalid",
    "quest_time_budget_already_unlimited",
    "quest_time_budget_correction_invalid",
    "human_request_response_conflict",
    "input.invalid",
    "reference.invalid",
    "resource.not_found",
    "access.denied",
    "precondition.failed",
    "resource.conflict",
    "idempotency.conflict",
    "fence.stale",
    "human_request_not_current",
    "human_request_not_found",
    "root_agent_human_request_scope_stale",
    "root_human_request_scope_stale",
    "idempotency_conflict",
  ]) {
    assert.equal(
      fn(new FakeProductError(code, 409)),
      true,
      `expected ${code} to be treated as permanent rejection`,
    );
  }

  // Transient server/network errors must remain recoverable in IndexedDB
  assert.equal(fn(new FakeProductError("service_unavailable", 503)), false);
  assert.equal(fn(new FakeProductError("network_timeout", 0)), false);
  assert.equal(fn(new Error("TypeError: Failed to fetch")), false);
});

test("humanRequestScopeStale recognizes budget stale, conflict, deterministic codes, and HTTP 409 ProductError", () => {
  const ctx = loadDeclarations("../src/HumanCollaboration.tsx", ["humanRequestScopeStale"], {
    ProductError: FakeProductError,
  });
  const fn = ctx.humanRequestScopeStale;
  assert.equal(typeof fn, "function");

  assert.equal(fn("quest_time_budget_revision_stale"), true);
  assert.equal(fn("human_request_response_conflict"), true);
  assert.equal(fn("human_request_not_current"), true);
  assert.equal(fn("resource.conflict"), true);
  assert.equal(fn("precondition.failed"), true);
  assert.equal(fn("fence.stale"), true);
  assert.equal(fn("any_code", new FakeProductError("any_code", 409)), true);
  assert.equal(fn("service_unavailable", new FakeProductError("service_unavailable", 503)), false);
});

test("RequestForm clears sealed state and triggers onChanged on HTTP 409 quest_time_budget_revision_stale", async () => {
  const stateSlots = [];
  const refSlots = [];
  const effectDeps = [];
  let cursorState = 0;
  let cursorRef = 0;
  let cursorEffect = 0;
  let pendingEffects = [];
  let onChangedCalls = 0;
  let capturedSubmit = null;

  const useState = (initial) => {
    const idx = cursorState++;
    if (!(idx in stateSlots)) stateSlots[idx] = typeof initial === "function" ? initial() : initial;
    return [stateSlots[idx], (next) => {
      stateSlots[idx] = typeof next === "function" ? next(stateSlots[idx]) : next;
    }];
  };
  const useRef = (initial) => {
    const idx = cursorRef++;
    if (!(idx in refSlots)) refSlots[idx] = { current: initial };
    return refSlots[idx];
  };
  const useEffect = (effect, deps) => {
    const idx = cursorEffect++;
    const prev = effectDeps[idx];
    if (!prev || !deps || deps.some((v, i) => !Object.is(v, prev[i]))) {
      effectDeps[idx] = deps;
      pendingEffects.push(effect);
    }
  };

  const ctx = loadDeclarations(
    "../src/HumanCollaboration.tsx",
    [
      "RequestForm",
      "isRecord",
      "reasonCode",
      "humanRequestScopeStale",
      "requestStatusLabel",
      "explicitRequestDecisions",
      "requestStatusTone",
      "humanReplyMaterials",
      "humanRequestReceiptPresentation",
    ],
    {
      React,
      useState,
      useRef,
      useEffect,
      useMemo: (f) => f(),
      usePageDraft: (_s, init) => useState(init),
      usePageReadingPosition: () => {},
      humanResponseDeliveryState: () => null,
      subscribeHumanResponseDelivery: () => () => {},
      pendingHumanRequestResponsePreview: async () => ({ request_ref: "req-1", decision: "provided" }),
      hasLegacyHumanRequestMaterial: () => false,
      HumanRequestMaterialReferences: () => null,
      HumanResponseReview: () => null,
      LibraryForm: () => null,
      TimeExtensionForm: (props) => {
        capturedSubmit = props.submit;
        return React.createElement("div", null, "time-ext-form");
      },
      NaturalLanguageMaterialForm: () => null,
      PermissionForm: () => null,
      hydratePendingHumanRequestRecovery: async () => {},
      pendingHumanRequestResponse: () => null,
      deliverPendingHumanRequestResponse: async () => {},
      respondToHumanRequest: async () => {
        throw new FakeProductError("quest_time_budget_revision_stale", 409);
      },
      retryHumanRequest: async () => ({ retry: { status: "succeeded" } }),
      ProductError: FakeProductError,
    },
  );

  const props = {
    request: {
      request_ref: "req-ext-1",
      request_id: "HR-EXT-1",
      revision: 1,
      issuer: "agent_runtime",
      quest_ref: "quest_1",
      kind: "research_time_extension",
      status: "open",
      obligation: "Extend budget",
      business_purpose: "More verification",
      acceptance_conditions: ["Approved"],
      required_authorization: null,
      direct_waiters: [],
      responses: [],
      evaluation: null,
      disposition: null,
    },
    commands: [],
    authorizations: [],
    selectedReplies: [],
    onChanged: () => { onChangedCalls += 1; },
    onReviewChange: () => {},
  };

  const renderOnce = () => {
    cursorState = 0;
    cursorRef = 0;
    cursorEffect = 0;
    pendingEffects = [];
    const tree = ctx.RequestForm(props);
    for (const eff of pendingEffects) eff();
    return renderToStaticMarkup(tree);
  };

  renderOnce();
  assert.equal(typeof capturedSubmit, "function");
  await capturedSubmit({ time_budget_decision: { decision: "approve", expected_revision: "a".repeat(64), additional_seconds: 3600 } }, "provided", "ok", true);
  const html = renderOnce();
  assert.equal(onChangedCalls, 1, "409 quest_time_budget_revision_stale must call onChanged()");
  assert.match(html, /任务已更新，这次回应未提交/);
});

test("ReadableOriginal renders View treatments button without guidance_hash (#9)", () => {
  const ctx = loadDeclarations(
    "../src/ResearchLibrary.tsx",
    ["text", "humanLabel", "ReadableOriginal"],
    { React },
  );
  const clicked = [];
  const body = JSON.stringify({
    meaning: "formally_submitted_guidance",
    constraint_ref: "constraint_abc123",
    status: "active",
    treatment_count: 2,
    guidance: {
      text: "Focus on calibration control.",
      strength: 3,
      semantic_scope: { kind: "quest", quest_ref: "quest_1" },
    },
  });
  const tree = ctx.ReadableOriginal({
    body,
    language: "zh",
    onTreatments: (constraintRef) => clicked.push(constraintRef),
  });
  const html = renderToStaticMarkup(tree);
  assert.match(html, /查看处理记录 \(2\)/);

  const buttons = [];
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (node.type === "button") buttons.push(node);
    if (node.props?.children) walk(node.props.children);
  };
  walk(tree);
  assert.equal(buttons.length, 1);
  buttons[0].props.onClick();
  assert.deepEqual(clicked, ["constraint_abc123"]);
});
