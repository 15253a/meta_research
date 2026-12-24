from __future__ import annotations

from meta_research.root_resident_mcp import RootResidentMcpError

from meta_research.research_guidance import (
    BINDING_SKILLS_ROOT, SHARED_REFERENCE_PATHS, shared_reference_resources,
    cycle_role_skill_text, prepare_cycle_role_resources, role_skill_source,
)

from meta_research.context_presentation import (
    STAGE_CONTEXT_DELIVERY_GUIDANCE, stage_context_json, stage_position_prompt,
)
from meta_research.resource_preparation import resource_preparation, prepared_resource
from meta_research.native_guidance import native_guidance_operation

from meta_research.runtime_binding_compatibility import bundle_bindings_compatible

from dataclasses import dataclass, replace
import hashlib
import hmac
import json
import os
from importlib.resources import files
from pathlib import Path
import subprocess
from typing import Callable, Protocol, cast

from meta_research.bundle_contract import (
    BUNDLE_DISPATCH_DECISION_SCHEMA_REF,
    MAX_BUNDLE_TARGETS,
    TARGET_PLAN_REVIEW_SCHEMA_REF,
    TARGET_PLAN_SCHEMA_REF,
    BundleContractError,
    validate_bundle_context_pack,
    validate_dispatch_selection,
    validate_target_plan,
)
from meta_research.bundle_target_contract import (
    FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
    FORMAL_TARGET_CANDIDATE_SCHEMA_REF,
    MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF,
    NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF,
    PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF,
    ROLLING_STRATEGY_STATE_SCHEMA_REF,
    BundleTargetContractError,
    apply_strategy_update,
    completion_contract_hash,
    normalized_completion_contract_from_dict,
    rolling_strategy_state_from_dict,
    strategy_update_from_dict,
)
from meta_research.bundle_protocol import (
    BUNDLE_CANONICAL_INTEGER_MAX_ABS,
    BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
    BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES,
    BUNDLE_ROOT_MAX_NODES,
    BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
    TERMINAL_EXTERNAL_OUTCOMES,
)
from meta_research.codex_runtime import (
    CODEX_MODEL_REF,
    CODEX_REASONING_EFFORT_BINDING,
)
from meta_research.idea_skill import stage_operation_input, stage_replacement_prompt
from meta_research.idea_skill import (
    IdeaSkillUnavailable,
    ProviderTransportLimits,
    _CODEX_JSON_OBJECT_STRING_MARKER,
    _CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY,
    _CODEX_TRANSPORT_DECODE_FAILURE_KEY,
    _CODEX_TRANSPORT_DECODE_PATH_KEY,
    _DISABLED_CODEX_FEATURES,
    _compile_codex_output_schema,
    _codex_harness_manifest,
    _file_sha256,
    _shared_codex_adapter_source_hash,
)
from meta_research.harness import (
    FullConformanceBinding,
    HarnessAdmissionError,
    OPERATION_BINDING_V1,
    ResidentMcpChannel,
)
from meta_research.owners.agent_runtime import (
    BUNDLE_INBOX_CHECKPOINT_RECEIPT_KIND,
    BUNDLE_INBOX_CHECKPOINT_SCHEMA,
    BundleRuntimeBinding,
    validate_bundle_inbox_checkpoint_projection,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.plan_contract import MAX_PLAN_EXPERIMENT_BRIEFS
from meta_research.plan_skill import CodexPlanSkillAdapter
from meta_research.provider_supervisor import transport_key_hash
from meta_research.root_capabilities import merge_root_capability_bindings
BundleSkillContractError = BundleContractError
BundleSkillUnavailable = IdeaSkillUnavailable


class RecoverableBundleSkillCandidateError(BundleSkillContractError):
    """A completed Bundle candidate failed its content/result contract."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ) -> None:
        super().__init__(code if code is not None else message)
        self.code: str = code if code is not None else str(self)
        self.detail_path: str | None = detail_path
        self.diagnostic: str | None = (
            diagnostic
            if diagnostic is not None
            else (message if message != self.code else None)
        )


def _error_detail_fields(
    error: BaseException,
) -> tuple[str, str | None, str | None]:
    cause = error.__cause__
    raw_code = getattr(error, "code", None)
    if not isinstance(raw_code, str) or not raw_code.strip():
        cause_code = getattr(cause, "code", None)
        raw_code = (
            cause_code
            if isinstance(cause_code, str) and cause_code.strip()
            else str(error)
        )
    detail_path = getattr(error, "detail_path", None)
    if not (isinstance(detail_path, str) and detail_path.strip()):
        detail_path = getattr(cause, "detail_path", None)
    diagnostic = getattr(error, "diagnostic", None)
    if not (isinstance(diagnostic, str) and diagnostic.strip()):
        diagnostic = getattr(cause, "diagnostic", None)
    if not (isinstance(diagnostic, str) and diagnostic.strip()):
        feedback = getattr(error, "rejected_feedback", None) or getattr(
            cause, "rejected_feedback", None
        )
        if isinstance(feedback, (tuple, list)):
            joined = "; ".join(
                item.strip()
                for item in feedback
                if isinstance(item, str) and item.strip()
            )
            if joined:
                diagnostic = joined
    return (
        raw_code.strip(),
        detail_path.strip()
        if isinstance(detail_path, str) and detail_path.strip()
        else None,
        diagnostic.strip()
        if isinstance(diagnostic, str) and diagnostic.strip()
        else None,
    )


def _bundle_contract_error_from(
    error: BaseException,
    *,
    recoverable: bool = False,
) -> BundleSkillContractError:
    detail_code, detail_path, diagnostic = _error_detail_fields(error)
    if recoverable:
        return RecoverableBundleSkillCandidateError(
            detail_code,
            code=detail_code,
            detail_path=detail_path,
            diagnostic=diagnostic,
        )
    wrapped = BundleSkillContractError(detail_code)
    wrapped.code = detail_code
    wrapped.detail_path = detail_path
    wrapped.diagnostic = diagnostic
    return wrapped


def _extract_transport_decode_failure(
    output: object,
) -> tuple[str, str | None, str | None] | None:
    if not isinstance(output, dict):
        return None
    raw_code = output.get(_CODEX_TRANSPORT_DECODE_FAILURE_KEY)
    if not isinstance(raw_code, str) or not raw_code.strip():
        return None
    raw_path = (
        output.get(_CODEX_TRANSPORT_DECODE_PATH_KEY)
        or output.get("detail_path")
        or output.get("path")
    )
    raw_diag = (
        output.get(_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY)
        or output.get("diagnostic")
        or output.get("message")
        or output.get("reason")
    )
    return (
        raw_code.strip(),
        raw_path.strip() if isinstance(raw_path, str) and raw_path.strip() else None,
        raw_diag.strip() if isinstance(raw_diag, str) and raw_diag.strip() else None,
    )
BUNDLE_PROVIDER_TRANSPORT_LIMITS = ProviderTransportLimits(
    prompt_max_bytes=64 * 1024 * 1024,
    stream_max_bytes=64 * 1024 * 1024,
    result_max_bytes=16 * 1024 * 1024,
)
BUNDLE_TARGET_BATCH_PROMPT_MAX_BYTES = (
    BUNDLE_PROVIDER_TRANSPORT_LIMITS.prompt_max_bytes
)
_FULL_CONFORMANCE_CAPABILITY = "harness-operation-binding-v1"
_FULL_CONFORMANCE_MCP_PREFIX = "harness-operation-binding:semantic-mcp-"
_FULL_CONFORMANCE_RESOURCE_PREFIX = "harness-artifact:operation-binding-"


class BundleFullConformanceAuthority(Protocol):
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


def bind_bundle_runtime_to_full_conformance(
    binding: BundleRuntimeBinding,
    conformance: FullConformanceBinding,
    *,
    required_operation_ids: tuple[str, ...],
) -> BundleRuntimeBinding:
    """Freeze one operation-local Harness binding into Bundle AR admission.

    The operation is idempotent so both the Stage boundary and the production
    adapter can independently apply the same current binding without creating
    duplicate bindings.
    """

    _require_exact_bundle_operation_binding(
        conformance,
        required_operation_ids=required_operation_ids,
    )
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


def _require_exact_bundle_operation_binding(
    conformance: FullConformanceBinding,
    *,
    required_operation_ids: tuple[str, ...],
) -> None:
    """Reject diagnostic/global or cross-family evidence at production seams."""

    if type(conformance) is not FullConformanceBinding:
        raise BundleSkillUnavailable("bundle_runtime_binding_drift")
    digest_values = (
        conformance.contract_hash,
        conformance.semantic_mcp_catalog_hash,
        conformance.semantic_mcp_operation_bindings_hash,
    )
    if (
        not required_operation_ids
        or len(required_operation_ids) != len(set(required_operation_ids))
        or conformance.contract_ref != OPERATION_BINDING_V1
        or conformance.required_families != ("codex",)
        or conformance.required_capabilities != ("semantic_mcp",)
        or conformance.required_operation_ids != required_operation_ids
        or conformance.profile_receipts != ()
        or any(
            type(value) is not str
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
            for value in digest_values
        )
        or conformance.conformance_ref
        != "operation_binding_" + conformance.contract_hash[:48]
    ):
        raise BundleSkillUnavailable("bundle_runtime_binding_drift")


@dataclass(frozen=True)
class BundleSkillRequest:
    stage_request_ref: str
    run_ref: str
    attempt_ref: str
    fence_ref: str
    cycle_ref: str
    question_ref: str
    formal_plan_ref: str
    context_pack_ref: str
    context_pack_hash: str
    context_pack: dict[str, object]
    accepted_question_content: dict[str, object]
    plan_document: dict[str, object]
    root_session_ref: str
    runtime_binding: BundleRuntimeBinding
    inbox_checkpoint: dict[str, object]
    native_replacement_context: dict[str, object] | None = None
    native_session_ref: str | None = None
    predecessor_candidate_ref: str | None = None
    owner_rejection_receipt_ref: str | None = None
    owner_rejection_kind: str | None = None
    owner_feedback: tuple[str, ...] = ()
    job_ref: str | None = None
    provider_feedback: dict[str, object] | None = None
    replayable_primary_attempts: tuple[tuple[str, str, int], ...] = ()
    replayable_inbox_checkpoints: tuple[dict[str, object], ...] = ()
    rg_overview: dict[str, object] | None = None


@dataclass(frozen=True)
class BundleSkillDraft:
    draft: dict[str, object]
    primary_session_ref: str
    adapter_kind: str
    output_kind: str = "target_plan"


@dataclass(frozen=True)
class BundleSkillResult:
    reviewed_draft: dict[str, object]
    final_target_plan: dict[str, object]
    findings: tuple[dict[str, str], ...]
    dispositions: tuple[dict[str, str], ...]
    primary_session_ref: str
    review_mode: str
    reviewer_agent_ref: str | None
    adapter_kind: str
    output_kind: str = "target_plan"


@dataclass(frozen=True)
class BundleDispatchRequest:
    stage_request_ref: str
    cycle_ref: str
    run_ref: str
    attempt_ref: str
    fence_ref: str
    graph_ref: str
    generation: int
    frontier: tuple[dict[str, object], ...]
    state: dict[str, object]
    root_session_ref: str
    native_session_ref: str | None
    runtime_binding: BundleRuntimeBinding
    inbox_checkpoint: dict[str, object]
    cycle_position: dict[str, object]
    job_ref: str | None = None
    provider_feedback: dict[str, object] | None = None
    native_replacement_context: dict[str, object] | None = None
    quest_goal_revision: dict[str, object] | None = None
    replayable_continuation_attempts: tuple[tuple[str, str, int], ...] = ()
    replayable_inbox_checkpoints: tuple[dict[str, object], ...] = ()
    rg_overview: dict[str, object] | None = None


@dataclass(frozen=True)
class BundleDispatchResult:
    action: str
    selected_target_refs: tuple[str, ...]
    rationale: str
    native_session_ref: str
    adapter_kind: str
    replan_basis: dict[str, object] | None = None


@dataclass(frozen=True)
class BundleTargetBatchRequest:
    stage_request_ref: str
    cycle_ref: str
    run_ref: str
    attempt_ref: str
    fence_ref: str
    graph_ref: str
    formal_plan_ref: str
    context_pack_ref: str
    context_pack_hash: str
    plan_document: dict[str, object]
    initial_target_plan: dict[str, object]
    base_generation: int
    base_head_receipt: dict[str, object]
    current_targets: tuple[dict[str, object], ...]
    target_commits: tuple[dict[str, object], ...]
    root_session_ref: str
    native_session_ref: str | None
    runtime_binding: BundleRuntimeBinding
    inbox_checkpoint: dict[str, object]
    cycle_position: dict[str, object]
    job_ref: str | None = None
    provider_feedback: dict[str, object] | None = None
    native_replacement_context: dict[str, object] | None = None
    quest_goal_revision: dict[str, object] | None = None
    replayable_continuation_attempts: tuple[tuple[str, str, int], ...] = ()
    replayable_inbox_checkpoints: tuple[dict[str, object], ...] = ()
    rg_overview: dict[str, object] | None = None
    executed_brief_keys: tuple[str, ...] | None = None


@dataclass(frozen=True)
class BundleTargetBatchResult:
    strategy_update: dict[str, object] | None
    rationale: str
    native_session_ref: str
    adapter_kind: str
    action: str = "propose_targets"
    replan_basis: dict[str, object] | None = None


class BundleSkillProvider(Protocol):
    def runtime_binding(self) -> BundleRuntimeBinding: ...

    def generate_draft(self, request: BundleSkillRequest) -> BundleSkillDraft: ...

    def finalize_draft(
        self, request: BundleSkillRequest, draft: BundleSkillDraft
    ) -> BundleSkillResult: ...

    def execute(
        self, request: BundleSkillRequest
    ) -> BundleSkillResult: ...

    def schedule_targets(
        self, request: BundleDispatchRequest
    ) -> BundleDispatchResult: ...

    def propose_target_batch(
        self, request: BundleTargetBatchRequest
    ) -> BundleTargetBatchResult: ...


def validate_bundle_dispatch_result(
    request: BundleDispatchRequest, result: BundleDispatchResult
) -> str:
    checkpoint_hash = _validate_inbox_checkpoint_projection(
        request.inbox_checkpoint,
        run_ref=request.run_ref,
        attempt_ref=request.attempt_ref,
        fence_ref=request.fence_ref,
    )
    if (
        not request.stage_request_ref
        or not request.run_ref
        or not request.attempt_ref
        or not request.fence_ref
        or not request.graph_ref
        or not request.root_session_ref
        or isinstance(request.generation, bool)
        or request.generation < 1
        or len(request.frontier) > MAX_BUNDLE_TARGETS
        or any(not isinstance(item, dict) for item in request.frontier)
        or not isinstance(request.state, dict)
        or not _rolling_native_result_matches(request, result.native_session_ref)
        or not result.adapter_kind
        or not isinstance(result.rationale, str)
        or not result.rationale.strip()
        or len(result.rationale) > 1000
    ):
        raise BundleSkillContractError("bundle_dispatch_invalid")
    if result.action != "replan_required" and result.replan_basis is not None:
        raise BundleSkillContractError("bundle_dispatch_replan_basis_unexpected")
    if result.replan_basis is not None:
        from meta_research.bundle_batch_replan import validate_replan_basis

        try:
            validate_replan_basis(result.replan_basis)
        except (KeyError, TypeError, ValueError) as error:
            raise BundleSkillContractError(str(error)) from error
    try:
        validate_dispatch_selection(
            result.action, result.selected_target_refs, request.frontier, request.state
        )
    except BundleContractError as error:
        raise BundleSkillContractError(str(error)) from error
    return canonical_hash(
        {
            "schema_ref": BUNDLE_DISPATCH_DECISION_SCHEMA_REF,
            "stage_request_ref": request.stage_request_ref,
            "run_ref": request.run_ref,
            "attempt_ref": request.attempt_ref,
            "fence_ref": request.fence_ref,
            "root_session_ref": request.root_session_ref,
            "graph_ref": request.graph_ref,
            "generation": request.generation,
            "frontier_hash": canonical_hash(list(request.frontier)),
            "state_hash": canonical_hash(request.state),
            "inbox_checkpoint_ref": request.inbox_checkpoint["checkpoint_ref"],
            "inbox_checkpoint_hash": checkpoint_hash,
            "action": result.action,
            "selected_target_refs": list(result.selected_target_refs),
            "rationale": result.rationale,
            **(
                {"replan_basis": result.replan_basis}
                if result.replan_basis is not None
                else {}
            ),
            "native_session_ref": result.native_session_ref,
            "adapter_kind": result.adapter_kind,
        }
    )


def _bundle_dispatch_result_from_output(
    output: dict[str, object], native_session_ref: str | None,
) -> BundleDispatchResult:
    action = output.get("action")
    refs = output.get("selected_target_refs")
    rationale = output.get("rationale")
    replan_basis = output.get("replan_basis")
    if (
        native_session_ref is None
        or not isinstance(action, str)
        or not isinstance(refs, list)
        or not isinstance(rationale, str)
    ):
        raise BundleSkillContractError("codex_bundle_dispatch_invalid")
    return BundleDispatchResult(
        action=action,
        selected_target_refs=tuple(refs),
        rationale=rationale,
        native_session_ref=native_session_ref,
        adapter_kind="codex_cli",
        replan_basis=replan_basis if isinstance(replan_basis, dict) else None,
    )


def validate_bundle_target_batch_result(
    request: BundleTargetBatchRequest,
    result: BundleTargetBatchResult,
) -> str:
    checkpoint_hash = _validate_inbox_checkpoint_projection(
        request.inbox_checkpoint,
        run_ref=request.run_ref,
        attempt_ref=request.attempt_ref,
        fence_ref=request.fence_ref,
    )
    if (
        not request.stage_request_ref
        or not request.run_ref
        or not request.attempt_ref
        or not request.fence_ref
        or not request.graph_ref
        or not request.formal_plan_ref
        or not request.context_pack_ref
        or not request.root_session_ref
        or isinstance(request.base_generation, bool)
        or request.base_generation < 0
        or not _rolling_native_result_matches(request, result.native_session_ref)
        or not result.adapter_kind
        or result.action not in {"propose_targets", "close_bundle", "complete_bundle", "replan_required"}
        or not isinstance(result.rationale, str)
        or not result.rationale.strip()
        or len(result.rationale) > (4000 if result.action == "close_bundle" else 1000)
    ):
        raise BundleSkillContractError("bundle_target_batch_invalid")
    validate_target_plan(
        request.initial_target_plan,
        formal_plan_ref=request.formal_plan_ref,
        context_pack_ref=request.context_pack_ref,
        context_pack_hash=request.context_pack_hash,
        plan_document=request.plan_document,
    )
    completion_value = request.initial_target_plan.get("completion_contract")
    initial_update_value = request.initial_target_plan.get(
        "initial_strategy_update"
    )
    if not isinstance(completion_value, dict) or not isinstance(
        initial_update_value, dict
    ):
        raise BundleSkillContractError("bundle_target_batch_invalid")
    try:
        completion = normalized_completion_contract_from_dict(
            completion_value,
            plan_document=request.plan_document,
        )
        initial_update = strategy_update_from_dict(
            initial_update_value,
            completion_contract=completion,
        )
    except BundleTargetContractError as error:
        raise _bundle_contract_error_from(error) from error
    current_specs: list[dict[str, object]] = []
    label_by_target_ref: dict[str, str] = {}
    for current in request.current_targets:
        spec = current.get("spec") if isinstance(current, dict) else None
        target_ref = current.get("target_ref") if isinstance(current, dict) else None
        if not isinstance(spec, dict) or not isinstance(target_ref, str):
            raise BundleSkillContractError("bundle_target_batch_invalid")
        current_specs.append(cast(dict[str, object], spec))
        candidate_value = spec.get("candidate")
        label = (
            candidate_value.get("local_label")
            if isinstance(candidate_value, dict)
            else None
        )
        if not isinstance(label, str) or target_ref in label_by_target_ref:
            raise BundleSkillContractError("bundle_target_batch_invalid")
        label_by_target_ref[target_ref] = label
    initial_candidates = initial_update_value.get("candidates")
    if (
        not isinstance(initial_candidates, list)
        or len(current_specs) < len(initial_candidates)
        or current_specs[: len(initial_candidates)] != initial_candidates
    ):
        raise BundleSkillContractError("bundle_target_batch_history_drift")
    if result.action == "replan_required":
        from meta_research.bundle_batch_replan import validate_replan_basis

        if result.strategy_update is not None or len(result.rationale) > 1000:
            raise BundleSkillContractError("bundle_batch_replan_invalid")
        try:
            validate_replan_basis(result.replan_basis)
        except (KeyError, TypeError, ValueError) as error:
            raise BundleSkillContractError(str(error)) from error
        return canonical_hash({
            "schema_ref": "meta-research/bundle-target-batch-replan/v1",
            "graph_ref": request.graph_ref, "base_generation": request.base_generation,
            "base_head_receipt": request.base_head_receipt,
            "root_session_ref": request.root_session_ref,
            "inbox_checkpoint_ref": request.inbox_checkpoint["checkpoint_ref"],
            "inbox_checkpoint_hash": checkpoint_hash,
            "action": result.action, "replan_basis": result.replan_basis,
            "rationale": result.rationale, "native_session_ref": result.native_session_ref,
            "adapter_kind": result.adapter_kind,
        })
    if not isinstance(result.strategy_update, dict):
        raise BundleSkillContractError("bundle_target_batch_invalid")
    if result.replan_basis is not None:
        raise BundleSkillContractError(
            "bundle_complete_bundle_replan_basis_not_null"
            if result.action == "complete_bundle"
            else "bundle_propose_targets_replan_basis_not_null"
        )
    if result.action == "complete_bundle":
        if result.strategy_update.get("candidates"):
            raise BundleSkillContractError("bundle_complete_bundle_candidates_not_empty")
        if result.strategy_update.get("strategy_complete") is not True:
            raise BundleSkillContractError("bundle_target_batch_invalid")
    current_state_document = {
        "schema_ref": ROLLING_STRATEGY_STATE_SCHEMA_REF,
        "completion_contract_hash": completion_contract_hash(completion),
        "revision": request.base_generation + 1,
        "candidates": current_specs,
        "strategy_complete": False,
    }
    try:
        state = rolling_strategy_state_from_dict(
            current_state_document,
            completion_contract=completion,
        )
        update = strategy_update_from_dict(
            result.strategy_update,
            completion_contract=completion,
        )
        if update.update.revision != state.strategy.revision + 1:
            raise BundleTargetContractError("strategy_revision_not_monotonic")
        committed_target_refs = {
            commit.get("target_ref")
            for commit in request.target_commits
            if isinstance(commit, dict)
            and isinstance(commit.get("target_ref"), str)
        }
        accepted_labels = frozenset(
            label
            for target_ref, label in label_by_target_ref.items()
            if target_ref in committed_target_refs
        )
        apply_strategy_update(
            state,
            update,
            completion_contract=completion,
            accepted_labels=accepted_labels,
        )
    except BundleTargetContractError as error:
        raise _bundle_contract_error_from(error) from error
    return canonical_hash(
        {
            "schema_ref": "meta-research/bundle-target-batch-result/v2",
            "graph_ref": request.graph_ref,
            "base_generation": request.base_generation,
            "base_head_receipt": request.base_head_receipt,
            "root_session_ref": request.root_session_ref,
            "inbox_checkpoint_ref": request.inbox_checkpoint["checkpoint_ref"],
            "inbox_checkpoint_hash": checkpoint_hash,
            "strategy_update": result.strategy_update,
            "rationale": result.rationale,
            **(
                {"replan_basis": result.replan_basis}
                if result.replan_basis is not None
                else {}
            ),
            "native_session_ref": result.native_session_ref,
            "adapter_kind": result.adapter_kind,
        }
    )


def _validate_primary_replan_required(document: object) -> str:
    from meta_research.bundle_batch_replan import validate_replan_basis

    if (
        not isinstance(document, dict)
        or set(document) != {"rationale", "replan_basis"}
        or not isinstance(document.get("rationale"), str)
        or not document["rationale"].strip()
        or len(document["rationale"]) > 1000
    ):
        raise BundleSkillContractError("bundle_primary_replan_invalid")
    try:
        validate_replan_basis(document["replan_basis"])
    except (KeyError, TypeError, ValueError) as error:
        raise BundleSkillContractError(str(error)) from error
    return canonical_hash(document)


def validate_bundle_skill_draft(
    request: BundleSkillRequest, result: BundleSkillDraft
) -> str:
    _validate_request(request)
    _validate_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=None,
        adapter_kind=result.adapter_kind,
    )
    try:
        if result.output_kind == "target_plan":
            return validate_target_plan(
                result.draft,
                formal_plan_ref=request.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                plan_document=request.plan_document,
            )
        if result.output_kind == "replan_required":
            return _validate_primary_replan_required(result.draft)
        if result.output_kind == "close_bundle":
            return canonical_hash(result.draft)
        raise BundleSkillContractError("bundle_skill_output_kind_invalid")
    except OwnerConflict as error:
        raise _bundle_contract_error_from(error, recoverable=True) from error
    except BundleSkillContractError as error:
        raise _bundle_contract_error_from(error, recoverable=True) from error


def validate_bundle_skill_result(
    request: BundleSkillRequest, result: BundleSkillResult
) -> tuple[str, str, str]:
    _validate_request(request)
    _validate_identity(
        request,
        primary_session_ref=result.primary_session_ref,
        reviewer_agent_ref=None,
        adapter_kind=result.adapter_kind,
    )
    try:
        if (
            result.review_mode != "advisory_unobserved"
            or result.reviewer_agent_ref is not None
            or result.findings != ()
            or result.dispositions != ()
            or result.final_target_plan != result.reviewed_draft
        ):
            raise BundleSkillContractError("bundle_advisory_review_invalid")
        if result.output_kind == "replan_required":
            draft_hash = _validate_primary_replan_required(result.reviewed_draft)
            final_hash = draft_hash
        elif result.output_kind == "close_bundle":
            draft_hash = canonical_hash(result.reviewed_draft)
            final_hash = draft_hash
        elif result.output_kind == "target_plan":
            draft_hash = validate_target_plan(
                result.reviewed_draft,
                formal_plan_ref=request.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                plan_document=request.plan_document,
            )
            final_hash = validate_target_plan(
                result.final_target_plan,
                formal_plan_ref=request.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
                plan_document=request.plan_document,
            )
        else:
            raise BundleSkillContractError("bundle_skill_output_kind_invalid")
        review = review_record(
            result, draft_hash=draft_hash, final_target_plan_hash=final_hash
        )
        review_hash = canonical_hash(review)
    except BundleSkillContractError as error:
        raise _bundle_contract_error_from(error, recoverable=True) from error
    return draft_hash, final_hash, review_hash


def review_record(
    result: BundleSkillResult,
    *,
    draft_hash: str,
    final_target_plan_hash: str,
) -> dict[str, object]:
    replan_anchor = (
        result.output_kind == "replan_required"
        and isinstance(result.reviewed_draft, dict)
        and set(result.reviewed_draft) == {"rationale", "replan_basis"}
        and isinstance(result.final_target_plan, dict)
        and isinstance(result.final_target_plan.get("initial_strategy_update"), dict)
        and result.final_target_plan["initial_strategy_update"].get("candidates") == []
        and result.final_target_plan["initial_strategy_update"].get("strategy_complete") is True
    )
    if (
        result.review_mode != "advisory_unobserved"
        or result.reviewer_agent_ref is not None
        or result.findings != ()
        or result.dispositions != ()
        or (not replan_anchor and result.final_target_plan != result.reviewed_draft)
        or draft_hash != canonical_hash(result.reviewed_draft)
        or final_target_plan_hash != canonical_hash(result.final_target_plan)
    ):
        raise BundleSkillContractError("bundle_advisory_review_invalid")
    return {
        "schema_ref": TARGET_PLAN_REVIEW_SCHEMA_REF,
        "review_mode": "advisory_unobserved",
        "reviewer_agent_ref": None,
        "reviewed_draft_hash": draft_hash,
        "findings": [],
        "dispositions": [],
        "final_target_plan_hash": final_target_plan_hash,
        "independent": False,
        "advisory_only": True,
    }


def _validate_request(request: BundleSkillRequest) -> None:
    for value in (
        request.stage_request_ref,
        request.run_ref,
        request.attempt_ref,
        request.fence_ref,
        request.cycle_ref,
        request.question_ref,
        request.formal_plan_ref,
        request.context_pack_ref,
        request.root_session_ref,
    ):
        if not isinstance(value, str) or not value:
            raise BundleSkillContractError("bundle_skill_request_invalid")
    if canonical_hash(request.context_pack) != request.context_pack_hash:
        raise BundleSkillContractError("context_pack_hash_mismatch")
    _validate_inbox_checkpoint_projection(
        request.inbox_checkpoint,
        run_ref=request.run_ref,
        attempt_ref=request.attempt_ref,
        fence_ref=request.fence_ref,
    )
    feedback_revision = request.predecessor_candidate_ref is not None
    if feedback_revision != (request.owner_rejection_receipt_ref is not None) or (
        feedback_revision != (request.owner_rejection_kind is not None)
    ):
        raise BundleSkillContractError("owner_feedback_lineage_incomplete")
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
        ):
            raise BundleSkillContractError("owner_feedback_invalid")
    elif type(request.owner_feedback) is not tuple or request.owner_feedback:
        raise BundleSkillContractError("owner_feedback_without_rejection")
    question = request.context_pack.get("accepted_question_binding")
    formal_plan = request.context_pack.get("accepted_formal_plan_binding")
    if not isinstance(question, dict) or not isinstance(formal_plan, dict):
        raise BundleSkillContractError("bundle_context_pack_invalid")
    if canonical_hash(request.accepted_question_content) != question.get("content_hash"):
        raise BundleSkillContractError("accepted_question_content_mismatch")
    plan = validate_bundle_context_pack(
        request.context_pack,
        cycle_ref=request.cycle_ref,
        accepted_question_binding=cast(dict[str, object], question),
        accepted_formal_plan_binding=cast(dict[str, object], formal_plan),
    )
    if (
        question.get("question_ref") != request.question_ref
        or formal_plan.get("formal_plan_ref") != request.formal_plan_ref
        or plan != request.plan_document
        or plan.get("bundle_disposition") != "work_required"
    ):
        raise BundleSkillContractError("bundle_skill_request_binding_mismatch")


def _validate_inbox_checkpoint_projection(
    value: object,
    *,
    run_ref: str,
    attempt_ref: str,
    fence_ref: str,
) -> str:
    try:
        return validate_bundle_inbox_checkpoint_projection(
            value,
            run_ref=run_ref,
            attempt_ref=attempt_ref,
            fence_ref=fence_ref,
        )
    except OwnerConflict as error:
        raise BundleSkillContractError(error.code) from error


def _validate_identity(
    request: BundleSkillRequest,
    *,
    primary_session_ref: str,
    reviewer_agent_ref: str | None,
    adapter_kind: str,
) -> None:
    if (
        not primary_session_ref
        or not adapter_kind
        or primary_session_ref == request.root_session_ref
        or (
            request.native_session_ref is not None
            and request.native_session_ref != primary_session_ref
        )
        or reviewer_agent_ref is not None
        and not reviewer_agent_ref
    ):
        raise BundleSkillContractError("bundle_skill_session_invalid")


def _owner_rejection_prompt(request: BundleSkillRequest) -> str:
    if not request.owner_feedback:
        return ""
    if request.owner_rejection_kind == "domain":
        instruction = (
            "这是 RG domain rejection 后在同一 Root/native Session 中的新 Attempt。"
            "请结合正式 feedback 与实际研究判断作出修改或说明后重交。"
        )
    else:
        instruction = (
            "这是 Owner structured-completion rejection 后在同一 Root/native Session "
            "中的新 Attempt。请修正被拒绝的表达并逐条处理正式 feedback。"
        )
    return (
        f"\n{instruction}\n"
        f"predecessor_candidate_ref={request.predecessor_candidate_ref}\n"
        f"owner_rejection_receipt_ref={request.owner_rejection_receipt_ref}\n"
        f"owner_rejection_kind={request.owner_rejection_kind}\n"
        f"owner_feedback={canonical_json(list(request.owner_feedback))}\n"
    )


class CodexBundleSkillAdapter(CodexPlanSkillAdapter):
    _root_agent_kind = "bundle"
    """Production Bundle adapter using one managed native root Session."""

    _provider_transport_limits = BUNDLE_PROVIDER_TRANSPORT_LIMITS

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
            BundleFullConformanceAuthority | None
        ) = None
        self._batch_plan_reader = None
        self._batch_source_readers = None

    def bind_batch_plan_reader(self, reader) -> None:
        self._batch_plan_reader = reader

    def bind_batch_source_readers(self, reader) -> None:
        self._batch_source_readers = reader

    def _delivered_bundle_records(self, request, operation_name):
        from meta_research.bundle_batch_view import bundle_record_hash
        from meta_research.sealed_provider_operations import completed_native_inputs

        delivered = {"current_targets": set(), "target_commits": set()}
        if not request.native_session_ref or request.native_replacement_context is not None:
            return delivered
        directory = (self._workspace / "provider-operations"
                     / canonical_hash({"job_ref": request.job_ref}) / operation_name)
        if (directory / "invocation.json").exists():
            return delivered
        versions = {field: {} for field in delivered}
        shown = {field: set() for field in delivered}
        _, key = self._transport_key()
        identity = _rolling_operation_identity(request)
        for _, business, prompt in completed_native_inputs(
                self._workspace, request.native_session_ref, key=key, exclude_directory=directory):
            if not isinstance(business, dict) or business.get("kind") not in {
                    "bundle_dispatch", "bundle_target_batch"}:
                continue
            prior = business.get("identity", {})
            if not isinstance(prior, dict) or any(prior.get(name) != identity.get(name) for name in (
                    "stage_request_ref", "run_ref", "root_session_ref", "graph_ref")):
                continue
            fields = business.get("request", {})
            is_dispatch = business["kind"] == "bundle_dispatch"
            prefix = "frontier=" if is_dispatch else "batch_context="
            lines = [line[len(prefix):] for line in prompt.splitlines() if line.startswith(prefix)]
            if len(lines) != 1:
                continue
            try:
                view = json.loads(lines[0])
                if is_dispatch:
                    view = {"current_targets": view}
                    fields = {"current_targets": fields["frontier"]}
                for field, ref_key in (("current_targets", "target_ref"), ("target_commits", "commit_ref")):
                    records = fields.get(field, [])
                    presented = view.get(field, [])
                    if not isinstance(records, list) or not isinstance(presented, list):
                        continue
                    hashes = set()
                    for record in records:
                        digest = bundle_record_hash(record, field)
                        hashes.add(digest)
                        versions[field].setdefault(record[ref_key], set()).add(digest)
                    for record in presented:
                        digest = bundle_record_hash(record, field)
                        if digest in hashes:
                            shown[field].add(digest)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        for field in delivered:
            delivered[field] = {next(iter(hashes)) for hashes in versions[field].values()
                                if len(hashes) == 1 and hashes.issubset(shown[field])}
        return delivered

    def _quest_goal_already_delivered(
        self,
        request: BundleDispatchRequest | BundleTargetBatchRequest,
        operation_name: str,
    ) -> bool:
        from meta_research.sealed_provider_operations import completed_native_inputs

        if (
            request.quest_goal_revision is None
            or not request.native_session_ref
            or request.native_replacement_context is not None
            or not (self._workspace / "provider-operations").is_dir()
        ):
            return False
        directory = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": request.job_ref})
            / operation_name
        )
        _, key = self._transport_key()
        identity = _rolling_operation_identity(request)
        expected_goal_line = f"冻结 Quest Goal={canonical_json(request.quest_goal_revision)}"
        for _, business, prompt in completed_native_inputs(
            self._workspace,
            request.native_session_ref,
            key=key,
            exclude_directory=directory,
        ):
            if not isinstance(business, dict):
                continue
            kind = business.get("kind")
            if kind in {"bundle_dispatch", "bundle_target_batch"}:
                prior = business.get("identity", {})
                if not isinstance(prior, dict) or any(
                    prior.get(name) != identity.get(name)
                    for name in (
                        "stage_request_ref",
                        "run_ref",
                        "root_session_ref",
                        "graph_ref",
                    )
                ):
                    continue
                if expected_goal_line in prompt.splitlines():
                    return True
            elif kind == "bundle_stage":
                prior_req = business.get("request", {})
                if not isinstance(prior_req, dict) or any(
                    prior_req.get(name) != getattr(request, name)
                    for name in ("stage_request_ref", "run_ref", "root_session_ref")
                ):
                    continue
                for line in prompt.splitlines():
                    if not line.startswith("provider_context_view="):
                        continue
                    try:
                        view = json.loads(line[len("provider_context_view=") :])
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(view, dict):
                        continue
                    sections = view.get("sections")
                    if (
                        isinstance(sections, dict)
                        and sections.get("quest_goal_revision")
                        == request.quest_goal_revision
                    ):
                        return True
        return False

    def _rolling_goal_prompt_section(
        self,
        request: BundleDispatchRequest | BundleTargetBatchRequest,
        operation_name: str,
        *,
        absent_guidance: str,
    ) -> str:
        guidance = ""
        if request.native_session_ref is None:
            guidance = (
                "当前 Quest Goal 是本请求冻结的有效版本，可被新证据质疑；"
                "不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。\n"
                if request.quest_goal_revision is not None
                else absent_guidance + "\n"
            )
        if request.quest_goal_revision is None:
            return guidance
        if self._quest_goal_already_delivered(request, operation_name):
            return guidance
        return (
            guidance
            + f"冻结 Quest Goal={canonical_json(request.quest_goal_revision)}\n"
        )

    def _operation_output_schema(self, schema, job_ref, operation_name):
        from meta_research.sealed_provider_operations import read_sealed_invocation
        if job_ref is not None:
            path = (self._workspace / "provider-operations" / canonical_hash({"job_ref": job_ref})
                    / operation_name / "invocation.json")
            if path.exists():
                _, key = self._transport_key()
                sealed = read_sealed_invocation(path, key=key)
                if sealed.get("output_schema_hash") == canonical_hash(_compile_codex_output_schema(schema)):
                    return schema
                raise BundleSkillUnavailable("codex_operation_identity_conflict")
        return schema

    def bind_full_conformance_authority(
        self, authority: BundleFullConformanceAuthority
    ) -> None:
        if (
            self._full_conformance_authority is not None
            and self._full_conformance_authority is not authority
        ):
            raise BundleSkillUnavailable(
                "bundle_harness_conformance_authority_conflict"
            )
        self.bind_resident_mcp_authority(authority)
        self._full_conformance_authority = authority


    def _bundle_semantic_operation_ids(self) -> tuple[str, ...]:
        try:
            from meta_research.semantic_owner_gateway import (
                BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
            )
        except (ImportError, AttributeError) as error:
            raise BundleSkillUnavailable(
                "bundle_semantic_mcp_catalog_unavailable"
            ) from error
        operation_ids = tuple(BUNDLE_ROOT_SEMANTIC_OPERATION_IDS)
        if not operation_ids or len(operation_ids) != len(set(operation_ids)):
            raise BundleSkillUnavailable("bundle_semantic_mcp_catalog_unavailable")
        return operation_ids


    @resource_preparation
    @native_guidance_operation
    def _invoke_with_resident_mcp(
        self,
        *,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        runtime_binding: BundleRuntimeBinding,
        operation_name: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        job_ref: str | None,
        operation_input: dict[str, object] | None = None,
        inline_guidance: bool = False,
    ) -> tuple[dict[str, object], str | None, str]:
        schema = self._operation_output_schema(schema, job_ref, operation_name)
        prompt, guidance_binding = self._prepare_stage_guidance(
            run_ref=run_ref, attempt_ref=attempt_ref, root_session_ref=root_session_ref,
            fence_ref=fence_ref, runtime_binding_hash=canonical_hash(runtime_binding.as_dict()),
            job_ref=job_ref, operation_name=operation_name, prompt=prompt,
            include_body=inline_guidance,
            include_direction=native_session_ref is None,
            native_session_ref=native_session_ref,
        )
        authority = self._full_conformance_authority
        if authority is None or self._root_resident_mcp.endpoint_url is None:
            raise BundleSkillUnavailable("bundle_semantic_mcp_unavailable")
        operation_ids = self._bundle_semantic_operation_ids()
        # The bearer belongs to this exact operation tree. Root reconnects and
        # native children may use its catalog; Owner/currentness checks remain
        # bound to the admitted Bundle scope.
        try:
            conformance = authority.require_operation_binding(
                harness_family="codex",
                required_operation_ids=operation_ids,
                required_capabilities=("semantic_mcp",),
            )
        except HarnessAdmissionError as error:
            raise BundleSkillUnavailable(
                error.code,
                upstream_classification=error.upstream_classification,
            ) from error
        rebound = bind_bundle_runtime_to_full_conformance(
            self._base_runtime_binding(),
            conformance,
            required_operation_ids=operation_ids,
        )
        if not bundle_bindings_compatible(rebound, runtime_binding):
            raise BundleSkillUnavailable("bundle_runtime_binding_drift")
        try:
            channel_key, access = self._root_resident_mcp.acquire(
                run_ref=run_ref, attempt_ref=attempt_ref, root_session_ref=root_session_ref,
                fence_ref=fence_ref, capability_binding_hash=canonical_hash(runtime_binding.as_dict()),
                phase=operation_name, job_ref=job_ref, guidance_binding=guidance_binding,
                revoke_on_failure=True,
            )
        except RootResidentMcpError as error:
            raise BundleSkillUnavailable(error.code) from error
        pending = False
        try:
            result = self._invoke(
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=job_ref,
                mcp_url=access.url,
                mcp_token=access.token,
                mcp_scope_binding_hash=access.scope_binding_hash,
                authorized_operation_ids=operation_ids,
                run_ref=run_ref,
                **({} if guidance_binding is None else {"guidance_binding": guidance_binding}),
                workspace_binding=access.workspace_binding,
                operation_input=operation_input,
            )
        except BundleSkillUnavailable as error:
            pending = error.code == "codex_operation_reconciliation_pending"
            raise
        finally:
            if not pending:
                try:
                    self._root_resident_mcp.revoke(channel_key)
                except RootResidentMcpError as error:
                    raise BundleSkillUnavailable(error.code) from error
        return result


    def _is_reconciliation_operation_name(self, operation_name: str) -> bool:
        dynamic_generation = next(
            (
                operation_name.removeprefix(prefix)
                for prefix in ("dispatch-", "target-batch-")
                if operation_name.startswith(prefix)
            ),
            "",
        )
        return super()._is_reconciliation_operation_name(operation_name) or (
            bool(dynamic_generation)
            and dynamic_generation.isascii()
            and dynamic_generation.isdigit()
            and dynamic_generation[0] != "0"
        )

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name == "primary":
            return "bundle_primary_result_contract_invalid"
        if self._is_reconciliation_operation_name(operation_name):
            return "bundle_review_result_contract_invalid"
        raise BundleSkillUnavailable("codex_operation_spool_invalid")

    def _terminal_contract_checkpoint(self, *, marker, operation_name, failure_code,
            detail_code, verified_native_session_ref, detail_path: str | None = None,
            diagnostic: str | None = None):
        try:
            checkpoint = super()._terminal_contract_checkpoint(
                marker=marker,
                operation_name=operation_name,
                failure_code=failure_code,
                detail_code=detail_code,
                verified_native_session_ref=verified_native_session_ref,
                detail_path=detail_path,
                diagnostic=diagnostic,
            )
        except TypeError:
            checkpoint = super()._terminal_contract_checkpoint(
                marker=marker,
                operation_name=operation_name,
                failure_code=failure_code,
                detail_code=detail_code,
                verified_native_session_ref=verified_native_session_ref,
                detail_path=detail_path,
            )
        if (operation_name.startswith(("dispatch-", "target-batch-"))
                and self._is_reconciliation_operation_name(operation_name)
                and isinstance(verified_native_session_ref, str) and verified_native_session_ref):
            return {**checkpoint, "schema_ref": "meta-research/provider-native-contract-failure/v1",
                "native_session_ref": verified_native_session_ref}
        return checkpoint

    @resource_preparation
    def _base_runtime_binding(self) -> BundleRuntimeBinding:
        resources = _bundle_skill_resources()
        harness_ref, harness_artifacts = _codex_harness_manifest(self._executable)
        adapter_source_hash = _file_sha256(Path(__file__).resolve())
        shared_adapter_source_hash = _shared_codex_adapter_source_hash()
        supervisor_source_hash = _file_sha256(
            Path(__file__).with_name("provider_supervisor.py").resolve()
        )
        _key_path, transport_key = self._transport_key()
        schemas = {
            "target-plan-envelope": _target_plan_envelope_schema(
                _schema_template_request()
            ),
            "target-dispatch": _dispatch_schema(),
            "target-batch": _target_batch_schema(_schema_template_request()),
        }
        schemas = {
            name: _compile_codex_output_schema(schema)
            for name, schema in schemas.items()
        }
        binding = BundleRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash(resources),
            instruction_set_hash=canonical_hash(
                {
                    "skill_instructions": _bundle_skill_instructions(
                        resources, binding_identity_root=BINDING_SKILLS_ROOT),
                    "adapter_source_hash": adapter_source_hash,
                    "shared_adapter_source_hash": shared_adapter_source_hash,
                    "supervisor_source_hash": supervisor_source_hash,
                    "dispatch_recovery_source_hash": _file_sha256(
                        Path(__file__).with_name("bundle_dispatch_recovery.py")
                    ),
                    "batch_view_source_hash": _file_sha256(Path(__file__).with_name("bundle_batch_view.py")),
                    "batch_replan_source_hash": _file_sha256(Path(__file__).with_name("bundle_batch_replan.py")),
                    "batch_access_source_hash": _file_sha256(Path(__file__).with_name("bundle_batch_access.py")),
                    "output_assembly_source_hash": _file_sha256(Path(__file__).with_name("bundle_output_assembly.py")),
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
                f"package:meta_research.skills{'' if name in SHARED_REFERENCE_PATHS else '.bundle_stage'}/{name}@sha256:"
                f"{canonical_hash(content)}"
                for name, content in resources.items()
            )
            + tuple(
                f"output-schema:{name}@sha256:{canonical_hash(schema)}"
                for name, schema in schemas.items()
            )
            + harness_artifacts
            + (
                "bundle-execution-contract:policy-refresh/v1",
                "adapter-source:meta_research.bundle_dispatch_recovery@sha256:"
                + _file_sha256(Path(__file__).with_name("bundle_dispatch_recovery.py")),
                "adapter-source:meta_research.bundle_skill@sha256:"
                f"{adapter_source_hash}",
                "adapter-source:meta_research.bundle_batch_replan@sha256:"
                + _file_sha256(Path(__file__).with_name("bundle_batch_replan.py")),
                "adapter-source:meta_research.bundle_batch_view@sha256:"
                + _file_sha256(Path(__file__).with_name("bundle_batch_view.py")),
                "adapter-source:meta_research.bundle_batch_access@sha256:"
                + _file_sha256(Path(__file__).with_name("bundle_batch_access.py")),
                "adapter-source:meta_research.bundle_output_assembly@sha256:"
                + _file_sha256(Path(__file__).with_name("bundle_output_assembly.py")),
                "adapter-source:meta_research.idea_skill@sha256:"
                f"{shared_adapter_source_hash}",
                "adapter-source:meta_research.provider_supervisor@sha256:"
                f"{supervisor_source_hash}",
                "disabled-codex-features:" + ",".join(_DISABLED_CODEX_FEATURES),
                "codex-config:approval_policy=never",
                "codex-config:features.multi_agent=true",
                CODEX_REASONING_EFFORT_BINDING,
                "codex-config:web_search=live",
                "output-route:codex-output-last-message/json-schema/v1",
                "provider-output-limits:"
                f"prompt={BUNDLE_PROVIDER_TRANSPORT_LIMITS.prompt_max_bytes};"
                f"stream={BUNDLE_PROVIDER_TRANSPORT_LIMITS.stream_max_bytes};"
                f"result={BUNDLE_PROVIDER_TRANSPORT_LIMITS.result_max_bytes}",
                self._provider_wall_clock_binding(),
                "runtime-policy:trusted-local-broad/v1",
                "sandbox-policy:danger-full-access",
                "transport-seal-key:sha256:" + transport_key_hash(transport_key),
            ),
        )
        return binding

    @resource_preparation
    def runtime_binding(self) -> BundleRuntimeBinding:
        binding = self._base_runtime_binding()
        if self._full_conformance_authority is None:
            return binding
        operation_ids = self._bundle_semantic_operation_ids()
        return bind_bundle_runtime_to_full_conformance(
            binding,
            self._full_conformance_authority.require_operation_binding(
                harness_family="codex",
                required_operation_ids=operation_ids,
                required_capabilities=("semantic_mcp",),
            ),
            required_operation_ids=operation_ids,
        )

    @resource_preparation
    def generate_draft(self, request: BundleSkillRequest) -> BundleSkillDraft:
        _validate_request(request)
        if not bundle_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise BundleSkillUnavailable("bundle_runtime_binding_drift")
        lineage = _owner_rejection_prompt(request)
        goal_guidance = (
            "当前 Quest Goal 是本请求冻结的有效版本，可被新证据质疑；"
            "不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。"
            if request.context_pack.get("quest_goal_revision") is not None
            else "当前 Bundle context 未携带 Quest Goal revision。"
        )
        prompt = (
            stage_position_prompt(request, "bundle") + stage_replacement_prompt(request) +
            f"{_bundle_skill_instructions()}\n\n"
            f"{_provider_correction_prompt(request.provider_feedback)}\n"
            "本回合按角色方法及 references/contract.md 的正式输出合同形成完整候选，"
            f"{_bundle_output_assembly_prompt()}"
            "核对合同后返回 action='propose_targets'（提交首批 8 键 targets 与非空 notes）或 action='close_bundle'（零派单收口，填完整 brief_reports、非空 notes 及按需 escalation）；"
            "是否委派只读审阅子智能体由本根按复杂度与风险自主判断。"
            "区分工程问题与科学问题：工程问题尽量自行解决或求助，确需上层调整或前提不可行时在 close_bundle 中通过 notes 与 escalation 说明。"
            "保持本请求绑定的准确 FormalPlan 与当前反馈。\n"
            f"{lineage}\n"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"cycle_ref={request.cycle_ref}\n"
            f"question_ref={request.question_ref}\n"
            f"formal_plan_ref={request.formal_plan_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            + goal_guidance + "\n"
            f"inbox_checkpoint={canonical_json(_prompt_inbox_checkpoint(request.inbox_checkpoint))}\n"
            f"accepted_question={canonical_json(request.accepted_question_content)}\n"
            + STAGE_CONTEXT_DELIVERY_GUIDANCE
            + f"provider_context_view={stage_context_json('bundle', request.context_pack, context_pack_ref=request.context_pack_ref, context_pack_hash=request.context_pack_hash, rg_overview=request.rg_overview)}"
        ) if request.native_session_ref is None else (
            stage_position_prompt(request, "bundle") +
            "继续原 Bundle 根，处理本次反馈并按原合同返回 action='propose_targets' 或 action='close_bundle'。"
            "仅在确实缺少材料时用 research_memory.stage_context.read 定向读取原冻结正文。\n"
            f"{lineage}\n{_provider_correction_prompt(request.provider_feedback)}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            f"inbox_checkpoint={canonical_json(_prompt_inbox_checkpoint(request.inbox_checkpoint))}\n"
        )
        schema = _target_plan_envelope_schema(request)
        recovered = self._recover_replaced_stage_operation(
            request,
            stage="bundle",
            schema=schema,
            replayable_inbox_checkpoints=request.replayable_inbox_checkpoints,
        )
        if recovered is None:
            output, session_ref, _primary_stdout = self._invoke_with_resident_mcp(
                run_ref=request.run_ref,
                attempt_ref=request.attempt_ref,
                root_session_ref=request.root_session_ref,
                fence_ref=request.fence_ref,
                runtime_binding=request.runtime_binding,
                operation_name="primary",
                prompt=prompt,
                schema=schema,
                native_session_ref=request.native_session_ref,
                job_ref=request.job_ref,
                operation_input=stage_operation_input(request, "bundle"),
            )
        else:
            output, session_ref, _original_invocation = recovered
        if session_ref is None or type(output) is not dict:
            raise BundleSkillUnavailable("codex_bundle_primary_invalid")
        from meta_research.bundle_output_assembly import assemble_bundle_primary
        from meta_research.bundle_target_contract import BundleTargetContractError
        try:
            output = assemble_bundle_primary(
                output,
                request.plan_document,
                formal_plan_ref=request.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
            )
        except BundleTargetContractError as error:
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="primary",
                native_session_ref=session_ref,
                failure_code="bundle_primary_result_contract_invalid",
                detail_code=error.code,
                detail_path=error.detail_path,
                diagnostic=error.diagnostic,
                rejected_candidate=output,
            ) from error
        # Collaboration trace is advisory provenance. TargetPlan / close_bundle /
        # replan_required acceptance stays with the Skill-defined validators.
        if output.get("action") == "close_bundle":
            return BundleSkillDraft(
                draft=output,
                primary_session_ref=session_ref,
                adapter_kind="codex_cli",
                output_kind="close_bundle",
            )
        if set(output) == {"target_plan"} and isinstance(
            output.get("target_plan"), dict
        ):
            return BundleSkillDraft(
                draft=cast(dict[str, object], output["target_plan"]),
                primary_session_ref=session_ref,
                adapter_kind="codex_cli",
                output_kind="target_plan",
            )
        if set(output) == {"replan_required"} and isinstance(
            output.get("replan_required"), dict
        ):
            return BundleSkillDraft(
                draft=cast(dict[str, object], output["replan_required"]),
                primary_session_ref=session_ref,
                adapter_kind="codex_cli",
                output_kind="replan_required",
            )
        decode_failure = _extract_transport_decode_failure(output)
        raise self._sealed_result_failure(
            job_ref=request.job_ref,
            operation_name="primary",
            native_session_ref=session_ref,
            failure_code="bundle_primary_result_contract_invalid",
            detail_code="codex_bundle_primary_invalid",
            detail_path=None if decode_failure is None else decode_failure[1],
            diagnostic=None if decode_failure is None else decode_failure[2],
            rejected_candidate=output,
        )

    @resource_preparation
    def finalize_draft(
        self, request: BundleSkillRequest, draft: BundleSkillDraft
    ) -> BundleSkillResult:
        _validate_request(request)
        if (
            not bundle_bindings_compatible(request.runtime_binding, self.runtime_binding())
            or request.native_session_ref != draft.primary_session_ref
        ):
            raise BundleSkillUnavailable("bundle_runtime_binding_drift")
        if draft.output_kind not in {"target_plan", "replan_required", "close_bundle"}:
            raise BundleSkillUnavailable("bundle_skill_output_kind_invalid")
        # The primary output has already passed the exact Skill-defined
        # structural/domain validator.  Do not require another provider turn,
        # child choreography, or completion wrapper before persisting it.
        return BundleSkillResult(
            reviewed_draft=draft.draft,
            final_target_plan=draft.draft,
            findings=(),
            dispositions=(),
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind=draft.adapter_kind,
            output_kind=draft.output_kind,
        )

    @resource_preparation
    def execute(
        self, request: BundleSkillRequest
    ) -> BundleSkillResult:
        draft = self.generate_draft(request)
        return self.finalize_draft(
            replace(request, native_session_ref=draft.primary_session_ref), draft
        )

    @resource_preparation
    def schedule_targets(self, request: BundleDispatchRequest) -> BundleDispatchResult:
        _validate_rolling_native_request(request)
        _validate_inbox_checkpoint_projection(
            request.inbox_checkpoint,
            run_ref=request.run_ref,
            attempt_ref=request.attempt_ref,
            fence_ref=request.fence_ref,
        )
        if not bundle_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise BundleSkillUnavailable("bundle_runtime_binding_drift")
        dispatch_request = {
            "generation": request.generation,
            "frontier": list(request.frontier),
            "state": request.state,
            "inbox_checkpoint": request.inbox_checkpoint,
        }
        if request.quest_goal_revision is not None:
            dispatch_request["goal_revision_ref"] = request.quest_goal_revision.get(
                "goal_revision_ref"
            )
            dispatch_request["quest_goal_revision"] = request.quest_goal_revision
        operation_input = {
            "kind": "bundle_dispatch",
            "identity": _rolling_operation_identity(request),
            "request": dispatch_request,
        }
        from meta_research.bundle_batch_view import (
            bundle_record_hash, continued_target_record, target_reading_record,
        )

        operation_name = f"dispatch-{request.generation}"
        delivered = self._delivered_bundle_records(request, operation_name)
        frontier = [continued_target_record(record)
                    if bundle_record_hash(record, "current_targets") in delivered["current_targets"]
                    else target_reading_record(record) for record in request.frontier]
        position = _rolling_position_prompt(request)
        goal_section = self._rolling_goal_prompt_section(
            request,
            operation_name,
            absent_guidance="当前 Bundle dispatch context 未携带 Quest Goal revision。",
        )
        prompt = (
            position +
            stage_replacement_prompt(request) +
            (f"{_bundle_skill_instructions()}\n\n" if request.native_session_ref is None else "") +
            (f"rg_overview={canonical_json(request.rg_overview)}\n" if request.native_session_ref is None and request.rg_overview is not None else "") +
            f"{_provider_correction_prompt(request.provider_feedback)}\n"
            "根据本次 durable frontier 与 state 作完整调度决定。已交付的候选正文沿用原会话。"
            "selected_target_refs 可选择多个当前有权限且无 launch_input_errors 的 Target。"
            "本次人类协作按 human_request_status 与 human_request_command 执行；"
            "未知效果仍用原 effect_id 对账。需要下一批策略时仅在 strategy_revision_available=true "
            "选择 revise_strategy；wait 继续等待外部条件。\n"
            + goal_section
            + f"stage_request_ref={request.stage_request_ref}\n"
            f"graph_ref={request.graph_ref}\n"
            f"generation={request.generation}\n"
            f"inbox_checkpoint={canonical_json(_prompt_inbox_checkpoint(request.inbox_checkpoint))}\n"
            f"frontier={canonical_json(frontier)}\n"
            f"state={canonical_json(request.state)}"
        )
        try:
            output, session_ref, _stdout = self._invoke_with_resident_mcp(
                run_ref=request.run_ref,
                attempt_ref=request.attempt_ref,
                root_session_ref=request.root_session_ref,
                fence_ref=request.fence_ref,
                runtime_binding=request.runtime_binding,
                operation_name=operation_name,
                prompt=prompt,
                schema=_dispatch_schema(),
                native_session_ref=request.native_session_ref,
                job_ref=request.job_ref,
                operation_input=operation_input,
            )
        except BundleSkillUnavailable as error:
            if error.code in {
                "codex_operation_identity_conflict", "codex_operation_spool_invalid",
            }:
                from meta_research.bundle_dispatch_recovery import recover_rejected_dispatch

                # Changed rolling inputs can fail the sealed prompt comparison
                # before invocation identity. Recovery verifies the old seal.
                recovered_dispatch = recover_rejected_dispatch(self, request, operation_name)
                if recovered_dispatch is not None:
                    return recovered_dispatch
            raise
        try:
            result = _bundle_dispatch_result_from_output(output, session_ref)
            validate_bundle_dispatch_result(request, result)
        except BundleSkillContractError as error:
            checkpoint_session = session_ref or request.native_session_ref
            if checkpoint_session is None:
                raise BundleSkillUnavailable(str(error)) from error
            detail_code, detail_path, diagnostic = _error_detail_fields(error)
            decode_failure = _extract_transport_decode_failure(output)
            if decode_failure is not None:
                if detail_path is None:
                    detail_path = decode_failure[1]
                if diagnostic is None:
                    diagnostic = decode_failure[2]
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=checkpoint_session,
                failure_code="bundle_review_result_contract_invalid",
                detail_code=detail_code,
                detail_path=detail_path,
                diagnostic=diagnostic,
                rejected_candidate=output,
            ) from error
        return result

    @resource_preparation
    def propose_target_batch(
        self, request: BundleTargetBatchRequest
    ) -> BundleTargetBatchResult:
        _validate_rolling_native_request(request)
        _validate_inbox_checkpoint_projection(
            request.inbox_checkpoint,
            run_ref=request.run_ref,
            attempt_ref=request.attempt_ref,
            fence_ref=request.fence_ref,
        )
        prompt_context = {
            "stage_request_ref": request.stage_request_ref,
            "run_ref": request.run_ref,
            "attempt_ref": request.attempt_ref,
            "fence_ref": request.fence_ref,
            "root_session_ref": request.root_session_ref,
            "runtime_binding_hash": canonical_hash(request.runtime_binding.as_dict()),
            "graph_ref": request.graph_ref,
            "formal_plan_ref": request.formal_plan_ref,
            "context_pack_ref": request.context_pack_ref,
            "context_pack_hash": request.context_pack_hash,
            **(
                {
                    "goal_revision_ref": request.quest_goal_revision.get(
                        "goal_revision_ref"
                    ),
                    "quest_goal_revision": request.quest_goal_revision,
                }
                if request.quest_goal_revision is not None
                else {}
            ),
            "base_generation": request.base_generation,
            "base_head_receipt": request.base_head_receipt,
            "inbox_checkpoint": request.inbox_checkpoint,
            "initial_target_plan_hash": canonical_hash(
                request.initial_target_plan
            ),
            "initial_source_bindings": request.initial_target_plan.get(
                "source_bindings"
            ),
            "formal_plan": request.plan_document,
            "current_targets": list(request.current_targets),
            "target_commits": list(request.target_commits),
            "provider_feedback": request.provider_feedback,
        }
        operation_input = {
            "kind": "bundle_target_batch", "identity": _rolling_operation_identity(request),
            "request": prompt_context,
        }
        from meta_research.bundle_batch_view import (
            continue_batch_reading_context, render_delta_batch_reading_context,
        )
        from meta_research.semantic_mcp import SemanticMcpError

        operation_name = f"target-batch-{request.base_generation + 1}"
        sealed = request.job_ref is not None and (
            self._workspace / "provider-operations" / canonical_hash({"job_ref": request.job_ref})
            / operation_name / "invocation.json").exists()
        reader = None
        sources = None
        baseline = None
        if (not sealed and request.native_session_ref
                and request.native_replacement_context is None
                and self._batch_plan_reader is not None):
            try:
                reader = self._batch_plan_reader(request)
                if self._batch_source_readers is not None:
                    sources = self._batch_source_readers(request)
                    from meta_research.bundle_batch_delivery import verified_batch_delivery_baseline
                    baseline = verified_batch_delivery_baseline(self, request,
                        verified_proposals=sources.get("proposals", ()),
                        verified_proposal_checkpoints=sources.get("proposal_checkpoints", {}))
            except SemanticMcpError as error:
                raise BundleSkillUnavailable(str(error)) from error
        reading_context = render_delta_batch_reading_context(request, prompt_context,
            verified_plan_reader=reader, verified_source_readers=sources,
            verified_delivery_baseline=baseline)
        reading_context = continue_batch_reading_context(
            reading_context, self._delivered_bundle_records(request, operation_name))
        if isinstance(reading_context.get("inbox_checkpoint"), dict):
            reading_context["inbox_checkpoint"] = _prompt_inbox_checkpoint(
                reading_context["inbox_checkpoint"]
            )
        reading_context.pop("goal_revision_ref", None)
        reading_context.pop("quest_goal_revision", None)
        position = _rolling_position_prompt(request)
        goal_section = self._rolling_goal_prompt_section(
            request,
            operation_name,
            absent_guidance="当前 Bundle target-batch context 未携带 Quest Goal revision。",
        )
        prompt = (
            position +
            stage_replacement_prompt(request) +
            (f"{_bundle_skill_instructions()}\n\n" if request.native_session_ref is None else "") +
            (f"rg_overview={canonical_json(request.rg_overview)}\n" if request.native_session_ref is None and request.rg_overview is not None else "") +
            f"{_provider_correction_prompt(request.provider_feedback)}\n"
            "继续当前 Bundle 根，根据本次新结果与反馈二选一：继续派单（action='propose_targets'，提交 8 键 targets 与非空 notes）、"
            "或已收齐结果/确需上层协调时收口交 Reasoning（action='close_bundle'，提交覆盖全部 work_briefs 的 brief_reports、非空 notes，需报请协调时填写 escalation 否则置 null）。"
            "known_current_targets 和 known_target_commits / target_commits 摘要卡保留已交付的紧凑成果；"
            "仅在确实缺失材料时用当前 context_pack_ref 定向补读。\n"
            + goal_section
            + f"{_bundle_output_assembly_prompt()}"
            "完成必要综合后交接，保留未解决事项，不重复已完成工作；"
            "是否委派只读审阅子智能体由本根按本批复杂度、风险或最终封口需要自主判断。\n"
            f"batch_context={canonical_json(reading_context)}"
        )
        if len(prompt.encode("utf-8")) > BUNDLE_TARGET_BATCH_PROMPT_MAX_BYTES:
            raise BundleSkillUnavailable("bundle_target_batch_prompt_too_large")
        if not bundle_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise BundleSkillUnavailable("bundle_runtime_binding_drift")
        operation_name = f"target-batch-{request.base_generation + 1}"
        try:
            output, session_ref, _stdout = self._invoke_with_resident_mcp(
                run_ref=request.run_ref,
                attempt_ref=request.attempt_ref,
                root_session_ref=request.root_session_ref,
                fence_ref=request.fence_ref,
                runtime_binding=request.runtime_binding,
                operation_name=operation_name,
                prompt=prompt,
                schema=_target_batch_schema(request),
                native_session_ref=request.native_session_ref,
                job_ref=request.job_ref,
                operation_input=operation_input,
                inline_guidance=("formal_plan_reader" in reading_context or "responsibility_index" in reading_context),
            )
        except BundleSkillUnavailable as error:
            if error.code in {
                "codex_operation_identity_conflict", "codex_operation_spool_invalid",
            }:
                from meta_research.bundle_dispatch_recovery import recover_rejected_target_batch

                recovered_batch = recover_rejected_target_batch(self, request, operation_name)
                if recovered_batch is not None:
                    return recovered_batch
            raise
        strategy_update = output.get("strategy_update")
        action = output.get("action", "propose_targets")
        replan_basis = output.get("replan_basis")
        rationale = output.get("rationale") or output.get("notes")
        if action == "propose_targets" and strategy_update is None and isinstance(output.get("targets"), list):
            from meta_research.bundle_output_assembly import assemble_bundle_target_spec_8_to_candidate
            from meta_research.bundle_target_contract import BundleTargetContractError

            try:
                mapped_candidates = [
                    assemble_bundle_target_spec_8_to_candidate(item, request.plan_document)
                    for item in output["targets"]
                ]
            except BundleTargetContractError as error:
                raise self._sealed_result_failure(
                    job_ref=request.job_ref,
                    operation_name=operation_name,
                    native_session_ref=session_ref,
                    failure_code="bundle_review_result_contract_invalid",
                    detail_code=error.code,
                    detail_path=error.detail_path,
                    diagnostic=error.diagnostic,
                    rejected_candidate=output,
                ) from error
            strategy_update = {
                "notes": str(output.get("notes") or rationale or ""),
                "candidates": mapped_candidates,
                "requires_accepted_labels": [],
                "strategy_complete": False,
            }
        validated_briefs: list[dict[str, str]] | None = None
        raw_escalation = output.get("escalation") if action == "close_bundle" else None
        if action == "close_bundle" and strategy_update is None:
            raw_briefs = output.get("brief_reports") or []
            from meta_research.bundle_protocol import BundleProtocolError, validate_brief_reports

            plan_brief_keys = [
                str(b["key"])
                for b in (request.plan_document.get("work_briefs") or ())
                if isinstance(b, dict) and isinstance(b.get("key"), str)
            ]
            executed_keys = _effective_executed_brief_keys(request)
            try:
                validated_briefs = validate_brief_reports(
                    plan_brief_keys=plan_brief_keys,
                    brief_reports=raw_briefs,
                    executed_brief_keys=executed_keys,
                )
            except BundleProtocolError as error:
                raise self._sealed_result_failure(
                    job_ref=request.job_ref,
                    operation_name=operation_name,
                    native_session_ref=session_ref,
                    failure_code="bundle_review_result_contract_invalid",
                    detail_code="bundle_close_brief_reports_invalid",
                    detail_path="brief_reports",
                    diagnostic=str(error),
                    rejected_candidate=output,
                ) from error
        if (
            session_ref is None
            or action not in {"propose_targets", "close_bundle", "complete_bundle", "replan_required"}
            or (action == "propose_targets" and not isinstance(strategy_update, dict))
            or (action in {"close_bundle", "complete_bundle"} and strategy_update is not None and not isinstance(strategy_update, dict))
            or not isinstance(rationale, str)
        ):
            checkpoint_session = session_ref or request.native_session_ref
            if checkpoint_session is None:
                raise BundleSkillUnavailable("codex_bundle_target_batch_invalid")
            decode_failure = _extract_transport_decode_failure(output)
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=checkpoint_session,
                failure_code="bundle_review_result_contract_invalid",
                detail_code="codex_bundle_target_batch_invalid",
                detail_path=None if decode_failure is None else decode_failure[1],
                diagnostic=None if decode_failure is None else decode_failure[2],
                rejected_candidate=output,
            )
        from meta_research.bundle_output_assembly import assemble_target_batch_strategy_update
        from meta_research.bundle_target_contract import BundleTargetContractError
        try:
            if action in {"propose_targets", "close_bundle", "complete_bundle"}:
                strategy_update = assemble_target_batch_strategy_update(
                    action,
                    strategy_update,
                    rationale,
                    request.plan_document,
                    revision=request.base_generation + 2,
                    replan_basis=replan_basis,
                    brief_reports=validated_briefs,
                    escalation=raw_escalation,
                )
        except BundleTargetContractError as error:
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=session_ref,
                failure_code="bundle_review_result_contract_invalid",
                detail_code=error.code,
                detail_path=error.detail_path,
                diagnostic=error.diagnostic,
                rejected_candidate=output,
            ) from error
        result = BundleTargetBatchResult(
            strategy_update=cast(dict[str, object], strategy_update),
            rationale=rationale,
            native_session_ref=session_ref,
            adapter_kind="codex_cli",
            action=action,
            replan_basis=replan_basis,
        )
        try:
            validate_bundle_target_batch_result(request, result)
        except BundleSkillContractError as error:
            detail_code, detail_path, diagnostic = _error_detail_fields(error)
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=session_ref,
                failure_code="bundle_review_result_contract_invalid",
                detail_code=detail_code,
                detail_path=detail_path,
                diagnostic=diagnostic,
                rejected_candidate=output,
            ) from error
        return result


def _prompt_inbox_checkpoint(checkpoint: dict[str, object]) -> dict[str, object]:
    """Project only human/agent-readable cursor fields into prompts (no 64-hex digests)."""
    return {
        key: checkpoint[key]
        for key in ("checkpoint_ref", "checkpoint_revision", "cursor", "generation", "closed")
        if key in checkpoint
    }


def _effective_executed_brief_keys(request: BundleTargetBatchRequest) -> set[str]:
    """Return brief keys with at least one actually launched Target (excluding unlaunched cancellations)."""
    if request.executed_brief_keys is not None:
        return set(request.executed_brief_keys)
    return {
        str(k)
        for t in request.current_targets
        if isinstance(t, dict)
        and t.get("status") not in {"cancelled_unlaunched", "unlaunched_cancelled", "not_started"}
        for k in (
            (t.get("spec") or {}).get("brief_keys")
            or ((t.get("spec") or {}).get("candidate") or {}).get("experiment_keys")
            or ()
        )
    }


def _bundle_output_assembly_prompt() -> str:
    return "目标与方案语义按本次 Plan 的 Brief 原文对齐，系统字段由装配层自动补入。"


def _provider_correction_prompt(feedback: dict[str, object] | None) -> str:
    if not feedback:
        return ""
    extra_lines: list[str] = []
    detail_path = feedback.get("detail_path")
    if isinstance(detail_path, str) and detail_path.strip():
        extra_lines.append(f"detail_path={detail_path.strip()}")
    diagnostic = feedback.get("diagnostic")
    if isinstance(diagnostic, str) and diagnostic.strip():
        extra_lines.append(f"diagnostic={diagnostic.strip()}")
    extra_block = ("\n" + "\n".join(extra_lines)) if extra_lines else ""
    if feedback.get("detail_code") == "bundle_completion_synthesis_missing":
        return (
            "继续原 Bundle Root 的 native Session，根据当前冻结 Plan 和正式接纳的 Target 结果重新判断。"
            "原决定和实验结果保持原样；不要重复已完成的 Target。按照 Owner 反馈，"
            "请使用 action='close_bundle'（targets=null，提交覆盖全部 work_briefs 的 brief_reports、非空 notes 与 escalation）完成正常收尾。\n"
            f"provider_correction_feedback={canonical_json(feedback)}"
            f"{extra_block}"
        )
    return (
        "上一份输出未被接纳。继续当前 native Session，结合保留的上一份输出和下列 "
        "Owner 反馈作局部修正，保留已接纳的 Target/Commit 与冻结研究合同。"
        "修复事实或引用，不通过改称已完成来避开失败。\n"
        f"provider_correction_feedback={canonical_json(feedback)}"
        f"{extra_block}"
    )


@prepared_resource
def _bundle_skill_resources() -> dict[str, str]:
    package = files("meta_research.skills.bundle_stage")
    resources = (
        ("SKILL.md", package / "SKILL.md"),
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
            **{name: cycle_role_skill_text("bundle") if name == "SKILL.md" else resource.read_text(encoding="utf-8") for name, resource in resources},
        }
    except (OSError, UnicodeError, ModuleNotFoundError) as error:
        raise BundleSkillUnavailable("bundle_skill_resource_unavailable") from error


def _bundle_skill_instruction_resources() -> dict[str, str]:
    """Return the complete, prose-only root-lifecycle instruction set."""

    return _bundle_skill_resources()


def _bundle_skill_instructions(
    resources: dict[str, str] | None = None,
    *,
    binding_identity_root: str | None = None,
) -> str:
    # Load and bind the complete resource set even though the native Harness
    # maintains the role method and references are read only when needed.
    # ``binding_identity_root`` yields the fixed logical package locator for
    # execution identity; live prompts keep the real readable path.
    if resources is None:
        _bundle_skill_instruction_resources()
    return (
        "Role skill source: " + role_skill_source(
            "bundle_stage", binding_identity_root=binding_identity_root)
        + "\n角色方法由 Harness 指令维持；按当前工作读取所需合同及 Owner 操作参考。"
        "Resolve role reference links relative to this source directory."
    )


def _rolling_operation_identity(request: BundleDispatchRequest | BundleTargetBatchRequest) -> dict[str, object]:
    """Stable 4-key business identity surviving attempt, fence, and context rotation (P0-A1)."""
    return {
        name: getattr(request, name)
        for name in ("stage_request_ref", "run_ref", "root_session_ref", "graph_ref")
    }


def _validate_rolling_native_request(request) -> None:
    if isinstance(request.native_session_ref, str) and request.native_session_ref:
        if request.native_replacement_context is not None:
            raise BundleSkillUnavailable("bundle_native_replacement_context_invalid")
        return
    context = request.native_replacement_context
    basis = context.get("isolation_basis") if isinstance(context, dict) else None
    if (request.native_session_ref is not None or not isinstance(context, dict)
            or not isinstance(basis, dict)
            or basis.get("kind") != "native_session_replacement"
            or basis.get("stage_request_ref") != request.stage_request_ref
            or basis.get("retired_attempt_ref") == request.attempt_ref
            or any(not isinstance(basis.get(field), str) or not basis[field] for field in (
                "safe_point_ref", "retired_attempt_ref", "retired_native_session_ref", "provider_operation_ref"))
            or any(
                field in context and context[field] != basis[field]
                for field in (
                    "kind", "stage_request_ref", "safe_point_ref",
                    "retired_attempt_ref", "retired_native_session_ref", "provider_operation_ref",
                )
            )
            or not isinstance(basis.get("context_pack_hash"), str)
            or (
                isinstance(context.get("frozen_stage_input"), dict)
                and basis.get("context_pack_hash") != canonical_hash(context["frozen_stage_input"])
            )
            or not isinstance(context.get("accepted_target_graph"), dict)
            or context["accepted_target_graph"].get("graph_ref") != request.graph_ref):
        raise BundleSkillUnavailable("bundle_native_replacement_context_invalid")


def _rolling_native_result_matches(request, native_session_ref) -> bool:
    if not isinstance(native_session_ref, str) or not native_session_ref:
        return False
    if request.native_session_ref is not None:
        return native_session_ref == request.native_session_ref
    try:
        _validate_rolling_native_request(request)
    except BundleSkillUnavailable:
        return False
    basis = request.native_replacement_context["isolation_basis"]
    return native_session_ref != basis["retired_native_session_ref"]


def _rolling_position_prompt(request: BundleDispatchRequest | BundleTargetBatchRequest) -> str:
    from meta_research.cycle_position import format_cycle_position_line
    position = request.cycle_position
    try:
        return format_cycle_position_line(
            position, stage="bundle", cycle_ref=request.cycle_ref
        )
    except (TypeError, ValueError) as error:
        raise BundleSkillUnavailable("bundle_cycle_position_invalid") from error


def _schema_template_request() -> BundleSkillRequest:
    plan = {
        "gap_set": ["__gap__"],
        "obligations": [
            {
                "key": "__gap__",
                "statement": "__statement__",
                "minimum_support": "__support__",
                "status": "gap",
                "evidence_uses": [],
                "gap_reason": "__reason__",
            }
        ],
        "work_briefs": [
            {
                "key": "__experiment__",
                "obligation_keys": ["__gap__"],
                "goal": "__goal__",
                "design_and_constraints": "__characteristics__",
                "idea_refs": ["__idea__"],
            }
        ],
        "bundle_disposition": "work_required",
    }
    context = {
        "cycle_position": {"cycle_ref": "__cycle__", "round": 1,
            "cycle_focus": "__focus__", "focus_source": {"request_ref": "__request__"}},
        "accepted_question_binding": {"question_ref": "__question__"},
        "accepted_formal_plan_binding": {
            "formal_plan_ref": "__formal_plan__",
            "plan_document": plan,
        },
    }
    checkpoint_payload = {
        "schema_ref": BUNDLE_INBOX_CHECKPOINT_SCHEMA,
        "checkpoint_ref": "__inbox_checkpoint__",
        "run_ref": "__run__",
        "attempt_ref": "__attempt__",
        "fence_ref": "__fence__",
        "checkpoint_revision": 1,
        "cursor": 0,
        "generation": 0,
        "batch_hash": "0" * 64,
        "closed": True,
    }
    inbox_checkpoint = {
        **checkpoint_payload,
        "checkpoint_hash": canonical_hash(checkpoint_payload),
        "receipt": {
            "status": "accepted",
            "issuer": "agent_runtime",
            "kind": BUNDLE_INBOX_CHECKPOINT_RECEIPT_KIND,
            "receipt_ref": "__inbox_checkpoint_receipt__",
            "subject_ref": "__inbox_checkpoint__",
            "payload_hash": "0" * 64,
        },
    }
    return BundleSkillRequest(
        stage_request_ref="__request__",
        run_ref="__run__",
        attempt_ref="__attempt__",
        fence_ref="__fence__",
        cycle_ref="__cycle__",
        question_ref="__question__",
        formal_plan_ref="__formal_plan__",
        context_pack_ref="__context__",
        context_pack_hash="0" * 64,
        context_pack=context,
        accepted_question_content={},
        plan_document=plan,
        root_session_ref="__root_session__",
        runtime_binding=BundleRuntimeBinding(
            packaged_skill_bundle_hash="0" * 64,
            instruction_set_hash="0" * 64,
            model_ref="__model__",
            harness_adapter_ref="__harness__",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        ),
        inbox_checkpoint=inbox_checkpoint,
    )


def _target_spec_8_schema() -> dict[str, object]:
    """r9 Ticket #09 canonical 8-key Bundle TargetSpec schema (no routes[], no JSON strings)."""
    text = {"type": "string", "minLength": 1}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "label": text,
            "brief_keys": {"type": "array", "minItems": 1, "uniqueItems": True, "items": text},
            "depends_on": {"type": "array", "uniqueItems": True, "items": text},
            "input_refs": {"type": "array", "uniqueItems": True, "items": text},
            "reference_baseline_refs": {
                "type": "array",
                "uniqueItems": True,
                "maxItems": 32,
                "items": {"type": "string", "minLength": 1, "maxLength": 96},
            },
            "risk_class": {"type": "string", "enum": ["normal", "high"]},
            "evaluation_protocol": text,
            "guidance": text,
        },
        "required": [
            "label",
            "brief_keys",
            "depends_on",
            "input_refs",
            "reference_baseline_refs",
            "risk_class",
            "evaluation_protocol",
            "guidance",
        ],
    }


def _brief_report_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "brief_key": {"type": "string", "minLength": 1},
            "execution": {"type": "string", "enum": ["full", "partial", "none"]},
            "note": {"type": "string"},
        },
        "required": ["brief_key", "execution", "note"],
    }


def _escalation_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "kind": {"type": "string", "minLength": 1},
            "reason": {"type": "string", "minLength": 1},
            "details": {"type": "string"},
        },
        "required": ["kind", "reason", "details"],
    }


def _bundle_action_schema() -> dict[str, object]:
    """Unified 2-action Bundle output schema: propose_targets | close_bundle."""
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": ["propose_targets", "close_bundle"]},
            "targets": {
                "anyOf": [
                    {"type": "array", "minItems": 1, "maxItems": MAX_BUNDLE_TARGETS, "items": _target_spec_8_schema()},
                    {"type": "null"},
                ]
            },
            "brief_reports": {
                "anyOf": [
                    {"type": "array", "items": _brief_report_schema()},
                    {"type": "null"},
                ]
            },
            "notes": {"type": "string", "minLength": 1, "maxLength": 4000},
            "escalation": {"anyOf": [_escalation_schema(), {"type": "null"}]},
        },
        "required": ["action", "targets", "brief_reports", "notes", "escalation"],
    }


def _target_plan_envelope_schema(
    request: BundleSkillRequest,
) -> dict[str, object]:
    del request
    return _bundle_action_schema()


def _dispatch_schema() -> dict[str, object]:
    from meta_research.bundle_batch_replan import replan_basis_schema

    text = {"type": "string", "minLength": 1}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "action": {
                "type": "string",
                "enum": ["dispatch", "wait", "replan_required", "revise_strategy"],
            },
            "selected_target_refs": {
                "type": "array",
                "items": text,
                "maxItems": MAX_BUNDLE_TARGETS,
                "uniqueItems": True,
            },
            "replan_basis": {"anyOf": [replan_basis_schema(), {"type": "null"}]},
            "rationale": {**text, "maxLength": 1000},
        },
        "required": ["action", "selected_target_refs", "replan_basis", "rationale"],
    }


def _target_batch_schema(
    request: BundleSkillRequest | BundleTargetBatchRequest,
) -> dict[str, object]:
    del request
    return _bundle_action_schema()


def _target_plan_schema(
    request: BundleSkillRequest | BundleTargetBatchRequest,
) -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "initial_strategy_update": _formal_strategy_update_schema(
                request,
                initial=True,
            ),
        },
        "required": [
            "initial_strategy_update",
        ],
    }


def _formal_strategy_update_schema(
    request: BundleSkillRequest | BundleTargetBatchRequest,
    *,
    initial: bool,
) -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "candidates": {
                "type": "array",
                "minItems": 1 if initial else 0,
                "maxItems": MAX_BUNDLE_TARGETS,
                "items": _formal_target_candidate_schema(
                    request,
                ),
            },
            "requires_accepted_labels": _ref_array_schema(min_items=0),
            "strategy_complete": {"type": "boolean"},
            "notes": {"type": "string"},
        },
        "required": [
            "notes",
            "candidates",
            "requires_accepted_labels",
            "strategy_complete",
        ],
    }


def _formal_target_candidate_schema(
    request: BundleSkillRequest | BundleTargetBatchRequest | None = None,
) -> dict[str, object]:
    del request
    text = _ref_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "candidate": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "local_label": text,
                    "experiment_keys": {
                        "type": "array",
                        "minItems": 1,
                        "uniqueItems": True,
                        "items": _plan_semantic_text_schema(),
                    },
                    "implementation_revision_ref": {"anyOf": [{"type": "null"}, text]},
                    "code_changed": {"type": "boolean"},
                    "routes": {
                        "type": "array",
                        "minItems": 1,
                        "uniqueItems": True,
                        "items": _route_schema(),
                    },
                    "depends_on_labels": _ref_array_schema(min_items=0),
                    "direct_accepted_input_asset_refs": _ref_array_schema(
                        min_items=0
                    ),
                },
                "required": [
                    "local_label",
                    "experiment_keys",
                    "implementation_revision_ref",
                    "code_changed",
                    "routes",
                    "depends_on_labels",
                    "direct_accepted_input_asset_refs",
                ],
            },
            "measurement_contract": _measurement_contract_schema(),
            "risk_class": {"type": "string", "enum": ["normal", "high"]},
            "reference_baseline_refs": {
                "type": "array",
                "items": {"type": "string", "minLength": 1, "maxLength": 96},
                "maxItems": 32,
            },
            "organization_guidance": _organization_guidance_schema(),
        },
        "required": [
            "candidate",
            "measurement_contract",
            "risk_class",
            "reference_baseline_refs",
            "organization_guidance",
        ],
    }


def _measurement_contract_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "evaluation_protocol_lineage": _domain_document_schema(),
            "protocol_version": _protocol_version_candidate_schema(),
            "result_schema": _domain_document_schema(),
        },
        "required": [
            "evaluation_protocol_lineage",
            "protocol_version",
            "result_schema",
        ],
    }


def _protocol_version_candidate_schema() -> dict[str, object]:
    rule = _frozen_rule_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "evaluation_data": _domain_document_schema(),
            "split": _domain_document_schema(),
            "preprocessing": _domain_document_schema(),
            "required_metrics": {
                "type": "array",
                "minItems": 0,
                "uniqueItems": True,
                "items": _metric_definition_schema(),
            },
            "optional_metrics": {
                "type": "array",
                "minItems": 0,
                "uniqueItems": True,
                "items": _metric_definition_schema(),
            },
            "internal_part_keys": _ref_array_schema(min_items=0),
            "aggregation": {"anyOf": [rule, {"type": "null"}]},
            "preregistered_stop_rules": {
                "type": "array",
                "minItems": 0,
                "maxItems": 1024,
                "uniqueItems": True,
                "items": _frozen_rule_schema(),
            },
        },
        "required": [
            "evaluation_data",
            "split",
            "preprocessing",
            "required_metrics",
            "optional_metrics",
            "internal_part_keys",
            "aggregation",
            "preregistered_stop_rules",
        ],
    }


def _metric_definition_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "metric_key": {
                "type": "string",
                "minLength": 1,
                "maxLength": 128,
            },
            "definition": _domain_document_schema(),
        },
        "required": ["metric_key", "definition"],
    }


def _frozen_rule_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "rule_ref": _ref_schema(),
            "rule": _domain_document_schema(),
        },
        "required": ["rule_ref", "rule"],
    }


def _domain_document_schema() -> dict[str, object]:
    return {
        _CODEX_JSON_OBJECT_STRING_MARKER: {
            "max_collection_items": BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
            "max_depth": 64,
            "max_integer_abs": BUNDLE_CANONICAL_INTEGER_MAX_ABS,
            "max_nodes": BUNDLE_ROOT_MAX_NODES,
            "max_serialized_bytes": BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
            "max_string_bytes": BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES,
        }
    }


def _organization_guidance_schema() -> dict[str, object]:
    return {
        "anyOf": [
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "json_object": {
                        _CODEX_JSON_OBJECT_STRING_MARKER: {
                            "max_collection_items": BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
                            "max_depth": 64,
                            "max_integer_abs": BUNDLE_CANONICAL_INTEGER_MAX_ABS,
                            "max_nodes": BUNDLE_ROOT_MAX_NODES,
                            "max_serialized_bytes": BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
                            "max_string_bytes": BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
                        }
                    }
                },
                "required": ["json_object"],
            },
            {"type": "string"},
            {"type": "null"},
        ]
    }


def _route_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "route_ref": _ref_schema(),
            "known_external_operation_refs": _ref_array_schema(min_items=0),
        },
        "required": ["route_ref", "known_external_operation_refs"],
    }


def _receipt_schema() -> dict[str, object]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "receipt_ref": _ref_schema(),
            "subject_ref": _ref_schema(),
            "verified": {"const": True},
            "currentness_known": {"const": True},
            "current": {"const": True},
        },
        "required": [
            "receipt_ref",
            "subject_ref",
            "verified",
            "currentness_known",
            "current",
        ],
    }


def _plan_briefs(
    request: BundleSkillRequest | BundleTargetBatchRequest,
) -> list[dict[str, object]]:
    value = request.plan_document.get("work_briefs")
    if not isinstance(value, list):
        return []
    return [cast(dict[str, object], item) for item in value if isinstance(item, dict)]


def _ref_schema() -> dict[str, object]:
    return {"type": "string", "minLength": 1, "maxLength": 4096}


def _plan_semantic_text_schema() -> dict[str, object]:
    # Accepted Plan text is request-specific.  Exact equality to the frozen
    # Plan remains enforced by the Bundle domain validators after decode.
    return {"type": "string", "minLength": 1, "maxLength": 8192}


def _sha256_schema() -> dict[str, object]:
    return {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def _ref_array_schema(*, min_items: int) -> dict[str, object]:
    return {
        "type": "array",
        "minItems": min_items,
        "maxItems": 1024,
        "uniqueItems": True,
        "items": _ref_schema(),
    }
