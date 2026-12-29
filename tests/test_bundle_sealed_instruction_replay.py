"""Sealed Bundle replay stays exact within one installed resource identity."""

from dataclasses import replace
import json
from pathlib import Path

import pytest

import meta_research.bundle_skill as bundle_skill
from meta_research.bundle_skill import BundleSkillRequest, BundleSkillUnavailable, CodexBundleSkillAdapter
from meta_research.owners.common import canonical_hash
from meta_research.runtime_binding_compatibility import bundle_bindings_compatible
from meta_research.runtime_conditions import split_runtime_prompt
from test_binding_compatibility import request as dispatch_request
from bundle_signed_runner import _SignedDispatchRunner
from test_bundle_skill_adapter import _question_content
from test_bundle_skill_adapter import _FullConformanceAuthority, _fake_codex, _inbox_checkpoint, _plan_document, _target_plan
from test_public_guidance_delivery import _developer


@pytest.fixture(params=["plain", "envelope"])
def sealed_dispatch(tmp_path, monkeypatch, request):
    monkeypatch.setattr("meta_research.idea_skill.render_runtime_conditions", lambda workspace, **scope: "Frozen test runtime conditions.")
    if request.param == "envelope":
        dispatch_schema = bundle_skill._dispatch_schema
        monkeypatch.setattr(bundle_skill, "_dispatch_schema", lambda: {"oneOf": [dispatch_schema()]})
    output = {
        "action": "dispatch",
        "selected_target_refs": ["target:replication", "target:followup"],
        "rationale": "Run both independent comparisons.",
        "replan_basis": None,
    }
    runner = _SignedDispatchRunner([output, output])
    provider = CodexBundleSkillAdapter(
        tmp_path / "provider", executable=str(_fake_codex(tmp_path / "codex")), process_runner=runner,
    )
    authority = _FullConformanceAuthority()
    provider.bind_full_conformance_authority(authority)
    provider.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
    frozen = provider.runtime_binding()
    dispatch = dispatch_request(frozen)
    dispatch = replace(
        dispatch,
        job_ref="bundle-job:sealed",
        frontier=(*dispatch.frontier, {"target_ref": "target:replication", "target_key": "replication"}),
    )
    result = provider.schedule_targets(dispatch)
    assert result.selected_target_refs == ("target:replication", "target:followup")
    directory = tmp_path / "provider" / "provider-operations" / canonical_hash({"job_ref": dispatch.job_ref}) / "dispatch-1"
    original = {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}
    assert provider.runtime_binding() == frozen
    return provider, runner, authority, dispatch, result, directory, original


def test_completed_signed_operation_replays_without_rewriting_frozen_inputs(sealed_dispatch, tmp_path, monkeypatch):
    provider, runner, authority, dispatch, first, directory, original = sealed_dispatch

    assert provider.schedule_targets(dispatch) == first
    assert len(runner.calls) == 1
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == original
    assert authority.issued[-1]["capability_binding_hash"] == canonical_hash(dispatch.runtime_binding.as_dict())

    next_request = replace(dispatch, job_ref="bundle-job:next", generation=2)
    assert provider.schedule_targets(next_request).native_session_ref == dispatch.native_session_ref
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-3:] == ["resume", dispatch.native_session_ref, "-"]
    assert authority.issued[-1]["capability_binding_hash"] == canonical_hash(dispatch.runtime_binding.as_dict())
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == original

    source = Path(_developer(runner.calls[0][0]).split("Role skill source: ", 1)[1].splitlines()[0])
    original_read = Path.read_text

    def refreshed(path, *args, **kwargs):
        content = original_read(path, *args, **kwargs)
        return content + "\nReviewed current guidance.\n" if path == source else content

    monkeypatch.setattr(Path, "read_text", refreshed)
    current = provider.runtime_binding()
    assert current.packaged_skill_bundle_hash != dispatch.runtime_binding.packaged_skill_bundle_hash
    assert bundle_bindings_compatible(dispatch.runtime_binding, current)
    assert provider.schedule_targets(dispatch) == first
    assert len(runner.calls) == 2
    with pytest.raises(BundleSkillUnavailable, match="^bundle_runtime_binding_drift$"):
        provider.schedule_targets(
            replace(dispatch, runtime_binding=replace(dispatch.runtime_binding, model_ref="other-model"))
        )
    assert len(runner.calls) == 2
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == original

    plan = _plan_document()
    position = {"cycle_ref": "cycle:current", "round": 1, "cycle_focus": "New authorized work", "focus_source": {"request_ref": "fixture-current"}}
    context = {
        "schema_ref": "meta-research/bundle-context-pack/v1", "cycle_ref": "cycle:current", "cycle_position": position,
        "accepted_question_binding": {"question_ref": "question:bundle-1", "content_hash": canonical_hash(_question_content())},
        "accepted_formal_plan_binding": {"formal_plan_ref": "formal-plan:bundle-1", "plan_document": plan,
            "plan_document_hash": canonical_hash(plan), "answer_contract_hash": "a" * 64},
    }
    class NewRootRunner(_SignedDispatchRunner):
        def __call__(self, *args, **kwargs):
            response = super().__call__(*args, **kwargs)
            response.stdout = response.stdout.replace("codex-bundle-primary:1", "codex-bundle-current:1")
            return response

    target_plan = _target_plan(plan, canonical_hash(context))
    target_plan["context_pack_ref"] = "context-pack:current"
    target_plan["source_bindings"]["context_pack_ref"] = "context-pack:current"
    delegate = NewRootRunner([{"target_plan": target_plan}])

    new_provider = CodexBundleSkillAdapter(tmp_path / "current-provider",
        executable=str(_fake_codex(tmp_path / "current-codex")), process_runner=delegate)
    new_authority = _FullConformanceAuthority()
    new_provider.bind_full_conformance_authority(new_authority)
    new_provider.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
    new_binding = new_provider.runtime_binding()
    new_request = BundleSkillRequest(
        accepted_question_content=_question_content(),
        stage_request_ref="stage-request:current", cycle_ref="cycle:current", run_ref="bundle-run:current",
        attempt_ref="bundle-attempt:current", fence_ref="bundle-fence:current", root_session_ref="ar-session:current",
        question_ref="question:bundle-1", formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:current", context_pack_hash=canonical_hash(context), context_pack=context,
        plan_document=plan, runtime_binding=new_binding, job_ref="bundle-job:current",
        inbox_checkpoint=_inbox_checkpoint(run_ref="bundle-run:current", attempt_ref="bundle-attempt:current", fence_ref="bundle-fence:current"),
    )
    assert new_request.native_session_ref is None
    assert new_provider.generate_draft(new_request).primary_session_ref == "codex-bundle-current:1"
    assert len(delegate.calls) == 1 and "resume" not in delegate.calls[0][0]
    assert new_authority.issued[-1]["capability_binding_hash"] == canonical_hash(new_binding.as_dict())
    assert all("Reviewed current guidance." not in _developer(argv) and "Reviewed current guidance." not in prompt
               for argv, prompt, _ in runner.calls)
    developer = _developer(delegate.calls[0][0])
    assert source.read_text(encoding="utf-8").strip() in developer
    assert "Reviewed current guidance." in developer
    assert "Reviewed current guidance." not in delegate.calls[0][1]
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == original
    (tmp_path / "bundle-resource-identity-observation.json").write_text(json.dumps({
        "old_calls": runner.calls, "new_calls": delegate.calls,
        "old_binding": dispatch.runtime_binding.as_dict(), "current_binding": current.as_dict(),
        "new_root_binding": new_binding.as_dict(), "original_files_unchanged": True,
    }), encoding="utf-8")


def test_model_edit_applies_to_next_call_and_preserves_sealed_replay(sealed_dispatch, monkeypatch):
    provider, runner, _, dispatch, first, directory, original = sealed_dispatch
    selected = "gpt-5.6-sol"
    monkeypatch.setattr("meta_research.idea_skill.selected_stage_model", lambda *args, **kwargs: selected)
    assert provider.schedule_targets(dispatch) == first
    assert len(runner.calls) == 1
    assert {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()} == original

    next_call = replace(dispatch, job_ref="bundle-job:changed-model", generation=2)
    provider.schedule_targets(next_call)
    argv = runner.calls[-1][0]
    from meta_research.codex_runtime import codex_root_reasoning_preset, codex_root_reasoning_preset_config
    assert argv[argv.index("--model") + 1] == selected
    assert codex_root_reasoning_preset_config(selected) in argv
    path = directory.parent.parent / canonical_hash({"job_ref": next_call.job_ref}) / "dispatch-2" / "invocation.json"
    payload = json.loads(path.read_text())["payload"]
    assert payload["model_ref"] == payload["root_capability_profile"]["model_ref"] == selected
    assert payload["root_capability_profile"]["effective_reasoning_effort"] == codex_root_reasoning_preset(selected)
    from meta_research.root_capabilities import root_capability_profile, validate_root_capability_diagnostics
    diagnostic = root_capability_profile("bundle", selected).public_diagnostics()
    assert validate_root_capability_diagnostics(diagnostic) == diagnostic


@pytest.mark.parametrize("mutation", ["request", "native", "invocation", "seal"])
def test_instruction_replay_keeps_request_identity_and_signed_invocation_exact(sealed_dispatch, mutation):
    provider, runner, _, dispatch, _, directory, original = sealed_dispatch
    if mutation == "request":
        dispatch = replace(dispatch, frontier=({"target_ref": "target:followup", "target_key": "changed"},))
    elif mutation == "native":
        dispatch = replace(dispatch, native_session_ref="native-session:changed")
    else:
        path = directory / "invocation.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        if mutation == "seal":
            value["seal"] = "f" * 64
        else:
            value["payload"]["model_ref"] = "unreviewed-model"
        path.write_text(json.dumps(value), encoding="utf-8")
        original["invocation.json"] = path.read_bytes()

    expected = "bundle_review_result_contract_invalid" if mutation == "request" else "codex_operation_identity_conflict"
    with pytest.raises(BundleSkillUnavailable, match=expected) as failure:
        provider.schedule_targets(dispatch)
    if mutation == "request":
        assert failure.value.recovery_checkpoint["contract_failure_detail_code"] == "bundle_operation_inputs_changed"
    assert len(runner.calls) == 1
    assert {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()} == original
