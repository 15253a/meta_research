from __future__ import annotations

from meta_research.root_resident_mcp import RootResidentMcpError

from meta_research.resource_preparation import resource_preparation, prepared_resource
from meta_research.native_guidance import native_guidance_operation

from meta_research.idea_skill import stage_operation_input, stage_replacement_prompt
from meta_research.context_presentation import stage_context_json, stage_position_prompt, STAGE_CONTEXT_DELIVERY_GUIDANCE

from dataclasses import dataclass, replace
from importlib.resources import files
from pathlib import Path
import subprocess
from typing import Callable, Protocol, cast

from meta_research.codex_runtime import (
    CODEX_MODEL_REF,
    CODEX_REASONING_EFFORT_BINDING,
)
from meta_research.harness import (
    FullConformanceBinding,
    HarnessAdmissionError,
    ResidentMcpChannel,
)
from meta_research.idea_skill import (
    IdeaSkillUnavailable,
    ProviderTransportLimits,
    _DISABLED_CODEX_FEATURES,
    _compile_codex_output_schema,
    _codex_harness_manifest,
    _file_sha256,
    _shared_codex_adapter_source_hash,
)
from meta_research.owners.agent_runtime import ReasoningRuntimeBinding
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.plan_skill import CodexPlanSkillAdapter
from meta_research.provider_supervisor import transport_key_hash
from meta_research.sealed_provider_operations import (
    read_business_input,
    read_sealed_invocation,
    read_spool_text,
    operation_transport_limits,
    verify_native_session,
    _verified_success_exit,
)
from meta_research.quest_drafting import (
    QUESTION_CONTENT_GUIDANCE,
    QUESTION_FIELD_MAX_LENGTHS,
    REQUIRED_QUESTION_FIELDS,
)
from meta_research.runtime_binding_compatibility import reasoning_bindings_compatible
from meta_research.root_capabilities import (
    ROOT_ROLE_OPERATION_DELTAS,
    merge_root_capability_bindings,
    root_operation_catalog,
)
from meta_research.reasoning_contract import (
    AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF,
    CANDIDATE_COMPLETION_SCHEMA_REF,
    NEXT_CYCLE_PROPOSAL_SCHEMA_REF,
    REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF,
    REASONING_REVIEW_SCHEMA_REF,
    REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
    REASONING_STAGE_OUTPUT_SCHEMA_REF,
    REASONING_SUCCESSOR_ENTRY_STAGES,
    SCIENTIFIC_OUTCOME_SCHEMA_REF,
    ReasoningContractError,
    assemble_reasoning_authoritative_metadata,
    completion_milestone_basis_refs,
    plan_evidence_reuse_leaves,
    validate_reasoning_autonomous_checkpoint,
    validate_new_reasoning_successor_entry,
    validate_reasoning_stage_output,
    validate_scientific_outcome,
    validate_scientific_evidence_selection,
)
from .research_guidance import (
    BINDING_SKILLS_ROOT, SHARED_REFERENCE_PATHS, shared_reference_resources,
    cycle_role_skill_text, prepare_cycle_role_resources, role_skill_source,
)
from meta_research.semantic_mcp import (
    ROOT_AGENT_COMMON_OPERATION_IDS,
)


ReasoningSkillContractError = ReasoningContractError
ReasoningSkillUnavailable = IdeaSkillUnavailable


class RecoverableReasoningSkillCandidateError(ReasoningSkillContractError):
    """A completed Reasoning candidate failed its content/result contract."""
REASONING_PROVIDER_TRANSPORT_LIMITS = ProviderTransportLimits(
    prompt_max_bytes=64 * 1024 * 1024,
    stream_max_bytes=64 * 1024 * 1024,
    result_max_bytes=16 * 1024 * 1024,
)
_REASONING_REQUIRED_SEMANTIC_OPERATION_IDS = ROOT_ROLE_OPERATION_DELTAS[
    "reasoning"
]
REASONING_ROOT_SEMANTIC_OPERATION_IDS = root_operation_catalog(
    "reasoning",
    common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
)
_REASONING_CURRENTNESS_OPERATION_ID = (
    "advancement_engine.reasoning_stage_run.observe"
)
_FULL_CONFORMANCE_CAPABILITY = "harness-operation-binding-v1"
_FULL_CONFORMANCE_MCP_PREFIX = "harness-operation-binding:semantic-mcp-"
_FULL_CONFORMANCE_RESOURCE_PREFIX = "harness-artifact:operation-binding-"
REASONING_REVIEW_CATEGORIES = frozenset(
    {
        "source_binding",
        "evidence_boundary",
        "disposition_boundary",
        "transition_boundary",
        "owner_boundary",
        "research_synthesis",
    }
)
REASONING_REVIEW_ACTIONS = frozenset({"revised", "not_adopted"})
_SCIENTIFIC_EVIDENCE_KINDS = frozenset(
    {"LiteratureRecord", "MetricResult", "WorkProduct", "HumanInput"}
)
_DIAGNOSTIC_EVIDENCE_KINDS = frozenset(
    {"CheckpointArtifact", "LogAsset", "AnalysisAsset"}
)
RESEARCH_TIME_BUDGET_UNKNOWN = "unknown"


_REASONING_RESEARCH_TIME_GUIDANCE = (
    "在选择下一轮题目、入口或 cycle_focus 前，先按当前内容需要读取 "
    "advancement_engine.research_time.read，并使用返回的 status、used_seconds、"
    "remaining_seconds、overrun_seconds、accuracy 和 unknown_intervals 判断投入的"
    "时间代价与可辨别信息。near、over、unknown 都是规划证据，不是硬门槛；"
    "说明它们如何改变继续、暂缓、转向或求助的取舍，不能因预算超出或计量未知"
    "擅自拒绝已授权工作、强制收口或先申请延期。若有人类预算调整，沿同一"
    "research_time reader 核对当前 budget_revision 和正式回执，再把变化用于后继"
    "安排并保留计量缺口。"
)


class ReasoningFullConformanceAuthority(Protocol):
    def require_operation_binding(
        self,
        *,
        harness_family: str,
        required_operation_ids: tuple[str, ...],
        required_capabilities: tuple[str, ...],
    ) -> FullConformanceBinding: ...

    def require_full_conformance_binding(self) -> FullConformanceBinding: ...

    def issue_resident_mcp_channel(
        self,
        *,
        root_kind: str,
        phase: str,
        subject_policy: str,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        capability_binding_hash: str,
        operation_ids: tuple[str, ...],
    ) -> ResidentMcpChannel: ...

    def revoke_resident_mcp_channel(self, channel: ResidentMcpChannel) -> None: ...


def bind_reasoning_runtime_to_full_conformance(
    binding: ReasoningRuntimeBinding,
    conformance: FullConformanceBinding,
) -> ReasoningRuntimeBinding:
    """Freeze the operation-local Harness binding into Reasoning admission."""

    mcp_bindings = tuple(
        item
        for item in binding.mcp_bindings
        if not item.startswith(_FULL_CONFORMANCE_MCP_PREFIX)
    ) + (
        _FULL_CONFORMANCE_MCP_PREFIX
        + "catalog@sha256:"
        + conformance.semantic_mcp_catalog_hash,
        _FULL_CONFORMANCE_MCP_PREFIX
        + "operation-bindings@sha256:"
        + conformance.semantic_mcp_operation_bindings_hash,
    )
    capability_bindings = tuple(
        item
        for item in binding.capability_bindings
        if item
        not in {
            _FULL_CONFORMANCE_CAPABILITY,
            "mcp-config-empty",
            "semantic-mcp-resident",
        }
    ) + (_FULL_CONFORMANCE_CAPABILITY, "semantic-mcp-resident")
    resource_bindings = tuple(
        item
        for item in binding.resource_bindings
        if not item.startswith(_FULL_CONFORMANCE_RESOURCE_PREFIX)
    ) + (
        "harness-artifact:operation-binding-contract:"
        f"{conformance.contract_ref}@sha256:{conformance.contract_hash}",
        "harness-artifact:operation-binding-set:"
        f"{conformance.conformance_ref}@sha256:{conformance.binding_hash}",
        *conformance.profile_receipts,
    )
    return replace(
        binding,
        mcp_bindings=mcp_bindings,
        capability_bindings=capability_bindings,
        resource_bindings=resource_bindings,
    )


@dataclass(frozen=True)
class ReasoningSkillRequest:
    stage_request_ref: str
    run_ref: str
    attempt_ref: str
    fence_ref: str
    cycle_ref: str
    question_ref: str
    quest_ref: str
    goal_revision_ref: str
    foreground_epoch: int
    context_pack_ref: str
    context_pack_hash: str
    context_pack: dict[str, object]
    accepted_question_content: dict[str, object]
    frozen_evidence_closure: tuple[dict[str, object], ...]
    root_session_ref: str
    runtime_binding: ReasoningRuntimeBinding
    native_replacement_context: dict[str, object] | None = None
    historical_evidence_resolver: Callable[[str], dict[str, object] | None] | None = None
    native_session_ref: str | None = None
    predecessor_candidate_ref: str | None = None
    owner_rejection_receipt_ref: str | None = None
    owner_rejection_kind: str | None = None
    owner_feedback: tuple[str, ...] = ()
    predecessor_material_outcome_hash: str | None = None
    job_ref: str | None = None
    continuation_feedback: tuple[str, ...] = ()
    continuation_predecessor_job_ref: str | None = None
    current_continuation_feedback: tuple[str, ...] | None = None
    # Captured by the stage owner immediately before a live provider turn.
    # This is an internal binding for the existing research_time_basis field,
    # not a new provider output field.  Older deterministic callers leave it
    # unset and retain the legacy validation path.
    research_time_budget_revision: str | None = None
    replayable_primary_attempts: tuple[tuple[str, str, int], ...] = ()
    replayable_continuation_attempts: tuple[tuple[str, str, int], ...] = ()
    rg_overview: dict[str, object] | None = None


@dataclass(frozen=True)
class ReasoningSkillDraft:
    draft: dict[str, object]
    primary_session_ref: str
    adapter_kind: str


@dataclass(frozen=True)
class ReasoningSkillResult:
    reviewed_draft: dict[str, object]
    scientific_outcome: dict[str, object]
    next_cycle_proposal: dict[str, object] | None
    candidate_completion: dict[str, object] | None
    primary_session_ref: str
    review_mode: str
    reviewer_agent_ref: str | None
    adapter_kind: str

    def outcome_document(self) -> dict[str, object]:
        return {
            "schema_ref": REASONING_STAGE_OUTPUT_SCHEMA_REF,
            "scientific_outcome": self.scientific_outcome,
            "next_cycle_proposal": self.next_cycle_proposal,
            "candidate_completion": self.candidate_completion,
        }

    @property
    def final_output(self) -> dict[str, object]:
        return self.outcome_document()

    def review_document(self) -> dict[str, object]:
        return {
            "schema_ref": REASONING_REVIEW_SCHEMA_REF,
            "reviewed_draft_hash": canonical_hash(self.reviewed_draft),
            "final_output_hash": canonical_hash(self.outcome_document()),
        }


@dataclass(frozen=True)
class ReasoningAutonomousCheckpointResult:
    """Advisory finalization of a non-terminal create_question checkpoint."""

    primary_draft: dict[str, object]
    reviewed_checkpoint: dict[str, object]
    primary_session_ref: str
    review_mode: str
    reviewer_agent_ref: str | None
    adapter_kind: str

    def review_document(self) -> dict[str, object]:
        return {
            "schema_ref": REASONING_REVIEW_SCHEMA_REF,
            "reviewed_draft_hash": canonical_hash(self.primary_draft),
            "final_output_hash": canonical_hash(self.reviewed_checkpoint),
        }


class ReasoningSkillProvider(Protocol):
    def runtime_binding(self) -> ReasoningRuntimeBinding: ...

    def generate_draft(
        self, request: ReasoningSkillRequest
    ) -> ReasoningSkillDraft: ...

    def finalize_draft(
        self, request: ReasoningSkillRequest, draft: ReasoningSkillDraft
    ) -> ReasoningSkillResult | ReasoningAutonomousCheckpointResult: ...

    def decide_after_deepfetch(self, request: ReasoningSkillRequest, checkpoint: dict[str, object], facts: dict[str, object], summary: object) -> dict[str, object]: ...

    def resume_after_autonomous_creation(
        self,
        request: ReasoningSkillRequest,
        checkpoint: dict[str, object],
        creation_result: dict[str, object],
    ) -> ReasoningSkillResult: ...

    def execute(self, request: ReasoningSkillRequest) -> ReasoningSkillResult: ...

    def reconcile_cancelled_job(self, job_ref: str) -> bool: ...


def validate_reasoning_skill_draft(
    request: ReasoningSkillRequest,
    result: ReasoningSkillDraft,
) -> tuple[str, str, str]:
    """Validate one primary checkpoint through the public Skill seam."""

    _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=None,
        adapter_kind=result.adapter_kind,
    )
    try:
        _validate_output_bindings(request, result.draft)
        _validate_material_revision(request, result.draft)
        if (
            result.draft.get("schema_ref")
            == REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF
        ):
            return validate_reasoning_autonomous_checkpoint(
                result.draft,
                frozen_evidence_closure=list(request.frozen_evidence_closure),
                frozen_research_context=cast(
                    dict[str, object], request.context_pack["research_context"]
                ),
                historical_resolver=request.historical_evidence_resolver,
            )
        return validate_reasoning_stage_output(
            result.draft,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=cast(
                dict[str, object], request.context_pack["research_context"]
            ),
            enforce_typed_skip_prefixes=True,
            expected_completion_milestone_basis_refs=(
                _completion_basis_for_output(request, result.draft)
            ),
            historical_resolver=request.historical_evidence_resolver,
        )
    except ReasoningSkillContractError as error:
        raise RecoverableReasoningSkillCandidateError(error.diagnostic) from error


def validate_reasoning_autonomous_checkpoint_result(
    request: ReasoningSkillRequest,
    draft: ReasoningSkillDraft,
    result: ReasoningAutonomousCheckpointResult,
) -> tuple[str, str, str, str]:
    """Validate the root-finalized, non-terminal Autonomous checkpoint."""

    _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=result.reviewer_agent_ref,
        adapter_kind=result.adapter_kind,
    )
    try:
        if (
            result.review_mode != "advisory_unobserved"
            or result.reviewer_agent_ref is not None
            or result.primary_draft != draft.draft
            or result.primary_session_ref != draft.primary_session_ref
            or result.adapter_kind != draft.adapter_kind
        ):
            raise ReasoningContractError("reasoning_review_invalid")
        _validate_output_bindings(request, draft.draft)
        _validate_output_bindings(request, result.reviewed_checkpoint)
        draft_hash, _draft_outcome_hash, _draft_scope_hash = (
            validate_reasoning_autonomous_checkpoint(
                draft.draft,
                frozen_evidence_closure=list(request.frozen_evidence_closure),
                frozen_research_context=cast(
                    dict[str, object], request.context_pack["research_context"]
                ),
                historical_resolver=request.historical_evidence_resolver,
            )
        )
        checkpoint_hash, outcome_hash, scope_hash = (
            validate_reasoning_autonomous_checkpoint(
                result.reviewed_checkpoint,
                frozen_evidence_closure=list(request.frozen_evidence_closure),
                frozen_research_context=cast(
                    dict[str, object], request.context_pack["research_context"]
                ),
                historical_resolver=request.historical_evidence_resolver,
            )
        )
        review = result.review_document()
        _validate_reasoning_review(
            review,
            reviewed_draft_hash=draft_hash,
            final_output_hash=checkpoint_hash,
        )
    except ReasoningSkillContractError as error:
        raise RecoverableReasoningSkillCandidateError(error.diagnostic) from error
    return checkpoint_hash, outcome_hash, scope_hash, canonical_hash(review)


def validate_reasoning_deepfetch_decision(request: ReasoningSkillRequest, decision: dict[str, object], facts: dict[str, object]) -> None:
    if not isinstance(decision, dict) or set(decision) != {"action", "final_output"}:
        raise ReasoningContractError("reasoning_deepfetch_decision_invalid")
    action, output = decision["action"], decision["final_output"]
    if action == "retry":
        if output is not None or facts.get("snapshot_ref") is not None or facts.get("status") not in {"failed", "cancelled"}:
            raise ReasoningContractError("reasoning_deepfetch_retry_invalid")
        return
    if action not in {"create", "decline"} or not isinstance(output, dict):
        raise ReasoningContractError("reasoning_deepfetch_decision_invalid")
    _validate_output_bindings(request, output)
    if action == "create":
        if not facts.get("snapshot_ref"):
            raise ReasoningContractError("reasoning_deepfetch_summary_required")
        validate_reasoning_autonomous_checkpoint(
            output,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=request.context_pack["research_context"],
            historical_resolver=request.historical_evidence_resolver,
        )
    else:
        _validate_material_revision(request, output)
        validate_reasoning_stage_output(
            output,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=request.context_pack["research_context"],
            enforce_typed_skip_prefixes=True,
            historical_resolver=request.historical_evidence_resolver,
            expected_completion_milestone_basis_refs=_completion_basis_for_output(request, output),
        )


def validate_reasoning_autonomous_resume_result(
    request: ReasoningSkillRequest,
    checkpoint: dict[str, object],
    creation_result: dict[str, object],
    result: ReasoningSkillResult,
) -> tuple[str, str, str, str, str]:
    """Validate the sole closed output after create_question completed."""

    _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=result.reviewer_agent_ref,
        adapter_kind=result.adapter_kind,
    )
    if (
        result.review_mode != "advisory_unobserved"
        or result.reviewer_agent_ref is not None
    ):
        raise RecoverableReasoningSkillCandidateError(
            "reasoning_review_mode_invalid"
        )
    _validate_output_bindings(request, checkpoint)
    checkpoint_hash, _checkpoint_outcome_hash, _checkpoint_scope_hash = (
        validate_reasoning_autonomous_checkpoint(
            checkpoint,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=cast(
                dict[str, object], request.context_pack["research_context"]
            ),
            historical_resolver=request.historical_evidence_resolver,
        )
    )
    if result.reviewed_draft != checkpoint:
        raise RecoverableReasoningSkillCandidateError(
            "reasoning_autonomous_resume_lineage_invalid"
        )

    try:
        final_output = result.outcome_document()
        _validate_output_bindings(request, final_output)
        _validate_material_revision(request, final_output)
        final_hash, outcome_hash, transition_hash = validate_reasoning_stage_output(
            final_output,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=cast(
                dict[str, object], request.context_pack["research_context"]
            ),
            enforce_typed_skip_prefixes=True,
            expected_completion_milestone_basis_refs=(
                _completion_basis_for_output(request, final_output)
            ),
            historical_resolver=request.historical_evidence_resolver,
        )
        review = result.review_document()
        _validate_reasoning_review(
            review,
            reviewed_draft_hash=checkpoint_hash,
            final_output_hash=final_hash,
        )
    except ReasoningSkillContractError as error:
        raise RecoverableReasoningSkillCandidateError(error.diagnostic) from error
    checkpoint_outcome = checkpoint.get("scientific_outcome")
    checkpoint_scope = checkpoint.get("autonomous_scope")
    anchor = creation_result.get("question_anchor")
    presence = creation_result.get("graph_presence_fact")
    research_state = creation_result.get("question_research_state_fact")
    if (
        not isinstance(anchor, dict)
        or not isinstance(presence, dict)
        or not isinstance(research_state, dict)
        or not isinstance(checkpoint_scope, dict)
        or presence.get("question_ref") != anchor.get("question_ref")
        or presence.get("value") != "present"
        or presence.get("is_current") is not True
        or research_state.get("question_ref") != anchor.get("question_ref")
        or research_state.get("value") != "open"
        or research_state.get("is_current") is not True
        or presence.get("graph_revision_ref")
        != research_state.get("graph_revision_ref")
    ):
        raise ReasoningContractError("reasoning_autonomous_resume_lineage_invalid")
    # Creation has an immutable checkpoint/source identity, but it does not
    # commit the next research choice.  Validate the final output against the
    # frozen evidence and source bindings above; RG authenticates whichever
    # current/open Question and entry route the final proposal selects.
    if (
        result.scientific_outcome != creation_result.get("scientific_outcome", checkpoint_outcome)
    ):
        raise RecoverableReasoningSkillCandidateError(
            "reasoning_autonomous_resume_lineage_invalid"
        )
    return (
        checkpoint_hash,
        final_hash,
        outcome_hash,
        transition_hash,
        canonical_hash(review),
    )


def validate_reasoning_skill_result(
    request: ReasoningSkillRequest,
    result: ReasoningSkillResult,
) -> tuple[str, str, str, str, str]:
    """Validate the draft, final output and advisory finalization record."""

    _validate_request(request)
    _validate_result_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=result.reviewer_agent_ref,
        adapter_kind=result.adapter_kind,
    )
    try:
        if (
            result.review_mode != "advisory_unobserved"
            or result.reviewer_agent_ref is not None
        ):
            raise ReasoningContractError("reasoning_review_mode_invalid")

        _validate_output_bindings(request, result.reviewed_draft)
        draft_hash, _draft_outcome_hash, _draft_transition_hash = (
            validate_reasoning_stage_output(
                result.reviewed_draft,
                frozen_evidence_closure=list(request.frozen_evidence_closure),
                frozen_research_context=cast(
                    dict[str, object], request.context_pack["research_context"]
                ),
                enforce_typed_skip_prefixes=True,
                expected_completion_milestone_basis_refs=(
                    _completion_basis_for_output(request, result.reviewed_draft)
                ),
                historical_resolver=request.historical_evidence_resolver,
            )
        )
        final_output = result.outcome_document()
        _validate_output_bindings(request, final_output)
        _validate_material_revision(request, final_output)
        final_hash, outcome_hash, transition_hash = validate_reasoning_stage_output(
            final_output,
            frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=cast(
                dict[str, object], request.context_pack["research_context"]
            ),
            enforce_typed_skip_prefixes=True,
            expected_completion_milestone_basis_refs=(
                _completion_basis_for_output(request, final_output)
            ),
            historical_resolver=request.historical_evidence_resolver,
        )
        review = result.review_document()
        _validate_reasoning_review(
            review,
            reviewed_draft_hash=draft_hash,
            final_output_hash=final_hash,
        )
    except ReasoningSkillContractError as error:
        raise RecoverableReasoningSkillCandidateError(error.diagnostic) from error
    return (
        draft_hash,
        final_hash,
        outcome_hash,
        transition_hash,
        canonical_hash(review),
    )


def _validate_reasoning_review(review: dict[str, object], *, final_output_hash: str, reviewed_draft_hash: str) -> str:
    """Bind draft and final bytes; review feedback is part of native execution."""
    if (not isinstance(review, dict) or set(review) != {"schema_ref", "reviewed_draft_hash", "final_output_hash"}
        or review.get("schema_ref") != REASONING_REVIEW_SCHEMA_REF
        or review.get("final_output_hash") != final_output_hash
        or not isinstance(review.get("reviewed_draft_hash"), str)
        or len(review["reviewed_draft_hash"]) != 64
        or (reviewed_draft_hash is not None and review["reviewed_draft_hash"] != reviewed_draft_hash)):
        raise ReasoningContractError("reasoning_review_binding_invalid")
    return canonical_hash(review)


def _validate_request(request: ReasoningSkillRequest) -> None:
    for field in (
        "stage_request_ref",
        "run_ref",
        "attempt_ref",
        "fence_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
        "context_pack_ref",
        "root_session_ref",
    ):
        value = getattr(request, field)
        if not isinstance(value, str) or not value.strip():
            raise ReasoningContractError("reasoning_skill_request_invalid")
    if type(request.foreground_epoch) is not int or request.foreground_epoch < 1:
        raise ReasoningContractError("reasoning_skill_request_invalid")
    if canonical_hash(request.context_pack) != request.context_pack_hash:
        raise ReasoningContractError("reasoning_context_pack_hash_mismatch")
    if request.context_pack.get("schema_ref") != (
        "meta-research/reasoning-context-pack/v1"
    ):
        raise ReasoningContractError("reasoning_context_pack_invalid")
    binding = request.context_pack.get("accepted_question_binding")
    research_context = request.context_pack.get("research_context")
    if (
        not isinstance(binding, dict)
        or binding.get("question_ref") != request.question_ref
        or binding.get("quest_ref") != request.quest_ref
        or request.context_pack.get("cycle_ref") != request.cycle_ref
        or request.context_pack.get("foreground_epoch") != request.foreground_epoch
        or not isinstance(research_context, dict)
        or research_context.get("schema_ref") != REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF
        or research_context.get("cycle_ref") != request.cycle_ref
        or research_context.get("question_ref") != request.question_ref
        or research_context.get("quest_ref") != request.quest_ref
    ):
        raise ReasoningContractError("reasoning_context_pack_binding_mismatch")
    if canonical_hash(request.accepted_question_content) != binding.get("content_hash"):
        raise ReasoningContractError("accepted_question_content_mismatch")
    if not isinstance(request.frozen_evidence_closure, tuple):
        raise ReasoningContractError("reasoning_evidence_closure_invalid")
    reused_leaves = plan_evidence_reuse_leaves(request.context_pack)
    if any(
        leaf not in request.frozen_evidence_closure
        for leaf in reused_leaves
    ):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")

    feedback_revision = request.predecessor_candidate_ref is not None
    if feedback_revision != (request.owner_rejection_receipt_ref is not None) or (
        feedback_revision != (request.owner_rejection_kind is not None)
    ):
        raise ReasoningContractError("owner_feedback_lineage_incomplete")
    if feedback_revision:
        if (
            not isinstance(request.predecessor_candidate_ref, str)
            or not request.predecessor_candidate_ref.strip()
            or not isinstance(request.owner_rejection_receipt_ref, str)
            or not request.owner_rejection_receipt_ref.strip()
            or request.owner_rejection_kind not in {"domain", "completion"}
            or request.native_session_ref is None
            or type(request.owner_feedback) is not tuple
            or not request.owner_feedback
            or any(
                not isinstance(item, str) or not item.strip()
                for item in request.owner_feedback
            )
            or (
                request.predecessor_material_outcome_hash is not None
                and (
                    not isinstance(request.predecessor_material_outcome_hash, str)
                    or len(request.predecessor_material_outcome_hash) != 64
                    or any(
                        ch not in "0123456789abcdef"
                        for ch in request.predecessor_material_outcome_hash
                    )
                )
            )
        ):
            raise ReasoningContractError("owner_feedback_invalid")
    elif (
        type(request.owner_feedback) is not tuple
        or request.owner_feedback
        or request.predecessor_material_outcome_hash is not None
    ):
        raise ReasoningContractError("owner_feedback_without_rejection")

    # The contract validates the frozen closure while checking an outcome.  A
    # deliberately non-authoritative insufficient-evidence probe lets the
    # adapter reject a malformed input closure before launching a provider.
    validate_scientific_outcome(
        {
            "schema_ref": SCIENTIFIC_OUTCOME_SCHEMA_REF,
            "kind": "ScientificOutcomeCandidate",
            "outcome_ref": "reasoning-closure-validation-probe",
            "stage_run_request_ref": request.stage_request_ref,
            "cycle_ref": request.cycle_ref,
            "question_ref": request.question_ref,
            "quest_ref": request.quest_ref,
            "goal_revision_ref": request.goal_revision_ref,
            "foreground_epoch": request.foreground_epoch,
            "disposition": "insufficient_evidence",
            "claim": None,
            "evidence": [],
            "missing_evidence": ["closure-validation-probe"],
            "uncertainty_basis": [],
            "support_scope": ["Frozen accepted Question and Quest context."],
            "limitations": ["This probe makes no scientific claim."],
            "causal_interpretation": {
                **cast(dict[str, object], research_context["causal_context"]),
                "attribution_basis_refs": [],
                "claim_scope": "No causal claim.",
                "statement": "No causal interpretation is made.",
                "sufficiency_rationale": "This is an input validation probe.",
                "confounders": [],
            },
            "research_synthesis": _research_synthesis_probe(
                request, research_context
            ),
            "is_authoritative": False,
        },
        frozen_evidence_closure=list(request.frozen_evidence_closure),
        frozen_research_context=research_context,
    )


def _research_synthesis_probe(
    request: ReasoningSkillRequest,
    research_context: dict[str, object],
) -> dict[str, object]:
    graph = research_context.get("graph_binding")
    if not isinstance(graph, dict):
        raise ReasoningContractError("reasoning_research_context_invalid")
    prior = graph.get("prior_current_question_outcomes")
    parents = graph.get("parent_question_bindings")
    if not isinstance(prior, list) or not isinstance(parents, list):
        raise ReasoningContractError("reasoning_research_context_invalid")
    return {
        "cycle": {
            "cycle_ref": request.cycle_ref,
            "impact": "Input validation probe only.",
        },
        "current_question": {
            "question_ref": request.question_ref,
            "prior_accepted_outcome_refs": [
                value.get("outcome_ref") for value in prior if isinstance(value, dict)
            ],
            "progress": "Input validation probe only.",
        },
        "parent_questions": [
            {
                "question_ref": value.get("question_ref"),
                "impact": "unknown",
                "statement": "Input validation probe only.",
            }
            for value in parents
            if isinstance(value, dict)
        ],
        "quest": {
            "quest_ref": request.quest_ref,
            "goal_revision_ref": request.goal_revision_ref,
            "graph_revision_ref": graph.get("graph_revision_ref"),
            "impact": "Input validation probe only.",
        },
    }


def _validate_material_revision(
    request: ReasoningSkillRequest,
    output: dict[str, object],
) -> None:
    if request.predecessor_material_outcome_hash is None:
        return
    if output.get("schema_ref") == REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF:
        return
    if canonical_hash(output) == request.predecessor_material_outcome_hash:
        raise RecoverableReasoningSkillCandidateError(
            "owner_feedback_revision_not_material"
        )


def _validate_output_bindings(
    request: ReasoningSkillRequest,
    output: dict[str, object],
) -> None:
    validate_new_reasoning_successor_entry(output)
    outcome = output.get("scientific_outcome")
    if not isinstance(outcome, dict) or any(
        outcome.get(field) != expected
        for field, expected in (
            ("stage_run_request_ref", request.stage_request_ref),
            ("cycle_ref", request.cycle_ref),
            ("question_ref", request.question_ref),
            ("quest_ref", request.quest_ref),
            ("goal_revision_ref", request.goal_revision_ref),
            ("foreground_epoch", request.foreground_epoch),
        )
    ):
        raise ReasoningContractError("reasoning_skill_output_binding_mismatch")
    expected_revision = request.research_time_budget_revision
    if (
        expected_revision is None
        or expected_revision == RESEARCH_TIME_BUDGET_UNKNOWN
    ):
        return
    for field in ("next_cycle_proposal", "candidate_completion", "autonomous_scope"):
        transition = output.get(field)
        if not isinstance(transition, dict):
            continue
        basis = transition.get("research_time_basis")
        if not isinstance(basis, dict):
            raise ReasoningContractError("reasoning_research_time_basis_invalid")


def persisted_research_time_budget_revision(
    draft: dict[str, object],
) -> str | None:
    """Return the owner-validated revision frozen inside a primary draft.

    The generation turn validates the provider's basis against the live owner
    snapshot before the draft is persisted.  Finalize must therefore compare
    the persisted draft with that same frozen revision, not with a budget a
    human may have advanced after the checkpoint was written.
    """

    for field in ("next_cycle_proposal", "candidate_completion", "autonomous_scope"):
        transition = draft.get(field)
        if not isinstance(transition, dict):
            continue
        basis = transition.get("research_time_basis")
        if isinstance(basis, dict):
            revision = basis.get("budget_revision")
            if isinstance(revision, str) and revision:
                return revision
    return None


def _completion_basis_for_output(
    request: ReasoningSkillRequest,
    output: dict[str, object],
) -> tuple[str, ...] | None:
    if output.get("candidate_completion") is None:
        return None
    return completion_milestone_basis_refs(request.context_pack)


def _validate_result_identity(
    request: ReasoningSkillRequest,
    *,
    primary_session_ref: str,
    reviewer_agent_ref: str | None,
    adapter_kind: str,
) -> None:
    if (
        not isinstance(primary_session_ref, str)
        or not primary_session_ref
        or not isinstance(adapter_kind, str)
        or not adapter_kind
        or primary_session_ref == request.root_session_ref
        or request.native_session_ref is not None
        and primary_session_ref != request.native_session_ref
        or reviewer_agent_ref is not None
        and (
            not reviewer_agent_ref
            or reviewer_agent_ref
            in {request.root_session_ref, primary_session_ref}
        )
    ):
        raise ReasoningContractError("reasoning_skill_session_invalid")


def _owner_rejection_prompt(request: ReasoningSkillRequest) -> str:
    if not request.owner_feedback:
        return ""
    if request.owner_rejection_kind == "domain":
        instruction = (
            "这是 RG domain rejection 后在同一 Root/native Session 中的新 Attempt。"
            "必须实质修订候选并逐条处理正式 feedback。"
        )
    else:
        instruction = (
            "这是 Owner structured-completion rejection 后在同一 Root/native Session "
            "中的新 Attempt。必须修正被拒绝的 completion 表达并逐条处理正式 feedback。"
        )
    return (
        f"\n{instruction}\n"
        f"predecessor_candidate_ref={request.predecessor_candidate_ref}\n"
        f"owner_rejection_receipt_ref={request.owner_rejection_receipt_ref}\n"
        f"owner_rejection_kind={request.owner_rejection_kind}\n"
        f"owner_feedback={canonical_json(list(request.owner_feedback))}\n"
    )


class CodexReasoningSkillAdapter(CodexPlanSkillAdapter):
    _root_agent_kind = "reasoning"
    """Production Reasoning adapter using one managed native root Session."""

    _provider_transport_limits = REASONING_PROVIDER_TRANSPORT_LIMITS

    def _sealed_result_failure(
        self,
        *,
        job_ref: str | None,
        operation_name: str,
        native_session_ref: str,
        failure_code: str,
        detail_code: str | None = None,
        rejected_candidate: dict[str, object] | None = None,
    ) -> ReasoningSkillUnavailable:
        diagnostic = ReasoningContractError(detail_code or failure_code)
        failure = super()._sealed_result_failure(
            job_ref=job_ref,
            operation_name=operation_name,
            native_session_ref=native_session_ref,
            failure_code=failure_code,
            detail_code=diagnostic.detail_code,
            rejected_candidate=rejected_candidate,
        )
        if rejected_candidate is not None:
            failure.rejected_feedback = (diagnostic.diagnostic,)
        return failure

    def _assemble_provider_output(
        self,
        request: ReasoningSkillRequest,
        output: dict[str, object],
        *,
        operation_name: str,
        native_session_ref: str,
    ) -> dict[str, object]:
        try:
            assembled = _assemble_reasoning_output(request, output)
            outcome = assembled.get("scientific_outcome")
            if isinstance(outcome, dict):
                validate_scientific_evidence_selection(
                    outcome.get("evidence"),
                    frozen_evidence_closure=request.frozen_evidence_closure,
                    historical_resolver=request.historical_evidence_resolver,
                )
            return assembled
        except ReasoningContractError as error:
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=native_session_ref,
                failure_code=self._transport_contract_failure_code(operation_name),
                detail_code=error.diagnostic,
                rejected_candidate=output,
            ) from error

    def _is_reconciliation_operation_name(self, operation_name: str) -> bool:
        return operation_name == "autonomous-resume" or (
            super()._is_reconciliation_operation_name(operation_name)
        )

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name == "primary":
            return "reasoning_primary_result_contract_invalid"
        if operation_name == "autonomous-resume":
            return "reasoning_review_result_contract_invalid"
        raise ReasoningSkillUnavailable("codex_operation_spool_invalid")

    def __init__(
        self,
        workspace: Path,
        *,
        executable: str = "codex",
        model_ref: str = CODEX_MODEL_REF,
        timeout_seconds: float | None = None,
        process_runner: Callable[
            [list[str], str, float | None], subprocess.CompletedProcess[str]
        ]
        | None = None,
    ) -> None:
        super().__init__(
            workspace,
            executable=executable,
            model_ref=model_ref,
            timeout_seconds=timeout_seconds,
            process_runner=process_runner,
        )
        self._full_conformance_authority: (
            ReasoningFullConformanceAuthority | None
        ) = None

    def bind_full_conformance_authority(
        self, authority: ReasoningFullConformanceAuthority
    ) -> None:
        if (
            self._full_conformance_authority is not None
            and self._full_conformance_authority is not authority
        ):
            raise ReasoningSkillUnavailable(
                "reasoning_harness_conformance_authority_conflict"
            )
        self.bind_resident_mcp_authority(authority)
        self._full_conformance_authority = authority


    def _reasoning_semantic_operation_ids(self) -> tuple[str, ...]:
        try:
            from meta_research.semantic_owner_gateway import (
                REASONING_ROOT_SEMANTIC_OPERATION_IDS as registered_ids,
            )
        except (ImportError, AttributeError) as error:
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_catalog_unavailable"
            ) from error
        operation_ids = tuple(registered_ids)
        if operation_ids != REASONING_ROOT_SEMANTIC_OPERATION_IDS:
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_catalog_unavailable"
            )
        return operation_ids


    @native_guidance_operation
    def _invoke_with_resident_mcp(
        self,
        *,
        request: ReasoningSkillRequest,
        operation_name: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        operation_input: dict[str, object] | None = None,
    ) -> tuple[dict[str, object], str | None, str]:
        prompt, guidance_binding = self._prepare_stage_guidance(
            run_ref=request.run_ref, attempt_ref=request.attempt_ref,
            root_session_ref=request.root_session_ref, fence_ref=request.fence_ref,
            runtime_binding_hash=canonical_hash(request.runtime_binding.as_dict()),
            job_ref=request.job_ref, operation_name=operation_name, prompt=prompt,
            include_direction=native_session_ref is None,
            native_session_ref=native_session_ref,
        )
        authority = self._full_conformance_authority
        if authority is None or self._root_resident_mcp.endpoint_url is None:
            raise ReasoningSkillUnavailable("reasoning_semantic_mcp_unavailable")
        operation_ids = self._reasoning_semantic_operation_ids()
        try:
            conformance = authority.require_operation_binding(
                harness_family="codex",
                required_operation_ids=operation_ids,
                required_capabilities=("semantic_mcp",),
            )
        except HarnessAdmissionError as error:
            raise ReasoningSkillUnavailable(
                error.code,
                upstream_classification=error.upstream_classification,
            ) from error
        if not set(operation_ids) <= set(conformance.required_operation_ids):
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_operation_binding_incomplete"
            )
        try:
            channel_key, access = self._root_resident_mcp.acquire(
                run_ref=request.run_ref, attempt_ref=request.attempt_ref,
                root_session_ref=request.root_session_ref, fence_ref=request.fence_ref,
                capability_binding_hash=canonical_hash(request.runtime_binding.as_dict()),
                phase=operation_name, job_ref=request.job_ref, guidance_binding=guidance_binding,
                revoke_on_failure=True,
            )
        except RootResidentMcpError as error:
            raise ReasoningSkillUnavailable(error.code) from error
        pending = False
        try:
            _validate_reasoning_operation_bindings(access.operation_bindings, operation_ids)
            result = self._invoke(
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=request.job_ref,
                mcp_url=access.url,
                mcp_token=access.token,
                mcp_scope_binding_hash=access.scope_binding_hash,
                authorized_operation_ids=operation_ids,
                run_ref=request.run_ref,
                **({} if guidance_binding is None else {"guidance_binding": guidance_binding}),
                operation_input=stage_operation_input(request, "reasoning") if operation_input is None else operation_input,
                workspace_binding=access.workspace_binding,
            )
            # The sealed stream remains diagnostic evidence.  The scoped
            # channel already owns authorization, so a Root may use only the
            # operations needed by this turn without a call-order ritual.
        except ReasoningSkillUnavailable as error:
            pending = error.code == "codex_operation_reconciliation_pending"
            raise
        finally:
            if not pending:
                try:
                    self._root_resident_mcp.revoke(channel_key)
                except RootResidentMcpError as error:
                    raise ReasoningSkillUnavailable(error.code) from error
        return result


    @resource_preparation
    def runtime_binding(self) -> ReasoningRuntimeBinding:
        resources = _reasoning_skill_resources()
        harness_ref, harness_artifacts = _codex_harness_manifest(self._executable)
        adapter_source_hash = _file_sha256(Path(__file__).resolve())
        shared_adapter_source_hash = _shared_codex_adapter_source_hash()
        supervisor_source_hash = _file_sha256(
            Path(__file__).with_name("provider_supervisor.py").resolve()
        )
        _key_path, transport_key = self._transport_key()
        template = _schema_template_request()
        schemas = {
            "reasoning-primary-output": _reasoning_primary_output_schema(template),
            "reasoning-autonomous-resume": _reasoning_review_response_schema(
                template, _reasoning_stage_output_schema(template)
            ),
        }
        schemas = {
            name: _compile_codex_output_schema(schema)
            for name, schema in schemas.items()
        }
        binding = ReasoningRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash(resources),
            instruction_set_hash=canonical_hash(
                {
                    "skill_instructions": _reasoning_skill_instructions(
                        binding_identity_root=BINDING_SKILLS_ROOT),
                    "adapter_source_hash": adapter_source_hash,
                    "shared_adapter_source_hash": shared_adapter_source_hash,
                    "supervisor_source_hash": supervisor_source_hash,
                }
            ),
            model_ref=self._model_ref,
            harness_adapter_ref=harness_ref,
            mcp_bindings=(),
            capability_bindings=merge_root_capability_bindings(
                (
                    "approval-policy-never",
                    "filesystem-danger-full-access",
                    "user-config-loaded",
                    "semantic-mcp-resident",
                    "native-session-resume",
                    "structured-output-json-schema",
                    "trusted-local-quest-authorization",
                ),
                self._root_agent_kind, self._model_ref,
            ),
            resource_bindings=tuple(
                f"package:meta_research.skills{'' if name in SHARED_REFERENCE_PATHS else '.reasoning_stage'}/"
                f"{name}@sha256:{canonical_hash(content)}"
                for name, content in resources.items()
            )
            + tuple(
                f"output-schema:{name}@sha256:{canonical_hash(schema)}"
                for name, schema in schemas.items()
            )
            + harness_artifacts
            + (
                "adapter-source:meta_research.reasoning_skill@sha256:"
                f"{adapter_source_hash}",
                "adapter-source:meta_research.idea_skill@sha256:"
                f"{shared_adapter_source_hash}",
                "adapter-source:meta_research.provider_supervisor@sha256:"
                f"{supervisor_source_hash}",
                "disabled-codex-features:"
                + ",".join(_DISABLED_CODEX_FEATURES),
                "codex-config:approval_policy=never",
                "codex-config:reasoning-primary.features.multi_agent=true",
                "codex-config:reasoning-review.features.multi_agent=true",
                "codex-config:reasoning-autonomous-resume."
                "features.multi_agent=true",
                CODEX_REASONING_EFFORT_BINDING,
                "codex-config:web_search=live",
                "output-route:codex-output-last-message/json-schema/v1",
                "provider-output-limits:"
                f"prompt={REASONING_PROVIDER_TRANSPORT_LIMITS.prompt_max_bytes};"
                f"stream={REASONING_PROVIDER_TRANSPORT_LIMITS.stream_max_bytes};"
                f"result={REASONING_PROVIDER_TRANSPORT_LIMITS.result_max_bytes}",
                self._provider_wall_clock_binding(),
                "runtime-policy:trusted-local-broad/v1",
                "sandbox-policy:danger-full-access",
                "transport-seal-key:sha256:"
                + transport_key_hash(transport_key),
            ),
        )
        authority = self._full_conformance_authority
        if authority is None:
            return binding
        try:
            conformance = authority.require_operation_binding(
                harness_family="codex",
                required_operation_ids=self._reasoning_semantic_operation_ids(),
                required_capabilities=("semantic_mcp",),
            )
        except HarnessAdmissionError as error:
            raise ReasoningSkillUnavailable(
                error.code,
                upstream_classification=error.upstream_classification,
            ) from error
        operation_ids = self._reasoning_semantic_operation_ids()
        if not set(operation_ids) <= set(conformance.required_operation_ids):
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_operation_binding_incomplete"
            )
        return bind_reasoning_runtime_to_full_conformance(binding, conformance)

    @resource_preparation
    def generate_draft(
        self, request: ReasoningSkillRequest
    ) -> ReasoningSkillDraft:
        _validate_request(request)
        if not reasoning_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise ReasoningSkillUnavailable("reasoning_runtime_binding_drift")
        lineage = _owner_rejection_prompt(request)
        prompt = (
            stage_position_prompt(request, "reasoning") + stage_replacement_prompt(request) + STAGE_CONTEXT_DELIVERY_GUIDANCE +
            f"{_reasoning_skill_instructions(request)}\n\n"
            "在当前原根连续完成研究、自主组织独立子智能体审阅、聚合反馈并修订后，"
            "交回最终完整候选；根承担最终判断，不提前返回草稿等待系统再次启动审阅。"
            "你是当前 Reasoning 根 Agent，而不是 State Owner。先通过 resident "
            "Semantic MCP 按当前内容需要使用 "
            "advancement_engine.reasoning_stage_run.observe、"
            "research_memory.reasoning_evidence.read 与 "
            "research_graph.reasoning_context.read；不要为证明 capability 可用而"
            "仪式化地全部调用，也不要依赖固定工具顺序。但必须"
            "并核对 exact request/run/attempt/fence、Foreground epoch、Question/Quest/Goal "
            "binding 与冻结 evidence closure；任何 missing、stale、unknown 或不一致都停止，"
            "不得输出看似成功的候选。若目标是已存在且可选择的 Question，或提出完成，"
            "返回闭合 reasoning-stage-output：ScientificOutcomeCandidate 必须是 "
            "affirmed | denied | uncertain | insufficient_evidence 之一，并且恰有一个 "
            "NextCycleProposal | CandidateCompletion。按上述 Skill 评估 Bundle 统一交接的"
            "建题推荐，也可从本轮结果与历史自主形成候选；保留项不逐个升级为新题。"
            f"{_REASONING_RESEARCH_TIME_GUIDANCE}"
            "当 provider_context_view 的 graph_binding.active_question_refs 包含当前 Question 之外的有效题目时，"
            "先沿 research_graph.question_relations.read 或 research_graph.question_history.read 核对至少一条最有据的竞争路线；"
            "若没有可比较的有效路线，明确记录这一判断。把候选路线的依赖、剩余工作与时间成本、"
            "可取得的区分信息、暂缓代价及其机会成本写入 notes 或 research_synthesis，说明这些比较如何决定是否建题、"
            "进入哪个入口以及下一轮 focus。比较已有题覆盖范围与独立研究价值后，若需要"
            "新建或分解 Question，"
            "返回非终态 reasoning-autonomous-checkpoint：同一 scientific_outcome 加"
            "一个 internal AutonomousQuestionScope；它只用于 DeepFetch 前提出新建/分解"
            "Question 候选（包含 reviewed question blueprint、mode、entry_stage 与 "
            "typed_skip_basis_refs_by_stage），绝不能与 NextCycleProposal 同时出现或"
            "伪装成 outward transition。"
            f"{QUESTION_CONTENT_GUIDANCE}"
            "正式建题必须先经现有 AutonomousCreation 的 DeepFetch 了解当前研究现状，"
            "再按上述 Skill 调整候选并决定建题或在拒绝建题后改出终态 NextCycleProposal。"
            "若无需建题或路由至已有 Question，则直接返回终态 NextCycleProposal；"
            "NextCycleProposal 必须闭合 entry_stage 与 exact typed skip basis，"
            "且下一 Cycle 只能进入 idea、plan 或 reasoning，不能直接进入 bundle。"
            "继续实施前由 Plan 根据最新证据重新选择本轮工作；进入 plan 可复用已接纳 IdeaSet。"
            "source-current root/manual Question 的稳定 anchor ref 是其 question_ref，"
            "但 present/open 仍由 RG 独立接纳。进入 reasoning 时三个 skip basis 均为来源 "
            "ScientificOutcome；进入 plan 的 IdeaSet basis 不得用 ScientificOutcome 或 "
            "NoViableCandidate 冒充。"
            f"{_typed_skip_basis_prompt(request)}"
            "不得自称接纳内容、领域语义、创建 Question/Cycle、结束 "
            "Quest 或形成 StageCommit。科研证据的判断与引用按上述 Skill 完成。"
            "Provider 是此 managed root Session 内的研究执行角色，不得创建第二个顶层 "
            "supervisor 或 Session。"
            f"{lineage}\n"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"run_ref={request.run_ref}\n"
            f"attempt_ref={request.attempt_ref}\n"
            f"fence_ref={request.fence_ref}\n"
            f"cycle_ref={request.cycle_ref}\n"
            f"question_ref={request.question_ref}\n"
            f"quest_ref={request.quest_ref}\n"
            f"goal_revision_ref={request.goal_revision_ref}\n"
            "当前 Quest Goal 是本请求冻结的有效版本，可被新证据质疑；不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。\n"
            f"foreground_epoch={request.foreground_epoch}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            f"context_pack_hash={request.context_pack_hash}\n"
            f"accepted_question={canonical_json(request.accepted_question_content)}\n"
            f"provider_context_view={stage_context_json('reasoning', request.context_pack, context_pack_ref=request.context_pack_ref, context_pack_hash=request.context_pack_hash, rg_overview=request.rg_overview)}\n"
            "Additional exact sources are available through the authenticated stage context reader. "
            "The literature preview is not a citation limit: use source=literature_records "
            "to page the exact frozen revision and cite any verified record in that revision; "
            "the Owner checks actual cited record IDs, not preview membership."
        ) if request.native_session_ref is None else (
            stage_position_prompt(request, "reasoning") +
            "继续当前原生会话的 Reasoning 工作。处理本次反馈，交回完整候选。\n"
            f"{lineage}"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            "如缺少完成本次修正所需的材料，沿此冻结引用定向补读。\n"
        )
        schema = _reasoning_primary_output_schema(request)
        recovered = self._recover_replaced_stage_operation(
            request, stage="reasoning", schema=schema,
        )
        if recovered is None:
            output, session_ref, _primary_stdout = self._invoke_with_resident_mcp(
                request=request,
                operation_name="primary",
                prompt=prompt,
                schema=schema,
                native_session_ref=request.native_session_ref,
            )
        else:
            output, session_ref, _original_invocation = recovered
        if session_ref is None or not isinstance(output, dict):
            raise ReasoningSkillUnavailable("codex_reasoning_primary_invalid")
        output = self._assemble_provider_output(
            request, output, operation_name="primary", native_session_ref=session_ref
        )
        # Collaboration trace is advisory provenance.  The frozen Reasoning
        # artifact is accepted or rejected by its Stage contract below.
        draft = ReasoningSkillDraft(
            draft=output,
            primary_session_ref=session_ref,
            adapter_kind="codex_cli",
        )
        return draft

    @resource_preparation
    def finalize_draft(
        self,
        request: ReasoningSkillRequest,
        draft: ReasoningSkillDraft,
    ) -> ReasoningSkillResult | ReasoningAutonomousCheckpointResult:
        # Root policy organizes advisory review before returning a candidate.
        # This retained adapter seam validates/checkpoints that candidate; it
        # neither launches a review turn nor attests a review/approval event.
        _validate_request(request)
        if (
            not reasoning_bindings_compatible(request.runtime_binding, self.runtime_binding())
            or request.native_session_ref != draft.primary_session_ref
        ):
            raise ReasoningSkillUnavailable("reasoning_runtime_binding_drift")
        try:
            validate_reasoning_skill_draft(request, draft)
        except ReasoningContractError as error:
            raise ReasoningSkillUnavailable(error.args[0]) from error
        final_output = draft.draft
        if (
            draft.draft.get("schema_ref")
            == REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF
        ):
            checkpoint_result = ReasoningAutonomousCheckpointResult(
                primary_draft=draft.draft,
                reviewed_checkpoint=final_output,
                primary_session_ref=draft.primary_session_ref,
                review_mode="advisory_unobserved",
                reviewer_agent_ref=None,
                adapter_kind=draft.adapter_kind,
            )
            return checkpoint_result
        scientific_outcome = final_output.get("scientific_outcome")
        next_cycle = final_output.get("next_cycle_proposal")
        completion = final_output.get("candidate_completion")
        if (
            not isinstance(scientific_outcome, dict)
            or next_cycle is not None
            and not isinstance(next_cycle, dict)
            or completion is not None
            and not isinstance(completion, dict)
        ):
            # This is local validation of the persisted primary candidate.
            # No review transport exists to reconcile or seal.
            raise ReasoningContractError("reasoning_review_result_contract_invalid")
        result = ReasoningSkillResult(
            reviewed_draft=draft.draft,
            scientific_outcome=scientific_outcome,
            next_cycle_proposal=cast(dict[str, object] | None, next_cycle),
            candidate_completion=cast(dict[str, object] | None, completion),
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind=draft.adapter_kind,
        )
        return result

    def _previous_continuation_input(self, request: ReasoningSkillRequest) -> dict[str, object] | None:
        job_ref = request.continuation_predecessor_job_ref
        if job_ref is None or request.native_session_ref is None:
            return None
        directory = (self._workspace / "provider-operations"
                     / canonical_hash({"job_ref": job_ref}) / "autonomous-resume")
        try:
            _, key = self._transport_key()
            invocation = read_sealed_invocation(directory / "invocation.json", key=key)
            limits = operation_transport_limits(invocation)
            body = read_business_input(directory, invocation, limits)
            previous_request = body.get("request")
            if (invocation.get("job_ref") != job_ref
                    or invocation.get("operation_name") != "autonomous-resume"
                    or invocation.get("native_session_ref") != request.native_session_ref
                    or body.get("kind") != "reasoning_stage"
                    or not isinstance(previous_request, dict)
                    or any(previous_request.get(name) != getattr(request, name)
                           for name in ("root_session_ref", "run_ref", "context_pack_ref", "context_pack_hash"))):
                return None
            _verified_success_exit(directory, invocation_hash=canonical_hash(invocation))
            verify_native_session(
                read_spool_text(directory / "stdout.jsonl", limits.stream_max_bytes),
                expected=request.native_session_ref,
            )
            extra = body.get("extra")
            return extra if isinstance(extra, dict) else None
        except (OSError, ValueError, ReasoningSkillUnavailable):
            return None

    def decide_after_deepfetch(self, request: ReasoningSkillRequest, checkpoint: dict[str, object], facts: dict[str, object], summary: object) -> dict[str, object]:
        """Read the exact accepted summary in the original native Session."""
        _validate_request(request)
        if request.native_session_ref is None:
            raise ReasoningSkillUnavailable("reasoning_native_session_missing")
        final_schema = {"anyOf": [_reasoning_autonomous_checkpoint_schema(request), _reasoning_stage_output_schema(request), {"type": "null"}]}
        schema = {"type": "object", "additionalProperties": False,
            "properties": {"action": {"type": "string", "enum": ["create", "decline", "retry"]}, "final_output": final_schema},
            "required": ["action", "final_output"]}
        previous = self._previous_continuation_input(request)
        if previous is not None and "summary" not in previous:
            previous = None
        prompt = (
            "在原 Reasoning Session 中阅读下面精确 DeepFetch summary；当前 checkpoint 只是执行草稿，尚未接纳科学判断。继续评估已进入本次 DeepFetch 的唯一候选，保留其实际交接来源；候选可来自 Bundle 推荐或本根综合判断。依据摘要中的当前研究现状、已有题覆盖范围及后续可开展的研究，判断其是否值得独立追踪，可调整结论及拟题六字段，再决定是否创建，不扩为多个问题或轮流启动其余保留项。已有题足以承载且无需独立追踪，或独立价值不成立时选择 decline，检索完成本身不要求建题。委派独立子智能体审查后由你完成决定。create 返回修订后的完整 checkpoint；decline 返回普通最终 Reasoning output，不创建问题。若事实明确失败/取消且没有摘要，可 retry（final_output=null）或 decline，禁止伪造摘要。\n"
            if previous is None else "继续本次 DeepFetch summary 的决定，修正本次反馈并交回完整结果。\n"
        )
        feedback = (request.continuation_feedback if request.current_continuation_feedback is None
                    else request.current_continuation_feedback)
        prompt += "completion_feedback=" + canonical_json(list(feedback)) + "\n"
        materials = {"checkpoint": checkpoint, "facts": facts, "summary": summary}
        for name, value in materials.items():
            if previous is None or name not in previous or previous[name] != value:
                prompt += name + "=" + canonical_json(value) + "\n"
        recovered = self._recover_replaced_stage_operation(
            request,
            stage="reasoning",
            schema=schema,
            operation_name="autonomous-resume",
            extra=materials,
            replayable_attempts=request.replayable_continuation_attempts,
        )
        if recovered is None:
            decision, native_session, _stdout = self._invoke_with_resident_mcp(request=request, operation_name="autonomous-resume", prompt=prompt, schema=schema, native_session_ref=request.native_session_ref, operation_input=stage_operation_input(request, "reasoning", extra=materials))
        else:
            decision, native_session, _original_invocation = recovered
        if native_session != request.native_session_ref:
            raise ReasoningSkillUnavailable("codex_primary_session_changed")
        if isinstance(decision.get("final_output"), dict):
            decision["final_output"] = self._assemble_provider_output(
                request, decision["final_output"], operation_name="autonomous-resume", native_session_ref=native_session
            )
        try:
            validate_reasoning_deepfetch_decision(request, decision, facts)
        except (ReasoningContractError, ReasoningSkillContractError) as error:
            raise self._sealed_result_failure(job_ref=request.job_ref, operation_name="autonomous-resume", native_session_ref=request.native_session_ref, failure_code="reasoning_review_result_contract_invalid", detail_code=error.diagnostic, rejected_candidate=decision) from error
        return decision

    def resume_after_autonomous_creation(
        self,
        request: ReasoningSkillRequest,
        checkpoint: dict[str, object],
        creation_result: dict[str, object],
    ) -> ReasoningSkillResult:
        """Resume the same native Session after create_question is selectable."""

        _validate_request(request)
        if not reasoning_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise ReasoningSkillUnavailable("reasoning_runtime_binding_drift")
        try:
            validate_reasoning_autonomous_checkpoint(
                checkpoint,
                frozen_evidence_closure=list(request.frozen_evidence_closure),
                frozen_research_context=cast(
                    dict[str, object], request.context_pack["research_context"]
                ),
                historical_resolver=request.historical_evidence_resolver,
            )
        except ReasoningContractError as error:
            raise ReasoningSkillUnavailable(error.args[0]) from error
        if request.native_session_ref is None:
            raise ReasoningSkillUnavailable("reasoning_native_session_missing")
        lineage = _owner_rejection_prompt(request)
        previous = self._previous_continuation_input(request)
        if previous is not None and "creation_result" not in previous:
            previous = None
        if previous is not None:
            lineage = ""
        prompt = (
            "本回合是同一 Reasoning root/native Session 的 autonomous finalization phase。"
            "create_question 已返回 accepted QuestionAnchor、present/open facts 和真实 "
            "QuestionLiteratureRevision。结合新信息检查当前选择事实及已有成果。创建新问题"
            "与选择后继分别判断：下一 Cycle 可继续当前问题、其他已有问题或刚创建的问题，"
            "并重新选择有依据的入口。checkpoint 中的入口只是创建前设想。"
            "复用 creation_result 中摘要后已经接纳的 scientific_outcome，保留精确来源和证据。"
            "新资料可改变尚未提交的后继选择；后续 Cycle 再将其纳入新的证据与综合。"
            "形成一个 NextCycleProposal，或在已有完成依据充分时形成 CandidateCompletion。"
            "reviewed_draft 使用 exact checkpoint；直接返回已有 final_output 结构，"
            "由 Owner 接纳并创建后继 Cycle。\n"
            if previous is None else "继续 autonomous finalization，修正本次反馈并交回完整结果。\n"
        )
        feedback = (request.continuation_feedback if request.current_continuation_feedback is None
                    else request.current_continuation_feedback)
        prompt += f"{lineage}\ncompletion_feedback={canonical_json(list(feedback))}\n"
        materials = {"checkpoint": checkpoint, "creation_result": creation_result}
        for name, value in materials.items():
            if previous is None or name not in previous or previous[name] != value:
                prompt += name + "=" + canonical_json(value) + "\n"
        review_schema = _reasoning_review_response_schema(
            request, _reasoning_stage_output_schema(request)
        )
        recovered = self._recover_replaced_stage_operation(
            request,
            stage="reasoning",
            schema=review_schema,
            operation_name="autonomous-resume",
            extra=materials,
            replayable_attempts=request.replayable_continuation_attempts,
        )
        if recovered is None:
            reviewed, resumed_session, _stdout = self._invoke_with_resident_mcp(
                request=request,
                operation_name="autonomous-resume",
                prompt=prompt,
                schema=review_schema,
                native_session_ref=request.native_session_ref,
                operation_input=stage_operation_input(request, "reasoning", extra=materials),
            )
        else:
            reviewed, resumed_session, _original_invocation = recovered
        if (
            resumed_session != request.native_session_ref
            or set(reviewed)
            != {
                "schema_ref",
                "final_output",
            }
            or reviewed.get("schema_ref") != REASONING_REVIEW_SCHEMA_REF
            or not isinstance(reviewed.get("final_output"), dict)
        ):
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="autonomous-resume",
                native_session_ref=request.native_session_ref,
                failure_code="reasoning_review_result_contract_invalid",
                detail_code="codex_reasoning_review_invalid",
                rejected_candidate=reviewed,
            )
        final_output = cast(dict[str, object], reviewed["final_output"])
        final_output = self._assemble_provider_output(
            request, final_output, operation_name="autonomous-resume", native_session_ref=request.native_session_ref
        )
        outcome = final_output.get("scientific_outcome")
        next_cycle = final_output.get("next_cycle_proposal")
        completion = final_output.get("candidate_completion")
        if not isinstance(outcome, dict) or ((next_cycle is None) == (completion is None)):
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="autonomous-resume",
                native_session_ref=request.native_session_ref,
                failure_code="reasoning_review_result_contract_invalid",
                detail_code="codex_reasoning_review_invalid",
                rejected_candidate=reviewed,
            )
        result = ReasoningSkillResult(
            reviewed_draft=checkpoint,
            scientific_outcome=outcome,
            next_cycle_proposal=next_cycle,
            candidate_completion=completion,
            primary_session_ref=request.native_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind="codex_cli",
        )
        return result

    def execute(self, request: ReasoningSkillRequest) -> ReasoningSkillResult:
        draft = self.generate_draft(request)
        result = self.finalize_draft(
            replace(request, native_session_ref=draft.primary_session_ref),
            draft,
        )
        if isinstance(result, ReasoningAutonomousCheckpointResult):
            raise ReasoningSkillUnavailable("reasoning_autonomous_creation_pending")
        return result


def _validate_reasoning_operation_bindings(
    bindings: tuple[dict[str, object], ...],
    operation_ids: tuple[str, ...],
) -> None:
    by_id: dict[str, dict[str, object]] = {}
    expected_fields = {
        "semantic_operation_id",
        "operation_contract_version",
        "owning_module",
        "access_mode",
        "input_schema_hash",
        "output_schema_hash",
        "reconciliation_operation_id",
        "discovered_tool_name",
        "contract_documentation_hash",
    }
    for value in bindings:
        if (
            not isinstance(value, dict)
            or set(value) != expected_fields
            or not isinstance(value.get("semantic_operation_id"), str)
            or value.get("discovered_tool_name")
            != value.get("semantic_operation_id")
            or value.get("access_mode")
            not in {"read", "verify", "effect", "reconcile"}
            or not isinstance(value.get("contract_documentation_hash"), str)
            or len(value["contract_documentation_hash"]) != 64
            or any(character not in "0123456789abcdef" for character in value["contract_documentation_hash"])
        ):
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_operation_binding_invalid"
            )
        by_id[cast(str, value["semantic_operation_id"])] = value
    if [value.get("semantic_operation_id") for value in bindings] != list(
        operation_ids
    ) or len(by_id) != len(operation_ids):
        if _REASONING_CURRENTNESS_OPERATION_ID not in by_id:
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_currentness_unavailable"
            )
        raise ReasoningSkillUnavailable(
            "reasoning_semantic_mcp_operation_binding_invalid"
        )
    currentness = by_id.get(_REASONING_CURRENTNESS_OPERATION_ID)
    if currentness is None or currentness.get("access_mode") not in {
        "read",
        "verify",
    }:
        raise ReasoningSkillUnavailable(
            "reasoning_semantic_mcp_currentness_unavailable"
        )
    for operation_id, binding in by_id.items():
        if binding.get("access_mode") != "effect":
            continue
        reconciliation_id = binding.get("reconciliation_operation_id")
        reconciliation = (
            by_id.get(reconciliation_id)
            if isinstance(reconciliation_id, str)
            else None
        )
        if (
            reconciliation is None
            or reconciliation.get("access_mode") != "reconcile"
        ):
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_reconciliation_unavailable"
            )
        if operation_id == reconciliation_id:
            raise ReasoningSkillUnavailable(
                "reasoning_semantic_mcp_reconciliation_unavailable"
            )


@prepared_resource
def _reasoning_skill_resources() -> dict[str, str]:
    package = files("meta_research.skills.reasoning_stage")
    resources = (
        ("SKILL.md", package / "SKILL.md"),
        ("agents/openai.yaml", package / "agents" / "openai.yaml"),
        ("references/contract.md", package / "references" / "contract.md"),
        (
            "references/owner-operations.md",
            package / "references" / "owner-operations.md",
        ),
    )
    try:
        prepare_cycle_role_resources()
        return {
            **shared_reference_resources(),
            **{
                name: cycle_role_skill_text("reasoning") if name == "SKILL.md" else resource.read_text(encoding="utf-8")
                for name, resource in resources
            },
        }
    except (OSError, UnicodeError, ModuleNotFoundError) as error:
        raise ReasoningSkillUnavailable(
            "reasoning_skill_resource_unavailable"
        ) from error


def _reasoning_skill_instructions(
    request: ReasoningSkillRequest | None = None,
    *,
    binding_identity_root: str | None = None,
) -> str:
    return ("Role skill source: " + role_skill_source(
        "reasoning_stage", binding_identity_root=binding_identity_root)
            + "\n角色方法由 Harness 持续提供；按本次研究需要读取相对该文件的合同与参考。")


def _assemble_reasoning_output(
    request: ReasoningSkillRequest, output: dict[str, object]
) -> dict[str, object]:
    return assemble_reasoning_authoritative_metadata(
        output,
        frozen_research_context=cast(dict[str, object], request.context_pack["research_context"]),
    )


def _schema_template_request() -> ReasoningSkillRequest:
    context_pack: dict[str, object] = {
        "schema_ref": "meta-research/reasoning-context-pack/v1",
        "cycle_ref": "__cycle_ref__",
        "foreground_epoch": 1,
        "accepted_question_binding": {
            "question_ref": "__question_ref__",
            "quest_ref": "__quest_ref__",
        },
        "upstream_stage_closure": [
            {"stage": "idea", "commit_ref": "__idea_stage_commit_ref__"},
            {"stage": "plan", "commit_ref": "__plan_stage_commit_ref__"},
            {"stage": "bundle", "commit_ref": "__bundle_stage_commit_ref__"},
        ],
        "research_context": {
            "schema_ref": REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
            "cycle_ref": "__cycle_ref__",
            "question_ref": "__question_ref__",
            "quest_ref": "__quest_ref__",
            "goal_revision_ref": "__goal_revision_ref__",
            "quest_goal_revision": {
                "kind": "QuestGoalRevision",
                "quest_ref": "__quest_ref__",
                "goal_revision_ref": "__goal_revision_ref__",
            },
            "graph_binding": {
                "schema_ref": "meta-research/reasoning-graph-context/v1",
                "issuer": "research_graph",
                "quest_ref": "__quest_ref__",
                "question_ref": "__question_ref__",
                "graph_revision_ref": "__graph_revision_ref__",
                "active_question_refs": ["__question_ref__"],
                "parent_question_bindings": [],
                "prior_current_question_outcomes": [],
                "binding_ref": "__reasoning_graph_context_ref__",
                "binding_hash": "0" * 64,
            },
            "causal_context": {
                "target_commit_refs": [],
                "changed_axis_fact_refs": [],
                "held_fixed_fact_refs": [],
                "provenance_refs": [],
            },
            "upstream_stage_commit_refs": [
                "__idea_stage_commit_ref__",
                "__plan_stage_commit_ref__",
                "__bundle_stage_commit_ref__",
            ],
        },
    }
    return ReasoningSkillRequest(
        stage_request_ref="__stage_request_ref__",
        run_ref="__run_ref__",
        attempt_ref="__attempt_ref__",
        fence_ref="__fence_ref__",
        cycle_ref="__cycle_ref__",
        question_ref="__question_ref__",
        quest_ref="__quest_ref__",
        goal_revision_ref="__goal_revision_ref__",
        foreground_epoch=1,
        context_pack_ref="__context_pack_ref__",
        context_pack_hash=canonical_hash(context_pack),
        context_pack=context_pack,
        accepted_question_content={},
        frozen_evidence_closure=(),
        root_session_ref="__root_session_ref__",
        runtime_binding=ReasoningRuntimeBinding(
            packaged_skill_bundle_hash="0" * 64,
            instruction_set_hash="0" * 64,
            model_ref="__model_ref__",
            harness_adapter_ref="__harness_adapter_ref__",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        ),
    )


def _reasoning_stage_output_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    next_cycle = _next_cycle_proposal_schema(request)
    completion = _candidate_completion_schema(request)
    base_properties = {
        "schema_ref": {"const": REASONING_STAGE_OUTPUT_SCHEMA_REF},
        "scientific_outcome": _scientific_outcome_schema(request),
    }
    return {
        "anyOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    **base_properties,
                    "next_cycle_proposal": next_cycle,
                    "candidate_completion": {"type": "null"},
                },
                "required": [
                    *base_properties,
                    "next_cycle_proposal",
                    "candidate_completion",
                ],
            },
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    **base_properties,
                    "next_cycle_proposal": {"type": "null"},
                    "candidate_completion": completion,
                },
                "required": [
                    *base_properties,
                    "next_cycle_proposal",
                    "candidate_completion",
                ],
            },
        ]
    }


def _reasoning_primary_output_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    closed = _reasoning_stage_output_schema(request)
    autonomous = _reasoning_autonomous_checkpoint_schema(request)
    closed_variants = cast(list[dict[str, object]], closed["anyOf"])
    return {
        "oneOf": [
            *closed_variants,
            autonomous,
        ]
    }


def _reasoning_autonomous_checkpoint_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    text = {"type": "string", "minLength": 1}
    question_properties = {
        field: {
            "type": "string",
            "minLength": 1 if field in REQUIRED_QUESTION_FIELDS else 0,
            "maxLength": maximum,
        }
        for field, maximum in QUESTION_FIELD_MAX_LENGTHS.items()
    }
    source = _reasoning_source_properties(request)
    scope_base_properties = {
        "schema_ref": {"const": AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF},
        "kind": {"const": "AutonomousQuestionScope"},
        "creation_mode": {"const": "AutonomousCreation"},
        "mode": {"type": "string", "enum": ["new", "decompose"]},
        **source,
        "question_blueprint": {
            "type": "object",
            "additionalProperties": False,
            "properties": question_properties,
            "required": list(question_properties),
        },
        "parent_question_ref": {"anyOf": [text, {"type": "null"}]},
        "decomposition_basis_refs": {
            "type": "array",
            "uniqueItems": True,
            "items": text,
        },
        "is_authoritative": {"const": False},
    }
    if request.research_time_budget_revision not in (
        None,
        RESEARCH_TIME_BUDGET_UNKNOWN,
    ):
        scope_base_properties["research_time_basis"] = _research_time_basis_schema(
            request
        )
    scope_variants = [
        {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                **scope_base_properties,
                "entry_stage": {"const": entry_stage},
                "typed_skip_basis_refs_by_stage": _typed_skip_basis_schema(
                    entry_stage, text, enforce_stage_asset_patterns=False
                ),
            },
            "required": [
                *scope_base_properties,
                "entry_stage",
                "typed_skip_basis_refs_by_stage",
            ],
        }
        for entry_stage in REASONING_SUCCESSOR_ENTRY_STAGES
    ]
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "schema_ref": {
                "const": REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF
            },
            "scientific_outcome": _scientific_outcome_schema(request),
            "autonomous_scope": {"anyOf": scope_variants},
        },
        "required": ["schema_ref", "scientific_outcome", "autonomous_scope"],
    }


def _scientific_outcome_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    text = {"type": "string", "minLength": 1}
    # Exact source identity and kind/ref pairing are Owner-verified.
    # Keep the provider projection fixed-size so a valid large closure cannot
    # overflow Structured Outputs' aggregate enum/property limits.
    citation = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "kind": text,
            "ref": text,
            "finding": {
                "type": "string",
                "enum": [
                    "supporting",
                    "negative",
                    "partial",
                    "context",
                ],
            },
        },
        "required": ["kind", "ref", "finding"],
    }
    research_context = cast(
        dict[str, object], request.context_pack["research_context"]
    )
    graph = cast(dict[str, object], research_context["graph_binding"])
    text_array = {"type": "array", "items": text, "uniqueItems": True}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "schema_ref": {
                "const": SCIENTIFIC_OUTCOME_SCHEMA_REF
            },
            "kind": {"const": "ScientificOutcomeCandidate"},
            "outcome_ref": text,
            "stage_run_request_ref": {"const": request.stage_request_ref},
            "cycle_ref": {"const": request.cycle_ref},
            "question_ref": {"const": request.question_ref},
            "quest_ref": {"const": request.quest_ref},
            "goal_revision_ref": {"const": request.goal_revision_ref},
            "foreground_epoch": {"const": request.foreground_epoch},
            "disposition": {
                "type": "string",
                "enum": [
                    "affirmed",
                    "denied",
                    "uncertain",
                    "insufficient_evidence",
                ],
            },
            "claim": {"anyOf": [text, {"type": "null"}]},
            "evidence": {
                "type": "array",
                "uniqueItems": True,
                "items": citation,
            },
            "missing_evidence": {"type": "array", "items": text},
            "uncertainty_basis": {"type": "array", "items": text},
            "support_scope": {
                "type": "array", "items": text, "minItems": 1, "uniqueItems": True
            },
            "limitations": text_array,
            "causal_interpretation": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "attribution_basis_refs": {
                        "type": "array",
                        "items": text,
                        "uniqueItems": True,
                    },
                    "claim_scope": text,
                    "statement": text,
                    "sufficiency_rationale": text,
                    "confounders": text_array,
                },
                "required": [
                    "attribution_basis_refs", "claim_scope", "statement",
                    "sufficiency_rationale", "confounders",
                ],
            },
            "research_synthesis": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "cycle": {
                        "type": "object", "additionalProperties": False,
                        "properties": {"cycle_ref": {"const": request.cycle_ref}, "impact": text},
                        "required": ["cycle_ref", "impact"],
                    },
                    "current_question": {
                        "type": "object", "additionalProperties": False,
                        "properties": {
                            "question_ref": {"const": request.question_ref},
                            "progress": text,
                        },
                        "required": ["question_ref", "progress"],
                    },
                    "parent_questions": {
                        "type": "array",
                        "description": "Give each frozen parent Question its own impact and statement. question_ref associates the judgment with its subject; order is chosen by the system.",
                        "items": {
                            "type": "object", "additionalProperties": False,
                            "properties": {
                                "question_ref": text,
                                "impact": {"type": "string", "enum": ["material", "no_material", "unknown"]},
                                "statement": text,
                            },
                            "required": ["question_ref", "impact", "statement"],
                        },
                    },
                    "quest": {
                        "type": "object", "additionalProperties": False,
                        "properties": {
                            "quest_ref": {"const": request.quest_ref},
                            "goal_revision_ref": {"const": request.goal_revision_ref},
                            "graph_revision_ref": {"const": graph["graph_revision_ref"]},
                            "impact": text,
                        },
                        "required": ["quest_ref", "goal_revision_ref", "graph_revision_ref", "impact"],
                    },
                },
                "required": ["cycle", "current_question", "parent_questions", "quest"],
            },
            "is_authoritative": {"const": False},
            "notes": {"type": "string"},
        },
        "required": [
            "schema_ref",
            "kind",
            "outcome_ref",
            "stage_run_request_ref",
            "cycle_ref",
            "question_ref",
            "quest_ref",
            "goal_revision_ref",
            "foreground_epoch",
            "disposition",
            "claim",
            "evidence",
            "missing_evidence",
            "uncertainty_basis",
            "support_scope",
            "limitations",
            "causal_interpretation",
            "research_synthesis",
            "is_authoritative",
            "notes",
        ],
    }


def _reasoning_source_properties(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    text = {"type": "string", "minLength": 1}
    return {
        "source_quest_ref": {"const": request.quest_ref},
        "source_cycle_ref": {"const": request.cycle_ref},
        "source_reasoning_stage_run_request_ref": {
            "const": request.stage_request_ref
        },
        "source_scientific_outcome_ref": text,
        "source_question_ref": {"const": request.question_ref},
        "source_foreground_epoch": {"const": request.foreground_epoch},
    }


def _next_cycle_proposal_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    text = {"type": "string", "minLength": 1}
    base_properties = {
        "schema_ref": {"const": NEXT_CYCLE_PROPOSAL_SCHEMA_REF},
        "kind": {"const": "NextCycleProposal"},
        **_reasoning_source_properties(request),
        "cycle_focus": {"type": "string", "minLength": 1},
        "target_question_ref": {"type": "string", "minLength": 1},
        "target_question_anchor_ref": {"type": "string", "minLength": 1},
        "is_authoritative": {"const": False},
        **(
            {}
            if request.research_time_budget_revision == RESEARCH_TIME_BUDGET_UNKNOWN
            else {"research_time_basis": _research_time_basis_schema(request)}
        ),
    }
    return {
        "anyOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    **base_properties,
                    "entry_stage": {"const": entry_stage},
                    "typed_skip_basis_refs_by_stage": _typed_skip_basis_schema(
                        entry_stage, text, enforce_stage_asset_patterns=True
                    ),
                },
                "required": [
                    *base_properties,
                    "entry_stage",
                    "typed_skip_basis_refs_by_stage",
                ],
            }
            for entry_stage in REASONING_SUCCESSOR_ENTRY_STAGES
        ],
    }


_TYPED_SKIP_STAGE_PATTERNS = {
    "idea": "^idea_outcome_[A-Za-z0-9_-]+$",
    "plan": "^formal_plan_[A-Za-z0-9_-]+$",
}


def _typed_skip_basis_schema(
    entry_stage: str,
    text_schema: dict[str, object],
    *,
    enforce_stage_asset_patterns: bool = False,
) -> dict[str, object]:
    stage_order = ("idea", "plan", "bundle", "reasoning")
    skipped_stages = stage_order[: stage_order.index(entry_stage)]
    properties = {
        stage: {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {
                **text_schema,
                **(
                    {"pattern": _TYPED_SKIP_STAGE_PATTERNS[stage]}
                    if enforce_stage_asset_patterns
                    and entry_stage != "reasoning"
                    and stage in _TYPED_SKIP_STAGE_PATTERNS
                    else {}
                ),
            },
        }
        for stage in skipped_stages
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


def _typed_skip_basis_candidates(
    request: ReasoningSkillRequest,
) -> dict[str, tuple[str, ...]]:
    found: set[str] = set()
    authoritative_idea = False

    def add_idea(value: object) -> bool:
        if isinstance(value, str) and value.startswith("idea_outcome_"):
            found.add(value)
            return True
        return False

    typed_skip = request.context_pack.get("typed_skip_basis_refs_by_stage")
    if isinstance(typed_skip, dict):
        idea_refs = typed_skip.get("idea")
        if (
            isinstance(idea_refs, list)
            and len(idea_refs) == 1
            and add_idea(idea_refs[0])
        ):
            authoritative_idea = True

    closure = request.context_pack.get("upstream_stage_closure")
    if isinstance(closure, list) and not authoritative_idea:
        idea_commit_refs = {
            item["commit_ref"]
            for item in closure
            if isinstance(item, dict)
            and isinstance(item.get("stage"), str)
            and item["stage"].lower() == "idea"
            and isinstance(item.get("commit_ref"), str)
            and item["commit_ref"]
        }
        no_viable_candidate = any(
            isinstance(item, dict)
            and (
                (
                    isinstance(item.get("stage"), str)
                    and item["stage"].lower() == "idea"
                    and str(item.get("outcome_kind") or "").lower()
                    == "no_viable_candidate"
                )
                or item.get("basis_kind")
                == "upstream_no_viable_candidate_stage_commit"
                or (
                    isinstance(item.get("stage"), str)
                    and item["stage"].lower() in {"plan", "bundle"}
                    and str(item.get("disposition") or "").lower() == "skipped"
                    and item.get("basis_ref") in idea_commit_refs
                )
            )
            for item in closure
        )
        if not no_viable_candidate:
            for item in closure:
                if not isinstance(item, dict):
                    continue
                stage = item.get("stage")
                disposition = item.get("disposition")
                if (
                    isinstance(stage, str)
                    and stage.lower() == "idea"
                    and isinstance(disposition, str)
                    and disposition.lower() == "completed"
                ):
                    add_idea(item.get("outcome_ref"))

    accepted_idea = request.context_pack.get("accepted_idea_set_binding")
    if isinstance(accepted_idea, dict) and not authoritative_idea:
        if (
            str(accepted_idea.get("outcome_kind") or "").lower()
            != "no_viable_candidate"
        ):
            add_idea(accepted_idea.get("outcome_ref"))

    return {"idea": tuple(sorted(found))} if found else {}


def _typed_skip_basis_prompt(request: ReasoningSkillRequest) -> str:
    candidates = _typed_skip_basis_candidates(request)
    if not candidates:
        return (
            "typed_skip_basis_refs_by_stage 必须使用阶段结果的类型化引用。"
            "进入 plan 的 idea 依据只能是已接纳 IdeaSet 的 idea_outcome_*，"
            "不得填写 StageCommit、NoViableCandidate 或 ScientificOutcome 引用；"
            "进入 reasoning 时三个 skip basis 均为当前 Question 的 source_scientific_outcome_ref。\n"
        )
    return (
        "当前 Cycle 已冻结可复用的已接纳 IdeaSet typed skip basis 候选如下"
        "（仅用于 entry_stage='plan' 复用当前 Question 已接纳 IdeaSet 时逐字填写，"
        "切勿改填 StageCommit 或 NoViableCandidate 引用；若路由到其他已有 Question 或更早 Cycle，"
        "须填写目标 Question 已接纳 IdeaSet 对应的 idea_outcome_*）："
        + canonical_json(candidates)
        + "\n"
    )


def _candidate_completion_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    milestone_basis_refs = completion_milestone_basis_refs(request.context_pack)
    properties = {
        "schema_ref": {"const": CANDIDATE_COMPLETION_SCHEMA_REF},
        "kind": {"const": "CandidateCompletion"},
        **_reasoning_source_properties(request),
        "current_quest_ref": {"const": request.quest_ref},
        "current_goal_revision_ref": {"const": request.goal_revision_ref},
        "completion_milestone_basis_refs": {
            "type": "array",
            "minItems": len(milestone_basis_refs),
            "maxItems": len(milestone_basis_refs),
            "items": {"type": "string", "minLength": 1},
        },
        "rationale": {"type": "string", "minLength": 1},
        "is_authoritative": {"const": False},
        **(
            {}
            if request.research_time_budget_revision == RESEARCH_TIME_BUDGET_UNKNOWN
            else {"research_time_basis": _research_time_basis_schema(request)}
        ),
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": list(properties),
    }


def _research_time_basis_schema(
    request: ReasoningSkillRequest,
) -> dict[str, object]:
    """Require a structured budget snapshot on every live Reasoning route."""

    text = {"type": "string", "minLength": 1}
    nonnegative_number = {"type": "number", "minimum": 0}
    nullable_seconds = {"anyOf": [nonnegative_number, {"type": "null"}]}
    interval = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "start": nonnegative_number,
            "end": nonnegative_number,
            "reason": text,
        },
        "required": ["start", "end", "reason"],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "schema_ref": {"const": "meta-research/research-time-basis/v1"},
            "quest_ref": {"const": request.quest_ref},
            "budget_revision": {
                "type": "string",
                "pattern": "^[0-9a-f]{64}$",
            },
            "observed_at": nonnegative_number,
            "status": {
                "type": "string",
                "enum": [
                    "not_started",
                    "running",
                    "paused",
                    "stopped",
                    "completed",
                ],
            },
            "accuracy": {"type": "string", "enum": ["exact", "unknown"]},
            "used_seconds": nullable_seconds,
            "remaining_seconds": nullable_seconds,
            "overrun_seconds": nullable_seconds,
            "unknown_intervals": {
                "type": "array",
                "items": interval,
            },
            "decision": {
                "type": "string",
                "enum": [
                    "continue",
                    "pause",
                    "redirect",
                    "ask_human",
                    "complete",
                    "undetermined",
                ],
            },
            "decision_rationale": text,
        },
        "required": [
            "schema_ref",
            "quest_ref",
            "budget_revision",
            "observed_at",
            "status",
            "accuracy",
            "used_seconds",
            "remaining_seconds",
            "overrun_seconds",
            "unknown_intervals",
            "decision",
            "decision_rationale",
        ],
    }


def _reasoning_review_response_schema(request: ReasoningSkillRequest, final_output_schema: dict[str, object]) -> dict[str, object]:
    return {"type": "object", "additionalProperties": False, "properties": {"schema_ref": {"const": REASONING_REVIEW_SCHEMA_REF}, "final_output": final_output_schema}, "required": ["schema_ref", "final_output"]}
