from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


def _write_fake_codex_cli(
    path: Path,
    *,
    version: str = "0.999.1",
    models_pages: list[dict[str, object]] | None = None,
    fail_model_list: bool = False,
    account_email: str = "researcher@example.com",
    counter_file: Path | None = None,
) -> Path:
    """Write a real executable fake Codex CLI implementing --version and app-server RPC."""
    pages = (
        [
            {
                "data": [
                    {
                        "slug": "gpt-8.1-nova",
                        "displayName": "GPT-8.1 Nova",
                        "description": "Next-gen flagship model",
                        "supportedReasoningEfforts": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                        ],
                        "defaultReasoningEffort": "high",
                        "isDefault": True,
                    },
                    {
                        "slug": "gpt-8.1-ultra",
                        "displayName": "GPT-8.1 Ultra",
                        "supportedReasoningEfforts": ["low", "medium", "high", "max", "ultra"],
                        "defaultReasoningEffort": "max",
                    },
                    {
                        "slug": "gpt-8.1-compact",
                        "displayName": "GPT-8.1 Compact",
                        "supportedReasoningEfforts": ["low", "medium", "high", "max"],
                        "defaultReasoningEffort": "medium",
                    },
                    {
                        "slug": "gpt-8.1-hidden",
                        "displayName": "Hidden Internal",
                        "hidden": True,
                        "supportedReasoningEfforts": ["high"],
                    },
                ],
                "nextCursor": None,
            }
        ]
        if models_pages is None
        else models_pages
    )
    script = f"""#!{sys.executable}
import json, pathlib, sys

VERSION = {version!r}
PAGES = json.loads({json.dumps(pages)!r})
FAIL_MODEL_LIST = {fail_model_list!r}
ACCOUNT_EMAIL = {account_email!r}
COUNTER_FILE = {str(counter_file) if counter_file is not None else None!r}

args = sys.argv[1:]
if args == ["--version"]:
    print(f"codex-cli {{VERSION}}")
    raise SystemExit(0)

if args and args[0] == "app-server":
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        msg = json.loads(raw)
        method = msg.get("method")
        req_id = msg.get("id")
        if method == "initialize":
            print(json.dumps({{"id": req_id, "result": {{"serverInfo": {{"name": "codex", "version": VERSION}}}}}}), flush=True)
        elif method == "initialized":
            continue
        elif method == "account/read":
            print(json.dumps({{"id": req_id, "result": {{"account": {{"type": "chatgpt", "email": ACCOUNT_EMAIL, "planType": "pro"}}}}}}), flush=True)
        elif method == "account/rateLimits/read":
            print(json.dumps({{"id": req_id, "result": {{"ordinaryUsageAllowed": True}}}}), flush=True)
        elif method == "model/list":
            if COUNTER_FILE:
                p = pathlib.Path(COUNTER_FILE)
                prev = int(p.read_text(encoding="utf-8")) if p.exists() else 0
                p.write_text(str(prev + 1), encoding="utf-8")
            if FAIL_MODEL_LIST:
                print(json.dumps({{"id": req_id, "error": {{"code": -32000, "message": "offline"}}}}), flush=True)
                continue
            cursor = (msg.get("params") or {{}}).get("cursor")
            idx = int(cursor) if cursor is not None else 0
            page = PAGES[idx] if idx < len(PAGES) else {{"data": [], "nextCursor": None}}
            print(json.dumps({{"id": req_id, "result": page}}), flush=True)
        else:
            if req_id is not None:
                print(json.dumps({{"id": req_id, "error": {{"code": -32601, "message": "method not found"}}}}), flush=True)
    raise SystemExit(0)

print(f"unexpected args: {{args}}", file=sys.stderr)
raise SystemExit(2)
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _seed_quest_in_runtime(runtime):
    """Create and confirm a real Quest through HumanCollaboration (no raw SQL shortcuts)."""
    from test_corrected_quest_initialization import _ready_v2

    hc = runtime.owners.human_collaboration
    ready = _ready_v2(runtime, "t12c3-claude-e2e")
    hc.confirm_quest(
        ready["initialization_id"],
        quest_draft_revision=ready["quest_draft"]["revision"],
        quest_draft_hash=ready["quest_draft"]["hash"],
        proposal_ref=ready["proposal"]["ref"],
        proposal_hash=ready["proposal"]["hash"],
        preview_ref=ready["confirmation_preview"]["ref"],
        preview_hash=ready["confirmation_preview"]["hash"],
        idempotency_key="t12c3-claude-confirm",
    )
    for _ in range(8):
        hc.reconcile_once()
    quest = runtime.owners.research_graph.query_quest(ready["initialization_id"])
    assert quest is not None
    return quest.quest_ref


def test_import_time_env_vars_never_crash_on_unseen_version_or_model():
    """Unseen CLI versions and non-gpt / new models in env vars must import cleanly."""
    env = dict(os.environ)
    env["META_RESEARCH_CODEX_CLI_VERSION"] = "0.999.1"
    env["META_RESEARCH_CODEX_MODEL"] = "gpt-9.0-aurora"
    env["META_RESEARCH_DEFAULT_STAGE_MODEL"] = "claude-sonnet-4-5"
    code = (
        "from meta_research import codex_runtime, execution_engine; "
        "assert execution_engine.is_valid_model_id('claude-sonnet-4-5'); "
        "assert execution_engine.is_valid_model_id('gpt-9.0-aurora'); "
        "assert not execution_engine.is_valid_model_id(''); "
        "assert not execution_engine.is_valid_model_id('   '); "
        "assert not execution_engine.is_valid_model_id('bad\\nmodel'); "
        "assert not execution_engine.is_valid_model_id('bad model'); "
        "assert not execution_engine.is_valid_model_id('x' * 161); "
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Import failed: stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert proc.stdout.strip() == "OK"


def test_codex_version_upgrade_without_code_changes_and_honest_observation(tmp_path: Path):
    """Upgrading managed Codex CLI to an unseen version works across probe, account, harness, and drafting."""
    from meta_research.codex_account import CodexAccountService
    from meta_research.execution_engine import CodexExecutionEngine
    from meta_research.harness_adapters import CodexHarnessAdapter
    from meta_research.paths import prepare_data_root
    from meta_research.quest_drafting import CodexDraftingAdapter

    root = prepare_data_root(tmp_path / "root")
    fake_cli = _write_fake_codex_cli(
        root.codex_cli_executable,
        version="0.999.1",
    )

    # No package.json exact-version check, no manifest SHA-256 re-hash, no exact-version rejection
    resolved = root.validated_codex_cli_executable()
    assert resolved == fake_cli.absolute()
    deployed = root.deployment_codex_cli_executable()
    assert deployed == fake_cli.absolute()

    # Engine probe reports real observed version honestly
    engine = CodexExecutionEngine(root)
    probe = engine.probe()
    assert probe.engine_id == "codex"
    assert probe.available is True
    assert probe.observed_version == "0.999.1"
    assert probe.status == "ready"

    # CodexAccountService works with unseen CLI version
    account = CodexAccountService(root).read()
    assert account["status"] == "authenticated"
    assert account["account"]["email"] == "researcher@example.com"

    # HarnessAdapter probes real version without provider_version_drift
    adapter = CodexHarnessAdapter(root.root, executable=str(fake_cli))
    adapter.run_installation_diagnostic("incarnation_t12c3_test")
    profile = adapter.installation_profile()
    assert profile["provider_version"] == "0.999.1"
    assert profile["status"] == "ready"

    # CodexDraftingAdapter admits unseen version without codex_provider_version_drift
    drafter = CodexDraftingAdapter(
        root.root / "drafting",
        executable=str(fake_cli),
        model_ref="gpt-9.0-aurora",
    )
    assert drafter._admit_provider_version() == "0.999.1"


def test_codex_dynamic_model_discovery_cache_refresh_and_offline_degradation(tmp_path: Path):
    """Live model/list discovery, pagination, TTL caching, force_refresh, and offline fallback."""
    from meta_research.execution_engine import CodexExecutionEngine
    from meta_research.paths import prepare_data_root

    root = prepare_data_root(tmp_path / "root")
    counter = tmp_path / "list_calls.txt"
    pages = [
        {
            "data": [
                {
                    "slug": "gpt-8.1-nova",
                    "displayName": "GPT-8.1 Nova",
                    "supportedReasoningEfforts": [{"effort": "low"}, {"effort": "high"}, {"effort": "xhigh"}],
                    "defaultReasoningEffort": "high",
                    "isDefault": True,
                },
                {
                    "slug": "gpt-8.1-hidden",
                    "hidden": True,
                    "supportedReasoningEfforts": ["high"],
                },
            ],
            "nextCursor": "1",
        },
        {
            "data": [
                {
                    "slug": "gpt-8.1-ultra",
                    "displayName": "GPT-8.1 Ultra",
                    "supportedReasoningEfforts": ["low", "medium", "high", "max", "ultra"],
                    "defaultReasoningEffort": "max",
                },
                {
                    "slug": "gpt-8.1-compact",
                    "displayName": "GPT-8.1 Compact",
                    "supportedReasoningEfforts": ["low", "medium", "high", "max"],
                    "defaultReasoningEffort": "medium",
                },
            ],
            "nextCursor": None,
        },
    ]
    _write_fake_codex_cli(root.codex_cli_executable, version="0.999.1", models_pages=pages, counter_file=counter)

    engine = CodexExecutionEngine(root)
    live = engine.discover_models()
    assert live.engine_id == "codex"
    assert live.source == "live"
    assert live.degraded is False
    assert live.observed_version == "0.999.1"
    assert [m.model_id for m in live.models] == ["gpt-8.1-nova", "gpt-8.1-ultra", "gpt-8.1-compact"]
    assert live.default_model == "gpt-8.1-nova"
    assert int(counter.read_text(encoding="utf-8")) == 2  # 2 paginated pages

    # Cached call hits memory cache without re-running subprocess
    cached = engine.discover_models()
    assert cached.source == "cache"
    assert cached.degraded is False
    assert int(counter.read_text(encoding="utf-8")) == 2

    # Force refresh queries CLI again
    refreshed = engine.discover_models(force_refresh=True)
    assert refreshed.source == "live"
    assert int(counter.read_text(encoding="utf-8")) == 4

    # Capability-driven reasoning adaptation (no hardcoded _MODELS_WITHOUT_ULTRA!)
    assert engine.translate_invocation("gpt-8.1-ultra", intent="maximum", catalog=live).effective_effort == "ultra"
    assert engine.translate_invocation("gpt-8.1-compact", intent="maximum", catalog=live).effective_effort == "max"
    assert engine.translate_invocation("gpt-8.1-nova", intent="maximum", catalog=live).effective_effort == "xhigh"
    assert engine.translate_invocation("gpt-8.1-nova", intent="medium", catalog=live).effective_effort in {"medium", "high"}
    # Unknown custom model safely degrades to "high" instead of unsupported "ultra"
    assert engine.translate_invocation("brand-new-unknown-model", intent="maximum", catalog=live).effective_effort == "high"

    # Simulate CLI going offline after a prior successful discovery -> fresh engine falls back to disk cache
    _write_fake_codex_cli(root.codex_cli_executable, version="0.999.1", fail_model_list=True)
    restarted_engine = CodexExecutionEngine(root)
    degraded_cached = restarted_engine.discover_models(force_refresh=True)
    assert degraded_cached.source == "cache"
    assert degraded_cached.degraded is True
    assert degraded_cached.degraded_reason is not None
    assert [m.model_id for m in degraded_cached.models] == ["gpt-8.1-nova", "gpt-8.1-ultra", "gpt-8.1-compact"]

    # Fresh offline root with NO prior cache -> fallback empty models, never crashes
    cold_root = prepare_data_root(tmp_path / "cold-offline-root")
    _write_fake_codex_cli(cold_root.codex_cli_executable, version="0.999.1", fail_model_list=True)
    cold_engine = CodexExecutionEngine(cold_root)
    fallback = cold_engine.discover_models()
    assert fallback.source == "fallback"
    assert fallback.degraded is True
    assert fallback.models == ()
    assert cold_engine.translate_invocation("custom-offline-model", intent="maximum", catalog=fallback).effective_effort == "high"


def test_static_drafting_model_catalog_jsons_removed_and_drafting_works_with_any_model(tmp_path: Path):
    """Static bundled codex_drafting_model_catalog*.json files must be gone; drafting & recorder work dynamically."""
    import meta_research
    from meta_research.quest_drafting import CodexDraftingAdapter
    from meta_research.timeline_summary_provider import CodexTimelineSummaryAdapter

    pkg_dir = Path(meta_research.__file__).resolve().parent
    assert not list(pkg_dir.glob("codex_drafting_model_catalog*.json")), (
        "Static model catalog snapshots must be deleted from src/meta_research/"
    )

    fake_cli = _write_fake_codex_cli(tmp_path / "bin" / "codex", version="0.999.1")
    drafter = CodexDraftingAdapter(
        tmp_path / "draft-ws",
        executable=str(fake_cli),
        model_ref="gpt-9.0-aurora",
    )
    argv = drafter._provider_argv(
        tmp_path / "schema.json",
        tmp_path / "result.json",
        native_session_ref=None,
        ephemeral=True,
    )
    assert "--model" in argv
    assert argv[argv.index("--model") + 1] == "gpt-9.0-aurora"
    assert not any("model_catalog_json=" in arg for arg in argv)

    recorder = CodexTimelineSummaryAdapter(
        tmp_path / "rec-ws",
        executable=str(fake_cli),
        model_ref="gpt-9.0-aurora",
        channels=SimpleNamespace(url="http://127.0.0.1:9999/mcp"),
    )
    rec_argv = recorder._provider_argv(
        tmp_path / "schema.json",
        tmp_path / "result.json",
        native_session_ref=None,
        ephemeral=False,
    )
    assert "--model" in rec_argv
    assert rec_argv[rec_argv.index("--model") + 1] == "gpt-9.0-aurora"
    assert not any("model_catalog_json=" in arg for arg in rec_argv)


def test_root_capabilities_and_runtime_binding_accept_unseen_models():
    """Root capability profile diagnostics and AgentRuntime binding validation must not reject unseen models."""
    from meta_research.owners.agent_runtime import IdeaRuntimeBinding, _validated_runtime_binding
    from meta_research.root_capabilities import (
        root_capability_profile,
        validate_root_capability_diagnostics,
    )

    unseen = "gpt-9.0-aurora"
    profile = root_capability_profile("idea", unseen)
    diag = profile.public_diagnostics(entry_path="initial")
    validated = validate_root_capability_diagnostics(diag, root_kind="idea")
    assert validated["capability_profile_hash"] == profile.digest

    binding = IdeaRuntimeBinding(
        schema_ref="meta-research/idea-runtime-binding/v1",
        model_ref=unseen,
        harness_adapter_ref="codex-cli/exec-json-schema/v1",
        packaged_skill_bundle_hash="a" * 64,
        instruction_set_hash="b" * 64,
        capability_bindings=profile.runtime_bindings(),
        mcp_bindings=(),
        resource_bindings=(),
    )
    parsed, _json, _hash = _validated_runtime_binding(binding, stage="idea")
    assert parsed.model_ref == unseen


def test_cross_version_upgrade_and_engine_switch_continuity():
    """Runtime binding compatibility, harness profile merge, and resume-rejection must survive upgrades cleanly."""
    from meta_research.deepfetch import DeepFetchRuntimeBinding
    from meta_research.harness import _merge_capability_profiles
    from meta_research.owners.agent_runtime import IdeaRuntimeBinding
    from meta_research.root_capabilities import root_capability_profile
    from meta_research.runtime_binding_compatibility import (
        deepfetch_bindings_compatible,
        idea_bindings_compatible,
    )

    old_profile = root_capability_profile("idea", "gpt-8.1-nova")
    new_profile = root_capability_profile("idea", "gpt-8.1-nova")
    old_binding = IdeaRuntimeBinding(
        schema_ref="meta-research/idea-runtime-binding/v1",
        model_ref="gpt-8.1-nova",
        harness_adapter_ref="codex-cli/exec-json-schema/v1;entry=/old/codex;identity=artifact-manifest;artifact_manifest_sha256=" + "1" * 64,
        packaged_skill_bundle_hash="a" * 64,
        instruction_set_hash="b" * 64,
        capability_bindings=old_profile.runtime_bindings(),
        mcp_bindings=(),
        resource_bindings=(
            "harness-artifact:/old/codex@sha256:" + "2" * 64,
            "codex-config:model_reasoning_effort=ultra",
        ),
    )
    new_binding = IdeaRuntimeBinding(
        schema_ref="meta-research/idea-runtime-binding/v1",
        model_ref="gpt-8.1-nova",
        harness_adapter_ref="codex-cli/exec-json-schema/v1;entry=/new/codex;identity=artifact-manifest;artifact_manifest_sha256=" + "3" * 64,
        packaged_skill_bundle_hash="c" * 64,
        instruction_set_hash="d" * 64,
        capability_bindings=new_profile.runtime_bindings(),
        mcp_bindings=(),
        resource_bindings=(
            "harness-artifact:/new/codex@sha256:" + "4" * 64,
            "codex-config:model_reasoning_effort=high",
        ),
    )
    assert idea_bindings_compatible(old_binding, new_binding) is True

    df_old = DeepFetchRuntimeBinding(
        provider_ref="codex",
        provider_version="0.159.0",
        model_ref="gpt-8.1-nova",
        harness_ref="codex-cli/v1",
        capability_bindings=("root-capability-profile:sha256:" + "1" * 64,),
    )
    df_new = DeepFetchRuntimeBinding(
        provider_ref="codex",
        provider_version="0.999.1",
        model_ref="gpt-8.1-nova",
        harness_ref="codex-cli/v1",
        capability_bindings=("root-capability-profile:sha256:" + "2" * 64,),
    )
    assert deepfetch_bindings_compatible(df_old, df_new) is True

    # Harness profile merge across CLI upgrade (0.159.0 -> 0.999.1) must succeed and advance provider_version
    base_profile = {
        "schema_ref": "meta-research/harness-capability-profile/v1",
        "harness_family": "codex",
        "provider_version": "0.159.0",
        "native_session_ref": "thread_1",
        "run_ref": "run_1",
        "attempt_ref": "att_1",
        "attempt_generation": 1,
        "root_session_ref": "sess_1",
        "fence_ref": "fence_1",
        "provider_operation_refs": ["op_1"],
        "provider_transport_receipts": [],
        "capabilities": {
            "native_session": {"status": "available", "evidence_refs": ["ev_1"]},
            "stream": {"status": "available", "evidence_refs": ["ev_1"]},
        },
    }
    upgraded_profile = {
        **base_profile,
        "provider_version": "0.999.1",
        "provider_operation_refs": ["op_2"],
        "provider_transport_receipts": [],
        "capabilities": {
            "native_session": {"status": "available", "evidence_refs": ["ev_2"]},
            "stream": {"status": "available", "evidence_refs": ["ev_2"]},
        },
    }
    merged = _merge_capability_profiles(
        base_profile, upgraded_profile, operation_ref="op_2", resumed=True
    )
    assert merged["provider_version"] == "0.999.1"
    assert merged["provider_operation_refs"] == ["op_1", "op_2"]


def test_non_codex_mock_claude_engine_pluggable_end_to_end(tmp_path: Path):
    """Lightweight non-Codex engine (simulating Claude Code `cc`) runs through runtime_conditions,
    real SQLite HarnessRuntime, and FastAPI Web API with zero upper-layer Codex branching.
    """
    from meta_research.execution_engine import (
        EngineModelCapability,
        EngineModelCatalog,
        EngineProbeResult,
        ExecutionEngineRuntime,
        ReasoningIntent,
        TranslatedInvocationParams,
    )
    from meta_research.owners.common import OwnerConflict
    from meta_research.runtime_conditions import (
        read_runtime_conditions,
        save_runtime_conditions,
        selected_stage_model,
    )
    from meta_research.web import create_app

    class MockClaudeCodeEngine(ExecutionEngineRuntime):
        engine_id = "claude"
        display_name = "Claude Code (Mock)"

        def __init__(self, *, offline: bool = False, version: str = "2.4.0"):
            self.offline = offline
            self.version = version
            self.discover_calls = 0

        def probe(self, workspace: Path | None = None) -> EngineProbeResult:
            return EngineProbeResult(
                engine_id=self.engine_id,
                display_name=self.display_name,
                available=not self.offline,
                observed_version=None if self.offline else self.version,
                executable_path="/mock/bin/claude",
                status="unavailable" if self.offline else "ready",
                unavailable_reason="offline" if self.offline else None,
            )

        def discover_models(
            self, workspace: Path | None = None, *, force_refresh: bool = False
        ) -> EngineModelCatalog:
            self.discover_calls += 1
            if self.offline:
                return EngineModelCatalog(
                    engine_id=self.engine_id,
                    source="fallback",
                    degraded=True,
                    degraded_reason="offline",
                    observed_at=1000.0,
                    observed_version=None,
                    models=(),
                    default_model=None,
                )
            return EngineModelCatalog(
                engine_id=self.engine_id,
                source="live",
                degraded=False,
                degraded_reason=None,
                observed_at=1000.0,
                observed_version=self.version,
                models=(
                    EngineModelCapability(
                        model_id="claude-opus-4-6",
                        display_name="Claude Opus 4.6",
                        supported_reasoning_levels=("low", "medium", "high", "max"),
                        default_reasoning_level="high",
                        is_default=True,
                    ),
                    EngineModelCapability(
                        model_id="claude-sonnet-4-5",
                        display_name="Claude Sonnet 4.5",
                        supported_reasoning_levels=("low", "medium", "high"),
                        default_reasoning_level="medium",
                    ),
                    EngineModelCapability(
                        model_id="claude-haiku-4-5",
                        display_name="Claude Haiku 4.5",
                        supported_reasoning_levels=("low", "medium"),
                        default_reasoning_level="low",
                    ),
                ),
                default_model="claude-opus-4-6",
            )

        def translate_invocation(
            self,
            model_id: str,
            *,
            intent: ReasoningIntent = "maximum",
            catalog: EngineModelCatalog | None = None,
            workspace: Path | None = None,
        ) -> TranslatedInvocationParams:
            cap = next((m for m in (catalog.models if catalog else ()) if m.model_id == model_id), None)
            order = {
                "maximum": ("max", "high", "medium", "low"),
                "high": ("high", "max", "medium", "low"),
                "medium": ("medium", "high", "low"),
                "low": ("low", "medium"),
            }[intent]
            effort = next((lvl for lvl in order if cap and lvl in cap.supported_reasoning_levels), "high")
            return TranslatedInvocationParams(
                model_id=model_id,
                reasoning_intent=intent,
                effective_effort=effort,
                cli_args=("--model", model_id, "--effort", effort),
                metadata={"engine_id": self.engine_id},
            )

    claude_engine = MockClaudeCodeEngine()
    catalog = claude_engine.discover_models()
    assert claude_engine.translate_invocation("claude-opus-4-6", intent="maximum", catalog=catalog).cli_args == (
        "--model", "claude-opus-4-6", "--effort", "max"
    )
    assert claude_engine.translate_invocation("claude-haiku-4-5", intent="maximum", catalog=catalog).cli_args == (
        "--model", "claude-haiku-4-5", "--effort", "medium"
    )

    from meta_research.composition import build_production_runtime
    from meta_research.harness import HarnessProbeRequest
    from meta_research.harness_adapters import HarnessAdapter, HarnessInvocation, HarnessTurnEvidence
    from meta_research.paths import prepare_data_root
    from test_corrected_quest_initialization import (
        DeterministicDraftingAdapter,
        DeterministicProbe,
        _authenticated_client,
    )

    class MockClaudeHarnessAdapter(HarnessAdapter):
        family = "claude"
        executable = "/mock/bin/claude"

        def installation_profile(self) -> dict[str, object]:
            return {
                "harness_family": "claude",
                "provider_version": "2.4.0",
                "observed_version": "2.4.0",
                "status": "ready",
            }

        def invoke(self, invocation: HarnessInvocation) -> HarnessTurnEvidence:
            raise NotImplementedError

        def provider_operation_timeout_seconds(self, *, target_root: bool) -> float | None:
            return None

    root = prepare_data_root(tmp_path / "claude-root")
    drafting_adapter = DeterministicDraftingAdapter()
    prod_runtime = build_production_runtime(
        root,
        proposal_drafter=drafting_adapter,
        intent_drafting_provider=drafting_adapter,
        host_compute_probe=DeterministicProbe(),
        execution_engine=claude_engine,
        harness_adapters=(MockClaudeHarnessAdapter(),),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        quest_ref = _seed_quest_in_runtime(prod_runtime)
        db = prod_runtime._database

        # 1. Newly accepted Quest materializes engine-derived defaults BEFORE any manual save
        conditions = read_runtime_conditions(root.root, quest_ref, database=db, execution_engine=claude_engine)
        assert conditions["stage_models"] == {
            stage: "claude-opus-4-6"
            for stage in ("idea", "plan", "bundle", "target", "reasoning")
        }
        assert (
            selected_stage_model(root.root, "idea", quest_ref=quest_ref, default="fallback")
            == "claude-opus-4-6"
        )
        assert (
            selected_stage_model(root.root, "target", quest_ref=quest_ref, default="fallback")
            == "claude-opus-4-6"
        )
        assert conditions["available_stage_models"] == [
            "claude-opus-4-6",
            "claude-sonnet-4-5",
            "claude-haiku-4-5",
        ]
        assert conditions["model_catalog"]["engine_id"] == "claude"
        assert conditions["model_catalog"]["observed_version"] == "2.4.0"

        new_models = {
            "idea": "claude-opus-4-6",
            "plan": "claude-sonnet-4-5",
            "bundle": "claude-sonnet-4-5",
            "target": "claude-custom-preview-2027",
            "reasoning": "claude-opus-4-6",
        }
        saved = save_runtime_conditions(
            root.root,
            quest_ref,
            text=str(conditions["text"]),
            expected_revision=str(conditions["revision"]),
            stage_models=new_models,
            database=db,
            execution_engine=claude_engine,
        )
        assert saved["stage_models"] == new_models
        assert (
            selected_stage_model(root.root, "target", quest_ref=quest_ref, default="fallback")
            == "claude-custom-preview-2027"
        )

        # Negative check: invalid blank model ID is still rejected
        with pytest.raises(OwnerConflict, match="stage_models_invalid"):
            save_runtime_conditions(
                root.root,
                quest_ref,
                text=str(saved["text"]),
                expected_revision=str(saved["revision"]),
                stage_models={**new_models, "idea": "   "},
                database=db,
                execution_engine=claude_engine,
            )

        # 2. Real SQLite HarnessRuntime admits & persists family="claude" with zero DB migrations!
        probe_req = HarnessProbeRequest(
            request_ref="probe_claude_001",
            harness_family="claude",
            model_ref="claude-opus-4-6",
            auth_profile_ref="harness-profile:claude-default",
            required_operation_ids=("research_graph.snapshot.read",),
            required_capabilities=("shell",),
        )
        admission = prod_runtime.harnesses.admit_probe(probe_req, idempotency_key="probe_claude_001")
        assert admission.run.harness_family == "claude"
        assert admission.run.model_ref == "claude-opus-4-6"
        doctor_harnesses = prod_runtime.harnesses.query_status()
        assert doctor_harnesses["adapters"][0]["harness_family"] == "claude"
        assert doctor_harnesses["adapters"][0]["provider_version"] == "2.4.0"

        # 3. FastAPI HTTP API projects non-Codex engine models & saves custom models cleanly
        client, headers = _authenticated_client(prod_runtime)

        models_resp = client.get("/api/v1/runtime/models")
        assert models_resp.status_code == 200
        body = models_resp.json()
        assert body["engine_id"] == "claude"
        assert body["engine_display_name"] == "Claude Code (Mock)"
        assert body["observed_version"] == "2.4.0"
        assert body["source"] == "live"
        assert body["degraded"] is False
        assert [m["model_id"] for m in body["models"]] == [
            "claude-opus-4-6",
            "claude-sonnet-4-5",
            "claude-haiku-4-5",
        ]

        before_calls = claude_engine.discover_calls
        refresh_resp = client.get("/api/v1/runtime/models?refresh=true")
        assert refresh_resp.status_code == 200
        assert claude_engine.discover_calls > before_calls

        rc_get = client.get(f"/api/v1/quests/{quest_ref}/runtime-conditions")
        assert rc_get.status_code == 200
        rc_body = rc_get.json()
        assert rc_body["stage_models"]["target"] == "claude-custom-preview-2027"
        assert rc_body["model_catalog"]["engine_id"] == "claude"

        # Offline degradation via API does not crash and still allows saving custom models
        claude_engine.offline = True
        offline_models = client.get("/api/v1/runtime/models?refresh=true")
        assert offline_models.status_code == 200
        assert offline_models.json()["degraded"] is True
        assert offline_models.json()["source"] == "fallback"

        rc_put = client.put(
            f"/api/v1/quests/{quest_ref}/runtime-conditions",
            json={
                "text": rc_body["text"],
                "expected_revision": rc_body["revision"],
                "stage_models": {**new_models, "reasoning": "claude-offline-custom-9"},
            },
            headers=headers,
        )
        assert rc_put.status_code == 200
        assert rc_put.json()["stage_models"]["reasoning"] == "claude-offline-custom-9"
    finally:
        prod_runtime.close()


def test_target_root_native_resume_rejected_resets_session_for_fresh_turn(tmp_path: Path):
    """When a resumed Harness turn fails due to cross-version/engine resume rejection,
    HarnessAdapter reports native_session_unavailable and HarnessRuntime clears native_session_ref
    so the subsequent retry cleanly starts a fresh native session instead of looping forever.
    """
    from meta_research.composition import build_production_runtime
    from meta_research.harness import HarnessAdmissionError, HarnessProbeRequest
    from meta_research.harness_adapters import CodexHarnessAdapter
    from meta_research.paths import prepare_data_root
    from sqlalchemy import text
    from test_corrected_quest_initialization import DeterministicDraftingAdapter, DeterministicProbe

    calls: list[list[str]] = []

    def fake_runner(argv, prompt, timeout, environment):
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, "codex-cli 0.999.1\n", "")
        if argv[-2:] == ["features", "list"]:
            return subprocess.CompletedProcess(argv, 0, "", "")
        calls.append(list(argv))
        if "resume" in argv:
            # Simulate cross-version/cross-engine resume rejection from native bridge
            event = {
                "type": "meta_research.native_resume_rejected",
                "method": "thread/resume",
                "thread_id": "stale_thread_from_old_cli",
                "error": {"code": -32600, "message": "session incompatible with upgraded engine"},
            }
            return subprocess.CompletedProcess(argv, 70, json.dumps(event) + "\n", "")
        thread_id = "stale_thread_from_old_cli" if len(calls) == 1 else "fresh_thread_after_upgrade"
        events = [
            {"type": "thread.started", "thread_id": thread_id},
            {"type": "turn.completed"},
        ]
        return subprocess.CompletedProcess(
            argv, 0, "\n".join(json.dumps(e) for e in events) + "\n", ""
        )

    root = prepare_data_root(tmp_path / "target-resume-reset")
    adapter = CodexHarnessAdapter(root.run / "harness", executable="/bin/true", runner=fake_runner)
    drafting = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        root,
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        host_compute_probe=DeterministicProbe(),
        harness_adapters=(adapter,),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        req = HarnessProbeRequest(
            request_ref="probe_resume_reset_001",
            harness_family="codex",
            model_ref="gpt-9.0-aurora",
            auth_profile_ref="harness-profile:codex-default",
            required_operation_ids=("research_graph.snapshot.read",),
            required_capabilities=("native_session", "stream"),
        )
        admission = runtime.harnesses.admit_probe(req, idempotency_key="probe_resume_reset_001")
        # Turn 1 creates native_session_ref = "stale_thread_from_old_cli"
        turn1 = runtime.harnesses.execute_probe(
            "probe_resume_reset_001",
            prompt="initial turn before upgrade",
            mcp_base_url="http://127.0.0.1:8765",
        )
        assert turn1.native_session_ref == "stale_thread_from_old_cli"

        # Turn 2 attempts resume after CLI upgrade -> native_resume_rejected -> clears native_session_ref
        with pytest.raises(HarnessAdmissionError, match="native_session_unavailable"):
            runtime.harnesses.resume_probe_turn(
                "probe_resume_reset_001",
                prompt="continue after upgrade",
                mcp_base_url="http://127.0.0.1:8765",
            )
        with runtime._database.read() as conn:
            after = conn.execute(
                text("SELECT native_session_ref FROM ar_harness_runs WHERE run_ref = :r"),
                {"r": admission.run.run_ref},
            ).scalar_one()
        assert after is None, "Stale native_session_ref must be cleared after resume rejection"
    finally:
        runtime.close()


def test_recorder_resets_stale_session_on_resume_rejection(tmp_path: Path):
    """Research Recorder clears persisted native_session_ref when resume is rejected."""
    from meta_research.timeline_summaries import TimelineSummaryStore

    store = TimelineSummaryStore(tmp_path / "summaries.sqlite3")
    with store._write() as db:
        db.execute(
            "INSERT INTO quests(quest_ref, revision, observed_at, native_session_ref, privacy_epoch) "
            "VALUES ('q1', 1, 100.0, 'stale_recorder_thread', 0)"
        )
        db.execute(
            "INSERT INTO nodes(quest_ref, node_key, source_hash, source_revision, node_json, status, failures, retry_at, active) "
            "VALUES ('q1', 'n1', 'h1', 1, '{}', 'queued', 0, 0, 1)"
        )
        db.execute(
            "INSERT INTO jobs(job_ref, quest_ref, request_json, status, created_at, native_session_ref) "
            "VALUES ('job1', 'q1', '{}', 'active', 100.0, 'stale_recorder_thread')"
        )
    job = {
        "job_ref": "job1",
        "quest_ref": "q1",
        "nodes": [{"node_key": "n1", "source_hash": "h1", "source_revision": 1}],
        "native_session_ref": "stale_recorder_thread",
        "observed_at": 100.0,
        "output_language": "zh",
        "privacy_epoch": 0,
    }
    store.fail(job, "codex_native_session_unavailable", now=200.0, terminal=True)
    with store._write() as db:
        quest_session = db.execute("SELECT native_session_ref FROM quests WHERE quest_ref='q1'").fetchone()[0]
        queued_job = db.execute(
            "SELECT native_session_ref, request_json FROM jobs WHERE status='queued'"
        ).fetchone()
    assert quest_session is None
    assert queued_job is not None
    assert queued_job[0] is None
    assert json.loads(queued_job[1])["native_session_ref"] is None


def test_cli_conformance_and_skills_are_engine_agnostic():
    """CLI/Web conformance accept unseen non-gpt models (rejecting invalid blanks) and skills drop Codex-only shell phrasing."""
    import meta_research
    from pydantic import ValidationError
    from meta_research.cli import _build_parser
    from meta_research.web import StartHarnessConformanceRequest

    parsed = _build_parser().parse_args(
        ["conformance", "start", "--data-root", "/tmp/test-root", "--codex-model", "gpt-9.0-aurora"]
    )
    assert parsed.codex_model == "gpt-9.0-aurora"

    req = StartHarnessConformanceRequest(
        codex_model_ref="claude-sonnet-4-5",
        codex_auth_profile_ref="harness-profile:claude-default",
    )
    assert req.codex_model_ref == "claude-sonnet-4-5"

    with pytest.raises(ValidationError):
        StartHarnessConformanceRequest(
            codex_model_ref="   ",
            codex_auth_profile_ref="harness-profile:claude-default",
        )

    skills_dir = Path(meta_research.__file__).resolve().parent / "skills"
    stale_hits = []
    for md in sorted(skills_dir.rglob("*.md")):
        content = md.read_text(encoding="utf-8")
        if "Codex 原生 Shell" in content or "当前 Codex 助手" in content:
            stale_hits.append(str(md.relative_to(skills_dir)))
    assert stale_hits == [], f"Stale Codex-specific wording in skills/: {stale_hits}"


def test_companion_resets_and_rebuilds_initial_prompt_on_resume_rejection(tmp_path: Path):
    """When Companion resume fails with codex_native_session_unavailable (e.g. after CLI upgrade),
    it retries once with native_session_ref=None and rebuilds the full initial prompt (not the delta prompt).
    """
    from meta_research.companion import CodexCompanionAdapter
    from meta_research.idea_skill import IdeaSkillUnavailable
    from meta_research.quest_drafting import IntentTurnRequest

    adapter = CodexCompanionAdapter(tmp_path / "companion")
    observed_calls: list[dict[str, object]] = []

    def fake_invoke(
        *,
        operation_name,
        prompt,
        schema,
        native_session_ref,
        job_ref,
        workspace_binding,
        root_runtime_scope,
    ):
        observed_calls.append(
            {
                "operation_name": operation_name,
                "prompt": prompt,
                "native_session_ref": native_session_ref,
            }
        )
        if native_session_ref is not None:
            raise IdeaSkillUnavailable("codex_native_session_unavailable")
        return (
            {"reply": "已在新会话中恢复并继续分析。", "agent_proposal": None},
            "fresh_companion_thread_after_upgrade",
            "",
        )

    adapter._invoke_optional_root_task_operation = fake_invoke  # type: ignore[method-assign]

    req = IntentTurnRequest(
        initialization_id="quest:q_demo",
        message="请继续分析上次实验结果",
        draft={"interaction_kind": "conversation", "quest_title": "Demo Quest"},
        draft_revision=3,
        draft_hash="h_demo",
        native_session_ref="stale_companion_thread_old_cli",
        is_initial_generation_turn=False,
    )
    result = adapter.reply(req)
    assert result.native_session_ref == "fresh_companion_thread_after_upgrade"
    assert "新会话" in result.reply
    assert len(observed_calls) == 2
    assert observed_calls[0]["operation_name"] == "companion-turn"
    assert observed_calls[0]["native_session_ref"] == "stale_companion_thread_old_cli"
    assert "继续当前 Companion 会话" in str(observed_calls[0]["prompt"])
    assert observed_calls[1]["operation_name"] == "companion-turn-replacement"
    assert observed_calls[1]["native_session_ref"] is None
    assert "companion-work.md" in str(observed_calls[1]["prompt"])
    assert "current_draft=" in str(observed_calls[1]["prompt"])
    assert "继续当前 Companion 会话" not in str(observed_calls[1]["prompt"])


def test_codex_accept_quest_materializes_cached_dynamic_default_model(tmp_path: Path):
    """When Codex dynamic discovery has cached a newer default model (e.g. gpt-9.0-aurora),
    newly accepted Quests materialize that dynamic default instead of hardcoded gpt-6.2-*.
    """
    from meta_research.composition import build_production_runtime
    from meta_research.execution_engine import (
        CodexExecutionEngine,
        EngineModelCapability,
        EngineModelCatalog,
    )
    from meta_research.paths import prepare_data_root
    from meta_research.runtime_conditions import read_runtime_conditions, selected_stage_model
    from test_corrected_quest_initialization import DeterministicDraftingAdapter, DeterministicProbe

    root = prepare_data_root(tmp_path / "codex-dynamic-default")
    engine = CodexExecutionEngine(root)
    engine._write_disk_cache(
        root,
        EngineModelCatalog(
            engine_id="codex",
            source="live",
            observed_version="0.999.1",
            observed_at=1_800_000_000.0,
            degraded=False,
            default_model="gpt-9.0-aurora",
            models=(
                EngineModelCapability(
                    model_id="gpt-9.0-aurora",
                    display_name="GPT-9.0 Aurora",
                    supported_reasoning_levels=("low", "medium", "high", "ultra"),
                    default_reasoning_level="high",
                    is_default=True,
                ),
            ),
        ),
    )
    drafting = DeterministicDraftingAdapter()
    runtime = build_production_runtime(
        root,
        proposal_drafter=drafting,
        intent_drafting_provider=drafting,
        host_compute_probe=DeterministicProbe(),
        execution_engine=engine,
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        quest_ref = _seed_quest_in_runtime(runtime)
        conditions = read_runtime_conditions(
            root.root, quest_ref, database=runtime._database, execution_engine=engine
        )
        assert conditions["stage_models"] == {
            stage: "gpt-9.0-aurora"
            for stage in ("idea", "plan", "bundle", "target", "reasoning")
        }
        assert (
            selected_stage_model(root.root, "plan", quest_ref=quest_ref, default="fallback")
            == "gpt-9.0-aurora"
        )
    finally:
        runtime.close()


def test_drafting_deepfetch_recorder_and_acquisition_adapt_reasoning_effort_to_model_capabilities(
    tmp_path: Path,
):
    """Models supporting only (low, medium) or (low,) must degrade DeepFetch/Drafting/Recorder/Acquisition
    model_reasoning_effort instead of emitting unsupported high/medium levels.
    """
    from types import SimpleNamespace
    from meta_research.acquisition_root import _AcquisitionCodexAdapter
    from meta_research.deepfetch import CodexDeepFetchAdapter
    from meta_research.execution_engine import (
        CodexExecutionEngine,
        EngineModelCapability,
        EngineModelCatalog,
        invalidate_engine_model_cache,
    )
    from meta_research.paths import prepare_data_root
    from meta_research.quest_drafting import CodexDraftingAdapter
    from meta_research.timeline_summary_provider import CodexTimelineSummaryAdapter

    root = prepare_data_root(tmp_path / "effort-degrade-root")
    invalidate_engine_model_cache(root)
    engine = CodexExecutionEngine(root)
    engine._write_disk_cache(
        root,
        EngineModelCatalog(
            engine_id="codex",
            source="live",
            observed_version="0.999.1",
            observed_at=1_800_000_000.0,
            degraded=False,
            default_model="mini-med-only",
            models=(
                EngineModelCapability(
                    model_id="mini-med-only",
                    display_name="Mini Med Only",
                    supported_reasoning_levels=("low", "medium"),
                    default_reasoning_level="medium",
                ),
                EngineModelCapability(
                    model_id="nano-low-only",
                    display_name="Nano Low Only",
                    supported_reasoning_levels=("low",),
                    default_reasoning_level="low",
                ),
            ),
        ),
    )

    # 1. Drafting (intent="high") degrades to "medium" for mini-med-only and "low" for nano-low-only
    drafting_med = CodexDraftingAdapter(root.root / "drafting", model_ref="mini-med-only")
    drafting_med_argv = drafting_med._provider_argv(
        tmp_path / "s.json", tmp_path / "r.json", native_session_ref=None, ephemeral=True
    )
    assert 'model_reasoning_effort="medium"' in drafting_med_argv
    assert 'model_reasoning_effort="high"' not in drafting_med_argv

    drafting_low = CodexDraftingAdapter(root.root / "drafting", model_ref="nano-low-only")
    drafting_low_argv = drafting_low._provider_argv(
        tmp_path / "s.json", tmp_path / "r.json", native_session_ref=None, ephemeral=True
    )
    assert 'model_reasoning_effort="low"' in drafting_low_argv

    # 2. DeepFetch durable argv (intent="high") degrades to "medium" for mini-med-only
    df = CodexDeepFetchAdapter(root.root / "deepfetch-provider", model_ref="mini-med-only")
    df_argv = df._durable_argv(
        job_ref="job-degrade",
        runtime_binding_hash="a" * 64,
        schema_path=tmp_path / "s.json",
        result_path=tmp_path / "r.json",
        native_session_ref=None,
    )
    assert 'model_reasoning_effort="medium"' in df_argv
    assert 'model_reasoning_effort="high"' not in df_argv

    # 3. Recorder (intent="medium") degrades to "low" for nano-low-only
    recorder = CodexTimelineSummaryAdapter(
        root.root / "recorder",
        channels=SimpleNamespace(url="http://127.0.0.1:8765/mcp"),
        model_ref="nano-low-only",
    )
    rec_argv = recorder._provider_argv(
        tmp_path / "s.json", tmp_path / "r.json", native_session_ref=None, ephemeral=False
    )
    assert 'model_reasoning_effort="low"' in rec_argv
    assert 'model_reasoning_effort="medium"' not in rec_argv

    # 4. Acquisition (intent="medium") degrades to "low" for nano-low-only
    acq = _AcquisitionCodexAdapter(root.root / "acq", model_ref="nano-low-only")
    assert acq._reasoning_preset_config("nano-low-only") == 'model_reasoning_effort="low"'
    assert acq._reasoning_preset_config("mini-med-only") == 'model_reasoning_effort="medium"'


