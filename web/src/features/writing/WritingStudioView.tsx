import * as React from "react";
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  FileCode2,
  FilePenLine,
  FileText,
  FolderOpen,
  History,
  Info,
  KeyRound,
  Layers,
  Loader2,
  MessageSquare,
  MessageSquarePlus,
  PanelRight,
  Pencil,
  Plus,
  Presentation,
  RefreshCw,
  Search,
  Send,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import {
  fetchCompanionFiles,
  fetchResearchAssets,
  ProductError,
  provisionCompanionContentCredential,
  type CompanionFile,
  type CompanionMessage,
  type CompanionSessionSummary,
  type CompanionWritingMaterial,
  type CompanionWritingRequest,
  type ResearchAssetItem,
  type ResearchAssetsView,
} from "@/api";
import type { WritingWorkspaceProps } from "@/app/types";
import { useReplyStream } from "@/chatReplyStream";
import {
  appendWritingAssetsPage,
  mergeWritingAssetsInventory,
} from "@/writingAssetsPagination";
import { writingMaterialLabel } from "@/writingMaterialLabel";
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Input,
  MarkdownContent,
  ProgressBar,
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  Textarea,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/design-system/ui";
import { formatByteSize, MetaTrace, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import { WritingFilePreviewPane } from "./WritingFilePreviewPane";
import {
  WritingSideThreadPane,
  type OptimisticSideTurn,
} from "./WritingSideThreadPane";
import {
  appendBackfillToMainInput,
  clearScopedWritingDraft,
  companionMessageBody,
  describeSnapshotRefreshOutcome,
  describeWritingModelShort,
  detectAuthFailureInMessage,
  extractReferencedWorkspacePaths,
  formatCompanionTimestamp,
  formatSnapshotObservedAt,
  formatWritingApiError,
  INITIAL_WRITING_LAUNCH_DRAFT,
  isManagedCredentialRef,
  isSafeCompanionDownloadUrl,
  isSecondaryWorkspacePath,
  loadScopedSavedCredentials,
  loadScopedWritingDraft,
  mergeSessionMessagesMap,
  MULTI_SESSION_WRITING_ADAPTER,
  parseWritingLaunchTurnMeta,
  parseWritingSlashCommand,
  REAL_SIDE_CHANNEL_SEAM,
  resolveActiveSessionWritingMeta,
  resolveDefaultSelectedSessionRef,
  sanitizeDisplayTextNoHex64,
  saveScopedWritingDraft,
  T0_LIGHTWEIGHT_SNAPSHOT_SEAM,
  upsertScopedSavedCredential,
  validateRelativeOutputDirectory,
  validateTaskEndpointUrl,
  WRITING_DOCUMENT_TYPE_META,
  WRITING_MATERIAL_ROLE_META,
  WRITING_PROTOCOL_LABELS,
  WRITING_TASK_SCOPE_META,
  type SavedWritingCredentialMeta,
  type SelectedWritingMaterial,
  type WritingLaunchDraft,
  type WritingSessionCapabilityAdapter,
  type WritingSideChannelSeam,
  type WritingSnapshotSeam,
  type WritingTaskApiModel,
} from "./writingAdapters";

export type WritingStudioViewProps = WritingWorkspaceProps & {
  adapter?: WritingSessionCapabilityAdapter;
  sideChannelSeam?: WritingSideChannelSeam;
  snapshotSeam?: WritingSnapshotSeam;
};

type OptimisticTurn = {
  localId: string;
  scopeRef: string;
  sessionRef: string | null;
  generation: number;
  interactionRef: string | null;
  userText: string;
  createdAt: number;
  launchRequest?: {
    documentType: CompanionWritingRequest["document_type"];
    includePresentation: boolean;
    taskScope: CompanionWritingRequest["task_scope"];
    outputDirectory: string;
    modelLabel: string;
  };
};

const QUICK_STARTER_PROMPTS: ReadonlyArray<{
  label: string;
  docType: CompanionWritingRequest["document_type"];
  includePpt: boolean;
  scope: CompanionWritingRequest["task_scope"];
  text: string;
}> = [
  {
    label: "学术文章初稿",
    docType: "paper",
    includePpt: false,
    scope: "full_document",
    text: "请基于本项目当前已接纳的研究证据起草学术文章完整初稿，突出核心机理与对照分析，严格保留所有精确指标尾零，并在讨论章节明确适用边界与负结果。",
  },
  {
    label: "进展报告 + 配套 PPT",
    docType: "report",
    includePpt: true,
    scope: "full_document",
    text: "请撰写面向课题组审阅的中文研究进展报告，并同时生成配套可编辑 PPT，重点呈现各轮次结论演进、关键精确读数与后续建议。",
  },
  {
    label: "先拟章节提纲",
    docType: "paper",
    includePpt: false,
    scope: "outline",
    text: "请先整理一份详细章节提纲，标注每节需要引用的核心证据、图表落位以及尚需补充核验的缺口。",
  },
];

const DOC_TYPE_ICONS: Record<
  CompanionWritingRequest["document_type"],
  React.ComponentType<{ className?: string }>
> = {
  report: FileText,
  paper: BookOpen,
  presentation: Presentation,
};

const EMPTY_ASSETS_VIEW: ResearchAssetsView = {
  loaded: false,
  status: "ready",
  revision: 0,
  inventory_revision: 0,
  items: [],
  custodies: [],
  roles: [],
  holds: [],
  release_assessments: [],
  reference_revision: 0,
  offset: 0,
  limit: 50,
  total_count: 0,
  has_more: false,
};

function StreamingAssistantTurn({
  message,
  scopeRef,
  files,
  modelLabel,
  stillMotion,
  canRekeyActiveModel,
  onTurnSettled,
  onOpenPreview,
  onOpenRekey,
}: {
  message: CompanionMessage;
  scopeRef: string | null;
  files: readonly CompanionFile[];
  modelLabel: string;
  stillMotion: boolean;
  canRekeyActiveModel: boolean;
  onTurnSettled: () => void;
  onOpenPreview: (file: CompanionFile) => void;
  onOpenRekey: () => void;
}) {
  const pending = ["queued", "processing", "running"].includes(message.status ?? "");
  const interactionRef = message.message_ref?.endsWith(":assistant")
    ? message.message_ref.slice(0, -":assistant".length)
    : null;
  const streamPath =
    pending && interactionRef && scopeRef
      ? `/api/v1/companion/messages/${encodeURIComponent(interactionRef)}/stream?scope_ref=${encodeURIComponent(scopeRef)}`
      : null;

  const preview = useReplyStream(streamPath, onTurnSettled);
  const content = pending && preview?.text ? preview.text : companionMessageBody(message);
  const replying =
    pending && (!preview || ["queued", "processing", "running"].includes(preview.status));
  const failed =
    message.status === "failed" || (pending && preview?.status === "failed");

  const referencedPaths = React.useMemo(
    () => extractReferencedWorkspacePaths(content, files),
    [content, files],
  );
  const hasAuthFailure = React.useMemo(
    () => detectAuthFailureInMessage(message, preview?.text),
    [message, preview?.text],
  );
  const timestamp = formatCompanionTimestamp(message.created_at);

  return (
    <article
      data-message-role="assistant"
      data-message-status={message.status ?? "completed"}
      className="rounded-[16px] border border-mr-divider bg-mr-surface-subtle/35 px-4 py-3.5 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
        <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
          <MetaTrace variant="assistant" className="h-4 w-4" />
          <span>写作助手（{modelLabel}）</span>
        </span>
        <div className="flex items-center gap-2">
          {replying ? (
            <Badge tone="running" className="gap-1">
              <Loader2
                className={cn("h-3 w-3", !stillMotion && "animate-spin")}
                aria-hidden="true"
              />
              <span>{content ? "正在流式回复…" : "正在核对研究记录…"}</span>
            </Badge>
          ) : failed ? (
            <Badge tone="blocker">回复未完成</Badge>
          ) : null}
          {timestamp ? <span className="mr-tabular">{timestamp}</span> : null}
        </div>
      </div>

      {content ? (
        <MarkdownContent content={content} />
      ) : replying ? (
        <p className="m-0 text-[13px] text-mr-ink-secondary">
          正在读取当前研究记录与写作材料，请稍候…
        </p>
      ) : null}

      {referencedPaths.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-mr-divider/70">
          {referencedPaths.map((path) => {
            const matchedFile = files.find((f) => f.path === path);
            if (!matchedFile) return null;
            const name = path.split("/").pop() ?? path;
            const canDownload = isSafeCompanionDownloadUrl(matchedFile);
            return (
              <div
                key={path}
                className="inline-flex items-center rounded-[9px] border border-mr-accent-border/70 bg-white overflow-hidden text-[12px]"
              >
                <button
                  type="button"
                  onClick={() => onOpenPreview(matchedFile)}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 font-mono text-mr-accent-fg-soft hover:bg-mr-accent-soft/50 cursor-pointer transition-colors"
                >
                  <FileCode2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{name}</span>
                </button>
                {canDownload ? (
                  <a
                    href={matchedFile.download_url}
                    download={name}
                    aria-label={`下载 ${name}`}
                    className="border-l border-mr-divider px-2 py-1 text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  </a>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}

      {hasAuthFailure ? (
        <div
          data-testid="p4-auth-error-recovery-card"
          className="rounded-[12px] border border-mr-caution-border bg-mr-caution-bg/75 p-3.5 flex flex-wrap items-center justify-between gap-3"
        >
          <div className="space-y-0.5 min-w-0 flex-1">
            <div className="text-[13px] font-semibold text-mr-caution-fg">
              检测到外部写作模型鉴权或凭据异常（401 / 403）
            </div>
            <p className="m-0 text-[12px] leading-[1.5] text-mr-ink-secondary">
              系统不会静默改用默认模型代写，你的对话与前稿上下文已完整保留。原地更新绑定引用的 API 密钥后即可继续本次写作。
            </p>
          </div>
          <Button
            size="sm"
            variant="caution"
            data-testid="p4-open-rekey-from-error-btn"
            onClick={onOpenRekey}
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{canRekeyActiveModel ? "原地更新密钥并继续" : "配置 / 替换外部密钥"}</span>
          </Button>
        </div>
      ) : null}

      {failed ? (
        <div
          role="alert"
          className="space-y-1.5 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[13px] text-mr-blocker-fg"
        >
          <div className="flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>本次回复未完成，已有消息与写作记录已保留。</span>
          </div>
          {message.reason?.code ? (
            <TechnicalDetailsFold
              fields={[{ label: "原因代码", value: message.reason.code }]}
            />
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

export function WritingStudioView({
  data,
  stillMotion,
  onToast,
  adapter = MULTI_SESSION_WRITING_ADAPTER,
  sideChannelSeam = REAL_SIDE_CHANNEL_SEAM,
  snapshotSeam = T0_LIGHTWEIGHT_SNAPSHOT_SEAM,
}: WritingStudioViewProps) {
  const companion = data.snapshot?.human_collaboration?.companion;
  const scopeRef = React.useMemo(() => {
    if (companion?.scope_ref) return companion.scope_ref;
    if (data.activeQuestRef) return `quest:${data.activeQuestRef}`;
    const snapQuestRef = data.snapshot?.research_space.current_quest.quest_ref;
    return snapQuestRef ? `quest:${snapQuestRef}` : null;
  }, [companion?.scope_ref, data.activeQuestRef, data.snapshot?.research_space.current_quest.quest_ref]);

  const isQuestScope = Boolean(scopeRef && scopeRef.startsWith("quest:"));
  const workspacePath = companion?.workspace_path ?? null;

  // ── Real Multi-Session Writing State (#12c-1) ──
  const [fetchedWritingSessions, setFetchedWritingSessions] = React.useState<
    CompanionSessionSummary[]
  >([]);
  const [selectedSessionRef, setSelectedSessionRef] = React.useState<string | null>(
    null,
  );
  const [messagesBySession, setMessagesBySession] = React.useState<
    Record<string, CompanionMessage[]>
  >({});
  const sessionFetchSeqRef = React.useRef<Record<string, number>>({});
  const sessionMessagesAbortRef = React.useRef<AbortController | null>(null);
  const [renamingSession, setRenamingSession] = React.useState(false);
  const [renameDraft, setRenameDraft] = React.useState("");
  const [savingRename, setSavingRename] = React.useState(false);

  // ── Real T0 Lightweight Snapshot & Manual Refresh State (#12c-2) ──
  const [snapshotPopoverOpen, setSnapshotPopoverOpen] = React.useState(false);
  const [refreshingSnapshotBySession, setRefreshingSnapshotBySession] =
    React.useState<Record<string, boolean>>({});
  const [snapshotFeedbackBySession, setSnapshotFeedbackBySession] =
    React.useState<Record<string, { tone: "ok" | "error"; text: string } | null>>({});
  const snapshotRefreshGuardRef = React.useRef<Record<string, boolean>>({});
  const snapshotRefreshAbortRef = React.useRef<AbortController | null>(null);
  const scopeEpochRef = React.useRef(0);

  React.useEffect(() => {
    return () => {
      scopeEpochRef.current += 1;
      snapshotRefreshAbortRef.current?.abort();
      snapshotRefreshAbortRef.current = null;
    };
  }, []);

  // ── Real `/side` Read-Only Side Thread State (#12c-1) ──
  const [sideOpen, setSideOpen] = React.useState(false);
  const [isDesktopViewport, setIsDesktopViewport] = React.useState<boolean>(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(min-width: 1024px)").matches
      : true,
  );
  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia("(min-width: 1024px)");
    const sync = () => setIsDesktopViewport(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);
  const [sideSessionByParent, setSideSessionByParent] = React.useState<
    Record<string, CompanionSessionSummary | null>
  >({});
  const [sideMessagesByParent, setSideMessagesByParent] = React.useState<
    Record<string, CompanionMessage[]>
  >({});
  const [optimisticSideTurns, setOptimisticSideTurns] = React.useState<
    OptimisticSideTurn[]
  >([]);
  const [sideInputByParent, setSideInputByParent] = React.useState<
    Record<string, string>
  >({});
  const [sideSendingByParent, setSideSendingByParent] = React.useState<
    Record<string, boolean>
  >({});
  const [sideClearingByParent, setSideClearingByParent] = React.useState<
    Record<string, boolean>
  >({});
  const [sideForkingByParent, setSideForkingByParent] = React.useState<
    Record<string, boolean>
  >({});
  const [sideErrorByParent, setSideErrorByParent] = React.useState<
    Record<string, string | null>
  >({});
  const sideFetchSeqRef = React.useRef<Record<string, number>>({});
  const sideAbortRef = React.useRef<AbortController | null>(null);

  const projectedWritingSessions = React.useMemo(
    () =>
      (companion?.sessions ?? []).filter(
        (item) => item.session_kind === "writing" && item.status === "open",
      ),
    [companion?.sessions],
  );

  const writingSessions = React.useMemo(() => {
    if (fetchedWritingSessions.length > 0) return fetchedWritingSessions;
    return projectedWritingSessions;
  }, [fetchedWritingSessions, projectedWritingSessions]);

  const effectiveSelectedSessionRef = React.useMemo(() => {
    if (writingSessions.length > 0) {
      return resolveDefaultSelectedSessionRef(writingSessions, selectedSessionRef);
    }
    return selectedSessionRef;
  }, [writingSessions, selectedSessionRef]);

  const selectedSessionRefLive = React.useRef<string | null>(
    effectiveSelectedSessionRef,
  );
  selectedSessionRefLive.current = effectiveSelectedSessionRef;
  const activeDraftKey = effectiveSelectedSessionRef ?? "__new__";

  const sideInput = effectiveSelectedSessionRef
    ? (sideInputByParent[effectiveSelectedSessionRef] ?? "")
    : "";
  const sideSending = Boolean(
    effectiveSelectedSessionRef && sideSendingByParent[effectiveSelectedSessionRef],
  );
  const sideClearing = Boolean(
    effectiveSelectedSessionRef && sideClearingByParent[effectiveSelectedSessionRef],
  );
  const sideForking = Boolean(
    effectiveSelectedSessionRef && sideForkingByParent[effectiveSelectedSessionRef],
  );
  const sideError = effectiveSelectedSessionRef
    ? (sideErrorByParent[effectiveSelectedSessionRef] ?? null)
    : null;

  const selectedSessionSummary = React.useMemo(
    () =>
      writingSessions.find(
        (item) => item.session_ref === effectiveSelectedSessionRef,
      ) ?? null,
    [writingSessions, effectiveSelectedSessionRef],
  );

  const loadWritingSessions = React.useCallback(
    async (targetScope: string, signal?: AbortSignal) => {
      if (!adapter.fetchSessions) return;
      try {
        const list = await adapter.fetchSessions(targetScope, signal);
        if (signal?.aborted) return;
        if (Array.isArray(list)) {
          setFetchedWritingSessions(list);
        }
      } catch {
        // Fallback smoothly to snapshot.human_collaboration.companion.sessions
      }
    },
    [adapter],
  );

  const loadSessionMessages = React.useCallback(
    async (targetScope: string, targetSessionRef: string) => {
      if (!adapter.fetchSessionMessages) return;
      sessionMessagesAbortRef.current?.abort();
      const controller = new AbortController();
      sessionMessagesAbortRef.current = controller;
      const nextSeq = (sessionFetchSeqRef.current[targetSessionRef] ?? 0) + 1;
      sessionFetchSeqRef.current[targetSessionRef] = nextSeq;
      try {
        const res = await adapter.fetchSessionMessages({
          scopeRef: targetScope,
          sessionRef: targetSessionRef,
          limit: 100,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (Array.isArray(res?.messages)) {
          setMessagesBySession((prev) =>
            mergeSessionMessagesMap(
              prev,
              targetSessionRef,
              res.messages,
              nextSeq,
              sessionFetchSeqRef.current,
            ),
          );
        }
        if (res?.session && typeof res.session.session_ref === "string") {
          setFetchedWritingSessions((prev) => {
            const idx = prev.findIndex(
              (item) => item.session_ref === res.session.session_ref,
            );
            if (idx === -1) return prev;
            const next = [...prev];
            next[idx] = res.session;
            return next;
          });
        }
      } catch {
        // Preserve cached messages on transient errors
      }
    },
    [adapter],
  );

  const loadSideSession = React.useCallback(
    async (targetScope: string, parentSessionRef: string) => {
      if (!sideChannelSeam.supported || !sideChannelSeam.fetchSideSession) return;
      sideAbortRef.current?.abort();
      const controller = new AbortController();
      sideAbortRef.current = controller;
      const nextSeq = (sideFetchSeqRef.current[parentSessionRef] ?? 0) + 1;
      sideFetchSeqRef.current[parentSessionRef] = nextSeq;
      try {
        const res = await sideChannelSeam.fetchSideSession({
          scopeRef: targetScope,
          parentSessionRef,
          limit: 100,
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (nextSeq < (sideFetchSeqRef.current[parentSessionRef] ?? 0)) return;
        if ("side_session" in (res ?? {})) {
          setSideSessionByParent((prev) => ({
            ...prev,
            [parentSessionRef]: res.side_session ?? null,
          }));
        }
        if (Array.isArray(res?.messages)) {
          setSideMessagesByParent((prev) => ({
            ...prev,
            [parentSessionRef]: res.messages,
          }));
        }
      } catch {
        // Preserve current side view on transient errors
      }
    },
    [sideChannelSeam],
  );

  React.useEffect(() => {
    if (!scopeRef || !isQuestScope) {
      setFetchedWritingSessions([]);
      setSelectedSessionRef(null);
      return;
    }
    const controller = new AbortController();
    void loadWritingSessions(scopeRef, controller.signal);
    return () => controller.abort();
  }, [scopeRef, isQuestScope, data.refreshRevision, loadWritingSessions]);

  React.useEffect(() => {
    if (!scopeRef || !isQuestScope || !effectiveSelectedSessionRef) return;
    void loadSessionMessages(scopeRef, effectiveSelectedSessionRef);
    return () => sessionMessagesAbortRef.current?.abort();
  }, [
    scopeRef,
    isQuestScope,
    effectiveSelectedSessionRef,
    data.refreshRevision,
    loadSessionMessages,
  ]);

  React.useEffect(() => {
    if (
      !scopeRef ||
      !isQuestScope ||
      !effectiveSelectedSessionRef ||
      !sideChannelSeam.supported
    ) {
      return;
    }
    if (sideOpen || selectedSessionSummary?.active_side_session) {
      void loadSideSession(scopeRef, effectiveSelectedSessionRef);
    }
    return () => sideAbortRef.current?.abort();
  }, [
    scopeRef,
    isQuestScope,
    effectiveSelectedSessionRef,
    sideOpen,
    selectedSessionSummary?.active_side_session?.session_ref,
    data.refreshRevision,
    sideChannelSeam.supported,
    loadSideSession,
  ]);

  // Track active generation for the currently selected session (or legacy fallback)
  const [switchedGen, setSwitchedGen] = React.useState<{
    scopeRef: string;
    sessionRef: string | null;
    generation: number;
  } | null>(null);
  const projectedGeneration =
    selectedSessionSummary?.native_session_generation ??
    companion?.native_session_generation ??
    1;
  const activeGeneration =
    switchedGen &&
    switchedGen.scopeRef === scopeRef &&
    switchedGen.sessionRef === effectiveSelectedSessionRef &&
    switchedGen.generation > projectedGeneration
      ? switchedGen.generation
      : projectedGeneration;

  // Optional read-only viewing of an older generation within the current session
  const [viewedGeneration, setViewedGeneration] = React.useState<number | null>(null);
  const effectiveGeneration = viewedGeneration ?? activeGeneration;
  const isViewingHistory = effectiveGeneration !== activeGeneration;

  // Messages strictly scoped to the selected writing session
  const scopedMessages = React.useMemo(() => {
    if (!scopeRef) return [];
    const cached = effectiveSelectedSessionRef
      ? messagesBySession[effectiveSelectedSessionRef]
      : undefined;
    if (Array.isArray(cached)) {
      return cached;
    }
    if (!companion?.messages) return [];
    return companion.messages.filter((msg) => {
      if (msg.scope_ref && msg.scope_ref !== scopeRef) return false;
      if (msg.session_kind === "side") return false;
      if (effectiveSelectedSessionRef) {
        return msg.session_ref === effectiveSelectedSessionRef;
      }
      return msg.session_kind === "writing";
    });
  }, [scopeRef, effectiveSelectedSessionRef, messagesBySession, companion?.messages]);

  // Optimistic turns strictly scoped to their sessionRef
  const [optimisticTurns, setOptimisticTurns] = React.useState<OptimisticTurn[]>([]);
  const activeOptimisticTurns = React.useMemo(() => {
    if (!scopeRef) return [];
    return optimisticTurns.filter((turn) => {
      if (turn.scopeRef !== scopeRef) return false;
      if (turn.sessionRef !== effectiveSelectedSessionRef) return false;
      if (
        turn.interactionRef &&
        scopedMessages.some(
          (m) => m.message_ref === `${turn.interactionRef}:assistant`,
        ) &&
        scopedMessages.some((m) => m.message_ref === `${turn.interactionRef}:user`)
      ) {
        return false;
      }
      return true;
    });
  }, [optimisticTurns, scopeRef, effectiveSelectedSessionRef, scopedMessages]);

  const generationMessages = React.useMemo(() => {
    if (effectiveSelectedSessionRef) {
      return scopedMessages;
    }
    return scopedMessages.filter(
      (msg) => (msg.native_session_generation ?? 1) === effectiveGeneration,
    );
  }, [scopedMessages, effectiveSelectedSessionRef, effectiveGeneration]);

  const activeGenMessages = generationMessages;
  const activeGenOptimistic = activeOptimisticTurns;

  // Per-session busy status (NEVER blocks creating/switching other sessions or /side!)
  const hasPendingProjectedTurn = React.useMemo(
    () =>
      Boolean(selectedSessionSummary?.is_busy) ||
      generationMessages.some((m) =>
        ["queued", "processing", "running"].includes(m.status ?? ""),
      ),
    [selectedSessionSummary?.is_busy, generationMessages],
  );
  const [switchingSession, setSwitchingSession] = React.useState(false);
  const [sendingLaunch, setSendingLaunch] = React.useState(false);
  const [sendingFollowUpBySession, setSendingFollowUpBySession] = React.useState<
    Record<string, boolean>
  >({});
  const sendingFollowUp = Boolean(sendingFollowUpBySession[activeDraftKey]);

  const sessionBusy = hasPendingProjectedTurn || activeGenOptimistic.length > 0;
  const otherBusyWritingCount = React.useMemo(
    () =>
      writingSessions.filter(
        (item) =>
          item.session_ref !== effectiveSelectedSessionRef && item.is_busy,
      ).length,
    [writingSessions, effectiveSelectedSessionRef],
  );

  // Active `/side` computed slices for the currently selected writing session
  const activeSideSession = effectiveSelectedSessionRef
    ? (sideSessionByParent[effectiveSelectedSessionRef] ??
        selectedSessionSummary?.active_side_session ??
        null)
    : null;
  const activeSideMessages = React.useMemo(
    () =>
      effectiveSelectedSessionRef
        ? (sideMessagesByParent[effectiveSelectedSessionRef] ?? [])
        : [],
    [effectiveSelectedSessionRef, sideMessagesByParent],
  );
  const activeSideOptimistic = React.useMemo(() => {
    if (!effectiveSelectedSessionRef) return [];
    return optimisticSideTurns.filter((turn) => {
      if (turn.parentSessionRef !== effectiveSelectedSessionRef) return false;
      if (
        turn.interactionRef &&
        activeSideMessages.some(
          (m) => m.message_ref === `${turn.interactionRef}:assistant`,
        ) &&
        activeSideMessages.some(
          (m) => m.message_ref === `${turn.interactionRef}:user`,
        )
      ) {
        return false;
      }
      return true;
    });
  }, [optimisticSideTurns, effectiveSelectedSessionRef, activeSideMessages]);
  const sideBusy = Boolean(
    activeSideSession?.is_busy ||
      activeSideMessages.some((m) =>
        ["queued", "processing", "running"].includes(m.status ?? ""),
      ) ||
      activeSideOptimistic.length > 0,
  );

  // View toggle between Launch Card and Conversation Thread on the selected session
  const hasActiveConversation =
    activeGenMessages.length > 0 || activeGenOptimistic.length > 0;
  const selectedSessionHasHistory =
    hasActiveConversation ||
    (selectedSessionSummary?.turn_count ?? 0) > 0 ||
    (selectedSessionSummary?.message_count ?? 0) > 0 ||
    Boolean(selectedSessionSummary?.is_busy);
  const [showLaunchCard, setShowLaunchCard] = React.useState<boolean>(
    () => !selectedSessionHasHistory,
  );
  const initializedViewKeyRef = React.useRef<string | null>(
    data.snapshot ? `${scopeRef ?? ""}:${effectiveSelectedSessionRef ?? "none"}` : null,
  );
  const prevActiveGenRef = React.useRef<number>(activeGeneration);
  const prevScopeRef = React.useRef<string | null>(scopeRef);

  React.useEffect(() => {
    if (!data.snapshot || !scopeRef) return;
    const key = `${scopeRef}:${effectiveSelectedSessionRef ?? "none"}`;
    if (initializedViewKeyRef.current !== key) {
      initializedViewKeyRef.current = key;
      setShowLaunchCard(!selectedSessionHasHistory);
    }
  }, [data.snapshot, scopeRef, effectiveSelectedSessionRef, selectedSessionHasHistory]);

  // Popovers & Drawer state
  const [filesDrawerOpen, setFilesDrawerOpen] = React.useState(false);
  const [previewFilePath, setPreviewFilePath] = React.useState<string | null>(null);
  const [fileSearch, setFileSearch] = React.useState("");
  const [secondaryFilesOpen, setSecondaryFilesOpen] = React.useState(false);
  const [seamPopoverOpen, setSeamPopoverOpen] = React.useState(false);
  const [rekeyPopoverOpen, setRekeyPopoverOpen] = React.useState(false);

  // Real shared workspace deliverables state (`fetchCompanionFiles`)
  const [files, setFiles] = React.useState<CompanionFile[]>([]);
  const [filesNextOffset, setFilesNextOffset] = React.useState<number | null>(null);
  const [filesLoading, setFilesLoading] = React.useState(false);
  const [filesError, setFilesError] = React.useState<string | null>(null);
  const filesAbortRef = React.useRef<AbortController | null>(null);

  const loadWorkspaceFiles = React.useCallback(
    async (offset = 0) => {
      if (!scopeRef) return;
      filesAbortRef.current?.abort();
      const controller = new AbortController();
      filesAbortRef.current = controller;
      setFilesLoading(true);
      setFilesError(null);
      try {
        const page = await fetchCompanionFiles(scopeRef, offset, controller.signal);
        if (controller.signal.aborted) return;
        setFiles((prev) => {
          if (offset === 0) return page.files;
          const byKey = new Map(prev.map((f) => [`${f.workspace_ref}:${f.path}`, f]));
          for (const item of page.files) {
            byKey.set(`${item.workspace_ref}:${item.path}`, item);
          }
          return [...byKey.values()];
        });
        setFilesNextOffset(page.next_offset);
      } catch (caught) {
        if (!controller.signal.aborted) {
          setFilesError(formatWritingApiError(caught));
        }
      } finally {
        if (!controller.signal.aborted) {
          setFilesLoading(false);
        }
      }
    },
    [scopeRef],
  );

  React.useEffect(() => {
    if (!scopeRef || !isQuestScope) {
      setFiles([]);
      setFilesNextOffset(null);
      return;
    }
    void loadWorkspaceFiles(0);
    return () => filesAbortRef.current?.abort();
  }, [scopeRef, isQuestScope, loadWorkspaceFiles]);

  // Scoped draft & non-secret saved credential references (NEVER storing plaintext keys!)
  const [launchDraft, setLaunchDraft] = React.useState<WritingLaunchDraft>(() =>
    loadScopedWritingDraft(scopeRef),
  );
  const [savedCredentials, setSavedCredentials] = React.useState<
    SavedWritingCredentialMeta[]
  >(() => loadScopedSavedCredentials(scopeRef));

  const [materialsSectionOpen, setMaterialsSectionOpen] = React.useState(false);
  const [modelSectionOpen, setModelSectionOpen] = React.useState(false);
  const [credentialEntryMode, setCredentialEntryMode] = React.useState<
    "saved" | "new_key" | "manual_ref"
  >("new_key");
  // Plaintext API keys live ONLY in component memory, never in storage/logs/chat.
  const [newApiKeyPlaintext, setNewApiKeyPlaintext] = React.useState("");
  const [newApiLabel, setNewApiLabel] = React.useState("");
  const [savingApiKey, setSavingApiKey] = React.useState(false);
  const [launchError, setLaunchError] = React.useState<string | null>(null);
  const [launchNotice, setLaunchNotice] = React.useState<string | null>(null);

  // In-place Re-key state (also strictly in-memory plaintext key)
  const [rekeyEndpoint, setRekeyEndpoint] = React.useState("");
  const [rekeyModel, setRekeyModel] = React.useState("");
  const [rekeyApiKeyRef, setRekeyApiKeyRef] = React.useState("");
  const [rekeyPlaintext, setRekeyPlaintext] = React.useState("");
  const [rekeySaving, setRekeySaving] = React.useState(false);
  const [rekeyError, setRekeyError] = React.useState<string | null>(null);

  // Real paginated RM assets inventory (`mergeWritingAssetsInventory` + `appendWritingAssetsPage`)
  const incomingAssets = data.snapshot?.research_assets ?? EMPTY_ASSETS_VIEW;
  const [inventory, setInventory] = React.useState<ResearchAssetsView>(incomingAssets);
  const inventoryRef = React.useRef(inventory);
  inventoryRef.current = inventory;
  const moreAssetsTokenRef = React.useRef(0);
  const [loadingMoreAssets, setLoadingMoreAssets] = React.useState(false);
  const [assetSearch, setAssetSearch] = React.useState("");
  const [materialRole, setMaterialRole] =
    React.useState<CompanionWritingMaterial["role"]>("document_template");
  const [assetNotice, setAssetNotice] = React.useState<string | null>(null);

  // Follow-up revision composer state (strictly isolated per writing session!)
  const [followUpInputBySession, setFollowUpInputBySession] = React.useState<
    Record<string, string>
  >({});
  const [attachedPathsBySession, setAttachedPathsBySession] = React.useState<
    Record<string, string[]>
  >({});
  const [followUpErrorBySession, setFollowUpErrorBySession] = React.useState<
    Record<string, string | null>
  >({});
  const followUpInput = followUpInputBySession[activeDraftKey] ?? "";
  const attachedPaths = attachedPathsBySession[activeDraftKey] ?? [];
  const followUpError = followUpErrorBySession[activeDraftKey] ?? null;

  const setFollowUpInputForKey = React.useCallback(
    (key: string, nextValue: string | ((prev: string) => string)) => {
      setFollowUpInputBySession((prev) => {
        const current = prev[key] ?? "";
        const resolved =
          typeof nextValue === "function" ? nextValue(current) : nextValue;
        return { ...prev, [key]: resolved };
      });
    },
    [],
  );
  const setAttachedPathsForKey = React.useCallback(
    (key: string, nextValue: string[] | ((prev: string[]) => string[])) => {
      setAttachedPathsBySession((prev) => {
        const current = prev[key] ?? [];
        const resolved =
          typeof nextValue === "function" ? nextValue(current) : nextValue;
        return { ...prev, [key]: resolved };
      });
    },
    [],
  );
  const setFollowUpErrorForKey = React.useCallback(
    (key: string, nextValue: string | null) => {
      setFollowUpErrorBySession((prev) => ({ ...prev, [key]: nextValue }));
    },
    [],
  );
  const setSideInputForParent = React.useCallback(
    (parentRef: string, nextValue: string) => {
      setSideInputByParent((prev) => ({ ...prev, [parentRef]: nextValue }));
    },
    [],
  );
  const setSideErrorForParent = React.useCallback(
    (parentRef: string, nextValue: string | null) => {
      setSideErrorByParent((prev) => ({ ...prev, [parentRef]: nextValue }));
    },
    [],
  );

  const chatScrollRef = React.useRef<HTMLDivElement | null>(null);
  const chatTextareaRef = React.useRef<HTMLTextAreaElement | null>(null);
  const launchReqTextareaRef = React.useRef<HTMLTextAreaElement | null>(null);
  const launchSubmitGuardRef = React.useRef(false);
  const followUpSubmitGuardRef = React.useRef<Record<string, boolean>>({});

  // Sync inventory & scope switches cleanly without losing paginated pages or selected versions
  React.useEffect(() => {
    const scopeChanged = prevScopeRef.current !== scopeRef;
    if (scopeChanged) {
      prevScopeRef.current = scopeRef;
      scopeEpochRef.current += 1;
      snapshotRefreshAbortRef.current?.abort();
      snapshotRefreshAbortRef.current = null;
      moreAssetsTokenRef.current += 1;
      setNewApiKeyPlaintext("");
      setRekeyPlaintext("");
      setLaunchDraft(loadScopedWritingDraft(scopeRef));
      setSavedCredentials(loadScopedSavedCredentials(scopeRef));
      setLaunchError(null);
      setLaunchNotice(null);
      setAssetNotice(null);
      setFollowUpErrorBySession({});
      setPreviewFilePath(null);
      setFilesDrawerOpen(false);
      setSeamPopoverOpen(false);
      setRekeyPopoverOpen(false);
      setSnapshotPopoverOpen(false);
      setRefreshingSnapshotBySession({});
      setSnapshotFeedbackBySession({});
      snapshotRefreshGuardRef.current = {};
      setFetchedWritingSessions([]);
      setViewedGeneration(null);
      setOptimisticTurns([]);
      setFollowUpInputBySession({});
      setAttachedPathsBySession({});
      setSendingFollowUpBySession({});
      followUpSubmitGuardRef.current = {};
      setSelectedSessionRef(null);
      setMessagesBySession({});
      setSideOpen(false);
      setSideSessionByParent({});
      setSideMessagesByParent({});
      setOptimisticSideTurns([]);
      setSideInputByParent({});
      setSideSendingByParent({});
      setSideClearingByParent({});
      setSideForkingByParent({});
      setSideErrorByParent({});
      setRenamingSession(false);
    }
    if (incomingAssets.loaded !== false || incomingAssets.items.length > 0) {
      setInventory((current) =>
        mergeWritingAssetsInventory(current, incomingAssets, scopeChanged),
      );
    }
  }, [incomingAssets, scopeRef]);

  // Persist non-secret draft per scopeRef
  React.useEffect(() => {
    if (!scopeRef) return;
    saveScopedWritingDraft(scopeRef, launchDraft);
  }, [scopeRef, launchDraft]);

  // Close and reset the in-place re-key panel whenever quest scope, session, or generation changes
  React.useEffect(() => {
    setRekeyPopoverOpen(false);
    setSnapshotPopoverOpen(false);
    setRekeyPlaintext("");
    setRekeyEndpoint("");
    setRekeyModel("");
    setRekeyApiKeyRef("");
    setRekeyError(null);
    setRenamingSession(false);
  }, [scopeRef, effectiveSelectedSessionRef, effectiveGeneration]);

  const activeWritingSnapshot = selectedSessionSummary?.writing_snapshot ?? null;
  const refreshingSnapshot = Boolean(
    effectiveSelectedSessionRef && refreshingSnapshotBySession[effectiveSelectedSessionRef],
  );
  const activeSnapshotFeedback = effectiveSelectedSessionRef
    ? (snapshotFeedbackBySession[effectiveSelectedSessionRef] ?? null)
    : null;

  const handleRefreshSnapshot = React.useCallback(async () => {
    const targetSessionRef = effectiveSelectedSessionRef;
    const reqScope = scopeRef;
    if (
      !reqScope ||
      !targetSessionRef ||
      !activeWritingSnapshot ||
      !snapshotSeam.supportsManualRefresh ||
      !snapshotSeam.refreshSnapshot
    ) {
      return;
    }
    if (snapshotRefreshGuardRef.current[targetSessionRef]) {
      return;
    }
    const reqEpoch = scopeEpochRef.current;
    const controller = new AbortController();
    snapshotRefreshAbortRef.current?.abort();
    snapshotRefreshAbortRef.current = controller;
    snapshotRefreshGuardRef.current[targetSessionRef] = true;
    setRefreshingSnapshotBySession((prev) => ({ ...prev, [targetSessionRef]: true }));
    setSnapshotFeedbackBySession((prev) => ({ ...prev, [targetSessionRef]: null }));
    const nonce =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const isStale = () =>
      controller.signal.aborted ||
      scopeEpochRef.current !== reqEpoch ||
      prevScopeRef.current !== reqScope;
    try {
      const res = await snapshotSeam.refreshSnapshot({
        scopeRef: reqScope,
        sessionRef: targetSessionRef,
        idempotencyNonce: nonce,
        signal: controller.signal,
      });
      if (isStale()) return;
      if (res.session && res.session.scope_ref === reqScope) {
        setFetchedWritingSessions((prev) => {
          if (prev.length === 0) return [res.session];
          const found = prev.some((item) => item.session_ref === res.session.session_ref);
          return found
            ? prev.map((item) =>
                item.session_ref === res.session.session_ref ? res.session : item,
              )
            : [res.session, ...prev];
        });
      }
      const feedback = describeSnapshotRefreshOutcome(res);
      setSnapshotFeedbackBySession((prev) => ({
        ...prev,
        [targetSessionRef]: { tone: "ok", text: feedback },
      }));
      onToast?.(feedback);
      void data.reloadSnapshot();
    } catch (error) {
      if (isStale() || (error instanceof DOMException && error.name === "AbortError")) {
        return;
      }
      const msg = formatWritingApiError(error);
      setSnapshotFeedbackBySession((prev) => ({
        ...prev,
        [targetSessionRef]: { tone: "error", text: msg },
      }));
      onToast?.(msg);
    } finally {
      if (snapshotRefreshAbortRef.current === controller) {
        snapshotRefreshAbortRef.current = null;
      }
      snapshotRefreshGuardRef.current[targetSessionRef] = false;
      if (!isStale()) {
        setRefreshingSnapshotBySession((prev) => ({ ...prev, [targetSessionRef]: false }));
      }
    }
  }, [
    activeWritingSnapshot,
    data,
    effectiveSelectedSessionRef,
    onToast,
    scopeRef,
    snapshotSeam,
  ]);

  // Derive selected writing session's bound model & config (authoritative session metadata first!)
  const activeSessionMeta = React.useMemo(() => {
    const cfg = selectedSessionSummary?.writing_config;
    if (cfg) {
      return {
        documentType: (cfg.document_type ?? "report") as CompanionWritingRequest["document_type"],
        includePresentation: Boolean(cfg.include_presentation),
        taskScope: (cfg.task_scope ?? "full_document") as CompanionWritingRequest["task_scope"],
        outputDirectory: cfg.output_directory ?? "deliverables",
        model: cfg.model ?? ({ kind: "current" } as CompanionWritingRequest["model"]),
        materialsCount: cfg.materials?.length ?? 0,
        requirementsPreview: "",
      };
    }
    return resolveActiveSessionWritingMeta(scopedMessages, effectiveGeneration);
  }, [selectedSessionSummary?.writing_config, scopedMessages, effectiveGeneration]);
  const activeSessionModelLabel = React.useMemo(() => {
    if (!activeSessionMeta) return "当前研究模型";
    return describeWritingModelShort(activeSessionMeta.model, savedCredentials);
  }, [activeSessionMeta, savedCredentials]);

  const activeSessionTaskApi: WritingTaskApiModel | null =
    activeSessionMeta?.model.kind === "task_api" ? activeSessionMeta.model : null;

  // Keep in-place re-key fields synced to active session's task_api binding when popover opens
  const openRekeyPanel = React.useCallback(
    (prefill?: WritingTaskApiModel | null) => {
      const target =
        prefill ??
        activeSessionTaskApi ??
        (launchDraft.model.kind === "task_api" ? launchDraft.model : null) ??
        (savedCredentials[0]
          ? {
              kind: "task_api" as const,
              endpoint: savedCredentials[0].endpoint,
              model: savedCredentials[0].model,
              protocol: savedCredentials[0].protocol,
              api_key_ref: savedCredentials[0].api_key_ref,
            }
          : null);
      setRekeyEndpoint(target?.endpoint ?? "");
      setRekeyModel(target?.model ?? "");
      setRekeyApiKeyRef(target?.api_key_ref ?? "");
      setRekeyPlaintext("");
      setRekeyError(null);
      setSeamPopoverOpen(false);
      setRekeyPopoverOpen(true);
    },
    [activeSessionTaskApi, launchDraft.model, savedCredentials],
  );

  // Check if selected writing session has an auth failure message (isolated per session!)
  const activeGenHasAuthError = React.useMemo(
    () =>
      Boolean(selectedSessionSummary?.has_auth_error) ||
      generationMessages.some(
        (m) => m.role === "assistant" && detectAuthFailureInMessage(m),
      ),
    [selectedSessionSummary?.has_auth_error, generationMessages],
  );

  // Scroll conversation to bottom on new turns
  React.useEffect(() => {
    const el = chatScrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [effectiveSelectedSessionRef, effectiveGeneration, generationMessages.length, activeGenOptimistic.length]);

  const handleTurnSettled = React.useCallback(() => {
    void data.reloadSnapshot();
    void loadWorkspaceFiles(0);
    if (scopeRef) {
      void loadWritingSessions(scopeRef);
      if (effectiveSelectedSessionRef) {
        void loadSessionMessages(scopeRef, effectiveSelectedSessionRef);
      }
    }
  }, [data, loadWorkspaceFiles, scopeRef, effectiveSelectedSessionRef, loadWritingSessions, loadSessionMessages]);

  const handleSideTurnSettled = React.useCallback(() => {
    void data.reloadSnapshot();
    if (scopeRef && effectiveSelectedSessionRef) {
      void loadSideSession(scopeRef, effectiveSelectedSessionRef);
      void loadWritingSessions(scopeRef);
    }
  }, [data, scopeRef, effectiveSelectedSessionRef, loadSideSession, loadWritingSessions]);

  const previewFile = React.useMemo(
    () =>
      previewFilePath ? files.find((f) => f.path === previewFilePath) ?? null : null,
    [files, previewFilePath],
  );

  const { primaryFiles, secondaryFiles } = React.useMemo(() => {
    const q = fileSearch.trim().toLowerCase();
    const matched = q
      ? files.filter((f) => f.path.toLowerCase().includes(q))
      : files;
    const primary: CompanionFile[] = [];
    const secondary: CompanionFile[] = [];
    for (const file of matched) {
      if (isSecondaryWorkspacePath(file.path)) secondary.push(file);
      else primary.push(file);
    }
    return { primaryFiles: primary, secondaryFiles: secondary };
  }, [files, fileSearch]);

  const totalPrimaryFileCount = React.useMemo(
    () => files.filter((f) => !isSecondaryWorkspacePath(f.path)).length,
    [files],
  );

  const filteredAssets = React.useMemo(() => {
    const q = assetSearch.trim().toLowerCase();
    if (!q) return inventory.items;
    return inventory.items.filter((item) => {
      const label = writingMaterialLabel(item).toLowerCase();
      return label.includes(q) || item.display_name.toLowerCase().includes(q);
    });
  }, [inventory.items, assetSearch]);

  // Historical generations sorted newest-first from real `companion.native_sessions`
  const nativeSessionHistory = React.useMemo(() => {
    const list = companion?.native_sessions ?? [];
    const byGen = new Map<
      number,
      { generation: number; native_session_ref: string | null; created_at: number | null }
    >();
    for (const entry of list) {
      byGen.set(entry.generation, {
        generation: entry.generation,
        native_session_ref: entry.native_session_ref,
        created_at: entry.created_at,
      });
    }
    if (!byGen.has(activeGeneration)) {
      byGen.set(activeGeneration, {
        generation: activeGeneration,
        native_session_ref: companion?.native_session_ref ?? null,
        created_at: null,
      });
    }
    return [...byGen.values()].sort((a, b) => b.generation - a.generation);
  }, [companion?.native_sessions, companion?.native_session_ref, activeGeneration]);

  const patchDraft = (patch: Partial<WritingLaunchDraft>) => {
    setLaunchDraft((prev) => ({ ...prev, ...patch }));
    setLaunchError(null);
  };

  const patchTaskApi = (patch: Partial<WritingTaskApiModel>) => {
    setLaunchDraft((prev) =>
      prev.model.kind === "task_api"
        ? { ...prev, model: { ...prev.model, ...patch } }
        : prev,
    );
    setLaunchError(null);
  };

  /* ── Real Action 1: `+ 新建写作会话` (Multi-Session Parallel, Never Blocked!) ── */
  const handleStartNewSession = async () => {
    if (!scopeRef || switchingSession) return;
    setSwitchingSession(true);
    try {
      if (adapter.supportsConcurrentSessions && adapter.createWritingSession) {
        const created = await adapter.createWritingSession({ scopeRef });
        setFetchedWritingSessions((prev) => [
          created,
          ...prev.filter((item) => item.session_ref !== created.session_ref),
        ]);
        setSelectedSessionRef(created.session_ref);
        setMessagesBySession((prev) => ({ ...prev, [created.session_ref]: [] }));
        setViewedGeneration(null);
        setPreviewFilePath(null);
        setShowLaunchCard(true);
        setSeamPopoverOpen(false);
        setRekeyPopoverOpen(false);
        setSideOpen(false);
        void data.reloadSnapshot();
        onToast(
          `已新建独立写作会话「${created.title || "新写作会话"}」，与正在运行的其他会话并行互不阻塞。`,
          "committed",
        );
        window.setTimeout(() => launchReqTextareaRef.current?.focus(), 60);
        return;
      }
      if (sessionBusy) {
        onToast(
          "当前会话仍有回复正在排队或生成中（companion_session_busy），请等待完成后再新建会话。",
          "caution",
        );
        return;
      }
      const result = await adapter.startNewSession(scopeRef, effectiveSelectedSessionRef);
      setSwitchedGen({
        scopeRef: result.scope_ref,
        sessionRef: result.session_ref,
        generation: result.native_session_generation,
      });
      setViewedGeneration(null);
      setPreviewFilePath(null);
      setShowLaunchCard(true);
      setSeamPopoverOpen(false);
      setRekeyPopoverOpen(false);
      await data.reloadSnapshot();
      onToast(
        `已开启新会话（会话 ${result.native_session_generation}），原有记录保留在历史中供只读回看。`,
        "committed",
      );
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 60);
    } catch (caught) {
      const msg = formatWritingApiError(caught);
      onToast(msg, "caution");
      void data.reloadSnapshot();
    } finally {
      setSwitchingSession(false);
    }
  };

  const handleRenameWritingSession = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!scopeRef || !effectiveSelectedSessionRef || !adapter.renameSession || savingRename) {
      return;
    }
    const trimmed = renameDraft.trim();
    if (!trimmed) return;
    setSavingRename(true);
    try {
      const updated = await adapter.renameSession({
        scopeRef,
        sessionRef: effectiveSelectedSessionRef,
        title: trimmed,
      });
      setFetchedWritingSessions((prev) =>
        prev.map((item) =>
          item.session_ref === updated.session_ref ? updated : item,
        ),
      );
      setRenamingSession(false);
      onToast(`已重命名写作会话为「${updated.title ?? trimmed}」。`, "committed");
      void data.reloadSnapshot();
    } catch (caught) {
      onToast(formatWritingApiError(caught), "caution");
    } finally {
      setSavingRename(false);
    }
  };

  /* ── Real `/side` Read-Only Side Thread Actions (#12c-1) ── */
  const sendSideMessagePrompt = async (
    promptText: string,
    explicitParentRef?: string,
  ) => {
    const parentRef = explicitParentRef ?? effectiveSelectedSessionRef;
    if (
      !scopeRef ||
      !parentRef ||
      !sideChannelSeam.supported ||
      !sideChannelSeam.sendSidePrompt
    ) {
      return;
    }
    const trimmed = promptText.trim();
    if (!trimmed) return;

    // Support typing `/fork [title]` directly inside the `/side` input box!
    const parsedCmd = parseWritingSlashCommand(trimmed);
    if (parsedCmd?.kind === "fork") {
      setSideInputForParent(parentRef, "");
      await handleForkSide(parsedCmd.title || undefined, parentRef);
      return;
    }

    setSideSendingByParent((prev) => ({ ...prev, [parentRef]: true }));
    setSideErrorForParent(parentRef, null);
    try {
      const res = await sideChannelSeam.sendSidePrompt({
        scopeRef,
        parentSessionRef: parentRef,
        prompt: trimmed,
      });
      const interactionRef =
        typeof res.interaction_ref === "string" ? res.interaction_ref : null;
      setOptimisticSideTurns((prev) => [
        ...prev,
        {
          localId: `opt_side_${Date.now()}`,
          parentSessionRef: parentRef,
          interactionRef,
          userText: trimmed,
          createdAt: Date.now() / 1000,
        },
      ]);
      setSideInputForParent(parentRef, "");
      void loadSideSession(scopeRef, parentRef);
      void loadWritingSessions(scopeRef);
    } catch (caught) {
      setSideErrorForParent(parentRef, formatWritingApiError(caught));
    } finally {
      setSideSendingByParent((prev) => ({ ...prev, [parentRef]: false }));
    }
  };

  const handleSendSide = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!effectiveSelectedSessionRef || sideSending || sideClearing || sideForking) {
      return;
    }
    await sendSideMessagePrompt(sideInput, effectiveSelectedSessionRef);
  };

  const handleClearSide = async () => {
    const parentRef = effectiveSelectedSessionRef;
    if (
      !scopeRef ||
      !parentRef ||
      !sideChannelSeam.clearSideThread ||
      sideClearingByParent[parentRef]
    ) {
      return;
    }
    setSideClearingByParent((prev) => ({ ...prev, [parentRef]: true }));
    setSideErrorForParent(parentRef, null);
    try {
      await sideChannelSeam.clearSideThread({
        scopeRef,
        parentSessionRef: parentRef,
      });
      if (selectedSessionRefLive.current === parentRef) {
        sideAbortRef.current?.abort();
      }
      setSideSessionByParent((prev) => ({ ...prev, [parentRef]: null }));
      setSideMessagesByParent((prev) => ({ ...prev, [parentRef]: [] }));
      setOptimisticSideTurns((prev) =>
        prev.filter((t) => t.parentSessionRef !== parentRef),
      );
      setSideInputForParent(parentRef, "");
      void loadWritingSessions(scopeRef);
      void data.reloadSnapshot();
      onToast("已清空并销毁本次 /side 只读旁支，主写作会话未受影响。", "committed");
    } catch (caught) {
      setSideErrorForParent(parentRef, formatWritingApiError(caught));
    } finally {
      setSideClearingByParent((prev) => ({ ...prev, [parentRef]: false }));
    }
  };

  const handleBackfillFromSide = (sideReplyText: string) => {
    if (showLaunchCard) {
      patchDraft({
        requirements: appendBackfillToMainInput(
          launchDraft.requirements,
          sideReplyText,
        ),
      });
      onToast("已回填至写作要求输入框，请审阅修改后再手动提交。", "committed");
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 50);
      return;
    }
    setFollowUpInputForKey(activeDraftKey, (prev) =>
      appendBackfillToMainInput(prev, sideReplyText),
    );
    onToast("已回填至主输入框，请审阅修改后再手动发送。", "committed");
    window.setTimeout(() => chatTextareaRef.current?.focus(), 50);
  };

  const handleForkSide = async (
    customTitle?: string,
    explicitParentRef?: string,
  ) => {
    const parentRef = explicitParentRef ?? effectiveSelectedSessionRef;
    if (
      !scopeRef ||
      !parentRef ||
      !sideChannelSeam.promoteToSession ||
      sideForkingByParent[parentRef]
    ) {
      return;
    }
    setSideForkingByParent((prev) => ({ ...prev, [parentRef]: true }));
    setSideErrorForParent(parentRef, null);
    try {
      const promoted = await sideChannelSeam.promoteToSession({
        scopeRef,
        parentSessionRef: parentRef,
        title: customTitle ?? null,
      });
      const carriedMessages = (sideMessagesByParent[parentRef] ?? []).map((msg) => ({
        ...msg,
        session_ref: promoted.session_ref,
        session_kind: "writing" as const,
      }));
      // Free original parent's side slot cleanly without touching other sessions' drafts!
      setSideSessionByParent((prev) => ({ ...prev, [parentRef]: null }));
      setSideMessagesByParent((prev) => ({ ...prev, [parentRef]: [] }));
      setOptimisticSideTurns((prev) =>
        prev.filter((t) => t.parentSessionRef !== parentRef),
      );
      setSideInputForParent(parentRef, "");
      setFetchedWritingSessions((prev) => [
        promoted,
        ...prev.filter((item) => item.session_ref !== promoted.session_ref),
      ]);
      if (carriedMessages.length > 0) {
        setMessagesBySession((prev) => ({
          ...prev,
          [promoted.session_ref]: carriedMessages,
        }));
      }
      if (selectedSessionRefLive.current === parentRef) {
        setSideOpen(false);
        initializedViewKeyRef.current = `${scopeRef}:${promoted.session_ref}`;
        setSelectedSessionRef(promoted.session_ref);
        setShowLaunchCard(false);
      }
      void loadSessionMessages(scopeRef, promoted.session_ref);
      void loadWritingSessions(scopeRef);
      void data.reloadSnapshot();
      onToast(
        `已将旁支转为独立正式写作会话「${promoted.title || "独立分支"}」，原旁支槽已清空。`,
        "committed",
      );
    } catch (caught) {
      setSideErrorForParent(parentRef, formatWritingApiError(caught));
    } finally {
      setSideForkingByParent((prev) => ({ ...prev, [parentRef]: false }));
    }
  };

  /* ── Real Action 2: Paginated RM Assets (`fetchResearchAssets`) ───── */
  const handleLoadMoreAssets = async () => {
    if (loadingMoreAssets || !inventory.has_more) return;
    const token = ++moreAssetsTokenRef.current;
    const requestInventoryRevision = inventory.inventory_revision;
    const nextOffset = inventory.offset + inventory.items.length;
    setLoadingMoreAssets(true);
    setAssetNotice(null);
    try {
      const next = await fetchResearchAssets(undefined, nextOffset, inventory.limit);
      if (token !== moreAssetsTokenRef.current) return;
      if (next.inventory_revision !== requestInventoryRevision) {
        if (inventoryRef.current.inventory_revision === requestInventoryRevision) {
          const fresh = await fetchResearchAssets(undefined, 0, inventory.limit);
          if (token !== moreAssetsTokenRef.current) return;
          setInventory((current) => mergeWritingAssetsInventory(current, fresh, false));
          setAssetNotice(
            "后台资产库已更新版次，分页已重新对齐首页；你已勾选的材料版本保持不变。",
          );
        }
        return;
      }
      setInventory((current) =>
        appendWritingAssetsPage(current, next, requestInventoryRevision),
      );
    } catch (caught) {
      if (token === moreAssetsTokenRef.current) {
        setAssetNotice(formatWritingApiError(caught));
      }
    } finally {
      if (token === moreAssetsTokenRef.current) {
        setLoadingMoreAssets(false);
      }
    }
  };

  const handleAddMaterial = (item: ResearchAssetItem) => {
    if (
      launchDraft.materials.some(
        (m) => m.version_ref === item.version_ref && m.role === materialRole,
      )
    ) {
      return;
    }
    if (launchDraft.materials.length >= 100) {
      setLaunchError("单次最多手动绑定 100 项材料版本。");
      return;
    }
    const next: SelectedWritingMaterial = {
      version_ref: item.version_ref,
      content_hash: item.content_hash,
      role: materialRole,
      name: sanitizeDisplayTextNoHex64(writingMaterialLabel(item)),
      version_number: item.version_number,
    };
    patchDraft({ materials: [...launchDraft.materials, next] });
  };

  /* ── Real Action 3: Provision / In-Place Replace External API Key ─── */
  const provisionRealCredential = async (
    taskModel: WritingTaskApiModel,
    rawKey: string,
    customLabel?: string,
  ): Promise<WritingTaskApiModel> => {
    if (!scopeRef) throw new ProductError("writing_quest_required");
    const urlError = validateTaskEndpointUrl(taskModel.endpoint);
    if (urlError) throw new Error(urlError);
    if (!taskModel.model.trim()) throw new Error("请填写准确的外部模型名称。");
    if (!rawKey.trim()) throw new Error("请输入 API 密钥。");

    const trimmedEndpoint = taskModel.endpoint.trim();
    const trimmedModel = taskModel.model.trim();
    const existingRef = isManagedCredentialRef(taskModel.api_key_ref)
      ? taskModel.api_key_ref.trim()
      : undefined;

    const credential = await provisionCompanionContentCredential({
      scope_ref: scopeRef,
      endpoint: trimmedEndpoint,
      model: trimmedModel,
      api_key: rawKey,
      ...(existingRef ? { api_key_ref: existingRef } : {}),
    });

    const label =
      customLabel?.trim() ||
      savedCredentials.find((c) => c.api_key_ref === credential.api_key_ref)?.label ||
      `${trimmedModel} · 外部 API`;

    const updatedSaved = upsertScopedSavedCredential(scopeRef, {
      api_key_ref: credential.api_key_ref,
      label,
      endpoint: trimmedEndpoint,
      model: trimmedModel,
      protocol: taskModel.protocol,
      savedAt: Date.now(),
    });
    setSavedCredentials(updatedSaved);

    return {
      ...taskModel,
      endpoint: trimmedEndpoint,
      model: trimmedModel,
      api_key_ref: credential.api_key_ref,
    };
  };

  const handleSaveNewApiCredentialOnly = async () => {
    if (savingApiKey || launchDraft.model.kind !== "task_api" || !newApiKeyPlaintext.trim()) {
      return;
    }
    setSavingApiKey(true);
    setLaunchError(null);
    setLaunchNotice(null);
    try {
      const bound = await provisionRealCredential(
        launchDraft.model,
        newApiKeyPlaintext,
        newApiLabel,
      );
      patchDraft({ model: bound });
      setCredentialEntryMode("saved");
      setNewApiLabel("");
      setLaunchNotice(
        `密钥已通过独立凭据接口保存为引用 ${bound.api_key_ref}（明文已清除，未进入草稿或对话记录）。`,
      );
      onToast("外部写作模型密钥已安全保存为可复用引用。", "committed");
    } catch (caught) {
      setLaunchError(formatWritingApiError(caught));
    } finally {
      setNewApiKeyPlaintext("");
      setSavingApiKey(false);
    }
  };

  const handleInPlaceRekey = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!scopeRef || rekeySaving || !rekeyPlaintext.trim()) return;
    const urlError = validateTaskEndpointUrl(rekeyEndpoint);
    if (urlError) {
      setRekeyError(urlError);
      return;
    }
    if (!rekeyModel.trim()) {
      setRekeyError("请填写原绑定一致的外部模型名称。");
      return;
    }
    if (!isManagedCredentialRef(rekeyApiKeyRef)) {
      setRekeyError(
        "原地更新密钥需要填写有效的受管凭据引用（格式为 writing- 后跟 32 位十六进制字符）。",
      );
      return;
    }

    setRekeySaving(true);
    setRekeyError(null);
    try {
      const result = await provisionCompanionContentCredential({
        scope_ref: scopeRef,
        ...(effectiveSelectedSessionRef ? { session_ref: effectiveSelectedSessionRef } : {}),
        endpoint: rekeyEndpoint.trim(),
        model: rekeyModel.trim(),
        api_key: rekeyPlaintext,
        api_key_ref: rekeyApiKeyRef.trim(),
      });
      const existingMeta = savedCredentials.find(
        (c) => c.api_key_ref === result.api_key_ref,
      );
      const updated = upsertScopedSavedCredential(scopeRef, {
        api_key_ref: result.api_key_ref,
        label: existingMeta?.label ?? `${rekeyModel.trim()} · 外部 API`,
        endpoint: rekeyEndpoint.trim(),
        model: rekeyModel.trim(),
        protocol:
          activeSessionTaskApi?.protocol ??
          existingMeta?.protocol ??
          "openai_chat_completions",
        savedAt: Date.now(),
      });
      if (prevScopeRef.current === scopeRef) {
        setSavedCredentials(updated);
        setRekeyPopoverOpen(false);
      }
      onToast(
        `已原地更新引用 ${result.api_key_ref} 的 API 密钥（明文已清除），原会话绑定不变，可直接继续发送。`,
        "committed",
      );
    } catch (caught) {
      if (prevScopeRef.current === scopeRef) {
        setRekeyError(formatWritingApiError(caught));
      }
    } finally {
      setRekeyPlaintext("");
      setRekeySaving(false);
    }
  };

  /* ── Real Action 4: Submit Writing Launch (`sendCompanionMessage` + `writing_request`) ── */
  const handleLaunchWriting = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!scopeRef || launchSubmitGuardRef.current) return;

    const reqText = launchDraft.requirements.trim();
    if (!reqText) {
      setLaunchError("请先填写本次写作要求（例如读者、篇幅、重点结论与格式要求）。");
      return;
    }
    if (reqText.length > 12000) {
      setLaunchError("单次写作要求不能超过 12,000 字。");
      return;
    }
    if (!adapter.supportsConcurrentSessions && sessionBusy) {
      setLaunchError(
        "当前会话仍有回复正在排队或生成中（companion_session_busy），请等待完成后再提交新写作任务。",
      );
      return;
    }
    const dirError = validateRelativeOutputDirectory(launchDraft.output_directory);
    if (dirError) {
      setLaunchError(dirError);
      setModelSectionOpen(true);
      return;
    }

    let resolvedModel = launchDraft.model;
    if (resolvedModel.kind === "configured_api") {
      const ref = resolvedModel.config_ref.trim();
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(ref)) {
        setLaunchError(
          "请填写合法的服务端预配置模型引用名（1-64 位字母、数字、下划线或短横线）。",
        );
        setModelSectionOpen(true);
        return;
      }
      resolvedModel = { kind: "configured_api", config_ref: ref };
    } else if (resolvedModel.kind === "task_api") {
      const urlError = validateTaskEndpointUrl(resolvedModel.endpoint);
      if (urlError) {
        setLaunchError(urlError);
        setModelSectionOpen(true);
        return;
      }
      if (!resolvedModel.model.trim()) {
        setLaunchError("请填写准确的外部模型名称。");
        setModelSectionOpen(true);
        return;
      }
      if (credentialEntryMode === "new_key" || !resolvedModel.api_key_ref.trim()) {
        if (!newApiKeyPlaintext.trim()) {
          setLaunchError("请先输入外部模型的 API 密钥，或切换为已保存的凭据引用。");
          setModelSectionOpen(true);
          return;
        }
      } else if (!/^[A-Za-z0-9_-]{1,64}$/.test(resolvedModel.api_key_ref.trim())) {
        setLaunchError("凭据引用格式无效（仅限 1-64 位字母、数字、下划线或短横线）。");
        setModelSectionOpen(true);
        return;
      }
    }

    launchSubmitGuardRef.current = true;
    setSendingLaunch(true);
    setLaunchError(null);
    setLaunchNotice(null);

    try {
      if (
        resolvedModel.kind === "task_api" &&
        (credentialEntryMode === "new_key" || !resolvedModel.api_key_ref.trim())
      ) {
        setSavingApiKey(true);
        try {
          resolvedModel = await provisionRealCredential(
            resolvedModel,
            newApiKeyPlaintext,
            newApiLabel,
          );
          setCredentialEntryMode("saved");
          setNewApiLabel("");
        } finally {
          setNewApiKeyPlaintext("");
          setSavingApiKey(false);
        }
      } else if (resolvedModel.kind === "task_api") {
        resolvedModel = {
          ...resolvedModel,
          endpoint: resolvedModel.endpoint.trim(),
          model: resolvedModel.model.trim(),
          api_key_ref: resolvedModel.api_key_ref.trim(),
          ...(resolvedModel.instructions?.trim()
            ? { instructions: resolvedModel.instructions.trim() }
            : {}),
        };
      }

      const fullPrompt = launchDraft.seedDeliverablePath
        ? `基于已有前稿 ${launchDraft.seedDeliverablePath}：\n${reqText}`
        : reqText;

      const writingRequest: CompanionWritingRequest = {
        document_type: launchDraft.document_type,
        include_presentation:
          launchDraft.document_type === "presentation"
            ? false
            : launchDraft.include_presentation,
        task_scope: launchDraft.task_scope,
        requirements: fullPrompt,
        materials: launchDraft.materials.map(({ version_ref, content_hash, role }) => ({
          version_ref,
          content_hash,
          role,
        })),
        model: resolvedModel,
        output_directory: launchDraft.output_directory?.trim() || null,
      };

      // Reuse current empty writing session if idle; otherwise let backend create a dedicated parallel writing session!
      const targetLaunchSessionRef =
        adapter.supportsExplicitSessionRef &&
        effectiveSelectedSessionRef &&
        selectedSessionSummary &&
        selectedSessionSummary.turn_count === 0 &&
        !sessionBusy
          ? effectiveSelectedSessionRef
          : null;

      const response = await adapter.sendWritingLaunch({
        scopeRef,
        sessionRef: targetLaunchSessionRef,
        requirements: fullPrompt,
        writingRequest,
      });

      const interactionRef =
        typeof response.interaction_ref === "string" ? response.interaction_ref : null;
      const resolvedSessionRef =
        typeof response.session_ref === "string"
          ? response.session_ref
          : targetLaunchSessionRef;
      const nextGen =
        typeof response.native_session_generation === "number"
          ? response.native_session_generation
          : activeGeneration;

      if (resolvedSessionRef) {
        setSelectedSessionRef(resolvedSessionRef);
      }
      setSwitchedGen({
        scopeRef,
        sessionRef: resolvedSessionRef,
        generation: nextGen,
      });
      setViewedGeneration(null);
      setOptimisticTurns((prev) => [
        ...prev,
        {
          localId: `opt_launch_${Date.now()}`,
          scopeRef,
          sessionRef: resolvedSessionRef,
          generation: nextGen,
          interactionRef,
          userText: fullPrompt,
          createdAt: Date.now() / 1000,
          launchRequest: {
            documentType: writingRequest.document_type,
            includePresentation: writingRequest.include_presentation,
            taskScope: writingRequest.task_scope,
            outputDirectory: writingRequest.output_directory ?? "deliverables",
            modelLabel: describeWritingModelShort(resolvedModel, savedCredentials),
          },
        },
      ]);

      const resetDraft: WritingLaunchDraft = {
        ...INITIAL_WRITING_LAUNCH_DRAFT,
        model: resolvedModel,
      };
      setLaunchDraft(resetDraft);
      clearScopedWritingDraft(scopeRef);
      setShowLaunchCard(false);
      setPreviewFilePath(null);
      onToast("已提交写作任务，正在当前写作会话中流式生成。", "committed");
      void data.reloadSnapshot();
      void loadWritingSessions(scopeRef);
      if (resolvedSessionRef) {
        void loadSessionMessages(scopeRef, resolvedSessionRef);
      }
    } catch (caught) {
      const msg = formatWritingApiError(caught);
      setLaunchError(msg);
      if (caught instanceof ProductError && caught.code === "companion_session_busy") {
        void data.reloadSnapshot();
      }
    } finally {
      launchSubmitGuardRef.current = false;
      setSendingLaunch(false);
    }
  };

  /* ── Real Action 5: Follow-Up Revision Turn (inherits `writing_model_json`) ── */
  const handleSendFollowUp = async (event: React.FormEvent) => {
    event.preventDefault();
    const targetSessionRef = effectiveSelectedSessionRef;
    const targetDraftKey = activeDraftKey;
    if (!scopeRef || isViewingHistory || followUpSubmitGuardRef.current[targetDraftKey]) {
      return;
    }
    const cleaned = followUpInput.trim();
    if (!cleaned) return;

    const slashCmd = parseWritingSlashCommand(cleaned);
    if (slashCmd?.kind === "side") {
      if (!sideChannelSeam.supported) {
        setFollowUpErrorForKey(targetDraftKey, sideChannelSeam.unavailableReason);
        return;
      }
      if (!targetSessionRef) {
        setFollowUpErrorForKey(
          targetDraftKey,
          "请先发起或选择一个正式写作会话，再开启 /side 旁支对话。",
        );
        return;
      }
      setFollowUpInputForKey(targetDraftKey, "");
      setFollowUpErrorForKey(targetDraftKey, null);
      setSideOpen(true);
      if (slashCmd.prompt) {
        await sendSideMessagePrompt(slashCmd.prompt, targetSessionRef);
      }
      return;
    }

    if (slashCmd?.kind === "fork") {
      if (!sideChannelSeam.supported || !activeSideSession || !targetSessionRef) {
        setFollowUpErrorForKey(
          targetDraftKey,
          "当前没有活跃的 /side 旁支对话可供转换。",
        );
        return;
      }
      setFollowUpInputForKey(targetDraftKey, "");
      await handleForkSide(slashCmd.title || undefined, targetSessionRef);
      return;
    }

    // Native `/new` shortcut creates a new parallel writing session cleanly
    if (slashCmd?.kind === "new") {
      setFollowUpInputForKey(targetDraftKey, "");
      await handleStartNewSession();
      return;
    }

    const capturedAttachments = [...attachedPaths];
    const composed =
      capturedAttachments.length > 0
        ? `${cleaned}\n\n[关联工作空间文件：${capturedAttachments.join("、")}]`
        : cleaned;

    followUpSubmitGuardRef.current[targetDraftKey] = true;
    setSendingFollowUpBySession((prev) => ({ ...prev, [targetDraftKey]: true }));
    setFollowUpErrorForKey(targetDraftKey, null);
    try {
      const response = await adapter.sendFollowUpTurn({
        scopeRef,
        sessionRef: targetSessionRef,
        message: composed,
      });
      const interactionRef =
        typeof response.interaction_ref === "string" ? response.interaction_ref : null;
      const resolvedSessionRef =
        typeof response.session_ref === "string"
          ? response.session_ref
          : targetSessionRef;
      const turnGen =
        typeof response.native_session_generation === "number"
          ? response.native_session_generation
          : activeGeneration;

      setOptimisticTurns((prev) => [
        ...prev,
        {
          localId: `opt_turn_${Date.now()}`,
          scopeRef,
          sessionRef: resolvedSessionRef,
          generation: turnGen,
          interactionRef,
          userText: composed,
          createdAt: Date.now() / 1000,
        },
      ]);
      setFollowUpInputForKey(targetDraftKey, "");
      setAttachedPathsForKey(targetDraftKey, []);
      void data.reloadSnapshot();
      if (resolvedSessionRef) {
        void loadSessionMessages(scopeRef, resolvedSessionRef);
      }
    } catch (caught) {
      setFollowUpErrorForKey(targetDraftKey, formatWritingApiError(caught));
      if (caught instanceof ProductError && caught.code === "companion_session_busy") {
        void data.reloadSnapshot();
      }
    } finally {
      followUpSubmitGuardRef.current[targetDraftKey] = false;
      setSendingFollowUpBySession((prev) => ({ ...prev, [targetDraftKey]: false }));
    }
  };

  /* ── Bring Workspace File Path into Composer or Launch Card ───────── */
  const handleInsertFileForRevision = (file: CompanionFile) => {
    setFilesDrawerOpen(false);
    setPreviewFilePath(null);
    setViewedGeneration(null);

    if (showLaunchCard) {
      patchDraft({
        task_scope: "revision",
        seedDeliverablePath: file.path,
        requirements: launchDraft.requirements.trim()
          ? launchDraft.requirements
          : `请基于已有成稿 ${file.path} 进行定向修订，重点优化结构连贯性与精确读数核对，修改范围外内容保持不变。`,
      });
      onToast(`已将 ${file.path} 设为本次改稿前稿并切至「局部修改」。`, "committed");
      window.setTimeout(() => launchReqTextareaRef.current?.focus(), 60);
      return;
    }

    const targetDraftKey = activeDraftKey;
    setAttachedPathsForKey(targetDraftKey, (prev) =>
      prev.includes(file.path) ? prev : [...prev, file.path],
    );
    setFollowUpInputForKey(targetDraftKey, (prev) => {
      if (prev.includes(file.path)) return prev;
      return prev.trim()
        ? `${prev}\n请结合 ${file.path} 继续修订：`
        : `请基于 ${file.path} 继续修改：`;
    });
    onToast(`已将 ${file.path} 带入改稿输入框。`, "committed");
    window.setTimeout(() => chatTextareaRef.current?.focus(), 60);
  };

  /* ── Empty State: No Active Quest Selected ────────────────────────── */
  if (!isQuestScope || !scopeRef) {
    return (
      <div className="flex h-[calc(100vh-54px)] min-h-[540px] flex-col p-3 sm:p-4">
        <section
          aria-label="写作工作台（未选定研究项目）"
          data-testid="p4-writing-no-quest"
          className="flex flex-1 min-h-0 flex-col gap-3 overflow-hidden"
        >
          <header className="shrink-0 flex flex-wrap items-center justify-between gap-2 rounded-[16px] border border-mr-border bg-white px-4 py-2.5 shadow-mr-card">
            <div className="flex items-center gap-2">
              <FilePenLine className="h-4 w-4 text-mr-accent-fg-soft" aria-hidden="true" />
              <h2 className="m-0 text-[15px] font-semibold text-mr-ink">写作工作台</h2>
              <Badge tone="neutral">未选定研究项目</Badge>
            </div>
            <span className="text-[12px] text-mr-ink-muted">
              与研究助手共用项目持久化文件夹 · {adapter.discloseBoundaryLabel}
            </span>
          </header>

          <div className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-white/85 p-8 text-center">
            <div className="max-w-[500px] space-y-3">
              <span className="mx-auto inline-flex h-12 w-12 items-center justify-center rounded-full bg-mr-accent-soft text-mr-accent-fg-soft">
                <FilePenLine className="h-6 w-6" aria-hidden="true" />
              </span>
              <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
                先选择或创建一个研究项目，再开启全幅宽屏写作
              </h3>
              <p className="m-0 text-[13px] leading-[1.65] text-mr-ink-secondary">
                写作工作台需要绑定具体研究项目（Quest），才能读取该项目的已接纳资料与指标记录，并将论文、报告与演示稿保存在项目持久化文件夹中。请从左侧导航进入「主页」选择项目，或点击顶部「创建 Quest」。
              </p>
            </div>
          </div>
        </section>
      </div>
    );
  }

  const ActiveDocIcon = activeSessionMeta
    ? DOC_TYPE_ICONS[activeSessionMeta.documentType]
    : FilePenLine;

  return (
    <div className="flex h-[calc(100vh-54px)] min-h-[540px] flex-col p-3 sm:p-4">
      <section
        aria-label="写作工作台"
        data-testid="p4-writing-studio"
        className="flex flex-1 min-h-0 flex-col overflow-hidden rounded-[18px] border border-mr-border bg-white shadow-mr-card"
      >
        {/* ── Unified Ultra-Light Top Strip ── */}
        <header
          data-testid="p4-top-status-strip"
          className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/55 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2"
        >
          {/* Left Cluster: Real Multi-Session Switcher + Rename + New Session + Launch/Chat Switch + Deliverables Drawer */}
          <div className="flex flex-wrap items-center gap-1.5 min-w-0">
            {renamingSession && effectiveSelectedSessionRef ? (
              <form
                onSubmit={(e) => void handleRenameWritingSession(e)}
                className="flex items-center gap-1.5"
              >
                <label className="w-[200px]">
                  <span className="sr-only">重命名写作会话</span>
                  <Input
                    data-testid="p4-rename-input"
                    value={renameDraft}
                    onChange={(e) => setRenameDraft(e.target.value)}
                    placeholder="输入写作会话名称"
                    maxLength={160}
                    autoFocus
                    className="h-8 text-[12px]"
                  />
                </label>
                <Button
                  type="submit"
                  size="sm"
                  variant="brand"
                  loading={savingRename}
                  className="h-8 px-2.5 text-[12px]"
                >
                  保存
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => setRenamingSession(false)}
                  className="h-8 px-2 text-[12px]"
                >
                  取消
                </Button>
              </form>
            ) : (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button
                      type="button"
                      data-testid="p4-session-switcher"
                      className="inline-flex h-8 max-w-[300px] items-center gap-2 rounded-[10px] border border-mr-border bg-white px-2.5 text-[13px] font-semibold text-mr-ink hover:border-mr-accent-border hover:bg-mr-accent-soft/30 transition-colors cursor-pointer"
                    >
                      <ActiveDocIcon
                        className="h-3.5 w-3.5 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="truncate">
                        {selectedSessionSummary?.title?.trim() ||
                          (effectiveSelectedSessionRef
                            ? "写作会话"
                            : "新建写作会话")}
                      </span>
                      <span
                        aria-hidden="true"
                        className={cn(
                          "inline-block h-2 w-2 rounded-full shrink-0",
                          sessionBusy
                            ? cn("bg-[#159987]", !stillMotion && "animate-pulse")
                            : "bg-[#4B44C4]/75",
                        )}
                      />
                      {otherBusyWritingCount > 0 ? (
                        <Badge tone="running" className="text-[12px]">
                          +{otherBusyWritingCount} 并行
                        </Badge>
                      ) : null}
                      <ChevronDown
                        className="h-3.5 w-3.5 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-[340px]">
                    <DropdownMenuLabel className="flex items-center justify-between gap-2">
                      <span>{adapter.discloseBoundaryLabel}</span>
                      <Badge tone="neutral">{writingSessions.length} 个写作会话</Badge>
                    </DropdownMenuLabel>
                    <DropdownMenuSeparator />
                    {writingSessions.length === 0 ? (
                      <div className="px-2.5 py-2 text-[12px] text-mr-ink-muted">
                        尚未创建写作会话，填写下方要求发起或点击「+ 新建会话」。
                      </div>
                    ) : (
                      writingSessions.map((item) => {
                        const isSelected =
                          item.session_ref === effectiveSelectedSessionRef;
                        const docMeta = item.writing_config?.document_type
                          ? WRITING_DOCUMENT_TYPE_META[
                              item.writing_config.document_type
                            ]
                          : null;
                        return (
                          <DropdownMenuItem
                            key={item.session_ref}
                            data-testid={`p4-session-item-${item.session_ref}`}
                            onSelect={() => {
                              initializedViewKeyRef.current = `${scopeRef}:${item.session_ref}`;
                              setSelectedSessionRef(item.session_ref);
                              setViewedGeneration(null);
                              setPreviewFilePath(null);
                              setShowLaunchCard(item.turn_count === 0 && !item.is_busy);
                            }}
                            className={cn(
                              "flex items-start justify-between gap-2 py-2",
                              isSelected && "bg-mr-accent-soft/75",
                            )}
                          >
                            <div className="min-w-0 flex-1 space-y-0.5">
                              <div className="flex items-center gap-1.5">
                                <span
                                  aria-hidden="true"
                                  className={cn(
                                    "inline-block h-2 w-2 rounded-full shrink-0",
                                    item.is_busy
                                      ? "bg-[#159987]"
                                      : "bg-[#4B44C4]/50",
                                  )}
                                />
                                <span className="text-[13px] font-semibold text-mr-ink truncate">
                                  {item.title?.trim() || "写作会话"}
                                </span>
                                {docMeta ? (
                                  <Badge tone="neutral">{docMeta.shortLabel}</Badge>
                                ) : null}
                                {item.is_busy ? (
                                  <Badge tone="running">执笔中</Badge>
                                ) : null}
                                {item.has_auth_error ? (
                                  <Badge tone="caution">密钥异常</Badge>
                                ) : null}
                              </div>
                              <div className="text-[12px] text-mr-ink-muted truncate mr-tabular">
                                {item.turn_count > 0
                                  ? `${item.turn_count} 轮对话`
                                  : "尚未开始写作"}
                                {item.active_side_session ? " · 含 /side 旁支" : ""}
                                {item.updated_at
                                  ? ` · ${formatCompanionTimestamp(item.updated_at)}`
                                  : ""}
                              </div>
                            </div>
                            {isSelected ? (
                              <Check
                                className="mt-0.5 h-4 w-4 text-mr-accent-fg-soft shrink-0"
                                aria-hidden="true"
                              />
                            ) : null}
                          </DropdownMenuItem>
                        );
                      })
                    )}
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      disabled={switchingSession}
                      data-testid="p4-dropdown-new-session-btn"
                      onSelect={() => void handleStartNewSession()}
                      className="gap-2 font-semibold text-mr-accent-fg-soft"
                    >
                      <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>新建并行写作会话</span>
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>

                {effectiveSelectedSessionRef && selectedSessionSummary && adapter.renameSession ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    data-testid="p4-rename-btn"
                    aria-label="重命名当前写作会话"
                    title="重命名当前写作会话"
                    onClick={() => {
                      setRenameDraft(selectedSessionSummary.title ?? "");
                      setRenamingSession(true);
                    }}
                    className="h-8 w-8 p-0 shrink-0"
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                ) : null}
              </>
            )}

            <Tooltip>
              <TooltipTrigger asChild>
                <span>
                  <Button
                    size="sm"
                    variant="outline"
                    data-testid="p4-new-session-btn"
                    disabled={switchingSession}
                    loading={switchingSession}
                    loadingText="新建中…"
                    onClick={() => void handleStartNewSession()}
                    className="h-8 px-2.5 text-[12px] shrink-0"
                  >
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>新建会话</span>
                  </Button>
                </span>
              </TooltipTrigger>
              <TooltipContent>
                新建独立并行写作会话（与其他写作及研究助手完全互不阻塞，共用同一项目工作区）
              </TooltipContent>
            </Tooltip>

            {!isViewingHistory && hasActiveConversation ? (
              <Button
                size="sm"
                variant={showLaunchCard ? "secondary" : "outline"}
                data-testid="p4-toggle-launch-card-btn"
                onClick={() => {
                  setPreviewFilePath(null);
                  setShowLaunchCard((prev) => !prev);
                }}
                className="h-8 px-2.5 text-[12px] shrink-0"
              >
                {showLaunchCard ? (
                  <>
                    <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>返回对话流</span>
                  </>
                ) : (
                  <>
                    <FilePenLine className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>发起新写作</span>
                  </>
                )}
              </Button>
            ) : null}

            <Button
              size="sm"
              variant={filesDrawerOpen ? "secondary" : "outline"}
              data-testid="p4-files-drawer-btn"
              onClick={() => {
                setFilesDrawerOpen(true);
                void loadWorkspaceFiles(0);
              }}
              className="h-8 px-2.5 text-[12px] gap-1.5 shrink-0"
            >
              <FolderOpen
                className="h-3.5 w-3.5 text-mr-accent-fg-soft"
                aria-hidden="true"
              />
              <span>成稿文件</span>
              <span className="rounded-full bg-mr-accent-soft px-1.5 py-0 font-mono text-[12px] font-semibold text-mr-accent-fg-soft mr-tabular">
                {totalPrimaryFileCount}
              </span>
            </Button>

            {sessionBusy ? (
              <Badge tone="running" className="shrink-0 gap-1">
                <Loader2
                  className={cn("h-3 w-3", !stillMotion && "animate-spin")}
                  aria-hidden="true"
                />
                <span>执笔中</span>
              </Badge>
            ) : null}
          </div>

          {/* Right Cluster: `/side` Toggle + Model / In-Place Re-Key + Honest Snapshot & Mode Disclosure */}
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            {sideChannelSeam.supported ? (
              <button
                type="button"
                data-testid="p4-side-toggle-btn"
                aria-expanded={sideOpen}
                disabled={!effectiveSelectedSessionRef}
                onClick={() => {
                  setSideOpen((prev) => !prev);
                }}
                title={
                  effectiveSelectedSessionRef
                    ? "开关临时只读旁支对话（/side），与主写作并行不改稿"
                    : "先发起或选择一个写作会话后可开启 /side 旁支"
                }
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed",
                  sideOpen
                    ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                    : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                )}
              >
                <PanelRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>侧边对话 /side</span>
                {sideBusy || activeSideSession ? (
                  <span
                    aria-hidden="true"
                    className={cn(
                      "inline-block h-2 w-2 rounded-full shrink-0",
                      sideBusy
                        ? cn("bg-[#159987]", !stillMotion && "animate-pulse")
                        : "bg-[#4B44C4]/75",
                    )}
                  />
                ) : null}
              </button>
            ) : null}

            {activeWritingSnapshot ? (
              <div className="inline-flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  data-testid="p4-snapshot-badge-btn"
                  aria-expanded={snapshotPopoverOpen}
                  onClick={() => {
                    setSnapshotPopoverOpen((prev) => !prev);
                    setSeamPopoverOpen(false);
                    setRekeyPlaintext("");
                    setRekeyPopoverOpen(false);
                  }}
                  title="查看本写作会话绑定的轻量 T0 研究快照清单与锁定材料"
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer",
                    snapshotPopoverOpen
                      ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                      : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                  )}
                >
                  <History className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="mr-tabular whitespace-nowrap">
                    T0 基准 {formatSnapshotObservedAt(activeWritingSnapshot.observed_at)}
                  </span>
                  {activeWritingSnapshot.locked_materials_count > 0 ? (
                    <Badge tone="neutral" className="mr-tabular px-1.5 py-0 text-[12px]">
                      锁定 {activeWritingSnapshot.locked_materials_count}
                    </Badge>
                  ) : null}
                  {activeWritingSnapshot.has_pending_refresh ? (
                    <span
                      aria-label="待下一轮写作同步新基准"
                      className="inline-block h-2 w-2 rounded-full bg-[#159987] shrink-0"
                    />
                  ) : null}
                </button>

                <button
                  type="button"
                  data-testid="p4-snapshot-refresh-btn"
                  aria-label="刷新本会话 T0 研究快照"
                  aria-busy={refreshingSnapshot || undefined}
                  disabled={
                    refreshingSnapshot ||
                    sessionBusy ||
                    !snapshotSeam.supportsManualRefresh ||
                    !snapshotSeam.refreshSnapshot
                  }
                  onClick={() => {
                    void handleRefreshSnapshot();
                  }}
                  title={
                    sessionBusy
                      ? "当前写作会话正在执笔中，完成后可刷新研究快照"
                      : "手动刷新本写作会话的 T0 研究基准到最新进展（不影响其他并行写作会话）"
                  }
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed",
                    "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                  )}
                >
                  <RefreshCw
                    className={cn(
                      "h-3.5 w-3.5 shrink-0",
                      refreshingSnapshot && !stillMotion && "animate-spin",
                    )}
                    aria-hidden="true"
                  />
                  <span>{refreshingSnapshot ? "刷新中…" : "刷新快照"}</span>
                </button>
              </div>
            ) : null}

            <button
              type="button"
              data-testid="p4-model-rekey-btn"
              aria-expanded={rekeyPopoverOpen}
              onClick={() => {
                setSnapshotPopoverOpen(false);
                if (rekeyPopoverOpen) {
                  setRekeyPlaintext("");
                  setRekeyPopoverOpen(false);
                } else {
                  openRekeyPanel();
                }
              }}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer",
                activeGenHasAuthError
                  ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg font-semibold"
                  : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
              )}
            >
              <KeyRound className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[180px]">
                {activeGenHasAuthError
                  ? "密钥异常 · 原地更新"
                  : activeSessionModelLabel}
              </span>
            </button>

            <button
              type="button"
              data-testid="p4-route-boundary-btn"
              aria-expanded={seamPopoverOpen}
              onClick={() => {
                setSeamPopoverOpen((prev) => !prev);
                setSnapshotPopoverOpen(false);
                setRekeyPlaintext("");
                setRekeyPopoverOpen(false);
              }}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-[12px] font-medium transition-colors cursor-pointer",
                seamPopoverOpen
                  ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft"
                  : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
              )}
            >
              <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{adapter.discloseBoundaryLabel}</span>
            </button>
          </div>
        </header>

        {/* Single-focus streaming progress bar when busy */}
        {sessionBusy ? (
          <ProgressBar
            label="写作助手正在处理当前请求"
            indeterminate
            tone="accent"
            size="xs"
            flush
          />
        ) : null}

        {/* Collapsible Top Popover 0: T0 Lightweight Snapshot Manifest & Single-Session Manual Refresh */}
        {snapshotPopoverOpen && activeWritingSnapshot ? (
          <div
            data-testid="p4-snapshot-popover"
            className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/75 px-4 py-3 text-[12px] space-y-2.5"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="space-y-0.5 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-mr-ink">
                    本会话 T0 轻快照基准
                  </span>
                  <code
                    data-testid="p4-snapshot-ref"
                    className="rounded bg-white px-1.5 py-0.5 font-mono text-[12px] text-mr-ink-secondary border border-mr-divider"
                  >
                    {activeWritingSnapshot.snapshot_ref}
                  </code>
                  <Badge
                    tone={activeWritingSnapshot.has_pending_refresh ? "accent" : "neutral"}
                    className="text-[12px]"
                  >
                    {activeWritingSnapshot.has_pending_refresh
                      ? "已刷新 · 待下一轮同步"
                      : "基准稳定（未漂移）"}
                  </Badge>
                </div>
                <div className="text-mr-ink-secondary mr-tabular">
                  观测时间：{formatSnapshotObservedAt(activeWritingSnapshot.observed_at)}（
                  <span className="font-mono text-[12px] text-mr-ink-muted">
                    {activeWritingSnapshot.observed_at}
                  </span>
                  ） · {activeWritingSnapshot.question_count} 个问题 ·{" "}
                  {activeWritingSnapshot.cycle_count} 轮研究 ·{" "}
                  {activeWritingSnapshot.visible_work_materials_count} 项可见材料
                </div>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <Button
                  size="sm"
                  variant="secondary"
                  loading={refreshingSnapshot}
                  loadingText="刷新中…"
                  disabled={
                    refreshingSnapshot ||
                    sessionBusy ||
                    !snapshotSeam.supportsManualRefresh ||
                    !snapshotSeam.refreshSnapshot
                  }
                  onClick={() => {
                    void handleRefreshSnapshot();
                  }}
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>刷新本会话快照</span>
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label="收起快照清单"
                  onClick={() => setSnapshotPopoverOpen(false)}
                  className="h-7 w-7 p-0 shrink-0"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>

            {activeSnapshotFeedback ? (
              <div
                data-testid="p4-snapshot-feedback"
                role={activeSnapshotFeedback.tone === "error" ? "alert" : "status"}
                className={cn(
                  "rounded-[10px] border px-3 py-2 text-[12px]",
                  activeSnapshotFeedback.tone === "error"
                    ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg"
                    : "border-mr-accent/30 bg-mr-accent-soft/45 text-mr-ink",
                )}
              >
                {activeSnapshotFeedback.text}
              </div>
            ) : null}

            <div className="space-y-1.5">
              <div className="text-[12px] font-medium text-mr-ink-secondary">
                显式锁定资产版本（按需零拷贝只读 · 共 {activeWritingSnapshot.locked_materials_count} 项）
              </div>
              {activeWritingSnapshot.locked_materials.length === 0 ? (
                <div className="text-mr-ink-muted">
                  未额外锁定特定资产版本；写作助手将基于当前 T0 快照按需查阅本项目全部获授权研究资料。
                </div>
              ) : (
                <ul className="m-0 p-0 list-none flex flex-wrap gap-1.5">
                  {activeWritingSnapshot.locked_materials.map((mat) => (
                    <li
                      key={`${mat.version_ref}:${mat.role}`}
                      className="inline-flex items-center gap-1.5 rounded-[9px] border border-mr-border bg-white px-2.5 py-1 text-[12px]"
                    >
                      <Badge tone="accent" className="text-[12px] px-1.5 py-0">
                        {WRITING_MATERIAL_ROLE_META[mat.role]?.label ?? mat.role}
                      </Badge>
                      <span className="font-medium text-mr-ink truncate max-w-[200px]">
                        {sanitizeDisplayTextNoHex64(mat.display_name)}
                      </span>
                      <span className="text-[12px] text-mr-ink-muted">
                        {mat.custody === "linked_local" ? "本地直连只读" : "按需只读"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ) : null}

        {/* Collapsible Top Popover 1: Honest Capability & Mode Disclosure */}
        {seamPopoverOpen ? (
          <div
            data-testid="p4-route-boundary-panel"
            className="shrink-0 border-b border-mr-divider bg-mr-accent-soft/25 px-4 py-3 text-[12px] space-y-2"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="font-semibold text-mr-ink">
                当前工作台运行模式与后续演进接缝（诚实披露）
              </div>
              <Button
                size="sm"
                variant="ghost"
                aria-label="收起运行模式说明"
                onClick={() => setSeamPopoverOpen(false)}
                className="h-7 w-7 p-0 shrink-0"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </div>
            <ul className="m-0 pl-4 space-y-1 text-mr-ink-secondary leading-[1.55]">
              <li>
                <strong className="text-mr-ink">会话模型：</strong>
                {adapter.discloseBoundaryDetail}
              </li>
              <li>
                <strong className="text-mr-ink">材料挂载与快照基准：</strong>
                {snapshotSeam.discloseBoundaryNote}
              </li>
              <li>
                <strong className="text-mr-ink">侧边旁支对话（/side）：</strong>
                {sideChannelSeam.supported
                  ? "已启用临时只读旁支对话，与主写作并行运行、不改写磁盘成稿，支持清空即焚、一键回填主输入框及 /fork 转为独立正式写作会话。"
                  : sideChannelSeam.unavailableReason}
              </li>
            </ul>
          </div>
        ) : null}

        {/* Collapsible Top Popover 2: Active Model Info & In-Place Re-Key Recovery */}
        {rekeyPopoverOpen ? (
          <div
            data-testid="p4-rekey-panel"
            className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/80 px-4 py-3 text-[12px] space-y-2.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="space-y-0.5">
                <div className="font-semibold text-mr-ink">
                  当前会话写作模型：{activeSessionModelLabel}
                </div>
                <div className="text-mr-ink-muted">
                  输出子目录：
                  <code className="font-mono text-mr-ink">
                    {activeSessionMeta?.outputDirectory ?? "deliverables"}/
                  </code>
                  {workspacePath ? (
                    <>
                      {" "}· 共享目录：<code className="font-mono">{workspacePath}</code>
                    </>
                  ) : null}
                </div>
              </div>
              <Button
                size="sm"
                variant="ghost"
                aria-label="关闭模型与换钥面板"
                onClick={() => {
                  setRekeyPlaintext("");
                  setRekeyPopoverOpen(false);
                }}
                className="h-7 w-7 p-0 shrink-0"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            </div>

            <form
              onSubmit={(e) => void handleInPlaceRekey(e)}
              className="rounded-[12px] border border-mr-border bg-white p-3 space-y-2.5"
            >
              <div className="text-[12px] font-medium text-mr-ink">
                原地替换已绑定外部模型引用的 API 密钥（401 / 403 恢复，不中断当前会话上下文）
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                <label className="space-y-1">
                  <span className="block text-[12px] text-mr-ink-secondary">
                    绑定凭据引用（api_key_ref）
                  </span>
                  <Input
                    autoComplete="off"
                    value={rekeyApiKeyRef}
                    onChange={(e) => setRekeyApiKeyRef(e.target.value)}
                    placeholder="writing-..."
                    data-testid="p4-rekey-ref-input"
                    className="h-8 font-mono text-[12px]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[12px] text-mr-ink-secondary">
                    原绑定接口地址（须保持一致）
                  </span>
                  <Input
                    type="url"
                    autoComplete="off"
                    value={rekeyEndpoint}
                    onChange={(e) => setRekeyEndpoint(e.target.value)}
                    placeholder="https://api.example.com/v1/chat/completions"
                    data-testid="p4-rekey-endpoint-input"
                    className="h-8 text-[12px]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="block text-[12px] text-mr-ink-secondary">
                    原绑定模型名称（须保持一致）
                  </span>
                  <Input
                    autoComplete="off"
                    value={rekeyModel}
                    onChange={(e) => setRekeyModel(e.target.value)}
                    placeholder="例如 claude-sonnet-4-5"
                    data-testid="p4-rekey-model-input"
                    className="h-8 text-[12px]"
                  />
                </label>
              </div>
              <div className="flex flex-wrap items-end gap-2">
                <label className="flex-1 min-w-[240px] space-y-1">
                  <span className="block text-[12px] text-mr-ink-secondary">
                    新的 API 密钥（仅送往独立凭据接口，绝不进入会话草稿、日志或 Prompt）
                  </span>
                  <Input
                    type="password"
                    autoComplete="new-password"
                    value={rekeyPlaintext}
                    onChange={(e) => setRekeyPlaintext(e.target.value)}
                    placeholder="粘贴新的 API Key"
                    data-testid="p4-rekey-input"
                    className="h-9 text-[12.5px]"
                  />
                </label>
                <Button
                  type="submit"
                  size="sm"
                  variant="primary"
                  disabled={
                    !rekeyPlaintext.trim() ||
                    !rekeyApiKeyRef.trim() ||
                    !rekeyEndpoint.trim() ||
                    !rekeyModel.trim() ||
                    rekeySaving
                  }
                  loading={rekeySaving}
                  loadingText="正在更新…"
                  data-testid="p4-rekey-submit-btn"
                  className="h-9"
                >
                  更新密钥并保留会话
                </Button>
              </div>
              {rekeyError ? (
                <div
                  role="alert"
                  className="rounded-[9px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2 text-[12px] text-mr-blocker-fg"
                >
                  {rekeyError}
                </div>
              ) : null}
            </form>
          </div>
        ) : null}

        {/* ── Primary Full-Width Canvas (+ Docked Right `/side` Read-Only Split Pane on Desktop) ── */}
        <div
          data-testid="p4-main-canvas"
          className="flex flex-1 min-w-0 min-h-0 flex-row bg-white overflow-hidden"
        >
          <div className="flex flex-1 min-w-0 min-h-0 flex-col bg-white overflow-hidden">
          {previewFile ? (
            <WritingFilePreviewPane
              file={previewFile}
              workspacePath={workspacePath}
              onClose={() => setPreviewFilePath(null)}
              onInsertForRevision={handleInsertFileForRevision}
              onContentChanged={() => void loadWorkspaceFiles(0)}
              onToast={onToast}
            />
          ) : !isViewingHistory && showLaunchCard ? (
            /* ── View A: Lightweight Writing Launch Card ── */
            <div className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll px-5 sm:px-6 py-5">
              <form
                onSubmit={(e) => void handleLaunchWriting(e)}
                data-testid="p4-launch-card"
                className="mx-auto max-w-[880px] space-y-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-mr-accent-soft text-mr-accent-fg-soft">
                      <MetaTrace variant="assistant" className="h-5 w-5" />
                    </span>
                    <div>
                      <h3 className="m-0 text-[16px] font-semibold text-mr-ink">
                        开写启动卡 · 发起结构化写作任务
                      </h3>
                      <p className="m-0 text-[12.5px] text-mr-ink-secondary">
                        提交后将自动切入干净的写作会话并流式执笔，随后可直接在同一会话中多轮改稿（后续改稿自动沿用本次写作模型配置）。
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Badge tone="neutral">草稿按项目暂存（不含密钥）</Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowLaunchCard(false)}
                      className="text-[12px]"
                    >
                      直接进入对话
                    </Button>
                  </div>
                </div>

                {sessionBusy ? (
                  <div
                    role="status"
                    className="flex items-start gap-2 rounded-[12px] border border-mr-caution-border bg-mr-caution-bg/70 px-3.5 py-2.5 text-[12.5px] text-mr-caution-fg"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      当前会话有回复正在排队或执行中（companion_session_busy）。请稍候片刻待其完成后再提交新写作任务，可先在此整理写作要求与材料。
                    </span>
                  </div>
                ) : null}

                {/* Block 1: Document Type, Presentation Add-on, Task Scope */}
                <section className="rounded-[16px] border border-mr-border bg-mr-surface-subtle/40 p-4 space-y-3.5">
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                    {(["report", "paper", "presentation"] as const).map((docType) => {
                      const meta = WRITING_DOCUMENT_TYPE_META[docType];
                      const Icon = DOC_TYPE_ICONS[docType];
                      const selected = launchDraft.document_type === docType;
                      return (
                        <button
                          key={docType}
                          type="button"
                          data-testid={`p4-doctype-${docType}`}
                          aria-pressed={selected}
                          onClick={() =>
                            patchDraft({
                              document_type: docType,
                              ...(docType === "presentation"
                                ? { include_presentation: false }
                                : {}),
                            })
                          }
                          className={cn(
                            "rounded-[12px] border p-3 text-left transition-colors cursor-pointer space-y-1",
                            selected
                              ? "border-mr-accent bg-mr-accent-soft/65 shadow-[0_2px_10px_rgba(75,68,196,0.08)]"
                              : "border-mr-border bg-white hover:bg-mr-surface-subtle",
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 text-[13.5px] font-semibold text-mr-ink">
                              <Icon
                                className={cn(
                                  "h-4 w-4",
                                  selected ? "text-mr-accent-fg-soft" : "text-mr-ink-muted",
                                )}
                                aria-hidden="true"
                              />
                              <span>{meta.label}</span>
                            </span>
                            {selected ? (
                              <Check
                                className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                                aria-hidden="true"
                              />
                            ) : null}
                          </div>
                          <p className="m-0 text-[12px] leading-[1.45] text-mr-ink-secondary">
                            {meta.hint}
                          </p>
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-mr-divider/80">
                    <div
                      className="flex flex-wrap items-center gap-1.5"
                      role="group"
                      aria-label="工作范围"
                    >
                      <span className="text-[12px] font-medium text-mr-ink-secondary mr-1">
                        工作范围：
                      </span>
                      {(["full_document", "outline", "revision"] as const).map((scope) => {
                        const selected = launchDraft.task_scope === scope;
                        return (
                          <button
                            key={scope}
                            type="button"
                            data-testid={`p4-scope-${scope}`}
                            aria-pressed={selected}
                            onClick={() => patchDraft({ task_scope: scope })}
                            className={cn(
                              "rounded-[9px] border px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors",
                              selected
                                ? "border-mr-navy bg-mr-navy text-white"
                                : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                            )}
                          >
                            {WRITING_TASK_SCOPE_META[scope].label}
                          </button>
                        );
                      })}
                    </div>

                    {launchDraft.document_type !== "presentation" ? (
                      <label className="inline-flex items-center gap-2 text-[13px] font-medium text-mr-ink cursor-pointer select-none">
                        <input
                          type="checkbox"
                          data-testid="p4-include-ppt-checkbox"
                          checked={launchDraft.include_presentation}
                          onChange={(e) =>
                            patchDraft({ include_presentation: e.target.checked })
                          }
                          className="h-4 w-4 rounded border-mr-border accent-[#4B44C4]"
                        />
                        <span>同时制作配套 PPT</span>
                      </label>
                    ) : null}
                  </div>

                  {launchDraft.seedDeliverablePath ? (
                    <div
                      data-testid="p4-seed-deliverable-pill"
                      className="flex items-center justify-between gap-2 rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/50 px-3 py-1.5 text-[12px]"
                    >
                      <span className="truncate text-mr-ink">
                        已指定工作空间前稿：
                        <code className="font-mono font-semibold text-mr-accent-fg-soft ml-1">
                          {launchDraft.seedDeliverablePath}
                        </code>
                      </span>
                      <button
                        type="button"
                        onClick={() => patchDraft({ seedDeliverablePath: null })}
                        aria-label="移除指定前稿"
                        className="rounded-full p-0.5 text-mr-ink-muted hover:bg-white hover:text-mr-ink cursor-pointer shrink-0"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  ) : null}
                </section>

                {/* Block 2: Writing Requirements */}
                <section className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label
                      htmlFor="p4-writing-requirements"
                      className="text-[13.5px] font-semibold text-mr-ink"
                    >
                      写作要求
                    </label>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {QUICK_STARTER_PROMPTS.map((tpl) => (
                        <button
                          key={tpl.label}
                          type="button"
                          onClick={() =>
                            patchDraft({
                              document_type: tpl.docType,
                              include_presentation: tpl.includePpt,
                              task_scope: tpl.scope,
                              requirements: tpl.text,
                            })
                          }
                          className="rounded-full border border-mr-border bg-white px-2.5 py-0.5 text-[12px] text-mr-ink-secondary hover:border-mr-accent-border hover:bg-mr-accent-soft/45 hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
                        >
                          {tpl.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <Textarea
                    ref={launchReqTextareaRef}
                    id="p4-writing-requirements"
                    data-testid="p4-requirements-textarea"
                    rows={5}
                    maxLength={12000}
                    value={launchDraft.requirements}
                    onChange={(e) => patchDraft({ requirements: e.target.value })}
                    placeholder="说明要交付什么内容、给谁阅读、语言与篇幅、希望突出的科学发现，以及需要保留哪些适用边界或负结果……"
                    className="text-[13.5px] leading-[1.65]"
                  />
                  <div className="flex items-center justify-between text-[12px] text-mr-ink-muted mr-tabular">
                    <span>请勿在写作要求中填写任何 API 密钥或私密凭据。</span>
                    <span>{launchDraft.requirements.length.toLocaleString()} / 12,000 字</span>
                  </div>
                </section>

                {/* Block 3: Collapsible Optional Materials & Templates Picker (`writing-inputs/` real mount) */}
                <section className="rounded-[14px] border border-mr-border bg-white overflow-hidden">
                  <button
                    type="button"
                    data-testid="p4-materials-fold-toggle"
                    aria-expanded={materialsSectionOpen}
                    onClick={() => setMaterialsSectionOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left hover:bg-mr-surface-subtle/60 cursor-pointer transition-colors"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <Layers
                        className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="text-[13px] font-semibold text-mr-ink">
                        锁定模板或指定资产版本（可选 · 按需只读取用）
                      </span>
                      {launchDraft.materials.length > 0 ? (
                        <Badge tone="accent" className="mr-tabular">
                          已选 {launchDraft.materials.length} 项
                        </Badge>
                      ) : (
                        <span className="text-[12px] text-mr-ink-muted truncate">
                          不选也能写 · 助手自动从获授权研究资料中取材
                        </span>
                      )}
                    </div>
                    {materialsSectionOpen ? (
                      <ChevronDown
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronRight
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    )}
                  </button>

                  {materialsSectionOpen ? (
                    <div className="border-t border-mr-divider p-4 space-y-3 bg-mr-surface-subtle/30">
                      <p className="m-0 text-[12px] leading-[1.55] text-mr-ink-secondary">
                        选定的精确版本会登记到本会话的轻量 T0 快照清单中，写作时由助手按需只读取用，不再预拷贝大目录或文件；适用于期刊模板、PPT 母版、前稿、修改反馈与图表/书目依赖。
                      </p>

                      {inventory.items.length === 0 && inventory.total_count === 0 ? (
                        <div
                          data-testid="p4-zero-assets-notice"
                          className="rounded-[12px] border border-dashed border-mr-border bg-white p-3.5 text-[12.5px] text-mr-ink-secondary"
                        >
                          当前项目资产库暂无已接纳版本。无需手选材料，直接点击下方「开始写作」即可——助手会自动读取本项目目标、问题定义与已有研究记录。
                        </div>
                      ) : (
                        <>
                          <div className="flex flex-wrap items-end gap-2">
                            <label className="space-y-1 min-w-[180px]">
                              <span className="block text-[12px] font-medium text-mr-ink-secondary">
                                材料用途（6 类）
                              </span>
                              <select
                                value={materialRole}
                                data-testid="p4-material-role-select"
                                onChange={(e) =>
                                  setMaterialRole(
                                    e.target.value as CompanionWritingMaterial["role"],
                                  )
                                }
                                className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[12.5px] text-mr-ink"
                              >
                                {(
                                  Object.entries(WRITING_MATERIAL_ROLE_META) as Array<
                                    [
                                      CompanionWritingMaterial["role"],
                                      { label: string; group: "content" | "template" },
                                    ]
                                  >
                                ).map(([role, meta]) => (
                                  <option key={role} value={role}>
                                    {meta.label}
                                  </option>
                                ))}
                              </select>
                            </label>

                            <label className="space-y-1 flex-1 min-w-[200px]">
                              <span className="block text-[12px] font-medium text-mr-ink-secondary">
                                筛选已加载资产
                              </span>
                              <Input
                                value={assetSearch}
                                onChange={(e) => setAssetSearch(e.target.value)}
                                placeholder="按文件名或路径过滤…"
                                className="h-9 bg-white text-[12.5px]"
                              />
                            </label>
                          </div>

                          {assetNotice ? (
                            <div
                              role="status"
                              className="rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/40 px-3 py-2 text-[12px] text-mr-ink"
                            >
                              {assetNotice}
                            </div>
                          ) : null}

                          <div className="max-h-[210px] overflow-y-auto mr-pane-scroll rounded-[12px] border border-mr-divider bg-white divide-y divide-mr-divider/70">
                            {filteredAssets.length === 0 ? (
                              <div className="px-3 py-4 text-center text-[12px] text-mr-ink-muted">
                                未匹配到符合筛选条件的资产。
                              </div>
                            ) : (
                              filteredAssets.map((item) => {
                                const readableName = sanitizeDisplayTextNoHex64(
                                  writingMaterialLabel(item),
                                );
                                const alreadyAdded = launchDraft.materials.some(
                                  (m) =>
                                    m.version_ref === item.version_ref &&
                                    m.role === materialRole,
                                );
                                return (
                                  <div
                                    key={item.version_ref}
                                    className="flex items-center justify-between gap-2 px-3 py-2 text-[12.5px]"
                                  >
                                    <div className="min-w-0 flex-1">
                                      <div className="font-medium text-mr-ink truncate">
                                        {readableName}
                                      </div>
                                      <div className="text-[12px] text-mr-ink-muted mr-tabular">
                                        版本 v{item.version_number} ·{" "}
                                        {formatByteSize(item.byte_count)} ·{" "}
                                        <span className="font-mono">{item.source_kind}</span>
                                      </div>
                                    </div>
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant={alreadyAdded ? "ghost" : "outline"}
                                      disabled={alreadyAdded}
                                      data-testid={`p4-add-asset-${item.version_ref}`}
                                      onClick={() => handleAddMaterial(item)}
                                      className="h-7 px-2.5 text-[12px] shrink-0"
                                    >
                                      {alreadyAdded ? "已加入" : "+ 加入"}
                                    </Button>
                                  </div>
                                );
                              })
                            )}
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted mr-tabular">
                            <span>
                              已加载 {inventory.items.length} / 共 {inventory.total_count}{" "}
                              项（资产库版次 r{inventory.inventory_revision}）
                            </span>
                            {inventory.has_more ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={loadingMoreAssets}
                                data-testid="p4-load-more-assets-btn"
                                onClick={() => void handleLoadMoreAssets()}
                              >
                                {loadingMoreAssets ? "正在加载下一页…" : "加载更多资产"}
                              </Button>
                            ) : null}
                          </div>
                        </>
                      )}

                      {launchDraft.materials.length > 0 ? (
                        <div className="space-y-1.5 pt-2 border-t border-mr-divider">
                          <div className="text-[12px] font-semibold text-mr-ink">
                            本次已指定材料（{launchDraft.materials.length}）
                          </div>
                          <ul className="m-0 p-0 list-none flex flex-wrap gap-1.5">
                            {launchDraft.materials.map((item) => (
                              <li
                                key={`${item.role}:${item.version_ref}`}
                                className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-white px-2.5 py-1 text-[12px] text-mr-ink"
                              >
                                <Badge tone="accent" className="py-0">
                                  {WRITING_MATERIAL_ROLE_META[item.role].label}
                                </Badge>
                                <span className="font-medium truncate max-w-[220px]">
                                  {sanitizeDisplayTextNoHex64(item.name)}
                                </span>
                                <span className="text-mr-ink-muted mr-tabular">
                                  v{item.version_number}
                                </span>
                                <button
                                  type="button"
                                  aria-label={`移除 ${item.name}`}
                                  onClick={() =>
                                    patchDraft({
                                      materials: launchDraft.materials.filter(
                                        (candidate) => candidate !== item,
                                      ),
                                    })
                                  }
                                  className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                                >
                                  <X className="h-3 w-3" aria-hidden="true" />
                                </button>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </section>

                {/* Block 4: Collapsible Model & Output Directory */}
                <section className="rounded-[14px] border border-mr-border bg-white overflow-hidden">
                  <button
                    type="button"
                    data-testid="p4-model-fold-toggle"
                    aria-expanded={modelSectionOpen}
                    onClick={() => setModelSectionOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left hover:bg-mr-surface-subtle/60 cursor-pointer transition-colors"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <SlidersHorizontal
                        className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="text-[13px] font-semibold text-mr-ink">
                        写作模型与输出目录（可选）
                      </span>
                      <span className="text-[12px] text-mr-ink-muted truncate">
                        {describeWritingModelShort(launchDraft.model, savedCredentials)} ·{" "}
                        {launchDraft.output_directory?.trim() || "deliverables"}/
                      </span>
                    </div>
                    {modelSectionOpen ? (
                      <ChevronDown
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronRight
                        className="h-4 w-4 text-mr-ink-muted shrink-0"
                        aria-hidden="true"
                      />
                    )}
                  </button>

                  {modelSectionOpen ? (
                    <div className="border-t border-mr-divider p-4 space-y-3.5 bg-mr-surface-subtle/30">
                      <div
                        className="flex flex-wrap items-center gap-1.5"
                        role="group"
                        aria-label="内容模型来源"
                      >
                        {(
                          [
                            { kind: "current", label: "当前研究模型（默认）" },
                            { kind: "task_api", label: "外部 API 模型" },
                            { kind: "configured_api", label: "服务端预配置引用" },
                          ] as const
                        ).map((opt) => {
                          const selected = launchDraft.model.kind === opt.kind;
                          return (
                            <button
                              key={opt.kind}
                              type="button"
                              data-testid={`p4-model-kind-${opt.kind}`}
                              aria-pressed={selected}
                              onClick={() => {
                                setNewApiKeyPlaintext("");
                                setLaunchNotice(null);
                                if (opt.kind === "current") {
                                  patchDraft({ model: { kind: "current" } });
                                } else if (opt.kind === "configured_api") {
                                  patchDraft({
                                    model: { kind: "configured_api", config_ref: "" },
                                  });
                                } else {
                                  const firstSaved = savedCredentials[0];
                                  if (firstSaved) {
                                    setCredentialEntryMode("saved");
                                    patchDraft({
                                      model: {
                                        kind: "task_api",
                                        endpoint: firstSaved.endpoint,
                                        model: firstSaved.model,
                                        protocol: firstSaved.protocol,
                                        api_key_ref: firstSaved.api_key_ref,
                                      },
                                    });
                                  } else {
                                    setCredentialEntryMode("new_key");
                                    patchDraft({
                                      model: {
                                        kind: "task_api",
                                        endpoint: "",
                                        model: "",
                                        protocol: "openai_chat_completions",
                                        api_key_ref: "",
                                      },
                                    });
                                  }
                                }
                              }}
                              className={cn(
                                "rounded-[9px] border px-3 py-1.5 text-[12.5px] font-medium cursor-pointer transition-colors",
                                selected
                                  ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                                  : "border-mr-border bg-white text-mr-ink-secondary hover:bg-mr-surface-subtle",
                              )}
                            >
                              {opt.label}
                            </button>
                          );
                        })}
                      </div>

                      {launchDraft.model.kind === "task_api" ? (
                        <div className="space-y-3">
                          {savedCredentials.length > 0 ? (
                            <div className="space-y-1.5">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="text-[12px] font-semibold text-mr-ink">
                                  本项目已保存引用（点选复用，不重复传密钥）
                                </span>
                                <div className="flex items-center gap-1">
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant={
                                      credentialEntryMode === "new_key" ? "secondary" : "ghost"
                                    }
                                    data-testid="p4-add-new-api-btn"
                                    onClick={() => {
                                      setNewApiKeyPlaintext("");
                                      setCredentialEntryMode("new_key");
                                      patchDraft({
                                        model: {
                                          kind: "task_api",
                                          endpoint: "",
                                          model: "",
                                          protocol: "openai_chat_completions",
                                          api_key_ref: "",
                                        },
                                      });
                                    }}
                                    className="h-7 text-[12px]"
                                  >
                                    + 新建外部 API
                                  </Button>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant={
                                      credentialEntryMode === "manual_ref" ? "secondary" : "ghost"
                                    }
                                    onClick={() => {
                                      setNewApiKeyPlaintext("");
                                      setCredentialEntryMode("manual_ref");
                                    }}
                                    className="h-7 text-[12px]"
                                  >
                                    手填已有引用
                                  </Button>
                                </div>
                              </div>

                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                                {savedCredentials.map((cred) => {
                                  const isChosen =
                                    credentialEntryMode === "saved" &&
                                    launchDraft.model.kind === "task_api" &&
                                    launchDraft.model.api_key_ref === cred.api_key_ref;
                                  return (
                                    <button
                                      key={cred.api_key_ref}
                                      type="button"
                                      data-testid={`p4-saved-cred-${cred.model}`}
                                      onClick={() => {
                                        setCredentialEntryMode("saved");
                                        setNewApiKeyPlaintext("");
                                        patchDraft({
                                          model: {
                                            kind: "task_api",
                                            endpoint: cred.endpoint,
                                            model: cred.model,
                                            protocol: cred.protocol,
                                            api_key_ref: cred.api_key_ref,
                                          },
                                        });
                                      }}
                                      className={cn(
                                        "rounded-[11px] border p-2.5 text-left transition-colors cursor-pointer space-y-1",
                                        isChosen
                                          ? "border-mr-accent bg-white shadow-[0_2px_8px_rgba(75,68,196,0.08)]"
                                          : "border-mr-divider bg-white/85 hover:border-mr-border",
                                      )}
                                    >
                                      <div className="flex items-center justify-between gap-2">
                                        <span className="text-[12.5px] font-semibold text-mr-ink truncate">
                                          {cred.label}
                                        </span>
                                        <Badge tone="committed">直接复用</Badge>
                                      </div>
                                      <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                                        {cred.model} · {cred.api_key_ref.slice(0, 14)}…
                                      </div>
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          ) : (
                            <div className="flex items-center gap-2">
                              <Button
                                type="button"
                                size="sm"
                                variant={
                                  credentialEntryMode === "new_key" ? "secondary" : "outline"
                                }
                                onClick={() => {
                                  setNewApiKeyPlaintext("");
                                  setCredentialEntryMode("new_key");
                                }}
                                className="h-7 text-[12px]"
                              >
                                输入新 API 密钥
                              </Button>
                              <Button
                                type="button"
                                size="sm"
                                variant={
                                  credentialEntryMode === "manual_ref" ? "secondary" : "outline"
                                }
                                onClick={() => {
                                  setNewApiKeyPlaintext("");
                                  setCredentialEntryMode("manual_ref");
                                }}
                                className="h-7 text-[12px]"
                              >
                                使用已有凭据引用
                              </Button>
                            </div>
                          )}

                          {credentialEntryMode !== "saved" ? (
                            <div className="rounded-[12px] border border-mr-border bg-white p-3.5 space-y-3">
                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                {credentialEntryMode === "new_key" ? (
                                  <label className="space-y-1">
                                    <span className="block text-[12px] font-medium text-mr-ink">
                                      备注名称（方便本会话复用点选）
                                    </span>
                                    <Input
                                      value={newApiLabel}
                                      onChange={(e) => setNewApiLabel(e.target.value)}
                                      placeholder="例如：论文英文润色"
                                      className="h-9 text-[12.5px]"
                                    />
                                  </label>
                                ) : (
                                  <label className="space-y-1">
                                    <span className="block text-[12px] font-medium text-mr-ink">
                                      已有凭据引用（api_key_ref，不填密钥）
                                    </span>
                                    <Input
                                      autoComplete="off"
                                      maxLength={64}
                                      value={launchDraft.model.api_key_ref}
                                      onChange={(e) =>
                                        patchTaskApi({ api_key_ref: e.target.value })
                                      }
                                      placeholder="例如 writing-..."
                                      className="h-9 font-mono text-[12.5px]"
                                    />
                                  </label>
                                )}

                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    接口协议
                                  </span>
                                  <select
                                    value={launchDraft.model.protocol}
                                    onChange={(e) =>
                                      patchTaskApi({
                                        protocol: e.target
                                          .value as WritingTaskApiModel["protocol"],
                                      })
                                    }
                                    className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[12.5px] text-mr-ink"
                                  >
                                    {(
                                      Object.entries(WRITING_PROTOCOL_LABELS) as Array<
                                        [WritingTaskApiModel["protocol"], string]
                                      >
                                    ).map(([proto, label]) => (
                                      <option key={proto} value={proto}>
                                        {label}
                                      </option>
                                    ))}
                                  </select>
                                </label>
                              </div>

                              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    API 接口地址
                                  </span>
                                  <Input
                                    type="url"
                                    autoComplete="off"
                                    maxLength={2048}
                                    value={launchDraft.model.endpoint}
                                    onChange={(e) =>
                                      patchTaskApi({ endpoint: e.target.value })
                                    }
                                    placeholder="https://api.example.com/v1/chat/completions"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                                <label className="space-y-1">
                                  <span className="block text-[12px] font-medium text-mr-ink">
                                    模型名称
                                  </span>
                                  <Input
                                    autoComplete="off"
                                    maxLength={256}
                                    value={launchDraft.model.model}
                                    onChange={(e) => patchTaskApi({ model: e.target.value })}
                                    placeholder="例如 claude-sonnet-4-5 / gpt-5.2"
                                    className="h-9 text-[12.5px]"
                                  />
                                </label>
                              </div>

                              {credentialEntryMode === "new_key" ? (
                                <div className="space-y-2">
                                  {isManagedCredentialRef(launchDraft.model.api_key_ref) ? (
                                    <p className="m-0 text-[12px] text-mr-caution-fg">
                                      将原地替换引用{" "}
                                      <code className="font-mono">
                                        {launchDraft.model.api_key_ref}
                                      </code>{" "}
                                      的密钥；接口地址与模型名称须保持原绑定一致。
                                    </p>
                                  ) : null}
                                  <div className="flex flex-wrap items-end gap-2.5">
                                    <label className="space-y-1 flex-1 min-w-[240px]">
                                      <span className="block text-[12px] font-medium text-mr-ink">
                                        API 密钥（仅送独立凭据接口，不进草稿与聊天记录）
                                      </span>
                                      <Input
                                        type="password"
                                        autoComplete="new-password"
                                        maxLength={8192}
                                        data-testid="p4-new-api-key-input"
                                        value={newApiKeyPlaintext}
                                        onChange={(e) => setNewApiKeyPlaintext(e.target.value)}
                                        placeholder="粘贴 API Key"
                                        className="h-9 text-[12.5px]"
                                      />
                                    </label>
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="secondary"
                                      data-testid="p4-save-api-key-btn"
                                      disabled={
                                        savingApiKey ||
                                        !newApiKeyPlaintext.trim() ||
                                        !launchDraft.model.endpoint.trim() ||
                                        !launchDraft.model.model.trim()
                                      }
                                      loading={savingApiKey}
                                      loadingText="正在保存…"
                                      onClick={() => void handleSaveNewApiCredentialOnly()}
                                      className="h-9"
                                    >
                                      保存为可复用引用
                                    </Button>
                                  </div>
                                </div>
                              ) : null}
                            </div>
                          ) : (
                            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2 text-[12px] text-mr-ink-secondary">
                              <span>
                                当前选中引用{" "}
                                <code className="font-mono text-mr-ink">
                                  {launchDraft.model.api_key_ref}
                                </code>{" "}
                                · 如遇 401/403 可原地替换密钥
                              </span>
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                onClick={() =>
                                  openRekeyPanel(
                                    launchDraft.model.kind === "task_api"
                                      ? launchDraft.model
                                      : null,
                                  )
                                }
                                className="h-7 text-[12px]"
                              >
                                <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>原地换钥</span>
                              </Button>
                            </div>
                          )}

                          <label className="block space-y-1">
                            <span className="text-[12px] font-medium text-mr-ink-secondary">
                              模型调用说明（可选 · 纯文风/语言要求，勿填密钥）
                            </span>
                            <Textarea
                              rows={2}
                              maxLength={12000}
                              value={launchDraft.model.instructions ?? ""}
                              onChange={(e) =>
                                patchTaskApi({ instructions: e.target.value })
                              }
                              placeholder="例如：保持学术英文精炼表达，避免冗余修饰……"
                              className="bg-white text-[12.5px]"
                            />
                          </label>

                          <p className="m-0 text-[12px] text-mr-ink-muted">
                            安全边界：密钥仅通过独立凭据接口换取引用，绝不写入浏览器存储、聊天 Prompt 或日志；外部模型调用失败时如实报告，不静默切回默认模型代写。
                          </p>
                        </div>
                      ) : null}

                      {launchDraft.model.kind === "configured_api" ? (
                        <label className="block space-y-1">
                          <span className="text-[12px] font-medium text-mr-ink">
                            服务端预配置模型引用名（config_ref，不填写密钥）
                          </span>
                          <Input
                            autoComplete="off"
                            maxLength={64}
                            value={launchDraft.model.config_ref}
                            onChange={(e) =>
                              patchDraft({
                                model: {
                                  kind: "configured_api",
                                  config_ref: e.target.value,
                                },
                              })
                            }
                            placeholder="例如 lab-academic-writer"
                            className="h-9 bg-white text-[12.5px]"
                          />
                        </label>
                      ) : null}

                      {launchNotice ? (
                        <div
                          role="status"
                          className="rounded-[10px] border border-mr-committed-border/60 bg-mr-committed-bg/60 px-3 py-2 text-[12px] text-mr-committed-fg"
                        >
                          {launchNotice}
                        </div>
                      ) : null}

                      <div className="pt-2 border-t border-mr-divider space-y-1">
                        <label className="block space-y-1">
                          <span className="text-[12px] font-medium text-mr-ink">
                            输出子目录（相对路径，留空默认{" "}
                            <code className="font-mono">deliverables/</code>）
                          </span>
                          <Input
                            value={launchDraft.output_directory ?? ""}
                            onChange={(e) =>
                              patchDraft({ output_directory: e.target.value })
                            }
                            placeholder="deliverables"
                            className="h-9 bg-white font-mono text-[12.5px]"
                          />
                        </label>
                        {workspacePath ? (
                          <div className="text-[12px] text-mr-ink-muted break-all">
                            持久化共享目录：<code className="font-mono">{workspacePath}</code>
                          </div>
                        ) : null}
                      </div>
                    </div>
                  ) : null}
                </section>

                {launchError ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-[12px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3.5 py-2.5 text-[12.5px] text-mr-blocker-fg"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{launchError}</span>
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setLaunchDraft(INITIAL_WRITING_LAUNCH_DRAFT);
                      clearScopedWritingDraft(scopeRef);
                      setNewApiKeyPlaintext("");
                      setLaunchError(null);
                      setLaunchNotice(null);
                      onToast("已清空当前项目的未提交写作草稿。", "neutral");
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>清空草稿</span>
                  </Button>

                  <Button
                    type="submit"
                    variant="brand"
                    size="md"
                    data-testid="p4-launch-submit-btn"
                    disabled={
                      !launchDraft.requirements.trim() ||
                      sendingLaunch ||
                      savingApiKey ||
                      sessionBusy
                    }
                    loading={sendingLaunch || savingApiKey}
                    loadingText={savingApiKey ? "正在安全保存凭据…" : "正在提交写作任务…"}
                  >
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    <span>开始写作</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              </form>
            </div>
          ) : (
            /* ── View B: Wide-Screen Real Conversation & Follow-Up Revision Thread ── */
            <>
              {isViewingHistory ? (
                <div
                  role="status"
                  data-testid="p4-history-readonly-banner"
                  className="shrink-0 flex flex-wrap items-center justify-between gap-2 border-b border-mr-divider bg-mr-surface-subtle/80 px-5 py-2 text-[12px] text-mr-ink-secondary"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <History className="h-3.5 w-3.5 text-mr-ink-muted shrink-0" aria-hidden="true" />
                    <span>
                      当前正在只读回看历史会话（会话 {effectiveGeneration}）；如需继续改稿或开启新写作，请切回当前活跃会话。
                    </span>
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setViewedGeneration(null)}
                    className="h-7 px-2.5 text-[12px]"
                  >
                    返回当前活跃会话（会话 {activeGeneration}）
                  </Button>
                </div>
              ) : null}

              <div
                ref={chatScrollRef}
                aria-live="polite"
                data-testid="p4-chat-stream"
                className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll px-5 sm:px-6 py-5"
              >
                <div className="mx-auto max-w-[920px] space-y-4">
                  {generationMessages.length === 0 && activeGenOptimistic.length === 0 ? (
                    <div className="rounded-[16px] border border-dashed border-mr-border bg-mr-surface-subtle/40 p-6 text-center space-y-3">
                      <p className="m-0 text-[13.5px] font-medium text-mr-ink">
                        {isViewingHistory
                          ? `历史会话 ${effectiveGeneration} 暂无公开对话记录。`
                          : `会话 ${activeGeneration} 尚未发出消息。`}
                      </p>
                      <p className="m-0 text-[12.5px] text-mr-ink-secondary">
                        {isViewingHistory
                          ? "共享文件夹中的已有成稿可随时从顶栏「成稿文件」打开查看。"
                          : "你可以直接在下方输入写作或改稿指令，或打开开写启动卡选择文体、模板材料与外部写作模型。"}
                      </p>
                      {!isViewingHistory ? (
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => setShowLaunchCard(true)}
                        >
                          <FilePenLine className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>打开开写启动卡</span>
                        </Button>
                      ) : null}
                    </div>
                  ) : null}

                  {generationMessages.map((msg, idx) => {
                    const key = msg.message_ref ?? `${msg.role}:${idx}`;
                    const timestamp = formatCompanionTimestamp(msg.created_at);

                    if (msg.role === "user") {
                      const launchMeta = parseWritingLaunchTurnMeta(msg);
                      return (
                        <article
                          key={key}
                          data-message-role="user"
                          className="ml-auto max-w-[85%] rounded-[16px] rounded-tr-[6px] bg-[#4B44C4] px-4 py-3 text-white shadow-[0_6px_18px_rgba(75,68,196,0.15)] space-y-2"
                        >
                          <div className="flex items-center justify-between gap-3 text-[12px] text-[#E5E3FF]">
                            <span className="font-medium">研究者</span>
                            {timestamp ? <span className="mr-tabular">{timestamp}</span> : null}
                          </div>
                          <p className="m-0 whitespace-pre-wrap break-words text-[13.5px] leading-[1.65] text-white">
                            {companionMessageBody(msg)}
                          </p>

                          {launchMeta ? (
                            <details className="rounded-[10px] bg-white/12 px-3 py-1.5 text-[12px] text-[#EEF0FF]">
                              <summary className="cursor-pointer font-medium select-none">
                                本次写作配置与来源（非密钥摘要）
                              </summary>
                              <div className="mt-2 space-y-1 text-[#EEF0FF]/95">
                                <div>
                                  文体与范围：
                                  {WRITING_DOCUMENT_TYPE_META[launchMeta.documentType].label}
                                  {launchMeta.includePresentation ? " + 配套 PPT" : ""} ·{" "}
                                  {WRITING_TASK_SCOPE_META[launchMeta.taskScope].label}
                                </div>
                                <div>
                                  写作模型：
                                  {describeWritingModelShort(
                                    launchMeta.model,
                                    savedCredentials,
                                  )}
                                </div>
                                <div>输出目录：{launchMeta.outputDirectory}/</div>
                                {launchMeta.snapshotRef ? (
                                  <div>T0 轻快照：{launchMeta.snapshotRef}</div>
                                ) : null}
                                {launchMeta.basisObservedAt ? (
                                  <div>写作开始基准：{launchMeta.basisObservedAt}</div>
                                ) : null}
                                {launchMeta.materials.length > 0 ? (
                                  <div>
                                    锁定参考材料（按需只读）：
                                    {launchMeta.materials
                                      .map(
                                        (m) =>
                                          `${WRITING_MATERIAL_ROLE_META[m.role].label}:${sanitizeDisplayTextNoHex64(m.pathLabel)}`,
                                      )
                                      .join("；")}
                                  </div>
                                ) : null}
                              </div>
                            </details>
                          ) : null}
                        </article>
                      );
                    }

                    if (msg.role === "system") {
                      return (
                        <div
                          key={key}
                          className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/75 px-3.5 py-2 text-[12px] text-mr-ink-secondary"
                        >
                          {companionMessageBody(msg)}
                        </div>
                      );
                    }

                    return (
                      <StreamingAssistantTurn
                        key={key}
                        message={msg}
                        scopeRef={scopeRef}
                        files={files}
                        modelLabel={activeSessionModelLabel}
                        stillMotion={stillMotion}
                        canRekeyActiveModel={Boolean(activeSessionTaskApi)}
                        onTurnSettled={handleTurnSettled}
                        onOpenPreview={(f) => setPreviewFilePath(f.path)}
                        onOpenRekey={() => openRekeyPanel(activeSessionTaskApi)}
                      />
                    );
                  })}

                  {/* Optimistic in-flight turns before projection refresh arrives */}
                  {activeGenOptimistic.map((turn) => {
                    const userProjected =
                      turn.interactionRef !== null &&
                      generationMessages.some(
                        (m) => m.message_ref === `${turn.interactionRef}:user`,
                      );
                    const assistantProjected =
                      turn.interactionRef !== null &&
                      generationMessages.some(
                        (m) => m.message_ref === `${turn.interactionRef}:assistant`,
                      );
                    return (
                      <React.Fragment key={turn.localId}>
                        {!userProjected ? (
                          <article className="ml-auto max-w-[85%] rounded-[16px] rounded-tr-[6px] bg-[#4B44C4] px-4 py-3 text-white shadow-[0_6px_18px_rgba(75,68,196,0.15)] space-y-2">
                            <div className="flex items-center justify-between gap-3 text-[12px] text-[#E5E3FF]">
                              <span className="font-medium">研究者</span>
                              <span className="mr-tabular">
                                {formatCompanionTimestamp(turn.createdAt)}
                              </span>
                            </div>
                            <p className="m-0 whitespace-pre-wrap break-words text-[13.5px] leading-[1.65] text-white">
                              {turn.userText}
                            </p>
                          </article>
                        ) : null}
                        {!assistantProjected ? (
                          <StreamingAssistantTurn
                            message={{
                              message_ref: turn.interactionRef
                                ? `${turn.interactionRef}:assistant`
                                : undefined,
                              scope_ref: turn.scopeRef,
                              role: "assistant",
                              status: "queued",
                              content: "",
                              created_at: turn.createdAt,
                            }}
                            scopeRef={turn.scopeRef}
                            files={files}
                            modelLabel={
                              turn.launchRequest?.modelLabel ?? activeSessionModelLabel
                            }
                            stillMotion={stillMotion}
                            canRekeyActiveModel={Boolean(activeSessionTaskApi)}
                            onTurnSettled={handleTurnSettled}
                            onOpenPreview={(f) => setPreviewFilePath(f.path)}
                            onOpenRekey={() => openRekeyPanel(activeSessionTaskApi)}
                          />
                        ) : null}
                      </React.Fragment>
                    );
                  })}
                </div>
              </div>

              {/* Bottom Full-Width Follow-Up Revision Composer (active generation only) */}
              {!isViewingHistory ? (
                <form
                  onSubmit={(e) => void handleSendFollowUp(e)}
                  data-testid="p4-chat-composer"
                  className="shrink-0 border-t border-mr-divider bg-mr-surface-subtle/50 px-5 sm:px-6 py-3"
                >
                  <div className="mx-auto max-w-[920px] space-y-2">
                    {attachedPaths.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {attachedPaths.map((path) => (
                          <span
                            key={path}
                            className="inline-flex items-center gap-1.5 rounded-full border border-mr-accent-border bg-white px-2.5 py-0.5 text-[12px] text-mr-ink"
                          >
                            <FileText
                              className="h-3 w-3 text-mr-accent-fg-soft shrink-0"
                              aria-hidden="true"
                            />
                            <code className="font-mono text-[12px]">{path}</code>
                            <button
                              type="button"
                              aria-label={`移除关联成稿 ${path}`}
                              onClick={() =>
                                setAttachedPathsForKey(activeDraftKey, (prev) =>
                                  prev.filter((p) => p !== path),
                                )
                              }
                              className="rounded-full p-0.5 text-mr-ink-muted hover:bg-mr-surface-subtle hover:text-mr-ink cursor-pointer"
                            >
                              <X className="h-3 w-3" aria-hidden="true" />
                            </button>
                          </span>
                        ))}
                      </div>
                    ) : null}

                    {followUpError ? (
                      <div
                        role="alert"
                        className="flex items-start justify-between gap-2 rounded-[10px] border-l-[3px] border-l-[#9E2F2B] bg-mr-blocker-bg px-3 py-2 text-[12px] text-mr-blocker-fg"
                      >
                        <span>{followUpError}</span>
                        <button
                          type="button"
                          aria-label="关闭提示"
                          onClick={() =>
                            setFollowUpErrorForKey(activeDraftKey, null)
                          }
                          className="shrink-0 cursor-pointer"
                        >
                          <X className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      </div>
                    ) : null}

                    <div className="flex items-end gap-2">
                      <label className="flex-1 min-w-0">
                        <span className="sr-only">继续向写作助手提出改稿要求</span>
                        <Textarea
                          ref={chatTextareaRef}
                          rows={2}
                          data-testid="p4-chat-input"
                          value={followUpInput}
                          onChange={(e) => {
                            setFollowUpInputForKey(activeDraftKey, e.target.value);
                            if (followUpError) {
                              setFollowUpErrorForKey(activeDraftKey, null);
                            }
                          }}
                          onKeyDown={(e) => {
                            if (
                              e.key === "Enter" &&
                              !e.shiftKey &&
                              !e.nativeEvent.isComposing
                            ) {
                              e.preventDefault();
                              e.currentTarget.form?.requestSubmit();
                            }
                          }}
                          placeholder="围绕当前稿件继续改稿、调整章节或核对图表（自动沿用当前会话写作模型）…"
                          className="min-h-[56px] max-h-[160px] bg-white text-[13.5px] leading-[1.6]"
                        />
                      </label>

                      <Button
                        type="submit"
                        variant="brand"
                        size="md"
                        data-testid="p4-chat-send-btn"
                        disabled={!followUpInput.trim() || sendingFollowUp}
                        loading={sendingFollowUp}
                        loadingText="发送中…"
                        className="h-[56px] px-4 shrink-0"
                      >
                        <Send className="h-4 w-4" aria-hidden="true" />
                        <span>发送</span>
                      </Button>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-mr-ink-muted">
                      <span>
                        Enter 发送 · Shift+Enter 换行 · 输入 <code className="font-mono">/side</code> 可直接开启只读旁支 · 自动沿用当前会话模型（
                        {activeSessionModelLabel}）
                      </span>
                      <span>
                        输出目录{" "}
                        <code className="font-mono">
                          {activeSessionMeta?.outputDirectory ?? "deliverables"}/
                        </code>
                      </span>
                    </div>
                  </div>
                </form>
              ) : null}
            </>
          )}
          </div>

          {/* Desktop Docked `/side` Read-Only Split Pane (parallel alongside main writing!) */}
          {sideOpen &&
          isDesktopViewport &&
          sideChannelSeam.supported &&
          effectiveSelectedSessionRef ? (
            <div className="flex w-[380px] xl:w-[420px] shrink-0 min-h-0 flex-col">
              <WritingSideThreadPane
                scopeRef={scopeRef}
                parentSessionTitle={selectedSessionSummary?.title?.trim() || "当前写作会话"}
                sideSession={activeSideSession}
                messages={activeSideMessages}
                optimisticTurns={activeSideOptimistic}
                sideInput={sideInput}
                onSideInputChange={(v) => {
                  setSideInputForParent(effectiveSelectedSessionRef, v);
                  if (sideError) {
                    setSideErrorForParent(effectiveSelectedSessionRef, null);
                  }
                }}
                sending={sideSending}
                clearing={sideClearing}
                forking={sideForking}
                error={sideError}
                onDismissError={() =>
                  setSideErrorForParent(effectiveSelectedSessionRef, null)
                }
                stillMotion={stillMotion}
                onSend={(e) => void handleSendSide(e)}
                onClear={() => void handleClearSide()}
                onFork={() => void handleForkSide()}
                onBackfill={handleBackfillFromSide}
                onSettled={handleSideTurnSettled}
                onClose={() => setSideOpen(false)}
              />
            </div>
          ) : null}
        </div>

        {/* Narrow-viewport Sheet fallback for `/side` (< 1024px; never portals on desktop!) */}
        {!isDesktopViewport && sideChannelSeam.supported && effectiveSelectedSessionRef ? (
          <Sheet open={sideOpen} onOpenChange={setSideOpen}>
            <SheetContent side="right" className="p-0 flex flex-col">
              <WritingSideThreadPane
                scopeRef={scopeRef}
                parentSessionTitle={selectedSessionSummary?.title?.trim() || "当前写作会话"}
                sideSession={activeSideSession}
                messages={activeSideMessages}
                optimisticTurns={activeSideOptimistic}
                sideInput={sideInput}
                onSideInputChange={(v) => {
                  setSideInputForParent(effectiveSelectedSessionRef, v);
                  if (sideError) {
                    setSideErrorForParent(effectiveSelectedSessionRef, null);
                  }
                }}
                sending={sideSending}
                clearing={sideClearing}
                forking={sideForking}
                error={sideError}
                onDismissError={() =>
                  setSideErrorForParent(effectiveSelectedSessionRef, null)
                }
                stillMotion={stillMotion}
                onSend={(e) => void handleSendSide(e)}
                onClear={() => void handleClearSide()}
                onFork={() => void handleForkSide()}
                onBackfill={handleBackfillFromSide}
                onSettled={handleSideTurnSettled}
                onClose={() => setSideOpen(false)}
              />
            </SheetContent>
          </Sheet>
        ) : null}

        {/* ── Collapsible Left Shared Workspace Deliverables Drawer (`fetchCompanionFiles`) ── */}
        <Sheet open={filesDrawerOpen} onOpenChange={setFilesDrawerOpen}>
          <SheetContent side="left" data-testid="p4-files-drawer">
            <SheetHeader>
              <SheetTitle className="flex items-center gap-2">
                <FolderOpen
                  className="h-4 w-4 text-mr-accent-fg-soft"
                  aria-hidden="true"
                />
                <span>共享文件夹成稿</span>
                <Badge tone="accent" className="mr-tabular">
                  {totalPrimaryFileCount}
                </Badge>
              </SheetTitle>
              <SheetDescription>
                本项目持久化写作文件夹；点击文本/Markdown/TeX/JSON 文件按需安全预览，支持下载原件或一键带入当前会话改稿。
              </SheetDescription>
            </SheetHeader>

            <div className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/50 px-5 py-2.5 flex items-center gap-2">
              <div className="relative flex-1 min-w-0">
                <Search
                  className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mr-ink-muted"
                  aria-hidden="true"
                />
                <Input
                  value={fileSearch}
                  onChange={(e) => setFileSearch(e.target.value)}
                  placeholder="筛选文件名或子目录…"
                  aria-label="筛选共享文件夹成稿"
                  className="h-8 pl-8 text-[12px] bg-white"
                />
              </div>
              <Button
                size="sm"
                variant="outline"
                disabled={filesLoading}
                onClick={() => void loadWorkspaceFiles(0)}
                className="h-8 px-2.5 text-[12px] shrink-0"
              >
                <RefreshCw
                  className={cn("h-3.5 w-3.5", filesLoading && !stillMotion && "animate-spin")}
                  aria-hidden="true"
                />
                <span>刷新</span>
              </Button>
            </div>

            <SheetBody className="mr-pane-scroll space-y-2.5">
              {workspacePath ? (
                <div className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/55 px-3 py-2 text-[12px] text-mr-ink-muted break-all">
                  目录：<code className="font-mono text-mr-ink-secondary">{workspacePath}</code>
                </div>
              ) : null}

              {filesError ? (
                <div
                  role="alert"
                  className="rounded-[10px] border border-mr-blocker-border bg-mr-blocker-bg/65 px-3 py-2 text-[12px] text-mr-blocker-fg"
                >
                  {filesError}
                </div>
              ) : null}

              {filesLoading && files.length === 0 ? (
                <div className="rounded-[12px] border border-mr-divider bg-mr-surface-subtle/50 p-4 text-[12.5px] text-mr-ink-secondary text-center">
                  正在读取共享文件夹成稿…
                </div>
              ) : primaryFiles.length === 0 ? (
                <div className="rounded-[12px] border border-dashed border-mr-border bg-mr-surface-subtle/50 p-4 text-[12.5px] text-mr-ink-muted text-center">
                  {fileSearch.trim()
                    ? "未匹配到符合筛选条件的成稿文件。"
                    : "共享目录中尚无交付成稿，发起首次写作后将自动显示在这里。"}
                </div>
              ) : (
                primaryFiles.map((file) => {
                  const segments = file.path.split("/");
                  const fileName = segments.pop() ?? file.path;
                  const dirPrefix = segments.join("/");
                  const canDownload = isSafeCompanionDownloadUrl(file);
                  return (
                    <div
                      key={`${file.workspace_ref}:${file.path}`}
                      data-testid={`p4-file-row-${fileName}`}
                      className="rounded-[12px] border border-mr-border bg-white p-3 space-y-2 shadow-[0_1px_4px_rgba(31,42,68,0.04)]"
                    >
                      <div className="flex items-start justify-between gap-2 min-w-0">
                        <button
                          type="button"
                          onClick={() => {
                            setPreviewFilePath(file.path);
                            setFilesDrawerOpen(false);
                          }}
                          className="min-w-0 flex-1 text-left cursor-pointer group space-y-0.5"
                        >
                          <div className="text-[13px] font-semibold text-mr-ink group-hover:text-mr-accent-fg-soft truncate">
                            {fileName}
                          </div>
                          <div className="font-mono text-[12px] text-mr-ink-muted truncate">
                            {dirPrefix ? `${dirPrefix}/` : "根目录"} ·{" "}
                            <span className="mr-tabular">
                              {typeof file.bytes === "number"
                                ? formatByteSize(file.bytes)
                                : "大小未知"}
                            </span>
                          </div>
                        </button>
                        {!file.readable ? (
                          <Badge tone="caution" className="shrink-0">
                            超上限
                          </Badge>
                        ) : null}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <Button
                          size="sm"
                          variant="outline"
                          data-testid={`p4-file-preview-${fileName}`}
                          onClick={() => {
                            setPreviewFilePath(file.path);
                            setFilesDrawerOpen(false);
                          }}
                          className="h-7 px-2.5 text-[12px]"
                        >
                          <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>预览</span>
                        </Button>
                        {canDownload ? (
                          <Button
                            size="sm"
                            variant="outline"
                            asChild
                            className="h-7 px-2.5 text-[12px]"
                          >
                            <a href={file.download_url} download={fileName}>
                              <Download className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>下载</span>
                            </a>
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled
                            className="h-7 px-2.5 text-[12px]"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>下载</span>
                          </Button>
                        )}
                        <Button
                          size="sm"
                          variant="secondary"
                          data-testid={`p4-file-revise-${fileName}`}
                          onClick={() => handleInsertFileForRevision(file)}
                          className="h-7 px-2.5 text-[12px]"
                        >
                          <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>带入改稿</span>
                        </Button>
                      </div>
                    </div>
                  );
                })
              )}

              {filesNextOffset !== null ? (
                <div className="pt-1 text-center">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={filesLoading}
                    onClick={() => void loadWorkspaceFiles(filesNextOffset)}
                  >
                    {filesLoading ? "正在读取更多文件…" : "加载更多文件"}
                  </Button>
                </div>
              ) : null}

              {secondaryFiles.length > 0 ? (
                <div className="pt-2 border-t border-mr-divider">
                  <button
                    type="button"
                    data-testid="p4-secondary-files-toggle"
                    aria-expanded={secondaryFilesOpen}
                    onClick={() => setSecondaryFilesOpen((prev) => !prev)}
                    className="flex w-full items-center justify-between gap-2 rounded-[10px] px-2.5 py-2 text-[12.5px] font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle cursor-pointer"
                  >
                    <span className="inline-flex items-center gap-1.5 truncate">
                      {secondaryFilesOpen ? (
                        <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-4 w-4 shrink-0" aria-hidden="true" />
                      )}
                      <span>历史会话与辅助文件（{secondaryFiles.length}）</span>
                    </span>
                  </button>

                  {secondaryFilesOpen ? (
                    <div className="mt-1.5 space-y-1.5">
                      {secondaryFiles.map((file) => {
                        const fileName = file.path.split("/").pop() ?? file.path;
                        const prefix = file.path.startsWith("writing-inputs/")
                          ? "输入副本"
                          : "历史会话";
                        const canDownload = isSafeCompanionDownloadUrl(file);
                        return (
                          <div
                            key={`${file.workspace_ref}:${file.path}`}
                            className="flex items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-mr-surface-subtle/50 px-3 py-2 text-[12px]"
                          >
                            <button
                              type="button"
                              onClick={() => {
                                setPreviewFilePath(file.path);
                                setFilesDrawerOpen(false);
                              }}
                              className="min-w-0 flex-1 text-left cursor-pointer hover:text-mr-accent-fg-soft"
                            >
                              <div className="font-mono font-medium text-mr-ink truncate">
                                {fileName}
                              </div>
                              <div className="text-mr-ink-muted truncate">
                                {prefix} ·{" "}
                                {typeof file.bytes === "number"
                                  ? formatByteSize(file.bytes)
                                  : "—"}
                              </div>
                            </button>
                            {canDownload ? (
                              <a
                                href={file.download_url}
                                download={fileName}
                                aria-label={`下载 ${fileName}`}
                                className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-mr-ink-secondary hover:bg-white hover:text-mr-ink shrink-0"
                              >
                                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                              </a>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </SheetBody>
          </SheetContent>
        </Sheet>
      </section>
    </div>
  );
}

export function WritingWorkspace(props: WritingWorkspaceProps) {
  return <WritingStudioView {...props} />;
}
