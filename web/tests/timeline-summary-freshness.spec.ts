import { expect, test } from "@playwright/test";
import { mergeTimelineSummaryNodes, type TimelineSummaryNode } from "../src/timelineSummaries.js";

function makeNode(key: string, summary: string | null = "已完成基线对照。"): TimelineSummaryNode {
  return {
    node_key: key,
    kind: "stage",
    cycle_ref: "cycle-14",
    question_ref: "question-14",
    stage: "plan",
    target_ref: null,
    summary,
    status: summary ? "ready" : "pending",
    source_hash: "hash-1",
    summarized_source_hash: summary ? "hash-1" : null,
    updated_at: summary ? 100 : null,
    sources: [],
  };
}

test("mergeTimelineSummaryNodes drops disappeared nodes while keeping prior prose for active nodes", () => {
  const prev: Record<string, TimelineSummaryNode> = {
    "stage:cycle-14:plan": makeNode("stage:cycle-14:plan", "上一版阶段摘要"),
    "target:cycle-14:old-target": {
      ...makeNode("target:cycle-14:old-target", "已移除的节点"),
      kind: "target",
      stage: "bundle",
      target_ref: "old-target",
    },
  };
  const incoming: TimelineSummaryNode[] = [
    makeNode("stage:cycle-14:plan", null),
  ];
  const merged = mergeTimelineSummaryNodes(prev, incoming, true);
  expect(Object.keys(merged)).toEqual(["stage:cycle-14:plan"]);
  expect(merged["stage:cycle-14:plan"]?.summary).toBe("上一版阶段摘要");
  expect(merged["target:cycle-14:old-target"]).toBeUndefined();
});
