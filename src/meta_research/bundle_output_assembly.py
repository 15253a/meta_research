"""Restore immutable Plan prose and system-derived fields after the root chooses its scientific design."""
from copy import deepcopy

from meta_research.bundle_contract import TARGET_PLAN_SCHEMA_REF
from meta_research.bundle_target_contract import (
    FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
    FORMAL_TARGET_CANDIDATE_SCHEMA_REF,
    MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF,
    PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF,
    BundleTargetContractError,
    build_normalized_completion_contract,
    normalized_completion_contract_to_dict,
)
from meta_research.owners.common import canonical_hash


_SEMANTIC_FIELDS = ("experiment_key", "goal", "characteristics", "boundary_constraints", "semantic_delta")


def assemble_completion_contract(plan_document):
    briefs = plan_document.get("work_briefs")
    if not isinstance(briefs, list):
        raise BundleTargetContractError("completion_contract_invalid")
    normalizations = tuple(
        {
            "experiment_key": brief["key"],
            "held_fixed_slots": [],
            "required_measurement_unit_keys": [],
        }
        for brief in briefs
        if isinstance(brief, dict) and isinstance(brief.get("key"), str)
    )
    return normalized_completion_contract_to_dict(
        build_normalized_completion_contract(plan_document, normalizations)
    )


def assemble_strategy_update(value, plan_document, *, revision=None):
    result = deepcopy(value)
    if not isinstance(result, dict) or not isinstance(result.get("candidates"), list):
        raise BundleTargetContractError("formal_strategy_update_invalid")
    result.setdefault("schema_ref", FORMAL_STRATEGY_UPDATE_SCHEMA_REF)
    if "revision" not in result and revision is not None:
        result["revision"] = revision
    semantics = {
        brief["key"]: {
            "experiment_key": brief["key"],
            "goal": brief["goal"],
            "characteristics": brief["design_and_constraints"],
            "boundary_constraints": brief["design_and_constraints"],
            "semantic_delta": brief["design_and_constraints"],
        }
        for brief in plan_document["work_briefs"]
    }
    for index, candidate_wrapper in enumerate(result["candidates"]):
        if not isinstance(candidate_wrapper, dict) or not isinstance(candidate_wrapper.get("candidate"), dict):
            raise BundleTargetContractError(
                "formal_target_candidate_invalid",
                code="formal_target_candidate_invalid",
                detail_path=f"candidates[{index}]",
                diagnostic=f"candidates[{index}] must be an object containing a 'candidate' object.",
            )
        candidate_wrapper.setdefault("schema_ref", FORMAL_TARGET_CANDIDATE_SCHEMA_REF)
        candidate = candidate_wrapper["candidate"]
        local_label = candidate.get("local_label")
        keys = candidate.get("experiment_keys")
        if (not isinstance(keys, list) or not keys or any(not isinstance(key, str) or key not in semantics for key in keys)
                or len(keys) != len(set(keys))):
            raise BundleTargetContractError(
                f"formal_target_candidate_experiment_invalid:candidates[{index}].candidate.experiment_keys",
                code="formal_target_candidate_experiment_invalid",
                detail_path=f"candidates[{index}].candidate.experiment_keys",
                diagnostic=(
                    f"candidates[{index}].candidate.experiment_keys must be a non-empty list "
                    f"of unique experiment_key values declared in the accepted Plan {sorted(semantics)!r}; "
                    f"got {keys!r}."
                ),
            )
        if isinstance(local_label, str) and local_label.strip():
            candidate["measurement_unit_keys"] = [local_label]
        candidate["held_fixed_bindings"] = []
        candidate.setdefault("implementation_revision_ref", None)
        mc = candidate_wrapper.get("measurement_contract")
        if isinstance(mc, dict):
            mc.setdefault("schema_ref", MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF)
            mc["experiment_keys"] = deepcopy(keys)
            if isinstance(local_label, str) and local_label.strip():
                mc["measurement_unit_key"] = local_label
            mc.setdefault("checkpoint_policy", "optional")
            if "result_schema_ref" not in mc and isinstance(mc.get("result_schema"), dict):
                mc["result_schema_ref"] = canonical_hash(mc["result_schema"])
            pv = mc.get("protocol_version")
            if isinstance(pv, dict):
                pv.setdefault("schema_ref", PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF)
        frozen = [deepcopy(semantics[key]) for key in keys]
        if "semantic_inputs" in candidate_wrapper:
            supplied = candidate_wrapper["semantic_inputs"]
            if (not isinstance(supplied, list) or len(supplied) != len(frozen)
                    or any(not isinstance(item, dict) or item not in frozen for item in supplied)
                    or any(item not in supplied for item in frozen)):
                raise BundleTargetContractError(
                    f"formal_target_candidate_semantic_conflict:candidates[{index}].semantic_inputs",
                    code="formal_target_candidate_semantic_conflict",
                    detail_path=f"candidates[{index}].semantic_inputs",
                    diagnostic=(
                        f"candidates[{index}].semantic_inputs conflicts with the frozen Plan ExperimentBrief "
                        f"prose for experiment_keys={keys!r}; omit semantic_inputs or match the accepted Plan verbatim."
                    ),
                )
        else:
            candidate_wrapper["semantic_inputs"] = frozen
        if "reference_baseline_refs" in candidate_wrapper:
            raw_refs = candidate_wrapper["reference_baseline_refs"]
            if raw_refs is None or raw_refs == []:
                candidate_wrapper.pop("reference_baseline_refs", None)
        if "organization_guidance" in candidate_wrapper:
            raw_guidance = candidate_wrapper["organization_guidance"]
            if (
                isinstance(raw_guidance, dict)
                and set(raw_guidance) == {"json_object"}
                and isinstance(raw_guidance["json_object"], dict)
            ):
                raw_guidance = raw_guidance["json_object"]
                candidate_wrapper["organization_guidance"] = raw_guidance
            if raw_guidance is None or (
                isinstance(raw_guidance, str) and not raw_guidance.strip()
            ):
                candidate_wrapper.pop("organization_guidance", None)
    return result


def assemble_bundle_target_spec_8_to_candidate(spec_8, plan_document):
    """Validate one r9 #09 8-key TargetSpec and map it to internal RG candidate shape."""
    from meta_research.bundle_target_contract import validate_bundle_target_spec_8

    normalized = validate_bundle_target_spec_8(spec_8)
    label = normalized["label"]
    brief_keys = list(normalized["brief_keys"])
    protocol_text = normalized["evaluation_protocol"]
    guidance_text = normalized["guidance"]
    return {
        "schema_ref": FORMAL_TARGET_CANDIDATE_SCHEMA_REF,
        "candidate": {
            "local_label": label,
            "experiment_keys": brief_keys,
            "implementation_revision_ref": None,
            "code_changed": False,
            "routes": [{"route_ref": f"route-{label}", "known_external_operation_refs": []}],
            "depends_on_labels": list(normalized["depends_on"]),
            "direct_accepted_input_asset_refs": list(normalized["input_refs"]),
        },
        "measurement_contract": {
            "schema_ref": MEASUREMENT_CONTRACT_CANDIDATE_SCHEMA_REF,
            "evaluation_protocol_lineage": {"protocol": protocol_text},
            "protocol_version": {
                "schema_ref": PROTOCOL_VERSION_CANDIDATE_SCHEMA_REF,
                "evaluation_data": {"protocol": protocol_text},
                "split": {"protocol": protocol_text},
                "preprocessing": {"protocol": protocol_text},
                "required_metrics": [],
                "optional_metrics": [],
                "internal_part_keys": [],
                "aggregation": None,
                "preregistered_stop_rules": [],
            },
            "result_schema": {"type": "object", "description": protocol_text},
        },
        "risk_class": normalized["risk_class"],
        "reference_baseline_refs": list(normalized["reference_baseline_refs"]),
        "organization_guidance": guidance_text,
    }


def validate_bundle_escalation(raw_escalation):
    """Validate optional r9 #09 escalation object (`{kind, reason, details}`)."""
    if raw_escalation is None:
        return None
    if (
        not isinstance(raw_escalation, dict)
        or not set(raw_escalation).issubset({"kind", "reason", "details"})
    ):
        raise BundleTargetContractError(
            "bundle_close_escalation_invalid",
            code="bundle_close_escalation_invalid",
            detail_path="escalation",
            diagnostic="escalation must be null or an object with keys kind, reason, details.",
        )
    kind = raw_escalation.get("kind")
    reason = raw_escalation.get("reason")
    details = raw_escalation.get("details", "")
    if (
        not isinstance(kind, str)
        or not kind.strip()
        or not isinstance(reason, str)
        or not reason.strip()
        or not isinstance(details, str)
    ):
        raise BundleTargetContractError(
            "bundle_close_escalation_invalid",
            code="bundle_close_escalation_invalid",
            detail_path="escalation",
            diagnostic="escalation requires non-empty string kind and reason, and string details.",
        )
    return {
        "kind": kind.strip(),
        "reason": reason.strip(),
        "details": details,
    }


def assemble_target_batch_strategy_update(
    action,
    strategy_update,
    rationale,
    plan_document,
    *,
    revision=None,
    replan_basis=None,
    brief_reports=None,
    escalation=None,
):
    """Assemble wire `target-batch` strategy_update, deterministically mapping `close_bundle` / `complete_bundle`."""
    if action in {"complete_bundle", "close_bundle"}:
        is_close_bundle = action == "close_bundle"
        max_len = 4000 if is_close_bundle else 1000
        if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > max_len:
            if is_close_bundle:
                raise BundleTargetContractError(
                    "bundle_close_bundle_notes_invalid",
                    code="bundle_close_bundle_notes_invalid",
                    detail_path="notes",
                    diagnostic="action='close_bundle' requires non-empty notes (1..4000 chars).",
                )
            raise BundleTargetContractError(
                "bundle_complete_bundle_rationale_invalid",
                code="bundle_complete_bundle_rationale_invalid",
                detail_path="rationale",
                diagnostic="action='complete_bundle' requires a non-empty rationale (1..1000 chars).",
            )
        if replan_basis is not None:
            raise BundleTargetContractError(
                "bundle_complete_bundle_replan_basis_not_null",
                code="bundle_complete_bundle_replan_basis_not_null",
                detail_path="replan_basis",
                diagnostic=f"action='{action}' requires replan_basis to be null.",
            )
        if strategy_update is not None and not isinstance(strategy_update, dict):
            raise BundleTargetContractError(
                "formal_strategy_update_invalid",
                code="formal_strategy_update_invalid",
                detail_path="strategy_update",
                diagnostic=f"strategy_update must be null or an object when action='{action}'.",
            )
        raw_candidates = [] if strategy_update is None else strategy_update.get("candidates", [])
        if raw_candidates:
            raise BundleTargetContractError(
                "bundle_complete_bundle_candidates_not_empty",
                code="bundle_complete_bundle_candidates_not_empty",
                detail_path="strategy_update.candidates",
                diagnostic=(
                    f"action='{action}' closes the bundle and cannot propose new targets; "
                    "use action='propose_targets' to add targets or leave strategy_update null."
                ),
            )
        raw_notes = None if strategy_update is None else strategy_update.get("notes")
        closing_notes = (
            raw_notes.strip()
            if isinstance(raw_notes, str) and raw_notes.strip()
            else (rationale.strip() if isinstance(rationale, str) else "")
        )
        raw_labels = [] if strategy_update is None else strategy_update.get("requires_accepted_labels", [])
        if not isinstance(raw_labels, list):
            raise BundleTargetContractError(
                "formal_strategy_update_invalid",
                code="formal_strategy_update_invalid",
                detail_path="strategy_update.requires_accepted_labels",
                diagnostic="requires_accepted_labels must be a list of strings.",
            )
        effective_briefs = (
            brief_reports
            if brief_reports is not None
            else (strategy_update.get("brief_reports") if isinstance(strategy_update, dict) else None)
        )
        raw_escalation = (
            escalation
            if escalation is not None
            else (strategy_update.get("escalation") if isinstance(strategy_update, dict) else None)
        )
        validated_escalation = validate_bundle_escalation(raw_escalation)
        synthesized = {
            "candidates": [],
            "requires_accepted_labels": list(raw_labels),
            "strategy_complete": True,
            "notes": closing_notes,
        }
        if effective_briefs is not None:
            synthesized["brief_reports"] = [dict(item) for item in effective_briefs]
        if validated_escalation is not None:
            synthesized["escalation"] = validated_escalation
        return assemble_strategy_update(synthesized, plan_document, revision=revision)
    if action == "propose_targets":
        return assemble_strategy_update(strategy_update, plan_document, revision=revision)
    return strategy_update


def assemble_bundle_primary(
    output,
    plan_document,
    *,
    formal_plan_ref=None,
    context_pack_ref=None,
    context_pack_hash=None,
):
    result = deepcopy(output)
    if not isinstance(result, dict):
        return result
    if set(result) == {"replan_required"} and isinstance(result["replan_required"], dict):
        return result
    if result.get("action") == "close_bundle":
        from meta_research.bundle_protocol import BundleProtocolError, validate_brief_reports

        plan_brief_keys = [
            str(b["key"])
            for b in (plan_document.get("work_briefs") or ())
            if isinstance(b, dict) and isinstance(b.get("key"), str)
        ]
        raw_briefs = result.get("brief_reports") or []
        try:
            validated_briefs = validate_brief_reports(
                plan_brief_keys=plan_brief_keys,
                brief_reports=raw_briefs,
                executed_brief_keys=set(),
            )
        except BundleProtocolError as error:
            raise BundleTargetContractError(
                str(error),
                code="bundle_close_brief_reports_invalid",
                detail_path="brief_reports",
                diagnostic=str(error),
            ) from error
        result["brief_reports"] = validated_briefs
        result["targets"] = []
        result["notes"] = str(result.get("notes") or "")
        result["escalation"] = validate_bundle_escalation(result.get("escalation"))
        return result
    if result.get("action") == "propose_targets" and isinstance(result.get("targets"), list):
        raw_targets = result["targets"]
        if not raw_targets:
            raise BundleTargetContractError(
                "target_plan_targets_empty",
                code="target_plan_targets_empty",
                detail_path="targets",
                diagnostic="action='propose_targets' requires at least one 8-key target.",
            )
        candidates = [
            assemble_bundle_target_spec_8_to_candidate(item, plan_document)
            for item in raw_targets
        ]
        notes = str(result.get("notes") or "")
        wrapped = {
            "target_plan": {
                "initial_strategy_update": {
                    "notes": notes,
                    "candidates": candidates,
                    "requires_accepted_labels": [],
                    "strategy_complete": False,
                }
            }
        }
        return assemble_bundle_primary(
            wrapped,
            plan_document,
            formal_plan_ref=formal_plan_ref,
            context_pack_ref=context_pack_ref,
            context_pack_hash=context_pack_hash,
        )
    if set(result) == {"target_plan"} and isinstance(result["target_plan"], dict):
        plan = result["target_plan"]
        plan.setdefault("schema_ref", TARGET_PLAN_SCHEMA_REF)
        plan.setdefault("kind", "TargetPlan")
        if formal_plan_ref is not None and "formal_plan_ref" not in plan:
            plan["formal_plan_ref"] = formal_plan_ref
        if context_pack_ref is not None and "context_pack_ref" not in plan:
            plan["context_pack_ref"] = context_pack_ref
        if (
            "source_bindings" not in plan
            and formal_plan_ref is not None
            and context_pack_ref is not None
            and context_pack_hash is not None
        ):
            plan["source_bindings"] = {
                "formal_plan_ref": formal_plan_ref,
                "plan_document_hash": canonical_hash(plan_document),
                "context_pack_ref": context_pack_ref,
                "context_pack_hash": context_pack_hash,
            }
        plan["completion_contract"] = assemble_completion_contract(plan_document)
        plan["initial_strategy_update"] = assemble_strategy_update(
            plan.get("initial_strategy_update"), plan_document, revision=1
        )
        if "notes" not in plan and isinstance(plan["initial_strategy_update"].get("notes"), str):
            plan["notes"] = plan["initial_strategy_update"]["notes"]
    return result
