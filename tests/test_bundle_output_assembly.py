from meta_research.bundle_skill import (
    _formal_target_candidate_schema,
    _schema_template_request,
    _target_plan_schema,
)
from copy import deepcopy
import pytest
from meta_research.bundle_output_assembly import assemble_bundle_primary, assemble_strategy_update
from meta_research.bundle_target_contract import BundleTargetContractError
from meta_research.owners.common import canonical_hash
from test_bundle_skill_adapter import _plan_document, _target_plan


def _compact(output):
    result = deepcopy(output)
    if "target_plan" in result:
        plan = result["target_plan"]
        plan.pop("schema_ref", None)
        plan.pop("kind", None)
        plan.pop("formal_plan_ref", None)
        plan.pop("context_pack_ref", None)
        plan.pop("source_bindings", None)
        plan.pop("completion_contract", None)
        update = plan["initial_strategy_update"]
        update.pop("schema_ref", None)
        update.pop("revision", None)
    else:
        update = result.get("strategy_update", {})
        update.pop("schema_ref", None)
        update.pop("revision", None)
    for wrapper in update.get("candidates", []):
        wrapper.pop("schema_ref", None)
        wrapper.pop("semantic_inputs", None)
        wrapper.setdefault("reference_baseline_refs", [])
        wrapper.setdefault("organization_guidance", None)
        cand = wrapper.get("candidate", {})
        cand.pop("measurement_unit_keys", None)
        cand.pop("held_fixed_bindings", None)
        mc = wrapper.get("measurement_contract", {})
        mc.pop("schema_ref", None)
        mc.pop("experiment_keys", None)
        mc.pop("measurement_unit_key", None)
        mc.pop("checkpoint_policy", None)
        mc.pop("result_schema_ref", None)
        pv = mc.get("protocol_version", {})
        pv.pop("schema_ref", None)
    return result


def test_bundle_output_schema_does_not_require_copying_frozen_brief():
    request = _schema_template_request()
    plan_schema = _target_plan_schema(request)
    assert "completion_contract" not in plan_schema["properties"]
    assert "source_bindings" not in plan_schema["properties"]
    candidate = _formal_target_candidate_schema(request)
    assert "semantic_inputs" not in candidate["properties"]
    assert "held_fixed_bindings" not in candidate["properties"]["candidate"]["properties"]
    assert "measurement_unit_keys" not in candidate["properties"]["candidate"]["properties"]
    assert "measurement_contract" in candidate["properties"]


def test_assembly_copies_only_exact_plan_prose_and_keeps_root_choices():
    plan = _plan_document()
    original = {"target_plan": _target_plan(plan, "7" * 64)}
    cand = original["target_plan"]["initial_strategy_update"]["candidates"][0]
    label = cand["candidate"]["local_label"]
    cand["candidate"]["measurement_unit_keys"] = [label]
    cand["candidate"]["held_fixed_bindings"] = []
    cand["measurement_contract"]["measurement_unit_key"] = label
    cand["measurement_contract"]["checkpoint_policy"] = "optional"
    cand["measurement_contract"]["result_schema_ref"] = canonical_hash(
        cand["measurement_contract"]["result_schema"]
    )
    for row in original["target_plan"]["completion_contract"]["experiments"]:
        row["brief"]["held_fixed_slots"] = []
        row["brief"]["required_measurement_unit_keys"] = []
    compact = _compact(original)
    saved = deepcopy(compact)
    result = assemble_bundle_primary(
        compact,
        plan,
        formal_plan_ref=original["target_plan"]["formal_plan_ref"],
        context_pack_ref=original["target_plan"]["context_pack_ref"],
        context_pack_hash="7" * 64,
    )
    assert result["target_plan"]["completion_contract"]["experiments"] == original["target_plan"]["completion_contract"]["experiments"]
    assert result["target_plan"]["initial_strategy_update"]["candidates"] == original["target_plan"]["initial_strategy_update"]["candidates"]
    assert compact == saved


def test_strategy_assembly_cannot_select_unknown_experiment_or_rewrite_semantics():
    plan = _plan_document()
    update = _target_plan(plan, "7" * 64)["initial_strategy_update"]
    compact = _compact({"strategy_update": update})["strategy_update"]
    assembled = assemble_strategy_update(compact, plan, revision=1)
    assert assembled["revision"] == 1
    assert assembled["candidates"][0]["semantic_inputs"]
    compact["candidates"][0]["candidate"]["experiment_keys"] = ["foreign"]
    with pytest.raises(BundleTargetContractError, match="experiment_invalid"):
        assemble_strategy_update(compact, plan)
    update["candidates"][0]["semantic_inputs"][0]["goal"] = "different"
    with pytest.raises(BundleTargetContractError, match="semantic_conflict"):
        assemble_strategy_update(update, plan)


def test_compact_output_runs_through_real_adapter(tmp_path, monkeypatch):
    import test_bundle_skill_adapter as suite
    original_runner = suite._SequenceRunner
    class CompactRunner(original_runner):
        def __init__(self, outputs, **kwargs):
            super().__init__([_compact(output) for output in outputs], **kwargs)
    monkeypatch.setattr(suite, "_SequenceRunner", CompactRunner)
    suite.test_production_adapter_freezes_skill_without_requiring_child_choreography(tmp_path)


def test_owner_accepts_assembled_output_with_full_target_local_contract(tmp_path):
    from test_public_bundle_stage import _DeterministicBundleSkill
    from test_target_root_finalizer import _current_bundle_runtime
    from test_target_launch_admission import _ready_launch
    class AssemblingProvider(_DeterministicBundleSkill):
        def _target_plan(self, request):
            full = super()._target_plan(request)
            assembled = assemble_bundle_primary(
                _compact({"target_plan": full}),
                request.plan_document,
                formal_plan_ref=request.formal_plan_ref,
                context_pack_ref=request.context_pack_ref,
                context_pack_hash=request.context_pack_hash,
            )
            return assembled["target_plan"]
    runtime = _current_bundle_runtime(tmp_path, bundle_skill=AssemblingProvider())
    try:
        graph, target, _, _, launch = _ready_launch(runtime)
        assert graph.receipt is not None
        assert target.spec["semantic_inputs"]
        assert target.spec["measurement_contract"]
        assert launch is not None
    finally:
        runtime.close()
