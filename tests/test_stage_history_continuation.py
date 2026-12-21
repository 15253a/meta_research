"""Stage reader continuation retains the RG question-history query contract."""
from types import SimpleNamespace

from sqlalchemy import text

from meta_research.owners.common import canonical_json
from meta_research.historical_research import QUESTION_HISTORY_OPERATION_ID, question_history_operations
from meta_research.semantic_mcp import SemanticMcpGateway
from test_public_reasoning_stage import _DeterministicReasoningSkill, _confirm_deepfetch_quest, _reasoning_runtime


def test_stage_history_reader_continues_and_rejects_changed_owner_revision(tmp_path):
    runtime = _reasoning_runtime(tmp_path / "history", reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest = _confirm_deepfetch_quest(runtime)
        with runtime._database.write() as connection:
            existing = connection.execute(
                text(
                    "SELECT quest_ref, question_ref, question_receipt_ref, question_receipt_hash, "
                    "cycle_position_json, created_at FROM ae_cycles WHERE cycle_ref = :cycle_ref"
                ),
                {"cycle_ref": quest["cycle_ref"]},
            ).mappings().one()
            for index in range(1, 13):
                connection.execute(
                    text(
                        "INSERT INTO ae_cycles (cycle_ref, quest_ref, question_ref, "
                        "question_receipt_ref, question_receipt_hash, stage, status, "
                        "cycle_position_json, created_at, updated_at) VALUES "
                        "(:cycle_ref, :quest_ref, :question_ref, :receipt_ref, :receipt_hash, "
                        "'idea', 'closed', :pos, :ts, :ts)"
                    ),
                    {
                        "cycle_ref": f"cycle_hist_{index:02d}",
                        "quest_ref": existing["quest_ref"],
                        "question_ref": existing["question_ref"],
                        "receipt_ref": existing["question_receipt_ref"],
                        "receipt_hash": existing["question_receipt_hash"],
                        "pos": canonical_json({"question_cycle_index": index + 1}),
                        "ts": float(existing["created_at"]) - index,
                    },
                )
        agent = SimpleNamespace(
            verify_root_agent_runtime_scope=lambda **_kwargs: {"quest_ref": quest["quest_ref"]}
        )
        operation = question_history_operations(
            research_graph=runtime.owners.research_graph,
            agent_runtime=agent,
            research_memory=runtime.owners.research_memory,
        )
        gateway = SemanticMcpGateway((operation,))
        channel, _ = gateway.issue_channel(
            run_ref="run", attempt_ref="attempt", root_session_ref="root",
            fence_ref="fence", capability_binding_hash="a" * 64, root_kind="idea",
            phase="primary", operation_ids=(QUESTION_HISTORY_OPERATION_ID,),
        )

        def call(**extra):
            status, response = gateway.dispatch(
                channel.token,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": QUESTION_HISTORY_OPERATION_ID,
                        "arguments": {"question_ref": quest["question_ref"], **extra},
                    },
                },
            )
            assert status == 200
            return response["result"]

        first = call(limit=12)
        assert first["isError"] is False, first
        page1 = first["structuredContent"]
        assert len(page1["items"]) == 12
        assert page1["next_offset"] == 12
        second_args = {"offset": page1["next_offset"], "limit": 12, "query_revision": page1["query_revision"]}
        second = call(**second_args)
        assert second["isError"] is False, second
        page2 = second["structuredContent"]
        assert len(page2["items"]) == 1
        assert page2["next_offset"] is None
        continued_no_rev = call(offset=12, limit=12)
        assert continued_no_rev["isError"] is False

        with runtime._database.write() as connection:
            connection.execute(
                text(
                    "INSERT INTO ae_cycles (cycle_ref, quest_ref, question_ref, "
                    "question_receipt_ref, question_receipt_hash, stage, status, "
                    "cycle_position_json, created_at, updated_at) VALUES "
                    "('cycle_hist_new', :quest_ref, :question_ref, :receipt_ref, :receipt_hash, "
                    "'idea', 'closed', :pos, :ts, :ts)"
                ),
                {
                    "quest_ref": existing["quest_ref"],
                    "question_ref": existing["question_ref"],
                    "receipt_ref": existing["question_receipt_ref"],
                    "receipt_hash": existing["question_receipt_hash"],
                    "pos": canonical_json({"question_cycle_index": 99}),
                    "ts": float(existing["created_at"]) - 99,
                },
            )
        changed = call(**second_args)
        assert changed["isError"] is True
        assert changed["structuredContent"]["code"] == "precondition.failed"
        assert "query_revision" in changed["structuredContent"]["message"]
    finally:
        runtime.close()
