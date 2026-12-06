import base64
import copy
import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import text

from meta_research.companion import CodexCompanionAdapter
from meta_research.composition import build_production_runtime
from meta_research.creation_basis import (
    FirstQuestionSynthesisResult, InitializationUnderstandingResult, empty_understanding,
)
from meta_research.paths import prepare_data_root
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_content import read_content
from provider_supervisor_support import closed_tree_fixture
from meta_research.semantic_mcp import TOOL_DISCOVERY_OPERATION_IDS
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS
from test_creation_material_consumption import _call as _gateway_call, _value as _gateway_value
from test_public_first_question_deepfetch import (
    DeterministicDeepFetchProvider, HonestEmptyDeepFetchProvider, RecordingAcquisitionProvider,
    DeterministicProbe, _authenticate, _deepfetch_draft, _write_headers,
)
from test_public_quest_initialization import QUESTION, _confirmation_payload
from test_public_plan_stage import _DeterministicIdeaSkill
from test_root_workspace import _context, _channel, _call, _accepted


class PreparedBasisReadingDeepFetch(DeterministicDeepFetchProvider):
    def __init__(self, empty=False):
        super().__init__()
        self.empty = empty

    def execute(self, request):
        context = _context(request, "deepfetch")
        channel = _channel(self.runtime, context)
        binding = request.scope["creation_basis"]
        accepted = _accepted(_call(self.runtime, channel, "research_memory.creation_basis.read",
            basis_ref=binding["basis_ref"], expected_basis_hash=binding["basis_hash"], view="understanding", limit=16384))
        assert "Room improves" in json.dumps(accepted)
        rejected = _call(self.runtime, channel, "research_memory.creation_basis.read",
            basis_ref=binding["basis_ref"], expected_basis_hash="0" * 64, view="understanding")
        assert rejected["isError"]
        assert _count(self.runtime, "rg_questions") == 0
        self.requests.append(request)
        return HonestEmptyDeepFetchProvider().execute(request) if self.empty else self.result()


class ExistingWorkAdapter(CodexCompanionAdapter):
    external_model_calls = False

    def __init__(self, workspace=None):
        super().__init__(workspace or Path("/tmp/existing-work-adapter"), executable="/bin/bash")
        self.prepared_understanding = None
        self._synthesis_request = None

    def synthesize_first_question(self, request):
        self._synthesis_request = request
        try:
            return super().synthesize_first_question(request)
        finally:
            self._synthesis_request = None

    def bind_workspaces(self, workspaces):
        super().bind_workspaces(workspaces)
        self.workspaces = workspaces
        if str(self._workspace).startswith("/tmp/existing-work-adapter"):
            self._workspace = workspaces._hc._data_root_dir() / "existing-work-adapter"

    def _invoke(self, **arguments):
        work = self._creation_calls[arguments["job_ref"]]
        gateway = self.workspaces._creation_gateway
        class Connection:
            token = arguments["mcp_token"]
        if arguments["operation_name"] == "initialization-understanding":
            listing = _gateway_value(_gateway_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0]))
            understanding = empty_understanding()
            for reference in listing["references"]:
                ref = reference["reference_ref"]
                name = Path(reference["source"]["absolute_path"]).name
                entries = _gateway_value(_gateway_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[0], reference_ref=ref))["entries"]
                entry = entries[0]
                if name in {"notes.md", "results.csv"}:
                    page = _gateway_value(_gateway_call(gateway, Connection(), CREATION_MATERIAL_OPERATION_IDS[1],
                        reference_ref=ref, path=entry["path"], observation_ref=entry["observation"]["observation_ref"], max_bytes=65536))
                    citation = {"witness_ref": page["read_witness"]["witness_ref"], "location": f"{name} line 1"}
                    understanding["coverage"].append({"material_key": ref, "kind": "read", "read_ranges": [citation], "unread_description": ""})
                    understanding["selection"].append({
                        "source": {"kind": "original_file", "reference_ref": ref, "path": entry["path"],
                                   "observation_ref": entry["observation"]["observation_ref"]},
                        "custody": "managed", "reason": "Retain the key notes and measurements.",
                    })
                    if name == "notes.md":
                        self.notes_ref = ref
                        assert page["text"] == "Room improves; cold worsens. More field work remains.\n"
                        understanding["claims_and_conditions"] = [{"ref": "room-claim", "text": "Room improves and cold worsens.",
                            "kind": "reported_work", "conditions": ["Condition matters."], "sources": [citation]}]
                        understanding["unfinished_questions"] = [{"ref": "unfinished", "text": "Which condition changes the calibration effect?",
                            "kind": "agent_inference", "conditions": [], "sources": [citation]}]
                else:
                    understanding["coverage"].append({"material_key": ref, "kind": "unread",
                        "read_ranges": [], "unread_description": "Preserve this supplied source for later reading."})
            self.prepared_understanding = copy.deepcopy(understanding)
            return understanding, "test-native-parent", ""

        understanding = work.read_basis
        if understanding is None:
            basis = self.prepared_understanding
        else:
            basis_page = _gateway_value(_gateway_call(gateway, Connection(), "research_memory.creation_basis.read",
                basis_ref=work.read_basis["basis_ref"], expected_basis_hash=work.read_basis["basis_hash"],
                view="understanding", limit=65536))
            basis = json.loads(basis_page["text"])["understanding"]
        assert basis["claims_and_conditions"][0]["text"] == "Room improves and cold worsens."
        revision = None
        question = {**QUESTION, "title": "Continue condition-specific calibration", "background_context": "Room improves and cold worsens."}
        if work.read_literature is not None:
            raw_understanding = (
                self._synthesis_request.basis["understanding"]
                if self._synthesis_request is not None
                else self.prepared_understanding
            )
            revised = copy.deepcopy(raw_understanding)
            snap_ref = work.read_literature["snapshot_ref"]
            snap_page = _gateway_value(_gateway_call(gateway, Connection(), "research_memory.content.read",
                source_ref=snap_ref, version_ref=snap_ref, limit=65536))
            assert isinstance(snap_page["text"], str)
            empty = (
                self._synthesis_request.literature_snapshot["completion"] == "honest_empty"
                if self._synthesis_request is not None and self._synthesis_request.literature_snapshot is not None
                else "honest_empty" in snap_page["text"]
            )
            corrections = []
            if not empty:
                revised["claims_and_conditions"][0]["text"] = "A literature result qualifies the interpretation of the old condition difference."
                corrections = [{"prior_statement_ref": "room-claim", "disposition": "qualified",
                    "explanation": "Retain the measured room/cold difference while checking the literature boundary.",
                    "original_sources": [self.notes_ref], "literature_sources": [{"paper_id": "doi:10.1000/example.one", "locator": "loc-1"}]}]
                question["background_context"] = revised["claims_and_conditions"][0]["text"]
            revision = {"understanding": revised, "corrections": corrections,
                "search_assessment": "No usable papers were found within the search limits." if empty else "One read paper qualifies the interpretation. A second paper lacks full text."}
        return {"content": question, "revision": revision}, "test-native-parent", ""


class ReadingIdea(_DeterministicIdeaSkill):
    def generate_draft(self, request):
        context = _context(request, "idea")
        channel = _channel(self.runtime, context)
        basis = self.runtime.owners.research_memory.creation_bases.for_question(request.question_ref)
        chunks = []
        offset = 0
        while True:
            page = _accepted(_call(self.runtime, channel, "research_memory.creation_basis.read",
                basis_ref=basis["basis_ref"], expected_basis_hash=basis["basis_hash"], view="understanding", offset=offset, limit=8192))
            chunks.append(page["text"])
            if page["next_offset"] is None:
                break
            offset = page["next_offset"]
        basis_view = json.loads("".join(chunks))
        self.understanding = basis_view["understanding"]
        self.sources = basis_view["sources"]
        ref_paths = {
            source["material_key"]: source.get("relative_path", "")
            for source in basis["sources"]
            if source.get("binding") is None
        }
        csv = next(
            source for source in basis["sources"]
            if source.get("binding") is not None
            and ref_paths.get(source.get("source", {}).get("reference_ref"), "").endswith("results.csv")
        )
        self.csv = _accepted(_call(self.runtime, channel, "research_memory.content.read",
            source_ref=csv["binding"]["version_ref"], version_ref=csv["binding"]["version_ref"], offset=0, limit=65536))
        unselected = next(source for source in basis["sources"] if source.get("relative_path", "").endswith("raw.log"))
        self.log = _accepted(_call(self.runtime, channel, "research_memory.creation_basis.read", basis_ref=basis["basis_ref"],
            expected_basis_hash=basis["basis_hash"], view="source", material_key=unselected["material_key"], offset=0, limit=65536))
        return super().generate_draft(request)


def _count(runtime, table):
    with runtime._database.read() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


def _ready(runtime, client, headers, route):
    opened = client.post("/api/v1/quest-initializations", headers=_write_headers(headers, "open"), json={}).json()
    initialization = opened["initialization_id"]
    receiver = client.get(f"/api/v1/quest-initializations/{initialization}/material-receiver").json()
    files = [("project/notes.md", b"Room improves; cold worsens. More field work remains.\n"),
        ("project/data/results.csv", b"condition,mae\nroom,0.3\ncold,1.85\n"), ("project/raw.log", b"Unread device observation.\n")]
    payload = {"receiver": receiver, "selections": [], "description": "ordinary folder",
        "uploads": [{"relative_path": path, "media_type": "text/plain", "content_base64": base64.b64encode(body).decode()} for path, body in files]}
    response = client.post(f"/api/v1/quest-initializations/{initialization}/material-references", headers=_write_headers(headers, "deliver"), json=payload)
    assert response.status_code == 201, response.json()
    assert _count(runtime, "rm_asset_versions") == 0
    assert client.post(f"/api/v1/quest-initializations/{initialization}/material-references", headers=_write_headers(headers, "deliver"), json=payload).status_code == 201
    current_view = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert current_view["creation_basis"] is None
    assert len(current_view["work_materials"][0]["references"]) == 3
    probed = client.post(f"/api/v1/quest-initializations/{initialization}/compute-probe", headers=_write_headers(headers, "compute"), json={"selected_device_uuids": ["GPU-deepfetch-1"]}).json()
    draft = _deepfetch_draft(probed)
    draft["route"] = route
    saved = client.put(f"/api/v1/quest-initializations/{initialization}/draft", headers=_write_headers(headers, "draft"),
        json={"expected_draft_revision": probed["quest_draft"]["revision"], "expected_draft_hash": probed["quest_draft"]["hash"], "draft": draft})
    assert saved.status_code == 200, saved.json()
    view = saved.json()
    key = {"expected_draft_revision": view["quest_draft"]["revision"], "expected_draft_hash": view["quest_draft"]["hash"]}
    if route == "deepfetch":
        response = client.post(f"/api/v1/quest-initializations/{initialization}/acquisition-session", headers=_write_headers(headers, "acquisition"), json=key)
        assert response.status_code == 200, response.json()
    queued = client.post(f"/api/v1/quest-initializations/{initialization}/proposal-generations", headers=_write_headers(headers, "generate"), json=key)
    assert queued.status_code == 202, queued.json()
    if route == "deepfetch":
        assert runtime.deepfetch.process_once()
        researched = client.get(f"/api/v1/quest-initializations/{initialization}").json()
        assert researched["deepfetch"]["status"] == "succeeded", researched["deepfetch"]
        assert researched["creation_basis"]["kind"] == "prepared"
        assert _count(runtime, "rg_questions") == 0
    assert runtime.owners.human_collaboration.process_drafting_once()
    ready = client.get(f"/api/v1/quest-initializations/{initialization}").json()
    assert ready["proposal_generation"]["status"] == "succeeded", ready["proposal_generation"]
    assert _count(runtime, "rm_asset_versions") == 2
    return ready


@pytest.mark.parametrize("route,empty", [("direct", False), ("deepfetch", False), ("deepfetch", True)])
def test_existing_folder_is_read_selectively_then_confirmed_and_read_by_idea(tmp_path, route, empty):
    adapter = ExistingWorkAdapter()
    idea = ReadingIdea()
    provider = PreparedBasisReadingDeepFetch(empty)
    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"), proposal_drafter=adapter,
        host_compute_probe=DeterministicProbe(), deepfetch_provider=provider,
        acquisition_provider=RecordingAcquisitionProvider(), idea_skill_provider=idea)
    idea.runtime = runtime
    provider.runtime = runtime
    client, headers = _authenticate(runtime)
    try:
        ready = _ready(runtime, client, headers, route)
        basis = ready["creation_basis"]
        assert basis["kind"] == ("prepared" if route == "direct" else "literature_revised")
        if route == "deepfetch":
            assert provider.requests[0].scope["existing_work_retrieval"]["claims_and_conditions"][0]["text"] == "Room improves and cold worsens."
            assert basis["predecessor"]["basis_ref"] == provider.requests[0].scope["creation_basis"]["basis_ref"]
            assert basis["corrections"] == [] if empty else basis["corrections"][0]["disposition"] == "qualified"
        changed = {**ready["proposal"]["content"], "title": "Human edited continuation"}
        edit = client.put(f"/api/v1/quest-initializations/{ready['initialization_id']}/proposal", headers=_write_headers(headers, "edit"), json={
            "expected_draft_revision": ready["quest_draft"]["revision"], "expected_draft_hash": ready["quest_draft"]["hash"],
            "expected_proposal_ref": ready["proposal"]["ref"], "expected_proposal_hash": ready["proposal"]["hash"], "content": changed})
        assert edit.status_code == 200, edit.json()
        ready = edit.json()
        assert ready["creation_basis"]["basis_hash"] == basis["basis_hash"]
        confirmed = client.post(f"/api/v1/quest-initializations/{ready['initialization_id']}/confirmation", headers=_write_headers(headers, "confirm"), json=_confirmation_payload(ready))
        assert confirmed.status_code == 202, confirmed.json()
        for _ in range(20):
            runtime.owners.human_collaboration.reconcile_once()
            completed = client.get(f"/api/v1/quest-initializations/{ready['initialization_id']}").json()
            if completed["status"] == "completed":
                break
        assert completed["status"] == "completed", completed.get("recovery")
        memory = runtime.owners.research_memory
        exact = memory.creation_bases.for_question(completed["question_ref"], completed["quest_ref"])
        assert exact["basis_hash"] == basis["basis_hash"]
        assert _count(runtime, "ar_target_run_activations") == 0
        question = read_content(runtime.owners.research_graph, memory, quest_ref=completed["quest_ref"],
            source_ref=completed["question_ref"], version_ref=runtime.owners.research_graph.query_question(ready["initialization_id"]).content_ref)
        assert "Human edited continuation" in json.dumps(question)
        runtime.idea_stage.start("start-idea")
        for _ in range(6):
            runtime.idea_stage.process_once()
            if hasattr(idea, "csv"):
                break
        assert idea.csv["text"] == "condition,mae\nroom,0.3\ncold,1.85\n"
        assert idea.log["text"] == "Unread device observation.\n"
        assert "Room improves" in json.dumps(idea.understanding) if route == "direct" or empty else "qualifies" in json.dumps(idea.understanding)
    finally:
        client.close()
        runtime.close()


def test_workspace_path_capture_preserves_one_submission_and_rejects_unsafe_bytes(tmp_path):
    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"), proposal_drafter=ExistingWorkAdapter(tmp_path / "adapter"))
    client, headers = _authenticate(runtime)
    try:
        source = tmp_path / "project"
        (source / "nested").mkdir(parents=True)
        for index in range(101):
            (source / "nested" / f"{index}.txt").write_text(f"measurement {index}")
        opened = client.post("/api/v1/quest-initializations", headers=_write_headers(headers, "open-path"), json={}).json()
        endpoint = f"/api/v1/quest-initializations/{opened['initialization_id']}"
        receiver = client.get(endpoint + "/material-receiver").json()
        selection = runtime.root_workspaces.server_files.inspect(str(source), description="whole folder")
        payload = {"receiver": receiver, "selections": [selection], "description": "whole folder"}
        captured = client.post(endpoint + "/material-references", headers=_write_headers(headers, "capture-path"), json=payload)
        assert captured.status_code == 201, captured.json()
        receipt = captured.json()
        assert len(receipt["references"]) == 1
        assert receipt["references"][0]["source"]["kind"] == "directory"
        assert _count(runtime, "rm_asset_versions") == 0
        replay = client.post(endpoint + "/material-references", headers=_write_headers(headers, "capture-path"), json=payload)
        assert replay.status_code == 201 and replay.json()["submission_ref"] == receipt["submission_ref"]
        invalid = client.post(endpoint + "/material-references", headers=_write_headers(headers, "bad-content"), json={
            "receiver": receiver, "selections": [], "description": "bad",
            "uploads": [{"relative_path": "bad.txt", "media_type": "text/plain", "content_base64": "%%%"}]})
        assert invalid.status_code == 409 and invalid.json()["detail"]["code"] == "material_upload_invalid"
        unsafe = client.post(endpoint + "/material-references", headers=_write_headers(headers, "bad-path"), json={
            "receiver": receiver, "selections": [], "description": "unsafe",
            "uploads": [{"relative_path": "../escape.txt", "media_type": "text/plain", "content_base64": base64.b64encode(b"outside").decode()}]})
        assert unsafe.status_code == 409
        assert not (tmp_path / "escape.txt").exists()
    finally:
        client.close()
        runtime.close()


def test_literature_revision_updates_source_coverage_without_changing_the_prepared_basis(tmp_path):
    class ExpandedReadingAdapter(ExistingWorkAdapter):
        def synthesize_first_question(self, request):
            result = super().synthesize_first_question(request)
            sources = request.basis["material_references"]["references"]
            raw = next(item for item in sources if Path(item["source"]["absolute_path"]).name == "raw.log")
            coverage = {"material_key": raw["reference_ref"], "kind": "read", "read_ranges": [{
                "witness_ref": raw["reference_ref"],
                "location": "raw.log line 1"}], "unread_description": ""}
            result.revision["understanding"]["coverage"] = [
                coverage if item["material_key"] == raw["reference_ref"] else item
                for item in result.revision["understanding"]["coverage"]]
            return result

    provider = PreparedBasisReadingDeepFetch()
    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"), proposal_drafter=ExpandedReadingAdapter(tmp_path / "adapter"),
        host_compute_probe=DeterministicProbe(), deepfetch_provider=provider, acquisition_provider=RecordingAcquisitionProvider())
    provider.runtime = runtime
    client, headers = _authenticate(runtime)
    try:
        ready = _ready(runtime, client, headers, "deepfetch")
        memory = runtime.owners.research_memory.creation_bases
        revised = memory.query(ready["creation_basis"]["basis_ref"], ready["creation_basis"]["basis_hash"])
        prepared = memory.query(revised["predecessor"]["basis_ref"], revised["predecessor"]["basis_hash"])
        before = {source["material_key"]: source for source in prepared["sources"]}
        coverage = {item["material_key"]: item for item in revised["understanding"]["coverage"]}
        for source in revised["sources"]:
            if source["material_key"] in coverage:
                assert source["coverage"] == coverage[source["material_key"]]
            assert {key: value for key, value in source.items() if key != "coverage"} == {
                key: value for key, value in before[source["material_key"]].items() if key != "coverage"}
        raw = next(source for source in revised["sources"] if source.get("relative_path", "").endswith("raw.log"))
        assert raw["coverage"]["kind"] == "read"
        assert before[raw["material_key"]]["coverage"]["kind"] == "unread"
        assert revised["basis_hash"] != prepared["basis_hash"]
        assert memory.query(prepared["basis_ref"], prepared["basis_hash"]) == prepared
        projected_raw = next(source for source in memory.source_views(revised) if source["material_key"] == raw["material_key"])
        assert projected_raw["coverage"] == {
            **coverage[raw["material_key"]],
            "read_ranges": [
                memory.citation_view(revised, item)
                for item in coverage[raw["material_key"]]["read_ranges"]
            ],
        }
    finally:
        client.close()
        runtime.close()


def test_material_aggregate_limit_is_checked_before_reading_or_decoding_the_next_file(tmp_path, monkeypatch):
    from meta_research import work_materials
    monkeypatch.setattr(work_materials, "MaterialSubmission", work_materials.MaterialSubmission)
    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"), proposal_drafter=ExistingWorkAdapter(tmp_path / "adapter"))
    client, headers = _authenticate(runtime)
    try:
        opened = client.post("/api/v1/quest-initializations", headers=_write_headers(headers, "open-bounded"), json={}).json()
        receiver = client.get(f"/api/v1/quest-initializations/{opened['initialization_id']}/material-receiver").json()
        oversized = base64.b64encode(b"a" * (4 * 1024 * 1024 + 1)).decode()
        response = client.post(f"/api/v1/quest-initializations/{opened['initialization_id']}/material-references",
            headers=_write_headers(headers, "bounded-uploads"), json={
                "receiver": receiver, "selections": [], "description": "oversized",
                "uploads": [
                    {"relative_path": "01.bin", "media_type": "application/octet-stream", "content_base64": oversized},
                    {"relative_path": "02.bin", "media_type": "application/octet-stream", "content_base64": oversized},
                ]})
        assert response.status_code == 409, response.json()
        assert response.json()["detail"]["code"] == "material_upload_too_large"
        current = client.get(f"/api/v1/quest-initializations/{opened['initialization_id']}").json()
        assert current["quest_draft"] == opened["quest_draft"]
        assert _count(runtime, "rm_asset_versions") == 0
    finally:
        client.close()
        runtime.close()


def test_draft_change_keeps_generation_basis_distinct_from_explicit_human_review(tmp_path):
    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"), proposal_drafter=ExistingWorkAdapter(tmp_path / "adapter"), host_compute_probe=DeterministicProbe())
    client, headers = _authenticate(runtime)
    try:
        ready = _ready(runtime, client, headers, "direct")
        generated = ready["creation_basis"]
        assert generated["human_reviewed_draft"] is None
        changed = {**ready["quest_draft"]["value"], "goal": "Narrow the follow-up to cold conditions"}
        response = client.put(f"/api/v1/quest-initializations/{ready['initialization_id']}/draft", headers=_write_headers(headers, "change-goal"), json={
            "expected_draft_revision": ready["quest_draft"]["revision"], "expected_draft_hash": ready["quest_draft"]["hash"], "draft": changed})
        assert response.status_code == 200, response.json()
        stale = response.json()
        assert stale["proposal"]["status"] == "stale"
        assert stale["creation_basis"]["freshness"] == "stale"
        assert stale["creation_basis"]["basis_hash"] == generated["basis_hash"]
        edit = client.put(f"/api/v1/quest-initializations/{ready['initialization_id']}/proposal", headers=_write_headers(headers, "human-review"), json={
            "expected_draft_revision": stale["quest_draft"]["revision"], "expected_draft_hash": stale["quest_draft"]["hash"],
            "expected_proposal_ref": stale["proposal"]["ref"], "expected_proposal_hash": stale["proposal"]["hash"],
            "explicit_review": True, "content": {**stale["proposal"]["content"], "title": "Reviewed under the narrowed draft"}})
        assert edit.status_code == 200, edit.json()
        reviewed = edit.json()
        assert reviewed["proposal"]["status"] == "current"
        assert reviewed["creation_basis"]["freshness"] == "stale"
        assert reviewed["creation_basis"]["human_reviewed_draft"]["hash"] == reviewed["quest_draft"]["hash"]
        assert reviewed["creation_basis"]["draft"]["hash"] != reviewed["quest_draft"]["hash"]
        raw_source = next(source for source in generated["sources"] if source.get("relative_path", "").endswith("raw.log"))
        from meta_research.semantic_mcp import SemanticMcpError
        with pytest.raises((OwnerConflict, SemanticMcpError)):
            runtime.owners.research_memory.creation_bases.read_source(generated, raw_source["material_key"])
    finally:
        client.close()
        runtime.close()


@pytest.mark.parametrize("literature", [False, True])
def test_production_synthesis_prompt_and_spool_bind_actual_loaded_skill_and_fresh_child(tmp_path, literature):
    from meta_research.companion import CodexCompanionAdapter
    from meta_research.creation_basis import FirstQuestionSynthesisRequest, first_creation_instructions
    from test_quest_drafting_adapters import RecordingRunner
    revision = {"understanding": empty_understanding(), "corrections": [], "search_assessment": "Honest empty search preserves the prior."} if literature else None
    class JobRunner(RecordingRunner):
        def run_job(self, job_ref, argv, input_text, timeout, environment=None, **kwargs):
            completed = self(argv, input_text, timeout)
            completed.process_tree = closed_tree_fixture()
            return completed

    runner = JobRunner({"content": QUESTION, "revision": revision}, thread_id="persistent-parent")
    adapter = CodexCompanionAdapter(tmp_path / "transport", process_runner=runner)
    basis = {"basis_ref": "creation_basis_test", "basis_hash": "b" * 64, "kind": "prepared"}
    result = adapter.synthesize_first_question(FirstQuestionSynthesisRequest("init", 3, "a" * 64,
        {"goal": "Continue existing work"}, "first-generation", "creation-root", "persistent-parent", basis,
        {"relative_root": "sealed/cache", "context_hash": "c" * 64, "manifest": []}, {"snapshot_ref": "exact-empty"} if literature else None))
    assert result.adapter_kind == "codex_companion_root"
    assert result.companion_native_session_ref == "persistent-parent"
    assert result.proposal_fork_native_session_ref is None
    assert result.revision == revision
    argv, prompt, _ = runner.calls[0]
    assert "resume" in argv and "persistent-parent" in argv
    assert "spawn_agent" not in prompt
    assert first_creation_instructions()["bundle_hash"] in prompt
    assert "creation_basis_test" in prompt and "sealed/cache" in prompt
    schema = runner.schemas[0]
    assert set(schema["properties"]["content"]["properties"]) == set(QUESTION)
    assert schema["properties"]["revision"]["type"] == ("object" if literature else "null")
    spool = next((tmp_path / "transport" / "provider-operations").rglob("invocation.json"))
    assert "first-question-synthesis" in spool.read_text()


def test_production_deepfetch_prompt_loads_creation_basis_without_replacing_v4_workflow(tmp_path):
    from dataclasses import replace
    from meta_research.deepfetch import CodexDeepFetchAdapter, _deepfetch_skill_root, _deepfetch_skill_bundle_hash, canonical_hash
    from test_deepfetch_adapter import _request
    adapter = object.__new__(CodexDeepFetchAdapter)
    adapter._skill_root = _deepfetch_skill_root()
    adapter._workspace = tmp_path / "provider"
    scope = {"creation_basis": {"basis_ref": "precise-prior", "basis_hash": "a" * 64, "kind": "prepared"},
        "existing_work_retrieval": {"claims_and_conditions": [{"text": "Cold-condition result differs."}]}, "literature_mode": "oa_only"}
    request = replace(_request(), scope=scope, scope_hash=canonical_hash(scope),
        draft_revision=4, draft_hash="b" * 64, literature_access_mode="oa_only")
    prompt = adapter._initial_prompt(request, public_root=tmp_path / "public", private_root=tmp_path / "private")
    assert "precise-prior" in prompt and "Cold-condition result differs." in prompt
    assert "research_memory.creation_basis.read" in prompt
    assert all(value in prompt for value in ("## 2. 发现", "## 3. 维护台账并选择全文",
        "## 4. 并行获取和阅读", "Acquisition", "独立 Reader 负责全文科学阅读", "## 5. 综合并验证"))
    assert len(_deepfetch_skill_bundle_hash(adapter._skill_root)) == 64
    skill = (adapter._skill_root / "SKILL.md").read_text()
    assert "references/creation-basis.md" in skill
    assert (adapter._skill_root / "references/creation-basis.md").is_file()
