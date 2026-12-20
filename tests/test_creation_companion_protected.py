import copy
import hashlib
import json
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from meta_research.companion import CodexCompanionAdapter
from meta_research.creation_basis import (
    FirstQuestionSynthesisRequest, InitializationUnderstandingRequest,
    empty_manifest, empty_understanding, first_creation_instructions, understanding_schema,
)
from meta_research.quest_drafting import DraftingUnavailable
from meta_research.owners.common import OwnerConflict
from meta_research.web import create_app
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS
from test_creation_material_consumption import _call, _open, _value
from test_root_workspace import _make


QUESTION = {
    "title": "Compare the calibration",
    "objective": "Does the cold condition reproduce the effect?",
    "completion_criteria": "A controlled comparison with explicit conditions.",
    "background": "Reported original16 and trial25",
    "scope_and_constraints": "Small calibration experiment; keep conditions explicit",
}


class ProtectedCreationFixture(CodexCompanionAdapter):
    external_model_calls = False

    def __init__(self, workspace, *, selection="original", original_custody="managed"):
        super().__init__(workspace, executable="/bin/bash")
        self.selection = selection
        self.original_custody = original_custody
        self.calls = []

    def _invoke(self, **arguments):
        assert arguments["invocation_runner"] is None
        work = self._creation_calls[arguments["job_ref"]]
        assert not hasattr(work, "runtime")
        assert work.execution_binding["runtime_contract"] == "host-direct-v1"
        self.calls.append((arguments, work))
        marker = "Protected creation binding and explicit guidance file locations:\n"
        binding_payload = json.JSONDecoder().raw_decode(arguments["prompt"].split(marker, 1)[1])[0]
        guidance = [Path(path) for path in binding_payload["guidance_files"].values()]
        assert len(guidance) >= 1 and "SKILL.md" in binding_payload["guidance_files"]
        combined_guidance = "\n".join(path.read_text(encoding="utf-8") for path in guidance)
        assert "# Understand existing work" in combined_guidance
        (work.work_directory / "trial.txt").write_text("trial 25\n", encoding="utf-8")
        if arguments["operation_name"] == "initialization-understanding":
            prompt = arguments["prompt"]
            loaded = json.JSONDecoder().raw_decode(prompt[prompt.index('{"'):])[0]
            assert loaded["instruction_bundle"]["bundle_hash"] == first_creation_instructions()["bundle_hash"]
        assert arguments["operation_name"] in {"initialization-understanding", "first-question-synthesis", "companion-turn"}
        assert "extra_runtime_conditions" in arguments
        assert "protected_creation" not in str(self._runner)
        class Connection:
            token = arguments["mcp_token"]
        gateway = self._workspaces._creation_gateway
        if work.read_basis is not None and not work.read_basis_historical:
            references = []
        elif arguments["mcp_token"] is None:
            references = list(work.operation.inputs.references)
        else:
            listing = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0]))
            references = listing["references"]
        reassessment = None
        if work.read_basis_historical:
            prompt = arguments["prompt"]
            reassessment = json.JSONDecoder().raw_decode(prompt[prompt.index('{"'):])[0]["reassessment"]
        understanding = empty_understanding()
        for idx, reference in enumerate(references):
            ref = reference["reference_ref"]
            mat_key = f"M{idx + 1}" if reassessment is not None else ref
            if arguments["mcp_token"] is None:
                abs_path = Path(reference["source"]["absolute_path"])
                if reference["source"]["kind"] == "directory":
                    candidate = abs_path / "note.txt"
                    if not candidate.is_file():
                        candidate = next(p for p in sorted(abs_path.iterdir()) if p.is_file())
                    target_file = candidate
                    path = candidate.name
                else:
                    target_file = abs_path
                    path = abs_path.name
                text_body = target_file.read_text(encoding="utf-8")
            else:
                entries = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0], reference_ref=ref))["entries"]
                entry = entries[0]
                path = entry["path"]
                if reference["source"]["kind"] == "directory":
                    entry = next(item for item in entries if item["path"] == "note.txt")
                    path = "note.txt"
                page = _value(_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[1], reference_ref=ref,
                    path=path, observation_ref=entry["observation"]["observation_ref"], max_bytes=65536))
                text_body = page["text"]
            understanding["materials"].append({
                "material_key": mat_key,
                "read_status": "partial" if reference["source"]["kind"] == "directory" else "read",
                "summary": f"Read {path}.",
                "unread_scope": "Large sibling was not read." if reference["source"]["kind"] == "directory" else "",
            })
            understanding["key_findings"].append({
                "text": text_body,
                "kind": "observed",
                "sources": [{"material_key": mat_key, "location": "original note"}],
            })
        if arguments["operation_name"] == "initialization-understanding":
            from jsonschema import Draft202012Validator
            if reassessment is not None:
                delta = {
                    "change_summary": "Apply the current goal and read updated entrances.",
                    "understanding": understanding,
                    "literature_decisions": [
                        {
                            "snapshot_ref": ref,
                            "disposition": "retain",
                            "reason": "Existing snapshot still applies to this comparison.",
                        }
                        for ref in (reassessment.get("prior_literature") or {})
                    ],
                }
                Draft202012Validator(arguments["schema"]).validate(delta)
                return delta, "native-parent", ""
            expected_aliases = [f"M{i + 1}" for i in range(len(references))]
            assert arguments["schema"] == understanding_schema(
                references=True, lightweight=True, material_keys=expected_aliases
            )
            Draft202012Validator(understanding_schema(references=True)).validate(understanding)
            return understanding, "native-parent", ""
        if arguments["operation_name"] == "companion-turn" and work.read_basis is None:
            return {"reply": "The bounded notes support an editable calibration comparison."}, "native-parent", ""
        basis = self._workspaces._hc._research_memory.creation_bases.query(work.read_basis["basis_ref"], work.read_basis["basis_hash"])
        value = _value(_call(gateway, Connection(), "research_memory.creation_basis.read", basis_ref=basis["basis_ref"],
            view="understanding", limit=16384))
        assert "basis_hash" not in value
        for source in basis["sources"]:
            if source["binding"] is not None:
                version = source["binding"]["version_ref"]
                page = _value(_call(gateway, Connection(), "research_memory.content.read", source_ref=version, version_ref=version))
                assert page["text"]
        for inherited_snapshot in work.read_inherited_literature:
            version = inherited_snapshot["snapshot_ref"]
            page = _value(_call(gateway, Connection(), "research_memory.content.read", source_ref=version, version_ref=version))
            assert page["version_ref"] == version
        denied = _call(gateway, Connection(), "research_memory.content.read", source_ref="asset_version_foreign", version_ref="asset_version_foreign")
        assert denied["isError"]
        revision = None
        if work.read_literature is not None:
            snapshot = work.read_literature["snapshot_ref"]
            summary = _value(_call(gateway, Connection(), "research_memory.content.read", source_ref=snapshot, version_ref=snapshot))
            assert summary
            original_ref = next(item["reference_ref"] for item in basis["material_references"]["references"])
            revision = {
                "corrections": [{
                    "subject": "original16 claim",
                    "disposition": "qualified",
                    "explanation": "The accepted paper supplies a counterexample to unrestricted transfer.",
                    "material_keys": [original_ref],
                    "citations": [{"paper_id": "doi:10.1000/example.one", "locator": "loc-1"}],
                }],
                "search_assessment": "One accepted paper qualifies transfer; the second has no accepted full text.",
            }
        if arguments["operation_name"] == "companion-turn":
            return {"reply": "The bounded notes and accepted evidence support an editable calibration comparison.",
                **({} if revision is None else {"revision": revision})}, "native-parent", ""
        return {"content": QUESTION, "revision": revision}, "native-parent", ""


class ReadableGuidanceFixture(ProtectedCreationFixture):
    def _invoke(self, **arguments):
        developer = next(value for value in self.capability_profile().codex_arguments()
                         if value.startswith("developer_instructions="))
        developer_text = json.loads(developer.split("=", 1)[1])
        root = Path(re.search(r"^Shared reference root: (.+)$", developer_text, re.M)[1])
        pending = [root / path for path in re.findall(r"`(references/[^`]+)`", developer_text)]
        pending += [Path(path) for path in re.findall(r"^(?:Shared writing skill|Companion role|Creation role) source: (.+)$", developer_text, re.M)]
        seen = set()
        while pending:
            path = pending.pop(0).resolve()
            if path in seen:
                continue
            seen.add(path)
            content = path.read_text(encoding="utf-8")
            for link in re.findall(r"\]\(([^)]+)\)", content):
                if "://" not in link and not link.startswith("#"):
                    linked = (path.parent / link.split("#", 1)[0]).resolve()
                    if linked.is_file():
                        pending.append(linked)
        assert len(seen) >= 14
        prompt = arguments["prompt"]
        marker = "Protected creation binding and explicit guidance file locations:\n"
        binding = json.JSONDecoder().raw_decode(prompt.split(marker, 1)[1])[0]
        task = json.JSONDecoder().raw_decode(prompt[prompt.index("\n{") + 1:])[0]
        context = task.get("sealed_context")
        if context is not None:
            assert set(binding["context_files"]) == {item["path"] for item in context["manifest"]}
            for item in context["manifest"]:
                content = Path(binding["context_files"][item["path"]]).read_bytes()
                assert hashlib.sha256(content).hexdigest() == item["sha256"]
                json.loads(content)
        return super()._invoke(**arguments)


def test_actual_adapter_methods_share_current_protected_gateway_and_readers(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "note.txt").write_text("Calibration16 only applies in room conditions.")
    with (source / "large.bin").open("wb") as stream:
        stream.truncate(4 * 1024**3)
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            anchor, binding, _ = _open(client, runtime, source, "adapter")
            roots = runtime.root_workspaces
            roots.configure_creation_runtime(executable="/bin/bash", credentials_home=tmp_path / "credentials")
            adapter = ReadableGuidanceFixture(tmp_path / "adapter", selection="both")
            adapter.bind_workspaces(roots)
            inputs = runtime.owners.human_collaboration.creation_material_snapshot(anchor)
            request = InitializationUnderstandingRequest(anchor.ref, anchor.draft_revision, anchor.draft_hash, {}, empty_manifest(),
                "adapter-understanding", binding.location.root_session_ref, None, inputs=inputs)
            result = adapter.understand_initialization(request)
            assert len(result.input_identity.consumed) == 0
            memory = runtime.owners.research_memory.creation_bases
            basis = memory.accept_reference_prepared(request, result)
            context = memory.project(basis, None, binding)
            synthesis = adapter.synthesize_first_question(FirstQuestionSynthesisRequest(anchor.ref, anchor.draft_revision,
                anchor.draft_hash, {}, "adapter-synthesis", binding.location.root_session_ref, result.companion_native_session_ref,
                basis, context, None))
            assert synthesis.content == QUESTION
            assert synthesis.input_identity.consumed == ()
            assert not hasattr(synthesis.work, "runtime")
            assert synthesis.work.binding.directory == result.work.binding.directory
            marker = "Protected creation binding and explicit guidance file locations:\n"
            synth_binding = json.JSONDecoder().raw_decode(adapter.calls[1][0]["prompt"].split(marker, 1)[1])[0]
            assert {Path(path).name for path in synth_binding["context_files"].values()} >= {"sources.json", "basis.json"}
            from meta_research.semantic_mcp import TOOL_DISCOVERY_OPERATION_IDS
            assert adapter.calls[1][0]["authorized_operation_ids"] == (
                *TOOL_DISCOVERY_OPERATION_IDS, *CREATION_MATERIAL_OPERATION_IDS, "effects.reconcile",
                "research_memory.creation_basis.read", "research_memory.content.read")
            assert not adapter._creation_calls
            assert adapter.cancel_job("adapter-synthesis") is True
            assert (source / "large.bin").stat().st_blocks == 0
    finally:
        runtime.close()


def test_prelaunch_cancellation_is_applied_to_understanding_suboperation(tmp_path):
    source = tmp_path / "original.txt"
    source.write_text("original16")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            anchor, binding, _ = _open(client, runtime, source, "cancel")
            roots = runtime.root_workspaces
            roots.configure_creation_runtime(executable="/bin/bash", credentials_home=tmp_path / "credentials")
            adapter = CodexCompanionAdapter(tmp_path / "adapter", executable="/bin/bash")
            adapter.bind_workspaces(roots)
            adapter.cancel_job("cancelled-parent")
            inputs = runtime.owners.human_collaboration.creation_material_snapshot(anchor)
            request = InitializationUnderstandingRequest(anchor.ref, anchor.draft_revision, anchor.draft_hash, {}, empty_manifest(),
                "cancelled-parent:understanding", binding.location.root_session_ref, None, inputs=inputs)
            with pytest.raises(DraftingUnavailable, match="codex_cli_stopped"):
                adapter.understand_initialization(request)
            assert adapter.cancel_job("cancelled-parent") is True
            assert source.read_text() == "original16"
    finally:
        runtime.close()


@pytest.mark.parametrize("tree_closed", [True, False])
def test_unexpected_transport_error_revokes_material_scope_without_claiming_unknown_tree(tmp_path, monkeypatch, tree_closed):
    from sqlalchemy import text

    source = tmp_path / "original.txt"
    source.write_text("original16")
    runtime = _make(tmp_path / "runtime")
    try:
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control")) as client:
            anchor, binding, _ = _open(client, runtime, source, "transport-error")
            roots = runtime.root_workspaces
            roots.configure_creation_runtime(executable="/bin/bash", credentials_home=tmp_path / "credentials")
            adapter = CodexCompanionAdapter(tmp_path / "adapter", executable="/bin/bash")
            adapter.bind_workspaces(roots)
            captured = {}

            def fail_transport(**arguments):
                work = adapter._creation_calls[arguments["job_ref"]]
                captured.update(work=work, token=arguments["mcp_token"])
                if not tree_closed:
                    monkeypatch.setattr(work, "request_stop", lambda: {
                        "status": "unknown_outcome", "descendants_ended": False})
                raise ValueError("controlled unexpected transport failure")

            monkeypatch.setattr(adapter, "_invoke", fail_transport)
            inputs = runtime.owners.human_collaboration.creation_material_snapshot(anchor)
            request = InitializationUnderstandingRequest(anchor.ref, anchor.draft_revision, anchor.draft_hash,
                {}, empty_manifest(), "transport-error:understanding", binding.location.root_session_ref, None, inputs=inputs)
            expected = ValueError if tree_closed else DraftingUnavailable
            detail = "controlled unexpected transport failure" if tree_closed else "protected_creation_unknown_outcome"
            with pytest.raises(expected, match=detail):
                adapter.understand_initialization(request)
            with runtime.owners.human_collaboration._database.read() as connection:
                state = connection.execute(text("SELECT state FROM hc_creation_material_operations WHERE operation_ref=:ref"),
                    {"ref": request.job_ref}).scalar_one()
            assert state == ("failed" if tree_closed else "unknown_outcome")
            assert captured["work"]._token is None
            assert not roots._creation_channels
            status, _ = roots._creation_gateway.dispatch(captured["token"],
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert status == 401
            assert (request.job_ref in adapter._creation_calls) is not tree_closed
    finally:
        runtime.close()
