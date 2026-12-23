import base64
import json

import pytest
from fastapi.testclient import TestClient

from meta_research.acquisition import AcquisitionBatchRequest, AcquisitionPaper
from meta_research.semantic_mcp import SemanticCallContext
from meta_research.web import create_app
from test_public_acquisition_session import RecordingAcquisitionProvider
from test_public_plan_stage import _confirm_direct_quest
from test_root_workspace import _native_file
from test_root_workspace import _make, _external_context, _channel, _call, _accepted
from test_dataset_effect_scope_recovery import _scope
from test_root_human_request_lifecycle import _open_arguments


def _reply_batch():
    return AcquisitionBatchRequest(request_id="reply-work", route_policy="oa_first_then_institution",
        papers=(AcquisitionPaper(paper_id="paper:reply-material", title="Field observation",
            doi=None, arxiv_id=None, source_urls=()),))


class _ReplyAcquisitionProvider(RecordingAcquisitionProvider):
    def __init__(self, runtime, kind="offline_action"):
        super().__init__()
        self.runtime, self.kind = runtime, kind

    def acquire(self, request):
        self.scope = request.root_runtime_scope
        scope = self.scope
        self.context = SemanticCallContext(scope["run_ref"], scope["attempt_ref"], scope["root_session_ref"],
            scope["fence_ref"], scope["runtime_binding_hash"], "acquisition", "batch", "human_request.open")
        self.opened = _accepted(_call(self.runtime, _channel(self.runtime, self.context), "human_request.open",
            **_open_arguments("reply-observations", self.kind)))
        return super().acquire(request)

    def reconcile(self, request):
        # The original request has been answered; resolve this same batch.
        return super().acquire(request)


def _open(runtime, kind="offline_action"):
    quest_ref = _confirm_direct_quest(runtime)["quest_ref"]
    quest = runtime.owners.research_graph.query_quest_by_ref(quest_ref)
    companion = _external_context(_scope(runtime, quest_ref=quest_ref,
        run_ref="reply-companion", root_ref="reply-companion-root"))
    denied = _call(runtime, _channel(runtime, companion), "human_request.open",
        **_open_arguments("companion-cannot-open", kind))
    assert denied["structuredContent"]["code"] == "capability_unavailable"
    provider = _ReplyAcquisitionProvider(runtime, kind)
    owner = runtime.owners.agent_runtime
    session = owner.prepare_acquisition_session(initialization_id=quest.initialization_id,
        draft_revision=quest.draft_revision,
        config={key: quest.draft["literature"][key] for key in ("mode", "library_entry_url")},
        provider=provider)
    assert session.status == "ready"
    owner.bind_acquisition_session_to_quest(quest.initialization_id, quest_ref)
    owner.acquire_literature(session.session_ref, _reply_batch(), provider)
    assert provider.scope["run_ref"] == "reply-work"
    assert provider.scope["root_session_ref"] == session.session_ref
    return provider.scope, provider.context, provider.opened


def _complete_receiving_batch(runtime, scope):
    owner = runtime.owners.agent_runtime
    result = owner.acquire_literature(scope["root_session_ref"], _reply_batch(), _ReplyAcquisitionProvider(runtime))
    assert result.request_id == scope["run_ref"]
    assert result.session_ref == scope["root_session_ref"]
    assert result.status == "missing"
    assert owner.query_managed_run(scope["run_ref"])["status"] == "completed"


def _login(client, runtime):
    token = runtime.authentication.issue_bootstrap_token()
    result = client.post("/auth/bootstrap", json={"token": token},
                         headers={"Origin": "http://testserver"})
    assert result.status_code == 200
    return {"Origin": "http://testserver", "Idempotency-Key": "reply-submit",
            "X-CSRF-Token": result.json()["csrf_token"]}


def test_explicit_upload_and_linked_directory_deliver_exact_original_root_without_rm(tmp_path):
    runtime = _make(tmp_path / "runtime")
    try:
        scope, context, opened = _open(runtime)
        other = _external_context(_scope(runtime, run_ref="other-work", root_ref="other-root"))
        other_location = runtime.root_workspaces.bind_runtime(other).location
        original = tmp_path / "observations"
        original.mkdir()
        (original / "raw.txt").write_text("Original host observations.")
        before = runtime.owners.research_memory.query_snapshot()
        body = {"decision": "provided", "facts": {"temperature": 17},
                "note": "Exact reply. Read the uploaded folder and host originals.",
                "materials": [{"kind": "upload", "relative_path": "folder/run.csv",
                               "media_type": "text/csv", "content_base64": base64.b64encode(b"x,y\n1,7\n").decode()},
                              {"kind": "linked_local", "locator": str(original),
                               "description": "Raw observations in place."}]}
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control-key")) as client:
            headers = _login(client, runtime)
            result = client.post(f"/api/v1/human-requests/{opened['request_ref']}/responses", headers=headers, json=body)
            assert result.status_code == 201, result.text
            response = result.json()
            delivery = response["delivery"]
            assert (delivery["human_request_ref"], delivery["root_session_ref"], delivery["work_ref"], delivery["cycle_ref"]) == (opened["request_ref"], scope["root_session_ref"], scope["root_session_ref"], None)
            assert delivery["linked_locators"] == [{"kind": "linked_local", "locator": str(original), "description": "Raw observations in place.", "observed_kind": "directory"}]
            assert client.post(f"/api/v1/human-requests/{opened['request_ref']}/responses", headers=headers, json=body).json() == response
            body["note"] = "Changed after lost ACK."
            assert client.post(f"/api/v1/human-requests/{opened['request_ref']}/responses", headers=headers, json=body).status_code == 409
        file = delivery["reply_file"]
        envelope = json.loads(_native_file(runtime, context, file).read_bytes())
        assert envelope["note"] == "Exact reply. Read the uploaded folder and host originals."
        assert envelope["facts"] == {"temperature": 17}
        upload = delivery["uploaded_files"][0]
        assert _native_file(runtime, context, upload).read_text() == "x,y\n1,7\n"
        request = runtime.owners.human_collaboration.query_human_request(opened["request_ref"])
        assert len(request["responses"]) == 1
        assert request["responses"][0]["delivery"] == delivery
        assert request["direct_waiters"][0]["status"] == "consumed"
        assert runtime.owners.research_memory.query_snapshot() == before
        assert (original / "raw.txt").read_text() == "Original host observations."
        assert list(other_location.directory.iterdir()) == []
    finally:
        runtime.close()


@pytest.mark.parametrize("change", ["relative_escape", "duplicate", "invalid_base64", "reserved_facts", "declined_material", "missing_link", "file_limit"])
def test_rejected_material_command_cannot_publish_or_release(tmp_path, change):
    runtime = _make(tmp_path / "runtime")
    try:
        scope, context, opened = _open(runtime)
        before = runtime.owners.research_memory.query_snapshot()
        upload = {"kind": "upload", "relative_path": "original.txt", "media_type": "text/plain", "content_base64": "ZXhhY3Q="}
        body = {"decision": "provided", "facts": {}, "note": "Read exact observations.", "materials": [upload]}
        if change == "relative_escape": upload["relative_path"] = "../escaped.txt"
        if change == "duplicate": body["materials"].append(dict(upload))
        if change == "invalid_base64": upload["content_base64"] = "not base64!"
        if change == "reserved_facts": body["facts"] = {"delivery_ref": "foreign-delivery"}
        if change == "declined_material": body["decision"] = "declined"
        if change == "missing_link": body["materials"] = [{"kind": "linked_local", "locator": str(tmp_path / "missing"), "description": "Missing host source."}]
        if change == "file_limit": body["materials"] = [{**upload, "relative_path": f"{index}.txt"} for index in range(100)]
        with TestClient(create_app(runtime, base_url="http://testserver", control_key="control-key")) as client:
            response = client.post(f"/api/v1/human-requests/{opened['request_ref']}/responses", headers=_login(client, runtime), json=body)
            assert response.status_code in (409, 422), response.text
        request = runtime.owners.human_collaboration.query_human_request(opened["request_ref"])
        assert request["status"] == "open"
        assert request["responses"] == []
        assert request["direct_waiters"][0]["status"] == "blocked"
        assert runtime.owners.research_memory.query_snapshot() == before
    finally:
        runtime.close()


@pytest.mark.parametrize("boundary", ["before_publication", "after_publication", "after_commit"])
def test_pending_reply_is_private_and_crash_recovery_resumes_library_material(tmp_path, monkeypatch, boundary):
    from meta_research.human_reply import ProvidedReply, Upload
    from meta_research.owners.common import OwnerConflict
    from sqlalchemy import text

    class ProcessCrash(BaseException):
        pass

    path = tmp_path / "runtime"
    runtime = _make(path)
    scope, context, opened = _open(runtime, "library_reconnect")
    reply = ProvidedReply("Read this working file.", {"route": "provided_material"},
                          (Upload("paper.txt", "text/plain", b"Exact lawful fulltext.\n"),))
    before = runtime.owners.research_memory.query_snapshot()
    original = runtime.root_workspaces.deliver
    reconcile = runtime.owners.human_collaboration._reconcile_issuing_owner_human_request

    def interrupt_publication(*args, **kwargs):
        if boundary == "before_publication":
            raise ProcessCrash()
        original(*args, **kwargs)
        raise ProcessCrash()

    def interrupt_reconcile(*args, **kwargs):
        raise ProcessCrash()

    if boundary == "after_commit":
        monkeypatch.setattr(runtime.owners.human_collaboration, "_reconcile_issuing_owner_human_request", interrupt_reconcile)
    else:
        monkeypatch.setattr(runtime.root_workspaces, "deliver", interrupt_publication)
    with pytest.raises(ProcessCrash):
        runtime.owners.human_collaboration.respond_to_human_request(opened["request_ref"], reply=reply, idempotency_key="crash-submit")
    request = runtime.owners.human_collaboration.query_human_request(opened["request_ref"])
    assert request["status"] == "open"
    assert request["direct_waiters"][0]["status"] == "blocked"
    if boundary != "after_commit":
        assert request["responses"] == []
        with runtime._database.read() as connection:
            row = connection.execute(text("SELECT response_ref FROM hc_reply_deliveries")).one()
        with pytest.raises(OwnerConflict, match="human_response_receipt_invalid"):
            runtime.owners.human_collaboration._fact_verifier.verify_human_response(
                request_ref=opened["request_ref"], response_ref=row.response_ref)
    monkeypatch.setattr(runtime.root_workspaces, "deliver", original)
    monkeypatch.setattr(runtime.owners.human_collaboration, "_reconcile_issuing_owner_human_request", reconcile)
    runtime.close()
    runtime = _make(path)
    try:
        recovered = runtime.owners.human_collaboration.query_human_request(opened["request_ref"])
        assert recovered["status"] == "satisfied"
        assert recovered["direct_waiters"][0]["status"] == "consumed"
        assert len(recovered["responses"]) == 1
        recovered_reader = recovered["responses"][0]["delivery"]["uploaded_files"][0]
        assert _native_file(runtime, context, recovered_reader).read_text() == "Exact lawful fulltext.\n"
        response = runtime.owners.human_collaboration.respond_to_human_request(opened["request_ref"], reply=reply, idempotency_key="crash-submit")
        request = runtime.owners.human_collaboration.query_human_request(opened["request_ref"])
        assert request["status"] == "satisfied"
        assert request["direct_waiters"][0]["status"] == "consumed"
        assert len(request["responses"]) == 1
        reconciled = _accepted(_call(runtime, _channel(runtime, context), "effects.reconcile",
                                    operation_id="human_request.open", effect_id="reply-observations"))
        assert reconciled["resolution"]["delivery"] == response["delivery"]
        assert reconciled["resolution"]["reason_code"] == "workspace_material_delivery_verified"
        exact = _accepted(_call(runtime, _channel(runtime, context), "human_interaction.read",
                               request_ref=opened["request_ref"], response_ref=response["response_ref"], byte_limit=16384))
        projected_delivery = json.loads(exact["text"])["response"]["delivery"]
        assert "sha256" not in projected_delivery["reply_file"]
        assert projected_delivery["reply_file"] == {
            k: v for k, v in response["delivery"]["reply_file"].items() if k != "sha256"
        }
        assert all("sha256" not in item for item in projected_delivery["uploaded_files"])
        assert projected_delivery["uploaded_files"] == [
            {k: v for k, v in item.items() if k != "sha256"}
            for item in response["delivery"]["uploaded_files"]
        ]
        assert projected_delivery["work_materials"] == [{"reference_ref": "M1", "material_key": "M1"}]
        assert "root_session_ref" not in projected_delivery
        assert "cycle_ref" not in projected_delivery
        assert _native_file(runtime, context, response["delivery"]["uploaded_files"][0]).read_text() == "Exact lawful fulltext.\n"
        assert response["delivery"]["root_session_ref"] == scope["root_session_ref"]
        assert runtime.owners.research_memory.query_snapshot() == before
    finally:
        runtime.close()
