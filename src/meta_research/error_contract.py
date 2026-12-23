"""Shared error adjudication and Agent whitelist projection for Meta Research.

Three-layer pipeline (r9 §9.6):
  1. ``errors.py``: 5 flat classes x 18 closed codes (cause dimension).
  2. ``ErrorContract`` + ``ErrorAuditStore``: 4-dimensional orthogonal judgment
     (cause x effect_status x impact_scope x recovery_policy -> CALLER_FIX /
     SYSTEM_RECOVER / HUMAN_INTERVENE) and ``error-audit/v2`` persistence.
  3. ``ErrorContract.as_agent_envelope()``: View 3a minimal Agent projection.

During the P2-P6 migration period, a thin static lookup table maps active legacy codes
(``trusted_entry x phase x source x exact_legacy_code``), while unmapped legacy codes
fall back to isolated legacy heuristics with an explicit warning (removed in Ticket #14).
Migrated 5-class core errors NEVER touch legacy heuristics.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from meta_research.error_sanitization import (
    format_field_path,
    redact_text,
    redact_value,
)
from meta_research.errors import (
    ALL_ERROR_CODES,
    CORE_ERROR_TYPES,
    ContractViolation,
    DomainRejected,
    ERROR_CODE_ALIASES,
    InfrastructureFailure,
    InvariantViolation,
    OVERLOADED_ERROR_CODES,
    ProtocolViolation,
)

LOGGER = logging.getLogger(__name__)

# Locked default quotas for the three independent accounting ledgers (r9 §9.6 / H5).
DEFAULT_REJECTION_LIMIT = 8
DEFAULT_STAGE_TARGET_ROTATION_LIMIT = 3
DEFAULT_DEEPFETCH_TRANSIENT_RETRY_LIMIT = 3

PROVIDER_INSUFFICIENT_BALANCE = "provider_insufficient_balance"


class EffectStatus(str, Enum):
    NOT_STARTED = "not_started"
    APPLIED = "applied"
    WAITING = "waiting"
    REJECTED = "rejected"
    UNKNOWN = "unknown"
    STALE = "stale"
    CANCELLED = "cancelled"


class RecoveryOwner(str, Enum):
    AGENT = "agent"
    SYSTEM = "system"
    OPERATOR = "operator"


class ErrorDisposition(str, Enum):
    CALLER_FIX = "CALLER_FIX"
    SYSTEM_RECOVER = "SYSTEM_RECOVER"
    HUMAN_INTERVENE = "HUMAN_INTERVENE"


class NextAction(str, Enum):
    CORRECT_INPUT = "correct_input"
    REREAD_CURRENT_STATE = "reread_current_state"
    RETRY_SAFE = "retry_safe"
    WAIT = "wait"
    RECONCILE = "reconcile"
    RESUME = "resume"
    SUCCESSOR = "successor"
    ESCALATE = "escalate"
    CANCEL = "cancel"


_EFFECT_STATUSES = frozenset(item.value for item in EffectStatus)
_ROUTING = {
    "agent": RecoveryOwner.AGENT,
    "system": RecoveryOwner.SYSTEM,
    "operator": RecoveryOwner.OPERATOR,
}

# Retained for backward-compat reference only; new/bridged paths produce 18-code directly.
STABLE_ERROR_CODE_MAP = {
    "semantic_input_schema_mismatch": "input.invalid",
    "capability_unavailable": "capability.unavailable",
    "semantic_operation_failed": "internal.error",
    "semantic_output_schema_mismatch": "output.invalid",
    "attempt_fence_stale": "fence.stale",
    "target_work_request_invalid": "precondition.failed",
    "target_work_reconciliation_invalid": "precondition.failed",
}


# ---------------------------------------------------------------------------
# Monotonic short audit ID generator: audit_<12 lowercase base36>
# ---------------------------------------------------------------------------

_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_AUDIT_ID_LOCK = threading.Lock()
_AUDIT_LAST_MS = 0
_AUDIT_SEQ = 0
_AUDIT_PROCESS_SALT = secrets.randbits(10)


def _encode_base36(number: int, width: int = 12) -> str:
    if number < 0:
        raise ValueError("base36_negative")
    chars: list[str] = []
    value = number
    while value:
        value, rem = divmod(value, 36)
        chars.append(_BASE36_ALPHABET[rem])
    encoded = "".join(reversed(chars)) or "0"
    if len(encoded) > width:
        encoded = encoded[-width:]
    return encoded.rjust(width, "0")


def new_audit_ref() -> str:
    """Return a strictly monotonic 12-char lowercase Base36 audit short ID."""
    global _AUDIT_LAST_MS, _AUDIT_SEQ
    with _AUDIT_ID_LOCK:
        now_ms = int(time.time() * 1000)
        if now_ms > _AUDIT_LAST_MS:
            _AUDIT_LAST_MS = now_ms
            _AUDIT_SEQ = 0
        else:
            _AUDIT_SEQ += 1
            if _AUDIT_SEQ >= 1024:
                _AUDIT_LAST_MS += 1
                _AUDIT_SEQ = 0
        # 42-bit ms timestamp | 10-bit monotonic seq | 10-bit process salt = 62 bits (< 36^12)
        packed = ((_AUDIT_LAST_MS & ((1 << 42) - 1)) << 20) | (_AUDIT_SEQ << 10) | _AUDIT_PROCESS_SALT
    return "audit_" + _encode_base36(packed, 12)


_FORBIDDEN_AGENT_NESTED_KEYS = frozenset(
    {"native_error", "raw", "headers", "body", "request", "response", "payload", "cookies", "environment"}
)


def _sanitize_agent_value(value: Any, *, depth: int = 0) -> Any:
    """Redact secrets and strip raw diagnostic/blob subtrees from Agent-facing projections."""
    redacted = redact_value(value, depth=depth)
    if isinstance(redacted, dict):
        cleaned: dict[str, Any] = {}
        for key, item in redacted.items():
            if str(key).strip().lower() in _FORBIDDEN_AGENT_NESTED_KEYS:
                continue
            cleaned[key] = _sanitize_agent_value(item, depth=depth + 1)
        return cleaned
    if isinstance(redacted, list):
        return [_sanitize_agent_value(item, depth=depth + 1) for item in redacted]
    return redacted


# ---------------------------------------------------------------------------
# ErrorContract (4-dimensional adjudication + View 3a projection)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ErrorContract:
    code: str
    phase: str
    operation_id: str
    legacy_code: str | None = None
    operation_ref: str | None = None
    effect_id: str | None = None
    effect_status: EffectStatus = EffectStatus.NOT_STARTED
    field_path: tuple[str | int, ...] = ()
    handoff: Mapping[str, Any] = field(default_factory=dict)
    expected: Any = None
    actual: Any = None
    message: str | None = None
    feedback_stage_agent: bool = False
    correction: str | None = None
    retry_allowed: bool = False
    reconcile_same_effect: bool = False
    next_action: NextAction = NextAction.ESCALATE
    resume_required: bool = False
    successor_required: bool = False
    operator_required: bool = False
    recovery_owner: RecoveryOwner = RecoveryOwner.SYSTEM
    recovery_component: str = "semantic_mcp"
    disposition: ErrorDisposition = ErrorDisposition.SYSTEM_RECOVER
    impact_scope: str = "operation"
    resource_key: str | None = None
    reconcile_reader: Mapping[str, Any] | None = None
    scope_refs: Mapping[str, Any] = field(default_factory=dict)
    native_meta: Mapping[str, Any] = field(default_factory=dict)
    external_billable: bool = False
    bridge_unmapped: bool = False
    audit_ref: str | None = None
    correlation_ref: str | None = None

    def __post_init__(self) -> None:
        if not self.code or not self.phase or not self.operation_id:
            raise ValueError("error_contract_identity_invalid")
        if not isinstance(self.effect_status, EffectStatus):
            raise ValueError("error_contract_effect_status_invalid")
        if not isinstance(self.recovery_owner, RecoveryOwner):
            raise ValueError("error_contract_recovery_owner_invalid")
        if not isinstance(self.disposition, ErrorDisposition):
            raise ValueError("error_contract_disposition_invalid")
        if self.operator_required and self.recovery_owner is not RecoveryOwner.OPERATOR:
            raise ValueError("error_contract_operator_route_invalid")
        if self.effect_status is EffectStatus.UNKNOWN and self.retry_allowed:
            raise ValueError("error_contract_unknown_retry_invalid")
        if (
            self.effect_status is EffectStatus.UNKNOWN
            and not self.reconcile_same_effect
            and not self.external_billable
        ):
            raise ValueError("error_contract_unknown_reconcile_required")
        if self.effect_status is EffectStatus.STALE and self.retry_allowed:
            raise ValueError("error_contract_stale_retry_invalid")

    @property
    def category(self) -> str:
        if self.feedback_stage_agent:
            return "agent"
        if self.operator_required:
            return "operator"
        return "system"

    @property
    def stable_code(self) -> str:
        normalized = ERROR_CODE_ALIASES.get(self.code, self.code)
        if normalized in ALL_ERROR_CODES:
            return normalized
        mapped = STABLE_ERROR_CODE_MAP.get(normalized, normalized)
        return ERROR_CODE_ALIASES.get(mapped, mapped)

    @property
    def formatted_path(self) -> str | None:
        return format_field_path(self.field_path)

    def as_agent_envelope(self) -> dict[str, Any]:
        """View 3a minimal Agent whitelist projection (no correction/actual/handoff/audit_ref)."""
        code = self.stable_code
        agent_owner = "agent" if self.recovery_owner is RecoveryOwner.AGENT else "system"
        if self.effect_status is EffectStatus.APPLIED:
            agent_effect_status = "applied"
        elif self.effect_status in {EffectStatus.UNKNOWN, EffectStatus.WAITING}:
            agent_effect_status = "unknown"
        else:
            agent_effect_status = "not_applied"

        envelope: dict[str, Any] = {
            "code": code,
            "owner": agent_owner,
            "effect_status": agent_effect_status,
            "path": self.formatted_path,
        }
        if self.expected is not None:
            safe_expected = _sanitize_agent_value(self.expected)
            if safe_expected is not None:
                envelope["expected"] = safe_expected
        safe_message = (
            redact_text(str(self.message).strip())
            if isinstance(self.message, str) and self.message.strip()
            else None
        )
        if safe_message:
            envelope["message"] = safe_message
        elif code in OVERLOADED_ERROR_CODES and "expected" not in envelope:
            detail_kind = self.native_meta.get("detail_kind") if isinstance(self.native_meta, Mapping) else None
            envelope["message"] = (
                f"{code} ({detail_kind})" if isinstance(detail_kind, str) and detail_kind else code
            )
        if agent_effect_status == "unknown" and isinstance(self.reconcile_reader, Mapping):
            op_id = self.reconcile_reader.get("operation_id")
            args = self.reconcile_reader.get("arguments")
            if isinstance(op_id, str) and op_id and isinstance(args, Mapping):
                envelope["reconcile_reader"] = {
                    "operation_id": redact_text(op_id),
                    "arguments": _sanitize_agent_value(dict(args)),
                }
        return envelope

    def as_details(self) -> dict[str, Any]:
        """In-process diagnostic projection (redacted; never persisted verbatim in v2 audit)."""
        return {
            "stable_code": self.stable_code,
            "legacy_code": self.legacy_code or self.code,
            "phase": self.phase,
            "operation_id": self.operation_id,
            "operation_ref": self.operation_ref,
            "effect_id": self.effect_id,
            "effect_status": self.effect_status.value,
            "field_path": list(self.field_path),
            "handoff": dict(redact_value(self.handoff)),
            "expected": redact_value(self.expected),
            "actual": redact_value(self.actual),
            "message": redact_text(self.message) if isinstance(self.message, str) else None,
            "feedback_stage_agent": self.feedback_stage_agent,
            "correction": redact_text(self.correction) if isinstance(self.correction, str) else None,
            "retry_allowed": self.retry_allowed,
            "reconcile_same_effect": self.reconcile_same_effect,
            "next_action": self.next_action.value,
            "resume_required": self.resume_required,
            "successor_required": self.successor_required,
            "operator_required": self.operator_required,
            "recovery_owner": self.recovery_owner.value,
            "recovery_component": self.recovery_component,
            "disposition": self.disposition.value,
            "impact_scope": self.impact_scope,
            "resource_key": self.resource_key,
            "audit_ref": self.audit_ref,
            "correlation_ref": self.correlation_ref,
            "category": self.category,
        }

    def as_public_dict(self) -> dict[str, Any]:
        return {"code": self.code, "details": self.as_details()}


# ---------------------------------------------------------------------------
# 4-dimensional orthogonal adjudication for migrated 5-class core errors
# ---------------------------------------------------------------------------

def _default_effect_status_for_core(
    error: Exception,
    *,
    effect: bool,
    explicit: EffectStatus | None,
) -> EffectStatus:
    if explicit is not None:
        return explicit
    raw_status = getattr(error, "effect_status", None)
    if isinstance(raw_status, str) and raw_status in _EFFECT_STATUSES:
        return EffectStatus(raw_status)
    if isinstance(error, ContractViolation):
        return EffectStatus.NOT_STARTED
    if isinstance(error, DomainRejected):
        if error.code == "fence.stale":
            return EffectStatus.STALE
        return EffectStatus.REJECTED
    if isinstance(error, ProtocolViolation):
        if error.code == "capability.unavailable" or error.detail_kind == "output_truncated":
            return EffectStatus.REJECTED if error.code == "capability.unavailable" else EffectStatus.NOT_STARTED
        return EffectStatus.UNKNOWN if effect else EffectStatus.NOT_STARTED
    if isinstance(error, InfrastructureFailure):
        if error.detail_kind == "context_overflow":
            return EffectStatus.NOT_STARTED
        if error.detail_kind in {"auth_failed", "channel_auth"}:
            return EffectStatus.REJECTED
        if error.detail_kind == "balance_exhausted":
            return EffectStatus.WAITING
        return EffectStatus.UNKNOWN if effect else EffectStatus.NOT_STARTED
    return EffectStatus.UNKNOWN if effect else EffectStatus.NOT_STARTED


def _adjudicate_4d(
    error: Exception,
    *,
    effect_status: EffectStatus,
    impact_scope: str,
    external_billable: bool,
) -> tuple[ErrorDisposition, RecoveryOwner, NextAction, bool, bool]:
    """4-dimensional judgment: (cause, effect_status, impact_scope, recovery_policy)
    -> (disposition, owner, next_action, retry_allowed, reconcile_same_effect).
    """
    code = getattr(error, "code", "internal.error")
    detail_kind = getattr(error, "detail_kind", None)
    unknown = effect_status is EffectStatus.UNKNOWN
    stale = effect_status is EffectStatus.STALE
    terminal_effect = effect_status in {EffectStatus.APPLIED, EffectStatus.CANCELLED}
    must_reconcile = unknown and not external_billable

    # 1. Caller-fixable contract or business-level rejections (unless channel/operator auth)
    if isinstance(error, ContractViolation):
        return (
            ErrorDisposition.CALLER_FIX,
            RecoveryOwner.AGENT,
            NextAction.RECONCILE if must_reconcile else NextAction.CORRECT_INPUT,
            False,
            must_reconcile,
        )
    if isinstance(error, DomainRejected):
        if code == "fence.stale":
            return (
                ErrorDisposition.SYSTEM_RECOVER,
                RecoveryOwner.SYSTEM,
                NextAction.RECONCILE if must_reconcile else NextAction.REREAD_CURRENT_STATE,
                False,
                must_reconcile,
            )
        if code == "access.denied" and detail_kind in {"channel_auth", "unauthenticated"}:
            return (
                ErrorDisposition.HUMAN_INTERVENE,
                RecoveryOwner.OPERATOR,
                NextAction.RECONCILE if must_reconcile else NextAction.ESCALATE,
                False,
                must_reconcile,
            )
        return (
            ErrorDisposition.CALLER_FIX,
            RecoveryOwner.AGENT,
            NextAction.RECONCILE if must_reconcile else NextAction.CORRECT_INPUT,
            False,
            must_reconcile,
        )

    # 2. Protocol & capability violations
    if isinstance(error, ProtocolViolation):
        if detail_kind == "output_truncated":
            return (
                ErrorDisposition.CALLER_FIX,
                RecoveryOwner.AGENT,
                NextAction.CORRECT_INPUT,
                False,
                False,
            )
        if code == "capability.unavailable" and detail_kind in {"not_granted", "not_registered"}:
            return (
                ErrorDisposition.HUMAN_INTERVENE,
                RecoveryOwner.OPERATOR,
                NextAction.RECONCILE if must_reconcile else NextAction.ESCALATE,
                False,
                must_reconcile,
            )
        if unknown:
            return (
                ErrorDisposition.SYSTEM_RECOVER,
                RecoveryOwner.SYSTEM,
                NextAction.RECONCILE,
                False,
                must_reconcile,
            )
        return (
            ErrorDisposition.SYSTEM_RECOVER,
            RecoveryOwner.SYSTEM,
            NextAction.ESCALATE if (code == "output.invalid" or terminal_effect) else NextAction.RETRY_SAFE,
            False,
            False,
        )

    # 3. Infrastructure failures: auth/balance/disk_full/quota/resource-wide -> HUMAN_INTERVENE;
    #    transient/rate-limited/timeout/busy -> SYSTEM_RECOVER (never retry applied/cancelled/unknown).
    if isinstance(error, InfrastructureFailure):
        if detail_kind == "context_overflow":
            return (
                ErrorDisposition.CALLER_FIX,
                RecoveryOwner.AGENT,
                NextAction.CORRECT_INPUT,
                False,
                False,
            )
        if detail_kind in {"auth_failed", "balance_exhausted", "disk_full", "quota_exceeded"}:
            return (
                ErrorDisposition.HUMAN_INTERVENE,
                RecoveryOwner.OPERATOR,
                NextAction.RECONCILE if must_reconcile else NextAction.ESCALATE,
                False,
                must_reconcile,
            )
        if impact_scope in {"resource", "system"} and detail_kind not in {
            "rate_limited",
            "transient_5xx",
            "timeout",
            "busy",
            "busy_snapshot",
        }:
            return (
                ErrorDisposition.HUMAN_INTERVENE,
                RecoveryOwner.OPERATOR,
                NextAction.RECONCILE if must_reconcile else NextAction.ESCALATE,
                False,
                must_reconcile,
            )
        if unknown:
            return (
                ErrorDisposition.SYSTEM_RECOVER,
                RecoveryOwner.SYSTEM,
                NextAction.RECONCILE,
                False,
                must_reconcile,
            )
        if stale or terminal_effect:
            return (
                ErrorDisposition.SYSTEM_RECOVER,
                RecoveryOwner.SYSTEM,
                NextAction.REREAD_CURRENT_STATE,
                False,
                False,
            )
        return (
            ErrorDisposition.SYSTEM_RECOVER,
            RecoveryOwner.SYSTEM,
            NextAction.RETRY_SAFE,
            True,
            False,
        )

    # 4. Invariant violations / internal bugs -> HUMAN_INTERVENE
    return (
        ErrorDisposition.HUMAN_INTERVENE,
        RecoveryOwner.OPERATOR,
        NextAction.RECONCILE if must_reconcile else NextAction.ESCALATE,
        False,
        must_reconcile,
    )


def _valid_reconcile_reader(
    reader: Mapping[str, Any] | None,
    *,
    failing_operation_id: str | None = None,
) -> Mapping[str, Any] | None:
    if not isinstance(reader, Mapping):
        return None
    op_id = reader.get("operation_id")
    args = reader.get("arguments")
    if not isinstance(op_id, str) or not op_id or not isinstance(args, Mapping):
        return None
    if failing_operation_id is not None and (
        failing_operation_id == "effects.reconcile"
        or failing_operation_id.endswith(".reconcile")
    ):
        return None
    if op_id == "effects.reconcile" and args.get("operation_id") == "effects.reconcile":
        return None
    return reader


def error_contract_from_core_error(
    error: Exception,
    *,
    phase: str = "handler",
    operation_id: str = "unknown",
    effect: bool = False,
    effect_status: EffectStatus | None = None,
    operation_ref: str | None = None,
    effect_id: str | None = None,
    correlation_ref: str | None = None,
    impact_scope: str | None = None,
    resource_key: str | None = None,
    reconcile_reader: Mapping[str, Any] | None = None,
    scope_refs: Mapping[str, Any] | None = None,
    native_type: str | None = None,
    external_billable: bool = False,
    audit_ref: str | None = None,
) -> ErrorContract:
    """Build an ErrorContract from one of the 5 core errors (zero legacy heuristics)."""
    if not isinstance(error, CORE_ERROR_TYPES):
        raise TypeError("core_error_required")

    resolved_status = _default_effect_status_for_core(
        error, effect=effect, explicit=effect_status
    )
    resolved_scope = impact_scope or error.impact_scope or "operation"
    resolved_resource = resource_key or error.resource_key
    resolved_reader = _valid_reconcile_reader(
        reconcile_reader or error.reconcile_reader,
        failing_operation_id=operation_id,
    )
    if (
        resolved_status is EffectStatus.UNKNOWN
        and resolved_reader is None
        and not external_billable
        and effect_id is not None
        and operation_id != "effects.reconcile"
        and not operation_id.endswith(".reconcile")
    ):
        resolved_reader = {
            "operation_id": "effects.reconcile",
            "arguments": {"operation_id": operation_id, "effect_id": effect_id},
        }

    disposition, owner, next_action, retry_allowed, reconcile_same_effect = _adjudicate_4d(
        error,
        effect_status=resolved_status,
        impact_scope=resolved_scope,
        external_billable=external_billable,
    )
    field_path: tuple[str | int, ...] = (error.path,) if error.path else ()
    clean_scope_refs = {
        "quest_ref": None,
        "run_ref": None,
        "target_ref": None,
        "attempt_ref": None,
    }
    if isinstance(scope_refs, Mapping):
        for k in clean_scope_refs:
            v = scope_refs.get(k)
            if isinstance(v, str) and v:
                clean_scope_refs[k] = v

    cause = error.__cause__ if error.__cause__ is not None else error
    native_meta = {
        "type": native_type or type(cause).__name__,
        "detail_kind": error.detail_kind,
        "sqlite_ext_code": error.sqlite_ext_code,
        "http_status": error.http_status,
    }
    return ErrorContract(
        code=error.code,
        legacy_code=error.legacy_code,
        phase=phase,
        operation_id=operation_id,
        operation_ref=operation_ref,
        effect_id=effect_id,
        effect_status=resolved_status,
        field_path=field_path,
        expected=error.expected,
        message=error.message,
        feedback_stage_agent=owner is RecoveryOwner.AGENT,
        correction=None,
        retry_allowed=retry_allowed,
        reconcile_same_effect=reconcile_same_effect,
        next_action=next_action,
        operator_required=owner is RecoveryOwner.OPERATOR,
        recovery_owner=owner,
        disposition=disposition,
        impact_scope=resolved_scope,
        resource_key=resolved_resource,
        reconcile_reader=resolved_reader,
        scope_refs=clean_scope_refs,
        native_meta=native_meta,
        external_billable=external_billable,
        audit_ref=audit_ref or new_audit_ref(),
        correlation_ref=correlation_ref,
    )


# ---------------------------------------------------------------------------
# Thin P2 precise mapping bridge (active legacy codes only; removed in Ticket #14)
# Keyed by: trusted_entry (optional prefix) x phase (optional) x source (optional) x exact code
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _BridgeRule:
    legacy_code: str
    core_code: str
    disposition: ErrorDisposition
    owner: RecoveryOwner
    effect_status: EffectStatus | None = None
    detail_kind: str | None = None
    phase: str | None = None
    source: str | None = None
    entry_prefix: str | None = None
    reason: str | None = None


_P2_BRIDGE_RULES: tuple[_BridgeRule, ...] = (
    # Source-disambiguated rules first (more specific before generic)
    _BridgeRule("external_mcp_config_invalid", "invariant.violated", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.NOT_STARTED, detail_kind="corrupt_ledger", source="persisted"),
    _BridgeRule("external_mcp_config_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED, source="request"),
    _BridgeRule("external_mcp_snapshot_invalid", "invariant.violated", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.NOT_STARTED, detail_kind="corrupt_ledger", source="persisted"),
    _BridgeRule("capability_unavailable", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="root_kind_not_owner", reason="root_kind_not_owner"),
    _BridgeRule("capability_unavailable", "capability.unavailable", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="not_granted", reason="not_granted"),
    _BridgeRule("capability_unavailable", "capability.unavailable", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="not_registered", reason="not_registered"),
    # Contract (2)
    _BridgeRule("semantic_input_schema_mismatch", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("external_mcp_arguments_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("external_mcp_request_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("semantic_effect_id_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("quest_goal_read_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("research_query_changed", "precondition.failed", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED, detail_kind="version_stale"),
    _BridgeRule("invalid_cursor", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("asset_download_path_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("material_path_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("asset_source_selector_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("asset_source_payload_ambiguous", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("root_agent_human_request_condition_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("guidance_delivery_required", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("guidance_effect_id_invalid", "input.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("content_source_unbound", "reference.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("content_version_unbound", "reference.invalid", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    # Domain (6)
    _BridgeRule("asset_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("asset_intake_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("asset_export_entry_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("manual_question_creation_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("quest_initialization_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("quest_research_time_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("stage_run_not_found", "resource.not_found", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.NOT_STARTED),
    _BridgeRule("quest_goal_root_unauthorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("content_quest_not_authorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("quest_research_time_root_unauthorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("root_agent_human_request_effect_unauthorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("root_agent_acquisition_effect_unauthorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("deepfetch_source_action_unauthorized", "access.denied", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="unauthorized"),
    _BridgeRule("mcp_channel_authentication_required", "access.denied", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="channel_auth"),
    _BridgeRule("external_mcp_authentication_required", "access.denied", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="channel_auth"),
    _BridgeRule("bootstrap_token_invalid", "access.denied", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="channel_auth"),
    _BridgeRule("attempt_fence_stale", "fence.stale", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, EffectStatus.STALE),
    _BridgeRule("stale_fence", "fence.stale", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, EffectStatus.STALE),
    _BridgeRule("semantic_call_scope_stale", "fence.stale", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, EffectStatus.STALE),
    _BridgeRule("external_mcp_config_stale", "resource.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="version_stale"),
    _BridgeRule("quest_time_budget_revision_stale", "resource.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED, detail_kind="version_stale"),
    _BridgeRule("asset_retirement_blocked", "precondition.failed", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("accepted_material_bindings_invalid", "precondition.failed", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("target_work_request_invalid", "precondition.failed", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, None),
    _BridgeRule("acquisition_request_identity_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("implementation_content_reconciliation_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("dataset_idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("environment_idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("literature_idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("candidate_promote_idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("asset_intake_idempotency_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("guidance_effect_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("goal_evolution_effect_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    _BridgeRule("creation_copy_identity_conflict", "idempotency.conflict", ErrorDisposition.CALLER_FIX, RecoveryOwner.AGENT, EffectStatus.REJECTED),
    # Protocol (3)
    _BridgeRule("semantic_output_schema_mismatch", "output.invalid", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, None),
    _BridgeRule("external_mcp_result_invalid", "output.invalid", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, EffectStatus.UNKNOWN),
    _BridgeRule("external_mcp_schema_invalid", "protocol.invalid", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, None, detail_kind="schema_invalid"),
    # Infrastructure (5)
    _BridgeRule("provider_auth_revoked", "provider.failed", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="auth_failed"),
    _BridgeRule("provider_authentication_required", "provider.failed", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.REJECTED, detail_kind="auth_failed"),
    _BridgeRule(PROVIDER_INSUFFICIENT_BALANCE, "provider.failed", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, EffectStatus.WAITING, detail_kind="balance_exhausted"),
    _BridgeRule("provider_timeout", "provider.failed", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, None, detail_kind="timeout"),
    _BridgeRule("codex_usage_limit", "resource.exhausted", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, None, detail_kind="rate_limited"),
    _BridgeRule("snapshot_consistency_unavailable", "persistence.failed", ErrorDisposition.SYSTEM_RECOVER, RecoveryOwner.SYSTEM, EffectStatus.NOT_STARTED),
    # Invariant / internal (2)
    _BridgeRule("semantic_operation_failed", "internal.error", ErrorDisposition.HUMAN_INTERVENE, RecoveryOwner.OPERATOR, None),
)

_P2_BRIDGE_INDEX: dict[str, tuple[_BridgeRule, ...]] = {}
for _rule in _P2_BRIDGE_RULES:
    _P2_BRIDGE_INDEX.setdefault(_rule.legacy_code, ())
    _P2_BRIDGE_INDEX[_rule.legacy_code] = (*_P2_BRIDGE_INDEX[_rule.legacy_code], _rule)


def _match_p2_bridge(
    code: str,
    *,
    operation_id: str,
    phase: str,
    details: Mapping[str, Any],
) -> _BridgeRule | None:
    candidates = _P2_BRIDGE_INDEX.get(code)
    if not candidates:
        return None
    source = details.get("source") if isinstance(details.get("source"), str) else None
    reason = details.get("reason") if isinstance(details.get("reason"), str) else None
    for rule in candidates:
        if rule.entry_prefix is not None and not operation_id.startswith(rule.entry_prefix):
            continue
        if rule.phase is not None and rule.phase != phase:
            continue
        if rule.source is not None and rule.source != source:
            continue
        if rule.reason is not None and rule.reason != reason:
            continue
        return rule
    return None


# ---------------------------------------------------------------------------
# ISOLATED LEGACY HEURISTICS — strictly for unmapped legacy codes until Ticket #14
# Migrated 5-class core errors NEVER call these functions.
# ---------------------------------------------------------------------------

def _is_business_unauthorized_code(code: str) -> bool:
    return code.endswith("_unauthorized") and not code.endswith(
        "_runtime_binding_unauthorized"
    )


def _is_unauthorized_capability_reason(reason: object) -> bool:
    return isinstance(reason, str) and (
        reason == "root_kind_not_owner" or reason.endswith("_unauthorized")
    )


def _route_for(code: str, details: Mapping[str, Any]) -> RecoveryOwner:
    if code in {"provider_auth_revoked", "provider_authentication_required"}:
        return RecoveryOwner.OPERATOR
    if code in {"stage_rejection_limit_reached", "target_rejection_limit_reached"}:
        return RecoveryOwner.OPERATOR
    if code in {"stage_rejection_backoff_pending", "target_rejection_backoff_pending"}:
        return RecoveryOwner.SYSTEM
    if code == "mcp_channel_authentication_required":
        return RecoveryOwner.OPERATOR
    if code == "capability_unavailable":
        reason = details.get("reason")
        if reason in {"not_granted", "not_registered"}:
            return RecoveryOwner.OPERATOR
        if _is_unauthorized_capability_reason(reason):
            return RecoveryOwner.AGENT
    if _is_business_unauthorized_code(code):
        return RecoveryOwner.AGENT
    if any(token in code for token in ("audit", "persistence", "invariant", "corrupt", "readback")):
        return RecoveryOwner.OPERATOR
    if any(token in code for token in ("schema", "input", "target_", "context", "authorization", "permission", "scope", "research_query_")):
        return RecoveryOwner.AGENT
    if details.get("recovery_owner") in _ROUTING:
        return _ROUTING[str(details["recovery_owner"])]
    return RecoveryOwner.SYSTEM


def _status_for(code: str, details: Mapping[str, Any], *, effect: bool) -> EffectStatus:
    if code in {"provider_auth_revoked", "provider_authentication_required"}:
        return EffectStatus.REJECTED
    if code in {"stage_rejection_limit_reached", "target_rejection_limit_reached"}:
        return EffectStatus.REJECTED
    if code in {"stage_rejection_backoff_pending", "target_rejection_backoff_pending"}:
        return EffectStatus.WAITING
    if "fence_stale" in code or code in {"attempt_fence_stale", "stale_fence"}:
        return EffectStatus.STALE
    if _is_business_unauthorized_code(code):
        return EffectStatus.REJECTED
    raw = details.get("effect_status")
    legacy_statuses = {
        "not_applied": EffectStatus.NOT_STARTED,
        "effect_confirmed": EffectStatus.APPLIED,
        "unknown_outcome": EffectStatus.UNKNOWN,
    }
    if isinstance(raw, str) and raw in _EFFECT_STATUSES:
        return EffectStatus(raw)
    if isinstance(raw, str) and raw in legacy_statuses:
        return legacy_statuses[raw]
    if code == "mcp_channel_authentication_required":
        return EffectStatus.REJECTED
    if code == "capability_unavailable" and (
        details.get("reason") in {"not_granted", "not_registered"}
        or _is_unauthorized_capability_reason(details.get("reason"))
    ):
        return EffectStatus.REJECTED
    if details.get("call_execution") == "not_started":
        return EffectStatus.NOT_STARTED
    if "cancel" in code:
        return EffectStatus.CANCELLED
    if any(token in code for token in ("conflict", "already_exists", "authorization_denied", "permission_denied")):
        return EffectStatus.REJECTED
    if details.get("status") in {"waiting", "waiting_user", "pending"}:
        return EffectStatus.WAITING
    if details.get("status") == "unknown_outcome":
        return EffectStatus.UNKNOWN
    if effect:
        return EffectStatus.UNKNOWN
    return EffectStatus.NOT_STARTED


def _scope_refs_from_raw(raw: Mapping[str, Any]) -> dict[str, str | None]:
    return {
        k: (str(raw[k]) if isinstance(raw.get(k), str) and raw.get(k) else None)
        for k in ("quest_ref", "run_ref", "target_ref", "attempt_ref")
    }


def error_contract_from_legacy(
    code: str,
    details: Mapping[str, Any] | None = None,
    *,
    phase: str = "handler",
    operation_id: str = "unknown",
    effect: bool = False,
    operation_ref: str | None = None,
    effect_id: str | None = None,
    correlation_ref: str | None = None,
    external_billable: bool = False,
    reconcile_reader: Mapping[str, Any] | None = None,
) -> ErrorContract:
    """Map a legacy code/details pair via the thin P2 bridge, falling back safely if unmapped."""
    raw = dict(details or {})
    if (
        code in {PROVIDER_INSUFFICIENT_BALANCE, "stage_rejection_backoff_pending", "target_rejection_backoff_pending"}
        and type(raw.get("next_retry_at")) in {int, float}
    ):
        raw.setdefault("effect_status", "waiting")
        raw.setdefault("next_action", "wait")
        if code == PROVIDER_INSUFFICIENT_BALANCE:
            raw.setdefault("recovery_component", "target_runtime")
        raw.setdefault("handoff", {"next_retry_at": raw["next_retry_at"]})

    operation_id = str(raw.get("operation_id") or operation_id)
    resolved_phase = str(raw.get("phase") or phase)
    effect_id = effect_id or (raw.get("effect_id") if isinstance(raw.get("effect_id"), str) else None)
    operation_ref = operation_ref or (raw.get("operation_ref") if isinstance(raw.get("operation_ref"), str) else None)

    rule = _match_p2_bridge(code, operation_id=operation_id, phase=resolved_phase, details=raw)
    bridge_unmapped = rule is None
    if rule is not None:
        resolved_code = rule.core_code
        owner = rule.owner
        disposition = rule.disposition
        detail_kind = rule.detail_kind
        if raw.get("operator_required") is True:
            owner = RecoveryOwner.OPERATOR
            disposition = ErrorDisposition.HUMAN_INTERVENE
        if rule.effect_status is not None:
            status = rule.effect_status
        else:
            raw_status = raw.get("effect_status")
            legacy_statuses = {
                "not_applied": EffectStatus.NOT_STARTED,
                "effect_confirmed": EffectStatus.APPLIED,
                "unknown_outcome": EffectStatus.UNKNOWN,
            }
            if isinstance(raw_status, str) and raw_status in _EFFECT_STATUSES:
                status = EffectStatus(raw_status)
            elif isinstance(raw_status, str) and raw_status in legacy_statuses:
                status = legacy_statuses[raw_status]
            elif raw.get("call_execution") == "not_started" or raw.get("business_action_attempted") is False:
                status = EffectStatus.NOT_STARTED
            else:
                status = EffectStatus.UNKNOWN if effect else EffectStatus.NOT_STARTED
    else:
        # Unmapped obscure legacy code: isolated fallback + sanitized warning to drive P5 cleanup.
        LOGGER.warning(
            "error_bridge_unmapped_legacy_code code=%s operation_id=%s phase=%s",
            redact_text(str(code))[:64],
            redact_text(str(operation_id))[:64],
            redact_text(str(resolved_phase))[:32],
        )
        resolved_code = code
        if raw.get("business_action_attempted") is False and raw.get("effect_status") is None:
            status = EffectStatus.NOT_STARTED
        else:
            status = _status_for(code, raw, effect=effect)
        owner = _route_for(code, raw)
        detail_kind = None
        if raw.get("operator_required") is True:
            owner = RecoveryOwner.OPERATOR
        elif raw.get("recovery_owner") in _ROUTING:
            owner = _ROUTING[str(raw["recovery_owner"])]
        disposition = (
            ErrorDisposition.CALLER_FIX
            if owner is RecoveryOwner.AGENT
            else ErrorDisposition.HUMAN_INTERVENE
            if owner is RecoveryOwner.OPERATOR
            else ErrorDisposition.SYSTEM_RECOVER
        )

    agent = owner is RecoveryOwner.AGENT
    operator = owner is RecoveryOwner.OPERATOR
    unknown = status is EffectStatus.UNKNOWN
    stale = status is EffectStatus.STALE

    field_path = raw.get("field_path", raw.get("path", ()))
    if isinstance(field_path, str):
        field_path = (field_path,)
    if not isinstance(field_path, (tuple, list)):
        field_path = ()

    handoff = raw.get("handoff")
    if not isinstance(handoff, Mapping):
        handoff = {
            key: raw[key]
            for key in ("run_ref", "attempt_ref", "root_session_ref", "fence_ref", "target_ref", "successor_ref")
            if key in raw
        }

    next_action = (
        NextAction.RECONCILE
        if unknown
        else NextAction.REREAD_CURRENT_STATE
        if stale
        else NextAction.CORRECT_INPUT
        if agent
        else NextAction.ESCALATE
        if operator
        else (
            NextAction.REREAD_CURRENT_STATE
            if (raw.get("call_execution") == "not_started" or resolved_phase == "admission")
            else NextAction.RECONCILE
        )
        if status is EffectStatus.REJECTED
        else NextAction.RETRY_SAFE
    )
    if (
        raw.get("next_action") in {item.value for item in NextAction}
        and status not in {
            EffectStatus.UNKNOWN,
            EffectStatus.STALE,
            EffectStatus.REJECTED,
        }
    ):
        next_action = NextAction(str(raw["next_action"]))

    # Legacy correction text is retained only in-process for unmigrated legacy callers;
    # as_agent_envelope() and error-audit/v2 NEVER emit `correction`.
    correction = raw.get("correction") if isinstance(raw.get("correction"), str) else None
    if bridge_unmapped:
        if _is_business_unauthorized_code(code) and (
            correction is None or "reconcile" in correction.lower()
        ):
            correction = (
                "This operation is not authorized for the current root or phase and did not start an effect. "
                "Stop calling it from this root or hand off to an authorized root."
            )
        if status is EffectStatus.NOT_STARTED and agent and (
            correction is None or "unknown" in correction.lower()
        ):
            correction = "Correct the indicated input or binding. This submission did not start an effect."
    elif code in {"provider_auth_revoked", "provider_authentication_required"} and correction is None:
        correction = "Refresh the Provider authentication and rerun the failed operation after the Owner confirms the new credential."
    elif code in {"stage_rejection_limit_reached", "target_rejection_limit_reached"} and correction is None:
        correction = (
            "Consecutive owner rejections reached the configured limit. "
            "Inspect rejection feedback and resume via operator acknowledgement."
        )

    audit_ref = raw.get("audit_ref") if isinstance(raw.get("audit_ref"), str) and raw.get("audit_ref") else new_audit_ref()
    default_retry = (
        status in {EffectStatus.NOT_STARTED, EffectStatus.WAITING}
        and not agent
        and not operator
    )
    retry_allowed = bool(raw.get("retry_allowed", default_retry))
    if status in {
        EffectStatus.REJECTED,
        EffectStatus.UNKNOWN,
        EffectStatus.STALE,
        EffectStatus.CANCELLED,
    } or agent or operator:
        retry_allowed = False

    resolved_reconcile_reader: Mapping[str, Any] | None = None
    if unknown and not external_billable:
        resolved_reconcile_reader = _valid_reconcile_reader(
            reconcile_reader,
            failing_operation_id=operation_id,
        )
        if resolved_reconcile_reader is None:
            rec_op = raw.get("reconciliation_operation_id")
            if (
                isinstance(rec_op, str)
                and rec_op
                and effect_id is not None
                and operation_id != "effects.reconcile"
                and not operation_id.endswith(".reconcile")
                and not (rec_op == "effects.reconcile" and operation_id == "effects.reconcile")
            ):
                rec_args: dict[str, Any] = (
                    {"operation_id": operation_id, "effect_id": effect_id}
                    if rec_op == "effects.reconcile"
                    else {"effect_id": effect_id}
                )
                if operation_id == "human_request.open":
                    pred = raw.get("predecessor_request_ref")
                    if isinstance(pred, str) and pred.strip():
                        rec_args["predecessor_request_ref"] = pred.strip()
                elif operation_id in {"human_guidance.read", "human_guidance.feedback"}:
                    deliv = raw.get("delivery_ref")
                    if isinstance(deliv, str) and deliv.strip():
                        rec_args["delivery_ref"] = deliv.strip()
                resolved_reconcile_reader = {
                    "operation_id": rec_op,
                    "arguments": rec_args,
                }

    message = raw.get("message") if isinstance(raw.get("message"), str) else None
    native_meta = {
        "type": raw.get("native_type") if isinstance(raw.get("native_type"), str) else None,
        "detail_kind": detail_kind,
        "sqlite_ext_code": raw.get("sqlite_ext_code") if type(raw.get("sqlite_ext_code")) is int else None,
        "http_status": raw.get("http_status") if type(raw.get("http_status")) is int else None,
    }

    return ErrorContract(
        code=resolved_code,
        legacy_code=code,
        phase=resolved_phase,
        operation_id=operation_id,
        operation_ref=operation_ref,
        effect_id=effect_id,
        effect_status=status,
        field_path=tuple(field_path),
        handoff=handoff,
        expected=raw.get("expected", raw.get("requirement")),
        actual=raw.get("actual"),
        message=message,
        feedback_stage_agent=agent and bool(raw.get("feedback_stage_agent", True)),
        correction=correction,
        retry_allowed=retry_allowed,
        reconcile_same_effect=(unknown and not external_billable) or bool(raw.get("reconcile_same_effect", False)),
        next_action=next_action,
        resume_required=bool(raw.get("resume_required", bridge_unmapped and unknown and "session" in code)),
        successor_required=bool(raw.get("successor_required", False)),
        operator_required=bool(raw.get("operator_required", operator)),
        recovery_owner=owner,
        recovery_component=str(raw.get("recovery_component") or "semantic_mcp"),
        disposition=disposition,
        impact_scope=str(raw.get("impact_scope") or "operation"),
        resource_key=raw.get("resource_key") if isinstance(raw.get("resource_key"), str) else None,
        reconcile_reader=resolved_reconcile_reader,
        scope_refs=_scope_refs_from_raw(raw),
        native_meta=native_meta,
        external_billable=external_billable,
        bridge_unmapped=bridge_unmapped,
        audit_ref=audit_ref,
        correlation_ref=correlation_ref or (raw.get("correlation_ref") if isinstance(raw.get("correlation_ref"), str) else None),
    )


def error_contract_from_exception(
    error: BaseException,
    *,
    phase: str,
    operation_id: str,
    effect: bool = False,
    operation_ref: str | None = None,
    effect_id: str | None = None,
    correlation_ref: str | None = None,
    details: Mapping[str, Any] | None = None,
    external_billable: bool = False,
) -> ErrorContract:
    """Normalize any boundary exception without exposing its raw message.

    - 5-class core errors route directly to ``error_contract_from_core_error`` (zero heuristics).
    - Legacy coded exceptions route through the thin P2 bridge.
    - Unexpected native Python bugs (e.g. ``AttributeError``) project ``internal.error``
      at the final boundary instead of fabricating dynamic codes from class names.
    """
    if isinstance(error, CORE_ERROR_TYPES):
        return error_contract_from_core_error(
            error,
            phase=phase,
            operation_id=operation_id,
            effect=effect,
            operation_ref=operation_ref,
            effect_id=effect_id,
            correlation_ref=correlation_ref,
            external_billable=external_billable,
        )

    from meta_research.database import core_error_from_sqlite

    sqlite_core = core_error_from_sqlite(error)
    if sqlite_core is not None:
        return error_contract_from_core_error(
            sqlite_core,
            phase=phase,
            operation_id=operation_id,
            effect=effect,
            operation_ref=operation_ref,
            effect_id=effect_id,
            correlation_ref=correlation_ref,
            native_type=type(error).__name__,
            external_billable=external_billable,
        )

    code = getattr(error, "code", None)
    if not isinstance(code, str) or not code:
        # Unexpected native Python bug -> final boundary fallback `internal.error`.
        return error_contract_from_core_error(
            InvariantViolation("internal.error"),
            phase=phase,
            operation_id=operation_id,
            effect=effect,
            operation_ref=operation_ref,
            effect_id=effect_id,
            correlation_ref=correlation_ref,
            native_type=type(error).__name__,
            external_billable=external_billable,
        )

    inherited = getattr(error, "details", None)
    merged: dict[str, Any] = {}
    if isinstance(inherited, Mapping):
        merged.update(inherited)
    if isinstance(details, Mapping):
        merged.update(details)
    merged.setdefault("native_type", type(error).__name__)
    if isinstance(getattr(error, "next_retry_at", None), (int, float)):
        merged.setdefault("next_retry_at", getattr(error, "next_retry_at"))
    return error_contract_from_legacy(
        code,
        merged,
        phase=phase,
        operation_id=operation_id,
        effect=effect,
        operation_ref=operation_ref,
        effect_id=effect_id,
        correlation_ref=correlation_ref,
        external_billable=external_billable,
    )


def validate_effect_transition(
    previous: EffectStatus,
    current: EffectStatus,
    *,
    terminal_evidence: bool = False,
    same_effect: bool = True,
    new_effect: bool = False,
    current_fence: bool = True,
) -> None:
    """Reject unsafe recovery transitions before an adapter attempts a write."""
    if not current_fence:
        raise ValueError("old_fence_write_blocked")
    if previous is EffectStatus.UNKNOWN and current is EffectStatus.APPLIED and not terminal_evidence:
        raise ValueError("unknown_requires_terminal_evidence")
    if previous is EffectStatus.UNKNOWN and current is EffectStatus.NOT_STARTED:
        raise ValueError("unknown_cannot_blind_retry")
    if previous is EffectStatus.UNKNOWN and current in {EffectStatus.APPLIED, EffectStatus.REJECTED, EffectStatus.WAITING} and not same_effect:
        raise ValueError("unknown_requires_same_effect_reconcile")
    if previous is EffectStatus.STALE and current in {EffectStatus.APPLIED, EffectStatus.WAITING}:
        raise ValueError("stale_effect_cannot_write")
    if previous is EffectStatus.REJECTED and current is EffectStatus.NOT_STARTED and not new_effect:
        raise ValueError("agent_correction_requires_new_effect")


__all__ = [
    "DEFAULT_DEEPFETCH_TRANSIENT_RETRY_LIMIT",
    "DEFAULT_REJECTION_LIMIT",
    "DEFAULT_STAGE_TARGET_ROTATION_LIMIT",
    "EffectStatus",
    "ErrorContract",
    "ErrorDisposition",
    "NextAction",
    "PROVIDER_INSUFFICIENT_BALANCE",
    "RecoveryOwner",
    "STABLE_ERROR_CODE_MAP",
    "error_contract_from_core_error",
    "error_contract_from_exception",
    "error_contract_from_legacy",
    "new_audit_ref",
    "validate_effect_transition",
]
