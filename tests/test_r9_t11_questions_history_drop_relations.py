"""Ticket #11 tests for dropping question_relations, questions.page summary_source, and question_history.read oneOf."""
from __future__ import annotations

from dataclasses import dataclass
import importlib
import json
from types import SimpleNamespace
import pytest
from sqlalchemy import text

from meta_research.database import Database
from meta_research.historical_research import (
    QUESTION_HISTORY_OPERATION_ID,
    question_history_operations,
    search_question_seven_layers,
)
from meta_research.migration import upgrade_database
from meta_research.semantic_mcp import SemanticMcpGateway


def test_question_relations_module_removed_and_cold_import_clean() -> None:
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("meta_research.question_relations")
    rg = importlib.import_module("meta_research.owners.research_graph")
    assert not hasattr(rg.SQLiteResearchGraph, "record_question_relation")
    assert not hasattr(rg.SQLiteResearchGraph, "query_question_relations")


def _build_history_db(tmp_path) -> Database:
    db_path = tmp_path / "qhist.sqlite"
    upgrade_database(db_path)
    return Database(db_path)


def test_question_history_read_oneof_cycles_targets_and_null_cycle_position(tmp_path) -> None:
    db = _build_history_db(tmp_path)
    quest_ref = "quest_111111111111"
    q_ref = "question_111111111111"
    c1 = "cycle_111111111111"
    c2 = "cycle_222222222222"
    with db.write() as conn:
        conn.execute(
            text(
                "INSERT INTO ae_cycles "
                "(cycle_ref, quest_ref, question_ref, question_receipt_ref, question_receipt_hash, "
                " stage, status, cycle_position_json, created_at, updated_at) "
                "VALUES "
                "(:c1, :q, :qr, 'qr_1', :rh, 'plan', 'ongoing', NULL, 10.0, 10.0), "
                "(:c2, :q, :qr, 'qr_1', :rh, 'bundle', 'abandoned', :pos2, 20.0, 20.0)"
            ),
            {
                "c1": c1,
                "c2": c2,
                "q": quest_ref,
                "qr": q_ref,
                "rh": "a" * 64,
                "pos2": json.dumps({"cycle_ref": c2, "round": 2, "cycle_focus": "Try LR warmup"}),
            },
        )

    @dataclass(frozen=True)
    class _FakeQuestion:
        question_ref: str
        quest_ref: str
        parent_question_ref: str | None
        content_ref: str
        content_hash: str
        accepted_at: float

    fake_q = _FakeQuestion(
        question_ref=q_ref,
        quest_ref=quest_ref,
        parent_question_ref=None,
        content_ref="qcontent_1",
        content_hash="a" * 64,
        accepted_at=1.0,
    )
    fake_graph = SimpleNamespace(
        _database=db,
        query_question_history_by_ref=lambda ref: fake_q if ref == q_ref else None,
    )
    fake_ar = SimpleNamespace(
        verify_root_agent_runtime_scope=lambda **kwargs: {"quest_ref": quest_ref}
    )
    op = question_history_operations(
        research_graph=fake_graph,
        agent_runtime=fake_ar,
    )
    server = SemanticMcpGateway((op,))
    channel, _ = server.issue_channel(
        run_ref="run_1",
        attempt_ref="att_1",
        root_session_ref="sess_1",
        fence_ref="fence_1",
        capability_binding_hash="b" * 64,
        root_kind="idea",
        phase="initial",
        operation_ids=server.operation_ids,
    )

    def _call(req_id: int, arguments: dict):
        return server.dispatch(
            channel.token,
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": QUESTION_HISTORY_OPERATION_ID, "arguments": arguments},
            },
        )

    # Branch 1 default (cycles): NULL cycle_position_json safe, no Reasoning -> objective summary only!
    status, resp = _call(1, {"question_ref": q_ref})
    assert status == 200
    assert not resp["result"].get("isError")
    body = resp["result"]["structuredContent"]
    assert body["status"] == "accepted"
    assert body["section"] == "cycles"
    items = body["items"]
    assert len(items) == 2
    assert items[0]["cycle_ref"] == c1
    assert items[0]["current_stage"] == "plan"
    assert items[0]["cycle_focus"] is None
    assert items[0]["reasoning_reader"] is None
    assert items[0]["summary"] == "Ongoing at plan stage"
    assert items[1]["cycle_ref"] == c2
    assert items[1]["current_stage"] == "bundle"
    assert items[1]["cycle_focus"] == "Try LR warmup"
    assert items[1]["reasoning_reader"] is None
    assert items[1]["summary"] == "Abandoned at bundle stage"  # NEVER falls back to cycle_focus!

    # Foreign / missing question returns {"status": "not_found", "result": None}
    _, nf_resp = _call(2, {"question_ref": "question_missing"})
    assert nf_resp["result"]["structuredContent"] == {"status": "not_found", "result": None}

    # Mutual exclusion: cycle_ref + section MUST fail with ContractViolation("input.invalid")
    _, bad_resp = _call(3, {"question_ref": q_ref, "cycle_ref": c1, "section": "cycles"})
    assert bad_resp["result"]["isError"] is True
    assert bad_resp["result"]["structuredContent"]["code"] == "input.invalid"

    # Branch 1 section="hits" without query MUST fail with input.invalid
    _, bad_hits = _call(4, {"question_ref": q_ref, "section": "hits"})
    assert bad_hits["result"]["isError"] is True
    assert bad_hits["result"]["structuredContent"]["code"] == "input.invalid"

    # Branch 2 (cycle_ref detail) succeeds and omits `section`
    _, det_resp = _call(5, {"question_ref": q_ref, "cycle_ref": c2})
    assert not det_resp["result"].get("isError")
    det = det_resp["result"]["structuredContent"]
    assert det["status"] == "accepted"
    assert "section" not in det
    assert det["cycle"]["cycle_ref"] == c2
    assert det["cycle"]["current_stage"] == "bundle"
    assert det["cycle"]["reasoning_reader"] is None
    assert det["stages"] == []
    assert det["items"] == []


def test_question_history_zero_hex_and_lazy_target_card_projection(tmp_path, monkeypatch) -> None:
    """Review #10 (part 1) & #13: question_history strips content_receipt/confirmation_hash and projects only the page."""
    import re
    import sqlite3
    import meta_research.target_outcome_card as toc

    db = _build_history_db(tmp_path)
    quest_ref = "quest_lazy00000001"
    q_ref = "question_lazy000001"
    c1 = "cycle_lazy00000001"
    c2 = "cycle_lazy00000002"
    h64 = "d" * 64
    with sqlite3.connect(db.path) as raw_conn:
        raw_conn.execute(
            "INSERT INTO ae_cycles "
            "(cycle_ref, quest_ref, question_ref, question_receipt_ref, question_receipt_hash, "
            " stage, status, cycle_position_json, created_at, updated_at) "
            "VALUES (?, ?, ?, 'qr_1', ?, 'bundle', 'ongoing', ?, 10.0, 10.0), "
            "(?, ?, ?, 'qr_1', ?, 'bundle', 'ongoing', ?, 20.0, 20.0)",
            (
                c1, quest_ref, q_ref, h64, json.dumps({"cycle_ref": c1, "round": 1, "cycle_focus": "f1"}),
                c2, quest_ref, q_ref, h64, json.dumps({"cycle_ref": c2, "round": 2, "cycle_focus": "f2"}),
            ),
        )
        for g_ref, c_ref, ts in (("graph_1", c1, 10.0), ("graph_2", c2, 20.0)):
            raw_conn.execute(
                "INSERT INTO rg_target_graphs "
                "(graph_ref, request_ref, run_ref, attempt_ref, fence_ref, submission_ref, cycle_ref, quest_ref, "
                " formal_plan_ref, plan_content_ref, plan_document_hash, context_pack_ref, context_pack_hash, "
                " target_plan_json, target_plan_hash, execution_receipt_ref, execution_receipt_hash, "
                " receipt_ref, receipt_hash, accepted_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'fp_1', 'pc_1', ?, 'cp_1', ?, '{}', ?, ?, ?, ?, ?, ?)",
                (
                    g_ref, f"req_{g_ref}", f"run_{g_ref}", f"att_{g_ref}", f"f_{g_ref}", f"sub_{g_ref}",
                    c_ref, quest_ref, h64, h64, h64, f"exec_{g_ref}", h64, f"rcpt_{g_ref}", h64, ts,
                ),
            )
        for idx, (g_ref, t_ref, ordinal) in enumerate([
            ("graph_1", "target_lazy_01", 0),
            ("graph_1", "target_lazy_02", 1),
            ("graph_2", "target_lazy_03", 0),
        ]):
            raw_conn.execute(
                "INSERT INTO rg_targets "
                "(target_ref, graph_ref, target_key, ordinal, spec_json, spec_hash, "
                " dependency_refs_json, dependency_refs_hash, receipt_ref, receipt_hash, accepted_at) "
                "VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)",
                (
                    t_ref, g_ref, f"k{idx}", ordinal, json.dumps({"title": f"Target {idx}"}),
                    h64, h64, f"trcpt_{idx}", h64, 10.0 + idx,
                ),
            )
        raw_conn.execute(
            "INSERT INTO rg_target_commits "
            "(commit_ref, target_ref, target_run_ref, evaluation_attempt_ref, target_spec_hash, "
            " closure_json, closure_hash, receipt_ref, receipt_hash, committed_at) "
            "VALUES ('tcommit_1', 'target_lazy_01', 'trun_1', NULL, ?, '{}', ?, 'tc_rcpt_1', ?, 15.0)",
            (h64, h64, h64),
        )
        raw_conn.commit()

    @dataclass
    class _StubQuestionWithReceipts:
        question_ref: str
        quest_ref: str
        content_ref: str
        content_hash: str
        content_receipt: dict
        confirmation_hash: str
        parent_question_ref: str | None = None

    q_obj = _StubQuestionWithReceipts(
        question_ref=q_ref,
        quest_ref=quest_ref,
        content_ref="rm_q_1",
        content_hash=h64,
        content_receipt={"issuer": "rm", "payload_hash": h64},
        confirmation_hash=h64,
    )
    stub_graph = SimpleNamespace(_database=db, query_question_history_by_ref=lambda ref: q_obj if ref == q_ref else None)
    stub_runtime = SimpleNamespace(
        verify_root_agent_runtime_scope=lambda **_kw: {"quest_ref": quest_ref}
    )
    server = SemanticMcpGateway(
        (question_history_operations(research_graph=stub_graph, agent_runtime=stub_runtime),)
    )
    channel, _ = server.issue_channel(
        run_ref="run_lazy", attempt_ref="att_lazy", root_session_ref="sess_lazy", fence_ref="fence_lazy",
        capability_binding_hash=h64, root_kind="idea", phase="initial", operation_ids=server.operation_ids,
    )

    def _call(req_id: int, arguments: dict):
        return server.dispatch(
            channel.token,
            {"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": QUESTION_HISTORY_OPERATION_ID, "arguments": arguments}},
        )

    card_calls: list[str] = []
    orig_proj = toc.project_target_outcome_card

    def _spy_proj(*args, **kwargs):
        card_calls.append(str(kwargs.get("target_ref") or ""))
        return orig_proj(*args, **kwargs)

    monkeypatch.setattr(toc, "project_target_outcome_card", _spy_proj)

    # 1) section="cycles" computes target_status_counts via batch status SQL with ZERO card projections & zero 64-hex!
    _, resp_cycles = _call(1, {"question_ref": q_ref})
    body_cycles = resp_cycles["result"]["structuredContent"]
    assert card_calls == [], f"section=cycles must not project target cards: {card_calls}"
    assert body_cycles["items"][0]["target_status_counts"]["committed"] == 1
    assert body_cycles["items"][0]["target_status_counts"]["pending"] == 1
    assert body_cycles["items"][1]["target_status_counts"]["pending"] == 1
    assert not re.search(r"\b[0-9a-f]{64}\b", json.dumps(body_cycles)), f"Leaked 64-hex in Branch 1: {body_cycles}"

    # 2) section="targets", limit=1 projects ONLY 1 card (not all 3)!
    _, resp_targets = _call(2, {"question_ref": q_ref, "section": "targets", "limit": 1})
    body_targets = resp_targets["result"]["structuredContent"]
    assert body_targets["total"] == 3
    assert len(body_targets["items"]) == 1
    assert len(card_calls) == 1, f"Expected lazy 1-card projection, got {card_calls}"

    # 3) Branch 2 also leaks zero 64-hex!
    _, resp_b2 = _call(3, {"question_ref": q_ref, "cycle_ref": c1, "limit": 1})
    body_b2 = resp_b2["result"]["structuredContent"]
    assert not re.search(r"\b[0-9a-f]{64}\b", json.dumps(body_b2)), f"Leaked 64-hex in Branch 2: {body_b2}"


def test_questions_page_reasoning_summary_and_ranked_query_revision(tmp_path) -> None:
    """Review #3 & #8: questions.page uses Reasoning conclusion for summary when summary_source=='reasoning', and query_revision binds 7-layer ranking."""
    from meta_research.errors import DomainRejected
    from meta_research.research_content import discover_questions
    from test_public_reasoning_stage import _confirm_deepfetch_quest, _reasoning_runtime, _DeterministicReasoningSkill
    from test_public_plan_stage import _DeterministicIdeaSkill, _DeterministicPlanSkill, _finish_idea_stage
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle

    runtime = _reasoning_runtime(
        tmp_path / "qpage-reasoning",
        reasoning_skill=_DeterministicReasoningSkill(),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_DeterministicPlanSkill(no_gap=True),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        for _ in range(16):
            if runtime.reasoning_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.reasoning_stage.process_once()
        assert runtime.reasoning_stage.query_current()["stage_commit"] is not None
        page = discover_questions(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest["quest_ref"],
        )
        card = page["items"][0]
        assert card["summary_source"] == "reasoning"
        assert card["latest_outcome_one_line"]
        assert card["summary"] == card["latest_outcome_one_line"]

        # Review #8: query_revision binds ranked ordering on non-empty query
        q_page = discover_questions(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest["quest_ref"],
            query=card["title"].split()[0],
            limit=1,
        )
        assert q_page["query_revision"].startswith("qrev_")
        # Passing same query_revision with same state succeeds
        q_page_again = discover_questions(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest["quest_ref"],
            query=card["title"].split()[0],
            offset=0,
            limit=1,
            query_revision=q_page["query_revision"],
        )
        assert q_page_again["items"][0]["question_ref"] == q_page["items"][0]["question_ref"]
    finally:
        runtime.close()
