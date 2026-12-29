import * as React from "react";
import {
  ArrowDown,
  BellDot,
  FolderOpen,
  History,
  PanelRightClose,
  Plus,
  Sparkles,
  X,
} from "lucide-react";
import {
  ProductError,
  startNewCompanionSession,
  type CompanionSessionSwitch,
  type HumanCapabilityAuthorization,
  type HumanRequestItem,
} from "@/api";
import type { CompanionWorkspaceProps } from "@/app/types";
import { useSmoothFollowScroll } from "@/useSmoothFollowScroll";
import { Badge, Button, ProgressBar } from "@/design-system/ui";
import { HUMAN_REQUEST_KIND_META, MetaTrace } from "@/design-system/mr";
import {
  adaptSingleActiveSessionSeam,
  buildQuestionViewContext,
  extractScopeRefs,
  findCommandAuthorization,
  findGoalAlignmentForConstraint,
  findQuestionByRef,
  humanizeCompanionError,
  isAgentProposalPending,
  isCommandResolved,
  isMessagePending,
  messageBody,
  optimisticMessageIsProjected,
  optimisticReplyIsProjected,
  optimisticTurnIsProjected,
  questIdentity,
  type OptimisticCompanionMessage,
} from "./companionAdapters";
import {
  BroadResearchAuthorizationCard,
  CommandDraftCard,
  ResearchControlDraftComposer,
} from "./CommandDraftCard";
import { CompanionComposer } from "./CompanionComposer";
import { CompanionFilesDrawer } from "./CompanionFilesDrawer";
import { CompanionMessageStream } from "./CompanionMessageStream";
import { GuidanceProposalCard } from "./GuidanceProposalCard";
import { SoftConstraintCard } from "./SoftConstraintCard";

function emptyStateCopy(
  ready: boolean,
  hasScope: boolean,
  hasProjectionError: boolean,
): { heading: string; body: string } {
  if (hasProjectionError) {
    return {
      heading: "本地连接暂不可用",
      body: "研究状态尚未返回；页面保持原样，服务恢复后可以继续对话与审阅。",
    };
  }
  if (!ready) {
    return {
      heading: "正在读取研究上下文",
      body: "上下文载入后即可发送消息，期间不会覆盖或丢失既有研究记录。",
    };
  }
  if (!hasScope) {
    return {
      heading: "研究空间已就绪",
      body: "创建 Quest 后即可在此核对研究进展、起草研究指导或上传补充材料。",
    };
  }
  return {
    heading: "跟随当前研究",
    body: "可以随时提问核对证据、讨论下一步方向；需要下发指导或附带材料时，切换底部「指导与材料」即可。",
  };
}

function requestScopeSummary(request: HumanRequestItem): string {
  return request.direct_waiters?.some((waiter) => waiter.wait_scope === "quest")
    ? "影响整个研究"
    : "仅影响相关工作";
}

export function CompanionPane({
  data,
  stillMotion,
  focusedQuestionRef,
  focusedQuestionTitle,
  onClearFocusedQuestion,
  onOpenHumanRequests,
  onCollapse,
  onToast,
}: CompanionWorkspaceProps) {
  const snapshot = data.snapshot;
  const collaboration = snapshot?.human_collaboration;
  const companion = collaboration?.companion;
  const researchControl = snapshot?.research_control;
  const ready = companion?.status === "ready";
  const scopeRef = companion?.scope_ref ?? null;
  const canSend = ready && Boolean(scopeRef);

  const [filesOpen, setFilesOpen] = React.useState(false);
  const [switchingSession, setSwitchingSession] = React.useState(false);
  const [switchedSession, setSwitchedSession] =
    React.useState<CompanionSessionSwitch | null>(null);
  const [switchError, setSwitchError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);
  const switchingRef = React.useRef(false);

  const [optimisticMessages, setOptimisticMessages] = React.useState<
    OptimisticCompanionMessage[]
  >([]);
  const optimisticSeqRef = React.useRef(0);
  const [guidanceHistoryOpen, setGuidanceHistoryOpen] = React.useState(false);
  const [operationHistoryOpen, setOperationHistoryOpen] = React.useState(false);
  const scrollContainerRef = React.useRef<HTMLDivElement | null>(null);

  const optimisticGeneration =
    switchedSession &&
    scopeRef &&
    switchedSession.scope_ref === scopeRef
      ? switchedSession.native_session_generation
      : null;

  const sessionSeam = React.useMemo(
    () => adaptSingleActiveSessionSeam(companion, optimisticGeneration),
    [companion, optimisticGeneration],
  );

  const sessionBusy = !sessionSeam.canStartNewSession && canSend;

  const handleRefresh = React.useCallback(() => {
    void data.reloadSnapshot();
  }, [data.reloadSnapshot]);

  const handleStartNewSession = React.useCallback(async () => {
    if (!scopeRef || switchingRef.current) return;
    if (!sessionSeam.canStartNewSession) {
      throw new ProductError("companion_session_busy");
    }
    switchingRef.current = true;
    setSwitchingSession(true);
    setSwitchError(null);
    try {
      const switched = await startNewCompanionSession(scopeRef);
      setSwitchedSession(switched);
      onToast?.(
        `已开启新对话（会话 ${switched.native_session_generation}），工作空间与历史记录保持保留。`,
        "committed",
      );
      handleRefresh();
    } catch (caught) {
      const humanized = humanizeCompanionError(
        caught,
        "开启新对话未能完成，当前对话与工作空间未受影响。",
      );
      setSwitchError(humanized);
      throw caught;
    } finally {
      switchingRef.current = false;
      setSwitchingSession(false);
    }
  }, [scopeRef, sessionSeam.canStartNewSession, onToast, handleRefresh]);

  // Reset per-scope collapsed states when switching active quest scope
  React.useEffect(() => {
    setGuidanceHistoryOpen(false);
    setOperationHistoryOpen(false);
    setSwitchError(null);
  }, [scopeRef]);

  // Real projected messages for current scope (excluding human_request modal threads)
  const messages = React.useMemo(() => {
    if (!scopeRef || !companion?.messages) return [];
    return companion.messages.filter(
      (item) =>
        item.scope_ref === scopeRef &&
        item.view_context?.kind !== "human_request",
    );
  }, [companion?.messages, scopeRef]);

  // Clear optimistic entries once both user message and assistant reply appear in projection
  const optimisticProjectionKey = optimisticMessages
    .map((m) => `${m.localRef}:${m.interactionRef ?? "pending"}`)
    .join("|");
  React.useEffect(() => {
    setOptimisticMessages((current) => {
      const remaining = current.filter(
        (item) => !optimisticTurnIsProjected(item, messages),
      );
      return remaining.length === current.length ? current : remaining;
    });
  }, [messages, optimisticProjectionKey]);

  const visibleOptimisticMessages = React.useMemo(
    () =>
      optimisticMessages.filter(
        (item) =>
          item.scopeRef === scopeRef &&
          !optimisticMessageIsProjected(item, messages),
      ),
    [optimisticMessages, scopeRef, messages],
  );

  const unprojectedReplies = React.useMemo(
    () =>
      optimisticMessages.filter(
        (item) =>
          item.scopeRef === scopeRef &&
          !optimisticReplyIsProjected(item, messages),
      ),
    [optimisticMessages, scopeRef, messages],
  );

  const handleOptimisticSend = React.useCallback(
    async (
      content: string,
      executor: () => Promise<Record<string, unknown>>,
    ) => {
      if (!scopeRef) return;
      const localRef = optimisticSeqRef.current + 1;
      optimisticSeqRef.current = localRef;
      const matchingCount = messages.filter(
        (item) =>
          item.role === "user" &&
          item.scope_ref === scopeRef &&
          messageBody(item) === content,
      ).length;

      const optimisticEntry: OptimisticCompanionMessage = {
        localRef,
        scopeRef,
        content,
        interactionRef: null,
        matchingProjectedMessagesAtSend: matchingCount,
        status: "sending",
      };

      setOptimisticMessages((prev) => [...prev, optimisticEntry]);
      try {
        const queued = await executor();
        const interactionRef =
          typeof queued.interaction_ref === "string"
            ? queued.interaction_ref
            : null;
        setOptimisticMessages((prev) =>
          prev.map((item) =>
            item.localRef === localRef
              ? { ...item, interactionRef, status: "queued" }
              : item,
          ),
        );
        handleRefresh();
      } catch (caught) {
        setOptimisticMessages((prev) =>
          prev.filter((item) => item.localRef !== localRef),
        );
        throw caught;
      }
    },
    [scopeRef, messages, handleRefresh],
  );

  // Scoped projections: proposals, commands, constraints, authorizations, open human requests
  const allProposals = React.useMemo(
    () =>
      scopeRef && companion?.agent_proposals
        ? companion.agent_proposals.filter(
            (item) =>
              item.scope_ref === scopeRef && item.status !== "dismissed",
          )
        : [],
    [companion?.agent_proposals, scopeRef],
  );
  const pendingProposals = React.useMemo(
    () => allProposals.filter(isAgentProposalPending),
    [allProposals],
  );
  const resolvedProposals = React.useMemo(
    () => allProposals.filter((item) => !isAgentProposalPending(item)),
    [allProposals],
  );

  const allConstraints = React.useMemo(
    () =>
      scopeRef && companion?.soft_constraints
        ? companion.soft_constraints.filter((item) => item.scope_ref === scopeRef)
        : [],
    [companion?.soft_constraints, scopeRef],
  );
  const activeConstraints = React.useMemo(
    () => allConstraints.filter((item) => item.status === "active"),
    [allConstraints],
  );
  const withdrawnConstraints = React.useMemo(
    () => allConstraints.filter((item) => item.status !== "active"),
    [allConstraints],
  );

  const allCommands = React.useMemo(
    () =>
      collaboration?.commands.items.filter(
        (item) =>
          (item.scope_ref === scopeRef ||
            item.scope_ref === "runtime:telemetry") &&
          ["capability_authorization", "research_control"].includes(
            item.draft.command_kind,
          ),
      ) ?? [],
    [collaboration?.commands.items, scopeRef],
  );
  const pendingCommands = React.useMemo(
    () =>
      allCommands.filter(
        (cmd) =>
          !isCommandResolved(cmd, findCommandAuthorization(cmd, collaboration)),
      ),
    [allCommands, collaboration],
  );
  const completedCommands = React.useMemo(
    () =>
      allCommands.filter((cmd) =>
        isCommandResolved(cmd, findCommandAuthorization(cmd, collaboration)),
      ),
    [allCommands, collaboration],
  );

  const broadResearchAuthorizations = React.useMemo(() => {
    if (!scopeRef || !collaboration?.commands.authorizations) return [];
    const matching = collaboration.commands.authorizations.filter(
      (item) =>
        item.scope_ref === scopeRef &&
        item.authorization_kind === "broad_research" &&
        item.is_current !== false,
    );
    const latest = matching.reduce<HumanCapabilityAuthorization | null>(
      (acc, item) => (!acc || item.created_at >= acc.created_at ? item : acc),
      null,
    );
    return latest?.decision === "granted" &&
      latest.effective_decision !== "revoked"
      ? [latest]
      : [];
  }, [collaboration?.commands.authorizations, scopeRef]);

  const attentionRequest = React.useMemo(() => {
    if (!scopeRef || !collaboration?.human_requests.items) return null;
    const questId = questIdentity(scopeRef);
    const openForQuest = collaboration.human_requests.items.filter(
      (item) =>
        item.status === "open" &&
        Boolean(item.quest_ref) &&
        questIdentity(item.quest_ref) === questId,
    );
    return (
      openForQuest.find((item) =>
        item.direct_waiters?.some((w) => w.wait_scope === "quest"),
      ) ??
      openForQuest[0] ??
      null
    );
  }, [collaboration?.human_requests.items, scopeRef]);

  const goalAlignment =
    snapshot?.research_space.current_quest.guidance_alignment ?? [];
  const questions =
    snapshot?.question_tree?.status === "ready"
      ? snapshot.question_tree.items
      : [];

  const matchedFocusedQuestion = React.useMemo(
    () => findQuestionByRef(snapshot, focusedQuestionRef),
    [snapshot, focusedQuestionRef],
  );
  const questionViewContext = React.useMemo(
    () => buildQuestionViewContext(matchedFocusedQuestion),
    [matchedFocusedQuestion],
  );
  const scopeRefs = React.useMemo(
    () =>
      extractScopeRefs(
        data,
        scopeRef,
        focusedQuestionRef,
        focusedQuestionTitle,
      ),
    [data, scopeRef, focusedQuestionRef, focusedQuestionTitle],
  );

  const anyStreaming =
    messages.some((m) => isMessagePending(m.status)) ||
    unprojectedReplies.length > 0;

  const filesRefreshKey = `${sessionSeam.currentGeneration}:${messages
    .filter((m) => m.role === "assistant" && m.status === "completed")
    .map((m) => m.message_ref ?? "")
    .join(":")}`;

  const draftKey = `${scopeRef ?? "none"}:${focusedQuestionRef ?? "quest"}`;

  const lastStreamKey =
    unprojectedReplies.at(-1)?.localRef ??
    visibleOptimisticMessages.at(-1)?.localRef ??
    messages.at(-1)?.message_ref ??
    messages.at(-1)?.created_at ??
    (messages.length > 0 ? messages.length : null);

  const { handleScroll, hasUnseen, jumpToLatest } = useSmoothFollowScroll({
    logRef: scrollContainerRef,
    streamKey: scopeRef ?? "none",
    itemCount:
      messages.length +
      visibleOptimisticMessages.length +
      unprojectedReplies.length,
    lastKey: lastStreamKey,
    enabled: true,
  });

  const emptyCopy = emptyStateCopy(
    ready,
    Boolean(scopeRef),
    Boolean(data.projectionError),
  );

  const resolvedHistoryCount =
    resolvedProposals.length + withdrawnConstraints.length;

  return (
    <div
      data-testid="pane-companion"
      data-shell-region="companion"
      className="sticky top-[54px] flex h-[calc(100vh-54px)] min-h-0 w-full flex-col overflow-hidden min-w-0"
    >
      {/* Header: Brand Orb + Session Generation + Honest New Conversation + Files + Collapse */}
      <header className="shrink-0 border-b border-[#E5E6F4] bg-white/70 px-3.5 py-2.5 backdrop-blur-[6px] space-y-2">
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="mr-lumen-orb inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full">
              <MetaTrace
                variant="assistant"
                active={anyStreaming && !stillMotion}
                working={anyStreaming}
                className="h-5 w-5"
              />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 min-w-0">
                <h2 className="m-0 text-[14px] leading-[1.35] font-semibold text-mr-ink truncate">
                  研究助手
                </h2>
                {!ready ? <Badge tone="neutral">暂不可用</Badge> : null}
              </div>
              <div className="text-[12px] leading-[1.3] text-mr-ink-muted truncate">
                {scopeRefs.questionTitle || data.activeQuestTitle}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <Button
              variant="outline"
              size="sm"
              data-testid="companion-new-session-btn"
              disabled={!sessionSeam.canStartNewSession || switchingSession}
              loading={switchingSession}
              loadingText="切换中…"
              title={
                !canSend
                  ? "当前无可用研究会话"
                  : sessionBusy
                    ? "还有消息在执行或排队，请等待结束后再开启新对话"
                    : "开启新的原生会话（保留同一工作空间与旧对话回看）"
              }
              onClick={() => {
                void handleStartNewSession().catch(() => undefined);
              }}
              className="h-7 px-2 text-[12px]"
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>新建对话</span>
            </Button>

            {ready && scopeRef ? (
              <Button
                variant={filesOpen ? "secondary" : "ghost"}
                size="sm"
                onClick={() => setFilesOpen((prev) => !prev)}
                aria-label="助手文件"
                aria-expanded={filesOpen}
                title="查看或下载研究助手工作空间文件"
                className="h-7 w-7 p-0"
              >
                <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            ) : null}

            {onCollapse ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={onCollapse}
                aria-label="隐藏研究助手"
                title="隐藏研究助手"
                className="h-7 w-7 p-0"
              >
                <PanelRightClose className="h-4 w-4" aria-hidden="true" />
              </Button>
            ) : null}
          </div>
        </div>

        {/* Honest Single-Session State Indicator (with CompanionSessionListSeam generation history) */}
        {ready ? (
          <details
            data-testid="companion-session-state"
            className="rounded-[10px] border border-[#E5E6F4] bg-white/80 px-2.5 py-1.5 text-[12px]"
          >
            <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-mr-ink-secondary hover:text-mr-accent-fg-soft">
              <span className="font-mono font-medium mr-tabular truncate">
                {switchingSession
                  ? "正在准备新会话…"
                  : `会话 ${sessionSeam.currentGeneration} · ${sessionSeam.currentNativeSessionRef ? "已启动" : "等待首条消息启动"}`}
              </span>
              {sessionBusy ? (
                <Badge tone="caution">处理中</Badge>
              ) : (
                <span className="text-[12px] text-mr-ink-muted shrink-0">
                  会话详情
                </span>
              )}
            </summary>

            <div className="mt-2 space-y-1.5 border-t border-mr-divider pt-2 text-[12px] text-mr-ink-secondary">
              <p className="m-0 leading-[1.45]">
                同一研究工作空间持续保留；点击「+ 新建对话」或输入{" "}
                <code className="font-mono">/new</code>{" "}
                开启新原生会话，旧对话仍可在对话流中回看。
              </p>

              {sessionBusy ? (
                <p
                  role="status"
                  className="m-0 rounded-[8px] bg-mr-caution-bg px-2 py-1 text-mr-caution-fg"
                >
                  还有消息在执行或排队，请等待结束后再开启新对话。
                </p>
              ) : null}

              {sessionSeam.workspacePath || sessionSeam.workspaceRef ? (
                <div>
                  <span className="text-mr-ink-muted">工作空间：</span>
                  <code className="break-all font-mono text-[12px] text-mr-ink">
                    {sessionSeam.workspacePath ?? sessionSeam.workspaceRef}
                  </code>
                </div>
              ) : null}

              {sessionSeam.currentNativeSessionRef ? (
                <div>
                  <span className="text-mr-ink-muted">当前原生会话：</span>
                  <code className="break-all font-mono text-[12px] text-mr-ink">
                    {sessionSeam.currentNativeSessionRef}
                  </code>
                </div>
              ) : null}

              {sessionSeam.entries.length > 0 ? (
                <div className="space-y-1 pt-0.5">
                  <div className="text-mr-ink-muted">
                    会话代次记录（当前为单活会话模式，历史仅作回看参考）：
                  </div>
                  <ul className="m-0 pl-4 space-y-0.5 font-mono text-[12px] text-mr-ink">
                    {sessionSeam.entries.map((entry) => (
                      <li key={entry.sessionId}>
                        会话 {entry.generation}
                        {entry.isCurrent ? "（当前）" : ""} ·{" "}
                        <code>{entry.nativeSessionRef ?? "尚未启动"}</code>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          </details>
        ) : null}

        {switchError ? (
          <div
            role="alert"
            className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-1.5 text-[12px] text-mr-blocker-fg space-y-1"
          >
            <div>{switchError.summary}</div>
            <details>
              <summary className="cursor-pointer font-medium">技术详情</summary>
              <code className="mt-1 block break-all font-mono text-[12px]">
                {switchError.code}
              </code>
            </details>
          </div>
        ) : null}
      </header>

      {/* Single-focus ultraviolet streaming beam */}
      {anyStreaming ? (
        <ProgressBar
          label="研究助手正在生成回复"
          indeterminate
          tone="accent"
          size="xs"
          flush
        />
      ) : null}

      {/* Shared Companion Files Drawer */}
      {ready && scopeRef ? (
        <CompanionFilesDrawer
          scopeRef={scopeRef}
          refreshKey={filesRefreshKey}
          open={filesOpen}
          onOpenChange={setFilesOpen}
          stillMotion={stillMotion}
        />
      ) : null}

      {/* Focused Question Context Chip */}
      {focusedQuestionRef ? (
        <div
          data-testid="companion-question-context"
          className="shrink-0 border-b border-[#E5E6F4] bg-mr-accent-soft/45 px-3.5 py-2 text-[12px]"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="inline-flex items-center gap-1 font-semibold text-mr-accent-fg-soft">
                <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>已关联子课题上下文</span>
              </div>
              <div className="font-semibold text-[13px] text-mr-ink truncate">
                {focusedQuestionTitle ??
                  matchedFocusedQuestion?.title ??
                  focusedQuestionRef}
              </div>
            </div>
            <button
              type="button"
              onClick={onClearFocusedQuestion}
              aria-label="清除子课题上下文"
              title="清除子课题上下文"
              className="rounded-full p-1 text-mr-ink-muted hover:bg-white/80 hover:text-mr-ink cursor-pointer shrink-0 transition-colors"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {matchedFocusedQuestion?.objective ? (
            <details className="mt-1 text-mr-ink-secondary">
              <summary className="cursor-pointer text-[12px] text-mr-ink-muted hover:text-mr-accent-fg-soft">
                查看子课题目标
              </summary>
              <p className="mt-1 mb-0 leading-[1.5]">
                {matchedFocusedQuestion.objective}
              </p>
            </details>
          ) : null}
        </div>
      ) : null}

      {/* Scrollable Live Message Stream + Real Proposals / Commands / Soft Constraints */}
      <div className="relative flex-1 min-h-0 flex flex-col">
        <div
          ref={scrollContainerRef}
          onScroll={handleScroll}
          aria-live="polite"
          className="lumen-chat mr-pane-scroll flex-1 min-h-0 overflow-y-auto px-3.5 py-3.5 space-y-3.5"
        >
          {/* Open Human Request Attention Banner */}
          {attentionRequest ? (
            <article className="rounded-[13px] border border-mr-caution-border bg-mr-caution-bg/90 p-2.5 text-[12px]">
              <details className="assistant-fold">
                <summary className="assistant-fold-summary flex cursor-pointer list-none items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="inline-flex items-center gap-1.5 font-semibold text-mr-caution-fg">
                      <BellDot className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>
                        需要你 · {requestScopeSummary(attentionRequest)}
                      </span>
                    </div>
                    <div className="font-semibold text-[13px] text-mr-ink">
                      {HUMAN_REQUEST_KIND_META[attentionRequest.kind].label}
                      需要你处理
                    </div>
                    {attentionRequest.obligation ? (
                      <p className="m-0 line-clamp-2 text-mr-ink-secondary">
                        {attentionRequest.obligation}
                      </p>
                    ) : null}
                  </div>
                </summary>
                <div className="assistant-fold-body mt-2 border-t border-mr-caution-border/70 pt-2 space-y-2">
                  <p className="m-0 text-mr-ink leading-[1.5]">
                    {attentionRequest.obligation}
                  </p>
                  <Button
                    size="sm"
                    variant="caution"
                    onClick={() => onOpenHumanRequests(attentionRequest.kind)}
                  >
                    查看请求
                  </Button>
                </div>
              </details>
            </article>
          ) : null}

          {/* Real Message Thread with Safe GFM Markdown & SSE Streaming */}
          <CompanionMessageStream
            ready={ready}
            scopeRef={scopeRef}
            messages={messages}
            optimisticMessages={visibleOptimisticMessages}
            unprojectedReplies={unprojectedReplies}
            emptyHeading={emptyCopy.heading}
            emptyBody={emptyCopy.body}
            onSettled={handleRefresh}
          />

          {/* Pending Agent Proposals (Guidance Confirmation + Operation Proposals) */}
          {ready && pendingProposals.length > 0 ? (
            <div className="space-y-2.5">
              {pendingProposals.map((proposal, index) => (
                <GuidanceProposalCard
                  key={proposal.proposal_ref ?? `proposal-${index}`}
                  proposal={proposal}
                  workspacePath={sessionSeam.workspacePath}
                  onChanged={handleRefresh}
                  onToast={onToast}
                />
              ))}
            </div>
          ) : null}

          {/* Pending Command Drafts (Preview -> Confirm -> Execute / Authorize) */}
          {ready && pendingCommands.length > 0 ? (
            <div className="space-y-2.5">
              {pendingCommands.map((command) => (
                <CommandDraftCard
                  key={command.intent_id}
                  command={command}
                  authorization={findCommandAuthorization(
                    command,
                    collaboration,
                  )}
                  onChanged={handleRefresh}
                  onResolved={() => setOperationHistoryOpen(true)}
                  onToast={onToast}
                />
              ))}
            </div>
          ) : null}

          {/* Active Soft Constraints (with Material Treatment Feedback & Withdraw) */}
          {ready && activeConstraints.length > 0 ? (
            <div className="space-y-2.5">
              {activeConstraints.map((constraint, index) => (
                <SoftConstraintCard
                  key={constraint.constraint_ref ?? `constraint-${index}`}
                  constraint={constraint}
                  alignment={findGoalAlignmentForConstraint(
                    constraint,
                    goalAlignment,
                  )}
                  onChanged={handleRefresh}
                  onToast={onToast}
                />
              ))}
            </div>
          ) : null}

          {/* Active Broad Research Authorization */}
          {ready && broadResearchAuthorizations.length > 0 ? (
            <div className="space-y-2.5">
              {broadResearchAuthorizations.map((authorization) => (
                <BroadResearchAuthorizationCard
                  key={authorization.authorization_ref}
                  authorization={authorization}
                  onChanged={handleRefresh}
                  onToast={onToast}
                />
              ))}
            </div>
          ) : null}

          {/* Folded History: Resolved Proposals & Withdrawn Constraints */}
          {ready && resolvedHistoryCount > 0 ? (
            <details
              className="assistant-operation-history rounded-[12px] border border-mr-divider bg-white/75 px-3 py-2 text-[12px]"
              open={guidanceHistoryOpen}
              onToggle={(e) => setGuidanceHistoryOpen(e.currentTarget.open)}
            >
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 font-medium text-mr-ink-secondary">
                <span className="inline-flex items-center gap-1.5">
                  <History className="h-3.5 w-3.5 text-mr-ink-muted" aria-hidden="true" />
                  <span>历史建议与已撤回指导</span>
                </span>
                <Badge tone="neutral">{resolvedHistoryCount}</Badge>
              </summary>
              <div className="mt-2.5 space-y-2">
                {resolvedProposals.map((proposal, index) => (
                  <GuidanceProposalCard
                    key={proposal.proposal_ref ?? `resolved-proposal-${index}`}
                    proposal={proposal}
                    workspacePath={sessionSeam.workspacePath}
                    onChanged={handleRefresh}
                    onToast={onToast}
                  />
                ))}
                {withdrawnConstraints.map((constraint, index) => (
                  <SoftConstraintCard
                    key={
                      constraint.constraint_ref ??
                      `withdrawn-constraint-${index}`
                    }
                    constraint={constraint}
                    alignment={findGoalAlignmentForConstraint(
                      constraint,
                      goalAlignment,
                    )}
                    onChanged={handleRefresh}
                    onToast={onToast}
                  />
                ))}
              </div>
            </details>
          ) : null}

          {/* Folded History: Completed / Cancelled Commands */}
          {ready && completedCommands.length > 0 ? (
            <details
              className="assistant-operation-history rounded-[12px] border border-mr-divider bg-white/75 px-3 py-2 text-[12px]"
              open={operationHistoryOpen}
              onToggle={(e) => setOperationHistoryOpen(e.currentTarget.open)}
            >
              <summary className="flex cursor-pointer list-none items-center justify-between gap-2 font-medium text-mr-ink-secondary">
                <span className="inline-flex items-center gap-1.5">
                  <History className="h-3.5 w-3.5 text-mr-ink-muted" aria-hidden="true" />
                  <span>已处理操作</span>
                </span>
                <Badge tone="neutral">{completedCommands.length}</Badge>
              </summary>
              <div className="mt-2.5 space-y-2">
                {completedCommands.map((command) => (
                  <CommandDraftCard
                    key={command.intent_id}
                    command={command}
                    authorization={findCommandAuthorization(
                      command,
                      collaboration,
                    )}
                    onChanged={handleRefresh}
                    onToast={onToast}
                  />
                ))}
              </div>
            </details>
          ) : null}

          {/* Folded Research Control Draft Composer */}
          {ready &&
          researchControl?.status === "ready" &&
          researchControl.foreground ? (
            <ResearchControlDraftComposer
              control={researchControl}
              questions={questions}
              scopeRef={scopeRef}
              onChanged={handleRefresh}
              onToast={onToast}
            />
          ) : null}

          {!ready && companion ? (
            <article className="rounded-[14px] border border-mr-caution-border bg-mr-caution-bg/75 p-3 space-y-1 text-[12px]">
              <div className="font-semibold text-mr-caution-fg">对话暂不可用</div>
              <p className="m-0 text-mr-ink-secondary leading-[1.5]">
                请稍后刷新研究状态；现有研究记录会完整保留。
              </p>
              {companion.reason?.code ? (
                <details className="pt-1 text-mr-ink-muted">
                  <summary className="cursor-pointer font-medium">技术详情</summary>
                  <code className="mt-1 block break-all font-mono text-[12px] text-mr-ink">
                    {companion.reason.code}
                  </code>
                </details>
              ) : null}
            </article>
          ) : null}
        </div>

        {/* Floating Jump-to-Latest Button when scrolled up */}
        {hasUnseen ? (
          <button
            type="button"
            onClick={jumpToLatest}
            className="absolute bottom-3 left-1/2 z-10 -translate-x-1/2 inline-flex items-center gap-1 rounded-full border border-mr-accent-border bg-white px-3 py-1 text-[12px] font-semibold text-mr-accent-fg-soft shadow-md hover:bg-mr-accent-soft transition-colors cursor-pointer"
          >
            <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
            <span>查看最新消息</span>
          </button>
        ) : null}
      </div>

      {/* Bottom Dual-Mode Composer (普通对话 + 指导与材料) */}
      <CompanionComposer
        canSend={canSend}
        ready={ready}
        scopeRef={scopeRef}
        draftKey={draftKey}
        workspacePath={sessionSeam.workspacePath}
        scopeRefs={scopeRefs}
        questionViewContext={questionViewContext}
        sessionSwitching={switchingSession}
        sessionBusy={sessionBusy}
        onStartNewSession={handleStartNewSession}
        onOptimisticSend={handleOptimisticSend}
        onChanged={handleRefresh}
        onToast={onToast}
      />
    </div>
  );
}
