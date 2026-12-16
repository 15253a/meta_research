import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const apiSource = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");
const ast = ts.createSourceFile("api.ts", apiSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
const exportedFns = ["readResearchRef", "withReaderEntryPath", "researchContentDownloadUrl", "fetchResearchContent"];
const bodies = exportedFns.map((name) => {
  const node = ast.statements.find((s) => ts.isFunctionDeclaration(s) && s.name?.text === name);
  assert.ok(node, `${name} must exist in src/api.ts`);
  return node.getText(ast);
}).join("\n");

const transpiled = ts.transpileModule(
  `class ProductError extends Error { constructor(code) { super(code); this.code = code; } }
   async function readResearchJson(url, init) { return fetch(url, init).then((r) => r.json()); }
   ${bodies}
   exports.api = { readResearchRef, withReaderEntryPath, researchContentDownloadUrl, fetchResearchContent };`,
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } },
).outputText;

function loadApiHelpers(fetchImpl = globalThis.fetch) {
  const ctx = {
    exports: {},
    URLSearchParams,
    fetch: fetchImpl,
  };
  vm.runInNewContext(transpiled, ctx);
  return ctx.exports.api;
}

test("readResearchRef unwraps canonical ReaderRef arguments and preserves nested entry_path overrides", () => {
  const { readResearchRef, withReaderEntryPath } = loadApiHelpers();
  const canonical = {
    operation_id: "research_content.read",
    arguments: {
      source_ref: "src-unique",
      selection_path: "sub/dir",
      source_quest_ref: "quest-origin",
    },
  };
  const resolved = readResearchRef(canonical);
  assert.equal(resolved.operation_id, "research_content.read");
  assert.equal(resolved.source_ref, "src-unique");
  assert.equal(resolved.version_ref, undefined);
  assert.equal(resolved.selection_path, "sub/dir");
  assert.equal(resolved.source_quest_ref, "quest-origin");

  const withEntry = withReaderEntryPath(canonical, "weights/model.bin");
  assert.deepEqual(JSON.parse(JSON.stringify(withEntry)), {
    operation_id: "research_content.read",
    arguments: {
      source_ref: "src-unique",
      selection_path: "sub/dir",
      source_quest_ref: "quest-origin",
      entry_path: "weights/model.bin",
    },
  });
});

test("researchContentDownloadUrl and fetchResearchContent omit version_ref when reader omits it and include it when set", async () => {
  const calls = [];
  const mockFetch = async (input) => {
    calls.push(String(input));
    return new Response(
      JSON.stringify({
        source_ref: "upload-1",
        entry_path: "blob.bin",
        text: null,
        offset: 0,
        next_offset: null,
        total_bytes: 128,
        complete: true,
        media_type: "application/octet-stream",
        access_path: "/data/human-uploads/upload-1/blob.bin",
        hint: "Read-only path. Read directly in place (do not copy large files); write derived outputs to your workspace.",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };
  const { researchContentDownloadUrl, fetchResearchContent } = loadApiHelpers(mockFetch);

  const withoutVersion = {
    operation_id: "research_content.read",
    arguments: { source_ref: "upload-1" },
  };
  const urlNoVer = researchContentDownloadUrl("quest-1", withoutVersion, "blob.bin");
  const parsedNoVer = new URL(urlNoVer, "http://fixture");
  assert.equal(parsedNoVer.pathname, "/api/v1/research-content/download");
  assert.equal(parsedNoVer.searchParams.get("quest_ref"), "quest-1");
  assert.equal(parsedNoVer.searchParams.get("source_ref"), "upload-1");
  assert.equal(parsedNoVer.searchParams.get("entry_path"), "blob.bin");
  assert.equal(parsedNoVer.searchParams.has("version_ref"), false);

  const withVersion = {
    operation_id: "research_content.read",
    arguments: { source_ref: "asset-1", version_ref: "ver-9", entry_path: "report.pdf" },
  };
  const urlWithVer = researchContentDownloadUrl("quest-1", withVersion);
  const parsedWithVer = new URL(urlWithVer, "http://fixture");
  assert.equal(parsedWithVer.searchParams.get("version_ref"), "ver-9");
  assert.equal(parsedWithVer.searchParams.get("entry_path"), "report.pdf");

  const withSelection = {
    operation_id: "research_content.read",
    arguments: { source_ref: "dv-1", version_ref: "av-1", selection_path: "train", entry_path: "model.bin" },
  };
  const urlWithSel = researchContentDownloadUrl("quest-1", withSelection);
  const parsedWithSel = new URL(urlWithSel, "http://fixture");
  assert.equal(parsedWithSel.searchParams.get("selection_path"), "train");
  assert.equal(parsedWithSel.searchParams.get("entry_path"), "model.bin");

  const page = await fetchResearchContent("quest-1", {
    operation_id: "research_content.read",
    arguments: { source_ref: "upload-1", entry_path: "blob.bin" },
  }, 0);
  assert.equal(page.text, null);
  assert.equal(page.complete, true);
  assert.equal(page.next_offset, null);
  assert.equal(page.media_type, "application/octet-stream");
  assert.equal(calls.length, 1);
  const reqUrl = new URL(calls[0], "http://fixture");
  assert.equal(reqUrl.pathname, "/api/v1/research-content");
  assert.equal(reqUrl.searchParams.get("limit"), "16384");
  assert.equal(reqUrl.searchParams.has("version_ref"), false);
});

test("timelineHistoryApi uses page limit 25 and ResearchLibrary handles binary text=null without deprecated envelope flags", () => {
  const timelineApiSource = readFileSync(new URL("../src/timelineHistoryApi.ts", import.meta.url), "utf8");
  assert.match(timelineApiSource, /fetchResearchLibrary\([\s\S]*limit:\s*"25"/);
  assert.doesNotMatch(timelineApiSource, /fetchResearchLibrary\([\s\S]*limit:\s*"100"/);

  const librarySource = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");
  assert.match(librarySource, /bodyMeta\?\.text\s*===\s*null/);
  assert.match(librarySource, /researchContentDownloadUrl/);
  assert.doesNotMatch(librarySource, /result_state|scan_complete|content_base64|returned_bytes/);

  assert.doesNotMatch(apiSource, /result_state|scan_complete/);
});
