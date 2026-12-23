"""Migrate Target asset roles and commits for r9 Ticket #08.

Revision ID: 0100_r9_t08_target_universal_delivery
Revises: 0099_r9_t06_plan_contract_migration
Create Date: 2026-12-20

Covers:
1) rg_experiment_asset_roles (0093 update):
   - allow subject_kind='target_commit'
   - add role 'implementation_asset'
   - add nullable column selection_path TEXT NULL CHECK (selection_path IS NULL OR length(trim(selection_path)) > 0)
   - deterministic role_ref PK prevents duplicates (no nullable UNIQUE index)
2) rg_target_commits (0013/0061 update):
   - drop result_disposition column and any CHECK constraint referencing it
3) rg_candidate_promote_commands (0095):
   - already supports in_progress/applied recovery params in result_json (verified, no DDL change)
4) rg_resource_selections (0088):
   - already upgraded to ('environment', 'dataset', 'literature') by 0097 (#04c) — NOT altered here
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0100_r9_t08_target_universal_delivery"
down_revision = "0099_r9_t06_plan_contract_migration"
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


def _rewrite_experiment_asset_roles(connection: sa.Connection) -> None:
    table_name = "rg_experiment_asset_roles"
    saved_indexes = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    role_checks = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint)
        and (
            "'log_asset'" in str(constraint.sqltext)
            or "ck_experiment_asset_role_subject" == constraint.name
            or "ck_experiment_asset_role_kind" == constraint.name
            or "selection_path" in str(constraint.sqltext)
        )
    ]
    for constraint in role_checks:
        table.constraints.remove(constraint)
    with op.batch_alter_table(
        table_name,
        recreate="always",
        copy_from=table,
    ) as batch:
        batch.add_column(sa.Column("selection_path", sa.Text(), nullable=True))
        batch.create_check_constraint(
            "ck_experiment_asset_role_subject",
            "(role = 'implementation_asset' AND subject_kind IN ('variant_run', 'target_commit')) OR "
            "(role = 'checkpoint_artifact' AND subject_kind = 'variant_run') OR "
            "(role IN ('log_asset', 'analysis_asset', 'data_asset', 'environment_asset', 'literature_asset') "
            "AND subject_kind IN ('variant_run', 'evaluation_attempt', 'target_commit')) OR "
            "(role = 'result_content' AND subject_kind = 'evaluation_attempt')",
        )
        batch.create_check_constraint(
            "ck_experiment_asset_role_kind",
            "role IN ('implementation_asset', 'checkpoint_artifact', 'log_asset', 'analysis_asset', "
            "'data_asset', 'environment_asset', 'literature_asset', 'result_content')",
        )
        batch.create_check_constraint(
            "ck_experiment_asset_role_selection_path",
            "selection_path IS NULL OR length(trim(selection_path)) > 0",
        )

    current_indexes = _existing_index_names(connection, table_name)
    for idx_name, idx_sql in saved_indexes:
        if idx_name not in current_indexes:
            connection.exec_driver_sql(idx_sql)
    if "ix_rg_asset_roles_current_subject" not in _existing_index_names(connection, table_name):
        op.create_index(
            "ix_rg_asset_roles_current_subject",
            table_name,
            ["subject_kind", "subject_ref", "role", "ordinal", "accepted_at", "role_ref"],
        )


def _rewrite_target_commits(connection: sa.Connection) -> None:
    table_name = "rg_target_commits"
    saved_indexes = _existing_index_specs(connection, table_name)
    table = sa.Table(table_name, sa.MetaData(), autoload_with=connection)
    disposition_checks = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint)
        and "result_disposition" in str(constraint.sqltext)
    ]
    for constraint in disposition_checks:
        table.constraints.remove(constraint)
    has_column = "result_disposition" in table.c
    with op.batch_alter_table(
        table_name,
        recreate="always",
        copy_from=table,
    ) as batch:
        if has_column:
            batch.drop_column("result_disposition")

    current_indexes = _existing_index_names(connection, table_name)
    for idx_name, idx_sql in saved_indexes:
        if idx_name not in current_indexes and "result_disposition" not in idx_sql:
            connection.exec_driver_sql(idx_sql)


def upgrade() -> None:
    connection = op.get_bind()
    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        _rewrite_experiment_asset_roles(connection)
        _rewrite_target_commits(connection)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations:
        raise RuntimeError(f"r9_t08_migration_foreign_key_violation: {after_violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
