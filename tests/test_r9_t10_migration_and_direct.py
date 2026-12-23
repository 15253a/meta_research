"""Ticket #10 migration 0103, atomic direct new_question & deepfetch 1-turn tests."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import text

from meta_research.database import Database
from tests.migration_support import _upgrade_to_revision, schema_head


EXPECTED_HEAD = "0103_r9_t10_reasoning_direct_question_and_s1"


def _columns(conn, table: str) -> dict[str, dict]:
    rows = conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
    return {
        str(row[1]): {
            "cid": row[0],
            "type": row[2],
            "notnull": int(row[3]),
            "dflt_value": row[4],
            "pk": int(row[5]),
        }
        for row in rows
    }


def _indexes(conn, table: str) -> dict[str, str]:
    rows = conn.execute(
        text(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = :t AND sql IS NOT NULL"
        ),
        {"t": table},
    ).fetchall()
    return {str(r[0]): str(r[1]) for r in rows}


def _table_sql(conn, table: str) -> str:
    row = conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = :t"),
        {"t": table},
    ).scalar_one()
    return str(row)


def _h(ch: str) -> str:
    return ch * 64


def test_migration_0103_single_head_and_foreign_keys(tmp_path: Path) -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    db_path = tmp_path / "fresh.sqlite3"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "src" / "meta_research" / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head = schema_head()
    assert script.get_heads() == [head]
    assert EXPECTED_HEAD in {rev.revision for rev in script.walk_revisions()}
    _upgrade_to_revision(db_path, "head")

    db = Database(db_path)
    with db.read() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        assert version == [(head,)]
        fk_violations = list(conn.exec_driver_sql("PRAGMA foreign_key_check"))
        assert fk_violations == []


def test_migration_0103_reasoning_four_tables_drop_disposition_and_transition_unique(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "reasoning.sqlite3"
    _upgrade_to_revision(db_path, "head")
    db = Database(db_path)

    with db.read() as conn:
        for table in (
            "rm_reasoning_scientific_candidates",
            "rm_reasoning_contents",
            "rg_reasoning_scientific_decisions",
            "rg_reasoning_outcome_decisions",
        ):
            cols = _columns(conn, table)
            assert "scientific_disposition" not in cols, table
            assert "scientific_disposition" not in _table_sql(conn, table), table

        # 0030:612 transition_ref UNIQUE must be removed from rm_reasoning_contents
        rm_indexes = _indexes(conn, "rm_reasoning_contents")
        assert "ix_rm_reasoning_contents_transition_ref" in rm_indexes
        assert "ix_rm_reasoning_contents_scientific_outcome_ref" in rm_indexes
        assert "ix_rm_reasoning_contents_request_ref" in rm_indexes

        # rg_reasoning_outcome_decisions must keep BOTH partial & 0044 expression indexes
        rg_indexes = _indexes(conn, "rg_reasoning_outcome_decisions")
        assert "uq_rg_reasoning_outcome_decisions_one_accepted" in rg_indexes
        assert "ix_rg_reasoning_outcomes_source_scope" in rg_indexes
        assert "json_extract(transition_json, '$.source_quest_ref')" in rg_indexes[
            "ix_rg_reasoning_outcomes_source_scope"
        ]
        assert "ix_rg_reasoning_outcome_decisions_request_ref" in rg_indexes

    # Two rm_reasoning_contents rows with the SAME transition_ref must succeed (0030:612 unlocked)
    with db.write() as conn:
        for idx in (1, 2):
            conn.execute(
                text(
                    "INSERT INTO rm_reasoning_contents ("
                    "content_ref, request_ref, cycle_ref, foreground_epoch, "
                    "context_pack_ref, context_pack_json, context_pack_hash, "
                    "stage_request_receipt_ref, stage_request_receipt_hash, "
                    "run_ref, attempt_ref, fence_ref, submission_ref, "
                    "outcome_json, payload_json, payload_hash, "
                    "scientific_outcome_ref, scientific_outcome_json, outcome_hash, "
                    "transition_kind, transition_ref, transition_json, transition_hash, "
                    "evidence_closure_json, evidence_closure_hash, "
                    "reviewed_draft_json, reviewed_draft_hash, review_json, review_hash, "
                    "object_path, execution_receipt_kind, execution_receipt_ref, "
                    "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at"
                    ") VALUES ("
                    ":content_ref, 'req_1', 'cycle_1', 1, "
                    "'cp_1', '{}', :h, 'srr_1', :h, "
                    "'run_1', :attempt_ref, :fence_ref, :submission_ref, "
                    "'{}', '{}', :h, "
                    ":outcome_ref, '{}', :h, "
                    "'next_cycle', 'reasoning_transition_same', '{}', :h, "
                    "'{}', :h, '{}', :h, '{}', :h, "
                    "'objects/test', 'reasoning_attempt_execution', :exec_ref, :h, "
                    ":receipt_ref, :h, 1.0)"
                ),
                {
                    "content_ref": f"rc_{idx}",
                    "attempt_ref": f"att_{idx}",
                    "fence_ref": f"fen_{idx}",
                    "submission_ref": f"sub_{idx}",
                    "outcome_ref": f"reasoning_outcome_{idx}",
                    "exec_ref": f"exec_{idx}",
                    "receipt_ref": f"rcpt_{idx}",
                    "h": _h("a"),
                },
            )

    # Old transition_kind values must be rejected by CHECK constraint
    with pytest.raises(Exception):
        with db.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rm_reasoning_contents ("
                    "content_ref, request_ref, cycle_ref, foreground_epoch, "
                    "context_pack_ref, context_pack_json, context_pack_hash, "
                    "stage_request_receipt_ref, stage_request_receipt_hash, "
                    "run_ref, attempt_ref, fence_ref, submission_ref, "
                    "outcome_json, payload_json, payload_hash, "
                    "scientific_outcome_ref, scientific_outcome_json, outcome_hash, "
                    "transition_kind, transition_ref, transition_json, transition_hash, "
                    "evidence_closure_json, evidence_closure_hash, "
                    "reviewed_draft_json, reviewed_draft_hash, review_json, review_hash, "
                    "object_path, execution_receipt_kind, execution_receipt_ref, "
                    "execution_receipt_hash, receipt_ref, receipt_hash, accepted_at"
                    ") VALUES ("
                    "'rc_old', 'req_1', 'cycle_1', 1, "
                    "'cp_1', '{}', :h, 'srr_1', :h, "
                    "'run_1', 'att_old', 'fen_old', 'sub_old', "
                    "'{}', '{}', :h, "
                    "'reasoning_outcome_old', '{}', :h, "
                    "'next_cycle_proposal', 'reasoning_transition_old', '{}', :h, "
                    "'{}', :h, '{}', :h, '{}', :h, "
                    "'objects/test', 'reasoning_attempt_execution', 'exec_old', :h, "
                    "'rcpt_old', :h, 1.0)"
                ),
                {"h": _h("b")},
            )


def test_migration_0103_autonomous_tables_and_hc_context_allow_direct(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "direct.sqlite3"
    _upgrade_to_revision(db_path, "head")
    db = Database(db_path)

    with db.read() as conn:
        rm_cols = _columns(conn, "rm_autonomous_question_contents")
        assert "acquisition_mode" in rm_cols
        for col in (
            "literature_snapshot_ref",
            "literature_snapshot_hash",
            "literature_snapshot_receipt_ref",
            "literature_snapshot_receipt_hash",
            "context_ref",
            "reasoning_checkpoint_ref",
            "reasoning_checkpoint_hash",
            "source_candidate_content_ref",
            "source_candidate_receipt_ref",
            "source_candidate_receipt_hash",
            "source_scientific_receipt_ref",
            "source_scientific_receipt_hash",
        ):
            assert rm_cols[col]["notnull"] == 0, f"rm_autonomous_question_contents.{col} should be nullable"

        rg_cols = _columns(conn, "rg_autonomous_questions")
        assert "acquisition_mode" in rg_cols
        for col in (
            "literature_snapshot_ref",
            "context_ref",
            "reasoning_checkpoint_ref",
            "reasoning_checkpoint_hash",
            "dispatch_ref",
            "dispatch_receipt_ref",
            "dispatch_receipt_hash",
            "entry_stage",
            "typed_skip_basis_refs_json",
            "typed_skip_basis_refs_hash",
        ):
            assert rg_cols[col]["notnull"] == 0, f"rg_autonomous_questions.{col} should be nullable"
        rg_indexes = _indexes(conn, "rg_autonomous_questions")
        assert "ix_rg_autonomous_questions_quest_ref" in rg_indexes

        # rg_question_anchors FK must still target rg_autonomous_questions (not temp table)
        anchor_fks = conn.exec_driver_sql("PRAGMA foreign_key_list(rg_question_anchors)").fetchall()
        assert any(str(row[2]) == "rg_autonomous_questions" for row in anchor_fks)

    # Direct row in rm_autonomous_question_contents + rg_autonomous_questions succeeds with NULLs
    with db.write() as conn:
        conn.execute(
            text(
                "INSERT INTO rm_autonomous_question_contents ("
                "content_ref, acquisition_mode, source_scientific_outcome_ref, "
                "source_stage_request_ref, source_cycle_ref, source_foreground_epoch, "
                "source_quest_ref, source_question_ref, autonomous_scope_hash, "
                "proposal_json, proposal_hash, question_json, question_hash, "
                "schema_ref, object_path, idempotency_key, request_hash, "
                "receipt_ref, receipt_hash, accepted_at"
                ") VALUES ("
                "'aqc_direct_1', 'direct', 'reasoning_outcome_d1', "
                "'req_1', 'cycle_1', 1, 'quest_1', 'q_src', :h, "
                "'{}', :h, '{}', :h, "
                "'meta-research/formal-question-content/v1', 'objects/aq1', "
                "'idem_aq1', :h, 'rcpt_aq1', :h, 1.0)"
            ),
            {"h": _h("c")},
        )
        # hc_autonomous_creation_contexts allows proposal_ref NOT NULL with proposal_snapshot_ref NULL
        conn.execute(
            text(
                "INSERT INTO hc_autonomous_creation_contexts ("
                "context_ref, generation, reasoning_checkpoint_ref, reasoning_checkpoint_hash, "
                "source_outcome_ref, source_json, source_hash, "
                "scientific_outcome_json, scientific_outcome_hash, "
                "autonomous_scope_json, autonomous_scope_hash, "
                "broad_authorization_json, broad_authorization_hash, "
                "context_receipt_ref, context_receipt_hash, "
                "proposal_ref, proposal_json, proposal_hash, proposal_snapshot_ref, "
                "proposal_request_hash, proposal_receipt_ref, proposal_receipt_hash, "
                "idempotency_key, request_hash, created_at, updated_at"
                ") VALUES ("
                "'ctx_1', 1, 'chk_1', :h, 'out_1', '{}', :h, '{}', :h, '{}', :h, "
                "'{}', :h, 'crcpt_1', :h, "
                "'prop_1', '{}', :h, NULL, :h, 'prcpt_1', :h, "
                "'idem_ctx_1', :h, 1.0, 1.0)"
            ),
            {"h": _h("d")},
        )

    # Half-populated snapshot columns must fail CHECK
    with pytest.raises(Exception):
        with db.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rm_autonomous_question_contents ("
                    "content_ref, acquisition_mode, source_scientific_outcome_ref, "
                    "source_stage_request_ref, source_cycle_ref, source_foreground_epoch, "
                    "source_quest_ref, source_question_ref, autonomous_scope_hash, "
                    "literature_snapshot_ref, "
                    "proposal_json, proposal_hash, question_json, question_hash, "
                    "schema_ref, object_path, idempotency_key, request_hash, "
                    "receipt_ref, receipt_hash, accepted_at"
                    ") VALUES ("
                    "'aqc_bad_snap', 'direct', 'reasoning_outcome_d2', "
                    "'req_1', 'cycle_1', 1, 'quest_1', 'q_src', :h, "
                    "'snap_half', "
                    "'{}', :h, '{}', :h, "
                    "'meta-research/formal-question-content/v1', 'objects/aq2', "
                    "'idem_aq2', :h, 'rcpt_aq2', :h, 1.0)"
                ),
                {"h": _h("e")},
            )


def _new_direct_question(title: str = "Follow-up direct sibling question") -> dict[str, object]:
    return {
        "question": {
            "title": title,
            "objective": "Verify whether the bounded effect generalizes to a separate dataset.",
            "completion_criteria": "Report controlled transfer comparison.",
            "background": "Spawned directly from Cycle 1 synthesis.",
            "scope_and_constraints": "Use existing authorized datasets only.",
        },
        "why_separate": "Independent evaluation dataset warrants its own question thread.",
        "acquisition_mode": "direct",
    }


def _make_direct_reasoning_skill(
    *,
    new_question: dict[str, object] | None = None,
    target_question_ref: str | None = None,
    entry_stage: str = "idea",
    reuse_idea_set_ref: str | None = None,
    bad_evidence_once: bool = False,
):
    from meta_research.reasoning_skill import ReasoningSkillDraft
    from test_public_reasoning_stage import _MultiRunReasoningSkill

    class _DirectSkill(_MultiRunReasoningSkill):
        def __init__(self) -> None:
            super().__init__(entry_stage=entry_stage)
            self._bad_pending = bad_evidence_once
            self._new_question = new_question
            self._target_override = target_question_ref
            self._reuse_ref = reuse_idea_set_ref
            self.call_count = 0

        def generate_draft(self, request):
            self.call_count += 1
            draft = super().generate_draft(request)
            out = dict(draft.draft)
            outcome = dict(out["scientific_outcome"])
            outcome["essence"] = f"Synthesis run #{self.call_count} on {request.cycle_ref}."
            nc = dict(out["next_cycle_proposal"])
            if self._bad_pending:
                self._bad_pending = False
                nc["entry_stage"] = "plan"
                nc["typed_skip_basis_refs_by_stage"] = {
                    "idea": ["idea_outcome_nonexistent_direct"]
                }
            else:
                nc["entry_stage"] = entry_stage
                if entry_stage == "plan" and self._reuse_ref is not None:
                    nc["typed_skip_basis_refs_by_stage"] = {"idea": [self._reuse_ref]}
                else:
                    nc["typed_skip_basis_refs_by_stage"] = {}
            out["scientific_outcome"] = outcome
            if self._new_question is not None:
                out["new_question"] = dict(self._new_question)
            target = self._target_override if self._target_override is not None else request.question_ref
            nc["target_question_ref"] = target
            if target == "$new_question":
                nc.pop("target_question_anchor_ref", None)
            else:
                nc["target_question_anchor_ref"] = target
            out["next_cycle_proposal"] = nc
            return ReasoningSkillDraft(
                draft=out,
                primary_session_ref=draft.primary_session_ref,
                adapter_kind=draft.adapter_kind,
            )

    return _DirectSkill()


def _drive_reasoning_to_commit(runtime, *, max_ticks: int = 20) -> dict[str, object]:
    for _ in range(max_ticks):
        state = runtime.reasoning_stage.query_current()
        if state["stage_commit"] is not None:
            return state
        runtime.reasoning_stage.process_once()
    raise AssertionError(f"Reasoning did not commit: {runtime.reasoning_stage.query_current()}")


def _count_autonomous_rows(runtime) -> dict[str, int]:
    with runtime._database.read() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "rm_autonomous_question_contents",
                "rg_autonomous_questions",
                "rg_question_lifecycle",
            )
        }


def test_e2e_cycle1_to_cycle2_unique_system_outcome_refs(tmp_path: Path) -> None:
    from test_public_plan_stage import _finish_idea_stage
    from test_public_reasoning_stage import (
        _MultiRunIdeaSkill,
        _MultiRunReasoningSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )

    runtime = _reasoning_runtime(
        tmp_path / "ac1-two-cycles",
        reasoning_skill=_MultiRunReasoningSkill(entry_stage="idea"),
        idea_skill=_MultiRunIdeaSkill(no_viable=True),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        c1 = _drive_reasoning_to_commit(runtime)
        ref1 = c1["stage_commit"]["outcome_ref"]
        assert ref1.startswith("reasoning_outcome_") and len(ref1) == len("reasoning_outcome_") + 12

        # Cycle 2 on same quest & question
        _finish_idea_stage(runtime)
        c2 = _drive_reasoning_to_commit(runtime)
        ref2 = c2["stage_commit"]["outcome_ref"]
        assert ref2.startswith("reasoning_outcome_") and len(ref2) == len("reasoning_outcome_") + 12
        assert ref1 != ref2

        # Verify 0030:612 unlocked via RM/RG DB state
        with runtime._database.read() as conn:
            rows = conn.execute(
                text("SELECT scientific_outcome_ref, transition_kind FROM rm_reasoning_contents ORDER BY accepted_at")
            ).fetchall()
        assert len(rows) == 2
        assert all(str(r[1]) == "next_cycle" for r in rows)
    finally:
        runtime.close()


@pytest.mark.parametrize("mode", ["stay", "switch_idea", "reject_zero_orphans"])
def test_e2e_direct_new_question_atomic_publish_and_zero_orphans(
    tmp_path: Path, mode: str
) -> None:
    from test_public_plan_stage import _finish_idea_stage
    from test_public_reasoning_stage import (
        _MultiRunIdeaSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )

    new_q = _new_direct_question(f"Direct question ({mode})")
    target = "$new_question" if mode == "switch_idea" else None
    skill = _make_direct_reasoning_skill(
        new_question=new_q,
        target_question_ref=target,
        entry_stage="idea",
        bad_evidence_once=(mode == "reject_zero_orphans"),
    )
    runtime = _reasoning_runtime(
        tmp_path / f"ac2-direct-{mode}",
        reasoning_skill=skill,
        idea_skill=_MultiRunIdeaSkill(no_viable=True),
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        before_counts = _count_autonomous_rows(runtime)

        if mode == "reject_zero_orphans":
            saw_rejected = False
            for _ in range(12):
                runtime.reasoning_stage.process_once()
                state = runtime.reasoning_stage.query_current()
                if state["reasoning_acceptance"]["status"] == "rejected":
                    saw_rejected = True
                    # Zero orphan rows in RM/RG when RG rejects direct new_question!
                    assert _count_autonomous_rows(runtime) == before_counts
                    break
            assert saw_rejected, "Expected RG to reject invalid evidence_refs before direct publish"
            committed = _drive_reasoning_to_commit(runtime)
        else:
            committed = _drive_reasoning_to_commit(runtime)

        after_counts = _count_autonomous_rows(runtime)
        assert after_counts["rm_autonomous_question_contents"] == before_counts["rm_autonomous_question_contents"] + 1
        assert after_counts["rg_autonomous_questions"] == before_counts["rg_autonomous_questions"] + 1

        with runtime._database.read() as conn:
            aq_row = conn.execute(
                text("SELECT question_ref, acquisition_mode FROM rg_autonomous_questions")
            ).first()
            rm_row = conn.execute(
                text("SELECT acquisition_mode, literature_snapshot_ref FROM rm_autonomous_question_contents")
            ).first()
        assert aq_row is not None and str(aq_row[1]) == "direct"
        assert rm_row is not None and str(rm_row[0]) == "direct" and rm_row[1] is None

        created_qref = str(aq_row[0])
        fg = runtime.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))
        assert fg is not None
        if mode == "switch_idea":
            assert fg["question_ref"] == created_qref
            assert committed["transition"]["created_question_ref"] == created_qref
        else:
            assert fg["question_ref"] == quest["question_ref"]
            assert fg["stage"] == "idea"
    finally:
        runtime.close()
