"""Fresh-database schema migration gates (single head, FK integrity, DDL atomicity)."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest
from alembic.operations import Operations

from meta_research.migration import upgrade_database
from migration_support import _downgrade_to_revision, _upgrade_to_revision, schema_head


__all__ = [
    "_downgrade_to_revision",
    "_upgrade_to_revision",
    "test_fresh_database_upgrades_to_single_head_with_valid_foreign_keys",
    "test_interrupted_sqlite_ddl_rolls_back_and_upgrade_can_restart",
]


def test_fresh_database_upgrades_to_single_head_with_valid_foreign_keys(
    tmp_path: Path,
) -> None:
    database = tmp_path / "fresh.sqlite3"
    upgrade_database(database)
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchall()
        fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        tmp_tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE '_alembic_tmp_%'"
            ).fetchall()
        ]
    assert version == [(schema_head(),)]
    assert fk_errors == []
    assert integrity == ("ok",)
    assert tmp_tables == []


def test_interrupted_sqlite_ddl_rolls_back_and_upgrade_can_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "interrupted.sqlite3"
    original_create_table = Operations.create_table
    failed_once = False

    def fail_during_quest_migration(self, table_name, *args, **kwargs):
        nonlocal failed_once
        if table_name == "hc_quest_initializations" and not failed_once:
            failed_once = True
            raise OSError("injected migration interruption")
        return original_create_table(self, table_name, *args, **kwargs)

    monkeypatch.setattr(Operations, "create_table", fail_during_quest_migration)
    with pytest.raises(OSError, match="injected migration interruption"):
        upgrade_database(database)

    with sqlite3.connect(database) as connection:
        tables_after_failure = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "research_memory_state" in tables_after_failure:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(research_memory_state)"
                )
            }
            assert "formal_content_count" not in columns
        assert "hc_quest_initializations" not in tables_after_failure

    monkeypatch.setattr(Operations, "create_table", original_create_table)
    upgrade_database(database)
    upgrade_database(database)

    with sqlite3.connect(database) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(research_memory_state)")
        }
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert version == (schema_head(),)
    assert "formal_content_count" in columns
    assert "hc_quest_initializations" in tables
    assert "hc_proposal_generation_attempts" in tables
