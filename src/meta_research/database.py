from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import NoReturn, TypeVar

from sqlalchemy import Engine, URL, create_engine, event
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from meta_research.errors import DomainRejected, InfrastructureFailure, InvariantViolation
from meta_research.owners.common import OwnerConflict
from meta_research.query_timing import after_sql, before_sql

_T = TypeVar("_T")

# Native SQLite primary & extended result codes (never inferred from message text).
SQLITE_BUSY = getattr(sqlite3, "SQLITE_BUSY", 5)
SQLITE_LOCKED = getattr(sqlite3, "SQLITE_LOCKED", 6)
SQLITE_READONLY = getattr(sqlite3, "SQLITE_READONLY", 8)
SQLITE_IOERR = getattr(sqlite3, "SQLITE_IOERR", 10)
SQLITE_CORRUPT = getattr(sqlite3, "SQLITE_CORRUPT", 11)
SQLITE_FULL = getattr(sqlite3, "SQLITE_FULL", 13)
SQLITE_CANTOPEN = getattr(sqlite3, "SQLITE_CANTOPEN", 14)
SQLITE_CONSTRAINT = getattr(sqlite3, "SQLITE_CONSTRAINT", 19)
SQLITE_NOTADB = getattr(sqlite3, "SQLITE_NOTADB", 26)

SQLITE_BUSY_SNAPSHOT = getattr(sqlite3, "SQLITE_BUSY_SNAPSHOT", 517)
SQLITE_CONSTRAINT_CHECK = getattr(sqlite3, "SQLITE_CONSTRAINT_CHECK", 275)
SQLITE_CONSTRAINT_FOREIGNKEY = getattr(sqlite3, "SQLITE_CONSTRAINT_FOREIGNKEY", 787)
SQLITE_CONSTRAINT_NOTNULL = getattr(sqlite3, "SQLITE_CONSTRAINT_NOTNULL", 1299)
SQLITE_CONSTRAINT_PRIMARYKEY = getattr(sqlite3, "SQLITE_CONSTRAINT_PRIMARYKEY", 1555)
SQLITE_CONSTRAINT_UNIQUE = getattr(sqlite3, "SQLITE_CONSTRAINT_UNIQUE", 2067)


def extract_sqlite_ext_code(error: BaseException | None) -> int | None:
    """Walk SQLAlchemy DBAPI / explicit exception chain to extract native ``sqlite_errorcode``.

    Respects ``__suppress_context__`` and only follows implicit ``__context__`` when no
    explicit ``__cause__`` was set and context is not suppressed.
    """
    seen: set[int] = set()
    queue: list[BaseException | None] = [error]
    while queue:
        current = queue.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        raw_code = getattr(current, "sqlite_errorcode", None)
        if type(raw_code) is int:
            return raw_code
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException):
            queue.append(orig)
        if current.__cause__ is not None:
            queue.append(current.__cause__)
        elif (
            current.__context__ is not None
            and not getattr(current, "__suppress_context__", False)
        ):
            queue.append(current.__context__)
    return None


def sqlite_primary_code(ext_code: int | None) -> int | None:
    return None if ext_code is None else (ext_code & 0xFF)


def is_sqlite_exception(error: BaseException) -> bool:
    if isinstance(error, sqlite3.Error):
        return True
    if isinstance(error, DBAPIError):
        return isinstance(error.orig, sqlite3.Error) or (
            extract_sqlite_ext_code(error) is not None
        )
    return False


def is_sqlite_busy(error: BaseException) -> bool:
    primary = sqlite_primary_code(extract_sqlite_ext_code(error))
    return primary in {SQLITE_BUSY, SQLITE_LOCKED}


def is_sqlite_busy_snapshot(error: BaseException) -> bool:
    return extract_sqlite_ext_code(error) == SQLITE_BUSY_SNAPSHOT


def is_sqlite_full(error: BaseException) -> bool:
    return sqlite_primary_code(extract_sqlite_ext_code(error)) == SQLITE_FULL


def is_sqlite_corrupt(error: BaseException) -> bool:
    return sqlite_primary_code(extract_sqlite_ext_code(error)) in {
        SQLITE_CORRUPT,
        SQLITE_NOTADB,
    }


def is_sqlite_unique_constraint(error: BaseException) -> bool:
    return extract_sqlite_ext_code(error) in {
        SQLITE_CONSTRAINT_UNIQUE,
        SQLITE_CONSTRAINT_PRIMARYKEY,
    }


def core_error_from_sqlite(
    error: BaseException,
    *,
    conflict_code: str = "resource.conflict",
    resource_key: str | None = None,
) -> Exception | None:
    """Classify a native sqlite3 / SQLAlchemy error strictly by numeric SQLite code."""
    if not is_sqlite_exception(error):
        return None
    ext_code = extract_sqlite_ext_code(error)
    primary = sqlite_primary_code(ext_code)

    if ext_code == SQLITE_BUSY_SNAPSHOT:
        return InfrastructureFailure(
            "persistence.failed",
            detail_kind="busy_snapshot",
            sqlite_ext_code=ext_code,
            impact_scope="operation",
            resource_key=resource_key,
            message="SQLite snapshot became stale before write upgrade; rollback and re-read required.",
        )
    if primary in {SQLITE_BUSY, SQLITE_LOCKED}:
        return InfrastructureFailure(
            "persistence.failed",
            detail_kind="busy",
            sqlite_ext_code=ext_code,
            impact_scope="operation",
            resource_key=resource_key,
            message="SQLite database writer is busy or locked.",
        )
    if primary == SQLITE_FULL:
        return InfrastructureFailure(
            "persistence.failed",
            detail_kind="disk_full",
            sqlite_ext_code=ext_code,
            impact_scope="system",
            resource_key=resource_key,
            message="SQLite database or disk is full.",
        )
    if primary in {SQLITE_CORRUPT, SQLITE_NOTADB}:
        return InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            sqlite_ext_code=ext_code,
            impact_scope="system",
            resource_key=resource_key,
            message="SQLite ledger integrity is corrupted.",
        )
    if isinstance(error, (IntegrityError, sqlite3.IntegrityError)) or primary == SQLITE_CONSTRAINT:
        if ext_code in {SQLITE_CONSTRAINT_UNIQUE, SQLITE_CONSTRAINT_PRIMARYKEY}:
            return DomainRejected(
                conflict_code,
                sqlite_ext_code=ext_code,
                message="SQLite unique or primary-key constraint conflict.",
            )
        return InvariantViolation(
            "invariant.violated",
            detail_kind="corrupt_ledger",
            sqlite_ext_code=ext_code,
            impact_scope="system",
            resource_key=resource_key,
            message="Unexpected SQLite structural constraint violation.",
        )
    return InfrastructureFailure(
        "persistence.failed",
        sqlite_ext_code=ext_code,
        impact_scope="system",
        resource_key=resource_key,
        message="SQLite persistence failure.",
    )


def raise_for_sqlite_operational_error(
    error: OperationalError,
    *,
    resource_key: str | None = None,
) -> NoReturn:
    """Convert OperationalError preserving native SQLite extended code; never fake fence.stale."""
    core = core_error_from_sqlite(error, resource_key=resource_key)
    if core is not None:
        raise core from error
    raise error


def raise_for_sqlite_integrity_error(
    error: IntegrityError,
    *,
    unique_conflict_code: str,
    details: Mapping[str, object] | None = None,
) -> NoReturn:
    """Classify IntegrityError by native SQLite extended constraint code.

    UNIQUE (2067) / PRIMARYKEY (1555) raise the domain conflict code with ``sqlite_ext_code``
    preserved; FOREIGNKEY (787), CHECK (275), NOTNULL (1299), and unknown constraint codes
    escalate as ``InvariantViolation('invariant.violated')`` instead of masquerading as conflicts.
    """
    ext_code = extract_sqlite_ext_code(error)
    if ext_code in {SQLITE_CONSTRAINT_UNIQUE, SQLITE_CONSTRAINT_PRIMARYKEY}:
        merged = dict(details or {})
        merged["sqlite_ext_code"] = ext_code
        raise OwnerConflict(unique_conflict_code, merged) from error
    raise InvariantViolation(
        "invariant.violated",
        detail_kind="corrupt_ledger",
        sqlite_ext_code=ext_code,
        impact_scope="system",
        message=f"Unexpected SQLite constraint failure ({ext_code}).",
    ) from error


class Database:
    """Process-local access to the daemon's SQLite writer."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        url = URL.create("sqlite+pysqlite", database=str(path))
        self._engine: Engine = create_engine(url, future=True)
        self._write_lock = threading.RLock()
        self._in_write: ContextVar[bool] = ContextVar(
            "database_in_write", default=False
        )
        self._read_cut: ContextVar[Connection | None] = ContextVar(
            "database_read_snapshot", default=None
        )
        self._read_cache: ContextVar[dict | None] = ContextVar(
            "database_read_snapshot_cache", default=None
        )
        event.listen(self._engine, "connect", _configure_sqlite)
        event.listen(self._engine, "before_cursor_execute", before_sql)
        event.listen(self._engine, "after_cursor_execute", after_sql)

    @contextmanager
    def read(self) -> Iterator[Connection]:
        current = self._read_cut.get()
        if current is not None:
            yield current
            return
        with self._engine.connect() as connection:
            yield connection

    @contextmanager
    def read_snapshot(self) -> Iterator[Connection]:
        """Pin nested Owner reads to one SQLite WAL snapshot, without a writer lock."""
        current = self._read_cut.get()
        if current is not None:
            yield current
            return
        with self._engine.connect() as connection:
            # A leading SELECT does not start a transaction in pysqlite.
            connection.exec_driver_sql("PRAGMA query_only=ON")
            connection.exec_driver_sql("BEGIN")
            token = self._read_cut.set(connection)
            cache_token = self._read_cache.set({})
            try:
                yield connection
            finally:
                self._read_cache.reset(cache_token)
                self._read_cut.reset(token)
                connection.rollback()
                connection.exec_driver_sql("PRAGMA query_only=OFF")

    @contextmanager
    def write(self) -> Iterator[Connection]:
        if self._read_cut.get() is not None:
            raise RuntimeError("write_inside_read_snapshot")
        if self._in_write.get():
            raise InvariantViolation(
                "invariant.violated",
                message="Nested database write on the same thread is forbidden; share the active connection.",
            )
        with self._write_lock:
            token = self._in_write.set(True)
            try:
                with self._engine.begin() as connection:
                    yield connection
            finally:
                self._in_write.reset(token)

    @contextmanager
    def fenced_write(self, *, busy_retries: int = 2) -> Iterator[Connection]:
        """Acquire SQLite's writer before any issuer/currentness reads.

        Pysqlite's deferred transaction mode does not emit ``BEGIN`` for a
        leading ``SELECT``.  A recovery-sensitive Owner boundary that verifies
        a Fence and only then inserts would therefore leave a cross-process
        check-to-write window.  This narrow seam deliberately acquires the
        SQLite writer up front; ordinary writes keep their existing deferred
        behavior.
        """

        if self._read_cut.get() is not None:
            raise RuntimeError("write_inside_read_snapshot")
        if self._in_write.get():
            raise InvariantViolation(
                "invariant.violated",
                message="Nested database write on the same thread is forbidden; share the active connection.",
            )
        with self._write_lock:
            token = self._in_write.set(True)
            try:
                with self._engine.connect() as connection:
                    attempt = 0
                    while True:
                        try:
                            connection.exec_driver_sql("BEGIN IMMEDIATE")
                            break
                        except OperationalError as error:
                            if is_sqlite_busy(error) and attempt < busy_retries:
                                attempt += 1
                                time.sleep(0.05 * attempt)
                                continue
                            raise
                    try:
                        yield connection
                    except BaseException:
                        connection.rollback()
                        raise
                    else:
                        connection.commit()
            finally:
                self._in_write.reset(token)

    def run_write_with_snapshot_retry(
        self,
        operation: Callable[[Connection], _T],
        *,
        max_attempts: int = 3,
    ) -> _T:
        """Execute a deferred write and roll back + re-read on SQLITE_BUSY_SNAPSHOT (517)."""
        if self._read_cut.get() is not None:
            raise RuntimeError("write_inside_read_snapshot")
        if self._in_write.get():
            raise InvariantViolation(
                "invariant.violated",
                message="Nested database write on the same thread is forbidden; share the active connection.",
            )
        attempt = 0
        while True:
            try:
                with self._write_lock:
                    token = self._in_write.set(True)
                    try:
                        with self._engine.connect() as connection:
                            connection.exec_driver_sql("BEGIN")
                            try:
                                result = operation(connection)
                            except BaseException:
                                connection.rollback()
                                raise
                            else:
                                connection.commit()
                            return result
                    finally:
                        self._in_write.reset(token)
            except OperationalError as error:
                if (
                    (is_sqlite_busy_snapshot(error) or is_sqlite_busy(error))
                    and attempt + 1 < max_attempts
                ):
                    attempt += 1
                    time.sleep(0.05 * attempt)
                    continue
                raise_for_sqlite_operational_error(error)

    def close(self) -> None:
        self._engine.dispose()

    def revision_domain(self) -> str:
        """The existing durable identity, shared by all observations of this DB."""
        with self.read() as connection:
            return str(connection.exec_driver_sql(
                "SELECT correlation_ref FROM ar_runtime_observability_identity "
                "WHERE singleton = 'runtime'"
            ).scalar_one())


def _configure_sqlite(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=FULL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()
