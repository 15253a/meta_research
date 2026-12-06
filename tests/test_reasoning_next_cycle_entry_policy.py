"""New cycles re-plan implementation; accepted historical routes stay readable."""
from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from meta_research.owners.agent_runtime import SQLiteAgentRuntime
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.reasoning_contract import (
    ReasoningContractError,
    assemble_reasoning_authoritative_metadata,
    validate_reasoning_stage_output,
)
from meta_research.reasoning_skill import (
    ReasoningSkillDraft,
    RecoverableReasoningSkillCandidateError,
    _next_cycle_proposal_schema,
    _reasoning_autonomous_checkpoint_schema,
    _typed_skip_basis_candidates,
    validate_reasoning_skill_draft,
)
from test_reasoning_skill_adapter import _request, _stage_output


def _output(entry_stage):
    output = deepcopy(_stage_output())
    proposal = output["next_cycle_proposal"]
    proposal["entry_stage"] = entry_stage
    order = ("idea", "plan", "bundle", "reasoning")
    typed_refs = {
        "idea": "idea_outcome_48e40766007b43a381dacbaf1d906a92",
        "plan": "formal_plan_48e40766007b43a381dacbaf1d906a92",
        "bundle": proposal["source_scientific_outcome_ref"],
        "reasoning": proposal["source_scientific_outcome_ref"],
    }
    proposal["typed_skip_basis_refs_by_stage"] = {
        stage: [typed_refs[stage]]
        for stage in order[:order.index(entry_stage)]
    }
    return output


def _wire_proposal(entry_stage):
    proposal = {
        "cycle_focus": "Reassess the next research direction using the accepted evidence",
        "target_question_ref": "question:1",
        "entry_stage": entry_stage,
        "research_time_basis": {
            "decision": "continue",
            "decision_rationale": "The remaining budget supports the next bounded comparison.",
        },
    }
    if entry_stage == "plan":
        proposal["reuse_idea_set_ref"] = "idea_outcome_48e40766007b43a381dacbaf1d906a92"
    return proposal


@pytest.mark.parametrize("entry_stage", ["idea", "plan", "reasoning"])
def test_new_successor_schema_and_skill_allow_research_entries(entry_stage):
    request = _request()
    output = _output(entry_stage)
    Draft202012Validator(_next_cycle_proposal_schema(request)).validate(
        _wire_proposal(entry_stage)
    )
    assert validate_reasoning_skill_draft(request, ReasoningSkillDraft(
        draft=output, primary_session_ref="native:reasoning", adapter_kind="test"
    ))


def test_new_successor_schema_forbids_direct_bundle():
    validator = Draft202012Validator(_next_cycle_proposal_schema(_request()))
    assert not validator.is_valid(_wire_proposal("bundle"))
    assert not validator.is_valid(_output("bundle")["next_cycle_proposal"])


def test_autonomous_scope_schema_has_only_allowed_research_entries():
    variants = _reasoning_autonomous_checkpoint_schema(_request())[
        "properties"]["autonomous_scope"]["anyOf"]
    assert {item["properties"]["mode"]["const"] for item in variants} == {
        "new", "decompose"
    }
    for item in variants:
        assert item["properties"]["entry_stage"]["enum"] == [
            "idea", "plan", "reasoning"
        ]


def test_skill_rejects_direct_bundle_as_recoverable_candidate():
    with pytest.raises(RecoverableReasoningSkillCandidateError,
                       match="reasoning_next_cycle_entry_stage_forbidden"):
        validate_reasoning_skill_draft(_request(), ReasoningSkillDraft(
            draft=_output("bundle"), primary_session_ref="native:reasoning",
            adapter_kind="test"
        ))


def test_successor_schema_enforces_typed_prefixes_without_blocking_cross_question_refs():
    request = _request()
    request.context_pack["accepted_idea_set_binding"] = {
        "outcome_ref": "idea_outcome_48e40766007b43a381dacbaf1d906a92"
    }
    schema = _next_cycle_proposal_schema(request)
    validator = Draft202012Validator(schema)
    valid = _wire_proposal("plan")
    assert validator.is_valid(valid)
    cross_question = deepcopy(valid)
    cross_question["target_question_ref"] = "question:other"
    cross_question["reuse_idea_set_ref"] = (
        "idea_outcome_other_question_prior_cycle"
    )
    assert validator.is_valid(cross_question)
    invalid_commit = deepcopy(valid)
    invalid_commit["reuse_idea_set_ref"] = (
        "stage_commit_7cc9912b75374e7f9d24b788e0a1a24e"
    )
    assert not validator.is_valid(invalid_commit)
    invalid_outcome = deepcopy(valid)
    invalid_outcome["reuse_idea_set_ref"] = str(
        _output("plan")["next_cycle_proposal"]["source_scientific_outcome_ref"]
    )
    assert not validator.is_valid(invalid_outcome)


def test_successor_skill_rejects_stage_commit_without_candidates():
    request = _request()
    output = _output("plan")
    output["next_cycle_proposal"]["typed_skip_basis_refs_by_stage"]["idea"] = [
        "stage_commit_7cc9912b75374e7f9d24b788e0a1a24e"
    ]
    with pytest.raises(
        RecoverableReasoningSkillCandidateError,
        match="next_cycle_proposal_skip_basis_invalid",
    ):
        validate_reasoning_skill_draft(
            request,
            ReasoningSkillDraft(
                draft=output,
                primary_session_ref="native:reasoning",
                adapter_kind="test",
            ),
        )


def test_malformed_typed_skip_map_does_not_hide_binding_fallback():
    request = _request()
    idea_outcome_ref = "idea_outcome_48e40766007b43a381dacbaf1d906a92"
    request.context_pack["accepted_idea_set_binding"] = {
        "outcome_ref": idea_outcome_ref
    }
    request.context_pack["typed_skip_basis_refs_by_stage"] = {
        "idea": ["stage_commit_7cc9912b75374e7f9d24b788e0a1a24e"]
    }
    assert _typed_skip_basis_candidates(request) == {"idea": (idea_outcome_ref,)}


def test_autonomous_checkpoint_skip_basis_matches_ae_source_outcome_contract():
    request = _request()
    idea_outcome_ref = "idea_outcome_48e40766007b43a381dacbaf1d906a92"
    request.context_pack["accepted_idea_set_binding"] = {
        "outcome_ref": idea_outcome_ref
    }
    request = replace(
        request,
        context_pack_hash=canonical_hash(request.context_pack),
    )
    variants = _reasoning_autonomous_checkpoint_schema(request)[
        "properties"
    ]["autonomous_scope"]["anyOf"]
    new_variant = next(
        item for item in variants if item["properties"]["mode"]["const"] == "new"
    )
    assert "typed_skip_basis_refs_by_stage" not in new_variant["properties"]
    assert new_variant["properties"]["entry_stage"]["enum"] == [
        "idea", "plan", "reasoning"
    ]

    from test_public_reasoning_autonomous_checkpoint import _checkpoint

    checkpoint = _checkpoint(
        type(
            "Request",
            (),
            {
                "request_ref": request.stage_request_ref,
                "context_pack": request.context_pack,
                "cycle_ref": request.cycle_ref,
                "epoch": request.foreground_epoch,
                "accepted_question": type(
                    "Question", (), {
                        "question_ref": request.question_ref,
                        "quest_ref": request.quest_ref,
                    }
                )(),
            },
        )(),
        question_title="A literature-informed follow-up",
    )
    outcome_ref = str(checkpoint["scientific_outcome"]["outcome_ref"])
    checkpoint["autonomous_scope"]["entry_stage"] = "plan"
    checkpoint["autonomous_scope"]["typed_skip_basis_refs_by_stage"] = {
        "idea": [outcome_ref]
    }
    provider_outcome = checkpoint["scientific_outcome"]
    provider_checkpoint = {
        "schema_ref": checkpoint["schema_ref"],
        "scientific_outcome": {
            "outcome_ref": outcome_ref,
            "disposition": provider_outcome["disposition"],
            "claim": provider_outcome["claim"],
            "evidence": provider_outcome["evidence"],
            "missing_evidence": provider_outcome["missing_evidence"],
            "uncertainty_basis": provider_outcome["uncertainty_basis"],
            "support_scope": provider_outcome["support_scope"],
            "limitations": provider_outcome["limitations"],
            "causal_interpretation": {
                "attribution_basis_refs": provider_outcome["causal_interpretation"]["attribution_basis_refs"],
                "statement": provider_outcome["causal_interpretation"]["statement"],
                "confounders": provider_outcome["causal_interpretation"]["confounders"],
            },
            "research_synthesis": {
                "cycle": {"impact": provider_outcome["research_synthesis"]["cycle"]["impact"]},
                "current_question": {"progress": provider_outcome["research_synthesis"]["current_question"]["progress"]},
                "parent_questions": provider_outcome["research_synthesis"]["parent_questions"],
                "quest": {"impact": provider_outcome["research_synthesis"]["quest"]["impact"]},
            },
            "notes": "",
        },
        "autonomous_scope": {
            "mode": "new",
            "question_blueprint": checkpoint["autonomous_scope"]["question_blueprint"],
            "entry_stage": "plan",
        },
    }
    Draft202012Validator(_reasoning_autonomous_checkpoint_schema(request)).validate(
        provider_checkpoint
    )
    assembled = assemble_reasoning_authoritative_metadata(
        provider_checkpoint,
        frozen_research_context=request.context_pack["research_context"],
        stage_run_request_ref=request.stage_request_ref,
        foreground_epoch=request.foreground_epoch,
    )
    assert assembled["autonomous_scope"]["typed_skip_basis_refs_by_stage"] == {
        "idea": [outcome_ref]
    }
    validate_reasoning_skill_draft(
        request,
        ReasoningSkillDraft(
            draft=assembled,
            primary_session_ref="native:reasoning",
            adapter_kind="test",
        ),
    )
    for bad_ref in (
        "stage_commit_7cc9912b75374e7f9d24b788e0a1a24e",
        idea_outcome_ref,
    ):
        invalid = deepcopy(checkpoint)
        invalid["autonomous_scope"]["typed_skip_basis_refs_by_stage"]["idea"] = [
            bad_ref
        ]
        with pytest.raises(
            RecoverableReasoningSkillCandidateError,
            match="autonomous_question_skip_basis_invalid",
        ):
            validate_reasoning_skill_draft(
                request,
                ReasoningSkillDraft(
                    draft=invalid,
                    primary_session_ref="native:reasoning",
                    adapter_kind="test",
                ),
            )


def test_reasoning_stage_worker_dispatches_continue_after_reasoning_rejection():
    from types import SimpleNamespace
    from meta_research.owners.common import AcceptanceReceipt
    from meta_research.reasoning_stage import ReasoningStageWorker

    calls = []
    receipt = AcceptanceReceipt(
        issuer="research_graph",
        kind="reasoning_outcome_rejected",
        receipt_ref="rg_reasoning_decision_receipt_1",
        subject_ref="reasoning_decision_1",
        payload_hash="a" * 64,
    )
    decision = SimpleNamespace(
        decision="rejected",
        outcome_ref=None,
        receipt=receipt,
    )
    execution = SimpleNamespace(
        submission_ref="sub:1",
        run_ref="run:1",
        attempt_ref="attempt:1",
        fence_ref="fence:1",
    )
    run = SimpleNamespace(
        run_ref="run:1",
        attempt_ref="attempt:1",
        fence_ref="fence:1",
        execution=execution,
        autonomous_checkpoint=None,
        completion=None,
    )
    request = SimpleNamespace(
        request_ref="req:1",
        cycle_ref="cycle:1",
        epoch=1,
    )
    current = SimpleNamespace(
        cycle_ref="cycle:1",
        question=SimpleNamespace(quest_ref="quest:1", question_ref="question:1"),
    )

    worker = object.__new__(ReasoningStageWorker)
    worker._advancement_engine = SimpleNamespace(
        query_foreground=lambda _q: {
            "status": "active",
            "stage": "reasoning",
            "cycle_ref": "cycle:1",
            "epoch": 1,
        },
        query_reasoning_stage_request=lambda _c: request,
        query_reasoning_stage_commit=lambda _r: None,
    )
    worker._assert_request_current = lambda *_a, **_kw: None
    worker._agent_runtime = SimpleNamespace(
        query_reasoning_stage_run=lambda _r: run,
        query_managed_run=lambda _r: {"status": "running"},
        continue_after_reasoning_rejection=lambda **kw: calls.append(kw),
    )
    worker._research_memory = SimpleNamespace(
        query_reasoning_content=lambda _s: SimpleNamespace(submission_ref="sub:1")
    )
    worker._research_graph = SimpleNamespace(
        query_reasoning_outcome_decision=lambda _s: decision
    )

    step = worker._process_cycle(current)
    assert step.advanced is True
    assert len(calls) == 1
    assert calls[0]["run_ref"] == "run:1"
    assert calls[0]["attempt_ref"] == "attempt:1"
    assert calls[0]["fence_ref"] == "fence:1"
    assert calls[0]["decision_receipt"] == receipt


def test_rg_decide_reasoning_outcome_blocks_late_rejection_after_acceptance():
    import inspect
    from meta_research.owners.research_graph import SQLiteResearchGraph

    src = inspect.getsource(SQLiteResearchGraph.decide_reasoning_outcome)
    guard_idx = src.index('raise OwnerConflict("reasoning_outcome_already_accepted")')
    prefix_block = src[max(0, guard_idx - 420) : guard_idx]
    assert 'if decision == "accepted":' not in prefix_block


def test_ar_refuses_direct_bundle_before_recording_new_execution():
    # A direct Owner caller must not bypass the Skill output restriction.
    owner = object.__new__(SQLiteAgentRuntime)
    with pytest.raises(OwnerConflict,
                       match="reasoning_next_cycle_entry_stage_forbidden"):
        owner.record_reasoning_attempt_execution(
            run_ref="run", attempt_ref="attempt", fence_ref="fence",
            submission_ref="submission", native_session_ref="native",
            runtime_binding=_request().runtime_binding, outcome=_output("bundle"),
            review={}, idempotency_key="forbidden-bundle-route",
        )


def test_direct_bundle_route_is_rejected_by_stage_output_validation():
    request = _request()
    with pytest.raises(ReasoningContractError, match="next_cycle_proposal_invalid"):
        validate_reasoning_stage_output(
            _output("bundle"), frozen_evidence_closure=list(request.frozen_evidence_closure),
            frozen_research_context=request.context_pack["research_context"],
        )
    assert validate_reasoning_stage_output(
        _output("reasoning"), frozen_evidence_closure=list(request.frozen_evidence_closure),
        frozen_research_context=request.context_pack["research_context"],
    )


def test_same_question_reasoning_entry_creates_a_runnable_request(tmp_path):
    from test_public_reasoning_stage import (
        _DeterministicReasoningSkill,
        _confirm_deepfetch_quest,
        _finish_idea_stage,
        _reasoning_runtime,
    )

    class AdvisoryReasoningSkill(_DeterministicReasoningSkill):
        def finalize_draft(self, request, draft):
            return replace(super().finalize_draft(request, draft),
                           review_mode="advisory_unobserved", reviewer_agent_ref=None)

    runtime = _reasoning_runtime(
        tmp_path / "direct-reasoning",
        reasoning_skill=AdvisoryReasoningSkill(entry_stage="reasoning"),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        owner = runtime.owners.advancement_engine
        source_commit = None
        for _step in range(12):
            assert runtime.reasoning_stage.process_once()
            source_request = owner.query_reasoning_stage_request(quest["cycle_ref"])
            if source_request is not None:
                source_commit = owner.query_reasoning_stage_commit(source_request.request_ref)
            if source_commit is not None:
                break
        assert source_commit is not None, runtime.reasoning_stage.transient_error
        foreground = owner.query_foreground(str(quest["quest_ref"]))
        assert foreground["cycle_ref"] != quest["cycle_ref"]
        assert foreground["stage"] == "reasoning"
        question = runtime.owners.research_graph.query_question_by_ref(
            str(quest["question_ref"])
        )
        request = owner.ensure_reasoning_stage_request(
            cycle_ref=foreground["cycle_ref"], accepted_question=question.as_binding(),
            idempotency_key="direct-reasoning-successor-request",
        )
        assert request.stage == "reasoning"
        assert [item["stage"] for item in request.context_pack[
            "upstream_stage_closure"]] == ["idea", "plan", "bundle"]
        assert all(item["disposition"] == "skipped" for item in request.context_pack[
            "upstream_stage_closure"])
        assert request.context_pack["accepted_target_commit_closures"] == []
        assert owner.query_reasoning_stage_request(foreground["cycle_ref"]) == request
    finally:
        runtime.close()
