import type {
  BundleTargetProjection,
  CompanionAgentProposal,
  CompanionMessage,
  CompanionQuestionViewContext,
  CompanionSessionSummary,
  CompanionSoftConstraint,
  GoalGuidanceAlignment,
  GuidanceStrength,
  HumanCapabilityAuthorization,
  HumanCommand,
  HumanCollaborationProjection,
  PublicSnapshot,
  QuestionTreeItem,
} from "@/api";
import { ProductError } from "@/api";
import type { WorkbenchData } from "@/app/types";
import { GUIDANCE_STRENGTH_META, TARGET_STATUS_META } from "@/design-system/mr";
import type { GuidanceScope } from "@/guidanceApi";
import type { ServerMaterialSelection, WorkMaterialUpload } from "@/workMaterialApi";

export type CompanionProjection = HumanCollaborationProjection["companion"];

export type CompanionSessionEntry = {
  sessionId: string;
  sessionRef: string | null;
  title: string;
  generation: number;
  nativeSessionRef: string | null;
  createdAt: number | null;
  updatedAt?: number | null;
  isCurrent: boolean;
  isPrimary?: boolean;
  isBusy: boolean;
  activeTurnCount: number;
  messageCount?: number;
  status: "active" | "awaiting_first_message" | "historical_readonly";
};

/**
 * Clean seam for Companion session listing.
 * Route A backend currently persists one active session per scope with generation history
 * (`native_sessions` + `/api/v1/companion/sessions/new`). When multi-session backend support
 * lands, set `supportsSwitchingHistoricalSessions: true` and provide `selectSession`.
 */
export type CompanionSessionListSeam = {
  readonly supportsSwitchingHistoricalSessions: boolean;
  readonly scopeRef: string | null;
  readonly activeSessionRef: string | null;
  readonly workspaceRef: string | null;
  readonly workspacePath: string | null;
  readonly currentGeneration: number;
  readonly currentNativeSessionRef: string | null;
  readonly canStartNewSession: boolean;
  readonly switchBlockReason: string | null;
  readonly entries: readonly CompanionSessionEntry[];
  readonly selectSession: ((sessionId: string) => Promise<void>) | null;
};

export type CompanionTargetOption = {
  ref: string;
  label: string;
  statusLabel?: string;
};

export type CompanionScopeRefs = {
  questRef: string | null;
  questionRef: string | null;
  questionTitle: string | null;
  cycleRef: string | null;
  cycleLabel: string | null;
  targets: CompanionTargetOption[];
};

export type CompanionComposerDraftState = {
  text: string;
  strength: GuidanceStrength;
  scopeKind: GuidanceScope["kind"];
  targetRef: string;
  selections: ServerMaterialSelection[];
  uploads: WorkMaterialUpload[];
  visibleToAgents: boolean;
};

export type OptimisticCompanionMessage = {
  localRef: number;
  scopeRef: string;
  sessionRef: string | null;
  content: string;
  interactionRef: string | null;
  matchingProjectedMessagesAtSend: number;
  status: "sending" | "queued";
};

export const COMPANION_MESSAGE_PAGE_SIZE = 50;

export const GUIDANCE_SCOPE_LABELS: Record<GuidanceScope["kind"], string> = {
  quest: "整个项目",
  question: "当前子课题",
  cycle: "当前轮次",
  target: "指定任务",
};

export const GUIDANCE_SCOPE_LONG_LABELS: Record<GuidanceScope["kind"], string> = {
  quest: "整个研究项目",
  question: "指定子课题",
  cycle: "当前研究轮次",
  target: "指定研究工作",
};

const composerDraftRegistry = new Map<string, CompanionComposerDraftState>();

export function defaultComposerDraft(
  hasQuestionContext: boolean,
): CompanionComposerDraftState {
  return {
    text: "",
    strength: 3,
    scopeKind: hasQuestionContext ? "question" : "quest",
    targetRef: "",
    selections: [],
    uploads: [],
    visibleToAgents: true,
  };
}

export function readComposerDraft(
  draftKey: string,
  hasQuestionContext: boolean,
): CompanionComposerDraftState {
  return composerDraftRegistry.get(draftKey) ?? defaultComposerDraft(hasQuestionContext);
}

export function writeComposerDraft(
  draftKey: string,
  next: CompanionComposerDraftState,
): void {
  composerDraftRegistry.set(draftKey, next);
}

export function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function questIdentity(scopeRef: string | null | undefined): string {
  if (!scopeRef) return "";
  return scopeRef.startsWith("quest:") ? scopeRef.slice("quest:".length) : scopeRef;
}

export function messageBody(message: CompanionMessage): string {
  return (
    (message.role === "user" ? message.display_message : null) ??
    message.content ??
    message.message ??
    message.text ??
    ""
  );
}

export function readDocumentText(
  value: Record<string, unknown> | undefined,
  ...keys: string[]
): string | undefined {
  for (const key of keys) {
    const candidate = value?.[key];
    if (typeof candidate === "string" && candidate.trim()) {
      return candidate;
    }
  }
  return undefined;
}

export function isMessagePending(status?: CompanionMessage["status"]): boolean {
  return status === "queued" || status === "processing" || status === "running";
}

export function isCompanionBusy(companion?: CompanionProjection | null): boolean {
  if (!companion) return false;
  if (companion.can_start_new_session === false) return true;
  if (companion.switch_block_reason === "companion_session_busy") return true;
  return companion.messages.some((msg) => isMessagePending(msg.status));
}

export function adaptSingleActiveSessionSeam(
  companion: CompanionProjection | undefined,
  optimisticGeneration?: number | null,
): CompanionSessionListSeam {
  const currentGeneration =
    optimisticGeneration != null &&
    optimisticGeneration > (companion?.native_session_generation ?? -1)
      ? optimisticGeneration
      : (companion?.native_session_generation ?? 1);
  const currentNativeSessionRef =
    optimisticGeneration != null &&
    optimisticGeneration > (companion?.native_session_generation ?? -1)
      ? null
      : (companion?.native_session_ref ?? null);

  const history = companion?.native_sessions ?? [];
  const byGeneration = new Map<number, CompanionSessionEntry>();

  for (const item of history) {
    const isCurrent = item.generation === currentGeneration;
    byGeneration.set(item.generation, {
      sessionId: `${companion?.session_ref ?? "companion"}:gen:${item.generation}`,
      sessionRef: companion?.session_ref ?? null,
      title: `会话 ${item.generation}`,
      generation: item.generation,
      nativeSessionRef: isCurrent
        ? (currentNativeSessionRef ?? item.native_session_ref)
        : item.native_session_ref,
      createdAt: item.created_at ?? null,
      isCurrent,
      isBusy: isCurrent && isCompanionBusy(companion),
      activeTurnCount: isCurrent && isCompanionBusy(companion) ? 1 : 0,
      status: isCurrent
        ? (currentNativeSessionRef ?? item.native_session_ref)
          ? "active"
          : "awaiting_first_message"
        : "historical_readonly",
    });
  }

  if (!byGeneration.has(currentGeneration)) {
    byGeneration.set(currentGeneration, {
      sessionId: `${companion?.session_ref ?? "companion"}:gen:${currentGeneration}`,
      sessionRef: companion?.session_ref ?? null,
      title: `会话 ${currentGeneration}`,
      generation: currentGeneration,
      nativeSessionRef: currentNativeSessionRef,
      createdAt: null,
      isCurrent: true,
      isBusy: isCompanionBusy(companion),
      activeTurnCount: isCompanionBusy(companion) ? 1 : 0,
      status: currentNativeSessionRef ? "active" : "awaiting_first_message",
    });
  }

  const entries = Array.from(byGeneration.values()).sort(
    (a, b) => b.generation - a.generation,
  );

  const busy = isCompanionBusy(companion);

  return {
    supportsSwitchingHistoricalSessions: false,
    scopeRef: companion?.scope_ref ?? null,
    activeSessionRef: companion?.session_ref ?? null,
    workspaceRef: companion?.workspace_ref ?? null,
    workspacePath: companion?.workspace_path ?? null,
    currentGeneration,
    currentNativeSessionRef,
    canStartNewSession:
      companion?.status === "ready" &&
      Boolean(companion.scope_ref) &&
      !busy,
    switchBlockReason:
      companion?.switch_block_reason ??
      (busy ? "companion_session_busy" : null),
    entries,
    selectSession: null,
  };
}

/**
 * Multi-session adapter (#12c-1): lists independent assistant sessions under
 * the current Quest/scope, exposes per-session running status, and allows
 * creating/switching sessions without ever blocking on busy siblings.
 */
export function adaptMultiSessionSeam(
  companion: CompanionProjection | undefined,
  sessions: readonly CompanionSessionSummary[],
  selectedSessionRef: string | null,
  selectSession: (sessionRef: string) => Promise<void>,
): CompanionSessionListSeam {
  const assistantSessions = sessions.filter(
    (item) => item.session_kind === "assistant" && item.status === "open",
  );
  const active =
    assistantSessions.find((item) => item.session_ref === selectedSessionRef) ??
    assistantSessions.find((item) => item.is_primary) ??
    assistantSessions[0] ??
    null;

  const entries: CompanionSessionEntry[] = assistantSessions.map((item, idx) => {
    const isCurrent = active !== null && item.session_ref === active.session_ref;
    return {
      sessionId: item.session_ref,
      sessionRef: item.session_ref,
      title: item.title?.trim() || (item.is_primary ? "主研究助手" : `助手会话 ${idx + 1}`),
      generation: item.native_session_generation,
      nativeSessionRef: item.native_session_ref,
      createdAt: item.created_at,
      updatedAt: item.updated_at,
      isCurrent,
      isPrimary: item.is_primary,
      isBusy: item.is_busy,
      activeTurnCount: item.active_turn_count,
      messageCount: item.message_count,
      status: item.native_session_ref ? "active" : "awaiting_first_message",
    };
  });

  return {
    supportsSwitchingHistoricalSessions: true,
    scopeRef: companion?.scope_ref ?? active?.scope_ref ?? null,
    activeSessionRef: active?.session_ref ?? companion?.session_ref ?? null,
    workspaceRef: companion?.workspace_ref ?? active?.workspace_ref ?? null,
    workspacePath: companion?.workspace_path ?? active?.workspace_path ?? null,
    currentGeneration: active?.native_session_generation ?? companion?.native_session_generation ?? 1,
    currentNativeSessionRef: active?.native_session_ref ?? companion?.native_session_ref ?? null,
    // Creating a brand-new independent session is NEVER blocked by sibling turns.
    canStartNewSession:
      companion?.status === "ready" && Boolean(companion?.scope_ref),
    switchBlockReason: null,
    entries,
    selectSession,
  };
}

export function extractErrorCode(error: unknown): string {
  if (error instanceof ProductError) return error.code;
  if (error instanceof Error && error.message.trim()) return error.message.trim();
  return "request_failed";
}

export function isSessionBusyError(error: unknown): boolean {
  if (error instanceof ProductError) {
    return (
      error.code === "companion_session_busy" ||
      (error.httpStatus === 409 && error.code.includes("busy"))
    );
  }
  return extractErrorCode(error) === "companion_session_busy";
}

export function humanizeCompanionError(
  error: unknown,
  fallback = "操作未能完成，已有输入与研究记录已完整保留。",
): { summary: string; code: string } {
  const code = extractErrorCode(error);
  if (code === "companion_session_busy") {
    return {
      summary: "还有消息在执行或排队；等待结束后再重试，当前输入内容已保留。",
      code,
    };
  }
  if (code === "guidance_confirmation_required") {
    return {
      summary: "当前流程要求先由研究助手生成确认卡再交给研究，请改点「请助手先审阅」。",
      code,
    };
  }
  if (code === "agent_proposal_stale") {
    return {
      summary: "这条建议已有更新版本，旧确认依据已失效；请刷新后核对最新建议。",
      code,
    };
  }
  if (code === "csrf_token_unavailable" || code === "csrf_invalid") {
    return {
      summary: "会话校验已失效，请刷新页面后重试。",
      code,
    };
  }
  if (error instanceof ProductError && error.httpStatus === 409) {
    return {
      summary: "研究状态或当前会话刚刚发生变化，本次操作未写入；你的输入已保留，刷新后可重试。",
      code,
    };
  }
  return { summary: fallback, code };
}

export function findQuestionByRef(
  snapshot: PublicSnapshot | null,
  questionRef: string | null,
): QuestionTreeItem | null {
  if (!questionRef || snapshot?.question_tree?.status !== "ready") return null;
  return (
    snapshot.question_tree.items.find(
      (item) => item.question_ref === questionRef,
    ) ?? null
  );
}

export function buildQuestionViewContext(
  question: QuestionTreeItem | null,
): CompanionQuestionViewContext | null {
  if (!question || question.lifecycle_revision === null) return null;
  return {
    kind: "question",
    quest_ref: question.quest_ref,
    question_ref: question.question_ref,
    content_ref: question.content_ref,
    content_hash: question.content_hash,
    lifecycle_revision: question.lifecycle_revision,
  };
}

function targetStatusShortLabel(rawStatus?: string | null): string | undefined {
  if (!rawStatus) return undefined;
  const key = rawStatus.toLowerCase() as keyof typeof TARGET_STATUS_META;
  if (key in TARGET_STATUS_META) {
    return TARGET_STATUS_META[key].shortLabel;
  }
  return undefined;
}

export function extractScopeRefs(
  data: WorkbenchData,
  scopeRef: string | null,
  focusedQuestionRef: string | null,
  focusedQuestionTitle: string | null,
): CompanionScopeRefs {
  const snapshot = data.snapshot;
  const questRef =
    questIdentity(scopeRef) ||
    data.activeQuestRef ||
    snapshot?.research_space.current_quest.quest_ref ||
    null;

  const foreground = snapshot?.research_control?.foreground ?? null;
  const matchedFocused = findQuestionByRef(snapshot, focusedQuestionRef);
  const effectiveQuestionRef =
    focusedQuestionRef ??
    foreground?.question_ref ??
    snapshot?.research_space.current_question?.question_ref ??
    null;
  const matchedEffective =
    matchedFocused ?? findQuestionByRef(snapshot, effectiveQuestionRef);
  const questionTitle =
    focusedQuestionTitle ??
    matchedEffective?.title ??
    snapshot?.research_space.current_question?.title ??
    null;

  const cycles = data.overview?.cycles ?? [];
  const latestMatchingCycle = effectiveQuestionRef
    ? ([...cycles]
        .reverse()
        .find((cycle) => cycle.question_ref === effectiveQuestionRef) ?? null)
    : null;
  const lastOverviewCycle = !focusedQuestionRef ? (cycles.at(-1) ?? null) : null;

  const cycleRef =
    (matchedFocused?.cycle_binding.status === "bound"
      ? matchedFocused.cycle_binding.cycle_ref || null
      : null) ??
    (!focusedQuestionRef || foreground?.question_ref === effectiveQuestionRef
      ? (foreground?.cycle_ref ?? null)
      : null) ??
    latestMatchingCycle?.cycle_ref ??
    lastOverviewCycle?.cycle_ref ??
    null;

  const matchedCycle = cycleRef
    ? (cycles.find((cycle) => cycle.cycle_ref === cycleRef) ?? null)
    : null;

  const cycleOrdinal =
    matchedCycle?.ordinal ??
    (cycleRef && data.overview?.cycle_ref === cycleRef
      ? (data.overview?.cycle_ordinal ?? null)
      : null);
  const cycleLabel = cycleRef
    ? cycleOrdinal != null
      ? `第 ${cycleOrdinal} 轮`
      : "当前轮次"
    : null;

  const targetMap = new Map<string, CompanionTargetOption>();
  if (matchedCycle?.targets?.length) {
    for (const target of matchedCycle.targets) {
      if (!target.target_ref) continue;
      targetMap.set(target.target_ref, {
        ref: target.target_ref,
        label: target.target_key || target.summary || target.target_ref,
        statusLabel: targetStatusShortLabel(target.status),
      });
    }
  }
  const bundleStageCycleRef =
    snapshot?.bundle_stage?.eligibility?.cycle_ref ??
    snapshot?.bundle_stage?.stage_run_request?.cycle_ref ??
    foreground?.cycle_ref ??
    null;
  if (cycleRef && bundleStageCycleRef === cycleRef) {
    const bundleTargets: readonly BundleTargetProjection[] =
      snapshot?.bundle_stage?.target_graph?.targets ?? [];
    for (const target of bundleTargets) {
      if (!target.target_ref || targetMap.has(target.target_ref)) continue;
      targetMap.set(target.target_ref, {
        ref: target.target_ref,
        label: target.target_key || target.target_ref,
        statusLabel: targetStatusShortLabel(
          target.canonical_status ?? target.status,
        ),
      });
    }
  }

  return {
    questRef,
    questionRef: effectiveQuestionRef,
    questionTitle,
    cycleRef,
    cycleLabel,
    targets: Array.from(targetMap.values()),
  };
}

export function buildSemanticScope(
  kind: GuidanceScope["kind"],
  refs: CompanionScopeRefs,
  selectedTargetRef?: string,
): GuidanceScope | null {
  if (!refs.questRef) return null;
  if (kind === "quest") {
    return { kind: "quest", quest_ref: refs.questRef };
  }
  if (kind === "question" && refs.questionRef) {
    return {
      kind: "question",
      quest_ref: refs.questRef,
      question_ref: refs.questionRef,
    };
  }
  if (kind === "cycle" && refs.questionRef && refs.cycleRef) {
    return {
      kind: "cycle",
      quest_ref: refs.questRef,
      question_ref: refs.questionRef,
      cycle_ref: refs.cycleRef,
    };
  }
  const targetRef = selectedTargetRef || refs.targets[0]?.ref;
  if (kind === "target" && refs.questionRef && refs.cycleRef && targetRef) {
    return {
      kind: "target",
      quest_ref: refs.questRef,
      question_ref: refs.questionRef,
      cycle_ref: refs.cycleRef,
      target_ref: targetRef,
    };
  }
  return null;
}

export function describeSemanticScopeSummary(
  scope: GuidanceScope | null,
  refs: CompanionScopeRefs,
): string {
  if (!scope) return "整个研究项目";
  if (scope.kind === "question") {
    return refs.questionTitle
      ? `当前子课题 · ${refs.questionTitle}`
      : "当前子课题";
  }
  if (scope.kind === "cycle") {
    return refs.cycleLabel
      ? `${refs.cycleLabel}（仅本轮，不延伸至下一轮）`
      : "当前研究轮次（仅本轮）";
  }
  if (scope.kind === "target") {
    const matched = refs.targets.find((t) => t.ref === scope.target_ref);
    return matched ? `指定任务 · ${matched.label}` : "指定研究任务";
  }
  return "整个研究项目（所有子课题与后续轮次）";
}

export function formatStrengthSummary(strength: GuidanceStrength): string {
  const meta = GUIDANCE_STRENGTH_META[strength];
  return `${strength} · ${meta.label}`;
}

export function optimisticMessageIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  if (
    optimistic.interactionRef &&
    messages.some(
      (message) => message.message_ref === `${optimistic.interactionRef}:user`,
    )
  ) {
    return true;
  }
  return (
    messages.filter(
      (message) =>
        message.role === "user" &&
        message.scope_ref === optimistic.scopeRef &&
        messageBody(message) === optimistic.content,
    ).length > optimistic.matchingProjectedMessagesAtSend
  );
}

export function optimisticReplyIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  if (!optimistic.interactionRef) return false;
  return messages.some(
    (message) =>
      message.message_ref === `${optimistic.interactionRef}:assistant`,
  );
}

export function optimisticTurnIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  return (
    optimisticMessageIsProjected(optimistic, messages) &&
    optimisticReplyIsProjected(optimistic, messages)
  );
}

export function findGoalAlignmentForConstraint(
  constraint: CompanionSoftConstraint,
  alignments: readonly GoalGuidanceAlignment[],
): GoalGuidanceAlignment | null {
  return (
    alignments.find(
      (item) =>
        item.guide_ref.constraint_ref === constraint.constraint_ref &&
        item.guide_ref.revision === constraint.revision &&
        (!constraint.guidance_hash ||
          item.guide_ref.guidance_hash === constraint.guidance_hash),
    ) ?? null
  );
}

export function findCommandAuthorization(
  command: HumanCommand,
  collaboration?: HumanCollaborationProjection,
): HumanCapabilityAuthorization | null {
  const receiptRef = command.confirmation_receipt?.receipt_ref;
  if (receiptRef && collaboration?.commands.authorizations) {
    const matched = collaboration.commands.authorizations.find(
      (item) => item.confirmation_receipt_ref === receiptRef,
    );
    if (matched) return matched;
  }
  return command.authorization ?? null;
}

export function isCommandResolved(
  command: HumanCommand,
  authorization?: HumanCapabilityAuthorization | null,
): boolean {
  return Boolean(
    command.executed ||
      command.control_execution ||
      command.status === "cancelled" ||
      authorization,
  );
}

export function isAgentProposalPending(proposal: CompanionAgentProposal): boolean {
  return proposal.status === "proposed";
}
