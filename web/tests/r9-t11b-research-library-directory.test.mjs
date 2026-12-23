import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const librarySource = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");
const apiSource = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");

function loadApiHelpers(fetchImpl) {
  const ast = ts.createSourceFile("api.ts", apiSource, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  const exportedFns = ["readResearchRef", "withReaderEntryPath", "researchContentDownloadUrl", "fetchResearchContent"];
  const bodies = exportedFns
    .map((name) => {
      const node = ast.statements.find((s) => ts.isFunctionDeclaration(s) && s.name?.text === name);
      assert.ok(node, `${name} must exist in src/api.ts`);
      return node.getText(ast);
    })
    .join("\n");
  const transpiled = ts.transpileModule(
    `class ProductError extends Error { constructor(code) { super(code); this.code = code; } }
     async function readResearchJson(url, init) { return fetch(url, init).then((r) => r.json()); }
     ${bodies}
     exports.api = { readResearchRef, withReaderEntryPath, researchContentDownloadUrl, fetchResearchContent };`,
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } },
  ).outputText;
  const ctx = { exports: {}, URLSearchParams, fetch: fetchImpl };
  vm.runInNewContext(transpiled, ctx);
  return ctx.exports.api;
}

test("Ticket #11b: ResearchLibrary consumes single-layer directory bodyMeta.items and drills down cleanly", () => {
  assert.match(librarySource, /bodyMeta\?\.kind\s*===\s*"directory"/);
  assert.match(librarySource, /Array\.isArray\(bodyMeta\.items\)/);
  assert.match(librarySource, /value\.kind\s*===\s*"directory"\s*\?\s*`\$\{value\.path\}\/`\s*:\s*value\.path/);
  assert.match(librarySource, /read\(value\.reader\s*\?\?\s*withReaderEntryPath\(selected\.reader,\s*value\.path\),\s*value\.path\)/);
  // Paginated directory reads append subsequent items when next > 0.
  assert.match(
    librarySource,
    /\(value\.kind\s*===\s*"directory"\s*\|\|\s*value\.kind\s*===\s*"selections"\)\s*&&\s*next\s*>\s*0/,
  );
  // No legacy flat entries, hashes, asset_binding, offset_unit, or materialize_limit_bytes.
  assert.doesNotMatch(
    librarySource,
    /bodyMeta\.entries|asset_binding|offset_unit|materialize_limit_bytes|manifest_hash|selected_hash/,
  );
});

test("Ticket #11b: fetchResearchContent handles clamped directory limit=25 pagination and subdirectory drill-down", async () => {
  const requests = [];
  const mockFetch = async (input) => {
    const url = new URL(String(input), "http://fixture");
    requests.push(url);
    const entryPath = url.searchParams.get("entry_path");
    const offset = Number(url.searchParams.get("offset") || "0");
    if (!entryPath && offset === 0) {
      return new Response(
        JSON.stringify({
          source_ref: "asset_version_abc123456789",
          version_ref: "asset_version_abc123456789",
          entry_path: null,
          kind: "directory",
          subtree_bytes: 1024,
          access_path: "/data/run/content-views/asset_version_abc123456789",
          items: [
            {
              kind: "directory",
              path: "src",
              size: 512,
              access_path: "/data/run/content-views/asset_version_abc123456789/src",
              reader: {
                operation_id: "research_memory.content.read",
                arguments: {
                  source_ref: "asset_version_abc123456789",
                  version_ref: "asset_version_abc123456789",
                  entry_path: "src",
                },
              },
            },
          ],
          total: 26,
          offset: 0,
          limit: 25,
          next_offset: 25,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(
      JSON.stringify({
        source_ref: "asset_version_abc123456789",
        version_ref: "asset_version_abc123456789",
        entry_path: entryPath,
        kind: "directory",
        subtree_bytes: 512,
        access_path: "/data/run/content-views/asset_version_abc123456789__sub000000001",
        items: [
          {
            kind: "file",
            path: "src/main.py",
            size: 512,
            access_path: "/data/run/content-views/asset_version_abc123456789__sub000000001/main.py",
            reader: {
              operation_id: "research_memory.content.read",
              arguments: {
                source_ref: "asset_version_abc123456789",
                version_ref: "asset_version_abc123456789",
                entry_path: "src/main.py",
              },
            },
          },
        ],
        total: 1,
        offset: 0,
        limit: 25,
        next_offset: null,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  const { fetchResearchContent } = loadApiHelpers(mockFetch);
  const rootReader = {
    operation_id: "research_memory.content.read",
    arguments: { source_ref: "asset_version_abc123456789", version_ref: "asset_version_abc123456789" },
  };
  const rootPage = await fetchResearchContent("quest-1", rootReader, 0);
  assert.equal(rootPage.kind, "directory");
  assert.equal(rootPage.limit, 25);
  assert.equal(rootPage.next_offset, 25);
  assert.equal(requests[0].searchParams.get("limit"), "16384");

  const srcItem = rootPage.items[0];
  assert.equal(srcItem.kind, "directory");
  assert.equal(srcItem.path, "src");

  const subPage = await fetchResearchContent("quest-1", srcItem.reader, 0);
  assert.equal(subPage.kind, "directory");
  assert.equal(subPage.entry_path, "src");
  assert.equal(subPage.items[0].path, "src/main.py");
  assert.equal(requests[1].searchParams.get("entry_path"), "src");
  assert.equal(requests[1].searchParams.get("offset"), "0");
});
