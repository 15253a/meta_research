import { expect, test, type Locator, type Page, type Route } from "@playwright/test";

import {
  DeterministicProduct,
  openAuthenticatedProduct,
} from "./support/deterministic-product.js";
import { attachFixedVisualPair } from "./support/fixed-reference.js";


const QUESTION = {
  title: "低照度显微图像中的稀有形态保真",
  unknown: "尚不明确哪种自监督去噪条件能保留稀有形态。",
  answer: "形成带反例和证据边界的比较结论。",
};

const ACCEPTED_PROPOSAL_CONTRACT = {
  sourceBackground: "rgb(242, 241, 255)",
  sourceBorder: "rgb(222, 221, 244)",
  requiredBorder: "rgb(98, 95, 231)",
  requiredFields: 4,
  fields: 6,
} as const;

const SNAPSHOT_MASK_ALLOWLIST = [
  {
    selector: ".lumen-connection code",
    reason: "durable feed revision",
  },
  {
    selector: ".quest-intent-header > div > span",
    reason: "durable Intent Session ref",
  },
  {
    selector: ".quest-intent-status",
    reason: "session status and bound draft revision",
  },
] as const;

type PublicReceipt = {
  status: string;
  issuer?: string;
  kind?: string;
  receipt_ref?: string;
  subject_ref?: string;
  payload_hash?: string;
  reason?: { code: string; upstream_step?: string };
};

type PublicQuestCreation = {
  initialization_id: string;
  status: string;
  quest_draft: {
    revision: number;
    hash: string;
    schema_ref: string;
    value: {
      goal: string;
      completion_criteria: string;
      time_budget: string;
      [key: string]: unknown;
    };
  };
  resource_envelope: null | {
    ref: string;
    hash: string;
    status: string;
    time_budget: string;
    hard_ceiling: { kind: string; seconds: number | null };
  };
  proposal: null | {
    ref: string;
    hash: string;
    status: string;
    literature_snapshot_ref: string | null;
    content: {
      title: string;
      unknown_statement: string;
      answer_shape: string;
      applicability_scope: string;
      background_context: string;
      requirements_constraints: string;
    };
  };
  proposal_generation: null | {
    status: string;
    failure: null | { code: string };
  };
  deepfetch: null | {
    request_ref: string;
    status: string;
    activity: string;
    freshness: string;
    progress: { completed: number; total: number };
    run: null | {
      run_ref: string;
      attempt_generation: number;
      attempt_started_at: number | null;
      attempt_completed_at: number | null;
      root_session_ref: string;
      native_session_ref: string | null;
      execution_receipt: null | PublicReceipt;
    };
    literature_snapshot: null | {
      status: string;
      snapshot_ref: string;
      completion: string;
      paper_count: number;
      fulltext_count: number;
      limitations: string[];
      receipt: PublicReceipt;
    };
    failure: null | { code: string };
  };
  confirmation_preview: null | {
    ref: string;
    hash: string;
    status: string;
    target_assertions: Array<{
      owner: string;
      operation: string;
      target_hash: string;
      may_change: string[];
      will_not_change: string[];
      preconditions: string[];
      risks: string[];
      stale_if: string[];
      bindings: Record<string, unknown>;
    }>;
  };
  intent_session: null | {
    turns: Array<{
      user_content: string;
      assistant_status: string;
      assistant_content: string | null;
      reason: null | { code: string };
    }>;
  };
  receipts: Record<string, PublicReceipt>;
  quest_ref?: string;
  memory_ref?: string;
  question_ref?: string;
  cycle_ref?: string;
};

let product: DeterministicProduct | undefined;

test.describe.configure({ timeout: 90_000 });

test.beforeEach(async () => {
  product = await DeterministicProduct.start();
});

test.afterEach(async () => {
  await product?.stop();
  product = undefined;
});

test("an upgraded recovering v1 Quest remains readable through the corrected Web", async ({
  page,
}) => {
  await product?.stop();
  product = await DeterministicProduct.start({ legacyState: "recovering" });
  const pageErrors: Error[] = [];
  page.on("pageerror", (error) => pageErrors.push(error));

  await openAuthenticatedProduct(page, runningProduct());
  const legacy = await publicCurrent(page);
  expect(legacy).toMatchObject({
    status: "recovering",
    quest_draft: {
      schema_ref: "meta-research/quest-initialization-draft/v1",
    },
  });

  const { dialog, opener } = await openCreation(page);
  await expect(dialog.getByRole("textbox", { name: "目标", exact: true })).toHaveValue(
    "保留升级前已确认的 legacy Quest。",
  );
  await expect(dialog.getByRole("textbox", { name: "边界", exact: true })).toHaveValue(
    "恢复期间仍可从公开 Web 检查既有 bundle。",
  );
  await expect(dialog.getByLabel("文献全文获取范围")).toHaveValue("oa_only");
  await expect(
    dialog.getByText("正在继续尚未完成的创建步骤", { exact: true }).first(),
  ).toBeVisible();
  expect(pageErrors).toEqual([]);

  await dialog.getByRole("button", { name: "关闭创建 Quest 窗口" }).click();
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

async function openCreation(page: Page) {
  const opener = page.getByRole("button", { name: "创建研究任务", exact: true });
  await opener.click();
  const dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  await expect(dialog).toBeVisible();
  return { dialog, opener };
}

function runningProduct(): DeterministicProduct {
  if (!product) throw new Error("deterministic product is not running");
  return product;
}

function dynamicSnapshotMasks(page: Page, dialog: Locator): Locator[] {
  return SNAPSHOT_MASK_ALLOWLIST.map(({ selector }) => (
    selector.startsWith(".lumen-") ? page.locator(selector) : dialog.locator(selector)
  ));
}

async function expectAcceptedProposalContract(dialog: Locator) {
  const contract = await dialog.evaluate((root) => {
    const source = root.querySelector(".quest-question-sourcebar");
    const fields = Array.from(root.querySelectorAll(".quest-question-fields .seed-field"));
    const required = fields.filter((field) => field.classList.contains("core"));
    if (!(source instanceof HTMLElement)) throw new Error("proposal sourcebar is missing");
    const sourceStyle = getComputedStyle(source);
    return {
      sourceBackground: sourceStyle.backgroundColor,
      sourceBorder: sourceStyle.borderTopColor,
      fields: fields.length,
      requiredFields: required.length,
      requiredBorderColors: required.map((field) => getComputedStyle(field).borderLeftColor),
      requiredBorderWidths: required.map((field) => getComputedStyle(field).borderLeftWidth),
    };
  });
  expect(contract).toEqual({
    sourceBackground: ACCEPTED_PROPOSAL_CONTRACT.sourceBackground,
    sourceBorder: ACCEPTED_PROPOSAL_CONTRACT.sourceBorder,
    fields: ACCEPTED_PROPOSAL_CONTRACT.fields,
    requiredFields: ACCEPTED_PROPOSAL_CONTRACT.requiredFields,
    requiredBorderColors: Array(ACCEPTED_PROPOSAL_CONTRACT.requiredFields).fill(
      ACCEPTED_PROPOSAL_CONTRACT.requiredBorder,
    ),
    requiredBorderWidths: Array(ACCEPTED_PROPOSAL_CONTRACT.requiredFields).fill("3px"),
  });
  await expect(
    dialog.getByText("系统已填入六字段；确认前都可修改", { exact: true }),
  ).toBeVisible();
}

async function fillRequiredBasis(
  dialog: Locator,
  goal: string,
  completionCriteria: string,
) {
  const goalField = dialog.getByRole("textbox", { name: "目标", exact: true });
  await goalField.fill(goal);
  await dialog.getByRole("textbox", { name: "边界", exact: true }).fill(completionCriteria);
  await goalField.blur();
  await expect(dialog.getByText("草案已自动保存", { exact: true })).toBeVisible();
}

async function selectReadyCompute(dialog: Locator) {
  const computeCard = dialog.getByLabel("本机计算卡");
  const probe = computeCard.getByRole("button", {
    name: /^(检测本机计算卡|重新检测)$/,
  });
  await probe.click();
  const device = computeCard.getByRole("button", {
    name: /Deterministic GPU.*GPU-deterministic-1/,
  });
  await expect(device).toBeVisible();
  await device.click();
  await expect(
    dialog.locator(".quest-compute-boundary").getByText("已绑定 1 张实际检测设备。", { exact: false }),
  ).toBeVisible();
}

async function generateReadyProposal(dialog: Locator) {
  const generate = dialog.getByRole("button", {
    name: /生成第一个问题|重新生成第一个问题/,
  });
  await generate.click();
  await waitForReadyProposal(dialog);
}

async function waitForReadyProposal(dialog: Locator) {
  await expect(
    dialog.getByText(
      "正在根据已保存的研究目标起草第一个问题。你可以继续使用右侧助手。",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(dialog.locator(".quest-proposal-state.generating code")).toHaveText(
    /proposal_generating|queued|running/,
  );
  await expect(dialog.getByLabel("首问题标题")).toHaveValue(QUESTION.title, {
    timeout: 12_000,
  });
  await expect(dialog.getByLabel("首问题要解决的未知")).toHaveValue(QUESTION.unknown);
  await expect(dialog.getByLabel("首问题的答案形态")).toHaveValue(QUESTION.answer);
  await expect(
    dialog.getByRole("region", { name: "确认影响摘要" }).getByText("创建前请核对以下影响", { exact: true }),
  ).toBeVisible();
}

test("the ready Proposal keeps the accepted violet source and six seed-field cards", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "验证固定 Proposal 视觉合同",
    "violet sourcebar 与六字段层级保持可辨认",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);

  await expectAcceptedProposalContract(dialog);
});

test("a completed Quest lands once on its accepted first Question", async ({
  page,
}) => {
  test.setTimeout(45_000);
  await product?.stop();
  product = await DeterministicProduct.start({ initializationFaults: false });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 390, height: 844 });
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "验证完成后首问题立即可发现",
    "完成后关闭创建窗口并定位到第一个正式 Question",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);

  const pending = await publicCurrent(page);
  expect(pending).not.toBeNull();
  expect(pending!.confirmation_preview?.status).toBe("current");
  expect(pending!.proposal?.status).toBe("current");
  expect(pending!.resource_envelope?.status).toBe("current");
  const firstQuestionTitle = await dialog.getByLabel("首问题标题").inputValue();
  const confirm = dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  });
  await expect(confirm).toBeEnabled();
  await confirm.click();

  await expect(dialog).toBeHidden({ timeout: 15_000 });
  const completed = await waitForPublicStatus(
    page,
    pending!.initialization_id,
    "completed",
  );
  const questionRef = completed.question_ref;
  expect(questionRef).toMatch(/^question_/);
  if (!questionRef) throw new Error("completed Quest omitted its formal Question identity");

  const route = new URL(page.url());
  expect(route.searchParams.get("view")).toBe("questions");
  expect(route.searchParams.get("panel")).toBe("question-tree");
  expect(route.searchParams.get("node")).toBe(questionRef);

  const tree = page.getByTestId("question-tree");
  await expect(tree).toBeVisible();
  const node = tree.locator(`[data-question-ref="${questionRef}"]`);
  await expect(node).toBeVisible();
  await expect(node).toHaveAttribute("aria-selected", "true");
  await expect(node).toContainText(firstQuestionTitle);
  await expect(node).toBeFocused();
  const handoffStatus = tree.getByRole("status", {
    name: `Quest 创建完成。第一个正式 Question：${firstQuestionTitle}。${questionRef} · 已定位到问题树当前节点`,
  });
  await expect(
    handoffStatus,
  ).toContainText(`第一个正式 Question：${firstQuestionTitle}`);
  await expect(
    handoffStatus,
  ).toContainText(`${questionRef} · 已定位到问题树当前节点`);
  const compactGeometry = await page.evaluate(() => ({
    clientWidth: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
  }));
  expect(compactGeometry.scrollWidth).toBeLessThanOrEqual(compactGeometry.clientWidth);

  const stableFocus = tree.getByRole("button", { name: "聚焦当前支线" });
  await stableFocus.focus();
  const stableUrl = page.url();
  await page.waitForTimeout(1_800);
  await expect(stableFocus).toBeFocused();
  expect(page.url()).toBe(stableUrl);
});

test("a second completed Quest keeps its handoff while the QuestionTree projection lags", async ({
  page,
}) => {
  test.setTimeout(60_000);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await openAuthenticatedProduct(page, runningProduct());

  let { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "建立旧 Quest 作为第二次创建的投影基线",
    "第二次完成前问题树只包含这个旧节点",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);
  await dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  }).click();
  await expect(dialog).toBeHidden({ timeout: 15_000 });

  const firstCreation = await publicCurrent(page);
  expect(firstCreation).toBeNull();
  const tree = page.getByTestId("question-tree");
  await expect(tree).toBeVisible();
  const firstQuestion = tree.locator("[data-question-ref]").first();
  await expect(firstQuestion).toBeVisible();
  const firstQuestionRef = await firstQuestion.getAttribute("data-question-ref");
  if (!firstQuestionRef) throw new Error("first completed Quest omitted its Question identity");
  expect(firstQuestionRef).toMatch(/^question_/);
  const oldQuestion = tree.locator(`[data-question-ref="${firstQuestionRef}"]`);

  ({ dialog } = await openCreation(page));
  await fillRequiredBasis(
    dialog,
    "第二个 Quest：完成后等待自己的首问题投影",
    "旧节点不得劫持第二次 completion handoff",
  );
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);
  const second = await publicCurrent(page);
  expect(second).not.toBeNull();
  const secondQuestionTitle = await dialog.getByLabel("首问题标题").inputValue();

  const beforeSecondCompletion = await page.evaluate(async () => {
    const response = await fetch("/api/v1/snapshot", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`snapshot failed: ${response.status}`);
    return response.json() as Promise<{
      question_tree: { items: Array<{ question_ref: string }> };
    }>;
  });
  expect(beforeSecondCompletion.question_tree.items.map((item) => item.question_ref))
    .toEqual([firstQuestionRef]);

  let releaseProjection!: () => void;
  const projectionReleased = new Promise<void>((resolveRelease) => {
    releaseProjection = resolveRelease;
  });
  let delayedSnapshotRequests = 0;
  const delayProjection = async (route: Route) => {
    delayedSnapshotRequests += 1;
    await projectionReleased;
    await route.continue();
  };
  await page.route("**/api/v1/snapshot", delayProjection);

  await dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  }).click();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
  const completedSecond = await waitForPublicStatus(
    page,
    second!.initialization_id,
    "completed",
  );
  const secondQuestionRef = completedSecond.question_ref;
  if (!secondQuestionRef) throw new Error("second completed Quest omitted its Question identity");
  expect(secondQuestionRef).not.toBe(firstQuestionRef);
  await expect.poll(() => delayedSnapshotRequests).toBeGreaterThan(0);

  const syncingStatus = tree.getByRole("status", {
    name: `Quest 创建完成。第一个正式 Question：${secondQuestionTitle}。${secondQuestionRef} · 问题树 Projection 正在同步`,
  });
  await expect(syncingStatus).toBeVisible();
  expect(new URL(page.url()).searchParams.get("node")).toBe(secondQuestionRef);
  await expect(tree.locator(`[data-question-ref="${secondQuestionRef}"]`)).toHaveCount(0);
  await expect(oldQuestion).toHaveAttribute("aria-selected", "true");

  releaseProjection();
  const secondQuestion = tree.locator(`[data-question-ref="${secondQuestionRef}"]`);
  await expect(secondQuestion).toBeVisible({ timeout: 15_000 });
  await page.unroute("**/api/v1/snapshot", delayProjection);
  await expect(secondQuestion).toHaveAttribute("aria-selected", "true");
  await expect(oldQuestion).toHaveCount(0);
  await expect(secondQuestion).toContainText(secondQuestionTitle);
  await expect(secondQuestion).toBeFocused();
  await expect(tree.getByRole("status", {
    name: `Quest 创建完成。第一个正式 Question：${secondQuestionTitle}。${secondQuestionRef} · 已定位到问题树当前节点`,
  })).toHaveCount(1);
  expect(new URL(page.url()).searchParams.get("node")).toBe(secondQuestionRef);

  const stableFocus = tree.getByRole("button", { name: "聚焦当前支线" });
  await stableFocus.focus();
  const stableUrl = page.url();
  await page.waitForTimeout(1_800);
  await expect(stableFocus).toBeFocused();
  expect(page.url()).toBe(stableUrl);
});

test("a stale completed Snapshot starts a new Quest instead of reopening the accepted initialization", async ({
  page,
}) => {
  test.setTimeout(45_000);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "验证完成后立即开始下一项研究",
    "慢 Snapshot 不能把已完成 initialization 重新装回创建窗口",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);

  const pending = await publicCurrent(page);
  expect(pending).not.toBeNull();
  const frozenSnapshot = await page.evaluate(async () => {
    const response = await fetch("/api/v1/snapshot", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`snapshot failed: ${response.status}`);
    return response.json() as Promise<{
      revision: number;
      quest_creation: { current: PublicQuestCreation | null };
      [key: string]: unknown;
    }>;
  });
  expect(frozenSnapshot.quest_creation.current).toMatchObject({
    initialization_id: pending!.initialization_id,
    status: "proposal_ready",
  });
  const freezePreCompletionSnapshot = async (route: Route) => {
    await route.fulfill({ json: frozenSnapshot });
  };
  await page.route("**/api/v1/snapshot", freezePreCompletionSnapshot);

  await dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  }).click();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
  await expect(page.locator(".lumen-connection code")).toHaveText(
    `rev ${frozenSnapshot.revision}`,
  );

  const reopened = await openCreation(page);
  await page.unroute("**/api/v1/snapshot", freezePreCompletionSnapshot);
  await expect.poll(async () => {
    const current = await publicCurrent(page);
    return {
      present: current !== null,
      reusesCompletedInitialization:
        current?.initialization_id === pending!.initialization_id,
    };
  }).toEqual({ present: true, reusesCompletedInitialization: false });
  await expect(reopened.dialog.getByRole("textbox", {
    name: "目标",
    exact: true,
  })).toHaveValue("");
  await expect(reopened.dialog).toBeVisible();
});

test("DeepFetch unfolds real progress and its accepted snapshot inside the same Quest window", async ({
  page,
}) => {
  test.setTimeout(45_000);
  await page.setViewportSize({ width: 800, height: 1000 });
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  const session = dialog.getByRole("complementary", {
    name: "讨论 Quest 与第一问",
  });
  await fillRequiredBasis(
    dialog,
    "用真实 Web Research 核查低照度显微去噪的证据边界",
    "形成带论文账本、全文限制和反例的第一问",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);

  const deepfetchChoice = dialog.getByRole("button", { name: "先运行 DeepFetch" });
  await deepfetchChoice.click();
  await expect(deepfetchChoice).toHaveAttribute("aria-pressed", "true");
  await dialog.getByLabel("文献全文获取范围").selectOption("oa_only");
  await dialog.getByRole("button", { name: /^(检测全文获取|重新检测全文获取)$/ }).click();
  await expect(dialog.getByTestId("acquisition-session-status")).toHaveText("公开全文可用");
  const preparation = dialog.getByTestId("first-question-progress");
  await expect(preparation).toHaveCount(0);
  await expect(session).toBeVisible();

  await dialog.getByRole("button", { name: "生成第一个问题" }).click();
  await expect(preparation).toBeVisible({ timeout: 8_000 });
  const progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toBeVisible();
  await expect(progress).toHaveAttribute("aria-valuemax", "4");
  await expect(dialog.getByRole("main").getByTestId("first-question-progress")).toHaveCount(1);
  await expect(preparation.getByText("最近活动", { exact: true })).toHaveCount(1);
  await expect(preparation.locator(".first-question-activity")).toHaveCount(1);
  await expect(session).toBeVisible();
  const summary = preparation.getByTestId("deepfetch-summary");
  await expect(summary).toContainText("本轮保留 2 篇论文，1 篇有全文", {
    timeout: 12_000,
  });
  await expect(summary).toContainText("第二篇论文没有可合法获取的开放全文。");
  await expect(dialog.getByLabel("首问题标题")).toHaveValue(QUESTION.title, {
    timeout: 15_000,
  });
  await expect(dialog.getByLabel("首问题背景上下文")).toHaveValue(
    "DeepFetch 已核查两篇论文；一篇没有可合法获取的开放全文。",
  );
  await expect(progress).toHaveAttribute("aria-valuenow", "4");
  await expect(progress).toHaveAttribute("aria-valuetext", "四个阶段已完成");
  await expect(preparation).not.toHaveClass(/is-active/);
  await expect(preparation).toContainText("第一个问题准备好了");
  await expect(preparation.getByText("最近活动", { exact: true })).toHaveCount(1);
  await expect(preparation.locator(".first-question-activity")).toHaveCount(1);
  await expect(preparation.getByTestId("proposal-output")).toBeVisible();
  await expectAcceptedProposalContract(dialog);

  const current = await publicCurrent(page);
  expect(current).toMatchObject({
    status: "proposal_ready",
    deepfetch: {
      status: "succeeded",
      freshness: "current",
      progress: { completed: 5, total: 5 },
      run: {
        attempt_generation: 1,
        native_session_ref: "chrome-deepfetch-native-session",
        execution_receipt: { status: "accepted", issuer: "agent_runtime" },
      },
      literature_snapshot: {
        status: "accepted",
        completion: "limited",
        paper_count: 2,
        fulltext_count: 1,
        receipt: { status: "accepted", issuer: "research_memory" },
      },
    },
  });
  expect(current?.proposal?.literature_snapshot_ref).toBe(
    current?.deepfetch?.literature_snapshot?.snapshot_ref,
  );
  expect(
    Object.values(current?.receipts ?? {}).every(
      (receipt) => receipt.status === "not_attempted",
    ),
  ).toBeTruthy();
  expect(current).not.toHaveProperty("quest_ref");
  expect(current).not.toHaveProperty("question_ref");
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await expect(
    dialog.getByRole("button", { name: "确认创建 Quest 与第一个问题" }),
  ).toBeEnabled();

  for (const viewport of [
    { width: 390, height: 844 },
    { width: 800, height: 1000 },
    { width: 1440, height: 1000 },
  ]) {
    await page.setViewportSize(viewport);
    await expect(preparation).toBeVisible();
    await expect(session).toBeVisible();
    const geometry = await page.evaluate(() => ({
      clientWidth: document.documentElement.clientWidth,
      scrollWidth: document.documentElement.scrollWidth,
    }));
    expect(geometry.scrollWidth).toBeLessThanOrEqual(geometry.clientWidth);
  }
});

test("DeepFetch shows durable progress and live elapsed time across reload", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  await openCreation(page);
  const basis = await publicCurrent(page);
  expect(basis).not.toBeNull();
  const snapshotBasis = await page.evaluate(async () => {
    const response = await fetch("/api/v1/snapshot", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`snapshot failed: ${response.status}`);
    return response.json() as Promise<{
      quest_creation?: { current?: Record<string, unknown> | null };
      [key: string]: unknown;
    }>;
  });

  let attemptGeneration = 1;
  let attemptStartedAt = Date.now() / 1_000 - 65;
  let attemptCompletedAt: number | null = null;
  let deepfetchStatus = "running";
  let deepfetchActivity = "web_research";
  let deepfetchCompleted = 2;
  let liveEventCount = 1;
  const applyRunningDeepFetch = (current: Record<string, unknown>) => {
    const questDraft = current.quest_draft as {
      revision: number;
      hash: string;
      value: Record<string, unknown>;
    };
    current.status = "proposal_generating";
    current.route = "deepfetch";
    questDraft.value = { ...questDraft.value, route: "deepfetch" };
    current.deepfetch = {
      request_ref: "deepfetch-request-elapsed",
      correlation_ref: "deepfetch-correlation-elapsed",
      basis_revision: questDraft.revision,
      basis_hash: questDraft.hash,
      scope_hash: "a".repeat(64),
      status: deepfetchStatus,
      activity: deepfetchActivity,
      progress: { completed: deepfetchCompleted, total: 5 },
      recent_events: [
        {
          sequence: 1,
          category: "session",
          status: "completed",
          label: "DeepFetch 会话已启动",
        },
        {
          sequence: 2,
          category: "web_search",
          status: "running",
          label: "正在执行 Web Search",
        },
      ].slice(0, liveEventCount),
      freshness: "current",
      authorization_receipt: null,
      run: {
        run_ref: "deepfetch-run-elapsed",
        status: deepfetchStatus === "failed" ? "failed" : "running",
        attempt_ref: `deepfetch-attempt-elapsed-${attemptGeneration}`,
        attempt_generation: attemptGeneration,
        attempt_started_at: attemptStartedAt,
        attempt_completed_at: attemptCompletedAt,
        root_session_ref: "deepfetch-root-elapsed",
        native_session_ref: null,
        fence_ref: "deepfetch-fence-elapsed",
        runtime_binding_hash: "b".repeat(64),
        provider_operation_retry_permitted: true,
        execution_receipt: null,
        failure: deepfetchStatus === "failed"
          ? { code: "deepfetch_web_evidence_invalid" }
          : null,
      },
      literature_snapshot: null,
      failure: deepfetchStatus === "failed"
        ? { code: "deepfetch_web_evidence_invalid" }
        : null,
    };
  };
  const projectRunningDeepFetch = async (route: Route) => {
    const snapshot = JSON.parse(JSON.stringify(snapshotBasis)) as {
      quest_creation?: { current?: Record<string, unknown> | null };
      [key: string]: unknown;
    };
    const current = snapshot.quest_creation?.current;
    if (!current) {
      await route.fulfill({ json: snapshot });
      return;
    }
    applyRunningDeepFetch(current);
    await route.fulfill({ json: snapshot });
  };
  const projectRunningDeepFetchView = async (route: Route) => {
    const current = JSON.parse(JSON.stringify(basis)) as Record<string, unknown>;
    applyRunningDeepFetch(current);
    await route.fulfill({ json: current });
  };
  await page.route("**/api/v1/snapshot", projectRunningDeepFetch);
  const exactViewPattern = `**/api/v1/quest-initializations/${basis!.initialization_id}`;
  await page.route(exactViewPattern, projectRunningDeepFetchView);

  await page.reload({ waitUntil: "domcontentloaded" });
  let dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  let preparation = dialog.getByTestId("first-question-progress");
  let progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toHaveAttribute("aria-valuemax", "4");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation).toHaveClass(/is-active/);
  await expect(progress).toHaveAttribute("aria-valuetext", "补充检索");
  await expect(progress.locator("[data-state='skipped']")).toContainText("理解已有资料");
  await expect(progress.locator("[data-state='current']")).toContainText("补充检索");
  await expect(progress.locator("[data-state='current']")).toHaveAttribute(
    "aria-current",
    "step",
  );
  await expect(preparation.getByText("最近活动", { exact: true })).toHaveCount(1);
  const liveEvents = preparation.getByTestId("deepfetch-live-events");
  await expect(liveEvents).toBeVisible();
  await expect(liveEvents).toContainText("DeepFetch 会话已启动");
  liveEventCount = 2;
  await expect(liveEvents).toContainText("正在执行 Web Search");
  const elapsed = preparation.locator(":scope > header > span");
  await expect(elapsed).toContainText(/已用时 01:\d{2}/);

  const beforeTick = await elapsed.textContent();
  await page.waitForTimeout(1_100);
  await expect.poll(() => elapsed.textContent()).not.toBe(beforeTick);
  await expect(progress).toHaveAttribute("aria-valuenow", "1");

  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation.locator(":scope > header > span")).toContainText(/已用时 01:\d{2}/);
  await expect(preparation.locator(":scope > header > span")).not.toContainText("00:00");

  attemptGeneration = 2;
  attemptStartedAt = Date.now() / 1_000;
  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation.locator(":scope > header > span")).toContainText(/已用时 00:0\d/);
  await expect(preparation.getByTestId("deepfetch-live-events")).toContainText("DeepFetch 会话已启动");

  attemptStartedAt = Date.now() / 1_000 - 190;
  attemptCompletedAt = Date.now() / 1_000 - 65;
  deepfetchStatus = "accepting";
  deepfetchActivity = "accepting_assets";
  deepfetchCompleted = 3;
  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  progress = preparation.getByLabel("第一问流程位置");
  // A scalar sub-run checkpoint does not establish accepted literature or a prepared research basis.
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation).toContainText("正在保留可用文献");
  const acceptingElapsed = preparation.locator(":scope > header > span");
  const acceptingBeforeTick = await acceptingElapsed.textContent();
  await page.waitForTimeout(1_100);
  await expect.poll(() => acceptingElapsed.textContent()).not.toBe(
    acceptingBeforeTick,
  );
  await expect(progress).toHaveAttribute("aria-valuenow", "1");

  deepfetchStatus = "succeeded";
  deepfetchActivity = "proposal_drafting";
  deepfetchCompleted = 4;
  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(progress).toHaveAttribute("aria-valuetext", "补充检索");
  const proposalElapsed = preparation.locator(":scope > header > span");
  const proposalBeforeTick = await proposalElapsed.textContent();
  await page.waitForTimeout(1_100);
  await expect.poll(() => proposalElapsed.textContent()).not.toBe(
    proposalBeforeTick,
  );
  await expect(progress).toHaveAttribute("aria-valuenow", "1");

  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  const reducedMotionBeforeTick = await proposalElapsed.textContent();
  await page.waitForTimeout(1_100);
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  expect(await progress.locator("[data-state='current'] i").evaluate(element => getComputedStyle(element, "::after").animationName)).toBe("none");
  await expect.poll(() => proposalElapsed.textContent()).not.toBe(
    reducedMotionBeforeTick,
  );
  await page.emulateMedia({ reducedMotion: "no-preference" });

  deepfetchCompleted = 5;
  deepfetchActivity = "complete";
  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  progress = preparation.getByLabel("第一问流程位置");
  // Even 5/5 does not imply all four preparation stages finished without their accepted outputs.
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation).toHaveClass(/is-active/);
  await expect(preparation.getByTestId("deepfetch-live-events")).toBeVisible();

  attemptGeneration = 3;
  attemptStartedAt = Date.now() / 1_000 - 3_177;
  attemptCompletedAt = attemptStartedAt + 3_177;
  deepfetchStatus = "failed";
  deepfetchActivity = "needs_retry";
  deepfetchCompleted = 1;
  await page.reload({ waitUntil: "domcontentloaded" });
  dialog = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  preparation = dialog.getByTestId("first-question-progress");
  const frozenElapsed = preparation.locator(":scope > header > span");
  progress = preparation.getByLabel("第一问流程位置");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");
  await expect(preparation).not.toHaveClass(/is-active/);
  await expect(preparation.getByText("最近活动", { exact: true })).toHaveCount(1);
  await expect(preparation.getByTestId("deepfetch-live-events")).toBeVisible();
  await expect(preparation.locator(".first-question-failure")).toHaveCount(1);
  await expect(preparation).toContainText("重新点击“生成第一个问题”会沿同一 correlation 创建新 Attempt");
  await expect(preparation).toContainText("本次准备未完成");
  await expect(frozenElapsed).toHaveText("本轮耗时 52:57");
  await expect(progress.locator('[aria-current="step"]')).toHaveCount(0);
  await page.waitForTimeout(1_100);
  await expect(frozenElapsed).toHaveText("本轮耗时 52:57");
  await expect(progress).toHaveAttribute("aria-valuenow", "1");

  await page.unroute("**/api/v1/snapshot", projectRunningDeepFetch);
  await page.unroute(exactViewPattern, projectRunningDeepFetchView);
});

test("non-retryable DeepFetch failures guide a new DraftRevision successor without replaying the Attempt", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const opened = await openCreation(page);
  await fillRequiredBasis(
    opened.dialog,
    "验证 DeepFetch hard failure 不会误导重试",
    "身份冲突或 provider_operation_retry_permitted=false 必须要求新的 DraftRevision successor",
  );

  let failureCode = "deepfetch_run_identity_conflict";
  let providerOperationRetryPermitted = true;
  const projectFailedDeepFetch = async (route: Route) => {
    const response = await route.fetch();
    const snapshot = await response.json() as {
      quest_creation?: { current?: Record<string, unknown> | null };
      [key: string]: unknown;
    };
    const current = snapshot.quest_creation?.current;
    if (!current) {
      await route.fulfill({ response, json: snapshot });
      return;
    }
    const questDraft = current.quest_draft as {
      revision: number;
      hash: string;
      value: Record<string, unknown>;
    };
    current.route = "deepfetch";
    questDraft.value = {
      ...questDraft.value,
      route: "deepfetch",
      resource_envelope_ref: "resource-envelope-fail-closed",
      resource_envelope_hash: "d".repeat(64),
    };
    current.resource_envelope = {
      ref: "resource-envelope-fail-closed",
      hash: "d".repeat(64),
      schema_ref: "meta-research/quest-resource-envelope/v1",
      status: "current",
      host_snapshot_ref: "host-snapshot-fail-closed",
      time_budget: "30d",
      hard_ceiling: { kind: "wall_clock", seconds: 2_592_000 },
      selected_device_uuids: ["GPU-deterministic-1"],
    };
    current.deepfetch = {
      request_ref: "deepfetch-request-fail-closed",
      correlation_ref: "deepfetch-correlation-fail-closed",
      basis_revision: questDraft.revision,
      basis_hash: questDraft.hash,
      scope_hash: "a".repeat(64),
      status: "failed",
      activity: "needs_retry",
      progress: { completed: 1, total: 5 },
      freshness: "current",
      authorization_receipt: {
        status: "accepted",
        issuer: "human_collaboration",
        kind: "deepfetch_request",
        receipt_ref: "receipt-deepfetch-fail-closed",
        subject_ref: "deepfetch-request-fail-closed",
        payload_hash: "b".repeat(64),
      },
      run: {
        run_ref: "deepfetch-run-fail-closed",
        status: "failed",
        attempt_ref: "deepfetch-attempt-fail-closed",
        attempt_generation: 2,
        root_session_ref: "deepfetch-root-fail-closed",
        native_session_ref: null,
        fence_ref: null,
        runtime_binding_hash: "c".repeat(64),
        provider_operation_retry_permitted: providerOperationRetryPermitted,
        execution_receipt: null,
        failure: { code: failureCode },
      },
      literature_snapshot: null,
      failure: { code: failureCode },
    };
    await route.fulfill({ response, json: snapshot });
  };
  await page.route("**/api/v1/snapshot", projectFailedDeepFetch);

  const assertHardFailure = async () => {
    await page.reload({ waitUntil: "domcontentloaded" });
    const dialog = page.getByRole("dialog", {
      name: "创建 Quest，并决定第一个研究问题",
    });
    const progress = dialog.getByTestId("first-question-progress");
    const failure = progress.locator(".first-question-failure");
    await expect(failure).toHaveCount(1);
    await expect(progress.locator(".first-question-notice")).toHaveCount(0);
    await expect(failure).toContainText("当前记录不会自动重试");
    await expect(failure).toContainText("修改并保存当前 Draft，形成新的 DraftRevision");
    await expect(failure).toContainText("重新准备 acquisition session");
    await expect(failure).toContainText("再次点击“生成第一个问题”创建 successor DeepFetch");
    await expect(failure).toContainText("只有无法形成有效 successor basis 时，才取消当前 initialization 后新建");
    await expect(failure).not.toContainText("需要新建 initialization 或交由人工检查");
    await expect(failure).not.toContainText("重新点击“生成第一个问题”");
    await expect(dialog.locator(".quest-footer")).toContainText(
      "修改并保存当前 Draft 形成新 DraftRevision，再准备 acquisition successor",
    );
    await expect(dialog.locator(".quest-footer")).not.toContainText("可沿同一 correlation 重试");
  };

  await assertHardFailure();
  failureCode = "codex_deepfetch_timeout";
  providerOperationRetryPermitted = false;
  await assertHardFailure();

  providerOperationRetryPermitted = true;
  await page.reload({ waitUntil: "domcontentloaded" });
  const retryable = page.getByRole("dialog", {
    name: "创建 Quest，并决定第一个研究问题",
  });
  await expect(retryable.getByTestId("first-question-progress").locator(".first-question-failure")).toContainText(
    "重新点击“生成第一个问题”会沿同一 correlation 创建新 Attempt",
  );
  await expect(retryable.locator(".quest-footer")).toContainText(
    "可沿同一 correlation 重试",
  );
  await page.unroute("**/api/v1/snapshot", projectFailedDeepFetch);
});

async function publicCurrent(page: Page) {
  return page.evaluate(async () => {
    const response = await fetch("/api/v1/quest-initializations/current", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`current failed: ${response.status}`);
    return response.json() as Promise<null | PublicQuestCreation>;
  });
}

async function publicSnapshotRevision(page: Page) {
  return page.evaluate(async () => {
    const response = await fetch("/api/v1/snapshot", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`snapshot failed: ${response.status}`);
    return Number((await response.json() as { revision: number }).revision);
  });
}

async function publicStatus(page: Page, initializationId: string) {
  return page.evaluate(async (id) => {
    const response = await fetch(`/api/v1/quest-initializations/${id}`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new Error(`view failed: ${response.status}`);
    return (await response.json()) as PublicQuestCreation;
  }, initializationId);
}

async function waitForPublicStatus(
  page: Page,
  initializationId: string,
  wanted: string,
  timeoutMs = 12_000,
) {
  const deadline = Date.now() + timeoutMs;
  let latest = await publicStatus(page, initializationId);
  while (latest.status !== wanted && Date.now() < deadline) {
    await page.waitForTimeout(75);
    latest = await publicStatus(page, initializationId);
  }
  expect(latest.status).toBe(wanted);
  return latest;
}

async function publicPost(page: Page, path: string, body: object = {}) {
  return page.evaluate(async ({ requestPath, requestBody }) => {
    const csrfCookie = document.cookie
      .split(";")
      .map((value) => value.trim())
      .find((value) => value.startsWith("meta_research_csrf="));
    if (!csrfCookie) throw new Error("authenticated CSRF cookie is missing");
    const csrf = decodeURIComponent(csrfCookie.split("=", 2)[1]);
    const response = await fetch(requestPath, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify(requestBody),
    });
    return {
      status: response.status,
      body: await response.json() as Record<string, unknown>,
    };
  }, { requestPath: path, requestBody: body });
}

async function publicPut(page: Page, path: string, body: object) {
  return page.evaluate(async ({ requestPath, requestBody }) => {
    const csrfCookie = document.cookie
      .split(";")
      .map((value) => value.trim())
      .find((value) => value.startsWith("meta_research_csrf="));
    if (!csrfCookie) throw new Error("authenticated CSRF cookie is missing");
    const csrf = decodeURIComponent(csrfCookie.split("=", 2)[1]);
    const response = await fetch(requestPath, {
      method: "PUT",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
        "X-CSRF-Token": csrf,
      },
      body: JSON.stringify(requestBody),
    });
    return {
      status: response.status,
      body: await response.json() as Record<string, unknown>,
    };
  }, { requestPath: path, requestBody: body });
}

async function sendIntent(dialog: Locator, message: string) {
  await dialog.getByLabel("在 Quest Drafting Session 中发消息").fill(message);
  await dialog.getByRole("button", { name: "发送消息" }).click();
  await expect(dialog.getByText(message, { exact: true })).toBeVisible();
}

async function expectMinimumTouchTarget(locator: Locator) {
  const box = await locator.boundingBox();
  expect(box, "critical control must have a rendered box").not.toBeNull();
  expect(box?.width ?? 0).toBeGreaterThanOrEqual(44);
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
}

async function openTechnicalDetails(dialog: Locator) {
  const details = dialog.locator("details", {
    hasText: "查看创建预览与提交回执",
  });
  if ((await details.getAttribute("open")) === null) {
    await details.getByText(
      "查看创建预览与提交回执",
      { exact: true },
    ).click();
  }
  await expect(details).toHaveAttribute("open", "");
  return details;
}

async function expectTargetAssertions(
  details: Locator,
  view: PublicQuestCreation,
) {
  const assertions = view.confirmation_preview?.target_assertions ?? [];
  expect(
    assertions
      .map((assertion) => `${assertion.owner}:${assertion.operation}`)
      .sort(),
  ).toEqual([
    "advancement_engine:activate_initial_cycle",
    "human_collaboration:issue_broad_research_authorization",
    "research_graph:accept_quest",
    "research_graph:accept_root_question",
    "research_memory:accept_question_content",
  ]);
  for (const assertion of assertions) {
    const record = details.getByRole("article").filter({
      hasText: `${assertion.owner} · ${assertion.operation}`,
    });
    await expect(record).toContainText(`target hash · ${assertion.target_hash}`);
    await expect(record).toContainText(
      `may change · ${assertion.may_change.join(" · ") || "none"}`,
    );
    await expect(record).toContainText(
      `will not change · ${assertion.will_not_change.join(" · ") || "none"}`,
    );
    await expect(record).toContainText(
      `preconditions · ${assertion.preconditions.join(" · ") || "none"}`,
    );
    await expect(record).toContainText(
      `risks · ${assertion.risks.join(" · ") || "none"}`,
    );
    await expect(record).toContainText(
      `stale if · ${assertion.stale_if.join(" · ") || "none"}`,
    );
    await expect(record).toContainText(
      `bindings · ${JSON.stringify(assertion.bindings)}`,
    );
  }
}

async function expectAcceptedReceipts(
  details: Locator | null,
  view: PublicQuestCreation,
) {
  const accepted = Object.entries(view.receipts).filter(
    ([, receipt]) => receipt.status === "accepted",
  );
  expect(accepted.map(([name]) => name).sort()).toEqual([
    "broad_research_authorization",
    "cycle_activation",
    "human_confirmation",
    "quest_goal",
    "question_content",
    "question_identity",
  ]);
  for (const [name, receipt] of accepted) {
    expect(receipt).toMatchObject({
      issuer: expect.any(String),
      kind: expect.any(String),
      receipt_ref: expect.any(String),
      subject_ref: expect.any(String),
      payload_hash: expect.stringMatching(/^[0-9a-f]{64}$/),
    });
    if (!details) continue;
    const record = details.getByRole("article").filter({
      hasText: `${name} · accepted`,
    });
    await expect(record).toContainText(`issuer · ${receipt.issuer}`);
    await expect(record).toContainText(`kind · ${receipt.kind}`);
    await expect(record).toContainText(`receipt · ${receipt.receipt_ref}`);
    await expect(record).toContainText(`subject · ${receipt.subject_ref}`);
    await expect(record).toContainText(`payload hash · ${receipt.payload_hash}`);
  }
}

test("compute and Intent stay independent without losing an unsaved draft edit", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "验证并行 Provider 响应不会覆盖人工草案",
    "并行期间的最后一次人工输入保持 durable",
  );

  const compute = dialog.getByRole("button", { name: /检测本机计算卡|正在检测/ });
  await compute.click();
  await expect(compute).toHaveText("正在检测…");

  const intent = dialog.getByLabel("在 Quest Drafting Session 中发消息");
  await intent.fill("并行解释当前计算配置");
  await dialog.getByRole("button", { name: "发送消息" }).click();
  await expect(dialog.getByText("并行解释当前计算配置", { exact: true })).toBeVisible();

  const cancel = dialog.getByRole("button", { name: "放弃创建" });
  await expect(cancel).toBeEnabled();
  await expect(intent).toBeDisabled();

  const goal = dialog.getByRole("textbox", { name: "目标", exact: true });
  const editedWhileComputeWasPending = "并行响应回来后仍须保留的人工草案";
  await expect(goal).toBeEnabled();
  await goal.fill(editedWhileComputeWasPending);

  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(goal).toHaveValue(editedWhileComputeWasPending);
  await expect(intent).toBeDisabled();

  await expect(
    dialog.getByRole("article").filter({
      hasText: "Drafting Session · completed",
    }),
  ).toContainText("建议先固定可证伪边界：并行解释当前计算配置", {
    timeout: 12_000,
  });
  await expect(intent).toBeEnabled();
  await expect.poll(async () => (await publicCurrent(page))?.quest_draft.value.goal).toBe(
    editedWhileComputeWasPending,
  );
});

for (const conflictExit of [
  {
    name: "Close",
    exit: async (page: Page, dialog: Locator) => {
      await dialog.getByRole("button", { name: "关闭创建 Quest 窗口" }).click();
    },
  },
  {
    name: "Escape",
    exit: async (page: Page, _dialog: Locator) => {
      await page.keyboard.press("Escape");
    },
  },
  {
    name: "backdrop",
    exit: async (page: Page, _dialog: Locator) => {
      await page.mouse.click(3, 3);
    },
  },
]) {
  test(`a CAS-conflict recovery window exits through ${conflictExit.name} without overwriting durable state`, async ({
    page,
  }) => {
    await openAuthenticatedProduct(page, runningProduct());
    let { dialog, opener } = await openCreation(page);
    const originalGoal = `CAS 冲突 ${conflictExit.name} 退出必须保留远端事实`;
    await fillRequiredBasis(
      dialog,
      originalGoal,
      "关闭 recovery window 不得把 stale 本地值写回",
    );
    const basis = await publicCurrent(page);
    expect(basis).not.toBeNull();

    const staleLocalGoal = `stale local ${conflictExit.name}`;
    const durableCriteria = `durable remote ${conflictExit.name}`;
    const goal = dialog.getByRole("textbox", { name: "目标", exact: true });
    await goal.fill(staleLocalGoal);
    const remote = await publicPut(
      page,
      `/api/v1/quest-initializations/${basis!.initialization_id}/draft`,
      {
        expected_draft_revision: basis!.quest_draft.revision,
        expected_draft_hash: basis!.quest_draft.hash,
        draft: {
          ...basis!.quest_draft.value,
          completion_criteria: durableCriteria,
        },
      },
    );
    expect(remote.status).toBe(200);
    const remoteSnapshotRevision = await publicSnapshotRevision(page);
    await expect.poll(async () => Number(
      (await page.locator(".lumen-connection code").textContent())?.replace("rev ", ""),
    )).toBeGreaterThanOrEqual(remoteSnapshotRevision);
    await goal.blur();

    await expect(dialog.getByRole("alert")).toContainText("quest_draft_stale");
    await expect(goal).toHaveValue(staleLocalGoal);
    await conflictExit.exit(page, dialog);
    await expect(dialog).toBeHidden();
    await expect(opener).toBeFocused();

    ({ dialog, opener } = await openCreation(page));
    await expect(dialog.getByRole("alert")).toBeHidden();
    await expect(dialog.getByRole("textbox", { name: "目标", exact: true })).toHaveValue(
      originalGoal,
    );
    await expect(dialog.getByRole("textbox", { name: "边界", exact: true })).toHaveValue(
      durableCriteria,
    );
    await expect(opener).not.toBeFocused();
  });
}

test("a remote same-init draft write cannot steal a local dirty CAS basis", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  const originalGoal = "本地与远端草案必须显式解决冲突";
  const originalCriteria = "不能以较新的 CAS basis 静默覆盖远端修改";
  await fillRequiredBasis(dialog, originalGoal, originalCriteria);
  const basis = await publicCurrent(page);
  expect(basis).not.toBeNull();

  const localGoal = "仍停留在浏览器里的未保存人工目标";
  const remoteCriteria = "另一标签已经保存的完成标准";
  const goal = dialog.getByRole("textbox", { name: "目标", exact: true });
  const remote = await publicPut(
    page,
    `/api/v1/quest-initializations/${basis!.initialization_id}/draft`,
    {
      expected_draft_revision: basis!.quest_draft.revision,
      expected_draft_hash: basis!.quest_draft.hash,
      draft: {
        ...basis!.quest_draft.value,
        completion_criteria: remoteCriteria,
      },
    },
  );
  expect(remote.status).toBe(200);
  await goal.fill(localGoal);
  const remoteSnapshotRevision = await publicSnapshotRevision(page);
  await expect.poll(async () => Number(
    (await page.locator(".lumen-connection code").textContent())?.replace("rev ", ""),
  )).toBeGreaterThanOrEqual(remoteSnapshotRevision);
  await goal.blur();

  await expect(dialog.getByRole("alert")).toContainText("quest_draft_stale");
  const reloadLatest = dialog.getByRole("button", {
    name: "载入最新 durable 版本并放弃本地未保存修改",
  });
  await expect(reloadLatest).toBeFocused();
  await expect(goal).toHaveValue(localGoal);
  await expect.poll(async () => {
    const current = await publicCurrent(page);
    return {
      goal: current?.quest_draft.value.goal,
      completionCriteria: current?.quest_draft.value.completion_criteria,
    };
  }).toEqual({
    goal: originalGoal,
    completionCriteria: remoteCriteria,
  });

  let rejectNextReload = true;
  const rejectReloadOnce = async (route: Route) => {
    if (rejectNextReload) {
      rejectNextReload = false;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({ detail: { code: "temporarily_unavailable" } }),
      });
      return;
    }
    await route.continue();
  };
  const exactViewPattern = `**/api/v1/quest-initializations/${basis!.initialization_id}`;
  await page.route(exactViewPattern, rejectReloadOnce);
  await reloadLatest.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "quest_initialization_unavailable:503",
  );
  await expect(reloadLatest).toBeVisible();
  await expect(reloadLatest).toBeFocused();
  await page.unroute(exactViewPattern, rejectReloadOnce);

  await reloadLatest.click();
  await expect(dialog.getByRole("alert")).toBeHidden();
  await expect(goal).toHaveValue(originalGoal);
  await expect(dialog.getByRole("textbox", { name: "边界", exact: true })).toHaveValue(remoteCriteria);

  const recoveredGoal = "显式载入远端版本后可以继续编辑";
  await goal.fill(recoveredGoal);
  await goal.blur();
  await expect.poll(async () => (await publicCurrent(page))?.quest_draft.value.goal).toBe(
    recoveredGoal,
  );
});

test("the unified Boundary reversibly preserves both legacy text segments at their limits", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(dialog, "验证统一边界的可逆映射", "建立初始边界");
  const background = dialog.getByRole("textbox", { name: "背景（可选）", exact: true });
  await expect(background).toHaveAttribute("maxlength", "12000");
  const fullBackground = "背".repeat(12_000);
  await background.fill(fullBackground);
  await background.blur();
  await expect.poll(async () => (
    await publicCurrent(page)
  )?.quest_draft.value.background_and_initial_direction).toBe(fullBackground);
  const boundary = dialog.getByRole("textbox", { name: "边界", exact: true });
  await expect(boundary).toHaveAttribute("maxlength", "12000");
  const basis = await publicCurrent(page);
  expect(basis).not.toBeNull();

  const completion = "完".repeat(4_000);
  const exclusions = "界".repeat(8_000);
  const separator = "\n\n范围与排除：";
  const literature = basis!.quest_draft.value.literature as Record<string, unknown>;
  const remote = await publicPut(
    page,
    `/api/v1/quest-initializations/${basis!.initialization_id}/draft`,
    {
      expected_draft_revision: basis!.quest_draft.revision,
      expected_draft_hash: basis!.quest_draft.hash,
      draft: {
        ...basis!.quest_draft.value,
        completion_criteria: completion,
        literature: {
          ...literature,
          scope_exclusions: exclusions,
        },
      },
    },
  );
  expect(remote.status).toBe(200);

  const combined = `${completion}${separator}${exclusions}`;
  await expect(boundary).toHaveValue(combined);
  await expect(boundary).toHaveAttribute("maxlength", String(combined.length));

  // Replacing a canonical legacy value with an over-capacity raw string must
  // fail visibly. It may not silently discard the tail that occupies the
  // separator's display-only character budget.
  await boundary.fill("裸".repeat(12_001));
  await expect(dialog.getByRole("alert")).toContainText("quest_boundary_too_long");
  await expect(boundary).toHaveValue(combined);
  await expect.poll(async () => {
    const current = await publicCurrent(page);
    const currentLiterature = current?.quest_draft.value.literature as
      | { scope_exclusions?: string }
      | undefined;
    return {
      completion: current?.quest_draft.value.completion_criteria,
      exclusions: currentLiterature?.scope_exclusions,
    };
  }).toEqual({ completion, exclusions });

  const editedCompletion = `成${completion.slice(1)}`;
  const editedExclusions = `${exclusions.slice(0, -1)}止`;
  await boundary.fill(`${editedCompletion}${separator}${editedExclusions}`);
  await boundary.blur();
  await expect.poll(async () => {
    const current = await publicCurrent(page);
    const currentLiterature = current?.quest_draft.value.literature as
      | { scope_exclusions?: string }
      | undefined;
    return {
      completion: current?.quest_draft.value.completion_criteria,
      exclusions: currentLiterature?.scope_exclusions,
    };
  }).toEqual({
    completion: editedCompletion,
    exclusions: editedExclusions,
  });
});

test("a delayed conflict reload cannot replace a newer SSE view with stale form data", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  const originalGoal = "恢复请求必须服从单调 durable view";
  const originalCriteria = "旧 GET 不得把新 revision 的字段静默改回";
  await fillRequiredBasis(dialog, originalGoal, originalCriteria);
  const initial = await publicCurrent(page);
  expect(initial).not.toBeNull();

  const localGoal = "本地尚未放弃的冲突目标";
  const goal = dialog.getByRole("textbox", { name: "目标", exact: true });
  await goal.fill(localGoal);
  const remoteB = await publicPut(
    page,
    `/api/v1/quest-initializations/${initial!.initialization_id}/draft`,
    {
      expected_draft_revision: initial!.quest_draft.revision,
      expected_draft_hash: initial!.quest_draft.hash,
      draft: {
        ...initial!.quest_draft.value,
        completion_criteria: "远端版本 B",
      },
    },
  );
  expect(remoteB.status).toBe(200);
  await goal.blur();

  const reloadLatest = dialog.getByRole("button", {
    name: "载入最新 durable 版本并放弃本地未保存修改",
  });
  await expect(reloadLatest).toBeFocused();
  const versionB = await publicStatus(page, initial!.initialization_id);

  let releaseReload!: () => void;
  const reloadRelease = new Promise<void>((resolve) => {
    releaseReload = resolve;
  });
  let markReloadStarted!: () => void;
  const reloadStarted = new Promise<void>((resolve) => {
    markReloadStarted = resolve;
  });
  const delayedReload = async (route: Route) => {
    markReloadStarted();
    await reloadRelease;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(versionB),
    });
  };
  const exactViewPattern = `**/api/v1/quest-initializations/${initial!.initialization_id}`;
  await page.route(exactViewPattern, delayedReload);
  await reloadLatest.click();
  await reloadStarted;

  const versionC = await publicPut(
    page,
    `/api/v1/quest-initializations/${initial!.initialization_id}/draft`,
    {
      expected_draft_revision: versionB.quest_draft.revision,
      expected_draft_hash: versionB.quest_draft.hash,
      draft: {
        ...versionB.quest_draft.value,
        completion_criteria: "远端版本 C（reload 在途时推进）",
      },
    },
  );
  expect(versionC.status).toBe(200);
  const revisionC = (versionC.body as unknown as PublicQuestCreation).quest_draft.revision;
  await expect.poll(async () => Number(
    (await page.locator(".lumen-connection code").textContent())?.replace("rev ", ""),
  )).toBeGreaterThanOrEqual(await publicSnapshotRevision(page));
  expect(revisionC).toBeGreaterThan(versionB.quest_draft.revision);
  // The shell revision proves the parent accepted the public Snapshot; the
  // workbench's visible bound-draft label proves its child effect observed C
  // before the deliberately stale response B is released.
  await expect(dialog.locator(".quest-intent-status")).toContainText(
    `绑定 draft r${revisionC}`,
  );

  releaseReload();
  await expect(dialog.getByRole("alert")).toContainText("quest_reload_stale");
  await expect(reloadLatest).toBeVisible();
  await expect(goal).toHaveValue(localGoal);
  await page.unroute(exactViewPattern, delayedReload);

  await reloadLatest.click();
  await expect(dialog.getByRole("alert")).toBeHidden();
  await expect(goal).toHaveValue(originalGoal);
  await expect(dialog.getByRole("textbox", { name: "边界", exact: true })).toHaveValue(
    "远端版本 C（reload 在途时推进）",
  );
});

test("a remote Proposal write requires an explicit durable reload before editing resumes", async ({
  page,
}) => {
  await openAuthenticatedProduct(page, runningProduct());
  const { dialog } = await openCreation(page);
  await fillRequiredBasis(
    dialog,
    "Proposal 并发编辑必须显式解决冲突",
    "远端与本地六字段都不能被静默覆盖",
  );
  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);

  const basis = await publicCurrent(page);
  expect(basis?.proposal).not.toBeNull();
  const localTitle = `${QUESTION.title}（尚未保存的本地复核）`;
  const remoteTitle = `${QUESTION.title}（另一标签已保存）`;
  const title = dialog.getByLabel("首问题标题");
  const delayLocalSave = async (route: Route) => {
    if (route.request().postData()?.includes(localTitle)) {
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 500));
    }
    await route.continue();
  };
  await page.route("**/api/v1/quest-initializations/*/proposal", delayLocalSave);
  await title.fill(localTitle);
  const remote = await publicPut(
    page,
    `/api/v1/quest-initializations/${basis!.initialization_id}/proposal`,
    {
      expected_draft_revision: basis!.quest_draft.revision,
      expected_draft_hash: basis!.quest_draft.hash,
      expected_proposal_ref: basis!.proposal!.ref,
      expected_proposal_hash: basis!.proposal!.hash,
      explicit_review: false,
      content: { ...basis!.proposal!.content, title: remoteTitle },
    },
  );
  expect(remote.status).toBe(200);
  await title.blur();

  const reloadLatest = dialog.getByRole("button", {
    name: "载入最新 durable 版本并放弃本地未保存修改",
  });
  await expect(dialog.getByRole("alert")).toContainText("question_proposal_stale");
  await expect(reloadLatest).toBeFocused();
  await expect(title).toHaveValue(localTitle);
  expect((await publicStatus(page, basis!.initialization_id)).proposal?.content.title).toBe(
    remoteTitle,
  );

  await reloadLatest.click();
  await page.unroute("**/api/v1/quest-initializations/*/proposal", delayLocalSave);
  await expect(dialog.getByRole("alert")).toBeHidden();
  await expect(title).toHaveValue(remoteTitle);

  const recoveredTitle = `${QUESTION.title}（显式恢复后保存）`;
  await title.fill(recoveredTitle);
  await title.blur();
  await expect.poll(async () => (
    await publicStatus(page, basis!.initialization_id)
  ).proposal?.content.title).toBe(recoveredTitle);
});

test("real Chrome traverses the corrected durable state machine and a second creation", async ({
  page,
}, testInfo) => {
  test.setTimeout(90_000);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openAuthenticatedProduct(page, runningProduct());
  expect(
    await page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches),
  ).toBeTruthy();

  let { dialog, opener } = await openCreation(page);
  const initiallyFocusedClose = dialog.getByRole("button", {
    name: "关闭创建 Quest 窗口",
  });
  await expect(initiallyFocusedClose).toBeFocused();
  for (const control of [
    initiallyFocusedClose,
    dialog.getByRole("button", { name: "检测本机计算卡" }),
    dialog.getByRole("button", { name: "生成第一个问题" }),
    dialog.getByRole("button", { name: "发送消息" }),
    dialog.getByRole("button", { name: "取消" }),
    dialog.getByRole("button", { name: "确认创建 Quest 与第一个问题" }),
  ]) {
    await expectMinimumTouchTarget(control);
  }
  for (const maskedRegion of dynamicSnapshotMasks(page, dialog)) {
    await expect(maskedRegion).toBeVisible();
  }
  await expect(page).toHaveScreenshot("quest-state-draft-1440.png", {
    animations: "disabled",
    mask: dynamicSnapshotMasks(page, dialog),
    maskColor: "#202a3a",
    maxDiffPixels: 400,
  });
  await attachFixedVisualPair(
    page,
    testInfo,
    "create-quest",
    { width: 1440, height: 900 },
  );

  const close = dialog.getByRole("button", { name: "关闭创建 Quest 窗口" });
  await close.focus();
  await page.keyboard.press("Shift+Tab");
  expect(
    await dialog.evaluate((root) => root.contains(document.activeElement)),
  ).toBeTruthy();
  for (let index = 0; index < 24; index += 1) {
    await page.keyboard.press("Tab");
    expect(
      await dialog.evaluate((root) => root.contains(document.activeElement)),
    ).toBeTruthy();
  }

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
  ({ dialog, opener } = await openCreation(page));

  await page.mouse.click(3, 3);
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
  ({ dialog, opener } = await openCreation(page));

  const cancellationCandidate = await publicCurrent(page);
  expect(cancellationCandidate).not.toBeNull();
  await dialog.getByRole("button", { name: "取消" }).click();
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
  await expect.poll(async () => publicCurrent(page)).toBeNull();
  const cancelled = await publicStatus(
    page,
    cancellationCandidate!.initialization_id,
  );
  expect(cancelled.status).toBe("cancelled");
  expect(cancelled).not.toHaveProperty("quest_ref");
  expect(cancelled).not.toHaveProperty("memory_ref");
  expect(cancelled).not.toHaveProperty("question_ref");
  expect(cancelled).not.toHaveProperty("cycle_ref");
  expect(
    Object.values(cancelled.receipts).every(
      (receipt) => receipt.status === "not_attempted",
    ),
  ).toBeTruthy();
  ({ dialog } = await openCreation(page));

  await fillRequiredBasis(
    dialog,
    "FAIL FIRST PROPOSAL：RECOVER FIRST OWNER：判断低照度显微图像去噪能否保留稀有形态",
    "形成带反例、适用范围和证据边界的比较结论",
  );

  const beforeIntent = await publicCurrent(page);
  expect(beforeIntent).not.toBeNull();
  await sendIntent(dialog, "怎样把第一问缩小到可证伪边界？");
  await expect(
    dialog.getByRole("article").filter({
      hasText: "Drafting Session · completed",
    }),
  ).toContainText("建议先固定可证伪边界：怎样把第一问缩小到可证伪边界？", {
    timeout: 12_000,
  });

  await dialog.getByRole("button", { name: "关闭创建 Quest 窗口" }).click();
  await expect(dialog).toBeHidden();
  ({ dialog } = await openCreation(page));
  await expect(
    dialog.getByRole("article").filter({
      hasText: "你 · draft r",
    }),
  ).toContainText("怎样把第一问缩小到可证伪边界？");
  await expect(
    dialog.getByRole("article").filter({
      hasText: "Drafting Session · completed",
    }),
  ).toContainText("建议先固定可证伪边界：怎样把第一问缩小到可证伪边界？");

  await sendIntent(dialog, "请模拟一次 typed unavailable，并保持左侧草案不变");
  await expect(
    dialog.getByRole("article").filter({
      hasText: "Drafting Session · unavailable",
    }),
  ).toContainText("capability_unavailable · deterministic_intent_unavailable", {
    timeout: 12_000,
  });
  const afterUnavailableIntent = await publicCurrent(page);
  expect(afterUnavailableIntent?.quest_draft).toEqual(beforeIntent?.quest_draft);
  await expect(dialog.getByRole("textbox", { name: "目标", exact: true })).toHaveValue(
    beforeIntent!.quest_draft.value.goal,
  );
  await expect(dialog.getByRole("textbox", { name: "边界", exact: true })).toHaveValue(
    beforeIntent!.quest_draft.value.completion_criteria,
  );
  expect(
    Object.values(afterUnavailableIntent?.receipts ?? {}).every(
      (receipt) => receipt.status === "not_attempted",
    ),
  ).toBeTruthy();
  expect(afterUnavailableIntent).not.toHaveProperty("quest_ref");
  expect(afterUnavailableIntent).not.toHaveProperty("memory_ref");
  expect(afterUnavailableIntent).not.toHaveProperty("question_ref");
  expect(afterUnavailableIntent).not.toHaveProperty("cycle_ref");

  const literature = dialog.getByLabel("文献全文获取范围");
  await expect(literature.locator("option")).toHaveCount(3);
  await literature.selectOption("oa_only");
  await expect(literature).toHaveValue("oa_only");
  await expect(dialog.getByTestId("oa-only-primary-route")).toBeVisible();
  await expect(dialog.locator(".quest-library-test")).toHaveCount(1);
  await expect(dialog.locator('input[type="url"]')).toHaveCount(0);
  await expect(literature.locator('option[value="provided_only"]')).toBeDisabled();
  const acquisitionStatus = dialog.getByTestId("acquisition-session-status");
  await dialog.getByRole("button", { name: /^(检测全文获取|重新检测全文获取)$/ }).click();
  await expect(acquisitionStatus).toHaveText("公开全文可用");
  await literature.selectOption("oa_then_institution");
  await expect(literature).toHaveValue("oa_then_institution");
  await expect(dialog.locator(".quest-library-test")).toHaveCount(1);
  await expect(dialog.locator('input[type="url"]')).toHaveCount(1);
  await dialog.getByRole("button", { name: /^(检测全文获取|重新检测全文获取)$/ }).click();
  await expect(acquisitionStatus).toHaveText("全文获取已就绪");
  await expect(dialog.getByRole("button", { name: "重新检测全文获取" })).toBeEnabled();
  await expect(dialog.getByRole("button", { name: "先运行 DeepFetch" })).toBeEnabled();
  await expect(dialog.getByRole("button", { name: "直接根据目标生成" })).toBeEnabled();

  await dialog.getByRole("button", { name: "检测本机计算卡" }).click();
  await expect(
    dialog.getByText("capability_unavailable · deterministic_probe_unavailable", {
      exact: true,
    }),
  ).toBeVisible();
  await selectReadyCompute(dialog);

  const firstGeneration = dialog.getByRole("button", { name: "生成第一个问题" });
  await firstGeneration.click();
  const proposalFailure = dialog.getByRole("alert");
  await expect(proposalFailure).toContainText("deterministic_proposal_failed", {
    timeout: 12_000,
  });
  await expect(proposalFailure).toBeFocused();
  const failedGeneration = await publicCurrent(page);
  expect(failedGeneration?.proposal).toBeNull();
  expect(failedGeneration).toMatchObject({
    status: "draft",
    proposal_generation: {
      status: "failed",
      failure: { code: "deterministic_proposal_failed" },
    },
  });
  await generateReadyProposal(dialog);

  const proposalTitle = dialog.getByLabel("首问题标题");
  await proposalTitle.fill(`${QUESTION.title}（人工复核）`);
  await proposalTitle.blur();
  await expect(
    dialog.getByText("六字段完整 · 首问题已自动保存", { exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByText("当前 Impact Preview 已绑定，可以确认", { exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "确认创建 Quest 与第一个问题" }),
  ).toBeEnabled();

  const reviewedTitle = `${QUESTION.title}（人工复核）`;
  await proposalTitle.fill("");
  await proposalTitle.blur();
  await expect.poll(async () => {
    const incomplete = await publicCurrent(page);
    return {
      status: incomplete?.status,
      proposal: incomplete?.proposal?.status,
      preview: incomplete?.confirmation_preview?.status,
    };
  }).toEqual({ status: "draft", proposal: "incomplete", preview: "stale" });
  await expect(dialog.getByText("proposal_incomplete", { exact: true })).toBeVisible();
  await expect(
    dialog.getByText(
      "Proposal 当前 basis 仍有效，但四个必填字段尚未完整；补齐后才能确认。",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "确认创建 Quest 与第一个问题" }),
  ).toBeDisabled();
  await proposalTitle.fill(reviewedTitle);
  await proposalTitle.blur();
  await expect(
    dialog.getByText("当前 Impact Preview 已绑定，可以确认", { exact: true }),
  ).toBeVisible();

  const regenerate = dialog.getByRole("button", {
    name: "重新生成第一个问题",
  });
  const delayProposalAutosave = async (route: Route) => {
    if (route.request().method() === "PUT") {
      await new Promise((resolveDelay) => setTimeout(resolveDelay, 400));
    }
    await route.continue();
  };
  await page.route("**/api/v1/quest-initializations/*/proposal", delayProposalAutosave);
  await proposalTitle.fill(`${QUESTION.title}（不 blur 立即重生成）`);
  await regenerate.click();
  await waitForReadyProposal(dialog);
  await page.unroute("**/api/v1/quest-initializations/*/proposal", delayProposalAutosave);
  const regenerationKeptFocus = await regenerate.evaluate(
    (button) => button === document.activeElement,
  );

  await page.setViewportSize({ width: 800, height: 900 });
  await expect(page).toHaveScreenshot("quest-state-ready-800.png", {
    animations: "disabled",
    mask: dynamicSnapshotMasks(page, dialog),
    maskColor: "#202a3a",
    maxDiffPixels: 400,
  });
  await attachFixedVisualPair(
    page,
    testInfo,
    "create-quest",
    { width: 800, height: 900 },
  );

  const beforeBudgetChange = await publicCurrent(page);
  expect(beforeBudgetChange?.resource_envelope?.status).toBe("current");
  expect(beforeBudgetChange?.proposal?.status).toBe("current");
  expect(beforeBudgetChange?.confirmation_preview?.status).toBe("current");
  const lateRegeneration = dialog.getByRole("button", {
    name: "重新生成第一个问题",
  });
  await lateRegeneration.click();
  await expect(
    dialog.getByText(
      "正在根据已保存的研究目标起草第一个问题。你可以继续使用右侧助手。",
      { exact: true },
    ),
  ).toBeVisible();
  await expect(lateRegeneration).toBeDisabled();
  await expect(proposalTitle).toBeDisabled();
  const parallelGenerationIntent = dialog.getByLabel(
    "在 Quest Drafting Session 中发消息",
  );
  await expect(parallelGenerationIntent).toBeEnabled();
  await parallelGenerationIntent.fill("并行解释重新生成的当前依据");
  await dialog.getByRole("button", { name: "发送消息" }).click();
  await expect(
    dialog.getByText("并行解释重新生成的当前依据", { exact: true }),
  ).toBeVisible();
  await expect(parallelGenerationIntent).toBeDisabled();
  await expect(dialog.getByRole("button", { name: "取消" })).toBeEnabled();

  await dialog.getByRole("button", { name: "关闭创建 Quest 窗口" }).click();
  await expect(dialog).toBeHidden();
  ({ dialog } = await openCreation(page));
  const reopenedRegeneration = dialog.getByRole("button", {
    name: "重新生成第一个问题",
  });
  await expect(reopenedRegeneration).toBeDisabled();
  await expect(dialog.getByLabel("首问题标题")).toBeDisabled();
  const reopenedIntent = dialog.getByLabel("在 Quest Drafting Session 中发消息");
  await expect(reopenedIntent).toBeDisabled();
  await expect(dialog.getByRole("button", { name: "取消" })).toBeEnabled();

  const timeBudget = dialog.getByLabel("时间预算");
  await timeBudget.fill("2.5");
  await timeBudget.blur();
  await expect(dialog.getByText("proposal_stale", { exact: true })).toBeVisible({
    timeout: 12_000,
  });
  await expect(reopenedRegeneration).toBeEnabled({ timeout: 12_000 });
  await expect(reopenedIntent).toBeDisabled();
  await expect(
    dialog.getByRole("article").filter({
      hasText: "Drafting Session · completed",
    }).last(),
  ).toContainText("建议先固定可证伪边界：并行解释重新生成的当前依据", {
    timeout: 12_000,
  });
  expect(
    (await publicCurrent(page))?.intent_session?.turns.some(
      (turn) => turn.user_content === "并行解释重新生成的当前依据",
    ),
  ).toBeTruthy();
  await expect(reopenedIntent).toBeEnabled();
  await expect.poll(async () => {
    return (await publicCurrent(page))?.quest_draft.value.time_budget;
  }).toBe("2.5h");
  const afterBudgetChange = await publicCurrent(page);
  expect(afterBudgetChange?.resource_envelope).toMatchObject({
    status: "current",
    time_budget: "2.5h",
    hard_ceiling: { kind: "wall_clock", seconds: 9_000 },
  });
  expect(afterBudgetChange?.resource_envelope?.ref).not.toBe(
    beforeBudgetChange?.resource_envelope?.ref,
  );
  expect(afterBudgetChange?.resource_envelope?.hash).not.toBe(
    beforeBudgetChange?.resource_envelope?.hash,
  );
  expect(afterBudgetChange?.proposal?.status).toBe("stale");
  expect(afterBudgetChange?.confirmation_preview?.status).toBe("stale");

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page).toHaveScreenshot("quest-state-stale-390.png", {
    animations: "disabled",
    mask: dynamicSnapshotMasks(page, dialog),
    maskColor: "#202a3a",
    maxDiffPixels: 400,
  });
  await attachFixedVisualPair(
    page,
    testInfo,
    "create-quest",
    { width: 390, height: 844 },
  );
  const compactLayout = await dialog.evaluate((root) => {
    const form = root.querySelector("[data-testid=quest-continuous-form]");
    const session = root.querySelector("[data-testid=quest-intent-session]");
    if (!(form instanceof HTMLElement) || !(session instanceof HTMLElement)) {
      throw new Error("corrected Quest layout regions are missing");
    }
    return {
      formBeforeSession: Boolean(
        form.compareDocumentPosition(session) & Node.DOCUMENT_POSITION_FOLLOWING,
      ),
      formBottom: form.getBoundingClientRect().bottom,
      sessionTop: session.getBoundingClientRect().top,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    };
  });
  expect(compactLayout.formBeforeSession).toBeTruthy();
  expect(compactLayout.sessionTop).toBeGreaterThanOrEqual(
    compactLayout.formBottom - 1,
  );
  expect(compactLayout.scrollWidth).toBeLessThanOrEqual(compactLayout.innerWidth);

  await generateReadyProposal(dialog);
  const first = await publicCurrent(page);
  expect(first).not.toBeNull();
  const firstDetails = await openTechnicalDetails(dialog);
  await expectTargetAssertions(firstDetails, first!);
  const confirmation = dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  });
  await expect(confirmation).toBeEnabled();
  await expect(
    dialog.getByTestId("quest-confirmation-footer").getByRole("button"),
  ).toHaveCount(2);
  await confirmation.click();
  await expect(
    dialog.getByText("正在创建；重复确认已禁用，可安全关闭后恢复", { exact: true }),
  ).toBeVisible();
  await expect(dialog.getByText("正在继续尚未完成的创建步骤", { exact: true })).toBeVisible();
  await expect(dialog).toBeHidden({ timeout: 15_000 });
  const completedFirst = await waitForPublicStatus(
    page,
    first!.initialization_id,
    "completed",
  );
  await expectAcceptedReceipts(null, completedFirst);
  const rejectedCompletedCancellation = await publicPost(
    page,
    `/api/v1/quest-initializations/${first!.initialization_id}/cancel`,
  );
  expect(rejectedCompletedCancellation).toEqual({
    status: 409,
    body: { detail: { code: "confirmed_quest_cannot_be_cancelled" } },
  });
  expect((await publicStatus(page, first!.initialization_id)).status).toBe("completed");

  ({ dialog } = await openCreation(page));
  const second = await publicCurrent(page);
  expect(second).not.toBeNull();
  expect(second?.initialization_id).not.toBe(first?.initialization_id);
  await expect(dialog.getByRole("textbox", { name: "目标", exact: true })).toHaveValue("");

  await fillRequiredBasis(
    dialog,
    "第二个 Quest：验证部分完成后的自动对账",
    "最终形成五张互不混淆的 Owner receipt",
  );
  await selectReadyCompute(dialog);
  await generateReadyProposal(dialog);
  await dialog.getByRole("button", {
    name: "确认创建 Quest 与第一个问题",
  }).click();
  await expect(
    dialog.getByText("Quest 已创建，第一个问题尚未完成", { exact: true }),
  ).toBeVisible({ timeout: 12_000 });
  const partial = await waitForPublicStatus(
    page,
    second!.initialization_id,
    "partial",
  );
  await dialog.getByRole("button", { name: "关闭创建 Quest 窗口" }).click();
  await expect(dialog).toBeHidden();
  ({ dialog } = await openCreation(page));
  await expect(
    dialog.getByText(
      /Quest 已创建，第一个问题尚未完成|正在继续尚未完成的创建步骤/,
    ).first(),
  ).toBeVisible();
  await waitForPublicStatus(page, second!.initialization_id, "recovering");
  await expect(
    dialog.getByText("正在继续尚未完成的创建步骤", { exact: true }).first(),
  ).toBeVisible();
  await waitForPublicStatus(page, second!.initialization_id, "partial");
  await expect(
    dialog.getByText("Quest 已创建，第一个问题尚未完成", { exact: true }).first(),
  ).toBeVisible();
  const partialDetails = await openTechnicalDetails(dialog);
  const downstreamNotAttempted = Object.entries(partial.receipts).filter(
    ([, receipt]) =>
      receipt.status === "not_attempted" && Boolean(receipt.reason?.upstream_step),
  );
  expect(downstreamNotAttempted.length).toBeGreaterThan(0);
  for (const [name, receipt] of downstreamNotAttempted) {
    const record = partialDetails.getByRole("article").filter({
      hasText: `${name} · not_attempted`,
    });
    await expect(record).toContainText(`reason · ${receipt.reason?.code}`);
    await expect(record).toContainText(
      `upstream step · ${receipt.reason?.upstream_step}`,
    );
  }

  await expect
    .poll(async () => (await publicStatus(page, second!.initialization_id)).status, {
      timeout: 15_000,
    })
    .toBe("completed");
  await expect(dialog).toBeHidden({ timeout: 8_000 });

  runningProduct().damageQuestionContentCustody();
  const unavailable = await publicStatus(page, second!.initialization_id);
  expect(unavailable).toMatchObject({
    status: "unavailable",
    receipts: {
      question_content: {
        status: "rejected",
        reason: { code: "question_content_custody_unavailable" },
      },
      question_identity: {
        status: "not_attempted",
        reason: {
          code: "upstream_not_accepted",
          upstream_step: "question_content",
        },
      },
      cycle_activation: {
        status: "not_attempted",
        reason: {
          code: "upstream_not_accepted",
          upstream_step: "question_content",
        },
      },
    },
  });
  expect(regenerationKeptFocus).toBeTruthy();
});
