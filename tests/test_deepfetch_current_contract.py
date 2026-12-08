from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from meta_research.deepfetch import CodexDeepFetchAdapter, DeepFetchUnavailable
from test_deepfetch_adapter import (
    DEFAULT_ACQUISITION_EFFECT, PROTOTYPE_FINAL, PROTOTYPE_EMPTY_FINAL, PROTOTYPE_PAPER_ID,
    DurableSegmentSequenceRunner, RecordingAcquisitionClient, RecordingRunner, SequencedPrototypeRunner,
    _bind_acquisition, _execute, _request,
)


class ProvidedRunner(RecordingRunner):
    def __call__(self, argv, prompt, timeout):
        assert "web_evidence_gate=v1" not in prompt
        result = super().__call__(argv, prompt, timeout)
        output = Path(next(line.removeprefix("public_output_root=")
            for line in prompt.splitlines() if line.startswith("public_output_root=")))
        path = output / "papers.json"
        ledger = json.loads(path.read_text(encoding="utf-8"))
        ledger["run"]["dimensions_used"] = []
        ledger["run"]["active_search_elapsed_seconds"] = 0
        ledger["topic"]["search_concepts"] = []
        path.write_text(json.dumps(ledger), encoding="utf-8")
        return result


def test_provided_materials_finalize_without_fabricating_external_search(tmp_path):
    runner = ProvidedRunner(PROTOTYPE_EMPTY_FINAL, emit_web_evidence=False)
    adapter = CodexDeepFetchAdapter(tmp_path / "provider", process_runner=runner)
    request = replace(_request(), literature_access_mode="provided_only",
        scope={"goal": "Compare supplied evidence only", "literature_mode": "oa_only"})
    result = _execute(adapter, request)
    assert result.completion == "honest_empty"
    assert len(runner.calls) == 1
    assert result.web_evidence["search_event_count"] == 0
    assert result.web_evidence["fetch_event_count"] == 0
    assert result.papers_ledger["run"]["dimensions_used"] == []
    argv, prompt, _ = runner.calls[0]
    assert argv[argv.index("--sandbox") + 1] != "workspace-write"
    assert "--ignore-user-config" in argv and "--ignore-rules" in argv
    assert 'web_search="disabled"' in argv
    assert "sandbox_workspace_write.network_access=false" not in argv
    assert not any(value.startswith('shell_environment_policy') for value in argv)
    assert "literature_access_mode=provided_only" in prompt


def test_missing_host_mode_cannot_start_a_provider_effect(tmp_path):
    runner = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    adapter = CodexDeepFetchAdapter(tmp_path, process_runner=runner)
    with pytest.raises(DeepFetchUnavailable, match="deepfetch_literature_access_mode_missing"):
        _execute(adapter, replace(_request(), literature_access_mode=None))
    assert runner.calls == []


def test_gate_gets_exact_scientific_input_and_substantive_turn_reuses_it(tmp_path):
    runner = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    adapter = CodexDeepFetchAdapter(tmp_path, process_runner=runner)
    scope = {"goal": "Distinguish cold transfer from warm transfer",
        "conditions": "Keep patient cohort and protocol unchanged",
        "creation_basis": {"basis_ref": "basis_exact", "expected_basis_hash": "a" * 64}}
    _execute(adapter, replace(_request(), scope=scope, quest_ref="quest-existing",
        creation_context_kind="manual_question_creation", literature_access_mode="oa_only"))
    assert len(runner.calls) == 1
    first = runner.calls[0][1]
    assert "basis_exact" in first and scope["conditions"] in first
    assert "accepted_material_bindings=" in first
    assert "quest_ref=quest-existing" in first
    assert "This initialization has no Quest" not in first
    assert "# DeepFetch v4：文献证据梳理" in first
    assert "不得探测或评价机构访问可用性" in first


def test_provided_materials_reject_claimed_external_web_success(tmp_path):
    runner = ProvidedRunner(PROTOTYPE_EMPTY_FINAL, emit_web_evidence=True)
    adapter = CodexDeepFetchAdapter(tmp_path, process_runner=runner)
    with pytest.raises(DeepFetchUnavailable, match="deepfetch_web_evidence_invalid"):
        _execute(adapter, replace(_request(), literature_access_mode="provided_only"))


def test_provided_fulltext_reader_result_keeps_exact_acquired_bytes(tmp_path):
    class ProvidedSequenceRunner(SequencedPrototypeRunner):
        def __call__(self, argv, prompt, timeout):
            assert "web_evidence_gate=v1" not in prompt
            result = super().__call__(argv, prompt, timeout)
            output = Path(next(line.removeprefix("public_output_root=")
                for line in prompt.splitlines() if line.startswith("public_output_root=")))
            path = output / "papers.json"
            ledger = json.loads(path.read_text(encoding="utf-8"))
            ledger["run"]["dimensions_used"] = []
            ledger["run"]["active_search_elapsed_seconds"] = 0
            path.write_text(json.dumps(ledger), encoding="utf-8")
            return result

    runner = ProvidedSequenceRunner(
        [PROTOTYPE_FINAL],
        acquisition_effects=[DEFAULT_ACQUISITION_EFFECT],
    )
    runner.emit_web_evidence = False
    acquisition = RecordingAcquisitionClient(tmp_path / "acquired")
    adapter = _bind_acquisition(CodexDeepFetchAdapter(tmp_path / "provider", process_runner=runner), acquisition)
    result = _execute(adapter, replace(_request(), literature_access_mode="provided_only"))
    assert result.completion == "complete"
    assert len(result.fulltexts) == 1
    assert result.papers_ledger["papers"][PROTOTYPE_PAPER_ID]["reading"]["status"] == "complete"
    assert result.web_evidence["search_event_count"] == 0
    assert len(acquisition.calls) == 1
    assert len(runner.calls) == 1
    assert "scope=" in runner.calls[0][1]
    assert "literature_access_mode=provided_only" in runner.calls[0][1]


def test_human_response_on_same_native_is_incremental(tmp_path):
    runner = RecordingRunner(PROTOTYPE_EMPTY_FINAL)
    adapter = CodexDeepFetchAdapter(tmp_path, process_runner=runner)
    result = _execute(adapter, replace(_request(),
        native_session_ref="native-web-research-1",
        human_request_resume={"effect_id": "help-original", "request_ref": "hr-original", "phase": "turn-0"}))
    assert result.completion == "honest_empty"
    assert len(runner.calls) == 1
    prompt = runner.calls[0][1]
    assert "human_request_effect_id=help-original" in prompt
    assert "effects.reconcile" in prompt
    assert "human_request.open" in prompt
    assert "scope=" not in prompt
    assert "# DeepFetch v4：文献证据梳理" not in prompt
    context = Path(next(line.removeprefix("exact_scientific_input_path=")
        for line in prompt.splitlines() if line.startswith("exact_scientific_input_path=")))
    assert json.loads(context.read_text())["scope"] == _request().scope


@pytest.mark.parametrize("same_native", [True, False])
def test_resume_preserves_original_fulltext_and_acquisition_without_redo(tmp_path, same_native):
    class InterruptedReaderRunner(SequencedPrototypeRunner):
        def __init__(self):
            super().__init__(
                [PROTOTYPE_FINAL],
                acquisition_effects=[DEFAULT_ACQUISITION_EFFECT],
            )
            self.interrupted = False

        def __call__(self, argv, prompt, timeout):
            if "existing_papers_path=" in prompt:
                self.output = PROTOTYPE_FINAL
                result = RecordingRunner.__call__(self, argv, prompt, timeout)
                if not same_native:
                    result.stdout = result.stdout.replace("native-web-research-1", "native-fresh-recovery")
                extra_event = {
                    "type": "item.completed",
                    "item": {
                        "id": "native-acq-resumed-1",
                        "type": "mcp_tool_call",
                        "server": "meta_research",
                        "tool": "tools.call",
                        "arguments": {
                            "operation_id": "agent_runtime.acquisition.request",
                            "arguments": copy.deepcopy(DEFAULT_ACQUISITION_EFFECT),
                        },
                        "result": {},
                        "error": None,
                        "status": "completed",
                    },
                }
                stdout = f"{result.stdout}\n{json.dumps(extra_event)}" if result.stdout else json.dumps(extra_event)
                return result.__class__(argv, result.returncode, stdout=stdout, stderr=result.stderr)
            result = super().__call__(argv, prompt, timeout)
            if "web_evidence_gate=v1" not in prompt and not self.interrupted:
                self.interrupted = True
                self.original_output = Path(next(line.removeprefix("public_output_root=")
                    for line in prompt.splitlines() if line.startswith("public_output_root=")))
                self.original_bytes = (self.original_output / "papers.json").read_bytes()
                raise DeepFetchUnavailable("deepfetch_human_request_wait", durable_outcome="pending",
                    native_session_ref="native-web-research-1")
            return result

    runner = InterruptedReaderRunner()
    acquisition = RecordingAcquisitionClient(tmp_path / "acquired")
    adapter = _bind_acquisition(CodexDeepFetchAdapter(tmp_path / "provider", process_runner=runner), acquisition)
    original = replace(_request(), job_ref=f"{_request().run_ref}:deepfetch:1")
    with pytest.raises(DeepFetchUnavailable, match="deepfetch_human_request_wait"):
        _execute(adapter, original)
    if not same_native:
        adapter.prepare_retry_execution(original, previous_job_ref=original.job_ref,
            previous_run_ref=original.run_ref, previous_runtime_binding=adapter.runtime_binding())
        assert (runner.original_output / "papers.json").read_bytes() == runner.original_bytes
    resumed = replace(original, job_ref=f"{original.run_ref}:deepfetch:2",
        native_session_ref="native-web-research-1" if same_native else None,
        previous_job_ref=original.job_ref,
        human_request_resume={"effect_id": "original-help", "request_ref": "original-hr",
            "phase": "turn-0"} if same_native else None)
    result = _execute(adapter, resumed)
    assert result.completion == "complete"
    assert len(acquisition.calls) == 1
    assert (runner.original_output / "papers.json").read_bytes() == runner.original_bytes
    assert f"public_output_root={runner.original_output}" in runner.calls[-1][1]
    assert ("# DeepFetch v4：文献证据梳理" in runner.calls[-1][1]) == (not same_native)
    assert ("scope=" in runner.calls[-1][1]) == (not same_native)
    assert result.native_session_ref == ("native-web-research-1" if same_native else "native-fresh-recovery")
    assert result.web_evidence["search_event_count"] > 0


@pytest.mark.parametrize("human_gate_resume", [False, True])
def test_signed_final_ack_loss_reconciles_twice_without_provider_replay(tmp_path, human_gate_resume):
    workspace = tmp_path / "provider"
    runner = DurableSegmentSequenceRunner(workspace, stopped_segments=0)
    adapter = _bind_acquisition(CodexDeepFetchAdapter(workspace, process_runner=runner),
        RecordingAcquisitionClient(tmp_path / "acquired"))
    request = replace(_request(), runtime_binding=adapter.runtime_binding(), job_ref="signed-final-recovery")
    if human_gate_resume:
        request = replace(request, native_session_ref="native-many-durable-segments",
            human_request_resume={"effect_id": "gate-help", "request_ref": "gate-hr", "phase": "turn-0"})
    first = adapter.execute(request)
    checkpoint_path = next((workspace / "runs").glob("*/private/protocol.json"))
    checkpoint = json.loads(checkpoint_path.read_text())
    public = checkpoint_path.parent.parent / "public"
    checkpoint.update(phase="ready_for_turn", next_turn_number=checkpoint["next_turn_number"] - 1,
        evidence_parts=checkpoint["evidence_parts"][:-1], turn_sources=checkpoint["turn_sources"][:-1],
        final_envelope=None, next_prompt=f"public_output_root={public}\nContinue work")
    checkpoint_path.write_text(json.dumps(checkpoint))
    before = tuple(runner.calls)
    recovered = adapter.execute(replace(request, reconcile_only=True))
    again = adapter.execute(replace(request, reconcile_only=True))
    assert recovered.summary == again.summary == first.summary
    assert tuple(runner.calls) == before
    sealed = json.loads(checkpoint_path.read_text())
    assert len(sealed["turn_sources"]) == len(sealed["evidence_parts"]) == sealed["next_turn_number"]


@pytest.mark.parametrize("same_native", [True, False])
def test_signed_resume_reconciles_prior_resident_mcp_phases(tmp_path, same_native):
    workspace = tmp_path / "provider"

    class InterruptedDurableRunner(DurableSegmentSequenceRunner):
        def run_durable_job(self, *args, **kwargs):
            if len(self.calls) == 0 and not getattr(self, "interrupted", False):
                self.interrupted = True
                raise DeepFetchUnavailable("deepfetch_human_request_wait", durable_outcome="pending",
                    native_session_ref="native-many-durable-segments")
            return super().run_durable_job(*args, **kwargs)

    runner = InterruptedDurableRunner(workspace, stopped_segments=0)
    authority = RecordingAcquisitionClient(tmp_path / "acquired")
    adapter = _bind_acquisition(CodexDeepFetchAdapter(workspace, process_runner=runner), authority)
    original = replace(_request(), runtime_binding=adapter.runtime_binding(), job_ref="before-hr")
    with pytest.raises(DeepFetchUnavailable, match="deepfetch_human_request_wait"):
        adapter.execute(original)
    if not same_native:
        runner.thread_ref = "native-fresh-recovery"
    resumed = replace(original, job_ref="after-hr",
        native_session_ref="native-many-durable-segments" if same_native else None,
        previous_job_ref=original.job_ref,
        human_request_resume={"phase": "turn-0", "effect_id": "help", "request_ref": "hr"} if same_native else None)
    first = adapter.execute(resumed)
    if not same_native:
        checkpoint_path = next(path for path in (workspace / "runs").glob("*/private/protocol.json")
            if json.loads(path.read_text())["phase"] == "finalized")
        checkpoint = json.loads(checkpoint_path.read_text())
        checkpoint.update(phase="ready_for_turn", next_turn_number=0,
            evidence_parts=checkpoint["evidence_parts"][:-1], turn_sources=checkpoint["turn_sources"][:-1],
            final_envelope=None, next_prompt="Continue exact prior work")
        checkpoint_path.write_text(json.dumps(checkpoint))
    before = tuple(runner.calls)
    issued_before = len(authority.issued)
    revoked_before = len(authority.revoked)
    recovered = adapter.execute(replace(resumed, reconcile_only=True))
    again = adapter.execute(replace(resumed, reconcile_only=True))
    assert recovered.summary == again.summary == first.summary
    assert tuple(runner.calls) == before
    assert {scope["phase"] for scope in authority.issued} <= {"turn-0", "human_response"}
    assert "turn-0" in {scope["phase"] for scope in authority.issued}
    assert len(authority.revoked) - revoked_before == len(authority.issued) - issued_before


def test_deepfetch_dimensions_used_subset_and_no_fetch_auto_degrade(tmp_path):
    class SubsetCompleteRunner(SequencedPrototypeRunner):
        def __init__(self, output, *, dimensions_used):
            super().__init__([output], acquisition_effects=[DEFAULT_ACQUISITION_EFFECT])
            self._dimensions_used = dimensions_used

        def __call__(self, argv, prompt, timeout):
            result = super().__call__(argv, prompt, timeout)
            output = Path(next(line.removeprefix("public_output_root=")
                for line in prompt.splitlines() if line.startswith("public_output_root=")))
            path = output / "papers.json"
            ledger = json.loads(path.read_text(encoding="utf-8"))
            ledger["run"]["dimensions_used"] = list(self._dimensions_used)
            path.write_text(json.dumps(ledger), encoding="utf-8")
            return result

    # P2-08: fetch_event_count == 0 in external discovery mode must not auto-degrade complete -> limited.
    complete_runner = SubsetCompleteRunner(
        PROTOTYPE_FINAL,
        dimensions_used=["text_queries", "literature_roles", "citation_graph"],
    )
    complete_runner.emit_web_evidence = False
    complete_adapter = _bind_acquisition(
        CodexDeepFetchAdapter(tmp_path / "p208", process_runner=complete_runner),
        RecordingAcquisitionClient(tmp_path / "acq-p208"),
    )
    complete_res = _execute(complete_adapter)
    assert complete_res.completion == "complete"
    assert complete_res.web_evidence["fetch_event_count"] == 0

    # P0-26: limited allows a non-empty subset of dimensions_used; complete requires all 3.
    limited_final = copy.deepcopy(PROTOTYPE_FINAL)
    limited_final["completion"] = "limited"
    limited_final["limitations"] = ["citation_graph skipped due to rate limit."]
    limited_runner = SubsetCompleteRunner(limited_final, dimensions_used=["text_queries"])
    limited_adapter = _bind_acquisition(
        CodexDeepFetchAdapter(tmp_path / "p026-lim", process_runner=limited_runner),
        RecordingAcquisitionClient(tmp_path / "acq-p026-lim"),
    )
    limited_res = _execute(limited_adapter)
    assert limited_res.completion == "limited"
    assert limited_res.papers_ledger["run"]["dimensions_used"] == ["text_queries"]

    missing_dim_complete = _bind_acquisition(
        CodexDeepFetchAdapter(
            tmp_path / "p026-comp",
            process_runner=SubsetCompleteRunner(PROTOTYPE_FINAL, dimensions_used=["text_queries"]),
        ),
        RecordingAcquisitionClient(tmp_path / "acq-p026-comp"),
    )
    missing_dim_res = _execute(missing_dim_complete)
    assert missing_dim_res.completion == "limited"
    assert missing_dim_res.limitations

    # P0-26: honest_empty allows empty dimensions_used in external discovery mode.
    class EmptySubsetRunner(RecordingRunner):
        def __call__(self, argv, prompt, timeout):
            result = super().__call__(argv, prompt, timeout)
            output = Path(next(line.removeprefix("public_output_root=")
                for line in prompt.splitlines() if line.startswith("public_output_root=")))
            path = output / "papers.json"
            ledger = json.loads(path.read_text(encoding="utf-8"))
            ledger["run"]["dimensions_used"] = []
            path.write_text(json.dumps(ledger), encoding="utf-8")
            return result

    empty_adapter = CodexDeepFetchAdapter(
        tmp_path / "p026-empty",
        process_runner=EmptySubsetRunner(PROTOTYPE_EMPTY_FINAL),
    )
    empty_res = _execute(empty_adapter)
    assert empty_res.completion == "honest_empty"
    assert empty_res.papers_ledger["run"]["dimensions_used"] == []


def test_deepfetch_manual_provided_materials_and_mounted_prompt_and_sync_lookup(tmp_path):
    from meta_research.deepfetch_literature_sync import _ledger_entry_for_paper
    from meta_research.root_capabilities import DEEPFETCH_SYSTEM_PROMPT, root_capability_profile
    from meta_research.semantic_owner_gateway import (
        _root_acquisition_request_input_schema,
        _root_agent_acquisition_request,
    )
    from jsonschema import Draft202012Validator

    # P0-30: manual_question_creation triggers accepted_materials lookup + mounted_material_references prompt note.
    class StubAcceptedMaterials:
        def __init__(self):
            self.calls = 0

        def prepare(self, request, _workspace):
            self.calls += 1
            return [{"binding": request.accepted_material_bindings[0], "path": "/tmp/m.pdf", "media_type": "application/pdf", "reader": {}}]

    stub = StubAcceptedMaterials()
    adapter = CodexDeepFetchAdapter(tmp_path / "p030")
    adapter.bind_accepted_materials(stub)
    req = replace(
        _request(),
        job_ref="job-p030",
        creation_context_kind="manual_question_creation",
        quest_ref="quest-1",
        literature_access_mode="provided_only",
        accepted_material_bindings=({"version_ref": "av-1"},),
        scope={"goal": "Check manual", "material_references": [{"reference_ref": "ref-1"}]},
    )
    prompt = adapter._initial_prompt(req, public_root=tmp_path / "pub", private_root=tmp_path / "priv")
    assert stub.calls == 1
    assert "mounted_material_references" in prompt

    # P0-31: gateway schema accepts null doi and arxiv_id.
    schema = _root_acquisition_request_input_schema()
    args = {
        "effect_id": "acq-null-1",
        "targets": [{
            "paper_id": "openalex:W1@0123456789ab",
            "title": "Nullable IDs",
            "doi": None,
            "arxiv_id": None,
            "source_urls": ["https://example.org/p.pdf"],
        }],
    }
    Draft202012Validator(schema).validate(args)
    batch_req = _root_agent_acquisition_request(session_ref="acq-s", effect_key="mcp-effect:1", arguments=args)
    assert batch_req.papers[0].doi is None
    assert batch_req.papers[0].arxiv_id is None

    # P0-33: deepfetch_literature_sync extracts v4.1 nested identity.doi and metadata.source_urls.
    v41_entry = {
        "identity": {"paper_id": "doi:10.1000/abc@0123456789ab", "doi": "10.1000/abc"},
        "metadata": {"source_urls": ["https://example.org/abc.pdf"]},
    }
    assert _ledger_entry_for_paper({"other": v41_entry}, record_ref="missing", doi="10.1000/abc", url="") == v41_entry
    assert _ledger_entry_for_paper({"other": v41_entry}, record_ref="missing", doi="", url="https://example.org/abc.pdf") == v41_entry

    # P1-21: deepfetch gets its own lean DEEPFETCH_SYSTEM_PROMPT without full-cycle RESEARCH_SYSTEM_PROMPT.
    argv = root_capability_profile("deepfetch").codex_arguments()
    dev = next(json.loads(a.split("=", 1)[1]) for a in argv if a.startswith("developer_instructions="))
    assert dev.startswith(DEEPFETCH_SYSTEM_PROMPT)
    assert "references/cycle-work.md" not in dev
    assert "references/research-navigation.md" not in dev


@pytest.mark.parametrize("reader_status", ["file_invalid", "paper_mismatch"])
def test_deepfetch_imports_file_invalid_and_paper_mismatch_reader_assignments(tmp_path, reader_status):
    class FailedReaderStatusRunner(SequencedPrototypeRunner):
        def __init__(self, output):
            super().__init__([output], acquisition_effects=[DEFAULT_ACQUISITION_EFFECT])

        def __call__(self, argv, prompt, timeout):
            result = super().__call__(argv, prompt, timeout)
            output = Path(next(line.removeprefix("public_output_root=")
                for line in prompt.splitlines() if line.startswith("public_output_root=")))
            path = output / "papers.json"
            ledger = json.loads(path.read_text(encoding="utf-8"))
            for paper in ledger["papers"].values():
                paper["reading"] = {
                    "status": "failed",
                    "understanding_summary": None,
                    "methods": [],
                    "experimental_setup": {
                        "datasets_samples": [],
                        "protocols": [],
                        "baselines_controls": [],
                        "metrics": [],
                        "hardware_software": [],
                    },
                    "key_claims": [],
                    "limitations": [],
                    "artifacts": {
                        "code": {"reported": None, "items": []},
                        "data": {"reported": None, "items": []},
                        "model": {"reported": None, "items": []},
                        "project": {"reported": None, "items": []},
                        "supplement": {"reported": None, "items": []},
                    },
                    "credibility": {
                        "score": None,
                        "assessment_confidence": None,
                        "rationale": None,
                        "strengths": [],
                        "concerns": [],
                    },
                    "evidence_locators": [],
                    "notes": [f"{reader_status}: Reader flagged {reader_status}."],
                }
            path.write_text(json.dumps(ledger), encoding="utf-8")
            return result

    final = copy.deepcopy(PROTOTYPE_FINAL)
    final["completion"] = "limited"
    final["limitations"] = [f"Reader flagged {reader_status}."]
    final["workflow"]["reader_assignments"][0]["status"] = reader_status
    adapter = _bind_acquisition(
        CodexDeepFetchAdapter(tmp_path / reader_status, process_runner=FailedReaderStatusRunner(final)),
        RecordingAcquisitionClient(tmp_path / f"acq-{reader_status}"),
    )
    res = _execute(adapter)
    assert res.completion == "limited"


def test_manual_deepfetch_accepted_material_reader_routes_within_quest_scope():
    from types import SimpleNamespace
    from meta_research.accepted_materials import DeepFetchAcceptedMaterials
    from meta_research.owners.common import OwnerConflict
    from meta_research.research_content import research_content_operations
    from meta_research.semantic_mcp import SemanticCallContext, SemanticMcpError

    binding = {
        "asset_ref": "asset-manual-1",
        "version_ref": "av-manual-1",
        "content_hash": "a" * 64,
        "manifest_hash": "b" * 64,
        "receipt": {"receipt_ref": "rcpt-1"},
    }

    class FakeAsset:
        asset_ref = binding["asset_ref"]
        version_ref = binding["version_ref"]
        content_hash = binding["content_hash"]
        manifest_hash = binding["manifest_hash"]
        receipt = binding["receipt"]

        def as_binding(self):
            return SimpleNamespace(as_dict=lambda: dict(binding))

    class FakeAgentRuntime:
        def __init__(self, quest_ref):
            self.quest_ref = quest_ref

        def verify_root_agent_runtime_scope(self, **_kwargs):
            return {"quest_ref": self.quest_ref}

        def query_deepfetch_run_by_ref(self, _run_ref):
            return SimpleNamespace(request_ref="df-req-manual-1")

    class FakeHuman:
        def __init__(self, *, kind="manual_question_creation", quest_ref="quest-1"):
            self.kind = kind
            self.quest_ref = quest_ref

        def query_deepfetch_request(self, _req_ref):
            return SimpleNamespace(
                request_ref="df-req-manual-1",
                creation_context_kind=self.kind,
                quest_ref=self.quest_ref,
                accepted_material_bindings=(binding,),
            )

    class FakeMemory:
        def query_asset_version(self, version_ref):
            return FakeAsset() if version_ref == binding["version_ref"] else None

        def verify_asset_binding(self, **_kwargs):
            return None

        def read_asset_content_page(self, version_ref, **_kwargs):
            return {"version_ref": version_ref, "content": "manual-material-page", "next_offset": None}

    class FakeGraph:
        def query_asset_roles(self, **_kwargs):
            return ()

    ctx = SemanticCallContext("run-1", "att-1", "sess-1", "fence-1", "h" * 64, "deepfetch", "primary", "research_memory.content.read")
    ops = research_content_operations(
        research_graph=FakeGraph(),
        research_memory=FakeMemory(),
        agent_runtime=FakeAgentRuntime("quest-1"),
        human_collaboration=FakeHuman(quest_ref="quest-1"),
    )
    read_op = next(op for op in ops if op.semantic_operation_id == "research_memory.content.read")
    page = read_op.handler(ctx, {"source_ref": "av-manual-1", "version_ref": "av-manual-1"})
    assert page["content"] == "manual-material-page"

    # Wrong quest_ref on manual DeepFetch must still fail closed.
    wrong_quest_ops = research_content_operations(
        research_graph=FakeGraph(),
        research_memory=FakeMemory(),
        agent_runtime=FakeAgentRuntime("quest-other"),
        human_collaboration=FakeHuman(quest_ref="quest-1"),
    )
    wrong_read_op = next(op for op in wrong_quest_ops if op.semantic_operation_id == "research_memory.content.read")
    with pytest.raises(SemanticMcpError) as exc_info:
        wrong_read_op.handler(ctx, {"source_ref": "av-manual-1", "version_ref": "av-manual-1"})
    assert exc_info.value.code == "content_quest_scope_required"

    # Direct pre-Quest read() still rejects in-Quest calls.
    materials = DeepFetchAcceptedMaterials(FakeAgentRuntime("quest-1"), FakeHuman(quest_ref="quest-1"), FakeMemory())
    with pytest.raises(OwnerConflict, match="content_quest_scope_required"):
        materials.read(ctx, {"source_ref": "av-manual-1", "version_ref": "av-manual-1"})
