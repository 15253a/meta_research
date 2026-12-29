"""Companion & P4 Writing multi-session schema and /side slot indexes (Ticket #12c-1).

Revision ID: 0105_r9_t12c1_companion_multi_session
Revises: 0104_r9_t11_read_view_indexes
Create Date: 2026-12-29
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0105_r9_t12c1_companion_multi_session"
down_revision = "0104_r9_t11_read_view_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()

    # Rebuild hc_companion_sessions without the legacy UNIQUE(scope_ref) constraint
    # and add flat multi-session + /side columns while keeping child FKs intact.
    source_table = sa.Table(
        "hc_companion_sessions",
        sa.MetaData(),
        sa.Column("session_ref", sa.String(length=64), primary_key=True),
        sa.Column("scope_ref", sa.String(length=128), nullable=False),
        sa.Column("native_session_ref", sa.String(length=256), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.Column(
            "native_session_generation",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.CheckConstraint("status IN ('open', 'closed')", name="ck_hc_companion_sessions_status"),
        sa.CheckConstraint("native_session_generation >= 1", name="ck_hc_companion_sessions_generation"),
    )

    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        with op.batch_alter_table(
            "hc_companion_sessions",
            recreate="always",
            copy_from=source_table,
        ) as batch_op:
            batch_op.add_column(
                sa.Column(
                    "session_kind",
                    sa.String(length=16),
                    nullable=False,
                    server_default="assistant",
                )
            )
            batch_op.add_column(
                sa.Column("title", sa.String(length=160), nullable=True)
            )
            batch_op.add_column(
                sa.Column(
                    "is_primary",
                    sa.Integer(),
                    nullable=False,
                    server_default="0",
                )
            )
            batch_op.add_column(
                sa.Column(
                    "parent_session_ref",
                    sa.String(length=64),
                    sa.ForeignKey(
                        "hc_companion_sessions.session_ref",
                        name="fk_hc_companion_sessions_parent",
                    ),
                    nullable=True,
                )
            )
            batch_op.add_column(
                sa.Column(
                    "forked_from_session_ref",
                    sa.String(length=64),
                    sa.ForeignKey(
                        "hc_companion_sessions.session_ref",
                        name="fk_hc_companion_sessions_forked_from",
                    ),
                    nullable=True,
                )
            )
            batch_op.add_column(
                sa.Column("writing_config_json", sa.Text(), nullable=True)
            )
            batch_op.create_check_constraint(
                "ck_hc_companion_sessions_kind",
                "session_kind IN ('assistant', 'writing', 'side')",
            )
            batch_op.create_check_constraint(
                "ck_hc_companion_sessions_primary",
                "is_primary IN (0, 1)",
            )
            batch_op.create_check_constraint(
                "ck_hc_companion_sessions_side_parent",
                "(session_kind = 'side' AND parent_session_ref IS NOT NULL AND is_primary = 0) "
                "OR (session_kind != 'side' AND parent_session_ref IS NULL)",
            )
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")

    # Ensure any pre-existing open row per scope becomes primary (noop on clean DB).
    op.execute(
        "UPDATE hc_companion_sessions SET is_primary = 1 "
        "WHERE session_kind = 'assistant' AND status = 'open'"
    )

    op.execute(
        "CREATE UNIQUE INDEX ux_hc_companion_primary_per_scope "
        "ON hc_companion_sessions (scope_ref) "
        "WHERE is_primary = 1 AND status = 'open'"
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_hc_companion_active_side_per_parent "
        "ON hc_companion_sessions (parent_session_ref) "
        "WHERE session_kind = 'side' AND status = 'open'"
    )
    op.create_index(
        "ix_hc_companion_sessions_scope_kind",
        "hc_companion_sessions",
        ["scope_ref", "session_kind", "status", "updated_at"],
    )

    violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if violations:
        raise RuntimeError(f"migration_0105_foreign_key_violation: {violations!r}")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
