"""Ticket #12a (Workstream A): Companion context/rg_overview, Writing 3-layer reachability,
research_notes.read companion authorization, 12,000-char self-repair, and writing_content Q4/Q5.
"""
from __future__ import annotations

from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError

import pytest
from sqlalchemy import text

from meta_research.accepted_materials import selected_material_path
from meta_research.companion import CodexCompanionAdapter
from meta_research.companion_writing import WritingMaterial, WritingRequest, writing_message
from meta_research.errors import ALL_ERROR_CODES
from meta_research.owners.common import canonical_json
from meta_research.quest_drafting import INTENT_REPLY_MAX_LENGTH, IntentTurnRequest
from meta_research.research_content import read_content
from meta_research.research_overview import ResearchOverviewReader
from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
from meta_research.writing_content import (
    ContentModelError,
    WritingBillableCallLedger,
    content_model_operation,
    generate,
)


_HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")


def _read_exact(runtime, quest_ref: str, reference: dict[str, object]) -> dict[str, object]:
    assert reference["operation_id"] == "research_memory.content.read"
    assert not _HEX64_RE.search(json.dumps(reference)), f"64-hex leaked in reader: {reference}"
    parts: list[str] = []
    offset = 0
    with runtime._database.read_snapshot():
        while True:
            page = read_content(
                runtime.owners.research_graph,
                runtime.owners.research_memory,
                quest_ref=quest_ref,
                **reference["arguments"],
                offset=offset,
                limit=16384,
            )
            parts.append(page["text"])
            offset = page["next_offset"]
            if offset is None:
                return json.loads("".join(parts))


# ---------------------------------------------------------------------------
# 1. Companion B1-25: evolved background, zero 64-hex, first-turn-only rg_overview
# ---------------------------------------------------------------------------


def test_companion_quest_context_reads_current_goal_background_and_strips_old_and_hex64(tmp_path):
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from meta_research.quest_goal import EvolutionDecision, ResearchRoot, WorkDecision, WorkHandle
    from test_public_quest_completion import (
        _CandidateCompletionReasoningSkill,
        _DeterministicDraftingAdapter as _CompletionDraftingAdapter,
        _DeterministicProbe as _CompletionProbe,
        _NoViableIdeaSkill,
        _accepted_candidate,
    )
    from test_research_datasets import _asset

    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "cmp-bg"),
        proposal_drafter=_CompletionDraftingAdapter(),
        intent_drafting_provider=_CompletionDraftingAdapter(),
        host_compute_probe=_CompletionProbe(),
        idea_skill_provider=_NoViableIdeaSkill(),
        reasoning_skill_provider=_CandidateCompletionReasoningSkill(),
    )
    try:
        quest, accepted, _reasoning_decision, _binding = _accepted_candidate(runtime)
        quest_ref = str(quest["quest_ref"])
        root_q = str(quest["question_ref"])
        human = runtime.owners.human_collaboration

        initial_ctx = human._companion_quest_context(
            scope_ref=f"quest:{quest_ref}",
            quest_ref=quest_ref,
        )
        assert "background" in initial_ctx["quest"]
        assert "background_and_initial_direction" not in initial_ctx["quest"]
        assert "draft_hash" not in initial_ctx["quest"]
        assert "receipt_ref" not in initial_ctx["quest"]
        if initial_ctx["current_question"] is not None:
            assert "parent_question_ref" not in initial_ctx["current_question"]
            assert "content_hash" not in initial_ctx["current_question"]
            assert "unknown_statement" not in initial_ctx["current_question"]

        run = accepted["run"]
        asset = _asset(runtime, content=b"Evidence justifying background update.")
        runtime.owners.research_graph.accept_asset_role(
            binding=asset,
            role="evidence",
            quest_ref=quest_ref,
            idempotency_key="t12a-bg-evidence-role",
        )
        with runtime._database.read() as conn:
            op_row = conn.execute(
                text(
                    "SELECT operation_ref FROM ar_stage_provider_invocations "
                    "WHERE run_ref=:run_ref AND phase='primary' "
                    "ORDER BY completed_at DESC, invocation_ref DESC LIMIT 1"
                ),
                {"run_ref": run["run_ref"]},
            ).first()
        assert op_row is not None
        author = ResearchRoot(
            kind="reasoning",
            run_ref=run["run_ref"],
            attempt_ref=run["attempt_ref"],
            root_session_ref=run["root_session_ref"],
            fence_ref=run["fence_ref"],
            runtime_binding_hash=run["runtime_binding_hash"],
            operation_ref=str(op_row.operation_ref),
        )

        def _evolve_bg(new_bg: str, effect_id: str) -> dict[str, object]:
            with runtime._database.fenced_write() as conn:
                direction_cut = runtime.owners.research_graph.freeze_quest_direction(
                    connection=conn,
                    quest_ref=quest_ref,
                    author=author,
                )
            conditions = direction_cut["conditions"]
            work = tuple(WorkHandle(**item) for item in direction_cut["work"]["items"])
            decision = EvolutionDecision(
                expected_revision=direction_cut["goal"]["goal_revision_ref"],
                conditions_basis=conditions["basis_ref"],
                work_basis=direction_cut["work"]["basis_ref"],
                cause={
                    "kind": "evidence",
                    "evidence": [{"source_ref": asset.asset_ref, "version_ref": asset.version_ref}],
                },
                replacement={
                    "goal": "Evolved goal text.",
                    "completion_criteria": "Evolved criteria.",
                    "background": new_bg,
                },
                criteria_review="aligned",
                judgment="Background updated.",
                conditions={
                    "runtime_conditions_ref": conditions["runtime_conditions"]["revision"],
                    "assessments": [
                        {
                            "condition_ref": item["condition_ref"],
                            "disposition": "preserved",
                            "explanation": "Preserved.",
                        }
                        for item in conditions["enduring"]
                    ],
                    "newly_identified": [],
                },
                arrangements=tuple(
                    WorkDecision(
                        kind="finish_stage_boundary",
                        work=item,
                        reason="Continue to boundary.",
                    )
                    for item in work
                ),
                following_direction="Continue with updated background.",
            )
            return runtime.owners.research_graph.evolve_quest_goal(
                author=author,
                quest_ref=quest_ref,
                direction_cut=direction_cut,
                effect_id=effect_id,
                decision=decision,
            )

        evolved = _evolve_bg("Fresh evolved background from revision 1.", "t12a-evolve-bg-1")
        ctx_after = human._companion_quest_context(
            scope_ref=f"quest:{quest_ref}",
            quest_ref=quest_ref,
        )
        assert ctx_after["quest"]["background"] == "Fresh evolved background from revision 1."
        assert ctx_after["quest"]["goal_revision_ref"] == evolved["goal"]["goal_revision_ref"]
        assert not _HEX64_RE.search(json.dumps(ctx_after["quest"]))

        # Evolving background to explicit "" must NOT fall back to stale initial draft!
        _evolve_bg("", "t12a-evolve-bg-empty")
        ctx_empty = human._companion_quest_context(
            scope_ref=f"quest:{quest_ref}",
            quest_ref=quest_ref,
        )
        assert ctx_empty["quest"]["background"] == ""

        # _companion_question_context also strips parent_question_ref / content_hash / receipts.
        q_row = runtime.owners.research_graph.query_question_by_ref(root_q)
        lc = runtime.owners.research_graph.query_question_lifecycle(root_q)
        q_ctx = human._resolve_companion_context(
            f"quest:{quest_ref}",
            view_context={
                "kind": "question",
                "quest_ref": quest_ref,
                "question_ref": root_q,
                "content_ref": q_row.content_ref,
                "content_hash": q_row.content_hash,
                "lifecycle_revision": lc["revision"],
            },
        )
        assert "parent_question_ref" not in q_ctx["question"]
        assert "content_hash" not in q_ctx["question"]
        assert "question_receipt_ref" not in q_ctx["question"]
        assert "content_receipt_ref" not in q_ctx["question"]
    finally:
        runtime.close()


def test_companion_rg_overview_compact_4_diffs_and_first_turn_only_injection(tmp_path):
    from test_public_manual_question_lifecycle import _accept_root_question, _build_runtime
    from test_quest_drafting_adapters import RecordingRunner

    runtime = _build_runtime(tmp_path / "cmp-rg-ov")
    try:
        quest_ref, root_q = _accept_root_question(runtime, "cmp-ov-seed")
        ov = build_rg_overview(
            runtime.owners.research_graph,
            quest_ref=quest_ref,
            current_question_ref=root_q,
            role="companion",
        )
        encoded = canonical_json(ov)
        assert len(encoded.encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES
        assert "quests_reader" in ov
        assert "goal_reader" not in ov
        assert "inbox_reader" not in ov
        assert "local_direct_search" not in ov
        assert "current_context.quest" in encoded
        assert "materials" in encoded and "本Quest" in encoded

        runner = RecordingRunner({"reply": "Short helpful reply.", "agent_proposal": None}, thread_id="cmp-thread-1")
        adapter = CodexCompanionAdapter(
            tmp_path / "provider",
            process_runner=runner,
        )
        from types import SimpleNamespace
        adapter._workspaces = SimpleNamespace(_rg=runtime.owners.research_graph)
        adapter._creation_workspace = lambda _req: None
        quest_ctx = runtime.owners.human_collaboration._companion_quest_context(
            scope_ref=f"quest:{quest_ref}",
            quest_ref=quest_ref,
        )
        # current_context MUST NOT carry rg_overview!
        assert "rg_overview" not in quest_ctx

        turn1_req = IntentTurnRequest(
            initialization_id=f"quest:{quest_ref}",
            draft_revision=0,
            draft_hash="b" * 64,
            draft={"interaction_kind": "conversation", "current_context": quest_ctx},
            message="Summarize current progress.",
            native_session_ref=None,
            creation_context_kind="companion_conversation",
            creation_context_ref=f"quest:{quest_ref}",
        )
        first = adapter.reply(turn1_req)
        turn1_prompt = runner.calls[0][1]
        assert "current_draft_hash=" not in turn1_prompt
        assert "b" * 64 not in turn1_prompt
        assert "\nrg_overview=" in turn1_prompt
        assert "quests_reader" in turn1_prompt

        # Continuation turn (native_session_ref is not None): MUST NOT re-inject rg_overview!
        second = adapter.reply(replace(turn1_req, native_session_ref=first.native_session_ref, message="Any details?"))
        turn2_prompt = runner.calls[1][1]
        assert "current_draft_hash=" not in turn2_prompt
        assert "rg_overview=" not in turn2_prompt
        assert second.native_session_ref == "cmp-thread-1"

        # Unbound companion conversation (no quest_ref): MUST omit rg_overview!
        unbound_req = IntentTurnRequest(
            initialization_id="workspace",
            draft_revision=0,
            draft_hash="c" * 64,
            draft={"interaction_kind": "conversation", "current_context": {"scope_ref": "workspace"}},
            message="Hello workspace.",
            native_session_ref=None,
            creation_context_kind="companion_conversation",
            creation_context_ref="workspace",
        )
        adapter.reply(unbound_req)
        turn3_prompt = runner.calls[2][1]
        assert "rg_overview=" not in turn3_prompt
        assert "current_draft_hash=" not in turn3_prompt
    finally:
        runtime.close()


def test_companion_12000_char_reply_runs_one_shot_targeted_self_repair_to_deliverables(tmp_path):
    from meta_research.quest_drafting import DraftingUnavailable

    import subprocess

    class SequenceRunner:
        def __init__(self, responses):
            self._responses = list(responses)
            self.calls = []

        def __call__(self, argv, input_text, timeout):
            self.calls.append((argv, input_text, timeout))
            payload = self._responses.pop(0)
            output_path = Path(argv[argv.index("--output-last-message") + 1])
            output_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            stdout = json.dumps({"type": "thread.started", "thread_id": "repair-thread"})
            return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    # Case 1: oversized first reply -> 1 targeted self-repair succeeds with deliverables summary.
    runner = SequenceRunner([
        {"reply": "A" * (INTENT_REPLY_MAX_LENGTH + 500), "agent_proposal": None},
        {"reply": "已将完整长稿写入 deliverables/report.md，以下为摘要。", "agent_proposal": None},
    ])
    adapter = CodexCompanionAdapter(tmp_path / "provider-ok", process_runner=runner)
    req = IntentTurnRequest(
        initialization_id="quest:q1",
        draft_revision=0,
        draft_hash="a" * 64,
        draft={"interaction_kind": "conversation", "current_context": {"scope_ref": "quest:q1"}},
        message="Write a very long full report.",
        native_session_ref=None,
        job_ref=None,
        creation_context_kind="companion_conversation",
    )
    res = adapter.reply(req)
    assert len(runner.calls) == 2
    assert "deliverables/" in runner.calls[1][1]
    assert "12,000" in runner.calls[1][1] or "12000" in runner.calls[1][1]
    assert res.reply == "已将完整长稿写入 deliverables/report.md，以下为摘要。"

    # Case 2: repair STILL exceeds 12,000 chars -> stops after 1 repair and raises DraftingUnavailable.
    runner_fail = SequenceRunner([
        {"reply": "B" * (INTENT_REPLY_MAX_LENGTH + 100), "agent_proposal": None},
        {"reply": "C" * (INTENT_REPLY_MAX_LENGTH + 50), "agent_proposal": None},
    ])
    adapter_fail = CodexCompanionAdapter(tmp_path / "provider-fail", process_runner=runner_fail)
    with pytest.raises(DraftingUnavailable, match="codex_intent_reply_invalid"):
        adapter_fail.reply(req)
    assert len(runner_fail.calls) == 2


# ---------------------------------------------------------------------------
# 2. Writing 3-layer reachability, zero 64-hex, accepted_materials short path,
#    and research_memory.research_notes.read companion authorization
# ---------------------------------------------------------------------------


def test_writing_material_strips_hex64_and_accepted_materials_uses_short_path(tmp_path):
    from test_research_datasets import _asset, _runtime

    runtime = _runtime(tmp_path / "wm-clean")
    try:
        asset = _asset(runtime, content=b"Clean writing material bytes.")
        ws = tmp_path / "workspace"
        ws.mkdir()

        # WritingMaterial allows omitting content_hash AND strips hashes from Agent payload.
        req = WritingRequest(
            requirements="Draft methods section.",
            materials=[WritingMaterial(version_ref=asset.version_ref, role="source")],
        )
        msg = writing_message(
            req,
            "Draft methods section.",
            runtime.owners.research_memory,
            science={"quest_ref": "q1"},
            workspace_root=ws,
            input_key="idemp-key-1",
        )
        task, _ = json.JSONDecoder().raw_decode(msg.split("写作任务（普通助手会话）：\n", 1)[1])
        item = task["materials"][0]
        assert item["version_ref"] == asset.version_ref
        assert item["role"] == "source"
        assert "content_hash" not in item
        assert "manifest_hash" not in item
        assert "source_receipt" not in item
        assert not _HEX64_RE.search(item["path"]), f"64-hex in path: {item['path']}"
        assert Path(item["path"]).read_bytes() == b"Clean writing material bytes."

        # Retry returns exact same deterministic short path.
        p2 = selected_material_path(
            runtime.owners.research_memory,
            asset,
            ws,
            "idemp-key-1",
            directory="writing-inputs",
            error_prefix="writing_input",
        )
        assert str(p2) == item["path"]
    finally:
        runtime.close()


def test_writing_context_three_layer_multi_question_multi_cycle_and_target_metrics(tmp_path):
    from test_formal_run_snapshots import _scenario
    from test_stage_resource_handoff import _accept

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        bundle_req = runtime.bundle_stage.query_current()["stage_run_request"]
        graph = runtime.owners.research_graph.query_target_graph(bundle_req["request_ref"])
        quest_ref = graph.quest_ref
        req_obj = runtime.owners.advancement_engine.query_stage_request_by_ref(bundle_req["request_ref"])
        q1_ref = req_obj.accepted_question.question_ref

        # Create a real second Question via public manual question creation API!
        from test_public_manual_question_lifecycle import _confirm_waived_manual_question

        seeded2 = _confirm_waived_manual_question(
            runtime.owners.human_collaboration,
            quest_ref=quest_ref,
            parent_question_ref=q1_ref,
            key_prefix="t12a-writing-q2",
        )
        for _ in range(8):
            runtime.owners.human_collaboration.reconcile_once()
            current_m = runtime.owners.human_collaboration.query_manual_question_creation(seeded2["context_ref"])
            if current_m.get("question_anchor") is not None:
                break
        q2_ref = runtime.owners.human_collaboration.query_manual_question_creation(
            seeded2["context_ref"]
        )["question_anchor"]["question_ref"]

        ctx = ResearchOverviewReader(
            runtime.owners.research_graph,
            runtime.owners.advancement_engine,
            runtime.owners.research_memory,
            runtime.owners.agent_runtime,
        ).writing_context(quest_ref)

        # L1: ALL Questions with 5 fields + Cycle directory + exact readers
        assert "background" in ctx
        q_by_ref = {item["question_ref"]: item for item in ctx["questions"]}
        assert {q1_ref, q2_ref} <= set(q_by_ref)
        for field in ("title", "objective", "completion_criteria", "background", "scope_and_constraints"):
            assert field in q_by_ref[q2_ref]
        assert q_by_ref[q2_ref]["title"]
        assert q_by_ref[q1_ref]["history_reader"]["operation_id"] == "research_graph.question_history.read"
        assert q_by_ref[q1_ref]["research_notes_reader"]["operation_id"] == "research_memory.research_notes.read"
        assert ctx["cycles"]["items"]
        assert ctx["readers"]["research_notes"]["operation_id"] == "research_memory.research_notes.read"

        # L2: includes Idea + Plan + Target raw metrics via TargetOutcomeCard (zero 64-hex in readers!)
        stages_present = {art["stage"] for art in ctx["scientific_artifacts"]}
        assert {"idea", "plan"} <= stages_present
        for art in ctx["scientific_artifacts"]:
            if "reader" in art:
                assert not _HEX64_RE.search(json.dumps(art["reader"])), f"64-hex in artifact reader: {art['reader']}"
                # Verify L3 exact reader actually works without 64-hex version_ref!
                loaded = _read_exact(runtime, quest_ref, art["reader"])
                assert isinstance(loaded, dict)
        assert ctx["target_outcomes"], "Target raw metrics must be included in L2"
        target_card = next(item for item in ctx["target_outcomes"] if item["target_ref"] == handle.target_ref)
        assert target_card["status"] == "committed"
        assert target_card["runs"]
        assert "candidates" not in target_card
    finally:
        runtime.close()


def test_companion_can_read_research_notes_with_question_ref_and_source_quest_ref(tmp_path):
    from test_formal_run_snapshots import _scenario
    from test_stage_resource_handoff import _accept
    from test_dataset_effect_scope_recovery import _scope
    from test_root_workspace import _accepted, _call, _channel, _external_context

    assert "research_memory.research_notes.read" in ROOT_ROLE_OPERATION_DELTAS["companion"]

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path)
    try:
        _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        bundle_req = runtime.bundle_stage.query_current()["stage_run_request"]
        graph = runtime.owners.research_graph.query_target_graph(bundle_req["request_ref"])
        source_quest = graph.quest_ref
        req_obj = runtime.owners.advancement_engine.query_stage_request_by_ref(bundle_req["request_ref"])
        source_question = req_obj.accepted_question.question_ref

        # Same-Quest companion read with explicit question_ref and omitted question_ref.
        same_scope = _scope(runtime, quest_ref=source_quest, run_ref="cmp-notes-same", root_ref="cmp-root-same")
        same_channel = _channel(runtime, _external_context(same_scope))
        listed = _accepted(
            _call(
                runtime,
                same_channel,
                "research_memory.research_notes.read",
                source="research_notes",
                question_ref=source_question,
            )
        )
        assert "context_pack_hash" not in listed
        catalog = json.loads(listed["text"])
        assert catalog["items"], "Expected finalized target research notes"
        assert not _HEX64_RE.search(listed["text"]), f"64-hex leaked in companion research_notes: {listed['text']}"

        note_ver = catalog["items"][0]["version_ref"]
        body_page = _accepted(
            _call(
                runtime,
                same_channel,
                "research_memory.research_notes.read",
                source="research_note_body",
                source_ref=note_ver,
                question_ref=source_question,
            )
        )
        assert "body" in json.loads(body_page["text"])

        # Cross-Quest authorized companion read via source_quest_ref.
        other_scope = _scope(runtime, quest_ref="other-active-quest", run_ref="cmp-notes-cross", root_ref="cmp-root-cross")
        other_channel = _channel(runtime, _external_context(other_scope))
        cross_listed = _accepted(
            _call(
                runtime,
                other_channel,
                "research_memory.research_notes.read",
                source="research_notes",
                source_quest_ref=source_quest,
            )
        )
        cross_catalog = json.loads(cross_listed["text"])
        assert any(item["version_ref"] == note_ver for item in cross_catalog["items"])

        # Cross-Quest unauthorized source_quest_ref MUST fail cleanly.
        denied = _call(
            runtime,
            other_channel,
            "research_memory.research_notes.read",
            source="research_notes",
            source_quest_ref="unauthorized-quest-999",
        )
        assert denied.get("isError") is True
        assert "content_quest_not_authorized" in str(denied)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 3. writing_content.py Q4 / Q5 / B1-26
# ---------------------------------------------------------------------------


def _env_with_model(tmp_path: Path, protocol: str = "anthropic_messages") -> dict[str, str]:
    cfg = tmp_path / "models.json"
    cfg.write_text(
        json.dumps(
            {
                "selected": {
                    "endpoint": "https://writer.example/v1/messages",
                    "model": "writer-pro",
                    "protocol": protocol,
                    "api_key_env": "WRITER_SECRET",
                }
            }
        ),
        encoding="utf-8",
    )
    return {"META_RESEARCH_CONTENT_MODELS": str(cfg), "WRITER_SECRET": "sk-top-secret-123"}


def test_writing_content_skips_anthropic_thinking_and_redacted_thinking_blocks(tmp_path):
    env = _env_with_model(tmp_path, protocol="anthropic_messages")
    payload = {
        "stop_reason": "end_turn",
        "content": [
            {"type": "thinking", "thinking": "internal chain of thought"},
            {"type": "redacted_thinking", "data": "opaque"},
            {"type": "text", "text": "Clean final draft paragraph."},
        ],
    }
    text_out = generate(
        "selected",
        {"messages": [{"role": "user", "content": "Draft section 1."}]},
        environment=env,
        opener=lambda req, *, timeout: BytesIO(json.dumps(payload).encode("utf-8")),
    )
    assert text_out == "Clean final draft paragraph."


@pytest.mark.parametrize(
    "protocol, body",
    [
        ("anthropic_messages", {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Half sentence"}]}),
        ("openai_chat_completions", {"choices": [{"finish_reason": "length", "message": {"content": "Half sentence"}}]}),
        (
            "openai_responses",
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "Half sentence"}]}],
            },
        ),
    ],
)
def test_writing_content_classifies_three_protocol_output_truncated_without_19th_error_code(tmp_path, protocol, body):
    assert len(ALL_ERROR_CODES) == 18
    assert "output_truncated" not in ALL_ERROR_CODES

    env = _env_with_model(tmp_path, protocol=protocol)
    calls: list[int] = []

    def opener(req, *, timeout):
        calls.append(1)
        return BytesIO(json.dumps(body).encode("utf-8"))

    with pytest.raises(ContentModelError) as exc:
        generate(
            "selected",
            {"messages": [{"role": "user", "content": "Write full paper."}]},
            environment=env,
            opener=opener,
        )
    assert len(calls) == 1
    assert exc.value.details["reason_code"] == "output_truncated"
    assert "Half sentence" not in json.dumps(exc.value.details)


@pytest.mark.parametrize(
    "status_code, error_body, expected_reason",
    [
        (413, b'{"error":{"message":"payload too large"}}', "context_overflow"),
        (
            400,
            b'{"error":{"code":"context_length_exceeded","message":"maximum context length is 128000 tokens"}}',
            "context_overflow",
        ),
        (
            400,
            b'{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 210000 tokens > 200000 maximum"}}',
            "context_overflow",
        ),
        (
            400,
            b'{"error":{"code":"invalid_request","message":"unknown parameter foo"}}',
            "request_rejected",
        ),
    ],
)
def test_writing_content_distinguishes_context_overflow_from_regular_400_with_zero_auto_retry(
    tmp_path, status_code, error_body, expected_reason
):
    env = _env_with_model(tmp_path, protocol="openai_chat_completions")
    calls: list[int] = []

    def opener(req, *, timeout):
        calls.append(1)
        raise HTTPError(req.full_url, status_code, "Bad Request", {}, BytesIO(error_body))

    with pytest.raises(ContentModelError) as exc:
        generate(
            "selected",
            {"messages": [{"role": "user", "content": "Very large prompt."}]},
            environment=env,
            opener=opener,
        )
    assert len(calls) == 1, "System must NEVER auto-shrink and retry on context_overflow!"
    assert exc.value.details["reason_code"] == expected_reason
    assert exc.value.details["http_status"] == status_code
    assert "sk-top-secret-123" not in json.dumps(exc.value.details)
    assert "unknown parameter foo" not in json.dumps(exc.value.details)


def test_writing_content_does_not_swallow_native_attribute_error(tmp_path):
    env = _env_with_model(tmp_path, protocol="openai_chat_completions")

    def broken_opener(req, *, timeout):
        raise AttributeError("synthetic native bug must propagate")

    with pytest.raises(AttributeError, match="synthetic native bug must propagate"):
        generate(
            "selected",
            {"messages": [{"role": "user", "content": "Trigger native bug."}]},
            environment=env,
            opener=broken_opener,
        )


def test_writing_content_precall_billable_ledger_blocks_blind_replay_across_restart(tmp_path, monkeypatch):
    from meta_research.semantic_mcp import SemanticCallContext, SemanticMcpGateway

    env = _env_with_model(tmp_path, protocol="openai_chat_completions")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    ledger_path = tmp_path / "writing-billable-calls.sqlite3"
    ledger1 = WritingBillableCallLedger(ledger_path)

    class _FakeAR:
        def verify_root_agent_runtime_scope(self, **_kwargs):
            return {"quest_ref": "quest_123"}

    op = content_model_operation(_FakeAR(), billable_ledger=ledger1)
    assert op.external_billable is True

    calls: list[int] = []

    def timeout_opener(req, *, timeout):
        calls.append(1)
        raise URLError(TimeoutError("network timed out after send"))

    monkeypatch.setattr("meta_research.writing_content._open_content_model", timeout_opener)

    gw1 = SemanticMcpGateway((op,))
    token1, _ = gw1.issue_channel(
        run_ref="run-1",
        attempt_ref="att-1",
        root_session_ref="sess-persist-1",
        fence_ref="fence-1",
        capability_binding_hash="a" * 64,
        root_kind="target",
        phase="target_root",
        operation_ids=("assistant.content.generate",),
    )
    req_args = {"config_ref": "selected", "messages": [{"role": "user", "content": "Paid section draft."}]}
    _, resp1 = gw1.dispatch(
        token1.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "assistant.content.generate", "arguments": req_args}},
    )
    err1 = resp1["result"]
    assert err1["isError"] is True
    assert err1["structuredContent"]["details"]["reason_code"] == "timeout"
    assert err1["structuredContent"]["details"]["effect_status"] == "unknown"
    assert err1["structuredContent"]["details"]["owner"] == "system"
    assert "reconcile_reader" not in err1["structuredContent"]["details"]
    assert len(calls) == 1

    # Simulate process restart: brand new ledger instance on same SQLite file + brand new gateway!
    ledger2 = WritingBillableCallLedger(ledger_path)
    op2 = content_model_operation(_FakeAR(), billable_ledger=ledger2)
    gw2 = SemanticMcpGateway((op2,))
    token2, _ = gw2.issue_channel(
        run_ref="run-2",
        attempt_ref="att-2",
        root_session_ref="sess-persist-1",
        fence_ref="fence-2",
        capability_binding_hash="a" * 64,
        root_kind="target",
        phase="target_root",
        operation_ids=("assistant.content.generate",),
    )
    _, resp2 = gw2.dispatch(
        token2.token,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "assistant.content.generate", "arguments": req_args}},
    )
    err2 = resp2["result"]
    assert err2["isError"] is True
    assert err2["structuredContent"]["details"]["effect_status"] == "unknown"
    assert err2["structuredContent"]["details"]["owner"] == "system"
    assert "reconcile_reader" not in err2["structuredContent"]["details"]
    assert len(calls) == 1, "Restart MUST NOT blindly re-dispatch an unresolved billable call!"
