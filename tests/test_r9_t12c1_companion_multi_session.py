"""L1 integration tests for Ticket #12c-1:
Companion / P4 Writing multi-session parallel execution, /side read-only thread,
engine-agnostic init seam, shared workspace input isolation, and native cleanup.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sqlite3
import threading
from threading import Barrier, Event, Lock
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.accepted_materials import selected_material_path
from meta_research.companion import CodexCompanionAdapter
from meta_research.migration import upgrade_database
from meta_research.native_session_cleanup import NativeSessionCleanup
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.quest_drafting import IntentTurnResult
from test_public_human_collaboration_web import _authenticated_client
from test_public_manual_question_lifecycle import (
    DeterministicDraftingAdapter,
    _accept_root_question,
    _build_runtime,
)
from test_root_workspace import _accepted, _call, _channel, _external_context

HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")


def _assert_no_64hex(value: object, path: str = "$") -> None:
    if isinstance(value, str):
        assert not HEX64_RE.search(value), f"64-hex leaked at {path}: {value!r}"
    elif isinstance(value, dict):
        for k, v in value.items():
            assert not HEX64_RE.search(str(k)), f"64-hex key at {path}.{k}"
            _assert_no_64hex(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _assert_no_64hex(item, f"{path}[{i}]")


def test_clean_db_migration_0105_single_head_and_foreign_keys(tmp_path):
    from migration_support import schema_head

    db_path = tmp_path / "clean.sqlite3"
    upgrade_database(db_path)
    con = sqlite3.connect(db_path)
    try:
        heads = [row[0] for row in con.execute("SELECT version_num FROM alembic_version").fetchall()]
        assert heads == [schema_head()]
        fk_violations = con.execute("PRAGMA foreign_key_check").fetchall()
        assert fk_violations == []
        cols = {
            row[1]
            for row in con.execute("PRAGMA table_info(hc_companion_sessions)").fetchall()
        }
        assert {
            "session_kind",
            "title",
            "is_primary",
            "parent_session_ref",
            "forked_from_session_ref",
            "writing_config_json",
        } <= cols
        indexes = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='hc_companion_sessions'"
            ).fetchall()
        }
        assert "ux_hc_companion_primary_per_scope" in indexes
        assert "ux_hc_companion_active_side_per_parent" in indexes
    finally:
        con.close()


def test_multi_session_parallel_execution_zero_cross_session_busy_and_single_session_fifo(tmp_path):
    """Distinct sessions in the same Quest execute concurrently with zero
    companion_session_busy; turns within one session stay strictly FIFO.
    """
    two_parallel = Barrier(2, timeout=10)
    entered_sessions: list[str] = []
    order_by_session: dict[str, list[str]] = {}
    in_flight_by_session: dict[str, int] = {}
    overlap_detected = False
    state_lock = Lock()

    class ParallelBarrierProvider(DeterministicDraftingAdapter):
        def __init__(self) -> None:
            super().__init__()
            self._counter = 0

        def reply(self, request):
            nonlocal overlap_detected
            sess = request.root_session_ref or "unknown"
            with state_lock:
                self._counter += 1
                seq = self._counter
                cur = in_flight_by_session.get(sess, 0) + 1
                in_flight_by_session[sess] = cur
                if cur > 1:
                    overlap_detected = True
                entered_sessions.append(sess)
                order_by_session.setdefault(sess, []).append(request.message)
            try:
                if "PARALLEL_BARRIER" in request.message:
                    two_parallel.wait()
                return IntentTurnResult(
                    reply=f"Reply[{sess}]: {request.message[:60]}",
                    native_session_ref=request.native_session_ref or f"native-{sess}-{seq}",
                    adapter_kind="parallel_test_provider",
                )
            finally:
                with state_lock:
                    in_flight_by_session[sess] -= 1

    provider = ParallelBarrierProvider()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "parallel-multi-session")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration

        # 1. Create a second assistant session and two writing sessions via HTTP.
        r_a2 = client.post(
            "/api/v1/companion/sessions",
            json={"scope_ref": scope, "session_kind": "assistant", "title": "辅助调研"},
            headers={**headers, "Idempotency-Key": "create-a2"},
        )
        assert r_a2.status_code == 201, r_a2.text
        a2_ref = r_a2.json()["session_ref"]
        _assert_no_64hex(r_a2.json())

        r_w1 = client.post(
            "/api/v1/companion/sessions",
            json={"scope_ref": scope, "session_kind": "writing", "title": "主论文"},
            headers={**headers, "Idempotency-Key": "create-w1"},
        )
        assert r_w1.status_code == 201, r_w1.text
        w1_ref = r_w1.json()["session_ref"]

        r_w2 = client.post(
            "/api/v1/companion/sessions",
            json={"scope_ref": scope, "session_kind": "writing", "title": "答辩 PPT"},
            headers={**headers, "Idempotency-Key": "create-w2"},
        )
        assert r_w2.status_code == 201, r_w2.text
        w2_ref = r_w2.json()["session_ref"]

        # 2. Enqueue turns across distinct sessions simultaneously — zero companion_session_busy.
        t_a2_1 = client.post(
            "/api/v1/companion/messages",
            json={"scope_ref": scope, "session_ref": a2_ref, "message": "PARALLEL_BARRIER assistant turn 1"},
            headers={**headers, "Idempotency-Key": "msg-a2-1"},
        )
        assert t_a2_1.status_code == 202, t_a2_1.text
        t_a2_2 = client.post(
            "/api/v1/companion/messages",
            json={"scope_ref": scope, "session_ref": a2_ref, "message": "FIFO assistant turn 2"},
            headers={**headers, "Idempotency-Key": "msg-a2-2"},
        )
        assert t_a2_2.status_code == 202, t_a2_2.text
        t_w1 = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "session_ref": w1_ref,
                "message": "PARALLEL_BARRIER write paper",
                "writing_request": {
                    "document_type": "paper",
                    "requirements": "Draft paper section 1",
                },
            },
            headers={**headers, "Idempotency-Key": "msg-w1-1"},
        )
        assert t_w1.status_code == 202, t_w1.text

        # While a2 & w1 have queued/processing work, creating & sending on w2 never hits busy!
        t_w2 = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "session_ref": w2_ref,
                "message": "Write slides outline",
                "writing_request": {
                    "document_type": "presentation",
                    "requirements": "Draft slide deck",
                },
            },
            headers={**headers, "Idempotency-Key": "msg-w2-1"},
        )
        assert t_w2.status_code == 202, t_w2.text

        # Single-session /new rejects ONLY the busy session, NOT an idle sibling session.
        busy_switch = client.post(
            "/api/v1/companion/sessions/new",
            json={"scope_ref": scope, "session_ref": a2_ref},
            headers={**headers, "Idempotency-Key": "switch-a2-busy"},
        )
        assert busy_switch.status_code == 409
        assert busy_switch.json()["detail"]["code"] == "companion_session_busy"

        primary_ref = human.query_companion(scope)["session_ref"]
        idle_switch = client.post(
            "/api/v1/companion/sessions/new",
            json={"scope_ref": scope, "session_ref": primary_ref},
            headers={**headers, "Idempotency-Key": "switch-primary-idle"},
        )
        assert idle_switch.status_code == 200, idle_switch.text

        # 3. Execute two worker threads simultaneously: Barrier proves genuine cross-session parallelism!
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(human.process_companion_once)
            f2 = pool.submit(human.process_companion_once)
            assert f1.result(timeout=15) is True
            assert f2.result(timeout=15) is True

        # Drain remaining turns.
        while human.process_companion_once():
            pass

        assert not overlap_detected, "Turns within the same session overlapped!"
        assert order_by_session[a2_ref] == [
            "PARALLEL_BARRIER assistant turn 1",
            "FIFO assistant turn 2",
        ]
        # Verify distinct sessions got distinct native_session_refs and did not cross wires.
        sessions_resp = client.get(
            "/api/v1/companion/sessions",
            params={"scope_ref": scope, "kind": "all"},
            headers=headers,
        )
        assert sessions_resp.status_code == 200, sessions_resp.text
        by_ref = {s["session_ref"]: s for s in sessions_resp.json()["sessions"]}
        assert by_ref[a2_ref]["native_session_ref"] != by_ref[w1_ref]["native_session_ref"]
        assert by_ref[w1_ref]["native_session_ref"] != by_ref[w2_ref]["native_session_ref"]
    finally:
        client.close()
        runtime.close()


def test_multi_session_isolation_model_rekey_rename_archive_and_bounded_paging(tmp_path):
    provider = DeterministicDraftingAdapter()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "isolation-rekey")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration

        # Provision two separate external writing keys for two writing sessions.
        cred_a = client.post(
            "/api/v1/companion/content-credentials",
            json={
                "scope_ref": scope,
                "endpoint": "https://model-a.example/v1/responses",
                "model": "writer-a",
                "api_key": "secret-key-a",
            },
            headers=headers,
        )
        assert cred_a.status_code == 201
        key_a = cred_a.json()["api_key_ref"]

        cred_b = client.post(
            "/api/v1/companion/content-credentials",
            json={
                "scope_ref": scope,
                "endpoint": "https://model-b.example/v1/chat/completions",
                "model": "writer-b",
                "api_key": "secret-key-b",
            },
            headers=headers,
        )
        assert cred_b.status_code == 201
        key_b = cred_b.json()["api_key_ref"]

        # Launch two parallel writing sessions with different external models.
        turn_a = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "message": "Write paper A",
                "writing_request": {
                    "document_type": "paper",
                    "requirements": "Use writer A",
                    "model": {
                        "kind": "task_api",
                        "endpoint": "https://model-a.example/v1/responses",
                        "model": "writer-a",
                        "protocol": "openai_responses",
                        "api_key_ref": key_a,
                    },
                },
            },
            headers={**headers, "Idempotency-Key": "launch-a"},
        )
        assert turn_a.status_code == 202, turn_a.text
        sess_a = turn_a.json()["session_ref"]

        turn_b = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "message": "Write report B",
                "writing_request": {
                    "document_type": "report",
                    "requirements": "Use writer B",
                    "model": {
                        "kind": "task_api",
                        "endpoint": "https://model-b.example/v1/chat/completions",
                        "model": "writer-b",
                        "protocol": "openai_chat_completions",
                        "api_key_ref": key_b,
                    },
                },
            },
            headers={**headers, "Idempotency-Key": "launch-b"},
        )
        assert turn_b.status_code == 202, turn_b.text
        sess_b = turn_b.json()["session_ref"]
        assert sess_a != sess_b

        assert human.query_companion_writing_model(turn_a.json()["interaction_ref"])["model"] == "writer-a"
        assert human.query_companion_writing_model(turn_b.json()["interaction_ref"])["model"] == "writer-b"

        # Session-scoped credential check prevents cross-session key hijacking.
        assert human.has_companion_writing_credential_binding(
            scope, key_a, "https://model-a.example/v1/responses", "writer-a", session_ref=sess_a
        )
        assert not human.has_companion_writing_credential_binding(
            scope, key_a, "https://model-a.example/v1/responses", "writer-a", session_ref=sess_b
        )
        wrong_rekey = client.post(
            "/api/v1/companion/content-credentials",
            json={
                "scope_ref": scope,
                "session_ref": sess_b,
                "endpoint": "https://model-a.example/v1/responses",
                "model": "writer-a",
                "api_key": "rotated-secret",
                "api_key_ref": key_a,
            },
            headers=headers,
        )
        assert wrong_rekey.status_code == 422

        right_rekey = client.post(
            "/api/v1/companion/content-credentials",
            json={
                "scope_ref": scope,
                "session_ref": sess_a,
                "endpoint": "https://model-a.example/v1/responses",
                "model": "writer-a",
                "api_key": "rotated-secret-a",
                "api_key_ref": key_a,
            },
            headers=headers,
        )
        assert right_rekey.status_code == 201
        assert "rotated-secret-a" not in right_rekey.text

        # Drain & test rename + bounded pagination + archive.
        while human.process_companion_once():
            pass
        for idx in range(4):
            r = client.post(
                "/api/v1/companion/messages",
                json={"scope_ref": scope, "session_ref": sess_a, "message": f"Followup {idx}"},
                headers={**headers, "Idempotency-Key": f"fu-a-{idx}"},
            )
            assert r.status_code == 202
        while human.process_companion_once():
            pass

        renamed = client.patch(
            f"/api/v1/companion/sessions/{sess_a}",
            json={"scope_ref": scope, "title": "ICML 主稿"},
            headers=headers,
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "ICML 主稿"
        assert renamed.json()["writing_config"]["model"]["model"] == "writer-a"
        _assert_no_64hex(renamed.json())

        page1 = client.get(
            f"/api/v1/companion/sessions/{sess_a}/messages",
            params={"scope_ref": scope, "limit": 2},
            headers=headers,
        )
        assert page1.status_code == 200, page1.text
        p1 = page1.json()
        assert len(p1["turns"]) == 2
        assert p1["has_more"] is True
        assert p1["next_before_ordinal"] is not None

        page2 = client.get(
            f"/api/v1/companion/sessions/{sess_a}/messages",
            params={"scope_ref": scope, "limit": 2, "before_ordinal": p1["next_before_ordinal"]},
            headers=headers,
        )
        assert page2.status_code == 200
        assert len(page2.json()["turns"]) == 2
        assert {t["ordinal"] for t in p1["turns"]}.isdisjoint({t["ordinal"] for t in page2.json()["turns"]})

        archived = client.patch(
            f"/api/v1/companion/sessions/{sess_b}",
            json={"scope_ref": scope, "status": "closed"},
            headers=headers,
        )
        assert archived.status_code == 200
        assert archived.json()["status"] == "closed"
        open_list = client.get(
            "/api/v1/companion/sessions",
            params={"scope_ref": scope, "kind": "writing"},
            headers=headers,
        ).json()["sessions"]
        assert [s["session_ref"] for s in open_list] == [sess_a]
    finally:
        client.close()
        runtime.close()


def test_shared_workspace_concurrent_writing_inputs_isolated_and_deepfetch_intact(tmp_path):
    provider = DeterministicDraftingAdapter()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "shared-ws-inputs")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration

        # Intake an asset into RM so both writing sessions mount the same version.
        sample = tmp_path / "evidence.md"
        sample.write_text("# Evidence\nAccuracy = 0.9120\n", encoding="utf-8")
        intake = runtime.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="evidence.md",
                content=sample.read_bytes(),
            ),
            idempotency_key="intake-shared-evidence",
        )
        assert intake.status == "accepted", intake.failure_code
        asset = intake.asset

        # Verify DeepFetch helper signature still works unchanged.
        df_ws = tmp_path / "df-ws"
        df_ws.mkdir()
        df_path = selected_material_path(
            runtime.owners.research_memory,
            asset,
            df_ws,
            "df-req-1",
            directory="provided-materials",
            error_prefix="deepfetch_input",
        )
        assert df_path.read_text(encoding="utf-8") == "# Evidence\nAccuracy = 0.9120\n"

        w1 = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "message": "Draft paper",
                "writing_request": {
                    "document_type": "paper",
                    "requirements": "Paper draft",
                    "materials": [{"version_ref": asset.version_ref, "role": "source"}],
                },
            },
            headers={**headers, "Idempotency-Key": "ws-w1"},
        )
        assert w1.status_code == 202, w1.text
        w2 = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "message": "Draft slides",
                "writing_request": {
                    "document_type": "presentation",
                    "requirements": "Slides draft",
                    "materials": [{"version_ref": asset.version_ref, "role": "source"}],
                },
            },
            headers={**headers, "Idempotency-Key": "ws-w2"},
        )
        assert w2.status_code == 202, w2.text
        s1_ref = w1.json()["session_ref"]
        s2_ref = w2.json()["session_ref"]
        assert s1_ref != s2_ref

        # Both share the exact same persistent Quest workspace directory.
        b1 = runtime.root_workspaces.bind_companion_session(scope, s1_ref)
        b2 = runtime.root_workspaces.bind_companion_session(scope, s2_ref)
        assert b1.location.workspace_ref == b2.location.workspace_ref
        assert b1.directory == b2.directory

        # T0 lightweight snapshots bind exact read-only ReaderRef pointers without pre-copying to writing-inputs/!
        task1 = json.loads(w1.json()["message"].split("写作任务（普通助手会话）：\n")[1].split("\n使用共用")[0])
        task2 = json.loads(w2.json()["message"].split("写作任务（普通助手会话）：\n")[1].split("\n使用共用")[0])
        assert not (b1.directory / "writing-inputs").exists()
        assert "path" not in task1["materials"][0]
        assert "path" not in task2["materials"][0]
        assert task1["materials"][0]["reader"]["operation_id"] == "research_memory.content.read"
        assert task2["materials"][0]["reader"]["operation_id"] == "research_memory.content.read"
        assert task1["writing_snapshot"]["snapshot_ref"] != task2["writing_snapshot"]["snapshot_ref"]
        _assert_no_64hex(task1)
        _assert_no_64hex(task2)
        assert task1["output_directory"] != task2["output_directory"]
        assert task1["output_directory"].startswith("deliverables/")
        assert task2["output_directory"].startswith("deliverables/")

        # Transient .asset-export-* and .conversation-* entries are hidden from file listing.
        (b1.directory / ".asset-export-transient").mkdir()
        (b1.directory / ".asset-export-transient" / "tmp.txt").write_text("x", encoding="utf-8")
        (b1.directory / "companion-history").mkdir(exist_ok=True)
        (b1.directory / "companion-history" / ".conversation-tmp").write_text("y", encoding="utf-8")
        listing = client.get("/api/v1/companion/files", params={"scope_ref": scope}, headers=headers)
        assert listing.status_code == 200
        paths = [f["path"] for f in listing.json()["files"]]
        assert all(".asset-export-" not in p and ".conversation-" not in p for p in paths)
    finally:
        client.close()
        runtime.close()


def test_side_thread_readonly_lifecycle_clear_fork_and_engine_seam(tmp_path):
    """Verify /side read-only parallel execution, zero main pollution,
    clear/burn (even while running), /fork promotion, and engine-agnostic seam.
    """
    main_entered, main_release = Event(), Event()
    captured_requests = []

    class SideAwareProvider(DeterministicDraftingAdapter):
        def __init__(self) -> None:
            super().__init__()
            self._n = 0

        def runtime_binding(self):
            return SimpleNamespace(as_dict=lambda: {"provider_ref": "test/side", "provider_version": "1"})

        def reply(self, request):
            captured_requests.append(request)
            self._n += 1
            if "BLOCK_MAIN_WRITING" in request.message:
                main_entered.set()
                assert main_release.wait(20)
            return IntentTurnResult(
                reply=f"SideAware reply #{self._n}",
                native_session_ref=request.native_session_ref or f"native-side-{self._n}",
                adapter_kind="side_test_provider",
                # Intentionally emit an agent_proposal ONLY on /side turns to prove /side ignores/drops it!
                agent_proposal=(
                    {
                        "proposal_kind": "soft_constraint",
                        "summary": "Should never persist from /side",
                        "instruction": "Should never persist",
                    }
                    if getattr(request, "read_only", False)
                    else None
                ),
            )

    provider = SideAwareProvider()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "side-thread-e2e")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration

        # Launch a formal writing session with an external model bound.
        cred = client.post(
            "/api/v1/companion/content-credentials",
            json={
                "scope_ref": scope,
                "endpoint": "https://writer.example/v1/responses",
                "model": "ext-writer",
                "api_key": "secret-side-key",
            },
            headers=headers,
        ).json()["api_key_ref"]

        w_turn = client.post(
            "/api/v1/companion/messages",
            json={
                "scope_ref": scope,
                "message": "Draft initial manuscript",
                "writing_request": {
                    "document_type": "paper",
                    "requirements": "Write draft",
                    "model": {
                        "kind": "task_api",
                        "endpoint": "https://writer.example/v1/responses",
                        "model": "ext-writer",
                        "protocol": "openai_responses",
                        "api_key_ref": cred,
                    },
                },
            },
            headers={**headers, "Idempotency-Key": "main-w-1"},
        )
        assert w_turn.status_code == 202, w_turn.text
        parent_ref = w_turn.json()["session_ref"]
        assert human.process_companion_once()

        # Put a deliverable file in shared workspace so side seed context sees it.
        ws = runtime.root_workspaces.bind_companion_session(scope, parent_ref).directory
        (ws / "deliverables").mkdir(exist_ok=True)
        (ws / "deliverables" / "draft.md").write_text("# Draft\nBody", encoding="utf-8")

        # Start a blocking turn on the main writing session.
        w_turn2 = client.post(
            "/api/v1/companion/messages",
            json={"scope_ref": scope, "session_ref": parent_ref, "message": "BLOCK_MAIN_WRITING revise section 2"},
            headers={**headers, "Idempotency-Key": "main-w-2"},
        )
        assert w_turn2.status_code == 202

        with ThreadPoolExecutor(max_workers=1) as pool:
            main_future = pool.submit(human.process_companion_once)
            assert main_entered.wait(10)
            try:
                # While main writing is blocked in-flight, /side works completely in parallel!
                side_send = client.post(
                    f"/api/v1/companion/sessions/{parent_ref}/side/messages",
                    json={"scope_ref": scope, "message": "Check whether section 2 cites Table 1 accurately."},
                    headers={**headers, "Idempotency-Key": "side-msg-1"},
                )
                assert side_send.status_code == 202, side_send.text
                side_turn = side_send.json()
                side_ref = side_turn["session_ref"]
                assert side_ref != parent_ref
                # /side must hide external writing model!
                assert human.query_companion_writing_model(side_turn["interaction_ref"]) is None

                # Process /side while main writing is STILL running!
                assert human.process_companion_once() is True

                side_req = captured_requests[-1]
                assert side_req.read_only is True
                assert side_req.side_init is not None
                assert side_req.side_init["mode"] == "summary_context"
                _assert_no_64hex(side_req.side_init)

                # /side must NOT appear in formal writing list or snapshot messages or persist proposals!
                writing_list = client.get(
                    "/api/v1/companion/sessions",
                    params={"scope_ref": scope, "kind": "writing"},
                    headers=headers,
                ).json()["sessions"]
                assert [s["session_ref"] for s in writing_list] == [parent_ref]
                assert writing_list[0]["active_side_session"]["session_ref"] == side_ref

                parent_msgs = client.get(
                    f"/api/v1/companion/sessions/{parent_ref}/messages",
                    params={"scope_ref": scope},
                    headers=headers,
                ).json()["turns"]
                assert all(t["session_ref"] == parent_ref for t in parent_msgs)

                snap = client.get("/api/v1/snapshot", headers=headers).json()
                assert all(m.get("session_ref") != side_ref for m in snap["human_collaboration"]["companion"]["messages"])
                assert snap["human_collaboration"]["companion"]["agent_proposals"] == []

                # Verify /side rejects writing_request or guidance_options on /messages.
                denied_write = client.post(
                    "/api/v1/companion/messages",
                    json={
                        "scope_ref": scope,
                        "session_ref": side_ref,
                        "message": "Try write",
                        "writing_request": {"requirements": "Should fail"},
                    },
                    headers={**headers, "Idempotency-Key": "side-write-deny"},
                )
                assert denied_write.status_code == 409

                # 1) Clear / burn /side resets the slot cleanly.
                cleared = client.delete(
                    f"/api/v1/companion/sessions/{parent_ref}/side",
                    params={"scope_ref": scope},
                    headers=headers,
                )
                assert cleared.status_code == 200, cleared.text
                after_clear = client.get(
                    f"/api/v1/companion/sessions/{parent_ref}/side",
                    params={"scope_ref": scope},
                    headers=headers,
                ).json()
                assert after_clear["side_session"] is None
                assert after_clear["messages"] == []

                # 2) Re-open fresh /side while parent is STILL running, then /fork to formal writing!
                side_send2 = client.post(
                    f"/api/v1/companion/sessions/{parent_ref}/side/messages",
                    json={"scope_ref": scope, "message": "Draft an alternative abstract."},
                    headers={**headers, "Idempotency-Key": "side-msg-2"},
                )
                assert side_send2.status_code == 202
                side2_ref = side_send2.json()["session_ref"]
                assert side2_ref != side_ref
                # /fork while side2 itself is queued must reject 409 companion_session_busy.
                busy_fork = client.post(
                    f"/api/v1/companion/sessions/{parent_ref}/side/fork",
                    json={"scope_ref": scope},
                    headers={**headers, "Idempotency-Key": "fork-while-side-busy"},
                )
                assert busy_fork.status_code == 409
                assert busy_fork.json()["detail"]["code"] == "companion_session_busy"

                assert human.process_companion_once() is True

                # Now /fork succeeds EVEN THOUGH parent writing session is STILL busy!
                forked = client.post(
                    f"/api/v1/companion/sessions/{parent_ref}/side/fork",
                    json={"scope_ref": scope, "title": "新摘要独立稿"},
                    headers={**headers, "Idempotency-Key": "fork-side2"},
                )
                assert forked.status_code == 200, forked.text
                promoted = forked.json()
                assert promoted["session_ref"] == side2_ref
                assert promoted["session_kind"] == "writing"
                assert promoted["title"] == "新摘要独立稿"
                assert promoted["forked_from_session_ref"] == parent_ref
                assert promoted["native_session_generation"] == 2
                assert promoted["native_session_ref"] is None
                assert promoted["writing_config"]["model"]["model"] == "ext-writer"

                # Parent's side slot is now empty, and promoted session appears in formal writing list!
                after_fork_side = client.get(
                    f"/api/v1/companion/sessions/{parent_ref}/side",
                    params={"scope_ref": scope},
                    headers=headers,
                ).json()
                assert after_fork_side["side_session"] is None

                writing_list2 = client.get(
                    "/api/v1/companion/sessions",
                    params={"scope_ref": scope, "kind": "writing"},
                    headers=headers,
                ).json()["sessions"]
                assert {s["session_ref"] for s in writing_list2} == {parent_ref, side2_ref}

                # Prior side conversation is preserved on the promoted session, and next turn gets full writing access!
                promoted_msgs = client.get(
                    f"/api/v1/companion/sessions/{side2_ref}/messages",
                    params={"scope_ref": scope},
                    headers=headers,
                ).json()["turns"]
                assert len(promoted_msgs) == 1
                assert promoted_msgs[0]["message"] == "Draft an alternative abstract."

                promoted_fu = client.post(
                    "/api/v1/companion/messages",
                    json={"scope_ref": scope, "session_ref": side2_ref, "message": "Save to deliverables now."},
                    headers={**headers, "Idempotency-Key": "promoted-fu-1"},
                )
                assert promoted_fu.status_code == 202
                assert human.query_companion_writing_model(promoted_fu.json()["interaction_ref"])["model"] == "ext-writer"
                assert human.process_companion_once() is True
                assert captured_requests[-1].read_only is False
            finally:
                main_release.set()
            assert main_future.result(timeout=15) is True
    finally:
        main_release.set()
        client.close()
        runtime.close()


def test_codex_companion_adapter_uses_readonly_sandbox_for_side_thread(tmp_path):
    """Prove CodexCompanionAdapter passes --sandbox read-only and omits
    agent_proposal schema for read-only /side turns.
    """
    captured_argv: list[list[str]] = []
    captured_prompt: list[str] = []

    def fake_runner(argv, prompt, timeout):
        captured_argv.append(list(argv))
        captured_prompt.append(prompt)
        schema_idx = argv.index("--output-schema")
        schema = json.loads(Path(argv[schema_idx + 1]).read_text(encoding="utf-8"))
        assert set(schema["properties"]) == {"reply"}
        out_idx = argv.index("--output-last-message")
        Path(argv[out_idx + 1]).write_text(json.dumps({"reply": "Read-only side answer."}), encoding="utf-8")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"type": "thread.started", "thread_id": "side-native-uuid"}) + "\n",
            stderr="",
        )

    adapter = CodexCompanionAdapter(tmp_path / "ws", executable="codex", process_runner=fake_runner)
    from meta_research.quest_drafting import IntentTurnRequest

    result = adapter.reply(
        IntentTurnRequest(
            initialization_id="quest:q1",
            draft_revision=0,
            draft_hash="h" * 64,
            draft={
                "interaction_kind": "conversation",
                "scope_ref": "quest:q1",
                "authoritative_effect": False,
                "current_context": {"schema_ref": "meta-research/companion-context/v1", "scope_ref": "quest:q1"},
                "native_session_generation": 1,
            },
            message="Check claim 3",
            native_session_ref=None,
            creation_context_kind="companion_conversation",
            creation_context_ref="quest:q1",
            root_session_ref="companion_session_side1",
            is_initial_generation_turn=True,
            read_only=True,
            side_init={
                "mode": "summary_context",
                "parent_session_ref": "companion_session_parent1",
                "parent_title": "主论文",
                "deliverable_paths": ["deliverables/draft.md"],
                "recent_turns": [{"role": "user", "excerpt": "Write draft"}],
            },
        )
    )
    assert result.reply == "Read-only side answer."
    assert result.agent_proposal is None
    assert len(captured_argv) == 1
    sandbox_idx = captured_argv[0].index("--sandbox")
    assert captured_argv[0][sandbox_idx + 1] == "read-only"
    assert "只读" in captured_prompt[0] or "read-only" in captured_prompt[0].lower()


def test_multi_session_crash_restart_recovery_no_duplicate_billing(tmp_path):
    """After crash/restart on the same test data-root, stuck processing turns
    across multiple parallel sessions cleanly recover without duplicate execution.
    """
    data_root = tmp_path / "runtime"
    provider1 = DeterministicDraftingAdapter()
    runtime1 = _build_runtime(data_root, drafting=provider1)
    try:
        quest_ref, _ = _accept_root_question(runtime1, "crash-recovery")
        scope = "quest:" + quest_ref
        human1 = runtime1.owners.human_collaboration
        s1 = human1.create_companion_session(scope, "cr-s1", session_kind="writing", title="W1")["session_ref"]
        s2 = human1.create_companion_session(scope, "cr-s2", session_kind="writing", title="W2")["session_ref"]
        t1 = human1.send_companion_message(scope, "Task 1", "cr-t1", session_ref=s1)
        t2 = human1.send_companion_message(scope, "Task 2", "cr-t2", session_ref=s2)
        # Simulate crash leaving both turns in 'processing' without active ar_run_controls.
        with runtime1._database.write() as conn:
            conn.execute(
                text("UPDATE hc_companion_turns SET assistant_status='processing', attempt_count=1 WHERE interaction_ref IN (:a, :b)"),
                {"a": t1["interaction_ref"], "b": t2["interaction_ref"]},
            )
    finally:
        runtime1.close()

    # Rebuild runtime on the same data_root; startup recovery must requeue both cleanly.
    provider2 = DeterministicDraftingAdapter()
    runtime2 = _build_runtime(data_root, drafting=provider2)
    try:
        human2 = runtime2.owners.human_collaboration
        while human2.process_companion_once():
            pass
        assert len(provider2.intent_requests) == 2
        m1 = human2.query_companion_session_messages(scope, s1)
        m2 = human2.query_companion_session_messages(scope, s2)
        assert m1["turns"][0]["assistant_status"] == "completed"
        assert m2["turns"][0]["assistant_status"] == "completed"
    finally:
        runtime2.close()


def test_native_session_cleanup_protects_open_multi_sessions_and_reclaims_closed_side(tmp_path):
    """NativeSessionCleanup.long_lived protects all open multi-sessions
    (assistant, multiple writing, active /side) while reclaiming closed /side
    and archived sessions.
    """
    provider = DeterministicDraftingAdapter()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    try:
        quest_ref, _ = _accept_root_question(runtime, "cleanup-multi")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration

        # Open primary assistant, writing 1 (with active side), writing 2 (will close), and burned side.
        w1 = human.create_companion_session(scope, "cl-w1", session_kind="writing", title="W1")["session_ref"]
        w2 = human.create_companion_session(scope, "cl-w2", session_kind="writing", title="W2")["session_ref"]
        human.send_companion_message(scope, "Primary msg", "cl-m0")
        human.send_companion_message(scope, "W1 msg", "cl-m1", session_ref=w1)
        human.send_companion_message(scope, "W2 msg", "cl-m2", session_ref=w2)
        human.send_side_message(scope, w1, "Burned side", "cl-side-burn")
        while human.process_companion_once():
            pass

        # Assign synthetic UUIDs to native sessions so cleanup considers them valid Codex threads.
        uuids = {
            "primary": "11111111-1111-4111-8111-111111111111",
            "w1": "22222222-2222-4222-8222-222222222222",
            "w2_closed": "33333333-3333-4333-8333-333333333333",
            "side_burned": "44444444-4444-4444-8444-444444444444",
            "side_active": "55555555-5555-4555-8555-555555555555",
        }
        primary_ref = human.query_companion(scope)["session_ref"]
        side_burned_ref = human.query_side_session(scope, w1)["side_session"]["session_ref"]
        with runtime._database.write() as conn:
            for ref, uid in (
                (primary_ref, uuids["primary"]),
                (w1, uuids["w1"]),
                (w2, uuids["w2_closed"]),
                (side_burned_ref, uuids["side_burned"]),
            ):
                conn.execute(
                    text("UPDATE hc_companion_sessions SET native_session_ref=:u WHERE session_ref=:r"),
                    {"u": uid, "r": ref},
                )
                conn.execute(
                    text("UPDATE hc_companion_native_sessions SET native_session_ref=:u WHERE session_ref=:r AND generation=1"),
                    {"u": uid, "r": ref},
                )

        # Burn side_burned and archive w2; open a new active side on w1.
        human.clear_side_session(scope, w1)
        human.update_companion_session(scope, w2, status="closed")
        human.send_side_message(scope, w1, "Active side", "cl-side-active")
        assert human.process_companion_once()
        side_active_ref = human.query_side_session(scope, w1)["side_session"]["session_ref"]
        with runtime._database.write() as conn:
            conn.execute(
                text("UPDATE hc_companion_sessions SET native_session_ref=:u WHERE session_ref=:r"),
                {"u": uuids["side_active"], "r": side_active_ref},
            )
            conn.execute(
                text("UPDATE hc_companion_native_sessions SET native_session_ref=:u WHERE session_ref=:r AND generation=1"),
                {"u": uuids["side_active"], "r": side_active_ref},
            )

        deleted_refs: list[str] = []
        cleanup = NativeSessionCleanup(runtime.data_root, "codex", None)
        cleanup.delete = lambda refs, dry_run, protected: deleted_refs.extend(sorted(refs)) or []
        cleanup.long_lived(runtime._database, dry_run=False, limit=100)

        assert set(deleted_refs) == {uuids["w2_closed"], uuids["side_burned"]}
        assert uuids["primary"] not in deleted_refs
        assert uuids["w1"] not in deleted_refs
        assert uuids["side_active"] not in deleted_refs
    finally:
        runtime.close()


def test_side_clear_cancels_continuation_job_ref_when_control_revision_gt_1(tmp_path):
    """When an in-flight /side turn runs under control_revision > 1,
    clear_side_session must cancel both the active continuation job ref
    and the base operation ref.
    """
    from meta_research.owners.human_collaboration_ladder import (
        _companion_continuation_job_ref,
        _companion_operation_ref,
    )

    started = threading.Event()
    release = threading.Event()
    cancelled_refs: list[str] = []

    class CancellableSideProvider(DeterministicDraftingAdapter):
        def runtime_binding(self):
            return SimpleNamespace(
                as_dict=lambda: {"provider": "test-codex", "mode": "side-cancel-test"}
            )

        def reply(self, request):
            if getattr(request, "read_only", False):
                started.set()
                release.wait(timeout=15)
            return super().reply(request)

        def cancel_job(self, job_ref: str) -> None:
            cancelled_refs.append(job_ref)

    provider = CancellableSideProvider()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    try:
        quest_ref, _ = _accept_root_question(runtime, "side-cancel-cont")
        scope = "quest:" + quest_ref
        human = runtime.owners.human_collaboration
        parent_ref = human.create_companion_session(
            scope, "sc-w1", session_kind="writing", title="Parent"
        )["session_ref"]
        sent = human.send_side_message(scope, parent_ref, "Long side query", "sc-m1")
        interaction_ref = sent["interaction_ref"]
        side_ref = sent["session_ref"]

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(human.process_companion_once)
            assert started.wait(timeout=10), "side turn did not enter provider"
            try:
                # Simulate a resumed / recovered turn whose ar_run_controls row is on revision 2.
                with runtime._database.write() as conn:
                    updated = conn.execute(
                        text(
                            "UPDATE ar_run_controls SET control_revision = 2 "
                            "WHERE run_ref = :run_ref AND run_kind = 'companion' "
                            "AND root_session_ref = :session_ref"
                        ),
                        {"run_ref": interaction_ref, "session_ref": side_ref},
                    )
                    assert updated.rowcount == 1
                cleared = human.clear_side_session(scope, parent_ref)
                assert cleared["cleared"] is True
            finally:
                release.set()
            fut.result(timeout=15)

        expected_cont = _companion_continuation_job_ref(interaction_ref, 2)
        expected_base = _companion_operation_ref(interaction_ref)
        assert expected_cont in cancelled_refs
        assert expected_base in cancelled_refs
    finally:
        release.set()
        runtime.close()


def test_companion_child_worker_health_surfaces_parking_and_unparks_cleanly(tmp_path, monkeypatch):
    """Child companion worker slots attach to quest_drafting_worker health:
    parking on slot 2+ surfaces via /internal/readiness & worker_check without
    altering the 19-check readiness schema, and unpark_workers() wakes it cleanly.
    """
    import asyncio
    from meta_research import web as web_module

    monkeypatch.setenv("META_RESEARCH_COMPANION_MAX_CONCURRENCY", "2")
    monkeypatch.setattr(web_module, "UPSTREAM_FAILURE_PARK_THRESHOLD", 1)
    monkeypatch.setattr(web_module, "UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS", (0.01,))
    monkeypatch.setattr(web_module, "WORKER_PARK_POLL_SECONDS", 0.05)

    runtime = _build_runtime(tmp_path / "runtime", drafting=DeterministicDraftingAdapter())
    child_calls = 0
    child_parked = threading.Event()
    child_resumed = threading.Event()
    allow_child_succeed = threading.Event()

    def failing_then_ok_companion() -> bool:
        nonlocal child_calls
        child_calls += 1
        if not allow_child_succeed.is_set():
            raise web_module.InfrastructureFailure(
                "provider.failed",
                detail_kind="transient_5xx",
                http_status=503,
            )
        child_resumed.set()
        return False

    monkeypatch.setattr(
        runtime.owners.human_collaboration,
        "process_drafting_once",
        lambda: False,
    )
    monkeypatch.setattr(
        runtime.owners.human_collaboration,
        "process_companion_once",
        failing_then_ok_companion,
    )

    try:
        async def _scenario() -> None:
            parent_health = web_module.ReconciliationHealth()
            change_count = 0

            def on_change() -> None:
                nonlocal change_count
                change_count += 1
                if parent_health.effective_health().parked:
                    child_parked.set()

            task = asyncio.create_task(
                web_module._process_quest_drafting(
                    runtime, parent_health, on_health_change=on_change
                )
            )
            try:
                deadline = time.monotonic() + 5.0
                while not child_parked.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                assert child_parked.is_set(), "child companion slot did not park"
                assert parent_health.status == "ready"
                assert parent_health.parked is False
                effective = parent_health.effective_health()
                assert effective is not parent_health
                assert effective.parked is True
                assert effective.status == "unavailable"
                assert (effective.last_error or "").startswith("worker_parked:")
                assert change_count >= 1

                # Wake via parent_health (same path as unpark_workers()) and verify clean resume!
                allow_child_succeed.set()
                assert parent_health.wake(clear_parked=True, clear_backoff=True) is True
                deadline = time.monotonic() + 5.0
                while not child_resumed.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                assert child_resumed.is_set(), "child companion slot did not resume after wake"
                assert parent_health.effective_health().status == "ready"
                assert parent_health.effective_health().parked is False
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            # Cleanup removes child health references on exit.
            assert parent_health._children == []

        asyncio.run(_scenario())
    finally:
        runtime.close()
