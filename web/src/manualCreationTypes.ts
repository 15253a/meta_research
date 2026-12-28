import type { WorkMaterialReceipt } from "./workMaterialApi";
import type { CreationResearchBasis, DeepFetchActivityEvent } from "./api";

export type ManualQuestionContent = {
  title: string;
  objective: string;
  completion_criteria: string;
  background: string;
  scope_and_constraints: string;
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
    background?: string | null;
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
