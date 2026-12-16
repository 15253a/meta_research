"""Add Companion retry scheduling, durable technical retry ledgers, and authoritative blocks."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0096_r9_t03_counters_companion_blocks"
down_revision = "0095_candidate_promote_commands"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("hc_companion_turns") as batch:
        batch.add_column(sa.Column("next_retry_at", sa.Float(), nullable=True))
        batch.add_column(
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0")
        )
    op.create_index(
        "ix_hc_companion_turns_retry_due",
        "hc_companion_turns",
        ["assistant_status", "next_retry_at", "created_at"],
    )

    op.create_table(
        "ar_technical_retry_ledgers",
        sa.Column("ledger_key", sa.String(256), primary_key=True),
        sa.Column("ledger_kind", sa.String(32), nullable=False),
        sa.Column("scope_kind", sa.String(32), nullable=False),
        sa.Column("scope_ref", sa.String(256), nullable=False),
        sa.Column("resource_key", sa.String(256), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("next_retry_at", sa.Float(), nullable=True),
        sa.Column("last_error_code", sa.String(128), nullable=True),
        sa.Column("last_detail_kind", sa.String(64), nullable=True),
        sa.Column("exhausted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.CheckConstraint(
            "ledger_kind IN ('stage_rotation', 'target_rotation', 'deepfetch_retry', 'resource_circuit')"
        ),
        sa.CheckConstraint(
            "scope_kind IN ('stage', 'target', 'deepfetch', 'resource')"
        ),
        sa.CheckConstraint("exhausted IN (0, 1)"),
    )
    op.create_index(
        "ix_ar_technical_retry_ledgers_scope",
        "ar_technical_retry_ledgers",
        ["ledger_kind", "scope_ref"],
    )
    op.create_index(
        "ix_ar_technical_retry_ledgers_exhausted",
        "ar_technical_retry_ledgers",
        ["exhausted", "ledger_kind"],
    )

    op.create_table(
        "ar_authoritative_blocks",
        sa.Column("block_id", sa.String(256), primary_key=True),
        sa.Column("scope_kind", sa.String(32), nullable=False),
        sa.Column("scope_ref", sa.String(256), nullable=False),
        sa.Column("run_ref", sa.String(128), nullable=True),
        sa.Column("target_ref", sa.String(128), nullable=True),
        sa.Column("resource_key", sa.String(256), nullable=True),
        sa.Column("block_reason", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("allowed_actions_json", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("summary_zh", sa.Text(), nullable=False),
        sa.Column("action_hint_zh", sa.Text(), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.Column("resolved_at", sa.Float(), nullable=True),
        sa.Column("resolved_action", sa.String(64), nullable=True),
        sa.CheckConstraint("scope_kind IN ('stage', 'target', 'resource')"),
        sa.CheckConstraint("status IN ('active', 'resolved', 'terminated')"),
    )
    op.create_index(
        "ix_ar_authoritative_blocks_status",
        "ar_authoritative_blocks",
        ["status", "scope_kind", "updated_at"],
    )
    op.create_index(
        "ix_ar_authoritative_blocks_target",
        "ar_authoritative_blocks",
        ["target_ref", "status"],
    )
    op.create_index(
        "ix_ar_authoritative_blocks_run",
        "ar_authoritative_blocks",
        ["run_ref", "status"],
    )
    op.create_index(
        "ix_ar_authoritative_blocks_resource",
        "ar_authoritative_blocks",
        ["resource_key", "status"],
    )

    op.create_table(
        "ar_authoritative_block_actions",
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("block_id", sa.String(256), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("expected_generation", sa.Integer(), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
