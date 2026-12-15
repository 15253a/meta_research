"""Targeted tests for Codex Fast service_tier (with /api/v1/preferences toggle) and 30s upstream reconnect retry."""
from __future__ import annotations

import importlib
import json
import os
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest

import meta_research.codex_runtime as codex_runtime
from meta_research.companion import CodexCompanionAdapter
from meta_research.deepfetch import CodexDeepFetchAdapter, _thread_id as deepfetch_thread_id
from meta_research.harness_adapters import CodexHarnessAdapter, HarnessInvocation
from meta_research.idea_skill import CodexIdeaSkillAdapter
import meta_research.native_codex_bridge as native_codex_bridge
from meta_research.native_codex_bridge import reconcile_native_operation
from meta_research.owners import agent_runtime as agent_runtime_owner
from meta_research.owners import agent_runtime_harness
from meta_research.owners.common import canonical_hash
from meta_research.provider_supervisor import (
    CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
    ensure_transport_key,
    read_transport_envelope,
    write_supervisor_request,
    write_transport_envelope,
)
from meta_research.quest_drafting import CodexDraftingAdapter, _CancellableProcessRunner
from meta_research.root_capabilities import root_capability_profile
from meta_research.root_resident_mcp import RootResidentMcpChannels
from meta_research.sealed_provider_operations import verify_native_session
from meta_research.web import (
    UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS,
    UPSTREAM_FAILURE_PARK_THRESHOLD,
    create_app,
)
from test_deepfetch_adapter import (
    PROTOTYPE_EMPTY_FINAL,
    ResidentRecordingRunner,
    _DeepFetchResidentMcpAuthority,
    _execute as execute_deepfetch,
    _request as deepfetch_request,
)
from test_public_research_asset_roles import _runtime as web_runtime


def _adjacent_pair(argv: list[str] | tuple[str, ...], first: str, second: str) -> bool:
    items = list(argv)
    return any(items[i] == first and items[i + 1] == second for i in range(len(items) - 1))


def _make_data_root_workspace(tmp_path: Path, *, name: str = "dr") -> tuple[Path, Path]:
    data_root = tmp_path / name
    workspace = data_root / "sub" / "ws"
    workspace.mkdir(parents=True)
    (data_root / "data-root.json").write_text(
        json.dumps({"schema_ref": "meta-research/data-root/v1"}),
        encoding="utf-8",
    )
    return data_root, workspace


class _StopAfterCapture(RuntimeError):
    pass


class _RecordingStopRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(
        self,
        argv: list[str],
        prompt: str,
        timeout: float | None,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        raise _StopAfterCapture("captured argv")


class _CaptureDurableRunner(_CancellableProcessRunner):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.durable_calls: list[tuple[str, list[str]]] = []

    def run_durable_job(
        self,
        job_ref: str,
        argv: list[str],
        prompt: str,
        timeout: float | None,
        stdout_path: Path,
        pid_path: Path,
        supervisor_request_path: Path,
        environment: dict[str, str] | None = None,
        stdout_max_bytes: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self.durable_calls.append((job_ref, list(argv)))
        raise _StopAfterCapture("captured durable argv")


class _CaptureDeepFetchRunner(_CaptureDurableRunner):
    """Satisfies turn-0 web_evidence_gate directly and stops on turn-1 durable launch."""

    def __call__(
        self,
        argv: list[str],
        prompt: str,
        timeout: float | None = None,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        schema_path = Path(argv[argv.index("--output-schema") + 1])
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        assert isinstance(schema, dict)
        result_path = Path(argv[argv.index("--output-last-message") + 1])
        result_path.write_text(json.dumps({"status": "web_evidence_ready"}), encoding="utf-8")
        events = [
            {"type": "thread.started", "thread_id": "native-df-gate"},
            {
                "type": "item.completed",
                "item": {
                    "id": "df-s1",
                    "type": "web_search",
                    "query": "test",
                    "action": {"type": "search"},
                },
            },
            {
                "type": "item.completed",
                "item": {
                    "id": "df-f1",
                    "type": "web_search",
                    "query": "https://example.org/p",
                    "action": {"type": "other"},
                },
            },
            {
                "type": "item.completed",
                "item": {
                    "id": "df-msg",
                    "type": "agent_message",
                    "text": json.dumps({"status": "web_evidence_ready"}),
                },
            },
            {"type": "turn.completed"},
        ]
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout="\n".join(json.dumps(e) for e in events) + "\n",
            stderr="",
        )


def test_codex_service_tier_defaults_preferences_and_env_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_root, ws = _make_data_root_workspace(tmp_path)
    monkeypatch.delenv("META_RESEARCH_CODEX_SERVICE_TIER", raising=False)
    try:
        importlib.reload(codex_runtime)
        assert codex_runtime.DEFAULT_CODEX_SERVICE_TIER == "fast"
        assert codex_runtime.SUPPORTED_CODEX_SERVICE_TIERS == (
            "fast",
            "priority",
            "ultrafast",
            "standard",
        )
        assert codex_runtime.CODEX_SERVICE_TIER == "fast"
        assert codex_runtime.read_codex_fast_mode(ws) is True
        assert codex_runtime.codex_service_tier_arguments(ws) == (
            "--config",
            'service_tier="fast"',
        )

        (data_root / "user-preferences.json").write_text(
            json.dumps({"output_language": "zh", "codex_fast_mode": False}),
            encoding="utf-8",
        )
        assert codex_runtime.read_codex_fast_mode(ws) is False
        assert codex_runtime.codex_service_tier_arguments(ws) == ()

        (data_root / "user-preferences.json").write_text(
            json.dumps({"output_language": "en", "codex_fast_mode": True}),
            encoding="utf-8",
        )
        assert codex_runtime.read_codex_fast_mode(ws) is True
        assert codex_runtime.codex_service_tier_arguments(ws) == (
            "--config",
            'service_tier="fast"',
        )

        monkeypatch.setenv("META_RESEARCH_CODEX_SERVICE_TIER", "priority")
        importlib.reload(codex_runtime)
        assert codex_runtime.CODEX_SERVICE_TIER == "priority"
        assert codex_runtime.codex_service_tier_arguments(ws) == (
            "--config",
            'service_tier="priority"',
        )
        (data_root / "user-preferences.json").write_text(
            json.dumps({"output_language": "en", "codex_fast_mode": False}),
            encoding="utf-8",
        )
        assert codex_runtime.codex_service_tier_arguments(ws) == ()

        monkeypatch.setenv("META_RESEARCH_CODEX_SERVICE_TIER", "standard")
        importlib.reload(codex_runtime)
        assert codex_runtime.CODEX_SERVICE_TIER == "standard"
        (data_root / "user-preferences.json").write_text(
            json.dumps({"output_language": "en", "codex_fast_mode": True}),
            encoding="utf-8",
        )
        assert codex_runtime.codex_service_tier_arguments(ws) == ()

        monkeypatch.setenv("META_RESEARCH_CODEX_SERVICE_TIER", "bogus")
        with pytest.raises(ValueError):
            importlib.reload(codex_runtime)
    finally:
        monkeypatch.delenv("META_RESEARCH_CODEX_SERVICE_TIER", raising=False)
        importlib.reload(codex_runtime)


def test_root_adapters_emit_service_tier_and_honor_toggle_while_drafting_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("META_RESEARCH_CODEX_SERVICE_TIER", raising=False)
    importlib.reload(codex_runtime)
    data_root, ws = _make_data_root_workspace(tmp_path)
    monkeypatch.setattr("meta_research.deepfetch.render_runtime_conditions", lambda *_a, **_k: "")
    # 1. Target Root Harness adapter
    target_adapter = CodexHarnessAdapter(ws / "target")
    invocation = HarnessInvocation(
        harness_family="codex",
        provider_operation_ref="op:tier:1",
        run_ref="run:tier:1",
        attempt_ref="att:tier:1",
        attempt_generation=1,
        root_session_ref="sess:tier:1",
        fence_ref="fence:tier:1",
        model_ref=codex_runtime.CODEX_MODEL_REF,
        prompt="hello",
        mcp_url="http://127.0.0.1:0/mcp",
        mcp_token="tok",
        root_kind="target",
        entry_path="initial",
        authorized_operation_ids=RootResidentMcpChannels("target").operation_ids,
    )
    target_digest_before = root_capability_profile("target").digest
    argv_target_on = target_adapter._argv(invocation)
    assert _adjacent_pair(argv_target_on, "--config", 'service_tier="fast"')
    assert _adjacent_pair(argv_target_on, "--enable", "multi_agent")

    # 2. Idea / Companion Root adapters (fast enabled)
    idea_runner_on = _RecordingStopRunner()
    idea_on = CodexIdeaSkillAdapter(ws / "idea-on", process_runner=idea_runner_on)
    with pytest.raises(_StopAfterCapture):
        idea_on._invoke(
            operation_name="primary",
            prompt="hello",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            native_session_ref=None,
            job_ref=None,
        )
    assert _adjacent_pair(idea_runner_on.calls[0], "--config", 'service_tier="fast"')

    comp_runner_on = _RecordingStopRunner()
    comp_on = CodexCompanionAdapter(ws / "comp-on", process_runner=comp_runner_on)
    with pytest.raises(_StopAfterCapture):
        comp_on._invoke(
            operation_name="primary",
            prompt="hello",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            native_session_ref=None,
            job_ref=None,
        )
    assert _adjacent_pair(comp_runner_on.calls[0], "--config", 'service_tier="fast"')

    # 3. DeepFetch adapter (gate _invoke_direct + turn-1 _durable_argv)
    df_runner_on = ResidentRecordingRunner(PROTOTYPE_EMPTY_FINAL)
    df_on = CodexDeepFetchAdapter(
        ws / "df-on",
        model_ref="gpt-test",
        process_runner=df_runner_on,
    )
    df_auth_on = _DeepFetchResidentMcpAuthority()
    df_on.bind_resident_mcp_authority(df_auth_on)
    df_on.configure_resident_mcp_endpoint("http://127.0.0.1:8766")
    execute_deepfetch(df_on)
    assert len(df_runner_on.calls) >= 1
    assert _adjacent_pair(df_runner_on.calls[0][0], "--config", 'service_tier="fast"')

    # 4. Toggle OFF via user-preferences.json
    (data_root / "user-preferences.json").write_text(
        json.dumps({"output_language": "zh", "codex_fast_mode": False}),
        encoding="utf-8",
    )
    assert root_capability_profile("target").digest == target_digest_before
    argv_target_off = target_adapter._argv(invocation)
    assert 'service_tier="fast"' not in argv_target_off
    assert _adjacent_pair(argv_target_off, "--enable", "multi_agent")

    idea_runner_off = _RecordingStopRunner()
    idea_off = CodexIdeaSkillAdapter(ws / "idea-off", process_runner=idea_runner_off)
    with pytest.raises(_StopAfterCapture):
        idea_off._invoke(
            operation_name="primary",
            prompt="hello",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            native_session_ref=None,
            job_ref=None,
        )
    assert 'service_tier="fast"' not in idea_runner_off.calls[0]

    comp_runner_off = _RecordingStopRunner()
    comp_off = CodexCompanionAdapter(ws / "comp-off", process_runner=comp_runner_off)
    with pytest.raises(_StopAfterCapture):
        comp_off._invoke(
            operation_name="primary",
            prompt="hello",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            native_session_ref=None,
            job_ref=None,
        )
    assert 'service_tier="fast"' not in comp_runner_off.calls[0]

    df_runner_off = ResidentRecordingRunner(PROTOTYPE_EMPTY_FINAL)
    df_off = CodexDeepFetchAdapter(
        ws / "df-off",
        model_ref="gpt-test",
        process_runner=df_runner_off,
    )
    df_auth_off = _DeepFetchResidentMcpAuthority()
    df_off.bind_resident_mcp_authority(df_auth_off)
    df_off.configure_resident_mcp_endpoint("http://127.0.0.1:8766")
    execute_deepfetch(df_off)
    assert 'service_tier="fast"' not in df_runner_off.calls[0][0]

    # 5. Drafting adapter must stay completely untouched even when fast mode is on
    (data_root / "user-preferences.json").write_text(
        json.dumps({"output_language": "zh", "codex_fast_mode": True}),
        encoding="utf-8",
    )
    drafting = CodexDraftingAdapter(ws / "drafting")
    drafting_argv = drafting._provider_argv(
        ws / "schema.json",
        ws / "result.json",
        native_session_ref=None,
        ephemeral=False,
    )
    assert not any("service_tier" in item for item in drafting_argv)


def test_preferences_api_supports_codex_fast_mode_and_partial_updates(
    tmp_path: Path,
) -> None:
    runtime = web_runtime(tmp_path / "prefs-runtime")
    base_url = "http://testserver"
    client = TestClient(
        create_app(runtime, base_url=base_url, control_key="isolated-test"),
        base_url=base_url,
    )
    try:
        auth = client.post(
            "/auth/bootstrap",
            headers={"Origin": base_url},
            json={"token": runtime.authentication.issue_bootstrap_token()},
        )
        assert auth.status_code == 200
        headers = {
            "Origin": base_url,
            "X-CSRF-Token": auth.json()["csrf_token"],
        }

        initial = client.get("/api/v1/preferences")
        assert initial.status_code == 200
        assert initial.json() == {"output_language": "zh", "codex_fast_mode": True}

        toggled_off = client.put(
            "/api/v1/preferences",
            headers=headers,
            json={"codex_fast_mode": False},
        )
        assert toggled_off.status_code == 200
        assert toggled_off.json() == {"output_language": "zh", "codex_fast_mode": False}
        assert client.get("/api/v1/preferences").json() == {
            "output_language": "zh",
            "codex_fast_mode": False,
        }

        lang_only = client.put(
            "/api/v1/preferences",
            headers=headers,
            json={"output_language": "en"},
        )
        assert lang_only.status_code == 200
        assert lang_only.json() == {"output_language": "en", "codex_fast_mode": False}
        assert client.get("/api/v1/preferences").json() == {
            "output_language": "en",
            "codex_fast_mode": False,
        }

        for invalid_payload in (
            {},
            {"codex_fast_mode": 1},
            {"codex_fast_mode": "true"},
            {"codex_fast_mode": True, "extra_field": 1},
            {"output_language": "fr"},
        ):
            bad = client.put("/api/v1/preferences", headers=headers, json=invalid_payload)
            assert bad.status_code == 422, (invalid_payload, bad.text)
    finally:
        client.close()
        runtime.close()


_APP_SERVER_SCRIPT = r'''
import json, sys, threading, time
from pathlib import Path

if '--version' in sys.argv:
    print('codex-cli 0.159.0')
    sys.exit(0)
if sys.argv[-2:] == ['features', 'list']:
    print('multi_agent stable true')
    sys.exit(0)

mode = Path(__file__).with_suffix('.mode').read_text().strip()
requests_log = Path(__file__).with_suffix('.requests')
turns_file = Path(__file__).with_suffix('.turns.json')
thread_id = 'native-root-reconnect'
write_lock = threading.Lock()
turn_counter = 0

def send(obj):
    with write_lock:
        print(json.dumps(obj), flush=True)

def save_turns(turns):
    turns_file.write_text(json.dumps(turns), encoding='utf-8')

def load_turns():
    if not turns_file.exists():
        return []
    return json.loads(turns_file.read_text(encoding='utf-8'))

def active_tool_turn(client_id, prompt_text):
    tid = 'turn-1'
    send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'inProgress'}}})
    send({'method': 'item/started', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'cmd-1', 'type': 'commandExecution', 'command': 'sleep 0.3'}}})
    send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': tid, 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
    time.sleep(0.32)
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'cmd-1', 'type': 'commandExecution', 'command': 'sleep 0.3', 'exitCode': 0, 'status': 'completed'}}})
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'final-1', 'type': 'agentMessage', 'text': '{"ok":true}'}}})
    send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'completed'}}})

def fast_recover_turn(client_id, prompt_text):
    tid = 'turn-1'
    send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'inProgress'}}})
    send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': tid, 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
    time.sleep(0.05)
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'reason-1', 'type': 'reasoning', 'text': 'recovered'}}})
    time.sleep(0.25)
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'final-1', 'type': 'agentMessage', 'text': '{"ok":true}'}}})
    send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'completed'}}})

for line in sys.stdin:
    msg = json.loads(line)
    with requests_log.open('a', encoding='utf-8') as f:
        f.write(json.dumps(msg) + '\n')
    method = msg.get('method')
    params = msg.get('params', {})
    if method == 'initialized':
        continue
    if method == 'initialize':
        send({'id': msg['id'], 'result': {}})
    elif method in ('thread/start', 'thread/resume'):
        thread_id = params.get('threadId', thread_id)
        send({'id': msg['id'], 'result': {'thread': {'id': thread_id}}})
    elif method == 'turn/start':
        turn_counter += 1
        tid = f'turn-{turn_counter}'
        send({'id': msg['id'], 'result': {'turn': {'id': tid, 'status': 'inProgress'}}})
        client_id = params.get('clientUserMessageId', '')
        inp = params.get('input', [])
        if mode == 'reconnect_ok':
            send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'inProgress'}}})
            if turn_counter == 1:
                turns = load_turns()
                turns.append({'id': tid, 'status': 'interrupted', 'error': {'message': 'interrupted'}, 'items': [
                    {'id': 'in-1', 'type': 'userMessage', 'clientId': client_id, 'content': inp}
                ]})
                save_turns(turns)
                send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': tid, 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
            else:
                turns = load_turns()
                turns.append({'id': tid, 'status': 'completed', 'error': None, 'items': [
                    {'id': 'in-2', 'type': 'userMessage', 'clientId': client_id, 'content': inp},
                    {'id': 'out-2', 'type': 'agentMessage', 'text': '{"ok":true}'},
                ]})
                save_turns(turns)
                send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'out-2', 'type': 'agentMessage', 'text': '{"ok":true}'}}})
                send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'completed'}}})
        elif mode == 'active_tool':
            threading.Thread(target=active_tool_turn, args=(client_id, inp), daemon=True).start()
        elif mode == 'fast_recover':
            threading.Thread(target=fast_recover_turn, args=(client_id, inp), daemon=True).start()
    elif method == 'turn/interrupt':
        tid = params.get('turnId', f'turn-{turn_counter}')
        send({'id': msg['id'], 'result': {}})
        send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'interrupted'}}})
    elif method == 'thread/read':
        send({'id': msg['id'], 'result': {'thread': {'id': thread_id, 'turns': load_turns()}}})
'''


def _run_bridge_with_short_retry(
    directory: Path,
    argv_envelope_path: Path,
    prompt: str,
    *,
    passthrough_exec: bool = False,
    schema_path: Path | None = None,
    last_message_path: Path | None = None,
    max_reconnect_retries: int | None = 24,
) -> subprocess.CompletedProcess[str]:
    cli_args = [
        "native_codex_bridge",
        "--provider-argv",
        str(argv_envelope_path),
        "--operation-directory",
        str(directory),
    ]
    if schema_path is not None:
        cli_args.extend(["--output-schema", str(schema_path)])
    if last_message_path is not None:
        cli_args.extend(["--output-last-message", str(last_message_path)])
    if passthrough_exec:
        cli_args.append("--passthrough-exec")
    cli_args.append("-")
    retry_override = (
        f"b.MAX_RECONNECT_RETRY_ATTEMPTS = {int(max_reconnect_retries)}; "
        if max_reconnect_retries is not None
        else ""
    )
    script = (
        "import sys, meta_research.native_codex_bridge as b; "
        "b.DEFAULT_RECONNECT_RETRY_SECONDS = 0.15; "
        f"{retry_override}"
        f"sys.argv = {cli_args!r}; "
        "raise SystemExit(b.main())"
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        input=prompt,
        text=True,
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("mode", ["reconnect_ok", "active_tool", "fast_recover"])
def test_native_codex_bridge_app_server_30s_reconnect_retry_and_guards(
    tmp_path: Path,
    mode: str,
) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")
    assert native_codex_bridge.DEFAULT_RECONNECT_RETRY_SECONDS == 30.0
    assert native_codex_bridge.MAX_RECONNECT_RETRY_ATTEMPTS == 0

    server = tmp_path / f"codex-{mode}"
    server.write_text("#!" + sys.executable + "\n" + _APP_SERVER_SCRIPT, encoding="utf-8")
    server.chmod(0o700)
    server.with_suffix(".mode").write_text(mode, encoding="utf-8")

    _key_path, key = ensure_transport_key(tmp_path)
    directory = tmp_path / "provider-operations" / "aa" / ("a" * 64)
    directory.mkdir(parents=True)
    schema = directory / "output-schema.json"
    schema.write_text('{"type":"object"}', encoding="utf-8")
    result_path = directory / "last-message.json"
    argv_path = directory / "native-provider-argv.json"
    argv = [
        str(server),
        "exec",
        "--model",
        "test-model",
        "--cd",
        str(tmp_path),
        "--json",
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(result_path),
        "-",
    ]
    launch_doc: dict[str, object] = {"argv": argv}
    if codex_runtime.CODEX_LOCKED_VERSION != codex_runtime.DEFAULT_CODEX_CLI_VERSION:
        launch_doc["cli_version"] = codex_runtime.CODEX_LOCKED_VERSION
    write_transport_envelope(argv_path, launch_doc, key)

    proc = _run_bridge_with_short_retry(directory, argv_path, "Start task.")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(result_path.read_text(encoding="utf-8")) == {"ok": True}

    reqs = [json.loads(line) for line in server.with_suffix(".requests").read_text(encoding="utf-8").splitlines()]
    methods = [r.get("method") for r in reqs]
    if mode == "reconnect_ok":
        assert methods.count("turn/interrupt") == 1
        starts = [r for r in reqs if r.get("method") == "turn/start"]
        assert len(starts) == 2
        assert starts[0]["params"]["threadId"] == starts[1]["params"]["threadId"] == "native-root-reconnect"
        active_turn = read_transport_envelope(directory / "native-active-turn-id.json", key)
        assert active_turn["turn_id"] == "turn-2"
        assert active_turn["thread_id"] == "native-root-reconnect"
        recovered = reconcile_native_operation(directory)
        assert recovered is not None
        rec_msg, rec_thread, _rec_stdout = recovered
        assert json.loads(rec_msg) == {"ok": True}
        assert rec_thread == "native-root-reconnect"
    else:
        assert methods.count("turn/interrupt") == 0
        assert methods.count("turn/start") == 1


_STRICT_EXEC_SCRIPT = r'''
import json, os, sys, time
from pathlib import Path

if '--version' in sys.argv:
    print('codex-cli 0.159.0')
    sys.exit(0)
if sys.argv[-2:] == ['features', 'list']:
    print('multi_agent stable true')
    sys.exit(0)

mode = Path(__file__).with_suffix('.mode').read_text().strip()
calls_file = Path(__file__).with_suffix('.calls')
count_file = Path(__file__).with_suffix('.count')
attempt = (int(count_file.read_text()) + 1) if count_file.exists() else 1
count_file.write_text(str(attempt))
with calls_file.open('a', encoding='utf-8') as f:
    f.write(json.dumps(sys.argv) + '\n')

result_path = Path(sys.argv[sys.argv.index('--output-last-message') + 1])
_ = sys.stdin.read()

def write_fifo(text):
    fd = os.open(result_path, os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'w', encoding='utf-8') as dst:
        dst.write(text)

if mode == 'turn1_fresh':
    if attempt == 1:
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-bad-1'}), flush=True)
        print(json.dumps({'type': 'error', 'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}), flush=True)
        time.sleep(10)
    else:
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-good-2'}), flush=True)
        print(json.dumps({'type': 'item.completed', 'item': {'id': 'm1', 'type': 'agent_message', 'text': '{"ok":true}'}}), flush=True)
        print(json.dumps({'type': 'turn.completed'}), flush=True)
        write_fifo('{"ok":true}')
elif mode == 'mid_session_resume':
    if attempt == 1:
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-mid-1'}), flush=True)
        print(json.dumps({'type': 'item.completed', 'item': {'id': 'r1', 'type': 'reasoning', 'text': 'step 1 ok'}}), flush=True)
        print(json.dumps({'type': 'error', 'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}), flush=True)
        time.sleep(10)
    else:
        assert 'resume' in sys.argv and sys.argv[sys.argv.index('resume') + 1] == 'thr-mid-1'
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-mid-1'}), flush=True)
        print(json.dumps({'type': 'item.completed', 'item': {'id': 'm2', 'type': 'agent_message', 'text': '{"ok":true,"resumed":true}'}}), flush=True)
        print(json.dumps({'type': 'turn.completed'}), flush=True)
        write_fifo('{"ok":true,"resumed":true}')
elif mode == 'active_command':
    print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-cmd-1'}), flush=True)
    print(json.dumps({'type': 'item.started', 'item': {'id': 'c1', 'type': 'command_execution', 'command': 'sleep 0.3'}}), flush=True)
    print(json.dumps({'type': 'error', 'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}), flush=True)
    time.sleep(0.32)
    print(json.dumps({'type': 'item.completed', 'item': {'id': 'c1', 'type': 'command_execution', 'exit_code': 0, 'status': 'completed'}}), flush=True)
    print(json.dumps({'type': 'item.completed', 'item': {'id': 'm3', 'type': 'agent_message', 'text': '{"ok":true}'}}), flush=True)
    print(json.dumps({'type': 'turn.completed'}), flush=True)
    write_fifo('{"ok":true}')
'''


@pytest.mark.parametrize("mode", ["turn1_fresh", "mid_session_resume", "active_command"])
def test_strict_exec_30s_reconnect_retry_preserves_single_thread_id_and_fifo(
    tmp_path: Path,
    mode: str,
) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")

    cli = tmp_path / f"codex-exec-{mode}"
    cli.write_text("#!" + sys.executable + "\n" + _STRICT_EXEC_SCRIPT, encoding="utf-8")
    cli.chmod(0o700)
    cli.with_suffix(".mode").write_text(mode, encoding="utf-8")

    _key_path, key = ensure_transport_key(tmp_path)
    directory = tmp_path / "provider-operations" / "bb" / ("b" * 64)
    directory.mkdir(parents=True)

    prompt_path = directory / "prompt.txt"
    schema_path = directory / "output-schema.json"
    stdout_path = directory / "stdout.jsonl"
    result_path = directory / "last-message.json"
    prompt_path.write_text("Run task.", encoding="utf-8")
    schema_path.write_text('{"type":"object"}', encoding="utf-8")

    invocation = {"job_ref": f"exec-{mode}", "operation_name": "primary"}
    inv_hash = canonical_hash(invocation)
    write_transport_envelope(directory / "invocation.json", invocation, key)

    argv = [
        str(cli),
        "exec",
        "--strict-config",
        "--json",
        "--output-schema",
        str(schema_path),
        "--output-last-message",
        str(result_path),
        "-",
    ]
    argv_path = directory / "native-provider-argv.json"
    launch_doc: dict[str, object] = {"argv": argv}
    if codex_runtime.CODEX_LOCKED_VERSION != codex_runtime.DEFAULT_CODEX_CLI_VERSION:
        launch_doc["cli_version"] = codex_runtime.CODEX_LOCKED_VERSION
    write_transport_envelope(argv_path, launch_doc, key)

    write_transport_envelope(
        directory / "supervisor-ready.json",
        {"invocation_hash": inv_hash, "supervisor_process_id": os.getpid()},
        key,
    )
    write_supervisor_request(
        directory / "supervisor-request.json",
        {
            "schema_ref": CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
            "invocation_hash": inv_hash,
            "working_directory": str(tmp_path),
            "argv": argv,
            "timeout_seconds": 30,
            "prompt_max_bytes": 4096,
            "stream_max_bytes": 65536,
            "result_max_bytes": 4096,
            "prompt_path": str(prompt_path),
            "schema_path": str(schema_path),
            "stdout_path": str(stdout_path),
            "result_path": str(result_path),
            "lock_path": str(directory / "supervisor.lock"),
            "ready_path": str(directory / "supervisor-ready.json"),
            "started_path": str(directory / "provider-started.json"),
            "receipt_path": str(directory / "supervisor-exit.json"),
            "stop_path": str(directory / "supervisor-stop.json"),
        },
        key,
    )

    pipe_dir = directory / ".result-pipe-test"
    pipe_dir.mkdir(mode=0o700)
    os.chmod(pipe_dir, 0o700)
    fifo = pipe_dir / "result"
    os.mkfifo(fifo, 0o600)
    os.chmod(fifo, 0o600)

    fifo_chunks: list[bytes] = []
    reader_ready = threading.Event()

    def _read_fifo() -> None:
        reader_ready.set()
        with fifo.open("rb") as stream:
            while data := stream.read(4096):
                fifo_chunks.append(data)

    reader_thread = threading.Thread(target=_read_fifo, daemon=True)
    reader_thread.start()
    reader_ready.wait(timeout=2)

    try:
        proc = _run_bridge_with_short_retry(
            directory,
            argv_path,
            "Run task.",
            passthrough_exec=True,
            schema_path=schema_path,
            last_message_path=fifo,
        )
    finally:
        if not reader_thread.is_alive():
            pass
        else:
            # Unblock FIFO reader if bridge failed before writing.
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                os.close(fd)
            except OSError:
                pass
        reader_thread.join(timeout=2)

    assert proc.returncode == 0, proc.stderr
    fifo_text = b"".join(fifo_chunks).decode("utf-8")
    calls = [json.loads(line) for line in cli.with_suffix(".calls").read_text(encoding="utf-8").splitlines()]
    if mode == "turn1_fresh":
        assert len(calls) == 2
        assert "resume" not in calls[1]
        assert json.loads(fifo_text) == {"ok": True}
        assert "thr-bad-1" not in proc.stdout
        assert verify_native_session(proc.stdout, expected=None) == "thr-good-2"
        assert deepfetch_thread_id(proc.stdout) == "thr-good-2"
    elif mode == "mid_session_resume":
        assert len(calls) == 2
        assert "resume" in calls[1] and calls[1][calls[1].index("resume") + 1] == "thr-mid-1"
        assert json.loads(fifo_text) == {"ok": True, "resumed": True}
        assert verify_native_session(proc.stdout, expected=None) == "thr-mid-1"
        assert deepfetch_thread_id(proc.stdout) == "thr-mid-1"
    else:
        assert len(calls) == 1
        assert json.loads(fifo_text) == {"ok": True}


def test_deepfetch_and_companion_use_passthrough_exec_and_reconciliation_unwraps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")

    _data_root, ws = _make_data_root_workspace(tmp_path)
    monkeypatch.setattr("meta_research.deepfetch.render_runtime_conditions", lambda *_a, **_k: "")
    comp_runner = _CaptureDurableRunner()
    companion = CodexCompanionAdapter(ws / "comp", process_runner=comp_runner)
    with pytest.raises(_StopAfterCapture):
        companion._invoke(
            operation_name="primary",
            prompt="hello",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
            native_session_ref=None,
            job_ref="comp-passthrough-1",
        )
    assert len(comp_runner.durable_calls) == 1
    _job_ref, comp_bridge_argv = comp_runner.durable_calls[0]
    assert "meta_research.native_codex_bridge" in comp_bridge_argv
    assert "--passthrough-exec" in comp_bridge_argv
    comp_dir = next((ws / "comp" / "provider-operations").glob("*/*"))
    _key_path, comp_key = ensure_transport_key(ws / "comp")
    comp_inner = read_transport_envelope(comp_dir / "native-provider-argv.json", comp_key)
    assert comp_inner["argv"][1] == "exec"

    df_runner = _CaptureDeepFetchRunner()
    df_ws = ws / "deepfetch"
    df_adapter = CodexDeepFetchAdapter(df_ws, model_ref="gpt-test", process_runner=df_runner)
    df_auth = _DeepFetchResidentMcpAuthority()
    df_adapter.bind_resident_mcp_authority(df_auth)
    df_adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8766")
    req = replace(deepfetch_request(), runtime_binding=df_adapter.runtime_binding(), job_ref="df-passthrough-1")
    with pytest.raises(_StopAfterCapture):
        df_adapter.execute(req)
    assert len(df_runner.durable_calls) == 1
    _df_job_ref, df_bridge_argv = df_runner.durable_calls[0]
    assert df_bridge_argv[1:3] == ["-m", "meta_research.native_codex_bridge"]
    assert "--passthrough-exec" in df_bridge_argv

    req_file = next((df_ws / "provider-operations").glob("*/*/supervisor-request.json"))
    op_dir = req_file.parent
    _key_path, df_key = ensure_transport_key(df_ws)
    sup = read_transport_envelope(req_file, df_key)
    df_adapter._verify_existing_supervisor_request(
        op_dir,
        provider_job_ref="df-passthrough-1",
        invocation_hash=sup["invocation_hash"],
        invocation_native_session_ref=None,
        runtime_binding=df_adapter.runtime_binding(),
        literature_access_mode=req.literature_access_mode,
        transport_key=df_key,
        expected_operation_scope=sup["operation_scope"],
    )

    # Tampered native-provider-argv.json must be rejected cleanly.
    inner_path = op_dir / "native-provider-argv.json"
    inner_orig = read_transport_envelope(inner_path, df_key)
    bad_argv = list(inner_orig["argv"])
    bad_argv[bad_argv.index("--model") + 1] = "tampered-model"
    inner_path.unlink()
    write_transport_envelope(inner_path, {**inner_orig, "argv": bad_argv}, df_key)
    with pytest.raises(ValueError):
        df_adapter._verify_existing_supervisor_request(
            op_dir,
            provider_job_ref="df-passthrough-1",
            invocation_hash=sup["invocation_hash"],
            invocation_native_session_ref=None,
            runtime_binding=df_adapter.runtime_binding(),
            literature_access_mode=req.literature_access_mode,
            transport_key=df_key,
            expected_operation_scope=sup["operation_scope"],
        )


def test_outer_retry_schedules_capped_at_30s() -> None:
    assert UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS == (30.0,) * 12
    assert UPSTREAM_FAILURE_PARK_THRESHOLD == 12
    assert agent_runtime_harness._TARGET_ROOT_RETRY_MAX_SECONDS == 30.0
    assert agent_runtime_harness._target_root_retry_delay(10) == 30.0
    assert agent_runtime_owner.DEEPFETCH_RECONCILIATION_MAX_SECONDS == 30.0


def _setup_strict_exec_fifo(tmp_path: Path, cli: Path, label: str):
    _key_path, key = ensure_transport_key(tmp_path)
    directory = tmp_path / "provider-operations" / "cc" / (label.ljust(64, "0")[:64].encode("utf-8").hex()[:64])
    directory.mkdir(parents=True)
    prompt_path = directory / "prompt.txt"
    schema_path = directory / "output-schema.json"
    stdout_path = directory / "stdout.jsonl"
    result_path = directory / "last-message.json"
    prompt_path.write_text("Run task.", encoding="utf-8")
    schema_path.write_text('{"type":"object"}', encoding="utf-8")
    invocation = {"job_ref": label, "operation_name": "primary"}
    inv_hash = canonical_hash(invocation)
    write_transport_envelope(directory / "invocation.json", invocation, key)
    argv = [
        str(cli),
        "exec",
        "--strict-config",
        "--json",
        "--output-schema",
        str(schema_path),
        "--output-last-message",
        str(result_path),
        "-",
    ]
    argv_path = directory / "native-provider-argv.json"
    launch_doc: dict[str, object] = {"argv": argv}
    if codex_runtime.CODEX_LOCKED_VERSION != codex_runtime.DEFAULT_CODEX_CLI_VERSION:
        launch_doc["cli_version"] = codex_runtime.CODEX_LOCKED_VERSION
    write_transport_envelope(argv_path, launch_doc, key)
    write_transport_envelope(
        directory / "supervisor-ready.json",
        {"invocation_hash": inv_hash, "supervisor_process_id": os.getpid()},
        key,
    )
    write_supervisor_request(
        directory / "supervisor-request.json",
        {
            "schema_ref": CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
            "invocation_hash": inv_hash,
            "working_directory": str(tmp_path),
            "argv": argv,
            "timeout_seconds": 30,
            "prompt_max_bytes": 4096,
            "stream_max_bytes": 65536,
            "result_max_bytes": 4096,
            "prompt_path": str(prompt_path),
            "schema_path": str(schema_path),
            "stdout_path": str(stdout_path),
            "result_path": str(result_path),
            "lock_path": str(directory / "supervisor.lock"),
            "ready_path": str(directory / "supervisor-ready.json"),
            "started_path": str(directory / "provider-started.json"),
            "receipt_path": str(directory / "supervisor-exit.json"),
            "stop_path": str(directory / "supervisor-stop.json"),
        },
        key,
    )
    pipe_dir = directory / ".result-pipe-test"
    pipe_dir.mkdir(mode=0o700)
    os.chmod(pipe_dir, 0o700)
    fifo = pipe_dir / "result"
    os.mkfifo(fifo, 0o600)
    os.chmod(fifo, 0o600)
    return key, directory, schema_path, argv_path, fifo


@pytest.mark.parametrize("kind", ["benign_digits", "http_503", "grandchild_cleanup"])
def test_strict_exec_anchored_stderr_and_grandchild_cleanup(
    tmp_path: Path,
    kind: str,
) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")

    assert not native_codex_bridge._is_reconnect_error_text(
        "listening on 127.0.0.1:50234 pid 429 bytes 5031"
    )
    assert native_codex_bridge._is_reconnect_error_text("HTTP 503 Service Unavailable")
    assert native_codex_bridge._is_reconnect_error_text("status: 429 Too Many Requests")

    script = r'''
import json, os, subprocess, sys, time
from pathlib import Path
if '--version' in sys.argv:
    print('codex-cli 0.159.0'); sys.exit(0)
kind = Path(__file__).with_suffix('.kind').read_text().strip()
calls_file = Path(__file__).with_suffix('.calls')
count_file = Path(__file__).with_suffix('.count')
attempt = (int(count_file.read_text()) + 1) if count_file.exists() else 1
count_file.write_text(str(attempt))
with calls_file.open('a', encoding='utf-8') as f:
    f.write(json.dumps(sys.argv) + '\n')
_ = sys.stdin.read()
result_path = Path(sys.argv[sys.argv.index('--output-last-message') + 1])
def write_fifo(text):
    fd = os.open(result_path, os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'w', encoding='utf-8') as dst:
        dst.write(text)

if kind == 'benign_digits':
    sys.stderr.write('MCP loopback 127.0.0.1:50234 pid 429 bytes 5031\n'); sys.stderr.flush()
    print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-benign'}), flush=True)
    time.sleep(0.28)
    print(json.dumps({'type': 'item.completed', 'item': {'id': 'm1', 'type': 'agent_message', 'text': '{"ok":true}'}}), flush=True)
    print(json.dumps({'type': 'turn.completed'}), flush=True)
    write_fifo('{"ok":true}')
elif kind == 'http_503':
    if attempt == 1:
        sys.stderr.write('upstream error status: 503 Service Unavailable\n'); sys.stderr.flush()
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-503-bad'}), flush=True)
        time.sleep(10)
    else:
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-503-good'}), flush=True)
        print(json.dumps({'type': 'item.completed', 'item': {'id': 'm2', 'type': 'agent_message', 'text': '{"ok":true}'}}), flush=True)
        print(json.dumps({'type': 'turn.completed'}), flush=True)
        write_fifo('{"ok":true}')
elif kind == 'grandchild_cleanup':
    if attempt == 1:
        grand = subprocess.Popen([
            sys.executable,
            '-c',
            'import signal, time; signal.signal(signal.SIGTERM, lambda *_: None); time.sleep(30)',
        ])
        Path(__file__).with_suffix('.gpid').write_text(str(grand.pid))
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-gc-bad'}), flush=True)
        print(json.dumps({'type': 'error', 'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}), flush=True)
        time.sleep(10)
    else:
        print(json.dumps({'type': 'thread.started', 'thread_id': 'thr-gc-good'}), flush=True)
        print(json.dumps({'type': 'item.completed', 'item': {'id': 'm3', 'type': 'agent_message', 'text': '{"ok":true}'}}), flush=True)
        print(json.dumps({'type': 'turn.completed'}), flush=True)
        write_fifo('{"ok":true}')
'''
    cli = tmp_path / f"codex-adv-{kind}"
    cli.write_text("#!" + sys.executable + "\n" + script, encoding="utf-8")
    cli.chmod(0o700)
    cli.with_suffix(".kind").write_text(kind, encoding="utf-8")
    _key, directory, schema_path, argv_path, fifo = _setup_strict_exec_fifo(tmp_path, cli, kind)

    fifo_chunks: list[bytes] = []
    ready = threading.Event()
    def _read():
        ready.set()
        with fifo.open("rb") as s:
            while d := s.read(4096):
                fifo_chunks.append(d)
    t = threading.Thread(target=_read, daemon=True)
    t.start()
    ready.wait(timeout=2)
    try:
        proc = _run_bridge_with_short_retry(
            directory,
            argv_path,
            "Run task.",
            passthrough_exec=True,
            schema_path=schema_path,
            last_message_path=fifo,
        )
    finally:
        if t.is_alive():
            try:
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
        t.join(timeout=2)

    assert proc.returncode == 0, proc.stderr
    assert json.loads(b"".join(fifo_chunks).decode("utf-8")) == {"ok": True}
    calls = [json.loads(line) for line in cli.with_suffix(".calls").read_text(encoding="utf-8").splitlines()]
    if kind == "benign_digits":
        assert len(calls) == 1
    else:
        assert len(calls) == 2
        assert verify_native_session(proc.stdout, expected=None) in {"thr-503-good", "thr-gc-good"}
        if kind == "grandchild_cleanup":
            gpid = int(cli.with_suffix(".gpid").read_text())
            stat_path = Path(f"/proc/{gpid}/stat")
            deadline = time.monotonic() + 1.0
            while stat_path.exists() and time.monotonic() < deadline:
                try:
                    raw = stat_path.read_text(encoding="utf-8", errors="replace")
                    state = raw[raw.rfind(")") + 2 : raw.rfind(")") + 3]
                except OSError:
                    break
                if state in {"Z", "X"}:
                    break
                time.sleep(0.05)
            if stat_path.exists():
                raw = stat_path.read_text(encoding="utf-8", errors="replace")
                state = raw[raw.rfind(")") + 2 : raw.rfind(")") + 3]
                assert state in {"Z", "X"}, f"grandchild {gpid} stayed alive in state {state!r}"


def test_app_server_web_search_guard_and_terminal_failed_not_retried(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")

    script = r'''
import json, sys, threading, time
from pathlib import Path
if '--version' in sys.argv:
    print('codex-cli 0.159.0'); sys.exit(0)
if sys.argv[-2:] == ['features', 'list']:
    print('multi_agent stable true'); sys.exit(0)
mode = Path(__file__).with_suffix('.mode').read_text().strip()
reqs = Path(__file__).with_suffix('.requests')
lock = threading.Lock()
thread_id = 'thr-guard'
def send(o):
    with lock:
        print(json.dumps(o), flush=True)
def ws_turn():
    send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': 'turn-1', 'status': 'inProgress'}}})
    send({'method': 'item/started', 'params': {'threadId': thread_id, 'turnId': 'turn-1', 'item': {'id': 'ws-1', 'type': 'webSearch', 'query': 'q'}}})
    send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': 'turn-1', 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
    time.sleep(0.32)
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': 'turn-1', 'item': {'id': 'ws-1', 'type': 'webSearch', 'query': 'q'}}})
    send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': 'turn-1', 'item': {'id': 'f-1', 'type': 'agentMessage', 'text': '{"ok":true}'}}})
    send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': 'turn-1', 'status': 'completed'}}})
for line in sys.stdin:
    msg = json.loads(line)
    with reqs.open('a', encoding='utf-8') as f: f.write(json.dumps(msg) + '\n')
    m = msg.get('method')
    if m == 'initialized': continue
    if m == 'initialize': send({'id': msg['id'], 'result': {}})
    elif m == 'thread/start': send({'id': msg['id'], 'result': {'thread': {'id': thread_id}}})
    elif m == 'turn/start':
        send({'id': msg['id'], 'result': {'turn': {'id': 'turn-1', 'status': 'inProgress'}}})
        if mode == 'web_search':
            threading.Thread(target=ws_turn, daemon=True).start()
        else:
            send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': 'turn-1', 'status': 'inProgress'}}})
            send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': 'turn-1', 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
    elif m == 'turn/interrupt':
        send({'id': msg['id'], 'result': {}})
        send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': 'turn-1', 'status': 'failed', 'error': {'message': 'Usage limit exceeded', 'codexErrorInfo': 'usageLimitExceeded'}}}})
'''
    for mode in ("web_search", "terminal_failed"):
        sub = tmp_path / mode
        sub.mkdir()
        server = sub / "codex-srv"
        server.write_text("#!" + sys.executable + "\n" + script, encoding="utf-8")
        server.chmod(0o700)
        server.with_suffix(".mode").write_text(mode, encoding="utf-8")
        _k, key = ensure_transport_key(sub)
        directory = sub / "provider-operations" / "dd" / ("d" * 64)
        directory.mkdir(parents=True)
        schema = directory / "output-schema.json"
        schema.write_text('{"type":"object"}', encoding="utf-8")
        res = directory / "last-message.json"
        argv = [str(server), "exec", "--model", "test-model", "--cd", str(sub), "--json", "--output-schema", str(schema), "--output-last-message", str(res), "-"]
        argv_path = directory / "native-provider-argv.json"
        doc: dict[str, object] = {"argv": argv}
        if codex_runtime.CODEX_LOCKED_VERSION != codex_runtime.DEFAULT_CODEX_CLI_VERSION:
            doc["cli_version"] = codex_runtime.CODEX_LOCKED_VERSION
        write_transport_envelope(argv_path, doc, key)
        proc = _run_bridge_with_short_retry(directory, argv_path, "Start.")
        methods = [json.loads(l).get("method") for l in server.with_suffix(".requests").read_text(encoding="utf-8").splitlines()]
        if mode == "web_search":
            assert proc.returncode == 0, proc.stderr
            assert methods.count("turn/interrupt") == 0
            assert methods.count("turn/start") == 1
        else:
            assert proc.returncode == 1
            assert methods.count("turn/interrupt") == 1
            assert methods.count("turn/start") == 1


def test_bridge_poll_guidance_and_human_history_survive_turn1_to_turn2_reconnect(tmp_path: Path) -> None:
    if os.name != "posix":
        pytest.skip("The production durable provider process boundary runs on Linux")

    from meta_research.native_guidance import native_human_input_history

    server_script = r'''
import json, sys, threading
from pathlib import Path
if '--version' in sys.argv:
    print('codex-cli 0.159.0'); sys.exit(0)
if sys.argv[-2:] == ['features', 'list']:
    print('multi_agent stable true'); sys.exit(0)
reqs = Path(__file__).with_suffix('.requests')
turns_file = Path(__file__).with_suffix('.turns.json')
thread_id = 'thr-guide'
turn_count = 0
lock = threading.Lock()
def send(o):
    with lock:
        print(json.dumps(o), flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    with reqs.open('a', encoding='utf-8') as f: f.write(json.dumps(msg) + '\n')
    m = msg.get('method')
    p = msg.get('params', {})
    if m == 'initialized': continue
    if m == 'initialize': send({'id': msg['id'], 'result': {}})
    elif m == 'thread/start': send({'id': msg['id'], 'result': {'thread': {'id': thread_id}}})
    elif m == 'turn/start':
        turn_count += 1
        tid = f'turn-{turn_count}'
        send({'id': msg['id'], 'result': {'turn': {'id': tid, 'status': 'inProgress'}}})
        send({'method': 'turn/started', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'inProgress'}}})
        turns = json.loads(turns_file.read_text()) if turns_file.exists() else []
        if turn_count == 1:
            turns.append({'id': tid, 'status': 'interrupted', 'error': {'message': 'interrupted'}, 'items': [
                {'id': 'in-1', 'type': 'userMessage', 'clientId': p['clientUserMessageId'], 'content': p['input']},
                {'id': 'g-1', 'type': 'userMessage', 'clientId': 'c' * 64, 'content': [{'type': 'text', 'text': 'Keep calibration rule.'}]},
            ]})
            turns_file.write_text(json.dumps(turns))
            send({'method': 'error', 'params': {'threadId': thread_id, 'turnId': tid, 'willRetry': True, 'error': {'message': 'Reconnecting... 1/5 (Selected model is at capacity)'}}})
        else:
            turns.append({'id': tid, 'status': 'completed', 'error': None, 'items': [
                {'id': 'in-2', 'type': 'userMessage', 'clientId': p['clientUserMessageId'], 'content': p['input']},
                {'id': 'out-2', 'type': 'agentMessage', 'text': '{"ok":true}'},
            ]})
            turns_file.write_text(json.dumps(turns))
            send({'method': 'item/completed', 'params': {'threadId': thread_id, 'turnId': tid, 'item': {'id': 'out-2', 'type': 'agentMessage', 'text': '{"ok":true}'}}})
            send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': tid, 'status': 'completed'}}})
    elif m == 'turn/interrupt':
        send({'id': msg['id'], 'result': {}})
        send({'method': 'turn/completed', 'params': {'threadId': thread_id, 'turn': {'id': 'turn-1', 'status': 'interrupted'}}})
    elif m == 'thread/items/list':
        assert p.get('turnId') == 'turn-1'
        send({'id': msg['id'], 'result': {'nextCursor': None, 'data': [
            {'turnId': 'turn-1', 'item': {'type': 'userMessage', 'id': 'g-1', 'clientId': 'c' * 64, 'content': [{'type': 'text', 'text': 'Keep calibration rule.'}]}}
        ]}})
    elif m == 'thread/read':
        send({'id': msg['id'], 'result': {'thread': {'id': thread_id, 'turns': json.loads(turns_file.read_text())}}})
'''
    server = tmp_path / "codex-guide"
    server.write_text("#!" + sys.executable + "\n" + server_script, encoding="utf-8")
    server.chmod(0o700)
    _k, key = ensure_transport_key(tmp_path)
    directory = tmp_path / "provider-operations" / "ee" / ("e" * 64)
    directory.mkdir(parents=True)
    schema = directory / "output-schema.json"
    schema.write_text('{"type":"object"}', encoding="utf-8")
    res = directory / "last-message.json"
    argv = [str(server), "exec", "--model", "test-model", "--cd", str(tmp_path), "--json", "--output-schema", str(schema), "--output-last-message", str(res), "-"]
    argv_path = directory / "native-provider-argv.json"
    doc: dict[str, object] = {"argv": argv}
    if codex_runtime.CODEX_LOCKED_VERSION != codex_runtime.DEFAULT_CODEX_CLI_VERSION:
        doc["cli_version"] = codex_runtime.CODEX_LOCKED_VERSION
    write_transport_envelope(argv_path, doc, key)

    mailbox = directory / "live-guidance"
    mailbox.mkdir()
    cid = "c" * 64
    sent = {"id": cid, "thread_id": "thr-guide", "turn_id": "turn-1", "text": "Keep calibration rule."}
    write_transport_envelope(mailbox / f"{cid}.json", {"id": cid, "message": {"prepared_at": 1}}, key)
    write_transport_envelope(mailbox / f"{cid}.sending", sent, key)

    proc = _run_bridge_with_short_retry(directory, argv_path, "Start guided task.")
    assert proc.returncode == 0, proc.stderr
    receipt = read_transport_envelope(mailbox / f"{cid}.receipt", key)
    assert receipt["status"] == "accepted"
    assert receipt["turn_id"] == "turn-1"

    # Simulate crash recovery where Turn 2 reconciled into native-reconciled.json before .receipt existed.
    (mailbox / f"{cid}.receipt").unlink()
    reconciled = reconcile_native_operation(directory)
    assert reconciled is not None and reconciled[1] == "thr-guide"
    reconciled_doc = read_transport_envelope(directory / "native-reconciled.json", key)
    assert any(t.get("id") == "turn-1" for t in reconciled_doc.get("prior_turns", []))
    history = native_human_input_history(tmp_path, "thr-guide")
    assert history == ("Start guided task.", "Keep calibration rule.")
