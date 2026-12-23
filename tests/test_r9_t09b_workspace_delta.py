"""Tests for Meta Research r9 Ticket #09b.

Slice 1: Alembic 0102 migration, short physical workspace paths, path-safety guards,
and removal of read-DB hash recomputation shells.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.database import Database
from meta_research.experiment_logs import TargetExperimentLogs
from meta_research.migration import upgrade_database
from meta_research.native_session_cleanup import (
    _blocked_session_runs,
    _original_locators,
    _pending_human_uploads,
    _pending_intake_paths,
    _verified_candidate_path,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.root_workspace import RootWorkspaces
from meta_research.target_workspace_cleanup import cleanup_completed_workspaces
from migration_support import schema_head


EXPECTED_HEAD = "0102_r9_t09b_workspace_short_paths_and_delivered_scope"


def test_migration_0102_relaxes_root_name_and_adds_delivered_scope_column(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "r9_t09b.sqlite3"
    upgrade_database(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        version = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        repo_root = Path(__file__).resolve().parents[1]
        cfg = Config(str(repo_root / "alembic.ini"))
        cfg.set_main_option("script_location", str(repo_root / "src" / "meta_research" / "migrations"))
        script = ScriptDirectory.from_config(cfg)
        assert len(script.get_heads()) == 1
        assert EXPECTED_HEAD in {rev.revision for rev in script.walk_revisions()}
        assert version == [(schema_head(),)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        ws_cols = {
            row[1]: row for row in conn.execute("PRAGMA table_info(ar_target_run_workspaces)")
        }
        assert "root_name" in ws_cols

        ws_indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='ar_target_run_workspaces'"
            )
        }
        assert "uq_target_run_active_workspace" in ws_indexes
        assert "ix_ar_target_run_workspaces_target_status" in ws_indexes

        op_cols = {
            row[1]: row for row in conn.execute("PRAGMA table_info(ar_harness_provider_operations)")
        }
        assert "delivered_scope_json" in op_cols
        assert op_cols["delivered_scope_json"][3] == 0  # nullable

        # Verify short root_name works, while blank root_name and duplicate root_name are rejected.
        conn.execute("PRAGMA foreign_keys = OFF")
        h = "a" * 64
        conn.execute(
            "INSERT INTO ar_target_run_workspaces ("
            "workspace_ref, target_ref, target_run_ref, root_session_ref, target_attempt_ref, "
            "target_fence_ref, ordinal, root_name, status, payload_json, payload_hash, "
            "idempotency_key, request_hash, receipt_ref, receipt_hash, created_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "target_ws_abc123def456",
                "target_1",
                "run_1",
                "sess_1",
                "att_1",
                "fence_1",
                1,
                "target_ws_abc123def456",
                "active",
                "{}",
                h,
                "idem_1",
                h,
                "rcpt_1",
                h,
                1.0,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ar_target_run_workspaces ("
                "workspace_ref, target_ref, target_run_ref, root_session_ref, target_attempt_ref, "
                "target_fence_ref, ordinal, root_name, status, payload_json, payload_hash, "
                "idempotency_key, request_hash, receipt_ref, receipt_hash, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "target_ws_blank0000001",
                    "target_2",
                    "run_2",
                    "sess_2",
                    "att_2",
                    "fence_2",
                    1,
                    "   ",
                    "active",
                    "{}",
                    "b" * 64,
                    "idem_2",
                    "b" * 64,
                    "rcpt_2",
                    "b" * 64,
                    2.0,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ar_target_run_workspaces ("
                "workspace_ref, target_ref, target_run_ref, root_session_ref, target_attempt_ref, "
                "target_fence_ref, ordinal, root_name, status, payload_json, payload_hash, "
                "idempotency_key, request_hash, receipt_ref, receipt_hash, created_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "target_ws_dup000000001",
                    "target_3",
                    "run_3",
                    "sess_3",
                    "att_3",
                    "fence_3",
                    1,
                    "target_ws_abc123def456",
                    "active",
                    "{}",
                    "c" * 64,
                    "idem_3",
                    "c" * 64,
                    "rcpt_3",
                    "c" * 64,
                    3.0,
                ),
            )


def test_target_workspace_short_path_roundtrip_and_experiment_logs(tmp_path: Path) -> None:
    from test_target_root_finalizer import _root_finalizer_fixture

    runtime, _lifecycle, _memory, _authority, handle, directory, _evidence = _root_finalizer_fixture(
        tmp_path
    )
    try:
        target = runtime.target_run_authorities.agent_runtime
        ws = target.query_target_workspace(handle.target_run_ref)
        assert ws is not None
        assert ws.workspace_ref.startswith("target_ws_")
        assert len(ws.workspace_ref) == len("target_ws_") + 12
        assert directory.name == ws.workspace_ref
        assert len(directory.name) != 64

        ws2, path2 = target.read_target_workspace_location(handle.target_run_ref)
        assert ws2 == ws
        assert path2 == directory

        with target._database.read() as conn:
            stored_root_name = conn.execute(
                text("SELECT root_name FROM ar_target_run_workspaces WHERE workspace_ref = :w"),
                {"w": ws.workspace_ref},
            ).scalar_one()
        assert stored_root_name == ws.workspace_ref

        # Experiment logs discover and read logs under short directory name.
        log_file = directory / "logs" / "train.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text("epoch 1 loss=0.5\n", encoding="utf-8")

        logs_service = TargetExperimentLogs(target, target._workspace_root)
        listed = logs_service.list(handle.target_ref, target_run_ref=handle.target_run_ref)
        assert listed["status"] == "ready"
        assert listed["logs"][0]["relative_path"] == "logs/train.log"
        page = logs_service.read(handle.target_ref, listed["default_log_ref"])
        assert "epoch 1 loss=0.5" in page["text"]

        # Read-DB hash shell removed: modifying payload_hash/request_hash/receipt_hash
        # still reads cleanly without recomputing hashes.
        with target._database.fenced_write() as conn:
            conn.execute(
                text(
                    "UPDATE ar_target_run_workspaces "
                    "SET payload_hash = :h, request_hash = :h, receipt_hash = :h "
                    "WHERE workspace_ref = :w"
                ),
                {"h": "f" * 64, "w": ws.workspace_ref},
            )
        reloaded = target.query_target_workspace(handle.target_run_ref)
        assert reloaded is not None
        assert reloaded.workspace_ref == ws.workspace_ref
        assert reloaded.payload_hash == "f" * 64
        assert reloaded.receipt.payload_hash == "f" * 64
    finally:
        runtime.close()


def test_stage_and_supporting_workspaces_use_short_paths_without_purpose_n_plus_1(
    tmp_path: Path,
) -> None:
    bases = {
        kind: tmp_path / kind
        for kind in ("idea", "plan", "bundle", "reasoning", "companion", "acquisition")
    }
    for base in bases.values():
        base.mkdir(parents=True, exist_ok=True)

    run_ref = "idea_run_abcdefghijkl"
    (bases["idea"] / run_ref).mkdir()
    stage_run = SimpleNamespace(
        request_ref="req_1",
        cycle_ref="cycle_1",
        stage="idea",
        epoch=1,
    )
    ae = SimpleNamespace(
        query_stage_request_by_ref=lambda _ref: SimpleNamespace(
            request_ref="req_1",
            cycle_ref="cycle_1",
            stage="idea",
            epoch=1,
            accepted_question=SimpleNamespace(quest_ref="quest_1"),
        ),
        query_recent_workspace_cycles=lambda _q: ("cycle_1",),
        query_cycle_stage_requests=lambda _c: (stage_run,),
    )
    ar = SimpleNamespace(
        query_managed_run=lambda _r: {
            "run_kind": "idea_stage",
            "quest_ref": "quest_1",
            "root_session_ref": "root_1",
        },
        query_stage_run_by_ref=lambda _r: stage_run,
        query_idea_stage_run=lambda _r: SimpleNamespace(run_ref=run_ref),
        query_acquisition_session=lambda session_ref: SimpleNamespace(
            session_ref=session_ref, initialization_id="init_1"
        ),
    )
    hc = SimpleNamespace(
        query_companion_work_context=lambda sref: {
            "session_ref": sref,
            "scope_ref": "quest:quest_1",
            "status": "open",
            "quest_ref": None,
            "initialization_id": None,
            "preparation_root_session_ref": None,
        },
        query_manual_question_creation=lambda cref: {
            "context_ref": cref,
            "generation": 1,
            "quest_ref": "quest_1",
            "quest_initialization_id": "init_1",
            "drafting_session": {"ref": "draft_1", "status": "open"},
        },
    )
    ws = RootWorkspaces(
        advancement_engine=ae,
        agent_runtime=ar,
        human_collaboration=hc,
        research_graph=None,
        target_run_agent=None,
        bases=bases,
    )

    stage_loc = ws.read_stage_workspace_location(run_ref, "cycle_1", "idea")
    assert stage_loc.workspace_ref == run_ref
    assert stage_loc.directory == bases["idea"] / run_ref
    assert not stage_loc.workspace_ref.startswith("workspace:")

    init_loc = ws._initialization_location("init_1", "sess_1")
    assert init_loc.workspace_ref.startswith("init_ws_")
    assert init_loc.directory.name == init_loc.workspace_ref

    manual_binding = ws.bind_manual_creation("ctx_1", "draft_1", 1)
    assert manual_binding.location.workspace_ref.startswith("manual_ws_")
    assert manual_binding.location.directory.name == manual_binding.location.workspace_ref

    comp_binding = ws.bind_companion_session("quest:quest_1", "comp_1")
    assert comp_binding.location.workspace_ref.startswith("companion_ws_")
    assert comp_binding.location.directory.name == comp_binding.location.workspace_ref

    acq_binding = ws.bind_acquisition_session("acq_1")
    assert acq_binding.location.workspace_ref.startswith("acq_ws_")
    assert acq_binding.location.directory.name == acq_binding.location.workspace_ref

    dirs = ws._native_directories(stage_loc)
    assert len(dirs) == 1
    assert "purpose" not in dirs[0]
    assert "workspace_kind" not in dirs[0]


@pytest.mark.parametrize(
    "bad_name",
    ["../escape", "nested/dir", "nested\\dir", ".", "..", ""],
)
def test_cleanup_path_safety_guard_rejects_traversal_names(
    tmp_path: Path, bad_name: str
) -> None:
    target_root = tmp_path / "targets"
    target_root.mkdir()
    blocked = _blocked_session_runs(
        [("run_1", "target_ws_valid0000001", bad_name)],
        target_root,
        set(),
        (),
    )
    assert blocked == {"run_1": "workspace_cleanup_unsafe_boundary"}

    runtime = SimpleNamespace(
        _target_agent=SimpleNamespace(_workspace_root=target_root),
        _root_workspaces=None,
    )
    candidate = {
        "cycle_status": "completed",
        "root_kind": "target",
        "lifecycle_status": "completed",
        "commit_ref": "commit_1",
        "root_name": bad_name,
        "workspace_ref": "target_ws_valid0000001",
    }
    assert _verified_candidate_path(runtime, candidate) is None


def test_cleanup_path_safety_guard_rejects_symlink_workspace(tmp_path: Path) -> None:
    target_root = tmp_path / "targets"
    target_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link_name = "target_ws_symlink00001"
    (target_root / link_name).symlink_to(outside, target_is_directory=True)

    blocked = _blocked_session_runs(
        [("run_1", link_name, link_name)],
        target_root,
        set(),
        (),
    )
    assert blocked == {"run_1": "workspace_cleanup_unsafe_boundary"}

    runtime = SimpleNamespace(
        _target_agent=SimpleNamespace(_workspace_root=target_root),
        _root_workspaces=None,
    )
    candidate = {
        "cycle_status": "completed",
        "root_kind": "target",
        "lifecycle_status": "completed",
        "commit_ref": "commit_1",
        "root_name": link_name,
        "workspace_ref": link_name,
    }
    assert _verified_candidate_path(runtime, candidate) is None


def test_native_session_cleanup_drops_read_db_hash_recomputation(tmp_path: Path) -> None:
    db_path = tmp_path / "hashes.sqlite3"
    upgrade_database(db_path)
    db = Database(db_path)
    try:
        intake_file = tmp_path / "intake.bin"
        mounted_file = tmp_path / "mounted.bin"
        with db.fenced_write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rm_asset_intakes ("
                    "job_ref, idempotency_key, request_json, request_hash, status, "
                    "attempt_count, created_at, updated_at"
                    ") VALUES ('in_1', 'ik_1', :req, :h, 'queued', 0, 1.0, 1.0)"
                ),
                {"req": json.dumps({"source_locator": str(intake_file)}), "h": "0" * 64},
            )
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_submissions ("
                    "submission_ref, idempotency_key, command_hash, command_json, receiver_json, "
                    "anchor_kind, anchor_ref, state, created_at"
                    ") VALUES ('sub_1', 'sk_1', :h, :cmd, :recv, 'acquired', 'acq_1', 'pending', 1.0)"
                ),
                {
                    "h": "1" * 64,
                    "cmd": json.dumps(
                        {
                            "receiver": {"roots": [{"workspace_ref": "ws_1"}]},
                            "uploads": [{"relative_path": "a.txt"}],
                        }
                    ),
                    "recv": json.dumps({"roots": [{"workspace_ref": "ws_1"}]}),
                },
            )
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_roots (submission_ref, workspace_ref) "
                    "VALUES ('sub_1', 'ws_1')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_references ("
                    "reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents"
                    ") VALUES ('ref_1', 'sub_1', 0, :sel, :h, 0)"
                ),
                {"sel": json.dumps({"absolute_path": str(mounted_file)}), "h": "2" * 64},
            )

        with db.read_snapshot() as conn:
            assert _pending_intake_paths(conn) == (intake_file,)
            assert mounted_file in _original_locators(conn)
            assert _pending_human_uploads(conn) == {"ws_1"}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Slice 2: Single-Turn atomic delivery baseline & true delta diff (0 new tables)
# ---------------------------------------------------------------------------


def test_initial_scope_prompt_uses_slim_keys_and_compliant_materials_page_with_live_read(
    tmp_path: Path,
) -> None:
    from meta_research.delivery_scope import MOUNTED_MATERIALS_MARKER, MOUNTED_MATERIALS_PAGE_MARKER
    from meta_research.owners.common import canonical_json
    from meta_research.root_workspace import WorkspaceLocation
    from test_public_human_reply_delivery import _login
    from test_public_work_materials import _source
    from test_host_creation_and_passthrough import _make, _open
    from fastapi.testclient import TestClient
    from meta_research.web import create_app

    first_dir = tmp_path / "m_00"
    first_dir.mkdir()
    (first_dir / "f.txt").write_text("0", encoding="utf-8")
    runtime = _make(tmp_path / "rt_s2_init")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            anchor, binding, _ref = _open(client, runtime, first_dir, "material-0")
            headers_base = _login(client, runtime)
            for idx in range(1, 11):
                mat_file = tmp_path / f"mat_{idx:02d}.txt"
                mat_file.write_text(f"data-{idx}", encoding="utf-8")
                resp = client.post(
                    f"/api/v1/quest-initializations/{anchor.ref}/material-references",
                    headers={**headers_base, "Idempotency-Key": f"s2-mat-{idx}"},
                    json={
                        "receiver": runtime.owners.human_collaboration.material_receiver("creation", anchor.ref),
                        "selections": [_source(client, mat_file)],
                        "description": f"Material {idx}",
                    },
                )
                assert resp.status_code == 201

            prompt = runtime.root_workspaces.native_directory_prompt(binding.location)
            entries, _ = json.JSONDecoder().raw_decode(prompt.split("Work directories: ", 1)[1])
            assert len(entries) >= 1
            for entry in entries:
                assert set(entry) <= {"workspace_ref", "root_kind", "cycle_ref", "target_ref", "directory", "access"}
                assert "purpose" not in entry
                assert "workspace_kind" not in entry
                assert "work_ref" not in entry
                assert "quest_ref" not in entry

            mat_line = next(line for line in prompt.splitlines() if line.startswith(MOUNTED_MATERIALS_MARKER))
            shown_materials = json.loads(mat_line.split(MOUNTED_MATERIALS_MARKER, 1)[1])
            assert len(shown_materials) == 8

            page_line = next(line for line in prompt.splitlines() if line.startswith(MOUNTED_MATERIALS_PAGE_MARKER))
            page_info = json.loads(page_line.split(MOUNTED_MATERIALS_PAGE_MARKER, 1)[1])
            assert page_info["total_count"] == 11
            assert page_info["offset"] == 8
            assert page_info["limit"] == 20
            assert page_info["next_offset"] == 8
            assert page_info["reader"]["operation_id"] == "human_interaction.read"
            args = page_info["reader"]["arguments"]
            assert args["entry_kind"] == "materials"
            assert args["offset"] == 8
            assert args["limit"] == 20
            assert isinstance(args["query_revision"], str) and args["query_revision"].startswith("qrev_")
    finally:
        runtime.close()


def test_live_human_interaction_read_paginates_mounted_materials_page(tmp_path: Path) -> None:
    from meta_research.delivery_scope import MOUNTED_MATERIALS_PAGE_MARKER
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from meta_research.root_workspace import WorkspaceLocation
    from test_ad2_batch2_3 import (
        _DraftingProvider,
        _HostProbe,
        _authenticated_client,
        _confirm_direct_quest_without_preview,
        _human_interaction_op,
    )
    from test_public_work_materials import _source

    provider = _DraftingProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "t09b-live-page"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
        host_compute_probe=_HostProbe(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        completed = _confirm_direct_quest_without_preview(
            client, auth_headers, runtime, prefix="t09b-live"
        )
        quest_ref = str(completed["quest_ref"])
        for idx in range(1, 12):
            mat_file = tmp_path / f"quest_mat_{idx:02d}.txt"
            mat_file.write_text(f"quest-material-{idx}", encoding="utf-8")
            resp = client.post(
                "/api/v1/human-collaboration/guidance",
                headers={**auth_headers, "Idempotency-Key": f"t09b-live-mat-{idx}"},
                json={
                    "scope_ref": f"quest:{quest_ref}",
                    "text": f"Reference material {idx}.",
                    "strength": 3,
                    "semantic_scope": {"kind": "quest", "quest_ref": quest_ref},
                    "work_materials": {
                        "receiver": {"kind": "quest", "quest_ref": quest_ref},
                        "selections": [_source(client, mat_file)],
                        "description": f"Quest Material {idx}",
                    },
                },
            )
            assert resp.status_code == 201, resp.text

        ws_dir = tmp_path / "stage_ws"
        ws_dir.mkdir()
        location = WorkspaceLocation(
            "idea_run_live00000001",
            "idea",
            "root_live",
            "idea_run_live00000001",
            ws_dir,
            quest_ref=quest_ref,
            cycle_ref=str(completed.get("cycle_ref") or "cycle_live"),
        )
        prompt = runtime.root_workspaces.native_directory_prompt(location)
        page_line = next(
            line for line in prompt.splitlines() if line.startswith(MOUNTED_MATERIALS_PAGE_MARKER)
        )
        page_info = json.loads(page_line.split(MOUNTED_MATERIALS_PAGE_MARKER, 1)[1])
        args = page_info["reader"]["arguments"]
        assert args["entry_kind"] == "materials"
        assert args["offset"] == 8
        assert args["limit"] == 20
        assert args["query_revision"].startswith("qrev_")

        op, ctx = _human_interaction_op(runtime, quest_ref)
        page = op.handler(ctx, args)
        assert [item["reference_ref"] for item in page["items"]] == ["M9", "M10", "M11"]
        assert page["total"] == 11
        assert page["offset"] == 8
        assert page["limit"] == 20
        assert page["next_offset"] is None
        assert page["query_revision"] == args["query_revision"]
    finally:
        runtime.close()


def test_continuation_delta_6_turns_added_total_and_exact_page_offset() -> None:
    from meta_research.delivery_scope import (
        MOUNTED_MATERIALS_UPDATE_PREFIX,
        WORK_DIRECTORIES_UPDATE_PREFIX,
        build_delivered_scope_snapshot,
        render_continuation_scope_prompt,
    )

    def _dir(ref: str, access: str = "read") -> dict[str, object]:
        return {
            "workspace_ref": ref,
            "root_kind": "target",
            "target_ref": f"t_{ref}",
            "directory": f"/ws/{ref}",
            "access": access,
        }

    def _mat(idx: int) -> dict[str, object]:
        return {
            "reference_ref": f"M{idx}",
            "absolute_path": f"/data/m{idx}.csv",
            "kind": "file",
            "access": "read_only",
        }

    # Turn 1: D1 + M1..M3
    s1 = {
        "work_directories": [_dir("D1", "read")],
        "mounted_materials": [_mat(i) for i in range(1, 4)],
        "mounted_materials_query_revision": "qrev_000000000001",
    }
    b1 = build_delivered_scope_snapshot(s1)

    # Turn 2: no change -> completely omitted
    assert render_continuation_scope_prompt(s1, baseline_scope=b1, dirty=False) == ""

    # Turn 3: remove D1, add D2, add 10 new materials (M4..M13) -> total 13
    s3 = {
        "work_directories": [_dir("D2", "read_write")],
        "mounted_materials": [_mat(i) for i in range(1, 14)],
        "mounted_materials_query_revision": "qrev_000000000003",
    }
    delta3 = render_continuation_scope_prompt(s3, baseline_scope=b1, dirty=False)
    lines3 = dict(line.split("=", 1) for line in delta3.splitlines())
    wd3 = json.loads(lines3[WORK_DIRECTORIES_UPDATE_PREFIX.rstrip("=")])
    mm3 = json.loads(lines3[MOUNTED_MATERIALS_UPDATE_PREFIX.rstrip("=")])
    assert wd3 == {"mode": "delta", "added": [_dir("D2", "read_write")], "removed": ["D1"]}
    assert mm3["mode"] == "delta"
    assert [m["reference_ref"] for m in mm3["added"]] == [f"M{i}" for i in range(4, 12)]
    assert mm3["added_total"] == 10
    assert mm3["removed"] == []
    # added_all[8] is M12, whose 0-based index in s3["mounted_materials"] is 11.
    assert mm3["mounted_materials_page"]["offset"] == 11
    assert mm3["mounted_materials_page"]["limit"] == 20
    assert mm3["mounted_materials_page"]["query_revision"] == "qrev_000000000003"
    assert mm3["mounted_materials_page"]["reader"]["arguments"] == {
        "entry_kind": "materials",
        "offset": 11,
        "limit": 20,
        "query_revision": "qrev_000000000003",
    }
    b3 = build_delivered_scope_snapshot(s3)

    # Turn 4: hide M12 (beyond page 1) and add M15
    s4 = {
        "work_directories": [_dir("D2", "read_write")],
        "mounted_materials": [_mat(i) for i in range(1, 14) if i != 12] + [_mat(15)],
        "mounted_materials_query_revision": "qrev_000000000004",
    }
    delta4 = render_continuation_scope_prompt(s4, baseline_scope=b3, dirty=False)
    assert WORK_DIRECTORIES_UPDATE_PREFIX not in delta4
    mm4 = json.loads(delta4.split("=", 1)[1])
    assert mm4["mode"] == "delta"
    assert [m["reference_ref"] for m in mm4["added"]] == ["M15"]
    assert mm4["added_total"] == 1
    assert mm4["removed"] == ["M12"]
    assert mm4["mounted_materials_page"]["shown_count"] == 1
    assert mm4["mounted_materials_page"]["offset"] == 8
    assert mm4["mounted_materials_page"]["total_count"] == 13
    assert mm4["mounted_materials_page"]["query_revision"] == "qrev_000000000004"
    # Removal-only delta while > 8 materials remain reports shown_count == 0.
    s4_rem = {
        "work_directories": [_dir("D2", "read_write")],
        "mounted_materials": [m for m in s4["mounted_materials"] if m["reference_ref"] != "M15"],
        "mounted_materials_query_revision": "qrev_000000000004b",
    }
    rem_delta = render_continuation_scope_prompt(s4_rem, baseline_scope=build_delivered_scope_snapshot(s4), dirty=False)
    rem_mm = json.loads(rem_delta.split("=", 1)[1])
    assert rem_mm["added"] == []
    assert rem_mm["added_total"] == 0
    assert rem_mm["removed"] == ["M15"]
    assert rem_mm["mounted_materials_page"]["shown_count"] == 0
    assert rem_mm["mounted_materials_page"]["offset"] == 8
    b4 = build_delivered_scope_snapshot(s4)

    # Turn 5: permission change on D2 (read_write -> read) enters added
    s5 = {
        "work_directories": [_dir("D2", "read")],
        "mounted_materials": list(s4["mounted_materials"]),
        "mounted_materials_query_revision": "qrev_000000000004",
    }
    delta5 = render_continuation_scope_prompt(s5, baseline_scope=b4, dirty=False)
    assert MOUNTED_MATERIALS_UPDATE_PREFIX not in delta5
    wd5 = json.loads(delta5.split("=", 1)[1])
    assert wd5 == {"mode": "delta", "added": [_dir("D2", "read")], "removed": []}
    b5 = build_delivered_scope_snapshot(s5)

    # Turn 6: unchanged -> zero emission
    assert render_continuation_scope_prompt(s5, baseline_scope=b5, dirty=False) == ""


def test_target_dirty_session_replace_all_and_unknown_outcome_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from meta_research.delivery_scope import (
        MOUNTED_MATERIALS_UPDATE_PREFIX,
        WORK_DIRECTORIES_UPDATE_PREFIX,
    )
    from meta_research.harness import HarnessAdmissionError, HarnessRuntime
    from test_wave1a_stability import _Gateway, _TargetRootAdapter, _WorkspaceResolver, _owner_with_active_root

    database, owner, target_request, _handle = _owner_with_active_root(tmp_path / "t09b_target.sqlite3")
    try:
        state = {
            "dirs": [
                {"workspace_ref": "D1", "root_kind": "target", "target_ref": target_request.target_ref,
                 "directory": str(tmp_path / "D1"), "access": "read_write"},
            ],
            "materials": [
                {"reference_ref": f"M{i}", "absolute_path": f"/data/m{i}.txt", "kind": "file", "access": "read_only"}
                for i in range(1, 11)
            ],
            "qrev": "qrev_000000000010",
        }

        class _RootWorkspacesStub:
            def target_delivery_scope(self, _target_ref, _ws_ref, _directory):
                return {
                    "work_directories": list(state["dirs"]),
                    "mounted_materials": list(state["materials"]),
                    "mounted_materials_query_revision": state["qrev"],
                    "is_cycle": True,
                }

        monkeypatch.setattr("meta_research.harness.render_runtime_conditions", lambda *_a, **_k: "")
        monkeypatch.setattr("meta_research.harness.selected_stage_model", lambda *_a, **_k: target_request.model_ref)
        monkeypatch.setattr(owner, "verify_operation_terminal", lambda _op_ref: None)

        adapter = _TargetRootAdapter("codex")
        runtime = HarnessRuntime(owner, _Gateway(), (adapter,))
        runtime.bind_target_workspace_resolver(_WorkspaceResolver(tmp_path))
        runtime._root_workspaces = _RootWorkspacesStub()

        # Turn 1: initial
        runtime.run_or_resume_target_root(target_request.request_ref, prompt="T1", mcp_base_url="http://127.0.0.1:8999")
        latest_scope, is_dirty = owner.latest_target_delivered_scope(
            owner.query_run(target_request.request_ref).run_ref
        )
        assert not is_dirty
        assert latest_scope is not None
        assert len(latest_scope["mounted_materials"]) == 10

        # Turn 2: add D3, then fail!
        state["dirs"].append(
            {"workspace_ref": "D3", "root_kind": "target", "target_ref": "t_d3",
             "directory": str(tmp_path / "D3"), "access": "read"}
        )
        orig_invoke = adapter.invoke

        def fail_once(invocation):
            from meta_research.harness_adapters import HarnessAdapterUnavailable
            adapter.invocations.append(invocation)
            raise HarnessAdapterUnavailable("provider_timeout", durable_outcome="terminal", transport_receipt={})

        monkeypatch.setattr(adapter, "invoke", fail_once)
        monkeypatch.setattr(owner, "_verify_terminal_target_receipt", lambda *_a, **_k: None)
        with pytest.raises(HarnessAdmissionError):
            runtime.run_or_resume_target_root(target_request.request_ref, prompt="T2", mcp_base_url="http://127.0.0.1:8999")

        # Mark run executed so we can resume after simulated failed turn (dirty DB state).
        run_ref = owner.query_run(target_request.request_ref).run_ref
        with database.fenced_write() as conn:
            conn.execute(text("UPDATE ar_harness_runs SET status='executed' WHERE run_ref=:r"), {"r": run_ref})

        # Before Turn 3, revoke D3 and hide M9 -> dirty Turn 3 must emit mode:replace_all without D3 or M9!
        state["dirs"] = [d for d in state["dirs"] if d["workspace_ref"] != "D3"]
        state["materials"] = [m for m in state["materials"] if m["reference_ref"] != "M9"]
        state["qrev"] = "qrev_000000000009"
        monkeypatch.setattr(adapter, "invoke", orig_invoke)
        runtime.run_or_resume_target_root(target_request.request_ref, prompt="T3", mcp_base_url="http://127.0.0.1:8999")
        t3_prompt = adapter.invocations[-1].prompt
        assert WORK_DIRECTORIES_UPDATE_PREFIX in t3_prompt
        assert MOUNTED_MATERIALS_UPDATE_PREFIX in t3_prompt
        t3_wd_line = next(line for line in t3_prompt.splitlines() if line.startswith(WORK_DIRECTORIES_UPDATE_PREFIX))
        t3_mm_line = next(line for line in t3_prompt.splitlines() if line.startswith(MOUNTED_MATERIALS_UPDATE_PREFIX))
        t3_wd = json.loads(t3_wd_line.split("=", 1)[1])
        t3_mm = json.loads(t3_mm_line.split("=", 1)[1])
        assert t3_wd["mode"] == "replace_all"
        assert [d["workspace_ref"] for d in t3_wd["directories"]] == ["D1"]
        assert t3_mm["mode"] == "replace_all"
        assert len(t3_mm["mounted_materials"]) == 8
        assert t3_mm["total_count"] == 9
        assert "M9" not in [m["reference_ref"] for m in t3_mm["mounted_materials"]]
        assert t3_mm["mounted_materials_page"]["offset"] == 8
        assert t3_mm["mounted_materials_page"]["limit"] == 20
        assert t3_mm["mounted_materials_page"]["query_revision"] == "qrev_000000000009"

        # Turn 4: clean again -> zero delta emission!
        runtime.run_or_resume_target_root(target_request.request_ref, prompt="T4", mcp_base_url="http://127.0.0.1:8999")
        t4_prompt = adapter.invocations[-1].prompt
        assert WORK_DIRECTORIES_UPDATE_PREFIX not in t4_prompt
        assert MOUNTED_MATERIALS_UPDATE_PREFIX not in t4_prompt

        # Turn 5: unknown_outcome replay replays frozen_prompt verbatim without invocation_hash collision!
        def unknown_once(invocation):
            from meta_research.harness_adapters import HarnessAdapterUnavailable
            adapter.invocations.append(invocation)
            raise HarnessAdapterUnavailable("provider_outcome_unknown", durable_outcome="unknown")

        monkeypatch.setattr(adapter, "invoke", unknown_once)
        state["materials"].append(
            {"reference_ref": "M11", "absolute_path": "/data/m11.txt", "kind": "file", "access": "read_only"}
        )
        state["qrev"] = "qrev_000000000011"
        with pytest.raises(HarnessAdmissionError):
            runtime.run_or_resume_target_root(target_request.request_ref, prompt="T5", mcp_base_url="http://127.0.0.1:8999")
        t5_frozen_prompt = adapter.invocations[-1].prompt

        # Mutate scope again before reconciliation!
        state["dirs"].append(
            {"workspace_ref": "D_LATE", "root_kind": "target", "target_ref": "t_late",
             "directory": str(tmp_path / "D_LATE"), "access": "read"}
        )
        state["materials"].append(
            {"reference_ref": "M12", "absolute_path": "/data/m12.txt", "kind": "file", "access": "read_only"}
        )
        state["qrev"] = "qrev_000000000012"
        monkeypatch.setattr(adapter, "invoke", orig_invoke)
        monkeypatch.setattr(adapter, "invoke_terminal", orig_invoke, raising=False)
        runtime.run_or_resume_target_root(target_request.request_ref, prompt="T5", mcp_base_url="http://127.0.0.1:8999")
        assert adapter.invocations[-1].prompt == t5_frozen_prompt
        # Turn 5 reconciliation preserved the frozen delivered_scope_json (no D_LATE / M12).
        t5_baseline, t5_dirty = owner.latest_target_delivered_scope(target_request.target_run_ref)
        assert not t5_dirty and t5_baseline is not None
        assert [d["workspace_ref"] for d in t5_baseline["work_directories"]] == ["D1"]
        assert "M11" in [m["reference_ref"] for m in t5_baseline["mounted_materials"]]
        assert "M12" not in [m["reference_ref"] for m in t5_baseline["mounted_materials"]]

        # Turn 6 emits clean mode=delta for D_LATE and M12 (NOT replace_all).
        runtime.run_or_resume_target_root(target_request.request_ref, prompt="T6", mcp_base_url="http://127.0.0.1:8999")
        t6_prompt = adapter.invocations[-1].prompt
        t6_wd = json.loads(next(l for l in t6_prompt.splitlines() if l.startswith(WORK_DIRECTORIES_UPDATE_PREFIX)).split("=", 1)[1])
        t6_mm = json.loads(next(l for l in t6_prompt.splitlines() if l.startswith(MOUNTED_MATERIALS_UPDATE_PREFIX)).split("=", 1)[1])
        assert t6_wd["mode"] == "delta"
        assert [d["workspace_ref"] for d in t6_wd["added"]] == ["D_LATE"]
        assert t6_mm["mode"] == "delta"
        assert [m["reference_ref"] for m in t6_mm["added"]] == ["M12"]
        assert t6_mm["added_total"] == 1
    finally:
        database.close()


def test_mounted_materials_snapshot_pins_read_snapshot_against_concurrent_insert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import meta_research.work_materials as work_materials_mod
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from meta_research.root_workspace import WorkspaceLocation
    from test_ad2_batch2_3 import (
        _DraftingProvider,
        _HostProbe,
        _authenticated_client,
        _confirm_direct_quest_without_preview,
    )
    from test_public_work_materials import _source

    provider = _DraftingProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "t09b-snap-race"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
        host_compute_probe=_HostProbe(),
    )
    client, auth_headers = _authenticated_client(runtime)
    try:
        completed = _confirm_direct_quest_without_preview(
            client, auth_headers, runtime, prefix="t09b-snap"
        )
        quest_ref = str(completed["quest_ref"])
        f1 = tmp_path / "snap_1.txt"
        f2 = tmp_path / "snap_2.txt"
        f1.write_text("one", encoding="utf-8")
        f2.write_text("two", encoding="utf-8")
        r1 = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "t09b-snap-1"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "First material.",
                "strength": 3,
                "semantic_scope": {"kind": "quest", "quest_ref": quest_ref},
                "work_materials": {
                    "receiver": {"kind": "quest", "quest_ref": quest_ref},
                    "selections": [_source(client, f1)],
                    "description": "Snap 1",
                },
            },
        )
        assert r1.status_code == 201, r1.text

        orig_alias_map = work_materials_mod.scope_material_alias_map
        inserted = {"done": False}

        def alias_map_then_concurrent_insert(conn, **kwargs):
            result = orig_alias_map(conn, **kwargs)
            if not inserted["done"]:
                inserted["done"] = True
                # Commit a second material on a separate SQLite write connection while
                # mounted_materials_snapshot holds its read_snapshot() transaction.
                import sqlite3

                db_path = str(runtime._database._engine.url.database)
                with sqlite3.connect(db_path, timeout=5.0) as wconn:
                    wconn.execute(
                        "INSERT INTO hc_work_material_submissions ("
                        "submission_ref, idempotency_key, command_hash, command_json, receiver_json, "
                        "anchor_kind, anchor_ref, state, created_at"
                        ") VALUES ('sub_race', 'ik_race', ?, ?, ?, 'quest', ?, 'ready', 999999.0)",
                        (
                            "e" * 64,
                            json.dumps({"description": "Late concurrent material"}),
                            json.dumps({"quest_ref": quest_ref}),
                            quest_ref,
                        ),
                    )
                    wconn.execute(
                        "INSERT INTO hc_work_material_references ("
                        "reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents"
                        ") VALUES (?, 'sub_race', 0, ?, ?, 1)",
                        (
                            "material:" + "f" * 64,
                            json.dumps({"absolute_path": str(f2), "kind": "file"}),
                            "f" * 64,
                        ),
                    )
                    wconn.commit()
            return result

        monkeypatch.setattr(work_materials_mod, "scope_material_alias_map", alias_map_then_concurrent_insert)
        ws_dir = tmp_path / "snap_ws"
        ws_dir.mkdir()
        location = WorkspaceLocation(
            "idea_run_snap00000001",
            "idea",
            "root_snap",
            "idea_run_snap00000001",
            ws_dir,
            quest_ref=quest_ref,
            cycle_ref=str(completed.get("cycle_ref") or "cycle_snap"),
        )
        snap = runtime.root_workspaces.mounted_materials_snapshot(location)
        refs = [item["reference_ref"] for item in snap["items"]]
        assert refs == ["M1"]
        assert all(not str(ref).startswith("material:") for ref in refs)
    finally:
        runtime.close()


def test_stage_fsync_order_and_dirty_scan_across_unclosed_invocations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from meta_research.delivery_scope import (
        DELIVERED_SCOPE_FILENAME,
        MOUNTED_MATERIALS_UPDATE_PREFIX,
        WORK_DIRECTORIES_UPDATE_PREFIX,
        build_delivered_scope_snapshot,
    )
    from meta_research.root_workspace import WorkspaceBinding, WorkspaceLocation
    from meta_research.sealed_provider_operations import (
        PROVIDER_OPERATION_SCHEMA,
        ProviderTransportLimits,
        _write_completed_operation,
        inspect_stage_delivered_scope,
    )
    from meta_research.provider_supervisor import ensure_transport_key
    from resume_stage_capture import make_adapter

    adapter, _, runner = make_adapter("idea", tmp_path, [{"ok": True}] * 5)
    work = tmp_path / "work"
    work.mkdir()
    binding = WorkspaceBinding(
        WorkspaceLocation("idea_run_000000000001", "idea", "root:1", "idea_run_000000000001",
                          work, quest_ref="quest:1", cycle_ref="cycle:1"),
        "a" * 64,
    )
    scope_state = {
        "work_directories": [
            {"workspace_ref": "D1", "root_kind": "idea", "cycle_ref": "cycle:1",
             "directory": str(work), "access": "read_write"},
        ],
        "mounted_materials": [
            {"reference_ref": f"M{i}", "absolute_path": f"/data/m{i}.txt", "kind": "file", "access": "read_only"}
            for i in range(1, 10)
        ],
        "mounted_materials_query_revision": "qrev_000000000009",
        "is_cycle": True,
    }
    monkeypatch.setattr("meta_research.idea_skill.render_runtime_conditions", lambda *a, **k: "")
    adapter._workspaces = SimpleNamespace(
        current_delivery_scope=lambda _loc: {
            "work_directories": list(scope_state["work_directories"]),
            "mounted_materials": list(scope_state["mounted_materials"]),
            "mounted_materials_query_revision": scope_state["mounted_materials_query_revision"],
            "is_cycle": True,
        }
    )

    events: list[str] = []
    real_replace = os.replace
    real_fsync = os.fsync

    def spy_replace(src, dst):
        events.append(f"replace:{Path(dst).name}")
        return real_replace(src, dst)

    def spy_fsync(fd):
        events.append("fsync")
        return real_fsync(fd)

    monkeypatch.setattr(os, "replace", spy_replace)
    monkeypatch.setattr(os, "fsync", spy_fsync)

    schema = {"type": "object", "additionalProperties": False, "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    r1 = adapter._invoke(
        operation_name="primary", prompt="P1", schema=schema, native_session_ref=None,
        job_ref="job_1", run_ref="idea_run_000000000001", workspace_binding=binding,
        operation_input={"event": "job_1"},
    )
    session = r1[1]
    assert events.index(f"replace:{DELIVERED_SCOPE_FILENAME}") < events.index("replace:completed.json")
    # Ensure a directory/file fsync occurred between delivered-scope.json replace and completed.json replace.
    ds_idx = events.index(f"replace:{DELIVERED_SCOPE_FILENAME}")
    comp_idx = events.index("replace:completed.json")
    assert "fsync" in events[ds_idx:comp_idx]

    # Inject an unclosed invocation.json on the same native_session_ref in an unrelated job_ref!
    _, key = ensure_transport_key(adapter._workspace)
    orphan_dir = adapter._workspace / "provider-operations" / canonical_hash({"job_ref": "unrelated_orphan"}) / "primary"
    orphan_dir.mkdir(parents=True)
    orphan_payload = {
        "schema_ref": PROVIDER_OPERATION_SCHEMA,
        "job_ref": "unrelated_orphan",
        "operation_name": "primary",
        "native_session_ref": session,
        "transport_mode": "durable_supervisor",
        "prompt_max_bytes": 1024 * 1024,
        "stream_max_bytes": 1024 * 1024,
        "result_max_bytes": 1024 * 1024,
    }
    import hmac, hashlib
    seal = hmac.new(key, canonical_json(orphan_payload).encode("utf-8"), hashlib.sha256).hexdigest()
    (orphan_dir / "invocation.json").write_text(
        canonical_json({"payload": orphan_payload, "seal": seal}), encoding="utf-8"
    )

    _, dirty, dirty_invs, _ = inspect_stage_delivered_scope(adapter._workspace, session, key=key)
    assert dirty is True
    assert canonical_hash(orphan_payload) in dirty_invs

    # Next turn must emit mode:replace_all for both work_directories and mounted_materials.
    scope_state["mounted_materials"] = [
        m for m in scope_state["mounted_materials"] if m["reference_ref"] != "M9"
    ]
    scope_state["mounted_materials_query_revision"] = "qrev_000000000008"
    adapter._invoke(
        operation_name="primary", prompt="P2", schema=schema, native_session_ref=session,
        job_ref="job_2", run_ref="idea_run_000000000001", workspace_binding=binding,
        operation_input={"event": "job_2"},
    )
    p2_prompt = runner.calls[-1][1]
    assert WORK_DIRECTORIES_UPDATE_PREFIX in p2_prompt
    assert MOUNTED_MATERIALS_UPDATE_PREFIX in p2_prompt
    wd2 = json.loads(next(l for l in p2_prompt.splitlines() if l.startswith(WORK_DIRECTORIES_UPDATE_PREFIX)).split("=", 1)[1])
    mm2 = json.loads(next(l for l in p2_prompt.splitlines() if l.startswith(MOUNTED_MATERIALS_UPDATE_PREFIX)).split("=", 1)[1])
    assert wd2["mode"] == "replace_all"
    assert mm2["mode"] == "replace_all"
    assert "M9" not in [m["reference_ref"] for m in mm2["mounted_materials"]]

    # Turn 3: after Turn 2 acknowledged the orphan invocation, Turn 3 returns cleanly to delta (empty)!
    adapter._invoke(
        operation_name="primary", prompt="P3", schema=schema, native_session_ref=session,
        job_ref="job_3", run_ref="idea_run_000000000001", workspace_binding=binding,
        operation_input={"event": "job_3"},
    )
    p3_prompt = runner.calls[-1][1]
    assert WORK_DIRECTORIES_UPDATE_PREFIX not in p3_prompt
    assert MOUNTED_MATERIALS_UPDATE_PREFIX not in p3_prompt


# ---------------------------------------------------------------------------
# Slice 3: 3-Cycle workspace GC dual-point protection of HC mounted originals
# ---------------------------------------------------------------------------


def test_gc_protects_acquired_and_hidden_hc_mounted_originals_and_detects_mid_scan_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import meta_research.target_workspace_cleanup as cleanup_module
    from test_completed_workspace_cleanup import _complete, _target_cleanup

    runtime, _handle, _manifest, workspace, _finalizer, _memory, _completed = _complete(tmp_path)
    try:
        acquired_file = workspace / "acquired_hidden" / "paper.pdf"
        acquired_file.parent.mkdir(parents=True)
        acquired_file.write_bytes(b"%PDF-1.4 acquired hidden original")
        scratch = workspace / "scratch_removable.bin"
        scratch.write_bytes(b"remove me")

        # Insert an HC mounted material with anchor_kind='acquired' AND visible_to_agents=0!
        with runtime._database.fenced_write() as conn:
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_submissions ("
                    "submission_ref, idempotency_key, command_hash, command_json, receiver_json, "
                    "anchor_kind, anchor_ref, state, created_at"
                    ") VALUES ('hc_sub_acq', 'hc_ik_acq', :h, '{}', '{}', 'acquired', 'acq_run_1', 'ready', 1.0)"
                ),
                {"h": "a" * 64},
            )
            conn.execute(
                text(
                    "INSERT INTO hc_work_material_references ("
                    "reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents"
                    ") VALUES ('hc_ref_acq', 'hc_sub_acq', 0, :sel, :h, 0)"
                ),
                {"sel": json.dumps({"absolute_path": str(acquired_file), "kind": "file"}), "h": "b" * 64},
            )

        # Simulate a second HC mounted material (pending, hidden) registered during the slow scan.
        late_file = workspace / "late_mounted" / "late.csv"
        late_file.parent.mkdir(parents=True)
        late_file.write_bytes(b"a,b\n1,2\n")
        real_bytes = cleanup_module._workspace_bytes
        injected = {"done": False}

        def mount_during_scan(path: Path, *args, **kwargs):
            amount = real_bytes(path, *args, **kwargs)
            if path == workspace and not injected["done"]:
                injected["done"] = True
                with runtime._database.fenced_write() as conn:
                    conn.execute(
                        text(
                            "INSERT INTO hc_work_material_submissions ("
                            "submission_ref, idempotency_key, command_hash, command_json, receiver_json, "
                            "anchor_kind, anchor_ref, state, created_at"
                            ") VALUES ('hc_sub_late', 'hc_ik_late', :h, '{}', '{}', 'manual', 'man_1', 'pending', 2.0)"
                        ),
                        {"h": "c" * 64},
                    )
                    conn.execute(
                        text(
                            "INSERT INTO hc_work_material_references ("
                            "reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents"
                            ") VALUES ('hc_ref_late', 'hc_sub_late', 0, :sel, :h, 0)"
                        ),
                        {"sel": json.dumps({"absolute_path": str(late_file), "kind": "file"}), "h": "d" * 64},
                    )
            return amount

        with monkeypatch.context() as patch:
            patch.setattr(cleanup_module, "_workspace_bytes", mount_during_scan)
            skipped_report = _target_cleanup(runtime, dry_run=False)
        skipped_ws = next(item for item in skipped_report if item["path"] == str(workspace))
        assert skipped_ws["action"] == "skipped"
        assert skipped_ws["reason"] == "linked_local_scope_changed"
        assert acquired_file.read_bytes() == b"%PDF-1.4 acquired hidden original"
        assert late_file.read_bytes() == b"a,b\n1,2\n"
        assert scratch.exists()

        # Second sweep sees both protected HC originals, prunes scratch, preserves both hidden originals!
        final_report = _target_cleanup(runtime, dry_run=False)
        final_ws = next(item for item in final_report if item["path"] == str(workspace))
        assert final_ws["action"] == "pruned"
        assert acquired_file.read_bytes() == b"%PDF-1.4 acquired hidden original"
        assert late_file.read_bytes() == b"a,b\n1,2\n"
        assert not scratch.exists()
    finally:
        runtime.close()
