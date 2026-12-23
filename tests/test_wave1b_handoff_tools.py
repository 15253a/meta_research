"""Regression tests for Wave 1B (D1, D8b, D2, D3/D5, D9, T1/RG1, T2, RG2/WS1)."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import text

from meta_research.baseline_identity import (
    resolve_baseline_method_identity,
)
from meta_research.bundle_target_contract import (
    formal_target_candidate_from_dict,
    formal_target_candidate_to_dict,
    normalized_completion_contract_from_dict,
)
from meta_research.context_presentation import (
    CONTEXT_VIEW_MAX_BYTES,
    stage_context_view,
)
from meta_research.external_mcp import (
    ExternalMcpOperationSnapshot,
    compose_external_mcp_prompt,
    split_external_mcp_prompt,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_content import discover_questions
from meta_research.stage_context_access import stage_context_operations


# ---------------------------------------------------------------------------
# D1: Reasoning audit-closure compression without mutating context_pack_hash
# ---------------------------------------------------------------------------


def test_d1_reasoning_view_compresses_closures_within_budget_preserving_hash():
    huge_receipt = {
        "receipt_ref": "rcpt:1",
        "payload_hash": "a" * 64,
        "issuer": "research_graph",
        "kind": "target_commit",
        "signature_chain": "sig-" * 2000,
    }
    targets = [
        {
            "target_commit_ref": f"tc:{i}",
            "receipt": dict(huge_receipt),
            "target_spec": {"execution_contract": {"blob": "x" * 6000}},
            "result": {"summary": f"Target {i} finding."},
        }
        for i in range(15)
    ]
    pack = {
        "schema_ref": "meta-research/reasoning-context-pack/v1",
        "cycle_ref": "cycle:1",
        "plan_evidence_input": {"kind": "accepted", "summary": "plan science"},
        "upstream_stage_closure": [
            {
                "stage": "bundle",
                "commit_ref": "commit:bundle-1",
                "receipt": dict(huge_receipt),
                "closure": {
                    "notes": "Bundle handoff note: RSP/EDA verified.",
                    "audit_blob": "b" * 10000,
                },
            }
        ],
        "accepted_target_commit_closures": targets,
        "current_target_evidence_closure": [
            {"evidence_ref": f"ev:{i}", "receipt": dict(huge_receipt), "blob": "z" * 4000}
            for i in range(15)
        ],
    }
    before_hash = canonical_hash(pack)
    before_snapshot = deepcopy(pack)

    view = stage_context_view(
        "reasoning", pack, context_pack_ref="ctx:reasoning", context_pack_hash=before_hash
    )

    assert canonical_hash(pack) == before_hash
    assert pack == before_snapshot
    assert "source_context_pack_hash" not in view
    optional_payload = {
        **view,
        "sections": {
            k: v
            for k, v in view["sections"].items()
            if k not in {"plan_evidence_input", "prior_accepted_bindings", "typed_skip_basis_refs_by_stage", "cycle_position"}
        },
    }
    assert len(canonical_json(optional_payload).encode("utf-8")) <= CONTEXT_VIEW_MAX_BYTES
    assert view["section_delivery"]["accepted_target_commit_closures"] in {"preview", "omitted"}
    assert view["section_delivery"]["upstream_stage_closure"] in {"preview", "omitted"}
    assert view["section_delivery"]["current_target_evidence_closure"] in {"preview", "omitted"}
    assert view["section_delivery"]["plan_evidence_input"] == "complete"
    assert "current_handoff_notes" in view


# ---------------------------------------------------------------------------
# D8b: Omit empty MCP block on initial turn
# ---------------------------------------------------------------------------


def test_d8b_empty_external_mcp_omitted_on_initial_turn():
    snapshot = ExternalMcpOperationSnapshot(
        operation_key="a" * 64,
        root_kind="idea",
        configuration_revision="b" * 64,
        task_prompt="Original work",
        services=(),
        snapshot_hash="c" * 64,
        recovery_guidance="recovery",
    )
    composed = compose_external_mcp_prompt("Original work", snapshot, resume=False)
    assert composed == "Original work"
    rendered, remainder = split_external_mcp_prompt(composed)
    assert rendered == ""
    assert remainder == "Original work"


# ---------------------------------------------------------------------------
# D3 / D5: Optional Bundle implementation_revision_ref & relaxed draft baseline
# ---------------------------------------------------------------------------


def test_d3_bundle_candidate_allows_omitted_or_null_implementation_revision_ref():
    import test_bundle_skill_adapter as bundle_fixtures

    plan = bundle_fixtures._plan_document()
    target_plan = bundle_fixtures._target_plan(plan, "a" * 64)
    completion = normalized_completion_contract_from_dict(
        target_plan["completion_contract"], plan_document=plan
    )
    raw = deepcopy(target_plan["initial_strategy_update"]["candidates"][0])
    raw["candidate"].pop("implementation_revision_ref")
    parsed_omitted = formal_target_candidate_from_dict(raw, completion_contract=completion)
    assert parsed_omitted.candidate.implementation_revision_ref is None

    raw_null = deepcopy(target_plan["initial_strategy_update"]["candidates"][0])
    raw_null["candidate"]["implementation_revision_ref"] = None
    parsed_null = formal_target_candidate_from_dict(raw_null, completion_contract=completion)
    assert parsed_null.candidate.implementation_revision_ref is None

    roundtripped = formal_target_candidate_to_dict(parsed_null, completion_contract=completion)
    assert roundtripped["candidate"]["implementation_revision_ref"] is None


def test_d5_bundle_draft_baseline_relaxed_and_strict_errors_report_exact_key_path(tmp_path):
    from test_public_bundle_stage import _bundle_runtime, _confirm_direct_quest

    runtime = _bundle_runtime(tmp_path / "d5-baseline")
    try:
        quest = _confirm_direct_quest(runtime)
        quest_ref = str(quest["quest_ref"])
        base_forward = {
            "method_key": "biosignals/neurokit-event",
            "method_version": "1",
            "method_contract": {"inputs": "100hz csv", "outputs": "4-event means"},
        }
        with runtime._database.write() as connection:
            ref1, created1 = resolve_baseline_method_identity(
                connection,
                forward={**base_forward, "draft_extra_hint": "sandbox hint"},
                quest_ref=quest_ref,
                accepted_at=1.0,
                draft=True,
            )
            assert created1 is True

            # Bundle draft with differing method_contract prose reuses registered baseline
            # without mutating immutable stored contract (Target registers actual method later).
            ref2, created2 = resolve_baseline_method_identity(
                connection,
                forward={
                    "method_key": "biosignals/neurokit-event",
                    "method_version": "1",
                    "method_contract": {"inputs": "100hz csv", "outputs": "revised draft text"},
                    "extra_draft_field": True,
                },
                quest_ref=quest_ref,
                accepted_at=2.0,
                draft=True,
            )
            assert ref2 == ref1
            assert created2 is False

            # Strict mode (Target finalization) STILL rejects extra keys and content conflict,
            # AND reports exact failing key path in error.details!
            with pytest.raises(OwnerConflict) as env_err:
                resolve_baseline_method_identity(
                    connection,
                    forward={**base_forward, "unexpected_param": 123},
                    quest_ref=quest_ref,
                    accepted_at=3.0,
                    draft=False,
                )
            assert env_err.value.code == "baseline_method_envelope_invalid"
            assert env_err.value.details is not None
            assert "unexpected_param" in str(env_err.value.details.get("path", ""))

            with pytest.raises(OwnerConflict) as conflict_err:
                resolve_baseline_method_identity(
                    connection,
                    forward={
                        **base_forward,
                        "method_contract": {"inputs": "different", "outputs": "different"},
                    },
                    quest_ref=quest_ref,
                    accepted_at=4.0,
                    draft=False,
                )
            assert conflict_err.value.code == "baseline_method_version_content_conflict"
            assert conflict_err.value.details is not None
            assert "method_contract" in str(conflict_err.value.details.get("path", ""))
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# T2: Safe default offset/limit on stage_context.read & research_notes.read
# ---------------------------------------------------------------------------


def test_t2_reasoning_evidence_bounded_and_readers_have_safe_defaults(tmp_path):
    from meta_research.semantic_mcp import SemanticMcpGateway

    pack = {
        "question_literature_input": {"kind": "none", "records": [{"title": "p" * 1000} for _ in range(20)]},
        "plan_evidence_input": {"kind": "accepted", "notes": "n" * 20000},
    }
    request = SimpleNamespace(
        request_ref="req:r1",
        cycle_ref="cycle:1",
        context_pack_ref="ctx:r1",
        context_pack_hash=canonical_hash(pack),
        context_pack=pack,
        accepted_question=SimpleNamespace(quest_ref="quest:1", question_ref="q:1", content_ref="c:1", content_hash="h:1"),
    )
    run = SimpleNamespace(
        run_ref="run:1", attempt_ref="att:1", root_session_ref="sess:1",
        fence_ref="fence:1", runtime_binding_hash="b" * 64,
    )
    ae = SimpleNamespace(
        query_reasoning_stage_request=Mock(return_value=request),
    )
    ar = SimpleNamespace(
        verify_root_agent_runtime_scope=Mock(),
        query_managed_run=Mock(return_value={
            "run_kind": "reasoning_stage",
            "cycle_ref": "cycle:1",
            "attempt_ref": "att:1",
            "root_session_ref": "sess:1",
            "fence_ref": "fence:1",
        }),
        query_reasoning_stage_run=Mock(return_value=run),
    )
    rg = SimpleNamespace()
    rm = SimpleNamespace(
        query_question_research_notes=Mock(return_value={
            "offset": 0, "limit": 12, "next_offset": None, "versions": [],
        }),
    )
    gateway = SemanticMcpGateway(
        stage_context_operations(advancement_engine=ae, agent_runtime=ar, research_graph=rg, research_memory=rm)
    )

    conn_r, _ = gateway.issue_channel(
        run_ref="run:1", attempt_ref="att:1", root_session_ref="sess:1", fence_ref="fence:1",
        capability_binding_hash="b" * 64, operation_ids=gateway.operation_ids,
        root_kind="reasoning", phase="primary",
    )

    # 1. stage_context.read omitting path/offset/limit works with safe defaults, while context_pack_ref remains required.
    _, sc_resp = gateway.dispatch(
        conn_r.token,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "research_memory.stage_context.read",
            "arguments": {"context_pack_ref": "ctx:r1", "source": "context_pack"},
        }},
    )
    assert sc_resp["result"]["isError"] is False, sc_resp
    assert sc_resp["result"]["structuredContent"]["offset"] == 0
    assert sc_resp["result"]["structuredContent"]["total_bytes"] > 0
    assert isinstance(sc_resp["result"]["structuredContent"]["complete"], bool)

    # Omitting context_pack_ref works on the bound stage channel; wrong context_pack_ref STILL fails closed.
    _, sc_omitted = gateway.dispatch(
        conn_r.token,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "research_memory.stage_context.read",
            "arguments": {"source": "context_pack"},
        }},
    )
    assert sc_omitted["result"]["isError"] is False
    _, sc_bad = gateway.dispatch(
        conn_r.token,
        {"jsonrpc": "2.0", "id": 31, "method": "tools/call", "params": {
            "name": "research_memory.stage_context.read",
            "arguments": {"source": "context_pack", "context_pack_ref": "ctx:wrong"},
        }},
    )
    assert sc_bad["result"]["isError"] is True

    # 2. research_notes.read omitting path/offset/limit works with safe defaults and requires context_pack_ref on stage.
    _, rn_resp = gateway.dispatch(
        conn_r.token,
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "research_memory.research_notes.read",
            "arguments": {"context_pack_ref": "ctx:r1", "source": "research_notes"},
        }},
    )
    assert rn_resp["result"]["isError"] is False, rn_resp
    assert rn_resp["result"]["structuredContent"]["offset"] == 0
    rm.query_question_research_notes.assert_called_once_with(
        quest_ref="quest:1", question_ref="q:1", offset=0
    )


# ---------------------------------------------------------------------------
# Review Fixes: Blockers #1-#3, Medium #4, Minors #5-#7
# ---------------------------------------------------------------------------


def test_d8b_deepfetch_reconciles_empty_external_mcp_and_rejects_missing_nonempty(tmp_path):
    """Blocker #1: DeepFetch durable reconciliation succeeds when 0 external MCP services exist,
    and still fails closed when >=1 external MCP services are configured but header is missing."""
    from dataclasses import replace

    from meta_research.deepfetch import (
        CodexDeepFetchAdapter,
        DEEPFETCH_PROVIDER_STREAM_MAX_BYTES,
        DeepFetchUnavailable,
        _deepfetch_output_schema,
    )
    from meta_research.external_mcp import ExternalMcpRuntime, compose_external_mcp_prompt, parse_services
    from meta_research.provider_supervisor import (
        SUPERVISOR_EXIT_SCHEMA,
        SUPERVISOR_REQUEST_SCHEMA,
        supervisor_host_identity,
        write_exit_receipt,
    )
    from meta_research.root_capabilities import root_capability_profile
    import test_external_mcp as ext_mcp_fixtures
    import test_part3_stability_workers_guidance_supervisor as df_fixtures
    PROVIDER_RESULT_MAX_BYTES = df_fixtures.PROVIDER_RESULT_MAX_BYTES
    ensure_transport_key = df_fixtures.ensure_transport_key
    write_transport_envelope = df_fixtures.write_transport_envelope

    def _run_reconcile(case_dir: Path, *, with_service: bool, include_header: bool):
        workspace = case_dir / "df-ws"
        acquisition = df_fixtures.RecordingAcquisitionClient(case_dir / "acq")
        ext_runtime = ExternalMcpRuntime(case_dir / "ext-mcp")
        ext_runtime.configure_endpoint("http://127.0.0.1:9999")
        if with_service:
            svc = ext_mcp_fixtures.service(case_dir / "ext-svc")
            ext_runtime.save_config(
                services=parse_services([svc]),
                expected_revision=ext_runtime.read_config().revision,
            )
        adapter = df_fixtures._bind_acquisition(
            CodexDeepFetchAdapter(
                workspace,
                model_ref="gpt-test",
                process_runner=df_fixtures.SequencedPrototypeRunner([df_fixtures.PROTOTYPE_EMPTY_FINAL]),
            ),
            acquisition,
        )
        adapter.bind_external_mcp(ext_runtime)
        job_ref = "deepfetch-run:ext-mcp-reconcile"
        req = replace(
            df_fixtures._base_deepfetch_request(),
            job_ref=job_ref,
            runtime_binding=adapter.runtime_binding(),
            native_session_ref="native-df-ext-1",
            reconcile_only=True,
        )
        binding_hash = canonical_hash(adapter.runtime_binding().as_dict())
        provider_job_ref = f"{job_ref}:v4-turn:0"
        identity_leaf = canonical_hash({"job_ref": provider_job_ref})
        op_root = workspace / "provider-operations" / f"{binding_hash}-{identity_leaf}"
        seg0 = op_root / "deepfetch-initial"
        seg0.mkdir(parents=True)
        _kp, key = ensure_transport_key(workspace)

        run_root = adapter._protocol_run_root(adapter._provider_execution_key(job_ref), binding_hash)
        public_root = run_root / "public"
        public_root.mkdir(parents=True, exist_ok=True)
        base_prompt = f"public_output_root={public_root}\ngoal=test\n"
        snapshot = ext_runtime.operation_snapshot(
            operation_identity=f"{provider_job_ref}:initial",
            root_kind="deepfetch",
            task_prompt=base_prompt,
        )
        prompt_text = (
            compose_external_mcp_prompt(base_prompt, snapshot)
            if include_header
            else base_prompt
        )
        schema_text = canonical_json(_deepfetch_output_schema())
        profile = root_capability_profile("deepfetch")
        inv = {
            "schema_ref": "meta-research/deepfetch-provider-operation/v3",
            "job_ref": provider_job_ref,
            "segment_name": "initial",
            "request_ref": req.request_ref,
            "correlation_ref": req.correlation_ref,
            "draft_hash": req.draft_hash,
            "scope_hash": req.scope_hash,
            "runtime_binding_hash": binding_hash,
            "native_session_ref": None,
            "prompt_hash": canonical_hash(prompt_text),
            "output_schema_hash": canonical_hash(_deepfetch_output_schema()),
            "model_ref": req.runtime_binding.model_ref,
            "root_capability_profile": profile.as_dict(),
            "root_capability_profile_hash": profile.digest,
            "external_mcp": snapshot.binding(),
        }
        (seg0 / "prompt.txt").write_text(prompt_text, encoding="utf-8")
        (seg0 / "output-schema.json").write_text(schema_text, encoding="utf-8")
        (seg0 / "last-message.json").write_text(json.dumps(df_fixtures.PROTOTYPE_EMPTY_FINAL), encoding="utf-8")
        (seg0 / "stdout.jsonl").write_text(
            "\n".join([
                json.dumps({"type": "thread.started", "thread_id": "native-df-ext-1"}),
                json.dumps({"type": "turn.completed"}),
            ]) + "\n",
            encoding="utf-8",
        )
        write_transport_envelope(seg0 / "invocation.json", inv, key)
        argv = adapter._durable_argv(
            job_ref=provider_job_ref,
            runtime_binding_hash=binding_hash,
            schema_path=seg0 / "output-schema.json",
            result_path=seg0 / "last-message.json",
            native_session_ref=None,
        )
        write_transport_envelope(
            seg0 / "supervisor-request.json",
            {
                "schema_ref": SUPERVISOR_REQUEST_SCHEMA,
                "invocation_hash": canonical_hash(inv),
                "argv": argv,
                "prompt_path": str(seg0 / "prompt.txt"),
                "schema_path": str(seg0 / "output-schema.json"),
                "stdout_path": str(seg0 / "stdout.jsonl"),
                "result_path": str(seg0 / "last-message.json"),
                "lock_path": str(seg0 / "supervisor.lock"),
                "ready_path": str(seg0 / "supervisor-ready.json"),
                "started_path": str(seg0 / "provider-started.json"),
                "receipt_path": str(seg0 / "supervisor-exit.json"),
                "stop_path": str(seg0 / "supervisor-stop.json"),
                "timeout_seconds": None,
                "stream_max_bytes": DEEPFETCH_PROVIDER_STREAM_MAX_BYTES,
                "result_max_bytes": PROVIDER_RESULT_MAX_BYTES,
            },
            key,
        )
        write_exit_receipt(
            seg0 / "supervisor-exit.json",
            key=key,
            invocation_hash=canonical_hash(inv),
            prompt_path=seg0 / "prompt.txt",
            schema_path=seg0 / "output-schema.json",
            stdout_path=seg0 / "stdout.jsonl",
            result_path=seg0 / "last-message.json",
            stderr_path=None,
            returncode=0,
            input_bytes=(seg0 / "prompt.txt").stat().st_size,
            process_tree={
                "schema_ref": "meta-research/provider-process-tree/v1",
                "state": "closed",
                "mechanism": "linux-subreaper-echild",
                **supervisor_host_identity(),
            },
            termination_reason="completed",
            schema_ref=SUPERVISOR_EXIT_SCHEMA,
        )
        return adapter._read_existing_turn(
            req,
            public_root=public_root,
            provider_job_ref=provider_job_ref,
            runtime_binding_hash=binding_hash,
            expected_native_session_ref=None,
            enforce_native_session_ref=False,
            resident_phase="turn-0",
        )

    # 1. 0 external MCP services configured -> compose omitted empty header -> reconciliation succeeds cleanly!
    result_doc, observed_native, _, _, _ = _run_reconcile(
        tmp_path / "empty-ext", with_service=False, include_header=True
    )
    assert observed_native == "native-df-ext-1"
    assert result_doc["completion"] == "honest_empty"

    # 2. >=1 external MCP services configured -> missing header STILL fails closed with external_mcp_prompt_missing!
    with pytest.raises(DeepFetchUnavailable) as exc_info:
        _run_reconcile(tmp_path / "missing-header", with_service=True, include_header=False)
    assert isinstance(exc_info.value.__cause__, ValueError)
    assert str(exc_info.value.__cause__) == "external_mcp_prompt_missing"


def test_ws1_discover_work_materials_reader_preserves_all_ordinals_with_workspace_scoped_materials(tmp_path):
    """Blocker #3: discover_work_materials orders by (created_at, ordinal, reference_ref) and
    returns all 10 same-timestamp files + workspace-scoped material
    with zero skipped ordinals and zero duplicates."""
    from contextlib import contextmanager
    from sqlalchemy import create_engine

    from meta_research.work_materials import WorkMaterialsMixin

    engine = create_engine("sqlite:///:memory:")
    # Deliberately reverse-lexicographical reference_refs for ordinals 0..9 to prove ordinal order wins.
    ordered_refs = [f"ref_{chr(ord('z') - i)}_ord{i}" for i in range(10)]
    ws_scoped_ref = "ref_00_workspace_scoped"
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rg_quests (quest_ref TEXT, initialization_id TEXT)"))
        conn.execute(text("INSERT INTO rg_quests VALUES ('quest:1', 'init:1')"))
        conn.execute(text("CREATE TABLE rg_targets (target_ref TEXT, target_key TEXT, spec_json TEXT)"))
        conn.execute(text("CREATE TABLE ar_deepfetch_runs (run_ref TEXT, request_ref TEXT)"))
        conn.execute(text("CREATE TABLE hc_deepfetch_requests (request_ref TEXT, initialization_id TEXT)"))
        conn.execute(
            text(
                "CREATE TABLE hc_work_material_submissions ("
                "submission_ref TEXT, state TEXT, anchor_kind TEXT, anchor_ref TEXT, "
                "receiver_json TEXT, command_json TEXT, created_at REAL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE hc_work_material_references ("
                "reference_ref TEXT, submission_ref TEXT, ordinal INTEGER, selection_json TEXT, visible_to_agents INTEGER DEFAULT 1)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE hc_work_material_roots ("
                "submission_ref TEXT, workspace_ref TEXT)"
            )
        )
        # Earlier workspace-scoped material (not quest-receiver anchored, so shifts discover offset).
        conn.execute(
            text(
                "INSERT INTO hc_work_material_submissions VALUES "
                "('sub:ws', 'ready', 'manual', 'ws:stage', '{}', :cmd, 5.0)"
            ),
            {"cmd": canonical_json({"description": "Workspace-only scratch"})},
        )
        conn.execute(
            text("INSERT INTO hc_work_material_roots VALUES ('sub:ws', 'ws:stage')")
        )
        conn.execute(
            text("INSERT INTO hc_work_material_references VALUES (:ref, 'sub:ws', 0, :sel, 1)"),
            {"ref": ws_scoped_ref, "sel": canonical_json({"absolute_path": "/data/ws.csv", "kind": "file"})},
        )
        # Single submission with 10 files sharing identical created_at=10.0 and ordinals 0..9.
        conn.execute(
            text(
                "INSERT INTO hc_work_material_submissions VALUES "
                "('sub:batch10', 'ready', 'manual', 'quest:1', :recv, :cmd, 10.0)"
            ),
            {
                "recv": canonical_json({"quest_ref": "quest:1"}),
                "cmd": canonical_json({"description": "Ten mounted files"}),
            },
        )
        for ordinal, ref in enumerate(ordered_refs):
            conn.execute(
                text("INSERT INTO hc_work_material_references VALUES (:ref, 'sub:batch10', :ord, :sel, 1)"),
                {
                    "ref": ref,
                    "ord": ordinal,
                    "sel": canonical_json({"absolute_path": f"/data/batch_{ordinal}.csv", "kind": "file"}),
                },
            )

    class _DB:
        @contextmanager
        def read(self):
            with engine.connect() as c:
                yield c

    db = _DB()

    class _Owner(WorkMaterialsMixin):
        def __init__(self):
            self._database = db

        def _material_visible_workspaces(self, context):
            return {"ws:stage"}

        def _quest_directory_references(self, context):
            return set(ordered_refs)

        def _material_scope(self, context):
            return {}

        def query_work_material(self, reference_ref):
            return {"reference_ref": reference_ref}

    owner = _Owner()
    discovered = owner.discover_work_materials(
        context=SimpleNamespace(phase="primary"),
        offset=0,
        limit=50,
    )
    returned_refs = [item["reference_ref"] for item in discovered["references"]]
    assert len(returned_refs) == len(set(returned_refs)) == 11
    assert returned_refs[0] == ws_scoped_ref
    assert returned_refs[1:] == ordered_refs
    engine.dispose()


def test_d5_rolling_batch_baseline_rejection_uses_batch_local_index_and_surfaces_path(tmp_path):
    """Medium #4: Rolling batch rejection reports batch-local $.candidates[0] (not global ordinal)
    and surfaces contract_failure_detail_path in repair_hint."""
    from meta_research.owners.research_graph import _insert_target_with_measurement_authority
    from meta_research.sealed_provider_operations import _provider_terminal_contract_checkpoint
    from meta_research.owners.agent_runtime import _validated_stage_provider_hard_ceiling

    # 1. Batch-local index is used when candidate_index=0 even if target.ordinal=3.
    import test_bundle_skill_adapter as bundle_fixtures

    plan = bundle_fixtures._plan_document()
    target_plan = bundle_fixtures._target_plan(plan, "a" * 64)
    completion = normalized_completion_contract_from_dict(
        target_plan["completion_contract"], plan_document=plan
    )
    raw_cand = deepcopy(target_plan["initial_strategy_update"]["candidates"][0])
    raw_cand["reference_baseline_refs"] = ["baseline_missing_nonexistent_ref"]
    formal_candidate = formal_target_candidate_from_dict(raw_cand, completion_contract=completion)
    target_spec = formal_target_candidate_to_dict(formal_candidate, completion_contract=completion)
    target = SimpleNamespace(
        target_ref="target:3",
        graph_ref="graph:1",
        target_key=formal_candidate.candidate.local_label,
        ordinal=3,
        spec=target_spec,
        spec_hash=canonical_hash(target_spec),
        dependency_refs=(),
        receipt=SimpleNamespace(receipt_ref="rec:1", payload_hash="a" * 64),
    )
    from sqlalchemy import create_engine
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE rm_asset_versions (version_ref TEXT)"))
        conn.execute(text(
            "CREATE TABLE rg_targets (target_ref TEXT, graph_ref TEXT, target_key TEXT, ordinal INT, "
            "spec_json TEXT, spec_hash TEXT, dependency_refs_json TEXT, dependency_refs_hash TEXT, "
            "receipt_ref TEXT, receipt_hash TEXT, accepted_at REAL, append_ref TEXT)"
        ))
        conn.execute(text(
            "CREATE TABLE rg_target_spec_acceptances (acceptance_ref TEXT, target_ref TEXT, graph_ref TEXT, "
            "spec_content_hash_ref TEXT, target_acceptance_receipt_ref TEXT, target_acceptance_receipt_hash TEXT, "
            "receipt_ref TEXT, receipt_hash TEXT, accepted_at REAL)"
        ))
        conn.execute(text(
            "CREATE TABLE rg_experiment_baselines (baseline_ref TEXT, quest_ref TEXT, "
            "forward_contract_json TEXT, forward_contract_hash TEXT, accepted_at REAL)"
        ))
        with pytest.raises(OwnerConflict) as exc_info:
            _insert_target_with_measurement_authority(
                conn,
                target=target,
                append_ref="append:1",
                quest_ref="quest:1",
                target_plan_hash="b" * 64,
                graph_generation=1,
                graph_acceptance_receipt=SimpleNamespace(receipt_ref="gr:1", payload_hash="c" * 64),
                rolling_append_source=None,
                stage_request_ref="req:1",
                plan_binding=SimpleNamespace(),
                completion_contract=SimpleNamespace(),
                formal_candidate=formal_candidate,
                accepted_at=1.0,
                candidate_index=0,
            )
    assert exc_info.value.code == "baseline_reference_not_found"
    assert exc_info.value.details is not None
    assert exc_info.value.details["path"] == "$.candidates[0].reference_baseline_refs[0]"
    engine.dispose()

    # 2. Terminal contract failure checkpoint accepts and validates optional contract_failure_detail_path.
    detail_path = "$.candidates[0].reference_baseline_refs[0]"
    marker = {
        "termination_reason": "completed",
        "invocation_hash": "1" * 64,
        "prompt_hash": "2" * 64,
        "output_schema_hash": "3" * 64,
        "stdout_hash": "4" * 64,
        "result_file_hash": "5" * 64,
        "supervisor_receipt_hash": "6" * 64,
    }
    checkpoint = _provider_terminal_contract_checkpoint(
        marker,
        "bundle_review_result_contract_invalid",
        "baseline_method_identity_required",
        detail_path=detail_path,
    )
    assert checkpoint["contract_failure_detail_path"] == detail_path
    validated = _validated_stage_provider_hard_ceiling(
        unit_kind="bundle_review",
        failure_code="bundle_review_result_contract_invalid",
        provider_exit=checkpoint,
    )
    assert validated["contract_failure_detail_path"] == detail_path


def test_d3_omitted_implementation_revision_ref_flows_through_graph_finalizer_and_commit(tmp_path):
    """Minor #5: End-to-end integration test with Bundle implementation_revision_ref=None
    flowing through accept_target_graph -> TargetRunFinalizer -> accept_target_commit_from_root_completion."""
    import test_target_root_finalizer as finalizer_fixtures

    class _NullImplBundleSkill(finalizer_fixtures._CurrentBindingBundleSkill):
        def _target_plan(self, request):
            document = super()._target_plan(request)
            for item in document["initial_strategy_update"]["candidates"]:
                item["candidate"]["implementation_revision_ref"] = None
            return document

    runtime = finalizer_fixtures._current_bundle_runtime(
        tmp_path / "d3-e2e-null-impl",
        bundle_skill=_NullImplBundleSkill(),
    )
    try:
        runtime, lifecycle, memory, authority, handle, workspace, evidence = (
            finalizer_fixtures._root_finalizer_fixture(tmp_path / "unused", runtime=runtime)
        )
        # Confirm Bundle candidate was accepted into RG with implementation_revision_ref=None.
        with runtime._database.read() as conn:
            spec_json = conn.execute(
                text("SELECT spec_json FROM rg_targets WHERE target_ref = :ref"),
                {"ref": handle.target_ref},
            ).scalar_one()
        assert json.loads(spec_json)["candidate"]["implementation_revision_ref"] is None

        finalizer = finalizer_fixtures.TargetRunFinalizer(
            lifecycle=lifecycle,
            memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=finalizer_fixtures._EvidenceReader(evidence),
            measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph,
        )
        completed = finalizer.finalize(handle=handle, evidence=evidence)
        assert completed.status == "completed"
        assert completed.target_commit_ref is not None
        manifest = memory.query(completed.manifest_ref)
        assert manifest is not None
        assert manifest.implementation_revision_ref.startswith("target_impl_")
        commits = runtime.owners.research_graph.query_target_commits(authority.graph_ref)
        assert any(c.commit_ref == completed.target_commit_ref for c in commits)
    finally:
        runtime.close()


def test_rg2_batch_query_avoids_n_plus_one_outcome_scans(tmp_path):
    """Minor #7: query_active_question_page and discover_questions execute at most 1
    rg_reasoning_outcome_decisions scan regardless of question count."""
    from sqlalchemy import event
    from test_public_manual_question_lifecycle import _confirm_waived_manual_question
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "rg2-batch-sql")
    try:
        root_q = _quest(runtime, "root-batch")
        human = runtime.owners.human_collaboration
        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        for i in range(4):
            _confirm_waived_manual_question(
                human, quest_ref=root_q.quest_ref, parent_question_ref=root_q.question_ref, key_prefix=f"c-{i}"
            )
            for _ in range(8):
                if not human.reconcile_once():
                    break

        outcome_queries: list[str] = []

        def _capture(conn, cursor, statement, parameters, context, executemany):
            if "rg_reasoning_outcome_decisions" in statement:
                outcome_queries.append(statement)

        event.listen(runtime._database._engine, "before_cursor_execute", _capture)
        try:
            active = graph.query_active_question_page(quest_ref=root_q.quest_ref, offset=0, limit=12)
            assert len(active["questions"]) == 5
            assert len(outcome_queries) == 1

            outcome_queries.clear()
            page = discover_questions(graph, memory, quest_ref=root_q.quest_ref, limit=12)
            assert len(page["items"]) == 5
            assert len(outcome_queries) == 1
        finally:
            event.remove(runtime._database._engine, "before_cursor_execute", _capture)
    finally:
        runtime.close()
