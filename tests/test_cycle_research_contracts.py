"""Research scope and missing knowledge must not be distorted by bookkeeping."""
from copy import deepcopy

import pytest

from meta_research.owners.common import canonical_hash
from meta_research.plan_contract import PlanContractError, selected_plan_evidence_catalog, validate_plan_document
from meta_research.reasoning_contract import validate_scientific_outcome, ReasoningContractError
from test_plan_skill_contract import _plan_document, _EVIDENCE_REF, _IDEA_SET, _selected_binding
from test_reasoning_contract import _scientific_outcome, _research_context, _literature_closure


def _validate_plan(document, catalog, revision):
    return validate_plan_document(document, question_ref="question_1", idea_set_ref="idea_set_1",
        context_pack_ref="plan_context_1", context_pack_hash="6" * 64,
        accepted_idea_set=_IDEA_SET, evidence_by_ref={row["evidence_ref"]: row for row in catalog},
        evidence_reference_revision=revision)


def test_later_page_selected_binding_does_not_expand_frozen_input():
    document = _plan_document()
    selected = _selected_binding(_EVIDENCE_REF)
    document["selected_evidence_bindings"] = [selected]
    frozen = []
    assert _validate_plan(document, frozen, 0) == canonical_hash(document)
    assert frozen == []
    assert selected_plan_evidence_catalog(document, frozen) == [selected]


@pytest.mark.parametrize("mutation", ["duplicate", "unknown_kind", "bad_reader", "hex64"])
def test_selected_bindings_reject_ambiguous_identity(mutation):
    document = _plan_document()
    selected = _selected_binding(_EVIDENCE_REF)
    document["selected_evidence_bindings"] = [selected]
    if mutation == "duplicate":
        document["selected_evidence_bindings"].append(deepcopy(selected))
    elif mutation == "unknown_kind":
        selected["entity_kind"] = "unknown_evidence_kind"
    elif mutation == "bad_reader":
        selected["reader"] = {"operation_id": "research_graph.target_formal_results.read"}
    else:
        selected["metadata"] = {"digest": "9" * 64}
    with pytest.raises(PlanContractError):
        selected_plan_evidence_catalog(document, [_EVIDENCE_REF])


def test_adopted_material_used_only_by_a_brief_is_preserved():
    document = _plan_document()
    selected = deepcopy(document["selected_evidence_bindings"])
    document["obligations"][0] = {
        "key": "effect",
        "statement": document["obligations"][0]["statement"],
        "minimum_support": document["obligations"][0]["minimum_support"],
        "status": "gap",
        "evidence_uses": [
            {
                "evidence_ref": selected[0]["canonical_ref"],
                "claim": "Describes the method boundary without a comparable effect estimate.",
            }
        ],
        "gap_reason": "The material describes a method, but no comparable effect estimate exists. "
                      "This Cycle arranges the boundary check; the effect estimate remains open.",
    }
    document["gap_set"] = ["effect", "boundary"]

    assert _validate_plan(document, [_EVIDENCE_REF], 1) == canonical_hash(document)
    assert selected_plan_evidence_catalog(document, [_EVIDENCE_REF]) == selected
    assert document["selected_evidence_bindings"] == selected


def test_more_than_old_page_quota_preserves_the_complete_adopted_set():
    document = _plan_document()
    selected = deepcopy(document["selected_evidence_bindings"])
    for number in range(2, 34):
        binding = deepcopy(selected[0])
        binding["canonical_ref"] = f"target_commit_{number}"
        binding["reader"] = {
            "operation_id": "research_graph.target_formal_results.read",
            "arguments": {"target_ref": f"target_{number}"},
        }
        selected.append(binding)
    document["selected_evidence_bindings"] = deepcopy(selected)
    document["obligations"][0]["evidence_uses"] = [
        {"evidence_ref": entry["canonical_ref"], "claim": f"Bound evidence {index}."}
        for index, entry in enumerate(selected, start=1)
    ]

    assert _validate_plan(document, [_EVIDENCE_REF], 1) == canonical_hash(document)
    assert len(selected) == 33
    assert selected_plan_evidence_catalog(document, [_EVIDENCE_REF]) == selected
    assert document["selected_evidence_bindings"] == selected


def test_plan_only_records_relevant_idea_obligation_relationships():
    document = _plan_document()
    document["work_briefs"][0]["idea_refs"] = ["topology"]
    assert _validate_plan(document, [_EVIDENCE_REF], 1) == canonical_hash(document)
    document["work_briefs"][0]["idea_refs"] = []
    assert _validate_plan(document, [_EVIDENCE_REF], 1) == canonical_hash(document)
    document["work_briefs"][0]["idea_refs"] = ["unknown_idea"]
    with pytest.raises(PlanContractError, match="plan_work_brief_invalid"):
        _validate_plan(document, [_EVIDENCE_REF], 1)


@pytest.mark.parametrize("with_findings", [True, False])
def test_outcome_can_honestly_retain_missing_evidence_and_uncertainty(with_findings):
    outcome = _scientific_outcome()
    if not with_findings:
        outcome["key_findings"] = []
    outcome["cruxes"] = [
        {
            "problem": "External replication remains unavailable.",
            "why_critical": "The available cohort does not settle external validity.",
        }
    ]
    assert validate_scientific_outcome(outcome, frozen_evidence_closure=_literature_closure(),
        frozen_research_context=_research_context()) == canonical_hash(outcome)


def test_uncertain_claim_can_state_missing_evidence_without_external_material():
    outcome = _scientific_outcome()
    outcome["key_findings"] = []
    outcome["cruxes"] = [
        {
            "problem": "No experiment has run yet.",
            "why_critical": "Cannot affirm or deny before baseline evidence exists.",
        }
    ]
    assert validate_scientific_outcome(outcome, frozen_evidence_closure=[], frozen_research_context=_research_context()) == canonical_hash(outcome)


def test_history_preview_is_not_a_false_exhaustive_active_question_set():
    context = _research_context()
    graph = context["graph_binding"]
    graph["schema_ref"] = "meta-research/reasoning-graph-context/v2"
    graph["active_question_refs"] = ["question:1"]
    graph["history_page"] = {
        "schema_ref": "meta-research/research-history-page/v1", "limit": 12, "summary_only": True,
        "active_total": 1000, "active_shown": 1, "active_next_offset": 1,
        "prior_total": 1000, "prior_shown": 1, "prior_next_offset": 1,
        "parent_shown": 1, "parent_has_more": False, "parent_next_question_ref": None,
    }
    outcome = _scientific_outcome()
    assert validate_scientific_outcome(outcome, frozen_evidence_closure=_literature_closure(),
        frozen_research_context=context) == canonical_hash(outcome)
    graph["history_page"]["prior_shown"] = 1000
    with pytest.raises(ReasoningContractError):
        validate_scientific_outcome(outcome, frozen_evidence_closure=_literature_closure(), frozen_research_context=context)
