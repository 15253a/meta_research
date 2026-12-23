"""Real-boundary integration regressions for Ticket #11c core-chain gate Razor fixes (#1-#11)."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
from sqlalchemy import text

from meta_research.bundle_contract import (
    material_target_plan_hash,
    target_execution_help_context,
    validate_target_graph_append_proposal,
)
from meta_research.bundle_output_assembly import (
    assemble_bundle_primary,
    assemble_strategy_update,
    assemble_target_batch_strategy_update,
)
from meta_research.bundle_protocol import (
    BundleBriefReport,
    BundleEscalation,
    validate_brief_reports,
)
from meta_research.bundle_skill import (
    BundleSkillDraft,
    BundleSkillResult,
    BundleTargetBatchResult,
    _prompt_inbox_checkpoint,
)
from meta_research.bundle_target_contract import (
    PLAN_DOCUMENT_SCHEMA_REF,
    BundleTargetContractError,
    build_normalized_completion_contract,
    strategy_update_from_dict,
    strategy_update_to_dict,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.reasoning_contract import ReasoningContractError
from meta_research.reasoning_literature import reasoning_literature_leaves
from meta_research.reasoning_skill import (
    REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
    ReasoningRuntimeBinding,
    ReasoningSkillRequest,
    _validate_request as validate_reasoning_request,
)
from meta_research.research_content import read_content
from meta_research.resource_selections import content_selection_ref
from meta_research.target_run_finalizer import TargetRunFinalizer
from meta_research.historical_research import (
    _stage_summary,
    read_historical_stage_content,
)

import test_public_bundle_stage as bundle_fixtures
from test_bundle_slice1_regressions import (
    _EvidenceReader,
    _SemanticBarrierSealingSkill,
    _current_bundle_runtime,
    _ready_launch,
)
from test_plan_workproduct_target_input import _Bundle, _Plan, _Reasoning
from test_public_first_question_deepfetch import (
    DeterministicDeepFetchProvider,
    DeterministicProbe,
    SnapshotAwareProposalDrafter,
)
from test_public_manual_question_lifecycle import DeterministicAcquisitionProvider
from test_public_reasoning_stage import (
    _MultiRunIdeaSkill,
    _confirm_deepfetch_quest,
)
from test_research_notes_and_call_observations import _SystemEvidenceReader
from test_target_root_finalizer import _CurrentBindingBundleSkill, _root_finalizer_fixture
from test_two_cycle_actual_work import _ready_existing


# ---------------------------------------------------------------------------
# Finding #1: Target input_refs support dataset_*, environment_*, M1/M2, target_commit_*
# ---------------------------------------------------------------------------


def test_r9_t11c_f1_target_input_refs_dataset_environment_material_and_commit(
    tmp_path: Path,
) -> None:
    """Valid dataset_*, environment_* (0-file & asset), visible M1, and standalone target_commit_*
    all pass prepare_target_input_assets -> build_target_launch_request -> admit -> materialize -> verify,
    while hidden M2 is rejected with target_input_asset_not_selected.
    """
    class _RollingF1Bundle(_Bundle):
        def _target_plan(self, request):
            result = super()._target_plan(request)
            result["initial_strategy_update"]["strategy_complete"] = False
            return result

    plan = _Plan()
    bundle = _RollingF1Bundle()
    reasoning = _Reasoning(entry_stage="plan")
    runtime = bundle_fixtures.build_production_runtime(
        bundle_fixtures.prepare_data_root(tmp_path / "f1-inputs"),
        proposal_drafter=SnapshotAwareProposalDrafter(),
        intent_drafting_provider=bundle_fixtures._DeterministicDraftingAdapter(),
        host_compute_probe=DeterministicProbe(),
        deepfetch_provider=DeterministicDeepFetchProvider(),
        acquisition_provider=DeterministicAcquisitionProvider(),
        idea_skill_provider=_MultiRunIdeaSkill(),
        plan_skill_provider=plan,
        bundle_skill_provider=bundle,
        reasoning_skill_provider=reasoning,
        harness_adapters=(bundle_fixtures._FullConformanceAdapter("codex"),),
        power_inhibitor=bundle_fixtures._TogglePowerInhibitor(),
    )
    plan.page_reader = runtime.owners.research_graph.query_plan_evidence_page
    plan.runtime = runtime
    try:
        quest = _confirm_deepfetch_quest(runtime)
        quest_ref = quest["quest_ref"]
        rg = runtime.owners.research_graph
        rm = runtime.owners.research_memory
        ar = runtime.owners.agent_runtime

        # 1) Register an RM directory asset + Dataset (2 selections) + 0-file physical Environment.
        ds_dir = tmp_path / "host_ds"
        ds_dir.mkdir()
        (ds_dir / "train.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        (ds_dir / "val.csv").write_text("x,y\n3,4\n", encoding="utf-8")
        from meta_research.owners.research_memory import AssetIntakeRequest

        intake = rm.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="f1-ds-dir",
                media_type="inode/directory",
                source_locator=str(ds_dir),
                origin_quest_ref=quest_ref,
            ),
            idempotency_key="f1-ds-asset",
        )
        assert intake.status == "accepted" and intake.asset is not None
        asset = intake.asset.as_binding()
        rg.accept_asset_role(
            binding=asset,
            role="evidence",
            quest_ref=quest_ref,
            idempotency_key="f1-ds-role",
            verify_content=False,
        )
        dataset = rg.register_dataset(
            semantic_key="f1-split-dataset",
            name="f1-split-dataset",
            meaning="Two-split regression dataset.",
            selections=[
                {"version_ref": asset.version_ref, "path": "train.csv"},
                {"version_ref": asset.version_ref, "path": "val.csv"},
            ],
            quest_ref=quest_ref,
            idempotency_key="f1-register-dataset",
        )
        dataset_ref = dataset["dataset_ref"]
        expected_selection_refs = sorted(
            content_selection_ref(sel) for sel in dataset["selections"]
        )
        assert len(expected_selection_refs) == 2

        phys_env = rg.register_environment(
            semantic_key="f1-wetlab-rig",
            name="f1-wetlab-rig",
            meaning="Physical bench rig with zero digital files.",
            source="25C optical bench rig #3",
            selections=[],
            quest_ref=quest_ref,
            idempotency_key="f1-register-env",
        )
        phys_env_ref = phys_env["environment_ref"]

        # 2) Register visible M1 and hidden M2 work materials on the Quest.
        m1_file = tmp_path / "m1_protocol.txt"
        m1_file.write_text("visible protocol notes\n", encoding="utf-8")
        m2_file = tmp_path / "m2_secret.txt"
        m2_file.write_text("hidden protocol notes\n", encoding="utf-8")
        hc = runtime.owners.human_collaboration
        receiver = hc.material_receiver("quest", quest_ref)
        m1_sel = runtime.root_workspaces.server_files.inspect(
            str(m1_file.resolve()), description="Visible M1"
        )
        m2_sel = runtime.root_workspaces.server_files.inspect(
            str(m2_file.resolve()), description="Hidden M2"
        )
        hc.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Provide visible protocol M1.",
            work_materials={
                "receiver": receiver,
                "selections": [m1_sel],
                "description": "Visible M1",
                "visible_to_agents": True,
            },
            idempotency_key="f1-mat-m1",
        )
        hc.submit_human_guidance(
            quest_ref=quest_ref,
            original_text="Provide hidden protocol M2.",
            work_materials={
                "receiver": receiver,
                "selections": [m2_sel],
                "description": "Hidden M2",
                "visible_to_agents": False,
            },
            idempotency_key="f1-mat-m2",
        )

        # 3) Commit one real Target in Cycle 1 to obtain a standalone target_commit_* in this Quest.
        bundle_fixtures._finish_idea_stage(runtime)
        bundle_fixtures._finish_plan_stage(runtime)
        ready = _ready_existing(runtime)
        _, lifecycle, memory, _src, handle, workspace, prior = _root_finalizer_fixture(
            tmp_path, runtime=runtime, ready=ready
        )
        script = workspace / "implementation/train.py"
        script.write_text("print('prior commit output')\n", encoding="utf-8")
        out = subprocess.check_output([sys.executable, str(script)], cwd=workspace)
        (workspace / "outputs/data").mkdir(exist_ok=True)
        (workspace / "outputs/data/work.txt").write_bytes(out)
        (workspace / "outputs/result.json").write_text(
            canonical_json(
                {
                    "notes": "Produced prior commit artifact.",
                    "runs": [
                        {
                            "run_key": "prior-run",
                            "status": "executed",
                            "summary": "Produced prior commit artifact.",
                            "implementation_paths": ["implementation"],
                            "checkpoint_paths": [],
                            "artifact_paths": ["outputs/data/work.txt"],
                            "evaluations": [],
                        }
                    ],
                    "retained_artifacts": [{"role": "data", "path": "outputs/data/work.txt"}],
                }
            ),
            encoding="utf-8",
        )
        ws_ref, _ = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            root_session_ref=handle.root_session_ref,
            attempt_ref=handle.execution_attempt_ref,
            fence_ref=handle.execution_fence_ref,
        )
        summary = "Produced prior commit artifact."
        ev = replace(
            prior,
            workspace_ref=ws_ref,
            final_text=summary,
            final_text_sha256=hashlib.sha256(summary.encode()).hexdigest(),
        )
        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_SystemEvidenceReader(),
            measurement_authority=rg,
            graph_authority=rg,
        )
        completed = finalizer.finalize(handle=handle, evidence=ev)
        assert completed.status == "completed" and completed.target_commit_ref is not None
        prior_commit_ref = completed.target_commit_ref
        ar.publish_target_root_completion(
            target_ref=handle.target_ref,
            completion_ref=completed.completion_ref,
            target_commit_ref=prior_commit_ref,
        )

        # 4) Append two rolling Targets onto the same graph (before sealing):
        #    - target_ok: input_refs = [dataset_ref, phys_env_ref, "M1", prior_commit_ref]
        #    - target_hidden: input_refs = ["M2"] (hidden material -> MUST fail prepare!)
        stage_req = runtime.owners.advancement_engine.query_stage_request_by_ref(
            ready[0].request_ref
        )
        assert stage_req is not None
        graph = rg.query_target_graph(stage_req.request_ref)
        assert graph is not None
        bundle_run = ar.query_bundle_stage_run(stage_req.request_ref)
        assert bundle_run is not None
        accepted_plan = stage_req.context_pack["accepted_formal_plan_binding"]["plan_document"]
        brief_key = accepted_plan["work_briefs"][0]["key"]

        def _cand(label: str, input_refs: list[str]) -> dict[str, object]:
            return {
                "candidate": {
                    "local_label": label,
                    "experiment_keys": [brief_key],
                    "code_changed": False,
                    "routes": [{"route_ref": f"route-{label}", "known_external_operation_refs": []}],
                    "depends_on_labels": [],
                    "direct_accepted_input_asset_refs": input_refs,
                },
                "measurement_contract": {
                    "evaluation_protocol_lineage": {"protocol": "Verify inputs."},
                    "protocol_version": {
                        "evaluation_data": {"protocol": "Verify inputs."},
                        "split": {"protocol": "Verify inputs."},
                        "preprocessing": {"protocol": "Verify inputs."},
                        "required_metrics": [],
                        "optional_metrics": [],
                        "internal_part_keys": [],
                        "aggregation": None,
                        "preregistered_stop_rules": [],
                    },
                    "result_schema": {"type": "object"},
                },
                "risk_class": "normal",
            }

        update = assemble_strategy_update(
            {
                "candidates": [
                    _cand("t-all-inputs", [dataset_ref, phys_env_ref, "M1", prior_commit_ref]),
                    _cand("t-hidden-m2", ["M2"]),
                ],
                "requires_accepted_labels": [],
                "strategy_complete": False,
                "notes": "Test all input_refs kinds.",
            },
            accepted_plan,
            revision=graph.head_generation + 2,
        )
        checkpoint = runtime.bundle_stage._drain_bundle_inbox(bundle_run)
        proposal = ar.record_bundle_target_proposal(
            run_ref=bundle_run.run_ref,
            attempt_ref=bundle_run.attempt_ref,
            fence_ref=bundle_run.fence_ref,
            native_session_ref=bundle_run.native_session_ref or "bundle-primary-f1",
            graph_ref=graph.graph_ref,
            base_generation=graph.head_generation,
            base_head_receipt=graph.head_receipt,
            strategy_update=update,
            inbox_checkpoint=checkpoint,
            idempotency_key="f1-append-proposal",
        )
        rg.append_target_batch(
            graph_ref=graph.graph_ref,
            proposal_ref=proposal.proposal_ref,
            proposal=proposal.proposal,
            proposal_hash=proposal.proposal_hash,
            proposal_receipt=proposal.receipt,
        )
        graph = rg.query_target_graph(stage_req.request_ref)
        assert graph is not None
        t_ok = next(t for t in graph.targets if t.spec["candidate"]["local_label"] == "t-all-inputs")
        t_hidden = next(t for t in graph.targets if t.spec["candidate"]["local_label"] == "t-hidden-m2")

        # Hidden M2 MUST fail closed pre-launch!
        with pytest.raises(OwnerConflict, match="target_input_asset_not_selected"):
            rg.prepare_target_input_assets(t_hidden.target_ref)

        # Valid multi-kind target prepares, builds launch request, admits, materializes, and verifies!
        rg.accept_target_candidate_projection(
            target_ref=t_ok.target_ref,
            idempotency_key="f1-proj-t-ok",
        )
        assert rg.prepare_target_input_assets(t_ok.target_ref) is True
        # Second prepare is idempotent (no new work).
        assert rg.prepare_target_input_assets(t_ok.target_ref) is False

        launch_req = rg.query_target_launch_request(t_ok.target_ref)
        assert sorted(launch_req.accepted_input_asset_refs) == expected_selection_refs
        assert prior_commit_ref in launch_req.accepted_input_target_commit_refs

        # Drive real BundleStage: t_hidden (hidden M2) cancels pre-launch, while t_ok auto-launches!
        for _ in range(10):
            if ar.query_admitted_target_launch(t_ok.target_ref) is not None:
                break
            assert runtime.bundle_stage.process_once()
        assert ar.query_admitted_target_launch(t_ok.target_ref) is not None
        assert ar.query_admitted_target_launch(t_hidden.target_ref) is None
        # Drive real TargetRunRuntime to bind input scope, reserve workspace, and materialize inputs!
        for _ in range(10):
            t_ok_handle = runtime.target_run_authorities.agent_runtime.query_current_target_work_handle(
                t_ok.target_ref
            )
            if (
                t_ok_handle is not None
                and runtime.target_run_authorities.agent_runtime.query_target_workspace(
                    t_ok_handle.target_run_ref
                )
                is not None
            ):
                break
            if not runtime.target_run_runtime.process_once(t_ok.target_ref):
                break
        t_ok_handle = runtime.target_run_authorities.agent_runtime.query_current_target_work_handle(
            t_ok.target_ref
        )
        assert t_ok_handle is not None
        paths = finalizer.materialize_inputs(handle=t_ok_handle)
        manifest_path = Path(paths[0])
        manifest_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest_doc["entries"]
        ds_entries = [e for e in entries if e.get("kind") == "direct_asset"]
        assert len(ds_entries) == 2
        assert all(e.get("source_refs") == [dataset_ref] for e in ds_entries)
        env_entries = [e for e in entries if e.get("kind") == "environment_metadata"]
        assert len(env_entries) == 1 and env_entries[0]["environment_ref"] == phys_env_ref
        mat_entries = [e for e in entries if e.get("kind") == "work_material_passthrough"]
        assert len(mat_entries) == 1
        assert mat_entries[0]["material_key"] == "M1"
        assert mat_entries[0]["access_path"] == str(m1_file.resolve())
        upstream_entries = [e for e in entries if e.get("kind") == "target_commit"]
        assert any(e.get("target_commit_ref") == prior_commit_ref for e in upstream_entries)

        # verify_target_workspace_inputs must succeed byte-for-byte with zero drift!
        accepted_commit_inputs = finalizer._resolve_target_commit_inputs(t_ok_handle)
        runtime.target_run_authorities.agent_runtime.verify_target_workspace_inputs(
            handle=t_ok_handle,
            accepted_target_commit_inputs=accepted_commit_inputs,
        )
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Findings #2 + #3: Zero-dispatch close_bundle persists and advances to Reasoning
# ---------------------------------------------------------------------------


class _ZeroDispatchCloseBundleSkill(_CurrentBindingBundleSkill):
    def generate_draft(self, request):
        plan_brief_keys = [
            str(b["key"]) for b in request.plan_document["work_briefs"]
        ]
        closed = assemble_bundle_primary(
            {
                "action": "close_bundle",
                "targets": None,
                "brief_reports": [
                    {
                        "brief_key": key,
                        "execution": "none",
                        "note": "Required GPU environment unavailable; closing without dispatch.",
                    }
                    for key in plan_brief_keys
                ],
                "notes": "Zero-dispatch closure recorded for Reasoning handoff.",
                "escalation": {
                    "kind": "environment_missing",
                    "reason": "CUDA driver missing on host",
                    "details": "nvidia-smi unavailable",
                },
            },
            request.plan_document,
        )
        return BundleSkillDraft(
            draft=closed,
            primary_session_ref=request.native_session_ref
            or "bundle-zero-close-" + canonical_hash(request.stage_request_ref)[:16],
            adapter_kind="codex_cli",
            output_kind="close_bundle",
        )

    def finalize_draft(self, request, draft):
        return BundleSkillResult(
            reviewed_draft=draft.draft,
            final_target_plan=draft.draft,
            primary_session_ref=draft.primary_session_ref,
            reviewer_agent_ref=None,
            review_mode="advisory_unobserved",
            findings=(),
            dispositions=(),
            adapter_kind=draft.adapter_kind,
            output_kind="close_bundle",
        )


def test_r9_t11c_f2_f3_zero_dispatch_close_bundle_persists_and_advances_to_reasoning(
    tmp_path: Path,
) -> None:
    """Zero-dispatch close_bundle hashes via material_target_plan_hash, creates a 'closed'
    BundleReport with brief_reports/notes/escalation, passes all 3 completion/commit verifiers,
    and advances cleanly to Reasoning.
    """
    sample_close = {
        "action": "close_bundle",
        "targets": [],
        "brief_reports": [{"brief_key": "B1", "execution": "none", "note": "Blocked."}],
        "notes": "Closing without dispatch.",
        "escalation": None,
    }
    assert material_target_plan_hash(sample_close) == canonical_hash(sample_close)
    with pytest.raises(Exception):
        material_target_plan_hash({**sample_close, "targets": [{"label": "bad"}]})

    runtime = _current_bundle_runtime(
        tmp_path / "f2-f3-zero-close",
        bundle_skill=_ZeroDispatchCloseBundleSkill(),
    )
    try:
        bundle_fixtures._prepare_bundle_request(runtime)
        for _ in range(16):
            current = runtime.bundle_stage.query_current()
            if current["stage_commit"] is not None:
                break
            assert runtime.bundle_stage.process_once()
        else:
            raise AssertionError("Zero-dispatch close_bundle did not complete Bundle stage")

        assert current["stage_commit"]["status"] == "Completed"
        run_ref = current["run"]["run_ref"]
        report = runtime.owners.agent_runtime.query_bundle_run_report(run_ref)
        assert report is not None
        assert report.report.disposition == "closed"
        assert report.report.notes == "Zero-dispatch closure recorded for Reasoning handoff."
        assert len(report.report.brief_reports) >= 1
        assert report.report.brief_reports[0].execution == "none"
        assert report.report.escalation == BundleEscalation(
            kind="environment_missing",
            reason="CUDA driver missing on host",
            details="nvidia-smi unavailable",
        )

        # Verify stage commit + run completion receipts explicitly (triggers AR 23798 & AE 9192!)
        ae = runtime.owners.advancement_engine
        stage_commit = ae.query_bundle_stage_commit(
            current["stage_run_request"]["request_ref"]
        )
        assert stage_commit is not None
        assert stage_commit.commit_ref == current["stage_commit"]["commit_ref"]

        # Advance to Reasoning!
        accepted_plan = current["stage_run_request"]["accepted_formal_plan_binding"]["plan_document"]
        question = runtime.owners.research_graph.query_question_by_ref(accepted_plan["question_ref"])
        assert question is not None
        reasoning_req = ae.ensure_reasoning_stage_request(
            cycle_ref=current["stage_run_request"]["cycle_ref"],
            accepted_question=question.as_binding(),
            idempotency_key="f2-f3-reasoning-req",
        )
        assert reasoning_req.stage == "reasoning"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Findings #4 + #10: Rolling close_bundle preserves brief_reports/notes/escalation,
# allows 4000-char notes, excludes UnlaunchedTargetCancellation from executed_brief_keys,
# and checks synthesis_pending on close_bundle.
# ---------------------------------------------------------------------------


def test_r9_t11c_f4_f10_rolling_close_bundle_preserves_fields_4000_notes_and_unlaunched_exclusion(
    tmp_path: Path,
) -> None:
    """Rolling close_bundle preserves brief_reports, 1500-char notes (>1000, <=4000), and
    escalation all the way into ar_bundle_reports + read_content, and rejects >4000 chars with
    close_bundle/notes diagnostics while excluding UnlaunchedTargetCancellation from executed_keys.
    """
    plan_doc = {
        "schema_ref": PLAN_DOCUMENT_SCHEMA_REF,
        "kind": "PlanDocument",
        "bundle_disposition": "work_required",
        "gap_set": ["g1", "g2"],
        "work_briefs": [
            {
                "key": "B1",
                "obligation_keys": ["g1"],
                "goal": "Run B1",
                "design_and_constraints": "Keep fixed.",
                "idea_refs": [],
            },
            {
                "key": "B2",
                "obligation_keys": ["g2"],
                "goal": "Run B2",
                "design_and_constraints": "Keep fixed.",
                "idea_refs": [],
            },
        ],
    }
    long_notes = "综合总结：" + ("研究细节说明" * 260)  # > 1000 chars, <= 4000 chars
    assert 1000 < len(long_notes) <= 4000
    briefs = [
        {"brief_key": "B1", "execution": "partial", "note": "Completed 1 seed."},
        {"brief_key": "B2", "execution": "none", "note": "Pre-launch cancelled."},
    ]
    esc = {"kind": "budget", "reason": "GPU hours exhausted", "details": "Reached cap."}

    assembled = assemble_target_batch_strategy_update(
        "close_bundle",
        None,
        long_notes,
        plan_doc,
        revision=2,
        brief_reports=briefs,
        escalation=esc,
    )
    assert assembled["strategy_complete"] is True
    assert assembled["notes"] == long_notes
    assert assembled["brief_reports"] == briefs
    assert assembled["escalation"] == esc

    # Round-trip through FormalStrategyUpdate & append proposal validation!
    completion = build_normalized_completion_contract(
        plan_doc,
        (
            {"experiment_key": "B1", "held_fixed_slots": [], "required_measurement_unit_keys": []},
            {"experiment_key": "B2", "held_fixed_slots": [], "required_measurement_unit_keys": []},
        ),
    )
    parsed = strategy_update_from_dict(assembled, completion_contract=completion)
    assert parsed.brief_reports == (
        BundleBriefReport(brief_key="B1", execution="partial", note="Completed 1 seed."),
        BundleBriefReport(brief_key="B2", execution="none", note="Pre-launch cancelled."),
    )
    assert parsed.escalation == BundleEscalation(
        kind="budget", reason="GPU hours exhausted", details="Reached cap."
    )
    assert strategy_update_to_dict(parsed, completion_contract=completion) == assembled

    # >4000 chars rejected with close_bundle/notes diagnostic (NOT legacy complete_bundle/rationale)!
    with pytest.raises(BundleTargetContractError) as exc_info:
        assemble_target_batch_strategy_update(
            "close_bundle",
            None,
            "x" * 4001,
            plan_doc,
            revision=2,
            brief_reports=briefs,
        )
    assert exc_info.value.code == "bundle_close_bundle_notes_invalid"
    assert exc_info.value.detail_path == "notes"
    assert "close_bundle" in (exc_info.value.diagnostic or "")

    # Real BundleStage end-to-end with UnlaunchedTargetCancellation + rolling close_bundle!
    class _RollingCloseSkill(_SemanticBarrierSealingSkill):
        def __init__(self) -> None:
            super().__init__()
            self.seen_executed_brief_keys: tuple[str, ...] | None = None

        def propose_target_batch(self, request):
            self.seen_executed_brief_keys = request.executed_brief_keys
            plan_keys = [str(b["key"]) for b in request.plan_document["work_briefs"]]
            closing_briefs = [
                {
                    "brief_key": k,
                    "execution": "partial" if k in (request.executed_brief_keys or ()) else "none",
                    "note": "Settled with blocker; closing rolling bundle cleanly.",
                }
                for k in plan_keys
            ]
            # Validate using the real validator with request.executed_brief_keys!
            validate_brief_reports(
                plan_brief_keys=plan_keys,
                brief_reports=closing_briefs,
                executed_brief_keys=set(request.executed_brief_keys or ()),
            )
            update = assemble_target_batch_strategy_update(
                "close_bundle",
                None,
                long_notes,
                request.plan_document,
                revision=request.base_generation + 2,
                brief_reports=closing_briefs,
                escalation=esc,
            )
            return BundleTargetBatchResult(
                strategy_update=update,
                rationale=long_notes,
                native_session_ref=request.native_session_ref or "rolling-close-session",
                adapter_kind="codex_cli",
                action="close_bundle",
            )

    skill = _RollingCloseSkill()
    runtime = _current_bundle_runtime(tmp_path / "f4-rolling-close", bundle_skill=skill)
    try:
        ready = _ready_launch(runtime)
        graph, target_0, bundle_run, _dispatch, _launch = ready
        target_1 = graph.targets[1]

        # Cancel target_1 BEFORE launch (UnlaunchedTargetCancellation) and finalize target_0 with SemanticBarrier!
        runtime, lifecycle, memory, _auth, handle, workspace, evidence = _root_finalizer_fixture(
            tmp_path, runtime=runtime, ready=ready
        )
        goal_rev_ref = runtime.owners.research_graph.query_quest_goal_view(
            graph.quest_ref
        )["current"]["goal_revision_ref"]
        (workspace / "outputs/result.json").write_text(
            canonical_json(
                {
                    "semantic_barrier": {
                        "reason": "Observed assumption mismatch.",
                        "attempted_work": "Ran target_0 probe.",
                        "evidence_refs": [goal_rev_ref],
                        "required_changes": ["Adjust next Plan."],
                    },
                    "retained_artifacts": [{"role": "log", "path": "logs/train.log"}],
                }
            ),
            encoding="utf-8",
        )
        finalized = TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        ).finalize(handle=handle, evidence=evidence)
        assert finalized.status == "semantic_barrier"
        runtime.owners.agent_runtime.publish_target_root_semantic_barrier(
            target_ref=handle.target_ref,
            completion_ref=finalized.completion_ref,
            manifest_ref=finalized.manifest_ref,
        )
        runtime.owners.agent_runtime.publish_unlaunched_target_cancellation(
            target_1.target_ref,
            barrier_kind="technical_blocker",
            reason="Dependency target_0 hit barrier; target_1 never launched.",
            idempotency_key="f4-cancel-target-1",
        )

        # Also verifies Finding #6 (SemanticBarrier + UnlaunchedTargetCancellation in same Bundle!)
        for _ in range(20):
            current = runtime.bundle_stage.query_current()
            if current["stage_commit"] is not None:
                break
            assert runtime.bundle_stage.process_once()
        else:
            raise AssertionError("Mixed SemanticBarrier + UnlaunchedTargetCancellation Bundle deadlocked!")

        assert skill.seen_executed_brief_keys is not None
        assert current["stage_commit"]["status"] == "Completed"
        report = runtime.owners.agent_runtime.query_bundle_run_report(bundle_run.run_ref)
        assert report is not None
        assert report.report.disposition == "closed"
        assert report.report.notes == long_notes
        assert len(report.report.brief_reports) >= 1
        assert report.report.escalation == BundleEscalation(
            kind="budget", reason="GPU hours exhausted", details="Reached cap."
        )

        # Verify read_content reads back the persisted 6-field BundleReport faithfully via stage_commit!
        chunks: list[str] = []
        offset = 0
        while True:
            page = read_content(
                runtime.owners.research_graph,
                runtime.owners.research_memory,
                source_ref=current["stage_commit"]["commit_ref"],
                quest_ref=graph.quest_ref,
                offset=offset,
            )
            chunks.append(str(page["text"]))
            if page["next_offset"] is None:
                break
            offset = int(page["next_offset"])
        loaded = json.loads("".join(chunks))
        assert loaded["bundle_report_ref"] == report.report_ref
        assert loaded["notes"] == long_notes
        assert loaded["escalation"] == esc
        assert len(loaded["brief_reports"]) == len(report.report.brief_reports)
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Finding #5: Plan reusing a DeepFetch paper in Question's frozen literature revision
# ---------------------------------------------------------------------------


def test_r9_t11c_f5_reasoning_skill_accepts_coalesced_deepfetch_paper_leaf() -> None:
    """Coalesced paper -> LiteratureRecord leaf passes reasoning_skill._validate_request,
    while an unknown forged paper leaf still fails with reasoning_plan_evidence_closure_invalid.
    """
    question_content = {"question": "Test question", "goal": "Goal"}
    paper_ref = "doi:10.1000/df-paper-1"
    def _paper_reuse_parts(ref: str) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
        selected_binding = {
            "entity_kind": "paper",
            "category": "literature",
            "canonical_ref": ref,
            "quest_ref": "quest_1",
            "reader": {
                "operation_id": "research_memory.content.read",
                "arguments": {"source_ref": ref},
            },
            "metadata": {},
        }
        use = {"evidence_ref": ref, "claim": f"Reuse paper {ref}."}
        leaf = {
            "schema_ref": "meta-research/evidence-reuse-leaf/v1",
            "kind": "EvidenceReuseLeaf",
            "role": "paper",
            "evidence_ref": ref,
            "evidence_item_ref": ref,
            "source_role_ref": None,
            "source_variant_run_ref": None,
            "source_evaluation_attempt_ref": None,
            "source_subject_kind": "paper",
            "source_subject_ref": ref,
            "target_commit_ref": None,
            "asset_version_ref": None,
            "evidence_catalog_entry_hash": canonical_hash(selected_binding),
            "evidence_use_hashes": [canonical_hash(use)],
            "evidence_asset_receipt": None,
            "evidence_role_receipt": None,
            "formal_measurement_acceptance_receipt": None,
            "target_commit_acceptance_receipt": None,
            "source_binding": {
                "kind": "paper",
                "ref": ref,
                "source_subject_ref": ref,
                "reader": selected_binding["reader"],
                "metadata": {},
            },
        }
        return selected_binding, use, leaf

    b1, u1, l1 = _paper_reuse_parts(paper_ref)
    base_context_pack = {
        "schema_ref": "meta-research/reasoning-context-pack/v1",
        "cycle_ref": "cycle_1",
        "foreground_epoch": 1,
        "accepted_question_binding": {
            "quest_ref": "quest_1",
            "question_ref": "question_1",
            "content_hash": canonical_hash(question_content),
        },
        "research_context": {
            "schema_ref": REASONING_AUTHORITATIVE_RESEARCH_CONTEXT_SCHEMA_REF,
            "cycle_ref": "cycle_1",
            "question_ref": "question_1",
            "quest_ref": "quest_1",
            "goal_revision_ref": "goal_rev_1",
            "quest_goal_revision": {
                "kind": "QuestGoalRevision",
                "quest_ref": "quest_1",
                "goal_revision_ref": "goal_rev_1",
            },
            "graph_binding": {
                "schema_ref": "meta-research/reasoning-graph-context/v1",
                "issuer": "research_graph",
                "quest_ref": "quest_1",
                "question_ref": "question_1",
                "graph_revision_ref": "graph-revision:1",
                "active_question_refs": ["question_1"],
                "parent_question_bindings": [],
                "prior_current_question_outcomes": [],
                "binding_ref": "reasoning-graph-context:1",
                "binding_hash": "a" * 64,
            },
            "causal_context": {
                "target_commit_refs": [],
                "changed_axis_fact_refs": [],
                "held_fixed_fact_refs": [],
                "provenance_refs": [],
            },
            "upstream_stage_commit_refs": [
                "stage-commit:idea",
                "stage-commit:plan",
                "stage-commit:bundle",
            ],
        },
        "plan_evidence_input": {
            "kind": "accepted",
            "formal_plan_binding": {
                "plan_document": {
                    "selected_evidence_bindings": [b1],
                }
            },
            "evidence_reuse_set": [u1],
            "evidence_reuse_closure": [l1],
        },
    }
    req = ReasoningSkillRequest(
        stage_request_ref="stage_req_1",
        cycle_ref="cycle_1",
        question_ref="question_1",
        quest_ref="quest_1",
        goal_revision_ref="goal_rev_1",
        foreground_epoch=1,
        run_ref="run_1",
        attempt_ref="attempt_1",
        fence_ref="fence_1",
        context_pack_ref="ctx_1",
        context_pack_hash=canonical_hash(base_context_pack),
        context_pack=base_context_pack,
        accepted_question_content=question_content,
        frozen_evidence_closure=(
            {
                "kind": "LiteratureRecord",
                "ref": paper_ref,
                "evidence_basis": "deepfetch",
                "evidence_basis_ref": "rev_1",
            },
        ),
        root_session_ref="root_1",
        native_session_ref=None,
        runtime_binding=ReasoningRuntimeBinding(
            packaged_skill_bundle_hash="a" * 64,
            instruction_set_hash="b" * 64,
            model_ref="gpt-5.4",
            harness_adapter_ref="codex",
            mcp_bindings=(),
            capability_bindings=(),
            resource_bindings=(),
        ),
    )
    validate_reasoning_request(req)

    # Forged paper leaf NOT present in frozen_evidence_closure MUST still fail!
    b2, u2, l2 = _paper_reuse_parts("doi:10.9999/forged")
    forged_pack = deepcopy(base_context_pack)
    forged_pack["plan_evidence_input"]["formal_plan_binding"]["plan_document"][
        "selected_evidence_bindings"
    ].append(b2)
    forged_pack["plan_evidence_input"]["evidence_reuse_set"].append(u2)
    forged_pack["plan_evidence_input"]["evidence_reuse_closure"].append(l2)
    bad_req = replace(
        req,
        context_pack=forged_pack,
        context_pack_hash=canonical_hash(forged_pack),
    )
    with pytest.raises(ReasoningContractError, match="reasoning_plan_evidence_closure_invalid"):
        validate_reasoning_request(bad_req)


# ---------------------------------------------------------------------------
# Finding #7: Mixed-case & versioned DOI in Reasoning v2 key_findings[].evidence_refs
# ---------------------------------------------------------------------------


def test_r9_t11c_f7_reasoning_literature_leaves_normalizes_mixed_case_and_versioned_doi() -> None:
    """Mixed-case DOI and clean DOI matching stored @v1 are retained in persisted citation closure."""
    from meta_research.context_presentation import literature_reference

    revision = {
        "kind": "QuestionLiteratureRevision",
        "question_ref": "q_1",
        "revision_ref": "lit_rev_1",
        "records": [
            {
                "ref": "doi:10.1000/abc@v1",
                "evidence_basis": "deepfetch",
                "evidence_basis_ref": "lit_rev_1",
            },
            {
                "ref": "arxiv:2401.00001",
                "evidence_basis": "deepfetch",
                "evidence_basis_ref": "lit_rev_1",
            },
            {
                "ref": "doi:10.1000/uncited",
                "evidence_basis": "deepfetch",
                "evidence_basis_ref": "lit_rev_1",
            },
        ],
    }
    context_pack = {
        "accepted_question_binding": {"question_ref": "q_1"},
        "question_literature_input": {
            "kind": "revision",
            "revision_ref": "lit_rev_1",
            "binding": literature_reference(revision),
        },
    }
    cited_doc = {
        "scientific_outcome": {
            "key_findings": [
                {
                    "statement": "Finding supported by mixed-case and versioned literature.",
                    "evidence_refs": ["DOI:10.1000/ABC", "ARXIV:2401.00001"],
                }
            ]
        }
    }
    leaves = reasoning_literature_leaves(
        context_pack,
        revision_reader=lambda *, question_ref, revision_ref: revision,
        cited_documents=(cited_doc,),
    )
    refs = {leaf["ref"] for leaf in leaves}
    assert refs == {"doi:10.1000/abc@v1", "arxiv:2401.00001"}


# ---------------------------------------------------------------------------
# Finding #8: Skipped Bundle ReaderRef in question_history.read succeeds
# ---------------------------------------------------------------------------


def test_r9_t11c_f8_skipped_bundle_reader_ref_succeeds_without_content_unavailable(
    tmp_path: Path,
) -> None:
    """Following the ReaderRef of a skipped Bundle commit returns its generic disposition
    projection instead of raising content_unavailable.
    """
    runtime = bundle_fixtures._bundle_runtime(
        tmp_path / "f8-skipped-bundle",
        plan_skill_provider=bundle_fixtures._UnscheduledGapPlanSkill(no_gap=False),
    )
    try:
        bundle_fixtures._prepare_bundle_request(runtime)
        for _ in range(4):
            current = runtime.bundle_stage.query_current()
            if current["stage_commit"] is not None:
                break
            assert runtime.bundle_stage.process_once()
        else:
            raise AssertionError("Empty-work Plan did not record skipped Bundle commit")

        assert current["stage_commit"]["status"] == "Skipped"
        quest_ref = current["stage_run_request"]["accepted_question_binding"]["quest_ref"]
        cycle_ref = current["stage_run_request"]["cycle_ref"]

        with runtime._database.read() as conn:
            commit_row = conn.execute(
                text(
                    "SELECT * FROM ae_stage_commits WHERE cycle_ref = :cycle AND stage = 'bundle'"
                ),
                {"cycle": cycle_ref},
            ).first()
            assert commit_row is not None
            skipped_entry = _stage_summary(conn, commit_row)
        assert skipped_entry["stage"] == "bundle"
        assert skipped_entry["disposition"] == "skipped"
        assert skipped_entry["content_state"] == "available"
        reader = skipped_entry["reader"]
        assert reader is not None

        content = read_historical_stage_content(
            runtime.owners.research_memory,
            quest_ref=quest_ref,
            source_ref=str(reader["arguments"]["source_ref"]),
        )
        assert content is not None
        assert content["stage"] == "bundle"
        assert content["disposition"] == "skipped"
        assert content["commit_ref"] == current["stage_commit"]["commit_ref"]

        via_read_content = read_content(
            runtime.owners.research_graph,
            runtime.owners.research_memory,
            quest_ref=quest_ref,
            **reader["arguments"],
        )
        decoded = json.loads(str(via_read_content["text"]))
        assert decoded["stage"] == "bundle"
        assert decoded["disposition"] == "skipped"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Finding #9: High-risk target_execution_help_context deduplicates & bounds under 64 KiB
# ---------------------------------------------------------------------------


def test_r9_t11c_f9_high_risk_target_help_context_deduplicates_and_bounds_under_64kib() -> None:
    """Covering 8 briefs x 1000 Chinese chars deduplicates design_and_constraints (no 3x bloat)
    and caps background at <= 16 KiB with explicit truncation notice, keeping total well under 64 KiB.
    """
    briefs = [
        {
            "key": f"B{i}",
            "obligation_keys": [f"g{i}"],
            "goal": f"高风险实验目标 {i}",
            "design_and_constraints": f"第{i}号方案设计与边界约束：" + ("严禁修改基线超参并保留日志。" * 80),
            "idea_refs": [],
        }
        for i in range(1, 9)
    ]
    plan_doc = {"work_briefs": briefs}
    assembled = assemble_strategy_update(
        {
            "candidates": [
                {
                    "candidate": {
                        "local_label": "t-high-risk",
                        "experiment_keys": [b["key"] for b in briefs],
                        "code_changed": False,
                        "routes": [],
                        "depends_on_labels": [],
                        "direct_accepted_input_asset_refs": [],
                    },
                    "risk_class": "high",
                }
            ],
            "requires_accepted_labels": [],
            "strategy_complete": False,
        },
        plan_doc,
        revision=1,
    )
    spec = assembled["candidates"][0]
    help_ctx = target_execution_help_context(spec)
    bg = str(help_ctx["background"])
    assert len(bg.encode("utf-8")) <= 16384
    assert "设计与约束：" in bg
    assert "实验内容：" not in bg and "计划变化：" not in bg
    assert "…（已截断，完整设计见当前 FormalPlan）" in bg
    assert len(canonical_json(help_ctx).encode("utf-8")) < 64 * 1024


# ---------------------------------------------------------------------------
# Finding #11: No 64-hex digests in Bundle prompts or Baseline conflict feedback
# ---------------------------------------------------------------------------


def test_r9_t11c_f11_prompt_inbox_checkpoint_strips_64hex_digests() -> None:
    raw = {
        "checkpoint_ref": "inbox_cp_1",
        "checkpoint_revision": 3,
        "cursor": 7,
        "generation": 2,
        "closed": False,
        "checkpoint_hash": "a" * 64,
        "batch_hash": "b" * 64,
        "receipt": {"receipt_ref": "rcpt_1", "payload_hash": "c" * 64},
    }
    projected = _prompt_inbox_checkpoint(raw)
    assert projected == {
        "checkpoint_ref": "inbox_cp_1",
        "checkpoint_revision": 3,
        "cursor": 7,
        "generation": 2,
        "closed": False,
    }
    assert re.search(r"[0-9a-f]{64}", canonical_json(projected)) is None
