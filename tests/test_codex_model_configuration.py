from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
import pytest


def _run_python(code: str, env_updates: dict[str, str | None]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    for key, value in env_updates.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return subprocess.run(
        [sys.executable, "-B", "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    "model_env,expected_model",
    [
        (None, "gpt-6.2-sol"),
        ("gpt-5.6-sol", "gpt-5.6-sol"),
        ("gpt-6.2-astra", "gpt-6.2-astra"),
        ("gpt-9.0-unseen-future", "gpt-9.0-unseen-future"),
        ("claude-sonnet-4-5", "claude-sonnet-4-5"),
    ],
)
def test_any_valid_deployment_model_reaches_roots_without_static_whitelist(
    model_env: str | None, expected_model: str
) -> None:
    code = """
import json
from meta_research.codex_runtime import CODEX_MODEL_REF, DEFAULT_STAGE_MODELS
from meta_research.root_capabilities import root_capability_profile
from meta_research.web import StartHarnessConformanceRequest

req = StartHarnessConformanceRequest(
    codex_model_ref=CODEX_MODEL_REF,
    codex_auth_profile_ref="harness-profile:codex-default",
)
profile = root_capability_profile("idea", CODEX_MODEL_REF)
print(json.dumps({
    "model": CODEX_MODEL_REF,
    "conformance_model": req.codex_model_ref,
    "profile_model": profile.model_ref,
    "stages": DEFAULT_STAGE_MODELS,
}))
"""
    proc = _run_python(
        code,
        {
            "META_RESEARCH_CODEX_MODEL": model_env,
            "META_RESEARCH_MODEL": None,
            "META_RESEARCH_DEFAULT_STAGE_MODEL": None,
            "META_RESEARCH_STAGE_MODEL": None,
        },
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["model"] == expected_model
    assert payload["conformance_model"] == expected_model
    assert payload["profile_model"] == expected_model


def test_stage_models_follow_default_stage_override_and_accept_unseen_models() -> None:
    code = """
import json
from meta_research.codex_runtime import DEFAULT_STAGE_MODELS
print(json.dumps(DEFAULT_STAGE_MODELS))
"""
    proc = _run_python(
        code,
        {
            "META_RESEARCH_DEFAULT_STAGE_MODEL": "gpt-7.5-nova",
            "META_RESEARCH_STAGE_MODEL": None,
            "META_RESEARCH_MODEL": None,
            "META_RESEARCH_CODEX_MODEL": None,
        },
    )
    assert proc.returncode == 0, proc.stderr
    stages = json.loads(proc.stdout)
    assert stages == {
        "idea": "gpt-6.2-astra",
        "plan": "gpt-7.5-nova",
        "bundle": "gpt-7.5-nova",
        "target": "gpt-7.5-nova",
        "reasoning": "gpt-6.2-astra",
    }

    proc_all = _run_python(
        code,
        {
            "META_RESEARCH_MODEL": "claude-opus-4-6",
            "META_RESEARCH_DEFAULT_STAGE_MODEL": None,
            "META_RESEARCH_STAGE_MODEL": None,
            "META_RESEARCH_CODEX_MODEL": None,
        },
    )
    assert proc_all.returncode == 0, proc_all.stderr
    assert json.loads(proc_all.stdout) == {
        stage: "claude-opus-4-6"
        for stage in ("idea", "plan", "bundle", "target", "reasoning")
    }
