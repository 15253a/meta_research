"""Before/After contract tests for r9 Ticket #09 Bundle 8-key dispatch, closure, and system stop."""
from __future__ import annotations

import json
import pytest

from meta_research.local_fault_predicate import SYSTEM_STOP_INBOX_DISPATCH_ENABLED


def test_system_stop_inbox_dispatch_enabled() -> None:
    assert SYSTEM_STOP_INBOX_DISPATCH_ENABLED is True


def test_idea_skill_accepts_non_canonical_json_object_string() -> None:
    from meta_research.idea_skill import _decode_canonical_json_object

    pretty = '{\n  "b": 2,\n  "a": 1\n}'
    decoded = _decode_canonical_json_object(pretty)
    assert decoded == {"a": 1, "b": 2}


def test_bundle_target_spec_8_keys_accepts_dataset_and_m1_rejects_routes_and_dataset_version() -> None:
    from meta_research.bundle_target_contract import (
        BUNDLE_TARGET_SPEC_KEYS,
        BundleTargetContractError,
        validate_bundle_target_spec_8,
    )

    assert BUNDLE_TARGET_SPEC_KEYS == frozenset({
        "label",
        "brief_keys",
        "depends_on",
        "input_refs",
        "reference_baseline_refs",
        "risk_class",
        "evaluation_protocol",
        "guidance",
    })

    valid = {
        "label": "train-baseline",
        "brief_keys": ["B1"],
        "depends_on": [],
        "input_refs": ["dataset_abc123", "M1", "environment_env1", "content_selection_0123456789ab"],
        "reference_baseline_refs": ["baseline_b0"],
        "risk_class": "normal",
        "evaluation_protocol": "Check validation loss on holdout split.",
        "guidance": "Keep learning rate fixed and record logs.",
    }
    normalized = validate_bundle_target_spec_8(valid)
    assert normalized["label"] == "train-baseline"
    assert normalized["input_refs"] == valid["input_refs"]

    with_routes = {**valid, "routes": [{"route_ref": "r1"}]}
    with pytest.raises(BundleTargetContractError):
        validate_bundle_target_spec_8(with_routes)

    with_old_ds = {**valid, "input_refs": ["dataset_" + "version_old123"]}
    with pytest.raises(BundleTargetContractError) as exc:
        validate_bundle_target_spec_8(with_old_ds)
    assert "dataset_" in str(exc.value)


def test_bundle_report_6_fields_and_brief_reports_rules_never_infer_from_committed() -> None:
    from meta_research.bundle_protocol import (
        BUNDLE_REPORT_PUBLIC_KEYS,
        BundleProtocolError,
        build_bundle_report_6,
        validate_brief_reports,
    )

    assert BUNDLE_REPORT_PUBLIC_KEYS == frozenset({
        "bundle_report_ref",
        "formal_plan_ref",
        "target_outcomes",
        "brief_reports",
        "notes",
        "escalation",
    })

    # All targets committed, yet Bundle Agent marks execution="partial" with note -> MUST be allowed!
    validate_brief_reports(
        brief_reports=[
            {"brief_key": "B1", "execution": "partial", "note": "Need larger seed sweep."},
        ],
        plan_brief_keys=["B1"],
        executed_brief_keys={"B1"},
    )

    # Zero-execution brief cannot claim "partial" or "full".
    with pytest.raises(BundleProtocolError):
        validate_brief_reports(
            brief_reports=[
                {"brief_key": "B1", "execution": "partial", "note": "Claimed partial with zero runs."},
            ],
            plan_brief_keys=["B1"],
            executed_brief_keys=set(),
        )

    # Non-full execution requires non-empty note.
    with pytest.raises(BundleProtocolError):
        validate_brief_reports(
            brief_reports=[
                {"brief_key": "B1", "execution": "none", "note": "   "},
            ],
            plan_brief_keys=["B1"],
            executed_brief_keys=set(),
        )

    # Exact 6 keys and >12 target outcomes are NOT truncated!
    outcomes = [{"target_ref": f"target_{i}", "status": "committed"} for i in range(15)]
    report = build_bundle_report_6(
        bundle_report_ref="bundle_report_001",
        formal_plan_ref="formal_plan_001",
        target_outcomes=outcomes,
        brief_reports=[{"brief_key": "B1", "execution": "full", "note": ""}],
        notes="Closed after 15 targets.",
        escalation=None,
    )
    assert set(report) == BUNDLE_REPORT_PUBLIC_KEYS
    assert len(report["target_outcomes"]) == 15
    assert report["escalation"] is None


def test_rolling_operation_identity_uses_only_stable_4_keys() -> None:
    from types import SimpleNamespace
    from meta_research.bundle_skill import _rolling_operation_identity

    req_a = SimpleNamespace(
        stage_request_ref="stage_req_1",
        run_ref="run_1",
        root_session_ref="root_1",
        graph_ref="graph_1",
        attempt_ref="attempt_A",
        fence_ref="fence_A",
        native_replacement_context_hash="1" * 64,
        context_pack_hash="2" * 64,
    )
    req_b = SimpleNamespace(
        stage_request_ref="stage_req_1",
        run_ref="run_1",
        root_session_ref="root_1",
        graph_ref="graph_1",
        attempt_ref="attempt_B",
        fence_ref="fence_B",
        native_replacement_context_hash="3" * 64,
        context_pack_hash="4" * 64,
    )
    id_a = _rolling_operation_identity(req_a)
    id_b = _rolling_operation_identity(req_b)
    assert id_a == id_b
    assert set(id_a) == {"stage_request_ref", "run_ref", "root_session_ref", "graph_ref"}


def test_live_bundle_schemas_use_unified_two_action_eight_key_contract() -> None:
    from meta_research.bundle_skill import _bundle_action_schema, _target_batch_schema, _target_plan_envelope_schema

    primary_schema = _target_plan_envelope_schema(None)  # type: ignore[arg-type]
    rolling_schema = _target_batch_schema(None)  # type: ignore[arg-type]
    canonical = _bundle_action_schema()
    assert primary_schema == canonical
    assert rolling_schema == canonical
    assert canonical["properties"]["action"]["enum"] == ["propose_targets", "close_bundle"]
    target_items = canonical["properties"]["targets"]["anyOf"][0]["items"]
    assert set(target_items["required"]) == {
        "label",
        "brief_keys",
        "depends_on",
        "input_refs",
        "reference_baseline_refs",
        "risk_class",
        "evaluation_protocol",
        "guidance",
    }
    assert "routes" not in target_items["properties"]


def test_assemble_bundle_primary_handles_8_key_propose_and_zero_dispatch_close() -> None:
    from meta_research.bundle_contract import validate_target_plan
    from meta_research.bundle_output_assembly import assemble_bundle_primary
    from meta_research.bundle_target_contract import PLAN_DOCUMENT_SCHEMA_REF

    plan_doc = {
        "schema_ref": PLAN_DOCUMENT_SCHEMA_REF,
        "kind": "PlanDocument",
        "bundle_disposition": "work_required",
        "gap_set": ["gap_1"],
        "work_briefs": [
            {
                "key": "B1",
                "obligation_keys": ["gap_1"],
                "goal": "Verify baseline",
                "design_and_constraints": "Keep fixed.",
                "idea_refs": [],
            }
        ],
    }
    proposed = assemble_bundle_primary(
        {
            "action": "propose_targets",
            "targets": [
                {
                    "label": "t1",
                    "brief_keys": ["B1"],
                    "depends_on": [],
                    "input_refs": ["dataset_1", "M1"],
                    "reference_baseline_refs": [],
                    "risk_class": "normal",
                    "evaluation_protocol": "Report holdout accuracy.",
                    "guidance": "Run once.",
                }
            ],
            "brief_reports": None,
            "notes": "Start t1.",
            "escalation": None,
        },
        plan_doc,
        formal_plan_ref="formal_plan_1",
        context_pack_ref="ctx_1",
        context_pack_hash="a" * 64,
    )
    assert "target_plan" in proposed
    cand = proposed["target_plan"]["initial_strategy_update"]["candidates"][0]
    assert cand["candidate"]["local_label"] == "t1"
    assert cand["candidate"]["direct_accepted_input_asset_refs"] == ["dataset_1", "M1"]
    digest = validate_target_plan(
        proposed["target_plan"],
        formal_plan_ref="formal_plan_1",
        context_pack_ref="ctx_1",
        context_pack_hash="a" * 64,
        plan_document=plan_doc,
    )
    assert isinstance(digest, str) and len(digest) == 64

    closed = assemble_bundle_primary(
        {
            "action": "close_bundle",
            "targets": None,
            "brief_reports": [{"brief_key": "B1", "execution": "none", "note": "Blocked before start."}],
            "notes": "Closing without dispatch.",
            "escalation": None,
        },
        plan_doc,
    )
    assert closed["action"] == "close_bundle"
    assert closed["targets"] == []
    assert closed["brief_reports"][0]["execution"] == "none"


def test_system_stop_technical_blocker_handoff_validates_and_short_ref_imported() -> None:
    import meta_research.owners.agent_runtime as ar_mod
    from meta_research.bundle_protocol import (
        ReceiptProof,
        TargetRunHandoff,
        TechnicalBlocker,
        validate_target_run_handoff,
    )

    assert callable(getattr(ar_mod, "short_ref_from_hash", None))
    blocker = TechnicalBlocker(
        target_ref="target_1",
        target_run_ref="system_blocker_abc",
        execution_attempt_ref="system_blocker_abc",
        execution_fence_ref="system_blocker_abc",
        blocker_ref="system_blocker_abc",
        blocker_receipt=ReceiptProof(
            receipt_ref="system_blocker_receipt_abc",
            subject_ref="system_blocker_abc",
            verified=True,
            currentness_known=True,
            current=True,
        ),
        reason="Local disk quota exhausted.",
        recovery_ready=False,
        bundle_decision_required=True,
        origin="system",
    )
    handoff = TargetRunHandoff(
        handle_history=(),
        code_review_preflights=(),
        stop_decisions=(),
        recovered_blockers=(),
        recovery_evidence_refs=(),
        terminal=blocker,
    )
    digest = validate_target_run_handoff(handoff)
    assert isinstance(digest, str) and len(digest) == 64

