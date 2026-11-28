"""Wave 2C regression & acceptance tests: D4 multi-cell Targets, D6 evidence auto-backfill, and SKILL slimming."""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from meta_research.bundle_completion import (
    build_report,
    result_sets,
    verify_accepted_closure,
    verify_candidate,
    verify_completion_cells,
)
from meta_research.bundle_protocol import (
    AcceptedMeasurementClosure,
    BundleProtocolError,
    ExperimentBrief,
    canonical_projection_bytes,
    projection_plain_value,
    validate_closed_bundle_projection,
)
from meta_research.bundle_contract import TARGET_PLAN_SCHEMA_REF, validate_target_plan
from meta_research.bundle_skill import _formal_target_candidate_schema, _schema_template_request as _bundle_template_request
from meta_research.bundle_target_contract import (
    BundleTargetContractError,
    apply_strategy_update,
    build_normalized_completion_contract,
    formal_target_candidate_from_dict,
    normalized_completion_contract_to_dict,
    rolling_strategy_state_from_dict,
    rolling_strategy_state_to_dict,
    start_rolling_strategy,
    strategy_update_from_dict,
)
from meta_research.owners.agent_runtime import (
    _stored_bundle_record,
    _validate_persisted_target_terminal,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.research_graph import TARGET_COMMIT_RECEIPT_KIND, _receipt_hash
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.owners.target_run_runtime import _decode_stored_record
from meta_research.plan_contract import PlanContractError
from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings
from meta_research.plan_skill import (
    CodexPlanSkillAdapter,
    PlanSkillContractError,
    PlanSkillDraft,
    PlanSkillUnavailable,
    _plan_document_schema,
    _with_derived_answer_contract_hash,
)
from meta_research.target_commit_evidence import target_adoption_binding
from meta_research.target_execution_contract import main as check_result_main
from meta_research.target_run_finalizer import TargetRunFinalizer


REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# D4: Multi-cell single Target tests
# ---------------------------------------------------------------------------


def test_d4_multi_cell_target_contract_and_rolling_strategy_accepts_multiple_cells_and_keeps_invariants() -> None:
    from test_bundle_target_contract import _candidate, _contract, _plan, _update

    plan, contract = _contract()
    multi = _candidate(contract, "target-ab", "cell-a")
    multi["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-b"]

    parsed = formal_target_candidate_from_dict(multi, completion_contract=contract)
    assert parsed.candidate.measurement_unit_keys == ("cell-a", "cell-b")
    assert parsed.measurement_contract.measurement_unit_key == "cell-a"

    # Schema allows >= 1 measurement_unit_keys (no maxItems: 1).
    candidate_schema = _formal_target_candidate_schema(_bundle_template_request())["properties"]["candidate"]
    cells_schema = candidate_schema["properties"]["measurement_unit_keys"]
    assert cells_schema.get("minItems") == 1
    assert cells_schema.get("maxItems") is None or cells_schema["maxItems"] > 1

    # Rolling strategy completes cleanly with 1 multi-cell Target covering both required cells of experiment-a.
    state = start_rolling_strategy(contract)
    update = strategy_update_from_dict(
        _update(1, [multi], complete=True),
        completion_contract=contract,
    )
    completed = apply_strategy_update(state, update, completion_contract=contract)
    assert completed.strategy.strategy_complete is True
    assert completed.candidates[0].candidate.measurement_unit_keys == ("cell-a", "cell-b")

    # validate_target_plan + rolling_strategy_state round-trip accept a multi-cell initial strategy.
    state_dict = rolling_strategy_state_to_dict(completed, completion_contract=contract)
    reparsed_state = rolling_strategy_state_from_dict(state_dict, completion_contract=contract)
    assert reparsed_state == completed

    target_plan = {
        "schema_ref": TARGET_PLAN_SCHEMA_REF,
        "kind": "TargetPlan",
        "formal_plan_ref": "formal_plan:d4-test",
        "context_pack_ref": "context_pack:d4-test",
        "completion_contract": normalized_completion_contract_to_dict(contract),
        "initial_strategy_update": _update(1, [multi], complete=True),
        "source_bindings": {
            "formal_plan_ref": "formal_plan:d4-test",
            "plan_document_hash": contract.plan_document_hash,
            "context_pack_ref": "context_pack:d4-test",
            "context_pack_hash": "0" * 64,
        },
        "notes": "Single script produces both cell-a and cell-b.",
    }
    plan_hash = validate_target_plan(
        target_plan,
        formal_plan_ref="formal_plan:d4-test",
        context_pack_ref="context_pack:d4-test",
        context_pack_hash="0" * 64,
        plan_document=plan,
    )
    assert len(plan_hash) == 64

    # Multi-experiment candidate covering distinct required cells from two experiments.
    two_exp_plan = _plan(second_experiment=True)
    two_exp_contract = build_normalized_completion_contract(
        two_exp_plan,
        (
            {
                "experiment_key": "experiment-a",
                "held_fixed_slots": ["shared-model"],
                "required_measurement_unit_keys": ["cell-a"],
            },
            {
                "experiment_key": "experiment-b",
                "held_fixed_slots": ["shared-model"],
                "required_measurement_unit_keys": ["cell-c"],
            },
        ),
    )
    joint = _candidate(
        two_exp_contract,
        "target-joint",
        "cell-a",
        experiment_keys=("experiment-a", "experiment-b"),
    )
    joint["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-c"]
    joint_update = strategy_update_from_dict(
        _update(1, [joint], complete=True),
        completion_contract=two_exp_contract,
    )
    joint_state = apply_strategy_update(
        start_rolling_strategy(two_exp_contract),
        joint_update,
        completion_contract=two_exp_contract,
    )
    assert joint_state.strategy.strategy_complete is True

    # Invariant 1: Empty measurement_unit_keys still rejected.
    empty = copy.deepcopy(multi)
    empty["candidate"]["measurement_unit_keys"] = []
    with pytest.raises(BundleTargetContractError):
        formal_target_candidate_from_dict(empty, completion_contract=contract)

    # Invariant 2: Duplicate cell within same candidate still rejected.
    dup_inner = copy.deepcopy(multi)
    dup_inner["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-a"]
    with pytest.raises(BundleTargetContractError):
        formal_target_candidate_from_dict(dup_inner, completion_contract=contract)

    # Invariant 3: Unrequired cell still rejected.
    unrequired = copy.deepcopy(multi)
    unrequired["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-not-in-brief"]
    with pytest.raises(BundleTargetContractError, match="candidate_measurement_cell_not_required"):
        formal_target_candidate_from_dict(unrequired, completion_contract=contract)

    # Invariant 4: Experiment with zero covered cells in a multi-experiment candidate still rejected.
    uncovered_exp = _candidate(
        two_exp_contract,
        "target-uncovered-exp",
        "cell-a",
        experiment_keys=("experiment-a", "experiment-b"),
    )
    uncovered_exp["candidate"]["measurement_unit_keys"] = ["cell-a"]
    with pytest.raises(BundleTargetContractError, match="candidate_measurement_cell_not_required"):
        formal_target_candidate_from_dict(uncovered_exp, completion_contract=two_exp_contract)

    # Invariant 5: Same cell appearing in two different Targets still strictly rejected.
    three_cell_contract = build_normalized_completion_contract(
        plan,
        (
            {
                "experiment_key": "experiment-a",
                "held_fixed_slots": ["shared-model"],
                "required_measurement_unit_keys": ["cell-a", "cell-b", "cell-c"],
            },
        ),
    )
    t1 = _candidate(three_cell_contract, "target-1", "cell-a")
    t1["candidate"]["measurement_unit_keys"] = ["cell-a", "cell-b"]
    t2 = _candidate(three_cell_contract, "target-2", "cell-b")
    t2["candidate"]["measurement_unit_keys"] = ["cell-b", "cell-c"]
    overlap_update = strategy_update_from_dict(
        _update(1, [t1, t2], complete=False),
        completion_contract=three_cell_contract,
    )
    with pytest.raises(BundleTargetContractError, match="measurement_cell_appears_in_two_targets"):
        apply_strategy_update(
            start_rolling_strategy(three_cell_contract),
            overlap_update,
            completion_contract=three_cell_contract,
        )

    # Invariant 6: strategy_complete=True still fails if any required cell is missing.
    incomplete_update = strategy_update_from_dict(
        _update(1, [t1], complete=True),
        completion_contract=three_cell_contract,
    )
    with pytest.raises(BundleTargetContractError, match="completed_strategy_cell_coverage_invalid"):
        apply_strategy_update(
            start_rolling_strategy(three_cell_contract),
            incomplete_update,
            completion_contract=three_cell_contract,
        )


def test_d4_bundle_completion_multi_cell_closure_realizes_all_covered_cells_and_preserves_wire_compat() -> None:
    from test_bundle_completion_contract import _candidate, _closure, _plan

    request, plan = _plan({"experiment-a": ("cell-a", "cell-b")})
    briefs = {brief.experiment_key: brief for brief in plan.briefs}
    candidate = _candidate("target-ab", ("experiment-a",), ("cell-a", "cell-b"))

    assert verify_candidate(candidate, briefs) == {"shared-model": "implementation-shared"}
    verify_completion_cells(plan, {"target-ab": candidate})

    # Duplicate cell across two targets still rejected in bundle_completion.
    t_dup = _candidate("target-b", ("experiment-a",), ("cell-b",))
    with pytest.raises(BundleProtocolError, match="appears in two Targets"):
        verify_completion_cells(plan, {"target-ab": candidate, "target-b": t_dup})

    # Single-cell closure preserves byte-for-byte wire compat (omits empty measurement_unit_keys).
    single_closure = _closure("target-a", ("experiment-a",), "cell-a")
    assert "measurement_unit_keys" not in projection_plain_value(single_closure)
    single_digest = validate_closed_bundle_projection(single_closure)
    single_doc = canonical_projection_bytes(single_closure).decode("utf-8")
    assert _stored_bundle_record(single_doc, single_digest, AcceptedMeasurementClosure, "invalid") == single_closure
    assert _decode_stored_record(single_doc, single_digest, AcceptedMeasurementClosure) == single_closure

    # Non-canonical 1-element measurement_unit_keys on a single-cell closure must fail closed.
    non_canonical_single = replace(single_closure, measurement_unit_keys=("cell-a",))
    with pytest.raises(
        BundleProtocolError,
        match="single-cell measurement closure must omit measurement_unit_keys",
    ):
        verify_accepted_closure(non_canonical_single, briefs)

    # Multi-cell closure realizes both cell-a and cell-b, builds realized report, and roundtrips cleanly.
    multi_closure = replace(
        single_closure,
        target_ref="target-ab",
        measurement_unit_keys=("cell-a", "cell-b"),
    )
    verify_accepted_closure(multi_closure, briefs)
    assert result_sets(plan, {"target-ab": multi_closure}) == (("experiment-a",), ())
    report = build_report("realized", request, plan, {"target-ab": multi_closure})
    assert report.disposition == "realized"
    assert report.realized_experiment_keys == ("experiment-a",)
    assert report.remaining_experiment_keys == ()

    multi_digest = validate_closed_bundle_projection(multi_closure)
    multi_doc = canonical_projection_bytes(multi_closure).decode("utf-8")
    assert _stored_bundle_record(multi_doc, multi_digest, AcceptedMeasurementClosure, "invalid") == multi_closure
    assert _decode_stored_record(multi_doc, multi_digest, AcceptedMeasurementClosure) == multi_closure


def test_d4_end_to_end_multi_cell_target_graph_check_result_finalizer_and_target_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from test_target_launch_admission import _ready_launch
    from test_target_root_finalizer import (
        _CurrentBindingBundleSkill,
        _EvidenceReader,
        _current_bundle_runtime,
        _root_finalizer_fixture,
    )

    class _MultiCellBundleSkill(_CurrentBindingBundleSkill):
        def _target_plan(self, request):
            plan = super()._target_plan(request)
            exp = plan["completion_contract"]["experiments"][0]
            exp["brief"]["required_measurement_unit_keys"] = ["cell:primary", "cell:secondary"]
            cand = plan["initial_strategy_update"]["candidates"][0]
            cand["candidate"]["measurement_unit_keys"] = ["cell:primary", "cell:secondary"]
            cand["measurement_contract"]["measurement_unit_key"] = "cell:primary"
            plan["initial_strategy_update"]["strategy_complete"] = True
            return plan

    runtime = _current_bundle_runtime(tmp_path / "d4-e2e", bundle_skill=_MultiCellBundleSkill())
    try:
        ready = _ready_launch(runtime)
        runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(
            tmp_path / "d4-e2e-unused",
            runtime=runtime,
            ready=ready,
        )
        # Verify Target candidate in RG carries both cells.
        projection = runtime.owners.research_graph.query_target_candidate_projection(target_ref=handle.target_ref)
        assert projection is not None
        assert projection.candidate.measurement_unit_keys == ("cell:primary", "cell:secondary")
        assert authority.measurement_unit_key == "cell:primary"

        # Write a multi-run outputs/result.json covering both metrics/cells and validate via --check-result.
        required_keys = list(authority.measurement_contract.protocol_version.required_metric_keys)
        metrics_1 = {key: 0.91 + 0.01 * idx for idx, key in enumerate(required_keys)}
        metrics_2 = {key: 0.85 + 0.01 * idx for idx, key in enumerate(required_keys)}
        result_path = workspace / "outputs" / "result.json"
        result_doc = json.loads(result_path.read_text(encoding="utf-8"))
        result_doc["metrics"] = metrics_1
        result_doc["formal_runs"] = [
            {
                "run_key": "cell-primary-run",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": result_doc["formal_runs"][0]["checkpoint_paths"],
                "evaluations": [{"attempt_key": "eval-primary", "metrics": metrics_1, "artifact_paths": []}],
            },
            {
                "run_key": "cell-secondary-run",
                "artifact_paths": ["logs/train.log"],
                "checkpoint_paths": [],
                "evaluations": [{"attempt_key": "eval-secondary", "metrics": metrics_2, "artifact_paths": []}],
            },
        ]
        result_path.write_text(canonical_json(result_doc), encoding="utf-8")

        monkeypatch.chdir(workspace)
        proto_arg = canonical_json({
            "protocol_version_ref": authority.identities.protocol_version_ref,
            "result_schema_ref": authority.measurement_contract.result_schema_ref,
            "required_metric_keys": required_keys,
            "optional_metric_keys": list(authority.measurement_contract.protocol_version.optional_metric_keys),
        })
        assert check_result_main(["--check-result", proto_arg]) == 0
        check_out = json.loads(capsys.readouterr().out)
        assert check_out["status"] == "keys_match"

        # Finalize through real RM + real RG accept_target_commit_from_root_completion.
        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        )
        outcome = finalizer.finalize(handle=handle, evidence=evidence)
        assert outcome.status == "completed", outcome
        assert outcome.target_commit_ref is not None

        runtime.owners.agent_runtime.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=outcome.completion_ref,
            target_commit_ref=outcome.target_commit_ref,
        )
        transition = runtime.owners.research_graph.query_target_root_commit_transition(handle.target_ref)
        assert transition is not None
        terminal = transition.canonical_terminal
        assert isinstance(terminal, AcceptedMeasurementClosure)
        assert terminal.measurement_unit_key == "cell:primary"
        assert terminal.measurement_unit_keys == ("cell:primary", "cell:secondary")

        # FormalPlan projection realizes the multi-cell experiment from this single TargetCommit!
        plan_proj = runtime.owners.research_graph.query_target_formal_plan_projection(graph_ref=authority.graph_ref)
        assert plan_proj is not None
        realized, remaining = result_sets(plan_proj.formal_plan, {handle.target_ref: terminal})
        assert len(realized) == 1 and remaining == ()

        # Advance real BundleStageWorker to realized StageCommit via AgentRuntime.accept_bundle_report!
        for _ in range(12):
            if runtime.bundle_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.bundle_stage.process_once()
        bundle_current = runtime.bundle_stage.query_current()
        bundle_commit = bundle_current["stage_commit"]
        assert bundle_commit is not None
        assert bundle_commit["disposition"] == "completed"
        assert bundle_commit["outcome_kind"] == "BundleReport"
        assert bundle_current["bundle_report"]["disposition"] == "realized"

        # Verify real SQLite TargetCommitEvidenceCatalog ref-only backfill & cross-Quest isolation.
        graph_record = runtime.owners.research_graph.query_target_graph(
            bundle_current["stage_run_request"]["request_ref"]
        )
        assert graph_record is not None
        _, real_catalog = runtime.owners.research_graph.query_plan_evidence_page(
            quest_ref=graph_record.quest_ref,
        )
        assert real_catalog
        real_ev_ref = str(real_catalog[0]["evidence_ref"])
        assembled_real = assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": real_ev_ref}]}},
            research_graph=runtime.owners.research_graph,
            quest_ref=graph_record.quest_ref,
        )
        assert assembled_real["source_bindings"]["selected_evidence_bindings"][0]["source_kind"] == "TargetCommit"
        assert assembled_real["source_bindings"]["selected_evidence_bindings"][0]["source_ref"] == outcome.target_commit_ref
        with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
            assemble_plan_selected_evidence_bindings(
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": real_ev_ref}]}},
                research_graph=runtime.owners.research_graph,
                quest_ref="quest_foreign_other",
            )
    finally:
        runtime.close()


def test_d4_rg_root_commit_transition_binds_terminal_measurement_unit_keys_to_target_spec(
    tmp_path: Path,
) -> None:
    from sqlalchemy import text
    from test_target_launch_admission import _ready_launch
    from test_target_root_finalizer import (
        _CurrentBindingBundleSkill,
        _EvidenceReader,
        _current_bundle_runtime,
        _root_finalizer_fixture,
    )

    def _tamper_terminal_unit_keys(
        runtime, *, target_ref: str, original_terminal: AcceptedMeasurementClosure, unit_keys: tuple[str, ...],
    ) -> None:
        tampered_terminal = replace(original_terminal, measurement_unit_keys=unit_keys)
        tampered_json = canonical_projection_bytes(tampered_terminal).decode("utf-8")
        tampered_hash = validate_closed_bundle_projection(tampered_terminal)
        with runtime.owners.research_graph._database.fenced_write() as connection:
            commit_row = connection.execute(
                text("SELECT * FROM rg_target_commits WHERE target_ref = :target_ref"),
                {"target_ref": target_ref},
            ).first()
            assert commit_row is not None
            closure = json.loads(commit_row.closure_json)
            closure["accepted_measurement"] = projection_plain_value(tampered_terminal)
            closure_json = canonical_json(closure)
            closure_hash = canonical_hash(closure)
            receipt_hash = _receipt_hash(
                TARGET_COMMIT_RECEIPT_KIND,
                commit_row.commit_ref,
                {
                    "target_ref": commit_row.target_ref,
                    "target_run_ref": commit_row.target_run_ref,
                    "evaluation_attempt_ref": commit_row.evaluation_attempt_ref,
                    "target_spec_hash": commit_row.target_spec_hash,
                    "closure_hash": closure_hash,
                    "result_disposition": commit_row.result_disposition,
                },
            )
            connection.execute(
                text(
                    "UPDATE rg_target_root_measurements "
                    "SET accepted_measurement_json = :am_json, accepted_measurement_hash = :am_hash "
                    "WHERE target_ref = :target_ref"
                ),
                {"am_json": tampered_json, "am_hash": tampered_hash, "target_ref": target_ref},
            )
            connection.execute(
                text(
                    "UPDATE rg_target_commits "
                    "SET closure_json = :c_json, closure_hash = :c_hash, receipt_hash = :r_hash "
                    "WHERE target_ref = :target_ref"
                ),
                {"c_json": closure_json, "c_hash": closure_hash, "r_hash": receipt_hash, "target_ref": target_ref},
            )

    class _MultiCellBundleSkill(_CurrentBindingBundleSkill):
        def _target_plan(self, request):
            plan = super()._target_plan(request)
            exp = plan["completion_contract"]["experiments"][0]
            exp["brief"]["required_measurement_unit_keys"] = ["cell:primary", "cell:secondary"]
            cand = plan["initial_strategy_update"]["candidates"][0]
            cand["candidate"]["measurement_unit_keys"] = ["cell:primary", "cell:secondary"]
            cand["measurement_contract"]["measurement_unit_key"] = "cell:primary"
            plan["initial_strategy_update"]["strategy_complete"] = True
            return plan

    # Case A & B: Multi-cell Target rejects extra cell AND silently dropped ().
    multi_rt = _current_bundle_runtime(tmp_path / "d4-rg-tamper-multi", bundle_skill=_MultiCellBundleSkill())
    try:
        ready = _ready_launch(multi_rt)
        multi_rt, lifecycle, memory, _authority, handle, _ws, evidence = _root_finalizer_fixture(
            tmp_path / "d4-rg-tamper-multi-unused", runtime=multi_rt, ready=ready,
        )
        outcome = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=multi_rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=multi_rt.owners.research_graph,
            graph_authority=multi_rt.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert outcome.status == "completed"
        baseline = multi_rt.owners.research_graph._query_target_root_commit_transition(handle.target_ref)
        assert baseline is not None
        assert baseline.canonical_terminal.measurement_unit_keys == ("cell:primary", "cell:secondary")

        # Extra unrequested cell must fail closed.
        _tamper_terminal_unit_keys(
            multi_rt,
            target_ref=handle.target_ref,
            original_terminal=baseline.canonical_terminal,
            unit_keys=("cell:primary", "cell:secondary", "cell:extra"),
        )
        with pytest.raises(OwnerConflict, match="target_root_commit_transition_invalid"):
            multi_rt.owners.research_graph._query_target_root_commit_transition(handle.target_ref)

        # Silently dropped () on a multi-cell Target must fail closed.
        _tamper_terminal_unit_keys(
            multi_rt,
            target_ref=handle.target_ref,
            original_terminal=baseline.canonical_terminal,
            unit_keys=(),
        )
        with pytest.raises(OwnerConflict, match="target_root_commit_transition_invalid"):
            multi_rt.owners.research_graph._query_target_root_commit_transition(handle.target_ref)
    finally:
        multi_rt.close()

    # Case C: Single-cell Target rejects non-canonical 1-element (cell,).
    single_rt = _current_bundle_runtime(tmp_path / "d4-rg-tamper-single", bundle_skill=_CurrentBindingBundleSkill())
    try:
        ready = _ready_launch(single_rt)
        single_rt, lifecycle, memory, _authority, handle, _ws, evidence = _root_finalizer_fixture(
            tmp_path / "d4-rg-tamper-single-unused", runtime=single_rt, ready=ready,
        )
        outcome = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=single_rt.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=single_rt.owners.research_graph,
            graph_authority=single_rt.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert outcome.status == "completed"
        baseline = single_rt.owners.research_graph._query_target_root_commit_transition(handle.target_ref)
        assert baseline is not None
        assert baseline.canonical_terminal.measurement_unit_keys == ()
        primary_cell = baseline.canonical_terminal.measurement_unit_key

        _tamper_terminal_unit_keys(
            single_rt,
            target_ref=handle.target_ref,
            original_terminal=baseline.canonical_terminal,
            unit_keys=(primary_cell,),
        )
        with pytest.raises(OwnerConflict, match="target_root_commit_transition_invalid"):
            single_rt.owners.research_graph._query_target_root_commit_transition(handle.target_ref)
    finally:
        single_rt.close()


def test_d4_ar_persisted_terminal_validator_enforces_exact_measurement_unit_keys() -> None:
    from test_bundle_completion_contract import _candidate, _closure, _plan

    _request, plan = _plan({"experiment-a": ("cell-a", "cell-b", "cell-other")})
    multi_candidate = _candidate("target-ab", ("experiment-a",), ("cell-a", "cell-b"))
    single_candidate = _candidate("target-a", ("experiment-a",), ("cell-a",))

    def _handoff_for(terminal: AcceptedMeasurementClosure):
        preflight = SimpleNamespace(
            implementation_revision_ref=terminal.implementation_revision_ref,
            review_scope=SimpleNamespace(
                candidate_revision_binding=SimpleNamespace(content_hash_ref=terminal.implementation_provenance_refs[1]),
            ),
            implementation_acceptance_receipt=SimpleNamespace(receipt_ref=terminal.implementation_provenance_refs[2]),
            code_review=terminal.code_review,
        )
        handle = SimpleNamespace(
            target_ref=terminal.target_ref,
            target_run_ref=terminal.target_run_ref,
            execution_attempt_ref=terminal.execution_attempt_ref,
            execution_fence_ref=terminal.execution_fence_ref,
        )
        return SimpleNamespace(terminal=terminal, code_review_preflights=(preflight,)), handle

    base = _closure("target-ab", ("experiment-a",), "cell-a")
    base = replace(
        base,
        implementation_provenance_refs=(
            base.implementation_revision_ref,
            "content-hash-1",
            "receipt-impl-1",
        ),
    )

    # Multi-cell candidate accepts exact ("cell-a", "cell-b").
    good_multi = replace(base, measurement_unit_keys=("cell-a", "cell-b"))
    handoff, handle = _handoff_for(good_multi)
    _validate_persisted_target_terminal(
        handoff,
        candidate=multi_candidate,
        formal_plan=plan,
        final_handle=handle,
        measurement_transition_verified=True,
    )

    # Multi-cell candidate rejects dropped measurement_unit_keys=().
    dropped_multi = replace(base, measurement_unit_keys=())
    handoff, handle = _handoff_for(dropped_multi)
    with pytest.raises(OwnerConflict, match="target_run_handoff_terminal_invalid"):
        _validate_persisted_target_terminal(
            handoff,
            candidate=multi_candidate,
            formal_plan=plan,
            final_handle=handle,
            measurement_transition_verified=True,
        )

    # Multi-cell candidate rejects mismatched second cell ("cell-a", "cell-other").
    wrong_multi = replace(base, measurement_unit_keys=("cell-a", "cell-other"))
    handoff, handle = _handoff_for(wrong_multi)
    with pytest.raises(OwnerConflict, match="target_run_handoff_terminal_invalid"):
        _validate_persisted_target_terminal(
            handoff,
            candidate=multi_candidate,
            formal_plan=plan,
            final_handle=handle,
            measurement_transition_verified=True,
        )

    # Single-cell candidate accepts () and rejects non-canonical ("cell-a",).
    good_single = replace(base, target_ref="target-a", measurement_unit_keys=())
    handoff, handle = _handoff_for(good_single)
    _validate_persisted_target_terminal(
        handoff,
        candidate=single_candidate,
        formal_plan=plan,
        final_handle=handle,
        measurement_transition_verified=True,
    )
    bad_single = replace(good_single, measurement_unit_keys=("cell-a",))
    handoff, handle = _handoff_for(bad_single)
    with pytest.raises(OwnerConflict, match="target_run_handoff_terminal_invalid"):
        _validate_persisted_target_terminal(
            handoff,
            candidate=single_candidate,
            formal_plan=plan,
            final_handle=handle,
            measurement_transition_verified=True,
        )


# ---------------------------------------------------------------------------
# D6: selected_evidence_bindings auto-backfill + strict anti-forgery tests
# ---------------------------------------------------------------------------


def test_d6_plan_skill_direct_json_and_file_submission_auto_backfill_from_frozen_catalog(
    tmp_path: Path,
) -> None:
    from test_plan_skill_adapter import _SequenceRunner, _fake_codex, _plan, _request

    raw_evidence = {
        "schema_ref": "meta-research/evidence-ref/v1",
        "evidence_ref": "evidence_frozen_001",
        "asset_version_ref": "asset_version_ev_001",
        "asset_ref": "asset_ev_001",
        "content_hash": "a" * 64,
        "manifest_hash": "b" * 64,
        "target_commit_root_ref": "target_commit_001",
        "provenance_closure_refs": ["target_1", "run_1", "eval_1"],
        "capabilities": ["experiment_result", "metric_result", "query_support"],
        "eligibility_token_ref": "receipt_role_001",
        "integrity_receipt_ref": "receipt_asset_001",
        "availability_receipt_ref": "receipt_asset_001",
        "currentness_receipt_ref": "receipt_role_001",
        "asset_receipt": {
            "issuer": "research_memory",
            "kind": "asset_version_accepted",
            "receipt_ref": "receipt_asset_001",
            "subject_ref": "asset_version_ev_001",
            "payload_hash": "c" * 64,
        },
        "role_ref": "role_001",
        "role_receipt": {
            "issuer": "research_graph",
            "kind": "asset_role_accepted",
            "receipt_ref": "receipt_role_001",
            "subject_ref": "role_001",
            "payload_hash": "d" * 64,
        },
    }
    expected_full = target_adoption_binding(raw_evidence)

    base_req = _request()
    context_pack = copy.deepcopy(base_req.context_pack)
    context_pack["evidence_catalog"] = [raw_evidence]
    context_pack["evidence_reference_revision"] = 1

    # 1. Direct JSON wire response with null optional fields auto-backfills from frozen catalog.
    wire_plan = _plan()
    for derived in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition"):
        wire_plan.pop(derived)
    wire_plan["answer_contract"].pop("answer_contract_hash")
    wire_plan["notes"] = "Adopt frozen evidence by ref only."
    wire_plan["experiment_briefs"][0]["reuse_material_refs"] = ["evidence_frozen_001"]
    wire_plan["selected_evidence_bindings"] = [
        {
            "evidence_ref": "evidence_frozen_001",
            "source_kind": None,
            "source_ref": None,
            "source_binding": None,
            "reader": None,
        }
    ]

    runner = _SequenceRunner([{"plan": wire_plan}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-d6-wire",
        executable=str(_fake_codex(tmp_path / "codex-d6-wire")),
        process_runner=runner,
    )
    req = replace(
        base_req,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
        runtime_binding=adapter.runtime_binding(),
    )
    # Schema must still expose source_kind.enum for existing callers.
    schema = _plan_document_schema(req)
    assert "LiteratureSnapshot" in schema["properties"]["selected_evidence_bindings"]["items"]["properties"]["source_kind"]["enum"]

    result = adapter.execute(req)
    assert result.final_plan["source_bindings"]["selected_evidence_bindings"] == [expected_full]

    # 2. plan_candidate.json file submission with ONLY {"evidence_ref": ...} passes and backfills!
    file_adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-d6-file",
        executable=str(_fake_codex(tmp_path / "codex-d6-file")),
    )
    workdir = tmp_path / "plan-workdir"
    workdir.mkdir()
    file_adapter._workspaces = Mock()
    sealed_ws = {"workspace_ref": "workspace:d6", "working_directory": str(workdir)}
    file_adapter._workspaces.bind_runtime.return_value = SimpleNamespace(directory=workdir, seal=lambda: sealed_ws)
    file_req = replace(req, runtime_binding=file_adapter.runtime_binding(), job_ref="job:d6-file")
    (tmp_path / "provider-d6-file" / "provider-operations" / canonical_hash({"job_ref": file_req.job_ref}) / "primary").mkdir(parents=True)

    file_plan = copy.deepcopy(wire_plan)
    file_plan["selected_evidence_bindings"] = [{"evidence_ref": "evidence_frozen_001"}]
    raw_bytes = json.dumps(file_plan, ensure_ascii=False).encode("utf-8")
    (workdir / "plan_candidate.json").write_bytes(raw_bytes)
    digest = hashlib.sha256(raw_bytes).hexdigest()

    parsed_file_plan = file_adapter._read_submitted_plan(file_req, digest, original_invocation={"workspace_binding": sealed_ws})
    assembled = _with_derived_answer_contract_hash(parsed_file_plan, file_req)
    assert assembled["source_bindings"]["selected_evidence_bindings"] == [expected_full]

    # 3. Conflicting manually supplied field is strictly rejected (never silently overwritten).
    conflict_plan = copy.deepcopy(wire_plan)
    conflict_plan["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_kind": "AssetVersion"}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_plan, req)

    conflict_source_ref = copy.deepcopy(wire_plan)
    conflict_source_ref["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_ref": "target_commit_forged"}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_source_ref, req)

    conflict_source_binding = copy.deepcopy(wire_plan)
    tampered_binding = copy.deepcopy(raw_evidence)
    tampered_binding["content_hash"] = "f" * 64
    conflict_source_binding["selected_evidence_bindings"] = [
        {"evidence_ref": "evidence_frozen_001", "source_binding": tampered_binding}
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_source_binding, req)

    conflict_reader = copy.deepcopy(wire_plan)
    conflict_reader["selected_evidence_bindings"] = [
        {
            "evidence_ref": "evidence_frozen_001",
            "reader": {
                "operation": "research_memory.content.read",
                "args": {"source_ref": "target_commit_forged", "version_ref": "asset_version_forged"},
            },
        }
    ]
    with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
        _with_derived_answer_contract_hash(conflict_reader, req)

    # 4. Adapter generate_draft and finalize_draft forward error.diagnostic into rejected_feedback.
    conflict_wire = copy.deepcopy(wire_plan)
    conflict_wire["selected_evidence_bindings"] = [
        {
            "evidence_ref": "evidence_frozen_001",
            "source_kind": "AssetVersion",
            "source_ref": None,
            "source_binding": None,
            "reader": None,
        }
    ]
    conflict_adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-d6-conflict-diag",
        executable=str(_fake_codex(tmp_path / "codex-d6-conflict-diag")),
        process_runner=_SequenceRunner([{"plan": conflict_wire}]),
    )
    conflict_req = replace(req, runtime_binding=conflict_adapter.runtime_binding())
    with pytest.raises(PlanSkillUnavailable) as exc_info:
        conflict_adapter.generate_draft(conflict_req)
    assert exc_info.value.rejected_detail_code == "plan_selected_evidence_conflict"
    assert exc_info.value.rejected_feedback
    assert "evidence_frozen_001" in exc_info.value.rejected_feedback[0]

    bad_draft = PlanSkillDraft(
        draft=conflict_wire,
        primary_session_ref="session-conflict-local",
        adapter_kind="codex_cli",
    )
    local_req = replace(conflict_req, native_session_ref="session-conflict-local")
    with pytest.raises(PlanSkillUnavailable) as local_exc:
        conflict_adapter.finalize_draft(local_req, bad_draft)
    assert local_exc.value.code == "plan_local_result_contract_invalid"
    assert local_exc.value.rejected_detail_code == "plan_selected_evidence_conflict"
    assert local_exc.value.rejected_feedback
    assert "evidence_frozen_001" in local_exc.value.rejected_feedback[0]


@pytest.mark.parametrize("kind", ["TargetCommit", "AssetVersion", "HumanInput", "LiteratureSnapshot"])
def test_d6_end_to_end_plan_stage_auto_backfills_all_source_kinds_and_rejects_forged_refs(
    tmp_path: Path, kind: str,
) -> None:
    from test_public_plan_stage import (
        _DeterministicIdeaSkill,
        _DeterministicPlanSkill,
        _confirm_direct_quest,
        _finish_idea_stage,
        _runtime,
    )
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle
    from test_plan_selected_evidence_roundtrip import (
        _LaterPageAuthority,
        _LaterPageReasoningSkill,
        _install_fixture_plan_evidence,
        _runtime as _later_page_runtime,
    )
    from meta_research.research_content import discover_literature

    class _RefOnlyPlanSkill(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=True)
            self.target_evidence_ref: str | None = None

        def _document(self, request):
            assert self.target_evidence_ref is not None
            self.selected_evidence_bindings = [{"evidence_ref": self.target_evidence_ref}]
            document = super()._document(request)
            document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = self.target_evidence_ref
            document["coverage"][0]["evidence_uses"][0]["supported_claim"] = "Authoritative source verified."
            document["coverage"][0]["evidence_uses"][0]["support_boundary"] = "Bounded to this Quest."
            return _with_derived_answer_contract_hash(document, request)

    plan_skill = _RefOnlyPlanSkill()
    if kind == "TargetCommit":
        from meta_research.target_commit_evidence import evidence_catalog_page_metadata

        class _ScopedLaterPageAuthority(_LaterPageAuthority):
            def query_plan_evidence_page(self, *, quest_ref, question_ref=None, offset=0, limit=32):
                if self.quest_ref is not None and quest_ref != self.quest_ref:
                    return evidence_catalog_page_metadata(
                        total=0, catalog=(), scanned=0, offset=offset,
                        limit=limit, question_ref=question_ref, projections=[],
                    ), ()
                return super().query_plan_evidence_page(
                    quest_ref=quest_ref, question_ref=question_ref, offset=offset, limit=limit,
                )

        authority = _ScopedLaterPageAuthority()
        runtime = _later_page_runtime(
            tmp_path / f"d6-{kind}",
            authority,
            plan_skill,
            _LaterPageReasoningSkill(),
        )
    elif kind == "LiteratureSnapshot":
        from test_public_reasoning_stage import (
            _DeterministicReasoningSkill as _ReasoningStub,
            _confirm_deepfetch_quest,
            _reasoning_runtime,
        )
        runtime = _reasoning_runtime(
            tmp_path / f"d6-{kind}",
            reasoning_skill=_ReasoningStub(),
            idea_skill=_DeterministicIdeaSkill(),
            plan_skill=plan_skill,
        )
    else:
        runtime = _runtime(
            tmp_path / f"d6-{kind}",
            idea_skill=_DeterministicIdeaSkill(),
            plan_skill=plan_skill,
        )

    try:
        quest = _confirm_deepfetch_quest(runtime) if kind == "LiteratureSnapshot" else _confirm_direct_quest(runtime)
        quest_ref = str(quest["quest_ref"])
        if kind == "TargetCommit":
            _install_fixture_plan_evidence(runtime, authority, quest_ref=quest_ref)
            plan_skill.target_evidence_ref = str(authority.catalog[0]["evidence_ref"])
        elif kind == "AssetVersion":
            asset = runtime.owners.research_memory.submit_asset_intake(
                AssetIntakeRequest(
                    source_kind="text",
                    custody_mode="managed",
                    display_name="D6 asset ref-only",
                    content=b"D6 authoritative asset observation.\n",
                ),
                idempotency_key="d6-asset-intake",
            ).asset
            runtime.owners.research_graph.accept_asset_role(
                binding=asset.as_binding(),
                role="quest_source_material",
                quest_ref=quest_ref,
                idempotency_key="d6-asset-role",
            )
            plan_skill.target_evidence_ref = asset.version_ref
        elif kind == "HumanInput":
            submitted = runtime.owners.human_collaboration.submit_research_input(
                quest_ref=quest_ref,
                question_ref=str(quest["question_ref"]),
                text_content="D6 human observation for ref-only backfill.",
                idempotency_key="d6-human-input",
            )
            plan_skill.target_evidence_ref = str(submitted["input_ref"])
        elif kind == "LiteratureSnapshot":
            page = discover_literature(runtime.owners.research_graph, runtime.owners.research_memory, quest_ref=quest_ref)
            rev_ref = page["items"][0]["reader"]["version_ref"]
            revision = runtime.owners.research_memory.query_question_literature_revision_ref(
                question_ref=page["items"][0]["question_ref"],
                revision_ref=rev_ref,
            )
            plan_skill.target_evidence_ref = str(revision["literature_snapshot_ref"])

        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)

        bundle_request = runtime.owners.advancement_engine.query_bundle_stage_request(str(quest["cycle_ref"]))
        assert bundle_request is not None and bundle_request.accepted_formal_plan is not None
        accepted = bundle_request.accepted_formal_plan
        selected = accepted.plan_document["source_bindings"]["selected_evidence_bindings"]
        assert len(selected) == 1
        assert selected[0]["evidence_ref"] == plan_skill.target_evidence_ref
        assert selected[0]["source_kind"] == kind
        assert isinstance(selected[0]["source_ref"], str) and selected[0]["source_ref"]
        assert isinstance(selected[0]["source_binding"], dict) and selected[0]["source_binding"]
        assert isinstance(selected[0]["reader"], dict) and selected[0]["reader"].get("operation")

        leaves = runtime.owners.research_graph.resolve_plan_evidence_reuse_leaves(
            quest_ref=quest_ref,
            accepted_formal_plan=accepted,
        )
        assert len(leaves) >= 1
        assert {leaf.evidence_ref for leaf in leaves} == {plan_skill.target_evidence_ref}

        # Out-of-Quest isolation: every source kind must fail closed for a foreign Quest.
        with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
            assemble_plan_selected_evidence_bindings(
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": plan_skill.target_evidence_ref}]}},
                research_graph=runtime.owners.research_graph,
                quest_ref="quest_foreign_other",
            )
    finally:
        runtime.close()


def test_d6_end_to_end_rejects_unknown_forged_and_conflicting_evidence_refs(tmp_path: Path) -> None:
    from test_public_plan_stage import (
        _DeterministicIdeaSkill,
        _DeterministicPlanSkill,
        _confirm_direct_quest,
        _finish_idea_stage,
        _runtime,
    )

    class _ForgedRefPlanSkill(_DeterministicPlanSkill):
        def __init__(self, binding_entry: dict[str, object]) -> None:
            super().__init__(no_gap=True)
            self._binding_entry = binding_entry

        def _document(self, request):
            self.selected_evidence_bindings = [copy.deepcopy(self._binding_entry)]
            document = super()._document(request)
            document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = str(self._binding_entry["evidence_ref"])
            return _with_derived_answer_contract_hash(document, request)

    # Case 1: Completely fabricated / unknown evidence_ref.
    runtime = _runtime(
        tmp_path / "d6-forged-unknown",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=_ForgedRefPlanSkill({"evidence_ref": "evidence_forged_unknown_999"}),
    )
    try:
        quest = _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        for _ in range(6):
            runtime.plan_stage.process_once()
            run = runtime.owners.agent_runtime.query_plan_stage_run(
                runtime.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"])).request_ref
            ) if runtime.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"])) else None
            if run is not None and run.completion_rejection is not None:
                break
        assert run is not None and run.completion_rejection is not None
        assert run.completion_rejection.detail_code == "plan_selected_evidence_unknown"
        assert runtime.plan_stage.query_current()["stage_commit"] is None
    finally:
        runtime.close()

    # Case 2: Valid AssetVersion ref paired with conflicting source_kind ("HumanInput") -> rejected!
    real_plan = _ForgedRefPlanSkill({"evidence_ref": "placeholder", "source_kind": "HumanInput"})
    runtime2 = _runtime(
        tmp_path / "d6-forged-conflict",
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=real_plan,
    )
    try:
        quest = _confirm_direct_quest(runtime2)
        asset = runtime2.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name="D6 conflict asset",
                content=b"Real asset content.\n",
            ),
            idempotency_key="d6-conflict-asset",
        ).asset
        runtime2.owners.research_graph.accept_asset_role(
            binding=asset.as_binding(),
            role="quest_source_material",
            quest_ref=str(quest["quest_ref"]),
            idempotency_key="d6-conflict-role",
        )
        real_plan._binding_entry = {"evidence_ref": asset.version_ref, "source_kind": "HumanInput"}
        _finish_idea_stage(runtime2)
        for _ in range(6):
            runtime2.plan_stage.process_once()
            req = runtime2.owners.advancement_engine.query_plan_stage_request(str(quest["cycle_ref"]))
            run = runtime2.owners.agent_runtime.query_plan_stage_run(req.request_ref) if req else None
            if run is not None and run.completion_rejection is not None:
                break
        assert run is not None and run.completion_rejection is not None
        assert run.completion_rejection.detail_code == "plan_selected_evidence_conflict"
        assert runtime2.plan_stage.query_current()["stage_commit"] is None

        # Conflicting source_binding and conflicting reader against live Owner records fail closed.
        with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
            assemble_plan_selected_evidence_bindings(
                {
                    "source_bindings": {
                        "selected_evidence_bindings": [
                            {"evidence_ref": asset.version_ref, "source_binding": {"version_ref": "forged"}}
                        ]
                    }
                },
                research_graph=runtime2.owners.research_graph,
                quest_ref=str(quest["quest_ref"]),
            )
        with pytest.raises(PlanContractError, match="plan_selected_evidence_conflict"):
            assemble_plan_selected_evidence_bindings(
                {
                    "source_bindings": {
                        "selected_evidence_bindings": [
                            {
                                "evidence_ref": asset.version_ref,
                                "reader": {
                                    "operation": "research_memory.content.read",
                                    "args": {"source_ref": asset.version_ref, "version_ref": "version_forged"},
                                },
                            }
                        ]
                    }
                },
                research_graph=runtime2.owners.research_graph,
                quest_ref=str(quest["quest_ref"]),
            )
    finally:
        runtime2.close()


def test_d6_plan_evidence_assembly_propagates_unexpected_owner_conflict() -> None:
    # 1. Unexpected DB/integrity conflict during TargetCommit hinted catalog lookup propagates.
    rg_catalog_broken = SimpleNamespace(
        query_plan_evidence_catalog=Mock(side_effect=OwnerConflict("db_corrupted")),
        query_plan_evidence_page=Mock(return_value=({"next_offset": None}, ())),
        resolve_reasoning_historical_evidence_leaf=Mock(return_value=None),
    )
    with pytest.raises(OwnerConflict, match="db_corrupted"):
        assemble_plan_selected_evidence_bindings(
            {
                "source_bindings": {
                    "selected_evidence_bindings": [
                        {"evidence_ref": "evidence_abc", "source_ref": "target_commit_abc"}
                    ]
                }
            },
            research_graph=rg_catalog_broken,
            quest_ref="quest_1",
        )

    # 2. Unexpected DB/integrity conflict during TargetCommit page lookup propagates.
    rg_page_broken = SimpleNamespace(
        query_plan_evidence_page=Mock(side_effect=OwnerConflict("target_commit_evidence_binding_invalid")),
        resolve_reasoning_historical_evidence_leaf=Mock(return_value=None),
    )
    with pytest.raises(OwnerConflict, match="target_commit_evidence_binding_invalid"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "evidence_abc"}]}},
            research_graph=rg_page_broken,
            quest_ref="quest_1",
        )

    # 3. Unexpected DB/integrity conflict during generic lookup propagates.
    rg_generic_broken = SimpleNamespace(
        resolve_reasoning_historical_evidence_leaf=Mock(side_effect=OwnerConflict("asset_receipt_invalid")),
    )
    with pytest.raises(OwnerConflict, match="asset_receipt_invalid"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "asset_version_123"}]}},
            research_graph=rg_generic_broken,
            quest_ref="quest_1",
        )

    # 4. Expected scope/not-found OwnerConflict still cleanly maps to plan_selected_evidence_unknown.
    rg_out_of_scope = SimpleNamespace(
        resolve_reasoning_historical_evidence_leaf=Mock(side_effect=OwnerConflict("asset_quest_scope_invalid")),
    )
    with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
        assemble_plan_selected_evidence_bindings(
            {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": "asset_version_foreign"}]}},
            research_graph=rg_out_of_scope,
            quest_ref="quest_1",
        )


def test_d6_scientific_outcome_ref_only_backfill_and_out_of_quest_rejection(tmp_path: Path) -> None:
    from test_public_plan_stage import _DeterministicIdeaSkill, _DeterministicPlanSkill, _finish_idea_stage
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle
    from test_public_reasoning_stage import _DeterministicReasoningSkill, _confirm_deepfetch_quest, _reasoning_runtime

    class _MultiCycleIdeaSkill(_DeterministicIdeaSkill):
        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(draft, primary_session_ref=f"idea-session:{request.stage_request_ref}")

    class _TwoCycleRefOnlyPlan(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=False)
            self.scientific_ref: str | None = None

        def generate_draft(self, request):
            draft = super().generate_draft(request)
            return replace(draft, primary_session_ref=f"plan-session:{request.stage_request_ref}")

        def _document(self, request):
            if self.scientific_ref is not None:
                self.no_gap = True
                self.selected_evidence_bindings = [{"evidence_ref": self.scientific_ref}]
                document = super()._document(request)
                document["coverage"][0]["evidence_uses"][0]["evidence_ref"] = self.scientific_ref
                document["coverage"][0]["evidence_uses"][0]["supported_claim"] = "Cycle 1 ScientificOutcome verified."
                document["coverage"][0]["evidence_uses"][0]["support_boundary"] = "Bounded to Cycle 1 evidence."
                return _with_derived_answer_contract_hash(document, request)
            self.no_gap = False
            self.selected_evidence_bindings = []
            document = super()._document(request)
            document["coverage"][0]["disposition"] = "gap"
            document["coverage"][0]["evidence_uses"] = []
            document["coverage"][0]["insufficiency"] = "Deferred in Cycle 1 to seed ScientificOutcome."
            document["experiment_briefs"] = []
            document.pop("bundle_disposition", None)
            document.pop("gap_set", None)
            document.pop("evidence_reuse_set", None)
            return _with_derived_answer_contract_hash(document, request)

    plan_skill = _TwoCycleRefOnlyPlan()
    reasoning_skill = _DeterministicReasoningSkill()
    runtime = _reasoning_runtime(
        tmp_path / "d6-scientific-outcome",
        reasoning_skill=reasoning_skill,
        idea_skill=_MultiCycleIdeaSkill(),
        plan_skill=plan_skill,
    )
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        for _ in range(16):
            if runtime.reasoning_stage.query_current()["stage_commit"] is not None:
                break
            assert runtime.reasoning_stage.process_once()
        scientific_ref = str(
            runtime.owners.research_graph.query_question_history(quest_ref=str(quest["quest_ref"]))["items"][0]["outcome_ref"]
        ) if hasattr(runtime.owners.research_graph, "query_question_history") else None
        if not scientific_ref:
            # Query directly from the reasoning outcome decision for Cycle 1.
            req = runtime.owners.advancement_engine.query_reasoning_stage_request(str(quest["cycle_ref"]))
            run = runtime.owners.agent_runtime.query_reasoning_stage_run(req.request_ref)
            decision = runtime.owners.research_graph.query_reasoning_outcome_decision(run.execution.submission_ref)
            assert decision is not None and decision.scientific_outcome_ref is not None
            scientific_ref = decision.scientific_outcome_ref

        # Verify direct assembler rejects out-of-Quest ScientificOutcome!
        from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings

        with pytest.raises(PlanContractError, match="plan_selected_evidence_unknown"):
            assemble_plan_selected_evidence_bindings(
                {"source_bindings": {"selected_evidence_bindings": [{"evidence_ref": scientific_ref}]}},
                research_graph=runtime.owners.research_graph,
                quest_ref="quest_foreign_other",
            )

        # Cycle 2 Plan adopts ScientificOutcome by ref-only and succeeds through RG acceptance!
        next_cycle = str(runtime.owners.advancement_engine.query_foreground(str(quest["quest_ref"]))["cycle_ref"])
        assert next_cycle != str(quest["cycle_ref"])
        plan_skill.scientific_ref = scientific_ref
        for _ in range(16):
            idea_req = runtime.owners.advancement_engine.query_idea_stage_request(next_cycle)
            if idea_req is not None and runtime.owners.advancement_engine.query_idea_stage_commit(idea_req.request_ref) is not None:
                break
            assert runtime.idea_stage.process_once()
        for _ in range(16):
            plan_req = runtime.owners.advancement_engine.query_plan_stage_request(next_cycle)
            if plan_req is not None and runtime.owners.advancement_engine.query_plan_stage_commit(plan_req.request_ref) is not None:
                break
            assert runtime.plan_stage.process_once()
        for _ in range(8):
            bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(next_cycle)
            if bundle_req is not None:
                break
            assert runtime.bundle_stage.process_once()
        bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(next_cycle)
        assert bundle_req is not None and bundle_req.accepted_formal_plan is not None
        selected = bundle_req.accepted_formal_plan.plan_document["source_bindings"]["selected_evidence_bindings"]
        assert len(selected) == 1
        assert selected[0]["evidence_ref"] == scientific_ref
        assert selected[0]["source_kind"] == "ScientificOutcome"
        assert selected[0]["source_ref"] == scientific_ref
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# SKILL.md 4–6 KB slimming + research-guidance.md wait_agent discipline
# ---------------------------------------------------------------------------


_FIVE_SKILLS = (
    "src/meta_research/skills/idea_stage/SKILL.md",
    "src/meta_research/skills/plan_stage/SKILL.md",
    "src/meta_research/skills/bundle_stage/SKILL.md",
    "src/meta_research/skills/target-execution/SKILL.md",
    "src/meta_research/skills/reasoning_stage/SKILL.md",
)


@pytest.mark.parametrize("rel_path", _FIVE_SKILLS)
def test_wave2c_all_five_skills_within_4kb_to_6kb_and_cover_rg6_workspaces_review_and_handoff(
    rel_path: str,
) -> None:
    path = REPO_ROOT / rel_path
    body = path.read_text(encoding="utf-8")
    size = len(body.encode("utf-8"))
    assert 4096 <= size <= 6144, f"{rel_path} must be 4-6 KB (4096..6144 bytes), got {size} bytes"

    # RG six entrypoints / rg_overview role-specific usage
    assert "rg_overview" in body or "六入口" in body
    assert "RG" in body

    # Two Workspace boundaries (Workspace B mounted read-only vs Workspace A 3-cycle sliding + RM intake)
    assert "挂载" in body and "只读" in body
    assert ("3 轮" in body or "三轮" in body) and "intake" in body

    # Light foreground impression reuse (existing handoff fields, zero new tables)
    assert "current_handoff_notes" in body or "scientific_handoff" in body

    # Independent subagent review discipline: raw outputs/metric semantics & no re-review on pure format fixes
    assert "独立子智能体" in body or "独立子 Agent" in body
    assert "原始" in body or "原件" in body
    assert "纯格式" in body or "纯字段" in body
    if rel_path.endswith("bundle_stage/SKILL.md"):
        assert "同根自查不替代独立审阅" in body


def test_wave2c_reasoning_skill_retains_direct_candidate_completion_rule() -> None:
    body = (REPO_ROOT / "src/meta_research/skills/reasoning_stage/SKILL.md").read_text(encoding="utf-8")
    assert "CandidateCompletion" in body
    assert "human_request.open" in body
    assert "直接提交" in body


def test_wave2c_research_guidance_long_wait_agent_discipline() -> None:
    path = REPO_ROOT / "src/meta_research/skills/references/research-guidance.md"
    body = path.read_text(encoding="utf-8")
    assert "wait_agent" in body
    assert "300" in body and "600" in body
    assert "10 秒" in body or "10s" in body
    assert "list_agents" in body
