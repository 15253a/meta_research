"""Shared durable pre-send ledger preventing blind re-dispatch of external billable calls (Q4).

Used by both ``ExternalMcpRuntime`` and ``writing_content`` (``assistant.content.generate``)
so all external billable calls share one SQLite WAL ledger and one degraded-health signal.
"""
from __future__ import annotations

from pathlib import Path
import secrets
import sqlite3
import sys
import threading
import time

# Process-memory health signal for post-receive ledger completion write failures
# (never recurses into a full DB or discards already-received valid paid output).
_LEDGER_HEALTH_LOCK = threading.Lock()
_LEDGER_DEGRADED = False
_LEDGER_FAILURE_COUNT = 0
_LEDGER_LAST_STDERR_AT = 0.0

_VALID_TERMINAL_STATES = frozenset({"completed", "completed_error", "unknown", "not_sent", "resolved"})


def billable_ledger_health_status() -> dict[str, object]:
    with _LEDGER_HEALTH_LOCK:
        return {
            "degraded": _LEDGER_DEGRADED,
            "failure_count": _LEDGER_FAILURE_COUNT,
        }


def reset_billable_ledger_health_status() -> None:
    global _LEDGER_DEGRADED, _LEDGER_FAILURE_COUNT, _LEDGER_LAST_STDERR_AT
    with _LEDGER_HEALTH_LOCK:
        _LEDGER_DEGRADED = False
        _LEDGER_FAILURE_COUNT = 0
        _LEDGER_LAST_STDERR_AT = 0.0


def mark_billable_ledger_degraded(reason: str) -> None:
    global _LEDGER_DEGRADED, _LEDGER_FAILURE_COUNT, _LEDGER_LAST_STDERR_AT
    now = time.monotonic()
    should_emit = False
    with _LEDGER_HEALTH_LOCK:
        _LEDGER_DEGRADED = True
        _LEDGER_FAILURE_COUNT += 1
        if now - _LEDGER_LAST_STDERR_AT >= 10.0:
            _LEDGER_LAST_STDERR_AT = now
            should_emit = True
    if should_emit:
        try:
            sys.stderr.write(f"meta-research: billable_call_ledger degraded ({reason})\n")
            sys.stderr.flush()
        except Exception:
            pass


class ExternalBillableCallLedger:
    """Minimal durable pre-send ledger preventing blind re-dispatch of unresolved billable calls.

    Persists ``{call_ref, scope_ref, service_id, tool_name, request_hash, state}`` before invoking
    an external billable provider. Only ``in_flight`` and ``unknown`` rows block blind re-dispatch
    across retries, Target rotation, or process restarts; ``completed``, ``completed_error``,
    ``not_sent``, and explicitly verified ``resolved`` rows do not block fresh calls.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._ensure_schema()

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA busy_timeout=5000")
        except BaseException:
            conn.close()
            raise
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            conn = self._connect()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS external_billable_calls ("
                    "call_ref TEXT PRIMARY KEY, "
                    "scope_ref TEXT NOT NULL, "
                    "service_id TEXT NOT NULL, "
                    "tool_name TEXT NOT NULL, "
                    "request_hash TEXT NOT NULL, "
                    "state TEXT NOT NULL CHECK (state IN ('in_flight', 'completed', 'completed_error', 'unknown', 'not_sent', 'resolved')), "
                    "created_at REAL NOT NULL, "
                    "updated_at REAL NOT NULL)"
                )
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_external_billable_unresolved "
                    "ON external_billable_calls(scope_ref, service_id, tool_name, request_hash) "
                    "WHERE state IN ('in_flight', 'unknown')"
                )
            finally:
                conn.close()

    def begin_call(
        self,
        *,
        scope_ref: str,
        service_id: str,
        tool_name: str,
        request_hash: str,
    ) -> tuple[bool, str]:
        """Atomically reserve an in-flight call record before sending to upstream.

        Returns ``(True, call_ref)`` if newly reserved and safe to send, or
        ``(False, existing_call_ref)`` if an earlier unresolved (``in_flight`` or
        ``unknown``) billable call already exists for this scope & request.
        """
        now = time.time()
        call_ref = "extcall_" + secrets.token_hex(12)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT call_ref FROM external_billable_calls "
                    "WHERE scope_ref = ? AND service_id = ? AND tool_name = ? "
                    "AND request_hash = ? AND state IN ('in_flight', 'unknown') "
                    "LIMIT 1",
                    (scope_ref, service_id, tool_name, request_hash),
                ).fetchone()
                if existing is not None:
                    conn.execute("ROLLBACK")
                    return False, str(existing[0])
                conn.execute(
                    "INSERT INTO external_billable_calls "
                    "(call_ref, scope_ref, service_id, tool_name, request_hash, state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'in_flight', ?, ?)",
                    (call_ref, scope_ref, service_id, tool_name, request_hash, now, now),
                )
                conn.execute("COMMIT")
                return True, call_ref
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def finish_call(self, call_ref: str, state: str) -> None:
        if state not in _VALID_TERMINAL_STATES:
            raise ValueError(f"invalid_billable_call_state:{state}")
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE external_billable_calls SET state = ?, updated_at = ? "
                    "WHERE call_ref = ?",
                    (state, now, call_ref),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def resolve_unresolved_call(
        self,
        *,
        call_ref: str,
        scope_ref: str,
        service_id: str,
        tool_name: str,
        request_hash: str,
    ) -> bool:
        """Atomically unblock a verified ``in_flight``/``unknown`` call matching this exact scope & request."""
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                cursor = conn.execute(
                    "UPDATE external_billable_calls SET state = 'resolved', updated_at = ? "
                    "WHERE call_ref = ? AND scope_ref = ? AND service_id = ? "
                    "AND tool_name = ? AND request_hash = ? AND state IN ('in_flight', 'unknown')",
                    (now, call_ref, scope_ref, service_id, tool_name, request_hash),
                )
                updated = cursor.rowcount > 0
                conn.execute("COMMIT")
                return updated
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                conn.close()

    def query_unresolved(
        self,
        *,
        scope_ref: str,
        service_id: str | None = None,
        tool_name: str | None = None,
    ) -> list[dict[str, object]]:
        clauses = ["scope_ref = ?", "state IN ('in_flight', 'unknown')"]
        params: list[object] = [scope_ref]
        if service_id is not None:
            clauses.append("service_id = ?")
            params.append(service_id)
        if tool_name is not None:
            clauses.append("tool_name = ?")
            params.append(tool_name)
        sql = (
            "SELECT call_ref, scope_ref, service_id, tool_name, request_hash, state, created_at, updated_at "
            f"FROM external_billable_calls WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at DESC, call_ref ASC"
        )
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, tuple(params)).fetchall()
            finally:
                conn.close()
        return [
            {
                "call_ref": str(row[0]),
                "scope_ref": str(row[1]),
                "service_id": str(row[2]),
                "tool_name": str(row[3]),
                "request_hash": str(row[4]),
                "state": str(row[5]),
                "created_at": float(row[6]),
                "updated_at": float(row[7]),
            }
            for row in rows
        ]
