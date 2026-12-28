import { useCallback, useEffect, useRef, useState } from "react";
import type { BundleSummaryView, PublicSnapshot } from "./api";
import type { OverviewCycleTarget } from "./targetResearchFacts";

export type OverviewStage = "idea" | "plan" | "bundle" | "reasoning";

export type OverviewSource = {
  commit_ref?: string | null;
  request_ref?: string | null;
  run_ref?: string | null;
  outcome_ref?: string | null;
  content_ref?: string | null;
  content_hash?: string | null;
  [key: string]: unknown;
};

export type OverviewFinding = {
  text: string;
  text_field?: string;
  quest_ref: string;
  question_ref: string;
  cycle_ref: string;
  cycle_ordinal: number | null;
  stage: "reasoning";
  epoch: number;
  source: OverviewSource;
};

export type OverviewStageArtifact = {
  stage: OverviewStage;
  status: "accepted" | "report_accepted" | "skipped" | "unavailable";
  epoch: number;
  source: OverviewSource;
  content: Record<string, unknown> | null;
  transition?: Record<string, unknown> | null;
  reason: { code: string } | null;
};

export type OverviewIdeaSkeleton = {
  kind?: string | null;
  candidates: { key?: string; title: string; summary?: string | null; unknowns?: string }[];
  recommendation?: string | null;
  no_viable?: { summary?: string; considered?: { approach?: string; why_unviable?: string }[] } | null;
};

export type OverviewPlanSkeleton = {
  rationale?: string | null;
  obligations?: { key: string; statement: string; status?: string }[];
  work_briefs: { key: string; title: string; goal?: string | null; obligation_keys?: string[]; metric_keys?: string[] }[];
  bundle_disposition?: string | null;
};

export type OverviewReasoningSkeleton = {
  essence?: string | null;
  big_picture?: string | null;
  key_findings_count?: number | null;
  cruxes_count?: number | null;
  reframing?: string | null;
  transition_kind?: string | null;
  transition_label?: string | null;
};

export type OverviewCycle = {
  cycle_ref: string;
  question_ref: string;
  ordinal: number | null;
  stages: Partial<Record<OverviewStage, OverviewStageArtifact[]>>;
  idea?: OverviewIdeaSkeleton;
  plan?: OverviewPlanSkeleton;
  bundle_summary?: BundleSummaryView | null;
  targets?: OverviewCycleTarget[];
  reasoning?: OverviewReasoningSkeleton;
  stage_sessions?: Partial<Record<OverviewStage, string>>;
};

export type ResearchOverviewData = {
  schema_ref: "meta-research/research-overview/v1";
  projection_hash?: string;
  status: "ready" | "limited" | "idle";
  quest_ref: string | null;
  question_ref: string | null;
  cycle_ref: string | null;
  cycle_ordinal: number | null;
  foreground: PublicSnapshot["research_control"]["foreground"];
  findings: { quest: OverviewFinding[]; question: OverviewFinding[]; cycle: OverviewFinding[] };
  cycles: OverviewCycle[];
  reason: { code: string } | null;
};

export function overviewQuestRef(snapshot: PublicSnapshot | null): string | null {
  const current = snapshot?.research_space.current_quest;
  if (current?.status === "ready" && current.quest_ref) return current.quest_ref;
  return snapshot?.research_control.foreground?.quest_ref ?? snapshot?.research_control.quest_ref ?? null;
}

/** Read-only projection. Request identity is checked before exposing a result. */
export function useResearchOverview(
  snapshot: PublicSnapshot | null,
  active = true,
  refreshOnRevision = true,
  milestoneTick = 0,
) {
  const questRef = overviewQuestRef(snapshot);
  const cycleRef = snapshot?.research_control.foreground?.cycle_ref ?? null;
  const questionRef = snapshot?.research_control.foreground?.question_ref ?? null;
  // Visible summaries refresh when a stage/result/target commit changes or a milestone fires.
  const revision = refreshOnRevision ? snapshot?.revision : undefined;
  const resultVersion = JSON.stringify([
    snapshot?.research_control.foreground?.stage, snapshot?.research_control.foreground?.epoch,
    snapshot?.idea_stage?.stage_commit, snapshot?.idea_stage?.outcome_acceptance?.outcome_ref,
    snapshot?.plan_stage?.stage_commit, snapshot?.plan_stage?.plan_acceptance?.outcome_ref,
    snapshot?.bundle_stage?.stage_commit, snapshot?.bundle_stage?.disposition?.report_disposition,
    snapshot?.bundle_stage?.target_commits.length, snapshot?.bundle_stage?.target_graph.targets.length,
    snapshot?.reasoning_stage?.stage_commit, snapshot?.reasoning_stage?.reasoning_acceptance?.outcome_ref,
    milestoneTick,
  ]);
  const identity = JSON.stringify([snapshot?.revision_domain, questRef, cycleRef, questionRef]);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    identity: string;
    data: ResearchOverviewData | null;
    error: string | null;
    loading: boolean;
  }>({ identity: "", data: null, error: null, loading: false });
  const retry = useCallback(() => setAttempt((value) => value + 1), []);
  const queryVersion = JSON.stringify([resultVersion, revision, attempt]);
  const latestQueryVersion = useRef(queryVersion);
  latestQueryVersion.current = queryVersion;
  const refresh = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (!active || !questRef) return;
    const controller = new AbortController();
    let running = false;
    let failures = 0;
    let retryAt = 0;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let requestedVersion: string | null = null;
    const read = async () => {
      if (controller.signal.aborted || running || requestedVersion === latestQueryVersion.current) return;
      clearTimeout(retryTimer);
      if (Date.now() < retryAt) {
        retryTimer = setTimeout(() => { requestedVersion = null; void read(); }, retryAt - Date.now());
        return;
      }
      running = true;
      requestedVersion = latestQueryVersion.current;
      const request = new AbortController();
      const cancel = () => request.abort();
      controller.signal.addEventListener("abort", cancel, { once: true });
      const deadline = setTimeout(cancel, 22_000);
      let retryAfter = 0;
      setResult((previous) => ({
        identity,
        data: previous.identity === identity ? previous.data : null,
        error: null,
        loading: true,
      }));
      try {
        const response = await fetch(`/api/v1/research-overview?${new URLSearchParams({ quest_ref: questRef })}`, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
          signal: request.signal,
        });
        if (response.status === 503) {
          const value = response.headers.get("Retry-After");
          const seconds = value === null ? NaN : Number(value);
          retryAfter = Number.isFinite(seconds)
            ? Math.max(0, seconds * 1000)
            : Math.max(0, Date.parse(value ?? "") - Date.now()) || 0;
        }
        if (!response.ok) throw new Error(`research_overview_unavailable:${response.status}`);
        const data = (await response.json()) as ResearchOverviewData;
        if (
          data.schema_ref !== "meta-research/research-overview/v1" ||
          !Array.isArray(data.cycles) ||
          !data.findings ||
          !Array.isArray(data.findings.quest) ||
          !Array.isArray(data.findings.question) ||
          !Array.isArray(data.findings.cycle)
        ) {
          throw new Error("research_overview_invalid_response");
        }
        if (
          data.quest_ref !== questRef ||
          (cycleRef && data.cycle_ref !== cycleRef) ||
          (questionRef && data.question_ref !== questionRef)
        ) {
          throw new Error("research_overview_scope_changed");
        }
        if (!controller.signal.aborted) {
          failures = 0;
          retryAt = 0;
          setResult({ identity, data, error: null, loading: false });
        }
      } catch (caught) {
        if (!controller.signal.aborted) {
          failures++;
          setResult((previous) => ({
            identity,
            data: previous.identity === identity ? previous.data : null,
            error: caught instanceof Error ? caught.message : "research_overview_unavailable",
            loading: false,
          }));
          retryAt = Date.now() + Math.max(retryAfter, Math.min(2_000 * 2 ** Math.min(failures - 1, 4), 30_000));
          retryTimer = setTimeout(() => { requestedVersion = null; void read(); }, retryAt - Date.now());
        }
      } finally {
        clearTimeout(deadline);
        controller.signal.removeEventListener("abort", cancel);
        running = false;
        // Same-scope revisions must not cancel a slow history read. Deliver
        // that cut first, then coalesce intervening updates into one new read.
        if (!controller.signal.aborted && requestedVersion !== latestQueryVersion.current) void read();
      }
    };
    refresh.current = read;
    void read();
    return () => {
      controller.abort();
      clearTimeout(retryTimer);
      if (refresh.current === read) refresh.current = null;
    };
  }, [active, questRef, cycleRef, questionRef, identity]);

  useEffect(() => {
    refresh.current?.();
  }, [queryVersion]);

  const current = active && questRef && result.identity === identity;
  return {
    data: current ? result.data : null,
    error: current ? result.error : null,
    loading: current ? result.loading : false,
    retry,
  };
}
