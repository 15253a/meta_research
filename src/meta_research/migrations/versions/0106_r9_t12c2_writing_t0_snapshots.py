"""Writing T0 lightweight snapshot manifest table and session pointers (Ticket #12c-2).

Revision ID: 0106_r9_t12c2_writing_t0_snapshots
Revises: 0105_r9_t12c1_companion_multi_session
Create Date: 2026-12-29
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0106_r9_t12c2_writing_t0_snapshots"
down_revision = "0105_r9_t12c1_companion_multi_session"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()

    op.create_table(
        "hc_writing_snapshots",
        sa.Column("snapshot_ref", sa.String(length=64), primary_key=True),
        sa.Column("quest_ref", sa.String(length=64), nullable=False),
        sa.Column(
            "session_ref",
            sa.String(length=64),
            sa.ForeignKey(
                "hc_companion_sessions.session_ref",
                name="fk_hc_writing_snapshots_session",
            ),
            nullable=False,
        ),
        sa.Column("observed_at", sa.String(length=64), nullable=False),
        sa.Column("goal_revision_ref", sa.String(length=64), nullable=True),
        sa.Column("availability", sa.String(length=64), nullable=False),
        sa.Column("manifest_json", sa.Text(), nullable=False),
        sa.Column("protected_asset_refs_json", sa.Text(), nullable=False),
        sa.Column("protected_paths_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )
    op.create_index(
        "ix_hc_writing_snapshots_quest_session",
        "hc_writing_snapshots",
        ["quest_ref", "session_ref", "created_at"],
    )

    op.execute(
        "ALTER TABLE hc_companion_sessions "
        "ADD COLUMN writing_snapshot_ref VARCHAR(64) "
        "REFERENCES hc_writing_snapshots(snapshot_ref)"
    )
    op.execute(
        "ALTER TABLE hc_companion_sessions "
        "ADD COLUMN writing_snapshot_delivered_ref VARCHAR(64) "
        "REFERENCES hc_writing_snapshots(snapshot_ref)"
    )

    violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if violations:
        raise RuntimeError(f"migration_0106_foreign_key_violation: {violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
