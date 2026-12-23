import sqlite3

import pytest

from meta_research.owners.common import OwnerConflict
from test_public_autonomous_creation import (
    _AutonomousReasoningSkill, _ReadyAutonomousAcquisitionProvider, _reach_autonomous_checkpoint,
    _drive_autonomous_creation_ready,
)
from test_public_reasoning_stage import _reasoning_runtime
from test_public_bundle_stage import (
    _ReplanBundleSkill, _bundle_runtime, _prepare_bundle_request,
)


def _finish_replan(runtime):
    request = None
    for _ in range(28):
        runtime.bundle_stage.process_once()
        current = runtime.bundle_stage.query_current()
        if request is None:
            value = current.get("stage_run_request")
            if value is not None:
                request = runtime.owners.advancement_engine.query_bundle_stage_request(value["cycle_ref"])
        if request is not None:
            commit = runtime.owners.advancement_engine.query_bundle_stage_commit(request.request_ref)
            if commit is not None:
                return request, commit
    raise AssertionError(current)


def test_replan_report_rejects_tampered_dispatch_proof(tmp_path):
    path = tmp_path / "replan-proof"
    runtime = _bundle_runtime(path, bundle_skill_provider=_ReplanBundleSkill())
    try:
        _prepare_bundle_request(runtime)
        request, commit = _finish_replan(runtime)
        with sqlite3.connect(path / "meta-research.sqlite3") as connection:
            connection.execute("UPDATE ar_bundle_dispatch_decisions SET rationale = ? WHERE run_ref = ?", ("forged choice", commit.run_ref))
        with pytest.raises(OwnerConflict, match="bundle_dispatch_decision_invalid"):
            runtime.owners.advancement_engine.query_bundle_stage_commit(request.request_ref)
    finally:
        runtime.close()


def _record_replan_choice(runtime, graph, run, rationale):
    decisions = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(run.run_ref)
    commits = runtime.owners.research_graph.query_target_commits(graph.graph_ref)
    checkpoint = runtime.bundle_stage._drain_bundle_inbox(run)
    return runtime.owners.agent_runtime.record_bundle_dispatch_decision(
        run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
        native_session_ref=run.native_session_ref, graph_ref=graph.graph_ref,
        generation=len(decisions) + 1, frontier=(),
        state=runtime.bundle_stage._dispatch_state(graph, commits, run=run),
        action="replan_required", selected_target_refs=(), rationale=rationale,
        inbox_checkpoint=checkpoint, idempotency_key="research-replan-after-observation",
    )


def test_replan_waits_for_admitted_target_before_a_frontier_exists(tmp_path):
    from test_target_launch_admission import _ready_launch
    runtime = _bundle_runtime(tmp_path / "admitted-target")
    try:
        graph, target, run, dispatch, request = _ready_launch(runtime)
        runtime.owners.agent_runtime.admit_target_launch(
            request, dispatch_decision_ref=dispatch.decision_ref,
            idempotency_key="admit-before-research-replan",
        )
        _record_replan_choice(runtime, graph, run, "Revisit the next research step after this running Target settles.")
        assert runtime.owners.agent_runtime.query_target_frontier_entry(target.target_ref) is None
        for _ in range(3):
            assert runtime.bundle_stage.process_once() is False
            assert runtime.bundle_stage.observation.kind == "waiting"
            assert runtime.bundle_stage.observation.code == "bundle_replan_waiting_for_target_terminal"
        assert runtime.owners.agent_runtime.query_bundle_run_report(run.run_ref) is None
        assert runtime.owners.advancement_engine.query_bundle_stage_commit(run.request_ref) is None
        assert runtime.owners.advancement_engine.query_foreground(graph.quest_ref)["stage"] == "bundle"
        content = runtime.owners.research_graph.query_formal_plan_content_acceptance(graph.formal_plan_ref)
        projection = runtime.owners.research_graph.query_target_formal_plan_projection(graph_ref=graph.graph_ref)
        with pytest.raises(OwnerConflict, match="bundle_report_target_execution_pending"):
            runtime.owners.agent_runtime.build_bundle_report_candidate(
                run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
                disposition="replan_required", formal_plan_content_receipt=content.receipt,
                formal_plan_projection_receipt=projection.receipt,
                target_graph_ref=graph.graph_ref, target_graph_receipt=graph.head_receipt,
            )
    finally:
        runtime.close()


def test_replan_preserves_real_target_commit_and_unmet_frozen_obligation(tmp_path):
    from test_public_bundle_stage import (
        _accept_real_target_root_commit, _TwoGapPlanSkill, _RollingBundleSkill,
    )
    runtime = _bundle_runtime(
        tmp_path / "partial-evidence", plan_skill_provider=_TwoGapPlanSkill(),
        bundle_skill_provider=_RollingBundleSkill(),
    )
    try:
        target, graph_ref = _accept_real_target_root_commit(runtime)
        current = runtime.bundle_stage.query_current()
        run = runtime.owners.agent_runtime.query_bundle_stage_run(current["stage_run_request"]["request_ref"])
        graph = runtime.owners.research_graph.query_target_graph(run.request_ref)
        decision = _record_replan_choice(runtime, graph, run, "Keep this measured result and reconsider the remaining comparison in the successor Cycle.")
        request, committed = _finish_replan(runtime)
        report = committed.closure["bundle_report"]
        assert report["disposition"] == "replan_required"
        assert report["realized_experiment_keys"]
        assert report["remaining_experiment_keys"] == []
        assert len(report["accepted_target_commit_refs"]) == 1
        accepted = runtime.owners.research_graph.query_target_commits(graph_ref)
        assert report["accepted_target_commit_refs"] == [accepted[0].commit_ref]
        assert report["evidence_refs"] == [decision.decision_ref]
        assert decision.receipt.receipt_ref in report["owner_receipt_refs"]
        assert runtime.owners.advancement_engine.query_foreground(graph.quest_ref)["stage"] == "reasoning"
        assert runtime.reasoning_stage.process_once()
        reasoning = runtime.owners.advancement_engine.query_reasoning_stage_request(request.cycle_ref)
        assert accepted[0].commit_ref in str(reasoning.context_pack)
        assert decision.rationale in str(reasoning.context_pack)
    finally:
        runtime.close()


@pytest.mark.parametrize("entry_stage", ["plan", "bundle"])
def test_provisional_creation_route_does_not_authorize_unaccepted_final_assets(tmp_path, entry_stage):
    skill = _AutonomousReasoningSkill(entry_stage="idea")
    runtime = _reasoning_runtime(
        tmp_path / entry_stage, reasoning_skill=skill,
        acquisition_provider=_ReadyAutonomousAcquisitionProvider(),
    )
    try:
        quest, _, checkpoint = _reach_autonomous_checkpoint(runtime)
        ready = _drive_autonomous_creation_ready(runtime, checkpoint, key="create-before-proof")
        source = checkpoint["scientific_outcome"]
        proposal = {
            "source_cycle_ref": source["cycle_ref"],
            "target_question_ref": ready["question_anchor"]["question_ref"],
            "entry_stage": entry_stage,
            "typed_skip_basis_refs_by_stage": {
                stage: [source["outcome_ref"]]
                for stage in ("idea", "plan")[:1 if entry_stage == "plan" else 2]
            },
        }
        expected_error = (
            "reasoning_next_cycle_route_invalid"
            if entry_stage == "bundle"
            else "reasoning_next_cycle_plan_basis_unavailable"
        )
        with pytest.raises(OwnerConflict, match=expected_error):
            runtime.owners.research_graph._receipt_verifier.validate_reasoning_transition_route(
                outcome_ref=source["outcome_ref"], transition=proposal,
            )
        assert runtime.owners.advancement_engine.query_foreground(quest["quest_ref"])["cycle_ref"] == source["cycle_ref"]
    finally:
        runtime.close()
