"""Alembic migration for r9 Ticket #09b (workspace short paths & delivered scope).

Revision ID: 0102_r9_t09b_workspace_short_paths_and_delivered_scope
Revises: 0101_r9_t09_bundle_dispatch_and_closure
Create Date: 2026-12-21

Covers:
1) Relax ar_target_run_workspaces.root_name from CHECK(length(root_name) = 64)
   and String(64) to String(96) with CHECK(length(trim(root_name)) > 0), preserving
   all UNIQUEs, FKs, remaining CHECK constraints, and indexes.
2) Add nullable delivered_scope_json column to ar_harness_provider_operations
   for single-Turn atomic Target baseline persistence.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0102_r9_t09b_workspace_short_paths_and_delivered_scope"
down_revision = "0101_r9_t09_bundle_dispatch_and_closure"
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


def _rewrite_target_run_workspaces(connection: sa.Connection) -> None:
    table_name = "ar_target_run_workspaces"
    saved = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    for constraint in tuple(table.constraints):
        if isinstance(constraint, sa.CheckConstraint) and "root_name" in str(constraint.sqltext):
            table.constraints.remove(constraint)
    with op.batch_alter_table(table_name, copy_from=table, recreate="always") as batch:
        batch.alter_column(
            "root_name",
            existing_type=sa.String(64),
            type_=sa.String(96),
            nullable=False,
        )
        batch.create_check_constraint(
            "ck_ar_target_run_workspaces_root_name",
            "length(trim(root_name)) > 0",
        )
    _restore_indexes(connection, table_name, saved)


def upgrade() -> None:
    connection = op.get_bind()
    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    fk_state = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        _rewrite_target_run_workspaces(connection)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")
        connection.exec_driver_sql(f"PRAGMA foreign_keys={int(fk_state)}")

    op.add_column(
        "ar_harness_provider_operations",
        sa.Column("delivered_scope_json", sa.Text(), nullable=True),
    )

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations:
        raise RuntimeError(f"r9_t09b_migration_foreign_key_violation: {after_violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
