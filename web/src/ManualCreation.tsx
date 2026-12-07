import { useWorkMaterialDraft, WorkMaterialFields, WorkMaterialReferences } from "./WorkMaterialForm";
import type { WorkMaterialReceipt } from "./workMaterialApi";
import type { CreationResearchBasis, DeepFetchActivityEvent } from "./api";
import { CreationUnderstanding } from "./CreationUnderstanding";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { useReplyStream } from "./chatReplyStream";
import "./ManualCreation.css";


export type ManualQuestionContent = {
  title: string;
  unknown_statement: string;
  answer_shape: string;
  applicability_scope: string;
  background_context: string;
  requirements_constraints: string;
};

export type ManualCreationReceiptState =
  | {
      status: "not_attempted";
      reason?: { code: string; upstream_step?: string };
    }
  | {
      status: "accepted";
      issuer: string;
      kind: string;
      receipt_ref: string;
      subject_ref: string;
      payload_hash: string;
    }
  | {
      status: "rejected" | "stale" | "unavailable";
      reason: { code: string; upstream_step?: string };
    };

export type ManualCreationAcceptedMaterialBindingView = {
  asset_ref: string;
  version_ref: string;
  content_hash: string;
  manifest_hash: string;
  receipt: Extract<ManualCreationReceiptState, { status: "accepted" }>;
};

export type ManualCreationConfirmedSeedValue = {
  intent: string;
  fields: ManualQuestionContent;
  accepted_material_bindings: readonly ManualCreationAcceptedMaterialBindingView[];
  deepfetch_preference: "use" | "skip" | "later";
};

export type ManualCreationSeedView = {
  ref: string | null;
  hash: string | null;
  value: ManualCreationConfirmedSeedValue | null;
  receipt: ManualCreationReceiptState;
};

export type ManualCreationDeepFetchView = {
  status:
    | "not_started"
    | "queued"
    | "running"
    | "completed"
    | "failed"
    | "cancelled"
    | "unavailable";
  run_ref: string | null;
  attempt_ref?: string | null;
  phase?: string | null;
  started_at?: number | null;
  updated_at?: number | null;
  recent_events?: DeepFetchActivityEvent[];
  last_activity_at?: number | null;
  last_stdout_at?: number | null;
  heartbeat_at?: number | null;
  stdout_bytes?: number | null;
  receipt: ManualCreationReceiptState;
  reason?: { code: string } | null;
};

export type ManualCreationResearchView = {
  decision: "undecided" | "deepfetch" | "waiver";
  basis_hash: string | null;
  deepfetch: ManualCreationDeepFetchView | null;
  waiver_receipt: ManualCreationReceiptState;
};

export type ManualCreationDraftingTurn = {
  turn_ref: string;
  role: "user" | "assistant";
  content: string;
  status?: "queued" | "running" | "completed" | "failed";
};

export type ManualCreationDraftingSessionView = {
  session_ref: string | null;
  status: "inactive" | "ready" | "waiting" | "unavailable" | "closed";
  turns: readonly ManualCreationDraftingTurn[];
  reason?: { code: string } | null;
};

export type ManualQuestionProposalView = {
  ref: string;
  hash: string;
  content: ManualQuestionContent;
  status: "draft" | "current" | "confirmed" | "stale";
};

export type ManualQuestionCreationView = {
  work_materials?: WorkMaterialReceipt[];
  creation_basis?: CreationResearchBasis | null;
  quest_goal?: {
    goal: string;
    completion_criteria: string;
    revision_ref?: string | null;
    status?: string | null;
  } | null;
  suggested_proposal?: ManualQuestionContent | null;
  ai_draft_status?: string | null;
  creation_id: string;
  generation?: number;
  status:
    | "seed_draft"
    | "seed_confirmed"
    | "drafting"
    | "proposal_ready"
    | "confirming"
    | "partial"
    | "recovering"
    | "completed"
    | "cancelled"
    | "stale"
    | "unavailable";
  quest_ref: string;
  quest_title?: string | null;
  parent_question_ref: string;
  parent_question_title?: string | null;
  seed: ManualCreationSeedView;
  research: ManualCreationResearchView;
  drafting_session: ManualCreationDraftingSessionView;
  proposal: ManualQuestionProposalView | null;
  receipts: {
    proposal_confirmation: ManualCreationReceiptState;
    question_content: ManualCreationReceiptState;
    question_identity: ManualCreationReceiptState;
  };
  question_anchor?: {
    ref: string;
    question_ref: string;
    content_ref: string;
    content_hash: string;
  } | null;
  failure?: { code: string; message?: string } | null;
};

export type ManualCreationMaterialDraft = {
  mode: "unprovided" | "folder" | "files" | "path";
  files: readonly File[];
  local_path: string;
};

export type ManualCreationSeedConfirmationDraft = {
  intent: string;
  fields: ManualQuestionContent;
  deepfetch_preference: "use" | "skip" | "later";
  material_draft: ManualCreationMaterialDraft;
};

export type ManualCreationProposalSaveInput = {
  creation_id: string;
  expected_basis_hash: string;
  expected_input_identity_hash: string | null;
  expected_proposal_ref: string | null;
  expected_proposal_hash: string | null;
  content: ManualQuestionContent;
};

export type ManualCreationProps = {
  view: ManualQuestionCreationView;
  returnFocusTo?: HTMLElement | null;
  onClose: () => void;
  onCancel: (input: { creation_id: string }) => void | Promise<void>;
  onConfirmSeed?: (input: {
    creation_id: string;
    seed: ManualCreationSeedConfirmationDraft;
  }) => void | Promise<void>;
  onStartDeepFetch?: (input: {
    creation_id: string;
    seed_ref: string;
    seed_hash: string;
  }) => void | Promise<void>;
  onConfirmWaiver?: (input: {
    creation_id: string;
    seed_ref: string;
    seed_hash: string;
  }) => void | Promise<void>;
  onRequestAiDraft?: (input: {
    creation_id: string;
    fields: ManualQuestionContent;
    intent?: string;
    use_deepfetch: boolean;
  }) => void | Promise<void>;
  onSendDraftMessage: (input: {
    creation_id: string;
    session_ref: string | null;
    expected_basis_hash?: string;
    message: string;
  }) => void | Promise<void>;
  onRefreshDraftSession?: () => void | Promise<void>;
  onUnderstandMaterials?: (input: { creation_id: string }) => void | Promise<void>;
  onSaveProposal: (
    input: ManualCreationProposalSaveInput,
  ) => ManualQuestionProposalView | Promise<ManualQuestionProposalView>;
  onConfirmProposal: (input: {
    creation_id: string;
    proposal_ref?: string;
    proposal_hash?: string;
    content: ManualQuestionContent;
    intent?: string;
  }) => void | Promise<void>;
  onMaterialDraftChange?: (draft: ManualCreationMaterialDraft) => void;
};

type BusyAction =
  | "materials"
  | "ai_draft"
  | "message"
  | "proposal"
  | "confirm"
  | "cancel";

const blankQuestion: ManualQuestionContent = {
  title: "",
  unknown_statement: "",
  answer_shape: "",
  applicability_scope: "",
  background_context: "",
  requirements_constraints: "",
};

const requiredFields: ReadonlyArray<keyof ManualQuestionContent> = [
  "title",
  "unknown_statement",
  "answer_shape",
  "applicability_scope",
];

const questionFieldMaxLengths: Record<keyof ManualQuestionContent, number> = {
  title: 500,
  unknown_statement: 8_000,
  answer_shape: 8_000,
  applicability_scope: 8_000,
  background_context: 12_000,
  requirements_constraints: 12_000,
};
const seedIntentMaxLength = 12_000;
const draftingMessageMaxLength = 12_000;
const maxAcceptedMaterialBindings = 100;
const pseudoQuestionValues = new Set([
  "unknown",
  "not_applicable",
  "not applicable",
  "n/a",
  "na",
]);

const proposalFields: ReadonlyArray<{
  key: keyof ManualQuestionContent;
  label: string;
  seedLabel: string;
  placeholder: string;
  full?: boolean;
  rows: number;
}> = [
  {
    key: "title",
    label: "问题标题",
    seedLabel: "问题标题，可选",
    placeholder: "简短导航标签，例如：低资源条件下的长链一致性边界",
    full: true,
    rows: 1,
  },
  {
    key: "unknown_statement",
    label: "要解决的未知",
    seedLabel: "要解决的未知，可选",
    placeholder: "你真正还不知道、希望研究回答的是什么？",
    rows: 3,
  },
  {
    key: "answer_shape",
    label: "合格答案的形状",
    seedLabel: "合格答案的形状，可选",
    placeholder: "需要回答什么、形成何种结论并说明哪些边界？题意已有的真实阈值应保留，不用报告格式或实验步骤代替。",
    rows: 3,
  },
  {
    key: "applicability_scope",
    label: "适用范围与排除项",
    seedLabel: "适用范围与排除项，可选",
    placeholder: "答案适用于哪些对象、条件和范围？明确排除什么？",
    full: true,
    rows: 3,
  },
  {
    key: "background_context",
    label: "背景上下文",
    seedLabel: "背景上下文，可选",
    placeholder: "理解这个问题所需的背景。",
    rows: 3,
  },
  {
    key: "requirements_constraints",
    label: "会改变问题含义的约束",
    seedLabel: "会改变问题含义的约束，可选",
    placeholder: "按需写会改变问题含义的真实要求、约束及来源；普通实现偏好不作为题意硬约束。可留空。",
    rows: 3,
  },
];

function receiptAccepted(receipt: ManualCreationReceiptState): boolean {
  return receipt.status === "accepted";
}

function contentEquals(
  left: ManualQuestionContent,
  right: ManualQuestionContent,
): boolean {
  return proposalFields.every(({ key }) => left[key] === right[key]);
}

function cloneContent(content: ManualQuestionContent): ManualQuestionContent {
  return { ...content };
}

function normalizeContent(content: ManualQuestionContent): ManualQuestionContent {
  return {
    title: content.title.trim(),
    unknown_statement: content.unknown_statement.trim(),
    answer_shape: content.answer_shape.trim(),
    applicability_scope: content.applicability_scope.trim(),
    background_context: content.background_context.trim(),
    requirements_constraints: content.requirements_constraints.trim(),
  };
}

function questionComplete(content: ManualQuestionContent): boolean {
  return contentIssue(content, true) === null;
}

function contentIssue(
  content: ManualQuestionContent,
  requireComplete: boolean,
): { key: keyof ManualQuestionContent; code: string } | null {
  for (const { key } of proposalFields) {
    const value = content[key].trim();
    if (value.length > questionFieldMaxLengths[key]) {
      return { key, code: `${key}_too_long` };
    }
    if (
      requireComplete &&
      requiredFields.includes(key) &&
      (!value || pseudoQuestionValues.has(value.toLowerCase()))
    ) {
      return { key, code: `${key}_required` };
    }
  }
  return null;
}

function errorDetail(caught: unknown): { code: string; message: string } {
  if (caught && typeof caught === "object") {
    const code = "code" in caught && typeof caught.code === "string"
      ? caught.code
      : "manual_creation_action_failed";
    const messages: Record<string, string> = {
      creation_input_stale: "材料集合或已读内容已经变化，请刷新理解后复核问题草案。",
      creation_understanding_required: "请先阅读当前材料并形成理解，再继续保存或确认。",
      creation_understanding_invalid: "资料初步理解结果格式校验未通过，系统未能保存该次理解。请重试。",
      creation_revision_invalid: "结合文献更新课题理解时校验未通过。请重试。",
      creation_reassessment_invalid: "重新评估资料变更时校验未通过。请重试。",
      creation_source_not_accepted: "选中材料尚未完成正式接纳，请刷新状态后重试。",
      manual_proposal_basis_stale: "问题草案依据已变化，请复核并保存当前版本后再确认。",
    };
    const message = messages[code] ?? ("message" in caught && typeof caught.message === "string"
      ? caught.message
      : code);
    return { code, message };
  }
  return {
    code: "manual_creation_action_failed",
    message: "操作没有完成；当前 CreationContext 保持不变。",
  };
}

function receiptCopy(receipt: ManualCreationReceiptState): string {
  if (receipt.status === "accepted") return `accepted · ${receipt.receipt_ref}`;
  if (receipt.status === "not_attempted") {
    return receipt.reason?.code ?? "not_attempted";
  }
  return `${receipt.status} · ${receipt.reason.code}`;
}

function deepFetchCopy(deepfetch: ManualCreationDeepFetchView | null): string {
  if (!deepfetch || deepfetch.status === "not_started") return "尚未启动";
  if (deepfetch.status === "queued") return "已排队，正在准备文献检索…";
  if (deepfetch.status === "running") {
    const latest = deepfetch.recent_events?.[deepfetch.recent_events.length - 1]?.label;
    return latest ? `${deepfetch.phase ?? "运行中"} · ${latest}` : (deepfetch.phase ?? "正在进行文献检索…");
  }
  if (deepfetch.status === "completed") {
    return receiptAccepted(deepfetch.receipt)
      ? `当前批次已完成 · ${receiptCopy(deepfetch.receipt)}`
      : "执行已完成；等待独立 completion receipt";
  }
  return `${deepfetch.status} · ${deepfetch.reason?.code ?? "可重试或明确 waiver"}`;
}

function actionLabel(action: BusyAction | null): string | null {
  const labels: Record<BusyAction, string> = {
    materials: "正在保存并刷新材料…",
    ai_draft: "正在生成问题草稿…",
    message: "正在发送消息…",
    proposal: "正在保存问题草案…",
    confirm: "正在确认添加问题…",
    cancel: "正在取消…",
  };
  return action === null ? null : labels[action];
}

export function ManualCreation({
  view,
  returnFocusTo,
  onClose,
  onCancel,
  onRequestAiDraft,
  onSendDraftMessage,
  onRefreshDraftSession,
  onSaveProposal,
  onConfirmProposal,
}: ManualCreationProps) {
  const referenceDraft = useWorkMaterialDraft(`manual:${view.creation_id}`, `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/material-receiver`);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const sessionInputRef = useRef<HTMLTextAreaElement>(null);
  const sessionTranscriptRef = useRef<HTMLDivElement>(null);
  const firstMissingFieldRef = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);
  const savePromiseRef = useRef<Promise<ManualQuestionProposalView | null> | null>(null);
  const busyActionRef = useRef<BusyAction | null>(null);
  const closingRef = useRef(false);
  const aiDraftRequestedRef = useRef(false);
  const aiDraftBaselineTurnRef = useRef<string | null>(null);
  const latestCompletedAssistantTurnRef = [...view.drafting_session.turns]
    .reverse()
    .find(turn => turn.role === "assistant" && (turn.status ?? "completed") === "completed")?.turn_ref ?? null;
  const proposalDraftRef = useRef<ManualQuestionContent>(
    cloneContent(view.suggested_proposal ?? view.proposal?.content ?? view.seed.value?.fields ?? blankQuestion),
  );
  const savedProposalRef = useRef<ManualQuestionProposalView | null>(view.proposal);

  const [dialogOpen, setDialogOpen] = useState(false);
  const [intentDraft, setIntentDraft] = useState(view.seed.value?.intent ?? "");
  const [useDeepFetch, setUseDeepFetch] = useState(view.research.decision === "deepfetch");
  const [proposalDraft, setProposalDraft] = useState<ManualQuestionContent>(
    cloneContent(view.suggested_proposal ?? view.proposal?.content ?? view.seed.value?.fields ?? blankQuestion),
  );
  const [savedProposal, setSavedProposal] = useState<ManualQuestionProposalView | null>(
    view.proposal,
  );
  const [messageDraft, setMessageDraft] = useState("");
  const [pendingMessage, setPendingMessage] = useState<{
    content: string;
    previousTurnRefs: Set<string>;
  } | null>(null);
  const pendingMessageProjected = Boolean(pendingMessage && view.drafting_session.turns.some(
    (turn) => turn.role === "user" && turn.content === pendingMessage.content
      && !pendingMessage.previousTurnRefs.has(turn.turn_ref),
  ));
  const pendingReply = [...view.drafting_session.turns].reverse().find(
    (turn) => turn.role === "assistant" && ["queued", "running"].includes(turn.status ?? ""),
  );
  const replyPath = pendingReply
    ? `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/drafting-session/turns/${encodeURIComponent(pendingReply.turn_ref.replace(/:assistant$/, ""))}/stream`
    : null;
  const refreshDraftRef = useRef(onRefreshDraftSession);
  const draftRefreshPendingRef = useRef(false);
  refreshDraftRef.current = onRefreshDraftSession;
  const refreshDraft = useCallback(() => {
    if (draftRefreshPendingRef.current) return;
    draftRefreshPendingRef.current = true;
    void Promise.resolve().then(() => refreshDraftRef.current?.()).catch(() => {
      // The next projection refresh retries without turning an accepted send into a failure.
    }).finally(() => { draftRefreshPendingRef.current = false; });
  }, []);
  const replyPreview = useReplyStream(replyPath, refreshDraft);

  useEffect(() => {
    if (pendingMessageProjected) setPendingMessage(null);
  }, [pendingMessageProjected]);

  const researchRunning = Boolean(
    (view.research.deepfetch && ["queued", "running", "accepting"].includes(view.research.deepfetch.status))
    || view.ai_draft_status === "running",
  );

  useEffect(() => {
    if (!replyPath && !researchRunning) return;
    const timer = window.setInterval(refreshDraft, 1500);
    return () => window.clearInterval(timer);
  }, [replyPath, researchRunning, refreshDraft]);

  useEffect(() => {
    const transcript = sessionTranscriptRef.current;
    if (transcript) transcript.scrollTop = transcript.scrollHeight;
  }, [view.drafting_session.turns, pendingMessage, replyPreview?.text]);
  const [busyAction, setBusyAction] = useState<BusyAction | null>(null);
  const [proposalSaving, setProposalSaving] = useState(false);
  const [closing, setClosing] = useState(false);
  const [proposalConfirmationDispatched, setProposalConfirmationDispatched] = useState(false);
  const [localFailure, setLocalFailure] = useState<{
    code: string;
    message: string;
  } | null>(null);

  const proposalConfirmed = receiptAccepted(view.receipts.proposal_confirmation);
  const terminal = view.status === "completed" || view.status === "cancelled";
  const writesUnavailable = view.status === "stale" || view.status === "unavailable";
  const proposalConfirmationPending =
    proposalConfirmationDispatched && !proposalConfirmed;
  const isBusy = busyAction !== null || proposalSaving || closing || referenceDraft.busy;
  const authoritativeProposal = savedProposal ?? view.proposal;
  const proposalIssue = useMemo(
    () => contentIssue(proposalDraft, true),
    [proposalDraft],
  );
  const canConfirmProposal =
    questionComplete(proposalDraft) &&
    !proposalConfirmed &&
    !proposalConfirmationDispatched &&
    !referenceDraft.pending &&
    !researchRunning &&
    !terminal &&
    !writesUnavailable &&
    !isBusy;

  const visibleFailure = localFailure ?? (view.failure
    ? {
        code: view.failure.code,
        message: view.failure.message ?? view.failure.code,
      }
    : null);

  useEffect(() => {
    mountedRef.current = true;
    const dialog = dialogRef.current;
    if (!returnFocusRef.current) {
      returnFocusRef.current = returnFocusTo ?? (
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      );
    }
    if (dialog && !dialog.open) dialog.showModal();

    const openFrame = requestAnimationFrame(() => {
      setDialogOpen(true);
    });
    return () => {
      mountedRef.current = false;
      cancelAnimationFrame(openFrame);
      if (closeTimerRef.current !== null) clearTimeout(closeTimerRef.current);
    };
  }, [returnFocusTo]);

  useEffect(() => {
    if (!dialogOpen) return;
    let transitionFallback: ReturnType<typeof setTimeout> | null = null;
    const focusInitialControl = () => {
      const dialog = dialogRef.current;
      const closeButton = closeButtonRef.current;
      if (!dialog?.open || !closeButton?.isConnected) return true;
      if (
        document.activeElement instanceof HTMLElement &&
        dialog.contains(document.activeElement)
      ) {
        return true;
      }
      void closeButton.offsetWidth;
      closeButton.focus({ preventScroll: true });
      return document.activeElement === closeButton;
    };
    const postTopLayerTimer = setTimeout(() => {
      if (!focusInitialControl()) {
        transitionFallback = setTimeout(focusInitialControl, 260);
      }
    }, 0);
    return () => {
      clearTimeout(postTopLayerTimer);
      if (transitionFallback !== null) clearTimeout(transitionFallback);
    };
  }, [dialogOpen]);

  useEffect(() => {
    setIntentDraft(view.seed.value?.intent ?? "");
    const nextProposal = cloneContent(
      view.suggested_proposal ?? view.proposal?.content ?? view.seed.value?.fields ?? blankQuestion,
    );
    proposalDraftRef.current = nextProposal;
    savedProposalRef.current = view.proposal;
    setProposalDraft(nextProposal);
    setSavedProposal(view.proposal);
    setUseDeepFetch(view.research.decision === "deepfetch");
    setMessageDraft("");
    setProposalSaving(false);
    setProposalConfirmationDispatched(false);
    setLocalFailure(null);
  }, [view.creation_id]);

  useEffect(() => {
    const incoming = view.proposal;
    if (!incoming) return;
    const current = savedProposalRef.current;
    if (current?.ref === incoming.ref && current.hash === incoming.hash && current.status === incoming.status) return;
    const wasDirty = current == null || !contentEquals(
      proposalDraftRef.current,
      current.content,
    );
    savedProposalRef.current = incoming;
    setSavedProposal(incoming);
    if (!wasDirty || contentEquals(proposalDraftRef.current, incoming.content)) {
      const next = cloneContent(incoming.content);
      proposalDraftRef.current = next;
      setProposalDraft(next);
    }
  }, [view.proposal?.hash, view.proposal?.ref, view.proposal?.status]);

  useEffect(() => {
    const incoming = view.suggested_proposal;
    if (!incoming) return;
    const isEmpty = proposalFields.every(({ key }) => !proposalDraftRef.current[key].trim());
    const hasNewAssistantTurn =
      latestCompletedAssistantTurnRef !== null
      && latestCompletedAssistantTurnRef !== aiDraftBaselineTurnRef.current;
    if ((aiDraftRequestedRef.current && hasNewAssistantTurn) || isEmpty) {
      aiDraftRequestedRef.current = false;
      const next = cloneContent(incoming);
      proposalDraftRef.current = next;
      setProposalDraft(next);
    }
  }, [view.suggested_proposal, latestCompletedAssistantTurnRef]);

  useEffect(() => {
    if (proposalConfirmed) setProposalConfirmationDispatched(true);
    if (
      !proposalConfirmed &&
      ["rejected", "stale", "unavailable"].includes(
        view.receipts.proposal_confirmation.status,
      )
    ) {
      setProposalConfirmationDispatched(false);
    }
  }, [proposalConfirmed, view.receipts.proposal_confirmation.status]);

  useEffect(() => {
    if (!visibleFailure) return;
    const frame = requestAnimationFrame(() => errorRef.current?.focus());
    return () => cancelAnimationFrame(frame);
  }, [visibleFailure?.code, visibleFailure?.message]);

  const finalizeClose = useCallback(() => {
    if (closeTimerRef.current !== null) return;
    const focusTarget = returnFocusRef.current;
    setDialogOpen(false);
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    closeTimerRef.current = setTimeout(() => {
      closeTimerRef.current = null;
      if (dialogRef.current?.open) dialogRef.current.close();
      onClose();
      requestAnimationFrame(() => {
        if (focusTarget?.isConnected) focusTarget.focus({ preventScroll: true });
      });
    }, reducedMotion ? 0 : 240);
  }, [onClose]);

  const runAction = useCallback(async (
    action: BusyAction,
    work: () => void | Promise<void>,
  ): Promise<boolean> => {
    if (busyActionRef.current !== null) return false;
    busyActionRef.current = action;
    setBusyAction(action);
    setLocalFailure(null);
    try {
      await work();
      return true;
    } catch (caught) {
      if (mountedRef.current) setLocalFailure(errorDetail(caught));
      return false;
    } finally {
      busyActionRef.current = null;
      if (mountedRef.current) setBusyAction(null);
    }
  }, []);

  const submitMaterials = async () => {
    const command = referenceDraft.materialCommand();
    if (!command) return;
    await runAction("materials", async () => {
      const accepted = await referenceDraft.submit(
        `/api/v1/manual-question-creations/${encodeURIComponent(view.creation_id)}/material-references`,
        command,
      );
      if (accepted) {
        referenceDraft.clear();
        await onRefreshDraftSession?.();
      }
    });
  };

  const triggerAiDraft = async () => {
    if (!onRequestAiDraft) return;
    aiDraftBaselineTurnRef.current = latestCompletedAssistantTurnRef;
    aiDraftRequestedRef.current = true;
    await runAction("ai_draft", () => onRequestAiDraft({
      creation_id: view.creation_id,
      fields: normalizeContent(proposalDraftRef.current),
      intent: intentDraft.trim() || undefined,
      use_deepfetch: useDeepFetch,
    }));
  };

  const sendMessage = async () => {
    const expectedBasisHash = view.research.basis_hash ?? view.seed.hash ?? undefined;
    const message = messageDraft.trim();
    const sessionRef = view.drafting_session.session_ref;
    if (!message || busyActionRef.current !== null || pendingMessage
      || terminal || writesUnavailable || proposalConfirmationPending) return;
    if (message.length > draftingMessageMaxLength) {
      setLocalFailure({
        code: "manual_drafting_message_too_long",
        message: `消息最多 ${draftingMessageMaxLength.toLocaleString()} 个字符。`,
      });
      sessionInputRef.current?.focus();
      return;
    }
    const originalDraft = messageDraft;
    setPendingMessage({
      content: message,
      previousTurnRefs: new Set(view.drafting_session.turns.map((turn) => turn.turn_ref)),
    });
    setMessageDraft("");
    const sent = await runAction("message", () => onSendDraftMessage({
      creation_id: view.creation_id,
      session_ref: sessionRef,
      expected_basis_hash: expectedBasisHash,
      message,
    }));
    if (mountedRef.current) {
      if (!sent) {
        setPendingMessage(null);
        setMessageDraft((current) => current || originalDraft);
      }
      requestAnimationFrame(() => sessionInputRef.current?.focus());
    }
  };

  const sendMessageOnEnter = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key !== "Enter"
      || event.shiftKey
      || event.nativeEvent.isComposing
    ) return;
    event.preventDefault();
    void sendMessage();
  };

  const persistProposal = useCallback(async (): Promise<ManualQuestionProposalView | null> => {
    const expectedBasisHash = view.research.basis_hash;
    if (
      !expectedBasisHash ||
      !questionComplete(proposalDraftRef.current) ||
      terminal ||
      writesUnavailable ||
      proposalConfirmed
    ) {
      return savedProposalRef.current;
    }
    if (savePromiseRef.current) {
      const pending = await savePromiseRef.current;
      if (!pending || contentEquals(proposalDraftRef.current, pending.content)) return pending;
      return persistProposal();
    }

    const basis = savedProposalRef.current;
    const captured = normalizeContent(proposalDraftRef.current);
    if (!contentEquals(captured, proposalDraftRef.current)) {
      proposalDraftRef.current = captured;
      if (mountedRef.current) setProposalDraft(captured);
    }
    if (basis?.status === "current" && contentEquals(captured, basis.content)) return basis;

    setProposalSaving(true);
    setLocalFailure(null);
    const promise = Promise.resolve().then(() => onSaveProposal({
      creation_id: view.creation_id,
      expected_basis_hash: expectedBasisHash,
      expected_input_identity_hash: view.creation_basis?.input_identity_hash ?? null,
      expected_proposal_ref: basis?.ref ?? null,
      expected_proposal_hash: basis?.hash ?? null,
      content: captured,
    })).then((saved) => {
      savedProposalRef.current = saved;
      if (mountedRef.current) setSavedProposal(saved);
      return saved;
    }).catch((caught) => {
      if (mountedRef.current) setLocalFailure(errorDetail(caught));
      return null;
    });
    savePromiseRef.current = promise;
    const saved = await promise;
    if (savePromiseRef.current === promise) savePromiseRef.current = null;
    if (mountedRef.current) setProposalSaving(false);
    if (saved && !contentEquals(proposalDraftRef.current, saved.content)) {
      return persistProposal();
    }
    return saved;
  }, [
    onSaveProposal,
    proposalConfirmed,
    terminal,
    view.creation_id,
    view.creation_basis,
    view.research.basis_hash,
    writesUnavailable,
  ]);

  const closePreservingProposal = async () => {
    if (closingRef.current) return;
    if (
      !view.research.basis_hash ||
      terminal || writesUnavailable || proposalConfirmed ||
      !questionComplete(proposalDraftRef.current)
    ) {
      finalizeClose();
      return;
    }
    closingRef.current = true;
    setClosing(true);
    const saved = await persistProposal();
    if (saved) {
      finalizeClose();
    } else {
      closingRef.current = false;
      if (mountedRef.current) setClosing(false);
    }
  };

  const confirmProposal = async () => {
    const issue = contentIssue(proposalDraft, true);
    if (issue) {
      setLocalFailure({
        code: issue.code,
        message: "请补齐所有必填研究问题字段后再确认添加。",
      });
      requestAnimationFrame(() => {
        dialogRef.current?.querySelector<HTMLElement>(
          `[data-manual-proposal-field="${issue.key}"]`,
        )?.focus({ preventScroll: false });
      });
      return;
    }
    if (busyActionRef.current !== null || proposalConfirmationDispatched) return;
    setProposalConfirmationDispatched(true);
    busyActionRef.current = "confirm";
    setBusyAction("confirm");
    setLocalFailure(null);
    try {
      const normalized = normalizeContent(proposalDraftRef.current);
      await onConfirmProposal({
        creation_id: view.creation_id,
        content: normalized,
        intent: intentDraft.trim() || normalized.title,
      });
    } catch (caught) {
      if (mountedRef.current) {
        setProposalConfirmationDispatched(false);
        setLocalFailure(errorDetail(caught));
      }
    } finally {
      busyActionRef.current = null;
      if (mountedRef.current) setBusyAction(null);
    }
  };

  const cancelCreation = async () => {
    const cancelled = await runAction("cancel", () => onCancel({
      creation_id: view.creation_id,
    }));
    if (cancelled) finalizeClose();
  };

  const updateProposal = (
    key: keyof ManualQuestionContent,
    value: string,
  ) => {
    const next = { ...proposalDraftRef.current, [key]: value };
    proposalDraftRef.current = next;
    setProposalDraft(next);
    setLocalFailure(null);
  };

  const trapFocus = (event: KeyboardEvent<HTMLDialogElement>) => {
    if (event.key !== "Tab") return;
    const dialog = dialogRef.current;
    if (!dialog) return;
    const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
      "button:not([disabled]), input:not([disabled]), textarea:not([disabled]), " +
      "select:not([disabled]), summary, a[href], [tabindex]:not([tabindex='-1'])",
    )).filter((element) => {
      const style = getComputedStyle(element);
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

  const sessionReady =
    view.drafting_session.status !== "closed" &&
    !terminal &&
    !writesUnavailable;
  const stepLabel = proposalConfirmed ? "已添加问题" : researchRunning ? "正在补充检索与起草" : "填写研究问题";
  const footerNote = proposalConfirmed
    ? "新研究问题已添加并进入研究树。"
    : proposalIssue
      ? "请补齐四项必填内容后确认添加问题。"
      : "所有必填内容已就绪，可直接点击「确认添加问题」。";
  const pendingActionLabel = closing
    ? "正在保存并关闭…"
    : proposalSaving
      ? "正在保存草案…"
      : proposalConfirmationDispatched && !proposalConfirmed
        ? "正在确认添加问题…"
        : actionLabel(busyAction);

  return (
    <dialog
      ref={dialogRef}
      className="manual-dialog"
      data-open={dialogOpen}
      data-prototype-source="d7e2c9b7"
      aria-labelledby="manual-creation-title"
      onKeyDown={trapFocus}
      onCancel={(event) => {
        event.preventDefault();
        void closePreservingProposal();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) void closePreservingProposal();
      }}
    >
      <section className="manual-window">
        <header className="manual-header">
          <span className="manual-symbol" aria-hidden="true">Q</span>
          <div className="manual-title">
            <small>添加研究问题</small>
            <h2 id="manual-creation-title">新建研究问题</h2>
            <p>自动继承当前项目配置与最新研究目标，补充后即可直接加入问题树</p>
          </div>
          <div className="manual-header-meta">
            <span className="manual-chip">当前项目 {view.quest_title ?? view.quest_ref}</span>
            <span className="manual-chip current">{stepLabel}</span>
          </div>
          <button
            ref={closeButtonRef}
            className="manual-close"
            type="button"
            aria-label="关闭添加问题窗口"
            onClick={() => void closePreservingProposal()}
            aria-busy={closing}
            title="关闭窗口"
            autoFocus
          >
            {closing ? <span className="manual-close-spinner" aria-hidden="true" /> : "×"}
          </button>
        </header>

        <div className="manual-body">
          {visibleFailure ? (
            <div
              ref={errorRef}
              className="manual-error"
              role="alert"
              tabIndex={-1}
            >
              <b>{visibleFailure.code}</b>
              <span>{visibleFailure.message}</span>
            </div>
          ) : null}
          <div className="manual-layout">
            <main className="manual-form" data-testid="manual-seed-and-proposal">
              {view.quest_goal ? (
                <section className="manual-seed-banner" aria-label="当前研究目标">
                  <i aria-hidden="true" />
                  <div>
                    <b>当前研究总目标（自动继承）</b>
                    <p>{view.quest_goal.goal}</p>
                    {view.quest_goal.completion_criteria ? (
                      <small>完成判定：{view.quest_goal.completion_criteria}</small>
                    ) : null}
                  </div>
                </section>
              ) : null}

              <div className="manual-parent-context">
                <b>关联上游问题</b>
                <span>
                  将在“{view.parent_question_title ?? view.parent_question_ref}”下添加此研究问题。
                </span>
              </div>

              <label className="manual-seed-intent" htmlFor="manual-seed-intent">
                <span className="manual-seed-intent-head">
                  <span className="manual-seed-mark" aria-hidden="true">≈</span>
                  <span><small>可选 · 仅用于辅助 AI 起草</small><b>补充思路或一句话说明</b></span>
                </span>
                <textarea
                  id="manual-seed-intent"
                  maxLength={seedIntentMaxLength}
                  value={intentDraft}
                  disabled={proposalConfirmed || terminal || writesUnavailable || isBusy}
                  placeholder="可选：简要描述你想探讨的新方向，便于 AI 帮你生成下方六个问题字段；你也可以直接手填下方六个字段。"
                  onChange={(event) => setIntentDraft(event.target.value)}
                />
              </label>

              <div className="manual-seed-start-grid">
                <section className="manual-material-card" aria-labelledby="manual-material-title">
                  <div className="manual-card-head"><div><b id="manual-material-title">附带材料（可选）</b><p>支持直接上传文件，或从服务器路径选取材料供理解与研究使用。</p></div></div>
                  <WorkMaterialFields
                    draft={referenceDraft}
                    disabled={proposalConfirmed || terminal || writesUnavailable || isBusy}
                    allowUpload
                    multiSelect
                    showReceipts={false}
                    onRetried={() => { void runAction("materials", () => onRefreshDraftSession?.()); }}
                  />
                  {referenceDraft.hasMaterials ? (
                    <button
                      type="button"
                      disabled={proposalConfirmed || terminal || writesUnavailable || isBusy || !!referenceDraft.pending}
                      onClick={() => void submitMaterials()}
                    >
                      保存所选材料
                    </button>
                  ) : null}
                  <WorkMaterialReferences receipts={view.work_materials ?? []} compact />
                </section>

                <div className="manual-fetch-card">
                  <div className="manual-card-head">
                    <b>AI 辅助生成 / 重写</b>
                    <p>基于已继承目标、附带材料和当前填写内容，在后台生成结构化问题草稿。</p>
                  </div>
                  <label className="library-scope">
                    <input
                      type="checkbox"
                      checked={useDeepFetch}
                      disabled={proposalConfirmed || terminal || writesUnavailable || isBusy || researchRunning}
                      onChange={(event) => setUseDeepFetch(event.target.checked)}
                    />
                    同时运行文献检索（DeepFetch）
                  </label>
                  {onRequestAiDraft ? (
                    <button
                      type="button"
                      disabled={proposalConfirmed || terminal || writesUnavailable || isBusy || researchRunning}
                      onClick={() => void triggerAiDraft()}
                    >
                      {researchRunning || busyAction === "ai_draft" ? "AI 正在生成问题草稿…" : "AI 生成 / 重写问题草稿"}
                    </button>
                  ) : null}
                  {view.research.deepfetch && view.research.deepfetch.status !== "not_started" ? (
                    <p>{deepFetchCopy(view.research.deepfetch)}</p>
                  ) : null}
                  {view.research.deepfetch?.recent_events?.length ? (
                    <ul className="manual-research-events" aria-label="检索进度">
                      {view.research.deepfetch.recent_events.map((event) => (
                        <li key={event.sequence}>
                          [{event.status}] {event.label}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              </div>

              {view.creation_basis ? <CreationUnderstanding basis={view.creation_basis} /> : null}

              <div className="manual-seed-divider">
                <span>研究问题详情（四项必填，两项可选 · 填完即可直接添加）</span>
              </div>

              <div className="manual-proposal-fields" aria-label="研究问题六字段表单">
                {proposalFields.map((field) => {
                  const required = requiredFields.includes(field.key);
                  const missing = proposalIssue?.key === field.key;
                  const common = {
                    "data-manual-proposal-field": field.key,
                    "aria-label": field.label,
                    "aria-required": required,
                    "aria-invalid": missing,
                    value: proposalDraft[field.key],
                    maxLength: questionFieldMaxLengths[field.key],
                    disabled:
                      proposalConfirmed || terminal || writesUnavailable ||
                      proposalConfirmationPending ||
                      busyAction === "confirm" || closing,
                    placeholder: field.placeholder,
                    onChange: (
                      event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>,
                    ) => updateProposal(field.key, event.target.value),
                    onBlur: (
                      event: React.FocusEvent<HTMLInputElement | HTMLTextAreaElement>,
                    ) => {
                      if (
                        event.relatedTarget instanceof Element &&
                        event.relatedTarget.closest("[data-manual-confirm-proposal]")
                      ) {
                        return;
                      }
                      if (
                        view.research.basis_hash &&
                        questionComplete(proposalDraftRef.current)
                      ) {
                        void persistProposal();
                      }
                    },
                  };
                  return (
                    <label
                      className={`manual-proposal-field${field.full ? " full" : ""}${required ? " required" : ""}`}
                      key={field.key}
                    >
                      <span className="manual-proposal-field-head">
                        <span>{field.label}</span>
                        <span>{required ? "必填" : "可选"}</span>
                      </span>
                      {field.rows === 1 ? (
                        <input
                          {...common}
                          ref={(element) => {
                            if (missing) firstMissingFieldRef.current = element;
                          }}
                        />
                      ) : (
                        <textarea
                          {...common}
                          rows={field.rows}
                          ref={(element) => {
                            if (missing) firstMissingFieldRef.current = element;
                          }}
                        />
                      )}
                    </label>
                  );
                })}
              </div>
            </main>

            <aside className="manual-side" aria-label="问题起草助手">
              <section
                className="manual-session"
                aria-labelledby="manual-session-title"
                data-testid="manual-drafting-session"
              >
                <header className="manual-session-head">
                  <span className="manual-session-orb" aria-hidden="true" />
                  <div>
                    <small>研究助手</small>
                    <b id="manual-session-title">一起完善这个问题</b>
                  </div>
                </header>

                <div className="manual-session-transcript" ref={sessionTranscriptRef} aria-live="polite">
                  {view.drafting_session.turns.length ? view.drafting_session.turns.map((turn) => (
                    <article className={`manual-message ${turn.role}`} key={turn.turn_ref}>
                      <small>{turn.role === "user" ? "你" : "研究助手"} · {turn.status ?? "completed"}</small>
                      <div style={{ whiteSpace: "pre-wrap" }}>{
                        turn.turn_ref === pendingReply?.turn_ref
                          ? replyPreview?.text || turn.content || "正在思考回复…"
                          : turn.content || (turn.status === "failed" ? "回复未能完成，请重试。" : "")
                      }</div>
                    </article>
                  )) : !pendingMessage ? (
                    <p className="manual-session-empty">
                      可以直接讨论问题表述、边界范围或补充检索，无需等待前置审批。
                    </p>
                  ) : null}
                  {pendingMessage && !pendingMessageProjected ? (
                    <>
                      <article className="manual-message user">
                        <small>你</small>
                        <div style={{ whiteSpace: "pre-wrap" }}>{pendingMessage.content}</div>
                      </article>
                      <article className="manual-message assistant">
                        <small>研究助手</small>
                        <div>正在思考回复…</div>
                      </article>
                    </>
                  ) : null}
                </div>

                <div className="manual-session-compose">
                  <label htmlFor="manual-session-input">和助手讨论</label>
                  <div>
                    <textarea
                      ref={sessionInputRef}
                      id="manual-session-input"
                      aria-label="在问题起草助手中发消息"
                      value={messageDraft}
                      maxLength={draftingMessageMaxLength}
                      disabled={
                        !sessionReady || terminal || writesUnavailable || isBusy || Boolean(pendingMessage) ||
                        proposalConfirmationPending
                      }
                      placeholder="讨论要解决的未知、适用范围，或让助手提出改进建议……"
                      onChange={(event) => setMessageDraft(event.target.value)}
                      onKeyDown={sendMessageOnEnter}
                    />
                    <button
                      type="button"
                      aria-label="发送消息"
                      disabled={
                        !sessionReady || terminal || writesUnavailable || isBusy || Boolean(pendingMessage) ||
                        proposalConfirmationPending || !messageDraft.trim() ||
                        messageDraft.trim().length > draftingMessageMaxLength
                      }
                      onClick={() => void sendMessage()}
                    >
                      ↑
                    </button>
                  </div>
                  <small>Enter 发送 · Shift+Enter 换行</small>
                </div>
              </section>
            </aside>
          </div>
        </div>

        <footer className="manual-footer" data-testid="manual-confirmation-footer">
          <span className="manual-footer-note" aria-live="polite">
            {pendingActionLabel ?? footerNote}
          </span>
          <button
            className="quiet"
            type="button"
            disabled={terminal || proposalConfirmationPending || isBusy}
            onClick={() => void cancelCreation()}
          >
            取消
          </button>
          <button
            className="primary confirm"
            type="button"
            data-manual-confirm-proposal
            disabled={!canConfirmProposal}
            onClick={() => void confirmProposal()}
          >
            {proposalConfirmed ? "问题已添加" : proposalConfirmationPending || busyAction === "confirm" ? "正在添加…" : "确认添加问题"}
          </button>
        </footer>
      </section>
    </dialog>
  );
}

export default ManualCreation;
