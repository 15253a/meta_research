import type { BundleSummaryView } from "./api";
import type {
  AuthoritativeBlock,
  HealthAlert,
  HealthCheckItem,
  SubmissionRevisionInfo,
} from "./runtimeAlerts";

type Health = { status: string; checks: HealthCheckItem[] };

export type RuntimeStatus = {
  schema_ref: "meta-research/runtime-status/v1";
  revision: number;
  revision_domain?: string;
  observed_at: string;
  updated_at: string;
  state: string;
  phase?: string | null;
  current_task: {
    kind: string;
    title: string;
    run_ref: string | null;
    target_ref: string | null;
    status: string;
    started_at?: string | null;
  } | null;
  waiting_reason: string | null;
  pending_requests: number;
  foreground: {
    quest_ref: string;
    stage: string;
    question_ref: string;
    cycle_ref: string;
    status?: string;
  } | null;
  bundle_summary?: BundleSummaryView | null;
  autonomous_deepfetch?: {
    request_ref: string;
    context_ref: string;
    quest_ref: string;
    status: string;
    run_ref: string | null;
    acquisition_status: string | null;
    started_at: string | null;
    updated_at: string | null;
  } | null;
  pending_quest_completion?: {
    quest_ref: string;
    source_outcome_ref: string;
    candidate_completion_ref: string;
    context_ref: string | null;
    decision: string | null;
  } | null;
  submission_revision?: SubmissionRevisionInfo | null;
  health_alerts?: HealthAlert[];
  authoritative_blocks?: AuthoritativeBlock[];
  health: Health;
};

// Shared across StrictMode remounts. A discarded view does not start a duplicate GET.
let pendingStatus: Promise<RuntimeStatus> | null = null;

export function readStatus(): Promise<RuntimeStatus> {
  if (pendingStatus) return pendingStatus;
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), 4_000);
  const request = (async () => {
    const response = await fetch("/api/v1/status", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`status_unavailable:${response.status}`);
    const value = (await response.json()) as RuntimeStatus;
    if (
      value.schema_ref !== "meta-research/runtime-status/v1" ||
      !Number.isInteger(value.revision) ||
      !value.observed_at ||
      !value.updated_at ||
      !value.health?.checks
    ) {
      throw new Error("status_response_invalid");
    }
    return value;
  })().finally(() => {
    window.clearTimeout(deadline);
    if (pendingStatus === request) pendingStatus = null;
  });
  pendingStatus = request;
  return request;
}
