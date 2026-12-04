from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Literal, Protocol


ACQUISITION_RUNTIME_BINDING_SCHEMA = (
    "meta-research/nature-downloader-runtime-binding/v1"
)
ACQUISITION_ROUTE_POLICY = "oa_first_then_institution"
DEEPFETCH_PROTOTYPE_COMMIT = "cb369c938da835bcd07202e03ccc770551984070"
_CDP_PROXY = "http://127.0.0.1:3456"
_ACQUISITION_REQUEST_ID_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}"
)


class AcquisitionUnavailable(RuntimeError):
    """The lawful acquisition adapter could not reach a verified state."""

    def __init__(self, code: str, *, durable_outcome: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.durable_outcome = durable_outcome


def effective_acquisition_config(config: dict[str, object]) -> dict[str, object]:
    if (
        not {"mode", "library_entry_url"} <= set(config)
        or set(config) - {"mode", "library_entry_url", "institution_required"}
        or config.get("mode")
        not in {"oa_then_institution", "oa_only", "provided_only"}
        or not isinstance(config.get("library_entry_url"), str)
        or type(config.get("institution_required", False)) is not bool
        or (
            config.get("institution_required", False)
            and config.get("mode") != "oa_then_institution"
        )
    ):
        raise AcquisitionUnavailable("acquisition_preflight_request_invalid")
    mode = str(config["mode"])
    library_entry_url = str(config["library_entry_url"]).strip()
    if (
        mode == "oa_then_institution"
        and not library_entry_url
        and not config.get("institution_required", False)
    ):
        mode = "oa_only"
    return {"mode": mode, "library_entry_url": library_entry_url}


@dataclass(frozen=True)
class AcquisitionRuntimeBinding:
    provider_ref: str
    provider_version: str
    capability_bindings: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_ref": ACQUISITION_RUNTIME_BINDING_SCHEMA,
            "provider_ref": self.provider_ref,
            "provider_version": self.provider_version,
            "capability_bindings": list(self.capability_bindings),
        }


@dataclass(frozen=True)
class AcquisitionPreflightRequest:
    session_ref: str
    initialization_id: str
    draft_revision: int
    config_hash: str
    mode: Literal["oa_then_institution", "oa_only", "provided_only"]
    library_entry_url: str
    private_state_dir: str
    previous_browser_context_ref: str | None = None
    generation: int = 1
    root_runtime_scope: dict[str, object] | None = None


@dataclass(frozen=True)
class AcquisitionPreflightResult:
    status: Literal["ready", "waiting_user", "unavailable"]
    browser_context_ref: str | None
    reason_code: str | None
    evidence: dict[str, object]


@dataclass(frozen=True)
class AcquisitionPaper:
    paper_id: str
    title: str
    doi: str | None
    arxiv_id: str | None
    source_urls: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "paper_id": self.paper_id,
            "title": self.title,
            "doi": self.doi,
            "arxiv_id": self.arxiv_id,
            "source_urls": list(self.source_urls),
        }


@dataclass(frozen=True)
class AcquisitionBatchRequest:
    request_id: str
    route_policy: Literal["oa_first_then_institution"]
    papers: tuple[AcquisitionPaper, ...]
    session_ref: str = ""
    session_mode: str = ""
    browser_context_ref: str | None = None
    provider_state_dir: str = ""
    target_dir: str = ""
    root_runtime_scope: dict[str, object] | None = None

    def bind_to_session(
        self,
        *,
        session_ref: str,
        session_mode: str,
        browser_context_ref: str | None,
        provider_state_dir: Path,
        target_dir: Path,
    ) -> AcquisitionBatchRequest:
        return replace(
            self,
            session_ref=session_ref,
            session_mode=session_mode,
            browser_context_ref=browser_context_ref,
            provider_state_dir=str(provider_state_dir),
            target_dir=str(target_dir),
        )

    def identity_payload(self) -> dict[str, object]:
        return {
            "schema_ref": "meta-research/acquisition-batch-request/v1",
            "request_id": self.request_id,
            "route_policy": self.route_policy,
            "papers": [paper.as_dict() for paper in self.papers],
        }


@dataclass(frozen=True)
class AcquisitionItemResult:
    paper_id: str
    status: Literal["obtained", "waiting_user", "missing"]
    path: str | None
    format: Literal["pdf", "html", "xml"] | None
    failure: dict[str, str] | None
    content_sha256: str | None = None
    content_bytes: int | None = None

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "paper_id": self.paper_id,
            "status": self.status,
            "path": self.path,
            "format": self.format,
            "failure": self.failure,
        }
        if self.content_sha256 is not None or self.content_bytes is not None:
            payload["content_sha256"] = self.content_sha256
            payload["content_bytes"] = self.content_bytes
        return payload


@dataclass(frozen=True)
class AcquisitionBatchExecution:
    request_id: str
    session_ref: str
    status: Literal["obtained", "partial", "waiting_user", "missing"]
    request: AcquisitionBatchRequest
    results: tuple[AcquisitionItemResult, ...]


@dataclass(frozen=True)
class AcquisitionSession:
    session_ref: str
    initialization_id: str
    quest_ref: str | None
    status: str
    config_hash: str
    mode: str
    browser_context_ref: str | None
    runtime_binding: AcquisitionRuntimeBinding
    runtime_binding_hash: str
    preflight_generation: int
    request_count: int
    current_request_id: str | None
    slot_held: bool
    reason_code: str | None
    evidence_hash: str | None

    def as_public_dict(self, *, freshness: str = "current") -> dict[str, object]:
        return {
            "session_ref": self.session_ref,
            "status": self.status,
            "freshness": freshness,
            "mode": self.mode,
            "preflight_generation": self.preflight_generation,
            "request_count": self.request_count,
            "current_request_id": self.current_request_id,
            "slot_held": self.slot_held,
            "browser_context": (
                "verified" if self.browser_context_ref is not None else "unavailable"
            ),
            "reason": (
                None if self.reason_code is None else {"code": self.reason_code}
            ),
        }


class AcquisitionProvider(Protocol):
    def runtime_binding(self) -> AcquisitionRuntimeBinding:
        """Return local immutable metadata without spawning or network I/O."""
        ...

    def preflight(
        self, request: AcquisitionPreflightRequest
    ) -> AcquisitionPreflightResult: ...

    def acquire(
        self, request: AcquisitionBatchRequest
    ) -> tuple[AcquisitionItemResult, ...]: ...

    def reconcile(
        self, request: AcquisitionBatchRequest
    ) -> tuple[AcquisitionItemResult, ...]: ...


NatureCommandRunner = Callable[
    [list[str], Path, dict[str, str], float],
    subprocess.CompletedProcess[str],
]


_LOGIN_PAGE_RE = re.compile(
    r"(?:/login(?:[/?#]|$)|/authserver/|/idp/|/shibboleth|/samlsso|"
    r"/wayf(?:[/?#]|$)|/sso(?:[/?#]|$)|carsi|openathens|"
    r"\b(?:sign[ -]?in|log[ -]?in|single sign[ -]?on)\b)",
    re.IGNORECASE,
)


class NatureDownloaderAdapter:
    """Thin, typed port over the fixed Nature Downloader provider bundle.

    Provider configuration, browser state, and its manifest stay beneath the
    private AcquisitionSession directory.  Only verified per-paper files and
    credential-free status codes cross this port.
    """

    def __init__(
        self,
        provider_root: Path | None = None,
        *,
        command_runner: NatureCommandRunner | None = None,
    ) -> None:
        self._provider_root = self._resolve_provider_root(provider_root)
        self._command_runner = command_runner or _run_nature_command

    def runtime_binding(self) -> AcquisitionRuntimeBinding:
        if self._provider_root is None:
            raise AcquisitionUnavailable("nature_downloader_unavailable")
        bundle_hash = _directory_hash(self._provider_root)
        return AcquisitionRuntimeBinding(
            provider_ref="meta_research.acquisition.NatureDownloaderAdapter",
            provider_version=f"{DEEPFETCH_PROTOTYPE_COMMIT}+sha256:{bundle_hash}",
            capability_bindings=(
                "browser-context-reuse",
                "lawful-fulltext-routing",
                "private-manifest",
            ),
        )

    def preflight(
        self, request: AcquisitionPreflightRequest
    ) -> AcquisitionPreflightResult:
        paths = self._provider_paths()
        if paths is None:
            return _preflight_failure(
                "nature_downloader_unavailable",
                {"provider_bundle": "unavailable"},
            )
        (
            root,
            batch_script,
            configure_script,
            cdp_script,
            functional_probe_script,
            _,
        ) = paths
        environment = self._private_environment(request.private_state_dir)
        try:
            syntax = self._command_runner(
                ["node", "--check", str(batch_script)],
                root,
                environment,
                30.0,
            )
        except (OSError, subprocess.SubprocessError):
            return _preflight_failure(
                "nature_downloader_unavailable",
                {"provider_bundle": "not_executable"},
            )
        if syntax.returncode != 0:
            return _preflight_failure(
                "nature_downloader_unavailable",
                {"provider_bundle": "not_executable"},
            )
        if request.mode in {"oa_only", "provided_only"}:
            return AcquisitionPreflightResult(
                status="ready",
                browser_context_ref=None,
                reason_code=None,
                evidence={
                    "configuration_health": "not_required",
                    "browser_control": "not_required",
                    "authorized_resource": request.mode,
                },
            )
        if not _is_http_url(request.library_entry_url):
            return AcquisitionPreflightResult(
                status="waiting_user",
                browser_context_ref=None,
                reason_code="institutional_entry_required",
                evidence={"authorized_resource": "entry_required"},
            )
        try:
            configure = self._run_json(
                ["python3", str(configure_script), "url", request.library_entry_url],
                root,
                environment,
                60.0,
            )
            shown = self._run_json(
                ["python3", str(configure_script), "show"],
                root,
                environment,
                30.0,
            )
            health = self._run_json(
                ["python3", str(configure_script), "health"],
                root,
                environment,
                60.0,
            )
            if not all(bool(value.get("ok")) for value in (configure, shown, health)):
                return _preflight_failure(
                    "institutional_preflight_unavailable",
                    {
                        "configuration_health": "unavailable",
                        "browser_control": "unavailable",
                        "authorized_resource": "not_verified",
                    },
                )
            functional = self._run_json(
                ["node", str(functional_probe_script), "--proxy", _CDP_PROXY],
                root,
                environment,
                45.0,
            )
            if not bool(functional.get("ok")):
                return _preflight_failure(
                    "institutional_preflight_unavailable",
                    {
                        "configuration_health": "ready",
                        "browser_control": "unavailable",
                        "authorized_resource": "not_verified",
                    },
                )
            institution = _configured_institution(shown, configure)
            existing = self._authorized_resource_probe(
                root,
                environment,
                institution=institution,
            )
            if existing.get("status") == "verified":
                target_id = existing.get("targetId")
                if isinstance(target_id, str) and target_id:
                    return _verified_preflight(target_id)
            browser = self._run_json(
                [
                    "node",
                    str(cdp_script),
                    "--url",
                    request.library_entry_url,
                    "--proxy",
                    _CDP_PROXY,
                    "--wait",
                ],
                root,
                environment,
                90.0,
            )
        except (AcquisitionUnavailable, OSError, subprocess.SubprocessError):
            return _preflight_failure(
                "institutional_preflight_unavailable",
                {
                    "configuration_health": "unavailable",
                    "browser_control": "unavailable",
                    "authorized_resource": "not_verified",
                },
            )
        target_id = browser.get("targetId")
        if not isinstance(target_id, str) or not target_id.strip():
            return _preflight_failure(
                "institutional_resource_unverified",
                {
                    "configuration_health": "ready",
                    "browser_control": "functional",
                    "authorized_resource": "not_verified",
                },
            )
        try:
            observed = self._authorized_resource_probe(
                root,
                environment,
                institution=_configured_institution(shown, configure),
                target_id=target_id,
            )
        except (AcquisitionUnavailable, OSError, subprocess.SubprocessError):
            observed = {"status": "unavailable"}
        actual_url = browser.get("url")
        title = browser.get("title")
        if observed.get("status") == "login_required" or _LOGIN_PAGE_RE.search(
            f"{actual_url or ''} {title or ''}"
        ):
            return AcquisitionPreflightResult(
                status="waiting_user",
                browser_context_ref=target_id,
                reason_code="institutional_login_required",
                evidence={
                    "configuration_health": "ready",
                    "browser_control": "functional",
                    "authorized_resource": "login_required",
                },
            )
        if observed.get("status") != "verified":
            return _preflight_failure(
                "institutional_resource_unverified",
                {
                    "configuration_health": "ready",
                    "browser_control": "functional",
                    "authorized_resource": "not_verified",
                },
            )
        return _verified_preflight(target_id)

    @staticmethod
    def _resolve_provider_root(provider_root: Path | None) -> Path | None:
        # Production is intentionally pinned to the packaged fixed bundle.
        # An explicit root remains a narrow test/development seam, and its real
        # byte hash is carried in RuntimeBinding rather than claiming the fixed
        # commit alone.
        packaged = (
            Path(__file__).resolve().parent
            / "skills"
            / "deepfetch_v4"
            / "providers"
            / "nature-downloader"
        )
        candidates = [provider_root] if provider_root is not None else [packaged]
        for candidate in candidates:
            if candidate is None:
                continue
            expanded = candidate.expanduser().resolve()
            if expanded.is_dir():
                return expanded
        return None

    def _provider_paths(
        self,
    ) -> tuple[Path, Path, Path, Path, Path, Path] | None:
        if self._provider_root is None:
            return None
        root = self._provider_root
        required = (
            root / "SKILL.md",
            root / "scripts" / "batch_download.mjs",
            root / "scripts" / "configure_school.py",
            root / "scripts" / "cdp_open_url.mjs",
            root / "scripts" / "functional_cdp_probe.mjs",
            root / "scripts" / "run_batch_download.py",
        )
        if any(not path.is_file() for path in required):
            return None
        return root, required[1], required[2], required[3], required[4], required[5]

    @staticmethod
    def _private_environment(private_state_dir: str) -> dict[str, str]:
        state_root = Path(private_state_dir).expanduser().resolve()
        state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        config_root = state_root / "nature-downloader-config"
        config_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        environment = dict(os.environ)
        environment["LIT_DL_CONFIG_DIR"] = str(config_root)
        return environment

    def _run_json(
        self,
        argv: list[str],
        cwd: Path,
        environment: dict[str, str],
        timeout: float,
    ) -> dict[str, object]:
        completed = self._command_runner(argv, cwd, environment, timeout)
        if completed.returncode != 0:
            raise AcquisitionUnavailable("nature_downloader_command_failed")
        return _decode_json_object(completed.stdout)

    def _authorized_resource_probe(
        self,
        root: Path,
        environment: dict[str, str],
        *,
        institution: str,
        target_id: str | None = None,
    ) -> dict[str, object]:
        probe = (
            Path(__file__).resolve().parent
            / "provider_tools"
            / "authorized_resource_probe.py"
        )
        if not probe.is_file():
            raise AcquisitionUnavailable("institutional_resource_probe_unavailable")
        argv = [
            sys.executable,
            str(probe),
            "--proxy",
            _CDP_PROXY,
            "--institution",
            institution,
        ]
        if target_id is not None:
            argv.extend(["--target", target_id])
        return self._run_json(argv, root, environment, 45.0)


def _run_nature_command(
    argv: list[str],
    cwd: Path,
    environment: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def _preflight_failure(
    reason_code: str,
    evidence: dict[str, object],
) -> AcquisitionPreflightResult:
    return AcquisitionPreflightResult(
        status="unavailable",
        browser_context_ref=None,
        reason_code=reason_code,
        evidence=evidence,
    )


def _verified_preflight(target_id: str) -> AcquisitionPreflightResult:
    return AcquisitionPreflightResult(
        status="ready",
        browser_context_ref=target_id,
        reason_code=None,
        evidence={
            "configuration_health": "ready",
            "browser_control": "functional",
            "authorized_resource": "verified",
        },
    )


def _configured_institution(
    shown: dict[str, object], configured: dict[str, object]
) -> str:
    config = shown.get("config")
    if isinstance(config, dict):
        school = config.get("school")
        if isinstance(school, dict) and isinstance(school.get("name"), str):
            return str(school["name"])
    value = configured.get("school")
    return value if isinstance(value, str) else ""


def _directory_hash(root: Path) -> str:
    digest = hashlib.sha256()
    try:
        paths = sorted(
            (
                path
                for path in root.rglob("*")
                if path.is_file()
                and "__pycache__" not in path.parts
                and path.suffix != ".pyc"
            ),
            key=lambda path: path.relative_to(root).as_posix(),
        )
        if not paths:
            raise OSError("empty provider bundle")
        for path in paths:
            relative = path.relative_to(root).as_posix().encode("utf-8")
            content = path.read_bytes()
            digest.update(len(relative).to_bytes(4, "big"))
            digest.update(relative)
            digest.update(len(content).to_bytes(8, "big"))
            digest.update(content)
    except (OSError, ValueError) as error:
        raise AcquisitionUnavailable("nature_downloader_unavailable") from error
    return digest.hexdigest()


def _decode_json_object(value: str) -> dict[str, object]:
    try:
        payload = json.loads(value)
    except (TypeError, json.JSONDecodeError) as error:
        raise AcquisitionUnavailable("nature_downloader_output_invalid") from error
    if not isinstance(payload, dict):
        raise AcquisitionUnavailable("nature_downloader_output_invalid")
    return payload


def _is_http_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return bool(re.match(r"^https?://[^\s]+$", value.strip(), re.IGNORECASE))


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def canonical_hash(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def validate_runtime_binding(binding: AcquisitionRuntimeBinding) -> str:
    if (
        not binding.provider_ref
        or not binding.provider_version
        or any(not capability for capability in binding.capability_bindings)
        or len(set(binding.capability_bindings)) != len(binding.capability_bindings)
        or not {
            "browser-context-reuse",
            "lawful-fulltext-routing",
            "private-manifest",
        }.issubset(binding.capability_bindings)
    ):
        raise AcquisitionUnavailable("acquisition_runtime_binding_invalid")
    return canonical_hash(binding.as_dict())


def validate_preflight_result(
    request: AcquisitionPreflightRequest,
    result: AcquisitionPreflightResult,
) -> AcquisitionPreflightResult:
    if result.status not in {"ready", "waiting_user", "unavailable"}:
        raise AcquisitionUnavailable("acquisition_preflight_result_invalid")
    if not isinstance(result.evidence, dict):
        raise AcquisitionUnavailable("acquisition_preflight_result_invalid")
    if result.status == "ready":
        if result.reason_code is not None:
            raise AcquisitionUnavailable("acquisition_preflight_result_invalid")
        if request.mode == "oa_then_institution" and not result.browser_context_ref:
            raise AcquisitionUnavailable("institutional_browser_context_unverified")
    elif not result.reason_code:
        raise AcquisitionUnavailable("acquisition_preflight_result_invalid")
    if result.browser_context_ref is not None and (
        not result.browser_context_ref.strip()
        or len(result.browser_context_ref) > 512
    ):
        raise AcquisitionUnavailable("acquisition_preflight_result_invalid")
    return result


def validate_batch_request(request: AcquisitionBatchRequest) -> str:
    if (
        not isinstance(request.request_id, str)
        or _ACQUISITION_REQUEST_ID_PATTERN.fullmatch(request.request_id) is None
        or request.route_policy != ACQUISITION_ROUTE_POLICY
        or not request.papers
        or len(request.papers) > 10
    ):
        raise AcquisitionUnavailable("acquisition_batch_request_invalid")
    paper_ids: set[str] = set()
    for paper in request.papers:
        if (
            not paper.paper_id
            or paper.paper_id in paper_ids
            or not paper.title.strip()
            or len(paper.paper_id) > 512
            or len(paper.title) > 2_000
            or len(paper.source_urls) > 20
            or any(
                not isinstance(url, str) or len(url) > 4_096
                for url in paper.source_urls
            )
        ):
            raise AcquisitionUnavailable("acquisition_batch_request_invalid")
        paper_ids.add(paper.paper_id)
    return canonical_hash(request.identity_payload())


def validate_item_results(
    request: AcquisitionBatchRequest,
    results: tuple[AcquisitionItemResult, ...],
) -> tuple[AcquisitionItemResult, ...]:
    expected = [paper.paper_id for paper in request.papers]
    if [result.paper_id for result in results] != expected:
        raise AcquisitionUnavailable("acquisition_result_identity_mismatch")
    for result in results:
        if result.status == "obtained":
            proof_absent = (
                result.content_sha256 is None and result.content_bytes is None
            )
            proof_valid = (
                isinstance(result.content_sha256, str)
                and len(result.content_sha256) == 64
                and all(
                    character in "0123456789abcdef"
                    for character in result.content_sha256
                )
                and isinstance(result.content_bytes, int)
                and not isinstance(result.content_bytes, bool)
                and result.content_bytes > 0
            )
            if (
                result.path is None
                or result.format not in {"pdf", "html", "xml"}
                or result.failure is not None
                or not (proof_absent or proof_valid)
            ):
                raise AcquisitionUnavailable("acquisition_result_invalid")
        elif result.status in {"waiting_user", "missing"}:
            if (
                result.path is not None
                or result.format is not None
                or result.content_sha256 is not None
                or result.content_bytes is not None
                or not isinstance(result.failure, dict)
                or set(result.failure) != {"code", "detail"}
                or not all(
                    isinstance(value, str) and value.strip()
                    for value in result.failure.values()
                )
                or len(result.failure["code"]) > 256
                or len(result.failure["detail"]) > 4_000
            ):
                raise AcquisitionUnavailable("acquisition_result_invalid")
        else:
            raise AcquisitionUnavailable("acquisition_result_invalid")
    return results


def freeze_acquisition_item_artifacts(
    request: AcquisitionBatchRequest,
    results: tuple[AcquisitionItemResult, ...],
) -> tuple[AcquisitionItemResult, ...]:
    """Freeze Owner-observed artifact bytes before terminal result persistence."""

    validate_item_results(request, results)
    if not request.target_dir or not Path(request.target_dir).is_absolute():
        raise AcquisitionUnavailable("acquisition_provider_binding_invalid")
    target_path = Path(request.target_dir)
    try:
        target_root = target_path.resolve(strict=True)
        if (
            target_path.is_symlink()
            or not target_path.is_dir()
            or target_root != target_path
        ):
            raise OSError("unsafe acquisition target root")
    except (OSError, ValueError) as error:
        raise AcquisitionUnavailable("acquisition_artifact_invalid") from error
    frozen: list[AcquisitionItemResult] = []
    for result in results:
        if result.status != "obtained":
            frozen.append(result)
            continue
        assert result.path is not None
        path = Path(result.path)
        try:
            resolved = path.resolve(strict=True)
            if (
                not path.is_absolute()
                or str(resolved) != result.path
                or path.is_symlink()
                or not path.is_file()
                or not resolved.is_relative_to(target_root)
            ):
                raise OSError("unsafe acquisition artifact")
            byte_count = path.stat().st_size
            if byte_count < 1 or byte_count > 32 * 1024 * 1024:
                raise OSError("acquisition artifact size invalid")
            with path.open("rb") as source:
                content = source.read(32 * 1024 * 1024 + 1)
            if len(content) != byte_count:
                raise OSError("acquisition artifact changed while freezing")
        except (OSError, ValueError) as error:
            raise AcquisitionUnavailable("acquisition_artifact_invalid") from error
        content_sha256 = hashlib.sha256(content).hexdigest()
        if result.content_sha256 is not None:
            if (
                result.content_sha256 != content_sha256
                or result.content_bytes != byte_count
            ):
                raise AcquisitionUnavailable("acquisition_artifact_drift")
            frozen.append(result)
        else:
            frozen.append(
                replace(
                    result,
                    content_sha256=content_sha256,
                    content_bytes=byte_count,
                )
            )
    frozen_results = tuple(frozen)
    validate_item_results(request, frozen_results)
    return frozen_results


def aggregate_batch_status(
    results: tuple[AcquisitionItemResult, ...],
) -> Literal["obtained", "partial", "waiting_user", "missing"]:
    statuses = {result.status for result in results}
    if "waiting_user" in statuses:
        return "waiting_user"
    if statuses == {"obtained"}:
        return "obtained"
    if "obtained" in statuses:
        return "partial"
    return "missing"
