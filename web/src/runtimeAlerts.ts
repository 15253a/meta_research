export type AuthoritativeBlock = {
  block_id: string;
  scope_kind: "stage" | "target" | "resource";
  scope_ref: string;
  run_ref?: string | null;
  target_ref?: string | null;
  resource_key?: string | null;
  block_reason: string;
  generation: number;
  allowed_actions: string[];
  summary: string;
  summary_zh: string;
  action_hint_zh: string;
};

export type HealthCheckItem = {
  name: string;
  status: string;
  reason?: { code?: string } | null;
  parked?: boolean;
  warning?: string;
};

export type HealthAlert = {
  check_name: string;
  component_label: string;
  status: string;
  reason_code: string;
  reason_zh: string;
  action_zh: string;
  parked?: boolean;
  severity: "hard_block" | "warn";
};

export type SubmissionRevisionInfo = {
  scope: string;
  target_ref: string | null;
  run_ref: string | null;
  stage: string;
  title: string;
  rejection_count: number;
  warning_level: string;
  disposition?: "revising" | "backoff_pending" | "operator_required";
  operator_required?: boolean;
  next_retry_at?: string | null;
  last_code: string;
  last_reason_zh: string;
  last_detail_zh?: string | null;
  rejected_at?: string | null;
};

const COMPONENT_LABELS: Record<string, string> = {
  idea_stage: "研究思路调度器",
  idea_stage_worker: "研究思路调度器",
  plan_stage: "研究计划调度器",
  plan_stage_worker: "研究计划调度器",
  bundle_stage: "执行与证据调度器",
  bundle_stage_worker: "执行与证据调度器",
  reasoning_stage: "研究判断调度器",
  reasoning_stage_worker: "研究判断调度器",
  target_run_worker: "工作项执行器",
  target_runs: "工作项执行器",
  target_root_lifecycle: "工作成果结算器",
  target_root: "工作成果结算器",
  database: "本地事实数据库",
  object_store: "产物对象存储",
  owner_interfaces: "核心账本服务",
  durable_feed: "事件日志流",
  projection: "状态投影服务",
};

const HEALTH_REASON_MAP: Record<string, [string, string]> = {
  codex_usage_limit: [
    "模型调用额度已用尽，工作器已暂停推进",
    "额度恢复后可继续推进，当前会话与研究记录已完整保留",
  ],
  codex_contract_failure_detail_code_invalid: [
    "阶段输出契约校验触发内部异常，工作器已暂停推进",
    "请检查当前阶段输出与调度日志，修复并重启工作器后继续",
  ],
  target_root_artifact_storage_unavailable: [
    "研究产物入库存储暂不可用",
    "请检查磁盘空间与产物存储目录权限后重试",
  ],
  provider_cutover_in_progress: [
    "模型服务正在切换中，请稍候片刻",
    "切换完成后会自动恢复推进",
  ],
  provider_unavailable: [
    "模型服务暂不可达，无法继续推进当前阶段",
    "请检查模型接口连接、鉴权状态与网络代理配置",
  ],
  gateway_unavailable: [
    "语义工具网关暂不可用",
    "请检查后台服务健康状态或重启守护进程",
  ],
  worker_not_started: [
    "对应后台工作器尚未启动",
    "请检查守护进程启动状态并确认工作器已就绪",
  ],
  worker_exited: [
    "对应后台工作器异常退出",
    "请查看后台错误日志并重启工作器恢复推进",
  ],
};

const CORE_INFRA_CHECKS = new Set([
  "database",
  "object_store",
  "owner_interfaces",
  "durable_feed",
]);

export function stageSectionLabelZh(section: string): string {
  const normalized = section.trim().toLowerCase();
  return COMPONENT_LABELS[normalized] ?? ({
    idea: "研究思路",
    plan: "研究计划",
    bundle: "执行与证据",
    reasoning: "研究判断",
  } as Record<string, string>)[normalized] ?? section;
}

export function matchesWorkerCheck(
  checkName: string,
  stage: string | null | undefined,
  includeTarget = false,
): boolean {
  const name = checkName.trim().toLowerCase();
  const normalizedStage = (stage ?? "").trim().toLowerCase();
  if (normalizedStage && (name === `${normalizedStage}_stage` || name === `${normalizedStage}_stage_worker`)) {
    return true;
  }
  if (includeTarget || normalizedStage === "bundle") {
    return ["target_run_worker", "target_runs", "target_root_lifecycle", "target_root"].includes(name);
  }
  return false;
}

export function describeHealthCheckZh(check: HealthCheckItem): HealthAlert {
  const name = check.name || "worker";
  const status = check.status || "unavailable";
  const code = check.reason?.code || status;
  const component = COMPONENT_LABELS[name] ?? `后台组件（${name}）`;
  const mapped = HEALTH_REASON_MAP[code];
  const reasonZh = mapped
    ? mapped[0]
    : check.parked
      ? "工作器因连续异常已暂停自动重试"
      : status === "stale"
        ? "状态投影暂时落后于最新事件"
        : `${component}当前暂不可用，阶段推进受阻`;
  const actionZh = mapped
    ? mapped[1]
    : check.parked
      ? "请核查失败原因并在修复后恢复推进"
      : status === "stale"
        ? "系统会自动追赶同步，若长时间未恢复请刷新页面"
        : "可展开技术详情查看原因代码并检查后台服务状态";
  return {
    check_name: name,
    component_label: component,
    status,
    reason_code: code,
    reason_zh: reasonZh,
    action_zh: actionZh,
    parked: Boolean(check.parked),
    severity: status === "unavailable" ? "hard_block" : "warn",
  };
}

export function findHardBlockAlerts(
  checks: readonly HealthCheckItem[] | null | undefined,
  foreground: { stage?: string | null; status?: string | null } | null | undefined,
  serverAlerts?: readonly HealthAlert[] | null,
): HealthAlert[] {
  const stage = foreground?.stage ?? null;
  const includeTarget = (stage ?? "").toLowerCase() === "bundle";
  if (Array.isArray(serverAlerts) && serverAlerts.length > 0) {
    return serverAlerts.filter(
      alert =>
        alert.status === "unavailable" &&
        (matchesWorkerCheck(alert.check_name, stage, includeTarget) || CORE_INFRA_CHECKS.has(alert.check_name)),
    );
  }
  const seen = new Set<string>();
  const alerts: HealthAlert[] = [];
  for (const check of checks ?? []) {
    if (check.status !== "unavailable") continue;
    if (!matchesWorkerCheck(check.name, stage, includeTarget) && !CORE_INFRA_CHECKS.has(check.name)) {
      continue;
    }
    if (seen.has(check.name)) continue;
    seen.add(check.name);
    alerts.push(describeHealthCheckZh(check));
  }
  return alerts;
}

export function formatBlockActionLabelZh(action: string): string {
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

export function findAuthoritativeBlocksForStage(
  blocks: readonly AuthoritativeBlock[] | null | undefined,
  stage: string | null | undefined,
): AuthoritativeBlock[] {
  if (!Array.isArray(blocks) || blocks.length === 0) return [];
  const normalizedStage = (stage ?? "").toLowerCase();
  return blocks.filter(block => {
    if (block.scope_kind === "resource") return true;
    if (block.scope_kind === "target") return normalizedStage === "bundle" || normalizedStage === "";
    return true;
  });
}

export type AuthoritativeBlockActionPayload = {
  block_id?: string;
  scope_kind?: "stage" | "target" | "resource";
  scope_ref?: string;
  run_ref?: string | null;
  target_ref?: string | null;
  resource_key?: string | null;
  action: string;
  expected_generation: number;
  operator_note?: string;
};

export type AuthoritativeBlockActionResult = {
  status: string;
  block_id: string;
  scope_kind: string;
  scope_ref: string;
  run_ref: string | null;
  target_ref: string | null;
  resource_key: string | null;
  block_reason: string;
  action: string;
  previous_generation: number;
  generation: number;
  resolved_at: number;
};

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

export async function resolveAuthoritativeBlockWithRefresh(
  block: Pick<AuthoritativeBlock, "block_id" | "scope_kind" | "scope_ref" | "run_ref" | "target_ref" | "resource_key" | "generation">,
  action: string,
  onRefresh: () => void | Promise<void>,
  executor: (payload: AuthoritativeBlockActionPayload) => Promise<AuthoritativeBlockActionResult>,
): Promise<AuthoritativeBlockActionResult | null> {
  try {
    const result = await executor({
      block_id: block.block_id,
      scope_kind: block.scope_kind,
      scope_ref: block.scope_ref,
      run_ref: block.run_ref ?? undefined,
      target_ref: block.target_ref ?? undefined,
      resource_key: block.resource_key ?? undefined,
      action,
      expected_generation: block.generation,
    });
    await onRefresh();
    return result;
  } catch (error) {
    if (error && typeof error === "object" && "httpStatus" in error && (error as { httpStatus?: unknown }).httpStatus === 409) {
      await onRefresh();
      return null;
    }
    throw error;
  }
}

export type QuestCompletionPhase = "ended" | "rejected" | "stale" | "verifying" | "awaiting";

export type QuestCompletionStateSummary = {
  phase: QuestCompletionPhase;
  cardState: "completed" | "advancing" | "awaiting_quest_completion" | "paused" | "stale";
  badgeText: string;
  eyebrowText: string;
  runtimeLabel: string;
  transitionNote: string | null;
};

/** Project the 5 distinct quest-completion phases without conflating rejection, staleness, and post-confirmation verification. */
export function describeQuestCompletionState(
  view: {
    status?: string | null;
    human_confirmation?: {
      status?: string | null;
      decision?: { decision?: string | null } | null;
    } | null;
  } | null | undefined,
): QuestCompletionStateSummary {
  const rawStatus = (view?.status ?? "").toLowerCase();
  const humanStatus = (view?.human_confirmation?.status ?? "").toLowerCase();
  const decisionKind = (view?.human_confirmation?.decision?.decision ?? "").toLowerCase();

  if (rawStatus === "ended") {
    return {
      phase: "ended",
      cardState: "completed",
      badgeText: "已确认结题",
      eyebrowText: "已完成结题",
      runtimeLabel: "研究已完成",
      transitionNote: null,
    };
  }
  if (rawStatus === "rejected" || decisionKind === "rejected" || humanStatus === "rejected") {
    return {
      phase: "rejected",
      cardState: "paused",
      badgeText: "已暂不结题",
      eyebrowText: "研究继续推进",
      runtimeLabel: "已选择继续研究",
      transitionNote: "你已选择暂不结束，研究将继续保持开启并重新评估。",
    };
  }
  if (rawStatus === "stale" || rawStatus === "domain_rejected" || humanStatus === "stale") {
    return {
      phase: "stale",
      cardState: "stale",
      badgeText: "候选已失效",
      eyebrowText: "结题候选已过期",
      runtimeLabel: "旧结题候选已失效",
      transitionNote: "目标或研究结论已更新，旧候选不能直接结束项目；待新结论形成后会重新生成确认卡。",
    };
  }
  if (
    rawStatus === "human_confirmed"
    || rawStatus === "domain_accepted"
    || decisionKind === "confirmed"
    || humanStatus === "confirmed"
  ) {
    return {
      phase: "verifying",
      cardState: "advancing",
      badgeText: "核验归档中",
      eyebrowText: "结题核验中",
      runtimeLabel: "结题核验归档中",
      transitionNote: "你的确认已记录，系统正在完成最终结题核验与归档，请稍候片刻…",
    };
  }
  return {
    phase: "awaiting",
    cardState: "awaiting_quest_completion",
    badgeText: "待你确认结题",
    eyebrowText: "待人类确认结题",
    runtimeLabel: "待人类确认结题",
    transitionNote: null,
  };
}

export function formatSubmissionRevisionBanner(
  revision: SubmissionRevisionInfo | null | undefined,
): { severity: "warn" | "info"; count: number; text: string; detail: string | null; code: string; operatorRequired: boolean } | null {
  if (!revision || !Number.isFinite(revision.rejection_count) || revision.rejection_count <= 0) {
    return null;
  }
  const count = Math.floor(revision.rejection_count);
  const reason = (revision.last_reason_zh || "交卷校验未通过，正在自动修正").trim();
  const baseDetail = revision.last_detail_zh?.trim() || null;
  const operatorRequired = Boolean(revision.operator_required || revision.disposition === "operator_required");
  if (operatorRequired) {
    const ackHint = "已达连续拒收上限，需在控制台确认解除暂停后继续。";
    return {
      severity: "warn",
      count,
      text: `交卷连续 ${count} 次未通过，等待人工确认后继续 · 卡点：${reason}`,
      detail: baseDetail ? `${ackHint}${baseDetail}` : ackHint,
      code: revision.last_code || "submission_rejected",
      operatorRequired: true,
    };
  }
  if (revision.disposition === "backoff_pending") {
    return {
      severity: count >= 3 || revision.warning_level === "warn" ? "warn" : "info",
      count,
      text: `交卷校验未通过（第 ${count} 次，退避等待自动重试）· 卡点：${reason}`,
      detail: baseDetail,
      code: revision.last_code || "submission_rejected",
      operatorRequired: false,
    };
  }
  return {
    severity: count >= 3 || revision.warning_level === "warn" ? "warn" : "info",
    count,
    text: `交卷校验修正中（第 ${count} 次）· 卡点：${reason}`,
    detail: baseDetail,
    code: revision.last_code || "submission_rejected",
    operatorRequired: false,
  };
}
