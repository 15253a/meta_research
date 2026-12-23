"""Canonical Bundle-facing records from the fixed Bundle Stage prototype.

This module deliberately contains no Owner implementation and no fixture ref
prefixes.  It promotes the prototype's closed, immutable value vocabulary to a
single production import surface.  Owner methods still have to verify every
receipt and currentness assertion against their own state before accepting a
record.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, fields, is_dataclass
from functools import lru_cache
from types import UnionType
from typing import Any, Optional, Tuple, TypeAlias, Union, get_args, get_origin, get_type_hints


ALLOWED_STOP_BASES = frozenset(
    {"control_invalid", "engineering_anomaly", "preregistered_rule"}
)
ALLOWED_BUNDLE_ESCALATION_SCOPES = frozenset(
    {"cross_target", "shared_resource", "authority", "human_input", "strategy"}
)
FROZEN_SEMANTIC_FIELDS = frozenset(
    {
        "Goal",
        "Characteristics",
        "BoundaryConstraints",
        "SemanticDelta",
        "HeldFixedImplementationRevision",
    }
)
TERMINAL_EXTERNAL_OUTCOMES = frozenset(
    {"succeeded", "rejected", "cancelled", "no_effect", "already_applied"}
)

BUNDLE_NOTICE_REASON_MAX_CHARS = 512
BUNDLE_NOTICE_REASON_MAX_UTF8_BYTES = 2048
BUNDLE_NOTICE_MAX_PENDING_OBLIGATIONS = 64
BUNDLE_NOTICE_REF_MAX_UTF8_BYTES = 1024
BUNDLE_NOTICE_MAX_SERIALIZED_BYTES = 64 * 1024
BUNDLE_INBOX_BATCH_MAX_NOTICES = 128
BUNDLE_INBOX_BATCH_MAX_SERIALIZED_BYTES = 1024 * 1024
BUNDLE_HANDOFF_MAX_SERIALIZED_BYTES = 4 * 1024 * 1024
BUNDLE_ROOT_MAX_SERIALIZED_BYTES = 8 * 1024 * 1024
BUNDLE_ROOT_MAX_NODES = 65_536
BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES = 4096
BUNDLE_PROJECTION_MAX_TUPLE_ITEMS = 1024
BUNDLE_CANONICAL_INTEGER_MAX_ABS = (1 << 63) - 1


def compact_notice_reason(reason: str) -> str:
    """Collapse whitespace/newlines and bound UTF-8/char length for TargetWorkNotice."""
    collapsed = " ".join(reason.split())
    if not collapsed:
        return "semantic barrier"
    if len(collapsed) > BUNDLE_NOTICE_REASON_MAX_CHARS:
        collapsed = collapsed[:BUNDLE_NOTICE_REASON_MAX_CHARS]
    encoded = collapsed.encode("utf-8")
    if len(encoded) > BUNDLE_NOTICE_REASON_MAX_UTF8_BYTES:
        collapsed = encoded[:BUNDLE_NOTICE_REASON_MAX_UTF8_BYTES].decode("utf-8", errors="ignore")
    collapsed = collapsed.strip()
    return collapsed or "semantic barrier"


TARGET_METRIC_MAX_DEPTH = 64
TargetMetricValue: TypeAlias = (
    int | float | str | bool | None
    | list["TargetMetricValue"] | dict[str, "TargetMetricValue"]
)


def valid_target_metric_value(value: object) -> bool:
    """Admit finite, UTF-8 JSON research values with exact Python integers.

    Scientific values have a depth limit and count towards their containing
    document's byte budget. Control scalar and collection limits do not apply.
    """
    return _target_metric_shape(value) is not None


def _target_metric_shape(
    value: object, *, starting_depth: int = 0,
    failures: list[dict[str, object]] | None = None,
) -> tuple[int, int] | None:
    """Return subtree depth and exact canonical byte size without expanding aliases.

    Memoization is local to this validation. It neither trusts mutable values
    across calls nor lets repeated in-memory subtrees evade the byte budget.
    """
    active: set[int] = set()
    shapes: dict[int, tuple[int, int]] = {}

    def invalid(path: str, item: object, rule: str, **details: object) -> None:
        if failures is not None and not failures:
            failures.append({"path": path, "actual_type": type(item).__name__,
                "rule": rule, **details})

    def measure(item: object, depth: int, path: str) -> tuple[int, int] | None:
        if depth > TARGET_METRIC_MAX_DEPTH:
            invalid(path, item, "scientific_depth", actual_depth=depth,
                limit=TARGET_METRIC_MAX_DEPTH)
            return None
        if type(item) not in {list, dict}:
            if item is None:
                return 0, 4
            if type(item) is bool:
                return 0, 4 if item else 5
            if type(item) is float:
                if math.isfinite(item):
                    return 0, len(repr(item))
                invalid(path, item, "finite_json_value")
                return None
            if type(item) not in {int, str}:
                invalid(path, item, "finite_json_value")
                return None
            try:
                if type(item) is int:
                    return 0, len(str(item))
                encoded = json.dumps(item, ensure_ascii=False, allow_nan=False,
                    separators=(",", ":")).encode("utf-8")
            except UnicodeError:
                invalid(path, item, "valid_utf8")
                return None
            except (ValueError, TypeError):
                invalid(path, item, "json_encoding_capacity")
                return None
            return 0, len(encoded)
        identity = id(item)
        if identity in active:
            invalid(path, item, "acyclic_json_tree")
            return None
        if identity in shapes:
            shape = shapes[identity]
            if depth + shape[0] > TARGET_METRIC_MAX_DEPTH:
                invalid(path, item, "scientific_depth", actual_depth=depth + shape[0],
                    limit=TARGET_METRIC_MAX_DEPTH)
                return None
            return shape
        active.add(identity)
        height, size = 0, 2 + max(0, len(item) - 1)
        children = item if type(item) is list else item.items()
        for index, child in enumerate(children):
            child_path = f"{path}[{index}]"
            if type(item) is dict:
                key, child = child
                if type(key) is not str:
                    invalid(path, key, "string_object_key")
                    return None
                child_path = path + "[" + json.dumps(key[:80], ensure_ascii=True) + "]"
                key_shape = measure(key, depth + 1, child_path)
                if key_shape is None:
                    return None
                size += key_shape[1] + 1
            shape = measure(child, depth + 1, child_path)
            if shape is None:
                return None
            height = max(height, shape[0] + 1)
            size += shape[1]
        active.remove(identity)
        shapes[identity] = height, size
        return height, size

    return measure(value, starting_depth, "$")


def _copy_target_metric_value(value: TargetMetricValue) -> TargetMetricValue:
    if type(value) is list:
        return [_copy_target_metric_value(item) for item in value]
    if type(value) is dict:
        return {key: _copy_target_metric_value(item) for key, item in value.items()}
    return value


def decode_target_metric_values(value: object) -> tuple[TargetMetricValue, ...]:
    """Decode only the metric-values field, without opening other Bundle fields."""
    if type(value) is not list:
        raise TypeError("non-canonical Target metric values")
    size = 2 + max(0, len(value) - 1)
    for item in value:
        shape = _target_metric_shape(item)
        if shape is None:
            raise TypeError("non-canonical Target metric values")
        size += shape[1]
        # The scientific branch alone cannot exceed its enclosing Bundle root.
        # Check before copying an in-memory DAG into an expanded JSON tree.
        if size > BUNDLE_ROOT_MAX_SERIALIZED_BYTES:
            raise _bundle_byte_capacity_error("Target metric values", size,
                BUNDLE_ROOT_MAX_SERIALIZED_BYTES, lower_bound=True)
    return tuple(_copy_target_metric_value(item) for item in value)


class BundleProtocolError(ValueError):
    """A Bundle-facing value is missing, open-shaped, stale, or non-canonical."""

    def __init__(self, message: str, details: dict[str, object] | None = None):
        super().__init__(message)
        self.details = details


def _bundle_byte_capacity_error(
    name: str, actual: int, limit: int, *, lower_bound: bool = False,
) -> BundleProtocolError:
    qualifier = "at least " if lower_bound else ""
    return BundleProtocolError(
        f"{name} exceeds the root projection byte budget: {qualifier}{actual} UTF-8 bytes; limit {limit}",
        {"category": "technical_capacity", "path": "$", "rule": "serialized_utf8_bytes",
         "actual_bytes": actual, "actual_is_lower_bound": lower_bound, "limit": limit},
    )


@dataclass(frozen=True, slots=True)
class StageRunRequest:
    request_ref: str
    formal_plan_ref: str
    formal_plan_content_hash_ref: str
    typed: bool
    currentness_known: bool
    current: bool
    root_execution_fence_current: bool


@dataclass(frozen=True, slots=True)
class HeldFixedBinding:
    semantic_slot: str
    implementation_revision_ref: str


@dataclass(frozen=True, slots=True)
class ContentBindingProof:
    subject_ref: str
    content_hash_ref: str


@dataclass(frozen=True, slots=True)
class ReceiptProof:
    receipt_ref: str
    subject_ref: str
    verified: bool
    currentness_known: bool
    current: bool


@dataclass(frozen=True, slots=True)
class ExperimentBrief:
    """Normalized completion cells; this does not extend the Plan schema."""

    experiment_key: str
    semantic_delta: str
    held_fixed_slots: Tuple[str, ...]
    required_measurement_unit_keys: Tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FormalPlan:
    formal_plan_ref: str
    briefs: Tuple[ExperimentBrief, ...]
    content_binding: ContentBindingProof
    acceptance_receipt: ReceiptProof


@dataclass(frozen=True, slots=True)
class CodeReviewRecord:
    code_changed: bool
    disposition: str
    candidate_revision_ref: str
    reviewed_revision_ref: Optional[str]
    fixed_base_ref: Optional[str]
    diff_ref: Optional[str]
    review_ref: Optional[str]
    review_parent_session_ref: Optional[str]
    reviewer_session_ref: Optional[str]
    reviewer_spawn_evidence_ref: Optional[str]
    unresolved_standards_findings: int = 0
    unresolved_spec_findings: int = 0


@dataclass(frozen=True, slots=True)
class RevisionEvidenceProof:
    evidence_ref: str
    subject_revision_ref: str


@dataclass(frozen=True, slots=True)
class ResultReviewRecord:
    reviewed_evaluation_attempt_ref: str
    reviewed_metric_result_ref: str
    reviewed_asset_manifest_ref: str
    review_ref: str
    review_parent_session_ref: str
    reviewer_session_ref: str
    reviewer_spawn_evidence_ref: str
    unresolved_findings: int = 0


@dataclass(frozen=True, slots=True)
class CodeReviewScope:
    candidate_revision_binding: ContentBindingProof
    target_spec_binding: ContentBindingProof
    target_spec_acceptance_receipt: ReceiptProof
    formal_plan_binding: ContentBindingProof
    formal_plan_acceptance_receipt: ReceiptProof
    experiment_keys: Tuple[str, ...]
    semantic_deltas: Tuple[str, ...]
    held_fixed_bindings: Tuple[HeldFixedBinding, ...]
    accepted_input_refs: Tuple[str, ...]
    reuse_provenance_refs: Tuple[str, ...]
    repository_standards_refs: Tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TargetExecutionPreflight:
    target_ref: str
    target_run_ref: str
    implementation_revision_ref: str
    implementation_acceptance_receipt: ReceiptProof
    target_spec_acceptance_receipt: ReceiptProof
    candidate_ready_evidence: RevisionEvidenceProof
    self_check_evidence: Tuple[RevisionEvidenceProof, ...]
    review_scope: CodeReviewScope
    code_review: CodeReviewRecord
    code_review_evidence_binding: Optional[ContentBindingProof]
    code_review_evidence_receipt: Optional[ReceiptProof]


@dataclass(frozen=True, slots=True)
class ProtocolAggregationProof:
    protocol_version_ref: str
    part_keys: Tuple[str, ...]
    aggregation_rule_ref: str
    aggregation_evidence_binding: ContentBindingProof
    aggregation_evidence_receipt: ReceiptProof


@dataclass(frozen=True, slots=True)
class ProtocolPart:
    part_key: str
    protocol_version_ref: str


@dataclass(frozen=True, slots=True)
class RouteSpec:
    route_ref: str
    known_external_operation_refs: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TargetCandidate:
    """Session-local candidate; never a formal Target identity by itself."""

    local_label: str
    experiment_keys: Tuple[str, ...]
    measurement_unit_keys: Tuple[str, ...]
    held_fixed_bindings: Tuple[HeldFixedBinding, ...]
    implementation_revision_ref: Optional[str]
    code_changed: bool
    routes: Tuple[RouteSpec, ...]
    depends_on_labels: Tuple[str, ...] = ()
    direct_accepted_input_asset_refs: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StrategyUpdate:
    revision: int
    candidates: Tuple[TargetCandidate, ...]
    requires_accepted_labels: Tuple[str, ...] = ()
    strategy_complete: bool = False


@dataclass(frozen=True, slots=True)
class TargetBinding:
    local_label: str
    target_ref: str
    target_spec_binding: Optional[ContentBindingProof] = None
    target_spec_acceptance_receipt: Optional[ReceiptProof] = None


@dataclass(frozen=True, slots=True)
class AcceptedInputAssetProof:
    asset_ref: str
    rm_acceptance_receipt: ReceiptProof
    rg_role_receipt: ReceiptProof
    selection_ref: Optional[str] = None
    selection_path: Optional[str] = None
    asset_version_ref: Optional[str] = None

    @property
    def input_ref(self) -> str:
        return self.selection_ref or self.asset_ref


@dataclass(frozen=True, slots=True)
class TargetWorkHandle:
    target_ref: str
    target_run_ref: str
    root_session_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    execution_input_binding_ref: str
    execution_input_binding_receipt: ReceiptProof
    accepted_input_target_commit_refs: Tuple[str, ...]
    accepted_input_asset_proofs: Tuple[AcceptedInputAssetProof, ...]
    recoverable: bool


@dataclass(frozen=True, slots=True)
class TargetLaunchRequest:
    target_ref: str
    target_spec_binding: ContentBindingProof
    target_spec_acceptance_receipt: ReceiptProof
    accepted_input_target_commit_refs: Tuple[str, ...]
    accepted_input_asset_refs: Tuple[str, ...]
    recoverable_required: bool


@dataclass(frozen=True, slots=True)
class TargetLaunchAck:
    target_ref: str
    operation_ref: str


@dataclass(frozen=True, slots=True)
class TargetControlRequest:
    target_ref: str
    intent_ref: str


@dataclass(frozen=True, slots=True)
class TargetControlAck:
    target_ref: str
    intent_ref: str
    operation_ref: str


@dataclass(frozen=True, slots=True)
class TargetFrontierEntry:
    target_ref: str
    target_spec_binding: ContentBindingProof
    target_spec_acceptance_receipt: ReceiptProof
    state_revision: int
    state: str
    current_handle: TargetWorkHandle
    terminal_fact_ref: Optional[str]
    currentness_known: bool
    current: bool


@dataclass(frozen=True, slots=True)
class StopDecisionProof:
    stop_basis: str
    decision_ref: str
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: str
    frozen_rule_ref: Optional[str]
    protocol_version_ref: Optional[str]
    termination_receipt: ReceiptProof
    process_tree_drained: bool


@dataclass(frozen=True, slots=True)
class MonitorObservation:
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    mode: str
    cursor: int
    after_cursor: Optional[int]
    status_revision: int
    after_status_revision: Optional[int] = None
    limit: int = 200
    stop_decision: Optional[StopDecisionProof] = None


@dataclass(frozen=True, slots=True)
class TechnicalBlocker:
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    blocker_ref: str
    blocker_receipt: ReceiptProof
    reason: str
    recovery_ready: bool
    old_session_fenced: bool = False
    recovery_pack_complete: bool = False
    recovery_receipt: Optional[ReceiptProof] = None
    replacement_implementation_revision_ref: Optional[str] = None
    bundle_decision_required: bool = False
    escalation_scope: Optional[str] = None
    pending_obligation_refs: Tuple[str, ...] = ()
    escalation_evidence: Optional[ContentBindingProof] = None
    escalation_receipt: Optional[ReceiptProof] = None
    origin: str = "system"
    attempted_work: Optional[str] = None
    evidence_refs: Tuple[str, ...] = ()
    required_changes: Tuple[str, ...] = ()
    asset_manifest_ref: Optional[str] = None
    asset_manifest_sha256: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ExecutionInputBindingProof:
    binding_ref: str
    subject_ref: str
    input_refs: Tuple[str, ...]
    acceptance_receipt: ReceiptProof


@dataclass(frozen=True, slots=True)
class AcceptedMeasurementClosure:
    target_ref: str
    target_run_ref: str
    target_commit_ref: str
    experiment_keys: Tuple[str, ...]
    measurement_unit_key: str
    variant_run_ref: str
    evaluation_ref: Optional[str]
    protocol_version_ref: str
    evaluation_attempt_ref: Optional[str]
    metric_result_ref: Optional[str]
    metric_values: Tuple[TargetMetricValue, ...]
    asset_manifest_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    checkpoint_artifact_refs: Tuple[str, ...]
    implementation_revision_ref: str
    held_fixed_bindings: Tuple[HeldFixedBinding, ...]
    implementation_provenance_refs: Tuple[str, ...]
    variant_run_input_binding: ExecutionInputBindingProof
    evaluation_attempt_input_binding: Optional[ExecutionInputBindingProof]
    rm_asset_receipt: ReceiptProof
    ar_execution_receipt: ReceiptProof
    rg_formal_measurement_receipt: Optional[ReceiptProof]
    rg_target_commit_receipt: ReceiptProof
    code_review: Optional[CodeReviewRecord]
    result_review: Optional[ResultReviewRecord]
    formal_measurement_accepted: bool
    currentness_known: bool
    current: bool
    root_completion_receipt: Optional[ReceiptProof] = None
    protocol_internal_parts: Tuple[ProtocolPart, ...] = ()
    protocol_aggregation_proof: Optional[ProtocolAggregationProof] = None


@dataclass(frozen=True, slots=True)
class ExternalOperationReconciliation:
    operation_ref: str
    receipt: ReceiptProof
    outcome: str


@dataclass(frozen=True, slots=True)
class RouteDisposition:
    disposition_ref: str
    route_ref: str
    experiment_keys: Tuple[str, ...]
    outcome: str
    required_changes: Tuple[str, ...]
    evidence_refs: Tuple[str, ...]
    external_reconciliations: Tuple[ExternalOperationReconciliation, ...] = ()


@dataclass(frozen=True, slots=True)
class SemanticBarrier:
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: str
    execution_fence_ref: str
    experiment_keys: Tuple[str, ...]
    reason: str
    route_dispositions: Tuple[RouteDisposition, ...]
    attempted_work: Optional[str] = None
    evidence_refs: Tuple[str, ...] = ()
    required_changes: Tuple[str, ...] = ()
    asset_manifest_ref: Optional[str] = None
    asset_manifest_sha256: Optional[str] = None


@dataclass(frozen=True, slots=True)
class GoalWorkDisposition:
    """Framework-authored non-scientific disposition of admitted Target work."""

    disposition: str
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: Optional[str]
    execution_fence_ref: Optional[str]
    terminal_fact_ref: str
    goal_work_intent_ref: str
    goal_revision_ref: str
    goal_revision_receipt_ref: str
    goal_revision_receipt_hash: str
    reason: str
    retention_kind: Optional[str]
    custody_refs: Tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UnlaunchedTargetCancellation:
    """1A minimal terminal for Targets cancelled before any ar_target_launches row."""

    target_ref: str
    barrier_kind: str
    origin: str
    reason: str
    terminal_fact_ref: str
    kind: str = "UnlaunchedTargetCancellation"


TargetTerminal = Union[
    TechnicalBlocker,
    AcceptedMeasurementClosure,
    SemanticBarrier,
    GoalWorkDisposition,
    UnlaunchedTargetCancellation,
]


@dataclass(frozen=True, slots=True)
class TargetRunHandoff:
    handle_history: Tuple[TargetWorkHandle, ...]
    code_review_preflights: Tuple[TargetExecutionPreflight, ...]
    stop_decisions: Tuple[StopDecisionProof, ...]
    recovered_blockers: Tuple[TechnicalBlocker, ...]
    recovery_evidence_refs: Tuple[str, ...]
    terminal: TargetTerminal


@dataclass(frozen=True, slots=True)
class TargetWorkNotice:
    notice_ref: str
    sequence: int
    terminal_transition_ref: str
    kind: str
    target_ref: str
    target_run_ref: str
    execution_attempt_ref: Optional[str]
    execution_fence_ref: Optional[str]
    terminal_fact_ref: str
    handoff_manifest_ref: str
    handoff_manifest_sha256: str
    compact_reason: str
    pending_obligation_refs: Tuple[str, ...]
    payload_sha256: str


@dataclass(frozen=True, slots=True)
class BundleInboxBatch:
    after_cursor: int
    next_cursor: int
    generation: int
    notices: Tuple[TargetWorkNotice, ...]


@dataclass(frozen=True, slots=True)
class BundlePause:
    stage_request_ref: str
    formal_plan_ref: str
    inbox_cursor: int
    inbox_generation: int
    active_target_refs: Tuple[str, ...]
    reason: str = "waiting_for_target_notice"


@dataclass(frozen=True, slots=True)
class BundleReplanBasis:
    work_summary: str
    limitations: Tuple[str, ...] = ()
    unfinished_work: Tuple[str, ...] = ()
    next_focus: str = ""


@dataclass(frozen=True, slots=True)
class BundleReportTargetOutcome:
    target_ref: str
    local_label: str
    status: str
    target_commit_ref: Optional[str] = None
    handoff_manifest_ref: Optional[str] = None
    summary: str = ""
    experiment_keys: Tuple[str, ...] = ()
    execution_status: Optional[str] = None
    evaluation_status: Optional[str] = None
    variant_run_ref: Optional[str] = None
    evaluation_attempt_ref: Optional[str] = None
    metric_result_ref: Optional[str] = None


@dataclass(frozen=True, slots=True)
class BundleBriefReport:
    brief_key: str
    execution: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class BundleEscalation:
    kind: str
    reason: str
    details: str = ""


@dataclass(frozen=True, slots=True)
class BundleReport:
    disposition: str
    stage_request_ref: str
    formal_plan_ref: str
    accepted_target_commit_refs: Tuple[str, ...]
    accepted_evaluation_attempt_refs: Tuple[str, ...]
    metric_result_refs: Tuple[str, ...]
    execution_attempt_refs: Tuple[str, ...]
    execution_fence_refs: Tuple[str, ...]
    checkpoint_artifact_refs: Tuple[str, ...]
    realized_experiment_keys: Tuple[str, ...]
    remaining_experiment_keys: Tuple[str, ...]
    blocker_refs: Tuple[str, ...] = ()
    semantic_change_required: Tuple[str, ...] = ()
    evidence_refs: Tuple[str, ...] = ()
    route_disposition_refs: Tuple[str, ...] = ()
    reconciliation_receipt_refs: Tuple[str, ...] = ()
    owner_receipt_refs: Tuple[str, ...] = ()
    stop_decision_refs: Tuple[str, ...] = ()
    recovery_evidence_refs: Tuple[str, ...] = ()
    code_review_preflights: Tuple[TargetExecutionPreflight, ...] = ()
    code_review_refs: Tuple[str, ...] = ()
    result_reviews: Tuple[ResultReviewRecord, ...] = ()
    result_review_refs: Tuple[str, ...] = ()
    reviewer_session_refs: Tuple[str, ...] = ()
    reviewer_spawn_evidence_refs: Tuple[str, ...] = ()
    provenance: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
    target_outcomes: Tuple[BundleReportTargetOutcome, ...] = ()
    replan_synthesis: Optional[BundleReplanBasis] = None
    brief_reports: Tuple[BundleBriefReport, ...] = ()
    notes: str = ""
    escalation: Optional[BundleEscalation] = None


_CANONICAL_TYPES = frozenset(
    {
        StageRunRequest,
        HeldFixedBinding,
        ContentBindingProof,
        ReceiptProof,
        ExperimentBrief,
        FormalPlan,
        CodeReviewRecord,
        RevisionEvidenceProof,
        ResultReviewRecord,
        CodeReviewScope,
        TargetExecutionPreflight,
        ProtocolAggregationProof,
        ProtocolPart,
        RouteSpec,
        TargetCandidate,
        StrategyUpdate,
        TargetBinding,
        AcceptedInputAssetProof,
        TargetWorkHandle,
        TargetLaunchRequest,
        TargetLaunchAck,
        TargetControlRequest,
        TargetControlAck,
        TargetFrontierEntry,
        StopDecisionProof,
        MonitorObservation,
        TechnicalBlocker,
        ExecutionInputBindingProof,
        AcceptedMeasurementClosure,
        ExternalOperationReconciliation,
        RouteDisposition,
        SemanticBarrier,
        GoalWorkDisposition,
        UnlaunchedTargetCancellation,
        TargetRunHandoff,
        TargetWorkNotice,
        BundleInboxBatch,
        BundlePause,
        BundleReplanBasis,
        BundleReportTargetOutcome,
        BundleBriefReport,
        BundleEscalation,
        BundleReport,
    }
)

_DUPLICATE_SENSITIVE_TYPES = frozenset(
    {
        AcceptedInputAssetProof,
        ContentBindingProof,
        ExecutionInputBindingProof,
        ProtocolAggregationProof,
        ReceiptProof,
        RevisionEvidenceProof,
        StopDecisionProof,
        TargetExecutionPreflight,
        TargetWorkHandle,
    }
)


@lru_cache(maxsize=None)
def _type_hints(record_type: type) -> dict[str, object]:
    return get_type_hints(record_type)


def _matches_annotation(value: object, annotation: object) -> bool:
    if annotation is Any:
        return True
    origin = get_origin(annotation)
    if origin in {Union, UnionType}:
        return any(_matches_annotation(value, option) for option in get_args(annotation))
    if origin is tuple:
        if type(value) is not tuple:
            return False
        arguments = get_args(annotation)
        if len(arguments) == 2 and arguments[1] is Ellipsis:
            return all(_matches_annotation(item, arguments[0]) for item in value)
        return len(value) == len(arguments) and all(
            _matches_annotation(item, expected)
            for item, expected in zip(value, arguments, strict=True)
        )
    if annotation is float:
        return type(value) is float
    if annotation in {str, int, bool, type(None)}:
        return type(value) is annotation
    if isinstance(annotation, type) and is_dataclass(annotation):
        return type(value) is annotation
    return False


def projection_plain_value(value: object) -> object:
    """Return the canonical JSON-ready projection without mutable aliases."""

    if is_dataclass(value):
        projected = {
            item.name: ([_copy_target_metric_value(metric) for metric in value.metric_values]
                        if type(value) is AcceptedMeasurementClosure and item.name == "metric_values"
                        else projection_plain_value(getattr(value, item.name)))
            for item in fields(value)
        }
        # ``root_completion_receipt`` is an additive wire discriminator.  Its
        # absence keeps every pre-existing/native closure byte-for-byte
        # canonical; only the new root variant emits the field.
        if (
            type(value) is AcceptedMeasurementClosure
            and value.root_completion_receipt is None
        ):
            projected.pop("root_completion_receipt")
        return projected
    if type(value) is tuple:
        return [projection_plain_value(item) for item in value]
    return value


def canonical_projection_bytes(value: object, name: str = "Bundle projection") -> bytes:
    try:
        encoded = json.dumps(
            projection_plain_value(value),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        )
        return encoded.encode("utf-8")
    except (TypeError, ValueError, OverflowError, UnicodeError, RecursionError) as error:
        raise BundleProtocolError(name + " is not canonical UTF-8 JSON") from error


def validate_closed_bundle_projection(
    value: object,
    name: str = "Bundle projection",
    *,
    max_serialized_bytes: int = BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
) -> str:
    """Validate one closed, exact-type, bounded Bundle-facing root value."""

    from meta_research.plan_contract import PLAN_TEXT_MAX_CHARS

    if (
        type(max_serialized_bytes) is not int
        or max_serialized_bytes < 1
        or max_serialized_bytes > BUNDLE_ROOT_MAX_SERIALIZED_BYTES
    ):
        raise BundleProtocolError("Bundle projection budget is invalid")
    state = {"nodes": 0, "scalar_bytes": 0}

    def add_scalar_bytes(size: int) -> None:
        state["scalar_bytes"] += size
        if state["scalar_bytes"] > max_serialized_bytes:
            raise _bundle_byte_capacity_error(name, state["scalar_bytes"],
                max_serialized_bytes, lower_bound=True)

    def visit(item_value: object, *, plan_text: bool = False,
              synthesis_commit_refs: tuple[str, ...] | None = None) -> None:
        state["nodes"] += 1
        if state["nodes"] > BUNDLE_ROOT_MAX_NODES:
            raise BundleProtocolError(name + " exceeds the root projection node budget")
        if is_dataclass(item_value):
            if type(item_value) not in _CANONICAL_TYPES:
                raise BundleProtocolError(name + " contains a non-canonical record type")
            hints = _type_hints(type(item_value))
            for item in fields(item_value):
                field_value = getattr(item_value, item.name)
                if type(item_value) is AcceptedMeasurementClosure and item.name == "metric_values":
                    if type(field_value) is not tuple:
                        raise BundleProtocolError(name + " field metric_values has a non-canonical schema type")
                    # The scientific branch has its own JSON/depth semantics;
                    # do not reapply control node, tuple, string or integer caps.
                    add_scalar_bytes(2 + max(0, len(field_value) - 1))
                    for value in field_value:
                        shape = _target_metric_shape(value)
                        if shape is None:
                            raise BundleProtocolError(name + " field metric_values has a non-canonical schema type")
                        add_scalar_bytes(shape[1])
                    continue
                if not _matches_annotation(field_value, hints.get(item.name)):
                    raise BundleProtocolError(
                        f"{name} field {item.name} has a non-canonical schema type"
                    )
                # These fields copy accepted Plan prose, closing notes, or bounded replan synthesis.
                inherited_plan_text = (
                    type(item_value) is ExperimentBrief and item.name == "semantic_delta"
                ) or (
                    type(item_value) is CodeReviewScope and item.name == "semantic_deltas"
                ) or (
                    type(item_value) is BundleReplanBasis
                ) or (
                    type(item_value) is BundleReport and item.name in {"semantic_change_required", "notes"}
                ) or (
                    type(item_value) is BundleBriefReport and item.name == "note"
                ) or (
                    type(item_value) is BundleEscalation and item.name in {"reason", "details"}
                ) or (
                    type(item_value) is BundleReportTargetOutcome and item.name == "summary"
                ) or (
                    type(item_value) in {SemanticBarrier, TechnicalBlocker} and item.name in {"reason", "attempted_work"}
                )
                visit(field_value, plan_text=inherited_plan_text)
            return
        if type(item_value) is tuple:
            if len(item_value) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS:
                raise BundleProtocolError(name + " contains an oversized tuple")
            seen: set[object] = set()
            for nested in item_value:
                visit(nested, plan_text=plan_text,
                      synthesis_commit_refs=synthesis_commit_refs)
                if type(nested) in _DUPLICATE_SENSITIVE_TYPES:
                    if nested in seen:
                        raise BundleProtocolError(name + " contains an exact duplicate proof")
                    seen.add(nested)
            return
        if type(item_value) is str:
            try:
                encoded = item_value.encode("utf-8")
            except UnicodeError as error:
                raise BundleProtocolError(name + " is not valid UTF-8 text") from error
            oversized = (
                len(item_value) > PLAN_TEXT_MAX_CHARS if plan_text
                else len(encoded) > BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES
            )
            if oversized:
                raise BundleProtocolError(name + " contains oversized text")
            add_scalar_bytes(len(canonical_projection_bytes(item_value, name + " text")))
            return
        if type(item_value) is int:
            if abs(item_value) > BUNDLE_CANONICAL_INTEGER_MAX_ABS:
                raise BundleProtocolError(name + " contains an oversized integer")
            add_scalar_bytes(len(str(item_value)))
            return
        if type(item_value) is float:
            if not math.isfinite(item_value):
                raise BundleProtocolError(name + " contains a non-finite number")
            add_scalar_bytes(len(repr(item_value)))
            return
        if type(item_value) is bool:
            add_scalar_bytes(4 if item_value else 5)
            return
        if item_value is None:
            add_scalar_bytes(4)
            return
        raise BundleProtocolError(name + " contains a non-canonical value type")

    try:
        visit(value)
        serialized = canonical_projection_bytes(value, name)
    except RecursionError as error:
        raise BundleProtocolError(name + " contains a recursive projection") from error
    if len(serialized) > max_serialized_bytes:
        raise _bundle_byte_capacity_error(name, len(serialized), max_serialized_bytes)
    return hashlib.sha256(serialized).hexdigest()


def validate_receipt_proof(receipt: ReceiptProof, *, subject_ref: str) -> None:
    validate_closed_bundle_projection(receipt, "ReceiptProof")
    if (
        not receipt.receipt_ref.strip()
        or receipt.subject_ref != subject_ref
        or receipt.verified is not True
        or receipt.currentness_known is not True
        or receipt.current is not True
    ):
        raise BundleProtocolError("receipt proof is absent, stale, or subject-drifted")


def validate_target_launch_request(request: TargetLaunchRequest) -> str:
    """Validate the exact prototype launch envelope before any side effect."""

    digest = validate_closed_bundle_projection(request, "TargetLaunchRequest")
    if (
        not request.target_ref.strip()
        or request.target_spec_binding.subject_ref != request.target_ref
        or len(request.target_spec_binding.content_hash_ref) != 64
        or request.recoverable_required is not True
        or request.accepted_input_target_commit_refs
        != tuple(sorted(set(request.accepted_input_target_commit_refs)))
        or request.accepted_input_asset_refs
        != tuple(sorted(set(request.accepted_input_asset_refs)))
        or any(not value.strip() for value in request.accepted_input_target_commit_refs)
        or any(not value.strip() for value in request.accepted_input_asset_refs)
    ):
        raise BundleProtocolError("Target launch request is not canonical")
    validate_receipt_proof(
        request.target_spec_acceptance_receipt,
        subject_ref=request.target_spec_binding.content_hash_ref,
    )
    return digest


def validate_target_launch_ack(
    ack: TargetLaunchAck, request: TargetLaunchRequest
) -> str:
    digest = validate_closed_bundle_projection(ack, "TargetLaunchAck")
    if ack.target_ref != request.target_ref or not ack.operation_ref.strip():
        raise BundleProtocolError("Target launch acknowledgement is invalid")
    return digest


def validate_target_work_notice(notice: TargetWorkNotice) -> str:
    digest = validate_closed_bundle_projection(
        notice,
        "TargetWorkNotice",
        max_serialized_bytes=BUNDLE_NOTICE_MAX_SERIALIZED_BYTES,
    )
    try:
        reason_bytes = notice.compact_reason.encode("utf-8")
    except UnicodeError as error:
        raise BundleProtocolError("TargetWorkNotice reason is not UTF-8") from error
    refs = (
        notice.notice_ref,
        notice.terminal_transition_ref,
        notice.target_ref,
        notice.target_run_ref,
        notice.terminal_fact_ref,
        notice.handoff_manifest_ref,
    )
    execution_refs = (
        notice.execution_attempt_ref,
        notice.execution_fence_ref,
    )
    if (
        notice.sequence < 1
        or notice.kind
        not in {
            "target_completed",
            "coordination_required",
            "semantic_change_required",
            "authorization_declined",
            "dependency_cancelled",
            "goal_cancelled",
            "technical_blocker",
        }
        or not notice.compact_reason.strip()
        or "\n" in notice.compact_reason
        or "\r" in notice.compact_reason
        or len(notice.compact_reason) > BUNDLE_NOTICE_REASON_MAX_CHARS
        or len(reason_bytes) > BUNDLE_NOTICE_REASON_MAX_UTF8_BYTES
        or len(notice.pending_obligation_refs)
        > BUNDLE_NOTICE_MAX_PENDING_OBLIGATIONS
        or len(set(notice.pending_obligation_refs))
        != len(notice.pending_obligation_refs)
        or any(not value.strip() for value in refs + notice.pending_obligation_refs)
        or (
            any(value is None for value in execution_refs)
            and not (
                notice.kind
                in {
                    "semantic_change_required",
                    "authorization_declined",
                    "dependency_cancelled",
                    "goal_cancelled",
                    "technical_blocker",
                }
                and execution_refs == (None, None)
            )
        )
        or any(
            value is not None and not value.strip() for value in execution_refs
        )
        or any(
            len(value.encode("utf-8")) > BUNDLE_NOTICE_REF_MAX_UTF8_BYTES
            for value in refs + notice.pending_obligation_refs
        )
        or any(
            value is not None
            and len(value.encode("utf-8")) > BUNDLE_NOTICE_REF_MAX_UTF8_BYTES
            for value in execution_refs
        )
        or len(notice.handoff_manifest_sha256) != 64
        or len(notice.payload_sha256) != 64
    ):
        raise BundleProtocolError("TargetWorkNotice is invalid")
    return digest


def validate_bundle_inbox_batch(batch: BundleInboxBatch) -> str:
    digest = validate_closed_bundle_projection(
        batch,
        "BundleInboxBatch",
        max_serialized_bytes=BUNDLE_INBOX_BATCH_MAX_SERIALIZED_BYTES,
    )
    if (
        batch.after_cursor < 0
        or batch.next_cursor < batch.after_cursor
        or batch.generation < 0
        or len(batch.notices) > BUNDLE_INBOX_BATCH_MAX_NOTICES
        or tuple(notice.sequence for notice in batch.notices)
        != tuple(range(batch.after_cursor + 1, batch.next_cursor + 1))
    ):
        raise BundleProtocolError("Bundle Inbox batch is invalid")
    for notice in batch.notices:
        validate_target_work_notice(notice)
    return digest


def is_target_root_interruption(terminal: object) -> bool:
    return (type(terminal) is TechnicalBlocker
            and terminal.reason == "provider_terminal_proof_missing")


def validate_target_run_handoff(handoff: TargetRunHandoff) -> str:
    digest = validate_closed_bundle_projection(
        handoff,
        "TargetRunHandoff",
        max_serialized_bytes=BUNDLE_HANDOFF_MAX_SERIALIZED_BYTES,
    )
    terminal = handoff.terminal
    if is_target_root_interruption(terminal):
        if (not handoff.handle_history or handoff.code_review_preflights
                or handoff.stop_decisions
                or len(handoff.recovered_blockers) != len(handoff.handle_history) - 1
                or handoff.recovery_evidence_refs != tuple(sorted(set(handoff.recovery_evidence_refs)))):
            raise BundleProtocolError("Target root interruption history is incomplete")
        return digest
    if type(terminal) is UnlaunchedTargetCancellation:
        if (
            terminal.barrier_kind
            not in {"authorization_declined", "dependency_cancelled", "goal_cancelled", "technical_blocker"}
            or terminal.origin != "system"
            or not terminal.target_ref.strip()
            or not terminal.reason.strip()
            or not terminal.terminal_fact_ref.strip()
            or any(
                (
                    handoff.handle_history,
                    handoff.code_review_preflights,
                    handoff.stop_decisions,
                    handoff.recovered_blockers,
                    handoff.recovery_evidence_refs,
                )
            )
        ):
            raise BundleProtocolError("Unlaunched target cancellation handoff is invalid")
        return digest
    if type(terminal) is GoalWorkDisposition:
        _validate_goal_work_disposition(terminal)
        if terminal.disposition == "not_started":
            valid = not any(
                (
                    handoff.handle_history,
                    handoff.code_review_preflights,
                    handoff.stop_decisions,
                    handoff.recovered_blockers,
                    handoff.recovery_evidence_refs,
                )
            )
        else:
            valid = bool(handoff.handle_history) and (
                not handoff.code_review_preflights
                and not handoff.stop_decisions
                and len(handoff.recovered_blockers)
                == len(handoff.handle_history) - 1
                and handoff.recovery_evidence_refs
                == tuple(sorted(set(handoff.recovery_evidence_refs)))
            )
        if not valid:
            raise BundleProtocolError("Goal work handoff is incomplete")
        return digest
    is_root_completion = (
        type(terminal) is AcceptedMeasurementClosure
        and terminal.root_completion_receipt is not None
    )
    is_root_semantic_barrier = (
        type(terminal) is SemanticBarrier
        and terminal.asset_manifest_ref is not None
    )
    is_root_agent_technical_blocker = (
        type(terminal) is TechnicalBlocker
        and terminal.origin == "agent"
        and terminal.asset_manifest_ref is not None
    )
    is_system_stop_technical_blocker = (
        type(terminal) is TechnicalBlocker
        and terminal.origin == "system"
        and terminal.blocker_ref.startswith("system_blocker_")
    )
    if is_system_stop_technical_blocker:
        if handoff.code_review_preflights or handoff.stop_decisions:
            raise BundleProtocolError("System stop TechnicalBlocker handoff is invalid")
        return digest
    if is_root_semantic_barrier or is_root_agent_technical_blocker:
        handle = handoff.handle_history[-1] if handoff.handle_history else None
        if (
            handle is None
            or handoff.code_review_preflights
            or handoff.stop_decisions
            or len(handoff.recovered_blockers) != len(handoff.handle_history) - 1
            or handoff.recovery_evidence_refs != tuple(sorted(set(handoff.recovery_evidence_refs)))
            or handle.target_ref != terminal.target_ref
            or handle.target_run_ref != terminal.target_run_ref
            or handle.execution_attempt_ref != terminal.execution_attempt_ref
            or handle.execution_fence_ref != terminal.execution_fence_ref
        ):
            raise BundleProtocolError("TargetRun root semantic barrier handoff is incomplete")
    elif is_root_completion:
        handle = handoff.handle_history[-1] if handoff.handle_history else None
        if (
            handle is None
            or handoff.code_review_preflights
            or handoff.stop_decisions
            or len(handoff.recovered_blockers)
            != len(handoff.handle_history) - 1
            or bool(handoff.recovered_blockers)
            is not bool(handoff.recovery_evidence_refs)
            or terminal.code_review is not None
            or terminal.result_review is not None
            or handle.target_ref != terminal.target_ref
            or handle.target_run_ref != terminal.target_run_ref
            or handle.execution_attempt_ref != terminal.execution_attempt_ref
            or handle.execution_fence_ref != terminal.execution_fence_ref
        ):
            raise BundleProtocolError("TargetRun root handoff is incomplete")
        validate_receipt_proof(
            terminal.root_completion_receipt,
            subject_ref=terminal.execution_attempt_ref,
        )
    elif (
        not handoff.handle_history
        or not handoff.code_review_preflights
        or len(handoff.recovered_blockers) != len(handoff.handle_history) - 1
    ):
        raise BundleProtocolError("TargetRun handoff is incomplete")
    return digest


def _validate_goal_work_disposition(value: GoalWorkDisposition) -> None:
    refs = (
        value.target_ref,
        value.target_run_ref,
        value.terminal_fact_ref,
        value.goal_work_intent_ref,
        value.goal_revision_ref,
        value.goal_revision_receipt_ref,
    )
    if (
        value.disposition not in {"cancelled", "not_started"}
        or any(not item.strip() for item in refs)
        or len(value.goal_revision_receipt_hash) != 64
        or any(character not in "0123456789abcdef" for character in value.goal_revision_receipt_hash)
        or not value.reason.strip()
        or "\n" in value.reason
        or "\r" in value.reason
        or len(value.reason.encode("utf-8")) > BUNDLE_NOTICE_REASON_MAX_UTF8_BYTES
        or value.custody_refs != tuple(sorted(set(value.custody_refs)))
        or any(not item.strip() for item in value.custody_refs)
    ):
        raise BundleProtocolError("Goal work disposition is invalid")
    if value.disposition == "not_started":
        if (
            value.execution_attempt_ref is not None
            or value.execution_fence_ref is not None
            or value.terminal_fact_ref != value.goal_work_intent_ref
            or value.retention_kind is not None
            or value.custody_refs
        ):
            raise BundleProtocolError("Goal work non-start disposition is invalid")
        return
    if (
        not value.execution_attempt_ref
        or not value.execution_fence_ref
        or value.retention_kind not in {"selected", "pending", "inspected_none"}
        or not value.custody_refs
    ):
        raise BundleProtocolError("Goal work cancellation disposition is invalid")


def validate_bundle_report(report: BundleReport) -> str:
    digest = validate_closed_bundle_projection(report, "BundleReport")
    if report.disposition not in {"closed", "realized", "blocked", "replan_required"}:
        raise BundleProtocolError("Bundle report disposition is invalid")
    if set(report.realized_experiment_keys) & set(report.remaining_experiment_keys):
        raise BundleProtocolError("Bundle report ExperimentKey sets overlap")
    return digest


# ---------------------------------------------------------------------------
# r9 Ticket #09: Canonical 6-field BundleReport & brief_reports validation
# ---------------------------------------------------------------------------

BUNDLE_REPORT_PUBLIC_KEYS: frozenset[str] = frozenset(
    {
        "bundle_report_ref",
        "formal_plan_ref",
        "target_outcomes",
        "brief_reports",
        "notes",
        "escalation",
    }
)
ALLOWED_BRIEF_EXECUTION_VALUES: frozenset[str] = frozenset({"full", "partial", "none"})


def validate_brief_reports(
    *,
    brief_reports: object,
    plan_brief_keys: object,
    executed_brief_keys: set[str] | frozenset[str],
) -> list[dict[str, str]]:
    """Deterministic structural checks on Bundle Agent's brief_reports.

    NEVER infers execution='full' or rejects 'partial'/'none' from committed target counts.
    Checks only:
      1) exact brief_key coverage of Plan.work_briefs (no missing, extra, or duplicate keys);
      2) execution in {'full', 'partial', 'none'};
      3) non-empty note required when execution in {'partial', 'none'};
      4) proven zero-execution brief must be reported as 'none'.
    """
    if not isinstance(plan_brief_keys, (list, tuple)):
        raise BundleProtocolError("plan_brief_keys must be a sequence")
    expected_keys = [str(k).strip() for k in plan_brief_keys if isinstance(k, str) and str(k).strip()]
    expected_set = set(expected_keys)

    if not isinstance(brief_reports, (list, tuple)):
        raise BundleProtocolError("brief_reports must be a list")

    seen: set[str] = set()
    normalized: list[dict[str, str]] = []
    for entry in brief_reports:
        if not isinstance(entry, dict):
            raise BundleProtocolError("each brief_reports item must be an object")
        brief_key = entry.get("brief_key")
        execution = entry.get("execution")
        note = entry.get("note", "")
        if not isinstance(brief_key, str) or not brief_key.strip():
            raise BundleProtocolError("brief_reports.brief_key must be a non-empty string")
        brief_key = brief_key.strip()
        if brief_key in seen:
            raise BundleProtocolError(f"duplicate brief_key in brief_reports: {brief_key!r}")
        if execution not in ALLOWED_BRIEF_EXECUTION_VALUES:
            raise BundleProtocolError(
                f"brief_reports.execution invalid for {brief_key!r}: {execution!r}"
            )
        if not isinstance(note, str):
            raise BundleProtocolError(f"brief_reports.note must be a string for {brief_key!r}")
        if execution in {"partial", "none"} and not note.strip():
            raise BundleProtocolError(
                f"brief_reports.note is required when execution={execution!r} for {brief_key!r}"
            )
        if brief_key not in executed_brief_keys and execution != "none":
            raise BundleProtocolError(
                f"brief_key {brief_key!r} has zero execution in this Bundle and must report execution='none'"
            )
        seen.add(brief_key)
        normalized.append({"brief_key": brief_key, "execution": str(execution), "note": note})

    if seen != expected_set:
        missing = sorted(expected_set - seen)
        extra = sorted(seen - expected_set)
        raise BundleProtocolError(
            f"brief_reports must cover exact Plan.work_briefs keys (missing={missing}, extra={extra})"
        )
    return normalized


def build_bundle_report_6(
    *,
    bundle_report_ref: str,
    formal_plan_ref: str,
    target_outcomes: list[dict[str, object]] | tuple[dict[str, object], ...],
    brief_reports: list[dict[str, str]] | tuple[dict[str, str], ...],
    notes: str,
    escalation: dict[str, object] | None = None,
) -> dict[str, object]:
    """Build the canonical 6-field r9 #09 BundleReport (no target_outcomes truncation)."""
    if not isinstance(bundle_report_ref, str) or not bundle_report_ref.strip():
        raise BundleProtocolError("bundle_report_ref must be a non-empty string")
    if not isinstance(formal_plan_ref, str) or not formal_plan_ref.strip():
        raise BundleProtocolError("formal_plan_ref must be a non-empty string")
    if not isinstance(notes, str):
        raise BundleProtocolError("notes must be a string")
    if escalation is not None and not isinstance(escalation, dict):
        raise BundleProtocolError("escalation must be an object or null")
    return {
        "bundle_report_ref": bundle_report_ref.strip(),
        "formal_plan_ref": formal_plan_ref.strip(),
        "target_outcomes": list(target_outcomes),
        "brief_reports": [dict(item) for item in brief_reports],
        "notes": notes,
        "escalation": escalation,
    }
