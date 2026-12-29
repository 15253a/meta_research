import type { HumanRequestItem } from "@/api";
import {
  describeHighRiskAuthorization,
  HUMAN_REQUEST_KIND_META,
  HUMAN_REQUEST_STATUS_META,
} from "@/design-system/mr";

export type HandoffAttemptedWorkRow = {
  action: string;
  outcome: string;
};

export type HandoffHelpContext = {
  background: string;
  problem: string;
  impact?: string;
  requested_delivery?: string;
  attempted_work?: readonly HandoffAttemptedWorkRow[];
};

export type HandoffBudgetContext = {
  elapsedMinutes: number;
  initialBudgetMinutes: number;
  requestedDeltaMinutes: number;
  remainingWorkSummary: string;
};

export type HandoffHistoricalReply = {
  decidedAt: string;
  decisionLabel: string;
  humanNote: string;
  evaluationSummary: string;
};

export type HumanRequestHandoffRecord = {
  item: HumanRequestItem;
  helpContext: HandoffHelpContext;
  authorization?: Record<string, unknown> | null;
  budgetContext?: HandoffBudgetContext | null;
  historicalReply?: HandoffHistoricalReply | null;
};

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatMinutesZh(mins: number): string {
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h === 0) return `${m} 分钟`;
  if (m === 0) return `${h} 小时`;
  return `${h} 小时 ${m} 分`;
}

export function buildSelfContainedHandoffMarkdown(
  record: HumanRequestHandoffRecord,
  questTitle: string,
  draftNote?: string,
): string {
  const kindLabel = HUMAN_REQUEST_KIND_META[record.item.kind]?.label ?? record.item.kind;
  const statusLabel = HUMAN_REQUEST_STATUS_META[record.item.status]?.label ?? record.item.status;
  const scopeLabel = record.item.direct_waiters?.some((w) => w.wait_scope === "quest")
    ? "影响整个研究项目"
    : "只影响当前这一项具体工作（不阻塞其他并行任务）";

  const highRisk =
    record.item.kind === "capability_authorization" && record.authorization
      ? describeHighRiskAuthorization(record.authorization, record.item)
      : null;

  const lines: string[] = [
    `# 研究协作交接单：${record.item.obligation}`,
    "",
    "> **阅读说明**：本文件为自包含现场说明，专为不了解项目前情的决策者、同事或外部 AI 准备，无需翻阅历史记录即可直接判断与协助。",
    "",
    `- **事项类型**：${kindLabel}`,
    `- **当前状态**：${statusLabel}`,
    `- **影响范围**：${scopeLabel}`,
    `- **所属研究课题**：${questTitle}`,
    `- **事项编号**：${record.item.request_id}`,
    "",
    "---",
    "",
    "## 一、当前具体情境与正在做什么",
    "",
    record.helpContext.background,
    "",
  ];

  if (record.helpContext.attempted_work && record.helpContext.attempted_work.length > 0) {
    lines.push("### 已经自己试过的办法与结果", "");
    record.helpContext.attempted_work.forEach((row, idx) => {
      lines.push(`${idx + 1}. **${row.action}** → ${row.outcome}`);
    });
    lines.push("");
  }

  lines.push(
    "## 二、卡在什么问题（为什么系统无法自行解决）",
    "",
    record.helpContext.problem,
    "",
  );

  if (highRisk) {
    lines.push(`### 本次放行的精确边界（${highRisk.tagLabel}）`, "");
    highRisk.scopePoints.forEach((pt) => lines.push(`- ${pt}`));
    lines.push("");
  }

  if (record.budgetContext) {
    lines.push(
      "### 当前参考时长进度（软预算，绝不强杀任务）",
      "",
      `- 已活跃投入：${formatMinutesZh(record.budgetContext.elapsedMinutes)} / 初始参考：${formatMinutesZh(record.budgetContext.initialBudgetMinutes)}`,
      `- 拟申请增加：+${formatMinutesZh(record.budgetContext.requestedDeltaMinutes)}`,
      `- 计划补齐的具体工作：${record.budgetContext.remainingWorkSummary}`,
      "",
    );
  }

  lines.push("## 三、需要你做什么 & 拍板后分别会怎样", "");

  if (record.helpContext.requested_delivery) {
    lines.push(`**需要你拍板或提供**：${record.helpContext.requested_delivery}`, "");
  }

  if (record.item.acceptance_conditions && record.item.acceptance_conditions.length > 0) {
    lines.push("**满足以下条件即可恢复推进**：", "");
    record.item.acceptance_conditions.forEach((c) => lines.push(`- [ ] ${c}`));
    lines.push("");
  }

  if (highRisk) {
    lines.push(
      `- **如果同意**：${highRisk.ifApproved}`,
      `- **如果拒绝**：${highRisk.ifDeclined}`,
      "",
    );
  } else if (record.helpContext.impact) {
    lines.push(`**拍板后的具体走向**：${record.helpContext.impact}`, "");
  }

  if (record.historicalReply) {
    lines.push(
      "## 四、当时的人类答复与处理结果（历史记录）",
      "",
      `- **处理时间**：${record.historicalReply.decidedAt}`,
      `- **决定结果**：${record.historicalReply.decisionLabel}`,
      `- **人类当时说明**：${record.historicalReply.humanNote}`,
      `- **系统落地结果**：${record.historicalReply.evaluationSummary}`,
      "",
    );
  } else {
    lines.push(
      "## 四、可直接复用的简明回复模板",
      "",
      draftNote?.trim()
        ? `> 当前草稿备注：${draftNote.trim()}`
        : "> 你可以直接回复：「同意，按限定范围执行」或「暂不放行，请改用替代方案继续」，并补充任意额外限制。",
      "",
    );
  }

  return lines.join("\n");
}

export function buildSelfContainedHandoffHtml(
  record: HumanRequestHandoffRecord,
  questTitle: string,
  draftNote?: string,
): string {
  const kindLabel = HUMAN_REQUEST_KIND_META[record.item.kind]?.label ?? record.item.kind;
  const statusLabel = HUMAN_REQUEST_STATUS_META[record.item.status]?.label ?? record.item.status;
  const scopeLabel = record.item.direct_waiters?.some((w) => w.wait_scope === "quest")
    ? "影响整个研究项目"
    : "只影响当前这一项具体工作";
  const highRisk =
    record.item.kind === "capability_authorization" && record.authorization
      ? describeHighRiskAuthorization(record.authorization, record.item)
      : null;

  const attemptedHtml =
    record.helpContext.attempted_work && record.helpContext.attempted_work.length > 0
      ? `<div class="sub-label">已经自己试过的办法与结果</div>
         <ul class="attempts">${record.helpContext.attempted_work
           .map(
             (row) =>
               `<li><strong>${escapeHtml(row.action)}</strong> &rarr; ${escapeHtml(row.outcome)}</li>`,
           )
           .join("")}</ul>`
      : "";

  const highRiskHtml = highRisk
    ? `<div class="callout amber">
         <div class="sub-label">本次放行边界（${escapeHtml(highRisk.tagLabel)}）</div>
         <ul>${highRisk.scopePoints.map((p) => `<li>${escapeHtml(p)}</li>`).join("")}</ul>
       </div>
       <div class="two-col">
         <div class="col ok">
           <div class="sub-label">如果同意后会怎样</div>
           <p>${escapeHtml(highRisk.ifApproved)}</p>
         </div>
         <div class="col">
           <div class="sub-label">如果拒绝后会怎样</div>
           <p>${escapeHtml(highRisk.ifDeclined)}</p>
         </div>
       </div>`
    : "";

  const conditionsHtml =
    record.item.acceptance_conditions && record.item.acceptance_conditions.length > 0
      ? `<div class="sub-label">恢复推进所需条件</div>
         <ul>${record.item.acceptance_conditions.map((c) => `<li>${escapeHtml(c)}</li>`).join("")}</ul>`
      : "";

  const draftHtml = draftNote?.trim()
    ? `<section class="card"><h2>当前草稿备注</h2><p>${escapeHtml(draftNote.trim())}</p></section>`
    : "";

  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>研究协作交接单 · ${escapeHtml(record.item.request_id)}</title>
  <style>
    body { font-family: "Inter", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif; background: #F4F6FB; color: #172033; margin: 0; padding: 32px 20px; line-height: 1.65; }
    .sheet { max-width: 820px; margin: 0 auto; background: #FFFFFF; border: 1px solid #DFE4EE; border-radius: 18px; overflow: hidden; box-shadow: 0 12px 36px rgba(23,32,51,0.06); }
    header { background: linear-gradient(115deg, #FBFCFF 0%, #F3F2FF 100%); border-bottom: 1px solid #DFE4EE; padding: 24px 28px; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; font-size: 12px; }
    .pill { background: #EEEDFF; color: #4F46C5; border: 1px solid #D2CEFA; padding: 2px 10px; border-radius: 999px; font-weight: 600; }
    .pill.muted { background: #EEF1F8; color: #3E4A61; border-color: #DFE4EE; }
    h1 { margin: 0 0 8px; font-size: 20px; line-height: 1.4; }
    .lead { margin: 0; font-size: 13px; color: #58647C; }
    main { padding: 24px 28px; display: grid; gap: 18px; }
    .card { border: 1px solid #E9EDF5; border-radius: 14px; padding: 18px 20px; background: #FFFFFF; }
    .card.primary { border-left: 4px solid #5349D6; background: #FAFBFD; }
    h2 { margin: 0 0 10px; font-size: 15px; color: #172033; }
    p { margin: 0 0 10px; font-size: 14px; color: #172033; }
    p:last-child { margin-bottom: 0; }
    .sub-label { font-size: 12px; font-weight: 600; color: #58647C; margin: 12px 0 6px; }
    ul { margin: 0; padding-left: 20px; font-size: 13px; color: #3E4A61; }
    li { margin: 4px 0; }
    .callout.amber { margin-top: 12px; background: #FEF6E6; border-left: 3px solid #9A4E07; border-radius: 10px; padding: 12px 14px; }
    .two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 12px; }
    .col { border: 1px solid #E9EDF5; border-radius: 10px; padding: 12px 14px; background: #F7F9FD; }
    .col.ok { background: #E9F6F1; border-color: #B4DFD0; }
    footer { border-top: 1px solid #E9EDF5; background: #F7F9FD; padding: 14px 28px; font-size: 12px; color: #58647C; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
    @media print { body { background: #FFFFFF; padding: 0; } .sheet { box-shadow: none; border: none; } }
  </style>
</head>
<body>
  <article class="sheet">
    <header>
      <div class="pills">
        <span class="pill">${escapeHtml(kindLabel)}</span>
        <span class="pill muted">${escapeHtml(statusLabel)}</span>
        <span class="pill muted">${escapeHtml(scopeLabel)}</span>
      </div>
      <h1>${escapeHtml(record.item.obligation)}</h1>
      <p class="lead">本交接单为自包含现场说明，发给不了解背景的同事或外部 AI 即可直接理解并协助决策。所属研究课题：${escapeHtml(questTitle)}</p>
    </header>
    <main>
      <section class="card primary">
        <h2>一、当前具体情境与正在做什么</h2>
        <p>${escapeHtml(record.helpContext.background)}</p>
        ${attemptedHtml}
      </section>
      <section class="card">
        <h2>二、卡在什么问题（为什么系统无法自行解决）</h2>
        <p>${escapeHtml(record.helpContext.problem)}</p>
        ${highRiskHtml}
      </section>
      <section class="card">
        <h2>三、需要你做什么 &amp; 拍板后的走向</h2>
        ${record.helpContext.requested_delivery ? `<p><strong>需要你决定：</strong>${escapeHtml(record.helpContext.requested_delivery)}</p>` : ""}
        ${record.helpContext.impact ? `<p><strong>后续影响：</strong>${escapeHtml(record.helpContext.impact)}</p>` : ""}
        ${conditionsHtml}
      </section>
      ${draftHtml}
    </main>
    <footer>
      <span>Meta Research · 自包含研究协作交接单</span>
      <span>事项编号：${escapeHtml(record.item.request_id)}</span>
    </footer>
  </article>
</body>
</html>`;
}

export function triggerTextFileDownload(
  filename: string,
  content: string,
  mimeType: string,
): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
