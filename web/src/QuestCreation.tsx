import { useWorkMaterialDraft, WorkMaterialFields, WorkMaterialReferences } from "./WorkMaterialForm";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import {
  cancelQuest,
  confirmQuest,
  createQuest,
  fetchQuestCreation,
  generateQuestionProposal,
  observeHostCompute,
  prepareAcquisitionSession,
  ProductError,
  reviseQuestDraft,
  saveQuestionProposal,
  sendIntentMessage,
  startNewIntentSession,
  type IntentSessionTurn,
  type DeepFetchActivityEvent,
  type LegacyQuestDraft,
  type QuestionContent,
  type QuestReceiptState,
  type ResearchAssetItem,
  type QuestCreationView,
  type QuestDraft,
} from "./api";
import { RESEARCH_STYLES } from "./researchStyle";
import { TimeBudgetField } from "./TimeBudgetField";
import { timeBudgetLabel, validTimeBudget } from "./timeBudget";
import { CreationUnderstanding } from "./CreationUnderstanding";
import { SearchSourcesSettings } from "./SearchSourcesSettings";
import { MetaTrace } from "./MetaTrace";
import "./quest-creation.css";
import { FirstQuestionProgress, currentDeepFetch, currentProposalGeneration, preparationRetryBlocked, preparationReconciliationCopy } from "./FirstQuestionProgress";
import { useReplyStream } from "./chatReplyStream";
import { useSmoothFollowScroll } from "./useSmoothFollowScroll";

type PendingIntentMessage = {
  content: string;
  basisRevision: number;
  knownTurnRefs: string[];
};

const BOUNDARY_COMPLETION_MAX_LENGTH = 4_000;
const BOUNDARY_EXCLUSIONS_MAX_LENGTH = 8_000;
const BOUNDARY_SEGMENT_SEPARATOR = "\n\n范围与排除：";
const BOUNDARY_RAW_INPUT_MAX_LENGTH =
  BOUNDARY_COMPLETION_MAX_LENGTH + BOUNDARY_EXCLUSIONS_MAX_LENGTH;
const BOUNDARY_CANONICAL_INPUT_MAX_LENGTH =
  BOUNDARY_RAW_INPUT_MAX_LENGTH +
  BOUNDARY_SEGMENT_SEPARATOR.length;

const blankDraft: QuestDraft = {
  goal: "",
  completion_criteria: "",
  time_budget: "30d",
  research_style: "balanced",
  route: "direct",
  resource_envelope_ref: null,
  resource_envelope_hash: null,
  literature: {
    mode: "oa_then_institution",
    library_entry_url: "",
    institution_required: false,
    scope_exclusions: "",
    accepted_material_bindings: [],
  },
  background_and_initial_direction: "",
};

const proposalFields: Array<{
  key: keyof QuestionContent;
  label: string;
  code: string;
  required?: boolean;
  rows: number;
  full?: boolean;
  placeholder: string;
}> = [
  {
    key: "title",
    label: "首问题标题",
    code: "title",
    required: true,
    rows: 1,
    full: true,
    placeholder: "简短、稳定的导航标题",
  },
  {
    key: "unknown_statement",
    label: "首问题要解决的未知",
    code: "unknown_statement",
    required: true,
    rows: 3,
    placeholder: "真正还不知道、需要研究回答的是什么？",
  },
  {
    key: "answer_shape",
    label: "首问题的答案形态",
    code: "answer_shape",
    required: true,
    rows: 3,
    placeholder: "需要回答什么、形成何种结论并说明哪些边界？保留题意已有的真实要求。",
  },
  {
    key: "applicability_scope",
    label: "首问题的适用范围",
    code: "applicability_scope",
    required: true,
    rows: 3,
    full: true,
    placeholder: "答案适用于哪些对象、条件和范围？明确排除什么？",
  },
  {
    key: "background_context",
    label: "首问题背景上下文",
    code: "background_context",
    rows: 3,
    placeholder: "按需补充理解问题所需的背景，可留空。",
  },
  {
    key: "requirements_constraints",
    label: "首问题含义约束",
    code: "requirements_constraints",
    rows: 3,
    placeholder: "按需写会改变题意的真实要求、约束及来源；普通实施偏好不作为硬约束。可留空。",
  },
];

type SaveState = "opening" | "restored" | "unsaved" | "saving" | "saved" | "error";
type Operation =
  | "compute"
  | "acquisition"
  | "generating"
  | "reviewing"
  | "intent"
  | "confirming"
  | "cancelling"
  | "closing";
type InFlightOperations = Record<Operation, boolean>;
type ProductFailure = { code: string; message: string };
type WriteConflict = "draft" | "proposal";
type QuestAcceptedMaterialBinding =
  QuestDraft["literature"]["accepted_material_bindings"][number];

export type QuestCompletionHandoff = Readonly<{
  initializationId: string;
  questRef: string;
  memoryRef: string;
  questionRef: string;
  cycleRef: string;
  questionTitle: string;
}>;

type ApplyViewOptions = {
  syncDraft?: boolean;
  syncProposal?: boolean;
  adoptDirtyDraftBasis?: boolean;
  acceptedMaterialAdditions?: QuestAcceptedMaterialBinding[];
  adoptDirtyProposalBasis?: boolean;
  notify?: boolean;
};

type DraftWriteBasis = {
  revision: number;
  hash: string;
  value: QuestDraft;
};

type ProposalWriteBasis = {
  draftRevision: number;
  draftHash: string;
  proposalRef: string | null;
  proposalHash: string | null;
};

type NormalizedQuestCreationView = Omit<QuestCreationView, "quest_draft"> & {
  quest_draft: Omit<QuestCreationView["quest_draft"], "value"> & {
    value: QuestDraft;
  };
};

const idleOperations: InFlightOperations = {
  compute: false,
  acquisition: false,
  generating: false,
  reviewing: false,
  intent: false,
  confirming: false,
  cancelling: false,
  closing: false,
};

type CreationPageDraft = { intentText: string; scroll: Record<string, number>; details: Record<string, boolean> };
const creationPageDrafts = new Map<string, CreationPageDraft>();

export function QuestCreationWorkbench({
  current,
  researchAssets,
  onClose,
  onCompleted,
  onChanged,
}: {
  current: QuestCreationView | null;
  researchAssets: ResearchAssetItem[];
  onClose: () => void;
  onCompleted: (handoff: QuestCompletionHandoff) => void;
  onChanged: () => void;
}) {
  const normalizedCurrent = current ? normalizeQuestCreationView(current) : null;
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const errorFocusRef = useRef<
    "draft" | "compute" | "acquisition" | "proposal" | "conflict" | "alert"
  >("alert");
  const computeButtonRef = useRef<HTMLButtonElement>(null);
  const acquisitionButtonRef = useRef<HTMLButtonElement>(null);
  const proposalActionRef = useRef<HTMLButtonElement>(null);
  const conflictRecoveryRef = useRef<HTMLButtonElement>(null);
  const firstRequiredRef = useRef<HTMLTextAreaElement>(null);
  const mountedRef = useRef(true);
  const openingPromiseRef = useRef<Promise<QuestCreationView> | null>(null);
  const draftTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const proposalTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const closeAnimationTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const draftSavePromiseRef = useRef<Promise<QuestCreationView | null> | null>(null);
  const proposalSavePromiseRef = useRef<Promise<QuestCreationView | null> | null>(null);
  const closingRef = useRef(false);
  const operationSequenceRef = useRef(0);
  const operationTokensRef = useRef<Record<Operation, number>>({
    compute: 0,
    acquisition: 0,
    generating: 0,
    reviewing: 0,
    intent: 0,
    confirming: 0,
    cancelling: 0,
    closing: 0,
  });
  const recoveryPollRef = useRef<{
    initializationId: string;
    promise: Promise<QuestCreationView>;
  } | null>(null);
  const completedHandoffRef = useRef<string | null>(null);

  const [creation, setCreation] = useState<NormalizedQuestCreationView | null>(
    normalizedCurrent,
  );
  const creationRef = useRef<NormalizedQuestCreationView | null>(normalizedCurrent);
  const materialAnchor = creation?.initialization_id ?? "unopened";
  const referenceDraft = useWorkMaterialDraft(`creation:${materialAnchor}`, `/api/v1/quest-initializations/${encodeURIComponent(materialAnchor)}/material-receiver`);
  const [draft, setDraft] = useState<QuestDraft>(
    normalizedCurrent?.quest_draft.value ?? cloneDraft(blankDraft),
  );
  const draftRef = useRef(draft);
  const draftDirtyRef = useRef(false);
  const draftWriteBasisRef = useRef<DraftWriteBasis | null>(null);
  const [proposal, setProposal] = useState<QuestionContent | null>(
    current?.proposal?.content ?? null,
  );
  const proposalRef = useRef<QuestionContent | null>(proposal);
  const proposalDirtyRef = useRef(false);
  const proposalWriteBasisRef = useRef<ProposalWriteBasis | null>(null);
  const writeConflictRef = useRef<WriteConflict | null>(null);
  const [writeConflict, setWriteConflict] = useState<WriteConflict | null>(null);
  const [proposalDirty, setProposalDirty] = useState(false);
  const [draftSaveState, setDraftSaveState] = useState<SaveState>(
    current ? "restored" : "opening",
  );
  const [proposalSaveState, setProposalSaveState] = useState<SaveState>(
    current?.proposal ? "restored" : "opening",
  );
  const [hasEditedDraft, setHasEditedDraft] = useState(false);
  const [searchSelectionDirty, setSearchSelectionDirty] = useState(false);
  const searchSourcesRef = useRef<HTMLDivElement>(null);
  const [inFlight, setInFlight] = useState<InFlightOperations>(idleOperations);
  const [error, setError] = useState<ProductFailure | null>(null);
  const [intentText, setIntentText] = useState(current ? creationPageDrafts.get(current.initialization_id)?.intentText ?? "" : "");
  const [pendingIntent, setPendingIntent] = useState<PendingIntentMessage | null>(null);
  const [intentSwitching, setIntentSwitching] = useState(false);
  const intentSendingRef = useRef(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const intentIdentity = useRef(current?.initialization_id ?? null);
  useEffect(() => {
    if (!creation) return;
    const cached = creationPageDrafts.get(creation.initialization_id);
    if (intentIdentity.current !== creation.initialization_id) {
      intentIdentity.current = creation.initialization_id;
      if (cached) { setIntentText(cached.intentText); return; }
    }
    creationPageDrafts.set(creation.initialization_id, { intentText, scroll: cached?.scroll ?? {}, details: cached?.details ?? {} });
  }, [creation?.initialization_id, intentText]);
  useLayoutEffect(() => {
    if (!creation || !dialogOpen || !dialogRef.current) return;
    const cached = creationPageDrafts.get(creation.initialization_id);
    if (!cached) return;
    const element = dialogRef.current;
    for (const child of element.querySelectorAll<HTMLElement>("[data-reading-position]")) child.scrollTop = cached.scroll[child.dataset.readingPosition ?? ""] ?? 0;
    for (const child of element.querySelectorAll("details")) {
      const name = child.querySelector("summary")?.textContent ?? "";
      if (name in cached.details) child.open = cached.details[name];
    }
    const rememberExpansion = (event: Event) => {
      const target = event.target;
      if (target instanceof HTMLDetailsElement) cached.details[target.querySelector("summary")?.textContent ?? ""] = target.open;
    };
    element.addEventListener("toggle", rememberExpansion, true);
    return () => element.removeEventListener("toggle", rememberExpansion, true);
  }, [creation?.initialization_id, dialogOpen]);
  const applyView = useCallback((
    received: QuestCreationView,
    options: ApplyViewOptions = {},
  ): boolean => {
    const normalized = normalizeQuestCreationView(received);
    const previous = creationRef.current;
    if (previous && previous.initialization_id !== normalized.initialization_id) return false;
    if (previous && viewIsOlder(previous, normalized)) return false;
    const next = preserveMonotonicDeepFetchEvents(previous, normalized);
    const unchangedView = previous !== null && JSON.stringify(previous) === JSON.stringify(next);
    if (!unchangedView) {
      creationRef.current = next;
      setCreation(next);
    }
    if (options.adoptDirtyDraftBasis && draftDirtyRef.current) {
      const nextDraft = cloneDraft(next.quest_draft.value);
      const mergedDraft = mergeServerManagedDraft(
        draftRef.current,
        nextDraft,
        options.acceptedMaterialAdditions ?? [],
      );
      const stillDirty = !sameDraft(mergedDraft, nextDraft);
      draftRef.current = mergedDraft;
      draftDirtyRef.current = stillDirty;
      draftWriteBasisRef.current = stillDirty
        ? draftBasisOf(next)
        : null;
      if (proposalWriteBasisRef.current) {
        proposalWriteBasisRef.current = {
          ...proposalWriteBasisRef.current,
          draftRevision: next.quest_draft.revision,
          draftHash: next.quest_draft.hash,
        };
      }
      setDraft(mergedDraft);
      if (!stillDirty) setDraftSaveState("saved");
    } else if (options.syncDraft) {
      const nextDraft = cloneDraft(next.quest_draft.value);
      if (!draftDirtyRef.current || sameDraft(draftRef.current, nextDraft)) {
        const wasDirty = draftDirtyRef.current;
        draftRef.current = nextDraft;
        draftDirtyRef.current = false;
        draftWriteBasisRef.current = null;
        setDraft(nextDraft);
        if (wasDirty) setDraftSaveState("saved");
      }
    }
    if (options.adoptDirtyProposalBasis && proposalDirtyRef.current) {
      const nextProposal = next.proposal ? { ...next.proposal.content } : null;
      const stillDirty = !sameQuestion(proposalRef.current, nextProposal);
      proposalDirtyRef.current = stillDirty;
      proposalWriteBasisRef.current = stillDirty
        ? proposalBasisOf(next)
        : null;
      if (!stillDirty) {
        proposalRef.current = nextProposal;
        setProposal(nextProposal);
        setProposalDirty(false);
        setProposalSaveState(nextProposal ? "saved" : "opening");
      }
    } else if (options.syncProposal) {
      const nextProposal = next.proposal ? { ...next.proposal.content } : null;
      if (!proposalDirtyRef.current || sameQuestion(proposalRef.current, nextProposal)) {
        proposalRef.current = nextProposal;
        proposalDirtyRef.current = false;
        proposalWriteBasisRef.current = null;
        setProposal(nextProposal);
        setProposalDirty(false);
        setProposalSaveState(nextProposal ? "saved" : "opening");
      }
    }
    if (options.notify !== false) onChanged();
    return true;
  }, [onChanged]);

  const beginOperation = useCallback((kind: Operation): number => {
    const token = operationSequenceRef.current + 1;
    operationSequenceRef.current = token;
    operationTokensRef.current[kind] = token;
    setInFlight((active) => ({ ...active, [kind]: true }));
    return token;
  }, []);

  const operationIsCurrent = useCallback((kind: Operation, token: number): boolean => (
    mountedRef.current && operationTokensRef.current[kind] === token
  ), []);

  const finishOperation = useCallback((kind: Operation, token: number) => {
    if (!mountedRef.current || operationTokensRef.current[kind] !== token) return;
    setInFlight((active) => ({ ...active, [kind]: false }));
  }, []);

  const invalidateConcurrentOperations = useCallback((except: Operation) => {
    const nextTokens = { ...operationTokensRef.current };
    for (const kind of Object.keys(nextTokens) as Operation[]) {
      if (kind !== except) nextTokens[kind] = operationSequenceRef.current + 1;
      operationSequenceRef.current = Math.max(operationSequenceRef.current, nextTokens[kind]);
    }
    operationTokensRef.current = nextTokens;
    setInFlight((active) => Object.fromEntries(
      (Object.keys(active) as Operation[]).map((kind) => [kind, kind === except && active[kind]]),
    ) as InFlightOperations);
  }, []);

  const showError = useCallback((caught: unknown) => {
    const code = caught instanceof ProductError ? caught.code : "unknown_error";
    errorFocusRef.current = writeConflictRef.current || [
      "quest_draft_stale",
      "question_proposal_stale",
      "quest_reload_stale",
    ].includes(code)
      ? "conflict"
      : ["quest_basis_incomplete"].includes(code)
      ? "draft"
      : ["resource_envelope_required", "compute_device_selection_stale"].includes(code)
      ? "compute"
      : [
          "acquisition_session_required",
          "acquisition_session_stale",
          "acquisition_session_not_ready",
          "deepfetch_acquisition_not_ready",
          "institutional_entry_required",
          "institutional_login_required",
        ].includes(code)
        ? "acquisition"
      : [
            "confirmation_preview_required",
            "confirmation_preview_stale",
          ].includes(code)
          ? "proposal"
          : "alert";
    setError({ code, message: messageFor(code) });
  }, []);

  useEffect(() => {
    if (!error && !writeConflict) return;
    const target = {
      draft: firstRequiredRef.current,
      compute: computeButtonRef.current,
      acquisition: acquisitionButtonRef.current,
      proposal: proposalActionRef.current,
      conflict: conflictRecoveryRef.current,
      alert: errorRef.current,
    }[errorFocusRef.current];
    target?.focus();
  }, [error, writeConflict]);

  useEffect(() => {
    mountedRef.current = true;
    let active = true;
    const dialog = dialogRef.current;
    if (!returnFocusRef.current && document.activeElement instanceof HTMLElement) {
      returnFocusRef.current = document.activeElement;
    }
    if (dialog && !dialog.open) dialog.showModal();
    let focusFrame: number | null = null;
    const focusWhenVisible = () => {
      if (!active) return;
      const closeButton = closeButtonRef.current;
      if (
        dialog?.dataset.open === "true" &&
        closeButton &&
        closeButton.getClientRects().length > 0 &&
        getComputedStyle(closeButton).visibility !== "hidden"
      ) {
        closeButton.focus({ preventScroll: true });
        return;
      }
      focusFrame = requestAnimationFrame(focusWhenVisible);
    };
    const openFrame = requestAnimationFrame(() => {
      if (!active) return;
      setDialogOpen(true);
      focusFrame = requestAnimationFrame(focusWhenVisible);
    });

    if (!openingPromiseRef.current) {
      openingPromiseRef.current = current && !["completed", "cancelled"].includes(current.status)
        ? fetchQuestCreation(current.initialization_id)
        : createQuest();
    }
    void openingPromiseRef.current
      .then((received) => {
        if (!active) return;
        const next = normalizeQuestCreationView(received);
        const isBrandNew = !current || ["completed", "cancelled"].includes(current.status);
        const nextDraft = isBrandNew && next.quest_draft.value.time_budget === "open"
          ? { ...next.quest_draft.value, time_budget: "30d" as const }
          : next.quest_draft.value;
        applyView(next, { syncDraft: false, syncProposal: true });
        const openingDraft = cloneDraft(nextDraft);
        draftRef.current = openingDraft;
        draftDirtyRef.current = !sameDraft(next.quest_draft.value, openingDraft);
        draftWriteBasisRef.current = draftDirtyRef.current ? draftBasisOf(next) : null;
        setDraft(openingDraft);
        setDraftSaveState(draftDirtyRef.current ? "unsaved" : "restored");
      })
      .catch((caught) => {
        if (!active) return;
        setDraftSaveState("error");
        showError(caught);
      });

    return () => {
      active = false;
      mountedRef.current = false;
      cancelAnimationFrame(openFrame);
      if (focusFrame !== null) cancelAnimationFrame(focusFrame);
      if (draftTimerRef.current !== null) clearTimeout(draftTimerRef.current);
      if (proposalTimerRef.current !== null) clearTimeout(proposalTimerRef.current);
      if (closeAnimationTimerRef.current !== null) clearTimeout(closeAnimationTimerRef.current);
    };
    // Opening is intentionally tied to this dialog lifecycle. Unsafe retries reuse
    // the request fingerprint's durable idempotency key in api.ts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pollCreation = useCallback(async (
    initializationId: string,
    complete: (view: QuestCreationView) => boolean,
    timeoutMs: number | null = 190_000,
  ): Promise<QuestCreationView> => {
    const deadline = timeoutMs === null ? null : Date.now() + timeoutMs;
    while (
      mountedRef.current &&
      (deadline === null || Date.now() < deadline)
    ) {
      const latest = normalizeQuestCreationView(
        await fetchQuestCreation(initializationId),
      );
      if (!mountedRef.current) throw new ProductError("quest_initialization_poll_cancelled");
      applyView(latest, { notify: false });
      if (complete(latest)) return latest;
      await delay(300);
    }
    if (!mountedRef.current) {
      throw new ProductError("quest_initialization_poll_cancelled");
    }
    throw new ProductError("quest_initialization_poll_timeout");
  }, [applyView]);

  const refreshMaterials = async () => {
    const basis = creationRef.current;
    if (!basis) return;
    const token = beginOperation("reviewing");
    try {
      const next = await fetchQuestCreation(basis.initialization_id);
      if (operationIsCurrent("reviewing", token)) {
        applyView(next, { syncDraft: true, syncProposal: true });
      }
    } catch (caught) {
      if (operationIsCurrent("reviewing", token)) showError(caught);
    } finally {
      finishOperation("reviewing", token);
    }
  };

  const settleAcquisitionSession = useCallback(async (
    basis: QuestCreationView,
  ): Promise<QuestCreationView> => {
    const deadline = Date.now() + 190_000;
    let next = basis;
    let joinedExisting = false;
    while (mountedRef.current && Date.now() < deadline) {
      if (creationIsLocked(next)) {
        throw new ProductError(
          ["completed", "cancelled"].includes(next.status)
            ? "quest_initialization_is_terminal"
            : "quest_initialization_unavailable",
        );
      }
      if (acquisitionIsBusy(next)) {
        next = await pollCreation(
          next.initialization_id,
          (view) => creationIsLocked(view) || !acquisitionIsBusy(view),
          Math.max(1, deadline - Date.now()),
        );
        joinedExisting = true;
        continue;
      }
      // A completed attempt for the current configuration is authoritative,
      // including an unavailable/waiting-user result. A stale configuration
      // instead needs its own preparation after the occupied slot is released.
      if (
        next.acquisition_session?.status === "cancelled" ||
        joinedExisting && next.acquisition_session?.freshness === "current"
      ) return next;
      try {
        next = await prepareAcquisitionSession(next);
        if (!acquisitionIsBusy(next)) return next;
        joinedExisting = true;
      } catch (caught) {
        if (!(caught instanceof ProductError) || caught.code !== "acquisition_session_busy") {
          throw caught;
        }
        // Another request may claim the slot after the projection was read.
        // Recover through the durable read path before considering another POST.
        next = await fetchQuestCreation(next.initialization_id);
        if (!mountedRef.current) break;
        applyView(next, { notify: false });
        joinedExisting = true;
        if (!acquisitionIsBusy(next)) await delay(300);
      }
    }
    throw new ProductError(mountedRef.current
      ? "quest_initialization_poll_timeout"
      : "quest_initialization_poll_cancelled");
  }, [applyView, pollCreation]);

  const resumeExecution = useCallback((basis: QuestCreationView) => {
    const proposalIsPending = basis.status === "proposal_generating";
    if (!executionIsPending(basis) && !proposalIsPending) return;
    if (recoveryPollRef.current?.initializationId === basis.initialization_id) return;
    const promise = pollCreation(
      basis.initialization_id,
      proposalIsPending
        ? proposalGenerationSettled
        : (view) => ["completed", "cancelled"].includes(view.status),
      proposalIsPending ? null : 190_000,
    ).then((settled) => {
      if (mountedRef.current) {
        applyView(settled, {
          syncDraft: true,
          syncProposal: Boolean(settled.proposal),
        });
      }
      return settled;
    }).catch((caught) => {
      if (mountedRef.current) showError(caught);
      return creationRef.current ?? basis;
    });
    recoveryPollRef.current = {
      initializationId: basis.initialization_id,
      promise,
    };
    void promise.finally(() => {
      if (recoveryPollRef.current?.promise === promise) recoveryPollRef.current = null;
    });
  }, [applyView, pollCreation, showError]);

  useEffect(() => {
    const local = creationRef.current;
    if (!current || !local || current.initialization_id !== local.initialization_id) return;
    applyView(current, {
      syncDraft: true,
      syncProposal: true,
      notify: false,
    });
  }, [applyView, current]);

  useEffect(() => {
    if (creation) resumeExecution(creation);
  }, [creation, resumeExecution]);

  useEffect(() => {
    const handoff = questCompletionHandoff(creation);
    if (!handoff || completedHandoffRef.current === handoff.initializationId) return;
    completedHandoffRef.current = handoff.initializationId;
    onCompleted(handoff);
  }, [creation, onCompleted]);

  useEffect(() => {
    const basis = creation;
    if (!basis || basis.status !== "completed") return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const verifyCustody = async () => {
      try {
        const latest = await fetchQuestCreation(basis.initialization_id);
        if (!active || !mountedRef.current) return;
        applyView(latest, {
          syncDraft: true,
          syncProposal: Boolean(latest.proposal),
          notify: false,
        });
      } catch {
        // Snapshot/SSE owns connection health. Keep the last verified view and
        // retry this exact completed initialization while its dialog is open.
      } finally {
        if (active && creationRef.current?.status === "completed") {
          timer = setTimeout(() => void verifyCustody(), 1_500);
        }
      }
    };
    timer = setTimeout(() => void verifyCustody(), 1_500);
    return () => {
      active = false;
      if (timer !== null) clearTimeout(timer);
    };
  }, [applyView, creation?.initialization_id, creation?.status]);

  const settleCurrentPreview = useCallback(async (
    recorded: QuestCreationView,
  ): Promise<QuestCreationView> => {
    const targetProposalHash = recorded.proposal?.hash;
    if (!targetProposalHash || recorded.proposal?.status !== "current" || confirmationIsCurrent(recorded)) {
      return recorded;
    }
    try {
      const settled = await pollCreation(recorded.initialization_id, (view) => (
        view.proposal?.hash !== targetProposalHash || confirmationIsCurrent(view)
      ));
      if (mountedRef.current) applyView(settled);
      return settled;
    } catch (caught) {
      if (mountedRef.current) showError(caught);
      return creationRef.current ?? recorded;
    }
  }, [applyView, pollCreation, showError]);

  const persistDraft = useCallback(async function persist(): Promise<QuestCreationView | null> {
    if (!validTimeBudget(draftRef.current.time_budget)) return null;
    if (Boolean(writeConflictRef.current)) return null;
    if (draftSavePromiseRef.current) {
      await draftSavePromiseRef.current;
      if (Boolean(writeConflictRef.current)) return null;
      const latest = creationRef.current;
      if (latest && !sameDraft(latest.quest_draft.value, draftRef.current)) return persist();
      return latest;
    }
    const basis = creationRef.current;
    if (!basis || creationIsLocked(basis)) return basis;
    const captured = cloneDraft(draftRef.current);
    if (sameDraft(basis.quest_draft.value, captured)) {
      draftDirtyRef.current = false;
      draftWriteBasisRef.current = null;
      setDraftSaveState(hasEditedDraft ? "saved" : "restored");
      return basis;
    }

    const expectedBasis = draftWriteBasisRef.current ?? draftBasisOf(basis);
    setDraftSaveState("saving");
    setError(null);
    const task = (async () => {
      try {
        const saved = await reviseQuestDraft(basis, captured, expectedBasis);
        if (!mountedRef.current) return saved;
        // Saving user settings never starts the independent acquisition probe.
        // Detection is explicit, or required by a user-started DeepFetch run.
        const next = saved;
        if (!mountedRef.current) return next;
        const unchanged = sameDraft(draftRef.current, captured);
        const accepted = applyView(next, {
          syncDraft: unchanged,
          syncProposal: !proposalDirtyRef.current,
          adoptDirtyDraftBasis: true,
        });
        draftDirtyRef.current = !unchanged;
        if (!accepted && unchanged) {
          // A newer same-initialization Projection can arrive after this PUT
          // becomes durable but before its response continuation runs. The
          // dirty guard correctly preserves the captured local edit while the
          // write is in flight; once that exact edit is settled, replay the
          // already accepted newer view so the form cannot remain stranded on
          // the superseded response.
          const latest = creationRef.current;
          if (latest) {
            applyView(latest, {
              syncDraft: true,
              syncProposal: !proposalDirtyRef.current,
              notify: false,
            });
          }
        }
        setDraftSaveState(unchanged ? "saved" : "unsaved");
        return !accepted && unchanged ? creationRef.current ?? next : next;
      } catch (caught) {
        if (mountedRef.current) {
          if (caught instanceof ProductError && caught.code === "quest_draft_stale") {
            try {
              const latest = normalizeQuestCreationView(
                await fetchQuestCreation(basis.initialization_id),
              );
              const additions = acceptedMaterialAdditions(
                expectedBasis.value,
                latest.quest_draft.value,
              );
              if (additions !== null) {
                applyView(latest, {
                  syncDraft: true,
                  syncProposal: !proposalDirtyRef.current,
                  adoptDirtyDraftBasis: true,
                  acceptedMaterialAdditions: additions,
                  notify: false,
                });
                setDraftSaveState("unsaved");
                return latest;
              }
            } catch {
              // The original stale write remains the authoritative error.
            }
            writeConflictRef.current = "draft";
            setWriteConflict("draft");
          }
          setDraftSaveState("error");
          showError(caught);
        }
        return null;
      }
    })();
    draftSavePromiseRef.current = task;
    const result = await task;
    if (draftSavePromiseRef.current === task) draftSavePromiseRef.current = null;
    if (
      result &&
      mountedRef.current &&
      !sameDraft(creationRef.current?.quest_draft.value ?? captured, draftRef.current)
    ) {
      return persist();
    }
    return result;
  }, [applyView, hasEditedDraft, showError]);

  const persistProposal = useCallback(async function persistQuestion(): Promise<QuestCreationView | null> {
    if (Boolean(writeConflictRef.current)) return null;
    if (proposalSavePromiseRef.current) {
      await proposalSavePromiseRef.current;
      if (Boolean(writeConflictRef.current)) return null;
      return proposalDirtyRef.current ? persistQuestion() : creationRef.current;
    }
    const savedBasis = await persistDraft();
    const content = proposalRef.current;
    if (!savedBasis || !savedBasis.proposal || !content || !proposalDirtyRef.current) {
      return savedBasis;
    }
    const captured = { ...content };
    const expectedBasis = proposalWriteBasisRef.current ?? proposalBasisOf(savedBasis);
    setProposalSaveState("saving");
    setError(null);
    const task = (async () => {
      try {
        const next = await saveQuestionProposal(savedBasis, captured, false, expectedBasis);
        if (!mountedRef.current) return next;
        const unchanged = sameQuestion(proposalRef.current, captured);
        applyView(next, {
          syncProposal: unchanged,
          adoptDirtyProposalBasis: true,
        });
        if (unchanged) {
          proposalDirtyRef.current = false;
          proposalWriteBasisRef.current = null;
          setProposalDirty(false);
          setProposalSaveState("saved");
        } else {
          setProposalSaveState("unsaved");
        }
        void settleCurrentPreview(next);
        return next;
      } catch (caught) {
        if (mountedRef.current) {
          if (caught instanceof ProductError && caught.code === "question_proposal_stale") {
            writeConflictRef.current = "proposal";
            setWriteConflict("proposal");
          }
          setProposalSaveState("error");
          showError(caught);
        }
        return null;
      }
    })();
    proposalSavePromiseRef.current = task;
    const result = await task;
    if (proposalSavePromiseRef.current === task) proposalSavePromiseRef.current = null;
    if (result && mountedRef.current && proposalDirtyRef.current) return persistQuestion();
    return result;
  }, [applyView, persistDraft, settleCurrentPreview, showError]);

  useEffect(() => {
    const basis = creation;
    if (!basis || creationIsLocked(basis) || sameDraft(basis.quest_draft.value, draft)) return;
    if (draftTimerRef.current !== null) clearTimeout(draftTimerRef.current);
    draftTimerRef.current = setTimeout(() => {
      draftTimerRef.current = null;
      void persistDraft();
    }, 450);
    return () => {
      if (draftTimerRef.current !== null) clearTimeout(draftTimerRef.current);
      draftTimerRef.current = null;
    };
  }, [creation, draft, persistDraft]);

  useEffect(() => {
    if (!proposalDirty || !creation?.proposal || creationIsLocked(creation)) return;
    if (proposalTimerRef.current !== null) clearTimeout(proposalTimerRef.current);
    proposalTimerRef.current = setTimeout(() => {
      proposalTimerRef.current = null;
      void persistProposal();
    }, 500);
    return () => {
      if (proposalTimerRef.current !== null) clearTimeout(proposalTimerRef.current);
      proposalTimerRef.current = null;
    };
  }, [creation, persistProposal, proposal, proposalDirty]);

  const updateDraft = (next: QuestDraft) => {
    if (!draftDirtyRef.current && creationRef.current) {
      draftWriteBasisRef.current = draftBasisOf(creationRef.current);
    }
    draftRef.current = next;
    draftDirtyRef.current = true;
    setDraft(next);
    setHasEditedDraft(true);
    setDraftSaveState("unsaved");
    if (writeConflictRef.current === null) setError(null);
  };

  const updateBoundary = (value: string) => {
    if (
      !value.includes(BOUNDARY_SEGMENT_SEPARATOR) &&
      value.length > BOUNDARY_RAW_INPUT_MAX_LENGTH
    ) {
      errorFocusRef.current = "alert";
      setError({
        code: "quest_boundary_too_long",
        message: messageFor("quest_boundary_too_long"),
      });
      return;
    }
    updateDraft(boundaryDraft(draftRef.current, value));
  };

  const updateProposal = (key: keyof QuestionContent, value: string) => {
    const currentProposal = proposalRef.current;
    if (!currentProposal) return;
    const next = { ...currentProposal, [key]: value };
    if (!proposalDirtyRef.current && creationRef.current) {
      proposalWriteBasisRef.current = proposalBasisOf(creationRef.current);
    }
    proposalRef.current = next;
    proposalDirtyRef.current = true;
    setProposal(next);
    setProposalDirty(true);
    setProposalSaveState("unsaved");
    if (writeConflictRef.current === null) setError(null);
  };

  const reloadLatestDurableVersion = async () => {
    const basis = creationRef.current;
    if (!basis) return;
    const token = beginOperation("reviewing");
    try {
      const received = await fetchQuestCreation(basis.initialization_id);
      if (!operationIsCurrent("reviewing", token)) return;
      const accepted = applyView(received, { notify: false });
      if (!accepted) throw new ProductError("quest_reload_stale");
      const next = creationRef.current;
      if (!next) throw new ProductError("quest_reload_stale");

      if (draftTimerRef.current !== null) clearTimeout(draftTimerRef.current);
      if (proposalTimerRef.current !== null) clearTimeout(proposalTimerRef.current);
      draftTimerRef.current = null;
      proposalTimerRef.current = null;

      const nextDraft = cloneDraft(next.quest_draft.value);
      draftRef.current = nextDraft;
      draftDirtyRef.current = false;
      draftWriteBasisRef.current = null;
      setDraft(nextDraft);
      setHasEditedDraft(false);
      setDraftSaveState("restored");

      const nextProposal = next.proposal ? { ...next.proposal.content } : null;
      proposalRef.current = nextProposal;
      proposalDirtyRef.current = false;
      proposalWriteBasisRef.current = null;
      writeConflictRef.current = null;
      setWriteConflict(null);
      setProposal(nextProposal);
      setProposalDirty(false);
      setProposalSaveState(nextProposal ? "restored" : "opening");
      setError(null);
      onChanged();
    } catch (caught) {
      if (operationIsCurrent("reviewing", token)) showError(caught);
    } finally {
      finishOperation("reviewing", token);
    }
  };

  const detectCompute = async (selectedDeviceUuids: string[] = []) => {
    const token = beginOperation("compute");
    setError(null);
    try {
      const basis = await persistDraft();
      if (!basis || !operationIsCurrent("compute", token)) return;
      const next = await observeHostCompute(basis, selectedDeviceUuids);
      if (!operationIsCurrent("compute", token)) return;
      applyView(next, {
        syncDraft: true,
        syncProposal: !proposalDirtyRef.current,
        adoptDirtyDraftBasis: true,
      });
      setDraftSaveState(draftDirtyRef.current ? "unsaved" : "saved");
    } catch (caught) {
      if (operationIsCurrent("compute", token)) showError(caught);
    } finally {
      finishOperation("compute", token);
    }
  };

  const detectAcquisition = async () => {
    const token = beginOperation("acquisition");
    setError(null);
    try {
      const basis = await persistDraft();
      if (!basis || !operationIsCurrent("acquisition", token)) return;
      const next = await settleAcquisitionSession(basis);
      if (!operationIsCurrent("acquisition", token)) return;
      applyView(next, {
        syncDraft: true,
        syncProposal: !proposalDirtyRef.current,
        adoptDirtyDraftBasis: true,
      });
      const session = next.acquisition_session;
      if (session && session.status !== "ready") {
        showError(new ProductError(
          session.reason?.code ?? "acquisition_session_not_ready",
        ));
      }
    } catch (caught) {
      if (operationIsCurrent("acquisition", token)) showError(caught);
    } finally {
      finishOperation("acquisition", token);
    }
  };

  function focusSearchSourceSelection() {
    const action = searchSourcesRef.current?.querySelector<HTMLButtonElement>(".search-sources-save-selection");
    action?.scrollIntoView({ block: "center" });
    action?.focus({ preventScroll: true });
  }

  const generateProposal = async (returnFocus?: HTMLButtonElement) => {
    if (searchSelectionDirty) { focusSearchSourceSelection(); return; }
    const token = beginOperation("generating");
    let restoreTriggerFocus = false;
    setError(null);
    try {
      let basis = await persistProposal();
      if (!basis || !operationIsCurrent("generating", token)) return;
      if (!draftIsComplete(draftRef.current)) {
        showError(new ProductError("quest_basis_incomplete"));
        requestAnimationFrame(() => firstRequiredRef.current?.focus());
        return;
      }
      if (basis.resource_envelope?.status !== "current") {
        showError(new ProductError("resource_envelope_required"));
        requestAnimationFrame(() => computeButtonRef.current?.focus());
        return;
      }
      if (
        draftRef.current.route === "deepfetch" &&
        (
          !basis.acquisition_session ||
          basis.acquisition_session.freshness !== "current" ||
          basis.acquisition_session.status !== "ready"
        )
      ) {
        basis = await settleAcquisitionSession(basis);
        if (!operationIsCurrent("generating", token)) return;
        applyView(basis, {
          syncDraft: true,
          syncProposal: !proposalDirtyRef.current,
        });
        if (
          basis.acquisition_session?.status !== "ready" ||
          basis.acquisition_session.freshness !== "current"
        ) {
          showError(new ProductError(
            basis.acquisition_session?.reason?.code ??
              "acquisition_session_not_ready",
          ));
          requestAnimationFrame(() => acquisitionButtonRef.current?.focus());
          return;
        }
      }
      const queued = await generateQuestionProposal(basis);
      if (!operationIsCurrent("generating", token)) return;
      applyView(queued);
      const generationPoll = pollCreation(
        queued.initialization_id,
        proposalGenerationSettled,
        null,
      );
      recoveryPollRef.current = {
        initializationId: queued.initialization_id,
        promise: generationPoll,
      };
      let next: QuestCreationView;
      try {
        next = await generationPoll;
      } finally {
        if (recoveryPollRef.current?.promise === generationPoll) {
          recoveryPollRef.current = null;
        }
      }
      if (!operationIsCurrent("generating", token)) return;
      applyView(next, { syncProposal: Boolean(next.proposal) });
      const nextGeneration = currentProposalGeneration(next);
      const nextDeepFetch = currentDeepFetch(next);
      if (
        nextDeepFetch?.status === "failed" ||
        nextDeepFetch?.status === "cancelled"
      ) {
        showError(new ProductError(
          nextDeepFetch?.failure?.code ??
          nextGeneration?.failure?.code ??
          "proposal_drafter_unavailable",
        ));
      } else if (nextGeneration?.status !== "capability_unavailable" && nextGeneration?.status !== "failed") {
        // Generation failures are rendered from the durable projection, so they
        // remain visible after closing/reopening without a second local alert.
        restoreTriggerFocus = true;
      }
    } catch (caught) {
      if (operationIsCurrent("generating", token)) showError(caught);
    } finally {
      if (operationIsCurrent("generating", token)) {
        if (restoreTriggerFocus) {
          requestAnimationFrame(() => {
            if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true });
          });
        }
      }
      finishOperation("generating", token);
    }
  };

  const submitIntent = async () => {
    const message = intentText.trim();
    if (!message || !creation || sessionInteractionLocked || intentSendingRef.current) return;
    if (message === "/new") {
      intentSendingRef.current = true;
      const token = beginOperation("intent");
      setIntentSwitching(true);
      setError(null);
      try {
        if (creation.intent_session?.can_start_new_session === false || proposalGenerationActive || inFlight.generating) {
          throw new ProductError("companion_session_busy");
        }
        const next = await startNewIntentSession(creation.initialization_id);
        if (!operationIsCurrent("intent", token)) return;
        applyView(next);
        setIntentText("");
      } catch (caught) {
        if (operationIsCurrent("intent", token)) showError(caught);
      } finally {
        intentSendingRef.current = false;
        if (mountedRef.current) setIntentSwitching(false);
        finishOperation("intent", token);
      }
      return;
    }
    intentSendingRef.current = true;
    setPendingIntent({
      content: message,
      basisRevision: creation.quest_draft.revision,
      knownTurnRefs: creation.intent_session?.turns.map((turn) => turn.ref) ?? [],
    });
    setIntentText("");
    const token = beginOperation("intent");
    let accepted = false;
    setError(null);
    try {
      const basis = await persistDraft();
      if (!basis || !operationIsCurrent("intent", token)) return;
      const queued = await sendIntentMessage(basis, message);
      accepted = true;
      if (!operationIsCurrent("intent", token)) return;
      applyView(queued);
      setPendingIntent(null);
      const turnRef = queued.intent_session?.turns.at(-1)?.ref;
      const next = await pollCreation(
        queued.initialization_id,
        (view) => {
          const turn = view.intent_session?.turns.find((item) => item.ref === turnRef);
          if (!turn || ["queued", "running"].includes(turn.assistant_status)) return false;
          return view.proposal?.status === "current"
            ? confirmationIsCurrent(view)
            : true;
        },
        // This is observation of the accepted turn, not a deadline for its work.
        null,
      );
      if (!operationIsCurrent("intent", token)) return;
      applyView(next);
    } catch (caught) {
      if (operationIsCurrent("intent", token)) showError(caught);
    } finally {
      intentSendingRef.current = false;
      if (operationIsCurrent("intent", token)) {
        setPendingIntent(null);
        if (!accepted) setIntentText((current) => current || message);
      }
      finishOperation("intent", token);
    }
  };

  const submitConfirmation = async () => {
    if (searchSelectionDirty) { focusSearchSourceSelection(); return; }
    const token = beginOperation("confirming");
    setError(null);
    try {
      const savedDraft = await persistDraft();
      if (!savedDraft || !operationIsCurrent("confirming", token)) return;
      const exact = await persistProposal();
      if (!operationIsCurrent("confirming", token)) return;
      if (!exact || !confirmationIsCurrent(exact)) {
        showError(new ProductError("confirmation_preview_required"));
        return;
      }
      const dispatching = await confirmQuest(exact);
      if (!operationIsCurrent("confirming", token)) return;
      applyView(dispatching);
    } catch (caught) {
      if (operationIsCurrent("confirming", token)) showError(caught);
    } finally {
      finishOperation("confirming", token);
    }
  };

  const finalizeClose = useCallback(() => {
    if (closeAnimationTimerRef.current !== null) return;
    const target = returnFocusRef.current;
    setDialogOpen(false);
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    closeAnimationTimerRef.current = setTimeout(() => {
      closeAnimationTimerRef.current = null;
      if (dialogRef.current?.open) dialogRef.current.close();
      onClose();
      requestAnimationFrame(() => target?.focus());
    }, reducedMotion ? 0 : 240);
  }, [onClose]);

  const closePreservingDraft = async () => {
    if (closingRef.current) return;
    if (!creationRef.current) {
      finalizeClose();
      return;
    }
    if (writeConflictRef.current) {
      // Closing a conflicted recovery view is a local navigation action. The
      // stale browser draft must neither be persisted nor trap the user in the
      // dialog; reopening hydrates the latest durable version.
      finalizeClose();
      return;
    }
    closingRef.current = true;
    const token = beginOperation("closing");
    setError(null);
    const saved = await persistProposal();
    if (!saved) {
      closingRef.current = false;
      finishOperation("closing", token);
      return;
    }
    finalizeClose();
  };

  const explicitlyReviewProposal = async () => {
    if (!proposalRef.current) return;
    const token = beginOperation("reviewing");
    setError(null);
    try {
      const basis = await persistProposal();
      if (!basis?.proposal || !operationIsCurrent("reviewing", token)) return;
      const content = proposalRef.current;
      if (!content) return;
      let next = await saveQuestionProposal(basis, content, true);
      if (!operationIsCurrent("reviewing", token)) return;
      applyView(next, { syncProposal: true });
      setProposalSaveState("saved");
      next = await settleCurrentPreview(next);
    } catch (caught) {
      if (operationIsCurrent("reviewing", token)) showError(caught);
    } finally {
      finishOperation("reviewing", token);
    }
  };

  const explicitCancel = async () => {
    const basis = creationRef.current;
    if (!basis || creationIsLocked(basis)) return;
    const token = beginOperation("cancelling");
    invalidateConcurrentOperations("cancelling");
    setError(null);
    try {
      const next = await cancelQuest(basis);
      if (!operationIsCurrent("cancelling", token)) return;
      applyView(next);
      finalizeClose();
    } catch (caught) {
      if (operationIsCurrent("cancelling", token)) showError(caught);
    } finally {
      finishOperation("cancelling", token);
    }
  };

  const terminal = creation ? creationIsLocked(creation) : false;
  const generation = creation ? currentProposalGeneration(creation) : null;
  const proposalGenerationActive = Boolean(
    creation?.status === "proposal_generating" ||
    generation && ["queued", "running"].includes(generation.status),
  );
  const acquisitionSession = creation?.acquisition_session ?? null;
  const acquisitionConfigPending = Boolean(creation && literatureAcquisitionConfigChanged(creation.quest_draft.value, draft));
  const acquisitionPresentation = creation ? acquisitionStatusCopy(acquisitionSession, draft, acquisitionConfigPending)
    : { state: "not-checked", label: "正在读取设置…", detail: "草稿就绪后可选择全文获取方式。" };
  const deepfetch = creation ? currentDeepFetch(creation) : null;
  const durableIntentActive = Boolean(
    creation?.intent_session?.turns.some((turn) =>
      ["queued", "running"].includes(turn.assistant_status)),
  );
  const terminalMutationActive = inFlight.confirming || inFlight.cancelling || inFlight.closing;
  const draftInteractionLocked = terminal || inFlight.acquisition || inFlight.reviewing || terminalMutationActive;
  const sessionInteractionLocked = terminal || durableIntentActive || inFlight.intent || inFlight.acquisition ||
    inFlight.reviewing || terminalMutationActive;
  const proposalInteractionLocked = terminal || proposalGenerationActive || inFlight.generating || inFlight.acquisition ||
    inFlight.reviewing || terminalMutationActive;
  const computeActionLocked = terminal || inFlight.compute || inFlight.acquisition || inFlight.generating ||
    proposalGenerationActive || inFlight.reviewing || terminalMutationActive;
  const acquisitionActionLocked = terminal || inFlight.acquisition || inFlight.generating ||
    proposalGenerationActive || inFlight.reviewing || terminalMutationActive;
  const proposalActionLocked = terminal || inFlight.compute || inFlight.acquisition || inFlight.generating ||
    proposalGenerationActive || inFlight.reviewing || terminalMutationActive || referenceDraft.busy || searchSelectionDirty || preparationRetryBlocked(deepfetch);
  const anyOperationActive = Object.values(inFlight).some(Boolean);
  const draftComplete = draftIsComplete(draft);
  const proposalComplete = questionIsComplete(proposal);
  const selectedDevices = new Set(
    creation?.resource_envelope?.selected_device_uuids ?? [],
  );
  const resourceEnvelopeCurrent = creation?.resource_envelope?.status === "current";
  const canConfirm = Boolean(
    creation &&
    !searchSelectionDirty &&
    draftComplete &&
    resourceEnvelopeCurrent &&
    proposalComplete &&
    !proposalDirty &&
    draftSaveState !== "saving" &&
    draftSaveState !== "unsaved" &&
    proposalSaveState !== "saving" &&
    proposalSaveState !== "unsaved" &&
    confirmationIsCurrent(creation) &&
    !anyOperationActive &&
    !referenceDraft.busy &&
    !referenceDraft.pending &&
    !proposalGenerationActive &&
    !terminal,
  );
  const statusLabel = creation ? creationStatusLabel(creation.status) : "正在建立";
  const footerNote = footerCopy(creation, draft, proposal, proposalDirty, inFlight);
  const visibleError = error ?? (writeConflict ? {
    code: writeConflict === "draft" ? "quest_draft_stale" : "question_proposal_stale",
    message: messageFor(
      writeConflict === "draft" ? "quest_draft_stale" : "question_proposal_stale",
    ),
  } : null);

  const trapDialogFocus = (event: KeyboardEvent<HTMLDialogElement>) => {
    if (event.key !== "Tab") return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
      "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), " +
      "select:not([disabled]), summary, a[href], [tabindex]:not([tabindex='-1'])",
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
    if (event.shiftKey && (active === first || !dialog.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return (
    <dialog
      ref={dialogRef}
      className="quest-dialog workspace-modal"
      data-open={dialogOpen}
      data-prototype-source="d7e2c9b7"
      aria-labelledby="quest-creation-title"
      onScrollCapture={event => {
        const target = event.target;
        if (!creation || !(target instanceof HTMLElement) || !target.dataset.readingPosition) return;
        const cached = creationPageDrafts.get(creation.initialization_id);
        if (cached) cached.scroll[target.dataset.readingPosition] = target.scrollTop;
      }}
      onKeyDown={trapDialogFocus}
      onCancel={(event) => {
        event.preventDefault();
        void closePreservingDraft();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) void closePreservingDraft();
      }}
    >
      <section className="quest-window">
        <header className="quest-modal-header">
          <MetaTrace variant="brief" className="quest-modal-symbol" />
          <div className="quest-modal-title">
            <small>新建研究任务</small>
            <h2 id="quest-creation-title">创建 Quest，并决定第一个研究问题</h2>
            <p>先填写研究目标与边界，系统会协助起草第一问；经你确认后才会正式创建。</p>
          </div>
          <div className="quest-modal-meta">
            <span className="quest-modal-chip">关闭自动保留草稿</span>
            <span className="quest-modal-chip current">{statusLabel}</span>
          </div>
          <button
            ref={closeButtonRef}
            className="quest-close"
            type="button"
            aria-label="关闭创建 Quest 窗口"
            onClick={() => void closePreservingDraft()}
            aria-busy={inFlight.closing}
            title={inFlight.closing ? "正在保存草案…" : "保存草案并关闭"}
            autoFocus
          >
            {inFlight.closing ? <span className="quest-close-spinner" aria-hidden="true" /> : "×"}
          </button>
        </header>

        <div className="quest-modal-body">
          <div className="quest-modal-layout">
            <main className="quest-continuous-form" data-reading-position="form" data-testid="quest-continuous-form">
              <nav className="quest-stage-track" aria-label="创建准备阶段">
                {["研究简报", "第一问草稿", "确认创建"].map((label, index) => {
                  const stage = creation?.status === "completed" || creation && confirmationIsCurrent(creation) && !proposalDirty ? 2 : creation?.proposal || proposalGenerationActive ? 1 : 0;
                  return <span key={label} data-state={index < stage ? "complete" : index === stage ? "current" : "pending"} aria-current={index === stage ? "step" : undefined}><small>{index < stage ? "✓" : `0${index + 1}`}</small>{label}</span>;
                })}
              </nav>

              <section className="quest-journey-section" data-journey-section="basis" aria-label="Quest 背景、目标与边界">
                <div className="quest-section-heading">
                  <b>研究简报</b>
                  <small>说明核心目标、已有背景，以及必须遵守的范围与约束</small>
                </div>
                <div className="quest-basis-card">
                  <label className="quest-field">
                    <span>背景 <em className="optional">可选</em></span>
                    <textarea
                      aria-label="背景（可选）"
                      rows={4}
                      maxLength={12_000}
                      value={draft.background_and_initial_direction}
                      disabled={!creation || draftInteractionLocked}
                      placeholder="简述已有基础、研究动机，或希望第一问优先切入的方向。"
                      onChange={(event) => updateDraft({
                        ...draft,
                        background_and_initial_direction: event.target.value,
                      })}
                      onBlur={() => void persistDraft()}
                    />
                  </label>
                  <label className="quest-field">
                    <span>目标 <em>必填</em></span>
                    <textarea
                      ref={firstRequiredRef}
                      aria-label="目标"
                      rows={4}
                      maxLength={4000}
                      value={draft.goal}
                      disabled={!creation || draftInteractionLocked}
                      placeholder="说明这项研究最终要回答的核心问题，以及期望交付的成果或证据形态。"
                      onChange={(event) => updateDraft({ ...draft, goal: event.target.value })}
                      onBlur={() => void persistDraft()}
                    />
                  </label>
                  <label className="quest-field">
                    <span>边界 <em>必填</em></span>
                    <textarea
                      aria-label="边界"
                      rows={4}
                      maxLength={boundaryInputMaxLength(draft)}
                      value={boundaryText(draft)}
                      disabled={!creation || draftInteractionLocked}
                      placeholder="写明完成标准、不做的范围，以及数据、方法或实验上的硬约束。"
                      onChange={(event) => updateBoundary(event.target.value)}
                      onBlur={() => void persistDraft()}
                    />
                  </label>
                </div>
              </section>

              <section className="quest-journey-section" data-journey-section="configuration" aria-labelledby="quest-config-title">
                <div className="quest-section-heading">
                  <b id="quest-config-title">研究方式与资源</b>
                  <small>设定探索风格、时间预算参考与允许使用的计算设备</small>
                </div>
                <div className="quest-config-card">
                  <div className="quest-config-grid">
                    <label className="quest-field quest-research-style">
                      <span>研究风格</span>
                      <select aria-label="研究风格" aria-describedby="quest-research-style-help"
                        value={draft.research_style} disabled={!creation || draftInteractionLocked}
                        onChange={event => updateDraft({ ...draft, research_style: event.currentTarget.value as QuestDraft["research_style"] })}
                        onBlur={() => void persistDraft()}>
                        {RESEARCH_STYLES.map(style => <option key={style.value} value={style.value}>{style.label}</option>)}
                      </select>
                      <small id="quest-research-style-help">
                        {RESEARCH_STYLES.find(style => style.value === draft.research_style)?.description} 作为持续研究偏好，始终遵守你写明的边界条件。
                      </small>
                    </label>
                    <TimeBudgetField className="quest-field quest-time-budget" value={draft.time_budget}
                      disabled={!creation || draftInteractionLocked}
                      onChange={time_budget => updateDraft({ ...draft, time_budget })}
                      onBlur={() => void persistDraft()} />
                    <section className="quest-compute" aria-labelledby="quest-compute-title">
                      <div className="quest-compute-head">
                        <div>
                          <b id="quest-compute-title">本机计算卡</b>
                          <small>从当前运行研究的服务器实时检测</small>
                        </div>
                        <button
                          ref={computeButtonRef}
                          type="button"
                          disabled={!creation || computeActionLocked || draftSaveState === "saving"}
                          onClick={() => void detectCompute()}
                        >
                          {inFlight.compute ? "正在检测…" : creation?.compute ? "重新检测" : "检测本机计算卡"}
                        </button>
                      </div>
                      <div
                        className={`quest-compute-status ${creation?.compute?.status ?? ""}`}
                        role="status"
                      >
                        {computeCopy(creation, selectedDevices.size, !draftInteractionLocked && !computeActionLocked)}
                      </div>
                      {creation?.compute?.status === "ready" && creation.compute.devices.length ? (
                        <div className="quest-device-list" aria-label="实际检测到的计算卡">
                          {creation.compute.devices.map((device) => {
                            const selected = selectedDevices.has(device.uuid);
                            return (
                              <button
                                className="quest-device"
                                type="button"
                                key={device.uuid}
                                aria-pressed={selected}
                                disabled={draftInteractionLocked || computeActionLocked}
                                onClick={() => {
                                  const next = new Set(selectedDevices);
                                  if (selected) next.delete(device.uuid);
                                  else next.add(device.uuid);
                                  void detectCompute([...next]);
                                }}
                              >
                                <b>{device.name}</b>
                                <span>{formatMemory(device.memory_total_mib)} · {device.uuid}</span>
                              </button>
                            );
                          })}
                        </div>
                      ) : null}
                      <small className="quest-compute-boundary">
                        <b>可用计算资源</b>{" "}
                        {creation?.resource_envelope
                          ? resourceEnvelopeCopy(creation)
                          : "请检测本机计算卡，再选择允许研究使用的设备。"}
                      </small>
                    </section>
                  </div>
                </div>
              </section>

              <section className="quest-journey-section" data-journey-section="literature" aria-labelledby="quest-literature-title">
                <div className="quest-section-heading">
                  <b id="quest-literature-title">文献检索与全文配置</b>
                  <small>设置补充检索时的来源范围与论文全文下载方式</small>
                </div>
                <div className="quest-literature-card">
                  <div className="quest-fulltext-heading">
                    <h3>全文获取</h3>
                    <span className="quest-fulltext-save" role="status" data-state={draftSaveState}>
                      {draftSaveState === "saving" ? "草稿正在保存…" : draftSaveState === "unsaved" ? "修改待自动保存" : draftSaveState === "error" ? "草稿保存失败" : creation ? "设置已保存到草稿" : "正在读取草稿…"}
                    </span>
                  </div>
                  <label className="quest-field quest-fulltext-mode">
                    <span>文献全文获取范围</span>
                    <select
                      aria-label="文献全文获取范围"
                      value={draft.literature.mode}
                      disabled={!creation || draftInteractionLocked}
                      onChange={(event) => updateDraft({
                        ...draft,
                        literature: {
                          ...draft.literature,
                          mode: event.target.value as QuestDraft["literature"]["mode"],
                          institution_required: event.target.value === "oa_then_institution" && Boolean(draft.literature.institution_required),
                        },
                      })}
                      onBlur={() => void persistDraft()}
                    >
                      <option value="oa_then_institution">公开全文与可选图书馆下载</option>
                      <option value="oa_only">仅获取开放全文</option>
                      <option
                        value="provided_only"
                        disabled={!draft.literature.accepted_material_bindings.length && !draft.material_manifest?.entries.length}
                      >
                        只使用我提供的材料
                      </option>
                    </select>
                  </label>
                  {draft.literature.mode !== "provided_only" ? (
                    <div className="quest-fulltext-status" data-testid={draft.literature.mode === "oa_only" ? "oa-only-primary-route" : undefined}
                      data-state={inFlight.acquisition ? "probing" : acquisitionPresentation.state}>
                      <div className="quest-fulltext-status-copy">
                        <span className="quest-fulltext-status-dot" aria-hidden="true" />
                        <div>
                          <b data-testid="acquisition-session-status" aria-live="polite">
                            {inFlight.acquisition ? "正在检测…" : acquisitionPresentation.label}
                          </b>
                          <small>{inFlight.acquisition ? "正在确认当前全文获取方式，请稍候。" : acquisitionPresentation.detail}</small>
                        </div>
                      </div>
                      <button ref={acquisitionButtonRef} type="button" className="quest-library-test"
                        disabled={!creation || acquisitionActionLocked || draftSaveState === "saving"}
                        onClick={() => void detectAcquisition()}>
                        {inFlight.acquisition ? "正在检测…" : acquisitionPresentation.state === "waiting_user" ? "重新检测登录"
                          : acquisitionSession ? "重新检测全文获取" : "检测全文获取"}
                      </button>
                    </div>
                  ) : <p className="quest-fulltext-description">使用已提供的研究材料，不下载新的文献全文。</p>}
                  {draft.literature.mode === "oa_then_institution" ? (
                    <div className="quest-library-options">
                      <label className="quest-field">
                        <span>图书馆／数据库入口链接 <em>可选</em></span>
                        <input
                          type="url"
                          inputMode="url"
                          autoComplete="url"
                          value={draft.literature.library_entry_url}
                          disabled={!creation || draftInteractionLocked}
                          placeholder="例如 https://library.example.edu/resource"
                          onChange={(event) => updateDraft({
                            ...draft,
                            literature: { ...draft.literature, library_entry_url: event.target.value },
                          })}
                          onBlur={() => void persistDraft()}
                        />
                        <small className="quest-fulltext-description">未填写时使用公开全文；机构登录按需请求。</small>
                      </label>
                      <label className="quest-library-required">
                        <input type="checkbox" aria-label="必须使用机构访问" checked={draft.literature.institution_required ?? false}
                          disabled={!creation || draftInteractionLocked}
                          onChange={event => updateDraft({ ...draft, literature: { ...draft.literature, institution_required: event.currentTarget.checked } })}
                          onBlur={() => void persistDraft()} />
                        <span>必须使用机构访问<small>需要机构权限时保留登录求助。</small></span>
                      </label>
                    </div>
                  ) : null}
                  <p className="quest-fulltext-save-hint">全文获取设置随草稿自动保存；下方检索来源勾选需单独保存。</p>
                  {draft.literature.mode !== "provided_only" && acquisitionSession ? <details className="quest-acquisition-details">
                    <summary>查看检测详情</summary>
                    <p>{acquisitionConfigPending ? "当前设置尚未保存，以下为上次检测记录。" : "检测用于确认获取环境，不表示文献已下载。"}</p>
                    <code>{acquisitionSessionCopy(acquisitionSession, draft)}</code>
                  </details> : null}
                  {draft.literature.mode === "provided_only" ? (
                    <small className="quest-library-boundary">
                      {draft.literature.accepted_material_bindings.length
                        ? `已保留 ${draft.literature.accepted_material_bindings.length} 个原件版本。`
                        : "请在下方提供已有资料；系统阅读后选择需要保留的原件。"}
                    </small>
                  ) : null}
                </div>
                <div ref={searchSourcesRef}>
                <SearchSourcesSettings scope={creation ? { kind: "initialization", initializationId: creation.initialization_id } : { kind: "shared-only" }}
                  onSelectionDirtyChange={setSearchSelectionDirty}
                  onEnsureInitialization={async () => {
                    const saved = await persistDraft();
                    if (!saved) throw new Error("创建草稿尚未保存，请稍后重试。");
                    return saved.initialization_id;
                  }}
                  onSelectionSaved={() => {
                    const basis = creationRef.current;
                    if (!basis) return;
                    void fetchQuestCreation(basis.initialization_id).then(next => {
                      if (mountedRef.current && creationRef.current?.initialization_id === basis.initialization_id) applyView(next, { syncProposal: !proposalDirtyRef.current });
                    }).catch(showError);
                  }} />
                </div>
              </section>

              <section className="quest-journey-section" data-journey-section="materials" aria-labelledby="quest-materials-title">
                <div className="quest-section-heading">
                  <b id="quest-materials-title">研究材料 <em>可选</em></b>
                  <small>引入已有论文、数据集或前期结果作为起草参考</small>
                </div>
                <div className="quest-material-card">
                  <p className="quest-material-intro">可关联服务器上的已有文件或目录，系统起草第一问时会优先阅读并展示处理情况。</p>
                  <WorkMaterialFields draft={referenceDraft} disabled={!creation || draftInteractionLocked} showReceipts={false}
                    onRetried={() => { void refreshMaterials(); }} />
                  {referenceDraft.selection ? <button type="button" className="quest-material-save" disabled={!creation || draftInteractionLocked || referenceDraft.busy || !!referenceDraft.pending || !referenceDraft.receiver}
                    onClick={() => { const command = referenceDraft.materialCommand(); if (command) void referenceDraft.submit(`/api/v1/quest-initializations/${encodeURIComponent(materialAnchor)}/material-references`, command).then(result => { if (result) void refreshMaterials(); }); }}>保存材料引用到创建草稿</button> : null}
                  <WorkMaterialReferences receipts={[...referenceDraft.receipts, ...(creation?.work_materials ?? [])]} compact />
                  {draft.material_manifest?.entries.map(entry => <p key={entry.material_key}>既有创建材料 · {entry.relative_path}</p>)}
                  {draft.literature.accepted_material_bindings.map(binding => <p key={String(binding.version_ref)}>既有原件版本 · {String(binding.version_ref)}</p>)}
                </div>
              </section>

              <section className="quest-journey-section" data-journey-section="route" aria-labelledby="quest-route-title">
                <div className="quest-section-heading">
                  <b id="quest-route-title">起草第一问的方式</b>
                  <small>决定是否先补充检索相关文献；生成后仍可自由编辑并确认</small>
                </div>
                <div className="quest-route-card">
                  <div className="quest-route-options">
                    <button
                      className="quest-route-choice"
                      type="button"
                      aria-label="先运行 DeepFetch"
                      aria-pressed={draft.route === "deepfetch"}
                      disabled={!creation || draftInteractionLocked}
                      onClick={() => updateDraft({ ...draft, route: "deepfetch" })}
                    >
                      <b>先运行 DeepFetch</b>
                      <small>先联网检索相关研究并获取可用全文，再结合文献起草第一个问题。</small>
                    </button>
                    <button
                      className="quest-route-choice"
                      type="button"
                      aria-label="直接根据目标生成"
                      aria-pressed={draft.route === "direct"}
                      disabled={!creation || draftInteractionLocked}
                      onClick={() => updateDraft({ ...draft, route: "direct" })}
                    >
                      <b>直接根据目标生成</b>
                      <small>不发起联网检索，直接根据当前目标、边界与已提供材料起草。</small>
                    </button>
                  </div>
                  <p className="quest-route-note">
                    {draft.route === "deepfetch"
                      ? "将先整理检索结果再生成第一问；经你确认后才会正式创建研究任务。"
                      : "将直接生成第一问，不启动补充检索；经你确认后才会正式创建研究任务。"}
                  </p>
                </div>
              </section>

              {creation?.creation_basis ? <CreationUnderstanding basis={creation.creation_basis} /> : null}
              <section className="quest-journey-section" data-journey-section="question-proposal" aria-labelledby="quest-proposal-title">
                <div className="quest-section-heading">
                  <b id="quest-proposal-title">系统起草的第一个研究问题</b>
                  <small>六个字段支持逐项修改，确认前不会正式启动</small>
                </div>
                {creation ? <FirstQuestionProgress creation={creation} pending={inFlight.generating} enabled={dialogOpen}>
                  {deepfetch ? <div className={`quest-deepfetch-runway ${deepfetch.status}`} data-testid="deepfetch-runway" data-status={deepfetch.status}>
                    <div className="quest-deepfetch-head"><b>补充检索与资料阅读</b><span role="status">{deepfetchStatusLabel(deepfetch)}</span></div>
                    <DeepFetchLiveEvents
                      requestRef={deepfetch.request_ref}
                      attemptRef={deepfetch.run?.attempt_ref ?? null}
                      events={deepfetch.recent_events ?? []}
                      active={["queued", "running", "accepting"].includes(deepfetch.status)}
                      status={deepfetch.status}
                      dialogOpen={dialogOpen}
                    />
                    {deepfetch.literature_snapshot ? <div className="quest-deepfetch-snapshot"><b>本轮保留 {deepfetch.literature_snapshot.paper_count} 篇论文，{deepfetch.literature_snapshot.fulltext_count} 篇有全文</b>
                      {deepfetch.literature_snapshot.limitations.map(limit => <p key={limit}>{limit}</p>)}</div> : null}
                    {deepfetch.failure ? <p className="quest-deepfetch-failure">{deepfetchFailureCopy(deepfetch)}</p> : null}
                  </div> : null}
                </FirstQuestionProgress> : null}
                <div className="quest-proposal">
                  {searchSelectionDirty ? <div className="quest-search-selection-pending" role="status">
                    <span>补充来源尚未保存，先保存或撤销后再生成。</span>
                    <button type="button" onClick={focusSearchSourceSelection}>查看并保存搜索源选择</button>
                  </div> : null}
                  <div className="quest-question-sourcebar">
                    <b>第一个问题草稿</b>
                    <span>{proposal ? "系统已填入六字段；确认前都可修改" : "起草后的六个字段可逐项修改"}</span>
                    <small>{proposalSourceCopy(creation)}</small>
                  </div>

                  {creation?.status === "proposal_generating" ? (
                    <div className="quest-proposal-state generating" role="status">
                      <span>
                        {draft.route === "deepfetch"
                          ? "正在整理检索到的资料并起草第一个问题。你可以继续使用右侧助手。"
                          : "正在根据已保存的研究目标起草第一个问题。你可以继续使用右侧助手。"}
                      </span>
                      <code className="quest-visually-hidden">proposal_generating</code>
                    </div>
                  ) : null}
                  {creation?.status === "proposal_stale" || creation?.proposal?.status === "stale" ? (
                    <div className="quest-proposal-state stale" role="status">
                      <span>研究依据已变化，请重新生成或复核问题草稿后再确认。</span>
                      <code>proposal_stale</code>
                    </div>
                  ) : null}
                  {creation?.proposal?.status === "incomplete" ? (
                    <div className="quest-proposal-state incomplete" role="status">
                      <span>问题草稿缺少必填内容，请补齐后再确认。</span>
                      <code>proposal_incomplete</code>
                    </div>
                  ) : null}

                  {!proposal ? (
                    <div className="quest-proposal-state">
                      <span>
                        {generation?.status === "capability_unavailable"
                          ? "起草服务暂时不可用，请稍后重试。"
                          : proposalActionLocked ? null : draftComplete && resourceEnvelopeCurrent
                            ? "准备就绪，点击下方按钮生成第一个问题。"
                            : footerNote}
                      </span>
                      <button
                        ref={proposalActionRef}
                        className="quest-proposal-action"
                        type="button"
                        disabled={!creation || !draftComplete || !resourceEnvelopeCurrent || proposalActionLocked}
                        onClick={(event) => void generateProposal(event.currentTarget)}
                      >
                        {inFlight.generating || proposalGenerationActive ? "正在生成…" : "生成第一个问题"}
                      </button>
                    </div>
                  ) : (
                    <>
                      <div className="quest-proposal-grid quest-question-fields" aria-label="首问题 Formal Question 六字段草案">
                        {proposalFields.map((field) => (
                          <label
                            className={[
                              "quest-field",
                              "quest-question-field",
                              "seed-field",
                              field.full ? "full" : "",
                              field.required ? "core" : "",
                            ].filter(Boolean).join(" ")}
                            key={field.key}
                            data-field={field.code}
                          >
                            <span className="seed-field-head">
                              <span>{field.label}</span>
                              <em className={field.required ? "required" : undefined}>
                                {field.required ? "必填" : "可选"}
                              </em>
                            </span>
                            {field.rows === 1 ? (
                              <input
                                aria-label={field.label}
                                value={proposal[field.key]}
                                disabled={proposalInteractionLocked}
                                placeholder={field.placeholder}
                                onChange={(event) => updateProposal(field.key, event.target.value)}
                                onBlur={() => void persistProposal()}
                              />
                            ) : (
                              <textarea
                                aria-label={field.label}
                                rows={field.rows}
                                value={proposal[field.key]}
                                disabled={proposalInteractionLocked}
                                placeholder={field.placeholder}
                                onChange={(event) => updateProposal(field.key, event.target.value)}
                                onBlur={() => void persistProposal()}
                              />
                            )}
                          </label>
                        ))}
                      </div>
                      <div className="quest-proposal-actions">
                        <span className="quest-proposal-validation">
                          {proposalComplete
                            ? proposalSaveState === "saving"
                              ? "六字段完整 · 正在自动保存"
                              : proposalSaveState === "saved"
                                ? "六字段完整 · 首问题已自动保存"
                                : "六字段完整 · 确认前仍可修改"
                            : "仍需补齐四个必填字段"}
                        </span>
                        <div className="quest-proposal-action-group">
                          {creation?.proposal?.status === "stale" ? (
                            <button
                              className="quest-inline-button"
                              type="button"
                              disabled={proposalActionLocked || !draftComplete || !resourceEnvelopeCurrent}
                              onClick={() => void explicitlyReviewProposal()}
                            >
                              {inFlight.reviewing ? "正在复核…" : "按当前依据明确复核"}
                            </button>
                          ) : null}
                          <button
                            ref={proposalActionRef}
                            className="quest-proposal-action"
                            type="button"
                            aria-label="重新生成第一个问题"
                            disabled={proposalActionLocked || !draftComplete || !resourceEnvelopeCurrent}
                            onClick={(event) => void generateProposal(event.currentTarget)}
                          >
                            重新生成并覆盖
                          </button>
                        </div>
                      </div>
                    </>
                  )}

                  <ImpactSummary creation={creation} />
                  <TechnicalDetails creation={creation} />
                </div>
              </section>

              {creation?.status === "completed" ? (
                <p className="quest-impact-summary" role="status">
                  <b>Quest 与第一个问题已就绪。</b>
                  关闭窗口可查看当前进展。
                </p>
              ) : null}
              {creation && ["partial", "recovering"].includes(creation.status) ? (
                <p className="quest-impact-summary waiting" role="status">
                  <b>{creation.status === "recovering" ? "正在继续尚未完成的创建步骤" : "Quest 已创建，第一个问题尚未完成"}</b>
                  已完成的步骤已保存，系统会继续创建。
                </p>
              ) : null}
              {creation?.status === "unavailable" ? (
                <p className="quest-impact-summary waiting" role="alert">
                  <b>正在核实已保存的研究记录。</b>
                  系统正在核对创建记录，会自动重试。
                </p>
              ) : null}
              {visibleError ? (
                <div className="quest-error" role="alert" tabIndex={-1} ref={errorRef}>
                  <b>{visibleError.message}</b><br />
                  <code>{visibleError.code}</code>
                  {writeConflict ? (
                    <button
                      ref={conflictRecoveryRef}
                      className="quest-inline-button"
                      type="button"
                      disabled={inFlight.reviewing}
                      onClick={() => void reloadLatestDurableVersion()}
                    >
                      {inFlight.reviewing
                        ? "正在载入最新 durable 版本…"
                        : "载入最新 durable 版本并放弃本地未保存修改"}
                    </button>
                  ) : null}
                </div>
              ) : null}
            </main>

            <aside className="quest-research-start" data-reading-position="sidebar" aria-label="研究路线与助手">
            <section className="quest-start-readings" aria-label="你的研究起点"><h3>你的研究起点</h3><dl>
              <div><dt>时间预算</dt><dd>{timeBudgetLabel(draft.time_budget)}</dd></div>
              <div><dt>登记设备</dt><dd>{creation?.resource_envelope ? sidebarDevicesCopy(creation) : "尚未检测并选择"}</dd></div>
              <div><dt>全文获取</dt><dd>{draft.literature.mode === "provided_only" ? "仅已提供材料" : draft.literature.mode === "oa_only" ? "仅开放全文" : "公开全文与可选图书馆下载"}</dd></div>
            </dl></section>
            <IntentDraftingSession
              switching={intentSwitching}
              pendingMessage={pendingIntent}
              onReplySettled={onChanged}
              creation={creation}
              value={intentText}
              disabled={!creation || sessionInteractionLocked}
              onChange={setIntentText}
              onSubmit={() => void submitIntent()}
            />
            </aside>
          </div>
        </div>

        <footer className="quest-footer" data-testid="quest-confirmation-footer">
          <div className="quest-footer-note" aria-live="polite">
            <span>{footerNote}</span>
            <strong className="quest-autosave-state">
              {draftSaveLabel(draftSaveState, hasEditedDraft)}
            </strong>
          </div>
          <button
            type="button"
            disabled={!creation || terminal || inFlight.confirming || inFlight.cancelling || inFlight.closing}
            onClick={() => void explicitCancel()}
          >
            {inFlight.cancelling ? "正在放弃…" : "放弃创建"}
          </button>
          <button
            className="confirm"
            type="button"
            disabled={!canConfirm}
            onClick={() => void submitConfirmation()}
          >
            {inFlight.confirming ? "正在确认创建…" : "确认创建 Quest 与第一个问题"}
          </button>
        </footer>
      </section>
    </dialog>
  );
}

function IntentDraftingSession({
  switching,
  pendingMessage,
  onReplySettled,
  creation,
  value,
  disabled,
  onChange,
  onSubmit,
}: {
  switching: boolean;
  pendingMessage: PendingIntentMessage | null;
  onReplySettled: () => void;
  creation: QuestCreationView | null;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
}) {
  const transcriptRef = useRef<HTMLDivElement>(null);
  const transcriptOpened = useRef(false);
  const turns = creation?.intent_session?.turns ?? [];
  const visiblePendingMessage = pendingMessage && !turns.some((turn) =>
    !pendingMessage.knownTurnRefs.includes(turn.ref)
    && turn.user_content === pendingMessage.content
  ) ? pendingMessage : null;

  useEffect(() => {
    const transcript = transcriptRef.current;
    if (!transcript) return;
    if (!transcriptOpened.current) {
      transcriptOpened.current = true;
      const remembered = creation ? creationPageDrafts.get(creation.initialization_id)?.scroll.assistant : undefined;
      transcript.scrollTop = remembered ?? transcript.scrollHeight;
    } else if (transcript.scrollTop + transcript.clientHeight >= transcript.scrollHeight - 80) {
      transcript.scrollTop = transcript.scrollHeight;
    }
  }, [turns, visiblePendingMessage]);

  return (
    <aside
      className="quest-intent-session"
      aria-label="讨论 Quest 与第一问"
      data-testid="quest-intent-session"
    >
      <header className="quest-intent-header">
        <MetaTrace variant="assistant" />
        <div>
          <b>研究助手</b>
          <small>协助梳理目标与检索，打磨第一问</small>
          <span>{creation?.intent_session?.ref ?? "正在建立 pre-Quest session"}</span>
        </div>
      </header>
      <details className="quest-native-session" data-testid="creation-intent-session-state">
        <summary>{!creation ? "正在建立创建助手…" : switching ? "正在准备新会话…" : `会话 ${creation.intent_session?.native_session_generation ?? 1} · ${creation.intent_session?.native_session_ref ? "已启动" : "等待首条消息启动"}`}</summary>
        <p>输入 /new 更换当前创建助手的原生会话，草稿、工作空间及旧记录保留。旧工作由新会话按需读取。</p>
        <code>{creation?.intent_session?.workspace_path ?? creation?.intent_session?.workspace_ref ?? creation?.intent_session?.ref}</code>
        {creation?.intent_session?.native_session_ref ? <p>当前原生会话 <code>{creation.intent_session.native_session_ref}</code></p> : null}
        {creation?.intent_session?.can_start_new_session === false ? <p role="status">当前创建工作仍在执行或排队，请结束后再输入 /new。</p> : null}
        {creation?.intent_session?.native_sessions?.length ? <ul>{creation.intent_session.native_sessions.map(item => <li key={item.generation}>会话 {item.generation} · <code>{item.native_session_ref ?? "尚未启动"}</code></li>)}</ul> : null}
      </details>
      <div className="quest-intent-transcript" data-reading-position="assistant" ref={transcriptRef} aria-live="polite">
        {!turns.length && !visiblePendingMessage ? (
          <p className="quest-intent-empty">
            可以在这里讨论研究目标、是否需要 DeepFetch，或一起打磨第一问；左侧表单内容始终由你编辑。
          </p>
        ) : turns.map((turn) => (
          <div key={turn.ref}>
            <article className="quest-intent-message user">
              <small>你 · draft r{turn.basis_revision}</small>
              {turn.native_session_generation !== undefined ? <small>会话 {turn.native_session_generation}</small> : null}
              <span>{turn.user_content}</span>
            </article>
            <article className={`quest-intent-message${turn.basis_hash !== creation?.quest_draft.hash ? " stale" : ""}`}>
              <small>Drafting Session · {turn.assistant_status}</small>
              <IntentReplyContent initializationId={creation!.initialization_id} turn={turn} onSettled={onReplySettled} />
            </article>
          </div>
        ))}
        {visiblePendingMessage ? (
          <div>
            <article className="quest-intent-message user" data-message-status="sending">
              <small>你 · draft r{visiblePendingMessage.basisRevision}</small>
              <span>{visiblePendingMessage.content}</span>
            </article>
            <article className="quest-intent-message" data-message-status="queued">
              <small>Drafting Session · queued</small>
              <span role="status">正在准备回复…</span>
            </article>
          </div>
        ) : null}
      </div>
      <div className="quest-session-compose">
        <label htmlFor="quest-intent-message">与助手讨论</label>
        <div className="quest-session-compose-row">
          <textarea
            id="quest-intent-message"
            aria-label="在 Quest Drafting Session 中发消息"
            rows={3}
            value={value}
            disabled={disabled}
            placeholder="输入想法或问题…（/new 开启新会话并保留草稿）"
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && value.trim()) {
                event.preventDefault();
                onSubmit();
              }
            }}
          />
          <button
            className="quest-session-send"
            type="button"
            aria-label="发送消息"
            disabled={disabled || !value.trim()}
            onClick={onSubmit}
          >
            ↑
          </button>
        </div>
        <small className="quest-compose-shortcut">Enter 发送 · Shift+Enter 换行 · /new 新会话</small>
      </div>
      <div className="quest-intent-status">
        <span>{intentSessionStatusLabel(creation?.intent_session?.status)}</span>
        <span>{creation ? `绑定 draft r${creation.quest_draft.revision}` : "等待初始化"}</span>
      </div>
      <div className="quest-intent-boundary">
        <b>在这里讨论研究想法。</b> 采纳的建议可填入左侧草稿，核对后再确认创建。
      </div>
    </aside>
  );
}

function IntentReplyContent({ initializationId, turn, onSettled }: {
  initializationId: string;
  turn: IntentSessionTurn;
  onSettled: () => void;
}) {
  const pending = ["queued", "running"].includes(turn.assistant_status);
  const preview = useReplyStream(pending
    ? `/api/v1/quest-initializations/${encodeURIComponent(initializationId)}/intent-session/turns/${encodeURIComponent(turn.ref)}/stream`
    : null, onSettled);
  const content = pending && preview?.text ? preview.text : turn.assistant_content;
  const contentRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const transcript = contentRef.current?.closest(".quest-intent-transcript");
    if (transcript && transcript.scrollTop + transcript.clientHeight >= transcript.scrollHeight - 80) transcript.scrollTop = transcript.scrollHeight;
  }, [content]);
  return <span ref={contentRef}>{content || (turn.reason
    ? `capability_unavailable · ${turn.reason.code}`
    : "正在准备回复…")}{pending && content ? <span role="status"> · 正在回复…</span> : null}</span>;
}

function ImpactSummary({ creation }: { creation: QuestCreationView | null }) {
  const preview = creation?.confirmation_preview;
  const current = Boolean(
    preview?.status === "current" && creation?.proposal?.status === "current",
  );
  if (!creation?.proposal) return null;
  return (
    <section className={`quest-impact-summary${current ? "" : " waiting"}`} aria-label="确认影响摘要">
      <b>{current ? "创建前请核对以下影响" : "正在根据当前草稿更新创建预览"}</b>
      <div className="quest-impact-columns">
        <div>
          <small>将发生</small>
          <p>{preview?.will_happen?.join("；") || "正在读取创建预览。"}</p>
        </div>
        <div>
          <small>不会发生</small>
          <p>{preview?.will_not_happen?.join("；") || "正在核对创建后的影响。"}</p>
        </div>
      </div>
    </section>
  );
}

function TechnicalDetails({ creation }: { creation: QuestCreationView | null }) {
  if (!creation) return null;
  return (
    <details className="quest-technical-details">
      <summary>查看创建预览与提交回执</summary>
      <div className="quest-technical-grid">
        <span>initialization · {creation.initialization_id}</span>
        <span>draft · r{creation.quest_draft.revision} · {creation.quest_draft.hash}</span>
        <span>
          resource envelope · {creation.resource_envelope?.ref ?? "not_bound"} · {creation.resource_envelope?.hash ?? "no_hash"}
        </span>
        <span>
          proposal · {creation.proposal?.ref ?? "not_generated"} · {creation.proposal?.hash ?? "no_hash"}
        </span>
        <span>
          preview · {creation.confirmation_preview?.ref ?? "not_current"} · {creation.confirmation_preview?.hash ?? "no_hash"} · feed r{creation.confirmation_preview?.feed_revision ?? "none"}
        </span>
        {creation.recovery ? (
          <article className="quest-technical-record recovery">
            <b>recovery · {creation.recovery.state}</b>
            <span>first missing · {creation.recovery.first_missing_step ?? "none"}</span>
            <span>attempt · {creation.recovery.attempt_count}</span>
            <span>reason · {creation.recovery.reason?.code ?? "none"}</span>
            <span>next retry · {creation.recovery.next_retry_at ?? "none"}</span>
          </article>
        ) : null}
        {creation.confirmation_preview?.target_assertions.map((assertion) => (
          <article
            className="quest-technical-record assertion"
            key={`${assertion.owner}:${assertion.operation}`}
          >
            <b>{assertion.owner} · {assertion.operation}</b>
            <span>target hash · {assertion.target_hash}</span>
            <span>may change · {technicalList(assertion.may_change)}</span>
            <span>will not change · {technicalList(assertion.will_not_change)}</span>
            <span>preconditions · {technicalList(assertion.preconditions)}</span>
            <span>risks · {technicalList(assertion.risks)}</span>
            <span>stale if · {technicalList(assertion.stale_if)}</span>
            <span>bindings · {JSON.stringify(assertion.bindings)}</span>
          </article>
        ))}
        {Object.entries(creation.receipts).map(([name, receipt]) => (
          <ReceiptTechnicalDetails key={name} name={name} receipt={receipt} />
        ))}
      </div>
    </details>
  );
}

function ReceiptTechnicalDetails({
  name,
  receipt,
}: {
  name: string;
  receipt: QuestReceiptState;
}) {
  return (
    <article className={`quest-technical-record receipt ${receipt.status}`}>
      <b>{name} · {receipt.status}</b>
      {receipt.status === "accepted" ? (
        <>
          <span>issuer · {receipt.issuer}</span>
          <span>kind · {receipt.kind}</span>
          {"role_refs" in receipt ? (
            <>
              <span>role refs · {technicalList(receipt.role_refs)}</span>
              <span>receipts · {receipt.receipts.length}</span>
            </>
          ) : (
            <>
              <span>receipt · {receipt.receipt_ref}</span>
              <span>subject · {receipt.subject_ref}</span>
              <span>payload hash · {receipt.payload_hash}</span>
            </>
          )}
        </>
      ) : receipt.reason ? (
        <>
          <span>reason · {receipt.reason.code}</span>
          {"upstream_step" in receipt.reason && receipt.reason.upstream_step ? (
            <span>upstream step · {receipt.reason.upstream_step}</span>
          ) : null}
        </>
      ) : null}
    </article>
  );
}

function technicalList(values: string[]): string {
  return values.length ? values.join(" · ") : "none";
}

function cloneDraft(value: QuestDraft): QuestDraft {
  return {
    ...value,
    research_style: value.research_style ?? "balanced",
    literature: {
      ...value.literature,
      institution_required: value.literature.institution_required ?? false,
      accepted_material_bindings: value.literature.accepted_material_bindings.map(
        (binding) => ({ ...binding }),
      ),
    },
  };
}

function normalizeQuestCreationView(
  view: QuestCreationView,
): NormalizedQuestCreationView {
  const value = view.quest_draft.value;
  if (isQuestDraftV2(value)) {
    return { ...view, quest_draft: { ...view.quest_draft, value: cloneDraft(value) } };
  }
  return {
    ...view,
    route: "direct",
    quest_draft: {
      ...view.quest_draft,
      value: legacyDraftForWorkbench(value),
    },
  };
}

function isQuestDraftV2(
  value: QuestCreationView["quest_draft"]["value"],
): value is QuestDraft {
  return "literature" in value && typeof value.literature === "object" &&
    value.literature !== null && Array.isArray(value.literature.accepted_material_bindings);
}

function legacyDraftForWorkbench(value: LegacyQuestDraft): QuestDraft {
  const literatureMode: Record<LegacyQuestDraft["literature_scope"], QuestDraft["literature"]["mode"]> = {
    comprehensive: "oa_then_institution",
    open_access: "oa_only",
    provided_materials: "provided_only",
  };
  const background = [
    value.key_configuration
      ? `Legacy key configuration：${value.key_configuration}`
      : "",
    value.initial_question_direction
      ? `Legacy initial question direction：${value.initial_question_direction}`
      : "",
  ].filter(Boolean).join("\n\n");
  return {
    goal: value.goal,
    completion_criteria: value.completion_criteria,
    time_budget: "open",
    research_style: "balanced",
    route: "direct",
    resource_envelope_ref: null,
    resource_envelope_hash: null,
    literature: {
      mode: literatureMode[value.literature_scope] ?? "oa_only",
      library_entry_url: "",
      institution_required: false,
      scope_exclusions: "",
      accepted_material_bindings: [],
    },
    background_and_initial_direction: background,
  };
}

function mergeServerManagedDraft(
  local: QuestDraft,
  server: QuestDraft,
  acceptedMaterialAdditions: QuestAcceptedMaterialBinding[] = [],
): QuestDraft {
  const acceptedByVersion = new Map(
    local.literature.accepted_material_bindings.map(
      (binding) => [binding.version_ref, binding],
    ),
  );
  for (const binding of acceptedMaterialAdditions) {
    acceptedByVersion.set(binding.version_ref, binding);
  }
  return {
    ...cloneDraft(local),
    material_manifest: server.material_manifest,
    resource_envelope_ref: server.resource_envelope_ref,
    resource_envelope_hash: server.resource_envelope_hash,
    literature: {
      ...local.literature,
      accepted_material_bindings: [...acceptedByVersion.values()],
    },
  };
}

function acceptedMaterialAdditions(
  previous: QuestDraft,
  next: QuestDraft,
): QuestAcceptedMaterialBinding[] | null {
  const previousWithoutBindings = cloneDraft(previous);
  const nextWithoutBindings = cloneDraft(next);
  previousWithoutBindings.literature.accepted_material_bindings = [];
  nextWithoutBindings.literature.accepted_material_bindings = [];
  if (!sameDraft(previousWithoutBindings, nextWithoutBindings)) return null;
  const previousByVersion = new Map(
    previous.literature.accepted_material_bindings.map(
      (binding) => [binding.version_ref, binding],
    ),
  );
  const nextByVersion = new Map(
    next.literature.accepted_material_bindings.map(
      (binding) => [binding.version_ref, binding],
    ),
  );
  for (const [versionRef, prior] of previousByVersion) {
    const current = nextByVersion.get(versionRef);
    if (!current || JSON.stringify(prior) !== JSON.stringify(current)) return null;
  }
  for (const binding of next.literature.accepted_material_bindings) {
    const prior = previousByVersion.get(binding.version_ref);
    if (prior && JSON.stringify(prior) !== JSON.stringify(binding)) return null;
  }
  return next.literature.accepted_material_bindings.filter(
    (binding) => !previousByVersion.has(binding.version_ref),
  );
}

function draftBasisOf(creation: QuestCreationView): DraftWriteBasis {
  return {
    revision: creation.quest_draft.revision,
    hash: creation.quest_draft.hash,
    value: cloneDraft(normalizeQuestCreationView(creation).quest_draft.value),
  };
}

function proposalBasisOf(creation: QuestCreationView): ProposalWriteBasis {
  return {
    draftRevision: creation.quest_draft.revision,
    draftHash: creation.quest_draft.hash,
    proposalRef: creation.proposal?.ref ?? null,
    proposalHash: creation.proposal?.hash ?? null,
  };
}

function sameDraft(left: QuestDraft, right: QuestDraft): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

function literatureAcquisitionConfigChanged(
  left: QuestDraft,
  right: QuestDraft,
): boolean {
  return left.literature.mode !== right.literature.mode ||
    Boolean(left.literature.institution_required) !== Boolean(right.literature.institution_required) ||
    left.literature.library_entry_url.trim() !==
      right.literature.library_entry_url.trim();
}

function acquisitionStatusCopy(session: QuestCreationView["acquisition_session"], draft: QuestDraft, pending: boolean) {
  if (pending) return { state: "stale", label: "设置待保存", detail: "保存后请重新检测全文获取。" };
  if (!session) return { state: "not-checked", label: "设置已保存，待检测", detail: "检测当前下载方式是否可用，不会启动研究。" };
  if (session.mode !== draft.literature.mode || session.freshness !== "current") {
    return { state: "stale", label: "设置已更改，需重新检测", detail: "点击检测，确认当前全文获取方式。" };
  }
  if (session.status === "ready") return { state: "ready", label: draft.literature.mode === "oa_only" ? "公开全文可用" : "全文获取已就绪",
    detail: draft.literature.mode === "oa_only" ? "下载开放网页和 PDF，无需图书馆登录。" : "优先获取公开全文，需要时使用可选图书馆入口。" };
  if (session.status === "waiting_user") return { state: "waiting_user", label: "等待登录", detail: "请完成机构登录，再重新检测。" };
  if (session.status === "probing") return { state: "probing", label: "正在检测…", detail: "正在确认当前全文获取方式。" };
  if (session.status === "acquiring") return { state: "acquiring", label: "正在获取全文", detail: "正在处理已发现文献的全文下载。" };
  if (session.status === "cancelled") return { state: "cancelled", label: "检测已取消", detail: "需要时可重新检测全文获取。" };
  return { state: "unavailable", label: "暂不可用", detail: "上次检测未完成，可重新检测。详情中保留原因。" };
}

function acquisitionSessionCopy(
  session: QuestCreationView["acquisition_session"],
  draft: QuestDraft,
): string {
  if (!session) return "not_checked";
  const freshness = session.mode === draft.literature.mode
    ? session.freshness
    : "stale";
  if (session.status === "ready") {
    const browser = draft.literature.mode === "oa_then_institution"
      ? `browser ${session.browser_context}`
      : "browser not_required";
    return `ready · ${freshness} · ${browser}`;
  }
  const reason = session.reason?.code ?? "no_reason";
  return `${session.status} · ${freshness} · ${reason}`;
}

function sameQuestion(left: QuestionContent | null, right: QuestionContent | null): boolean {
  if (left === null || right === null) return left === right;
  return JSON.stringify(left) === JSON.stringify(right);
}

function meaningful(value: string): boolean {
  const normalized = value.trim().toLowerCase();
  return Boolean(normalized) && !["unknown", "not_applicable", "not applicable", "n/a", "na"].includes(normalized);
}

function draftIsComplete(value: QuestDraft): boolean {
  return meaningful(value.goal) && meaningful(value.completion_criteria) &&
    validTimeBudget(value.time_budget) &&
    ["direct", "deepfetch"].includes(value.route);
}

function questionIsComplete(value: QuestionContent | null): boolean {
  return Boolean(value && [
    value.title,
    value.unknown_statement,
    value.answer_shape,
    value.applicability_scope,
  ].every(meaningful));
}

function confirmationIsCurrent(creation: QuestCreationView): boolean {
  const proposal = creation.proposal;
  const preview = creation.confirmation_preview;
  return Boolean(
    proposal &&
    creation.creation_basis?.freshness !== "stale" &&
    proposal.status === "current" &&
    proposal.basis_revision === creation.quest_draft.revision &&
    proposal.basis_hash === creation.quest_draft.hash &&
    preview &&
    preview.status === "current" &&
    preview.basis_revision === creation.quest_draft.revision &&
    preview.basis_hash === creation.quest_draft.hash &&
    preview.proposal_ref === proposal.ref &&
    preview.proposal_hash === proposal.hash,
  );
}

function viewIsOlder(
  current: QuestCreationView,
  next: QuestCreationView,
): boolean {
  if ((next.intent_session?.native_session_generation ?? 1) < (current.intent_session?.native_session_generation ?? 1)) return true;
  const currentTerminal = current.status === "cancelled";
  const nextTerminal = next.status === "cancelled";
  if (nextTerminal && !currentTerminal) return false;
  if (currentTerminal) return next.status !== current.status;
  if (next.quest_draft.revision < current.quest_draft.revision) return true;
  if (
    next.quest_draft.revision === current.quest_draft.revision &&
    current.compute &&
    (!next.compute || next.compute.observed_at < current.compute.observed_at)
  ) return true;
  if (
    next.quest_draft.revision === current.quest_draft.revision &&
    current.proposal &&
    (!next.proposal || next.proposal.revision < current.proposal.revision)
  ) return true;
  const currentPreview = current.confirmation_preview;
  const nextPreview = next.confirmation_preview;
  if (
    currentPreview &&
    nextPreview?.ref === currentPreview.ref &&
    previewStatusRank(nextPreview.status) < previewStatusRank(currentPreview.status)
  ) return true;

  const currentTurns = current.intent_session?.turns ?? [];
  const nextTurns = next.intent_session?.turns ?? [];
  if (nextTurns.length < currentTurns.length) return true;
  const currentLastTurn = currentTurns.at(-1);
  const nextLastTurn = nextTurns.at(-1);
  if (
    currentLastTurn &&
    nextLastTurn &&
    nextLastTurn.ordinal < currentLastTurn.ordinal
  ) return true;
  if (
    currentLastTurn &&
    nextLastTurn?.ref === currentLastTurn.ref &&
    intentStatusRank(nextLastTurn.assistant_status) <
      intentStatusRank(currentLastTurn.assistant_status)
  ) return true;

  const currentExecution = executionStatusRank(current.status);
  const nextExecution = executionStatusRank(next.status);
  if (currentExecution !== null && (nextExecution === null || nextExecution < currentExecution)) {
    return true;
  }

  const currentGeneration = currentProposalGeneration(current);
  const nextGeneration = currentProposalGeneration(next);
  if (
    currentGeneration &&
    ["queued", "running"].includes(currentGeneration.status) &&
    next.quest_draft.revision === current.quest_draft.revision &&
    nextGeneration?.ref !== currentGeneration.ref
  ) return true;
  if (
    currentGeneration &&
    nextGeneration?.ref === currentGeneration.ref &&
    proposalGenerationStatusRank(nextGeneration.status) <
      proposalGenerationStatusRank(currentGeneration.status)
  ) return true;
  const currentFetch = currentDeepFetch(current);
  const nextFetch = currentDeepFetch(next);
  if (
    currentFetch &&
    ["queued", "running", "accepting"].includes(currentFetch.status) &&
    next.quest_draft.revision === current.quest_draft.revision &&
    nextFetch?.request_ref !== currentFetch.request_ref
  ) return true;
  if (
    currentFetch &&
    nextFetch?.request_ref === currentFetch.request_ref &&
    ["queued", "running", "accepting"].includes(currentFetch.status) &&
    deepfetchStatusRank(nextFetch.status) < deepfetchStatusRank(currentFetch.status)
  ) return true;
  return false;
}

function executionStatusRank(status: QuestCreationView["status"]): number | null {
  const ranks: Partial<Record<QuestCreationView["status"], number>> = {
    dispatching: 0,
    partial: 1,
    recovering: 1,
    unavailable: 2,
    completed: 2,
    cancelled: 2,
  };
  return ranks[status] ?? null;
}

function previewStatusRank(
  status: NonNullable<QuestCreationView["confirmation_preview"]>["status"],
): number {
  return ["current", "stale", "consumed"].indexOf(status);
}

const MAX_DEEPFETCH_DISPLAY_EVENTS = 60;

type DeepFetchLedger = {
  streamKey: string;
  items: DeepFetchActivityEvent[];
  entering: number[];
};

function normalizeDeepFetchEvents(events: DeepFetchActivityEvent[]): DeepFetchActivityEvent[] {
  if (!events.length) return [];
  const bySeq = new Map<number, DeepFetchActivityEvent>();
  for (const event of events) bySeq.set(event.sequence, event);
  return [...bySeq.values()].sort((a, b) => a.sequence - b.sequence).slice(-MAX_DEEPFETCH_DISPLAY_EVENTS);
}

function mergeDeepFetchLedger(
  previous: DeepFetchLedger,
  streamKey: string,
  incoming: DeepFetchActivityEvent[],
): DeepFetchLedger {
  if (previous.streamKey !== streamKey) {
    return {
      streamKey,
      items: normalizeDeepFetchEvents(incoming),
      entering: [],
    };
  }
  if (!incoming.length) return previous;
  const bySeq = new Map<number, DeepFetchActivityEvent>();
  for (const event of previous.items) bySeq.set(event.sequence, event);
  let changed = false;
  const added: number[] = [];
  for (const event of incoming) {
    const existing = bySeq.get(event.sequence);
    if (!existing) {
      bySeq.set(event.sequence, event);
      added.push(event.sequence);
      changed = true;
    } else if (
      existing.label !== event.label ||
      existing.status !== event.status ||
      existing.category !== event.category
    ) {
      bySeq.set(event.sequence, event);
      changed = true;
    }
  }
  if (!changed) return previous;
  const merged = [...bySeq.values()]
    .sort((a, b) => a.sequence - b.sequence)
    .slice(-MAX_DEEPFETCH_DISPLAY_EVENTS);
  const kept = new Set(merged.map((event) => event.sequence));
  const entering = [
    ...previous.entering.filter((sequence) => kept.has(sequence)),
    ...added.filter((sequence) => kept.has(sequence)),
  ];
  return { streamKey, items: merged, entering };
}

function preserveMonotonicDeepFetchEvents(
  previous: NormalizedQuestCreationView | null,
  next: NormalizedQuestCreationView,
): NormalizedQuestCreationView {
  const prevFetch = previous?.deepfetch;
  const nextFetch = next.deepfetch;
  if (
    !prevFetch ||
    !nextFetch ||
    prevFetch.request_ref !== nextFetch.request_ref ||
    !prevFetch.run?.attempt_ref ||
    prevFetch.run.attempt_ref !== nextFetch.run?.attempt_ref ||
    !["queued", "running", "accepting"].includes(nextFetch.status)
  ) {
    return next;
  }
  const prevEvents = prevFetch.recent_events ?? [];
  const nextEvents = nextFetch.recent_events ?? [];
  if (!prevEvents.length) return next;
  const prevLast = prevEvents.at(-1)?.sequence ?? -1;
  const nextLast = nextEvents.at(-1)?.sequence ?? -1;
  if (nextLast >= prevLast) return next;
  return {
    ...next,
    deepfetch: {
      ...nextFetch,
      recent_events: prevEvents,
    },
  };
}

function DeepFetchLiveEvents({
  requestRef,
  attemptRef,
  events,
  active,
  status,
  dialogOpen,
}: {
  requestRef: string;
  attemptRef: string | null;
  events: DeepFetchActivityEvent[];
  active: boolean;
  status: string;
  dialogOpen: boolean;
}) {
  const logRef = useRef<HTMLDivElement>(null);
  const streamKey = `${requestRef}:${attemptRef ?? ""}`;
  const [ledger, setLedger] = useState<DeepFetchLedger>(() => ({
    streamKey,
    items: normalizeDeepFetchEvents(events),
    entering: [],
  }));
  const currentLedger = mergeDeepFetchLedger(ledger, streamKey, events);
  if (currentLedger !== ledger) setLedger(currentLedger);
  const displayedEvents = currentLedger.items;
  const enteringSet = useMemo(() => new Set(currentLedger.entering), [currentLedger.entering]);
  const lastSequence = displayedEvents.at(-1)?.sequence ?? null;

  const { handleScroll, hasUnseen, jumpToLatest } = useSmoothFollowScroll({
    logRef,
    streamKey,
    itemCount: displayedEvents.length,
    lastKey: lastSequence,
    enabled: dialogOpen,
  });

  const dotTone = active
    ? "is-live"
    : status === "failed" || status === "cancelled"
      ? "is-failed"
      : status === "succeeded"
        ? "is-done"
        : "";

  return (
    <section
      className={`quest-deepfetch-live ${active ? "is-live" : ""}`}
      data-testid="deepfetch-live-events"
      aria-label="DeepFetch 实时运行轨迹"
    >
      <header>
        <span>
          <i className={`first-question-live-dot ${dotTone}`} aria-hidden="true" />
          最近活动
        </span>
        {displayedEvents.length ? (
          <span className="quest-deepfetch-live-count">{displayedEvents.length} 条</span>
        ) : null}
      </header>
      <div className="quest-deepfetch-live-body">
        <div
          ref={logRef}
          onScroll={handleScroll}
          className={`quest-deepfetch-live-log ${active || displayedEvents.length ? "has-stream" : ""}`}
          role="log"
          aria-live="polite"
          aria-relevant="additions"
          aria-atomic="false"
        >
          {displayedEvents.length ? displayedEvents.map((event, index) => (
            <div
              key={`${streamKey}:${event.sequence}`}
              className={`quest-deepfetch-live-event ${event.status} cat-${event.category} ${active && index === displayedEvents.length - 1 ? "is-latest" : ""}`}
              data-sequence={event.sequence}
              data-entering={enteringSet.has(event.sequence) ? "true" : undefined}
            >
              <i aria-hidden="true" />
              <span>{event.label}</span>
            </div>
          )) : (
            <p>
              {active
                ? "正在启动检索活动…"
                : status === "succeeded"
                  ? "补充检索已完成。"
                  : "本次运行未记录可展示的活动。"}
            </p>
          )}
        </div>
        {hasUnseen ? (
          <button type="button" className="quest-activity-jump" onClick={jumpToLatest}>
            查看最新 ↓
          </button>
        ) : null}
      </div>
    </section>
  );
}

function intentStatusRank(status: IntentSessionTurn["assistant_status"]): number {
  return ["queued", "running", "completed", "unavailable", "failed"].indexOf(status);
}

function proposalGenerationStatusRank(
  status: NonNullable<QuestCreationView["proposal_generation"]>["status"],
): number {
  return ["queued", "running", "succeeded", "capability_unavailable", "failed"].indexOf(status);
}

function proposalGenerationSettled(creation: QuestCreationView): boolean {
  const generation = currentProposalGeneration(creation);
  const deepfetch = currentDeepFetch(creation);
  if (deepfetch && ["failed", "cancelled"].includes(deepfetch.status)) return true;
  if (
    deepfetch &&
    deepfetch.freshness === "stale" &&
    deepfetch.status === "succeeded"
  ) return true;
  if (!generation) {
    // A past generation may settle after a Draft edit, but it cannot finish a
    // newer DeepFetch request that has not created its own generation yet.
    const historicalGeneration = creation.proposal_generation;
    return !deepfetch && Boolean(historicalGeneration &&
      ["succeeded", "capability_unavailable", "failed"].includes(historicalGeneration.status));
  }
  if (["capability_unavailable", "failed"].includes(generation.status)) return true;
  if (generation.status !== "succeeded") return false;
  // A basis edit is intentionally allowed while the provider works. Its late
  // result remains visible as stale history, so it is terminal even though no
  // current Preview can (or should) be produced for it.
  if (creation.proposal?.status === "stale") return true;
  return confirmationIsCurrent(creation);
}

function deepfetchStatusRank(
  status: NonNullable<QuestCreationView["deepfetch"]>["status"],
): number {
  return ["queued", "running", "accepting", "succeeded", "failed", "cancelled"].indexOf(status);
}

function deepfetchRequiresSuccessorBasis(
  deepfetch: NonNullable<QuestCreationView["deepfetch"]>,
): boolean {
  return deepfetch.failure?.code === "deepfetch_run_identity_conflict" ||
    deepfetch.run?.provider_operation_retry_permitted === false;
}

function deepfetchFailureCopy(
  deepfetch: NonNullable<QuestCreationView["deepfetch"]>,
): string {
  const failure = deepfetch.failure;
  if (!failure) return "";
  if (!deepfetch.run) {
    return preparationRetryBlocked(deepfetch) ? preparationReconciliationCopy(deepfetch)
      : `${messageFor(failure.code)} 目标和材料仍保留，可以重新点击“生成第一个问题”开始新的资料准备。`;
  }
  if (deepfetchRequiresSuccessorBasis(deepfetch)) {
    const hardFailure = failure.code === "deepfetch_run_identity_conflict"
      ? messageFor(failure.code)
      : `DeepFetch 运行未完成（${failure.code}）；当前 durable 草案与已接纳事实不会回滚。`;
    return `${hardFailure} 当前记录不会自动重试。` +
      "请修改并保存当前 Draft，形成新的 DraftRevision；重新准备 acquisition session 后，" +
      "再次点击“生成第一个问题”创建 successor DeepFetch。" +
      "只有无法形成有效 successor basis 时，才取消当前 initialization 后新建。";
  }
  return `${messageFor(failure.code)} ` +
    "重新点击“生成第一个问题”会沿同一 correlation 创建新 Attempt。";
}

function deepfetchStatusLabel(
  deepfetch: NonNullable<QuestCreationView["deepfetch"]>,
): string {
  if (deepfetch.status === "failed" && !deepfetch.run) {
    return preparationRetryBlocked(deepfetch) ? "资料准备待核对" : "资料准备未完成 · 可重试";
  }
  return {
    queued: "已授权 · 排队中",
    running: "真实检索中",
    accepting: "RM 接纳中",
    succeeded: "快照已接纳",
    failed: deepfetchRequiresSuccessorBasis(deepfetch)
      ? "Attempt 已失败 · 需更新 Draft"
      : "Attempt 已失败 · 可重试",
    cancelled: "已取消",
  }[deepfetch.status];
}

function deepfetchActivityLabel(
  activity: NonNullable<QuestCreationView["deepfetch"]>["activity"],
): string {
  return {
    waiting_for_runtime: "等待 Agent Runtime",
    web_research: "Web Search / Fetch",
    accepting_assets: "接纳 summary / papers / fulltexts",
    proposal_drafting: "使用精确快照起草",
    complete: "首问题已原位展开",
    needs_retry: "等待新 Attempt",
    cancelled: "运行已取消",
  }[activity];
}

function questCompletionHandoff(
  creation: NormalizedQuestCreationView | null,
): QuestCompletionHandoff | null {
  const questionTitle = creation?.proposal?.content.title.trim();
  if (
    creation?.status !== "completed"
    || !creation.quest_ref
    || !creation.memory_ref
    || !creation.question_ref
    || !creation.cycle_ref
    || !questionTitle
  ) {
    return null;
  }
  return {
    initializationId: creation.initialization_id,
    questRef: creation.quest_ref,
    memoryRef: creation.memory_ref,
    questionRef: creation.question_ref,
    cycleRef: creation.cycle_ref,
    questionTitle,
  };
}

function acquisitionIsBusy(creation: QuestCreationView): boolean {
  return ["probing", "acquiring"].includes(creation.acquisition_session?.status ?? "");
}

function creationIsLocked(creation: QuestCreationView): boolean {
  return ["dispatching", "partial", "recovering", "unavailable", "completed", "cancelled"].includes(creation.status);
}

function executionIsPending(creation: QuestCreationView): boolean {
  return ["dispatching", "partial", "recovering", "unavailable"].includes(creation.status);
}

function creationStatusLabel(status: QuestCreationView["status"]): string {
  return {
    draft: "草案中",
    proposal_generating: "首问题生成中",
    proposal_ready: "待最终确认",
    proposal_stale: "依据已变化",
    dispatching: "正在创建",
    partial: "部分完成",
    recovering: "正在恢复",
    unavailable: "持久对象不可验证",
    completed: "已完成",
    cancelled: "已取消",
  }[status];
}

function draftSaveLabel(state: SaveState, edited: boolean): string {
  if (state === "opening") return "正在建立草稿";
  if (state === "unsaved") return "修改等待自动保存";
  if (state === "saving") return "正在自动保存…";
  if (state === "saved") return edited ? "草案已自动保存" : "草稿已同步";
  if (state === "error") return "自动保存失败 · 草案仍留在当前窗口";
  return "已恢复草稿";
}

function footerCopy(
  creation: QuestCreationView | null,
  draft: QuestDraft,
  proposal: QuestionContent | null,
  proposalDirty: boolean,
  inFlight: InFlightOperations,
): string {
  if (!creation) return "正在准备研究草稿";
  if (inFlight.confirming || creation.status === "dispatching") return "正在创建；重复确认已禁用，可安全关闭后恢复";
  if (creation.status === "recovering") return "正在继续尚未完成的创建步骤；已完成的步骤已保存";
  if (creation.status === "partial") return "Quest 已创建，第一个问题尚未完成；系统会继续对账";
  if (creation.status === "unavailable") return "暂时无法核实创建结果，系统正在自动重试";
  if (creation.status === "completed") return "Quest 与第一个问题已就绪";
  if (creation.status === "cancelled") return "已取消创建";
  if (!meaningful(draft.goal)) return "请先填写 Quest 目标";
  if (!meaningful(draft.completion_criteria)) return "还需填写边界";
  if (!validTimeBudget(draft.time_budget)) return "请填写有效的研究时间预算";
  if (creation.resource_envelope?.status !== "current") return "请检测本机计算卡，确认本次研究可用的资源";
  if (!proposal) {
    const deepfetch = currentDeepFetch(creation);
    if (deepfetch?.status === "failed") {
      if (!deepfetch.run) return preparationRetryBlocked(deepfetch)
        ? preparationReconciliationCopy(deepfetch) : "资料准备未完成；可以重新准备第一问";
      return deepfetchRequiresSuccessorBasis(deepfetch)
        ? "DeepFetch 未完成；修改并保存当前 Draft 形成新 DraftRevision，再准备 acquisition successor"
        : "DeepFetch 未完成；可沿同一 correlation 重试";
    }
    if (creation.status === "proposal_generating") {
      return creation.route === "deepfetch"
        ? "正在整理检索到的资料并起草第一个问题"
        : "正在起草第一个问题";
    }
    return "请生成第一个问题";
  }
  if (proposalDirty) return "首问题修改正在自动保存";
  if (!questionIsComplete(proposal)) return "首问题仍需补齐四个必填字段";
  if (!confirmationIsCurrent(creation)) return "研究依据已变化，正在更新确认内容";
  return "研究目标和第一问已就绪，请核对后确认创建";
}

function proposalSourceCopy(creation: QuestCreationView | null): string {
  if (!creation) return "正在读取草稿";
  if (creation.status === "proposal_generating") {
    return creation.route === "deepfetch"
      ? "正在整理检索材料"
      : "正在起草";
  }
  if (creation.proposal?.status === "stale") return "请按当前研究目标复核旧草稿";
  if (creation.proposal?.status === "incomplete") {
    return "还需补齐必填内容";
  }
  if (creation.proposal) {
    return creation.route === "deepfetch" ? "根据检索材料起草" : "根据当前研究目标起草";
  }
  if (currentProposalGeneration(creation)?.status === "capability_unavailable") return "起草服务暂时不可用";
  return "等待生成";
}

function computeCopy(creation: QuestCreationView | null, selectedCount: number, editable: boolean): string {
  const compute = creation?.compute;
  if (!compute) return "尚未检测本机计算卡";
  if (compute.status === "unavailable") {
    return `capability_unavailable · ${compute.reason?.code ?? "host_compute_unavailable"}`;
  }
  if (!compute.devices.length) return "检测完成，当前没有可供选择的计算卡";
  const selection = selectedCount ? `已选 ${selectedCount} 张` : "尚未选择";
  return `检测到 ${compute.devices.length} 张计算卡，${selection}。` + (editable ? "点击设备可更改选择。" : "");
}

function intentSessionStatusLabel(status: string | undefined): string {
  const labels: Record<string, string> = {
    opening: "正在连接",
    open: "会话就绪",
    active: "对话中",
    closed: "已结束",
  };
  return labels[status ?? "opening"] ?? status ?? "正在连接";
}

function formatSelectedDevices(creation: QuestCreationView): string {
  const envelope = creation.resource_envelope;
  if (!envelope || !envelope.selected_device_uuids.length) return "未选设备";
  const devicesByUuid = new Map(
    (creation.compute?.devices ?? []).map((device) => [device.uuid, device.name]),
  );
  const counts = new Map<string, number>();
  for (const uuid of envelope.selected_device_uuids) {
    const label = devicesByUuid.get(uuid) ?? uuid;
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([label, count]) => (count > 1 ? `${count} × ${label}` : label))
    .join("、");
}

function sidebarDevicesCopy(creation: QuestCreationView): string {
  const envelope = creation.resource_envelope;
  if (!envelope) return "尚未检测并选择";
  if (!envelope.selected_device_uuids.length) return "已检测，尚未选择计算卡";
  return formatSelectedDevices(creation);
}

function resourceEnvelopeCopy(creation: QuestCreationView): string {
  const envelope = creation.resource_envelope;
  if (!envelope) return "请先检测并选择设备。";
  const devices = formatSelectedDevices(creation);
  return `已选 ${envelope.selected_device_uuids.length} 张设备（${devices}），建议时间预算 ${timeBudgetLabel(envelope.time_budget)}；实际用时将在研究中记录，预算不作为自动截止时间。`;
}

function formatMemory(memoryTotalMib: number): string {
  const gib = memoryTotalMib / 1024;
  return `${Number.isInteger(gib) ? gib.toFixed(0) : gib.toFixed(1)} GiB`;
}

function boundaryText(draft: QuestDraft): string {
  const completion = draft.completion_criteria;
  const exclusions = draft.literature.scope_exclusions;
  if (!exclusions.trim()) return completion;
  return `${completion}${BOUNDARY_SEGMENT_SEPARATOR}${exclusions}`;
}

function boundaryInputMaxLength(draft: QuestDraft): number {
  return draft.literature.scope_exclusions.trim()
    ? BOUNDARY_CANONICAL_INPUT_MAX_LENGTH
    : BOUNDARY_RAW_INPUT_MAX_LENGTH;
}

function boundaryDraft(draft: QuestDraft, boundary: string): QuestDraft {
  const separatorIndex = boundary.indexOf(BOUNDARY_SEGMENT_SEPARATOR);
  const rawCompletion = separatorIndex >= 0
    ? boundary.slice(0, separatorIndex)
    : boundary.slice(0, BOUNDARY_COMPLETION_MAX_LENGTH);
  const rawExclusions = separatorIndex >= 0
    ? boundary.slice(separatorIndex + BOUNDARY_SEGMENT_SEPARATOR.length)
    : boundary.slice(BOUNDARY_COMPLETION_MAX_LENGTH);
  const completion = rawCompletion.slice(0, BOUNDARY_COMPLETION_MAX_LENGTH);
  const completionOverflow = rawCompletion.slice(BOUNDARY_COMPLETION_MAX_LENGTH);
  const exclusions = `${completionOverflow}${rawExclusions}`.slice(
    0,
    BOUNDARY_EXCLUSIONS_MAX_LENGTH,
  );
  return {
    ...draft,
    completion_criteria: completion,
    literature: {
      ...draft.literature,
      // One visible Boundary remains reversible across the two durable fields;
      // neither half can overflow its public write-contract limit.
      scope_exclusions: exclusions,
    },
  };
}

function messageFor(code: string): string {
  const messages: Record<string, string> = {
    quest_draft_stale: "Quest basis 已变化；已停止当前写入，请重新检查字段。",
    question_proposal_stale: "首问题依据已变化；旧 Proposal 保留，请重新生成或编辑后复核。",
    creation_input_stale: "材料集合或已读内容已经变化，请重新生成理解与问题预览。",
    creation_understanding_invalid: "材料理解结果未通过结构或引用核验，系统未能接纳本轮准备。",
    creation_reassessment_invalid: "重估变更后的材料理解结果未通过结构或引用核验。",
    creation_understanding_required: "请先读取当前材料并形成创建理解。",
    creation_source_not_accepted: "选中材料尚未完成正式接纳，请刷新状态后重试。",
    quest_reload_stale: "载入期间 durable 版本再次推进；本地未保存修改仍保留，请重新载入。",
    confirmation_preview_required: "Impact Preview 尚未绑定当前 Quest 与首问题，不能确认。",
    confirmation_preview_stale: "Impact Preview 已陈旧；等待系统自动刷新后再确认。",
    quest_basis_incomplete: "请先补齐 Quest 目标与边界。",
    quest_boundary_too_long: "边界正文最多 12,000 字；“范围与排除”分隔文字不计入正文。请缩短后再保存。",
    resource_envelope_required: "请先检测真实本机计算卡并形成 Quest Resource Envelope。",
    acquisition_session_required: "请先检测真实文献获取环境并形成当前 AcquisitionSession。",
    acquisition_session_stale: "AcquisitionSession 与当前文献配置不一致；请重新检测。",
    acquisition_session_not_ready: "当前 AcquisitionSession 尚未 ready；请按状态提示处理后重新检测。",
    deepfetch_acquisition_not_ready: "DeepFetch 正等待当前 AcquisitionSession 恢复 ready。",
    deepfetch_provider_reconciliation_pending: "研究资料准备的结果仍待确认。草稿与已有材料已保存，系统会继续核对原调用。",
    deepfetch_hosted_acquisition_proof_missing: "文献获取记录尚未核对完整。草稿与已有材料已保存；重试会先核对原请求。",
    deepfetch_hosted_acquisition_proof_mismatch: "文献获取记录与阅读结果不一致。草稿与已有材料已保存；重试会先核对原请求。",
    deepfetch_hosted_acquisition_artifact_mismatch: "同一文献的文件内容或格式不一致，尚未接纳结果。草稿与已有材料已保存。",
    institutional_entry_required: "全面搜索需要填写获准的图书馆或数据库入口链接。",
    library_entry_url_required: "要求机构访问时请填写图书馆或数据库入口，或切换为仅获取开放全文。",
    institutional_login_required: "请在已打开的 Google Chrome 资源页完成机构登录，然后重新检测。",
    institutional_preflight_unavailable: "机构资源预检未通过；请确认本机浏览器控制与入口可用。",
    institutional_resource_unverified: "浏览器已连接，但尚未验证到获准的数据库资源页。",
    nature_downloader_unavailable: "固定 Nature Downloader provider 当前不可执行。",
    deepfetch_acquisition_waiting_user: "DeepFetch 已保存精确批次，正在等待你完成浏览器登录；恢复后不会换 request_id。",
    literature_snapshot_required: "当前 DeepFetch basis 尚无已接纳 LiteratureSnapshot；请先运行或重试检索。",
    literature_snapshot_stale: "LiteratureSnapshot 与当前 DraftRevision 不一致；旧快照已保留但不会静默套用。",
    web_search_temporarily_unavailable: "真实 Web Search 暂不可用；可沿同一 correlation 重试，不会转成 direct waiver。",
    deepfetch_web_evidence_invalid: "DeepFetch 本次 Attempt 缺少可验证的 Web Search / Fetch 证据，已失败且未接纳结果。重试时会先执行短 Web Evidence Gate。",
    codex_deepfetch_failed: "本次补充检索未能完成，当前草稿与已有材料已保留，可重新尝试。",
    codex_deepfetch_timeout: "研究资料准备超时。草稿与已有材料已保存；重试会先核对原调用的结果。",
    deepfetch_provider_stopped: "DeepFetch Provider 已停止；系统会按原 correlation 恢复，不会接纳晚到结果。",
    deepfetch_run_identity_conflict: "DeepFetch 的 durable Run 身份与当前执行记录冲突。",
    initialization_cancelled: "初始化已取消；DeepFetch 结果不会转成 Proposal 或任何 domain object。",
    research_memory_asset_intake_not_delivered: "材料接纳尚未交付；raw 文件或路径不能进入 basis。",
    codex_cli_unavailable: "生产 Proposal Drafter 当前不可用；系统不会用静态模板代替。",
    codex_cli_failed: "生产 Proposal Drafter 未完成请求；当前草案与旧 Proposal 已保留。",
    proposal_drafter_unavailable: "生产 Proposal Drafter 当前不可用；当前草案仍可继续编辑。",
    csrf_token_unavailable: "会话写入凭据不可用，请重新打开认证页面。",
    companion_session_busy: "当前创建工作仍在执行或排队，请结束后再输入 /new。",
    intent_session_closed: "当前创建助手已结束；已保存草稿与工作记录保留。",
    idempotency_conflict: "该操作的重试内容与原请求不一致，已安全停止。",
    compute_device_selection_stale: "本机设备快照已变化，请重新检测并选择。",
    host_compute_unavailable: "本机计算 Provider 当前不可用。",
    quest_initialization_poll_timeout: "后台操作仍未收敛；可以关闭窗口，稍后从同一入口恢复。",
  };
  return messages[code] ?? `操作未完成（${code}）。当前 durable 草案与已接纳事实不会回滚。`;
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}
