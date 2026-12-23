"""A sealed provider result replays its full diagnostic without new model work."""

from dataclasses import replace

import pytest

from meta_research.errors import ContractViolation
from meta_research.owners.common import canonical_hash, new_ref
from meta_research.reasoning_contract import assemble_reasoning_authoritative_metadata
from meta_research.reasoning_skill import CodexReasoningSkillAdapter, ReasoningSkillUnavailable
from test_reasoning_skill_adapter import (
    _FullConformanceAuthority, _SequenceRunner, _fake_codex, _request, _wire_stage_output,
)


@pytest.mark.parametrize("extra_ref", ["question:1", "question:parent", "question:foreign"])
def test_registered_parent_and_other_question_receive_different_corrections(extra_ref):
    request = _request()
    frozen = request.context_pack["research_context"]
    parent_ref = "question:parent"
    quest_refs = {request.question_ref, parent_ref, "question:other"}
    candidate = _wire_stage_output()
    impacts = candidate["outcome"]["question_impacts"]
    impacts.append({"question_ref": parent_ref, "statement": "No conclusion yet."})
    valid = assemble_reasoning_authoritative_metadata(
        candidate,
        frozen_research_context=frozen,
        stage_run_request_ref=request.stage_request_ref,
        foreground_epoch=request.foreground_epoch,
        quest_question_refs=quest_refs,
    )
    assert valid["scientific_outcome"]["question_impacts"] == impacts

    impacts.append({"question_ref": extra_ref, "statement": "Still uncertain."})
    with pytest.raises(ContractViolation) as rejected:
        assemble_reasoning_authoritative_metadata(
            candidate,
            frozen_research_context=frozen,
            stage_run_request_ref=request.stage_request_ref,
            foreground_epoch=request.foreground_epoch,
            quest_question_refs=quest_refs,
        )
    assert rejected.value.path == "outcome.question_impacts[1].question_ref"
    if extra_ref == request.question_ref:
        assert rejected.value.code == "input.invalid"
        assert "exclude the current question" in (rejected.value.message or "")
    elif extra_ref == parent_ref:
        assert rejected.value.code == "input.invalid"
        assert "duplicate question_ref" in (rejected.value.message or "")
    else:
        assert rejected.value.code == "reference.invalid"
        assert "does not belong to the current Quest" in (rejected.value.message or "")


@pytest.mark.parametrize(
    "invalid_content",
    ["self_impact", "duplicate_impact", "empty_findings_and_cruxes", "empty_evidence_refs"],
)
def test_sealed_diagnostic_replays_after_adapter_restart_without_provider_call(tmp_path, invalid_content):
    request = _request()
    output = _wire_stage_output()
    if invalid_content == "self_impact":
        output["outcome"]["question_impacts"] = [
            {"question_ref": request.question_ref, "statement": "Self-impact is not allowed."},
        ]
        expected_path = "outcome.question_impacts[0].question_ref"
        expected_diagnostic = "exclude the current question"
    elif invalid_content == "duplicate_impact":
        parent = new_ref("question")
        output["outcome"]["question_impacts"] = [
            {"question_ref": parent, "statement": "First statement."},
            {"question_ref": parent, "statement": "Duplicate statement."},
        ]
        expected_path = "outcome.question_impacts[1].question_ref"
        expected_diagnostic = "duplicate question_ref"
    elif invalid_content == "empty_findings_and_cruxes":
        output["outcome"]["key_findings"] = []
        output["outcome"]["cruxes"] = []
        expected_path = "outcome.key_findings"
        expected_diagnostic = "key_findings and cruxes cannot both be empty"
    else:
        output["outcome"]["key_findings"][0]["evidence_refs"] = []
        expected_path = "outcome.key_findings[0].evidence_refs"
        expected_diagnostic = "each key_finding must cite at least one evidence_ref"

    executable = _fake_codex(tmp_path / "codex")

    def configured(runner):
        adapter = CodexReasoningSkillAdapter(
            tmp_path / "provider", executable=str(executable), process_runner=runner,
        )
        adapter.bind_full_conformance_authority(_FullConformanceAuthority())
        adapter.configure_resident_mcp_endpoint("http://semantic-mcp.invalid")
        return adapter

    first_runner = _SequenceRunner([output])
    adapter = configured(first_runner)
    request = replace(request, runtime_binding=adapter.runtime_binding(),
                      context_pack_hash=canonical_hash(request.context_pack),
                      job_ref="sealed-diagnostic-" + invalid_content)
    with pytest.raises(ReasoningSkillUnavailable) as initial:
        adapter.generate_draft(request)
    assert len(first_runner.calls) == 1

    # Reconstruct the real adapter on the same operation spool. An empty runner
    # would fail if recovery re-executed the already completed provider operation.
    replay_runner = _SequenceRunner([])
    replay = configured(replay_runner)
    with pytest.raises(ReasoningSkillUnavailable) as recovered:
        replay.generate_draft(replace(request, runtime_binding=replay.runtime_binding()))
    assert replay_runner.calls == []

    for error in (initial.value, recovered.value):
        assert error.code == "reasoning_primary_result_contract_invalid"
        assert error.rejected_detail_code == "reasoning_primary_result_contract_invalid"
        assert error.rejected_candidate == output
        assert error.rejected_native_session_ref == "provider-session:1"
        feedback = "\n".join(error.rejected_feedback)
        assert expected_path in feedback
        assert expected_diagnostic in feedback
        assert error.recovery_checkpoint["contract_failure_detail_code"] == "reasoning_primary_result_contract_invalid"
        assert error.recovery_checkpoint["termination_reason"] == "completed"
    assert recovered.value.recovery_checkpoint == initial.value.recovery_checkpoint
    assert recovered.value.rejected_feedback == initial.value.rejected_feedback
