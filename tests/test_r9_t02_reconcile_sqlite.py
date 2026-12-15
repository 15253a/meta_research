"""Heavy-track TDD & POSIX fault-injection suite for Meta Research r9 Ticket #02.

Covers:
- AC1 / Q2 / B1: Same-DB RM+RG atomic single-transaction write on assets.intake (material)
  and rollback with zero half-write residue on injected fault.
- AC2 / Q4 / B3: Cross-step frozen target_workspace_note crash recovery (background completes
  without checking retired Attempt Fence; reconcile read strictly read-only), External MCP
  & DeepFetch mcp_tool_call pre-send billable ledger blocking blind resend across restart
  (H2 precision boundary: owner=system + unknown without fake reconcile_reader), and
  FirstQuestionDeepFetch RM/HC handoff across restart with changed runtime binding.
- AC3 / B3: All 15 pre-write validation contradictions emit not_applied (zero not_started+unknown),
  unified effects.reconcile top-level status (not_applied|waiting|accepted|failed),
  3-state effect_not_found separation, same-key different-payload -> idempotency.conflict,
  reconcile read failure never emits self-referential reconcile_reader, and acquisition_effect_key
  cross-attempt stability.
- AC4 / B1: Post-commit output encoding failure (rebuildable vs unrebuildable -> output.invalid
  with effect_status=applied), audit DB full/unwritable -> record_best_effort() degrades to
  /api/v1/health error_audit + rate-limited stderr without overturning committed work or recursing
  (covering gateway, stage rejection limit, and target rejection limit).
- AC5 / B2: Real Linux multi-process SQLITE_BUSY, SQLITE_BUSY_SNAPSHOT (517), SQLITE_CORRUPT (11),
  SQLITE_FULL (13), IntegrityError UNIQUE (2067) vs FK (787)/CHECK (275), same-thread nested
  write fail-fast guard, normal contention miss non-quota control flow, RG/target OperationalError
  never faking *_stale, native_session_cleanup and web.py timeline-summaries native SQLite fidelity.
"""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from meta_research.asset_intake_sources import _selector_parts
from meta_research.asset_lifecycle_operations import asset_lifecycle_operations
from test_root_workspace import _make
from meta_research.database import Database
from meta_research.error_audit import (
    ErrorAuditStore,
    audit_health_status,
    reset_audit_health_status,
)
from meta_research.error_contract import (
    EffectStatus,
    ErrorDisposition,
    RecoveryOwner,
    error_contract_from_exception,
    error_contract_from_legacy,
)
from meta_research.errors import (
    DomainRejected,
    InfrastructureFailure,
    InvariantViolation,
    ProtocolViolation,
)
from meta_research.external_mcp import (
    ExternalMcpClientError,
    ExternalMcpError,
    ExternalMcpRuntime,
    ExternalMcpServiceConfig,
    exposed_tool_name,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.native_session_cleanup import (
    NativeSessionCleanup,
    rotate_codex_logs_db,
)
from meta_research.owners.human_guidance import FrozenGuidanceBinding, _effect_key
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.search_sources import SearchSourceRegistry
from meta_research.semantic_mcp import (
    SemanticCallContext,
    SemanticMcpError,
    SemanticMcpGateway,
    SemanticOperation,
)
from meta_research.semantic_owner_gateway import _root_human_request_command
from meta_research.web import create_app


# ---------------------------------------------------------------------------
# AC3: All 15 pre-write validation contradictions must emit effect_status=not_applied
# ---------------------------------------------------------------------------


def test_all_15_prewrite_validation_sites_return_not_applied_never_unknown(tmp_path: Path) -> None:
    """Every one of the 15 pre-write rejection sites must report not_applied (never unknown)."""
    # Sites 1-5: asset_intake_sources._selector_parts (5 sites)
    invalid_selectors: list[Any] = [
        "not-a-dict",  # site 1 (L24)
        {"kind": "workspace", "workspace_ref": "ws-1", "path": "../escape.txt"},  # site 2 (L32)
        {"kind": "ftp", "workspace_ref": "ws-1", "path": "a.txt"},  # site 3 (L38)
        {"kind": "workspace", "workspace_ref": "ws-1", "path": "a.txt", "extra": 1},  # site 4 (L45)
        {"kind": "workspace", "workspace_ref": "", "path": "a.txt"},  # site 5 (L52)
    ]
    for idx, sel in enumerate(invalid_selectors, start=1):
        with pytest.raises(OwnerConflict) as exc_info:
            _selector_parts(sel)
        details = exc_info.value.details or {}
        assert details.get("call_execution") == "not_started", f"selector site {idx}"
        assert details.get("effect_status") == "not_applied", f"selector site {idx}: {details}"
        contract = error_contract_from_legacy(
            exc_info.value.code,
            details,
            phase="source_selection",
            operation_id="research_memory.assets.intake",
            effect=True,
        )
        env = contract.as_agent_envelope()
        assert env["effect_status"] == "not_applied", f"selector site {idx}: {env}"
        assert "reconcile_reader" not in env

    # Site 6: asset_lifecycle_operations.py (L280)
    class _DummyAR:
        def verify_root_agent_runtime_scope(self, **_kw):
            return {"quest_ref": "quest_1"}

    ops = {
        op.semantic_operation_id: op
        for op in asset_lifecycle_operations(object(), object(), _DummyAR())
    }
    ctx = SemanticCallContext(
        run_ref="run-1",
        attempt_ref="att-1",
        root_session_ref="sess-1",
        fence_ref="fence-1",
        capability_binding_hash="a" * 64,
        root_kind="plan",
        phase="primary",
        operation_id="research_memory.assets.intake",
    )
    with pytest.raises(SemanticMcpError) as exc_info:
        ops["research_memory.assets.intake"].handler(
            ctx,
            {
                "effect_id": "eff-ambig",
                "intake": {
                    "source_kind": "text",
                    "custody_mode": "managed",
                    "display_name": "ambiguous",
                    "text": "hello",
                    "source": {"kind": "workspace", "workspace_ref": "w1", "path": "a.txt"},
                },
            },
        )
    d6 = exc_info.value.details or {}
    assert d6.get("call_execution") == "not_started"
    assert d6.get("effect_status") == "not_applied", d6

    # Sites 7-13: semantic_owner_gateway._root_human_request_command (7 sites)
    base_target_cond = {
        "schema_ref": "meta-research/root-agent-human-request-target/v1",
        "condition": {
            "target_ref": "target_1",
            "capability_category": "shell",
            "summary": "Need authorization",
        },
    }
    invalid_hr_args: list[dict[str, Any]] = [
        # site 7
        {
            "effect_id": "e1",
            "request_kind": "research_time_extension",
            "obligation": "need more time",
            "condition": {"schema_ref": "meta-research/other/v1"},
            "acceptance_conditions": ["approve"],
        },
        # site 8
        {
            "effect_id": "e2",
            "request_kind": "capability_authorization",
            "obligation": "need auth",
            "condition": {"schema_ref": "meta-research/root-agent-human-request-generic/v1"},
            "acceptance_conditions": ["approve"],
        },
        # site 9
        {
            "effect_id": "e3",
            "request_kind": "external_material_api_access",
            "obligation": "need api",
            "condition": {"schema_ref": "meta-research/root-agent-human-request-generic/v1"},
            "required_authorization": {"kind": "x"},
            "acceptance_conditions": ["approve"],
        },
        # site 10
        {
            "effect_id": "e4",
            "request_kind": "external_material_api_access",
            "obligation": "need target",
            "condition": base_target_cond,
            "acceptance_conditions": ["approve"],
        },
        # site 11
        {
            "effect_id": "e5",
            "request_kind": "capability_authorization",
            "obligation": "need generic auth",
            "condition": {"schema_ref": "meta-research/root-agent-human-request-generic/v1"},
            "required_authorization": {"bad": True},
            "acceptance_conditions": ["approve"],
        },
        # site 12
        {
            "effect_id": "e6",
            "request_kind": "external_material_api_access",
            "obligation": "   ",
            "condition": {"schema_ref": "meta-research/root-agent-human-request-generic/v1"},
            "acceptance_conditions": ["approve"],
        },
        # site 13
        {
            "effect_id": "e7",
            "request_kind": "external_material_api_access",
            "obligation": "valid obligation",
            "condition": {"schema_ref": "meta-research/root-agent-human-request-generic/v1"},
            "acceptance_conditions": ["approve", " approve "],
        },
    ]
    for idx, args in enumerate(invalid_hr_args, start=7):
        with pytest.raises(SemanticMcpError) as exc_info:
            _root_human_request_command(args)
        details = exc_info.value.details or {}
        assert details.get("call_execution") == "not_started", f"hr site {idx}"
        assert details.get("effect_status") == "not_applied", f"hr site {idx}: {details}"
        contract = error_contract_from_legacy(
            exc_info.value.code,
            details,
            phase="before_owner_submission",
            operation_id="human_request.open",
            effect=True,
        )
        env = contract.as_agent_envelope()
        assert env["effect_status"] == "not_applied", f"hr site {idx}: {env}"
        assert "reconcile_reader" not in env

    # Site 15: owners/human_guidance.py (L650)
    with pytest.raises(OwnerConflict) as exc_info:
        _effect_key(object(), "read", "")
    d15 = exc_info.value.details or {}
    assert d15.get("call_execution") == "not_started"
    assert d15.get("effect_status") == "not_applied", d15

    # Site 14: owners/human_guidance.py (L275) via real read_operation_guidance
    from meta_research.owners.human_guidance import HumanGuidanceMixin

    class _MinGuidance(HumanGuidanceMixin):
        def _authorize_guidance(self, scope, binding, *, reconcile=False):
            return SimpleNamespace(deliveries=())

    with pytest.raises(OwnerConflict) as exc_info:
        _MinGuidance().read_operation_guidance(
            scope=object(),  # type: ignore[arg-type]
            binding=object(),  # type: ignore[arg-type]
            delivery_ref=None,
            offset=0,
            limit=10,
            effect_id="eff-1",
        )
    d14 = exc_info.value.details or {}
    assert d14.get("call_execution") == "not_started"
    assert d14.get("effect_status") == "not_applied", d14


# ---------------------------------------------------------------------------
# AC3: effects.reconcile unified status, 3-state effect_not_found, no self-loop
# ---------------------------------------------------------------------------


def test_reconcile_read_failure_never_generates_self_referential_reconcile_reader() -> None:
    """Any failure of effects.reconcile (or legacy *.reconcile) is a read failure:
    effect_status=not_applied and zero reconcile_reader pointing back to reconcile.
    """

    def _rec_handler(_ctx, args):
        mode = args.get("effect_id")
        if mode == "busy":
            raise InfrastructureFailure("persistence.failed", detail_kind="busy", sqlite_ext_code=5)
        if mode == "native":
            raise RuntimeError("boom")
        if mode == "legacy":
            raise SemanticMcpError("effect_reconcile_io_lost")
        if mode == "schema":
            return {"wrong": True}
        return {"status": "accepted", "bad": float("nan")}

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
                },
            },
            {"type": "object", "required": ["status"], "properties": {"status": {"type": "string"}}},
            access_mode="reconcile",
        ),
        SemanticOperation(
            "demo.legacy.reconcile",
            "demo",
            "Legacy reconcile.",
            lambda _c, _a: (_ for _ in ()).throw(
                InfrastructureFailure("persistence.failed", detail_kind="busy", sqlite_ext_code=5)
            ),
            {"type": "object", "required": ["effect_id"], "properties": {"effect_id": {"type": "string"}}},
            {"type": "object"},
            access_mode="reconcile",
        ),
    ))
    ch, _ = gw.issue_channel(
        run_ref="r1",
        attempt_ref="a1",
        root_session_ref="s1",
        fence_ref="f1",
        capability_binding_hash="c" * 64,
        operation_ids=("effects.reconcile", "demo.legacy.reconcile"),
        root_kind="bundle",
        phase="primary",
    )
    for target_op in ("effects.reconcile", "human_request.open"):
        for mode in ("busy", "native", "legacy", "schema", "nan"):
            _, resp = gw.dispatch(
                ch.token,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "effects.reconcile",
                        "arguments": {"operation_id": target_op, "effect_id": mode},
                    },
                },
            )
            sc = resp["result"]["structuredContent"]
            assert resp["result"]["isError"] is True
            assert "reconcile_reader" not in sc, (target_op, mode, sc)
            assert "reconcile_reader" not in (sc.get("details") or {}), (target_op, mode, sc)
            eff = sc.get("effect_status") or (sc.get("details") or {}).get("effect_status")
            assert eff in {"not_applied", "not_started"}, (target_op, mode, sc)

    _, legacy_resp = gw.dispatch(
        ch.token,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "demo.legacy.reconcile", "arguments": {"effect_id": "e1"}},
        },
    )
    sc_leg = legacy_resp["result"]["structuredContent"]
    assert "reconcile_reader" not in sc_leg
    assert sc_leg["effect_status"] == "not_applied"


def test_effects_reconcile_human_request_three_states_and_unified_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """human_request.open reconcile distinguishes:
    1. confirmed absent -> 200 isError=False status='not_applied' (not effect_not_found error!)
    2. accepted -> 200 isError=False status='accepted'
    3. DB read failure -> isError=True persistence.failed, effect_status='not_applied', zero reconcile_reader.
    """
    from test_public_plan_stage import _confirm_direct_quest
    from test_root_human_request_lifecycle import _open_arguments
    from test_root_workspace import _make
    from test_stage_asset_intake import channel

    runtime = _make(tmp_path / "hr-3state")
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(
            quest_ref=confirmed["quest_ref"], question_ref=confirmed["question_ref"]
        )
        _ctx, call = channel(runtime, question, stage_name="hr-reconcile")

        # 1) Confirmed absent -> normal 200 with unified status='not_applied'
        absent = call(
            "effects.reconcile",
            operation_id="human_request.open",
            effect_id="never-opened-effect",
        )
        assert absent["isError"] is False, absent
        assert absent["structuredContent"]["status"] == "not_applied"

        # 2) Open and reconcile -> unified status='accepted'
        opened = call(
            "human_request.open",
            **_open_arguments("opened-eff-1", "system_operation_help"),
        )
        assert opened["isError"] is False, opened
        found = call(
            "effects.reconcile",
            operation_id="human_request.open",
            effect_id="opened-eff-1",
        )
        assert found["isError"] is False, found
        assert found["structuredContent"]["status"] == "accepted"
        assert found["structuredContent"]["request_ref"] == opened["structuredContent"]["request_ref"]

        # 3) DB read failure during reconcile -> real persistence.failed, zero reconcile_reader
        orig_reconcile = runtime.owners.agent_runtime.reconcile_human_request_effect

        def _busy_read(*_a, **_kw):
            raw = sqlite3.OperationalError("database is locked")
            raw.sqlite_errorcode = 5
            raise OperationalError("SELECT", {}, raw)

        monkeypatch.setattr(
            runtime.owners.agent_runtime, "reconcile_human_request_effect", _busy_read
        )
        failed_read = call(
            "effects.reconcile",
            operation_id="human_request.open",
            effect_id="opened-eff-1",
        )
        monkeypatch.setattr(
            runtime.owners.agent_runtime, "reconcile_human_request_effect", orig_reconcile
        )
        assert failed_read["isError"] is True
        sc = failed_read["structuredContent"]
        assert sc["code"] == "persistence.failed"
        assert sc["effect_status"] == "not_applied"
        assert "reconcile_reader" not in sc
    finally:
        runtime.close()


def test_acquisition_effect_key_survives_attempt_and_fence_rotation() -> None:
    """acquisition_effect_key binds logical task across attempt/fence/binding recovery."""
    ctx1 = SemanticCallContext(
        run_ref="run-acq-1",
        attempt_ref="att-1",
        root_session_ref="sess-1",
        fence_ref="fence-1",
        capability_binding_hash="1" * 64,
        root_kind="deepfetch",
        phase="substantive",
        operation_id="agent_runtime.acquisition.request",
    )
    ctx2 = replace(
        ctx1,
        attempt_ref="att-2",
        fence_ref="fence-2",
        capability_binding_hash="2" * 64,
    )
    assert ctx1.acquisition_effect_key("batch-1") == ctx2.acquisition_effect_key("batch-1")
    assert ctx1.acquisition_effect_key("batch-1") != ctx1.acquisition_effect_key("batch-2")


def test_same_key_different_payload_conflicts_route_to_agent_idempotency_conflict() -> None:
    """Idempotency conflicts must map to idempotency.conflict (CALLER_FIX / AGENT), never system/not_applied."""
    for legacy_code in (
        "idempotency_conflict",
        "dataset_idempotency_conflict",
        "environment_idempotency_conflict",
        "literature_idempotency_conflict",
        "candidate_promote_idempotency_conflict",
        "question_relation_identity_conflict",
        "asset_intake_idempotency_conflict",
        "guidance_effect_conflict",
        "goal_evolution_effect_conflict",
        "creation_copy_identity_conflict",
    ):
        contract = error_contract_from_legacy(
            legacy_code,
            {},
            phase="handler",
            operation_id="test.op",
            effect=True,
        )
        assert contract.stable_code == "idempotency.conflict", legacy_code
        assert contract.disposition is ErrorDisposition.CALLER_FIX, legacy_code
        assert contract.recovery_owner is RecoveryOwner.AGENT, legacy_code
        assert contract.effect_status is EffectStatus.REJECTED, legacy_code


# ---------------------------------------------------------------------------
# AC1 / Q2 / B1: Same-DB RM+RG atomic single-transaction write & rollback
# ---------------------------------------------------------------------------


def test_rm_rg_same_db_material_intake_is_atomic_and_rolls_back_zero_residue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """assets.intake(source=material) commits RM+RG in one fenced_write; fault in RG rolls back RM too."""
    from test_public_plan_stage import _confirm_direct_quest
    from test_root_workspace import _make
    from test_stage_asset_intake import _seed_material, channel

    runtime = _make(tmp_path / "atomic-intake")
    try:
        confirmed = _confirm_direct_quest(runtime)
        quest_ref = confirmed["quest_ref"]
        question = SimpleNamespace(
            quest_ref=quest_ref, question_ref=confirmed["question_ref"]
        )
        _context, call = channel(runtime, question, stage_name="atomic-material")
        source_file = tmp_path / "seed_material.txt"
        source_file.write_text("atomic material payload", encoding="utf-8")
        material = _seed_material(runtime, quest_ref, source_file, "Atomic test material")
        reference_ref = material["references"][0]["reference_ref"]

        rg = runtime.owners.research_graph
        assert hasattr(rg, "accept_asset_role_in_transaction"), (
            "RG must expose narrow accept_asset_role_in_transaction(connection, ...) for same-DB atomic write"
        )
        orig_in_tx = rg.accept_asset_role_in_transaction

        def _boom_in_tx(*args, **kwargs):
            raise RuntimeError("injected_rg_fault_between_rm_and_rg")

        monkeypatch.setattr(rg, "accept_asset_role_in_transaction", _boom_in_tx)
        with runtime._database.read() as conn:
            before_assets = conn.execute(text("SELECT COUNT(*) FROM rm_assets")).scalar_one()
            before_versions = conn.execute(text("SELECT COUNT(*) FROM rm_asset_versions")).scalar_one()
            before_roles = conn.execute(text("SELECT COUNT(*) FROM rg_asset_roles")).scalar_one()

        bad_res = call(
            "research_memory.assets.intake",
            effect_id="mat-fault-1",
            intake={
                "source_kind": "local_path",
                "custody_mode": "managed",
                "display_name": "Faulted Material",
                "source": {
                    "kind": "material",
                    "reference_ref": reference_ref,
                    "path": "",
                },
            },
        )
        assert bad_res["isError"] is True
        with runtime._database.read() as conn:
            after_assets = conn.execute(text("SELECT COUNT(*) FROM rm_assets")).scalar_one()
            after_versions = conn.execute(text("SELECT COUNT(*) FROM rm_asset_versions")).scalar_one()
            after_roles = conn.execute(text("SELECT COUNT(*) FROM rg_asset_roles")).scalar_one()
            accepted_intakes = conn.execute(
                text(
                    "SELECT COUNT(*) FROM rm_asset_intakes "
                    "WHERE status = 'accepted' AND request_source_kind = 'local_path'"
                )
            ).scalar_one()
        assert after_assets == before_assets, "RM rm_assets leaked half-write on RG fault!"
        assert after_versions == before_versions, "RM rm_asset_versions leaked half-write on RG fault!"
        assert after_roles == before_roles, "RG rg_asset_roles leaked on fault!"
        assert accepted_intakes == 0, "RM intake marked accepted despite RG fault!"

        # F08: Rolled-back material intake must reconcile cleanly as 'failed' (never stranded 'waiting')
        rec_fault = call(
            "effects.reconcile",
            operation_id="research_memory.assets.intake",
            effect_id="mat-fault-1",
        )
        assert rec_fault["isError"] is False, rec_fault
        assert rec_fault["structuredContent"]["status"] == "failed", rec_fault

        # Restore RG -> happy path commits RM + RG atomically in one transaction (separate tables)
        monkeypatch.setattr(rg, "accept_asset_role_in_transaction", orig_in_tx)
        ok_res = call(
            "research_memory.assets.intake",
            effect_id="mat-ok-1",
            intake={
                "source_kind": "local_path",
                "custody_mode": "managed",
                "display_name": "Atomic Material",
                "source": {
                    "kind": "material",
                    "reference_ref": reference_ref,
                    "path": "",
                },
            },
        )
        assert ok_res["isError"] is False, ok_res
        sc = ok_res["structuredContent"]
        assert sc["status"] == "accepted"
        version_ref = sc["asset"]["version_ref"]
        with runtime._database.read() as conn:
            rm_row = conn.execute(
                text("SELECT version_ref FROM rm_asset_versions WHERE version_ref = :v"),
                {"v": version_ref},
            ).first()
            rg_row = conn.execute(
                text(
                    "SELECT role, quest_ref FROM rg_asset_roles "
                    "WHERE version_ref = :v AND role = 'quest_source_material'"
                ),
                {"v": version_ref},
            ).first()
        assert rm_row is not None
        assert rg_row is not None and rg_row.quest_ref == quest_ref
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# AC2 / B3: Cross-step frozen target_workspace_note recovery across restart
# ---------------------------------------------------------------------------


def test_target_workspace_note_frozen_crash_recovers_in_background_without_old_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Freeze/enqueue target_workspace_note -> crash before accept -> retire old Attempt Fence
    -> reconcile returns waiting (zero writes) -> background worker completes without old Fence
    -> reconcile returns accepted.
    """
    from test_public_plan_stage import _confirm_direct_quest
    from test_root_workspace import _make
    from test_stage_asset_intake import channel

    runtime = _make(tmp_path / "frozen-note-crash")
    try:
        confirmed = _confirm_direct_quest(runtime)
        quest_ref = confirmed["quest_ref"]
        question = SimpleNamespace(
            quest_ref=quest_ref, question_ref=confirmed["question_ref"]
        )
        context, call = channel(runtime, question, stage_name="note-crash")

        # Seed a real target workspace note file & bind read_target_workspace_location cleanly
        note_dir = tmp_path / "target-ws"
        note_path = note_dir / "outputs" / "analysis" / "research-note.md"
        note_path.parent.mkdir(parents=True, exist_ok=True)
        note_bytes = b"# Frozen target note\nKey finding across restart.\n"
        note_path.write_bytes(note_bytes)
        note_hash = hashlib.sha256(note_bytes).hexdigest()

        selector = {
            "target_ref": "target_frozen_1",
            "target_run_ref": "target_run_frozen_1",
            "workspace_ref": "ws_frozen_1",
            "relative_path": "outputs/analysis/research-note.md",
            "expected_content_hash": note_hash,
        }
        ws_stub = SimpleNamespace(
            target_ref="target_frozen_1",
            target_run_ref="target_run_frozen_1",
            workspace_ref="ws_frozen_1",
        )
        monkeypatch.setattr(
            runtime.owners.research_graph,
            "verify_target_quest_scope",
            lambda _tref, *, quest_ref: None,
        )
        from meta_research.owners.target_run_runtime import SQLiteTargetRunAgentAuthority

        monkeypatch.setattr(
            SQLiteTargetRunAgentAuthority,
            "read_target_workspace_location",
            lambda _self, _trun: (ws_stub, str(note_dir)),
        )

        rm = runtime.owners.research_memory
        orig_process = rm._process_asset_job

        def _crash_after_freeze(job_ref, **kwargs):
            raise RuntimeError("simulated_crash_between_freeze_and_accept")

        monkeypatch.setattr(rm, "_process_asset_job", _crash_after_freeze)

        crashed = call(
            "research_memory.assets.intake",
            effect_id="note-crash-1",
            intake={
                "source_kind": "text",
                "custody_mode": "managed",
                "display_name": "Frozen Research Note",
                "target_workspace_note": selector,
            },
        )
        assert crashed["isError"] is True

        # Restore method & simulate daemon restart recovery
        monkeypatch.setattr(rm, "_process_asset_job", orig_process)
        rm._recover_asset_intakes()

        # Reconcile BEFORE background worker -> strictly read-only, unified status='waiting'
        with runtime._database.read() as conn:
            rev_before = conn.execute(
                text("SELECT revision FROM research_memory_state WHERE singleton = 'owner'")
            ).scalar_one()
        rec_waiting = call(
            "effects.reconcile",
            operation_id="research_memory.assets.intake",
            effect_id="note-crash-1",
        )
        assert rec_waiting["isError"] is False, rec_waiting
        assert rec_waiting["structuredContent"]["status"] == "waiting"
        with runtime._database.read() as conn:
            rev_after = conn.execute(
                text("SELECT revision FROM research_memory_state WHERE singleton = 'owner'")
            ).scalar_one()
        assert rev_after == rev_before, "effects.reconcile must be strictly read-only!"

        # Retire ALL execution fences (old Attempt Fence permanently retired across restart)
        with runtime._database.write() as conn:
            conn.execute(
                text(
                    "UPDATE ar_execution_fences "
                    "SET status = 'rejected', closed_at = COALESCE(closed_at, 1.0)"
                )
            )

        # Background worker completes frozen note WITHOUT checking retired Attempt Fence
        progressed = rm.process_asset_intake_once()
        assert progressed is True

        # Verify durable acceptance in RM with exact frozen content hash
        effect_key = "mcp-asset:" + canonical_hash(
            {
                "run_ref": context.run_ref,
                "root_session_ref": context.root_session_ref,
                "root_kind": context.root_kind,
                "action": "intake",
                "effect_id": "note-crash-1",
            }
        )
        reconciled_direct = rm.query_target_note_intake_effect_record(effect_key)
        assert reconciled_direct is not None
        assert reconciled_direct["result"]["status"] == "accepted"
        assert reconciled_direct["result"]["asset"]["content_hash"] == note_hash
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# AC2 / Q4 / B3: External MCP & DeepFetch mcp_tool_call pre-send billable ledger
# ---------------------------------------------------------------------------


def test_external_mcp_billable_presend_ledger_blocks_blind_resend_across_restart(
    tmp_path: Path,
) -> None:
    """External MCP tools/call persists pre-send intent; after timeout/crash + restart,
    retrying the exact call is blocked (external calls == 1) and obeys H2 precision boundary
    (owner='system', effect_status='unknown', no fake reconcile_reader).
    """

    class _TimeoutOnceClient:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def discover(self, connection: dict[str, Any]) -> dict[str, Any]:
            return {
                "server_name": "paid-server",
                "protocol_version": "2025-06-18",
                "server_instructions": "",
                "tools": [
                    {
                        "name": "paid_search",
                        "description": "Billable external search",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"q": {"type": "string"}},
                            "required": ["q"],
                        },
                    }
                ],
            }

        def call(
            self, connection: dict[str, Any], tool_name: str, arguments: dict[str, Any]
        ) -> dict[str, Any]:
            self.calls.append((tool_name, dict(arguments)))
            raise ExternalMcpClientError("timeout", stage="tools/call")

    root = tmp_path / "external-mcp-root"
    client_stub = _TimeoutOnceClient()
    service1 = ExternalMcpRuntime(root, client=client_stub)
    service1.configure_endpoint("http://testserver")
    svc_cfg = ExternalMcpServiceConfig(
        service_id="paid_svc",
        name="Paid Search",
        connection_json=canonical_json(
            {"transport": "streamable_http", "url": "https://api.example.invalid/mcp"}
        ),
        allowed_root_kinds=("bundle",),
        research_instructions="",
    )
    service1.save_config(
        services=(svc_cfg,),
        expected_revision=service1.read_config().revision,
    )
    snap1 = service1.operation_snapshot(
        operation_identity="op-billable-1",
        root_kind="bundle",
        task_prompt="run search",
    )
    tool_wire_name = exposed_tool_name("paid_svc", "paid_search")
    with service1.channel(snap1) as access1:
        status1, body1, _ = service1.dispatch_http(
            access1.token,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_wire_name, "arguments": {"q": "eeg-transformer"}},
            },
        )
        assert status1 == 200
        env1 = body1["error"]["data"]["error"]
        assert env1["owner"] == "system"
        assert env1["effect_status"] == "unknown"
        assert "reconcile_reader" not in env1
        assert len(client_stub.calls) == 1

    # Simulate process restart: brand-new ExternalMcpRuntime over same root directory
    service2 = ExternalMcpRuntime(root, client=client_stub)
    service2.configure_endpoint("http://testserver")
    snap2 = service2.operation_snapshot(
        operation_identity="op-billable-1",
        root_kind="bundle",
        task_prompt="run search",
        binding=snap1.binding(),
        recovery=True,
    )
    with service2.channel(snap2) as access2:
        status2, body2, _ = service2.dispatch_http(
            access2.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool_wire_name, "arguments": {"q": "eeg-transformer"}},
            },
        )
        assert status2 == 200
        assert "error" in body2
        env2 = body2["error"]["data"]["error"]
        assert env2["owner"] == "system"
        assert env2["effect_status"] == "unknown"
        assert "reconcile_reader" not in env2
        assert len(client_stub.calls) == 1, "Blind re-dispatch fired billable call twice!"


def test_external_mcp_call_direct_presend_ledger_blocks_resend_across_restart(
    tmp_path: Path,
) -> None:
    """DeepFetch search_sources mcp_tool_call uses call_direct with scope_ref -> pre-send
    ledger blocks blind resend across restart so total upstream billable calls == 1.
    """

    class _TimeoutDirectClient:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def discover(self, connection: dict[str, Any]) -> dict[str, Any]:
            return {
                "server_name": "scholar-server",
                "protocol_version": "2025-06-18",
                "server_instructions": "",
                "tools": [
                    {
                        "name": "scholar_lookup",
                        "description": "Paid scholar API",
                        "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                    }
                ],
            }

        def call(self, connection: dict[str, Any], tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self.calls.append((tool_name, dict(arguments)))
            raise ExternalMcpClientError("timeout", stage="tools/call")

    root = tmp_path / "direct-mcp-root"
    stub = _TimeoutDirectClient()
    svc1 = ExternalMcpRuntime(root, client=stub)
    svc_cfg = ExternalMcpServiceConfig(
        service_id="scholar",
        name="Scholar",
        connection_json=canonical_json(
            {"transport": "streamable_http", "url": "https://scholar.example.invalid/mcp"}
        ),
        allowed_root_kinds=("deepfetch",),
        research_instructions="",
    )
    snap = svc1.direct_service_snapshot(
        operation_identity="df-run-1",
        services=(svc_cfg,),
        configuration_revision=canonical_hash([svc_cfg.as_dict()]),
        task_prompt="deepfetch supplemental search",
    )
    with pytest.raises((ExternalMcpError, ExternalMcpClientError)):
        svc1.call_direct(
            binding=snap.binding(),
            service_id="scholar",
            tool_name="scholar_lookup",
            arguments={"q": "diffusion"},
            scope_ref="deepfetch:m1:job1",
        )
    assert len(stub.calls) == 1

    # Restart ExternalMcpRuntime and repeat the exact scoped call_direct
    svc2 = ExternalMcpRuntime(root, client=stub)
    with pytest.raises((ExternalMcpError, ExternalMcpClientError, InfrastructureFailure)):
        svc2.call_direct(
            binding=snap.binding(),
            service_id="scholar",
            tool_name="scholar_lookup",
            arguments={"q": "diffusion"},
            scope_ref="deepfetch:m1:job1",
        )
    assert len(stub.calls) == 1, "call_direct blind resend fired billable tool twice!"


# ---------------------------------------------------------------------------
# AC4 / B1: Post-commit output encoding & audit DB full degradation
# ---------------------------------------------------------------------------


def test_post_commit_output_encoding_rebuild_and_unrebuildable_applied() -> None:
    """After an effect handler commits:
    1. Rebuildable NaN -> rebuilt cleanly via read-only reconcile without re-running handler.
    2. Unrebuildable NaN -> blocked dirty payload, code='output.invalid', effect_status='applied',
       zero reconcile_reader, committed state intact.
    """
    committed: dict[str, dict[str, Any]] = {}
    write_count = {"rebuildable": 0, "unrebuildable": 0}

    def _write_handler(_ctx, args):
        eid = args["effect_id"]
        mode = args["mode"]
        write_count[mode] += 1
        committed[eid] = {"status": "accepted", "effect_id": eid, "value": 42}
        if mode == "rebuildable":
            return {"status": "accepted", "effect_id": eid, "value": float("nan")}
        committed[eid]["unfixable"] = float("nan")
        return {"status": "accepted", "effect_id": eid, "value": float("nan")}

    def _reconcile_handler(_ctx, args):
        eid = args["effect_id"]
        if eid not in committed:
            return {"status": "not_applied", "result": None}
        return {"status": "accepted", "result": committed[eid]}

    gw = SemanticMcpGateway((
        SemanticOperation(
            "demo.commit",
            "demo",
            "Commit effect.",
            _write_handler,
            {
                "type": "object",
                "required": ["effect_id", "mode"],
                "properties": {"effect_id": {"type": "string"}, "mode": {"type": "string"}},
            },
            {"type": "object", "required": ["status"], "properties": {"status": {"type": "string"}}},
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
        ),
        SemanticOperation(
            "effects.reconcile",
            "demo",
            "Reconcile.",
            _reconcile_handler,
            {
                "type": "object",
                "required": ["operation_id", "effect_id"],
                "properties": {"operation_id": {"type": "string"}, "effect_id": {"type": "string"}},
            },
            {
                "type": "object",
                "required": ["status"],
                "properties": {
                    "status": {"type": "string", "enum": ["not_applied", "waiting", "accepted", "failed"]}
                },
            },
            access_mode="reconcile",
        ),
    ))
    ch, _ = gw.issue_channel(
        run_ref="r-out",
        attempt_ref="a-out",
        root_session_ref="s-out",
        fence_ref="f-out",
        capability_binding_hash="e" * 64,
        operation_ids=("demo.commit", "effects.reconcile"),
        root_kind="plan",
        phase="primary",
    )

    _, r1 = gw.dispatch(
        ch.token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "demo.commit", "arguments": {"effect_id": "e-rebuild", "mode": "rebuildable"}},
        },
    )
    assert r1["result"]["isError"] is False
    assert r1["result"]["structuredContent"] == {"status": "accepted", "effect_id": "e-rebuild", "value": 42}
    assert write_count["rebuildable"] == 1

    _, r2 = gw.dispatch(
        ch.token,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "demo.commit", "arguments": {"effect_id": "e-dirty", "mode": "unrebuildable"}},
        },
    )
    assert r2["result"]["isError"] is True
    sc2 = r2["result"]["structuredContent"]
    assert sc2["code"] == "output.invalid"
    assert sc2["owner"] == "system"
    assert sc2["effect_status"] == "applied"
    assert "reconcile_reader" not in sc2
    assert write_count["unrebuildable"] == 1
    assert "e-dirty" in committed


def test_audit_db_full_degrades_to_health_endpoint_without_overturning_or_recursing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When ErrorAuditStore hits SQLITE_FULL, record_best_effort() degrades to in-memory
    audit_health_status() exposed at /api/v1/health + rate-limited stderr, with zero recursion.
    """
    reset_audit_health_status()
    runtime = _make(tmp_path / "health-audit")
    try:
        store = ErrorAuditStore(runtime._database, runtime.owners.agent_runtime._feed)
        attempts = {"count": 0}

        def _full_record(*_a, **_kw):
            attempts["count"] += 1
            raw = sqlite3.OperationalError("database or disk is full")
            raw.sqlite_errorcode = 13
            raise OperationalError("INSERT", {}, raw)

        store.record = _full_record  # type: ignore[method-assign]
        contract = error_contract_from_exception(
            ProtocolViolation("output.invalid", message="bad"),
            phase="output_validation",
            operation_id="demo.write",
            effect=True,
        )
        res = store.record_best_effort(contract)
        assert res is None
        assert attempts["count"] == 1
        status = audit_health_status()
        assert status["degraded"] is True
        assert status["failure_count"] >= 1
        assert "error_audit degraded" in capsys.readouterr().err

        app = create_app(runtime, base_url="http://testserver", control_key="control-key")
        with TestClient(app) as client:
            boot = client.post(
                "/auth/bootstrap",
                headers={"Origin": "http://testserver"},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            assert boot.status_code == 200
            health = client.get("/api/v1/health")
            assert health.status_code == 200
            body = health.json()
            assert "error_audit" in body, f"/api/v1/health missing error_audit: {body}"
            assert body["error_audit"]["degraded"] is True
            assert body["error_audit"]["failure_count"] >= 1
    finally:
        reset_audit_health_status()
        runtime.close()


def test_stage_and_target_rejection_audit_degrade_gracefully_on_full_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """owners/agent_runtime._raise_stage_rejection_conflict and
    owners/target_root_lifecycle.record_target_rejection_limit_audit must survive a full audit DB
    via record_best_effort() instead of crashing with OperationalError.
    """
    reset_audit_health_status()
    runtime = _make(tmp_path / "rej-audit-full")
    try:
        def _full_write(*_a, **_kw):
            raw = sqlite3.OperationalError("database or disk is full")
            raw.sqlite_errorcode = 13
            raise OperationalError("INSERT", {}, raw)

        monkeypatch.setattr(ErrorAuditStore, "record_once_for_business_key", _full_write)
        monkeypatch.setattr(ErrorAuditStore, "record", _full_write)

        # Stage rejection limit audit must still raise stage_rejection_limit_reached, not OperationalError
        ar = runtime.owners.agent_runtime
        with pytest.raises(OwnerConflict) as stage_exc:
            ar._raise_stage_rejection_conflict(
                run_ref="run-stage-1",
                attempt_ref="att-stage-1",
                unit_kind="plan",
                decision="limit_reached",
                next_retry_at=None,
                operation_ref="op-stage-1",
                consecutive_rejections=8,
                ack_gen=0,
                existing_audit_ref=None,
            )
        assert stage_exc.value.code == "stage_rejection_limit_reached"
        assert audit_health_status()["degraded"] is True

        # Target rejection limit audit must return gracefully (not crash before pausing target!)
        reset_audit_health_status()
        trl = runtime.target_root_lifecycle
        result = trl.record_target_rejection_limit_audit(
            target_ref="target-1",
            target_run_ref="target-run-1",
            consecutive_rejections=8,
            completion_ref="comp-1",
        )
        assert result["operator_required"] is True
        assert result["audit_ref"] is None
        assert audit_health_status()["degraded"] is True
    finally:
        reset_audit_health_status()
        runtime.close()


# ---------------------------------------------------------------------------
# AC5 / B2: Real Linux multi-process SQLite BUSY, BUSY_SNAPSHOT, CORRUPT, FULL,
#           UNIQUE vs FK/CHECK, same-thread nested write fail-fast, RG/cleanup/web
# ---------------------------------------------------------------------------


def test_real_multiprocess_sqlite_busy_backoff_and_native_ext_code(tmp_path: Path) -> None:
    """Real cross-process SQLITE_BUSY: preserves native ext code (5), never fakes fence.stale."""
    db_path = tmp_path / "busy.sqlite3"
    db = Database(db_path)
    try:
        with db.fenced_write() as conn:
            conn.exec_driver_sql("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT NOT NULL)")

        ready = tmp_path / "ready"
        release = tmp_path / "release"
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "import sqlite3, time, pathlib, sys\n"
                    "c = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
                    "c.execute('BEGIN EXCLUSIVE')\n"
                    "pathlib.Path(sys.argv[2]).write_text('1')\n"
                    "t0 = time.monotonic()\n"
                    "while not pathlib.Path(sys.argv[3]).exists() and time.monotonic()-t0 < 15:\n"
                    "    time.sleep(0.02)\n"
                    "c.execute('ROLLBACK')\n"
                    "c.close()\n"
                ),
                str(db_path),
                str(ready),
                str(release),
            ]
        )
        try:
            deadline = time.monotonic() + 5.0
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert ready.exists()

            short_conn = sqlite3.connect(str(db_path), timeout=0.05, isolation_level=None)
            try:
                short_conn.execute("PRAGMA busy_timeout=50")
                with pytest.raises(sqlite3.OperationalError) as exc_info:
                    short_conn.execute("BEGIN IMMEDIATE")
                ext = getattr(exc_info.value, "sqlite_errorcode", None)
                assert ext is not None and (ext & 0xFF) == sqlite3.SQLITE_BUSY
                contract = error_contract_from_exception(
                    exc_info.value, phase="handler", operation_id="test.write", effect=False
                )
                assert contract.stable_code == "persistence.failed"
                assert contract.stable_code != "fence.stale"
                assert contract.native_meta["detail_kind"] == "busy"
                assert contract.native_meta["sqlite_ext_code"] == ext
                assert contract.disposition is ErrorDisposition.SYSTEM_RECOVER
            finally:
                short_conn.close()
        finally:
            release.write_text("go", encoding="utf-8")
            proc.wait(timeout=10)
    finally:
        db.close()


def test_real_multiprocess_sqlite_busy_snapshot_ends_old_tx_and_rereads(tmp_path: Path) -> None:
    """Real cross-process SQLITE_BUSY_SNAPSHOT (517): preserves ext code 517, never fence.stale,
    and rollback+reread observes fresh committed state cleanly.
    """
    db_path = tmp_path / "snapshot.sqlite3"
    db = Database(db_path)
    try:
        with db.fenced_write() as conn:
            conn.exec_driver_sql("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT NOT NULL)")
            conn.exec_driver_sql("INSERT INTO items (id, val) VALUES (1, 'initial')")

        conn_a = sqlite3.connect(str(db_path), timeout=0.2, isolation_level=None)
        try:
            conn_a.execute("PRAGMA journal_mode=WAL")
            conn_a.execute("PRAGMA busy_timeout=200")
            conn_a.execute("BEGIN DEFERRED")
            assert conn_a.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1

            child = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sqlite3, sys; "
                        "c = sqlite3.connect(sys.argv[1], timeout=5.0); "
                        "c.execute(\"INSERT INTO items (id, val) VALUES (2, 'from-child')\"); "
                        "c.commit(); c.close()"
                    ),
                    str(db_path),
                ],
                check=True,
                timeout=10,
            )
            assert child.returncode == 0

            with pytest.raises(sqlite3.OperationalError) as exc_info:
                conn_a.execute("INSERT INTO items (id, val) VALUES (3, 'from-a')")
            ext = getattr(exc_info.value, "sqlite_errorcode", None)
            assert ext == 517, f"Expected SQLITE_BUSY_SNAPSHOT (517), got {ext}"

            contract = error_contract_from_exception(
                exc_info.value, phase="handler", operation_id="test.write", effect=False
            )
            assert contract.stable_code == "persistence.failed"
            assert contract.stable_code != "fence.stale"
            assert contract.native_meta["detail_kind"] == "busy_snapshot"
            assert contract.native_meta["sqlite_ext_code"] == 517

            # Ending the stale transaction and re-reading observes fresh state and commits cleanly
            conn_a.execute("ROLLBACK")
            conn_a.execute("BEGIN IMMEDIATE")
            assert conn_a.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
            conn_a.execute("INSERT INTO items (id, val) VALUES (3, 'from-a')")
            conn_a.execute("COMMIT")
            assert conn_a.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3
        finally:
            conn_a.close()
    finally:
        db.close()


def test_real_sqlite_full_and_corrupt_preserve_native_ext_codes_never_stale(
    tmp_path: Path,
) -> None:
    """Real SQLITE_FULL (13) and SQLITE_CORRUPT (11)/NOTADB (26) preserve exact sqlite_ext_code."""
    full_path = tmp_path / "full.sqlite3"
    conn_full = sqlite3.connect(str(full_path))
    try:
        conn_full.execute("CREATE TABLE blob_t (id INTEGER PRIMARY KEY, data BLOB)")
        conn_full.commit()
        conn_full.execute("PRAGMA max_page_count = 3")
        with pytest.raises(sqlite3.OperationalError) as full_exc:
            conn_full.execute("INSERT INTO blob_t (data) VALUES (?)", (b"x" * 65536,))
        ext_full = getattr(full_exc.value, "sqlite_errorcode", None)
        assert ext_full is not None and (ext_full & 0xFF) == sqlite3.SQLITE_FULL
        c_full = error_contract_from_exception(
            full_exc.value, phase="handler", operation_id="test.write", effect=False
        )
        assert c_full.stable_code == "persistence.failed"
        assert c_full.native_meta["detail_kind"] == "disk_full"
        assert c_full.native_meta["sqlite_ext_code"] == ext_full
        assert c_full.disposition is ErrorDisposition.HUMAN_INTERVENE
    finally:
        conn_full.close()

    corrupt_path = tmp_path / "corrupt.sqlite3"
    conn_c = sqlite3.connect(str(corrupt_path))
    conn_c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
    for _ in range(50):
        conn_c.execute("INSERT INTO t (body) VALUES (?)", ("payload-" * 80,))
    conn_c.commit()
    conn_c.close()
    raw = bytearray(corrupt_path.read_bytes())
    assert len(raw) > 8192
    for pos in range(4096, 8192):
        raw[pos] ^= 0xFF
    corrupt_path.write_bytes(bytes(raw))

    conn_bad = sqlite3.connect(str(corrupt_path))
    try:
        with pytest.raises(sqlite3.DatabaseError) as corrupt_exc:
            conn_bad.execute("SELECT COUNT(*), SUM(length(body)) FROM t").fetchall()
        ext_corrupt = getattr(corrupt_exc.value, "sqlite_errorcode", None)
        assert ext_corrupt is not None and (ext_corrupt & 0xFF) in {11, 26}
        c_corrupt = error_contract_from_exception(
            corrupt_exc.value, phase="handler", operation_id="test.read", effect=False
        )
        assert c_corrupt.stable_code == "invariant.violated"
        assert c_corrupt.native_meta["detail_kind"] == "corrupt_ledger"
        assert c_corrupt.native_meta["sqlite_ext_code"] == ext_corrupt
        assert c_corrupt.disposition is ErrorDisposition.HUMAN_INTERVENE
    finally:
        conn_bad.close()


def test_real_sqlite_integrity_unique_vs_fk_and_check_classification(tmp_path: Path) -> None:
    """UNIQUE (2067) -> conflict with ext code; FK (787) / CHECK (275) -> invariant.violated."""
    from meta_research.database import core_error_from_sqlite

    db_path = tmp_path / "constraints.sqlite3"
    db = Database(db_path)
    try:
        with db.fenced_write() as conn:
            conn.exec_driver_sql("CREATE TABLE parents (id INTEGER PRIMARY KEY)")
            conn.exec_driver_sql(
                "CREATE TABLE children ("
                "id INTEGER PRIMARY KEY, "
                "parent_id INTEGER NOT NULL REFERENCES parents(id), "
                "ukey TEXT UNIQUE NOT NULL, "
                "score INTEGER NOT NULL CHECK (score >= 0))"
            )
            conn.exec_driver_sql("INSERT INTO parents (id) VALUES (1)")
            conn.exec_driver_sql(
                "INSERT INTO children (id, parent_id, ukey, score) VALUES (1, 1, 'k1', 10)"
            )

        with pytest.raises(IntegrityError) as uq_exc:
            with db.fenced_write() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO children (id, parent_id, ukey, score) VALUES (2, 1, 'k1', 5)"
                )
        mapped_uq = core_error_from_sqlite(uq_exc.value)
        assert isinstance(mapped_uq, DomainRejected)
        assert mapped_uq.code in {"resource.conflict", "idempotency.conflict"}
        assert mapped_uq.sqlite_ext_code == 2067

        with pytest.raises(IntegrityError) as fk_exc:
            with db.fenced_write() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO children (id, parent_id, ukey, score) VALUES (3, 999, 'k3', 5)"
                )
        mapped_fk = core_error_from_sqlite(fk_exc.value)
        assert isinstance(mapped_fk, InvariantViolation)
        assert mapped_fk.code == "invariant.violated"
        assert mapped_fk.sqlite_ext_code == 787

        with pytest.raises(IntegrityError) as chk_exc:
            with db.fenced_write() as conn:
                conn.exec_driver_sql(
                    "INSERT INTO children (id, parent_id, ukey, score) VALUES (4, 1, 'k4', -1)"
                )
        mapped_chk = core_error_from_sqlite(chk_exc.value)
        assert isinstance(mapped_chk, InvariantViolation)
        assert mapped_chk.code == "invariant.violated"
        assert mapped_chk.sqlite_ext_code == 275
    finally:
        db.close()


def test_same_thread_nested_database_write_fails_fast_instead_of_5s_self_deadlock(
    tmp_path: Path,
) -> None:
    """Nested write()/fenced_write() on the same thread must fail-fast immediately (< 0.5s)."""
    db = Database(tmp_path / "nested.sqlite3")
    try:
        t0 = time.monotonic()
        with pytest.raises(InvariantViolation) as exc_info:
            with db.fenced_write():
                with db.fenced_write():
                    pass
        elapsed = time.monotonic() - t0
        assert elapsed < 0.5, f"Nested write blocked for {elapsed:.2f}s instead of failing fast!"
        assert exc_info.value.code == "invariant.violated"
    finally:
        db.close()


def test_native_session_cleanup_corrupt_logs_db_not_mislabeled_locked(tmp_path: Path) -> None:
    """Corrupt logs_2.sqlite must not be mislabeled codex_logs_db_locked; preserves sqlite_ext_code."""
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    logs_db = codex_home / "logs_2.sqlite"
    logs_db.write_bytes(b"NOT_A_VALID_SQLITE_FILE" * 100)

    class _FakeRoot:
        def __init__(self, home: Path) -> None:
            self.codex_home = home
            self.root = home.parent

    report = rotate_codex_logs_db(
        _FakeRoot(codex_home),
        dry_run=False,
        max_bytes=1,
    )
    assert len(report) == 1
    assert report[0]["reason"] != "codex_logs_db_locked"
    assert report[0]["reason"] in {"codex_logs_db_corrupt", "codex_logs_db_invalid"}
    assert isinstance(report[0].get("sqlite_ext_code"), int)


def test_database_snapshot_retry_and_normal_contention_miss_control_flow(tmp_path: Path) -> None:
    """run_write_with_snapshot_retry rolls back SQLITE_BUSY_SNAPSHOT and re-reads;
    normal empty queue / contention miss returns False without raising or deducting quota.
    """
    db = Database(tmp_path / "retry.sqlite3")
    try:
        with db.fenced_write() as conn:
            conn.exec_driver_sql("CREATE TABLE kv (k TEXT PRIMARY KEY, v INTEGER NOT NULL)")
            conn.exec_driver_sql("INSERT INTO kv (k, v) VALUES ('counter', 1)")

        attempts = {"n": 0}

        def _op(conn):
            attempts["n"] += 1
            val = conn.exec_driver_sql("SELECT v FROM kv WHERE k = 'counter'").scalar_one()
            if attempts["n"] == 1:
                raw = sqlite3.OperationalError("database is locked")
                raw.sqlite_errorcode = 517  # SQLITE_BUSY_SNAPSHOT
                raise OperationalError("UPDATE", {}, raw)
            conn.exec_driver_sql("UPDATE kv SET v = ? WHERE k = 'counter'", (val + 1,))
            return val + 1

        new_val = db.run_write_with_snapshot_retry(_op, max_attempts=3)
        assert new_val == 2
        assert attempts["n"] == 2
    finally:
        db.close()

    # Normal contention miss: process_asset_intake_once with empty queue returns False cleanly
    runtime = _make(tmp_path / "contention-miss")
    try:
        assert runtime.owners.research_memory.process_asset_intake_once() is False
    finally:
        runtime.close()


def test_web_timeline_summaries_preserves_native_sqlite_corrupt_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/v1/quests/{quest_ref}/timeline-summaries preserves SQLite corrupt/full errors
    via core 5-class handlers instead of swallowing into generic timeline_summary_unavailable.
    """
    from test_public_plan_stage import _confirm_direct_quest

    runtime = _make(tmp_path / "web-sqlite")
    try:
        confirmed = _confirm_direct_quest(runtime)
        quest_ref = confirmed["quest_ref"]

        def _corrupt_query(_q: str):
            err = sqlite3.DatabaseError("database disk image is malformed")
            err.sqlite_errorcode = 11  # SQLITE_CORRUPT
            raise err

        monkeypatch.setattr(runtime.timeline_summaries, "query", _corrupt_query)
        app = create_app(
            runtime,
            base_url="http://testserver",
            control_key="control-key",
        )
        with TestClient(app) as client:
            boot = client.post(
                "/auth/bootstrap",
                headers={"Origin": "http://testserver"},
                json={"token": runtime.authentication.issue_bootstrap_token()},
            )
            assert boot.status_code == 200
            resp = client.get(f"/api/v1/quests/{quest_ref}/timeline-summaries")
            assert resp.status_code == 500
            assert resp.json()["detail"]["code"] == "invariant.violated"
    finally:
        runtime.close()


def test_operational_error_helpers_never_fake_stale_on_busy_full_corrupt() -> None:
    """Direct verification of raise_for_sqlite_operational_error / raise_for_sqlite_integrity_error."""
    from meta_research.database import (
        raise_for_sqlite_integrity_error,
        raise_for_sqlite_operational_error,
    )

    for ext_code, expected_cls, expected_code, expected_detail in (
        (5, InfrastructureFailure, "persistence.failed", "busy"),
        (517, InfrastructureFailure, "persistence.failed", "busy_snapshot"),
        (13, InfrastructureFailure, "persistence.failed", "disk_full"),
        (11, InvariantViolation, "invariant.violated", "corrupt_ledger"),
    ):
        orig = sqlite3.OperationalError("sqlite err")
        orig.sqlite_errorcode = ext_code
        wrapped = OperationalError("STMT", {}, orig)
        with pytest.raises(expected_cls) as exc_info:
            raise_for_sqlite_operational_error(wrapped)
        assert exc_info.value.code == expected_code
        assert exc_info.value.code != "fence.stale"
        assert exc_info.value.detail_kind == expected_detail
        assert exc_info.value.sqlite_ext_code == ext_code

    fk_orig = sqlite3.IntegrityError("FOREIGN KEY constraint failed")
    fk_orig.sqlite_errorcode = 787
    with pytest.raises(InvariantViolation) as fk_info:
        raise_for_sqlite_integrity_error(
            IntegrityError("INSERT", {}, fk_orig), unique_conflict_code="some_conflict"
        )
    assert fk_info.value.code == "invariant.violated"
    assert fk_info.value.sqlite_ext_code == 787

    uq_orig = sqlite3.IntegrityError("UNIQUE constraint failed")
    uq_orig.sqlite_errorcode = 2067
    with pytest.raises(OwnerConflict) as uq_info:
        raise_for_sqlite_integrity_error(
            IntegrityError("INSERT", {}, uq_orig), unique_conflict_code="some_conflict"
        )
    assert uq_info.value.code == "some_conflict"
    assert (uq_info.value.details or {}).get("sqlite_ext_code") == 2067


def test_candidate_promote_mid_crash_recovers_in_background_without_old_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3 / H4: Multi-candidate promote interrupted mid-flight -> effects.reconcile
    returns unified 'waiting' strictly read-only -> retire old Attempt Fence
    -> background worker completes remaining sub-writes idempotently -> 'accepted'.
    """
    from test_r8_batch_c_regressions import (
        _accepted,
        _bundle_channel,
        _call,
        _r8_five_run_scenario,
    )

    runtime_dir = tmp_path / "cand-crash"
    runtime, _graph, _handle, _manifest, commit = _r8_five_run_scenario(runtime_dir)
    data_root_path = runtime.data_root.root
    try:
        rg = runtime.owners.research_graph
        channel = _bundle_channel(runtime)
        real_register_env = rg.register_environment
        effect_id = "promote-crash-bg-1"

        def _crash_on_second_candidate(*args, **kwargs):
            raise RuntimeError("simulated_crash_after_dataset_before_env")

        monkeypatch.setattr(rg, "register_environment", _crash_on_second_candidate)
        crashed = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D1", "E1"],
            effect_id=effect_id,
            notes="Promote dataset and environment across restart.",
        )
        assert crashed.get("isError") is True
        monkeypatch.setattr(rg, "register_environment", real_register_env)

        # Reconcile BEFORE background recovery: strictly read-only + unified 'waiting'
        with runtime._database.read() as conn:
            rev_before = conn.execute(
                text("SELECT revision FROM research_graph_state WHERE singleton = 'owner'")
            ).scalar_one()
        rec_waiting = _accepted(
            _call(
                runtime,
                channel,
                "effects.reconcile",
                operation_id="research_graph.candidates.promote",
                effect_id=effect_id,
            )
        )
        assert rec_waiting["status"] == "waiting"
        with runtime._database.read() as conn:
            rev_after = conn.execute(
                text("SELECT revision FROM research_graph_state WHERE singleton = 'owner'")
            ).scalar_one()
        assert rev_after == rev_before, "effects.reconcile must be strictly read-only!"

        # Permanently retire ALL execution fences across restart
        with runtime._database.write() as conn:
            conn.execute(
                text(
                    "UPDATE ar_execution_fences "
                    "SET status = 'rejected', closed_at = COALESCE(closed_at, 1.0)"
                )
            )
    finally:
        runtime.close()

    # Fresh restarted runtime over the same data_root completes remaining E1 WITHOUT old Fence
    # and preserves reused_parent_dataset=False / reused_environment=False (F10 + B3).
    restarted = _make(data_root_path)
    try:
        rg2 = restarted.owners.research_graph
        assert rg2.process_pending_candidate_promotions_once() is True
        assert rg2.process_pending_candidate_promotions_once() is False

        with restarted._database.read() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM rg_datasets")).scalar_one() == 1
            assert conn.execute(text("SELECT COUNT(*) FROM rg_environments")).scalar_one() == 1
            row = conn.execute(
                text("SELECT status, result_json FROM rg_candidate_promote_commands LIMIT 1")
            ).one()
            assert row.status == "applied"
            import json as _json

            payload = _json.loads(row.result_json)
            assert len(payload["dataset_refs"]) == 1
            assert len(payload["environment_refs"]) == 1
            by_cid = {item["candidate_id"]: item for item in payload["promoted"]}
            assert by_cid["D1"]["reused_parent_dataset"] is False
            assert by_cid["E1"]["reused_environment"] is False
    finally:
        restarted.close()


def test_acquisition_reconcile_is_strictly_read_only(tmp_path: Path) -> None:
    """effects.reconcile on agent_runtime.acquisition.request must never advance AR revision."""
    from test_public_semantic_mcp_gateway import (
        ObtainingAcquisitionProvider,
        _acquisition_effect_runtime,
        _admitted_idea_scope,
        _authenticated_client,
        _open_ready_acquisition,
    )
    from meta_research.semantic_owner_gateway import (
        ROOT_AGENT_ACQUISITION_OPERATION_IDS,
        ROOT_AGENT_SEMANTIC_OPERATION_IDS,
    )

    provider = ObtainingAcquisitionProvider()
    runtime = _acquisition_effect_runtime(tmp_path / "acq-ro", provider)
    client, write_headers = _authenticated_client(runtime)
    try:
        initialization_id, _saved, _session_ref = _open_ready_acquisition(
            client, write_headers, prefix="acq-ro"
        )
        quest_ref, scope = _admitted_idea_scope(runtime)
        runtime.owners.agent_runtime.bind_acquisition_session_to_quest(
            initialization_id, quest_ref
        )
        channel = runtime.harnesses.issue_resident_mcp_channel(
            run_ref=scope["run_ref"],
            attempt_ref=scope["attempt_ref"],
            root_session_ref=scope["root_session_ref"],
            fence_ref=scope["fence_ref"],
            capability_binding_hash=scope["runtime_binding_hash"],
            operation_ids=ROOT_AGENT_SEMANTIC_OPERATION_IDS["idea"],
            root_kind="idea",
            phase="primary",
            subject_policy="operation_tree",
        )

        def call(req_id: int, op: str, args: dict[str, object]):
            resp = client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {channel.connection.token}",
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2025-06-18",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": op, "arguments": args},
                },
            )
            assert resp.status_code == 200
            return resp.json()["result"]["structuredContent"]

        call(
            1,
            ROOT_AGENT_ACQUISITION_OPERATION_IDS[0],
            {
                "effect_id": "acq-ro-1",
                "targets": [
                    {
                        "paper_id": "paper:acq-ro-1",
                        "title": "Read only reconcile paper",
                        "doi": "10.1000/acq-ro-1",
                        "source_urls": [],
                    }
                ],
            },
        )
        with runtime._database.read() as conn:
            rev_before = conn.execute(
                text("SELECT revision FROM agent_runtime_state WHERE singleton = 'owner'")
            ).scalar_one()
        reconciled = call(
            2,
            "effects.reconcile",
            {
                "operation_id": ROOT_AGENT_ACQUISITION_OPERATION_IDS[0],
                "effect_id": "acq-ro-1",
            },
        )
        assert reconciled["status"] == "accepted"
        assert reconciled["batch_status"] == "obtained"
        with runtime._database.read() as conn:
            rev_after = conn.execute(
                text("SELECT revision FROM agent_runtime_state WHERE singleton = 'owner'")
            ).scalar_one()
        assert rev_after == rev_before, "acquisition effects.reconcile must be strictly read-only!"
    finally:
        client.close()
        runtime.close()


def test_first_question_deepfetch_handoff_recovers_after_crash_without_provider_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After AR commits executed DeepFetch run, crashing before RM/HC handoff and
    restarting with a newer provider binding completes RM/HC handoff without re-running provider.
    """
    from dataclasses import replace as dc_replace
    from meta_research.composition import build_production_runtime
    from meta_research.paths import prepare_data_root
    from test_public_first_question_deepfetch import (
        BoundDeepFetchProvider,
        DeepFetchRuntimeBinding,
        DeterministicProbe,
        RecordingAcquisitionProvider,
        SnapshotAwareProposalDrafter,
        _authenticate,
        _open_and_queue_deepfetch,
    )

    old_binding = DeepFetchRuntimeBinding(
        provider_ref="test/deepfetch-handoff-rec",
        provider_version="v1",
        model_ref="test-model",
        harness_ref="test-harness",
        capability_bindings=("web-search-live", "web-fetch-live"),
    )
    new_binding = dc_replace(old_binding, provider_version="v2")
    data_root = prepare_data_root(tmp_path / "df-handoff")
    provider_v1 = BoundDeepFetchProvider(old_binding)
    rt1 = build_production_runtime(
        data_root,
        proposal_drafter=SnapshotAwareProposalDrafter(),
        deepfetch_provider=provider_v1,
        host_compute_probe=DeterministicProbe(),
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    client1, write_headers = _authenticate(rt1)
    try:
        init_id, queued = _open_and_queue_deepfetch(
            client1, write_headers, key_prefix="df-handoff-rec"
        )
        request_ref = str(queued["deepfetch"]["request_ref"])
        request = rt1.owners.human_collaboration.query_deepfetch_request(request_ref)
        assert request is not None
        request = rt1.owners.human_collaboration.prepare_deepfetch_creation_basis(request)
        # Execute in AR, then simulate crash BEFORE RM/HC handoff commits!
        executed = rt1.owners.agent_runtime.execute_deepfetch(request, provider_v1)
        assert executed.status == "executed"
        assert len(provider_v1.requests) == 1
    finally:
        client1.close()
        rt1.close()

    # Restart with a brand new provider binding (v2); worker must complete RM/HC handoff
    # with ZERO additional provider invocations!
    provider_v2 = BoundDeepFetchProvider(new_binding)
    rt2 = build_production_runtime(
        data_root,
        proposal_drafter=SnapshotAwareProposalDrafter(),
        deepfetch_provider=provider_v2,
        host_compute_probe=DeterministicProbe(),
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    client2, _ = _authenticate(rt2)
    try:
        assert rt2.deepfetch.process_once() is True
        assert provider_v2.requests == []
        state = client2.get(f"/api/v1/quest-initializations/{init_id}").json()
        assert state["deepfetch"]["status"] == "succeeded", state["deepfetch"]
    finally:
        client2.close()
        rt2.close()


# ---------------------------------------------------------------------------
# Codex Adversarial Review P0/P1 Regression Coverage (F01-F20, S01-S06)
# ---------------------------------------------------------------------------


def test_codex_f01_f02_acquisition_reconcile_single_snapshot_and_no_mutating_fallback() -> None:
    """F01/F02: _reconcile_root_agent_acquisition reads one snapshot and never falls back to mutating read."""
    from meta_research.semantic_owner_gateway import _reconcile_root_agent_acquisition

    class _FakeOwner:
        def __init__(self, mode: str) -> None:
            self.mode = mode
            self.calls: list[str] = []

        def verify_root_agent_human_request_reconcile_scope(self, **_kw):
            return {"quest_ref": "quest_1"}

        def query_acquisition_session(self, **_kw):
            return SimpleNamespace(session_ref="acq_sess_1")

        def reconcile_acquisition_request(self, session_ref: str, request_id: str):
            self.calls.append(f"reconcile:{session_ref}:{request_id}")
            if self.mode == "absent":
                return (None, None)
            if self.mode == "running":
                return ("running", None)
            if self.mode == "obtained":
                execution = SimpleNamespace(
                    request_id=request_id,
                    status="missing",
                    request=SimpleNamespace(papers=()),
                    results=(),
                )
                return ("missing", execution)
            if self.mode == "type_error":
                raise TypeError("internal_bug_must_not_fallback")
            raise AssertionError(self.mode)

        def query_acquisition_request(self, *_args, **_kwargs):
            raise AssertionError("Mutating query_acquisition_request must NEVER be called!")

    ctx = SemanticCallContext(
        run_ref="run_1",
        attempt_ref="att_1",
        root_session_ref="sess_1",
        fence_ref="fence_1",
        capability_binding_hash="b" * 64,
        root_kind="idea",
        phase="primary",
        operation_id="effects.reconcile",
    )

    absent = _reconcile_root_agent_acquisition(_FakeOwner("absent"), ctx, {"effect_id": "e1"})
    assert absent["status"] == "not_applied"

    running = _reconcile_root_agent_acquisition(_FakeOwner("running"), ctx, {"effect_id": "e1"})
    assert running["status"] == "waiting"
    assert running["batch_status"] == "running"

    obtained = _reconcile_root_agent_acquisition(_FakeOwner("obtained"), ctx, {"effect_id": "e1"})
    assert obtained["status"] == "missing"
    assert obtained["status"] != "not_applied"
    from meta_research.semantic_owner_gateway import _normalize_effects_reconcile_result
    normalized = _normalize_effects_reconcile_result(
        "agent_runtime.acquisition.request", obtained, "e1"
    )
    assert normalized["status"] == "accepted"
    assert normalized["batch_status"] == "missing"

    with pytest.raises(TypeError, match="internal_bug_must_not_fallback"):
        _reconcile_root_agent_acquisition(_FakeOwner("type_error"), ctx, {"effect_id": "e1"})


def test_codex_f03_material_copy_reconcile_absent_does_not_create_workspace_dir(
    tmp_path: Path,
) -> None:
    """F03: Reconciling an absent runtime material copy must NOT recreate a missing workspace directory."""
    import shutil
    from test_public_plan_stage import _confirm_direct_quest

    runtime = _make(tmp_path / "mat-ro-copy")
    try:
        _confirm_direct_quest(runtime)
        admitted = runtime.idea_stage.start("mat-ro-copy-start")
        run = runtime.owners.agent_runtime.query_idea_stage_run(
            admitted["stage_run_request"]["request_ref"]
        )
        assert run is not None
        ctx = SemanticCallContext(
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            root_session_ref=run.root_session_ref,
            fence_ref=run.fence_ref,
            capability_binding_hash=run.runtime_binding_hash,
            root_kind="idea",
            phase="primary",
            operation_id="human_collaboration.work_materials.copy",
        )
        loc = runtime.root_workspaces.bind_runtime(ctx, create_directory=False).location
        if loc.directory.exists():
            shutil.rmtree(loc.directory)
        assert not loc.directory.exists()

        res = runtime.owners.human_collaboration.reconcile_creation_copy(
            context=ctx,
            effect_id="nonexistent-copy-1",
        )
        assert res == {"state": "absent"}
        assert not loc.directory.exists(), "Read-only reconcile must NOT mkdir missing workspace!"
    finally:
        runtime.close()


def test_codex_f05_f06_target_ref_reconcile_and_corrupt_goal_receipt(tmp_path: Path) -> None:
    """F05: human_request.open accepts target_ref when effect_id omitted; guidance.read derives delivery-read.
    F06: corrupt stored goal-evolution receipt raises InvariantViolation, not caller conflict.
    """
    from meta_research.semantic_mcp import _build_reconcile_reader
    from meta_research.semantic_owner_gateway import _effects_reconcile_input_schema

    # F05: _build_reconcile_reader derives keys when effect_id is omitted
    guid_op = SemanticOperation(
        "human_guidance.read",
        "hc",
        "read guidance",
        lambda _c, _a: {},
        {"type": "object"},
        {"type": "object"},
        access_mode="effect",
        reconciliation_operation_id="effects.reconcile",
    )
    guid_reader = _build_reconcile_reader(
        guid_op, {"delivery_ref": "deliv_123"}, None
    )
    assert guid_reader is not None
    assert guid_reader["arguments"]["effect_id"] == "delivery-read:deliv_123"

    cap_op = SemanticOperation(
        "human_request.open",
        "hc",
        "open request",
        lambda _c, _a: {},
        {"type": "object"},
        {"type": "object"},
        access_mode="effect",
        reconciliation_operation_id="effects.reconcile",
    )
    cap_reader = _build_reconcile_reader(
        cap_op, {"target_ref": "target_abc"}, None
    )
    assert cap_reader is not None
    assert cap_reader["arguments"]["effect_id"] == "cap-auth:target_abc"

    from meta_research.semantic_owner_gateway import _resolve_reconcile_effect_id

    schema = _effects_reconcile_input_schema()
    assert "target_ref" in schema["properties"]
    assert "effect_id" not in schema.get("required", [])
    assert (
        _resolve_reconcile_effect_id(
            {"operation_id": "human_request.open", "target_ref": "target_abc"}
        )
        == "cap-auth:target_abc"
    )

    # F06: corrupt stored goal-evolution receipt -> InvariantViolation (not caller conflict)
    from meta_research.owners.quest_goals import _goal_effect_key
    from test_public_plan_stage import _confirm_direct_quest

    runtime = _make(tmp_path / "goal-corrupt")
    try:
        confirmed = _confirm_direct_quest(runtime)
        quest_ref = confirmed["quest_ref"]
        eff_key = _goal_effect_key(
            quest_ref=quest_ref, run_ref="run_corrupt_1", effect_id="eff_corrupt_1"
        )
        # Insert a corrupted stored receipt row using a raw sqlite3 connection (simulating on-disk corruption)
        raw_conn = sqlite3.connect(str(runtime._database.path))
        try:
            raw_conn.execute("PRAGMA foreign_keys = OFF")
            raw_conn.execute(
                "INSERT INTO rg_goal_evolution_effects "
                "(effect_key, root_kind, run_ref, operation_ref, effect_id, "
                "command_json, command_hash, revision_ref, receipt_json, receipt_hash, created_at) "
                "VALUES (?, 'reasoning', 'run_corrupt_1', 'op_1', 'eff_corrupt_1', "
                "'{bad_json', ?, 'rev_1', '{corrupt', ?, 1.0)",
                (eff_key, "a" * 64, "b" * 64),
            )
            raw_conn.commit()
        finally:
            raw_conn.close()
        with pytest.raises(InvariantViolation) as exc_info:
            runtime.owners.research_graph.reconcile_quest_goal_evolution(
                quest_ref=quest_ref,
                run_ref="run_corrupt_1",
                effect_id="eff_corrupt_1",
            )
        assert exc_info.value.code == "invariant.violated"
        assert exc_info.value.detail_kind == "corrupt_ledger"
    finally:
        runtime.close()


def test_codex_f09_frozen_target_note_preserved_after_workspace_removal_and_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F09: Once Phase 1 freezes target_workspace_note, synchronous Phase 2 completes without
    re-checking live workspace/Fence, and exhaustion NEVER scrubs the frozen note bytes.
    """
    from test_r8_batch_c_regressions import _r8_five_run_scenario

    runtime_dir = tmp_path / "frozen-note-keep"
    runtime, _graph, handle, _manifest, _commit = _r8_five_run_scenario(runtime_dir)
    try:
        rm = runtime.owners.research_memory
        note_bytes = b"# Frozen target note content that must never be discarded\n"
        note_hash = hashlib.sha256(note_bytes).hexdigest()
        req = AssetIntakeRequest(
            source_kind="text",
            custody_mode="managed",
            display_name="research-note.md",
            media_type="text/markdown",
            content=note_bytes,
            origin_quest_ref=_graph.quest_ref,
            effect_scope_required=True,
            provenance={
                "schema_ref": "meta-research/target-workspace-note/v1",
                "producer_kind": "target_workspace",
                "target_ref": handle.target_ref,
                "target_run_ref": handle.target_run_ref,
                "workspace_ref": "ws_target_frozen",
                "relative_path": "outputs/analysis/research-note.md",
                "source_content_hash": note_hash,
                "source_locator": "target-workspace://ws_target_frozen/outputs/analysis/research-note.md",
            },
        )
        scope_calls = {"n": 0}

        def _scope_ok_once_then_fail():
            scope_calls["n"] += 1
            if scope_calls["n"] > 1:
                raise OwnerConflict("target_note_workspace_invalid")

        # Phase 1 calls effect_scope once; Phase 2 uses frozen path and NEVER calls effect_scope again!
        res = rm.submit_target_note_intake(
            req,
            idempotency_key="frozen-sync-ok-1",
            effect_scope=_scope_ok_once_then_fail,
        )
        assert res.status == "accepted"
        assert scope_calls["n"] == 1

        # Now test retry exhaustion: frozen note bytes MUST stay intact (request_payload_scrubbed == 0)
        monkeypatch.setattr(
            "meta_research.owners.research_memory.ASSET_INTAKE_FROZEN_RECOVERY_MAX_ATTEMPTS",
            1,
        )
        monkeypatch.setattr(
            rm,
            "_prepare_asset",
            lambda _doc: (_ for _ in ()).throw(OwnerConflict("asset_source_unavailable")),
        )
        exhausted = rm.submit_target_note_intake(
            req,
            idempotency_key="frozen-exhaust-preserve-1",
            effect_scope=lambda: None,
        )
        assert exhausted.status == "failed"
        assert exhausted.failure_code == "asset_intake_retry_exhausted"
        with runtime._database.read() as conn:
            row = conn.execute(
                text(
                    "SELECT request_json, request_payload_scrubbed "
                    "FROM rm_asset_intakes WHERE job_ref = :j"
                ),
                {"j": exhausted.job_ref},
            ).one()
            assert int(row.request_payload_scrubbed) == 0
            assert "content_base64" in row.request_json
    finally:
        runtime.close()


def test_codex_s05_eight_exhausted_promotions_do_not_starve_ninth_and_block_replay(
    tmp_path: Path,
) -> None:
    """S05: Eight exhausted in_progress candidate promotions must not starve a 9th ready command,
    and explicit replay of an exhausted command raises candidate_promote_recovery_exhausted.
    """
    from test_r8_batch_c_regressions import _r8_five_run_scenario

    runtime, graph, _handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "cand-starve")
    try:
        rg = runtime.owners.research_graph
        now = time.time()
        exhausted_key = "cand-exhausted-0"
        exhausted_req_hash = canonical_hash(
            {
                "commit_ref": commit.commit_ref,
                "candidate_ids": ["D1"],
                "notes": "",
                "quest_ref": graph.quest_ref,
            }
        )
        with runtime._database.fenced_write() as conn:
            for idx in range(8):
                conn.execute(
                    text(
                        "INSERT INTO rg_candidate_promote_commands "
                        "(idempotency_key, quest_ref, commit_ref, request_hash, status, result_json, recorded_at) "
                        "VALUES (:k, :q, :c, :rh, 'in_progress', :rj, :ts)"
                    ),
                    {
                        "k": f"cand-exhausted-{idx}",
                        "q": graph.quest_ref,
                        "c": commit.commit_ref,
                        "rh": exhausted_req_hash,
                        "rj": canonical_json(
                            {
                                "candidate_ids": ["D1"],
                                "notes": "",
                                "recovery_attempts": 10,
                                "recovery_exhausted": True,
                                "next_retry_at": 0.0,
                            }
                        ),
                        "ts": now - 100.0 + idx,
                    },
                )
            # 9th ready command is newer than the 8 exhausted rows
            ninth_key = "cand-ready-9"
            ninth_req_hash = canonical_hash(
                {
                    "commit_ref": commit.commit_ref,
                    "candidate_ids": ["E1"],
                    "notes": "ninth",
                    "quest_ref": graph.quest_ref,
                }
            )
            conn.execute(
                text(
                    "INSERT INTO rg_candidate_promote_commands "
                    "(idempotency_key, quest_ref, commit_ref, request_hash, status, result_json, recorded_at) "
                    "VALUES (:k, :q, :c, :rh, 'in_progress', :rj, :ts)"
                ),
                {
                    "k": ninth_key,
                    "q": graph.quest_ref,
                    "c": commit.commit_ref,
                    "rh": ninth_req_hash,
                    "rj": canonical_json({"candidate_ids": ["E1"], "notes": "ninth"}),
                    "ts": now,
                },
            )

        # Explicit replay of exhausted command must respect exhaustion
        with pytest.raises(OwnerConflict) as replay_exc:
            rg.promote_target_candidates(
                commit_ref=commit.commit_ref,
                candidate_ids=["D1"],
                quest_ref=graph.quest_ref,
                idempotency_key=exhausted_key,
                notes="",
            )
        assert replay_exc.value.code == "candidate_promote_recovery_exhausted"

        # Background recovery must skip the 8 exhausted rows in SQL and complete the 9th!
        assert rg.process_pending_candidate_promotions_once() is True
        reconciled = rg.reconcile_candidate_promote(
            idempotency_key=ninth_key, quest_ref=graph.quest_ref
        )
        assert reconciled is not None and reconciled["status"] == "applied"
    finally:
        runtime.close()


def test_codex_f11_f12_s01_s02_deepfetch_billable_api_and_mcp_turn_rotation_and_pre_receipt_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F11/F12/S01/S02:
    - Authenticated _Api pre-send ledger blocks blind resend across job_ref turn rotation.
    - Free unauthenticated _Api reads remain unaffected.
    - DeepFetch mcp_tool_call binds to stable manifest_ref (independent of job_ref turn rotation),
      commits receipt BEFORE marking external ledger completed, and treats isError=True as unknown.
    """
    from meta_research.search_sources import QuestScope, _ReadFailure

    # Part A: Authenticated _Api vs free _Api
    reg_api = SearchSourceRegistry(tmp_path / "api-sources")
    paid_form = {
        "kind": "api",
        "template": "custom",
        "name": "Paid API",
        "instructions": "",
        "contract": {
            "method": "GET",
            "endpoint": "https://paid.example/search",
            "query_parameter": "q",
            "limit_parameter": "limit",
            "fixed_parameters": {},
            "auth": {"kind": "bearer"},
            "items_path": ["items"],
            "fields": {"title": ["title"], "url": ["url"]},
            "result_kind": "paper_metadata",
        },
        "credential": {"mode": "replace", "value": "SECRET_PAID_KEY"},
    }
    free_form = {
        "kind": "api",
        "template": "custom",
        "name": "Free API",
        "instructions": "",
        "contract": {
            "method": "GET",
            "endpoint": "https://free.example/search",
            "query_parameter": "q",
            "limit_parameter": "limit",
            "fixed_parameters": {},
            "auth": {"kind": "none"},
            "items_path": ["items"],
            "fields": {"title": ["title"], "url": ["url"]},
            "result_kind": "paper_metadata",
        },
        "credential": {"mode": "clear"},
    }
    paid_src = reg_api.save(paid_form)
    free_src = reg_api.save(free_form)
    scope = QuestScope("quest-api-billable")
    reg_api.select(scope, allowed_source_ids=(paid_src["source_id"], free_src["source_id"]), expected_revision=0)
    manifest = reg_api.admit_run(run_ref="run-api-1", basis=reg_api.capture(scope), runtime_binding_hash="rt-1")
    reg_api.bind_job(manifest=manifest, job_ref="run-api-1:turn:1", external_mcp_snapshot=None)
    reg_api.bind_job(manifest=manifest, job_ref="run-api-1:turn:2", external_mcp_snapshot=None)

    http_calls: list[str] = []

    def _search_fail_paid(source, query, limit):
        http_calls.append(source.name)
        if source.name == "Paid API":
            raise _ReadFailure("upstream_timeout", connected=True)
        return ([{"title": "Free paper", "url": "https://free.example/p1", "result_kind": "paper_metadata"}], "paper_metadata")

    monkeypatch.setattr("meta_research.search_sources._search", _search_fail_paid)
    first_paid = reg_api.act(
        manifest=manifest,
        job_ref="run-api-1:turn:1",
        command={"source_id": paid_src["source_id"], "operation": "api_search", "query": "transformers", "limit": 5},
    )
    assert first_paid["receipt"]["outcome"] == "failed"
    assert http_calls == ["Paid API"]

    # Rotated turn (job_ref turn:2) with same query MUST be blocked without second HTTP call!
    second_paid = reg_api.act(
        manifest=manifest,
        job_ref="run-api-1:turn:2",
        command={"source_id": paid_src["source_id"], "operation": "api_search", "query": "transformers", "limit": 5},
    )
    assert second_paid["receipt"]["outcome"] == "failed"
    assert second_paid["receipt"]["limitation"] == "billable_api_call_unresolved"
    assert http_calls == ["Paid API"], "Paid API was dispatched twice across turn rotation!"

    # Free API can be called repeatedly without pre-send billable ledger blocking
    for turn in ("run-api-1:turn:1", "run-api-1:turn:2"):
        res_free = reg_api.act(
            manifest=manifest,
            job_ref=turn,
            command={"source_id": free_src["source_id"], "operation": "api_search", "query": "open", "limit": 5},
        )
        assert res_free["receipt"]["outcome"] == "results"
    assert http_calls.count("Free API") == 2

    # Part B: MCP call_direct via SearchSourceRegistry — transport timeout & pre-receipt crash
    # both keep ledger unresolved and block duplicate dispatch across rotated job_ref turns!
    class _CountingMcpClient:
        def __init__(self, *, timeout_on_call: bool = False) -> None:
            self.calls: list[dict[str, Any]] = []
            self.timeout_on_call = timeout_on_call

        def discover(self, _conn):
            return {
                "server_name": "paid-mcp",
                "protocol_version": "2025-06-18",
                "server_instructions": "",
                "tools": [{"name": "query_paid", "inputSchema": {"type": "object"}}],
            }

        def call(self, _conn, name, arguments):
            self.calls.append({"name": name, "arguments": arguments})
            if self.timeout_on_call:
                raise ExternalMcpClientError("timeout", stage="tools/call")
            return {"content": [{"type": "text", "text": "billed answer"}]}

    client_err = _CountingMcpClient(timeout_on_call=True)
    ext_err = ExternalMcpRuntime(tmp_path / "ext-err", client=client_err)
    reg_err = SearchSourceRegistry(tmp_path / "src-err", external_mcp=ext_err)
    mcp_form = {
        "kind": "mcp",
        "name": "Paid MCP",
        "instructions": "",
        "connection": {"mode": "replace", "value": {"transport": "stdio", "command": "python3", "arguments": ["-c", "pass"]}},
    }
    mcp_src = reg_err.save(mcp_form)
    sc_mcp = QuestScope("quest-mcp-billable")
    reg_err.select(sc_mcp, allowed_source_ids=(mcp_src["source_id"],), expected_revision=0)
    man_mcp = reg_err.admit_run(run_ref="run-mcp-1", basis=reg_err.capture(sc_mcp), runtime_binding_hash="rt-1")
    reg_err.bind_job(manifest=man_mcp, job_ref="run-mcp-1:turn:1", external_mcp_snapshot=None)
    reg_err.bind_job(manifest=man_mcp, job_ref="run-mcp-1:turn:2", external_mcp_snapshot=None)

    r1 = reg_err.act(
        manifest=man_mcp,
        job_ref="run-mcp-1:turn:1",
        command={"source_id": mcp_src["source_id"], "operation": "mcp_tool_call", "tool_name": "query_paid", "arguments": {"q": "a"}},
    )
    assert r1["receipt"]["outcome"] == "failed"
    assert len(client_err.calls) == 1
    # Rotated turn MUST NOT re-dispatch upstream after tools/call transport timeout!
    r2 = reg_err.act(
        manifest=man_mcp,
        job_ref="run-mcp-1:turn:2",
        command={"source_id": mcp_src["source_id"], "operation": "mcp_tool_call", "tool_name": "query_paid", "arguments": {"q": "a"}},
    )
    assert r2["receipt"]["outcome"] == "failed"
    assert r2["receipt"]["limitation"] == "external_mcp_billable_call_unresolved"
    assert len(client_err.calls) == 1, "Automated call_direct re-dispatched after timeout across turn rotation!"

    # Pre-receipt crash: upstream succeeds, then SearchSourceRegistry._transaction fails before receipt commits
    client_ok = _CountingMcpClient(timeout_on_call=False)
    ext_ok = ExternalMcpRuntime(tmp_path / "ext-crash", client=client_ok)
    reg_ok = SearchSourceRegistry(tmp_path / "src-crash", external_mcp=ext_ok)
    mcp_src2 = reg_ok.save(mcp_form)
    reg_ok.select(sc_mcp, allowed_source_ids=(mcp_src2["source_id"],), expected_revision=0)
    man_mcp2 = reg_ok.admit_run(run_ref="run-mcp-2", basis=reg_ok.capture(sc_mcp), runtime_binding_hash="rt-1")
    reg_ok.bind_job(manifest=man_mcp2, job_ref="run-mcp-2:turn:1", external_mcp_snapshot=None)
    reg_ok.bind_job(manifest=man_mcp2, job_ref="run-mcp-2:turn:2", external_mcp_snapshot=None)

    real_tx = reg_ok._transaction
    tx_count = {"n": 0}

    def _crash_on_receipt_tx():
        tx_count["n"] += 1
        if tx_count["n"] == 2:
            raise RuntimeError("simulated_crash_before_receipt_commit")
        return real_tx()

    monkeypatch.setattr(reg_ok, "_transaction", _crash_on_receipt_tx)
    with pytest.raises(RuntimeError, match="simulated_crash_before_receipt_commit"):
        reg_ok.act(
            manifest=man_mcp2,
            job_ref="run-mcp-2:turn:1",
            command={"source_id": mcp_src2["source_id"], "operation": "mcp_tool_call", "tool_name": "query_paid", "arguments": {"q": "crash"}},
        )
    assert len(client_ok.calls) == 1
    monkeypatch.setattr(reg_ok, "_transaction", real_tx)

    # Restarted ExternalMcpRuntime over same path + rotated job_ref MUST block duplicate billable call!
    ext_ok_restarted = ExternalMcpRuntime(tmp_path / "ext-crash", client=client_ok)
    reg_ok_restarted = SearchSourceRegistry(tmp_path / "src-crash", external_mcp=ext_ok_restarted)
    r_after = reg_ok_restarted.act(
        manifest=man_mcp2,
        job_ref="run-mcp-2:turn:2",
        command={"source_id": mcp_src2["source_id"], "operation": "mcp_tool_call", "tool_name": "query_paid", "arguments": {"q": "crash"}},
    )
    assert r_after["receipt"]["outcome"] == "failed"
    assert r_after["receipt"]["limitation"] == "external_mcp_billable_call_unresolved"
    assert len(client_ok.calls) == 1, "Pre-receipt crash allowed duplicate upstream billable dispatch!"


def test_codex_f13_f14_external_mcp_revocation_and_connect_no_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F13: Revoked grant blocked pre-send (not_sent, 0 calls) and post-send (withheld + unknown, 1 call).
    F14: PRAGMA failure inside _ExternalBillableCallLedger._connect closes the connection.
    """
    from meta_research.external_mcp import _ExternalBillableCallLedger, parse_services

    # F14: _connect closes conn on PRAGMA failure
    ledger = _ExternalBillableCallLedger(tmp_path / "ledger.sqlite3")
    closed = {"flag": False}

    class _FakeConn:
        def execute(self, sql):
            raise sqlite3.OperationalError("simulated pragma failure")

        def close(self):
            closed["flag"] = True

    monkeypatch.setattr("meta_research.external_mcp.sqlite3.connect", lambda *_a, **_kw: _FakeConn())
    with pytest.raises(sqlite3.OperationalError, match="simulated pragma failure"):
        ledger._connect()
    assert closed["flag"] is True
    monkeypatch.undo()

    # F13: Pre-send and post-send revocation with resident_token=None
    calls: list[dict[str, Any]] = []
    release_on_begin = {"access": None}
    release_on_call = {"access": None}

    class _RevokingClient:
        def discover(self, _conn):
            return {
                "server_name": "rev-svc",
                "protocol_version": "2025-06-18",
                "server_instructions": "",
                "tools": [{"name": "charge", "inputSchema": {"type": "object"}}],
            }

        def call(self, _conn, name, arguments):
            calls.append({"name": name, "arguments": arguments})
            if release_on_call["access"] is not None:
                rt.release(release_on_call["access"])
                release_on_call["access"] = None
            return {"structuredContent": {"ok": True}}

    rt = ExternalMcpRuntime(tmp_path / "ext-rev", client=_RevokingClient())
    rt.configure_endpoint("http://127.0.0.1:9999")
    svc = parse_services(
        [
            {
                "service_id": "svc1",
                "name": "Revoke Test",
                "connection": {"transport": "stdio", "command": "python3", "arguments": ["-c", "pass"]},
                "allowed_root_kinds": ["target"],
                "research_instructions": "",
            }
        ]
    )
    rt.save_config(services=svc, expected_revision=rt.read_config().revision)
    snap = rt.operation_snapshot(operation_identity="rev-op", root_kind="target", task_prompt="test")

    # Pre-send revocation while acquiring billable ledger
    access1 = rt.acquire(snap, resident_token=None)
    orig_begin = rt._billable_ledger.begin_call

    def _begin_and_revoke(**kwargs):
        res = orig_begin(**kwargs)
        if release_on_begin["access"] is not None:
            rt.release(release_on_begin["access"])
            release_on_begin["access"] = None
        return res

    monkeypatch.setattr(rt._billable_ledger, "begin_call", _begin_and_revoke)
    release_on_begin["access"] = access1
    status1, body1, _ = rt.dispatch_http(
        access1.token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": exposed_tool_name("svc1", "charge"), "arguments": {"n": 1}},
        },
    )
    assert status1 == 401
    assert calls == [], "Revoked grant dispatched pre-send!"
    monkeypatch.setattr(rt._billable_ledger, "begin_call", orig_begin)

    # Post-send revocation (resident_token=None, released during _client.call)
    access2 = rt.acquire(snap, resident_token=None)
    release_on_call["access"] = access2
    status2, body2, _ = rt.dispatch_http(
        access2.token,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": exposed_tool_name("svc1", "charge"), "arguments": {"n": 2}},
        },
    )
    assert status2 == 401
    assert len(calls) == 1
    assert body2 is not None
    assert body2["error"]["data"]["error"]["effect_status"] == "unknown"

    # Re-acquiring a fresh grant on the same operation with same arguments MUST be blocked (unknown)!
    access3 = rt.acquire(snap, resident_token=None)
    status3, body3, _ = rt.dispatch_http(
        access3.token,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": exposed_tool_name("svc1", "charge"), "arguments": {"n": 2}},
        },
    )
    assert status3 == 200
    assert body3["error"]["data"]["code"] == "external_mcp_billable_call_unresolved"
    assert len(calls) == 1


def test_codex_f15_deepfetch_worker_skips_prepare_and_defers_custody_unavailable() -> None:
    """F15: Executed run skips prepare_deepfetch_creation_basis and defers literature_snapshot_custody_unavailable."""
    from meta_research.first_question_deepfetch import FirstQuestionDeepFetchWorker

    fake_req = SimpleNamespace(
        request_ref="df_req_1",
        correlation_ref="corr_1",
        scope_hash="scope_1",
        acquisition_session_ref=None,
    )
    executed_run = SimpleNamespace(
        run_ref="df_run_1",
        status="executed",
        correlation_ref="corr_1",
    )
    failed_calls: list[tuple[str, str]] = []
    succeeded_calls: list[str] = []

    class _Auth:
        def query_next_deepfetch_request(self, excluded=()):
            return None if fake_req.request_ref in excluded else fake_req

        def prepare_deepfetch_creation_basis(self, _req):
            raise AssertionError("prepare_deepfetch_creation_basis must NOT run after AR execution!")

        def record_deepfetch_succeeded(self, req_ref, run_ref, _snap):
            succeeded_calls.append(f"{req_ref}:{run_ref}")

        def record_deepfetch_failed(self, req_ref, code, _run_ref=None, *, expected_scope_hash=None):
            failed_calls.append((req_ref, code))

    class _AR:
        def reconcile_pending_provider_cleanup(self, *_a, **_kw):
            return False

        def query_deepfetch_run(self, _req_ref):
            return executed_run

        def execute_deepfetch(self, *_a, **_kw):
            raise AssertionError("execute_deepfetch must NOT re-run!")

    rm_calls = {"n": 0}

    class _RM:
        def accept_literature_snapshot(self, _req, _run):
            rm_calls["n"] += 1
            if rm_calls["n"] == 1:
                raise OwnerConflict("literature_snapshot_custody_unavailable")
            return {"snapshot_ref": "snap_1"}

    worker = FirstQuestionDeepFetchWorker(_Auth(), _AR(), _RM(), object())
    # First tick: transient custody unavailable -> deferred, NOT permanently failed!
    assert worker.process_once() is False
    assert failed_calls == []
    assert succeeded_calls == []
    # Second tick: custody restored -> completes without re-preparing or re-executing!
    assert worker.process_once() is True
    assert failed_calls == []
    assert succeeded_calls == ["df_req_1:df_run_1"]


def test_codex_f16_f17_f18_f19_f20_h2_boundary_audit_reconcile_zero_write_and_sqlite_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F16/F17: Lone surrogate, OverflowError, RecursionError, malformed reconcile status, and
    failed inner result never escape or synthesize success; handler executes once.
    F18: Closed stderr never escapes _mark_audit_degraded.
    F19: Failed effects.reconcile writes zero audit rows to DB.
    F20: SQLAlchemy InvalidRequestError is not SQLite; suppressed __context__ is not inherited.
    """
    import io
    from sqlalchemy.exc import InvalidRequestError
    from meta_research.database import core_error_from_sqlite, extract_sqlite_ext_code, is_sqlite_exception
    from meta_research.error_audit import _mark_audit_degraded

    # F18: closed stderr must not propagate ValueError
    closed_stderr = io.StringIO()
    closed_stderr.close()
    monkeypatch.setattr(sys, "stderr", closed_stderr)
    reset_audit_health_status()
    _mark_audit_degraded("closed_stderr_probe")
    assert audit_health_status()["degraded"] is True
    monkeypatch.undo()

    # F20: non-SQLite SQLAlchemyError and suppressed context
    non_sqlite = InvalidRequestError("session is closed")
    assert is_sqlite_exception(non_sqlite) is False
    assert core_error_from_sqlite(non_sqlite) is None
    try:
        try:
            raw = sqlite3.OperationalError("database is locked")
            raw.sqlite_errorcode = 5
            raise raw
        except sqlite3.OperationalError:
            raise ValueError("independent domain error") from None
    except ValueError as suppressed_err:
        assert extract_sqlite_ext_code(suppressed_err) is None

    # F16/F17/F19: SemanticMcpGateway post-commit H2 boundary + zero DB audit write on reconcile failure
    from meta_research.feed import DurableFeed
    from meta_research.migration import upgrade_database

    audit_db_path = tmp_path / "gw-audit.sqlite3"
    upgrade_database(audit_db_path)
    audit_db = Database(audit_db_path)
    audit_store = ErrorAuditStore(audit_db, DurableFeed(audit_db))

    try:
        handler_calls = {"n": 0}
        cyclic: dict[str, Any] = {}
        cyclic["self"] = cyclic

        cases: list[tuple[str, Any, dict[str, Any], dict[str, Any]]] = [
            ("lone_surrogate", {"ok": "\ud800"}, {"type": "object"}, {"status": "accepted", "result": {"ok": "\ud800"}}),
            ("overflow_int", {"x": 10**400}, {"type": "object", "properties": {"x": {"type": "number"}}}, {"status": "accepted", "result": {"x": 10**400}}),
            ("circular_ref", cyclic, {"type": "object"}, {"status": "accepted", "result": cyclic}),
            ("recursion_error", {"trigger_recursion": True}, {"type": "object"}, {"status": "accepted", "result": {"trigger_recursion": True}}),
            ("bad_reconcile_status", {"ok": "\ud800"}, {"type": "object"}, {"status": []}),
            (
                "failed_inner_never_synthesized",
                {"ok": "\ud800"},
                {"type": "object", "properties": {"status": {"const": "accepted"}}, "required": ["status"]},
                {"status": "accepted", "result": {"status": "failed", "reason": "upstream"}},
            ),
        ]
        import meta_research.semantic_mcp as _smcp

        real_schema_problem = _smcp._schema_problem

        def _schema_problem_with_recursion(value, schema, path=()):
            if isinstance(value, dict) and value.get("trigger_recursion"):
                raise RecursionError("maximum recursion depth exceeded")
            return real_schema_problem(value, schema, path)

        monkeypatch.setattr(_smcp, "_schema_problem", _schema_problem_with_recursion)
        for name, bad_payload, out_schema, rec_payload in cases:
            handler_calls["n"] = 0

            def _write_handler(_ctx, _args, _p=bad_payload):
                handler_calls["n"] += 1
                return _p

            def _rec_handler(_ctx, _args, _r=rec_payload):
                return _r

            gw = SemanticMcpGateway(
                (
                    SemanticOperation(
                        f"test.{name}",
                        "test",
                        "test write",
                        _write_handler,
                        {"type": "object", "properties": {"effect_id": {"type": "string"}}},
                        out_schema,
                        access_mode="effect",
                        reconciliation_operation_id="effects.reconcile",
                    ),
                    SemanticOperation(
                        "effects.reconcile",
                        "test",
                        "reconcile",
                        _rec_handler,
                        {"type": "object"},
                        {"type": "object"},
                        access_mode="reconcile",
                    ),
                ),
                error_audit_store=audit_store,
            )
            ch, _ = gw.issue_channel(
                run_ref="r1",
                attempt_ref="a1",
                root_session_ref="s1",
                fence_ref="f1",
                capability_binding_hash="c" * 64,
                operation_ids=(f"test.{name}", "effects.reconcile"),
                root_kind="idea",
                phase="primary",
            )
            status_code, body = gw.dispatch(
                ch.token,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": f"test.{name}", "arguments": {"effect_id": f"eff-{name}"}},
                },
            )
            assert status_code == 200, name
            assert handler_calls["n"] == 1, f"{name}: write handler must execute once!"
            assert body["result"]["isError"] is True, f"{name}: {body}"
            err_env = body["result"]["structuredContent"]
            assert err_env["code"] == "output.invalid", f"{name}: {err_env}"
            assert err_env["effect_status"] == "applied", f"{name}: {err_env}"

        # F19: Failed effects.reconcile must write ZERO rows to durable_feed (error_audit)
        with audit_db.read() as conn:
            before_audit_count = conn.execute(
                text("SELECT COUNT(*) FROM durable_feed WHERE event_type = 'error.audit.recorded'")
            ).scalar_one()

        def _failing_reconcile(_ctx, _args):
            raise InfrastructureFailure("persistence.failed", detail_kind="busy", sqlite_ext_code=5)

        gw_rec = SemanticMcpGateway(
            (
                SemanticOperation(
                    "effects.reconcile",
                    "test",
                    "reconcile",
                    _failing_reconcile,
                    {"type": "object"},
                    {"type": "object"},
                    access_mode="reconcile",
                ),
            ),
            error_audit_store=audit_store,
        )
        ch_rec, _ = gw_rec.issue_channel(
            run_ref="r2",
            attempt_ref="a2",
            root_session_ref="s2",
            fence_ref="f2",
            capability_binding_hash="d" * 64,
            operation_ids=("effects.reconcile",),
            root_kind="idea",
            phase="primary",
        )
        sc_rec, body_rec = gw_rec.dispatch(
            ch_rec.token,
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "effects.reconcile", "arguments": {"operation_id": "x", "effect_id": "e"}},
            },
        )
        assert sc_rec == 200
        assert body_rec["result"]["isError"] is True
        assert body_rec["result"]["structuredContent"]["code"] == "persistence.failed"
        with audit_db.read() as conn:
            after_audit_count = conn.execute(
                text("SELECT COUNT(*) FROM durable_feed WHERE event_type = 'error.audit.recorded'")
            ).scalar_one()
        assert after_audit_count == before_audit_count, "Failed reconcile must not write to audit DB!"
    finally:
        audit_db.close()


def test_codex_s03_s06_production_busy_snapshot_multiprocess_and_close_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S03: Real Linux multi-process SQLITE_BUSY_SNAPSHOT (517) inside production
    SQLiteResearchMemory.verify_asset_inventory_once() rolls back, re-reads, and succeeds.
    S06: conn.close() sqlite3.Error in rotate_codex_logs_db skips rotation and preserves sqlite_ext_code.
    """
    # Part 1 (S06): conn.close() failure preserves sqlite_ext_code and skips os.replace
    codex_home = tmp_path / "codex-close-err"
    codex_home.mkdir()
    logs_db = codex_home / "logs_2.sqlite"
    with sqlite3.connect(str(logs_db)) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t (x TEXT)")
        c.execute("INSERT INTO t VALUES ('hello')")
        c.commit()

    real_connect = sqlite3.connect

    class _CloseFailProxy:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, *args, **kwargs):
            return self._inner.execute(*args, **kwargs)

        def close(self):
            self._inner.close()
            err = sqlite3.OperationalError("unable to close due to unfinalized statements")
            err.sqlite_errorcode = 5
            raise err

    monkeypatch.setattr(
        "meta_research.native_session_cleanup.sqlite3.connect",
        lambda *a, **kw: _CloseFailProxy(real_connect(*a, **kw)),
    )
    report = rotate_codex_logs_db(
        SimpleNamespace(codex_home=codex_home, root=codex_home.parent),
        dry_run=False,
        max_bytes=1,
    )
    monkeypatch.undo()
    assert len(report) == 1
    assert report[0]["action"] == "skipped"
    assert report[0]["reason"] == "codex_logs_db_locked"
    assert report[0]["sqlite_ext_code"] == 5
    assert logs_db.exists()

    # Part 2 (S03): Real multi-process SQLITE_BUSY_SNAPSHOT (517) on production Owner method
    runtime = _make(tmp_path / "prod-busy-snapshot")
    try:
        rm = runtime.owners.research_memory
        intake = rm.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="snapshot-retry.txt",
                media_type="text/plain",
                content=b"hello snapshot retry",
            ),
            idempotency_key="snap-retry-asset-1",
        )
        assert intake.status == "accepted" and intake.asset is not None
        version_ref = intake.asset.version_ref
        with runtime._database.fenced_write() as conn:
            conn.execute(
                text(
                    "UPDATE rm_asset_verification_observations "
                    "SET next_verify_at = 0.0 WHERE version_ref = :v"
                ),
                {"v": version_ref},
            )

        # Wrap run_write_with_snapshot_retry's operation so on attempt 1, right AFTER the SELECT
        # opens a deferred WAL read snapshot and BEFORE the UPDATE, a real child OS process commits
        # a write to the same SQLite file -> SQLite C library raises genuine SQLITE_BUSY_SNAPSHOT (517)!
        real_runner = runtime._database.run_write_with_snapshot_retry
        observed_ext_codes: list[int | None] = []
        child_fired = {"done": False}
        db_path = str(runtime._database.path)

        def _instrumented_runner(operation, *, max_attempts=3):
            def _wrapped_op(conn):
                if not child_fired["done"]:
                    child_fired["done"] = True
                    # Start deferred read snapshot on this connection first
                    conn.execute(
                        text(
                            "SELECT next_verify_at FROM rm_asset_verification_observations "
                            "WHERE version_ref = :v"
                        ),
                        {"v": version_ref},
                    ).first()
                    # Concurrent OS process commits a write to advance WAL while our snapshot is open
                    script = (
                        "import sqlite3, sys; "
                        "c = sqlite3.connect(sys.argv[1], timeout=5.0); "
                        "c.execute(\"UPDATE research_memory_state SET revision = revision + 1 WHERE singleton = 'owner'\"); "
                        "c.commit(); c.close()"
                    )
                    subprocess.run([sys.executable, "-c", script, db_path], check=True)
                try:
                    return operation(conn)
                except OperationalError as err:
                    from meta_research.database import extract_sqlite_ext_code

                    observed_ext_codes.append(extract_sqlite_ext_code(err))
                    raise

            return real_runner(_wrapped_op, max_attempts=max_attempts)

        monkeypatch.setattr(runtime._database, "run_write_with_snapshot_retry", _instrumented_runner)
        assert rm.verify_asset_inventory_once() is True
        assert 517 in observed_ext_codes, f"Expected real SQLITE_BUSY_SNAPSHOT (517), got {observed_ext_codes}"
    finally:
        runtime.close()




