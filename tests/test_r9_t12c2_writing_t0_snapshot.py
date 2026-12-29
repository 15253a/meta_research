"""L1 integration tests for Ticket #12c-2:
Writing T0 lightweight snapshot manifest, on-demand zero-copy read-only access,
single-Quest & visible_to_agents=1 isolation, active-snapshot GC & retirement
protection with automatic release, and single-session manual refresh with
concise objective delta injection.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from unittest.mock import patch

import pytest
from sqlalchemy import text

from meta_research.accepted_materials import selected_material_path
from meta_research.companion import CodexCompanionAdapter
from meta_research.migration import upgrade_database
from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.quest_drafting import IntentTurnResult
from test_completed_workspace_cleanup import _complete, _next_foreground, _target_cleanup
from test_public_human_collaboration_web import _authenticated_client
from test_public_manual_question_lifecycle import (
    DeterministicDraftingAdapter,
    _accept_root_question,
    _build_runtime,
)
from test_root_workspace import _accepted, _call, _channel, _external_context

HEX64_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
WSNAP_RE = re.compile(r"^wsnap_[0-9a-z]{12}$")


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


def _parse_writing_task(turn_message: str) -> dict[str, object]:
    marker = "写作任务（普通助手会话）：\n"
    assert marker in turn_message, f"missing writing task header in: {turn_message[:200]}"
    task, _ = json.JSONDecoder().raw_decode(turn_message.split(marker, 1)[1])
    return task


def _add_work_material(client, headers, runtime, quest_ref: str, path: Path, label: str, key: str) -> str:
    """Attach a local file as a Quest work material via HTTP guidance and return reference_ref."""
    from test_public_work_materials import _source

    resp = client.post(
        "/api/v1/human-collaboration/guidance",
        headers={**headers, "Idempotency-Key": key},
        json={
            "scope_ref": f"quest:{quest_ref}",
            "text": f"Attach {label}",
            "strength": 3,
            "work_materials": {
                "receiver": runtime.owners.human_collaboration.material_receiver("quest", quest_ref),
                "selections": [_source(client, path, label)],
                "description": label,
            },
        },
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["work_materials"][0]["references"][0]["reference_ref"])


def test_clean_db_migration_0106_single_head_and_foreign_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "clean.sqlite3"
    upgrade_database(db_path)
    con = sqlite3.connect(db_path)
    try:
        heads = [row[0] for row in con.execute("SELECT version_num FROM alembic_version").fetchall()]
        assert heads == ["0106_r9_t12c2_writing_t0_snapshots"]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        snap_cols = {
            row[1]
            for row in con.execute("PRAGMA table_info(hc_writing_snapshots)").fetchall()
        }
        assert {
            "snapshot_ref",
            "quest_ref",
            "session_ref",
            "observed_at",
            "goal_revision_ref",
            "availability",
            "manifest_json",
            "protected_asset_refs_json",
            "protected_paths_json",
            "created_at",
        } <= snap_cols
        sess_cols = {
            row[1]
            for row in con.execute("PRAGMA table_info(hc_companion_sessions)").fetchall()
        }
        assert {
            "writing_snapshot_ref",
            "writing_snapshot_delivered_ref",
        } <= sess_cols
    finally:
        con.close()


def test_writing_launch_persists_t0_light_snapshot_without_precopy_and_filters_hidden_materials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = DeterministicDraftingAdapter()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "t0-launch")
        scope = f"quest:{quest_ref}"
        memory = runtime.owners.research_memory

        # 1) Single binary template (.docx-like bytes)
        bin_bytes = b"PK\x03\x04fake-docx-template-payload-12c2"
        bin_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="journal-template.docx",
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                content=bin_bytes,
            ),
            idempotency_key="intake-bin-template",
        ).asset
        assert bin_asset is not None

        # 2) Managed multi-file directory asset (120 files)
        big_dir = tmp_path / "big_managed_dir"
        big_dir.mkdir()
        for idx in range(120):
            (big_dir / f"table_{idx:03d}.csv").write_text(f"id,val\n{idx},{idx * 0.5}\n", encoding="utf-8")
        dir_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="big_managed_dir",
                source_locator=str(big_dir),
            ),
            idempotency_key="intake-big-managed-dir",
        ).asset
        assert dir_asset is not None

        # 3) Linked-local directory asset
        linked_dir = tmp_path / "live_simulator"
        linked_dir.mkdir()
        (linked_dir / "README.md").write_text("# Live simulator\n", encoding="utf-8")
        linked_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="linked_local",
                display_name="live_simulator",
                source_locator=str(linked_dir),
            ),
            idempotency_key="intake-linked-dir",
        ).asset
        assert linked_asset is not None

        # 4) Work materials: M1 visible, M2 hidden (visible_to_agents=0)
        m1_file = tmp_path / "public_notes.txt"
        m1_file.write_text("Public notes visible to agents.", encoding="utf-8")
        m2_file = tmp_path / "secret_notes.txt"
        m2_file.write_text("Hidden private notes MUST NOT appear.", encoding="utf-8")
        _add_work_material(client, headers, runtime, quest_ref, m1_file, "Public Notes", "mat-m1")
        m2_ref = _add_work_material(client, headers, runtime, quest_ref, m2_file, "Secret Notes", "mat-m2")
        hide_resp = client.patch(
            f"/api/v1/work-materials/{m2_ref}/visibility",
            headers={**headers, "Idempotency-Key": "hide-m2"},
            json={"visible_to_agents": False},
        )
        assert hide_resp.status_code == 200, hide_resp.text

        # DeepFetch pre-copy helper must remain completely intact (independent of writing).
        df_ws = tmp_path / "df_ws"
        df_ws.mkdir()
        df_exported = selected_material_path(
            memory,
            bin_asset,
            df_ws,
            "df-req-intact",
            directory="provided-materials",
            error_prefix="deepfetch_input",
        )
        assert df_exported.read_bytes() == bin_bytes

        # Now ban memory.export_asset during writing launch -> zero pre-copy!
        def _forbid_export(*args, **kwargs):
            raise AssertionError("Writing launch must NOT pre-copy assets via export_asset!")

        monkeypatch.setattr(memory, "export_asset", _forbid_export)

        launch = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "launch-t0-writing"},
            json={
                "scope_ref": scope,
                "message": "Draft a comprehensive report.",
                "writing_request": {
                    "document_type": "report",
                    "requirements": "Cite exact locked versions on demand.",
                    "materials": [
                        {"version_ref": bin_asset.version_ref, "role": "document_template"},
                        {"version_ref": dir_asset.version_ref, "role": "source"},
                        {"version_ref": linked_asset.version_ref, "role": "dependency"},
                    ],
                },
            },
        )
        assert launch.status_code == 202, launch.text
        turn = launch.json()
        session_ref = turn["session_ref"]

        # Verify workspace has ZERO writing-inputs/ directory created.
        ws = runtime.root_workspaces.bind_companion_session(scope, session_ref)
        assert not (ws.directory / "writing-inputs").exists()

        # Verify session summary exposes lightweight T0 snapshot metadata (zero 64-hex).
        sessions_resp = client.get(
            "/api/v1/companion/sessions",
            params={"scope_ref": scope, "kind": "writing"},
            headers=headers,
        )
        assert sessions_resp.status_code == 200
        sess = next(item for item in sessions_resp.json()["sessions"] if item["session_ref"] == session_ref)
        snap = sess["writing_snapshot"]
        assert snap is not None
        assert WSNAP_RE.fullmatch(snap["snapshot_ref"]), snap
        observed_dt = datetime.fromisoformat(snap["observed_at"])
        assert observed_dt.utcoffset() == timezone.utc.utcoffset(None)
        assert snap["quest_ref"] == quest_ref
        assert snap["question_count"] >= 1
        assert snap["locked_materials_count"] == 3
        assert len(snap["locked_materials"]) == 3
        assert snap["visible_work_materials_count"] == 1
        assert snap["has_pending_refresh"] is False
        assert sess["writing_config"]["basis_observed_at"] == snap["observed_at"]
        _assert_no_64hex(sess)

        # Verify task JSON in queued turn uses on-demand ReaderRef pointers, NOT copied local paths.
        task = _parse_writing_task(turn["message"])
        _assert_no_64hex(task)
        assert "writing-inputs" not in turn["message"]
        assert "Secret Notes" not in turn["message"]
        assert "secret_notes.txt" not in turn["message"]
        assert task["writing_snapshot"]["snapshot_ref"] == snap["snapshot_ref"]
        assert task["writing_snapshot"]["observed_at"] == snap["observed_at"]
        assert len(task["writing_snapshot"]["visible_work_materials"]) == 1
        assert task["writing_snapshot"]["visible_work_materials"][0]["reference_ref"] == "M1"
        assert len(task["materials"]) == 3
        for item in task["materials"]:
            assert "path" not in item
            assert item["reader"]["operation_id"] == "research_memory.content.read"
            assert item["reader"]["arguments"]["source_ref"] == item["version_ref"]
            assert item["reader"]["arguments"]["version_ref"] == item["version_ref"]
            assert item["display_name"]
    finally:
        client.close()
        runtime.close()


def test_t0_snapshot_blocks_cross_quest_assets_and_hidden_linked_local_material(
    tmp_path: Path,
) -> None:
    provider = DeterministicDraftingAdapter()
    runtime = _build_runtime(tmp_path / "runtime", drafting=provider)
    client, headers = _authenticated_client(runtime)
    try:
        # Create Quest B first so Quest A is the active collaboration scope for HTTP calls.
        quest_b, _ = _accept_root_question(runtime, "quest-b")
        quest_a, _ = _accept_root_question(runtime, "quest-a")
        memory = runtime.owners.research_memory

        # Asset explicitly owned by Quest B.
        b_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="quest_b_secret.txt",
                content=b"Quest B confidential data",
                origin_quest_ref=quest_b,
            ),
            idempotency_key="intake-quest-b-asset",
        ).asset
        assert b_asset is not None

        # Attempting to lock Quest B's asset in Quest A writing MUST be rejected.
        cross_resp = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "cross-quest-lock"},
            json={
                "scope_ref": f"quest:{quest_a}",
                "message": "Try to lock Quest B asset",
                "writing_request": {
                    "requirements": "Should fail scope check",
                    "materials": [{"version_ref": b_asset.version_ref, "role": "source"}],
                },
            },
        )
        assert cross_resp.status_code == 409, cross_resp.text
        assert cross_resp.json()["detail"]["code"] == "writing_material_quest_scope_invalid"

        # Hide a work material directory in Quest A, then attempt to lock a linked_local RM asset pointing to it.
        hidden_dir = tmp_path / "hidden_local_dir"
        hidden_dir.mkdir()
        (hidden_dir / "secret.txt").write_text("hidden content", encoding="utf-8")
        hidden_ref = _add_work_material(client, headers, runtime, quest_a, hidden_dir, "Hidden Local Dir", "mat-hidden")
        hide_resp = client.patch(
            f"/api/v1/work-materials/{hidden_ref}/visibility",
            headers={**headers, "Idempotency-Key": "hide-local"},
            json={"visible_to_agents": False},
        )
        assert hide_resp.status_code == 200
        linked_hidden = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="linked_local",
                display_name="hidden_local_dir",
                source_locator=str(hidden_dir),
            ),
            idempotency_key="intake-linked-hidden",
        ).asset
        assert linked_hidden is not None
        hidden_lock_resp = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "hidden-linked-lock"},
            json={
                "scope_ref": f"quest:{quest_a}",
                "message": "Try to lock hidden linked material",
                "writing_request": {
                    "requirements": "Should reject hidden material",
                    "materials": [{"version_ref": linked_hidden.version_ref, "role": "source"}],
                },
            },
        )
        assert hidden_lock_resp.status_code == 409, hidden_lock_resp.text
        assert hidden_lock_resp.json()["detail"]["code"] == "writing_material_hidden"
    finally:
        client.close()
        runtime.close()


def test_on_demand_content_read_for_locked_assets_and_side_shared_snapshot_baseline(
    tmp_path: Path,
) -> None:
    captured_requests = []
    live_read_results: dict[str, dict[str, object]] = {}
    runtime_box: dict[str, object] = {}
    asset_refs: dict[str, str] = {}
    ldir = tmp_path / "linked_sim"
    ldir.mkdir()
    (ldir / "sim.py").write_text("print('v1')\n", encoding="utf-8")

    class CapturingProvider(DeterministicDraftingAdapter):
        def runtime_binding(self):
            from types import SimpleNamespace

            return SimpleNamespace(as_dict=lambda: {"adapter": "capturing_t12c2"})

        def reply(self, request):
            captured_requests.append(request)
            rt = runtime_box["runtime"]
            tag = "side" if request.read_only else "parent"
            ctx = _external_context(request.root_runtime_scope)
            channel = _channel(rt, ctx)
            # 1) Standalone binary template: zero-copy read-only access_path, exact bytes.
            bin_page = _accepted(
                _call(
                    rt,
                    channel,
                    "research_memory.content.read",
                    source_ref=asset_refs["docx"],
                    version_ref=asset_refs["docx"],
                )
            )
            # 2) Managed directory: single-layer list + drill-down text read.
            dir_page = _accepted(
                _call(
                    rt,
                    channel,
                    "research_memory.content.read",
                    source_ref=asset_refs["mdir"],
                    version_ref=asset_refs["mdir"],
                )
            )
            file_page = _accepted(
                _call(
                    rt,
                    channel,
                    "research_memory.content.read",
                    source_ref=asset_refs["mdir"],
                    version_ref=asset_refs["mdir"],
                    entry_path="metrics.txt",
                )
            )
            # 3) Linked-local directory: direct host access_path, live in-place edits & additions readable.
            (ldir / "sim.py").write_text(f"print('v2-{tag}')\n", encoding="utf-8")
            (ldir / f"added_{tag}.txt").write_text(f"live-{tag}", encoding="utf-8")
            linked_page = _accepted(
                _call(
                    rt,
                    channel,
                    "research_memory.content.read",
                    source_ref=asset_refs["ldir"],
                    version_ref=asset_refs["ldir"],
                )
            )
            edited_page = _accepted(
                _call(
                    rt,
                    channel,
                    "research_memory.content.read",
                    source_ref=asset_refs["ldir"],
                    version_ref=asset_refs["ldir"],
                    entry_path="sim.py",
                )
            )
            # 4) Cross-quest asset remains strictly forbidden!
            cross_raw = _call(
                rt,
                channel,
                "research_memory.content.read",
                source_ref=asset_refs["quest_b"],
                version_ref=asset_refs["quest_b"],
            )
            live_read_results[tag] = {
                "bin_page": bin_page,
                "dir_page": dir_page,
                "file_page": file_page,
                "linked_page": linked_page,
                "edited_page": edited_page,
                "added_host_text": (Path(linked_page["access_path"]) / f"added_{tag}.txt").read_text(encoding="utf-8"),
                "cross_raw": cross_raw,
            }
            return IntentTurnResult(
                reply=f"ack:{request.root_session_ref}",
                native_session_ref=request.native_session_ref or f"native-{len(captured_requests)}",
                adapter_kind="capturing",
            )

    runtime = _build_runtime(tmp_path / "runtime", drafting=CapturingProvider())
    runtime_box["runtime"] = runtime
    client, headers = _authenticated_client(runtime)
    try:
        quest_b, _ = _accept_root_question(runtime, "ondemand-b")
        quest_a, _ = _accept_root_question(runtime, "ondemand-a")
        scope = f"quest:{quest_a}"
        memory = runtime.owners.research_memory

        # Unattached standalone template (.docx), managed dir, linked_local dir, and Quest B asset.
        docx_bytes = b"PK\x03\x04standalone-docx-binary"
        docx_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="nature-template.docx",
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                content=docx_bytes,
            ),
            idempotency_key="intake-docx",
        ).asset
        assert docx_asset is not None

        mdir = tmp_path / "managed_data"
        mdir.mkdir()
        (mdir / "metrics.txt").write_text("F1 = 0.9450\n", encoding="utf-8")
        dir_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="managed_data",
                source_locator=str(mdir),
                origin_quest_ref=quest_a,
            ),
            idempotency_key="intake-mdir",
        ).asset
        assert dir_asset is not None

        linked_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="linked_local",
                display_name="linked_sim",
                source_locator=str(ldir),
                origin_quest_ref=quest_a,
            ),
            idempotency_key="intake-ldir",
        ).asset
        assert linked_asset is not None

        quest_b_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="b_only.txt",
                content=b"forbidden cross-quest content",
                origin_quest_ref=quest_b,
            ),
            idempotency_key="intake-b-only",
        ).asset
        assert quest_b_asset is not None

        asset_refs.update({
            "docx": docx_asset.version_ref,
            "mdir": dir_asset.version_ref,
            "ldir": linked_asset.version_ref,
            "quest_b": quest_b_asset.version_ref,
        })

        launch = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "ondemand-launch"},
            json={
                "scope_ref": scope,
                "message": "Read locked materials on demand",
                "writing_request": {
                    "document_type": "paper",
                    "requirements": "Read via content.read",
                    "materials": [
                        {"version_ref": docx_asset.version_ref, "role": "document_template"},
                        {"version_ref": dir_asset.version_ref, "role": "source"},
                        {"version_ref": linked_asset.version_ref, "role": "dependency"},
                    ],
                },
            },
        )
        assert launch.status_code == 202, launch.text
        parent_session_ref = launch.json()["session_ref"]
        assert runtime.owners.human_collaboration.process_companion_once()

        # Open a /side thread on the same writing session and execute its Turn 1.
        side_resp = client.post(
            f"/api/v1/companion/sessions/{parent_session_ref}/side/messages",
            headers={**headers, "Idempotency-Key": "side-read-check"},
            json={"scope_ref": scope, "message": "Verify template format and metrics"},
        )
        assert side_resp.status_code == 202, side_resp.text
        assert runtime.owners.human_collaboration.process_companion_once()
        side_req = captured_requests[-1]

        # /side seed context shares parent's exact T0 snapshot_ref & observed_at.
        parent_summary = runtime.owners.human_collaboration.query_companion_session(parent_session_ref)
        parent_snap = parent_summary["writing_snapshot"]
        assert side_req.side_init is not None
        seed_snap = side_req.side_init["writing_snapshot"]
        assert seed_snap["snapshot_ref"] == parent_snap["snapshot_ref"]
        assert seed_snap["observed_at"] == parent_snap["observed_at"]

        # Verify live MCP read results for BOTH parent writing session AND /side.
        for tag in ("parent", "side"):
            res = live_read_results[tag]
            bin_page = res["bin_page"]
            _assert_no_64hex(bin_page)
            assert bin_page["text"] is None
            assert bin_page["complete"] is True
            assert Path(bin_page["access_path"]).read_bytes() == docx_bytes

            dir_page = res["dir_page"]
            assert dir_page["kind"] == "directory"
            assert any(item["path"] == "metrics.txt" for item in dir_page["items"])
            assert res["file_page"]["text"] == "F1 = 0.9450\n"

            linked_page = res["linked_page"]
            assert linked_page["custody"] == "linked_local"
            assert Path(linked_page["access_path"]).resolve() == ldir.resolve()
            assert res["edited_page"]["text"] == f"print('v2-{tag}')\n"
            assert res["added_host_text"] == f"live-{tag}"

            cross_raw = res["cross_raw"]
            assert cross_raw.get("isError") is True, cross_raw
            assert "asset_quest_scope_invalid" in json.dumps(cross_raw) or "content_quest_not_authorized" in json.dumps(cross_raw)
    finally:
        client.close()
        runtime.close()


def test_gc_and_asset_retirement_protection_and_release_on_refresh_and_close(
    tmp_path: Path,
) -> None:
    runtime, handle, manifest, workspace, _, _, _ = _complete(tmp_path, out_of_window=False)
    try:
        with runtime._database.read() as conn:
            quest_ref = str(
                conn.execute(text("SELECT quest_ref FROM ae_foreground_heads LIMIT 1")).scalar_one()
            )
        scope = f"quest:{quest_ref}"
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        # Intake an unreferenced standalone RM asset to lock in Writing session W1.
        locked = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="file",
                custody_mode="managed",
                display_name="locked-evidence.txt",
                content=b"Locked writing reference.",
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="intake-gc-locked",
        ).asset
        assert locked is not None

        # Launch W1 while Cycle 1's workspace is in the active 3-cycle window!
        turn = human.send_companion_message(
            scope,
            "Start writing from Cycle 1",
            "gc-launch-w1",
            writing_request={
                "document_type": "report",
                "requirements": "Protect T0 references during GC",
                "materials": [{"version_ref": locked.version_ref, "role": "source"}],
            },
        )
        w1_ref = str(turn["session_ref"])
        assert human.process_companion_once()

        # Advance 3 newer foreground cycles so Cycle 1 falls OUTSIDE the 3-cycle window!
        _next_foreground(runtime)
        _next_foreground(runtime)
        _next_foreground(runtime)

        # 1) 3-cycle workspace GC MUST protect Cycle 1's workspace while W1 is open on T0!
        protected_report = _target_cleanup(runtime, dry_run=False)
        assert protected_report[0]["action"] == "skipped", protected_report
        assert protected_report[0]["reason"] in {"protected_original", "protected_writing_snapshot"}, protected_report
        assert workspace.is_dir()

        # 2) RM asset retirement MUST be blocked while W1's active T0 snapshot locks it!
        ref_rev, _ = runtime.owners.research_graph.query_asset_reference_state(locked.version_ref)
        with pytest.raises(OwnerConflict) as retire_err:
            memory.retire_asset_version(
                locked.version_ref,
                expected_revision=1,
                expected_reference_revision=ref_rev,
                explanation="cleanup test while open",
                low_value=True,
                obsolete=True,
                incorrect=True,
                impact_understood=True,
                has_explanation_value=False,
                idempotency_key="retire-blocked",
            )
        assert retire_err.value.code == "asset_retirement_blocked"
        assert any(
            str(item).startswith("hc_writing_snapshots:wsnap_")
            for item in retire_err.value.details.get("active_reference_refs", ())
        ), retire_err.value.details

        # 3) Manually refresh W1 at the newer Cycle -> W1 switches to T1 (releasing Cycle 1's workspace)!
        refreshed = human.refresh_writing_session_snapshot(scope, w1_ref, "refresh-w1-gc")
        assert refreshed["refreshed"] is True
        assert refreshed["snapshot"]["snapshot_ref"] != refreshed["previous_snapshot_ref"]

        # Cycle 1 workspace protection is NOW released -> 3-cycle GC cleanly removes it!
        released_report = _target_cleanup(runtime, dry_run=False)
        assert released_report[0]["action"] == "removed", released_report
        assert not workspace.exists()

        # Locked asset is STILL protected because refresh retains locked materials while W1 is open.
        with pytest.raises(OwnerConflict) as still_blocked:
            memory.retire_asset_version(
                locked.version_ref,
                expected_revision=1,
                expected_reference_revision=ref_rev,
                explanation="still open after refresh",
                low_value=True,
                obsolete=True,
                incorrect=True,
                impact_understood=True,
                has_explanation_value=False,
                idempotency_key="retire-still-blocked",
            )
        assert still_blocked.value.code == "asset_retirement_blocked"

        # 4) Close/archive W1 -> ALL snapshot protections release; retirement succeeds & no orphan rows remain!
        human.update_companion_session(scope, w1_ref, status="closed")
        retired = memory.retire_asset_version(
            locked.version_ref,
            expected_revision=1,
            expected_reference_revision=ref_rev,
            explanation="post-close cleanup",
            low_value=True,
            obsolete=True,
            incorrect=True,
            impact_understood=True,
            has_explanation_value=False,
            idempotency_key="retire-ok",
        )
        assert retired["kind"] == "retirement"

        with runtime._database.read() as conn:
            orphan_count = conn.execute(
                text(
                    "SELECT COUNT(*) FROM hc_writing_snapshots snap "
                    "WHERE NOT EXISTS ("
                    "  SELECT 1 FROM hc_companion_sessions s "
                    "  WHERE s.writing_snapshot_ref = snap.snapshot_ref "
                    "     OR s.writing_snapshot_delivered_ref = snap.snapshot_ref"
                    ")"
                )
            ).scalar_one()
        assert int(orphan_count) == 0
    finally:
        runtime.close()


def test_single_session_manual_refresh_isolation_idempotency_objective_delta_and_side_fork(
    tmp_path: Path,
) -> None:
    captured_requests = []

    class RecordingProvider(DeterministicDraftingAdapter):
        def reply(self, request):
            captured_requests.append(request)
            return IntentTurnResult(
                reply=f"ok-{len(captured_requests)}",
                native_session_ref=request.native_session_ref or f"nat-{request.root_session_ref}",
                adapter_kind="recording",
            )

    runtime = _build_runtime(tmp_path / "runtime", drafting=RecordingProvider())
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "refresh-iso")
        scope = f"quest:{quest_ref}"
        human = runtime.owners.human_collaboration

        # Launch TWO parallel writing sessions W1 & W2 at T0.
        w1_launch = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "launch-w1"},
            json={
                "scope_ref": scope,
                "message": "Write paper draft W1",
                "writing_request": {"document_type": "paper", "requirements": "W1 requirements"},
            },
        )
        w2_launch = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "launch-w2"},
            json={
                "scope_ref": scope,
                "message": "Write report draft W2",
                "writing_request": {"document_type": "report", "requirements": "W2 requirements"},
            },
        )
        assert w1_launch.status_code == 202 and w2_launch.status_code == 202
        w1_ref = w1_launch.json()["session_ref"]
        w2_ref = w2_launch.json()["session_ref"]
        assert human.process_companion_once()
        assert human.process_companion_once()

        w1_t0 = human.query_companion_session(w1_ref)["writing_snapshot"]
        w2_t0 = human.query_companion_session(w2_ref)["writing_snapshot"]
        assert WSNAP_RE.fullmatch(w1_t0["snapshot_ref"])
        assert WSNAP_RE.fullmatch(w2_t0["snapshot_ref"])

        # Open /side on W1 at T0 and complete Turn 1 so /side delivered_ref == W1's T0.
        side_turn_1 = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/side/messages",
            headers={**headers, "Idempotency-Key": "side-t1"},
            json={"scope_ref": scope, "message": "Check T0 claims"},
        )
        assert side_turn_1.status_code == 202
        assert human.process_companion_once()

        # Advance background research: advance a new foreground Cycle + add a new visible work material!
        m_new_file = tmp_path / "new_evidence.txt"
        m_new_file.write_text("Fresh experiment table.", encoding="utf-8")
        _add_work_material(client, headers, runtime, quest_ref, m_new_file, "New Evidence", "mat-new-after-t0")
        new_cycle_ref = _next_foreground(runtime)

        # Follow-up on W2 WITHOUT refreshing -> W2 MUST NOT silently drift!
        w2_fu = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "w2-followup-no-drift"},
            json={"scope_ref": scope, "session_ref": w2_ref, "message": "Continue section 2"},
        )
        assert w2_fu.status_code == 202
        assert human.process_companion_once()
        w2_req = captured_requests[-1]
        assert "writing_snapshot_update" not in w2_req.draft
        assert human.query_companion_session(w2_ref)["writing_snapshot"]["snapshot_ref"] == w2_t0["snapshot_ref"]

        # Reject refresh on non-writing (assistant) session.
        asst_sess = client.post(
            "/api/v1/companion/sessions",
            headers={**headers, "Idempotency-Key": "create-asst"},
            json={"scope_ref": scope, "session_kind": "assistant", "title": "General Chat"},
        ).json()["session_ref"]
        bad_refresh = client.post(
            f"/api/v1/companion/sessions/{asst_sess}/snapshot/refresh",
            headers={**headers, "Idempotency-Key": "refresh-asst-bad"},
            json={"scope_ref": scope},
        )
        assert bad_refresh.status_code == 409

        # Manually refresh ONLY W1 (with idempotent replay).
        r1 = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/snapshot/refresh",
            headers={**headers, "Idempotency-Key": "refresh-w1-k1"},
            json={"scope_ref": scope},
        )
        assert r1.status_code == 200, r1.text
        r1_body = r1.json()
        _assert_no_64hex(r1_body)
        assert r1_body["refreshed"] is True
        assert r1_body["previous_snapshot_ref"] == w1_t0["snapshot_ref"]
        t1_ref = r1_body["snapshot"]["snapshot_ref"]
        assert WSNAP_RE.fullmatch(t1_ref) and t1_ref != w1_t0["snapshot_ref"]
        assert r1_body["session"]["writing_snapshot"]["has_pending_refresh"] is True
        assert any(item["cycle_ref"] == new_cycle_ref for item in r1_body["delta"]["added_cycles"])
        assert len(r1_body["delta"]["added_visible_work_materials"]) == 1

        # Idempotent replay returns exact same snapshot_ref without creating another snapshot!
        r1_replay = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/snapshot/refresh",
            headers={**headers, "Idempotency-Key": "refresh-w1-k1"},
            json={"scope_ref": scope},
        )
        assert r1_replay.status_code == 200
        assert r1_replay.json()["snapshot"]["snapshot_ref"] == t1_ref

        # W2 MUST remain completely unaffected!
        assert human.query_companion_session(w2_ref)["writing_snapshot"]["snapshot_ref"] == w2_t0["snapshot_ref"]

        # Queue follow-up on W1 -> while queued/busy, refresh MUST return 409 companion_session_busy!
        w1_fu = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "w1-followup-after-refresh"},
            json={"scope_ref": scope, "session_ref": w1_ref, "message": "Incorporate the latest updates"},
        )
        assert w1_fu.status_code == 202
        busy_refresh = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/snapshot/refresh",
            headers={**headers, "Idempotency-Key": "refresh-while-busy"},
            json={"scope_ref": scope},
        )
        assert busy_refresh.status_code == 409
        assert busy_refresh.json()["detail"]["code"] == "companion_session_busy"

        # Process W1 follow-up -> verify concise objective writing_snapshot_update is injected once!
        assert human.process_companion_once()
        w1_req = captured_requests[-1]
        update = w1_req.draft.get("writing_snapshot_update")
        assert isinstance(update, dict)
        _assert_no_64hex(update)
        assert update["previous_snapshot_ref"] == w1_t0["snapshot_ref"]
        assert update["snapshot_ref"] == t1_ref
        assert any(item["cycle_ref"] == new_cycle_ref for item in update["added_cycles"])
        assert len(update["added_visible_work_materials"]) == 1
        assert "scientific_artifacts" not in update
        assert len(canonical_json(update)) < 16 * 1024

        # Verify CodexCompanionAdapter follow-up delta preserves writing_snapshot_update without dumping old history!
        adapter = CodexCompanionAdapter(tmp_path / "adapter-ws")
        fu_delta = adapter._build_companion_followup_delta(w1_req, baseline=None)
        assert fu_delta["mode"] == "delta"
        assert fu_delta["extra"]["writing_snapshot_update"]["snapshot_ref"] == t1_ref

        # After completion, has_pending_refresh becomes False and next turn does NOT re-inject update!
        assert human.query_companion_session(w1_ref)["writing_snapshot"]["has_pending_refresh"] is False
        w1_fu2 = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "w1-followup-turn3"},
            json={"scope_ref": scope, "session_ref": w1_ref, "message": "Polish conclusion"},
        )
        assert w1_fu2.status_code == 202
        assert human.process_companion_once()
        assert "writing_snapshot_update" not in captured_requests[-1].draft

        # /side on W1 also receives the objective update on its next turn (stays aligned to parent)!
        side_turn_2 = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/side/messages",
            headers={**headers, "Idempotency-Key": "side-t2-after-refresh"},
            json={"scope_ref": scope, "message": "Check updated goal in side"},
        )
        assert side_turn_2.status_code == 202
        assert human.process_companion_once()
        side_update = captured_requests[-1].draft.get("writing_snapshot_update")
        assert isinstance(side_update, dict)
        assert side_update["snapshot_ref"] == t1_ref

        # Fork /side into independent writing session -> gets its own snapshot binding isolated from W1!
        fork_resp = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/side/fork",
            headers={**headers, "Idempotency-Key": "fork-side-iso"},
            json={"scope_ref": scope, "title": "Forked Draft"},
        )
        assert fork_resp.status_code == 200, fork_resp.text
        forked_ref = fork_resp.json()["session_ref"]
        forked_snap = human.query_companion_session(forked_ref)["writing_snapshot"]
        assert forked_snap is not None
        assert forked_snap["observed_at"] == r1_body["snapshot"]["observed_at"]
        # Refreshing W1 again must NOT mutate forked_ref's snapshot!
        r2 = client.post(
            f"/api/v1/companion/sessions/{w1_ref}/snapshot/refresh",
            headers={**headers, "Idempotency-Key": "refresh-w1-k2"},
            json={"scope_ref": scope},
        )
        assert r2.status_code == 200
        assert human.query_companion_session(forked_ref)["writing_snapshot"]["snapshot_ref"] == forked_snap["snapshot_ref"]
    finally:
        client.close()
        runtime.close()


def test_revoking_visibility_after_t0_lock_blocks_live_content_read_for_parent_and_side(
    tmp_path: Path,
) -> None:
    """Razor P1 #4 regression: hiding a linked_local material after T0 launch must
    immediately block on-demand research_memory.content.read for both parent writing and /side.
    """
    runtime_box: dict[str, object] = {}
    read_outcomes: dict[str, dict[str, object]] = {}
    target_version_box: dict[str, str] = {}

    class LiveCheckProvider(DeterministicDraftingAdapter):
        def runtime_binding(self):
            from types import SimpleNamespace

            return SimpleNamespace(as_dict=lambda: {"adapter": "live_vis_check"})

        def reply(self, request):
            rt = runtime_box["runtime"]
            ctx = _external_context(request.root_runtime_scope)
            channel = _channel(rt, ctx)
            raw = _call(
                rt,
                channel,
                "research_memory.content.read",
                source_ref=target_version_box["version_ref"],
                version_ref=target_version_box["version_ref"],
            )
            key = f"{'side' if request.read_only else 'parent'}:{len(read_outcomes)}"
            read_outcomes[key] = raw
            return IntentTurnResult(
                reply=f"checked:{key}",
                native_session_ref=request.native_session_ref or f"nat-vis-{len(read_outcomes)}",
                adapter_kind="live_vis_check",
            )

    runtime = _build_runtime(tmp_path / "runtime", drafting=LiveCheckProvider())
    runtime_box["runtime"] = runtime
    client, headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "vis-revoke")
        scope = f"quest:{quest_ref}"
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        # Mount visible work material dir AND intake it as a linked_local RM asset.
        mat_dir = tmp_path / "revoke_dir"
        mat_dir.mkdir()
        (mat_dir / "notes.txt").write_text("Initially visible notes\n", encoding="utf-8")
        mat_ref = _add_work_material(client, headers, runtime, quest_ref, mat_dir, "Revoke Dir", "mat-vis-1")
        linked = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="linked_local",
                display_name="revoke_dir",
                source_locator=str(mat_dir),
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="intake-revoke-dir",
        ).asset
        assert linked is not None
        target_version_box["version_ref"] = linked.version_ref

        launch = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "launch-vis-revoke"},
            json={
                "scope_ref": scope,
                "message": "Read while visible",
                "writing_request": {
                    "requirements": "Read locked linked_local",
                    "materials": [{"version_ref": linked.version_ref, "role": "source"}],
                },
            },
        )
        assert launch.status_code == 202, launch.text
        w_ref = launch.json()["session_ref"]
        assert human.process_companion_once()
        first_res = next(iter(read_outcomes.values()))
        assert not first_res.get("isError"), first_res

        # Now human hides the work material (visible_to_agents = False) WITHOUT refreshing snapshot!
        hide_resp = client.patch(
            f"/api/v1/work-materials/{mat_ref}/visibility",
            headers={**headers, "Idempotency-Key": "hide-after-t0"},
            json={"visible_to_agents": False},
        )
        assert hide_resp.status_code == 200, hide_resp.text

        # Subsequent live content.read from BOTH parent writing session AND /side MUST be rejected!
        fu = client.post(
            "/api/v1/companion/messages",
            headers={**headers, "Idempotency-Key": "parent-after-hide"},
            json={"scope_ref": scope, "session_ref": w_ref, "message": "Try reading hidden dir"},
        )
        assert fu.status_code == 202
        assert human.process_companion_once()

        side_msg = client.post(
            f"/api/v1/companion/sessions/{w_ref}/side/messages",
            headers={**headers, "Idempotency-Key": "side-after-hide"},
            json={"scope_ref": scope, "message": "Try reading hidden dir in side"},
        )
        assert side_msg.status_code == 202
        assert human.process_companion_once()

        parent_after = read_outcomes["parent:1"]
        side_after = read_outcomes["side:2"]
        assert parent_after.get("isError") is True, parent_after
        assert "content_source_unbound" in json.dumps(parent_after)
        assert side_after.get("isError") is True, side_after
        assert "content_source_unbound" in json.dumps(side_after)
    finally:
        client.close()
        runtime.close()


def test_concurrent_snapshot_refresh_rejects_stale_cas_without_overwriting_newer_snapshot(
    tmp_path: Path,
) -> None:
    """Razor Bucket-2 #2 regression: if another refresh commits while a slower refresh is
    preparing outside the write lock, the slower commit must fail with writing_snapshot_stale
    instead of overwriting the newer snapshot.
    """
    runtime = _build_runtime(tmp_path / "runtime", drafting=DeterministicDraftingAdapter())
    try:
        quest_ref, _ = _accept_root_question(runtime, "cas-refresh")
        scope = f"quest:{quest_ref}"
        human = runtime.owners.human_collaboration
        ladder = human._collaboration_ladder

        turn = human.send_companion_message(
            scope,
            "Launch CAS writing session",
            "cas-launch",
            writing_request={"requirements": "CAS test"},
        )
        sess_ref = str(turn["session_ref"])
        assert human.process_companion_once()
        initial_snap = human.query_companion_session(sess_ref)["writing_snapshot"]["snapshot_ref"]

        interleaved = {"done": False, "newer_ref": None}

        def interleaving_prepare(qref, existing_mats, question_ref):
            from meta_research.companion_writing import build_t0_writing_snapshot
            from meta_research.research_overview import ResearchOverviewReader

            # Prepare stale snapshot first, then simulate a faster concurrent refresh committing!
            reader = ResearchOverviewReader(
                human._research_graph,
                human._advancement_engine,
                human._research_memory,
                human._agent_runtime,
            )
            stale_prepared = build_t0_writing_snapshot(
                quest_ref=qref,
                science=reader.writing_context(qref, question_ref=question_ref),
                locked_materials=[],
                protected_asset_refs=[],
                protected_paths=[],
                database=human._database,
            )
            if not interleaved["done"]:
                interleaved["done"] = True
                fast = human.refresh_writing_session_snapshot(scope, sess_ref, "fast-refresh-k")
                interleaved["newer_ref"] = fast["snapshot"]["snapshot_ref"]
            return stale_prepared

        with pytest.raises(OwnerConflict) as cas_err:
            ladder.refresh_writing_session_snapshot(
                scope,
                sess_ref,
                "slow-refresh-k",
                prepare_refresh=interleaving_prepare,
            )
        assert cas_err.value.code == "writing_snapshot_stale"
        assert interleaved["newer_ref"] is not None
        assert interleaved["newer_ref"] != initial_snap
        assert human.query_companion_session(sess_ref)["writing_snapshot"]["snapshot_ref"] == interleaved["newer_ref"]
    finally:
        runtime.close()
