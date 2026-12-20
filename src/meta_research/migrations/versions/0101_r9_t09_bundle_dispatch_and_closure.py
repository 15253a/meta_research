"""Alembic 4-part migration for r9 Ticket #09 (Bundle dispatch, closure & unlaunched cancels).

Revision ID: 0101_r9_t09_bundle_dispatch_and_closure
Revises: 0100_r9_t08_target_universal_delivery
Create Date: 2026-12-21

Covers:
1) D6 — Relax closed legacy enum CHECK constraints:
   - rg_target_graph_rejections (0047): drop 10-code CHECK ck_rg_target_graph_rejection_reason,
     replace with non-empty length(trim(reason_code)) > 0.
   - ar_bundle_dispatch_decisions (0013/0018/0087/0089): allow 'propose_targets', 'close_bundle',
     and existing actions with consistent empty selected_target_refs_json.
   - ae_bundle_report_dispositions (0021): allow 'closed' (alongside legacy values).
2) D4 / P0-4 / 1A — Rebuild ar_target_handoff_manifests (0019+0029) & ar_target_work_notices (0019+0029):
   - Change FK target_ref from ar_target_launches(target_ref) -> rg_targets(target_ref)
     so pre-launch cancellations (authorization_declined, dependency_cancelled, permanent
     pre-launch input failure, goal not_started) never require fabricating ar_target_launches rows.
   - Relax ar_target_work_notices.kind CHECK to accept all terminal notice kinds.
3) D3 — Rebuild ar_bundle_reports (0021+0022):
   - Make all 6 graph-binding columns (target_graph_ref, target_graph_generation, target_set_hash,
     coverage_hash, target_graph_receipt_ref, target_graph_receipt_hash) jointly conditionally nullable
     (ALL NULL for zero-dispatch BundleReport, or ALL NOT NULL with valid length/range).
   - Allow disposition='closed' (alongside legacy values).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0101_r9_t09_bundle_dispatch_and_closure"
down_revision = "0100_r9_t08_target_universal_delivery"
branch_labels = None
depends_on = None


def _existing_index_specs(connection: sa.Connection, table_name: str) -> list[tuple[str, str]]:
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


def _restore_indexes(connection: sa.Connection, table_name: str, saved: list[tuple[str, str]]) -> None:
    current = _existing_index_names(connection, table_name)
    for idx_name, idx_sql in saved:
        if idx_name not in current:
            connection.exec_driver_sql(idx_sql)


def _rewrite_target_graph_rejections(connection: sa.Connection) -> None:
    table_name = "rg_target_graph_rejections"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint) and (
            constraint.name == "ck_rg_target_graph_rejection_reason"
            or "reason_code IN" in str(constraint.sqltext)
            or "baseline_method_version_conflict" in str(constraint.sqltext)
        ):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.create_check_constraint(
            "ck_rg_target_graph_rejection_reason",
            "length(trim(reason_code)) > 0",
        )
    _restore_indexes(connection, table_name, saved)


def _rewrite_bundle_dispatch_decisions(connection: sa.Connection) -> None:
    table_name = "ar_bundle_dispatch_decisions"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint) and (
            "action IN" in str(constraint.sqltext)
            or constraint.name == "ck_ar_bundle_dispatch_selection"
            or "selected_target_refs_json" in str(constraint.sqltext)
        ):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.create_check_constraint(
            "ck_ar_bundle_dispatch_action",
            "action IN ('dispatch', 'wait', 'replan_required', 'revise_strategy', "
            "'propose_targets', 'close_bundle', 'launch_targets', 'request_human_authorization')",
        )
        batch.create_check_constraint(
            "ck_ar_bundle_dispatch_selection",
            "json_valid(selected_target_refs_json) "
            "AND json_type(selected_target_refs_json) = 'array' "
            "AND ((action IN ('dispatch', 'launch_targets') AND json_array_length(selected_target_refs_json) BETWEEN 1 AND 64) "
            "OR (action IN ('wait', 'replan_required', 'revise_strategy', 'propose_targets', 'close_bundle', 'request_human_authorization') "
            "AND selected_target_refs_json = '[]'))",
        )
    _restore_indexes(connection, table_name, saved)


def _rewrite_bundle_report_dispositions(connection: sa.Connection) -> None:
    table_name = "ae_bundle_report_dispositions"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint) and "disposition IN" in str(constraint.sqltext):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.create_check_constraint(
            "ck_ae_bundle_report_disposition",
            "disposition IN ('closed', 'realized', 'blocked', 'replan_required')",
        )
    _restore_indexes(connection, table_name, saved)


def _repoint_target_ref_fk_to_rg_targets(table: sa.Table) -> None:
    for constraint in tuple(table.constraints):
        if (
            isinstance(constraint, sa.ForeignKeyConstraint)
            and tuple(constraint.column_keys) == ("target_ref",)
        ):
            table.constraints.remove(constraint)
    table.append_constraint(
        sa.ForeignKeyConstraint(
            ["target_ref"],
            ["rg_targets.target_ref"],
            name=f"fk_{table.name}_target_ref_rg_targets",
        )
    )


def _rewrite_target_handoff_manifests(connection: sa.Connection) -> None:
    table_name = "ar_target_handoff_manifests"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _repoint_target_ref_fk_to_rg_targets(table)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always"):
        pass
    _restore_indexes(connection, table_name, saved)


def _rewrite_target_work_notices(connection: sa.Connection) -> None:
    table_name = "ar_target_work_notices"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    _repoint_target_ref_fk_to_rg_targets(table)
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint) and "kind IN" in str(constraint.sqltext):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.create_check_constraint(
            "ck_ar_target_work_notices_kind",
            "length(trim(kind)) > 0",
        )
    _restore_indexes(connection, table_name, saved)


def _rewrite_bundle_reports(connection: sa.Connection) -> None:
    table_name = "ar_bundle_reports"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    nullable_cols = {
        "target_graph_ref",
        "target_graph_generation",
        "target_set_hash",
        "coverage_hash",
        "target_graph_receipt_ref",
        "target_graph_receipt_hash",
    }
    for constraint in tuple(table.constraints):
        if not isinstance(constraint, sa.CheckConstraint):
            continue
        sql_text = str(constraint.sqltext)
        if (
            "disposition IN" in sql_text
            or "target_graph_generation" in sql_text
            or any(col in sql_text for col in ("target_set_hash", "coverage_hash", "target_graph_receipt_hash"))
        ):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        for col in sorted(nullable_cols):
            if col == "target_graph_generation":
                batch.alter_column(col, existing_type=sa.Integer(), nullable=True)
            elif col in {"target_graph_ref", "target_graph_receipt_ref"}:
                batch.alter_column(col, existing_type=sa.String(96), nullable=True)
            else:
                batch.alter_column(col, existing_type=sa.String(64), nullable=True)
        batch.create_check_constraint(
            "ck_ar_bundle_reports_disposition",
            "disposition IN ('closed', 'realized', 'blocked', 'replan_required')",
        )
        batch.create_check_constraint(
            "ck_ar_bundle_reports_graph_binding",
            "("
            "target_graph_ref IS NULL AND target_graph_generation IS NULL "
            "AND target_set_hash IS NULL AND coverage_hash IS NULL "
            "AND target_graph_receipt_ref IS NULL AND target_graph_receipt_hash IS NULL"
            ") OR ("
            "target_graph_ref IS NOT NULL AND target_graph_generation IS NOT NULL "
            "AND target_graph_generation >= 0 "
            "AND target_set_hash IS NOT NULL AND length(target_set_hash) = 64 "
            "AND coverage_hash IS NOT NULL AND length(coverage_hash) = 64 "
            "AND target_graph_receipt_ref IS NOT NULL AND length(target_graph_receipt_ref) > 0 "
            "AND target_graph_receipt_hash IS NOT NULL AND length(target_graph_receipt_hash) = 64"
            ")",
        )
    _restore_indexes(connection, table_name, saved)


def upgrade() -> None:
    connection = op.get_bind()
    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    fk_state = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        _rewrite_target_graph_rejections(connection)
        _rewrite_bundle_dispatch_decisions(connection)
        _rewrite_bundle_report_dispositions(connection)
        _rewrite_target_handoff_manifests(connection)
        _rewrite_target_work_notices(connection)
        _rewrite_bundle_reports(connection)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")
        connection.exec_driver_sql(f"PRAGMA foreign_keys={int(fk_state)}")

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations:
        raise RuntimeError(f"r9_t09_migration_foreign_key_violation: {after_violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
