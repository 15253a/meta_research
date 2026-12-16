"""Regression coverage for 0093 schema slimming, 6-role artifacts, flat literature candidates, and 2 fixes."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest
from sqlalchemy import text

from meta_research.feed import DurableFeed
from meta_research.migration import upgrade_database
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.research_memory import _frozen_reasoning_evidence_closure
from meta_research.owners.target_root_lifecycle import SQLiteTargetRootLifecycleAuthority
from meta_research.reasoning_contract import plan_evidence_reuse_leaves
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from meta_research.target_commit_evidence import TargetCommitEvidenceCatalog
from meta_research.target_run_finalizer import (
    SQLiteTargetRootCompletionMemoryAuthority,
    TargetRootCompletionEvidence,
    TargetRunFinalizer,
)
from test_dataset_effect_scope_recovery import _scope
from test_public_bundle_stage import _ParallelTwoTargetBundleSkill, _bundle_runtime
from test_root_formal_entities import _accept
from test_stage_resource_handoff import _accepted, _bundle_channel, _call
from test_target_launch_admission import _ready_launch
from test_target_measurement_domain_authority import _accept_initial_graph
from test_target_root_finalizer import (
    _EvidenceReader,
    _admit_independent_target_root,
    _completion_handoff,
    _root_finalizer_fixture,
)


def test_0093_migration_schema_slimming_empty_db_upgrade(tmp_path: Path) -> None:
    db_path = tmp_path / "fresh_0093.sqlite3"
    upgrade_database(db_path)

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        tmp_tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '_alembic_tmp_%'"
            ).fetchall()
        ]
        assert tmp_tables == []

        indexes = {
            row[1]
            for row in conn.execute("PRAGMA index_list(rg_experiment_asset_roles)").fetchall()
        }
        assert "ix_rg_asset_roles_current_subject" in indexes

        for child_table in (
            "rg_evaluation_attempt_checkpoints",
            "rg_metric_results",
            "rg_target_measurement_attempt_bindings",
        ):
            fk_parents = {
                row[2]
                for row in conn.execute(f"PRAGMA foreign_key_list({child_table})").fetchall()
            }
            assert "rg_experiment_asset_roles" in fk_parents

        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='rg_experiment_asset_roles'"
        ).fetchone()[0]
        assert "'environment_asset'" in ddl
        assert "'literature_asset'" in ddl
        assert "'result_content'" in ddl
        assert "'result_document'" not in ddl

        mat_cols = {
            row[1]: row for row in conn.execute("PRAGMA table_info(hc_work_material_references)").fetchall()
        }
        assert "visible_to_agents" in mat_cols
        assert str(mat_cols["visible_to_agents"][4]) == "1"

        conn.execute("PRAGMA foreign_keys = OFF")
        base_cols = (
            "subject_kind, subject_ref, role, ordinal, asset_ref, version_ref, "
            "content_hash, manifest_hash, asset_receipt_ref, asset_receipt_hash, "
            "receipt_ref, receipt_hash, accepted_at"
        )
        valid_cases = [
            ("role-env-vr", "variant_run", "vr-1", "environment_asset"),
            ("role-lit-vr", "variant_run", "vr-1", "literature_asset"),
            ("role-env-ea", "evaluation_attempt", "ea-1", "environment_asset"),
            ("role-lit-ea", "evaluation_attempt", "ea-1", "literature_asset"),
            ("role-res-ea", "evaluation_attempt", "ea-1", "result_content"),
        ]
        for idx, (role_ref, skind, sref, role) in enumerate(valid_cases):
            conn.execute(
                f"INSERT INTO rg_experiment_asset_roles (role_ref, {base_cols}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    role_ref, skind, sref, role, idx, f"asset-{idx}", f"ver-{idx}",
                    "a" * 64, "b" * 64, f"ar-{idx}", "c" * 64, f"rr-{idx}", "d" * 64, 1.0,
                ),
            )
        for bad_idx, (skind, role) in enumerate([("variant_run", "unknown_asset"), ("variant_run", "result_content")]):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    f"INSERT INTO rg_experiment_asset_roles (role_ref, {base_cols}) "
                    "VALUES (?, ?, ?, ?, 0, 'a-bad', 'v-bad', ?, ?, 'ar-bad', ?, 'rr-bad', ?, 1.0)",
                    (f"bad-{bad_idx}", skind, "vr-bad", role, "a" * 64, "b" * 64, "c" * 64, "d" * 64),
                )

        conn.execute(
            "INSERT INTO hc_work_material_references "
            "(reference_ref, submission_ref, ordinal, selection_json, selection_hash) "
            "VALUES ('ref-default', 'sub-1', 0, '{}', ?)",
            ("a" * 64,),
        )
        assert conn.execute(
            "SELECT visible_to_agents FROM hc_work_material_references WHERE reference_ref='ref-default'"
        ).scalar_one() == 1 if hasattr(conn, "scalar_one") else conn.execute(
            "SELECT visible_to_agents FROM hc_work_material_references WHERE reference_ref='ref-default'"
        ).fetchone()[0] == 1
        conn.execute(
            "INSERT INTO hc_work_material_references "
            "(reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents) "
            "VALUES ('ref-hidden', 'sub-1', 1, '{}', ?, 0)",
            ("a" * 64,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO hc_work_material_references "
                "(reference_ref, submission_ref, ordinal, selection_json, selection_hash, visible_to_agents) "
                "VALUES ('ref-bad', 'sub-1', 2, '{}', ?, 2)",
                ("a" * 64,),
            )


def test_run_only_6role_environment_and_flat_literature_candidates_roundtrip(tmp_path: Path) -> None:
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        (workspace / "outputs/environments").mkdir(parents=True, exist_ok=True)
        (workspace / "outputs/environments/env.json").write_text('{"python":"3.10"}\n', encoding="utf-8")
        (workspace / "outputs/literature").mkdir(parents=True, exist_ok=True)
        (workspace / "outputs/literature/paper-a.txt").write_text("Paper A full text\n", encoding="utf-8")
        (workspace / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (workspace / "outputs/analysis/note-a.md").write_text("Detailed reading notes A\n", encoding="utf-8")

        document = json.loads((workspace / "outputs/result.json").read_text(encoding="utf-8"))
        checkpoints = [
            item["relative_path"] for item in document.get("retained_artifacts", []) if item["role"] == "checkpoint"
        ]
        document["metrics"] = {}
        document["result_disposition"] = "uncertain"
        document["formal_runs"] = [{
            "run_key": "run-only-lit",
            "checkpoint_paths": checkpoints,
            "artifact_paths": [
                "logs/train.log",
                "outputs/environments/env.json",
                "outputs/literature/paper-a.txt",
                "outputs/analysis/note-a.md",
            ],
            "evaluations": [],
        }]
        document["retained_artifacts"] = [
            *[{"role": "checkpoint", "relative_path": cp} for cp in checkpoints],
            {"role": "log", "relative_path": "logs/train.log"},
            {"role": "environment", "relative_path": "outputs/environments/env.json"},
            {"role": "literature", "relative_path": "outputs/literature/paper-a.txt"},
            {"role": "analysis", "relative_path": "outputs/analysis/note-a.md"},
        ]
        document["environment_candidates"] = [{
            "artifact_path": "outputs/environments/env.json",
            "name": "Python 3.10 environment",
            "purpose": "Reproduce execution dependencies.",
        }]
        document["literature_candidates"] = [
            {
                "record_ref": "lit:paper-a",
                "title": "Paper A",
                "source": "arxiv:2501.0001",
                "fulltext_status": "obtained",
                "reading_summary": "Supports baseline feasibility.",
                "artifact_path": "outputs/literature/paper-a.txt",
            },
            {
                "record_ref": "lit:paper-b",
                "title": "Paper B",
                "source": "doi:10.1000/paper-b",
                "fulltext_status": "missing",
                "reading_summary": "Metadata only: abstract contradicts baseline.",
                "artifact_path": None,
            },
        ]
        (workspace / "outputs/result.json").write_text(canonical_json(document), encoding="utf-8")

        accepted, manifest = _accept(runtime, lifecycle, memory, handle, evidence)
        assert getattr(accepted, "issuer", None) != "research_graph", getattr(accepted, "feedback", "")

        bundle_channel = _bundle_channel(runtime)
        facts = _accepted(_call(
            runtime, bundle_channel, "research_graph.target_formal_results.read", target_ref=handle.target_ref
        ))
        item = facts["items"][0]
        assert item["evaluation_attempt"] is None and item["evaluation_artifacts"] == []
        roles = {art["role"] for art in item["run_artifacts"]}
        assert {"log_asset", "analysis_asset", "environment_asset", "literature_asset"} <= roles

        lit_cands = facts["resource_candidates"]["literature_candidates"]
        assert len(lit_cands) == 2
        obtained, missing = lit_cands
        assert obtained["fulltext_status"] == "obtained"
        assert isinstance(obtained["asset_binding"], dict) and "reader" in obtained
        assert obtained["producers"][0]["role"] == "literature_asset"
        assert missing["fulltext_status"] == "missing"
        assert missing["asset_binding"] is None and missing["producers"] == [] and "reader" not in missing

        graph_record = runtime.owners.research_graph.query_target_graph(authority.stage_request_ref)

        def call_gw(op: str, **args: object) -> dict[str, object]:
            return _accepted(_call(runtime, bundle_channel, op, **args))

        read_args = obtained["reader"]["arguments"]
        content = call_gw("research_memory.content.read", **read_args, offset=0, limit=1024)
        assert content["text"] == "Paper A full text\n"

        reg = call_gw(
            "research_graph.literature.register",
            effect_id="reg-lit-a",
            record_ref="lit:paper-a",
            title="Paper A",
            source="arxiv:2501.0001",
            fulltext_status="obtained",
            asset_bindings=[obtained["asset_binding"]],
        )["result"]
        note_binding = next(
            e.binding.as_dict() for e in manifest.entries if e.declared_relative_path == "outputs/analysis/note-a.md"
        )
        quest_question_ref = call_gw("research_graph.questions.page", query="", offset=0, limit=1)["items"][0]["question_ref"]
        ref_res = call_gw(
            "research_graph.literature.reference",
            effect_id="ref-lit-a",
            literature_ref=reg["ref"],
            question_ref=quest_question_ref,
            research_ref=handle.target_ref,
            purpose="Cite Target-frozen literature and analysis note.",
            reading_summary="Supports baseline feasibility.",
            reading_bindings=[obtained["asset_binding"], note_binding],
        )["result"]
        assert len(ref_res["reading_bindings"]) == 2

        commit = next(
            c for c in runtime.owners.research_graph.query_target_commits(authority.graph_ref)
            if c.commit_ref == accepted.target_commit_ref
        )
        runtime.bundle_stage._publish_target_commit_evidence(
            quest_ref=graph_record.quest_ref, commit=commit
        )
        catalog = TargetCommitEvidenceCatalog(runtime.owners.research_graph, runtime.owners.research_memory)
        _, plan_entries = catalog.query_plan_evidence_catalog(
            quest_ref=graph_record.quest_ref, target_commit_refs=(commit.commit_ref,)
        )
        assert len(plan_entries) == 1
        leaves = catalog.resolve_reasoning_target_evidence_leaves(
            quest_ref=graph_record.quest_ref, target_commit_refs=(commit.commit_ref,)
        )
        assert len(leaves) == 1 and leaves[0].role == "WorkProduct"
        frozen = _frozen_reasoning_evidence_closure(
            {
                "question_literature_input": {"kind": "none"},
                "plan_evidence_input": {"kind": "none", "basis_stage_commit_refs": []},
                "accepted_target_commit_closures": [commit.closure["accepted_measurement"]],
            },
            revision_verifier=None,
        )
        assert frozen[0]["owner_acceptance_receipt_ref"] == commit.receipt.receipt_ref
    finally:
        runtime.close()


def test_failed_evaluation_workproduct_receipt_3way_consistency(tmp_path: Path) -> None:
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        (workspace / "outputs/analysis").mkdir(parents=True, exist_ok=True)
        (workspace / "outputs/analysis/failure-report.md").write_text(
            "Evaluation crashed cleanly due to convergence failure.\n", encoding="utf-8"
        )
        document = json.loads((workspace / "outputs/result.json").read_text(encoding="utf-8"))
        checkpoints = [
            item["relative_path"] for item in document.get("retained_artifacts", []) if item["role"] == "checkpoint"
        ]
        document["metrics"] = {}
        document["result_disposition"] = "uncertain"
        document["formal_runs"] = [{
            "run_key": "failed-eval-run",
            "checkpoint_paths": checkpoints,
            "artifact_paths": ["logs/train.log"],
            "evaluations": [{
                "attempt_key": "failed-eval",
                "status": "failed",
                "summary": "Diverged cleanly during verification.",
                "verdict": "inconclusive",
                "artifact_paths": ["outputs/analysis/failure-report.md"],
            }],
        }]
        document["retained_artifacts"] = [
            *[{"role": "checkpoint", "relative_path": cp} for cp in checkpoints],
            {"role": "log", "relative_path": "logs/train.log"},
            {"role": "analysis", "relative_path": "outputs/analysis/failure-report.md"},
        ]
        (workspace / "outputs/result.json").write_text(canonical_json(document), encoding="utf-8")

        accepted, _ = _accept(runtime, lifecycle, memory, handle, evidence)
        graph = runtime.owners.research_graph
        graph_record = graph.query_target_graph(authority.stage_request_ref)
        commit = next(
            c for c in graph.query_target_commits(authority.graph_ref)
            if c.commit_ref == accepted.target_commit_ref
        )
        runtime.bundle_stage._publish_target_commit_evidence(
            quest_ref=graph_record.quest_ref, commit=commit
        )
        catalog = TargetCommitEvidenceCatalog(graph, runtime.owners.research_memory)
        _, plan_entries = catalog.query_plan_evidence_catalog(
            quest_ref=graph_record.quest_ref, target_commit_refs=(commit.commit_ref,)
        )
        leaves = catalog.resolve_reasoning_target_evidence_leaves(
            quest_ref=graph_record.quest_ref, target_commit_refs=(commit.commit_ref,)
        )
        assert len(leaves) == 1 and leaves[0].role == "WorkProduct"
        leaf = leaves[0]
        assert leaf.target_commit_acceptance_receipt.receipt_ref == commit.receipt.receipt_ref

        use_obj = {
            "obligation_key": "obligation:failed-eval",
            "evidence_ref": leaf.evidence_ref,
            "supported_claim": "Evaluates convergence failure from the retained report.",
            "support_boundary": "The single failed Evaluation attempt.",
            "contributing_idea_refs": ["idea:1"],
        }
        entry_hash = canonical_hash(plan_entries[0].entry_hash if hasattr(plan_entries[0], "entry_hash") else {
            "evidence_ref": leaf.evidence_ref
        })
        plan_leaves = plan_evidence_reuse_leaves({
            "plan_evidence_input": {
                "kind": "accepted",
                "formal_plan_binding": {"formal_plan_ref": "formal-plan:prior"},
                "evidence_reuse_set": [use_obj],
                "evidence_reuse_closure": [{
                    "schema_ref": "meta-research/evidence-reuse-leaf/v1",
                    "kind": "EvidenceReuseLeaf",
                    "evidence_ref": leaf.evidence_ref,
                    "role": "WorkProduct",
                    "evidence_item_ref": leaf.evidence_item_ref,
                    "source_role_ref": leaf.source_role_ref,
                    "source_variant_run_ref": leaf.source_variant_run_ref,
                    "source_evaluation_attempt_ref": None,
                    "source_subject_kind": "VariantRun",
                    "source_subject_ref": leaf.source_variant_run_ref,
                    "target_commit_ref": leaf.target_commit_ref,
                    "asset_version_ref": leaf.asset_version_ref,
                    "evidence_catalog_entry_hash": entry_hash,
                    "evidence_use_hashes": [canonical_hash(use_obj)],
                    "evidence_asset_receipt": leaf.evidence_asset_receipt.as_public_dict(),
                    "evidence_role_receipt": leaf.evidence_role_receipt.as_public_dict(),
                    "formal_measurement_acceptance_receipt": None,
                    "target_commit_acceptance_receipt": leaf.target_commit_acceptance_receipt.as_public_dict(),
                }],
            }
        })
        rm_frozen = _frozen_reasoning_evidence_closure(
            {
                "question_literature_input": {"kind": "none"},
                "plan_evidence_input": {"kind": "none", "basis_stage_commit_refs": []},
                "accepted_target_commit_closures": [commit.closure["accepted_measurement"]],
            },
            revision_verifier=None,
        )
        assert (
            leaf.target_commit_acceptance_receipt.receipt_ref
            == plan_leaves[0]["owner_acceptance_receipt_ref"]
            == rm_frozen[0]["owner_acceptance_receipt_ref"]
            == commit.receipt.receipt_ref
        )
    finally:
        runtime.close()


def test_cross_commit_shared_variant_run_runs_distinct_evaluations(tmp_path: Path) -> None:
    class _SharedProtocolParallelSkill(_ParallelTwoTargetBundleSkill):
        def _target_plan(self, request):
            document = super()._target_plan(request)
            candidates = document["initial_strategy_update"]["candidates"]
            first = candidates[0]["measurement_contract"]
            for candidate in candidates[1:]:
                measurement = candidate["measurement_contract"]
                measurement["evaluation_protocol_lineage"] = deepcopy(
                    first["evaluation_protocol_lineage"]
                )
                measurement["protocol_version"] = deepcopy(first["protocol_version"])
            return document

    runtime = _bundle_runtime(
        tmp_path / "shared-run", bundle_skill_provider=_SharedProtocolParallelSkill()
    )
    try:
        _current, graph = _accept_initial_graph(runtime)
        t0, t1 = graph.targets
        by_ref = {t.target_ref: t for t in (t0, t1)}
        feed = DurableFeed(runtime._database)
        lifecycle = SQLiteTargetRootLifecycleAuthority(
            runtime._database, feed, runtime.target_run_authorities.agent_runtime
        )
        memory = SQLiteTargetRootCompletionMemoryAuthority(
            runtime._database, feed, runtime.owners.research_memory, lifecycle
        )

        # Wait for the first real dispatch decision from the Bundle frontier.
        bundle_run = None
        decisions = ()
        for _ in range(16):
            runtime.bundle_stage.process_once()
            bundle_run = runtime.owners.agent_runtime.query_bundle_stage_run(graph.request_ref)
            if bundle_run is not None:
                decisions = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(bundle_run.run_ref)
                if decisions and decisions[-1].action == "dispatch":
                    break
        assert bundle_run is not None and decisions and decisions[-1].action == "dispatch"
        disp0 = decisions[-1]
        first_target = by_ref[disp0.selected_target_refs[0]]
        _, cand0, plan0, _, h0 = _admit_independent_target_root(
            runtime, ready=(graph, first_target, bundle_run, disp0, None), key_prefix="t0:"
        )
        with runtime._database.read() as connection:
            launch_ref0 = connection.execute(
                text("SELECT launch_ref FROM ar_target_launches WHERE target_ref = :target_ref"),
                {"target_ref": h0.target_ref},
            ).scalar_one()
        lifecycle.activate(
            launch_ref=launch_ref0, handle=h0, candidate=cand0, formal_plan=plan0, idempotency_key="activate-t0"
        )

        def setup_target(handle, key: str, shared_run_ref: str | None = None):
            _, ws = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
                target_ref=handle.target_ref, target_run_ref=handle.target_run_ref,
                root_session_ref=handle.root_session_ref, attempt_ref=handle.execution_attempt_ref,
                fence_ref=handle.execution_fence_ref,
            )
            (ws / "implementation/train.py").write_text("print('shared')\n", encoding="utf-8")
            (ws / "outputs").mkdir(exist_ok=True)
            (ws / "logs").mkdir(exist_ok=True)
            (ws / "logs/eval.log").write_text(f"log {key}\n", encoding="utf-8")
            auth = runtime.owners.research_graph.query_target_measurement_domain_authority(handle.target_ref)
            metrics = {
                m: (1.0 if shared_run_ref is None else 2.0) + idx
                for idx, m in enumerate(auth.measurement_contract.protocol_version.required_metric_keys)
            }
            if shared_run_ref is None:
                checkpoints = []
                retained = [{"role": "log", "relative_path": "logs/eval.log"}]
                if auth.measurement_contract.checkpoint_policy == "required":
                    (ws / "outputs/shared.ckpt").write_bytes(b"ckpt-r")
                    checkpoints = ["outputs/shared.ckpt"]
                    retained.append({"role": "checkpoint", "relative_path": "outputs/shared.ckpt"})
                run_decl = {
                    "run_key": "shared-run",
                    "checkpoint_paths": checkpoints,
                    "artifact_paths": ["logs/eval.log"],
                    "evaluations": [{"attempt_key": "eval-1", "metrics": metrics, "artifact_paths": []}],
                }
            else:
                retained = [{"role": "log", "relative_path": "logs/eval.log"}]
                run_decl = {
                    "run_key": "shared-run",
                    "variant_run_ref": shared_run_ref,
                    "evaluations": [{"attempt_key": "eval-2", "metrics": metrics, "artifact_paths": ["logs/eval.log"]}],
                }
            doc = {
                "schema_ref": auth.measurement_contract.result_schema_ref,
                "metrics": metrics,
                "result_disposition": "positive",
                "formal_runs": [run_decl],
                "retained_artifacts": retained,
            }
            if shared_run_ref is None:
                doc["baseline_forward_contract"] = {
                    "method_key": "test/accepted-baseline-prediction",
                    "method_version": "1",
                    "method_contract": {
                        "schema_ref": "test/baseline-forward/v1",
                        "input_role": "accepted baseline",
                        "output_role": "frozen prediction",
                    },
                }
                doc["variant_recipe"] = {
                    "schema_ref": "test/variant-recipe/v1",
                    "semantic_delta": "fixture-primary-run",
                }
            (ws / "outputs/result.json").write_text(canonical_json(doc), encoding="utf-8")
            ev = TargetRootCompletionEvidence(
                target_ref=handle.target_ref, target_run_ref=handle.target_run_ref,
                attempt_ref=handle.execution_attempt_ref, attempt_generation=1,
                root_session_ref=handle.root_session_ref,
                fence_ref=handle.execution_fence_ref,
                native_session_ref=f"native-{key}", operation_ref=f"op-{key}",
                operation_generation=1, workspace_ref=_, evidence_ref=f"ev-{key}",
                evidence_sequence=1, observed_at=1.0,
                final_text=f"done {key}",
                final_text_sha256=hashlib.sha256(f"done {key}".encode()).hexdigest(),
            )
            fin = TargetRunFinalizer(
                lifecycle=lifecycle, memory=memory,
                workspace_resolver=runtime.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(ev),
                measurement_authority=runtime.owners.research_graph,
            )
            frozen = fin.finalize(handle=handle, evidence=ev)
            man = memory.query(frozen.manifest_ref)
            acc = runtime.owners.research_graph.accept_target_commit_from_root_completion(
                completion=lifecycle.query_completion(handle.target_ref),
                manifest=man, result_document=man.result_document, idempotency_key=f"commit-{key}",
            )
            assert getattr(acc, "issuer", None) != "research_graph", getattr(acc, "feedback", "")
            return acc

        second_target = t1 if first_target.target_ref == t0.target_ref else t0
        h1 = None
        if second_target.target_ref in disp0.selected_target_refs:
            _, cand1, plan1, _, h1 = _admit_independent_target_root(
                runtime, ready=(graph, second_target, bundle_run, disp0, None), key_prefix="t1:"
            )
            with runtime._database.read() as connection:
                launch_ref1 = connection.execute(
                    text("SELECT launch_ref FROM ar_target_launches WHERE target_ref = :target_ref"),
                    {"target_ref": h1.target_ref},
                ).scalar_one()
            lifecycle.activate(
                launch_ref=launch_ref1, handle=h1, candidate=cand1, formal_plan=plan1, idempotency_key="activate-t1"
            )
        acc0 = setup_target(h0, "t0")
        facts0 = runtime.owners.research_graph.query_target_formal_results(first_target.target_ref)
        shared_run_ref = facts0[0]["variant_run_ref"]

        if h1 is None:
            prev_len = len(decisions)
            for _ in range(16):
                runtime.bundle_stage.process_once()
                decisions = runtime.owners.agent_runtime.query_bundle_dispatch_decisions(bundle_run.run_ref)
                if len(decisions) > prev_len and decisions[-1].action == "dispatch":
                    break
            disp1 = decisions[-1]
            second_target = by_ref[disp1.selected_target_refs[0]]
            _, cand1, plan1, _, h1 = _admit_independent_target_root(
                runtime, ready=(graph, second_target, bundle_run, disp1, None), key_prefix="t1:"
            )
            with runtime._database.read() as connection:
                launch_ref1 = connection.execute(
                    text("SELECT launch_ref FROM ar_target_launches WHERE target_ref = :target_ref"),
                    {"target_ref": h1.target_ref},
                ).scalar_one()
            lifecycle.activate(
                launch_ref=launch_ref1, handle=h1, candidate=cand1, formal_plan=plan1, idempotency_key="activate-t1"
            )
        acc1 = setup_target(h1, "t1", shared_run_ref=shared_run_ref)
        facts1 = runtime.owners.research_graph.query_target_formal_results(second_target.target_ref)
        assert acc0.target_commit_ref != acc1.target_commit_ref
        assert facts1[0]["variant_run_ref"] == shared_run_ref
        assert facts1[0]["evaluation_attempt_ref"] != facts0[0]["evaluation_attempt_ref"]
    finally:
        runtime.close()


def test_rejected_manifest_m1_cannot_borrow_accepted_m2_commit(tmp_path: Path) -> None:
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        (workspace / "outputs/data").mkdir(parents=True, exist_ok=True)
        (workspace / "outputs/data/m1_only.txt").write_text("m1 unaccepted asset\n", encoding="utf-8")
        good_doc = json.loads((workspace / "outputs/result.json").read_text(encoding="utf-8"))
        bad_doc = json.loads(canonical_json(good_doc))
        bad_doc["formal_runs"][0]["artifact_paths"].append("outputs/data/m1_only.txt")
        bad_doc["formal_runs"][0]["evaluations"][0]["evaluation_ref"] = "does-not-exist"
        bad_doc["retained_artifacts"].append({"role": "data", "relative_path": "outputs/data/m1_only.txt"})
        (workspace / "outputs/result.json").write_text(canonical_json(bad_doc), encoding="utf-8")

        finalizer = TargetRunFinalizer(
            lifecycle=lifecycle, memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        )
        rejected = finalizer.finalize(handle=handle, evidence=evidence)
        assert rejected.status == "revision_required"
        m1 = memory.query(rejected.manifest_ref)
        assert m1 is not None
        m1_version_ref = next(
            e.binding.version_ref for e in m1.entries if e.declared_relative_path == "outputs/data/m1_only.txt"
        )

        # Repair with M2 excluding m1_only.txt and valid evaluation_ref -> M2 Commit accepted on same Target T.
        (workspace / "outputs/data/m1_only.txt").unlink()
        (workspace / "outputs/data").rmdir()
        (workspace / "outputs/result.json").write_text(canonical_json(good_doc), encoding="utf-8")
        evidence2 = replace(
            evidence,
            operation_ref="repaired-root-turn",
            operation_generation=2,
            evidence_ref="repaired-root-evidence",
            evidence_sequence=11,
            observed_at=2.0,
        )
        finalizer2 = TargetRunFinalizer(
            lifecycle=lifecycle, memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence2),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        )
        completed = finalizer2.finalize(handle=handle, evidence=evidence2)
        assert completed.status == "completed"
        m2 = memory.query(completed.manifest_ref)
        m2_log_version_ref = next(
            e.binding.version_ref for e in m2.entries if e.declared_relative_path == "logs/train.log"
        )

        quest_ref = runtime.owners.research_graph.query_target_graph(authority.stage_request_ref).quest_ref
        with pytest.raises(OwnerConflict, match="asset_quest_scope_invalid"):
            runtime.owners.research_graph.verify_asset_quest_scope(m1_version_ref, quest_ref=quest_ref)
        verified = runtime.owners.research_graph.verify_asset_quest_scope(m2_log_version_ref, quest_ref=quest_ref)
        assert verified.version_ref == m2_log_version_ref
    finally:
        runtime.close()
