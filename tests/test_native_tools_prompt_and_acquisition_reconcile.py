from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from meta_research.acquisition import (
    AcquisitionBatchRequest,
    AcquisitionItemResult,
    AcquisitionPreflightRequest,
    AcquisitionPreflightResult,
    AcquisitionRuntimeBinding,
)
from meta_research import codex_runtime
from meta_research.composition import build_production_runtime
from meta_research.deepfetch import (
    CodexDeepFetchAdapter,
    DeepFetchUnavailable,
)
from meta_research.first_question_deepfetch import FirstQuestionDeepFetchWorker
from meta_research.harness import HarnessInvocation, ResidentMcpChannel
from meta_research.harness_adapters import CodexHarnessAdapter
from meta_research.idea_skill import CodexIdeaSkillAdapter, ProviderTransportLimits
from meta_research.owners.common import OwnerConflict
from meta_research.paths import prepare_data_root
from meta_research.root_capabilities import (
    ACQUISITION_SYSTEM_PROMPT,
    DEEPFETCH_SYSTEM_PROMPT,
)
from meta_research.semantic_mcp import SemanticCallContext
from meta_research.semantic_owner_gateway import (
    _dispatch_effects_reconcile,
    _root_acquisition_output_schema,
)
from meta_research.system_prompt import RESEARCH_SYSTEM_PROMPT
from test_deepfetch_adapter import (
    DEFAULT_ACQUISITION_EFFECT,
    PROTOTYPE_FINAL,
    RecordingAcquisitionClient,
    SequencedPrototypeRunner,
    _bind_acquisition,
    _request,
)
from test_harness_adapters import _RecordedRunner, _invocation
from test_public_acquisition_session import (
    NoCompute,
    RecordingAcquisitionProvider,
    _authenticated_client,
    _open_ready_acquisition,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "src/meta_research/skills"


def test_system_prompts_and_skills_clarify_native_shell_and_network_boundaries() -> None:
    assert "tools.catalog.page" in RESEARCH_SYSTEM_PROMPT
    assert "web_search" in RESEARCH_SYSTEM_PROMPT
    assert "Shell" in RESEARCH_SYSTEM_PROMPT
    assert "误判为无权限" in RESEARCH_SYSTEM_PROMPT

    assert "Cycle" not in DEEPFETCH_SYSTEM_PROMPT
    assert "web_search" in DEEPFETCH_SYSTEM_PROMPT
    assert "scripts/openalex.py" in DEEPFETCH_SYSTEM_PROMPT
    assert "provided_only" in DEEPFETCH_SYSTEM_PROMPT
    assert "running" in DEEPFETCH_SYSTEM_PROMPT

    assert "Cycle" not in ACQUISITION_SYSTEM_PROMPT
    assert "指定文献的获取与文件核实" in ACQUISITION_SYSTEM_PROMPT
    assert "curl" in ACQUISITION_SYSTEM_PROMPT
    assert "MCP 目录" in ACQUISITION_SYSTEM_PROMPT

    deepfetch_skill = (SKILLS_ROOT / "deepfetch_v4/SKILL.md").read_text(encoding="utf-8")
    assert "tools.catalog.page" in deepfetch_skill
    assert "scripts/openalex.py" in deepfetch_skill
    assert "web_search" in deepfetch_skill
    assert "running" in deepfetch_skill
    assert "本地" in deepfetch_skill and "种子" in deepfetch_skill

    nature_skill = (SKILLS_ROOT / "deepfetch_v4/providers/nature-downloader/SKILL.md").read_text(encoding="utf-8")
    assert "scripts/run_batch_download.py" in nature_skill
    assert "curl" in nature_skill
    assert "arxiv.org" in nature_skill

    first_creation_skill = (SKILLS_ROOT / "first_creation/SKILL.md").read_text(encoding="utf-8")
    assert "Shell" in first_creation_skill
    assert 'web_search="disabled"' in first_creation_skill

    recorder_skill = (SKILLS_ROOT / "research-recorder/SKILL.md").read_text(encoding="utf-8")
    assert "无本地文件或 Shell 工具的只读角色" in recorder_skill
    assert "web_search" not in recorder_skill

    for rel in (
        "idea_stage/SKILL.md",
        "plan_stage/SKILL.md",
        "bundle_stage/SKILL.md",
        "target-execution/SKILL.md",
        "reasoning_stage/SKILL.md",
        "writing-report/SKILL.md",
    ):
        text_body = (SKILLS_ROOT / rel).read_text(encoding="utf-8")
        assert "web_search" in text_body and "Shell" in text_body, f"{rel} missing native tool guidance"
        if rel != "writing-report/SKILL.md":
            assert len(text_body.encode("utf-8")) <= 6144, f"{rel} exceeds 6 KiB"


def test_deepfetch_initial_prompt_includes_openalex_path_for_oa_only_not_provided_only(
    tmp_path: Path,
) -> None:
    adapter = CodexDeepFetchAdapter(tmp_path / "provider", model_ref="gpt-test")
    public_root = tmp_path / "public"
    private_root = tmp_path / "private"
    public_root.mkdir()
    private_root.mkdir()

    oa_req = replace(_request(), literature_access_mode="oa_only")
    oa_prompt = adapter._initial_prompt(oa_req, public_root=public_root, private_root=private_root)
    expected_openalex = str(adapter._skill_root / "scripts" / "openalex.py")
    assert expected_openalex in oa_prompt
    assert "web_search" in oa_prompt
    assert "不含外部搜索工具" in oa_prompt

    provided_req = replace(_request(), literature_access_mode="provided_only")
    provided_prompt = adapter._initial_prompt(provided_req, public_root=public_root, private_root=private_root)
    assert expected_openalex not in provided_prompt
    assert "不含外部搜索工具" not in provided_prompt


def test_codex_argv_sets_deepfetch_only_mcp_tool_timeout_1800(tmp_path: Path) -> None:
    assert codex_runtime.CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_SECONDS == 1800
    assert (
        codex_runtime.CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_CONFIG
        == "mcp_servers.meta_research.tool_timeout_sec=1800"
    )
    expected_cfg = codex_runtime.CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_CONFIG

    # 1. DeepFetch _durable_argv MUST set tool_timeout_sec=1800
    df_adapter = CodexDeepFetchAdapter(tmp_path / "df", model_ref="gpt-test")
    df_argv = df_adapter._durable_argv(
        job_ref="job-1",
        runtime_binding_hash="a" * 64,
        schema_path=tmp_path / "schema.json",
        result_path=tmp_path / "result.json",
        native_session_ref=None,
        mcp_url="http://127.0.0.1:9999/mcp",
    )
    assert expected_cfg in df_argv

    # 2. Idea/Stage/Acquisition root adapter stays on default 300s MCP timeout
    captured_argvs: list[list[str]] = []

    def _idea_runner(argv, prompt, timeout, environment=None):
        captured_argvs.append(list(argv))
        result_path = Path(argv[argv.index("--output-last-message") + 1])
        result_path.write_text('{"ok": true}', encoding="utf-8")
        return SimpleNamespace(
            returncode=0,
            stdout='{"type":"thread.started","thread_id":"t-1"}\n{"type":"turn.completed"}\n',
            stderr="",
        )

    idea_adapter = CodexIdeaSkillAdapter(
        tmp_path / "idea",
        executable="codex",
        model_ref="gpt-test",
        process_runner=_idea_runner,
    )
    idea_adapter._invoke_once(
        model_ref="gpt-test",
        directory=tmp_path / "idea-op",
        prompt="hello",
        schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False},
        native_session_ref=None,
        job_ref=None,
        stdout_path=None,
        invocation_hash=None,
        mcp_url="http://127.0.0.1:9999/mcp",
        mcp_token="secret-tok",
        mcp_scope_binding_hash="b" * 64,
        transport_limits=ProviderTransportLimits(1024 * 1024, 1024 * 1024, 1024 * 1024),
    )
    assert captured_argvs
    assert not any("tool_timeout_sec" in arg for arg in captured_argvs[-1])

    # 3. Target Harness adapter stays on default 300s MCP timeout
    harness_runner = _RecordedRunner(
        "codex",
        (
            {"type": "thread.started", "thread_id": "codex-thread-timeout"},
            {"type": "turn.completed"},
        ),
    )
    harness_adapter = CodexHarnessAdapter(tmp_path / "harness", runner=harness_runner)
    harness_adapter.invoke(_invocation("codex"))
    assert not any("tool_timeout_sec" in arg for arg in harness_runner.calls[-1][0])


def test_live_effects_reconcile_returns_running_while_acquisition_executes(tmp_path: Path) -> None:
    Draft202012Validator(_root_acquisition_output_schema()).validate(
        {"effect_id": "eff-1", "request_id": "req-1", "status": "running"}
    )

    observed_during_acquire: dict[str, object] = {}

    class _ProbingAcquisitionProvider(RecordingAcquisitionProvider):
        def __init__(self) -> None:
            super().__init__()
            self.owner = None
            self.session_ref: str | None = None
            self.effect_id = "eff-running-1"

        def acquire(self, request: AcquisitionBatchRequest) -> tuple[AcquisitionItemResult, ...]:
            assert self.owner is not None
            assert self.session_ref is not None
            observed_during_acquire["row_status"] = self.owner.query_acquisition_request_status(
                self.session_ref, request.request_id
            )
            observed_during_acquire["query_request"] = self.owner.query_acquisition_request(
                self.session_ref, request.request_id
            )
            ctx = SemanticCallContext(
                run_ref="run-1",
                attempt_ref="att-1",
                root_session_ref="root-1",
                fence_ref="fence-1",
                capability_binding_hash="d" * 64,
                root_kind="deepfetch",
                phase="substantive",
                operation_id="effects.reconcile",
                grant_operation_ids=("agent_runtime.acquisition.request", "effects.reconcile"),
            )
            observed_during_acquire["reconcile_running"] = _dispatch_effects_reconcile(
                context=ctx,
                arguments={"operation_id": "agent_runtime.acquisition.request", "effect_id": self.effect_id},
                agent_runtime=self.owner,
                research_graph=None,
                research_memory=None,
                human_collaboration=None,
            )
            observed_during_acquire["reconcile_absent"] = _dispatch_effects_reconcile(
                context=ctx,
                arguments={"operation_id": "agent_runtime.acquisition.request", "effect_id": "eff-nonexistent"},
                agent_runtime=self.owner,
                research_graph=None,
                research_memory=None,
                human_collaboration=None,
            )
            return (
                AcquisitionItemResult(
                    paper_id=request.papers[0].paper_id,
                    status="missing",
                    path=None,
                    format=None,
                    failure={"code": "oa_not_found", "detail": "none"},
                ),
            )

    provider = _ProbingAcquisitionProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "running-reconcile"),
        acquisition_provider=provider,
        host_compute_probe=NoCompute(),
        startup_harness_diagnostics=False,
    )
    client, headers = _authenticated_client(runtime)
    owner = runtime.owners.agent_runtime
    try:
        _, _, session_ref = _open_ready_acquisition(client, headers, prefix="running-rec")
        provider.owner = owner
        provider.session_ref = session_ref

        orig_verify = owner.verify_root_agent_human_request_reconcile_scope
        owner.verify_root_agent_human_request_reconcile_scope = lambda **_kw: {
            "quest_ref": None,
            "acquisition_session_ref": session_ref,
        }
        try:
            from meta_research.semantic_owner_gateway import (
                _root_agent_acquisition_request,
                _semantic_effect_key,
            )

            base_ctx = SemanticCallContext(
                run_ref="run-1",
                attempt_ref="att-1",
                root_session_ref="root-1",
                fence_ref="fence-1",
                capability_binding_hash="d" * 64,
                root_kind="deepfetch",
                phase="substantive",
                operation_id="agent_runtime.acquisition.request",
            )
            _eid, effect_key = _semantic_effect_key(base_ctx, {"effect_id": provider.effect_id})
            req = _root_agent_acquisition_request(
                session_ref=session_ref,
                effect_key=effect_key,
                arguments={
                    "effect_id": provider.effect_id,
                    "targets": [
                        {
                            "paper_id": "arxiv:1703.01365@93112796882f",
                            "title": "Axiomatic Attribution for Deep Networks",
                            "arxiv_id": "1703.01365",
                            "source_urls": ["https://arxiv.org/pdf/1703.01365"],
                        }
                    ],
                },
            )
            owner.acquire_literature(session_ref, req, provider)
        finally:
            owner.verify_root_agent_human_request_reconcile_scope = orig_verify

        assert observed_during_acquire["row_status"] == "running"
        assert observed_during_acquire["query_request"] is None
        assert observed_during_acquire["reconcile_running"]["status"] == "waiting"
        assert observed_during_acquire["reconcile_running"]["batch_status"] == "running"
        assert observed_during_acquire["reconcile_absent"]["status"] == "not_applied"
    finally:
        client.close()
        runtime.close()


def test_deepfetch_treats_running_reconcile_status_as_pending(tmp_path: Path) -> None:
    class _RunningAcquisitionAuthority(RecordingAcquisitionClient):
        def dispatch_mcp(self, token: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
            if payload.get("method") == "tools/call":
                params = payload["params"]
                if params.get("name") == "effects.reconcile":
                    eff_id = params["arguments"]["effect_id"]
                    phase = self.issued[-1]["phase"]
                    self.query_calls.append((phase, eff_id))
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": payload.get("id", 1),
                        "result": {
                            "structuredContent": {
                                "effect_id": eff_id,
                                "request_id": "mcp_acquisition_running",
                                "status": "running",
                            },
                            "isError": False,
                        },
                    }
                if params.get("name") == "tools.call":
                    args = params["arguments"]
                    if args.get("operation_id") == "effects.reconcile":
                        eff_id = args["arguments"]["effect_id"]
                        phase = self.issued[-1]["phase"]
                        self.query_calls.append((phase, eff_id))
                        return 200, {
                            "jsonrpc": "2.0",
                            "id": payload.get("id", 1),
                            "result": {
                                "structuredContent": {
                                    "effect_id": eff_id,
                                    "request_id": "mcp_acquisition_running",
                                    "status": "running",
                                },
                                "isError": False,
                            },
                        }
            return super().dispatch_mcp(token, payload)

    class _RunningRunner(SequencedPrototypeRunner):
        def __init__(self) -> None:
            super().__init__([copy.deepcopy(PROTOTYPE_FINAL)])

        def __call__(self, argv, prompt, timeout):
            completed = super().__call__(argv, prompt, timeout)
            if "web_evidence_gate=v1" in prompt:
                return completed
            event = {
                "type": "item.completed",
                "item": {
                    "id": "native-acq-running",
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
            import json, subprocess

            return subprocess.CompletedProcess(
                argv,
                completed.returncode,
                completed.stdout + "\n" + json.dumps(event),
                completed.stderr,
            )

    authority = _RunningAcquisitionAuthority(tmp_path / "owner-artifacts")
    adapter = _bind_acquisition(
        CodexDeepFetchAdapter(
            tmp_path / "provider",
            model_ref="gpt-test",
            process_runner=_RunningRunner(),
        ),
        authority,
    )
    request = replace(
        _request(),
        runtime_binding=adapter.runtime_binding(),
        job_ref="deepfetch-running-reconcile",
    )
    with pytest.raises(DeepFetchUnavailable, match="deepfetch_provider_reconciliation_pending") as caught:
        adapter.execute(request)
    assert caught.value.durable_outcome == "pending"


@pytest.mark.parametrize("session_status,should_fail", [
    ("acquiring", False),
    ("ready", False),
    ("waiting_user", False),
    ("probing", False),
    ("cancelled", True),
    ("unavailable", True),
])
def test_first_question_worker_defers_deepfetch_acquisition_not_ready_when_session_active(
    session_status: str,
    should_fail: bool,
) -> None:
    req = SimpleNamespace(
        request_ref="df-req-1",
        scope_hash="s" * 64,
        acquisition_session_ref="acq-sess-1",
    )
    failed_calls: list[tuple[str, str]] = []
    excluded_seen: list[tuple[str, ...]] = []

    class _Authority:
        def query_next_deepfetch_request(self, excluded=()):
            excluded_seen.append(tuple(excluded))
            return None if req.request_ref in excluded else req

        def record_deepfetch_succeeded(self, request_ref, run_ref, snapshot):
            raise AssertionError("unexpected success")

        def record_deepfetch_failed(self, request_ref, failure_code, run_ref=None, *, expected_scope_hash=None):
            failed_calls.append((request_ref, failure_code))

    class _AgentRuntime:
        def reconcile_pending_provider_cleanup(self, provider, *, unit_kinds=()):
            return False

        def execute_deepfetch(self, request, provider):
            raise OwnerConflict("deepfetch_acquisition_not_ready")

        def query_acquisition_session(self, *, session_ref):
            return SimpleNamespace(status=session_status)

        def query_deepfetch_run(self, request_ref):
            return None

    worker = FirstQuestionDeepFetchWorker(
        _Authority(),
        _AgentRuntime(),
        SimpleNamespace(),
        SimpleNamespace(),
        acquisition_provider=None,
    )
    result = worker.process_once()
    if should_fail:
        assert result is True
        assert failed_calls == [("df-req-1", "deepfetch_acquisition_not_ready")]
    else:
        assert result is False
        assert failed_calls == []
        assert excluded_seen == [(), ("df-req-1",)]
