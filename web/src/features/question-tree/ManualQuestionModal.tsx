import * as React from "react";
import {
  AlertCircle,
  ArrowUp,
  BookOpenCheck,
  CheckCircle2,
  Clock,
  FolderOpen,
  GitBranchPlus,
  Loader2,
  RefreshCw,
  Save,
  Search,
  SkipForward,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import {
  adaptManualQuestionCreation,
  cancelManualQuestionCreation,
  confirmManualCreationSeed,
  confirmManualDeepFetchWaiver,
  confirmManualQuestionProposal,
  fetchCurrentManualQuestionCreation,
  fetchManualQuestionCreation,
  openManualQuestionCreation,
  prepareManualCreationUnderstanding,
  ProductError,
  requestManualAiDraft,
  saveManualQuestionProposal,
  sendManualDraftingMessage,
  startManualCreationDeepFetch,
  type AssetReceipt,
  type ManualQuestionCreationRawView,
  type QuestionTreeItem,
} from "@/api";
import type { ToastHandler, WorkbenchData } from "@/app/types";
import { useReplyStream } from "@/chatReplyStream";
import {
  deriveCurrentWorkSummary,
  formatClock,
  formatDeepFetchFreshness,
  mergeDeepFetchLedger,
  type DeepFetchLedger,
} from "@/deepfetchActivity";
import type {
  ManualQuestionContent,
  ManualQuestionCreationView,
  ManualQuestionProposalView,
} from "@/manualCreationTypes";
import {
  CreationUnderstandingCard,
  isMeaningfulField,
  QUESTION_5_FIELD_SPECS,
  ValidationHint,
  WorkMaterialReferencesList,
  type Question5Fields,
} from "@/shared/CreationSharedParts";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import {
  deliverMaterialCommand,
  discardMaterialCommand,
  encodeUploadedFiles,
  fetchMaterialReceiver,
  pendingMaterialCommand,
  setWorkMaterialVisibility,
  stageMaterialCommand,
  workMaterialErrorMessage,
  type PendingMaterialCommand,
  type ServerMaterialSelection,
  type WorkMaterialSubmission,
  type WorkMaterialUpload,
} from "@/workMaterialApi";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  Input,
  Textarea,
} from "@/design-system/ui";
import { LivePulseBeacon, MetaTrace } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  formatManualError,
  hydrateManualResearchReceipt,
  mapCreationBasisToUnderstandingView,
  mapWorkMaterialsToReferenceItems,
} from "./helpers";

export type ManualQuestionModalProps = {
  data: WorkbenchData;
  stillMotion: boolean;
  manualParentRef: string | null;
  selectedNodeRef: string | null;
  onOpenManualCreation: (parentRef: string | null) => void;
  onToast: ToastHandler;
};

type BusyAction =
  | "open"
  | "materials"
  | "seed"
  | "understanding"
  | "deepfetch"
  | "waiver"
  | "ai_draft"
  | "message"
  | "proposal"
  | "confirm"
  | "cancel";

const BLANK_FIELDS: Question5Fields = {
  title: "",
  objective: "",
  completion_criteria: "",
  background: "",
  scope_and_constraints: "",
};

const FIELD_MAX_LENGTHS: Record<keyof ManualQuestionContent, number> = {
  title: 500,
  objective: 8_000,
  completion_criteria: 8_000,
  background: 12_000,
  scope_and_constraints: 12_000,
};

const SEED_INTENT_MAX_LENGTH = 12_000;
const DRAFTING_MESSAGE_MAX_LENGTH = 12_000;

function normalizeFields(fields: Question5Fields): ManualQuestionContent {
  return {
    title: fields.title.trim(),
    objective: fields.objective.trim(),
    completion_criteria: fields.completion_criteria.trim(),
    background: (fields.background ?? "").trim(),
    scope_and_constraints: (fields.scope_and_constraints ?? "").trim(),
  };
}

function fieldsEqual(
  left: ManualQuestionContent,
  right: ManualQuestionContent,
): boolean {
  return (
    left.title === right.title &&
    left.objective === right.objective &&
    left.completion_criteria === right.completion_criteria &&
    left.background === right.background &&
    left.scope_and_constraints === right.scope_and_constraints
  );
}

function validateRequiredFields(fields: Question5Fields): {
  valid: boolean;
  firstMissingKey: keyof ManualQuestionContent | null;
  message: string | null;
} {
  for (const spec of QUESTION_5_FIELD_SPECS) {
    const val = fields[spec.key].trim();
    if (val.length > FIELD_MAX_LENGTHS[spec.key]) {
      return {
        valid: false,
        firstMissingKey: spec.key,
        message: `「${spec.label}」超过字数上限（最多 ${FIELD_MAX_LENGTHS[spec.key].toLocaleString()} 字）。`,
      };
    }
    if (spec.required && !isMeaningfulField(val)) {
      return {
        valid: false,
        firstMissingKey: spec.key,
        message: `请填写真实、有意义的「${spec.label}」。`,
      };
    }
  }
  return { valid: true, firstMissingKey: null, message: null };
}

function isProposalConfirmedState(
  view: ManualQuestionCreationView | null,
  rawStatus?: ManualQuestionCreationRawView["status"] | null,
): boolean {
  if (!view) return false;
  const status: string = view.status;
  return (
    view.receipts.proposal_confirmation.status === "accepted" ||
    status === "confirmed" ||
    status === "confirming" ||
    rawStatus === "confirmed"
  );
}

function isQuestionCommittedState(
  view: ManualQuestionCreationView | null,
): boolean {
  if (!view) return false;
  return (
    view.receipts.question_identity.status === "accepted" ||
    view.status === "completed"
  );
}

function isCommitTerminalFailureState(
  view: ManualQuestionCreationView | null,
): boolean {
  if (!view) return false;
  const status: string = view.status;
  return (
    status === "failed" ||
    status === "cancelled" ||
    status === "stale" ||
    status === "unavailable" ||
    view.receipts.question_content.status === "rejected" ||
    view.receipts.question_identity.status === "rejected"
  );
}

function busyStatusText(action: BusyAction | null): string | null {
  switch (action) {
    case "open":
      return "正在准备手动创建上下文…";
    case "materials":
      return "正在保存附带材料…";
    case "seed":
      return "正在确认初始思路与种子…";
    case "understanding":
      return "正在解析已附带材料…";
    case "deepfetch":
      return "正在启动 DeepFetch 文献深检索…";
    case "waiver":
      return "正在确认跳过检索并进入起草…";
    case "ai_draft":
      return "正在触发 AI 辅助起草…";
    case "message":
      return "正在发送讨论消息…";
    case "proposal":
      return "正在保存问题草案…";
    case "confirm":
      return "正在正式提交并写入问题树…";
    case "cancel":
      return "正在取消本次创建…";
    default:
      return null;
  }
}

export function ManualQuestionModal({
  data,
  stillMotion,
  manualParentRef,
  selectedNodeRef,
  onOpenManualCreation,
  onToast,
}: ManualQuestionModalProps) {
  const isOpen = manualParentRef !== null;

  const treeItems: readonly QuestionTreeItem[] =
    data.snapshot?.question_tree.status === "ready"
      ? data.snapshot.question_tree.items
      : [];

  const resolvedParent = React.useMemo(() => {
    if (!isOpen) return null;
    if (manualParentRef) {
      const exact = treeItems.find((item) => item.question_ref === manualParentRef);
      if (exact) return exact;
    }
    if (selectedNodeRef) {
      const sel = treeItems.find((item) => item.question_ref === selectedNodeRef);
      if (sel) return sel;
    }
    return treeItems[0] ?? null;
  }, [isOpen, manualParentRef, selectedNodeRef, treeItems]);

  const effectiveParentRef =
    (manualParentRef && manualParentRef.trim()) ||
    resolvedParent?.question_ref ||
    null;
  const effectiveQuestRef =
    resolvedParent?.quest_ref ??
    data.activeQuestRef ??
    data.snapshot?.research_space.current_quest.quest_ref ??
    null;

  // Authoritative backend creation context state
  const [rawContext, setRawContext] =
    React.useState<ManualQuestionCreationRawView | null>(null);
  const [researchReceipt, setResearchReceipt] = React.useState<
    (AssetReceipt & { status: "accepted" }) | null
  >(null);
  const [openLoading, setOpenLoading] = React.useState(false);
  const [openError, setOpenError] = React.useState<{
    code: string;
    message: string;
  } | null>(null);
  const [actionError, setActionError] = React.useState<{
    code: string;
    message: string;
  } | null>(null);
  const [commitPollError, setCommitPollError] = React.useState<{
    code: string;
    message: string;
  } | null>(null);
  const [busyAction, setBusyAction] = React.useState<BusyAction | null>(null);

  // Editable form state
  const [intentDraft, setIntentDraft] = React.useState("");
  const [useDeepFetch, setUseDeepFetch] = React.useState(false);
  const [fields, setFields] = React.useState<Question5Fields>(BLANK_FIELDS);
  const fieldsRef = React.useRef<Question5Fields>(BLANK_FIELDS);
  const [savedProposal, setSavedProposal] =
    React.useState<ManualQuestionProposalView | null>(null);
  const savedProposalRef = React.useRef<ManualQuestionProposalView | null>(null);

  // Materials staging + pending sealed delivery
  const [stagedSelections, setStagedSelections] = React.useState<
    ServerMaterialSelection[]
  >([]);
  const [stagedUploads, setStagedUploads] = React.useState<WorkMaterialUpload[]>(
    [],
  );
  const [pendingMaterialCmd, setPendingMaterialCmd] =
    React.useState<PendingMaterialCommand | null>(null);
  const [materialError, setMaterialError] = React.useState<string | null>(null);
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [visibilityBusyRef, setVisibilityBusyRef] = React.useState<string | null>(
    null,
  );

  // Drafting chat state
  const [chatInput, setChatInput] = React.useState("");
  const [pendingChatMessage, setPendingChatMessage] = React.useState<{
    content: string;
    previousTurnRefs: Set<string>;
  } | null>(null);
  const chatTranscriptRef = React.useRef<HTMLDivElement | null>(null);
  const chatInputRef = React.useRef<HTMLTextAreaElement | null>(null);

  // DeepFetch live ledger & clock
  const [deepfetchLedger, setDeepfetchLedger] = React.useState<DeepFetchLedger>({
    streamKey: "",
    items: [],
    entering: [],
    observedAtMsBySequence: {},
  });
  const [clientLastActivityMs, setClientLastActivityMs] = React.useState<
    number | null
  >(null);
  const [nowMs, setNowMs] = React.useState(() => Date.now());

  // Concurrency guards
  const loadSeqRef = React.useRef(0);
  const openAbortRef = React.useRef<AbortController | null>(null);
  const mountedRef = React.useRef(true);
  const isOpenRef = React.useRef(isOpen);
  isOpenRef.current = isOpen;
  const activeCreationIdRef = React.useRef<string | null>(null);
  const awaitingCommitRef = React.useRef(false);
  const pendingCommitCreationIdRef = React.useRef<string | null>(null);
  const finalizingCommitRef = React.useRef<string | null>(null);
  const aiDraftRequestedRef = React.useRef(false);
  const aiDraftBaselineTurnRef = React.useRef<string | null>(null);
  const busyRef = React.useRef<BusyAction | null>(null);

  React.useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const view: ManualQuestionCreationView | null = React.useMemo(() => {
    if (!rawContext) return null;
    return adaptManualQuestionCreation(rawContext, {
      quest_title: data.activeQuestTitle,
      parent_question_title:
        resolvedParent?.title ?? resolvedParent?.objective ?? null,
      research_receipt: researchReceipt,
    });
  }, [
    data.activeQuestTitle,
    rawContext,
    researchReceipt,
    resolvedParent?.objective,
    resolvedParent?.title,
  ]);

  const applyRawResponse = React.useCallback(
    async (
      nextRaw: ManualQuestionCreationRawView,
      signal?: AbortSignal,
    ): Promise<ManualQuestionCreationView> => {
      const receipt = await hydrateManualResearchReceipt(nextRaw, signal);
      if (signal?.aborted || !mountedRef.current) {
        return adaptManualQuestionCreation(nextRaw, {
          quest_title: data.activeQuestTitle,
          parent_question_title:
            resolvedParent?.title ?? resolvedParent?.objective ?? null,
          research_receipt: receipt,
        });
      }
      setRawContext(nextRaw);
      setResearchReceipt(receipt);
      return adaptManualQuestionCreation(nextRaw, {
        quest_title: data.activeQuestTitle,
        parent_question_title:
          resolvedParent?.title ?? resolvedParent?.objective ?? null,
        research_receipt: receipt,
      });
    },
    [data.activeQuestTitle, resolvedParent?.objective, resolvedParent?.title],
  );

  const waitingForSnapshot = Boolean(
    isOpen &&
      (!data.snapshot || data.snapshot.question_tree.loaded === false) &&
      (!effectiveQuestRef || !effectiveParentRef),
  );

  // Open or resume current ManualQuestionCreation context whenever modal opens for a parent
  const openOrResumeContext = React.useCallback(async () => {
    if (!isOpen) return;
    if (waitingForSnapshot) {
      setOpenLoading(true);
      setOpenError(null);
      return;
    }
    if (!effectiveQuestRef || !effectiveParentRef) {
      setOpenLoading(false);
      setOpenError({
        code: "manual_creation_parent_missing",
        message: "当前未确定所属研究项目或上游父问题，请先在问题树中选择一个正式节点。",
      });
      setRawContext(null);
      return;
    }

    const seq = ++loadSeqRef.current;
    openAbortRef.current?.abort();
    const controller = new AbortController();
    openAbortRef.current = controller;
    setOpenLoading(true);
    setOpenError(null);
    setActionError(null);
    setMaterialError(null);

    try {
      const existing = await fetchCurrentManualQuestionCreation(
        effectiveQuestRef,
        effectiveParentRef,
        controller.signal,
      );
      const raw =
        existing ??
        (await openManualQuestionCreation(
          effectiveQuestRef,
          effectiveParentRef,
        ));
      if (seq !== loadSeqRef.current || !mountedRef.current) return;
      if (
        raw.quest_ref !== effectiveQuestRef ||
        raw.parent_question_ref !== effectiveParentRef
      ) {
        throw new ProductError("manual_creation_target_mismatch");
      }
      const adapted = await applyRawResponse(raw, controller.signal);
      if (seq !== loadSeqRef.current || !mountedRef.current) return;

      // Initialize form fields from resumed context
      const initialFields: Question5Fields = {
        ...(adapted.suggested_proposal ??
          adapted.proposal?.content ??
          adapted.seed.value?.fields ??
          BLANK_FIELDS),
      };
      fieldsRef.current = initialFields;
      setFields(initialFields);
      savedProposalRef.current = adapted.proposal;
      setSavedProposal(adapted.proposal);
      setIntentDraft(adapted.seed.value?.intent ?? "");
      setUseDeepFetch(
        adapted.research.decision === "deepfetch" ||
          adapted.seed.value?.deepfetch_preference === "use",
      );
      setStagedSelections([]);
      setStagedUploads([]);
      setChatInput("");
      setPendingChatMessage(null);

      // Check for any locally sealed material submission waiting for retry
      try {
        const pending = await pendingMaterialCommand(`manual:${raw.context_ref}`);
        if (seq === loadSeqRef.current && mountedRef.current) {
          setPendingMaterialCmd(pending);
        }
      } catch (err) {
        if (seq === loadSeqRef.current && mountedRef.current) {
          setMaterialError(workMaterialErrorMessage(err));
        }
      }
    } catch (caught) {
      if (seq !== loadSeqRef.current || !mountedRef.current) return;
      setOpenError(formatManualError(caught));
      setRawContext(null);
    } finally {
      if (seq === loadSeqRef.current && mountedRef.current) {
        setOpenLoading(false);
      }
    }
  }, [
    applyRawResponse,
    effectiveParentRef,
    effectiveQuestRef,
    isOpen,
    waitingForSnapshot,
  ]);

  React.useEffect(() => {
    if (!isOpen) {
      loadSeqRef.current += 1;
      openAbortRef.current?.abort();
      openAbortRef.current = null;
      setRawContext(null);
      setResearchReceipt(null);
      setOpenLoading(false);
      setOpenError(null);
      setActionError(null);
      setCommitPollError(null);
      setMaterialError(null);
      setStagedSelections([]);
      setStagedUploads([]);
      setPendingMaterialCmd(null);
      setPendingChatMessage(null);
      activeCreationIdRef.current = null;
      pendingCommitCreationIdRef.current = null;
      finalizingCommitRef.current = null;
      return;
    }
    void openOrResumeContext();
    return () => {
      openAbortRef.current?.abort();
    };
  }, [isOpen, effectiveQuestRef, effectiveParentRef, waitingForSnapshot, openOrResumeContext]);

  // Refresh active context cleanly (used by polling, stream settle, and material submission)
  const refreshPendingRef = React.useRef(false);
  const refreshManualContext = React.useCallback(async () => {
    if (!rawContext?.context_ref || refreshPendingRef.current) return;
    refreshPendingRef.current = true;
    const contextRef = rawContext.context_ref;
    const seq = ++loadSeqRef.current;
    try {
      const latest = await fetchManualQuestionCreation(contextRef);
      if (seq !== loadSeqRef.current || !mountedRef.current) return;
      setCommitPollError(null);
      await applyRawResponse(latest);
    } catch (caught) {
      if (awaitingCommitRef.current && mountedRef.current) {
        setCommitPollError(formatManualError(caught));
      }
      // Next poll or explicit action retries without discarding accepted turns.
    } finally {
      refreshPendingRef.current = false;
    }
  }, [applyRawResponse, rawContext?.context_ref]);

  // Keep savedProposal & fields synced when backend updates proposal or AI suggestion arrives
  const latestCompletedAssistantTurnRef = React.useMemo(() => {
    if (!view) return null;
    const found = [...view.drafting_session.turns]
      .reverse()
      .find(
        (turn) =>
          turn.role === "assistant" && (turn.status ?? "completed") === "completed",
      );
    return found?.turn_ref ?? null;
  }, [view]);

  React.useEffect(() => {
    const incoming = view?.proposal ?? null;
    if (!incoming) return;
    const current = savedProposalRef.current;
    if (
      current?.ref === incoming.ref &&
      current.hash === incoming.hash &&
      current.status === incoming.status
    ) {
      return;
    }
    const wasDirty =
      current == null || !fieldsEqual(fieldsRef.current, current.content);
    savedProposalRef.current = incoming;
    setSavedProposal(incoming);
    if (!wasDirty || fieldsEqual(fieldsRef.current, incoming.content)) {
      const next = { ...incoming.content };
      fieldsRef.current = next;
      setFields(next);
    }
  }, [view?.proposal]);

  React.useEffect(() => {
    const suggested = view?.suggested_proposal;
    if (!suggested) return;
    const isFormEmpty = QUESTION_5_FIELD_SPECS.every(
      ({ key }) => !fieldsRef.current[key].trim(),
    );
    const hasNewAssistantTurn =
      latestCompletedAssistantTurnRef !== null &&
      latestCompletedAssistantTurnRef !== aiDraftBaselineTurnRef.current;
    if ((aiDraftRequestedRef.current && hasNewAssistantTurn) || isFormEmpty) {
      aiDraftRequestedRef.current = false;
      const next = { ...suggested };
      fieldsRef.current = next;
      setFields(next);
    }
  }, [view?.suggested_proposal, latestCompletedAssistantTurnRef]);

  // Track DeepFetch activity ledger via deepfetchActivity.ts
  const rawDeepfetch = view?.research.deepfetch ?? null;
  const deepfetchEvents = rawDeepfetch?.recent_events ?? [];
  const deepfetchStreamKey = view
    ? `${view.creation_id}:${rawDeepfetch?.run_ref ?? rawDeepfetch?.attempt_ref ?? "df"}`
    : "";

  React.useEffect(() => {
    if (!deepfetchStreamKey) return;
    setDeepfetchLedger((prev) => {
      const next = mergeDeepFetchLedger(
        prev,
        deepfetchStreamKey,
        deepfetchEvents,
        Date.now(),
      );
      if (next !== prev) {
        setClientLastActivityMs(Date.now());
      }
      return next;
    });
  }, [deepfetchStreamKey, deepfetchEvents]);

  // Drafting chat SSE reply stream via useReplyStream
  const pendingAssistantTurn = React.useMemo(() => {
    if (!view) return null;
    return (
      [...view.drafting_session.turns]
        .reverse()
        .find(
          (turn) =>
            turn.role === "assistant" &&
            (turn.status === "queued" || turn.status === "running"),
        ) ?? null
    );
  }, [view]);

  const replyStreamPath =
    view && pendingAssistantTurn
      ? `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/drafting-session/turns/${encodeURIComponent(pendingAssistantTurn.turn_ref.replace(/:assistant$/, ""))}/stream`
      : null;

  const replyPreview = useReplyStream(replyStreamPath, () => {
    void refreshManualContext();
  });

  const pendingMessageProjected = Boolean(
    pendingChatMessage &&
      view?.drafting_session.turns.some(
        (turn) =>
          turn.role === "user" &&
          turn.content === pendingChatMessage.content &&
          !pendingChatMessage.previousTurnRefs.has(turn.turn_ref),
      ),
  );

  React.useEffect(() => {
    if (pendingMessageProjected) setPendingChatMessage(null);
  }, [pendingMessageProjected]);

  // Active polling while DeepFetch, AI draft, drafting assistant reply, or async question commit is running
  const researchRunning = Boolean(
    (rawDeepfetch &&
      ["queued", "running"].includes(rawDeepfetch.status)) ||
      rawContext?.research_path.deepfetch?.status === "accepting" ||
      view?.ai_draft_status === "running",
  );

  const proposalConfirmed = isProposalConfirmedState(view, rawContext?.status);
  const questionCommitted = isQuestionCommittedState(view);
  const commitTerminalFailure = Boolean(
    proposalConfirmed &&
      !questionCommitted &&
      isCommitTerminalFailureState(view),
  );
  const awaitingCommit = Boolean(
    proposalConfirmed && !questionCommitted && !commitTerminalFailure,
  );
  activeCreationIdRef.current = view?.creation_id ?? null;
  awaitingCommitRef.current = awaitingCommit;

  React.useEffect(() => {
    if (!isOpen || (!replyStreamPath && !researchRunning && !awaitingCommit)) {
      return;
    }
    const pollTimer = window.setInterval(() => {
      setNowMs(Date.now());
      void refreshManualContext();
    }, 1500);
    return () => window.clearInterval(pollTimer);
  }, [
    isOpen,
    replyStreamPath,
    researchRunning,
    awaitingCommit,
    refreshManualContext,
  ]);

  // Complete async commit once polling observes question_identity accepted or status completed
  React.useEffect(() => {
    if (!isOpen || !view) return;
    if (awaitingCommit) {
      pendingCommitCreationIdRef.current = view.creation_id;
      return;
    }
    if (
      questionCommitted &&
      pendingCommitCreationIdRef.current === view.creation_id &&
      finalizingCommitRef.current !== view.creation_id
    ) {
      const committedCreationId = view.creation_id;
      pendingCommitCreationIdRef.current = null;
      finalizingCommitRef.current = committedCreationId;
      void (async () => {
        try {
          await data.refreshAll();
        } finally {
          if (mountedRef.current) {
            onToast("后续研究问题已正式添加至问题树。", "committed");
            if (
              isOpenRef.current &&
              activeCreationIdRef.current === committedCreationId
            ) {
              onOpenManualCreation(null);
            }
          }
        }
      })();
    }
  }, [
    awaitingCommit,
    data,
    isOpen,
    onOpenManualCreation,
    onToast,
    questionCommitted,
    view,
  ]);

  React.useEffect(() => {
    const el = chatTranscriptRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [view?.drafting_session.turns, pendingChatMessage, replyPreview?.text]);

  // Guarded action runner
  const runAction = React.useCallback(
    async (action: BusyAction, fn: () => Promise<void>): Promise<boolean> => {
      if (busyRef.current !== null) return false;
      busyRef.current = action;
      setBusyAction(action);
      setActionError(null);
      try {
        await fn();
        return true;
      } catch (caught) {
        if (mountedRef.current) {
          setActionError(formatManualError(caught));
        }
        return false;
      } finally {
        busyRef.current = null;
        if (mountedRef.current) setBusyAction(null);
      }
    },
    [],
  );

  const isTerminal =
    questionCommitted ||
    view?.status === "completed" ||
    view?.status === "cancelled";
  const isWritesUnavailable =
    view?.status === "stale" || view?.status === "unavailable";
  const isBusy = busyAction !== null || openLoading;
  const controlsLocked = Boolean(
    !view ||
      proposalConfirmed ||
      questionCommitted ||
      isTerminal ||
      isWritesUnavailable ||
      isBusy,
  );

  const validation = React.useMemo(
    () => validateRequiredFields(fields),
    [fields],
  );

  const updateField = (key: keyof Question5Fields, value: string) => {
    const next = { ...fieldsRef.current, [key]: value };
    fieldsRef.current = next;
    setFields(next);
    setActionError(null);
  };

  // ── Material Upload & Server Path Staging ──
  const handleLocalFileUpload = async (
    event: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const files = event.currentTarget.files;
    if (!files || files.length === 0) return;
    setMaterialError(null);
    try {
      const encoded = await encodeUploadedFiles(files);
      setStagedUploads((prev) => [...prev, ...encoded]);
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    } finally {
      event.currentTarget.value = "";
    }
  };

  const handleSaveMaterials = async () => {
    if (!view || (stagedSelections.length === 0 && stagedUploads.length === 0)) {
      return;
    }
    setMaterialError(null);
    await runAction("materials", async () => {
      const receiver = await fetchMaterialReceiver(
        `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/material-receiver`,
      );
      const description =
        stagedSelections[0]?.description ||
        stagedUploads.map((item) => item.relative_path).join(", ") ||
        "";
      const submission: WorkMaterialSubmission = {
        receiver,
        selections: stagedSelections,
        ...(stagedUploads.length > 0 ? { uploads: stagedUploads } : {}),
        description,
      };
      const cmd = await stageMaterialCommand(
        `manual:${view.creation_id}`,
        `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/material-references`,
        submission as unknown as Record<string, unknown>,
      );
      setPendingMaterialCmd(cmd);
      try {
        await deliverMaterialCommand(cmd);
        if (mountedRef.current) {
          setPendingMaterialCmd(null);
          setStagedSelections([]);
          setStagedUploads([]);
        }
        await refreshManualContext();
        onToast("附带材料已保存至当前问题草稿。", "committed");
      } catch (caught) {
        if (mountedRef.current) {
          setMaterialError(workMaterialErrorMessage(caught));
        }
      }
    });
  };

  const handleRetryPendingMaterial = async () => {
    if (!pendingMaterialCmd || !view) return;
    setMaterialError(null);
    await runAction("materials", async () => {
      try {
        await deliverMaterialCommand(pendingMaterialCmd);
        if (mountedRef.current) {
          setPendingMaterialCmd(null);
          setStagedSelections([]);
          setStagedUploads([]);
        }
        await refreshManualContext();
        onToast("待重试材料已成功提交。", "committed");
      } catch (caught) {
        if (mountedRef.current) {
          setMaterialError(workMaterialErrorMessage(caught));
        }
      }
    });
  };

  const handleDiscardPendingMaterial = async () => {
    if (!view) return;
    setMaterialError(null);
    try {
      await discardMaterialCommand(`manual:${view.creation_id}`);
      setPendingMaterialCmd(null);
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    }
  };

  const handleToggleMaterialVisibility = async (referenceRef: string) => {
    if (!view) return;
    const allRefs = (view.work_materials ?? []).flatMap((r) => r.references);
    const target = allRefs.find((r) => r.reference_ref === referenceRef);
    const nextVisible = target?.visible_to_agents === false;
    setVisibilityBusyRef(referenceRef);
    setMaterialError(null);
    try {
      await setWorkMaterialVisibility(referenceRef, nextVisible);
      await refreshManualContext();
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    } finally {
      if (mountedRef.current) setVisibilityBusyRef(null);
    }
  };

  // ── Seed Confirmation ──
  const handleConfirmSeed = async () => {
    if (!view) return;
    await runAction("seed", async () => {
      const normalized = normalizeFields(fieldsRef.current);
      const intentText =
        intentDraft.trim() || normalized.title || "围绕父问题拓展后续研究方向";
      const raw = await confirmManualCreationSeed(view.creation_id, {
        intent: intentText,
        fields: normalized,
        accepted_material_bindings:
          rawContext?.seed?.value.accepted_material_bindings ?? [],
        deepfetch_preference: useDeepFetch ? "use" : "skip",
      });
      await applyRawResponse(raw);
      onToast("已确认初始思路与研究种子。", "committed");
    });
  };

  // ── Material Understanding ──
  const handlePrepareUnderstanding = async () => {
    if (!view) return;
    await runAction("understanding", async () => {
      const raw = await prepareManualCreationUnderstanding(view.creation_id);
      await applyRawResponse(raw);
      onToast("已更新对附带材料的课题理解。", "committed");
    });
  };

  // ── Explicit DeepFetch & Waiver ──
  const handleStartDeepFetch = async () => {
    if (!view?.seed.ref || !view.seed.hash) return;
    const seedRef = view.seed.ref;
    const seedHash = view.seed.hash;
    await runAction("deepfetch", async () => {
      const raw = await startManualCreationDeepFetch(
        view.creation_id,
        seedRef,
        seedHash,
      );
      await applyRawResponse(raw);
      onToast("已启动 DeepFetch 文献深检索，正在实时同步进度。", "neutral");
    });
  };

  const handleConfirmWaiver = async () => {
    if (!view?.seed.ref || !view.seed.hash) return;
    const seedRef = view.seed.ref;
    const seedHash = view.seed.hash;
    await runAction("waiver", async () => {
      const raw = await confirmManualDeepFetchWaiver(
        view.creation_id,
        seedRef,
        seedHash,
      );
      await applyRawResponse(raw);
      onToast("已确认跳过文献深检索，可直接起草与提交。", "neutral");
    });
  };

  // ── AI Draft / Rewrite ──
  const handleRequestAiDraft = async () => {
    if (!view) return;
    aiDraftBaselineTurnRef.current = latestCompletedAssistantTurnRef;
    aiDraftRequestedRef.current = true;
    await runAction("ai_draft", async () => {
      const raw = await requestManualAiDraft(view.creation_id, {
        fields: normalizeFields(fieldsRef.current),
        intent: intentDraft.trim() || undefined,
        use_deepfetch: useDeepFetch,
      });
      await applyRawResponse(raw);
    });
  };

  // ── Save Proposal (PUT /proposal) ──
  const persistProposal = React.useCallback(async (): Promise<boolean> => {
    if (
      !view ||
      !view.research.basis_hash ||
      !validateRequiredFields(fieldsRef.current).valid ||
      isTerminal ||
      isWritesUnavailable ||
      proposalConfirmed
    ) {
      return false;
    }
    const normalized = normalizeFields(fieldsRef.current);
    const basis = savedProposalRef.current;
    if (basis?.status === "current" && fieldsEqual(normalized, basis.content)) {
      return true;
    }
    return await runAction("proposal", async () => {
      const raw = await saveManualQuestionProposal(view.creation_id, {
        expected_basis_hash: view.research.basis_hash!,
        expected_input_identity_hash:
          view.creation_basis?.input_identity_hash ?? null,
        expected_proposal_ref: basis?.ref ?? null,
        expected_proposal_hash: basis?.hash ?? null,
        content: normalized,
      });
      const adapted = await applyRawResponse(raw);
      savedProposalRef.current = adapted.proposal;
      if (mountedRef.current) setSavedProposal(adapted.proposal);
    });
  }, [
    applyRawResponse,
    isTerminal,
    isWritesUnavailable,
    proposalConfirmed,
    runAction,
    view,
  ]);

  // ── Drafting Chat Message ──
  const handleSendChat = async () => {
    if (!view) return;
    const message = chatInput.trim();
    if (!message || pendingChatMessage || controlsLocked) return;
    if (message.length > DRAFTING_MESSAGE_MAX_LENGTH) {
      setActionError({
        code: "manual_drafting_message_too_long",
        message: `消息最多 ${DRAFTING_MESSAGE_MAX_LENGTH.toLocaleString()} 字。`,
      });
      return;
    }
    const previousDraft = chatInput;
    setPendingChatMessage({
      content: message,
      previousTurnRefs: new Set(
        view.drafting_session.turns.map((turn) => turn.turn_ref),
      ),
    });
    setChatInput("");
    const ok = await runAction("message", async () => {
      const raw = await sendManualDraftingMessage(
        view.creation_id,
        view.research.basis_hash ?? view.seed.hash ?? null,
        message,
      );
      await applyRawResponse(raw);
    });
    if (mountedRef.current) {
      if (!ok) {
        setPendingChatMessage(null);
        setChatInput((cur) => cur || previousDraft);
      }
      requestAnimationFrame(() => chatInputRef.current?.focus());
    }
  };

  // ── Confirm Final Question (POST /proposal-confirmation) ──
  const handleConfirmFinal = async () => {
    if (!view) return;
    const check = validateRequiredFields(fieldsRef.current);
    if (!check.valid) {
      setActionError({
        code: `${check.firstMissingKey ?? "question"}_invalid`,
        message: check.message ?? "请补齐必填研究问题字段后再确认添加。",
      });
      if (check.firstMissingKey) {
        requestAnimationFrame(() => {
          document
            .querySelector<HTMLElement>(
              `[data-manual-field="${check.firstMissingKey}"]`,
            )
            ?.focus();
        });
      }
      return;
    }

    let committedImmediately = false;
    setCommitPollError(null);
    const ok = await runAction("confirm", async () => {
      const normalized = normalizeFields(fieldsRef.current);
      const raw = await confirmManualQuestionProposal(view.creation_id, {
        content: normalized,
        intent: intentDraft.trim() || normalized.title,
      });
      const updated = await applyRawResponse(raw);
      if (isQuestionCommittedState(updated)) {
        committedImmediately = true;
        pendingCommitCreationIdRef.current = null;
        finalizingCommitRef.current = updated.creation_id;
        await data.refreshAll();
      } else if (
        isProposalConfirmedState(updated, raw.status) &&
        !isCommitTerminalFailureState(updated)
      ) {
        pendingCommitCreationIdRef.current = updated.creation_id;
      }
    });
    if (ok && committedImmediately && mountedRef.current) {
      onToast("后续研究问题已正式添加至问题树。", "committed");
      onOpenManualCreation(null);
    }
  };

  // ── Cancel Creation Context (POST /cancel) ──
  const handleCancelCreation = async () => {
    if (!view) {
      onOpenManualCreation(null);
      return;
    }
    const ok = await runAction("cancel", async () => {
      await cancelManualQuestionCreation(view.creation_id);
      await data.refreshAll();
    });
    if (ok && mountedRef.current) {
      onToast("已取消本次后续问题创建草稿。", "neutral");
      onOpenManualCreation(null);
    }
  };

  // Escape / close cleanly preserves proposal if eligible and resets manualParentRef to null
  const handleDialogOpenChange = (nextOpen: boolean) => {
    if (nextOpen) return;
    if (
      view &&
      view.research.basis_hash &&
      !isTerminal &&
      !isWritesUnavailable &&
      !proposalConfirmed &&
      validateRequiredFields(fieldsRef.current).valid &&
      busyRef.current === null
    ) {
      void persistProposal().finally(() => {
        onOpenManualCreation(null);
      });
      return;
    }
    onOpenManualCreation(null);
  };

  const savedMaterialItems = React.useMemo(
    () => mapWorkMaterialsToReferenceItems(view?.work_materials ?? []),
    [view?.work_materials],
  );

  const understandingView = React.useMemo(
    () =>
      view?.creation_basis
        ? mapCreationBasisToUnderstandingView(view.creation_basis)
        : null,
    [view?.creation_basis],
  );

  const inheritedGoal =
    view?.quest_goal?.goal ??
    data.snapshot?.research_space.current_quest.goal ??
    null;
  const inheritedBackground =
    view?.quest_goal?.background ??
    data.snapshot?.research_space.current_quest.background ??
    null;
  const inheritedCriteria =
    view?.quest_goal?.completion_criteria ??
    data.snapshot?.research_space.current_quest.completion_criteria ??
    null;

  const deepfetchStatus =
    rawContext?.research_path.deepfetch?.status ??
    rawDeepfetch?.status ??
    "not_started";
  const deepfetchFreshness = formatDeepFetchFreshness({
    active: researchRunning,
    lastActivityAt: rawDeepfetch?.last_activity_at,
    lastStdoutAt: rawDeepfetch?.last_stdout_at,
    heartbeatAt: rawDeepfetch?.heartbeat_at,
    clientLastActivityMs,
    nowMs,
  });
  const deepfetchSummaryLine = deriveCurrentWorkSummary(
    deepfetchLedger.items,
    deepfetchStatus,
    researchRunning,
  );

  const canConfirmFinal = Boolean(
    view &&
      validation.valid &&
      !proposalConfirmed &&
      !questionCommitted &&
      !pendingMaterialCmd &&
      !researchRunning &&
      !isTerminal &&
      !isWritesUnavailable &&
      !isBusy,
  );

  const stepLabel = questionCommitted
    ? "已添加问题"
    : awaitingCommit
      ? "正在写入问题树"
      : commitTerminalFailure
        ? "写入未完成"
        : researchRunning
          ? "正在补充检索与起草"
          : view?.seed.ref
            ? "已确认种子 · 完善草案"
            : "填写研究问题";

  const chatSessionReady = Boolean(
    view &&
      view.drafting_session.status !== "closed" &&
      !isTerminal &&
      !isWritesUnavailable,
  );

  const canUseExplicitDeepFetch = Boolean(
    view?.seed.ref &&
      view.seed.hash &&
      rawContext?.capabilities.deepfetch.status === "ready" &&
      !researchRunning &&
      !controlsLocked,
  );

  const canUseExplicitWaiver = Boolean(
    view?.seed.ref &&
      view.seed.hash &&
      view.research.decision !== "waiver" &&
      rawContext?.capabilities.explicit_waiver.status === "ready" &&
      !researchRunning &&
      !controlsLocked,
  );

  const commitReceiptError = React.useMemo(() => {
    if (!view || questionCommitted) return null;
    const identity = view.receipts.question_identity;
    if (
      identity.status === "rejected" ||
      identity.status === "stale" ||
      identity.status === "unavailable"
    ) {
      return formatManualError(identity.reason);
    }
    const content = view.receipts.question_content;
    if (
      content.status === "rejected" ||
      content.status === "stale" ||
      content.status === "unavailable"
    ) {
      return formatManualError(content.reason);
    }
    if (commitTerminalFailure && view.status !== "cancelled") {
      return {
        code: `manual_question_commit_${view.status}`,
        message: "确认已记录，但正式写入问题树未能完成，请刷新状态后检查。",
      };
    }
    return null;
  }, [commitTerminalFailure, questionCommitted, view]);

  const visibleError =
    actionError ??
    commitPollError ??
    (view?.failure
      ? {
          code: view.failure.code,
          message: view.failure.message ?? formatManualError(view.failure).message,
        }
      : commitReceiptError);

  return (
    <>
      <Dialog open={isOpen} onOpenChange={handleDialogOpenChange}>
        <DialogContent
          data-testid="manual-question-modal"
          className="max-w-[min(1160px,calc(100vw-2rem))] h-[min(850px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
        >
          {/* ── Header ── */}
          <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 pr-12 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-mr-accent text-white font-mono text-[14px] font-bold shadow-xs">
                Q+
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <DialogTitle className="text-[16px]">
                    创建后续研究问题
                  </DialogTitle>
                  <Badge tone="neutral" className="max-w-[260px]">
                    <span className="truncate">
                      当前项目 · {data.activeQuestTitle}
                    </span>
                  </Badge>
                  <Badge
                    tone={
                      questionCommitted
                        ? "committed"
                        : commitTerminalFailure
                          ? "blocker"
                          : researchRunning || awaitingCommit
                            ? "running"
                            : "accent"
                    }
                    dot
                    pulse={(researchRunning || awaitingCommit) && !stillMotion}
                  >
                    {openLoading ? "准备上下文中…" : stepLabel}
                  </Badge>
                </div>
                <DialogDescription className="mt-0.5 text-[12px]">
                  自动继承当前研究目标与上游父题上下文，支持附带材料、DeepFetch 检索、AI 协作起草与 5 字段直提入树。
                </DialogDescription>
              </div>
            </div>
          </div>

          {/* ── Opening Loading / Error State ── */}
          {openLoading && !view ? (
            <div
              role="status"
              className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center"
            >
              <Loader2
                className={cn(
                  "h-6 w-6 text-mr-accent-fg-soft",
                  !stillMotion && "animate-spin",
                )}
                aria-hidden="true"
              />
              <div className="space-y-1">
                <div className="text-[14px] font-semibold text-mr-ink">
                  正在打开或恢复后续问题创建上下文…
                </div>
                <p className="m-0 text-[12px] text-mr-ink-secondary">
                  正在从后端读取已有草稿、附带材料与研究目标继承状态。
                </p>
              </div>
            </div>
          ) : openError && !view ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center">
              <AlertCircle
                className="h-7 w-7 text-mr-blocker-fg"
                aria-hidden="true"
              />
              <div
                role="alert"
                className="max-w-[460px] space-y-1.5"
              >
                <div className="text-[15px] font-semibold text-mr-ink">
                  无法打开创建后续研究问题窗口
                </div>
                <p className="m-0 text-[13px] text-mr-ink-secondary">
                  {openError.message}
                </p>
                <details className="mx-auto mt-2 max-w-[360px] rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-3 py-1.5 text-left text-[12px]">
                  <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                    技术详情
                  </summary>
                  <div className="mt-1 font-mono text-mr-ink break-all">
                    {openError.code}
                  </div>
                </details>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void openOrResumeContext()}
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>重试打开</span>
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onOpenManualCreation(null)}
                >
                  关闭
                </Button>
              </div>
            </div>
          ) : view ? (
            <>
              {/* ── 2-Column Body: Left Form + Right Drafting Assistant ── */}
              <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_332px] overflow-hidden bg-[#F8FAFD]">
                {/* LEFT SCROLLABLE WORKFLOW */}
                <div className="min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-4">
                  {visibleError ? (
                    <div
                      role="alert"
                      className="rounded-[12px] border border-mr-blocker-border bg-mr-blocker-bg px-3.5 py-2.5 text-[12px] text-mr-blocker-fg space-y-1"
                    >
                      <div className="flex items-start gap-2">
                        <AlertCircle
                          className="h-4 w-4 shrink-0 mt-0.5"
                          aria-hidden="true"
                        />
                        <span className="font-medium">{visibleError.message}</span>
                      </div>
                      <details className="rounded-[8px] border border-mr-blocker-border/40 bg-white/80 px-2.5 py-1 text-mr-ink">
                        <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
                          技术详情
                        </summary>
                        <div className="mt-1 font-mono break-all">
                          {visibleError.code}
                        </div>
                      </details>
                    </div>
                  ) : null}

                  {awaitingCommit ? (
                    <div
                      role="status"
                      aria-live="polite"
                      data-testid="manual-commit-status-banner"
                      className="flex items-start gap-2.5 rounded-[12px] border border-mr-accent-border/80 bg-[#F4F3FF] px-3.5 py-2.5 text-[12px] text-mr-ink"
                    >
                      <Loader2
                        className={cn(
                          "h-4 w-4 text-mr-accent-fg-soft shrink-0 mt-0.5",
                          !stillMotion && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      <div className="space-y-0.5">
                        <div className="font-semibold text-mr-ink">
                          确认已记录，正在正式写入问题树，请稍候…
                        </div>
                        <p className="m-0 text-mr-ink-secondary">
                          {view.failure || commitPollError
                            ? "后台写入过程中遇到异常，系统正在继续轮询并等待自动重试恢复；你可以查看上方错误提示，或先关闭窗口稍后复查。"
                            : "系统正在后台同步问题内容与问题树节点，正式写入完成后将自动刷新问题树并关闭窗口。"}
                        </p>
                      </div>
                    </div>
                  ) : null}

                  {/* 1. Inherited Quest Goal Banner */}
                  {inheritedGoal ? (
                    <section
                      data-testid="manual-inherited-goal-banner"
                      className="rounded-[14px] border border-mr-accent-border/80 bg-gradient-to-r from-[#F4F3FF] via-white to-white p-3.5 space-y-1.5 text-[12px]"
                    >
                      <div className="font-semibold text-mr-accent-fg-soft">
                        当前研究总目标（自动继承）
                      </div>
                      <p className="m-0 text-[13px] font-medium leading-[1.55] text-mr-ink">
                        {inheritedGoal}
                      </p>
                      {inheritedBackground?.trim() ? (
                        <p className="m-0 text-mr-ink-secondary">
                          <strong className="font-medium text-mr-ink">
                            研究背景：
                          </strong>
                          {inheritedBackground.trim()}
                        </p>
                      ) : null}
                      {inheritedCriteria?.trim() ? (
                        <p className="m-0 text-mr-ink-secondary">
                          <strong className="font-medium text-mr-ink">
                            完成判定：
                          </strong>
                          {inheritedCriteria.trim()}
                        </p>
                      ) : null}
                    </section>
                  ) : null}

                  {/* 2. Parent Question Context Bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-[11px] border border-mr-border bg-white px-3.5 py-2 text-[12px]">
                    <div className="flex items-center gap-2 min-w-0">
                      <GitBranchPlus
                        className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                        aria-hidden="true"
                      />
                      <span className="text-mr-ink-muted shrink-0">
                        关联上游问题：
                      </span>
                      <span className="font-semibold text-mr-ink truncate">
                        将在「
                        {view.parent_question_title ?? view.parent_question_ref}
                        」下创建后续研究问题
                      </span>
                    </div>
                    <span className="font-mono text-mr-ink-muted shrink-0">
                      {view.parent_question_ref}
                    </span>
                  </div>

                  {/* 3. Seed Intent Box + Explicit Seed Confirm */}
                  <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2.5 text-[12px]">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-mr-ink">
                        补充思路或一句话说明
                      </span>
                      <div className="flex items-center gap-2">
                        {view.seed.ref ? (
                          <Badge tone="committed">种子已确认</Badge>
                        ) : (
                          <span className="text-mr-ink-muted">
                            可选 · 用于辅助 AI 起草或固定检索种子
                          </span>
                        )}
                      </div>
                    </div>

                    <Textarea
                      aria-label="补充思路或一句话说明"
                      rows={2}
                      maxLength={SEED_INTENT_MAX_LENGTH}
                      disabled={controlsLocked}
                      value={intentDraft}
                      onChange={(e) => setIntentDraft(e.target.value)}
                      placeholder="可选：简要描述你想拓展的新方向或待解决的科学问题，便于 AI 起草或启动文献检索；你也可以直接手填下方 5 个问题字段。"
                      className="text-[13px]"
                    />

                    {!view.seed.ref ? (
                      <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                        <span className="text-mr-ink-muted">
                          如需显式分步执行检索或跳过检索，可先固定当前思路为种子。
                        </span>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={controlsLocked}
                          loading={busyAction === "seed"}
                          loadingText="确认种子中…"
                          onClick={() => void handleConfirmSeed()}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>确认思路种子</span>
                        </Button>
                      </div>
                    ) : null}
                  </section>

                  {/* 4. Two-Column Action Grid: Materials & DeepFetch / AI Drafting */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                    {/* Left Card: Materials (Upload + Server Picker + Saved List) */}
                    <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2.5 flex flex-col justify-between">
                      <div className="space-y-2.5">
                        <div>
                          <div className="text-[13px] font-semibold text-mr-ink">
                            附带材料（可选）
                          </div>
                          <p className="m-0 mt-0.5 text-mr-ink-secondary">
                            支持上传本地文件或从服务器路径多选原始资料，供课题理解与研究参考。
                          </p>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <label
                            className={cn(
                              "inline-flex h-8 items-center gap-1.5 rounded-[9px] border border-mr-border bg-mr-surface-subtle px-2.5 font-medium text-mr-ink transition-colors",
                              controlsLocked || pendingMaterialCmd
                                ? "opacity-50 cursor-not-allowed"
                                : "hover:bg-white cursor-pointer",
                            )}
                          >
                            <Upload
                              className="h-3.5 w-3.5 text-mr-accent-fg-soft"
                              aria-hidden="true"
                            />
                            <span>上传本地文件</span>
                            <input
                              type="file"
                              multiple
                              disabled={controlsLocked || Boolean(pendingMaterialCmd)}
                              onChange={(e) => void handleLocalFileUpload(e)}
                              className="sr-only"
                            />
                          </label>

                          <Button
                            variant="outline"
                            size="sm"
                            data-testid="manual-pick-server-material-btn"
                            disabled={controlsLocked || Boolean(pendingMaterialCmd)}
                            onClick={() => setPickerOpen(true)}
                          >
                            <FolderOpen
                              className="h-3.5 w-3.5"
                              aria-hidden="true"
                            />
                            <span>选择服务器路径</span>
                          </Button>
                        </div>

                        {materialError ? (
                          <div
                            role="alert"
                            className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-mr-blocker-fg"
                          >
                            {materialError}
                          </div>
                        ) : null}

                        {pendingMaterialCmd ? (
                          <div
                            role="status"
                            className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/55 p-2.5 space-y-2"
                          >
                            <div className="font-semibold text-mr-caution-fg">
                              存在待重试的封存材料提交
                            </div>
                            <p className="m-0 text-mr-ink-secondary">
                              重试将保留原材料与接收位置，不会重复计入。
                            </p>
                            <div className="flex flex-wrap items-center gap-2">
                              <Button
                                variant="primary"
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleRetryPendingMaterial()}
                              >
                                重试提交材料
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                disabled={isBusy}
                                onClick={() => void handleDiscardPendingMaterial()}
                              >
                                放弃待重试记录
                              </Button>
                            </div>
                          </div>
                        ) : null}

                        {stagedSelections.length > 0 || stagedUploads.length > 0 ? (
                          <div className="rounded-[10px] border border-mr-caution-border bg-mr-caution-bg/40 p-2.5 space-y-2">
                            <div className="flex flex-wrap gap-1.5">
                              {stagedSelections.map((sel, idx) => (
                                <span
                                  key={`srv:${sel.absolute_path}:${idx}`}
                                  className="inline-flex items-center gap-1 rounded-[7px] border border-mr-divider bg-white px-2 py-0.5 text-mr-ink"
                                >
                                  <span
                                    className="max-w-[160px] truncate font-mono"
                                    title={sel.absolute_path}
                                  >
                                    {sel.absolute_path.split(/[\\/]/).filter(Boolean).at(-1) ||
                                      sel.absolute_path}
                                  </span>
                                  <button
                                    type="button"
                                    aria-label={`移除路径 ${sel.absolute_path}`}
                                    onClick={() =>
                                      setStagedSelections((prev) =>
                                        prev.filter((_, i) => i !== idx),
                                      )
                                    }
                                    className="text-mr-ink-muted hover:text-mr-blocker-fg cursor-pointer"
                                  >
                                    <X className="h-3 w-3" aria-hidden="true" />
                                  </button>
                                </span>
                              ))}
                              {stagedUploads.map((up, idx) => (
                                <span
                                  key={`up:${up.relative_path}:${idx}`}
                                  className="inline-flex items-center gap-1 rounded-[7px] border border-mr-divider bg-white px-2 py-0.5 text-mr-ink"
                                >
                                  <span className="max-w-[160px] truncate font-mono">
                                    {up.relative_path}
                                  </span>
                                  <button
                                    type="button"
                                    aria-label={`移除上传 ${up.relative_path}`}
                                    onClick={() =>
                                      setStagedUploads((prev) =>
                                        prev.filter((_, i) => i !== idx),
                                      )
                                    }
                                    className="text-mr-ink-muted hover:text-mr-blocker-fg cursor-pointer"
                                  >
                                    <X className="h-3 w-3" aria-hidden="true" />
                                  </button>
                                </span>
                              ))}
                            </div>
                            <Button
                              variant="primary"
                              size="sm"
                              disabled={controlsLocked || Boolean(pendingMaterialCmd)}
                              loading={busyAction === "materials"}
                              loadingText="保存材料中…"
                              onClick={() => void handleSaveMaterials()}
                            >
                              保存所选材料（
                              {stagedSelections.length + stagedUploads.length}）
                            </Button>
                          </div>
                        ) : null}

                        <WorkMaterialReferencesList
                          items={savedMaterialItems}
                          busyRef={visibilityBusyRef}
                          onToggleHidden={
                            controlsLocked
                              ? undefined
                              : (ref) => void handleToggleMaterialVisibility(ref)
                          }
                        />

                        {savedMaterialItems.length > 0 ? (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={controlsLocked || researchRunning}
                            loading={busyAction === "understanding"}
                            loadingText="解析材料中…"
                            onClick={() => void handlePrepareUnderstanding()}
                            className="w-full"
                          >
                            <BookOpenCheck
                              className="h-3.5 w-3.5"
                              aria-hidden="true"
                            />
                            <span>解析已附带材料（生成课题理解）</span>
                          </Button>
                        ) : null}
                      </div>
                    </section>

                    {/* Right Card: AI Draft / Rewrite + DeepFetch & Waiver + Live Activity Stream */}
                    <section className="rounded-[14px] border border-mr-border bg-white p-3.5 space-y-2.5 flex flex-col justify-between">
                      <div className="space-y-2.5">
                        <div>
                          <div className="text-[13px] font-semibold text-mr-ink">
                            AI 辅助起草与文献检索
                          </div>
                          <p className="m-0 mt-0.5 text-mr-ink-secondary">
                            结合继承目标、已附带材料与当前填写内容生成结构化草稿，或显式运行/跳过 DeepFetch 检索。
                          </p>
                        </div>

                        <label className="flex items-center gap-2 rounded-[9px] border border-mr-divider bg-mr-surface-subtle/60 px-2.5 py-2 cursor-pointer">
                          <input
                            type="checkbox"
                            checked={useDeepFetch}
                            disabled={controlsLocked || researchRunning}
                            onChange={(e) =>
                              setUseDeepFetch(e.currentTarget.checked)
                            }
                            className="h-3.5 w-3.5 accent-[#5349D6] cursor-pointer"
                          />
                          <span className="font-medium text-mr-ink">
                            同时运行文献深检索（DeepFetch）
                          </span>
                        </label>

                        <Button
                          variant="secondary"
                          size="sm"
                          data-testid="manual-ai-draft-btn"
                          disabled={controlsLocked || researchRunning}
                          loading={busyAction === "ai_draft" || researchRunning}
                          loadingText="AI 正在生成问题草稿…"
                          onClick={() => void handleRequestAiDraft()}
                          className="w-full"
                        >
                          <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>AI 生成 / 重写问题草稿</span>
                        </Button>

                        {/* Explicit DeepFetch / Waiver Path Buttons after Seed Confirmed */}
                        {view.seed.ref ? (
                          <div className="flex flex-wrap items-center gap-2 pt-0.5">
                            {canUseExplicitDeepFetch ? (
                              <Button
                                variant="outline"
                                size="sm"
                                loading={busyAction === "deepfetch"}
                                loadingText="启动检索中…"
                                onClick={() => void handleStartDeepFetch()}
                                className="flex-1"
                              >
                                <Search className="h-3.5 w-3.5" aria-hidden="true" />
                                <span>启动 DeepFetch</span>
                              </Button>
                            ) : null}
                            {canUseExplicitWaiver ? (
                              <Button
                                variant="ghost"
                                size="sm"
                                loading={busyAction === "waiver"}
                                loadingText="记录跳过中…"
                                onClick={() => void handleConfirmWaiver()}
                                className="flex-1"
                              >
                                <SkipForward
                                  className="h-3.5 w-3.5"
                                  aria-hidden="true"
                                />
                                <span>跳过检索直接起草</span>
                              </Button>
                            ) : null}
                          </div>
                        ) : null}

                        {/* Live DeepFetch Status & Activity Stream */}
                        {rawDeepfetch && rawDeepfetch.status !== "not_started" ? (
                          <div
                            data-testid="manual-deepfetch-progress"
                            className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 p-2.5 space-y-2"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="flex items-center gap-1.5 font-semibold text-mr-ink">
                                {researchRunning ? (
                                  <LivePulseBeacon
                                    color="#5349D6"
                                    active={!stillMotion}
                                    size="sm"
                                  />
                                ) : (
                                  <CheckCircle2
                                    className="h-3.5 w-3.5 text-mr-committed-fg shrink-0"
                                    aria-hidden="true"
                                  />
                                )}
                                <span>{deepfetchSummaryLine}</span>
                              </div>
                              {deepfetchFreshness ? (
                                <span className="inline-flex items-center gap-1 font-mono text-mr-ink-muted mr-tabular">
                                  <Clock className="h-3 w-3" aria-hidden="true" />
                                  <span>{deepfetchFreshness}</span>
                                </span>
                              ) : null}
                            </div>

                            {deepfetchLedger.items.length > 0 ? (
                              <ul
                                role="log"
                                aria-label="DeepFetch 检索进度"
                                className="m-0 p-0 list-none space-y-1 max-h-[150px] overflow-y-auto mr-pane-scroll"
                              >
                                {deepfetchLedger.items.map((ev) => {
                                  const obsMs =
                                    deepfetchLedger.observedAtMsBySequence?.[
                                      ev.sequence
                                    ];
                                  return (
                                    <li
                                      key={ev.sequence}
                                      className={cn(
                                        "flex items-start gap-1.5",
                                        ev.status === "failed"
                                          ? "text-mr-blocker-fg"
                                          : "text-mr-ink-secondary",
                                      )}
                                    >
                                      {obsMs ? (
                                        <span className="font-mono text-mr-ink-muted shrink-0 mr-tabular">
                                          {formatClock(obsMs)}
                                        </span>
                                      ) : null}
                                      <span>{ev.label}</span>
                                    </li>
                                  );
                                })}
                              </ul>
                            ) : null}
                          </div>
                        ) : view.research.decision === "waiver" ? (
                          <div className="rounded-[9px] border border-mr-committed-border bg-mr-committed-bg/50 px-2.5 py-1.5 text-mr-committed-fg font-medium">
                            已明确跳过文献深检索，可直接完善下方问题字段并提交。
                          </div>
                        ) : null}
                      </div>
                    </section>
                  </div>

                  {/* 5. Conditional CreationUnderstandingCard */}
                  {understandingView ? (
                    <CreationUnderstandingCard basis={understandingView} />
                  ) : null}

                  {/* 6. 5 QuestionContent Fields + Save Proposal */}
                  <section className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="text-[14px] font-semibold text-mr-ink">
                        研究问题详情（3 项必填，2 项可选 · 填完即可直接添加）
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <ValidationHint
                          ok={validation.valid}
                          text={
                            validation.valid
                              ? "必填内容已齐备"
                              : validation.message ?? "待补齐标题、核心目标与完成标准"
                          }
                        />
                        {view.research.basis_hash ? (
                          <Button
                            variant="outline"
                            size="sm"
                            disabled={!validation.valid || controlsLocked}
                            loading={busyAction === "proposal"}
                            loadingText="保存草案中…"
                            onClick={() => void persistProposal()}
                          >
                            <Save className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>
                              {savedProposal?.status === "current" &&
                              fieldsEqual(
                                normalizeFields(fields),
                                savedProposal.content,
                              )
                                ? "草案已保存"
                                : "保存草案"}
                            </span>
                          </Button>
                        ) : null}
                      </div>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                      {QUESTION_5_FIELD_SPECS.map((spec) => (
                        <label
                          key={spec.key}
                          className={cn(
                            "block space-y-1",
                            spec.fullWidth && "md:col-span-2",
                          )}
                        >
                          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                            <span>{spec.label}</span>
                            {spec.required ? (
                              <Badge tone="accent" className="py-0">
                                必填
                              </Badge>
                            ) : (
                              <span className="font-normal text-mr-ink-muted">
                                可选
                              </span>
                            )}
                          </span>
                          {spec.rows === 1 ? (
                            <Input
                              data-manual-field={spec.key}
                              aria-label={spec.label}
                              aria-required={spec.required}
                              maxLength={FIELD_MAX_LENGTHS[spec.key]}
                              disabled={controlsLocked}
                              value={fields[spec.key]}
                              onChange={(e) =>
                                updateField(spec.key, e.target.value)
                              }
                              onBlur={() => {
                                if (
                                  view.research.basis_hash &&
                                  validateRequiredFields(fieldsRef.current).valid
                                ) {
                                  void persistProposal();
                                }
                              }}
                              placeholder={spec.placeholder}
                              className="h-9 text-[13px]"
                            />
                          ) : (
                            <Textarea
                              data-manual-field={spec.key}
                              aria-label={spec.label}
                              aria-required={spec.required}
                              rows={spec.rows}
                              maxLength={FIELD_MAX_LENGTHS[spec.key]}
                              disabled={controlsLocked}
                              value={fields[spec.key]}
                              onChange={(e) =>
                                updateField(spec.key, e.target.value)
                              }
                              onBlur={() => {
                                if (
                                  view.research.basis_hash &&
                                  validateRequiredFields(fieldsRef.current).valid
                                ) {
                                  void persistProposal();
                                }
                              }}
                              placeholder={spec.placeholder}
                              className="text-[13px]"
                            />
                          )}
                        </label>
                      ))}
                    </div>

                    {/* Folded Technical Details (strictly collapsed, zero raw 64-hex in primary surface) */}
                    <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/70 px-3 py-2 text-[12px]">
                      <summary className="cursor-pointer font-medium text-mr-ink-secondary hover:text-mr-ink select-none">
                        技术详情
                      </summary>
                      <dl className="mt-2 mb-0 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1.5">
                        <div>
                          <dt className="text-mr-ink-muted">创建上下文</dt>
                          <dd className="m-0 font-mono text-mr-ink break-all">
                            {view.creation_id} · {view.status}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-mr-ink-muted">种子状态</dt>
                          <dd className="m-0 font-mono text-mr-ink break-all">
                            {view.seed.ref ?? "未确认"}
                            {view.seed.hash ? ` · ${view.seed.hash}` : ""}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-mr-ink-muted">研究依据校验值</dt>
                          <dd className="m-0 font-mono text-mr-ink break-all">
                            {view.research.basis_hash ?? "尚未生成"}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-mr-ink-muted">草案标识</dt>
                          <dd className="m-0 font-mono text-mr-ink break-all">
                            {savedProposal
                              ? `${savedProposal.ref} (${savedProposal.status}) · ${savedProposal.hash}`
                              : "尚未保存"}
                          </dd>
                        </div>
                      </dl>
                    </details>
                  </section>
                </div>

                {/* RIGHT SIDEBAR: 问题起草助手 (Drafting Chat with SSE useReplyStream) */}
                <aside
                  aria-label="问题起草助手"
                  data-testid="manual-drafting-session"
                  className="flex flex-col min-h-[260px] lg:min-h-0 border-t lg:border-t-0 lg:border-l border-mr-divider bg-white overflow-hidden"
                >
                  <div className="shrink-0 border-b border-mr-divider px-4 py-3 space-y-1">
                    <div className="flex items-center gap-2">
                      <MetaTrace
                        variant="entry"
                        className="h-4 w-4 text-mr-accent-fg-soft"
                      />
                      <span className="text-[13px] font-semibold text-mr-ink">
                        问题起草助手
                      </span>
                    </div>
                    <p className="m-0 text-[12px] text-mr-ink-secondary">
                      与助手讨论未知点、完成标准与约束边界，实时流式回复。
                    </p>
                  </div>

                  <div
                    ref={chatTranscriptRef}
                    aria-live="polite"
                    className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3.5 space-y-2.5 text-[12px]"
                  >
                    {view.drafting_session.turns.length === 0 &&
                    !pendingChatMessage ? (
                      <div className="rounded-[11px] border border-dashed border-mr-border bg-mr-surface-subtle/60 p-3 leading-[1.6] text-mr-ink-secondary">
                        可以直接讨论问题表述、边界范围或是否需要勾选 DeepFetch 检索；也可以直接点左侧「AI 生成 / 重写问题草稿」。
                      </div>
                    ) : (
                      view.drafting_session.turns.map((turn) => {
                        const isLiveTurn =
                          turn.turn_ref === pendingAssistantTurn?.turn_ref;
                        const displayBody = isLiveTurn
                          ? replyPreview?.text || turn.content || "正在思考回复…"
                          : turn.content ||
                            (turn.status === "failed"
                              ? "回复未能完成，请重试。"
                              : "");

                        return (
                          <div
                            key={turn.turn_ref}
                            className={cn(
                              "rounded-[11px] px-3 py-2 space-y-1 leading-[1.55]",
                              turn.role === "user"
                                ? "ml-6 bg-mr-accent text-white"
                                : "mr-3 border border-mr-divider bg-mr-surface-subtle text-mr-ink",
                            )}
                          >
                            <div
                              className={cn(
                                "text-[12px] font-medium",
                                turn.role === "user"
                                  ? "text-white"
                                  : "text-mr-ink-muted",
                              )}
                            >
                              {turn.role === "user" ? "你" : "研究助手"}
                            </div>
                            <div className="whitespace-pre-wrap break-words">
                              {displayBody}
                            </div>
                          </div>
                        );
                      })
                    )}

                    {pendingChatMessage && !pendingMessageProjected ? (
                      <>
                        <div className="ml-6 rounded-[11px] bg-mr-accent px-3 py-2 space-y-1 leading-[1.55] text-white">
                          <div className="text-[12px] font-medium text-white">
                            你
                          </div>
                          <div className="whitespace-pre-wrap break-words">
                            {pendingChatMessage.content}
                          </div>
                        </div>
                        <div className="mr-3 rounded-[11px] border border-mr-divider bg-mr-surface-subtle px-3 py-2 space-y-1 leading-[1.55] text-mr-ink">
                          <div className="text-[12px] font-medium text-mr-ink-muted">
                            研究助手
                          </div>
                          <div>正在思考回复…</div>
                        </div>
                      </>
                    ) : null}
                  </div>

                  <div className="shrink-0 border-t border-mr-divider p-3 space-y-1.5 bg-mr-surface-subtle/40">
                    <div className="flex items-end gap-1.5">
                      <Textarea
                        ref={chatInputRef}
                        rows={2}
                        aria-label="和问题起草助手讨论"
                        maxLength={DRAFTING_MESSAGE_MAX_LENGTH}
                        disabled={
                          !chatSessionReady ||
                          controlsLocked ||
                          Boolean(pendingChatMessage)
                        }
                        value={chatInput}
                        onChange={(e) => setChatInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (
                            e.key === "Enter" &&
                            !e.shiftKey &&
                            !e.nativeEvent.isComposing
                          ) {
                            e.preventDefault();
                            void handleSendChat();
                          }
                        }}
                        placeholder="讨论要解决的未知、适用范围，或让助手提出改进建议……"
                        className="min-h-[56px] bg-white text-[12px]"
                      />
                      <Button
                        variant="primary"
                        size="sm"
                        aria-label="发送讨论消息"
                        disabled={
                          !chatSessionReady ||
                          controlsLocked ||
                          Boolean(pendingChatMessage) ||
                          !chatInput.trim()
                        }
                        onClick={() => void handleSendChat()}
                        className="h-9 w-9 p-0 shrink-0"
                      >
                        <ArrowUp className="h-4 w-4" aria-hidden="true" />
                      </Button>
                    </div>
                    <div className="text-[12px] text-mr-ink-muted">
                      Enter 发送 · Shift+Enter 换行
                    </div>
                  </div>
                </aside>
              </div>

              {/* ── Sticky Footer ── */}
              <footer className="shrink-0 flex flex-wrap items-center justify-between gap-3 border-t border-mr-border bg-white px-5 py-3 text-[12px]">
                <span aria-live="polite" className="font-medium text-mr-ink">
                  {busyStatusText(busyAction) ??
                    (questionCommitted
                      ? "新研究问题已添加并写入问题树。"
                      : commitTerminalFailure
                        ? "确认已记录，但正式写入问题树未能完成，请查看上方错误提示。"
                        : awaitingCommit
                          ? "确认已记录，正在正式写入问题树，请稍候…"
                          : researchRunning
                            ? "正在进行文献检索与草稿生成，完成后即可确认添加。"
                            : validation.valid
                              ? "所有必填内容已就绪，可直接点击「确认添加问题」。"
                              : "请补齐 3 项必填内容（标题、核心目标、完成标准）后确认添加问题。")}
                </span>

                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={isTerminal || proposalConfirmed || isBusy}
                    loading={busyAction === "cancel"}
                    loadingText="取消中…"
                    onClick={() => void handleCancelCreation()}
                  >
                    取消创建
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={isBusy}
                    onClick={() => handleDialogOpenChange(false)}
                  >
                    关闭窗口
                  </Button>
                  <Button
                    variant="primary"
                    size="md"
                    data-testid="manual-confirm-add-btn"
                    disabled={!canConfirmFinal}
                    loading={busyAction === "confirm" || awaitingCommit}
                    loadingText={
                      awaitingCommit ? "正在写入问题树…" : "正在提交确认…"
                    }
                    onClick={() => void handleConfirmFinal()}
                  >
                    <GitBranchPlus className="h-4 w-4" aria-hidden="true" />
                    <span>
                      {questionCommitted
                        ? "问题已添加"
                        : commitTerminalFailure
                          ? "写入未完成"
                          : "确认添加问题"}
                    </span>
                  </Button>
                </div>
              </footer>
            </>
          ) : null}
        </DialogContent>
      </Dialog>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        onConfirmSelection={(selection) => {
          setStagedSelections((prev) => {
            const exists = prev.some(
              (item) =>
                item.kind === selection.kind &&
                item.absolute_path === selection.absolute_path,
            );
            return exists ? prev : [...prev, selection];
          });
        }}
      />
    </>
  );
}
