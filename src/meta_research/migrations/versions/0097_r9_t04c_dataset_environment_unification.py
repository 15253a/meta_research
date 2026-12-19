"""Unify Dataset and Environment onto single-layer immutable snapshots and 2-col lineage tables.

Pre-L3 fresh clean database redline: no legacy data backfill or compatibility bridges.
Revision ID: 0097_r9_t04c_dataset_environment_unification
Revises: 0096_r9_t03_counters_companion_blocks
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0097_r9_t04c_dataset_environment_unification"
down_revision = "0096_r9_t03_counters_companion_blocks"
branch_labels = None
depends_on = None


def _fact_columns() -> list[sa.Column | sa.CheckConstraint]:
    return [
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("receipt_ref", sa.String(96), nullable=False, unique=True),
        sa.Column("receipt_hash", sa.String(64), nullable=False),
        sa.Column("accepted_at", sa.Float(), nullable=False),
        sa.CheckConstraint("length(payload_hash) = 64 AND length(receipt_hash) = 64"),
    ]


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        for table_name in (
            "rg_dataset_derivations",
            "rg_dataset_references",
            "rg_dataset_version_assets",
            "rg_dataset_versions",
            "rg_datasets",
        ):
            op.drop_table(table_name)

        op.create_table(
            "rg_datasets",
            sa.Column("dataset_ref", sa.String(96), primary_key=True),
            sa.Column("semantic_key", sa.Text(), nullable=False),
            sa.Column("origin_quest_ref", sa.Text(), nullable=True),
            *_fact_columns(),
            sa.ForeignKeyConstraint(["origin_quest_ref"], ["rg_quests.quest_ref"]),
        )
        op.create_index("ix_rg_datasets_semantic_key", "rg_datasets", ["semantic_key"])
        op.create_index("ix_rg_datasets_origin_quest_ref", "rg_datasets", ["origin_quest_ref"])

        op.create_table(
            "rg_dataset_assets",
            sa.Column("dataset_ref", sa.String(96), primary_key=True),
            sa.Column("asset_version_ref", sa.String(96), primary_key=True),
            sa.ForeignKeyConstraint(["dataset_ref"], ["rg_datasets.dataset_ref"]),
            sa.ForeignKeyConstraint(["asset_version_ref"], ["rm_asset_versions.version_ref"]),
        )
        op.create_index("ix_rg_dataset_assets_version", "rg_dataset_assets", ["asset_version_ref"])

        op.create_table(
            "rg_dataset_references",
            sa.Column("dataset_reference_ref", sa.String(96), primary_key=True),
            sa.Column("dataset_ref", sa.String(96), nullable=False),
            sa.Column("question_ref", sa.String(96), nullable=False),
            *_fact_columns(),
            sa.ForeignKeyConstraint(["dataset_ref"], ["rg_datasets.dataset_ref"]),
            sa.ForeignKeyConstraint(["question_ref"], ["rg_question_lifecycle.question_ref"]),
        )
        op.create_index(
            "ix_rg_dataset_references_question", "rg_dataset_references", ["question_ref"]
        )
        op.create_index(
            "ix_rg_dataset_references_dataset", "rg_dataset_references", ["dataset_ref"]
        )

        op.create_table(
            "rg_dataset_lineage",
            sa.Column("source_dataset_ref", sa.String(96), primary_key=True),
            sa.Column("derived_dataset_ref", sa.String(96), primary_key=True),
            sa.ForeignKeyConstraint(["source_dataset_ref"], ["rg_datasets.dataset_ref"]),
            sa.ForeignKeyConstraint(["derived_dataset_ref"], ["rg_datasets.dataset_ref"]),
            sa.CheckConstraint("source_dataset_ref <> derived_dataset_ref"),
        )
        op.create_index(
            "ix_rg_dataset_lineage_derived", "rg_dataset_lineage", ["derived_dataset_ref"]
        )

        op.create_table(
            "rg_environment_lineage",
            sa.Column("source_environment_ref", sa.String(96), primary_key=True),
            sa.Column("derived_environment_ref", sa.String(96), primary_key=True),
            sa.ForeignKeyConstraint(["source_environment_ref"], ["rg_environments.environment_ref"]),
            sa.ForeignKeyConstraint(["derived_environment_ref"], ["rg_environments.environment_ref"]),
            sa.CheckConstraint("source_environment_ref <> derived_environment_ref"),
        )
        op.create_index(
            "ix_rg_environment_lineage_derived",
            "rg_environment_lineage",
            ["derived_environment_ref"],
        )

        op.create_index(
            "ix_rg_environments_origin_quest_ref",
            "rg_environments",
            ["origin_quest_ref"],
        )

        op.drop_table("rg_resource_selections")
        op.create_table(
            "rg_resource_selections",
            sa.Column("selection_ref", sa.String(96), primary_key=True),
            sa.Column("resource_kind", sa.String(24), primary_key=True),
            sa.Column("resource_ref", sa.String(96), primary_key=True),
            sa.CheckConstraint("resource_kind IN ('environment', 'dataset', 'literature')"),
        )

        fk_violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise RuntimeError(f"migration_0097_foreign_key_check_failed: {fk_violations!r}")
    finally:
        connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
