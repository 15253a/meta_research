"""Accepted Plans retain unscheduled research gaps at downstream seams."""
from meta_research.bundle_contract import validate_bundle_context_pack
from meta_research.bundle_target_contract import build_normalized_completion_contract
from meta_research.owners.common import canonical_hash
from meta_research.reasoning_contract import plan_evidence_reuse_leaves
from test_bundle_target_contract import _normalizations, _plan


def test_bundle_normalizes_only_the_briefs_actually_scheduled_by_plan():
    plan = _plan()
    plan["gap_set"].append("gap-for-later")
    # The remaining responsibility stays in Plan; Bundle must not manufacture
    # a cell or Target for an unscheduled obligation.
    plan["obligations"].append({
        "key": "gap-for-later",
        "statement": "Deferred branch.",
        "minimum_support": "Future evidence.",
        "status": "gap",
        "evidence_uses": [],
        "gap_reason": "The current material does not resolve this branch; defer it until data arrives.",
    })
    contract = build_normalized_completion_contract(plan, _normalizations())
    assert [item.semantic_inputs.experiment_key for item in contract.experiments] == ["experiment-a"]
    assert contract.experiments[0].brief.required_measurement_unit_keys == ("cell-a", "cell-b")


def test_empty_briefs_retain_gaps_in_the_exact_accepted_plan_binding():
    plan = _plan()
    plan["work_briefs"] = []
    plan["bundle_disposition"] = "no_new_work_required"
    question_binding = {"question_ref": plan["question_ref"]}
    formal_binding = {
        "plan_document": plan,
        "plan_document_hash": canonical_hash(plan),
        "answer_contract_hash": None,
    }
    context = {
        "schema_ref": "meta-research/bundle-context-pack/v1",
        "cycle_ref": "cycle-1",
        "cycle_position": {"cycle_ref": "cycle-1", "round": 1,
                           "cycle_focus": "Resolve the available branch",
                           "focus_source": {"request_ref": "start-1"}},
        "accepted_question_binding": question_binding,
        "accepted_formal_plan_binding": formal_binding,
    }
    accepted = validate_bundle_context_pack(
        context,
        cycle_ref="cycle-1",
        accepted_question_binding=question_binding,
        accepted_formal_plan_binding=formal_binding,
    )
    assert accepted["gap_set"] == ["gap-a"]
    assert accepted["work_briefs"] == []


def test_bundle_preserves_brief_only_reuse_materials_in_plan_identity():
    plan = _plan()
    materials = [f"asset_version_{index}" for index in range(33)]
    plan["selected_evidence_bindings"] = [
        {
            "entity_kind": "asset_version",
            "category": "empirical",
            "canonical_ref": ref,
            "quest_ref": "quest-1",
            "reader": {"operation_id": "research_memory.content.read", "arguments": {"source_ref": ref}},
            "metadata": {},
        }
        for ref in materials
    ]
    contract = build_normalized_completion_contract(plan, _normalizations())
    assert contract.plan_document_hash == canonical_hash(plan)
    assert len(plan["selected_evidence_bindings"]) == 33


def test_reasoning_consumes_generic_evidence_from_the_complete_adopted_binding():
    source = {
        "kind": "human_response",
        "ref": "human_input_1",
        "source_subject_ref": "human_input_1",
        "reader": {
            "operation_id": "human_interaction.read",
            "arguments": {"entry_kind": "responses", "request_ref": "human_request_1", "response_ref": "human_input_1"},
        },
        "metadata": {},
    }
    selected = {"entity_kind": "human_response", "category": "human_and_material",
                "canonical_ref": "human_input_1", "quest_ref": "quest_1",
                "reader": {"operation_id": "human_interaction.read",
                           "arguments": {"entry_kind": "responses", "request_ref": "human_request_1", "response_ref": "human_input_1"}},
                "metadata": {}}
    use = {"evidence_ref": "human_input_1", "obligation_key": "human-observation"}
    leaf = {
        "schema_ref": "meta-research/evidence-reuse-leaf/v1", "kind": "EvidenceReuseLeaf",
        "role": "human_response", "evidence_ref": "human_input_1", "evidence_item_ref": "human_input_1",
        "source_role_ref": None, "source_variant_run_ref": None, "source_evaluation_attempt_ref": None,
        "source_subject_kind": "human_response", "source_subject_ref": "human_input_1", "target_commit_ref": None,
        "asset_version_ref": None, "evidence_catalog_entry_hash": canonical_hash(selected),
        "evidence_use_hashes": [canonical_hash(use)], "evidence_asset_receipt": None,
        "evidence_role_receipt": None, "formal_measurement_acceptance_receipt": None,
        "target_commit_acceptance_receipt": None, "source_binding": source,
    }
    context = {"plan_evidence_input": {
        "kind": "accepted", "formal_plan_binding": {"plan_document": {
            "selected_evidence_bindings": [selected],
        }}, "evidence_reuse_set": [use], "evidence_reuse_closure": [leaf],
    }}
    assert plan_evidence_reuse_leaves(context) == [source]
