"""Batch C regression fixtures (F4, F5, F6, F8-C, presentation denoising) derived from r8 trajectory."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest
from sqlalchemy import text

import meta_research.context_presentation as presentation
from meta_research.bundle_batch_view import (
    continue_batch_reading_context,
    render_delta_batch_reading_context,
)
from meta_research.bundle_skill import (
    BundleTargetBatchResult,
    _target_batch_schema,
    validate_bundle_target_batch_result,
)
from meta_research.bundle_source_projection import target_commit_projection
from meta_research.context_presentation import (
    evidence_discovery_summary,
    literature_reference,
    reasoning_handoff_reference,
    stage_context_view,
)
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.research_content import discover_literature, read_content
from meta_research.rg_overview import RG_OVERVIEW_MAX_BYTES, build_rg_overview
from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
from meta_research.semantic_owner_gateway import (
    BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
    REASONING_ROOT_SEMANTIC_OPERATION_IDS,
    ROOT_AGENT_SEMANTIC_OPERATION_IDS,
)
from meta_research.target_commit_evidence import TargetCommitEvidenceCatalog
from test_bundle_input_drift_recovery import _adapter as _bundle_adapter
from test_bundle_input_drift_recovery import _output as _bundle_output
from test_bundle_input_drift_recovery import _request as _bundle_request
from test_formal_run_snapshots import _scenario
from test_gemini_batch_delta import _source_readers
from test_stage_resource_handoff import _accept, _accepted, _bundle_channel, _call


_R8_RESEARCH_NOTE_MD = (
    "# State HMM Fold 0 Attribution & Local Temporal Window Diagnosis\n\n"
    "Official baselines reproduced within 4 decimal places: DeepLIFT Zeros "
    "(CPD=0.1672, AUP=0.9355, AUR=0.3340), DeepLIFT Average (CPD=0.1038, AUP=0.9355, AUR=0.3340), "
    "Integrated Gradients (CPD=0.1035, AUP=0.9347, AUR=0.3294), GradSHAP (CPD=0.1045, AUP=0.8925, AUR=0.2902).\n\n"
    "Local temporal window-5 aggregation improves DeepLIFT AUR from 0.3340 to 0.4998 (+0.1658) "
    "while lowering CPD from 0.1038 to 0.0796, and improves GradSHAP AUR to 0.4819.\n"
)


def _r8_five_run_scenario(tmp_path: Path):
    """Build a real TargetCommit with 5 formal metric evaluations, research-note.md, notes, and 3 candidate families."""

    def mutate(doc: dict[str, object]) -> None:
        doc["notes"] = (
            "All 5 fold-0 evaluations completed cleanly on fixed classifier_0_42 (seed=42); "
            "window-5 temporal smoothing consistently raises AUR (+0.1658 DeepLIFT, +0.1926 GradSHAP)."
        )
        doc["runs"] = [
            {
                "run_key": "fold0-official-baselines",
                "status": "executed",
                "summary": "Official baseline runs reproduced.",
                "implementation_paths": ["implementation/v1"],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run1.txt", "outputs/data/run2.txt"],
                "evaluations": [
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.3340},
                        "summary": "Official DeepLIFT (Average) matches reference baseline (CPD=0.1038, AUP=0.9355, AUR=0.3340).",
                        "verdict": "baseline_verified",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.3294},
                        "summary": "Official Integrated Gradients baseline reproduced (CPD=0.1035, AUP=0.9347, AUR=0.3294).",
                        "verdict": "baseline_verified",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.2902},
                        "summary": "Official GradSHAP baseline reproduced (CPD=0.1045, AUP=0.8925, AUR=0.2902).",
                        "verdict": "baseline_verified",
                    },
                ],
            },
            {
                "run_key": "fold0-local-temporal-ablation",
                "status": "executed",
                "summary": "Reproduced official baselines and verified local window-5 temporal aggregation gain.",
                "implementation_paths": ["implementation/v2"],
                "local_inputs": [
                    {"producer_run_key": "fold0-official-baselines", "artifact_path": "outputs/data/run1.txt"}
                ],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run2.txt", "outputs/analysis/research-note.md"],
                "evaluations": [
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.4998},
                        "summary": "DeepLIFT window-5 raises AUR +0.1658 (0.4998) and reduces CPD -0.0242.",
                        "verdict": "improved",
                    },
                    {
                        "status": "executed",
                        "metrics": {"metric:effect": 0.4819},
                        "summary": "GradSHAP window-5 reproduces temporal smoothing AUR gain (+0.1926 -> 0.4819).",
                        "verdict": "improved",
                    },
                ],
            },
        ]
        doc["candidates"] = {
            "datasets": [
                {
                    "path": "outputs/data/run1.txt",
                    "semantic_key": "dataset:hmm-fold0-baseline-metrics-table",
                    "summary": "Reusable fold-0 baseline metric table across DeepLIFT, IG, and GradSHAP.",
                },
                {
                    "path": "outputs/data/run2.txt",
                    "semantic_key": "dataset:hmm-fold0-scratch-raw-dump",
                    "summary": "Auxiliary unpromoted scratch dump kept in RM only.",
                },
            ],
            "environments": [
                {
                    "path": "implementation/v2",
                    "semantic_key": "environment:hmm-temporal-attribution-runtime",
                    "summary": "Pinned implementation snapshot for local temporal window attribution.",
                },
                {
                    "path": "implementation/v1",
                    "semantic_key": "environment:legacy-prototype-script",
                    "summary": "Auxiliary baseline script kept in RM only.",
                },
            ],
            "literature": [
                {
                    "path": "outputs/analysis/research-note.md",
                    "paper_id": "arxiv:2301.00001",
                    "title": "Time-Series Saliency Evaluation Benchmark",
                    "source": "arXiv:2301.00001",
                    "fulltext_status": "obtained",
                    "summary": "Defines CPD/AUP/AUR evaluation protocol for temporal saliency.",
                },
                {
                    "paper_id": "arxiv:2301.00002",
                    "title": "Secondary Unpromoted Reference",
                    "source": "arXiv:2301.00002",
                    "fulltext_status": "missing",
                    "summary": "Not selected for RG promotion.",
                },
            ],
        }

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, mutate)
    workspace_path = Path(evidence.workspace_path) if hasattr(evidence, "workspace_path") else None
    if workspace_path is None:
        # Locate target workspace from AR so we write outputs/analysis/research-note.md before finalize.
        _, ws_dir = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            root_session_ref=handle.root_session_ref,
            attempt_ref=handle.execution_attempt_ref,
            fence_ref=handle.execution_fence_ref,
        )
        workspace_path = Path(ws_dir)
    note_file = workspace_path / "outputs" / "analysis" / "research-note.md"
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text(_R8_RESEARCH_NOTE_MD, encoding="utf-8")
    manifest, accepted = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
    assert getattr(accepted, "target_commit_ref", None) is not None, (
        f"TargetCommit rejected in fixture: {getattr(accepted, 'code', accepted)!r} "
        f"{getattr(accepted, 'feedback', '')!r}"
    )
    graph = runtime.owners.research_graph
    graph_row = graph.query_target_graph(runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])
    commit = next(
        item for item in graph.query_target_commits(graph_row.graph_ref)
        if item.commit_ref == accepted.target_commit_ref
    )
    return runtime, graph_row, handle, manifest, commit


def _collect_forbidden_noise_keys(value: object, *, path: tuple[str, ...] = ()) -> list[str]:
    """Find any internal *_receipt / *_hash keys outside reader descriptors."""
    hits: list[str] = []
    if isinstance(value, dict):
        if (
            "operation_id" in value
            or "operation" in value
            or "semantic_operation_id" in value
        ) and ("arguments" in value or "args" in value or "context_pack_ref" in value):
            return hits
        for k, v in value.items():
            if k in {"reader", "next_reader", "exact_reader", "deepfetch_reader", "readers", "arguments", "args"} or k.endswith(("_reader", "_readers")):
                continue
            if (
                k == "receipt"
                or k.endswith(("_receipt", "_receipt_ref", "_receipt_hash", "_hash", "_hashes"))
                or k in {"eligibility_token_ref"}
            ):
                hits.append(".".join((*path, k)))
            else:
                hits.extend(_collect_forbidden_noise_keys(v, path=(*path, k)))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            hits.extend(_collect_forbidden_noise_keys(item, path=(*path, str(idx))))
    return hits


# ---------------------------------------------------------------------------
# F4: Full 5-metric Target summary + retry retention + no misleading label + complete_bundle
# ---------------------------------------------------------------------------


def test_f4a_bundle_projection_and_retry_keep_all_5_metrics_note_and_short_candidates(tmp_path: Path) -> None:
    runtime, _graph, handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "f4a")
    try:
        rg = runtime.owners.research_graph
        projected = target_commit_projection(commit, research_graph=rg)
        summary = projected.get("result_summary")
        assert isinstance(summary, dict), "target_commit_projection must attach shared result_summary"
        runs = summary["formal_runs"]
        assert len(runs) == 5
        by_attempt = {item["attempt_key"]: item for item in runs}
        assert by_attempt["deeplift-avg-fold0"]["metrics"]["metric:effect"] == pytest.approx(0.3340)
        assert by_attempt["ig-fold0"]["metrics"]["metric:effect"] == pytest.approx(0.3294)
        assert by_attempt["gradshap-fold0"]["metrics"]["metric:effect"] == pytest.approx(0.2902)
        assert by_attempt["deeplift-window5-fold0"]["metrics"]["metric:effect"] == pytest.approx(0.4998)
        assert by_attempt["gradshap-window5-fold0"]["metrics"]["metric:effect"] == pytest.approx(0.4819)
        assert by_attempt["deeplift-window5-fold0"]["verdict"] == "improved"
        assert "window-5 temporal smoothing" in (summary.get("notes") or "")
        assert summary["research_notes"]
        assert "0.4998" in summary["research_notes"][0]["excerpt"]
        assert summary["research_notes"][0]["reader"]["operation_id"] == "research_memory.content.read"
        cands = summary["candidates"]
        assert [c["candidate_id"] for c in cands["datasets"]] == ["D1", "D2"]
        assert [c["candidate_id"] for c in cands["environments"]] == ["E1", "E2"]
        assert [c["candidate_id"] for c in cands["literature"]] == ["L1", "L2"]
        assert _collect_forbidden_noise_keys(summary) == []

        # Simulate Bundle target-batch initial + Gen 3 retry (commit already delivered in prior failed turn).
        batch_dir = tmp_path / "f4a-batch"
        batch_dir.mkdir(parents=True, exist_ok=True)
        adapter, _ = _bundle_adapter(batch_dir, _bundle_output("batch"))
        base_req = _bundle_request(adapter, "batch")
        req = replace(base_req, target_commits=(projected,))
        prompt_context = {
            "stage_request_ref": req.stage_request_ref,
            "graph_ref": req.graph_ref,
            "formal_plan_ref": req.formal_plan_ref,
            "context_pack_ref": req.context_pack_ref,
            "context_pack_hash": req.context_pack_hash,
            "base_generation": req.base_generation,
            "base_head_receipt": req.base_head_receipt,
            "inbox_checkpoint": req.inbox_checkpoint,
            "formal_plan": req.plan_document,
            "current_targets": list(req.current_targets),
            "target_commits": list(req.target_commits),
        }
        plan_reader = {
            "operation": "research_memory.stage_context.read",
            "arguments": {
                "context_pack_ref": req.context_pack_ref,
                "source": "context_pack",
                "path": ["accepted_formal_plan_binding", "plan_document"],
                "offset": 0,
                "limit": 16384,
            },
            "context_pack_ref": req.context_pack_ref,
            "context_pack_hash": req.context_pack_hash,
            "formal_plan_ref": req.formal_plan_ref,
            "plan_hash": canonical_hash(req.plan_document),
            "native_session_ref": req.native_session_ref,
        }
        view = render_delta_batch_reading_context(
            req,
            prompt_context,
            verified_plan_reader=plan_reader,
            verified_source_readers=_source_readers(req),
            verified_delivery_baseline=None,
        )
        assert "no_verified_delivery_basis" not in canonical_json(view)
        delivered = {"current_targets": set(), "target_commits": {canonical_hash(projected)}}
        retry_view = continue_batch_reading_context(view, delivered)
        assert "no_verified_delivery_basis" not in canonical_json(retry_view)
        # Retry MUST keep compact Target outcome card — never collapse to empty []!
        assert retry_view["target_commits"] != []
        card = retry_view["target_commits"][0]
        assert card["commit_ref"] == commit.commit_ref
        assert len(card["result_summary"]["formal_runs"]) == 5
        assert "0.4998" in canonical_json(card)
        assert [c["candidate_id"] for c in card["result_summary"]["candidates"]["datasets"]] == ["D1", "D2"]
        assert _collect_forbidden_noise_keys(card) == []
    finally:
        runtime.close()


def test_f4b_complete_bundle_action_maps_deterministically_to_strategy_complete(tmp_path: Path) -> None:
    f4b_dir = tmp_path / "f4b"
    f4b_dir.mkdir(parents=True, exist_ok=True)
    adapter, runner = _bundle_adapter(
        f4b_dir,
        {
            "action": "complete_bundle",
            "strategy_update": None,
            "replan_basis": None,
            "rationale": "Target 1 reproduced all official baselines and verified local window-5 AUR gain (+0.1658).",
        },
        durable=True,
    )
    req = _bundle_request(adapter, "batch")
    schema = _target_batch_schema(req)
    assert schema["properties"]["action"]["enum"] == [
        "propose_targets",
        "complete_bundle",
        "replan_required",
    ]
    result = adapter.propose_target_batch(req)
    assert result.action == "complete_bundle"
    assert result.replan_basis is None
    assert result.strategy_update["candidates"] == []
    assert result.strategy_update["strategy_complete"] is True
    assert "0.1658" in result.strategy_update["notes"]
    # Validate result cleanly through bundle contract validator.
    digest = validate_bundle_target_batch_result(req, result)
    assert len(digest) == 64


# ---------------------------------------------------------------------------
# F5: RG Literature shelf exposes LiteratureSnapshot short cards + Plan binding
# ---------------------------------------------------------------------------


def test_f5a_rg_overview_and_literature_page_expose_snapshot_short_cards_without_hard_injection(
    tmp_path: Path,
) -> None:
    from test_public_reasoning_stage import (
        _DeterministicReasoningSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )

    runtime = _reasoning_runtime(tmp_path / "f5a", reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest = _confirm_deepfetch_quest(runtime)
        rg = runtime.owners.research_graph
        rm = runtime.owners.research_memory
        ae = runtime.owners.advancement_engine

        # Ensure Idea stage request is materialized; Idea & Plan contexts must NOT hard-inject synthesis body.
        runtime.idea_stage.process_once()
        idea_req = ae.query_idea_stage_request(quest["cycle_ref"])
        assert idea_req is not None
        idea_view = stage_context_view(
            "idea",
            idea_req.context_pack,
            context_pack_ref=idea_req.context_pack_ref,
            context_pack_hash=idea_req.context_pack_hash,
            rg_overview=build_rg_overview(
                rg, rm, quest_ref=quest["quest_ref"], current_question_ref=quest["question_ref"]
            ),
        )
        assert "literature_snapshot_summary" not in idea_view
        assert "deepfetch_summary" not in idea_view["sections"]
        # Plan also stays light: no hard-injected DeepFetch synthesis or cross-cycle target summaries.
        plan_view = stage_context_view(
            "plan",
            {"schema_ref": "meta-research/plan-context-pack/v1", "cycle_ref": quest["cycle_ref"], "evidence_catalog": []},
            context_pack_ref="ctx_plan_light",
            context_pack_hash=canonical_hash({"cycle_ref": quest["cycle_ref"], "evidence_catalog": []}),
            rg_overview=build_rg_overview(
                rg, rm, quest_ref=quest["quest_ref"], current_question_ref=quest["question_ref"]
            ),
        )
        assert "literature_snapshot_summary" not in plan_view
        assert "target_result_summaries" not in plan_view

        # rg_overview.literature carries bounded snapshot short pointer + exact reader.
        overview = build_rg_overview(
            rg, rm, quest_ref=quest["quest_ref"], current_question_ref=quest["question_ref"]
        )
        assert overview is not None
        assert len(canonical_json(overview).encode("utf-8")) <= RG_OVERVIEW_MAX_BYTES
        lit_overview = overview["literature"]
        assert "snapshots" in lit_overview and len(lit_overview["snapshots"]) >= 1
        snap_ptr = lit_overview["snapshots"][0]
        snap_ref = snap_ptr["snapshot_ref"]
        assert snap_ref.startswith("literature_snapshot_")
        assert snap_ptr["paper_count"] >= 1
        assert snap_ptr["reader"] == {
            "operation_id": "research_memory.content.read",
            "arguments": {"source_ref": snap_ref, "version_ref": snap_ref},
        }
        assert len(snap_ptr["one_line"]) <= 120

        # research_graph.literature.page(query="") exposes BOTH paginated items AND bounded snapshot short cards.
        page = discover_literature(rg, rm, quest_ref=quest["quest_ref"], query="", limit=2)
        assert len(page["items"]) <= 2
        assert "snapshots" in page and len(page["snapshots"]) >= 1
        snap_card = page["snapshots"][0]
        assert snap_card["snapshot_ref"] == snap_ref
        assert snap_card["kind"] == "LiteratureSnapshot"
        assert snap_card["reader"] == {
            "operation_id": "research_memory.content.read",
            "arguments": {"source_ref": snap_ref, "version_ref": snap_ref},
        }

        # Calling the snapshot card's exact reader reads synthesis markdown with bounded pagination.
        read_res = read_content(
            rg,
            rm,
            quest_ref=quest["quest_ref"],
            **snap_card["reader"]["arguments"],
            offset=0,
            limit=512,
        )
        assert read_res["text"]
        assert read_res["entry_path"] == "summary.md"
        assert read_res["selected_evidence_binding"]["source_kind"] == "LiteratureSnapshot"
        assert read_res["selected_evidence_binding"]["evidence_ref"] == snap_ref

        # Non-matching keyword query filters both items and snapshots cleanly.
        empty_page = discover_literature(
            rg, rm, quest_ref=quest["quest_ref"], query="definitely_nonexistent_xyz_999"
        )
        assert empty_page["items"] == []
        assert empty_page["snapshots"] == []
        assert empty_page["total"] == 0 and "result_state" not in empty_page

        # Foreign Quest cannot see this Quest's LiteratureSnapshot on either shelf.
        foreign_overview = build_rg_overview(rg, rm, quest_ref="quest_foreign_isolated")
        assert foreign_overview is not None
        assert not foreign_overview["literature"].get("snapshots")
        foreign_page = discover_literature(rg, rm, quest_ref="quest_foreign_isolated", query="")
        assert foreign_page["snapshots"] == []
    finally:
        runtime.close()


def test_f5b_plan_discovers_and_binds_snapshot_from_literature_page_with_empty_catalog(
    tmp_path: Path,
) -> None:
    from meta_research.plan_skill import _with_derived_answer_contract_hash
    from test_plan_generic_sources import _finish_plan_and_skipped_bundle
    from test_public_plan_stage import _DeterministicIdeaSkill, _DeterministicPlanSkill, _finish_idea_stage
    from test_public_reasoning_stage import (
        _DeterministicReasoningSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )

    class _ShelfDiscoveryPlan(_DeterministicPlanSkill):
        def __init__(self) -> None:
            super().__init__(no_gap=True)
            self.runtime = None

        def _document(self, request):
            assert request.context_pack["evidence_catalog"] == []
            rg = self.runtime.owners.research_graph
            rm = self.runtime.owners.research_memory
            quest_ref = request.context_pack["accepted_question_binding"]["quest_ref"]
            page = discover_literature(rg, rm, quest_ref=quest_ref, query="")
            snap_card = page["snapshots"][0]
            read_res = read_content(rg, rm, quest_ref=quest_ref, **snap_card["reader"]["arguments"])
            self.selected_evidence_bindings = [read_res["selected_evidence_binding"]]
            doc = super()._document(request)
            doc["coverage"][0]["evidence_uses"][0]["supported_claim"] = "Literature snapshot covers prior work."
            doc["coverage"][0]["evidence_uses"][0]["support_boundary"] = "Synthesis snapshot scope only."
            return _with_derived_answer_contract_hash(doc, request)

    plan_skill = _ShelfDiscoveryPlan()
    runtime = _reasoning_runtime(
        tmp_path / "f5b",
        reasoning_skill=_DeterministicReasoningSkill(),
        idea_skill=_DeterministicIdeaSkill(),
        plan_skill=plan_skill,
    )
    plan_skill.runtime = runtime
    try:
        quest = _confirm_deepfetch_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        bundle_req = runtime.owners.advancement_engine.query_bundle_stage_request(quest["cycle_ref"])
        selected = bundle_req.accepted_formal_plan.plan_document["source_bindings"]["selected_evidence_bindings"]
        assert len(selected) == 1
        assert selected[0]["source_kind"] == "LiteratureSnapshot"
        assert selected[0]["evidence_ref"].startswith("literature_snapshot_")
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# F6: Ultra-minimal research_graph.candidates.promote MCP + permissions + isolation
# ---------------------------------------------------------------------------


def test_f6a_candidates_promote_zero_hash_idempotent_parent_reuse_and_reconcile(tmp_path: Path) -> None:
    runtime, _graph, _handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "f6a")
    try:
        channel = _bundle_channel(runtime)

        # Promote ONLY D1, E1, L1 with zero hashes / zero asset_binding / zero version_ref!
        first = _accepted(
            _call(
                runtime,
                channel,
                "research_graph.candidates.promote",
                commit_ref=commit.commit_ref,
                candidate_ids=["D1", "E1", "L1"],
                effect_id="promote-r8-t1-001",
                notes="Promote verified fold-0 metrics table, temporal runtime, and primary benchmark ref.",
            )
        )
        assert first["commit_ref"] == commit.commit_ref
        assert len(first["dataset_refs"]) == 1
        assert "dataset_version_refs" not in first
        assert len(first["environment_refs"]) == 1
        assert len(first["literature_refs"]) == 1

        # Verify RG tables populated ONLY for promoted items; D2/E2/L2 stay silently in RM!
        with runtime._database.read() as conn:
            ds_rows = conn.execute(text("SELECT dataset_ref, payload_json, semantic_key FROM rg_datasets")).all()
            env_rows = conn.execute(text("SELECT environment_ref, payload_json, semantic_key FROM rg_environments")).all()
            lit_rows = conn.execute(
                text("SELECT ref, payload_json FROM rg_literature_facts WHERE kind = 'register'")
            ).all()
        assert len(ds_rows) == 1 and json.loads(ds_rows[0].payload_json)["name"] == "HMM Fold0 Baseline Metrics Table"
        assert len(env_rows) == 1 and json.loads(env_rows[0].payload_json)["name"] == "HMM Temporal Attribution Runtime"
        assert len(lit_rows) == 1

        # Re-calling with same effect_id is 100% idempotent.
        replay = _accepted(
            _call(
                runtime,
                channel,
                "research_graph.candidates.promote",
                commit_ref=commit.commit_ref,
                candidate_ids=["D1", "E1", "L1"],
                effect_id="promote-r8-t1-001",
                notes="Promote verified fold-0 metrics table, temporal runtime, and primary benchmark ref.",
            )
        )
        assert replay == first

        # Calling again with a NEW effect_id does NOT create duplicate parent rg_datasets shell!
        second = _accepted(
            _call(
                runtime,
                channel,
                "research_graph.candidates.promote",
                commit_ref=commit.commit_ref,
                candidate_ids=["D1", "E1"],
                effect_id="promote-r8-t1-002",
            )
        )
        assert second["dataset_refs"] == first["dataset_refs"]
        assert "dataset_version_refs" not in second
        assert second["environment_refs"] == first["environment_refs"]
        with runtime._database.read() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM rg_datasets")).scalar_one() == 1
            assert conn.execute(text("SELECT COUNT(*) FROM rg_environments")).scalar_one() == 1

        # effects.reconcile works cleanly for both applied and unapplied effect_ids.
        rec_applied = _accepted(
            _call(
                runtime,
                channel,
                "effects.reconcile",
                operation_id="research_graph.candidates.promote",
                effect_id="promote-r8-t1-001",
            )
        )
        assert rec_applied["status"] == "accepted"
        assert rec_applied["result"]["dataset_refs"] == first["dataset_refs"]

        rec_missing = _accepted(
            _call(
                runtime,
                channel,
                "effects.reconcile",
                operation_id="research_graph.candidates.promote",
                effect_id="promote-never-executed",
            )
        )
        assert rec_missing["status"] == "not_applied"

        # Invalid candidate_id returns clear pre-validation error without mutating RG.
        bad = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D99"],
            effect_id="promote-invalid-id",
        )
        assert bad.get("isError") is True
        err_body = canonical_json(bad)
        assert "D1" in err_body or "candidate_id" in err_body
    finally:
        runtime.close()


def test_f6b_candidates_promote_role_permissions_and_cross_quest_isolation(tmp_path: Path) -> None:
    op = "research_graph.candidates.promote"
    assert op in BUNDLE_ROOT_SEMANTIC_OPERATION_IDS
    assert op in REASONING_ROOT_SEMANTIC_OPERATION_IDS
    assert op in ROOT_ROLE_OPERATION_DELTAS["bundle"]
    assert op in ROOT_ROLE_OPERATION_DELTAS["reasoning"]
    for forbidden_role in ("idea", "plan", "target", "companion", "deepfetch", "acquisition"):
        assert op not in ROOT_ROLE_OPERATION_DELTAS[forbidden_role]
        if forbidden_role in ROOT_AGENT_SEMANTIC_OPERATION_IDS:
            assert op not in ROOT_AGENT_SEMANTIC_OPERATION_IDS[forbidden_role]

    # Foreign commit_ref rejected cleanly.
    runtime, _graph, _handle, _manifest, _commit = _r8_five_run_scenario(tmp_path / "f6b")
    try:
        channel = _bundle_channel(runtime)
        bad = _call(
            runtime,
            channel,
            op,
            commit_ref="target_commit_foreign_does_not_exist",
            candidate_ids=["D1"],
            effect_id="promote-foreign-001",
        )
        assert bad.get("isError") is True
        with runtime._database.read() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM rg_datasets")).scalar_one() == 0
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# F8 (Batch C part): Reasoning & Cycle 2 Plan see all 5 metrics + research-note
# ---------------------------------------------------------------------------


def test_f8c_reasoning_and_cycle2_plan_see_all_5_metrics_and_research_note(tmp_path: Path) -> None:
    runtime, _graph, handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "f8c")
    try:
        rg = runtime.owners.research_graph
        from meta_research.target_result_summary import project_target_result_summary

        summary = project_target_result_summary(
            rg, target_ref=handle.target_ref, commit_ref=commit.commit_ref, commit=commit
        )
        # Reasoning stage_context_view MUST NOT fold accepted_measurement_closures to {"summary_only": True}.
        closure_entry = {
            "target_commit_ref": commit.commit_ref,
            "target_ref": handle.target_ref,
            "formal_measurement_accepted": True,
            "metric_values": [133],
            "rg_target_commit_receipt": commit.receipt.as_public_dict(),
        }
        pack = {
            "schema_ref": "meta-research/reasoning-context-pack/v1",
            "cycle_ref": "cycle_1",
            "foreground_epoch": 1,
            "cycle_position": {"cycle_ref": "cycle_1", "round": 1, "cycle_focus": "Test focus"},
            "prior_accepted_bindings": [],
            "plan_evidence_input": {"kind": "none", "basis_stage_commit_refs": []},
            "upstream_stage_closure": [
                {
                    "stage": "bundle",
                    "commit_ref": "stage_commit_bundle_1",
                    "closure": {
                        "notes": "Bundle summary notes",
                        "accepted_measurement_closures": [closure_entry],
                    },
                    "receipt": commit.receipt.as_public_dict(),
                }
            ],
            "accepted_target_commit_closures": [closure_entry],
        }
        pack_before = deepcopy(pack)
        pack_hash = canonical_hash(pack)
        view = stage_context_view(
            "reasoning",
            pack,
            context_pack_ref="ctx_reasoning_f8",
            context_pack_hash=pack_hash,
            target_result_summaries={commit.commit_ref: summary},
        )
        assert pack == pack_before
        assert canonical_hash(pack) == pack_hash
        bundle_closure = view["sections"]["upstream_stage_closure"][0]["closure"]
        amc = bundle_closure["accepted_measurement_closures"]
        assert isinstance(amc, list), f"accepted_measurement_closures must not be summary_only dict: {amc!r}"
        assert len(amc[0]["result_summary"]["formal_runs"]) == 5
        assert "0.4998" in canonical_json(amc[0])
        assert "0.4998" in canonical_json(view["sections"]["accepted_target_commit_closures"][0])
        assert _collect_forbidden_noise_keys(view["sections"]) == []

        # Cycle 2 Plan evidence_discovery_summary carries exact metric key-values + research-note excerpt.
        spec = {"semantic_inputs": [{"goal": "Evaluate fold-0 saliency baselines and window-5 ablation"}]}
        discovery = evidence_discovery_summary(
            spec,
            {"metrics": {"metric:effect": 133, "cpd": 0.1038}},
            commit.closure.get("result_content", {}),
            target_summary=summary,
        )
        assert discovery["schema_ref"] == "meta-research/evidence-discovery-summary/v1"
        assert discovery["summary_only"] is True
        assert len(discovery["formal_runs"]) == 5
        assert "0.4998" in canonical_json(discovery)
        assert discovery["research_notes"] and "0.4998" in discovery["research_notes"][0]["excerpt"]
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Presentation denoising + rg_overview protection across all 4 stages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["idea", "plan", "bundle", "reasoning"])
def test_presentation_denoising_strips_section_receipts_and_hashes_while_preserving_readers_and_pack(
    stage: str,
) -> None:
    dummy_receipt = {
        "status": "accepted",
        "issuer": "research_memory",
        "kind": "test_receipt",
        "receipt_ref": "rm_receipt_1234567890abcdef",
        "subject_ref": "subject_1",
        "payload_hash": "a" * 64,
    }
    lit_binding = literature_reference(
        {
            "revision_ref": "question_literature_revision_1",
            "question_ref": "question_1",
            "literature_snapshot_ref": "literature_snapshot_1",
            "rm_acceptance_receipt_ref": "rm_receipt_lit",
            "rg_question_association_receipt_ref": "rg_receipt_lit",
            "receipt": dummy_receipt,
            "records": [
                {
                    "ref": "doi:10.1000/test.1",
                    "evidence_basis": "fulltext",
                    "evidence_basis_ref": "b" * 64,
                }
            ],
        }
    )
    prior_binding = reasoning_handoff_reference(
        {
            "cycle_ref": "cycle_0",
            "commit_ref": "stage_commit_0",
            "outcome_ref": "scientific_outcome_0",
            "receipt": dummy_receipt,
            "outcome_receipt": dummy_receipt,
            "closure": {"notes": "Prior cycle conclusion.", "scientific_summary": {"disposition": "uncertain"}},
        }
    )
    pack = {
        "schema_ref": f"meta-research/{stage}-context-pack/v1",
        "cycle_ref": "cycle_1",
        "cycle_position": {
            "cycle_ref": "cycle_1",
            "round": 1,
            "cycle_focus": "Investigate temporal attribution",
            "focus_source": {"request_ref": "req_1", "draft_hash": "c" * 64},
        },
        "accepted_question_binding": {
            "question_ref": "question_1",
            "content_ref": "question_content_1",
            "content_hash": "d" * 64,
            "content_receipt": dummy_receipt,
            "question_receipt": dummy_receipt,
        },
        "creation_basis": {
            "basis_ref": "creation_basis_1",
            "basis_hash": "e" * 64,
            "kind": "prepared",
        },
        "literature_binding": lit_binding,
        "prior_accepted_bindings": [prior_binding],
        "accepted_formal_plan_binding": {
            "formal_plan_ref": "formal_plan_1",
            "plan_document": {"notes": "Plan notes"},
            "plan_document_hash": "f" * 64,
            "answer_contract_hash": "1" * 64,
            "formal_plan_receipt": dummy_receipt,
            "stage_commit_receipt": dummy_receipt,
            "resource_envelope_hash": "2" * 64,
        },
        "plan_evidence_input": {
            "kind": "accepted",
            "formal_plan_binding": {
                "formal_plan_ref": "formal_plan_1",
                "plan_document_hash": "f" * 64,
                "content_receipt": dummy_receipt,
            },
            "evidence_reuse_closure": [
                {
                    "evidence_ref": "evidence_1",
                    "evidence_catalog_entry_hash": "3" * 64,
                    "evidence_asset_receipt": dummy_receipt,
                    "reader": {
                        "operation_id": "research_memory.content.read",
                        "arguments": {
                            "source_ref": "asset_version_1",
                            "version_ref": "asset_version_1",
                            "payload_hash": "4" * 64,
                        },
                    },
                }
            ],
        },
    }
    pack_before = deepcopy(pack)
    pack_hash = canonical_hash(pack)
    view = stage_context_view(
        stage,
        pack,
        context_pack_ref="ctx_denoise_1",
        context_pack_hash=pack_hash,
    )
    # Underlying context_pack is untouched!
    assert pack == pack_before
    assert canonical_hash(pack) == pack_hash
    # Top-level identity fields stay intact!
    assert view["source_context_pack_ref"] == "ctx_denoise_1"
    assert view["source_context_pack_hash"] == pack_hash
    # Zero internal receipt/hash noise anywhere in sections!
    assert _collect_forbidden_noise_keys(view["sections"]) == []
    # 64-hex evidence_basis_ref stripped from literature_binding.records_preview!
    preview_items = view["sections"]["literature_binding"]["records_preview"]["items"]
    assert preview_items == [{"ref": "doi:10.1000/test.1", "evidence_basis": "fulltext"}]
    # Reader arguments MUST stay intact (never stripped)!
    cb = view["sections"]["creation_basis"]
    assert "basis_hash" not in cb
    assert "expected_basis_hash" not in cb["reader"]["arguments"]
    assert cb["reader"]["arguments"]["basis_ref"] == "creation_basis_1"
    leaf_reader = view["sections"]["plan_evidence_input"]["evidence_reuse_closure"][0]["reader"]
    assert leaf_reader["arguments"] == {
        "source_ref": "asset_version_1",
        "version_ref": "asset_version_1",
        "payload_hash": "4" * 64,
    }


def test_rg_overview_protected_over_predecessor_readers_and_handoff_notes_under_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overview = {
        "schema_ref": "meta-research/rg-overview/v1",
        "literature": {
            "count": 19,
            "pointers": [],
            "snapshots": [
                {
                    "snapshot_ref": "literature_snapshot_abc",
                    "paper_count": 19,
                    "fulltext_count": 10,
                    "one_line": "DeepFetch synthesis report.",
                    "reader": {
                        "operation_id": "research_memory.content.read",
                        "arguments": {
                            "source_ref": "literature_snapshot_abc",
                            "version_ref": "literature_snapshot_abc",
                        },
                    },
                }
            ],
            "next_reader": {"operation_id": "research_graph.literature.page", "arguments": {"limit": 25}},
        },
    }
    pack = {
        "schema_ref": "meta-research/bundle-context-pack/v1",
        "cycle_ref": "cycle_2",
        "prior_accepted_bindings": [
            {
                "commit_ref": f"stage_commit_{i}",
                "outcome_ref": f"outcome_{i}",
                "handoff_notes": {"text": f"Long handoff note {i} " + ("x" * 1800)},
            }
            for i in range(12)
        ],
        "heavy_optional": {"blob": "y" * 20000},
    }
    pack_hash = canonical_hash(pack)
    # Measure size without predecessor_research_notes_readers or current_handoff_notes, with rg_overview intact.
    minimal_pack = {"schema_ref": "meta-research/bundle-context-pack/v1", "cycle_ref": "cycle_2"}
    minimal_view = stage_context_view(
        "bundle",
        minimal_pack,
        context_pack_ref="ctx_budget",
        context_pack_hash=canonical_hash(minimal_pack),
        rg_overview=overview,
    )
    # Tight budget: enough for minimal_view + folded section + small margin,
    # NOT enough to keep 12 predecessor_research_notes_readers (~3.5 KiB) AND intact rg_overview.
    tight_budget = len(canonical_json(minimal_view).encode("utf-8")) + 900
    monkeypatch.setattr(presentation, "CONTEXT_VIEW_MAX_BYTES", tight_budget)
    trimmed = stage_context_view(
        "bundle", pack, context_pack_ref="ctx_budget", context_pack_hash=pack_hash, rg_overview=overview
    )
    assert trimmed["rg_overview"] == overview
    assert not trimmed["rg_overview"].get("omitted_from_preview")


# ---------------------------------------------------------------------------
# Codex P0/P1 adversarial review regression tests
# ---------------------------------------------------------------------------


def test_p0_1_candidates_promote_in_progress_reconcile_and_idempotency_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _graph_row, _handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "p0_1")
    try:
        channel = _bundle_channel(runtime)
        rg = runtime.owners.research_graph
        effect_id = "promote-interrupted-001"
        real_register_dataset = rg.register_dataset

        # Simulate a real mid-flight crash after the two-phase ledger row is recorded as 'in_progress'.
        def _boom(*args, **kwargs):
            raise RuntimeError("simulated_mid_flight_crash")

        monkeypatch.setattr(rg, "register_dataset", _boom)
        crashed = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D1"],
            effect_id=effect_id,
            notes="Resume after crash.",
        )
        assert crashed.get("isError") is True
        monkeypatch.setattr(rg, "register_dataset", real_register_dataset)

        # effects.reconcile MUST report waiting (unified from in_progress), NEVER not_applied!
        rec = _accepted(
            _call(
                runtime,
                channel,
                "effects.reconcile",
                operation_id="research_graph.candidates.promote",
                effect_id=effect_id,
            )
        )
        assert rec["status"] == "waiting"
        assert rec["result"]["commit_ref"] == commit.commit_ref

        # Reusing the same effect_id with a different payload MUST fail with conflict.
        conflict = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D2"],
            effect_id=effect_id,
            notes="Different payload hijack attempt.",
        )
        assert conflict.get("isError") is True
        assert "candidate_promote_idempotency_conflict" in canonical_json(conflict)

        # Retrying with the exact same payload completes idempotently and seals status='applied'.
        resumed = _accepted(
            _call(
                runtime,
                channel,
                "research_graph.candidates.promote",
                commit_ref=commit.commit_ref,
                candidate_ids=["D1"],
                effect_id=effect_id,
                notes="Resume after crash.",
            )
        )
        assert len(resumed["dataset_refs"]) == 1
        rec_after = _accepted(
            _call(
                runtime,
                channel,
                "effects.reconcile",
                operation_id="research_graph.candidates.promote",
                effect_id=effect_id,
            )
        )
        assert rec_after["status"] == "accepted"
        assert rec_after["result"]["dataset_refs"] == resumed["dataset_refs"]
    finally:
        runtime.close()


def test_p1_1_p1_3_p1_4_candidates_promote_preflight_unicode_keys_and_subpath_reject(tmp_path: Path) -> None:
    from meta_research.owners.candidate_promotion import _normalized_candidate_semantic_key

    # P1-3: Distinct Unicode names MUST NOT collide to `dataset:1`.
    key_train = _normalized_candidate_semantic_key("dataset", "训练集1", "outputs/train.csv")
    key_test = _normalized_candidate_semantic_key("dataset", "测试集1", "outputs/test.csv")
    assert key_train != key_test
    assert "训练集1" in key_train and "测试集1" in key_test

    # P1-1 & P1-4: Mixed batch fails upfront in preflight with ZERO DB writes when L1 has invalid source (>1024B)
    # or points to a subpath inside a directory asset.
    runtime, _graph, _handle, _manifest, commit = _r8_five_run_scenario(tmp_path / "p1_1")
    try:
        channel = _bundle_channel(runtime)
        rg = runtime.owners.research_graph
        orig_candidates = rg._target_resource_candidates

        # Case A: Oversized literature source (>1024B) fails preflight before D1 is written.
        def _bad_lit_source(target_ref, *, facts=None):
            payload = deepcopy(orig_candidates(target_ref, facts=facts))
            payload["literature_candidates"][1]["source"] = "x" * 1100
            return payload

        rg._target_resource_candidates = _bad_lit_source  # type: ignore[method-assign]
        err_a = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D1", "L2"],
            effect_id="promote-preflight-oversized-lit",
        )
        assert err_a.get("isError") is True
        with runtime._database.read() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM rg_datasets")).scalar_one() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM rg_candidate_promote_commands")).scalar_one() == 0

        # Case B: Literature subpath inside directory asset fails preflight cleanly with zero DB writes.
        def _subpath_lit(target_ref, *, facts=None):
            payload = deepcopy(orig_candidates(target_ref, facts=facts))
            payload["literature_candidates"][0]["selection"] = {
                "asset_binding": payload["literature_candidates"][0]["asset_binding"],
                "path": "papers/paper1.pdf",
            }
            return payload

        rg._target_resource_candidates = _subpath_lit  # type: ignore[method-assign]
        err_b = _call(
            runtime,
            channel,
            "research_graph.candidates.promote",
            commit_ref=commit.commit_ref,
            candidate_ids=["D1", "L1"],
            effect_id="promote-preflight-subpath-lit",
        )
        assert err_b.get("isError") is True
        assert "candidate_promote_literature_subpath_unsupported" in canonical_json(err_b)
        with runtime._database.read() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM rg_datasets")).scalar_one() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM rg_candidate_promote_commands")).scalar_one() == 0
    finally:
        runtime.close()


def test_p0_2_p1_5_p1_8_target_summary_short_id_override_compact_budget_and_non_executed_runs(
    tmp_path: Path,
) -> None:
    from meta_research.target_result_summary import (
        _COMPACT_MAX_UTF8_BYTES,
        assign_candidate_short_ids,
        project_target_result_summary,
    )

    # P0-2: Forged declaration candidate_id MUST NOT override generated short ID.
    indexed = assign_candidate_short_ids(
        {
            "dataset_candidates": [
                {"name": "First", "artifact_path": "a.csv", "candidate_id": "D9"},
                {"name": "Second", "artifact_path": "b.csv", "candidate_id": "D1"},
            ]
        }
    )
    assert [item["candidate_id"] for item in indexed["datasets"]] == ["D1", "D2"]

    # P1-5 & P1-8: Oversized 25k-char metric stays <= 4096 B in compact mode, and blocked runs surface.
    def _mutate_with_blocked(doc: dict[str, object]) -> None:
        doc["formal_runs"] = [
            {
                "run_key": "executed-run-1",
                "implementation_paths": ["implementation/v1"],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run1.txt", "outputs/data/run2.txt"],
                "evaluations": [
                    {
                        "attempt_key": "eval-1",
                        "metrics": {"metric:effect": 0.42},
                        "summary": "Primary executed evaluation.",
                        "verdict": "improved",
                    }
                ],
            },
            {
                "run_key": "blocked-ablated-run",
                "status": "blocked",
                "reason": "Missing GPU memory for 64B probe",
            },
        ]

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path / "p1_5", _mutate_with_blocked)
    try:
        _manifest, accepted = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        assert getattr(accepted, "target_commit_ref", None) is not None
        rg = runtime.owners.research_graph
        graph_row = rg.query_target_graph(runtime.bundle_stage.query_current()["stage_run_request"]["request_ref"])
        commit = next(
            item for item in rg.query_target_commits(graph_row.graph_ref)
            if item.commit_ref == accepted.target_commit_ref
        )
        # Inject a 25k metric string into rg_metric_results directly to test compact bounding.
        with runtime._database.fenced_write() as conn:
            row = conn.execute(text("SELECT metric_result_ref, metrics_json FROM rg_metric_results LIMIT 1")).first()
            assert row is not None
            metrics = json.loads(str(row.metrics_json))
            metrics["huge_trace"] = "Z" * 25000
            conn.execute(
                text("UPDATE rg_metric_results SET metrics_json = :p WHERE metric_result_ref = :r"),
                {"p": json.dumps(metrics), "r": str(row.metric_result_ref)},
            )

        compact = project_target_result_summary(
            rg, target_ref=handle.target_ref, commit_ref=commit.commit_ref, commit=commit, compact=True
        )
        assert len(canonical_json(compact).encode("utf-8")) <= _COMPACT_MAX_UTF8_BYTES
        full = project_target_result_summary(
            rg, target_ref=handle.target_ref, commit_ref=commit.commit_ref, commit=commit, compact=False
        )
        assert any(
            item["run_key"] == "blocked-ablated-run" and item["status"] == "blocked"
            for item in full["non_executed_runs"]
        )
    finally:
        runtime.close()


def test_p0_3_p1_11_literature_shelf_tampered_revision_blocked_and_snapshot_pagination(
    tmp_path: Path,
) -> None:
    from test_public_reasoning_stage import (
        _DeterministicReasoningSkill,
        _confirm_deepfetch_quest,
        _reasoning_runtime,
    )

    runtime = _reasoning_runtime(tmp_path / "p0_3", reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest = _confirm_deepfetch_quest(runtime)
        rg = runtime.owners.research_graph
        rm = runtime.owners.research_memory

        # P1-11: Snapshot-only match yields result_state='matches' even when items==[],
        # and snapshot_offset paginates cleanly with query_revision.
        page0 = discover_literature(rg, rm, quest_ref=quest["quest_ref"], query="", limit=5)
        assert len(page0["snapshots"]) >= 1
        snap_only = discover_literature(rg, rm, quest_ref=quest["quest_ref"], query="LiteratureSnapshot", limit=5)
        assert snap_only["items"] == []
        assert len(snap_only["snapshots"]) == 1
        assert "result_state" not in snap_only
        page_after = discover_literature(
            rg,
            rm,
            quest_ref=quest["quest_ref"],
            query="",
            limit=5,
            snapshot_offset=len(page0["snapshots"]),
            query_revision=page0["query_revision"],
        )
        assert page_after["snapshots"] == []
        assert page_after["snapshots_next_offset"] is None

        # P0-3: Tampering rm_question_literature_revisions.receipt_hash MUST hide quest_ref IS NULL snapshot
        # (overview hides it, query_quest_literature_snapshot_cards returns [], discover_literature rejects tamper).
        from meta_research.owners.common import OwnerConflict
        from meta_research.research_content import query_quest_literature_snapshot_cards

        with runtime._database.fenced_write() as conn:
            conn.execute(
                text("UPDATE rm_question_literature_revisions SET receipt_hash = :bad"),
                {"bad": "0" * 64},
            )
            conn.execute(text("UPDATE rm_literature_snapshots SET quest_ref = NULL"))
        tampered_overview = build_rg_overview(
            rg, rm, quest_ref=quest["quest_ref"], current_question_ref=quest["question_ref"]
        )
        assert tampered_overview is not None
        assert not tampered_overview["literature"].get("snapshots")
        with runtime._database.read() as conn:
            cards, total, next_off, _revs = query_quest_literature_snapshot_cards(
                conn, rm, quest_ref=quest["quest_ref"], limit=5
            )
        assert cards == [] and total == 0 and next_off is None
        with pytest.raises(OwnerConflict, match="question_literature_revision_invalid"):
            discover_literature(rg, rm, quest_ref=quest["quest_ref"], query="")
    finally:
        runtime.close()


def test_p1_9_complete_bundle_rejects_whitespace_only_rationale(tmp_path: Path) -> None:
    from meta_research.bundle_output_assembly import BundleTargetContractError
    from meta_research.sealed_provider_operations import ProviderOperationUnavailable

    f_dir = tmp_path / "p1_9"
    f_dir.mkdir(parents=True, exist_ok=True)
    adapter, _ = _bundle_adapter(
        f_dir,
        {
            "action": "complete_bundle",
            "strategy_update": None,
            "replan_basis": None,
            "rationale": "   \n\t  ",
        },
        durable=True,
    )
    req = _bundle_request(adapter, "batch")
    with pytest.raises(ProviderOperationUnavailable, match="bundle_review_result_contract_invalid") as exc_info:
        adapter.propose_target_batch(req)
    assert isinstance(exc_info.value.__cause__, BundleTargetContractError)
    assert exc_info.value.__cause__.code == "bundle_complete_bundle_rationale_invalid"


def test_p1_13_presentation_denoising_preserves_scientific_hash_metric_keys() -> None:
    pack = {
        "schema_ref": "meta-research/reasoning-context-pack/v1",
        "cycle_ref": "cycle_1",
        "accepted_target_commit_closures": [
            {
                "target_commit_ref": "target_commit_1",
                "target_ref": "target_1",
                "rg_target_commit_receipt": {"receipt_ref": "rcpt_1", "payload_hash": "a" * 64},
                "metrics": {"result_hash": "sha256_model_eval_v1", "aur": 0.4998},
                "result_summary": {
                    "formal_runs": [
                        {
                            "run_key": "r1",
                            "metrics": {"dataset_hash": "custom_sci_hash_42", "aur": 0.4998},
                        }
                    ]
                },
            }
        ],
    }
    view = stage_context_view(
        "reasoning",
        pack,
        context_pack_ref="ctx_p1_13",
        context_pack_hash=canonical_hash(pack),
    )
    closure = view["sections"]["accepted_target_commit_closures"][0]
    assert "rg_target_commit_receipt" not in closure
    assert closure["metrics"]["result_hash"] == "sha256_model_eval_v1"
    assert closure["result_summary"]["formal_runs"][0]["metrics"]["dataset_hash"] == "custom_sci_hash_42"
