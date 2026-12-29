from __future__ import annotations

import json
import os
from pathlib import Path

from meta_research.execution_engine import (
    CodexExecutionEngine,
    EngineModelCatalog,
    RESEARCH_STAGES,
    ReasoningIntent,
    configured_default_model_env,
    execution_engine_for_root,
    is_valid_model_id,
)

DEFAULT_STAGE_MODEL = "gpt-6.2-sol"


def configured_codex_model() -> str:
    """Resolve the active default model from env overrides without any static whitelist."""
    return configured_default_model_env(stage_default=False, fallback=DEFAULT_STAGE_MODEL)


def configured_default_stage_models() -> dict[str, str]:
    """Build default per-stage models dynamically without static whitelist enforcement."""
    non_astra = configured_default_model_env(stage_default=True, fallback=DEFAULT_STAGE_MODEL)
    explicit_all = bool(
        os.environ.get("META_RESEARCH_MODEL", "").strip()
        or os.environ.get("META_RESEARCH_STAGE_MODEL", "").strip()
    )
    strategic = non_astra if explicit_all else "gpt-6.2-astra"
    return {
        "idea": strategic,
        "plan": non_astra,
        "bundle": non_astra,
        "target": non_astra,
        "reasoning": strategic,
    }


CODEX_MODEL_REF = configured_codex_model()
DEFAULT_STAGE_MODELS: dict[str, str] = configured_default_stage_models()

# Reasoning presets & intent defaults (adapted dynamically per model capability when known).
CODEX_REASONING_EFFORT = "high"
CODEX_ROOT_REASONING_PRESET = "high"
CODEX_COLLABORATION_MODE = "ultra"


def codex_reasoning_effort(
    model_ref: str,
    *,
    intent: ReasoningIntent = "maximum",
    workspace: Path | str | None = None,
    catalog: EngineModelCatalog | None = None,
) -> str:
    """Resolve Codex reasoning effort dynamically from discovered capabilities (safe fallback: high)."""
    engine = (
        execution_engine_for_root(Path(workspace))
        if workspace is not None and catalog is None
        else CodexExecutionEngine(None)
    )
    translated = engine.translate_invocation(
        model_ref,
        intent=intent,
        catalog=catalog,
        workspace=Path(workspace) if workspace is not None else None,
    )
    return translated.effective_effort or "high"


def codex_root_reasoning_preset(
    model_ref: str,
    *,
    workspace: Path | str | None = None,
    catalog: EngineModelCatalog | None = None,
) -> str:
    return codex_reasoning_effort(
        model_ref,
        intent="maximum",
        workspace=workspace,
        catalog=catalog,
    )


def codex_root_reasoning_preset_config(
    model_ref: str,
    *,
    workspace: Path | str | None = None,
    catalog: EngineModelCatalog | None = None,
) -> str:
    return f'model_reasoning_effort="{codex_root_reasoning_preset(model_ref, workspace=workspace, catalog=catalog)}"'


CODEX_REASONING_EFFORT_CONFIG = f'model_reasoning_effort="{CODEX_REASONING_EFFORT}"'
CODEX_ROOT_REASONING_PRESET_CONFIG = (
    f'model_reasoning_effort="{CODEX_ROOT_REASONING_PRESET}"'
)
CODEX_REASONING_SUMMARY = "concise"
CODEX_REASONING_SUMMARY_CONFIG = f'model_reasoning_summary="{CODEX_REASONING_SUMMARY}"'
CODEX_REASONING_EFFORT_BINDING = (
    f"codex-effective:reasoning.effort={CODEX_REASONING_EFFORT}"
)
CODEX_ACQUISITION_REASONING_EFFORT = "medium"
CODEX_ACQUISITION_REASONING_EFFORT_CONFIG = (
    f'model_reasoning_effort="{CODEX_ACQUISITION_REASONING_EFFORT}"'
)
CODEX_DEEPFETCH_REASONING_EFFORT = "high"
CODEX_DEEPFETCH_REASONING_EFFORT_CONFIG = (
    f'model_reasoning_effort="{CODEX_DEEPFETCH_REASONING_EFFORT}"'
)
CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_SECONDS = 1800
CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_CONFIG = (
    f"mcp_servers.meta_research.tool_timeout_sec={CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_SECONDS}"
)

SUPPORTED_CODEX_SERVICE_TIERS: tuple[str, ...] = (
    "fast",
    "priority",
    "ultrafast",
    "standard",
)
DEFAULT_CODEX_SERVICE_TIER = "fast"


def _configured_service_tier() -> str:
    raw = os.environ.get("META_RESEARCH_CODEX_SERVICE_TIER")
    if raw is None or not raw.strip():
        return DEFAULT_CODEX_SERVICE_TIER
    normalized = raw.strip().lower()
    if normalized not in SUPPORTED_CODEX_SERVICE_TIERS:
        supported = ", ".join(SUPPORTED_CODEX_SERVICE_TIERS)
        raise ValueError(
            f"Unsupported META_RESEARCH_CODEX_SERVICE_TIER={raw!r}; expected one of: {supported}"
        )
    return normalized


CODEX_SERVICE_TIER = _configured_service_tier()


def read_codex_fast_mode(workspace: Path | str | None = None) -> bool:
    """Read next-turn Codex Fast preference from user-preferences.json without altering immutable bindings."""

    if workspace is None:
        return True
    current = Path(workspace).absolute()
    for directory in (current, *current.parents):
        if (directory / "data-root.json").is_file():
            try:
                preference = json.loads(
                    (directory / "user-preferences.json").read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                return True
            if isinstance(preference, dict) and isinstance(
                preference.get("codex_fast_mode"), bool
            ):
                return preference["codex_fast_mode"]
            return True
    return True


def codex_service_tier_arguments(workspace: Path | str | None = None) -> tuple[str, ...]:
    """Return Codex CLI service_tier flags for the next turn when fast mode is enabled."""

    if CODEX_SERVICE_TIER == "standard" or not read_codex_fast_mode(workspace):
        return ()
    return ("--config", f'service_tier="{CODEX_SERVICE_TIER}"')


__all__ = [
    "CODEX_ACQUISITION_REASONING_EFFORT",
    "CODEX_ACQUISITION_REASONING_EFFORT_CONFIG",
    "CODEX_COLLABORATION_MODE",
    "CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_CONFIG",
    "CODEX_DEEPFETCH_MCP_TOOL_TIMEOUT_SECONDS",
    "CODEX_DEEPFETCH_REASONING_EFFORT",
    "CODEX_DEEPFETCH_REASONING_EFFORT_CONFIG",
    "CODEX_MODEL_REF",
    "CODEX_REASONING_EFFORT",
    "CODEX_REASONING_EFFORT_BINDING",
    "CODEX_REASONING_EFFORT_CONFIG",
    "CODEX_REASONING_SUMMARY",
    "CODEX_REASONING_SUMMARY_CONFIG",
    "CODEX_ROOT_REASONING_PRESET",
    "CODEX_ROOT_REASONING_PRESET_CONFIG",
    "CODEX_SERVICE_TIER",
    "DEFAULT_CODEX_SERVICE_TIER",
    "DEFAULT_STAGE_MODEL",
    "DEFAULT_STAGE_MODELS",
    "RESEARCH_STAGES",
    "SUPPORTED_CODEX_SERVICE_TIERS",
    "codex_reasoning_effort",
    "codex_root_reasoning_preset",
    "codex_root_reasoning_preset_config",
    "codex_service_tier_arguments",
    "configured_codex_model",
    "configured_default_stage_models",
    "is_valid_model_id",
    "read_codex_fast_mode",
]
