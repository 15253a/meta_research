"""Target x Baseline orthogonal decoupling: drop pre-registered baseline/variant/evaluation from Target authorities."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0094_target_baseline_orthogonal"
down_revision = "0093_step2_8_schema_slimming"
branch_labels = None
depends_on = None

_DROPPED_COLUMNS = frozenset({"baseline_ref", "variant_ref", "evaluation_ref"})


def upgrade() -> None:
    connection = op.get_bind()
    table = sa.Table(
        "rg_target_measurement_domain_authorities",
        sa.MetaData(),
        autoload_with=connection,
    )

    for constraint in list(table.constraints):
        if isinstance(constraint, sa.ForeignKeyConstraint):
            if set(constraint.column_keys) & _DROPPED_COLUMNS:
                table.constraints.remove(constraint)
        elif isinstance(constraint, sa.CheckConstraint):
            sqltext = str(constraint.sqltext)
            if any(col in sqltext for col in _DROPPED_COLUMNS):
                table.constraints.remove(constraint)
        elif isinstance(constraint, sa.UniqueConstraint):
            if {col.name for col in constraint.columns} & _DROPPED_COLUMNS:
                table.constraints.remove(constraint)
    for index in list(table.indexes):
        if {col.name for col in index.columns} & _DROPPED_COLUMNS:
            table.indexes.remove(index)

    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        with op.batch_alter_table(
            table.name, recreate="always", copy_from=table
        ) as batch:
            for col_name in ("baseline_ref", "variant_ref", "evaluation_ref"):
                if col_name in table.c:
                    batch.drop_column(col_name)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations:
        raise RuntimeError("target_baseline_orthogonal_migration_foreign_key_violation")


def downgrade() -> None:
    raise RuntimeError("production migrations are forward-only")
