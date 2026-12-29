import * as React from "react";
import {
  AlertCircle,
  ArrowUp,
  Check,
  CheckCircle2,
  Cpu,
  FolderOpen,
  Globe,
  Loader2,
  Paperclip,
  RefreshCw,
  Settings,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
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
  type CreationResearchBasis,
  type DeepFetchActivityEvent,
  type IntentSessionTurn,
  type QuestCreationView,
  type QuestDraft,
  type QuestionContent,
} from "@/api";
import { useReplyStream } from "@/chatReplyStream";
import {
  deriveCurrentWorkSummary,
  formatClock,
  formatDeepFetchFreshness,
  mergeDeepFetchLedger,
  normalizeDeepFetchEvents,
  type DeepFetchLedger,
} from "@/deepfetchActivity";
import { proposalStreamState } from "@/proposalActivity";
import { RESEARCH_STYLES } from "@/researchStyle";
import { timeBudgetHours, timeBudgetLabel, validTimeBudget } from "@/timeBudget";
import { useSmoothFollowScroll } from "@/useSmoothFollowScroll";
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
  type WorkMaterialReceipt,
  type WorkMaterialSubmission,
  type WorkMaterialUpload,
} from "@/workMaterialApi";
import type { QuestCreationModalProps } from "@/app/types";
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
import { MetaTrace, TechnicalDetailsFold } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  CreationUnderstandingCard,
  FirstQuestionProgressCard,
  isMeaningfulField,
  QUESTION_5_FIELD_SPECS,
  ValidationHint,
  WorkMaterialReferencesList,
  type CreationUnderstandingView,
  type FirstQuestionProgressView,
  type ProgressStepStatus,
  type WorkMaterialReferenceItem,
} from "@/shared/CreationSharedParts";
import { ServerMaterialPickerModal } from "@/shared/ServerMaterialPickerModal";
import { SearchSourcesPanel } from "./SearchSourcesPanel";

const BOUNDARY_COMPLETION_MAX = 4_000;
const BOUNDARY_EXCLUSIONS_MAX = 8_000;
const BOUNDARY_SEPARATOR = "\n\n范围与排除：";
const BOUNDARY_RAW_MAX = BOUNDARY_COMPLETION_MAX + BOUNDARY_EXCLUSIONS_MAX;
const BOUNDARY_CANONICAL_MAX = BOUNDARY_RAW_MAX + BOUNDARY_SEPARATOR.length;

const BLANK_DRAFT: QuestDraft = {
  goal: "",
  completion_criteria: "",
  time_budget: "720h",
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

type SaveState = "opening" | "restored" | "unsaved" | "saving" | "saved" | "error";
type OperationKey =
  | "compute"
  | "acquisition"
  | "generating"
  | "reviewing"
  | "intent"
  | "confirming"
  | "cancelling"
  | "closing";
type InFlightMap = Record<OperationKey, boolean>;
type WriteConflict = "draft" | "proposal";
type DraftWriteBasis = { revision: number; hash: string; value: QuestDraft };
type ProposalWriteBasis = {
  draftRevision: number;
  draftHash: string;
  proposalRef: string | null;
  proposalHash: string | null;
};

const IDLE_IN_FLIGHT: InFlightMap = {
  compute: false,
  acquisition: false,
  generating: false,
  reviewing: false,
  intent: false,
  confirming: false,
  cancelling: false,
  closing: false,
};

function cloneDraft(value: QuestDraft): QuestDraft {
  return {
    ...value,
    research_style: value.research_style ?? "balanced",
    literature: {
      ...value.literature,
      institution_required: value.literature.institution_required ?? false,
      accepted_material_bindings: value.literature.accepted_material_bindings.map(
        (b) => ({ ...b }),
      ),
    },
  };
}

function mergeServerManagedDraft(
  local: QuestDraft,
  server: QuestDraft,
): QuestDraft {
  return {
    ...cloneDraft(local),
    material_manifest: server.material_manifest,
    resource_envelope_ref: server.resource_envelope_ref,
    resource_envelope_hash: server.resource_envelope_hash,
    literature: {
      ...local.literature,
      accepted_material_bindings:
        server.literature.accepted_material_bindings.map((b) => ({ ...b })),
    },
  };
}

function normalizeView(view: QuestCreationView): QuestCreationView {
  return {
    ...view,
    quest_draft: { ...view.quest_draft, value: cloneDraft(view.quest_draft.value) },
  };
}

function sameDraft(a: QuestDraft, b: QuestDraft): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function sameQuestion(
  a: QuestionContent | null,
  b: QuestionContent | null,
): boolean {
  if (a === null || b === null) return a === b;
  return JSON.stringify(a) === JSON.stringify(b);
}

function draftBasisOf(creation: QuestCreationView): DraftWriteBasis {
  return {
    revision: creation.quest_draft.revision,
    hash: creation.quest_draft.hash,
    value: cloneDraft(creation.quest_draft.value),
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

function boundaryText(draft: QuestDraft): string {
  const comp = draft.completion_criteria;
  const excl = draft.literature.scope_exclusions;
  if (!excl.trim()) return comp;
  return `${comp}${BOUNDARY_SEPARATOR}${excl}`;
}

function boundaryMaxLength(draft: QuestDraft): number {
  return draft.literature.scope_exclusions.trim()
    ? BOUNDARY_CANONICAL_MAX
    : BOUNDARY_RAW_MAX;
}

function applyBoundaryToDraft(draft: QuestDraft, raw: string): QuestDraft {
  const sepIdx = raw.indexOf(BOUNDARY_SEPARATOR);
  const rawComp =
    sepIdx >= 0 ? raw.slice(0, sepIdx) : raw.slice(0, BOUNDARY_COMPLETION_MAX);
  const rawExcl =
    sepIdx >= 0
      ? raw.slice(sepIdx + BOUNDARY_SEPARATOR.length)
      : raw.slice(BOUNDARY_COMPLETION_MAX);
  const completion = rawComp.slice(0, BOUNDARY_COMPLETION_MAX);
  const overflow = rawComp.slice(BOUNDARY_COMPLETION_MAX);
  const exclusions = `${overflow}${rawExcl}`.slice(0, BOUNDARY_EXCLUSIONS_MAX);
  return {
    ...draft,
    completion_criteria: completion,
    literature: { ...draft.literature, scope_exclusions: exclusions },
  };
}

function draftIsComplete(draft: QuestDraft): boolean {
  return (
    isMeaningfulField(draft.goal) &&
    isMeaningfulField(draft.completion_criteria) &&
    validTimeBudget(draft.time_budget) &&
    ["direct", "deepfetch"].includes(draft.route)
  );
}

function questionIsComplete(content: QuestionContent | null): boolean {
  return Boolean(
    content &&
      isMeaningfulField(content.title) &&
      isMeaningfulField(content.objective) &&
      isMeaningfulField(content.completion_criteria),
  );
}

function currentDeepFetch(creation: QuestCreationView) {
  const val = creation.deepfetch;
  return creation.route === "deepfetch" &&
    val?.basis_revision === creation.quest_draft.revision &&
    val.basis_hash === creation.quest_draft.hash
    ? val
    : null;
}

function currentProposalGeneration(creation: QuestCreationView) {
  const val = creation.proposal_generation;
  return val?.basis_revision === creation.quest_draft.revision &&
    val.basis_hash === creation.quest_draft.hash
    ? val
    : null;
}

function preparationRetryBlocked(deepfetch: QuestCreationView["deepfetch"]) {
  return (
    deepfetch?.status === "failed" &&
    !deepfetch.run &&
    deepfetch.preparation?.retry_permitted === false
  );
}

function confirmationIsCurrent(creation: QuestCreationView): boolean {
  const prop = creation.proposal;
  return Boolean(
    prop &&
      creation.creation_basis?.freshness !== "stale" &&
      prop.status === "current" &&
      prop.basis_revision === creation.quest_draft.revision &&
      prop.basis_hash === creation.quest_draft.hash,
  );
}

function creationIsLocked(creation: QuestCreationView): boolean {
  return [
    "dispatching",
    "partial",
    "recovering",
    "unavailable",
    "completed",
    "cancelled",
  ].includes(creation.status);
}

function acquisitionIsBusy(creation: QuestCreationView): boolean {
  return ["probing", "acquiring"].includes(
    creation.acquisition_session?.status ?? "",
  );
}

function proposalGenerationSettled(creation: QuestCreationView): boolean {
  const gen = currentProposalGeneration(creation);
  const df = currentDeepFetch(creation);
  if (df && ["failed", "cancelled"].includes(df.status)) return true;
  if (df && df.freshness === "stale" && df.status === "succeeded") return true;
  if (!gen) {
    const hist = creation.proposal_generation;
    return (
      !df &&
      Boolean(
        hist &&
          ["succeeded", "capability_unavailable", "failed"].includes(hist.status),
      )
    );
  }
  if (["capability_unavailable", "failed"].includes(gen.status)) return true;
  if (gen.status !== "succeeded") return false;
  if (creation.proposal?.status === "stale") return true;
  return confirmationIsCurrent(creation);
}

function literatureConfigChanged(a: QuestDraft, b: QuestDraft): boolean {
  return (
    a.literature.mode !== b.literature.mode ||
    Boolean(a.literature.institution_required) !==
      Boolean(b.literature.institution_required) ||
    a.literature.library_entry_url.trim() !==
      b.literature.library_entry_url.trim()
  );
}

function acquisitionStatusCopy(
  session: QuestCreationView["acquisition_session"],
  draft: QuestDraft,
  pending: boolean,
) {
  if (pending) {
    return {
      state: "stale",
      label: "设置待保存",
      detail: "保存后请重新检测全文获取。",
    };
  }
  if (!session) {
    return {
      state: "not-checked",
      label: "设置已保存，待检测",
      detail: "检测当前下载方式是否可用，不会启动研究。",
    };
  }
  if (session.mode !== draft.literature.mode || session.freshness !== "current") {
    return {
      state: "stale",
      label: "设置已更改，需重新检测",
      detail: "点击检测，确认当前全文获取方式。",
    };
  }
  if (session.status === "ready") {
    return {
      state: "ready",
      label:
        draft.literature.mode === "oa_only" ? "下载工具就绪" : "全文获取已就绪",
      detail:
        draft.literature.mode === "oa_only"
          ? "下载开放网页和 PDF，无需图书馆登录。"
          : "优先获取公开全文，需要时使用可选图书馆入口。",
    };
  }
  if (session.status === "waiting_user") {
    return {
      state: "waiting_user",
      label: "等待登录",
      detail: "请完成机构登录，再重新检测。",
    };
  }
  if (session.status === "probing") {
    return {
      state: "probing",
      label: "正在检测…",
      detail: "正在确认当前全文获取方式。",
    };
  }
  if (session.status === "acquiring") {
    return {
      state: "acquiring",
      label: "正在获取全文",
      detail: "正在处理已发现文献的全文下载。",
    };
  }
  if (session.status === "cancelled") {
    return {
      state: "cancelled",
      label: "检测已取消",
      detail: "需要时可重新检测全文获取。",
    };
  }
  return {
    state: "unavailable",
    label: "暂不可用",
    detail: "上次检测未完成，可重新检测。",
  };
}

function formatMemoryGib(mib: number): string {
  const gib = mib / 1024;
  return `${Number.isInteger(gib) ? gib.toFixed(0) : gib.toFixed(1)} GiB`;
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
    unavailable: "持久记录核对中",
    completed: "已完成",
    cancelled: "已取消",
  }[status];
}

function messageForCreationError(code: string): string {
  const map: Record<string, string> = {
    quest_draft_stale: "草稿已被更新；已停止当前写入，请载入最新版本后核对。",
    question_proposal_stale: "首问题依据已变化；旧草稿已保留，请重新生成或复核。",
    quest_basis_incomplete: "请先补齐研究目标与边界两项必填内容。",
    quest_boundary_too_long: "边界正文最多 12,000 字，请缩短后再保存。",
    resource_envelope_required: "请先检测本机计算卡并形成可用设备清单。",
    acquisition_session_required: "请先检测全文获取环境。",
    acquisition_session_not_ready: "全文获取环境尚未就绪，请按提示处理后重试。",
    institutional_entry_required: "请填写有效的图书馆或数据库入口链接。",
    institutional_login_required: "请完成机构登录后重新检测。",
    confirmation_preview_required: "确认预览尚未绑定当前草稿与首问题，请稍候再试。",
    codex_cli_unavailable: "起草服务当前不可用，请检查 Codex 账户或稍后重试。",
    proposal_drafter_unavailable: "起草服务当前不可用，当前草稿仍可继续编辑。",
    companion_session_busy: "当前创建工作仍在执行或排队，请结束后再输入 /new。",
    network_unavailable: "与后台服务连接暂时中断，请稍后重试；已保存草稿不会丢失。",
  };
  return map[code] ?? `操作未完成（${code}），已保存草稿与事实不会回滚。`;
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function adaptCreationBasisToView(
  basis: CreationResearchBasis,
): CreationUnderstandingView {
  const sourcesByKey = new Map(
    (basis.sources ?? []).map((s) => [s.material_key, s.relative_path]),
  );

  const roleLabel = (kind?: string) => {
    if (kind === "original_file") return "原件";
    if (kind === "work_file") return "处理结果";
    if (kind === "material_reference") return "资料入口";
    return "资料";
  };

  const custodyNote = (s: CreationResearchBasis["sources"][number]) => {
    if (s.intake_state === "failed") return "正式接纳失败，尚未完成保管。";
    if (s.intake_state === "pending") return "已选择保管，正式接纳尚未完成。";
    if (s.binding?.version_ref) {
      if (s.custody === "managed") return "已由系统保管选中的精确版本。";
      if (s.custody === "linked_local") return "已建立本地外链引用。";
      return "已接纳为正式资料。";
    }
    if (s.source?.kind === "work_file") return "未入库试跑结果。";
    return "原件保留在原路径，研究全流程只读可用。";
  };

  return {
    kind: basis.kind,
    freshness: basis.freshness,
    materials: (basis.understanding?.materials ?? []).map((m) => ({
      relativePath: sourcesByKey.get(m.material_key) ?? m.material_key,
      readStatus: m.read_status,
      summary: m.summary,
      unreadScope: m.unread_scope || undefined,
    })),
    keyFindings: (basis.understanding?.key_findings ?? []).map((f) => ({
      text: f.text,
      kind: f.kind,
      sources: (f.sources ?? []).map((c) => {
        const label = sourcesByKey.get(c.material_key) ?? c.material_key;
        return c.location?.trim() ? `${label} (${c.location.trim()})` : label;
      }),
    })),
    gapsAndConflicts: (basis.understanding?.gaps_and_conflicts ?? []).map((g) => ({
      text: g.text,
      sources: (g.sources ?? []).map((c) => {
        const label = sourcesByKey.get(c.material_key) ?? c.material_key;
        return c.location?.trim() ? `${label} (${c.location.trim()})` : label;
      }),
    })),
    sourcesCustody: (basis.sources ?? []).map((s) => ({
      relativePath: s.relative_path,
      roleLabel: roleLabel(s.source?.kind),
      readStatus: (s.coverage?.read_status ?? s.coverage?.kind ?? "unread") as
        | "read"
        | "partial"
        | "unread",
      custodyNote: custodyNote(s),
    })),
    corrections:
      basis.corrections?.map((c) => ({
        subject: c.subject,
        disposition: c.disposition,
        explanation: c.explanation,
        citations: (c.citations ?? []).map((cit) =>
          cit.locator ? `${cit.paper_id} · ${cit.locator}` : cit.paper_id,
        ),
      })) ?? undefined,
    searchAssessment: basis.search_assessment
      ? {
          assessment: basis.search_assessment.assessment,
          limitations: basis.search_assessment.limitations ?? [],
        }
      : undefined,
  };
}

function adaptWorkMaterials(
  receipts: readonly WorkMaterialReceipt[],
): WorkMaterialReferenceItem[] {
  const dedup = new Map<string, WorkMaterialReferenceItem>();
  for (const receipt of receipts) {
    for (const ref of receipt.references) {
      const displayName =
        ref.source.absolute_path.split(/[\\/]/).filter(Boolean).at(-1) ||
        ref.source.absolute_path;
      const readNote = ref.read_ranges.length
        ? ref.read_ranges
            .slice(0, 3)
            .map(
              (r) =>
                `${r.path || displayName}（${r.offset}..${r.offset + r.bytes} B）`,
            )
            .join("；")
        : undefined;
      dedup.set(ref.reference_ref, {
        referenceRef: ref.reference_ref,
        kind: ref.source.kind === "directory" ? "directory" : "file",
        displayName,
        absolutePath: ref.source.absolute_path,
        description: ref.source.description || ref.description || "",
        readState: ref.read_state === "read" ? "read" : "saved",
        hiddenFromResearch: ref.visible_to_agents === false,
        hostLabel: `${ref.source.server.hostname} (${ref.source.server.platform})`,
        readRangesNote: readNote,
      });
    }
  }
  return [...dedup.values()];
}

export function QuestCreationModal({
  open,
  mode,
  data,
  stillMotion,
  onOpenChange,
  onOpenSettings,
  onCreated,
  onToast,
}: QuestCreationModalProps) {
  const snapshotCurrent = data.snapshot?.quest_creation.current ?? null;
  const [creation, setCreation] = React.useState<QuestCreationView | null>(null);
  const creationRef = React.useRef<QuestCreationView | null>(null);
  const [draft, setDraft] = React.useState<QuestDraft>(() => cloneDraft(BLANK_DRAFT));
  const draftRef = React.useRef<QuestDraft>(draft);
  const draftDirtyRef = React.useRef(false);
  const draftWriteBasisRef = React.useRef<DraftWriteBasis | null>(null);

  const [proposal, setProposal] = React.useState<QuestionContent | null>(null);
  const proposalRef = React.useRef<QuestionContent | null>(null);
  const proposalDirtyRef = React.useRef(false);
  const proposalWriteBasisRef = React.useRef<ProposalWriteBasis | null>(null);
  const [proposalDirty, setProposalDirty] = React.useState(false);

  const [draftSaveState, setDraftSaveState] = React.useState<SaveState>("opening");
  const [proposalSaveState, setProposalSaveState] = React.useState<SaveState>("opening");
  const [hasEditedDraft, setHasEditedDraft] = React.useState(false);
  const [writeConflict, setWriteConflict] = React.useState<WriteConflict | null>(null);
  const writeConflictRef = React.useRef<WriteConflict | null>(null);
  const [inFlight, setInFlight] = React.useState<InFlightMap>(IDLE_IN_FLIGHT);
  const [error, setError] = React.useState<{ code: string; message: string } | null>(null);
  const [searchSelectionDirty, setSearchSelectionDirty] = React.useState(false);

  // Materials local staging (ServerMaterialPickerModal + local uploads)
  const [pickerOpen, setPickerOpen] = React.useState(false);
  const [stagedSelection, setStagedSelection] =
    React.useState<ServerMaterialSelection | null>(null);
  const [stagedUploads, setStagedUploads] = React.useState<WorkMaterialUpload[]>([]);
  const [pendingMaterialCmd, setPendingMaterialCmd] =
    React.useState<PendingMaterialCommand | null>(null);
  const [materialBusy, setMaterialBusy] = React.useState(false);
  const [materialError, setMaterialError] = React.useState<string | null>(null);
  const [togglingMaterialRef, setTogglingMaterialRef] = React.useState<string | null>(
    null,
  );
  const [localReceipts, setLocalReceipts] = React.useState<WorkMaterialReceipt[]>([]);

  // Intent Drafting Session state
  const [intentText, setIntentText] = React.useState("");
  const [intentSwitching, setIntentSwitching] = React.useState(false);
  const intentSendingRef = React.useRef(false);
  const [pendingIntentMsg, setPendingIntentMsg] = React.useState<string | null>(null);

  // Time budget helper state
  const [rememberedHours, setRememberedHours] = React.useState("720");

  // Progress stream phase observation
  const [observedPhase, setObservedPhase] = React.useState<
    "understanding" | "drafting" | null
  >(null);

  const mountedRef = React.useRef(true);
  const closingRef = React.useRef(false);
  const completedNotifiedRef = React.useRef<string | null>(null);
  const autoProbedRef = React.useRef<string | null>(null);
  const draftTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const proposalTimerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const draftSavePromiseRef = React.useRef<Promise<boolean> | null>(null);
  const proposalSavePromiseRef = React.useRef<Promise<boolean> | null>(null);
  const searchSourcesContainerRef = React.useRef<HTMLDivElement>(null);

  const setOp = React.useCallback((key: OperationKey, active: boolean) => {
    if (!mountedRef.current) return;
    setInFlight((prev) => ({ ...prev, [key]: active }));
  }, []);

  const applyView = React.useCallback(
    (
      received: QuestCreationView,
      opts: {
        syncDraft?: boolean;
        syncProposal?: boolean;
        adoptDirtyDraftBasis?: boolean;
        adoptDirtyProposalBasis?: boolean;
        notify?: boolean;
      } = {},
    ): boolean => {
      const next = normalizeView(received);
      const prev = creationRef.current;
      if (prev && prev.initialization_id !== next.initialization_id) return false;
      if (prev && next.quest_draft.revision < prev.quest_draft.revision) {
        return false;
      }
      creationRef.current = next;
      setCreation(next);

      if (opts.adoptDirtyDraftBasis && proposalWriteBasisRef.current) {
        proposalWriteBasisRef.current = {
          ...proposalWriteBasisRef.current,
          draftRevision: next.quest_draft.revision,
          draftHash: next.quest_draft.hash,
        };
      }

      if (opts.adoptDirtyDraftBasis && draftDirtyRef.current) {
        const nextDraft = cloneDraft(next.quest_draft.value);
        const mergedDraft = mergeServerManagedDraft(draftRef.current, nextDraft);
        const stillDirty = !sameDraft(mergedDraft, nextDraft);
        draftRef.current = mergedDraft;
        draftDirtyRef.current = stillDirty;
        draftWriteBasisRef.current = stillDirty ? draftBasisOf(next) : null;
        setDraft(mergedDraft);
        if (!stillDirty) setDraftSaveState("saved");
      } else if (opts.syncDraft) {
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

      if (opts.adoptDirtyProposalBasis && proposalDirtyRef.current) {
        const nextProp = next.proposal ? { ...next.proposal.content } : null;
        const stillDirty = !sameQuestion(proposalRef.current, nextProp);
        proposalDirtyRef.current = stillDirty;
        proposalWriteBasisRef.current = stillDirty ? proposalBasisOf(next) : null;
        if (!stillDirty) {
          proposalRef.current = nextProp;
          setProposal(nextProp);
          setProposalDirty(false);
          setProposalSaveState(nextProp ? "saved" : "opening");
        }
      } else if (opts.syncProposal) {
        const nextProp = next.proposal ? { ...next.proposal.content } : null;
        if (!proposalDirtyRef.current || sameQuestion(proposalRef.current, nextProp)) {
          proposalRef.current = nextProp;
          proposalDirtyRef.current = false;
          proposalWriteBasisRef.current = null;
          setProposal(nextProp);
          setProposalDirty(false);
          setProposalSaveState(nextProp ? "saved" : "opening");
        }
      }
      if (opts.notify !== false) {
        void data.reloadSnapshot();
      }
      return true;
    },
    [data],
  );

  const showError = React.useCallback((caught: unknown) => {
    const code = caught instanceof ProductError ? caught.code : "unknown_error";
    setError({ code, message: messageForCreationError(code) });
  }, []);

  // Open / initialize Quest Creation session whenever modal opens
  React.useEffect(() => {
    mountedRef.current = true;
    if (!open) return;

    let active = true;
    closingRef.current = false;
    creationRef.current = null;
    setCreation(null);
    draftDirtyRef.current = false;
    draftWriteBasisRef.current = null;
    proposalDirtyRef.current = false;
    proposalWriteBasisRef.current = null;
    writeConflictRef.current = null;
    setWriteConflict(null);
    setProposalDirty(false);
    setError(null);
    setDraftSaveState("opening");
    setProposalSaveState("opening");
    setStagedSelection(null);
    setStagedUploads([]);
    setLocalReceipts([]);
    setMaterialError(null);
    setObservedPhase(null);
    completedNotifiedRef.current = null;

    const shouldResume =
      mode === "current" &&
      snapshotCurrent &&
      !["completed", "cancelled"].includes(snapshotCurrent.status);

    const openPromise = shouldResume
      ? fetchQuestCreation(snapshotCurrent.initialization_id)
      : createQuest();

    void openPromise
      .then((received) => {
        if (!active) return;
        const normalized = normalizeView(received);
        creationRef.current = normalized;
        setCreation(normalized);

        const initialDraft =
          !shouldResume && normalized.quest_draft.value.time_budget === "open"
            ? { ...normalized.quest_draft.value, time_budget: "720h" }
            : normalized.quest_draft.value;
        const cloned = cloneDraft(initialDraft);
        draftRef.current = cloned;
        draftDirtyRef.current = !sameDraft(normalized.quest_draft.value, cloned);
        draftWriteBasisRef.current = draftDirtyRef.current
          ? draftBasisOf(normalized)
          : null;
        setDraft(cloned);
        const h = timeBudgetHours(cloned.time_budget);
        if (h) setRememberedHours(h);
        setDraftSaveState(draftDirtyRef.current ? "unsaved" : "restored");

        const prop = normalized.proposal ? { ...normalized.proposal.content } : null;
        proposalRef.current = prop;
        setProposal(prop);
        setProposalSaveState(prop ? "restored" : "opening");

        // Auto-probe host compute on fresh initialization without envelope
        if (
          !creationIsLocked(normalized) &&
          !normalized.resource_envelope &&
          !normalized.compute &&
          autoProbedRef.current !== normalized.initialization_id
        ) {
          autoProbedRef.current = normalized.initialization_id;
          void observeHostCompute(normalized, [])
            .then((probed) => {
              if (!active) return null;
              applyView(probed, {
                syncDraft: true,
                syncProposal: !proposalDirtyRef.current,
                adoptDirtyDraftBasis: true,
              });
              if (
                probed.compute?.status === "ready" &&
                probed.compute.devices.length > 0 &&
                !probed.resource_envelope
              ) {
                return observeHostCompute(
                  probed,
                  probed.compute.devices.map((d) => d.uuid),
                );
              }
              return null;
            })
            .then((selected) => {
              if (active && selected) {
                applyView(selected, {
                  syncDraft: true,
                  syncProposal: !proposalDirtyRef.current,
                  adoptDirtyDraftBasis: true,
                });
              }
            })
            .catch(() => undefined);
        }
      })
      .catch((caught) => {
        if (!active) return;
        setDraftSaveState("error");
        showError(caught);
      });

    return () => {
      active = false;
      mountedRef.current = false;
      if (draftTimerRef.current) clearTimeout(draftTimerRef.current);
      if (proposalTimerRef.current) clearTimeout(proposalTimerRef.current);
    };
  }, [open, mode]); // eslint-disable-line react-hooks/exhaustive-deps

  // Hydrate pending work material command for this initialization
  React.useEffect(() => {
    if (!open || !creation) return;
    let active = true;
    const scope = `creation:${creation.initialization_id}`;
    void pendingMaterialCommand(scope)
      .then((cmd) => {
        if (active) setPendingMaterialCmd(cmd);
      })
      .catch((caught) => {
        if (active) setMaterialError(workMaterialErrorMessage(caught));
      });
    return () => {
      active = false;
    };
  }, [open, creation?.initialization_id]);

  // Sync incoming snapshot updates for same initialization
  React.useEffect(() => {
    if (!open || !snapshotCurrent || !creationRef.current) return;
    if (snapshotCurrent.initialization_id !== creationRef.current.initialization_id) {
      return;
    }
    applyView(snapshotCurrent, {
      syncDraft: true,
      syncProposal: true,
      notify: false,
    });
  }, [open, snapshotCurrent, applyView]);

  // Notify parent when quest initialization reaches completed
  React.useEffect(() => {
    if (
      !open ||
      !creation ||
      creation.status !== "completed" ||
      completedNotifiedRef.current === creation.initialization_id
    ) {
      return;
    }
    completedNotifiedRef.current = creation.initialization_id;
    onToast("Quest 与第一个研究问题已正式创建并启动！", "committed");
    onCreated();
  }, [open, creation, onCreated, onToast]);

  // Poll while proposal_generating / dispatching / recovering / pending intent turn
  React.useEffect(() => {
    if (!open || !creation) return;
    const isBusy =
      creation.status === "proposal_generating" ||
      creation.status === "dispatching" ||
      creation.status === "recovering" ||
      creation.status === "partial" ||
      Boolean(
        creation.intent_session?.turns.some((t) =>
          ["queued", "running"].includes(t.assistant_status),
        ),
      );
    if (!isBusy) return;
    let active = true;
    const timer = window.setInterval(() => {
      void fetchQuestCreation(creation.initialization_id)
        .then((latest) => {
          if (!active || !mountedRef.current) return;
          applyView(latest, {
            syncDraft: true,
            syncProposal: Boolean(latest.proposal),
            notify: false,
          });
        })
        .catch(() => undefined);
    }, 1_000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [open, creation, applyView]);

  const persistDraft = React.useCallback(async function persist(): Promise<boolean> {
    if (!validTimeBudget(draftRef.current.time_budget)) return false;
    if (writeConflictRef.current) return false;
    if (draftSavePromiseRef.current) {
      const prevOk = await draftSavePromiseRef.current;
      if (!prevOk || writeConflictRef.current) return false;
      const latest = creationRef.current;
      if (
        mountedRef.current &&
        latest &&
        !creationIsLocked(latest) &&
        !sameDraft(latest.quest_draft.value, draftRef.current)
      ) {
        return persist();
      }
      return true;
    }
    const basis = creationRef.current;
    if (!basis || creationIsLocked(basis)) return true;
    if (draftTimerRef.current) {
      clearTimeout(draftTimerRef.current);
      draftTimerRef.current = null;
    }
    const captured = cloneDraft(draftRef.current);
    if (sameDraft(basis.quest_draft.value, captured)) {
      draftDirtyRef.current = false;
      draftWriteBasisRef.current = null;
      setDraftSaveState(hasEditedDraft ? "saved" : "restored");
      return true;
    }
    const expected = draftWriteBasisRef.current ?? draftBasisOf(basis);
    setDraftSaveState("saving");
    setError(null);

    const task = (async (): Promise<boolean> => {
      try {
        const saved = await reviseQuestDraft(basis, captured, expected);
        if (!mountedRef.current) return true;
        const unchanged = sameDraft(draftRef.current, captured);
        if (unchanged) {
          draftDirtyRef.current = false;
          draftWriteBasisRef.current = null;
        }
        const accepted = applyView(saved, {
          syncDraft: unchanged,
          syncProposal: !proposalDirtyRef.current,
          adoptDirtyDraftBasis: true,
        });
        if (!accepted) {
          if (unchanged) {
            const latest = creationRef.current;
            if (latest) {
              applyView(latest, {
                syncDraft: true,
                syncProposal: !proposalDirtyRef.current,
                notify: false,
              });
            }
          } else {
            draftDirtyRef.current = true;
            draftWriteBasisRef.current = draftBasisOf(saved);
            if (proposalWriteBasisRef.current) {
              proposalWriteBasisRef.current = {
                ...proposalWriteBasisRef.current,
                draftRevision: saved.quest_draft.revision,
                draftHash: saved.quest_draft.hash,
              };
            }
          }
        }
        setDraftSaveState(draftDirtyRef.current ? "unsaved" : "saved");
        return true;
      } catch (caught) {
        if (mountedRef.current) {
          if (caught instanceof ProductError && caught.code === "quest_draft_stale") {
            writeConflictRef.current = "draft";
            setWriteConflict("draft");
          }
          setDraftSaveState("error");
          showError(caught);
        }
        return false;
      }
    })();

    draftSavePromiseRef.current = task;
    let ok = false;
    try {
      ok = await task;
    } finally {
      if (draftSavePromiseRef.current === task) draftSavePromiseRef.current = null;
    }
    if (!ok) return false;
    if (
      mountedRef.current &&
      !writeConflictRef.current &&
      creationRef.current &&
      !creationIsLocked(creationRef.current) &&
      !sameDraft(creationRef.current.quest_draft.value, draftRef.current)
    ) {
      return persist();
    }
    return true;
  }, [applyView, hasEditedDraft, showError]);

  const persistProposal = React.useCallback(async function persistQuestion(): Promise<boolean> {
    if (writeConflictRef.current) return false;
    if (proposalSavePromiseRef.current) {
      const prevOk = await proposalSavePromiseRef.current;
      if (!prevOk || writeConflictRef.current) return false;
      const latest = creationRef.current;
      const latestServerProp = latest?.proposal?.content ?? null;
      if (
        mountedRef.current &&
        latest?.proposal &&
        !creationIsLocked(latest) &&
        proposalRef.current &&
        (proposalDirtyRef.current ||
          !sameQuestion(latestServerProp, proposalRef.current))
      ) {
        return persistQuestion();
      }
      return true;
    }
    const draftOk = await persistDraft();
    if (!draftOk) return false;
    const savedBasis = creationRef.current;
    const content = proposalRef.current;
    if (!savedBasis || creationIsLocked(savedBasis)) return true;
    if (!savedBasis.proposal || !content) return true;
    if (
      !proposalDirtyRef.current &&
      sameQuestion(savedBasis.proposal.content, content)
    ) {
      return true;
    }
    if (proposalTimerRef.current) {
      clearTimeout(proposalTimerRef.current);
      proposalTimerRef.current = null;
    }
    if (
      savedBasis.proposal.status !== "stale" &&
      sameQuestion(savedBasis.proposal.content, content)
    ) {
      proposalDirtyRef.current = false;
      proposalWriteBasisRef.current = null;
      setProposalDirty(false);
      setProposalSaveState("saved");
      return true;
    }
    const captured = { ...content };
    const expected = proposalWriteBasisRef.current ?? proposalBasisOf(savedBasis);
    setProposalSaveState("saving");
    setError(null);

    const task = (async (): Promise<boolean> => {
      try {
        const next = await saveQuestionProposal(
          savedBasis,
          captured,
          savedBasis.proposal?.status === "stale",
          expected,
        );
        if (!mountedRef.current) return true;
        const unchanged = sameQuestion(proposalRef.current, captured);
        if (unchanged) {
          proposalDirtyRef.current = false;
          proposalWriteBasisRef.current = null;
        }
        const accepted = applyView(next, {
          syncProposal: unchanged,
          adoptDirtyProposalBasis: true,
        });
        if (!accepted) {
          if (unchanged) {
            setProposalDirty(false);
            const latest = creationRef.current;
            if (latest) {
              applyView(latest, { syncProposal: true, notify: false });
            }
          } else {
            proposalDirtyRef.current = true;
            proposalWriteBasisRef.current = proposalBasisOf(next);
          }
        }
        if (!proposalDirtyRef.current) {
          setProposalDirty(false);
          setProposalSaveState("saved");
        } else {
          setProposalSaveState("unsaved");
        }
        return true;
      } catch (caught) {
        if (mountedRef.current) {
          if (
            caught instanceof ProductError &&
            (caught.code === "question_proposal_stale" ||
              caught.code === "quest_draft_stale")
          ) {
            writeConflictRef.current =
              caught.code === "quest_draft_stale" ? "draft" : "proposal";
            setWriteConflict(writeConflictRef.current);
          }
          setProposalSaveState("error");
          showError(caught);
        }
        return false;
      }
    })();

    proposalSavePromiseRef.current = task;
    let ok = false;
    try {
      ok = await task;
    } finally {
      if (proposalSavePromiseRef.current === task) {
        proposalSavePromiseRef.current = null;
      }
    }
    if (!ok) return false;
    if (
      mountedRef.current &&
      !writeConflictRef.current &&
      creationRef.current?.proposal &&
      !creationIsLocked(creationRef.current) &&
      proposalRef.current &&
      (proposalDirtyRef.current ||
        !sameQuestion(creationRef.current.proposal.content, proposalRef.current))
    ) {
      return persistQuestion();
    }
    return true;
  }, [applyView, persistDraft, showError]);

  // Debounced autosave for draft
  React.useEffect(() => {
    if (!open || !creation || creationIsLocked(creation)) return;
    if (sameDraft(creation.quest_draft.value, draft)) return;
    if (draftTimerRef.current) clearTimeout(draftTimerRef.current);
    draftTimerRef.current = setTimeout(() => {
      draftTimerRef.current = null;
      void persistDraft();
    }, 450);
    return () => {
      if (draftTimerRef.current) clearTimeout(draftTimerRef.current);
    };
  }, [open, creation, draft, persistDraft]);

  // Debounced autosave for proposal
  React.useEffect(() => {
    if (!open || !proposalDirty || !creation?.proposal || creationIsLocked(creation)) {
      return;
    }
    if (proposalTimerRef.current) clearTimeout(proposalTimerRef.current);
    proposalTimerRef.current = setTimeout(() => {
      proposalTimerRef.current = null;
      void persistProposal();
    }, 500);
    return () => {
      if (proposalTimerRef.current) clearTimeout(proposalTimerRef.current);
    };
  }, [open, creation, proposal, proposalDirty, persistProposal]);

  const updateDraft = (next: QuestDraft) => {
    if (!draftDirtyRef.current && creationRef.current) {
      draftWriteBasisRef.current = draftBasisOf(creationRef.current);
    }
    draftRef.current = next;
    draftDirtyRef.current = true;
    setDraft(next);
    setHasEditedDraft(true);
    setDraftSaveState("unsaved");
    if (!writeConflictRef.current) setError(null);
  };

  const updateProposalField = (key: keyof QuestionContent, value: string) => {
    const curr = proposalRef.current;
    if (!curr) return;
    const next = { ...curr, [key]: value };
    if (!proposalDirtyRef.current && creationRef.current) {
      proposalWriteBasisRef.current = proposalBasisOf(creationRef.current);
    }
    proposalRef.current = next;
    proposalDirtyRef.current = true;
    setProposal(next);
    setProposalDirty(true);
    setProposalSaveState("unsaved");
    if (!writeConflictRef.current) setError(null);
  };

  const reloadLatest = async () => {
    const basis = creationRef.current;
    if (!basis) return;
    setOp("reviewing", true);
    try {
      const latest = normalizeView(await fetchQuestCreation(basis.initialization_id));
      creationRef.current = latest;
      setCreation(latest);
      const nextDraft = cloneDraft(latest.quest_draft.value);
      draftRef.current = nextDraft;
      draftDirtyRef.current = false;
      draftWriteBasisRef.current = null;
      setDraft(nextDraft);
      setHasEditedDraft(false);
      setDraftSaveState("restored");

      const nextProp = latest.proposal ? { ...latest.proposal.content } : null;
      proposalRef.current = nextProp;
      proposalDirtyRef.current = false;
      proposalWriteBasisRef.current = null;
      writeConflictRef.current = null;
      setWriteConflict(null);
      setProposal(nextProp);
      setProposalDirty(false);
      setProposalSaveState(nextProp ? "restored" : "opening");
      setError(null);
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("reviewing", false);
    }
  };

  const handleDetectCompute = async (selectedUuids?: string[]) => {
    setOp("compute", true);
    setError(null);
    try {
      const ok = await persistDraft();
      const basis = creationRef.current;
      if (!ok || !basis) return;
      const targetUuids =
        selectedUuids ?? basis.resource_envelope?.selected_device_uuids ?? [];
      const next = await observeHostCompute(basis, targetUuids);
      applyView(next, {
        syncDraft: true,
        syncProposal: !proposalDirtyRef.current,
        adoptDirtyDraftBasis: true,
      });
      onToast(
        next.compute?.status === "ready"
          ? `检测到 ${next.compute.devices.length} 张本机计算卡。`
          : "计算设备检测完成。",
        "neutral",
      );
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("compute", false);
    }
  };

  const settleAcquisition = async (
    basis: QuestCreationView,
  ): Promise<QuestCreationView> => {
    const deadline = Date.now() + 120_000;
    let next = basis;
    let joined = false;
    while (mountedRef.current && Date.now() < deadline) {
      if (creationIsLocked(next)) {
        throw new ProductError("quest_initialization_unavailable");
      }
      if (acquisitionIsBusy(next)) {
        await delay(500);
        next = normalizeView(await fetchQuestCreation(next.initialization_id));
        applyView(next, { notify: false });
        joined = true;
        continue;
      }
      if (
        next.acquisition_session?.status === "cancelled" ||
        (joined && next.acquisition_session?.freshness === "current")
      ) {
        return next;
      }
      next = await prepareAcquisitionSession(next);
      if (!acquisitionIsBusy(next)) return next;
      joined = true;
    }
    throw new ProductError("quest_initialization_poll_timeout");
  };

  const handleDetectAcquisition = async () => {
    setOp("acquisition", true);
    setError(null);
    try {
      const ok = await persistDraft();
      const basis = creationRef.current;
      if (!ok || !basis) return;
      const next = await settleAcquisition(basis);
      applyView(next, {
        syncDraft: true,
        syncProposal: !proposalDirtyRef.current,
        adoptDirtyDraftBasis: true,
      });
      if (next.acquisition_session && next.acquisition_session.status !== "ready") {
        showError(
          new ProductError(
            next.acquisition_session.reason?.code ?? "acquisition_session_not_ready",
          ),
        );
      } else {
        onToast("全文获取环境检测就绪。", "committed");
      }
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("acquisition", false);
    }
  };

  const handleSaveStagedMaterials = async () => {
    const basis = creationRef.current;
    if (!basis || materialBusy || (!stagedSelection && stagedUploads.length === 0)) {
      return;
    }
    setMaterialBusy(true);
    setMaterialError(null);
    try {
      const receiverPath = `/api/v1/quest-initializations/${encodeURIComponent(basis.initialization_id)}/material-receiver`;
      const exactReceiver = await fetchMaterialReceiver(receiverPath);
      const submission: WorkMaterialSubmission = {
        receiver: exactReceiver,
        selections: stagedSelection ? [stagedSelection] : [],
        ...(stagedUploads.length > 0 ? { uploads: stagedUploads } : {}),
        description:
          stagedSelection?.description ||
          stagedUploads.map((u) => u.relative_path).join(", ") ||
          "",
      };
      const scope = `creation:${basis.initialization_id}`;
      const path = `/api/v1/quest-initializations/${encodeURIComponent(basis.initialization_id)}/material-references`;
      const cmd = await stageMaterialCommand(scope, path, submission);
      setPendingMaterialCmd(cmd);
      const res = await deliverMaterialCommand(cmd);
      setPendingMaterialCmd(null);
      setStagedSelection(null);
      setStagedUploads([]);
      if (Array.isArray(res.work_materials)) {
        setLocalReceipts(res.work_materials as WorkMaterialReceipt[]);
      }
      const latest = await fetchQuestCreation(basis.initialization_id);
      applyView(latest, {
        syncDraft: true,
        syncProposal: !proposalDirtyRef.current,
        adoptDirtyDraftBasis: true,
      });
      onToast("研究材料已关联到创建草稿。", "committed");
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    } finally {
      setMaterialBusy(false);
    }
  };

  const handleRetryPendingMaterial = async () => {
    if (!pendingMaterialCmd || !creationRef.current || materialBusy) return;
    setMaterialBusy(true);
    setMaterialError(null);
    try {
      const res = await deliverMaterialCommand(pendingMaterialCmd);
      setPendingMaterialCmd(null);
      if (Array.isArray(res.work_materials)) {
        setLocalReceipts(res.work_materials as WorkMaterialReceipt[]);
      }
      const latest = await fetchQuestCreation(creationRef.current.initialization_id);
      applyView(latest, { syncDraft: true, syncProposal: !proposalDirtyRef.current });
      onToast("封存材料引用已成功保存。", "committed");
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    } finally {
      setMaterialBusy(false);
    }
  };

  const handleDiscardPendingMaterial = async () => {
    if (!creationRef.current) return;
    try {
      await discardMaterialCommand(`creation:${creationRef.current.initialization_id}`);
      setPendingMaterialCmd(null);
      setMaterialError(null);
    } catch (caught) {
      setMaterialError(workMaterialErrorMessage(caught));
    }
  };

  const handleGenerateProposal = async () => {
    if (searchSelectionDirty) {
      searchSourcesContainerRef.current?.scrollIntoView({ block: "center" });
      onToast("请先保存或撤销补充搜索源的修改，再生成第一问。", "caution");
      return;
    }
    setOp("generating", true);
    setError(null);
    try {
      const ok = await persistProposal();
      let basis = creationRef.current;
      if (!ok || !basis) return;
      if (!draftIsComplete(draftRef.current)) {
        showError(new ProductError("quest_basis_incomplete"));
        return;
      }
      if (basis.resource_envelope?.status !== "current") {
        showError(new ProductError("resource_envelope_required"));
        return;
      }
      if (
        draftRef.current.route === "deepfetch" &&
        (!basis.acquisition_session ||
          basis.acquisition_session.freshness !== "current" ||
          basis.acquisition_session.status !== "ready")
      ) {
        basis = await settleAcquisition(basis);
        applyView(basis, {
          syncDraft: true,
          syncProposal: !proposalDirtyRef.current,
          adoptDirtyDraftBasis: true,
        });
        if (
          basis.acquisition_session?.status !== "ready" ||
          basis.acquisition_session.freshness !== "current"
        ) {
          showError(
            new ProductError(
              basis.acquisition_session?.reason?.code ??
                "acquisition_session_not_ready",
            ),
          );
          return;
        }
      }
      const queued = await generateQuestionProposal(basis);
      applyView(queued);
      // Poll until settled
      while (mountedRef.current) {
        const latest = normalizeView(await fetchQuestCreation(queued.initialization_id));
        applyView(latest, {
          syncDraft: true,
          syncProposal: Boolean(latest.proposal),
          notify: false,
        });
        if (proposalGenerationSettled(latest)) {
          applyView(latest, {
            syncDraft: true,
            syncProposal: Boolean(latest.proposal),
            notify: true,
          });
          if (latest.proposal) {
            onToast("第一个研究问题已起草，确认前可自由编辑。", "committed");
          }
          break;
        }
        await delay(600);
      }
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("generating", false);
    }
  };

  const handleSendIntent = async () => {
    const cleaned = intentText.trim();
    const basis = creationRef.current;
    if (!cleaned || !basis || intentSendingRef.current || creationIsLocked(basis)) {
      return;
    }
    if (cleaned === "/new") {
      intentSendingRef.current = true;
      setIntentSwitching(true);
      setOp("intent", true);
      setError(null);
      try {
        const next = await startNewIntentSession(basis.initialization_id);
        applyView(next);
        setIntentText("");
        onToast("已开启创建助手新会话，左侧草稿与材料完整保留。", "neutral");
      } catch (caught) {
        showError(caught);
      } finally {
        intentSendingRef.current = false;
        setIntentSwitching(false);
        setOp("intent", false);
      }
      return;
    }
    intentSendingRef.current = true;
    setOp("intent", true);
    setPendingIntentMsg(cleaned);
    setIntentText("");
    setError(null);
    let accepted = false;
    try {
      const ok = await persistDraft();
      const saved = creationRef.current;
      if (!ok || !saved) return;
      const queued = await sendIntentMessage(saved, cleaned);
      accepted = true;
      applyView(queued);
    } catch (caught) {
      showError(caught);
    } finally {
      intentSendingRef.current = false;
      setPendingIntentMsg(null);
      if (!accepted) setIntentText((curr) => curr || cleaned);
      setOp("intent", false);
    }
  };

  const handleConfirmQuest = async () => {
    if (searchSelectionDirty) {
      searchSourcesContainerRef.current?.scrollIntoView({ block: "center" });
      onToast("请先保存补充搜索源的修改，再确认创建。", "caution");
      return;
    }
    setOp("confirming", true);
    setError(null);
    try {
      const draftOk = await persistDraft();
      if (!draftOk) return;
      const proposalOk = await persistProposal();
      if (!proposalOk) return;
      const exact = creationRef.current;
      if (!exact || !confirmationIsCurrent(exact)) {
        showError(new ProductError("confirmation_preview_required"));
        return;
      }
      const dispatching = await confirmQuest(exact);
      applyView(dispatching);
      onToast("已提交正式创建请求，系统正在建立 Quest 与首轮研究…", "committed");
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("confirming", false);
    }
  };

  const handleCancelQuest = async () => {
    const basis = creationRef.current;
    if (!basis || creationIsLocked(basis)) return;
    setOp("cancelling", true);
    setError(null);
    try {
      const next = await cancelQuest(basis);
      applyView(next);
      onToast("已放弃此次创建草稿。", "neutral");
      onOpenChange(false);
    } catch (caught) {
      showError(caught);
    } finally {
      setOp("cancelling", false);
    }
  };

  const handleClosePreservingDraft = async () => {
    if (closingRef.current || inFlight.closing) return;
    if (!creationRef.current || writeConflictRef.current) {
      onOpenChange(false);
      return;
    }
    if (draftTimerRef.current) {
      clearTimeout(draftTimerRef.current);
      draftTimerRef.current = null;
    }
    if (proposalTimerRef.current) {
      clearTimeout(proposalTimerRef.current);
      proposalTimerRef.current = null;
    }
    closingRef.current = true;
    setOp("closing", true);
    try {
      const draftOk = await persistDraft();
      const proposalOk = draftOk ? await persistProposal() : false;
      if (draftOk && proposalOk) {
        onOpenChange(false);
      }
    } finally {
      closingRef.current = false;
      setOp("closing", false);
    }
  };

  const terminal = creation ? creationIsLocked(creation) : false;
  const generation = creation ? currentProposalGeneration(creation) : null;
  const deepfetch = creation ? currentDeepFetch(creation) : null;
  const proposalGenerationActive = Boolean(
    creation?.status === "proposal_generating" ||
      (generation && ["queued", "running"].includes(generation.status)),
  );
  const draftLocked =
    terminal ||
    inFlight.acquisition ||
    inFlight.reviewing ||
    inFlight.confirming ||
    inFlight.cancelling ||
    inFlight.closing;
  const proposalLocked = draftLocked || proposalGenerationActive || inFlight.generating;
  const anyActive = Object.values(inFlight).some(Boolean);

  const selectedDevices = new Set(
    creation?.resource_envelope?.selected_device_uuids ?? [],
  );
  const resourceEnvelopeCurrent = creation?.resource_envelope?.status === "current";
  const draftComplete = draftIsComplete(draft);
  const proposalComplete = questionIsComplete(proposal);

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
      !anyActive &&
      !materialBusy &&
      !pendingMaterialCmd &&
      !proposalGenerationActive &&
      !terminal,
  );

  const acquisitionConfigPending = Boolean(
    creation && literatureConfigChanged(creation.quest_draft.value, draft),
  );
  const acquisitionCopy = creation
    ? acquisitionStatusCopy(
        creation.acquisition_session,
        draft,
        acquisitionConfigPending,
      )
    : { state: "not-checked", label: "正在读取设置…", detail: "" };

  const currentStageIdx =
    creation?.status === "completed" ||
    (creation && confirmationIsCurrent(creation) && !proposalDirty)
      ? 3
      : creation?.proposal || proposalGenerationActive
        ? 2
        : 1;

  const workMaterialItems = React.useMemo(
    () =>
      adaptWorkMaterials([...localReceipts, ...(creation?.work_materials ?? [])]),
    [localReceipts, creation?.work_materials],
  );

  const understandingView = React.useMemo(
    () =>
      creation?.creation_basis
        ? adaptCreationBasisToView(creation.creation_basis)
        : null,
    [creation?.creation_basis],
  );

  const timeBudgetOpen = draft.time_budget === "open";
  const timeBudgetHoursStr = timeBudgetOpen ? "" : timeBudgetHours(draft.time_budget);
  const timeBudgetOk = validTimeBudget(draft.time_budget);
  const selectedStyleMeta =
    RESEARCH_STYLES.find((s) => s.value === draft.research_style) ??
    RESEARCH_STYLES[1];

  const footerNote = !creation
    ? "正在准备研究草稿…"
    : creation.status === "completed"
      ? "Quest 与第一个研究问题已就绪。"
      : !isMeaningfulField(draft.goal) || !isMeaningfulField(draft.completion_criteria)
        ? "请先填写「目标」与「边界」两项必填内容，再生成第一个研究问题。"
        : !timeBudgetOk
          ? "请填写有效的时间预算小时数，或切换为「不设总时长建议」。"
          : !resourceEnvelopeCurrent
            ? "请检测本机计算卡以形成当前研究的可用设备清单。"
            : searchSelectionDirty
              ? "补充搜索源勾选尚未保存，请先保存或撤销修改后再继续。"
              : !proposal
                ? proposalGenerationActive
                  ? "正在准备并起草第一个研究问题…"
                  : "研究简报已完整，点击「生成第一个问题」起草首问题。"
                : proposalDirty
                  ? "首问题修改正在自动保存…"
                  : !proposalComplete
                    ? "请补齐首问题的 3 项必填字段（标题、核心目标、完成标准）。"
                    : !confirmationIsCurrent(creation)
                      ? "研究依据已变化，请重新生成或复核首问题草稿后再确认。"
                      : "所有依据与首问题草稿已就绪，点击右侧按钮正式创建 Quest 并启动首轮研究。";

  const statusTone =
    proposalGenerationActive || inFlight.confirming
      ? "running"
      : creation?.status === "proposal_stale"
        ? "caution"
        : canConfirm || creation?.status === "completed"
          ? "committed"
          : "pending";

  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) void handleClosePreservingDraft();
        }}
      >
        <DialogContent
          hideClose
          data-testid="quest-creation-modal"
          onEscapeKeyDown={(event) => {
            if (pickerOpen) event.preventDefault();
          }}
          className="max-w-[min(1260px,calc(100vw-2rem))] h-[min(880px,calc(100vh-2rem))] p-0 overflow-hidden flex flex-col"
        >
          {/* Header */}
          <div className="mr-lumen-dialog-header shrink-0 border-b border-mr-border px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-white border border-mr-accent-border shadow-xs">
                <MetaTrace
                  variant="entry"
                  className="h-5 w-5 text-mr-accent-fg-soft"
                />
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <DialogTitle className="text-[16px]">
                    创建 Quest，并决定第一个研究问题
                  </DialogTitle>
                  <Badge tone="neutral">关闭自动保留草稿</Badge>
                  <Badge
                    tone={statusTone}
                    dot
                    pulse={proposalGenerationActive && !stillMotion}
                  >
                    {creation ? creationStatusLabel(creation.status) : "正在建立"}
                  </Badge>
                </div>
                <DialogDescription className="mt-0.5 text-[12px]">
                  先填写研究目标与边界，系统会协助起草第一问；经你确认后才会正式创建。
                </DialogDescription>
              </div>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <Button
                variant="ghost"
                size="sm"
                className="h-8 px-2.5 text-[12px]"
                onClick={() => onOpenSettings("account")}
              >
                <Settings className="h-3.5 w-3.5" aria-hidden="true" />
                <span>系统配置</span>
              </Button>
              <button
                type="button"
                aria-label="关闭创建 Quest 窗口"
                onClick={() => void handleClosePreservingDraft()}
                className="inline-flex h-8 w-8 items-center justify-center rounded-[10px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* 2-Column Body */}
          <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_348px] overflow-hidden bg-[#F8FAFD]">
            {/* LEFT CONTINUOUS FORM */}
            <main
              data-testid="quest-continuous-form"
              className="min-h-0 overflow-y-auto mr-pane-scroll p-5 space-y-5"
            >
              {/* 3-Step Passive Progress */}
              <ol
                aria-label="创建流程进度指示"
                className="m-0 p-0 list-none grid grid-cols-3 gap-2 text-[12px]"
              >
                {[
                  { idx: 1, label: "01 研究简报与资源" },
                  { idx: 2, label: "02 第一问草稿" },
                  { idx: 3, label: "03 确认创建" },
                ].map((step) => {
                  const done = currentStageIdx > step.idx;
                  const active = currentStageIdx === step.idx;
                  return (
                    <li
                      key={step.idx}
                      className={cn(
                        "flex items-center gap-2 rounded-[10px] border px-3 py-1.5 font-medium",
                        active
                          ? "border-mr-accent bg-white text-mr-accent-fg-soft font-semibold shadow-xs"
                          : done
                            ? "border-mr-committed-border bg-mr-committed-bg/55 text-mr-committed-fg"
                            : "border-mr-divider bg-white/70 text-mr-ink-muted",
                      )}
                    >
                      {done ? (
                        <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      ) : null}
                      <span className="truncate">{step.label}</span>
                    </li>
                  );
                })}
              </ol>

              {/* Section 1: 研究简报 */}
              <section
                data-journey-section="basis"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    1. 研究简报
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    说明核心目标、已有背景，以及必须遵守的范围与约束
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
                  <label className="md:col-span-2 block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                      <span>目标</span>
                      <Badge tone="accent" className="py-0">
                        必填
                      </Badge>
                    </span>
                    <Textarea
                      aria-label="目标"
                      rows={3}
                      maxLength={4000}
                      value={draft.goal}
                      disabled={!creation || draftLocked}
                      onChange={(e) =>
                        updateDraft({ ...draft, goal: e.target.value })
                      }
                      onBlur={() => void persistDraft()}
                      placeholder="说明这项研究最终要回答的核心问题，以及期望交付的成果或证据形态。"
                      className="text-[13px]"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink-secondary">
                      <span>背景</span>
                      <span className="font-normal text-mr-ink-muted">可选</span>
                    </span>
                    <Textarea
                      aria-label="背景（可选）"
                      rows={3}
                      maxLength={12000}
                      value={draft.background_and_initial_direction}
                      disabled={!creation || draftLocked}
                      onChange={(e) =>
                        updateDraft({
                          ...draft,
                          background_and_initial_direction: e.target.value,
                        })
                      }
                      onBlur={() => void persistDraft()}
                      placeholder="简述已有基础、研究动机，或希望第一问优先切入的方向。"
                      className="text-[13px]"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                      <span>边界</span>
                      <Badge tone="accent" className="py-0">
                        必填
                      </Badge>
                    </span>
                    <Textarea
                      aria-label="边界"
                      rows={3}
                      maxLength={boundaryMaxLength(draft)}
                      value={boundaryText(draft)}
                      disabled={!creation || draftLocked}
                      onChange={(e) => {
                        const val = e.target.value;
                        if (
                          !val.includes(BOUNDARY_SEPARATOR) &&
                          val.length > BOUNDARY_RAW_MAX
                        ) {
                          showError(new ProductError("quest_boundary_too_long"));
                          return;
                        }
                        updateDraft(applyBoundaryToDraft(draft, val));
                      }}
                      onBlur={() => void persistDraft()}
                      placeholder="写明完成标准、不做的范围，以及数据、方法或工作条件上的硬约束。"
                      className="text-[13px]"
                    />
                  </label>
                </div>
              </section>

              {/* Section 2: 研究方式与资源 */}
              <section
                data-journey-section="configuration"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    2. 研究方式与资源
                  </h3>
                  <p className="m-0 mt-0.5 text-[12px] text-mr-ink-muted">
                    设定探索风格、时间预算参考与本机计算卡
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-[12px]">
                  <div className="space-y-1.5">
                    <label className="block space-y-1">
                      <span className="font-semibold text-mr-ink">研究风格</span>
                      <select
                        aria-label="研究风格"
                        value={draft.research_style}
                        disabled={!creation || draftLocked}
                        onChange={(e) =>
                          updateDraft({
                            ...draft,
                            research_style: e.currentTarget
                              .value as QuestDraft["research_style"],
                          })
                        }
                        onBlur={() => void persistDraft()}
                        className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                      >
                        {RESEARCH_STYLES.map((s) => (
                          <option key={s.value} value={s.value}>
                            {s.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <p className="m-0 text-mr-ink-muted leading-[1.5]">
                      {selectedStyleMeta.description} 作为持续研究偏好，始终遵守你写明的边界条件。
                    </p>
                  </div>

                  <div className="space-y-1.5">
                    <span className="block font-semibold text-mr-ink">
                      时间预算（小时）
                    </span>
                    <div className="flex items-center gap-2">
                      <Input
                        type="number"
                        min="0.01"
                        step="0.01"
                        aria-label="时间预算（小时）"
                        disabled={!creation || draftLocked || timeBudgetOpen}
                        value={timeBudgetHoursStr}
                        onChange={(e) => {
                          const raw = e.target.value;
                          setRememberedHours(raw);
                          updateDraft({
                            ...draft,
                            time_budget: raw.trim() ? `${raw.trim()}h` : "",
                          });
                        }}
                        onBlur={() => void persistDraft()}
                        placeholder="输入小时数，例如 24"
                        className="h-9 flex-1 font-mono text-[13px]"
                      />
                      <button
                        type="button"
                        aria-pressed={timeBudgetOpen}
                        disabled={!creation || draftLocked}
                        onClick={() => {
                          const nextVal = timeBudgetOpen
                            ? `${rememberedHours || "720"}h`
                            : "open";
                          updateDraft({ ...draft, time_budget: nextVal });
                        }}
                        className={cn(
                          "h-9 rounded-[9px] border px-3 text-[12px] font-medium whitespace-nowrap cursor-pointer transition-colors disabled:opacity-50",
                          timeBudgetOpen
                            ? "border-mr-accent bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                            : "border-mr-border bg-mr-surface-subtle text-mr-ink-secondary hover:text-mr-ink",
                        )}
                      >
                        不设总时长建议
                      </button>
                    </div>
                    {!timeBudgetOk ? (
                      <p role="alert" className="m-0 text-mr-blocker-fg font-medium">
                        请输入大于 0 的小时数（最多两位小数），或选择“不设总时长建议”。
                      </p>
                    ) : (
                      <p className="m-0 text-mr-ink-muted">
                        规划参考，可随时调整，超出绝不会自动中止研究。
                      </p>
                    )}
                  </div>
                </div>

                {/* Real Host Compute GPUs */}
                <div className="border-t border-mr-divider pt-3.5 space-y-2.5 text-[12px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-semibold text-mr-ink">本机计算卡</div>
                      <div className="text-mr-ink-muted" role="status">
                        {!creation?.compute
                          ? "从当前运行研究的服务器实时检测计算卡。"
                          : creation.compute.status === "unavailable"
                            ? `设备探针暂不可用（${creation.compute.reason?.code ?? "host_compute_unavailable"}）`
                            : creation.compute.devices.length === 0
                              ? "检测完成，当前未检测到独立计算卡。"
                              : `检测到 ${creation.compute.devices.length} 张计算卡，已选 ${selectedDevices.size} 张。点击设备可更改选择。`}
                      </div>
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={
                        !creation ||
                        draftLocked ||
                        inFlight.compute ||
                        proposalGenerationActive
                      }
                      onClick={() => void handleDetectCompute()}
                    >
                      <RefreshCw
                        className={cn(
                          "h-3.5 w-3.5",
                          inFlight.compute && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      <span>
                        {inFlight.compute
                          ? "正在检测…"
                          : creation?.compute
                            ? "重新检测"
                            : "检测本机计算卡"}
                      </span>
                    </Button>
                  </div>

                  {creation?.compute?.status === "ready" &&
                  creation.compute.devices.length > 0 ? (
                    <div
                      aria-label="实际检测到的计算卡"
                      className="grid grid-cols-1 sm:grid-cols-2 gap-2"
                    >
                      {creation.compute.devices.map((device, idx) => {
                        const on = selectedDevices.has(device.uuid);
                        return (
                          <button
                            key={device.uuid}
                            type="button"
                            aria-pressed={on}
                            disabled={
                              draftLocked ||
                              inFlight.compute ||
                              proposalGenerationActive
                            }
                            onClick={() => {
                              const nextSet = new Set(selectedDevices);
                              if (on) nextSet.delete(device.uuid);
                              else nextSet.add(device.uuid);
                              void handleDetectCompute([...nextSet]);
                            }}
                            className={cn(
                              "flex items-center justify-between gap-2.5 rounded-[11px] border px-3 py-2 text-left transition-colors cursor-pointer disabled:opacity-55",
                              on
                                ? "border-mr-accent bg-mr-accent-soft/45"
                                : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
                            )}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <Cpu
                                className={cn(
                                  "h-4 w-4 shrink-0",
                                  on
                                    ? "text-mr-accent-fg-soft"
                                    : "text-mr-ink-muted",
                                )}
                                aria-hidden="true"
                              />
                              <div className="min-w-0">
                                <div className="font-semibold text-mr-ink truncate">
                                  GPU {idx} · {device.name}
                                </div>
                                <div className="font-mono text-mr-ink-muted truncate">
                                  {formatMemoryGib(device.memory_total_mib)} ·{" "}
                                  {device.uuid}
                                </div>
                              </div>
                            </div>
                            {on ? (
                              <CheckCircle2
                                className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
                                aria-hidden="true"
                              />
                            ) : null}
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              </section>

              {/* Section 3: 文献检索与全文配置 */}
              <section
                data-journey-section="literature"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4 text-[12px]"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    3. 文献检索与全文配置
                  </h3>
                  <p className="m-0 mt-0.5 text-mr-ink-muted">
                    设置论文全文下载方式与补充搜索源范围
                  </p>
                </div>

                <div className="space-y-3 rounded-[12px] border border-mr-divider bg-mr-surface-subtle/50 p-3.5">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <label className="block space-y-1">
                      <span className="font-semibold text-mr-ink">
                        文献全文获取范围
                      </span>
                      <select
                        aria-label="文献全文获取范围"
                        value={draft.literature.mode}
                        disabled={!creation || draftLocked}
                        onChange={(e) => {
                          const nextMode = e.currentTarget
                            .value as QuestDraft["literature"]["mode"];
                          updateDraft({
                            ...draft,
                            literature: {
                              ...draft.literature,
                              mode: nextMode,
                              institution_required:
                                nextMode === "oa_then_institution" &&
                                Boolean(draft.literature.institution_required),
                            },
                          });
                        }}
                        onBlur={() => void persistDraft()}
                        className="h-9 w-full rounded-[9px] border border-mr-border bg-white px-2.5 text-[13px] text-mr-ink"
                      >
                        <option value="oa_then_institution">
                          公开全文与可选图书馆下载
                        </option>
                        <option value="oa_only">仅获取开放全文</option>
                        <option
                          value="provided_only"
                          disabled={
                            draft.literature.accepted_material_bindings.length ===
                              0 && !draft.material_manifest?.entries.length
                          }
                        >
                          只使用我提供的材料
                        </option>
                      </select>
                    </label>

                    {draft.literature.mode === "oa_then_institution" ? (
                      <label className="block space-y-1">
                        <span className="font-semibold text-mr-ink">
                          图书馆／数据库入口链接（可选）
                        </span>
                        <Input
                          type="url"
                          value={draft.literature.library_entry_url}
                          disabled={!creation || draftLocked}
                          onChange={(e) =>
                            updateDraft({
                              ...draft,
                              literature: {
                                ...draft.literature,
                                library_entry_url: e.target.value,
                              },
                            })
                          }
                          onBlur={() => void persistDraft()}
                          placeholder="https://library.example.edu/resource"
                        />
                      </label>
                    ) : null}
                  </div>

                  {draft.literature.mode === "oa_then_institution" ? (
                    <label className="inline-flex items-center gap-2 cursor-pointer text-mr-ink">
                      <input
                        type="checkbox"
                        aria-label="必须使用机构访问"
                        checked={draft.literature.institution_required ?? false}
                        disabled={!creation || draftLocked}
                        onChange={(e) =>
                          updateDraft({
                            ...draft,
                            literature: {
                              ...draft.literature,
                              institution_required: e.currentTarget.checked,
                            },
                          })
                        }
                        className="h-4 w-4 accent-[#5349D6]"
                      />
                      <span>必须使用机构访问（需要机构权限时保留登录求助）</span>
                    </label>
                  ) : null}

                  {draft.literature.mode !== "provided_only" ? (
                    <div
                      data-testid={
                        draft.literature.mode === "oa_only"
                          ? "oa-only-primary-route"
                          : undefined
                      }
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-mr-divider bg-white px-3 py-2"
                    >
                      <div className="min-w-0">
                        <div
                          data-testid="acquisition-session-status"
                          aria-live="polite"
                          className="font-semibold text-mr-ink"
                        >
                          {inFlight.acquisition
                            ? "正在检测…"
                            : acquisitionCopy.label}
                        </div>
                        <div className="text-mr-ink-muted">
                          {inFlight.acquisition
                            ? "正在确认当前全文获取方式，请稍候。"
                            : acquisitionCopy.detail}
                        </div>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={
                          !creation ||
                          draftLocked ||
                          inFlight.acquisition ||
                          proposalGenerationActive
                        }
                        onClick={() => void handleDetectAcquisition()}
                      >
                        <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>
                          {inFlight.acquisition
                            ? "正在检测…"
                            : creation?.acquisition_session
                              ? "重新检测全文获取"
                              : "检测全文获取"}
                        </span>
                      </Button>
                    </div>
                  ) : (
                    <p className="m-0 text-mr-ink-muted">
                      仅使用已提供的研究材料，不下载新的文献全文。
                    </p>
                  )}
                </div>

                {/* Scoped DeepFetch Search Sources */}
                <div ref={searchSourcesContainerRef}>
                  <SearchSourcesPanel
                    scope={
                      creation
                        ? {
                            kind: "initialization",
                            initializationId: creation.initialization_id,
                          }
                        : { kind: "shared-only" }
                    }
                    literatureMode={draft.literature.mode}
                    onSelectionDirtyChange={setSearchSelectionDirty}
                    onEnsureInitialization={async () => {
                      const ok = await persistDraft();
                      const saved = creationRef.current;
                      if (!ok || !saved) {
                        throw new Error("创建草稿尚未保存，请稍后重试。");
                      }
                      return saved.initialization_id;
                    }}
                    onSelectionSaved={() => {
                      const basis = creationRef.current;
                      if (!basis) return;
                      void fetchQuestCreation(basis.initialization_id)
                        .then((next) =>
                          applyView(next, {
                            syncProposal: !proposalDirtyRef.current,
                          }),
                        )
                        .catch(showError);
                    }}
                    onToast={onToast}
                  />
                </div>
              </section>

              {/* Section 4: 研究材料 */}
              <section
                data-journey-section="materials"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3 text-[12px]"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    4. 研究材料（可选）
                  </h3>
                  <p className="m-0 mt-0.5 text-mr-ink-muted">
                    关联服务器上的已有文件/目录，或上传本地资料，起草第一问时会优先阅读并展示处理情况
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!creation || draftLocked || materialBusy}
                    onClick={() => setPickerOpen(true)}
                  >
                    <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>选择服务器文件或目录</span>
                  </Button>

                  <label
                    className={cn(
                      "inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-mr-border bg-white px-3 text-[12px] font-medium text-mr-ink hover:bg-mr-accent-soft/50 cursor-pointer transition-colors",
                      (!creation || draftLocked || materialBusy) &&
                        "opacity-50 pointer-events-none",
                    )}
                  >
                    <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>上传本地文件</span>
                    <input
                      type="file"
                      multiple
                      disabled={!creation || draftLocked || materialBusy}
                      className="sr-only"
                      onChange={(e) => {
                        if (!e.currentTarget.files?.length) return;
                        setMaterialError(null);
                        void encodeUploadedFiles(e.currentTarget.files)
                          .then((encoded) =>
                            setStagedUploads((prev) => [...prev, ...encoded]),
                          )
                          .catch((caught) =>
                            setMaterialError(workMaterialErrorMessage(caught)),
                          );
                        e.currentTarget.value = "";
                      }}
                    />
                  </label>
                </div>

                {stagedSelection || stagedUploads.length > 0 ? (
                  <div className="rounded-[11px] border border-mr-accent-border bg-mr-accent-soft/30 p-3 space-y-2">
                    <div className="font-semibold text-mr-ink">
                      待关联到创建草稿的材料
                    </div>
                    {stagedSelection ? (
                      <div className="flex items-center justify-between gap-2 rounded-[8px] bg-white px-2.5 py-1.5">
                        <span className="inline-flex items-center gap-1.5 font-mono text-mr-ink truncate">
                          <Paperclip className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                          <span className="truncate">
                            {stagedSelection.absolute_path}
                          </span>
                        </span>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setStagedSelection(null)}
                          className="h-6 px-1.5"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    ) : null}
                    {stagedUploads.map((u, idx) => (
                      <div
                        key={`${u.relative_path}:${idx}`}
                        className="flex items-center justify-between gap-2 rounded-[8px] bg-white px-2.5 py-1.5"
                      >
                        <span className="font-mono text-mr-ink truncate">
                          上传 · {u.relative_path}
                        </span>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() =>
                            setStagedUploads((prev) =>
                              prev.filter((_, i) => i !== idx),
                            )
                          }
                          className="h-6 px-1.5"
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </Button>
                      </div>
                    ))}
                    <Button
                      variant="primary"
                      size="sm"
                      loading={materialBusy}
                      loadingText="正在关联材料…"
                      onClick={() => void handleSaveStagedMaterials()}
                    >
                      保存材料引用到创建草稿
                    </Button>
                  </div>
                ) : null}

                {pendingMaterialCmd ? (
                  <div
                    role="status"
                    className="rounded-[11px] border border-mr-caution-border bg-mr-caution-bg p-3 space-y-2"
                  >
                    <div className="font-semibold text-mr-caution-fg">
                      存在待重试的封存材料提交
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={materialBusy}
                        onClick={() => void handleRetryPendingMaterial()}
                      >
                        重试封存提交
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={materialBusy}
                        onClick={() => void handleDiscardPendingMaterial()}
                      >
                        放弃并重新选择
                      </Button>
                    </div>
                  </div>
                ) : null}

                {materialError ? (
                  <p role="alert" className="m-0 text-mr-blocker-fg">
                    {materialError}
                  </p>
                ) : null}

                <WorkMaterialReferencesList
                  items={workMaterialItems}
                  busyRef={togglingMaterialRef}
                  onToggleHidden={async (ref) => {
                    const target = workMaterialItems.find(
                      (i) => i.referenceRef === ref,
                    );
                    if (!target || !creation) return;
                    setTogglingMaterialRef(ref);
                    try {
                      await setWorkMaterialVisibility(
                        ref,
                        Boolean(target.hiddenFromResearch),
                      );
                      const latest = await fetchQuestCreation(
                        creation.initialization_id,
                      );
                      applyView(latest, {
                        syncDraft: true,
                        syncProposal: !proposalDirtyRef.current,
                        adoptDirtyDraftBasis: true,
                      });
                    } catch (caught) {
                      setMaterialError(workMaterialErrorMessage(caught));
                    } finally {
                      setTogglingMaterialRef(null);
                    }
                  }}
                />
              </section>

              {/* Section 5: 起草第一问的方式 */}
              <section
                data-journey-section="route"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-3 text-[12px]"
              >
                <div>
                  <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                    5. 起草第一问的方式
                  </h3>
                  <p className="m-0 mt-0.5 text-mr-ink-muted">
                    决定是否先补充检索相关文献；生成后仍可自由编辑并确认
                  </p>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <button
                    type="button"
                    aria-label="先运行 DeepFetch"
                    aria-pressed={draft.route === "deepfetch"}
                    disabled={!creation || draftLocked}
                    onClick={() => updateDraft({ ...draft, route: "deepfetch" })}
                    className={cn(
                      "rounded-[12px] border p-3.5 text-left space-y-1 transition-colors cursor-pointer disabled:opacity-50",
                      draft.route === "deepfetch"
                        ? "border-mr-accent bg-mr-accent-soft/45"
                        : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
                    )}
                  >
                    <div className="font-semibold text-[13px] text-mr-ink">
                      先运行 DeepFetch
                    </div>
                    <p className="m-0 text-mr-ink-secondary leading-[1.5]">
                      先联网检索相关研究并获取可用全文，再结合文献起草第一个问题。
                    </p>
                  </button>

                  <button
                    type="button"
                    aria-label="直接根据目标生成"
                    aria-pressed={draft.route === "direct"}
                    disabled={!creation || draftLocked}
                    onClick={() => updateDraft({ ...draft, route: "direct" })}
                    className={cn(
                      "rounded-[12px] border p-3.5 text-left space-y-1 transition-colors cursor-pointer disabled:opacity-50",
                      draft.route === "direct"
                        ? "border-mr-accent bg-mr-accent-soft/45"
                        : "border-mr-divider bg-mr-surface-subtle/60 hover:bg-white",
                    )}
                  >
                    <div className="font-semibold text-[13px] text-mr-ink">
                      直接根据目标生成
                    </div>
                    <p className="m-0 text-mr-ink-secondary leading-[1.5]">
                      不发起联网检索，直接根据当前目标、边界与已提供材料起草。
                    </p>
                  </button>
                </div>
              </section>

              {/* Creation Understanding Basis */}
              {understandingView ? (
                <CreationUnderstandingCard basis={understandingView} />
              ) : null}

              {/* Section 6: 第一个研究问题草稿 & 进度 */}
              <section
                data-journey-section="question-proposal"
                className="rounded-[16px] border border-mr-border bg-white p-4 shadow-mr-card space-y-4 text-[12px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="m-0 text-[15px] font-semibold text-mr-ink">
                      6. 系统起草的第一个研究问题
                    </h3>
                    <p className="m-0 mt-0.5 text-mr-ink-muted">
                      5 项字段支持逐项修改，确认前不会正式启动研究
                    </p>
                  </div>
                  <Button
                    variant="brand"
                    size="sm"
                    disabled={
                      !creation ||
                      !draftComplete ||
                      !resourceEnvelopeCurrent ||
                      proposalLocked ||
                      materialBusy ||
                      searchSelectionDirty ||
                      preparationRetryBlocked(deepfetch)
                    }
                    loading={inFlight.generating || proposalGenerationActive}
                    loadingText="正在生成第一问…"
                    onClick={() => void handleGenerateProposal()}
                  >
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>
                      {proposal ? "重新生成并覆盖" : "生成第一个问题"}
                    </span>
                  </Button>
                </div>

                {/* First Question Progress + DeepFetch Activity + Live Proposal Output */}
                {creation &&
                (inFlight.generating || generation || deepfetch) ? (
                  <QuestFirstQuestionProgress
                    creation={creation}
                    pending={inFlight.generating}
                    stillMotion={stillMotion}
                    observedPhase={observedPhase}
                    onPhase={setObservedPhase}
                    enabled={open}
                  />
                ) : null}

                {proposal ? (
                  <div className="space-y-3">
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      {QUESTION_5_FIELD_SPECS.map((spec) => (
                        <label
                          key={spec.key}
                          className={cn(
                            "block space-y-1",
                            spec.fullWidth && "md:col-span-2",
                          )}
                        >
                          <span className="inline-flex items-center gap-1.5 font-semibold text-mr-ink">
                            <span>{spec.questLabel}</span>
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
                              aria-label={spec.questLabel}
                              value={proposal[spec.key]}
                              disabled={proposalLocked}
                              placeholder={spec.placeholder}
                              onChange={(e) =>
                                updateProposalField(spec.key, e.target.value)
                              }
                              onBlur={() => void persistProposal()}
                            />
                          ) : (
                            <Textarea
                              aria-label={spec.questLabel}
                              rows={spec.rows}
                              value={proposal[spec.key]}
                              disabled={proposalLocked}
                              placeholder={spec.placeholder}
                              onChange={(e) =>
                                updateProposalField(spec.key, e.target.value)
                              }
                              onBlur={() => void persistProposal()}
                            />
                          )}
                        </label>
                      ))}
                    </div>

                    <ValidationHint
                      ok={proposalComplete}
                      text={
                        proposalComplete
                          ? proposalSaveState === "saving"
                            ? "必填字段完整 · 正在自动保存"
                            : "必填字段完整 · 首问题已自动保存，确认前仍可修改"
                          : "请补齐 3 项必填字段（标题、核心目标、完成标准）"
                      }
                    />
                  </div>
                ) : (
                  <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-4 text-center text-mr-ink-secondary">
                    {footerNote}
                  </div>
                )}

                {/* Confirmation Impact Preview */}
                {creation?.proposal && creation.confirmation_preview ? (
                  <div className="rounded-[12px] border border-mr-committed-border/80 bg-mr-committed-bg/35 p-3.5 space-y-2">
                    <div className="font-semibold text-mr-committed-fg">
                      {confirmationIsCurrent(creation)
                        ? "确认预览已就绪：点击右下角按钮即可正式创建并启动"
                        : "修改目标或材料后，保存首问题草案即可更新确认预览"}
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <div className="font-semibold text-mr-ink mb-1">
                          确认后会发生
                        </div>
                        <ul className="m-0 pl-4 list-disc space-y-0.5 text-mr-ink-secondary">
                          {creation.confirmation_preview.will_happen.map(
                            (line, i) => (
                              <li key={i}>{line}</li>
                            ),
                          )}
                        </ul>
                      </div>
                      <div>
                        <div className="font-semibold text-mr-ink mb-1">
                          不会发生
                        </div>
                        <ul className="m-0 pl-4 list-disc space-y-0.5 text-mr-ink-secondary">
                          {creation.confirmation_preview.will_not_happen.map(
                            (line, i) => (
                              <li key={i}>{line}</li>
                            ),
                          )}
                        </ul>
                      </div>
                    </div>
                  </div>
                ) : null}

                {creation ? (
                  <TechnicalDetailsFold
                    label="查看创建预览与提交回执"
                    fields={[
                      { label: "初始化标识", value: creation.initialization_id },
                      {
                        label: "草稿修订",
                        value: `r${creation.quest_draft.revision}`,
                      },
                      {
                        label: "资源清单",
                        value: creation.resource_envelope?.ref ?? "未绑定",
                      },
                      {
                        label: "首问题草稿",
                        value: creation.proposal?.ref ?? "未生成",
                      },
                    ]}
                    payload={creation.receipts}
                  />
                ) : null}
              </section>

              {/* Error & Conflict Banner */}
              {error || writeConflict ? (
                <div
                  role="alert"
                  className="rounded-[12px] border border-mr-blocker-border bg-mr-blocker-bg p-3.5 space-y-2 text-[12px] text-mr-blocker-fg"
                >
                  <div className="flex items-start gap-2">
                    <AlertCircle
                      className="h-4 w-4 shrink-0 mt-0.5"
                      aria-hidden="true"
                    />
                    <div>
                      <div className="font-semibold">
                        {error?.message ??
                          messageForCreationError(
                            writeConflict === "draft"
                              ? "quest_draft_stale"
                              : "question_proposal_stale",
                          )}
                      </div>
                      {error?.code ? (
                        <div className="font-mono mt-0.5">{error.code}</div>
                      ) : null}
                    </div>
                  </div>
                  {writeConflict ? (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={inFlight.reviewing}
                      onClick={() => void reloadLatest()}
                    >
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>载入最新已保存版本</span>
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </main>

            {/* RIGHT SIDEBAR: Summary + Real Intent Drafting Session */}
            <aside
              aria-label="研究路线与助手"
              className="min-h-0 flex flex-col border-t lg:border-t-0 lg:border-l border-mr-border bg-white overflow-hidden"
            >
              <section
                aria-label="你的研究起点"
                className="shrink-0 border-b border-mr-divider bg-mr-surface-subtle/50 p-3.5 space-y-2 text-[12px]"
              >
                <div className="font-semibold text-mr-ink">你的研究起点</div>
                <dl className="m-0 space-y-1">
                  <div className="flex justify-between gap-2">
                    <dt className="text-mr-ink-muted">时间预算</dt>
                    <dd className="m-0 font-medium text-mr-ink">
                      {timeBudgetLabel(draft.time_budget)}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-mr-ink-muted">已选计算卡</dt>
                    <dd className="m-0 font-medium text-mr-ink truncate">
                      {creation?.resource_envelope
                        ? `${creation.resource_envelope.selected_device_uuids.length} 张`
                        : "待检测"}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt className="text-mr-ink-muted">全文获取</dt>
                    <dd className="m-0 font-medium text-mr-ink">
                      {draft.literature.mode === "provided_only"
                        ? "仅已提供材料"
                        : draft.literature.mode === "oa_only"
                          ? "仅开放全文"
                          : "公开 + 可选图书馆"}
                    </dd>
                  </div>
                </dl>
              </section>

              <QuestIntentSidebar
                creation={creation}
                value={intentText}
                switching={intentSwitching}
                pendingMessage={pendingIntentMsg}
                disabled={
                  !creation ||
                  terminal ||
                  inFlight.intent ||
                  inFlight.acquisition ||
                  inFlight.confirming ||
                  inFlight.cancelling
                }
                onChange={setIntentText}
                onSubmit={() => void handleSendIntent()}
                onReplySettled={() => {
                  if (!creation) return;
                  void fetchQuestCreation(creation.initialization_id)
                    .then((next) => applyView(next, { notify: false }))
                    .catch(() => undefined);
                }}
              />
            </aside>
          </div>

          {/* Sticky Footer */}
          <footer
            data-testid="quest-confirmation-footer"
            className="shrink-0 border-t border-mr-border bg-white px-5 py-3 flex flex-wrap items-center justify-between gap-3 text-[12px]"
          >
            <div className="min-w-0 flex-1 space-y-0.5" aria-live="polite">
              <div className="text-mr-ink-secondary truncate">{footerNote}</div>
              <div className="font-medium text-mr-ink-muted">
                {draftSaveState === "saving"
                  ? "正在自动保存草稿…"
                  : draftSaveState === "unsaved"
                    ? "修改等待自动保存"
                    : draftSaveState === "saved"
                      ? "草案已自动保存"
                      : draftSaveState === "error"
                        ? "自动保存失败 · 草案保留在当前窗口"
                        : "草稿已同步"}
              </div>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <Button
                variant="outline"
                disabled={
                  !creation ||
                  terminal ||
                  inFlight.confirming ||
                  inFlight.cancelling ||
                  inFlight.closing
                }
                loading={inFlight.cancelling}
                loadingText="正在放弃…"
                onClick={() => void handleCancelQuest()}
              >
                放弃创建
              </Button>
              <Button
                variant="primary"
                disabled={!canConfirm}
                loading={inFlight.confirming}
                loadingText="正在确认创建…"
                onClick={() => void handleConfirmQuest()}
              >
                确认创建 Quest 与第一个问题
              </Button>
            </div>
          </footer>
        </DialogContent>
      </Dialog>

      <ServerMaterialPickerModal
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        title="选择服务器上的研究材料"
        onConfirmSelection={(sel) => setStagedSelection(sel)}
      />
    </>
  );
}

/* ── First Question Progress + DeepFetch Ledger + Proposal Output ── */

function QuestFirstQuestionProgress({
  creation,
  pending,
  stillMotion,
  observedPhase,
  onPhase,
  enabled,
}: {
  creation: QuestCreationView;
  pending: boolean;
  stillMotion: boolean;
  observedPhase: "understanding" | "drafting" | null;
  onPhase: (phase: "understanding" | "drafting" | null) => void;
  enabled: boolean;
}) {
  const generation = currentProposalGeneration(creation);
  const deepfetch = currentDeepFetch(creation);
  const streamKey = `${deepfetch?.request_ref ?? ""}:${deepfetch?.run?.attempt_ref ?? ""}`;

  const [ledger, setLedger] = React.useState<DeepFetchLedger>(() => ({
    streamKey,
    items: normalizeDeepFetchEvents(deepfetch?.recent_events ?? []),
    entering: [],
    observedAtMsBySequence: {},
  }));

  const mergedLedger = mergeDeepFetchLedger(
    ledger,
    streamKey,
    deepfetch?.recent_events ?? [],
  );
  if (mergedLedger !== ledger) setLedger(mergedLedger);

  const [nowMs, setNowMs] = React.useState(() => Date.now());
  const ready = Boolean(
    creation.proposal?.status === "current" && generation?.status === "succeeded",
  );
  const failed =
    generation?.status === "failed" ||
    generation?.status === "capability_unavailable" ||
    deepfetch?.status === "failed";
  const active =
    !failed &&
    !ready &&
    (pending ||
      creation.status === "proposal_generating" ||
      ["queued", "running"].includes(generation?.status ?? "") ||
      ["queued", "running", "accepting"].includes(deepfetch?.status ?? ""));

  React.useEffect(() => {
    if (!active || !enabled) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, enabled]);

  const hasMaterials = Boolean(
    creation.work_materials?.length ||
      creation.quest_draft.value.material_manifest?.entries?.length ||
      creation.quest_draft.value.literature.accepted_material_bindings.length,
  );
  const direct = creation.route === "direct";
  const currentBasis = creation.creation_basis?.freshness === "current";
  const searchDone =
    deepfetch?.status === "succeeded" && Boolean(deepfetch.literature_snapshot);

  const rawSteps: Array<{
    key: "materials" | "deepfetch" | "basis" | "draft";
    label: string;
    done: boolean;
    skipped: boolean;
  }> = [
    {
      key: "materials",
      label: "理解已有资料",
      done: !hasMaterials || Boolean(currentBasis) || observedPhase === "drafting",
      skipped: !hasMaterials,
    },
    {
      key: "deepfetch",
      label: "补充检索",
      done: direct || searchDone,
      skipped: direct,
    },
    {
      key: "basis",
      label: "准备研究依据",
      done:
        ready ||
        Boolean(
          currentBasis &&
            (direct ||
              (searchDone &&
                creation.creation_basis?.kind === "literature_revised")),
        ) ||
        (direct && observedPhase === "drafting"),
      skipped: false,
    },
    { key: "draft", label: "起草第一问", done: ready, skipped: false },
  ];

  const firstGap = rawSteps.findIndex((s) => !s.done);
  const steps: FirstQuestionProgressView["steps"] = rawSteps.map((s, idx) => {
    let status: ProgressStepStatus = "pending";
    if (s.done) status = s.skipped ? "skipped" : "done";
    else if (active && idx === firstGap) status = "current";
    return { key: s.key, label: s.label, status };
  });

  const starts = [
    generation?.started_at,
    deepfetch?.preparation?.started_at,
    deepfetch?.run?.attempt_started_at,
  ].filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  const started = starts.length ? Math.min(...starts) : null;
  const elapsedSec =
    started !== null ? Math.max(0, Math.floor(nowMs / 1000 - started)) : null;
  const elapsedLabel =
    elapsedSec !== null
      ? `已用时 ${String(Math.floor(elapsedSec / 60)).padStart(2, "0")}:${String(elapsedSec % 60).padStart(2, "0")}`
      : active
        ? "准备中"
        : "已完成";

  const freshnessLabel =
    formatDeepFetchFreshness({
      active: Boolean(deepfetch && active),
      lastActivityAt: deepfetch?.last_activity_at ?? null,
      lastStdoutAt: deepfetch?.last_stdout_at ?? null,
      heartbeatAt: deepfetch?.heartbeat_at ?? null,
      nowMs,
    }) || (active ? "后台运行中" : "已同步");

  const mappedEvents = mergedLedger.items.map((ev: DeepFetchActivityEvent) => ({
    time:
      typeof mergedLedger.observedAtMsBySequence?.[ev.sequence] === "number"
        ? formatClock(mergedLedger.observedAtMsBySequence[ev.sequence])
        : "",
    status: ev.status,
    label: ev.label,
    sequence: ev.sequence,
  }));

  if (deepfetch && mappedEvents.length === 0) {
    mappedEvents.push({
      time: formatClock(nowMs),
      status: deepfetch.status === "failed" ? "failed" : active ? "running" : "completed",
      label: deriveCurrentWorkSummary([], deepfetch.status, active),
      sequence: 0,
    });
  }

  const headline = failed
    ? "本次准备未完成，原有草稿已保留"
    : ready
      ? "第一个研究问题准备好了"
      : deepfetch && !searchDone
        ? "正在执行补充检索与资料整理…"
        : observedPhase === "understanding"
          ? "正在理解已关联资料…"
          : "正在起草第一个研究问题…";

  const view: FirstQuestionProgressView = {
    headline,
    elapsedLabel,
    freshnessLabel,
    isLive: active,
    steps,
    currentWorkText:
      deepfetch && active
        ? deriveCurrentWorkSummary(mergedLedger.items, deepfetch.status, active)
        : undefined,
    deepfetchSummary: deepfetch?.literature_snapshot
      ? {
          paperCount: deepfetch.literature_snapshot.paper_count,
          fulltextCount: deepfetch.literature_snapshot.fulltext_count,
          limitations: deepfetch.literature_snapshot.limitations ?? [],
        }
      : undefined,
    events: mappedEvents,
  };

  return (
    <div className="space-y-3">
      <FirstQuestionProgressCard progress={view} stillMotion={stillMotion} />

      {generation ? (
        <LiveProposalOutputPanel
          key={generation.ref}
          initializationId={creation.initialization_id}
          generationRef={generation.ref}
          status={generation.status}
          enabled={enabled}
          onPhase={onPhase}
        />
      ) : deepfetch && !deepfetch.run ? (
        <LiveProposalOutputPanel
          key={deepfetch.preparation?.ref ?? deepfetch.request_ref}
          initializationId={creation.initialization_id}
          generationRef={deepfetch.preparation?.ref ?? deepfetch.request_ref}
          preparationRequestRef={deepfetch.request_ref}
          status={deepfetch.status}
          enabled={enabled}
          onPhase={onPhase}
          preparation
        />
      ) : null}
    </div>
  );
}

/* ── Live Proposal Output Stream (data-testid="proposal-output") ── */

function LiveProposalOutputPanel({
  initializationId,
  generationRef,
  status,
  enabled,
  onPhase,
  preparation = false,
  preparationRequestRef,
}: {
  initializationId: string;
  generationRef: string;
  status: string;
  enabled: boolean;
  onPhase?: (phase: "understanding" | "drafting" | null) => void;
  preparation?: boolean;
  preparationRequestRef?: string;
}) {
  const streamKey = `${initializationId}|${preparation ? "prep" : "gen"}|${preparationRequestRef ?? ""}|${generationRef}`;
  const [text, setText] = React.useState("");
  const [pageStatus, setPageStatus] = React.useState(status);
  const [phase, setPhase] = React.useState<"understanding" | "drafting" | null>(
    null,
  );
  const [error, setError] = React.useState(false);
  const offsetRef = React.useRef(0);
  const textRef = React.useRef("");
  const logRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    onPhase?.(phase);
  }, [phase, onPhase]);

  React.useEffect(() => {
    offsetRef.current = 0;
    textRef.current = "";
    setText("");
    setPageStatus(status);
    setError(false);
    if (!enabled) return;

    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async () => {
      try {
        const params = new URLSearchParams({
          [preparation ? "request_ref" : "generation_ref"]: preparation
            ? preparationRequestRef ?? generationRef
            : generationRef,
          after: String(offsetRef.current),
        });
        if (preparation) params.set("preparation_ref", generationRef);
        const res = await fetch(
          `/api/v1/quest-initializations/${encodeURIComponent(initializationId)}/${preparation ? "preparation-output" : "proposal-output"}?${params}`,
          {
            credentials: "same-origin",
            cache: "no-store",
            signal: controller.signal,
          },
        );
        if (!res.ok) throw new Error(String(res.status));
        const page = (await res.json()) as {
          generation_ref: string;
          status: string;
          text: string;
          next_offset: number;
          has_more: boolean;
          phase?: "understanding" | "drafting" | null;
        };
        if (controller.signal.aborted) return;
        if (
          page.generation_ref !== generationRef ||
          page.next_offset < offsetRef.current
        ) {
          throw new Error("stale");
        }
        offsetRef.current = page.next_offset;
        if (page.text) {
          textRef.current = (textRef.current + page.text).slice(-512 * 1024);
          setText(textRef.current);
        }
        setPageStatus(page.status);
        setPhase(page.phase ?? null);
        setError(false);
        if (page.has_more || ["queued", "running"].includes(page.status)) {
          timer = setTimeout(() => void poll(), page.has_more ? 100 : 600);
        }
      } catch {
        if (!controller.signal.aborted) {
          setError(true);
          timer = setTimeout(() => void poll(), 2_000);
        }
      }
    };

    void poll();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [
    initializationId,
    generationRef,
    preparation,
    preparationRequestRef,
    enabled,
    streamKey,
    status,
  ]);

  const parsed = React.useMemo(() => proposalStreamState(text), [text]);
  const activities = parsed.activities;
  const active = ["queued", "running"].includes(pageStatus);

  const { handleScroll, hasUnseen, jumpToLatest } = useSmoothFollowScroll({
    logRef,
    streamKey,
    itemCount: activities.length,
    lastKey: activities.at(-1)?.key ?? null,
    enabled,
  });

  return (
    <section
      data-testid="proposal-output"
      aria-label="第一问运行活动"
      className="rounded-[12px] border border-mr-divider bg-white p-3 space-y-2 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-mr-ink">
          起草活动实况
          {phase === "understanding"
            ? " · 理解资料"
            : phase === "drafting"
              ? " · 起草问题"
              : ""}
        </span>
        <span className="text-mr-ink-muted">
          {parsed.reconnecting ? `网络重连中（${parsed.reconnecting}）· ` : ""}
          {active ? "运行中" : pageStatus === "succeeded" ? "已完成" : pageStatus}
        </span>
      </div>

      {error ? (
        <p role="alert" className="m-0 text-mr-caution-fg">
          活动流连接暂时中断，正在自动重试…
        </p>
      ) : null}

      <div
        ref={logRef}
        onScroll={handleScroll}
        role="log"
        aria-label="第一问起草活动日志"
        className="max-h-[180px] overflow-y-auto mr-pane-scroll space-y-1.5"
      >
        {activities.length === 0 ? (
          <p className="m-0 text-mr-ink-muted">
            {active ? "正在等待第一条运行活动…" : "本次生成已结束。"}
          </p>
        ) : (
          activities.map((act) => (
            <div
              key={act.key}
              className={cn(
                "leading-[1.5]",
                act.status === "failed"
                  ? "text-mr-blocker-fg"
                  : act.status === "notice"
                    ? "text-mr-caution-fg"
                    : "text-mr-ink-secondary",
              )}
            >
              {act.label}
            </div>
          ))
        )}
      </div>

      {hasUnseen ? (
        <Button variant="ghost" size="sm" onClick={jumpToLatest}>
          查看最新 ↓
        </Button>
      ) : null}
    </section>
  );
}

/* ── Right Sidebar Intent Drafting Session ─────────────────────── */

function QuestIntentSidebar({
  creation,
  value,
  switching,
  pendingMessage,
  disabled,
  onChange,
  onSubmit,
  onReplySettled,
}: {
  creation: QuestCreationView | null;
  value: string;
  switching: boolean;
  pendingMessage: string | null;
  disabled: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onReplySettled: () => void;
}) {
  const transcriptRef = React.useRef<HTMLDivElement>(null);
  const turns = creation?.intent_session?.turns ?? [];

  React.useEffect(() => {
    const el = transcriptRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns.length, pendingMessage]);

  return (
    <div
      data-testid="quest-intent-session"
      aria-label="讨论 Quest 与第一问"
      className="flex-1 min-h-0 flex flex-col overflow-hidden"
    >
      <div className="shrink-0 flex items-center gap-2 border-b border-mr-divider px-3.5 py-2.5">
        <MetaTrace
          variant="assistant"
          className="h-4 w-4 text-mr-accent-fg-soft shrink-0"
        />
        <div className="min-w-0">
          <div className="text-[13px] font-semibold text-mr-ink">
            创建研究助手
          </div>
          <div className="text-[12px] text-mr-ink-muted truncate">
            协助梳理目标与检索，左侧表单由你定夺
          </div>
        </div>
      </div>

      <div
        ref={transcriptRef}
        aria-live="polite"
        className="flex-1 min-h-0 overflow-y-auto mr-pane-scroll p-3 space-y-2.5 text-[12px]"
      >
        {turns.length === 0 && !pendingMessage ? (
          <div className="rounded-[11px] border border-mr-divider bg-mr-surface-subtle/60 p-3 text-mr-ink-secondary leading-[1.55]">
            可以在这里讨论研究目标、是否需要 DeepFetch，或一起打磨第一问；左侧表单内容始终由你编辑。
          </div>
        ) : (
          turns.map((turn) => (
            <div key={turn.ref} className="space-y-1.5">
              <article className="rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/40 px-3 py-2 ml-4">
                <div className="text-[12px] font-semibold text-mr-ink-muted">
                  你 · 草稿 r{turn.basis_revision}
                </div>
                <p className="m-0 mt-0.5 whitespace-pre-wrap text-mr-ink leading-[1.5]">
                  {turn.user_content}
                </p>
              </article>
              <article className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/65 px-3 py-2 mr-2">
                <div className="text-[12px] font-semibold text-mr-ink-muted">
                  研究助手
                  {turn.basis_hash !== creation?.quest_draft.hash
                    ? " · 基于旧版草稿"
                    : ""}
                </div>
                <div className="mt-0.5 text-mr-ink leading-[1.55]">
                  <IntentTurnReply
                    initializationId={creation!.initialization_id}
                    turn={turn}
                    onSettled={onReplySettled}
                  />
                </div>
              </article>
            </div>
          ))
        )}

        {pendingMessage ? (
          <div className="space-y-1.5">
            <article className="rounded-[10px] border border-mr-accent-border bg-mr-accent-soft/40 px-3 py-2 ml-4">
              <div className="text-[12px] font-semibold text-mr-ink-muted">你</div>
              <p className="m-0 mt-0.5 whitespace-pre-wrap text-mr-ink">
                {pendingMessage}
              </p>
            </article>
            <article className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle/65 px-3 py-2 mr-2 text-mr-ink-muted">
              正在准备回复…
            </article>
          </div>
        ) : null}
      </div>

      <div className="shrink-0 border-t border-mr-divider p-3 space-y-1.5 bg-mr-surface-subtle/40">
        <div className="flex items-end gap-1.5">
          <Textarea
            aria-label="在 Quest Drafting Session 中发消息"
            rows={2}
            value={value}
            disabled={disabled || switching}
            placeholder="输入想法或问题…（/new 开启新会话）"
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing &&
                value.trim()
              ) {
                e.preventDefault();
                onSubmit();
              }
            }}
            className="flex-1 text-[12px]"
          />
          <Button
            variant="primary"
            size="icon"
            aria-label="发送消息"
            disabled={disabled || switching || !value.trim()}
            onClick={onSubmit}
          >
            {switching ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : (
              <ArrowUp className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>
        </div>
        <div className="text-[12px] text-mr-ink-muted">
          Enter 发送 · Shift+Enter 换行 · /new 新会话
        </div>
      </div>
    </div>
  );
}

function IntentTurnReply({
  initializationId,
  turn,
  onSettled,
}: {
  initializationId: string;
  turn: IntentSessionTurn;
  onSettled: () => void;
}) {
  const pending = ["queued", "running"].includes(turn.assistant_status);
  const preview = useReplyStream(
    pending
      ? `/api/v1/quest-initializations/${encodeURIComponent(initializationId)}/intent-session/turns/${encodeURIComponent(turn.ref)}/stream`
      : null,
    onSettled,
  );
  const content =
    pending && preview?.text ? preview.text : turn.assistant_content;
  return (
    <span className="whitespace-pre-wrap">
      {content ||
        (turn.reason
          ? `助手暂不可用（${turn.reason.code}）`
          : "正在准备回复…")}
      {pending && content ? (
        <span role="status" className="text-mr-ink-muted">
          {" "}
          · 正在回复…
        </span>
      ) : null}
    </span>
  );
}
