import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const timelineApiSource = readFileSync(new URL("../src/timelineHistoryApi.ts", import.meta.url), "utf8");
const apiSource = readFileSync(new URL("../src/api.ts", import.meta.url), "utf8");

test("Ticket #11: timelineHistoryApi accepts ref from slim question cards", () => {
  assert.match(timelineApiSource, /!\(item\.question_ref\s*\|\|\s*item\.ref\)/);
});

test("Ticket #11: api.ts drops legacy relation_count contract field", () => {
  assert.doesNotMatch(apiSource, /relation_count/);
});
