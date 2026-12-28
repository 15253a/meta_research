import type { BadgeTone } from "@/design-system/ui/badge";
import type {
  BundleTargetCounts,
  HumanRequestItem,
  QuestCompletionView,
} from "@/api";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import type {
  ExactMetricPair,
  OverviewTargetMetricRow,
} from "@/targetResearchFacts";

export type CanonicalTargetStatus =
  | "committed"
  | "semantic_barrier"
  | "technical_blocker"
  | "cancelled"
  | "running"
  | "pending";

export type QuestCompletionPhase =
  | "ended"
  | "rejected"
  | "stale"
  | "verifying"
  | "awaiting";

export type BlockCardLockController = {
  tryAcquire: (blockId: string, action: string) => boolean;
  release: (blockId: string) => void;
  isCardLocked: (blockId: string) => boolean;
  isActionPending: (blockId: string, action: string) => boolean;
  snapshot: () => Record<string, string>;
};

/** Synchronous whole-card lock preventing concurrent or rapid double-click submissions on the same authoritative block card. */
export function createBlockCardLockController(): BlockCardLockController {
  const active = new Map<string, string>();
  return {
    tryAcquire(blockId: string, action: string): boolean {
      if (!blockId || active.has(blockId)) return false;
      active.set(blockId, action);
      return true;
    },
    release(blockId: string): void {
      active.delete(blockId);
    },
    isCardLocked(blockId: string): boolean {
      return active.has(blockId);
    },
    isActionPending(blockId: string, action: string): boolean {
      return active.get(blockId) === action;
    },
    snapshot(): Record<string, string> {
      return Object.fromEntries(active.entries());
    },
  };
}

export type StageKey = "idea" | "plan" | "bundle" | "reasoning";

export type StageMeta = {
  key: StageKey;
  index: string;
  englishName: string;
  label: string;
  shortLabel: string;
  description: string;
  tone: BadgeTone;
  /** WCAG AA deep mineral text color for labels and numbers. */
  color: string;
  /** Luminous silk curve / top-accent color from Lumen Spectrum. */
  glowColor: string;
  softBg: string;
  border: string;
};

export const STAGE_ORDER: readonly StageKey[] = ["idea", "plan", "bundle", "reasoning"];

export const STAGE_META: Record<StageKey, StageMeta> = {
  idea: {
    key: "idea",
    index: "01",
    englishName: "Idea",
    label: "研究思路",
    shortLabel: "思路",
    description: "梳理问题，提出可行路线",
    tone: "idea",
    color: "#156E61",
    glowColor: "#3ECFB2",
    softBg: "#EFF9F7",
    border: "#BBE6DD",
  },
  plan: {
    key: "plan",
    index: "02",
    englishName: "Plan",
    label: "研究计划",
    shortLabel: "计划",
    description: "明确目标，安排本轮工作",
    tone: "plan",
    color: "#2656A3",
    glowColor: "#5A97F5",
    softBg: "#EFF5FE",
    border: "#C4DAFA",
  },
  bundle: {
    key: "bundle",
    index: "03",
    englishName: "Bundle",
    label: "执行与证据",
    shortLabel: "执行",
    description: "推进任务，汇集可核查证据",
    tone: "bundle",
    color: "#5344A8",
    glowColor: "#9183F9",
    softBg: "#F2F0FF",
    border: "#D4CEFC",
  },
  reasoning: {
    key: "reasoning",
    index: "04",
    englishName: "Reasoning",
    label: "研究判断",
    shortLabel: "判断",
    description: "综合发现，决定下轮或结题",
    tone: "reasoning",
    color: "#8E4D20",
    glowColor: "#F0A96C",
    softBg: "#FFF5EE",
    border: "#F2CFAF",
  },
};

export type TargetStatusMeta = {
  status: CanonicalTargetStatus;
  label: string;
  shortLabel: string;
  tone: BadgeTone;
  barColor: string;
  pulse?: boolean;
};

/** 4+2 canonical Target statuses: semantic_barrier (lavender-plum) and pending (cool mist-slate) are NEVER red. */
export const TARGET_STATUS_META: Record<CanonicalTargetStatus, TargetStatusMeta> = {
  committed: {
    status: "committed",
    label: "结果已接纳",
    shortLabel: "已交付",
    tone: "committed",
    barColor: "#156B54",
  },
  running: {
    status: "running",
    label: "执行中",
    shortLabel: "运行中",
    tone: "running",
    barColor: "#159987",
    pulse: true,
  },
  pending: {
    status: "pending",
    label: "待启动",
    shortLabel: "待启动",
    tone: "pending",
    barColor: "#385274",
  },
  semantic_barrier: {
    status: "semantic_barrier",
    label: "遇到科学障碍",
    shortLabel: "科学障碍",
    tone: "barrier",
    barColor: "#59458A",
  },
  technical_blocker: {
    status: "technical_blocker",
    label: "执行遇阻",
    shortLabel: "执行遇阻",
    tone: "blocker",
    barColor: "#9E2F2B",
  },
  cancelled: {
    status: "cancelled",
    label: "已取消",
    shortLabel: "已取消",
    tone: "cancelled",
    barColor: "#6B768C",
  },
};

export const BUNDLE_ESCALATION_TONE: BadgeTone = "escalation";

export type SummaryKind =
  | "process"
  | "tentative_finding"
  | "accepted_conclusion"
  | "insufficient_evidence";

export const SUMMARY_KIND_META: Record<SummaryKind, { label: string; tone: BadgeTone }> = {
  process: { label: "过程摘要", tone: "neutral" },
  tentative_finding: { label: "待确认发现", tone: "accent" },
  accepted_conclusion: { label: "已确认科研结论", tone: "committed" },
  insufficient_evidence: { label: "证据不足", tone: "cancelled" },
};

export const RECORDER_SOURCE_LABELS: Record<string, string> = {
  "Cycle identity and focus": "本轮研究重点",
  "Accepted Question": "已立项研究问题",
  "Public research Session": "研究根会话状态",
  "Public root explanation": "研究公开进展",
  "Public root output unavailable": "研究公开进展暂不可用",
  "Target research context": "工作目标与背景",
  "Accepted Target result and research notes": "已接纳工作结果与研究笔记",
  "Accepted Bundle report": "执行汇总报告",
  "idea stage observation": "研究思路阶段状态",
  "plan stage observation": "研究计划阶段状态",
  "bundle stage observation": "执行与证据阶段状态",
  "reasoning stage observation": "研究判断阶段状态",
  "idea outcome": "研究思路正式结果",
  "plan outcome": "研究计划正式结果",
  "bundle outcome": "执行与证据正式结果",
  "reasoning outcome": "研究判断正式结果",
};

export function translateRecorderSourceLabel(label?: string): string {
  if (!label) return "研究来源";
  return RECORDER_SOURCE_LABELS[label] ?? label;
}

export const HUMAN_REQUEST_KIND_META: Record<
  HumanRequestItem["kind"],
  { label: string; shortLabel: string; tone: BadgeTone }
> = {
  library_reconnect: {
    label: "图书馆访问",
    shortLabel: "图书馆",
    tone: "pending",
  },
  external_material_api_access: {
    label: "外部材料或 API",
    shortLabel: "外部材料",
    tone: "pending",
  },
  offline_action: {
    label: "线下操作",
    shortLabel: "线下操作",
    tone: "pending",
  },
  capability_authorization: {
    label: "专项 / 高风险授权",
    shortLabel: "权限授权",
    tone: "caution",
  },
  system_operation_help: {
    label: "系统操作协助",
    shortLabel: "操作协助",
    tone: "blocker",
  },
  research_time_extension: {
    label: "研究时长预算调整",
    shortLabel: "预算调整",
    tone: "accent",
  },
};

export const HUMAN_REQUEST_STATUS_META: Record<
  HumanRequestItem["status"],
  { label: string; tone: BadgeTone }
> = {
  open: { label: "待你回应", tone: "caution" },
  satisfied: { label: "已处理", tone: "committed" },
  unsatisfied: { label: "已回应，未满足", tone: "caution" },
  declined: { label: "已拒绝", tone: "cancelled" },
  withdrawn: { label: "已撤回", tone: "cancelled" },
  expired: { label: "已过期", tone: "cancelled" },
  superseded: { label: "已有后续事项", tone: "neutral" },
};

export const QUEST_COMPLETION_PHASE_META: Record<
  QuestCompletionPhase,
  {
    tone: BadgeTone;
    badgeText: string;
    eyebrowText: string;
    transitionNote: string | null;
    pulse?: boolean;
  }
> = {
  awaiting: {
    tone: "caution",
    badgeText: "待你确认结题",
    eyebrowText: "待人类确认结题",
    transitionNote: null,
  },
  verifying: {
    tone: "running",
    badgeText: "核验归档中",
    eyebrowText: "结题核验中",
    transitionNote: "你的确认已记录，系统正在完成最终结题核验与归档，请稍候片刻…",
    pulse: true,
  },
  ended: {
    tone: "committed",
    badgeText: "已确认结题",
    eyebrowText: "已完成结题并归档",
    transitionNote: null,
  },
  rejected: {
    tone: "cancelled",
    badgeText: "已暂不结题",
    eyebrowText: "研究继续推进",
    transitionNote: "你已选择暂不结束，研究将继续保持开启并重新评估。",
  },
  stale: {
    tone: "cancelled",
    badgeText: "候选已失效",
    eyebrowText: "结题候选已过期",
    transitionNote: "目标或研究结论已更新，旧候选不能直接结束项目；待新结论形成后会重新生成确认卡。",
  },
};

export function resolveQuestCompletionPhase(
  view: Pick<QuestCompletionView, "status" | "human_confirmation"> | null | undefined,
): QuestCompletionPhase {
  const rawStatus = (view?.status ?? "").toLowerCase();
  const humanStatus = (view?.human_confirmation?.status ?? "").toLowerCase();
  const decisionKind = (view?.human_confirmation?.decision?.decision ?? "").toLowerCase();

  if (rawStatus === "ended") return "ended";
  if (rawStatus === "rejected" || decisionKind === "rejected" || humanStatus === "rejected") {
    return "rejected";
  }
  if (rawStatus === "stale" || rawStatus === "domain_rejected" || humanStatus === "stale") {
    return "stale";
  }
  if (
    rawStatus === "human_confirmed" ||
    rawStatus === "domain_accepted" ||
    decisionKind === "confirmed" ||
    humanStatus === "confirmed"
  ) {
    return "verifying";
  }
  return "awaiting";
}

export const GUIDANCE_STRENGTH_META: Record<
  1 | 2 | 3 | 4 | 5,
  { level: 1 | 2 | 3 | 4 | 5; label: string; hint: string }
> = {
  1: { level: 1, label: "供参考", hint: "提示方向与背景，不约束具体选择" },
  2: { level: 2, label: "有所倾向", hint: "建议优先评估，允许依据证据调整" },
  3: { level: 3, label: "优先考虑", hint: "纳入下一轮决策主线，需给出处理说明" },
  4: { level: 4, label: "强烈要求", hint: "如确需偏离，须有充分科学反证" },
  5: { level: 5, label: "按我设定", hint: "严格遵循人类设定并同步评估目标影响" },
};

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export type HighRiskAuthDescription = {
  isSingleHighRiskTarget: boolean;
  tagLabel: string;
  capabilityLabel: string;
  scopePoints: string[];
  ifApproved: string;
  ifDeclined: string;
  reviewLead: string;
};

/**
 * Pure natural-language projection of real high-risk / capability authorization contracts.
 * Strictly distinguishes execute_high_risk_target (+ target_assertion.help_context)
 * from general capability_authorization without fabricating missing scope bounds.
 */
export function describeHighRiskAuthorization(
  authorization: unknown,
  requestOrObligation?:
    | string
    | {
        obligation?: string | null;
        target_assertion?: Record<string, unknown> | null;
      },
): HighRiskAuthDescription {
  const capabilityLabels: Record<string, string> = {
    execute_high_risk_target: "高风险单次研究任务执行",
    high_risk_target_execution: "高风险单次研究任务执行",
    external_network_access: "受控外部网络访问",
    external_api_call: "外部接口调用",
    paid_compute: "计费算力资源调用",
    filesystem_write: "受限目录写入",
    broad_research: "研究流程持续授权",
  };
  const auth = isPlainRecord(authorization) ? authorization : {};
  const rawCap = typeof auth.capability === "string" ? auth.capability.trim() : "";
  const scope = isPlainRecord(auth.scope) ? auth.scope : {};
  const isSingleHighRiskTarget =
    rawCap === "execute_high_risk_target" ||
    rawCap === "high_risk_target_execution" ||
    scope.authorization_mode === "single_target";
  const tagLabel = isSingleHighRiskTarget ? "高风险单次授权" : "专项能力授权";
  const capabilityLabel = rawCap
    ? (capabilityLabels[rawCap] ?? `专项能力（${rawCap}）`)
    : isSingleHighRiskTarget
      ? "高风险单次研究任务执行"
      : "受控专项能力";

  const reqObj =
    typeof requestOrObligation === "object" && requestOrObligation !== null
      ? requestOrObligation
      : null;
  const fallbackObligation =
    typeof requestOrObligation === "string"
      ? requestOrObligation
      : typeof reqObj?.obligation === "string"
        ? reqObj.obligation
        : "";
  const helpContext =
    isPlainRecord(reqObj?.target_assertion) && isPlainRecord(reqObj.target_assertion.help_context)
      ? reqObj.target_assertion.help_context
      : null;

  const scopePoints: string[] = [];
  const seen = new Set<string>();
  const addPoint = (label: string, value: unknown) => {
    if (typeof value === "string" && value.trim()) {
      const cleaned = value.trim();
      if (!seen.has(cleaned)) {
        seen.add(cleaned);
        scopePoints.push(`${label}：${cleaned}`);
      }
    } else if (Array.isArray(value)) {
      const joined = value
        .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
        .map((item) => item.trim())
        .join("、");
      if (joined && !seen.has(joined)) {
        seen.add(joined);
        scopePoints.push(`${label}：${joined}`);
      }
    }
  };

  if (isSingleHighRiskTarget) {
    if (helpContext) {
      addPoint("工作背景与内容", helpContext.background);
      addPoint("触发授权原因", helpContext.problem);
    }
    if (scopePoints.length === 0 && fallbackObligation.trim()) {
      addPoint("本次请求范围", fallbackObligation);
    }
    if (scopePoints.length === 0) {
      scopePoints.push("仅针对当前这条待审批请求所绑定的单次研究工作，不会扩大到其他任务。");
    }
    const impactText =
      helpContext && typeof helpContext.impact === "string" && helpContext.impact.trim()
        ? helpContext.impact.trim()
        : null;
    return {
      isSingleHighRiskTarget: true,
      tagLabel,
      capabilityLabel,
      scopePoints,
      ifApproved:
        impactText ??
        "同意后，系统仅为当前这一精确工作放行单次执行授权，不会向其他任务或阶段外溢。",
      ifDeclined:
        "拒绝后，本次高风险单次工作不会启动；研究团队会读取你的意见并可改用安全替代方案继续推进。",
      reviewLead:
        "点击“审阅并同意”后将弹出二次确认窗口；只有在你明确确认后才会签发本次单次授权。",
    };
  }

  addPoint("作用对象 / 目标位置", scope.destination ?? scope.host ?? scope.path ?? scope.endpoint);
  addPoint("授权时限", scope.duration ?? scope.valid_for);
  addPoint("明确排除项", scope.exclusions);
  addPoint("说明", scope.summary ?? scope.description ?? scope.reason);
  if (helpContext) {
    addPoint("工作背景", helpContext.background);
    addPoint("触发原因", helpContext.problem);
  }
  if (scopePoints.length === 0 && fallbackObligation.trim()) {
    addPoint("本次请求范围", fallbackObligation);
  }
  if (scopePoints.length === 0) {
    scopePoints.push("仅在当前请求明确界定的能力范围内生效，不会自动扩大授权边界。");
  }
  return {
    isSingleHighRiskTarget: false,
    tagLabel,
    capabilityLabel,
    scopePoints,
    ifApproved: "同意后，系统将按本次请求界定的专项能力范围放行，供当前研究流程继续推进。",
    ifDeclined: "拒绝后，系统不会授予该项专项能力；研究团队将依据你的说明调整后续方案。",
    reviewLead:
      "点击“审阅并同意”后将弹出二次确认窗口；只有在你明确确认后才会签发本次专项能力授权。",
  };
}

/** Preserve backend exact `value_text` verbatim (including trailing zeros like "0.8500"). */
export function normalizeMetricRows(
  rawRows: readonly OverviewTargetMetricRow[] | null | undefined,
): OverviewTargetMetricRow[] {
  if (!Array.isArray(rawRows)) return [];
  const out: OverviewTargetMetricRow[] = [];
  for (const row of rawRows) {
    if (!row || typeof row !== "object") continue;
    const metrics: ExactMetricPair[] = [];
    if (Array.isArray(row.metrics)) {
      for (const pair of row.metrics) {
        if (
          pair &&
          typeof pair === "object" &&
          typeof pair.key === "string" &&
          pair.key.length > 0 &&
          typeof pair.value_text === "string"
        ) {
          metrics.push({ key: pair.key, value_text: pair.value_text });
        }
      }
    }
    const methodLabel =
      (typeof row.method_label === "string" && row.method_label.trim()) ||
      (typeof row.attempt_key === "string" && row.attempt_key.trim()) ||
      (typeof row.run_key === "string" && row.run_key.trim()) ||
      "方法运行";
    out.push({
      run_key: typeof row.run_key === "string" ? row.run_key : null,
      method_label: methodLabel,
      attempt_key: typeof row.attempt_key === "string" ? row.attempt_key : null,
      metrics,
      summary: typeof row.summary === "string" && row.summary.trim() ? row.summary.trim() : null,
      verdict: typeof row.verdict === "string" && row.verdict.trim() ? row.verdict.trim() : null,
      run_status: typeof row.run_status === "string" ? row.run_status : null,
      evaluation_status: typeof row.evaluation_status === "string" ? row.evaluation_status : null,
    });
  }
  return out;
}

export function formatBlockActionLabel(action: string): string {
  switch (action) {
    case "acknowledge_and_continue":
      return "确认并继续";
    case "reset_retry_budget":
      return "重置重试配额并继续";
    case "confirm_process_closed_and_retry_cancel":
      return "确认进程已关闭并重试取消";
    case "confirm_process_closed_and_resume":
      return "确认进程已关闭并恢复";
    default:
      return action;
  }
}

export function formatBlockScopeLabel(scopeKind: AuthoritativeBlock["scope_kind"]): string {
  switch (scopeKind) {
    case "stage":
      return "阶段主干阻塞";
    case "target":
      return "单个工作项阻塞";
    case "resource":
      return "共享资源阻塞";
  }
}

export function formatElapsedDuration(totalSeconds: number | null | undefined): string {
  if (typeof totalSeconds !== "number" || !Number.isFinite(totalSeconds) || totalSeconds < 0) {
    return "—";
  }
  const s = Math.floor(totalSeconds);
  if (s < 60) return `${s} 秒`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} 分 ${String(s % 60).padStart(2, "0")} 秒`;
  const h = Math.floor(m / 60);
  return `${h} 小时 ${String(m % 60).padStart(2, "0")} 分`;
}

export function formatBundleCountParts(counts: BundleTargetCounts): Array<{
  status: CanonicalTargetStatus;
  count: number;
  meta: TargetStatusMeta;
}> {
  const order: CanonicalTargetStatus[] = [
    "committed",
    "running",
    "pending",
    "semantic_barrier",
    "technical_blocker",
    "cancelled",
  ];
  return order
    .map((status) => ({
      status,
      count: counts[status] ?? 0,
      meta: TARGET_STATUS_META[status],
    }))
    .filter((entry) => entry.count > 0);
}

export type DirectoryBreadcrumbItem = {
  label: string;
  entryPath: string | null;
  isCurrent: boolean;
};

export function buildDirectoryBreadcrumbs(
  rootLabel: string,
  currentEntryPath: string | null | undefined,
): DirectoryBreadcrumbItem[] {
  const normalized =
    typeof currentEntryPath === "string"
      ? currentEntryPath.replace(/^\/+|\/+$/g, "")
      : "";
  const segments = normalized ? normalized.split("/").filter(Boolean) : [];
  const crumbs: DirectoryBreadcrumbItem[] = [
    { label: rootLabel || "根目录", entryPath: null, isCurrent: segments.length === 0 },
  ];
  let acc = "";
  for (let i = 0; i < segments.length; i += 1) {
    acc = acc ? `${acc}/${segments[i]}` : segments[i];
    crumbs.push({
      label: segments[i],
      entryPath: acc,
      isCurrent: i === segments.length - 1,
    });
  }
  return crumbs;
}

export function formatByteSize(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function describeSummarySource(source: string | null | undefined): string {
  if (source === "reasoning") return "摘要来源：研究判断";
  if (source === "objective") return "摘要来源：问题目标";
  return "";
}

export function describeCustody(custody: string | null | undefined): string {
  if (custody === "linked_local") return "本地外链目录（linked_local）";
  if (custody === "managed") return "受管只读副本（managed）";
  return custody ? String(custody) : "";
}

/** Pure Chinese concise custody label for primary surfaces (raw tokens go into TechnicalDetailsFold). */
export function describeCustodyShort(custody: string | null | undefined): string {
  if (custody === "linked_local") return "本地外链";
  if (custody === "managed") return "受管副本";
  return custody ? String(custody) : "";
}

const ESCALATION_KIND_LABELS: Record<string, string> = {
  scope_tradeoff: "范围与收益权衡",
  budget_tradeoff: "预算与投入权衡",
  resource_limit: "资源约束协调",
  missing_prerequisite: "前置条件缺口",
  evidence_conflict: "证据分歧待裁决",
  blocked_dependency: "上游依赖受阻",
  goal_clarification: "目标边界待澄清",
};

/** Natural Chinese subtitle for Bundle escalation kinds (raw kind key goes into TechnicalDetailsFold). */
export function describeEscalationKind(kind: string | null | undefined): string {
  if (!kind) return "";
  const cleaned = kind.trim();
  if (!cleaned) return "";
  return ESCALATION_KIND_LABELS[cleaned] ?? "上层研究协调";
}

export function describeAccessPathOmittedReason(reason: string | null | undefined): string {
  if (!reason) return "";
  if (reason === "subtree_exceeds_limit") {
    return "当前目录体量超过整目录直接挂载上限，未展开整目录本地路径；请点入下方子目录查看并读取所需文件。";
  }
  return `当前未直接展开整目录本地路径（${reason}），可继续点入子目录浏览。`;
}
