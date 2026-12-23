from __future__ import annotations

from copy import deepcopy

import pytest

from meta_research.reasoning_contract import (
    ReasoningContractError,
    validate_reasoning_transition,
)
from test_reasoning_contract import _next_cycle_proposal, _scientific_outcome


def _routed_next_cycle(entry_stage: str) -> dict[str, object]:
    proposal = deepcopy(_next_cycle_proposal())
    order = ("idea", "plan", "bundle", "reasoning")
    proposal["entry_stage"] = entry_stage
    proposal["typed_skip_basis_refs_by_stage"] = {
        stage: [str(proposal["source_scientific_outcome_ref"])]
        for stage in order[: order.index(entry_stage)]
    }
    return proposal


@pytest.mark.parametrize("entry_stage", ("idea", "plan", "reasoning"))
def test_next_cycle_v1_closes_exact_typed_successor_route(
    entry_stage: str,
) -> None:
    outcome = _scientific_outcome()
    proposal = _routed_next_cycle(entry_stage)

    transition_hash = validate_reasoning_transition(
        outcome,
        next_cycle=proposal,
        candidate_completion=None,
    )

    assert transition_hash


def test_next_cycle_rejects_bundle_entry_stage() -> None:
    outcome = _scientific_outcome()
    proposal = _routed_next_cycle("bundle")

    with pytest.raises(ReasoningContractError, match="next_cycle_proposal_invalid"):
        validate_reasoning_transition(
            outcome,
            next_cycle=proposal,
            candidate_completion=None,
        )


def test_next_cycle_assembly_expands_plan_reuse_idea_set_ref() -> None:
    from meta_research.reasoning_contract import (
        assemble_reasoning_authoritative_metadata,
    )
    from test_reasoning_contract import _research_context

    context = _research_context()
    context["schema_ref"] = "meta-research/reasoning-research-context/v3"
    wire = {
        "outcome": {
            "essence": "Bounded evidence supports reusing the accepted IdeaSet.",
            "key_findings": [
                {"statement": "Supported by literature.", "evidence_refs": ["literature-record:1"]}
            ],
            "cruxes": [{"problem": "Unverified transfer", "why_critical": "Guides next plan."}],
            "big_picture": "Continue with a tighter plan.",
            "reframing": None,
            "question_impacts": [],
        },
        "new_question": None,
        "transition": {
            "kind": "next_cycle",
            "cycle_focus": "Reuse accepted IdeaSet in next plan.",
            "entry_stage": "plan",
            "target_question_ref": None,
            "reuse_idea_set_ref": "idea_outcome_48e40766007b43a381dacbaf1d906a92",
        },
    }
    assembled = assemble_reasoning_authoritative_metadata(
        wire,
        frozen_research_context=context,
        stage_run_request_ref="stage-run-request:reasoning:1",
    )
    assert assembled["next_cycle_proposal"]["typed_skip_basis_refs_by_stage"] == {
        "idea": ["idea_outcome_48e40766007b43a381dacbaf1d906a92"]
    }
    assert validate_reasoning_transition(
        assembled["scientific_outcome"],
        next_cycle=assembled["next_cycle_proposal"],
        candidate_completion=None,
        enforce_typed_skip_prefixes=True,
    )


def test_next_cycle_rejects_missing_or_partial_typed_route() -> None:
    outcome = _scientific_outcome()
    missing = _next_cycle_proposal()
    del missing["entry_stage"]
    del missing["typed_skip_basis_refs_by_stage"]
    with pytest.raises(ReasoningContractError, match="next_cycle_proposal_invalid"):
        validate_reasoning_transition(
            outcome,
            next_cycle=missing,
            candidate_completion=None,
        )

    partial = _routed_next_cycle("reasoning")
    del partial["typed_skip_basis_refs_by_stage"]["plan"]
    with pytest.raises(
        ReasoningContractError,
        match="next_cycle_proposal_skip_basis_invalid",
    ):
        validate_reasoning_transition(
            outcome,
            next_cycle=partial,
            candidate_completion=None,
        )


def test_next_cycle_domain_validator_rejects_duplicate_skip_basis_after_decode() -> None:
    outcome = _scientific_outcome()
    proposal = _routed_next_cycle("plan")
    basis_ref = proposal["source_scientific_outcome_ref"]
    proposal["typed_skip_basis_refs_by_stage"]["idea"] = [
        basis_ref,
        basis_ref,
    ]

    with pytest.raises(
        ReasoningContractError,
        match="next_cycle_proposal_skip_basis_invalid",
    ):
        validate_reasoning_transition(
            outcome,
            next_cycle=proposal,
            candidate_completion=None,
        )


def test_next_cycle_rejects_stage_commit_and_allows_cross_question_typed_refs() -> None:
    outcome = _scientific_outcome()
    proposal = _routed_next_cycle("plan")
    proposal["typed_skip_basis_refs_by_stage"]["idea"] = [
        "stage_commit_7cc9912b75374e7f9d24b788e0a1a24e"
    ]

    with pytest.raises(
        ReasoningContractError,
        match="next_cycle_proposal_skip_basis_invalid",
    ):
        validate_reasoning_transition(
            outcome,
            next_cycle=proposal,
            candidate_completion=None,
            enforce_typed_skip_prefixes=True,
        )

    cross_question = deepcopy(proposal)
    cross_question["target_question_ref"] = "question:other"
    cross_question["target_question_anchor_ref"] = "question:other"
    cross_question["typed_skip_basis_refs_by_stage"]["idea"] = [
        "idea_outcome_other_question_prior_cycle"
    ]
    assert validate_reasoning_transition(
        outcome,
        next_cycle=cross_question,
        candidate_completion=None,
        enforce_typed_skip_prefixes=True,
    )
