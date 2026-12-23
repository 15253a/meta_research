import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const timelineApiSource = readFileSync(new URL("../src/timelineHistoryApi.ts", import.meta.url), "utf8");
const overviewSource = readFileSync(new URL("../src/ResearchOverview.tsx", import.meta.url), "utf8");
const librarySource = readFileSync(new URL("../src/ResearchLibrary.tsx", import.meta.url), "utf8");
const apiSource = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");

test("Ticket #11: timelineHistoryApi and ResearchOverview accept ref and label from slim question cards", () => {
  assert.match(timelineApiSource, /!\(item\.question_ref\s*\|\|\s*item\.ref\)/);
  assert.match(overviewSource, /String\(item\.question_ref\s*\|\|\s*item\.ref\)/);
  assert.match(overviewSource, /questionItem\?\.name\s*\|\|\s*questionItem\?\.label/);
});

test("Ticket #11: ResearchLibrary drops content_hash, question_relations, inline judgments, and entries", () => {
  assert.doesNotMatch(librarySource, /content_hash|content_drifted/);
  assert.doesNotMatch(librarySource, /question_relations|relation_kind|relation_count|查看问题关系|View question relations|view:\s*"relations"/);
  assert.doesNotMatch(librarySource, /bodyMeta\.entries|Array\.isArray\(item\.judgments\)/);
  assert.doesNotMatch(apiSource, /relation_count/);
});

test("Ticket #11: ResearchLibrary aligns single-layer bodyMeta.items, item.label, 3 drawers, and baseline section", () => {
  assert.match(librarySource, /text\(item\.label\)/);
  assert.match(librarySource, /Array\.isArray\(bodyMeta\.items\)/);
  assert.match(librarySource, /section:\s*"selections"/);
  assert.match(librarySource, /section:\s*"references"/);
  assert.match(librarySource, /section:\s*"derived"/);
  assert.match(librarySource, /section:\s*"judgments"/);
  assert.match(librarySource, /section:\s*"notes"/);
  assert.match(librarySource, /section:\s*"runs"/);
  assert.match(librarySource, /section:\s*"evaluations"/);
  assert.doesNotMatch(librarySource, /relation:\s*"runs"|relation:\s*"evaluations"/);
});
