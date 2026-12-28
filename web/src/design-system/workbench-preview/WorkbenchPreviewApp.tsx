import * as React from "react";
import {
  Activity,
  BellDot,
  BookOpen,
  ChevronDown,
  Columns3,
  FilePenLine,
  FlaskConical,
  GitFork,
  Home,
  LayoutDashboard,
  Pause,
  Play,
  Plus,
  Settings,
  Snowflake,
  Sparkles,
} from "lucide-react";
import type { QuestCompletionView } from "@/api";
import type { AuthoritativeBlock } from "@/runtimeAlerts";
import {
  Badge,
  Button,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/design-system/ui";
import {
  createBlockCardLockController,
  MetaTrace,
  type StageKey,
  type SteeringSubmission,
} from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  buildQuestionTreeForScenario,
  buildScenarioData,
  PREVIEW_INITIALIZATION_DRAFTS,
  PREVIEW_QUEST_CATALOG,
  PREVIEW_SCENARIOS,
  type PreviewHumanRequestRecord,
  type PreviewQuestCatalogItem,
  type PreviewQuestionTreeData,
  type PreviewQuestionTreeNode,
  type PreviewScenarioData,
  type PreviewScenarioId,
  type PreviewStageNodeData,
} from "./scenarios";
import { HomeHallView } from "./components/HomeHallView";
import { QuestionTreeView } from "./components/QuestionTreeView";
import { ResearchLibraryView } from "./components/ResearchLibraryView";
import {
  buildResearchLibraryForScenario,
  type PreviewCustodyAssetVersion,
  type PreviewResearchLibraryData,
} from "./libraryFixtures";
import { WritingStudioView } from "./components/WritingStudioView";
import {
  buildCompanionSessionsForScenario,
  buildWritingStudioForScenario,
  isSecondaryWorkspacePath,
  type PreviewWritingStudioData,
} from "./writingFixtures";
import { formatByteSize } from "@/design-system/mr";
import {
  QuestCreationModal,
  type QuestCreationPresetMode,
} from "./components/QuestCreationModal";
import { TopCommandBand } from "./components/TopCommandBand";
import { ResearchTimelinePane } from "./components/ResearchTimelinePane";
import { LiveStreamPane } from "./components/LiveStreamPane";
import { CompanionPane } from "./components/CompanionPane";
import { ProgramLogShell } from "./components/ProgramLogShell";
import { HumanRequestModal } from "./components/HumanRequestModal";
import {
  EmptyOnboardingView,
  GoalHistoryDialog,
  QuestCompletionModal,
  QuestionOverviewDialog,
  StageResultDialog,
} from "./components/WorkbenchDialogs";
import { SettingsCenterModal } from "./components/SettingsCenterModal";
import {
  HostMonitorPopover,
  INITIAL_HOST_SAMPLE,
  type HostMonitorSample,
} from "./components/HostMonitorPopover";

type TopNavId = "home" | "overview" | "tree" | "library" | "writing" | "settings";

const TOP_NAV_ITEMS: Array<{
  id: TopNavId;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "home", label: "主页", icon: Home },
  { id: "overview", label: "总览", icon: LayoutDashboard },
  { id: "tree", label: "问题树", icon: GitFork },
  { id: "library", label: "研究资料", icon: BookOpen },
  { id: "writing", label: "写作", icon: FilePenLine },
  { id: "settings", label: "系统配置", icon: Settings },
];

type PaneKey = "timeline" | "stream" | "companion";

export function WorkbenchPreviewApp() {
  const [scenarioId, setScenarioId] = React.useState<PreviewScenarioId>("active");
  const [scenarioData, setScenarioData] = React.useState<PreviewScenarioData>(() =>
    buildScenarioData("active"),
  );
  const [questionTreeData, setQuestionTreeData] =
    React.useState<PreviewQuestionTreeData>(() =>
      buildQuestionTreeForScenario("active"),
    );
  const [libraryData, setLibraryData] =
    React.useState<PreviewResearchLibraryData>(() =>
      buildResearchLibraryForScenario("active"),
    );
  const [writingData, setWritingData] =
    React.useState<PreviewWritingStudioData>(() =>
      buildWritingStudioForScenario("active"),
    );
  const [libraryFocusQuestionRef, setLibraryFocusQuestionRef] =
    React.useState<string | null>(null);
  const [treeFocusQuestionRef, setTreeFocusQuestionRef] =
    React.useState<string | null>(null);
  const [companionSteeringNonce, setCompanionSteeringNonce] =
    React.useState<number>(0);
  const [companionInjectedRef, setCompanionInjectedRef] = React.useState<{
    id: string;
    citation: string;
    title: string;
  } | null>(null);

  // Runtime interaction states
  const [isPaused, setIsPaused] = React.useState(false);
  const [stillMotion, setStillMotion] = React.useState(false);
  const [outputLanguage, setOutputLanguage] = React.useState<"zh" | "en">("zh");
  const [elapsedSeconds, setElapsedSeconds] = React.useState(
    () => buildScenarioData("active").elapsedSeconds,
  );

  // Selection & navigation states
  const [activeNav, setActiveNav] = React.useState<TopNavId>("overview");
  const [questCreationOpen, setQuestCreationOpen] = React.useState(false);
  const [questCreationMode, setQuestCreationMode] =
    React.useState<QuestCreationPresetMode>("fresh");
  const [selectedStage, setSelectedStage] = React.useState<StageKey>("bundle");
  const [selectedSessionRef, setSelectedSessionRef] =
    React.useState<string>("sess_c2_bundle");

  // 3-column independent visibility & draggable split ratios
  const [visiblePanes, setVisiblePanes] = React.useState<Record<PaneKey, boolean>>({
    timeline: true,
    stream: true,
    companion: true,
  });
  // Full-height right Companion width percentage of the workspace area
  const [companionWidthPct, setCompanionWidthPct] = React.useState<number>(29);
  // Inner Timeline vs Stream split percentage inside the main research column
  const [timelineSharePct, setTimelineSharePct] = React.useState<number>(47);

  const outerSplitRef = React.useRef<HTMLDivElement | null>(null);
  const innerSplitRef = React.useRef<HTMLDivElement | null>(null);

  // Modals & Drawers
  const [goalDialogOpen, setGoalDialogOpen] = React.useState(false);
  const [questionOverviewOpen, setQuestionOverviewOpen] = React.useState(false);
  const [settingsOpen, setSettingsOpen] = React.useState(false);
  const [monitorOpen, setMonitorOpen] = React.useState(false);
  const [hostSample, setHostSample] = React.useState<HostMonitorSample>(INITIAL_HOST_SAMPLE);
  const [hostRefreshing, setHostRefreshing] = React.useState(false);

  const handleRefreshHostMonitor = React.useCallback(() => {
    setHostRefreshing(true);
    window.setTimeout(() => {
      const now = new Date();
      const timeStr = now.toLocaleTimeString("zh-CN", { hour12: false });
      setHostSample((prev) => ({
        ...prev,
        observedAtLabel: timeStr,
        cpuPercent: Number((34 + Math.random() * 10).toFixed(1)),
        gpus: prev.gpus.map((g, idx) =>
          idx === 0
            ? {
                ...g,
                utilizationPercent: Number((39 + Math.random() * 9).toFixed(1)),
              }
            : g,
        ),
      }));
      setHostRefreshing(false);
    }, 320);
  }, []);
  const [stageResultData, setStageResultData] =
    React.useState<PreviewStageNodeData | null>(null);
  const [humanModalOpen, setHumanModalOpen] = React.useState(false);
  const [humanModalRequestRef, setHumanModalRequestRef] = React.useState<
    string | null
  >(null);
  const [humanModalShowAllList, setHumanModalShowAllList] = React.useState(false);
  const [completionModalOpen, setCompletionModalOpen] = React.useState(false);

  // Authoritative block whole-card lock & 409 demo switch
  const blockLockController = React.useMemo(
    () => createBlockCardLockController(),
    [],
  );
  const [simulateConflict409, setSimulateConflict409] = React.useState(false);

  // Lightweight toast notification
  const [toastMessage, setToastMessage] = React.useState<string | null>(null);
  const toastTimerRef = React.useRef<number | null>(null);

  const showToast = React.useCallback((message: string) => {
    setToastMessage(message);
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToastMessage(null);
    }, 3800);
  }, []);

  React.useEffect(() => {
    return () => {
      if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    };
  }, []);

  React.useEffect(() => {
    document.documentElement.dataset.researchMotion = stillMotion
      ? "still"
      : "enabled";
  }, [stillMotion]);

  const switchScenario = React.useCallback(
    (nextId: PreviewScenarioId) => {
      const nextData = buildScenarioData(nextId);
      setScenarioId(nextId);
      setScenarioData(nextData);
      setQuestionTreeData(buildQuestionTreeForScenario(nextId));
      setLibraryData(buildResearchLibraryForScenario(nextId));
      setWritingData(buildWritingStudioForScenario(nextId));
      setIsPaused(false);
      setElapsedSeconds(nextData.elapsedSeconds);
      setSelectedStage(nextData.activeStage);
      setSelectedSessionRef(nextData.defaultSessionRef);
      setActiveNav("overview");
      setHumanModalOpen(false);
      setCompletionModalOpen(false);
      setQuestionOverviewOpen(false);
      setStageResultData(null);
      setSimulateConflict409(false);
      const label =
        PREVIEW_SCENARIOS.find((s) => s.id === nextId)?.label ?? nextId;
      showToast(`已切换预览场景：${label}`);
    },
    [showToast],
  );

  React.useEffect(() => {
    if (!scenarioData.isLiveRunning || isPaused || stillMotion) return;
    const timer = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [scenarioData.isLiveRunning, isPaused, stillMotion]);

  const openHumanRequests = React.useMemo(
    () => scenarioData.humanRequests.filter((r) => r.item.status === "open"),
    [scenarioData.humanRequests],
  );

  // Reflect live state mutations on the currently loaded quest inside the Home Hall catalog
  const liveQuestCatalog = React.useMemo<PreviewQuestCatalogItem[]>(() => {
    return PREVIEW_QUEST_CATALOG.map((item) => {
      if (item.scenarioId !== scenarioId) return item;
      const openCount = openHumanRequests.length;
      const isNowEnded = scenarioData.completionView?.status === "ended";
      const isNowUnblocked =
        item.status === "authoritative_block" &&
        scenarioData.authoritativeBlocks.length === 0;
      const nextStatus = isNowEnded
        ? "ended"
        : isPaused
          ? "paused"
          : isNowUnblocked
            ? "running"
            : item.status;
      return {
        ...item,
        status: nextStatus,
        pendingHumanRequests: openCount,
        pendingRequestHint:
          isNowEnded || (openCount === 0 && nextStatus === "running")
            ? undefined
            : item.pendingRequestHint,
        cycleLabel: scenarioData.activeCycleLabel || item.cycleLabel,
      };
    });
  }, [scenarioId, openHumanRequests.length, scenarioData, isPaused]);

  const handleOpenQuestFromHall = React.useCallback(
    (quest: PreviewQuestCatalogItem) => {
      if (quest.scenarioId === scenarioId) {
        setActiveNav("overview");
        showToast(`已进入工作台：${quest.title}`);
        return;
      }
      const nextData = buildScenarioData(quest.scenarioId);
      setScenarioId(quest.scenarioId);
      setScenarioData(nextData);
      setQuestionTreeData(buildQuestionTreeForScenario(quest.scenarioId));
      setLibraryData(buildResearchLibraryForScenario(quest.scenarioId));
      setWritingData(buildWritingStudioForScenario(quest.scenarioId));
      setIsPaused(false);
      setElapsedSeconds(nextData.elapsedSeconds);
      setSelectedStage(nextData.activeStage);
      setSelectedSessionRef(nextData.defaultSessionRef);
      setActiveNav("overview");
      setHumanModalOpen(false);
      setCompletionModalOpen(false);
      setQuestionOverviewOpen(false);
      setStageResultData(null);
      setSimulateConflict409(false);
      showToast(`已切换到项目「${quest.title}」并进入总览`);
    },
    [scenarioId, showToast],
  );

  const handleOpenNewQuestFlow = React.useCallback(
    (tab: "new" | "draft") => {
      setQuestCreationMode(tab === "draft" ? "draft_ready" : "fresh");
      setQuestCreationOpen(true);
    },
    [],
  );

  const handlePruneOrRestoreQuestion = React.useCallback(
    (
      action: "prune" | "restore",
      node: PreviewQuestionTreeNode,
      reason: string,
    ) => {
      const nowLabel = new Date().toLocaleTimeString("zh-CN", {
        hour12: false,
      });
      setQuestionTreeData((prev) => {
        const affectedSet = new Set<string>([node.questionRef]);
        if (action === "prune") {
          let changed = true;
          while (changed) {
            changed = false;
            for (const candidate of prev.nodes) {
              if (
                candidate.parentQuestionRef &&
                affectedSet.has(candidate.parentQuestionRef) &&
                !affectedSet.has(candidate.questionRef)
              ) {
                affectedSet.add(candidate.questionRef);
                changed = true;
              }
            }
          }
        }
        const affectedRefs = Array.from(affectedSet);
        const recRef = `${action === "prune" ? "prn" : "rst"}_${Date.now().toString(36)}`;
        const rcptRef = `rcpt_rg_${action}_${Date.now().toString(36)}`;
        const nextStatus: "active" | "pruned" =
          action === "prune" ? "pruned" : "active";

        return {
          ...prev,
          graphRevision: prev.graphRevision + 1,
          nodes: prev.nodes.map((item) => {
            if (!affectedSet.has(item.questionRef)) return item;
            const nextRev = item.lifecycleRevision + 1;
            return {
              ...item,
              lifecycleStatus: nextStatus,
              lifecycleRevision: nextRev,
              history: [
                ...item.history,
                {
                  action,
                  lifecycleRevision: nextRev,
                  status: nextStatus,
                  recordRef: recRef,
                  receiptRef: rcptRef,
                  recordedAt: `今天 ${nowLabel}`,
                  affectedQuestionRefs: affectedRefs,
                  note: reason,
                },
              ],
            };
          }),
        };
      });
      showToast(
        action === "prune"
          ? `已剪枝移出「${node.title}」（历史证据完整保留，随时可恢复）。`
          : `已恢复保留「${node.title}」，可重新纳入后续轮次。`,
      );
    },
    [showToast],
  );

  const handleCreateChildQuestion = React.useCallback(
    (
      parent: PreviewQuestionTreeNode,
      payload: {
        title: string;
        objective: string;
        completionCriteria: string;
        background: string;
        scopeAndConstraints: string;
        useDeepFetch: boolean;
      },
    ) => {
      const nowLabel = new Date().toLocaleTimeString("zh-CN", {
        hour12: false,
      });
      const newRef = `q_${Date.now().toString(36).slice(-6)}`;
      const newNode: PreviewQuestionTreeNode = {
        questionRef: newRef,
        questRef: parent.questRef,
        parentQuestionRef: parent.questionRef,
        title: payload.title,
        objective: payload.objective,
        completionCriteria: payload.completionCriteria,
        background: payload.background,
        scopeAndConstraints: payload.scopeAndConstraints,
        lifecycleStatus: "active",
        lifecycleRevision: 1,
        contentRef: `qc_${newRef}_v1`,
        questionReceiptRef: `rcpt_rg_${newRef}`,
        schemaRef: "meta-research/question/v1",
        cycleBinding: { status: "not_bound" },
        furthestAcceptedResult: null,
        relatedHumanRequestRefs: [],
        evidence: {
          status: "absent",
          reasonCode: "question_context_pack_not_bound",
          questEvidenceRoleCount: 5,
        },
        history: [
          {
            action: "accepted",
            lifecycleRevision: 1,
            status: "active",
            recordRef: newRef,
            receiptRef: `rcpt_rg_${newRef}`,
            recordedAt: `今天 ${nowLabel}`,
            affectedQuestionRefs: [newRef],
            note: payload.useDeepFetch
              ? `手动新建于 ${parent.questionRef} 下方（附带 DeepFetch 文献深检偏好）。`
              : `手动新建于 ${parent.questionRef} 下方（显式豁免文献深检并直接立项）。`,
          },
        ],
      };

      setQuestionTreeData((prev) => ({
        ...prev,
        graphRevision: prev.graphRevision + 1,
        nodes: [...prev.nodes, newNode],
      }));
      showToast(`已正式新建子问题「${payload.title}」并挂接至问题树。`);
    },
    [showToast],
  );

  // Drag splitter between Left Main Research Area and Full-Height Right Companion
  const startCompanionDrag = (event: React.MouseEvent) => {
    event.preventDefault();
    const container = outerSplitRef.current;
    if (!container) return;
    const width = container.getBoundingClientRect().width;
    if (width <= 0) return;

    const startX = event.clientX;
    const startPct = companionWidthPct;

    const onMove = (e: MouseEvent) => {
      const deltaPct = ((startX - e.clientX) / width) * 100;
      const next = Math.max(22, Math.min(44, startPct + deltaPct));
      setCompanionWidthPct(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  // Drag splitter between Timeline and LiveStream inside Main Research Area
  const startInnerSplitDrag = (event: React.MouseEvent) => {
    event.preventDefault();
    const container = innerSplitRef.current;
    if (!container) return;
    const width = container.getBoundingClientRect().width;
    if (width <= 0) return;

    const startX = event.clientX;
    const startPct = timelineSharePct;

    const onMove = (e: MouseEvent) => {
      const deltaPct = ((e.clientX - startX) / width) * 100;
      const next = Math.max(28, Math.min(68, startPct + deltaPct));
      setTimelineSharePct(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const togglePane = (key: PaneKey) => {
    setVisiblePanes((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const handleSelectStageFromBand = (stage: StageKey) => {
    setSelectedStage(stage);
    const matched = scenarioData.sessions.find(
      (s) => s.kind === "stage" && s.stage === stage,
    );
    if (matched) {
      setSelectedSessionRef(matched.sessionRef);
    }
  };

  const handleInspectStageFromBand = (stage: StageKey) => {
    const cycles = scenarioData.timelineQuestions[0]?.cycles ?? [];
    const currentCycle = cycles[cycles.length - 1];
    const found = currentCycle?.stages.find((s) => s.stage === stage);
    if (found) {
      setStageResultData(found);
    }
  };

  const handleOpenHumanModal = (requestRef?: string, showAll = false) => {
    const targetRef =
      requestRef ??
      openHumanRequests[0]?.item.request_ref ??
      scenarioData.humanRequests[0]?.item.request_ref ??
      null;
    setHumanModalRequestRef(targetRef);
    setHumanModalShowAllList(showAll);
    setHumanModalOpen(true);
  };

  const handleResolveHumanRequest = (
    requestRef: string,
    decision: "satisfied" | "declined" | "deferred",
    note: string,
    extraSummary?: string,
  ) => {
    if (decision === "deferred") {
      setHumanModalOpen(false);
      showToast("已标记为稍后处理，请求与备注草稿保留。");
      return;
    }

    setScenarioData((prev) => {
      const updatedRequests: PreviewHumanRequestRecord[] = prev.humanRequests.map(
        (rec) => {
          if (rec.item.request_ref !== requestRef) return rec;
          return {
            ...rec,
            item: {
              ...rec.item,
              status: decision,
            },
            historicalReply: {
              decidedAt: "刚刚",
              decisionLabel:
                decision === "satisfied" ? "已同意并生效" : "已拒绝（改走替代方案）",
              humanNote: note || "未附额外备注。",
              evaluationSummary:
                extraSummary ??
                (decision === "satisfied"
                  ? "人类回应已记录并同步交回研究推进主干。"
                  : "已拒绝该次请求，研究团队将依据你的说明改用安全替代方案。"),
            },
          };
        },
      );
      return { ...prev, humanRequests: updatedRequests };
    });

    showToast(
      extraSummary ??
        (decision === "satisfied"
          ? "回应已提交并生效，研究流程已恢复推进。"
          : "已记录拒绝意见，研究团队将改用安全替代方案。"),
    );
  };

  const handleResolveAuthoritativeBlock = async (
    block: AuthoritativeBlock,
    action: string,
  ) => {
    await new Promise((resolve) => window.setTimeout(resolve, 650));
    if (simulateConflict409) {
      const err = new Error("generation_conflict") as Error & {
        httpStatus?: number;
      };
      err.httpStatus = 409;
      throw err;
    }
    window.setTimeout(() => {
      setScenarioData((prev) => ({
        ...prev,
        authoritativeBlocks: prev.authoritativeBlocks.filter(
          (b) => b.block_id !== block.block_id,
        ),
        isLiveRunning: true,
        liveHeadline: "权威阻塞已解除 · 正在恢复执行与证据推进",
        stages: prev.stages.map((s) =>
          s.stage === "bundle"
            ? { ...s, status: "running", caption: "已人工解除阻塞 · 恢复推进中" }
            : s,
        ),
      }));
      showToast(`已执行「${action}」，阻塞解除并恢复研究运行。`);
    }, 900);
  };

  const handleCompletionDecision = async (
    decision: "confirmed" | "rejected",
    ackPending: boolean,
  ) => {
    if (!scenarioData.completionView) return;

    if (decision === "rejected") {
      await new Promise((resolve) => window.setTimeout(resolve, 450));
      const nextView: QuestCompletionView = {
        ...scenarioData.completionView,
        status: "rejected",
        human_confirmation: {
          ...scenarioData.completionView.human_confirmation,
          status: "rejected",
          decision: { decision: "rejected" },
        },
      };
      setScenarioData((prev) => ({
        ...prev,
        completionView: nextView,
        liveHeadline: "已退回继续研究 · 等待重新评估新收到指导",
      }));
      showToast("已选择暂不结题，研究将继续结合新指导重新评估。");
      return;
    }

    const verifyingView: QuestCompletionView = {
      ...scenarioData.completionView,
      status: "human_confirmed",
      human_confirmation: {
        ...scenarioData.completionView.human_confirmation,
        status: "confirmed",
        decision: { decision: "confirmed" },
      },
    };
    setScenarioData((prev) => ({ ...prev, completionView: verifyingView }));
    await new Promise((resolve) => window.setTimeout(resolve, 700));

    const endedView: QuestCompletionView = {
      ...verifyingView,
      status: "ended",
      quest: { ...verifyingView.quest, status: "ended" },
      domain_acceptance: { status: "accepted", completion_ref: "comp_01j9ke88" },
    };
    setScenarioData((prev) => ({
      ...prev,
      completionView: endedView,
      activeCycleLabel: "第 2 轮 · 已归档",
      liveHeadline: "项目已确认结题并归档 · 可随时下载交付原件",
      stages: prev.stages.map((s) => ({ ...s, status: "completed" })),
    }));
    showToast(
      ackPending
        ? "已在知晓待处理指导的前提下确认结题并归档交付物。"
        : "已确认交付并正式结束归档本项目。",
    );
  };

  const handleSendGuidance = (submission: SteeringSubmission) => {
    const nowLabel = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    setLibraryData((prev) => {
      if (!prev.questRef) return prev;
      const nextMaterials = [...prev.workMaterials];
      let nextAliasIndex = nextMaterials.length + 1;
      for (const m of submission.materials) {
        nextMaterials.unshift({
          referenceRef: `wm_ref_${Date.now().toString(36)}_${nextAliasIndex}`,
          alias: `M${nextAliasIndex}`,
          displayName: m.label.split(/[\\/]/).filter(Boolean).pop() ?? m.label,
          kind: m.kind === "upload" ? "upload" : "directory",
          absolutePath: m.kind === "upload" ? `<quest>/uploaded-materials/${m.label}` : m.label,
          description: submission.text || "通过右侧「指导与材料」面板附带的研究材料。",
          readState: "not_read",
          visibleToAgents: !submission.hideFromAgents,
          availability: "available",
          hostLabel: "lab-a100-node01 · Linux x86_64 · research",
          registeredAt: `今天 ${nowLabel}`,
        });
        nextAliasIndex += 1;
      }
      const newConstraintRef = `soft_constraint_${Date.now().toString(36).slice(-6)}`;
      const newReaderId = `cnt_${newConstraintRef}`;
      const newText = submission.text || "补充研究材料";
      return {
        ...prev,
        workMaterials: nextMaterials,
        humanItems: [
          {
            kind: "HumanGuidance",
            ref: newConstraintRef,
            constraintRef: newConstraintRef,
            title: newText.slice(0, 64),
            summary: newText,
            strength: submission.strength,
            scopeKind: submission.scope,
            scopeLabel: submission.scopeLabel,
            status: "active",
            createdAt: `今天 ${nowLabel}`,
            readerId: newReaderId,
            treatments: [],
            searchableText: `${newText} ${submission.scopeLabel}`,
          },
          ...prev.humanItems,
        ],
        contents: {
          ...prev.contents,
          [newReaderId]: {
            id: newReaderId,
            kind: "structured_json",
            title: `正式指导 · ${newText.slice(0, 42)}`,
            sourceRef: newConstraintRef,
            recordKindLabel: "正式主动指导",
            badges: [
              { label: "有效", tone: "committed" },
              { label: `力度 ${submission.strength}`, tone: "accent" },
              { label: submission.scopeLabel, tone: "neutral" },
            ],
            sections: [{ heading: "正式指导原文", body: newText }],
            citationLabel: `正式指导 ${newConstraintRef}`,
            rawJson: {
              constraint_ref: newConstraintRef,
              meaning: "formally_submitted_guidance",
              strength: submission.strength,
              scope: submission.scope,
              text: newText,
            },
          },
        },
      };
    });
    showToast(
      `已直接发给研究 Agent（力度 ${submission.strength} · ${submission.scopeLabel}${
        submission.materials.length > 0 ? ` · 附 ${submission.materials.length} 项材料` : ""
      }），并同步归档至「研究资料 → 人类输入」。`,
    );
  };

  const handleToggleWorkMaterialVisibility = React.useCallback(
    (referenceRef: string) => {
      let nextVisible = true;
      let alias = "";
      setLibraryData((prev) => ({
        ...prev,
        workMaterials: prev.workMaterials.map((m) => {
          if (m.referenceRef !== referenceRef) return m;
          nextVisible = !m.visibleToAgents;
          alias = m.alias;
          return { ...m, visibleToAgents: nextVisible };
        }),
      }));
      showToast(
        nextVisible
          ? `已恢复 ${alias} 对研究团队可见（编号保持 ${alias} 不变）。`
          : `已将 ${alias} 设为仅人类留存、对研究团队隐藏（编号保持 ${alias} 不变）。`,
      );
    },
    [showToast],
  );

  const handleUpdateCustodyAssets = React.useCallback(
    (updater: (prev: PreviewCustodyAssetVersion[]) => PreviewCustodyAssetVersion[]) => {
      setLibraryData((prev) => ({
        ...prev,
        custodyAssets: updater(prev.custodyAssets),
      }));
    },
    [],
  );

  const activeCycleSteeringTargets = React.useMemo(() => {
    if (scenarioId === "empty_onboarding") return [];
    const activeQuestion = scenarioData.timelineQuestions[0];
    const latestCycle =
      activeQuestion?.cycles[activeQuestion.cycles.length - 1] ?? null;
    const bundleStage = latestCycle?.stages.find((s) => s.stage === "bundle");
    const statusTextMap: Record<string, string> = {
      running: "运行中",
      committed: "已交付",
      pending: "待启动",
      semantic_barrier: "科学障碍",
      technical_blocker: "阻塞",
      paused: "已暂停",
      cancelled: "已取消",
    };
    return (bundleStage?.targets ?? []).map((t) => ({
      ref: t.targetRef,
      label: t.label,
      statusLabel: t.statusLabel ?? statusTextMap[t.canonicalStatus] ?? undefined,
    }));
  }, [scenarioId, scenarioData.timelineQuestions]);

  const currentScenarioMeta =
    PREVIEW_SCENARIOS.find((s) => s.id === scenarioId) ?? PREVIEW_SCENARIOS[0];
  const effectiveLive = scenarioData.isLiveRunning && !isPaused;
  const bothInnerVisible = visiblePanes.timeline && visiblePanes.stream;
  const neitherInnerVisible = !visiblePanes.timeline && !visiblePanes.stream;

  // P4 Writing is a dedicated wide-screen Codex workbench -> auto-hide global right CompanionPane (no 4-column stacking).
  const showGlobalCompanion = visiblePanes.companion && activeNav !== "writing";

  const sharedPrimaryDeliverables = React.useMemo(
    () => writingData.files.filter((f) => !isSecondaryWorkspacePath(f.path)),
    [writingData.files],
  );

  const sharedCompanionFilesForPane = React.useMemo(() => {
    if (sharedPrimaryDeliverables.length === 0) return scenarioData.companionFiles;
    return sharedPrimaryDeliverables.map((f) => ({
      id: `${f.workspace_ref}:${f.path}`,
      name: f.path,
      sizeLabel: typeof f.bytes === "number" ? formatByteSize(f.bytes) : "—",
      updatedAt: "共享目录",
      description: f.description,
    }));
  }, [sharedPrimaryDeliverables, scenarioData.companionFiles]);

  const companionSessionsForScenario = React.useMemo(
    () =>
      buildCompanionSessionsForScenario(
        scenarioId,
        scenarioData.companionMessages,
      ),
    [scenarioId, scenarioData.companionMessages],
  );

  return (
    <div
      data-testid="workbench-preview-root"
      data-scenario={scenarioId}
      className="flex h-screen w-full flex-col overflow-hidden text-mr-ink select-none sm:select-auto"
    >
      {/* ── Unified Minimal Top Glass Bar (~52px) ── */}
      <header className="mr-glass-bar shrink-0 mx-3 mt-2.5 rounded-[14px] h-[52px] px-3 flex items-center justify-between gap-2.5 min-w-0 z-20">
        {/* Left: MetaTrace Brand + Subtle Live Status Indicator (Goal now lives prominently in the workspace Goal Strip) */}
        <div className="flex items-center gap-2.5 min-w-0 flex-1">
          <div className="flex items-center gap-2 shrink-0 pr-1">
            <MetaTrace variant="signature" className="h-6 w-6" />
            <span className="text-[14px] leading-none font-semibold tracking-[-0.015em] text-mr-ink whitespace-nowrap">
              Meta Research
            </span>
          </div>

          <span aria-hidden="true" className="h-4 w-px bg-mr-divider shrink-0" />

          {activeNav === "home" ? (
            <div className="flex items-center gap-2 min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-mr-accent-soft px-2.5 py-0.5 text-[12px] font-semibold text-mr-accent-fg-soft shrink-0">
                项目大厅
              </span>
              <span className="text-[12px] text-mr-ink-secondary truncate mr-tabular">
                共 {liveQuestCatalog.length} 个研究项目 · {PREVIEW_INITIALIZATION_DRAFTS.length} 份未完成草稿
              </span>
            </div>
          ) : activeNav === "tree" ? (
            <div className="flex items-center gap-2 min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-mr-accent-soft px-2.5 py-0.5 text-[12px] font-semibold text-mr-accent-fg-soft shrink-0">
                问题树
              </span>
              <span className="text-[12px] text-mr-ink-secondary truncate mr-tabular">
                结构版本 r{questionTreeData.graphRevision} · 共 {questionTreeData.nodes.length} 个已接纳问题节点
              </span>
            </div>
          ) : activeNav === "library" ? (
            <div className="flex items-center gap-2 min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-mr-accent-soft px-2.5 py-0.5 text-[12px] font-semibold text-mr-accent-fg-soft shrink-0">
                研究资料
              </span>
              <span className="text-[12px] text-mr-ink-secondary truncate mr-tabular">
                {libraryData.questRef
                  ? `文献 ${libraryData.papers.length} · 方法 ${libraryData.baselines.length} · 数据集 ${libraryData.datasets.length} · 环境 ${libraryData.environments.length}`
                  : "尚未选定项目 · 可打开底层资产保管"}
              </span>
            </div>
          ) : activeNav === "writing" ? (
            <div className="flex items-center gap-2 min-w-0">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-mr-accent-soft px-2.5 py-0.5 text-[12px] font-semibold text-mr-accent-fg-soft shrink-0">
                写作
              </span>
              <span className="text-[12px] text-mr-ink-secondary truncate mr-tabular">
                {writingData.questRef
                  ? `${writingData.sessions.length} 个并行写作会话 · 共享文件夹 ${sharedPrimaryDeliverables.length} 份成稿`
                  : "尚未选定项目 · 请先从主页选择或新建研究项目"}
              </span>
            </div>
          ) : scenarioId === "empty_onboarding" ? (
            <span className="text-[13px] text-mr-ink-muted truncate">
              尚未设定当前研究项目
            </span>
          ) : (
            <div className="flex items-center gap-2 min-w-0">
              <span
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[12px] font-medium shrink-0",
                  isPaused
                    ? "bg-mr-caution-bg text-mr-caution-fg"
                    : effectiveLive
                      ? "bg-mr-running-bg text-mr-running-fg"
                      : "bg-mr-surface-muted text-mr-ink-secondary",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "inline-block h-1.5 w-1.5 rounded-full",
                    isPaused
                      ? "bg-mr-caution-fg"
                      : effectiveLive
                        ? "bg-[#159987]"
                        : "bg-mr-ink-muted",
                  )}
                />
                <span>
                  {isPaused
                    ? "研究已暂停"
                    : effectiveLive
                      ? "研究自主推进中"
                      : "本地记录已连接"}
                </span>
              </span>
              <span className="hidden xl:inline text-[12px] text-mr-ink-muted truncate">
                {scenarioData.liveHeadline}
              </span>
            </div>
          )}
        </div>

        {/* Right Controls */}
        <div className="flex items-center gap-1.5 shrink-0">
          {activeNav !== "home" && scenarioId !== "empty_onboarding" ? (
            <Button
              variant={isPaused ? "caution" : "outline"}
              size="sm"
              onClick={() => {
                setIsPaused((prev) => {
                  const next = !prev;
                  showToast(
                    next
                      ? "已暂停研究自动推进；页面保持只读观察。"
                      : "已恢复研究推进。",
                  );
                  return next;
                });
              }}
              data-testid="pause-resume-btn"
              className="h-8 px-2.5 gap-1.5"
            >
              <span
                aria-hidden="true"
                className={cn(
                  "inline-block h-2 w-2 rounded-full shrink-0",
                  isPaused
                    ? "bg-white"
                    : effectiveLive
                      ? "bg-[#159987]"
                      : "bg-mr-committed-fg",
                )}
              />
              {isPaused ? (
                <>
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>恢复研究</span>
                </>
              ) : (
                <>
                  <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>暂停研究</span>
                </>
              )}
            </Button>
          ) : null}

          <Button
            variant={stillMotion ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={stillMotion}
            data-testid="still-motion-btn"
            onClick={() => setStillMotion((prev) => !prev)}
            title="开启后冻结全部心跳动效、光谱流光与流式自动写入"
            className={cn(
              "h-8 px-2.5",
              stillMotion &&
                "border border-mr-accent-border bg-mr-accent-soft text-mr-accent-fg-soft font-semibold",
            )}
          >
            <Snowflake className="h-3.5 w-3.5" aria-hidden="true" />
            <span>静止画面</span>
          </Button>

          <Button
            variant={monitorOpen ? "secondary" : "ghost"}
            size="sm"
            aria-expanded={monitorOpen}
            aria-haspopup="dialog"
            data-testid="host-monitor-btn"
            onClick={() => setMonitorOpen((prev) => !prev)}
            title="打开宿主机 CPU · 内存 · GPU 悬浮监控浮窗（不遮挡主画布）"
            className={cn(
              "h-8 px-2.5 gap-1.5",
              monitorOpen &&
                "border border-mr-accent-border bg-mr-accent-soft text-mr-accent-fg-soft font-semibold",
            )}
          >
            <Activity className="h-3.5 w-3.5 text-mr-running-fg" aria-hidden="true" />
            <span>运行监控</span>
            <span className="hidden 2xl:inline font-mono text-[12px] text-mr-ink-muted mr-tabular">
              GPU {Math.round(hostSample.gpus[0]?.utilizationPercent ?? 0)}%
            </span>
          </Button>

          {/* Three-Column Independent Visibility Toggle Capsule */}
          <div
            role="group"
            aria-label="三栏显示切换胶囊"
            data-testid="column-toggle-capsule"
            className="inline-flex items-center rounded-[10px] border border-mr-border bg-mr-surface-muted/80 p-0.5 text-[12px]"
          >
            {(
              [
                { key: "timeline", label: "研究线" },
                { key: "stream", label: "实时流" },
                { key: "companion", label: "研究助手" },
              ] as const
            ).map((col) => {
              const on =
                col.key === "companion" && activeNav === "writing"
                  ? false
                  : visiblePanes[col.key];
              const disabled =
                activeNav === "writing" ||
                ((activeNav === "home" ||
                  activeNav === "tree" ||
                  activeNav === "library" ||
                  scenarioId === "empty_onboarding") &&
                  col.key !== "companion");
              return (
                <button
                  key={col.key}
                  type="button"
                  disabled={disabled}
                  aria-pressed={on}
                  title={
                    activeNav === "writing" && col.key === "companion"
                      ? "写作页已独占宽屏 Codex 工作台，切回总览/资料页自动恢复右侧研究助手"
                      : undefined
                  }
                  data-testid={`toggle-col-${col.key}`}
                  onClick={() => togglePane(col.key)}
                  className={cn(
                    "rounded-[7px] px-2 py-1 text-[12px] font-medium transition-colors whitespace-nowrap",
                    disabled
                      ? "opacity-45 cursor-not-allowed text-mr-ink-muted"
                      : on
                        ? "bg-mr-surface text-mr-accent-fg-soft font-semibold shadow-[0_1px_3px_rgba(52,65,95,0.08)] cursor-pointer"
                        : "text-mr-ink-muted hover:text-mr-ink cursor-pointer",
                  )}
                >
                  {col.label}
                </button>
              );
            })}
          </div>

          {/* Discreet Dev-Only Scenario Switcher */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                data-testid="dev-scenario-trigger"
                className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-dashed border-mr-accent-border bg-mr-accent-soft/65 px-2.5 text-[12px] font-semibold text-mr-accent-fg-soft hover:bg-mr-accent-soft transition-colors cursor-pointer shrink-0"
              >
                <FlaskConical className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="max-w-[96px] truncate">
                  {currentScenarioMeta.label}
                </span>
                <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-[300px]">
              <DropdownMenuLabel>
                Dev 预览场景切换（真实后端契约夹具）
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              {PREVIEW_SCENARIOS.map((sc) => (
                <DropdownMenuItem
                  key={sc.id}
                  data-testid={`scenario-option-${sc.id}`}
                  onSelect={() => switchScenario(sc.id)}
                  className={cn(
                    "flex flex-col items-start gap-0.5 py-2",
                    sc.id === scenarioId && "bg-mr-accent-soft/80",
                  )}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <span className="font-semibold text-mr-ink">{sc.label}</span>
                    {sc.id === scenarioId ? (
                      <Badge tone="accent" className="py-0">
                        当前
                      </Badge>
                    ) : null}
                  </div>
                  <span className="text-[12px] text-mr-ink-muted leading-[1.4]">
                    {sc.shortDesc}
                  </span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>

      {/* ── Main Body Below Top Bar: [Left Rail + Main Research Area]  |  [Full-Height Right Companion] ── */}
      <div className="flex flex-1 min-h-0 overflow-hidden px-3 pb-2.5 pt-2">
        {/* Left Narrow Navigation Rail: 主页 -> 总览 -> 问题树 -> 研究资料 -> 写作 -> 系统配置; bottom keeps ONLY 待处理 & 新建 */}
        <nav
          aria-label="主导航栏"
          data-testid="left-main-nav"
          className="mr-lumen-rail shrink-0 mr-2.5 w-[76px] rounded-[18px] py-2.5 px-1.5 flex flex-col items-center justify-between"
        >
          <div className="flex flex-col items-center gap-1.5 w-full">
            {TOP_NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isSettingsItem = item.id === "settings";
              const isActive = isSettingsItem
                ? settingsOpen
                : !settingsOpen && activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  data-testid={
                    isSettingsItem ? "rail-settings-btn" : `nav-item-${item.id}`
                  }
                  onClick={() => {
                    if (item.id === "home") {
                      setActiveNav("home");
                    } else if (item.id === "overview") {
                      setActiveNav("overview");
                    } else if (item.id === "tree") {
                      setActiveNav("tree");
                    } else if (item.id === "library") {
                      setActiveNav("library");
                    } else if (item.id === "writing") {
                      setActiveNav("writing");
                    } else if (item.id === "settings") {
                      setSettingsOpen(true);
                    }
                  }}
                  aria-current={isActive && !isSettingsItem ? "page" : undefined}
                  aria-haspopup={isSettingsItem ? "dialog" : undefined}
                  className={cn(
                    "relative flex w-full flex-col items-center justify-center gap-1 rounded-[12px] py-2 px-0.5 text-[12px] leading-none whitespace-nowrap transition-colors cursor-pointer",
                    isActive
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                      : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                  )}
                >
                  {isActive ? (
                    <span
                      aria-hidden="true"
                      className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full bg-mr-accent"
                    />
                  ) : null}
                  <Icon className="h-[18px] w-[18px]" aria-hidden="true" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>

          <div
            data-testid="left-rail-bottom-tools"
            className="flex flex-col items-center gap-1.5 w-full border-t border-mr-divider pt-2.5"
          >
            <button
              type="button"
              data-testid="rail-pending-requests-btn"
              onClick={() =>
                scenarioData.humanRequests.length > 0
                  ? handleOpenHumanModal(undefined, false)
                  : showToast("当前没有待你回应或可回溯的求助事项。")
              }
              title="打开待你处理与历史事项审阅弹窗（M1）"
              className={cn(
                "relative flex w-full flex-col items-center justify-center gap-1 rounded-[12px] py-2 px-1 text-[12px] leading-none transition-colors cursor-pointer",
                openHumanRequests.length > 0
                  ? "bg-mr-caution-bg text-mr-caution-fg font-semibold hover:bg-mr-caution-bg-hover"
                  : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
              )}
            >
              <BellDot className="h-[18px] w-[18px]" aria-hidden="true" />
              <span>待处理</span>
              {openHumanRequests.length > 0 ? (
                <span
                  aria-label={`${openHumanRequests.length} 项待你处理`}
                  className="absolute right-1.5 top-1 inline-flex min-w-[18px] h-[18px] items-center justify-center rounded-full bg-[#9A4E07] px-1 font-mono text-[12px] font-semibold text-white mr-tabular"
                >
                  {openHumanRequests.length}
                </span>
              ) : null}
            </button>

            <button
              type="button"
              data-testid="rail-new-quest-btn"
              onClick={() => handleOpenNewQuestFlow("new")}
              title="新建研究任务"
              className="flex w-full flex-col items-center justify-center gap-1 rounded-[12px] py-2 px-1 text-[12px] leading-none text-mr-ink-secondary hover:bg-mr-accent-soft/65 hover:text-mr-accent-fg-soft transition-colors cursor-pointer"
            >
              <Plus className="h-[18px] w-[18px]" aria-hidden="true" />
              <span>新建</span>
            </button>
          </div>
        </nav>

        {/* Outer Two-Pillar Split: [Left Main Research Stack] | [Full-Height Right Companion] */}
        <div
          ref={outerSplitRef}
          data-testid="outer-workspace-split"
          className="flex flex-1 min-w-0 min-h-0 overflow-hidden"
        >
          {/* Left Main Research Stack: 4 Stage Cards -> Pinned Strip -> Timeline/LiveStream -> Bottom Log Shell */}
          <main
            style={{
              flexBasis: showGlobalCompanion
                ? `${100 - companionWidthPct}%`
                : "100%",
              flexGrow: 1,
              flexShrink: 1,
            }}
            className="flex min-w-[460px] min-h-0 flex-col overflow-hidden"
          >
            {activeNav === "home" ? (
              <HomeHallView
                quests={liveQuestCatalog}
                drafts={PREVIEW_INITIALIZATION_DRAFTS}
                currentScenarioId={scenarioId}
                stillMotion={stillMotion}
                onOpenQuest={handleOpenQuestFromHall}
                onStartNewQuest={() => handleOpenNewQuestFlow("new")}
                onContinueDraft={() => handleOpenNewQuestFlow("draft")}
              />
            ) : activeNav === "tree" ? (
              <QuestionTreeView
                data={questionTreeData}
                questTitle={scenarioData.questTitle}
                questGoal={scenarioData.goalHistory[0]?.goal ?? scenarioData.questTitle}
                questBackground={scenarioData.goalHistory[0]?.background}
                questCompletionCriteria={
                  scenarioData.goalHistory[0]?.completionCriteria
                }
                humanRequests={scenarioData.humanRequests}
                stillMotion={stillMotion}
                focusQuestionRef={treeFocusQuestionRef}
                onConsumeFocusQuestion={() => setTreeFocusQuestionRef(null)}
                onJumpToOverview={() => setActiveNav("overview")}
                onOpenQuestionArchive={(questionRef) => {
                  setLibraryFocusQuestionRef(questionRef);
                  setActiveNav("library");
                }}
                onDiscussQuestion={(node) => {
                  setVisiblePanes((prev) => ({ ...prev, companion: true }));
                  setCompanionInjectedRef({
                    id: `q_${Date.now()}`,
                    citation: node.questionRef,
                    title: node.title,
                  });
                  showToast(
                    `已将「${node.title}」带入右侧研究助手讨论框。`,
                  );
                }}
                onOpenHumanRequest={(reqRef) =>
                  handleOpenHumanModal(reqRef, false)
                }
                onPruneOrRestoreNode={handlePruneOrRestoreQuestion}
                onCreateChildQuestion={handleCreateChildQuestion}
                onToast={showToast}
              />
            ) : activeNav === "library" ? (
              <ResearchLibraryView
                data={libraryData}
                initialFocusQuestionRef={libraryFocusQuestionRef}
                onConsumeInitialFocus={() => setLibraryFocusQuestionRef(null)}
                onJumpToQuestionTree={(questionRef) => {
                  setTreeFocusQuestionRef(questionRef);
                  setActiveNav("tree");
                }}
                onJumpToHome={() => setActiveNav("home")}
                onOpenSteeringInCompanion={() => {
                  setVisiblePanes((prev) => ({ ...prev, companion: true }));
                  setCompanionSteeringNonce((n) => n + 1);
                  showToast("已展开右侧常驻「指导与材料」面板，可直接下发指导或挂载材料。");
                }}
                onDiscussInCompanion={(citationLabel, title) => {
                  setVisiblePanes((prev) => ({ ...prev, companion: true }));
                  setCompanionInjectedRef({
                    id: `lib_${Date.now()}`,
                    citation: citationLabel,
                    title,
                  });
                  showToast(`已将「${title}」带入右侧研究助手讨论框。`);
                }}
                onToggleWorkMaterialVisibility={handleToggleWorkMaterialVisibility}
                onUpdateCustodyAssets={handleUpdateCustodyAssets}
                onToast={showToast}
              />
            ) : activeNav === "writing" ? (
              <WritingStudioView
                data={writingData}
                stillMotion={stillMotion}
                onUpdateData={setWritingData}
                onJumpToHome={() => setActiveNav("home")}
                onLaunchDemoQuest={() => {
                  switchScenario("active");
                  setActiveNav("writing");
                }}
                onToast={showToast}
              />
            ) : scenarioId === "empty_onboarding" ? (
              <EmptyOnboardingView
                onOpenFullQuestCreation={(mode) => {
                  setQuestCreationMode(mode);
                  setQuestCreationOpen(true);
                }}
                onLaunchDemoQuest={() => switchScenario("active")}
              />
            ) : (
              <>
                {/* Top Goal Anchor + 4 Prominent Stage Cards + Unmistakable Pinned Action Callout */}
                <TopCommandBand
                  goalText={scenarioData.questTitle}
                  goalVersion={scenarioData.goalVersion}
                  goalVersionCount={scenarioData.goalHistory.length}
                  goalBackground={scenarioData.goalHistory[0]?.background}
                  onOpenGoalHistory={() => setGoalDialogOpen(true)}
                  questionTitle={scenarioData.activeQuestionTitle}
                  cycleLabel={scenarioData.activeCycleLabel}
                  liveHeadline={scenarioData.liveHeadline}
                  stages={scenarioData.stages}
                  selectedStage={selectedStage}
                  isLiveRunning={scenarioData.isLiveRunning}
                  isPaused={isPaused}
                  stillMotion={stillMotion}
                  elapsedSeconds={elapsedSeconds}
                  authoritativeBlocks={scenarioData.authoritativeBlocks}
                  blockLockController={blockLockController}
                  simulateConflict409={simulateConflict409}
                  onToggleSimulateConflict409={() =>
                    setSimulateConflict409((prev) => !prev)
                  }
                  onResolveBlock={handleResolveAuthoritativeBlock}
                  openHumanRequests={openHumanRequests}
                  completionView={scenarioData.completionView}
                  onInspectQuestionOverview={() => setQuestionOverviewOpen(true)}
                  onSelectStage={handleSelectStageFromBand}
                  onInspectStageResult={handleInspectStageFromBand}
                  onOpenHumanRequestModal={handleOpenHumanModal}
                  onOpenCompletionModal={() => setCompletionModalOpen(true)}
                  onDownloadDeliverable={(title) =>
                    showToast(`已触发交付原件下载预览：${title}`)
                  }
                />

                {/* Inner Two-Column Split: Research Timeline + Continuous Agent Stream */}
                <div
                  ref={innerSplitRef}
                  data-testid="workspace-inner-columns"
                  className="flex flex-1 min-h-0 overflow-hidden"
                >
                  {neitherInnerVisible ? (
                    <div className="flex flex-1 items-center justify-center rounded-[18px] border border-dashed border-mr-border bg-mr-surface/80 p-8 text-center">
                      <div className="space-y-3 max-w-[380px]">
                        <Columns3
                          className="mx-auto h-7 w-7 text-mr-ink-muted"
                          aria-hidden="true"
                        />
                        <div className="text-[15px] font-semibold text-mr-ink">
                          研究时间线与实时过程流均已收起
                        </div>
                        <p className="m-0 text-[13px] text-mr-ink-secondary">
                          可从顶栏胶囊单独打开，或一键恢复两栏并排视图。
                        </p>
                        <Button
                          variant="primary"
                          size="sm"
                          onClick={() =>
                            setVisiblePanes((prev) => ({
                              ...prev,
                              timeline: true,
                              stream: true,
                            }))
                          }
                        >
                          恢复时间线与实时流
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <>
                      {visiblePanes.timeline ? (
                        <div
                          style={{
                            flexBasis: bothInnerVisible
                              ? `${timelineSharePct}%`
                              : "100%",
                            flexGrow: 1,
                            flexShrink: 1,
                          }}
                          className="h-full min-w-[230px] min-h-0 flex flex-col overflow-hidden"
                        >
                          <ResearchTimelinePane
                            scenarioKey={scenarioId}
                            questRef={scenarioData.questRef}
                            historicalQuests={scenarioData.historicalQuests}
                            questions={scenarioData.timelineQuestions}
                            selectedSessionRef={selectedSessionRef}
                            onSelectSession={(sessionRef, stage) => {
                              setSelectedSessionRef(sessionRef);
                              setSelectedStage(stage);
                            }}
                            onReturnToCurrent={() => {
                              setSelectedSessionRef(scenarioData.defaultSessionRef);
                              setSelectedStage(scenarioData.activeStage);
                            }}
                            onInspectStageResult={(stageData) =>
                              setStageResultData(stageData)
                            }
                            onOpenAssetLink={(kind, href) =>
                              showToast(
                                `已打开${
                                  kind === "note" ? "完整研究笔记" : "原始结果文件"
                                }预览（${href}）`,
                              )
                            }
                            onOpenHumanRequest={(reqRef) =>
                              handleOpenHumanModal(reqRef, false)
                            }
                            onHidePane={() => togglePane("timeline")}
                          />
                        </div>
                      ) : null}

                      {bothInnerVisible ? (
                        <div
                          role="separator"
                          aria-orientation="vertical"
                          aria-label="拖动调节研究时间线与实时过程流宽度"
                          onMouseDown={startInnerSplitDrag}
                          className="group relative flex w-2.5 shrink-0 cursor-col-resize items-center justify-center select-none"
                        >
                          <span className="h-12 w-[3px] rounded-full bg-mr-border group-hover:bg-mr-accent transition-colors" />
                        </div>
                      ) : null}

                      {visiblePanes.stream ? (
                        <div
                          style={{
                            flexBasis: bothInnerVisible
                              ? `${100 - timelineSharePct}%`
                              : "100%",
                            flexGrow: 1,
                            flexShrink: 1,
                          }}
                          className="h-full min-w-[240px] min-h-0 flex flex-col overflow-hidden"
                        >
                          <LiveStreamPane
                            sessions={scenarioData.sessions}
                            selectedSessionRef={selectedSessionRef}
                            defaultSessionRef={scenarioData.defaultSessionRef}
                            isLiveRunning={scenarioData.isLiveRunning}
                            isPaused={isPaused}
                            stillMotion={stillMotion}
                            onSelectSession={(sessionRef, stage) => {
                              setSelectedSessionRef(sessionRef);
                              setSelectedStage(stage);
                            }}
                            onReturnToCurrent={() => {
                              setSelectedSessionRef(scenarioData.defaultSessionRef);
                              setSelectedStage(scenarioData.activeStage);
                            }}
                            onHidePane={() => togglePane("stream")}
                          />
                        </div>
                      ) : null}
                    </>
                  )}
                </div>

                {/* Bottom Collapsible Program Run Log Black Terminal Dock (inside main research stack) */}
                <ProgramLogShell
                  logs={scenarioData.programLogs}
                  statusText={scenarioData.logStatusText}
                  isLiveRunning={scenarioData.isLiveRunning}
                  isPaused={isPaused}
                  stillMotion={stillMotion}
                  scenarioKey={scenarioId}
                />
              </>
            )}
          </main>

          {/* Draggable Splitter separating Main Research Stack from Full-Height System Companion */}
          {showGlobalCompanion ? (
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="拖动调节右侧常驻研究助手宽度"
              onMouseDown={startCompanionDrag}
              className="group relative flex w-2.5 shrink-0 cursor-col-resize items-center justify-center select-none"
            >
              <span className="h-16 w-[3px] rounded-full bg-mr-border group-hover:bg-mr-accent transition-colors" />
            </div>
          ) : null}

          {/* Full-Height Persistent System Research Companion (Spans Top-Bar Bottom -> Viewport Bottom!) */}
          {showGlobalCompanion ? (
            <div
              data-testid="full-height-companion-column"
              style={{
                flexBasis: `${companionWidthPct}%`,
                flexGrow: 0,
                flexShrink: 0,
              }}
              className="h-full min-w-[300px] max-w-[480px] min-h-0 flex flex-col overflow-hidden"
            >
              <CompanionPane
                questionTitle={
                  scenarioId === "empty_onboarding"
                    ? ""
                    : scenarioData.activeQuestionTitle
                }
                cycleLabel={
                  scenarioId === "empty_onboarding"
                    ? null
                    : scenarioData.activeCycleLabel
                }
                targets={activeCycleSteeringTargets}
                initialMessages={scenarioData.companionMessages}
                initialSessions={companionSessionsForScenario}
                files={sharedCompanionFilesForPane}
                openSteeringNonce={companionSteeringNonce}
                injectedReference={companionInjectedRef}
                onSendGuidance={handleSendGuidance}
                onDownloadFile={(name) =>
                  showToast(`已触发助手文件下载：${name}`)
                }
                onOpenWritingStudio={() => setActiveNav("writing")}
                onHidePane={() => togglePane("companion")}
              />
            </div>
          ) : null}
        </div>
      </div>

      {/* ── M1 Modals & Utility Dialogs / Sheets ── */}
      <HumanRequestModal
        open={humanModalOpen}
        onOpenChange={setHumanModalOpen}
        questTitle={scenarioData.questTitle}
        records={scenarioData.humanRequests}
        activeRequestRef={humanModalRequestRef}
        initialShowAllList={humanModalShowAllList}
        onSelectRequestRef={setHumanModalRequestRef}
        onResolveRequest={handleResolveHumanRequest}
        onExportFeedback={showToast}
      />

      <QuestCompletionModal
        open={completionModalOpen}
        onOpenChange={setCompletionModalOpen}
        view={scenarioData.completionView ?? null}
        onDecision={handleCompletionDecision}
      />

      <GoalHistoryDialog
        open={goalDialogOpen}
        onOpenChange={setGoalDialogOpen}
        history={scenarioData.goalHistory}
      />

      <QuestionOverviewDialog
        open={questionOverviewOpen}
        onOpenChange={setQuestionOverviewOpen}
        question={scenarioData.timelineQuestions[0] ?? null}
      />

      <StageResultDialog
        stageData={stageResultData}
        onClose={() => setStageResultData(null)}
      />

      <SettingsCenterModal
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        questRef={scenarioData.questRef}
        hasActiveQuest={scenarioId !== "empty_onboarding"}
        stillMotion={stillMotion}
        onToggleStillMotion={setStillMotion}
        outputLanguage={outputLanguage}
        onChangeOutputLanguage={setOutputLanguage}
        onSavedToast={showToast}
      />

      <HostMonitorPopover
        open={monitorOpen}
        onClose={() => setMonitorOpen(false)}
        sample={hostSample}
        refreshing={hostRefreshing}
        onRefresh={handleRefreshHostMonitor}
      />

      {/* Full-Fidelity Quest Creation Workbench Dialog (aligned with real QuestCreation.tsx) */}
      <QuestCreationModal
        open={questCreationOpen}
        onOpenChange={setQuestCreationOpen}
        initialMode={questCreationMode}
        stillMotion={stillMotion}
        onOpenSystemSettings={() => {
          setQuestCreationOpen(false);
          setSettingsOpen(true);
        }}
        onCreatedQuest={(goal, firstTitle) => {
          switchScenario("active");
          showToast(`已正式创建 Quest 与第一个问题「${firstTitle}」（${goal.slice(0, 20)}…）`);
        }}
        onToast={showToast}
      />

      {/* Polite Non-Intrusive Toast Feedback */}
      {toastMessage ? (
        <div
          role="status"
          aria-live="polite"
          data-testid="preview-toast"
          className="pointer-events-none fixed top-[64px] left-1/2 z-50 -translate-x-1/2 flex items-center gap-2 rounded-full border border-[#2B3752] bg-mr-navy px-4 py-2 text-[12px] font-medium text-white shadow-mr-popover max-w-[min(600px,calc(100vw-2rem))]"
        >
          <Sparkles className="h-3.5 w-3.5 text-[#9183F9] shrink-0" aria-hidden="true" />
          <span className="truncate">{toastMessage}</span>
        </div>
      ) : null}
    </div>
  );
}
