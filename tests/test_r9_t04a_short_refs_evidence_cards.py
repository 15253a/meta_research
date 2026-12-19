"""Ticket #04a (r9 C10a) TDD suite:
1. Base36 12-char short refs (`new_ref` + bypasses), stable Quest `M1/M2` mounted materials,
   `goal_rev_<12base36>` (21 chars) + missing frozen goal recovery, `research_content.py:288` relaxation.
2. Unified `resolve_quest_evidence_ref(quest_ref, ref)` covering empirical (incl. multi-Run
   `target_commit_*` without `ambiguous`, `evaluation_attempt_*`, `soft_constraint_*`,
   `literature_reference_*`), literature (incl. clean `paper_id`), human inputs/materials (`M1`,
   `goal_rev_*`), and byte-identical anti-Oracle `ContractViolation("reference.invalid")`.
3. Shared `TargetOutcomeCard` projector (4+2 states per 02 §0 Δ1, `barrier.origin`,
   `authorization_declined`, `runs[].label`, exact trailing-zero metric strings, 2000/480 budgets)
   and `pathlib` logical-vs-host path helpers (D24).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from meta_research.bundle_protocol import (
    GoalWorkDisposition,
    ReceiptProof,
    SemanticBarrier,
    TechnicalBlocker,
)
from meta_research.composition import build_production_runtime
from meta_research.errors import ContractViolation, InvariantViolation
from meta_research.owners.common import (
    OwnerConflict,
    canonical_hash,
    canonical_json,
    new_ref,
)
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.paths import prepare_data_root
from meta_research.quest_goal import EvolutionSubmission, ResearchRoot, WorkSubmission
from meta_research.research_content import read_content
from meta_research.resource_selections import content_selection_ref
from test_corrected_quest_initialization import _authenticated_client
from test_public_manual_question_lifecycle import (
    DeterministicDraftingAdapter,
    DeterministicProbe,
    _accept_root_question,
)
from test_public_work_materials import _source
from test_research_datasets import _dataset, _version
from test_research_environments import _environment

SHORT_BASE36_12_RE = re.compile(r"^[0-9a-z]{12}$")


def _build_runtime(tmp_path: Path):
    return build_production_runtime(
        prepare_data_root(tmp_path / "data-root"),
        proposal_drafter=DeterministicDraftingAdapter(),
        intent_drafting_provider=DeterministicDraftingAdapter(),
        host_compute_probe=DeterministicProbe(),
    )


def _create_asset(runtime, tmp_path: Path, name: str, content: str, *, quest_ref: str, key: str):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    intake = runtime.owners.research_memory.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="local_path",
            custody_mode="managed",
            display_name=name,
            source_locator=str(path),
        ),
        idempotency_key=key,
    )
    assert intake.asset is not None
    binding = intake.asset.as_binding()
    runtime.owners.research_graph.accept_asset_role(
        binding=binding,
        role="evidence",
        quest_ref=quest_ref,
        idempotency_key=f"role-{key}",
    )
    return binding


def _insert_row(conn, table: str, overrides: dict[str, object]) -> None:
    cols = conn.execute(text(f"PRAGMA table_info({table})")).all()
    row: dict[str, object] = {}
    for col in cols:
        name = str(col[1])
        col_type = str(col[2] or "").upper()
        not_null = bool(col[3])
        default_val = col[4]
        if name in overrides:
            row[name] = overrides[name]
        elif not_null and default_val is None:
            if name.endswith("_hash") or name.endswith("_sha256"):
                row[name] = canonical_hash({"table": table, "col": name, "nonce": new_ref("h")})
            elif name.endswith("_json"):
                row[name] = "{}"
            elif "INT" in col_type:
                row[name] = 1
            elif "FLOAT" in col_type or "REAL" in col_type:
                row[name] = time.time()
            else:
                row[name] = new_ref(name[:24])
    col_names = ", ".join(row.keys())
    placeholders = ", ".join(f":{k}" for k in row.keys())
    conn.execute(text(f"INSERT INTO {table} ({col_names}) VALUES ({placeholders})"), row)


def _seed_multi_run_target_commit(runtime, tmp_path: Path, *, quest_ref: str, question_ref: str, tag: str):
    """Persist a real committed Target with 2 distinct formal Runs + exact trailing-zero metrics."""
    graph = runtime.owners.research_graph
    memory = runtime.owners.research_memory
    db = runtime._database

    cycle_ref = new_ref("cycle")
    request_ref = new_ref("stage_request")
    run_ref = new_ref("stage_run")
    graph_ref = new_ref("target_graph")
    target_ref = new_ref("target")
    commit_ref = new_ref("target_commit")
    measurement_ref = new_ref("measurement")
    manifest_ref = new_ref("target_manifest")
    baseline_ref = new_ref("baseline")
    variant_ref_1 = new_ref("variant")
    variant_ref_2 = new_ref("variant")
    vrun_1 = new_ref("variant_run")
    vrun_2 = new_ref("variant_run")
    eval_ref_1 = new_ref("evaluation")
    eval_ref_2 = new_ref("evaluation")
    attempt_1 = new_ref("evaluation_attempt")
    attempt_2 = new_ref("evaluation_attempt")
    metric_1 = new_ref("metric_result")
    metric_2 = new_ref("metric_result")
    target_run_ref = new_ref("target_run")
    exec_attempt_ref = new_ref("target_attempt")
    exec_fence_ref = new_ref("target_fence")

    long_note = "Detailed experimental observation. " * 90  # > 2500 chars
    raw_result_json = (
        "{"
        '"formal_runs": ['
        "  {"
        '    "run_key": "r1",'
        '    "label": "Spectral-Norm ResNet",'
        '    "status": "executed",'
        '    "evaluations": ['
        '      {"attempt_key": "primary", "status": "executed", "summary": "Held-out fold 1", '
        '       "metrics": {"AUR": 0.49980, "ECE": 0.0120}}'
        "    ]"
        "  },"
        "  {"
        '    "run_key": "r2",'
        '    "label": "Baseline MLP",'
        '    "status": "executed",'
        '    "evaluations": ['
        '      {"attempt_key": "primary", "status": "executed", "summary": "Held-out fold 2", '
        '       "metrics": {"AUR": 0.4100, "ECE": 0.0350}}'
        "    ]"
        "  }"
        "],"
        '"dataset_candidates": [{"name": "Clean EEG v2", "artifact_path": "outputs/data/eeg_v2.parquet", "purpose": "Cleaned epochs"}],'
        '"notes": "Run r1 outperforms baseline on AUR with lower ECE."'
        "}"
    )
    result_binding = _create_asset(
        runtime, tmp_path, f"result_{tag}.json", raw_result_json, quest_ref=quest_ref, key=f"res-{tag}"
    )
    note_binding = _create_asset(
        runtime, tmp_path, f"research_note_{tag}.md", long_note, quest_ref=quest_ref, key=f"note-{tag}"
    )

    spec_obj = {"label": f"target-{tag}", "brief_keys": ["brief_1"]}
    now = time.time()
    h = "a" * 64
    manifest_entries = [
        {
            "role": "result",
            "artifact_kind": "file",
            "declared_relative_path": "outputs/result.json",
            "entry_path": "outputs/result.json",
            "byte_count": len(raw_result_json.encode("utf-8")),
            "binding": result_binding.as_dict(),
        },
        {
            "role": "research_note",
            "artifact_kind": "file",
            "declared_relative_path": "research-note.md",
            "entry_path": "research-note.md",
            "byte_count": len(long_note.encode("utf-8")),
            "binding": note_binding.as_dict(),
            "research_note": {
                "kind": "research_note",
                "summary": {
                    "text": long_note[:2400],
                    "source_utf8_bytes": len(long_note.encode("utf-8")),
                    "truncated": len(long_note) > 2400,
                },
            },
        },
    ]
    result_doc = json.loads(raw_result_json)
    closure = {
        "target_ref": target_ref,
        "commit_ref": commit_ref,
        "result_content": {"content": result_doc},
        "research_notes": [
            {
                "kind": "research_note",
                "declared_relative_path": "research-note.md",
                "entry_path": "research-note.md",
                "version_ref": note_binding.version_ref,
                "source_utf8_bytes": len(long_note.encode("utf-8")),
                "summary": {
                    "text": long_note[:2400],
                    "source_utf8_bytes": len(long_note.encode("utf-8")),
                    "truncated": False,
                },
            }
        ],
    }

    with db.write() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        _insert_row(
            conn,
            "rg_target_graphs",
            {
                "graph_ref": graph_ref,
                "request_ref": request_ref,
                "cycle_ref": cycle_ref,
                "quest_ref": quest_ref,
                "formal_plan_ref": new_ref("formal_plan"),
                "run_ref": run_ref,
                "attempt_ref": new_ref("stage_attempt"),
                "fence_ref": new_ref("stage_fence"),
                "generation": 1,
                "graph_json": "{}",
                "graph_hash": h,
                "target_set_hash": h,
                "coverage_hash": h,
                "receipt_ref": new_ref("rg_receipt"),
                "receipt_hash": h,
                "accepted_at": now,
            },
        )
        _insert_row(
            conn,
            "rg_targets",
            {
                "target_ref": target_ref,
                "graph_ref": graph_ref,
                "target_key": f"target-{tag}",
                "ordinal": 0,
                "spec_json": canonical_json(spec_obj),
                "spec_hash": canonical_hash(spec_obj),
            },
        )
        _insert_row(
            conn,
            "rg_target_commits",
            {
                "commit_ref": commit_ref,
                "graph_ref": graph_ref,
                "target_ref": target_ref,
                "target_run_ref": target_run_ref,
                "execution_attempt_ref": exec_attempt_ref,
                "execution_fence_ref": exec_fence_ref,
                "evaluation_attempt_ref": attempt_1,
                "result_disposition": "confirmed",
                "closure_json": canonical_json(closure),
                "closure_hash": canonical_hash(closure),
                "receipt_ref": new_ref("rg_receipt"),
                "receipt_hash": h,
                "accepted_at": now,
            },
        )
        _insert_row(
            conn,
            "rg_baseline_method_versions",
            {
                "method_key": f"spectral_method_{tag}",
                "method_version": "v1",
                "method_contract_json": canonical_json({"description": "Spectral method baseline"}),
                "method_contract_hash": canonical_hash({"description": "Spectral method baseline"}),
                "created_at": now,
            },
        )
        _insert_row(
            conn,
            "rg_experiment_baselines",
            {
                "baseline_ref": baseline_ref,
                "quest_ref": quest_ref,
                "baseline_key": f"base_{tag}",
                "method_key": f"spectral_method_{tag}",
                "method_version": "v1",
                "forward_contract_json": canonical_json({"method_key": f"spectral_method_{tag}", "method_version": "v1"}),
                "forward_contract_hash": canonical_hash({"method_key": f"spectral_method_{tag}", "method_version": "v1"}),
                "receipt_ref": new_ref("rg_receipt"),
                "receipt_hash": h,
                "accepted_at": now,
            },
        )
        for vref, vkey in ((variant_ref_1, "Spectral-Norm ResNet"), (variant_ref_2, "Baseline MLP")):
            rjson = canonical_json({"variant_key": vkey})
            _insert_row(
                conn,
                "rg_experiment_variants",
                {
                    "variant_ref": vref,
                    "baseline_ref": baseline_ref,
                    "variant_key": vkey,
                    "recipe_json": rjson,
                    "recipe_hash": canonical_hash({"variant_key": vkey}),
                    "receipt_ref": new_ref("rg_receipt"),
                    "receipt_hash": h,
                    "accepted_at": now,
                },
            )
        for vr, vref, impl_tag in ((vrun_1, variant_ref_1, "impl1"), (vrun_2, variant_ref_2, "impl2")):
            _insert_row(
                conn,
                "rg_variant_runs",
                {
                    "variant_run_ref": vr,
                    "variant_ref": vref,
                    "implementation_revision_ref": f"target_impl_{impl_tag}",
                    "input_binding_ref": new_ref("variant_input"),
                    "status": "executed",
                    "receipt_ref": new_ref("rg_receipt"),
                    "receipt_hash": h,
                    "accepted_at": now,
                },
            )
        for ev_ref, vref, vr, att_ref, m_ref, m_raw in (
            (eval_ref_1, variant_ref_1, vrun_1, attempt_1, metric_1, '{"AUR":0.49980,"ECE":0.0120}'),
            (eval_ref_2, variant_ref_2, vrun_2, attempt_2, metric_2, '{"AUR":0.4100,"ECE":0.0350}'),
        ):
            _insert_row(
                conn,
                "rg_evaluations",
                {
                    "evaluation_ref": ev_ref,
                    "variant_ref": vref,
                    "protocol_version_ref": "proto_v1",
                    "receipt_ref": new_ref("rg_receipt"),
                    "receipt_hash": h,
                    "accepted_at": now,
                },
            )
            _insert_row(
                conn,
                "rg_evaluation_attempts",
                {
                    "evaluation_attempt_ref": att_ref,
                    "evaluation_ref": ev_ref,
                    "variant_run_ref": vr,
                    "input_binding_ref": new_ref("evaluation_input"),
                    "status": "measurement_accepted",
                    "receipt_ref": new_ref("rg_receipt"),
                    "receipt_hash": h,
                    "accepted_at": now,
                },
            )
            _insert_row(
                conn,
                "rg_metric_results",
                {
                    "metric_result_ref": m_ref,
                    "evaluation_attempt_ref": att_ref,
                    "metrics_json": m_raw,
                    "metrics_hash": canonical_hash(json.loads(m_raw)),
                    "receipt_ref": new_ref("rg_receipt"),
                    "receipt_hash": h,
                    "accepted_at": now,
                },
            )
        _insert_row(
            conn,
            "rm_target_root_completion_manifests",
            {
                "manifest_ref": manifest_ref,
                "target_ref": target_ref,
                "target_run_ref": target_run_ref,
                "execution_attempt_ref": exec_attempt_ref,
                "execution_fence_ref": exec_fence_ref,
                "implementation_revision_ref": f"target_impl_{tag}",
                "result_document_json": raw_result_json,
                "result_document_hash": canonical_hash(result_doc),
                "entries_json": canonical_json(manifest_entries),
                "manifest_hash": canonical_hash(manifest_entries),
                "receipt_ref": new_ref("rm_receipt"),
                "receipt_hash": h,
                "accepted_at": now,
            },
        )
        _insert_row(
            conn,
            "rg_target_root_measurements",
            {
                "measurement_ref": measurement_ref,
                "target_ref": target_ref,
                "target_run_ref": target_run_ref,
                "execution_attempt_ref": exec_attempt_ref,
                "execution_fence_ref": exec_fence_ref,
                "manifest_ref": manifest_ref,
                "manifest_hash": canonical_hash(manifest_entries),
                "receipt_ref": new_ref("rg_receipt"),
                "receipt_hash": h,
                "accepted_at": now,
            },
        )
        for ordinal, rkey, vr, att_ref, m_ref in (
            (0, "r1", vrun_1, attempt_1, metric_1),
            (1, "r2", vrun_2, attempt_2, metric_2),
        ):
            _insert_row(
                conn,
                "rg_target_root_formal_entities",
                {
                    "link_ref": new_ref("formal_link"),
                    "measurement_ref": measurement_ref,
                    "ordinal": ordinal,
                    "run_key": rkey,
                    "attempt_key": "primary",
                    "variant_run_ref": vr,
                    "evaluation_attempt_ref": att_ref,
                    "metric_result_ref": m_ref,
                },
            )
        conn.execute(text("PRAGMA foreign_keys=ON"))

    return SimpleNamespace(
        graph_ref=graph_ref,
        target_ref=target_ref,
        commit_ref=commit_ref,
        baseline_ref=baseline_ref,
        variant_run_refs=(vrun_1, vrun_2),
        evaluation_attempt_refs=(attempt_1, attempt_2),
        metric_result_refs=(metric_1, metric_2),
        result_asset_ref=result_binding.version_ref,
        note_asset_ref=note_binding.version_ref,
    )


# ---------------------------------------------------------------------------
# Workstream A: Base36 12-char Short Refs, M1/M2 Materials, goal_rev_, regex
# ---------------------------------------------------------------------------


def test_a1_new_ref_and_deterministic_bypasses_are_12char_base36(tmp_path: Path) -> None:
    from meta_research.experiment_logs import TargetExperimentLogs
    from meta_research.formal_entities import _ref as formal_entity_ref
    from meta_research.owners.common import deterministic_short_ref, short_ref_from_hash
    from meta_research.quest_goal import WorkHandle, work_basis

    # 1. new_ref uses 12-char lowercase base36 and has high entropy
    generated = [new_ref("question") for _ in range(100)]
    assert len(set(generated)) == 100
    for ref in generated:
        assert ref.startswith("question_")
        suffix = ref.removeprefix("question_")
        assert SHORT_BASE36_12_RE.fullmatch(suffix), f"Bad new_ref suffix: {ref}"

    # 2. deterministic_short_ref & short_ref_from_hash are replay-stable 12-char base36
    d1 = deterministic_short_ref("goal_rev", {"k": "v", "n": 1})
    d2 = deterministic_short_ref("goal_rev", {"n": 1, "k": "v"})
    assert d1 == d2
    assert len(d1) == 21
    assert SHORT_BASE36_12_RE.fullmatch(d1.removeprefix("goal_rev_"))
    s1 = short_ref_from_hash("target_impl", canonical_hash({"tree": "abc"}))
    assert SHORT_BASE36_12_RE.fullmatch(s1.removeprefix("target_impl_"))

    # 3. formal_entities._ref bypasses
    for kind in ("variant_run", "evaluation_attempt", "metric_result"):
        fref = formal_entity_ref(kind, "manifest_1", "r1", "primary")
        assert fref.startswith(f"{kind}_")
        assert SHORT_BASE36_12_RE.fullmatch(fref.removeprefix(f"{kind}_")), fref

    # 4. content_selection_ref bypass
    sample_selection = {
        "asset_binding": {
            "asset_ref": new_ref("asset"),
            "version_ref": new_ref("asset_version"),
            "content_hash": "a" * 64,
            "manifest_hash": "b" * 64,
            "receipt": {
                "status": "accepted",
                "issuer": "research_memory",
                "kind": "asset_version_accepted",
                "receipt_ref": new_ref("rm_receipt"),
                "subject_ref": new_ref("asset_version"),
                "payload_hash": "c" * 64,
            },
        },
        "path": "data/train.csv",
    }
    sel_ref = content_selection_ref(sample_selection)
    assert sel_ref.startswith("content_selection_")
    assert SHORT_BASE36_12_RE.fullmatch(sel_ref.removeprefix("content_selection_")), sel_ref
    assert sel_ref == content_selection_ref(sample_selection)

    # 5. experiment_logs._log_ref bypass
    scope = SimpleNamespace(public=lambda: {"quest_ref": "q1", "target_ref": "t1", "workspace_ref": "w1"})
    lref = TargetExperimentLogs._log_ref(scope, "outputs/train.log")
    assert lref.startswith("log_")
    assert SHORT_BASE36_12_RE.fullmatch(lref.removeprefix("log_")), lref

    # 6. quest_goal.work_basis bypass
    wb = work_basis(
        (
            WorkHandle(
                work_ref="stage:run_1",
                kind="stage",
                cycle_ref="cycle_1",
                run_ref="run_1",
                attempt_ref="att_1",
                lifecycle_generation=1,
                state_revision=1,
                frozen_contract_ref="a" * 64,
                state="running",
            ),
        )
    )
    assert str(wb["basis_ref"]).startswith("goal_work_basis_")
    assert SHORT_BASE36_12_RE.fullmatch(str(wb["basis_ref"]).removeprefix("goal_work_basis_"))


def test_a2_goal_rev_21char_lifecycle_and_missing_frozen_recovery(tmp_path: Path) -> None:
    from meta_research.owners.quest_goals import initial_goal_revision_ref
    from meta_research.reasoning_stage import ReasoningStageWorker

    runtime = _build_runtime(tmp_path)
    try:
        quest_ref, question_ref = _accept_root_question(runtime, "goal-short-ref")
        graph = runtime.owners.research_graph

        # Initial goal revision is 21-char goal_rev_<12base36>
        current = graph.query_current_quest_goal_revision(quest_ref)
        assert current is not None
        init_ref = str(current["goal_revision_ref"])
        assert len(init_ref) == 21, init_ref
        assert re.fullmatch(r"goal_rev_[0-9a-z]{12}", init_ref), init_ref
        assert graph.query_quest_goal_revision(init_ref) == current

        # Before goal evolves (sequence == 0), missing frozen goal_revision_ref recovers REAL initial goal_rev_
        # instead of fabricating fake "goal_revision_<32hex>"!
        worker = object.__new__(ReasoningStageWorker)
        worker._research_graph = graph
        req_missing_frozen = SimpleNamespace(
            context_pack={"research_context": {}},
            accepted_question=SimpleNamespace(quest_ref=quest_ref),
        )
        recovered_init = worker._goal_revision_ref(req_missing_frozen)
        assert recovered_init == init_ref
        assert not recovered_init.startswith("goal_revision_")

        # Evolve goal -> evolved goal_rev_<12base36> (21 chars), goal_work_intent_<12base36>
        # Seed a minimal stage run so ResearchRoot author is bound
        cycle_ref = new_ref("cycle")
        req_ref = new_ref("stage_request")
        run_ref = new_ref("stage_run")
        att_ref = new_ref("stage_attempt")
        fence_ref = new_ref("stage_fence")
        h = "e" * 64
        with runtime._database.write() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _insert_row(
                conn,
                "ae_stage_run_requests",
                {
                    "request_ref": req_ref,
                    "cycle_ref": cycle_ref,
                    "quest_ref": quest_ref,
                    "question_ref": question_ref,
                    "stage": "idea",
                    "epoch": 1,
                    "context_pack_ref": new_ref("ctx"),
                    "context_pack_hash": h,
                    "context_pack_json": "{}",
                    "receipt_ref": new_ref("ae_receipt"),
                    "receipt_hash": h,
                    "created_at": time.time(),
                },
            )
            _insert_row(
                conn,
                "ar_stage_runs",
                {
                    "run_ref": run_ref,
                    "request_ref": req_ref,
                    "cycle_ref": cycle_ref,
                    "stage": "idea",
                    "epoch": 1,
                    "context_pack_hash": h,
                    "current_attempt_ref": att_ref,
                    "status": "running",
                    "created_at": time.time(),
                    "updated_at": time.time(),
                },
            )
            _insert_row(
                conn,
                "ar_stage_attempts",
                {
                    "attempt_ref": att_ref,
                    "run_ref": run_ref,
                    "generation": 1,
                    "fence_ref": fence_ref,
                    "status": "running",
                    "created_at": time.time(),
                    "updated_at": time.time(),
                },
            )
            conn.execute(text("PRAGMA foreign_keys=ON"))

        author = ResearchRoot(
            kind="idea",
            run_ref=run_ref,
            attempt_ref=att_ref,
            root_session_ref=new_ref("root_session"),
            fence_ref=fence_ref,
            runtime_binding_hash=h,
            operation_ref=new_ref("op"),
        )
        ev_binding = _create_asset(
            runtime, tmp_path, "goal_evidence.txt", "New finding justifies goal shift.", quest_ref=quest_ref, key="ge1"
        )
        with runtime._database.read() as conn:
            direction_cut = graph.freeze_quest_direction(connection=conn, quest_ref=quest_ref, author=author)
        assert direction_cut["goal"]["goal_revision_ref"] == init_ref
        assert re.fullmatch(r"goal_conditions_[0-9a-z]{12}", str(direction_cut["conditions"]["basis_ref"]))
        assert re.fullmatch(r"goal_work_basis_[0-9a-z]{12}", str(direction_cut["work"]["basis_ref"]))

        evolved = graph.evolve_quest_goal(
            author=author,
            quest_ref=quest_ref,
            direction_cut=direction_cut,
            effect_id="evolve-short-1",
            decision=EvolutionSubmission(
                expected_revision=init_ref,
                cause={"kind": "evidence", "evidence": [{"version_ref": ev_binding.version_ref}]},
                replacement={
                    "goal": "Validate short goal_rev_ lineage cleanly.",
                    "completion_criteria": "All short refs verify.",
                },
                criteria_review="Previous criteria refined.",
                judgment="Evidence requires narrower objective.",
                conditions={"assessments": [], "newly_identified": []},
                arrangements=(WorkSubmission(kind="continue", work_ref=f"stage:{run_ref}", reason="Continue stage."),),
                following_direction="Proceed with updated goal.",
            ),
        )
        evolved_ref = str(evolved["goal"]["goal_revision_ref"])
        assert len(evolved_ref) == 21, evolved_ref
        assert re.fullmatch(r"goal_rev_[0-9a-z]{12}", evolved_ref), evolved_ref
        assert evolved_ref != init_ref
        intent_ref = str(evolved["work"]["intents"][0]["intent_ref"])
        assert re.fullmatch(r"goal_work_intent_[0-9a-z]{12}", intent_ref), intent_ref
        assert graph.query_quest_goal_revision(evolved_ref) == evolved["goal"]

        # After goal evolves (sequence != 0), missing frozen goal_revision_ref must NOT silently
        # substitute the newer evolved goal (P1-2); it raises OwnerConflict("reasoning_quest_goal_unavailable").
        from meta_research.owners.common import OwnerConflict
        with pytest.raises(OwnerConflict, match="reasoning_quest_goal_unavailable"):
            worker._goal_revision_ref(req_missing_frozen)

        # If context_pack carries top-level or nested frozen goal_revision_ref, recover that exact frozen ref
        req_top_frozen = SimpleNamespace(
            context_pack={"research_context": {}, "goal_revision_ref": init_ref},
            accepted_question=SimpleNamespace(quest_ref=quest_ref),
        )
        assert worker._goal_revision_ref(req_top_frozen) == init_ref
        req_nested_frozen = SimpleNamespace(
            context_pack={
                "research_context": {
                    "goal_revision_ref": None,
                    "quest_goal_revision": {"goal_revision_ref": evolved_ref},
                }
            },
            accepted_question=SimpleNamespace(quest_ref=quest_ref),
        )
        assert worker._goal_revision_ref(req_nested_frozen) == evolved_ref

        # Also check initial_goal_revision_ref helper consistency
        quest_obj = graph.query_quest_by_ref(quest_ref)
        assert initial_goal_revision_ref(quest_obj) == init_ref
    finally:
        runtime.close()


def test_a3_research_content_relaxes_short_bundle_report_and_formal_plan_regex(tmp_path: Path) -> None:
    runtime = _build_runtime(tmp_path)
    try:
        quest_ref, _ = _accept_root_question(runtime, "content-regex")
        for short_ref in (new_ref("bundle_report"), new_ref("formal_plan")):
            with pytest.raises(OwnerConflict) as err:
                read_content(
                    runtime.owners.research_graph,
                    runtime.owners.research_memory,
                    quest_ref=quest_ref,
                    source_ref=short_ref,
                    version_ref=short_ref,
                )
            assert err.value.code == "content_source_unbound"
            assert isinstance(err.value.details, dict)
            assert err.value.details.get("field_path") == ["source_ref"]
    finally:
        runtime.close()


def test_a4_selection_short_ref_collision_never_cross_binds(tmp_path: Path, monkeypatch) -> None:
    from meta_research import resource_selections as rs_mod

    runtime = _build_runtime(tmp_path)
    try:
        quest_ref, _ = _accept_root_question(runtime, "sel-collision")
        graph = runtime.owners.research_graph
        b1 = _create_asset(runtime, tmp_path, "env1.txt", "env-one", quest_ref=quest_ref, key="env1")
        b2 = _create_asset(runtime, tmp_path, "env2.txt", "env-two", quest_ref=quest_ref, key="env2")
        sel1 = {"asset_binding": b1.as_dict(), "path": None}
        sel2 = {"asset_binding": b2.as_dict(), "path": None}

        # Force deterministic short ref collision between two distinct ContentSelections
        monkeypatch.setattr(rs_mod, "content_selection_ref", lambda _s: "content_selection_zzzzzzzzzzzz")
        _environment(graph, quest_ref=quest_ref, selections=[sel1], semantic_key="env:col1", key="eq-col-1")
        _environment(graph, quest_ref=quest_ref, selections=[sel2], semantic_key="env:col2", key="eq-col-2")

        with pytest.raises(OwnerConflict, match="resource_selection_ambiguous"):
            graph.resolve_resource_selection("content_selection_zzzzzzzzzzzz", quest_ref=quest_ref)
    finally:
        runtime.close()


def test_a5_mounted_materials_stable_m1_m2_chronological_and_hidden_stability(tmp_path: Path) -> None:
    from meta_research.rg_overview import build_rg_overview
    from meta_research.work_materials import quest_material_aliases, resolve_quest_material_ref

    runtime = _build_runtime(tmp_path)
    client, auth_headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "m1-stability")
        f1 = tmp_path / "alpha_first.txt"
        f2 = tmp_path / "beta_second.txt"
        f3 = tmp_path / "gamma_third.txt"
        f1.write_text("material-1", encoding="utf-8")
        f2.write_text("material-2", encoding="utf-8")
        f3.write_text("material-3", encoding="utf-8")

        receiver = runtime.owners.human_collaboration.material_receiver("quest", quest_ref)
        r1 = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "mat-sub-1"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Batch 1 materials",
                "strength": 4,
                "work_materials": {
                    "receiver": receiver,
                    "selections": [_source(client, f1), _source(client, f2)],
                    "description": "First batch",
                },
            },
        )
        assert r1.status_code == 201, r1.text
        refs_batch1 = [item["reference_ref"] for item in r1.json()["work_materials"][0]["references"]]
        assert len(refs_batch1) == 2

        time.sleep(0.02)
        r2 = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "mat-sub-2"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Batch 2 materials",
                "strength": 4,
                "work_materials": {
                    "receiver": receiver,
                    "selections": [_source(client, f3)],
                    "description": "Second batch",
                },
            },
        )
        assert r2.status_code == 201, r2.text
        ref3 = r2.json()["work_materials"][0]["references"][0]["reference_ref"]

        with runtime._database.read() as conn:
            aliases = quest_material_aliases(conn, quest_ref)
        assert [(a.material_key, a.reference_ref) for a in aliases] == [
            ("M1", refs_batch1[0]),
            ("M2", refs_batch1[1]),
            ("M3", ref3),
        ]

        # Hide M1 -> M2 MUST STAY M2 (never shifts to M1!), M1 is invisible to agents
        hide = client.patch(
            f"/api/v1/work-materials/{refs_batch1[0]}/visibility",
            headers={**auth_headers, "Idempotency-Key": "hide-m1"},
            json={"visible_to_agents": False},
        )
        assert hide.status_code == 200
        with runtime._database.read() as conn:
            assert resolve_quest_material_ref(conn, quest_ref, "M1", require_visible=True) is None
            m2 = resolve_quest_material_ref(conn, quest_ref, "M2", require_visible=True)
            assert m2 is not None and m2.reference_ref == refs_batch1[1]
            m3 = resolve_quest_material_ref(conn, quest_ref, "M3", require_visible=True)
            assert m3 is not None and m3.reference_ref == ref3

            # rg_overview materials pointers expose M2/M3 (NOT raw material:<64hex>!)
            ov = build_rg_overview(
                research_graph=runtime.owners.research_graph,
                research_memory=runtime.owners.research_memory,
                human_collaboration=runtime.owners.human_collaboration,
                quest_ref=quest_ref,
            )
        pointers = ov["materials"]["pointers"]
        assert pointers
        for ptr in pointers:
            assert re.fullmatch(r"M[1-9]\d*", str(ptr["ref"])), ptr
            assert not str(ptr["ref"]).startswith("material:")
            assert ptr["reader"]["operation_id"] == "human_interaction.read"
            assert ptr["reader"]["arguments"]["reference_ref"] == ptr["ref"]
    finally:
        client.close()
        runtime.close()


# ---------------------------------------------------------------------------
# Workstream B: resolve_quest_evidence_ref + Anti-Oracle reference.invalid
# ---------------------------------------------------------------------------


def test_b1_resolve_quest_evidence_ref_all_categories_and_anti_oracle(tmp_path: Path) -> None:
    from meta_research.evidence_resolution import resolve_quest_evidence_ref
    from meta_research.error_contract import error_contract_from_exception

    runtime = _build_runtime(tmp_path)
    client, auth_headers = _authenticated_client(runtime)
    try:
        quest_a, question_a = _accept_root_question(runtime, "ev-quest-a")
        quest_b, question_b = _accept_root_question(runtime, "ev-quest-b")
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        human = runtime.owners.human_collaboration

        # 1. Empirical: Multi-Run target_commit_*, variant_run_*, evaluation_attempt_*, metric_result_*, baseline_*
        tc_a = _seed_multi_run_target_commit(runtime, tmp_path, quest_ref=quest_a, question_ref=question_a, tag="qa")
        tc_b = _seed_multi_run_target_commit(runtime, tmp_path, quest_ref=quest_b, question_ref=question_b, tag="qb")

        # Multi-run target_commit_* resolves cleanly as whole commit (NEVER ambiguous!)
        res_tc = resolve_quest_evidence_ref(
            quest_a, tc_a.commit_ref, research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_tc.entity_kind == "target_commit"
        assert res_tc.canonical_ref == tc_a.commit_ref
        assert res_tc.reader == {
            "operation_id": "research_graph.target_formal_results.read",
            "arguments": {"target_ref": tc_a.target_ref},
        }

        # variant_run_*, evaluation_attempt_*, metric_result_*, baseline_*, asset_version_*
        res_vr = resolve_quest_evidence_ref(
            quest_a, tc_a.variant_run_refs[1], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_vr.entity_kind == "variant_run"
        assert res_vr.reader == {"operation_id": "research_graph.formal_results.read", "arguments": {"ref": tc_a.variant_run_refs[1]}}

        res_ea = resolve_quest_evidence_ref(
            quest_a, tc_a.evaluation_attempt_refs[0], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_ea.entity_kind == "evaluation_attempt"
        assert res_ea.reader == {"operation_id": "research_graph.formal_results.read", "arguments": {"ref": tc_a.evaluation_attempt_refs[0]}}

        res_mr = resolve_quest_evidence_ref(
            quest_a, tc_a.metric_result_refs[0], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_mr.entity_kind == "metric_result"
        assert res_mr.reader["operation_id"] == "research_graph.formal_results.read"

        res_bl = resolve_quest_evidence_ref(
            quest_a, tc_a.baseline_ref, research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_bl.entity_kind == "baseline"
        assert res_bl.reader == {"operation_id": "research_graph.baselines.read", "arguments": {"baseline_ref": tc_a.baseline_ref}}

        res_av = resolve_quest_evidence_ref(
            quest_a, tc_a.result_asset_ref, research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_av.entity_kind == "asset_version"
        assert res_av.reader == {
            "operation_id": "research_memory.content.read",
            "arguments": {"source_ref": tc_a.result_asset_ref, "version_ref": tc_a.result_asset_ref},
        }

        # dataset_*, dataset_version_*, environment_*
        ds_asset = _create_asset(runtime, tmp_path, "ds.csv", "a,b\n1,2\n", quest_ref=quest_a, key="ds-a")
        ds_rec = _dataset(graph, key="ds-ev-a")
        dv_rec = _version(graph, ds_rec, ds_asset, key="dv-ev-a")
        graph.reference_dataset(
            dataset_version_ref=dv_rec["dataset_version_ref"],
            question_ref=question_a,
            purpose="Evidence resolution check",
            idempotency_key="ref-ds-a",
        )
        env_rec = _environment(graph, key="env-ev-a", semantic_key="env:ev-a", quest_ref=quest_a)
        res_ds = resolve_quest_evidence_ref(
            quest_a, ds_rec["dataset_ref"], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_ds.entity_kind == "dataset"
        assert res_ds.reader == {"operation_id": "research_graph.datasets.read", "arguments": {"dataset_ref": ds_rec["dataset_ref"]}}

        res_dv = resolve_quest_evidence_ref(
            quest_a, dv_rec["dataset_version_ref"], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_dv.entity_kind == "dataset_version"
        assert res_dv.reader == {"operation_id": "research_graph.datasets.read", "arguments": {"dataset_version_ref": dv_rec["dataset_version_ref"]}}

        res_env = resolve_quest_evidence_ref(
            quest_a, env_rec["environment_ref"], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_env.entity_kind == "environment"
        assert res_env.reader == {"operation_id": "research_graph.environments.read", "arguments": {"environment_ref": env_rec["environment_ref"]}}

        # 2. soft_constraint_* (Human guidance)
        g_resp = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "ev-guide-a"},
            json={"scope_ref": f"quest:{quest_a}", "text": "Use 5-fold cross validation.", "strength": 4},
        )
        assert g_resp.status_code == 201, g_resp.text
        sc_ref = g_resp.json()["constraint_ref"]
        res_sc = resolve_quest_evidence_ref(
            quest_a, sc_ref, research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_sc.entity_kind == "soft_constraint"
        assert res_sc.reader["operation_id"] == "human_interaction.read"
        assert res_sc.reader["arguments"]["entry_kind"] == "guidance"
        assert res_sc.reader["arguments"]["constraint_ref"] == sc_ref

        # 3. Literature: literature_* + literature_reference_* + clean paper_id (case-insensitive doi:)
        lit_asset = _create_asset(runtime, tmp_path, "paper.txt", "Paper body", quest_ref=quest_a, key="lit-a")
        lit_reg = graph.register_literature(
            quest_ref=quest_a,
            record_ref="doi:10.1000/test-paper",
            title="Test Paper on Spectral Norms",
            source="OpenAccess",
            fulltext_status="obtained",
            asset_bindings=[lit_asset.as_dict()],
            idempotency_key="lit-reg-a",
        )
        lit_ref_rec = graph.reference_literature(
            quest_ref=quest_a,
            literature_ref=lit_reg["ref"],
            question_ref=question_a,
            purpose="Supports method choice.",
            idempotency_key="lit-ref-a",
        )
        res_lit = resolve_quest_evidence_ref(
            quest_a, lit_reg["ref"], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_lit.entity_kind == "literature"
        assert res_lit.reader == {"operation_id": "research_graph.literature.read", "arguments": {"literature_ref": lit_reg["ref"]}}

        res_lit_ref = resolve_quest_evidence_ref(
            quest_a, lit_ref_rec["ref"], research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_lit_ref.entity_kind == "literature_reference"
        assert res_lit_ref.reader == {
            "operation_id": "research_graph.literature.read",
            "arguments": {"literature_ref": lit_ref_rec["ref"]},
        }

        # Clean paper_id (case-insensitive DOI)
        res_paper = resolve_quest_evidence_ref(
            quest_a, "doi:10.1000/TEST-PAPER", research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_paper.entity_kind == "paper"
        assert res_paper.reader["operation_id"] == "research_graph.literature.read"

        # 4. Human materials M1 & goal_rev_*
        m_file = tmp_path / "protocol_a.txt"
        m_file.write_text("Protocol notes", encoding="utf-8")
        m_resp = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "ev-mat-a"},
            json={
                "scope_ref": f"quest:{quest_a}",
                "text": "Quest A protocol material",
                "strength": 4,
                "work_materials": {
                    "receiver": human.material_receiver("quest", quest_a),
                    "selections": [_source(client, m_file)],
                    "description": "Quest A protocol",
                },
            },
        )
        assert m_resp.status_code == 201, m_resp.text
        res_m1 = resolve_quest_evidence_ref(
            quest_a, "M1", research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_m1.entity_kind == "material"
        assert res_m1.canonical_ref == "M1"
        assert res_m1.reader == {
            "operation_id": "human_interaction.read",
            "arguments": {"entry_kind": "materials", "reference_ref": "M1"},
        }

        goal_a_ref = str(graph.query_current_quest_goal_revision(quest_a)["goal_revision_ref"])
        res_goal = resolve_quest_evidence_ref(
            quest_a, goal_a_ref, research_graph=graph, research_memory=memory, human_collaboration=human
        )
        assert res_goal.entity_kind == "goal_revision"
        assert res_goal.reader == {"operation_id": "research_graph.quest_goal.read", "arguments": {"goal_revision_ref": goal_a_ref}}

        # Also test hidden M1 + raw internal material:<64hex> -> byte-identical Anti-Oracle!
        internal_m1_ref = m_resp.json()["work_materials"][0]["references"][0]["reference_ref"]
        assert internal_m1_ref.startswith("material:")
        hide_resp = client.patch(
            f"/api/v1/work-materials/{internal_m1_ref}/visibility",
            headers={**auth_headers, "Idempotency-Key": "ev-hide-m1"},
            json={"visible_to_agents": False},
        )
        assert hide_resp.status_code == 200, hide_resp.text

        # 5. Anti-Oracle: cross-Quest refs, hidden M1, raw internal material:<64hex>, & nonexistent refs produce BYTE-IDENTICAL reference.invalid!
        goal_b_ref = str(graph.query_current_quest_goal_revision(quest_b)["goal_revision_ref"])
        with pytest.raises(ContractViolation) as nonexistent_exc:
            resolve_quest_evidence_ref(
                quest_a,
                "target_commit_zzzzzzzzzzzz",
                research_graph=graph,
                research_memory=memory,
                human_collaboration=human,
                path="evidence_refs[0]",
            )
        baseline_err = nonexistent_exc.value
        assert baseline_err.code == "reference.invalid"
        baseline_env = error_contract_from_exception(
            baseline_err, phase="validation", operation_id="test.resolve"
        ).as_agent_envelope()

        # Fabricated version suffix must NOT resolve (P1-6)
        # Seed a withdrawn human response & unadopted snapshot for anti-Oracle completeness (P2-1)
        withdrawn_req_ref = new_ref("human_request")
        withdrawn_resp_ref = new_ref("human_response")
        unadopted_snap_ref = new_ref("literature_snapshot")
        now = time.time()
        with runtime._database.write() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _insert_row(
                conn,
                "owner_human_requests",
                {
                    "request_ref": withdrawn_req_ref,
                    "quest_ref": quest_a,
                    "kind": "offline_action",
                    "status": "withdrawn",
                    "created_at": now,
                    "updated_at": now,
                },
            )
            _insert_row(
                conn,
                "hc_human_request_responses",
                {
                    "response_ref": withdrawn_resp_ref,
                    "request_ref": withdrawn_req_ref,
                    "decision": "provided",
                    "facts_json": "{}",
                    "facts_hash": canonical_hash({}),
                    "note": "Withdrawn reply.",
                    "created_at": now,
                },
            )
            _insert_row(
                conn,
                "rm_literature_snapshots",
                {
                    "snapshot_ref": unadopted_snap_ref,
                    "quest_ref": None,
                    "created_at": now,
                },
            )
            conn.execute(text("PRAGMA foreign_keys=ON"))

        for foreign_ref in (
            tc_b.commit_ref,
            tc_b.evaluation_attempt_refs[0],
            tc_b.baseline_ref,
            tc_b.result_asset_ref,
            goal_b_ref,
            "M1",
            internal_m1_ref,
            "M99",
            "doi:10.1000/does-not-exist",
            "doi:10.1000/test-paper@invented",
            withdrawn_resp_ref,
            unadopted_snap_ref,
            "soft_constraint_zzzzzzzzzzzz",
            "literature_reference_zzzzzzzzzzzz",
        ):
            with pytest.raises(ContractViolation) as foreign_exc:
                resolve_quest_evidence_ref(
                    quest_a,
                    foreign_ref,
                    research_graph=graph,
                    research_memory=memory,
                    human_collaboration=human,
                    path="evidence_refs[0]",
                )
            err = foreign_exc.value
            assert err.code == "reference.invalid"
            assert err.message == baseline_err.message
            assert err.expected == baseline_err.expected
            assert err.path == baseline_err.path
            env = error_contract_from_exception(
                err, phase="validation", operation_id="test.resolve"
            ).as_agent_envelope()
            assert env == baseline_env, f"Oracle leak for {foreign_ref}: {env} != {baseline_env}"
    finally:
        client.close()
        runtime.close()


# ---------------------------------------------------------------------------
# Workstream C: Shared TargetOutcomeCard Projector & pathlib Path Boundary
# ---------------------------------------------------------------------------


def test_c1_target_outcome_card_committed_exact_metrics_neutral_label_and_budgets(tmp_path: Path) -> None:
    from meta_research.target_outcome_card import (
        TARGET_OUTCOME_STATUSES,
        TARGET_OUTCOME_TERMINAL_STATUSES,
        project_target_outcome_card,
    )
    from test_formal_run_snapshots import _scenario
    from test_stage_resource_handoff import _accept

    assert TARGET_OUTCOME_TERMINAL_STATUSES == frozenset(
        {"committed", "semantic_barrier", "technical_blocker", "cancelled"}
    )
    assert TARGET_OUTCOME_STATUSES == TARGET_OUTCOME_TERMINAL_STATUSES | frozenset({"pending", "running"})

    long_note = "# Multi-Run Observation\n\n" + ("Detailed experimental observation for trailing-zero check. " * 60)
    assert len(long_note) > 2500

    def mutate(doc: dict[str, object]) -> None:
        doc["notes"] = "Run r1 outperforms baseline on AUR with lower ECE."
        doc["summary"] = "Multi-run evaluation completed cleanly."
        doc["formal_runs"] = [
            {
                "run_key": "spectral-norm-resnet",
                "implementation_paths": ["implementation/v1"],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run1.txt", "outputs/analysis/research-note.md"],
                "evaluations": [
                    {
                        "attempt_key": "primary",
                        "metrics": {"metric:effect": 0.4998},
                        "summary": "Held-out fold 1",
                        "verdict": "improved",
                    }
                ],
            },
            {
                "run_key": "baseline-mlp",
                "implementation_paths": ["implementation/v2"],
                "checkpoint_paths": [],
                "artifact_paths": ["outputs/data/run2.txt"],
                "evaluations": [
                    {
                        "attempt_key": "primary",
                        "metrics": {"metric:effect": 0.41},
                        "summary": "Held-out fold 2",
                        "verdict": "baseline_verified",
                    }
                ],
            },
        ]
        doc["dataset_candidates"] = [
            {
                "name": "Clean EEG v2",
                "artifact_path": "outputs/data/run1.txt",
                "purpose": "Cleaned epochs",
            }
        ]

    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path / "card-real", mutate)
    try:
        _, ws_dir = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
            target_ref=handle.target_ref,
            target_run_ref=handle.target_run_ref,
            root_session_ref=handle.root_session_ref,
            attempt_ref=handle.execution_attempt_ref,
            fence_ref=handle.execution_fence_ref,
        )
        ws_path = Path(ws_dir)
        note_file = ws_path / "outputs" / "analysis" / "research-note.md"
        note_file.parent.mkdir(parents=True, exist_ok=True)
        note_file.write_text(long_note, encoding="utf-8")

        # Preserve exact trailing-zero numeric literals in raw outputs/result.json before finalizing!
        result_path = ws_path / "outputs" / "result.json"
        raw_text = result_path.read_text(encoding="utf-8")
        raw_text = raw_text.replace("0.4998", "0.49980").replace("0.41", "0.4100")
        assert "0.49980" in raw_text and "0.4100" in raw_text
        result_path.write_text(raw_text, encoding="utf-8")

        _manifest, accepted = _accept(runtime, lifecycle, memory, handle, evidence, finalizer)
        assert getattr(accepted, "target_commit_ref", None) is not None, (
            f"TargetCommit rejected: {getattr(accepted, 'code', accepted)!r} {getattr(accepted, 'feedback', '')!r}"
        )
        graph = runtime.owners.research_graph

        # Stage profile (Bundle / Reasoning): candidates included + 2000-char note excerpt
        stage_card = project_target_outcome_card(
            graph,
            target_ref=handle.target_ref,
            commit_ref=accepted.target_commit_ref,
            profile="bundle_report",
        )
        assert stage_card["status"] == "committed"
        assert "origin" not in stage_card
        assert stage_card.get("barrier") is None
        assert stage_card["detail_reader"] == {
            "operation_id": "research_graph.target_formal_results.read",
            "arguments": {"target_ref": handle.target_ref},
        }
        assert stage_card["runs_total"] == 2
        assert stage_card["runs_truncated"] is False
        assert len(stage_card["runs"]) == 2
        # Neutral runs[].label (NOT method_label) & exact trailing-zero strings!
        r1 = stage_card["runs"][0]
        assert r1["label"]
        assert "method_label" not in r1
        assert r1["metrics"]["metric:effect"] == "0.49980"
        assert stage_card["runs"][1]["metrics"]["metric:effect"] == "0.4100"
        # Candidates included in stage profile (non-empty)
        assert stage_card["candidates"] is not None
        assert len(stage_card["candidates"]["datasets"]) == 1
        # Note excerpt bounded at 2000 chars
        assert stage_card["research_notes"]
        assert 1000 < len(stage_card["research_notes"][0]["excerpt"]) <= 2000

        # Summary profile (Writing / Recorder / Web): omits candidates + 480-char note excerpt
        summary_card = project_target_outcome_card(
            graph,
            target_ref=handle.target_ref,
            commit_ref=accepted.target_commit_ref,
            profile="web",
            max_runs=1,
        )
        assert summary_card["status"] == "committed"
        assert "candidates" not in summary_card
        assert summary_card["runs_total"] == 2
        assert summary_card["runs_truncated"] is True
        assert len(summary_card["runs"]) == 1
        assert summary_card["detail_reader"]["operation_id"] == "research_graph.target_formal_results.read"
        assert len(summary_card["research_notes"][0]["excerpt"]) <= 480
    finally:
        runtime.close()


def test_c2_target_outcome_card_4_plus_2_states_barrier_origin_and_authorization_declined() -> None:
    from meta_research.target_outcome_card import (
        BARRIER_KINDS,
        project_target_outcome_card,
    )

    assert BARRIER_KINDS == frozenset(
        {
            "semantic_barrier",
            "technical_blocker",
            "dependency_cancelled",
            "goal_cancelled",
            "authorization_declined",
        }
    )

    rcpt = ReceiptProof(
        receipt_ref=new_ref("ar_receipt"),
        subject_ref="target_1",
        verified=True,
        currentness_known=True,
        current=True,
    )

    # 1. semantic_barrier (barrier.origin == "agent", NEVER top-level origin)
    sb = SemanticBarrier(
        target_ref="target_sb",
        target_run_ref="target_run_sb",
        execution_attempt_ref="att_sb",
        execution_fence_ref="fence_sb",
        experiment_keys=("brief_1",),
        reason="Dataset lacks required sampling rate.",
        route_dispositions=(),
        attempted_work="Inspected all 12 subjects.",
        evidence_refs=("M1",),
        required_changes=("Switch to high-rate cohort",),
    )
    sb_card = project_target_outcome_card(None, target_ref="target_sb", terminal=sb, profile="reasoning")
    assert sb_card["status"] == "semantic_barrier"
    assert "origin" not in sb_card
    assert sb_card["barrier"]["kind"] == "semantic_barrier"
    assert sb_card["barrier"]["origin"] == "agent"
    assert sb_card["barrier"]["reason"] == "Dataset lacks required sampling rate."
    assert sb_card["barrier"]["required_changes"] == ["Switch to high-rate cohort"]

    # 2. technical_blocker (system vs agent origin)
    tb_sys = TechnicalBlocker(
        target_ref="target_tb",
        target_run_ref="target_run_tb",
        execution_attempt_ref="att_tb",
        execution_fence_ref="fence_tb",
        blocker_ref=new_ref("blocker"),
        blocker_receipt=rcpt,
        reason="Worker exceeded isolated workspace quota.",
        recovery_ready=False,
    )
    tb_sys_card = project_target_outcome_card(
        None, target_ref="target_tb", terminal=tb_sys, barrier_origin="system", profile="rolling_bundle"
    )
    assert tb_sys_card["status"] == "technical_blocker"
    assert "origin" not in tb_sys_card
    assert tb_sys_card["barrier"]["kind"] == "technical_blocker"
    assert tb_sys_card["barrier"]["origin"] == "system"

    tb_agent = TechnicalBlocker(
        target_ref="target_tb2",
        target_run_ref="target_run_tb2",
        execution_attempt_ref="att_tb2",
        execution_fence_ref="fence_tb2",
        blocker_ref=new_ref("blocker"),
        blocker_receipt=rcpt,
        reason="Worker exited due to agent-triggered OOM.",
        recovery_ready=False,
    )
    tb_agent_card = project_target_outcome_card(
        None, target_ref="target_tb2", terminal=tb_agent, barrier_origin="agent", profile="rolling_bundle"
    )
    assert tb_agent_card["status"] == "technical_blocker"
    assert tb_agent_card["barrier"]["origin"] == "agent"

    # Cross-Target terminal mismatch MUST fail fast (P1-11)
    with pytest.raises(ValueError, match="target_outcome_card_target_mismatch"):
        project_target_outcome_card(
            None, target_ref="target_other", terminal=tb_sys, profile="rolling_bundle"
        )

    # 3. cancelled with authorization_declined, dependency_cancelled, goal_cancelled
    auth_declined_card = project_target_outcome_card(
        None,
        target_ref="target_ad",
        status="cancelled",
        barrier_kind="authorization_declined",
        barrier_reason="Human declined high-risk external cluster run.",
        profile="web",
    )
    assert auth_declined_card["status"] == "cancelled"
    assert "origin" not in auth_declined_card
    assert auth_declined_card["barrier"]["kind"] == "authorization_declined"
    assert auth_declined_card["barrier"]["origin"] == "system"

    dep_cancel_card = project_target_outcome_card(
        None,
        target_ref="target_dc",
        status="withdrawn",
        barrier_kind="dependency_cancelled",
        barrier_reason="Upstream target failed.",
        profile="recorder",
    )
    assert dep_cancel_card["status"] == "cancelled"
    assert dep_cancel_card["barrier"]["kind"] == "dependency_cancelled"
    assert dep_cancel_card["barrier"]["origin"] == "system"

    goal_disp = GoalWorkDisposition(
        disposition="cancelled",
        target_ref="target_gc",
        target_run_ref="target_run_gc",
        execution_attempt_ref=None,
        execution_fence_ref=None,
        terminal_fact_ref=new_ref("term"),
        goal_work_intent_ref=new_ref("goal_work_intent"),
        goal_revision_ref="goal_rev_000000000001",
        goal_revision_receipt_ref=new_ref("rg_receipt"),
        goal_revision_receipt_hash="b" * 64,
        reason="Quest goal pivoted.",
        retention_kind="inspected_none",
        custody_refs=(),
    )
    goal_cancel_card = project_target_outcome_card(None, target_ref="target_gc", terminal=goal_disp, profile="writing")
    assert goal_cancel_card["status"] == "cancelled"
    assert goal_cancel_card["barrier"]["kind"] == "goal_cancelled"
    assert goal_cancel_card["barrier"]["origin"] == "system"

    # 4. 2 observation-only in-progress states: pending (incl. pending_authorization normalization) & running
    pending_card = project_target_outcome_card(None, target_ref="target_p", status="pending_authorization", profile="web")
    assert pending_card["status"] == "pending"
    assert pending_card.get("barrier") is None

    running_card = project_target_outcome_card(None, target_ref="target_r", status="running", profile="web")
    assert running_card["status"] == "running"
    assert running_card.get("barrier") is None


def test_c3_pathlib_logical_relative_vs_local_host_paths(tmp_path: Path) -> None:
    from meta_research.paths import (
        join_logical_relative_path,
        logical_path_is_within,
        normalize_logical_relative_path,
        resolve_local_host_path,
    )

    rel = normalize_logical_relative_path("outputs/analysis/report.md")
    assert isinstance(rel, PurePosixPath)
    assert rel.as_posix() == "outputs/analysis/report.md"

    joined = join_logical_relative_path("outputs/data", "sub/metrics.csv")
    assert isinstance(joined, PurePosixPath)
    assert joined.as_posix() == "outputs/data/sub/metrics.csv"

    assert logical_path_is_within("outputs/data/sub/metrics.csv", "outputs/data") is True
    assert logical_path_is_within("outputs/data_extra/metrics.csv", "outputs/data") is False

    # Reject traversal, absolute paths, and backslashes
    for bad in ("../escape.txt", "/etc/passwd", "outputs\\win.txt", "C:drive.txt", "outputs/../secret"):
        with pytest.raises(ValueError):
            normalize_logical_relative_path(bad)

    host_root = tmp_path / "workspace"
    host_root.mkdir()
    resolved = resolve_local_host_path(host_root, "outputs/analysis/report.md")
    assert isinstance(resolved, Path)
    assert resolved.is_relative_to(host_root.resolve())
    assert resolved == host_root.resolve() / "outputs" / "analysis" / "report.md"


# ---------------------------------------------------------------------------
# Workstream D: Codex Adversarial Review P0 / P1 Regression Locks
# ---------------------------------------------------------------------------


def test_d1_pending_material_reserves_ordinal_and_hidden_guidance_material_is_filtered(tmp_path: Path) -> None:
    """Locks P0-1 (pending->ready stability) & P0-3 (hidden guidance attachments never leak via Agent Reader)."""
    from meta_research.evidence_resolution import resolve_quest_evidence_ref
    from meta_research.human_interaction_operations import human_interaction_operations
    from meta_research.work_materials import quest_material_aliases
    from test_ad2_batch2_3 import _human_interaction_op

    runtime = _build_runtime(tmp_path)
    client, auth_headers = _authenticated_client(runtime)
    try:
        quest_ref, _ = _accept_root_question(runtime, "p0-mat-lock")
        human = runtime.owners.human_collaboration
        graph = runtime.owners.research_graph
        receiver = human.material_receiver("quest", quest_ref)

        f1 = tmp_path / "early_pending.txt"
        f2 = tmp_path / "later_ready.txt"
        f1.write_text("Early pending content", encoding="utf-8")
        f2.write_text("Later ready content", encoding="utf-8")

        r1 = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "p0-sub-1"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Early guidance with material",
                "strength": 4,
                "work_materials": {
                    "receiver": receiver,
                    "selections": [_source(client, f1)],
                    "description": "Early material",
                },
            },
        )
        assert r1.status_code == 201, r1.text
        sub1_ref = r1.json()["work_materials"][0]["submission_ref"]
        ref1 = r1.json()["work_materials"][0]["references"][0]["reference_ref"]
        sc1_ref = r1.json()["constraint_ref"]

        # Simulate delayed delivery: submission 1 is still 'pending' when submission 2 becomes 'ready'
        with runtime._database.write() as conn:
            conn.execute(
                text("UPDATE hc_work_material_submissions SET state='pending' WHERE submission_ref=:s"),
                {"s": sub1_ref},
            )
        time.sleep(0.02)
        r2 = client.post(
            "/api/v1/human-collaboration/guidance",
            headers={**auth_headers, "Idempotency-Key": "p0-sub-2"},
            json={
                "scope_ref": f"quest:{quest_ref}",
                "text": "Later ready guidance",
                "strength": 4,
                "work_materials": {
                    "receiver": receiver,
                    "selections": [_source(client, f2)],
                    "description": "Later material",
                },
            },
        )
        assert r2.status_code == 201, r2.text
        ref2 = r2.json()["work_materials"][0]["references"][0]["reference_ref"]

        # While sub1 is pending, sub2 MUST already be M2 (NOT M1!) and M1 is not yet visible
        with runtime._database.read() as conn:
            vis_before = quest_material_aliases(conn, quest_ref, visible_only=True)
        assert [(a.material_key, a.reference_ref) for a in vis_before] == [("M2", ref2)]

        # When sub1 transitions to ready, sub1 is M1 and sub2 STAYS M2!
        with runtime._database.write() as conn:
            conn.execute(
                text("UPDATE hc_work_material_submissions SET state='ready' WHERE submission_ref=:s"),
                {"s": sub1_ref},
            )
        with runtime._database.read() as conn:
            vis_after = quest_material_aliases(conn, quest_ref, visible_only=True)
        assert [(a.material_key, a.reference_ref) for a in vis_after] == [("M1", ref1), ("M2", ref2)]

        # P0-3: Hide M1 and follow emitted ReaderRef for sc1_ref through REAL human_interaction.read!
        hide = client.patch(
            f"/api/v1/work-materials/{ref1}/visibility",
            headers={**auth_headers, "Idempotency-Key": "p0-hide-m1"},
            json={"visible_to_agents": False},
        )
        assert hide.status_code == 200, hide.text

        resolved_sc = resolve_quest_evidence_ref(
            quest_ref, sc1_ref, research_graph=graph, human_collaboration=human
        )
        op, ctx = _human_interaction_op(runtime, quest_ref)
        page = op.handler(ctx, dict(resolved_sc.reader["arguments"]))
        assert ref1 not in page["text"]
        assert str(f1) not in page["text"]
        assert "Early guidance with material" in page["text"]

        # P2-1: Follow emitted M2 ReaderRef through real human_interaction.read!
        resolved_m2 = resolve_quest_evidence_ref(
            quest_ref, "M2", research_graph=graph, human_collaboration=human
        )
        mat_page = op.handler(ctx, dict(resolved_m2.reader["arguments"]))
        assert mat_page["reference_ref"] == "M2"
        assert "Later ready content" in mat_page["text"]
    finally:
        client.close()
        runtime.close()


def test_d2_persisted_auth_declined_and_unbounded_blocked_runs_card_projection(tmp_path: Path) -> None:
    """Locks P1-12 (persisted declined authorization -> cancelled/authorization_declined) & P1-14 (25+ blocked runs + blocked eval on executed run)."""
    from meta_research.target_outcome_card import project_target_outcome_card

    runtime = _build_runtime(tmp_path)
    try:
        quest_ref, _ = _accept_root_question(runtime, "p1-card-locks")
        graph = runtime.owners.research_graph
        target_ref = new_ref("target")
        req_ref = new_ref("human_request")
        now = time.time()
        with runtime._database.write() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _insert_row(
                conn,
                "rg_targets",
                {
                    "target_ref": target_ref,
                    "graph_ref": new_ref("target_graph"),
                    "target_key": "high-risk-target",
                    "ordinal": 0,
                    "spec_json": canonical_json({"label": "High-risk GPU sweep", "brief_keys": ["brief_hr"]}),
                    "spec_hash": canonical_hash({"label": "High-risk GPU sweep", "brief_keys": ["brief_hr"]}),
                },
            )
            root_assertion = {
                "schema_ref": "meta-research/root-agent-human-request-target/v1",
                "condition": {
                    "schema_ref": "meta-research/target-execution-assertion/v1",
                    "operation": "execute_target",
                    "quest_ref": quest_ref,
                    "target_ref": target_ref,
                    "risk_class": "high",
                },
            }
            _insert_row(
                conn,
                "owner_human_requests",
                {
                    "request_ref": req_ref,
                    "quest_ref": quest_ref,
                    "kind": "capability_authorization",
                    "obligation": "Approve external cluster spend.",
                    "business_purpose": "Declined high-risk sweep.",
                    "target_assertion_json": canonical_json(root_assertion),
                    "target_assertion_hash": canonical_hash(root_assertion),
                    "status": "declined",
                    "created_at": now,
                    "updated_at": now,
                },
            )
            conn.execute(text("PRAGMA foreign_keys=ON"))

        card = project_target_outcome_card(graph, target_ref=target_ref, profile="web")
        assert card["status"] == "cancelled"
        assert "origin" not in card
        assert card["barrier"]["kind"] == "authorization_declined"
        assert card["barrier"]["origin"] == "system"

        # P1-14: 1 executed run (with 1 blocked evaluation) + 25 blocked runs -> runs_total == 26, runs_truncated == True
        blocked_doc = {
            "formal_runs": [
                {
                    "run_key": "primary",
                    "status": "executed",
                    "evaluations": [
                        {"attempt_key": "blocked_eval", "status": "blocked", "reason": "Missing GPU memory"}
                    ],
                },
                *[
                    {"run_key": f"blocked_run_{i:02d}", "status": "blocked", "reason": "Skipped"}
                    for i in range(25)
                ],
            ]
        }
        fake_commit = SimpleNamespace(
            commit_ref=new_ref("target_commit"),
            target_ref="target_many_blocked",
            evaluation_attempt_ref=None,
            result_disposition="confirmed",
            closure={
                "formal_metric": {"metrics": {"AUR": 0.45}},
                "result_content": {"content": blocked_doc},
            },
        )
        many_card = project_target_outcome_card(
            None,
            target_ref="target_many_blocked",
            commit=fake_commit,
            profile="bundle_report",
        )
        assert many_card["status"] == "committed"
        assert many_card["runs_total"] == 26
        assert many_card["runs_truncated"] is True
        assert len(many_card["runs"]) == 25
        # Blocked evaluation on executed run 'primary' was attached, NOT dropped!
        primary_evals = many_card["runs"][0]["evaluations"]
        assert any(ev.get("attempt_key") == "blocked_eval" and ev.get("status") == "not_executed" for ev in primary_evals)
    finally:
        runtime.close()


def test_d3_human_response_reader_without_hc_and_goal_recovery_nested(tmp_path: Path) -> None:
    """Locks P1-9 (human_response Reader works without HC) & P1-2 (nested research_context.quest_goal_revision recovery)."""
    from meta_research.evidence_resolution import resolve_quest_evidence_ref
    from meta_research.reasoning_stage import ReasoningStageWorker

    runtime = _build_runtime(tmp_path)
    try:
        quest_ref, question_ref = _accept_root_question(runtime, "p1-resp-goal")
        graph = runtime.owners.research_graph

        # P1-2: recover nested research_context.quest_goal_revision.goal_revision_ref
        goal_ref = str(graph.query_current_quest_goal_revision(quest_ref)["goal_revision_ref"])
        worker = ReasoningStageWorker.__new__(ReasoningStageWorker)
        worker._research_graph = graph
        req = SimpleNamespace(
            accepted_question=SimpleNamespace(quest_ref=quest_ref, question_ref=question_ref),
            context_pack={
                "research_context": {
                    "goal_revision_ref": None,
                    "quest_goal_revision": {"goal_revision_ref": goal_ref, "quest_ref": quest_ref},
                }
            },
        )
        assert worker._goal_revision_ref(req) == goal_ref

        # P1-9: human_response resolved with research_graph only -> Reader omits mismatched version_ref
        req_ref = new_ref("human_request")
        resp_ref = new_ref("human_response")
        now = time.time()
        with runtime._database.write() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _insert_row(
                conn,
                "owner_human_requests",
                {
                    "request_ref": req_ref,
                    "quest_ref": quest_ref,
                    "kind": "offline_action",
                    "status": "satisfied",
                    "created_at": now,
                    "updated_at": now,
                },
            )
            _insert_row(
                conn,
                "hc_human_request_responses",
                {
                    "response_ref": resp_ref,
                    "request_ref": req_ref,
                    "decision": "provided",
                    "facts_json": "{}",
                    "facts_hash": canonical_hash({}),
                    "note": "Confirmed protocol parameters.",
                    "created_at": now,
                },
            )
            conn.execute(text("PRAGMA foreign_keys=ON"))

        resolved = resolve_quest_evidence_ref(quest_ref, resp_ref, research_graph=graph)
        assert resolved.entity_kind == "human_response"
        assert "version_ref" not in resolved.reader["arguments"]
        assert resolved.reader == {
            "operation_id": "human_interaction.read",
            "arguments": {
                "entry_kind": "responses",
                "request_ref": req_ref,
                "response_ref": resp_ref,
            },
        }
    finally:
        runtime.close()
