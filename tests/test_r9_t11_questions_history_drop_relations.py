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
