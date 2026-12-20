"""Before/After contract tests for r9 Ticket #09 migration 0101 and readers."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from meta_research.target_outcome_card import _handoff_reader, project_target_outcome_card


REPO_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = REPO_ROOT / "alembic.ini"


def _make_alembic_config(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "src" / "meta_research" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_alembic_single_linear_head_is_0101() -> None:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "src" / "meta_research" / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert heads == ["0101_r9_t09_bundle_dispatch_and_closure"]


def test_migration_0101_four_part_schema_constraints(tmp_path: Path) -> None:
    from sqlalchemy import create_engine

    db_path = tmp_path / "t09.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as sa_conn:
            cfg = _make_alembic_config(db_path)
            cfg.attributes["connection"] = sa_conn
            command.upgrade(cfg, "head")
    finally:
        engine.dispose()

    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        # 1) 0047 closed 10-code CHECK on rg_target_graph_rejections is relaxed.
        reject_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='rg_target_graph_rejections'"
        ).fetchone()[0]
        assert "baseline_method_version_conflict" not in reject_sql

        # 2) 0019 + 0029 unlaunched FK points to rg_targets instead of ar_target_launches.
        for table_name in ("ar_target_handoff_manifests", "ar_target_work_notices"):
            fks = conn.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
            target_fks = [row for row in fks if row[3] == "target_ref"]
            assert any(row[2] == "rg_targets" for row in target_fks), (
                f"{table_name}.target_ref must FK to rg_targets, got {target_fks!r}"
            )
            assert not any(row[2] == "ar_target_launches" for row in target_fks), (
                f"{table_name}.target_ref must NOT FK to ar_target_launches"
            )

        # 3) 0021 ar_bundle_reports 6 graph-binding columns are jointly conditionally nullable.
        info = {
            row[1]: row
            for row in conn.execute("PRAGMA table_info(ar_bundle_reports)").fetchall()
        }
        for col in (
            "target_graph_ref",
            "target_graph_generation",
            "target_set_hash",
            "coverage_hash",
            "target_graph_receipt_ref",
            "target_graph_receipt_hash",
        ):
            assert col in info, f"missing column {col}"
            assert info[col][3] == 0, f"{col} must be nullable for zero-dispatch BundleReport"

        # 4) 0021 / 0087 / 0089 legacy enum CHECKs allow new r9 values.
        report_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ar_bundle_reports'"
        ).fetchone()[0]
        assert "'closed'" in report_sql or "length(trim(disposition))" in report_sql

        disp_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ae_bundle_report_dispositions'"
        ).fetchone()[0]
        assert "'closed'" in disp_sql or "length(trim(disposition))" in disp_sql

        dispatch_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ar_bundle_dispatch_decisions'"
        ).fetchone()[0]
        assert "'propose_targets'" in dispatch_sql or "'close_bundle'" in dispatch_sql or "length(trim(action))" in dispatch_sql
    finally:
        conn.close()


def test_target_outcome_card_handoff_reader_unblocked_and_no_version_ref() -> None:
    reader = _handoff_reader("target_handoff_manifest_abc123")
    assert reader == {
        "operation_id": "research_memory.content.read",
        "arguments": {"source_ref": "target_handoff_manifest_abc123"},
    }
    assert "version_ref" not in reader["arguments"]
    assert _handoff_reader(None) is None
    assert _handoff_reader("") is None


def test_target_outcome_card_prelaunch_cancelled_omits_handoff_reader() -> None:
    card = project_target_outcome_card(
        None,
        target_ref="target_prelaunch_1",
        profile="stage",
        status="cancelled",
        barrier_kind="authorization_declined",
        barrier_origin="system",
        barrier_reason="Human declined high-risk op.",
        handoff_manifest_ref=None,
    )
    assert card["status"] == "cancelled"
    assert card["barrier"]["kind"] == "authorization_declined"
    assert card["barrier"]["origin"] == "system"
    assert "handoff_reader" not in card["barrier"]


def test_research_content_target_handoff_manifest_seven_key_whitelist_and_quest_scope() -> None:
    from meta_research.research_content import _project_target_handoff_manifest_business_view

    raw_handoff = {
        "target_ref": "target_x1",
        "handle_history": [{"session_ref": "sess_1", "fence_ref": "fence_secret"}],
        "workspace_ref": "ws_secret",
        "fence_ref": "fence_secret",
        "recovered_blockers": ["blk_old"],
        "terminal": {
            "kind": "SemanticBarrier",
            "reason": "Needs upstream schema change",
            "attempted_work": "Tried baseline run",
            "required_changes": ["change_metric"],
            "evidence_refs": ["asset_version_1"],
            "artifact_readers": [
                {
                    "operation_id": "research_memory.content.read",
                    "arguments": {"source_ref": "asset_version_1"},
                }
            ],
            "manifest_sha256": "a" * 64,
        },
    }
    projected = _project_target_handoff_manifest_business_view(
        target_ref="target_x1",
        handoff=raw_handoff,
    )
    allowed_keys = {
        "target_ref",
        "status",
        "barrier",
        "attempted_work",
        "required_changes",
        "evidence_refs",
        "artifact_readers",
    }
    assert set(projected) <= allowed_keys
    assert projected["target_ref"] == "target_x1"
    assert projected["status"] == "semantic_barrier"
    assert projected["barrier"]["kind"] == "semantic_barrier"
    assert projected["barrier"]["origin"] == "agent"
    serialized = json.dumps(projected)
    for forbidden in ("handle_history", "workspace_ref", "fence_ref", "recovered_blockers", "a" * 64):
        assert forbidden not in serialized
