from collections.abc import Collection
from importlib.resources import files
import json
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, event

from meta_research.migration import (
    _begin_migration_transaction,
    _configure_migration_sqlite,
)


def schema_head() -> str:
    head, = ScriptDirectory(str(files("meta_research.migrations"))).get_heads()
    return head


def _upgrade_to_revision(database: Path, revision: str) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(database)), future=True
    )
    event.listen(engine, "connect", _configure_migration_sqlite)
    event.listen(engine, "begin", _begin_migration_transaction)
    config = Config()
    config.set_main_option("script_location", str(files("meta_research.migrations")))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
    finally:
        engine.dispose()


def _downgrade_to_revision(database: Path, revision: str) -> None:
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(database)), future=True
    )
    event.listen(engine, "connect", _configure_migration_sqlite)
    event.listen(engine, "begin", _begin_migration_transaction)
    config = Config()
    config.set_main_option("script_location", str(files("meta_research.migrations")))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, revision)
    finally:
        engine.dispose()


def copy_shared_tables_to_revision(
    src_db: Path,
    dst_db: Path,
    *,
    exclude: Collection[str] = frozenset(),
    objects_dir: Path | None = None,
) -> None:
    """Copy HEAD-seeded rows into an older SQLite revision for migration tests."""

    excluded = set(exclude) | {"alembic_version"}
    with sqlite3.connect(src_db) as src, sqlite3.connect(dst_db) as dst:
        dst.execute("PRAGMA foreign_keys=OFF")
        src_tables = {
            row[0]
            for row in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        dst_tables = {
            row[0]
            for row in dst.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        shared_tables = [
            table
            for table in dst_tables
            if table in src_tables and table not in excluded
        ]
        data_tables = sorted(t for t in shared_tables if not t.endswith("_state"))
        state_tables = sorted(t for t in shared_tables if t.endswith("_state"))
        for table in data_tables + state_tables:
            src_cols = [row[1] for row in src.execute(f'PRAGMA table_info("{table}")')]
            dst_cols = [row[1] for row in dst.execute(f'PRAGMA table_info("{table}")')]
            shared = [col for col in dst_cols if col in src_cols]
            if not shared:
                continue
            if (
                table == "ar_bundle_dispatch_decisions"
                and "selected_target_ref" in dst_cols
                and "selected_target_ref" not in src_cols
                and "selected_target_refs_json" in src_cols
            ):
                select_cols = shared + ["selected_target_refs_json"]
                insert_cols = shared + ["selected_target_ref"]
                select_sql = ",".join(f'"{col}"' for col in select_cols)
                rows = [
                    row[:-1]
                    + (
                        (
                            json.loads(row[-1])[0]
                            if json.loads(row[-1])
                            else None
                        ),
                    )
                    for row in src.execute(f'SELECT {select_sql} FROM "{table}"')
                ]
            elif (
                table == "rm_plan_documents"
                and any(
                    col in dst_cols and col not in src_cols
                    for col in ("payload_json", "reviewed_draft_json", "review_json")
                )
            ):
                legacy_cols = [
                    col
                    for col in ("payload_json", "reviewed_draft_json", "review_json")
                    if col in dst_cols and col not in src_cols
                ]
                insert_cols = shared + legacy_cols
                select_sql = ",".join(f'"{col}"' for col in shared)
                obj_idx = shared.index("object_path")
                rows = []
                for row in src.execute(f'SELECT {select_sql} FROM "{table}"'):
                    object_path = row[obj_idx]
                    payload_text = "{}"
                    doc: dict[str, object] = {}
                    if objects_dir is not None and (objects_dir / object_path).is_file():
                        payload_text = (objects_dir / object_path).read_text(encoding="utf-8")
                        parsed = json.loads(payload_text)
                        if isinstance(parsed, dict):
                            doc = parsed
                    extras = []
                    for col in legacy_cols:
                        if col == "payload_json":
                            extras.append(payload_text)
                        elif col == "reviewed_draft_json":
                            extras.append(
                                json.dumps(
                                    doc.get("reviewed_draft", {}),
                                    ensure_ascii=False,
                                    sort_keys=True,
                                    separators=(",", ":"),
                                )
                            )
                        else:
                            extras.append(
                                json.dumps(
                                    doc.get("review", {}),
                                    ensure_ascii=False,
                                    sort_keys=True,
                                    separators=(",", ":"),
                                )
                            )
                    rows.append(row + tuple(extras))
            else:
                insert_cols = shared
                select_sql = ",".join(f'"{col}"' for col in shared)
                rows = src.execute(f'SELECT {select_sql} FROM "{table}"').fetchall()
            if table in state_tables:
                dst.execute(f'DELETE FROM "{table}"')
            if rows:
                placeholders = ",".join("?" for _ in insert_cols)
                insert_sql = ",".join(f'"{col}"' for col in insert_cols)
                dst.executemany(
                    f'INSERT OR REPLACE INTO "{table}" ({insert_sql}) VALUES ({placeholders})',
                    rows,
                )
        dst.commit()
        dst.execute("PRAGMA foreign_keys=ON")
        fk_errors = dst.execute("PRAGMA foreign_key_check").fetchall()
        assert fk_errors == [], f"foreign_key_check failed after copy: {fk_errors}"
