"""Ticket #11 tests for pure-SQL 13-count rg_overview (<= 3,072 B) and post-loop mounting."""
from __future__ import annotations

import json
import pytest
from sqlalchemy import text

from meta_research.context_presentation import CONTEXT_VIEW_MAX_BYTES, stage_context_view
from meta_research.database import Database
from meta_research.migration import upgrade_database
from meta_research.owners.common import canonical_json
from meta_research.rg_overview import (
    RG_OVERVIEW_MAX_BYTES,
    RG_OVERVIEW_SCHEMA_REF,
    build_rg_overview,
    unavailable_rg_overview,
)


class _GraphStub:
    def __init__(self, database: Database) -> None:
        self._database = database


def _seed_db(tmp_path) -> Database:
    db_path = tmp_path / "rg_overview.sqlite"
    upgrade_database(db_path)
    return Database(db_path)


def test_rg_overview_13_counts_pure_sql_and_byte_floor_all_modes(tmp_path) -> None:
    db = _seed_db(tmp_path)
    quest_ref = "quest_abcdef123456"
    q_ref = "question_abcdef123456"
    with db.write() as conn:
        conn.execute(
            text(
                "INSERT INTO rg_quests "
                "(quest_ref, initialization_id, draft_revision, draft_hash, proposal_ref, proposal_hash, "
                " preview_ref, preview_hash, goal_json, confirmation_ref, confirmation_hash, "
                " receipt_ref, receipt_hash, accepted_at) "
                "VALUES "
                "(:q, 'init_1', 1, :h, 'prop_1', :h, 'prev_1', :h, '{}', 'conf_1', :h, 'qrcpt_1', :r, 1.0)"
            ),
            {"q": quest_ref, "h": "0" * 64, "r": "9" * 64},
        )
        conn.execute(
            text(
                "INSERT INTO owner_human_requests "
                "(request_ref, issuer, request_id, revision, is_current, quest_ref, kind, status, "
                " obligation, business_purpose, target_assertion_json, target_assertion_hash, "
                " acceptance_conditions_json, acceptance_conditions_hash, identity_hash, created_at, updated_at) "
                "VALUES "
                "('human_request_old1', 'ae', 'r1', 1, 0, :q, 'offline_action', 'open', 'o', 'p', '{}', :h1, '{}', :h1, :h1, 1.0, 1.0), "
                "('human_request_cur1', 'ae', 'r1', 2, 1, :q, 'offline_action', 'open', 'o', 'p', '{}', :h1, '{}', :h1, :h1, 2.0, 2.0), "
                "('human_request_cur2', 'ae', 'r2', 1, 1, :q, 'offline_action', 'satisfied', 'o', 'p', '{}', :h2, '{}', :h2, :h2, 3.0, 3.0)"
            ),
            {"q": quest_ref, "h1": "a" * 64, "h2": "b" * 64},
        )
        conn.execute(
            text(
                "INSERT INTO rg_literature_facts "
                "(ref, quest_ref, kind, payload_json, payload_hash, receipt_ref, receipt_hash, accepted_at) "
                "VALUES "
                "('literature_1', :q, 'register', :p1, :h1, 'rcpt_1', :r1, 1.0), "
                "('literature_2', :q, 'register', :p2, :h2, 'rcpt_2', :r2, 2.0)"
            ),
            {
                "q": quest_ref,
                "p1": json.dumps({"record_ref": "DOI:10.1000/ABC"}),
                "p2": json.dumps({"record_ref": "  doi:10.1000/abc  "}),
                "h1": "c" * 64,
                "h2": "d" * 64,
                "r1": "e" * 64,
                "r2": "f" * 64,
            },
        )
        # Verify pure-SQL snapshot_count + rm_question_literature_revisions.records_json parsing
        conn.execute(
            text(
                "INSERT INTO rm_literature_snapshots "
                "(snapshot_ref, request_ref, initialization_id, draft_revision, draft_hash, scope_hash, "
                " run_ref, attempt_ref, fence_ref, result_hash, execution_receipt_ref, execution_receipt_hash, "
                " completion, summary_ref, summary_hash, summary_object_path, papers_ref, papers_hash, "
                " papers_object_path, fulltexts_ref, fulltexts_hash, fulltexts_object_path, "
                " limitations_json, limitations_hash, web_evidence_json, web_evidence_hash, "
                " snapshot_hash, receipt_ref, receipt_hash, accepted_at, "
                " creation_context_kind, creation_context_ref, quest_ref) "
                "VALUES "
                "('snap_1', 'dreq_1', 'init_1', 1, :h, :h, 'drun_1', 'datt_1', 'fence_1', :h, 'ercpt_1', :h, "
                " 'complete', 'sum_1', :h, 's.json', 'pap_1', :h, 'p.json', 'ft_1', :h, 'f.json', "
                " '[]', :h, '[]', :h, :h, 'sr_1', :r, 1.0, 'quest_initialization', 'init_1', :q)"
            ),
            {"q": quest_ref, "h": "1" * 64, "r": "2" * 64},
        )
        conn.execute(
            text(
                "INSERT INTO rm_question_literature_revisions "
                "(revision_ref, question_ref, quest_ref, question_content_ref, question_content_hash, "
                " question_receipt_ref, question_receipt_hash, revision_number, source_snapshot_ref, "
                " source_snapshot_hash, source_snapshot_receipt_ref, source_snapshot_receipt_hash, "
                " records_json, records_hash, idempotency_key, request_hash, receipt_ref, receipt_hash, accepted_at) "
                "VALUES "
                "('qlrev_1', :qr, :q, 'qc_1', :h, 'qr_1', :h, 1, 'snap_1', :h, 'sr_1', :r, :recs1, :h1, 'ik_1', :h, 'rr_1', :r, 1.0), "
                "('qlrev_2', :qr, :q, 'qc_1', :h, 'qr_1', :h, 2, 'snap_1', :h, 'sr_1', :r, :recs2, :h2, 'ik_2', :h, 'rr_2', :r, 2.0)"
            ),
            {
                "q": quest_ref,
                "qr": q_ref,
                "recs1": json.dumps([{"ref": "DOI:10.1000/OLD"}]),
                "recs2": json.dumps([{"ref": "DOI:10.1000/abc"}, {"ref": "DOI:10.1000/NEW"}]),
                "h": "1" * 64,
                "h1": "2" * 64,
                "h2": "3" * 64,
                "r": "4" * 64,
            },
        )

    overview = build_rg_overview(
        _GraphStub(db),
        quest_ref=quest_ref,
        current_question_ref=q_ref,
    )
    assert overview["schema_ref"] == RG_OVERVIEW_SCHEMA_REF
    assert overview["status"] == "ready"
    assert overview["human_interaction"]["requests"] == 2  # excludes is_current=0
    assert overview["human_interaction"]["open_requests"] == 1
    assert overview["literature"]["paper_count"] == 2  # canonicalized dedup across register + latest revision (abc, new; excludes old rev)
    assert overview["datasets"]["for"] == "被作用物: 已转正静态数据快照、选区、引用与派生血缘(未转正候选D1..在Target详情查)"
    assert overview["environments"]["for"] == "作用场: 已转正运行/仿真/接入/物理环境快照、选区、引用与演进血缘(未转正候选E1..在Target详情查)"
    assert "L1.." in overview["literature"]["for"]
    assert "goal_reader" in overview
    assert "quests_reader" not in overview
    assert len(canonical_json(overview).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES

    companion_ov = build_rg_overview(
        _GraphStub(db),
        quest_ref=quest_ref,
        current_question_ref=None,
        role="companion",
    )
    assert "quests_reader" in companion_ov
    assert "goal_reader" not in companion_ov
    assert len(canonical_json(companion_ov).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES

    # Failure mode preserves isomorphic 13 null counts and exposes class name without stack/secrets.
    failed = unavailable_rg_overview(
        quest_ref,
        "overview_build_failed:OperationalError",
        current_question_ref=q_ref,
    )
    assert failed["status"] == "unavailable"
    assert failed["reason"] == "overview_build_failed:OperationalError"
    assert failed["questions"]["count"] is None
    assert failed["questions"]["active"] is None
    assert failed["questions"]["cycles"] is None
    assert failed["baselines"]["count"] is None
    assert failed["baselines"]["runs"] is None
    assert failed["datasets"]["count"] is None
    assert failed["environments"]["count"] is None
    assert failed["literature"]["paper_count"] is None
    assert failed["literature"]["snapshot_count"] is None
    assert failed["human_interaction"]["requests"] is None
    assert failed["human_interaction"]["open_requests"] is None
    assert failed["human_interaction"]["guidance"] is None
    assert failed["human_interaction"]["materials"] is None
    assert len(canonical_json(failed).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES

    # Six-digit counts still comfortably <= 3,072 B.
    heavy = dict(overview)
    heavy["questions"] = {**overview["questions"], "count": 999999, "active": 999999, "cycles": 999999}
    heavy["baselines"] = {**overview["baselines"], "count": 999999, "runs": 999999}
    heavy["literature"] = {**overview["literature"], "paper_count": 999999, "snapshot_count": 999999}
    heavy["human_interaction"] = {**overview["human_interaction"], "requests": 999999, "open_requests": 999999, "guidance": 999999, "materials": 999999}
    assert len(canonical_json(heavy).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES


def test_context_presentation_mounts_rg_overview_after_eviction_loop(monkeypatch) -> None:
    import meta_research.context_presentation as cp

    ov = unavailable_rg_overview("quest_123456789012", "overview_build_failed:RuntimeError")
    pack = {
        "cycle_position": {"round": 1, "cycle_focus": "focus"},
        "extra_note": "x" * 4000,
    }
    monkeypatch.setattr(cp, "CONTEXT_VIEW_MAX_BYTES", 1200)
    view = stage_context_view(
        "idea",
        pack,
        context_pack_ref="ctx_123456789012",
        context_pack_hash="a" * 64,
        rg_overview=ov,
    )
    assert view["rg_overview"] == ov
    assert "omitted_from_preview" not in view["rg_overview"]


def test_rg_overview_counts_materials_and_papers_pure_sql_without_alias_hydration(tmp_path, monkeypatch) -> None:
    """Review #11: rg_overview counts visible ready materials & distinct papers in pure SQL."""
    import sqlite3
    from types import SimpleNamespace
    import meta_research.work_materials as wm

    db_path = tmp_path / "ov_pure_sql.sqlite"
    upgrade_database(db_path)
    db = Database(db_path)
    quest_ref = "quest_puresql00001"
    h = "c" * 64
    with sqlite3.connect(db_path) as raw_conn:
        raw_conn.execute(
            "INSERT INTO hc_work_material_submissions "
            "(submission_ref, idempotency_key, command_hash, command_json, receiver_json, anchor_kind, anchor_ref, state, created_at) "
            "VALUES "
            "('sub_r', 'ik_r', ?, '{}', ?, 'guidance', ?, 'ready', 1.0), "
            "('sub_p', 'ik_p', ?, '{}', ?, 'guidance', ?, 'pending', 2.0)",
            (
                h, json.dumps({"kind": "quest", "quest_ref": quest_ref}), quest_ref,
                h, json.dumps({"kind": "quest", "quest_ref": quest_ref}), quest_ref,
            ),
        )
        raw_conn.execute(
            "INSERT INTO hc_work_material_references "
            "(reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents) "
            "VALUES "
            "('m_vis', 'sub_r', 0, '{\"kind\":\"file\",\"absolute_path\":\"/tmp/a.txt\"}', ?, 1), "
            "('m_hid', 'sub_r', 1, '{\"kind\":\"file\",\"absolute_path\":\"/tmp/b.txt\"}', ?, 0), "
            "('m_pend', 'sub_p', 0, '{\"kind\":\"file\",\"absolute_path\":\"/tmp/c.txt\"}', ?, 1)",
            (h, h, h),
        )
        raw_conn.execute(
            "INSERT INTO rg_literature_facts "
            "(ref, kind, quest_ref, payload_json, payload_hash, receipt_ref, receipt_hash, accepted_at) "
            "VALUES "
            "('lit_1', 'register', ?, '{\"record_ref\":\"doi:10.1000/ABC\"}', ?, 'rcpt_1', ?, 1.0), "
            "('lit_2', 'register', ?, '{\"record_ref\":\"DOI:10.1000/abc\"}', ?, 'rcpt_2', ?, 2.0)",
            (quest_ref, "c" * 64, "c" * 64, quest_ref, "d" * 64, "d" * 64),
        )
        raw_conn.commit()

    def _forbid_alias_hydration(*_args, **_kwargs):
        raise AssertionError("rg_overview must not call quest_material_aliases")

    monkeypatch.setattr(wm, "quest_material_aliases", _forbid_alias_hydration)
    overview = build_rg_overview(SimpleNamespace(_database=db), quest_ref=quest_ref)
    assert overview["status"] == "ready"
    assert overview["human_interaction"]["materials"] == 1
    assert overview["literature"]["paper_count"] == 1
