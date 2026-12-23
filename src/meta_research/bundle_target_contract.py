"""Formal Bundle Target candidates derived from the fixed Bundle prototype.

This module is deliberately pure.  It freezes the Plan semantics, parses the
complete prototype TargetCandidate, and validates append-only rolling strategy
updates.  Execution choices belong to the TargetRun after review/preflight and
are deliberately absent from the Bundle planner contract.  Receipt values are
structurally checked here; the calling Owner must still verify issuer,
signature, subject content and currentness against live Owner state.

``meta-research/target-plan/v2`` is a legacy/minimal product seam.  It is not a
formal completion candidate and is intentionally rejected by the parsers in
this module.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Mapping, cast

from meta_research.bundle_protocol import (
    BUNDLE_CANONICAL_INTEGER_MAX_ABS,
    BUNDLE_PROJECTION_MAX_TUPLE_ITEMS,
    BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES,
    BUNDLE_ROOT_MAX_NODES,
    BUNDLE_ROOT_MAX_SERIALIZED_BYTES,
    BundleBriefReport,
    BundleEscalation,
    BundleProtocolError,
    ExperimentBrief,
    HeldFixedBinding,
    RouteSpec,
    StrategyUpdate,
    TargetCandidate,
    projection_plain_value,
    validate_closed_bundle_projection,
)
from meta_research.plan_contract import PLAN_DOCUMENT_SCHEMA_REF, PLAN_TEXT_MAX_CHARS


NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF = (
    "meta-research/bundle-normalized-completion-contract/v1"
)
FORMAL_TARGET_CANDIDATE_SCHEMA_REF = (
    "meta-research/bundle-formal-target-candidate/v2"
)
FORMAL_STRATEGY_UPDATE_SCHEMA_REF = (
    "meta-research/bundle-formal-strategy-update/v2"
)
ROLLING_STRATEGY_STATE_SCHEMA_REF = (
    "meta-research/bundle-rolling-strategy-state/v2"
)
MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF = (
    "meta-research/target-measurement-contract-candidate/v1"
)
PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF = (
    "meta-research/target-protocol-version-candidate/v1"
)
LEGACY_TARGET_PLAN_SCHEMA_REF = "meta-research/target-plan/v2"

_BUNDLE_ROOT_MAX_DEPTH = 64
_REFERENCE_BASELINE_REF_MAX_CHARS = 96
_REFERENCE_BASELINE_REFS_MAX_ITEMS = 32
_DOMAIN_ROUTING_FIELDS = frozenset(
    {
        "adapter_kind",
        "container_image",
        "execution_payload",
        "provider_registry",
        "runtime_binding",
    }
)

_PLAN_BRIEF_FIELDS = frozenset(
    {
        "experiment_key",
        "gap_obligation_keys",
        "goal",
        "characteristics",
        "boundary_constraints",
        "semantic_delta",
        "contributing_idea_refs",
    }
)
_PLAN_PROSE_FIELDS = frozenset(
    {"goal", "characteristics", "boundary_constraints", "semantic_delta"}
)
_PLAN_SEMANTIC_FIELDS = _PLAN_PROSE_FIELDS | {"experiment_key"}
_NORMALIZED_BRIEF_FIELDS = frozenset(
    {"experiment_key", "semantic_delta", "held_fixed_slots", "required_measurement_unit_keys"}
)
_TARGET_CANDIDATE_FIELDS = frozenset(
    {
        "local_label",
        "experiment_keys",
        "measurement_unit_keys",
        "held_fixed_bindings",
        "implementation_revision_ref",
        "code_changed",
        "routes",
        "depends_on_labels",
        "direct_accepted_input_asset_refs",
    }
)


_DETAIL_CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,95}")
_KNOWN_ERROR_CODES: dict[str, str] = {
    "FormalStrategyUpdate has oversized text": "formal_strategy_update_text_too_large",
    "FormalStrategyUpdate exceeds byte budget": "formal_strategy_update_byte_budget_exceeded",
}


def _normalize_bundle_error_code(
    raw: str, *, fallback: str = "bundle_target_contract_invalid"
) -> str:
    head = raw.partition(":")[0].strip()
    if head in _KNOWN_ERROR_CODES:
        return _KNOWN_ERROR_CODES[head]
    if _DETAIL_CODE_PATTERN.fullmatch(head):
        return head
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", head)
    snake = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", snake)
    snake = re.sub(r"[^a-zA-Z0-9]+", "_", snake).strip("_").lower()
    snake = re.sub(r"_+", "_", snake)
    if not snake or not ("a" <= snake[0] <= "z"):
        return fallback
    return snake[:96].rstrip("_") or fallback


def _validate_projection(value: object, name: str) -> str:
    try:
        return validate_closed_bundle_projection(value, name)
    except BundleTargetContractError:
        raise
    except BundleProtocolError as error:
        details = error.details if isinstance(error.details, dict) else None
        raw_path = details.get("path") if details is not None else None
        detail_path = (
            raw_path.strip()
            if isinstance(raw_path, str) and raw_path.strip()
            else None
        )
        message = str(error)
        raise BundleTargetContractError(
            message,
            details=details,
            code=_normalize_bundle_error_code(message),
            detail_path=detail_path,
            diagnostic=message,
        ) from error


class BundleTargetContractError(BundleProtocolError):
    """The formal Target candidate or its completion contract is incomplete."""

    def __init__(
        self,
        message: str,
        details: dict[str, object] | None = None,
        *,
        code: str | None = None,
        diagnostic: str | None = None,
        detail_path: str | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.code = _normalize_bundle_error_code(
            code if code is not None else message
        )
        raw_path = detail_path
        if raw_path is None and isinstance(details, dict):
            path_value = details.get("path")
            if isinstance(path_value, str) and path_value.strip():
                raw_path = path_value.strip()
        self.detail_path = raw_path
        if diagnostic is not None:
            self.diagnostic: str | None = diagnostic
        elif message != self.code:
            self.diagnostic = message
        else:
            self.diagnostic = None


METRIC_SET_REPAIR = (
    "Compare required_metrics and optional_metrics within the same measurement_contract.protocol_version. "
    "When correcting a proposed candidate, declare each metric_key once according to the intended "
    "measurement and preserve its definition."
)


def primary_metric_overlap_feedback(error: Exception) -> str:
    """Locate the first conflict verified by the protocol validator in the submitted TargetPlan."""
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, BundleTargetContractError) and str(cause) == "protocol_metric_sets_overlap":
            details = cause.details or {}
            if "candidate_index" in details:
                path = (
                    f"$.target_plan.initial_strategy_update.candidates[{details['candidate_index']}]"
                    ".measurement_contract.protocol_version"
                )
                return (
                    f"{json.dumps(details['metric_key'], ensure_ascii=False)} appears at both "
                    f"{path}.required_metrics[{details['required_index']}].metric_key and "
                    f"{path}.optional_metrics[{details['optional_index']}].metric_key. "
                    f"This candidate has {details['overlap_count']} shared metric key(s). {METRIC_SET_REPAIR}"
                )
        cause = cause.__cause__
    return METRIC_SET_REPAIR


@dataclass(frozen=True, slots=True)
class FrozenJsonObject:
    """Deeply immutable JSON object represented by canonical UTF-8 JSON."""

    canonical_json: str

    def as_dict(self) -> dict[str, object]:
        value = json.loads(self.canonical_json)
        if type(value) is not dict:  # pragma: no cover - constructor invariant
            raise BundleTargetContractError("frozen_json_object_invalid")
        return cast(dict[str, object], value)


@dataclass(frozen=True, slots=True)
class FrozenSemanticInputs:
    """Exact inputs from one accepted production ExperimentBrief."""

    experiment_key: str
    goal: str
    characteristics: str
    boundary_constraints: str
    semantic_delta: str


@dataclass(frozen=True, slots=True)
class NormalizedExperimentCompletion:
    semantic_inputs: FrozenSemanticInputs
    brief: ExperimentBrief


@dataclass(frozen=True, slots=True)
class NormalizedCompletionContract:
    plan_document_hash: str
    experiments: tuple[NormalizedExperimentCompletion, ...]
    schema_ref: str = NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF


@dataclass(frozen=True, slots=True)
class FrozenAggregationRule:
    """Exact, provider-neutral aggregation rule selected for Protocol parts."""

    rule_ref: str
    rule: FrozenJsonObject


@dataclass(frozen=True, slots=True)
class FrozenStopRule:
    """Exact preregistered stop rule; observations and receipts come later."""

    rule_ref: str
    rule: FrozenJsonObject


@dataclass(frozen=True, slots=True)
class FrozenMetricDefinition:
    """One ordered Metric identity plus its complete frozen domain meaning."""

    metric_key: str
    definition: FrozenJsonObject


@dataclass(frozen=True, slots=True)
class FrozenProtocolVersionCandidate:
    """Complete Plan-bound ProtocolVersion content, before Owner acceptance."""

    evaluation_data: FrozenJsonObject
    split: FrozenJsonObject
    preprocessing: FrozenJsonObject
    required_metrics: tuple[FrozenMetricDefinition, ...]
    optional_metrics: tuple[FrozenMetricDefinition, ...]
    internal_part_keys: tuple[str, ...]
    aggregation: FrozenAggregationRule | None
    preregistered_stop_rules: tuple[FrozenStopRule, ...]
    schema_ref: str = PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF

    @property
    def required_metric_keys(self) -> tuple[str, ...]:
        return tuple(metric.metric_key for metric in self.required_metrics)

    @property
    def optional_metric_keys(self) -> tuple[str, ...]:
        return tuple(metric.metric_key for metric in self.optional_metrics)


@dataclass(frozen=True, slots=True)
class TargetMeasurementContractCandidate:
    """Pure domain contract later projected into native RG measurement roles."""

    experiment_keys: tuple[str, ...]
    measurement_unit_key: str
    evaluation_protocol_lineage: FrozenJsonObject
    protocol_version: FrozenProtocolVersionCandidate
    checkpoint_policy: str
    result_schema_ref: str
    result_schema: FrozenJsonObject
    schema_ref: str = MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF


@dataclass(frozen=True, slots=True)
class FormalTargetCandidate:
    """Production wrapper around the unchanged fixed prototype candidate."""

    candidate: TargetCandidate
    semantic_inputs: tuple[FrozenSemanticInputs, ...]
    measurement_contract: TargetMeasurementContractCandidate
    # Production admission seam retained outside the fixed TargetCandidate.
    # Missing/unknown risk must fail closed; it is never defaulted to normal.
    risk_class: str
    schema_ref: str = FORMAL_TARGET_CANDIDATE_SCHEMA_REF
    reference_baseline_refs: tuple[str, ...] = ()
    organization_guidance: str | dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class FormalStrategyUpdate:
    """Complete candidates plus the prototype's canonical StrategyUpdate."""

    update: StrategyUpdate
    candidates: tuple[FormalTargetCandidate, ...]
    schema_ref: str = FORMAL_STRATEGY_UPDATE_SCHEMA_REF
    notes: str | None = None
    brief_reports: tuple[BundleBriefReport, ...] | None = None
    escalation: BundleEscalation | None = None


@dataclass(frozen=True, slots=True)
class RollingStrategyState:
    completion_contract_hash: str
    strategy: StrategyUpdate
    candidates: tuple[FormalTargetCandidate, ...]
    schema_ref: str = ROLLING_STRATEGY_STATE_SCHEMA_REF


@dataclass(frozen=True, slots=True)
class LegacyV2TargetSpec:
    """Read-only v2 payload.  This type has no formal-complete conversion."""

    payload: FrozenJsonObject


def build_normalized_completion_contract(
    plan_document: dict[str, object],
    normalization_inputs: tuple[dict[str, object], ...],
) -> NormalizedCompletionContract:
    """Freeze all Plan briefs; a caller cannot select only the convenient gaps.

    Each normalization input has exactly ``experiment_key``,
    ``held_fixed_slots`` and ``required_measurement_unit_keys``.  Plan semantics
    are copied verbatim.  Each formal Target wrapper later freezes a complete
    pure-domain measurement-contract candidate.  Research Graph graph/append
    acceptance later turns that exact content into formal native identity and
    current proof; TargetRun consumes those accepted facts.  Runtime routing
    and execution alone remain later TargetRun/generic-port responsibilities.
    """

    plan_hash, plan_briefs = _plan_briefs(plan_document)
    if type(normalization_inputs) is not tuple:
        raise BundleTargetContractError("completion_normalization_not_canonical")
    by_key: dict[str, dict[str, object]] = {}
    for value in normalization_inputs:
        item = _exact_dict(
            value,
            {
                "experiment_key",
                "held_fixed_slots",
                "required_measurement_unit_keys",
            },
            "completion_normalization_invalid",
        )
        key = _ref(item["experiment_key"], "ExperimentKey")
        if key in by_key:
            raise BundleTargetContractError("completion_normalization_duplicate")
        by_key[key] = item
    if set(by_key) != set(plan_briefs):
        raise BundleTargetContractError("completion_contract_experiment_set_incomplete")

    experiments: list[NormalizedExperimentCompletion] = []
    for key, plan_brief in plan_briefs.items():
        normalized = by_key[key]
        slots = _string_tuple(
            normalized["held_fixed_slots"],
            "held_fixed_slots",
            allow_empty=True,
        )
        cells = _string_tuple(
            normalized["required_measurement_unit_keys"],
            "required_measurement_unit_keys",
            allow_empty=True,
        )
        semantic = FrozenSemanticInputs(
            experiment_key=key,
            goal=_plan_text(plan_brief["goal"], "Goal"),
            characteristics=_plan_text(
                plan_brief["characteristics"], "Characteristics"
            ),
            boundary_constraints=_plan_text(
                plan_brief["boundary_constraints"], "BoundaryConstraints"
            ),
            semantic_delta=_plan_text(
                plan_brief["semantic_delta"], "SemanticDelta"
            ),
        )
        experiments.append(
            NormalizedExperimentCompletion(
                semantic_inputs=semantic,
                brief=ExperimentBrief(
                    experiment_key=key,
                    semantic_delta=semantic.semantic_delta,
                    held_fixed_slots=slots,
                    required_measurement_unit_keys=cells,
                ),
            )
        )
    contract = NormalizedCompletionContract(
        plan_document_hash=plan_hash,
        experiments=tuple(experiments),
    )
    _validate_completion_contract(contract, plan_document)
    return contract


def normalized_completion_contract_to_dict(
    contract: NormalizedCompletionContract,
) -> dict[str, object]:
    value = {
        "schema_ref": contract.schema_ref,
        "plan_document_hash": contract.plan_document_hash,
        "experiments": [
            {
                "semantic_inputs": _semantic_to_dict(item.semantic_inputs),
                "brief": projection_plain_value(item.brief),
            }
            for item in contract.experiments
        ],
    }
    _validate_json_root(value, "NormalizedCompletionContract", plan_projection=True)
    return value


def normalized_completion_contract_from_dict(
    value: object,
    *,
    plan_document: dict[str, object],
) -> NormalizedCompletionContract:
    document = _exact_dict(
        value,
        {"schema_ref", "plan_document_hash", "experiments"},
        "completion_contract_invalid",
    )
    if document["schema_ref"] != NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF:
        raise BundleTargetContractError("completion_contract_schema_invalid")
    rows = _object_list(document["experiments"], "completion_contract_invalid")
    experiments: list[NormalizedExperimentCompletion] = []
    for row_value in rows:
        row = _exact_dict(
            row_value,
            {"semantic_inputs", "brief"},
            "completion_contract_invalid",
        )
        experiments.append(
            NormalizedExperimentCompletion(
                semantic_inputs=_semantic_from_dict(row["semantic_inputs"]),
                brief=_brief_from_dict(row["brief"]),
            )
        )
    contract = NormalizedCompletionContract(
        plan_document_hash=_sha256(
            document["plan_document_hash"], "PlanDocument hash"
        ),
        experiments=tuple(experiments),
    )
    _validate_json_root(value, "NormalizedCompletionContract", plan_projection=True)
    _validate_completion_contract(contract, plan_document)
    return contract


def completion_contract_hash(contract: NormalizedCompletionContract) -> str:
    return _canonical_hash(
        normalized_completion_contract_to_dict(contract),
        "NormalizedCompletionContract",
        plan_projection=True,
    )


def measurement_contract_from_dict(
    value: object,
) -> TargetMeasurementContractCandidate:
    """Parse one complete, closed, provider-neutral measurement candidate."""

    document = _exact_dict(
        value,
        {
            "schema_ref",
            "experiment_keys",
            "measurement_unit_key",
            "evaluation_protocol_lineage",
            "protocol_version",
            "checkpoint_policy",
            "result_schema_ref",
            "result_schema",
        },
        "measurement_contract_invalid",
    )
    if document["schema_ref"] != MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("measurement_contract_schema_invalid")
    result = TargetMeasurementContractCandidate(
        experiment_keys=_string_tuple(
            document["experiment_keys"], "measurement contract ExperimentKeys"
        ),
        measurement_unit_key=_ref(
            document["measurement_unit_key"], "measurement contract unit"
        ),
        evaluation_protocol_lineage=_domain_document(
            document["evaluation_protocol_lineage"],
            "evaluation protocol lineage",
        ),
        protocol_version=_protocol_version_from_dict(document["protocol_version"]),
        checkpoint_policy=_checkpoint_policy(document["checkpoint_policy"]),
        result_schema_ref=_ref(
            document["result_schema_ref"], "measurement result schema"
        ),
        result_schema=_domain_document(
            document["result_schema"], "measurement result schema"
        ),
    )
    _validate_json_root(value, "TargetMeasurementContractCandidate")
    _validate_measurement_contract(result)
    return result


def measurement_contract_to_dict(
    contract: TargetMeasurementContractCandidate,
) -> dict[str, object]:
    _validate_measurement_contract(contract)
    value = _measurement_contract_to_unvalidated_dict(contract)
    _validate_json_root(value, "TargetMeasurementContractCandidate")
    return value


def _measurement_contract_to_unvalidated_dict(
    contract: TargetMeasurementContractCandidate,
) -> dict[str, object]:
    return {
        "schema_ref": contract.schema_ref,
        "experiment_keys": list(contract.experiment_keys),
        "measurement_unit_key": contract.measurement_unit_key,
        "evaluation_protocol_lineage": (
            contract.evaluation_protocol_lineage.as_dict()
        ),
        "protocol_version": _protocol_version_to_dict(contract.protocol_version),
        "checkpoint_policy": contract.checkpoint_policy,
        "result_schema_ref": contract.result_schema_ref,
        "result_schema": contract.result_schema.as_dict(),
    }


def measurement_contract_hash(
    contract: TargetMeasurementContractCandidate,
) -> str:
    return _canonical_hash(
        measurement_contract_to_dict(contract),
        "TargetMeasurementContractCandidate",
    )


def _protocol_version_from_dict(value: object) -> FrozenProtocolVersionCandidate:
    document = _exact_dict(
        value,
        {
            "schema_ref",
            "evaluation_data",
            "split",
            "preprocessing",
            "required_metrics",
            "optional_metrics",
            "internal_part_keys",
            "aggregation",
            "preregistered_stop_rules",
        },
        "protocol_version_candidate_invalid",
    )
    if document["schema_ref"] != PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("protocol_version_candidate_schema_invalid")
    aggregation_value = document["aggregation"]
    aggregation = (
        None
        if aggregation_value is None
        else _aggregation_rule_from_dict(aggregation_value)
    )
    protocol = FrozenProtocolVersionCandidate(
        evaluation_data=_domain_document(
            document["evaluation_data"], "protocol evaluation data"
        ),
        split=_domain_document(document["split"], "protocol split"),
        preprocessing=_domain_document(
            document["preprocessing"], "protocol preprocessing"
        ),
        required_metrics=tuple(
            _metric_definition_from_dict(item)
            for item in _object_list(
                document["required_metrics"], "required_metrics_invalid"
            )
        ),
        optional_metrics=tuple(
            _metric_definition_from_dict(item)
            for item in _object_list(
                document["optional_metrics"], "optional_metrics_invalid"
            )
        ),
        internal_part_keys=_string_tuple(
            document["internal_part_keys"],
            "protocol internal part keys",
            allow_empty=True,
        ),
        aggregation=aggregation,
        preregistered_stop_rules=tuple(
            _stop_rule_from_dict(item)
            for item in _object_list(
                document["preregistered_stop_rules"],
                "preregistered_stop_rules_invalid",
            )
        ),
    )
    _validate_protocol_version(protocol)
    return protocol


def _protocol_version_to_dict(
    protocol: FrozenProtocolVersionCandidate,
) -> dict[str, object]:
    return {
        "schema_ref": protocol.schema_ref,
        "evaluation_data": protocol.evaluation_data.as_dict(),
        "split": protocol.split.as_dict(),
        "preprocessing": protocol.preprocessing.as_dict(),
        "required_metrics": [
            {
                "metric_key": metric.metric_key,
                "definition": metric.definition.as_dict(),
            }
            for metric in protocol.required_metrics
        ],
        "optional_metrics": [
            {
                "metric_key": metric.metric_key,
                "definition": metric.definition.as_dict(),
            }
            for metric in protocol.optional_metrics
        ],
        "internal_part_keys": list(protocol.internal_part_keys),
        "aggregation": (
            None
            if protocol.aggregation is None
            else {
                "rule_ref": protocol.aggregation.rule_ref,
                "rule": protocol.aggregation.rule.as_dict(),
            }
        ),
        "preregistered_stop_rules": [
            {"rule_ref": rule.rule_ref, "rule": rule.rule.as_dict()}
            for rule in protocol.preregistered_stop_rules
        ],
    }


def _aggregation_rule_from_dict(value: object) -> FrozenAggregationRule:
    document = _exact_dict(
        value,
        {"rule_ref", "rule"},
        "protocol_aggregation_rule_invalid",
    )
    result = FrozenAggregationRule(
        rule_ref=_ref(document["rule_ref"], "protocol aggregation rule"),
        rule=_domain_document(document["rule"], "protocol aggregation rule"),
    )
    _validate_aggregation_rule(result)
    return result


def _metric_definition_from_dict(value: object) -> FrozenMetricDefinition:
    document = _exact_dict(
        value,
        {"metric_key", "definition"},
        "metric_definition_invalid",
    )
    return FrozenMetricDefinition(
        metric_key=_metric_key(document["metric_key"]),
        definition=_domain_document(
            document["definition"], "Metric definition"
        ),
    )


def _stop_rule_from_dict(value: object) -> FrozenStopRule:
    document = _exact_dict(
        value,
        {"rule_ref", "rule"},
        "preregistered_stop_rule_invalid",
    )
    return FrozenStopRule(
        rule_ref=_ref(document["rule_ref"], "preregistered stop rule"),
        rule=_domain_document(document["rule"], "preregistered stop rule"),
    )


def formal_target_candidate_from_dict(
    value: object,
    *,
    completion_contract: NormalizedCompletionContract,
) -> FormalTargetCandidate:
    required_fields = {
        "schema_ref",
        "candidate",
        "semantic_inputs",
        "measurement_contract",
        "risk_class",
    }
    optional_fields = {"reference_baseline_refs", "organization_guidance"}
    if type(value) is not dict:
        raise BundleTargetContractError("formal_target_candidate_invalid")
    raw_keys = set(value)
    if not (required_fields <= raw_keys <= (required_fields | optional_fields)):
        raise BundleTargetContractError("formal_target_candidate_invalid")
    document = cast(dict[str, object], value)
    if document["schema_ref"] != FORMAL_TARGET_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("formal_target_candidate_schema_invalid")
    semantic_inputs = tuple(
        _semantic_from_dict(item)
        for item in _object_list(
            document["semantic_inputs"], "formal_target_candidate_invalid"
        )
    )
    reference_baseline_refs = (
        _reference_baseline_refs_from_list(document["reference_baseline_refs"])
        if "reference_baseline_refs" in document
        else ()
    )
    organization_guidance = (
        _validate_organization_guidance(document["organization_guidance"])
        if "organization_guidance" in document
        else None
    )
    result = FormalTargetCandidate(
        candidate=_candidate_from_dict(document["candidate"]),
        semantic_inputs=semantic_inputs,
        measurement_contract=measurement_contract_from_dict(
            document["measurement_contract"]
        ),
        risk_class=_risk_class(document["risk_class"]),
        reference_baseline_refs=reference_baseline_refs,
        organization_guidance=organization_guidance,
    )
    _validate_json_root(value, "FormalTargetCandidate", plan_projection=True)
    _validate_formal_candidate(result, completion_contract)
    return result


def formal_target_candidate_to_dict(
    candidate: FormalTargetCandidate,
    *,
    completion_contract: NormalizedCompletionContract,
) -> dict[str, object]:
    _validate_formal_candidate(candidate, completion_contract)
    value: dict[str, object] = {
        "schema_ref": candidate.schema_ref,
        "candidate": projection_plain_value(candidate.candidate),
        "semantic_inputs": [
            _semantic_to_dict(item) for item in candidate.semantic_inputs
        ],
        "measurement_contract": measurement_contract_to_dict(
            candidate.measurement_contract
        ),
        "risk_class": candidate.risk_class,
    }
    if candidate.reference_baseline_refs:
        value["reference_baseline_refs"] = list(candidate.reference_baseline_refs)
    if candidate.organization_guidance is not None:
        value["organization_guidance"] = (
            json.loads(
                _canonical_json(
                    candidate.organization_guidance, "organization_guidance"
                )
            )
            if type(candidate.organization_guidance) is dict
            else candidate.organization_guidance
        )
    _validate_json_root(value, "FormalTargetCandidate", plan_projection=True)
    return value


def _parse_strategy_brief_reports(
    raw: object,
) -> tuple[BundleBriefReport, ...]:
    if type(raw) is not list:
        raise BundleTargetContractError("formal_strategy_update_invalid")
    parsed: list[BundleBriefReport] = []
    for item in raw:
        if type(item) is not dict or set(item) != {"brief_key", "execution", "note"}:
            raise BundleTargetContractError("formal_strategy_update_invalid")
        brief_key = item["brief_key"]
        execution = item["execution"]
        note = item["note"]
        if (
            type(brief_key) is not str
            or not brief_key.strip()
            or execution not in {"full", "partial", "none"}
            or type(note) is not str
        ):
            raise BundleTargetContractError("formal_strategy_update_invalid")
        parsed.append(
            BundleBriefReport(
                brief_key=brief_key.strip(),
                execution=str(execution),
                note=note,
            )
        )
    return tuple(parsed)


def _parse_strategy_escalation(raw: object) -> BundleEscalation | None:
    if raw is None:
        return None
    if type(raw) is not dict or not set(raw).issubset({"kind", "reason", "details"}):
        raise BundleTargetContractError("formal_strategy_update_invalid")
    kind = raw.get("kind")
    reason = raw.get("reason")
    details = raw.get("details", "")
    if (
        type(kind) is not str
        or not kind.strip()
        or type(reason) is not str
        or not reason.strip()
        or type(details) is not str
    ):
        raise BundleTargetContractError("formal_strategy_update_invalid")
    return BundleEscalation(kind=kind.strip(), reason=reason.strip(), details=details)


def strategy_update_from_dict(
    value: object,
    *,
    completion_contract: NormalizedCompletionContract,
) -> FormalStrategyUpdate:
    document = _exact_object(value, "formal_strategy_update_invalid")
    required = {"schema_ref", "revision", "candidates", "requires_accepted_labels", "strategy_complete"}
    optional = {"notes", "brief_reports", "escalation"}
    if not required <= set(document) or not set(document) <= (required | optional):
        raise BundleTargetContractError("formal_strategy_update_invalid")
    if "notes" in document and type(document["notes"]) is not str:
        raise BundleTargetContractError("formal_strategy_update_notes_invalid")
    if document["schema_ref"] != FORMAL_STRATEGY_UPDATE_SCHEMA_REF:
        raise BundleTargetContractError("formal_strategy_update_schema_invalid")
    revision = _positive_int(document["revision"], "strategy revision")
    complete = _exact_bool(document["strategy_complete"], "strategy complete")
    if not complete and ("brief_reports" in document or "escalation" in document):
        raise BundleTargetContractError("formal_strategy_update_invalid")
    parsed_brief_reports = (
        _parse_strategy_brief_reports(document["brief_reports"])
        if "brief_reports" in document
        else None
    )
    parsed_escalation = (
        _parse_strategy_escalation(document["escalation"])
        if "escalation" in document
        else None
    )
    parsed_candidates = []
    items = _object_list(document["candidates"], "formal_strategy_update_invalid")
    for index, item in enumerate(items):
        try:
            candidate = formal_target_candidate_from_dict(item, completion_contract=completion_contract)
        except BundleTargetContractError as error:
            if str(error) == "protocol_metric_sets_overlap" and error.details is not None:
                error.details["candidate_index"] = index
            raise
        parsed_candidates.append(candidate)
    candidates = tuple(parsed_candidates)
    required = _string_tuple(
        document["requires_accepted_labels"],
        "requires_accepted_labels",
        allow_empty=True,
    )
    update = StrategyUpdate(
        revision=revision,
        candidates=tuple(item.candidate for item in candidates),
        requires_accepted_labels=required,
        strategy_complete=complete,
    )
    _validate_projection(update, "StrategyUpdate")
    result = FormalStrategyUpdate(
        update=update,
        candidates=candidates,
        notes=document.get("notes"),
        brief_reports=parsed_brief_reports,
        escalation=parsed_escalation,
    )
    _validate_json_root(
        value,
        "FormalStrategyUpdate",
        free_text_fields=frozenset({"notes", "brief_reports", "escalation"}),
        plan_projection=True,
    )
    return result


def strategy_update_to_dict(
    update: FormalStrategyUpdate,
    *,
    completion_contract: NormalizedCompletionContract,
) -> dict[str, object]:
    _validate_update_pair(update, completion_contract)
    value = {
        "schema_ref": update.schema_ref,
        "revision": update.update.revision,
        "candidates": [
            formal_target_candidate_to_dict(
                item, completion_contract=completion_contract
            )
            for item in update.candidates
        ],
        "requires_accepted_labels": list(update.update.requires_accepted_labels),
        "strategy_complete": update.update.strategy_complete,
    }
    if update.notes is not None:
        value["notes"] = update.notes
    if update.brief_reports is not None:
        value["brief_reports"] = [
            {
                "brief_key": item.brief_key,
                "execution": item.execution,
                "note": item.note,
            }
            for item in update.brief_reports
        ]
    if update.escalation is not None:
        value["escalation"] = {
            "kind": update.escalation.kind,
            "reason": update.escalation.reason,
            "details": update.escalation.details,
        }
    _validate_json_root(
        value,
        "FormalStrategyUpdate",
        free_text_fields=frozenset({"notes", "brief_reports", "escalation"}),
        plan_projection=True,
    )
    return value


def start_rolling_strategy(
    completion_contract: NormalizedCompletionContract,
) -> RollingStrategyState:
    return RollingStrategyState(
        completion_contract_hash=completion_contract_hash(completion_contract),
        strategy=StrategyUpdate(revision=0, candidates=()),
        candidates=(),
    )


def is_strategy_synthesis_update(update: FormalStrategyUpdate) -> bool:
    """Closing prose may advance a sealed head without changing its work."""
    return (not update.candidates and update.update.strategy_complete
            and isinstance(update.notes, str) and bool(update.notes.strip()))


def apply_strategy_update(
    state: RollingStrategyState,
    update: FormalStrategyUpdate,
    *,
    completion_contract: NormalizedCompletionContract,
    accepted_labels: frozenset[str] = frozenset(),
) -> RollingStrategyState:
    """Append one prototype rolling update; sealing runs the full cell gate."""

    _validate_state(state, completion_contract)
    _validate_update_pair(update, completion_contract)
    if state.strategy.strategy_complete and not is_strategy_synthesis_update(update):
        raise BundleTargetContractError("completed_strategy_is_immutable")
    if update.update.revision <= state.strategy.revision:
        raise BundleTargetContractError("strategy_revision_not_monotonic")
    if not update.candidates and not update.update.strategy_complete:
        raise BundleTargetContractError("strategy_update_has_no_actionable_work")
    known_labels = {item.candidate.local_label for item in state.candidates}
    if not set(accepted_labels) <= known_labels:
        raise BundleTargetContractError("accepted_strategy_label_unknown")
    if not set(update.update.requires_accepted_labels) <= set(accepted_labels):
        raise BundleTargetContractError("strategy_consumed_unaccepted_result")
    new_labels: set[str] = set()
    for item in update.candidates:
        label = item.candidate.local_label
        if label in known_labels or label in new_labels:
            raise BundleTargetContractError("strategy_repeats_target_label")
        if not set(update.update.requires_accepted_labels) <= set(
            item.candidate.depends_on_labels
        ):
            raise BundleTargetContractError("adaptive_input_missing_dependency")
        new_labels.add(label)
    merged = state.candidates + update.candidates
    _verify_candidate_set(merged, completion_contract)
    if update.update.strategy_complete:
        _verify_completion_cells(merged, completion_contract)
    result = RollingStrategyState(
        completion_contract_hash=state.completion_contract_hash,
        strategy=StrategyUpdate(
            revision=update.update.revision,
            candidates=tuple(item.candidate for item in merged),
            strategy_complete=update.update.strategy_complete,
        ),
        candidates=merged,
    )
    _validate_state(result, completion_contract)
    return result


def rolling_strategy_state_to_dict(
    state: RollingStrategyState,
    *,
    completion_contract: NormalizedCompletionContract,
) -> dict[str, object]:
    _validate_state(state, completion_contract)
    value = {
        "schema_ref": state.schema_ref,
        "completion_contract_hash": state.completion_contract_hash,
        "revision": state.strategy.revision,
        "candidates": [
            formal_target_candidate_to_dict(
                item, completion_contract=completion_contract
            )
            for item in state.candidates
        ],
        "strategy_complete": state.strategy.strategy_complete,
    }
    _validate_json_root(value, "RollingStrategyState", plan_projection=True)
    return value


def rolling_strategy_state_from_dict(
    value: object,
    *,
    completion_contract: NormalizedCompletionContract,
    previous_state: RollingStrategyState | None = None,
) -> RollingStrategyState:
    """Parse a durable snapshot, rejecting candidate removal or replacement."""

    document = _exact_dict(
        value,
        {
            "schema_ref",
            "completion_contract_hash",
            "revision",
            "candidates",
            "strategy_complete",
        },
        "rolling_strategy_state_invalid",
    )
    if document["schema_ref"] != ROLLING_STRATEGY_STATE_SCHEMA_REF:
        raise BundleTargetContractError("rolling_strategy_state_schema_invalid")
    candidates = tuple(
        formal_target_candidate_from_dict(
            item, completion_contract=completion_contract
        )
        for item in _object_list(
            document["candidates"], "rolling_strategy_state_invalid"
        )
    )
    result = RollingStrategyState(
        completion_contract_hash=_sha256(
            document["completion_contract_hash"], "completion contract hash"
        ),
        strategy=StrategyUpdate(
            revision=_nonnegative_int(document["revision"], "strategy revision"),
            candidates=tuple(item.candidate for item in candidates),
            strategy_complete=_exact_bool(
                document["strategy_complete"], "strategy complete"
            ),
        ),
        candidates=candidates,
    )
    _validate_json_root(value, "RollingStrategyState", plan_projection=True)
    _validate_state(result, completion_contract)
    if previous_state is not None:
        _validate_state(previous_state, completion_contract)
        if previous_state.strategy.strategy_complete and (
            not result.strategy.strategy_complete or result.candidates != previous_state.candidates
        ):
            raise BundleTargetContractError("completed_strategy_is_immutable")
        if result.strategy.revision <= previous_state.strategy.revision:
            raise BundleTargetContractError("strategy_revision_not_monotonic")
        old = tuple(
            formal_target_candidate_to_dict(
                item, completion_contract=completion_contract
            )
            for item in previous_state.candidates
        )
        new_prefix = tuple(
            formal_target_candidate_to_dict(
                item, completion_contract=completion_contract
            )
            for item in result.candidates[: len(old)]
        )
        if len(result.candidates) < len(old) or new_prefix != old:
            raise BundleTargetContractError("rolling_candidate_list_shrank_or_changed")
    return result


def parse_legacy_v2_target_spec(value: object) -> LegacyV2TargetSpec:
    """Parse the old minimal TargetSpec for read compatibility only."""

    target = _exact_dict(
        value,
        {
            "target_key",
            "title",
            "experiment_key",
            "gap_obligation_keys",
            "depends_on",
            "goal",
            "characteristics",
            "boundary_constraints",
            "semantic_delta",
            "contributing_idea_refs",
            "risk_class",
            "execution",
        },
        "legacy_v2_target_spec_invalid",
    )
    for field in (
        "target_key",
        "title",
        "experiment_key",
        "goal",
        "characteristics",
        "boundary_constraints",
        "semantic_delta",
    ):
        _text(target[field], field)
    _string_tuple(target["gap_obligation_keys"], "gap_obligation_keys")
    _string_tuple(target["depends_on"], "depends_on", allow_empty=True)
    _string_tuple(
        target["contributing_idea_refs"],
        "contributing_idea_refs",
        allow_empty=True,
    )
    if target["risk_class"] not in {"normal", "high"}:
        raise BundleTargetContractError("legacy_v2_target_spec_invalid")
    _freeze_legacy_execution(target["execution"])
    _validate_json_root(value, "LegacyV2TargetSpec")
    return LegacyV2TargetSpec(payload=_freeze_object(target, "LegacyV2TargetSpec"))


# ---------------------------------------------------------------------------
# Contract validation


def _validate_completion_contract(
    contract: NormalizedCompletionContract,
    plan_document: dict[str, object],
) -> None:
    if contract.schema_ref != NORMALIZED_COMPLETION_CONTRACT_SCHEMA_REF:
        raise BundleTargetContractError("completion_contract_schema_invalid")
    plan_hash, plan_briefs = _plan_briefs(plan_document)
    if contract.plan_document_hash != plan_hash:
        raise BundleTargetContractError("completion_contract_plan_drift")
    by_key: dict[str, NormalizedExperimentCompletion] = {}
    for item in contract.experiments:
        key = item.semantic_inputs.experiment_key
        if key in by_key:
            raise BundleTargetContractError("completion_contract_experiment_duplicate")
        by_key[key] = item
        _validate_projection(item.brief, "ExperimentBrief")
        plan_brief = plan_briefs.get(key)
        if plan_brief is None:
            raise BundleTargetContractError("completion_contract_experiment_unknown")
        semantic = item.semantic_inputs
        if (
            semantic.goal != plan_brief["goal"]
            or semantic.characteristics != plan_brief["characteristics"]
            or semantic.boundary_constraints != plan_brief["boundary_constraints"]
            or semantic.semantic_delta != plan_brief["semantic_delta"]
            or item.brief.experiment_key != key
            or item.brief.semantic_delta != semantic.semantic_delta
        ):
            raise BundleTargetContractError("completion_contract_semantic_drift")
        _string_tuple(
            list(item.brief.held_fixed_slots),
            "held_fixed_slots",
            allow_empty=True,
        )
        _string_tuple(
            list(item.brief.required_measurement_unit_keys),
            "required_measurement_unit_keys",
            allow_empty=True,
        )
    if set(by_key) != set(plan_briefs):
        raise BundleTargetContractError("completion_contract_experiment_set_incomplete")
    _validate_json_root(
        normalized_completion_contract_to_dict(contract),
        "NormalizedCompletionContract",
        plan_projection=True,
    )


def _validate_formal_candidate(
    formal: FormalTargetCandidate,
    contract: NormalizedCompletionContract,
) -> None:
    if formal.schema_ref != FORMAL_TARGET_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("formal_target_candidate_schema_invalid")
    _risk_class(formal.risk_class)
    _validate_reference_baseline_refs_tuple(formal.reference_baseline_refs)
    _validate_organization_guidance(formal.organization_guidance)
    contract_by_key = {
        item.brief.experiment_key: item for item in contract.experiments
    }
    candidate = formal.candidate
    _verify_candidate(
        candidate,
        {key: item.brief for key, item in contract_by_key.items()},
    )
    _validate_measurement_contract(formal.measurement_contract)
    if formal.measurement_contract.experiment_keys != candidate.experiment_keys or (
        candidate.measurement_unit_keys
        and formal.measurement_contract.measurement_unit_key
        != candidate.measurement_unit_keys[0]
    ):
        raise BundleTargetContractError("candidate_measurement_contract_binding_drift")
    semantic_by_key: dict[str, FrozenSemanticInputs] = {}
    for semantic in formal.semantic_inputs:
        if semantic.experiment_key in semantic_by_key:
            raise BundleTargetContractError("candidate_semantic_input_duplicate")
        semantic_by_key[semantic.experiment_key] = semantic
    if set(semantic_by_key) != set(candidate.experiment_keys):
        raise BundleTargetContractError("candidate_semantic_input_set_invalid")
    for key in candidate.experiment_keys:
        expected = contract_by_key[key].semantic_inputs
        if semantic_by_key[key] != expected:
            raise BundleTargetContractError("candidate_semantic_input_drift")


def _validate_measurement_contract(
    contract: TargetMeasurementContractCandidate,
) -> None:
    if type(contract) is not TargetMeasurementContractCandidate:
        raise BundleTargetContractError("measurement_contract_invalid")
    if contract.schema_ref != MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("measurement_contract_schema_invalid")
    _canonical_string_tuple(
        contract.experiment_keys,
        "measurement contract ExperimentKeys",
    )
    _ref(contract.measurement_unit_key, "measurement contract unit")
    _validate_frozen_domain_document(
        contract.evaluation_protocol_lineage,
        "evaluation protocol lineage",
    )
    _validate_protocol_version(contract.protocol_version)
    _checkpoint_policy(contract.checkpoint_policy)
    _ref(contract.result_schema_ref, "measurement result schema")
    _validate_frozen_domain_document(
        contract.result_schema,
        "measurement result schema",
    )
    _validate_json_root(
        _measurement_contract_to_unvalidated_dict(contract),
        "TargetMeasurementContractCandidate",
    )


def _validate_protocol_version(
    protocol: FrozenProtocolVersionCandidate,
) -> None:
    if type(protocol) is not FrozenProtocolVersionCandidate:
        raise BundleTargetContractError("protocol_version_candidate_invalid")
    if protocol.schema_ref != PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF:
        raise BundleTargetContractError("protocol_version_candidate_schema_invalid")
    for value, name in (
        (protocol.evaluation_data, "protocol evaluation data"),
        (protocol.split, "protocol split"),
        (protocol.preprocessing, "protocol preprocessing"),
    ):
        _validate_frozen_domain_document(value, name)
    required = _validate_metric_definitions(
        protocol.required_metrics,
        "required_metrics",
        allow_empty=True,
    )
    optional = _validate_metric_definitions(
        protocol.optional_metrics,
        "optional_metrics",
        allow_empty=True,
    )
    overlap = set(required) & set(optional)
    if overlap:
        key = next(key for key in required if key in overlap)
        raise BundleTargetContractError("protocol_metric_sets_overlap", {
            "metric_key": key, "required_index": required.index(key),
            "optional_index": optional.index(key), "overlap_count": len(overlap),
        })
    parts = _canonical_string_tuple(
        protocol.internal_part_keys,
        "protocol internal part keys",
        allow_empty=True,
    )
    if bool(parts) != (protocol.aggregation is not None):
        raise BundleTargetContractError("protocol_parts_aggregation_incomplete")
    if protocol.aggregation is not None:
        _validate_aggregation_rule(protocol.aggregation)
    stop_refs: set[str] = set()
    if (
        type(protocol.preregistered_stop_rules) is not tuple
        or len(protocol.preregistered_stop_rules)
        > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS
    ):
        raise BundleTargetContractError("preregistered_stop_rules_invalid")
    for rule in protocol.preregistered_stop_rules:
        if type(rule) is not FrozenStopRule:
            raise BundleTargetContractError("preregistered_stop_rules_invalid")
        _ref(rule.rule_ref, "preregistered stop rule")
        if rule.rule_ref in stop_refs:
            raise BundleTargetContractError("preregistered_stop_rule_duplicate")
        stop_refs.add(rule.rule_ref)
        _validate_frozen_domain_document(rule.rule, "preregistered stop rule")


def _validate_aggregation_rule(rule: FrozenAggregationRule) -> None:
    if type(rule) is not FrozenAggregationRule:
        raise BundleTargetContractError("protocol_aggregation_rule_invalid")
    _ref(rule.rule_ref, "protocol aggregation rule")
    _validate_frozen_domain_document(rule.rule, "protocol aggregation rule")


def _validate_metric_definitions(
    metrics: tuple[FrozenMetricDefinition, ...],
    name: str,
    *,
    allow_empty: bool,
) -> tuple[str, ...]:
    if (
        type(metrics) is not tuple
        or (not metrics and not allow_empty)
    ):
        raise BundleTargetContractError(f"{name}_invalid")
    keys: list[str] = []
    for metric in metrics:
        if type(metric) is not FrozenMetricDefinition:
            raise BundleTargetContractError(f"{name}_invalid")
        keys.append(_metric_key(metric.metric_key))
        _validate_frozen_domain_document(metric.definition, "Metric definition")
    if len(keys) != len(set(keys)):
        raise BundleTargetContractError("protocol_metric_key_duplicate")
    return tuple(keys)


def _validate_update_pair(
    update: FormalStrategyUpdate,
    contract: NormalizedCompletionContract,
) -> None:
    if update.schema_ref != FORMAL_STRATEGY_UPDATE_SCHEMA_REF:
        raise BundleTargetContractError("formal_strategy_update_schema_invalid")
    if update.notes is not None and type(update.notes) is not str:
        raise BundleTargetContractError("formal_strategy_update_notes_invalid")
    _positive_int(update.update.revision, "strategy revision")
    _exact_bool(update.update.strategy_complete, "strategy complete")
    if update.update.candidates != tuple(item.candidate for item in update.candidates):
        raise BundleTargetContractError("strategy_update_candidate_projection_drift")
    _string_tuple(
        list(update.update.requires_accepted_labels),
        "requires_accepted_labels",
        allow_empty=True,
    )
    for item in update.candidates:
        _validate_formal_candidate(item, contract)
    _validate_projection(update.update, "StrategyUpdate")


def _validate_state(
    state: RollingStrategyState,
    contract: NormalizedCompletionContract,
) -> None:
    if state.schema_ref != ROLLING_STRATEGY_STATE_SCHEMA_REF:
        raise BundleTargetContractError("rolling_strategy_state_schema_invalid")
    if state.completion_contract_hash != completion_contract_hash(contract):
        raise BundleTargetContractError("rolling_strategy_completion_contract_drift")
    _nonnegative_int(state.strategy.revision, "strategy revision")
    _exact_bool(state.strategy.strategy_complete, "strategy complete")
    if state.strategy.candidates != tuple(item.candidate for item in state.candidates):
        raise BundleTargetContractError("rolling_strategy_candidate_projection_drift")
    if state.strategy.requires_accepted_labels:
        raise BundleTargetContractError("rolling_state_retained_session_gate")
    for item in state.candidates:
        _validate_formal_candidate(item, contract)
    _verify_candidate_set(state.candidates, contract)
    if state.strategy.strategy_complete:
        _verify_completion_cells(state.candidates, contract)


def _verify_candidate(
    candidate: TargetCandidate,
    briefs_by_key: Mapping[str, ExperimentBrief],
) -> dict[str, str]:
    """Verify Target candidate basics without legacy cell/held-fixed locks."""

    _validate_projection(candidate, "TargetCandidate")
    _exact_bool(candidate.code_changed, "code_changed")
    _ref(candidate.local_label, "Target local label")
    experiment_keys = _canonical_string_tuple(
        candidate.experiment_keys, "candidate ExperimentKeys"
    )
    if not set(experiment_keys) <= set(briefs_by_key):
        raise BundleTargetContractError("candidate_references_unknown_experiment")
    _canonical_string_tuple(
        candidate.measurement_unit_keys,
        "measurement_unit_keys",
        allow_empty=True,
    )
    dependencies = _canonical_string_tuple(
        candidate.depends_on_labels, "candidate dependencies", allow_empty=True
    )
    if candidate.local_label in dependencies:
        raise BundleTargetContractError("candidate_self_dependency")
    bindings = _binding_map(candidate.held_fixed_bindings)
    if candidate.implementation_revision_ref is not None:
        _ref(
            candidate.implementation_revision_ref, "ImplementationRevisionRef"
        )
    route_refs = tuple(route.route_ref for route in candidate.routes)
    if not route_refs or len(route_refs) != len(set(route_refs)):
        raise BundleTargetContractError("candidate_routes_incomplete")
    for route in candidate.routes:
        _ref(route.route_ref, "semantic route")
        _canonical_string_tuple(
            route.known_external_operation_refs,
            "route external operations",
            allow_empty=True,
        )
    _canonical_string_tuple(
        candidate.direct_accepted_input_asset_refs,
        "direct accepted assets",
        allow_empty=True,
    )
    return bindings


def _verify_candidate_set(
    candidates: tuple[FormalTargetCandidate, ...],
    contract: NormalizedCompletionContract,
) -> None:
    by_label: dict[str, TargetCandidate] = {}
    briefs = {item.brief.experiment_key: item.brief for item in contract.experiments}
    for formal in candidates:
        candidate = formal.candidate
        if candidate.local_label in by_label:
            raise BundleTargetContractError("strategy_repeats_target_label")
        _verify_candidate(candidate, briefs)
        by_label[candidate.local_label] = candidate
    _verify_acyclic(by_label)


def _verify_completion_cells(
    candidates: tuple[FormalTargetCandidate, ...],
    contract: NormalizedCompletionContract,
) -> None:
    _verify_candidate_set(candidates, contract)


def _verify_acyclic(candidates: Mapping[str, TargetCandidate]) -> None:
    labels = set(candidates)
    for candidate in candidates.values():
        if not set(candidate.depends_on_labels) <= labels:
            raise BundleTargetContractError("strategy_dependency_unknown")
    reachable: set[str] = set()
    while True:
        added = {
            candidate.local_label
            for candidate in candidates.values()
            if set(candidate.depends_on_labels) <= reachable
        } - reachable
        if not added:
            break
        reachable.update(added)
    if reachable != labels:
        raise BundleTargetContractError("strategy_dependency_cycle")


# ---------------------------------------------------------------------------
# Canonical parsers


def _candidate_from_dict(value: object) -> TargetCandidate:
    if type(value) is not dict:
        raise BundleTargetContractError("target_candidate_invalid")
    allowed = set(_TARGET_CANDIDATE_FIELDS)
    if "implementation_revision_ref" not in value:
        allowed.remove("implementation_revision_ref")
    document = _exact_dict(value, allowed, "target_candidate_invalid")
    raw_impl = document.get("implementation_revision_ref")
    impl_ref = (
        None
        if raw_impl is None
        else _ref(raw_impl, "ImplementationRevisionRef")
    )
    return TargetCandidate(
        local_label=_ref(document["local_label"], "Target local label"),
        experiment_keys=_string_tuple(document["experiment_keys"], "ExperimentKeys"),
        measurement_unit_keys=_string_tuple(
            document["measurement_unit_keys"], "measurement_unit_keys"
        ),
        held_fixed_bindings=tuple(
            _held_fixed_from_dict(item)
            for item in _object_list(
                document["held_fixed_bindings"], "held_fixed_bindings"
            )
        ),
        implementation_revision_ref=impl_ref,
        code_changed=_exact_bool(document["code_changed"], "code_changed"),
        routes=tuple(
            _route_from_dict(item)
            for item in _object_list(document["routes"], "routes")
        ),
        depends_on_labels=_string_tuple(
            document["depends_on_labels"], "depends_on_labels", allow_empty=True
        ),
        direct_accepted_input_asset_refs=_string_tuple(
            document["direct_accepted_input_asset_refs"],
            "direct_accepted_input_asset_refs",
            allow_empty=True,
        ),
    )


def _held_fixed_from_dict(value: object) -> HeldFixedBinding:
    document = _exact_dict(
        value,
        {"semantic_slot", "implementation_revision_ref"},
        "held_fixed_binding_invalid",
    )
    return HeldFixedBinding(
        semantic_slot=_ref(document["semantic_slot"], "held-fixed slot"),
        implementation_revision_ref=_ref(
            document["implementation_revision_ref"], "held-fixed revision"
        ),
    )


def _route_from_dict(value: object) -> RouteSpec:
    document = _exact_dict(
        value,
        {"route_ref", "known_external_operation_refs"},
        "route_invalid",
    )
    return RouteSpec(
        route_ref=_ref(document["route_ref"], "route ref"),
        known_external_operation_refs=_string_tuple(
            document["known_external_operation_refs"],
            "external operation refs",
            allow_empty=True,
        ),
    )


def _brief_from_dict(value: object) -> ExperimentBrief:
    document = _exact_dict(
        value,
        {
            "experiment_key",
            "semantic_delta",
            "held_fixed_slots",
            "required_measurement_unit_keys",
        },
        "normalized_experiment_brief_invalid",
    )
    return ExperimentBrief(
        experiment_key=_ref(document["experiment_key"], "ExperimentKey"),
        semantic_delta=_plan_text(document["semantic_delta"], "SemanticDelta"),
        held_fixed_slots=_string_tuple(
            document["held_fixed_slots"], "held_fixed_slots", allow_empty=True
        ),
        required_measurement_unit_keys=_string_tuple(
            document["required_measurement_unit_keys"],
            "required_measurement_unit_keys",
            allow_empty=True,
        ),
    )


def _semantic_from_dict(value: object) -> FrozenSemanticInputs:
    document = _exact_dict(
        value,
        {
            "experiment_key",
            "goal",
            "characteristics",
            "boundary_constraints",
            "semantic_delta",
        },
        "semantic_normalization_invalid",
    )
    return FrozenSemanticInputs(
        experiment_key=_ref(document["experiment_key"], "ExperimentKey"),
        goal=_plan_text(document["goal"], "Goal"),
        characteristics=_plan_text(document["characteristics"], "Characteristics"),
        boundary_constraints=_plan_text(
            document["boundary_constraints"], "BoundaryConstraints"
        ),
        semantic_delta=_plan_text(document["semantic_delta"], "SemanticDelta"),
    )


def _semantic_to_dict(value: FrozenSemanticInputs) -> dict[str, object]:
    return {
        "experiment_key": value.experiment_key,
        "goal": value.goal,
        "characteristics": value.characteristics,
        "boundary_constraints": value.boundary_constraints,
        "semantic_delta": value.semantic_delta,
    }


# ---------------------------------------------------------------------------
# Plan/execution projections and primitive closed-value helpers


def _plan_briefs(
    plan_document: dict[str, object],
) -> tuple[str, dict[str, dict[str, object]]]:
    # An accepted upstream Plan is a complete document, not a short Bundle
    # projection. Keep its exact bytes/hash under the complete root budget.
    plan_hash = _validate_json_root(plan_document, "PlanDocument", plan_document=True)
    if (
        plan_document.get("schema_ref") != PLAN_DOCUMENT_SCHEMA_REF
        or plan_document.get("kind") != "PlanDocument"
        or plan_document.get("bundle_disposition") != "work_required"
    ):
        raise BundleTargetContractError("completion_contract_plan_invalid")
    gaps_value = plan_document.get("gap_set")
    briefs_value = plan_document.get("work_briefs")
    gaps = set(_string_list(gaps_value, "Plan gap_set"))
    if not gaps or type(briefs_value) is not list or not briefs_value:
        raise BundleTargetContractError("completion_contract_plan_has_no_work")
    result: dict[str, dict[str, object]] = {}
    for value in briefs_value:
        brief = _exact_dict(
            value,
            {"key", "obligation_keys", "goal", "design_and_constraints", "idea_refs"},
            "plan_brief_invalid",
        )
        key = _ref(brief["key"], "ExperimentKey")
        if key in result:
            raise BundleTargetContractError("plan_brief_duplicate")
        brief_gaps = _string_list(brief["obligation_keys"], "brief gaps")
        if not brief_gaps or not set(brief_gaps) <= gaps:
            raise BundleTargetContractError("plan_brief_gap_invalid")
        goal = _plan_text(brief["goal"], "goal")
        design = _plan_text(brief["design_and_constraints"], "design_and_constraints")
        idea_refs = _string_list(
            brief["idea_refs"],
            "contributing idea refs",
            allow_empty=True,
        )
        result[key] = {
            "experiment_key": key,
            "gap_obligation_keys": brief_gaps,
            "goal": goal,
            "characteristics": design,
            "boundary_constraints": design,
            "semantic_delta": design,
            "contributing_idea_refs": idea_refs,
        }
    return plan_hash, result


def _freeze_legacy_execution(value: object) -> FrozenJsonObject:
    """Preserve already accepted v2 payloads for diagnostics only."""

    document = _exact_object(value, "legacy_target_execution_invalid")
    _validate_json_root(document, "Legacy Target execution")
    return _freeze_object(document, "Legacy Target execution")


def _binding_map(bindings: tuple[HeldFixedBinding, ...]) -> dict[str, str]:
    result: dict[str, str] = {}
    for binding in bindings:
        slot = _ref(binding.semantic_slot, "held-fixed slot")
        revision = _ref(binding.implementation_revision_ref, "held-fixed revision")
        if slot in result:
            raise BundleTargetContractError("held_fixed_slot_duplicate")
        result[slot] = revision
    return result


def _freeze_object(value: dict[str, object], name: str) -> FrozenJsonObject:
    return FrozenJsonObject(_canonical_json(value, name))


def _domain_document(value: object, name: str) -> FrozenJsonObject:
    document = _exact_object(value, f"{name}_invalid")
    _validate_json_root(document, name)
    _validate_domain_document_root(document, name)
    return _freeze_object(document, name)


def _validate_frozen_domain_document(
    value: FrozenJsonObject,
    name: str,
) -> None:
    # Memoize only successful pure validation of bounded, exact string values.
    # Full content and name keys revalidate even a forcibly mutated frozen object;
    # unusual types and larger values retain the original validation/error path.
    if (
        type(value) is FrozenJsonObject
        and type(value.canonical_json) is str
        and type(name) is str
        and len(value.canonical_json) <= 16_384
        and len(name) <= 128
    ):
        return _validate_small_frozen_domain_document(value.canonical_json, name)
    return _validate_frozen_domain_document_uncached(value, name)


@lru_cache(maxsize=256)
def _validate_small_frozen_domain_document(canonical: str, name: str) -> None:
    # Store only the successful None result, never a mutable parsed dictionary.
    _validate_frozen_domain_document_uncached(FrozenJsonObject(canonical), name)


def _validate_frozen_domain_document_uncached(
    value: FrozenJsonObject,
    name: str,
) -> None:
    if type(value) is not FrozenJsonObject:
        raise BundleTargetContractError(f"{name}_invalid")
    try:
        document = value.as_dict()
    except (json.JSONDecodeError, TypeError, ValueError) as error:
        raise BundleTargetContractError(f"{name}_invalid") from error
    canonical = _canonical_json(document, name)
    if value.canonical_json != canonical:
        raise BundleTargetContractError(f"{name}_not_canonical")
    _validate_json_root(document, name)
    _validate_domain_document_root(document, name)


def _validate_domain_document_root(
    document: dict[str, object],
    name: str,
) -> None:
    if not document:
        raise BundleTargetContractError(f"{name}_invalid")
    # Only exact system runtime routing keys are forbidden. Ordinary scientific
    # terms (image, adapter, execution, command, provider, etc.) remain allowed.
    # For result_schema, only root keys and list elements are checked so schema
    # property names stay free.
    schema_document = name == "measurement result schema"
    pending: list[tuple[object, str]] = [(document, name)]
    while pending:
        value, path = pending.pop()
        if type(value) is dict:
            nested = cast(dict[str, object], value)
            for raw_key in nested:
                if raw_key.casefold().replace("-", "_") in _DOMAIN_ROUTING_FIELDS:
                    field_path = f"{path}.{raw_key}"
                    raise BundleTargetContractError(
                        "domain_document_contains_runtime_routing",
                        details={"path": field_path, "key": raw_key, "document": name},
                        code="domain_document_contains_runtime_routing",
                        detail_path=field_path,
                        diagnostic=(
                            f"{name} contains forbidden system runtime routing key "
                            f"{raw_key!r} at {field_path}. Remove system routing keys "
                            f"({sorted(_DOMAIN_ROUTING_FIELDS)}) from measurement protocol documents."
                        ),
                    )
            if not schema_document:
                for raw_key, child in nested.items():
                    pending.append((child, f"{path}.{raw_key}"))
        elif type(value) is list:
            for idx, child in enumerate(cast(list[object], value)):
                pending.append((child, f"{path}[{idx}]"))


def _reference_baseline_refs_from_list(value: object) -> tuple[str, ...]:
    if type(value) is not list:
        raise BundleTargetContractError(
            "reference_baseline_refs_invalid",
            details={"path": "reference_baseline_refs"},
            code="reference_baseline_refs_invalid",
            detail_path="reference_baseline_refs",
            diagnostic=(
                "reference_baseline_refs must be a list of distinct non-empty "
                f"baseline reference strings (1..{_REFERENCE_BASELINE_REF_MAX_CHARS} chars)."
            ),
        )
    return _validate_reference_baseline_refs_items(value)


def _validate_reference_baseline_refs_tuple(value: object) -> tuple[str, ...]:
    if type(value) is not tuple:
        raise BundleTargetContractError(
            "reference_baseline_refs_invalid",
            details={"path": "reference_baseline_refs"},
            code="reference_baseline_refs_invalid",
            detail_path="reference_baseline_refs",
            diagnostic=(
                "reference_baseline_refs must be a tuple of distinct non-empty "
                f"baseline reference strings (1..{_REFERENCE_BASELINE_REF_MAX_CHARS} chars)."
            ),
        )
    return _validate_reference_baseline_refs_items(value)


def _validate_reference_baseline_refs_items(
    items: list[object] | tuple[object, ...],
) -> tuple[str, ...]:
    if len(items) > _REFERENCE_BASELINE_REFS_MAX_ITEMS:
        raise BundleTargetContractError(
            "reference_baseline_refs_invalid",
            details={"path": "reference_baseline_refs"},
            code="reference_baseline_refs_invalid",
            detail_path="reference_baseline_refs",
            diagnostic=(
                f"reference_baseline_refs exceeds maximum length "
                f"({_REFERENCE_BASELINE_REFS_MAX_ITEMS}); got {len(items)}."
            ),
        )
    seen: set[str] = set()
    result: list[str] = []
    for index, item in enumerate(items):
        item_path = f"reference_baseline_refs[{index}]"
        if (
            type(item) is not str
            or not item
            or item != item.strip()
            or len(item) > _REFERENCE_BASELINE_REF_MAX_CHARS
            or any(char in item for char in ("\x00", "\r", "\n"))
        ):
            raise BundleTargetContractError(
                "reference_baseline_refs_invalid",
                details={"path": item_path},
                code="reference_baseline_refs_invalid",
                detail_path=item_path,
                diagnostic=(
                    f"{item_path} must be a trimmed non-empty string of "
                    f"1..{_REFERENCE_BASELINE_REF_MAX_CHARS} characters without control line breaks; "
                    f"got {item!r}."
                ),
            )
        _utf8(item, item_path)
        if item in seen:
            raise BundleTargetContractError(
                "reference_baseline_refs_invalid",
                details={"path": item_path},
                code="reference_baseline_refs_invalid",
                detail_path=item_path,
                diagnostic=f"Duplicate baseline_ref {item!r} at {item_path}.",
            )
        seen.add(item)
        result.append(item)
    return tuple(result)


def _contains_nul_char(value: object) -> bool:
    if type(value) is str:
        return "\x00" in value
    if type(value) is dict:
        return any(
            _contains_nul_char(k) or _contains_nul_char(v)
            for k, v in value.items()
        )
    if type(value) is list:
        return any(_contains_nul_char(item) for item in value)
    return False


def _validate_organization_guidance(
    value: object,
) -> str | dict[str, object] | None:
    if value is None:
        return None
    if type(value) is str:
        if "\x00" in value:
            raise BundleTargetContractError(
                "organization_guidance_invalid",
                details={"path": "organization_guidance"},
                code="organization_guidance_invalid",
                detail_path="organization_guidance",
                diagnostic="organization_guidance must not contain NUL characters.",
            )
        _utf8(value, "organization_guidance")
        return value
    if type(value) is dict:
        _validate_json_root(
            value,
            "organization_guidance",
            free_text_subtree=True,
        )
        if _contains_nul_char(value):
            raise BundleTargetContractError(
                "organization_guidance_invalid",
                details={"path": "organization_guidance"},
                code="organization_guidance_invalid",
                detail_path="organization_guidance",
                diagnostic="organization_guidance must not contain NUL characters.",
            )
        canonical = _canonical_json(value, "organization_guidance")
        return cast(dict[str, object], json.loads(canonical))
    raise BundleTargetContractError(
        "organization_guidance_invalid",
        details={"path": "organization_guidance"},
        code="organization_guidance_invalid",
        detail_path="organization_guidance",
        diagnostic="organization_guidance must be a string, JSON object, or null.",
    )


def _validate_json_root(
    value: object, name: str, *, free_text_fields: frozenset[str] = frozenset(),
    plan_document: bool = False, plan_projection: bool = False,
    free_text_subtree: bool = False,
) -> str:
    state = {"nodes": 0}

    def visit(
        item: object, depth: int, *, free_text: bool = False,
        plan_text: bool = False,
    ) -> None:
        if depth > _BUNDLE_ROOT_MAX_DEPTH:
            raise BundleTargetContractError(f"{name} exceeds depth budget")
        state["nodes"] += 1
        if state["nodes"] > BUNDLE_ROOT_MAX_NODES:
            raise BundleTargetContractError(f"{name} exceeds node budget")
        if type(item) is dict:
            if len(item) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS:
                raise BundleTargetContractError(f"{name} has oversized object")
            # Only closed records carrying exact inherited Plan prose use
            # its text contract; other fields retain short projection limits.
            plan_prose = plan_projection and set(item) in (
                _PLAN_SEMANTIC_FIELDS, _NORMALIZED_BRIEF_FIELDS
            )
            formal_candidate = (
                plan_projection
                and item.get("schema_ref") == FORMAL_TARGET_CANDIDATE_SCHEMA_REF
            )
            for key, nested in item.items():
                if type(key) is not str:
                    raise BundleTargetContractError(f"{name} has non-string key")
                _utf8(key, name)
                visit(
                    nested, depth + 1,
                    free_text=(
                        free_text
                        or (depth == 0 and key in free_text_fields)
                        or (formal_candidate and key == "organization_guidance")
                    ),
                    plan_text=(plan_prose and key in _PLAN_PROSE_FIELDS),
                )
            return
        if type(item) is list:
            if len(item) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS:
                raise BundleTargetContractError(f"{name} has oversized list")
            for nested in item:
                visit(nested, depth + 1, free_text=free_text)
            return
        if type(item) is str:
            if plan_text and len(item) > PLAN_TEXT_MAX_CHARS:
                raise BundleTargetContractError(f"{name} has oversized Plan text")
            # Research notes and organization_guidance are free prose, not short
            # projection identifiers. They still count towards this document's
            # complete UTF-8 budget.
            if (
                len(_utf8(item, name)) > BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES
                and not free_text and not plan_document and not plan_text
            ):
                raise BundleTargetContractError(f"{name} has oversized text")
            return
        if type(item) is bool or item is None:
            return
        if type(item) is int:
            if abs(item) > BUNDLE_CANONICAL_INTEGER_MAX_ABS:
                raise BundleTargetContractError(f"{name} has oversized integer")
            return
        if type(item) is float:
            if not math.isfinite(item):
                raise BundleTargetContractError(f"{name} has non-finite number")
            return
        raise BundleTargetContractError(f"{name} has non-canonical value")

    try:
        visit(value, 0, free_text=free_text_subtree)
        encoded = _canonical_json(value, name).encode("utf-8")
    except RecursionError as error:
        raise BundleTargetContractError(f"{name} is recursive") from error
    if len(encoded) > BUNDLE_ROOT_MAX_SERIALIZED_BYTES:
        raise BundleTargetContractError(f"{name} exceeds byte budget")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_json(value: object, name: str) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError, OverflowError, UnicodeError) as error:
        raise BundleTargetContractError(f"{name} is not canonical UTF-8 JSON") from error


def _canonical_hash(
    value: object, name: str, *, plan_projection: bool = False,
) -> str:
    return _validate_json_root(value, name, plan_projection=plan_projection)


def _exact_dict(value: object, fields: set[str], code: str) -> dict[str, object]:
    if type(value) is not dict or set(value) != fields:
        raise BundleTargetContractError(code)
    return cast(dict[str, object], value)


def _exact_object(value: object, code: str) -> dict[str, object]:
    if type(value) is not dict or not value:
        raise BundleTargetContractError(code)
    return cast(dict[str, object], value)


def _object_list(value: object, code: str) -> list[dict[str, object]]:
    if type(value) is not list or len(value) > BUNDLE_PROJECTION_MAX_TUPLE_ITEMS:
        raise BundleTargetContractError(code)
    if any(type(item) is not dict for item in value):
        raise BundleTargetContractError(code)
    return cast(list[dict[str, object]], value)


def _string_list(value: object, name: str, *, allow_empty: bool = False) -> list[str]:
    if type(value) is not list:
        raise BundleTargetContractError(f"{name}_invalid")
    result = [_ref(item, name) for item in value]
    if (not result and not allow_empty) or len(result) != len(set(result)):
        raise BundleTargetContractError(f"{name}_invalid")
    return result


def _string_tuple(value: object, name: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    return tuple(_string_list(value, name, allow_empty=allow_empty))


def _canonical_string_tuple(
    value: object, name: str, *, allow_empty: bool = False
) -> tuple[str, ...]:
    if type(value) is not tuple:
        raise BundleTargetContractError(f"{name}_invalid")
    result = tuple(_ref(item, name) for item in value)
    if (not result and not allow_empty) or len(result) != len(set(result)):
        raise BundleTargetContractError(f"{name}_invalid")
    return result


def _text(value: object, name: str) -> str:
    if type(value) is not str or not value.strip():
        raise BundleTargetContractError(f"{name}_invalid")
    if len(_utf8(value, name)) > BUNDLE_PROJECTION_STRING_MAX_UTF8_BYTES:
        raise BundleTargetContractError(f"{name}_invalid")
    return value


def _plan_text(value: object, name: str) -> str:
    """Use the upstream Plan contract for inherited research prose."""
    if type(value) is not str or not value.strip() or len(value) > PLAN_TEXT_MAX_CHARS:
        raise BundleTargetContractError(f"{name}_invalid")
    _utf8(value, name)
    return value


def _ref(value: object, name: str) -> str:
    result = _text(value, name)
    if result != result.strip() or any(char in result for char in ("\x00", "\r", "\n")):
        raise BundleTargetContractError(f"{name}_invalid")
    return result


def _metric_key(value: object) -> str:
    result = _ref(value, "MetricKey")
    if len(_utf8(result, "MetricKey")) > 128:
        raise BundleTargetContractError("MetricKey_invalid")
    return result


def _sha256(value: object, name: str) -> str:
    result = _ref(value, name)
    if len(result) != 64 or any(char not in "0123456789abcdef" for char in result):
        raise BundleTargetContractError(f"{name}_invalid")
    return result


def _utf8(value: str, name: str) -> bytes:
    try:
        return value.encode("utf-8")
    except UnicodeError as error:
        raise BundleTargetContractError(f"{name} is not UTF-8") from error


def _exact_bool(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise BundleTargetContractError(f"{name}_invalid")
    return value


def _risk_class(value: object) -> str:
    if type(value) is not str or value not in {"normal", "high"}:
        raise BundleTargetContractError("formal_target_risk_class_invalid")
    return value


def _checkpoint_policy(value: object) -> str:
    if type(value) is not str or value not in {
        "forbidden",
        "optional",
        "required",
    }:
        raise BundleTargetContractError("measurement_checkpoint_policy_invalid")
    return value


def _nonnegative_int(value: object, name: str) -> int:
    if type(value) is not int or value < 0 or value > BUNDLE_CANONICAL_INTEGER_MAX_ABS:
        raise BundleTargetContractError(f"{name}_invalid")
    return value


def _positive_int(value: object, name: str) -> int:
    result = _nonnegative_int(value, name)
    if result < 1:
        raise BundleTargetContractError(f"{name}_invalid")
    return result


# ---------------------------------------------------------------------------
# r9 Ticket #09: Simplified 8-key Bundle TargetSpec contract
# ---------------------------------------------------------------------------

BUNDLE_TARGET_SPEC_KEYS: frozenset[str] = frozenset(
    {
        "label",
        "brief_keys",
        "depends_on",
        "input_refs",
        "reference_baseline_refs",
        "risk_class",
        "evaluation_protocol",
        "guidance",
    }
)

_MOUNTED_MATERIAL_RE = re.compile(r"^M[1-9][0-9]*$")
_CONTENT_SELECTION_RE = re.compile(r"^content_selection_[0-9a-z]{12}$")
_ACCEPTED_INPUT_PREFIXES = (
    "dataset_",
    "environment_",
    "asset_version_",
    "target_commit_",
)


def _validate_target_input_ref_r9(value: object) -> str:
    if not isinstance(value, str):
        raise BundleTargetContractError(
            "target_input_ref_invalid",
            code="target_input_ref_invalid",
            detail_path="input_refs",
            diagnostic="Each entry in input_refs must be a non-empty string.",
        )
    ref = value.strip()
    if not ref or "\x00" in ref or "\n" in ref or "\r" in ref:
        raise BundleTargetContractError(
            "target_input_ref_invalid",
            code="target_input_ref_invalid",
            detail_path="input_refs",
            diagnostic="input_refs entry must be a non-empty single-line identifier.",
        )
    _legacy_prefix = "dataset_" + "version_"
    if ref.startswith(_legacy_prefix):
        raise BundleTargetContractError(
            "deprecated_legacy_dataset_ref: use unified single-layer dataset_*",
            code="deprecated_legacy_dataset_ref",
            detail_path="input_refs",
            diagnostic="Legacy versioned dataset identifiers are removed in r9; pass unified single-layer dataset_*.",
        )
    if (
        _MOUNTED_MATERIAL_RE.fullmatch(ref)
        or _CONTENT_SELECTION_RE.fullmatch(ref)
        or any(ref.startswith(prefix) and len(ref) > len(prefix) for prefix in _ACCEPTED_INPUT_PREFIXES)
    ):
        return ref
    raise BundleTargetContractError(
        f"target_input_ref_unsupported: {ref!r}",
        code="target_input_ref_unsupported",
        detail_path="input_refs",
        diagnostic=(
            "input_refs accepts dataset_*, environment_*, asset_version_*, "
            "target_commit_*, mounted materials (M1/M2), and content_selection_<12b36>."
        ),
    )


def validate_bundle_target_spec_8(spec: object) -> dict[str, object]:
    """Validate and normalize the r9 #09 8-key Bundle TargetSpec."""
    if not isinstance(spec, Mapping):
        raise BundleTargetContractError(
            "target_spec_not_object",
            code="target_spec_not_object",
            diagnostic="TargetSpec must be a JSON object with the 8 r9 keys.",
        )
    keys = set(spec.keys())
    if "routes" in keys:
        raise BundleTargetContractError(
            "target_spec_routes_removed: routes[] is removed in r9 #09",
            code="target_spec_routes_removed",
            detail_path="routes",
            diagnostic="Remove routes[]; Bundle TargetSpec uses the 8-key contract.",
        )
    extra = sorted(keys - BUNDLE_TARGET_SPEC_KEYS)
    missing = sorted(BUNDLE_TARGET_SPEC_KEYS - keys)
    if extra or missing:
        raise BundleTargetContractError(
            f"target_spec_keys_invalid: missing={missing}, extra={extra}",
            code="target_spec_keys_invalid",
            diagnostic=f"TargetSpec requires exact 8 keys {sorted(BUNDLE_TARGET_SPEC_KEYS)}; missing={missing}, extra={extra}.",
        )
    label = _ref(spec["label"], "label")
    brief_keys_raw = spec["brief_keys"]
    if not isinstance(brief_keys_raw, (list, tuple)) or not brief_keys_raw:
        raise BundleTargetContractError(
            "target_spec_brief_keys_invalid",
            code="target_spec_brief_keys_invalid",
            detail_path="brief_keys",
            diagnostic="brief_keys must be a non-empty list of unique brief_key strings.",
        )
    brief_keys = [_ref(item, "brief_key") for item in brief_keys_raw]
    if len(brief_keys) != len(set(brief_keys)):
        raise BundleTargetContractError(
            "target_spec_brief_keys_duplicate",
            code="target_spec_brief_keys_duplicate",
            detail_path="brief_keys",
        )

    depends_raw = spec["depends_on"]
    if not isinstance(depends_raw, (list, tuple)):
        raise BundleTargetContractError(
            "target_spec_depends_on_invalid",
            code="target_spec_depends_on_invalid",
            detail_path="depends_on",
        )
    depends_on = [_ref(item, "depends_on") for item in depends_raw]
    if len(depends_on) != len(set(depends_on)):
        raise BundleTargetContractError(
            "target_spec_depends_on_duplicate",
            code="target_spec_depends_on_duplicate",
            detail_path="depends_on",
        )

    inputs_raw = spec["input_refs"]
    if not isinstance(inputs_raw, (list, tuple)):
        raise BundleTargetContractError(
            "target_spec_input_refs_invalid",
            code="target_spec_input_refs_invalid",
            detail_path="input_refs",
        )
    input_refs = [_validate_target_input_ref_r9(item) for item in inputs_raw]
    if len(input_refs) != len(set(input_refs)):
        raise BundleTargetContractError(
            "target_spec_input_refs_duplicate",
            code="target_spec_input_refs_duplicate",
            detail_path="input_refs",
        )

    baselines_raw = spec["reference_baseline_refs"]
    if not isinstance(baselines_raw, (list, tuple)):
        raise BundleTargetContractError(
            "reference_baseline_refs_invalid",
            code="reference_baseline_refs_invalid",
            detail_path="reference_baseline_refs",
        )
    reference_baseline_refs = list(_validate_reference_baseline_refs_items(list(baselines_raw)))

    risk_class = _risk_class(spec["risk_class"])
    evaluation_protocol = _text(spec["evaluation_protocol"], "evaluation_protocol")
    guidance = _text(spec["guidance"], "guidance")

    return {
        "label": label,
        "brief_keys": brief_keys,
        "depends_on": depends_on,
        "input_refs": input_refs,
        "reference_baseline_refs": reference_baseline_refs,
        "risk_class": risk_class,
        "evaluation_protocol": evaluation_protocol,
        "guidance": guidance,
    }
