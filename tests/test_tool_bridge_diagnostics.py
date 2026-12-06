"""Resident host consumers retain diagnostics from real scoped Owner calls."""
from types import SimpleNamespace

import pytest

from meta_research.asset_lifecycle_operations import reconcile_asset_intake
from meta_research.research_content import research_content_operations
from meta_research.root_resident_mcp import RootResidentMcpChannels, RootResidentMcpError
from meta_research.semantic_mcp import SemanticMcpGateway, SemanticOperation
from test_public_bundle_stage import _bundle_runtime, _prepare_bundle_request
from test_research_datasets import _asset
from test_tool_contract_alignment import _channel, _call


def _resident(monkeypatch, gateway, channel, scope, operation):
    channels = RootResidentMcpChannels("bundle")
    channels.bind_authority(SimpleNamespace(dispatch_mcp=gateway.dispatch))
    # Acquisition/lifetime are outside this adapter seam; the bearer and Owner are real.
    monkeypatch.setattr(channels, "acquire", lambda **_: ("issued", channel))
    monkeypatch.setattr(channels, "release", lambda _: None)
    credentials = {key: scope[key] for key in (
        "run_ref", "attempt_ref", "root_session_ref", "fence_ref")}
    credentials.update(capability_binding_hash=scope["runtime_binding_hash"],
        phase="primary", job_ref=None, operation_id=operation)
    return channels, credentials


def test_resident_preserves_owner_rejection_and_continues_original_scope(monkeypatch, tmp_path):
    runtime = _bundle_runtime(tmp_path / "resident")
    try:
        _prepare_bundle_request(runtime)
        current = runtime.bundle_stage.query_current()
        request = runtime.owners.advancement_engine.query_bundle_stage_request(
            current["stage_run_request"]["cycle_ref"])
        assert runtime.bundle_stage.process_once()
        run = runtime.owners.agent_runtime.query_bundle_stage_run(request.request_ref)
        quest_ref = request.accepted_question.quest_ref
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        binding = _asset(runtime)
        graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest_ref,
            idempotency_key="protected-origin")
        scope = {key: getattr(run, key) for key in (
            "run_ref", "attempt_ref", "root_session_ref", "fence_ref", "runtime_binding_hash")}
        operations = (
            *research_content_operations(
                research_graph=graph,
                research_memory=memory,
                agent_runtime=runtime.owners.agent_runtime,
                human_collaboration=runtime.owners.human_collaboration,
            ),
            SemanticOperation(
                semantic_operation_id="effects.reconcile",
                owning_module="harness",
                description="Unified pure read-only effect reconciliation.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "operation_id": {"type": "string", "minLength": 1},
                        "effect_id": {"type": "string", "minLength": 1},
                    },
                    "required": ["operation_id", "effect_id"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object"},
                access_mode="reconcile",
                handler=lambda context, arguments: reconcile_asset_intake(
                    memory,
                    runtime.owners.agent_runtime,
                    context=context,
                    effect_id=str(arguments["effect_id"]),
                ),
            ),
        )
        gateway = SemanticMcpGateway(operations)
        channel = _channel(gateway, scope, root_kind="bundle")
        channels, credentials = _resident(monkeypatch, gateway, channel, scope,
            "research_memory.assets.intake")
        lifecycle = _call(gateway, channel, "research_memory.assets.lifecycle",
            {"version_ref": binding.version_ref})["structuredContent"]
        assert lifecycle["reference_revision"] >= 1
        arguments = {
            "effect_id": "original-intake-effect",
            "intake": {
                "source_kind": "local_path",
                "custody_mode": "managed",
                "display_name": "missing.txt",
                "source": {
                    "kind": "workspace",
                    "workspace_ref": "wrong-workspace",
                    "path": "missing.txt",
                },
            },
        }
        with pytest.raises(RootResidentMcpError) as caught:
            channels.call_operation(**credentials, arguments=arguments)
        assert caught.value.code == "workspace_not_visible"
        assert caught.value.details["correction"]
        credentials["operation_id"] = "effects.reconcile"
        assert channels.call_operation(**credentials, arguments={
            "operation_id": "research_memory.assets.intake",
            "effect_id": "original-intake-effect",
        }) == {"status": "not_found", "result": None}
        credentials["operation_id"] = "research_memory.content.read"
        assert channels.call_operation(**credentials, arguments={
            "source_ref": binding.version_ref, "version_ref": binding.version_ref})["text"]
    finally:
        runtime.close()



@pytest.mark.parametrize(("status", "payload", "code", "category"), [
    (401, {"error": {"code": "mcp_channel_authentication_required", "message": "secret-token"}},
     "mcp_channel_authentication_required", "authorization"),
    (200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "secret-token"}},
     "semantic_mcp_protocol_error", "host_contract"),
    (503, None, "semantic_mcp_unavailable", "temporarily_unavailable"),
    (503, {"error": {"code": -32000, "message": "secret-token"}},
     "semantic_mcp_unavailable", "temporarily_unavailable"),
    (200, {"error": {"code": -32603, "message": "secret-token"}},
     "semantic_mcp_protocol_error", "host_failure"),
    (200, {"result": {}}, "semantic_mcp_response_invalid", "host_contract"),
])
def test_resident_distinguishes_protocol_auth_and_unavailable(monkeypatch, status, payload, code, category):
    # Controlled transport faults, not a claim of a real provider failure.
    channels = RootResidentMcpChannels("deepfetch")
    channels.bind_authority(SimpleNamespace(dispatch_mcp=lambda *_: (status, payload)))
    monkeypatch.setattr(channels, "acquire", lambda **_: ("issued", SimpleNamespace(token="bearer")))
    monkeypatch.setattr(channels, "release", lambda _: None)
    with pytest.raises(RootResidentMcpError) as caught:
        channels.call_operation(run_ref="run", attempt_ref="attempt", root_session_ref="root",
            fence_ref="fence", capability_binding_hash="a" * 64, phase="primary", job_ref=None,
            operation_id="agent_runtime.acquisition.request", arguments={"effect_id": "original-effect"})
    assert caught.value.code == code
    assert caught.value.details["category"] == category
    assert caught.value.details["correction"]
    assert "secret-token" not in str(caught.value.details)
    if category == "host_contract":
        assert caught.value.details["operation_id"] == "agent_runtime.acquisition.request"
    if code == "semantic_mcp_protocol_error":
        assert caught.value.details["protocol_code"] == payload["error"]["code"]
    if category in {"host_failure", "temporarily_unavailable"}:
        assert caught.value.details["effect_id"] == "original-effect"
        assert caught.value.details["effect_state"] == "unknown"
        assert "reconcile" in caught.value.details["correction"]


def test_deepfetch_host_failure_diagnostics_survive_worker_and_restart(tmp_path):
    from meta_research.composition import build_production_runtime
    from meta_research.deepfetch import DeepFetchUnavailable
    from meta_research.paths import prepare_data_root
    from test_public_first_question_deepfetch import (
        DeterministicDeepFetchProvider, DeterministicProbe, RecordingAcquisitionProvider,
        _authenticate, _open_and_queue_deepfetch)
    from test_public_manual_question_lifecycle import DeterministicDraftingAdapter

    diagnostic = {"category": "host_contract", "message": "The host returned an invalid acquisition receipt.",
        "correction": "Repair the host response contract, then reconcile the original effect before resubmission.",
        "operation_id": "agent_runtime.acquisition.request", "effect_id": "original-acquisition",
        "effect_state": "unknown"}

    class HostReceiptFailure(DeterministicDeepFetchProvider):
        requires_verified_terminal_retry = True

        def execute(self, request):
            self.requests.append(request)
            raise DeepFetchUnavailable("semantic_mcp_response_invalid", details=diagnostic,
                native_session_ref="native-diagnostic-root")

    data_root = prepare_data_root(tmp_path / "durable-diagnostic")
    provider = HostReceiptFailure()

    def build():
        drafter = DeterministicDraftingAdapter()
        return build_production_runtime(data_root, proposal_drafter=drafter,
            intent_drafting_provider=drafter, deepfetch_provider=provider,
            host_compute_probe=DeterministicProbe(), acquisition_provider=RecordingAcquisitionProvider())

    runtime = build()
    client, headers = _authenticate(runtime)
    try:
        initialization, queued = _open_and_queue_deepfetch(client, headers, key_prefix="diagnostics")
        assert runtime.deepfetch.process_once()
        assert len(provider.requests) == 1
        failed = client.get(f"/api/v1/quest-initializations/{initialization}").json()
        run = failed["deepfetch"]["run"]
        assert run["failure"]["details"] == diagnostic
        assert failed["deepfetch"]["failure"] == run["failure"]
        assert run["failure"]["code"] == "semantic_mcp_response_invalid"
        assert run["provider_operation_retry_permitted"] is False
        assert run["native_session_ref"] == "native-diagnostic-root"
        assert not runtime.deepfetch.process_once()
    finally:
        client.close()
        runtime.close()
    restarted = build()
    client, _ = _authenticate(restarted)
    try:
        observed = client.get(f"/api/v1/quest-initializations/{initialization}").json()["deepfetch"]["run"]
        assert observed["run_ref"] == run["run_ref"]
        assert observed["attempt_ref"] == run["attempt_ref"]
        assert observed["failure"] == run["failure"]
        assert observed["provider_operation_retry_permitted"] is False
        assert not restarted.deepfetch.process_once()
        assert len(provider.requests) == 1
    finally:
        client.close()
        restarted.close()
