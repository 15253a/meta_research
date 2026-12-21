"""Add empirically verified read-view indexes for r9 Ticket #11.

Revision ID: 0104_r9_t11_read_view_indexes
Revises: 0103_r9_t10_reasoning_direct_question_and_s1
Create Date: 2026-12-21
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0104_r9_t11_read_view_indexes"
down_revision = "0103_r9_t10_reasoning_direct_question_and_s1"
branch_labels = None
depends_on = None

_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_rg_variant_runs_variant_status", "rg_variant_runs", ("variant_ref", "status")),
    ("ix_rg_evaluation_attempts_run_status", "rg_evaluation_attempts", ("variant_run_ref", "status")),
    ("ix_rg_evaluation_attempts_eval_status", "rg_evaluation_attempts", ("evaluation_ref", "status")),
    ("ix_rg_target_root_unassessed_runs_variant_run", "rg_target_root_unassessed_runs", ("variant_run_ref",)),
    ("ix_rg_target_root_formal_entities_variant_run", "rg_target_root_formal_entities", ("variant_run_ref",)),
    ("ix_rg_experiment_asset_roles_version", "rg_experiment_asset_roles", ("version_ref",)),
    ("ix_owner_human_requests_quest_current_status", "owner_human_requests", ("quest_ref", "is_current", "status", "created_at", "request_ref")),
    ("ix_ae_cycles_quest_question_created", "ae_cycles", ("quest_ref", "question_ref", "created_at", "cycle_ref")),
)


def upgrade() -> None:
    connection = op.get_bind()
    existing = {
        str(row[0])
        for row in connection.execute(
            sa.text("SELECT name FROM sqlite_master WHERE type = 'index'")
        ).fetchall()
        if row[0]
    }
    for index_name, table_name, columns in _INDEXES:
        if index_name not in existing:
            op.create_index(index_name, table_name, list(columns))


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
