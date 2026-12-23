"""Core 5-class 18-code exception kernel and ValidationIssue collector for Meta Research.

All 5 core exception classes inherit directly from ``Exception`` (no ``MRBaseError``).
They express only the 1st orthogonal dimension (cause), plus optional structured native
sub-causes (``detail_kind``, ``http_status``, ``sqlite_ext_code``) without expanding the
closed 18-code vocabulary.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from meta_research.error_sanitization import format_field_path, redact_text, redact_value

_T = TypeVar("_T")

# ---------------------------------------------------------------------------
# Closed 18-code vocabulary (2 + 6 + 3 + 5 + 2 = 18)
# ---------------------------------------------------------------------------

CONTRACT_ERROR_CODES = frozenset({
    "input.invalid",
    "reference.invalid",
})

DOMAIN_ERROR_CODES = frozenset({
    "resource.not_found",
    "access.denied",
    "precondition.failed",
    "resource.conflict",
    "idempotency.conflict",
    "fence.stale",
})

PROTOCOL_ERROR_CODES = frozenset({
    "capability.unavailable",
    "protocol.invalid",
    "output.invalid",
})

INFRASTRUCTURE_ERROR_CODES = frozenset({
    "persistence.failed",
    "io.failed",
    "resource.exhausted",
    "provider.failed",
    "execution.failed",
})

INVARIANT_ERROR_CODES = frozenset({
    "invariant.violated",
    "internal.error",
})

ALL_ERROR_CODES = frozenset(
    CONTRACT_ERROR_CODES
    | DOMAIN_ERROR_CODES
    | PROTOCOL_ERROR_CODES
    | INFRASTRUCTURE_ERROR_CODES
    | INVARIANT_ERROR_CODES
)

# Overloaded codes that must always carry `expected` or `message` in Agent projections.
OVERLOADED_ERROR_CODES = frozenset({
    "input.invalid",
    "reference.invalid",
    "resource.conflict",
    "precondition.failed",
    "provider.failed",
    "execution.failed",
})

# Prose aliases normalized into the frozen 18-code vocabulary without expanding it.
ERROR_CODE_ALIASES: dict[str, str] = {
    "state.conflict": "resource.conflict",
    "dependency.failed": "provider.failed",
}

# Closed structured native sub-causes (no prose or secrets allowed here).
KNOWN_DETAIL_KINDS = frozenset({
    "rate_limited",
    "auth_failed",
    "balance_exhausted",
    "context_overflow",
    "output_truncated",
    "transient_5xx",
    "timeout",
    "channel_auth",
    "version_stale",
    "root_kind_not_owner",
    "payload_too_large",
    "corrupt_ledger",
    "busy",
    "busy_snapshot",
    "disk_full",
    "quota_exceeded",
    "not_granted",
    "not_registered",
    "upstream_tool_error",
    "schema_invalid",
    "unauthorized",
    "scope_mismatch",
    "ancestor_corrupt",
    "unauthenticated",
})

ALLOWED_HTTP_STATUSES = frozenset({400, 401, 403, 404, 409, 422, 429, 500, 502, 503, 504})

# Frozen 18-code -> default HTTP status code table.
ERROR_HTTP_STATUS_MAP: dict[str, int] = {
    "input.invalid": 422,
    "reference.invalid": 422,
    "resource.not_found": 404,
    "access.denied": 403,
    "precondition.failed": 409,
    "resource.conflict": 409,
    "idempotency.conflict": 409,
    "fence.stale": 409,
    "capability.unavailable": 503,
    "protocol.invalid": 502,
    "output.invalid": 500,
    "persistence.failed": 503,
    "io.failed": 503,
    "resource.exhausted": 503,
    "provider.failed": 503,
    "execution.failed": 503,
    "invariant.violated": 500,
    "internal.error": 500,
}


def _validate_core_args(
    *,
    code: str,
    allowed_codes: frozenset[str],
    detail_kind: str | None,
    http_status: int | None,
    sqlite_ext_code: int | None,
) -> None:
    if not isinstance(code, str) or code not in allowed_codes:
        raise ValueError(f"invalid_error_code:{code!r}")
    if detail_kind is not None and detail_kind not in KNOWN_DETAIL_KINDS:
        raise ValueError(f"invalid_detail_kind:{detail_kind!r}")
    if http_status is not None and (
        type(http_status) is not int or not (100 <= http_status <= 599)
    ):
        raise ValueError(f"invalid_http_status:{http_status!r}")
    if sqlite_ext_code is not None and type(sqlite_ext_code) is not int:
        raise ValueError(f"invalid_sqlite_ext_code:{sqlite_ext_code!r}")


# ---------------------------------------------------------------------------
# ValidationIssue & Collector (replaces DraftDeclarationIssue; never echoes `value`)
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """Single caller-fixable input or reference issue. Strictly excludes raw input `value`."""

    code: str
    path: str | None = None
    expected: Any = None
    message: str | None = None

    def __post_init__(self) -> None:
        if self.code not in CONTRACT_ERROR_CODES:
            raise ValueError(f"validation_issue_code_invalid:{self.code!r}")
        normalized_path = format_field_path(self.path)
        object.__setattr__(self, "path", normalized_path)
        if self.expected is None and (self.message is None or not str(self.message).strip()):
            raise ValueError("validation_issue_requires_expected_or_message")

    def as_envelope(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "path": self.path,
        }
        if self.expected is not None:
            safe_expected = redact_value(self.expected)
            if safe_expected is not None:
                payload["expected"] = safe_expected
        if self.message is not None and str(self.message).strip():
            payload["message"] = redact_text(str(self.message))
        elif "expected" not in payload:
            payload["message"] = self.code
        return payload


class ValidationIssueCollector:
    """Single-pass aggregator for caller-fixable input/reference issues.

    Infrastructure, auth, invariant, and unexpected native Python errors immediately abort
    aggregation instead of being turned into fake field errors.
    """

    def __init__(self) -> None:
        self._issues: list[ValidationIssue] = []

    @property
    def issues(self) -> tuple[ValidationIssue, ...]:
        return tuple(self._issues)

    def add(
        self,
        code: str,
        path: str | Sequence[str | int] | None = None,
        *,
        expected: Any = None,
        message: str | None = None,
    ) -> ValidationIssue:
        issue = ValidationIssue(
            code=code,
            path=format_field_path(path),
            expected=expected,
            message=message,
        )
        self._issues.append(issue)
        return issue

    def extend(self, issues: Sequence[ValidationIssue]) -> None:
        for item in issues:
            if not isinstance(item, ValidationIssue):
                raise TypeError("validation_issue_expected")
            self._issues.append(item)

    def run_check(self, check: Callable[[], _T]) -> _T | None:
        """Run one validation check; collect only ContractViolation, abort on all other errors."""
        try:
            return check()
        except ContractViolation as error:
            if error.issues:
                self.extend(error.issues)
            else:
                self.add(
                    error.code,
                    path=error.path,
                    expected=error.expected,
                    message=error.message or f"Contract violation: {error.code}.",
                )
            return None

    def as_stage_rejection(self, *, max_items: int = 8) -> dict[str, Any]:
        """4-stage & Target formal rejection projection: capped at 8 + truncated_count."""
        if max_items < 1:
            raise ValueError("max_items_must_be_positive")
        effective_max = min(int(max_items), 8)
        items = self._issues[:effective_max]
        return {
            "errors": [item.as_envelope() for item in items],
            "truncated_count": max(0, len(self._issues) - len(items)),
        }

    def as_self_check_report(self) -> dict[str, Any]:
        """Target local --check-result projection: all issues + truncated_count=0."""
        return {
            "errors": [item.as_envelope() for item in self._issues],
            "truncated_count": 0,
        }

    def raise_if_any(self) -> None:
        if not self._issues:
            return
        first = self._issues[0]
        raise ContractViolation(
            first.code,
            path=first.path,
            expected=first.expected,
            message=first.message,
            issues=tuple(self._issues),
        )


# ---------------------------------------------------------------------------
# 5 flat core exception classes (each inherits directly from Exception)
# ---------------------------------------------------------------------------

class ContractViolation(Exception):
    """New submission input/reference violation (including payload size/count limits)."""

    def __init__(
        self,
        code: str,
        *,
        path: str | Sequence[str | int] | None = None,
        expected: Any = None,
        message: str | None = None,
        issues: Sequence[ValidationIssue] = (),
        detail_kind: str | None = None,
        http_status: int | None = None,
        sqlite_ext_code: int | None = None,
        effect_status: str | None = None,
        impact_scope: str | None = None,
        resource_key: str | None = None,
        reconcile_reader: Mapping[str, Any] | None = None,
        legacy_code: str | None = None,
    ) -> None:
        _validate_core_args(
            code=code,
            allowed_codes=CONTRACT_ERROR_CODES,
            detail_kind=detail_kind,
            http_status=http_status,
            sqlite_ext_code=sqlite_ext_code,
        )
        super().__init__(code)
        self.code = code
        self.path = format_field_path(path)
        self.expected = expected
        self.message = message
        self.issues = tuple(issues)
        self.detail_kind = detail_kind
        self.http_status = http_status
        self.sqlite_ext_code = sqlite_ext_code
        self.effect_status = effect_status
        self.impact_scope = impact_scope
        self.resource_key = resource_key
        self.reconcile_reader = dict(reconcile_reader) if reconcile_reader is not None else None
        self.legacy_code = legacy_code


class DomainRejected(Exception):
    """Authoritative business precondition, permission, conflict, idempotency, or fence rejection."""

    def __init__(
        self,
        code: str,
        *,
        path: str | Sequence[str | int] | None = None,
        expected: Any = None,
        message: str | None = None,
        detail_kind: str | None = None,
        http_status: int | None = None,
        sqlite_ext_code: int | None = None,
        effect_status: str | None = None,
        impact_scope: str | None = None,
        resource_key: str | None = None,
        reconcile_reader: Mapping[str, Any] | None = None,
        legacy_code: str | None = None,
    ) -> None:
        _validate_core_args(
            code=code,
            allowed_codes=DOMAIN_ERROR_CODES,
            detail_kind=detail_kind,
            http_status=http_status,
            sqlite_ext_code=sqlite_ext_code,
        )
        super().__init__(code)
        self.code = code
        self.path = format_field_path(path)
        self.expected = expected
        self.message = message
        self.detail_kind = detail_kind
        self.http_status = http_status
        self.sqlite_ext_code = sqlite_ext_code
        self.effect_status = effect_status
        self.impact_scope = impact_scope
        self.resource_key = resource_key
        self.reconcile_reader = dict(reconcile_reader) if reconcile_reader is not None else None
        self.legacy_code = legacy_code


class ProtocolViolation(Exception):
    """System capability unavailable, external protocol invalid, or handler output invalid."""

    def __init__(
        self,
        code: str,
        *,
        path: str | Sequence[str | int] | None = None,
        expected: Any = None,
        message: str | None = None,
        detail_kind: str | None = None,
        http_status: int | None = None,
        sqlite_ext_code: int | None = None,
        effect_status: str | None = None,
        impact_scope: str | None = None,
        resource_key: str | None = None,
        reconcile_reader: Mapping[str, Any] | None = None,
        legacy_code: str | None = None,
    ) -> None:
        _validate_core_args(
            code=code,
            allowed_codes=PROTOCOL_ERROR_CODES,
            detail_kind=detail_kind,
            http_status=http_status,
            sqlite_ext_code=sqlite_ext_code,
        )
        super().__init__(code)
        self.code = code
        self.path = format_field_path(path)
        self.expected = expected
        self.message = message
        self.detail_kind = detail_kind
        self.http_status = http_status
        self.sqlite_ext_code = sqlite_ext_code
        self.effect_status = effect_status
        self.impact_scope = impact_scope
        self.resource_key = resource_key
        self.reconcile_reader = dict(reconcile_reader) if reconcile_reader is not None else None
        self.legacy_code = legacy_code


class InfrastructureFailure(Exception):
    """SQLite, disk/IO, host/external quota exhaustion, provider, or execution infrastructure failure."""

    def __init__(
        self,
        code: str,
        *,
        path: str | Sequence[str | int] | None = None,
        expected: Any = None,
        message: str | None = None,
        detail_kind: str | None = None,
        http_status: int | None = None,
        sqlite_ext_code: int | None = None,
        effect_status: str | None = None,
        impact_scope: str | None = None,
        resource_key: str | None = None,
        reconcile_reader: Mapping[str, Any] | None = None,
        legacy_code: str | None = None,
    ) -> None:
        _validate_core_args(
            code=code,
            allowed_codes=INFRASTRUCTURE_ERROR_CODES,
            detail_kind=detail_kind,
            http_status=http_status,
            sqlite_ext_code=sqlite_ext_code,
        )
        super().__init__(code)
        self.code = code
        self.path = format_field_path(path)
        self.expected = expected
        self.message = message
        self.detail_kind = detail_kind
        self.http_status = http_status
        self.sqlite_ext_code = sqlite_ext_code
        self.effect_status = effect_status
        self.impact_scope = impact_scope
        self.resource_key = resource_key
        self.reconcile_reader = dict(reconcile_reader) if reconcile_reader is not None else None
        self.legacy_code = legacy_code


class InvariantViolation(Exception):
    """Corrupted persisted ledger, broken system invariant, or final-boundary internal bug."""

    def __init__(
        self,
        code: str,
        *,
        path: str | Sequence[str | int] | None = None,
        expected: Any = None,
        message: str | None = None,
        detail_kind: str | None = None,
        http_status: int | None = None,
        sqlite_ext_code: int | None = None,
        effect_status: str | None = None,
        impact_scope: str | None = None,
        resource_key: str | None = None,
        reconcile_reader: Mapping[str, Any] | None = None,
        legacy_code: str | None = None,
    ) -> None:
        _validate_core_args(
            code=code,
            allowed_codes=INVARIANT_ERROR_CODES,
            detail_kind=detail_kind,
            http_status=http_status,
            sqlite_ext_code=sqlite_ext_code,
        )
        super().__init__(code)
        self.code = code
        self.path = format_field_path(path)
        self.expected = expected
        self.message = message
        self.detail_kind = detail_kind
        self.http_status = http_status
        self.sqlite_ext_code = sqlite_ext_code
        self.effect_status = effect_status
        self.impact_scope = impact_scope
        self.resource_key = resource_key
        self.reconcile_reader = dict(reconcile_reader) if reconcile_reader is not None else None
        self.legacy_code = legacy_code


CORE_ERROR_TYPES = (
    ContractViolation,
    DomainRejected,
    ProtocolViolation,
    InfrastructureFailure,
    InvariantViolation,
)


def http_status_for_error(error: Exception) -> int:
    """Resolve the frozen HTTP status code for a core 5-class exception.

    Upstream native ``http_status`` metadata refines response status only for
    ``provider.failed`` / ``resource.exhausted`` / ``access.denied``; internal bugs
    and domain/contract errors always obey the frozen 18-code HTTP table.
    """
    if not isinstance(error, CORE_ERROR_TYPES):
        return 500
    if error.code == "access.denied" and (
        error.detail_kind in {"channel_auth", "auth_failed", "unauthenticated"}
        or error.http_status == 401
    ):
        return 401
    if error.code in {"provider.failed", "resource.exhausted"}:
        if error.detail_kind == "rate_limited" or error.http_status == 429:
            return 429
        if error.http_status in {502, 503, 504}:
            return error.http_status
        if error.http_status == 529:
            return 503
    return ERROR_HTTP_STATUS_MAP[error.code]


def http_detail_for_error(error: Exception) -> dict[str, Any]:
    """Minimal HTTP error detail: {'code', 'path'?, 'message'?} (no ErrorEnvelope/stack)."""
    if not isinstance(error, CORE_ERROR_TYPES):
        return {"code": "internal.error"}
    detail: dict[str, Any] = {"code": error.code}
    if error.path:
        detail["path"] = error.path
    if error.message and str(error.message).strip():
        detail["message"] = redact_text(str(error.message))
    return detail


__all__ = [
    "ALL_ERROR_CODES",
    "ALLOWED_HTTP_STATUSES",
    "CONTRACT_ERROR_CODES",
    "CORE_ERROR_TYPES",
    "ContractViolation",
    "DOMAIN_ERROR_CODES",
    "DomainRejected",
    "ERROR_CODE_ALIASES",
    "ERROR_HTTP_STATUS_MAP",
    "INFRASTRUCTURE_ERROR_CODES",
    "INVARIANT_ERROR_CODES",
    "InfrastructureFailure",
    "InvariantViolation",
    "KNOWN_DETAIL_KINDS",
    "OVERLOADED_ERROR_CODES",
    "PROTOCOL_ERROR_CODES",
    "ProtocolViolation",
    "ValidationIssue",
    "ValidationIssueCollector",
    "http_detail_for_error",
    "http_status_for_error",
]
