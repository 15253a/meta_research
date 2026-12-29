"""Engine-agnostic execution runtime interface and default Codex engine adapter.

Upper layers (runtime conditions, stage scheduling, harness runtime, ledgers,
CLI, and Web API) depend only on the engine-agnostic abstractions defined here:
- ``ExecutionEngineRuntime``
- ``EngineProbeResult`` / ``EngineModelCapability`` / ``EngineModelCatalog``
- ``ReasoningIntent`` / ``TranslatedInvocationParams``
- ``is_valid_model_id``

Engine-specific probing, CLI version parsing, dynamic model discovery, cache /
offline degradation, and reasoning-effort parameter translation live strictly
inside concrete engine adapters (such as ``CodexExecutionEngine``).
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Mapping

from meta_research.paths import DataRoot

RESEARCH_STAGES: tuple[str, ...] = ("idea", "plan", "bundle", "target", "reasoning")
ReasoningIntent = Literal["low", "medium", "high", "maximum"]

_MODEL_ID_MAX_LEN = 160
_SEMVER_RE = re.compile(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")
_CACHE_SCHEMA = "meta-research/engine-model-catalog-cache/v1"
_DEFAULT_CACHE_TTL_SECONDS = 60.0
_MAX_DISCOVERY_PAGES = 20
_DEFAULT_CODEX_FALLBACK_MODEL = "gpt-6.2-sol"
_DEFAULT_CODEX_REASONING_FALLBACK: dict[ReasoningIntent, str] = {
    "maximum": "high",
    "high": "high",
    "medium": "medium",
    "low": "low",
}
_CODEX_INTENT_PREFERENCES: dict[ReasoningIntent, tuple[str, ...]] = {
    "maximum": ("ultra", "max", "xhigh", "high", "medium", "low"),
    "high": ("high", "max", "xhigh", "ultra", "medium", "low"),
    "medium": ("medium", "high", "low", "max", "xhigh", "ultra"),
    "low": ("low", "minimal", "medium", "high"),
}


def is_valid_model_id(value: object) -> bool:
    """Syntax-only model identifier validation (engine- and vendor-agnostic)."""
    if not isinstance(value, str):
        return False
    if not value or len(value) > _MODEL_ID_MAX_LEN:
        return False
    if value != value.strip():
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    return True


def parse_observed_version(raw: str | None) -> str | None:
    """Extract an observed CLI version string from ``--version`` stdout."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    match = _SEMVER_RE.search(text)
    if match is not None:
        return match.group(0)
    first_line = text.splitlines()[0].strip()
    if not first_line:
        return None
    cleaned = "".join(ch for ch in first_line if 32 <= ord(ch) < 127).strip()
    return cleaned[:64] or None


def configured_default_model_env(
    *,
    stage_default: bool = False,
    fallback: str = _DEFAULT_CODEX_FALLBACK_MODEL,
) -> str:
    """Read optional default model env overrides without any static whitelist."""
    env_keys = (
        (
            "META_RESEARCH_DEFAULT_STAGE_MODEL",
            "META_RESEARCH_STAGE_MODEL",
            "META_RESEARCH_MODEL",
            "META_RESEARCH_CODEX_MODEL",
        )
        if stage_default
        else (
            "META_RESEARCH_MODEL",
            "META_RESEARCH_CODEX_MODEL",
            "META_RESEARCH_DEFAULT_STAGE_MODEL",
        )
    )
    for key in env_keys:
        raw = os.environ.get(key)
        if raw is None or not raw.strip():
            continue
        candidate = raw.strip()
        if is_valid_model_id(candidate):
            return candidate
    return fallback


@dataclass(frozen=True)
class EngineProbeResult:
    engine_id: str
    display_name: str
    available: bool
    observed_version: str | None
    executable_path: str | None
    status: Literal["ready", "unavailable"]
    unavailable_reason: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "engine_id": self.engine_id,
            "display_name": self.display_name,
            "available": self.available,
            "observed_version": self.observed_version,
            "executable_path": self.executable_path,
            "status": self.status,
            "unavailable_reason": self.unavailable_reason,
        }


@dataclass(frozen=True)
class EngineModelCapability:
    model_id: str
    display_name: str | None = None
    description: str | None = None
    supported_reasoning_levels: tuple[str, ...] = ()
    default_reasoning_level: str | None = None
    is_default: bool = False
    hidden: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "display_name": self.display_name or self.model_id,
            "description": self.description,
            "supported_reasoning_levels": list(self.supported_reasoning_levels),
            "default_reasoning_level": self.default_reasoning_level,
            "is_default": self.is_default,
        }


@dataclass(frozen=True)
class EngineModelCatalog:
    engine_id: str
    source: Literal["live", "cache", "fallback"]
    degraded: bool
    degraded_reason: str | None = None
    observed_at: float | None = None
    observed_version: str | None = None
    models: tuple[EngineModelCapability, ...] = ()
    default_model: str | None = None

    @property
    def visible_models(self) -> tuple[EngineModelCapability, ...]:
        return tuple(model for model in self.models if not model.hidden)

    @property
    def model_ids(self) -> list[str]:
        return [model.model_id for model in self.visible_models]

    def find(self, model_id: str) -> EngineModelCapability | None:
        for model in self.models:
            if model.model_id == model_id:
                return model
        return None

    def as_dict(self, *, engine_display_name: str | None = None, engine_status: str | None = None) -> dict[str, object]:
        payload: dict[str, object] = {
            "engine_id": self.engine_id,
            "engine_display_name": engine_display_name or self.engine_id,
            "engine_status": engine_status or ("unavailable" if self.degraded and self.source == "fallback" else "ready"),
            "observed_version": self.observed_version,
            "source": self.source,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
            "observed_at": self.observed_at,
            "default_model": self.default_model,
            "models": [model.as_dict() for model in self.visible_models],
        }
        return payload


@dataclass(frozen=True)
class TranslatedInvocationParams:
    model_id: str
    reasoning_intent: ReasoningIntent
    effective_effort: str | None
    cli_args: tuple[str, ...]
    metadata: Mapping[str, str]


class ExecutionEngineRuntime(ABC):
    """Engine-agnostic execution runtime contract."""

    engine_id: str
    display_name: str

    @abstractmethod
    def probe(self, workspace: Path | None = None) -> EngineProbeResult:
        """Probe binary availability and real observed version."""

    @abstractmethod
    def discover_models(
        self, workspace: Path | None = None, *, force_refresh: bool = False
    ) -> EngineModelCatalog:
        """Dynamically discover models and capabilities with graceful fallback."""

    @abstractmethod
    def translate_invocation(
        self,
        model_id: str,
        *,
        intent: ReasoningIntent = "maximum",
        catalog: EngineModelCatalog | None = None,
        workspace: Path | None = None,
    ) -> TranslatedInvocationParams:
        """Translate abstract reasoning intent and model_id to engine CLI args."""

    def invalidate_model_cache(self) -> None:
        """Clear in-memory cached model catalog (e.g., after login/logout)."""

    def resolve_default_model(
        self,
        stage: str | None = None,
        *,
        catalog: EngineModelCatalog | None = None,
        workspace: Path | None = None,
    ) -> str:
        env_model = configured_default_model_env(stage_default=(stage is not None), fallback="")
        if env_model:
            return env_model
        active_catalog = (
            catalog if catalog is not None else self.discover_models(workspace)
        )
        if active_catalog is not None:
            if active_catalog.default_model and is_valid_model_id(active_catalog.default_model):
                return active_catalog.default_model
            visible = active_catalog.visible_models
            if visible:
                return visible[0].model_id
        return _DEFAULT_CODEX_FALLBACK_MODEL

    def resolve_default_stage_models(
        self,
        *,
        catalog: EngineModelCatalog | None = None,
        workspace: Path | None = None,
    ) -> dict[str, str]:
        base = self.resolve_default_model(stage="plan", catalog=catalog, workspace=workspace)
        return {stage: base for stage in RESEARCH_STAGES}

    def resolve_catalog_and_view(
        self, *, force_refresh: bool = False, workspace: Path | None = None
    ) -> tuple[EngineModelCatalog, dict[str, object]]:
        probe_result = self.probe(workspace)
        catalog = self.discover_models(workspace, force_refresh=force_refresh)
        observed_version = catalog.observed_version or probe_result.observed_version
        if observed_version != catalog.observed_version:
            catalog = replace(catalog, observed_version=observed_version)
        return catalog, catalog.as_dict(
            engine_display_name=self.display_name,
            engine_status=probe_result.status,
        )

    def runtime_models_view(
        self, *, force_refresh: bool = False, workspace: Path | None = None
    ) -> dict[str, object]:
        return self.resolve_catalog_and_view(
            force_refresh=force_refresh, workspace=workspace
        )[1]


def _find_data_root(workspace: Path | DataRoot | None) -> DataRoot | None:
    if isinstance(workspace, DataRoot):
        return workspace
    if workspace is None:
        return None
    current = Path(workspace).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "data-root.json").is_file():
            return DataRoot(candidate)
    return None


def _parse_reasoning_levels(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    levels: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        effort: object = None
        if isinstance(entry, str):
            effort = entry
        elif isinstance(entry, dict):
            effort = (
                entry.get("effort")
                or entry.get("reasoningEffort")
                or entry.get("reasoning_effort")
                or entry.get("id")
                or entry.get("level")
            )
        if isinstance(effort, str):
            normalized = effort.strip().lower()
            if normalized and normalized not in seen and len(normalized) <= 32:
                seen.add(normalized)
                levels.append(normalized)
    return tuple(levels)


def _parse_codex_model_entry(entry: object) -> EngineModelCapability | None:
    if not isinstance(entry, dict):
        return None
    raw_id = entry.get("slug") or entry.get("id") or entry.get("model")
    if not isinstance(raw_id, str):
        return None
    model_id = raw_id.strip()
    if not is_valid_model_id(model_id):
        return None
    visibility = str(entry.get("visibility") or "").strip().lower()
    hidden = bool(entry.get("hidden")) or visibility in {"hide", "hidden", "none"}
    display_name = entry.get("displayName") or entry.get("display_name")
    if not isinstance(display_name, str) or not display_name.strip():
        display_name = None
    else:
        display_name = display_name.strip()[:160]
    description = entry.get("description")
    if not isinstance(description, str) or not description.strip():
        description = None
    else:
        description = description.strip()[:512]
    levels = _parse_reasoning_levels(
        entry.get("supportedReasoningEfforts")
        or entry.get("supported_reasoning_levels")
        or entry.get("reasoningEfforts")
    )
    default_level = entry.get("defaultReasoningEffort") or entry.get("default_reasoning_level")
    if isinstance(default_level, str) and default_level.strip():
        default_level = default_level.strip().lower()[:32]
    else:
        default_level = None
    is_default = bool(entry.get("isDefault") or entry.get("is_default"))
    return EngineModelCapability(
        model_id=model_id,
        display_name=display_name,
        description=description,
        supported_reasoning_levels=levels,
        default_reasoning_level=default_level,
        is_default=is_default,
        hidden=hidden,
    )


class CodexExecutionEngine(ExecutionEngineRuntime):
    """Default execution engine adapter for Codex CLI (version-unlocked & dynamic)."""

    engine_id = "codex"
    display_name = "Codex CLI"

    def __init__(
        self,
        root: DataRoot | Path | None = None,
        *,
        executable: str | Path | None = None,
        cache_ttl_seconds: float = _DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self._root = _find_data_root(root)
        self._explicit_executable = str(executable) if executable is not None else None
        self._cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._cache_lock = threading.RLock()
        self._cached_catalog: EngineModelCatalog | None = None
        self._cached_monotonic: float = 0.0

    def _effective_root(self, workspace: Path | None = None) -> DataRoot | None:
        if self._root is not None:
            return self._root
        return _find_data_root(workspace)

    def _resolve_executable(self, root: DataRoot | None) -> tuple[str | None, str | None]:
        if self._explicit_executable:
            return self._explicit_executable, None
        if root is not None:
            from meta_research.paths import DataRootError

            try:
                path = root.validated_codex_cli_executable()
            except DataRootError:
                return None, "engine_executable_invalid"
            return str(path), None
        found = shutil.which("codex")
        if found:
            return found, None
        return None, "engine_unavailable"

    def _subprocess_env(self, root: DataRoot | None) -> dict[str, str]:
        env = dict(os.environ)
        if root is not None:
            env.update(root.codex_environment)
        return env

    def _disk_cache_path(self, root: DataRoot | None) -> Path | None:
        if root is None:
            return None
        return root.run / "engine-model-catalog-cache.json"

    def _read_disk_cache(self, root: DataRoot | None) -> EngineModelCatalog | None:
        path = self._disk_cache_path(root)
        if path is None or not path.is_file() or path.is_symlink():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict) or raw.get("schema") != _CACHE_SCHEMA or raw.get("engine_id") != self.engine_id:
            return None
        raw_models = raw.get("models")
        if not isinstance(raw_models, list):
            return None
        parsed: list[EngineModelCapability] = []
        seen: set[str] = set()
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            model_id = item.get("model_id")
            if not is_valid_model_id(model_id) or model_id in seen:
                continue
            seen.add(model_id)
            levels = _parse_reasoning_levels(item.get("supported_reasoning_levels"))
            default_level = item.get("default_reasoning_level")
            parsed.append(
                EngineModelCapability(
                    model_id=model_id,
                    display_name=item.get("display_name") if isinstance(item.get("display_name"), str) else None,
                    description=item.get("description") if isinstance(item.get("description"), str) else None,
                    supported_reasoning_levels=levels,
                    default_reasoning_level=default_level if isinstance(default_level, str) else None,
                    is_default=bool(item.get("is_default")),
                    hidden=False,
                )
            )
        if not parsed:
            return None
        default_model = raw.get("default_model")
        if not is_valid_model_id(default_model):
            default_model = parsed[0].model_id
        observed_at = raw.get("observed_at")
        observed_version = raw.get("observed_version")
        return EngineModelCatalog(
            engine_id=self.engine_id,
            source="cache",
            degraded=False,
            degraded_reason=None,
            observed_at=float(observed_at) if isinstance(observed_at, (int, float)) else None,
            observed_version=observed_version if isinstance(observed_version, str) else None,
            models=tuple(parsed),
            default_model=default_model,
        )

    def _write_disk_cache(self, root: DataRoot | None, catalog: EngineModelCatalog) -> None:
        path = self._disk_cache_path(root)
        if path is None or not catalog.visible_models:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            payload = {
                "schema": _CACHE_SCHEMA,
                "engine_id": self.engine_id,
                "observed_at": catalog.observed_at,
                "observed_version": catalog.observed_version,
                "default_model": catalog.default_model,
                "models": [model.as_dict() for model in catalog.visible_models],
            }
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def invalidate_model_cache(self) -> None:
        with self._cache_lock:
            self._cached_catalog = None
            self._cached_monotonic = 0.0

    def probe(self, workspace: Path | None = None) -> EngineProbeResult:
        root = self._effective_root(workspace)
        executable, resolve_error = self._resolve_executable(root)
        if executable is None:
            return EngineProbeResult(
                engine_id=self.engine_id,
                display_name=self.display_name,
                available=False,
                observed_version=None,
                executable_path=None,
                status="unavailable",
                unavailable_reason=resolve_error or "engine_unavailable",
            )
        try:
            completed = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                text=True,
                env=self._subprocess_env(root),
                timeout=10,
                check=False,
            )
        except FileNotFoundError:
            return EngineProbeResult(
                engine_id=self.engine_id,
                display_name=self.display_name,
                available=False,
                observed_version=None,
                executable_path=executable,
                status="unavailable",
                unavailable_reason="provider_unavailable",
            )
        except (OSError, subprocess.TimeoutExpired):
            return EngineProbeResult(
                engine_id=self.engine_id,
                display_name=self.display_name,
                available=False,
                observed_version=None,
                executable_path=executable,
                status="unavailable",
                unavailable_reason="provider_version_unavailable",
            )
        observed = parse_observed_version(completed.stdout) if completed.returncode == 0 else None
        if completed.returncode != 0 or observed is None:
            return EngineProbeResult(
                engine_id=self.engine_id,
                display_name=self.display_name,
                available=False,
                observed_version=None,
                executable_path=executable,
                status="unavailable",
                unavailable_reason="provider_version_unavailable",
            )
        return EngineProbeResult(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=True,
            observed_version=observed,
            executable_path=executable,
            status="ready",
            unavailable_reason=None,
        )

    def _degraded_catalog(
        self,
        root: DataRoot | None,
        *,
        reason: str,
        observed_version: str | None = None,
    ) -> EngineModelCatalog:
        with self._cache_lock:
            prior = self._cached_catalog
        if prior is None or not prior.visible_models:
            prior = self._read_disk_cache(root)
        if prior is not None and prior.visible_models:
            return EngineModelCatalog(
                engine_id=self.engine_id,
                source="cache",
                degraded=True,
                degraded_reason=reason,
                observed_at=prior.observed_at,
                observed_version=observed_version or prior.observed_version,
                models=prior.visible_models,
                default_model=prior.default_model,
            )
        return EngineModelCatalog(
            engine_id=self.engine_id,
            source="fallback",
            degraded=True,
            degraded_reason=reason,
            observed_at=None,
            observed_version=observed_version,
            models=(),
            default_model=None,
        )

    def discover_models(
        self, workspace: Path | None = None, *, force_refresh: bool = False
    ) -> EngineModelCatalog:
        root = self._effective_root(workspace)
        now_mono = time.monotonic()
        if not force_refresh and self._cache_ttl_seconds > 0:
            with self._cache_lock:
                if (
                    self._cached_catalog is not None
                    and not self._cached_catalog.degraded
                    and (now_mono - self._cached_monotonic) < self._cache_ttl_seconds
                ):
                    return replace(self._cached_catalog, source="cache")

        probe_result = self.probe(workspace)
        if not probe_result.available or not probe_result.executable_path:
            return self._degraded_catalog(
                root,
                reason=probe_result.unavailable_reason or "engine_unavailable",
                observed_version=probe_result.observed_version,
            )

        if root is not None:
            from meta_research.codex_account import CodexAccountStateError, ensure_codex_account_current

            try:
                ensure_codex_account_current(root.codex_home)
            except CodexAccountStateError as error:
                return self._degraded_catalog(
                    root,
                    reason=error.code,
                    observed_version=probe_result.observed_version,
                )

        try:
            models = self._fetch_models_via_rpc(Path(probe_result.executable_path), root)
        except Exception as error:
            reason = getattr(error, "code", None)
            if not isinstance(reason, str) or not reason:
                reason = "model_discovery_failed"
            return self._degraded_catalog(
                root,
                reason=reason,
                observed_version=probe_result.observed_version,
            )

        if not models:
            return self._degraded_catalog(
                root,
                reason="model_catalog_empty",
                observed_version=probe_result.observed_version,
            )

        default_model = next((m.model_id for m in models if m.is_default), models[0].model_id)
        live = EngineModelCatalog(
            engine_id=self.engine_id,
            source="live",
            degraded=False,
            degraded_reason=None,
            observed_at=time.time(),
            observed_version=probe_result.observed_version,
            models=tuple(models),
            default_model=default_model,
        )
        with self._cache_lock:
            self._cached_catalog = live
            self._cached_monotonic = time.monotonic()
        self._write_disk_cache(root, live)
        return live

    def _fetch_models_via_rpc(
        self, executable: Path, root: DataRoot | None
    ) -> list[EngineModelCapability]:
        from meta_research.codex_account import codex_app_server_rpc

        rpc = codex_app_server_rpc(executable, root)
        try:
            collected: list[EngineModelCapability] = []
            seen_ids: set[str] = set()
            seen_cursors: set[str] = set()
            cursor: str | None = None
            for _ in range(_MAX_DISCOVERY_PAGES):
                params: dict[str, object] = {} if cursor is None else {"cursor": cursor}
                result = rpc.request("model/list", params)
                if not isinstance(result, dict):
                    raise ValueError("model_list_invalid_response")
                entries = result.get("data")
                if entries is None:
                    entries = result.get("models")
                if not isinstance(entries, list):
                    raise ValueError("model_list_invalid_response")
                for raw_entry in entries:
                    parsed = _parse_codex_model_entry(raw_entry)
                    if parsed is None or parsed.hidden or parsed.model_id in seen_ids:
                        continue
                    seen_ids.add(parsed.model_id)
                    collected.append(parsed)
                next_cursor = result.get("nextCursor")
                if next_cursor is None:
                    next_cursor = result.get("next_cursor")
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor
            return collected
        finally:
            rpc.close()

    def cached_catalog(self, workspace: Path | None = None) -> EngineModelCatalog | None:
        """Read in-memory or disk-cached catalog without spawning a subprocess."""
        with self._cache_lock:
            if self._cached_catalog is not None and self._cached_catalog.visible_models:
                return self._cached_catalog
        root = self._effective_root(workspace)
        return self._read_disk_cache(root)

    def resolve_default_stage_models(
        self,
        *,
        catalog: EngineModelCatalog | None = None,
        workspace: Path | None = None,
    ) -> dict[str, str]:
        from meta_research.codex_runtime import configured_default_stage_models

        active_catalog = catalog if catalog is not None else self.cached_catalog(workspace)
        defaults = configured_default_stage_models()
        if (
            active_catalog is not None
            and not active_catalog.degraded
            and active_catalog.default_model
            and is_valid_model_id(active_catalog.default_model)
            and not any(
                os.environ.get(key, "").strip()
                for key in (
                    "META_RESEARCH_DEFAULT_STAGE_MODEL",
                    "META_RESEARCH_STAGE_MODEL",
                    "META_RESEARCH_MODEL",
                    "META_RESEARCH_CODEX_MODEL",
                )
            )
        ):
            return {stage: active_catalog.default_model for stage in RESEARCH_STAGES}
        return defaults

    def translate_invocation(
        self,
        model_id: str,
        *,
        intent: ReasoningIntent = "maximum",
        catalog: EngineModelCatalog | None = None,
        workspace: Path | None = None,
    ) -> TranslatedInvocationParams:
        effective_catalog = catalog if catalog is not None else self.cached_catalog(workspace)
        capability = effective_catalog.find(model_id) if effective_catalog is not None else None
        effort = _DEFAULT_CODEX_REASONING_FALLBACK[intent]
        if capability is not None and capability.supported_reasoning_levels:
            supported = set(capability.supported_reasoning_levels)
            chosen = next(
                (level for level in _CODEX_INTENT_PREFERENCES[intent] if level in supported),
                None,
            )
            if chosen is not None:
                effort = chosen
            elif capability.default_reasoning_level:
                effort = capability.default_reasoning_level
            else:
                effort = capability.supported_reasoning_levels[-1]
        return TranslatedInvocationParams(
            model_id=model_id,
            reasoning_intent=intent,
            effective_effort=effort,
            cli_args=(
                "--model",
                model_id,
                "--config",
                f'model_reasoning_effort="{effort}"',
            ),
            metadata={"engine_id": self.engine_id, "effective_effort": effort},
        )


_ENGINE_CACHE_LOCK = threading.Lock()
_ENGINES_BY_ROOT: dict[Path, CodexExecutionEngine] = {}


def execution_engine_for_root(workspace: Path | DataRoot | None = None) -> ExecutionEngineRuntime:
    """Return a cached default ExecutionEngineRuntime instance for the given workspace/root."""
    root = _find_data_root(workspace)
    if root is None:
        return CodexExecutionEngine(None)
    key = root.root.resolve()
    with _ENGINE_CACHE_LOCK:
        engine = _ENGINES_BY_ROOT.get(key)
        if engine is None:
            engine = CodexExecutionEngine(root)
            _ENGINES_BY_ROOT[key] = engine
        return engine


def invalidate_engine_model_cache(workspace: Path | DataRoot | None = None) -> None:
    """Invalidate cached model catalog for the given data root (or all roots if None)."""
    root = _find_data_root(workspace)
    with _ENGINE_CACHE_LOCK:
        if root is None:
            for engine in _ENGINES_BY_ROOT.values():
                engine.invalidate_model_cache()
            return
        engine = _ENGINES_BY_ROOT.get(root.root.resolve())
        if engine is not None:
            engine.invalidate_model_cache()
