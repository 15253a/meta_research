import * as React from "react";
import {
  Activity,
  BellDot,
  BookOpen,
  FilePenLine,
  GitFork,
  Home,
  LayoutDashboard,
  MessageSquare,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  RefreshCw,
  Settings,
  Snowflake,
  Sparkles,
} from "lucide-react";
import {
  Badge,
  Button,
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/design-system/ui";
import { LivePulseBeacon, MetaTrace, type StageKey } from "@/design-system/mr";
import { cn } from "@/design-system/lib/cn";
import {
  HomeHallWorkspace,
  HostMonitorPopover,
  OverviewWorkspace,
  QuestCompletionModal,
} from "@/features/overview";
import { QuestionTreeWorkspace } from "@/features/question-tree";
import { ResearchLibraryWorkspace } from "@/features/research-library";
import { WritingWorkspace } from "@/features/writing";
import { CompanionWorkspace } from "@/features/companion";
import {
  HumanRequestModal,
  QuestCreationModal,
  SettingsCenterModal,
} from "@/features/modals";
import type {
  HumanRequestKind,
  LibraryEntryKey,
  SettingsTabId,
  ToastHandler,
  WorkbenchNavId,
  WorkbenchRoute,
  WorkbenchToast,
} from "./types";
import { parseRouteFromLocation, syncRouteToHistory } from "./urlRouting";
import { useAuthoritativeBlocks } from "./useAuthoritativeBlocks";
import { useQuestCompletion } from "./useQuestCompletion";
import { useResearchMotion } from "./useResearchMotion";
import { useWorkbenchData } from "./useWorkbenchData";

const PRIMARY_NAV_ITEMS: ReadonlyArray<{
  id: WorkbenchNavId;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "home", label: "主页", icon: Home },
  { id: "overview", label: "总览", icon: LayoutDashboard },
  { id: "tree", label: "问题树", icon: GitFork },
  { id: "library", label: "研究资料", icon: BookOpen },
  { id: "writing", label: "写作", icon: FilePenLine },
];

export function AppShell() {
  const [route, setRoute] = React.useState<WorkbenchRoute>(() =>
    parseRouteFromLocation(window.location.search),
  );
  const [toasts, setToasts] = React.useState<WorkbenchToast[]>([]);
  const [hostPopoverOpen, setHostPopoverOpen] = React.useState(false);
  const [completionModalOpen, setCompletionModalOpen] = React.useState(false);
  const [companionOpen, setCompanionOpen] = React.useState<boolean>(true);
  const [isDesktopLg, setIsDesktopLg] = React.useState<boolean>(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(min-width: 1024px)").matches
      : true,
  );
  const [mobileCompanionOpen, setMobileCompanionOpen] = React.useState<boolean>(() =>
    parseRouteFromLocation(window.location.search).companionFocused,
  );
  const [companionWidth, setCompanionWidth] = React.useState<number>(360);
  const [focusedQuestion, setFocusedQuestion] = React.useState<{
    ref: string;
    title: string | null;
  } | null>(null);

  const returnUrlRef = React.useRef<string | null>(null);
  const returnFocusRef = React.useRef<HTMLElement | null>(null);
  const mobileCompanionReturnFocusRef = React.useRef<HTMLElement | null>(null);
  const dragStateRef = React.useRef<{ startX: number; startWidth: number } | null>(null);

  React.useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(min-width: 1024px)");
    const onChange = (e: MediaQueryListEvent) => setIsDesktopLg(e.matches);
    setIsDesktopLg(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const pushToast = React.useCallback<ToastHandler>((message, tone = "neutral") => {
    const id = `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-3), { id, tone, message }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 4500);
  }, []);

  const { stillMotion, userStillMotion, toggleStillMotion } = useResearchMotion();
  const data = useWorkbenchData(route, pushToast);

  const activeAuthoritativeBlocks = React.useMemo(
    () =>
      data.status?.authoritative_blocks ??
      data.snapshot?.authoritative_blocks ??
      [],
    [data.status?.authoritative_blocks, data.snapshot?.authoritative_blocks],
  );

  const blocks = useAuthoritativeBlocks(
    activeAuthoritativeBlocks,
    data.refreshAll,
    pushToast,
  );
  const completion = useQuestCompletion(
    data.status,
    data.snapshot,
    data.refreshAll,
    pushToast,
  );

  // Sync browser back/forward navigation.
  React.useEffect(() => {
    const onPopState = () => {
      const next = parseRouteFromLocation(window.location.search);
      setRoute(next);
      setMobileCompanionOpen(next.companionFocused);
      if (next.companionFocused) {
        setCompanionOpen(true);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const updateRoute = React.useCallback(
    (
      updater: (prev: WorkbenchRoute) => WorkbenchRoute,
      historyMode: "push" | "replace" = "replace",
    ) => {
      setRoute((prev) => {
        const next = updater(prev);
        syncRouteToHistory(next, historyMode);
        return next;
      });
    },
    [],
  );

  const handleNavigate = React.useCallback(
    (nav: WorkbenchNavId) => {
      updateRoute(
        (prev) => ({
          ...prev,
          nav,
          humanRequestKind: null,
          creationMode: null,
          settingsOpen: false,
          manualParentRef: nav === "tree" ? prev.manualParentRef : null,
        }),
        "push",
      );
    },
    [updateRoute],
  );

  const handleOpenHumanRequests = React.useCallback(
    (kind: HumanRequestKind | "all" = "all") => {
      if (!route.humanRequestKind) {
        returnUrlRef.current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        returnFocusRef.current =
          document.activeElement instanceof HTMLElement ? document.activeElement : null;
      }
      updateRoute((prev) => ({ ...prev, humanRequestKind: kind }), "push");
    },
    [route.humanRequestKind, updateRoute],
  );

  const handleCloseHumanRequests = React.useCallback(() => {
    updateRoute((prev) => ({ ...prev, humanRequestKind: null }), "replace");
    const savedUrl = returnUrlRef.current;
    returnUrlRef.current = null;
    if (savedUrl && savedUrl !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      window.history.replaceState(null, "", savedUrl);
      setRoute(parseRouteFromLocation(window.location.search));
    }
    const savedEl = returnFocusRef.current;
    returnFocusRef.current = null;
    if (savedEl && savedEl.isConnected) {
      window.requestAnimationFrame(() => savedEl.focus());
    }
  }, [updateRoute]);

  const handleOpenCreation = React.useCallback(
    (mode: "current" | "new") => {
      updateRoute((prev) => ({ ...prev, creationMode: mode }), "push");
    },
    [updateRoute],
  );

  const handleOpenSettings = React.useCallback(
    (tab: SettingsTabId = "runtime") => {
      updateRoute((prev) => ({ ...prev, settingsOpen: true, settingsTab: tab }), "replace");
    },
    [updateRoute],
  );

  const handleOpenLibrary = React.useCallback(
    (entry?: LibraryEntryKey, search?: string) => {
      updateRoute(
        (prev) => ({
          ...prev,
          nav: "library",
          libraryEntry: entry ?? prev.libraryEntry,
          librarySearch: search ?? prev.librarySearch,
        }),
        "push",
      );
    },
    [updateRoute],
  );

  const handleOpenQuestionTree = React.useCallback(
    (questionRef?: string) => {
      updateRoute(
        (prev) => ({
          ...prev,
          nav: "tree",
          treeNodeRef: questionRef ?? prev.treeNodeRef,
          manualParentRef: null,
        }),
        "push",
      );
    },
    [updateRoute],
  );

  const closeMobileCompanion = React.useCallback(() => {
    setMobileCompanionOpen(false);
    updateRoute(
      (prev) => (prev.companionFocused ? { ...prev, companionFocused: false } : prev),
      "replace",
    );
    const prevEl = mobileCompanionReturnFocusRef.current;
    mobileCompanionReturnFocusRef.current = null;
    if (prevEl && prevEl.isConnected) {
      window.requestAnimationFrame(() => prevEl.focus());
    }
  }, [updateRoute]);

  const openCompanionSurface = React.useCallback(() => {
    if (isDesktopLg) {
      setCompanionOpen(true);
    } else {
      if (!mobileCompanionOpen) {
        mobileCompanionReturnFocusRef.current =
          document.activeElement instanceof HTMLElement ? document.activeElement : null;
      }
      setMobileCompanionOpen(true);
    }
  }, [isDesktopLg, mobileCompanionOpen]);

  const toggleCompanionSurface = React.useCallback(() => {
    if (isDesktopLg) {
      setCompanionOpen((prev) => !prev);
    } else if (mobileCompanionOpen) {
      closeMobileCompanion();
    } else {
      mobileCompanionReturnFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setMobileCompanionOpen(true);
    }
  }, [isDesktopLg, mobileCompanionOpen, closeMobileCompanion]);

  React.useEffect(() => {
    if (!mobileCompanionOpen || isDesktopLg) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeMobileCompanion();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileCompanionOpen, isDesktopLg, closeMobileCompanion]);

  const handleDiscussWithCompanion = React.useCallback(
    (questionRef: string, questionTitle?: string) => {
      setFocusedQuestion({ ref: questionRef, title: questionTitle ?? null });
      openCompanionSurface();
      updateRoute((prev) => ({ ...prev, companionFocused: true }), "replace");
    },
    [openCompanionSurface, updateRoute],
  );

  // Drag resize for right persistent companion pane.
  React.useEffect(() => {
    const onMouseMove = (event: MouseEvent) => {
      const state = dragStateRef.current;
      if (!state) return;
      const delta = state.startX - event.clientX;
      const clamped = Math.max(300, Math.min(540, state.startWidth + delta));
      setCompanionWidth(clamped);
    };
    const onMouseUp = () => {
      dragStateRef.current = null;
    };
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
    return () => {
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };
  }, []);

  const showCompanionRail =
    route.nav === "overview" || route.nav === "tree" || route.nav === "library";
  const pendingRequestCount =
    data.status?.pending_requests ??
    data.snapshot?.human_collaboration?.human_requests?.items?.filter(
      (item) => item.status === "open" || item.status === "unsatisfied",
    ).length ??
    0;
  const runtimeState = (data.status?.state ?? "idle").toLowerCase();
  const isRunning =
    runtimeState === "running" ||
    runtimeState === "advancing" ||
    runtimeState === "awaiting_reasoning" ||
    runtimeState === "awaiting_bundle_synthesis";
  const hasBlocks = activeAuthoritativeBlocks.length > 0;
  const companionVisible = isDesktopLg ? companionOpen : mobileCompanionOpen;

  const statusTone = hasBlocks || runtimeState === "failed"
    ? "blocker"
    : runtimeState === "awaiting_quest_completion" ||
        runtimeState === "paused" ||
        runtimeState === "waiting" ||
        runtimeState === "waiting_human"
      ? "caution"
      : runtimeState === "completed"
        ? "committed"
        : isRunning
          ? "accent"
          : "neutral";

  const statusLabel = hasBlocks
    ? `阻塞待处理 (${activeAuthoritativeBlocks.length})`
    : runtimeState === "failed"
      ? "执行异常"
      : runtimeState === "completed"
        ? "研究已完成"
        : runtimeState === "awaiting_quest_completion"
          ? "待确认结题"
          : runtimeState === "paused"
            ? "已暂停"
            : runtimeState === "waiting_human" ||
                (runtimeState === "waiting" && pendingRequestCount > 0)
              ? "等待你的回应"
              : runtimeState === "waiting"
                ? "等待继续条件"
                : runtimeState === "awaiting_bundle_synthesis"
                  ? "待执行汇总"
                  : runtimeState === "awaiting_reasoning"
                    ? "待研究判断"
                    : runtimeState === "running"
                      ? "运行中"
                      : runtimeState === "advancing"
                        ? "推进中"
                        : runtimeState === "pending"
                          ? "等待接续"
                          : data.activeQuestRef
                            ? "待命"
                            : "未立项";

  return (
    <div
      data-testid="product-shell"
      className="flex min-h-screen flex-col bg-mr-canvas text-mr-ink"
    >
      <a
        href="#mr-main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-[9px] focus:bg-mr-accent focus:px-3 focus:py-1.5 focus:text-[13px] focus:font-semibold focus:text-white"
      >
        跳到主要内容
      </a>

      {/* Top Glass Header */}
      <header className="mr-glass-bar sticky top-0 z-30 flex h-[54px] shrink-0 items-center justify-between gap-3 border-b border-mr-border px-3 sm:px-4">
        <div className="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            onClick={() => handleNavigate("home")}
            className="flex items-center gap-2 rounded-[10px] px-1.5 py-1 text-left hover:bg-mr-surface-subtle transition-colors cursor-pointer shrink-0"
          >
            <MetaTrace variant="signature" active={isRunning && !stillMotion} working={isRunning} className="h-6 w-6" />
            <span className="text-[14px] font-semibold tracking-tight text-mr-ink hidden sm:inline">
              Meta Research
            </span>
          </button>

          <span className="text-mr-border select-none hidden sm:inline" aria-hidden="true">
            /
          </span>

          <div className="flex items-center gap-2 min-w-0">
            <span
              className="text-[13px] font-semibold text-mr-ink truncate max-w-[180px] sm:max-w-[320px] md:max-w-[460px]"
              title={data.activeQuestTitle}
            >
              {data.activeQuestTitle}
            </span>
            <Badge tone={statusTone} className="shrink-0 gap-1.5">
              {isRunning && !hasBlocks ? (
                <LivePulseBeacon color="#5349D6" active={!stillMotion} size="sm" />
              ) : null}
              <span>{statusLabel}</span>
            </Badge>
            {data.projectionUpdating ? (
              <span
                data-testid="projection-refresh"
                className="hidden md:inline-flex items-center gap-1 text-[12px] text-mr-ink-muted"
              >
                <RefreshCw
                  className={cn("h-3 w-3", !stillMotion && "animate-spin")}
                  aria-hidden="true"
                />
                <span>同步中</span>
              </span>
            ) : null}
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {!data.activeQuestRef ? (
            <Button
              variant="primary"
              size="sm"
              className="h-8 px-2.5 text-[12px]"
              onClick={() => handleOpenCreation("new")}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>创建 Quest</span>
            </Button>
          ) : null}

          {/* Host Resource Monitor Trigger */}
          <div className="relative">
            <Button
              variant="ghost"
              size="sm"
              className="h-8 px-2.5 text-[12px]"
              aria-label="资源监控"
              aria-expanded={hostPopoverOpen}
              onClick={() => {
                const next = !hostPopoverOpen;
                setHostPopoverOpen(next);
                if (next) void data.refreshHostResources();
              }}
            >
              <Activity className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden md:inline">资源监控</span>
            </Button>
            <HostMonitorPopover
              open={hostPopoverOpen}
              onClose={() => setHostPopoverOpen(false)}
              sample={data.hostResources}
              loading={data.hostResourcesLoading}
              error={data.hostResourcesError}
              onRefresh={() => void data.refreshHostResources()}
            />
          </div>

          {/* Human Requests Trigger */}
          <Button
            variant={pendingRequestCount > 0 ? "primary" : "outline"}
            size="sm"
            className="h-8 px-2.5 text-[12px]"
            onClick={() => handleOpenHumanRequests("all")}
          >
            <BellDot className="h-3.5 w-3.5" aria-hidden="true" />
            <span>需要你</span>
            {pendingRequestCount > 0 ? (
              <span className="rounded-full bg-white/20 px-1.5 py-0 font-mono text-[12px] mr-tabular">
                {pendingRequestCount}
              </span>
            ) : null}
          </Button>

          {/* Still Motion Toggle */}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="sm"
                className="h-8 px-2.5 text-[12px]"
                aria-pressed={userStillMotion}
                aria-label="静止画面"
                onClick={toggleStillMotion}
              >
                {userStillMotion ? (
                  <Snowflake className="h-3.5 w-3.5 text-mr-accent-fg-soft" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span className="hidden lg:inline">
                  {userStillMotion ? "静止画面" : "动效"}
                </span>
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              {userStillMotion ? "当前为静止画面模式，点击恢复动效" : "点击切换为静止画面模式"}
            </TooltipContent>
          </Tooltip>

          {/* Settings Trigger */}
          <Button
            variant="ghost"
            size="sm"
            className="h-8 px-2.5 text-[12px]"
            aria-label="修改配置"
            onClick={() => handleOpenSettings("runtime")}
          >
            <Settings className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="hidden md:inline">系统配置</span>
          </Button>

          {/* Companion Toggle on P1/P2/P3 (works on both desktop rail and <1024px drawer) */}
          {showCompanionRail ? (
            <Button
              variant="ghost"
              size="sm"
              className="h-8 px-2.5 text-[12px]"
              aria-expanded={companionVisible}
              aria-label={companionVisible ? "隐藏研究助手" : "展开研究助手"}
              onClick={toggleCompanionSurface}
            >
              {companionVisible ? (
                <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <PanelRightOpen className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="hidden xl:inline">
                {companionVisible ? "隐藏助手" : "研究助手"}
              </span>
            </Button>
          ) : null}
        </div>
      </header>

      {/* Body: Left Spectrum Rail + Main Workspace + Optional Right Companion */}
      <div className="flex flex-1 min-h-0">
        {/* Left Navigation Rail (desktop 76px; compact bar on small screens) */}
        <nav
          aria-label="主导航"
          className="mr-lumen-rail hidden md:flex w-[76px] shrink-0 flex-col items-center justify-between border-r border-mr-border py-3 px-1.5 select-none"
        >
          <div className="flex flex-col items-center gap-1.5 w-full">
            {PRIMARY_NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = route.nav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => handleNavigate(item.id)}
                  className={cn(
                    "flex w-full flex-col items-center justify-center gap-1 rounded-[12px] py-2 px-1 text-[12px] font-medium transition-colors cursor-pointer",
                    active
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold shadow-xs"
                      : "text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink",
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="leading-tight truncate max-w-full">{item.label}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => handleOpenSettings("account")}
            className="flex w-full flex-col items-center justify-center gap-1 rounded-[12px] py-2 px-1 text-[12px] font-medium text-mr-ink-secondary hover:bg-mr-surface-subtle hover:text-mr-ink transition-colors cursor-pointer"
          >
            <Settings className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="leading-tight">配置</span>
          </button>
        </nav>

        {/* Main Content + Resizable Right Companion */}
        <div className="flex flex-1 min-w-0 min-h-0 flex-col md:flex-row">
          {/* Mobile horizontal navigation bar */}
          <nav
            aria-label="主导航（移动）"
            className="flex md:hidden items-center gap-1 overflow-x-auto border-b border-mr-border bg-white px-2 py-1.5 shrink-0"
          >
            {PRIMARY_NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = route.nav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={active ? "page" : undefined}
                  onClick={() => handleNavigate(item.id)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-[9px] px-2.5 py-1.5 text-[12px] font-medium shrink-0 cursor-pointer",
                    active
                      ? "bg-mr-accent-soft text-mr-accent-fg-soft font-semibold"
                      : "text-mr-ink-secondary hover:bg-mr-surface-subtle",
                  )}
                >
                  <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          <main
            id="mr-main-content"
            tabIndex={-1}
            className="flex-1 min-w-0 min-h-0 overflow-y-auto mr-pane-scroll"
          >
            {data.projectionError ? (
              <div
                role="status"
                data-testid="workspace-partial-warning"
                className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[11px] border border-mr-caution-border bg-mr-caution-bg px-3.5 py-2 text-[12px] text-mr-caution-fg"
              >
                <span>{data.projectionError}</span>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2.5 text-[12px]"
                  onClick={() => void data.refreshAll()}
                >
                  刷新状态
                </Button>
              </div>
            ) : null}

            {route.nav === "home" ? (
              <HomeHallWorkspace
                data={data}
                blocks={blocks}
                completion={completion}
                stillMotion={stillMotion}
                onEnterOverview={(questRef) =>
                  updateRoute(
                    (prev) => ({
                      ...prev,
                      nav: "overview",
                      questRef: questRef ?? null,
                    }),
                    "push",
                  )
                }
                onOpenCreation={handleOpenCreation}
                onOpenHumanRequests={handleOpenHumanRequests}
                onOpenCompletionModal={() => {
                  void completion.openConfirmation();
                  setCompletionModalOpen(true);
                }}
                onOpenSettings={handleOpenSettings}
                onNavigate={handleNavigate}
                onToast={pushToast}
              />
            ) : null}

            {route.nav === "overview" ? (
              <OverviewWorkspace
                data={data}
                blocks={blocks}
                completion={completion}
                stillMotion={stillMotion}
                selectedStage={route.stage}
                selectedQuestRef={route.questRef}
                onSelectQuestRef={(questRef) =>
                  updateRoute((prev) => ({ ...prev, questRef }), "replace")
                }
                onSelectStage={(stage: StageKey | null) =>
                  updateRoute((prev) => ({ ...prev, stage }), "replace")
                }
                onOpenHumanRequests={handleOpenHumanRequests}
                onOpenCompletionModal={() => {
                  void completion.openConfirmation();
                  setCompletionModalOpen(true);
                }}
                onOpenLibrary={handleOpenLibrary}
                onOpenQuestionTree={handleOpenQuestionTree}
                onOpenCreation={handleOpenCreation}
                onToast={pushToast}
              />
            ) : null}

            {route.nav === "tree" ? (
              <QuestionTreeWorkspace
                data={data}
                stillMotion={stillMotion}
                selectedNodeRef={route.treeNodeRef}
                inspectorTab={route.treeInspector}
                manualParentRef={route.manualParentRef}
                onSelectNode={(ref, inspector) =>
                  updateRoute(
                    (prev) => ({
                      ...prev,
                      treeNodeRef: ref,
                      treeInspector: inspector === undefined ? prev.treeInspector : inspector,
                    }),
                    "replace",
                  )
                }
                onOpenManualCreation={(parentRef) =>
                  updateRoute((prev) => ({ ...prev, manualParentRef: parentRef }), "replace")
                }
                onDiscussWithCompanion={handleDiscussWithCompanion}
                onBackToOverview={() => handleNavigate("overview")}
                onToast={pushToast}
              />
            ) : null}

            {route.nav === "library" ? (
              <ResearchLibraryWorkspace
                data={data}
                initialEntry={route.libraryEntry}
                initialSearch={route.librarySearch}
                onClose={() => handleNavigate("overview")}
                onToast={pushToast}
              />
            ) : null}

            {route.nav === "writing" ? (
              <WritingWorkspace
                data={data}
                stillMotion={stillMotion}
                onSentToCompanion={() => {
                  openCompanionSurface();
                  updateRoute(
                    (prev) => ({ ...prev, nav: "overview", companionFocused: true }),
                    "push",
                  );
                }}
                onToast={pushToast}
              />
            ) : null}
          </main>

          {/* Persistent Right Companion Rail on lg+ (>=1024px) */}
          {showCompanionRail && isDesktopLg && companionOpen ? (
            <>
              <div
                role="separator"
                aria-orientation="vertical"
                aria-label="调整主区与研究助手宽度"
                onMouseDown={(e) => {
                  dragStateRef.current = {
                    startX: e.clientX,
                    startWidth: companionWidth,
                  };
                }}
                className="w-1.5 shrink-0 cursor-col-resize bg-transparent hover:bg-mr-accent/25 transition-colors"
              />
              <aside
                aria-label="研究助手"
                style={{ width: `${companionWidth}px` }}
                className="mr-lumen-companion-surface flex shrink-0 flex-col border-l border-mr-border min-h-0"
              >
                <CompanionWorkspace
                  data={data}
                  stillMotion={stillMotion}
                  activeNav={route.nav}
                  focusedQuestionRef={focusedQuestion?.ref ?? null}
                  focusedQuestionTitle={focusedQuestion?.title ?? null}
                  onClearFocusedQuestion={() => setFocusedQuestion(null)}
                  onOpenHumanRequests={handleOpenHumanRequests}
                  onCollapse={() => setCompanionOpen(false)}
                  onToast={pushToast}
                />
              </aside>
            </>
          ) : null}

          {/* Responsive Slide-Over Companion Drawer on <1024px (800px / 390px) */}
          {showCompanionRail && !isDesktopLg && mobileCompanionOpen ? (
            <div
              className="fixed inset-0 z-40 flex justify-end bg-mr-navy/35 backdrop-blur-[2px]"
              onClick={(event) => {
                if (event.target === event.currentTarget) closeMobileCompanion();
              }}
            >
              <aside
                role="dialog"
                aria-modal="true"
                aria-label="研究助手"
                data-testid="mobile-companion-drawer"
                className="mr-lumen-companion-surface flex h-full w-[min(420px,100vw)] flex-col border-l border-mr-border bg-white shadow-2xl"
              >
                <CompanionWorkspace
                  data={data}
                  stillMotion={stillMotion}
                  activeNav={route.nav}
                  focusedQuestionRef={focusedQuestion?.ref ?? null}
                  focusedQuestionTitle={focusedQuestion?.title ?? null}
                  onClearFocusedQuestion={() => setFocusedQuestion(null)}
                  onOpenHumanRequests={handleOpenHumanRequests}
                  onCollapse={closeMobileCompanion}
                  onToast={pushToast}
                />
              </aside>
            </div>
          ) : null}

          {showCompanionRail && !companionVisible ? (
            <button
              type="button"
              aria-label="展开研究助手"
              onClick={openCompanionSurface}
              className="fixed bottom-4 right-4 z-20 inline-flex items-center gap-2 rounded-full border border-mr-accent-border bg-white px-3.5 py-2 text-[12px] font-semibold text-mr-accent-fg-soft shadow-md hover:bg-mr-accent-soft transition-colors cursor-pointer"
            >
              <MessageSquare className="h-4 w-4" aria-hidden="true" />
              <span>研究助手</span>
            </button>
          ) : null}
        </div>
      </div>

      {/* Global Modals */}
      <HumanRequestModal
        open={route.humanRequestKind !== null}
        initialKind={route.humanRequestKind}
        data={data}
        onOpenChange={(open) => {
          if (!open) handleCloseHumanRequests();
        }}
        onToast={pushToast}
      />

      <QuestCreationModal
        open={route.creationMode !== null}
        mode={route.creationMode ?? "current"}
        data={data}
        stillMotion={stillMotion}
        onOpenChange={(open) => {
          if (!open) updateRoute((prev) => ({ ...prev, creationMode: null }), "replace");
        }}
        onOpenSettings={handleOpenSettings}
        onCreated={() => {
          updateRoute((prev) => ({ ...prev, creationMode: null, nav: "overview" }), "push");
          void data.refreshAll();
        }}
        onToast={pushToast}
      />

      <SettingsCenterModal
        open={route.settingsOpen}
        initialTab={route.settingsTab}
        data={data}
        stillMotion={stillMotion}
        onToggleStillMotion={toggleStillMotion}
        onOpenChange={(open) => {
          if (!open) updateRoute((prev) => ({ ...prev, settingsOpen: false }), "replace");
        }}
        onToast={pushToast}
      />

      <QuestCompletionModal
        open={completionModalOpen}
        onOpenChange={setCompletionModalOpen}
        completion={completion}
        onToast={pushToast}
      />

      {/* Polite Toast Stack */}
      {toasts.length > 0 ? (
        <div
          role="status"
          aria-live="polite"
          className="pointer-events-none fixed bottom-4 left-1/2 z-50 flex -translate-x-1/2 flex-col gap-2 w-[min(460px,calc(100vw-2rem))]"
        >
          {toasts.map((toast) => (
            <div
              key={toast.id}
              className={cn(
                "pointer-events-auto rounded-[11px] border px-3.5 py-2.5 text-[13px] font-medium shadow-md",
                toast.tone === "blocker"
                  ? "border-mr-blocker-border bg-mr-blocker-bg text-mr-blocker-fg"
                  : toast.tone === "caution"
                    ? "border-mr-caution-border bg-mr-caution-bg text-mr-caution-fg"
                    : toast.tone === "committed"
                      ? "border-mr-committed-border bg-mr-committed-bg text-mr-committed-fg"
                      : "border-mr-border bg-white text-mr-ink",
              )}
            >
              {toast.message}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
