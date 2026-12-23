"""Historical navigation through persisted Owners, with exact content readers."""
import pytest
from sqlalchemy import text

from meta_research.errors import DomainRejected
from meta_research.historical_research import (
    QUESTION_HISTORY_OPERATION_ID,
    discover_question_cycles,
    question_history_operations,
    read_historical_stage_content,
)
from meta_research.owners.common import OwnerConflict
from meta_research.research_content import read_content
from test_public_reasoning_stage import _reasoning_runtime, _DeterministicReasoningSkill, _confirm_deepfetch_quest
from test_public_plan_stage import _finish_idea_stage


def test_question_cycle_discovery_reads_exact_idea_and_scopes_history(tmp_path):
    runtime = _reasoning_runtime(tmp_path / "history", reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        page = discover_question_cycles(graph, quest_ref=quest["quest_ref"], question_ref=quest["question_ref"])
        cycle, = page["items"]
        assert cycle["cycle_ref"] == quest["cycle_ref"]
        assert cycle["reader"]["operation_id"] == QUESTION_HISTORY_OPERATION_ID
        assert cycle["reader"]["arguments"]["cycle_ref"] == quest["cycle_ref"]
        assert cycle["reasoning_reader"] is None
        from types import SimpleNamespace
        from meta_research.semantic_mcp import SemanticMcpGateway

        op = question_history_operations(
            research_graph=graph,
            agent_runtime=SimpleNamespace(verify_root_agent_runtime_scope=lambda **_k: {"quest_ref": quest["quest_ref"]}),
            research_memory=memory,
        )
        gw = SemanticMcpGateway((op,))
        ch, _ = gw.issue_channel(
            run_ref="r1", attempt_ref="a1", root_session_ref="s1", fence_ref="f1",
            capability_binding_hash="a" * 64, root_kind="idea", phase="primary",
            operation_ids=(QUESTION_HISTORY_OPERATION_ID,),
        )
        _, resp = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": QUESTION_HISTORY_OPERATION_ID,
            "arguments": {"question_ref": quest["question_ref"], "cycle_ref": quest["cycle_ref"]},
        }})
        detail = resp["result"]["structuredContent"]
        idea = next(item for item in detail["stages"] if item["stage"] == "idea")
        assert idea["disposition"] == "completed"
        assert "closure" not in idea
        content = read_content(graph, memory, quest_ref=quest["quest_ref"], **idea["reader"]["arguments"])
        assert "no_viable" in content["text"]
        assert page["total"] >= 1 and page["next_offset"] is None
        with pytest.raises(OwnerConflict, match="historical_question_not_visible"):
            discover_question_cycles(graph, quest_ref="foreign", question_ref=quest["question_ref"])
    finally:
        runtime.close()


from test_bundle_report_receipt_order import committed_targets
from test_bundle_report_read_snapshot import _accept_report
from test_public_reasoning_stage import _tick_reasoning
from meta_research.bundle_protocol import projection_plain_value


def _another_quest(runtime):
    from test_public_reasoning_stage import _deepfetch_draft
    human = runtime.owners.human_collaboration
    opened = human.create_quest({}, "history-unrelated-open")
    ref = opened["initialization_id"]
    probed = human.observe_host_compute(ref, ["GPU-deepfetch-1"], "history-unrelated-compute")
    revised = human.revise_quest_draft(ref, _deepfetch_draft(probed), probed["quest_draft"]["hash"],
                                      "history-unrelated-draft", probed["quest_draft"]["revision"])
    draft = revised["quest_draft"]
    human.prepare_acquisition_session(ref, draft["hash"], "history-unrelated-acquisition", draft["revision"])
    human.generate_question_proposal(ref, draft["hash"], "history-unrelated-proposal", draft["revision"])
    assert runtime.deepfetch.process_once()
    assert human.process_drafting_once()
    proposed = human.query_quest_creation(ref)
    args = {"quest_draft_revision": proposed["quest_draft"]["revision"],
            "quest_draft_hash": proposed["quest_draft"]["hash"],
            "proposal_ref": proposed["proposal"]["ref"], "proposal_hash": proposed["proposal"]["hash"]}
    preview = human.preview_confirmation(ref, **args, idempotency_key="history-unrelated-preview")
    human.confirm_quest(ref, **args, preview_ref=preview["confirmation_preview"]["ref"],
                        preview_hash=preview["confirmation_preview"]["hash"], idempotency_key="history-unrelated-confirm")
    for _ in range(16):
        result = human.query_quest_creation(ref)
        if result["status"] == "completed":
            return result
        assert human.reconcile_once(), result
    raise AssertionError(result)


def test_cycle_continuation_is_question_scoped_and_detects_new_stage(tmp_path):
    runtime = _reasoning_runtime(tmp_path / "continuation", reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        for _ in range(12):
            reasoning = _tick_reasoning(runtime)
            if reasoning["stage_commit"] is not None:
                break
        assert reasoning["stage_commit"] is not None
        graph = runtime.owners.research_graph
        args = {"quest_ref": quest["quest_ref"], "question_ref": quest["question_ref"], "limit": 1}
        first = discover_question_cycles(graph, **args)
        assert first["items"][0]["cycle_ref"] == quest["cycle_ref"]
        assert first["next_offset"] == 1
        _another_quest(runtime)
        second = discover_question_cycles(graph, **args, offset=1, query_revision=first["query_revision"])
        assert second["next_offset"] is None and second["query_revision"] == first["query_revision"]
        outcomes = graph.query_question_research_history(quest_ref=quest["quest_ref"], question_ref=quest["question_ref"], limit=1)
        exhausted = graph.query_question_research_history(quest_ref=quest["quest_ref"], question_ref=quest["question_ref"],
                                                          offset=1, limit=1, query_revision=outcomes["query_revision"])
        assert exhausted["items"] == [] and exhausted["next_offset"] is None
        cont = graph.query_question_research_history(quest_ref=quest["quest_ref"], question_ref=quest["question_ref"], offset=1)
        assert cont["items"] == [] and cont["next_offset"] is None
        reasoning_reader = first["items"][0]["reasoning_reader"]
        assert reasoning_reader is not None
        scientific = read_content(graph, runtime.owners.research_memory,
                                  quest_ref=quest["quest_ref"], **reasoning_reader["arguments"])
        assert scientific["selected_evidence_binding"]["source_kind"] == "ScientificOutcome"
        assert discover_question_cycles(graph, **args, offset=1)["items"] == second["items"]
        assert discover_question_cycles(graph, **args, offset=2)["items"] == []
        # Request publication changes this Question's history, even before the
        # subsequent stage has produced any accepted content.
        assert runtime.idea_stage.process_once()
        with pytest.raises(DomainRejected, match="precondition.failed"):
            discover_question_cycles(graph, **args, offset=1, query_revision=first["query_revision"])
    finally:
        runtime.close()


def test_historical_bundle_reads_ae_closure_and_rejects_drift(committed_targets):
    runtime, graph, run, accepted = _accept_report(committed_targets)
    owners = runtime.owners
    completion = owners.agent_runtime.complete_bundle_run(
        run_ref=run.run_ref, attempt_ref=run.attempt_ref, fence_ref=run.fence_ref,
        report_ref=accepted.report_ref, decision_receipt=accepted.receipt,
        idempotency_key="history-complete-bundle")
    commit = owners.advancement_engine.commit_bundle_stage(
        request_ref=run.request_ref, run_ref=run.run_ref, bundle_report_ref=accepted.report_ref,
        run_completion_receipt=completion.receipt, bundle_report_receipt=accepted.receipt,
        idempotency_key="history-commit-bundle")
    request = owners.advancement_engine.query_bundle_stage_request(run.cycle_ref)
    quest = request.accepted_question.quest_ref
    page = discover_question_cycles(owners.research_graph, quest_ref=quest,
                                    question_ref=request.accepted_question.question_ref)
    from types import SimpleNamespace
    from meta_research.semantic_mcp import SemanticMcpGateway
    op = question_history_operations(
        research_graph=owners.research_graph,
        agent_runtime=SimpleNamespace(verify_root_agent_runtime_scope=lambda **_k: {"quest_ref": quest}),
        research_memory=owners.research_memory,
    )
    gw = SemanticMcpGateway((op,))
    ch, _ = gw.issue_channel(
        run_ref="r1", attempt_ref="a1", root_session_ref="s1", fence_ref="f1",
        capability_binding_hash="a" * 64, root_kind="idea", phase="primary",
        operation_ids=(QUESTION_HISTORY_OPERATION_ID,),
    )
    cycle_ref = page["items"][0]["cycle_ref"]
    _, resp = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": QUESTION_HISTORY_OPERATION_ID,
        "arguments": {"question_ref": request.accepted_question.question_ref, "cycle_ref": cycle_ref},
    }})
    detail = resp["result"]["structuredContent"]
    item = next(stage for stage in detail["stages"] if stage["stage"] == "bundle")
    result = read_historical_stage_content(owners.research_memory, quest_ref=quest, **item["reader"]["arguments"])
    assert result["bundle_report_ref"] == accepted.report_ref
    assert result["formal_plan_ref"] == accepted.report.formal_plan_ref
    assert result["notes"] == accepted.report.notes
    import json
    chunks, offset = [], 0
    while True:
        accurate = read_content(owners.research_graph, owners.research_memory, quest_ref=quest,
                                **item["reader"]["arguments"], offset=offset)
        chunks.append(accurate["text"])
        if accurate["next_offset"] is None:
            break
        offset = accurate["next_offset"]
    assert json.loads("".join(chunks))["bundle_report_ref"] == accepted.report_ref
    with pytest.raises(OwnerConflict, match="content_source_unbound"):
        read_historical_stage_content(owners.research_memory, quest_ref="foreign", **item["reader"]["arguments"])
    with pytest.raises(OwnerConflict, match="content_version_unbound"):
        read_historical_stage_content(owners.research_memory, quest_ref=quest,
                                      source_ref=item["reader"]["arguments"]["source_ref"], version_ref="0" * 64)
    with runtime._database.write() as connection:
        connection.execute(text("UPDATE ae_stage_commits SET closure_json='{}' WHERE commit_ref=:ref"),
                           {"ref": item["commit_ref"]})
    with pytest.raises(OwnerConflict, match="content_drifted"):
        read_historical_stage_content(owners.research_memory, quest_ref=quest, **item["reader"]["arguments"])
