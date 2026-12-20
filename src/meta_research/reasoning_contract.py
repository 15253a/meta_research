from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
import math
from typing import cast

from meta_research.owners.common import canonical_hash, OwnerConflict
from meta_research.context_history import validate_history_page

HistoricalEvidenceResolver = Callable[[str], "dict[str, object] | None"]


SCIENTIFIC_OUTCOME_SCHEMA_REF = "meta-research/scientific-outcome-candidate/v1"
REASONING_STAGE_OUTPUT_SCHEMA_REF = "meta-research/reasoning-stage-output/v1"
REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF = (
    "meta-research/reasoning-research-context/v3"
)
REASONING_REVIEW_SCHEMA_REF = "meta-research/reasoning-review/v1"
REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF = (
    "meta-research/reasoning-autonomous-checkpoint/v1"
)
AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF = (
    "meta-research/autonomous-question-scope/v1"
)
AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF = (
    "meta-research/autonomous-question-proposal/v1"
)
NEXT_CYCLE_PROPOSAL_SCHEMA_REF = "meta-research/next-cycle-proposal/v1"
CANDIDATE_COMPLETION_SCHEMA_REF = "meta-research/candidate-completion/v1"
REASONING_SUCCESSOR_ENTRY_STAGES = ("idea", "plan", "reasoning")
SCIENTIFIC_OUTCOMES = frozenset(
    {"affirmed", "denied", "uncertain", "insufficient_evidence"}
)
FORMAL_QUESTION_FIELDS = (
    "title",
    "objective",
    "completion_criteria",
    "background",
    "scope_and_constraints",
)

_OUTCOME_FIELDS = {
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
}
_LITERATURE_EVIDENCE_BASES = {
    "title_lead",
    "citation_context",
    "abstract",
    "verified_fulltext",
}
_SCIENTIFIC_FINDINGS = {"supporting", "negative", "partial", "context"}
from meta_research.plan_contract import UNIFIED_EVIDENCE_ENTITY_KINDS

_SUBSTANTIVE_EVIDENCE_KINDS = {
    "LiteratureRecord",
    "MetricResult",
    # Accepted TargetCommit work (observation, analysis, negative
    # results) is adoptable as a basis without a manufactured
    # measurement; the Agent explains basis, scope and uncertainty.
    "WorkProduct",
    # A verified HumanRequest response (professional human opinion) is
    # adoptable the same way, cited as its exact response identity.
    "HumanInput",
    *UNIFIED_EVIDENCE_ENTITY_KINDS,
}
_DIAGNOSTIC_EVIDENCE_KINDS = {"LogAsset", "AnalysisAsset", "CheckpointArtifact"}
VALID_CITATION_KINDS: tuple[str, ...] = (
    "LiteratureRecord",
    "MetricResult",
    "WorkProduct",
    "HumanInput",
    "LogAsset",
    "AnalysisAsset",
    "CheckpointArtifact",
    "ScientificOutcome",
    "AssetVersion",
    "LiteratureSnapshot",
    *sorted(UNIFIED_EVIDENCE_ENTITY_KINDS),
)
_EVIDENCE_REUSE_LEAF_FIELDS = {
    "schema_ref",
    "kind",
    "role",
    "evidence_ref",
    "evidence_item_ref",
    "source_role_ref",
    "source_variant_run_ref",
    "source_evaluation_attempt_ref",
    "source_subject_kind",
    "source_subject_ref",
    "target_commit_ref",
    "asset_version_ref",
    "evidence_catalog_entry_hash",
    "evidence_use_hashes",
    "evidence_asset_receipt",
    "evidence_role_receipt",
    "formal_measurement_acceptance_receipt",
    "target_commit_acceptance_receipt",
}
_AUTONOMOUS_PROPOSAL_FIELDS = {
    "schema_ref",
    "kind",
    "creation_mode",
    "source_quest_ref",
    "source_cycle_ref",
    "source_reasoning_stage_run_request_ref",
    "source_scientific_outcome_ref",
    "source_question_ref",
    "source_foreground_epoch",
    "question",
    "is_authoritative",
}
_AUTONOMOUS_SCOPE_FIELDS = {
    "schema_ref",
    "kind",
    "creation_mode",
    "mode",
    "source_quest_ref",
    "source_cycle_ref",
    "source_reasoning_stage_run_request_ref",
    "source_scientific_outcome_ref",
    "source_question_ref",
    "source_foreground_epoch",
    "question_blueprint",
    "parent_question_ref",
    "decomposition_basis_refs",
    "entry_stage",
    "typed_skip_basis_refs_by_stage",
    "is_authoritative",
}
_REASONING_SOURCE_FIELDS = {
    "source_quest_ref",
    "source_cycle_ref",
    "source_reasoning_stage_run_request_ref",
    "source_scientific_outcome_ref",
    "source_question_ref",
    "source_foreground_epoch",
}
_RESEARCH_TIME_BASIS_FIELDS = {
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
}
_NEXT_CYCLE_PROPOSAL_FIELDS = _REASONING_SOURCE_FIELDS | {
    "cycle_focus",
    "schema_ref",
    "kind",
    "target_question_ref",
    "target_question_anchor_ref",
    "entry_stage",
    "typed_skip_basis_refs_by_stage",
    "is_authoritative",
    "research_time_basis",
}
CANDIDATE_COMPLETION_BASE_FIELDS = frozenset(
    _REASONING_SOURCE_FIELDS
    | {
        "schema_ref",
        "kind",
        "current_quest_ref",
        "current_goal_revision_ref",
        "completion_milestone_basis_refs",
        "rationale",
        "is_authoritative",
    }
)
CANDIDATE_COMPLETION_OPTIONAL_FIELDS = frozenset(
    {"research_time_basis", "deliverables"}
)
CANDIDATE_COMPLETION_FIELDS = (
    CANDIDATE_COMPLETION_BASE_FIELDS | CANDIDATE_COMPLETION_OPTIONAL_FIELDS
)
_CANDIDATE_COMPLETION_FIELDS = set(CANDIDATE_COMPLETION_FIELDS)
_LEGACY_NEXT_CYCLE_PROPOSAL_FIELDS = _NEXT_CYCLE_PROPOSAL_FIELDS - {
    "research_time_basis"
}
_AUTONOMOUS_SCOPE_FIELDS_WITH_TIME = _AUTONOMOUS_SCOPE_FIELDS | {
    "research_time_basis"
}
_VOLATILE_RESEARCH_TIME_FIELDS = frozenset(
    {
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
    }
)
_DELIVERABLE_ITEM_FIELDS = frozenset({"version_ref", "title", "path"})


def validate_candidate_completion_deliverables(
    deliverables: object,
    *,
    code: str = "candidate_completion_deliverables_invalid",
) -> list[dict[str, object]]:
    """Validate optional CandidateCompletion deliverable bindings."""

    if not isinstance(deliverables, list) or len(deliverables) > 64:
        raise ReasoningContractError(code)
    seen: set[tuple[str, str | None]] = set()
    validated: list[dict[str, object]] = []
    for item in deliverables:
        if not isinstance(item, dict) or set(item) != _DELIVERABLE_ITEM_FIELDS:
            raise ReasoningContractError(code)
        version_ref = _require_text(item.get("version_ref"), code)
        title = _require_text(item.get("title"), code)
        path = item.get("path")
        if path is not None:
            if (
                not isinstance(path, str)
                or not path.strip()
                or path.startswith("/")
                or "\\" in path
                or "\x00" in path
                or any(seg in {"", ".", ".."} for seg in path.split("/"))
            ):
                raise ReasoningContractError(code)
        pair = (version_ref, path)
        if pair in seen:
            raise ReasoningContractError(code)
        seen.add(pair)
        validated.append({"version_ref": version_ref, "title": title, "path": path})
    return validated


def validate_candidate_completion_fields(
    candidate: object,
    *,
    quest_ref: str | None = None,
    code: str = "candidate_completion_invalid",
) -> None:
    """Validate CandidateCompletion key bounds and optional fields."""

    if not isinstance(candidate, dict):
        raise ReasoningContractError(code)
    keys = set(candidate)
    if not (
        CANDIDATE_COMPLETION_BASE_FIELDS <= keys
        and keys <= CANDIDATE_COMPLETION_FIELDS
    ):
        raise ReasoningContractError(code)
    if "deliverables" in candidate:
        validate_candidate_completion_deliverables(
            candidate["deliverables"], code=code
        )
    if "research_time_basis" in candidate and quest_ref is not None:
        _validate_research_time_basis(
            candidate["research_time_basis"], quest_ref=quest_ref
        )


def material_reasoning_outcome_hash(output: dict[str, object]) -> str:
    """Hash Reasoning output stripping system-injected volatile clock fields."""

    normalized = deepcopy(output)
    for key in ("next_cycle_proposal", "candidate_completion", "autonomous_scope"):
        transition = normalized.get(key)
        if isinstance(transition, dict):
            basis = transition.get("research_time_basis")
            if isinstance(basis, dict):
                transition["research_time_basis"] = {
                    field: value
                    for field, value in basis.items()
                    if field not in _VOLATILE_RESEARCH_TIME_FIELDS
                }
    return canonical_hash(normalized)


def bind_autonomous_checkpoint_outcome_ref(
    output: dict[str, object],
    checkpoint: dict[str, object],
) -> dict[str, object]:
    """Bind action='create' outcome_ref back to the original checkpoint outcome_ref."""

    checkpoint_outcome = checkpoint.get("scientific_outcome")
    expected_ref = (
        checkpoint_outcome.get("outcome_ref")
        if isinstance(checkpoint_outcome, dict)
        else None
    )
    if not isinstance(expected_ref, str) or not expected_ref:
        return output
    bound = deepcopy(output)
    outcome = bound.get("scientific_outcome")
    if isinstance(outcome, dict):
        outcome["outcome_ref"] = expected_ref
    scope = bound.get("autonomous_scope")
    if isinstance(scope, dict):
        scope["source_scientific_outcome_ref"] = expected_ref
        skip_basis = scope.get("typed_skip_basis_refs_by_stage")
        if isinstance(skip_basis, dict):
            scope["typed_skip_basis_refs_by_stage"] = {
                stage: [expected_ref] for stage in skip_basis
            }
    return bound


class ReasoningContractError(ValueError):
    """A Reasoning candidate or one of its frozen bindings is invalid."""

    def __init__(self, message: str, *, feedback: str = "") -> None:
        super().__init__(message)
        self.feedback = feedback

    @property
    def detail_code(self) -> str:
        """The machine identifier before any field/value diagnostic."""
        return str(self).partition(":")[0]

    @property
    def diagnostic(self) -> str:
        return str(self) + (": " + self.feedback if self.feedback else "")


def validate_new_reasoning_successor_entry(output: dict[str, object]) -> None:
    """Apply current entry policy to new outputs, not immutable history reads."""

    for field in ("next_cycle_proposal", "autonomous_scope"):
        route = output.get(field)
        if (
            isinstance(route, dict)
            and route.get("entry_stage") not in REASONING_SUCCESSOR_ENTRY_STAGES
        ):
            raise ReasoningContractError("reasoning_next_cycle_entry_stage_forbidden")


def _validate_research_time_basis(
    value: object,
    *,
    quest_ref: str,
) -> None:
    """Validate a provider-returned budget observation and its decision use.

    The field is required by the live Codex output schema.  Older deterministic
    documents remain readable when the field is absent, while any present
    observation must be complete and bound to the same Quest.
    """

    code = "reasoning_research_time_basis_invalid"
    if not isinstance(value, dict) or set(value) != _RESEARCH_TIME_BASIS_FIELDS:
        raise ReasoningContractError(code)
    if (
        value.get("schema_ref") != "meta-research/research-time-basis/v1"
        or value.get("quest_ref") != quest_ref
        or not isinstance(value.get("budget_revision"), str)
        or len(cast(str, value["budget_revision"])) != 64
        or any(
            character not in "0123456789abcdef"
            for character in cast(str, value["budget_revision"])
        )
        or value.get("status")
        not in {"not_started", "running", "paused", "stopped", "completed"}
        or value.get("accuracy") not in {"exact", "unknown"}
        or value.get("decision")
        not in {"continue", "pause", "redirect", "ask_human", "complete", "undetermined"}
    ):
        raise ReasoningContractError(code)
    observed_at = value.get("observed_at")
    if (
        not isinstance(observed_at, (int, float))
        or isinstance(observed_at, bool)
        or not math.isfinite(float(observed_at))
        or observed_at < 0
    ):
        raise ReasoningContractError(code)
    for field in ("used_seconds", "remaining_seconds", "overrun_seconds"):
        seconds = value.get(field)
        if seconds is not None and (
            not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or not math.isfinite(float(seconds))
            or seconds < 0
        ):
            raise ReasoningContractError(code)
    intervals = value.get("unknown_intervals")
    if not isinstance(intervals, list):
        raise ReasoningContractError(code)
    if value.get("accuracy") == "exact" and intervals:
        raise ReasoningContractError(code)
    for interval in intervals:
        if (
            not isinstance(interval, dict)
            or set(interval) != {"start", "end", "reason"}
            or not isinstance(interval.get("start"), (int, float))
            or isinstance(interval.get("start"), bool)
            or not isinstance(interval.get("end"), (int, float))
            or isinstance(interval.get("end"), bool)
            or not math.isfinite(float(interval["start"]))
            or not math.isfinite(float(interval["end"]))
            or interval["start"] < 0
            or interval["end"] < interval["start"]
            or not isinstance(interval.get("reason"), str)
            or not interval["reason"].strip()
        ):
            raise ReasoningContractError(code)
    for field in ("decision_rationale",):
        if not isinstance(value.get(field), str) or not value[field].strip():
            raise ReasoningContractError(code)


@dataclass(frozen=True)
class VerifiedReasoningCompletionLineage:
    """RM-verified immutable lineage for one completion transition."""

    request_ref: str
    content_ref: str
    content_receipt_ref: str
    context_pack_ref: str
    context_pack_hash: str
    source_outcome_ref: str
    transition_ref: str
    transition_hash: str
    quest_ref: str
    goal_revision_ref: str
    completion_milestone_basis_refs: tuple[str, ...]


def plan_evidence_reuse_leaves(
    context_pack: dict[str, object],
) -> list[dict[str, object]]:
    """Validate and normalize a Plan-selected Target evidence closure.

    The ContextPack carries the exact accepted FormalPlan uses and a typed
    issuer-owned leaf for every role selected from each EvidenceRef's exact
    TargetCommit.  Consumers cite the role identity, never the catalog
    identity. Source types locate their Owner and do not limit scientific use.
    """

    plan_input = context_pack.get("plan_evidence_input")
    if not isinstance(plan_input, dict) or plan_input.get("kind") not in {
        "none",
        "accepted",
    }:
        raise ReasoningContractError("reasoning_plan_evidence_binding_invalid")
    if plan_input.get("kind") == "none":
        if set(plan_input) != {"kind", "basis_stage_commit_refs"}:
            raise ReasoningContractError(
                "reasoning_plan_evidence_binding_invalid"
            )
        return []
    _exact_keys(
        plan_input,
        {
            "kind",
            "formal_plan_binding",
            "evidence_reuse_set",
            "evidence_reuse_closure",
        },
        "reasoning_plan_evidence_binding_invalid",
    )
    if not isinstance(plan_input.get("formal_plan_binding"), dict):
        raise ReasoningContractError("reasoning_plan_evidence_binding_invalid")
    uses = plan_input.get("evidence_reuse_set")
    leaves = plan_input.get("evidence_reuse_closure")
    if not isinstance(uses, list) or not isinstance(leaves, list):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    uses_by_ref: dict[str, list[dict[str, object]]] = {}
    for value in uses:
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        evidence_ref = _require_text(
            value.get("evidence_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        uses_by_ref.setdefault(evidence_ref, []).append(value)

    normalized: list[dict[str, object]] = []
    evidence_refs: list[str] = []
    item_refs: list[str] = []
    roles_by_evidence_ref: dict[str, list[str]] = {}
    adopted_by_ref: dict[str, dict[str, object]] | None = None
    for value in leaves:
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        _exact_keys(
            value,
            _EVIDENCE_REUSE_LEAF_FIELDS | ({"source_binding"} if "source_binding" in value else set()),
            "reasoning_plan_evidence_closure_invalid",
        )
        if (
            value.get("schema_ref")
            != "meta-research/evidence-reuse-leaf/v1"
            or value.get("kind") != "EvidenceReuseLeaf"
            or not isinstance(value.get("role"), str)
            or not value.get("role")
        ):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        evidence_ref = _require_text(
            value.get("evidence_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        role = cast(str, value["role"])
        item_ref = _require_text(
            value.get("evidence_item_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        if "source_binding" in value:
            from meta_research.plan_contract import (
                GENERIC_EVIDENCE_KINDS,
                PlanContractError,
                selected_plan_evidence_catalog,
            )
            source = value["source_binding"]
            if not isinstance(source, dict) or role not in (GENERIC_EVIDENCE_KINDS | UNIFIED_EVIDENCE_ENTITY_KINDS):
                raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            _validated_closure_leaf(source)
            if adopted_by_ref is None:
                formal = cast(dict[str, object], plan_input["formal_plan_binding"])
                plan_document = formal.get("plan_document")
                if not isinstance(plan_document, dict):
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
                try:
                    selected_list = selected_plan_evidence_catalog(plan_document, [])
                    adopted_by_ref = {
                        str(item.get("canonical_ref") or item.get("evidence_ref")): item
                        for item in selected_list
                    }
                except PlanContractError as error:
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid") from error
            selected = adopted_by_ref.get(evidence_ref)
            if role in UNIFIED_EVIDENCE_ENTITY_KINDS:
                if (
                    source.get("kind") != role
                    or source.get("ref") != item_ref
                    or evidence_ref != item_ref
                    or value.get("source_subject_kind") != role
                    or value.get("source_subject_ref") != source.get("source_subject_ref", item_ref)
                    or value.get("asset_version_ref") != (item_ref if role == "asset_version" else None)
                    or selected is None
                    or selected.get("entity_kind") != role
                    or selected.get("canonical_ref") != item_ref
                    or value.get("evidence_catalog_entry_hash") != canonical_hash(selected)
                    or value.get("evidence_use_hashes") != [canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])]
                    or not uses_by_ref.get(evidence_ref)
                    or any(value.get(key) is not None for key in (
                        "source_role_ref", "source_variant_run_ref", "source_evaluation_attempt_ref",
                        "target_commit_ref", "evidence_asset_receipt", "evidence_role_receipt",
                        "formal_measurement_acceptance_receipt", "target_commit_acceptance_receipt"))
                ):
                    raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            elif (source.get("kind") != role or source.get("ref") != item_ref or evidence_ref != item_ref
                    or value.get("source_subject_kind") != role
                    or value.get("source_subject_ref") != source.get("source_subject_ref", item_ref)
                    or value.get("asset_version_ref") != (item_ref if role == "AssetVersion" else None)
                    or selected is None or selected.get("source_kind") != role
                    or selected.get("source_ref") != item_ref
                    or value.get("evidence_catalog_entry_hash") != canonical_hash(selected)
                    or value.get("evidence_use_hashes") != [canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])]
                    or not uses_by_ref.get(evidence_ref)
                    or any(value.get(key) is not None for key in (
                        "source_role_ref", "source_variant_run_ref", "source_evaluation_attempt_ref",
                        "target_commit_ref", "evidence_asset_receipt", "evidence_role_receipt",
                        "formal_measurement_acceptance_receipt", "target_commit_acceptance_receipt"))):
                raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
            normalized.append(source)
            evidence_refs.append(evidence_ref)
            item_refs.append(item_ref)
            roles_by_evidence_ref.setdefault(evidence_ref, []).append(role)
            continue
        role_ref = _require_text(
            value.get("source_role_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        variant_run_ref = _require_text(
            value.get("source_variant_run_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        attempt_ref_value = value.get("source_evaluation_attempt_ref")
        if role == "WorkProduct":
            if attempt_ref_value is not None:
                raise ReasoningContractError(
                    "reasoning_plan_evidence_closure_invalid"
                )
            attempt_ref = None
        else:
            attempt_ref = _require_text(
                attempt_ref_value,
                "reasoning_plan_evidence_closure_invalid",
            )
        target_commit_ref = _require_text(
            value.get("target_commit_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        asset_version_ref = _require_text(
            value.get("asset_version_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        _require_text(
            value.get("evidence_catalog_entry_hash"),
            "reasoning_plan_evidence_closure_invalid",
        )
        use_hashes = _require_text_list(
            value.get("evidence_use_hashes"),
            "reasoning_plan_evidence_closure_invalid",
        )
        expected_use_hashes = [
            canonical_hash(use) for use in uses_by_ref.get(evidence_ref, [])
        ]
        if not expected_use_hashes or use_hashes != expected_use_hashes:
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )
        asset_receipt = _validate_reasoning_owner_receipt(
            value.get("evidence_asset_receipt"),
            issuer="research_memory",
            kind="asset_acceptance",
            subject_ref=asset_version_ref,
        )
        role_receipt = _validate_reasoning_owner_receipt(
            value.get("evidence_role_receipt"),
            issuer="research_graph",
            kind=frozenset(
                {"asset_role_acceptance", "experiment_asset_role_acceptance"}
            ),
            subject_ref=role_ref,
        )
        if role == "WorkProduct":
            if value.get("formal_measurement_acceptance_receipt") is not None:
                raise ReasoningContractError(
                    "reasoning_plan_evidence_closure_invalid"
                )
            formal_receipt = None
        else:
            formal_receipt = _validate_reasoning_owner_receipt(
                value.get("formal_measurement_acceptance_receipt"),
                issuer="research_graph",
                kind="formal_measurement_acceptance",
                subject_ref=attempt_ref,
            )
        target_receipt = _validate_reasoning_owner_receipt(
            value.get("target_commit_acceptance_receipt"),
            issuer="research_graph",
            kind=frozenset({"target_commit", "target_commit_accepted"}),
            subject_ref=target_commit_ref,
        )
        source_subject_kind = value.get("source_subject_kind")
        source_subject_ref = _require_text(
            value.get("source_subject_ref"),
            "reasoning_plan_evidence_closure_invalid",
        )
        expected_subject_ref = (
            variant_run_ref
            if source_subject_kind == "VariantRun"
            else attempt_ref
            if source_subject_kind == "EvaluationAttempt"
            else None
        )
        if (
            source_subject_ref != expected_subject_ref
            or role == "MetricResult"
            and source_subject_kind != "EvaluationAttempt"
            or role in {"WorkProduct", "CheckpointArtifact"}
            and source_subject_kind != "VariantRun"
            or role in {"LogAsset", "AnalysisAsset"}
            and source_subject_kind not in {"VariantRun", "EvaluationAttempt"}
        ):
            raise ReasoningContractError(
                "reasoning_plan_evidence_closure_invalid"
            )

        evidence_refs.append(evidence_ref)
        item_refs.append(item_ref)
        roles_by_evidence_ref.setdefault(evidence_ref, []).append(role)
        if role == "MetricResult":
            normalized.append(
                {
                    "kind": "MetricResult",
                    "ref": item_ref,
                    "source_evaluation_attempt_ref": attempt_ref,
                    "research_graph_acceptance_receipt_ref": target_receipt[
                        "receipt_ref"
                    ],
                    "formal_measurement_acceptance_receipt_ref": formal_receipt[
                        "receipt_ref"
                    ],
                }
            )
        else:
            normalized.append(
                {
                    "kind": role,
                    "ref": item_ref,
                    "source_subject_ref": source_subject_ref,
                    "owner_acceptance_receipt_ref": (
                        target_receipt["receipt_ref"]
                        if role == "WorkProduct"
                        else role_receipt["receipt_ref"]
                    ),
                }
            )
        # Both receipt layers are deliberately consumed above.  The normalized
        # candidate-facing closure exposes only stable role identities and
        # receipt refs; it cannot be used to mutate or relabel an Owner fact.
        del asset_receipt
    if (
        evidence_refs != sorted(evidence_refs)
        or len(item_refs) != len(set(item_refs))
        or set(evidence_refs) != set(uses_by_ref)
        or any(
            sum(
                roles.count(kind)
                for kind in (
                    "MetricResult",
                    "WorkProduct",
                    "HumanInput",
                    "ScientificOutcome",
                    "AssetVersion",
                    "LiteratureSnapshot",
                    *UNIFIED_EVIDENCE_ENTITY_KINDS,
                )
            )
            != 1
            for roles in roles_by_evidence_ref.values()
        )
    ):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    return normalized


# Internal compatibility for code written during the same feature branch.
# The returned closure is no longer MetricResult-only.
plan_evidence_reuse_metric_leaves = plan_evidence_reuse_leaves


def current_target_evidence_leaves(
    context_pack: dict[str, object],
) -> list[dict[str, object]]:
    """Validate the issuer-closed evidence roles of this Cycle's TargetCommits."""

    target_closures = context_pack.get("accepted_target_commit_closures")
    frozen_leaves = context_pack.get("current_target_evidence_closure")
    if not isinstance(target_closures, list) or not isinstance(
        frozen_leaves, list
    ):
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")
    all_target_refs = {
        value.get("target_commit_ref")
        for value in target_closures
        if isinstance(value, dict)
        and isinstance(value.get("target_commit_ref"), str)
    }
    if len(all_target_refs) != len(target_closures):
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")
    # Every accepted TargetCommit of this Cycle contributes evidence: a
    # measured commit through its MetricResult leaf, an unmeasured one through
    # its WorkProduct leaf (ADR 0005).
    expected_target_refs = {
        value["target_commit_ref"] for value in target_closures
    }
    if not frozen_leaves:
        if expected_target_refs:
            raise ReasoningContractError(
                "reasoning_target_evidence_closure_invalid"
            )
        return []

    copied: list[dict[str, object]] = []
    actual_target_refs: set[object] = set()
    evidence_refs: set[str] = set()
    for value in frozen_leaves:
        if (
            not isinstance(value, dict)
            or value.get("evidence_use_hashes") != []
            or not isinstance(value.get("evidence_ref"), str)
            or not isinstance(value.get("target_commit_ref"), str)
        ):
            raise ReasoningContractError(
                "reasoning_target_evidence_closure_invalid"
            )
        actual_target_refs.add(cast(str, value["target_commit_ref"]))
        evidence_refs.add(cast(str, value["evidence_ref"]))
        copied.append(dict(value))
    if actual_target_refs != expected_target_refs:
        raise ReasoningContractError("reasoning_target_evidence_closure_invalid")

    synthetic_uses = [
        {"evidence_ref": evidence_ref} for evidence_ref in sorted(evidence_refs)
    ]
    use_hashes = {
        cast(str, use["evidence_ref"]): canonical_hash(use)
        for use in synthetic_uses
    }
    for value in copied:
        value["evidence_use_hashes"] = [
            use_hashes[cast(str, value["evidence_ref"])]
        ]
    # Current Targets are frozen in Target order. Normalize only this adapter's
    # copy to the evidence order required by the shared Plan reuse validator.
    copied.sort(key=lambda value: cast(str, value["evidence_ref"]))
    try:
        return plan_evidence_reuse_leaves(
            {
                "plan_evidence_input": {
                    "kind": "accepted",
                    "formal_plan_binding": {"kind": "current-target-closure"},
                    "evidence_reuse_set": synthetic_uses,
                    "evidence_reuse_closure": copied,
                }
            }
        )
    except ReasoningContractError as error:
        raise ReasoningContractError(
            "reasoning_target_evidence_closure_invalid"
        ) from error


def _validate_reasoning_owner_receipt(
    value: object,
    *,
    issuer: str,
    kind: str | frozenset[str],
    subject_ref: str | None = None,
) -> dict[str, str]:
    fields = {
        "status",
        "issuer",
        "kind",
        "receipt_ref",
        "subject_ref",
        "payload_hash",
    }
    if (
        not isinstance(value, dict)
        or set(value) != fields
        or value.get("status") != "accepted"
        or value.get("issuer") != issuer
        or (
            value.get("kind") not in kind
            if isinstance(kind, frozenset)
            else value.get("kind") != kind
        )
        or subject_ref is not None
        and value.get("subject_ref") != subject_ref
        or any(
            not isinstance(value.get(field), str) or not value[field]
            for field in fields - {"status"}
        )
    ):
        raise ReasoningContractError("reasoning_plan_evidence_closure_invalid")
    return cast(dict[str, str], value)


def completion_milestone_basis_refs(
    context_pack: dict[str, object],
) -> tuple[str, ...]:
    """Return the exact ordered StageCommit basis frozen for Reasoning."""

    closure = context_pack.get("upstream_stage_closure")
    if not isinstance(closure, list) or not closure:
        raise ReasoningContractError("reasoning_context_pack_invalid")
    refs: list[str] = []
    for item in closure:
        if not isinstance(item, dict):
            raise ReasoningContractError("reasoning_context_pack_invalid")
        refs.append(
            _require_text(item.get("commit_ref"), "reasoning_context_pack_invalid")
        )
    if len(refs) != len(set(refs)):
        raise ReasoningContractError("reasoning_context_pack_invalid")
    return tuple(refs)


def validate_reasoning_stage_output(
    output: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    expected_completion_milestone_basis_refs: tuple[str, ...] | None = None,
    enforce_typed_skip_prefixes: bool = False,
    historical_resolver: HistoricalEvidenceResolver | None = None,
) -> tuple[str, str, str]:
    """Validate the one closed execution document emitted by Reasoning.

    AR persists this document as an execution fact.  RM independently
    validates the scientific candidate and the exclusive transition before it
    can issue a content receipt.
    """

    _exact_keys(
        output,
        {
            "schema_ref",
            "scientific_outcome",
            "next_cycle_proposal",
            "candidate_completion",
        },
        "reasoning_stage_output_invalid",
    )
    if output.get("schema_ref") != REASONING_STAGE_OUTPUT_SCHEMA_REF:
        raise ReasoningContractError("reasoning_stage_output_invalid")
    scientific_outcome = output.get("scientific_outcome")
    if not isinstance(scientific_outcome, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    next_cycle = output.get("next_cycle_proposal")
    completion = output.get("candidate_completion")
    if next_cycle is not None and not isinstance(next_cycle, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    if completion is not None and not isinstance(completion, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    outcome_hash = validate_scientific_outcome(
        scientific_outcome,
        frozen_evidence_closure=frozen_evidence_closure,
        frozen_research_context=frozen_research_context,
        historical_resolver=historical_resolver,
    )
    transition_hash = validate_reasoning_transition(
        scientific_outcome,
        next_cycle=cast(dict[str, object] | None, next_cycle),
        candidate_completion=cast(dict[str, object] | None, completion),
        expected_completion_milestone_basis_refs=(
            expected_completion_milestone_basis_refs
        ),
        enforce_typed_skip_prefixes=enforce_typed_skip_prefixes,
    )
    return canonical_hash(output), outcome_hash, transition_hash


def validate_reasoning_autonomous_checkpoint(
    checkpoint: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    historical_resolver: HistoricalEvidenceResolver | None = None,
) -> tuple[str, str, str]:
    """Validate the non-terminal Reasoning checkpoint used by create_question.

    The checkpoint is not a Reasoning Stage output and deliberately has no
    outward transition.  It freezes one reviewed scientific candidate plus an
    internal autonomous scope.  Only after the Question lifecycle returns an
    accepted selectable target may the same Run derive its one closed
    ``NextCycleProposal``.
    """

    _exact_keys(
        checkpoint,
        {"schema_ref", "scientific_outcome", "autonomous_scope"},
        "reasoning_autonomous_checkpoint_invalid",
    )
    if (
        checkpoint.get("schema_ref")
        != REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF
    ):
        raise ReasoningContractError("reasoning_autonomous_checkpoint_invalid")
    outcome = checkpoint.get("scientific_outcome")
    scope = checkpoint.get("autonomous_scope")
    if not isinstance(outcome, dict) or not isinstance(scope, dict):
        raise ReasoningContractError("reasoning_autonomous_checkpoint_invalid")
    outcome_hash = validate_scientific_outcome(
        outcome,
        frozen_evidence_closure=frozen_evidence_closure,
        frozen_research_context=frozen_research_context,
        historical_resolver=historical_resolver,
    )
    scope_hash = validate_autonomous_question_scope(
        scope,
        source_outcome=outcome,
    )
    return canonical_hash(checkpoint), outcome_hash, scope_hash


def validate_autonomous_question_scope(
    scope: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> str:
    """Validate Reasoning's internal, non-authoritative creation scope.

    ``question_blueprint`` is reviewed inside the current Reasoning Run, but it
    is not yet a QuestionProposal.  The creation lifecycle forms that proposal
    only after mandatory DeepFetch has an accepted snapshot.  Its entry/skip
    fields are provisional research hints, not a committed successor choice;
    the final NextCycleProposal is independently validated after creation.
    """

    _exact_keys(
        scope,
        _AUTONOMOUS_SCOPE_FIELDS_WITH_TIME
        if "research_time_basis" in scope
        else _AUTONOMOUS_SCOPE_FIELDS,
        "autonomous_question_scope_invalid",
    )
    if (
        scope.get("schema_ref") != AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF
        or scope.get("kind") != "AutonomousQuestionScope"
        or scope.get("creation_mode") != "AutonomousCreation"
        or scope.get("is_authoritative") is not False
        or scope.get("mode") not in {"new", "decompose"}
        or scope.get("entry_stage") not in REASONING_SUCCESSOR_ENTRY_STAGES
    ):
        raise ReasoningContractError("autonomous_question_scope_invalid")
    _validate_reasoning_source_bindings(scope, source_outcome)
    if "research_time_basis" in scope:
        _validate_research_time_basis(
            scope["research_time_basis"],
            quest_ref=cast(str, source_outcome["quest_ref"]),
        )

    blueprint = scope.get("question_blueprint")
    if not isinstance(blueprint, dict):
        raise ReasoningContractError("autonomous_question_six_fields_incomplete")
    _validate_formal_question(blueprint)

    parent_question_ref = scope.get("parent_question_ref")
    decomposition_basis_refs = _require_text_list(
        scope.get("decomposition_basis_refs"),
        "autonomous_question_decomposition_invalid",
    )
    if scope.get("mode") == "new":
        if parent_question_ref is not None or decomposition_basis_refs:
            raise ReasoningContractError(
                "autonomous_question_decomposition_invalid"
            )
    elif (
        not isinstance(parent_question_ref, str)
        or not parent_question_ref.strip()
        or not decomposition_basis_refs
        or len(decomposition_basis_refs) != len(set(decomposition_basis_refs))
    ):
        raise ReasoningContractError("autonomous_question_decomposition_invalid")

    skip_basis = scope.get("typed_skip_basis_refs_by_stage")
    if not isinstance(skip_basis, dict):
        raise ReasoningContractError("autonomous_question_skip_basis_invalid")
    stage_order = ("idea", "plan", "bundle", "reasoning")
    entry_stage = cast(str, scope["entry_stage"])
    expected_skips = set(stage_order[: stage_order.index(entry_stage)])
    if set(skip_basis) != expected_skips:
        raise ReasoningContractError("autonomous_question_skip_basis_invalid")
    expected_outcome = cast(str, source_outcome["outcome_ref"])
    for refs in skip_basis.values():
        normalized = _require_text_list(
            refs,
            "autonomous_question_skip_basis_invalid",
        )
        if normalized != [expected_outcome]:
            raise ReasoningContractError(
                "autonomous_question_skip_basis_invalid",
                feedback=(
                    "autonomous_scope creates a new Question that owns no prior "
                    "IdeaSet or FormalPlan; every skipped stage must reference "
                    f"the checkpoint outcome [{expected_outcome!r}]."
                ),
            )
    return canonical_hash(scope)


def autonomous_question_proposal_from_scope(
    scope: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> dict[str, object]:
    """Form the internal six-field proposal after mandatory DeepFetch."""

    validate_autonomous_question_scope(scope, source_outcome=source_outcome)
    proposal = {
        "schema_ref": AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF,
        "kind": "QuestionProposal",
        "creation_mode": "AutonomousCreation",
        **{
            field: scope[field]
            for field in _REASONING_SOURCE_FIELDS
        },
        "question": dict(cast(dict[str, object], scope["question_blueprint"])),
        "is_authoritative": False,
    }
    validate_autonomous_question_proposal(
        proposal,
        source_outcome=source_outcome,
    )
    return proposal


def validate_reasoning_transition(
    source_outcome: dict[str, object],
    *,
    next_cycle: dict[str, object] | None = None,
    candidate_completion: dict[str, object] | None = None,
    expected_completion_milestone_basis_refs: tuple[str, ...] | None = None,
    enforce_typed_skip_prefixes: bool = False,
) -> str:
    """Validate and hash exactly one non-authoritative Reasoning transition."""

    _require_source_outcome(source_outcome)
    if (next_cycle is None) == (candidate_completion is None):
        raise ReasoningContractError("reasoning_transition_xor_invalid")
    chosen = next_cycle if next_cycle is not None else candidate_completion
    if not isinstance(chosen, dict):
        raise ReasoningContractError("reasoning_transition_invalid")
    _validate_reasoning_source_bindings(chosen, source_outcome)

    if next_cycle is not None:
        expected_keys = (
            _NEXT_CYCLE_PROPOSAL_FIELDS
            if "research_time_basis" in next_cycle
            else _LEGACY_NEXT_CYCLE_PROPOSAL_FIELDS
        )
        if "target_question_anchor_ref" not in next_cycle:
            expected_keys = expected_keys - {"target_question_anchor_ref"}
        _exact_keys(
            next_cycle,
            expected_keys,
            "next_cycle_proposal_invalid",
        )
        if (
            next_cycle.get("schema_ref") != NEXT_CYCLE_PROPOSAL_SCHEMA_REF
            or next_cycle.get("kind") != "NextCycleProposal"
            or next_cycle.get("is_authoritative") is not False
        ):
            raise ReasoningContractError("next_cycle_proposal_invalid")
        _require_text(next_cycle.get("cycle_focus"), "next_cycle_focus_invalid")
        _require_text(
            next_cycle.get("target_question_ref"), "next_cycle_proposal_invalid"
        )
        anchor_ref = next_cycle.get("target_question_anchor_ref")
        if anchor_ref is not None:
            _require_text(anchor_ref, "next_cycle_proposal_invalid")
        _validate_successor_route(
            next_cycle,
            invalid_code="next_cycle_proposal_invalid",
            skip_code="next_cycle_proposal_skip_basis_invalid",
            enforce_typed_skip_prefixes=enforce_typed_skip_prefixes,
        )
        if "research_time_basis" in next_cycle:
            _validate_research_time_basis(
                next_cycle["research_time_basis"],
                quest_ref=cast(str, source_outcome["quest_ref"]),
            )
        return canonical_hash(next_cycle)

    completion = cast(dict[str, object], candidate_completion)
    validate_candidate_completion_fields(completion, code="candidate_completion_invalid")
    if (
        completion.get("schema_ref") != CANDIDATE_COMPLETION_SCHEMA_REF
        or completion.get("kind") != "CandidateCompletion"
        or completion.get("is_authoritative") is not False
        or completion.get("current_quest_ref") != source_outcome.get("quest_ref")
        or completion.get("current_goal_revision_ref")
        != source_outcome.get("goal_revision_ref")
    ):
        raise ReasoningContractError("candidate_completion_current_binding_invalid")
    rationale = completion.get("rationale")
    _require_text(rationale, "candidate_completion_invalid")
    basis_refs = _require_text_list(
        completion.get("completion_milestone_basis_refs"),
        "candidate_completion_basis_invalid",
    )
    if (
        not basis_refs
        or len(basis_refs) != len(set(basis_refs))
        or expected_completion_milestone_basis_refs is not None
        and tuple(basis_refs) != expected_completion_milestone_basis_refs
    ):
        raise ReasoningContractError("candidate_completion_basis_invalid")
    if "research_time_basis" in completion:
        _validate_research_time_basis(
            completion["research_time_basis"],
            quest_ref=cast(str, source_outcome["quest_ref"]),
        )
    return canonical_hash(completion)


def validate_autonomous_question_proposal(
    proposal: dict[str, object],
    *,
    source_outcome: dict[str, object],
) -> str:
    """Validate an internal six-field proposal against its exact Reasoning source."""

    _exact_keys(
        proposal,
        _AUTONOMOUS_PROPOSAL_FIELDS,
        "autonomous_question_proposal_invalid",
    )
    if (
        proposal.get("schema_ref") != AUTONOMOUS_QUESTION_PROPOSAL_SCHEMA_REF
        or proposal.get("kind") != "QuestionProposal"
        or proposal.get("creation_mode") != "AutonomousCreation"
        or proposal.get("is_authoritative") is not False
    ):
        raise ReasoningContractError("autonomous_question_proposal_invalid")
    _require_source_outcome(source_outcome)
    expected_bindings = {
        "source_quest_ref": source_outcome["quest_ref"],
        "source_cycle_ref": source_outcome["cycle_ref"],
        "source_reasoning_stage_run_request_ref": source_outcome[
            "stage_run_request_ref"
        ],
        "source_scientific_outcome_ref": source_outcome["outcome_ref"],
        "source_question_ref": source_outcome["question_ref"],
        "source_foreground_epoch": source_outcome["foreground_epoch"],
    }
    for field, expected in expected_bindings.items():
        if proposal.get(field) != expected:
            raise ReasoningContractError("autonomous_question_source_binding_invalid")

    question = proposal.get("question")
    if not isinstance(question, dict):
        raise ReasoningContractError("autonomous_question_six_fields_incomplete")
    _validate_formal_question(question)
    return canonical_hash(proposal)


def _validate_formal_question(question: dict[str, object]) -> None:
    _exact_keys(
        question,
        set(FORMAL_QUESTION_FIELDS),
        "autonomous_question_six_fields_incomplete",
    )
    for field in FORMAL_QUESTION_FIELDS:
        value = question.get(field)
        if field in {"background", "scope_and_constraints"}:
            if not isinstance(value, str):
                raise ReasoningContractError("autonomous_question_six_fields_incomplete")
        else:
            _require_text(value, "autonomous_question_six_fields_incomplete")


def _validated_closure_leaf(value: dict[str, object]) -> str:
    """Validate one closure leaf shape and return its citation ref."""

    kind = value.get("kind")
    from meta_research.plan_contract import UNIFIED_EVIDENCE_ENTITY_KINDS
    if kind in UNIFIED_EVIDENCE_ENTITY_KINDS:
        _exact_keys(
            value,
            {"kind", "ref", "source_subject_ref", "reader", "metadata"},
            "reasoning_evidence_closure_invalid",
        )
        _require_text(value.get("ref"), "reasoning_evidence_closure_invalid")
        _require_text(value.get("source_subject_ref"), "reasoning_evidence_closure_invalid")
        if not isinstance(value.get("reader"), dict) or not isinstance(value.get("metadata"), dict):
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        return cast(str, value["ref"])
    if kind == "LiteratureRecord":
        _exact_keys(
            value,
            {"kind", "ref", "evidence_basis", "evidence_basis_ref"},
            "reasoning_evidence_closure_invalid",
        )
        if value.get("evidence_basis") not in _LITERATURE_EVIDENCE_BASES:
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        _require_text(
            value.get("evidence_basis_ref"),
            "reasoning_evidence_closure_invalid",
        )
    elif kind == "MetricResult":
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "source_evaluation_attempt_ref",
                "research_graph_acceptance_receipt_ref",
                "formal_measurement_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        for field in (
            "source_evaluation_attempt_ref",
            "research_graph_acceptance_receipt_ref",
            "formal_measurement_acceptance_receipt_ref",
        ):
            _require_text(
                value.get(field), "reasoning_evidence_closure_invalid"
            )
    elif kind == "HumanInput":
        # An answered HumanRequest response is adoptable professional
        # opinion: the citation identity is the response itself, bound to
        # its verified content hash; no attempt or measurement fields apply.
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "response_ref",
                "request_ref",
                "content_hash",
                "owner_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        for field in (
            "response_ref",
            "request_ref",
            "content_hash",
            "owner_acceptance_receipt_ref",
        ):
            _require_text(
                value.get(field), "reasoning_evidence_closure_invalid"
            )
        if value.get("ref") != value.get("response_ref"):
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
    elif isinstance(kind, str) and kind:
        _exact_keys(
            value,
            {
                "kind",
                "ref",
                "source_subject_ref",
                "owner_acceptance_receipt_ref",
            },
            "reasoning_evidence_closure_invalid",
        )
        _require_text(
            value.get("source_subject_ref"),
            "reasoning_evidence_closure_invalid",
        )
        _require_text(
            value.get("owner_acceptance_receipt_ref"),
            "reasoning_evidence_closure_invalid",
        )
    else:
        raise ReasoningContractError("reasoning_evidence_closure_invalid")
    return _require_text(
        value.get("ref"), "reasoning_evidence_closure_invalid"
    )


def _validate_supplied_authoritative_refs(
    value: object, frozen_refs: list[str], *, conflict_code: str,
) -> None:
    supplied = _require_text_list(value, conflict_code)
    conflicts = [ref for ref in supplied if ref not in frozen_refs or supplied.count(ref) > 1]
    if conflicts:
        raise ReasoningContractError(f"{conflict_code}:{','.join(conflicts)}")


def _bind_or_verify_identity(
    target: dict[str, object],
    field: str,
    expected: object,
    *,
    prefix: str,
) -> None:
    if field in target:
        if target[field] != expected:
            raise ReasoningContractError(
                "scientific_outcome_authoritative_metadata_conflict:"
                f"{prefix}.{field}:supplied={target[field]}:expected={expected}"
            )
    else:
        target[field] = expected


def _assemble_transition_metadata(
    assembled: dict[str, object],
    *,
    outcome: dict[str, object],
    frozen_research_context: dict[str, object],
    completion_milestone_basis_refs: tuple[str, ...] | None,
    research_time_snapshot: dict[str, object] | None,
) -> None:
    outcome_ref = outcome.get("outcome_ref")
    source_defaults = {
        "source_quest_ref": outcome.get("quest_ref"),
        "source_cycle_ref": outcome.get("cycle_ref"),
        "source_reasoning_stage_run_request_ref": outcome.get("stage_run_request_ref"),
        "source_scientific_outcome_ref": outcome_ref,
        "source_question_ref": outcome.get("question_ref"),
        "source_foreground_epoch": outcome.get("foreground_epoch"),
        "is_authoritative": False,
    }
    for key in ("next_cycle_proposal", "candidate_completion", "autonomous_scope"):
        transition = assembled.get(key)
        if not isinstance(transition, dict):
            continue
        for field, value in source_defaults.items():
            if value is not None:
                transition.setdefault(field, value)
        basis = transition.get("research_time_basis")
        if (
            isinstance(basis, dict)
            and research_time_snapshot is not None
            and not (_RESEARCH_TIME_BASIS_FIELDS <= set(basis))
        ):
            transition["research_time_basis"] = {
                "schema_ref": "meta-research/research-time-basis/v1",
                "quest_ref": research_time_snapshot["quest_ref"],
                "budget_revision": research_time_snapshot["budget_revision"],
                "observed_at": research_time_snapshot["observed_at"],
                "status": research_time_snapshot["status"],
                "accuracy": research_time_snapshot["accuracy"],
                "used_seconds": research_time_snapshot.get("used_seconds"),
                "remaining_seconds": research_time_snapshot.get("remaining_seconds"),
                "overrun_seconds": research_time_snapshot.get("overrun_seconds"),
                "unknown_intervals": list(
                    cast(list[object], research_time_snapshot.get("unknown_intervals") or [])
                ),
                "decision": basis.get("decision"),
                "decision_rationale": basis.get("decision_rationale"),
            }

    next_cycle = assembled.get("next_cycle_proposal")
    if isinstance(next_cycle, dict):
        next_cycle.setdefault("schema_ref", NEXT_CYCLE_PROPOSAL_SCHEMA_REF)
        next_cycle.setdefault("kind", "NextCycleProposal")
        if "typed_skip_basis_refs_by_stage" not in next_cycle:
            entry_stage = next_cycle.get("entry_stage")
            if entry_stage == "idea":
                next_cycle["typed_skip_basis_refs_by_stage"] = {}
            elif entry_stage == "plan":
                reuse_ref = next_cycle.pop("reuse_idea_set_ref", None)
                if not isinstance(reuse_ref, str) or not reuse_ref.strip():
                    raise ReasoningContractError("next_cycle_proposal_skip_basis_invalid")
                next_cycle["typed_skip_basis_refs_by_stage"] = {"idea": [reuse_ref]}
            elif entry_stage == "reasoning":
                if not isinstance(outcome_ref, str) or not outcome_ref.strip():
                    raise ReasoningContractError("next_cycle_proposal_invalid")
                next_cycle["typed_skip_basis_refs_by_stage"] = {
                    "idea": [outcome_ref],
                    "plan": [outcome_ref],
                    "bundle": [outcome_ref],
                }

    completion = assembled.get("candidate_completion")
    if isinstance(completion, dict):
        completion.setdefault("schema_ref", CANDIDATE_COMPLETION_SCHEMA_REF)
        completion.setdefault("kind", "CandidateCompletion")
        completion.setdefault("current_quest_ref", outcome.get("quest_ref"))
        completion.setdefault(
            "current_goal_revision_ref", outcome.get("goal_revision_ref")
        )
        if "completion_milestone_basis_refs" not in completion:
            basis_list = (
                list(completion_milestone_basis_refs)
                if completion_milestone_basis_refs is not None
                else frozen_research_context.get("upstream_stage_commit_refs")
            )
            if isinstance(basis_list, list) and basis_list:
                completion["completion_milestone_basis_refs"] = list(basis_list)

    scope = assembled.get("autonomous_scope")
    if isinstance(scope, dict):
        scope.setdefault("schema_ref", AUTONOMOUS_QUESTION_SCOPE_SCHEMA_REF)
        scope.setdefault("kind", "AutonomousQuestionScope")
        scope.setdefault("creation_mode", "AutonomousCreation")
        if scope.get("mode") == "new":
            scope.setdefault("parent_question_ref", None)
            scope.setdefault("decomposition_basis_refs", [])
        if "typed_skip_basis_refs_by_stage" not in scope:
            stage_order = ("idea", "plan", "bundle", "reasoning")
            entry_stage = scope.get("entry_stage")
            if (
                entry_stage in stage_order
                and isinstance(outcome_ref, str)
                and outcome_ref.strip()
            ):
                skipped = stage_order[: stage_order.index(cast(str, entry_stage))]
                scope["typed_skip_basis_refs_by_stage"] = {
                    stage: [outcome_ref] for stage in skipped
                }


def assemble_reasoning_authoritative_metadata(
    output: dict[str, object],
    *,
    frozen_research_context: dict[str, object],
    stage_run_request_ref: str | None = None,
    foreground_epoch: int | None = None,
    completion_milestone_basis_refs: tuple[str, ...] | None = None,
    research_time_snapshot: dict[str, object] | None = None,
) -> dict[str, object]:
    """Bind new model output to system-owned metadata before it is hashed.

    Historical v2 requests keep their exact output contract.  The returned
    copy preserves the Agent's evidence choices and scientific judgments;
    available frozen sources alone do not imply adoption.
    """

    assembled = deepcopy(output)
    if (
        frozen_research_context.get("schema_ref")
        != REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF
    ):
        return assembled
    if (
        "autonomous_scope" in assembled
        and "next_cycle_proposal" not in assembled
        and "candidate_completion" not in assembled
    ):
        assembled.setdefault("schema_ref", REASONING_AUTONOMOUS_CHECKPOINT_SCHEMA_REF)
    elif "next_cycle_proposal" in assembled or "candidate_completion" in assembled:
        assembled.setdefault("schema_ref", REASONING_STAGE_OUTPUT_SCHEMA_REF)
    outcome = assembled.get("scientific_outcome")
    if not isinstance(outcome, dict):
        raise ReasoningContractError("reasoning_stage_output_invalid")
    _bind_or_verify_identity(
        outcome, "schema_ref", SCIENTIFIC_OUTCOME_SCHEMA_REF, prefix="scientific_outcome"
    )
    _bind_or_verify_identity(
        outcome, "kind", "ScientificOutcomeCandidate", prefix="scientific_outcome"
    )
    _bind_or_verify_identity(
        outcome, "is_authoritative", False, prefix="scientific_outcome"
    )
    for field in ("cycle_ref", "question_ref", "quest_ref", "goal_revision_ref"):
        _bind_or_verify_identity(
            outcome, field, frozen_research_context.get(field), prefix="scientific_outcome"
        )
    if stage_run_request_ref is not None:
        _bind_or_verify_identity(
            outcome, "stage_run_request_ref", stage_run_request_ref, prefix="scientific_outcome"
        )
    if foreground_epoch is not None:
        _bind_or_verify_identity(
            outcome, "foreground_epoch", foreground_epoch, prefix="scientific_outcome"
        )
    expected = _validate_frozen_research_context(
        frozen_research_context,
        cycle_ref=cast(str, outcome.get("cycle_ref")),
        question_ref=cast(str, outcome.get("question_ref")),
        quest_ref=cast(str, outcome.get("quest_ref")),
        goal_revision_ref=cast(str, outcome.get("goal_revision_ref")),
    )
    causal = outcome.get("causal_interpretation")
    if causal is not None and not isinstance(causal, dict):
        raise ReasoningContractError(
            "scientific_outcome_causal_interpretation_invalid",
            feedback=(
                "$.scientific_outcome.causal_interpretation must be null or a JSON object "
                "with keys {'statement', 'attribution_basis_refs', 'confounders'}."
            ),
        )
    synthesis = outcome.get("research_synthesis")
    cycle_syn = synthesis.get("cycle") if isinstance(synthesis, dict) else None
    current = synthesis.get("current_question") if isinstance(synthesis, dict) else None
    quest_syn = synthesis.get("quest") if isinstance(synthesis, dict) else None
    if (
        not isinstance(cycle_syn, dict)
        or not isinstance(current, dict)
        or not isinstance(quest_syn, dict)
    ):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis must be an object containing "
                "object sections 'cycle', 'current_question', and 'quest' plus array 'parent_questions'."
            ),
        )
    _bind_or_verify_identity(
        cycle_syn, "cycle_ref", outcome.get("cycle_ref"), prefix="research_synthesis.cycle"
    )
    _bind_or_verify_identity(
        current, "question_ref", outcome.get("question_ref"), prefix="research_synthesis.current_question"
    )
    prior_refs = cast(list[str], expected["prior_outcome_refs"])
    current["prior_accepted_outcome_refs"] = list(prior_refs)
    _bind_or_verify_identity(
        quest_syn, "quest_ref", outcome.get("quest_ref"), prefix="research_synthesis.quest"
    )
    _bind_or_verify_identity(
        quest_syn, "goal_revision_ref", outcome.get("goal_revision_ref"), prefix="research_synthesis.quest"
    )
    _bind_or_verify_identity(
        quest_syn, "graph_revision_ref", expected["graph_revision_ref"], prefix="research_synthesis.quest"
    )
    assert isinstance(synthesis, dict)
    parents = synthesis.get("parent_questions")
    if not isinstance(parents, list):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback="$.scientific_outcome.research_synthesis.parent_questions must be a JSON array.",
        )
    parent_refs = cast(list[str], expected["parent_question_refs"])
    by_parent_ref: dict[str, dict[str, object]] = {}
    for index, parent in enumerate(parents):
        if not isinstance(parent, dict):
            raise ReasoningContractError(
                "scientific_outcome_research_synthesis_invalid",
                feedback=(
                    f"$.scientific_outcome.research_synthesis.parent_questions[{index}] "
                    "must be a JSON object with keys {'question_ref', 'impact', 'statement'}."
                ),
            )
        parent_ref = _require_text(
            parent.get("question_ref"),
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                f"$.scientific_outcome.research_synthesis.parent_questions[{index}].question_ref "
                "must be a non-empty string."
            ),
        )
        if parent_ref not in parent_refs or parent_ref in by_parent_ref:
            location = f"$.scientific_outcome.research_synthesis.parent_questions[{index}].question_ref"
            if parent_ref in by_parent_ref:
                feedback = f"{location} repeats a registered parent. Keep one impact statement for that parent."
            else:
                expected_parents = (
                    "Use entries from graph_binding.parent_question_bindings (or [] if none apply)."
                    if parent_refs else "The frozen parent list is empty. Use parent_questions=[] for this submission."
                )
                feedback = (
                    f"{location} is absent from this Question's frozen parent bindings. {expected_parents} "
                    "If a comparison with another Question affects this Quest and is supported by evidence "
                    "you used, explain its significance and limits in research_synthesis.quest.impact."
                )
            raise ReasoningContractError(
                "scientific_outcome_authoritative_metadata_conflict:"
                f"research_synthesis.parent_questions.question_ref:{parent_ref}",
                feedback=feedback,
            )
        by_parent_ref[parent_ref] = parent
    synthesis["parent_questions"] = [
        by_parent_ref[ref] for ref in parent_refs if ref in by_parent_ref
    ]
    _assemble_transition_metadata(
        assembled,
        outcome=outcome,
        frozen_research_context=frozen_research_context,
        completion_milestone_basis_refs=completion_milestone_basis_refs,
        research_time_snapshot=research_time_snapshot,
    )
    return assembled


def validate_scientific_outcome(
    outcome: dict[str, object],
    *,
    frozen_evidence_closure: list[dict[str, object]],
    frozen_research_context: dict[str, object],
    historical_resolver: HistoricalEvidenceResolver | None = None,
) -> str:
    """Validate an evidence-bounded scientific outcome candidate.

    ``historical_resolver`` verifies one cited ref at a time against facts of
    earlier cycles of this Quest.  It stays per-citation: history is never
    bulk-injected into the frozen closure, and an unresolved citation still
    fails with ``scientific_outcome_evidence_invalid``.
    """

    _exact_keys(outcome, _OUTCOME_FIELDS | ({"notes"} if "notes" in outcome else set()), "scientific_outcome_invalid")
    if "notes" in outcome and not isinstance(outcome["notes"], str):
        raise ReasoningContractError("scientific_outcome_notes_invalid")
    if (
        outcome.get("schema_ref") != SCIENTIFIC_OUTCOME_SCHEMA_REF
        or outcome.get("kind") != "ScientificOutcomeCandidate"
        or outcome.get("is_authoritative") is not False
    ):
        raise ReasoningContractError("scientific_outcome_invalid")
    for field in (
        "outcome_ref",
        "stage_run_request_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
    ):
        _require_text(outcome.get(field), "scientific_outcome_binding_invalid")
    epoch = outcome.get("foreground_epoch")
    if type(epoch) is not int or cast(int, epoch) < 1:
        raise ReasoningContractError("scientific_outcome_binding_invalid")
    disposition = outcome.get("disposition")
    if disposition not in SCIENTIFIC_OUTCOMES:
        raise ReasoningContractError("scientific_outcome_disposition_invalid")

    expected_context = _validate_frozen_research_context(
        frozen_research_context,
        cycle_ref=cast(str, outcome["cycle_ref"]),
        question_ref=cast(str, outcome["question_ref"]),
        quest_ref=cast(str, outcome["quest_ref"]),
        goal_revision_ref=cast(str, outcome["goal_revision_ref"]),
    )

    cited_refs = validate_scientific_evidence_selection(
        outcome.get("evidence"),
        frozen_evidence_closure=frozen_evidence_closure,
        historical_resolver=historical_resolver,
    )

    missing_evidence = _require_text_list(
        outcome.get("missing_evidence"),
        "scientific_outcome_missing_evidence_invalid",
        feedback="$.scientific_outcome.missing_evidence must be a list of non-empty strings.",
    )
    uncertainty_basis = _require_text_list(
        outcome.get("uncertainty_basis"),
        "scientific_outcome_uncertainty_invalid",
        feedback="$.scientific_outcome.uncertainty_basis must be a list of non-empty strings.",
    )
    _validate_outcome_scope_and_synthesis(
        outcome,
        cited_refs=cited_refs,
        expected_context=expected_context,
    )
    if disposition == "insufficient_evidence":
        claim_val = outcome.get("claim")
        if claim_val is not None or not missing_evidence:
            if claim_val is not None and not missing_evidence:
                insuff_feedback = (
                    "When $.scientific_outcome.disposition is 'insufficient_evidence', "
                    "$.scientific_outcome.claim must be null AND "
                    "$.scientific_outcome.missing_evidence must be a non-empty list of non-empty strings."
                )
            elif claim_val is not None:
                insuff_feedback = (
                    "When $.scientific_outcome.disposition is 'insufficient_evidence', "
                    "$.scientific_outcome.claim must be null (got a non-null claim). "
                    "Set claim=null or choose 'affirmed'/'denied'/'uncertain' if evidence supports a claim."
                )
            else:
                insuff_feedback = (
                    "When $.scientific_outcome.disposition is 'insufficient_evidence', "
                    "$.scientific_outcome.missing_evidence must be a non-empty list of non-empty strings "
                    "explaining what evidence is missing."
                )
            raise ReasoningContractError(
                "scientific_outcome_insufficient_evidence_invalid",
                feedback=insuff_feedback,
            )
        return canonical_hash(outcome)

    _require_text(
        outcome.get("claim"),
        "scientific_outcome_claim_invalid",
        feedback=(
            f"$.scientific_outcome.claim must be a non-empty string when "
            f"disposition={disposition!r} (use disposition='insufficient_evidence' with claim=null "
            "if no claim can be made)."
        ),
    )
    if disposition == "uncertain":
        if not uncertainty_basis:
            raise ReasoningContractError(
                "scientific_outcome_uncertainty_invalid",
                feedback=(
                    "When $.scientific_outcome.disposition is 'uncertain', "
                    "$.scientific_outcome.uncertainty_basis must be a non-empty list of "
                    "non-empty strings explaining the basis of uncertainty."
                ),
            )
    return canonical_hash(outcome)


def validate_scientific_evidence_selection(
    evidence: object, *,
    frozen_evidence_closure: list[dict[str, object]] | tuple[dict[str, object], ...],
    historical_resolver: HistoricalEvidenceResolver | None = None,
) -> set[str]:
    closure_by_ref: dict[str, dict[str, object]] = {}
    for value in frozen_evidence_closure:
        if not isinstance(value, dict):
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        evidence_ref = _validated_closure_leaf(value)
        if evidence_ref in closure_by_ref:
            raise ReasoningContractError("reasoning_evidence_closure_invalid")
        closure_by_ref[evidence_ref] = value

    if not isinstance(evidence, list):
        raise ReasoningContractError(
            "scientific_outcome_evidence_invalid",
            feedback="$.scientific_outcome.evidence must be a JSON array of {kind, ref, finding} objects.",
        )
    cited_refs: set[str] = set()
    for index, value in enumerate(evidence):
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "scientific_outcome_evidence_invalid",
                feedback=(
                    f"$.scientific_outcome.evidence[{index}] must be a JSON object "
                    "with keys {'kind', 'ref', 'finding'}."
                ),
            )
        _exact_keys(
            value,
            {"kind", "ref", "finding"},
            "scientific_outcome_evidence_invalid",
            feedback=(
                f"$.scientific_outcome.evidence[{index}] keys mismatch: "
                f"missing={sorted({'kind', 'ref', 'finding'} - set(value))}, "
                f"unexpected={sorted(set(value) - {'kind', 'ref', 'finding'})}."
            ),
        )
        evidence_ref = _require_text(
            value.get("ref"),
            "scientific_outcome_evidence_invalid",
            feedback=f"$.scientific_outcome.evidence[{index}].ref must be a non-empty string.",
        )
        frozen = closure_by_ref.get(evidence_ref)
        if frozen is None and historical_resolver is not None:
            resolved = historical_resolver(evidence_ref)
            if isinstance(resolved, dict):
                # A resolver leaf must carry the same issuer-closed shape and
                # the exact cited ref as a frozen closure leaf.
                if _validated_closure_leaf(resolved) != evidence_ref:
                    raise ReasoningContractError(
                        "scientific_outcome_evidence_invalid",
                        feedback=(
                            f"$.scientific_outcome.evidence[{index}].ref={evidence_ref!r} "
                            "resolved to a mismatched historical evidence leaf."
                        ),
                    )
                frozen = resolved
        frozen_kind = None if frozen is None else frozen.get("kind")
        finding = value.get("finding")
        if (
            frozen is None
            or value.get("kind") != frozen_kind
            or finding not in _SCIENTIFIC_FINDINGS
            or evidence_ref in cited_refs
        ):
            if frozen is None or evidence_ref in cited_refs:
                field = "ref"
            elif value.get("kind") != frozen_kind:
                field = "kind"
            else:
                field = "finding"
            error = ReasoningContractError("scientific_outcome_evidence_invalid")
            error.feedback = (
                f"$.scientific_outcome.evidence[{index}].{field} does not match an authorized selected evidence leaf. "
                "Use the exact ref and kind supplied by the frozen closure or authorized content reader; "
                "catalog and container references do not substitute for a selected evidence leaf."
            )
            if frozen is None:
                error.feedback += (
                    " For an EvidenceReuseLeaf in current_target_evidence_closure or "
                    "plan_evidence_input.evidence_reuse_closure, use its evidence_item_ref as ref "
                    "and its role as kind. Other citations that already match can be retained."
                )
            elif evidence_ref in cited_refs:
                error.feedback += (
                    f" Duplicate citation for ref={evidence_ref!r}; keep each evidence ref at most once."
                )
            elif value.get("kind") != frozen_kind:
                error.feedback += (
                    f" Expected kind={frozen_kind!r} for ref={evidence_ref!r} (got {value.get('kind')!r})."
                )
            else:
                error.feedback += (
                    f" finding={finding!r} must be one of {sorted(_SCIENTIFIC_FINDINGS)!r}."
                )
            raise error
        cited_refs.add(evidence_ref)

    return cited_refs


def _validate_frozen_research_context(
    context: dict[str, object],
    *,
    cycle_ref: str,
    question_ref: str,
    quest_ref: str,
    goal_revision_ref: str,
) -> dict[str, object]:
    _exact_keys(
        context,
        {
            "schema_ref",
            "cycle_ref",
            "quest_ref",
            "question_ref",
            "goal_revision_ref",
            "quest_goal_revision",
            "graph_binding",
            "causal_context",
            "upstream_stage_commit_refs",
        },
        "reasoning_research_context_invalid",
    )
    if (
        context.get("schema_ref") not in {
            "meta-research/reasoning-research-context/v2",
            REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
        }
        or context.get("cycle_ref") != cycle_ref
        or context.get("question_ref") != question_ref
        or context.get("quest_ref") != quest_ref
        or context.get("goal_revision_ref") != goal_revision_ref
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    goal = context.get("quest_goal_revision")
    graph = context.get("graph_binding")
    if (
        not isinstance(goal, dict)
        or goal.get("kind") != "QuestGoalRevision"
        or goal.get("quest_ref") != quest_ref
        or goal.get("goal_revision_ref") != goal_revision_ref
        or not isinstance(graph, dict)
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    _exact_keys(
        graph,
        {
            "schema_ref",
            "issuer",
            "quest_ref",
            "question_ref",
            "graph_revision_ref",
            "active_question_refs",
            "parent_question_bindings",
            "prior_current_question_outcomes",
            "binding_ref",
            "binding_hash",
        } | ({"history_page"} if graph.get("schema_ref") == "meta-research/reasoning-graph-context/v2" else set()),
        "reasoning_research_context_invalid",
    )
    if (
        graph.get("schema_ref") not in {"meta-research/reasoning-graph-context/v1", "meta-research/reasoning-graph-context/v2"}
        or graph.get("issuer") != "research_graph"
        or graph.get("quest_ref") != quest_ref
        or graph.get("question_ref") != question_ref
    ):
        raise ReasoningContractError("reasoning_research_context_invalid")
    for field in ("graph_revision_ref", "binding_ref", "binding_hash"):
        _require_text(graph.get(field), "reasoning_research_context_invalid")
    active = _require_text_list(
        graph.get("active_question_refs"), "reasoning_research_context_invalid"
    )
    if active != sorted(set(active)) or question_ref not in active:
        raise ReasoningContractError("reasoning_research_context_invalid")
    parents = graph.get("parent_question_bindings")
    prior = graph.get("prior_current_question_outcomes")
    if not isinstance(parents, list) or not isinstance(prior, list):
        raise ReasoningContractError("reasoning_research_context_invalid")
    if graph.get("schema_ref") == "meta-research/reasoning-graph-context/v2":
        try:
            validate_history_page(graph)
        except (OwnerConflict, KeyError, TypeError) as error:
            raise ReasoningContractError("reasoning_research_context_invalid") from error
    causal = context.get("causal_context")
    if not isinstance(causal, dict):
        raise ReasoningContractError("reasoning_research_context_invalid")
    _exact_keys(
        causal,
        {"target_commit_refs", "changed_axis_fact_refs", "held_fixed_fact_refs", "provenance_refs"},
        "reasoning_research_context_invalid",
    )
    causal_expected: dict[str, list[str]] = {}
    for field in ("target_commit_refs", "changed_axis_fact_refs", "held_fixed_fact_refs", "provenance_refs"):
        values = _require_text_list(causal.get(field), "reasoning_research_context_invalid")
        if values != sorted(set(values)):
            raise ReasoningContractError("reasoning_research_context_invalid")
        causal_expected[field] = values
    parent_refs: list[str] = []
    for parent in parents:
        if not isinstance(parent, dict):
            raise ReasoningContractError("reasoning_research_context_invalid")
        _exact_keys(
            parent,
            {"question_ref", "parent_question_ref", "question_receipt_ref"},
            "reasoning_research_context_invalid",
        )
        parent_ref = _require_text(
            parent.get("question_ref"), "reasoning_research_context_invalid"
        )
        ancestor = parent.get("parent_question_ref")
        if ancestor is not None and not isinstance(ancestor, str):
            raise ReasoningContractError("reasoning_research_context_invalid")
        _require_text(
            parent.get("question_receipt_ref"),
            "reasoning_research_context_invalid",
        )
        if parent_ref in parent_refs or (graph.get("schema_ref") == "meta-research/reasoning-graph-context/v1" and parent_ref not in active):
            raise ReasoningContractError("reasoning_research_context_invalid")
        parent_refs.append(parent_ref)
    prior_refs: list[str] = []
    for accepted in prior:
        if not isinstance(accepted, dict):
            raise ReasoningContractError("reasoning_research_context_invalid")
        _exact_keys(
            accepted,
            {
                "cycle_ref",
                "request_ref",
                "outcome_ref",
                "disposition",
                "outcome_receipt_ref",
            },
            "reasoning_research_context_invalid",
        )
        for field in ("cycle_ref", "request_ref", "outcome_ref", "outcome_receipt_ref"):
            _require_text(accepted.get(field), "reasoning_research_context_invalid")
        if accepted.get("disposition") not in SCIENTIFIC_OUTCOMES:
            raise ReasoningContractError("reasoning_research_context_invalid")
        accepted_ref = cast(str, accepted["outcome_ref"])
        if accepted_ref in prior_refs:
            raise ReasoningContractError("reasoning_research_context_invalid")
        prior_refs.append(accepted_ref)
    commits = _require_text_list(
        context.get("upstream_stage_commit_refs"),
        "reasoning_research_context_invalid",
    )
    if len(commits) != 3 or len(commits) != len(set(commits)):
        raise ReasoningContractError("reasoning_research_context_invalid")
    return {
        "parent_question_refs": parent_refs,
        "prior_outcome_refs": prior_refs,
        "graph_revision_ref": graph["graph_revision_ref"],
        "causal_context": causal_expected,
    }


validate_frozen_research_context = _validate_frozen_research_context


def _validate_outcome_scope_and_synthesis(
    outcome: dict[str, object],
    *,
    cited_refs: set[str],
    expected_context: dict[str, object],
) -> None:
    support_scope = _require_text_list(
        outcome.get("support_scope"),
        "scientific_outcome_support_scope_invalid",
        feedback="$.scientific_outcome.support_scope must be a list of non-empty strings.",
    )
    limitations = _require_text_list(
        outcome.get("limitations"),
        "scientific_outcome_limitations_invalid",
        feedback="$.scientific_outcome.limitations must be a list of non-empty strings.",
    )
    if outcome.get("disposition") != "insufficient_evidence" and not support_scope:
        raise ReasoningContractError(
            "scientific_outcome_support_scope_invalid",
            feedback=(
                f"$.scientific_outcome.support_scope must be non-empty when "
                f"disposition={outcome.get('disposition')!r}."
            ),
        )
    if len(support_scope) != len(set(support_scope)):
        raise ReasoningContractError(
            "scientific_outcome_support_scope_invalid",
            feedback=(
                "$.scientific_outcome.support_scope contains duplicate entries; "
                "deduplicate support_scope items."
            ),
        )
    if len(limitations) != len(set(limitations)):
        raise ReasoningContractError(
            "scientific_outcome_support_scope_invalid",
            feedback=(
                "$.scientific_outcome.limitations contains duplicate entries; "
                "deduplicate limitations items."
            ),
        )
    causal = outcome.get("causal_interpretation")
    if causal is not None:
        if not isinstance(causal, dict):
            raise ReasoningContractError(
                "scientific_outcome_causal_interpretation_invalid",
                feedback=(
                    "$.scientific_outcome.causal_interpretation must be null or a JSON object "
                    "with keys {'statement', 'attribution_basis_refs', 'confounders'}."
                ),
            )
        _exact_keys(
            causal,
            {"statement", "attribution_basis_refs", "confounders"},
            "scientific_outcome_causal_interpretation_invalid",
            feedback=(
                "$.scientific_outcome.causal_interpretation keys mismatch: "
                f"missing={sorted({'statement', 'attribution_basis_refs', 'confounders'} - set(causal))}, "
                f"unexpected={sorted(set(causal) - {'statement', 'attribution_basis_refs', 'confounders'})}."
            ),
        )
        for field in ("attribution_basis_refs", "confounders"):
            values = _require_text_list(
                causal.get(field),
                "scientific_outcome_causal_interpretation_invalid",
                feedback=(
                    f"$.scientific_outcome.causal_interpretation.{field} must be a list of "
                    "non-empty strings."
                ),
            )
            if len(values) != len(set(values)):
                raise ReasoningContractError(
                    "scientific_outcome_causal_interpretation_invalid",
                    feedback=(
                        f"$.scientific_outcome.causal_interpretation.{field} contains "
                        "duplicate entries; keep unique strings."
                    ),
                )
        _require_text(
            causal.get("statement"),
            "scientific_outcome_causal_interpretation_invalid",
            feedback="$.scientific_outcome.causal_interpretation.statement must be a non-empty string.",
        )
        attribution_refs = cast(list[str], causal["attribution_basis_refs"])
        uncited_refs = [ref for ref in attribution_refs if ref not in cited_refs]
        if uncited_refs:
            raise ReasoningContractError(
                "scientific_outcome_causal_interpretation_invalid",
                feedback=(
                    "scientific_outcome.causal_interpretation.attribution_basis_refs "
                    "must reference selected evidence refs. "
                    f"Unselected refs: {uncited_refs!r}. "
                    f"Selected evidence refs: {sorted(cited_refs)!r}. "
                    "Add each attribution ref to scientific_outcome.evidence[].ref with "
                    "its exact authorized kind and ref, or remove it."
                ),
            )

    synthesis = outcome.get("research_synthesis")
    if not isinstance(synthesis, dict):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback="$.scientific_outcome.research_synthesis must be a JSON object.",
        )
    _exact_keys(
        synthesis,
        {"cycle", "current_question", "parent_questions", "quest"},
        "scientific_outcome_research_synthesis_invalid",
        feedback=(
            "$.scientific_outcome.research_synthesis keys mismatch: "
            f"missing={sorted({'cycle', 'current_question', 'parent_questions', 'quest'} - set(synthesis))}, "
            f"unexpected={sorted(set(synthesis) - {'cycle', 'current_question', 'parent_questions', 'quest'})}."
        ),
    )
    cycle = synthesis.get("cycle")
    current = synthesis.get("current_question")
    parents = synthesis.get("parent_questions")
    quest = synthesis.get("quest")
    if not all(isinstance(value, dict) for value in (cycle, current, quest)) or not isinstance(parents, list):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis requires object sections "
                "'cycle', 'current_question', and 'quest' and array 'parent_questions'."
            ),
        )
    assert isinstance(cycle, dict) and isinstance(current, dict) and isinstance(quest, dict)
    _exact_keys(
        cycle,
        {"cycle_ref", "impact"},
        "scientific_outcome_research_synthesis_invalid",
        feedback=(
            "$.scientific_outcome.research_synthesis.cycle keys mismatch: "
            f"missing={sorted({'cycle_ref', 'impact'} - set(cycle))}, "
            f"unexpected={sorted(set(cycle) - {'cycle_ref', 'impact'})}."
        ),
    )
    current_keys = set(current)
    if not (
        {"question_ref", "progress"}
        <= current_keys
        <= {"question_ref", "prior_accepted_outcome_refs", "progress"}
    ):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis.current_question must contain "
                "'question_ref' and 'progress' (plus optional 'prior_accepted_outcome_refs')."
            ),
        )
    _exact_keys(
        quest,
        {"quest_ref", "goal_revision_ref", "graph_revision_ref", "impact"},
        "scientific_outcome_research_synthesis_invalid",
        feedback=(
            "$.scientific_outcome.research_synthesis.quest keys mismatch: "
            f"missing={sorted({'quest_ref', 'goal_revision_ref', 'graph_revision_ref', 'impact'} - set(quest))}, "
            f"unexpected={sorted(set(quest) - {'quest_ref', 'goal_revision_ref', 'graph_revision_ref', 'impact'})}."
        ),
    )
    if (
        cycle.get("cycle_ref") != outcome.get("cycle_ref")
        or current.get("question_ref") != outcome.get("question_ref")
        or quest.get("quest_ref") != outcome.get("quest_ref")
        or quest.get("goal_revision_ref") != outcome.get("goal_revision_ref")
        or quest.get("graph_revision_ref") != expected_context["graph_revision_ref"]
    ):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis identity refs do not match the frozen "
                "cycle_ref/question_ref/quest_ref/goal_revision_ref/graph_revision_ref bindings."
            ),
        )
    for synth_field, value in (
        ("cycle.impact", cycle.get("impact")),
        ("current_question.progress", current.get("progress")),
        ("quest.impact", quest.get("impact")),
    ):
        _require_text(
            value,
            "scientific_outcome_research_synthesis_invalid",
            feedback=f"$.scientific_outcome.research_synthesis.{synth_field} must be a non-empty string.",
        )
    if "prior_accepted_outcome_refs" in current:
        prior_refs = _require_text_list(
            current.get("prior_accepted_outcome_refs"),
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis.current_question.prior_accepted_outcome_refs "
                "must be a list of non-empty strings matching frozen prior outcomes."
            ),
        )
        if prior_refs != expected_context["prior_outcome_refs"]:
            raise ReasoningContractError(
                "scientific_outcome_research_synthesis_invalid",
                feedback=(
                    "$.scientific_outcome.research_synthesis.current_question.prior_accepted_outcome_refs "
                    f"does not match frozen prior_outcome_refs={expected_context['prior_outcome_refs']!r}."
                ),
            )
    actual_parent_refs: list[str] = []
    for p_idx, value in enumerate(parents):
        p_path = f"$.scientific_outcome.research_synthesis.parent_questions[{p_idx}]"
        if not isinstance(value, dict):
            raise ReasoningContractError(
                "scientific_outcome_research_synthesis_invalid",
                feedback=f"{p_path} must be a JSON object with keys {{'question_ref', 'impact', 'statement'}}.",
            )
        _exact_keys(
            value,
            {"question_ref", "impact", "statement"},
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                f"{p_path} keys mismatch: "
                f"missing={sorted({'question_ref', 'impact', 'statement'} - set(value))}, "
                f"unexpected={sorted(set(value) - {'question_ref', 'impact', 'statement'})}."
            ),
        )
        actual_parent_refs.append(
            _require_text(
                value.get("question_ref"),
                "scientific_outcome_research_synthesis_invalid",
                feedback=f"{p_path}.question_ref must be a non-empty string.",
            )
        )
        if value.get("impact") not in {"material", "no_material", "unknown"}:
            raise ReasoningContractError(
                "scientific_outcome_research_synthesis_invalid",
                feedback=(
                    f"{p_path}.impact={value.get('impact')!r} must be one of "
                    "['material', 'no_material', 'unknown']."
                ),
            )
        _require_text(
            value.get("statement"),
            "scientific_outcome_research_synthesis_invalid",
            feedback=f"{p_path}.statement must be a non-empty string.",
        )
    expected_parents = cast(list[str], expected_context["parent_question_refs"])
    if len(actual_parent_refs) != len(set(actual_parent_refs)):
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                "$.scientific_outcome.research_synthesis.parent_questions contains duplicate "
                "question_ref entries."
            ),
        )
    invalid_parents = [ref for ref in actual_parent_refs if ref not in expected_parents]
    if invalid_parents:
        raise ReasoningContractError(
            "scientific_outcome_research_synthesis_invalid",
            feedback=(
                f"$.scientific_outcome.research_synthesis.parent_questions references unregistered "
                f"parent question(s) {invalid_parents!r}; allowed frozen parents: {expected_parents!r}."
            ),
        )


def _exact_keys(
    value: dict[str, object],
    expected: set[str],
    code: str,
    *,
    feedback: str = "",
) -> None:
    if set(value) != expected:
        raise ReasoningContractError(code, feedback=feedback)


def _validate_successor_route(
    value: dict[str, object],
    *,
    invalid_code: str,
    skip_code: str,
    enforce_typed_skip_prefixes: bool = False,
) -> None:
    stage_order = ("idea", "plan", "bundle", "reasoning")
    entry_stage = value.get("entry_stage")
    skip_basis = value.get("typed_skip_basis_refs_by_stage")
    if entry_stage not in REASONING_SUCCESSOR_ENTRY_STAGES or not isinstance(skip_basis, dict):
        raise ReasoningContractError(invalid_code)
    expected_stages = set(stage_order[: stage_order.index(cast(str, entry_stage))])
    if set(skip_basis) != expected_stages:
        raise ReasoningContractError(skip_code)
    for stage, refs in skip_basis.items():
        normalized = _require_text_list(refs, skip_code)
        if not normalized or len(normalized) != len(set(normalized)):
            raise ReasoningContractError(skip_code)
        if (
            enforce_typed_skip_prefixes
            and entry_stage != "reasoning"
            and stage in {"idea", "plan"}
        ):
            expected_prefix = "idea_outcome_" if stage == "idea" else "formal_plan_"
            if any(not ref.startswith(expected_prefix) for ref in normalized):
                field_desc = (
                    "next_cycle_proposal.reuse_idea_set_ref"
                    if entry_stage == "plan" and stage == "idea"
                    else f"next_cycle_proposal successor basis for {stage!r}"
                )
                raise ReasoningContractError(
                    skip_code,
                    feedback=(
                        f"{field_desc} must contain typed {expected_prefix}* references "
                        f"for entry_stage={entry_stage!r}, not stage_commit_* or "
                        "reasoning_outcome_* references."
                    ),
                )


def _require_text(value: object, code: str, *, feedback: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReasoningContractError(code, feedback=feedback)
    return value


def _require_text_list(
    value: object, code: str, *, feedback: str = ""
) -> list[str]:
    if not isinstance(value, list):
        raise ReasoningContractError(code, feedback=feedback)
    normalized: list[str] = []
    for item in value:
        normalized.append(_require_text(item, code, feedback=feedback))
    return normalized


def _require_source_outcome(outcome: dict[str, object]) -> None:
    if (
        not isinstance(outcome, dict)
        or outcome.get("kind") != "ScientificOutcomeCandidate"
        or outcome.get("disposition") not in SCIENTIFIC_OUTCOMES
    ):
        raise ReasoningContractError("scientific_outcome_source_invalid")
    for field in (
        "outcome_ref",
        "stage_run_request_ref",
        "cycle_ref",
        "question_ref",
        "quest_ref",
        "goal_revision_ref",
    ):
        _require_text(outcome.get(field), "scientific_outcome_source_invalid")
    epoch = outcome.get("foreground_epoch")
    if type(epoch) is not int or cast(int, epoch) < 1:
        raise ReasoningContractError("scientific_outcome_source_invalid")


def _validate_reasoning_source_bindings(
    candidate: dict[str, object],
    source_outcome: dict[str, object],
) -> None:
    expected = {
        "source_quest_ref": source_outcome["quest_ref"],
        "source_cycle_ref": source_outcome["cycle_ref"],
        "source_reasoning_stage_run_request_ref": source_outcome[
            "stage_run_request_ref"
        ],
        "source_scientific_outcome_ref": source_outcome["outcome_ref"],
        "source_question_ref": source_outcome["question_ref"],
        "source_foreground_epoch": source_outcome["foreground_epoch"],
    }
    for field, value in expected.items():
        if candidate.get(field) != value:
            raise ReasoningContractError("reasoning_transition_source_binding_invalid")
