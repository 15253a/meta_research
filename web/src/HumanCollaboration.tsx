import { CompanionFiles } from "./CompanionFiles";
import { QuestResearchTime, durationLabel } from "./QuestResearchTime";
import { ServerMaterialPicker } from "./ServerMaterialPicker";
import { useWorkMaterialDraft, WorkMaterialFields, WorkMaterialReferences, HumanRequestMaterialReferences } from "./WorkMaterialForm";
import { questMaterialReceiver, setWorkMaterialVisibility, type ServerMaterialSelection } from "./workMaterialApi";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { useReplyStream } from "./chatReplyStream";
import { MetaTrace } from "./MetaTrace";
import { usePageDraft, usePageReadingPosition } from "./pageDraft";
import { GuidanceConfirmation } from "./GuidanceConfirmation";
import { sendGuidanceConversation, submitDirectGuidance, type GuidanceScope } from "./guidanceApi";
import "./assistant-readability.css";
import {
  authorizeHumanCommand,
  confirmHumanCommand,
  convertAgentProposalToCommandDraft,
  deliverPendingHumanRequestResponse,
  createHumanCommand,
  downloadHumanRequestHandoff,
  executeHumanCommand,
  hydratePendingHumanRequestRecovery,
  humanRequestRecoveryCollectionError,
  pendingHumanRequestResponse,
  pendingHumanRequestResponsePreview,
  humanResponseDeliveryState,
  subscribeHumanResponseDelivery,
  hasLegacyHumanRequestMaterial,
  previewHumanCommand,
  ProductError,
  readHumanRequestHandoff,
  reconcileHumanRequestResponses,
  respondToHumanRequest,
  retryHumanRequest,
  reviseHumanCommand,
  sendCompanionMessage,
  startNewCompanionSession,
  withdrawSoftConstraint,
  type GuidanceStrength,
  type GuidanceDelivery,
  type GoalGuidanceAlignment,
  type CompanionAgentProposal,
  type CompanionMessage,
  type CompanionSessionSwitch,
  type CompanionSoftConstraint,
  type HumanCollaborationProjection,
  type HumanCapabilityAuthorization,
  type HumanCommand,
  type HumanCommandDraft,
  type HumanCapabilityCommandDraft,
  type HumanRequestImpactPreview,
  type HumanRequestHandoff,
  type HumanRequestItem,
  type HumanRequestResponseBody,
  type HumanReplyMaterial,
  type QuestionTreeItem,
  type ResearchControlAction,
  type ResearchControlProjection,
} from "./api";

export type CompanionShellState =
  | "loading"
  | "first-error"
  | "readiness-unavailable"
  | "ready-empty"
  | "ready-active";

const requestCopy: Record<HumanRequestItem["kind"], {
  list: string;
  draftLabel: string;
  draftPlaceholder: string;
}> = {
  library_reconnect: {
    list: "图书馆访问",
    draftLabel: "就图书馆恢复事项发消息",
    draftPlaceholder: "询问当前状态，或说明你希望怎样处理……",
  },
  external_material_api_access: {
    list: "外部材料或 API",
    draftLabel: "就外部材料事项发消息",
    draftPlaceholder: "询问为什么需要材料，或讨论替代路线……",
  },
  offline_action: {
    list: "线下操作",
    draftLabel: "就线下操作事项发消息",
    draftPlaceholder: "询问步骤、安全边界，或说明现场限制……",
  },
  capability_authorization: {
    list: "低频权限",
    draftLabel: "就权限事项发消息",
    draftPlaceholder: "询问风险，或讨论更窄的授权范围……",
  },
  system_operation_help: {
    list: "系统操作协助",
    draftLabel: "就系统操作失败发消息",
    draftPlaceholder: "询问错误背景或确认将重试哪个操作……",
  },
  research_time_extension: {
    list: "预算调整", draftLabel: "就研究预算调整发消息",
    draftPlaceholder: "了解尚缺工作、预计耗时和不延长时可交付的内容……",
  },
};

function renderAgentText(value: string): ReactNode {
  return value.split(/(https?:\/\/[^\s]+)/g).map((part, index) => (
    /^https?:\/\//.test(part) ? (
      <a key={`${index}:${part}`} href={part} target="_blank" rel="noreferrer">
        {part}
      </a>
    ) : part
  ));
}

const fallbackCompanionCopy: Record<CompanionShellState, {
  label: string;
  message: string;
}> = {
  loading: {
    label: "正在建立上下文",
    message: "研究状态返回后，我会在同一个窗口解释正在发生什么。",
  },
  "first-error": {
    label: "本地连接不可用",
    message: "研究状态尚未返回；页面会保持在原处，服务恢复后可以重新读取。",
  },
  "readiness-unavailable": {
    label: "底座尚未就绪",
    message: "研究服务当前不可用。页面保持只读，不会猜测或补写研究状态。",
  },
  "ready-empty": {
    label: "研究空间已就绪",
    message: "可以从“开始研究”设定目标；我会在这里协助你理解进展与讨论下一步。",
  },
  "ready-active": {
    label: "跟随当前研究",
    message: "可以让我按你的要求调查、执行并核验已授权工作。工作空间持续保留；正式回应由你选择并提交。",
  },
};

function messageText(message: CompanionMessage): string {
  return (message.role === "user" ? message.display_message : null)
    ?? message.content ?? message.message ?? message.text ?? "";
}

function CompanionHumanMessage({ message }: { message: CompanionMessage }) {
  return <>
    <span className="companion-human-message">{messageText(message)}</span>
    {message.role === "user" && message.display_message != null ? (
      <details className="companion-writing-input">
        <summary>写作设置与来源</summary>
        <pre>{message.content ?? message.message ?? message.text ?? ""}</pre>
      </details>
    ) : null}
  </>;
}

type CompanionSessionProjection = HumanCollaborationProjection["companion"];

function useCompanionSessionSwitch(companion: CompanionSessionProjection | undefined, onChanged: () => void) {
  const [switching, setSwitching] = useState(false);
  const [switched, setSwitched] = useState<CompanionSessionSwitch | null>(null);
  const switchingRef = useRef(false);
  const session: CompanionSessionProjection | undefined = switched && companion && switched.scope_ref === companion.scope_ref
    && switched.native_session_generation > (companion?.native_session_generation ?? -1)
    ? { ...companion, native_session_generation: switched.native_session_generation, native_session_ref: null } : companion;
  const busy = companion?.can_start_new_session === false
    || companion?.messages.some(message => ["queued", "processing", "running"].includes(message.status ?? ""));
  const start = async (scopeRef: string) => {
    if (switchingRef.current) return;
    if (busy) throw new ProductError("companion_session_busy");
    switchingRef.current = true;
    setSwitching(true);
    try {
      setSwitched(await startNewCompanionSession(scopeRef));
      onChanged();
    } finally {
      switchingRef.current = false;
      setSwitching(false);
    }
  };
  return { session, switching, busy, start };
}

function CompanionSessionState({ companion, switching = false, busy = false }: {
  companion?: CompanionSessionProjection;
  switching?: boolean;
  busy?: boolean;
}) {
  if (!companion || companion.status !== "ready") return null;
  return <details className="companion-session-state" data-testid="companion-session-state">
    <summary>{switching ? "正在准备新会话…" : `会话 ${companion.native_session_generation ?? 1} · ${companion.native_session_ref ? "已启动" : "等待首条消息启动"}`}</summary>
    <p>同一研究工作空间持续保留；输入 /new 更换原生会话，旧对话可回看并按需读取。</p>
    <code>{companion.workspace_path ?? companion.workspace_ref ?? companion.session_ref}</code>
    {companion.native_session_ref ? <p>当前原生会话 <code>{companion.native_session_ref}</code></p> : null}
    {busy ? <p role="status">还有消息在执行或排队，请等它们结束后输入 /new。</p> : null}
    {companion.native_sessions?.length ? <ul>{companion.native_sessions.map(item => <li key={item.generation}>会话 {item.generation} · <code>{item.native_session_ref ?? "尚未启动"}</code></li>)}</ul> : null}
  </details>;
}

function companionError(error: unknown): string {
  return reasonCode(error) === "companion_session_busy"
    ? "还有消息在执行或排队；等待结束后再输入 /new。"
    : reasonCode(error);
}

function documentText(
  value: Record<string, unknown> | undefined,
  ...keys: string[]
): string | undefined {
  for (const key of keys) {
    const candidate = value?.[key];
    if (typeof candidate === "string" && candidate.trim()) return candidate;
  }
  return undefined;
}

function reasonCode(error: unknown): string {
  return error instanceof Error ? error.message : "request_failed";
}

function humanRequestScopeStale(code: string, error?: unknown): boolean {
  return code === "root_agent_human_request_scope_stale"
    || code === "root_human_request_scope_stale"
    || code === "quest_time_budget_revision_stale"
    || code === "human_request_not_current"
    || code === "human_request_response_conflict"
    || code === "resource.conflict"
    || code === "precondition.failed"
    || code === "fence.stale"
    || (error instanceof ProductError && error.httpStatus === 409);
}

function submitTextareaOnEnter(
  event: ReactKeyboardEvent<HTMLTextAreaElement>,
): void {
  if (
    event.key !== "Enter"
    || event.shiftKey
    || event.nativeEvent.isComposing
  ) return;
  event.preventDefault();
  event.currentTarget.form?.requestSubmit();
}

const COMPANION_MESSAGE_PAGE_SIZE = 50;

type OptimisticCompanionMessage = {
  localRef: number;
  scopeRef: string;
  content: string;
  interactionRef: string | null;
  matchingProjectedMessagesAtSend: number;
  status: "sending" | "queued";
};

function optimisticMessageIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  if (optimistic.interactionRef && messages.some((message) =>
    message.message_ref === `${optimistic.interactionRef}:user`
  )) return true;
  return messages.filter((message) =>
    message.role === "user"
    && message.scope_ref === optimistic.scopeRef
    && messageText(message) === optimistic.content
  ).length > optimistic.matchingProjectedMessagesAtSend;
}

function optimisticReplyIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  if (optimistic.interactionRef) return messages.some((message) =>
    message.message_ref === `${optimistic.interactionRef}:assistant`
  );
  return false;
}

function optimisticTurnIsProjected(
  optimistic: OptimisticCompanionMessage,
  messages: readonly CompanionMessage[],
): boolean {
  return optimisticMessageIsProjected(optimistic, messages)
    && optimisticReplyIsProjected(optimistic, messages);
}

function scrollToConversationMessage(element: HTMLElement | null) {
  const chat = element?.closest<HTMLElement>(".lumen-chat, .hc-draft-transcript");
  const article = element?.closest<HTMLElement>("article");
  if (!chat || !article) return;
  // Action cards can follow the transcript. Scroll to the message itself,
  // otherwise scrolling to scrollHeight hides new replies above those cards.
  chat.scrollTop += article.getBoundingClientRect().bottom
    - chat.getBoundingClientRect().bottom + 18;
}

function PendingCompanionReply({ message, onChanged }: {
  message: OptimisticCompanionMessage;
  onChanged: () => void;
}) {
  return <CompanionReplyContent
    message={{
      message_ref: message.interactionRef ? `${message.interactionRef}:assistant` : undefined,
      scope_ref: message.scopeRef,
      role: "assistant",
      status: "queued",
      content: "",
    }}
    scopeRef={message.scopeRef}
    onChanged={onChanged}
  />;
}

function CompanionReplyContent({ message, scopeRef, onChanged }: {
  message: CompanionMessage;
  scopeRef: string | null;
  onChanged: () => void;
}) {
  const pending = ["queued", "processing", "running"].includes(message.status ?? "");
  const interactionRef = message.message_ref?.endsWith(":assistant")
    ? message.message_ref.slice(0, -":assistant".length)
    : null;
  const preview = useReplyStream(pending && interactionRef && scopeRef
    ? `/api/v1/companion/messages/${encodeURIComponent(interactionRef)}/stream?scope_ref=${encodeURIComponent(scopeRef)}`
    : null, onChanged);
  const content = pending && preview?.text ? preview.text : messageText(message);
  const replying = pending && (!preview || ["queued", "processing", "running"].includes(preview.status));
  const failed = message.status === "failed" || pending && preview?.status === "failed";
  const [showFailureReason, setShowFailureReason] = useState(false);
  const contentRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    scrollToConversationMessage(contentRef.current);
  }, [content]);
  return <span ref={contentRef} style={{ whiteSpace: "pre-wrap" }}>{content}{replying ? (
    <span className="lumen-message-state" role="status">
      {content ? "正在回复…" : "Codex 正在思考…"}
    </span>
  ) : null}{failed ? (
    <span className="lumen-message-state">
      <span role="alert">本次回复未完成，消息和已有记录已保留。</span>
      {message.reason?.code ? <>
        <button type="button" aria-expanded={showFailureReason} onClick={() => setShowFailureReason(value => !value)}>
          查看原因代码
        </button>
        {showFailureReason ? <code>{message.reason.code}</code> : null}
      </> : null}
    </span>
  ) : null}</span>;
}

function openRequests(projection?: HumanCollaborationProjection): HumanRequestItem[] {
  return projection?.human_requests.items.filter((item) => item.status === "open") ?? [];
}

function questIdentity(scopeRef: string): string {
  return scopeRef.startsWith("quest:") ? scopeRef.slice("quest:".length) : scopeRef;
}

function scopeLabel(request: HumanRequestItem): string {
  return request.direct_waiters?.some((waiter) => waiter.wait_scope === "quest")
    ? "影响整个研究"
    : "只影响相关任务";
}

function requestStatusLabel(status: HumanRequestItem["status"]): string {
  return {
    open: "待处理",
    satisfied: "已处理",
    unsatisfied: "已回应，未满足",
    declined: "已拒绝",
    withdrawn: "已撤回",
    expired: "已过期",
    superseded: "已有后续事项",
  }[status];
}

type RequestReceiptTone = "success" | "warning" | "neutral";

function explicitRequestDecisions(
  request?: Pick<HumanRequestItem, "evaluation" | "disposition">,
): string[] {
  const evaluationDecision = typeof request?.evaluation?.decision === "string"
    ? request.evaluation.decision
    : null;
  const dispositionDecision = typeof request?.disposition?.decision === "string"
    ? request.disposition.decision
    : null;
  return [evaluationDecision, dispositionDecision].filter(
    (value): value is string => Boolean(value),
  );
}

function requestStatusTone(
  status: HumanRequestItem["status"],
  request?: Pick<HumanRequestItem, "evaluation" | "disposition">,
): "open" | RequestReceiptTone {
  if (status === "open") return "open";
  if (status === "satisfied") {
    const explicit = explicitRequestDecisions(request);
    if (explicit.some((value) => value !== "satisfied")) {
      return explicit.every((value) => value === "satisfied" || value === "declined")
        ? "neutral"
        : "warning";
    }
    return "success";
  }
  if (status === "unsatisfied" || status === "expired") return "warning";
  return "neutral";
}

function humanRequestReceiptPresentation(
  request: HumanRequestItem,
  options: { recorded: boolean; retryStatus: "processing" | "succeeded" | null },
): { tone: RequestReceiptTone; title: string; summary: string } {
  const explicitDecisions = explicitRequestDecisions(request);
  const hasContradictoryDecision = explicitDecisions.some((value) => value !== "satisfied");
  const onlyDeclinedContradiction = hasContradictoryDecision
    && explicitDecisions.every((value) => value === "satisfied" || value === "declined");

  if (
    options.retryStatus === "succeeded"
    && (request.status === "open" || request.status === "satisfied")
    && !hasContradictoryDecision
  ) {
    return {
      tone: "success",
      title: "原任务已收到重试请求",
      summary: "重试请求已交回研究流程，系统会继续推进原任务。",
    };
  }
  const prefix = options.recorded || request.responses?.length ? "回应已提交" : "请求状态已更新";
  const title = `${prefix} · ${requestStatusLabel(request.status)}`;
  switch (request.status) {
    case "satisfied":
      if (hasContradictoryDecision) {
        if (onlyDeclinedContradiction) {
          return {
            tone: "neutral",
            title,
            summary: "你的决定已收到并交回研究流程，系统会按此调整后续安排。",
          };
        }
        return {
          tone: "warning",
          title,
          summary: "已收到你的回应，但当前核验结果尚未完全确认满足，相关任务可能尚未恢复；请查看详情或留意后续提示。",
        };
      }
      return {
        tone: "success",
        title,
        summary: "你的回应已收到并交回研究流程，系统会继续推进相关研究工作。",
      };
    case "unsatisfied":
      return {
        tone: "warning",
        title,
        summary: "已收到你的回应，但当前条件尚未完全满足，相关任务暂未恢复；请留意后续补充说明或新待办。",
      };
    case "expired":
      return {
        tone: "warning",
        title,
        summary: "这项请求已过期；如仍需协助，系统会在必要时发起新的事项。",
      };
    case "declined":
      return {
        tone: "neutral",
        title,
        summary: "你的决定已收到并交回研究流程，系统会按此调整后续安排。",
      };
    case "withdrawn":
      return {
        tone: "neutral",
        title,
        summary: "这项请求已撤回，无需继续处理。",
      };
    case "superseded":
      return {
        tone: "neutral",
        title,
        summary: "这项请求已有更新版本或后续事项替代，请查看最新待办。",
      };
    default:
      if (hasContradictoryDecision) {
        return {
          tone: onlyDeclinedContradiction ? "neutral" : "warning",
          title: options.retryStatus === "succeeded" ? "重试状态待进一步核对" : title,
          summary: onlyDeclinedContradiction
            ? "请求状态已更新，系统会按当前结果调整后续安排。"
            : "重试请求已送达，但原任务核验尚未确认恢复，请查看详情或留意后续提示。",
        };
      }
      return {
        tone: "neutral",
        title,
        summary: "你的回应已收到并交回研究流程。",
      };
  }
}

type CompanionComposerDraft = { text: string; strength: GuidanceStrength };
let companionComposerDrafts: Record<string, CompanionComposerDraft> = {};

export function QuestCompanion({
  state,
  collaboration,
  researchControl,
  questions = [],
  questionContext = null,
  onChanged,
  onOpenRequest,
  goalAlignment = [],
  onHide,
}: {
  state: CompanionShellState;
  collaboration?: HumanCollaborationProjection;
  researchControl?: ResearchControlProjection;
  questions?: readonly QuestionTreeItem[];
  questionContext?: QuestionTreeItem | null;
  onChanged: () => void;
  onOpenRequest: (requestRef: string) => void;
  goalAlignment?: GoalGuidanceAlignment[];
  onHide?: () => void;
}) {
  const companion = collaboration?.companion;
  const sessionSwitch = useCompanionSessionSwitch(companion, onChanged);
  const ready = companion?.status === "ready";
  const canSend = ready && Boolean(companion.scope_ref);
  const scopeRef = companion?.scope_ref ?? null;
  const draftKey = `${scopeRef}:${questionContext?.question_ref ?? "quest"}`;
  const [composerDrafts, setComposerDrafts] = useState(companionComposerDrafts);
  const composerDraft = composerDrafts[draftKey] ?? { text: "", strength: 3 as GuidanceStrength };
  const [directScopeKind, setDirectScopeKind] = useState<"quest" | "question">(questionContext ? "question" : "quest");
  const [directSubmitting, setDirectSubmitting] = useState(false);
  const updateComposer = (patch: Partial<CompanionComposerDraft>) => setComposerDrafts(current => {
    const next = { ...current, [draftKey]: { ...(current[draftKey] ?? { text: "", strength: 3 as GuidanceStrength }), ...patch } };
    companionComposerDrafts = next;
    return next;
  });
  const draft = composerDraft.text;
  const strength = composerDraft.strength;
  const setDraft = (value: string | ((current: string) => string)) => setComposerDrafts(current => {
    const prior = current[draftKey] ?? { text: "", strength: 3 as GuidanceStrength };
    const next = { ...current, [draftKey]: { ...prior, text: typeof value === "string" ? value : value(prior.text) } };
    companionComposerDrafts = next;
    return next;
  });
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [optimisticMessages, setOptimisticMessages] = useState<
    OptimisticCompanionMessage[]
  >([]);
  const optimisticSequence = useRef(0);
  const [visibleMessageCount, setVisibleMessageCount] = useState(
    COMPANION_MESSAGE_PAGE_SIZE,
  );
  const chatRef = useRef<HTMLDivElement>(null);
  const materials = useWorkMaterialDraft(`companion-guidance:${scopeRef ?? "none"}`, questMaterialReceiver(questIdentity(scopeRef ?? "")));
  const requests = scopeRef
    ? openRequests(collaboration).filter((request) => Boolean(request.quest_ref)
      && questIdentity(request.quest_ref!) === questIdentity(scopeRef))
    : [];
  const attention = requests.find((request) =>
    request.direct_waiters?.some((waiter) => waiter.wait_scope === "quest"),
  ) ?? requests[0];
  const messages = useMemo(() => scopeRef
    ? companion?.messages.filter((item) =>
      item.scope_ref === scopeRef
      && item.view_context?.kind !== "human_request",
    ) ?? []
    : [], [companion?.messages, scopeRef]);
  const hiddenMessageCount = Math.max(0, messages.length - visibleMessageCount);
  const visibleMessages = hiddenMessageCount
    ? messages.slice(-visibleMessageCount)
    : messages;
  const visibleOptimisticMessages = optimisticMessages.filter((message) =>
    message.scopeRef === scopeRef
    && !optimisticMessageIsProjected(message, messages)
  );
  const unprojectedReplies = optimisticMessages.filter((message) =>
    message.scopeRef === scopeRef && !optimisticReplyIsProjected(message, messages)
  );
  const softConstraints = scopeRef
    ? companion?.soft_constraints.filter((item) => item.scope_ref === scopeRef) ?? []
    : [];
  const activeConstraints = softConstraints.filter((item) => item.status === "active");
  const withdrawnConstraints = softConstraints.filter((item) => item.status !== "active");
  const agentProposals = scopeRef
    ? companion?.agent_proposals.filter((item) => item.scope_ref === scopeRef && item.status !== "dismissed") ?? []
    : [];
  const pendingProposals = agentProposals.filter((item) => item.status === "proposed");
  const resolvedProposals = agentProposals.filter((item) => item.status !== "proposed");
  const commands = collaboration?.commands.items.filter((item) =>
    (item.scope_ref === scopeRef || item.scope_ref === "runtime:telemetry")
    && ["capability_authorization", "research_control"].includes(
      item.draft.command_kind,
    )
  ) ?? [];
  const commandAuthorization = (command: HumanCommand) => collaboration?.commands.authorizations.find((item) =>
    item.confirmation_receipt_ref === command.confirmation_receipt?.receipt_ref,
  ) ?? command.authorization;
  const commandResolved = (command: HumanCommand) => command.executed || Boolean(command.control_execution)
    || command.status === "cancelled" || Boolean(commandAuthorization(command));
  const pendingCommands = commands.filter(command => !commandResolved(command));
  const completedCommands = commands.filter(commandResolved);
  const [operationHistoryOpen, setOperationHistoryOpen] = useState(false);
  const [guidanceHistoryOpen, setGuidanceHistoryOpen] = useState(false);
  const broadAuthorizationHistory = scopeRef
    ? collaboration?.commands.authorizations.filter((item) =>
      item.scope_ref === scopeRef
      && item.authorization_kind === "broad_research"
      && item.is_current !== false,
    ) ?? []
    : [];
  const currentBroadAuthorization = broadAuthorizationHistory.reduce<
    HumanCapabilityAuthorization | null
  >((latest, item) => !latest || item.created_at >= latest.created_at ? item : latest, null);
  const broadResearchAuthorizations = currentBroadAuthorization?.decision === "granted"
    && currentBroadAuthorization.effective_decision !== "revoked"
    ? [currentBroadAuthorization]
    : [];

  useEffect(() => {
    setVisibleMessageCount(COMPANION_MESSAGE_PAGE_SIZE);
    setOperationHistoryOpen(false);
    setGuidanceHistoryOpen(false);
  }, [scopeRef]);

  const newestMessageRef = visibleOptimisticMessages.at(-1)?.localRef
    ?? messages.at(-1)?.message_ref
    ?? messages.at(-1)?.created_at
    ?? messages.length;
  useEffect(() => {
    const chat = chatRef.current;
    if (!chat) return;
    const latest = chat.querySelectorAll<HTMLElement>(".lumen-message");
    scrollToConversationMessage(latest.item(latest.length - 1));
  }, [newestMessageRef, scopeRef]);
  const optimisticProjectionKey = optimisticMessages.map((message) =>
    `${message.localRef}:${message.interactionRef ?? "pending"}`
  ).join("|");
  useEffect(() => {
    setOptimisticMessages((current) => {
      const remaining = current.filter((message) =>
        !optimisticTurnIsProjected(message, messages)
      );
      return remaining.length === current.length ? current : remaining;
    });
  }, [messages, optimisticProjectionKey]);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const message = draft;
    if (!canSend || !scopeRef || !message.trim() || sendingRef.current) return;
    if (message.trim() === "/new") {
      sendingRef.current = true;
      setError(null);
      try {
        await sessionSwitch.start(scopeRef);
        setDraft("");
      } catch (caught) { setError(companionError(caught)); }
      finally { sendingRef.current = false; }
      return;
    }
    sendingRef.current = true;
    const localRef = optimisticSequence.current + 1;
    optimisticSequence.current = localRef;
    const pending: OptimisticCompanionMessage = {
      localRef,
      scopeRef,
      content: message,
      interactionRef: null,
      matchingProjectedMessagesAtSend: messages.filter((item) =>
        item.role === "user"
        && item.scope_ref === scopeRef
        && messageText(item) === message
      ).length,
      status: "sending",
    };
    setDraft("");
    setOptimisticMessages((current) => [...current, pending]);
    setSending(true);
    setError(null);
    try {
      const queued = await sendGuidanceConversation(
        message,
        scopeRef,
        questionContext && questionContext.lifecycle_revision !== null ? {
          kind: "question",
          quest_ref: questionContext.quest_ref,
          question_ref: questionContext.question_ref,
          content_ref: questionContext.content_ref,
          content_hash: questionContext.content_hash,
          lifecycle_revision: questionContext.lifecycle_revision,
        } : null,
        strength,
        null,
      );
      setOptimisticMessages((current) => current.map((item) =>
        item.localRef === localRef
          ? {
              ...item,
              interactionRef: typeof queued.interaction_ref === "string"
                ? queued.interaction_ref
                : null,
              status: "queued",
            }
          : item
      ));
      onChanged();
    } catch (caught) {
      setOptimisticMessages((current) => current.filter(
        (item) => item.localRef !== localRef,
      ));
      setDraft((current) => current || message);
      setError(reasonCode(caught));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  const sendDirect = async () => {
    if (!canSend || !scopeRef || sendingRef.current || directSubmitting || materials.busy || materials.pending) return;
    const rawText = draft.trim();
    const command = materials.materialCommand();
    if (!rawText && !command) return;
    const questRef = questIdentity(scopeRef);
    const semanticScope: GuidanceScope = directScopeKind === "question" && questionContext?.question_ref
      ? { kind: "question", quest_ref: questRef, question_ref: questionContext.question_ref }
      : { kind: "quest", quest_ref: questRef };
    setDirectSubmitting(true);
    setError(null);
    try {
      await submitDirectGuidance({
        scope_ref: scopeRef,
        text: rawText || command?.description || "补充研究材料",
        strength,
        semantic_scope: semanticScope,
        work_materials: command,
      });
      materials.clear();
      setDraft("");
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setDirectSubmitting(false);
    }
  };

  return (
    <aside
      className="lumen-companion"
      aria-label="研究助手"
      data-shell-region="companion"
      tabIndex={0}
    >
      <header className="lumen-companion-head">
        <span className="lumen-orb" aria-hidden="true"><MetaTrace variant="assistant" /></span>
        <div>
          <b>研究助手</b>
          {questionContext ? <small>当前问题 · {questionContext.title ?? "已选中"}</small> : null}
        </div>
        {!ready ? <code>暂不可用</code> : null}
        {onHide ? <button type="button" className="research-panel-hide" aria-label="隐藏研究助手" title="隐藏研究助手" aria-controls="research-companion" aria-expanded={true} onClick={onHide}>−</button> : null}
      </header>
      <CompanionSessionState companion={sessionSwitch.session} switching={sessionSwitch.switching} busy={sessionSwitch.busy} />
      {ready && scopeRef && <CompanionFiles key={scopeRef} scopeRef={scopeRef} refreshKey={`${companion.native_session_generation}:${companion.messages.filter(message => message.role === "assistant" && message.status === "completed").map(message => message.message_ref).join(":")}`} />}
      <div ref={chatRef} className="lumen-chat" aria-live="polite">
        {questionContext ? (
          <article
            className="lumen-message lumen-question-context"
            data-testid="companion-question-context"
          >
            <details className="assistant-fold">
              <summary className="assistant-fold-summary">
                <span className="assistant-fold-head">
                  <small>选中问题 · 只读上下文</small>
                  <b>{questionContext.title ?? questionContext.question_ref}</b>
                </span>
              </summary>
              <div className="assistant-fold-body">
                <p>{questionContext.objective ?? "这个问题暂时没有更多说明。"}</p>
              </div>
            </details>
          </article>
        ) : null}
        {attention ? (
          <article className="lumen-human-attention">
            <details className="assistant-fold">
              <summary className="assistant-fold-summary">
                <span className="assistant-fold-head">
                  <small>需要你 · {scopeLabel(attention)}</small>
                  <b>{requestCopy[attention.kind].list}需要你处理</b>
                </span>
                {attention.obligation ? <span className="assistant-fold-preview">{attention.obligation}</span> : null}
              </summary>
              <div className="assistant-fold-body">
                <p>{attention.obligation}</p>
                <button type="button" onClick={() => onOpenRequest(attention.request_ref)}>
                  查看请求
                </button>
              </div>
            </details>
          </article>
        ) : null}
        {hiddenMessageCount ? (
          <button
            className="lumen-chat-history"
            type="button"
            onClick={() => setVisibleMessageCount((current) => (
              current + COMPANION_MESSAGE_PAGE_SIZE
            ))}
          >
            显示更早的 {Math.min(hiddenMessageCount, COMPANION_MESSAGE_PAGE_SIZE)} 条消息
          </button>
        ) : null}
        {ready && visibleMessages.length ? visibleMessages.map((message, index) => {
          const pending = message.status === "queued"
            || message.status === "processing"
            || message.status === "running";
          if (message.role === "system") {
            const systemText = messageText(message);
            return (
              <article
                key={message.message_ref ?? `system-${index}`}
                className="lumen-message lumen-system-message"
                data-message-status={message.status}
              >
                <details className="assistant-fold">
                  <summary className="assistant-fold-summary">
                    <span className="assistant-fold-head">
                      <small>状态</small>
                    </span>
                    {systemText ? <span className="assistant-fold-preview">{systemText}</span> : null}
                  </summary>
                  <div className="assistant-fold-body">
                    <CompanionHumanMessage message={message} />
                  </div>
                </details>
              </article>
            );
          }
          return (
            <article
              key={message.message_ref ?? `${message.role}-${index}`}
              className={`lumen-message ${message.role === "user" ? "me" : ""}`}
              data-message-status={message.status}
            >
              <small>
                {message.role === "user"
                  ? "你"
                  : "研究助手"}
              </small>
              {message.role === "assistant" ? (
                <CompanionReplyContent message={message} scopeRef={scopeRef} onChanged={onChanged} />
              ) : <CompanionHumanMessage message={message} />}
              {pending && message.role !== "assistant" ? (
                <span className="lumen-message-state" role="status">
                  {message.role === "user" ? "消息正在发送…" : "Codex 正在思考…"}
                </span>
              ) : null}
            </article>
          );
        }) : !visibleOptimisticMessages.length ? (
          <article className="lumen-message">
            <small>{fallbackCompanionCopy[state].label}</small>
            {fallbackCompanionCopy[state].message}
          </article>
        ) : null}
        {visibleOptimisticMessages.map((message) => (
          <article
            key={`optimistic-${message.localRef}`}
            className="lumen-message me"
            data-message-status={message.status}
          >
            <small>你</small>
            {message.content}
            <span className="lumen-message-state">
              {message.status === "sending" ? "消息正在发送…" : "消息已发送"}
            </span>
          </article>
        ))}
        {unprojectedReplies.map((message) => (
          <article
            key={`reply-${message.localRef}`}
            className="lumen-message lumen-companion-thinking"
            data-message-status="processing"
          >
            <small>研究助手</small>
            <PendingCompanionReply message={message} onChanged={onChanged} />
          </article>
        ))}
        {ready ? pendingProposals.map((proposal, index) => (
          <AgentProposalCard
            key={proposal.proposal_ref ?? `proposal-${index}`}
            proposal={proposal}
            onChanged={onChanged}
          />
        )) : null}
        {ready ? pendingCommands.map((command) => (
          <HumanCommandCard
            key={command.intent_id}
            command={command}
            authorization={commandAuthorization(command)}
            onChanged={onChanged}
            onResolved={() => setOperationHistoryOpen(true)}
          />
        )) : null}
        {ready ? activeConstraints.map((constraint, index) => (
          <SoftConstraintCard
            key={constraint.constraint_ref ?? `constraint-${index}`}
            constraint={constraint}
            onChanged={onChanged}
            alignment={goalAlignment.find((item) =>
              item.guide_ref.constraint_ref === constraint.constraint_ref
              && item.guide_ref.revision === constraint.revision
              && (!constraint.guidance_hash
                || item.guide_ref.guidance_hash === constraint.guidance_hash)
            ) ?? null}
          />
        )) : null}
        {ready ? broadResearchAuthorizations.map((authorization) => (
          <BroadResearchAuthorizationCard
            key={authorization.authorization_ref}
            authorization={authorization}
            onChanged={onChanged}
          />
        )) : null}
        {ready && (resolvedProposals.length + withdrawnConstraints.length > 0) ? (
          <details className="assistant-operation-history" open={guidanceHistoryOpen}
            onToggle={event => setGuidanceHistoryOpen(event.currentTarget.open)}>
            <summary><span>历史建议与已撤回指导</span><span>{resolvedProposals.length + withdrawnConstraints.length}</span></summary>
            <div>
              {resolvedProposals.map((proposal, index) => (
                <AgentProposalCard
                  key={proposal.proposal_ref ?? `resolved-proposal-${index}`}
                  proposal={proposal}
                  onChanged={onChanged}
                />
              ))}
              {withdrawnConstraints.map((constraint, index) => (
                <SoftConstraintCard
                  key={constraint.constraint_ref ?? `withdrawn-constraint-${index}`}
                  constraint={constraint}
                  onChanged={onChanged}
                  alignment={goalAlignment.find((item) =>
                    item.guide_ref.constraint_ref === constraint.constraint_ref
                    && item.guide_ref.revision === constraint.revision
                    && (!constraint.guidance_hash
                      || item.guide_ref.guidance_hash === constraint.guidance_hash)
                  ) ?? null}
                />
              ))}
            </div>
          </details>
        ) : null}
        {ready && completedCommands.length ? <details className="assistant-operation-history" open={operationHistoryOpen}
          onToggle={event => setOperationHistoryOpen(event.currentTarget.open)}>
          <summary><span>已处理操作</span><span>{completedCommands.length}</span></summary>
          <div>{completedCommands.map(command => <HumanCommandCard key={command.intent_id} command={command}
            authorization={commandAuthorization(command)} onChanged={onChanged} />)}</div>
        </details> : null}
        {ready && researchControl?.status === "ready" && researchControl.foreground ? (
          <ResearchControlComposer
            control={researchControl}
            questions={questions}
            scopeRef={scopeRef}
            onChanged={onChanged}
          />
        ) : null}
        {!ready ? (
          <article className="lumen-proposal">
            <small>研究助手</small>
            <b>{companion ? "对话暂不可用" : "正在读取研究上下文"}</b>
            <p>{companion ? "请稍后刷新研究状态；现有研究记录会保留。" : "上下文载入后即可发送消息，也可以先查看阶段会话与工作记录。"}</p>
          </article>
        ) : null}
      </div>
      <form className="lumen-compose" onSubmit={(event) => void submit(event)}>
        <details className="guidance-options">
          <summary>指导与材料</summary>
          <label>作用范围
            <select
              aria-label="作用范围"
              value={directScopeKind === "question" && questionContext ? "question" : "quest"}
              disabled={!canSend || sending || directSubmitting}
              onChange={(event) => setDirectScopeKind(event.target.value as "quest" | "question")}
            >
              <option value="quest">整个研究项目</option>
              {questionContext ? <option value="question">当前研究问题</option> : null}
            </select>
          </label>
          <GuidanceStrengthSelect value={strength} onChange={value => updateComposer({ strength: value })} disabled={!canSend || sending || directSubmitting} />
          <WorkMaterialFields draft={materials} disabled={!canSend || sending || directSubmitting} allowUpload multiSelect showReceipts={false} />
          <button
            type="button"
            disabled={!canSend || sending || directSubmitting || materials.busy || !!materials.pending || (!draft.trim() && !materials.hasMaterials)}
            onClick={() => void sendDirect()}
          >
            {directSubmitting ? "正在发送…" : "确认并发送给研究"}
          </button>
        </details>
        <div className="lumen-compose-input">
          <textarea
            aria-label="给研究助手发消息"
            disabled={!canSend || sending || sessionSwitch.switching}
            rows={1}
            placeholder={canSend
              ? "询问进展，或交代需要做的事…"
              : ready
                ? "创建 Quest 后开始对话"
                : "研究助手尚未启用"}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={submitTextareaOnEnter}
          />
          <button
            type="submit"
            disabled={!canSend || sending || sessionSwitch.switching || !draft.trim()}
            aria-label="发送消息"
          >
            ↑
          </button>
        </div>
        {error ? <small role="alert">发送失败 · {error}</small> : null}
      </form>
    </aside>
  );
}

export function TelemetryAuthorizationCard({
  collaboration,
  onChanged,
}: {
  collaboration?: HumanCollaborationProjection;
  onChanged: () => void;
}) {
  const authorization = collaboration?.commands.authorizations
    .filter((item) =>
      item.scope_ref === "runtime:telemetry"
      && item.capability === "opentelemetry_export"
      && item.is_current !== false,
    )
    .reduce<HumanCapabilityAuthorization | null>(
      (latest, item) => !latest || item.created_at >= latest.created_at ? item : latest,
      null,
    ) ?? null;
  const requirementScope = isRecord(authorization?.requirement.scope)
    ? authorization.requirement.scope
    : null;
  const authorizedEndpoint = typeof requirementScope?.endpoint === "string"
    ? requirementScope.endpoint
    : "";
  const active = authorization?.decision === "granted"
    && authorization.effective_decision !== "revoked";
  const [endpoint, setEndpoint] = useState(authorizedEndpoint);
  const [pending, setPending] = useState(false);
  const [created, setCreated] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setEndpoint(authorizedEndpoint);
    setCreated(false);
  }, [authorization?.receipt_ref, authorizedEndpoint]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const exactEndpoint = (active ? authorizedEndpoint : endpoint).trim();
    if (pending || !exactEndpoint) return;
    setPending(true);
    setError(null);
    try {
      await createHumanCommand("runtime:telemetry", {
        command_kind: "capability_authorization",
        payload: {
          capability: "opentelemetry_export",
          decision: active ? "revoked" : "granted",
          scope: {
            schema_ref: "meta-research/opentelemetry-export-scope/v1",
            provider: "otlp_http",
            endpoint: exactEndpoint,
            credential_ref: null,
          },
        },
      });
      setCreated(true);
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };

  return (
    <article className="lumen-command lumen-telemetry-authorization">
      <small>LOCAL OBSERVABILITY · EXPLICIT OPT-IN</small>
      <b>OpenTelemetry export · {active ? "authorized" : "local-only"}</b>
      <p>本地 durable facts 始终保留；远端只接收脱敏 allow-list event。</p>
      <form onSubmit={(event) => void submit(event)}>
        <label>
          OTLP/HTTP endpoint
          <input
            aria-label="OpenTelemetry OTLP HTTP endpoint"
            type="url"
            required
            disabled={active || pending || created}
            placeholder="http://127.0.0.1:4318/v1/logs"
            value={active ? authorizedEndpoint : endpoint}
            onChange={(event) => setEndpoint(event.target.value)}
          />
        </label>
        <button
          type="submit"
          disabled={pending || created || !(active ? authorizedEndpoint : endpoint).trim()}
        >
          {created
            ? "Command Draft 已建立"
            : active
              ? "建立 revoke Command Draft"
              : "建立 opt-in Command Draft"}
        </button>
      </form>
      <span>草案仍须经过 current Impact Preview、human confirmation 与独立 authorization。</span>
      {error ? <small role="alert">{error}</small> : null}
    </article>
  );
}

const researchControlLabels: Record<ResearchControlAction, string> = {
  pause: "暂停当前 Quest",
  resume: "恢复当前 Quest",
  normal_switch: "安全切换",
  forced_switch: "强制切换",
  cancel: "取消本轮研究",
  abandon: "放弃本轮研究",
  prune: "剪裁 Question",
  restore: "恢复 Question",
};

type ForegroundResearchControlShortcutProps = {
  control?: ResearchControlProjection;
  commands?: readonly HumanCommand[];
  disabled?: boolean;
  onChanged: () => void;
};

const researchControlRepreviewErrors = new Set([
  "research_control_repreview_required",
  "foreground_control_repreview_required",
  "runtime_control_repreview_required",
  "runtime_control_reservation_stale",
  "command_preview_stale",
  "command_draft_stale",
  "command_preview_current_required",
]);

function foregroundControlIdentity(
  foreground: NonNullable<ResearchControlProjection["foreground"]> | null,
): string | null {
  return foreground
    ? [
        foreground.quest_ref,
        foreground.cycle_ref,
        foreground.question_ref,
        foreground.epoch,
      ].join(":")
    : null;
}

function commandControlAction(
  command: HumanCommand | null,
): Extract<ResearchControlAction, "pause" | "resume"> | null {
  if (command?.draft.command_kind !== "research_control") return null;
  const action = command.draft.payload.action;
  return action === "pause" || action === "resume" ? action : null;
}

function commandMatchesForeground(
  command: HumanCommand,
  foreground: NonNullable<ResearchControlProjection["foreground"]>,
  action: Extract<ResearchControlAction, "pause" | "resume">,
): boolean {
  if (
    command.executed
    || !command.confirmation_receipt
    || command.draft.command_kind !== "research_control"
    || command.draft.payload.action !== action
  ) return false;
  const target = command.draft.payload.target;
  return target.target_scope === "cycle"
    && target.quest_ref === foreground.quest_ref
    && target.cycle_ref === foreground.cycle_ref
    && target.question_ref === foreground.question_ref
    && target.epoch === foreground.epoch;
}

export function ForegroundResearchControlShortcut({
  control,
  commands = [],
  disabled = false,
  onChanged,
}: ForegroundResearchControlShortcutProps) {
  const foreground = control?.status === "ready" ? control.foreground : null;
  const action: Extract<ResearchControlAction, "pause" | "resume"> | null =
    foreground?.status === "active"
      ? "pause"
      : foreground?.status === "suspended"
        ? "resume"
        : null;
  const [command, setCommand] = useState<HumanCommand | null>(null);
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState<"preview" | "execute" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [previewInvalidated, setPreviewInvalidated] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const dismissedCommandRefs = useRef(new Set<string>());
  const foregroundIdentity = foregroundControlIdentity(foreground);
  const foregroundIdentityRef = useRef(foregroundIdentity);
  foregroundIdentityRef.current = foregroundIdentity;

  const commandAction = commandControlAction(command);
  const exactCommandTarget = Boolean(
    command
    && commandAction
    && foreground
    && command.draft.command_kind === "research_control"
    && command.draft.payload.target.target_scope === "cycle"
    && command.draft.payload.target.quest_ref === foreground.quest_ref
    && command.draft.payload.target.cycle_ref === foreground.cycle_ref
    && command.draft.payload.target.question_ref === foreground.question_ref
    && command.draft.payload.target.epoch === foreground.epoch,
  );
  const confirmedExecutionPending = Boolean(
    commandAction && command?.confirmation_receipt && !command.executed && exactCommandTarget,
  );
  const commandApplied = Boolean(
    commandAction
    && exactCommandTarget
    && foreground
    && (commandAction === "pause"
      ? foreground.status === "suspended"
      : foreground.status === "active"),
  );
  const executionAwaitingProjection = Boolean(
    commandAction && command?.executed && exactCommandTarget && !commandApplied,
  );
  const projectedConfirmedCommand = foreground && action
    ? commands.find((item) =>
        !dismissedCommandRefs.current.has(item.intent_id)
        && commandMatchesForeground(item, foreground, action)
      ) ?? null
    : null;

  useEffect(() => {
    if (!projectedConfirmedCommand) return;
    if (command && (
      command.intent_id !== projectedConfirmedCommand.intent_id
      || command.confirmation_receipt
    )) return;
    setCommand(projectedConfirmedCommand);
    setError(null);
    setPreviewInvalidated(false);
  }, [command, projectedConfirmedCommand]);

  useEffect(() => {
    if (!commandAction || !foreground) return;
    if (exactCommandTarget && !commandApplied) return;
    setCommand(null);
    setOpen(false);
    setError(null);
    setPreviewInvalidated(false);
  }, [commandAction, commandApplied, exactCommandTarget, foregroundIdentity]);

  if (!foreground || !action || !control?.actions.includes(action)) return null;

  const assertCurrentForeground = (expectedIdentity: string | null) => {
    if (!expectedIdentity || foregroundIdentityRef.current !== expectedIdentity) {
      throw new ProductError("foreground_control_changed");
    }
  };

  const close = () => {
    if (pending) return;
    setOpen(false);
    setError(null);
    if (!command?.confirmation_receipt) {
      setCommand(null);
      setPreviewInvalidated(false);
    }
    requestAnimationFrame(() => buttonRef.current?.focus({ preventScroll: true }));
  };

  const preview = async () => {
    if (pending || executionAwaitingProjection) return;
    if (confirmedExecutionPending) {
      setOpen(true);
      return;
    }
    const expectedIdentity = foregroundIdentity;
    setPending("preview");
    setError(null);
    let current: HumanCommand | null = null;
    try {
      current = await createHumanCommand(`quest:${foreground.quest_ref}`, {
        command_kind: "research_control",
        payload: {
          action,
          target: {
            quest_ref: foreground.quest_ref,
            cycle_ref: foreground.cycle_ref,
            question_ref: foreground.question_ref,
            epoch: foreground.epoch,
            target_scope: "cycle",
          },
          reason: "operator_requested",
        },
      });
      assertCurrentForeground(expectedIdentity);
      setCommand(current);
      setPreviewInvalidated(false);
      setOpen(true);
      current = await previewHumanCommand(current);
      assertCurrentForeground(expectedIdentity);
      setCommand(current);
      setPreviewInvalidated(false);
      onChanged();
    } catch (caught) {
      const code = reasonCode(caught);
      if (code === "foreground_control_changed") {
        setCommand(null);
        setOpen(false);
      } else {
        setCommand(current);
        setOpen(Boolean(current));
      }
      setError(code);
      if (current) onChanged();
    } finally {
      setPending(null);
    }
  };

  const retryPreview = async () => {
    if (!command || pending || command.confirmation_receipt) return;
    const expectedIdentity = foregroundIdentity;
    setPending("preview");
    setError(null);
    try {
      const previewed = await previewHumanCommand(command);
      assertCurrentForeground(expectedIdentity);
      setCommand(previewed);
      setPreviewInvalidated(false);
      onChanged();
    } catch (caught) {
      const code = reasonCode(caught);
      if (code === "foreground_control_changed") {
        setCommand(null);
        setOpen(false);
      }
      setError(code);
      onChanged();
    } finally {
      setPending(null);
    }
  };

  const confirmAndExecute = async () => {
    if (!command || pending) return;
    const expectedIdentity = foregroundIdentity;
    setPending("execute");
    setError(null);
    let executable = command;
    try {
      assertCurrentForeground(expectedIdentity);
      if (!executable.confirmation_receipt) {
        if (
          previewInvalidated
          || executable.impact_preview?.status !== "current"
          || executable.impact_preview.draft_revision !== executable.draft_revision
          || executable.impact_preview.draft_hash !== executable.draft_hash
        ) {
          throw new ProductError("command_preview_current_required");
        }
        executable = await confirmHumanCommand(executable);
        assertCurrentForeground(expectedIdentity);
        setCommand(executable);
        onChanged();
      }
      const executed = await executeHumanCommand(executable);
      setCommand(executed);
      setOpen(false);
      setError(null);
      onChanged();
      requestAnimationFrame(() => buttonRef.current?.focus({ preventScroll: true }));
    } catch (caught) {
      const code = reasonCode(caught);
      // A successful confirmation is durable even when execution times out.
      // Retain that exact command so the user retries execution without
      // rebuilding a draft or issuing a second confirmation.
      setCommand(executable);
      setError(code);
      if (researchControlRepreviewErrors.has(code)) {
        setPreviewInvalidated(true);
      }
      onChanged();
    } finally {
      setPending(null);
    }
  };

  const resetForFreshPreview = () => {
    if (pending) return;
    if (command) dismissedCommandRefs.current.add(command.intent_id);
    setCommand(null);
    setOpen(false);
    setError(null);
    setPreviewInvalidated(false);
    onChanged();
    requestAnimationFrame(() => buttonRef.current?.focus({ preventScroll: true }));
  };

  const effectiveAction = confirmedExecutionPending || executionAwaitingProjection
    ? commandAction
    : action;
  const actionLabel = effectiveAction === "resume" ? "继续研究" : "暂停研究";
  const busyLabel = pending === "preview"
    ? "正在核对…"
    : pending === "execute"
      ? effectiveAction === "pause" ? "正在暂停…" : "正在继续…"
      : executionAwaitingProjection
        ? "正在同步状态…"
      : confirmedExecutionPending
        ? effectiveAction === "pause" ? "完成暂停" : "完成继续"
        : actionLabel;
  const unavailable = disabled
    || pending !== null
    || executionAwaitingProjection
    || Boolean(foreground.pending_operation_ref && !confirmedExecutionPending);

  return (
    <div className="lumen-research-power">
      <button
        ref={buttonRef}
        type="button"
        data-action={effectiveAction}
        disabled={unavailable}
        aria-label={busyLabel}
        title={`${actionLabel}本轮研究；当前界面与 Web 服务保持在线`}
        onClick={() => void preview()}
      >
        <span aria-hidden="true">{effectiveAction === "resume" ? "▶" : "Ⅱ"}</span>
        <b>{busyLabel}</b>
      </button>
      {error && !open ? (
        <small className="lumen-research-power-error" role="alert">
          控制未完成 · {error}
        </small>
      ) : null}
      {open && command && commandAction ? (
        <ForegroundResearchControlDialog
          command={command}
          action={commandAction}
          pending={pending}
          error={error}
          previewInvalidated={previewInvalidated}
          onClose={close}
          onRetryPreview={() => void retryPreview()}
          onConfirm={() => void confirmAndExecute()}
          onReset={resetForFreshPreview}
        />
      ) : null}
    </div>
  );
}

function ForegroundResearchControlDialog({
  command,
  action,
  pending,
  error,
  previewInvalidated,
  onClose,
  onRetryPreview,
  onConfirm,
  onReset,
}: {
  command: HumanCommand;
  action: Extract<ResearchControlAction, "pause" | "resume">;
  pending: "preview" | "execute" | null;
  error: string | null;
  previewInvalidated: boolean;
  onClose: () => void;
  onRetryPreview: () => void;
  onConfirm: () => void;
  onReset: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const preview = command.impact_preview;
  const currentPreview = preview?.status === "current"
    && preview.draft_revision === command.draft_revision
    && preview.draft_hash === command.draft_hash
    && !previewInvalidated
    ? preview
    : null;
  const confirmed = Boolean(command.confirmation_receipt);
  const visiblePreview = confirmed ? preview : currentPreview;
  const executionRequiresFreshPreview = Boolean(
    confirmed && (previewInvalidated
      || Boolean(error && researchControlRepreviewErrors.has(error))),
  );
  const verb = action === "pause" ? "暂停" : "继续";

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    dialog.showModal();
    requestAnimationFrame(() => closeRef.current?.focus({ preventScroll: true }));
    return () => dialog.close();
  }, []);

  return (
    <dialog
      ref={dialogRef}
      className="lumen-research-power-dialog"
      aria-labelledby="research-power-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section>
        <header>
          <div>
            <small>OWNER IMPACT PREVIEW</small>
            <h2 id="research-power-title">{verb}当前研究？</h2>
            <p>
              {action === "pause"
                ? "系统会等待当前步骤到达可以暂停的位置。暂停后仍可查看页面。"
                : "系统会从已记录的安全边界继续本轮研究。"}
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            aria-label="关闭研究控制确认"
            disabled={pending !== null}
            onClick={onClose}
          >
            ×
          </button>
        </header>
        <div className="lumen-research-power-preview">
          <p className="lumen-research-power-scope">
            Quest {command.draft.command_kind === "research_control"
              ? command.draft.payload.target.quest_ref
              : "unknown"}
            {command.draft.command_kind === "research_control"
              ? ` · 研究轮次 ${command.draft.payload.target.cycle_ref} · Epoch ${command.draft.payload.target.epoch}`
              : ""}
          </p>
          {visiblePreview ? visiblePreview.owner_previews.map((owner) => (
            <article key={owner.digest}>
              <small>{owner.source_owner}</small>
              <code>{JSON.stringify(owner.target_assertion)}</code>
              <ResearchControlPreviewList label="会发生" items={owner.will_happen} />
              <ResearchControlPreviewList label="不会发生" items={owner.will_not_happen} />
              <ResearchControlPreviewList
                label="风险 / 陈旧条件"
                items={[...owner.risks, ...owner.stale_conditions]}
              />
            </article>
          )) : (
            <p className="lumen-research-power-loading" role="status">
              {pending === "preview" ? "正在生成精确影响预览…" : "影响预览尚未生成。"}
            </p>
          )}
          {error ? (
            <p className="lumen-research-power-dialog-error" role="alert">
              {confirmed
                ? executionRequiresFreshPreview
                  ? `当前控制绑定已变化，原确认不会继续执行 · ${error}`
                  : `Human Confirmation 已记录，执行尚未完成 · ${error}`
                : `控制尚未确认，也不会执行 · ${error}`}
            </p>
          ) : null}
        </div>
        <footer>
          <button type="button" disabled={pending !== null} onClick={onClose}>暂不操作</button>
          {executionRequiresFreshPreview ? (
            <button type="button" disabled={pending !== null} onClick={onReset}>
              重新读取当前状态
            </button>
          ) : !currentPreview && !confirmed ? (
            <button type="button" disabled={pending !== null} onClick={onRetryPreview}>
              {pending === "preview" ? "正在生成预览…" : "重新生成预览"}
            </button>
          ) : (
            <button
              type="button"
              disabled={pending !== null || (!confirmed && !currentPreview)}
              onClick={onConfirm}
            >
              {pending === "execute"
                ? action === "pause" ? "正在等待安全边界…" : "正在继续…"
                : confirmed
                  ? `重试执行${verb}`
                  : `确认并${verb}研究`}
            </button>
          )}
        </footer>
      </section>
    </dialog>
  );
}

function ResearchControlPreviewList({
  label,
  items,
}: {
  label: string;
  items: readonly string[];
}) {
  return (
    <div>
      <b>{label}</b>
      {items.length ? <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul> : <p>无</p>}
    </div>
  );
}

const questionTargetActions = new Set<ResearchControlAction>([
  "normal_switch",
  "forced_switch",
  "prune",
  "restore",
]);

type ResearchControlTargetScope = "cycle" | "stage" | "run";

const scopedControlActions = new Set<ResearchControlAction>([
  "pause",
  "resume",
  "cancel",
]);

function ResearchControlComposer({
  control,
  questions,
  scopeRef,
  onChanged,
}: {
  control: ResearchControlProjection;
  questions: readonly QuestionTreeItem[];
  scopeRef: string | null;
  onChanged: () => void;
}) {
  const foreground = control.foreground!;
  const initialAction: ResearchControlAction = foreground.status === "suspended"
    ? "resume"
    : "pause";
  const [action, setAction] = useState<ResearchControlAction>(initialAction);
  const [targetScope, setTargetScope] = useState<ResearchControlTargetScope>("cycle");
  const [targetQuestionRef, setTargetQuestionRef] = useState(
    questions.find((item) => item.question_ref !== foreground.question_ref
      && item.lifecycle_status === "active")?.question_ref
      ?? foreground.question_ref,
  );
  const [runRef, setRunRef] = useState(control.managed_runs.find((item) =>
    !["completed", "terminated"].includes(item.status))?.run_ref ?? "");
  const [pruneRecordRef, setPruneRecordRef] = useState(
    control.recovery_records[0]?.prune_record_ref ?? "",
  );
  const [reason, setReason] = useState("operator_requested");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const availableActions = control.actions.length
    ? control.actions
    : (Object.keys(researchControlLabels) as ResearchControlAction[]);
  const activeQuestions = questions.filter((item) => item.lifecycle_status === "active");
  const selectableQuestions = action === "normal_switch" || action === "forced_switch"
    ? activeQuestions.filter((item) => item.question_ref !== foreground.question_ref)
    : activeQuestions;
  const managedRuns = control.managed_runs.filter((item) =>
    !["completed", "terminated"].includes(item.status));
  const selectedPruneRecord = control.recovery_records.find((item) =>
    item.prune_record_ref === pruneRecordRef) ?? null;
  const effectiveScope = scopedControlActions.has(action) ? targetScope : "cycle";
  const missingTarget = effectiveScope === "run" && !runRef
    || action === "restore" && !selectedPruneRecord
    || questionTargetActions.has(action)
      && action !== "restore"
      && !selectableQuestions.some((item) => item.question_ref === targetQuestionRef);

  useEffect(() => {
    if (!scopedControlActions.has(action)) setTargetScope("cycle");
    if (action === "restore" && !selectedPruneRecord) {
      setPruneRecordRef(control.recovery_records[0]?.prune_record_ref ?? "");
    }
    if (questionTargetActions.has(action)
      && action !== "restore"
      && !selectableQuestions.some((item) => item.question_ref === targetQuestionRef)) {
      setTargetQuestionRef(selectableQuestions[0]?.question_ref ?? "");
    }
    if (effectiveScope === "run" && !managedRuns.some((item) => item.run_ref === runRef)) {
      setRunRef(managedRuns[0]?.run_ref ?? "");
    }
  }, [action, control.recovery_records, effectiveScope, managedRuns,
    runRef, selectableQuestions, selectedPruneRecord, targetQuestionRef]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (pending || !scopeRef || !reason.trim() || missingTarget) return;
    setPending(true);
    setError(null);
    try {
      const target = {
        quest_ref: foreground.quest_ref,
        cycle_ref: foreground.cycle_ref,
        question_ref: foreground.question_ref,
        epoch: foreground.epoch,
        target_scope: effectiveScope,
        ...(effectiveScope === "run" ? { run_ref: runRef } : {}),
        ...(action === "restore" && selectedPruneRecord
          ? {
            target_question_ref: selectedPruneRecord.root_question_ref,
            prune_record_ref: selectedPruneRecord.prune_record_ref,
          }
          : questionTargetActions.has(action)
          ? { target_question_ref: targetQuestionRef }
          : {}),
      };
      await createHumanCommand(`quest:${foreground.quest_ref}`, {
        command_kind: "research_control",
        payload: { action, target, reason: reason.trim() },
      });
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  return (
    <section className="lumen-research-control" aria-label="研究控制">
      <details>
        <summary>
          <span>研究控制</span>
        </summary>
        <div className="lumen-research-control-body">
          <small>查看影响后再确认执行</small>
          <b>{researchControlLabels[action]}</b>
          <p>
            Epoch {foreground.epoch} · {foreground.stage} · {foreground.status}
            {control.managed_runs.length
              ? ` · ${control.managed_runs.length} managed Run`
              : " · 当前无在途 Run"}
          </p>
          <form onSubmit={(event) => void submit(event)}>
            <label>
              控制动作
              <select
                aria-label="控制动作"
                value={action}
                onChange={(event) => setAction(event.target.value as ResearchControlAction)}
              >
                {availableActions.map((item) => (
                  <option value={item} key={item}>{researchControlLabels[item]}</option>
                ))}
              </select>
            </label>
            {scopedControlActions.has(action) ? (
              <label>
                控制范围
                <select
                  aria-label="控制范围"
                  value={targetScope}
                  onChange={(event) => setTargetScope(
                    event.target.value as ResearchControlTargetScope,
                  )}
                >
                  <option value="cycle">本轮研究</option>
                  <option value="stage">当前 Stage</option>
                  <option value="run">一个 managed Run</option>
                </select>
              </label>
            ) : null}
            {effectiveScope === "run" ? (
              <label>
                Managed Run
                <select
                  aria-label="Managed Run"
                  value={runRef}
                  onChange={(event) => setRunRef(event.target.value)}
                >
                  {managedRuns.map((item) => (
                    <option value={item.run_ref} key={item.run_ref}>
                      {item.run_kind} · {item.status} · {item.run_ref}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {questionTargetActions.has(action) && action !== "restore" ? (
              <label>
                目标 Question
                <select
                  aria-label="目标 Question"
                  value={targetQuestionRef}
                  onChange={(event) => setTargetQuestionRef(event.target.value)}
                >
                  {selectableQuestions.map((item) => (
                    <option value={item.question_ref} key={item.question_ref}>
                      {item.title ?? item.question_ref}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {action === "restore" ? (
              <label>
                恢复记录
                <select
                  aria-label="恢复记录"
                  value={pruneRecordRef}
                  onChange={(event) => setPruneRecordRef(event.target.value)}
                >
                  {control.recovery_records.map((item) => (
                    <option value={item.prune_record_ref} key={item.prune_record_ref}>
                      {item.root_question_ref} · {item.affected_question_count} Questions
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label>
              操作理由
              <input
                aria-label="操作理由"
                value={reason}
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
            <button type="submit" disabled={pending || !reason.trim() || missingTarget}>
              查看操作草案
            </button>
          </form>
          <span>不会直接写 Owner；先生成精确草案，再检查 Impact Preview。</span>
          {action === "restore" && !selectedPruneRecord ? (
            <em role="status">没有可恢复的 PruneRecord。</em>
          ) : null}
          {error ? <em role="status">草案失败 · {error}</em> : null}
        </div>
      </details>
    </section>
  );
}

function BroadResearchAuthorizationCard({
  authorization,
  onChanged,
}: {
  authorization: HumanCapabilityAuthorization;
  onChanged: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [created, setCreated] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const questRef = authorization.quest_ref
    ?? questIdentity(authorization.scope_ref);
  const createRevokeDraft = async () => {
    if (pending || created) return;
    setPending(true);
    setError(null);
    try {
      await createHumanCommand(authorization.scope_ref, {
        command_kind: "capability_authorization",
        payload: {
          capability: "broad_research",
          decision: "revoked",
          scope: {
            quest_ref: questRef,
          },
        },
      });
      setCreated(true);
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  return (
    <article className="lumen-command lumen-broad-authorization">
      <details className="assistant-fold">
        <summary className="assistant-fold-summary">
          <span className="assistant-fold-head">
            <small>当前研究授权</small>
            <b>常规、可撤销的本地研究已授权</b>
          </span>
        </summary>
        <div className="assistant-fold-body">
          <p>如需撤销，先查看影响并确认后才会生效。</p>
          <details>
            <summary>查看授权详情</summary>
            <dl>
              <div><dt>研究任务</dt><dd>{questRef}</dd></div>
              <div><dt>授权凭证</dt><dd>{authorization.receipt_ref}</dd></div>
            </dl>
          </details>
          <button type="button" disabled={pending || created} onClick={() => void createRevokeDraft()}>
            {created ? "撤销草案已建立，请审阅" : pending ? "正在准备撤销草案…" : "申请撤销授权"}
          </button>
          {error ? <small role="alert">{error}</small> : null}
        </div>
      </details>
    </article>
  );
}

function HumanCommandCard({
  command,
  authorization: projectedAuthorization,
  onChanged,
  onResolved,
}: {
  command: HumanCommand;
  authorization?: HumanCapabilityAuthorization | null;
  onChanged: () => void;
  onResolved?: () => void;
}) {
  const capabilityCommand = command.draft.command_kind === "capability_authorization"
    ? command.draft
    : null;
  const controlCommand = command.draft.command_kind === "research_control"
    ? command.draft
    : null;
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reviewedPreviewRef, setReviewedPreviewRef] = useState<string | null>(null);
  const previewDetailsRef = useRef<HTMLDetailsElement | null>(null);
  const [recordedAuthorization, setRecordedAuthorization] = useState<HumanCapabilityAuthorization | null>(null);
  const [capabilityDraft, setCapabilityDraft] = useState(
    capabilityCommand?.payload.capability ?? "",
  );
  const [decisionDraft, setDecisionDraft] = useState<
    HumanCapabilityCommandDraft["payload"]["decision"]
  >(capabilityCommand?.payload.decision ?? "denied");
  const [scopeDraft, setScopeDraft] = useState(() => JSON.stringify(
    capabilityCommand?.payload.scope ?? {},
    null,
    2,
  ));

  useEffect(() => {
    if (command.draft.command_kind === "capability_authorization") {
      setCapabilityDraft(command.draft.payload.capability);
      setDecisionDraft(command.draft.payload.decision);
      setScopeDraft(JSON.stringify(command.draft.payload.scope, null, 2));
    }
    setReviewedPreviewRef(null);
  }, [command.draft, command.draft_hash, command.draft_revision]);

  const act = async (operation: () => Promise<HumanCommand>) => {
    setPending(true);
    setError(null);
    try {
      const updated = await operation();
      if (updated.executed || updated.control_execution) onResolved?.();
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  const preview = command.impact_preview;
  const currentPreview = preview?.status === "current"
    && preview.draft_revision === command.draft_revision
    && preview.draft_hash === command.draft_hash;
  useEffect(() => {
    if (currentPreview && preview && previewDetailsRef.current?.open) {
      setReviewedPreviewRef(preview.preview_ref);
    }
  }, [currentPreview, preview]);
  const authorization = capabilityCommand
    ? projectedAuthorization ?? recordedAuthorization
    : null;
  const resolved = command.executed || Boolean(command.control_execution) || command.status === "cancelled" || Boolean(authorization);
  const authorize = async () => {
    setPending(true);
    setError(null);
    try {
      const recorded = await authorizeHumanCommand(command);
      setRecordedAuthorization(recorded);
      onResolved?.();
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  const revise = async (event: FormEvent) => {
    event.preventDefault();
    if (!capabilityCommand) {
      setError("capability_authorization_command_required");
      return;
    }
    let scope: unknown;
    try {
      scope = JSON.parse(scopeDraft);
    } catch {
      setError("command_scope_json_object_required");
      return;
    }
    if (!isRecord(scope) || !capabilityDraft.trim()) {
      setError("command_scope_json_object_required");
      return;
    }
    await act(() => reviseHumanCommand(command, {
      command_kind: "capability_authorization",
      payload: {
        capability: capabilityDraft.trim(),
        decision: decisionDraft,
        scope,
      },
    }));
  };
  const statusText = authorization ? "权限操作已记录" : command.executed ? "已执行" : command.status === "cancelled" ? "已取消" : command.confirmation_receipt ? "已确认 · 待执行" : "待确认 · 尚未执行";
  const titleText = controlCommand
    ? researchControlLabels[controlCommand.payload.action]
    : capabilityCommand
      ? `${{ granted: "授予权限", denied: "拒绝权限", revoked: "撤销权限" }[capabilityCommand.payload.decision]} · ${capabilityCommand.payload.capability}`
      : "操作草案";
  const scopeSummary = controlCommand
    ? `作用范围 · ${controlCommand.payload.target.target_question_ref ? "所选问题" : controlCommand.payload.target.target_scope === "run" ? "所选执行" : controlCommand.payload.target.target_scope === "stage" ? "所选阶段" : "所选轮次"}`
    : null;
  return (
    <article className="lumen-command" data-command-status={command.status} data-command-resolved={resolved} data-command-ref={command.intent_id}>
      <details className="assistant-fold">
        <summary className="assistant-fold-summary">
          <span className="assistant-fold-head">
            <small>{statusText}</small>
            <b>{titleText}</b>
          </span>
          {scopeSummary ? <span className="assistant-fold-preview">{scopeSummary}</span> : null}
        </summary>
        <div className="assistant-fold-body">
          {scopeSummary ? <p>{scopeSummary}</p> : null}
          <details ref={previewDetailsRef} onToggle={(event) => {
            if (event.currentTarget.open && currentPreview && preview) {
              setReviewedPreviewRef(preview.preview_ref);
            }
          }}>
            <summary>查看操作与影响</summary>
            {controlCommand ? <p>{controlCommand.payload.reason}</p> : null}
            <details className="lumen-command-identity"><summary>技术详情</summary>
              <pre>{JSON.stringify(command.draft, null, 2)}</pre>
              {command.source_proposal_ref ? <p>来源 · {command.source_proposal_ref}</p> : null}
            <dl>
              <Detail label="Intent" value={command.intent_id} />
              <Detail label="Current draft" value={`r${command.draft_revision} · ${command.draft_hash}`} />
              <Detail label="Executed" value={String(command.executed)} />
            </dl>
            </details>
            {preview ? (
              <div className="lumen-owner-previews">
                {preview.owner_previews.map((owner) => (
                  <section key={owner.digest}>
                    <details><summary>接收方与范围</summary><p>{owner.source_owner}</p><code>{stringify(owner.target_assertion)}</code></details>
                    <b>会发生</b><p>{owner.will_happen.join("；")}</p>
                    <b>不会发生</b><p>{owner.will_not_happen.join("；")}</p>
                    <b>风险 / 陈旧条件</b><p>{[...owner.risks, ...owner.stale_conditions].join("；")}</p>
                  </section>
                ))}
              </div>
            ) : null}
          </details>
          {!resolved && !command.confirmation_receipt && capabilityCommand ? (
            <details className="lumen-command-revision">
              <summary>修改操作草案</summary>
              <form onSubmit={(event) => void revise(event)}>
                <label>
                  Capability
                  <input
                    aria-label={`Command ${command.intent_id} capability`}
                    value={capabilityDraft}
                    onChange={(event) => setCapabilityDraft(event.target.value)}
                  />
                </label>
                <label>
                  Decision
                  <select
                    aria-label={`Command ${command.intent_id} decision`}
                    value={decisionDraft}
                    onChange={(event) => setDecisionDraft(
                      event.target.value as HumanCapabilityCommandDraft["payload"]["decision"],
                    )}
                  >
                    <option value="granted">granted</option>
                    <option value="denied">denied</option>
                    <option value="revoked">revoked</option>
                  </select>
                </label>
                <label>
                  Exact scope · JSON object
                  <textarea
                    aria-label={`Command ${command.intent_id} exact scope`}
                    value={scopeDraft}
                    onChange={(event) => setScopeDraft(event.target.value)}
                  />
                </label>
                <button type="submit" disabled={pending || !capabilityDraft.trim()}>
                  保存修订并使旧 Preview 失效
                </button>
              </form>
            </details>
          ) : null}
          {!resolved && !command.confirmation_receipt && !currentPreview ? (
            <button type="button" disabled={pending} onClick={() => void act(() => previewHumanCommand(command))}>
              查看操作影响
            </button>
          ) : null}
          {!resolved && !command.confirmation_receipt && currentPreview ? (
            <button
              type="button"
              disabled={pending || reviewedPreviewRef !== preview?.preview_ref}
              onClick={() => void act(() => confirmHumanCommand(command))}
            >
              {reviewedPreviewRef === preview?.preview_ref
                ? "确认当前草案与预览"
                : "请先查看操作与影响"}
            </button>
          ) : null}
          {command.confirmation_receipt && controlCommand && !resolved ? (
            <button
              type="button"
              disabled={pending}
              onClick={() => void act(() => executeHumanCommand(command))}
            >
              执行已确认控制
            </button>
          ) : null}
          {command.confirmation_receipt && capabilityCommand && !resolved ? (
            <button type="button" disabled={pending} onClick={() => void authorize()}>
              执行已确认的权限操作
            </button>
          ) : null}
          {command.confirmation_receipt || command.control_execution || authorization ? <details className="lumen-command-receipts">
            <summary>操作回执</summary>
            {command.confirmation_receipt ? <div className="lumen-confirmed">
              <b>已记录你的确认</b>
              <details><summary>确认回执</summary><code>{command.confirmation_receipt.receipt_ref}</code></details>
              <p>{controlCommand ? command.executed ? "操作已执行，回执已保存。" : "确认已记录，控制尚未执行。"
                : authorization ? "权限操作已记录，回执已保存。" : "尚未签发权限，请核对后执行。"}</p>
            </div> : null}
            {command.control_execution ? <div className="lumen-authorized lumen-control-executed">
              <b>执行结果 · {command.control_execution.status === "completed" ? "已完成" : command.control_execution.status}</b>
              <details><summary>执行回执</summary><code>{command.control_execution.receipt_ref}</code></details>
            </div> : null}
            {authorization ? <div className="lumen-authorized">
              <b>权限状态 · {{ granted: "已授予", denied: "已拒绝", revoked: "已撤销" }[authorization.decision]}</b>
              <details><summary>权限回执</summary><code>{authorization.receipt_ref}</code></details>
            </div> : null}
          </details> : null}
          {error ? <em role="status">控制失败 · {error}</em> : null}
        </div>
      </details>
    </article>
  );
}

const guidanceStrengthLabels: Record<GuidanceStrength, string> = {
  1: "供参考", 2: "有所倾向", 3: "优先考虑", 4: "强烈要求", 5: "按我设定",
};

function GuidanceStrengthSelect({ value, onChange, disabled, label = "指导力度" }: {
  value: GuidanceStrength; onChange: (value: GuidanceStrength) => void;
  disabled: boolean; label?: string;
}) {
  return (
    <label>{label}
      <select aria-label={label} value={value} disabled={disabled}
        onChange={(event) => onChange(Number(event.target.value) as GuidanceStrength)}>
        {([1, 2, 3, 4, 5] as const).map((strength) => (
          <option key={strength} value={strength}>{strength} · {guidanceStrengthLabels[strength]}</option>
        ))}
      </select>
    </label>
  );
}

function GuidanceDeliveryCard({ delivery }: { delivery: GuidanceDelivery }) {
  const treatment = delivery.treatment;
  const scopeFeedback = delivery as GuidanceDelivery & { background_only?: boolean; scope_confirmation?: string };
  const stateLabel = treatment ? "已处理" : delivery.read_at ? "已读" : "已保存 / 推送中";
  return (
    <li className="lumen-guidance-delivery">
      <b>{delivery.root_kind.toUpperCase()} · {stateLabel}</b>
      <p>状态：{stateLabel}{delivery.received_at && !delivery.read_at && !treatment ? "（等待读取）" : ""}</p>
      {scopeFeedback.background_only ? <p>这项工作仅将指导作为背景阅读，未在确认范围内应用。</p> : null}
      {scopeFeedback.scope_confirmation === "legacy_unconfirmed" ? <p>历史指导缺少范围确认记录。</p> : null}
      {!delivery.needs_treatment ? <p>本工作继续履行既有指导。</p> : null}
      {treatment ? (
        <dl>
          <dt>理解</dt><dd>{treatment.understanding}</dd>
          <dt>调整</dt><dd>{treatment.changes}</dd>
          <dt>继续工作</dt><dd>{treatment.continuing_work}</dd>
          <dt>理由</dt><dd>{treatment.reasons}</dd>
        </dl>
      ) : null}
      {treatment?.goal_update_pending ? <p>反馈当时：目标更新待对齐</p> : null}
      <details><summary>操作与回执</summary>
        <p>工作 · {delivery.run_ref}</p><p>操作 · {delivery.operation_ref}</p>
        {treatment ? <p>回执 · {treatment.receipt.receipt_ref}</p> : null}
      </details>
    </li>
  );
}

function SoftConstraintCard({
  constraint,
  onChanged,
  alignment,
}: {
  constraint: CompanionSoftConstraint;
  onChanged: () => void;
  alignment: GoalGuidanceAlignment | null;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const withdraw = async () => {
    setPending(true);
    setError(null);
    try {
      await withdrawSoftConstraint(constraint);
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  const text = constraint.text ?? constraint.content ?? documentText(constraint.guidance, "text") ?? "";
  const deliveryCount = constraint.deliveries?.length ?? 0;
  return (
    <article className={`lumen-constraint ${constraint.status}`}>
      <details className="assistant-fold">
        <summary className="assistant-fold-summary">
          <span className="assistant-fold-head">
            <small>人类指导 · {constraint.status === "active" ? "生效中" : "已撤回"}{deliveryCount ? ` · ${deliveryCount} 条回执` : ""}</small>
            <span className="assistant-fold-tag">力度 {constraint.strength ?? 3} · {guidanceStrengthLabels[constraint.strength ?? 3]}</span>
          </span>
          {text ? <span className="assistant-fold-preview">{text}</span> : null}
        </summary>
        <div className="assistant-fold-body">
          <p>{text}</p>
          {documentText(constraint.guidance, "assistant_understanding") ? <p>确认时的理解 · {documentText(constraint.guidance, "assistant_understanding")}</p> : null}
          {isRecord(constraint.guidance?.semantic_scope) ? <p>确认范围 · {Object.values(constraint.guidance.semantic_scope).join(" · ")}</p> : <p>历史指导 · 未记录范围确认</p>}
          <WorkMaterialReferences
            receipts={constraint.work_materials ?? []}
            onToggleVisibility={async (referenceRef, visible) => {
              await setWorkMaterialVisibility(referenceRef, visible);
              onChanged();
            }}
          />
          {alignment ? (
            alignment?.status === "aligned"
              ? <p>Quest 已在 {alignment.aligned_revision} 对齐；当前版本 {alignment.current_revision}。</p>
              : <p>Quest 全局目标更新待对齐。</p>
          ) : null}
          {constraint.deliveries?.length ? (
            <ul>{constraint.deliveries.map((delivery) => <GuidanceDeliveryCard key={delivery.delivery_ref} delivery={delivery} />)}</ul>
          ) : <p>已保存，待适用研究工作接续；尚无读取或处理回执。</p>}
          {constraint.source_proposal_ref ? (
            <code className="lumen-source-proposal">source · {constraint.source_proposal_ref}</code>
          ) : null}
          {constraint.status === "active" && constraint.constraint_ref && constraint.revision !== undefined ? (
            <button type="button" disabled={pending} onClick={() => void withdraw()}>撤回指导</button>
          ) : null}
          {error ? <em role="status">撤回失败 · {error}</em> : null}
        </div>
      </details>
    </article>
  );
}

function AgentProposalCard({
  proposal,
  onChanged,
}: {
  proposal: CompanionAgentProposal;
  onChanged: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [convertedTo, setConvertedTo] = useState<"soft_constraint" | "command_draft" | null>(null);
  const proposalKind = proposal.kind
    ?? documentText(proposal.proposal, "proposal_kind", "kind");
  const proposedCommand = commandDraftFromProposal(proposal.proposal);
  const createCommandDraft = async () => {
    if (!proposal.scope_ref || !proposal.proposal_ref || !proposal.proposal_hash || !proposedCommand) return;
    setPending(true);
    setError(null);
    try {
      await convertAgentProposalToCommandDraft(proposal);
      setConvertedTo("command_draft");
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };
  if (proposalKind !== "command_draft") return <GuidanceConfirmation proposal={proposal} onChanged={onChanged} />;
  const title = proposal.title ?? documentText(proposal.proposal, "title") ?? "Agent 建议";
  const summaryText = proposal.summary ?? proposal.content ?? documentText(proposal.proposal, "summary", "description", "text") ?? "";
  return (
    <article className="lumen-proposal">
      <details className="assistant-fold">
        <summary className="assistant-fold-summary">
          <span className="assistant-fold-head">
            <small>操作建议 · {convertedTo || proposal.status !== "proposed" ? "已建草案" : "尚未执行"}</small>
            <b>{title}</b>
          </span>
          {summaryText ? <span className="assistant-fold-preview">{summaryText}</span> : null}
        </summary>
        <div className="assistant-fold-body">
          {summaryText ? <p>{summaryText}</p> : null}
          {proposal.impact_preview ? <ImpactPreview preview={proposal.impact_preview} /> : null}
          {convertedTo ? (
            <span role="status">
              操作草案已建立，请查看并确认。
            </span>
          ) : null}
          {!convertedTo && proposal.status === "proposed" && proposalKind === "command_draft" && proposal.scope_ref && proposal.proposal_ref && proposal.proposal_hash && proposedCommand ? (
            <button type="button" disabled={pending} onClick={() => void createCommandDraft()}>
              审阅操作草案
            </button>
          ) : null}
          {proposal.status === "proposed" && !proposal.proposal_hash ? (
            <em role="status">当前 Proposal 缺少 exact hash，已停止转换。</em>
          ) : null}
          {error ? <em role="status">记录失败 · {error}</em> : null}
        </div>
      </details>
    </article>
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function commandDraftFromProposal(
  proposal?: Record<string, unknown>,
): HumanCommandDraft | null {
  const command = proposal?.command;
  if (!isRecord(command) || command.command_kind !== "capability_authorization") {
    return null;
  }
  const payload = command.payload;
  if (!isRecord(payload)
    || typeof payload.capability !== "string"
    || !["granted", "denied", "revoked"].includes(String(payload.decision))
    || !isRecord(payload.scope)) return null;
  return {
    command_kind: command.command_kind,
    payload: {
      capability: payload.capability,
      decision: payload.decision as HumanCapabilityCommandDraft["payload"]["decision"],
      scope: payload.scope,
    },
  };
}

function ImpactPreview({ preview }: { preview: HumanRequestImpactPreview }) {
  const row = (label: string, values?: string[]) => values?.length ? (
    <div><dt>{label}</dt><dd>{values.join("；")}</dd></div>
  ) : null;
  return (
    <details className="hc-impact-preview">
      <summary>查看影响说明</summary>
      <dl>
        {row("会改变", preview.will_change)}
        {row("不会改变", preview.will_not_change)}
        {row("风险", preview.risks)}
        {row("陈旧条件", preview.stale_conditions)}
      </dl>
    </details>
  );
}

export function HumanRequestSurface({
  open,
  blocking,
  selectedRef,
  collaboration,
  onSelect,
  onBeforeOpen,
  onClose,
  onChanged,
}: {
  open: boolean;
  blocking: boolean;
  selectedRef: string | null;
  collaboration?: HumanCollaborationProjection;
  onSelect: (requestRef: string | null) => void;
  onBeforeOpen: () => void;
  onClose: () => void;
  onChanged: () => void;
}) {
  const items = collaboration?.human_requests.items ?? [];
  const currentItems = items.filter((item) => item.status === "open");
  const requestedSelected = items.find(
    (item) => item.request_ref === selectedRef,
  ) ?? null;
  const selected = requestedSelected;
  const queuePosition = selected
    ? currentItems.findIndex((item) => item.request_ref === selected.request_ref) + 1
    : 0;
  const previousRequest = queuePosition > 1
    ? currentItems[queuePosition - 2] ?? null
    : null;
  const nextRequest = queuePosition > 0 && queuePosition < currentItems.length
    ? currentItems[queuePosition] ?? null
    : null;
  const dialogRef = useRef<HTMLDialogElement>(null);
  const onCloseRef = useRef(onClose);
  const [recoveryDiagnostic, setRecoveryDiagnostic] = useState<string | null>(null);
  const recoveryChanged = useRef(onChanged);
  recoveryChanged.current = onChanged;
  useEffect(() => {
    if (collaboration?.human_requests.status !== "ready") return;
    let active = true;
    let running = false;
    let failures = 0;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const schedule = (delay: number) => {
      if (!active || running) return;
      if (retryTimer !== null) clearTimeout(retryTimer);
      retryTimer = setTimeout(() => void reconcile(), delay);
    };
    const reconcile = async () => {
      if (!active || running) return;
      running = true;
      try {
        if (await reconcileHumanRequestResponses()) recoveryChanged.current();
        failures = 0;
      } catch {
        failures += 1;
      } finally {
        if (active) setRecoveryDiagnostic(humanRequestRecoveryCollectionError());
        running = false;
        schedule(failures ? Math.min(1000 * 2 ** Math.min(failures - 1, 5), 30_000) : 30_000);
      }
    };
    const wake = () => schedule(1000);
    const unsubscribe = subscribeHumanResponseDelivery(wake);
    const returned = () => { if (document.visibilityState === "visible") wake(); };
    window.addEventListener("online", wake);
    document.addEventListener("visibilitychange", returned);
    void reconcile();
    return () => {
      active = false;
      if (retryTimer !== null) clearTimeout(retryTimer);
      unsubscribe();
      window.removeEventListener("online", wake);
      document.removeEventListener("visibilitychange", returned);
    };
  }, [collaboration?.human_requests.status]);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    onBeforeOpen();
    if (!dialog.open) dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
    };
  }, [onBeforeOpen, open]);

  useEffect(() => {
    if (!open) return;
    const backgrounds = Array.from(
      document.querySelectorAll<HTMLElement>(
        "[data-hc-background]:not([data-hc-inert-owner])",
      ),
    ).map((element) => ({ element, inert: element.inert }));
    const previousOverflow = document.body.style.overflow;
    backgrounds.forEach(({ element }) => {
      element.inert = true;
    });
    document.body.style.overflow = "hidden";
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (dialogRef.current?.querySelector("dialog[open]")) return;
      event.preventDefault();
      onCloseRef.current();
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      window.removeEventListener("keydown", closeOnEscape);
      backgrounds.forEach(({ element, inert }) => {
        element.inert = inert;
      });
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const frame = window.requestAnimationFrame(() => {
      const dialog = dialogRef.current;
      const target = blocking
        ? dialog?.querySelector<HTMLElement>(
          "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), "
          + "select:not([disabled]), summary, a[href]",
        )
        : dialog?.querySelector<HTMLElement>(".hc-close");
      (target ?? dialog)?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [blocking, open, selectedRef]);

  const trapDialogFocus = (event: ReactKeyboardEvent<HTMLElement>) => {
    if (event.key !== "Tab") return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (dialog.querySelector("dialog[open]")) return;
    const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
      "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), "
      + "select:not([disabled]), summary, a[href], [tabindex]:not([tabindex='-1'])",
    )).filter((element) => {
      const style = window.getComputedStyle(element);
      return element.getClientRects().length > 0 && style.visibility !== "hidden";
    });
    if (!focusable.length) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const first = focusable[0];
    const last = focusable.at(-1)!;
    const active = document.activeElement;
    if (event.shiftKey && (active === dialog || active === first || !dialog.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  };

  if (!open) return null;

  return (
    <dialog
      ref={dialogRef}
      className="hc-backdrop workspace-modal"
      data-open="true"
      data-blocking={blocking ? "true" : "false"}
      aria-label="需要你处理的事项"
      tabIndex={-1}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onKeyDown={trapDialogFocus}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section
        className={`hc-dialog ${selected?.kind === "library_reconnect"
          ? "hc-dialog-library"
          : ""}`}
        data-blocking={blocking ? "true" : "false"}
      >
        {recoveryDiagnostic ? <p role="status">有本地回应恢复记录无法识别，原内容已保留。{recoveryDiagnostic}</p> : null}
        {selected ? (
          <HumanRequestView
            key={selected.request_ref}
            request={selected}
            requests={items}
            onSelectRequest={onSelect}
            collaboration={collaboration}
            onBack={() => onSelect(null)}
            onClose={onClose}
            onChanged={onChanged}
            blocking={blocking && selected.status === "open"}
            queuePosition={queuePosition}
            queueSize={currentItems.length}
            onPrevious={() => {
              if (previousRequest) onSelect(previousRequest.request_ref);
            }}
            onNext={() => {
              if (nextRequest) onSelect(nextRequest.request_ref);
            }}
            hasPrevious={previousRequest !== null}
            hasNext={nextRequest !== null}
          />
        ) : (
          <HumanRequestList
            items={items}
            onSelect={onSelect}
            onClose={onClose}
            blocking={blocking}
          />
        )}
      </section>
    </dialog>
  );
}

function HumanRequestList({
  items,
  onSelect,
  onClose,
  blocking,
}: {
  items: HumanRequestItem[];
  onSelect: (requestRef: string) => void;
  onClose: () => void;
  blocking: boolean;
}) {
  const orderedKinds = Object.keys(requestCopy) as HumanRequestItem["kind"][];
  return (
    <>
      <header className="hc-head">
        <span className="hc-symbol" aria-hidden="true"><MetaTrace variant="signature" /></span>
        <div>
          <small>{blocking ? "当前需要你处理" : "处理记录"}</small>
          <h2>需要你处理的事项</h2>
          <p>这里列出需要你决定或完成的事情；只有条件满足且其他阻碍已解除，相关任务才会继续。</p>
        </div>
        <button type="button" className="hc-close" onClick={onClose} aria-label="关闭需要你处理的事项">×</button>
      </header>
      <main className="hc-list">
        {items.length ? orderedKinds.map((kind) => {
          const sameKind = items.filter((item) => item.kind === kind);
          if (!sameKind.length) return null;
          return (
            <section className="hc-kind-group" key={kind}>
              <header><b>{requestCopy[kind].list}</b><small>{sameKind.length} 项</small></header>
              {sameKind.map((item) => {
                const tone = requestStatusTone(item.status, item);
                return (
                <button
                  type="button"
                  className="hc-request-card"
                  key={item.request_ref}
                  onClick={() => onSelect(item.request_ref)}
                  aria-label={`${requestCopy[kind].list} · ${item.obligation}`}
                >
                  <span><b>{item.obligation}</b><small>{scopeLabel(item)}</small></span>
                  <i className={tone === "open" ? "current" : tone}>{requestStatusLabel(item.status)}</i>
                </button>
                );
              })}
            </section>
          );
        }) : (
          <section className="hc-list-empty">
            <b>当前没有需要你处理的事项</b>
            <p>研究过程中的等待或错误不会自动变成你的待办。</p>
          </section>
        )}
      </main>
    </>
  );
}

function HumanRequestView({
  request,
  requests,
  onSelectRequest,
  collaboration,
  onBack,
  onClose,
  onChanged,
  blocking,
  queuePosition,
  queueSize,
  onPrevious,
  onNext,
  hasPrevious,
  hasNext,
}: {
  request: HumanRequestItem;
  requests: HumanRequestItem[];
  onSelectRequest: (requestRef: string) => void;
  collaboration?: HumanCollaborationProjection;
  onBack: () => void;
  onClose: () => void;
  onChanged: () => void;
  blocking: boolean;
  queuePosition: number;
  queueSize: number;
  onPrevious: () => void;
  onNext: () => void;
  hasPrevious: boolean;
  hasNext: boolean;
}) {
  const waiting = collaboration?.human_requests.waiting;
  const categoryNav = useRef<HTMLElement>(null);
  const populatedKinds = (Object.keys(requestCopy) as HumanRequestItem["kind"][])
    .map((kind) => {
      const sameKind = requests.filter((item) => item.kind === kind);
      return {
        kind,
        label: requestCopy[kind].list,
        count: sameKind.length,
        next: sameKind.find((item) => item.status === "open") ?? sameKind[0] ?? null,
      };
    })
    .filter((entry) => entry.count > 0);
  const hasCategoryNav = populatedKinds.length > 1;
  useEffect(() => {
    const nav = categoryNav.current;
    const selected = nav?.querySelector<HTMLButtonElement>('[aria-current="page"]');
    if (!nav || !selected || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      const viewport = nav.getBoundingClientRect();
      const button = selected.getBoundingClientRect();
      if (button.left < viewport.left) nav.scrollLeft += button.left - viewport.left;
      else if (button.right > viewport.right) nav.scrollLeft += button.right - viewport.right;
    });
    observer.observe(nav);
    return () => observer.disconnect();
  }, [request.kind, hasCategoryNav]);
  const workspace = useRef<HTMLDivElement>(null);
  usePageReadingPosition(`${request.request_ref}:${request.revision}`, workspace);
  const [selectedReplyRefs, setSelectedReplyRefs] = usePageDraft<string[]>(`hr-replies:${request.request_ref}:${request.revision}`, []);
  const scopeRef = collaboration?.companion.scope_ref ?? null;
  const questRef = typeof request.quest_ref === "string" && request.quest_ref ? request.quest_ref : null;
  const requestMessages = (collaboration?.companion.messages ?? []).filter((message) =>
    message.scope_ref === scopeRef
    && message.view_context?.kind === "human_request"
    && message.view_context.quest_ref === questRef
    && message.view_context.request_ref === request.request_ref
    && message.view_context.revision === request.revision,
  );
  const [dialogueOpen, setDialogueOpen] = useState(
    () => request.status === "open" || requestMessages.length > 0,
  );
  const dialogueToggleRef = useRef<HTMLButtonElement>(null);
  const dialoguePaneId = `hc-dialogue-${request.request_id.replace(/[^a-zA-Z0-9_-]/g, "-")}-r${request.revision}`;
  const selectedReplies = requestMessages.filter(message =>
    message.role === "assistant" && message.status === "completed" && !!message.message_ref
    && selectedReplyRefs.includes(message.message_ref));
  const statusTone = requestStatusTone(request.status, request);

  return (
    <>
      <header className="hc-head">
        <span className="hc-symbol" aria-hidden="true"><MetaTrace variant="signature" /></span>
        <div className="hc-head-summary">
          <div className="hc-head-meta">
            <span className="hc-kind-pill">{requestCopy[request.kind].list}</span>
            <span className={`hc-status-badge hc-status-badge--${statusTone}`}>
              {requestStatusLabel(request.status)}
            </span>
            <span className="hc-head-scope">
              {blocking ? `待办 ${queuePosition} / ${queueSize}` : scopeLabel(request)}
            </span>
          </div>
          <h2>{renderAgentText(request.obligation)}</h2>
          {request.business_purpose ? <p>{renderAgentText(request.business_purpose)}</p> : null}
        </div>
        <div className="hc-head-actions">
          {blocking && queueSize > 1 ? (
            <nav className="hc-queue-nav" aria-label="当前待办队列">
              <button
                type="button"
                disabled={!hasPrevious}
                onClick={onPrevious}
                aria-label="查看上一个待办"
              >
                ← 上一个
              </button>
              <span><b>{queuePosition}</b> / {queueSize}</span>
              <button
                type="button"
                disabled={!hasNext}
                onClick={onNext}
                aria-label="查看下一个待办"
              >
                下一个 →
              </button>
            </nav>
          ) : !blocking ? (
            <button type="button" className="hc-back-button" onClick={onBack}>返回请求列表</button>
          ) : null}
          <button
            ref={dialogueToggleRef}
            type="button"
            className="hc-dialogue-toggle"
            aria-expanded={dialogueOpen}
            aria-controls={dialoguePaneId}
            onClick={() => setDialogueOpen((current) => !current)}
          >
            {dialogueOpen
              ? "收起对话"
              : requestMessages.length > 0
                ? `助手对话 (${requestMessages.length})`
                : "助手对话"}
          </button>
          <button type="button" className="hc-close" onClick={onClose} aria-label="关闭需要你处理的事项">×</button>
        </div>
      </header>
      {populatedKinds.length > 1 ? (
        <nav ref={categoryNav} className="hc-kind-navigation" aria-label="求助类别">
          {populatedKinds.map(({ kind, label, count, next }) => (
            <button
              key={kind}
              type="button"
              aria-current={kind === request.kind ? "page" : undefined}
              onClick={() => { if (next) onSelectRequest(next.request_ref); }}
            >
              <span>{label}</span>
              <small>{count}</small>
            </button>
          ))}
        </nav>
      ) : null}
      <div
        className="hc-request-workspace"
        data-dialogue-open={dialogueOpen ? "true" : "false"}
        ref={workspace}
      >
        <main className="hc-request-core">
          <RequestHandoff key={`${request.request_ref}:${request.revision}`} request={request} onChanged={onChanged} />
          {request.kind === "research_time_extension" && <>
            <QuestResearchTime questRef={request.quest_ref ?? null} refreshKey={String(request.responses?.length ?? 0)} />
            <TimeExtensionReceipt request={request} />
          </>}
          <RequestForm
            key={`${request.request_ref}:${request.revision}`}
            request={request}
            selectedReplies={selectedReplies}
            workspacePath={collaboration?.companion.workspace_path ?? undefined}
            commands={collaboration?.commands.items ?? []}
            authorizations={collaboration?.commands.authorizations ?? []}
            onChanged={onChanged}
          />
          <RequestDetails request={request} otherBlockers={waiting?.other_blockers ?? []} />
        </main>
        <IntentDraftingSession
          key={`${request.request_ref}:${request.revision}`}
          id={dialoguePaneId}
          hidden={!dialogueOpen}
          onCollapse={() => {
            setDialogueOpen(false);
            window.requestAnimationFrame(() => dialogueToggleRef.current?.focus({ preventScroll: true }));
          }}
          request={request}
          scopeRef={scopeRef}
          companion={collaboration?.companion}
          messages={collaboration?.companion.messages ?? []}
          selectedReplyRefs={selectedReplyRefs}
          onSelectReply={(ref, selected) => setSelectedReplyRefs(current => selected
            ? [...current.filter(item => item !== ref), ref] : current.filter(item => item !== ref))}
          onChanged={onChanged}
        />
      </div>
    </>
  );
}

function RequestHandoff({ request, onChanged }: { request: HumanRequestItem; onChanged: () => void }) {
  const [handoff, setHandoff] = useState<HumanRequestHandoff | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState<string | null>(null);
  const refresh = useRef<() => void>(() => undefined);
  useEffect(() => {
    const controller = new AbortController();
    let running = false;
    let failures = 0;
    let retryAt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      if (controller.signal.aborted || running) return;
      clearTimeout(timer);
      if (Date.now() < retryAt) { timer = setTimeout(read, retryAt - Date.now()); return; }
      running = true;
      const attempt = new AbortController();
      const cancel = () => attempt.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const deadline = setTimeout(cancel, 22_000);
      try {
        const value = await readHumanRequestHandoff(request.request_ref, request.revision, attempt.signal);
        if (!controller.signal.aborted) { setHandoff(value); setError(null); failures = 0; retryAt = 0; }
      } catch (caught) {
        if (!controller.signal.aborted) {
          setError(reasonCode(caught));
          failures++;
          retryAt = Date.now() + Math.max(caught instanceof ProductError ? caught.retryAfterMs : 0,
            Math.min(2_000 * 2 ** Math.min(failures - 1, 4), 30_000));
          timer = setTimeout(read, retryAt - Date.now());
        }
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener("abort", cancel);
        running = false;
      }
    };
    refresh.current = () => void read();
    const returned = () => { if (!document.hidden) void read(); };
    document.addEventListener("visibilitychange", returned);
    window.addEventListener("online", returned);
    void read();
    return () => {
      controller.abort(); clearTimeout(timer);
      document.removeEventListener("visibilitychange", returned);
      window.removeEventListener("online", returned);
    };
  }, [request.request_ref, request.revision]);
  const download = async (format: "md" | "html" | "pdf") => {
    if (!handoff || downloading) return;
    setDownloading(format);
    setError(null);
    try {
      const blob = await downloadHumanRequestHandoff(request.request_ref, request.revision, format);
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = `human-request-${request.request_id}-r${request.revision}.${format}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setDownloading(null);
    }
  };
  return (
    <section className="hc-handoff" aria-label="求助交接材料">
      <header><h3>求助交接材料</h3><small>请求修订 {request.revision}</small></header>
      <div className="hc-handoff-downloads" aria-label="下载求助交接材料" aria-busy={downloading !== null}>
        {([ ["md", "Markdown"], ["html", "HTML"], ["pdf", "PDF"] ] as const).map(([format, label]) => (
          <button key={format} type="button" disabled={!handoff || downloading !== null} onClick={() => void download(format)}>
            {downloading === format ? `正在下载 ${label}…` : `下载 ${label}`}
          </button>
        ))}
      </div>
      {error ? <div role="status">
        <p>{error === "request_failed:409"
          ? "这张请求的修订无法确认，请重新读取后下载交接材料。"
          : "交接材料暂时无法更新，将自动重试。"}{handoff ? " 已保留上次读取的说明与阅读位置。" : ""}</p>
        <button type="button" onClick={() => {
          refresh.current();
          onChanged();
        }}>重新读取请求</button>
      </div> : null}
      {!handoff && !error ? <p role="status">正在读取求助说明…</p> : null}
      {handoff?.is_current === false ? (
        <p>这是历史请求修订；正式提交前，请先确认当前请求。</p>
      ) : null}
      {handoff?.sections.map((section) => (
        <section key={section.key}>
          <h4>{section.title}</h4>
          {section.paragraphs.map((paragraph, index) => (
            <p key={index}>{renderAgentText(paragraph)}</p>
          ))}
        </section>
      ))}
    </section>
  );
}

function RequestDetails({
  request,
  otherBlockers,
}: {
  request: HumanRequestItem;
  otherBlockers: string[];
}) {
  const evaluation = request.evaluation?.decision;
  const disposition = request.disposition?.decision;
  const openEffect = request.open_effect ?? undefined;
  const operation = openEffect?.operation_binding;
  const taskYield = openEffect?.task_yield ?? openEffect?.yield ?? undefined;
  const openWaiter = openEffect?.waiter_ref
    ?? documentText(taskYield, "waiter_ref");
  const taskYieldStatus = documentText(taskYield, "status", "state");
  const taskYieldTask = documentText(taskYield, "task_ref", "run_ref");
  const taskYieldSession = documentText(
    taskYield,
    "session_ref",
    "root_session_ref",
  );
  const responseReceipts = request.responses?.map((response) => {
    const receipt = isRecord(response.receipt) ? response.receipt : undefined;
    return firstDefined(response, "receipt_ref", "response_receipt_ref")
      ?? firstDefined(receipt ?? {}, "receipt_ref");
  }).filter((value): value is string => typeof value === "string") ?? [];
  const responseRefs = request.responses?.map((response) =>
    firstDefined(response, "response_ref"),
  ).filter((value): value is string => typeof value === "string") ?? [];
  const deliveredResponseRef = humanResponseDeliveryState(request.request_ref)?.result?.response_ref;
  if (typeof deliveredResponseRef === "string" && deliveredResponseRef && !responseRefs.includes(deliveredResponseRef)) {
    responseRefs.push(deliveredResponseRef);
  }
  const rejectionReceipts = request.response_rejections?.map((rejection) => {
    const receipt = isRecord(rejection.receipt) ? rejection.receipt : undefined;
    return firstDefined(rejection, "receipt_ref")
      ?? firstDefined(receipt ?? {}, "receipt_ref");
  }).filter((value): value is string => typeof value === "string") ?? [];
  const evaluationReceipt = isRecord(request.evaluation?.receipt)
    ? firstDefined(request.evaluation.receipt, "receipt_ref")
    : firstDefined(request.evaluation ?? {}, "receipt_ref", "evaluation_receipt_ref");
  const dispositionReceipt = isRecord(request.disposition?.receipt)
    ? firstDefined(request.disposition.receipt, "receipt_ref")
    : firstDefined(request.disposition ?? {}, "receipt_ref", "disposition_receipt_ref");
  return (
    <details className="hc-request-details">
      <summary>查看请求身份、验收与恢复票据</summary>
      <dl>
        <Detail label="Request identity" value={`${request.request_ref} · current revision ${request.revision}`} />
        <Detail
          label="Issuer / request owner"
          value={`${request.issuer} · ${operation?.request_owner ?? request.issuer}`}
        />
        <Detail label="Open effect" value={openEffect?.effect_id} />
        <Detail
          label="Operation"
          value={operation
            ? `${operation.operation_id} · ${operation.task_ref}`
            : undefined}
        />
        <Detail
          label="Attempt / generation"
          value={operation
            ? `${operation.attempt_ref} · generation ${operation.generation}`
            : undefined}
        />
        <Detail
          label="Quest / Root Session"
          value={operation
            ? `${operation.quest_ref ?? "none"} · ${operation.root_session_ref}`
            : undefined}
        />
        <Detail label="Open waiter" value={openWaiter} />
        <Detail label="Open receipt" value={openEffect?.receipt.receipt_ref} />
        <Detail
          label="Task yield"
          value={taskYieldStatus || taskYieldTask || taskYieldSession
            ? [taskYieldStatus, taskYieldTask, taskYieldSession]
              .filter((item): item is string => Boolean(item))
              .join(" · ")
            : undefined}
        />
        <Detail label="Predecessor request" value={request.predecessor_request_ref ?? undefined} />
        <Detail label="Successor request" value={request.successor_request_ref ?? undefined} />
        <Detail label="TargetAssertion" value={stringify(request.target_assertion)} />
        <Detail label="Acceptance" value={request.acceptance_conditions?.join("；")} />
        <Detail label="Required authorization" value={stringify(request.required_authorization)} />
        <Detail label="Human responses" value={String(request.responses?.length ?? 0)} />
        <Detail label="Response receipts" value={responseReceipts.join("；") || "none"} />
        {responseRefs.length ? <Detail label="Response refs" value={responseRefs.join("；")} /> : null}
        <Detail label="Rejected response receipts" value={rejectionReceipts.join("；") || "none"} />
        <Detail label="Owner Evaluation" value={typeof evaluation === "string" ? evaluation : "pending"} />
        <Detail label="Evaluation receipt" value={typeof evaluationReceipt === "string" ? evaluationReceipt : undefined} />
        <Detail label="Disposition" value={typeof disposition === "string" ? disposition : "pending"} />
        <Detail label="Disposition receipt" value={typeof dispositionReceipt === "string" ? dispositionReceipt : undefined} />
        <Detail label="Other blockers" value={otherBlockers.join("；") || "none"} />
      </dl>
      {request.direct_waiters?.map((waiter) => {
        const validation = waiter.resume_validation;
        const consumption = validation?.consumption;
        return (
          <section className="hc-waiter-receipts" key={waiter.waiter_ref}>
            <b>Waiter · {waiter.waiter_ref}</b>
            <dl>
              <Detail label="Waiter state" value={`generation ${waiter.generation ?? "?"} · ${waiter.status ?? "unknown"} · ${waiter.wait_scope}`} />
              <Detail label="Persisted blockers" value={waiter.other_blockers?.join("；") || "none"} />
              <Detail label="Resume Validation" value={validation
                ? `${validation.validation_ref} · ${validation.status}`
                : "not recorded"} />
              <Detail label="Validation target" value={validation?.target_assertion_hash} />
              <Detail label="Authorization receipt" value={validation?.authorization_receipt_ref ?? undefined} />
              <Detail label="Validation reason" value={validation?.reason?.code ?? (validation ? "none" : undefined)} />
              <Detail label="Work consumption" value={consumption
                ? `${consumption.consumption_ref} · ${consumption.work_ref}`
                : validation?.started_work ? "receipt unavailable" : "not consumed"} />
              <Detail label="Consumption binding" value={consumption
                ? `${consumption.validation_ref} · ${consumption.work_hash}`
                : undefined} />
              <Detail label="Consumption receipt" value={consumption?.receipt.receipt_ref} />
            </dl>
          </section>
        );
      })}
      {request.impact_preview ? <ImpactPreview preview={request.impact_preview} /> : null}
      <p>HumanRequestResponse、Owner Evaluation、Disposition 与 waiter Resume Validation 是四个不同事实。</p>
    </details>
  );
}

function Detail({ label, value }: { label: string; value?: string }) {
  return <div><dt>{label}</dt><dd>{value || "unprovided"}</dd></div>;
}

function stringify(value: unknown): string {
  if (value === undefined || value === null) return "unprovided";
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function firstDefined(
  value: Record<string, unknown>,
  ...keys: string[]
): unknown {
  for (const key of keys) {
    if (value[key] !== undefined && value[key] !== null) return value[key];
  }
  return undefined;
}

function IntentDraftingSession({
  id,
  hidden = false,
  onCollapse,
  request,
  scopeRef,
  messages,
  companion,
  selectedReplyRefs,
  onSelectReply,
  onChanged,
}: {
  id?: string;
  hidden?: boolean;
  onCollapse?: () => void;
  request: HumanRequestItem;
  scopeRef: string | null;
  messages: CompanionMessage[];
  companion?: CompanionSessionProjection;
  selectedReplyRefs: string[];
  onSelectReply: (messageRef: string, selected: boolean) => void;
  onChanged: () => void;
}) {
  const [draft, setDraft] = usePageDraft(`hr-chat:${request.request_ref}`, "");
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [optimisticMessages, setOptimisticMessages] = useState<OptimisticCompanionMessage[]>([]);
  const optimisticSequence = useRef(0);
  const transcriptRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const sessionSwitch = useCompanionSessionSwitch(companion, onChanged);
  const questRef = typeof request.quest_ref === "string" && request.quest_ref
    ? request.quest_ref
    : null;
  const scoped = messages.filter((message) =>
    message.scope_ref === scopeRef
    && message.view_context?.kind === "human_request"
    && message.view_context.quest_ref === questRef
    && message.view_context.request_ref === request.request_ref
    && message.view_context.revision === request.revision,
  );

  const visibleOptimisticMessages = optimisticMessages.filter((message) =>
    !optimisticMessageIsProjected(message, scoped)
  );
  const unprojectedReplies = optimisticMessages.filter((message) =>
    !optimisticReplyIsProjected(message, scoped)
  );
  const projectionKey = scoped.map((message) => `${message.message_ref}:${message.status}`).join("|");
  useEffect(() => {
    setOptimisticMessages((current) => {
      const remaining = current.filter((message) => !optimisticTurnIsProjected(message, scoped));
      return remaining.length === current.length ? current : remaining;
    });
  }, [projectionKey]);
  useEffect(() => {
    const transcript = transcriptRef.current;
    if (transcript) scrollToConversationMessage(transcript.lastElementChild as HTMLElement | null);
  }, [projectionKey, optimisticMessages]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const message = draft.trim();
    if (!message || sendingRef.current || !scopeRef || !questRef) return;
    if (message === "/new") {
      sendingRef.current = true;
      setError(null);
      try { await sessionSwitch.start(scopeRef); setDraft(""); }
      catch (caught) { setError(companionError(caught)); }
      finally { sendingRef.current = false; }
      return;
    }
    sendingRef.current = true;
    const localRef = ++optimisticSequence.current;
    setOptimisticMessages((current) => [...current, {
      localRef, scopeRef, content: message, interactionRef: null,
      matchingProjectedMessagesAtSend: scoped.filter((item) => item.role === "user" && messageText(item) === message).length,
      status: "sending",
    }]);
    setDraft("");
    setSending(true);
    setError(null);
    try {
      const queued = await sendCompanionMessage(message, scopeRef, {
        kind: "human_request",
        quest_ref: questRef,
        request_ref: request.request_ref,
        revision: request.revision,
      });
      setOptimisticMessages((current) => current.map((item) => item.localRef === localRef
        ? { ...item, interactionRef: typeof queued.interaction_ref === "string" ? queued.interaction_ref : null, status: "queued" }
        : item));
      onChanged();
    } catch (caught) {
      setOptimisticMessages((current) => current.filter((item) => item.localRef !== localRef));
      setDraft((current) => current || message);
      setError(reasonCode(caught));
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  return (
    <aside
      id={id}
      hidden={hidden}
      className="hc-request-draft"
      aria-label={`${requestCopy[request.kind].list}相关交流`}
    >
      <header>
        <span className="hc-draft-orb" aria-hidden="true"><MetaTrace variant="assistant" /></span>
        <div className="hc-draft-head-copy">
          <b>助手对话</b>
          <span>可协助调查或核验，不会自动提交回应</span>
        </div>
        {onCollapse ? (
          <button
            type="button"
            className="hc-draft-collapse"
            aria-label="收起助手对话"
            title="收起助手对话"
            onClick={onCollapse}
          >
            收起
          </button>
        ) : null}
      </header>
      <CompanionSessionState companion={sessionSwitch.session} switching={sessionSwitch.switching} busy={sessionSwitch.busy} />
      <div className="hc-draft-transcript" aria-live="polite" ref={transcriptRef}>
        {!scoped.length && !optimisticMessages.length ? (
          <article className="hc-draft-empty">
            <small>助手说明</small>
            <p>对当前事项有疑问，或需要助手先核对材料、查看背景信息时，可以在这里直接交流。</p>
            <p>助手回复仅作参考；勾选需要的说明后，请在左侧正式回应区确认提交。</p>
          </article>
        ) : scoped.map((message, index) => (
          <article className={message.role === "user" ? "me" : ""} key={message.message_ref ?? index}>
            <small>{message.role === "user" ? "你" : "研究助手"}</small>
            {message.native_session_generation !== undefined ? <small>会话 {message.native_session_generation}</small> : null}
            {message.role === "assistant"
              ? <p><CompanionReplyContent message={message} scopeRef={scopeRef} onChanged={onChanged} /></p>
              : <CompanionHumanMessage message={message} />}
            {message.role === "assistant" && message.status === "completed" && message.message_ref && messageText(message).trim() ? <label className="hc-select-reply">
              <input type="checkbox" checked={selectedReplyRefs.includes(message.message_ref)} disabled={request.status !== "open"}
                onChange={event => onSelectReply(message.message_ref!, event.target.checked)} />
              选入正式回应 <span>{selectedReplyRefs.includes(message.message_ref) ? "已选入正式回应" : "助手已完成 · 尚未选择"}</span>
            </label> : null}
          </article>
        ))}
        {visibleOptimisticMessages.map((message) => <article className="me" key={`user-${message.localRef}`}>
          <small>你</small><p>{message.content}</p>
          <span>{message.status === "sending" ? "消息正在发送…" : "消息已发送"}</span>
        </article>)}
        {unprojectedReplies.map((message) => <article key={`reply-${message.localRef}`}>
          <small>研究助手</small><p><PendingCompanionReply message={message} onChanged={onChanged} /></p>
        </article>)}
      </div>
      <form className="hc-draft-compose" onSubmit={(event) => void submit(event)}>
        <label>
          继续交流
          <span>
            <textarea
              aria-label={requestCopy[request.kind].draftLabel}
              placeholder={requestCopy[request.kind].draftPlaceholder}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={submitTextareaOnEnter}
              disabled={sending || sessionSwitch.switching || !scopeRef || !questRef}
            />
            <button
              type="submit"
              disabled={sending || sessionSwitch.switching || !scopeRef || !questRef || !draft.trim()}
              aria-label="发送消息"
            >↑</button>
          </span>
        </label>
        <small>{error ? `发送失败 · ${error}` : `${draft.length} 字 · Enter 发送 · /new 保留工作空间并更换会话`}</small>
      </form>
      <div className="hc-draft-status">这里的交流不会自动提交回应；勾选助手说明后，请在左侧正式回应区确认提交。</div>
    </aside>
  );
}

type SubmitResponse = (
  facts?: Record<string, unknown>,
  decision?: "provided" | "declined" | "deferred",
  material?: HumanRequestMaterial,
  alreadyReviewed?: boolean,
) => Promise<void>;

type HumanRequestMaterial = {
  selection: ServerMaterialSelection | null;
};

async function humanReplyMaterials(material: HumanRequestMaterial): Promise<HumanReplyMaterial[]> {
  return material.selection ? [{ kind: "server_reference", selection: material.selection }] : [];
}

function MaterialPicker({ selection, setSelection, disabled, initialPath }: {
  selection: ServerMaterialSelection | null; setSelection: (value: ServerMaterialSelection | null) => void; disabled: boolean;
  initialPath?: string;
}) {
  return <ServerMaterialPicker value={selection} onSelect={setSelection} disabled={disabled} initialPath={initialPath} />;
}

function RequestForm({ request, commands, authorizations, onChanged, selectedReplies, workspacePath, onReviewChange }: {
  request: HumanRequestItem;
  commands: HumanCommand[];
  authorizations: HumanCapabilityAuthorization[];
  onChanged: () => void;
  selectedReplies: CompanionMessage[];
  workspacePath?: string;
  onReviewChange?: (reviewing: boolean) => void;
}) {
  const [note, setNote] = usePageDraft(`hr-note:${request.request_ref}`, "");
  const [sealedResponse, setSealedResponse] = useState<HumanRequestResponseBody | null>(null);
  const [recoveryReady, setRecoveryReady] = useState(false);
  const [pending, setPending] = useState(false);
  const [review, setReview] = useState<HumanRequestResponseBody | null>(null);
  const reviewAction = useRef<(() => Promise<void>) | null>(null);
  const delivering = useRef(false);
  useEffect(() => { onReviewChange?.(review !== null); return () => onReviewChange?.(false); }, [review, onReviewChange]);
  const [recorded, setRecorded] = useState(() => humanResponseDeliveryState(request.request_ref)?.status === "recorded");
  const [retryStatus, setRetryStatus] = useState<"processing" | "succeeded" | null>(null);
  const [submittedRetry, setSubmittedRetry] = useState<Record<string, unknown>>();
  const [error, setError] = useState<string | null>(null);
  const currentRequestRef = useRef(request.request_ref);
  const mounted = useRef(true);
  const successRef = useRef<HTMLElement>(null);
  const evaluationDecision = typeof request.evaluation?.decision === "string"
    ? request.evaluation.decision
    : null;

  useEffect(() => {
    let active = true;
    let read = 0;
    const update = () => {
      const sequence = ++read;
      const delivery = humanResponseDeliveryState(request.request_ref);
      if (delivery?.status === "recorded") {
        setRecorded(true);
        setSealedResponse(null);
        setError(delivery.error ?? null);
        setRecoveryReady(true);
        onChanged();
        return;
      }
      if (delivery?.status === "pending") setRecorded(false);
      if (delivery?.status === "rejected") { setRecorded(false); setError(delivery.error ?? "request_rejected"); }
      void pendingHumanRequestResponsePreview(request.request_ref).then(value => {
        if (active && sequence === read) { setSealedResponse(value); setRecoveryReady(true); }
      }).catch(caught => { if (active && sequence === read) { setError(reasonCode(caught)); setRecoveryReady(false); } });
    };
    update();
    const unsubscribe = subscribeHumanResponseDelivery(update);
    return () => { active = false; unsubscribe(); };
  }, [request.request_ref]);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  currentRequestRef.current = request.request_ref;

  const markResponseRecorded = () => {
    if (!mounted.current || currentRequestRef.current !== request.request_ref) return;
    setRecorded(true);
    setNote(current => current === note ? "" : current);
    onChanged();
  };

  useEffect(() => {
    if (!recorded) return;
    const frame = window.requestAnimationFrame(() => {
      successRef.current?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [recorded]);

  const submit: SubmitResponse = async (facts = {}, decision = "provided", material, alreadyReviewed = false) => {
    if ((pending && !alreadyReviewed) || (recorded && evaluationDecision !== "needs_input")) return;
    const response: HumanRequestResponseBody = {
      decision, facts,
      note: [note, ...selectedReplies.map(message => messageText(message))].filter(value => value.trim()).join("\n\n"),
    };
    if (selectedReplies.length) response.facts = { ...facts, companion_selections: selectedReplies.map(message => ({ message_ref: message.message_ref, native_session_generation: message.native_session_generation, native_session_ref: message.native_session_ref })) };
    if (decision === "provided" && material) response.materials = await humanReplyMaterials(material);
    if (!sealedResponse && decision === "provided" && hasLegacyHumanRequestMaterial(request.request_ref)
      && !response.materials?.length) {
      setError("human_response_material_reselection_required");
      return;
    }
    // A sealed retry already contains the exact reviewed bytes and identity.
    if (sealedResponse || alreadyReviewed) { await deliverResponse(sealedResponse ?? response); return; }
    setReview(response);
  };

  const deliverResponse = async (response: HumanRequestResponseBody) => {
    if (delivering.current || (recorded && evaluationDecision !== "needs_input")) return;
    delivering.current = true;
    setPending(true);
    setError(null);
    try {
      await hydratePendingHumanRequestRecovery(request.request_ref);
      const pendingResponse = pendingHumanRequestResponse(request.request_ref);
      if (pendingResponse) {
        if (pendingResponse.request_ref !== request.request_ref) {
          throw new ProductError("human_request_response_recovery_conflict");
        }
        await deliverPendingHumanRequestResponse(request.request_ref);
        if (mounted.current) setSealedResponse(null);
        markResponseRecorded();
        return;
      }
      if (response.decision === "provided" && hasLegacyHumanRequestMaterial(request.request_ref)
          && !response.materials?.length) {
        throw new ProductError("human_response_material_reselection_required");
      }
      await respondToHumanRequest(request.request_ref, response);
      if (mounted.current) setSealedResponse(null);
      markResponseRecorded();
    } catch (caught) {
      if (!mounted.current) return;
      const code = reasonCode(caught);
      const stale = humanRequestScopeStale(code, caught);
      if (stale) {
        setSealedResponse(null);
      } else {
        void pendingHumanRequestResponsePreview(request.request_ref).then(value => {
          if (mounted.current) setSealedResponse(value);
        }).catch(() => undefined);
      }
      setError(stale
        ? "任务已更新，这次回应未提交。正在刷新当前待办，请在更新后重新选择。"
        : code);
      if (stale) onChanged();
    } finally {
      delivering.current = false;
      if (mounted.current) { setPending(false); setReview(null); }
    }
  };

  const retry = async () => {
    if (pending || recorded || retryStatus === "processing") return;
    setPending(true);
    setError(null);
    try {
      const result = await retryHumanRequest(request.request_ref, note);
      if (result.retry.status === "failed") {
        setRetryStatus(null);
        setError(result.retry.reason.code);
        onChanged();
        return;
      }
      setRetryStatus(result.retry.status);
      setSubmittedRetry(result.responses?.at(-1));
      onChanged();
    } catch (caught) {
      setError(reasonCode(caught));
    } finally {
      setPending(false);
    }
  };

  const unresolvedResponse = !recorded && Boolean(sealedResponse);
  const latestResponse = request.responses?.at(-1);
  const retryReceipt = request.kind === "system_operation_help"
    ? submittedRetry ?? latestResponse : undefined;
  const retryDetails = retryReceipt && isRecord(retryReceipt.facts) && retryReceipt.facts.action === "retry" ? <div>
    {typeof retryReceipt.note === "string" && retryReceipt.note && <p>已提交的处理说明：{retryReceipt.note}</p>}
    <details><summary>查看重试回执</summary><code>{String(retryReceipt.response_ref ?? "")}</code></details>
  </div> : null;
  if (recoveryReady && !unresolvedResponse && (request.status !== "open" || retryStatus === "succeeded")) {
    const receipt = humanRequestReceiptPresentation(request, { recorded, retryStatus });
    return (
      <div
        className={`hc-response-boundary hc-response-boundary--${receipt.tone}`}
        data-receipt-tone={receipt.tone}
        role="status"
      >
        <div className="hc-receipt-heading">
          {receipt.tone === "success" ? <span className="hc-receipt-icon" aria-hidden="true">✓</span> : null}
          <b className="hc-receipt-title">{receipt.title}</b>
        </div>
        {retryDetails}
        <p>{receipt.summary}</p>
        {error ? <p role="alert">本地恢复记录暂未清理，系统会继续核对。<code>{error}</code></p> : null}
        <HumanRequestMaterialReferences responses={request.responses ?? []} />
      </div>
    );
  }

  const projectedRetryProcessing = request.kind === "system_operation_help"
    && isRecord(latestResponse)
    && latestResponse.decision === "provided"
    && isRecord(latestResponse.facts)
    && latestResponse.facts.action === "retry"
    && request.evaluation === null
    && request.disposition === null;
  const retryProcessing = retryStatus === "processing" || projectedRetryProcessing;
  const awaitingOwner = request.kind !== "system_operation_help" && ((recorded && evaluationDecision !== "needs_input")
    || ((request.responses?.length ?? 0) > 0 && evaluationDecision !== "needs_input"));
  if (awaitingOwner) {
    return (
      <section
        ref={successRef}
        className="hc-submission-success"
        role="status"
        tabIndex={-1}
      >
        <span aria-hidden="true">✓</span>
        <div>
          <h3>回应已提交</h3>
          {error ? <p role="alert">本地恢复记录暂未清理，系统会继续核对。<code>{error}</code></p> : null}
          <HumanRequestMaterialReferences responses={request.responses ?? []} />
          <p>你的回应已收到并交回研究流程；如有附带服务器路径材料，仍保留在原位置供按需读取。待系统核对完成且无其他阻碍后，相关任务会继续推进。</p>
        </div>
      </section>
    );
  }

  return (
    <>
      {!recoveryReady ? <p role="status">正在核对原提交记录…</p> : null}
      {review ? <HumanResponseReview request={request} response={review} pending={pending}
        onClose={() => { if (!pending) { reviewAction.current = null; setReview(null); } }}
        onConfirm={() => {
          const action = reviewAction.current;
          if (!action) { void deliverResponse(review); return; }
          reviewAction.current = null;
          setPending(true);
          void action().finally(() => { setPending(false); setReview(null); });
        }} /> : null}
      {selectedReplies.length ? <section className="hc-selected-replies" aria-label="已选助手说明">
        <b>已选助手说明 · 尚未提交</b>
        {selectedReplies.map(message => <p key={message.message_ref}>{messageText(message)}</p>)}
        <small>正式提交包含以上说明。文件产物需在下方明确选择。</small>
      </section> : null}
      {sealedResponse && <section className="server-material-picker__candidate" role="status">
        <b>提交结果待确认</b><code>{request.request_ref}</code>
        <p>{sealedResponse.note}</p>
        {sealedResponse.materials?.filter(item => item.kind === "server_reference").map((item, index) => item.kind === "server_reference" && <div key={index}><code>{item.selection.absolute_path}</code><p>{item.selection.description}</p><span>{item.selection.server.hostname} · {item.selection.server.platform} · {item.selection.server.permission_context}</span></div>)}
        <button type="button" disabled={pending} onClick={() => void submit()}>核对原提交</button>
        <p>正在自动核对原提交；安全重投只使用封存正文、原材料及原请求身份，新草稿不能替换它。</p>
      </section>}
      {recoveryReady && hasLegacyHumanRequestMaterial(request.request_ref) ? <p role="status">检测到旧版材料恢复记录。原入库回执保留；请重新选择文件或原路径后提交，旧记录不会自动重放。</p> : null}
      {request.kind === "library_reconnect" ? (
        <LibraryForm request={request} note={note} setNote={setNote} submit={submit} disabled={pending || !!sealedResponse || !recoveryReady} workspacePath={workspacePath} />
      ) : null}
      {request.kind === "research_time_extension" && <TimeExtensionForm request={request} note={note} setNote={setNote}
        submit={submit} disabled={pending || !!sealedResponse || !recoveryReady} />}
      {request.kind === "external_material_api_access" ? (
        <NaturalLanguageMaterialForm
          request={request}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={pending || !!sealedResponse || !recoveryReady}
          workspacePath={workspacePath}
        />
      ) : null}
      {request.kind === "offline_action" ? (
        <NaturalLanguageMaterialForm
          request={request}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={pending || !!sealedResponse || !recoveryReady}
          workspacePath={workspacePath}
        />
      ) : null}
      {request.kind === "capability_authorization" ? (
        <PermissionForm
          request={request}
          commands={commands}
          authorizations={authorizations}
          note={note}
          setNote={setNote}
          submit={submit}
          disabled={pending || !!sealedResponse || !recoveryReady}
          onChanged={onChanged}
          reviewAuthorization={action => {
            reviewAction.current = action;
            setReview({ decision: "provided", facts: { authorization: request.required_authorization },
              note: [note, ...selectedReplies.map(message => messageText(message))].filter(Boolean).join("\n\n") });
          }}
        />
      ) : null}
      {request.kind === "system_operation_help" ? (
        retryProcessing ? (
          <section className="hc-submission-success" role="status">
            <span aria-hidden="true">↻</span>
            <div>
              <h3>重试进行中</h3>
              <p>重试请求已提交，正在等待原任务接续。</p>
              {retryDetails}
            </div>
          </section>
        ) : (
          <><label className="hc-optional-note"><span><b>处理说明（可选）</b></span>
            <textarea value={note} maxLength={4000} disabled={pending || !!sealedResponse || !recoveryReady}
              placeholder="说明你实际做了什么、核验结果和仍未解决的问题。"
              onChange={event => setNote(event.currentTarget.value)} />
          </label><button
            className="hc-submit"
            type="button"
            disabled={pending || !!sealedResponse || !recoveryReady}
            onClick={() => void retry()}
          >重试</button></>
        )
      ) : null}
      {error || !["library_reconnect", "capability_authorization"].includes(request.kind) ? (
      <div
        className={`hc-response-boundary ${error ? "hc-response-boundary--warning" : "hc-response-boundary--neutral"}`}
        data-receipt-tone={error ? "warning" : "neutral"}
        role={error ? "alert" : "status"}
      >
        {error ? (
          <><b className="hc-receipt-title">{request.kind === "system_operation_help" ? "重试未成功" : sealedResponse ? "提交结果待确认" : "回应未提交"}</b><p>{sealedResponse ? "已保留本次回应，正在自动核对原提交。" : error}</p></>
        ) : request.kind === "external_material_api_access" || request.kind === "offline_action" ? (
          <><b className="hc-receipt-title">提交后将交回研究流程</b><p>负责当前任务的智能体会读取你的回应和材料，并决定下一步安排。</p></>
        ) : request.kind === "system_operation_help" ? (
          <><b className="hc-receipt-title">重试当前请求对应的操作</b><p>处理说明会随本次重试保存，系统会继续核验环境是否已恢复。</p></>
        ) : (
          <><b className="hc-receipt-title">提交后将由系统核对并推进</b><p>系统会核对当前任务、材料和授权；条件满足且无其他阻碍后，相关工作会继续推进。</p></>
        )}
      </div>
      ) : null}
    </>
  );
}

export function describeHighRiskAuthorization(
  authorization: unknown,
  requestOrObligation?:
    | string
    | {
        obligation?: string | null;
        target_assertion?: Record<string, unknown> | null;
      },
): {
  tagLabel: string;
  capabilityLabel: string;
  scopePoints: string[];
  ifApproved: string;
  ifDeclined: string;
  reviewLead: string;
} {
  const capabilityLabels: Record<string, string> = {
    execute_high_risk_target: "高风险单次研究任务执行",
    high_risk_target_execution: "高风险单次研究任务执行",
    external_network_access: "受控外部网络访问",
    external_api_call: "外部接口调用",
    paid_compute: "计费算力资源调用",
    filesystem_write: "受限目录写入",
    broad_research: "研究流程持续授权",
  };
  const auth = isRecord(authorization) ? authorization : {};
  const rawCap = typeof auth.capability === "string" ? auth.capability.trim() : "";
  const scope = isRecord(auth.scope) ? auth.scope : {};
  const isSingleHighRiskTarget =
    rawCap === "execute_high_risk_target"
    || rawCap === "high_risk_target_execution"
    || scope.authorization_mode === "single_target";
  const tagLabel = isSingleHighRiskTarget ? "高风险单次授权" : "专项能力授权";
  const capabilityLabel = rawCap
    ? (capabilityLabels[rawCap] ?? `专项能力（${rawCap}）`)
    : isSingleHighRiskTarget
      ? "高风险单次研究任务执行"
      : "受控专项能力";
  const reqObj = typeof requestOrObligation === "object" && requestOrObligation !== null
    ? requestOrObligation
    : null;
  const fallbackObligation = typeof requestOrObligation === "string"
    ? requestOrObligation
    : (typeof reqObj?.obligation === "string" ? reqObj.obligation : "");
  const helpContext = isRecord(reqObj?.target_assertion) && isRecord(reqObj.target_assertion.help_context)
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
    // Real backend contract (bundle_contract.py / semantic_owner_gateway.py):
    // readable work details live in request.target_assertion.help_context + request.obligation.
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
    const impactText = helpContext && typeof helpContext.impact === "string" && helpContext.impact.trim()
      ? helpContext.impact.trim()
      : null;
    return {
      tagLabel,
      capabilityLabel,
      scopePoints,
      ifApproved: impactText
        ?? "同意后，系统仅为当前这一精确工作放行单次执行授权，不会向其他任务或阶段外溢。",
      ifDeclined: "拒绝后，本次高风险单次工作不会启动；研究团队会读取你的意见并可改用安全替代方案继续推进。",
      reviewLead: "点击“接受”后仍会弹出二次审阅确认窗口；只有在你明确确认后才会签发本次单次授权。",
    };
  }

  // General capability_authorization (meta-research/root-human-request-capability-scope/v1):
  // surface only fields actually provided by backend without fabricating missing bounds.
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
    tagLabel,
    capabilityLabel,
    scopePoints,
    ifApproved: "同意后，系统将按本次请求界定的专项能力范围放行，供当前研究流程继续推进。",
    ifDeclined: "拒绝后，系统不会授予该项专项能力；研究团队将依据你的说明调整后续方案。",
    reviewLead: "点击“接受”后仍会弹出二次审阅确认窗口；只有在你明确确认后才会签发本次专项能力授权。",
  };
}

function HumanResponseReview({ request, response, pending, onClose, onConfirm }: {
  request: HumanRequestItem; response: HumanRequestResponseBody; pending: boolean;
  onClose: () => void; onConfirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const element = dialog.current;
    element?.showModal();
    return () => { element?.close(); opener?.focus({ preventScroll: true }); };
  }, []);
  const authSummary = response.facts?.authorization
    ? describeHighRiskAuthorization(response.facts.authorization, request)
    : null;
  return <dialog ref={dialog} className="hc-response-review workspace-modal" aria-label="审阅正式回应"
    onCancel={event => { event.preventDefault(); event.stopPropagation(); onClose(); }}
    onKeyDown={event => { if (event.key === "Escape") event.stopPropagation(); }}>
    <header><h3>审阅正式回应</h3><button type="button" disabled={pending} onClick={onClose}>返回编辑</button></header>
    <p className="hc-review-obligation">{request.obligation}</p>
    <dl><dt>回应决定</dt><dd>{response.decision === "provided" ? "同意并提交回应" : response.decision === "declined" ? "拒绝此请求" : "暂缓处理"}</dd>
      <dt>附加说明</dt><dd>{response.note || "未填写补充说明"}</dd></dl>
    {authSummary ? (
      <section className="hc-auth-summary-card" aria-label="本次授权范围与后果">
        <div className="hc-auth-summary-head">
          <span className="hc-auth-tag">{authSummary.tagLabel}</span>
          <b>{authSummary.capabilityLabel}</b>
        </div>
        <ul className="hc-auth-scope-list">
          {authSummary.scopePoints.map((point, index) => <li key={index}>{point}</li>)}
        </ul>
        <p className="hc-auth-consequence"><b>确认同意后：</b>{authSummary.ifApproved}</p>
        <p className="hc-auth-consequence"><b>若返回改选拒绝：</b>{authSummary.ifDeclined}</p>
        <details className="tech-details-fold">
          <summary>技术详情</summary>
          <p className="hc-tech-ref-line">请求标识：<code>{request.request_ref}</code> · 修订 <span className="tabular-nums">{request.revision}</span></p>
          <pre>{JSON.stringify(response.facts.authorization, null, 2)}</pre>
        </details>
      </section>
    ) : (
      <details className="tech-details-fold">
        <summary>技术详情</summary>
        <p className="hc-tech-ref-line">请求标识：<code>{request.request_ref}</code> · 修订 <span className="tabular-nums">{request.revision}</span></p>
      </details>
    )}
    {isRecord(response.facts.time_budget_decision) && <section className="hc-auth-summary-card"><b>本次明确批准</b><p>
      {typeof response.facts.time_budget_decision.additional_seconds === "number"
        ? `增加 ${durationLabel(response.facts.time_budget_decision.additional_seconds)}`
        : response.facts.time_budget_decision.total_seconds == null ? "不设固定截止"
        : `新的总时长 ${durationLabel(Number(response.facts.time_budget_decision.total_seconds))}`}
      。已用时间和申请等候消耗继续保留。</p></section>}
    {isRecord(response.facts.time_budget_decision) && typeof response.facts.time_budget_decision.confirmed_remaining_seconds === "number" && <section className="hc-auth-summary-card">
      <b>确认当前剩余 {durationLabel(response.facts.time_budget_decision.confirmed_remaining_seconds)}</b>
      <p>{String(response.facts.time_budget_decision.correction_reason)}</p><p>保留原计时证据，并记录这次人工校正。</p>
    </section>}
    {response.materials?.map((material, index) => material.kind === "server_reference" ? <p key={index}>
      {material.selection.server.hostname} · {material.selection.absolute_path}<br />{material.selection.description}
    </p> : null)}
    <p className="hc-review-footer-note">确认后将把你的决定交回当前研究流程，并由系统核对推进。</p>
    <div className="hc-review-footer-actions">
      <button type="button" className="hc-review-back" disabled={pending} onClick={onClose}>返回修改</button>
      <button type="button" className="hc-submit" disabled={pending} onClick={onConfirm}>{pending ? "正在提交…" : "确认提交回应"}</button>
    </div>
  </dialog>;
}

function RequestIntro({ children }: { children: ReactNode }) {
  return <section className="hc-request-intro"><small>你现在需要</small>{children}</section>;
}

function TimeExtensionReceipt({ request }: { request: HumanRequestItem }) {
  const latest = request.responses?.at(-1);
  if (!latest) return <p>预算调整请求待处理，当前规划参考保持不变；预算本身不限制继续研究。</p>;
  const approval = isRecord(latest.time_budget_approval) ? latest.time_budget_approval : null;
  const resumed = request.direct_waiters?.some(waiter => waiter.resume_validation?.consumption != null);
  return <section aria-label="延时处理结果">
    <p><b>{approval ? "预算已生效" : latest.decision === "declined" ? "已明确拒绝延时，预算保持不变"
      : latest.decision === "deferred" ? "已暂缓决定，预算保持不变" : "回应已记录，尚无预算生效回执"}</b></p>
    <p>{resumed ? "研究流程已收到并处理该回应；后续进展请查看研究时间线。" : "尚未确认研究已恢复。"}</p>
    {approval && <details><summary>查看预算变更回执</summary><pre>{JSON.stringify(approval, null, 2)}</pre></details>}
  </section>;
}

function TimeExtensionForm({ request, note, setNote, submit, disabled }: {
  request: HumanRequestItem; note: string; setNote: (value: string) => void; submit: SubmitResponse; disabled: boolean;
}) {
  const condition = request.target_assertion?.condition;
  const extension = isRecord(condition) && isRecord(condition.time_extension) ? condition.time_extension : {};
  const revision = typeof extension.budget_revision === "string" ? extension.budget_revision : null;
  const requested = typeof extension.requested_additional_seconds === "number" ? String(extension.requested_additional_seconds / 3600) : "";
  const [hours, setHours] = usePageDraft(`hr-time-hours:${request.request_ref}`, requested);
  const [mode, setMode] = usePageDraft<"additional" | "total" | "unlimited">(`hr-time-mode:${request.request_ref}`, "additional");
  const [correct, setCorrect] = usePageDraft(`hr-time-correct:${request.request_ref}`, false);
  const [remaining, setRemaining] = usePageDraft(`hr-time-remaining:${request.request_ref}`, "");
  const [reason, setReason] = usePageDraft(`hr-time-reason:${request.request_ref}`, "");
  const seconds = Math.round(Number(hours) * 3600);
  const remainingSeconds = Math.round(Number(remaining) * 3600);
  const valid = (mode === "unlimited" || /^\d+(?:\.\d{1,2})?$/.test(hours) && Number.isSafeInteger(seconds)
    && (mode === "total" ? seconds >= 0 : seconds > 0))
    && (!correct || mode !== "unlimited" && /^\d+(?:\.\d{1,2})?$/.test(remaining)
      && Number.isSafeInteger(remainingSeconds) && remainingSeconds >= 0 && reason.trim().length > 0);
  return <section aria-label="正式决定研究延时">
    <p>选择新的规划参考并保留已用时间；达到、超出或暂不能准确核定预算本身不要求停止研究或申请延期。</p>
    <label>调整预算方式<select value={mode} disabled={disabled}
      onChange={event => setMode(event.currentTarget.value as typeof mode)}>
      <option value="additional">增加时长</option><option value="total">设置新的总时长</option><option value="unlimited">不设固定截止</option>
    </select></label>
    {mode !== "unlimited" && <label>{mode === "additional" ? "增加研究时间（小时）" : "新的总时长（小时）"}<input type="number" min={mode === "total" ? "0" : "0.01"} step="0.01" value={hours}
      disabled={disabled} onChange={event => setHours(event.currentTarget.value)} /></label>
    }
    {mode !== "unlimited" && <details><summary>缺少历史计时依据时，明确校正余额</summary>
      <label><input type="checkbox" checked={correct} disabled={disabled} onChange={event => setCorrect(event.currentTarget.checked)} />同时确认缺证后的当前剩余额度</label>
      {correct && <><label>确认当前剩余（小时）<input type="number" min="0" step="0.01" value={remaining}
        disabled={disabled} onChange={event => setRemaining(event.currentTarget.value)} /></label>
        <label>校正依据<textarea value={reason} maxLength={4000} disabled={disabled} onChange={event => setReason(event.currentTarget.value)} /></label></>}
    </details>}
    <label>延时处理说明（可选）<textarea value={note} maxLength={4000} disabled={disabled}
      onChange={event => setNote(event.currentTarget.value)} /></label>
    {!revision && <p role="alert">请求缺少预算修订依据，暂不能批准，请重新读取请求。</p>}
    <button type="button" disabled={disabled || !valid || !revision} onClick={() => void submit({
      time_budget_decision: { decision: "approve", expected_revision: revision,
        ...(mode === "additional" ? { additional_seconds: seconds } : { total_seconds: mode === "unlimited" ? null : seconds }),
        ...(correct && mode !== "unlimited" ? { confirmed_remaining_seconds: remainingSeconds, correction_reason: reason } : {}),
      },
    })}>{mode === "additional" ? "同意增加时间" : mode === "total" ? "同意新的总时长" : "同意不设固定截止"}</button>
    <button type="button" disabled={disabled} onClick={() => void submit({}, "declined")}>拒绝延时</button>
    <button type="button" disabled={disabled} onClick={() => void submit({}, "deferred")}>稍后决定</button>
  </section>;
}

function OptionalNote({
  value,
  onChange,
  placeholder,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  disabled?: boolean;
}) {
  return (
    <label className="hc-optional-note">
      <span><b>有自己的处理想法？只填这里也可以</b><em>备注 · 可选</em></span>
      <p>不需要先完成其他字段；核对时会判断是否还需补充。</p>
      <textarea value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} />
    </label>
  );
}

function LibraryForm({
  request,
  note,
  setNote,
  submit,
  disabled,
  workspacePath,
}: {
  request: HumanRequestItem;
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponse;
  disabled: boolean;
  workspacePath?: string;
}) {
  const [mode, setMode] = usePageDraft<"none" | "oa" | "material">(`hr-library-mode:${request.request_ref}`, "none");
  const [selection, setSelection] = usePageDraft<ServerMaterialSelection | null>(`hr-material:${request.request_ref}`, null);
  const acquisitionPaperId = typeof request.target_assertion?.acquisition_paper_id === "string"
    ? request.target_assertion.acquisition_paper_id
    : null;
  return (
    <>
      <RequestIntro>
        <h3>图书馆连接已失效</h3>
        <p>请恢复连接，或选择仅使用 OA、手动上传文献。登录仍在受控浏览器内完成。</p>
      </RequestIntro>
      <section className="hc-library-options" aria-label="图书馆访问恢复选项">
        <button type="button" disabled={disabled} onClick={() => void submit({ route: "institutional_browser_reconnected" })}>
          <i>推荐 · 重新检查</i><b>我已重连</b><small>提交后会重新检查当前访问路线。</small>
        </button>
        <button type="button" disabled={disabled} onClick={() => setMode("oa")}>
          <i>OA 替代</i><b>跳过，之后只用 OA</b><small>选择更窄的获取路线；无需申请额外权限。</small>
        </button>
        <button type="button" disabled={disabled} onClick={() => setMode("material")}>
          <i>提供全文</i><b>提供服务器文献来源</b><small>保存服务器原路径及说明，交回研究流程核对。</small>
        </button>
      </section>
      {mode === "oa" ? (
        <section className="hc-choice-panel">
          <h4>提交 OA-only 路线回应？</h4>
          <p>提交后系统会核对这条更窄的 OA 路线，不会建立新的授权。</p>
          {request.impact_preview ? <ImpactPreview preview={request.impact_preview} /> : (
            <p className="hc-preview-missing">影响说明尚未提供，因此这里只记录你的选择，不会自动授权。</p>
          )}
          <button type="button" disabled={disabled} onClick={() => void submit({ route: "oa_only" })}>提交 OA 路线回应</button>
        </section>
      ) : null}
      {mode === "material" ? (
        <section className="hc-choice-panel">
          <MaterialPicker selection={selection} setSelection={setSelection} disabled={disabled} initialPath={workspacePath} />
          <p>提交后会将原始文件位置交给研究流程按需读取，文件仍保留在原服务器路径，不会额外复制。</p>
          <button type="button" disabled={disabled} onClick={() => void submit(
            { route: "provided_material", ...(acquisitionPaperId ? { acquisition_paper_id: acquisitionPaperId } : {}) },
            "provided",
            {
              selection,
            },
          )}>提交全文来源回应</button>
        </section>
      ) : null}
      <section className="hc-optional-note hc-library-note">
        <label>
          <span><b>有自己的处理想法？只填这里也可以</b><em>备注 · 可选</em></span>
          <p>不用选择上面的恢复路线。写下希望暂停、改用其他来源或之后再处理，然后直接提交。</p>
          <textarea
            value={note}
            disabled={disabled}
            onChange={(event) => setNote(event.target.value)}
            placeholder="例如：先暂停这篇；或者改为向作者索取全文。"
          />
        </label>
        <footer>
          <small>这会提交回应，不会直接判定请求已满足。</small>
          <button type="button" disabled={disabled} onClick={() => void submit({}, "deferred")}>提交这条想法</button>
        </footer>
      </section>
    </>
  );
}

function NaturalLanguageMaterialForm({
  request,
  note,
  setNote,
  submit,
  disabled,
  workspacePath,
}: {
  request: HumanRequestItem;
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponse;
  disabled: boolean;
  workspacePath?: string;
}) {
  const [selection, setSelection] = usePageDraft<ServerMaterialSelection | null>(`hr-material:${request.request_ref}`, null);
  const condition = isRecord(request.target_assertion?.condition)
    ? request.target_assertion.condition
    : {};
  const guidanceAssetRef = documentText(condition, "guidance_asset_ref");
  return (
    <>
      <section className="hc-request-section">
        <header>
          <b>你的回应</b>
          <small>自然语言、文件、文件夹或服务器原路径</small>
          {guidanceAssetRef ? (
            <a
              className="hc-protocol-download"
              href={`/api/v1/research-assets/${encodeURIComponent(guidanceAssetRef)}/content`}
              download
            >
              下载参考材料 ↓
            </a>
          ) : null}
        </header>
        <div className="hc-return-fields">
          <label className="full">
            自然语言回应 · 可选
            <textarea
              aria-label="自然语言回应"
              value={note}
              disabled={disabled}
              onChange={(event) => setNote(event.target.value)}
              placeholder="写下结果、拒绝、限制或建议的替代路线。"
            />
          </label>
          <MaterialPicker selection={selection} setSelection={setSelection} disabled={disabled} initialPath={workspacePath} />
        </div>
        <p className="hc-asset-boundary">提交后会将回应与原始文件位置交给研究流程按需读取，文件仍保留在原服务器路径，不会额外复制。</p>
      </section>
      <button className="hc-submit" type="button" disabled={disabled} onClick={() => void submit(
        {},
        "provided",
        {
          selection,
        },
      )}>提交</button>
    </>
  );
}

function PermissionForm({
  request,
  commands,
  authorizations,
  note,
  setNote,
  submit,
  disabled,
  onChanged,
  reviewAuthorization,
}: {
  request: HumanRequestItem;
  commands: HumanCommand[];
  authorizations: HumanCapabilityAuthorization[];
  note: string;
  setNote: (value: string) => void;
  submit: SubmitResponse;
  disabled: boolean;
  onChanged: () => void;
  reviewAuthorization: (action: () => Promise<void>) => void;
}) {
  const [recordedCommand, setRecordedCommand] = useState<HumanCommand | null>(null);
  const [recordedAuthorization, setRecordedAuthorization] = useState<HumanCapabilityAuthorization | null>(null);
  const [authorizationPending, setAuthorizationPending] = useState(false);
  const [authorizationError, setAuthorizationError] = useState<string | null>(null);
  const accepting = useRef(false);
  const authorization = request.required_authorization ?? {};
  const authorizationScope = isRecord(authorization.scope)
    ? authorization.scope
    : {};
  const scopeSignature = stringify(authorizationScope);
  const targetSpecHash = typeof authorizationScope.target_spec_hash === "string"
    ? authorizationScope.target_spec_hash
    : "";
  const capability = typeof authorization.capability === "string"
    ? authorization.capability
    : "";
  const commandScopeRef = `human_request:${request.request_ref}`;
  const projectedCommand = [...commands].reverse().find((item) =>
    item.scope_ref === commandScopeRef
      && item.draft.command_kind === "capability_authorization"
      && item.draft.payload.capability === capability
      && item.draft.payload.decision === "granted"
      && stringify(item.draft.payload.scope) === stringify(authorizationScope),
  ) ?? null;
  // The snapshot can lag behind an API response. Keep the exact command that
  // advanced locally instead of replacing it with an older projected draft.
  const command = recordedCommand ?? projectedCommand;
  const projectedAuthorization = authorizations.find((item) =>
    item.confirmation_receipt_ref === command?.confirmation_receipt?.receipt_ref
      && item.decision === "granted"
      && item.is_current !== false
      && stringify(item.requirement) === stringify(authorization),
  ) ?? null;
  const authorizationReceipt = projectedAuthorization ?? (
    recordedAuthorization && !authorizations.some((item) =>
      item.receipt_ref === recordedAuthorization.receipt_ref && item.is_current === false,
    ) ? recordedAuthorization : null
  );
  const preview = command?.impact_preview;

  useEffect(() => {
    setRecordedCommand(null);
    setRecordedAuthorization(null);
    setAuthorizationPending(false);
    setAuthorizationError(null);
    accepting.current = false;
  }, [request.request_ref, scopeSignature, targetSpecHash]);

  const rememberCommand = (result: HumanCommand): HumanCommand => {
    if (
      result.scope_ref !== commandScopeRef
      || result.draft.command_kind !== "capability_authorization"
      || result.draft.payload.capability !== capability
      || result.draft.payload.decision !== "granted"
      || stringify(result.draft.payload.scope) !== stringify(authorizationScope)
    ) throw new ProductError("capability_authorization_command_invalid");
    setRecordedCommand(result);
    return result;
  };

  const accept = async () => {
    if (accepting.current || disabled || !capability) return;
    accepting.current = true;
    setAuthorizationPending(true);
    setAuthorizationError(null);
    try {
      let current = command ? rememberCommand(command) : null;
      let receipt = authorizationReceipt;
      if (!receipt) {
        if (!current) {
          current = rememberCommand(await createHumanCommand(commandScopeRef, {
            command_kind: "capability_authorization",
            payload: { capability, decision: "granted", scope: authorizationScope },
          }));
        }
        if (!current.confirmation_receipt) {
          const basis = current.impact_preview;
          if (basis?.status !== "current"
            || basis.draft_revision !== current.draft_revision
            || basis.draft_hash !== current.draft_hash) {
            current = rememberCommand(await previewHumanCommand(current));
          }
          // The user's Accept click is the confirmation. The service still
          // binds its receipt to the exact current draft and Owner preview.
          current = rememberCommand(await confirmHumanCommand(current));
        }
        receipt = await authorizeHumanCommand(current);
      }
      if (receipt.decision !== "granted"
        || receipt.is_current === false
        || stringify(receipt.requirement) !== stringify(authorization)
        || !current?.confirmation_receipt
        || receipt.confirmation_receipt_ref !== current.confirmation_receipt.receipt_ref) {
        throw new ProductError("capability_authorization_invalid");
      }
      // Retain the issued receipt if response delivery fails; a retry only
      // delivers that same response through the existing idempotent recovery.
      setRecordedAuthorization(receipt);
      await submit({ authorization_receipt_ref: receipt.receipt_ref }, "provided", undefined, true);
    } catch (caught) {
      const code = reasonCode(caught);
      const stale = humanRequestScopeStale(code, caught)
        || code.includes("target_spec_hash")
        || code === "capability_authorization_command_invalid";
      if (stale) {
        setRecordedCommand(null);
        setRecordedAuthorization(null);
      }
      setAuthorizationError(stale
        ? "任务已更新，正在刷新当前待办，请在更新后重新选择。"
        : `接受未完成 · ${code}。可再次点击“接受”重试。`);
      onChanged();
    } finally {
      accepting.current = false;
      setAuthorizationPending(false);
    }
  };

  const authDescription = describeHighRiskAuthorization(authorization, request);
  return (
    <>
      <section className="hc-auth-summary-card" aria-label="授权范围与操作后果说明">
        <div className="hc-auth-summary-head">
          <span className="hc-auth-tag">{authDescription.tagLabel}</span>
          <b>{authDescription.capabilityLabel}</b>
        </div>
        <ul className="hc-auth-scope-list">
          {authDescription.scopePoints.map((point, idx) => <li key={idx}>{point}</li>)}
        </ul>
        <p className="hc-auth-consequence"><b>同意后：</b>{authDescription.ifApproved}</p>
        <p className="hc-auth-consequence"><b>拒绝后：</b>{authDescription.ifDeclined}</p>
        {Object.keys(authorization).length > 0 ? (
          <details className="tech-details-fold">
            <summary>技术详情</summary>
            <pre>{JSON.stringify(authorization, null, 2)}</pre>
          </details>
        ) : null}
      </section>
      <p className="hc-permission-summary">{authDescription.reviewLead}</p>
      <div className="hc-permission-actions" aria-busy={authorizationPending || disabled}>
        <button type="button" className="allow" disabled={disabled || authorizationPending || !capability} onClick={() => reviewAuthorization(accept)}>
          {authorizationPending ? "正在提交…" : "接受"}
        </button>
        <button type="button" disabled={disabled || authorizationPending} onClick={() => void submit({}, "declined")}>拒绝</button>
        <button type="button" disabled={disabled || authorizationPending} onClick={() => void submit({}, "deferred")}>稍后处理</button>
      </div>
      {authorizationError ? <p className="hc-response-boundary hc-response-boundary--warning" data-receipt-tone="warning" role="alert">{authorizationError}</p> : null}
      {!capability ? <p className="hc-response-boundary hc-response-boundary--warning" data-receipt-tone="warning">授权范围尚未提供，暂时无法接受。</p> : null}
      <details className="hc-permission-note">
        <summary>添加备注（可选）</summary>
        <OptionalNote value={note} disabled={disabled || authorizationPending} onChange={setNote} placeholder="写下限制、疑问或建议的替代方案。" />
      </details>
      {request.impact_preview ? <ImpactPreview preview={request.impact_preview} /> : preview ? (
        <details className="hc-permission-note">
          <summary>查看影响说明（可选）</summary>
          <div className="lumen-owner-previews">
            {preview.owner_previews.map((owner) => (
              <section key={owner.digest}>
                <b>会发生</b><p>{owner.will_happen.join("；")}</p>
                <b>不会发生</b><p>{owner.will_not_happen.join("；")}</p>
                <b>风险与失效条件</b><p>{[...owner.risks, ...owner.stale_conditions].join("；")}</p>
              </section>
            ))}
          </div>
        </details>
      ) : null}
    </>
  );
}
