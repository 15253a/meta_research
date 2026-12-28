import type {
  HumanRequestItem,
  PublicSnapshot,
  QuestCompletionView,
  UserPreferences,
} from "@/api";

export type HumanRequestKind = HumanRequestItem["kind"];
import type { HostResourceSample } from "@/hostResourcesTypes";
import type { ResearchOverviewData } from "@/researchOverviewApi";
import type {
  AuthoritativeBlock,
  QuestCompletionStateSummary,
} from "@/runtimeAlerts";
import type { RuntimeStatus } from "@/runtimeStatusApi";
import type { TimelineQuest } from "@/timelineHistoryApi";
import type { TimelineSummaryNode } from "@/timelineSummaries";
import type { StageKey } from "@/design-system/mr";

export type WorkbenchNavId = "home" | "overview" | "tree" | "library" | "writing";

export type LibraryEntryKey =
  | "questions"
  | "baselines"
  | "datasets"
  | "literature"
  | "human"
  | "environments";

export type SettingsTabId =
  | "account"
  | "runtime"
  | "sources"
  | "mcp"
  | "control"
  | "preferences";

export type WorkbenchRoute = {
  nav: WorkbenchNavId;
  questRef: string | null;
  stage: StageKey | null;
  treeNodeRef: string | null;
  treeInspector: "evidence" | "history" | null;
  manualParentRef: string | null;
  humanRequestKind: HumanRequestKind | "all" | null;
  creationMode: "current" | "new" | null;
  companionFocused: boolean;
  settingsOpen: boolean;
  settingsTab: SettingsTabId;
  libraryEntry: LibraryEntryKey | null;
  librarySearch: string | null;
};

export type WorkbenchToast = {
  id: string;
  tone: "neutral" | "committed" | "caution" | "blocker";
  message: string;
};

export type ToastHandler = (
  message: string,
  tone?: WorkbenchToast["tone"],
) => void;

export type AuthoritativeBlockState = {
  pendingByBlockId: Record<string, string>;
  submittedBlockGens: Record<string, string>;
  notice: { tone: "neutral" | "caution" | "blocker"; message: string } | null;
  isCardLocked: (blockId: string, generation: number) => boolean;
  isActionPending: (blockId: string, action: string) => boolean;
  handleAction: (block: AuthoritativeBlock, action: string) => Promise<void>;
  clearNotice: () => void;
};

export type QuestCompletionState = {
  completion: QuestCompletionView | null;
  isArchived: boolean;
  phaseSummary: QuestCompletionStateSummary | null;
  loading: boolean;
  submitting: boolean;
  error: string | null;
  openConfirmation: () => Promise<void>;
  submitDecision: (
    decision: "confirmed" | "rejected",
    options?: { reason?: string; acknowledgePendingGuidance?: boolean },
  ) => Promise<void>;
  refresh: () => Promise<void>;
};

export type WorkbenchData = {
  status: RuntimeStatus | null;
  statusError: boolean;
  snapshot: PublicSnapshot | null;
  projectionError: string | null;
  projectionUpdating: boolean;
  overview: ResearchOverviewData | null;
  overviewLoading: boolean;
  overviewError: string | null;
  timelineSummaries: {
    questRef: string | null;
    revision: number;
    observedAt: number;
    nodes: Record<string, TimelineSummaryNode>;
    error: boolean;
  };
  timelineHistory: {
    quests: TimelineQuest[];
    loading: boolean;
    error: boolean;
    questions: import("@/api").ResearchLibraryItem[];
    questionsLoading: boolean;
    questionsError: boolean;
    historicalOverview: ResearchOverviewData | null;
    historicalOverviewLoading: boolean;
    historicalOverviewError: boolean;
    refresh: () => void;
  };
  sseConnected: boolean;
  preferences: UserPreferences;
  preferencesSaving: boolean;
  updatePreferences: (patch: Partial<UserPreferences>) => Promise<void>;
  hostResources: HostResourceSample | null;
  hostResourcesLoading: boolean;
  hostResourcesError: string | null;
  refreshHostResources: () => Promise<void>;
  activeQuestRef: string | null;
  activeQuestTitle: string;
  refreshAll: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  reloadSnapshot: () => Promise<void>;
  refreshOverview: () => void;
  refreshRevision: number;
};

/* ── Six Zero-Overlap Feature Module Props Contracts ──────────────── */

export type HomeHallWorkspaceProps = {
  data: WorkbenchData;
  blocks: AuthoritativeBlockState;
  completion: QuestCompletionState;
  stillMotion: boolean;
  onEnterOverview: (questRef?: string | null) => void;
  onOpenCreation: (mode: "current" | "new") => void;
  onOpenHumanRequests: (kind?: HumanRequestKind | "all") => void;
  onOpenCompletionModal: () => void;
  onOpenSettings: (tab?: SettingsTabId) => void;
  onNavigate: (nav: WorkbenchNavId) => void;
  onToast: ToastHandler;
};

export type OverviewWorkspaceProps = {
  data: WorkbenchData;
  blocks: AuthoritativeBlockState;
  completion: QuestCompletionState;
  stillMotion: boolean;
  selectedStage: StageKey | null;
  selectedQuestRef: string | null;
  onSelectQuestRef: (questRef: string | null) => void;
  onSelectStage: (stage: StageKey | null) => void;
  onOpenHumanRequests: (kind?: HumanRequestKind | "all") => void;
  onOpenCompletionModal: () => void;
  onOpenLibrary: (entry?: LibraryEntryKey, search?: string) => void;
  onOpenQuestionTree: (questionRef?: string) => void;
  onOpenCreation: (mode: "current" | "new") => void;
  onToast: ToastHandler;
};

export type QuestionTreeWorkspaceProps = {
  data: WorkbenchData;
  stillMotion: boolean;
  selectedNodeRef: string | null;
  inspectorTab: "evidence" | "history" | null;
  manualParentRef: string | null;
  onSelectNode: (
    ref: string | null,
    inspector?: "evidence" | "history" | null,
  ) => void;
  onOpenManualCreation: (parentRef: string | null) => void;
  onDiscussWithCompanion: (questionRef: string, questionTitle?: string) => void;
  onBackToOverview: () => void;
  onToast: ToastHandler;
};

export type ResearchLibraryWorkspaceProps = {
  data: WorkbenchData;
  initialEntry?: LibraryEntryKey | null;
  initialSearch?: string | null;
  onClose?: () => void;
  onToast: ToastHandler;
};

export type WritingWorkspaceProps = {
  data: WorkbenchData;
  stillMotion: boolean;
  onSentToCompanion?: () => void;
  onToast: ToastHandler;
};

export type CompanionWorkspaceProps = {
  data: WorkbenchData;
  stillMotion: boolean;
  activeNav: WorkbenchNavId;
  focusedQuestionRef: string | null;
  focusedQuestionTitle: string | null;
  onClearFocusedQuestion: () => void;
  onOpenHumanRequests: (kind?: HumanRequestKind | "all") => void;
  onCollapse?: () => void;
  onToast: ToastHandler;
};

export type HumanRequestModalProps = {
  open: boolean;
  initialKind: HumanRequestKind | "all" | null;
  data: WorkbenchData;
  onOpenChange: (open: boolean) => void;
  onToast: ToastHandler;
};

export type QuestCreationModalProps = {
  open: boolean;
  mode: "current" | "new";
  data: WorkbenchData;
  stillMotion: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenSettings: (tab?: SettingsTabId) => void;
  onCreated: () => void;
  onToast: ToastHandler;
};

export type SettingsCenterModalProps = {
  open: boolean;
  initialTab?: SettingsTabId;
  data: WorkbenchData;
  stillMotion: boolean;
  onToggleStillMotion: () => void;
  onOpenChange: (open: boolean) => void;
  onToast: ToastHandler;
};
