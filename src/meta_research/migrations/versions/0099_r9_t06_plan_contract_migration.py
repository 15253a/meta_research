"""Migrate Plan tables to nullable answer_contract_hash and work_required disposition.

Revision ID: 0099_r9_t06_plan_contract_migration
Revises: 0098_r9_t07_human_collab_writes
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0099_r9_t06_plan_contract_migration"
down_revision = "0098_r9_t07_human_collab_writes"
branch_labels = None
depends_on = None


def _existing_index_names(connection: sa.Connection, table_name: str) -> set[str]:
    rows = connection.execute(
        sa.text(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = :table_name"
        ),
        {"table_name": table_name},
    ).fetchall()
    return {str(row[0]) for row in rows if row[0]}


def _rewrite_plan_documents(connection: sa.Connection) -> None:
    table_name = "rm_plan_documents"
    inspector = sa.inspect(connection)
    check_constraints = tuple(
        sa.CheckConstraint(
            constraint["sqltext"],
            name=constraint.get("name"),
        )
        for constraint in inspector.get_check_constraints(table_name)
        if "answer_contract_hash" not in (constraint.get("sqltext") or "")
    )
    with op.batch_alter_table(
        table_name,
        recreate="always",
        table_args=check_constraints,
    ) as batch:
        batch.alter_column(
            "answer_contract_hash",
            existing_type=sa.String(length=64),
            nullable=True,
        )
    if "ix_rm_plan_documents_request" not in _existing_index_names(connection, table_name):
        op.create_index(
            "ix_rm_plan_documents_request",
            table_name,
            ["request_ref", "accepted_at"],
        )


def _rewrite_formal_plan_decisions(connection: sa.Connection) -> None:
    table_name = "rg_formal_plan_decisions"
    inspector = sa.inspect(connection)
    check_constraints = tuple(
        sa.CheckConstraint(
            constraint["sqltext"],
            name=constraint.get("name"),
        )
        for constraint in inspector.get_check_constraints(table_name)
        if "answer_contract_hash" not in (constraint.get("sqltext") or "")
        and "bundle_disposition" not in (constraint.get("sqltext") or "")
    ) + (
        sa.CheckConstraint(
            "bundle_disposition IN ('work_required', 'no_new_work_required')",
            name="ck_rg_formal_plan_decisions_bundle_disposition",
        ),
    )
    with op.batch_alter_table(
        table_name,
        recreate="always",
        table_args=check_constraints,
    ) as batch:
        batch.alter_column(
            "answer_contract_hash",
            existing_type=sa.String(length=64),
            nullable=True,
        )
    existing_indexes = _existing_index_names(connection, table_name)
    if "uq_rg_formal_plan_one_accepted_per_request" not in existing_indexes:
        op.create_index(
            "uq_rg_formal_plan_one_accepted_per_request",
            table_name,
            ["request_ref"],
            unique=True,
            sqlite_where=sa.text("decision = 'accepted'"),
        )
    if "ix_rg_formal_plan_request_decided" not in existing_indexes:
        op.create_index(
            "ix_rg_formal_plan_request_decided",
            table_name,
            ["request_ref", "decided_at"],
        )


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        _rewrite_plan_documents(connection)
        _rewrite_formal_plan_decisions(connection)
    finally:
        connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")


def downgrade() -> None:
    raise RuntimeError("vNext production migrations are forward-only")
