import json
from io import BytesIO

import pytest

from meta_research.companion_writing import WritingRequest, writing_message
from meta_research.errors import ContractViolation, InfrastructureFailure, ProtocolViolation
from meta_research.writing_content import generate
from meta_research.owners.common import OwnerConflict
from meta_research.root_capabilities import root_operation_catalog
from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS


def test_writing_preserves_free_requirements_and_uses_ordinary_assistant():
    task = WritingRequest(document_type="paper", include_presentation=True,
        task_scope="revision", requirements="保留负结果，只改讨论；PPT 也更新。",
        model={"kind": "configured_api", "config_ref": "my-model"}, output_directory="drafts/revision")
    message = writing_message(task, "只修改选定版本", None)
    assert "保留负结果，只改讨论；PPT 也更新。" in message
    assert '"include_presentation": true' in message
    assert '"task_scope": "revision"' in message
    assert '"config_ref": "my-model"' in message
    assert "writing-report/SKILL.md" in message
    assert "不向 Cycle 派工" in message
    assert "研究内显式选择时传 config_ref 或完整 model 对象" not in message


@pytest.mark.parametrize("directory", ["../escape", "/tmp/escape", "C:/outside", ".creation-context", "dir/../outside"])
def test_output_directory_stays_in_assistant_workspace(directory):
    with pytest.raises(ValueError):
        WritingRequest(requirements="draft", output_directory=directory)


def test_missing_selected_template_fails_before_queuing():
    class Memory:
        def query_asset_version(self, ref):
            return None
    task = WritingRequest(requirements="Use selected template", materials=[{
        "version_ref": "missing-version", "content_hash": "a" * 64, "role": "document_template"}])
    with pytest.raises(OwnerConflict, match="writing_material_version_unavailable"):
        writing_message(task, task.requirements, Memory())


def test_selected_model_receives_only_explicit_material_and_never_falls_back(tmp_path):
    config = tmp_path / "private.json"
    config.write_text(json.dumps({"selected": {"endpoint": "https://model.example/v1/chat/completions",
        "model": "chosen-model", "api_key_env": "PRIVATE_MODEL_KEY"}}))
    env = {"META_RESEARCH_CONTENT_MODELS": str(config), "PRIVATE_MODEL_KEY": "private-test-key"}
    calls = []
    def provider(request, timeout):
        calls.append(request)
        return BytesIO(json.dumps({"choices": [{"message": {"content": "Revised selected paragraph."}}]}).encode())
    request = {"messages": [{"role": "user", "content": "Only selected paragraph and evidence."}]}
    assert generate("selected", request, environment=env, opener=provider) == "Revised selected paragraph."
    payload = json.loads(calls[0].data)
    assert payload == {"model": "chosen-model", **request}
    assert "private-test-key" not in calls[0].data.decode()
    assert calls[0].get_header("Authorization") == "Bearer private-test-key"
    def failed(request, timeout):
        calls.append(request)
        raise OSError("provider unavailable")
    with pytest.raises(InfrastructureFailure) as caught:
        generate("selected", request, environment=env, opener=failed)
    assert caught.value.code == "provider.failed"
    assert "unreachable" in (caught.value.message or "")
    assert len(calls) == 2


def test_assistant_catalog_exposes_only_companion_grants_and_excludes_removed_ops():
    catalog = root_operation_catalog("companion", common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS)
    assert "research_memory.content.read" in catalog
    assert "assistant.content.generate" in catalog
    assert "research_graph.datasets.read" in catalog
    assert "research_workspace.materials.read" not in catalog
    assert "research_graph.datasets.register" not in catalog
    assert "research_memory.assets.intake" not in catalog
    assert "research_memory.assets.retire" not in catalog
    assert "research_graph.artifact_roles.adjust" not in catalog
    assert "agent_runtime.acquisition.request" not in catalog


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_configured_model_does_not_follow_redirects(tmp_path, status):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    received = []
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.headers.get("Authorization")))
            self.send_response(status)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/unconfigured")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            config = tmp_path / "private.json"
            config.write_text(json.dumps({"selected": {
                "endpoint": f"http://127.0.0.1:{server.server_port}/configured",
                "model": "chosen", "api_key_env": "PRIVATE_TEST_KEY"}}))
            with pytest.raises(ProtocolViolation) as caught:
                generate("selected", {"messages": [{"role": "user", "content": "selected"}]},
                    environment={"META_RESEARCH_CONTENT_MODELS": str(config),
                        "PRIVATE_TEST_KEY": "private-test-key"})
            assert caught.value.code == "protocol.invalid"
            assert caught.value.http_status == status
            assert "endpoint_redirect_rejected" in (caught.value.message or "")
            assert received == [("/configured", "Bearer private-test-key")]
        finally:
            server.shutdown()
            worker.join()


@pytest.fixture
def content_model_endpoint():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    state = {"calls": [], "status": 200}
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            state["calls"].append({"body": json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                "authorization": self.headers.get("Authorization")})
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"Selected model content."}}]}')

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions", state
        finally:
            server.shutdown()
            worker.join()


def test_configured_model_is_callable_through_the_actual_assistant_grant(tmp_path, monkeypatch, content_model_endpoint):
    from test_public_manual_question_lifecycle import _build_runtime, _accept_root_question
    from test_dataset_effect_scope_recovery import _scope
    from test_root_workspace import _channel, _external_context, _call, _accepted
    runtime = _build_runtime(tmp_path / "runtime")
    try:
        quest_ref, _ = _accept_root_question(runtime, "external-content")
        human = runtime.owners.human_collaboration
        turn = human.send_companion_message(
            "quest:" + quest_ref,
            "Write with configured model.",
            "configured-content-call",
            writing_request={"requirements": "Use configured model.", "model": {"kind": "configured_api", "config_ref": "selected"}},
        )
        scope = _scope(
            runtime,
            quest_ref=quest_ref,
            run_ref=turn["interaction_ref"],
            root_ref=human.query_companion("quest:" + quest_ref)["session_ref"],
        )
        channel = _channel(runtime, _external_context(scope))
        endpoint, provider = content_model_endpoint
        config = tmp_path / "content-models.json"
        config.write_text(json.dumps({"selected": {"endpoint": endpoint,
            "model": "explicit-model", "api_key_env": "CONTENT_TEST_KEY"}}))
        monkeypatch.setenv("META_RESEARCH_CONTENT_MODELS", str(config))
        monkeypatch.setenv("CONTENT_TEST_KEY", "test-private-key")
        messages = [{"role": "user", "content": "Selected evidence only."}]
        before = runtime.owners.research_graph.query_snapshot()
        reply = _accepted(_call(runtime, channel, "assistant.content.generate",
            config_ref="selected", messages=messages))
        assert reply == {"config_ref": "selected", "content": "Selected model content."}
        assert provider["calls"] == [{"body": {"model": "explicit-model", "messages": messages},
            "authorization": "Bearer test-private-key"}]
        assert runtime.owners.research_graph.query_snapshot() == before
        configured_models = config.read_text()
        config.write_text("{}")
        failure = _call(runtime, channel, "assistant.content.generate",
            config_ref="selected", messages=messages)
        assert failure["isError"] is True
        env_fail = failure["structuredContent"]
        assert env_fail["code"] == "capability.unavailable"
        assert env_fail["owner"] == "system"
        assert env_fail["effect_status"] == "not_applied"
        assert "details" not in env_fail and "correction" not in env_fail
        assert "configuration_unavailable" in env_fail["message"]
        assert "config_ref" in env_fail["message"]
        assert env_fail["message"] in failure["content"][0]["text"]
        assert len(provider["calls"]) == 1
        config.write_text(configured_models)
        restored = _accepted(_call(runtime, channel, "assistant.content.generate",
            config_ref="selected", messages=messages))
        assert restored["content"] == "Selected model content."
        assert len(provider["calls"]) == 2
        provider["status"] = 503
        unavailable = _call(runtime, channel, "assistant.content.generate",
            config_ref="selected", messages=messages)
        assert unavailable["isError"] is True
        env_503 = unavailable["structuredContent"]
        assert env_503["code"] == "provider.failed"
        assert env_503["owner"] == "system"
        assert env_503["effect_status"] == "not_applied"
        assert "details" not in env_503 and "correction" not in env_503
        assert "service_unavailable" in env_503["message"]
        assert env_503["message"] in unavailable["content"][0]["text"]
        assert len(provider["calls"]) == 3  # No silent model retry or fallback.
        assert "test-private-key" not in str(reply) + str(failure)
        assert "test-private-key" not in str(unavailable)
        provider["status"] = 200
        continued = _accepted(_call(runtime, channel, "assistant.content.generate",
            config_ref="selected", messages=messages))
        assert continued["content"] == "Selected model content."
        assert len(provider["calls"]) == 4
        assert runtime.owners.research_graph.query_snapshot() == before
    finally:
        runtime.close()


def test_target_hides_content_generate_without_actual_credentials_and_preflight_details(tmp_path, monkeypatch):
    from meta_research.writing_credentials import WritingCredentials
    from meta_research.writing_content import content_model_operation
    from meta_research.semantic_mcp import SemanticCallContext, SemanticMcpGateway

    creds = WritingCredentials(tmp_path)
    assert creds.has_any_credentials() is False

    class FakeAgentRuntime:
        def verify_root_agent_runtime_scope(self, **_kwargs):
            return {"quest_ref": "q-1"}

    op = content_model_operation(FakeAgentRuntime(), credentials=creds)
    target_ctx = SemanticCallContext("r-1", "a-1", "s-1", "f-1", "h" * 64, "target", "primary", "assistant.content.generate")
    companion_ctx = SemanticCallContext("r-1", "a-1", "s-1", "f-1", "h" * 64, "companion", "primary", "assistant.content.generate")
    assert op.unavailable_reason(target_ctx) == "writing_model_unconfigured"
    assert op.unavailable_reason(companion_ctx) == "writing_model_unconfigured"

    # Corrupt credential file or another Quest's credential must NOT expose the tool to q-1.
    creds.root.mkdir(parents=True, exist_ok=True)
    (creds.root / ("writing-" + "0" * 32 + ".json")).write_text("{corrupt", encoding="utf-8")
    assert creds.has_any_credentials(quest_ref="q-1") is False
    assert op.unavailable_reason(target_ctx) == "writing_model_unconfigured"

    creds.save(quest_ref="q-other", endpoint="https://writer.example/v1/chat/completions", model="m1", api_key="k1")
    assert creds.has_any_credentials(quest_ref="q-1") is False
    assert op.unavailable_reason(target_ctx) == "writing_model_unconfigured"

    # Empty/invalid META_RESEARCH_CONTENT_MODELS file must NOT expose the tool.
    empty_models = tmp_path / "empty-models.json"
    empty_models.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("META_RESEARCH_CONTENT_MODELS", str(empty_models))
    assert op.unavailable_reason(target_ctx) == "writing_model_unconfigured"
    monkeypatch.delenv("META_RESEARCH_CONTENT_MODELS")

    creds.save(quest_ref="q-1", endpoint="https://writer.example/v1/chat/completions", model="m1", api_key="k1")
    assert creds.has_any_credentials(quest_ref="q-1") is True
    assert op.unavailable_reason(target_ctx) is None

    gateway = SemanticMcpGateway((op,))
    conn, _ = gateway.issue_channel(
        run_ref="r-1", attempt_ref="a-1", root_session_ref="s-1",
        fence_ref="f-1", capability_binding_hash="h" * 64,
        operation_ids=("assistant.content.generate",), root_kind="target", phase="primary",
    )
    status, resp = gateway.dispatch(conn.token, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "assistant.content.generate", "arguments": {"messages": [{"role": "user", "content": "hi"}]}},
    })
    assert status == 200 and resp["result"]["isError"] is True
    env_err = resp["result"]["structuredContent"]
    assert env_err["code"] == "input.invalid"
    assert env_err["owner"] == "agent"
    assert env_err["effect_status"] == "not_applied"
    assert env_err["path"] == "config_ref"
    assert "configuration_invalid" in env_err["message"]
    assert "details" not in env_err and "correction" not in env_err
