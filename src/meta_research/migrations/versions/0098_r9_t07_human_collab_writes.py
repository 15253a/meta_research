"""Add cross-issuer partial unique index for open research_time_extension requests."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0098_r9_t07_human_collab_writes"
down_revision = "0097_r9_t04c_dataset_environment_unification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_owner_human_requests_open_time_extension",
        "owner_human_requests",
        ["quest_ref"],
        unique=True,
        sqlite_where=sa.text(
            "kind = 'research_time_extension' AND status = 'open' AND quest_ref IS NOT NULL"
        ),
    )


def downgrade() -> None:
    raise RuntimeError("vNext production migrations are forward-only")
