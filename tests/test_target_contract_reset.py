from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.target_run_finalizer import _decode_result_document_bytes


def document(**metrics):
    return {
        "notes": "Test result document.",
        "runs": [{
            "run_key": "primary",
            "status": "executed",
            "evaluations": [{"status": "executed", "metrics": metrics}],
        }],
    }


def test_valid_json_format_is_not_a_research_revision():
    value = document(effect=0.0)
    original = (json.dumps(value, indent=2) + "\n").encode()
    result = _decode_result_document_bytes(original)
    assert result.as_dict() == value
    assert result.content_hash == canonical_hash(value)
    assert original != canonical_json(result.as_dict()).encode()


def test_unmeasured_and_domain_decision_are_preserved():
    value = document(effect=None, admission="no_go", measured=False, count=0)
    result = _decode_result_document_bytes(canonical_json(value).encode())
    assert result.as_dict() == value
    stored_metrics = result.as_dict()["runs"][0]["evaluations"][0]["metrics"]
    assert stored_metrics["effect"] is None
    assert stored_metrics["count"] == 0


def test_full_domain_payload_is_preserved():
    value = document(effect=None)
    value["runs"][0]["variant"] = {
        "measurement_status": {"effect": "not_opened"},
        "evidence": ["analysis/admission.json"],
    }
    assert _decode_result_document_bytes(json.dumps(value).encode()).as_dict() == value


@pytest.mark.parametrize("content", [
    b'{"notes":"dup","runs":[{"run_key":"r","status":"executed","evaluations":[{"status":"executed","metrics":{"x":0,"x":1}}]}]}',
    b'{"notes":"nan","runs":[{"run_key":"r","status":"executed","evaluations":[{"status":"executed","metrics":{"x":NaN}}]}]}',
    b'{"notes":"inf","runs":[{"run_key":"r","status":"executed","evaluations":[{"status":"executed","metrics":{"x":1e999}}]}]}',
])
def test_ambiguous_or_unbounded_results_remain_invalid(content):
    with pytest.raises(OwnerConflict):
        _decode_result_document_bytes(content)


def test_json_integer_above_signed_64_bit_retains_type_and_value():
    content = b'{"notes":"u64","runs":[{"run_key":"r","status":"executed","evaluations":[{"status":"executed","metrics":{"x":9223372036854775808}}]}]}'
    value = _decode_result_document_bytes(content).as_dict()["runs"][0]["evaluations"][0]["metrics"]["x"]
    assert type(value) is int and value == 9223372036854775808


def test_initial_result_schema_remains_a_reference_for_new_scientific_results():
    from meta_research.owners.research_graph import _validate_target_result_schema
    schema = {"type": "object", "additionalProperties": False, "properties": {
        "metrics": {"type": "object", "additionalProperties": False, "properties": {
            "effect": {"type": ["number", "null"]},
            "admission": {"enum": ["go", "no_go"]},
        }, "required": ["effect", "admission"]},
    }, "required": ["metrics"]}
    _validate_target_result_schema(schema=schema, result_content=document(effect=None, admission="no_go"))
    for changed in [document(effect=None, admission="invented"), document(admission="go"),
                    document(effect=False, admission="no_go")]:
        _validate_target_result_schema(schema=schema, result_content=changed)


def test_prompt_contains_complete_frozen_contract_and_scope_checks(tmp_path, monkeypatch, capsys):
    from pathlib import Path
    from types import SimpleNamespace
    from test_public_guidance_delivery import _developer
    from test_root_capability_floor import _invoke_root_without_tool_activity
    from test_target_run_owner import _records
    from test_target_root_runtime import SOURCE_SPEC_HASH, _measurement_authority
    from meta_research.target_execution_contract import target_execution_context
    from meta_research.target_run_runtime import TargetRunRuntime
    candidate, plan, handle, _, request = _records()
    launch = SimpleNamespace(graph_ref="graph-a", stage_request_ref="stage-request:target", request=request)
    authority = _measurement_authority(handle.target_ref, launch)
    contract = target_execution_context(authority=authority, target_ref=handle.target_ref,
        graph_ref=launch.graph_ref, target_spec_hash=SOURCE_SPEC_HASH)
    prompt = TargetRunRuntime._root_prompt(execution_contract=contract, handle=handle,
        candidate=candidate, formal_plan=plan, launch=launch, frozen_input_manifest_path="/frozen/inputs.json",
        research_context={"cycle_ref": "cycle:target", "graph_ref": launch.graph_ref, "stage_request_ref": launch.stage_request_ref, "target_ref": handle.target_ref, "cycle_position": {"cycle_ref": "cycle:target", "round": 1,
            "cycle_focus": "Evaluate frozen protocol", "focus_source": {"request_ref": "fixture-start"}}})
    context = json.loads(prompt.split("Exact Owner context:\n", 1)[1])
    frozen = context["execution_contract"]["measurement_contract"]
    assert frozen["protocol_version"]["required_metrics"][0]["metric_key"] == "effect"
    assert frozen["protocol_version"]["preprocessing"] == {"normalization": "train_only"}
    argv = context["execution_contract"]["result_draft_check"]["argv"]
    assert argv[1:4] == ["-m", "meta_research.target_execution_contract", "--check-result"]
    assert json.loads(argv[-1]) == {
        "protocol_version_ref": "protocol-a", "required_metric_keys": ["effect"], "optional_metric_keys": [],
        "result_schema_ref": frozen["result_schema_ref"],
    }

    from meta_research.target_execution_contract import main
    monkeypatch.chdir(tmp_path)
    (tmp_path / "implementation").mkdir(exist_ok=True)
    draft = tmp_path / "outputs/result.json"
    draft.parent.mkdir()
    value = {
        "notes": "Evaluated metadata directory.",
        "baseline": {
            "key": "test/contract-reset",
            "version": "1",
            "description": "unit-test",
        },
        "runs": [{
            "run_key": "metadata",
            "status": "executed",
            "variant": {"variant": "primary"},
            "evaluations": [{"status": "executed", "metrics": {"extra": 0}}],
        }],
    }
    raw = json.dumps(value, indent=2).encode()
    draft.write_bytes(raw)
    assert main(argv[3:]) == 1
    mismatch = json.loads(capsys.readouterr().out)
    assert mismatch["status"] == "metric_key_mismatch"
    assert mismatch["protocol_version_ref"] == "protocol-a"
    assert mismatch["failing_evaluations"] == [{
        "run_key": "metadata",
        "attempt_key": "eval_0",
        "missing_metric_keys": ["effect"],
        "unexpected_metric_keys": ["extra"],
    }]
    assert mismatch["errors"]
    assert draft.read_bytes() == raw
    value["runs"][0]["evaluations"][0]["metrics"] = {"effect": None}
    draft.write_text(canonical_json(value), encoding="utf-8")
    assert main(argv[3:]) == 0
    fixed = json.loads(capsys.readouterr().out)
    assert fixed["status"] == "keys_match"
    assert fixed["errors"] == []
    assert json.loads(draft.read_bytes()) == value

    # Retired top-level schema_ref is rejected even alongside valid metrics.
    value["schema_ref"] = "invented-result-identity"
    draft.write_text(canonical_json(value), encoding="utf-8")
    assert main(argv[3:]) == 1
    retired = json.loads(capsys.readouterr().out)
    assert retired["status"] == "declaration_invalid"
    assert any(err["path"] == "schema_ref" for err in retired["errors"])
    value.pop("schema_ref")

    value["runs"][0]["evaluations"] = []
    draft.write_text(canonical_json(value), encoding="utf-8")
    assert main(argv[3:]) == 0
    run_only = json.loads(capsys.readouterr().out)
    assert run_only["status"] == "no_completed_assessment"
    assert run_only["errors"] == []

    outside = tmp_path / "outside.json"
    draft.rename(outside)
    draft.symlink_to(outside)
    assert main(argv[3:]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "draft_unreadable"
    assert json.loads(outside.read_bytes()) == value

    assert frozen["result_schema"] == {"type": "object"}
    assert frozen["checkpoint_policy"] == "optional"
    limits = context["execution_contract"]["artifact_limits"]
    assert limits["artifact_bytes"] is None
    assert limits["artifact_set_bytes"] is None
    assert limits["result_document_bytes"] == 256 * 1024
    assert "legacy_implementation_bundle" not in limits
    binding = context["completion_binding"]
    assert "notes" in binding["result_document_fields"]
    assert "evaluation_attempt_ref" in binding["runs_evaluation_fields"]
    for carried in ("graph_ref", "question_ref", "target_spec_hash", "protocol_version_ref", "schema_ref"):
        assert carried in binding["system_carried_fields"]
    source = Path(prompt.split("Skill source: ", 1)[1].splitlines()[0])
    skill = source.read_text(encoding="utf-8")
    _, argv = _invoke_root_without_tool_activity(tmp_path, root_kind="target")
    developer = _developer(argv)
    assert skill.strip() in developer
    assert "result.json" in developer and "null" in developer
    assert skill not in prompt
    assert context["execution_contract"]["target_spec_hash"] == SOURCE_SPEC_HASH
    assert context["target_spec_binding"]["content_hash_ref"] == request.target_spec_binding.content_hash_ref
    for target_ref, graph_ref, spec_hash in (
        ("another-target", launch.graph_ref, SOURCE_SPEC_HASH),
        (handle.target_ref, "another-graph", SOURCE_SPEC_HASH),
        (handle.target_ref, launch.graph_ref, request.target_spec_binding.content_hash_ref),
    ):
        with pytest.raises(OwnerConflict, match="authority_invalid"):
            target_execution_context(authority=authority, target_ref=target_ref,
                graph_ref=graph_ref, target_spec_hash=spec_hash)


def test_formatted_result_retains_original_asset_and_verifies_semantic_hash(tmp_path):
    import hashlib
    from test_target_root_finalizer import _root_finalizer_fixture, _EvidenceReader
    from meta_research.target_run_finalizer import TargetRunFinalizer
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        result_path = workspace / "outputs/result.json"
        value = json.loads(result_path.read_text())
        original = (json.dumps(value, indent=2, ensure_ascii=True) + "\n").encode()
        result_path.write_bytes(original)
        finalizer = TargetRunFinalizer(lifecycle=lifecycle, memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence), measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph)
        accepted = finalizer.finalize(handle=handle, evidence=evidence)
        assert accepted.status == "completed"
        manifest = memory.query(accepted.manifest_ref)
        entry = next(item for item in manifest.entries if item.role == "result")
        stored = runtime.owners.research_memory.materialize_asset(entry.binding.version_ref).content
        assert stored == original == result_path.read_bytes()
        assert entry.content_hash == hashlib.sha256(original).hexdigest()
        assert manifest.result_document_hash == canonical_hash(value)
        assert manifest.result_document_hash != entry.content_hash
        assert finalizer.finalize(handle=handle, evidence=evidence) == accepted
        transition = runtime.owners.research_graph.query_target_frontier_commit_transition(handle.target_ref)
        assert transition.canonical_terminal.metric_values == tuple(
            value["runs"][0]["evaluations"][0]["metrics"].values()
        )
    finally:
        runtime.close()


def test_unmeasured_result_survives_owner_commit_and_bundle_projection(tmp_path, monkeypatch):
    import test_public_bundle_stage as fixture_module
    from test_target_root_finalizer import _root_finalizer_fixture, _EvidenceReader
    from meta_research.target_run_finalizer import TargetRunFinalizer
    original_candidate = fixture_module._formal_candidate

    def nullable_candidate(**kwargs):
        candidate = original_candidate(**kwargs)
        contract = candidate["measurement_contract"]
        contract["result_schema"]["properties"]["metrics"]["properties"]["metric:effect"] = {"type": ["number", "null"]}
        contract["protocol_version"]["required_metrics"][0]["definition"]["value_schema"] = {"type": ["number", "null"]}
        return candidate

    monkeypatch.setattr(fixture_module, "_formal_candidate", nullable_candidate)
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        result_path = workspace / "outputs/result.json"
        value = json.loads(result_path.read_text())
        value["runs"][0]["evaluations"][0]["metrics"]["metric:effect"] = None
        original = (json.dumps(value, indent=2) + "\n").encode()
        result_path.write_bytes(original)
        finalizer = TargetRunFinalizer(lifecycle=lifecycle, memory=memory,
            workspace_resolver=runtime.target_run_authorities.agent_runtime,
            evidence_reader=_EvidenceReader(evidence), measurement_authority=runtime.owners.research_graph,
            graph_authority=runtime.owners.research_graph)
        accepted = finalizer.finalize(handle=handle, evidence=evidence)
        assert accepted.status == "completed", accepted
        manifest = memory.query(accepted.manifest_ref)
        assert manifest.result_document.as_dict()["runs"][0]["evaluations"][0]["metrics"]["metric:effect"] is None
        transition = runtime.owners.research_graph.query_target_frontier_commit_transition(handle.target_ref)
        assert transition.canonical_terminal.metric_values == (None,)
        commit = next(item for item in runtime.owners.research_graph.query_target_commits(authority.graph_ref)
                      if item.commit_ref == accepted.target_commit_ref)
        from meta_research.target_commit_evidence import target_commit_metric_result, target_commit_evidence_document
        assert target_commit_metric_result(commit)["metrics"]["metric:effect"] is None
        assert target_commit_evidence_document(commit)["result_content"]["metrics"]["metric:effect"] is None
        from meta_research.bundle_protocol import projection_plain_value, validate_closed_bundle_projection
        validate_closed_bundle_projection(transition.canonical_terminal, "nullable result")
        assert projection_plain_value(transition.canonical_terminal)["metric_values"] == [None]
        assert finalizer.finalize(handle=handle, evidence=evidence) == accepted
    finally:
        runtime.close()


def test_checkpoint_directory_outgrows_legacy_zip_without_research_limit(tmp_path):
    import os
    from meta_research.target_run_finalizer import _freeze_artifact
    checkpoints = tmp_path / "outputs/checkpoints"
    checkpoints.mkdir(parents=True)
    with (checkpoints / "weights.bin").open("wb") as stream:
        stream.truncate(16 * 1024 * 1024 + 1)
    descriptor = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    staging = tmp_path / 'service-staging'
    staging.mkdir()
    try:
        frozen = _freeze_artifact(descriptor, 0, "checkpoint", "outputs/checkpoints",
                                  staging_directory=staging)
        assert frozen.media_type == 'application/x-directory'
        assert frozen.content is None
        assert frozen.byte_count == 16 * 1024 * 1024 + 1
        assert (frozen.source_path / 'weights.bin').stat().st_size == frozen.byte_count
    finally:
        os.close(descriptor)


def test_check_result_enforces_retained_product_attribution_and_exempts_declared_analysis(tmp_path, monkeypatch, capsys):
    from meta_research.target_execution_contract import main

    monkeypatch.chdir(tmp_path)
    (tmp_path / "implementation").mkdir(exist_ok=True)
    (tmp_path / "outputs/analysis").mkdir(parents=True)
    (tmp_path / "outputs/data").mkdir(parents=True)
    (tmp_path / "outputs/analysis/research-note.md").write_text("# Target Note\n", encoding="utf-8")
    (tmp_path / "outputs/analysis/reading-notes.md").write_text("# Paper Reading\n", encoding="utf-8")
    (tmp_path / "outputs/data/derived.csv").write_text("x,y\n1,2\n", encoding="utf-8")

    protocol = canonical_json({
        "protocol_version_ref": "protocol-a",
        "required_metric_keys": [],
        "optional_metric_keys": [],
    })
    draft = tmp_path / "outputs/result.json"

    # Unattributed data + analysis products fail --check-result with exit 1.
    doc = {
        "notes": "Product attribution check.",
        "baseline": {
            "key": "test/product-attribution",
            "version": "1",
            "description": "unit-test",
        },
        "runs": [{
            "run_key": "r1",
            "status": "executed",
            "variant": {"variant": "primary"},
            "evaluations": [{"status": "executed", "metrics": {}, "summary": "Checked."}],
        }],
    }
    draft.write_text(canonical_json(doc), encoding="utf-8")
    assert main(["--check-result", protocol]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "declaration_invalid"
    assert any(err["code"] == "input.invalid" and err["path"] == "runs" for err in out["errors"])

    # Attributing derived.csv to Run and declaring reading-notes.md as Target-level analysis passes exit 0.
    doc["runs"][0]["artifact_paths"] = ["outputs/data/derived.csv"]
    doc["retained_artifacts"] = [{"path": "outputs/analysis/reading-notes.md", "role": "analysis"}]
    draft.write_text(canonical_json(doc), encoding="utf-8")
    assert main(["--check-result", protocol]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "keys_match"


def test_preflight_malformed_json_nested_impl_attribution_missing_impl_nondir_and_ckpt_role(tmp_path):
    from meta_research.target_execution_contract import validate_target_result_draft_core

    valid_baseline = {
        "key": "test/preflight-p1",
        "version": "1",
        "description": "unit-test",
    }

    # P1 #8: Malformed status: [] and integer artifact_paths never raise TypeError; valid siblings still checked.
    ws_malformed = tmp_path / "ws-malformed"
    (ws_malformed / "implementation").mkdir(parents=True)
    malformed_doc = {
        "notes": "Malformed sibling check.",
        "baseline": valid_baseline,
        "runs": [
            {"run_key": "bad-status", "status": [], "evaluations": [{"status": [], "evaluation_attempt_ref": "ea:1"}]},
            {"run_key": "bad-producer", "status": "executed", "artifact_paths": 123, "checkpoint_paths": 456, "evaluations": []},
            {
                "run_key": "consumer",
                "status": "executed",
                "local_inputs": [{"producer_run_key": "bad-producer", "artifact_path": "outputs/data/a.csv"}],
                "evaluations": [],
            },
        ],
    }
    res_malformed = validate_target_result_draft_core(
        malformed_doc, workspace_root=ws_malformed, check_metrics_against_protocol=True
    )
    assert any(
        issue.code == "reference.invalid" and "local_inputs" in (issue.path or "")
        for issue in res_malformed.issues
    )

    # P1 #9: ["implementation", "implementation/v1"] collapses to {"implementation"}, allowing omitted sibling.
    ws_nested = tmp_path / "ws-nested"
    (ws_nested / "implementation" / "v1").mkdir(parents=True)
    (ws_nested / "implementation" / "v1" / "run.py").write_text("print(1)\n", encoding="utf-8")
    nested_doc = {
        "notes": "Nested implementation paths.",
        "baseline": valid_baseline,
        "runs": [
            {"run_key": "run-a", "status": "executed", "implementation_paths": ["implementation", "implementation/v1"], "evaluations": []},
            {"run_key": "run-b", "status": "executed", "evaluations": []},
        ],
    }
    res_nested = validate_target_result_draft_core(
        nested_doc, workspace_root=ws_nested, check_metrics_against_protocol=True
    )
    assert res_nested.issues == ()

    # P1 #10: In r9, absent implementation/ is allowed as no-implementation, while non-dir ancestor reports clean issue.
    ws_missing_impl = tmp_path / "ws-missing-impl"
    ws_missing_impl.mkdir()
    valid_min_doc = {
        "notes": "No-implementation run.",
        "baseline": valid_baseline,
        "runs": [{"run_key": "r1", "status": "executed", "evaluations": []}],
    }
    res_missing = validate_target_result_draft_core(
        valid_min_doc, workspace_root=ws_missing_impl, check_metrics_against_protocol=True
    )
    assert res_missing.issues == ()
    assert res_missing.implementation_effective == "no-implementation"

    # Non-directory ancestor on implementation_paths or retained_artifacts reports clean issue.
    ws_nondir = tmp_path / "ws-nondir"
    (ws_nondir / "implementation").mkdir(parents=True)
    (ws_nondir / "outputs" / "analysis").mkdir(parents=True)
    (ws_nondir / "implementation" / "file.py").write_text("x = 1\n", encoding="utf-8")
    (ws_nondir / "outputs" / "analysis" / "note.md").write_text("hi\n", encoding="utf-8")
    nondir_doc = {
        "notes": "Non-directory ancestor check.",
        "baseline": valid_baseline,
        "runs": [
            {"run_key": "r1", "status": "executed", "implementation_paths": ["implementation/file.py/sub"], "evaluations": []},
        ],
        "retained_artifacts": [
            {"path": "outputs/analysis/note.md/sub", "role": "analysis"},
        ],
    }
    res_nondir = validate_target_result_draft_core(
        nondir_doc, workspace_root=ws_nondir, check_metrics_against_protocol=True
    )
    nondir_issues = [i for i in res_nondir.issues if i.code == "input.invalid" and "not a directory" in (i.message or "")]
    assert any("implementation/file.py" in (i.message or "") for i in nondir_issues)
    assert any("outputs/analysis/note.md" in (i.message or "") for i in nondir_issues)

    # P1 #11: Checkpoint child under outputs/checkpoints/ keeps role="checkpoint" despite parent retained as analysis,
    # while exact-child override to analysis is still rejected.
    ws_ckpt = tmp_path / "ws-ckpt"
    (ws_ckpt / "implementation").mkdir(parents=True)
    (ws_ckpt / "outputs" / "checkpoints" / "group").mkdir(parents=True)
    (ws_ckpt / "outputs" / "checkpoints" / "group" / "model.pt").write_bytes(b"weights")
    ckpt_parent_override_doc = {
        "notes": "Checkpoint role check.",
        "baseline": valid_baseline,
        "retained_artifacts": [
            {"path": "outputs/checkpoints/group", "role": "analysis"},
        ],
        "runs": [
            {
                "run_key": "r1",
                "status": "executed",
                "checkpoint_paths": ["outputs/checkpoints/group/model.pt"],
                "evaluations": [],
            }
        ],
    }
    res_ckpt_ok = validate_target_result_draft_core(
        ckpt_parent_override_doc, workspace_root=ws_ckpt, check_metrics_against_protocol=True
    )
    assert res_ckpt_ok.issues == ()

    ckpt_exact_override_doc = {
        **ckpt_parent_override_doc,
        "retained_artifacts": [
            {"path": "outputs/checkpoints/group/model.pt", "role": "analysis"},
        ],
    }
    res_ckpt_bad = validate_target_result_draft_core(
        ckpt_exact_override_doc, workspace_root=ws_ckpt, check_metrics_against_protocol=True
    )
    assert any(
        i.code == "input.invalid" and i.path == "runs[0].checkpoint_paths"
        for i in res_ckpt_bad.issues
    )
