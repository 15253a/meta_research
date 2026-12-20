"""Research planning keeps uncovered responsibilities distinct from arranged work (r9 Ticket #06)."""
from copy import deepcopy

import pytest

from meta_research.owners.common import canonical_hash
from meta_research.plan_contract import PlanContractError, validate_plan_document
from test_plan_skill_contract import _EVIDENCE_REF, _IDEA_SET, _plan_document


def _validate(document):
    return validate_plan_document(
        document,
        question_ref="question_1",
        idea_set_ref="idea_set_1",
        context_pack_ref="plan_context_1",
        context_pack_hash="6" * 64,
        accepted_idea_set=_IDEA_SET,
        evidence_by_ref={"evidence_1": _EVIDENCE_REF},
        evidence_reference_revision=1,
    )


def test_plan_may_leave_a_documented_gap_without_arranging_a_work_brief():
    document = _plan_document()
    document["work_briefs"] = []
    document["bundle_disposition"] = "no_new_work_required"
    document["obligations"][1]["gap_reason"] = (
        "The cross-device evidence is missing; no usable second device is available "
        "this Cycle. The existing single-device finding remains limited to that device."
    )
    assert _validate(document) == canonical_hash(document)


def test_complete_adoption_retains_large_selected_bindings_without_page_quota():
    document = _plan_document()
    material_bindings = [
        {
            "entity_kind": "asset_version",
            "category": "empirical",
            "canonical_ref": f"asset_version_{number}",
            "quest_ref": "quest_1",
            "reader": {
                "operation_id": "research_memory.content.read",
                "arguments": {"source_ref": f"asset_version_{number}"},
            },
            "metadata": {},
        }
        for number in range(100)
    ]
    document["selected_evidence_bindings"].extend(material_bindings)
    assert _validate(document) == canonical_hash(document)
    assert len(document["selected_evidence_bindings"]) == 101


@pytest.mark.parametrize("references", [[], ["boundary", "boundary"], ["effect"], ["unknown"]])
def test_arranged_brief_references_nonempty_unique_existing_gaps(references):
    document = _plan_document()
    document["work_briefs"][0]["obligation_keys"] = references
    with pytest.raises(PlanContractError, match="plan_gap_brief_closure_invalid"):
        _validate(document)


def test_multiple_briefs_may_advance_the_same_gap():
    document = _plan_document()
    second = deepcopy(document["work_briefs"][0])
    second["key"] = "independent-cross-device-check"
    document["work_briefs"].append(second)
    assert _validate(document) == canonical_hash(document)


def test_partial_arrangement_preserves_the_unarranged_gap_in_the_same_plan():
    document = _plan_document()
    document["obligations"][0] = {
        "key": "effect",
        "statement": "比较两种约束对稀有形态召回的影响。",
        "minimum_support": "至少一项可复查结果和适用边界。",
        "status": "gap",
        "evidence_uses": [],
        "gap_reason": "A comparable effect estimate is unavailable and remains outside this Cycle.",
    }
    document["gap_set"] = ["effect", "boundary"]
    assert _validate(document) == canonical_hash(document)


def test_an_uncited_discovery_entry_is_not_implicitly_adopted():
    document = _plan_document()
    document["selected_evidence_bindings"] = []
    with pytest.raises(PlanContractError, match="plan_evidence_ref_unbound"):
        _validate(document)


def test_duplicate_selected_evidence_binding_is_rejected():
    document = _plan_document()
    document["selected_evidence_bindings"] *= 2
    with pytest.raises(PlanContractError, match="plan_selected_evidence_invalid"):
        _validate(document)
