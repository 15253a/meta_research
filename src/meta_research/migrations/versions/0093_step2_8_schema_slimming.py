"""Step 2.8 schema slimming: 6-role asset attribution and material visibility."""
from alembic import op
import sqlalchemy as sa

revision = "0093_step2_8_schema_slimming"
down_revision = "0092_dataset_origin_quest_and_question_relations"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    before_violations = set(map(tuple, connection.exec_driver_sql("PRAGMA foreign_key_check")))

    table = sa.Table("rg_experiment_asset_roles", sa.MetaData(), autoload_with=connection)
    role_checks = [
        constraint
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint)
        and "'log_asset'" in str(constraint.sqltext)
    ]
    if len(role_checks) != 2:
        raise RuntimeError("experiment_asset_role_constraints_unexpected")
    for constraint in role_checks:
        table.constraints.remove(constraint)
    table.append_constraint(
        sa.CheckConstraint(
            "(role = 'checkpoint_artifact' AND subject_kind = 'variant_run') OR "
            "(role IN ('log_asset', 'analysis_asset', 'data_asset', 'environment_asset', 'literature_asset') "
            "AND subject_kind IN ('variant_run', 'evaluation_attempt')) OR "
            "(role = 'result_content' AND subject_kind = 'evaluation_attempt')",
            name="ck_experiment_asset_role_subject",
        )
    )
    table.append_constraint(
        sa.CheckConstraint(
            "role IN ('checkpoint_artifact', 'log_asset', 'analysis_asset', 'data_asset', "
            "'environment_asset', 'literature_asset', 'result_content')",
            name="ck_experiment_asset_role_kind",
        )
    )

    legacy_alter = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar_one()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=ON")
    try:
        with op.batch_alter_table(table.name, recreate="always", copy_from=table):
            pass
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(legacy_alter)}")

    op.execute(
        "ALTER TABLE hc_work_material_references "
        "ADD COLUMN visible_to_agents INTEGER NOT NULL DEFAULT 1 "
        "CHECK (visible_to_agents IN (0, 1))"
    )

    after_violations = list(connection.exec_driver_sql("PRAGMA foreign_key_check"))
    if after_violations or (set(map(tuple, after_violations)) - before_violations):
        raise RuntimeError("step2_8_migration_foreign_key_violation")


def downgrade():
    raise RuntimeError("production migrations are forward-only")
