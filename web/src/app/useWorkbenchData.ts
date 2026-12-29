import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchPreferences,
  followProjection,
  savePreferences,
  type PublicSnapshot,
  type UserPreferences,
} from "@/api";
import type { HostResourceSample } from "@/hostResourcesTypes";
import { useProjectionRecovery } from "@/projectionRecovery";
import { overviewQuestRef, useResearchOverview } from "@/researchOverviewApi";
import { useTimelineHistory } from "@/timelineHistoryApi";
import { useTimelineSummaries } from "@/timelineSummaries";
import { useWorkspaceStatus } from "@/workspaceStatus";
import type { ToastHandler, WorkbenchData, WorkbenchRoute } from "./types";

const DEFAULT_PREFERENCES: UserPreferences = {
  output_language: "zh",
  codex_fast_mode: false,
};

export function useWorkbenchData(
  route: WorkbenchRoute,
  onToast: ToastHandler,
): WorkbenchData {
  const [snapshot, setSnapshot] = useState<PublicSnapshot | null>(null);
  const [sseConnected, setSseConnected] = useState(false);
  const [milestoneTick, setMilestoneTick] = useState(0);
  const [preferences, setPreferences] = useState<UserPreferences>(DEFAULT_PREFERENCES);
  const [preferencesSaving, setPreferencesSaving] = useState(false);
  const [hostResources, setHostResources] = useState<HostResourceSample | null>(null);
  const [hostResourcesLoading, setHostResourcesLoading] = useState(false);
  const [hostResourcesError, setHostResourcesError] = useState<string | null>(null);

  const { status, error: statusError, refresh: refreshStatus } = useWorkspaceStatus(true);

  const sections = useMemo(
    () => ({
      includeAssets:
        route.nav === "library" ||
        route.nav === "writing" ||
        route.creationMode !== null ||
        route.manualParentRef !== null,
      includeHistory:
        route.nav === "tree" ||
        route.nav === "writing" ||
        route.nav === "overview" ||
        route.companionFocused,
    }),
    [route.nav, route.creationMode, route.manualParentRef, route.companionFocused],
  );

  const {
    reload: reloadSnapshot,
    observe: observeProjection,
    error: projectionError,
    updating: projectionUpdating,
    cursor,
  } = useProjectionRecovery(snapshot, setSnapshot, status, sections);

  const latestRevisionRef = useRef<number | null>(null);
  latestRevisionRef.current = snapshot?.revision ?? null;

  useEffect(() => {
    if (cursor === null) return;
    return followProjection(
      cursor,
      (revision) => observeProjection(revision),
      () => void reloadSnapshot(),
      (connected) => setSseConnected(connected),
      () => latestRevisionRef.current,
      () => setMilestoneTick((t) => t + 1),
      () => setMilestoneTick((t) => t + 1),
    );
  }, [cursor, observeProjection, reloadSnapshot]);

  const liveQuestRef =
    status?.foreground?.quest_ref ?? overviewQuestRef(snapshot);
  const activeQuestRef = route.questRef ?? liveQuestRef;

  const currentQuestGoal = snapshot?.research_space.current_quest.goal?.trim() || "";
  const activeQuestTitle =
    (currentQuestGoal.length > 90 ? `${currentQuestGoal.slice(0, 90)}…` : currentQuestGoal) ||
    status?.current_task?.title ||
    "Meta Research 工作台";

  const refreshRevision = (status?.revision ?? 0) + (snapshot?.revision ?? 0);

  const overviewState = useResearchOverview(
    snapshot,
    route.nav === "overview" || route.nav === "home",
    true,
    milestoneTick,
  );

  const timelineSummaries = useTimelineSummaries(
    activeQuestRef,
    Boolean(activeQuestRef && (route.nav === "overview" || route.nav === "home")),
  );

  const questionVersion = useMemo(() => {
    if (activeQuestRef && liveQuestRef && activeQuestRef !== liveQuestRef) {
      return `history:${activeQuestRef}`;
    }
    if (snapshot?.question_tree?.status !== "ready") return "unready";
    return snapshot.question_tree.items
      .map((item) => item.question_ref)
      .join(",");
  }, [activeQuestRef, liveQuestRef, snapshot?.question_tree]);

  const timelineHistory = useTimelineHistory(
    route.nav === "overview" ? activeQuestRef : null,
    liveQuestRef,
    questionVersion,
  );

  useEffect(() => {
    let active = true;
    void fetchPreferences()
      .then((prefs) => {
        if (active && prefs) setPreferences(prefs);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const updatePreferences = useCallback(
    async (patch: Partial<UserPreferences>) => {
      setPreferencesSaving(true);
      try {
        const updated = await savePreferences(patch);
        setPreferences(updated);
        onToast("偏好设置已保存。", "committed");
      } catch {
        onToast("保存偏好设置失败，请稍后重试。", "blocker");
      } finally {
        setPreferencesSaving(false);
      }
    },
    [onToast],
  );

  const hostResourcesAbortRef = useRef<AbortController | null>(null);
  const refreshHostResources = useCallback(async () => {
    hostResourcesAbortRef.current?.abort();
    const controller = new AbortController();
    hostResourcesAbortRef.current = controller;
    setHostResourcesLoading(true);
    setHostResourcesError(null);
    try {
      const response = await fetch("/api/v1/runtime/resources", {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      if (!response.ok) {
        setHostResourcesError(
          response.status === 503
            ? "宿主机资源探针暂未启用"
            : `资源监控暂时不可用（HTTP ${response.status}）`,
        );
        return;
      }
      const sample = (await response.json()) as HostResourceSample;
      setHostResources(sample);
    } catch {
      if (!controller.signal.aborted) {
        setHostResourcesError("暂时无法读取宿主机资源状态");
      }
    } finally {
      if (hostResourcesAbortRef.current === controller) {
        setHostResourcesLoading(false);
      }
    }
  }, []);

  useEffect(() => () => hostResourcesAbortRef.current?.abort(), []);

  const refreshAll = useCallback(async () => {
    await Promise.all([refreshStatus(), reloadSnapshot()]);
    overviewState.retry();
  }, [refreshStatus, reloadSnapshot, overviewState]);

  const effectiveOverview =
    activeQuestRef && liveQuestRef && activeQuestRef !== liveQuestRef
      ? timelineHistory.overview
      : overviewState.data;

  return {
    status,
    statusError,
    snapshot,
    projectionError,
    projectionUpdating,
    overview: effectiveOverview,
    overviewLoading:
      activeQuestRef && liveQuestRef && activeQuestRef !== liveQuestRef
        ? timelineHistory.overviewLoading
        : overviewState.loading,
    overviewError:
      activeQuestRef && liveQuestRef && activeQuestRef !== liveQuestRef
        ? timelineHistory.overviewError
          ? "历史课题总览暂时无法读取"
          : null
        : overviewState.error,
    timelineSummaries,
    timelineHistory: {
      quests: timelineHistory.quests,
      loading: timelineHistory.questLoading,
      error: timelineHistory.questError,
      questions: timelineHistory.questions,
      questionsLoading: timelineHistory.questionsLoading,
      questionsError: timelineHistory.questionsError,
      historicalOverview: timelineHistory.overview,
      historicalOverviewLoading: timelineHistory.overviewLoading,
      historicalOverviewError: timelineHistory.overviewError,
      refresh: timelineHistory.retry,
    },
    sseConnected,
    preferences,
    preferencesSaving,
    updatePreferences,
    hostResources,
    hostResourcesLoading,
    hostResourcesError,
    refreshHostResources,
    activeQuestRef,
    activeQuestTitle,
    refreshAll,
    refreshStatus,
    reloadSnapshot,
    refreshOverview: overviewState.retry,
    refreshRevision,
  };
}
