"""Batch B regression fixtures (F2, F3, F8-B, F9) derived from r8 trajectory."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

import pytest
from sqlalchemy import text

from meta_research.bundle_contract import BundleContractError, validate_target_plan
from meta_research.bundle_skill import _formal_target_candidate_schema, _measurement_contract_schema
from meta_research.bundle_target_contract import (
    formal_target_candidate_from_dict,
)
from meta_research.idea_skill import _decode_canonical_json_object
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.target_run_finalizer import TargetRunFinalizer
from test_bundle_skill_adapter import _plan_document as _bundle_plan_doc
from test_bundle_skill_adapter import _target_plan as _bundle_target_plan
from test_bundle_target_contract import _candidate as _btc_candidate
from test_bundle_target_contract import _contract as _btc_contract
from test_formal_cross_baseline import _register_method
from test_public_bundle_stage import (
    _bundle_runtime,
    _confirm_direct_quest,
    _finish_idea_stage,
    _finish_plan_stage,
)
from test_root_formal_entities import _accept
from test_target_measurement_domain_authority import _accept_initial_graph, _domain_counts
from test_target_root_finalizer import _EvidenceReader, _root_finalizer_fixture


_R8_REGISTERED_METHOD_CONTRACT = {
    "attribution_methods": ["DeepLIFT", "IntegratedGradients", "GradSHAP"],
    "implementation_source": "mounted ResearchGym time-series-explanation baseline materials",
    "uses_fixed_classifier": True,
}


# ---------------------------------------------------------------------------
# F2: Target x Baseline orthogonal decoupling (T2-D1) + Target preflight/dedup/full-errors (T2-D2 + P2-1)
# ---------------------------------------------------------------------------


def test_f2a_bundle_candidate_is_protocol_only_with_zero_preregistration_and_passthrough(
    tmp_path: Path,
) -> None:
    """T2-D1: Bundle omits baseline_forward_contract/variant_recipe, inserts 0 baselines/variants/evals,
    and passes reference_baseline_refs + organization_guidance to Target dispatch."""
    mc_schema = _measurement_contract_schema()
    assert "baseline_forward_contract" not in mc_schema["properties"]
    assert "variant_recipe" not in mc_schema["properties"]
    cand_schema = _formal_target_candidate_schema()
    assert "reference_baseline_refs" in cand_schema["properties"]
    assert "organization_guidance" in cand_schema["properties"]

    runtime = _bundle_runtime(tmp_path / "f2a-orthogonal")
    try:
        _current, graph = _accept_initial_graph(runtime)
        counts = _domain_counts(runtime)
        assert counts["baseline"] == 0
        assert counts["variant"] == 0
        assert counts["evaluation"] == 0
        assert counts["protocol"] == 1
        assert counts["version"] == 1

        target = graph.targets[0]
        authority = runtime.owners.research_graph.query_target_measurement_domain_authority(
            target.target_ref
        )
        assert authority is not None
        pub = authority.identities.as_public_dict()
        assert set(pub) == {"evaluation_protocol_ref", "protocol_version_ref"}
        assert not hasattr(authority.identities, "baseline_ref")
        assert not hasattr(authority.identities, "variant_ref")
        assert not hasattr(authority.identities, "evaluation_ref")
    finally:
        runtime.close()


def test_f2a_reference_baseline_refs_and_organization_guidance_flow_to_target(
    tmp_path: Path,
) -> None:
    """Optional reference_baseline_refs (RG-expanded) & unvalidated organization_guidance pass through."""
    plan, contract = _btc_contract()
    cand = _btc_candidate(contract, "target-a", "cell-a")
    cand["measurement_contract"].pop("baseline_forward_contract", None)
    cand["measurement_contract"].pop("variant_recipe", None)
    cand["reference_baseline_refs"] = ["baseline_ref_placeholder"]
    cand["organization_guidance"] = {
        "suggested_runs": ["official-baselines", "temporal-ablation"],
        "notes": "Target may split or merge runs freely without declaring deviation.",
    }
    parsed = formal_target_candidate_from_dict(cand, completion_contract=contract)
    assert parsed.reference_baseline_refs == ("baseline_ref_placeholder",)
    assert parsed.organization_guidance == cand["organization_guidance"]

    # Organization guidance string > 32 KiB relies on overall document budget (no arbitrary 32 KiB cap).
    large_cand = deepcopy(cand)
    large_cand["organization_guidance"] = "g" * 40_000
    parsed_large = formal_target_candidate_from_dict(large_cand, completion_contract=contract)
    assert parsed_large.organization_guidance == "g" * 40_000


def test_f2c_finalizer_symlink_rejection_reports_full_relative_path(tmp_path: Path) -> None:
    """T2-D2: Finalizer keeps O_NOFOLLOW rejection and prints full workspace-relative path."""
    runtime, lifecycle, memory, _authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path / "f2c-symlink"
    )
    try:
        nested = workspace / "implementation" / "researchgym" / "data" / "hmm" / "data"
        nested.mkdir(parents=True)
        os.symlink("..", nested / "hmm")

        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
        )
        outcome = finalizer.finalize(handle=handle, evidence=evidence)
        assert outcome.status == "revision_required"
        assert outcome.pending_code == "target_root_artifact_symlink_forbidden"
        assert "implementation/researchgym/data/hmm/data/hmm" in (outcome.rejection_feedback or "")
    finally:
        runtime.close()


def test_f2d_checkpoint_and_artifact_paths_overlap_dedups_live_and_verify_only(
    tmp_path: Path,
) -> None:
    """T2-D2: Overlapping checkpoint-role path in checkpoint_paths & artifact_paths deduplicates
    cleanly behind the door in both live write and verify_only replay."""
    runtime, lifecycle, memory, _authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path / "f2d-dedup"
    )
    try:
        ckpt_dir = workspace / "outputs" / "checkpoints" / "classifier_0_42"
        ckpt_dir.mkdir(parents=True)
        (ckpt_dir / "model.bin").write_bytes(b"ckpt-bytes")
        analysis_file = workspace / "outputs" / "analysis" / "report.json"
        analysis_file.parent.mkdir(parents=True, exist_ok=True)
        analysis_file.write_text('{"ok": true}\n', encoding="utf-8")

        result_path = workspace / "outputs" / "result.json"
        existing = json.loads(result_path.read_text(encoding="utf-8"))
        metrics = (
            existing["runs"][0]["evaluations"][0]["metrics"]
            if "runs" in existing and existing["runs"]
            else existing.get("metrics", {})
        )
        document = {
            "baseline": {
                "key": "dedup_test_method",
                "version": "v1",
                "description": "verify checkpoint/artifact dedup",
            },
            "notes": "Verify checkpoint and artifact overlap dedup.",
            "retained_artifacts": [
                {"role": "checkpoint", "path": "outputs/checkpoints/classifier_0_42"},
                {"role": "analysis", "path": "outputs/analysis/report.json"},
            ],
            "runs": [
                {
                    "run_key": "fold0-official-baselines",
                    "variant": {"seed": 42},
                    "checkpoint_paths": ["outputs/checkpoints/classifier_0_42"],
                    "artifact_paths": [
                        "outputs/checkpoints/classifier_0_42",
                        "outputs/analysis/report.json",
                    ],
                    "evaluations": [
                        {
                            "metrics": metrics,
                            "checkpoint_paths": ["outputs/checkpoints/classifier_0_42"],
                            "artifact_paths": [
                                "outputs/checkpoints/classifier_0_42",
                                "outputs/analysis/report.json",
                            ],
                        }
                    ],
                }
            ],
        }
        result_path.write_text(canonical_json(document), encoding="utf-8")

        accepted, _manifest = _accept(runtime, lifecycle, memory, handle, evidence)
        assert accepted.target_commit_ref
        # Replay verifies verify_only=True parity!
        replay, _ = _accept(runtime, lifecycle, memory, handle, evidence)
        assert replay == accepted
        # Also verify transition query (verify_only=True path directly)
        transition = runtime.owners.research_graph._query_target_root_commit_transition(
            handle.target_ref
        )
        assert transition is not None
    finally:
        runtime.close()


def test_f2e_top_level_baseline_and_omit_method_contract_on_reuse_live_and_verify_only(
    tmp_path: Path,
) -> None:
    """T2-D1: Top-level baseline_forward_contract + omitting method_contract when reusing
    registered (method_key, method_version) succeeds in both live and verify_only."""
    runtime, lifecycle, memory, _authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path / "f2e-omit-mc"
    )
    try:
        with runtime._database.write() as connection:
            registered_baseline_ref, _ = _register_method(
                connection,
                {
                    "method_key": "official_time_series_xai_baselines",
                    "method_version": "material_baseline_v1",
                    "method_contract": _R8_REGISTERED_METHOD_CONTRACT,
                },
                {"attribution": "DeepLIFT"},
            )

        result_path = workspace / "outputs" / "result.json"
        existing = json.loads(result_path.read_text(encoding="utf-8"))
        metrics = (
            existing["runs"][0]["evaluations"][0]["metrics"]
            if "runs" in existing and existing["runs"]
            else existing.get("metrics", {})
        )
        # Top-level baseline omits description to reuse registered version!
        document = {
            "baseline": {
                "key": "official_time_series_xai_baselines",
                "version": "material_baseline_v1",
            },
            "notes": "Verify top-level baseline reuse without duplicating description.",
            "runs": [
                {
                    "run_key": "ablation-a",
                    "variant": {"window": 3},
                    "evaluations": [{"metrics": metrics}],
                },
                {
                    "run_key": "ablation-b",
                    "variant": {"window": 5},
                    "evaluations": [{"metrics": metrics}],
                },
            ],
        }
        result_path.write_text(canonical_json(document), encoding="utf-8")

        accepted, _manifest = _accept(runtime, lifecycle, memory, handle, evidence)
        facts = {
            f["run_key"]: f
            for f in runtime.owners.research_graph.query_target_formal_results(handle.target_ref)
        }
        assert set(facts) == {"ablation-a", "ablation-b"}
        with runtime._database.read() as connection:
            for rk in ("ablation-a", "ablation-b"):
                bref = connection.execute(
                    text(
                        "SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :v"
                    ),
                    {"v": facts[rk]["variant_run"]["variant_ref"]},
                ).scalar_one()
                assert bref == registered_baseline_ref
        # verify_only=True replay parity
        transition = runtime.owners.research_graph._query_target_root_commit_transition(
            handle.target_ref
        )
        assert transition is not None
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# F3: Unified JSON decode diagnostic pass-through
# ---------------------------------------------------------------------------


def test_f3b_bad_json_decode_preserves_field_location_diagnostic() -> None:
    """P1-5: Canonical JSON decode failures preserve path/location diagnostic instead of bare code."""
    bad_payload = json.dumps({"outer": {"nested": [1, float("nan")]}}) if False else '{"outer": {"nested": [1, "x"]}, "outer": {}}'
    with pytest.raises(Exception) as exc_info:
        _decode_canonical_json_object(bad_payload)
    err = exc_info.value
    # Must carry diagnostic detail pointing to the duplicate key / field location
    diag = getattr(err, "diagnostic", None) or " ".join(getattr(err, "rejected_feedback", ())) or str(err)
    assert "outer" in diag or "duplicate" in diag.lower()


# ---------------------------------------------------------------------------
# F9: Bundle _DOMAIN_ROUTING_FIELDS narrowing & diagnostic preservation (P1-3)
# ---------------------------------------------------------------------------


def test_f9b_bundle_domain_routing_allows_scientific_words_and_preserves_diagnostic() -> None:
    """P1-3: Scientific domain words (image/adapter/execution/command/provider) are allowed;
    exact system routing keys are blocked with field path & diagnostic preserved through BundleContractError."""
    plan = _bundle_plan_doc()
    target_plan = _bundle_target_plan(plan, "5" * 64)
    cand = target_plan["initial_strategy_update"]["candidates"][0]
    mc = cand["measurement_contract"]
    mc.pop("baseline_forward_contract", None)
    mc.pop("variant_recipe", None)

    # 1. Scientific domain words must be ACCEPTED!
    mc["protocol_version"]["evaluation_data"]["scientific_fields"] = {
        "image": "chest_xray_224",
        "adapter": "lora_r8",
        "execution": "single_pass_forward",
        "command": "none",
        "provider": "physionet",
    }
    # Validate directly via bundle_target_contract & bundle_contract
    _, contract = _btc_contract()
    btc_cand = _btc_candidate(contract, "target-a", "cell-a")
    btc_cand["measurement_contract"].pop("baseline_forward_contract", None)
    btc_cand["measurement_contract"].pop("variant_recipe", None)
    btc_cand["measurement_contract"]["protocol_version"]["evaluation_data"]["scientific_fields"] = (
        mc["protocol_version"]["evaluation_data"]["scientific_fields"]
    )
    parsed = formal_target_candidate_from_dict(btc_cand, completion_contract=contract)
    assert parsed is not None

    # 2. Exact system routing key must be REJECTED and NOT swallowed into opaque bundle_result_contract_invalid
    bad_plan = deepcopy(target_plan)
    bad_plan["initial_strategy_update"]["candidates"][0]["measurement_contract"][
        "protocol_version"
    ]["evaluation_data"]["nested"] = {"container_image": "ubuntu:22.04"}
    with pytest.raises(BundleContractError) as exc_info:
        validate_target_plan(
            bad_plan,
            formal_plan_ref=str(bad_plan["formal_plan_ref"]),
            context_pack_ref=str(bad_plan["context_pack_ref"]),
            context_pack_hash="5" * 64,
            plan_document=plan,
        )
    err = exc_info.value
    assert str(err) != "bundle_result_contract_invalid"
    assert getattr(err, "diagnostic", None) is not None
    assert "container_image" in (err.diagnostic or "")


def test_f2a_target_dispatch_packet_expands_reference_baselines_and_passes_guidance(
    tmp_path: Path,
) -> None:
    """T2-D1 E2E: Bundle reference_baseline_refs is expanded from RG into Target research_context
    and organization_guidance passes through verbatim without validation."""
    from test_public_bundle_stage import _DeterministicBundleSkill

    guidance_payload = {
        "suggested_runs": ["fold0-baselines", "fold0-temporal-ablation"],
        "notes": "Target may split, merge, or skip runs freely without declaring deviation.",
    }
    captured_baseline_ref: dict[str, str] = {}

    class _ReferenceAndGuidanceBundleSkill(_DeterministicBundleSkill):
        def _target_plan(self, request):
            document = super()._target_plan(request)
            cand = document["initial_strategy_update"]["candidates"][0]
            cand["reference_baseline_refs"] = [captured_baseline_ref["ref"]]
            cand["organization_guidance"] = guidance_payload
            return document

    runtime = _bundle_runtime(
        tmp_path / "f2a-dispatch-e2e",
        bundle_skill_provider=_ReferenceAndGuidanceBundleSkill(),
    )
    try:
        _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)
        with runtime._database.write() as connection:
            bref, _vref = _register_method(
                connection,
                {
                    "method_key": "official_time_series_xai_baselines",
                    "method_version": "material_baseline_v1",
                    "method_contract": _R8_REGISTERED_METHOD_CONTRACT,
                },
                {"fold": 0},
            )
            captured_baseline_ref["ref"] = bref

        graph = None
        for _ in range(10):
            assert runtime.bundle_stage.process_once()
            current = runtime.bundle_stage.query_current()
            if current["target_graph"]["status"] == "accepted":
                graph = runtime.owners.research_graph.query_target_graph(
                    current["stage_run_request"]["request_ref"]
                )
                break
        assert graph is not None
        runtime.owners.research_graph.accept_formal_plan_content(
            formal_plan_ref=graph.formal_plan_ref,
            idempotency_key="f2a-dispatch-e2e-plan-content",
        )
        target = graph.targets[0]
        research_ctx = runtime.target_run_authorities.research_graph.query_target_research_context(
            target_ref=target.target_ref
        )
        assert research_ctx["organization_guidance"] == guidance_payload
        ref_baselines = research_ctx.get("reference_baselines")
        assert isinstance(ref_baselines, list) and len(ref_baselines) == 1
        assert ref_baselines[0]["baseline_ref"] == captured_baseline_ref["ref"]
        assert ref_baselines[0]["key"] == "official_time_series_xai_baselines"
        assert ref_baselines[0]["version"] == "material_baseline_v1"
    finally:
        runtime.close()


def test_f3c_channel_b_provider_correction_preserves_detail_path_and_diagnostic(
    tmp_path: Path,
) -> None:
    """S1-1/S1-7/P1-5 E2E: Channel B provider_result_correction persists and returns
    contract_failure_detail_path and contract_failure_diagnostic into repair_hint."""
    from test_stage_terminal_contract_authority import _provider_evidence
    from test_target_root_finalizer import _current_bundle_runtime

    runtime = _current_bundle_runtime(tmp_path / "f3c-channel-b")
    try:
        _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)
        original = None
        for _ in range(5):
            assert runtime.bundle_stage.process_once()
            projection = runtime.bundle_stage.query_current()["stage_run_request"]
            if projection is not None:
                original = runtime.owners.agent_runtime.query_bundle_stage_run(
                    projection["request_ref"]
                )
                if original is not None:
                    break
        assert original is not None
        owner = runtime.owners.agent_runtime
        unit_ref = "bundle-primary-channel-b-diag"
        owner.begin_provider_unit(
            unit_ref=unit_ref,
            operation_ref=original.primary_invocation.operation_ref,
            run_ref=original.run_ref,
            attempt_ref=original.attempt_ref,
            fence_ref=original.fence_ref,
            unit_kind="bundle_primary",
        )
        ev = _provider_evidence(
            failure_code="bundle_primary_result_contract_invalid",
            detail_code="domain_document_contains_runtime_routing",
        )
        ev["contract_failure_detail_path"] = "$.candidates[0].measurement_contract.protocol_version.evaluation_data.nested.container_image"
        ev["contract_failure_diagnostic"] = "protocol evaluation data contains forbidden system runtime routing key 'container_image'."
        owner.record_stage_provider_hard_ceiling(
            unit_ref=unit_ref,
            run_ref=original.run_ref,
            attempt_ref=original.attempt_ref,
            fence_ref=original.fence_ref,
            failure_code="bundle_primary_result_contract_invalid",
            provider_exit=ev,
        )
        successor = owner.query_bundle_stage_run(original.request_ref)
        assert successor is not None
        fb = owner.query_stage_provider_correction_feedback(
            run_ref=successor.run_ref,
            attempt_ref=successor.attempt_ref,
            fence_ref=successor.fence_ref,
        )
        assert fb is not None
        assert fb["detail_path"] == ev["contract_failure_detail_path"]
        assert fb["diagnostic"] == ev["contract_failure_diagnostic"]
        assert "container_image" in fb["repair_hint"]
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Review Fix Regressions (P0 #1 & P1 #2-#16)
# ---------------------------------------------------------------------------


def test_p0_accept_target_measurement_attempt_rejects_mismatched_variant_and_eval_before_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 #1: accept_target_measurement_attempt rejects Variant A + Evaluation of Variant B
    inside fenced_write before inserting any native measurement rows."""
    from types import SimpleNamespace

    from meta_research.owners.research_graph import _get_or_create_target_measurement_identity
    from meta_research.owners.target_run_runtime import (
        AcceptedAssetBinding,
        TargetGenericResultAsset,
    )
    from meta_research.owners.common import AcceptanceReceipt

    runtime, _lifecycle, _memory, authority, handle, _workspace, _evidence = (
        _root_finalizer_fixture(tmp_path / "p0-attempt-mismatch")
    )
    try:
        rg = runtime.owners.research_graph
        with runtime._database.write() as connection:
            _base_a, variant_a = _register_method(
                connection,
                {
                    "method_key": "p0_method_a",
                    "method_version": "v1",
                    "method_contract": {"kind": "a"},
                },
                {"seed": 1},
            )
            _base_b, variant_b = _register_method(
                connection,
                {
                    "method_key": "p0_method_b",
                    "method_version": "v1",
                    "method_contract": {"kind": "b"},
                },
                {"seed": 2},
            )
            eval_b, _ = _get_or_create_target_measurement_identity(
                connection,
                table="rg_evaluations",
                ref_column="evaluation_ref",
                ref_prefix="evaluation",
                natural={
                    "variant_ref": variant_b,
                    "protocol_version_ref": authority.identities.protocol_version_ref,
                },
                immutable={},
                insert_only={"accepted_at": 1.0},
            )
            # Legacy omitted variant_ref / evaluation_ref must fail immediately.
            with pytest.raises(OwnerConflict, match="legacy_target_measurement_attempt_unsupported"):
                rg.accept_target_measurement_attempt(
                    target_ref=handle.target_ref,
                    generic_binding_ref="generic_binding_test_0001",
                    result_manifest_ref="manifest_test_0001",
                    idempotency_key="p0-legacy-unsupported",
                )

        with runtime._database.read() as connection:
            asset_version = connection.execute(
                text(
                    "SELECT version_ref, asset_ref, content_hash, manifest_hash "
                    "FROM rm_asset_versions LIMIT 1"
                )
            ).first()
            quest_ref = connection.execute(
                text("SELECT quest_ref FROM rg_quests LIMIT 1")
            ).scalar_one()
            launch_ref = connection.execute(
                text("SELECT launch_ref FROM ar_target_launches WHERE target_ref = :target"),
                {"target": handle.target_ref},
            ).scalar_one()
        if asset_version is None:
            rm_asset = runtime.owners.research_memory.intake_asset(
                quest_ref=quest_ref,
                asset_kind="analysis",
                title="p0 test asset",
                content=b"{}",
                idempotency_key="p0-test-asset",
            )
            version_ref = rm_asset.version_ref
            asset_ref = rm_asset.asset_ref
            content_hash = rm_asset.content_hash
            manifest_hash = rm_asset.manifest_hash
        else:
            version_ref = asset_version.version_ref
            asset_ref = asset_version.asset_ref
            content_hash = asset_version.content_hash
            manifest_hash = asset_version.manifest_hash

        h64 = "a" * 64
        impl_rev = "impl-rev-p0-test"
        bundle_receipt_ref = "rm_bundle_rcpt_p0"
        usage_ref = "rm_usage_p0"
        usage_receipt_ref = "rm_usage_rcpt_p0"
        elig_ref = "ar_elig_p0"
        elig_receipt_ref = "ar_elig_rcpt_p0"
        generic_binding_ref = "rg_generic_binding_p0"
        result_manifest_ref = "rm_generic_manifest_p0"
        op_req_hash = "b" * 64
        manifest_payload_hash = "c" * 64

        with runtime._database.write() as connection:
            connection.execute(
                text(
                    "INSERT INTO ar_target_run_activations "
                    "(activation_ref, target_ref, launch_ref, target_run_ref, root_session_ref, "
                    "execution_attempt_ref, execution_fence_ref, initial_handle_json, initial_handle_hash, "
                    "candidate_json, candidate_hash, formal_plan_json, formal_plan_hash, "
                    "initial_preflight_json, initial_preflight_hash, initial_review_scope_json, "
                    "initial_review_scope_hash, idempotency_key, request_hash, activated_at) "
                    "VALUES ('act_p0', :target, :launch, :run, :sess, :att, :fence, '{}', :h, "
                    "'{}', :h, '{}', :h, '{}', :h, '{}', :h, 'ik_act_p0', :h, 1.0)"
                ),
                {
                    "target": handle.target_ref,
                    "launch": launch_ref,
                    "run": handle.target_run_ref,
                    "sess": handle.root_session_ref,
                    "att": handle.execution_attempt_ref,
                    "fence": handle.execution_fence_ref,
                    "h": h64,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO rm_target_implementation_bundles "
                    "(implementation_revision_ref, bundle_content_hash, asset_ref, version_ref, "
                    "artifact_manifest_hash, asset_receipt_ref, asset_receipt_hash, payload_json, "
                    "payload_hash, idempotency_key, request_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES (:rev, :h, :asset, :ver, :h, 'ar_p0', :h, '{}', :ph, 'ik_b_p0', :h, :rcpt, :h, 1.0)"
                ),
                {"rev": impl_rev, "h": h64, "asset": asset_ref, "ver": version_ref, "ph": "1" * 64, "rcpt": bundle_receipt_ref},
            )
            connection.execute(
                text(
                    "INSERT INTO rm_target_implementation_bundle_usages "
                    "(usage_ref, target_ref, implementation_revision_ref, origin_kind, "
                    "revision_authority_receipt_ref, revision_authority_receipt_hash, payload_json, "
                    "payload_hash, idempotency_key, request_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES (:usage, :target, :rev, 'greenfield', 'auth_rcpt_p0', :h, '{}', :ph, 'ik_u_p0', :h, :rcpt, :h, 1.0)"
                ),
                {"usage": usage_ref, "target": handle.target_ref, "rev": impl_rev, "h": h64, "ph": "2" * 64, "rcpt": usage_receipt_ref},
            )
            connection.execute(
                text(
                    "INSERT INTO ar_target_execution_eligibilities_v3 "
                    "(eligibility_ref, target_ref, target_run_ref, target_attempt_ref, target_fence_ref, "
                    "implementation_revision_ref, implementation_bundle_receipt_ref, implementation_bundle_receipt_hash, "
                    "implementation_bundle_usage_ref, implementation_usage_receipt_ref, implementation_usage_receipt_hash, "
                    "code_review_receipt_ref, code_review_receipt_hash, harness_operation_ref, handle_json, handle_hash, "
                    "preflight_json, preflight_hash, payload_json, payload_hash, idempotency_key, request_hash, "
                    "receipt_ref, receipt_hash, accepted_at) "
                    "VALUES (:elig, :target, :run, :att, :fence, :rev, :brcpt, :h, :usage, :urcpt, :h, "
                    "NULL, NULL, 'op_p0', '{}', :h, '{}', :h, '{}', :ph, 'ik_e_p0', :h, :rcpt, :h, 1.0)"
                ),
                {
                    "elig": elig_ref, "target": handle.target_ref, "run": handle.target_run_ref,
                    "att": handle.execution_attempt_ref, "fence": handle.execution_fence_ref,
                    "rev": impl_rev, "brcpt": bundle_receipt_ref, "usage": usage_ref,
                    "urcpt": usage_receipt_ref, "h": h64, "ph": "3" * 64, "rcpt": elig_receipt_ref,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO rg_target_generic_execution_bindings_v3 "
                    "(binding_ref, target_ref, ordinal, target_run_ref, target_attempt_ref, target_fence_ref, "
                    "input_binding_ref, input_binding_receipt_ref, input_binding_receipt_hash, "
                    "execution_eligibility_ref, execution_eligibility_receipt_ref, execution_eligibility_receipt_hash, "
                    "operation_handle, execution_request_ref, operation_request_json, operation_request_hash, "
                    "command_spec_hash, terminal_status, exit_receipt_ref, exit_receipt_json, exit_receipt_hash, "
                    "process_tree_drained, currentness_known, current, payload_json, payload_hash, "
                    "idempotency_key, request_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES (:bref, :target, 1, :run, :att, :fence, :ibref, :ibrcpt, :h, "
                    ":elig, :ercpt, :h, 'op_handle_p0', 'exec_req_p0', '{}', :reqh, "
                    ":h, 'succeeded', 'exit_rcpt_p0', '{}', :h, 1, 1, 1, '{}', :ph, "
                    "'ik_gb_p0', :h, 'gb_rcpt_p0', :h, 1.0)"
                ),
                {
                    "bref": generic_binding_ref, "target": handle.target_ref, "run": handle.target_run_ref,
                    "att": handle.execution_attempt_ref, "fence": handle.execution_fence_ref,
                    "ibref": handle.execution_input_binding_ref,
                    "ibrcpt": handle.execution_input_binding_receipt.receipt_ref,
                    "elig": elig_ref, "ercpt": elig_receipt_ref, "reqh": op_req_hash,
                    "h": h64, "ph": "4" * 64,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO rm_target_generic_result_manifests "
                    "(manifest_ref, target_ref, target_run_ref, target_attempt_ref, target_fence_ref, "
                    "generic_binding_ref, operation_handle, roles_json, roles_hash, payload_json, "
                    "payload_hash, idempotency_key, request_hash, receipt_ref, receipt_hash, accepted_at) "
                    "VALUES (:mref, :target, :run, :att, :fence, :bref, 'op_handle_p0', '[]', :h, '{}', "
                    ":mph, 'ik_m_p0', :h, 'm_rcpt_p0', :h, 1.0)"
                ),
                {
                    "mref": result_manifest_ref, "target": handle.target_ref, "run": handle.target_run_ref,
                    "att": handle.execution_attempt_ref, "fence": handle.execution_fence_ref,
                    "bref": generic_binding_ref, "h": h64, "mph": manifest_payload_hash,
                },
            )

        stub_binding = SimpleNamespace(
            target_run_ref=handle.target_run_ref,
            target_attempt_ref=handle.execution_attempt_ref,
            target_fence_ref=handle.execution_fence_ref,
            execution_eligibility_ref=elig_ref,
            request_hash=op_req_hash,
        )
        stub_request = SimpleNamespace(handle=handle)
        stub_input = SimpleNamespace(proof=SimpleNamespace(binding_ref=handle.execution_input_binding_ref))
        result_entry = TargetGenericResultAsset(
            role="result_content",
            ordinal=0,
            relative_path="outputs/result.json",
            binding=AcceptedAssetBinding(
                asset_ref=asset_ref,
                version_ref=version_ref,
                content_hash=content_hash,
                manifest_hash=manifest_hash,
                receipt=AcceptanceReceipt(
                    issuer="research_memory",
                    kind="asset_acceptance",
                    receipt_ref="rm_asset_rcpt_p0",
                    subject_ref=version_ref,
                    payload_hash=h64,
                ),
            ),
        )
        stub_manifest = SimpleNamespace(
            payload_hash=manifest_payload_hash,
            entries=(result_entry,),
        )
        import meta_research.owners.agent_runtime as ar_mod

        monkeypatch.setattr(
            ar_mod,
            "verify_current_target_run_frontier_in_transaction",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            rg,
            "_target_measurement_runtime_facts",
            lambda **_kwargs: (authority, stub_binding, stub_request, None, stub_input, stub_manifest),
        )
        monkeypatch.setattr(
            rg,
            "_target_measurement_execution_reader",
            SimpleNamespace(query_generic_execution_input_assets=lambda _ref: ()),
        )

        with pytest.raises(OwnerConflict, match="target_measurement_attempt_identity_invalid"):
            rg.accept_target_measurement_attempt(
                target_ref=handle.target_ref,
                generic_binding_ref=generic_binding_ref,
                result_manifest_ref=result_manifest_ref,
                idempotency_key="p0-mismatch-variant-eval",
                variant_ref=variant_a,
                evaluation_ref=eval_b,
            )

        with runtime._database.read() as connection:
            for table in (
                "rg_variant_runs",
                "rg_evaluation_attempts",
                "rg_experiment_input_bindings",
                "rg_experiment_asset_roles",
                "rg_target_measurement_attempt_bindings",
            ):
                count = connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
                assert count == 0, f"Expected 0 rows in {table} after rejection, got {count}"
    finally:
        runtime.close()


def test_p1_baseline_bool_vs_int_conflict_detected_and_diffed(tmp_path: Path) -> None:
    """P1 #2/#7: bool vs int (True vs 1) in method_contract triggers conflict AND names 'threshold' in diff."""
    from meta_research.baseline_identity import resolve_baseline_method_identity

    runtime, lifecycle, memory, _authority, handle, workspace, evidence = _root_finalizer_fixture(
        tmp_path / "p1-bool-vs-int"
    )
    try:
        with runtime._database.write() as connection:
            quest_ref = connection.execute(text("SELECT quest_ref FROM rg_quests LIMIT 1")).scalar_one()
            resolve_baseline_method_identity(
                connection,
                forward={
                    "method_key": "bool_vs_int_method",
                    "method_version": "v1",
                    "method_contract": {"threshold": True},
                },
                quest_ref=quest_ref,
                accepted_at=1.0,
            )
            with pytest.raises(OwnerConflict, match="baseline_method_version_content_conflict") as exc_info:
                resolve_baseline_method_identity(
                    connection,
                    forward={
                        "method_key": "bool_vs_int_method",
                        "method_version": "v1",
                        "method_contract": {"threshold": 1},
                    },
                    quest_ref=quest_ref,
                    accepted_at=2.0,
                )
            assert exc_info.value.details.get("diff_keys") == ["threshold"]
            assert exc_info.value.details.get("path") == "baseline_forward_contract.method_contract.threshold"
    finally:
        runtime.close()


def test_p1_verify_only_never_leaks_target_content_issue_and_single_issue_is_bounded() -> None:
    """P1 #4/#5: root_work_items(verify_only=True) raises plain OwnerConflict (never TargetContentIssue)
    on runs=[], and combine_target_content_issues bounds a single 17KB issue to <= 4096 chars."""
    from meta_research.formal_entities import combine_target_content_issues, root_work_items
    from meta_research.target_content_issue import TargetContentIssue

    with pytest.raises(OwnerConflict) as exc_info:
        root_work_items(
            payload={"measurement_ref": "meas_1", "variant_run_ref": "vr_1"},
            identities={"protocol_version_ref": "pv_1"},
            result_document={"runs": []},
            verify_only=True,
        )
    assert not isinstance(exc_info.value, TargetContentIssue)

    oversized = TargetContentIssue("target_formal_variant_declaration_invalid", {})
    oversized.feedback = "x" * 17_000
    combined = combine_target_content_issues([oversized])
    assert combined.feedback is not None
    assert len(combined.feedback) <= 4096
    assert combined.feedback.endswith("...[truncated]")
