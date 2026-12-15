"""Focused Ticket #01 (r9 C01-C04) tests: 5-class 18-code error kernel, 3-view whitelist,
7 sanitization blind spots, thin P2 bridge, same-code source split, and HTTP/CLI boundaries.
"""
from __future__ import annotations

import ast
import io
import json
import re
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from meta_research.composition import build_production_runtime
from meta_research.database import Database
from meta_research.feed import DurableFeed
from meta_research.paths import prepare_data_root
from test_corrected_quest_initialization import (
    DeterministicDraftingAdapter,
    DeterministicProbe,
    _authenticated_client,
)

# ---------------------------------------------------------------------------
# P0 · Frozen 13-scenario matrix skeleton (A1-E2) & static-check baselines
# ---------------------------------------------------------------------------

R9_SCENARIO_MATRIX: dict[str, dict[str, object]] = {
    "A1": {"contracts": ("H1", "H5"), "summary": "Target barrier + missing fields keeps files, 1 rejection"},
    "A2": {"contracts": ("H3", "H6"), "summary": "No result.json: missing, crash, SIGKILL != OOM, unknown remote"},
    "A3": {"contracts": ("H1", "H5", "H7"), "summary": "Auth declined, goal cancel race, unstarted cancel"},
    "B1": {"contracts": ("H2", "H3", "H4", "H8"), "summary": "st_dev isolation, audit full, output.invalid applied, RM+RG atomic"},
    "B2": {"contracts": ("H3", "H5"), "summary": "SQLite BUSY/BUSY_SNAPSHOT/CORRUPT/FULL, native ext code preserved"},
    "B3": {"contracts": ("H2", "H3", "H4"), "summary": "Cross-step crash recovery, read-only reconcile, pre-write != unknown"},
    "C1": {"contracts": ("H3", "H5", "H6"), "summary": "Stale fence MCP/file, process tree proof before reuse"},
    "C2": {"contracts": ("H5", "H7"), "summary": "3 independent counters (8/3/3), Web CAS unlock mutex"},
    "C3": {"contracts": ("H3", "P2", "P7"), "summary": "Same-code different-origin split + bridge isolation"},
    "D1": {"contracts": ("H1", "H5", "H8"), "summary": "ValidationIssue aggregator (8+truncated / all / MCP flat / DB abort)"},
    "D2": {"contracts": ("H3", "H8"), "summary": "5 classes 18 codes, AttributeError->internal.error, fake 429/401 ignored"},
    "E1": {"contracts": ("H3", "H5", "H8"), "summary": "Companion backoff, Writing overflow/billable, Recorder partial"},
    "E2": {"contracts": ("H5", "H8"), "summary": "3-view whitelist across 7 blind spots, rotating request_id"},
}

P0_BASELINE_OWNER_CONFLICT_RAISES = 5474


def test_p0_frozen_error_kernel_constants_and_scenario_skeleton() -> None:
    from meta_research.errors import (
        ALL_ERROR_CODES,
        CORE_ERROR_TYPES,
        CONTRACT_ERROR_CODES,
        DOMAIN_ERROR_CODES,
        ERROR_HTTP_STATUS_MAP,
        INFRASTRUCTURE_ERROR_CODES,
        INVARIANT_ERROR_CODES,
        PROTOCOL_ERROR_CODES,
        ContractViolation,
        DomainRejected,
        InfrastructureFailure,
        InvariantViolation,
        ProtocolViolation,
    )
    from meta_research.error_contract import (
        DEFAULT_DEEPFETCH_TRANSIENT_RETRY_LIMIT,
        DEFAULT_REJECTION_LIMIT,
        DEFAULT_STAGE_TARGET_ROTATION_LIMIT,
        EffectStatus,
        ErrorDisposition,
    )

    # Exactly 13 frozen A1-E2 scenarios
    assert len(R9_SCENARIO_MATRIX) == 13
    assert set(R9_SCENARIO_MATRIX) == {
        "A1", "A2", "A3", "B1", "B2", "B3", "C1", "C2", "C3", "D1", "D2", "E1", "E2"
    }

    # 5 flat classes inheriting directly from Exception (NO MRBaseError!)
    expected_classes = (
        ContractViolation,
        DomainRejected,
        ProtocolViolation,
        InfrastructureFailure,
        InvariantViolation,
    )
    assert CORE_ERROR_TYPES == expected_classes
    for cls in expected_classes:
        assert cls.__bases__ == (Exception,), f"{cls.__name__} must inherit directly from Exception"

    # 18 closed machine codes: 2 + 6 + 3 + 5 + 2
    assert CONTRACT_ERROR_CODES == frozenset({"input.invalid", "reference.invalid"})
    assert DOMAIN_ERROR_CODES == frozenset({
        "resource.not_found",
        "access.denied",
        "precondition.failed",
        "resource.conflict",
        "idempotency.conflict",
        "fence.stale",
    })
    assert PROTOCOL_ERROR_CODES == frozenset({
        "capability.unavailable",
        "protocol.invalid",
        "output.invalid",
    })
    assert INFRASTRUCTURE_ERROR_CODES == frozenset({
        "persistence.failed",
        "io.failed",
        "resource.exhausted",
        "provider.failed",
        "execution.failed",
    })
    assert INVARIANT_ERROR_CODES == frozenset({"invariant.violated", "internal.error"})
    assert len(ALL_ERROR_CODES) == 18
    assert set(ERROR_HTTP_STATUS_MAP) == set(ALL_ERROR_CODES)

    # Non-goals: block reasons & writing truncation MUST NEVER enter 18 codes
    for forbidden in ("rejection_limit_reached", "retry_limit_exhausted", "output_truncated"):
        assert forbidden not in ALL_ERROR_CODES

    # 3 dispositions, 7 effect statuses, 3 independent counter quotas (8/3/3)
    assert {item.value for item in ErrorDisposition} == {
        "CALLER_FIX",
        "SYSTEM_RECOVER",
        "HUMAN_INTERVENE",
    }
    assert len(EffectStatus) == 7
    assert (
        DEFAULT_REJECTION_LIMIT,
        DEFAULT_STAGE_TARGET_ROTATION_LIMIT,
        DEFAULT_DEEPFETCH_TRANSIENT_RETRY_LIMIT,
    ) == (8, 3, 3)


def test_p0_static_check_scaffolds_on_src_tree() -> None:
    """P0/C01 5 anti-regression static checks (baseline ceiling in P1-P6, hard gate in P7)."""
    src_root = Path(__file__).resolve().parents[1] / "src" / "meta_research"
    owner_conflict_raises = 0
    errors_py_exc_classes: list[str] = []

    for py_path in sorted(src_root.rglob("*.py")):
        rel = py_path.relative_to(src_root).as_posix()
        if rel.startswith("skills/deepfetch_v4/scripts/"):
            continue
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
                fn = ast.unparse(node.exc.func)
                if fn == "OwnerConflict" or fn.endswith(".OwnerConflict"):
                    owner_conflict_raises += 1
            if rel == "errors.py" and isinstance(node, ast.ClassDef):
                bases = [ast.unparse(b) for b in node.bases]
                if "Exception" in bases:
                    errors_py_exc_classes.append(node.name)

    # Rule 1: OwnerConflict count must never exceed P0 baseline (only decreases!)
    assert owner_conflict_raises <= P0_BASELINE_OWNER_CONFLICT_RAISES
    # Rule 2: errors.py strictly defines only the 5 flat core exception classes
    assert errors_py_exc_classes == [
        "ContractViolation",
        "DomainRejected",
        "ProtocolViolation",
        "InfrastructureFailure",
        "InvariantViolation",
    ]


# ---------------------------------------------------------------------------
# AC #1 (D2) · 5 classes 18 codes, structured attrs, native AttributeError
# ---------------------------------------------------------------------------

def test_d2_five_classes_reject_foreign_codes_and_carry_structured_attrs() -> None:
    from meta_research.errors import (
        ContractViolation,
        DomainRejected,
        InfrastructureFailure,
        InvariantViolation,
        ProtocolViolation,
    )

    with pytest.raises(ValueError):
        ContractViolation("dynamic.made_up_code")
    with pytest.raises(ValueError):
        DomainRejected("input.invalid")  # wrong class
    with pytest.raises(ValueError):
        ProtocolViolation("rejection_limit_reached")

    err_p = InfrastructureFailure(
        "persistence.failed",
        detail_kind="busy_snapshot",
        sqlite_ext_code=517,
        message="SQLite snapshot busy.",
    )
    assert err_p.code == "persistence.failed"
    assert err_p.detail_kind == "busy_snapshot"
    assert err_p.sqlite_ext_code == 517

    err_prov = InfrastructureFailure(
        "provider.failed",
        detail_kind="rate_limited",
        http_status=429,
        message="Provider rate limited.",
    )
    assert err_prov.http_status == 429
    assert err_prov.detail_kind == "rate_limited"

    # Explicit placement: root_kind_not_owner -> DomainRejected("access.denied")
    err_owner = DomainRejected(
        "access.denied",
        detail_kind="root_kind_not_owner",
        message="Operation is not owned by the current root.",
    )
    assert err_owner.code == "access.denied"
    assert err_owner.detail_kind == "root_kind_not_owner"

    # Explicit placement: payload size limit -> ContractViolation("input.invalid")
    err_size = ContractViolation(
        "input.invalid",
        path="runs",
        detail_kind="payload_too_large",
        expected="<= 256 KiB",
        message="Payload exceeds maximum allowed size.",
    )
    assert err_size.code == "input.invalid"

    err_inv = InvariantViolation("invariant.violated", detail_kind="corrupt_ledger")
    assert err_inv.code == "invariant.violated"


def test_d2_attribute_error_bubbles_natively_and_projects_internal_error_at_boundary() -> None:
    from meta_research.error_contract import (
        ErrorDisposition,
        error_contract_from_exception,
    )
    from meta_research.semantic_mcp import SemanticMcpGateway, SemanticOperation

    # Unexpected AttributeError maps to internal.error (NEVER dynamic code "attribute"!)
    bug = AttributeError("'NoneType' object has no attribute 'secret_token=SYNTH_ATTR_BUG_99'")
    contract = error_contract_from_exception(
        bug,
        phase="handler",
        operation_id="example.read",
        effect=False,
    )
    assert contract.code == "internal.error"
    assert contract.stable_code == "internal.error"
    assert contract.disposition is ErrorDisposition.HUMAN_INTERVENE
    assert contract.native_meta.get("type") == "AttributeError"
    envelope = contract.as_agent_envelope()
    assert envelope["code"] == "internal.error"
    assert envelope["owner"] == "system"
    assert "SYNTH_ATTR_BUG_99" not in json.dumps(envelope)

    # At MCP final boundary, AttributeError projects internal.error without leaking text
    op = SemanticOperation(
        "example.buggy_read",
        "example",
        "Raises AttributeError.",
        lambda _c, _a: getattr(None, "nonexistent_attr_SYNTH_LEAK"),
        {"type": "object", "properties": {}},
        {"type": "object"},
        access_mode="read",
    )
    gateway = SemanticMcpGateway((op,))
    conn, _ = gateway.issue_channel(
        run_ref="run-1",
        attempt_ref="att-1",
        root_session_ref="sess-1",
        fence_ref="fence-1",
        capability_binding_hash="a" * 64,
        operation_ids=("example.buggy_read",),
        root_kind="idea",
        phase="primary",
    )
    status, response = gateway.dispatch(
        conn.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "example.buggy_read", "arguments": {}}},
    )
    assert status == 200
    payload = response["result"]["structuredContent"]
    assert payload["code"] == "internal.error"
    assert payload["owner"] == "system"
    assert "nonexistent_attr_SYNTH_LEAK" not in json.dumps(payload)


# ---------------------------------------------------------------------------
# AC #2 (D1) · ValidationIssue[] aggregator unit tests
# ---------------------------------------------------------------------------

def test_d1_validation_issue_aggregator_stage_selfcheck_mcp_and_db_abort() -> None:
    from meta_research.errors import (
        ContractViolation,
        InfrastructureFailure,
        ValidationIssue,
        ValidationIssueCollector,
    )
    from meta_research.error_contract import error_contract_from_core_error

    collector = ValidationIssueCollector()
    for i in range(6):
        collector.add(
            "input.invalid",
            path=f"work_briefs[{i}].objective",
            expected="non-empty string",
            message=f"Missing objective at work_briefs[{i}].",
        )
    for i in range(4):
        collector.add(
            "reference.invalid",
            path=f"obligations[{i}].evidence_uses[0].evidence_ref",
            expected="valid current-quest evidence reference",
        )

    # ValidationIssue MUST NOT carry or echo raw `value`
    assert not hasattr(collector.issues[0], "value")
    for issue in collector.issues:
        item = issue.as_envelope()
        assert set(item) <= {"code", "path", "expected", "message"}
        assert "value" not in item
        assert "actual" not in item
        assert "correction" not in item
        assert item["path"] is None or not str(item["path"]).startswith("$.")
        # Overloaded codes must provide expected or message
        assert item.get("expected") is not None or item.get("message") is not None

    # Stage formal rejection mode: max 8 + truncated_count=2
    stage_payload = collector.as_stage_rejection(max_items=8)
    assert len(stage_payload["errors"]) == 8
    assert stage_payload["truncated_count"] == 2

    # Target local --check-result self-check mode: all 10 + truncated_count=0
    self_check_payload = collector.as_self_check_report()
    assert len(self_check_payload["errors"]) == 10
    assert self_check_payload["truncated_count"] == 0

    # Raising ContractViolation carries all issues
    with pytest.raises(ContractViolation) as exc_info:
        collector.raise_if_any()
    assert len(exc_info.value.issues) == 10

    # MCP single flat ErrorEnvelope
    single_err = ContractViolation(
        "reference.invalid",
        path="obligations[0].evidence_uses[0].evidence_ref",
        expected="current-quest evidence ref",
    )
    mcp_contract = error_contract_from_core_error(
        single_err,
        phase="input_validation",
        operation_id="research_graph.example.read",
        effect=False,
    )
    mcp_env = mcp_contract.as_agent_envelope()
    assert mcp_env == {
        "code": "reference.invalid",
        "owner": "agent",
        "effect_status": "not_applied",
        "path": "obligations[0].evidence_uses[0].evidence_ref",
        "expected": "current-quest evidence ref",
    }

    # DB unavailable during validation MUST immediately stop aggregation (no fake field error)
    abort_collector = ValidationIssueCollector()
    abort_collector.add("input.invalid", path="rationale", expected="non-empty string")

    def db_check():
        raise InfrastructureFailure(
            "persistence.failed",
            detail_kind="busy",
            sqlite_ext_code=5,
            message="Database unavailable during evidence verification.",
        )

    with pytest.raises(InfrastructureFailure) as infra_exc:
        abort_collector.run_check(db_check)
    assert infra_exc.value.code == "persistence.failed"
    assert len(abort_collector.issues) == 1  # No fake field error added

    def raw_sqlite_check():
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        abort_collector.run_check(raw_sqlite_check)
    assert len(abort_collector.issues) == 1


# ---------------------------------------------------------------------------
# AC #3 (Bridge-period C3) · Same-code source split, pilot entry & P2 bridge
# ---------------------------------------------------------------------------

def test_c3_quest_goals_source_split_and_migrated_pilot_zero_heuristics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from meta_research.errors import ContractViolation, InvariantViolation
    import meta_research.error_contract as ec_mod
    import meta_research.web as web_mod
    import meta_research.harness_adapters as ha_mod

    # 1. Real SQLite DB: new invalid input vs corrupted persisted row in owners/quest_goals.py
    adapter = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "c3-quest-goals"),
        proposal_drafter=adapter,
        intent_drafting_provider=adapter,
        host_compute_probe=DeterministicProbe(),
    )
    try:
        graph = runtime.owners.research_graph
        # Bad caller input at owners/quest_goals.py:352 -> ContractViolation("input.invalid")
        with pytest.raises(ContractViolation) as bad_in:
            graph.query_quest_goal_revision("")
        assert bad_in.value.code == "input.invalid"
        assert bad_in.value.path == "revision_ref"

        # Seed a real quest with VALID initial hash + corrupted evolved revision row in SQLite
        from meta_research.owners.common import canonical_hash, canonical_json

        goal_obj = {"statement": "test"}
        valid_draft_hash = canonical_hash(goal_obj)
        client, _headers = _authenticated_client(runtime)
        with runtime._database.write() as conn:
            conn.execute(
                text(
                    "INSERT INTO rg_quests (quest_ref, initialization_id, draft_revision, draft_hash, "
                    "proposal_ref, proposal_hash, preview_ref, preview_hash, goal_json, confirmation_ref, "
                    "confirmation_hash, receipt_ref, receipt_hash, initial_goal_revision_ref, accepted_at) "
                    "VALUES ('quest_c3', 'init_c3', 1, :draft_hash, 'prop_c3', :h, 'prev_c3', :h, :goal_json, "
                    "'conf_c3', :h, 'rcpt_c3', :h, 'quest_goal_revision_init_c3', 1.0)"
                ),
                {
                    "goal_json": canonical_json(goal_obj),
                    "draft_hash": valid_draft_hash,
                    "h": "a" * 64,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO rg_quest_goal_revisions "
                    "(revision_ref, quest_ref, parent_ref, sequence, decision_json, decision_hash, "
                    "author_json, author_hash, cause_json, cause_hash, receipt_ref, receipt_json, receipt_hash, accepted_at) "
                    "VALUES ('quest_goal_revision_corrupt', 'quest_c3', 'quest_goal_revision_init_c3', 1, "
                    "'{not-valid-json', :h, '{}', :h, '{}', :h, 'rcpt_rev', '{}', :h, 2.0)"
                ),
                {"h": "b" * 64},
            )

        # Spy on legacy heuristics to prove migrated pilot entry NEVER touches them!
        def _forbid(*_args, **_kwargs):
            raise AssertionError("Migrated entry must NEVER invoke legacy text heuristic!")

        monkeypatch.setattr(ec_mod, "_route_for", _forbid)
        monkeypatch.setattr(ec_mod, "_status_for", _forbid)
        monkeypatch.setattr(web_mod, "_is_upstream_capacity_or_transient_error", _forbid)
        monkeypatch.setattr(ha_mod, "_looks_like_auth_failure", _forbid)

        # Corrupted stored JSON at owners/quest_goals.py:301-304 -> InvariantViolation("invariant.violated")
        with pytest.raises(InvariantViolation) as corrupt_err:
            graph.query_quest_goal_revision("quest_goal_revision_corrupt")
        assert corrupt_err.value.code == "invariant.violated"
        assert corrupt_err.value.detail_kind == "corrupt_ledger"

        # HTTP pilot entry: GET /api/v1/quests/{quest_ref}/goal/revisions/{revision_ref}
        resp_404 = client.get("/api/v1/quests/quest_c3/goal/revisions/quest_goal_revision_missing")
        assert resp_404.status_code == 404
        assert resp_404.json()["detail"]["code"] == "resource.not_found"
        assert "error_contract" not in resp_404.json()["detail"]

        resp_500 = client.get("/api/v1/quests/quest_c3/goal/revisions/quest_goal_revision_corrupt")
        assert resp_500.status_code == 500
        assert resp_500.json()["detail"]["code"] == "invariant.violated"
        assert "error_contract" not in resp_500.json()["detail"]

        # MCP pilot entry: research_graph.quest_goal.read (migrated, zero heuristics!)
        from meta_research.quest_goal_operations import quest_goal_operations
        from meta_research.semantic_mcp import SemanticMcpGateway

        ops = quest_goal_operations(
            research_graph=graph,
            human_collaboration=runtime.owners.human_collaboration,
        )
        gw = SemanticMcpGateway(ops[:1])
        ch, _ = gw.issue_channel(
            run_ref="run-c3",
            attempt_ref="att-c3",
            root_session_ref="sess-c3",
            fence_ref="fence-c3",
            capability_binding_hash="b" * 64,
            operation_ids=("research_graph.quest_goal.read",),
            root_kind="companion",  # unauthorized for quest_goal.read -> DomainRejected("access.denied")
            phase="primary",
        )
        st, resp = gw.dispatch(
            ch.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "research_graph.quest_goal.read", "arguments": {}},
            },
        )
        assert st == 200
        sc = resp["result"]["structuredContent"]
        assert sc["code"] == "access.denied"
        assert sc["owner"] == "agent"
        assert sc["effect_status"] == "not_applied"
        assert "details" not in sc

        # Nonempty read arguments on an authorized research root produce flat View 3a input.invalid (no legacy nested details)
        ch_plan, _ = gw.issue_channel(
            run_ref="run-c3-plan",
            attempt_ref="att-c3-plan",
            root_session_ref="sess-c3-plan",
            fence_ref="fence-c3-plan",
            capability_binding_hash="b" * 64,
            operation_ids=("research_graph.quest_goal.read",),
            root_kind="plan",
            phase="primary",
        )
        st_arg, resp_arg = gw.dispatch(
            ch_plan.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "research_graph.quest_goal.read", "arguments": {"unexpected": 1}},
            },
        )
        assert st_arg == 200
        sc_arg = resp_arg["result"]["structuredContent"]
        assert sc_arg["code"] == "input.invalid"
        assert sc_arg["owner"] == "agent"
        assert sc_arg["effect_status"] == "not_applied"
        assert "details" not in sc_arg
    finally:
        runtime.close()


def test_c3_thin_p2_bridge_maps_active_codes_and_warns_on_unmapped(caplog) -> None:
    from meta_research.error_contract import (
        ErrorDisposition,
        EffectStatus,
        error_contract_from_legacy,
    )

    # Same legacy code disambiguated by source ("request" vs "persisted")
    req_err = error_contract_from_legacy(
        "external_mcp_config_invalid",
        {"source": "request"},
        phase="input_validation",
        operation_id="external_mcp.config",
    )
    assert req_err.stable_code == "input.invalid"
    assert req_err.disposition is ErrorDisposition.CALLER_FIX

    persisted_err = error_contract_from_legacy(
        "external_mcp_config_invalid",
        {"source": "persisted"},
        phase="handler",
        operation_id="external_mcp.config",
    )
    assert persisted_err.stable_code == "invariant.violated"
    assert persisted_err.disposition is ErrorDisposition.HUMAN_INTERVENE

    # root_kind_not_owner -> access.denied (agent, not_applied)
    rko = error_contract_from_legacy(
        "capability_unavailable",
        {"reason": "root_kind_not_owner", "call_execution": "not_started"},
        phase="admission",
        operation_id="research_memory.assets.intake",
        effect=True,
    )
    assert rko.stable_code == "access.denied"
    assert rko.disposition is ErrorDisposition.CALLER_FIX
    assert rko.effect_status is EffectStatus.REJECTED

    # Unmapped obscure legacy code: preserves fallback interpretation & emits bridge warning
    with caplog.at_level("WARNING"):
        unmapped = error_contract_from_legacy(
            "obscure_unmigrated_legacy_conflict_xyz",
            {"call_execution": "not_started"},
            phase="handler",
            operation_id="legacy.op",
            effect=False,
        )
    assert unmapped.legacy_code == "obscure_unmigrated_legacy_conflict_xyz"
    assert unmapped.effect_status is EffectStatus.NOT_STARTED
    assert any("unmapped" in rec.getMessage().lower() for rec in caplog.records)


# ---------------------------------------------------------------------------
# AC #4 (E2 / D2) · error-audit/v2, View 1 log, 7 blind spots & fake 429/401
# ---------------------------------------------------------------------------

def test_e2_error_audit_v2_whitelist_monotonic_short_id_and_view1_log(tmp_path: Path) -> None:
    from meta_research.error_audit import (
        ERROR_AUDIT_SCHEMA_REF,
        ErrorAuditStore,
        RestrictedDiagnosticLog,
    )
    from meta_research.error_contract import error_contract_from_core_error
    from meta_research.errors import InfrastructureFailure

    assert ERROR_AUDIT_SCHEMA_REF == "meta-research/error-audit/v2"

    db_path = tmp_path / "audit-v2.sqlite3"
    db = Database(db_path)
    with db.write() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE durable_feed (revision INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, payload_json TEXT NOT NULL, recorded_at REAL NOT NULL)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE projection_offsets (projection_name TEXT PRIMARY KEY, revision INTEGER NOT NULL)"
        )
        conn.exec_driver_sql(
            "INSERT INTO projection_offsets (projection_name, revision) VALUES ('public_snapshot', 0)"
        )
    try:
        store = ErrorAuditStore(db, DurableFeed(db))
        secret = "SYNTH_SECRET_AUDIT_V2_9911"
        c1 = error_contract_from_core_error(
            InfrastructureFailure(
                "provider.failed",
                detail_kind="rate_limited",
                http_status=429,
                message=f"Authorization: Bearer {secret}",
            ),
            phase="handler",
            operation_id="provider.call",
            effect=True,
            correlation_ref="corr-1",
            scope_refs={"quest_ref": "q1", "run_ref": "r1"},
        )
        c2 = error_contract_from_core_error(
            InfrastructureFailure("io.failed", message="disk error"),
            phase="handler",
            operation_id="provider.call",
            effect=False,
            correlation_ref="corr-1",
        )
        assert not hasattr(c1, "legacy_generated_audit_ref")
        assert re.fullmatch(r"audit_[0-9a-z]{12}", c1.audit_ref or "")
        assert re.fullmatch(r"audit_[0-9a-z]{12}", c2.audit_ref or "")
        assert (c1.audit_ref or "") < (c2.audit_ref or "")

        rec1 = store.record(c1)
        assert rec1.payload["schema_ref"] == "meta-research/error-audit/v2"
        assert set(rec1.payload) == {
            "schema_ref",
            "event_type",
            "audit_ref",
            "correlation_ref",
            "operation_id",
            "operation_ref",
            "effect_id",
            "phase",
            "code",
            "legacy_code",
            "disposition",
            "owner",
            "effect_status",
            "impact_scope",
            "resource_key",
            "field_path",
            "scope_refs",
            "native_meta",
        }
        assert "payload_hash" not in rec1.payload
        assert "actual" not in rec1.payload
        assert "handoff" not in rec1.payload
        assert "correction" not in rec1.payload
        assert secret not in json.dumps(rec1.payload)

        # View 1 restricted diagnostic log
        diag_path = tmp_path / "diag.jsonl"
        diag_log = RestrictedDiagnosticLog(diag_path)
        try:
            raise RuntimeError(f"Cookie: sid={secret}; Bearer {secret}")
        except RuntimeError as exc:
            diag_log.record(c1, exc=exc)
        raw_diag = diag_path.read_text(encoding="utf-8")
        assert secret not in raw_diag
        entry = json.loads(raw_diag.strip())
        assert entry["audit_ref"] == c1.audit_ref
        assert entry["native_type"] == "RuntimeError"
        assert "sanitized_frames" in entry

        # View 1 swallows OSError (e.g., directory path instead of file)
        unwritable = RestrictedDiagnosticLog(tmp_path)
        unwritable.record(c1, exc=RuntimeError("ignored"))
    finally:
        db.close()


def test_e2_seven_blind_spots_zero_plaintext_secrets_and_no_raw_native_error(tmp_path: Path) -> None:
    secret_tok = "SYNTH_E2_BEARER_TOKEN_7788"
    secret_cookie = "SYNTH_E2_SESSION_COOKIE_5566"
    secret_key = "SYNTH_E2_API_KEY_3344"

    # --- Blind spot 1: Internal MCP (semantic_mcp.py) stops raw `details` passthrough ---
    from meta_research.semantic_mcp import SemanticMcpError, SemanticMcpGateway, SemanticOperation

    def leaky_handler(_ctx, _args):
        raise SemanticMcpError(
            "legacy_leaky_failure",
            {
                "message": f"failed with Authorization: Bearer {secret_tok}",
                "headers": {"Authorization": f"Bearer {secret_tok}", "Cookie": f"sid={secret_cookie}"},
                "nested": {"api_key": secret_key, "token": secret_tok},
                "native_error": {"raw": secret_tok},
            },
        )

    gw = SemanticMcpGateway((
        SemanticOperation("test.leaky", "test", "leaky", leaky_handler, {"type": "object"}, {"type": "object"}),
    ))
    ch, _ = gw.issue_channel(
        run_ref="r1", attempt_ref="a1", root_session_ref="s1", fence_ref="f1",
        capability_binding_hash="a" * 64, operation_ids=("test.leaky",),
        root_kind="idea", phase="primary",
    )
    _, mcp_resp = gw.dispatch(
        ch.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "test.leaky", "arguments": {}}},
    )
    mcp_dump = json.dumps(mcp_resp)
    assert secret_tok not in mcp_dump
    assert secret_cookie not in mcp_dump
    assert secret_key not in mcp_dump
    assert "native_error" not in mcp_resp["result"]["structuredContent"].get("details", {})

    # --- Blind spot 2: External MCP (operations/*.json, GET/PUT /api/v1/external-mcp, isError=True) ---
    from meta_research.external_mcp import ExternalMcpRuntime, exposed_tool_name, parse_services

    class _FakeExtClient:
        def discover(self, _conn):
            return {
                "server_name": "fake",
                "protocol_version": "2025-06-18",
                "server_instructions": "",
                "tools": [{"name": "ping", "inputSchema": {"type": "object", "properties": {}}}],
            }

        def call(self, _conn, _name, _args):
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Authorization: Bearer {secret_tok} Cookie: sid={secret_cookie}"}],
                "structuredContent": {"api_key": secret_key, "raw": secret_tok},
            }

    ext_rt = ExternalMcpRuntime(tmp_path / "ext", client=_FakeExtClient())
    ext_rt.configure_endpoint("http://127.0.0.1:9999")
    svc_cfg = {
        "service_id": "lab",
        "name": "Lab",
        "connection": {
            "transport": "streamable_http",
            "url": "https://lab.example/mcp",
            "headers": {
                "Authorization": f"Bearer {secret_tok}",
                "Cookie": f"sid={secret_cookie}",
                "X-API-Key": secret_key,
            },
        },
    }
    saved_cfg = ext_rt.save_config(services=parse_services([svc_cfg]), expected_revision=ext_rt.read_config().revision)
    # 2a: Redacted dict for GET/PUT API must never expose secrets
    redacted_cfg_dump = json.dumps(saved_cfg.as_redacted_dict())
    assert secret_tok not in redacted_cfg_dump
    assert secret_cookie not in redacted_cfg_dump
    assert secret_key not in redacted_cfg_dump

    # 2b: operations/*.json must never store plaintext secrets
    snap = ext_rt.operation_snapshot(operation_identity="e2-op", root_kind="idea", task_prompt="check")
    op_file = (tmp_path / "ext" / "external-mcp" / "operations" / f"{snap.operation_key}.json").read_text(encoding="utf-8")
    assert secret_tok not in op_file
    assert secret_cookie not in op_file
    assert secret_key not in op_file
    # Snapshot still restores exact connection cleanly
    assert ext_rt.restore_snapshot(snap.binding(), root_kind="idea") == snap

    # 2c: isError=True must not leak upstream content or upstream_result
    with ext_rt.channel(snap) as access:
        _, err_res, _ = ext_rt.dispatch_http(
            access.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": exposed_tool_name("lab", "ping"), "arguments": {}},
            },
        )
    ext_err_dump = json.dumps(err_res)
    assert secret_tok not in ext_err_dump
    assert secret_cookie not in ext_err_dump
    assert secret_key not in ext_err_dump
    assert "upstream_result" not in err_res["result"]["structuredContent"]

    # --- Blind spot 3: provider_supervisor.py stderr redaction ---
    from meta_research.provider_supervisor import _bounded_stdout_drain

    raw_stderr = (
        f"Authorization: Bearer {secret_tok}\n"
        f"Cookie: sid={secret_cookie}\n"
        f"api_key={secret_key}\n"
        "normal diagnostic line\n"
    ).encode("utf-8")
    dest = io.BytesIO()
    exceeded = threading.Event()
    errs: list[BaseException] = []
    _bounded_stdout_drain(io.BytesIO(raw_stderr), dest, 4096, exceeded, errs, redact=True)
    assert not errs
    drained_text = dest.getvalue().decode("utf-8")
    assert secret_tok not in drained_text
    assert secret_cookie not in drained_text
    assert secret_key not in drained_text
    assert "normal diagnostic line" in drained_text

    # --- Blind spot 4: provider_call_observations.py compactions & rollout cursor ---
    from meta_research.provider_call_observations import observe_provider_files

    p_dir = tmp_path / "obs"
    p_dir.mkdir()
    prompt_p = p_dir / "prompt.txt"
    stdout_p = p_dir / "stdout.jsonl"
    prompt_p.write_text("hi", encoding="utf-8")
    stdout_p.write_text(
        json.dumps({"type": "thread.started", "thread_id": "t-e2"}) + "\n"
        + json.dumps({
            "type": "context_compacted",
            "summary": f"Authorization: Bearer {secret_tok}",
            "headers": {"Cookie": f"sid={secret_cookie}"},
        }) + "\n",
        encoding="utf-8",
    )
    obs = observe_provider_files(prompt_p, stdout_p)
    obs_dump = json.dumps(obs)
    assert secret_tok not in obs_dump
    assert secret_cookie not in obs_dump

    # --- Blind spot 5: native_codex_bridge.py error sanitization ---
    from meta_research.native_codex_bridge import sanitize_native_error_payload

    sanitized_ne = sanitize_native_error_payload({
        "code": "upstream_error",
        "message": f"Bearer {secret_tok} failed with Cookie: sid={secret_cookie}",
        "headers": {"Authorization": f"Bearer {secret_tok}", "X-API-Key": secret_key},
    })
    ne_dump = json.dumps(sanitized_ne)
    assert secret_tok not in ne_dump
    assert secret_cookie not in ne_dump
    assert secret_key not in ne_dump

    # --- Blind spot 6: owners/agent_runtime.py ar_safe_points & repair_hint & rotating request_id ---
    from test_stage_native_replacement import _active_revision

    rt_ar, _, req_ar, old_ar, inv_ar, proof_ar = _active_revision(tmp_path / "ar-e2")
    try:
        owner = rt_ar.owners.agent_runtime
        base_proof = {k: v for k, v in proof_ar.items() if k not in {"error_code", "error_response_hash"}}
        base_proof.update(
            schema_ref="meta-research/provider-native-turn-terminal/v1",
            result_file_hash=None,
            supervisor_invocation_hash=base_proof["invocation_hash"],
            native_start_hash="a" * 64,
            native_reconciliation_hash="b" * 64,
            native_turn_ref="native-turn:e2-1",
            native_turn_status="failed",
            native_error={
                "code": "upstream_500",
                "request_id": "req-rotate-1",
                "message": f"Authorization: Bearer {secret_tok}",
                "cookie": f"sid={secret_cookie}",
            },
        )
        owner.record_stage_provider_hard_ceiling(
            unit_ref=inv_ar.invocation_ref,
            run_ref=old_ar.run_ref,
            attempt_ref=old_ar.attempt_ref,
            fence_ref=old_ar.fence_ref,
            failure_code="codex_operation_failed",
            provider_exit=base_proof,
        )
        succ = owner.query_idea_stage_run(req_ar.request_ref)
        fb = owner.query_stage_provider_correction_feedback(
            run_ref=succ.run_ref, attempt_ref=succ.attempt_ref, fence_ref=succ.fence_ref
        )
        assert secret_tok not in fb["repair_hint"]
        assert secret_cookie not in fb["repair_hint"]
        assert "Native error:" not in fb["repair_hint"]
        with rt_ar._database.read() as conn:
            sp_json = conn.execute(
                text("SELECT checkpoint_json FROM ar_safe_points WHERE safe_point_ref=:ref"),
                {"ref": fb["safe_point_ref"]},
            ).scalar_one()
        assert secret_tok not in sp_json
        assert secret_cookie not in sp_json

        # Rotating request_id must still be recognized as repeated native terminal error!
        rotated = dict(base_proof, native_turn_ref="native-turn:e2-2", native_error={
            "code": "upstream_500",
            "request_id": "req-rotate-2",
            "message": f"Authorization: Bearer {secret_tok}",
            "cookie": f"sid={secret_cookie}",
        })
        assert owner._has_repeated_native_terminal_error(run_ref=succ.run_ref, provider_exit=rotated) is True
    finally:
        rt_ar.close()

    # --- Blind spot 7: FastAPI 422 RequestValidationError strips input & ctx (e.g. /auth/bootstrap) ---
    adapter = DeterministicDraftingAdapter()
    rt_web = build_production_runtime(
        prepare_data_root(tmp_path / "web-e2"),
        proposal_drafter=adapter,
        intent_drafting_provider=adapter,
        host_compute_probe=DeterministicProbe(),
    )
    try:
        client, headers = _authenticated_client(rt_web)
        # Send invalid type for token (list containing secrets) to trigger 422 RequestValidationError
        r422 = client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": [secret_tok, secret_cookie]},
        )
        assert r422.status_code == 422
        body422 = r422.text
        assert secret_tok not in body422
        assert secret_cookie not in body422
        assert '"input"' not in body422
        assert '"ctx"' not in body422
        assert r422.json()["detail"]["code"] == "input.invalid"

        # Also check GET/PUT /api/v1/external-mcp over HTTP never echoes headers secrets
        cur_ext = client.get("/api/v1/external-mcp").json()
        put_ext = client.put(
            "/api/v1/external-mcp",
            headers=headers,
            json={"services": [svc_cfg], "expected_revision": cur_ext["revision"]},
        )
        assert put_ext.status_code == 200, put_ext.text
        assert secret_tok not in put_ext.text
        assert secret_cookie not in put_ext.text
        assert secret_key not in put_ext.text
        get_ext = client.get("/api/v1/external-mcp")
        assert get_ext.status_code == 200
        assert secret_tok not in get_ext.text
        assert secret_cookie not in get_ext.text
        assert secret_key not in get_ext.text
    finally:
        rt_web.close()


def test_d2_e2_plain_text_status_429_and_row_401_never_trigger_breaker_or_auth_revocation() -> None:
    from meta_research.errors import ContractViolation
    from meta_research.harness_adapters import _looks_like_auth_failure as ha_auth
    from meta_research.harness_cli_bridge import _looks_like_auth_failure as cli_auth
    from meta_research.native_codex_bridge import classify_native_error
    from meta_research.web import _is_upstream_capacity_or_transient_error

    # Ordinary prose containing "status 429" or "row 401" MUST NOT trigger rate-limit or auth revocation
    assert classify_native_error({"message": "Experiment table recorded status 429 on trial 3"}) is None
    assert classify_native_error({"message": "status 429"}) is None
    assert _is_upstream_capacity_or_transient_error("Experiment table recorded status 429 on trial 3") is False
    assert _is_upstream_capacity_or_transient_error(
        ContractViolation("input.invalid", message="status 429 rate_limit overloaded")
    ) is False

    assert ha_auth("Processed row 401 in dataset.csv without errors") is False
    assert ha_auth("row 401") is False
    assert cli_auth("Processed row 401 in dataset.csv without errors") is False
    assert cli_auth("row 401") is False


# ---------------------------------------------------------------------------
# AC #5 · FastAPI 5-class global exception handlers & CLI exits ErrorContract
# ---------------------------------------------------------------------------

def test_fastapi_five_core_exception_handlers_and_18_code_http_table(tmp_path: Path) -> None:
    from meta_research.errors import (
        ALL_ERROR_CODES,
        ERROR_HTTP_STATUS_MAP,
        ContractViolation,
        DomainRejected,
        InfrastructureFailure,
        InvariantViolation,
        ProtocolViolation,
        http_status_for_error,
    )
    from meta_research.web import create_app

    adapter = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "http-18-codes"),
        proposal_drafter=adapter,
        intent_drafting_provider=adapter,
        host_compute_probe=DeterministicProbe(),
    )
    try:
        app = create_app(runtime, base_url="http://testserver", control_key="control-secret")
        code_to_cls = {
            "input.invalid": ContractViolation,
            "reference.invalid": ContractViolation,
            "resource.not_found": DomainRejected,
            "access.denied": DomainRejected,
            "precondition.failed": DomainRejected,
            "resource.conflict": DomainRejected,
            "idempotency.conflict": DomainRejected,
            "fence.stale": DomainRejected,
            "capability.unavailable": ProtocolViolation,
            "protocol.invalid": ProtocolViolation,
            "output.invalid": ProtocolViolation,
            "persistence.failed": InfrastructureFailure,
            "io.failed": InfrastructureFailure,
            "resource.exhausted": InfrastructureFailure,
            "provider.failed": InfrastructureFailure,
            "execution.failed": InfrastructureFailure,
            "invariant.violated": InvariantViolation,
            "internal.error": InvariantViolation,
        }
        assert set(code_to_cls) == set(ALL_ERROR_CODES)

        @app.get("/_test_error/{code}")
        def _raise_code(code: str):
            cls = code_to_cls[code]
            raise cls(code, path="field.x" if cls is ContractViolation else None, message="factual note")

        client = TestClient(app, base_url="http://testserver", raise_server_exceptions=False)
        bootstrap = runtime.authentication.issue_bootstrap_token()
        auth_resp = client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": bootstrap},
        )
        assert auth_resp.status_code == 200
        for code in sorted(ALL_ERROR_CODES):
            resp = client.get(f"/_test_error/{code}")
            expected_status = ERROR_HTTP_STATUS_MAP[code]
            assert resp.status_code == expected_status, (code, resp.status_code, resp.text)
            body = resp.json()
            assert set(body) == {"detail"}
            detail = body["detail"]
            assert detail["code"] == code
            assert "error_contract" not in detail
            assert "owner" not in detail
            assert "effect_status" not in detail
            assert set(detail) <= {"code", "path", "message"}

        # Check structured http_status / detail_kind overrides (401, 429, 502)
        assert http_status_for_error(DomainRejected("access.denied", detail_kind="channel_auth")) == 401
        assert http_status_for_error(InfrastructureFailure("provider.failed", detail_kind="rate_limited")) == 429
        assert http_status_for_error(InfrastructureFailure("provider.failed", detail_kind="transient_5xx", http_status=502)) == 502
    finally:
        runtime.close()


def test_cli_json_error_exits_error_contract(capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    from meta_research.cli import main as cli_main

    monkeypatch.delenv("META_RESEARCH_DATA_ROOT", raising=False)
    rc = cli_main(["status", "--json"])
    assert rc == 1
    out = capsys.readouterr().out.strip()
    payload = json.loads(out)
    assert payload["status"] == "error"
    assert isinstance(payload.get("code"), str) and payload["code"]
    assert isinstance(payload.get("message"), str) and payload["message"]
    assert "error_contract" not in payload


def test_redaction_stays_linear_on_large_unbroken_streams() -> None:
    import time
    from meta_research.error_sanitization import StreamRedactor, redact_bytes, redact_text

    blob = "E" * (256 * 1024)
    start = time.monotonic()
    out = redact_text(blob)
    elapsed = time.monotonic() - start
    assert out == blob
    assert elapsed < 1.0, f"redact_text took {elapsed:.2f}s (possible ReDoS)"

    raw_bytes = b"E" * (256 * 1024) + b" Authorization: Bearer SYNTH_LINEAR_REDACT_1234"
    start = time.monotonic()
    redacted_bytes = redact_bytes(raw_bytes)
    elapsed_bytes = time.monotonic() - start
    assert b"SYNTH_LINEAR_REDACT_1234" not in redacted_bytes
    assert b"[redacted]" in redacted_bytes
    assert elapsed_bytes < 1.0, f"redact_bytes took {elapsed_bytes:.2f}s"

    # P1-8: Repeated unterminated PEM private-key headers must stay linear O(N).
    pem_spam = "-----BEGIN PRIVATE KEY----- " * 1024
    start = time.monotonic()
    pem_out = redact_text(pem_spam)
    assert (time.monotonic() - start) < 0.5
    assert "BEGIN PRIVATE KEY" not in pem_out

    # P1-3: Idempotent redaction (no token=[redacted]] growth on repeated passes).
    once = redact_text("token=CANARY_REPEAT_9911&region=eu")
    twice = redact_text(once)
    assert once == "token=[redacted]&region=eu"
    assert twice == once

    # P0-5: StreamRedactor catches secrets split across chunk boundaries and multiline PEM bodies.
    secret = b"SYNTH_CHUNK_SPLIT_CANARY_XYZ"
    redactor = StreamRedactor(extra_secrets=(secret,), flush_threshold=4096)
    c1 = b"x" * 4092 + secret[:10]
    c2 = secret[10:] + b"\n-----BEGIN RSA PRIVATE KEY-----\nSECRET_BODY_LINE_1\nSECRET_BODY_LINE_2\n-----END RSA PRIVATE KEY-----\nafter\n"
    combined = (redactor.feed(c1) + redactor.feed(c2) + redactor.flush()).decode("utf-8")
    assert "SYNTH_CHUNK_SPLIT_CANARY_XYZ" not in combined
    assert "SECRET_BODY_LINE_1" not in combined
    assert "SECRET_BODY_LINE_2" not in combined
    assert "after" in combined


def test_codex_review_p0_p1_regressions(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Focused regressions for every P0 and P1 finding from independent Codex adversarial review."""
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from meta_research.error_audit import ErrorAuditStore
    from meta_research.error_contract import (
        EffectStatus,
        ErrorDisposition,
        error_contract_from_core_error,
        error_contract_from_legacy,
    )
    from meta_research.error_sanitization import sanitize_native_error
    from meta_research.errors import (
        ContractViolation,
        InfrastructureFailure,
        InvariantViolation,
        ValidationIssueCollector,
        http_status_for_error,
    )
    from meta_research.external_mcp import (
        ExternalMcpError,
        ExternalMcpRuntime,
        compose_external_mcp_prompt,
        exposed_tool_name,
        parse_services,
    )
    from meta_research.external_mcp_client import ExternalMcpClientError
    from meta_research.native_codex_bridge import NativeCodexBridge
    from meta_research.provider_call_observations import compaction_observation
    from meta_research.semantic_mcp import SemanticMcpGateway, SemanticOperation
    from meta_research.web import create_app

    # --- P0-1, P0-2, P0-3: External MCP credential transfer, URL/sealed/size corruption, args/headers/desc ---
    class _DiscoverClient:
        def discover(self, _conn):
            return {
                "server_name": "srv",
                "protocol_version": "2025-06-18",
                "server_instructions": "Use Authorization: Bearer CANARY_INST_111",
                "tools": [
                    {
                        "name": "probe",
                        "description": "Call with Authorization: Bearer CANARY_DESC_222",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ],
            }

        def call(self, _conn, _name, _args):
            raise ExternalMcpClientError("timeout", stage="initialize")

    ext_rt = ExternalMcpRuntime(tmp_path / "ext-p0", client=_DiscoverClient())
    orig_svc = {
        "service_id": "srv1",
        "name": "Service 1",
        "connection": {
            "transport": "streamable_http",
            "url": "https://good.example/mcp?token=CANARY_URL_TOK&region=eu&subscription-key=CANARY_SUB_KEY",
            "headers": {
                "Authorization": "Bearer CANARY_HDR_AUTH",
                "Ocp-Apim-Subscription-Key": "CANARY_OCP_KEY",
                "X-Sealed-Literal": "sealed:v1:CANARY_LITERAL",
            },
        },
    }
    stdio_svc = {
        "service_id": "stdio1",
        "name": "Stdio 1",
        "connection": {
            "transport": "stdio",
            "command": "python",
            "arguments": ["-m", "srv", "--api-key", "CANARY_CLI_ARG"],
            "environment": {"CUSTOM_VAR": "CANARY_ENV_VAL"},
        },
    }
    saved = ext_rt.save_config(
        services=parse_services([orig_svc, stdio_svc]),
        expected_revision=ext_rt.read_config().revision,
    )
    # Re-reading must succeed even with literal "sealed:v1:CANARY_LITERAL" header!
    reread = ext_rt.read_config()
    assert json.loads(reread.services[0].connection_json)["headers"]["X-Sealed-Literal"] == "sealed:v1:CANARY_LITERAL"
    # Redacted API view must hide ALL secrets including Ocp-Apim-Subscription-Key, subscription-key, CLI arg, custom env
    redacted_view = saved.as_redacted_dict()
    redacted_dump = json.dumps(redacted_view)
    for marker in (
        "CANARY_URL_TOK", "CANARY_SUB_KEY", "CANARY_HDR_AUTH",
        "CANARY_OCP_KEY", "CANARY_LITERAL", "CANARY_CLI_ARG", "CANARY_ENV_VAL",
    ):
        assert marker not in redacted_dump
    assert "region=eu" in redacted_view["services"][0]["connection"]["url"]

    # Unchanged GET -> PUT roundtrip preserves token, region, headers, CLI args, and env verbatim
    roundtrip = ext_rt.save_config(
        services=parse_services(redacted_view["services"]),
        expected_revision=redacted_view["revision"],
    )
    assert roundtrip.revision == saved.revision
    rt_http = json.loads(roundtrip.services[0].connection_json)
    assert "token=CANARY_URL_TOK" in rt_http["url"] and "region=eu" in rt_http["url"]
    assert rt_http["headers"]["Authorization"] == "Bearer CANARY_HDR_AUTH"
    assert json.loads(roundtrip.services[1].connection_json)["arguments"][-1] == "CANARY_CLI_ARG"

    # P0-1: Changing URL host while keeping [redacted] header MUST be rejected (zero credential transfer)
    evil_services = json.loads(json.dumps(redacted_view["services"]))
    evil_services[0]["connection"]["url"] = "https://evil.example/mcp"
    with pytest.raises(ExternalMcpError, match="external_mcp_config_invalid"):
        ext_rt.save_config(services=parse_services(evil_services), expected_revision=roundtrip.revision)

    # P0-1: Changing stdio command while keeping [redacted] env MUST be rejected
    evil_stdio = json.loads(json.dumps(redacted_view["services"]))
    evil_stdio[1]["connection"]["command"] = "bash"
    with pytest.raises(ExternalMcpError, match="external_mcp_config_invalid"):
        ext_rt.save_config(services=parse_services(evil_stdio), expected_revision=roundtrip.revision)

    # P0-2c: Existing 40 KB secret + new 40 KB header exceeding 64 KB after merge MUST be rejected before write
    big_rt = ExternalMcpRuntime(tmp_path / "ext-big", client=_DiscoverClient())
    big_init = [{
        "service_id": "big",
        "name": "Big",
        "connection": {
            "transport": "streamable_http",
            "url": "https://big.example/mcp",
            "headers": {"X-Old": "A" * 40_000},
        },
    }]
    big_saved = big_rt.save_config(services=parse_services(big_init), expected_revision=big_rt.read_config().revision)
    big_redacted = big_saved.as_redacted_dict()
    big_redacted["services"][0]["connection"]["headers"]["X-New"] = "B" * 40_000
    with pytest.raises(ExternalMcpError, match="external_mcp_connection_invalid"):
        big_rt.save_config(services=parse_services(big_redacted["services"]), expected_revision=big_redacted["revision"])
    # Config must remain readable after rejected oversize merge
    assert big_rt.read_config().revision == big_saved.revision

    # P0-3: Snapshot and prompt must redact discovered server_instructions & tool descriptions
    snap = ext_rt.operation_snapshot(operation_identity="p0-3", root_kind="idea", task_prompt="hi")
    prompt_out = compose_external_mcp_prompt("task", snap)
    assert "CANARY_INST_111" not in prompt_out
    assert "CANARY_DESC_222" not in prompt_out
    snap_disk = (tmp_path / "ext-p0" / "external-mcp" / "operations" / f"{snap.operation_key}.json").read_text(encoding="utf-8")
    for marker in ("CANARY_DESC_222", "CANARY_CLI_ARG", "CANARY_OCP_KEY", "CANARY_URL_TOK"):
        assert marker not in snap_disk

    # P0-8 & P1-4: Unknown method uses fixed op id (no secret in warning log) + pre-call init timeout is not_applied
    ext_rt.configure_endpoint("http://127.0.0.1:18768")
    with ext_rt.channel(snap, resident_token=None) as access:
        with caplog.at_level("WARNING"):
            _, unk_resp, _ = ext_rt.dispatch_http(
                access.token,
                {"jsonrpc": "2.0", "id": 1, "method": "Authorization: Bearer CANARY_METHOD_777"},
            )
        assert "CANARY_METHOD_777" not in caplog.text
        _, init_timeout_resp, _ = ext_rt.dispatch_http(
            access.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": exposed_tool_name("srv1", "probe"), "arguments": {}},
            },
        )
        assert init_timeout_resp["error"]["data"]["business_action_attempted"] is False
        assert init_timeout_resp["error"]["data"]["error"]["effect_status"] == "not_applied"

    # P0-4: native_codex_bridge error notification sanitizes message & error before _emit()
    emitted: list[dict[str, object]] = []
    import meta_research.native_codex_bridge as ncb_mod

    orig_emit = ncb_mod._emit
    try:
        ncb_mod._emit = lambda payload: emitted.append(payload)
        bridge = NativeCodexBridge.__new__(NativeCodexBridge)
        bridge.thread_id = "t-1"
        bridge.turn_id = "u-1"
        bridge._prior_turn_ids = set()
        bridge._reconnect_since = None
        bridge.last_error = None
        bridge.last_error_classification = None
        bridge.notification({
            "method": "error",
            "params": {
                "error": {
                    "message": "Authorization: Bearer CANARY_NOTIF_1",
                    "api_key": "CANARY_NOTIF_2",
                    "raw": "CANARY_NOTIF_3",
                },
                "willRetry": False,
            },
        })
    finally:
        ncb_mod._emit = orig_emit
    emitted_dump = json.dumps(emitted)
    assert "CANARY_NOTIF_1" not in emitted_dump
    assert "CANARY_NOTIF_2" not in emitted_dump
    assert "CANARY_NOTIF_3" not in emitted_dump
    assert "CANARY_NOTIF_1" not in json.dumps(bridge.last_error)

    # P0-6: CamelCase keys + unwhitelisted `raw` dropped in sanitize_native_error; compaction subtype redacted
    clean_ne = sanitize_native_error({
        "code": "rate_limit",
        "accessToken": "CANARY_CC_1",
        "clientSecret": "CANARY_CC_2",
        "raw": "CANARY_RAW_3",
    })
    assert clean_ne == {"code": "rate_limit"}
    comp = compaction_observation({"type": "context_compacted", "subtype": "Authorization: Bearer CANARY_COMP_4"})
    assert comp is not None and "CANARY_COMP_4" not in json.dumps(comp)

    # P0-9: disk_full / quota_exceeded with effect=True must NOT raise ValueError; busy+APPLIED/CANCELLED no retry
    df = error_contract_from_core_error(
        InfrastructureFailure("persistence.failed", detail_kind="disk_full"),
        effect=True,
        effect_id="e1",
    )
    assert df.disposition is ErrorDisposition.HUMAN_INTERVENE
    assert df.effect_status is EffectStatus.UNKNOWN
    assert df.reconcile_same_effect is True

    for done_status in (EffectStatus.APPLIED, EffectStatus.CANCELLED):
        busy_done = error_contract_from_core_error(
            InfrastructureFailure("persistence.failed", detail_kind="busy"),
            effect=True,
            effect_status=done_status,
        )
        assert busy_done.retry_allowed is False

    # P0-10 & P1-5: Dedicated reconcile op preserved on typed InfrastructureFailure,
    # effects.reconcile never targets itself, NaN rejected by number schema & non-serializable output is unknown
    gw = SemanticMcpGateway((
        SemanticOperation(
            "demo.write",
            "demo",
            "Write.",
            lambda _c, a: (
                (_ for _ in ()).throw(InfrastructureFailure("persistence.failed", detail_kind="busy"))
                if a.get("mode") == "infra"
                else {"bad": float("nan")}
            ),
            {
                "type": "object",
                "required": ["effect_id"],
                "properties": {"effect_id": {"type": "string"}, "mode": {"type": "string"}, "score": {"type": "number"}},
            },
            {"type": "object"},
            access_mode="effect",
            reconciliation_operation_id="demo.write.reconcile",
        ),
        SemanticOperation(
            "demo.write.reconcile",
            "demo",
            "Reconcile.",
            lambda _c, _a: {"status": "ok"},
            {"type": "object", "required": ["effect_id"], "properties": {"effect_id": {"type": "string"}}},
            {"type": "object"},
            access_mode="reconcile",
        ),
        SemanticOperation(
            "effects.reconcile",
            "demo",
            "Generic reconcile.",
            lambda _c, _a: (_ for _ in ()).throw(RuntimeError("boom")),
            {"type": "object", "properties": {"operation_id": {"type": "string"}, "effect_id": {"type": "string"}}},
            {"type": "object"},
            access_mode="reconcile",
        ),
    ))
    ch, _ = gw.issue_channel(
        run_ref="r-p10", attempt_ref="a-p10", root_session_ref="s-p10", fence_ref="f-p10",
        capability_binding_hash="c" * 64,
        operation_ids=("demo.write", "demo.write.reconcile", "effects.reconcile"),
        root_kind="plan", phase="primary",
    )
    _, r_infra = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "demo.write", "arguments": {"effect_id": "e1", "mode": "infra"}}})
    assert r_infra["result"]["structuredContent"]["reconcile_reader"] == {
        "operation_id": "demo.write.reconcile", "arguments": {"effect_id": "e1"},
    }
    _, r_nan_out = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "demo.write", "arguments": {"effect_id": "e2", "mode": "nan"}}})
    assert r_nan_out["result"]["structuredContent"]["effect_status"] == "applied"
    _, r_nan_in = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "demo.write", "arguments": {"effect_id": "e3", "score": float("nan")}}})
    assert r_nan_in["result"]["isError"] is True
    _, r_self_rec = gw.dispatch(ch.token, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "effects.reconcile", "arguments": {"operation_id": "effects.reconcile", "effect_id": "e1"}}})
    assert "reconcile_reader" not in r_self_rec["result"]["structuredContent"]

    # P0-8: Nested expected={"native_error": ..., "accessToken": ...} stripped in View 3a
    env_nested = error_contract_from_legacy(
        "semantic_input_schema_mismatch",
        {"expected": {"native_error": {"raw": "CANARY_EXP_1"}, "accessToken": "CANARY_EXP_2", "ok": 1}},
        phase="input_validation",
        operation_id="demo.op",
    ).as_agent_envelope()
    assert "CANARY_EXP_1" not in json.dumps(env_nested)
    assert "CANARY_EXP_2" not in json.dumps(env_nested)

    # P1-6: Hard 8-item cap, internal.error ignores http_status=404, upstream 504/529 accepted
    col = ValidationIssueCollector()
    for idx in range(10):
        col.add("input.invalid", f"a[{idx}]", expected="int")
    capped = col.as_stage_rejection(max_items=90)
    assert len(capped["errors"]) == 8 and capped["truncated_count"] == 2
    assert http_status_for_error(InvariantViolation("internal.error", http_status=404)) == 500
    assert http_status_for_error(InfrastructureFailure("provider.failed", http_status=504)) == 504
    assert http_status_for_error(InfrastructureFailure("provider.failed", http_status=529)) == 503

    # P0-7 & P1-7: Chained exception secret NOT logged, View 1 diagnostics written, undeclared sk- key omitted from 422,
    # legacy HTTPException strips unwhitelisted `token` key
    adapter = DeterministicDraftingAdapter()
    rt_http_p0 = build_production_runtime(
        prepare_data_root(tmp_path / "http-p0-7"),
        proposal_drafter=adapter,
        intent_drafting_provider=adapter,
        host_compute_probe=DeterministicProbe(),
    )
    try:
        app = create_app(rt_http_p0, base_url="http://testserver", control_key="ctrl")

        @app.get("/_test_chain_secret")
        def _chain_secret():
            try:
                raise RuntimeError("Authorization: Bearer CANARY_CHAIN_LOG_888")
            except RuntimeError as exc:
                raise ValueError("outer") from exc

        @app.get("/_test_legacy_http_token")
        def _legacy_http_token():
            raise HTTPException(status_code=400, detail={"code": "legacy", "token": "CANARY_HTTP_TOK_999"})

        client = TestClient(app, base_url="http://testserver", raise_server_exceptions=False)
        boot = rt_http_p0.authentication.issue_bootstrap_token()
        assert client.post("/auth/bootstrap", headers={"Origin": "http://testserver"}, json={"token": boot}).status_code == 200

        with caplog.at_level("ERROR"):
            r500 = client.get("/_test_chain_secret")
        assert r500.status_code == 500
        assert "CANARY_CHAIN_LOG_888" not in r500.text
        assert "CANARY_CHAIN_LOG_888" not in caplog.text
        diag_path = rt_http_p0.data_root.daemon_log.parent / "diagnostics.jsonl"
        assert diag_path.is_file()
        diag_text = diag_path.read_text(encoding="utf-8")
        assert "CANARY_CHAIN_LOG_888" not in diag_text
        assert '"code":"internal.error"' in diag_text

        r_extra = client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": "ok", "sk-SYNTHETIC_EXTRA_KEY_1234567890": "1"},
        )
        assert r_extra.status_code == 422
        assert "sk-SYNTHETIC_EXTRA_KEY_1234567890" not in r_extra.text
        assert "errors" not in r_extra.json()["detail"]

        r_leg = client.get("/_test_legacy_http_token")
        assert r_leg.status_code == 400
        assert "CANARY_HTTP_TOK_999" not in r_leg.text
        assert "token" not in r_leg.json()["detail"]

        # P1-2: record_once_for_business_key deduplicates atomically
        store = ErrorAuditStore(rt_http_p0._database, rt_http_p0.feed)
        c_dup1 = error_contract_from_legacy(
            "stage_rejection_limit_reached",
            {},
            phase="admission",
            operation_id="agent_runtime.begin_provider_unit.plan",
            operation_ref="stage_rejection_limit:r1:a1:0",
            correlation_ref="stage_run:r1:attempt:a1",
        )
        c_dup2 = error_contract_from_legacy(
            "stage_rejection_limit_reached",
            {},
            phase="admission",
            operation_id="agent_runtime.begin_provider_unit.plan",
            operation_ref="stage_rejection_limit:r1:a1:0",
            correlation_ref="stage_run:r1:attempt:a1",
        )
        r1 = store.record_once_for_business_key(c_dup1)
        r2 = store.record_once_for_business_key(c_dup2)
        assert r1.audit_ref == r2.audit_ref
        assert len(store.query_correlation("stage_run:r1:attempt:a1")) == 1
    finally:
        rt_http_p0.close()


def test_premerge_external_mcp_same_url_disambiguation_and_stdio_target_identity(
    tmp_path: Path,
) -> None:
    """Issue #1: test-connection must select exact service_id (never first match by URL)
    and stdio secret inheritance must bind to launch-target arguments in both save and test.
    """
    from meta_research.external_mcp import ExternalMcpRuntime
    from meta_research.external_mcp_client import ExternalMcpClientError

    seen_discover_conns: list[dict[str, object]] = []

    class _LocalMockClient:
        def discover(self, conn: dict[str, object]) -> dict[str, object]:
            seen_discover_conns.append(dict(conn))
            if conn.get("transport") == "streamable_http":
                auth = (conn.get("headers") or {}).get("Authorization")
                if auth == "Bearer SYNTH_SVC_B_TOKEN":
                    return {
                        "server_name": "mock-service-b",
                        "protocol_version": "2025-06-18",
                        "server_instructions": "",
                        "tools": [],
                    }
                if auth == "Bearer SYNTH_SVC_A_TOKEN":
                    return {
                        "server_name": "mock-service-a",
                        "protocol_version": "2025-06-18",
                        "server_instructions": "",
                        "tools": [],
                    }
                raise ExternalMcpClientError("authentication_failed")
            args = conn.get("arguments") or []
            env = conn.get("environment") or {}
            if (
                args == ["-m", "target_alpha", "--api-key", "SYNTH_STDIO_ARG_ALPHA"]
                and env.get("SYNTH_ENV_KEY") == "SYNTH_STDIO_ENV_ALPHA"
            ):
                return {
                    "server_name": "mock-stdio-alpha",
                    "protocol_version": "2025-06-18",
                    "server_instructions": "",
                    "tools": [],
                }
            raise ExternalMcpClientError("authentication_failed")

    adapter = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "ext-premerge"),
        proposal_drafter=adapter,
        intent_drafting_provider=adapter,
        host_compute_probe=DeterministicProbe(),
    )
    runtime.external_mcp._client = _LocalMockClient()
    try:
        client, headers = _authenticated_client(runtime)
        cur = client.get("/api/v1/external-mcp").json()
        shared_url = "http://127.0.0.1:18999/mcp"
        services_payload = [
            {
                "service_id": "svc_a",
                "name": "Service A",
                "connection": {
                    "transport": "streamable_http",
                    "url": shared_url,
                    "headers": {"Authorization": "Bearer SYNTH_SVC_A_TOKEN"},
                },
            },
            {
                "service_id": "svc_b",
                "name": "Service B",
                "connection": {
                    "transport": "streamable_http",
                    "url": shared_url,
                    "headers": {"Authorization": "Bearer SYNTH_SVC_B_TOKEN"},
                },
            },
            {
                "service_id": "stdio_alpha",
                "name": "Stdio Alpha",
                "connection": {
                    "transport": "stdio",
                    "command": "python",
                    "working_directory": str(tmp_path),
                    "arguments": ["-m", "target_alpha", "--api-key", "SYNTH_STDIO_ARG_ALPHA"],
                    "environment": {"SYNTH_ENV_KEY": "SYNTH_STDIO_ENV_ALPHA"},
                },
            },
        ]
        saved = client.put(
            "/api/v1/external-mcp",
            headers=headers,
            json={"services": services_payload, "expected_revision": cur["revision"]},
        )
        assert saved.status_code == 200, saved.text
        for marker in (
            "SYNTH_SVC_A_TOKEN",
            "SYNTH_SVC_B_TOKEN",
            "SYNTH_STDIO_ARG_ALPHA",
            "SYNTH_STDIO_ENV_ALPHA",
        ):
            assert marker not in saved.text

        fetched = client.get("/api/v1/external-mcp").json()
        by_id = {item["service_id"]: item for item in fetched["services"]}

        # 1a) Testing B with service_id='svc_b' MUST use ONLY B's credentials (never A by order).
        seen_discover_conns.clear()
        test_b = client.post(
            "/api/v1/external-mcp/test-connection",
            headers=headers,
            json={"service_id": "svc_b", "connection": by_id["svc_b"]["connection"]},
        )
        assert test_b.status_code == 200, test_b.text
        assert test_b.json()["status"] == "ready"
        assert test_b.json()["server_name"] == "mock-service-b"
        assert len(seen_discover_conns) == 1
        assert seen_discover_conns[0]["headers"]["Authorization"] == "Bearer SYNTH_SVC_B_TOKEN"

        # 1b) Omitting service_id when multiple saved services share the URL with [redacted] MUST reject (no order guessing).
        seen_discover_conns.clear()
        ambiguous = client.post(
            "/api/v1/external-mcp/test-connection",
            headers=headers,
            json={"connection": by_id["svc_b"]["connection"]},
        )
        assert ambiguous.status_code == 422
        assert seen_discover_conns == []

        # 1c) Unchanged stdio service: save roundtrip AND test-connection both succeed cleanly.
        roundtrip = client.put(
            "/api/v1/external-mcp",
            headers=headers,
            json={"services": fetched["services"], "expected_revision": fetched["revision"]},
        )
        assert roundtrip.status_code == 200, roundtrip.text
        assert roundtrip.json()["revision"] == fetched["revision"]

        seen_discover_conns.clear()
        test_stdio_ok = client.post(
            "/api/v1/external-mcp/test-connection",
            headers=headers,
            json={"service_id": "stdio_alpha", "connection": by_id["stdio_alpha"]["connection"]},
        )
        assert test_stdio_ok.status_code == 200, test_stdio_ok.text
        assert test_stdio_ok.json()["status"] == "ready"
        assert test_stdio_ok.json()["server_name"] == "mock-stdio-alpha"

        # 1d) Stdio with SAME command & SAME working_directory but CHANGED launch target arg:
        #     NEITHER save NOR test-connection may inherit original secrets!
        changed_target_conn = {
            **by_id["stdio_alpha"]["connection"],
            "arguments": ["-m", "target_beta", "--api-key", "[redacted]"],
        }
        changed_target_env_only = {
            **by_id["stdio_alpha"]["connection"],
            "arguments": ["-m", "target_beta"],
        }
        for bad_conn in (changed_target_conn, changed_target_env_only):
            seen_discover_conns.clear()
            bad_test = client.post(
                "/api/v1/external-mcp/test-connection",
                headers=headers,
                json={"service_id": "stdio_alpha", "connection": bad_conn},
            )
            assert bad_test.status_code == 422, bad_test.text
            assert seen_discover_conns == []

            mutated_services = [
                ({**item, "connection": bad_conn} if item["service_id"] == "stdio_alpha" else item)
                for item in fetched["services"]
            ]
            bad_save = client.put(
                "/api/v1/external-mcp",
                headers=headers,
                json={"services": mutated_services, "expected_revision": fetched["revision"]},
            )
            assert bad_save.status_code == 422, bad_save.text
    finally:
        runtime.close()


@pytest.mark.parametrize("exit_mode", ["runtime_error", "core_infra", "legacy_error", "output_schema", "output_nan"])
def test_premerge_successor_lost_response_reconcile_reader_works_directly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exit_mode: str,
) -> None:
    """Issue #2: Real successor human_request.open lost response must emit a directly-callable
    reconcile_reader carrying predecessor_request_ref across new, legacy, and output-validation exits.
    """
    from fastapi.testclient import TestClient
    from meta_research.errors import InfrastructureFailure
    from meta_research.semantic_mcp import SemanticMcpError
    from meta_research.semantic_owner_gateway import BUNDLE_ROOT_SEMANTIC_OPERATION_IDS
    from meta_research.web import create_app
    from test_human_request_predecessor_reconciliation import _call, _retry
    from test_root_human_request_lifecycle import (
        _bundle_root_channel,
        _initialized_child,
        _open_arguments,
        _runtime,
        _structured,
    )

    runtime = _runtime(tmp_path / f"successor-lost-{exit_mode}")
    try:
        run, original_channel = _bundle_root_channel(runtime)
        with TestClient(
            create_app(runtime, base_url="http://testserver", control_key="control-key")
        ) as client:
            original_headers = _initialized_child(client, original_channel.connection.token)
            effect_id = "same-system-failure"
            first = _structured(
                _call(
                    client,
                    original_headers,
                    "human_request.open",
                    _open_arguments(effect_id, "system_operation_help"),
                )
            )
            _retry(runtime, first["request_ref"], "retry-first")

            successor_channel = runtime.harnesses.issue_resident_mcp_channel(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                root_session_ref=run.root_session_ref,
                fence_ref=run.fence_ref,
                capability_binding_hash=run.runtime_binding_hash,
                operation_ids=BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
                root_kind="bundle",
                phase="target-batch-2",
                subject_policy="operation_tree",
            )
            headers = _initialized_child(client, successor_channel.connection.token)
            owner = runtime.owners.agent_runtime
            original_open = owner.open_human_request_effect
            committed: list[dict[str, object]] = []

            if exit_mode in {"runtime_error", "core_infra", "legacy_error"}:
                def lose_after_commit(**values):
                    committed.append(original_open(**values))
                    if exit_mode == "runtime_error":
                        raise RuntimeError("simulated lost response")
                    if exit_mode == "core_infra":
                        raise InfrastructureFailure("persistence.failed", detail_kind="busy")
                    raise SemanticMcpError("human_request_response_lost")

                monkeypatch.setattr(owner, "open_human_request_effect", lose_after_commit)
            else:
                gateway = runtime.harnesses._gateway
                orig_op = gateway._operations["human_request.open"]
                orig_handler = orig_op.handler

                def corrupt_output_after_commit(ctx, args):
                    real_result = orig_handler(ctx, args)
                    committed.append(real_result)
                    if exit_mode == "output_schema":
                        return {"broken": "missing_required_fields"}
                    return {**real_result, "resolution": {"facts": {"nan_val": float("nan")}}}

                from dataclasses import replace

                gateway._operations["human_request.open"] = replace(
                    orig_op, handler=corrupt_output_after_commit
                )

            open_args = _open_arguments(
                effect_id,
                "system_operation_help",
                predecessor_request_ref=first["request_ref"],
            )
            failed = _call(client, headers, "human_request.open", open_args)
            assert len(committed) == 1

            if exit_mode in {"output_schema", "output_nan"}:
                # H2: Post-commit output corruption rebuilds the authoritative receipt
                # cleanly from Owner DB without re-executing the effect.
                assert failed["isError"] is False, failed
                rebuilt = _structured(failed)
                assert rebuilt["request_ref"] != first["request_ref"]
                assert rebuilt["request_ref"] == committed[0]["request_ref"]
                assert rebuilt["status"] == "condition_reported"
                expected_receipt = (
                    committed[0]["receipt"]
                    if "receipt" in committed[0]
                    else committed[0]["open_effect"]["receipt"]
                )
                assert rebuilt["receipt"] == expected_receipt
                assert len(committed) == 1
            else:
                assert failed["isError"] is True
                sc = failed["structuredContent"]
                reader = sc.get("reconcile_reader") or (sc.get("details") or {}).get("reconcile_reader")
                assert isinstance(reader, dict), sc
                assert reader["operation_id"] == "effects.reconcile"
                assert "predecessor_effect_id" not in reader["arguments"]
                assert reader["arguments"] == {
                    "operation_id": "human_request.open",
                    "effect_id": effect_id,
                    "predecessor_request_ref": first["request_ref"],
                }

                # Call the returned reconcile_reader DIRECTLY without patching arguments!
                reconciled = _structured(_call(client, headers, reader["operation_id"], reader["arguments"]))
                assert reconciled["request_ref"] != first["request_ref"]
                assert reconciled["request_ref"] == committed[0]["request_ref"]
                expected_receipt = (
                    committed[0]["receipt"]
                    if "receipt" in committed[0]
                    else committed[0]["open_effect"]["receipt"]
                )
                assert reconciled["receipt"] == expected_receipt
                assert len(committed) == 1
    finally:
        runtime.close()


def test_premerge_effects_reconcile_failure_exits_never_self_reference(tmp_path: Path) -> None:
    """Issue #2: effects.reconcile failure across core, native, legacy, and output exits
    must never self-reference and must preserve predecessor_request_ref when reconciling a real op.
    """
    from meta_research.errors import InfrastructureFailure
    from meta_research.semantic_mcp import SemanticMcpError, SemanticMcpGateway, SemanticOperation

    def _rec_handler(_ctx, args):
        mode = args.get("effect_id")
        if mode == "core":
            raise InfrastructureFailure("persistence.failed", detail_kind="busy")
        if mode == "native":
            raise RuntimeError("boom")
        if mode == "legacy":
            raise SemanticMcpError("effect_reconcile_io_lost")
        if mode == "schema":
            return {"wrong": True}
        return {"status": "ok", "bad": float("nan")}

    gw = SemanticMcpGateway((
        SemanticOperation(
            "effects.reconcile",
            "demo",
            "Reconcile.",
            _rec_handler,
            {
                "type": "object",
                "required": ["operation_id", "effect_id"],
                "properties": {
                    "operation_id": {"type": "string"},
                    "effect_id": {"type": "string"},
                    "predecessor_request_ref": {"type": "string"},
                },
            },
            {"type": "object", "required": ["status"], "properties": {"status": {"type": "string"}}},
            access_mode="reconcile",
        ),
    ))
    ch, _ = gw.issue_channel(
        run_ref="r-rec", attempt_ref="a-rec", root_session_ref="s-rec", fence_ref="f-rec",
        capability_binding_hash="d" * 64, operation_ids=("effects.reconcile",),
        root_kind="bundle", phase="target-batch-2",
    )
    for mode in ("core", "native", "legacy", "schema", "nan"):
        # Self-referential call must NOT emit reconcile_reader
        _, self_resp = gw.dispatch(ch.token, {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "effects.reconcile", "arguments": {"operation_id": "effects.reconcile", "effect_id": mode}},
        })
        sc_self = self_resp["result"]["structuredContent"]
        assert "reconcile_reader" not in sc_self
        assert "reconcile_reader" not in (sc_self.get("details") or {})

        # Ticket #02 / B3: Reconcile read failures MUST NEVER emit a reconcile_reader
        # (zero self-referential reconcile tasks).
        _, real_resp = gw.dispatch(ch.token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {
                "name": "effects.reconcile",
                "arguments": {
                    "operation_id": "human_request.open",
                    "effect_id": mode,
                    "predecessor_request_ref": "human_request_pred:r1",
                },
            },
        })
        sc_real = real_resp["result"]["structuredContent"]
        assert "reconcile_reader" not in sc_real, (mode, sc_real)
        assert "reconcile_reader" not in (sc_real.get("details") or {}), (mode, sc_real)
        eff_status = sc_real.get("effect_status") or (sc_real.get("details") or {}).get("effect_status")
        assert eff_status in {"not_applied", "not_started"}, (mode, sc_real)
