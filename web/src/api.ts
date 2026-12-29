import type { ServerMaterialSelection, WorkMaterialReceipt, WorkMaterialReference } from "./workMaterialApi";
import type {
  ManualCreationAcceptedMaterialBindingView,
  ManualCreationDraftingTurn,
  ManualCreationReceiptState,
  ManualQuestionContent,
  ManualQuestionCreationView,
} from "./manualCreationTypes";

import {
  resolveAuthoritativeBlockWithRefresh as resolveBlockCore,
  type AuthoritativeBlock,
  type AuthoritativeBlockActionPayload,
  type AuthoritativeBlockActionResult,
  type HealthAlert,
  type SubmissionRevisionInfo,
} from "./runtimeAlerts";

export type ReadinessCheck = {
  name: string;
  status: "ready" | "stale" | "unavailable";
  revision?: number;
  count?: number;
  reason?: { code?: string; message?: string };
  parked?: boolean;
  warning?: string;
};

export type OwnerSnapshot = {
  status: "ready" | "unavailable";
  revision: number;
  facts: Record<string, string | number | boolean | null>;
};

export type UnavailableCapability = {
  capability: string;
  status: "capability_unavailable";
  reason: { code: string; message?: string };
};

export type AssetReceipt = {
  issuer: string;
  kind: string;
  receipt_ref: string;
  subject_ref: string;
  payload_hash: string;
};

export type AssetEvidenceBinding = {
  asset_ref: string;
  version_ref: string;
  content_hash: string;
  manifest_hash: string;
  receipt: AssetReceipt;
};

export type AssetChangeImpact = {
  work_ref: string;
  judgment: "unaffected" | "recheck" | "redo" | "unknown";
  explanation: string;
};

export type AssetChangeKind = "initial" | "supplement" | "substantive_change" | "correction" | "retirement";

export type AssetChangeFact = {
  change_ref: string;
  kind: AssetChangeKind;
  version_ref: string;
  predecessor_version_ref: string | null;
  explanation: string;
  error?: string;
  scope?: string;
  evidence_bindings?: AssetEvidenceBinding[];
  impact?: AssetChangeImpact[];
  no_affected_work_explanation?: string;
  receipt: AssetReceipt;
  accepted_at: number;
};

export type AssetLifecycle = {
  asset_ref: string;
  revision: number;
  current_version_ref: string | null;
  versions: {
    version_ref: string;
    state: "current" | "superseded" | "retired" | "unselected";
    predecessor_version_ref: string | null;
    successor_version_refs: string[];
    changes: AssetChangeFact[];
  }[];
  changes: AssetChangeFact[];
};

type AssetChangeBasis = {
  predecessor_version_ref: string;
  expected_revision: number;
  explanation: string;
};

export type AssetChangeRequest = AssetChangeBasis & (
  | { kind: "supplement" | "substantive_change" }
  | {
      kind: "correction";
      error: string;
      scope: string;
      evidence_bindings: AssetEvidenceBinding[];
      impact: AssetChangeImpact[];
      no_affected_work_explanation?: string;
    }
);

export type AssetRetirementRequest = {
  expected_revision: number;
  expected_reference_revision: number;
  explanation: string;
  low_value: true;
  obsolete: true;
  incorrect: true;
  impact_understood: true;
  has_explanation_value: false;
};

export type ResearchAssetItem = {
  asset_ref: string;
  version_ref: string;
  memory_ref: string;
  version_number: number;
  source_kind: string;
  display_name: string;
  media_type: string;
  content_hash: string;
  manifest_hash: string;
  byte_count: number;
  provenance: Record<string, unknown>;
  custody_modes: string[];
  integrity: string;
  availability: string;
  verification_observed_at: number | null;
  verification_pending: boolean;
  accepted_at: number;
  receipt: AssetReceipt;
};

export type ResearchAssetCustody = {
  version_ref: string;
  custody_ref: string;
  custody_mode: "managed" | "linked_local";
  source_locator: string | null;
  locator_receipted: boolean;
  locator_bound_at: number | null;
  locator_receipt: AssetReceipt | null;
  established_at: number;
  receipt: AssetReceipt;
};

export type ResearchAssetRole = {
  role_ref: string;
  version_ref: string;
  asset_ref: string;
  asset_hash: string;
  manifest_hash: string;
  role: "evidence" | "quest_source_material";
  quest_ref: string;
  accepted_at: number;
  asset_receipt: AssetReceipt;
  receipt: AssetReceipt;
};

export type ResearchAssetHold = {
  hold_ref: string;
  version_ref: string;
  reason: string;
  active: boolean;
  placed_at: number;
  released_at: number | null;
  placement_receipt: AssetReceipt;
  release_receipt: AssetReceipt | null;
};

export type AssetReleaseAssessment = {
  assessment_ref: string;
  version_ref: string;
  expected_reference_revision: number | null;
  observed_reference_revision: number | null;
  active_reference_refs: string[];
  active_hold_refs: string[];
  eligible: boolean;
  reason_codes: string[];
  assessed_at: number;
  receipt: AssetReceipt;
};

export type ResearchAssetsView = {
  loaded?: boolean;
  status: "ready";
  revision: number;
  inventory_revision: number;
  items: ResearchAssetItem[];
  custodies: ResearchAssetCustody[];
  roles: ResearchAssetRole[];
  holds: ResearchAssetHold[];
  release_assessments: AssetReleaseAssessment[];
  reference_revision: number;
  offset: number;
  limit: number;
  total_count: number;
  has_more: boolean;
};

export type ResearchAssetDetail = ResearchAssetItem & {
  lifecycle: AssetLifecycle;
  revision: number;
  inventory_revision: number;
  custodies: ResearchAssetCustody[];
  roles: ResearchAssetRole[];
  holds: ResearchAssetHold[];
  release_assessments: AssetReleaseAssessment[];
  reference_revision: number;
};

export type AssetHistoryPage<T> = {
  items: T[];
  limit: number;
  has_more: boolean;
  next_cursor: string | null;
};

export type AssetIntakeRequest = {
  source_kind:
    | "text"
    | "file"
    | "directory"
    | "local_path"
    | "repository"
    | "link"
    | "system_artifact";
  custody_mode: "managed" | "linked_local";
  display_name: string;
  media_type: string;
  text?: string;
  content_base64?: string;
  source_locator?: string;
  provenance?: Record<string, unknown>;
  asset_ref?: string;
  change?: AssetChangeRequest;
  asynchronous?: boolean;
};

export type AssetIntakeResult = {
  job_ref: string;
  status: "queued" | "processing" | "accepted" | "failed";
  source_kind: string;
  custody_mode: string;
  attempt_count: number;
  asset: null | (ResearchAssetItem & { provenance?: Record<string, unknown> });
  failure: null | { code: string };
};

export type ScopedAssetIntakeContext = {
  kind: "quest_creation";
  ref: string;
};

export type ScopedAssetIntakePointer = {
  job_ref: string;
  write_slot: string;
  context: ScopedAssetIntakeContext;
  display_name: string;
  operation_ref?: string;
};

export type LiteratureMode = "oa_then_institution" | "oa_only" | "provided_only";
export type ResearchStyle = "focus" | "balanced" | "open";

export type QuestDraft = {
  goal: string;
  completion_criteria: string;
  time_budget: string;
  research_style: ResearchStyle;
  route: "direct" | "deepfetch";
  resource_envelope_ref: string | null;
  resource_envelope_hash: string | null;
  literature: {
    mode: LiteratureMode;
    library_entry_url: string;
    institution_required?: boolean;
    scope_exclusions: string;
    accepted_material_bindings: Array<Record<string, unknown>>;
  };
  background_and_initial_direction: string;
  material_manifest?: CreationMaterialManifest;
};

export type CreationMaterialManifest = {
  entries: Array<{ material_key: string; relative_path: string; sha256: string; bytes: number }>;
  submissions: Array<{ submission_ref: string; complete: boolean }>;
};

export type CreationAnchor = {
  kind: "quest_initialization" | "manual_question_creation";
  ref: string;
  generation: number | null;
  draft_revision: number;
  draft_hash: string;
};

export type CreationReadWitness = {
  witness_ref: string;
  operation_ref: string;
  reference_ref: string;
  path: string;
  observation_ref: string;
  offset: number;
  length: number;
  chunk_sha256: string;
};

export type CreationInputIdentity = {
  anchor: CreationAnchor;
  material_set_hash: string;
  consumed: CreationReadWitness[];
};

export type CreationMaterialSource =
  | { kind: "material_reference"; reference_ref: string }
  | { kind: "original_file"; reference_ref: string; path: string; observation_ref: string }
  | { kind: "work_file"; work_ref: string; path: string; trial_ref: string | null };

export type CreationResearchBasis = {
  basis_ref: string;
  basis_hash: string;
  kind: "prepared" | "literature_revised";
  freshness: "current" | "stale";
  human_reviewed_draft?: { revision: number; hash: string } | null;
  input_identity?: CreationInputIdentity | null;
  input_identity_hash?: string | null;
  predecessor?: { basis_ref: string; basis_hash: string; kind: string } | null;
  applicability?: {
    predecessor: { basis_ref: string; basis_hash?: string; kind: string };
    change_summary: string;
    literature_decisions: Array<{
      snapshot_ref: string;
      disposition: "retain" | "discard";
      reason: string;
    }>;
  } | null;
  inherited_literature?: Array<{
    snapshot: { snapshot_ref: string; snapshot_hash?: string; binding?: { run_ref?: string } };
    original_basis: { basis_ref: string; basis_hash?: string; kind: string };
    applicability?: { disposition?: string; reason?: string };
  }>;
  material_references?: {
    anchor: CreationAnchor;
    references: Array<{ reference_ref: string; submission_ref: string; source: ServerMaterialSelection; description: string }>;
    set_hash: string;
  };
  understanding: {
    materials: Array<{
      material_key: string;
      summary: string;
      read_status: "read" | "partial" | "unread";
      unread_scope: string;
    }>;
    key_findings: Array<{
      text: string;
      kind: "observed" | "inferred";
      sources: Array<{ material_key: string; location: string }>;
    }>;
    gaps_and_conflicts: Array<{
      text: string;
      sources: Array<{ material_key: string; location: string }>;
    }>;
  };
  sources: Array<{ material_key: string; relative_path: string; selection_reason: string | null;
    source?: CreationMaterialSource;
    inherited_from?: { basis_ref: string; basis_hash?: string; kind: string };
    custody?: "managed" | "linked_local" | null;
    binding?: AssetEvidenceBinding | null;
    intake_state?: "pending" | "accepted" | "failed" | null;
    coverage?: { read_status?: "read" | "partial" | "unread"; summary?: string; unread_scope?: string; kind?: "read" | "partial" | "unread"; unread_description?: string } }>;
  corrections: Array<{
    subject: string;
    disposition: string;
    explanation: string;
    material_keys?: string[];
    citations: Array<{ paper_id: string; locator?: string }>;
  }>;
  search_assessment: { assessment: string; completion: string; limitations: string[] } | null;
};

export type QuestDraftValue = QuestDraft;

export type QuestDraftWriteBasis = {
  revision: number;
  hash: string;
};

export type QuestionProposalWriteBasis = {
  draftRevision: number;
  draftHash: string;
  proposalRef: string | null;
  proposalHash: string | null;
};

export type QuestionContent = {
  title: string;
  objective: string;
  completion_criteria: string;
  background: string;
  scope_and_constraints: string;
};

export type ReceiptState =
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
      status: "rejected" | "stale";
      reason: { code: string };
    };

export type AggregateReceiptState = {
  status: "accepted";
  issuer: string;
  kind: "quest_source_material_role_set";
  role_refs: string[];
  receipts: Array<Extract<ReceiptState, { status: "accepted" }>>;
};

export type QuestReceiptState = ReceiptState | AggregateReceiptState;

export type ComputeDevice = {
  uuid: string;
  name: string;
  memory_total_mib: number;
};

export type QuestComputeSnapshot = {
  snapshot_ref: string;
  status: "ready" | "unavailable";
  adapter_kind: string;
  observed_at: number;
  devices: ComputeDevice[];
  reason: null | { code: string };
};

export type QuestResourceEnvelope = {
  ref: string;
  hash: string;
  schema_ref: string;
  status: "current" | "stale";
  host_snapshot_ref: string;
  time_budget: QuestDraft["time_budget"];
  time_budget_policy?: "advisory";
  hard_ceiling: {
    kind: "wall_clock" | "open_ended";
    seconds: number | null;
  };
  selected_device_uuids: string[];
};

export type DeepFetchRun = {
  run_ref: string;
  status: "admitted" | "running" | "executed" | "failed" | "cancelled";
  attempt_ref: string | null;
  attempt_generation: number;
  attempt_started_at: number | null;
  attempt_completed_at: number | null;
  provider_operation_retry_permitted: boolean;
  root_session_ref: string;
  native_session_ref: string | null;
  fence_ref: string | null;
  runtime_binding_hash: string;
  execution_receipt: Extract<ReceiptState, { status: "accepted" }> | null;
  failure: null | { code: string };
};

export type DeepFetchActivityEvent = {
  sequence: number;
  category:
    | "session"
    | "web_search"
    | "web_fetch"
    | "analysis"
    | "acquisition"
    | "search_source"
    | "mcp_tool";
  status: "running" | "completed" | "failed";
  label: string;
};

export type AcquisitionSessionProjection = {
  session_ref: string;
  status:
    | "probing"
    | "ready"
    | "waiting_user"
    | "unavailable"
    | "acquiring"
    | "cancelled";
  freshness: "current" | "stale";
  mode: QuestDraft["literature"]["mode"];
  preflight_generation: number;
  request_count: number;
  current_request_id: string | null;
  slot_held: boolean;
  browser_context: "verified" | "unavailable";
  reason: null | { code: string };
};

export type LiteratureSnapshot = {
  status: "accepted";
  snapshot_ref: string;
  request_ref: string;
  initialization_id: string;
  draft_revision: number;
  draft_hash: string;
  scope_hash: string;
  completion: "complete" | "limited" | "honest_empty";
  summary_ref: string;
  summary_hash: string;
  papers_ref: string;
  papers_hash: string;
  fulltexts_ref: string;
  fulltexts_hash: string;
  limitations: string[];
  snapshot_hash: string;
  paper_count: number;
  fulltext_count: number;
  receipt: Extract<ReceiptState, { status: "accepted" }>;
  creation_context_kind?: "manual_question_creation";
  creation_context_ref?: string;
  quest_ref?: string;
};

export type DeepFetchProjection = {
  request_ref: string;
  correlation_ref: string;
  basis_revision: number;
  basis_hash: string;
  scope_hash: string;
  status: "queued" | "running" | "accepting" | "succeeded" | "failed" | "cancelled";
  activity:
    | "waiting_for_runtime"
    | "web_research"
    | "accepting_assets"
    | "proposal_drafting"
    | "complete"
    | "needs_retry"
    | "cancelled";
  progress: { completed: number; total: number };
  recent_events: DeepFetchActivityEvent[];
  last_activity_at?: number | null;
  last_stdout_at?: number | null;
  heartbeat_at?: number | null;
  stdout_bytes?: number | null;
  freshness: "current" | "stale";
  authorization_receipt: Extract<ReceiptState, { status: "accepted" }>;
  run: DeepFetchRun | null;
  preparation?: {
    ref: string;
    started_at: number | null;
    completed_at: number | null;
    operation_state: "active" | "failed" | "unknown_outcome" | "sealed" | null;
    retry_permitted: boolean;
  };
  literature_snapshot: LiteratureSnapshot | null;
  failure: null | { code: string };
};

export type IntentSessionTurn = {
  ref: string;
  ordinal: number;
  basis_revision: number;
  basis_hash: string;
  user_content: string;
  user_content_hash: string;
  assistant_status: "queued" | "running" | "completed" | "unavailable" | "failed";
  assistant_content: string | null;
  assistant_content_hash: string | null;
  reason: null | { code: string };
  native_session_generation?: number;
  native_session_ref?: string | null;
};

export type TargetAssertion = {
  owner: string;
  operation: string;
  may_change: string[];
  will_not_change: string[];
  preconditions: string[];
  risks: string[];
  stale_if: string[];
  bindings: Record<string, unknown>;
  target_hash: string;
};

export type QuestCapability =
  | { status: "ready" }
  | Omit<UnavailableCapability, "capability">;

export type QuestCreationView = {
  work_materials?: WorkMaterialReceipt[];
  initialization_id: string;
  creation_basis?: CreationResearchBasis | null;
  creation_context: "quest_initialization";
  route: "direct" | "deepfetch";
  status:
    | "draft"
    | "proposal_generating"
    | "proposal_ready"
    | "proposal_stale"
    | "dispatching"
    | "partial"
    | "recovering"
    | "unavailable"
    | "completed"
    | "cancelled";
  quest_draft: {
    revision: number;
    hash: string;
    schema_ref: string;
    value: QuestDraftValue;
  };
  compute: QuestComputeSnapshot | null;
  resource_envelope: QuestResourceEnvelope | null;
  proposal_generation: null | {
    ref: string;
    basis_revision: number;
    basis_hash: string;
    status:
      | "queued"
      | "running"
      | "succeeded"
      | "capability_unavailable"
      | "failed";
    adapter_kind: string;
    attempt_count: number;
    created_at?: number | null;
    started_at?: number | null;
    completed_at?: number | null;
    proposal_ref?: string;
    proposal_hash?: string;
    failure: null | { code: string };
    literature_snapshot_ref: string | null;
  };
  proposal: null | {
    ref: string;
    revision: number;
    hash: string;
    basis_revision: number;
    basis_hash: string;
    status: "current" | "incomplete" | "stale";
    content: QuestionContent;
    literature_snapshot_ref: string | null;
  };
  confirmation_preview: null | {
    ref: string;
    hash: string;
    schema_ref: string;
    basis_revision: number;
    basis_hash: string;
    proposal_ref: string;
    proposal_hash: string;
    status: "current" | "stale" | "consumed";
    target_assertions: TargetAssertion[];
    will_happen: string[];
    will_not_happen: string[];
    feed_revision: number | null;
  };
  intent_session: null | {
    ref: string;
    status: "open" | "closed";
    turns: IntentSessionTurn[];
    native_session_generation?: number;
    native_session_ref?: string | null;
    native_sessions?: Array<{ generation: number; native_session_ref: string | null; created_at: number }>;
    can_start_new_session?: boolean;
    switch_block_reason?: string | null;
    workspace_ref?: string | null;
    workspace_path?: string | null;
  };
  acquisition_session: AcquisitionSessionProjection | null;
  deepfetch: DeepFetchProjection | null;
  capabilities: {
    direct: QuestCapability;
    first_question_deepfetch: QuestCapability;
    accepted_material_basis: QuestCapability;
  };
  receipts: Record<
    | "human_confirmation"
    | "quest_goal"
    | "broad_research_authorization"
    | "question_content"
    | "question_identity"
    | "cycle_activation",
    ReceiptState
  > & {
    quest_source_material?: QuestReceiptState;
  };
  recovery: null | {
    state: string;
    first_missing_step: string | null;
    attempt_count: number;
    reason: null | { code: string };
    next_retry_at: number | null;
  };
  canonical_empty_advancement: boolean;
  quest_ref?: string;
  memory_ref?: string;
  question_ref?: string;
  cycle_ref?: string;
};

export type QuestionTreeItem = {
  question_ref: string;
  quest_ref: string;
  parent_question_ref: string | null;
  title: string | null;
  objective: string | null;
  content_ref: string;
  content_hash: string;
  schema_ref: string;
  question_receipt_ref: string;
  lifecycle_status: "active" | "pruned" | "unavailable";
  lifecycle_revision: number | null;
  cycle_binding: {
    status: "bound" | "not_bound" | "unavailable";
    cycle_ref: string | null;
    foreground: null | {
      quest_ref: string;
      cycle_ref: string;
      question_ref: string;
      stage: string;
      epoch: number;
      status: string;
      grant_ref: string;
      grant_status: string;
      safe_point_ref: string | null;
      pending_operation_ref: string | null;
      owner_revision: number;
    };
    reason: { code: string } | null;
  };
  related_human_requests: {
    status: "ready" | "unavailable";
    items: Array<{
      request_ref: string;
      issuer: string;
      kind: string;
      status: string;
      revision: number;
      bindings: Array<{
        source: "target_assertion" | "direct_waiter";
        waiter_ref?: string;
        field: string;
        ref: string;
      }>;
    }>;
    reason: { code: string } | null;
  };
  furthest_accepted_stage_result?: null | {
    status: "accepted";
    source: "stage_projection";
    stage: "Idea" | "Plan" | "Bundle" | "Reasoning";
    kind: string;
    result_ref: string;
    disposition?: string | null;
  };
};

export type QuestionTreeProjection = { loaded?: boolean } & (
  | {
      status: "ready";
      items: QuestionTreeItem[];
      reason: null;
    }
  | {
      status: "unavailable";
      reason: { code: string; message?: string };
      items: [];
    }
  | {
      status: "capability_unavailable";
      reason: { code: string; message?: string };
      items: [];
    });

export type QuestionHistoryEvent = {
  action: "accepted" | "prune" | "restore";
  question_ref: string;
  affected_question_refs: string[];
  status: "active" | "pruned";
  lifecycle_revision: number;
  record_ref: string;
  prune_record_ref: string | null;
  restore_record_ref: string | null;
  base_graph_version: number | null;
  committed_graph_version: number | null;
  receipt_ref: string;
  receipt_hash: string;
  recorded_at: number | null;
};

export type QuestionHistoryView = {
  status: "ready" | "absent" | "unavailable";
  question_ref: string;
  question: null | {
    question_ref: string;
    quest_ref: string;
    parent_question_ref: string | null;
    initialization_id: string;
    context_ref: string | null;
    content: {
      content_ref: string;
      content_hash: string;
      schema_ref: string;
      document: QuestionContent;
    };
    receipts: {
      content_acceptance: AssetReceipt;
      question_acceptance: AssetReceipt;
      confirmation_ref: string;
      confirmation_hash: string | null;
    };
  };
  lifecycle: null | {
    question_ref: string;
    quest_ref: string;
    status: "active" | "pruned";
    revision: number;
    owner_revision: number;
    updated_at: number;
  };
  events: QuestionHistoryEvent[];
  offset: number;
  limit: number;
  total_count: number;
  has_more: boolean;
  reason: { code: string } | null;
};

export type QuestionEvidenceView = {
  status: "ready" | "absent" | "unavailable";
  question_ref: string;
  quest_ref: string | null;
  binding: null | {
    cycle_ref: string;
    request_ref: string;
    context_pack_ref: string;
    context_pack_hash: string;
    evidence_reference_revision: number;
    question_receipt_ref: string;
    question_receipt_hash: string;
  };
  items: Array<{
    evidence_ref: string;
    role: ResearchAssetRole;
    asset: ResearchAssetItem;
  }>;
  reason: ({ code: string; quest_evidence_role_count?: number }) | null;
};

export type ManualQuestionCreationCapability =
  | {
      status: "ready";
      creation_mode: "ManualCreation";
      deepfetch: QuestCapability;
      explicit_waiver: QuestCapability;
    }
  | {
      status: "capability_unavailable";
      creation_mode: "ManualCreation";
      reason: { code: string; message?: string };
      deepfetch?: never;
      explicit_waiver?: never;
    };

export type ManualAcceptedMaterialBinding = {
  asset_ref: string;
  version_ref: string;
  content_hash: string;
  manifest_hash: string;
  receipt: AssetReceipt & { status: "accepted" };
};

export type ManualRawReceiptState =
  | { status: "not_attempted" | "pending"; reason?: { code: string; upstream_step?: string } }
  | ({ status: "accepted" } & Partial<AssetReceipt>)
  | {
      status: "rejected" | "stale" | "unavailable";
      reason: { code: string; upstream_step?: string };
    };

export type ManualQuestionCreationRawView = {
  work_materials?: WorkMaterialReceipt[];
  creation_basis?: CreationResearchBasis | null;
  quest_goal?: {
    goal: string;
    completion_criteria: string;
    background?: string | null;
    revision_ref?: string | null;
    status?: string | null;
  } | null;
  suggested_proposal?: QuestionContent | null;
  ai_draft_status?: string | null;
  schema_ref: "meta-research/manual-question-creation/v1";
  context_ref: string;
  creation_mode: "ManualCreation";
  generation: number;
  quest_ref: string;
  quest_initialization_id: string;
  parent_question_ref: string;
  status:
    | "draft"
    | "seed_confirmed"
    | "research_pending"
    | "research_ready"
    | "confirmed"
    | "recovering"
    | "completed"
    | "cancelled";
  seed: null | {
    ref: string;
    hash: string;
    value: {
      intent: string;
      fields: QuestionContent;
      accepted_material_bindings: ManualAcceptedMaterialBinding[];
      deepfetch_preference: "use" | "skip" | "later";
    };
    receipt: AssetReceipt & { status: "accepted" };
  };
  research_path: {
    status: "not_selected" | "pending" | "queued" | "running" | "ready" | "waived" | "failed" | "cancelled";
    basis_hash?: string | null;
    deepfetch: null | {
      request_ref: string;
      status: "pending" | "queued" | "running" | "accepting" | "succeeded" | "failed" | "cancelled";
      run_ref: string | null;
      attempt_ref?: string | null;
      started_at?: number | null;
      updated_at?: number | null;
      recent_events?: DeepFetchActivityEvent[];
      last_activity_at?: number | null;
      last_stdout_at?: number | null;
      heartbeat_at?: number | null;
      stdout_bytes?: number | null;
      snapshot_ref: string | null;
      literature_snapshot?: null | {
        snapshot_ref?: string;
        request_ref?: string;
        creation_context_kind?: "manual_question_creation";
        creation_context_ref?: string;
        quest_ref?: string;
        receipt: AssetReceipt & { status: "accepted" };
      };
      failure: null | { code: string };
    };
    waiver: null | {
      status: "accepted";
      ref: string;
      decision_hash: string;
      hash: string;
      receipt: AssetReceipt & { status: "accepted" };
    };
  };
  proposal: null | {
    ref: string;
    revision: number;
    hash: string;
    basis_hash: string;
    content: QuestionContent;
    status: "current" | "confirmed" | "stale";
  };
  confirmation: null | {
    proposal_ref: string;
    proposal_hash: string;
    hash: string;
    receipt: AssetReceipt & { status: "accepted" };
  };
  drafting_session: null | {
    ref: string;
    status: "open" | "closed";
    turns: Array<{
      ref: string;
      ordinal: number;
      basis_hash: string;
      user_content: string;
      assistant_status: "queued" | "running" | "completed" | "unavailable" | "failed";
      assistant_content: string | null;
      reason: null | { code: string };
    }>;
  };
  receipts: {
    seed: ManualRawReceiptState;
    research: ManualRawReceiptState;
    confirmation: ManualRawReceiptState;
    content: ManualRawReceiptState;
    question: ManualRawReceiptState;
  };
  recovery: null | {
    first_missing_step: string | null;
    attempt_count: number;
    reason: null | { code: string };
    next_retry_at: number | null;
  };
  question_anchor: null | {
    question_ref: string;
    quest_ref: string;
    parent_question_ref: string;
    content_ref: string;
    content_hash: string;
    schema_ref: string;
    content_receipt_ref: string;
    question_receipt_ref: string;
  };
  cancellation: null | (AssetReceipt & { status: "accepted" });
  capabilities: {
    manual_creation: QuestCapability;
    deepfetch: QuestCapability;
    explicit_waiver: QuestCapability;
  };
};

export type IdeaReceipt = {
  status?: string;
  issuer?: string;
  kind?: string;
  receipt_ref?: string;
  subject_ref?: string;
  payload_hash?: string;
  [key: string]: unknown;
};

export type IdeaAcceptanceFact = {
  status: string;
  receipt?: IdeaReceipt | null;
  reason?: null | { code?: string; message?: string; [key: string]: unknown };
  [key: string]: unknown;
};

export type IdeaQuestionSummary = {
  quest_ref?: string;
  question_ref?: string;
  graph_revision?: number;
  title?: string;
  objective?: string;
  completion_criteria?: string;
  background?: string;
  scope_and_constraints?: string;
  [key: string]: unknown;
};

export type StageTypedSkipFact = {
  status: "skipped";
  basis_refs: string[];
};

export type IdeaStageProjection = {
  eligibility: {
    status: string;
    cycle_ref?: string;
    question_ref?: string;
    reason?: null | { code?: string; message?: string; [key: string]: unknown };
    [key: string]: unknown;
  };
  stage_run_request: null | {
    status?: string;
    request_ref?: string;
    stage_run_request_ref?: string;
    cycle_ref?: string;
    stage?: string;
    epoch?: number;
    foreground_epoch_ref?: string;
    accepted_question_binding?: null | (IdeaQuestionSummary & {
      initialization_id?: string;
      ref?: string;
      binding_ref?: string;
      content_ref?: string;
      content_hash?: string;
      schema_ref?: string;
      question_content_ref?: string;
      question_content_hash?: string;
      content_receipt?: IdeaReceipt | null;
      question_receipt?: IdeaReceipt | null;
    });
    context_pack_ref?: string;
    context_pack_hash?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  run: null | {
    status: string;
    run_ref?: string;
    attempt_ref?: string;
    attempt_generation?: number;
    submission_ref?: string | null;
    root_session_ref?: string;
    native_session_ref?: string | null;
    provider_operations?: {
      primary?: {
        invocation_ref?: string;
        status?: string;
        request_hash?: string;
        response_hash?: string | null;
      };
      review?: {
        invocation_ref?: string;
        status?: string;
        request_hash?: string;
        response_hash?: string | null;
      };
    };
    primary_draft_checkpoint?: null | {
      status: "recorded";
      draft_hash: string;
      adapter_kind: string;
    };
    fence_ref?: string;
    fence_status?: string;
    attempt_execution_receipt?: IdeaReceipt | null;
    completion_receipt?: IdeaReceipt | null;
    blocker?: null | {
      code?: string;
      message?: string;
      [key: string]: unknown;
    };
    review?: null | {
      status?: string;
      review_mode?:
        | "advisory_unobserved"
        | "harness_child_agent"
        | "legacy_external_session";
      reviewer_agent_ref?: string;
      reviewer_session_ref?: string;
      finding_count?: number;
      disposition_count?: number;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  outcome_acceptance: {
    status: string;
    outcome_kind?: string;
    outcome_ref?: string | null;
    content: IdeaAcceptanceFact;
    domain: IdeaAcceptanceFact;
    rejection?: null | {
      code?: string;
      message?: string;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  stage_commit: null | {
    status: string;
    commit_ref?: string;
    stage_commit_ref?: string;
    request_ref?: string;
    cycle_ref?: string;
    stage?: string;
    epoch?: number;
    run_ref?: string;
    outcome_ref?: string;
    outcome_kind?: string;
    run_completion_receipt?: IdeaReceipt | null;
    outcome_receipt?: IdeaReceipt | null;
    receipt?: IdeaReceipt | null;
    next_stage?: string;
    [key: string]: unknown;
  };
  typed_skip?: StageTypedSkipFact | null;
  [key: string]: unknown;
};

export type PlanIdeaSetSummary = {
  ref?: string;
  binding_ref?: string;
  idea_set_ref?: string;
  outcome_ref?: string;
  content_ref?: string;
  content_hash?: string;
  schema_ref?: string;
  candidate_count?: number;
  content_receipt?: IdeaReceipt | null;
  domain_receipt?: IdeaReceipt | null;
  stage_commit_receipt?: IdeaReceipt | null;
  [key: string]: unknown;
};

export type PlanStageProjection = {
  eligibility: {
    status: string;
    cycle_ref?: string;
    question_ref?: string;
    idea_outcome_ref?: string;
    reason?: null | { code?: string; message?: string; [key: string]: unknown };
    [key: string]: unknown;
  };
  stage_run_request: null | {
    status?: string;
    request_ref?: string;
    stage_run_request_ref?: string;
    cycle_ref?: string;
    stage?: string;
    epoch?: number;
    foreground_epoch_ref?: string;
    accepted_question_binding?: NonNullable<
      IdeaStageProjection["stage_run_request"]
    >["accepted_question_binding"];
    accepted_idea_set_binding?: PlanIdeaSetSummary | null;
    context_pack_ref?: string;
    context_pack_hash?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  run: IdeaStageProjection["run"];
  plan_acceptance: {
    status: string;
    plan_document_ref?: string | null;
    formal_plan_ref?: string | null;
    outcome_ref?: string | null;
    content: IdeaAcceptanceFact;
    domain: IdeaAcceptanceFact;
    bundle_disposition?: "work_required" | "no_new_work_required" | string;
    answer_contract_hash?: string | null;
    gap_count?: number;
    work_brief_count?: number;
    rejection?: null | {
      code?: string;
      message?: string;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  stage_commit: IdeaStageProjection["stage_commit"];
  typed_skip?: StageTypedSkipFact | null;
  [key: string]: unknown;
};

export type BundleTargetExecution = {
  target_ref: string; target_run_ref: string; root_session_ref: string;
  attempt_ref: string; attempt_generation: number | null; fence_ref: string; observation_only: true;
  status: "running" | "completed" | "failed" | "pending" | "stopped" | "unavailable";
};

export type BundleTargetProjection = {
  current_execution?: BundleTargetExecution | null;
  target_ref: string;
  target_key: string;
  spec_hash: string;
  dependency_refs: string[];
  target_run_ref?: string | null;
  status: string;
  canonical_status?: string;
  receipt?: IdeaReceipt | null;
  blocker?: null | { code?: string; [key: string]: unknown };
  [key: string]: unknown;
};

export type BundleTargetCounts = {
  committed: number;
  semantic_barrier: number;
  technical_blocker: number;
  cancelled: number;
  running: number;
  pending: number;
};

export type BundleEscalationSummary = {
  kind: string;
  reason: string;
  details: string;
  suggested_changes?: string;
  evidence_refs?: string[];
};

export type BundleSummaryView = {
  total: number;
  counts: BundleTargetCounts;
  report_accepted: boolean;
  skipped: boolean;
  escalation: BundleEscalationSummary | null;
  notes: string | null;
};

export type BundleTargetCommitProjection = {
  status: "committed" | string;
  commit_ref: string;
  target_ref: string;
  target_run_ref: string;
  evaluation_attempt_ref: string | null;
  target_spec_hash: string;
  closure_hash: string;
  closure: Record<string, unknown>;
  receipt?: IdeaReceipt | null;
  [key: string]: unknown;
};

export type TargetRootObservation = {
  event_ref: string;
  cursor: string;
  operation_ref: string;
  operation_generation: number;
  sequence: number;
  kind: string;
  stream: string;
  text: string;
  recorded_at: number;
  redacted: boolean;
  truncated: boolean;
  dropped_bytes: number;
  dropped_events: number;
};

export type TargetRootObservationPage = {
  target_ref: string;
  target_run_ref: string;
  attempt_ref: string;
  attempt_generation: number;
  root_session_ref: string;
  native_session_ref: string | null;
  fence_ref: string;
  stream_ref: string;
  status: string;
  items: TargetRootObservation[];
  next_cursor: string | null;
  head_cursor: string | null;
  has_more: boolean;
  observation_only: true;
  terminal_proof_diagnostic?: { provider_operation_ref: string; reasons: string[] };
};

export type TargetRootObservationPointer = {
  target_ref: string;
  target_run_ref: string;
  stream_ref: string;
  head_cursor: string;
};

export type StageRootObservation = {
  event_ref: string;
  cursor: string;
  sequence: number;
  kind: "command_output" | "output_gap";
  stream: "stdout";
  text: string;
  recorded_at: number;
  redacted: boolean;
  truncated: boolean;
  dropped_bytes: number;
  dropped_events: number;
};

export type StageRootObservationPage = {
  run_ref: string;
  run_kind: string;
  attempt_ref: string;
  attempt_generation: number;
  root_session_ref: string;
  fence_ref: string;
  phase: string | null;
  native_session_ref: string | null;
  stream_ref: string;
  status: "live" | "waiting" | "replaced" | "terminal";
  availability: "ready" | "waiting" | "limited";
  items: StageRootObservation[];
  next_cursor: string | null;
  head_cursor: string | null;
  has_more: boolean;
  source_limited: boolean;
  observation_only: true;
};

export type StageRawOutputPage = {
  schema_ref: "meta-research/stage-raw-output-page/v1";
  run_ref: string;
  run_kind: string;
  attempt_ref: string;
  attempt_generation: number;
  root_session_ref: string;
  fence_ref: string;
  operation_ref: string | null;
  phase: string | null;
  native_session_ref: string | null;
  transport_invocation_hash: string | null;
  stream_ref: string;
  status: "live" | "waiting" | "replaced" | "terminal";
  text: string;
  offset: number;
  next_offset: number;
  source_bytes: number;
  source_updated_at?: number | null;
  observed_at?: number;
  has_more: boolean;
  source_caught_up: boolean;
  exact: true;
  unredacted: true;
};

export type TargetRawOutputPage = {
  schema_ref: string;
  target_ref: string;
  target_run_ref: string;
  attempt_ref: string;
  attempt_generation: number;
  root_session_ref: string;
  native_session_ref: string | null;
  root_native_session_ref: string | null;
  fence_ref: string;
  operation_ref: string;
  operation_generation: number;
  operation_status: string;
  operation_outcome_code: string | null;
  transport_invocation_hash: string;
  stream_ref: string;
  status: string;
  text: string;
  offset: number;
  next_offset: number;
  mapped_bytes: number;
  source_bytes: number;
  has_more: boolean;
  source_caught_up: boolean;
  exact: true;
  unredacted: true;
};

export type BundleExhaustionProjection = {
  kind: "BundleExhaustion";
  status: string;
  operation_ref: string;
  proposal_identity: string;
  proposal_hash: string;
  proposal_ref: string;
  decision_receipt: IdeaReceipt;
  evidence?: Record<string, unknown> | null;
  basis_kind?: string | null;
  basis_ref?: string | null;
  basis_receipt?: IdeaReceipt | null;
  [key: string]: unknown;
};

export type BundleStageProjection = {
  eligibility: {
    status: string;
    cycle_ref?: string | null;
    question_ref?: string | null;
    formal_plan_ref?: string | null;
    reason?: null | { code?: string; message?: string; [key: string]: unknown };
    next_stage?: string | null;
    [key: string]: unknown;
  };
  stage_run_request: null | {
    status?: string;
    request_ref?: string;
    cycle_ref?: string;
    stage?: string;
    epoch?: number;
    accepted_question_binding?: NonNullable<
      IdeaStageProjection["stage_run_request"]
    >["accepted_question_binding"];
    accepted_formal_plan_binding?: Record<string, unknown> | null;
    context_pack_ref?: string;
    context_pack_hash?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  run: IdeaStageProjection["run"];
  target_graph: {
    status: string;
    graph_ref?: string;
    formal_plan_ref?: string;
    target_plan_hash?: string;
    targets: BundleTargetProjection[];
    frontier: string[];
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  target_commits: BundleTargetCommitProjection[];
  bundle_summary?: BundleSummaryView | null;
  baseline_pool: Array<{
    target_commit_ref: string;
    target_ref: string;
    metric_result?: Record<string, unknown>;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  }>;
  bundle_exhaustion?: BundleExhaustionProjection;
  disposition: {
    status: string;
    report_disposition?: "exhausted" | string | null;
    operation_ref?: string;
    proposal_ref?: string;
    decision_receipt?: IdeaReceipt | null;
    basis_receipt?: IdeaReceipt | null;
    target_count?: number;
    target_commit_count?: number;
    reason?: { code?: string; [key: string]: unknown };
    [key: string]: unknown;
  };
  stage_commit: null | (NonNullable<IdeaStageProjection["stage_commit"]> & {
    target_commit_refs?: string[];
    disposition?: string;
    basis_kind?: string | null;
    basis_ref?: string | null;
    basis_receipt?: IdeaReceipt | null;
  });
  typed_skip?: StageTypedSkipFact | null;
  [key: string]: unknown;
};

export type ReasoningStageProjection = {
  eligibility: {
    status: string;
    cycle_ref?: string | null;
    question_ref?: string | null;
    reason?: null | { code?: string; message?: string; [key: string]: unknown };
    next_stage?: string | null;
    [key: string]: unknown;
  };
  stage_run_request: null | {
    status?: string;
    request_ref?: string;
    cycle_ref?: string;
    stage?: string;
    epoch?: number;
    accepted_question_binding?: NonNullable<
      IdeaStageProjection["stage_run_request"]
    >["accepted_question_binding"];
    context_pack_ref?: string;
    context_pack_hash?: string;
    context_pack?: {
      question_literature_input?: Record<string, unknown>;
      upstream_stage_closure?: Array<Record<string, unknown>>;
      plan_evidence_input?: Record<string, unknown>;
      accepted_target_commit_closures?: Array<Record<string, unknown>>;
      research_context?: Record<string, unknown>;
      [key: string]: unknown;
    };
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  run: IdeaStageProjection["run"];
  reasoning_acceptance: {
    status: string;
    outcome_ref?: string | null;
    content: IdeaAcceptanceFact;
    domain: IdeaAcceptanceFact;
    [key: string]: unknown;
  };
  transition: {
    status: string;
    schema_ref?: string;
    kind?: "next_cycle" | "complete_quest" | string;
    created_question_ref?: string | null;
    ref?: string;
    hash?: string;
    is_authoritative?: boolean;
    [key: string]: unknown;
  };
  stage_commit: null | (NonNullable<IdeaStageProjection["stage_commit"]> & {
    transition_kind?: string;
    transition_ref?: string;
  });
  typed_skip?: StageTypedSkipFact | null;
  [key: string]: unknown;
};

export type AutonomousCreationView = {
  context_ref: string;
  generation: number;
  creation_mode: "AutonomousCreation";
  acquisition_mode?: "direct" | "deepfetch";
  status: string;
  checkpoint: { ref: string; hash: string };
  source: {
    quest_ref?: string;
    cycle_ref?: string;
    reasoning_stage_run_request_ref?: string;
    scientific_outcome_ref?: string;
    question_ref?: string;
    foreground_epoch?: number;
    reasoning_checkpoint_ref?: string;
    reasoning_checkpoint_hash?: string;
    autonomous_scope_content_acceptance_receipt_ref?: string;
    preliminary_scientific_acceptance_receipt_ref?: string;
    [key: string]: unknown;
  };
  scope: {
    creation_mode?: "AutonomousCreation";
    question_blueprint?: Record<string, unknown>;
    [key: string]: unknown;
  };
  proposal: null | {
    creation_mode?: "AutonomousCreation";
    question?: Record<string, unknown>;
    [key: string]: unknown;
  };
  deepfetch: null | {
    required: boolean;
    waiver_allowed?: boolean;
    human_authorization_required?: boolean;
    authorization_receipt_ref?: string | null;
    status: string;
    request_ref?: string | null;
    run_ref?: string | null;
    literature_snapshot_ref?: string | null;
    request_receipt?: IdeaReceipt | null;
    literature_snapshot_receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  waiver: null;
  human_confirmation: null;
  human_request?: Record<string, unknown> | null;
  content_acceptance: {
    status: string;
    content_ref?: string;
    content_hash?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  dispatch_eligibility?: Record<string, unknown>;
  question_anchor: Record<string, unknown> | null;
  graph_presence_fact: Record<string, unknown> | null;
  question_research_state_fact: Record<string, unknown> | null;
  literature_revision: Record<string, unknown> | null;
  next_cycle_proposal: null;
  successor_cycle: null;
  pending_guidance?: {
    has_pending: boolean;
    pending_count: number;
    items: Array<{ kind: string; ref?: string | null; reason?: string; created_at?: number }>;
  };
  [key: string]: unknown;
};

export type AutonomousCreationProjection = {
  status: "ready";
  creation_mode: "AutonomousCreation";
  current: AutonomousCreationView | null;
};

export type QuestCompletionView = {
  context_ref: string;
  status: string;
  quest: { quest_ref: string; status: "active" | "ended" };
  candidate_completion_ref: string;
  candidate_completion_hash: string;
  candidate_completion: {
    completion_milestone_basis_refs?: string[];
    deliverables?: Array<{
      version_ref: string;
      title: string;
      path: string | null;
    }>;
    [key: string]: unknown;
  };
  source: {
    quest_ref?: string;
    cycle_ref?: string;
    reasoning_stage_run_request_ref?: string;
    scientific_outcome_ref?: string;
    foreground_epoch?: number;
    reasoning_content_acceptance_receipt_ref?: string;
    reasoning_domain_acceptance_receipt_ref?: string;
    [key: string]: unknown;
  };
  goal_revision: {
    goal_revision_ref?: string;
    background?: string | null;
    goal?: {
      goal?: string;
      completion_criteria?: string;
      background?: string | null;
      background_and_initial_direction?: string | null;
      [key: string]: unknown;
    } | string;
    completion_criteria?: string;
    [key: string]: unknown;
  };
  human_confirmation: {
    status: string;
    preview: null | {
      status: "current" | string;
      ref: string;
      hash: string;
      candidate_completion_ref?: string;
      candidate_completion_hash?: string;
      quest_ref?: string;
      goal_revision_ref?: string;
      completion_milestone_basis_refs?: string[];
      [key: string]: unknown;
    };
    decision: null | {
      decision: "confirmed" | "rejected" | string;
      receipt?: IdeaReceipt | null;
      [key: string]: unknown;
    };
  };
  domain_acceptance: {
    status: string;
    completion_ref?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  ending_transition: null | {
    status?: string;
    transition_ref?: string;
    receipt?: IdeaReceipt | null;
    [key: string]: unknown;
  };
  successor_cycle: null;
  pending_guidance?: {
    has_pending: boolean;
    pending_count: number;
    items: Array<{ kind: string; ref?: string | null; reason?: string; created_at?: number }>;
  };
  [key: string]: unknown;
};

export type QuestCompletionProjection = {
  status: "ready";
  current: QuestCompletionView | null;
};

export type CompanionWritingMaterial = {
  version_ref: string;
  content_hash: string;
  role: "source" | "draft" | "feedback" | "document_template" | "presentation_template" | "dependency";
};

export type CompanionWritingRequest = {
  document_type: "report" | "paper" | "presentation";
  include_presentation: boolean;
  task_scope: "full_document" | "outline" | "revision";
  requirements: string;
  materials: CompanionWritingMaterial[];
  model: { kind: "current" } | { kind: "configured_api"; config_ref: string } | {
    kind: "task_api";
    endpoint: string;
    model: string;
    protocol: "openai_chat_completions" | "openai_responses" | "anthropic_messages";
    api_key_ref: string;
    instructions?: string;
  };
  output_directory: string | null;
};

export type HarnessCapabilityState = {
  status: "available" | "capability_unavailable";
  evidence_refs: string[];
  reason?: { code: string };
};

export type HarnessCapabilityProfile = {
  schema_ref: "meta-research/harness-capability-profile/v1";
  harness_family: "codex" | "claude";
  locked_version?: string;
  observed_version?: string;
  provider_version: string;
  native_session_ref: string;
  capabilities: Record<string, HarnessCapabilityState>;
  run_ref: string;
  attempt_ref: string;
  root_session_ref: string;
  fence_ref: string;
  provider_operation_ref: string;
  provider_operation_refs: string[];
  provider_transport_receipts: Array<{
    provider_operation_ref: string;
    schema_ref: "meta-research/harness-provider-transport-receipt/v1";
    spool_ref: string;
    transport_invocation_hash: string;
    supervisor_receipt_hash: string;
    termination_reason: string;
    provider_returncode: number;
  }>;
  status: "executed";
};

export type HarnessAdapterStatus = {
  harness_family: "codex" | "claude";
  locked_version?: string;
  observed_version?: string;
  provider_version?: string;
  status: "ready" | "capability_unavailable";
  installation_status: "ready" | "capability_unavailable";
  reason?: { code: string };
  capability_profile: HarnessCapabilityProfile | null;
  provider_operation: {
    operation_ref: string;
    generation: number;
    status: "running" | "executed" | "failed" | "unknown_outcome";
    outcome_code: string | null;
  } | null;
  missing_reason: { code: string } | null;
};

export type HarnessStatus = {
  status: "ready" | "capability_unavailable";
  reason?: { code: string };
  gateway: null | {
    status: "ready";
    server_instance_ref: string;
    deployment_profile: "local_resident_streamable_http";
    transport: "streamable_http";
    protocol_version: string;
    catalog_revision: number;
    catalog_hash: string;
    operation_ids: string[];
    health_receipt: {
      issuer: "semantic_mcp_gateway";
      kind: "resident_health";
      receipt_ref: string;
      subject_ref: string;
      payload_hash: string;
    };
  };
  adapters: HarnessAdapterStatus[];
};

export type PublicSnapshot = {
  revision_domain?: string;
  query_warnings?: Array<{ section: string; code: string; target_ref?: string }>;
  observed_at?: string;
  product: { name: string; version: string };
  revision: number;
  readiness: { status: "ready" | "unavailable"; checks: ReadinessCheck[] };
  health_alerts?: HealthAlert[];
  authoritative_blocks?: AuthoritativeBlock[];
  submission_revision?: SubmissionRevisionInfo | null;
  research_space: {
    status: "empty" | "active";
    quest_count: number;
    question_count: number;
    foreground_cycle_count: number;
    current_quest: {
      status: "ready" | "not_bound" | "unavailable";
      quest_ref: string | null;
      goal_revision_ref: string | null;
      draft_revision: number | null;
      draft_hash: string | null;
      goal: string | null;
      completion_criteria: string | null;
      background?: string | null;
      origin?: "initialization" | "evolution";
      sequence?: number;
      parent_ref?: string | null;
      criteria_review?: string | null;
      judgment?: string | null;
      following_direction?: string | null;
      author?: Record<string, unknown> | null;
      cause?: Record<string, unknown> | null;
      receipt?: Record<string, unknown> | null;
      conditions?: {
        basis_ref: string;
        runtime_conditions: { quest_ref: string; text: string; revision: string; research_style: string };
        enduring: Array<{
          condition_ref: string;
          source_text: string;
          meaning: string;
          status: string;
          source: Record<string, unknown>;
        }>;
      } | null;
      work?: {
        intents: Array<{
          intent_ref: string;
          revision_ref: string;
          actual_status: string;
          decision: {
            kind: "continue" | "stop" | "do_not_start" | "finish_stage_boundary";
            reason: string;
            work: Record<string, unknown>;
            retention?: {
              kind: "selected";
              assets: Array<{
                asset_ref: string;
                version_ref: string;
                content_hash: string;
                manifest_hash: string;
                meaning: string;
                receipt: Record<string, unknown>;
              }>;
            } | {
              kind: "pending";
              workspace_ref: string;
              remaining_review: string;
            } | {
              kind: "inspected_none";
              workspace_ref: string;
              explanation: string;
            };
          };
        }>;
      } | null;
      guidance_alignment?: GoalGuidanceAlignment[];
      history?: QuestGoalHistory | null;
      projection_digest: string | null;
      reason: { code: string } | null;
    };
    current_question?: IdeaQuestionSummary | null;
  };
  owners: Record<string, OwnerSnapshot>;
  quest_creation: {
    status: "ready";
    route: "direct_or_deepfetch";
    current: QuestCreationView | null;
    accepted_material_basis: QuestCapability;
    first_question_deepfetch: QuestCapability;
  };
  question_tree: QuestionTreeProjection;
  manual_question_creation: ManualQuestionCreationCapability;
  research_assets: ResearchAssetsView;
  idea_stage?: IdeaStageProjection | null;
  human_collaboration?: HumanCollaborationProjection;
  research_control: ResearchControlProjection;
  plan_stage?: PlanStageProjection | null;
  bundle_stage?: BundleStageProjection | null;
  reasoning_stage?: ReasoningStageProjection | null;
  autonomous_creation: AutonomousCreationProjection;
  quest_completion: QuestCompletionProjection;
  harnesses: HarnessStatus;
  runtime_observability?: RuntimeObservability;
  unavailable: UnavailableCapability[];
};

export type RuntimeObservability = {
  status: "ready" | "unavailable";
  reason?: { code: string } | null;
  inhibitor?: {
    status: string;
    backend: string;
    scope: string;
    active_count: number;
    reason?: { code: string } | null;
  };
  responsibilities?: Array<{
    owner_scope: string;
    effect_kind: string;
  }>;
  durable_waiting?: Array<{
    effect_kind: string;
    reason: { code: string };
  }>;
  durable_waiting_count?: number;
  durable_waiting_page_truncated?: boolean;
  interruptions?: Array<{
    kind: string;
    reason: { code: string };
    reconciliation_status: string;
  }>;
  interruption_count?: number;
  interruption_page_truncated?: boolean;
  log?: {
    status: "empty" | "fresh" | "stale";
    age_seconds?: number;
  };
  telemetry?: {
    mode: "disabled" | "active" | "revocation_pending" | "revoked";
  };
};

function adaptManualReceipt(receipt: ManualRawReceiptState): ManualCreationReceiptState {
  if (receipt.status === "accepted") {
    if (
      typeof receipt.issuer !== "string" ||
      typeof receipt.kind !== "string" ||
      typeof receipt.receipt_ref !== "string" ||
      typeof receipt.subject_ref !== "string" ||
      typeof receipt.payload_hash !== "string"
    ) {
      return {
        status: "unavailable",
        reason: { code: "accepted_receipt_identity_unavailable" },
      };
    }
    return {
      status: "accepted",
      issuer: receipt.issuer,
      kind: receipt.kind,
      receipt_ref: receipt.receipt_ref,
      subject_ref: receipt.subject_ref,
      payload_hash: receipt.payload_hash,
    };
  }
  if (["rejected", "stale", "unavailable"].includes(receipt.status)) {
    const rejected = receipt as Extract<
      ManualRawReceiptState,
      { status: "rejected" | "stale" | "unavailable" }
    >;
    return { status: rejected.status, reason: { ...rejected.reason } };
  }
  return {
    status: "not_attempted",
    reason: receipt.reason
      ? { ...receipt.reason }
      : receipt.status === "pending"
        ? { code: "owner_receipt_pending" }
        : undefined,
  };
}

function adaptManualContent(content: QuestionContent): ManualQuestionContent {
  return {
    title: content.title,
    objective: content.objective,
    completion_criteria: content.completion_criteria,
    background: content.background ?? "",
    scope_and_constraints: content.scope_and_constraints ?? "",
  };
}

function adaptManualMaterialBinding(
  binding: ManualAcceptedMaterialBinding,
): ManualCreationAcceptedMaterialBindingView {
  return {
    asset_ref: binding.asset_ref,
    version_ref: binding.version_ref,
    content_hash: binding.content_hash,
    manifest_hash: binding.manifest_hash,
    receipt: {
      status: "accepted",
      issuer: binding.receipt.issuer,
      kind: binding.receipt.kind,
      receipt_ref: binding.receipt.receipt_ref,
      subject_ref: binding.receipt.subject_ref,
      payload_hash: binding.receipt.payload_hash,
    },
  };
}

function adaptManualStatus(
  status: ManualQuestionCreationRawView["status"],
): ManualQuestionCreationView["status"] {
  const statuses: Record<
    ManualQuestionCreationRawView["status"],
    ManualQuestionCreationView["status"]
  > = {
    draft: "seed_draft",
    seed_confirmed: "seed_confirmed",
    research_pending: "drafting",
    research_ready: "proposal_ready",
    confirmed: "confirming",
    recovering: "recovering",
    completed: "completed",
    cancelled: "cancelled",
  };
  return statuses[status];
}

function adaptManualTurns(
  session: ManualQuestionCreationRawView["drafting_session"],
): ManualCreationDraftingTurn[] {
  if (!session) return [];
  return session.turns.flatMap((turn) => {
    const rows: ManualCreationDraftingTurn[] = [
      {
        turn_ref: `${turn.ref}:user`,
        role: "user",
        content: turn.user_content,
        status: "completed",
      },
    ];
    rows.push({
      turn_ref: `${turn.ref}:assistant`,
      role: "assistant",
      content: turn.assistant_content ?? "",
      status: ["queued", "running", "completed"].includes(turn.assistant_status)
        ? turn.assistant_status as "queued" | "running" | "completed"
        : "failed",
    });
    return rows;
  });
}

export function adaptManualQuestionCreation(
  raw: ManualQuestionCreationRawView,
  labels: {
    quest_title?: string | null;
    parent_question_title?: string | null;
    research_receipt?: (AssetReceipt & { status: "accepted" }) | null;
  } = {},
): ManualQuestionCreationView {
  const turns = adaptManualTurns(raw.drafting_session);
  const assistantWaiting = raw.drafting_session?.turns.some((turn) =>
    ["queued", "running"].includes(turn.assistant_status),
  ) ?? false;
  const rawDeepFetch = raw.research_path.deepfetch;
  const deepfetchStatus = rawDeepFetch?.status === "succeeded"
    ? "completed"
    : rawDeepFetch?.status === "pending"
      ? "queued"
      : rawDeepFetch?.status === "accepting"
        ? "running"
        : rawDeepFetch?.status ?? "not_started";
  const deepfetch = rawDeepFetch === null
    ? null
    : {
        status: deepfetchStatus,
        run_ref: rawDeepFetch.run_ref,
        attempt_ref: rawDeepFetch.attempt_ref ?? null,
        started_at: rawDeepFetch.started_at ?? null,
        updated_at: rawDeepFetch.updated_at ?? null,
        phase: rawDeepFetch.status === "accepting" ? "整理并接纳检索结果" : undefined,
        recent_events: rawDeepFetch.recent_events ?? [],
        last_activity_at: rawDeepFetch.last_activity_at ?? null,
        last_stdout_at: rawDeepFetch.last_stdout_at ?? null,
        heartbeat_at: rawDeepFetch.heartbeat_at ?? null,
        stdout_bytes: rawDeepFetch.stdout_bytes ?? null,
        receipt: adaptManualReceipt(
          rawDeepFetch.literature_snapshot?.receipt
            ?? labels.research_receipt
            ?? raw.receipts.research,
        ),
        reason: rawDeepFetch.failure,
      } as ManualQuestionCreationView["research"]["deepfetch"];
  const failure = raw.recovery?.reason ?? (
    raw.capabilities.manual_creation.status === "ready"
      ? null
      : raw.capabilities.manual_creation.reason
  );

  return {
    creation_id: raw.context_ref,
    generation: raw.generation,
    work_materials: raw.work_materials ?? [],
    creation_basis: raw.creation_basis ?? null,
    quest_goal: raw.quest_goal ?? null,
    suggested_proposal: raw.suggested_proposal ? adaptManualContent(raw.suggested_proposal) : null,
    ai_draft_status: raw.ai_draft_status ?? null,
    status: adaptManualStatus(raw.status),
    quest_ref: raw.quest_ref,
    quest_title: labels.quest_title ?? null,
    parent_question_ref: raw.parent_question_ref,
    parent_question_title: labels.parent_question_title ?? null,
    seed: {
      ref: raw.seed?.ref ?? null,
      hash: raw.seed?.hash ?? null,
      value: raw.seed
        ? {
            intent: raw.seed.value.intent,
            fields: adaptManualContent(raw.seed.value.fields),
            accepted_material_bindings: raw.seed.value.accepted_material_bindings.map(
              adaptManualMaterialBinding,
            ),
            deepfetch_preference: raw.seed.value.deepfetch_preference,
          }
        : null,
      receipt: adaptManualReceipt(raw.receipts.seed),
    },
    research: {
      decision: raw.research_path.waiver
        ? "waiver"
        : raw.research_path.deepfetch
          ? "deepfetch"
          : "undecided",
      basis_hash: raw.research_path.basis_hash ?? null,
      deepfetch,
      waiver_receipt: raw.research_path.waiver
        ? adaptManualReceipt(raw.research_path.waiver.receipt)
        : { status: "not_attempted" },
    },
    drafting_session: {
      session_ref: raw.drafting_session?.ref ?? null,
      status: raw.drafting_session === null
        ? "inactive"
        : raw.drafting_session.status === "closed"
          ? "closed"
          : assistantWaiting
            ? "waiting"
            : "ready",
      turns,
    },
    proposal: raw.proposal
      ? {
          ref: raw.proposal.ref,
          hash: raw.proposal.hash,
          content: adaptManualContent(raw.proposal.content),
          status: raw.proposal.status,
        }
      : null,
    receipts: {
      proposal_confirmation: adaptManualReceipt(raw.receipts.confirmation),
      question_content: adaptManualReceipt(raw.receipts.content),
      question_identity: adaptManualReceipt(raw.receipts.question),
    },
    question_anchor: raw.question_anchor
      ? {
          ref: raw.question_anchor.question_ref,
          question_ref: raw.question_anchor.question_ref,
          content_ref: raw.question_anchor.content_ref,
          content_hash: raw.question_anchor.content_hash,
        }
      : null,
    failure: failure ? { code: failure.code } : null,
  };
}
export type CompanionQuestionViewContext = {
  kind: "question";
  quest_ref: string;
  question_ref: string;
  content_ref: string;
  content_hash: string;
  lifecycle_revision: number;
};

export type CompanionHumanRequestViewContext = {
  kind: "human_request";
  quest_ref: string;
  request_ref: string;
  revision: number;
};

export type CompanionViewContext =
  | CompanionQuestionViewContext
  | CompanionHumanRequestViewContext;

export type CompanionMessage = {
  message_ref?: string;
  scope_ref?: string | null;
  session_ref?: string | null;
  session_kind?: "assistant" | "writing" | "side";
  ordinal?: number;
  role: "user" | "assistant" | "system";
  content?: string;
  display_message?: string | null;
  message?: string;
  text?: string;
  status?: "queued" | "processing" | "running" | "completed" | "failed";
  created_at?: number;
  reason?: { code?: string } | null;
  view_context?: CompanionViewContext | null;
  native_session_generation?: number;
  native_session_ref?: string | null;
};

export type CompanionSessionWritingConfig = {
  document_type?: CompanionWritingRequest["document_type"];
  include_presentation?: boolean;
  task_scope?: CompanionWritingRequest["task_scope"];
  output_directory?: string | null;
  model?: CompanionWritingRequest["model"];
  materials?: Array<{ version_ref: string; role: CompanionWritingMaterial["role"] }>;
  basis_observed_at?: string | number | null;
  snapshot_ref?: string | null;
};

export type WritingSnapshotLockedMaterial = {
  version_ref: string;
  asset_ref: string | null;
  role: CompanionWritingMaterial["role"];
  display_name: string;
  media_type: string | null;
  custody: string | null;
};

export type WritingSnapshotSummary = {
  snapshot_ref: string;
  observed_at: string;
  quest_ref: string;
  question_ref: string | null;
  goal_revision_ref: string | null;
  availability: string;
  question_count: number;
  cycle_count: number;
  locked_materials_count: number;
  locked_materials: WritingSnapshotLockedMaterial[];
  visible_work_materials_count: number;
  has_pending_refresh: boolean;
};

export type WritingSnapshotDelta = {
  previous_snapshot_ref: string | null;
  snapshot_ref: string;
  previous_observed_at: string | null;
  observed_at: string;
  goal_changed: boolean;
  previous_goal_revision_ref: string | null;
  goal_revision_ref: string | null;
  added_questions: Array<Record<string, unknown>>;
  updated_questions: Array<Record<string, unknown>>;
  added_cycles: Array<Record<string, unknown>>;
  updated_cycles: Array<Record<string, unknown>>;
  added_visible_work_materials: Array<Record<string, unknown>>;
  removed_visible_work_materials: Array<Record<string, unknown>>;
  locked_materials_unchanged: boolean;
  removed_locked_materials: Array<Record<string, unknown>>;
  has_changes: boolean;
  research_notes_reader?: Record<string, unknown> | null;
};

export type WritingSnapshotRefreshResponse = {
  session: CompanionSessionSummary;
  snapshot: WritingSnapshotSummary | null;
  previous_snapshot_ref: string | null;
  delta: WritingSnapshotDelta | null;
  refreshed: boolean;
  replayed?: boolean;
};

export type CompanionSessionSummary = {
  session_ref: string;
  scope_ref: string;
  session_kind: "assistant" | "writing" | "side";
  title: string | null;
  status: "open" | "closed";
  is_primary: boolean;
  parent_session_ref: string | null;
  forked_from_session_ref: string | null;
  native_session_generation: number;
  native_session_ref: string | null;
  is_busy: boolean;
  active_turn_count: number;
  turn_count: number;
  message_count: number;
  can_start_new_session: boolean;
  switch_block_reason: string | null;
  writing_config: CompanionSessionWritingConfig | null;
  writing_snapshot?: WritingSnapshotSummary | null;
  has_auth_error: boolean;
  last_error_code: string | null;
  active_side_session: CompanionSessionSummary | null;
  created_at: number;
  updated_at: number;
  workspace_ref?: string | null;
  workspace_path?: string | null;
};

export type CompanionSessionMessagesResponse = {
  session: CompanionSessionSummary;
  turns: Array<Record<string, unknown>>;
  messages: CompanionMessage[];
  has_more: boolean;
  next_before_ordinal: number | null;
};

export type CompanionSideSessionResponse = {
  parent_session_ref: string;
  side_session: CompanionSessionSummary | null;
  turns: Array<Record<string, unknown>>;
  messages: CompanionMessage[];
  has_more: boolean;
  next_before_ordinal: number | null;
};

export type CompanionSideClearResponse = {
  parent_session_ref: string;
  cleared: boolean;
  cleared_session_ref: string | null;
};

export type CompanionSessionSwitch = {
  scope_ref: string;
  session_ref: string;
  status: "switched";
  native_session_generation: number;
  native_session_ref: null;
  previous_native_session_ref: string | null;
  switch_ref: string;
};

export type GuidanceStrength = 1 | 2 | 3 | 4 | 5;

export type GoalGuidanceAlignment = {
  guide_ref: {
    constraint_ref: string;
    revision: number;
    guidance_hash: string;
    receipt_ref: string;
    receipt_hash: string;
  };
  status: "pending" | "aligned";
  reason: "awaiting_goal_evolution" | null;
  aligned_revision: string | null;
  current_revision: string;
  authored_by: Record<string, unknown> | null;
};

export type GuidanceTreatment = {
  understanding: string;
  changes: string;
  continuing_work: string;
  reasons: string;
  disposition: "applied" | "considered" | "deferred" | "goal_alignment_pending";
  declared_by_root: boolean;
  goal_update_pending: boolean;
  receipt: { receipt_ref: string; payload_hash: string; issuer: string; kind: string };
};

export type GuidanceDelivery = {
  delivery_ref: string;
  root_kind: "idea" | "plan" | "bundle" | "target" | "reasoning";
  run_ref: string;
  operation_ref: string;
  prepared_at: number;
  received_at: number | null;
  read_at: number | null;
  needs_treatment: boolean;
  treatment: GuidanceTreatment | null;
};

export type CompanionSoftConstraint = {
  work_materials?: WorkMaterialReceipt[];
  strength?: GuidanceStrength;
  deliveries?: GuidanceDelivery[];

  constraint_ref?: string;
  scope_ref?: string | null;
  source_proposal_ref?: string | null;
  revision?: number;
  guidance_hash?: string;
  guidance?: Record<string, unknown>;
  text?: string;
  content?: string;
  status: "active" | "withdrawn" | "expired" | "superseded";
  receipt_ref?: string;
};

export type CompanionAgentProposal = {
  proposal_ref?: string;
  scope_ref?: string | null;
  proposal?: Record<string, unknown>;
  proposal_hash?: string;
  title?: string;
  summary?: string;
  content?: string;
  status?: string;
  kind?: string;
  impact_preview?: HumanRequestImpactPreview | null;
};

export type HumanRequestWaiter = {
  waiter_ref: string;
  generation?: number;
  wait_scope: "local" | "quest";
  status?: "blocked" | "released" | "cancelled" | "consumed";
  other_blockers?: string[];
  target_assertion?: Record<string, unknown>;
  resume_validation?: null | {
    validation_ref: string;
    request_ref: string;
    waiter_ref: string;
    generation: number;
    target_assertion_hash: string;
    authorization_receipt_ref?: string | null;
    other_blockers: string[];
    status: "released" | "blocked";
    reason?: { code?: string } | null;
    started_work: boolean;
    consumption?: null | {
      consumption_ref: string;
      request_ref: string;
      waiter_ref: string;
      generation: number;
      validation_ref: string;
      work_ref: string;
      work_hash: string;
      receipt: AssetReceipt;
      created_at: number;
    };
    created_at: number;
  };
};

export type HumanRequestImpactPreview = {
  preview_ref?: string;
  preview_hash?: string;
  target_assertion?: Record<string, unknown>;
  will_change?: string[];
  will_not_change?: string[];
  risks?: string[];
  stale_conditions?: string[];
};

export type HumanRequestOperationBinding = {
  quest_ref: string | null;
  task_ref: string;
  root_session_ref: string;
  operation_id: string;
  attempt_ref: string;
  generation: number;
  request_owner: string;
  [key: string]: unknown;
};

export type HumanRequestOpenEffect = {
  effect_id: string;
  operation_binding: HumanRequestOperationBinding;
  waiter_ref?: string;
  receipt: AssetReceipt & { status?: string };
  task_yield?: Record<string, unknown> | null;
  yield?: Record<string, unknown> | null;
  [key: string]: unknown;
};

export type HumanRequestItem = {
  request_ref: string;
  request_id: string;
  revision: number;
  issuer: string;
  quest_ref?: string | null;
  kind:
    | "library_reconnect"
    | "external_material_api_access"
    | "offline_action"
    | "capability_authorization"
    | "research_time_extension"
    | "system_operation_help";
  status:
    | "open"
    | "satisfied"
    | "unsatisfied"
    | "declined"
    | "withdrawn"
    | "expired"
    | "superseded";
  obligation: string;
  business_purpose?: string;
  target_assertion?: Record<string, unknown>;
  acceptance_conditions?: string[];
  required_authorization?: Record<string, unknown> | null;
  impact_preview?: HumanRequestImpactPreview | null;
  direct_waiters?: HumanRequestWaiter[];
  responses?: Array<Record<string, unknown>>;
  response_rejections?: Array<Record<string, unknown>>;
  evaluation?: Record<string, unknown> | null;
  disposition?: Record<string, unknown> | null;
  open_effect?: HumanRequestOpenEffect | null;
  predecessor_request_ref?: string | null;
  successor_request_ref?: string | null;
};

export type HumanReplyMaterial =
  | { kind: "upload"; relative_path: string; media_type: string; content_base64: string }
  | { kind: "linked_local"; locator: string; description: string }
  | { kind: "server_reference"; selection: ServerMaterialSelection };

type SealedRecoveryPayload = {
  algorithm: "AES-GCM";
  key_ref: string;
  iv_base64: string;
  ciphertext_ref: string;
  body_hash: string;
  binding_hash: string;
};

export type HumanRequestResponseBody = {
  decision: "provided" | "declined" | "deferred";
  facts: Record<string, unknown>;
  note: string;
  materials?: HumanReplyMaterial[];
};

export type HumanRequestHandoff = {
  schema_ref: "meta-research/human-request-handoff/v1";
  request_ref: string;
  revision: number;
  is_current: boolean;
  status: HumanRequestItem["status"];
  title: string;
  sections: Array<{ key: string; title: string; paragraphs: string[] }>;
};

export type HumanRequestRetryResult = HumanRequestItem & {
  retry:
    | { status: "processing" | "succeeded" }
    | { status: "failed"; reason: { code: string } };
};

export type PendingHumanRequestResponse = {
  schema: "meta-research/human-request-response/v1";
  request_ref: string;
  response_path: string;
  sealed_response: SealedRecoveryPayload;
  response_idempotency_key: string;
  response_write_slot: string;
};



type PendingScopedAssetIntakeOperation = {
  schema: "meta-research/scoped-asset-intake/v1";
  operation_ref: string;
  context: ScopedAssetIntakeContext;
  intake_path: "/api/v1/research-assets/intakes";
  asset_idempotency_key: string;
  asset_write_slot: string;
  display_name: string;
  sealed_operation: SealedRecoveryPayload;
};

type PendingScopedAssetIntakeJob = {
  schema: "meta-research/scoped-asset-intake-job/v1";
  operation_ref: string;
  context: ScopedAssetIntakeContext;
  job_ref: string;
  asset_write_slot: string;
  display_name: string;
};

type PendingScopedAssetIntakeRecovery =
  | PendingScopedAssetIntakeOperation
  | PendingScopedAssetIntakeJob;

export type HumanCapabilityCommandDraft = {
  command_kind: "capability_authorization";
  payload: {
    capability: string;
    decision: "granted" | "denied" | "revoked";
    scope: Record<string, unknown>;
  };
};

export type ResearchControlAction =
  | "pause"
  | "resume"
  | "normal_switch"
  | "forced_switch"
  | "cancel"
  | "abandon"
  | "prune"
  | "restore";

export type ResearchControlTarget = {
  quest_ref: string;
  cycle_ref: string;
  question_ref: string;
  epoch: number;
  target_scope?: "cycle" | "stage" | "run";
  run_ref?: string;
  target_question_ref?: string;
  prune_record_ref?: string;
};

export type ResearchControlCommandDraft = {
  command_kind: "research_control";
  payload: {
    action: ResearchControlAction;
    target: ResearchControlTarget;
    reason: string;
  };
};

export type HumanCommandDraft =
  | HumanCapabilityCommandDraft
  | ResearchControlCommandDraft;

export type HumanCommandOwnerPreview = {
  source_owner: string;
  target_assertion: Record<string, unknown>;
  will_happen: string[];
  will_not_happen: string[];
  risks: string[];
  stale_conditions: string[];
  digest: string;
};

export type HumanCommand = {
  intent_id: string;
  scope_ref: string;
  source_proposal_ref?: string | null;
  status: "draft" | "previewed" | "confirmed" | "cancelled";
  draft_revision: number;
  draft_hash: string;
  draft: HumanCommandDraft;
  executed: boolean;
  impact_preview: null | {
    preview_ref: string;
    preview_hash: string;
    draft_revision: number;
    draft_hash: string;
    owner_previews: HumanCommandOwnerPreview[];
    owner_revisions: Record<string, number>;
    status: "current" | "stale" | "consumed";
  };
  confirmation_receipt: null | AssetReceipt & { status: "accepted" };
  authorization?: HumanCapabilityAuthorization | null;
  control_execution?: null | {
    execution_ref: string;
    status: "completed";
    owner_receipts: Record<string, unknown>[];
    receipt_ref: string;
    receipt_hash: string;
  };
};

export type ManagedRunProjection = {
  run_ref: string;
  run_kind: string;
  quest_ref: string | null;
  cycle_ref: string | null;
  epoch: number | null;
  status: string;
  attempt_ref: string | null;
  root_session_ref: string | null;
  fence_ref: string | null;
  control_revision: number;
  safe_point_ref: string | null;
  terminal_reason: string | null;
  cleanup_status: "none" | "pending" | "completed";
  updated_at: number;
};

export type ResearchControlProjection = {
  status: "ready" | "idle" | "capability_unavailable";
  quest_ref: string | null;
  foreground: null | {
    quest_ref: string;
    cycle_ref: string;
    question_ref: string;
    stage: string;
    epoch: number;
    status: string;
    grant_ref: string;
    grant_status: string;
    safe_point_ref: string | null;
    pending_operation_ref: string | null;
    owner_revision: number;
  };
  managed_runs: ManagedRunProjection[];
  recovery_records: Array<{
    prune_record_ref: string;
    quest_ref: string;
    root_question_ref: string;
    affected_question_refs: string[];
    affected_question_count: number;
    receipt_ref: string;
    receipt_hash: string;
    created_at: number;
  }>;
  actions: ResearchControlAction[];
};

export type HumanCapabilityAuthorization = {
  authorization_ref: string;
  scope_ref: string;
  authorization_kind: "capability" | "broad_research";
  capability: string | null;
  decision: "granted" | "denied" | "revoked";
  status: string;
  requirement: Record<string, unknown>;
  policy: Record<string, unknown>;
  confirmation_receipt_ref: string;
  quest_ref: string | null;
  receipt_ref: string;
  receipt: AssetReceipt;
  created_at: number;
  is_current?: boolean;
  effective_decision?: "granted" | "denied" | "revoked";
};

export type HumanCollaborationProjection = {
  companion: {
    loaded?: boolean;
    status: "ready" | "unavailable";
    scope_ref?: string | null;
    session_ref: string | null;
    session_kind?: "assistant" | "writing" | "side";
    title?: string | null;
    native_session_generation?: number;
    native_session_ref?: string | null;
    can_start_new_session?: boolean;
    switch_block_reason?: string | null;
    workspace_ref?: string | null;
    workspace_path?: string | null;
    native_sessions?: Array<{ generation: number; native_session_ref: string | null; created_at: number }>;
    sessions?: CompanionSessionSummary[];
    messages: CompanionMessage[];
    soft_constraints: CompanionSoftConstraint[];
    agent_proposals: CompanionAgentProposal[];
    reason?: { code?: string } | null;
  };
  human_requests: {
    status: "ready" | "unavailable";
    waiting: {
      scope: "none" | "local" | "quest";
      safe_meaningful_runnable_exists: boolean;
      other_blockers: string[];
    };
    items: HumanRequestItem[];
    reason?: { code?: string } | null;
  };
  commands: {
    status: "ready" | "unavailable";
    items: HumanCommand[];
    authorizations: HumanCapabilityAuthorization[];
    reason?: { code?: string } | null;
  };
};

export class ProductError extends Error {
  constructor(
    public readonly code: string,
    public readonly details?: Record<string, unknown>,
    public readonly httpStatus?: number,
    public readonly retryAfterMs = 0,
  ) {
    super(code);
  }
}

export type LiteratureConfiguration = { mode: "oa_then_institution" | "oa_only" | "provided_only"; library_entry_url: string; institution_required: boolean };
export const researchStages = ["idea", "plan", "bundle", "target", "reasoning"] as const;
export type StageModels = Record<typeof researchStages[number], string>;
export type EngineModelOption = {
  model_id: string;
  display_name?: string;
  description?: string | null;
  supported_reasoning_levels?: string[];
  default_reasoning_level?: string | null;
  is_default?: boolean;
};
export type RuntimeModelCatalog = {
  engine_id: string;
  engine_display_name: string;
  engine_status: "ready" | "unavailable";
  observed_version: string | null;
  source: "live" | "cache" | "fallback";
  degraded: boolean;
  degraded_reason: string | null;
  observed_at: number | null;
  default_model: string | null;
  models: EngineModelOption[];
};
export type QuestRuntimeConditions = {
  quest_ref: string;
  text: string;
  revision: string;
  research_style?: ResearchStyle;
  literature_configuration?: LiteratureConfiguration;
  stage_models: StageModels;
  available_stage_models: string[];
  model_catalog?: RuntimeModelCatalog;
};

export type QuestResearchTime = {
  quest_ref: string; budget_revision: string; budget_kind: "finite" | "unlimited";
  approved_seconds: number | null; used_seconds: number | null; confirmed_used_seconds: number;
  remaining_seconds: number | null; overrun_seconds: number | null; observed_at: number;
  accuracy: "exact" | "unknown"; status: "not_started" | "running" | "paused" | "stopped" | "completed";
  unknown_intervals: Array<Record<string, unknown>>; shared: boolean;
  measurement_basis?: "recorded_intervals" | "human_confirmation";
  accounting_corrections?: Array<Record<string, unknown>>;
};

export function fetchQuestResearchTime(questRef: string, signal?: AbortSignal): Promise<QuestResearchTime> {
  return readJson(`/api/v1/quests/${encodeURIComponent(questRef)}/research-time`, signal);
}

export type QuestGoalRevisionDetail = {
  goal_revision_ref: string;
  sequence?: number;
  background?: string | null;
  goal: {
    goal: string;
    completion_criteria: string;
    background?: string | null;
    background_and_initial_direction?: string | null;
  };
  judgment?: string;
  criteria_review?: string;
  conditions: {
    runtime_conditions: QuestRuntimeConditions;
    enduring: Array<{
      condition_ref: string; source_text: string; meaning: string; source: Record<string, unknown>;
      status: "active" | "human_superseded"; superseding_source?: Record<string, unknown>;
    }>;
  } | null;
  conditions_review: {
    assessments: Array<{ condition_ref: string; disposition: string; explanation: string; superseding_delivery_ref?: string }>;
  } | null;
};

export type QuestGoalHistory = { items: QuestGoalRevisionDetail[]; offset: number; next_offset: number | null };

export function fetchQuestGoalHistory(questRef: string, offset: number): Promise<QuestGoalHistory> {
  return readJson(`/api/v1/quests/${encodeURIComponent(questRef)}/goal/history?offset=${offset}&limit=20`);
}

export function fetchRuntimeModels(
  refresh = false,
  signal?: AbortSignal,
): Promise<RuntimeModelCatalog> {
  const suffix = refresh ? "?refresh=true" : "";
  return readJson(`/api/v1/runtime/models${suffix}`, signal);
}

export function fetchQuestRuntimeConditions(
  questRef: string,
  signal?: AbortSignal,
  options?: { refresh?: boolean },
): Promise<QuestRuntimeConditions> {
  const suffix = options?.refresh ? "?refresh=true" : "";
  return readJson(`/api/v1/quests/${encodeURIComponent(questRef)}/runtime-conditions${suffix}`, signal);
}

export function saveQuestRuntimeConditions(questRef: string, text: string, expectedRevision: string, researchStyle?: ResearchStyle, literatureConfiguration?: LiteratureConfiguration, stageModels?: StageModels, timeBudgetChange?: { expected_revision: string; total_seconds: number | null }): Promise<QuestRuntimeConditions> {
  return writeJson(`/api/v1/quests/${encodeURIComponent(questRef)}/runtime-conditions`, "PUT", {
    text, expected_revision: expectedRevision, research_style: researchStyle, literature_configuration: literatureConfiguration, stage_models: stageModels, time_budget_change: timeBudgetChange,
  });
}

export async function fetchQuestRuntimeDevices(
  questRef: string,
  questionRef: string,
  signal?: AbortSignal,
): Promise<ComputeDevice[]> {
  const history = await fetchQuestionHistory(questionRef, { limit: 1, signal });
  const question = history.question;
  if (history.status !== "ready" || history.question_ref !== questionRef
    || question?.question_ref !== questionRef || question.quest_ref !== questRef
    || typeof question.initialization_id !== "string" || !question.initialization_id) {
    throw new ProductError("runtime_conditions_identity_invalid");
  }
  // Even a later Question carries its original Quest initialization identity.
  // This catalog survives deselection; mutable conditions contain only choices.
  const creation = await fetchQuestCreation(question.initialization_id, signal);
  if (creation.initialization_id !== question.initialization_id || creation.quest_ref !== questRef) {
    throw new ProductError("runtime_conditions_identity_invalid");
  }
  const compute = creation.compute;
  if (!compute || compute.status !== "ready" || !Array.isArray(compute.devices)) {
    throw new ProductError("runtime_conditions_devices_unavailable");
  }
  if (creation.resource_envelope && compute.snapshot_ref !== creation.resource_envelope.host_snapshot_ref) {
    throw new ProductError("runtime_conditions_devices_invalid");
  }
  const devices = compute.devices;
  if (devices.some(device => !device || typeof device.uuid !== "string" || !device.uuid
    || typeof device.name !== "string" || !device.name
    || typeof device.memory_total_mib !== "number" || !Number.isFinite(device.memory_total_mib)
    || device.memory_total_mib < 0)
    || new Set(devices.map(device => device.uuid)).size !== devices.length) {
    throw new ProductError("runtime_conditions_devices_invalid");
  }
  return devices.map(({ uuid, name, memory_total_mib }) => ({ uuid, name, memory_total_mib }));
}

export class SnapshotReadError extends Error {
  constructor(public readonly retryAfterMs: number, public readonly status: number) {
    super(`snapshot_unavailable:${status}`);
  }
}

export async function fetchSnapshot(
  signal?: AbortSignal,
  sections: { includeAssets?: boolean; includeHistory?: boolean } = {},
): Promise<PublicSnapshot> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  const timer = window.setTimeout(abort, 22_000);
  try {
    const response = await fetch("/api/v1/snapshot", {
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "X-Meta-Research-Snapshot-Assets": sections.includeAssets === false ? "defer" : "include",
        "X-Meta-Research-Snapshot-History": sections.includeHistory === false ? "defer" : "include",
      },
      signal: controller.signal,
    });
    if (!response.ok) {
      const retry = response.headers.get("Retry-After");
      const milliseconds = retry === null ? 0 : /^\d+(\.\d+)?$/.test(retry)
        ? Number(retry) * 1_000 : Date.parse(retry) - Date.now();
      throw new SnapshotReadError(Number.isFinite(milliseconds) ? Math.max(0, milliseconds) : 0, response.status);
    }
    return await response.json() as PublicSnapshot;
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}

export function fetchQuestionHistory(
  questionRef: string,
  options: { offset?: number; limit?: number; signal?: AbortSignal } = {},
): Promise<QuestionHistoryView> {
  const query = new URLSearchParams({
    offset: String(options.offset ?? 0),
    limit: String(options.limit ?? 50),
  });
  return readJson(
    `/api/v1/questions/${encodeURIComponent(questionRef)}/history?${query}`,
    options.signal,
  );
}

export function fetchQuestionEvidence(
  questionRef: string,
  signal?: AbortSignal,
): Promise<QuestionEvidenceView> {
  return readJson(
    `/api/v1/questions/${encodeURIComponent(questionRef)}/evidence`,
    signal,
  );
}

export function fetchCurrentAutonomousCreation(
  signal?: AbortSignal,
): Promise<AutonomousCreationView | null> {
  return readJson("/api/v1/autonomous-creations/current", signal);
}

export function fetchCurrentQuestCompletion(
  signal?: AbortSignal,
): Promise<QuestCompletionView | null> {
  return readJson("/api/v1/quest-completions/current", signal);
}

export function startQuestCompletion(input: {
  source_outcome_ref: string;
  candidate_completion_ref: string;
}): Promise<QuestCompletionView> {
  return writeJson("/api/v1/quest-completions", "POST", input);
}

export function decideQuestCompletion(
  contextRef: string,
  input: {
    preview_ref: string;
    preview_hash: string;
    decision: "confirmed" | "rejected";
    reason?: string;
    acknowledge_pending_guidance?: boolean;
  },
): Promise<QuestCompletionView> {
  return writeJson(
    `/api/v1/quest-completions/${encodeURIComponent(contextRef)}/decision`,
    "POST",
    input,
  );
}

export function fetchTargetRootObservations(
  targetRef: string,
  options: {
    after?: string | null;
    limit?: number;
    signal?: AbortSignal;
  } = {},
): Promise<TargetRootObservationPage> {
  const limit = options.limit ?? 128;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 256) {
    throw new ProductError("target_root_observation_limit_invalid");
  }
  const parameters = new URLSearchParams({ limit: String(limit) });
  if (options.after) parameters.set("after", options.after);
  return readJson(
    `/api/v1/bundle/targets/${encodeURIComponent(targetRef)}`
      + `/root-observations?${parameters}`,
    options.signal,
  );
}

export async function fetchStageRootObservations(
  runRef: string,
  options: {
    after?: string | null;
    limit?: number;
    signal?: AbortSignal;
  } = {},
): Promise<StageRootObservationPage> {
  const limit = options.limit ?? 128;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 256) {
    throw new ProductError("stage_root_observation_limit_invalid");
  }
  const parameters = new URLSearchParams({ limit: String(limit) });
  if (options.after) parameters.set("after", options.after);
  const response = await fetch(
    `/api/v1/stage-runs/${encodeURIComponent(runRef)}`
      + `/root-observations?${parameters}`,
    {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: options.signal,
    },
  );
  if (!response.ok) {
    let code = `request_failed:${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: { code?: string } };
      code = payload.detail?.code ?? code;
    } catch {
      // Preserve the status fallback if the authenticated endpoint has no JSON body.
    }
    throw new ProductError(code);
  }
  return (await response.json()) as StageRootObservationPage;
}

export async function fetchStageRawOutput(
  runRef: string,
  options: {
    after?: number;
    limit?: number;
    signal?: AbortSignal;
    phase?: "primary" | "review" | "autonomous-resume" | `target-batch-${number}` | `dispatch-${number}`;
  } = {},
): Promise<StageRawOutputPage> {
  const after = options.after ?? 0;
  const limit = options.limit ?? 64 * 1024;
  if (!Number.isSafeInteger(after) || after < 0) {
    throw new ProductError("stage_raw_output_cursor_invalid");
  }
  if (!Number.isSafeInteger(limit) || limit < 4 || limit > 256 * 1024) {
    throw new ProductError("stage_raw_output_limit_invalid");
  }
  const parameters = new URLSearchParams({
    after: String(after),
    limit: String(limit),
  });
  if (options.phase) parameters.set("phase", options.phase);
  const response = await fetch(
    `/api/v1/stage-runs/${encodeURIComponent(runRef)}`
      + `/raw-output?${parameters}`,
    {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: options.signal,
    },
  );
  if (!response.ok) {
    let code = `request_failed:${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: { code?: string } };
      code = payload.detail?.code ?? code;
    } catch {
      // Preserve the status fallback if the authenticated endpoint has no JSON body.
    }
    throw new ProductError(code);
  }
  return (await response.json()) as StageRawOutputPage;
}

export async function fetchTargetRawOutput(
  targetRef: string,
  options: {
    after?: number;
    limit?: number;
    signal?: AbortSignal;
  } = {},
): Promise<TargetRawOutputPage> {
  const after = options.after ?? 0;
  const limit = options.limit ?? 64 * 1024;
  if (!Number.isSafeInteger(after) || after < 0) {
    throw new ProductError("target_raw_output_cursor_invalid");
  }
  if (!Number.isSafeInteger(limit) || limit < 4 || limit > 256 * 1024) {
    throw new ProductError("target_raw_output_limit_invalid");
  }
  const parameters = new URLSearchParams({
    after: String(after),
    limit: String(limit),
  });
  const response = await fetch(
    `/api/v1/bundle/targets/${encodeURIComponent(targetRef)}`
      + `/raw-output?${parameters}`,
    {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: options.signal,
    },
  );
  if (!response.ok) {
    let code = `request_failed:${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: { code?: string } };
      code = payload.detail?.code ?? code;
    } catch {
      // Preserve the status fallback if the authenticated endpoint has no JSON body.
    }
    throw new ProductError(code);
  }
  return (await response.json()) as TargetRawOutputPage;
}

export function fetchLiteratureSnapshot(
  snapshotRef: string,
  signal?: AbortSignal,
): Promise<LiteratureSnapshot> {
  return readJson(
    `/api/v1/literature-snapshots/${encodeURIComponent(snapshotRef)}`,
    signal,
  );
}

export function openManualQuestionCreation(
  questRef: string,
  parentQuestionRef: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson("/api/v1/manual-question-creations", "POST", {
    quest_ref: questRef,
    parent_question_ref: parentQuestionRef,
  });
}

export function fetchCurrentManualQuestionCreation(
  questRef: string,
  parentQuestionRef: string,
  signal?: AbortSignal,
): Promise<ManualQuestionCreationRawView | null> {
  const parameters = new URLSearchParams({
    quest_ref: questRef,
    parent_question_ref: parentQuestionRef,
  });
  return readJson(`/api/v1/manual-question-creations/current?${parameters}`, signal);
}

export function fetchManualQuestionCreation(
  contextRef: string,
  signal?: AbortSignal,
): Promise<ManualQuestionCreationRawView> {
  return readJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}`,
    signal,
  );
}

export function confirmManualCreationSeed(
  contextRef: string,
  seed: {
    intent: string;
    fields: ManualQuestionContent;
    accepted_material_bindings: ManualAcceptedMaterialBinding[];
    deepfetch_preference: "use" | "skip" | "later";
  },
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/seed-confirmation`,
    "POST",
    { seed },
  );
}

export function prepareManualCreationUnderstanding(
  contextRef: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/understanding`,
    "POST",
    {},
  );
}

export function startManualCreationDeepFetch(
  contextRef: string,
  expectedSeedRef: string,
  expectedSeedHash: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/deepfetch`,
    "POST",
    {
      expected_seed_ref: expectedSeedRef,
      expected_seed_hash: expectedSeedHash,
    },
  );
}

export function confirmManualDeepFetchWaiver(
  contextRef: string,
  expectedSeedRef: string,
  expectedSeedHash: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/deepfetch-waiver`,
    "POST",
    {
      expected_seed_ref: expectedSeedRef,
      expected_seed_hash: expectedSeedHash,
    },
  );
}

export function sendManualDraftingMessage(
  contextRef: string,
  expectedBasisHash: string | null | undefined,
  message: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/drafting-session/messages`,
    "POST",
    {
      ...(expectedBasisHash ? { expected_basis_hash: expectedBasisHash } : {}),
      message,
    },
  );
}

export function requestManualAiDraft(
  contextRef: string,
  input: {
    fields: ManualQuestionContent;
    intent?: string;
    use_deepfetch: boolean;
  },
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/ai-draft`,
    "POST",
    input,
  );
}

export function saveManualQuestionProposal(
  contextRef: string,
  input: {
    expected_basis_hash: string;
    expected_input_identity_hash?: string | null;
    expected_proposal_ref: string | null;
    expected_proposal_hash: string | null;
    content: ManualQuestionContent;
  },
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/proposal`,
    "PUT",
    input,
  );
}

export function confirmManualQuestionProposal(
  contextRef: string,
  input:
    | { proposal_ref: string; proposal_hash: string }
    | { content: ManualQuestionContent; intent?: string }
    | string,
  proposalHash?: string,
): Promise<ManualQuestionCreationRawView> {
  const body = typeof input === "string"
    ? { proposal_ref: input, proposal_hash: proposalHash }
    : input;
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/proposal-confirmation`,
    "POST",
    body,
  );
}

export function cancelManualQuestionCreation(
  contextRef: string,
): Promise<ManualQuestionCreationRawView> {
  return writeJson(
    `/api/v1/manual-question-creations/${encodeURIComponent(contextRef)}/cancel`,
    "POST",
    {},
  );
}

export function sendCompanionMessage(
  message: string,
  scopeRef?: string | null,
  viewContext?: CompanionViewContext | null,
  writingRequest?: CompanionWritingRequest,
  sessionRef?: string | null,
): Promise<Record<string, unknown>> {
  return writeJson("/api/v1/companion/messages", "POST", {
    ...(scopeRef ? { scope_ref: scopeRef } : {}),
    ...(sessionRef ? { session_ref: sessionRef } : {}),
    message,
    ...(viewContext ? { view_context: viewContext } : {}),
    ...(writingRequest ? { writing_request: writingRequest } : {}),
  });
}

export async function provisionCompanionContentCredential(input: {
  scope_ref: string;
  endpoint: string;
  model: string;
  api_key: string;
  api_key_ref?: string;
  session_ref?: string;
}): Promise<{ api_key_ref: string }> {
  const csrfToken = readCookie("meta_research_csrf");
  if (!csrfToken) throw new ProductError("csrf_token_unavailable");
  // Credentials bypass pending-write storage and never become a chat message.
  const response = await fetch("/api/v1/companion/content-credentials", {
    method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { Accept: "application/json", "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken, "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(input),
  });
  if (!response.ok) throw new ProductError("writing_credential_not_saved", undefined, response.status);
  const payload: unknown = await response.json();
  if (!payload || typeof payload !== "object" || !("api_key_ref" in payload)
      || typeof payload.api_key_ref !== "string" || !/^[A-Za-z0-9_-]{1,64}$/.test(payload.api_key_ref)) {
    throw new ProductError("writing_credential_not_saved");
  }
  return { api_key_ref: payload.api_key_ref };
}

export type CompanionFile = {
  workspace_ref: string;
  path: string;
  sha256: string;
  bytes: number | null;
  readable: boolean;
  download_url: string;
};

export function fetchCompanionFiles(scopeRef: string, offset = 0, signal?: AbortSignal): Promise<{
  files: CompanionFile[]; next_offset: number | null;
}> {
  const parameters = new URLSearchParams({ scope_ref: scopeRef, offset: String(offset), limit: "50" });
  return readJson(`/api/v1/companion/files?${parameters}`, signal);
}

export function startNewCompanionSession(
  scopeRef: string,
  sessionRef?: string | null,
): Promise<CompanionSessionSwitch> {
  return writeJson("/api/v1/companion/sessions/new", "POST", {
    scope_ref: scopeRef,
    ...(sessionRef ? { session_ref: sessionRef } : {}),
  });
}

export function fetchCompanionSessions(
  scopeRef: string,
  kind: "all" | "assistant" | "writing" = "all",
  includeClosed = false,
  signal?: AbortSignal,
): Promise<{ scope_ref: string; sessions: CompanionSessionSummary[] }> {
  const parameters = new URLSearchParams({
    scope_ref: scopeRef,
    kind,
    include_closed: includeClosed ? "true" : "false",
  });
  return readJson(`/api/v1/companion/sessions?${parameters}`, signal);
}

export function createCompanionSession(
  scopeRef: string,
  sessionKind: "assistant" | "writing" = "assistant",
  title?: string | null,
): Promise<CompanionSessionSummary> {
  return writeJson("/api/v1/companion/sessions", "POST", {
    scope_ref: scopeRef,
    session_kind: sessionKind,
    ...(title && title.trim() ? { title: title.trim() } : {}),
  });
}

export function updateCompanionSession(
  sessionRef: string,
  scopeRef: string,
  patch: { title?: string | null; status?: "open" | "closed" },
): Promise<CompanionSessionSummary> {
  return writeJson(
    `/api/v1/companion/sessions/${encodeURIComponent(sessionRef)}`,
    "PATCH",
    {
      scope_ref: scopeRef,
      ...patch,
    },
  );
}

export function fetchCompanionSessionMessages(
  sessionRef: string,
  scopeRef: string,
  limit = 100,
  beforeOrdinal?: number | null,
  signal?: AbortSignal,
): Promise<CompanionSessionMessagesResponse> {
  const parameters = new URLSearchParams({
    scope_ref: scopeRef,
    limit: String(limit),
  });
  if (beforeOrdinal != null) {
    parameters.set("before_ordinal", String(beforeOrdinal));
  }
  return readJson(
    `/api/v1/companion/sessions/${encodeURIComponent(sessionRef)}/messages?${parameters}`,
    signal,
  );
}

export function fetchWritingSideSession(
  parentSessionRef: string,
  scopeRef: string,
  limit = 100,
  beforeOrdinal?: number | null,
  signal?: AbortSignal,
): Promise<CompanionSideSessionResponse> {
  const parameters = new URLSearchParams({
    scope_ref: scopeRef,
    limit: String(limit),
  });
  if (beforeOrdinal != null) {
    parameters.set("before_ordinal", String(beforeOrdinal));
  }
  return readJson(
    `/api/v1/companion/sessions/${encodeURIComponent(parentSessionRef)}/side?${parameters}`,
    signal,
  );
}

export function sendWritingSideMessage(
  parentSessionRef: string,
  scopeRef: string,
  message: string,
): Promise<Record<string, unknown>> {
  return writeJson(
    `/api/v1/companion/sessions/${encodeURIComponent(parentSessionRef)}/side/messages`,
    "POST",
    { scope_ref: scopeRef, message },
  );
}

export function clearWritingSideSession(
  parentSessionRef: string,
  scopeRef: string,
): Promise<CompanionSideClearResponse> {
  const parameters = new URLSearchParams({ scope_ref: scopeRef });
  return writeJson(
    `/api/v1/companion/sessions/${encodeURIComponent(parentSessionRef)}/side?${parameters}`,
    "DELETE",
  );
}

export function forkWritingSideSession(
  parentSessionRef: string,
  scopeRef: string,
  title?: string | null,
): Promise<CompanionSessionSummary> {
  return writeJson(
    `/api/v1/companion/sessions/${encodeURIComponent(parentSessionRef)}/side/fork`,
    "POST",
    {
      scope_ref: scopeRef,
      ...(title && title.trim() ? { title: title.trim() } : {}),
    },
  );
}

export function refreshWritingSessionSnapshot(
  sessionRef: string,
  scopeRef: string,
  idempotencyNonce?: string,
  signal?: AbortSignal,
): Promise<WritingSnapshotRefreshResponse> {
  const scope =
    idempotencyNonce ??
    (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
  return writeJson(
    `/api/v1/companion/sessions/${encodeURIComponent(sessionRef)}/snapshot/refresh`,
    "POST",
    { scope_ref: scopeRef },
    {
      signal,
      retainPending: () => false,
      onRetained: () => undefined,
      idempotencyScope: `writing-snapshot-refresh:${sessionRef}:${scope}`,
    },
  );
}

export async function readHumanRequestHandoff(
  requestRef: string,
  revision: number,
  signal?: AbortSignal,
): Promise<HumanRequestHandoff> {
  const response = await fetch(
    `/api/v1/human-requests/${encodeURIComponent(requestRef)}/handoff?revision=${revision}`,
    { credentials: "same-origin", headers: { Accept: "application/json" }, signal },
  );
  if (!response.ok) {
    const retry = response.headers.get("Retry-After");
    const delay = retry === null ? 0 : /^\d+(\.\d+)?$/.test(retry)
      ? Number(retry) * 1000 : Date.parse(retry) - Date.now();
    throw new ProductError(`request_failed:${response.status}`, undefined, response.status,
      Number.isFinite(delay) ? Math.max(0, delay) : 0);
  }
  return await response.json() as HumanRequestHandoff;
}

export async function downloadHumanRequestHandoff(
  requestRef: string,
  revision: number,
  format: "md" | "html" | "pdf",
): Promise<Blob> {
  const response = await fetch(
    `/api/v1/human-requests/${encodeURIComponent(requestRef)}/handoff.${format}?revision=${revision}`,
    { credentials: "same-origin" },
  );
  if (!response.ok) throw new ProductError(`request_failed:${response.status}`);
  return response.blob();
}

export async function respondToHumanRequest(
  requestRef: string,
  response: HumanRequestResponseBody,
): Promise<Record<string, unknown>> {
  return runHumanRequestRecoverySingleFlight(
    `response:${requestRef}`,
    requestRef,
    async () => {
      await stageHumanRequestResponse(requestRef, response);
      return deliverPendingHumanRequestResponseOnce(requestRef);
    },
  );
}

// Local delivery observations retain an exact acknowledgement across view changes.
// Research acceptance and resumption still come only from the Owner projection.
export type HumanResponseDeliveryState = {
  status: "pending" | "recorded" | "rejected";
  result?: Record<string, unknown>;
  error?: string;
};
const humanResponseDeliveries = new Map<string, HumanResponseDeliveryState>();
const humanResponseDeliveryListeners = new Set<() => void>();
export function humanResponseDeliveryState(requestRef: string): HumanResponseDeliveryState | undefined {
  return humanResponseDeliveries.get(requestRef);
}
export function subscribeHumanResponseDelivery(listener: () => void): () => void {
  humanResponseDeliveryListeners.add(listener);
  return () => { humanResponseDeliveryListeners.delete(listener); };
}
function observeHumanResponseDelivery(requestRef: string, state: HumanResponseDeliveryState) {
  humanResponseDeliveries.set(requestRef, state);
  humanResponseDeliveryListeners.forEach(listener => listener());
}

export function retryHumanRequest(
  requestRef: string,
  note = "",
): Promise<HumanRequestRetryResult> {
  return writeJson<HumanRequestRetryResult>(
    `/api/v1/human-requests/${encodeURIComponent(requestRef)}/retry`,
    "POST",
    note ? { note } : {},
  );
}

async function stageHumanRequestResponse(
  requestRef: string,
  response: HumanRequestResponseBody,
): Promise<PendingHumanRequestResponse> {
  await hydratePendingHumanRequestRecovery(requestRef);
  const responsePath = humanRequestResponsePath(requestRef);
  const responseBody = JSON.parse(JSON.stringify(response)) as HumanRequestResponseBody;
  const materials = responseBody.materials ?? [];
  if (materials.length > 100 || materials.filter((item) => item.kind === "upload").length > 99
      || materials.reduce((sum, item) => sum + (item.kind === "upload" ? item.content_base64.length : 0), 0) > 89_478_488) {
    throw new ProductError("human_response_material_too_large");
  }
  const bodyJson = JSON.stringify(responseBody);
  const bodyHash = await sha256Hex(bodyJson);
  const existing = readPendingHumanRequestResponse(requestRef);
  if (existing) {
    if (existing.request_ref !== requestRef
        || existing.response_path !== responsePath
        || existing.sealed_response.body_hash !== bodyHash) {
      throw new ProductError("human_request_response_recovery_conflict");
    }
    return existing;
  }

  const pendingWrite = await reserveIdempotencyKey("POST", responsePath, bodyJson);
  const bindingJson = JSON.stringify({
    schema: "meta-research/human-request-response/v1",
    request_ref: requestRef,
    response_path: responsePath,
    response_idempotency_key: pendingWrite.key,
    response_write_slot: pendingWrite.slot,
  });
  let preparedResponse: PreparedHumanRequestRecoveryPayload;
  try {
    preparedResponse = await sealHumanRequestResponse(bodyJson, bodyHash, bindingJson);
  } catch (error) {
    pendingWrite.clear();
    throw error;
  }
  const delivery: PendingHumanRequestResponse = {
    schema: "meta-research/human-request-response/v1",
    request_ref: requestRef,
    response_path: responsePath,
    sealed_response: preparedResponse.sealed,
    response_idempotency_key: pendingWrite.key,
    response_write_slot: pendingWrite.slot,
  };
  const serialized = JSON.stringify(delivery);
  try {
    await storeHumanRequestRecoveryRecord(
      "response",
      requestRef,
      serialized,
      preparedResponse,
    );
  } catch (error) {
    pendingWrite.clear();
    throw error;
  }
  observeHumanResponseDelivery(requestRef, { status: "pending" });
  return delivery;
}

export function pendingHumanRequestResponse(
  requestRef?: string,
): PendingHumanRequestResponse | null {
  assertHumanRequestRecoveryAvailable(requestRef);
  return readPendingHumanRequestResponse(requestRef);
}

export async function pendingHumanRequestResponsePreview(requestRef: string): Promise<HumanRequestResponseBody | null> {
  await hydratePendingHumanRequestRecovery(requestRef);
  const pending = readPendingHumanRequestResponse(requestRef);
  return pending ? unsealHumanRequestResponseBody(pending.sealed_response, humanRequestResponseDeliveryBindingJson(pending)) : null;
}

export function deliverPendingHumanRequestResponse(
  requestRef: string,
): Promise<Record<string, unknown>> {
  return runHumanRequestRecoverySingleFlight(
    `response:${requestRef}`,
    requestRef,
    () => deliverPendingHumanRequestResponseOnce(requestRef),
  );
}

async function deliverPendingHumanRequestResponseOnce(
  requestRef: string,
): Promise<Record<string, unknown>> {
  await hydratePendingHumanRequestRecovery(requestRef);
  const delivery = readPendingHumanRequestResponse(requestRef);
  if (!delivery || delivery.request_ref !== requestRef
      || delivery.response_path !== humanRequestResponsePath(requestRef)) {
    throw new ProductError("human_request_response_recovery_conflict");
  }
  const response = await unsealHumanRequestResponseBody(
    delivery.sealed_response,
    humanRequestResponseDeliveryBindingJson(delivery),
  );
  const responseWrite: { value: PendingWrite | null } = { value: null };
  try {
    const result = await writeJson<Record<string, unknown>>(
      delivery.response_path,
      "POST",
      response,
      {
        signal: AbortSignal.timeout(22_000),
        retainPending: () => true,
        onRetained: () => undefined,
        onReserved: (pendingWrite) => {
          if (pendingWrite.key !== delivery.response_idempotency_key
              || pendingWrite.slot !== delivery.response_write_slot) {
            throw new ProductError("human_request_response_idempotency_mismatch");
          }
          responseWrite.value = pendingWrite;
        },
      },
    );
    observeHumanResponseDelivery(requestRef, { status: "recorded", result });
    await deleteHumanRequestRecoveryRecord(
      "response",
      delivery.request_ref,
      JSON.stringify(delivery),
      delivery.sealed_response,
    );
    responseWrite.value?.clear();
    for (const kind of ["asset-response", "asset-intake", "accepted-asset"] as const) {
      const legacy = recoveryManifestValue(kind, delivery.request_ref);
      if (legacy) await deleteHumanRequestRecoveryRecord(kind, delivery.request_ref, legacy);
    }
    return result;
  } catch (error) {
    if (isCorrectableHumanResponseRejection(error)
        || isPermanentHumanResponseRejection(error)) {
      await discardPendingHumanRequestResponse(delivery);
      observeHumanResponseDelivery(requestRef, { status: "rejected", error: error instanceof Error ? error.message : "request_failed" });
    } else {
      const deliveryState = humanResponseDeliveryState(requestRef);
      observeHumanResponseDelivery(requestRef, deliveryState?.status === "recorded"
        ? { ...deliveryState, error: error instanceof Error ? error.message : "request_failed" }
        : { status: "pending" });
    }
    throw error;
  }
}





export async function reconcileHumanRequestResponses(): Promise<boolean> {
  await hydratePendingHumanRequestRecovery(null);
  let changed = false;
  let unresolved: unknown;
  for (const response of readPendingHumanRequestResponses()) {
    try {
      await deliverPendingHumanRequestResponse(response.request_ref);
      changed = true;
    } catch (error) {
      if (!readPendingHumanRequestResponse(response.request_ref)) changed = true;
      else unresolved = error;
    }
  }
  if (unresolved) throw unresolved;
  assertHumanRequestRecoveryAvailable();
  return changed || hasLegacyHumanRequestMaterial();
}

export function hasLegacyHumanRequestMaterial(requestRef?: string): boolean {
  return ["asset-response", "asset-intake", "accepted-asset"].some((kind) =>
    requestRef ? recoveryManifestValue(kind as HumanRequestRecoveryManifestKind, requestRef) !== null
      : recoveryManifestValues(kind as HumanRequestRecoveryManifestKind).length > 0);
}





function isCorrectableHumanResponseRejection(error: unknown): boolean {
  return error instanceof ProductError && (
    error.code === "human_response_decision_invalid"
    || error.code === "human_response_facts_invalid"
    || error.code === "human_response_facts_too_large"
    || error.code === "human_response_note_invalid"
    || error.code === "human_request_material_response_invalid"
    || error.code === "human_response_reserved_facts"
    || error.code === "human_response_destination_unbound"
    || error.code === "human_response_upload_invalid"
    || error.code === "human_response_upload_path_invalid"
    || error.code === "human_response_material_too_large"
    || error.code === "human_response_linked_path_invalid"
    || error.code === "human_response_linked_path_unreadable"
    || error.code === "human_response_linked_path_changed"
    || (error.httpStatus === 409 && [
      "material_source_changed",
      "material_missing",
      "material_not_readable",
      "material_path_invalid",
      "material_safe_reader_unavailable",
      "material_selection_invalid",
      "material_unsafe",
    ].includes(error.code))
  );
}

export function isPermanentHumanResponseRejection(error: unknown): boolean {
  return error instanceof ProductError && (
    error.code === "human_request_not_current"
    || error.code === "human_request_not_found"
    || error.code === "root_agent_human_request_scope_stale"
    || error.code === "root_human_request_scope_stale"
    || error.code === "idempotency_conflict"
    || error.code === "quest_time_budget_revision_stale"
    || error.code === "research_time_approval_request_mismatch"
    || error.code === "research_time_approval_invalid"
    || error.code === "research_time_approval_request_invalid"
    || error.code === "quest_time_budget_already_unlimited"
    || error.code === "quest_time_budget_correction_invalid"
    || error.code === "human_request_response_conflict"
    || error.code === "input.invalid"
    || error.code === "reference.invalid"
    || error.code === "resource.not_found"
    || error.code === "access.denied"
    || error.code === "precondition.failed"
    || error.code === "resource.conflict"
    || error.code === "idempotency.conflict"
    || error.code === "fence.stale"
  );
}

async function discardPendingHumanRequestResponse(
  delivery: PendingHumanRequestResponse,
): Promise<void> {
  clearPendingWriteSlot(delivery.response_write_slot);
  await deleteHumanRequestRecoveryRecord(
    "response",
    delivery.request_ref,
    JSON.stringify(delivery),
    delivery.sealed_response,
  );
}

function humanRequestResponsePath(requestRef: string): string {
  return `/api/v1/human-requests/${encodeURIComponent(requestRef)}/responses`;
}

export function createHumanCommand(
  scopeRef: string,
  command: HumanCommandDraft,
): Promise<HumanCommand> {
  return writeJson("/api/v1/human-collaboration/commands", "POST", {
    scope_ref: scopeRef,
    command,
  });
}

export function convertAgentProposalToCommandDraft(
  proposal: CompanionAgentProposal,
): Promise<{ proposal: CompanionAgentProposal; command_draft: HumanCommand }> {
  if (!proposal.proposal_ref || !proposal.scope_ref || !proposal.proposal_hash) {
    throw new ProductError("agent_proposal_current_basis_required");
  }
  return writeJson(
    `/api/v1/human-collaboration/agent-proposals/${encodeURIComponent(proposal.proposal_ref)}/command-draft`,
    "POST",
    {
      expected_scope_ref: proposal.scope_ref,
      expected_proposal_hash: proposal.proposal_hash,
    },
  );
}

export function reviseHumanCommand(
  command: HumanCommand,
  draft: HumanCommandDraft,
): Promise<HumanCommand> {
  return writeJson(
    `/api/v1/human-collaboration/commands/${encodeURIComponent(command.intent_id)}/revisions`,
    "POST",
    { expected_revision: command.draft_revision, command: draft },
  );
}

export function previewHumanCommand(command: HumanCommand): Promise<HumanCommand> {
  return writeJson(
    `/api/v1/human-collaboration/commands/${encodeURIComponent(command.intent_id)}/previews`,
    "POST",
    {
      draft_revision: command.draft_revision,
      draft_hash: command.draft_hash,
    },
  );
}

export function confirmHumanCommand(command: HumanCommand): Promise<HumanCommand> {
  const preview = command.impact_preview;
  if (!preview || preview.status !== "current") {
    throw new ProductError("command_preview_current_required");
  }
  return writeJson(
    `/api/v1/human-collaboration/commands/${encodeURIComponent(command.intent_id)}/confirmations`,
    "POST",
    {
      draft_revision: command.draft_revision,
      draft_hash: command.draft_hash,
      preview_ref: preview.preview_ref,
      preview_hash: preview.preview_hash,
    },
  );
}

export function executeHumanCommand(command: HumanCommand): Promise<HumanCommand> {
  const confirmation = command.confirmation_receipt;
  if (!confirmation || command.draft.command_kind !== "research_control") {
    throw new ProductError("research_control_confirmation_required");
  }
  return writeJson(
    `/api/v1/human-collaboration/commands/${encodeURIComponent(command.intent_id)}/executions`,
    "POST",
    { confirmation_receipt_ref: confirmation.receipt_ref },
  );
}

export function authorizeHumanCommand(
  command: HumanCommand,
): Promise<HumanCapabilityAuthorization> {
  const confirmation = command.confirmation_receipt;
  if (!confirmation) throw new ProductError("human_confirmation_required");
  if (command.draft.command_kind !== "capability_authorization") {
    throw new ProductError("capability_authorization_command_required");
  }
  const payload = command.draft.payload;
  return writeJson(
    `/api/v1/human-collaboration/commands/${encodeURIComponent(command.intent_id)}/authorizations`,
    "POST",
    {
      capability: payload.capability,
      decision: payload.decision,
      scope: payload.scope,
      confirmation_receipt_ref: confirmation.receipt_ref,
    },
  );
}

export function submitHumanGuidance(
  scopeRef: string,
  text: string,
  strength: GuidanceStrength = 3,
): Promise<CompanionSoftConstraint> {
  return writeJson("/api/v1/human-collaboration/guidance", "POST", {
    scope_ref: scopeRef,
    text,
    strength,
  });
}

export function convertAgentProposalToSoftConstraint(
  proposal: CompanionAgentProposal,
  strength: GuidanceStrength = 3,
): Promise<{
  proposal: CompanionAgentProposal;
  soft_constraint: CompanionSoftConstraint;
}> {
  if (!proposal.proposal_ref || !proposal.scope_ref || !proposal.proposal_hash) {
    throw new ProductError("agent_proposal_current_basis_required");
  }
  return writeJson(
    `/api/v1/human-collaboration/agent-proposals/${encodeURIComponent(proposal.proposal_ref)}/soft-constraint`,
    "POST",
    {
      expected_scope_ref: proposal.scope_ref,
      expected_proposal_hash: proposal.proposal_hash,
      ...(strength === 3 ? {} : { strength }),
    },
  );
}

export function withdrawSoftConstraint(
  constraint: CompanionSoftConstraint,
): Promise<CompanionSoftConstraint> {
  if (!constraint.constraint_ref || constraint.revision === undefined) {
    throw new ProductError("soft_constraint_current_revision_required");
  }
  return writeJson(
    `/api/v1/human-collaboration/soft-constraints/${encodeURIComponent(constraint.constraint_ref)}/withdrawals`,
    "POST",
    { expected_revision: constraint.revision },
  );
}

export async function fetchResearchAssets(
  signal?: AbortSignal,
  offset = 0,
  limit = 50,
): Promise<ResearchAssetsView> {
  const parameters = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  return readJson(`/api/v1/research-assets?${parameters}`, signal);
}

export function fetchResearchAsset(
  memoryRef: string,
  signal?: AbortSignal,
): Promise<ResearchAssetDetail> {
  return readJson(
    `/api/v1/research-assets/${encodeURIComponent(memoryRef)}`,
    signal,
  );
}

export function fetchAssetLifecycle(assetRef: string, signal?: AbortSignal): Promise<AssetLifecycle> {
  return readJson(`/api/v1/research-assets/assets/${encodeURIComponent(assetRef)}/lifecycle`, signal);
}

export function fetchCurrentResearchAsset(assetRef: string, signal?: AbortSignal): Promise<{
  lifecycle: AssetLifecycle;
  asset: ResearchAssetItem | null;
}> {
  return readJson(`/api/v1/research-assets/assets/${encodeURIComponent(assetRef)}/current`, signal);
}

export function retireResearchAsset(
  versionRef: string,
  judgment: AssetRetirementRequest,
): Promise<AssetChangeFact> {
  return writeJson(`/api/v1/research-assets/${encodeURIComponent(versionRef)}/retirement`, "POST", judgment);
}

function fetchAssetHistory<T>(
  memoryRef: string,
  kind: "roles" | "holds" | "release-assessments",
  cursor: string | null,
  limit = 50,
): Promise<AssetHistoryPage<T>> {
  const parameters = new URLSearchParams({ limit: String(limit) });
  if (cursor !== null) parameters.set("cursor", cursor);
  return readJson(
    `/api/v1/research-assets/${encodeURIComponent(memoryRef)}/${kind}?${parameters}`,
  );
}

export function fetchAssetRoleHistory(
  memoryRef: string,
  cursor: string | null,
): Promise<AssetHistoryPage<ResearchAssetRole>> {
  return fetchAssetHistory(memoryRef, "roles", cursor);
}

export function fetchAssetHoldHistory(
  memoryRef: string,
  cursor: string | null,
): Promise<AssetHistoryPage<ResearchAssetHold>> {
  return fetchAssetHistory(memoryRef, "holds", cursor);
}

export function fetchAssetReleaseHistory(
  memoryRef: string,
  cursor: string | null,
): Promise<AssetHistoryPage<AssetReleaseAssessment>> {
  return fetchAssetHistory(memoryRef, "release-assessments", cursor);
}

export async function submitAssetIntake(
  intake: AssetIntakeRequest,
): Promise<AssetIntakeResult> {
  const result = await writeJson<AssetIntakeResult>(
    "/api/v1/research-assets/intakes",
    "POST",
    intake,
    {
      retainPending: () => true,
      onRetained: (result, pendingWrite) => {
        writeSessionValue(
          pendingAssetIntakeSlot,
          JSON.stringify({ job_ref: result.job_ref, write_slot: pendingWrite.slot }),
        );
      },
    },
  );
  return result;
}

export async function submitScopedAssetIntake(
  context: ScopedAssetIntakeContext,
  intake: AssetIntakeRequest,
): Promise<AssetIntakeResult> {
  validateScopedAssetIntakeContext(context);
  await hydratePendingHumanRequestRecovery(null);
  const exactIntake = JSON.parse(JSON.stringify(intake)) as AssetIntakeRequest;
  const intakePath = "/api/v1/research-assets/intakes" as const;
  const bodyJson = JSON.stringify(exactIntake);
  const operationRef = crypto.randomUUID();
  const operationIdentity = scopedAssetIntakeOperationIdentity(context, operationRef);
  const pendingWrite = await reserveIdempotencyKey(
    "POST",
    intakePath,
    bodyJson,
    operationIdentity,
  );
  let operation: PendingScopedAssetIntakeOperation | null = null;
  try {
    operation = await stageScopedAssetIntakeOperation(
      context,
      operationRef,
      pendingWrite,
      exactIntake,
    );
    retainScopedAssetIntakePointer(scopedAssetIntakeOperationPointer(operation));
  } catch (error) {
    if (operation) await deleteScopedAssetIntakeOperation(operation);
    pendingWrite.clear();
    throw error;
  }
  return executeScopedAssetIntakeOperation(operation);
}

export function pendingScopedAssetIntakes(
  context: ScopedAssetIntakeContext,
): ScopedAssetIntakePointer[] {
  validateScopedAssetIntakeContext(context);
  const serialized = readSessionValue(scopedAssetIntakeSlot(context));
  if (!serialized) return [];
  try {
    const parsed = JSON.parse(serialized) as unknown;
    if (!Array.isArray(parsed)) throw new Error("invalid pointer list");
    return parsed.map((value) => parseScopedAssetIntakePointer(value, context));
  } catch (caught) {
    if (caught instanceof ProductError) throw caught;
    throw new ProductError("asset_intake_recovery_invalid");
  }
}

export async function hydrateScopedAssetIntakeRecovery(
  context: ScopedAssetIntakeContext,
): Promise<ScopedAssetIntakePointer[]> {
  validateScopedAssetIntakeContext(context);
  await hydratePendingHumanRequestRecovery(null);
  assertScopedAssetIntakeRecoveryAvailable(context);
  for (const serialized of recoveryManifestValues("scoped-asset-intake")) {
    const recovery = parsePendingScopedAssetIntakeRecovery(serialized);
    if (
      recovery?.context.kind === context.kind &&
      recovery.context.ref === context.ref
    ) {
      // The durable record is canonical. In particular, a renderer may have
      // disappeared after the operation was atomically advanced to a real job
      // but before its session pointer was replaced.
      retainScopedAssetIntakePointer(scopedAssetIntakeRecoveryPointer(recovery));
    }
  }
  return pendingScopedAssetIntakes(context);
}

export function acknowledgeScopedAssetIntake(
  context: ScopedAssetIntakeContext,
  jobRef: string,
): void {
  validateScopedAssetIntakeContext(context);
  const pointers = pendingScopedAssetIntakes(context);
  const matched = pointers.find((pointer) => pointer.job_ref === jobRef);
  if (!matched) return;
  void acknowledgeScopedAssetIntakeOnce(context, matched).catch(() => undefined);
}


export async function fetchAssetIntake(
  jobRef: string,
  signal?: AbortSignal,
): Promise<AssetIntakeResult> {
  const operationRef = scopedAssetIntakeOperationRefFromJobRef(jobRef);
  if (operationRef) {
    if (signal?.aborted) throw new DOMException("The operation was aborted", "AbortError");
    await hydratePendingHumanRequestRecovery(null);
    const operation = readPendingScopedAssetIntakeOperation(operationRef);
    if (!operation) throw new ProductError("asset_intake_recovery_missing");
    return executeScopedAssetIntakeOperation(operation);
  }
  const result = await readJson<AssetIntakeResult>(
    `/api/v1/research-assets/intakes/${jobRef}`,
    signal,
  );
  return result;
}

export function pendingAssetIntakeJobRef(): string | null {
  const record = readPendingAssetIntake();
  return record?.job_ref ?? null;
}

export function acknowledgeAssetIntake(jobRef: string): void {
  clearPendingAssetIntake(jobRef);
}

export function handoffAssetToManaged(memoryRef: string): Promise<{
  version_ref: string;
  custody_ref: string;
  custody_mode: "managed";
  established_at: number;
  receipt: AssetReceipt;
}> {
  return writeJson(
    `/api/v1/research-assets/${memoryRef}/custody/managed`,
    "POST",
    {},
  );
}

export function placeAssetHold(
  memoryRef: string,
  reason: string,
): Promise<ResearchAssetHold> {
  return writeJson(`/api/v1/research-assets/${memoryRef}/holds`, "POST", { reason });
}

export function releaseAssetHold(holdRef: string): Promise<ResearchAssetHold> {
  return writeJson(`/api/v1/research-assets/holds/${holdRef}/release`, "POST", {});
}

export function assessAssetRelease(
  memoryRef: string,
  expectedReferenceRevision: number,
): Promise<AssetReleaseAssessment> {
  return writeJson(
    `/api/v1/research-assets/${memoryRef}/release-eligibility`,
    "POST",
    { expected_reference_revision: expectedReferenceRevision },
  );
}

export function acceptAssetRole(
  memoryRef: string,
  role: "evidence" | "quest_source_material",
  questRef: string,
): Promise<ResearchAssetRole> {
  return writeJson(`/api/v1/research-assets/${memoryRef}/roles`, "POST", {
    role,
    quest_ref: questRef,
  });
}

export function createQuest(): Promise<QuestCreationView> {
  return writeJson("/api/v1/quest-initializations", "POST", {});
}

export function reviseQuestDraft(
  creation: QuestCreationView,
  draft: QuestDraft,
  expected: QuestDraftWriteBasis = creation.quest_draft,
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/draft`,
    "PUT",
    {
      expected_draft_revision: expected.revision,
      expected_draft_hash: expected.hash,
      draft,
    },
  );
}

export function observeHostCompute(
  creation: QuestCreationView,
  selectedDeviceUuids: string[] = [],
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/compute-probe`,
    "POST",
    { selected_device_uuids: selectedDeviceUuids },
  );
}

export function prepareAcquisitionSession(
  creation: QuestCreationView,
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/acquisition-session`,
    "POST",
    {
      expected_draft_revision: creation.quest_draft.revision,
      expected_draft_hash: creation.quest_draft.hash,
    },
  );
}

export function generateQuestionProposal(
  creation: QuestCreationView,
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/proposal-generations`,
    "POST",
    {
      expected_draft_revision: creation.quest_draft.revision,
      expected_draft_hash: creation.quest_draft.hash,
    },
  );
}

export function saveQuestionProposal(
  creation: QuestCreationView,
  content: QuestionContent,
  explicitReview = false,
  expected: QuestionProposalWriteBasis = {
    draftRevision: creation.quest_draft.revision,
    draftHash: creation.quest_draft.hash,
    proposalRef: creation.proposal?.ref ?? null,
    proposalHash: creation.proposal?.hash ?? null,
  },
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/proposal`,
    "PUT",
    {
      expected_draft_revision: expected.draftRevision,
      expected_draft_hash: expected.draftHash,
      expected_proposal_ref: expected.proposalRef,
      expected_proposal_hash: expected.proposalHash,
      explicit_review: explicitReview,
      content,
    },
  );
}

export function sendIntentMessage(
  creation: QuestCreationView,
  message: string,
): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/intent-session/messages`,
    "POST",
    {
      expected_draft_revision: creation.quest_draft.revision,
      expected_draft_hash: creation.quest_draft.hash,
      message,
    },
  );
}

export function startNewIntentSession(initializationId: string): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${encodeURIComponent(initializationId)}/intent-session/new`,
    "POST",
    {},
  );
}

async function _safeFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (error) {
    if (
      (error instanceof DOMException && error.name === "AbortError") ||
      (error &&
        typeof error === "object" &&
        "name" in error &&
        (error as { name?: unknown }).name === "AbortError")
    ) {
      throw error;
    }
    throw new ProductError("network_unavailable");
  }
}

async function _safeJson<T>(response: Response): Promise<T> {
  try {
    return (await response.json()) as T;
  } catch {
    throw new ProductError("invalid_server_response");
  }
}

export async function fetchQuestCreation(
  initializationId: string,
  signal?: AbortSignal,
): Promise<QuestCreationView> {
  const response = await _safeFetch(
    `/api/v1/quest-initializations/${initializationId}`,
    {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal,
    },
  );
  if (!response.ok) {
    throw new ProductError(`quest_initialization_unavailable:${response.status}`);
  }
  return await _safeJson<QuestCreationView>(response);
}

export function confirmQuest(
  creation: QuestCreationView,
): Promise<QuestCreationView> {
  if (!creation.proposal) throw new ProductError("question_proposal_missing");
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/confirmation`,
    "POST",
    {
      quest_draft_revision: creation.quest_draft.revision,
      quest_draft_hash: creation.quest_draft.hash,
      proposal_ref: creation.proposal.ref,
      proposal_hash: creation.proposal.hash,
    },
  );
}

export function cancelQuest(creation: QuestCreationView): Promise<QuestCreationView> {
  return writeJson(
    `/api/v1/quest-initializations/${creation.initialization_id}/cancel`,
    "POST",
    {},
  );
}

async function readJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await _safeFetch(path, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    let code = `request_failed:${response.status}`;
    let details: Record<string, unknown> | undefined;
    try {
      const payload = (await response.json()) as {
        detail?: { code?: string; details?: Record<string, unknown> };
      };
      code = payload.detail?.code ?? code;
      details = payload.detail?.details;
    } catch {
      // Keep HTTP status fallback when daemon cannot return JSON.
    }
    throw new ProductError(code, details, response.status);
  }
  return await _safeJson<T>(response);
}

export async function writeJson<T>(
  path: string,
  method: "POST" | "PUT" | "PATCH" | "DELETE",
  body?: object,
  options?: {
    signal?: AbortSignal;
    retainPending: (payload: T) => boolean;
    onRetained: (payload: T, pendingWrite: PendingWrite) => void | Promise<void>;
    onReserved?: (pendingWrite: PendingWrite) => void;
    idempotencyScope?: string;
  },
): Promise<T> {
  const csrfToken = readCookie("meta_research_csrf");
  if (!csrfToken) throw new ProductError("csrf_token_unavailable");
  const bodyJson = body === undefined ? "" : JSON.stringify(body);
  const pendingWrite = await reserveIdempotencyKey(
    method,
    path,
    bodyJson,
    options?.idempotencyScope,
  );
  options?.onReserved?.(pendingWrite);
  const headers: Record<string, string> = {
    Accept: "application/json",
    "Idempotency-Key": pendingWrite.key,
    "X-CSRF-Token": csrfToken,
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  const response = await _safeFetch(path, {
    method,
    credentials: "same-origin",
    headers,
    ...(body !== undefined ? { body: bodyJson } : {}),
    signal: options?.signal,
  });
  if (!response.ok) {
    let code = `request_failed:${response.status}`;
    let details: Record<string, unknown> | undefined;
    try {
      const payload = (await response.json()) as {
        detail?: { code?: string; details?: Record<string, unknown> };
      };
      code = payload.detail?.code ?? code;
      details = payload.detail?.details;
    } catch {
      // The status remains an actionable fallback when the daemon cannot return JSON.
    }
    throw new ProductError(code, details, response.status);
  }
  const payload = await _safeJson<T>(response);
  if (options?.retainPending(payload)) await options.onRetained(payload, pendingWrite);
  else pendingWrite.clear();
  return payload;
}

const inMemoryPendingWrites = new Map<string, string>();
const pendingAssetIntakeSlot = "meta_research_pending_asset_intake";
const scopedAssetIntakeSlotPrefix = "meta_research_pending_asset_intake:v2";
const scopedAssetIntakeRecoveryJobPrefix = "local-scoped-asset-intake:";
const pendingHumanRequestResponseSlot = "meta_research_pending_human_request_response";
const pendingHumanRequestAssetResponseSlot =
  "meta_research_pending_human_request_asset_response";
const pendingHumanRequestAssetIntakeOperationSlot =
  "meta_research_pending_human_request_asset_intake_operation";
const pendingAcceptedHumanRequestAssetSlot =
  "meta_research_pending_human_request_accepted_asset";
const humanRequestRecoveryManifestSlots = [
  pendingHumanRequestResponseSlot,
  pendingHumanRequestAssetResponseSlot,
  pendingHumanRequestAssetIntakeOperationSlot,
  pendingAcceptedHumanRequestAssetSlot,
] as const;
type HumanRequestRecoveryManifestKind =
  | "response"
  | "asset-response"
  | "asset-intake"
  | "accepted-asset"
  | "scoped-asset-intake";
const humanRequestRecoveryManifestKinds: Array<{
  kind: HumanRequestRecoveryManifestKind;
  legacySlot: typeof humanRequestRecoveryManifestSlots[number];
}> = [
  { kind: "response", legacySlot: pendingHumanRequestResponseSlot },
  { kind: "asset-response", legacySlot: pendingHumanRequestAssetResponseSlot },
  { kind: "asset-intake", legacySlot: pendingHumanRequestAssetIntakeOperationSlot },
  { kind: "accepted-asset", legacySlot: pendingAcceptedHumanRequestAssetSlot },
];
const humanRequestRecoveryManifestCache = new Map<string, string>();
const humanRequestRecoveryFlights = new Map<string, Promise<unknown>>();
type HumanRequestRecoveryRecord =
  | { status: "ready"; serialized: string; descriptor: HumanRequestRecoveryManifestDescriptor }
  | { status: "failed"; serialized: unknown; requestRef?: string; error: ProductError };
let humanRequestRecoveryRecords = new Map<string, HumanRequestRecoveryRecord>();
let humanRequestRecoveryHydration: Promise<void> | null = null;

function runHumanRequestRecoverySingleFlight<T>(
  identity: string,
  requestRef: string,
  operation: () => Promise<T>,
): Promise<T> {
  return runRecoverySingleFlight(
    identity,
    `meta-research:human-request-recovery:${requestRef}`,
    operation,
  );
}

function runRecoverySingleFlight<T>(
  identity: string,
  lockName: string,
  operation: () => Promise<T>,
): Promise<T> {
  const existing = humanRequestRecoveryFlights.get(identity);
  if (existing) return existing as Promise<T>;
  const execute = (): Promise<T> => {
    if (typeof navigator !== "undefined" && navigator.locks) {
      return navigator.locks.request(
        lockName,
        { mode: "exclusive" },
        () => operation(),
      ) as unknown as Promise<T>;
    }
    return operation();
  };
  const flight = execute().finally(() => {
    if (humanRequestRecoveryFlights.get(identity) === flight) {
      humanRequestRecoveryFlights.delete(identity);
    }
  });
  humanRequestRecoveryFlights.set(identity, flight);
  return flight;
}

type PendingWrite = { key: string; slot: string; clear: () => void };
type PendingAssetIntake = { job_ref: string; write_slot: string };

function validateScopedAssetIntakeContext(
  context: ScopedAssetIntakeContext,
): void {
  if (
    context.kind !== "quest_creation" ||
    !context.ref ||
    context.ref.length > 512
  ) {
    throw new ProductError("asset_intake_context_invalid");
  }
}

function scopedAssetIntakeSlot(context: ScopedAssetIntakeContext): string {
  validateScopedAssetIntakeContext(context);
  return `${scopedAssetIntakeSlotPrefix}:${context.kind}:${encodeURIComponent(context.ref)}`;
}

function parseScopedAssetIntakePointer(
  value: unknown,
  context: ScopedAssetIntakeContext,
): ScopedAssetIntakePointer {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new ProductError("asset_intake_recovery_invalid");
  }
  const pointer = value as Partial<ScopedAssetIntakePointer>;
  const operationRef = typeof pointer.operation_ref === "string"
    ? pointer.operation_ref
    : null;
  if (
    typeof pointer.job_ref !== "string" ||
    !pointer.job_ref ||
    pointer.job_ref.length > 512 ||
    typeof pointer.write_slot !== "string" ||
    !pointer.write_slot.startsWith("meta_research_pending_write:") ||
    typeof pointer.display_name !== "string" ||
    !pointer.display_name ||
    pointer.display_name.length > 512 ||
    pointer.context?.kind !== context.kind ||
    pointer.context.ref !== context.ref ||
    (operationRef !== null && (!operationRef || operationRef.length > 128)) ||
    (pointer.job_ref.startsWith(scopedAssetIntakeRecoveryJobPrefix) &&
      scopedAssetIntakeOperationRefFromJobRef(pointer.job_ref) !== operationRef)
  ) {
    throw new ProductError("asset_intake_recovery_invalid");
  }
  return pointer as ScopedAssetIntakePointer;
}

function scopedAssetIntakeOperationJobRef(operationRef: string): string {
  return `${scopedAssetIntakeRecoveryJobPrefix}${operationRef}`;
}

function scopedAssetIntakeOperationRefFromJobRef(jobRef: string): string | null {
  if (!jobRef.startsWith(scopedAssetIntakeRecoveryJobPrefix)) return null;
  const operationRef = jobRef.slice(scopedAssetIntakeRecoveryJobPrefix.length);
  if (!operationRef || operationRef.length > 128) {
    throw new ProductError("asset_intake_recovery_invalid");
  }
  return operationRef;
}

function scopedAssetIntakeOperationIdentity(
  context: ScopedAssetIntakeContext,
  operationRef: string,
): string {
  validateScopedAssetIntakeContext(context);
  return `${context.kind}:${encodeURIComponent(context.ref)}:${operationRef}`;
}

function scopedAssetIntakeOperationBindingJson(
  operation: Omit<PendingScopedAssetIntakeOperation, "sealed_operation">,
): string {
  return JSON.stringify({
    schema: operation.schema,
    operation_ref: operation.operation_ref,
    context: operation.context,
    intake_path: operation.intake_path,
    asset_idempotency_key: operation.asset_idempotency_key,
    asset_write_slot: operation.asset_write_slot,
    display_name: operation.display_name,
  });
}

function scopedAssetIntakeOperationPointer(
  operation: PendingScopedAssetIntakeOperation,
): ScopedAssetIntakePointer {
  return {
    job_ref: scopedAssetIntakeOperationJobRef(operation.operation_ref),
    write_slot: operation.asset_write_slot,
    context: operation.context,
    display_name: operation.display_name,
    operation_ref: operation.operation_ref,
  };
}

function scopedAssetIntakeJobPointer(
  job: PendingScopedAssetIntakeJob,
): ScopedAssetIntakePointer {
  return {
    job_ref: job.job_ref,
    write_slot: job.asset_write_slot,
    context: job.context,
    display_name: job.display_name,
    operation_ref: job.operation_ref,
  };
}

function scopedAssetIntakeRecoveryPointer(
  recovery: PendingScopedAssetIntakeRecovery,
): ScopedAssetIntakePointer {
  return recovery.schema === "meta-research/scoped-asset-intake/v1"
    ? scopedAssetIntakeOperationPointer(recovery)
    : scopedAssetIntakeJobPointer(recovery);
}

function retainScopedAssetIntakePointer(pointer: ScopedAssetIntakePointer): void {
  const current = pendingScopedAssetIntakes(pointer.context);
  const next = [
    ...current.filter((item) =>
      item.job_ref !== pointer.job_ref &&
      (!pointer.operation_ref || item.operation_ref !== pointer.operation_ref)
    ),
    pointer,
  ];
  const serialized = JSON.stringify(next);
  writeSessionValue(scopedAssetIntakeSlot(pointer.context), serialized);
  if (readSessionValue(scopedAssetIntakeSlot(pointer.context)) !== serialized) {
    throw new ProductError("asset_intake_recovery_pointer_store_unavailable");
  }
}

async function acknowledgeScopedAssetIntakeOnce(
  context: ScopedAssetIntakeContext,
  matched: ScopedAssetIntakePointer,
): Promise<void> {
  const operationRef = matched.operation_ref;
  if (operationRef) {
    await hydratePendingHumanRequestRecovery(null);
    const recovery = readPendingScopedAssetIntakeRecovery(operationRef);
    if (
      recovery &&
      recovery.context.kind === context.kind &&
      recovery.context.ref === context.ref
    ) {
      await deleteScopedAssetIntakeRecovery(recovery);
    }
  }

  // Remove the volatile locator only after the durable descriptor is gone.
  // If IndexedDB cleanup is interrupted, reload can still reconstruct and
  // safely repeat the terminal bind acknowledgement.
  clearPendingWriteSlot(matched.write_slot);
  const current = pendingScopedAssetIntakes(context);
  const remaining = current.filter((pointer) =>
    pointer.job_ref !== matched.job_ref &&
    (!operationRef || pointer.operation_ref !== operationRef)
  );
  if (remaining.length) {
    writeSessionValue(scopedAssetIntakeSlot(context), JSON.stringify(remaining));
  } else {
    removeSessionValue(scopedAssetIntakeSlot(context));
  }
}

function removeScopedAssetIntakeOperationPointer(
  operation: PendingScopedAssetIntakeOperation,
): void {
  const current = pendingScopedAssetIntakes(operation.context);
  const remaining = current.filter((pointer) =>
    pointer.operation_ref !== operation.operation_ref &&
    pointer.job_ref !== scopedAssetIntakeOperationJobRef(operation.operation_ref)
  );
  if (remaining.length) {
    writeSessionValue(scopedAssetIntakeSlot(operation.context), JSON.stringify(remaining));
  } else {
    removeSessionValue(scopedAssetIntakeSlot(operation.context));
  }
}

async function stageScopedAssetIntakeOperation(
  context: ScopedAssetIntakeContext,
  operationRef: string,
  pendingWrite: PendingWrite,
  intake: AssetIntakeRequest,
): Promise<PendingScopedAssetIntakeOperation> {
  const descriptor: Omit<PendingScopedAssetIntakeOperation, "sealed_operation"> = {
    schema: "meta-research/scoped-asset-intake/v1",
    operation_ref: operationRef,
    context: { ...context },
    intake_path: "/api/v1/research-assets/intakes",
    asset_idempotency_key: pendingWrite.key,
    asset_write_slot: pendingWrite.slot,
    display_name: intake.display_name,
  };
  const bodyJson = JSON.stringify(intake);
  const preparedOperation = await sealHumanRequestResponse(
    bodyJson,
    await sha256Hex(bodyJson),
    scopedAssetIntakeOperationBindingJson(descriptor),
  );
  const operation: PendingScopedAssetIntakeOperation = {
    ...descriptor,
    sealed_operation: preparedOperation.sealed,
  };
  await storeHumanRequestRecoveryRecord(
    "scoped-asset-intake",
    scopedAssetIntakeOperationIdentity(context, operationRef),
    JSON.stringify(operation),
    preparedOperation,
  );
  return operation;
}

function executeScopedAssetIntakeOperation(
  operation: PendingScopedAssetIntakeOperation,
): Promise<AssetIntakeResult> {
  const identity = scopedAssetIntakeOperationIdentity(
    operation.context,
    operation.operation_ref,
  );
  return runRecoverySingleFlight(
    `scoped-asset-intake:${identity}`,
    `meta-research:scoped-asset-intake-recovery:${identity}`,
    () => executeScopedAssetIntakeOperationOnce(operation),
  );
}

async function executeScopedAssetIntakeOperationOnce(
  operation: PendingScopedAssetIntakeOperation,
): Promise<AssetIntakeResult> {
  const intake = await unsealScopedAssetIntakeOperation(operation);
  try {
    return await writeJson<AssetIntakeResult>(
      operation.intake_path,
      "POST",
      intake,
      {
        idempotencyScope: scopedAssetIntakeOperationIdentity(
          operation.context,
          operation.operation_ref,
        ),
        retainPending: () => true,
        onReserved: (pendingWrite) => {
          if (pendingWrite.key !== operation.asset_idempotency_key ||
              pendingWrite.slot !== operation.asset_write_slot) {
            throw new ProductError("asset_intake_recovery_idempotency_mismatch");
          }
        },
        onRetained: async (result) => {
          const job = await transitionScopedAssetIntakeOperationToJob(operation, result);
          retainScopedAssetIntakePointer(scopedAssetIntakeJobPointer(job));
        },
      },
    );
  } catch (error) {
    if (isPermanentScopedAssetIntakeRejection(error)) {
      await discardScopedAssetIntakeOperation(operation);
    }
    throw error;
  }
}

async function deleteScopedAssetIntakeOperation(
  operation: PendingScopedAssetIntakeOperation,
): Promise<void> {
  await deleteHumanRequestRecoveryRecord(
    "scoped-asset-intake",
    scopedAssetIntakeOperationIdentity(operation.context, operation.operation_ref),
    JSON.stringify(operation),
    operation.sealed_operation,
  );
}

async function transitionScopedAssetIntakeOperationToJob(
  operation: PendingScopedAssetIntakeOperation,
  result: AssetIntakeResult,
): Promise<PendingScopedAssetIntakeJob> {
  if (
    typeof result.job_ref !== "string" ||
    !result.job_ref ||
    result.job_ref.length > 512 ||
    result.job_ref.startsWith(scopedAssetIntakeRecoveryJobPrefix)
  ) {
    throw new ProductError("asset_intake_recovery_job_invalid");
  }
  const job: PendingScopedAssetIntakeJob = {
    schema: "meta-research/scoped-asset-intake-job/v1",
    operation_ref: operation.operation_ref,
    context: { ...operation.context },
    job_ref: result.job_ref,
    asset_write_slot: operation.asset_write_slot,
    display_name: operation.display_name,
  };
  await replaceHumanRequestRecoveryRecord(
    "scoped-asset-intake",
    scopedAssetIntakeOperationIdentity(operation.context, operation.operation_ref),
    JSON.stringify(operation),
    JSON.stringify(job),
    operation.sealed_operation,
  );
  return job;
}

async function deleteScopedAssetIntakeRecovery(
  recovery: PendingScopedAssetIntakeRecovery,
): Promise<void> {
  await deleteHumanRequestRecoveryRecord(
    "scoped-asset-intake",
    scopedAssetIntakeOperationIdentity(recovery.context, recovery.operation_ref),
    JSON.stringify(recovery),
    recovery.schema === "meta-research/scoped-asset-intake/v1"
      ? recovery.sealed_operation
      : undefined,
  );
}

async function discardScopedAssetIntakeOperation(
  operation: PendingScopedAssetIntakeOperation,
): Promise<void> {
  // Keep the replay locator until the sealed record is durably gone. If local
  // cleanup is interrupted, the same known rejection can be replayed solely to
  // finish cleanup instead of leaving an unrecoverable pointer/body split.
  await deleteScopedAssetIntakeOperation(operation);
  removeScopedAssetIntakeOperationPointer(operation);
  clearPendingWriteSlot(operation.asset_write_slot);
}

function isPermanentScopedAssetIntakeRejection(error: unknown): boolean {
  if (!(error instanceof ProductError)) return false;
  return new Set([
    "idempotency_conflict",
    "asset_intake_idempotency_conflict",
    "asset_intake_idempotency_key_invalid",
    "asset_intake_request_invalid",
    "asset_content_base64_invalid",
    "asset_content_encoding_ambiguous",
    "asset_content_invalid",
    "asset_content_required",
    "asset_content_too_large",
    "asset_custody_mode_invalid",
    "asset_display_name_invalid",
    "asset_media_type_invalid",
    "asset_provenance_invalid",
    "asset_provenance_too_large",
    "asset_ref_invalid",
    "asset_source_kind_invalid",
    "asset_source_kind_not_supported",
    "asset_source_locator_absolute_required",
    "asset_source_locator_invalid",
    "asset_source_locator_required",
    "asset_source_payload_ambiguous",
    "request_failed:400",
    "request_failed:413",
    "request_failed:415",
    "request_failed:422",
  ]).has(error.code);
}

function fallbackFingerprint(input: string): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  for (let i = 0; i < input.length; i += 1) {
    const code = input.charCodeAt(i);
    h1 = Math.imul(h1 ^ code, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ (code + i), 0x85ebca6b) >>> 0;
  }
  return `${h1.toString(16).padStart(8, "0")}${h2.toString(16).padStart(8, "0")}_${input.length.toString(16)}`;
}

function fallbackUuid(): string {
  const cryptoObj = globalThis.crypto;
  if (typeof cryptoObj?.randomUUID === "function") {
    return cryptoObj.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (typeof cryptoObj?.getRandomValues === "function") {
    cryptoObj.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

async function reserveIdempotencyKey(
  method: string,
  path: string,
  bodyJson: string,
  scopeIdentity = "",
): Promise<PendingWrite> {
  const fingerprintInput = scopeIdentity
    ? `${method}\n${path}\n${scopeIdentity}\n${bodyJson}`
    : `${method}\n${path}\n${bodyJson}`;
  let fingerprint: string;
  const subtle = globalThis.crypto?.subtle;
  if (subtle && typeof subtle.digest === "function") {
    const bytes = new TextEncoder().encode(fingerprintInput);
    const digest = await subtle.digest("SHA-256", bytes);
    fingerprint = Array.from(new Uint8Array(digest), (byte) =>
      byte.toString(16).padStart(2, "0"),
    ).join("");
  } else {
    fingerprint = fallbackFingerprint(fingerprintInput);
  }
  const slot = `meta_research_pending_write:${fingerprint}`;
  const existing = inMemoryPendingWrites.get(slot) ?? readSessionValue(slot);
  const key = existing ?? fallbackUuid();
  inMemoryPendingWrites.set(slot, key);
  writeSessionValue(slot, key);
  return {
    key,
    slot,
    clear: () => {
      inMemoryPendingWrites.delete(slot);
      removeSessionValue(slot);
    },
  };
}

function readPendingAssetIntake(): PendingAssetIntake | null {
  const value = readSessionValue(pendingAssetIntakeSlot);
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Partial<PendingAssetIntake>;
    return typeof parsed.job_ref === "string" && typeof parsed.write_slot === "string"
      ? { job_ref: parsed.job_ref, write_slot: parsed.write_slot }
      : null;
  } catch {
    return null;
  }
}

function clearPendingAssetIntake(jobRef: string): void {
  const record = readPendingAssetIntake();
  if (!record || record.job_ref !== jobRef) return;
  inMemoryPendingWrites.delete(record.write_slot);
  removeSessionValue(record.write_slot);
  removeSessionValue(pendingAssetIntakeSlot);
}

function removePendingAssetIntakeMarker(jobRef: string): void {
  const record = readPendingAssetIntake();
  if (record?.job_ref === jobRef) removeSessionValue(pendingAssetIntakeSlot);
}

function clearPendingWriteSlot(slot: string): void {
  inMemoryPendingWrites.delete(slot);
  removeSessionValue(slot);
}

function humanRequestRecoveryManifestKey(
  kind: HumanRequestRecoveryManifestKind,
  requestRef: string,
): string {
  return `meta-research/human-request-recovery/v2:${kind}:${encodeURIComponent(requestRef)}`;
}

function recoveryManifestValues(kind: HumanRequestRecoveryManifestKind): string[] {
  const prefix = `meta-research/human-request-recovery/v2:${kind}:`;
  return Array.from(humanRequestRecoveryManifestCache.entries())
    .filter(([key]) => key.startsWith(prefix))
    .map(([, serialized]) => serialized);
}

function recoveryManifestValue(
  kind: HumanRequestRecoveryManifestKind,
  requestRef?: string,
): string | null {
  if (requestRef) {
    assertHumanRequestRecoveryAvailable(requestRef);
    return humanRequestRecoveryManifestCache.get(
      humanRequestRecoveryManifestKey(kind, requestRef),
    ) ?? null;
  }
  return recoveryManifestValues(kind)[0] ?? null;
}

function parsePendingHumanRequestResponse(
  value: string | null,
): PendingHumanRequestResponse | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Partial<PendingHumanRequestResponse>;
    const sealed = parsed.sealed_response as
      | Partial<PendingHumanRequestResponse["sealed_response"]>
      | undefined;
    const valid = parsed.schema === "meta-research/human-request-response/v1"
      && typeof parsed.request_ref === "string"
      && typeof parsed.response_path === "string"
      && typeof parsed.response_idempotency_key === "string"
      && typeof parsed.response_write_slot === "string"
      && sealed?.algorithm === "AES-GCM"
      && typeof sealed.key_ref === "string"
      && typeof sealed.iv_base64 === "string"
      && typeof sealed.ciphertext_ref === "string"
      && typeof sealed.body_hash === "string"
      && typeof sealed.binding_hash === "string";
    if (!valid) throw new ProductError("human_request_response_recovery_invalid");
    return parsed as PendingHumanRequestResponse;
  } catch (error) {
    if (error instanceof ProductError) throw error;
    throw new ProductError("human_request_response_recovery_invalid");
  }
}

function readPendingHumanRequestResponse(
  requestRef?: string,
): PendingHumanRequestResponse | null {
  return parsePendingHumanRequestResponse(recoveryManifestValue("response", requestRef));
}

function readPendingHumanRequestResponses(): PendingHumanRequestResponse[] {
  return recoveryManifestValues("response").map((serialized) => {
    const response = parsePendingHumanRequestResponse(serialized);
    if (!response) throw new ProductError("human_request_response_recovery_invalid");
    return response;
  });
}





function parsePendingScopedAssetIntakeOperation(
  value: string | null,
): PendingScopedAssetIntakeOperation | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Partial<PendingScopedAssetIntakeOperation>;
    const context = parsed.context as Partial<ScopedAssetIntakeContext> | undefined;
    const sealed = parsed.sealed_operation as
      | Partial<SealedRecoveryPayload>
      | undefined;
    const valid = parsed.schema === "meta-research/scoped-asset-intake/v1"
      && typeof parsed.operation_ref === "string"
      && parsed.operation_ref.length > 0
      && parsed.operation_ref.length <= 128
      && context?.kind === "quest_creation"
      && typeof context.ref === "string"
      && context.ref.length > 0
      && context.ref.length <= 512
      && parsed.intake_path === "/api/v1/research-assets/intakes"
      && typeof parsed.asset_idempotency_key === "string"
      && parsed.asset_idempotency_key.length > 0
      && parsed.asset_idempotency_key.length <= 128
      && typeof parsed.asset_write_slot === "string"
      && parsed.asset_write_slot.startsWith("meta_research_pending_write:")
      && typeof parsed.display_name === "string"
      && parsed.display_name.length > 0
      && parsed.display_name.length <= 512
      && sealed?.algorithm === "AES-GCM"
      && typeof sealed.key_ref === "string"
      && typeof sealed.iv_base64 === "string"
      && typeof sealed.ciphertext_ref === "string"
      && typeof sealed.body_hash === "string"
      && typeof sealed.binding_hash === "string";
    if (!valid) throw new ProductError("asset_intake_recovery_invalid");
    return parsed as PendingScopedAssetIntakeOperation;
  } catch (error) {
    if (error instanceof ProductError) throw error;
    throw new ProductError("asset_intake_recovery_invalid");
  }
}

function parsePendingScopedAssetIntakeJob(
  value: string | null,
): PendingScopedAssetIntakeJob | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Partial<PendingScopedAssetIntakeJob>;
    const context = parsed.context as Partial<ScopedAssetIntakeContext> | undefined;
    const valid = parsed.schema === "meta-research/scoped-asset-intake-job/v1"
      && typeof parsed.operation_ref === "string"
      && parsed.operation_ref.length > 0
      && parsed.operation_ref.length <= 128
      && context?.kind === "quest_creation"
      && typeof context.ref === "string"
      && context.ref.length > 0
      && context.ref.length <= 512
      && typeof parsed.job_ref === "string"
      && parsed.job_ref.length > 0
      && parsed.job_ref.length <= 512
      && !parsed.job_ref.startsWith(scopedAssetIntakeRecoveryJobPrefix)
      && typeof parsed.asset_write_slot === "string"
      && parsed.asset_write_slot.startsWith("meta_research_pending_write:")
      && typeof parsed.display_name === "string"
      && parsed.display_name.length > 0
      && parsed.display_name.length <= 512;
    if (!valid) throw new ProductError("asset_intake_recovery_invalid");
    return parsed as PendingScopedAssetIntakeJob;
  } catch (error) {
    if (error instanceof ProductError) throw error;
    throw new ProductError("asset_intake_recovery_invalid");
  }
}

function parsePendingScopedAssetIntakeRecovery(
  value: string | null,
): PendingScopedAssetIntakeRecovery | null {
  if (!value) return null;
  let schema: unknown;
  try {
    schema = (JSON.parse(value) as { schema?: unknown }).schema;
  } catch {
    throw new ProductError("asset_intake_recovery_invalid");
  }
  if (schema === "meta-research/scoped-asset-intake/v1") {
    return parsePendingScopedAssetIntakeOperation(value);
  }
  if (schema === "meta-research/scoped-asset-intake-job/v1") {
    return parsePendingScopedAssetIntakeJob(value);
  }
  throw new ProductError("asset_intake_recovery_invalid");
}

function readPendingScopedAssetIntakeOperation(
  operationRef: string,
): PendingScopedAssetIntakeOperation | null {
  assertScopedAssetIntakeRecoveryAvailable(undefined, operationRef);
  for (const serialized of recoveryManifestValues("scoped-asset-intake")) {
    const recovery = parsePendingScopedAssetIntakeRecovery(serialized);
    if (
      recovery?.schema === "meta-research/scoped-asset-intake/v1" &&
      recovery.operation_ref === operationRef
    ) return recovery;
  }
  return null;
}

function readPendingScopedAssetIntakeRecovery(
  operationRef: string,
): PendingScopedAssetIntakeRecovery | null {
  assertScopedAssetIntakeRecoveryAvailable(undefined, operationRef);
  for (const serialized of recoveryManifestValues("scoped-asset-intake")) {
    const recovery = parsePendingScopedAssetIntakeRecovery(serialized);
    if (recovery?.operation_ref === operationRef) return recovery;
  }
  return null;
}





const humanRequestRecoveryDatabase = "meta_research_human_request_recovery";
const humanRequestRecoveryKeyStore = "sealed_response_keys";
const humanRequestRecoveryCiphertextStore = "sealed_payloads";
const humanRequestRecoveryManifestStore = "recovery_manifests";

type PreparedHumanRequestRecoveryPayload = {
  sealed: SealedRecoveryPayload;
  key: CryptoKey;
  ciphertext: ArrayBuffer;
};

async function sealHumanRequestResponse(
  bodyJson: string,
  bodyHash: string,
  bindingJson: string,
): Promise<PreparedHumanRequestRecoveryPayload> {
  const key = await crypto.subtle.generateKey(
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
  const keyRef = crypto.randomUUID();
  const ciphertextRef = crypto.randomUUID();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = await crypto.subtle.encrypt(
    {
      name: "AES-GCM",
      iv,
      additionalData: new TextEncoder().encode(bindingJson),
    },
    key,
    new TextEncoder().encode(bodyJson),
  );
  return {
    sealed: {
      algorithm: "AES-GCM",
      key_ref: keyRef,
      iv_base64: bytesToBase64(iv),
      ciphertext_ref: ciphertextRef,
      body_hash: bodyHash,
      binding_hash: await sha256Hex(bindingJson),
    },
    key,
    ciphertext,
  };
}

async function unsealHumanRequestResponseBody(
  sealedResponse: SealedRecoveryPayload,
  bindingJson: string,
): Promise<HumanRequestResponseBody> {
  const bodyJson = await unsealRecoveryPayload(sealedResponse, bindingJson);
  try {
    const parsed = JSON.parse(bodyJson) as Partial<HumanRequestResponseBody>;
    const valid = (parsed.decision === "provided"
      || parsed.decision === "declined"
      || parsed.decision === "deferred")
      && parsed.facts !== null
      && typeof parsed.facts === "object"
      && !Array.isArray(parsed.facts)
      && typeof parsed.note === "string";
    if (!valid) throw new Error("invalid response shape");
    return parsed as HumanRequestResponseBody;
  } catch {
    throw new ProductError("human_request_asset_response_body_invalid");
  }
}

async function unsealScopedAssetIntakeOperation(
  operation: PendingScopedAssetIntakeOperation,
): Promise<AssetIntakeRequest> {
  const { sealed_operation: _sealed, ...descriptor } = operation;
  const bodyJson = await unsealRecoveryPayload(
    operation.sealed_operation,
    scopedAssetIntakeOperationBindingJson(descriptor),
  );
  try {
    const parsed = JSON.parse(bodyJson) as Partial<AssetIntakeRequest>;
    const valid = parsed !== null
      && typeof parsed === "object"
      && !Array.isArray(parsed)
      && typeof parsed.source_kind === "string"
      && typeof parsed.custody_mode === "string"
      && parsed.display_name === operation.display_name
      && typeof parsed.media_type === "string";
    if (!valid) throw new Error("invalid scoped intake operation shape");
    return parsed as AssetIntakeRequest;
  } catch {
    throw new ProductError("asset_intake_recovery_body_invalid");
  }
}

async function unsealRecoveryPayload(
  sealed: SealedRecoveryPayload,
  bindingJson: string,
): Promise<string> {
  if (await sha256Hex(bindingJson) !== sealed.binding_hash) {
    throw new ProductError("human_request_recovery_binding_invalid");
  }
  const recoveryPayload = await readHumanRequestRecoveryPayload(
    sealed.key_ref,
    sealed.ciphertext_ref,
  );
  if (!recoveryPayload) {
    throw new ProductError("human_request_recovery_sealing_key_missing");
  }
  let bodyJson: string;
  try {
    const plaintext = await crypto.subtle.decrypt(
      {
        name: "AES-GCM",
        iv: base64ToBytes(sealed.iv_base64),
        additionalData: new TextEncoder().encode(bindingJson),
      },
      recoveryPayload.key,
      recoveryPayload.ciphertext,
    );
    bodyJson = new TextDecoder().decode(plaintext);
  } catch {
    throw new ProductError("human_request_recovery_seal_invalid");
  }
  if (await sha256Hex(bodyJson) !== sealed.body_hash) {
    throw new ProductError("human_request_recovery_body_invalid");
  }
  return bodyJson;
}

function humanRequestResponseDeliveryBindingJson(
  delivery: PendingHumanRequestResponse,
): string {
  return JSON.stringify({
    schema: delivery.schema,
    request_ref: delivery.request_ref,
    response_path: delivery.response_path,
    response_idempotency_key: delivery.response_idempotency_key,
    response_write_slot: delivery.response_write_slot,
  });
}

async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
  }
  return btoa(binary);
}

function base64ToBytes(value: string): Uint8Array<ArrayBuffer> {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

async function openHumanRequestRecoveryDatabase(): Promise<IDBDatabase> {
  if (typeof indexedDB === "undefined") {
    throw new ProductError("human_request_asset_response_key_store_unavailable");
  }
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(humanRequestRecoveryDatabase, 3);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(humanRequestRecoveryKeyStore)) {
        request.result.createObjectStore(humanRequestRecoveryKeyStore);
      }
      if (!request.result.objectStoreNames.contains(humanRequestRecoveryCiphertextStore)) {
        request.result.createObjectStore(humanRequestRecoveryCiphertextStore);
      }
      if (!request.result.objectStoreNames.contains(humanRequestRecoveryManifestStore)) {
        request.result.createObjectStore(humanRequestRecoveryManifestStore);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(new ProductError(
      "human_request_asset_response_key_store_unavailable",
    ));
    request.onblocked = () => reject(new ProductError(
      "human_request_asset_response_key_store_unavailable",
    ));
  });
}

async function readHumanRequestRecoveryPayload(
  keyRef: string,
  ciphertextRef: string,
): Promise<{ key: CryptoKey; ciphertext: ArrayBuffer } | null> {
  const database = await openHumanRequestRecoveryDatabase();
  try {
    return await new Promise<{ key: CryptoKey; ciphertext: ArrayBuffer } | null>(
      (resolve, reject) => {
        const transaction = database.transaction(
          [humanRequestRecoveryKeyStore, humanRequestRecoveryCiphertextStore],
          "readonly",
        );
        const keyRequest = transaction.objectStore(humanRequestRecoveryKeyStore).get(keyRef);
        const ciphertextRequest = transaction.objectStore(humanRequestRecoveryCiphertextStore)
          .get(ciphertextRef);
        transaction.oncomplete = () => {
          const key = keyRequest.result as CryptoKey | undefined;
          const ciphertext = ciphertextRequest.result as ArrayBuffer | undefined;
          resolve(key && ciphertext ? { key, ciphertext } : null);
        };
        transaction.onerror = () => reject(new ProductError(
          "human_request_asset_response_key_store_unavailable",
        ));
        transaction.onabort = () => reject(new ProductError(
          "human_request_asset_response_key_store_unavailable",
        ));
      },
    );
  } finally {
    database.close();
  }
}

export async function hydratePendingHumanRequestRecovery(requestRef?: string | null): Promise<void> {
  if (!humanRequestRecoveryHydration) {
    const hydration = hydratePendingHumanRequestRecoveryOnce();
    const wrappedHydration = hydration.finally(() => {
      if (humanRequestRecoveryHydration === wrappedHydration) {
        humanRequestRecoveryHydration = null;
      }
    });
    humanRequestRecoveryHydration = wrappedHydration;
  }
  await humanRequestRecoveryHydration;
  assertHumanRequestRecoveryAvailable(requestRef);
}

export function humanRequestRecoveryCollectionError(): string | null {
  for (const record of humanRequestRecoveryRecords.values()) {
    if (record.status === "failed" && record.requestRef === undefined) return record.error.code;
  }
  return null;
}

function assertHumanRequestRecoveryAvailable(requestRef?: string | null): void {
  if (requestRef === null) return;
  for (const record of humanRequestRecoveryRecords.values()) {
    if (record.status === "failed" && (requestRef === undefined || record.requestRef === requestRef)) {
      throw record.error;
    }
  }
}

function isHumanRequestRecoveryRecordError(error: unknown): error is ProductError {
  return error instanceof ProductError && [
    "human_request_recovery_manifest_invalid", "human_request_response_recovery_invalid",
    "human_request_recovery_sealing_key_missing", "human_request_recovery_manifest_conflict",
    "human_request_recovery_binding_invalid", "human_request_recovery_seal_invalid",
    "human_request_recovery_body_invalid", "human_request_asset_response_body_invalid",
    "asset_intake_recovery_invalid", "asset_intake_recovery_body_invalid",
  ].includes(error.code);
}

function humanRequestRecoveryLegacyIdentity(serialized: string): string | undefined {
  try {
    const parsed = JSON.parse(serialized) as { schema?: unknown; request_ref?: unknown };
    return ["meta-research/human-request-response/v1", "meta-research/human-request-asset-response/v1",
      "meta-research/human-request-asset-intake/v1", "meta-research/human-request-accepted-asset/v1"].includes(String(parsed.schema))
      && typeof parsed.request_ref === "string" && parsed.request_ref.length > 0
      ? parsed.request_ref : undefined;
  } catch { return undefined; }
}

function assertScopedAssetIntakeRecoveryAvailable(context?: ScopedAssetIntakeContext, operationRef?: string): void {
  for (const record of humanRequestRecoveryRecords.values()) {
    if (record.status !== "failed" || !record.requestRef) continue;
    if (context && !record.requestRef.startsWith(`${context.kind}:${encodeURIComponent(context.ref)}:`)) continue;
    if (operationRef && !record.requestRef.endsWith(`:${operationRef}`)) continue;
    throw record.error;
  }
}

function humanRequestRecoveryIdentityFromKey(key: string): string | undefined {
  const match = /^meta-research\/human-request-recovery\/v2:[^:]+:(.+)$/.exec(key);
  if (!match) return undefined;
  try { return decodeURIComponent(match[1]); } catch { return undefined; }
}

async function hydratePendingHumanRequestRecoveryOnce(): Promise<void> {
  const legacyManifests = await readHumanRequestRecoveryManifests();
  const validatedManifests = new Map<string, HumanRequestRecoveryRecord>();
  for (const [key, serialized] of legacyManifests) {
    let descriptor: HumanRequestRecoveryManifestDescriptor | undefined;
    try {
      descriptor = describeHumanRequestRecoveryManifest(serialized);
      if (!descriptor.sealed) continue;
      if (descriptor.kind === "response") {
        const response = parsePendingHumanRequestResponse(serialized)!;
        await unsealHumanRequestResponseBody(response.sealed_response, humanRequestResponseDeliveryBindingJson(response));
      } else if (descriptor.kind === "scoped-asset-intake") {
        await unsealScopedAssetIntakeOperation(parsePendingScopedAssetIntakeOperation(serialized)!);
      }
      validatedManifests.set(key, { status: "ready", serialized, descriptor });
    } catch (error) {
      if (!isHumanRequestRecoveryRecordError(error)) throw error;
      validatedManifests.set(key, { status: "failed", serialized,
        requestRef: humanRequestRecoveryIdentityFromKey(key) ?? descriptor?.requestRef, error });
    }
  }
  const failedLegacy = new Map<string, HumanRequestRecoveryRecord>();
  for (const { legacySlot } of humanRequestRecoveryManifestKinds) {
    for (const location of ["idb", "session"] as const) {
      const serialized = location === "idb"
        ? legacyManifests.get(legacySlot) : readSessionValue(legacySlot);
      if (!serialized) continue;
      let descriptor: HumanRequestRecoveryManifestDescriptor | undefined;
      try {
        descriptor = describeHumanRequestRecoveryManifest(serialized);
        if (descriptor.kind === "response") {
          const response = parsePendingHumanRequestResponse(serialized)!;
          await unsealHumanRequestResponseBody(
            response.sealed_response, humanRequestResponseDeliveryBindingJson(response),
          );
        }
        await migrateLegacyHumanRequestRecoveryManifest(
          legacySlot,
          humanRequestRecoveryManifestKey(descriptor.kind, descriptor.requestRef),
          serialized, location === "idb", descriptor.sealed,
        );
        if (readSessionValue(legacySlot) === serialized) removeSessionValue(legacySlot);
      } catch (error) {
        if (!isHumanRequestRecoveryRecordError(error)) throw error;
        failedLegacy.set(`${location}:${legacySlot}`, {
          status: "failed", serialized, requestRef: descriptor?.requestRef ?? humanRequestRecoveryLegacyIdentity(serialized), error,
        });
      }
    }
  }

  const records = await reconcileHumanRequestRecoveryDatabase(failedLegacy.size > 0, validatedManifests);
  for (const [key, record] of records) {
    if (record.status !== "ready" || !record.descriptor.sealed) continue;
    const validated = validatedManifests.get(key);
    if (validated?.serialized === record.serialized) {
      records.set(key, validated);
      continue;
    }
    try {
      if (record.descriptor.kind === "response") {
        const response = parsePendingHumanRequestResponse(record.serialized)!;
        await unsealHumanRequestResponseBody(response.sealed_response, humanRequestResponseDeliveryBindingJson(response));
      } else if (record.descriptor.kind === "scoped-asset-intake") {
        await unsealScopedAssetIntakeOperation(parsePendingScopedAssetIntakeOperation(record.serialized)!);
      }
    } catch (error) {
      if (!isHumanRequestRecoveryRecordError(error)) throw error;
      records.set(key, { status: "failed", serialized: record.serialized, requestRef: record.descriptor.requestRef, error });
    }
  }
  failedLegacy.forEach((record, key) => records.set(key, record));
  const blockedRequests = new Set(Array.from(records.values()).flatMap(record =>
    record.status === "failed" && record.requestRef ? [record.requestRef] : []));
  humanRequestRecoveryManifestCache.clear();
  records.forEach(record => {
    if (record.status !== "ready" || blockedRequests.has(record.descriptor.requestRef)) return;
    humanRequestRecoveryManifestCache.set(
      humanRequestRecoveryManifestKey(record.descriptor.kind, record.descriptor.requestRef), record.serialized,
    );
    if (record.descriptor.pendingWrite) {
      seedPendingWrite(record.descriptor.pendingWrite.slot, record.descriptor.pendingWrite.key);
    }
  });
  humanRequestRecoveryRecords = records;
}

function seedPendingWrite(slot: string, key: string): void {
  inMemoryPendingWrites.set(slot, key);
  writeSessionValue(slot, key);
}

type HumanRequestRecoveryManifestDescriptor = {
  kind: HumanRequestRecoveryManifestKind;
  requestRef: string;
  sealed?: SealedRecoveryPayload;
  pendingWrite?: { slot: string; key: string };
};

function describeHumanRequestRecoveryManifest(
  serialized: string,
): HumanRequestRecoveryManifestDescriptor {
  let schema: unknown;
  try {
    schema = (JSON.parse(serialized) as { schema?: unknown }).schema;
  } catch {
    throw new ProductError("human_request_recovery_manifest_invalid");
  }
  if (schema === "meta-research/human-request-response/v1") {
    const response = parsePendingHumanRequestResponse(serialized);
    if (!response) throw new ProductError("human_request_response_recovery_invalid");
    return {
      kind: "response",
      requestRef: response.request_ref,
      sealed: response.sealed_response,
      pendingWrite: {
        slot: response.response_write_slot,
        key: response.response_idempotency_key,
      },
    };
  }
  const legacyKinds: Record<string, HumanRequestRecoveryManifestKind> = {
    "meta-research/human-request-asset-response/v1": "asset-response",
    "meta-research/human-request-asset-intake/v1": "asset-intake",
    "meta-research/human-request-accepted-asset/v1": "accepted-asset",
  };
  const legacyKind = typeof schema === "string" ? legacyKinds[schema] : undefined;
  if (legacyKind) {
    const legacy = JSON.parse(serialized) as Record<string, unknown>;
    if (typeof legacy.request_ref !== "string" || !legacy.request_ref) {
      throw new ProductError("human_request_recovery_manifest_invalid");
    }
    return { kind: legacyKind, requestRef: legacy.request_ref };
  }
  if (schema === "meta-research/scoped-asset-intake/v1") {
    const operation = parsePendingScopedAssetIntakeOperation(serialized);
    if (!operation) throw new ProductError("asset_intake_recovery_invalid");
    return {
      kind: "scoped-asset-intake",
      requestRef: scopedAssetIntakeOperationIdentity(
        operation.context,
        operation.operation_ref,
      ),
      sealed: operation.sealed_operation,
      pendingWrite: {
        slot: operation.asset_write_slot,
        key: operation.asset_idempotency_key,
      },
    };
  }
  if (schema === "meta-research/scoped-asset-intake-job/v1") {
    const job = parsePendingScopedAssetIntakeJob(serialized);
    if (!job) throw new ProductError("asset_intake_recovery_invalid");
    return {
      kind: "scoped-asset-intake",
      requestRef: scopedAssetIntakeOperationIdentity(
        job.context,
        job.operation_ref,
      ),
    };
  }
  throw new ProductError("human_request_recovery_manifest_invalid");
}

async function storeHumanRequestRecoveryRecord(
  kind: HumanRequestRecoveryManifestKind,
  requestRef: string,
  serialized: string,
  prepared?: PreparedHumanRequestRecoveryPayload,
): Promise<void> {
  assertHumanRequestRecoveryAvailable(requestRef);
  const manifestKey = humanRequestRecoveryManifestKey(kind, requestRef);
  const database = await openHumanRequestRecoveryDatabase();
  let conflict = false;
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction(
        [
          humanRequestRecoveryKeyStore,
          humanRequestRecoveryCiphertextStore,
          humanRequestRecoveryManifestStore,
        ],
        "readwrite",
      );
      const manifestStore = transaction.objectStore(humanRequestRecoveryManifestStore);
      const existingRequest = manifestStore.get(manifestKey);
      existingRequest.onsuccess = () => {
        const existing = existingRequest.result;
        if (existing !== undefined && existing !== serialized) {
          conflict = true;
          transaction.abort();
          return;
        }
        if (existing === serialized) return;
        if (prepared) {
          transaction.objectStore(humanRequestRecoveryKeyStore)
            .put(prepared.key, prepared.sealed.key_ref);
          transaction.objectStore(humanRequestRecoveryCiphertextStore)
            .put(prepared.ciphertext, prepared.sealed.ciphertext_ref);
        }
        manifestStore.put(serialized, manifestKey);
      };
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(conflict
        ? "human_request_recovery_manifest_conflict"
        : "human_request_recovery_manifest_store_unavailable"));
    });
  } finally {
    database.close();
  }
  humanRequestRecoveryManifestCache.set(manifestKey, serialized);
}

async function replaceHumanRequestRecoveryRecord(
  kind: HumanRequestRecoveryManifestKind,
  requestRef: string,
  expectedSerialized: string,
  replacementSerialized: string,
  sealed: SealedRecoveryPayload,
): Promise<void> {
  assertHumanRequestRecoveryAvailable(requestRef);
  const manifestKey = humanRequestRecoveryManifestKey(kind, requestRef);
  const database = await openHumanRequestRecoveryDatabase();
  let conflict = false;
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction(
        [
          humanRequestRecoveryKeyStore,
          humanRequestRecoveryCiphertextStore,
          humanRequestRecoveryManifestStore,
        ],
        "readwrite",
      );
      const manifestStore = transaction.objectStore(humanRequestRecoveryManifestStore);
      const currentRequest = manifestStore.get(manifestKey);
      currentRequest.onsuccess = () => {
        const current = currentRequest.result;
        if (current !== expectedSerialized && current !== replacementSerialized) {
          conflict = true;
          transaction.abort();
          return;
        }
        if (current !== replacementSerialized) {
          manifestStore.put(replacementSerialized, manifestKey);
        }
        // Once the server has acknowledged a real job, replaying raw bytes is
        // no longer required. Delete them in the same transaction that installs
        // the durable, context-bound job descriptor.
        deleteUnreferencedHumanRequestRecoveryPayload(transaction, sealed);
      };
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(conflict
        ? "human_request_recovery_manifest_conflict"
        : "human_request_recovery_manifest_store_unavailable"));
    });
  } finally {
    database.close();
  }
  humanRequestRecoveryManifestCache.set(manifestKey, replacementSerialized);
}

async function deleteHumanRequestRecoveryRecord(
  kind: HumanRequestRecoveryManifestKind,
  requestRef: string,
  expectedSerialized: string,
  sealed?: SealedRecoveryPayload,
): Promise<void> {
  assertHumanRequestRecoveryAvailable(requestRef);
  const manifestKey = humanRequestRecoveryManifestKey(kind, requestRef);
  const database = await openHumanRequestRecoveryDatabase();
  let conflict = false;
  let deleted = false;
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction(
        [
          humanRequestRecoveryKeyStore,
          humanRequestRecoveryCiphertextStore,
          humanRequestRecoveryManifestStore,
        ],
        "readwrite",
      );
      const manifestStore = transaction.objectStore(humanRequestRecoveryManifestStore);
      const currentRequest = manifestStore.get(manifestKey);
      currentRequest.onsuccess = () => {
        const current = currentRequest.result;
        if (current === undefined) return;
        if (current !== expectedSerialized) {
          conflict = true;
          transaction.abort();
          return;
        }
        manifestStore.delete(manifestKey);
        if (sealed) deleteUnreferencedHumanRequestRecoveryPayload(transaction, sealed);
        deleted = true;
      };
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(conflict
        ? "human_request_recovery_manifest_conflict"
        : "human_request_recovery_manifest_store_unavailable"));
    });
  } finally {
    database.close();
  }
  if (deleted || humanRequestRecoveryManifestCache.get(manifestKey) === expectedSerialized) {
    humanRequestRecoveryManifestCache.delete(manifestKey);
  }
}

function deleteUnreferencedHumanRequestRecoveryPayload(
  transaction: IDBTransaction,
  sealed: SealedRecoveryPayload,
): void {
  const remaining = transaction.objectStore(humanRequestRecoveryManifestStore).getAll();
  remaining.onsuccess = () => {
    let keepKey = false;
    let keepCiphertext = false;
    const originals: unknown[] = [...remaining.result];
    for (const { legacySlot } of humanRequestRecoveryManifestKinds) {
      const original = readSessionValue(legacySlot);
      if (original !== null) originals.push(original);
    }
    for (const original of originals) {
      try {
        if (typeof original !== "string") throw new ProductError("human_request_recovery_manifest_invalid");
        const descriptor = describeHumanRequestRecoveryManifest(original);
        if (descriptor.kind !== "response" && descriptor.kind !== "scoped-asset-intake") {
          keepKey = keepCiphertext = true;
          break;
        }
        if (descriptor.sealed?.key_ref === sealed.key_ref) keepKey = true;
        if (descriptor.sealed?.ciphertext_ref === sealed.ciphertext_ref) keepCiphertext = true;
      } catch (error) {
        if (!isHumanRequestRecoveryRecordError(error)) throw error;
        keepKey = keepCiphertext = true;
        break;
      }
    }
    if (!keepKey) transaction.objectStore(humanRequestRecoveryKeyStore).delete(sealed.key_ref);
    if (!keepCiphertext) transaction.objectStore(humanRequestRecoveryCiphertextStore).delete(sealed.ciphertext_ref);
  };
}

async function readHumanRequestRecoveryManifests(): Promise<Map<string, string>> {
  const database = await openHumanRequestRecoveryDatabase();
  try {
    return await new Promise<Map<string, string>>((resolve, reject) => {
      const transaction = database.transaction(
        humanRequestRecoveryManifestStore,
        "readonly",
      );
      const store = transaction.objectStore(humanRequestRecoveryManifestStore);
      const keysRequest = store.getAllKeys();
      const valuesRequest = store.getAll();
      transaction.oncomplete = () => {
        const keys = keysRequest.result;
        const values = valuesRequest.result;
        const entries = keys.flatMap((key, index) => (
          typeof key === "string" && typeof values[index] === "string"
            ? [[key, values[index]] as const]
            : []
        ));
        resolve(new Map(entries));
      };
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
    });
  } finally {
    database.close();
  }
}

async function migrateLegacyHumanRequestRecoveryManifest(
  legacyKey: string,
  manifestKey: string,
  serialized: string,
  deleteLegacy: boolean,
  sealed?: SealedRecoveryPayload,
): Promise<void> {
  const database = await openHumanRequestRecoveryDatabase();
  let conflict = false;
  let missingPayload = false;
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction(
        [humanRequestRecoveryManifestStore, humanRequestRecoveryKeyStore,
          humanRequestRecoveryCiphertextStore],
        "readwrite",
      );
      const store = transaction.objectStore(humanRequestRecoveryManifestStore);
      const currentRequest = store.get(manifestKey);
      const legacyRequest = store.get(legacyKey);
      const keyRequest = sealed
        ? transaction.objectStore(humanRequestRecoveryKeyStore).get(sealed.key_ref) : null;
      const ciphertextRequest = sealed
        ? transaction.objectStore(humanRequestRecoveryCiphertextStore).get(sealed.ciphertext_ref) : null;
      let reads = 0;
      const inspect = () => {
        if (++reads !== (sealed ? 4 : 2)) return;
        // Another tab may already have imported and delivered this original.
        if (deleteLegacy && legacyRequest.result === undefined) return;
        if (deleteLegacy && legacyRequest.result !== serialized) {
          conflict = true;
          transaction.abort();
          return;
        }
        if (currentRequest.result !== undefined && currentRequest.result !== serialized) {
          conflict = true;
          transaction.abort();
          return;
        }
        if (sealed && (!keyRequest!.result || !ciphertextRequest!.result)) {
          missingPayload = true;
          transaction.abort();
          return;
        }
        if (currentRequest.result === undefined) store.put(serialized, manifestKey);
        if (deleteLegacy) store.delete(legacyKey);
      };
      currentRequest.onsuccess = inspect;
      legacyRequest.onsuccess = inspect;
      if (keyRequest) keyRequest.onsuccess = inspect;
      if (ciphertextRequest) ciphertextRequest.onsuccess = inspect;
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(conflict
        ? "human_request_recovery_manifest_conflict"
        : missingPayload ? "human_request_recovery_sealing_key_missing"
        : "human_request_recovery_manifest_store_unavailable"));
    });
  } finally {
    database.close();
  }
}

async function reconcileHumanRequestRecoveryDatabase(
  skipCleanup: boolean,
  validatedManifests: Map<string, HumanRequestRecoveryRecord>,
): Promise<Map<string, HumanRequestRecoveryRecord>> {
  const database = await openHumanRequestRecoveryDatabase();
  let validManifests = new Map<string, HumanRequestRecoveryRecord>();
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = database.transaction(
        [
          humanRequestRecoveryKeyStore,
          humanRequestRecoveryCiphertextStore,
          humanRequestRecoveryManifestStore,
        ],
        "readwrite",
      );
      const keyStore = transaction.objectStore(humanRequestRecoveryKeyStore);
      const ciphertextStore = transaction.objectStore(humanRequestRecoveryCiphertextStore);
      const manifestStore = transaction.objectStore(humanRequestRecoveryManifestStore);
      const manifestKeysRequest = manifestStore.getAllKeys();
      const manifestValuesRequest = manifestStore.getAll();
      const keyRefsRequest = keyStore.getAllKeys();
      const ciphertextRefsRequest = ciphertextStore.getAllKeys();
      let completedReads = 0;
      const inspect = () => {
        completedReads += 1;
        if (completedReads !== 4) return;
        const existingKeyRefs = new Set(
          keyRefsRequest.result.filter((key): key is string => typeof key === "string"),
        );
        const existingCiphertextRefs = new Set(
          ciphertextRefsRequest.result.filter(
            (key): key is string => typeof key === "string",
          ),
        );
        const referencedKeyRefs = new Set<string>();
        const referencedCiphertextRefs = new Set<string>();
        const next = new Map<string, HumanRequestRecoveryRecord>();
        manifestKeysRequest.result.forEach((key, index) => {
          const serialized = manifestValuesRequest.result[index];
          if (typeof key !== "string" || typeof serialized !== "string") {
            skipCleanup = true;
            next.set(String(key), { status: "failed", serialized,
              requestRef: typeof key === "string" ? humanRequestRecoveryIdentityFromKey(key) : undefined,
              error: new ProductError("human_request_recovery_manifest_invalid") });
            return;
          }
          try {
            const descriptor = describeHumanRequestRecoveryManifest(serialized);
            const exactKey = humanRequestRecoveryManifestKey(
              descriptor.kind,
              descriptor.requestRef,
            );
            const payloadPresent = !descriptor.sealed
              || (existingKeyRefs.has(descriptor.sealed.key_ref)
                && existingCiphertextRefs.has(descriptor.sealed.ciphertext_ref));
            if (key !== exactKey || !payloadPresent) {
              throw new ProductError(payloadPresent
                ? "human_request_recovery_manifest_invalid"
                : "human_request_recovery_sealing_key_missing");
            }
            if (descriptor.sealed) {
              const validated = validatedManifests.get(key);
              if (validated?.status !== "ready" || validated.serialized !== serialized) skipCleanup = true;
            } else if (descriptor.kind !== "scoped-asset-intake") skipCleanup = true;
            next.set(key, { status: "ready", serialized, descriptor });
            if (descriptor.sealed) {
              referencedKeyRefs.add(descriptor.sealed.key_ref);
              referencedCiphertextRefs.add(descriptor.sealed.ciphertext_ref);
            }
          } catch (error) {
            if (!isHumanRequestRecoveryRecordError(error)) throw error;
            skipCleanup = true;
            next.set(key, { status: "failed", serialized,
              requestRef: humanRequestRecoveryIdentityFromKey(key), error });
          }
        });
        if (!skipCleanup) existingKeyRefs.forEach((key) => {
          if (!referencedKeyRefs.has(key)) keyStore.delete(key);
        });
        if (!skipCleanup) existingCiphertextRefs.forEach((key) => {
          if (!referencedCiphertextRefs.has(key)) ciphertextStore.delete(key);
        });
        validManifests = next;
      };
      manifestKeysRequest.onsuccess = inspect;
      manifestValuesRequest.onsuccess = inspect;
      keyRefsRequest.onsuccess = inspect;
      ciphertextRefsRequest.onsuccess = inspect;
      transaction.oncomplete = () => resolve();
      transaction.onerror = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
      transaction.onabort = () => reject(new ProductError(
        "human_request_recovery_manifest_store_unavailable",
      ));
    });
  } finally {
    database.close();
  }
  return validManifests;
}

function readSessionValue(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeSessionValue(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // The in-memory copy still protects retries within this page lifecycle.
  }
}

function removeSessionValue(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // No persistent copy was available to clear.
  }
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  const value = document.cookie
    .split(";")
    .map((item) => item.trim())
    .find((item) => item.startsWith(prefix));
  if (!value) return null;
  const raw = value.slice(prefix.length);
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export function followProjection(
  afterRevision: number,
  onRevision: (revision: number) => void,
  onSnapshotRequired: () => void,
  onConnection: (connected: boolean) => void,
  latestSnapshotRevision?: () => number | null,
  onTargetRootObservationsAvailable?: (
    pointer: TargetRootObservationPointer,
  ) => void,
  onResearchActivity?: (activity: {
    event_type: string;
    revision: number;
    observed_at: number;
  }) => void,
): () => void {
  const eventTypes = [
    "system.ready",
    "human_collaboration.quest_draft_created",
    "human_collaboration.quest_draft_revised",
    "human_collaboration.host_compute_observed",
    "human_collaboration.question_proposal_generation_queued",
    "human_collaboration.question_proposal_generation_failed",
    "human_collaboration.question_proposal_recorded",
    "human_collaboration.intent_message_queued",
    "human_collaboration.intent_reply_failed",
    "human_collaboration.intent_reply_recorded",
    "human_collaboration.confirmation_preview_recorded",
    "human_collaboration.quest_bundle_confirmed",
    "human_collaboration.bundle_confirmation_not_accepted",
    "human_collaboration.quest_initialization_cancelled",
    "human_collaboration.quest_initialization_completed",
    "human_collaboration.quest_dispatch_rejected",
    "human_collaboration.quest_dispatch_recovery_started",
    "human_collaboration.manual_question_creation_opened",
    "human_collaboration.manual_creation_seed_confirmed",
    "human_collaboration.manual_deepfetch_requested",
    "human_collaboration.manual_deepfetch_retried",
    "human_collaboration.manual_deepfetch_completed",
    "human_collaboration.manual_deepfetch_failed",
    "human_collaboration.manual_deepfetch_waived",
    "human_collaboration.manual_drafting_turn_completed",
    "human_collaboration.manual_question_proposal_submitted",
    "human_collaboration.manual_question_proposal_confirmed",
    "human_collaboration.manual_question_content_observed",
    "human_collaboration.manual_question_recovery_pending",
    "human_collaboration.manual_question_creation_completed",
    "human_collaboration.manual_question_creation_cancelled",
    "human_collaboration.companion_session_created",
    "human_collaboration.companion_session_updated",
    "human_collaboration.companion_writing_snapshot_refreshed",
    "human_collaboration.companion_side_cleared",
    "human_collaboration.companion_side_forked",
    "human_collaboration.companion_message_queued",
    "human_collaboration.companion_reply_recorded",
    "human_collaboration.companion_reply_failed",
    "human_collaboration.soft_constraint_recorded",
    "human_collaboration.guidance_submitted",
    "human_collaboration.guidance_prepared",
    "human_collaboration.guidance_read",
    "human_collaboration.guidance_treated",
    "human_collaboration.work_materials_submitted",
    "human_collaboration.work_material_read",
    "human_collaboration.work_material_treated",
    "human_collaboration.soft_constraint_withdrawn",
    "human_collaboration.agent_proposal_recorded",
    "human_collaboration.command_draft_created",
    "human_collaboration.command_draft_revised",
    "human_collaboration.command_preview_recorded",
    "human_collaboration.command_confirmed",
    "human_collaboration.capability_authorization_recorded",
    "human_collaboration.human_request_responded",
    "human_collaboration.human_request_response_recorded",
    "research_graph.human_request_opened",
    "research_graph.human_request_revised",
    "research_graph.human_request_evaluated",
    "research_graph.human_request_resume_validated",
    "research_graph.human_request_resume_consumed",
    "research_memory.human_request_opened",
    "research_memory.human_request_revised",
    "research_memory.human_request_evaluated",
    "research_memory.human_request_resume_validated",
    "research_memory.human_request_resume_consumed",
    "agent_runtime.human_request_opened",
    "agent_runtime.human_request_revised",
    "agent_runtime.human_request_evaluated",
    "agent_runtime.human_request_resume_validated",
    "agent_runtime.human_request_resume_consumed",
    "advancement_engine.human_request_opened",
    "advancement_engine.human_request_revised",
    "advancement_engine.human_request_evaluated",
    "advancement_engine.human_request_resume_validated",
    "advancement_engine.human_request_resume_consumed",
    "research_graph.quest_accepted",
    "research_memory.question_content_accepted",
    "research_graph.root_question_accepted",
    "advancement_engine.initial_cycle_activated",
    "advancement_engine.stage_run_requested",
    "agent_runtime.stage_run_admitted",
    "agent_runtime.attempt_executed",
    "agent_runtime.attempt_rejected",
    "agent_runtime.stage_run_completed",
    "research_memory.idea_outcome_content_accepted",
    "research_graph.idea_outcome_accepted",
    "research_graph.idea_outcome_rejected",
    "advancement_engine.stage_committed",
    "research_memory.asset_intake_queued",
    "research_memory.asset_accepted",
    "research_memory.asset_intake_failed",
    "research_memory.asset_custody_handed_off",
    "research_memory.asset_hold_placed",
    "research_memory.asset_hold_released",
    "research_memory.release_eligibility_assessed",
    "research_graph.asset_role_accepted",
  ];
  let cursor = afterRevision;
  let stream: EventSource | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let reloadTimer: ReturnType<typeof setTimeout> | null = null;
  let reconnectAttempt = 0;
  let stopped = false;

  const acceptCursor = (event: Event) => {
    const revision = Number((event as MessageEvent).lastEventId);
    if (!Number.isSafeInteger(revision) || revision <= cursor) return false;
    cursor = revision;
    return true;
  };

  const scheduleSnapshotReload = () => {
    if (reloadTimer !== null) return;
    reloadTimer = setTimeout(() => {
      reloadTimer = null;
      if (!stopped) onRevision(cursor);
    }, 50);
  };

  const connect = () => {
    if (stopped) return;
    const latestRevision = latestSnapshotRevision?.();
    if (
      latestRevision !== null
      && latestRevision !== undefined
      && Number.isSafeInteger(latestRevision)
      && latestRevision > cursor
    ) {
      cursor = latestRevision;
    }
    const next = new EventSource(`/api/v1/events?after=${cursor}`);
    stream = next;
    next.onopen = () => {
      if (stopped || stream !== next) return;
      reconnectAttempt = 0;
      onConnection(true);
    };
    next.onerror = () => {
      if (stopped || stream !== next) return;
      onConnection(false);
      next.close();
      stream = null;
      const delay = Math.min(250 * 2 ** reconnectAttempt, 4_000);
      reconnectAttempt += 1;
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delay);
    };
    const update = (event: Event) => {
      if (stopped || stream !== next) return;
      if (!acceptCursor(event)) return;
      let observationsOnly = false;
      if (event.type === "projection.updated") {
        try {
          const payload = JSON.parse((event as MessageEvent<string>).data) as {
            event_type?: unknown;
          };
          if (typeof payload.event_type === "string" && payload.event_type) {
            onResearchActivity?.({
              event_type: payload.event_type,
              revision: cursor,
              observed_at: Date.now(),
            });
            observationsOnly = payload.event_type
              === "agent_runtime.target_root_observations_available";
          }
        } catch {
          // Activity copy is advisory. Snapshot reload remains authoritative.
        }
      }
      if (!observationsOnly) scheduleSnapshotReload();
    };
    next.addEventListener(
      "agent_runtime.target_root_observations_available",
      (event) => {
        if (stopped || stream !== next || !onTargetRootObservationsAvailable) return;
        try {
          const payload = JSON.parse((event as MessageEvent<string>).data) as
            Partial<TargetRootObservationPointer>;
          if (
            typeof payload.target_ref !== "string"
            || !payload.target_ref
            || typeof payload.target_run_ref !== "string"
            || !payload.target_run_ref
            || typeof payload.stream_ref !== "string"
            || !payload.stream_ref
            || typeof payload.head_cursor !== "string"
            || !payload.head_cursor
          ) return;
          onTargetRootObservationsAvailable(
            payload as TargetRootObservationPointer,
          );
        } catch {
          // A malformed advisory pointer cannot alter the monotonic Projection.
        }
      },
    );
    next.addEventListener("projection.updated", update);
    for (const eventType of eventTypes) next.addEventListener(eventType, update);
    next.addEventListener("snapshot.required", (event) => {
      if (stopped || stream !== next) return;
      acceptCursor(event);
      if (reloadTimer !== null) {
        clearTimeout(reloadTimer);
        reloadTimer = null;
      }
      onRevision(cursor);
      onSnapshotRequired();
    });
  };

  connect();
  return () => {
    stopped = true;
    if (reconnectTimer !== null) clearTimeout(reconnectTimer);
    if (reloadTimer !== null) clearTimeout(reloadTimer);
    stream?.close();
  };
}

export type OutputLanguage = "zh" | "en";
export type ResearchLibraryEntry = "questions" | "baselines" | "datasets" | "literature" | "human" | "environments";
export type ResearchContentReaderFields = {
  operation_id?: string;
  source_ref?: string;
  version_ref?: string | null;
  entry_path?: string;
  selection_path?: string | null;
  ref?: string;
  operation?: string;
  question_ref?: string;
  basis_ref?: string;
  expected_basis_hash?: string;
  constraint_ref?: string;
  treatment_ref?: string;
  request_ref?: string;
  response_ref?: string;
};
export type ResearchContentReader =
  | { operation_id: string; arguments: Record<string, unknown> }
  | ResearchContentReaderFields;
export function readResearchRef(reader?: ResearchContentReader | null): ResearchContentReaderFields {
  if (!reader || typeof reader !== "object") return {};
  if ("arguments" in reader && reader.arguments && typeof reader.arguments === "object") {
    const args = reader.arguments as ResearchContentReaderFields;
    return {
      ...args,
      operation_id: typeof reader.operation_id === "string" ? reader.operation_id : args.operation_id,
    };
  }
  return reader as ResearchContentReaderFields;
}
export function withReaderEntryPath(reader: ResearchContentReader, entryPath: string): ResearchContentReader {
  if ("arguments" in reader && reader.arguments && typeof reader.arguments === "object") {
    return {
      operation_id: reader.operation_id,
      arguments: { ...reader.arguments, entry_path: entryPath },
    };
  }
  return { ...reader, entry_path: entryPath };
}
export function researchContentDownloadUrl(questRef: string, reader: ResearchContentReader, entryPath?: string): string {
  const resolved = readResearchRef(reader);
  const parameters = new URLSearchParams({
    quest_ref: questRef,
    source_ref: resolved.source_ref ?? "",
  });
  if (resolved.version_ref) parameters.set("version_ref", resolved.version_ref);
  if (resolved.selection_path) parameters.set("selection_path", resolved.selection_path);
  const effectiveEntryPath = entryPath ?? resolved.entry_path;
  if (effectiveEntryPath) parameters.set("entry_path", effectiveEntryPath);
  return `/api/v1/research-content/download?${parameters}`;
}
export type ResearchLibraryItem = Record<string, unknown> & {
  ref?: string; label?: string; title?: string; name?: string; summary?: string; status?: string;
  summary_source?: string;
  source_count?: number; derived_count?: number; reference_count?: number;
  paper_id?: string; section?: string; counts?: Record<string, number>;
  request_ref?: string; response_count?: number;
  reader?: ResearchContentReader | null;
  history_reader?: ResearchContentReader | null;
  creation_basis_reader?: ResearchContentReader | null;
};
export type ResearchLibraryPage = { items: ResearchLibraryItem[]; total?: number; offset?: number; limit?: number; next_offset: number | null; query_revision?: string; total_count?: number; section?: string; counts?: Record<string, number>; source_count?: number; sources?: ResearchLibraryItem[]; request_next_cursor?: string | null; guidance_next_offset?: number | null; guidance_query_revision?: string; creation_basis_reader?: ResearchContentReader | null; work_materials?: WorkMaterialReference[] };
export type ResearchContentPage = {
  kind?: string;
  entry_path?: string | null;
  items?: unknown[];
  total?: number;
  subtree_bytes?: number | null;
  custody?: string | null;
  access_path_omitted_reason?: string | null;
  text?: string | null; content?: unknown; next_offset: number | null; status?: string;
  complete?: boolean; media_type?: string; total_bytes?: number; access_path?: string | null; hint?: string;
  [key: string]: unknown;
};
async function readResearchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  const timer = window.setTimeout(abort, 15_000);
  try {
    const response = await fetch(path, { credentials: "same-origin", headers: { Accept: "application/json" }, signal: controller.signal });
    if (!response.ok) throw new ProductError((await response.json().catch(() => null))?.detail?.code ?? `request_failed:${response.status}`);
    return await response.json() as T;
  } finally {
    window.clearTimeout(timer); signal?.removeEventListener("abort", abort);
  }
}
export type UserPreferences = {
  output_language: OutputLanguage;
  codex_fast_mode?: boolean;
};
export const fetchPreferences = (signal?: AbortSignal) =>
  readResearchJson<UserPreferences>("/api/v1/preferences", signal);
export const savePreferences = (preferences: { output_language?: OutputLanguage; codex_fast_mode?: boolean }) =>
  writeJson<UserPreferences>("/api/v1/preferences", "PUT", preferences);
export const fetchOutputLanguage = fetchPreferences;
export const saveOutputLanguage = (output_language: OutputLanguage) => savePreferences({ output_language });
export function fetchResearchLibrary(entry: ResearchLibraryEntry, questRef: string, query: string, offset: number, signal?: AbortSignal, scope: Record<string, string> = {}) {
  if (scope.formal_ref) {
    const parameters = new URLSearchParams({ quest_ref: questRef, ref: scope.formal_ref, offset: String(offset), limit: "20" });
    return readResearchJson<ResearchLibraryPage>(`/api/v1/research-formal?${parameters}`, signal);
  }
  const parameters = new URLSearchParams({ quest_ref: questRef, query, offset: String(offset), limit: "20", ...scope });
  return readResearchJson<ResearchLibraryPage>(`/api/v1/research-library/${entry}?${parameters}`, signal);
}
export function fetchResearchContent(questRef: string, reader: ResearchContentReader, offset: number, signal?: AbortSignal) {
  const resolved = readResearchRef(reader);
  if (!resolved.source_ref) throw new ProductError("research_content_reference_invalid");
  const parameters = new URLSearchParams({ quest_ref: questRef, source_ref: resolved.source_ref, offset: String(offset), limit: "16384" });
  if (resolved.version_ref) parameters.set("version_ref", resolved.version_ref);
  if (resolved.entry_path) parameters.set("entry_path", resolved.entry_path);
  if ("selection_path" in resolved && resolved.selection_path !== undefined) {
    parameters.set("selection_path", resolved.selection_path ?? "");
  }
  return readResearchJson<ResearchContentPage>(`/api/v1/research-content?${parameters}`, signal);
}

export type ExternalMcpConnection = {
  transport: "stdio"; command: string; arguments: string[]; environment: Record<string, string>; working_directory?: string;
} | { transport: "streamable_http"; url: string; headers: Record<string, string> };
export type ExternalMcpService = {
  service_id: string; name: string; connection: ExternalMcpConnection;
  allowed_root_kinds: string[]; research_instructions: string;
};
export type ExternalMcpConfiguration = { revision: string; services: ExternalMcpService[]; root_kinds: string[] };
export type ExternalMcpConnectionTest = {
  status: "ready" | "failed"; server_name?: string; tool_count?: number; reason_code?: string;
};
export const fetchExternalMcp = (signal?: AbortSignal) =>
  readResearchJson<ExternalMcpConfiguration>("/api/v1/external-mcp", signal);
export const saveExternalMcp = (services: ExternalMcpService[], expected_revision: string) =>
  writeJson<ExternalMcpConfiguration>("/api/v1/external-mcp", "PUT", { services, expected_revision });
export const testExternalMcpConnection = (connection: ExternalMcpConnection, serviceId?: string) =>
  writeJson<ExternalMcpConnectionTest>(
    "/api/v1/external-mcp/test-connection",
    "POST",
    serviceId ? { connection, service_id: serviceId } : { connection },
  );

export type SearchSourceCredential = { mode: "keep" | "clear" } | { mode: "replace"; value: string };
export type SearchSourceApiContract = {
  endpoint: string; method: "GET"; query_parameter: string; limit_parameter?: string;
  fixed_parameters?: Record<string, string>;
  auth: { kind: "none" | "bearer" } | { kind: "header" | "query"; name: string };
  items_path: string[];
  fields: { title: string[]; url: string[]; doi?: string[]; arxiv?: string[]; version?: string[]; abstract?: string[] };
  result_kind: "paper_metadata" | "abstract" | "web_lead";
};
type SearchSourceCommon = { name: string; instructions: string };
export type SearchSourceSafeForm = SearchSourceCommon & (
  | { kind: "website"; url: string }
  | { kind: "api"; template: "crossref"; contract?: never }
  | { kind: "api"; template: "custom"; contract: SearchSourceApiContract }
  | { kind: "mcp"; connection_transport?: ExternalMcpConnection["transport"] }
);
export type SearchSourceForm = SearchSourceCommon & (
  | { kind: "website"; url: string }
  | { kind: "api"; template: "crossref"; credential: SearchSourceCredential }
  | { kind: "api"; template: "custom"; contract: SearchSourceApiContract; credential: SearchSourceCredential }
  | { kind: "mcp"; connection: { mode: "keep" } | { mode: "replace"; value: ExternalMcpConnection } }
);
export type SearchSourceTestReport = {
  test_ref: string; configuration_token: string; tested_at: string;
  capabilities: Record<string, { status: "verified" | "unverified" | "limited" | "failed"; reason: string }>;
  tools: Array<{ name: string; description?: string; inputSchema?: Record<string, unknown> }>;
  result_count: number | null;
};
export type SearchSourceView = {
  source_id: string; version: number; form: SearchSourceSafeForm; credential_present: boolean;
  connection_present: boolean; test: SearchSourceTestReport | null; needs_retest: boolean;
};
export type SearchSourceScope = { kind: "initialization"; initializationId: string } | { kind: "quest"; questRef: string };
export type SearchSourceSelection = {
  scope: { kind: "initialization"; initialization_id: string } | { kind: "quest"; quest_ref: string };
  revision: number; allowed_source_ids: string[]; selection_hash: string;
};
export type SearchSourceSaveResult = {
  source: SearchSourceView; receipt: { scope: "shared"; source_id: string; version: number };
};
export type SearchSourceSelectionResult = {
  selection: SearchSourceSelection; receipt: { scope: SearchSourceSelection["scope"]; revision: number };
};
export const fetchSearchSources = (signal?: AbortSignal) =>
  readResearchJson<{ sources: SearchSourceView[]; templates: Array<{ template_id?: string; id?: string; name?: string }> }>("/api/v1/search-sources", signal);
export const testSearchSource = (form: SearchSourceForm, probe_query: string, source?: SearchSourceView) =>
  writeJson<SearchSourceTestReport>("/api/v1/search-sources/test", "POST", {
    form, probe_query, ...(source ? { source_id: source.source_id, expected_version: source.version } : {}),
  });
export const saveSearchSource = (form: SearchSourceForm, source?: SearchSourceView, matching_test_ref?: string) =>
  writeJson<SearchSourceSaveResult>(source ? `/api/v1/search-sources/${encodeURIComponent(source.source_id)}` : "/api/v1/search-sources", source ? "PUT" : "POST", {
    form, ...(source ? { expected_version: source.version } : {}), ...(matching_test_ref ? { matching_test_ref } : {}),
  });
function searchSourceScopePath(scope: SearchSourceScope) {
  return scope.kind === "initialization"
    ? `/api/v1/quest-initializations/${encodeURIComponent(scope.initializationId)}/search-sources`
    : `/api/v1/quests/${encodeURIComponent(scope.questRef)}/search-sources`;
}
export const fetchSearchSourceSelection = (scope: SearchSourceScope, signal?: AbortSignal) =>
  readResearchJson<{ selection: SearchSourceSelection; sources: SearchSourceView[] }>(searchSourceScopePath(scope), signal);
export type { AuthoritativeBlockActionPayload, AuthoritativeBlockActionResult };

export function performAuthoritativeBlockAction(
  payload: AuthoritativeBlockActionPayload,
  signal?: AbortSignal,
): Promise<AuthoritativeBlockActionResult> {
  return writeJson<AuthoritativeBlockActionResult>(
    "/api/v1/authoritative-blocks/actions",
    "POST",
    payload,
    signal ? { signal, retainPending: () => false, onRetained: () => undefined } : undefined,
  );
}

export function resolveAuthoritativeBlockWithRefresh(
  block: Pick<AuthoritativeBlock, "block_id" | "scope_kind" | "scope_ref" | "run_ref" | "target_ref" | "resource_key" | "generation">,
  action: string,
  onRefresh: () => void | Promise<void>,
  executor: (payload: AuthoritativeBlockActionPayload) => Promise<AuthoritativeBlockActionResult> = performAuthoritativeBlockAction,
): Promise<AuthoritativeBlockActionResult | null> {
  return resolveBlockCore(block, action, onRefresh, executor);
}

export const saveSearchSourceSelection = (scope: SearchSourceScope, allowed_source_ids: string[], expected_revision: number) =>
  writeJson<SearchSourceSelectionResult>(searchSourceScopePath(scope), "PUT", { allowed_source_ids, expected_revision });
