"""Alembic migration for r9 Ticket #10 (Reasoning 6-field, direct new_question, S1).

Revision ID: 0103_r9_t10_reasoning_direct_question_and_s1
Revises: 0102_r9_t09b_workspace_short_paths_and_delivered_scope
Create Date: 2026-12-21

Covers:
1) 0030 4 Reasoning tables:
   - Drop scientific_disposition column and its CHECK constraint on:
     rm_reasoning_scientific_candidates, rm_reasoning_contents,
     rg_reasoning_scientific_decisions, rg_reasoning_outcome_decisions.
   - Migrate transition_kind CHECK to ('next_cycle', 'complete_quest') on
     rm_reasoning_contents and rg_reasoning_outcome_decisions.
   - Remove 0030:612 UNIQUE(transition_ref) on rm_reasoning_contents and add
     non-unique ix_rm_reasoning_contents_transition_ref.
   - Preserve uq_rg_reasoning_outcome_decisions_one_accepted and 0044:35-39
     expression index ix_rg_reasoning_outcomes_source_scope.
2) 0031 2 autonomous question tables:
   - rm_autonomous_question_contents: add acquisition_mode ('direct'|'deepfetch'),
     relax 4 literature_snapshot_* cols and 8 checkpoint/context/candidate cols
     with all-or-none CHECKs.
   - rg_autonomous_questions: add acquisition_mode ('direct'|'deepfetch'),
     relax literature_snapshot_ref, context_ref, reasoning_checkpoint_*,
     dispatch_*, entry_stage, typed_skip_basis_refs_* cols with all-or-none CHECKs.
3) 0032 hc_autonomous_creation_contexts:
   - Relax proposal_snapshot_ref IS NOT NULL in proposal all-or-none CHECK.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0103_r9_t10_reasoning_direct_question_and_s1"
down_revision = "0102_r9_t09b_workspace_short_paths_and_delivered_scope"
branch_labels = None
depends_on = None


def _existing_index_specs(
    connection: sa.Connection, table_name: str
) -> list[tuple[str, str]]:
    rows = connection.execute(
        sa.text(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = :table_name AND sql IS NOT NULL"
        ),
        {"table_name": table_name},
    ).fetchall()
    return [(str(row[0]), str(row[1])) for row in rows if row[0] and row[1]]


def _existing_index_names(connection: sa.Connection, table_name: str) -> set[str]:
    rows = connection.execute(
        sa.text(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = :table_name"
        ),
        {"table_name": table_name},
    ).fetchall()
    return {str(row[0]) for row in rows if row[0]}


def _restore_indexes(
    connection: sa.Connection, table_name: str, saved: list[tuple[str, str]]
) -> None:
    current = _existing_index_names(connection, table_name)
    for idx_name, idx_sql in saved:
        if idx_name not in current:
            connection.exec_driver_sql(idx_sql)


def _remove_checks(table: sa.Table, *needles: str) -> None:
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint):
            sql = str(constraint.sqltext)
            if any(needle in sql for needle in needles):
                table.constraints.remove(constraint)


def _remove_single_col_unique(table: sa.Table, column_name: str) -> None:
    for constraint in tuple(table.constraints):
        if (
            isinstance(constraint, sa.UniqueConstraint)
            and tuple(constraint.columns.keys()) == (column_name,)
        ):
            table.constraints.remove(constraint)


def _rewrite_reasoning_scientific_candidates(connection: sa.Connection) -> None:
    table_name = "rm_reasoning_scientific_candidates"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(table, "scientific_disposition")
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "scientific_disposition" in table.c:
            batch.drop_column("scientific_disposition")
    _restore_indexes(connection, table_name, saved)


def _rewrite_reasoning_contents(connection: sa.Connection) -> None:
    table_name = "rm_reasoning_contents"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(table, "scientific_disposition", "transition_kind")
    _remove_single_col_unique(table, "transition_ref")
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "scientific_disposition" in table.c:
            batch.drop_column("scientific_disposition")
        batch.create_check_constraint(
            "ck_rm_reasoning_contents_transition_kind",
            "transition_kind IN ('next_cycle', 'complete_quest')",
        )
    _restore_indexes(connection, table_name, saved)
    current = _existing_index_names(connection, table_name)
    if "ix_rm_reasoning_contents_transition_ref" not in current:
        op.create_index(
            "ix_rm_reasoning_contents_transition_ref",
            table_name,
            ["transition_ref"],
        )


def _rewrite_reasoning_scientific_decisions(connection: sa.Connection) -> None:
    table_name = "rg_reasoning_scientific_decisions"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(table, "scientific_disposition")
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "scientific_disposition" in table.c:
            batch.drop_column("scientific_disposition")
    _restore_indexes(connection, table_name, saved)


def _rewrite_reasoning_outcome_decisions(connection: sa.Connection) -> None:
    table_name = "rg_reasoning_outcome_decisions"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(table, "scientific_disposition", "transition_kind")
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "scientific_disposition" in table.c:
            batch.drop_column("scientific_disposition")
        batch.create_check_constraint(
            "ck_rg_reasoning_outcome_decisions_transition_kind",
            "transition_kind IN ('next_cycle', 'complete_quest')",
        )
    _restore_indexes(connection, table_name, saved)
    current = _existing_index_names(connection, table_name)
    if "uq_rg_reasoning_outcome_decisions_one_accepted" not in current:
        op.create_index(
            "uq_rg_reasoning_outcome_decisions_one_accepted",
            table_name,
            ["request_ref"],
            unique=True,
            sqlite_where=sa.text("decision = 'accepted'"),
        )
    if "ix_rg_reasoning_outcomes_source_scope" not in current:
        connection.exec_driver_sql(
            "CREATE INDEX ix_rg_reasoning_outcomes_source_scope ON "
            "rg_reasoning_outcome_decisions ("
            "json_extract(transition_json, '$.source_quest_ref'), "
            "json_extract(transition_json, '$.source_question_ref'), "
            "decided_at, outcome_ref) WHERE decision = 'accepted'"
        )


def _rewrite_rm_autonomous_question_contents(connection: sa.Connection) -> None:
    table_name = "rm_autonomous_question_contents"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(
        table,
        "literature_snapshot_hash",
        "literature_snapshot_receipt_hash",
        "reasoning_checkpoint_hash",
        "source_candidate_receipt_hash",
        "source_scientific_receipt_hash",
        "acquisition_mode",
        "ck_rm_aqc_",
    )
    nullable_cols = (
        ("context_ref", sa.String(96)),
        ("reasoning_checkpoint_ref", sa.String(96)),
        ("reasoning_checkpoint_hash", sa.String(64)),
        ("source_candidate_content_ref", sa.String(96)),
        ("source_candidate_receipt_ref", sa.String(96)),
        ("source_candidate_receipt_hash", sa.String(64)),
        ("source_scientific_receipt_ref", sa.String(96)),
        ("source_scientific_receipt_hash", sa.String(64)),
        ("literature_snapshot_ref", sa.String(96)),
        ("literature_snapshot_hash", sa.String(64)),
        ("literature_snapshot_receipt_ref", sa.String(96)),
        ("literature_snapshot_receipt_hash", sa.String(64)),
    )
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "acquisition_mode" not in table.c:
            batch.add_column(
                sa.Column(
                    "acquisition_mode",
                    sa.String(16),
                    nullable=False,
                    server_default="direct",
                )
            )
        for col_name, col_type in nullable_cols:
            batch.alter_column(col_name, existing_type=col_type, nullable=True)
        batch.create_check_constraint(
            "ck_rm_aqc_acquisition_mode",
            "acquisition_mode IN ('direct', 'deepfetch')",
        )
        batch.create_check_constraint(
            "ck_rm_aqc_snapshot_all_or_none",
            "(literature_snapshot_ref IS NULL AND "
            "literature_snapshot_hash IS NULL AND "
            "literature_snapshot_receipt_ref IS NULL AND "
            "literature_snapshot_receipt_hash IS NULL) OR "
            "(literature_snapshot_ref IS NOT NULL AND "
            "length(literature_snapshot_hash) = 64 AND "
            "literature_snapshot_receipt_ref IS NOT NULL AND "
            "length(literature_snapshot_receipt_hash) = 64)",
        )
        batch.create_check_constraint(
            "ck_rm_aqc_checkpoint_all_or_none",
            "(context_ref IS NULL AND "
            "reasoning_checkpoint_ref IS NULL AND "
            "reasoning_checkpoint_hash IS NULL AND "
            "source_candidate_content_ref IS NULL AND "
            "source_candidate_receipt_ref IS NULL AND "
            "source_candidate_receipt_hash IS NULL AND "
            "source_scientific_receipt_ref IS NULL AND "
            "source_scientific_receipt_hash IS NULL) OR "
            "(context_ref IS NOT NULL AND "
            "reasoning_checkpoint_ref IS NOT NULL AND "
            "length(reasoning_checkpoint_hash) = 64 AND "
            "source_candidate_content_ref IS NOT NULL AND "
            "source_candidate_receipt_ref IS NOT NULL AND "
            "length(source_candidate_receipt_hash) = 64 AND "
            "source_scientific_receipt_ref IS NOT NULL AND "
            "length(source_scientific_receipt_hash) = 64)",
        )
        batch.create_check_constraint(
            "ck_rm_aqc_direct_or_deepfetch",
            "(acquisition_mode = 'direct' AND literature_snapshot_ref IS NULL AND context_ref IS NULL) OR "
            "(acquisition_mode = 'deepfetch' AND literature_snapshot_ref IS NOT NULL AND context_ref IS NOT NULL)",
        )
    _restore_indexes(connection, table_name, saved)


def _rewrite_rg_autonomous_questions(connection: sa.Connection) -> None:
    table_name = "rg_autonomous_questions"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(
        table,
        "reasoning_checkpoint_hash",
        "dispatch_receipt_hash",
        "typed_skip_basis_refs_hash",
        "acquisition_mode",
        "ck_rg_aq_",
    )
    nullable_cols = (
        ("context_ref", sa.String(96)),
        ("reasoning_checkpoint_ref", sa.String(96)),
        ("reasoning_checkpoint_hash", sa.String(64)),
        ("literature_snapshot_ref", sa.String(96)),
        ("dispatch_ref", sa.String(96)),
        ("dispatch_receipt_ref", sa.String(96)),
        ("dispatch_receipt_hash", sa.String(64)),
        ("entry_stage", sa.String(16)),
        ("typed_skip_basis_refs_json", sa.Text()),
        ("typed_skip_basis_refs_hash", sa.String(64)),
    )
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        if "acquisition_mode" not in table.c:
            batch.add_column(
                sa.Column(
                    "acquisition_mode",
                    sa.String(16),
                    nullable=False,
                    server_default="direct",
                )
            )
        for col_name, col_type in nullable_cols:
            batch.alter_column(col_name, existing_type=col_type, nullable=True)
        batch.create_check_constraint(
            "ck_rg_aq_acquisition_mode",
            "acquisition_mode IN ('direct', 'deepfetch')",
        )
        batch.create_check_constraint(
            "ck_rg_aq_checkpoint_all_or_none",
            "(context_ref IS NULL AND "
            "reasoning_checkpoint_ref IS NULL AND "
            "reasoning_checkpoint_hash IS NULL) OR "
            "(context_ref IS NOT NULL AND "
            "reasoning_checkpoint_ref IS NOT NULL AND "
            "length(reasoning_checkpoint_hash) = 64)",
        )
        batch.create_check_constraint(
            "ck_rg_aq_dispatch_all_or_none",
            "(dispatch_ref IS NULL AND "
            "dispatch_receipt_ref IS NULL AND "
            "dispatch_receipt_hash IS NULL) OR "
            "(dispatch_ref IS NOT NULL AND "
            "dispatch_receipt_ref IS NOT NULL AND "
            "length(dispatch_receipt_hash) = 64)",
        )
        batch.create_check_constraint(
            "ck_rg_aq_skip_basis_all_or_none",
            "(entry_stage IS NULL AND "
            "typed_skip_basis_refs_json IS NULL AND "
            "typed_skip_basis_refs_hash IS NULL) OR "
            "(entry_stage IS NOT NULL AND "
            "typed_skip_basis_refs_json IS NOT NULL AND "
            "length(typed_skip_basis_refs_hash) = 64)",
        )
        batch.create_check_constraint(
            "ck_rg_aq_direct_or_deepfetch",
            "(acquisition_mode = 'direct' AND literature_snapshot_ref IS NULL AND context_ref IS NULL AND dispatch_ref IS NULL) OR "
            "(acquisition_mode = 'deepfetch' AND literature_snapshot_ref IS NOT NULL AND context_ref IS NOT NULL AND dispatch_ref IS NOT NULL)",
        )
    _restore_indexes(connection, table_name, saved)


def _rewrite_hc_autonomous_creation_contexts(connection: sa.Connection) -> None:
    table_name = "hc_autonomous_creation_contexts"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _remove_checks(table, "proposal_snapshot_ref")
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.create_check_constraint(
            "ck_hc_autonomous_creation_proposal_all_or_none",
            "(proposal_ref IS NULL AND proposal_json IS NULL AND proposal_hash IS "
            "NULL AND proposal_snapshot_ref IS NULL AND proposal_request_hash IS "
            "NULL AND proposal_receipt_ref IS NULL AND proposal_receipt_hash IS "
            "NULL) OR (proposal_ref IS NOT NULL AND proposal_json IS NOT NULL AND "
            "length(proposal_hash) = 64 AND "
            "length(proposal_request_hash) = 64 AND proposal_receipt_ref IS NOT "
            "NULL AND length(proposal_receipt_hash) = 64)",
        )
    _restore_indexes(connection, table_name, saved)


def upgrade() -> None:
    connection = op.get_bind()
    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    fk_state = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        _rewrite_reasoning_scientific_candidates(connection)
        _rewrite_reasoning_contents(connection)
        _rewrite_reasoning_scientific_decisions(connection)
        _rewrite_reasoning_outcome_decisions(connection)
        _rewrite_rm_autonomous_question_contents(connection)
        _rewrite_rg_autonomous_questions(connection)
        _rewrite_hc_autonomous_creation_contexts(connection)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")
        connection.exec_driver_sql(f"PRAGMA foreign_keys={int(fk_state)}")

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations:
        raise RuntimeError(f"r9_t10_migration_foreign_key_violation: {after_violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
