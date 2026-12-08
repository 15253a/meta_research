"""Add idempotency command ledger for research_graph.candidates.promote."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0095_candidate_promote_commands"
down_revision = "0094_target_baseline_orthogonal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rg_candidate_promote_commands",
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("quest_ref", sa.String(128), nullable=False),
        sa.Column("commit_ref", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="applied"),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.Float(), nullable=False),
        sa.CheckConstraint("status IN ('in_progress', 'applied')"),
    )
    op.create_index(
        "ix_rg_candidate_promote_commands_quest",
        "rg_candidate_promote_commands",
        ["quest_ref", "commit_ref"],
    )


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
