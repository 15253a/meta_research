import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const ts = require("typescript");

function loadDeclarations(relPath, names, extraContext = {}) {
  const url = new URL(relPath, import.meta.url);
  const source = readFileSync(url, "utf8");
  const parsed = ts.createSourceFile(
    url.pathname,
    source,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TS,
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
