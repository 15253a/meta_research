from __future__ import annotations

from meta_research.external_mcp import ExternalMcpError, parse_connection, parse_services
from meta_research.search_sources import InitializationScope, QuestScope, SearchSourceError

from meta_research.snapshot_queries import SnapshotQueryCoordinator

import asyncio
import base64
import binascii
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Literal, TypeVar
from urllib.parse import parse_qs, urlsplit, quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator, model_serializer
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from meta_research.auth import AuthSession
from meta_research.asset_download import AssetDownloadResponse
from meta_research.companion_writing import WritingRequest
from meta_research.codex_runtime import CODEX_MODEL_REF
from meta_research.codex_account import CodexAccountService
from meta_research.execution_engine import is_valid_model_id
from meta_research.time_budget import time_budget_seconds
from meta_research.composition import ProductionRuntime
from meta_research.execution_ledgers import (
    DEFAULT_RESOURCE_CIRCUIT_BASE_SECONDS,
    DEFAULT_RESOURCE_CIRCUIT_MAX_SECONDS,
    clamp_all_retry_deadlines_on_startup,
    read_technical_retry_ledger,
    record_technical_retry_attempt,
    resource_circuit_threshold,
    upsert_authoritative_block,
)
from meta_research.human_reply import ProvidedReply
from meta_research.harness import (
    FullConformanceRequest,
    HarnessAdmissionError,
)
from meta_research.native_session_cleanup import _NATIVE_DELETE_BATCH_SECONDS
from meta_research.billable_call_ledger import billable_ledger_health_status
from meta_research.database import core_error_from_sqlite
from meta_research.error_audit import RestrictedDiagnosticLog, audit_health_status
from meta_research.error_contract import error_contract_from_core_error
from meta_research.error_sanitization import format_field_path, redact_text, redact_value
from meta_research.errors import (
    CORE_ERROR_TYPES,
    ContractViolation,
    DomainRejected,
    InfrastructureFailure,
    InvariantViolation,
    ProtocolViolation,
    http_detail_for_error,
    http_status_for_error,
)
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.secret_detection import contains_secret
from meta_research.owners.research_graph import ASSET_ROLE_QUERY_MAX_PAGE_SIZE
from meta_research.owners.research_memory import (
    ASSET_HISTORY_QUERY_MAX_PAGE_SIZE,
    ASSET_PROJECTION_HISTORY_PER_VERSION,
    AssetIntakeRequest,
)
from meta_research.projection import SnapshotConsistencyUnavailable
from meta_research.runtime_status import RuntimeStatusReader
from meta_research.query_timing import measure_query
from meta_research.research_overview import ResearchOverviewReader
from meta_research.experiment_logs import ExperimentLogError, TargetExperimentLogs
from meta_research.quest_drafting import (
    INTENT_MESSAGE_MAX_LENGTH,
    QUESTION_FIELD_MAX_LENGTHS,
)
from meta_research.runtime_protection import RuntimeProtectionUnavailable
from meta_research.root_capabilities import RootAgentKind
from meta_research.root_operation_diagnostics import (
    RootOperationDiagnosticError,
)
from meta_research.stage_root_observations import StageRootObservationError
from meta_research.root_session_observations import RootSessionObservations
from meta_research.semantic_mcp import MCP_PROTOCOL_VERSION
from meta_research.human_request_handoff import (
    build_human_request_handoff, handoff_html, handoff_markdown, handoff_pdf,
)


SESSION_COOKIE = "meta_research_session"
CSRF_COOKIE = "meta_research_csrf"
LOGGER = logging.getLogger(__name__)
MAX_ASSET_INTAKE_REQUEST_BODY_BYTES = 96 * 1024 * 1024
MAX_COMMAND_REQUEST_BODY_BYTES = 1 * 1024 * 1024
MAX_MCP_REQUEST_BODY_BYTES = 1 * 1024 * 1024
# Kept as the public intake-envelope constant used by compatibility tests and
# callers that size a Research Asset request before sending it.
MAX_JSON_REQUEST_BODY_BYTES = MAX_ASSET_INTAKE_REQUEST_BODY_BYTES
MAX_CONCURRENT_ASSET_INTAKE_REQUESTS = 2
MAX_CONCURRENT_ASSET_IO_OPERATIONS = 2
ASSET_WORKER_WATCHDOG_SECONDS = 5.0
ASSET_CLEANUP_WATCHDOG_SECONDS = max(
    ASSET_WORKER_WATCHDOG_SECONDS,
    float(_NATIVE_DELETE_BATCH_SECONDS) + 30.0,
)
ASSET_CLEANUP_INTERVAL_SECONDS = 60.0
ASSET_ROUTE_WATCHDOG_SECONDS = 5.0
PROVIDER_WORKER_WATCHDOG_SECONDS: None = None
WRITING_DELIVERY_STALL_SECONDS = 910.0
REASONING_FOLLOWUP_WORKER_WATCHDOG_SECONDS = 30.0
BACKGROUND_WORKER_STARTUP_GRACE_SECONDS = 0.1
UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS: tuple[float, ...] = (30.0,) * 12
UPSTREAM_FAILURE_PARK_THRESHOLD = len(UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS)
GENERIC_FAILURE_BACKOFF_BASE_SECONDS = 0.2
GENERIC_FAILURE_BACKOFF_MAX_SECONDS = 60.0
WORKER_PARK_POLL_SECONDS = 60.0
_UPSTREAM_CAPACITY_OR_TRANSIENT_TOKENS = (
    "upstream_capacity",
    "upstream_transient",
    "upstream_error",
    "upstream_timeout",
    "provider_capacity",
    "model_capacity",
    "at_capacity",
    "capacity_exceeded",
    "rate_limit",
    "ratelimit",
    "too_many_requests",
    "overloaded",
    "codex_usage_limit",
    "usage_limit",
    "service_unavailable",
    "temporarily_unavailable",
    "bad_gateway",
    "gateway_timeout",
    "native_turn_idle_timeout",
    "http_429",
    "http_502",
    "http_503",
    "http_504",
    "http_529",
)
_UPSTREAM_HTTP_STATUS_RE = re.compile(
    r"(?:\bhttp[/ ]*(?:1\.[01]\s+)?(?:429|502|503|504|529)\b"
    r"|\b(?:429|502|503|504|529)\s+(?:too many requests|bad gateway|service unavailable|gateway timeout|overloaded)\b)"
)


def _is_upstream_capacity_or_transient_error(error: object | None) -> bool:
    if error is None:
        return False
    # Migrated 5-class core errors: structured classification ONLY (zero legacy text heuristics).
    if isinstance(error, CORE_ERROR_TYPES):
        if isinstance(error, InfrastructureFailure):
            if error.detail_kind in {"rate_limited", "transient_5xx", "timeout", "balance_exhausted"}:
                return True
            if error.http_status in {429, 502, 503, 504, 529}:
                return True
        return False
    # ISOLATED LEGACY HEURISTIC — retained for unmigrated error strings/objects until Ticket #14.
    if not isinstance(error, str):
        for attr in ("upstream_classification", "classification", "code"):
            value = getattr(error, attr, None)
            if isinstance(value, str) and _is_upstream_capacity_or_transient_error(value):
                return True
        return False
    lowered = error.strip().lower()
    if not lowered:
        return False
    if lowered.startswith("worker_parked:"):
        lowered = lowered.split(":", 1)[1]
    if any(token in lowered for token in _UPSTREAM_CAPACITY_OR_TRANSIENT_TOKENS):
        return True
    return bool(_UPSTREAM_HTTP_STATUS_RE.search(lowered))


@dataclass
class ReconciliationHealth:
    status: Literal["ready", "unavailable"] = "ready"
    last_error: str | None = None
    retry_count: int = 0
    parked: bool = False
    warning: str | None = None
    next_retry_at: float | None = None
    _wake_event: asyncio.Event | None = field(default=None, init=False, repr=False, compare=False)
    _wake_loop: asyncio.AbstractEventLoop | None = field(default=None, init=False, repr=False, compare=False)
    _children: list["ReconciliationHealth"] = field(
        default_factory=list, init=False, repr=False, compare=False
    )

    def effective_health(self) -> "ReconciliationHealth":
        if self.parked or self.status != "ready":
            return self
        for child in self._children:
            if child.parked:
                return child
        for child in self._children:
            if child.status != "ready":
                return child
        return self

    def wake(self, *, clear_parked: bool = False, clear_backoff: bool = False) -> bool:
        was_parked = self.parked
        cleared = False
        if clear_parked:
            self.parked = False
            self.warning = None
            self.retry_count = 0
            if self.last_error and self.last_error.startswith("worker_parked:"):
                self.last_error = None
                self.status = "ready"
            cleared = was_parked
        if clear_backoff:
            self.next_retry_at = None
        event = self._wake_event
        loop = self._wake_loop
        if event is not None:
            if loop is not None and not loop.is_closed():
                try:
                    running = asyncio.get_running_loop()
                except RuntimeError:
                    running = None
                if running is loop:
                    event.set()
                else:
                    loop.call_soon_threadsafe(event.set)
            else:
                event.set()
        for child in list(self._children):
            if child.wake(clear_parked=clear_parked, clear_backoff=clear_backoff):
                cleared = True
        return cleared


async def _wait_while_parked(health: ReconciliationHealth, poll_seconds: float) -> None:
    loop = asyncio.get_running_loop()
    event = health._wake_event
    if event is None or health._wake_loop is not loop:
        event = asyncio.Event()
        health._wake_event = event
        health._wake_loop = loop
    event.clear()
    if not health.parked:
        return
    sleep_task = asyncio.create_task(asyncio.sleep(poll_seconds))
    wake_task = asyncio.create_task(event.wait())
    try:
        done, pending = await asyncio.wait(
            {sleep_task, wake_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if sleep_task in done:
            sleep_task.result()
    finally:
        for task in (sleep_task, wake_task):
            if not task.done():
                task.cancel()


async def _wait_with_wake(health: ReconciliationHealth, delay: float) -> None:
    if delay <= 0:
        await asyncio.sleep(0)
        return
    loop = asyncio.get_running_loop()
    event = health._wake_event
    if event is None or health._wake_loop is not loop:
        event = asyncio.Event()
        health._wake_event = event
        health._wake_loop = loop
    event.clear()
    sleep_task = asyncio.create_task(asyncio.sleep(delay))
    wake_task = asyncio.create_task(event.wait())
    try:
        done, pending = await asyncio.wait(
            {sleep_task, wake_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if sleep_task in done:
            sleep_task.result()
    finally:
        for task in (sleep_task, wake_task):
            if not task.done():
                task.cancel()


def _runtime_provider_resource_key(runtime: Any, family: str = "codex") -> str:
    data_root = getattr(runtime, "data_root", None)
    codex_home = getattr(data_root, "codex_home", None) if data_root is not None else None
    if codex_home is not None:
        suffix = canonical_hash({"family": family, "codex_home": os.path.abspath(str(codex_home))})[:12]
        return f"provider:{family}:{suffix}"
    return f"provider:{family}:default"


def _resource_circuit_gate(
    database: Any,
    resource_key: str,
    *,
    now: float | None = None,
) -> tuple[bool, str | None, float | None]:
    if database is None:
        return False, None, None
    current_now = time.time() if now is None else float(now)
    with database.read() as conn:
        block_row = conn.execute(
            text(
                "SELECT block_reason FROM ar_authoritative_blocks "
                "WHERE scope_kind = 'resource' AND resource_key = :rk AND status = 'active' "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"rk": resource_key},
        ).first()
        if block_row is not None:
            return True, str(block_row.block_reason or "resource_circuit_open"), None
        ledger = read_technical_retry_ledger(
            conn,
            f"resource_circuit:{resource_key}",
            now=current_now,
            max_delay_seconds=DEFAULT_RESOURCE_CIRCUIT_MAX_SECONDS,
        )
        if ledger is not None:
            if ledger.exhausted:
                return True, str(ledger.last_error_code or "resource_circuit_open"), None
            if ledger.next_retry_at is not None and float(ledger.next_retry_at) > current_now:
                return False, str(ledger.last_error_code or "resource_cooldown"), float(ledger.next_retry_at)
    return False, None, None


def _persist_resource_park_block(
    database: Any,
    resource_key: str,
    error_code: str,
    warning_message: str,
) -> None:
    if database is None:
        return
    with database.fenced_write() as conn:
        upsert_authoritative_block(
            conn,
            block_id=f"resource:{resource_key}:{error_code}",
            scope_kind="resource",
            scope_ref=resource_key,
            resource_key=resource_key,
            block_reason=error_code,
            allowed_actions=("reset_retry_budget",),
            summary=warning_message,
            summary_zh=f"共享资源 {resource_key} 连续上游失败已暂停（{error_code}）。",
            action_hint_zh="确认上游配额或资源恢复后，点击重置熔断配额恢复。",
        )


@dataclass(frozen=True)
class _PendingWorkerOperation:
    operation: asyncio.Future[bool]


@dataclass(frozen=True)
class _TargetRunFlight:
    target_ref: str
    operation: asyncio.Future[bool]


class _StreamShutdownSignal:
    """Thread-safe shutdown signal that wakes active SSE generators immediately."""

    def __init__(self) -> None:
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    def is_set(self) -> bool:
        return self._closed.is_set()

    def trigger(self) -> None:
        self._closed.set()
        with self._lock:
            waiters = tuple(self._waiters)
            self._waiters.clear()
        for loop, event in waiters:
            if not loop.is_closed():
                try:
                    running = asyncio.get_running_loop()
                except RuntimeError:
                    running = None
                if running is loop:
                    event.set()
                else:
                    loop.call_soon_threadsafe(event.set)

    async def wait(self, timeout: float | None = None) -> bool:
        if self._closed.is_set():
            return True
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        entry = (loop, event)
        with self._lock:
            if self._closed.is_set():
                return True
            self._waiters.append(entry)
        try:
            if timeout is None:
                await event.wait()
            else:
                await asyncio.wait_for(event.wait(), timeout=timeout)
            return self._closed.is_set()
        except TimeoutError:
            return self._closed.is_set()
        finally:
            with self._lock:
                try:
                    self._waiters.remove(entry)
                except ValueError:
                    pass


def _stream_shutting_down(shutdown: _StreamShutdownSignal | None) -> bool:
    return shutdown is not None and shutdown.is_set()


async def _send_until_shutdown(
    send: Send,
    message: Message,
    shutdown: _StreamShutdownSignal | None,
) -> bool:
    if _stream_shutting_down(shutdown):
        return False
    if shutdown is None:
        await send(message)
        return True
    send_task = asyncio.create_task(send(message))
    shutdown_task = asyncio.create_task(shutdown.wait(None))
    try:
        await asyncio.wait(
            (send_task, shutdown_task),
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        for task in (send_task, shutdown_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(send_task, shutdown_task, return_exceptions=True)
    if _stream_shutting_down(shutdown):
        return False
    if send_task.done() and not send_task.cancelled():
        send_task.result()
        return True
    return False


class _ShutdownAwareStreamingResponse(StreamingResponse):
    """StreamingResponse that aborts stalled SSE writes on daemon shutdown."""

    def __init__(
        self,
        *args: object,
        shutdown: _StreamShutdownSignal | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._shutdown = shutdown

    async def stream_response(self, send: Send) -> None:
        started = await _send_until_shutdown(
            send,
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            },
            self._shutdown,
        )
        if not started:
            aclose = getattr(self.body_iterator, "aclose", None)
            if callable(aclose):
                await aclose()
            return
        interrupted = False
        try:
            async for chunk in self.body_iterator:
                if _stream_shutting_down(self._shutdown):
                    interrupted = True
                    break
                if not isinstance(chunk, (bytes, memoryview)):
                    chunk = chunk.encode(self.charset)
                sent = await _send_until_shutdown(
                    send,
                    {"type": "http.response.body", "body": chunk, "more_body": True},
                    self._shutdown,
                )
                if not sent:
                    interrupted = True
                    break
        finally:
            aclose = getattr(self.body_iterator, "aclose", None)
            if callable(aclose):
                await aclose()
        if not interrupted and not _stream_shutting_down(self._shutdown):
            await _send_until_shutdown(
                send,
                {"type": "http.response.body", "body": b"", "more_body": False},
                self._shutdown,
            )


class _ShutdownAwareSseMiddleware:
    """Wrap BaseHTTPMiddleware so stalled SSE writes exit cleanly on shutdown."""

    def __init__(self, app: ASGIApp, *, shutdown: _StreamShutdownSignal) -> None:
        self.app = app
        self.shutdown = shutdown

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        is_sse = False
        aborted = False

        async def guarded_send(message: Message) -> None:
            nonlocal is_sse, aborted
            if message.get("type") == "http.response.start":
                headers = message.get("headers") or ()
                is_sse = any(
                    name.lower() == b"content-type"
                    and b"text/event-stream" in value.lower()
                    for name, value in headers
                )
                await send(message)
                return
            if not is_sse:
                await send(message)
                return
            if aborted:
                return
            sent = await _send_until_shutdown(send, message, self.shutdown)
            if not sent:
                aborted = True

        await self.app(scope, receive, guarded_send)


@dataclass
class WorkerHealthUpdates:
    _revision: int = 0
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _loop: asyncio.AbstractEventLoop | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def revision(self) -> int:
        return self._revision

    def publish(self) -> None:
        with self._lock:
            self._revision += 1
            previous = self._changed
            self._changed = asyncio.Event()
            loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                previous.set()
            else:
                loop.call_soon_threadsafe(previous.set)
        else:
            previous.set()

    async def wait_after(
        self,
        revision: int,
        timeout: float,
        *,
        shutdown: _StreamShutdownSignal | None = None,
    ) -> int | None:
        if _stream_shutting_down(shutdown):
            return None
        deadline = time.monotonic() + max(0.0, timeout)
        loop = asyncio.get_running_loop()
        while True:
            if _stream_shutting_down(shutdown):
                return None
            with self._lock:
                self._loop = loop
                if self._revision > revision:
                    return self._revision
                event = self._changed
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if shutdown is None:
                try:
                    await asyncio.wait_for(event.wait(), timeout=remaining)
                except TimeoutError:
                    return None
            else:
                changed_task = asyncio.create_task(event.wait())
                shutdown_task = asyncio.create_task(shutdown.wait(remaining))
                try:
                    await asyncio.wait(
                        (changed_task, shutdown_task),
                        timeout=remaining,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for task in (changed_task, shutdown_task):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(
                        changed_task, shutdown_task, return_exceptions=True
                    )
                if _stream_shutting_down(shutdown):
                    return None
                if not changed_task.done() or changed_task.cancelled():
                    return None


class BootstrapExchange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=256)


class StartHarnessConformanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codex_model_ref: str = Field(default=CODEX_MODEL_REF, min_length=1, max_length=160)
    codex_auth_profile_ref: str = Field(min_length=1, max_length=160)
    @field_validator("codex_model_ref")
    @classmethod
    def configured_codex_model(cls, value: str) -> str:
        if not is_valid_model_id(value):
            raise ValueError("codex_model_not_allowed")
        return value


class OpenQuestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LiteratureConfigurationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["oa_then_institution", "oa_only", "provided_only"] = (
        "oa_then_institution"
    )
    library_entry_url: str = Field(default="", max_length=4000)
    institution_required: bool = False
    scope_exclusions: str = Field(default="", max_length=8000)
    accepted_material_bindings: list[dict[str, object]] = Field(
        default_factory=list, max_length=100
    )


class QuestDraftV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(max_length=4000)
    completion_criteria: str = Field(max_length=4000)
    time_budget: str = Field(default="open", max_length=24)
    research_style: Literal['focus', 'balanced', 'open'] = 'balanced'
    route: Literal["direct", "deepfetch"] = "direct"
    resource_envelope_ref: str | None = Field(default=None, max_length=64)
    resource_envelope_hash: str | None = Field(default=None, max_length=64)
    literature: LiteratureConfigurationRequest = Field(
        default_factory=LiteratureConfigurationRequest
    )
    background_and_initial_direction: str = Field(default="", max_length=12000)
    material_manifest: dict[str, object] | None = None

    @field_validator("time_budget")
    @classmethod
    def validate_time_budget(cls, value: str) -> str:
        time_budget_seconds(value)
        return value


class ServerSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    server: dict[str, object]
    absolute_path: str = Field(min_length=1, max_length=16000)
    kind: Literal["file", "directory"]
    description: str = Field(default="", max_length=4000)
    observation: dict[str, object]
    availability: Literal["available"]


class WorkMaterialUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relative_path: str = Field(min_length=1, max_length=1024)
    media_type: str = Field(min_length=1, max_length=256)
    content_base64: str = Field(max_length=12 * 1024 * 1024)


class WorkMaterialSubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receiver: dict[str, object]
    selections: list[ServerSelectionRequest] = Field(default_factory=list, max_length=100)
    description: str = Field(default="", max_length=4000)
    uploads: list[WorkMaterialUploadRequest] = Field(default_factory=list, max_length=20)
    visible_to_agents: StrictBool = True

    @model_serializer(mode="wrap")
    def serialize_submission(self, handler):
        value = handler(self)
        if 'uploads' not in self.model_fields_set:
            value.pop("uploads", None)
        if 'visible_to_agents' not in self.model_fields_set and value.get("visible_to_agents") is True:
            value.pop("visible_to_agents", None)
        return value


class WorkMaterialVisibilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visible_to_agents: StrictBool


class ReviseQuestDraftV2Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_revision: int = Field(ge=1)
    expected_draft_hash: str = Field(min_length=64, max_length=64)
    draft: QuestDraftV2Request


class GenerateProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_revision: int = Field(ge=1)
    expected_draft_hash: str = Field(min_length=64, max_length=64)


class PrepareAcquisitionSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_revision: int = Field(ge=1)
    expected_draft_hash: str = Field(min_length=64, max_length=64)


class QuestionContentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=QUESTION_FIELD_MAX_LENGTHS["title"])
    objective: str = Field(max_length=QUESTION_FIELD_MAX_LENGTHS["objective"])
    completion_criteria: str = Field(
        max_length=QUESTION_FIELD_MAX_LENGTHS["completion_criteria"]
    )
    background: str = Field(
        default="",
        max_length=QUESTION_FIELD_MAX_LENGTHS["background"],
    )
    scope_and_constraints: str = Field(
        default="",
        max_length=QUESTION_FIELD_MAX_LENGTHS["scope_and_constraints"],
    )


class SaveProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_revision: int = Field(ge=1)
    expected_draft_hash: str = Field(min_length=64, max_length=64)
    expected_proposal_ref: str = Field(min_length=1, max_length=64)
    expected_proposal_hash: str = Field(min_length=64, max_length=64)
    explicit_review: bool = False
    content: QuestionContentRequest


class ComputeProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected_device_uuids: list[str] = Field(default_factory=list, max_length=32)


class AuthoritativeBlockActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_id: str | None = None
    scope_kind: str | None = None
    scope_ref: str | None = None
    run_ref: str | None = None
    target_ref: str | None = None
    resource_key: str | None = None
    action: str
    expected_generation: int | None = None
    generation: int | None = None
    operator_note: str | None = None


class IntentMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_revision: int = Field(ge=1)
    expected_draft_hash: str = Field(min_length=64, max_length=64)
    message: str = Field(min_length=1, max_length=INTENT_MESSAGE_MAX_LENGTH)


class ConfirmationPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quest_draft_revision: int = Field(ge=1)
    quest_draft_hash: str = Field(min_length=64, max_length=64)
    proposal_ref: str = Field(min_length=1, max_length=64)
    proposal_hash: str = Field(min_length=64, max_length=64)


class ConfirmQuestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quest_draft_revision: int = Field(ge=1)
    quest_draft_hash: str = Field(min_length=64, max_length=64)
    proposal_ref: str = Field(min_length=1, max_length=64)
    proposal_hash: str = Field(min_length=64, max_length=64)
    preview_ref: str | None = Field(default=None, min_length=1, max_length=64)
    preview_hash: str | None = Field(default=None, min_length=64, max_length=64)


class OpenManualQuestionCreationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quest_ref: str = Field(min_length=1, max_length=64)
    parent_question_ref: str = Field(min_length=1, max_length=64)


class ManualCreationSeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: str = Field(min_length=1, max_length=12000)
    fields: QuestionContentRequest
    accepted_material_bindings: list[dict[str, object]] = Field(
        default_factory=list, max_length=100
    )
    deepfetch_preference: Literal["use", "skip", "later"] = "later"


class ConfirmManualSeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seed: ManualCreationSeedRequest


class ManualResearchPathRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_seed_ref: str = Field(min_length=1, max_length=64)
    expected_seed_hash: str = Field(min_length=64, max_length=64)


class ManualDraftingMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_basis_hash: str | None = Field(default=None, min_length=64, max_length=64)
    message: str = Field(min_length=1, max_length=INTENT_MESSAGE_MAX_LENGTH)


class ManualAiDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: dict[str, str] = Field(default_factory=dict)
    intent: str | None = Field(default=None, max_length=12000)
    use_deepfetch: StrictBool = False


class SaveManualQuestionProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_basis_hash: str = Field(min_length=64, max_length=64)
    expected_input_identity_hash: str | None = Field(default=None, min_length=64, max_length=64)
    expected_proposal_ref: str | None = Field(default=None, max_length=64)
    expected_proposal_hash: str | None = Field(
        default=None, min_length=64, max_length=64
    )
    content: QuestionContentRequest


class ConfirmManualQuestionProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_ref: str | None = Field(default=None, min_length=1, max_length=64)
    proposal_hash: str | None = Field(default=None, min_length=64, max_length=64)
    content: QuestionContentRequest | None = None
    intent: str | None = Field(default=None, max_length=12000)


class AssetIntakeWebRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: Literal[
        "text",
        "file",
        "directory",
        "local_path",
        "repository",
        "link",
        "system_artifact",
    ]
    custody_mode: Literal["managed", "linked_local"]
    display_name: str = Field(min_length=1, max_length=512)
    media_type: str = Field(default="application/octet-stream", max_length=255)
    text: str | None = Field(default=None, max_length=16_000_000)
    content_base64: str | None = Field(default=None, max_length=140_000_000)
    source_locator: str | None = Field(default=None, max_length=16_000)
    provenance: dict[str, object] | None = None
    asset_ref: str | None = Field(default=None, max_length=128)
    asynchronous: bool = False
    change: dict[str, object] | None = None

    def as_owner_request(self) -> AssetIntakeRequest:
        if self.text is not None and self.content_base64 is not None:
            raise HTTPException(
                status_code=422,
                detail={"code": "asset_content_encoding_ambiguous"},
            )
        content: bytes | None
        if self.text is not None:
            content = self.text.encode("utf-8")
        elif self.content_base64 is not None:
            try:
                content = base64.b64decode(self.content_base64, validate=True)
            except (binascii.Error, ValueError) as error:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "asset_content_base64_invalid"},
                ) from error
        else:
            content = None
        request = AssetIntakeRequest(
            source_kind=self.source_kind,
            custody_mode=self.custody_mode,
            display_name=self.display_name,
            media_type=self.media_type,
            content=content,
            source_locator=self.source_locator,
            provenance=self.provenance,
            asset_ref=self.asset_ref,
            asynchronous=self.asynchronous,
            change=self.change,
        )
        try:
            request.validate()
        except OwnerConflict as error:
            raise HTTPException(
                status_code=422,
                detail={"code": error.code},
            ) from error
        return request


class AssetRetirementWebRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)
    expected_reference_revision: int = Field(ge=0, strict=True)
    explanation: str = Field(min_length=1, max_length=16000)
    low_value: bool = Field(strict=True)
    obsolete: bool = Field(strict=True)
    incorrect: bool = Field(strict=True)
    impact_understood: bool = Field(strict=True)
    has_explanation_value: bool = Field(strict=True)


class AssetRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["evidence", "quest_source_material"]
    quest_ref: str = Field(min_length=1, max_length=128)


class AssetHoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1024)


class ReleaseEligibilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_reference_revision: int | None = Field(default=None, ge=0)


class HumanRequestRetryCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=4000)


class EmptyCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompanionQuestionViewContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["question"]
    quest_ref: str = Field(min_length=1, max_length=128)
    question_ref: str = Field(min_length=1, max_length=128)
    content_ref: str = Field(min_length=1, max_length=256)
    content_hash: str = Field(min_length=64, max_length=64)
    lifecycle_revision: int = Field(ge=1)


class CompanionHumanRequestViewContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["human_request"]
    quest_ref: str = Field(min_length=1, max_length=128)
    request_ref: str = Field(min_length=1, max_length=256)
    revision: int = Field(ge=1)


class CompanionGuidanceOptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strength: int = Field(default=3, ge=1, le=5, strict=True)
    work_materials: WorkMaterialSubmissionRequest | None = None


class CompanionMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    session_ref: str | None = Field(default=None, min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=INTENT_MESSAGE_MAX_LENGTH)
    guidance_options: CompanionGuidanceOptionsRequest | None = None
    writing_request: WritingRequest | None = None
    view_context: (
        CompanionQuestionViewContext | CompanionHumanRequestViewContext | None
    ) = None


class CompanionNewSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    session_ref: str | None = Field(default=None, min_length=1, max_length=64)


class CompanionSessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    session_kind: Literal["assistant", "writing"] = "assistant"
    title: str | None = Field(default=None, max_length=160)


class CompanionSessionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=160)
    status: Literal["open", "closed"] | None = None


class CompanionSideMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=INTENT_MESSAGE_MAX_LENGTH)


class CompanionSideForkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=160)


class CompanionWritingSnapshotRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope_ref: str | None = Field(default=None, min_length=1, max_length=128)


class HumanReplyUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["upload"]
    relative_path: str = Field(min_length=1, max_length=1024)
    media_type: str = Field(default="application/octet-stream", max_length=256)
    content_base64: str = Field(max_length=89_478_488)


class HumanReplyLinkedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["linked_local"]
    locator: str = Field(min_length=1, max_length=16_000)
    description: str = Field(min_length=1, max_length=4000)


class HumanReplyServerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["server_reference"]
    selection: ServerSelectionRequest


class HumanRequestResponseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["provided", "declined", "deferred"]
    facts: dict[str, object] = Field(default_factory=dict)
    note: str = Field(default="", max_length=4000)
    materials: list[HumanReplyUploadRequest | HumanReplyLinkedRequest | HumanReplyServerRequest] = Field(default_factory=list, max_length=100)

    def as_reply(self):
        from meta_research.human_reply import LinkedLocal, OtherReply, ProvidedReply, Upload, ServerReference
        from meta_research.root_workspace import _relative_parts
        from meta_research.semantic_mcp import SemanticMcpError
        if self.decision != "provided":
            if self.materials:
                raise OwnerConflict("human_request_material_response_invalid")
            return OtherReply(self.decision, self.note, self.facts)
        if any(name in self.facts for name in ("workspace_delivery", "delivery_ref", "delivery_manifest_hash")):
            raise OwnerConflict("human_response_reserved_facts")
        total_encoded = sum(len(item.content_base64) for item in self.materials if isinstance(item, HumanReplyUploadRequest))
        if total_encoded > 89_478_488:
            raise OwnerConflict("human_response_material_too_large")
        materials = []
        for item in self.materials:
            if isinstance(item, HumanReplyServerRequest):
                materials.append(ServerReference(item.selection.model_dump()))
            elif isinstance(item, HumanReplyLinkedRequest):
                materials.append(LinkedLocal(item.locator, item.description))
            else:
                try:
                    _relative_parts(item.relative_path)
                    content = base64.b64decode(item.content_base64, validate=True)
                except (ValueError, binascii.Error, SemanticMcpError) as error:
                    raise OwnerConflict("human_response_upload_invalid") from error
                materials.append(Upload(item.relative_path, item.media_type, content))
        return ProvidedReply(self.note, self.facts, tuple(materials))


class AgentProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_ref: str = Field(min_length=1, max_length=128)
    proposal: dict[str, object]


class HumanGuidanceSubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_ref: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=65536)
    strength: int = Field(default=3, ge=1, le=5, strict=True)
    work_materials: WorkMaterialSubmissionRequest | None = None
    semantic_scope: dict[str, object] | None = None
    proposal_ref: str | None = Field(default=None, min_length=1, max_length=64)
    expected_proposal_hash: str | None = Field(default=None, min_length=64, max_length=64)


class GuidanceProposalConversionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_scope_ref: str = Field(min_length=1, max_length=128)
    expected_proposal_hash: str = Field(min_length=64, max_length=64)
    strength: int = Field(default=3, ge=1, le=5, strict=True)


class AgentProposalConversionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_scope_ref: str = Field(min_length=1, max_length=128)
    expected_proposal_hash: str = Field(min_length=64, max_length=64)


class AgentProposalRevisionRequest(AgentProposalConversionRequest):
    proposal: dict[str, object]


class WithdrawSoftConstraintRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class CommandDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_ref: str = Field(min_length=1, max_length=128)
    command: dict[str, object]


class CommandRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    command: dict[str, object]


class CommandPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_revision: int = Field(ge=1)
    draft_hash: str = Field(min_length=64, max_length=64)


class CommandConfirmationRequest(CommandPreviewRequest):
    preview_ref: str = Field(min_length=1, max_length=64)
    preview_hash: str = Field(min_length=64, max_length=64)


class CommandExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_receipt_ref: str = Field(min_length=1, max_length=96)


class CapabilityAuthorizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability: str = Field(min_length=1, max_length=64)
    decision: Literal["granted", "denied", "revoked"]
    scope: dict[str, object]
    confirmation_receipt_ref: str = Field(min_length=1, max_length=64)










class StartQuestCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_outcome_ref: str = Field(min_length=1, max_length=128)
    candidate_completion_ref: str = Field(min_length=1, max_length=128)


class QuestCompletionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_ref: str = Field(min_length=1, max_length=128)
    preview_hash: str = Field(min_length=64, max_length=64)
    decision: Literal["confirmed", "rejected"]
    reason: str | None = Field(default=None, max_length=4000)
    acknowledge_pending_guidance: bool = False

    @model_validator(mode="after")
    def _validate_decision_options(self) -> "QuestCompletionDecisionRequest":
        if self.acknowledge_pending_guidance and self.decision == "rejected":
            raise ValueError("quest_completion_acknowledge_guidance_requires_confirmed")
        return self








class UserPreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_language: Literal["zh", "en"] | None = None
    codex_fast_mode: StrictBool | None = None

    @model_validator(mode="after")
    def _require_non_empty(self) -> "UserPreferencesRequest":
        if self.output_language is None and self.codex_fast_mode is None:
            raise ValueError("preference_update_empty")
        return self


OutputLanguagePreference = UserPreferencesRequest


class BundleProviderTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_ref: str = Field(min_length=1, max_length=256)
    model_ref: str = Field(min_length=1, max_length=128)
    authorization_receipt_ref: str = Field(min_length=1, max_length=256)


class RuntimeConditionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=24000)
    expected_revision: str = Field(min_length=64, max_length=64)
    research_style: Literal['focus', 'balanced', 'open'] | None = None
    literature_configuration: dict[str, object] | None = None
    stage_models: dict[str, str] | None = None
    time_budget_change: dict[str, object] | None = None


class CodexAccountAction(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CancelCodexLoginRequest(CodexAccountAction):
    login_id: str = Field(min_length=1, max_length=160)


class CodexAccountIdentity(BaseModel):
    type: Literal["chatgpt", "apiKey"]
    email: str | None = None
    plan_type: str | None = None


class CodexQuotaView(BaseModel):
    ordinary_usage_allowed: bool | None = None
    used_percent: float | None = None
    remaining_percent: float | None = None
    window_duration_mins: int | None = None
    resets_at: float | None = None
    secondary_used_percent: float | None = None
    secondary_resets_at: float | None = None
    spend_control_reached: bool | None = None
    rate_limit_reached_type: str | None = None
    has_credits: bool | None = None
    unlimited: bool | None = None
    balance: str | None = None
    exhausted: bool = False


class CodexLoginView(BaseModel):
    id: str
    status: Literal["pending", "completed", "failed", "cancelled"]
    verification_url: str | None = None
    user_code: str | None = None
    error_code: str | None = None
    expires_at: float | None = None


class CodexAccountView(BaseModel):
    status: Literal["authenticated", "unauthenticated", "unavailable"]
    account: CodexAccountIdentity | None = None
    quota: CodexQuotaView | None = None
    login: CodexLoginView | None = None
    error_code: str | None = None


def create_app(
    runtime: ProductionRuntime, *, base_url: str, control_key: str
) -> FastAPI:
    runtime.configure_resident_mcp_endpoint(base_url)
    runtime.bundle_stage.configure_resident_mcp_endpoint(base_url)
    runtime.reasoning_stage.configure_resident_mcp_endpoint(base_url)
    runtime.target_run_runtime.configure_resident_mcp_endpoint(base_url)
    target_clear_due: set[str] = set()
    worker_operations = {
        "quest_reconciliation_worker": _reconcile_quest_initializations,
        "quest_drafting_worker": _process_quest_drafting,
        "first_question_deepfetch_worker": _process_first_question_deepfetch,
        "idea_stage_worker": _process_idea_stage,
        "plan_stage_worker": _process_plan_stage,
        "bundle_stage_worker": _process_bundle_stage,
        "reasoning_stage_worker": _process_reasoning_stage,
        "autonomous_creation_worker": _process_autonomous_creation,
        "quest_completion_worker": _process_quest_completion,
        "goal_work_reconciler": _process_goal_work,
        "target_run_worker": lambda rt, h, cb=None: _process_target_runs(
            rt, h, cb, clear_target_due=target_clear_due
        ),
        "research_asset_intake_worker": _process_research_assets,
        "research_asset_verification_worker": _verify_research_assets,
    }
    worker_health = {name: ReconciliationHealth() for name in worker_operations}
    worker_tasks: dict[str, asyncio.Task[None]] = {}
    # During an operator-initiated provider cutover the ordinary HTTP control
    # surface and conformance worker must be available before research resumes.
    cutover_marker = runtime.data_root.run / "provider-cutover.hold"
    cutover_pending = cutover_marker.exists()

    async def after_provider_cutover(operation):
        nonlocal cutover_pending
        while cutover_pending:
            if not cutover_marker.exists():
                cutover_pending = False
                break
            await asyncio.sleep(0.5)
        await operation()
    recorder = getattr(runtime, 'timeline_summaries', None)
    worker_health_updates = WorkerHealthUpdates()
    stream_shutdown = _StreamShutdownSignal()
    asset_intake_slots = asyncio.Semaphore(MAX_CONCURRENT_ASSET_INTAKE_REQUESTS)
    asset_io_slots = asyncio.Semaphore(MAX_CONCURRENT_ASSET_IO_OPERATIONS)
    asset_intake_recovery_slots = asyncio.Semaphore(1)
    asset_handoff_singleflight = _AssetIOSingleFlight()
    codex_account = CodexAccountService(runtime.data_root)

    def request_shutdown() -> None:
        stream_shutdown.trigger()
        worker_health_updates.publish()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        def _clamp_startup_retries() -> None:
            with runtime._database.fenced_write() as conn:
                clamp_all_retry_deadlines_on_startup(conn)

        await asyncio.to_thread(_clamp_startup_retries)
        await asyncio.to_thread(runtime.owners.advancement_engine.start_research_time_service)
        worker_tasks["quest_research_time_clock"] = _start_background_worker(
            lambda: _process_background_operation(
                runtime.owners.advancement_engine.checkpoint_research_time_service,
                health=ReconciliationHealth(), worker_label="Quest research time",
                timeout_code="research_time_checkpoint_timeout", timeout_seconds=None,
                on_health_change=None, idle_delay=1.0, active_delay=30.0,
            )
        )
        worker_tasks["harness_conformance_worker"] = _start_background_worker(
            lambda: _process_harness_conformance(runtime, base_url)
        )
        for name, operation in worker_operations.items():
            worker_tasks[name] = _start_background_worker(
                lambda operation=operation, name=name: after_provider_cutover(
                    lambda: operation(runtime, worker_health[name], worker_health_updates.publish)
                )
            )
        # Display notes are independently retried and never gate research health.
        if recorder is not None:
            worker_tasks['research_recorder'] = _start_background_worker(
                lambda: after_provider_cutover(lambda: _process_background_operation(
                    recorder.process_once,
                    health=ReconciliationHealth(), worker_label='research recorder',
                    timeout_code='timeline_summary_timeout', timeout_seconds=None,
                    on_health_change=None, idle_delay=5.0, active_delay=1.0,
                ))
            )
        try:
            yield
        finally:
            request_shutdown()
            # Cancel only this app's pending sign-in, never the research account.
            try:
                await asyncio.to_thread(codex_account.close)
            except Exception:
                LOGGER.error("account login shutdown failed")
            try:
                await asyncio.to_thread(runtime.request_stop)
            except Exception:
                LOGGER.exception("provider shutdown request failed")
            tasks = tuple(worker_tasks.values())
            for task in tasks:
                task.cancel()
            if tasks:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*tasks, return_exceptions=True), timeout=2.0
                    )
                except TimeoutError:
                    LOGGER.error("quest workers did not stop within 2 seconds")
            await asyncio.to_thread(runtime.owners.advancement_engine.stop_research_time_service)

    app = FastAPI(
        title="Meta-research vNext",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    def unpark_workers(
        names: Iterable[str] | None = None,
        *,
        clear_parked: bool = True,
        clear_backoff: bool = True,
    ) -> list[str]:
        target_names = tuple(worker_health) if names is None else tuple(names)
        unparked: list[str] = []
        for worker_name in target_names:
            health_state = worker_health.get(worker_name)
            if health_state is not None and health_state.wake(
                clear_parked=clear_parked, clear_backoff=clear_backoff
            ):
                unparked.append(worker_name)
        if unparked:
            LOGGER.info("Unparked background workers via operator action: %s", ", ".join(unparked))
            worker_health_updates.publish()
        return unparked

    app.state.worker_health = worker_health
    app.state.unpark_workers = unpark_workers
    app.state.stream_shutdown = stream_shutdown
    app.state.request_shutdown = request_shutdown

    def account_response(operation: Callable[[], dict[str, object]]) -> CodexAccountView:
        try:
            # The public boundary allowlists identity fields, never credentials.
            return CodexAccountView.model_validate(operation())
        except Exception:
            # Native errors can include credentials; never return/log their text.
            raise HTTPException(status_code=503, detail={"code": "codex_account_unavailable"}) from None

    @app.get("/api/v1/codex/account", response_model=CodexAccountView)
    def read_codex_account() -> CodexAccountView:
        return account_response(codex_account.read)

    @app.post("/api/v1/codex/account/login", response_model=CodexAccountView)
    def start_codex_login(_request: CodexAccountAction) -> CodexAccountView:
        return account_response(codex_account.start_login)

    @app.post("/api/v1/codex/account/login/cancel", response_model=CodexAccountView)
    def cancel_codex_login(request: CancelCodexLoginRequest) -> CodexAccountView:
        return account_response(lambda: codex_account.cancel_login(request.login_id))

    @app.post("/api/v1/codex/account/logout", response_model=CodexAccountView)
    def logout_codex_account(_request: CodexAccountAction) -> CodexAccountView:
        return account_response(codex_account.logout)

    @app.get("/api/v1/runtime/resources")
    def runtime_resources() -> dict[str, object]:
        if runtime.resources is None:
            raise HTTPException(status_code=503, detail="host_resource_probe_unavailable")
        return runtime.resources.query()

    @app.get("/api/v1/runtime/models")
    def runtime_models(refresh: bool = False) -> dict[str, object]:
        return runtime.execution_engine.runtime_models_view(
            force_refresh=refresh,
            workspace=runtime.data_root.root,
        )

    web_root = Path(str(files("meta_research") / "web_dist")).resolve()
    expected_host = urlsplit(base_url).netloc
    base_url_host = urlsplit(base_url).hostname
    try:
        base_url_is_loopback = bool(
            base_url_host and ipaddress.ip_address(base_url_host).is_loopback
        )
    except ValueError:
        base_url_is_loopback = False
    trust_ssh_loopback = (
        os.environ.get("META_RESEARCH_TRUST_SSH_LOOPBACK") == "1"
        and base_url_is_loopback
    )

    def worker_check(name: str) -> dict[str, object]:
        if cutover_pending:
            return {"name": name, "status": "unavailable", "reason": {"code": "provider_cutover_in_progress"}}
        task = worker_tasks.get(name)
        health = worker_health[name].effective_health()
        running = task is not None and not task.done()
        if running and health.status == "ready":
            return {"name": name, "status": "ready"}
        reason_code = health.last_error or (
            "worker_not_started" if task is None else "worker_exited"
        )
        check: dict[str, object] = {
            "name": name,
            "status": "unavailable",
            "reason": {"code": reason_code},
        }
        if health.parked:
            check["parked"] = True
            if health.warning:
                check["warning"] = health.warning
        return check

    status_reader = RuntimeStatusReader(runtime._database)
    latest_status_revision: int | None = None
    preferences_lock = threading.Lock()
    snapshot_queries = SnapshotQueryCoordinator(
        lambda **options: public_snapshot(**options),
        # Worker failures/recovery do not necessarily record an Owner event.
        # Their public readiness must invalidate a retained snapshot as well.
        feed_revision=lambda: (
            runtime.feed.query_readiness().current_revision,
            worker_health_updates.revision,
        ),
    )

    def worker_health_status() -> dict[str, object]:
        checks = [runtime.query_target_root_readiness(),
                  *(worker_check(name) for name in worker_operations)]
        return {
            "status": "ready" if all(check["status"] == "ready" for check in checks) else "unavailable",
            "revision": latest_status_revision,
            "checks": checks,
            "error_audit": audit_health_status(),
            "billable_ledger": billable_ledger_health_status(),
        }

    runtime._worker_health_provider = worker_health_status

    def public_snapshot(*, include_assets: bool = True, include_history: bool = True) -> dict[str, object]:
        snapshot = runtime.projection.query_snapshot(
            include_assets=include_assets, include_history=include_history,
        )
        readiness = snapshot["readiness"]
        checks = [
            *readiness["checks"],
            runtime.query_target_root_readiness(),
            *(worker_check(name) for name in worker_operations),
        ]
        core_checks = [
            check
            for check in checks
            if check["name"]
            not in {
                "idea_stage_worker",
                "plan_stage_worker",
                "bundle_stage_worker",
                "reasoning_stage_worker",
                "autonomous_creation_worker",
                "quest_completion_worker",
                "goal_work_reconciler",
                "target_run_worker",
                "research_asset_intake_worker",
                "research_asset_verification_worker",
            }
        ]
        snapshot["readiness"] = {
            "status": (
                "ready"
                if readiness["status"] == "ready"
                and all(check["status"] == "ready" for check in core_checks)
                else "unavailable"
            ),
            "checks": checks,
        }
        from meta_research.runtime_status import summarize_health_alerts

        fg = (
            snapshot.get("research_control", {}).get("foreground")
            if isinstance(snapshot.get("research_control"), dict)
            else None
        )
        alerts, _ = summarize_health_alerts(checks, foreground=fg)
        snapshot["health_alerts"] = alerts
        snapshot["authoritative_blocks"] = runtime.owners.agent_runtime.list_authoritative_blocks()
        return snapshot

    def require_current_collaboration_scope(
        requested_scope_ref: str | None, *, conflict_code: str
    ) -> str:
        current_scope_ref = (
            runtime.owners.human_collaboration.query_collaboration_scope()
        )
        if (
            requested_scope_ref is not None
            and requested_scope_ref != current_scope_ref
        ):
            raise OwnerConflict(conflict_code)
        return current_scope_ref

    @app.middleware("http")
    async def protect_every_request(request: Request, call_next):
        path = request.url.path
        if request.headers.get("host") != expected_host:
            return _error(400, "host_invalid")
        public_auth_route = request.method == "POST" and path in {
            "/auth/bootstrap",
            "/auth/launch",
        }
        internal_route = path.startswith("/internal/")
        mcp_route = path in {"/mcp", "/mcp/external"}
        issued_session: AuthSession | None = None
        session_was_valid = False

        if mcp_route:
            content_type = (
                request.headers.get("content-type", "").split(";", 1)[0].strip()
            )
            if request.method == "POST" and content_type != "application/json":
                return _error(415, "json_required")
            origin = request.headers.get("origin")
            if origin is not None and origin != base_url:
                return _error(403, "origin_invalid")
            accepted = {
                item.split(";", 1)[0].strip()
                for item in request.headers.get("accept", "").split(",")
            }
            if request.method == "POST" and not {
                "application/json",
                "text/event-stream",
            }.issubset(accepted):
                return _error(406, "mcp_accept_required")

        if internal_route:
            supplied = request.headers.get("x-meta-research-control")
            if not runtime.authentication.control_key_matches(supplied, control_key):
                return _error(401, "control_authentication_required")
        elif not public_auth_route and not mcp_route:
            session_token = request.cookies.get(SESSION_COOKIE)
            session_was_valid = await asyncio.to_thread(
                runtime.authentication.session_is_valid, session_token
            )
            if not session_was_valid:
                if not trust_ssh_loopback:
                    return _error(401, "authentication_required")
                if path != "/auth/logout":
                    issued_session = await asyncio.to_thread(
                        runtime.authentication.issue_session
                    )
                    session_token = issued_session.token
            request.state.session_token = session_token

        json_auth_route = request.method == "POST" and path in {
            "/auth/bootstrap",
            "/auth/logout",
        }
        unsafe_api_route = path.startswith("/api/") and request.method in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }
        is_asset_intake = (
            request.method == "POST" and path == "/api/v1/research-assets/intakes"
        )
        is_large_upload_route = is_asset_intake or (
            request.method == "POST"
            and (
                (path.startswith("/api/v1/human-requests/") and path.endswith("/responses"))
                or path == "/api/v1/human-collaboration/guidance"
                or (path.startswith("/api/v1/manual-question-creations/") and path.endswith("/material-references"))
                or (path.startswith("/api/v1/quest-initializations/") and path.endswith("/material-references"))
            )
        )
        if json_auth_route or unsafe_api_route:
            content_type = (
                request.headers.get("content-type", "").split(";", 1)[0].strip()
            )
            has_body = (
                request.headers.get("transfer-encoding") is not None
                or (
                    request.headers.get("content-length") not in {None, "", "0"}
                )
            )
            if not (request.method == "DELETE" and not has_body and not content_type):
                if content_type != "application/json":
                    return _error(415, "json_required")
            if request.headers.get("origin") != base_url:
                return _error(403, "origin_invalid")
        csrf_protected_route = unsafe_api_route or path == "/auth/logout"
        trusted_session_was_issued = trust_ssh_loopback and issued_session is not None
        trusted_logout_without_session = (
            trust_ssh_loopback
            and path == "/auth/logout"
            and not session_was_valid
        )
        if csrf_protected_route and not (
            trusted_session_was_issued or trusted_logout_without_session
        ):
            csrf_header = request.headers.get("x-csrf-token")
            csrf_cookie = request.cookies.get(CSRF_COOKIE)
            if (
                csrf_header is None
                or csrf_cookie is None
                or not hmac.compare_digest(csrf_header, csrf_cookie)
                or not await asyncio.to_thread(
                    runtime.authentication.csrf_matches,
                    request.state.session_token,
                    csrf_header,
                )
            ):
                return _error(403, "csrf_invalid")

        async def dispatch() -> Response:
            if json_auth_route or unsafe_api_route or mcp_route:
                request_body_limit = (
                    MAX_ASSET_INTAKE_REQUEST_BODY_BYTES
                    if is_large_upload_route
                    else (
                        MAX_MCP_REQUEST_BODY_BYTES
                        if mcp_route
                        else MAX_COMMAND_REQUEST_BODY_BYTES
                    )
                )
                content_length = request.headers.get("content-length")
                if content_length is not None:
                    try:
                        declared_length = int(content_length)
                    except ValueError:
                        return _error(400, "content_length_invalid")
                    if declared_length < 0 or declared_length > request_body_limit:
                        return _error(413, "request_body_too_large")
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > request_body_limit:
                        return _error(413, "request_body_too_large")
                    body.extend(chunk)
                request._body = bytes(body)

            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; base-uri 'none'; connect-src 'self'; "
                "font-src 'self'; form-action 'self'; frame-ancestors 'none'; "
                "img-src 'self' data:; object-src 'none'; script-src 'self'; "
                "style-src 'self'"
            )
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            if issued_session is not None:
                _set_session_cookie(response, issued_session)
            return response

        if not is_asset_intake:
            return await dispatch()
        try:
            await asyncio.wait_for(asset_intake_slots.acquire(), timeout=0.05)
        except TimeoutError:
            return _error(503, "asset_intake_busy")
        try:
            return await dispatch()
        finally:
            asset_intake_slots.release()

    app.add_middleware(_ShutdownAwareSseMiddleware, shutdown=stream_shutdown)

    diagnostic_log = RestrictedDiagnosticLog(
        runtime.data_root.daemon_log.parent / "diagnostics.jsonl"
    )

    # Register FastAPI global handlers for the 5 core error classes (HTTP exits Agent ErrorContract).
    async def _core_error_handler(_request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=http_status_for_error(error),
            content={"detail": http_detail_for_error(error)},
        )

    for _core_exc_type in (
        ContractViolation,
        DomainRejected,
        ProtocolViolation,
        InfrastructureFailure,
        InvariantViolation,
    ):
        app.add_exception_handler(_core_exc_type, _core_error_handler)

    @app.exception_handler(Exception)
    async def unhandled_exception(_request: Request, error: Exception) -> JSONResponse:
        # Log ONLY View 1 sanitized frames (never raw exception message or chained secrets).
        core_error = core_error_from_sqlite(error) or InvariantViolation("internal.error")
        diagnostic_log.record(
            error_contract_from_core_error(
                core_error,
                phase="http",
                operation_id="http.unhandled",
                native_type=type(error).__name__,
            ),
            exc=error,
        )
        LOGGER.error("unhandled HTTP exception (%s)", type(error).__name__)
        return JSONResponse(
            status_code=http_status_for_error(core_error),
            content={"detail": http_detail_for_error(core_error)},
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_error(
        _request: Request, error: RequestValidationError
    ) -> JSONResponse:
        """Strip `input`, `ctx`, and undeclared extra property names so 422 never leaks secrets."""
        first_path: str | None = None
        first_msg = "Request validation failed."
        for index, item in enumerate(error.errors()):
            err_type = str(item.get("type", "validation_error"))
            raw_loc = [part for part in item.get("loc", ()) if part != "body"]
            if err_type == "extra_forbidden" and raw_loc:
                # Undeclared extra property names can themselves contain secrets (e.g. sk-...).
                raw_loc = raw_loc[:-1]
                msg = "Extra inputs are not permitted."
            else:
                msg = redact_text(str(item.get("msg", "Invalid input.")))
            formatted = format_field_path(raw_loc) if raw_loc else None
            if index == 0:
                first_msg = msg
            if first_path is None and formatted:
                first_path = formatted
        detail: dict[str, object] = {
            "code": "input.invalid",
            "message": first_msg,
        }
        if first_path is not None:
            detail["path"] = first_path
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(OwnerConflict)
    async def owner_conflict(_request: Request, error: OwnerConflict) -> JSONResponse:
        status_code = (
            404
            if error.code
            in {
                "asset_intake_not_found",
                "asset_not_found",
                "asset_export_entry_not_found",
                "manual_question_creation_not_found",
                "quest_initialization_not_found",
            }
            else 400
            if error.code == "asset_download_path_invalid"
            else 409
        )
        detail: dict[str, object] = {"code": error.code}
        if error.details is not None:
            detail["details"] = error.details
        if error.code in {
            "research_memory_asset_intake_not_delivered",
            "deepfetch_not_delivered",
        }:
            detail["status"] = "capability_unavailable"
        return _contract_error(
            status_code,
            error.code,
            details=detail,
            operation_id="http.owner_conflict",
            effect=bool(
                detail.get("effect_id")
                or (
                    isinstance(detail.get("details"), dict)
                    and detail["details"].get("effect_id")
                )
            ),
        )

    @app.exception_handler(HarnessAdmissionError)
    async def harness_admission_error(
        _request: Request, error: HarnessAdmissionError
    ) -> JSONResponse:
        return _contract_error(
            409,
            error.code,
            details={"next_retry_at": error.next_retry_at}
            if error.next_retry_at is not None
            else None,
            operation_id="http.harness_admission",
            effect=True,
        )

    @app.exception_handler(SnapshotConsistencyUnavailable)
    async def snapshot_consistency_unavailable(
        _request: Request, _error: SnapshotConsistencyUnavailable
    ) -> JSONResponse:
        return _contract_error(
            503,
            "snapshot_consistency_unavailable",
            details={"status": "capability_unavailable"},
            operation_id="http.snapshot",
        )

    @app.exception_handler(HTTPException)
    async def http_exception(_request: Request, error: HTTPException) -> JSONResponse:
        detail = error.detail
        if isinstance(detail, dict):
            code = detail.get("code")
            details = dict(detail)
            if not isinstance(code, str) or not code:
                code = "http_error"
        elif isinstance(detail, str) and detail:
            code, details = detail, None
        else:
            code, details = "http_error", None
        response = _contract_error(
            error.status_code,
            code,
            details=details,
            operation_id="http",
        )
        if error.headers:
            for name, value in error.headers.items():
                response.headers[name] = value
        return response

    @app.post("/internal/bootstrap-token")
    def issue_bootstrap_token() -> dict[str, str]:
        return {"bootstrap_token": runtime.authentication.issue_bootstrap_token()}

    @app.post("/internal/browser-grant")
    def issue_browser_grant() -> dict[str, str]:
        return {"browser_grant": runtime.authentication.issue_browser_grant()}

    @app.post("/internal/browser-grant-status")
    def browser_grant_status(exchange: BootstrapExchange) -> dict[str, bool]:
        return {
            "consumed": runtime.authentication.browser_grant_was_consumed(
                exchange.token
            )
        }

    @app.get("/internal/readiness")
    async def internal_readiness() -> dict[str, object]:
        health = worker_health_status()

        def readiness_entry(name: str) -> dict[str, object]:
            check = worker_check(name)
            health_state = worker_health[name].effective_health()
            entry: dict[str, object] = {
                "status": check["status"],
                "last_error": health_state.last_error,
            }
            if health_state.parked:
                entry["parked"] = True
                if health_state.warning:
                    entry["warning"] = health_state.warning
            return entry

        target_root = runtime.query_target_root_readiness()
        return {
            "status": health["status"],
            "revision": health["revision"],
            "reconciliation": readiness_entry("quest_reconciliation_worker"),
            "drafting": readiness_entry("quest_drafting_worker"),
            "deepfetch": readiness_entry("first_question_deepfetch_worker"),
            "idea_stage": readiness_entry("idea_stage_worker"),
            "plan_stage": readiness_entry("plan_stage_worker"),
            "bundle_stage": readiness_entry("bundle_stage_worker"),
            "reasoning_stage": readiness_entry("reasoning_stage_worker"),
            "autonomous_creation": readiness_entry("autonomous_creation_worker"),
            "quest_completion": readiness_entry("quest_completion_worker"),
            "target_runs": readiness_entry("target_run_worker"),
            "target_root": target_root,
            "research_assets": readiness_entry("research_asset_intake_worker"),
            "research_asset_verification": readiness_entry("research_asset_verification_worker"),
        }

    @app.get("/internal/doctor")
    def internal_doctor() -> dict[str, object]:
        harness = runtime.harnesses.query_status()
        target_root = runtime.query_target_root_readiness()
        runtime_protection = runtime.query_runtime_observability()
        inhibitor = runtime_protection.get("inhibitor")
        capability = (
            inhibitor.get("capability")
            if isinstance(inhibitor, dict)
            else None
        )
        return {
            **harness,
            "status": (
                "ready"
                if harness.get("status") == "ready"
                and target_root.get("status") == "ready"
                and runtime_protection.get("status") == "ready"
                and isinstance(capability, dict)
                and capability.get("status") == "ready"
                else "unavailable"
            ),
            "target_root": target_root,
            "runtime_protection": runtime_protection,
        }

    @app.post("/internal/harness-conformance")
    def start_harness_conformance(
        request: StartHarnessConformanceRequest,
    ) -> dict[str, object]:
        return runtime.harnesses.start_full_conformance(
            FullConformanceRequest(**request.model_dump())
        ).as_public_dict()

    @app.post("/auth/bootstrap")
    def exchange_bootstrap(exchange: BootstrapExchange) -> JSONResponse:
        session = runtime.authentication.exchange_bootstrap_token(exchange.token)
        if session is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "bootstrap_token_invalid"},
            )
        response = JSONResponse(
            {
                "status": "authenticated",
                "csrf_token": session.csrf_token,
                "expires_at": session.expires_at,
            }
        )
        _set_session_cookie(response, session)
        return response

    @app.get("/api/v1/external-mcp")
    def get_external_mcp():
        return runtime.external_mcp.read_config().as_redacted_dict()

    @app.exception_handler(SearchSourceError)
    async def source_error(_request: Request, error: SearchSourceError) -> JSONResponse:
        status = 404 if error.code.endswith("not_found") else 409 if any(
            term in error.code for term in ("stale", "conflict")) else 422
        return _error(status, error.code)

    @app.get("/api/v1/search-sources")
    def get_search_sources():
        return {"sources": runtime.search_sources.list(), "templates": runtime.search_sources.templates()}

    @app.post("/api/v1/search-sources/test")
    async def test_search_source(request: Request):
        value = await source_payload(request, {"form", "source_id", "expected_version", "probe_query"}, {"form"})
        return await asyncio.to_thread(runtime.search_sources.test, value["form"],
            source_id=value.get("source_id"), expected_version=value.get("expected_version"),
            probe_query=value.get("probe_query", "deep learning"))

    @app.post("/api/v1/search-sources", status_code=201)
    async def add_search_source(request: Request):
        value = await source_payload(request, {"form", "matching_test_ref"}, {"form"})
        source = await asyncio.to_thread(runtime.search_sources.save, value["form"],
            matching_test_ref=value.get("matching_test_ref"))
        return {"source": source, "receipt": {"scope": "shared", "source_id": source["source_id"], "version": source["version"]}}

    @app.put("/api/v1/search-sources/{source_id}")
    async def update_search_source(source_id: str, request: Request):
        value = await source_payload(request, {"form", "matching_test_ref", "expected_version"}, {"form", "expected_version"})
        source = await asyncio.to_thread(runtime.search_sources.save, value["form"], source_id=source_id,
            expected_version=value["expected_version"], matching_test_ref=value.get("matching_test_ref"))
        return {"source": source, "receipt": {"scope": "shared", "source_id": source["source_id"], "version": source["version"]}}

    async def source_payload(request: Request, allowed: set[str], required: set[str]):
        try:
            value = await request.json()
        except (ValueError, UnicodeDecodeError) as error:
            raise SearchSourceError("search_source_request_invalid") from error
        if not isinstance(value, dict) or set(value) - allowed or required - set(value):
            raise SearchSourceError("search_source_request_invalid")
        return value

    @app.get("/api/v1/quest-initializations/{initialization_id}/search-sources")
    def get_initialization_sources(initialization_id: str):
        runtime.owners.human_collaboration.query_quest_creation(initialization_id)
        return {"selection": runtime.search_sources.selection(InitializationScope(initialization_id)),
            "sources": runtime.search_sources.list()}

    @app.put("/api/v1/quest-initializations/{initialization_id}/search-sources")
    async def select_initialization_sources(initialization_id: str, request: Request):
        value = await source_payload(request, {"allowed_source_ids", "expected_revision"}, {"allowed_source_ids", "expected_revision"})
        selection = await asyncio.to_thread(runtime.owners.human_collaboration.save_search_source_selection,
            initialization_id, allowed_source_ids=value["allowed_source_ids"], expected_revision=value["expected_revision"])
        return {"selection": selection, "receipt": {"scope": selection["scope"], "revision": selection["revision"]}}

    @app.get("/api/v1/quests/{quest_ref}/search-sources")
    def get_quest_sources(quest_ref: str):
        if runtime.owners.research_graph.query_quest_by_ref(quest_ref) is None:
            raise SearchSourceError("search_source_scope_not_found")
        return {"selection": runtime.search_sources.selection(QuestScope(quest_ref)), "sources": runtime.search_sources.list()}

    @app.put("/api/v1/quests/{quest_ref}/search-sources")
    async def select_quest_sources(quest_ref: str, request: Request):
        if runtime.owners.research_graph.query_quest_by_ref(quest_ref) is None:
            raise SearchSourceError("search_source_scope_not_found")
        value = await source_payload(request, {"allowed_source_ids", "expected_revision"}, {"allowed_source_ids", "expected_revision"})
        selection = await asyncio.to_thread(runtime.search_sources.select, QuestScope(quest_ref),
            allowed_source_ids=tuple(value["allowed_source_ids"]) if isinstance(value["allowed_source_ids"], list) else value["allowed_source_ids"],
            expected_revision=value["expected_revision"])
        return {"selection": selection, "receipt": {"scope": selection["scope"], "revision": selection["revision"]}}

    @app.put("/api/v1/external-mcp")
    async def put_external_mcp(request: Request):
        try:
            value = await request.json()
            if not isinstance(value, dict) or set(value) != {"services", "expected_revision"} or not isinstance(value["expected_revision"], str):
                raise ExternalMcpError("external_mcp_config_invalid")
            services = parse_services(value["services"])
            saved = await asyncio.to_thread(runtime.external_mcp.save_config, services=services, expected_revision=value["expected_revision"])
            return saved.as_redacted_dict()
        except (ExternalMcpError, ValueError) as error:
            code = str(getattr(error, "code", "external_mcp_config_invalid"))
            return _contract_error(
                409 if code == "external_mcp_config_stale" else 422,
                code,
                details=getattr(error, "details", None),
                operation_id="external_mcp.config",
            )

    @app.post("/api/v1/external-mcp/test-connection")
    async def test_external_mcp_connection(request: Request):
        try:
            value = await request.json()
            if (
                not isinstance(value, dict)
                or "connection" not in value
                or set(value) - {"connection", "service_id"}
            ):
                raise ExternalMcpError("external_mcp_connection_invalid")
            raw_service_id = value.get("service_id")
            if raw_service_id is not None and (
                not isinstance(raw_service_id, str)
                or re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", raw_service_id) is None
            ):
                raise ExternalMcpError("external_mcp_connection_invalid")
            connection = parse_connection(value["connection"])
            return await asyncio.to_thread(
                runtime.external_mcp.test_connection,
                connection,
                service_id=raw_service_id,
            )
        except (ExternalMcpError, ValueError) as error:
            code = str(getattr(error, "code", "external_mcp_connection_invalid"))
            return _contract_error(
                422,
                code,
                details=getattr(error, "details", None),
                operation_id="external_mcp.test_connection",
                effect=True,
            )

    @app.post("/mcp/external")
    async def external_mcp(request: Request) -> Response:
        authorization = request.headers.get("authorization", "")
        token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else None
        try:
            message = await request.json()
        except (ValueError, UnicodeDecodeError):
            message = None
        status, payload, session_id = await asyncio.to_thread(runtime.external_mcp.dispatch_http, token, message)
        headers = {"Mcp-Session-Id": session_id} if session_id else None
        return Response(status_code=status, headers=headers) if payload is None else JSONResponse(payload, status_code=status, headers=headers)

    @app.post("/mcp")
    async def semantic_mcp(request: Request) -> Response:
        authorization = request.headers.get("authorization", "")
        token = (
            authorization.removeprefix("Bearer ")
            if authorization.startswith("Bearer ")
            else None
        )
        try:
            message = await request.json()
        except (UnicodeDecodeError, json.JSONDecodeError):
            message = None
        method = message.get("method") if isinstance(message, dict) else None
        if method != "initialize":
            protocol_version = request.headers.get("mcp-protocol-version")
            if protocol_version is None:
                return _error(400, "mcp_protocol_version_required")
            if protocol_version != MCP_PROTOCOL_VERSION:
                return _error(400, "mcp_protocol_version_unsupported")
        status, payload, response_session_id = await asyncio.to_thread(
            runtime.harnesses.dispatch_mcp_http,
            token,
            message,
            mcp_session_id=request.headers.get("mcp-session-id"),
        )
        response_headers = (
            {"Mcp-Session-Id": response_session_id}
            if response_session_id is not None
            else None
        )
        if payload is None:
            return Response(status_code=status, headers=response_headers)
        return JSONResponse(
            payload,
            status_code=status,
            headers=response_headers,
        )

    @app.post("/auth/launch")
    async def exchange_browser_grant(request: Request) -> FileResponse:
        content_type = request.headers.get("content-type", "").split(";", 1)[0]
        if content_type != "application/x-www-form-urlencoded":
            raise HTTPException(status_code=415, detail={"code": "form_required"})
        if request.headers.get("origin") != "null":
            raise HTTPException(status_code=403, detail={"code": "origin_invalid"})
        body = await request.body()
        if len(body) > 512:
            raise HTTPException(status_code=400, detail={"code": "grant_invalid"})
        try:
            values = parse_qs(body.decode("ascii"), strict_parsing=True)
            grants = values["token"]
            if len(grants) != 1:
                raise ValueError
            grant = grants[0]
        except (KeyError, UnicodeDecodeError, ValueError) as error:
            raise HTTPException(
                status_code=400, detail={"code": "grant_invalid"}
            ) from error
        session = await asyncio.to_thread(
            runtime.authentication.exchange_browser_grant, grant
        )
        if session is None:
            raise HTTPException(
                status_code=401,
                detail={"code": "browser_grant_invalid"},
            )
        response = FileResponse(web_root / "index.html")
        _set_session_cookie(response, session)
        return response

    @app.post("/auth/logout")
    def logout(request: Request) -> JSONResponse:
        csrf_token = request.headers.get("x-csrf-token", "")
        session_token = request.state.session_token
        if session_token is not None and not runtime.authentication.revoke_session(
            session_token, csrf_token
        ):
            if not trust_ssh_loopback:
                raise HTTPException(status_code=403, detail={"code": "csrf_invalid"})
        response = JSONResponse({"status": "logged_out"})
        response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict")
        response.delete_cookie(CSRF_COOKIE, path="/", samesite="strict")
        return response

    @app.get("/api/v1/session")
    def session_status() -> dict[str, str]:
        return {"status": "authenticated"}

    @app.post("/api/v1/companion/content-credentials", status_code=201)
    async def save_writing_credential(request: Request):
        # Parse manually: validation responses must never echo the secret input.
        from meta_research.writing_credentials import WritingCredentials
        try:
            value = await request.json()
            if (not isinstance(value, dict)
                    or not {"scope_ref", "endpoint", "model", "api_key"} <= set(value)
                    or set(value) - {"scope_ref", "endpoint", "model", "api_key", "api_key_ref", "session_ref"}
                    or any(not isinstance(item, str) for item in value.values())):
                return _error(422, "content_model_credential_invalid")
            scope = require_current_collaboration_scope(value["scope_ref"], conflict_code="companion_scope_stale")
            if not scope.startswith("quest:"):
                return _error(422, "writing_quest_required")
            session_ref_val = value.get("session_ref")
            if session_ref_val is not None and "api_key_ref" in value:
                if not runtime.owners.human_collaboration.has_companion_writing_credential_binding(
                    scope, value["api_key_ref"], value["endpoint"], value["model"],
                    session_ref=session_ref_val,
                ):
                    return _error(422, "content_model_credential_invalid")
            reference = WritingCredentials(runtime.data_root.root).save(
                quest_ref=scope.removeprefix("quest:"), endpoint=value["endpoint"],
                model=value["model"], api_key=value["api_key"], api_key_ref=value.get("api_key_ref"),
                restore_bound_reference=("api_key_ref" in value and runtime.owners.human_collaboration.has_companion_writing_credential_binding(
                    scope, value["api_key_ref"], value["endpoint"], value["model"],
                    session_ref=session_ref_val)))
            return {"api_key_ref": reference}
        except (ValueError, TypeError, OSError):
            return _error(422, "content_model_credential_invalid")

    @app.get("/api/v1/companion/sessions")
    def list_companion_sessions(
        scope_ref: str | None = None,
        kind: Literal["all", "assistant", "writing"] = "all",
        include_closed: bool = False,
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            scope_ref, conflict_code="companion_scope_stale"
        )
        sessions = runtime.owners.human_collaboration.list_companion_sessions(
            scope, kind=kind, include_closed=include_closed
        )
        return {"scope_ref": scope, "sessions": sessions}

    @app.post("/api/v1/companion/sessions", status_code=201)
    def create_companion_session(
        request: Request, body: CompanionSessionCreateRequest
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            body.scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.create_companion_session(
            scope,
            _idempotency_key(request),
            session_kind=body.session_kind,
            title=body.title,
        )

    @app.patch("/api/v1/companion/sessions/{session_ref}")
    def update_companion_session(
        session_ref: str, body: CompanionSessionUpdateRequest
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            body.scope_ref, conflict_code="companion_scope_stale"
        )
        fields_set = body.model_fields_set
        return runtime.owners.human_collaboration.update_companion_session(
            scope,
            session_ref,
            title=body.title,
            update_title="title" in fields_set,
            status=body.status,
        )

    @app.get("/api/v1/companion/sessions/{session_ref}/messages")
    def companion_session_messages(
        session_ref: str,
        scope_ref: str | None = None,
        limit: int = 100,
        before_ordinal: int | None = None,
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.query_companion_session_messages(
            scope,
            session_ref,
            limit=limit,
            before_ordinal=before_ordinal,
        )

    @app.get("/api/v1/companion/sessions/{session_ref}/side")
    def get_companion_side_session(
        session_ref: str,
        scope_ref: str | None = None,
        limit: int = 100,
        before_ordinal: int | None = None,
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.query_side_session(
            scope,
            session_ref,
            limit=limit,
            before_ordinal=before_ordinal,
        )

    @app.post("/api/v1/companion/sessions/{session_ref}/side/messages", status_code=202)
    def send_companion_side_message(
        session_ref: str, request: Request, body: CompanionSideMessageRequest
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            body.scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.send_side_message(
            scope,
            session_ref,
            body.message,
            _idempotency_key(request),
        )

    @app.delete("/api/v1/companion/sessions/{session_ref}/side")
    def clear_companion_side_session(
        session_ref: str, scope_ref: str | None = None
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.clear_side_session(
            scope, session_ref
        )

    @app.post("/api/v1/companion/sessions/{session_ref}/side/fork")
    def fork_companion_side_session(
        session_ref: str, request: Request, body: CompanionSideForkRequest
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            body.scope_ref, conflict_code="companion_scope_stale"
        )
        return runtime.owners.human_collaboration.fork_side_session(
            scope,
            session_ref,
            _idempotency_key(request),
            title=body.title,
        )

    @app.post("/api/v1/companion/sessions/{session_ref}/snapshot/refresh")
    def refresh_writing_session_snapshot(
        session_ref: str,
        request: Request,
        body: CompanionWritingSnapshotRefreshRequest | None = None,
    ) -> dict[str, object]:
        scope = require_current_collaboration_scope(
            None if body is None else body.scope_ref,
            conflict_code="companion_scope_stale",
        )
        return runtime.owners.human_collaboration.refresh_writing_session_snapshot(
            scope,
            session_ref,
            _idempotency_key(request),
        )

    @app.post("/api/v1/companion/messages", status_code=202)
    def send_companion_message(
        request: Request, message: CompanionMessageRequest
    ) -> dict[str, object]:
        scope_ref = require_current_collaboration_scope(
            message.scope_ref,
            conflict_code="companion_scope_stale",
        )
        return runtime.owners.human_collaboration.send_companion_message(
            scope_ref,
            message.message,
            _idempotency_key(request),
            session_ref=message.session_ref,
            view_context=(
                None
                if message.view_context is None
                else message.view_context.model_dump()
            ),
            guidance_options=None if message.guidance_options is None else message.guidance_options.model_dump(),
            writing_request=None if message.writing_request is None else message.writing_request.model_dump(),
        )

    @app.get("/api/v1/companion/files")
    def companion_files(scope_ref: str, offset: int = 0, limit: int = 50):
        from meta_research.semantic_mcp import SemanticMcpError
        scope = require_current_collaboration_scope(scope_ref, conflict_code="companion_scope_stale")
        session = runtime.owners.human_collaboration.query_companion(scope)
        if session.get("session_ref") is None:
            return {"files": [], "offset": offset, "next_offset": None}
        try:
            page = runtime.root_workspaces.list_companion_files(scope, session["session_ref"],
                offset=offset, limit=limit)
        except SemanticMcpError as error:
            raise OwnerConflict(error.code) from error
        for item in page["files"]:
            item["download_url"] = "/api/v1/companion/files/content?scope_ref=" + quote(scope, safe="") + "&workspace_ref=" + quote(item["workspace_ref"], safe="") + "&path=" + quote(item["path"], safe="") + "&sha256=" + str(item["sha256"])
        return page

    @app.get("/api/v1/companion/files/content")
    def companion_file_content(scope_ref: str, workspace_ref: str, path: str, sha256: str):
        import mimetypes
        from meta_research.semantic_mcp import SemanticMcpError
        scope = require_current_collaboration_scope(scope_ref, conflict_code="companion_scope_stale")
        session = runtime.owners.human_collaboration.query_companion(scope)
        if session.get("session_ref") is None:
            raise HTTPException(404, "companion_session_not_found")
        try:
            item = runtime.root_workspaces.download_companion_session(scope, session["session_ref"],
                workspace_ref=workspace_ref, path=path, expected_sha256=sha256)
        except SemanticMcpError as error:
            raise OwnerConflict(error.code) from error
        return Response(item["content"], media_type=mimetypes.guess_type(path)[0] or "application/octet-stream",
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(Path(path).name, safe=""),
                     "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.post("/api/v1/companion/sessions/new")
    def start_new_companion_session(request: Request, message: CompanionNewSessionRequest) -> dict[str, object]:
        scope_ref = require_current_collaboration_scope(message.scope_ref, conflict_code="companion_scope_stale")
        return runtime.owners.human_collaboration.start_new_companion_session(
            scope_ref, _idempotency_key(request), session_ref=message.session_ref
        )

    async def conversation_stream(
        request: Request, query: Callable[[], dict[str, object]]
    ) -> StreamingResponse:
        # Resolve the exact Owner identity before committing the HTTP status.
        initial = await asyncio.to_thread(query)
        return _ShutdownAwareStreamingResponse(
            _chat_reply_stream(runtime, request, query, initial, shutdown=stream_shutdown),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
            shutdown=stream_shutdown,
        )

    @app.get("/api/v1/companion/messages/{interaction_ref}/stream")
    async def stream_companion_reply(
        interaction_ref: str, request: Request, scope_ref: str
    ) -> StreamingResponse:
        return await conversation_stream(
            request,
            lambda: runtime.owners.human_collaboration.query_companion_reply(
                scope_ref, interaction_ref
            ),
        )

    @app.get(
        "/api/v1/quest-initializations/{initialization_id}/intent-session/"
        "turns/{turn_ref}/stream"
    )
    async def stream_intent_reply(
        initialization_id: str, turn_ref: str, request: Request
    ) -> StreamingResponse:
        return await conversation_stream(
            request,
            lambda: runtime.owners.human_collaboration.query_intent_reply(
                initialization_id, turn_ref
            ),
        )

    @app.get(
        "/api/v1/manual-question-creations/{context_ref}/drafting-session/"
        "turns/{turn_ref}/stream"
    )
    async def stream_manual_drafting_reply(
        context_ref: str, turn_ref: str, request: Request
    ) -> StreamingResponse:
        return await conversation_stream(
            request,
            lambda: runtime.owners.human_collaboration.query_manual_drafting_reply(
                context_ref, turn_ref
            ),
        )

    def read_human_request_revision(request_ref: str, revision: int) -> dict[str, object]:
        with runtime._database.read_snapshot():
            recorded = runtime.owners.human_collaboration.query_human_request(
                request_ref, materialize_expiration=False
            )
            if recorded is None:
                raise OwnerConflict("human_request_not_found")
            if recorded["revision"] != revision:
                raise OwnerConflict("human_request_revision_conflict")
            return recorded

    @app.get("/api/v1/human-requests/{request_ref}")
    def read_human_request(
        request_ref: str, revision: int = Query(ge=1)
    ) -> dict[str, object]:
        return read_human_request_revision(request_ref, revision)

    @app.get("/api/v1/human-requests/{request_ref}/handoff")
    def read_human_request_handoff(
        request_ref: str, revision: int = Query(ge=1)
    ) -> dict[str, object]:
        return build_human_request_handoff(read_human_request_revision(request_ref, revision))

    @app.get("/api/v1/human-requests/{request_ref}/handoff.{format}")
    def download_human_request_handoff(
        request_ref: str, format: Literal["md", "html", "pdf"], revision: int = Query(ge=1)
    ) -> Response:
        recorded = read_human_request_revision(request_ref, revision)
        handoff = build_human_request_handoff(recorded)
        body = {"md": handoff_markdown, "html": handoff_html, "pdf": handoff_pdf}[format](handoff)
        filename = f"human-request-{recorded['request_id']}-r{revision}.{format}"
        return Response(
            content=body, media_type={"md": "text/markdown", "html": "text/html", "pdf": "application/pdf"}[format],
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )

    @app.post("/api/v1/human-requests/{request_ref}/responses", status_code=201)
    async def respond_to_human_request(
        request_ref: str,
        request: Request,
        response: HumanRequestResponseRequest,
    ) -> dict[str, object]:
        reply = response.as_reply()
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.respond_to_human_request(
                request_ref, reply=reply, idempotency_key=_idempotency_key(request)),
            slots=asset_io_slots, timeout_code="human_response_delivery_timeout")

    @app.post("/api/v1/human-requests/{request_ref}/retry")
    def retry_human_request_operation(
        request_ref: str,
        request: Request,
        command: HumanRequestRetryCommand,
    ) -> dict[str, object]:
        def agent_retry_result(current: dict[str, object]) -> dict[str, object]:
            open_effect = current.get("open_effect")
            binding = (
                None
                if not isinstance(open_effect, dict)
                else open_effect.get("operation_binding")
            )
            waiters = current.get("direct_waiters")
            waiter = (
                waiters[0]
                if isinstance(waiters, list)
                and len(waiters) == 1
                and isinstance(waiters[0], dict)
                else None
            )
            validation = (
                None if waiter is None else waiter.get("resume_validation")
            )
            consumption = (
                None
                if not isinstance(validation, dict)
                else validation.get("consumption")
            )
            succeeded = bool(
                current.get("status") == "satisfied"
                and waiter is not None
                and waiter.get("status") == "consumed"
                and isinstance(binding, dict)
                and isinstance(consumption, dict)
                and consumption.get("work_ref") == binding.get("task_ref")
            )
            return {
                **current,
                "retry": {
                    "status": "succeeded" if succeeded else "processing"
                },
            }

        current = runtime.owners.agent_runtime.query_human_request(request_ref)
        target = None if current is None else current.get("target_assertion")
        idempotency_key = _idempotency_key(request)
        if (
            current is None
            or current.get("kind") != "system_operation_help"
            or not isinstance(current.get("open_effect"), dict)
        ):
            raise OwnerConflict("system_operation_retry_unavailable")
        response_key = "system-operation-retry:" + canonical_hash(
            {"request_ref": request_ref, "idempotency_key": idempotency_key}
        )
        reply = ProvidedReply(command.note, {"action": "retry"})
        if current.get("status") == "satisfied":
            # Only the original command identity may replay a terminal Retry.
            runtime.owners.human_collaboration.respond_to_human_request(
                request_ref,
                reply=reply,
                idempotency_key=response_key,
            )
            reconciled = runtime.owners.agent_runtime.reconcile_root_human_request(
                request_ref
            )
            unpark_workers()
            return agent_retry_result(current if reconciled is None else reconciled)
        if current.get("status") != "open":
            raise OwnerConflict("system_operation_retry_unavailable")
        runtime.owners.human_collaboration.respond_to_human_request(
            request_ref,
            reply=reply,
            idempotency_key=response_key,
        )
        reconciled = runtime.owners.agent_runtime.reconcile_root_human_request(
            request_ref
        )
        if reconciled is None:
            reconciled = runtime.owners.agent_runtime.query_human_request(request_ref)
        if reconciled is None:
            raise OwnerConflict("human_request_not_found")
        unpark_workers()
        return agent_retry_result(reconciled)

    @app.post("/api/v1/human-collaboration/guidance", status_code=201)
    def submit_human_guidance(
        request: Request, submission: HumanGuidanceSubmissionRequest,
    ) -> dict[str, object]:
        scope = submission.scope_ref
        if not scope.startswith("quest:") or len(scope) <= len("quest:"):
            raise OwnerConflict("guidance_quest_required")
        quest_ref = scope.removeprefix("quest:")
        semantic_scope = submission.semantic_scope
        if submission.proposal_ref is None and submission.expected_proposal_hash is None:
            if semantic_scope is None:
                semantic_scope = {"kind": "quest", "quest_ref": quest_ref}
        return runtime.owners.human_collaboration.submit_human_guidance(
            quest_ref=quest_ref, original_text=submission.text,
            strength=submission.strength, idempotency_key=_idempotency_key(request),
            work_materials=submission.work_materials.model_dump() if submission.work_materials is not None else None,
            proposal_ref=submission.proposal_ref,
            expected_proposal_hash=submission.expected_proposal_hash,
            semantic_scope=semantic_scope,
        )

    @app.post("/api/v1/human-collaboration/agent-proposals", status_code=201)
    def record_agent_proposal(
        request: Request, proposal: AgentProposalRequest
    ) -> dict[str, object]:
        scope_ref = require_current_collaboration_scope(
            proposal.scope_ref,
            conflict_code="agent_proposal_scope_stale",
        )
        return runtime.owners.human_collaboration.record_agent_proposal(
            scope_ref,
            proposal.proposal,
            _idempotency_key(request),
        )

    @app.post(
        "/api/v1/human-collaboration/agent-proposals/{proposal_ref}/revisions",
        status_code=201,
    )
    def revise_agent_proposal(
        proposal_ref: str, request: Request, revision: AgentProposalRevisionRequest,
    ) -> dict[str, object]:
        require_current_collaboration_scope(revision.expected_scope_ref,
            conflict_code="agent_proposal_scope_stale")
        return runtime.owners.human_collaboration.revise_agent_proposal(
            proposal_ref, expected_scope_ref=revision.expected_scope_ref,
            expected_proposal_hash=revision.expected_proposal_hash,
            proposal=revision.proposal, idempotency_key=_idempotency_key(request))

    @app.post(
        "/api/v1/human-collaboration/agent-proposals/{proposal_ref}/soft-constraint",
        status_code=201,
    )
    def convert_agent_proposal_to_soft_constraint(
        proposal_ref: str,
        request: Request,
        conversion: GuidanceProposalConversionRequest,
    ) -> dict[str, object]:
        require_current_collaboration_scope(
            conversion.expected_scope_ref,
            conflict_code="agent_proposal_scope_stale",
        )
        return runtime.owners.human_collaboration.convert_agent_proposal_to_soft_constraint(
            proposal_ref,
            expected_scope_ref=conversion.expected_scope_ref,
            expected_proposal_hash=conversion.expected_proposal_hash,
            idempotency_key=_idempotency_key(request),
            strength=conversion.strength,
        )

    @app.post(
        "/api/v1/human-collaboration/agent-proposals/{proposal_ref}/command-draft",
        status_code=201,
    )
    def convert_agent_proposal_to_command_draft(
        proposal_ref: str,
        request: Request,
        conversion: AgentProposalConversionRequest,
    ) -> dict[str, object]:
        require_current_collaboration_scope(
            conversion.expected_scope_ref,
            conflict_code="agent_proposal_scope_stale",
        )
        return (
            runtime.owners.human_collaboration.convert_agent_proposal_to_command_draft(
                proposal_ref,
                expected_scope_ref=conversion.expected_scope_ref,
                expected_proposal_hash=conversion.expected_proposal_hash,
                idempotency_key=_idempotency_key(request),
            )
        )

    @app.post(
        "/api/v1/human-collaboration/soft-constraints/{constraint_ref}/withdrawals"
    )
    def withdraw_soft_constraint(
        constraint_ref: str,
        request: Request,
        withdrawal: WithdrawSoftConstraintRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.withdraw_soft_constraint(
            constraint_ref,
            withdrawal.expected_revision,
            _idempotency_key(request),
        )

    @app.post("/api/v1/human-collaboration/commands", status_code=201)
    def create_command_draft(
        request: Request, command: CommandDraftRequest
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.create_command_draft(
            command.scope_ref,
            command.command,
            _idempotency_key(request),
        )

    @app.post(
        "/api/v1/human-collaboration/commands/{intent_id}/revisions",
        status_code=201,
    )
    def revise_command_draft(
        intent_id: str,
        request: Request,
        revision: CommandRevisionRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.revise_command_draft(
            intent_id,
            revision.expected_revision,
            revision.command,
            _idempotency_key(request),
        )

    @app.post(
        "/api/v1/human-collaboration/commands/{intent_id}/previews",
        status_code=201,
    )
    def preview_command(
        intent_id: str,
        request: Request,
        preview: CommandPreviewRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.preview_command(
            intent_id,
            preview.draft_revision,
            preview.draft_hash,
            _idempotency_key(request),
        )

    @app.post(
        "/api/v1/human-collaboration/commands/{intent_id}/confirmations",
        status_code=201,
    )
    def confirm_command(
        intent_id: str,
        request: Request,
        confirmation: CommandConfirmationRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.confirm_command(
            intent_id,
            confirmation.draft_revision,
            confirmation.draft_hash,
            confirmation.preview_ref,
            confirmation.preview_hash,
            _idempotency_key(request),
        )

    @app.post(
        "/api/v1/human-collaboration/commands/{intent_id}/executions",
        status_code=201,
    )
    def execute_confirmed_command(
        intent_id: str,
        request: Request,
        execution: CommandExecutionRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.execute_confirmed_command(
            intent_id,
            execution.confirmation_receipt_ref,
            _idempotency_key(request),
        )
        draft = result.get("draft") if isinstance(result, dict) else None
        payload = draft.get("payload") if isinstance(draft, dict) else None
        if (
            isinstance(draft, dict)
            and draft.get("command_kind") == "research_control"
            and isinstance(payload, dict)
            and payload.get("action") in {"resume", "restore", "normal_switch", "forced_switch"}
        ):
            unpark_workers()
        return result

    @app.post(
        "/api/v1/human-collaboration/commands/{intent_id}/authorizations",
        status_code=201,
    )
    def decide_capability_authorization(
        intent_id: str,
        request: Request,
        authorization: CapabilityAuthorizationRequest,
    ) -> dict[str, object]:
        command = runtime.owners.human_collaboration.query_command(intent_id)
        receipt = command.get("confirmation_receipt")
        if (
            not isinstance(receipt, dict)
            or receipt.get("receipt_ref") != authorization.confirmation_receipt_ref
        ):
            raise OwnerConflict("authorization_confirmation_invalid")
        decision = authorization.model_dump()
        if decision.get("capability") == "opentelemetry_export":
            scope = decision.get("scope")
            if not isinstance(scope, dict):
                raise OwnerConflict("telemetry_authorization_scope_invalid")
            runtime.validate_telemetry_authorization_request(
                scope_ref=str(command["scope_ref"]),
                capability="opentelemetry_export",
                decision=str(decision.get("decision")),
                scope=scope,
                confirmation_receipt_ref=authorization.confirmation_receipt_ref,
            )
        recorded = runtime.owners.human_collaboration.decide_capability_authorization(
            str(command["scope_ref"]),
            decision,
            _idempotency_key(request),
        )
        if recorded.get("capability") == "opentelemetry_export":
            try:
                runtime.apply_telemetry_authorization(recorded)
            except RuntimeProtectionUnavailable as error:
                raise OwnerConflict(error.code) from error
            except (OSError, ValueError) as error:
                raise OwnerConflict("telemetry_provider_unavailable") from error
        return recorded

    @app.get("/api/v1/server-materials/browse")
    def browse_server_materials(request: Request, path: str = "/", cursor: str | None = None, limit: int = 50):
        return runtime.root_workspaces.server_files.browse(
            actor=request.state.session_token, path=path, cursor=cursor, limit=limit)

    @app.get("/api/v1/server-materials/inspect")
    def inspect_server_material(request: Request, path: str, description: str = ""):
        return runtime.root_workspaces.server_files.inspect(path, description=description)

    @app.delete("/api/v1/server-materials/cursors/{cursor}")
    def cancel_server_material_cursor(request: Request, cursor: str):
        return runtime.root_workspaces.server_files.cancel(actor=request.state.session_token, cursor=cursor)

    @app.post("/api/v1/quest-initializations", status_code=201)
    async def create_quest_initialization(
        request: Request,
        draft: OpenQuestRequest,
    ) -> dict[str, object]:
        owner_draft = draft.model_dump()
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.create_quest(
                owner_draft, idempotency_key
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.put("/api/v1/quest-initializations/{initialization_id}/draft")
    async def revise_quest_initialization(
        initialization_id: str,
        request: Request,
        draft: ReviseQuestDraftV2Request,
    ) -> dict[str, object]:
        owner_draft = draft.draft.model_dump(exclude={"material_manifest"})
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.revise_quest_draft(
                initialization_id,
                owner_draft,
                draft.expected_draft_hash,
                idempotency_key,
                draft.expected_draft_revision,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.post("/api/v1/quest-initializations/{initialization_id}/material-references", status_code=201)
    def register_creation_materials(initialization_id: str, request: Request, submission: WorkMaterialSubmissionRequest):
        return runtime.owners.human_collaboration.register_work_materials(anchor_kind="creation", anchor_ref=initialization_id,
            command=submission.model_dump(), idempotency_key=_idempotency_key(request))

    @app.post("/api/v1/manual-question-creations/{context_ref}/material-references", status_code=201)
    def register_manual_materials(context_ref: str, request: Request, submission: WorkMaterialSubmissionRequest):
        return runtime.owners.human_collaboration.register_work_materials(anchor_kind="manual", anchor_ref=context_ref,
            command=submission.model_dump(), idempotency_key=_idempotency_key(request))

    @app.get("/api/v1/work-materials/receiver")
    def current_material_receiver(quest_ref: str, question_ref: str | None = None):
        return runtime.owners.human_collaboration.current_material_receiver(quest_ref, question_ref)

    @app.get("/api/v1/quest-initializations/{initialization_id}/material-receiver")
    def creation_material_receiver(initialization_id: str):
        return runtime.owners.human_collaboration.material_receiver("creation", initialization_id)

    @app.get("/api/v1/manual-question-creations/{context_ref}/material-receiver")
    def manual_material_receiver(context_ref: str):
        return runtime.owners.human_collaboration.material_receiver("manual", context_ref)

    @app.get("/api/v1/work-materials/{reference_ref}")
    def query_work_material(reference_ref: str):
        return runtime.owners.human_collaboration.query_work_material(reference_ref)

    @app.patch("/api/v1/work-materials/{reference_ref}/visibility")
    def update_work_material_visibility(reference_ref: str, body: WorkMaterialVisibilityRequest):
        return runtime.owners.human_collaboration.set_work_material_visibility(
            reference_ref, visible_to_agents=body.visible_to_agents,
        )

    @app.get("/api/v1/work-materials/{reference_ref}/discover")
    def discover_work_material(reference_ref: str, request: Request, path: str = "", cursor: str | None = None, limit: int = 50):
        return runtime.owners.human_collaboration.discover_work_materials(reference_ref=reference_ref, actor=request.state.session_token,
            path=path, cursor=cursor, limit=limit)

    @app.get("/api/v1/work-materials/{reference_ref}/read")
    def read_work_material(reference_ref: str, request: Request, observation_ref: str, path: str = "", offset: int = 0, max_bytes: int = 65536):
        return runtime.owners.human_collaboration.read_work_material(reference_ref=reference_ref, actor=request.state.session_token,
            path=path, observation_ref=observation_ref, offset=offset, max_bytes=max_bytes)

    @app.post(
        "/api/v1/quest-initializations/{initialization_id}/proposal",
        status_code=202,
    )
    async def generate_question_proposal(
        initialization_id: str,
        request: Request,
        generation: GenerateProposalRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.generate_question_proposal(
                initialization_id,
                generation.expected_draft_hash,
                idempotency_key,
                generation.expected_draft_revision,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.post(
        "/api/v1/quest-initializations/{initialization_id}/proposal-generations",
        status_code=202,
    )
    async def enqueue_question_proposal(
        initialization_id: str,
        request: Request,
        generation: GenerateProposalRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.generate_question_proposal(
                initialization_id,
                generation.expected_draft_hash,
                idempotency_key,
                generation.expected_draft_revision,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.put("/api/v1/quest-initializations/{initialization_id}/proposal")
    async def save_question_proposal(
        initialization_id: str,
        request: Request,
        proposal: SaveProposalRequest,
    ) -> dict[str, object]:
        content = proposal.content.model_dump()
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.save_question_proposal(
                initialization_id,
                proposal.expected_draft_hash,
                content,
                idempotency_key,
                proposal.expected_draft_revision,
                proposal.expected_proposal_ref,
                proposal.expected_proposal_hash,
                proposal.explicit_review,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.post("/api/v1/quest-initializations/{initialization_id}/compute-probe")
    def observe_host_compute(
        initialization_id: str,
        request: Request,
        selection: ComputeProbeRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.observe_host_compute(
            initialization_id,
            selection.selected_device_uuids,
            _idempotency_key(request),
        )

    @app.post("/api/v1/quest-initializations/{initialization_id}/acquisition-session")
    def prepare_acquisition_session(
        initialization_id: str,
        request: Request,
        response: Response,
        preparation: PrepareAcquisitionSessionRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.prepare_acquisition_session(
            initialization_id,
            preparation.expected_draft_hash,
            _idempotency_key(request),
            preparation.expected_draft_revision,
            asynchronous=True,
        )
        session = result.get("acquisition_session")
        if isinstance(session, dict) and session.get("status") == "probing":
            response.status_code = 202
        return result

    @app.post(
        "/api/v1/quest-initializations/{initialization_id}/intent-session/messages",
        status_code=202,
    )
    def send_intent_message(
        initialization_id: str,
        request: Request,
        message: IntentMessageRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.send_intent_message(
            initialization_id,
            expected_draft_revision=message.expected_draft_revision,
            expected_draft_hash=message.expected_draft_hash,
            message=message.message,
            idempotency_key=_idempotency_key(request),
        )

    @app.post("/api/v1/quest-initializations/{initialization_id}/intent-session/new")
    def start_new_intent_session(initialization_id: str, request: Request) -> dict[str, object]:
        return runtime.owners.human_collaboration.start_new_intent_session(initialization_id, _idempotency_key(request))

    @app.post(
        "/api/v1/quest-initializations/{initialization_id}/confirmation-preview",
        status_code=201,
    )
    async def preview_quest_confirmation(
        initialization_id: str,
        request: Request,
        preview: ConfirmationPreviewRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.preview_confirmation(
                initialization_id,
                quest_draft_revision=preview.quest_draft_revision,
                quest_draft_hash=preview.quest_draft_hash,
                proposal_ref=preview.proposal_ref,
                proposal_hash=preview.proposal_hash,
                idempotency_key=idempotency_key,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.post(
        "/api/v1/quest-initializations/{initialization_id}/confirmation",
        status_code=202,
    )
    async def confirm_quest_initialization(
        initialization_id: str,
        request: Request,
        confirmation: ConfirmQuestRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.confirm_quest(
                initialization_id,
                quest_draft_revision=confirmation.quest_draft_revision,
                quest_draft_hash=confirmation.quest_draft_hash,
                proposal_ref=confirmation.proposal_ref,
                proposal_hash=confirmation.proposal_hash,
                preview_ref=confirmation.preview_ref,
                preview_hash=confirmation.preview_hash,
                idempotency_key=idempotency_key,
            ),
            slots=asset_io_slots,
            timeout_code="quest_material_io_timeout",
        )

    @app.post("/api/v1/quest-initializations/{initialization_id}/cancel")
    def cancel_quest_initialization(
        initialization_id: str, request: Request
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.cancel_quest(
            initialization_id, _idempotency_key(request)
        )

    @app.get("/api/v1/quest-initializations/current")
    def query_current_quest_initialization() -> dict[str, object] | None:
        return runtime.owners.human_collaboration.query_current_quest_creation()

    @app.get("/api/v1/quest-initializations/{initialization_id}")
    def query_quest_initialization(
        initialization_id: str,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.query_quest_creation(
            initialization_id
        )

    @app.get("/api/v1/quest-initializations/{initialization_id}/proposal-output")
    def query_proposal_output(
        initialization_id: str,
        generation_ref: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=65536, ge=4, le=262144),
    ) -> JSONResponse:
        from meta_research.proposal_output import read_proposal_output
        from meta_research.provider_supervisor import ProviderSupervisorError

        creation = runtime.owners.human_collaboration.query_quest_creation(initialization_id)
        generation = creation.get("proposal_generation")
        if not generation or generation["ref"] != generation_ref:
            return _error(409, "proposal_output_generation_changed")
        try:
            page = read_proposal_output(runtime.data_root.root, generation, after, limit)
        except (OSError, ValueError, ProviderSupervisorError) as error:
            code = str(error) if isinstance(error, ValueError) else "proposal_output_unavailable"
            return _error(409 if "cursor" in code else 503, code)
        return JSONResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/quest-initializations/{initialization_id}/preparation-output")
    def query_preparation_output(
        initialization_id: str,
        request_ref: str,
        preparation_ref: str | None = None,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=65536, ge=4, le=262144),
    ) -> JSONResponse:
        from meta_research.proposal_output import read_preparation_output
        from meta_research.provider_supervisor import ProviderSupervisorError

        creation = runtime.owners.human_collaboration.query_quest_creation(initialization_id)
        deepfetch = creation.get("deepfetch")
        draft = creation["quest_draft"]
        if (creation.get("route") != "deepfetch" or not deepfetch
                or deepfetch["request_ref"] != request_ref
                or preparation_ref is not None and preparation_ref != deepfetch.get("preparation", {}).get("ref", request_ref)
                or deepfetch["freshness"] != "current"
                or deepfetch["basis_revision"] != draft["revision"]
                or deepfetch["basis_hash"] != draft["hash"]):
            return _error(409, "preparation_output_request_changed")
        try:
            page = read_preparation_output(runtime.data_root.root, deepfetch, after, limit)
        except (OSError, ValueError, ProviderSupervisorError) as error:
            code = str(error) if isinstance(error, ValueError) else "proposal_output_unavailable"
            return _error(409 if "cursor" in code else 503, code)
        if preparation_ref is None:
            page["generation_ref"] = request_ref
        return JSONResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/quest-initializations/{initialization_id}/intent-session")
    def query_intent_session(initialization_id: str) -> dict[str, object]:
        view = runtime.owners.human_collaboration.query_quest_creation(
            initialization_id
        )
        return {"intent_session": view["intent_session"]}

    @app.post("/api/v1/manual-question-creations", status_code=201)
    def open_manual_question_creation(
        request: Request,
        target: OpenManualQuestionCreationRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.open_manual_question_creation(
            quest_ref=target.quest_ref,
            parent_question_ref=target.parent_question_ref,
            idempotency_key=_idempotency_key(request),
        )

    @app.get("/api/v1/manual-question-creations/current")
    def query_current_manual_question_creation(
        quest_ref: str = Query(min_length=1, max_length=64),
        parent_question_ref: str = Query(min_length=1, max_length=64),
    ) -> dict[str, object] | None:
        return (
            runtime.owners.human_collaboration.query_current_manual_question_creation(
                quest_ref=quest_ref,
                parent_question_ref=parent_question_ref,
            )
        )

    @app.get("/api/v1/manual-question-creations/{context_ref}")
    def query_manual_question_creation(context_ref: str) -> dict[str, object]:
        return runtime.owners.human_collaboration.query_manual_question_creation(
            context_ref
        )

    @app.post("/api/v1/manual-question-creations/{context_ref}/understanding")
    def prepare_manual_creation_understanding(context_ref: str, request: Request) -> dict[str, object]:
        return runtime.owners.human_collaboration.prepare_manual_creation_understanding(context_ref, idempotency_key=_idempotency_key(request))

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/seed-confirmation",
        status_code=201,
    )
    async def confirm_manual_creation_seed(
        context_ref: str,
        request: Request,
        confirmation: ConfirmManualSeedRequest,
    ) -> dict[str, object]:
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.confirm_manual_creation_seed(
                context_ref,
                seed=confirmation.seed.model_dump(),
                idempotency_key=_idempotency_key(request),
            ),
            slots=asset_io_slots,
            timeout_code="manual_creation_material_io_timeout",
        )

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/deepfetch",
        status_code=202,
    )
    def start_manual_creation_deepfetch(
        context_ref: str,
        request: Request,
        selection: ManualResearchPathRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.start_manual_creation_deepfetch(
            context_ref,
            expected_seed_ref=selection.expected_seed_ref,
            expected_seed_hash=selection.expected_seed_hash,
            idempotency_key=_idempotency_key(request),
        )
        unpark_workers()
        return result

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/ai-draft",
        status_code=202,
    )
    def request_manual_ai_draft(
        context_ref: str,
        request: Request,
        draft: ManualAiDraftRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.request_manual_ai_draft(
            context_ref,
            fields=draft.fields,
            intent=draft.intent,
            use_deepfetch=draft.use_deepfetch,
            idempotency_key=_idempotency_key(request),
        )
        unpark_workers()
        return result

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/deepfetch-waiver",
        status_code=201,
    )
    def record_manual_deepfetch_waiver(
        context_ref: str,
        request: Request,
        selection: ManualResearchPathRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.record_manual_deepfetch_waiver(
            context_ref,
            expected_seed_ref=selection.expected_seed_ref,
            expected_seed_hash=selection.expected_seed_hash,
            idempotency_key=_idempotency_key(request),
        )

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/drafting-session/messages"
    )
    def send_manual_drafting_message(
        context_ref: str,
        request: Request,
        turn: ManualDraftingMessageRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.send_manual_drafting_message(
            context_ref,
            expected_basis_hash=turn.expected_basis_hash,
            message=turn.message,
            idempotency_key=_idempotency_key(request),
        )
        unpark_workers()
        return result

    @app.put("/api/v1/manual-question-creations/{context_ref}/proposal")
    async def save_manual_question_proposal(
        context_ref: str,
        request: Request,
        proposal: SaveManualQuestionProposalRequest,
    ) -> dict[str, object]:
        return await _await_bounded_asset_io(
            lambda: runtime.owners.human_collaboration.save_manual_question_proposal(
                context_ref,
                content=proposal.content.model_dump(),
                expected_basis_hash=proposal.expected_basis_hash,
                expected_input_identity_hash=proposal.expected_input_identity_hash,
                expected_proposal_ref=proposal.expected_proposal_ref,
                expected_proposal_hash=proposal.expected_proposal_hash,
                idempotency_key=_idempotency_key(request),
            ),
            slots=asset_io_slots,
            timeout_code="manual_creation_material_io_timeout",
        )

    @app.post(
        "/api/v1/manual-question-creations/{context_ref}/proposal-confirmation",
        status_code=202,
    )
    def confirm_manual_question_proposal(
        context_ref: str,
        request: Request,
        confirmation: ConfirmManualQuestionProposalRequest,
    ) -> dict[str, object]:
        result = runtime.owners.human_collaboration.confirm_manual_question_proposal(
            context_ref,
            proposal_ref=confirmation.proposal_ref,
            proposal_hash=confirmation.proposal_hash,
            content=None if confirmation.content is None else confirmation.content.model_dump(),
            intent=confirmation.intent,
            idempotency_key=_idempotency_key(request),
        )
        unpark_workers()
        return result

    @app.post("/api/v1/manual-question-creations/{context_ref}/cancel")
    def cancel_manual_question_creation(
        context_ref: str,
        request: Request,
        _empty: EmptyCommandRequest,
    ) -> dict[str, object]:
        return runtime.owners.human_collaboration.cancel_manual_question_creation(
            context_ref, _idempotency_key(request)
        )

    @app.get("/api/v1/preferences")
    def get_preferences() -> dict[str, object]:
        from meta_research.codex_runtime import read_codex_fast_mode
        from meta_research.system_prompt import read_output_language

        with preferences_lock:
            return {
                "output_language": read_output_language(runtime.data_root.root),
                "codex_fast_mode": read_codex_fast_mode(runtime.data_root.root),
            }

    @app.get("/api/v1/quests/{quest_ref}/runtime-conditions")
    def get_runtime_conditions(quest_ref: str, refresh: bool = False) -> dict[str, object]:
        from meta_research.runtime_conditions import read_runtime_conditions
        return read_runtime_conditions(
            runtime.data_root.root,
            quest_ref,
            database=runtime._database,
            execution_engine=runtime.execution_engine,
            refresh_models=refresh,
        )

    @app.get("/api/v1/quests/{quest_ref}/research-time")
    def get_research_time(quest_ref: str) -> dict[str, object]:
        return runtime.owners.advancement_engine.query_research_time(quest_ref)

    @app.get("/api/v1/quests/{quest_ref}/goal")
    def query_quest_goal(quest_ref: str) -> dict[str, object]:
        return runtime.owners.research_graph.query_quest_goal_view(quest_ref)

    @app.get("/api/v1/quests/{quest_ref}/goal/history")
    def query_quest_goal_history(
        quest_ref: str, offset: int = 0, limit: int = 50
    ) -> dict[str, object]:
        return runtime.owners.research_graph.query_quest_goal_history(
            quest_ref, offset=offset, limit=limit
        )

    @app.get("/api/v1/quests/{quest_ref}/goal/revisions/{revision_ref}")
    def query_quest_goal_revision(
        quest_ref: str, revision_ref: str
    ) -> dict[str, object]:
        revision = runtime.owners.research_graph.query_quest_goal_revision_detail(
            revision_ref
        )
        if revision is None or revision.get("quest_ref") != quest_ref:
            raise DomainRejected(
                "resource.not_found",
                message="Quest goal revision not found.",
                legacy_code="quest_goal_revision_not_found",
            )
        return revision

    @app.put("/api/v1/quests/{quest_ref}/runtime-conditions")
    def put_runtime_conditions(quest_ref: str, conditions: RuntimeConditionsRequest) -> dict[str, object]:
        from meta_research.runtime_conditions import save_runtime_conditions
        saved = save_runtime_conditions(
            runtime.data_root.root,
            quest_ref,
            database=runtime._database,
            execution_engine=runtime.execution_engine,
            **conditions.model_dump(),
        )
        unpark_workers()
        return saved

    @app.put("/api/v1/preferences")
    def set_preferences(preference: UserPreferencesRequest) -> dict[str, object]:
        import tempfile
        from meta_research.codex_runtime import read_codex_fast_mode
        from meta_research.system_prompt import read_output_language

        updates = preference.model_dump(exclude_none=True)
        if not updates:
            raise OwnerConflict("preference_update_empty")
        with preferences_lock:
            current_language = read_output_language(runtime.data_root.root)
            current_fast_mode = read_codex_fast_mode(runtime.data_root.root)
            payload: dict[str, object] = {
                "output_language": updates.get("output_language", current_language),
                "codex_fast_mode": updates.get("codex_fast_mode", current_fast_mode),
            }
            if payload["output_language"] not in {"zh", "en"}:
                raise OwnerConflict("output_language_invalid")
            if not isinstance(payload["codex_fast_mode"], bool):
                raise OwnerConflict("codex_fast_mode_invalid")
            path = runtime.data_root.root / "user-preferences.json"
            fd, name = tempfile.mkstemp(prefix=".user-preferences-", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(name, path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
            return payload

    @app.get("/api/v1/research-formal")
    def read_research_formal(quest_ref: str, ref: str, offset: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=100)) -> dict[str,object]:
        from meta_research.research_pagination import canonical_reader
        _short = {
            "implementation_asset": "implementation",
            "checkpoint_artifact": "checkpoint",
            "log_asset": "log",
            "analysis_asset": "analysis",
            "data_asset": "data",
            "environment_asset": "environment",
            "literature_asset": "literature",
            "result_content": "result",
        }
        graph=runtime.owners.research_graph
        result=graph.query_formal_result_by_ref(ref,quest_ref=quest_ref,offset=offset,limit=limit)
        if result is None:raise OwnerConflict("formal_result_quest_scope_invalid")
        items=[]
        sources = result.get("items") or [result]
        seen_art: set[tuple[str, str, str | None]] = set()
        for entry_card in sources:
            artifacts=(entry_card.get("artifacts")
                       or (entry_card.get("implementation_artifacts",[])
                           +entry_card.get("run_artifacts",[])
                           +entry_card.get("evaluation_artifacts",[])
                           +entry_card.get("target_commit_artifacts",[])))
            for artifact in artifacts:
                version=artifact.get("version_ref") or artifact.get("asset_version_ref")
                if not version:
                    continue
                role_short = _short.get(str(artifact.get("role", "")), str(artifact.get("role", "Research product")))
                sel_path = artifact.get("selection_path")
                if sel_path is None and isinstance(artifact.get("selection"), dict):
                    sel_path = artifact["selection"].get("path")
                dedup_key = (role_short, str(version), sel_path if isinstance(sel_path, str) else None)
                if dedup_key in seen_art:
                    continue
                seen_art.add(dedup_key)
                rel_path=artifact.get("declared_relative_path",artifact.get("relative_path",sel_path or ""))
                read_args: dict[str,object]={"source_ref":version,"version_ref":version}
                if isinstance(sel_path, str) and sel_path:
                    read_args["selection_path"]=sel_path
                items.append({
                    "ref":artifact.get("role_ref") or f"{role_short}:{version}:{rel_path}",
                    "name":role_short,
                    "summary":rel_path,
                    "selection_path":sel_path,
                    "reader":canonical_reader("research_memory.content.read",read_args),
                    "details":{**artifact,"role":role_short,"selection_path":sel_path},
                })
        return {"result":result,"items":items,"next_offset":result.get("next_offset")}

    @app.get("/api/v1/research-content")
    def read_research_content(request: Request,quest_ref: str,source_ref: str,version_ref: str | None = None,
            offset: int=Query(default=0,ge=0),limit: int | None=Query(default=None,ge=1,le=65536),
            entry_path: str|None=None,selection_path: str|None=None) -> dict[str, object]:
        from meta_research.research_content import (
            _UNSELECTED,
            _sanitize_mcp_content_result,
            read_content,
        )
        selected=((None if selection_path in {None,""} else selection_path)
                  if "selection_path" in request.query_params else _UNSELECTED)
        return _sanitize_mcp_content_result(read_content(runtime.owners.research_graph,runtime.owners.research_memory,
            quest_ref=quest_ref,source_ref=source_ref,version_ref=version_ref,offset=offset,limit=limit,
            entry_path=entry_path,selection_path=selected,human_collaboration=runtime.owners.human_collaboration,
            respect_visibility=False))

    @app.get("/api/v1/research-content/download")
    async def download_research_content(
        quest_ref: str,
        source_ref: str,
        version_ref: str | None = None,
        entry_path: str | None = None,
        selection_path: str | None = None,
    ) -> Response:
        from pathlib import PurePosixPath
        from urllib.parse import quote
        from fastapi.responses import FileResponse
        from sqlalchemy import text
        from meta_research.content_selection import (
            ContentSelection,
            join_logical_relative_path,
            selection_path as normalize_selection_path,
        )
        from meta_research.human_upload_content import materialize_human_upload

        graph = runtime.owners.research_graph
        memory = runtime.owners.research_memory
        hc = runtime.owners.human_collaboration
        if graph.query_quest_by_ref(quest_ref) is None:
            raise HTTPException(status_code=409, detail={"code": "research_library_quest_invalid"})

        with hc._database.read_snapshot() as connection:
            response_row = connection.execute(
                text("SELECT request_ref FROM hc_human_request_responses WHERE response_ref=:ref"),
                {"ref": source_ref},
            ).first()
        if response_row is not None:
            if not entry_path:
                raise HTTPException(status_code=409, detail={"code": "content_entry_invalid"})
            target, upload, content, _digest = materialize_human_upload(
                hc,
                quest_ref=quest_ref,
                source_ref=source_ref,
                version_ref=version_ref,
                entry_path=entry_path,
                respect_visibility=False,
            )
            file_name = PurePosixPath(entry_path).name or "download"
            media_type = str(upload.get("media_type") or "application/octet-stream")
            disposition = "attachment; filename*=UTF-8''" + quote(file_name, safe="")
            if target is not None and target.is_file():
                return FileResponse(
                    str(target),
                    media_type=media_type,
                    headers={"Content-Disposition": disposition},
                )
            return Response(
                content=content,
                media_type=media_type,
                headers={"Content-Disposition": disposition},
            )

        resolved_asset_ref: str | None = None
        selected_record: dict[str, object] | None = None
        if source_ref.startswith("target_commit_"):
            if version_ref is None:
                raise HTTPException(status_code=409, detail={"code": "content_version_unbound"})
            _, catalog = graph.query_plan_evidence_catalog(
                quest_ref=quest_ref, target_commit_refs=(source_ref,), current_only=False
            )
            binding = next((item for item in catalog if item["asset_version_ref"] == version_ref), None)
            if binding is None:
                raise HTTPException(status_code=409, detail={"code": "content_version_unbound"})
            resolved_asset_ref = version_ref
        elif (version_ref is None or source_ref == version_ref) and memory.query_asset_version(source_ref) is not None:
            resolved = version_ref or source_ref
            graph.verify_asset_quest_scope(resolved, quest_ref=quest_ref, allow_terminal_diagnostics=True)
            resolved_asset_ref = resolved
        elif source_ref.startswith("literature_"):
            lit = graph.query_literature(source_ref, quest_ref=quest_ref)
            if lit is None:
                raise HTTPException(status_code=409, detail={"code": "content_source_unbound"})
            if version_ref is None or version_ref not in {b["version_ref"] for b in lit.get("asset_bindings", ())}:
                raise HTTPException(status_code=409, detail={"code": "content_version_unbound"})
            graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
            resolved_asset_ref = version_ref
            selected_record = lit
        else:
            dataset = graph.query_dataset(source_ref, quest_ref=quest_ref)
            if dataset is not None:
                if version_ref is None or version_ref not in {b["version_ref"] for b in dataset["asset_bindings"]}:
                    raise HTTPException(status_code=409, detail={"code": "content_version_unbound"})
                graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
                resolved_asset_ref = version_ref
                selected_record = dataset
            else:
                env = graph.query_environment(source_ref, quest_ref=quest_ref)
                if env is not None:
                    if version_ref is None or version_ref not in {b["version_ref"] for b in env["asset_bindings"]}:
                        raise HTTPException(status_code=409, detail={"code": "content_version_unbound"})
                    graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
                    resolved_asset_ref = version_ref
                    selected_record = env

        if resolved_asset_ref is None:
            raise HTTPException(status_code=409, detail={"code": "content_source_unbound"})
        effective_entry = entry_path
        norm_sel: str | None = None
        if selection_path is not None and selection_path != "":
            norm_sel = normalize_selection_path(selection_path)
            if selected_record is not None:
                allowed = any(
                    item.get("asset_binding", {}).get("version_ref") == resolved_asset_ref
                    and normalize_selection_path(item.get("path")) == norm_sel
                    for item in selected_record.get("selections", ())
                )
                if not allowed:
                    raise HTTPException(status_code=409, detail={"code": "content_selection_unbound"})
        elif selected_record is not None:
            matching = [
                item
                for item in selected_record.get("selections", ())
                if item.get("asset_binding", {}).get("version_ref") == resolved_asset_ref
            ]
            if len(matching) == 1:
                norm_sel = normalize_selection_path(matching[0].get("path"))
            elif len(matching) > 1:
                raise HTTPException(status_code=409, detail={"code": "content_selection_required"})
        if norm_sel is not None:
            asset_binding = memory.query_asset_version(resolved_asset_ref).as_binding()
            memory.describe_selections([ContentSelection(asset_binding, norm_sel)])
            norm_entry = normalize_selection_path(entry_path) if entry_path else None
            joined = join_logical_relative_path(norm_sel, norm_entry)
            effective_entry = joined.as_posix() if joined is not None else None
        return AssetDownloadResponse(
            memory=memory,
            memory_ref=resolved_asset_ref,
            root=runtime.data_root.run / "asset-downloads",
            slots=asset_io_slots,
            entry_path=effective_entry,
        )

    @app.get("/api/v1/research-library/{entry}")
    def query_research_library(entry: str,quest_ref: str,query: str="",offset: int=Query(default=0,ge=0),
            limit: int=Query(default=20,ge=1,le=25),dataset_ref: str|None=None,environment_ref: str|None=None,
            baseline_ref: str|None=None,variant_ref: str|None=None,question_ref: str|None=None,
            section: str|None=None,relation: str|None=None,paper_id: str|None=None,
            entry_kind: str|None=None,view: str|None=None,
            query_revision: str|None=Query(default=None,pattern="^qrev_[0-9a-z]{12}$"),
            request_cursor: str|None=Query(default=None,max_length=512),
            request_ref: str|None=Query(default=None,min_length=1,max_length=256),
            constraint_ref: str|None=Query(default=None,min_length=1,max_length=256),
            version_ref: str|None=Query(default=None,min_length=1,max_length=256),
            guidance_offset: int|None=Query(default=None,ge=0),
            guidance_query_revision: str|None=Query(default=None,pattern="^qrev_[0-9a-z]{12}$")) -> dict[str,object]:
        from sqlalchemy import text as sa_text
        from meta_research.historical_research import (
            _COMMIT_COLUMNS,
            _STAGE_ORDER,
            _stage_summary,
            discover_question_cycles,
            question_creation_basis_descriptor,
        )
        from meta_research.owners.resource_snapshots import read_snapshot_drawer_view
        from meta_research.research_content import (
            discover_literature,
            discover_questions,
            read_literature_paper,
        )
        from meta_research.research_pagination import (
            MAX_LIST_PAGE_LIMIT,
            canonical_reader,
            page_envelope,
            summary_head,
            with_reader_quest,
        )
        graph=runtime.owners.research_graph;memory=runtime.owners.research_memory
        if graph.query_quest_by_ref(quest_ref) is None:raise OwnerConflict("research_library_quest_invalid")
        args={"quest_ref":quest_ref,"query":query,"offset":offset,"limit":limit,"query_revision":query_revision}
        effective_section = section or relation
        def _keep_canonical_reader(reader):
            return with_reader_quest(reader) if isinstance(reader, dict) else reader
        if entry=="questions":
            if view=="relations":
                raise OwnerConflict("research_library_entry_invalid")
            if question_ref:
                question=graph.query_question_history_by_ref(question_ref)
                if question is None or question.quest_ref!=quest_ref:
                    raise OwnerConflict("research_history_source_unbound")
                page=discover_question_cycles(graph,quest_ref=quest_ref,question_ref=question_ref,
                                              offset=offset,limit=limit,query_revision=query_revision)
                items=[]
                with graph._database.read_snapshot() as conn:
                    for cycle in page["items"]:
                        c_ref = str(cycle["cycle_ref"])
                        commits = conn.execute(
                            sa_text("SELECT " + _COMMIT_COLUMNS + " FROM ae_stage_commits WHERE cycle_ref = :cycle"),
                            {"cycle": c_ref},
                        ).all()
                        stages = [_stage_summary(conn, row) for row in commits]
                        pending_reqs = conn.execute(
                            sa_text(
                                "SELECT request_ref, stage, epoch FROM ae_stage_run_requests r "
                                "WHERE cycle_ref = :cycle "
                                "AND NOT EXISTS (SELECT 1 FROM ae_stage_commits c WHERE c.request_ref = r.request_ref)"
                            ),
                            {"cycle": c_ref},
                        ).all()
                        for r in pending_reqs:
                            stages.append({
                                "request_ref": r.request_ref,
                                "stage": r.stage,
                                "epoch": r.epoch,
                                "disposition": "requested",
                                "content_state": "not_committed",
                            })
                        stages.sort(
                            key=lambda s: (
                                int(s.get("epoch") or 0),
                                _STAGE_ORDER.get(str(s.get("stage")), 99),
                                str(s.get("commit_ref") or s.get("request_ref") or ""),
                            )
                        )
                        for stage in stages:
                            entry_item={**stage,"cycle_ref":c_ref,"cycle_status":cycle["status"],
                                        "question_ref":question_ref,"name":f"{c_ref} · {stage['stage']}"}
                            if stage.get("disposition")=="completed" and stage.get("stage")=="reasoning" and stage.get("scientific_outcome_ref"):
                                outcome_ref=stage["scientific_outcome_ref"]
                                source=graph.read_question_scientific_outcome(
                                    quest_ref=quest_ref,question_ref=question_ref,outcome_ref=outcome_ref)
                                summary=source.get("essence") or source.get("big_picture")
                                entry_item["ref"]=outcome_ref
                                entry_item["source_ref"]=outcome_ref
                                entry_item["summary"]=str(summary or "")
                                entry_item["reader"]=canonical_reader("research_memory.content.read",{"source_ref":outcome_ref})
                            else:
                                reader=stage.get("reader")
                                entry_item["ref"]=(stage.get("commit_ref") or stage.get("request_ref")
                                                   or f"{c_ref}:{stage['stage']}:{stage['epoch']}")
                                if isinstance(reader,dict):
                                    norm_reader = with_reader_quest(reader)
                                    entry_item["reader"] = norm_reader
                                    if norm_reader["arguments"].get("source_ref"):
                                        entry_item["source_ref"] = norm_reader["arguments"]["source_ref"]
                                entry_item["summary"]=f"{stage['stage']} · {stage.get('disposition','')}"
                            items.append(entry_item)
                cb=question_creation_basis_descriptor(graph,memory,quest_ref=quest_ref,question_ref=question_ref)
                result={**page,"cycles":page["items"],"items":items}
                if cb is not None:
                    result["creation_basis"]=cb
                    result["creation_basis_reader"]=canonical_reader("research_memory.content.read",{"source_ref":cb["basis_ref"]})
                return result
            page=discover_questions(graph,memory,**args)
            for item in page["items"]:
                if not item.get("question_ref") and item.get("ref"):
                    item["question_ref"]=item["ref"]
                if not item.get("name") and item.get("label"):
                    item["name"]=item["label"]
                if isinstance(item.get("reader"), dict):
                    item["reader"]=_keep_canonical_reader(item["reader"])
                if isinstance(item.get("history_reader"), dict):
                    item["history_reader"]=_keep_canonical_reader(item["history_reader"])
                cb=item.get("creation_basis")
                if isinstance(cb,dict) and cb.get("basis_ref"):
                    item["creation_basis_reader"]=canonical_reader("research_memory.content.read",{"source_ref":cb["basis_ref"]})
            return page
        if entry=="literature":
            if paper_id:
                drawer_section = effective_section or "selections"
                detail = read_literature_paper(
                    graph,
                    memory,
                    quest_ref=quest_ref,
                    paper_id=paper_id,
                    section=drawer_section,
                    offset=offset,
                    limit=limit,
                    query_revision=query_revision,
                )
                res_obj = detail.get("result") if isinstance(detail, dict) else None
                if not isinstance(res_obj, dict):
                    return page_envelope(items=[], total=0, offset=offset, limit=limit, next_offset=None)
                drawer_items = []
                for idx, entry_row in enumerate(res_obj.get("items") or []):
                    if not isinstance(entry_row, dict):
                        continue
                    norm_row = dict(entry_row)
                    if isinstance(norm_row.get("reader"), dict):
                        norm_row["reader"] = _keep_canonical_reader(norm_row["reader"])
                    if drawer_section == "selections":
                        sel = norm_row.get("selection") if isinstance(norm_row.get("selection"), dict) else {}
                        label = str(sel.get("path") or norm_row.get("selection_ref") or f"Selection {offset + idx + 1}")
                        norm_row.setdefault("ref", norm_row.get("selection_ref") or f"{paper_id}:sel:{offset + idx}")
                        norm_row.setdefault("name", label)
                    elif drawer_section == "notes":
                        sel = norm_row.get("selection") if isinstance(norm_row.get("selection"), dict) else {}
                        label = str(sel.get("path") or norm_row.get("selection_ref") or f"Note {offset + idx + 1}")
                        norm_row.setdefault("ref", norm_row.get("selection_ref") or f"{paper_id}:note:{offset + idx}")
                        norm_row.setdefault("name", label)
                    else:
                        norm_row.setdefault("ref", norm_row.get("reference_ref") or norm_row.get("question_ref") or f"{paper_id}:j:{offset + idx}")
                        norm_row.setdefault("name", str(norm_row.get("source_kind") or "Judgment"))
                        norm_row.setdefault("summary", str(norm_row.get("summary") or norm_row.get("purpose") or norm_row.get("fulltext_status") or ""))
                    drawer_items.append(norm_row)
                return page_envelope(
                    items=drawer_items,
                    total=int(res_obj.get("total", len(drawer_items))),
                    offset=int(res_obj.get("offset", offset)),
                    limit=int(res_obj.get("limit", limit)),
                    next_offset=res_obj.get("next_offset"),
                    query_revision=res_obj.get("query_revision"),
                    paper_id=res_obj.get("paper_id"),
                    title=res_obj.get("title"),
                    section=drawer_section,
                    counts=res_obj.get("counts"),
                )
            page=discover_literature(graph,memory,entry_kind=entry_kind or "papers",**args)
            for item in page["items"]:
                if not item.get("name"):
                    item["name"]=item.get("title") or item.get("label") or item.get("paper_id") or item.get("ref") or ""
                if isinstance(item.get("reader"), dict):
                    item["reader"]=_keep_canonical_reader(item["reader"])
                if isinstance(item.get("readers"), list):
                    item["readers"]=[_keep_canonical_reader(r) for r in item["readers"] if isinstance(r, dict)]
                if isinstance(item.get("deepfetch_reader"), dict):
                    item["deepfetch_reader"]=_keep_canonical_reader(item["deepfetch_reader"])
            return page
        if entry=="baselines":
            def _canonical_baseline_record(record: dict[str,object]) -> dict[str,object]:
                raw_reader=record.get("reader")
                if isinstance(raw_reader,dict):
                    return {**record,"reader":with_reader_quest(raw_reader)}
                return record
            if baseline_ref:
                result=graph.query_baseline(baseline_ref,quest_ref=quest_ref)
                if result is None:return page_envelope(items=[],total=0,offset=offset,limit=limit,next_offset=None)
                if effective_section is not None:
                    page=graph.query_baseline_relations(baseline_ref,section=effective_section,variant_ref=variant_ref,
                        quest_ref=quest_ref,query=query,offset=offset,limit=limit,query_revision=query_revision)
                    if page is None:
                        return page_envelope(items=[],total=0,offset=offset,limit=limit,next_offset=None)
                    normalized=[]
                    for item in page["items"]:
                        row=_canonical_baseline_record(item)
                        ref=(row.get("ref") or row.get("metric_result_ref") or row.get("evaluation_attempt_ref")
                             or row.get("role_ref") or row.get("variant_run_ref") or row.get("evaluation_ref")
                             or row.get("variant_ref"))
                        normalized.append({**row,"ref":ref,"name":row.get("name") or row.get("label") or row.get("display_name") or row.get("role") or ref})
                    page["items"]=normalized
                    return page
                if variant_ref is None:
                    page=graph.query_baseline_relations(baseline_ref,section="variants",
                        quest_ref=quest_ref,query=query,offset=offset,limit=limit,query_revision=query_revision)
                    if page is None:
                        return page_envelope(items=[],total=0,offset=offset,limit=limit,next_offset=None)
                    page["items"]=[{**_canonical_baseline_record(item),"ref":item["variant_ref"]} for item in page["items"]]
                    return page
                variant_page=graph.query_baseline_relations(baseline_ref,section="variants",variant_ref=variant_ref,
                    quest_ref=quest_ref,offset=0,limit=1)
                if variant_page is None or not variant_page["items"]:
                    return page_envelope(items=[],total=0,offset=offset,limit=limit,next_offset=None)
                runs_page=graph.query_baseline_relations(baseline_ref,section="runs",variant_ref=variant_ref,
                    quest_ref=quest_ref,offset=0,limit=limit)
                evals_page=graph.query_baseline_relations(baseline_ref,section="evaluations",variant_ref=variant_ref,
                    quest_ref=quest_ref,offset=0,limit=limit)
                variant_item={
                    **_canonical_baseline_record(variant_page["items"][0]),
                    "ref":variant_ref,
                    "runs":[_canonical_baseline_record(r) for r in runs_page["items"]],
                    "runs_next_offset":runs_page["next_offset"],
                    "evaluations":[_canonical_baseline_record(e) for e in evals_page["items"]],
                    "evaluations_next_offset":evals_page["next_offset"],
                }
                return page_envelope(
                    items=[variant_item],
                    total=1,
                    offset=0,
                    limit=1,
                    next_offset=None,
                    query_revision=variant_page.get("query_revision"),
                )
            def _canonical_baseline_list_item(record: dict[str,object]) -> dict[str,object]:
                item={**_canonical_baseline_record(record),"name":record.get("method_key") or record.get("label") or record["baseline_ref"],"ref":record["baseline_ref"]}
                if isinstance(item.get("matched_hits"),list):
                    item["matched_hits"]=[_canonical_baseline_record(hit) if isinstance(hit,dict) else hit for hit in item["matched_hits"]]
                return item
            page=graph.query_baselines(**args)
            page["items"]=[_canonical_baseline_list_item(x) for x in page["items"]]
            return page
        if entry=="datasets":
            if dataset_ref:
                drawer_section = effective_section or "selections"
                drawer = read_snapshot_drawer_view(
                    graph,
                    kind="dataset",
                    ref=dataset_ref,
                    quest_ref=quest_ref,
                    section=drawer_section,
                    offset=offset,
                    limit=limit,
                    query_revision=query_revision,
                )
                if drawer is None:
                    return page_envelope(items=[], total=0, offset=offset, limit=limit, next_offset=None)
                drawer_items = []
                for idx, item in enumerate(drawer.get("items") or []):
                    if not isinstance(item, dict):
                        continue
                    row = dict(item)
                    if isinstance(row.get("reader"), dict):
                        row["reader"] = _keep_canonical_reader(row["reader"])
                    if drawer_section == "selections":
                        sel = row.get("selection") if isinstance(row.get("selection"), dict) else {}
                        row.setdefault("ref", row.get("selection_ref") or f"{dataset_ref}:sel:{offset + idx}")
                        row.setdefault("name", str(sel.get("path") or row.get("selection_ref") or "Entire asset"))
                    elif drawer_section == "references":
                        row["summary"] = str(row.get("purpose") or row.get("summary") or "")
                        row["ref"] = row.get("dataset_reference_ref") or f"{dataset_ref}:ref:{offset + idx}"
                        row.setdefault("name", str(row.get("question_ref") or row["ref"]))
                    else:
                        row.setdefault("ref", row.get("dataset_ref") or row.get("ref") or f"{dataset_ref}:drv:{offset + idx}")
                        row.setdefault("dataset_ref", row["ref"])
                        row.setdefault("name", str(row.get("name") or row.get("label") or row["ref"]))
                    drawer_items.append(row)
                return page_envelope(
                    items=drawer_items,
                    total=int(drawer.get("total", len(drawer_items))),
                    offset=int(drawer.get("offset", offset)),
                    limit=int(drawer.get("limit", limit)),
                    next_offset=drawer.get("next_offset"),
                    query_revision=drawer.get("query_revision"),
                    section=drawer_section,
                    counts=drawer.get("counts"),
                    source_count=drawer.get("source_count"),
                    sources=drawer.get("sources"),
                )
            page=graph.query_datasets(**args)
            for item in page["items"]:
                item["summary"]=item.get("summary") or item.get("meaning") or ""
                item["name"]=item.get("name") or item.get("label") or item.get("dataset_ref") or ""
                item["ref"]=item.get("dataset_ref") or item.get("ref")
                if isinstance(item.get("reader"), dict):
                    item["reader"]=_keep_canonical_reader(item["reader"])
            return page
        if entry=="environments":
            if environment_ref:
                drawer_section = effective_section or "selections"
                drawer = read_snapshot_drawer_view(
                    graph,
                    kind="environment",
                    ref=environment_ref,
                    quest_ref=quest_ref,
                    section=drawer_section,
                    offset=offset,
                    limit=limit,
                    query_revision=query_revision,
                )
                if drawer is None:
                    return page_envelope(items=[], total=0, offset=offset, limit=limit, next_offset=None)
                drawer_items = []
                for idx, item in enumerate(drawer.get("items") or []):
                    if not isinstance(item, dict):
                        continue
                    row = dict(item)
                    if isinstance(row.get("reader"), dict):
                        row["reader"] = _keep_canonical_reader(row["reader"])
                    if drawer_section == "selections":
                        sel = row.get("selection") if isinstance(row.get("selection"), dict) else {}
                        row.setdefault("ref", row.get("selection_ref") or f"{environment_ref}:sel:{offset + idx}")
                        row.setdefault("name", str(sel.get("path") or row.get("selection_ref") or "Entire asset"))
                    elif drawer_section == "references":
                        row["summary"] = str(row.get("purpose") or row.get("summary") or "")
                        row["ref"] = row.get("environment_reference_ref") or f"{environment_ref}:ref:{offset + idx}"
                        row.setdefault("name", str(row.get("question_ref") or row["ref"]))
                    else:
                        row.setdefault("ref", row.get("environment_ref") or row.get("ref") or f"{environment_ref}:drv:{offset + idx}")
                        row.setdefault("environment_ref", row["ref"])
                        row.setdefault("name", str(row.get("name") or row.get("label") or row["ref"]))
                    drawer_items.append(row)
                return page_envelope(
                    items=drawer_items,
                    total=int(drawer.get("total", len(drawer_items))),
                    offset=int(drawer.get("offset", offset)),
                    limit=int(drawer.get("limit", limit)),
                    next_offset=drawer.get("next_offset"),
                    query_revision=drawer.get("query_revision"),
                    section=drawer_section,
                    counts=drawer.get("counts"),
                    source_count=drawer.get("source_count"),
                    sources=drawer.get("sources"),
                )
            page=graph.query_environments(**args)
            for item in page["items"]:
                item["summary"]=item.get("summary") or item.get("meaning") or ""
                item["name"]=item.get("name") or item.get("label") or item.get("environment_ref") or ""
                item["ref"]=item.get("environment_ref") or item.get("ref")
                if isinstance(item.get("reader"), dict):
                    item["reader"]=_keep_canonical_reader(item["reader"])
            return page
        if entry=="human":
            hc=runtime.owners.human_collaboration
            if sum(selector is not None for selector in (request_ref,request_cursor,constraint_ref,guidance_offset)) > 1:
                raise OwnerConflict("research_help_selection_invalid")
            if constraint_ref is not None:
                treatments=hc.query_research_guidance_treatments(constraint_ref,quest_ref=quest_ref,
                    version_ref=version_ref,offset=offset,limit=limit,query_revision=query_revision)
                treatments["items"]=[{**item,"ref":item["treatment_ref"],
                    "name":item["root_kind"],"reader":_keep_canonical_reader(item["content_reader"])}
                    for item in treatments["items"]]
                return treatments
            if guidance_offset is not None:
                guidance=hc.query_research_guidance(quest_ref=quest_ref,query=query,
                    offset=guidance_offset,limit=limit,query_revision=guidance_query_revision)
                return {**guidance,"items":[{**item,"ref":item["constraint_ref"],
                    "reader":_keep_canonical_reader(item["content_reader"])} for item in guidance["items"]],
                    "next_offset":None,"guidance_next_offset":guidance["next_offset"],
                    "guidance_query_revision":guidance["query_revision"]}
            if request_ref is not None:
                if request_cursor is not None:
                    raise OwnerConflict("research_help_cursor_invalid")
                responses=hc.query_research_response_page(quest_ref=quest_ref,request_ref=request_ref,
                    query=query,offset=offset,limit=limit,query_revision=query_revision)
                responses["items"]=[{"ref":response["response_ref"],"request_ref":request_ref,
                    "name":response.get("note","")[:80] or "Human response",
                    "summary":response.get("note","")[:1200],"decision":response.get("decision"),
                    "reader":canonical_reader("research_memory.content.read",{"source_ref":response["response_ref"]})}
                    for response in responses["items"]]
                return responses

            def _format_req_item(req_item):
                latest = req_item["responses"][-1] if req_item["responses"] else None
                req_reader = canonical_reader(
                    "research_memory.content.read",
                    {"source_ref": req_item["request_ref"]},
                )
                return {
                    **summary_head(
                        ref=req_item["request_ref"],
                        label=req_item.get("obligation", "Human request"),
                        kind="HumanRequest",
                        summary=(latest.get("note", "") if latest is not None else req_item.get("business_purpose", "")),
                        reader=req_reader,
                    ),
                    "ref": req_item["request_ref"],
                    "request_ref": req_item["request_ref"],
                    "name": req_item.get("obligation", "Human request"),
                    "status": req_item["status"],
                    "response_count": req_item["response_count"],
                    "summary": (latest.get("note", "") if latest is not None else req_item.get("business_purpose", ""))[:1200],
                    "reader": req_reader,
                }

            combined_items = []
            guidance_meta = {"guidance_next_offset": None, "guidance_query_revision": None, "total": 0}
            req_meta: dict[str, object] = {"request_next_cursor": None, "total": 0}
            qrev_val = None
            if request_cursor is not None:
                requests = hc.query_research_help_page(quest_ref=quest_ref, cursor=request_cursor, limit=limit, query=query)
                req_meta = {
                    "request_next_cursor": requests.get("next_cursor"),
                    "total": int(requests.get("total", len(requests["items"]))),
                }
                qrev_val = requests.get("query_revision")
                combined_items = [_format_req_item(req_item) for req_item in requests["items"]]
                combined_total = int(req_meta["total"])
                next_off = None
            else:
                # Combined numeric pagination over [guidance (0..g_total), requests (g_total..g_total+r_total)].
                g_first = hc.query_research_guidance(
                    quest_ref=quest_ref,
                    query=query,
                    offset=0,
                    limit=limit if offset == 0 else MAX_LIST_PAGE_LIMIT,
                )
                g_total = int(g_first.get("total", len(g_first["items"])))
                if offset == 0:
                    guidance_meta = {
                        "guidance_next_offset": g_first["next_offset"],
                        "guidance_query_revision": g_first.get("query_revision"),
                        "total": g_total,
                    }
                    qrev_val = g_first.get("query_revision")
                if offset < g_total:
                    g_end = min(g_total, offset + limit)
                    g_slice = list(g_first["items"])
                    g_cur_off = len(g_slice)
                    while g_cur_off < g_end and g_slice:
                        nxt = hc.query_research_guidance(
                            quest_ref=quest_ref, query=query, offset=g_cur_off, limit=MAX_LIST_PAGE_LIMIT
                        )
                        if not nxt["items"]:
                            break
                        g_slice.extend(nxt["items"])
                        g_cur_off += len(nxt["items"])
                    for item in g_slice[offset:g_end]:
                        c_reader = _keep_canonical_reader(item["content_reader"])
                        combined_items.append({**item, "ref": item["constraint_ref"], "reader": c_reader})

                remaining_slots = limit - len(combined_items)
                req_start = max(0, offset - g_total)
                req_limit = min(MAX_LIST_PAGE_LIMIT, max(1, remaining_slots)) if remaining_slots > 0 else 1
                r_first = hc.query_research_help_page(
                    quest_ref=quest_ref, offset=0, limit=req_limit, query=query
                )
                r_total = int(r_first.get("total", len(r_first["items"])))
                if offset == 0:
                    req_meta["request_next_cursor"] = r_first.get("next_cursor")
                if r_first.get("query_revision") and offset == 0:
                    qrev_val = r_first.get("query_revision")
                if remaining_slots > 0 and req_start < r_total:
                    r_end = min(r_total, req_start + remaining_slots)
                    r_slice = list(r_first["items"])
                    r_cur_off = len(r_slice)
                    while r_cur_off < r_end:
                        nxt = hc.query_research_help_page(
                            quest_ref=quest_ref, offset=r_cur_off, limit=MAX_LIST_PAGE_LIMIT, query=query
                        )
                        if not nxt["items"]:
                            break
                        r_slice.extend(nxt["items"])
                        r_cur_off += len(nxt["items"])
                    for req_item in r_slice[req_start:r_end]:
                        combined_items.append(_format_req_item(req_item))

                combined_total = g_total + r_total
                next_off = (
                    offset + len(combined_items)
                    if combined_items and offset + len(combined_items) < combined_total
                    else None
                )
            return page_envelope(
                items=combined_items,
                total=combined_total,
                offset=offset,
                limit=limit,
                next_offset=next_off,
                query_revision=qrev_val,
                work_materials=(hc.query_quest_work_materials(quest_ref) if offset == 0 and request_cursor is None else []),
                guidance_next_offset=guidance_meta["guidance_next_offset"],
                guidance_query_revision=guidance_meta["guidance_query_revision"],
                request_next_cursor=req_meta["request_next_cursor"],
            )
        raise OwnerConflict("research_library_entry_invalid")

    @app.get("/api/v1/literature-snapshots/{snapshot_ref}")
    def query_literature_snapshot(snapshot_ref: str) -> dict[str, object]:
        return runtime.owners.research_memory.read_literature_snapshot(snapshot_ref)

    @app.get("/api/v1/research-assets")
    def query_research_assets(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
    ) -> dict[str, object]:
        return runtime.projection.query_snapshot(
            asset_offset=offset,
            asset_limit=limit,
            include_history=False,
            include_stages=False,
        )["research_assets"]

    @app.post("/api/v1/research-assets/intakes")
    async def submit_research_asset(
        request: Request,
        intake: AssetIntakeWebRequest,
    ) -> JSONResponse:
        owner_request = intake.as_owner_request()
        idempotency_key = _idempotency_key(request)
        try:
            result = await _await_bounded_asset_io(
                lambda: runtime.owners.research_memory.submit_asset_intake(
                    owner_request,
                    idempotency_key=idempotency_key,
                ),
                slots=asset_io_slots,
                timeout_code="asset_intake_io_timeout",
            )
        except HTTPException as error:
            if error.detail != {"code": "asset_intake_io_timeout"}:
                raise
            recover_intake = (
                runtime.owners.research_memory.query_asset_intake_by_idempotency_key
            )
            result = await _await_bounded_asset_io(
                lambda: recover_intake(idempotency_key, owner_request),
                slots=asset_intake_recovery_slots,
                timeout_code="asset_intake_recovery_io_timeout",
            )
            if result is None:
                raise error
        return JSONResponse(
            status_code=(202 if result.status in {"queued", "processing"} else 201),
            content=result.as_public_dict(),
        )

    @app.get("/api/v1/research-assets/intakes/{job_ref}")
    def query_research_asset_intake(job_ref: str) -> dict[str, object]:
        return runtime.owners.research_memory.query_asset_intake(
            job_ref
        ).as_public_dict()

    @app.get("/api/v1/research-assets/roles")
    def query_research_asset_roles(
        quest_ref: str | None = None,
        role: Literal["evidence", "quest_source_material"] | None = None,
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=50, ge=1, le=ASSET_ROLE_QUERY_MAX_PAGE_SIZE),
    ) -> dict[str, object]:
        before_timestamp, before_ref = _decode_history_cursor(cursor)
        for _attempt in range(3):
            revision_before = (
                runtime.owners.research_graph.query_asset_reference_revision()
            )
            rows = runtime.owners.research_graph.query_asset_roles(
                quest_ref=quest_ref,
                role=role,
                limit=limit + 1,
                newest_first=True,
                before_timestamp=before_timestamp,
                before_ref=before_ref,
            )
            revision_after = (
                runtime.owners.research_graph.query_asset_reference_revision()
            )
            if revision_before == revision_after:
                page = _history_page(
                    rows,
                    limit=limit,
                    timestamp_field="accepted_at",
                    ref_field="role_ref",
                )
                return {**page, "reference_revision": revision_after}
        raise SnapshotConsistencyUnavailable

    @app.get("/api/v1/research-assets/{memory_ref}")
    def query_research_asset(memory_ref: str) -> dict[str, object]:
        for _attempt in range(3):
            feed_before = runtime.feed.query_readiness().current_revision
            research_memory_revision = (
                runtime.owners.research_memory.query_projection_snapshot().revision
            )
            item = runtime.owners.research_memory.query_asset_projection_inventory_item(
                memory_ref
            )
            if item is None:
                raise OwnerConflict("asset_not_found")
            custodies = runtime.owners.research_memory.query_asset_custodies(memory_ref)
            roles = runtime.owners.research_graph.query_asset_roles(
                version_refs=(memory_ref,),
                limit=ASSET_PROJECTION_HISTORY_PER_VERSION,
                newest_first=True,
            )
            holds = runtime.owners.research_memory.query_asset_holds(
                memory_refs=(memory_ref,),
                limit_per_version=ASSET_PROJECTION_HISTORY_PER_VERSION,
            )
            assessments = (
                runtime.owners.research_memory.query_release_eligibility_assessments(
                    memory_ref,
                    limit=ASSET_PROJECTION_HISTORY_PER_VERSION,
                    newest_first=True,
                )
            )
            reference_revision = (
                runtime.owners.research_graph.query_asset_reference_revision()
            )
            feed_after = runtime.feed.query_readiness().current_revision
            if feed_before == feed_after:
                return {
                    **item.as_public_dict(),
                    "custodies": [row.as_public_dict() for row in custodies],
                    "roles": [row.as_public_dict() for row in roles],
                    "holds": [row.as_public_dict() for row in holds],
                    "release_assessments": [
                        row.as_public_dict() for row in assessments
                    ],
                    "revision": feed_after,
                    "inventory_revision": research_memory_revision,
                    "reference_revision": reference_revision,
                    "lifecycle": runtime.owners.research_memory.query_asset_lifecycle(item.asset_ref),
                }
        raise SnapshotConsistencyUnavailable

    @app.get("/api/v1/research-assets/assets/{asset_ref}/lifecycle")
    def query_research_asset_lifecycle(asset_ref: str) -> dict[str, object]:
        return runtime.owners.research_memory.query_asset_lifecycle(asset_ref)

    @app.get("/api/v1/research-assets/assets/{asset_ref}/current")
    def query_current_research_asset(asset_ref: str) -> dict[str, object]:
        with runtime._database.read_snapshot():
            lifecycle = runtime.owners.research_memory.query_asset_lifecycle(asset_ref)
            asset = runtime.owners.research_memory.query_current_asset(asset_ref)
            return {"lifecycle": lifecycle, "asset": None if asset is None else asset.as_public_dict()}

    @app.post("/api/v1/research-assets/{memory_ref}/retirement", status_code=201)
    def retire_research_asset(memory_ref: str, request: Request,
                              retirement: AssetRetirementWebRequest) -> dict[str, object]:
        return runtime.owners.research_memory.retire_asset_version(memory_ref,
            **retirement.model_dump(), idempotency_key=_idempotency_key(request))

    @app.get("/api/v1/research-assets/{memory_ref}/roles")
    def query_research_asset_role_history(
        memory_ref: str,
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=50, ge=1, le=ASSET_HISTORY_QUERY_MAX_PAGE_SIZE),
    ) -> dict[str, object]:
        before_timestamp, before_ref = _decode_history_cursor(cursor)
        rows = runtime.owners.research_graph.query_asset_roles(
            version_refs=(memory_ref,),
            limit=limit + 1,
            newest_first=True,
            before_timestamp=before_timestamp,
            before_ref=before_ref,
        )
        return _history_page(
            rows,
            limit=limit,
            timestamp_field="accepted_at",
            ref_field="role_ref",
        )

    @app.get("/api/v1/research-assets/{memory_ref}/holds")
    def query_research_asset_hold_history(
        memory_ref: str,
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=50, ge=1, le=ASSET_HISTORY_QUERY_MAX_PAGE_SIZE),
    ) -> dict[str, object]:
        before_timestamp, before_ref = _decode_history_cursor(cursor)
        rows = runtime.owners.research_memory.query_asset_holds(
            memory_ref,
            limit=limit + 1,
            newest_first=True,
            before_timestamp=before_timestamp,
            before_ref=before_ref,
        )
        return _history_page(
            rows,
            limit=limit,
            timestamp_field="placed_at",
            ref_field="hold_ref",
        )

    @app.get("/api/v1/research-assets/{memory_ref}/release-assessments")
    def query_research_asset_release_history(
        memory_ref: str,
        cursor: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=50, ge=1, le=ASSET_HISTORY_QUERY_MAX_PAGE_SIZE),
    ) -> dict[str, object]:
        before_timestamp, before_ref = _decode_history_cursor(cursor)
        rows = runtime.owners.research_memory.query_release_eligibility_assessments(
            memory_ref,
            limit=limit + 1,
            newest_first=True,
            before_timestamp=before_timestamp,
            before_ref=before_ref,
        )
        return _history_page(
            rows,
            limit=limit,
            timestamp_field="assessed_at",
            ref_field="assessment_ref",
        )

    @app.get("/api/v1/research-assets/{memory_ref}/content")
    async def materialize_research_asset(memory_ref: str, path: str | None = Query(default=None)) -> Response:
        return AssetDownloadResponse(
            memory=runtime.owners.research_memory, memory_ref=memory_ref,
            root=runtime.data_root.run / "asset-downloads", slots=asset_io_slots,
            entry_path=path,
        )

    @app.post("/api/v1/research-assets/{memory_ref}/custody/managed")
    async def handoff_research_asset_custody(
        memory_ref: str,
        request: Request,
        _command: EmptyCommandRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        accepted = await asset_handoff_singleflight.run(
            (memory_ref, idempotency_key),
            lambda: runtime.owners.research_memory.handoff_asset_to_managed(
                memory_ref,
                idempotency_key=idempotency_key,
            ),
            slots=asset_io_slots,
            timeout_code="asset_custody_io_timeout",
        )
        return accepted.as_public_dict()

    @app.post("/api/v1/research-assets/{memory_ref}/roles", status_code=201)
    async def accept_research_asset_role(
        memory_ref: str,
        request: Request,
        role: AssetRoleRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)

        def command():
            accepted = runtime.owners.research_memory.query_asset_version(memory_ref)
            if accepted is None:
                raise OwnerConflict("asset_not_found")
            return runtime.owners.research_graph.accept_asset_role(
                binding=accepted.as_binding(),
                role=role.role,
                quest_ref=role.quest_ref,
                idempotency_key=idempotency_key,
            )

        accepted_role = await _await_bounded_asset_io(
            command,
            slots=asset_io_slots,
            timeout_code="asset_role_io_timeout",
        )
        return accepted_role.as_public_dict()

    @app.post("/api/v1/research-assets/{memory_ref}/holds", status_code=201)
    def place_research_asset_hold(
        memory_ref: str,
        request: Request,
        hold: AssetHoldRequest,
    ) -> dict[str, object]:
        return runtime.owners.research_memory.place_asset_hold(
            memory_ref,
            reason=hold.reason,
            idempotency_key=_idempotency_key(request),
        ).as_public_dict()

    @app.post("/api/v1/research-assets/holds/{hold_ref}/release")
    def release_research_asset_hold(
        hold_ref: str,
        request: Request,
        _command: EmptyCommandRequest,
    ) -> dict[str, object]:
        return runtime.owners.research_memory.release_asset_hold(
            hold_ref,
            idempotency_key=_idempotency_key(request),
        ).as_public_dict()

    @app.post(
        "/api/v1/research-assets/{memory_ref}/release-eligibility",
        status_code=201,
    )
    async def assess_research_asset_release(
        memory_ref: str,
        request: Request,
        assessment: ReleaseEligibilityRequest,
    ) -> dict[str, object]:
        idempotency_key = _idempotency_key(request)
        result = await _await_bounded_asset_io(
            lambda: runtime.owners.research_memory.assess_release_eligibility(
                memory_ref,
                expected_reference_revision=(assessment.expected_reference_revision),
                idempotency_key=idempotency_key,
            ),
            slots=asset_io_slots,
            timeout_code="asset_release_io_timeout",
        )
        return result.as_public_dict()

    @app.get("/api/v1/questions/{question_ref}/history")
    def query_question_history(
        question_ref: str,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
    ) -> dict[str, object]:
        return runtime.projection.query_question_history(
            question_ref, offset=offset, limit=limit
        )

    @app.get("/api/v1/questions/{question_ref}/evidence")
    def query_question_evidence(question_ref: str) -> dict[str, object]:
        return runtime.projection.query_question_evidence(question_ref)

    @app.get("/api/v1/health")
    async def query_health() -> dict[str, object]:
        # Pure in-memory checks also stay responsive if the sync thread pool is busy.
        return worker_health_status()

    @app.get("/api/v1/status")
    def query_runtime_status() -> dict[str, object]:
        nonlocal latest_status_revision
        result = status_reader.query()
        latest_status_revision = result["revision"]
        from .runtime_status import project_worker_health

        project_worker_health(result, worker_health_status())
        return result

    @app.post("/api/v1/authoritative-blocks/actions")
    def perform_authoritative_block_action(
        request: Request,
        command: AuthoritativeBlockActionRequest,
    ) -> dict[str, object]:
        idempotency_key = request.headers.get("Idempotency-Key") or ""
        expected_gen = (
            command.expected_generation
            if command.expected_generation is not None
            else (command.generation if command.generation is not None else 0)
        )
        result = runtime.owners.agent_runtime.apply_authoritative_block_action(
            idempotency_key=idempotency_key,
            action=command.action,
            expected_generation=expected_gen,
            block_id=command.block_id,
            scope_kind=command.scope_kind,
            scope_ref=command.scope_ref,
            run_ref=command.run_ref,
            target_ref=command.target_ref,
            resource_key=command.resource_key,
            operator_note=command.operator_note,
        )
        resolved_scope = result.get("scope_kind")
        if resolved_scope == "target":
            resolved_target = result.get("target_ref")
            if isinstance(resolved_target, str) and resolved_target:
                target_clear_due.add(resolved_target)
            unpark_workers(names=("target_run_worker",), clear_parked=False, clear_backoff=False)
        elif resolved_scope == "stage":
            unpark_workers(
                names=(
                    "first_question_deepfetch_worker",
                    "idea_stage_worker",
                    "plan_stage_worker",
                    "bundle_stage_worker",
                    "reasoning_stage_worker",
                ),
                clear_parked=False,
                clear_backoff=True,
            )
        elif resolved_scope == "resource":
            unpark_workers(
                names=(
                    "target_run_worker",
                    "first_question_deepfetch_worker",
                    "idea_stage_worker",
                    "plan_stage_worker",
                    "bundle_stage_worker",
                    "reasoning_stage_worker",
                ),
                clear_parked=True,
                clear_backoff=False,
            )
        return result

    @app.get("/api/v1/snapshot")
    async def query_snapshot(
        request: Request, include_assets: bool = True, include_history: bool = True,
    ) -> dict[str, object]:
        include_assets = include_assets and request.headers.get("X-Meta-Research-Snapshot-Assets") != "defer"
        include_history = include_history and request.headers.get("X-Meta-Research-Snapshot-History") != "defer"
        try:
            return await snapshot_queries.query(
                include_assets=include_assets, include_history=include_history,
            )
        except TimeoutError as error:
            raise HTTPException(status_code=503, detail={"code": "snapshot_query_timeout"}, headers={"Retry-After": "5"}) from error

    @app.get("/api/v1/research-timeline/quests")
    def query_timeline_quests(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=100),
    ) -> dict[str, object]:
        from meta_research.timeline_history import discover_timeline_quests
        return discover_timeline_quests(runtime.owners.research_graph, offset=offset, limit=limit)

    def _read_research_overview(quest_ref: str) -> dict[str, object]:
        owners = runtime.owners
        reader = ResearchOverviewReader(
            owners.research_graph,
            owners.advancement_engine,
            owners.research_memory,
            owners.agent_runtime,
        )
        try:
            with runtime._database.read_snapshot(), measure_query("research_overview"):
                return reader._query_once(quest_ref)
        except OwnerConflict as error:
            raise HTTPException(
                status_code=(
                    404 if error.code == "research_overview_quest_not_found" else 503
                ),
                detail={"code": error.code},
            ) from error

    @app.get("/api/v1/research-overview")
    def query_research_overview(
        quest_ref: str = Query(min_length=1, max_length=128),
    ) -> dict[str, object]:
        return _read_research_overview(quest_ref)

    @app.get("/api/v1/quests/{quest_ref}/overview")
    def query_quest_overview(quest_ref: str) -> dict[str, object]:
        if not quest_ref or len(quest_ref) > 128:
            raise HTTPException(status_code=404, detail={"code": "research_overview_quest_not_found"})
        return _read_research_overview(quest_ref)

    @app.get("/api/v1/quests/{quest_ref}/timeline-summaries")
    def query_timeline_summaries(quest_ref: str) -> dict[str, object]:
        if len(quest_ref) > 128 or runtime.owners.research_graph.query_quest_by_ref(quest_ref) is None:
            raise HTTPException(status_code=404, detail={"code": "quest_not_found"})
        if recorder is None:
            raise HTTPException(status_code=503, detail={"code": "timeline_summary_unavailable"})
        try:
            return recorder.query(quest_ref)
        except sqlite3.Error as error:
            core_err = core_error_from_sqlite(error, resource_key="research-recorder:summaries.sqlite3")
            assert core_err is not None
            diagnostic_log.record(
                error_contract_from_core_error(
                    core_err,
                    phase="http",
                    operation_id="http.timeline_summaries.read",
                    native_type=type(error).__name__,
                ),
                exc=error,
            )
            raise core_err from error
        except OSError as error:
            io_err = InfrastructureFailure(
                "io.failed",
                resource_key="research-recorder:summaries.sqlite3",
                message="Timeline summary storage is unavailable.",
            )
            diagnostic_log.record(
                error_contract_from_core_error(
                    io_err,
                    phase="http",
                    operation_id="http.timeline_summaries.read",
                    native_type=type(error).__name__,
                ),
                exc=error,
            )
            raise io_err from error

















    @app.get("/api/v1/root-capability-diagnostics")
    def query_root_capability_diagnostics(
        root_kind: RootAgentKind | None = Query(default=None),
        operation_ref: str | None = Query(
            default=None, min_length=1, max_length=512
        ),
        limit: int = Query(default=128, ge=1, le=256),
    ) -> dict[str, object]:
        try:
            return runtime.root_operation_diagnostics.query_page(
                root_kind=root_kind,
                operation_ref=operation_ref,
                limit=limit,
            )
        except RootOperationDiagnosticError as error:
            raise HTTPException(
                status_code=503,
                detail={"code": error.code},
            ) from error

    @app.get("/api/v1/idea-stage/current")
    def query_current_idea_stage() -> dict[str, object]:
        return runtime.idea_stage.query_current()

    @app.get("/api/v1/plan-stage/current")
    def query_current_plan_stage() -> dict[str, object]:
        return runtime.plan_stage.query_current()

    @app.get("/api/v1/bundle-stage/current")
    def query_current_bundle_stage() -> dict[str, object]:
        return runtime.bundle_stage.query_current()

    @app.get("/api/v1/bundle-stage/provider-transition")
    def preview_bundle_provider_transition(request_ref: str, model_ref: str) -> dict[str, object]:
        return runtime.bundle_stage.provider_transition(request_ref=request_ref, model_ref=model_ref)

    @app.post("/api/v1/bundle-stage/provider-transition")
    def apply_bundle_provider_transition(command: BundleProviderTransitionRequest) -> dict[str, object]:
        result = runtime.bundle_stage.provider_transition(**command.model_dump())
        unpark_workers()
        return result

    @app.get("/api/v1/reasoning-stage/current")
    def query_current_reasoning_stage() -> dict[str, object]:
        return runtime.reasoning_stage.query_current()

    @app.get("/api/v1/autonomous-creations/current")
    def query_current_autonomous_creation() -> dict[str, object] | None:
        return runtime.autonomous_creation.query_current()

    @app.get("/api/v1/quest-completions/current")
    def query_current_quest_completion() -> dict[str, object] | None:
        return runtime.quest_completion.query_current()

    @app.post("/api/v1/quest-completions", status_code=201)
    def start_quest_completion(
        request: Request,
        command: StartQuestCompletionRequest,
    ) -> dict[str, object]:
        result = runtime.quest_completion.start(
            source_outcome_ref=command.source_outcome_ref,
            candidate_completion_ref=command.candidate_completion_ref,
            idempotency_key=_idempotency_key(request),
        )
        unpark_workers()
        return result

    @app.post(
        "/api/v1/quest-completions/{context_ref}/decision"
    )
    def decide_quest_completion(
        request: Request,
        context_ref: str,
        command: QuestCompletionDecisionRequest,
    ) -> dict[str, object]:
        current = runtime.quest_completion.query(context_ref)
        if current is None:
            raise OwnerConflict("quest_completion_context_unavailable")
        human = current.get("human_confirmation")
        preview = human.get("preview") if isinstance(human, dict) else None
        if (
            current.get("status") in {"stale", "ended"}
            or not isinstance(preview, dict)
            or preview.get("status") != "current"
            or preview.get("ref") != command.preview_ref
            or preview.get("hash") != command.preview_hash
        ):
            raise OwnerConflict("quest_completion_preview_stale")
        if command.decision == "confirmed" and not command.acknowledge_pending_guidance:
            pending_guidance = current.get("pending_guidance")
            if isinstance(pending_guidance, dict) and pending_guidance.get("has_pending"):
                raise OwnerConflict("quest_completion_goal_alignment_pending")
            quest_info = current.get("quest")
            quest_ref = quest_info.get("quest_ref") if isinstance(quest_info, dict) else None
            query_goal_view = getattr(runtime.owners.research_graph, "query_quest_goal_view", None)
            if isinstance(quest_ref, str) and quest_ref and callable(query_goal_view):
                goal_view = query_goal_view(quest_ref)
                alignment = goal_view.get("guidance_alignment", []) if isinstance(goal_view, dict) else []
                if any(isinstance(item, dict) and item.get("status") == "pending" for item in alignment):
                    raise OwnerConflict("quest_completion_goal_alignment_pending")
        decision_kwargs: dict[str, object] = {
            "preview_ref": command.preview_ref,
            "preview_hash": command.preview_hash,
            "decision": command.decision,
            "idempotency_key": _idempotency_key(request),
        }
        if command.reason is not None:
            decision_kwargs["reason"] = command.reason
        if command.acknowledge_pending_guidance:
            decision_kwargs["acknowledge_pending_guidance"] = True
        runtime.owners.human_collaboration.decide_quest_completion(**decision_kwargs)
        unpark_workers()
        refreshed = runtime.quest_completion.query(context_ref)
        if refreshed is None:
            raise OwnerConflict("quest_completion_context_unavailable")
        return refreshed

    root_session_reader = None

    def _root_session_reader():
        nonlocal root_session_reader
        if root_session_reader is None:
            root_session_reader = RootSessionObservations(runtime)
        return root_session_reader

    def _root_session_http_error(error: ValueError) -> HTTPException:
        code = str(error)
        if not code.startswith("root_session_") or not code.replace("_", "").isalnum():
            code = "root_session_observation_unavailable"
        if code in {
            "root_session_not_found",
            "root_session_operation_not_found",
            "root_session_quest_not_found",
        }:
            status_code = 404
        elif "cursor" in code or code.endswith("_invalid"):
            status_code = 409
        else:
            status_code = 503
        return HTTPException(status_code=status_code, detail={"code": code})

    @app.get("/api/v1/quests/{quest_ref}/root-sessions")
    def query_root_sessions(quest_ref: str) -> dict[str, object]:
        try:
            return _root_session_reader().query(quest_ref)
        except ValueError as error:
            raise _root_session_http_error(error) from error

    @app.get("/api/v1/quests/{quest_ref}/root-sessions/{session_ref}")
    def query_root_session(quest_ref: str, session_ref: str) -> dict[str, object]:
        try:
            return _root_session_reader().query_session(quest_ref, session_ref)
        except ValueError as error:
            raise _root_session_http_error(error) from error

    @app.get("/api/v1/quests/{quest_ref}/root-sessions/{session_ref}/output")
    def query_root_session_output(
        quest_ref: str,
        session_ref: str,
        operation_ref: str = Query(min_length=1, max_length=256),
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=64 * 1024, ge=4, le=256 * 1024),
    ) -> dict[str, object]:
        try:
            return _root_session_reader().query_output(
                quest_ref, session_ref, operation_ref=operation_ref,
                after=after, limit=limit,
            )
        except ValueError as error:
            raise _root_session_http_error(error) from error

    @app.get(
        "/api/v1/bundle/targets/{target_ref}/root-observations"
    )
    def query_target_root_observations(
        target_ref: str,
        after: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=128, ge=1, le=256),
    ) -> dict[str, object]:
        page = runtime.harnesses.query_target_root_observations(
            target_ref,
            after_cursor=after,
            limit=limit,
        )
        return page.as_dict()

    @app.get("/api/v1/stage-runs/{run_ref}/root-observations")
    def query_stage_root_observations(
        run_ref: str,
        after: str | None = Query(default=None, max_length=512),
        limit: int = Query(default=128, ge=1, le=256),
    ) -> dict[str, object]:
        try:
            page = runtime.query_stage_root_observations(
                run_ref,
                after_cursor=after,
                limit=limit,
            )
        except StageRootObservationError as error:
            status_code = (
                404
                if error.code == "stage_root_observation_run_not_found"
                else (
                    503
                    if error.code == "stage_root_observation_spool_unavailable"
                    else 409
                )
            )
            raise HTTPException(
                status_code=status_code,
                detail={"code": error.code},
            ) from error
        return page.as_dict()

    @app.get("/api/v1/stage-runs/{run_ref}/raw-output")
    def query_stage_raw_output(
        run_ref: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=64 * 1024, ge=4, le=256 * 1024),
        phase: str | None = Query(default=None, min_length=1, max_length=96),
    ) -> dict[str, object]:
        try:
            page = runtime.query_stage_raw_output(
                run_ref,
                after=after,
                limit=limit,
                **({"phase": phase} if phase is not None else {}),
            )
        except StageRootObservationError as error:
            status_code = (
                404
                if error.code == "stage_root_observation_run_not_found"
                else (
                    409
                    if error.code
                    in {
                        "stage_raw_output_cursor_invalid",
                        "stage_raw_output_cursor_stale",
                    }
                    else 503
                )
            )
            raise HTTPException(
                status_code=status_code,
                detail={"code": error.code},
            ) from error
        return page.as_dict()

    experiment_logs = TargetExperimentLogs(
        runtime.target_run_authorities.agent_runtime,
        runtime.data_root.run / "target-workspaces",
    )

    @app.get("/api/v1/bundle/targets/{target_ref}/progress")
    def query_target_progress(
        target_ref: str,
        target_run_ref: str = Query(min_length=1, max_length=128),
        cursor: str | None = Query(default=None, max_length=32768),
    ) -> dict[str, object]:
        try:
            return runtime.target_run_authorities.agent_runtime.query_target_progress(
                target_ref, target_run_ref=target_run_ref, cursor=cursor)
        except ExperimentLogError as error:
            raise HTTPException(status_code=error.status, detail={"code": error.code}) from error

    @app.get("/api/v1/bundle/targets/{target_ref}/experiment-logs")
    def query_target_experiment_logs(
        target_ref: str,
        target_run_ref: str | None = Query(default=None, min_length=1, max_length=128),
    ) -> dict[str, object]:
        try:
            return experiment_logs.list(target_ref, target_run_ref=target_run_ref)
        except ExperimentLogError as error:
            raise HTTPException(status_code=error.status, detail={"code": error.code}) from error

    @app.get("/api/v1/bundle/targets/{target_ref}/experiment-logs/{log_ref}")
    def query_target_experiment_log(
        target_ref: str,
        log_ref: str,
        target_run_ref: str | None = Query(default=None, min_length=1, max_length=128),
        after: int | None = Query(default=None, ge=0),
        before: int | None = Query(default=None, ge=0),
        stream_ref: str | None = Query(default=None, min_length=1, max_length=128),
        limit: int = Query(default=64 * 1024, ge=4, le=256 * 1024),
    ) -> dict[str, object]:
        try:
            return experiment_logs.read(
                target_ref, log_ref, target_run_ref=target_run_ref,
                after=after, before=before, stream_ref=stream_ref, limit=limit,
            )
        except ExperimentLogError as error:
            raise HTTPException(status_code=error.status, detail={"code": error.code}) from error

    @app.get("/api/v1/bundle/targets/{target_ref}/raw-output")
    def query_target_raw_output(
        target_ref: str,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=64 * 1024, ge=4, le=256 * 1024),
    ) -> dict[str, object]:
        try:
            return runtime.harnesses.query_target_raw_output(
                target_ref,
                after=after,
                limit=limit,
            )
        except HarnessAdmissionError as error:
            raise HTTPException(
                status_code=503,
                detail={"code": error.code},
            ) from error

    @app.get("/api/v1/events")
    async def stream_events(request: Request) -> StreamingResponse:
        raw_revision = (
            request.headers.get("last-event-id")
            or request.query_params.get("after")
            or "0"
        )
        try:
            last_revision = int(raw_revision)
            if last_revision < 0:
                raise ValueError
        except ValueError as error:
            raise HTTPException(
                status_code=400, detail={"code": "last_event_id_invalid"}
            ) from error
        return _ShutdownAwareStreamingResponse(
            _event_stream(
                runtime,
                request,
                last_revision,
                worker_health_updates,
                shutdown=stream_shutdown,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
            shutdown=stream_shutdown,
        )

    @app.get("/")
    def web_shell() -> FileResponse:
        index = web_root / "index.html"
        if not index.is_file():
            raise HTTPException(
                status_code=503, detail={"code": "web_shell_unavailable"}
            )
        return FileResponse(index)

    @app.get("/assets/{asset_path:path}")
    def web_asset(asset_path: str) -> FileResponse:
        asset_root = (web_root / "assets").resolve()
        candidate = (asset_root / asset_path).resolve()
        if not candidate.is_relative_to(asset_root) or not candidate.is_file():
            raise HTTPException(status_code=404, detail={"code": "asset_not_found"})
        return FileResponse(candidate)

    return app


async def _chat_reply_stream(
    runtime: ProductionRuntime,
    request: Request,
    query: Callable[[], dict[str, object]],
    initial: dict[str, object],
    *,
    shutdown: _StreamShutdownSignal | None = None,
) -> AsyncIterator[str]:
    """Replay the current reply on reconnect, then send real changed snapshots."""
    current = initial
    previous: str | None = None
    last_keepalive = time.monotonic()
    while True:
        if _stream_shutting_down(shutdown):
            return
        if await request.is_disconnected():
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        if _stream_shutting_down(shutdown):
            return
        payload = json.dumps(current, ensure_ascii=False, separators=(",", ":"))
        if payload != previous:
            yield f"event: message\ndata: {payload}\n\n"
            previous = payload
            last_keepalive = time.monotonic()
        elif time.monotonic() - last_keepalive >= 10:
            yield ": keep-alive\n\n"
            last_keepalive = time.monotonic()
        if current["status"] not in {"queued", "processing", "running"}:
            return
        if shutdown is None:
            await asyncio.sleep(0.25)
        elif await shutdown.wait(0.25):
            return
        if _stream_shutting_down(shutdown):
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        try:
            current = await asyncio.to_thread(query)
        except OwnerConflict as error:
            current = {
                "turn_ref": initial["turn_ref"],
                "status": "failed",
                "text": "",
                "reason": {"code": error.code},
            }


async def _event_stream(
    runtime: ProductionRuntime,
    request: Request,
    last_revision: int,
    worker_health_updates: WorkerHealthUpdates | None = None,
    *,
    shutdown: _StreamShutdownSignal | None = None,
) -> AsyncIterator[str]:
    cursor = last_revision
    first_page = True
    health_revision = (
        worker_health_updates.revision if worker_health_updates is not None else 0
    )
    if worker_health_updates is not None and health_revision > 0:
        if _stream_shutting_down(shutdown) or not await _sse_session_is_valid(runtime, request):
            return
        payload = json.dumps(
            {
                "reason": "worker_health_changed",
                "snapshot_url": "/api/v1/snapshot",
                "snapshot_revision": last_revision,
            },
            separators=(",", ":"),
        )
        yield (f"event: snapshot.required\ndata: {payload}\n\n")
    while True:
        if _stream_shutting_down(shutdown):
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        page = await asyncio.to_thread(runtime.feed.read_after, cursor)
        if _stream_shutting_down(shutdown):
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        if page.revision_gap:
            payload = json.dumps(
                {
                    "reason": "revision_gap",
                    "snapshot_url": "/api/v1/snapshot",
                    "snapshot_revision": page.current_revision,
                },
                separators=(",", ":"),
            )
            yield (
                f"id: {page.current_revision}\n"
                "event: snapshot.required\n"
                f"data: {payload}\n\n"
            )
            return
        for event in page.events:
            if _stream_shutting_down(shutdown) or not await _sse_session_is_valid(runtime, request):
                return
            payload = json.dumps(event.payload, separators=(",", ":"))
            yield (f"event: {event.event_type}\ndata: {payload}\n\n")
            if _stream_shutting_down(shutdown) or not await _sse_session_is_valid(runtime, request):
                return
            projection_payload = json.dumps(
                {"revision": event.revision, "event_type": event.event_type},
                separators=(",", ":"),
            )
            yield (
                f"id: {event.revision}\n"
                "event: projection.updated\n"
                f"data: {projection_payload}\n\n"
            )
            cursor = event.revision
        if first_page and page.events:
            first_page = False
            continue
        first_page = False
        if _stream_shutting_down(shutdown):
            return
        if await request.is_disconnected():
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        if worker_health_updates is None:
            yield ": keep-alive\n\n"
            if shutdown is None:
                await asyncio.sleep(1)
            elif await shutdown.wait(1):
                return
            continue
        next_health_revision = await worker_health_updates.wait_after(
            health_revision, timeout=1.0, shutdown=shutdown
        )
        if _stream_shutting_down(shutdown):
            return
        if not await _sse_session_is_valid(runtime, request):
            return
        if next_health_revision is None:
            yield ": keep-alive\n\n"
            continue
        health_revision = next_health_revision
        payload = json.dumps(
            {
                "reason": "worker_health_changed",
                "snapshot_url": "/api/v1/snapshot",
                "snapshot_revision": page.current_revision,
            },
            separators=(",", ":"),
        )
        yield (f"event: snapshot.required\ndata: {payload}\n\n")


async def _sse_session_is_valid(runtime: ProductionRuntime, request: Request) -> bool:
    session_token = getattr(request.state, "session_token", None)
    return await asyncio.to_thread(
        runtime.authentication.session_is_valid, session_token
    )


def _set_session_cookie(response, session: AuthSession) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        session.token,
        max_age=12 * 60 * 60,
        httponly=True,
        samesite="strict",
        secure=False,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        session.csrf_token,
        max_age=12 * 60 * 60,
        httponly=False,
        samesite="strict",
        secure=False,
        path="/",
    )


def _idempotency_key(request: Request) -> str:
    value = request.headers.get("idempotency-key", "")
    if (
        not 1 <= len(value) <= 128
        or any(character.isspace() for character in value)
        or contains_secret(value)
    ):
        raise HTTPException(
            status_code=400,
            detail={"code": "idempotency_key_invalid"},
        )
    return value


async def _reconcile_quest_initializations(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.owners.human_collaboration.reconcile_once,
        health=health,
        worker_label='quest reconciliation',
        timeout_code='quest_reconciliation_io_timeout',
        timeout_seconds=ASSET_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        idle_delay=1.0,
    )


def _companion_max_concurrency() -> int:
    raw = os.environ.get("META_RESEARCH_COMPANION_MAX_CONCURRENCY", "4")
    try:
        parsed = int(raw)
    except ValueError:
        return 4
    return max(1, min(parsed, 8))


async def _process_quest_drafting(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    max_concurrency = _companion_max_concurrency()
    tasks = [
        _process_background_operation(
            runtime.owners.human_collaboration.process_drafting_once,
            health=health,
            worker_label='quest drafting',
            timeout_code='quest_drafting_operation_timeout',
            timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
            on_health_change=on_health_change,
        )
    ]
    process_companion = getattr(
        runtime.owners.human_collaboration, "process_companion_once", None
    )
    child_healths: list[ReconciliationHealth] = []
    if callable(process_companion):
        for slot in range(1, max_concurrency):
            child_health = ReconciliationHealth()
            child_healths.append(child_health)
            health._children.append(child_health)
            tasks.append(
                _process_background_operation(
                    process_companion,
                    health=child_health,
                    worker_label=f'companion session worker {slot + 1}',
                    timeout_code='companion_turn_operation_timeout',
                    timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
                    on_health_change=on_health_change,
                )
            )
    try:
        await asyncio.gather(*tasks)
    finally:
        for child_health in child_healths:
            if child_health in health._children:
                health._children.remove(child_health)


async def _process_first_question_deepfetch(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.deepfetch.process_once,
        health=health,
        worker_label='first-question DeepFetch',
        timeout_code='first_question_deepfetch_operation_timeout',
        timeout_seconds=None,
        on_health_change=on_health_change,
        database=getattr(runtime, "_database", None),
        resource_key=_runtime_provider_resource_key(runtime, "codex"),
    )




async def _process_research_assets(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    def _process_assets_and_promotions_once() -> bool:
        progressed = runtime.owners.research_memory.process_asset_intake_once()
        if runtime.owners.research_graph.process_pending_candidate_promotions_once():
            progressed = True
        return progressed

    await _process_background_operation(
        _process_assets_and_promotions_once,
        health=health,
        worker_label='research asset intake',
        timeout_code='asset_intake_io_timeout',
        timeout_seconds=ASSET_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        active_delay=0.05,
    )


async def _verify_research_assets(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    last_cleanup: float | None = None
    consecutive_idle_passes = 0

    def reclaim_completed() -> bool:
        nonlocal last_cleanup
        try:
            report = runtime.target_run_runtime.cleanup_completed_workspaces(dry_run=False, limit=10)
            for item in report:
                if item.get("action") in {"removed", "rotated"}:
                    LOGGER.info("Completed research workspace reclaimed: %s", item)
        except (OSError, OwnerConflict, ValueError):
            LOGGER.exception("Completed workspace cleanup deferred")
        finally:
            last_cleanup = time.monotonic()
        return False

    while True:
        advanced = False
        error_code: str | None = None
        try:
            advanced = await _await_monitored_worker_call(
                runtime.owners.research_memory.verify_asset_inventory_once,
                health=health,
                timeout_code='asset_verification_io_timeout',
                on_health_change=on_health_change,
                timeout_seconds=ASSET_WORKER_WATCHDOG_SECONDS,
            )
            now = time.monotonic()
            if last_cleanup is None or (now - last_cleanup) >= ASSET_CLEANUP_INTERVAL_SECONDS:
                await _await_monitored_worker_call(
                    reclaim_completed,
                    health=health,
                    timeout_code='asset_cleanup_io_timeout',
                    on_health_change=on_health_change,
                    timeout_seconds=ASSET_CLEANUP_WATCHDOG_SECONDS,
                )
        except Exception as error:
            if not isinstance(error, (OSError, OwnerConflict, SQLAlchemyError)):
                LOGGER.exception("research asset verification attempt failed unexpectedly")
            error_code = (
                error.code if isinstance(error, OwnerConflict) else type(error).__name__
            )

        if error_code is not None:
            health.retry_count += 1
            delay = min(
                GENERIC_FAILURE_BACKOFF_MAX_SECONDS,
                GENERIC_FAILURE_BACKOFF_BASE_SECONDS * (2 ** min(health.retry_count - 1, 9)),
            )
            changed = (
                health.status != "unavailable"
                or health.last_error != error_code
                or health.parked
            )
            health.status = "unavailable"
            health.last_error = error_code
            health.parked = False
            health.warning = None
            health.next_retry_at = time.time() + delay
        else:
            changed = (
                health.status != "ready"
                or health.last_error is not None
                or health.parked
                or health.warning is not None
            )
            health.status = "ready"
            health.last_error = None
            health.retry_count = 0
            health.parked = False
            health.warning = None
            health.next_retry_at = None
            if advanced:
                consecutive_idle_passes = 0
                delay = 0.05
            else:
                consecutive_idle_passes = min(consecutive_idle_passes + 1, 6)
                delay = min(0.2 * (2 ** (consecutive_idle_passes - 1)), 30.0)
        if changed and on_health_change is not None:
            on_health_change()
        await asyncio.sleep(delay)


async def _await_monitored_worker_call(
    call: Callable[[], bool],
    *,
    health: ReconciliationHealth,
    timeout_code: str,
    on_health_change: Callable[[], None] | None,
    retain_operation_on_timeout: bool = False,
    timeout_seconds: float | None,
) -> bool | _PendingWorkerOperation:
    """Keep worker stalls outside the event loop and expose a watchdog.

    Python cannot safely cancel a thread blocked inside an arbitrary FUSE/NFS
    syscall. A dedicated daemon thread therefore owns exactly one operation;
    the coroutine publishes a typed blocker after a bounded interval without
    spawning duplicate attempts. If the mount recovers, the same durable job
    resumes. A stuck daemon thread cannot hold process shutdown open.
    """

    operation = _daemon_thread_call(call)
    done, _pending = await asyncio.wait(
        {operation},
        timeout=timeout_seconds,
    )
    if done:
        return operation.result()
    changed = (
        health.status != "unavailable"
        or health.last_error != timeout_code
    )
    health.status = "unavailable"
    health.last_error = timeout_code
    health.retry_count += 1
    if changed and on_health_change is not None:
        on_health_change()
    if retain_operation_on_timeout:
        return _PendingWorkerOperation(operation)
    # Existing workers without a durable timeout/Fence seam must not be
    # duplicated. Keep exposing the watchdog state until their one operation
    # returns, then let the caller restore ready health.
    return await operation


async def _await_bounded_asset_io(
    call: Callable[[], _T],
    *,
    slots: asyncio.Semaphore,
    timeout_code: str,
) -> _T:
    """Run a public deep-I/O operation without occupying AnyIO's thread pool."""

    try:
        await asyncio.wait_for(slots.acquire(), timeout=0.05)
    except TimeoutError as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "asset_io_busy"},
        ) from error
    try:
        operation = _daemon_thread_call(call)
    except BaseException:
        slots.release()
        raise

    def release_slot(_completed: asyncio.Future[_T]) -> None:
        slots.release()

    operation.add_done_callback(release_slot)
    return await _await_asset_io_operation(operation, timeout_code=timeout_code)


class _AssetIOSingleFlight:
    """Keep retries of one serialized Owner operation off the shared I/O slots."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._key: tuple[str, str] | None = None
        self._operation: asyncio.Future[object] | None = None

    async def run(
        self,
        key: tuple[str, str],
        call: Callable[[], _T],
        *,
        slots: asyncio.Semaphore,
        timeout_code: str,
    ) -> _T:
        async with self._lock:
            operation = self._operation
            if operation is not None and not operation.done():
                if self._key != key:
                    raise HTTPException(
                        status_code=503,
                        detail={"code": "asset_custody_busy"},
                    )
            else:
                try:
                    await asyncio.wait_for(slots.acquire(), timeout=0.05)
                except TimeoutError as error:
                    raise HTTPException(
                        status_code=503,
                        detail={"code": "asset_io_busy"},
                    ) from error
                try:
                    operation = _daemon_thread_call(call)
                except BaseException:
                    slots.release()
                    raise
                self._key = key
                self._operation = operation

                def finish(completed: asyncio.Future[object]) -> None:
                    slots.release()
                    if self._operation is completed:
                        self._key = None
                        self._operation = None

                operation.add_done_callback(finish)
        return await _await_asset_io_operation(
            operation,
            timeout_code=timeout_code,
        )


async def _await_asset_io_operation(
    operation: asyncio.Future[_T], *, timeout_code: str
) -> _T:
    done, _pending = await asyncio.wait(
        {operation},
        timeout=ASSET_ROUTE_WATCHDOG_SECONDS,
    )
    if done:
        return operation.result()
    raise HTTPException(
        status_code=503,
        detail={"code": timeout_code},
    )


def _daemon_thread_call(call: Callable[[], _T]) -> asyncio.Future[_T]:
    loop = asyncio.get_running_loop()
    result: asyncio.Future[_T] = loop.create_future()

    def consume_late_error(completed: asyncio.Future[_T]) -> None:
        if not completed.cancelled():
            completed.exception()

    result.add_done_callback(consume_late_error)

    def deliver_value(value: _T) -> None:
        if not result.done():
            result.set_result(value)

    def deliver_error(error: BaseException) -> None:
        if not result.done():
            result.set_exception(error)

    def run() -> None:
        try:
            value = call()
        except BaseException as error:
            try:
                loop.call_soon_threadsafe(deliver_error, error)
            except RuntimeError:
                pass
        else:
            try:
                loop.call_soon_threadsafe(deliver_value, value)
            except RuntimeError:
                pass

    threading.Thread(
        target=run,
        name="meta-research-worker-operation",
        daemon=True,
    ).start()
    return result


async def _run_after_background_worker_startup_grace(
    worker_factory: Callable[[], Awaitable[None]],
) -> None:
    """Let the public server accept work before daemon polling begins."""

    await asyncio.sleep(BACKGROUND_WORKER_STARTUP_GRACE_SECONDS)
    await worker_factory()


def _start_background_worker(
    worker_factory: Callable[[], Awaitable[None]],
) -> asyncio.Task[None]:
    task = asyncio.create_task(
        _run_after_background_worker_startup_grace(worker_factory)
    )
    task.add_done_callback(_log_reconciliation_exit)
    return task


async def _process_harness_conformance(
    runtime: ProductionRuntime, base_url: str
) -> None:
    """Advance only explicitly admitted full-contract Harness Runs."""

    health = ReconciliationHealth()
    while True:
        try:
            advanced = await _await_monitored_worker_call(
                lambda: runtime.harnesses.advance_full_conformance(
                    mcp_base_url=base_url
                ),
                health=health,
                timeout_code="harness_conformance_operation_timeout",
                on_health_change=None,
                timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
            )
        except HarnessAdmissionError as error:
            LOGGER.warning("Harness conformance turn unavailable: %s", error.code)
            await asyncio.sleep(0.2)
        except Exception:
            LOGGER.exception("Harness conformance turn failed unexpectedly")
            await asyncio.sleep(0.5)
        else:
            await asyncio.sleep(0 if advanced else 0.2)


async def _process_idea_stage(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.idea_stage.process_once,
        health=health,
        worker_label='idea stage',
        timeout_code='idea_stage_operation_timeout',
        timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.idea_stage.transient_error,
        transient_error_classification=lambda: getattr(
            runtime.idea_stage, "transient_error_classification", None
        ),
        database=getattr(runtime, "_database", None),
        resource_key=_runtime_provider_resource_key(runtime, "codex"),
    )


async def _process_plan_stage(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.plan_stage.process_once,
        health=health,
        worker_label='plan stage',
        timeout_code='plan_stage_operation_timeout',
        timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.plan_stage.transient_error,
        transient_error_classification=lambda: getattr(
            runtime.plan_stage, "transient_error_classification", None
        ),
        database=getattr(runtime, "_database", None),
        resource_key=_runtime_provider_resource_key(runtime, "codex"),
    )


async def _process_target_runs(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
    *,
    clear_target_due: set[str] | None = None,
) -> None:
    """Fairly wake each admitted or running Target root, independent of Bundle."""

    flights: dict[str, _TargetRunFlight] = {}
    cancel_flights: dict[str, _TargetRunFlight] = {}
    operation_errors: dict[str, str] = {}
    upstream_errors: dict[str, tuple[str, str]] = {}
    target_upstream_streaks: dict[str, int] = {}
    next_due: dict[str, float] = {}
    no_progress_count: dict[str, int] = {}
    discovery_error_streak = 0
    discovery_upstream_streak = 0
    default_resource_key = _runtime_provider_resource_key(runtime, "codex")

    def _target_resource_key(target_ref: str) -> str | None:
        resolver = getattr(runtime.target_run_runtime, "resource_key_for_target", None)
        if callable(resolver):
            return resolver(target_ref)
        return default_resource_key

    def _record_resource_circuit_failure(
        resource_key: str, error_code: str, classification: str | None
    ) -> tuple[bool, float | None]:
        db = getattr(runtime, "_database", None)
        if db is None:
            return False, None
        with db.fenced_write() as conn:
            allowed, exhausted, state = record_technical_retry_attempt(
                conn,
                ledger_key=f"resource_circuit:{resource_key}",
                ledger_kind="resource_circuit",
                scope_kind="resource",
                scope_ref=resource_key,
                resource_key=resource_key,
                max_retries=resource_circuit_threshold(),
                error_code=error_code,
                detail_kind=classification,
                base_delay_seconds=DEFAULT_RESOURCE_CIRCUIT_BASE_SECONDS,
                max_delay_seconds=DEFAULT_RESOURCE_CIRCUIT_MAX_SECONDS,
                block_scope_kind="resource",
                block_reason=error_code,
                block_allowed_actions=("reset_retry_budget",),
                block_summary=f"Shared resource {resource_key} tripped circuit breaker ({error_code}).",
                block_summary_zh=f"共享资源 {resource_key} 连续失败已触发熔断（{error_code}）。",
                block_action_hint_zh="确认上游配额或资源可用后，点击重置熔断配额恢复。",
            )
        return (exhausted or not allowed), state.next_retry_at

    def set_health(status: Literal["ready", "unavailable"], code: str | None) -> None:
        changed = health.status != status or health.last_error != code or health.parked
        health.status = status
        health.last_error = code
        if status == "ready":
            health.retry_count = 0
            health.parked = False
            health.warning = None
            health.next_retry_at = None
        elif changed:
            health.retry_count += 1
        if changed and on_health_change is not None:
            on_health_change()

    async def park_target_worker(error_code: str, classification: str | None, trigger_count: int = 1) -> None:
        nonlocal discovery_upstream_streak, discovery_error_streak
        parked_code = (
            error_code
            if error_code.startswith("worker_parked:")
            else f"worker_parked:{error_code}"
        )
        detail = (
            f"{error_code}; classification={classification}"
            if classification and classification != error_code
            else error_code
        )
        warning_message = (
            f"target run worker parked after {trigger_count} "
            f"consecutive upstream/transient failures ({detail})"
        )
        changed = (
            health.status != "unavailable"
            or health.last_error != parked_code
            or not health.parked
            or health.warning != warning_message
        )
        health.status = "unavailable"
        health.last_error = parked_code
        health.parked = True
        health.warning = warning_message
        health.next_retry_at = None
        LOGGER.warning("%s", warning_message)
        if changed and on_health_change is not None:
            on_health_change()
        while health.parked:
            await _wait_while_parked(health, WORKER_PARK_POLL_SECONDS)
        discovery_upstream_streak = 0
        discovery_error_streak = 0
        target_upstream_streaks.clear()
        upstream_errors.clear()
        next_due.clear()
        no_progress_count.clear()
        health.warning = None
        health.next_retry_at = None

    while True:
        if clear_target_due:
            cleared_refs = tuple(clear_target_due)
            clear_target_due.clear()
            for cleared_ref in cleared_refs:
                next_due.pop(cleared_ref, None)
                no_progress_count.pop(cleared_ref, None)
                target_upstream_streaks.pop(cleared_ref, None)
                upstream_errors.pop(cleared_ref, None)
                operation_errors.pop(cleared_ref, None)
        db = getattr(runtime, "_database", None)
        try:
            target_refs = await asyncio.to_thread(
                runtime.owners.agent_runtime.list_target_root_work_refs
            )
            reconciliation_refs = await asyncio.to_thread(
                runtime.owners.agent_runtime.list_target_root_reconciliation_refs
            )
            target_refs = tuple(dict.fromkeys((*target_refs, *reconciliation_refs)))
            discovery_error_streak = 0
            discovery_upstream_streak = 0
        except Exception as error:
            if not isinstance(error, (OSError, OwnerConflict, SQLAlchemyError)):
                LOGGER.exception("TargetRun frontier discovery failed unexpectedly")
            error_code = (
                error.code if isinstance(error, OwnerConflict) else type(error).__name__
            )
            discovery_error_streak += 1
            if _is_upstream_capacity_or_transient_error(error) or _is_upstream_capacity_or_transient_error(error_code):
                discovery_upstream_streak += 1
                classification = getattr(error, "upstream_classification", None)
                if discovery_upstream_streak > UPSTREAM_FAILURE_PARK_THRESHOLD:
                    await park_target_worker(error_code, classification, discovery_upstream_streak)
                    continue
                schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                discovery_delay = schedule[min(discovery_upstream_streak - 1, len(schedule) - 1)]
                health.next_retry_at = time.time() + discovery_delay
            else:
                discovery_delay = min(
                    GENERIC_FAILURE_BACKOFF_MAX_SECONDS,
                    GENERIC_FAILURE_BACKOFF_BASE_SECONDS * (2 ** min(discovery_error_streak - 1, 9)),
                )
                health.next_retry_at = time.time() + discovery_delay
            set_health("unavailable", error_code)
            await asyncio.sleep(discovery_delay)
            continue

        # An in-flight retry, or another Target's success, does not prove a
        # failed boundary recovered. Retire its error only after that Target
        # returns a valid result or leaves the authoritative work inventory.
        for target_ref in operation_errors.keys() - set(target_refs):
            del operation_errors[target_ref]
        for target_ref in upstream_errors.keys() - set(target_refs):
            del upstream_errors[target_ref]
        for target_ref in target_upstream_streaks.keys() - set(target_refs):
            del target_upstream_streaks[target_ref]
        for target_ref in next_due.keys() - set(target_refs):
            next_due.pop(target_ref, None)
            no_progress_count.pop(target_ref, None)

        discovery_error: str | None = None
        resource_gates: dict[str, tuple[bool, str | None, float | None]] = {}
        blocked_resources: dict[str, str] = {}
        resource_cooldowns: dict[str, float] = {}
        has_pending_cancel_fn = getattr(runtime.target_run_runtime, "has_pending_cancel", None)
        for target_ref in target_refs:
            if target_ref in flights:
                if target_ref in cancel_flights:
                    continue
                if not callable(has_pending_cancel_fn):
                    continue
                try:
                    pending_cancel = await asyncio.to_thread(
                        has_pending_cancel_fn,
                        target_ref,
                    )
                except Exception as error:
                    if not isinstance(
                        error, (OSError, OwnerConflict, SQLAlchemyError)
                    ):
                        LOGGER.exception(
                            "TargetRun cancel discovery failed unexpectedly"
                        )
                    discovery_error = (
                        error.code
                        if isinstance(error, OwnerConflict)
                        else type(error).__name__
                    )
                    continue
                if pending_cancel:
                    operation = _daemon_thread_call(
                        lambda target_ref=target_ref: (
                            runtime.target_run_runtime.process_once(target_ref)
                        )
                    )
                    cancel_flights[target_ref] = _TargetRunFlight(
                        target_ref=target_ref,
                        operation=operation,
                    )
                continue
            if target_ref in cancel_flights:
                continue
            pending_cancel = False
            if callable(has_pending_cancel_fn):
                try:
                    pending_cancel = await asyncio.to_thread(has_pending_cancel_fn, target_ref)
                except Exception as error:
                    discovery_error = error.code if isinstance(error, OwnerConflict) else type(error).__name__
                    continue
            if not pending_cancel:
                if asyncio.get_running_loop().time() < next_due.get(target_ref, 0):
                    continue
                if db is not None:
                    r_key = _target_resource_key(target_ref)
                    if r_key is not None:
                        if r_key not in resource_gates:
                            resource_gates[r_key] = await asyncio.to_thread(
                                _resource_circuit_gate,
                                db,
                                r_key,
                            )
                        gate_blocked, gate_reason, gate_next_at = resource_gates[r_key]
                        if gate_blocked:
                            blocked_resources[r_key] = gate_reason or "resource_circuit_open"
                            continue
                        if gate_next_at is not None and time.time() < gate_next_at:
                            resource_cooldowns[r_key] = max(
                                resource_cooldowns.get(r_key, 0.0), gate_next_at
                            )
                            continue
            operation = _daemon_thread_call(
                lambda target_ref=target_ref: runtime.target_run_runtime.process_once(
                    target_ref
                )
            )
            flights[target_ref] = _TargetRunFlight(
                target_ref=target_ref,
                operation=operation,
            )

        all_flights = (*flights.values(), *cancel_flights.values())
        completed = {
            flight.operation for flight in all_flights if flight.operation.done()
        }
        if not completed and all_flights:
            completed, _pending = await asyncio.wait(
                {flight.operation for flight in all_flights},
                timeout=0.2,
                return_when=asyncio.FIRST_COMPLETED,
            )

        advanced = False
        park_trigger: tuple[str, str | None] | None = None
        query_status = getattr(runtime.target_run_runtime, "query_status", None)
        for flight_map in (flights, cancel_flights):
            for target_ref, flight in tuple(flight_map.items()):
                if (
                    flight.operation not in completed
                    and not flight.operation.done()
                ):
                    continue
                del flight_map[target_ref]
                try:
                    result = flight.operation.result()
                    if type(result) is not bool:
                        raise TypeError(
                            "TargetRun process_once returned a non-bool value"
                        )
                    advanced = advanced or result
                    operation_errors.pop(target_ref, None)
                    if result:
                        upstream_errors.pop(target_ref, None)
                        target_upstream_streaks.pop(target_ref, None)
                        no_progress_count[target_ref] = 0
                        next_due[target_ref] = asyncio.get_running_loop().time()
                    else:
                        status_obj = query_status(target_ref) if callable(query_status) else None
                        u_class = getattr(status_obj, "upstream_classification", None)
                        u_code = getattr(status_obj, "pending_code", None)
                        if _is_upstream_capacity_or_transient_error(u_class) or _is_upstream_capacity_or_transient_error(u_code):
                            t_streak = target_upstream_streaks.get(target_ref, 0) + 1
                            target_upstream_streaks[target_ref] = t_streak
                            eff_code = u_code or u_class or "upstream_transient"
                            upstream_errors[target_ref] = (eff_code, u_class or eff_code)
                            if db is not None:
                                r_key = _target_resource_key(target_ref) or default_resource_key
                                circuit_tripped, persisted_next_at = await asyncio.to_thread(
                                    _record_resource_circuit_failure,
                                    r_key,
                                    eff_code,
                                    u_class,
                                )
                                if circuit_tripped:
                                    next_due.pop(target_ref, None)
                                    blocked_resources[r_key] = eff_code
                                else:
                                    schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                                    fallback_delay = schedule[min(t_streak - 1, len(schedule) - 1)]
                                    health.next_retry_at = persisted_next_at or (time.time() + fallback_delay)
                            elif t_streak > UPSTREAM_FAILURE_PARK_THRESHOLD:
                                park_trigger = (eff_code, u_class)
                            else:
                                schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                                delay = schedule[min(t_streak - 1, len(schedule) - 1)]
                                next_due[target_ref] = asyncio.get_running_loop().time() + delay
                                health.next_retry_at = time.time() + delay
                        else:
                            upstream_errors.pop(target_ref, None)
                            target_upstream_streaks.pop(target_ref, None)
                            count = min(no_progress_count.get(target_ref, 0) + 1, 9)
                            no_progress_count[target_ref] = count
                            next_due[target_ref] = asyncio.get_running_loop().time() + min(
                                0.2 * (2 ** (count - 1)), 30.0
                            )
                except Exception as error:
                    if not isinstance(
                        error, (OSError, OwnerConflict, SQLAlchemyError)
                    ):
                        LOGGER.exception("TargetRun boundary failed unexpectedly")
                    op_code = (
                        error.code
                        if isinstance(error, OwnerConflict)
                        else type(error).__name__
                    )
                    u_class = getattr(error, "upstream_classification", None)
                    if _is_upstream_capacity_or_transient_error(error) or _is_upstream_capacity_or_transient_error(op_code):
                        t_streak = target_upstream_streaks.get(target_ref, 0) + 1
                        target_upstream_streaks[target_ref] = t_streak
                        upstream_errors[target_ref] = (op_code, u_class or op_code)
                        if db is not None:
                            r_key = _target_resource_key(target_ref) or default_resource_key
                            circuit_tripped, persisted_next_at = await asyncio.to_thread(
                                _record_resource_circuit_failure,
                                r_key,
                                op_code,
                                u_class,
                            )
                            if circuit_tripped:
                                next_due.pop(target_ref, None)
                                blocked_resources[r_key] = op_code
                            else:
                                schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                                fallback_delay = schedule[min(t_streak - 1, len(schedule) - 1)]
                                health.next_retry_at = persisted_next_at or (time.time() + fallback_delay)
                        elif t_streak > UPSTREAM_FAILURE_PARK_THRESHOLD:
                            park_trigger = (op_code, u_class)
                        else:
                            schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                            delay = schedule[min(t_streak - 1, len(schedule) - 1)]
                            next_due[target_ref] = asyncio.get_running_loop().time() + delay
                            health.next_retry_at = time.time() + delay
                    else:
                        operation_errors[target_ref] = op_code
                        count = min(no_progress_count.get(target_ref, 0) + 1, 9)
                        no_progress_count[target_ref] = count
                        next_due[target_ref] = asyncio.get_running_loop().time() + min(
                            0.2 * (2 ** (count - 1)), 30.0
                        )

        if park_trigger is not None:
            await park_target_worker(park_trigger[0], park_trigger[1], UPSTREAM_FAILURE_PARK_THRESHOLD + 1)
            continue

        operation_error = next(iter(operation_errors.values()), None)
        upstream_error = next((code for code, _ in upstream_errors.values()), None)
        resource_block_reason = next(iter(blocked_resources.values()), None)
        if discovery_error is not None or operation_error is not None or upstream_error is not None or resource_block_reason is not None or resource_cooldowns:
            if resource_cooldowns and not blocked_resources:
                health.next_retry_at = min(resource_cooldowns.values())
            elif blocked_resources:
                health.next_retry_at = None
            set_health(
                "unavailable",
                discovery_error
                or operation_error
                or resource_block_reason
                or upstream_error
                or "resource_cooldown",
            )
            if resource_block_reason is not None and upstream_error is None:
                health.warning = f"Shared resource circuit open ({resource_block_reason})"
                if on_health_change is not None:
                    on_health_change()
        else:
            set_health("ready", None)

        if advanced:
            await asyncio.sleep(0)
        elif flights or cancel_flights:
            # A boundary is still executing; keep collecting promptly.
            await asyncio.sleep(0.05)
        elif blocked_resources:
            await _wait_with_wake(health, WORKER_PARK_POLL_SECONDS)
        else:
            # Keep inventory/cancellation responsive while expensive wakes
            # follow each Target's own completion-based backoff.
            await _wait_with_wake(health, 0.2)


async def _process_bundle_stage(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.bundle_stage.process_once,
        health=health,
        worker_label='bundle stage',
        timeout_code='bundle_stage_operation_timeout',
        timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: (
            runtime.bundle_stage.observation.code
            if runtime.bundle_stage.observation.kind == "failure"
            else None
        ),
        transient_error_classification=lambda: (
            runtime.bundle_stage.observation.classification
            if runtime.bundle_stage.observation.kind == "failure"
            else None
        ),
        database=getattr(runtime, "_database", None),
        resource_key=_runtime_provider_resource_key(runtime, "codex"),
    )


async def _process_reasoning_stage(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.reasoning_stage.process_once,
        health=health,
        worker_label='reasoning stage',
        timeout_code='reasoning_stage_operation_timeout',
        timeout_seconds=PROVIDER_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.reasoning_stage.transient_error,
        transient_error_classification=lambda: getattr(
            runtime.reasoning_stage, "transient_error_classification", None
        ),
        database=getattr(runtime, "_database", None),
        resource_key=_runtime_provider_resource_key(runtime, "codex"),
    )


async def _process_autonomous_creation(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.autonomous_creation.process_once,
        health=health,
        worker_label='autonomous creation',
        timeout_code='autonomous_creation_operation_timeout',
        timeout_seconds=REASONING_FOLLOWUP_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.autonomous_creation.transient_error,
    )


async def _process_quest_completion(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.quest_completion.process_once,
        health=health,
        worker_label='quest completion',
        timeout_code='quest_completion_operation_timeout',
        timeout_seconds=REASONING_FOLLOWUP_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.quest_completion.transient_error,
    )


async def _process_goal_work(
    runtime: ProductionRuntime,
    health: ReconciliationHealth,
    on_health_change: Callable[[], None] | None = None,
) -> None:
    await _process_background_operation(
        runtime.goal_work_reconciler.process_once,
        health=health,
        worker_label="goal work",
        timeout_code="goal_work_operation_timeout",
        timeout_seconds=ASSET_WORKER_WATCHDOG_SECONDS,
        on_health_change=on_health_change,
        transient_error=lambda: runtime.goal_work_reconciler.transient_error,
    )


async def _process_background_operation(
    operation: Callable[[], bool],
    *,
    health: ReconciliationHealth,
    worker_label: str,
    timeout_code: str,
    timeout_seconds: float | None,
    on_health_change: Callable[[], None] | None,
    idle_delay: float = 0.2,
    active_delay: float = 0,
    transient_error: Callable[[], str | None] | None = None,
    transient_error_classification: Callable[[], str | None] | None = None,
    database: Any = None,
    resource_key: str | None = None,
) -> None:
    """Share retry and health reporting while each worker owns its operation.

    The watchdog retains a stalled operation instead of launching duplicates.
    Stage-specific waiting semantics stay with the caller.
    """

    consecutive_idle_passes = 0
    upstream_failure_streak = 0
    while True:
        if database is not None and resource_key is not None:
            gate_blocked, gate_reason, gate_next_at = await asyncio.to_thread(
                _resource_circuit_gate, database, resource_key
            )
            if gate_blocked:
                parked_code = (
                    gate_reason
                    if gate_reason and gate_reason.startswith("worker_parked:")
                    else f"worker_parked:{gate_reason or 'resource_circuit_open'}"
                )
                warning_message = (
                    f"{worker_label} paused while shared resource {resource_key} is blocked "
                    f"({gate_reason or 'resource_circuit_open'})"
                )
                changed = (
                    health.status != "unavailable"
                    or health.last_error != parked_code
                    or not health.parked
                    or health.warning != warning_message
                )
                health.status = "unavailable"
                health.last_error = parked_code
                health.parked = True
                health.warning = warning_message
                health.next_retry_at = None
                if changed and on_health_change is not None:
                    on_health_change()
                while health.parked:
                    await _wait_while_parked(health, WORKER_PARK_POLL_SECONDS)
                health.warning = None
                continue
            if gate_next_at is not None and gate_next_at > time.time():
                wait_delay = min(30.0, max(0.0, gate_next_at - time.time()))
                health.status = "unavailable"
                health.last_error = gate_reason or "resource_cooldown"
                health.parked = False
                health.next_retry_at = gate_next_at
                await _wait_with_wake(health, wait_delay)
                continue
        advanced = False
        caught_error: BaseException | None = None
        try:
            advanced = await _await_monitored_worker_call(
                operation,
                health=health,
                timeout_code=timeout_code,
                on_health_change=on_health_change,
                timeout_seconds=timeout_seconds,
            )
            error_code = transient_error() if transient_error is not None else None
            error_classification = (
                transient_error_classification()
                if transient_error_classification is not None
                else None
            )
        except Exception as error:
            caught_error = error
            if not isinstance(error, (OSError, OwnerConflict, SQLAlchemyError)):
                LOGGER.exception("%s attempt failed unexpectedly", worker_label)
            error_code = (
                error.code if isinstance(error, OwnerConflict) else type(error).__name__
            )
            error_classification = getattr(error, "upstream_classification", None)

        if error_code is not None:
            health.retry_count += 1
            is_upstream = (
                _is_upstream_capacity_or_transient_error(error_classification)
                or _is_upstream_capacity_or_transient_error(error_code)
                or (
                    caught_error is not None
                    and _is_upstream_capacity_or_transient_error(caught_error)
                )
            )
            if is_upstream:
                upstream_failure_streak += 1
                if upstream_failure_streak > UPSTREAM_FAILURE_PARK_THRESHOLD:
                    parked_code = (
                        error_code
                        if error_code.startswith("worker_parked:")
                        else f"worker_parked:{error_code}"
                    )
                    detail = (
                        f"{error_code}; classification={error_classification}"
                        if error_classification and error_classification != error_code
                        else error_code
                    )
                    warning_message = (
                        f"{worker_label} parked after {upstream_failure_streak} "
                        f"consecutive upstream/transient failures ({detail})"
                    )
                    if database is not None and resource_key is not None:
                        await asyncio.to_thread(
                            _persist_resource_park_block,
                            database,
                            resource_key,
                            error_code,
                            warning_message,
                        )
                    changed = (
                        health.status != "unavailable"
                        or health.last_error != parked_code
                        or not health.parked
                        or health.warning != warning_message
                    )
                    health.status = "unavailable"
                    health.last_error = parked_code
                    health.parked = True
                    health.warning = warning_message
                    health.next_retry_at = None
                    LOGGER.warning("%s", warning_message)
                    if changed and on_health_change is not None:
                        on_health_change()
                    while health.parked:
                        await _wait_while_parked(health, WORKER_PARK_POLL_SECONDS)
                    upstream_failure_streak = 0
                    health.warning = None
                    continue
                schedule = UPSTREAM_FAILURE_BACKOFF_SCHEDULE_SECONDS
                delay = schedule[min(upstream_failure_streak - 1, len(schedule) - 1)]
                changed = (
                    health.status != "unavailable"
                    or health.last_error != error_code
                    or health.parked
                )
                health.status = "unavailable"
                health.last_error = error_code
                health.parked = False
                health.warning = None
                health.next_retry_at = time.time() + delay
            else:
                upstream_failure_streak = 0
                delay = min(
                    GENERIC_FAILURE_BACKOFF_MAX_SECONDS,
                    GENERIC_FAILURE_BACKOFF_BASE_SECONDS * (2 ** min(health.retry_count - 1, 9)),
                )
                changed = (
                    health.status != "unavailable"
                    or health.last_error != error_code
                    or health.parked
                )
                health.status = "unavailable"
                health.last_error = error_code
                health.parked = False
                health.warning = None
                health.next_retry_at = time.time() + delay
        else:
            upstream_failure_streak = 0
            changed = (
                health.status != "ready"
                or health.last_error is not None
                or health.parked
                or health.warning is not None
            )
            health.status = "ready"
            health.last_error = None
            health.retry_count = 0
            health.parked = False
            health.warning = None
            health.next_retry_at = None
            if advanced:
                consecutive_idle_passes = 0
                delay = active_delay
            else:
                # An idle pass re-reads and re-verifies durable state;
                # polling it at the base rate keeps the daemon pinned at
                # full CPU with no research progress. Back off between
                # idle passes and snap back the moment work appears.
                consecutive_idle_passes = min(consecutive_idle_passes + 1, 6)
                delay = min(
                    idle_delay * (2 ** (consecutive_idle_passes - 1)), 30.0
                )
        if changed and on_health_change is not None:
            on_health_change()
        await asyncio.sleep(delay)


def _log_reconciliation_exit(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exception = task.exception()
    if exception is not None:
        LOGGER.exception(
            "quest reconciliation worker exited unexpectedly",
            exc_info=(type(exception), exception, exception.__traceback__),
        )


def _error(status_code: int, code: str) -> JSONResponse:
    return _contract_error(status_code, code)


_SAFE_HTTP_DETAIL_KEYS = frozenset({
    "status",
    "path",
    "field_path",
    "message",
    "reason",
    "reason_code",
    "next_retry_at",
    "details",
    "expected",
    "fields",
    "maximum",
    "required_bytes",
    "available_bytes",
    "restart_offset",
    "retry_after_seconds",
    "quest_ref",
    "question_ref",
    "cycle_ref",
    "target_ref",
    "run_ref",
    "attempt_ref",
    "request_ref",
    "revision",
    "current_revision",
    "expected_revision",
    "initialization_id",
    "operation_id",
    "service_id",
    "missing",
    "conflicts",
    "errors",
})


def _contract_error(
    status_code: int,
    code: str,
    *,
    details: dict[str, object] | None = None,
    operation_id: str = "http",
    effect: bool = False,
) -> JSONResponse:
    del operation_id, effect
    safe_detail: dict[str, object] = {"code": redact_text(str(code))}
    if isinstance(details, dict):
        redacted_map = redact_value(details)
        if isinstance(redacted_map, dict):
            for key, value in redacted_map.items():
                if key not in _SAFE_HTTP_DETAIL_KEYS:
                    continue
                safe_detail[key] = value
    return JSONResponse(
        status_code=status_code,
        content={"detail": safe_detail},
    )


def _history_page(
    rows,
    *,
    limit: int,
    timestamp_field: str,
    ref_field: str,
) -> dict[str, object]:
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1]
        next_cursor = _encode_history_cursor(
            float(getattr(last, timestamp_field)),
            str(getattr(last, ref_field)),
        )
    return {
        "items": [item.as_public_dict() for item in page],
        "limit": limit,
        "has_more": len(rows) > limit,
        "next_cursor": next_cursor,
    }


def _encode_history_cursor(timestamp: float, ref: str) -> str:
    payload = json.dumps(
        {"timestamp": timestamp, "ref": ref},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_history_cursor(cursor: str | None) -> tuple[float | None, str | None]:
    if cursor is None:
        return None, None
    try:
        padding = "=" * (-len(cursor) % 4)
        document = json.loads(
            base64.b64decode(
                cursor + padding,
                altchars=b"-_",
                validate=True,
            ).decode("utf-8")
        )
        timestamp = document["timestamp"]
        ref = document["ref"]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError) as error:
        raise OwnerConflict("asset_history_cursor_invalid") from error
    if (
        isinstance(timestamp, bool)
        or not isinstance(timestamp, (int, float))
        or not math.isfinite(float(timestamp))
        or not isinstance(ref, str)
        or not ref
        or len(ref) > 128
        or set(document) != {"timestamp", "ref"}
    ):
        raise OwnerConflict("asset_history_cursor_invalid")
    return float(timestamp), ref
