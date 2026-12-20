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
