"""Durable error-audit/v2 whitelist storage (View 2) and restricted diagnostic log (View 1)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.engine import Connection

from meta_research.database import Database
from meta_research.error_contract import ErrorContract
from meta_research.error_sanitization import (
    redact_text,
    sanitize_traceback_frames,
)
from meta_research.errors import ALL_ERROR_CODES
from meta_research.feed import DurableFeed

ERROR_AUDIT_EVENT_TYPE = "system.error_contract"
ERROR_AUDIT_SCHEMA_REF = "meta-research/error-audit/v2"

_AUDIT_V2_REQUIRED_KEYS = frozenset({
    "schema_ref",
    "event_type",
    "audit_ref",
    "correlation_ref",
    "operation_id",
    "operation_ref",
    "effect_id",
    "phase",
    "code",
    "legacy_code",
    "disposition",
    "owner",
    "effect_status",
    "impact_scope",
    "resource_key",
    "field_path",
    "scope_refs",
    "native_meta",
})

_SCOPE_REF_KEYS = ("quest_ref", "run_ref", "target_ref", "attempt_ref")
_NATIVE_META_KEYS = ("type", "detail_kind", "sqlite_ext_code", "http_status")

# Process-memory health signal for audit degradation (never recurses into a full DB).
_HEALTH_LOCK = threading.Lock()
_AUDIT_DEGRADED = False
_AUDIT_FAILURE_COUNT = 0
_AUDIT_LAST_STDERR_AT = 0.0


def audit_health_status() -> dict[str, object]:
    with _HEALTH_LOCK:
        return {
            "degraded": _AUDIT_DEGRADED,
            "failure_count": _AUDIT_FAILURE_COUNT,
        }


def reset_audit_health_status() -> None:
    global _AUDIT_DEGRADED, _AUDIT_FAILURE_COUNT, _AUDIT_LAST_STDERR_AT
    with _HEALTH_LOCK:
        _AUDIT_DEGRADED = False
        _AUDIT_FAILURE_COUNT = 0
        _AUDIT_LAST_STDERR_AT = 0.0


def _mark_audit_degraded(reason: str) -> None:
    global _AUDIT_DEGRADED, _AUDIT_FAILURE_COUNT, _AUDIT_LAST_STDERR_AT
    now = time.monotonic()
    should_emit = False
    with _HEALTH_LOCK:
        _AUDIT_DEGRADED = True
        _AUDIT_FAILURE_COUNT += 1
        if now - _AUDIT_LAST_STDERR_AT >= 10.0:
            _AUDIT_LAST_STDERR_AT = now
            should_emit = True
    if should_emit:
        try:
            sys.stderr.write(f"meta-research: error_audit degraded ({reason})\n")
            sys.stderr.flush()
        except Exception:
            pass


class ErrorAuditError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ErrorAuditConflict(ErrorAuditError):
    """The same audit identity was reused for a different error fact."""


@dataclass(frozen=True)
class ErrorAuditRecord:
    revision: int
    audit_ref: str
    correlation_ref: str | None
    payload: dict[str, Any]

    def as_public_dict(self) -> dict[str, Any]:
        return {"revision": self.revision, **self.payload}


class ErrorAuditStore:
    """Append-only error-audit/v2 whitelist store backed by DurableFeed."""

    def __init__(self, database: Database, feed: DurableFeed | None = None) -> None:
        self._database = database
        self._feed = feed or DurableFeed(database)

    def record(self, contract: ErrorContract) -> ErrorAuditRecord:
        with self._database.fenced_write() as connection:
            return self.record_in_transaction(connection, contract)

    def record_once_for_business_key(self, contract: ErrorContract) -> ErrorAuditRecord:
        """Atomically deduplicate by (correlation_ref, operation_ref, legacy_code) inside one write tx."""
        with self._database.fenced_write() as connection:
            existing = connection.execute(
                text(
                    "SELECT revision, payload_json FROM durable_feed "
                    "WHERE event_type = :event_type "
                    "AND json_extract(payload_json, '$.correlation_ref') = :correlation_ref "
                    "AND json_extract(payload_json, '$.legacy_code') = :legacy_code "
                    "AND (json_extract(payload_json, '$.operation_ref') IS :operation_ref "
                    "     OR json_extract(payload_json, '$.operation_ref') = :operation_ref) "
                    "ORDER BY revision DESC LIMIT 1"
                ),
                {
                    "event_type": ERROR_AUDIT_EVENT_TYPE,
                    "correlation_ref": contract.correlation_ref,
                    "legacy_code": contract.legacy_code,
                    "operation_ref": contract.operation_ref,
                },
            ).first()
            if existing is not None:
                return _record_from_payload(existing.revision, json.loads(existing.payload_json))
            return self.record_in_transaction(connection, contract)

    def record_best_effort(
        self,
        contract: ErrorContract,
        *,
        deduplicate_business_key: bool = False,
    ) -> ErrorAuditRecord | None:
        """Persist audit without ever overturning an already-committed fact or raising.

        On write failure (e.g. disk/DB full), degrades strictly to process-memory health
        signal + rate-limited stderr and never recursively writes back into the database.
        """
        try:
            if deduplicate_business_key:
                return self.record_once_for_business_key(contract)
            return self.record(contract)
        except Exception as exc:
            _mark_audit_degraded(type(exc).__name__)
            return None

    def record_in_transaction(
        self, connection: Connection, contract: ErrorContract
    ) -> ErrorAuditRecord:
        payload = _payload_for(contract)
        if not isinstance(contract.audit_ref, str) or not contract.audit_ref:
            raise ErrorAuditError("error_audit_identity_invalid")
        rows = connection.execute(
            text(
                "SELECT revision, payload_json FROM durable_feed "
                "WHERE event_type = :event_type "
                "AND json_extract(payload_json, '$.audit_ref') = :current_ref "
                "ORDER BY revision"
            ),
            {"event_type": ERROR_AUDIT_EVENT_TYPE, "current_ref": contract.audit_ref},
        )
        for revision, encoded in rows:
            record = _record_from_payload(revision, json.loads(encoded))
            if record.payload != payload:
                raise ErrorAuditConflict("error_audit_idempotency_conflict")
            return record
        revision = self._feed.record(connection, ERROR_AUDIT_EVENT_TYPE, payload)
        return _record_from_payload(revision, payload)

    def query(self, audit_ref: str) -> ErrorAuditRecord | None:
        if not isinstance(audit_ref, str) or not audit_ref:
            raise ErrorAuditError("error_audit_identity_invalid")
        for event in self._feed.read_event_type(ERROR_AUDIT_EVENT_TYPE):
            if event.payload.get("audit_ref") != audit_ref:
                continue
            return _record_from_payload(event.revision, event.payload)
        return None

    def query_correlation(self, correlation_ref: str) -> tuple[ErrorAuditRecord, ...]:
        if not isinstance(correlation_ref, str) or not correlation_ref:
            raise ErrorAuditError("error_audit_correlation_invalid")
        return tuple(
            _record_from_payload(event.revision, event.payload)
            for event in self._feed.read_event_type(ERROR_AUDIT_EVENT_TYPE)
            if event.payload.get("correlation_ref") == correlation_ref
        )


def _opt_str(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return redact_text(value)


def _payload_for(contract: ErrorContract) -> dict[str, Any]:
    if not isinstance(contract, ErrorContract):
        raise ErrorAuditError("error_audit_contract_invalid")
    raw_scope = contract.scope_refs if isinstance(contract.scope_refs, Mapping) else {}
    raw_meta = contract.native_meta if isinstance(contract.native_meta, Mapping) else {}
    scope_refs = {key: _opt_str(raw_scope.get(key)) for key in _SCOPE_REF_KEYS}
    native_meta = {
        "type": _opt_str(raw_meta.get("type")),
        "detail_kind": _opt_str(raw_meta.get("detail_kind")),
        "sqlite_ext_code": (
            raw_meta.get("sqlite_ext_code")
            if type(raw_meta.get("sqlite_ext_code")) is int
            else None
        ),
        "http_status": (
            raw_meta.get("http_status")
            if type(raw_meta.get("http_status")) is int
            else None
        ),
    }
    return {
        "schema_ref": ERROR_AUDIT_SCHEMA_REF,
        "event_type": ERROR_AUDIT_EVENT_TYPE,
        "audit_ref": _opt_str(contract.audit_ref),
        "correlation_ref": _opt_str(contract.correlation_ref),
        "operation_id": redact_text(contract.operation_id),
        "operation_ref": _opt_str(contract.operation_ref),
        "effect_id": _opt_str(contract.effect_id),
        "phase": redact_text(contract.phase),
        "code": contract.stable_code if contract.stable_code in ALL_ERROR_CODES else "internal.error",
        "legacy_code": _opt_str(contract.legacy_code),
        "disposition": contract.disposition.value,
        "owner": contract.recovery_owner.value,
        "effect_status": contract.effect_status.value,
        "impact_scope": redact_text(contract.impact_scope),
        "resource_key": _opt_str(contract.resource_key),
        "field_path": _opt_str(contract.formatted_path),
        "scope_refs": scope_refs,
        "native_meta": native_meta,
    }


def _record_from_payload(revision: int, payload: Mapping[str, Any]) -> ErrorAuditRecord:
    if (
        set(payload) != _AUDIT_V2_REQUIRED_KEYS
        or payload.get("schema_ref") != ERROR_AUDIT_SCHEMA_REF
        or payload.get("event_type") != ERROR_AUDIT_EVENT_TYPE
        or not isinstance(payload.get("audit_ref"), str)
        or not payload["audit_ref"]
        or not isinstance(payload.get("scope_refs"), dict)
        or set(payload["scope_refs"]) != set(_SCOPE_REF_KEYS)
        or not isinstance(payload.get("native_meta"), dict)
        or set(payload["native_meta"]) != set(_NATIVE_META_KEYS)
    ):
        raise ErrorAuditError("error_audit_record_invalid")
    return ErrorAuditRecord(
        revision=revision,
        audit_ref=payload["audit_ref"],
        correlation_ref=(
            payload["correlation_ref"]
            if isinstance(payload.get("correlation_ref"), str)
            else None
        ),
        payload=dict(payload),
    )


# ---------------------------------------------------------------------------
# View 1 · Restricted Diagnostic Log (10 MiB x 3 rotation, swallows OSError)
# ---------------------------------------------------------------------------

class RestrictedDiagnosticLog:
    """Whitelisted JSONL diagnostic log; rotates 10 MiB x 3 and never raises on IO failure."""

    def __init__(
        self,
        path: Path,
        *,
        max_bytes: int = 10 * 1024 * 1024,
        backup_count: int = 3,
    ) -> None:
        self._path = Path(path)
        self._max_bytes = max(1024, int(max_bytes))
        self._backup_count = max(1, int(backup_count))
        self._lock = threading.Lock()

    def record(
        self,
        contract: ErrorContract,
        *,
        exc: BaseException | None = None,
    ) -> None:
        raw_meta = contract.native_meta if isinstance(contract.native_meta, Mapping) else {}
        native_type = (
            type(exc).__name__
            if exc is not None
            else (raw_meta.get("type") if isinstance(raw_meta.get("type"), str) else None)
        )
        entry: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "audit_ref": contract.audit_ref,
            "correlation_ref": _opt_str(contract.correlation_ref),
            "code": contract.stable_code,
            "disposition": contract.disposition.value,
            "native_type": native_type,
            "sanitized_frames": sanitize_traceback_frames(exc),
        }
        detail_kind = raw_meta.get("detail_kind")
        if isinstance(detail_kind, str) and detail_kind:
            entry["detail_kind"] = detail_kind
        sqlite_ext = raw_meta.get("sqlite_ext_code")
        if type(sqlite_ext) is int:
            entry["sqlite_ext_code"] = sqlite_ext
        errno_val = getattr(exc, "errno", None) if exc is not None else None
        if type(errno_val) is int:
            entry["errno"] = errno_val

        line = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self._lock:
                self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if self._path.exists() and self._path.stat().st_size + len(line) > self._max_bytes:
                    self._rotate()
                fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.write(fd, line)
                finally:
                    os.close(fd)
        except OSError:
            # View 1 diagnostic write failures silently degrade and never crash business flow.
            return

    def _rotate(self) -> None:
        oldest = self._path.with_name(f"{self._path.name}.{self._backup_count}")
        if oldest.exists():
            oldest.unlink(missing_ok=True)
        for idx in range(self._backup_count - 1, 0, -1):
            src = self._path.with_name(f"{self._path.name}.{idx}")
            dst = self._path.with_name(f"{self._path.name}.{idx + 1}")
            if src.exists():
                os.replace(src, dst)
        if self._path.exists():
            os.replace(self._path, self._path.with_name(f"{self._path.name}.1"))


__all__ = [
    "ERROR_AUDIT_EVENT_TYPE",
    "ERROR_AUDIT_SCHEMA_REF",
    "ErrorAuditConflict",
    "ErrorAuditError",
    "ErrorAuditRecord",
    "ErrorAuditStore",
    "RestrictedDiagnosticLog",
    "audit_health_status",
    "reset_audit_health_status",
]
