"""Ticket #10 Reasoning contract tests (6-field ScientificOutcome, flat wire, P0-A2)."""
from __future__ import annotations

import json
import pytest

from meta_research.errors import ContractViolation
from meta_research.reasoning_contract import (
    NEW_QUESTION_PLACEHOLDER,
    REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
    REASONING_STAGE_OUTPUT_SCHEMA_REF,
    SCIENTIFIC_OUTCOME_SCHEMA_REF,
    assemble_reasoning_authoritative_metadata,
    validate_deepfetch_decision_wire,
    validate_reasoning_stage_output,
)


def _frozen_context(
    *,
    quest_ref: str = "quest_abc",
    question_ref: str = "question_src",
    cycle_ref: str = "cycle_1",
    goal_revision_ref: str = "goal_rev_abc123def456",
    active_questions: list[str] | None = None,
) -> dict[str, object]:
    active = sorted(set(active_questions or [question_ref, "question_other"]))
    return {
        "schema_ref": REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
        "cycle_ref": cycle_ref,
        "quest_ref": quest_ref,
        "question_ref": question_ref,
        "goal_revision_ref": goal_revision_ref,
        "quest_goal_revision": {
            "kind": "QuestGoalRevision",
            "quest_ref": quest_ref,
            "goal_revision_ref": goal_revision_ref,
        },
        "graph_binding": {
            "schema_ref": "meta-research/reasoning-graph-context/v1",
            "issuer": "research_graph",
            "quest_ref": quest_ref,
            "question_ref": question_ref,
            "graph_revision_ref": "graph_rev_1",
            "active_question_refs": active,
            "parent_question_bindings": [],
            "prior_current_question_outcomes": [],
            "binding_ref": "gb_1",
            "binding_hash": "a" * 64,
        },
        "causal_context": {
            "target_commit_refs": [],
            "changed_axis_fact_refs": [],
            "held_fixed_fact_refs": [],
            "provenance_refs": [],
        },
        "upstream_stage_commit_refs": ["stage_commit_1"],
    }


def _wire_output(
    *,
    outcome_override: dict[str, object] | None = None,
    new_question: dict[str, object] | None = None,
    transition: dict[str, object] | None = None,
) -> dict[str, object]:
    outcome: dict[str, object] = {
        "essence": "Observed 2% drop in validation loss on baseline.",
        "key_findings": [
            {
                "statement": "Baseline B1 outperformed B0 on held-out set.",
                "evidence_refs": ["target_commit_abc123def456"],
            }
        ],
        "cruxes": [
            {
                "problem": "Unclear whether gain transfers across shifts.",
                "why_critical": "Determines if next cycle should test OOD.",
            }
        ],
        "big_picture": "Primary mechanism looks promising; OOD remains open.",
        "reframing": None,
        "question_impacts": [
            {
                "question_ref": "question_other",
                "statement": "Reduces urgency of alternative regularizer.",
            }
        ],
    }
    if outcome_override:
        outcome.update(outcome_override)
    return {
        "outcome": outcome,
        "new_question": new_question,
        "transition": transition
        or {
            "kind": "next_cycle",
            "cycle_focus": "Test out-of-distribution transfer.",
            "entry_stage": "idea",
            "target_question_ref": None,
            "reuse_idea_set_ref": None,
        },
    }


def _always_valid_evidence(ref: str, path: str) -> dict[str, object]:
    return {"canonical_ref": ref, "entity_kind": "target_commit"}


def test_flat_wire_output_issues_unique_system_outcome_ref_across_cycles() -> None:
    ctx1 = _frozen_context(cycle_ref="cycle_1")
    ctx2 = _frozen_context(cycle_ref="cycle_2")

    out1 = assemble_reasoning_authoritative_metadata(
        _wire_output(),
        frozen_research_context=ctx1,
        stage_run_request_ref="req_1",
        foreground_epoch=1,
    )
    out2 = assemble_reasoning_authoritative_metadata(
        _wire_output(),
        frozen_research_context=ctx2,
        stage_run_request_ref="req_2",
        foreground_epoch=1,
    )

    ref1 = out1["scientific_outcome"]["outcome_ref"]
    ref2 = out2["scientific_outcome"]["outcome_ref"]
    assert ref1.startswith("reasoning_outcome_") and len(ref1) == len("reasoning_outcome_") + 12
    assert ref2.startswith("reasoning_outcome_") and len(ref2) == len("reasoning_outcome_") + 12
    assert ref1 != ref2
    assert out1["schema_ref"] == REASONING_STAGE_OUTPUT_SCHEMA_REF
    assert out1["scientific_outcome"]["schema_ref"] == SCIENTIFIC_OUTCOME_SCHEMA_REF
    assert "disposition" not in out1["scientific_outcome"]
    assert out1["next_cycle_proposal"]["kind"] == "next_cycle"
    assert out1["next_cycle_proposal"]["source_quest_ref"] == "quest_abc"
    assert out1["next_cycle_proposal"]["source_question_ref"] == "question_src"

    validate_reasoning_stage_output(
        out1,
        frozen_evidence_closure=[],
        frozen_research_context=ctx1,
        evidence_ref_resolver=_always_valid_evidence,
    )


def test_rejects_legacy_wrapper_and_model_supplied_outcome_ref() -> None:
    ctx = _frozen_context()

    # provider_output wrapper rejected
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            {"provider_output": _wire_output()},
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"

    # schema_ref rejected on wire
    bad_schema = {**_wire_output(), "schema_ref": "meta-research/reasoning-stage-output/v1"}
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad_schema,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"

    # model-supplied outcome_ref rejected
    bad_ref = _wire_output(outcome_override={"outcome_ref": "reasoning_outcome_model1"})
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad_ref,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"

    # old disposition rejected
    bad_disp = _wire_output(outcome_override={"disposition": "affirmed"})
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad_disp,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"


def test_scientific_outcome_four_objective_rules_collected_in_one_pass() -> None:
    ctx = _frozen_context()
    # 1. key_findings empty & cruxes empty -> rejected
    empty_both = _wire_output(outcome_override={"key_findings": [], "cruxes": []})
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            empty_both,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert any("key_findings" in i.path or "cruxes" in i.path for i in exc.value.issues)

    # 2. cruxes > 5 & finding with empty evidence_refs & bad question_impacts (self + dup)
    many_errors = _wire_output(
        outcome_override={
            "key_findings": [{"statement": "Claim without proof", "evidence_refs": []}],
            "cruxes": [{"problem": f"p{i}", "why_critical": f"w{i}"} for i in range(6)],
            "question_impacts": [
                {"question_ref": "question_src", "statement": "self impact forbidden"},
                {"question_ref": "question_other", "statement": "dup 1"},
                {"question_ref": "question_other", "statement": "dup 2"},
                {"question_ref": "question_foreign", "statement": "not in quest"},
            ],
        }
    )
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            many_errors,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
            quest_question_refs={"question_src", "question_other"},
        )
    paths = {i.path for i in exc.value.issues}
    assert "outcome.key_findings[0].evidence_refs" in paths
    assert "outcome.cruxes" in paths
    assert "outcome.question_impacts[0].question_ref" in paths
    assert "outcome.question_impacts[2].question_ref" in paths
    assert "outcome.question_impacts[3].question_ref" in paths

    # 3. bad evidence ref raises reference.invalid
    def reject_evidence(ref: str, path: str) -> dict[str, object]:
        raise ContractViolation("reference.invalid", path=path, message="not found")

    assembled = assemble_reasoning_authoritative_metadata(
        _wire_output(),
        frozen_research_context=ctx,
        stage_run_request_ref="req_1",
        foreground_epoch=1,
    )
    with pytest.raises(ContractViolation) as exc:
        validate_reasoning_stage_output(
            assembled,
            frozen_evidence_closure=[],
            frozen_research_context=ctx,
            evidence_ref_resolver=reject_evidence,
        )
    assert exc.value.code == "reference.invalid"
    assert exc.value.issues[0].path == "outcome.key_findings[0].evidence_refs[0]"


def test_complete_quest_requires_new_question_null_and_valid_deliverables() -> None:
    ctx = _frozen_context()
    new_q = {
        "question": {
            "title": "Follow-up",
            "objective": "Check transfer",
            "completion_criteria": "Run OOD eval",
            "background": "",
            "scope_and_constraints": "",
        },
        "why_separate": "Independent evaluation axis",
        "acquisition_mode": "direct",
    }
    bad = _wire_output(
        new_question=new_q,
        transition={
            "kind": "complete_quest",
            "rationale": "Goal met.",
            "deliverables": [],
        },
    )
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"

    ok = _wire_output(
        transition={
            "kind": "complete_quest",
            "rationale": "All criteria met.",
            "deliverables": [
                {"version_ref": "asset_ver_1", "path": "report/final.md", "title": "Final report"}
            ],
        }
    )
    assembled = assemble_reasoning_authoritative_metadata(
        ok,
        frozen_research_context=ctx,
        stage_run_request_ref="req_1",
        foreground_epoch=1,
        completion_milestone_basis_refs=("stage_commit_1",),
    )
    assert assembled["candidate_completion"]["kind"] == "complete_quest"
    assert assembled["candidate_completion"]["deliverables"] == [
        {"version_ref": "asset_ver_1", "path": "report/final.md", "title": "Final report"}
    ]
    validate_reasoning_stage_output(
        assembled,
        frozen_evidence_closure=[],
        frozen_research_context=ctx,
        expected_completion_milestone_basis_refs=("stage_commit_1",),
        evidence_ref_resolver=_always_valid_evidence,
    )


def test_next_cycle_same_question_omits_reuse_idea_set_ref_and_new_question_rules() -> None:
    ctx = _frozen_context()
    # Same question + bound current cycle IdeaSet -> omitting reuse_idea_set_ref fills it!
    omitted = _wire_output(
        transition={
            "kind": "next_cycle",
            "cycle_focus": "Refine plan with same IdeaSet.",
            "entry_stage": "plan",
            "target_question_ref": None,
            "reuse_idea_set_ref": None,
        }
    )
    assembled = assemble_reasoning_authoritative_metadata(
        omitted,
        frozen_research_context=ctx,
        stage_run_request_ref="req_1",
        foreground_epoch=1,
        current_cycle_idea_set_ref="idea_outcome_abc123def456",
    )
    assert assembled["next_cycle_proposal"]["typed_skip_basis_refs_by_stage"] == {
        "idea": ["idea_outcome_abc123def456"]
    }

    # $new_question + entry_stage='reasoning' forbidden
    new_q = {
        "question": {
            "title": "Transfer study",
            "objective": "Verify OOD shift",
            "completion_criteria": "Measure OOD",
            "background": "",
            "scope_and_constraints": "",
        },
        "why_separate": "Separate benchmark",
        "acquisition_mode": "direct",
    }
    bad_entry = _wire_output(
        new_question=new_q,
        transition={
            "kind": "next_cycle",
            "cycle_focus": "Skip to reasoning",
            "entry_stage": "reasoning",
            "target_question_ref": NEW_QUESTION_PLACEHOLDER,
            "reuse_idea_set_ref": None,
        },
    )
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad_entry,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
        )
    assert exc.value.code == "input.invalid"

    # $new_question + entry_stage='plan' with omitted reuse_idea_set_ref forbidden even if current cycle has one
    bad_s1 = _wire_output(
        new_question=new_q,
        transition={
            "kind": "next_cycle",
            "cycle_focus": "Plan on new question",
            "entry_stage": "plan",
            "target_question_ref": NEW_QUESTION_PLACEHOLDER,
            "reuse_idea_set_ref": None,
        },
    )
    with pytest.raises(ContractViolation) as exc:
        assemble_reasoning_authoritative_metadata(
            bad_s1,
            frozen_research_context=ctx,
            stage_run_request_ref="req_1",
            foreground_epoch=1,
            current_cycle_idea_set_ref="idea_outcome_abc123def456",
        )
    assert exc.value.code == "input.invalid"


def test_deepfetch_decision_wire_three_actions_and_decline_forbids_new_question() -> None:
    # retry allowed only when no snapshot and failed/cancelled
    validate_deepfetch_decision_wire(
        {"action": "retry", "revised_question": None, "transition": None},
        has_snapshot=False,
        status="failed",
    )
    with pytest.raises(ContractViolation):
        validate_deepfetch_decision_wire(
            {"action": "retry", "revised_question": None, "transition": None},
            has_snapshot=True,
            status="succeeded",
        )
    # decline forbids targeting $new_question
    with pytest.raises(ContractViolation):
        validate_deepfetch_decision_wire(
            {
                "action": "decline",
                "revised_question": None,
                "transition": {
                    "kind": "next_cycle",
                    "cycle_focus": "Bad target",
                    "entry_stage": "idea",
                    "target_question_ref": NEW_QUESTION_PLACEHOLDER,
                    "reuse_idea_set_ref": None,
                },
            },
            has_snapshot=True,
            status="succeeded",
        )
    # create requires snapshot and next_cycle
    validate_deepfetch_decision_wire(
        {
            "action": "create",
            "revised_question": None,
            "transition": {
                "kind": "next_cycle",
                "cycle_focus": "Explore new question",
                "entry_stage": "idea",
                "target_question_ref": NEW_QUESTION_PLACEHOLDER,
                "reuse_idea_set_ref": None,
            },
        },
        has_snapshot=True,
        status="succeeded",
    )


def test_gate_c_reasoning_example_passes_wire_schema_and_validator() -> None:
    import re
    from pathlib import Path
    from jsonschema import Draft202012Validator
    from meta_research import idea_skill, reasoning_skill
    from meta_research.reasoning_contract import validate_reasoning_stage_output

    contract_md = (
        Path(__file__).resolve().parents[1]
        / "src/meta_research/skills/reasoning_stage/references/contract.md"
    ).read_text(encoding="utf-8")
    match = re.search(
        r"<!--\s*gate-c:\s*reasoning\s*-->\s*```json\s*(\{.*?\})\s*```",
        contract_md,
        flags=re.DOTALL,
    )
    assert match is not None, "Missing <!-- gate-c: reasoning --> JSON block"
    reasoning_raw = json.loads(match.group(1))
    reasoning_req = reasoning_skill._schema_template_request()
    raw_schema = reasoning_skill._reasoning_primary_output_schema(reasoning_req)
    compiled = reasoning_skill._compile_codex_output_schema(raw_schema)
    Draft202012Validator(compiled).validate(reasoning_raw)
    unwrapped = idea_skill._unwrap_codex_root_output(reasoning_raw, raw_schema)
    decoded = idea_skill._decode_codex_provider_output(unwrapped, raw_schema)
    assembled = reasoning_skill._assemble_reasoning_output(reasoning_req, decoded)
    validate_reasoning_stage_output(
        assembled,
        frozen_evidence_closure=list(reasoning_req.frozen_evidence_closure),
        frozen_research_context=reasoning_req.context_pack["research_context"],
        evidence_ref_resolver=_always_valid_evidence,
    )


def test_question_impacts_allows_valid_13th_question_beyond_active_preview() -> None:
    """Regression for F1: active_question_refs is a LIMIT-12 preview, not a whitelist."""
    preview_12 = [f"question_p{i:02d}" for i in range(1, 12)] + ["question_src"]
    ctx = _frozen_context(active_questions=preview_12)
    wire = _wire_output(
        outcome_override={
            "question_impacts": [
                {
                    "question_ref": "question_13_from_pagination",
                    "statement": "Valid same-Quest question discovered via pagination.",
                }
            ]
        }
    )
    assembled = assemble_reasoning_authoritative_metadata(
        wire,
        frozen_research_context=ctx,
        stage_run_request_ref="req_13",
        foreground_epoch=1,
    )
    validate_reasoning_stage_output(
        assembled,
        frozen_evidence_closure=["target_commit_abc123def456"],
        frozen_research_context=ctx,
        evidence_ref_resolver=_always_valid_evidence,
    )
    assert assembled["scientific_outcome"]["question_impacts"] == [
        {
            "question_ref": "question_13_from_pagination",
            "statement": "Valid same-Quest question discovered via pagination.",
        }
    ]
