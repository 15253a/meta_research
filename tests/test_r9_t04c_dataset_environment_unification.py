"""Ticket #04c: Dataset x Environment Route-B single-layer snapshot unification."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3

from alembic.config import Config
from alembic import command
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from meta_research.errors import ContractViolation
from meta_research.evidence_resolution import resolve_quest_evidence_ref
from meta_research.migration import upgrade_database
from meta_research.research_content import read_content
from meta_research.rg_overview import build_rg_overview
from meta_research.root_capabilities import _RESEARCH_GRAPH_WRITE_OPERATION_IDS
from meta_research.semantic_mcp import (
    ROOT_AGENT_DATASET_OPERATION_IDS,
    ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
)
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from meta_research.web import create_app
from migration_support import schema_head
from test_dataset_effect_scope_recovery import _scope
from test_r8_batch_c_regressions import _bundle_channel, _r8_five_run_scenario
from test_research_datasets import _asset, _quest, _runtime

HEX64_RE = re.compile(r"\b[0-9a-f]{64}\b")
BANNED_FIELDS = frozenset({
    "payload_hash",
    "receipt",
    "receipt_hash",
    "asset_bindings",
    "selection_count",
    "family_count",
    "family_reader",
    "is_latest",
})


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }


def _index_names(connection: sqlite3.Connection, table: str) -> set[str]:
    return {
        row[1]
        for row in connection.execute(f"PRAGMA index_list('{table}')").fetchall()
    }


def _column_names(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f"PRAGMA table_info('{table}')").fetchall()]


def _assert_zero_hashes_and_banned_fields(payload: object) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            assert key not in BANNED_FIELDS, f"forbidden field leaked: {key}"
            if key == "counts" and isinstance(value, dict):
                assert "family" not in value, "counts.family is bucket-3 banned"
            _assert_zero_hashes_and_banned_fields(value)
    elif isinstance(payload, list):
        for item in payload:
            _assert_zero_hashes_and_banned_fields(item)
    elif isinstance(payload, str):
        assert not HEX64_RE.search(payload), f"64-hex hash leaked in value: {payload!r}"


def _make_gateway(runtime):
    return create_semantic_owner_gateway(
        research_graph=runtime.owners.research_graph,
        agent_runtime=runtime.owners.agent_runtime,
        research_memory=runtime.owners.research_memory,
        advancement_engine_snapshot=lambda: runtime.owners.advancement_engine.query_snapshot(),
        human_collaboration_snapshot=lambda: runtime.owners.human_collaboration.query_snapshot(),
    )


def _issue_channel(gateway, runtime, *, quest_ref: str, run_ref: str = "t04c-run"):
    scope = _scope(
        runtime,
        quest_ref=quest_ref,
        run_ref=run_ref,
        root_ref=f"{run_ref}-root",
        root_kind="idea",
    )
    channel, _ = gateway.issue_channel(
        run_ref=scope["run_ref"],
        attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"],
        fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"],
        root_kind="idea",
        phase="primary",
        operation_ids=(
            *ROOT_AGENT_DATASET_OPERATION_IDS,
            *ROOT_AGENT_ENVIRONMENT_OPERATION_IDS,
            "research_memory.content.read",
            "effects.reconcile",
        ),
    )
    return channel


def _mcp_call(gateway, channel, operation: str, **arguments) -> dict:
    token = channel.connection.token if hasattr(channel, "connection") else channel.token
    _, response = gateway.dispatch(
        token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": operation, "arguments": arguments},
        },
    )
    return response["result"]


def _mcp_ok(response: dict) -> dict:
    assert not response.get("isError"), response
    return response["structuredContent"]


def _auth_client(runtime) -> TestClient:
    client = TestClient(create_app(runtime, base_url="http://testserver", control_key="isolated-test"))
    response = client.post(
        "/auth/bootstrap",
        headers={"Origin": "http://testserver"},
        json={"token": runtime.authentication.issue_bootstrap_token()},
    )
    assert response.status_code == 200
    return client


def test_migration_0097_single_layer_schema_and_checks(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh.sqlite3"
    upgrade_database(db_path)

    with sqlite3.connect(db_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("SELECT version_num FROM alembic_version").fetchall() == [
            (schema_head(),)
        ]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

        tables = _table_names(connection)
        for dropped in (
            "rg_dataset_versions",
            "rg_dataset_version_assets",
            "rg_dataset_derivations",
        ):
            assert dropped not in tables

        for required in (
            "rg_datasets",
            "rg_dataset_assets",
            "rg_dataset_references",
            "rg_dataset_commands",
            "rg_dataset_lineage",
            "rg_environments",
            "rg_environment_assets",
            "rg_environment_references",
            "rg_environment_commands",
            "rg_environment_lineage",
            "rg_resource_selections",
        ):
            assert required in tables

        assert _column_names(connection, "rg_datasets") == [
            "dataset_ref",
            "semantic_key",
            "origin_quest_ref",
            "payload_json",
            "payload_hash",
            "receipt_ref",
            "receipt_hash",
            "accepted_at",
        ]
        assert _column_names(connection, "rg_dataset_assets") == [
            "dataset_ref",
            "asset_version_ref",
        ]
        assert _column_names(connection, "rg_dataset_references") == [
            "dataset_reference_ref",
            "dataset_ref",
            "question_ref",
            "payload_json",
            "payload_hash",
            "receipt_ref",
            "receipt_hash",
            "accepted_at",
        ]
        assert _column_names(connection, "rg_dataset_lineage") == [
            "source_dataset_ref",
            "derived_dataset_ref",
        ]
        assert _column_names(connection, "rg_environment_lineage") == [
            "source_environment_ref",
            "derived_environment_ref",
        ]

        ds_indexes = _index_names(connection, "rg_datasets")
        assert "ix_rg_datasets_semantic_key" in ds_indexes
        assert "ix_rg_datasets_origin_quest_ref" in ds_indexes
        assert "ix_rg_dataset_assets_version" in _index_names(connection, "rg_dataset_assets")
        ds_ref_indexes = _index_names(connection, "rg_dataset_references")
        assert "ix_rg_dataset_references_question" in ds_ref_indexes
        assert "ix_rg_dataset_references_dataset" in ds_ref_indexes
        assert "ix_rg_dataset_lineage_derived" in _index_names(connection, "rg_dataset_lineage")
        assert "ix_rg_environment_lineage_derived" in _index_names(
            connection, "rg_environment_lineage"
        )
        assert "ix_rg_environments_origin_quest_ref" in _index_names(
            connection, "rg_environments"
        )

        # rg_resource_selections accepts environment, dataset, literature and rejects dataset_version.
        for kind in ("environment", "dataset", "literature"):
            connection.execute(
                "INSERT INTO rg_resource_selections (selection_ref, resource_kind, resource_ref) "
                "VALUES (?, ?, ?)",
                (f"sel_{kind}", kind, f"{kind}_1"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO rg_resource_selections (selection_ref, resource_kind, resource_ref) "
                "VALUES ('sel_bad', 'dataset_version', 'dataset_version_1')"
            )

        # DB CHECK constraints block self-loops even if FK enforcement is off for bare rows.
        connection.execute("PRAGMA foreign_keys = OFF")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO rg_dataset_lineage (source_dataset_ref, derived_dataset_ref) "
                "VALUES ('dataset_x', 'dataset_x')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO rg_environment_lineage (source_environment_ref, derived_environment_ref) "
                "VALUES ('environment_x', 'environment_x')"
            )

    # Forward-only downgrade raises explicitly.
    from sqlalchemy import create_engine
    import meta_research

    alembic_ini = Path(meta_research.__file__).parent / "migrations" / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(alembic_ini.parent))
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.connect() as sa_conn:
            cfg.attributes["connection"] = sa_conn
            with pytest.raises(RuntimeError, match="forward-only"):
                command.downgrade(cfg, "0096_r9_t03_counters_companion_blocks")
    finally:
        engine.dispose()


def test_removed_dataset_version_and_derive_operations_absent_everywhere(tmp_path: Path) -> None:
    for removed in (
        "research_graph.datasets.register_version",
        "research_graph.datasets.derive",
    ):
        assert removed not in ROOT_AGENT_DATASET_OPERATION_IDS
        assert removed not in _RESEARCH_GRAPH_WRITE_OPERATION_IDS

    runtime = _runtime(tmp_path / "catalog-check")
    try:
        quest = _quest(runtime, "cat")
        gateway = _make_gateway(runtime)
        channel = _issue_channel(gateway, runtime, quest_ref=quest.quest_ref)
        _, listed = gateway.dispatch(
            channel.token,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        tool_names = {tool["name"] for tool in listed["result"]["tools"]}
        assert "research_graph.datasets.register_version" not in tool_names
        assert "research_graph.datasets.derive" not in tool_names
        assert "research_graph.datasets.register" in tool_names
        assert "research_graph.environments.register" in tool_names

        for removed in (
            "research_graph.datasets.register_version",
            "research_graph.datasets.derive",
        ):
            rec = _mcp_call(
                gateway,
                channel,
                "effects.reconcile",
                operation_id=removed,
                effect_id="missing-effect",
            )
            assert rec.get("isError")
    finally:
        runtime.close()


def test_symmetric_mcp_register_zero_hash_lineage_dedup_and_anti_oracle(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "sym-mcp")
    try:
        graph = runtime.owners.research_graph
        q1 = _quest(runtime, "q1")
        q2 = _quest(runtime, "q2")
        a1 = _asset(runtime, content=b"ds-a1", key="ds-a1")
        a2 = _asset(runtime, content=b"ds-a2", key="ds-a2")
        a3 = _asset(runtime, content=b"ds-a3", key="ds-a3")
        b_priv = _asset(runtime, content=b"q2-priv", key="q2-priv")
        for b in (a1, a2, a3):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="r-" + b.version_ref)
        graph.accept_asset_role(binding=b_priv, role="evidence", quest_ref=q2.quest_ref, idempotency_key="r-priv")

        priv_ds = graph.register_dataset(
            semantic_key="priv:ds", name="Private Q2 DS", meaning="Hidden from Q1",
            selections=[{"version_ref": b_priv.version_ref, "path": None}],
            quest_ref=q2.quest_ref, idempotency_key="priv-ds",
        )
        priv_env = graph.register_environment(
            semantic_key="priv:env", name="Private Q2 Env", meaning="Hidden from Q1",
            source="/opt/priv", quest_ref=q2.quest_ref, idempotency_key="priv-env",
        )

        gateway = _make_gateway(runtime)
        channel = _issue_channel(gateway, runtime, quest_ref=q1.quest_ref)

        # Datasets: selections minItems=1, source optional; rejects legacy 10-field asset_binding.
        bad_empty = _mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-empty", semantic_key="sym:empty", name="Empty", meaning="Nope",
            selections=[],
        )
        assert bad_empty.get("isError")
        bad_legacy = _mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-legacy", semantic_key="sym:legacy", name="Legacy", meaning="Nope",
            selections=[{"asset_binding": a1.as_dict(), "path": None}],
        )
        assert bad_legacy.get("isError")

        d1 = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-1", semantic_key="sym:d1", name="D1", meaning="First parent dataset",
            selections=[{"version_ref": a1.version_ref, "path": None}],
        ))["result"]
        d2 = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-2", semantic_key="sym:d2", name="D2", meaning="Second parent dataset",
            selections=[{"version_ref": a2.version_ref, "path": None}],
        ))["result"]
        _assert_zero_hashes_and_banned_fields(d1)
        _assert_zero_hashes_and_banned_fields(d2)

        # Environments: selections=[] allowed, source required.
        env_no_src = _mcp_call(
            gateway, channel, "research_graph.environments.register",
            effect_id="env-nosrc", semantic_key="sym:enosrc", name="NoSrc", meaning="Nope",
        )
        assert env_no_src.get("isError")
        e1 = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.environments.register",
            effect_id="env-1", semantic_key="sym:e1", name="E1", meaning="First parent env",
            source="/opt/env-1", selections=[],
        ))["result"]
        e2 = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.environments.register",
            effect_id="env-2", semantic_key="sym:e2", name="E2", meaning="Second parent env",
            source="/opt/env-2", selections=[],
        ))["result"]
        _assert_zero_hashes_and_banned_fields(e1)
        _assert_zero_hashes_and_banned_fields(e2)

        # Multi-parent lineage order dedup: [d1, d2] == [d2, d1], processing up to 64 KiB.
        long_proc = "p" * 65536
        dc_a = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-child-a", semantic_key="sym:dc", name="DC", meaning="Merged dataset",
            selections=[{"version_ref": a3.version_ref, "path": None}],
            source_dataset_refs=[d2["dataset_ref"], d1["dataset_ref"]],
            processing=long_proc,
        ))["result"]
        dc_b = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="ds-child-b", semantic_key="sym:dc", name="DC", meaning="Merged dataset",
            selections=[{"version_ref": a3.version_ref, "path": None}],
            source_dataset_refs=[d1["dataset_ref"], d2["dataset_ref"]],
            processing=long_proc,
        ))["result"]
        assert dc_a["dataset_ref"] == dc_b["dataset_ref"]
        assert dc_a["source_dataset_refs"] == sorted([d1["dataset_ref"], d2["dataset_ref"]])
        _assert_zero_hashes_and_banned_fields(dc_a)

        ec_a = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.environments.register",
            effect_id="env-child-a", semantic_key="sym:ec", name="EC", meaning="Merged env",
            source="/opt/env-merged", selections=[],
            source_environment_refs=[e2["environment_ref"], e1["environment_ref"]],
            processing=long_proc,
        ))["result"]
        ec_b = _mcp_ok(_mcp_call(
            gateway, channel, "research_graph.environments.register",
            effect_id="env-child-b", semantic_key="sym:ec", name="EC", meaning="Merged env",
            source="/opt/env-merged", selections=[],
            source_environment_refs=[e1["environment_ref"], e2["environment_ref"]],
            processing=long_proc,
        ))["result"]
        assert ec_a["environment_ref"] == ec_b["environment_ref"]
        assert ec_a["source_environment_refs"] == sorted([e1["environment_ref"], e2["environment_ref"]])
        _assert_zero_hashes_and_banned_fields(ec_a)

        with runtime._database.read() as conn:
            assert conn.execute(
                text("SELECT COUNT(*) FROM rg_dataset_lineage WHERE derived_dataset_ref = :ref"),
                {"ref": dc_a["dataset_ref"]},
            ).scalar_one() == 2
            assert conn.execute(
                text("SELECT COUNT(*) FROM rg_environment_lineage WHERE derived_environment_ref = :ref"),
                {"ref": ec_a["environment_ref"]},
            ).scalar_one() == 2

        # Anti-Oracle: cross-type, malformed, missing, and cross-Quest source_*_refs match byte-identically.
        ds_bad_messages: list[str] = []
        for idx, bad_src in enumerate((
            e1["environment_ref"],
            "not-a-valid-ref",
            "dataset_missing000000",
            priv_ds["dataset_ref"],
        )):
            with pytest.raises(ContractViolation) as exc_info:
                graph.register_dataset(
                    semantic_key=f"bad:ds-{idx}", name="Bad", meaning="Bad src",
                    selections=[{"version_ref": a1.version_ref, "path": None}],
                    source_dataset_refs=[bad_src],
                    quest_ref=q1.quest_ref, idempotency_key=f"bad-ds-{idx}",
                )
            assert exc_info.value.code == "reference.invalid"
            ds_bad_messages.append(exc_info.value.message)
        assert len(set(ds_bad_messages)) == 1

        env_bad_messages: list[str] = []
        for idx, bad_src in enumerate((
            d1["dataset_ref"],
            "not-a-valid-ref",
            "environment_missing000000",
            priv_env["environment_ref"],
        )):
            with pytest.raises(ContractViolation) as exc_info:
                graph.register_environment(
                    semantic_key=f"bad:env-{idx}", name="Bad", meaning="Bad src",
                    source="/opt/bad",
                    source_environment_refs=[bad_src],
                    quest_ref=q1.quest_ref, idempotency_key=f"bad-env-{idx}",
                )
            assert exc_info.value.code == "reference.invalid"
            env_bad_messages.append(exc_info.value.message)
        assert len(set(env_bad_messages)) == 1

        # Same anti-Oracle check at MCP seam (cross-type + cross-Quest).
        mcp_ds_err1 = _mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="mcp-bad-ds-1", semantic_key="bad:mds1", name="Bad", meaning="Bad",
            selections=[{"version_ref": a1.version_ref, "path": None}],
            source_dataset_refs=[e1["environment_ref"]],
        )
        mcp_ds_err2 = _mcp_call(
            gateway, channel, "research_graph.datasets.register",
            effect_id="mcp-bad-ds-2", semantic_key="bad:mds2", name="Bad", meaning="Bad",
            selections=[{"version_ref": a1.version_ref, "path": None}],
            source_dataset_refs=[priv_ds["dataset_ref"]],
        )
        assert mcp_ds_err1.get("isError") and mcp_ds_err2.get("isError")
        assert mcp_ds_err1["structuredContent"] == mcp_ds_err2["structuredContent"]
    finally:
        runtime.close()


def test_cross_quest_child_only_adoption_anti_leakage_and_readers(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "xquest-adopt")
    try:
        graph = runtime.owners.research_graph
        q1 = _quest(runtime, "q1-origin")
        q2 = _quest(runtime, "q2-adopter")

        p_ds_asset = _asset(runtime, content=b"hidden-parent-ds", key="p-ds-asset")
        c_ds_asset = _asset(runtime, content=b"shared-child-ds", key="c-ds-asset")
        p_env_asset = _asset(runtime, content=b"hidden-parent-env", key="p-env-asset")
        c_env_asset = _asset(runtime, content=b"shared-child-env", key="c-env-asset")
        for b in (p_ds_asset, c_ds_asset, p_env_asset, c_env_asset):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q1.quest_ref, idempotency_key="q1-" + b.version_ref)
        # Only child assets are accepted into Q2; parent assets stay private to Q1.
        for b in (c_ds_asset, c_env_asset):
            graph.accept_asset_role(binding=b, role="evidence", quest_ref=q2.quest_ref, idempotency_key="q2-" + b.version_ref)

        p_ds = graph.register_dataset(
            semantic_key="x:p-ds", name="SecretParentDS", meaning="TopSecretDatasetBody",
            selections=[{"version_ref": p_ds_asset.version_ref, "path": None}],
            quest_ref=q1.quest_ref, idempotency_key="p-ds",
        )
        c_ds = graph.register_dataset(
            semantic_key="x:c-ds", name="SharedChildDS", meaning="Adopted child dataset",
            selections=[{"version_ref": c_ds_asset.version_ref, "path": None}],
            source_dataset_refs=[p_ds["dataset_ref"]],
            quest_ref=q1.quest_ref, idempotency_key="c-ds",
        )
        p_env = graph.register_environment(
            semantic_key="x:p-env", name="SecretParentEnv", meaning="TopSecretEnvBody",
            source="/opt/secret-env",
            selections=[{"version_ref": p_env_asset.version_ref, "path": None}],
            quest_ref=q1.quest_ref, idempotency_key="p-env",
        )
        c_env = graph.register_environment(
            semantic_key="x:c-env", name="SharedChildEnv", meaning="Adopted child env",
            source="/opt/child-env",
            selections=[{"version_ref": c_env_asset.version_ref, "path": None}],
            source_environment_refs=[p_env["environment_ref"]],
            quest_ref=q1.quest_ref, idempotency_key="c-env",
        )

        # Q2 adopts ONLY the child dataset and child environment.
        graph.reference_dataset(dataset_ref=c_ds["dataset_ref"], question_ref=q2.question_ref, idempotency_key="q2-ref-ds")
        graph.reference_environment(environment_ref=c_env["environment_ref"], question_ref=q2.question_ref, idempotency_key="q2-ref-env")

        gateway = _make_gateway(runtime)
        q2_channel = _issue_channel(gateway, runtime, quest_ref=q2.quest_ref, run_ref="q2-reader")

        # .read on adopted child hides unaccepted parent IDs while honestly exposing source_count == 1.
        ds_read = _mcp_ok(_mcp_call(
            gateway, q2_channel, "research_graph.datasets.read",
            dataset_ref=c_ds["dataset_ref"],
        ))["result"]
        _assert_zero_hashes_and_banned_fields(ds_read)
        assert ds_read["source_count"] == 1
        assert ds_read["sources"] == []
        assert ds_read["source_dataset_refs"] == []
        assert p_ds["dataset_ref"] not in json.dumps(ds_read)
        assert "SecretParentDS" not in json.dumps(ds_read)

        env_read = _mcp_ok(_mcp_call(
            gateway, q2_channel, "research_graph.environments.read",
            environment_ref=c_env["environment_ref"],
        ))["result"]
        _assert_zero_hashes_and_banned_fields(env_read)
        assert env_read["source_count"] == 1
        assert env_read["sources"] == []
        assert env_read["source_environment_refs"] == []
        assert p_env["environment_ref"] not in json.dumps(env_read)
        assert "SecretParentEnv" not in json.dumps(env_read)

        # .page main reader always points to .read; search by hidden parent ref leaks nothing.
        ds_page = _mcp_ok(_mcp_call(gateway, q2_channel, "research_graph.datasets.page"))
        _assert_zero_hashes_and_banned_fields(ds_page)
        assert [item["dataset_ref"] for item in ds_page["items"]] == [c_ds["dataset_ref"]]
        assert ds_page["items"][0]["reader"]["operation_id"] == "research_graph.datasets.read"
        assert ds_page["items"][0]["source_count"] == 1
        assert p_ds["dataset_ref"] not in json.dumps(ds_page)
        ds_search = _mcp_ok(_mcp_call(
            gateway, q2_channel, "research_graph.datasets.page", query=p_ds["dataset_ref"]
        ))
        assert ds_search["items"] == []

        env_page = _mcp_ok(_mcp_call(gateway, q2_channel, "research_graph.environments.page"))
        _assert_zero_hashes_and_banned_fields(env_page)
        assert [item["environment_ref"] for item in env_page["items"]] == [c_env["environment_ref"]]
        assert env_page["items"][0]["reader"]["operation_id"] == "research_graph.environments.read"
        assert env_page["items"][0]["source_count"] == 1
        assert p_env["environment_ref"] not in json.dumps(env_page)
        env_search = _mcp_ok(_mcp_call(
            gateway, q2_channel, "research_graph.environments.page", query=p_env["environment_ref"]
        ))
        assert env_search["items"] == []

        # Q1 sees 1-hop derived via counts["derived"] and section="derived" drawer symmetrically.
        q1_channel = _issue_channel(gateway, runtime, quest_ref=q1.quest_ref, run_ref="q1-reader")
        p_ds_read = _mcp_ok(_mcp_call(gateway, q1_channel, "research_graph.datasets.read", dataset_ref=p_ds["dataset_ref"], section="derived"))["result"]
        assert p_ds_read["counts"]["derived"] == 1
        assert [d["ref"] for d in p_ds_read["items"]] == [c_ds["dataset_ref"]]
        p_env_read = _mcp_ok(_mcp_call(gateway, q1_channel, "research_graph.environments.read", environment_ref=p_env["environment_ref"], section="derived"))["result"]
        assert p_env_read["counts"]["derived"] == 1
        assert [d["ref"] for d in p_env_read["items"]] == [c_env["environment_ref"]]
    finally:
        runtime.close()


def test_evidence_content_overview_and_web_endpoints_single_layer(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path / "single-layer-consumers")
    try:
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        quest = _quest(runtime, "consumers")
        asset = _asset(runtime, content=b"col1,col2\n10,20\n", key="consumer-csv")
        graph.accept_asset_role(binding=asset, role="evidence", quest_ref=quest.quest_ref, idempotency_key="c-role")
        ds = graph.register_dataset(
            semantic_key="consumer:ds", name="Consumer Dataset", meaning="Readable single-layer dataset",
            selections=[{"version_ref": asset.version_ref, "path": None}],
            quest_ref=quest.quest_ref, idempotency_key="c-ds",
        )
        graph.reference_dataset(dataset_ref=ds["dataset_ref"], question_ref=quest.question_ref, idempotency_key="c-ref")

        resolved = resolve_quest_evidence_ref(
            quest.quest_ref,
            ds["dataset_ref"],
            research_graph=graph,
            research_memory=memory,
            human_collaboration=runtime.owners.human_collaboration,
        )
        assert resolved.entity_kind == "dataset"
        assert resolved.canonical_ref == ds["dataset_ref"]

        with pytest.raises(ContractViolation) as exc_info:
            resolve_quest_evidence_ref(
                quest.quest_ref,
                "dataset_version_deadbeef0000",
                research_graph=graph,
                research_memory=memory,
                human_collaboration=runtime.owners.human_collaboration,
            )
        assert exc_info.value.code == "reference.invalid"

        content = read_content(
            graph,
            memory,
            quest_ref=quest.quest_ref,
            source_ref=ds["dataset_ref"],
            version_ref=asset.version_ref,
            offset=0,
            limit=4096,
        )
        assert "10,20" in content["text"]

        overview = build_rg_overview(graph, memory, quest_ref=quest.quest_ref, current_question_ref=quest.question_ref)
        assert overview is not None
        assert overview["datasets"]["count"] == 1
        assert overview["datasets"]["next_reader"]["operation_id"] == "research_graph.datasets.page"

        client = _auth_client(runtime)
        resp = client.get("/api/v1/research-library/datasets", params={"quest_ref": quest.quest_ref})
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["dataset_ref"] == ds["dataset_ref"]
        assert "dataset_version_ref" not in items[0]

        dl = client.get(
            "/api/v1/research-content/download",
            params={"quest_ref": quest.quest_ref, "source_ref": ds["dataset_ref"], "version_ref": asset.version_ref},
        )
        assert dl.status_code == 200, dl.text
        assert dl.content == b"col1,col2\n10,20\n"
    finally:
        runtime.close()


def test_candidate_promotion_no_blind_prior_env_and_lineage_aware_reuse(tmp_path: Path) -> None:
    runtime, _graph, _handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "promo-t04c")
    graph = runtime.owners.research_graph
    try:
        channel = _bundle_channel(runtime)
        first = _mcp_ok(_mcp_call(
            runtime.harnesses._gateway,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D1", "E1"],
            effect_id="promo-1",
            notes="Initial promotion",
        ))
        assert "dataset_version_refs" not in first
        for entry in first["promoted"]:
            assert "version_label" not in entry
            assert "dataset_version_ref" not in entry

        env_ref = first["environment_refs"][0]
        ds_ref = first["dataset_refs"][0]
        env_row = graph.query_environment(env_ref)
        assert env_row["source_environment_refs"] == []

        # Promote a second environment with the SAME semantic_key (different selections) -> NO blind prior_env_ref guess!
        with runtime._database.read() as conn:
            row = conn.execute(
                text("SELECT payload_json FROM rg_environments WHERE environment_ref = :ref"),
                {"ref": env_ref},
            ).first()
        env_payload = json.loads(row.payload_json)
        second_asset = _asset(runtime, content=b"second-env-config", key="second-env-cfg")
        graph.accept_asset_role(
            binding=second_asset,
            role="evidence",
            quest_ref=env_row["origin_quest_ref"],
            idempotency_key="second-env-role",
        )
        second_env = graph.register_environment(
            semantic_key=env_payload["semantic_key"],
            name="Same Semantic Key Env 2",
            meaning="Must not blindly attach prior_env_ref",
            source="/opt/env-2",
            selections=[{"version_ref": second_asset.version_ref, "path": None}],
            quest_ref=env_row["origin_quest_ref"],
            idempotency_key="second-env-reg",
        )
        assert second_env["source_environment_refs"] == []

        # Re-promote with same candidate selections + explicit source_dataset_refs -> creates a new snapshot, never drops lineage.
        with runtime._database.read() as conn:
            ds_meta = json.loads(
                conn.execute(
                    text("SELECT payload_json FROM rg_datasets WHERE dataset_ref = :ref"),
                    {"ref": ds_ref},
                ).scalar_one()
            )
        parent_ds_ref = ds_ref
        child_ds = graph.register_dataset(
            semantic_key=ds_meta["semantic_key"],
            name="Lineage Child",
            meaning="Same selections, different lineage",
            selections=[{"version_ref": ds_meta["selections"][0]["asset_binding"]["version_ref"], "path": None}],
            source_dataset_refs=[parent_ds_ref],
            quest_ref=ds_meta["origin_quest_ref"],
            idempotency_key="child-ds-with-lineage",
        )
        assert child_ds["dataset_ref"] != parent_ds_ref
        assert child_ds["source_dataset_refs"] == [parent_ds_ref]
    finally:
        runtime.close()


def test_static_guards_no_with_recursive_and_no_src_residuals() -> None:
    root = Path(__file__).resolve().parents[1]
    for rel in (
        "src/meta_research/owners/research_datasets.py",
        "src/meta_research/owners/research_environments.py",
    ):
        source = (root / rel).read_text(encoding="utf-8")
        assert "WITH RECURSIVE" not in source.upper(), f"WITH RECURSIVE forbidden in {rel}"

    forbidden_tokens = (
        "dataset_version",
        "register_version",
        "datasets.derive",
        "rg_dataset_versions",
        "rg_dataset_version_assets",
        "rg_dataset_derivations",
    )
    allowed_paths = {
        "0046_",
        "0051_",
        "0088_",
        "0092_",
        "0097_",
        "web_dist",
    }
    for path in (root / "src").rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".md", ".json", ".ts", ".tsx"}:
            continue
        rel = str(path.relative_to(root))
        if any(marker in rel for marker in allowed_paths):
            continue
        text_body = path.read_text(encoding="utf-8", errors="ignore")
        for token in forbidden_tokens:
            assert token not in text_body, f"residual token {token!r} found in {rel}"
    for path in (root / "web" / "src").rglob("*"):
        if not path.is_file():
            continue
        text_body = path.read_text(encoding="utf-8", errors="ignore")
        for token in forbidden_tokens:
            assert token not in text_body, f"residual token {token!r} found in {path.relative_to(root)}"
