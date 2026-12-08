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
    briefs = plan_document.get("experiment_briefs")
    if not isinstance(briefs, list):
        raise BundleTargetContractError("completion_contract_invalid")
    normalizations = tuple(
        {
            "experiment_key": brief["experiment_key"],
            "held_fixed_slots": [],
            "required_measurement_unit_keys": [],
        }
        for brief in briefs
        if isinstance(brief, dict) and isinstance(brief.get("experiment_key"), str)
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
    semantics = {brief["experiment_key"]: {key: deepcopy(brief[key]) for key in _SEMANTIC_FIELDS}
                 for brief in plan_document["experiment_briefs"]}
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
