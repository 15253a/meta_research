"""Step 6 verification: Linux SQLite EXPLAIN QUERY PLAN for Ticket #11 hot read-view queries (post-0104)."""
from __future__ import annotations

from pathlib import Path
import sqlite3

from meta_research.migration import upgrade_database


def test_explain_query_plan_t11_hot_queries_use_indexes(tmp_path: Path) -> None:
    db_path = tmp_path / "eqp_t11.db"
    upgrade_database(db_path)

    indexed_queries = [
        (
            "rg_variant_runs_by_variant",
            "SELECT r.variant_run_ref, r.status FROM rg_variant_runs r WHERE r.variant_ref = 'v1' AND r.status IN ('executed', 'failed')",
            "ix_rg_variant_runs_variant_status",
        ),
        (
            "rg_evaluation_attempts_by_run",
            "SELECT a.evaluation_attempt_ref FROM rg_evaluation_attempts a WHERE a.variant_run_ref = 'r1' AND a.status IN ('measurement_accepted', 'failed')",
            "ix_rg_evaluation_attempts_run_status",
        ),
        (
            "rg_evaluation_attempts_by_eval",
            "SELECT a.evaluation_attempt_ref FROM rg_evaluation_attempts a WHERE a.evaluation_ref = 'e1' AND a.status IN ('measurement_accepted', 'failed')",
            "ix_rg_evaluation_attempts_eval_status",
        ),
        (
            "rg_target_root_unassessed_runs_by_run",
            "SELECT u.manifest_ref, u.target_ref FROM rg_target_root_unassessed_runs u WHERE u.variant_run_ref = 'r1'",
            "ix_rg_target_root_unassessed_runs_variant_run",
        ),
        (
            "rg_target_root_formal_entities_by_run",
            "SELECT l.measurement_ref, l.target_commit_ref FROM rg_target_root_formal_entities l WHERE l.variant_run_ref = 'r1'",
            "ix_rg_target_root_formal_entities_variant_run",
        ),
        (
            "rg_experiment_asset_roles_by_version",
            "SELECT r.role_ref FROM rg_experiment_asset_roles r WHERE r.version_ref = 'av1'",
            "ix_rg_experiment_asset_roles_version",
        ),
        (
            "ae_cycles_by_quest_question",
            "SELECT c.cycle_ref FROM ae_cycles c WHERE c.quest_ref = 'q1' AND c.question_ref = 'qn1' "
            "ORDER BY COALESCE(json_extract(c.cycle_position_json, '$.round'), 0) ASC, c.created_at ASC, c.cycle_ref ASC",
            "ix_ae_cycles_quest_question_created",
        ),
        (
            "owner_human_requests_current_by_quest",
            "SELECT COUNT(*), SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) "
            "FROM owner_human_requests WHERE quest_ref = 'q1' AND is_current = 1",
            "ix_owner_human_requests_quest_current_status",
        ),
        (
            "rg_environment_references_by_env_and_quest",
            "SELECT r.environment_ref, COUNT(*) FROM rg_environment_references r "
            "JOIN rg_question_lifecycle q ON q.question_ref = r.question_ref "
            "WHERE q.quest_ref = 'q1' GROUP BY r.environment_ref",
            "ix_rg_environment_references_question",
        ),
        (
            "hc_work_materials_visible_ready_prod",
            "SELECT COUNT(DISTINCT r.reference_ref) FROM hc_work_material_references r "
            "JOIN hc_work_material_submissions s USING(submission_ref) "
            "WHERE s.state = 'ready' AND r.visible_to_agents = 1 "
            "AND s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
            "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') "
            "AND (json_extract(s.receiver_json,'$.quest_ref')='q1' "
            "OR (s.anchor_kind='creation' AND EXISTS (SELECT 1 FROM rg_quests q WHERE q.initialization_id=s.anchor_ref AND q.quest_ref='q1')))",
            "hc_material_anchor",
        ),
    ]
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        for name, sql, expected_index in indexed_queries:
            plan = [str(row[3]) for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()]
            joined = " | ".join(plan)
            assert expected_index in joined, f"{name} did not use {expected_index}: {joined}"
            # Ensure no full table scan without index on the primary driving table
            assert not any(step.startswith("SCAN ") and "USING" not in step for step in plan), (
                f"{name} performed unindexed full SCAN: {joined}"
            )
