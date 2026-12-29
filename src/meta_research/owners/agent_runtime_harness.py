from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from sqlalchemy import text

from meta_research.bundle_protocol import TargetWorkHandle, projection_plain_value
from meta_research.database import Database
from meta_research.execution_ledgers import (
    find_effective_target_revocation,
    record_technical_retry_attempt,
    target_max_extra_rotations,
)
from meta_research.feed import DurableFeed
from meta_research.error_contract import PROVIDER_INSUFFICIENT_BALANCE, error_contract_from_legacy
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research import target_recovery_model
from meta_research.provider_supervisor import (
    ProviderSupervisorError,
    TypedExecutionFence,
    provider_operation_ref,
)
from meta_research.runtime_protection import (
    RuntimeEffectIdentity,
    record_runtime_boundary,
)
from meta_research.target_raw_output import TargetRawOutputUnavailable
from meta_research.target_run_runtime_contract import (
    TARGET_COMPLETION_BINDING_SCHEMA,
)


_TARGET_ROOT_OBSERVATION_SEQUENCE_BASE = 1_000_000_000
TARGET_ROOT_RECOVERY_PENDING_CODE = "target_root_recovery_pending"
TARGET_ROOT_RECOVERY_READY_CODE = "target_root_recovery_ready"
TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE = "human_request_wait"
_TARGET_ROOT_RETRY_BASE_SECONDS = 1.0
_TARGET_ROOT_RETRY_MAX_SECONDS = 30.0
_TARGET_BALANCE_RETRY_SECONDS = 300.0
_TARGET_AUTH_CIRCUIT_MAX_SECONDS = 3600.0
_AUTH_CIRCUIT_CODES = frozenset(
    {
        PROVIDER_INSUFFICIENT_BALANCE,
        "provider_auth_revoked",
        "provider_authentication_required",
    }
)
_PROVIDER_CEILING_CODES = frozenset(
    {
        "provider_timeout",
        "provider_output_limit",
        "provider_descendant_process",
    }
)
_PROVIDER_CEILING_REASON_CODES = {
    "timeout": "provider_timeout",
    "output_limit": "provider_output_limit",
    "descendant_process": "provider_descendant_process",
}


def target_provider_ceiling_recovery_ref(
    *,
    request_ref: str,
    run_ref: str,
    attempt_ref: str,
    fence_ref: str,
    operation_ref: str,
    failure_code: str,
) -> str:
    """Return the one stable recovery identity for a signed physical ceiling."""

    if failure_code not in _PROVIDER_CEILING_CODES:
        raise AgentRuntimeHarnessError("provider_ceiling_recovery_invalid")
    return "harness_ceiling_recovery_" + canonical_hash(
        {
            "request_ref": request_ref,
            "run_ref": run_ref,
            "attempt_ref": attempt_ref,
            "fence_ref": fence_ref,
            "operation_ref": operation_ref,
            "failure_code": failure_code,
        }
    )


class AgentRuntimeHarnessError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code

    def as_error_contract(self, *, operation_id: str = "agent_runtime.harness"):
        return error_contract_from_legacy(
            self.code,
            phase="harness",
            operation_id=operation_id,
            effect=True,
        )


@dataclass(frozen=True)
class AgentRuntimeHarnessRetry:
    """Durable retry fact derived from one Target root's Owner ledger."""

    request_ref: str
    target_ref: str
    target_run_ref: str
    operation_generation: int
    failure_code: str
    consecutive_failures: int
    failed_at: float
    next_retry_at: float
    circuit_open: bool = False


class AgentRuntimeHarnessRetryLater(AgentRuntimeHarnessError):
    def __init__(self, retry: AgentRuntimeHarnessRetry) -> None:
        super().__init__(retry.failure_code)
        self.retry = retry


@dataclass(frozen=True)
class AgentRuntimeHarnessRun:
    request_ref: str
    idempotency_key: str
    request: dict[str, object]
    request_hash: str
    run_ref: str
    attempt_ref: str
    attempt_generation: int
    root_session_ref: str
    native_session_ref: str | None
    fence_ref: str
    harness_family: str
    model_ref: str
    auth_profile_ref: str
    capability_binding_hash: str
    mcp_binding: dict[str, object] | None
    status: str
    failure_code: str | None
    created_at: float
    updated_at: float


@dataclass(frozen=True)
class AgentRuntimeHarnessOperation:
    operation_ref: str
    run_ref: str
    harness_family: str
    generation: int
    invocation_hash: str
    status: str
    outcome_code: str | None
    reconciliation_generation: int = 0
    model_ref: str | None = None
    frozen_prompt: str | None = None
    delivered_scope_json: str | None = None


@dataclass(frozen=True)
class AgentRuntimeHarnessRecovery:
    """Idempotent result of reopening one terminally failed Target root."""

    run: AgentRuntimeHarnessRun
    reopened: bool
    operation_generation: int
    next_retry_at: float | None = None


@dataclass(frozen=True)
class AgentRuntimeTargetChildSession:
    child_session_ref: str
    target_run_ref: str
    review_kind: str
    harness_operation_ref: str
    parent_root_session_ref: str
    native_parent_session_ref: str | None
    native_child_session_ref: str | None
    spawn_evidence_ref: str | None
    completion_evidence_ref: str | None
    payload_hash: str | None
    status: str


@dataclass(frozen=True)
class AgentRuntimeTargetSuccessorReservation:
    recovery_ref: str
    target_ref: str
    target_run_ref: str
    old_handle_json: str
    old_handle_hash: str
    new_root_session_ref: str
    new_attempt_ref: str
    new_fence_ref: str
    generation: int
    binding_hash: str


@dataclass(frozen=True)
class AgentRuntimeTargetProviderCeilingEvidence:
    """Immutable signed transport ceiling behind one Target successor."""

    recovery_ref: str
    target_ref: str
    target_run_ref: str
    old_root_session_ref: str
    old_attempt_ref: str
    old_fence_ref: str
    failed_operation_ref: str
    failed_operation_generation: int
    invocation_hash: str
    failure_code: str
    transport_receipt: dict[str, object]
    transport_receipt_hash: str
    evidence_ref: str
    evidence_hash: str
    runtime_effects: tuple[RuntimeEffectIdentity, ...]


class TargetProviderCeilingReceiptVerifier(Protocol):
    """Read-only verifier for one exact signed provider spool receipt."""

    def verify_signed_transport_receipt(
        self,
        operation_ref: str,
        receipt: object,
        *,
        owner_invocation_hash: str | None = None,
    ) -> dict[str, object]: ...

    def verify_signed_reboot_recovery(
        self, operation_ref: str, *, owner_invocation_hash: str,
    ) -> dict[str, object]: ...


@dataclass(frozen=True)
class TargetRootObservation:
    event_ref: str
    cursor: str
    operation_ref: str
    operation_generation: int
    sequence: int
    kind: str
    stream: str
    text: str
    recorded_at: float
    redacted: bool
    truncated: bool
    dropped_bytes: int = 0
    dropped_events: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "event_ref": self.event_ref,
            "cursor": self.cursor,
            "operation_ref": self.operation_ref,
            "operation_generation": self.operation_generation,
            "sequence": self.sequence,
            "kind": self.kind,
            "stream": self.stream,
            "text": self.text,
            "recorded_at": self.recorded_at,
            "redacted": self.redacted,
            "truncated": self.truncated,
            "dropped_bytes": self.dropped_bytes,
            "dropped_events": self.dropped_events,
        }


@dataclass(frozen=True)
class TargetRootObservationPage:
    target_ref: str
    target_run_ref: str
    attempt_ref: str
    attempt_generation: int
    root_session_ref: str
    native_session_ref: str | None
    fence_ref: str
    stream_ref: str
    status: str
    items: tuple[TargetRootObservation, ...]
    next_cursor: str | None
    head_cursor: str | None
    has_more: bool
    observation_only: bool = True
    terminal_proof_diagnostic: dict[str, object] | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "target_ref": self.target_ref,
            "target_run_ref": self.target_run_ref,
            "attempt_ref": self.attempt_ref,
            "attempt_generation": self.attempt_generation,
            "root_session_ref": self.root_session_ref,
            "native_session_ref": self.native_session_ref,
            "fence_ref": self.fence_ref,
            "stream_ref": self.stream_ref,
            "status": self.status,
            "items": [item.as_dict() for item in self.items],
            "next_cursor": self.next_cursor,
            "head_cursor": self.head_cursor,
            "has_more": self.has_more,
            "observation_only": self.observation_only,
            **({"terminal_proof_diagnostic": self.terminal_proof_diagnostic}
               if self.terminal_proof_diagnostic is not None else {}),
        }


@dataclass(frozen=True)
class TargetRootCompletionEvidence:
    target_ref: str
    target_run_ref: str
    attempt_ref: str
    attempt_generation: int
    root_session_ref: str
    native_session_ref: str
    fence_ref: str
    operation_ref: str
    operation_generation: int
    evidence_ref: str
    evidence_sequence: int
    observed_at: float
    workspace_ref: str
    final_text: str
    final_text_sha256: str


class AgentRuntimeHarnessInterface(Protocol):
    """AR-owned persistence seam for native Harness Typed Runs."""

    def bind_target_provider_ceiling_receipt_verifier(
        self,
        verifier: TargetProviderCeilingReceiptVerifier,
    ) -> None: ...

    def reserve_admission(
        self,
        *,
        request: dict[str, object],
        idempotency_key: str,
        request_hash: str,
        capability_binding_hash: str,
        authoritative_run_ref: str | None = None,
    ) -> AgentRuntimeHarnessRun: ...

    def activate_admission(
        self,
        *,
        run_ref: str,
        mcp_binding: dict[str, object],
        grant_ref: str,
        server_instance_ref: str,
        token_hash: str,
        scope: dict[str, object],
    ) -> AgentRuntimeHarnessRun: ...

    def fail_admission(
        self, run_ref: str, code: str
    ) -> AgentRuntimeHarnessRetry | None: ...

    def query_run(self, request_ref: str) -> AgentRuntimeHarnessRun | None: ...

    def query_run_by_ref(
        self, run_ref: str
    ) -> AgentRuntimeHarnessRun | None: ...

    def query_target_run_by_ref(
        self, target_run_ref: str
    ) -> AgentRuntimeHarnessRun | None: ...

    def reopen_failed_target_root(
        self, request_ref: str, *, auth_refreshed_at: float | None = None,
    ) -> AgentRuntimeHarnessRecovery: ...

    def reserve_target_successor(
        self,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeHarnessRun: ...

    def query_target_successor_reservation(
        self, target_run_ref: str
    ) -> AgentRuntimeTargetSuccessorReservation | None: ...

    def verify_target_successor_reservation(
        self,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeTargetSuccessorReservation: ...

    def verify_target_successor_reservation_evidence(
        self,
        reservation: AgentRuntimeTargetSuccessorReservation,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeTargetSuccessorReservation: ...

    def verify_target_provider_ceiling_successor(
        self,
        *,
        old_handle: TargetWorkHandle,
    ) -> tuple[
        AgentRuntimeTargetSuccessorReservation,
        AgentRuntimeTargetProviderCeilingEvidence,
    ]: ...

    def verify_target_provider_ceiling_history(
        self,
        *,
        old_handle: TargetWorkHandle,
        reservation: AgentRuntimeTargetSuccessorReservation,
        evidence: AgentRuntimeTargetProviderCeilingEvidence,
    ) -> AgentRuntimeTargetProviderCeilingEvidence: ...

    def query_request(self, run_ref: str) -> dict[str, object]: ...

    def replace_channel(
        self,
        *,
        run_ref: str,
        mcp_binding: dict[str, object],
        grant_ref: str,
        server_instance_ref: str,
        token_hash: str,
        scope: dict[str, object],
    ) -> AgentRuntimeHarnessRun: ...

    def next_operation_generation(self, run_ref: str) -> int: ...

    def latest_operation(
        self, run_ref: str
    ) -> AgentRuntimeHarnessOperation | None: ...

    def prior_target_inputs(self, run_ref: str) -> tuple[str, ...]: ...

    def latest_target_delivered_scope(
        self, run_ref: str
    ) -> tuple[dict[str, object] | None, bool]: ...

    def start_operation(
        self,
        *,
        run_ref: str,
        operation_ref: str,
        generation: int,
        invocation_hash: str,
        resume: bool,
        model_ref: str | None = None,
        frozen_prompt: str | None = None,
        recovery_model_binding: dict[str, object] | None = None,
        invocation_material: dict[str, object] | None = None,
        delivered_scope_json: str | None = None,
    ) -> None: ...

    def resolve_target_retry_model(self, run_ref: str, generation: int) -> dict | None: ...

    def sealed_target_retry_model(self, operation_ref: str) -> dict | None: ...

    def checkpoint_target_root_human_request_session(
        self,
        *,
        operation_ref: str,
        run_ref: str,
        native_session_ref: str,
        transport_receipt: dict[str, object] | None = None,
        delivered_scope_json: str | None = None,
    ) -> AgentRuntimeHarnessRun | None: ...

    def target_root_human_request_continuation_generation(
        self, run_ref: str
    ) -> int | None: ...

    def verify_operation_terminal(self, operation_ref: str) -> None: ...

    def target_run_failed(self, run_ref: str) -> bool: ...

    def target_run_reconcilable(self, run_ref: str) -> bool: ...

    def reconcile_failed_target_operation(
        self, operation_ref: str, transport_receipt: dict[str, object] | None,
    ) -> AgentRuntimeHarnessOperation: ...

    def begin_reconciliation(self, operation_ref: str) -> int: ...

    def reset_native_session_on_resume_rejection(
        self, *, run_ref: str, expected_native_session_ref: str
    ) -> bool: ...

    def record_operation_failure(
        self,
        operation_ref: str,
        code: str,
        *,
        durable_outcome: Literal["terminal", "unknown", "not_started"] | None = None,
        transport_receipt: dict[str, object] | None = None,
        native_session_ref: str | None = None,
        expected_running_run_ref: str | None = None,
        terminal_proof_diagnostic: tuple[str, ...] | None = None,
        runtime_effect: RuntimeEffectIdentity | None = None,
        predecessor_effects: tuple[RuntimeEffectIdentity, ...] = (),
    ) -> AgentRuntimeHarnessRetry | None: ...

    def reserve_provider_ceiling_successor(
        self, request_ref: str
    ) -> AgentRuntimeHarnessRun: ...

    def append_target_root_events(
        self,
        operation_ref: str,
        events: tuple[dict[str, object], ...],
    ) -> None: ...

    def query_target_root_observations(
        self,
        target_ref: str,
        *,
        after_cursor: str | None = None,
        limit: int = 128,
    ) -> TargetRootObservationPage: ...

    def query_target_root_completion_evidence(
        self, target_ref: str
    ) -> TargetRootCompletionEvidence | None: ...

    def verify_target_root_completion_evidence(
        self,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> str: ...

    def complete_operation(
        self,
        *,
        operation_ref: str,
        run_ref: str,
        native_session_ref: str,
        profile: dict[str, object],
        evidence_events: tuple[dict[str, object], ...],
        delivered_scope_json: str | None = None,
    ) -> None: ...

    def query_profile(self, run_ref: str) -> dict[str, object] | None: ...

    def query_profiles(self) -> list[dict[str, object]]: ...

    def query_status_records(
        self,
    ) -> tuple[
        tuple[AgentRuntimeHarnessRun, ...],
        tuple[AgentRuntimeHarnessOperation, ...],
    ]: ...

    def channel_is_current(self, token_hash: str) -> bool: ...

    def reserve_target_child_session(
        self,
        *,
        target_run_ref: str,
        review_kind: str,
    ) -> AgentRuntimeTargetChildSession: ...

    def bind_target_child_session(
        self,
        *,
        harness_operation_ref: str,
        native_parent_session_ref: str,
        native_child_session_ref: str,
        spawn_evidence_ref: str,
        completion_evidence_ref: str,
        payload_hash: str,
    ) -> AgentRuntimeTargetChildSession: ...

    def query_target_child_session(
        self, harness_operation_ref: str
    ) -> AgentRuntimeTargetChildSession | None: ...


class SQLiteAgentRuntimeHarness:
    """Agent Runtime submodule that owns Harness Run/Attempt/Session/Fence facts.

    The root Session identity is embedded in the Run record. There is no
    parallel Harness Session authority, and callers cannot write lifecycle
    tables directly.
    """

    def __init__(self, database: Database, feed: DurableFeed) -> None:
        self._database = database
        self._feed = feed
        self._target_recovery_runtime_identity = None
        self._target_provider_ceiling_receipt_verifier: (
            TargetProviderCeilingReceiptVerifier | None
        ) = None
        self._recover_interrupted_operations()

    def bind_target_recovery_runtime_identity(self, runtime_identity) -> None:
        if not callable(runtime_identity) or (
            self._target_recovery_runtime_identity is not None and self._target_recovery_runtime_identity != runtime_identity
        ):
            raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
        self._target_recovery_runtime_identity = runtime_identity

    def bind_target_provider_ceiling_receipt_verifier(
        self,
        verifier: TargetProviderCeilingReceiptVerifier,
    ) -> None:
        if verifier is None or not callable(
            getattr(verifier, "verify_signed_transport_receipt", None)
        ):
            raise AgentRuntimeHarnessError(
                "provider_ceiling_receipt_verifier_invalid"
            )
        existing = self._target_provider_ceiling_receipt_verifier
        if existing is not None and existing is not verifier:
            raise AgentRuntimeHarnessError(
                "provider_ceiling_receipt_verifier_conflict"
            )
        self._target_provider_ceiling_receipt_verifier = verifier

    def reserve_admission(
        self,
        *,
        request: dict[str, object],
        idempotency_key: str,
        request_hash: str,
        capability_binding_hash: str,
        authoritative_run_ref: str | None = None,
    ) -> AgentRuntimeHarnessRun:
        if (
            canonical_hash(request) != request_hash
            or len(capability_binding_hash) != 64
        ):
            raise AgentRuntimeHarnessError("harness_admission_binding_invalid")
        request_ref = request.get("request_ref")
        harness_family = request.get("harness_family")
        model_ref = request.get("model_ref")
        auth_profile_ref = request.get("auth_profile_ref")
        if not all(
            isinstance(value, str) and value
            for value in (
                request_ref,
                harness_family,
                model_ref,
                auth_profile_ref,
                idempotency_key,
            )
        ):
            raise AgentRuntimeHarnessError("harness_admission_binding_invalid")
        target_ref = request.get("target_ref")
        target_run_ref = request.get("target_run_ref")
        full_conformance_binding = request.get("full_conformance_binding")
        full_conformance_binding_hash = request.get(
            "full_conformance_binding_hash"
        )
        target_scope_binding_hash = request.get("target_scope_binding_hash")
        target_admission = authoritative_run_ref is not None
        if target_admission:
            if (
                not isinstance(target_ref, str)
                or not target_ref
                or not isinstance(target_run_ref, str)
                or target_run_ref != authoritative_run_ref
                or not isinstance(full_conformance_binding, dict)
                or canonical_hash(full_conformance_binding)
                != full_conformance_binding_hash
                or not isinstance(full_conformance_binding_hash, str)
                or len(full_conformance_binding_hash) != 64
                or not isinstance(target_scope_binding_hash, str)
                or len(target_scope_binding_hash) != 64
            ):
                raise AgentRuntimeHarnessError(
                    "target_harness_admission_binding_invalid"
                )
            run_ref = authoritative_run_ref
        else:
            if any(
                value is not None
                for value in (
                    target_ref,
                    target_run_ref,
                    full_conformance_binding,
                    full_conformance_binding_hash,
                    target_scope_binding_hash,
                )
            ):
                raise AgentRuntimeHarnessError(
                    "target_harness_admission_binding_invalid"
                )
            run_ref = new_ref("harness_run")
        attempt_ref = new_ref("harness_attempt")
        root_session_ref = new_ref("harness_session")
        fence_ref = new_ref("harness_fence")
        try:
            TypedExecutionFence(
                run_ref=run_ref,
                attempt_ref=attempt_ref,
                generation=1,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
            ).validate()
        except ProviderSupervisorError as error:
            raise AgentRuntimeHarnessError(
                "harness_execution_fence_invalid"
            ) from error
        now = time.time()
        with self._database.write() as connection:
            if target_admission:
                launch = connection.execute(
                    text(
                        "SELECT target_ref, target_run_ref, status FROM "
                        "ar_target_launches WHERE target_ref = :target_ref"
                    ),
                    {"target_ref": target_ref},
                ).first()
                if launch is None or (
                    launch.target_run_ref != run_ref
                    or launch.status != "admitted"
                    or launch.target_ref != target_ref
                ):
                    raise AgentRuntimeHarnessError(
                        "target_harness_launch_binding_invalid"
                    )
            existing = connection.execute(
                text(
                    "SELECT * FROM "
                    "ar_harness_runs WHERE idempotency_key = :idempotency_key "
                    "OR request_ref = :request_ref"
                ),
                {
                    "idempotency_key": idempotency_key,
                    "request_ref": request_ref,
                },
            ).fetchone()
            if existing is not None:
                if (
                    str(existing.request_hash) != request_hash
                    or str(existing.request_ref) != request_ref
                    or str(existing.idempotency_key) != idempotency_key
                    or str(existing.capability_binding_hash)
                    != capability_binding_hash
                ):
                    raise AgentRuntimeHarnessError("harness_admission_conflict")
                if str(existing.status) == "admitting":
                    connection.execute(
                        text(
                            "UPDATE ar_harness_runs SET failure_code = NULL, "
                            "updated_at = :now WHERE run_ref = :run_ref AND "
                            "status = 'admitting'"
                        ),
                        {"now": now, "run_ref": str(existing.run_ref)},
                    )
                    self._record_owner_change(
                        connection,
                        "agent_runtime.harness_admission_resumed",
                        {
                            "request_ref": str(existing.request_ref),
                            "run_ref": str(existing.run_ref),
                        },
                    )
                    return _run_from_row(existing)
                raise AgentRuntimeHarnessError(
                    "harness_admission_requires_resume"
                )
            connection.execute(
                text(
                    "INSERT INTO ar_harness_runs (request_ref, idempotency_key, "
                    "request_json, request_hash, run_ref, attempt_ref, "
                    "attempt_generation, root_session_ref, native_session_ref, "
                    "fence_ref, harness_family, model_ref, auth_profile_ref, "
                    "capability_binding_hash, mcp_binding_json, "
                    "mcp_binding_hash, status, created_at, updated_at) VALUES "
                    "(:request_ref, :idempotency_key, :request_json, "
                    ":request_hash, :run_ref, :attempt_ref, 1, "
                    ":root_session_ref, NULL, :fence_ref, :harness_family, "
                    ":model_ref, :auth_profile_ref, :capability_binding_hash, "
                    "NULL, NULL, 'admitting', :now, :now)"
                ),
                {
                    "request_ref": request_ref,
                    "idempotency_key": idempotency_key,
                    "request_json": canonical_json(request),
                    "request_hash": request_hash,
                    "run_ref": run_ref,
                    "attempt_ref": attempt_ref,
                    "root_session_ref": root_session_ref,
                    "fence_ref": fence_ref,
                    "harness_family": harness_family,
                    "model_ref": model_ref,
                    "auth_profile_ref": auth_profile_ref,
                    "capability_binding_hash": capability_binding_hash,
                    "now": now,
                },
            )
            if target_admission:
                connection.execute(
                    text(
                        "INSERT INTO ar_target_harness_admissions "
                        "(target_run_ref, target_ref, harness_request_ref, "
                        "harness_family, model_ref, auth_profile_ref, "
                        "full_conformance_binding_json, "
                        "full_conformance_binding_hash, "
                        "target_scope_binding_hash, idempotency_key, "
                        "request_hash, admitted_at) VALUES (:target_run_ref, "
                        ":target_ref, :request_ref, :harness_family, "
                        ":model_ref, :auth_profile_ref, "
                        ":full_conformance_binding_json, "
                        ":full_conformance_binding_hash, "
                        ":target_scope_binding_hash, :idempotency_key, "
                        ":request_hash, :admitted_at)"
                    ),
                    {
                        "target_run_ref": run_ref,
                        "target_ref": target_ref,
                        "request_ref": request_ref,
                        "harness_family": harness_family,
                        "model_ref": model_ref,
                        "auth_profile_ref": auth_profile_ref,
                        "full_conformance_binding_json": canonical_json(
                            full_conformance_binding
                        ),
                        "full_conformance_binding_hash": (
                            full_conformance_binding_hash
                        ),
                        "target_scope_binding_hash": target_scope_binding_hash,
                        "idempotency_key": idempotency_key,
                        "request_hash": request_hash,
                        "admitted_at": now,
                    },
                )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_run_reserved",
                {
                    "request_ref": request_ref,
                    "run_ref": run_ref,
                    "attempt_ref": attempt_ref,
                    "root_session_ref": root_session_ref,
                    "fence_ref": fence_ref,
                    "harness_family": harness_family,
                    "capability_binding_hash": capability_binding_hash,
                },
            )
        reserved = self.query_run(cast(str, request_ref))
        if reserved is None:
            raise AgentRuntimeHarnessError("harness_run_not_found")
        return reserved

    def reserve_target_child_session(
        self,
        *,
        target_run_ref: str,
        review_kind: str,
    ) -> AgentRuntimeTargetChildSession:
        if review_kind not in {"code", "result"}:
            raise AgentRuntimeHarnessError("target_review_kind_invalid")
        now = time.time()
        with self._database.write() as connection:
            run = connection.execute(
                text(
                    "SELECT runs.* FROM ar_harness_runs runs JOIN "
                    "ar_target_harness_admissions targets ON "
                    "targets.target_run_ref = runs.run_ref WHERE runs.run_ref = "
                    ":run_ref"
                ),
                {"run_ref": target_run_ref},
            ).first()
            if run is None or run.status not in {"admitted", "executed"}:
                raise AgentRuntimeHarnessError("target_harness_run_not_resumable")
            generation = int(
                connection.execute(
                    text(
                        "SELECT COALESCE(MAX(generation), 0) + 1 FROM "
                        "ar_harness_provider_operations WHERE run_ref = :run_ref"
                    ),
                    {"run_ref": target_run_ref},
                ).scalar_one()
            )
            operation_ref = provider_operation_ref(
                target_run_ref,
                "harness_turn",
                generation,
            )
            existing = connection.execute(
                text(
                    "SELECT * FROM ar_target_harness_child_sessions WHERE "
                    "harness_operation_ref = :operation_ref"
                ),
                {"operation_ref": operation_ref},
            ).first()
            if existing is None:
                child_session_ref = new_ref("target_review_session")
                connection.execute(
                    text(
                        "INSERT INTO ar_target_harness_child_sessions "
                        "(child_session_ref, target_run_ref, review_kind, "
                        "harness_operation_ref, parent_root_session_ref, "
                        "native_parent_session_ref, native_child_session_ref, "
                        "spawn_evidence_ref, completion_evidence_ref, "
                        "payload_hash, status, reserved_at, bound_at) VALUES "
                        "(:child_session_ref, :target_run_ref, :review_kind, "
                        ":operation_ref, :parent_root_session_ref, NULL, NULL, "
                        "NULL, NULL, NULL, 'reserved', :reserved_at, NULL)"
                    ),
                    {
                        "child_session_ref": child_session_ref,
                        "target_run_ref": target_run_ref,
                        "review_kind": review_kind,
                        "operation_ref": operation_ref,
                        "parent_root_session_ref": run.root_session_ref,
                        "reserved_at": now,
                    },
                )
                self._record_owner_change(
                    connection,
                    "agent_runtime.target_review_session_reserved",
                    {
                        "target_run_ref": target_run_ref,
                        "child_session_ref": child_session_ref,
                        "harness_operation_ref": operation_ref,
                        "review_kind": review_kind,
                    },
                )
            elif existing.review_kind != review_kind:
                raise AgentRuntimeHarnessError("target_review_session_conflict")
        result = self.query_target_child_session(operation_ref)
        if result is None:
            raise AgentRuntimeHarnessError("target_review_session_missing")
        return result

    def bind_target_child_session(
        self,
        *,
        harness_operation_ref: str,
        native_parent_session_ref: str,
        native_child_session_ref: str,
        spawn_evidence_ref: str,
        completion_evidence_ref: str,
        payload_hash: str,
    ) -> AgentRuntimeTargetChildSession:
        if (
            not native_parent_session_ref
            or not native_child_session_ref
            or native_parent_session_ref == native_child_session_ref
            or len(payload_hash) != 64
        ):
            raise AgentRuntimeHarnessError("target_review_session_binding_invalid")
        now = time.time()
        with self._database.write() as connection:
            row = connection.execute(
                text(
                    "SELECT sessions.*, runs.native_session_ref, "
                    "operations.status AS operation_status FROM "
                    "ar_target_harness_child_sessions sessions JOIN "
                    "ar_harness_runs runs ON runs.run_ref = sessions.target_run_ref "
                    "JOIN ar_harness_provider_operations operations ON "
                    "operations.operation_ref = sessions.harness_operation_ref "
                    "WHERE sessions.harness_operation_ref = :operation_ref"
                ),
                {"operation_ref": harness_operation_ref},
            ).first()
            if row is None or (
                row.operation_status != "executed"
                or row.native_session_ref != native_parent_session_ref
            ):
                raise AgentRuntimeHarnessError("target_review_session_binding_invalid")
            evidence = {
                str(value.event_ref)
                for value in connection.execute(
                    text(
                        "SELECT event_ref FROM ar_harness_evidence_events WHERE "
                        "operation_ref = :operation_ref"
                    ),
                    {"operation_ref": harness_operation_ref},
                ).all()
            }
            if {spawn_evidence_ref, completion_evidence_ref} - evidence:
                raise AgentRuntimeHarnessError("target_review_session_binding_invalid")
            if row.status == "bound":
                if (
                    row.native_parent_session_ref != native_parent_session_ref
                    or row.native_child_session_ref != native_child_session_ref
                    or row.spawn_evidence_ref != spawn_evidence_ref
                    or row.completion_evidence_ref != completion_evidence_ref
                    or row.payload_hash != payload_hash
                ):
                    raise AgentRuntimeHarnessError("target_review_session_conflict")
            else:
                transition = connection.execute(
                    text(
                        "UPDATE ar_target_harness_child_sessions SET "
                        "native_parent_session_ref = :native_parent, "
                        "native_child_session_ref = :native_child, "
                        "spawn_evidence_ref = :spawn_ref, "
                        "completion_evidence_ref = :completion_ref, "
                        "payload_hash = :payload_hash, status = 'bound', "
                        "bound_at = :bound_at WHERE harness_operation_ref = "
                        ":operation_ref AND status = 'reserved'"
                    ),
                    {
                        "native_parent": native_parent_session_ref,
                        "native_child": native_child_session_ref,
                        "spawn_ref": spawn_evidence_ref,
                        "completion_ref": completion_evidence_ref,
                        "payload_hash": payload_hash,
                        "bound_at": now,
                        "operation_ref": harness_operation_ref,
                    },
                )
                if transition.rowcount != 1:
                    raise AgentRuntimeHarnessError("target_review_session_conflict")
                self._record_owner_change(
                    connection,
                    "agent_runtime.target_review_session_bound",
                    {
                        "harness_operation_ref": harness_operation_ref,
                        "native_child_session_ref": native_child_session_ref,
                        "spawn_evidence_ref": spawn_evidence_ref,
                        "completion_evidence_ref": completion_evidence_ref,
                    },
                )
        result = self.query_target_child_session(harness_operation_ref)
        if result is None:
            raise AgentRuntimeHarnessError("target_review_session_missing")
        return result

    def query_target_child_session(
        self, harness_operation_ref: str
    ) -> AgentRuntimeTargetChildSession | None:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM ar_target_harness_child_sessions WHERE "
                    "harness_operation_ref = :operation_ref"
                ),
                {"operation_ref": harness_operation_ref},
            ).first()
        if row is None:
            return None
        return AgentRuntimeTargetChildSession(
            child_session_ref=row.child_session_ref,
            target_run_ref=row.target_run_ref,
            review_kind=row.review_kind,
            harness_operation_ref=row.harness_operation_ref,
            parent_root_session_ref=row.parent_root_session_ref,
            native_parent_session_ref=row.native_parent_session_ref,
            native_child_session_ref=row.native_child_session_ref,
            spawn_evidence_ref=row.spawn_evidence_ref,
            completion_evidence_ref=row.completion_evidence_ref,
            payload_hash=row.payload_hash,
            status=row.status,
        )

    def activate_admission(
        self,
        *,
        run_ref: str,
        mcp_binding: dict[str, object],
        grant_ref: str,
        server_instance_ref: str,
        token_hash: str,
        scope: dict[str, object],
    ) -> AgentRuntimeHarnessRun:
        now = time.time()
        binding_json = canonical_json(mcp_binding)
        scope_json = canonical_json(scope)
        with self._database.write() as connection:
            row = connection.execute(
                text("SELECT * FROM ar_harness_runs WHERE run_ref = :run_ref"),
                {"run_ref": run_ref},
            ).fetchone()
            if row is None:
                raise AgentRuntimeHarnessError("harness_run_not_found")
            _validate_channel_material(
                _run_from_row(row),
                mcp_binding=mcp_binding,
                grant_ref=grant_ref,
                server_instance_ref=server_instance_ref,
                token_hash=token_hash,
                scope=scope,
            )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET mcp_binding_json = "
                    ":binding_json, mcp_binding_hash = :binding_hash, "
                    "status = 'admitted', failure_code = CASE WHEN "
                    "failure_code = :recovery_pending THEN :recovery_ready "
                    "ELSE failure_code END, updated_at = :now WHERE run_ref = "
                    ":run_ref AND status = 'admitting'"
                ),
                {
                    "binding_json": binding_json,
                    "binding_hash": canonical_hash(mcp_binding),
                    "recovery_pending": TARGET_ROOT_RECOVERY_PENDING_CODE,
                    "recovery_ready": TARGET_ROOT_RECOVERY_READY_CODE,
                    "now": now,
                    "run_ref": run_ref,
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError("harness_admission_state_conflict")
            self._insert_channel_grant(
                connection,
                run_ref=run_ref,
                grant_ref=grant_ref,
                server_instance_ref=server_instance_ref,
                token_hash=token_hash,
                scope_json=scope_json,
                scope_hash=canonical_hash(scope),
                now=now,
            )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_run_admitted",
                {"run_ref": run_ref, "mcp_binding_hash": canonical_hash(mcp_binding)},
            )
        admitted = self.query_run_by_ref(run_ref)
        if admitted is None:
            raise AgentRuntimeHarnessError("harness_run_not_found")
        return admitted

    def fail_admission(
        self, run_ref: str, code: str
    ) -> AgentRuntimeHarnessRetry | None:
        now = time.time()
        retry: AgentRuntimeHarnessRetry | None = None
        with self._database.fenced_write() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.request_ref, bindings.target_ref FROM "
                    "ar_harness_runs AS runs LEFT JOIN "
                    "ar_target_harness_admissions AS bindings ON "
                    "bindings.target_run_ref = runs.run_ref WHERE "
                    "runs.run_ref = :run_ref"
                ),
                {"run_ref": run_ref},
            ).first()
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET status = 'failed', "
                    "failure_code = :code, updated_at = :now, completed_at = "
                    ":now WHERE run_ref = :run_ref AND status = 'admitting'"
                ),
                {"code": code, "now": now, "run_ref": run_ref},
            )
            if transition.rowcount == 1:
                self._record_owner_change(
                    connection,
                    "agent_runtime.harness_run_failed",
                    {"run_ref": run_ref, "failure_code": code},
                )
                if row is not None and row.target_ref is not None:
                    retry = AgentRuntimeHarnessRetry(
                        request_ref=str(row.request_ref),
                        target_ref=str(row.target_ref),
                        target_run_ref=run_ref,
                        operation_generation=0,
                        failure_code=code,
                        consecutive_failures=1,
                        failed_at=now,
                        next_retry_at=now + _target_root_retry_delay(1),
                    )
        return retry

    def query_run(self, request_ref: str) -> AgentRuntimeHarnessRun | None:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM ar_harness_runs WHERE request_ref = "
                    ":request_ref"
                ),
                {"request_ref": request_ref},
            ).fetchone()
        return None if row is None else _run_from_row(row)

    def query_run_by_ref(
        self, run_ref: str
    ) -> AgentRuntimeHarnessRun | None:
        with self._database.read() as connection:
            row = connection.execute(
                text("SELECT * FROM ar_harness_runs WHERE run_ref = :run_ref"),
                {"run_ref": run_ref},
            ).fetchone()
        return None if row is None else _run_from_row(row)

    def query_target_run_by_ref(
        self, target_run_ref: str
    ) -> AgentRuntimeHarnessRun | None:
        """Read only a Harness Run admitted from an AR Target launch."""

        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, bindings.target_ref AS bound_target_ref, "
                    "bindings.harness_request_ref, "
                    "bindings.full_conformance_binding_json, "
                    "bindings.full_conformance_binding_hash, "
                    "bindings.target_scope_binding_hash, "
                    "launches.target_run_ref AS launch_target_run_ref, "
                    "launches.status AS launch_status FROM ar_harness_runs runs "
                    "JOIN ar_target_harness_admissions bindings ON "
                    "bindings.target_run_ref = runs.run_ref JOIN "
                    "ar_target_launches launches ON launches.target_ref = "
                    "bindings.target_ref WHERE runs.run_ref = :run_ref"
                ),
                {"run_ref": target_run_ref},
            ).first()
        if row is None:
            return None
        run = _run_from_row(row)
        try:
            full_conformance = json.loads(row.full_conformance_binding_json)
        except (TypeError, ValueError) as error:
            raise AgentRuntimeHarnessError(
                "target_harness_admission_integrity_invalid"
            ) from error
        if (
            row.launch_target_run_ref != target_run_ref
            or row.launch_status not in {"admitted", "active", "terminal"}
            or row.harness_request_ref != run.request_ref
            or run.request.get("target_ref") != row.bound_target_ref
            or run.request.get("target_run_ref") != target_run_ref
            or canonical_json(full_conformance)
            != row.full_conformance_binding_json
            or canonical_hash(full_conformance)
            != row.full_conformance_binding_hash
            or run.request.get("full_conformance_binding") != full_conformance
            or run.request.get("full_conformance_binding_hash")
            != row.full_conformance_binding_hash
            or run.request.get("target_scope_binding_hash")
            != row.target_scope_binding_hash
        ):
            raise AgentRuntimeHarnessError(
                "target_harness_admission_integrity_invalid"
            )
        return run

    def reopen_failed_target_root(
        self, request_ref: str, *, auth_refreshed_at: float | None = None,
    ) -> AgentRuntimeHarnessRecovery:
        """Reopen one deterministically drained Target root on its same handle.

        This is deliberately the whole durable recovery decision.  Callers do
        not infer safety from an adapter exception or rotate a root identity.
        The fenced transaction binds the canonical Target admission, launch,
        current handle, root lifecycle, and terminal provider ledger before it
        makes the existing run eligible for one later turn.
        """

        if (
            not isinstance(request_ref, str)
            or not request_ref
            or len(request_ref) > 96
        ):
            raise AgentRuntimeHarnessError("target_root_failure_recovery_invalid")
        now = time.time()
        with self._database.fenced_write() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, bindings.target_ref AS bound_target_ref, "
                    "bindings.harness_request_ref AS bound_request_ref, "
                    "bindings.harness_family AS bound_harness_family, "
                    "bindings.model_ref AS bound_model_ref, "
                    "bindings.auth_profile_ref AS bound_auth_profile_ref, "
                    "bindings.full_conformance_binding_json AS "
                    "bound_full_conformance_json, "
                    "bindings.full_conformance_binding_hash AS "
                    "bound_full_conformance_hash, "
                    "bindings.target_scope_binding_hash AS "
                    "bound_target_scope_hash, bindings.idempotency_key AS "
                    "bound_idempotency_key, bindings.request_hash AS "
                    "bound_request_hash, launches.launch_ref AS bound_launch_ref, "
                    "launches.target_ref AS launch_target_ref, "
                    "launches.target_run_ref AS launch_target_run_ref, "
                    "launches.status AS launch_status FROM ar_harness_runs AS "
                    "runs JOIN ar_target_harness_admissions AS bindings ON "
                    "bindings.target_run_ref = runs.run_ref JOIN "
                    "ar_target_launches AS launches ON launches.target_ref = "
                    "bindings.target_ref WHERE runs.request_ref = :request_ref"
                ),
                {"request_ref": request_ref},
            ).first()
            if row is None:
                raise AgentRuntimeHarnessError("target_harness_run_not_found")
            run = _run_from_row(row)
            _validate_target_root_recovery_admission(row, run)

            operation_summary = connection.execute(
                text(
                    "SELECT COUNT(*) AS operation_count, "
                    "COALESCE(SUM(CASE WHEN status IN ('executed', 'failed') "
                    "AND completed_at IS NOT NULL THEN 0 ELSE 1 END), 0) AS "
                    "unsafe_count, COALESCE(MIN(generation), 0) AS "
                    "minimum_generation, COALESCE(MAX(generation), 0) AS "
                    "maximum_generation FROM ar_harness_provider_operations "
                    "WHERE run_ref = :run_ref"
                ),
                {"run_ref": run.run_ref},
            ).one()
            latest_operation = connection.execute(
                text(
                    "SELECT operation_ref, invocation_hash, generation, status, outcome_code, "
                    "completed_at FROM ar_harness_provider_operations WHERE "
                    "run_ref = :run_ref ORDER BY generation DESC LIMIT 1"
                ),
                {"run_ref": run.run_ref},
            ).first()
            operation_count = int(operation_summary.operation_count)
            if (
                int(operation_summary.unsafe_count) != 0
                or int(operation_summary.minimum_generation)
                != (0 if operation_count == 0 else 1)
                or int(operation_summary.maximum_generation) != operation_count
                or (operation_count == 0) != (latest_operation is None)
            ):
                raise AgentRuntimeHarnessError(
                    "target_root_failure_recovery_unsafe"
                )

            frontier = connection.execute(
                text(
                    "SELECT * FROM ar_target_frontier_entries WHERE target_ref "
                    "= :target_ref"
                ),
                {"target_ref": str(row.bound_target_ref)},
            ).first()
            lifecycle = connection.execute(
                text(
                    "SELECT * FROM ar_target_root_lifecycles WHERE target_ref "
                    "= :target_ref"
                ),
                {"target_ref": str(row.bound_target_ref)},
            ).first()
            _validate_target_root_recovery_scope(
                row,
                run,
                operation_count=operation_count,
                latest_operation=latest_operation,
                frontier=frontier,
                lifecycle=lifecycle,
            )

            if latest_operation is not None:
                self._verify_target_failure_recovery_proof(row, run, latest_operation)

            reopened_status = _target_root_reopened_status(
                run, operation_count=operation_count
            )
            replay_statuses = (
                {"admitting", "admitted"}
                if operation_count == 0
                else {reopened_status}
            )
            if (
                run.failure_code == TARGET_ROOT_RECOVERY_PENDING_CODE
                and run.status in replay_statuses
            ):
                _validate_pending_target_root_recovery(
                    connection,
                    run,
                    operation_count=operation_count,
                    latest_operation=latest_operation,
                )
                retry = _target_root_retry(
                    connection,
                    row=row,
                    run=run,
                    operation_count=operation_count,
                    latest_operation=latest_operation,
                    anchor_at=run.updated_at,
                )
                auth_unlatched = (
                    auth_refreshed_at is not None
                    and retry.failure_code in _AUTH_CIRCUIT_CODES
                    and auth_refreshed_at > retry.failed_at
                )
                if now < retry.next_retry_at and not auth_unlatched:
                    raise AgentRuntimeHarnessRetryLater(retry)
                lease = connection.execute(
                    text(
                        "UPDATE ar_harness_runs SET updated_at = :now WHERE "
                        "request_ref = :request_ref AND run_ref = :run_ref AND "
                        "attempt_ref = :attempt_ref AND root_session_ref = "
                        ":root_session_ref AND fence_ref = :fence_ref AND "
                        "status = :status AND failure_code = :marker AND "
                        "updated_at = :expected_updated_at"
                    ),
                    {
                        "now": now,
                        "request_ref": request_ref,
                        "run_ref": run.run_ref,
                        "attempt_ref": run.attempt_ref,
                        "root_session_ref": run.root_session_ref,
                        "fence_ref": run.fence_ref,
                        "status": run.status,
                        "marker": TARGET_ROOT_RECOVERY_PENDING_CODE,
                        "expected_updated_at": run.updated_at,
                    },
                )
                if lease.rowcount != 1:
                    raise AgentRuntimeHarnessError(
                        "target_root_failure_recovery_conflict"
                    )
                leased_row = connection.execute(
                    text(
                        "SELECT * FROM ar_harness_runs WHERE request_ref = "
                        ":request_ref"
                    ),
                    {"request_ref": request_ref},
                ).one()
                return AgentRuntimeHarnessRecovery(
                    run=_run_from_row(leased_row),
                    reopened=False,
                    operation_generation=(
                        0
                        if latest_operation is None
                        else int(latest_operation.generation)
                    ),
                    next_retry_at=(
                        now
                        + _target_root_retry_delay(
                            retry.consecutive_failures,
                            failure_code=retry.failure_code,
                        )
                    ),
                )
            if (
                run.failure_code == TARGET_ROOT_RECOVERY_READY_CODE
                and run.status in replay_statuses
            ):
                return AgentRuntimeHarnessRecovery(
                    run=run,
                    reopened=False,
                    operation_generation=(
                        0
                        if latest_operation is None
                        else int(latest_operation.generation)
                    ),
                )
            if (
                run.status != "failed"
                or row.completed_at is None
                or not isinstance(run.failure_code, str)
                or not run.failure_code
                or (
                    latest_operation is not None
                    and (
                        str(latest_operation.status) != "failed"
                        or latest_operation.completed_at is None
                        or not isinstance(latest_operation.outcome_code, str)
                        or not latest_operation.outcome_code
                        or str(latest_operation.outcome_code) != run.failure_code
                        or float(latest_operation.completed_at)
                        != float(row.completed_at)
                    )
                )
            ):
                code = (
                    "target_root_failure_recovery_not_required"
                    if run.status != "failed"
                    else "target_root_failure_recovery_unsafe"
                )
                raise AgentRuntimeHarnessError(code)

            retry = _target_root_retry(
                connection,
                row=row,
                run=run,
                operation_count=operation_count,
                latest_operation=latest_operation,
                anchor_at=float(row.completed_at),
            )
            auth_unlatched = (
                auth_refreshed_at is not None
                and retry.failure_code in _AUTH_CIRCUIT_CODES
                and auth_refreshed_at > retry.failed_at
            )
            if now < retry.next_retry_at and not auth_unlatched:
                raise AgentRuntimeHarnessRetryLater(retry)

            connection.execute(
                text(
                    "UPDATE ar_mcp_channel_grants SET status = 'revoked', "
                    "revoked_at = :now WHERE run_ref = :run_ref AND status = "
                    "'current'"
                ),
                {"now": now, "run_ref": run.run_ref},
            )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET status = :status, failure_code "
                    "= :marker, completed_at = NULL, updated_at = :now WHERE "
                    "request_ref = :request_ref AND run_ref = :run_ref AND "
                    "attempt_ref = :attempt_ref AND root_session_ref = "
                    ":root_session_ref AND fence_ref = :fence_ref AND status = "
                    "'failed'"
                ),
                {
                    "status": reopened_status,
                    "marker": TARGET_ROOT_RECOVERY_PENDING_CODE,
                    "now": now,
                    "request_ref": request_ref,
                    "run_ref": run.run_ref,
                    "attempt_ref": run.attempt_ref,
                    "root_session_ref": run.root_session_ref,
                    "fence_ref": run.fence_ref,
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "target_root_failure_recovery_conflict"
                )
            self._record_owner_change(
                connection,
                "agent_runtime.target_root_failure_recovered",
                {
                    "target_ref": str(row.bound_target_ref),
                    "target_run_ref": run.run_ref,
                    "harness_request_ref": request_ref,
                    "root_session_ref": run.root_session_ref,
                    "attempt_ref": run.attempt_ref,
                    "fence_ref": run.fence_ref,
                    "operation_ref": (
                        None
                        if latest_operation is None
                        else str(latest_operation.operation_ref)
                    ),
                    "operation_generation": (
                        0
                        if latest_operation is None
                        else int(latest_operation.generation)
                    ),
                    "failure_code": retry.failure_code,
                    "consecutive_failures": retry.consecutive_failures,
                    "reopened_status": reopened_status,
                },
            )
            reopened_row = connection.execute(
                text(
                    "SELECT * FROM ar_harness_runs WHERE request_ref = "
                    ":request_ref"
                ),
                {"request_ref": request_ref},
            ).one()
            return AgentRuntimeHarnessRecovery(
                run=_run_from_row(reopened_row),
                reopened=True,
                operation_generation=(
                    0
                    if latest_operation is None
                    else int(latest_operation.generation)
                ),
                next_retry_at=now + (retry.next_retry_at - retry.failed_at),
            )

    def reserve_target_successor(
        self,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeHarnessRun:
        try:
            return self._reserve_target_successor_tx(
                old_handle=old_handle, recovery_ref=recovery_ref
            )
        except AgentRuntimeHarnessError as error:
            if str(error) == "target_rotation_limit_exhausted":
                now = time.time()
                max_rot = target_max_extra_rotations()
                with self._database.fenced_write() as connection:
                    record_technical_retry_attempt(
                        connection,
                        ledger_key=f"target_rotation:{old_handle.target_ref}:{old_handle.target_run_ref}",
                        ledger_kind="target_rotation",
                        scope_kind="target",
                        scope_ref=old_handle.target_ref,
                        max_retries=max_rot,
                        error_code="target_rotation_limit_exhausted",
                        base_delay_seconds=0.0,
                        block_scope_kind="target",
                        block_run_ref=old_handle.target_run_ref,
                        block_target_ref=old_handle.target_ref,
                        block_reason="target_rotation_limit_exhausted",
                        block_allowed_actions=("reset_retry_budget",),
                        block_summary=f"Target {old_handle.target_ref} exhausted {max_rot} technical rotations.",
                        block_summary_zh=f"子课题工位 {old_handle.target_ref} 技术/崩溃轮换已耗尽（上限 {max_rot} 次）。",
                        block_action_hint_zh="确认环境或上游限制恢复后，点击重置轮换预算继续执行。",
                        now=now,
                    )
            raise

    def _reserve_target_successor_tx(
        self,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeHarnessRun:
        """Fence one failed Target root and reserve its exact successor.

        The existing Harness Run remains the sole Run identity.  This rotates
        only its Session/Attempt/Fence generation, revokes the old durable MCP
        grant, and leaves the successor in ``admitting`` until the Harness
        runtime issues a fresh scoped channel.  AR's Target frontier remains
        on the old handle until its later recovery CAS.
        """

        if type(old_handle) is not TargetWorkHandle or (
            not isinstance(recovery_ref, str) or not recovery_ref
        ):
            raise AgentRuntimeHarnessError("target_harness_recovery_invalid")
        target_run_ref = old_handle.target_run_ref
        old_handle_value = projection_plain_value(old_handle)
        old_handle_json = canonical_json(old_handle_value)
        old_handle_hash = canonical_hash(old_handle_value)
        now = time.time()
        with self._database.fenced_write() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, bindings.target_ref AS bound_target_ref "
                    "FROM ar_harness_runs runs JOIN "
                    "ar_target_harness_admissions bindings ON "
                    "bindings.target_run_ref = runs.run_ref WHERE "
                    "runs.run_ref = :run_ref"
                ),
                {"run_ref": target_run_ref},
            ).first()
            frontier = connection.execute(
                text(
                    "SELECT state_revision, state, current_handle_json, "
                    "current_handle_hash, terminal_fact_ref, "
                    "currentness_known, current FROM "
                    "ar_target_frontier_entries WHERE target_ref = :target_ref"
                ),
                {"target_ref": None if row is None else row.bound_target_ref},
            ).first()
            if (
                row is None
                or frontier is None
                or frontier.state != "running"
                or frontier.terminal_fact_ref is not None
                or bool(frontier.currentness_known) is not True
                or bool(frontier.current) is not True
            ):
                raise AgentRuntimeHarnessError(
                    "target_harness_recovery_invalid"
                )
            try:
                frontier_handle_value = json.loads(frontier.current_handle_json)
            except (TypeError, ValueError) as error:
                raise AgentRuntimeHarnessError(
                    "target_harness_recovery_invalid"
                ) from error
            if (
                frontier.current_handle_json != old_handle_json
                or frontier.current_handle_hash != old_handle_hash
                or canonical_hash(frontier_handle_value) != old_handle_hash
            ):
                raise AgentRuntimeHarnessError("target_harness_recovery_stale")
            expected_identity = (
                target_run_ref,
                old_handle.root_session_ref,
                old_handle.execution_attempt_ref,
                old_handle.execution_fence_ref,
            )
            current_identity = (
                row.run_ref,
                row.root_session_ref,
                row.attempt_ref,
                row.fence_ref,
            )
            if current_identity != expected_identity:
                reservation = _target_successor_reservation_from_row(row)
                if reservation is not None and _reservation_matches(
                    reservation,
                    old_handle=old_handle,
                    recovery_ref=recovery_ref,
                    target_ref=str(row.bound_target_ref),
                ):
                    return _run_from_row(row)
                raise AgentRuntimeHarnessError(
                    "target_harness_recovery_conflict"
                )
            revocation = find_effective_target_revocation(
                connection,
                target_ref=str(row.bound_target_ref),
                target_run_ref=target_run_ref,
            )
            if revocation is not None:
                raise AgentRuntimeHarnessError("target_admission_blocked_by_goal")
            ceiling_operation = (
                connection.execute(
                    text(
                        "SELECT operation_ref, generation, status, "
                        "outcome_code FROM "
                        "ar_harness_provider_operations WHERE run_ref = "
                        ":run_ref ORDER BY generation DESC LIMIT 1"
                    ),
                    {"run_ref": target_run_ref},
                ).first()
                if row.status == "running"
                else None
            )
            ceiling_waiting = (
                row.status == "running"
                and row.failure_code in _PROVIDER_CEILING_CODES
                and ceiling_operation is not None
                and ceiling_operation.status == "failed"
                and ceiling_operation.outcome_code == row.failure_code
            )
            if ceiling_waiting:
                expected_recovery_ref = target_provider_ceiling_recovery_ref(
                    request_ref=str(row.request_ref),
                    run_ref=str(row.run_ref),
                    attempt_ref=str(row.attempt_ref),
                    fence_ref=str(row.fence_ref),
                    operation_ref=str(ceiling_operation.operation_ref),
                    failure_code=str(row.failure_code),
                )
                evidence = self._query_target_provider_ceiling_evidence(
                    expected_recovery_ref
                )
                if (
                    recovery_ref != expected_recovery_ref
                    or evidence is None
                    or evidence.failed_operation_ref
                    != str(ceiling_operation.operation_ref)
                    or evidence.failed_operation_generation
                    != int(ceiling_operation.generation)
                    or evidence.failure_code != row.failure_code
                    or evidence.old_root_session_ref != row.root_session_ref
                    or evidence.old_attempt_ref != row.attempt_ref
                    or evidence.old_fence_ref != row.fence_ref
                ):
                    raise AgentRuntimeHarnessError(
                        "provider_ceiling_recovery_evidence_invalid"
                    )
            if (
                row.status not in {"admitted", "executed", "failed"}
                and not ceiling_waiting
            ):
                raise AgentRuntimeHarnessError(
                    "target_harness_recovery_state_invalid"
                )
            latest_operation = self.latest_operation(target_run_ref)
            retained_profile = None
            if latest_operation is not None:
                # Rotation is not a way around the same terminal prerequisite
                # enforced by retry and by the next operation's start gate.
                self.verify_operation_terminal(latest_operation.operation_ref)
                prior_profile = _profile_from_row(row) or {}
                expected_preparation = {
                    "provider_operation_ref": latest_operation.operation_ref,
                    "run_ref": target_run_ref, "attempt_ref": str(row.attempt_ref),
                    "root_session_ref": str(row.root_session_ref), "fence_ref": str(row.fence_ref),
                    "failure_code": latest_operation.outcome_code,
                }
                preparation = [fact for fact in prior_profile.get("provider_preparation_failures", [])
                               if isinstance(fact, dict) and fact.get("provider_operation_ref")
                               == latest_operation.operation_ref]
                if preparation == [expected_preparation]:
                    # Keep only this unissued operation's fact, not the old
                    # capability profile. Its identity is verified against the
                    # existing successor reservation on the next start.
                    retained_profile = {
                        "schema_ref": "meta-research/harness-failed-transport-profile/v1",
                        "harness_family": str(row.harness_family), "run_ref": target_run_ref,
                        "provider_preparation_failures": preparation,
                        "provider_transport_receipts": [],
                    }
                else:
                    receipts = [receipt for receipt in prior_profile.get("provider_transport_receipts", [])
                                if isinstance(receipt, dict) and receipt.get("provider_operation_ref")
                                == latest_operation.operation_ref]
                    if len(receipts) != 1:
                        raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
                    retained_profile = {
                        "schema_ref": "meta-research/harness-failed-transport-profile/v1",
                        "harness_family": str(row.harness_family), "run_ref": target_run_ref,
                        "provider_transport_receipts": receipts,
                    }
            allowed, exhausted, _ = record_technical_retry_attempt(
                connection,
                ledger_key=f"target_rotation:{row.bound_target_ref}:{target_run_ref}",
                ledger_kind="target_rotation",
                scope_kind="target",
                scope_ref=str(row.bound_target_ref),
                max_retries=target_max_extra_rotations(),
                error_code=str(row.failure_code or "target_rotation"),
                base_delay_seconds=0.0,
                now=now,
            )
            if not allowed or exhausted:
                raise AgentRuntimeHarnessError("target_rotation_limit_exhausted")
            generation = int(row.attempt_generation) + 1
            attempt_ref = new_ref("harness_attempt")
            root_session_ref = new_ref("harness_session")
            fence_ref = new_ref("harness_fence")
            try:
                TypedExecutionFence(
                    run_ref=target_run_ref,
                    attempt_ref=attempt_ref,
                    generation=generation,
                    root_session_ref=root_session_ref,
                    fence_ref=fence_ref,
                ).validate()
            except ProviderSupervisorError as error:
                raise AgentRuntimeHarnessError(
                    "harness_execution_fence_invalid"
                ) from error
            recovery_binding = {
                "recovery_ref": recovery_ref,
                "target_ref": str(row.bound_target_ref),
                "target_run_ref": target_run_ref,
                "old_handle_hash": old_handle_hash,
                "new_root_session_ref": root_session_ref,
                "new_attempt_ref": attempt_ref,
                "new_fence_ref": fence_ref,
                "generation": generation,
            }
            recovery_binding_hash = canonical_hash(recovery_binding)
            connection.execute(
                text(
                    "UPDATE ar_mcp_channel_grants SET status = 'revoked', "
                    "revoked_at = :now WHERE run_ref = :run_ref AND status = "
                    "'current'"
                ),
                {"now": now, "run_ref": target_run_ref},
            )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET attempt_ref = :attempt_ref, "
                    "attempt_generation = :generation, root_session_ref = "
                    ":root_session_ref, native_session_ref = NULL, fence_ref = "
                    ":fence_ref, mcp_binding_json = NULL, mcp_binding_hash = "
                    "NULL, profile_json = :retained_profile, profile_hash = :retained_hash, status = "
                    "'admitting', failure_code = :recovery_pending, "
                    "pending_recovery_ref = :recovery_ref, "
                    "pending_recovery_old_handle_json = :old_handle_json, "
                    "pending_recovery_old_handle_hash = :old_handle_hash, "
                    "pending_recovery_generation = :generation, "
                    "pending_recovery_binding_hash = :recovery_binding_hash, "
                    "completed_at = NULL, updated_at = :now WHERE run_ref = "
                    ":run_ref AND attempt_ref = :expected_attempt_ref AND "
                    "fence_ref = :expected_fence_ref AND status = "
                    ":expected_status AND ((failure_code IS NULL AND "
                    ":expected_failure_code IS NULL) OR failure_code = "
                    ":expected_failure_code)"
                ),
                {
                    "attempt_ref": attempt_ref,
                    "retained_profile": None if retained_profile is None else canonical_json(retained_profile),
                    "retained_hash": None if retained_profile is None else canonical_hash(retained_profile),
                    "generation": generation,
                    "root_session_ref": root_session_ref,
                    "fence_ref": fence_ref,
                    "recovery_ref": recovery_ref,
                    "old_handle_json": old_handle_json,
                    "old_handle_hash": old_handle_hash,
                    "recovery_binding_hash": recovery_binding_hash,
                    "recovery_pending": TARGET_ROOT_RECOVERY_PENDING_CODE,
                    "now": now,
                    "run_ref": target_run_ref,
                    "expected_attempt_ref": old_handle.execution_attempt_ref,
                    "expected_fence_ref": old_handle.execution_fence_ref,
                    "expected_status": str(row.status),
                    "expected_failure_code": row.failure_code,
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "target_harness_recovery_conflict"
                )
            if ceiling_waiting:
                assert ceiling_operation is not None
                reservation = AgentRuntimeTargetSuccessorReservation(
                    recovery_ref=recovery_ref,
                    target_ref=str(row.bound_target_ref),
                    target_run_ref=target_run_ref,
                    old_handle_json=old_handle_json,
                    old_handle_hash=old_handle_hash,
                    new_root_session_ref=root_session_ref,
                    new_attempt_ref=attempt_ref,
                    new_fence_ref=fence_ref,
                    generation=generation,
                    binding_hash=recovery_binding_hash,
                )
                reservation_sequence = int(
                    connection.execute(
                        text(
                            "SELECT COALESCE(MAX(sequence), 0) + 1 FROM "
                            "ar_harness_evidence_events WHERE operation_ref = "
                            ":operation_ref"
                        ),
                        {
                            "operation_ref": str(
                                ceiling_operation.operation_ref
                            )
                        },
                    ).scalar_one()
                )
                reservation_event = _target_successor_reservation_event(
                    reservation=reservation,
                    failed_operation_ref=str(
                        ceiling_operation.operation_ref
                    ),
                    failure_code=str(row.failure_code),
                    old_frontier_state_revision=int(frontier.state_revision),
                    sequence=reservation_sequence,
                )
                connection.execute(
                    text(
                        "INSERT INTO ar_harness_evidence_events (event_ref, "
                        "operation_ref, sequence, summary_json, summary_hash, "
                        "recorded_at) VALUES (:event_ref, :operation_ref, "
                        ":sequence, :summary_json, :summary_hash, :recorded_at)"
                    ),
                    {
                        "event_ref": reservation_event["event_ref"],
                        "operation_ref": str(
                            ceiling_operation.operation_ref
                        ),
                        "sequence": reservation_sequence,
                        "summary_json": canonical_json(reservation_event),
                        "summary_hash": canonical_hash(reservation_event),
                        "recorded_at": now,
                    },
                )
            self._record_owner_change(
                connection,
                "agent_runtime.target_harness_successor_reserved",
                {
                    "target_ref": row.bound_target_ref,
                    "target_run_ref": target_run_ref,
                    "attempt_generation": generation,
                    "old_attempt_ref": old_handle.execution_attempt_ref,
                    "new_attempt_ref": attempt_ref,
                    "recovery_ref": recovery_ref,
                },
            )
        successor = self.query_target_run_by_ref(target_run_ref)
        if successor is None:
            raise AgentRuntimeHarnessError("target_harness_run_not_found")
        return successor

    def query_target_successor_reservation(
        self, target_run_ref: str
    ) -> AgentRuntimeTargetSuccessorReservation | None:
        if not isinstance(target_run_ref, str) or not target_run_ref:
            raise AgentRuntimeHarnessError("target_harness_recovery_invalid")
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, bindings.target_ref AS bound_target_ref "
                    "FROM ar_harness_runs AS runs JOIN "
                    "ar_target_harness_admissions AS bindings ON "
                    "bindings.target_run_ref = runs.run_ref WHERE runs.run_ref "
                    "= :run_ref"
                ),
                {"run_ref": target_run_ref},
            ).first()
        if row is None:
            return None
        return _target_successor_reservation_from_row(row)

    def verify_target_successor_reservation(
        self,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeTargetSuccessorReservation:
        if type(old_handle) is not TargetWorkHandle:
            raise AgentRuntimeHarnessError("target_harness_recovery_invalid")
        reservation = self.query_target_successor_reservation(
            old_handle.target_run_ref
        )
        if reservation is None or not _reservation_matches(
            reservation,
            old_handle=old_handle,
            recovery_ref=recovery_ref,
            target_ref=old_handle.target_ref,
        ):
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        return reservation

    def verify_target_successor_reservation_evidence(
        self,
        reservation: AgentRuntimeTargetSuccessorReservation,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeTargetSuccessorReservation:
        """Verify one immutable reservation projection accepted at AR CAS."""

        if type(reservation) is not AgentRuntimeTargetSuccessorReservation or (
            not _reservation_matches(
                reservation,
                old_handle=old_handle,
                recovery_ref=recovery_ref,
                target_ref=old_handle.target_ref,
            )
            or reservation.generation < 2
        ):
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        binding = {
            "recovery_ref": reservation.recovery_ref,
            "target_ref": reservation.target_ref,
            "target_run_ref": reservation.target_run_ref,
            "old_handle_hash": reservation.old_handle_hash,
            "new_root_session_ref": reservation.new_root_session_ref,
            "new_attempt_ref": reservation.new_attempt_ref,
            "new_fence_ref": reservation.new_fence_ref,
            "generation": reservation.generation,
        }
        if canonical_hash(binding) != reservation.binding_hash:
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        return reservation

    def _verify_target_provider_successor_reservation_evidence(
        self,
        reservation: AgentRuntimeTargetSuccessorReservation,
        *,
        old_handle: TargetWorkHandle,
        recovery_ref: str,
    ) -> AgentRuntimeTargetSuccessorReservation:
        """Re-open the provider-ceiling issuer event and signed operation."""

        self.verify_target_successor_reservation_evidence(
            reservation,
            old_handle=old_handle,
            recovery_ref=recovery_ref,
        )
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT events.event_ref, events.sequence, "
                    "events.summary_json, events.summary_hash, "
                    "operations.operation_ref, operations.run_ref, "
                    "operations.generation AS operation_generation, "
                    "operations.status AS operation_status, operations.invocation_hash AS operation_invocation_hash, "
                    "operations.outcome_code, runs.request_ref, "
                    "admissions.target_ref FROM ar_harness_evidence_events "
                    "AS events JOIN ar_harness_provider_operations AS "
                    "operations ON operations.operation_ref = "
                    "events.operation_ref JOIN ar_harness_runs AS runs ON "
                    "runs.run_ref = operations.run_ref JOIN "
                    "ar_target_harness_admissions AS admissions ON "
                    "admissions.target_run_ref = runs.run_ref WHERE "
                    "json_extract(events.summary_json, "
                    "'$.target_successor_reservation.recovery_ref') = "
                    ":recovery_ref"
                ),
                {"recovery_ref": recovery_ref},
            ).all()
        if len(rows) != 1:
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        row = rows[0]
        try:
            event = json.loads(str(row.summary_json))
            value = event["target_successor_reservation"]
            stored_value = value["successor_reservation"]
            stored = AgentRuntimeTargetSuccessorReservation(
                recovery_ref=stored_value["recovery_ref"],
                target_ref=stored_value["target_ref"],
                target_run_ref=stored_value["target_run_ref"],
                old_handle_json=stored_value["old_handle_json"],
                old_handle_hash=stored_value["old_handle_hash"],
                new_root_session_ref=stored_value["new_root_session_ref"],
                new_attempt_ref=stored_value["new_attempt_ref"],
                new_fence_ref=stored_value["new_fence_ref"],
                generation=stored_value["generation"],
                binding_hash=stored_value["binding_hash"],
            )
            rebuilt = _target_successor_reservation_event(
                reservation=stored,
                failed_operation_ref=value["failed_operation_ref"],
                failure_code=value["failure_code"],
                old_frontier_state_revision=value[
                    "old_frontier_state_revision"
                ],
                sequence=int(row.sequence),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            ) from error
        if (
            not isinstance(event, dict)
            or not isinstance(value, dict)
            or not isinstance(stored_value, dict)
            or stored != reservation
            or canonical_json(event) != str(row.summary_json)
            or canonical_hash(event) != str(row.summary_hash)
            or rebuilt != event
            or rebuilt["event_ref"] != str(row.event_ref)
            or row.operation_ref != value["failed_operation_ref"]
            or row.run_ref != reservation.target_run_ref
            or row.target_ref != reservation.target_ref
            or row.operation_status != "failed"
            or row.outcome_code != value["failure_code"]
            or target_provider_ceiling_recovery_ref(
                request_ref=str(row.request_ref),
                run_ref=reservation.target_run_ref,
                attempt_ref=old_handle.execution_attempt_ref,
                fence_ref=old_handle.execution_fence_ref,
                operation_ref=str(row.operation_ref),
                failure_code=str(row.outcome_code),
            )
            != recovery_ref
        ):
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        ceiling = self._query_target_provider_ceiling_evidence(recovery_ref)
        if (
            ceiling is None
            or ceiling.failed_operation_ref != row.operation_ref
            or ceiling.failed_operation_generation
            != int(row.operation_generation)
            or ceiling.failure_code != row.outcome_code
            or ceiling.old_root_session_ref != old_handle.root_session_ref
            or ceiling.old_attempt_ref != old_handle.execution_attempt_ref
            or ceiling.old_fence_ref != old_handle.execution_fence_ref
        ):
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        return reservation

    def verify_target_provider_ceiling_successor(
        self,
        *,
        old_handle: TargetWorkHandle,
    ) -> tuple[
        AgentRuntimeTargetSuccessorReservation,
        AgentRuntimeTargetProviderCeilingEvidence,
    ]:
        """Re-open the exact signed ceiling before AR may replace its handle."""

        if type(old_handle) is not TargetWorkHandle:
            raise AgentRuntimeHarnessError("provider_ceiling_recovery_invalid")
        reservation = self.query_target_successor_reservation(
            old_handle.target_run_ref
        )
        if reservation is None:
            raise AgentRuntimeHarnessError(
                "target_harness_recovery_reservation_invalid"
            )
        self._verify_target_provider_successor_reservation_evidence(
            reservation,
            old_handle=old_handle,
            recovery_ref=reservation.recovery_ref,
        )
        evidence = self._query_target_provider_ceiling_evidence(
            reservation.recovery_ref
        )
        run = self.query_target_run_by_ref(old_handle.target_run_ref)
        if (
            evidence is None
            or run is None
            or evidence.target_ref != old_handle.target_ref
            or evidence.target_run_ref != old_handle.target_run_ref
            or evidence.old_root_session_ref != old_handle.root_session_ref
            or evidence.old_attempt_ref
            != old_handle.execution_attempt_ref
            or evidence.old_fence_ref != old_handle.execution_fence_ref
            or (
                run.root_session_ref,
                run.attempt_ref,
                run.fence_ref,
            )
            != (
                reservation.new_root_session_ref,
                reservation.new_attempt_ref,
                reservation.new_fence_ref,
            )
            or run.status not in {"admitting", "admitted"}
            or run.failure_code
            not in {
                TARGET_ROOT_RECOVERY_PENDING_CODE,
                TARGET_ROOT_RECOVERY_READY_CODE,
            }
        ):
            raise AgentRuntimeHarnessError(
                "provider_ceiling_recovery_evidence_invalid"
            )
        return reservation, evidence

    def verify_target_provider_ceiling_history(
        self,
        *,
        old_handle: TargetWorkHandle,
        reservation: AgentRuntimeTargetSuccessorReservation,
        evidence: AgentRuntimeTargetProviderCeilingEvidence,
    ) -> AgentRuntimeTargetProviderCeilingEvidence:
        """Reverify a persisted root recovery without trusting its row strings."""

        self._verify_target_provider_successor_reservation_evidence(
            reservation,
            old_handle=old_handle,
            recovery_ref=reservation.recovery_ref,
        )
        current = self._query_target_provider_ceiling_evidence(
            reservation.recovery_ref
        )
        if (
            current is None
            or current != evidence
            or current.target_ref != old_handle.target_ref
            or current.target_run_ref != old_handle.target_run_ref
            or current.old_root_session_ref != old_handle.root_session_ref
            or current.old_attempt_ref != old_handle.execution_attempt_ref
            or current.old_fence_ref != old_handle.execution_fence_ref
        ):
            raise AgentRuntimeHarnessError(
                "provider_ceiling_recovery_evidence_invalid"
            )
        return current

    def _query_target_provider_ceiling_evidence(
        self, recovery_ref: str
    ) -> AgentRuntimeTargetProviderCeilingEvidence | None:
        if not isinstance(recovery_ref, str) or not recovery_ref:
            raise AgentRuntimeHarnessError(
                "provider_ceiling_recovery_evidence_invalid"
            )
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT events.event_ref, events.sequence, "
                    "events.summary_json, events.summary_hash, "
                    "operations.run_ref, operations.generation, "
                    "operations.invocation_hash, operations.status AS "
                    "operation_status, operations.outcome_code, "
                    "runs.request_ref, admissions.target_ref FROM "
                    "ar_harness_evidence_events AS events JOIN "
                    "ar_harness_provider_operations AS operations ON "
                    "operations.operation_ref = events.operation_ref JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = "
                    "operations.run_ref JOIN ar_target_harness_admissions AS "
                    "admissions ON admissions.target_run_ref = runs.run_ref "
                    "WHERE json_extract(events.summary_json, "
                    "'$.target_provider_ceiling.recovery_ref') = :recovery_ref"
                ),
                {"recovery_ref": recovery_ref},
            ).all()
            if not rows:
                return None
            if len(rows) != 1:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            row = rows[0]
            try:
                event = json.loads(str(row.summary_json))
            except (TypeError, ValueError) as error:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                ) from error
            if not isinstance(event, dict):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            value = event.get("target_provider_ceiling")
            if not isinstance(value, dict):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            effect_values = value.get("runtime_effects")
            receipt = value.get("transport_receipt")
            if not isinstance(effect_values, list) or not isinstance(receipt, dict):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            try:
                effects = tuple(
                    RuntimeEffectIdentity(
                        responsibility_ref=str(item["responsibility_ref"]),
                        owner_scope=str(item["owner_scope"]),
                        root_run_ref=str(item["root_run_ref"]),
                        attempt_ref=cast(str | None, item["attempt_ref"]),
                        fence_ref=cast(str | None, item["fence_ref"]),
                        operation_ref=str(item["operation_ref"]),
                        effect_kind=str(item["effect_kind"]),
                    )
                    for item in effect_values
                    if isinstance(item, dict)
                )
                rebuilt = _target_provider_ceiling_evidence_event(
                    recovery_ref=str(value["recovery_ref"]),
                    target_ref=str(value["target_ref"]),
                    target_run_ref=str(value["target_run_ref"]),
                    old_root_session_ref=str(value["old_root_session_ref"]),
                    old_attempt_ref=str(value["old_attempt_ref"]),
                    old_fence_ref=str(value["old_fence_ref"]),
                    failed_operation_ref=str(value["failed_operation_ref"]),
                    failed_operation_generation=int(
                        value["failed_operation_generation"]
                    ),
                    invocation_hash=str(value["invocation_hash"]),
                    failure_code=str(value["failure_code"]),
                    transport_receipt=cast(dict[str, object], receipt),
                    runtime_effects=effects,
                    sequence=int(row.sequence),
                )
            except (KeyError, TypeError, ValueError) as error:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                ) from error
            if (
                len(effects) != len(effect_values)
                or value.get("schema_ref")
                != "meta-research/target-provider-ceiling-evidence/v1"
                or canonical_json(event) != str(row.summary_json)
                or canonical_hash(event) != str(row.summary_hash)
                or rebuilt != event
                or rebuilt["event_ref"] != str(row.event_ref)
                or value.get("recovery_ref") != recovery_ref
                or value.get("target_ref") != str(row.target_ref)
                or value.get("target_run_ref") != str(row.run_ref)
                or value.get("failed_operation_ref")
                != str(effects[0].operation_ref)
                or value.get("failed_operation_generation")
                != int(row.generation)
                or value.get("invocation_hash") != str(row.invocation_hash)
                or row.operation_status != "failed"
                or value.get("failure_code") != row.outcome_code
                or value.get("transport_receipt_hash")
                != canonical_hash(receipt)
                or _verified_provider_ceiling_code(receipt) != row.outcome_code
                or target_provider_ceiling_recovery_ref(
                    request_ref=str(row.request_ref),
                    run_ref=str(row.run_ref),
                    attempt_ref=str(value.get("old_attempt_ref")),
                    fence_ref=str(value.get("old_fence_ref")),
                    operation_ref=str(value.get("failed_operation_ref")),
                    failure_code=str(value.get("failure_code")),
                )
                != recovery_ref
            ):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            verifier = self._target_provider_ceiling_receipt_verifier
            if verifier is None:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            try:
                verified_receipt = verifier.verify_signed_transport_receipt(
                    str(value["failed_operation_ref"]),
                    receipt,
                    owner_invocation_hash=str(row.invocation_hash),
                )
            except Exception as error:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                ) from error
            if verified_receipt != receipt:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_evidence_invalid"
                )
            receipt_hash = canonical_hash(receipt)
            for effect in effects:
                _validate_provider_ceiling_effect(
                    effect,
                    run_ref=str(row.run_ref),
                    attempt_ref=str(value["old_attempt_ref"]),
                    fence_ref=str(value["old_fence_ref"]),
                    operation_ref=str(value["failed_operation_ref"]),
                )
                boundary = connection.execute(
                    text(
                        "SELECT boundaries.*, responsibilities.effect_kind "
                        "FROM ar_runtime_boundary_receipts AS boundaries JOIN "
                        "ar_execution_responsibilities AS responsibilities ON "
                        "responsibilities.responsibility_ref = "
                        "boundaries.responsibility_ref WHERE "
                        "boundaries.responsibility_ref = :responsibility_ref"
                    ),
                    {"responsibility_ref": effect.responsibility_ref},
                ).first()
                owner_evidence_ref = "harness_provider_ceiling_" + canonical_hash(
                    {
                        "responsibility_ref": effect.responsibility_ref,
                        "failure_code": value["failure_code"],
                        "transport_receipt_hash": receipt_hash,
                    }
                )
                boundary_material = {
                    "schema_ref": "meta-research/runtime-boundary-receipt/v1",
                    "responsibility_ref": effect.responsibility_ref,
                    "owner_scope": effect.owner_scope,
                    "root_run_ref": effect.root_run_ref,
                    "attempt_ref": effect.attempt_ref,
                    "fence_ref": effect.fence_ref,
                    "operation_ref": effect.operation_ref,
                    "effect_kind": effect.effect_kind,
                    "boundary": "permanent_fence",
                    "checkpoint_ref": None,
                    "owner_evidence_ref": owner_evidence_ref,
                }
                if boundary is None or (
                    boundary.owner_scope,
                    boundary.root_run_ref,
                    boundary.attempt_ref,
                    boundary.fence_ref,
                    boundary.operation_ref,
                    boundary.effect_kind,
                    boundary.boundary,
                    boundary.checkpoint_ref,
                    boundary.owner_evidence_ref,
                    boundary.evidence_hash,
                ) != (
                    effect.owner_scope,
                    effect.root_run_ref,
                    effect.attempt_ref,
                    effect.fence_ref,
                    effect.operation_ref,
                    effect.effect_kind,
                    "permanent_fence",
                    None,
                    owner_evidence_ref,
                    canonical_hash(boundary_material),
                ):
                    raise AgentRuntimeHarnessError(
                        "provider_ceiling_recovery_evidence_invalid"
                    )
        return AgentRuntimeTargetProviderCeilingEvidence(
            recovery_ref=recovery_ref,
            target_ref=str(value["target_ref"]),
            target_run_ref=str(value["target_run_ref"]),
            old_root_session_ref=str(value["old_root_session_ref"]),
            old_attempt_ref=str(value["old_attempt_ref"]),
            old_fence_ref=str(value["old_fence_ref"]),
            failed_operation_ref=str(value["failed_operation_ref"]),
            failed_operation_generation=int(value["failed_operation_generation"]),
            invocation_hash=str(value["invocation_hash"]),
            failure_code=str(value["failure_code"]),
            transport_receipt=cast(dict[str, object], receipt),
            transport_receipt_hash=canonical_hash(receipt),
            evidence_ref=str(row.event_ref),
            evidence_hash=str(row.summary_hash),
            runtime_effects=effects,
        )

    def query_request(self, run_ref: str) -> dict[str, object]:
        run = self.query_run_by_ref(run_ref)
        if run is None:
            raise AgentRuntimeHarnessError("harness_run_not_found")
        return dict(run.request)

    def replace_channel(
        self,
        *,
        run_ref: str,
        mcp_binding: dict[str, object],
        grant_ref: str,
        server_instance_ref: str,
        token_hash: str,
        scope: dict[str, object],
    ) -> AgentRuntimeHarnessRun:
        now = time.time()
        with self._database.write() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM ar_harness_runs WHERE run_ref = :run_ref"
                ),
                {"run_ref": run_ref},
            ).fetchone()
            if row is None:
                raise AgentRuntimeHarnessError("harness_run_not_found")
            if connection.execute(text(
                "SELECT 1 FROM ar_target_root_lifecycles WHERE target_run_ref=:ref AND status='failed'"
            ), {"ref": run_ref}).first() is not None:
                raise AgentRuntimeHarnessError("target_root_lifecycle_unavailable")
            current = _run_from_row(row)
            if current.status not in {"admitted", "running", "executed"}:
                raise AgentRuntimeHarnessError("harness_run_not_resumable")
            _validate_channel_material(
                current,
                mcp_binding=mcp_binding,
                grant_ref=grant_ref,
                server_instance_ref=server_instance_ref,
                token_hash=token_hash,
                scope=scope,
            )
            connection.execute(
                text(
                    "UPDATE ar_mcp_channel_grants SET status = 'revoked', "
                    "revoked_at = :now WHERE run_ref = :run_ref AND status = "
                    "'current'"
                ),
                {"now": now, "run_ref": run_ref},
            )
            connection.execute(
                text(
                    "UPDATE ar_harness_runs SET mcp_binding_json = "
                    ":binding_json, mcp_binding_hash = :binding_hash, "
                    "failure_code = CASE WHEN failure_code = "
                    ":recovery_pending THEN :recovery_ready ELSE failure_code "
                    "END, updated_at = :now WHERE run_ref = :run_ref"
                ),
                {
                    "binding_json": canonical_json(mcp_binding),
                    "binding_hash": canonical_hash(mcp_binding),
                    "recovery_pending": TARGET_ROOT_RECOVERY_PENDING_CODE,
                    "recovery_ready": TARGET_ROOT_RECOVERY_READY_CODE,
                    "now": now,
                    "run_ref": run_ref,
                },
            )
            self._insert_channel_grant(
                connection,
                run_ref=run_ref,
                grant_ref=grant_ref,
                server_instance_ref=server_instance_ref,
                token_hash=token_hash,
                scope_json=canonical_json(scope),
                scope_hash=canonical_hash(scope),
                now=now,
            )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_channel_replaced",
                {"run_ref": run_ref, "grant_ref": grant_ref},
            )
            refreshed = connection.execute(
                text("SELECT * FROM ar_harness_runs WHERE run_ref = :run_ref"),
                {"run_ref": run_ref},
            ).one()
            return _run_from_row(refreshed)

    def next_operation_generation(self, run_ref: str) -> int:
        with self._database.read() as connection:
            value = connection.execute(
                text(
                    "SELECT COALESCE(MAX(generation), 0) FROM "
                    "ar_harness_provider_operations WHERE run_ref = :run_ref"
                ),
                {"run_ref": run_ref},
            ).scalar_one()
        return int(value) + 1

    def latest_operation(
        self, run_ref: str
    ) -> AgentRuntimeHarnessOperation | None:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT operations.*, runs.harness_family FROM "
                    "ar_harness_provider_operations AS operations JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = operations.run_ref "
                    "WHERE operations.run_ref = :run_ref ORDER BY "
                    "operations.generation DESC LIMIT 1"
                ),
                {"run_ref": run_ref},
            ).fetchone()
        return None if row is None else _operation_from_row(row)

    def prior_target_inputs(self, run_ref: str) -> tuple[str, ...]:
        with self._database.read() as connection:
            rows = connection.execute(text(
                "SELECT generation, frozen_prompt FROM ("
                "  SELECT generation, frozen_prompt FROM ar_harness_provider_operations "
                "  WHERE run_ref=:run_ref AND status='executed' AND frozen_prompt IS NOT NULL "
                "  ORDER BY generation ASC LIMIT 1"
                ") "
                "UNION "
                "SELECT generation, frozen_prompt FROM ("
                "  SELECT generation, frozen_prompt FROM ar_harness_provider_operations "
                "  WHERE run_ref=:run_ref AND status='executed' AND frozen_prompt IS NOT NULL "
                "  ORDER BY generation DESC LIMIT 3"
                ") "
                "ORDER BY generation ASC"
            ), {"run_ref": run_ref}).all()
        return tuple(row.frozen_prompt for row in rows)

    def latest_target_delivered_scope(
        self, run_ref: str
    ) -> tuple[dict[str, object] | None, bool]:
        """Return ``(baseline_scope, is_dirty)`` from the latest durable Target turn."""
        from meta_research.delivery_scope import parse_delivered_scope

        with self._database.read() as connection:
            unsettled = connection.execute(
                text(
                    "SELECT 1 FROM ar_harness_provider_operations "
                    "WHERE run_ref = :run_ref AND status IN ('running', 'unknown_outcome') LIMIT 1"
                ),
                {"run_ref": run_ref},
            ).first()
            if unsettled is not None:
                return None, True
            latest = connection.execute(
                text(
                    "SELECT status, delivered_scope_json FROM ar_harness_provider_operations "
                    "WHERE run_ref = :run_ref ORDER BY generation DESC LIMIT 1"
                ),
                {"run_ref": run_ref},
            ).first()
        if latest is None or str(latest.status) != "executed":
            return None, True
        parsed = parse_delivered_scope(latest.delivered_scope_json)
        if parsed is None:
            return None, True
        return parsed, False

    def checkpoint_target_root_human_request_session(
        self,
        *,
        operation_ref: str,
        run_ref: str,
        native_session_ref: str,
        transport_receipt: dict[str, object] | None = None,
        delivered_scope_json: str | None = None,
    ) -> AgentRuntimeHarnessRun | None:
        """Seal one returned provider turn that explicitly yielded to a human.

        The provider result is deliberately not accepted here.  Only its
        verified native Session identity is retained while the exact Target
        waiter remains the public blocking fact.
        """

        if (
            not isinstance(native_session_ref, str)
            or not native_session_ref
            or len(native_session_ref) > 160
        ):
            raise AgentRuntimeHarnessError("native_session_identity_unavailable")
        now = time.time()
        with self._database.write() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, operations.run_ref AS operation_run_ref, "
                    "operations.generation AS operation_generation, "
                    "operations.status AS operation_status, "
                    "operations.invocation_hash AS operation_invocation_hash, "
                    "operations.outcome_code AS operation_outcome_code, "
                    "admissions.target_ref AS admission_target_ref, "
                    "launches.target_ref AS launch_target_ref, "
                    "launches.target_run_ref AS launch_target_run_ref, "
                    "launches.quest_ref AS launch_quest_ref, "
                    "launches.status AS launch_status, (SELECT MAX(generation) "
                    "FROM ar_harness_provider_operations WHERE run_ref = "
                    "runs.run_ref) AS latest_generation FROM ar_harness_runs "
                    "AS runs JOIN ar_harness_provider_operations AS operations "
                    "ON operations.run_ref = runs.run_ref JOIN "
                    "ar_target_harness_admissions AS admissions ON "
                    "admissions.target_run_ref = runs.run_ref JOIN "
                    "ar_target_launches AS launches ON launches.target_ref = "
                    "admissions.target_ref WHERE runs.run_ref = :run_ref AND "
                    "operations.operation_ref = :operation_ref"
                ),
                {"run_ref": run_ref, "operation_ref": operation_ref},
            ).first()
            if row is None:
                return None
            run = _run_from_row(row)
            generation = int(row.operation_generation)
            if (
                run.status != "suspended"
                or row.operation_run_ref != run_ref
                or row.operation_status != "running"
                or int(row.latest_generation) != generation
                or operation_ref
                != provider_operation_ref(run_ref, "harness_turn", generation)
                or run.native_session_ref not in {None, native_session_ref}
                or row.admission_target_ref != row.launch_target_ref
                or row.launch_target_run_ref != run_ref
                or row.launch_status not in {"admitted", "active"}
                or len(
                    _matching_target_root_human_request_effects(
                        connection,
                        run=run,
                        quest_ref=str(row.launch_quest_ref),
                        waiter_status="blocked",
                    )
                )
                != 1
            ):
                return None
            self._verify_terminal_target_receipt(operation_ref, transport_receipt, str(row.operation_invocation_hash))
            operation_transition = connection.execute(
                text(
                    "UPDATE ar_harness_provider_operations SET status = "
                    "'executed', outcome_code = :outcome_code, completed_at = "
                    ":now, delivered_scope_json = COALESCE(:delivered_scope_json, delivered_scope_json) "
                    "WHERE operation_ref = :operation_ref AND run_ref = "
                    ":run_ref AND generation = :generation AND status = 'running'"
                ),
                {
                    "outcome_code": TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE,
                    "now": now,
                    "delivered_scope_json": delivered_scope_json,
                    "operation_ref": operation_ref,
                    "run_ref": run_ref,
                    "generation": generation,
                },
            )
            run_transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET native_session_ref = "
                    ":native_session_ref, failure_code = :failure_code, "
                    "updated_at = :now, completed_at = NULL WHERE run_ref = "
                    ":run_ref AND status = 'suspended' AND "
                    "(native_session_ref IS NULL OR native_session_ref = "
                    ":native_session_ref)"
                ),
                {
                    "native_session_ref": native_session_ref,
                    "failure_code": TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE,
                    "now": now,
                    "run_ref": run_ref,
                },
            )
            if operation_transition.rowcount != 1 or run_transition.rowcount != 1:
                raise AgentRuntimeHarnessError("harness_turn_state_conflict")
            self._record_owner_change(
                connection,
                "agent_runtime.target_root_human_request_session_checkpointed",
                {
                    "run_ref": run_ref,
                    "operation_ref": operation_ref,
                    "generation": generation,
                    "native_session_ref": native_session_ref,
                },
            )
            refreshed = connection.execute(
                text("SELECT * FROM ar_harness_runs WHERE run_ref = :run_ref"),
                {"run_ref": run_ref},
            ).one()
            return _run_from_row(refreshed)

    def target_root_human_request_continuation_generation(
        self, run_ref: str
    ) -> int | None:
        """Return the one generation authorized by a consumed Target waiter."""

        with self._database.read() as connection:
            return _target_root_human_request_continuation_generation(
                connection, run_ref
            )

    def resolve_target_retry_model(self, run_ref: str, generation: int) -> dict | None:
        with self._database.read_snapshot() as connection:
            return self._target_retry_model(connection, run_ref, generation)

    def _target_retry_model(self, connection, run_ref: str, generation: int) -> dict | None:
        from meta_research.harness_adapters import HarnessAdapterUnavailable
        try:
            return target_recovery_model.current_binding(
                connection, self._database, run_ref, generation, self._verify_model_retry_receipt,
                self._target_recovery_runtime_identity,
            )
        except OwnerConflict as error:
            raise AgentRuntimeHarnessError(target_recovery_model.INVALID) from error
        except HarnessAdapterUnavailable as error:
            raise AgentRuntimeHarnessError(error.code) from error

    def target_retry_failed_before_transport(self, operation_ref: str) -> bool:
        with self._database.read() as connection:
            row = connection.execute(text(
                "SELECT r.run_ref,r.attempt_ref,r.fence_ref,r.root_session_ref,r.profile_json,r.profile_hash,"
                "op.outcome_code FROM ar_harness_provider_operations op JOIN ar_harness_runs r "
                "ON r.run_ref=op.run_ref WHERE op.operation_ref=:ref AND op.status='failed'"
            ), {"ref": operation_ref}).first()
        if row is None:
            return False
        profile = _profile_from_row(row) or {}
        proof = {
            "provider_operation_ref": operation_ref, "run_ref": row.run_ref, "attempt_ref": row.attempt_ref,
            "fence_ref": row.fence_ref, "root_session_ref": row.root_session_ref, "failure_code": row.outcome_code,
        }
        return proof in profile.get("provider_preparation_failures", []) and not any(
            receipt.get("provider_operation_ref") == operation_ref
            for receipt in profile.get("provider_transport_receipts", []) if isinstance(receipt, dict)
        )

    def _verify_model_retry_receipt(self, predecessor) -> str:
        profile = _profile_from_row(predecessor) or {}
        matches = [
            item for item in profile.get("provider_transport_receipts", [])
            if isinstance(item, dict) and item.get("provider_operation_ref") == predecessor.operation_ref
        ]
        if len(matches) != 1:
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
        receipt = {k: v for k, v in matches[0].items() if k != "provider_operation_ref"}
        self._verify_terminal_target_receipt(predecessor.operation_ref, receipt, predecessor.invocation_hash)
        return receipt["supervisor_receipt_hash"]

    def sealed_target_retry_model(self, operation_ref: str) -> dict | None:
        try:
            with self._database.read() as connection:
                return target_recovery_model.sealed_binding(connection, operation_ref)
        except OwnerConflict as error:
            raise AgentRuntimeHarnessError(target_recovery_model.INVALID) from error

    def start_operation(
        self,
        *,
        run_ref: str,
        operation_ref: str,
        generation: int,
        invocation_hash: str,
        resume: bool,
        model_ref: str | None = None,
        frozen_prompt: str | None = None,
        recovery_model_binding: dict[str, object] | None = None,
        invocation_material: dict[str, object] | None = None,
        delivered_scope_json: str | None = None,
    ) -> None:
        now = time.time()
        with self._database.fenced_write() as connection:
            lifecycle_row = connection.execute(
                text(
                    "SELECT target_ref, status, cancel_ref, cancel_goal_intent_ref "
                    "FROM ar_target_root_lifecycles WHERE target_run_ref = :run_ref"
                ),
                {"run_ref": run_ref},
            ).first()
            if lifecycle_row is not None:
                if lifecycle_row.status == "failed":
                    raise AgentRuntimeHarnessError("target_root_lifecycle_unavailable")
                if (
                    lifecycle_row.status == "cancelled"
                    or lifecycle_row.cancel_ref is not None
                    or lifecycle_row.cancel_goal_intent_ref is not None
                ):
                    raise AgentRuntimeHarnessError("target_admission_blocked_by_goal")
            resolved_target_ref = (
                str(lifecycle_row.target_ref) if lifecycle_row is not None else None
            )
            if resolved_target_ref is None:
                launch_row = connection.execute(
                    text(
                        "SELECT target_ref FROM ar_target_launches WHERE target_run_ref = :run_ref"
                    ),
                    {"run_ref": run_ref},
                ).first()
                if launch_row is not None:
                    resolved_target_ref = str(launch_row.target_ref)
            if resolved_target_ref is None:
                adm_row = connection.execute(
                    text(
                        "SELECT target_ref FROM ar_target_harness_admissions WHERE target_run_ref = :run_ref"
                    ),
                    {"run_ref": run_ref},
                ).first()
                if adm_row is not None:
                    resolved_target_ref = str(adm_row.target_ref)
            if resolved_target_ref is not None:
                revocation = find_effective_target_revocation(
                    connection,
                    target_ref=resolved_target_ref,
                    target_run_ref=run_ref,
                )
                if revocation is not None:
                    raise AgentRuntimeHarnessError("target_admission_blocked_by_goal")
            row = connection.execute(
                text(
                    "SELECT status, invocation_hash FROM "
                    "ar_harness_provider_operations WHERE operation_ref = "
                    ":operation_ref"
                ),
                {"operation_ref": operation_ref},
            ).fetchone()
            if row is not None:
                if str(row.invocation_hash) != invocation_hash:
                    raise AgentRuntimeHarnessError("harness_operation_conflict")
                try:
                    stored_binding = target_recovery_model.sealed_binding(connection, operation_ref)
                except OwnerConflict as error:
                    raise AgentRuntimeHarnessError(target_recovery_model.INVALID) from error
                if stored_binding != recovery_model_binding or (
                    stored_binding is not None and (
                        not isinstance(invocation_material, dict) or canonical_hash(invocation_material) != invocation_hash
                        or invocation_material.get("recovery_model_binding") != stored_binding
                    )
                ):
                    raise AgentRuntimeHarnessError("harness_operation_conflict")
                raise AgentRuntimeHarnessError(
                    "provider_outcome_unknown"
                    if row.status in {"running", "unknown_outcome"}
                    else "harness_operation_already_terminal"
                )
            target_prior = connection.execute(text(
                "SELECT operations.operation_ref, operations.status, operations.model_ref FROM ar_harness_provider_operations AS operations "
                "JOIN ar_target_harness_admissions AS admissions ON admissions.target_run_ref=operations.run_ref "
                "WHERE operations.run_ref=:ref AND operations.status IN ('failed', 'executed') "
                "ORDER BY operations.generation DESC LIMIT 1"
            ), {"ref": run_ref}).first()
            if target_prior is not None:
                self.verify_operation_terminal(str(target_prior.operation_ref))
            expected_binding = None
            if target_prior is not None and target_prior.status == "failed":
                expected_binding = self._target_retry_model(connection, run_ref, generation)
                if expected_binding is not None and (
                    model_ref != expected_binding["scope"]["new_model_ref"]
                    or operation_ref != provider_operation_ref(run_ref, "harness_turn", generation)
                ):
                    raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
                if expected_binding is None and target_prior.model_ref and model_ref != target_prior.model_ref:
                    raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
            if expected_binding != recovery_model_binding:
                raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
            if expected_binding is not None:
                scope = expected_binding["scope"]
                required_material = {
                    "schema_ref": "meta-research/harness-invocation/v1", "run_ref": run_ref,
                    "attempt_ref": scope["attempt_ref"], "fence_ref": scope["fence_ref"],
                    "operation_ref": operation_ref, "generation": generation, "resume": resume,
                    "model_ref": model_ref, "prompt_hash": canonical_hash(frozen_prompt),
                    "recovery_model_binding": expected_binding,
                }
                if (not isinstance(invocation_material, dict) or canonical_hash(invocation_material) != invocation_hash
                        or any(invocation_material.get(key) != value for key, value in required_material.items())):
                    raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
                reopened = connection.execute(text(
                    "SELECT 1 FROM durable_feed WHERE event_type='agent_runtime.target_root_failure_recovered' "
                    "AND json_extract(payload_json,'$.target_run_ref')=:run_ref "
                    "AND json_extract(payload_json,'$.attempt_ref')=:attempt_ref "
                    "AND json_extract(payload_json,'$.fence_ref')=:fence_ref "
                    "AND json_extract(payload_json,'$.operation_ref')=:predecessor_operation_ref "
                    "AND json_extract(payload_json,'$.operation_generation')=:predecessor_generation LIMIT 1"
                ), scope).first()
                if reopened is None:
                    raise AgentRuntimeHarnessError(target_recovery_model.INVALID)
            continuation_generation = (
                _target_root_human_request_continuation_generation(
                    connection, run_ref
                )
                if resume
                else None
            )
            connection.execute(
                text(
                    "INSERT INTO ar_harness_provider_operations "
                    "(operation_ref, run_ref, generation, invocation_hash, model_ref, frozen_prompt, "
                    "delivered_scope_json, status, outcome_code, created_at, completed_at) VALUES "
                    "(:operation_ref, :run_ref, :generation, "
                    ":invocation_hash, :model_ref, :frozen_prompt, :delivered_scope_json, 'running', NULL, :now, NULL)"
                ),
                {
                    "operation_ref": operation_ref,
                    "run_ref": run_ref,
                    "generation": generation,
                    "invocation_hash": invocation_hash,
                    "model_ref": model_ref,
                    "frozen_prompt": frozen_prompt,
                    "delivered_scope_json": delivered_scope_json,
                    "now": now,
                },
            )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET status = 'running', "
                    "failure_code = NULL, completed_at = NULL, updated_at = "
                    ":now WHERE run_ref = :run_ref AND status = :prior_status"
                ),
                {
                    "now": now,
                    "run_ref": run_ref,
                    "prior_status": (
                        "running"
                        if continuation_generation == generation
                        else "executed"
                        if resume
                        else "admitted"
                    ),
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError("harness_turn_state_conflict")
            self._record_owner_change(
                connection,
                "agent_runtime.harness_operation_started",
                {
                    "run_ref": run_ref,
                    "operation_ref": operation_ref,
                    "generation": generation,
                    **({"recovery_model_binding": recovery_model_binding,
                        "recovery_model_binding_hash": canonical_hash(recovery_model_binding)}
                       if recovery_model_binding else {}),
                },
            )

    def verify_operation_terminal(self, operation_ref: str) -> None:
        with self._database.read() as connection:
            row = connection.execute(text(
                "SELECT runs.* FROM ar_harness_runs AS runs JOIN ar_harness_provider_operations AS operations "
                "ON operations.run_ref=runs.run_ref WHERE operations.operation_ref=:ref AND operations.status IN ('failed', 'executed')"
            ), {"ref": operation_ref}).first()
            operation_row = connection.execute(text(
                "SELECT operations.*, runs.harness_family FROM ar_harness_provider_operations AS operations "
                "JOIN ar_harness_runs AS runs ON runs.run_ref=operations.run_ref WHERE operation_ref=:ref"
            ), {"ref": operation_ref}).first()
            if row is None or operation_row is None:
                raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
            operation = _operation_from_row(operation_row)
            if operation.status == "executed":
                verifier = self._target_provider_ceiling_receipt_verifier
                if verifier is None:
                    raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
                try:
                    verifier.verify_signed_transport_receipt(operation_ref, None, owner_invocation_hash=operation.invocation_hash)
                except (TargetRawOutputUnavailable, OSError) as error:
                    raise AgentRuntimeHarnessError("provider_terminal_proof_missing") from error
            else:
                self._verify_target_failure_recovery_proof(row, _run_from_row(row), operation)

    def target_run_failed(self, run_ref: str) -> bool:
        with self._database.read() as connection:
            return connection.execute(text(
                "SELECT 1 FROM ar_target_root_lifecycles WHERE target_run_ref=:ref AND status='failed'"
            ), {"ref": run_ref}).first() is not None

    def target_run_reconcilable(self, run_ref: str) -> bool:
        with self._database.read() as connection:
            return connection.execute(text(
                "SELECT 1 FROM ar_target_root_lifecycles WHERE target_run_ref=:ref "
                "AND (status='failed' OR (status='running' AND cancel_ref IS NOT NULL))"
            ), {"ref": run_ref}).first() is not None

    def reconcile_failed_target_operation(
        self, operation_ref: str, transport_receipt: dict[str, object] | None,
    ) -> AgentRuntimeHarnessOperation:
        """Accept late local termination evidence without reopening the Target."""
        with self._database.fenced_write() as connection:
            row = connection.execute(text(
                "SELECT operations.*, runs.profile_json, runs.profile_hash, runs.harness_family "
                "FROM ar_harness_provider_operations AS operations JOIN ar_harness_runs AS runs "
                "ON runs.run_ref=operations.run_ref JOIN ar_target_root_lifecycles AS lifecycle "
                "ON lifecycle.target_run_ref=runs.run_ref WHERE operations.operation_ref=:ref "
                "AND (lifecycle.status='failed' OR (lifecycle.status='running' AND lifecycle.cancel_ref IS NOT NULL)) "
                "AND lifecycle.root_session_ref=runs.root_session_ref "
                "AND lifecycle.target_attempt_ref=runs.attempt_ref AND lifecycle.target_fence_ref=runs.fence_ref "
                "AND operations.generation=(SELECT MAX(generation) FROM ar_harness_provider_operations "
                "WHERE run_ref=runs.run_ref)"
            ), {"ref": operation_ref}).first()
            if row is None or (row.status != "unknown_outcome" and not (
                row.status == "failed" and row.outcome_code == "provider_terminal_reconciled"
            )):
                raise AgentRuntimeHarnessError("provider_reconciliation_not_required")
            profile = _profile_from_row(row) or {
                "schema_ref": "meta-research/harness-failed-transport-profile/v1",
                "harness_family": str(row.harness_family), "run_ref": str(row.run_ref),
            }
            if transport_receipt is None:
                if row.status != "unknown_outcome":
                    raise AgentRuntimeHarnessError("provider_reconciliation_not_required")
                self._verify_target_reboot_recovery(operation_ref, str(row.invocation_hash))
                diagnostic = {"provider_operation_ref": operation_ref, "reasons": [
                    "provider_terminal_proof_missing", "provider_local_tree_closed_after_host_reboot",
                ]}
                if profile.get("terminal_proof_diagnostic") != diagnostic:
                    profile["terminal_proof_diagnostic"] = diagnostic
                    connection.execute(text(
                        "UPDATE ar_harness_runs SET profile_json=:profile, profile_hash=:hash, "
                        "updated_at=:now WHERE run_ref=:ref"
                    ), {"ref": str(row.run_ref), "profile": canonical_json(profile),
                        "hash": canonical_hash(profile), "now": time.time()})
                    self._record_owner_change(connection, "agent_runtime.harness_operation_failed", {
                        "run_ref": str(row.run_ref), "operation_ref": operation_ref,
                        "status": "unknown_outcome", "failure_code": "provider_terminal_proof_missing",
                        "terminal_proof_diagnostic": diagnostic,
                    })
                return _operation_from_row(row)
            self._verify_terminal_target_receipt(operation_ref, transport_receipt, str(row.invocation_hash))
            receipts = profile.setdefault("provider_transport_receipts", [])
            if not isinstance(receipts, list) or any(not isinstance(item, dict) for item in receipts):
                raise AgentRuntimeHarnessError("harness_profile_corrupt")
            receipt = {"provider_operation_ref": operation_ref, **transport_receipt}
            existing = [item for item in receipts if item.get("provider_operation_ref") == operation_ref]
            if row.status == "failed":
                if existing != [receipt]:
                    raise AgentRuntimeHarnessError("harness_operation_state_conflict")
                return _operation_from_row(row)
            if existing and existing != [receipt]:
                raise AgentRuntimeHarnessError("harness_operation_state_conflict")
            if not existing:
                receipts.append(receipt)
            now = time.time()
            connection.execute(text(
                "UPDATE ar_harness_provider_operations SET status='failed', outcome_code='provider_terminal_reconciled', "
                "completed_at=:now WHERE operation_ref=:ref AND status='unknown_outcome'"
            ), {"ref": operation_ref, "now": now})
            connection.execute(text(
                "UPDATE ar_harness_runs SET status='failed', profile_json=:profile, profile_hash=:hash, "
                "updated_at=:now, completed_at=:now WHERE run_ref=:ref"
            ), {"ref": str(row.run_ref), "profile": canonical_json(profile), "hash": canonical_hash(profile), "now": now})
            self._record_owner_change(connection, "agent_runtime.harness_operation_reconciled", {
                "run_ref": str(row.run_ref), "operation_ref": operation_ref,
                "outcome_code": "provider_terminal_reconciled", "transport_receipt_hash": canonical_hash(receipt),
            })
            settled = connection.execute(text(
                "SELECT operations.*, runs.harness_family FROM ar_harness_provider_operations AS operations "
                "JOIN ar_harness_runs AS runs ON runs.run_ref=operations.run_ref WHERE operation_ref=:ref"
            ), {"ref": operation_ref}).one()
            return _operation_from_row(settled)

    def begin_reconciliation(self, operation_ref: str) -> int:
        now = time.time()
        with self._database.write() as connection:
            row = connection.execute(
                text(
                    "SELECT run_ref FROM ar_harness_provider_operations "
                    "WHERE operation_ref = :operation_ref AND status = "
                    "'unknown_outcome'"
                ),
                {"operation_ref": operation_ref},
            ).fetchone()
            if row is None:
                raise AgentRuntimeHarnessError(
                    "provider_reconciliation_not_required"
                )
            failed_target = connection.execute(text(
                "SELECT 1 FROM ar_target_root_lifecycles WHERE target_run_ref=:run_ref AND status='failed'"
            ), {"run_ref": str(row.run_ref)}).first()
            if failed_target is not None:
                raise AgentRuntimeHarnessError("target_root_lifecycle_unavailable")
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_provider_operations SET status = "
                    "'running', outcome_code = NULL, completed_at = NULL, "
                    "reconciliation_generation = reconciliation_generation + 1 "
                    "WHERE "
                    "operation_ref = :operation_ref AND status = "
                    "'unknown_outcome'"
                ),
                {"operation_ref": operation_ref},
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "provider_reconciliation_conflict"
                )
            reconciliation_generation = int(
                connection.execute(
                    text(
                        "SELECT reconciliation_generation FROM "
                        "ar_harness_provider_operations WHERE operation_ref = "
                        ":operation_ref"
                    ),
                    {"operation_ref": operation_ref},
                ).scalar_one()
            )
            connection.execute(
                text(
                    "UPDATE ar_harness_runs SET status = 'running', "
                    "failure_code = 'provider_outcome_unknown', updated_at = "
                    ":now, completed_at = NULL WHERE run_ref = :run_ref"
                ),
                {"now": now, "run_ref": str(row.run_ref)},
            )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_operation_reconciling",
                {
                    "run_ref": str(row.run_ref),
                    "operation_ref": operation_ref,
                    "reconciliation_generation": reconciliation_generation,
                },
            )
        return reconciliation_generation

    def _verify_target_failure_recovery_proof(self, row, run, operation) -> None:
        profile = _profile_from_row(row) or {}
        facts = profile.get("provider_preparation_failures", [])
        matching = [fact for fact in facts if isinstance(fact, dict)
                    and fact.get("provider_operation_ref") == operation.operation_ref]
        expected = {"provider_operation_ref": str(operation.operation_ref), "run_ref": run.run_ref,
                    "attempt_ref": run.attempt_ref, "root_session_ref": run.root_session_ref,
                    "fence_ref": run.fence_ref, "failure_code": str(operation.outcome_code)}
        if matching == [expected]:
            return
        if matching:
            reservation = self.query_target_successor_reservation(run.run_ref)
            if reservation is not None:
                old_handle = json.loads(reservation.old_handle_json)
                previous = {**expected,
                    "attempt_ref": old_handle["execution_attempt_ref"],
                    "root_session_ref": old_handle["root_session_ref"],
                    "fence_ref": old_handle["execution_fence_ref"],
                }
                if matching == [previous]:
                    return
        receipts = profile.get("provider_transport_receipts", [])
        matching = [receipt for receipt in receipts if isinstance(receipt, dict)
                    and receipt.get("provider_operation_ref") == operation.operation_ref]
        if len(matching) != 1:
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
        self._verify_terminal_target_receipt(str(operation.operation_ref),
            {name: value for name, value in matching[0].items() if name != "provider_operation_ref"}, str(operation.invocation_hash))

    def _verify_target_reboot_recovery(self, operation_ref: str, owner_invocation_hash: str) -> None:
        verifier = self._target_provider_ceiling_receipt_verifier
        if verifier is None:
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
        try:
            verifier.verify_signed_reboot_recovery(operation_ref, owner_invocation_hash=owner_invocation_hash)
        except (TargetRawOutputUnavailable, OSError) as error:
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing") from error

    def _verify_terminal_target_receipt(self, operation_ref: str, receipt: object, owner_invocation_hash: str) -> None:
        verifier = self._target_provider_ceiling_receipt_verifier
        if verifier is None or not isinstance(receipt, dict):
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
        try:
            if verifier.verify_signed_transport_receipt(operation_ref, receipt, owner_invocation_hash=owner_invocation_hash) != receipt:
                raise AgentRuntimeHarnessError("provider_terminal_proof_missing")
        except (TargetRawOutputUnavailable, OSError) as error:
            raise AgentRuntimeHarnessError("provider_terminal_proof_missing") from error

    def _verify_stopped_target_native_receipt(
        self, operation_ref: str, native_session_ref: str, receipt: object,
    ) -> None:
        """Check the signed stopped stream through its existing exact operation binding."""
        verifier = self._target_provider_ceiling_receipt_verifier
        query = getattr(verifier, "query", None)
        if (verifier is None or not callable(query) or not isinstance(native_session_ref, str)
            or not native_session_ref or len(native_session_ref) > 160):
            raise AgentRuntimeHarnessError("target_stopped_session_unverified")
        try:
            verified = verifier.verify_signed_transport_receipt(operation_ref, receipt)
            if verified.get("termination_reason") != "stopped":
                raise AgentRuntimeHarnessError("target_stopped_session_unverified")
            after = 0
            while True:
                page = query(operation_ref, after=after, limit=256 * 1024,
                             expected_native_session_ref=native_session_ref, terminal=True)
                if (page.operation_ref != operation_ref or not page.exact
                    or page.transport_invocation_hash != verified["transport_invocation_hash"]
                    or page.root_native_session_ref != native_session_ref):
                    raise AgentRuntimeHarnessError("target_stopped_session_unverified")
                if page.source_caught_up:
                    break
                after = page.next_offset
            # Recheck the seal after reading: changed stdout cannot become a checkpoint.
            if verifier.verify_signed_transport_receipt(operation_ref, receipt) != verified:
                raise AgentRuntimeHarnessError("target_stopped_session_unverified")
        except (TargetRawOutputUnavailable, OSError) as error:
            raise AgentRuntimeHarnessError("target_stopped_session_unverified") from error

    def _validate_stopped_target_native_scope(self, connection, operation_ref: str, run_ref: str, native_session_ref: str) -> None:
        row = connection.execute(text(
            "SELECT runs.*, bindings.target_ref AS bound_target_ref, launches.launch_ref AS bound_launch_ref, "
            "launches.target_run_ref AS launch_target_run_ref, launches.status AS launch_status "
            "FROM ar_harness_runs AS runs JOIN ar_target_harness_admissions AS bindings ON bindings.target_run_ref=runs.run_ref "
            "JOIN ar_target_launches AS launches ON launches.target_ref=bindings.target_ref WHERE runs.run_ref=:run_ref"
        ), {"run_ref": run_ref}).first()
        latest = connection.execute(text(
            "SELECT * FROM ar_harness_provider_operations WHERE run_ref=:run_ref ORDER BY generation DESC LIMIT 1"
        ), {"run_ref": run_ref}).first()
        if row is None or latest is None:
            raise AgentRuntimeHarnessError("target_stopped_session_scope_invalid")
        run = _run_from_row(row)
        if (run.harness_family not in {"codex", "claude"} or run.status != "running" or latest.status != "running"
            or latest.operation_ref != operation_ref or operation_ref != provider_operation_ref(run_ref, "harness_turn", int(latest.generation))
            or run.native_session_ref not in {None, native_session_ref}
            or row.launch_target_run_ref != run_ref or row.launch_status not in {"admitted", "active"}):
            raise AgentRuntimeHarnessError("target_stopped_session_scope_invalid")
        frontier = connection.execute(text("SELECT * FROM ar_target_frontier_entries WHERE target_ref=:ref"),
                                      {"ref": row.bound_target_ref}).first()
        lifecycle = connection.execute(text("SELECT * FROM ar_target_root_lifecycles WHERE target_ref=:ref"),
                                       {"ref": row.bound_target_ref}).first()
        _validate_target_root_recovery_scope(row, run, operation_count=int(latest.generation), latest_operation=latest,
                                            frontier=frontier, lifecycle=lifecycle)
        observations = connection.execute(text(
            "SELECT * FROM ar_harness_evidence_events WHERE operation_ref=:ref ORDER BY sequence"
        ), {"ref": operation_ref}).all()
        count = 0
        for observed in observations:
            try:
                event = json.loads(observed.summary_json)
            except (TypeError, ValueError) as error:
                raise AgentRuntimeHarnessError("target_stopped_session_scope_invalid") from error
            if not isinstance(event, dict) or "target_root_observation" not in event:
                continue
            event_ref, sequence, payload, digest, _raw_sequence = _validated_target_root_event(
                event, expected_scope=_target_root_scope_from_row(row), expected_native_session_ref=native_session_ref)
            if (event_ref != observed.event_ref or sequence != observed.sequence
                or payload != observed.summary_json or digest != observed.summary_hash):
                raise AgentRuntimeHarnessError("target_stopped_session_scope_invalid")
            count += 1
        if count == 0:
            raise AgentRuntimeHarnessError("target_stopped_session_scope_invalid")

    def reset_native_session_on_resume_rejection(
        self, *, run_ref: str, expected_native_session_ref: str
    ) -> bool:
        """Clear a stale native_session_ref after cross-version/engine resume rejection."""
        now = time.time()
        with self._database.fenced_write() as connection:
            updated = connection.execute(
                text(
                    "UPDATE ar_harness_runs "
                    "SET native_session_ref = NULL, updated_at = :now "
                    "WHERE run_ref = :run_ref AND native_session_ref = :expected"
                ),
                {
                    "now": now,
                    "run_ref": run_ref,
                    "expected": expected_native_session_ref,
                },
            ).rowcount
        return updated == 1

    def record_operation_failure(
        self,
        operation_ref: str,
        code: str,
        *,
        durable_outcome: Literal["terminal", "unknown", "not_started"] | None = None,
        transport_receipt: dict[str, object] | None = None,
        native_session_ref: str | None = None,
        expected_running_run_ref: str | None = None,
        terminal_proof_diagnostic: tuple[str, ...] | None = None,
        runtime_effect: RuntimeEffectIdentity | None = None,
        predecessor_effects: tuple[RuntimeEffectIdentity, ...] = (),
    ) -> AgentRuntimeHarnessRetry | None:
        now = time.time()
        if terminal_proof_diagnostic is not None and (
            durable_outcome != "unknown" or code != "provider_terminal_proof_missing"
            or type(terminal_proof_diagnostic) is not tuple
            or not 1 <= len(terminal_proof_diagnostic) <= 4
            or any(type(reason) is not str or re.fullmatch(r"[A-Za-z0-9_]{1,96}", reason) is None
                   for reason in terminal_proof_diagnostic)
        ):
            raise AgentRuntimeHarnessError("harness_terminal_proof_diagnostic_invalid")
        signed_ceiling = _verified_provider_ceiling_code(transport_receipt)
        terminal_ceiling = (
            durable_outcome == "terminal"
            and signed_ceiling == code
            and code in _PROVIDER_CEILING_CODES
            and runtime_effect is not None
        )
        unknown = (
            durable_outcome == "unknown"
            or durable_outcome is None
            and (
                code
                in {
                    "provider_timeout",
                    "provider_io_unavailable",
                    "provider_outcome_unknown",
                }
                or code.startswith(("power_inhibitor_", "runtime_"))
            )
        )
        operation_status = "unknown_outcome" if unknown else "failed"
        run_status = "running" if unknown or terminal_ceiling else "failed"
        stopped_native = native_session_ref if code == "provider_stopped" and not unknown else None
        if expected_running_run_ref is not None and durable_outcome != "unknown":
            raise AgentRuntimeHarnessError("harness_operation_guard_invalid")
        if stopped_native is not None:
            self._verify_stopped_target_native_receipt(operation_ref, stopped_native, transport_receipt)
        retry: AgentRuntimeHarnessRetry | None = None
        with self._database.fenced_write() as connection:
            if expected_running_run_ref is not None:
                guarded = connection.execute(
                    text(
                        "SELECT operations.status, operations.outcome_code FROM ar_harness_provider_operations AS operations "
                        "JOIN ar_harness_runs AS runs ON runs.run_ref=operations.run_ref "
                        "WHERE operations.operation_ref=:operation_ref AND "
                        "runs.run_ref=:run_ref AND (runs.status IN ('running', 'suspended') OR "
                        "(runs.status IN ('failed', 'executed') AND :code='provider_terminal_proof_missing')) AND "
                        "(operations.status IN ('running', 'unknown_outcome') OR "
                        "(operations.status IN ('failed', 'executed') AND :code='provider_terminal_proof_missing')) AND operations.generation="
                        "(SELECT MAX(generation) FROM ar_harness_provider_operations "
                        "WHERE run_ref=:run_ref)"
                    ),
                    {"operation_ref": operation_ref, "run_ref": expected_running_run_ref, "code": code},
                ).first()
                if guarded is None or (guarded.status == "unknown_outcome" and guarded.outcome_code == code
                                       and terminal_proof_diagnostic is None):
                    return None
            row = connection.execute(
                text(
                    "SELECT operations.run_ref, operations.invocation_hash, operations.generation, operations.reconciliation_generation, "
                    "runs.request_ref, runs.status AS run_status, runs.attempt_ref, "
                    "runs.root_session_ref, runs.fence_ref, "
                    "runs.harness_family, runs.profile_json, "
                    "runs.profile_hash, "
                    "bindings.target_ref FROM "
                    "ar_harness_provider_operations AS operations JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = "
                    "operations.run_ref LEFT JOIN "
                    "ar_target_harness_admissions AS bindings ON "
                    "bindings.target_run_ref = operations.run_ref WHERE "
                    "operations.operation_ref = :operation_ref"
                ),
                {"operation_ref": operation_ref},
            ).one()
            if terminal_proof_diagnostic is not None and "provider_local_tree_closed_after_host_reboot" in terminal_proof_diagnostic:
                try:
                    self._verify_target_reboot_recovery(operation_ref, str(row.invocation_hash))
                except AgentRuntimeHarnessError:
                    terminal_proof_diagnostic = tuple(
                        "provider_reboot_evidence_invalid" if reason == "provider_local_tree_closed_after_host_reboot" else reason
                        for reason in terminal_proof_diagnostic
                    )
            preparation_failed = durable_outcome == "not_started" and int(row.reconciliation_generation) == 0
            if row.target_ref is not None and not unknown and not preparation_failed:
                try:
                    self._verify_terminal_target_receipt(operation_ref, transport_receipt, str(row.invocation_hash))
                except AgentRuntimeHarnessError:
                    unknown = True
                    terminal_ceiling = False
                    stopped_native = None
                    code = "provider_terminal_proof_missing"
            if durable_outcome == "not_started" and not preparation_failed:
                unknown = True
                code = "provider_terminal_proof_missing"
            operation_status = "unknown_outcome" if unknown else "failed"
            run_status = ("suspended" if unknown and row.run_status == "suspended"
                          else "running" if unknown or terminal_ceiling else "failed")
            if stopped_native is not None:
                self._validate_stopped_target_native_scope(connection, operation_ref, str(row.run_ref), stopped_native)
            if terminal_ceiling:
                assert runtime_effect is not None
                _validate_provider_ceiling_effect(
                    runtime_effect,
                    run_ref=str(row.run_ref),
                    attempt_ref=str(row.attempt_ref),
                    fence_ref=str(row.fence_ref),
                    operation_ref=operation_ref,
                )
                for predecessor in predecessor_effects:
                    _validate_provider_ceiling_effect(
                        predecessor,
                        run_ref=str(row.run_ref),
                        attempt_ref=str(row.attempt_ref),
                        fence_ref=str(row.fence_ref),
                        operation_ref=operation_ref,
                    )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_provider_operations SET status = "
                    ":status, outcome_code = :code, completed_at = :completed_at WHERE "
                    "operation_ref = :operation_ref AND (status = 'running' OR "
                    "(:unknown = 1 AND (status = 'unknown_outcome' OR "
                    "(status IN ('failed', 'executed') AND :code='provider_terminal_proof_missing'))))"
                ),
                {
                    "status": operation_status,
                    "unknown": int(unknown),
                    "completed_at": None if unknown else now,
                    "code": code,
                    "now": now,
                    "operation_ref": operation_ref,
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "harness_operation_state_conflict"
                )
            failure_profile_json: str | None = None
            failure_profile_hash: str | None = None
            if terminal_proof_diagnostic is not None or (
                not unknown and (transport_receipt is not None or preparation_failed)
            ):
                prior_profile = _profile_from_row(row)
                failure_profile = (
                    dict(prior_profile)
                    if prior_profile is not None
                    else {
                        "schema_ref": (
                            "meta-research/harness-failed-transport-profile/v1"
                        ),
                        "harness_family": str(row.harness_family),
                        "run_ref": str(row.run_ref),
                    }
                )
                if terminal_proof_diagnostic is not None:
                    failure_profile["terminal_proof_diagnostic"] = {
                        "provider_operation_ref": operation_ref,
                        "reasons": list(terminal_proof_diagnostic),
                    }
                if not unknown and preparation_failed:
                    facts = list(failure_profile.get("provider_preparation_failures", []))
                    facts.append({"provider_operation_ref": operation_ref, "run_ref": str(row.run_ref),
                        "attempt_ref": str(row.attempt_ref), "root_session_ref": str(row.root_session_ref),
                        "fence_ref": str(row.fence_ref), "failure_code": code})
                    failure_profile["provider_preparation_failures"] = facts
                    failure_profile.setdefault("provider_transport_receipts", [])
                elif not unknown:
                    prior_receipts = failure_profile.get(
                        "provider_transport_receipts"
                    )
                    if prior_receipts is None:
                        receipt_rows: list[object] = []
                    elif isinstance(prior_receipts, list):
                        receipt_rows = list(prior_receipts)
                    else:
                        raise AgentRuntimeHarnessError(
                            "harness_profile_corrupt"
                        )
                    receipt_row = {
                        "provider_operation_ref": operation_ref,
                        **transport_receipt,
                    }
                    existing_receipts = [
                        item
                        for item in receipt_rows
                        if isinstance(item, dict)
                        and item.get("provider_operation_ref") == operation_ref
                    ]
                    if existing_receipts and existing_receipts != [receipt_row]:
                        raise AgentRuntimeHarnessError(
                            "harness_profile_conflict"
                        )
                    if not existing_receipts:
                        receipt_rows.append(receipt_row)
                    failure_profile["provider_transport_receipts"] = receipt_rows
                failure_profile_json = canonical_json(failure_profile)
                failure_profile_hash = canonical_hash(failure_profile)
            connection.execute(
                text(
                    "UPDATE ar_harness_runs SET status = :status, failure_code "
                    "= :code, profile_json = CASE WHEN :profile_json IS NULL "
                    "THEN profile_json ELSE :profile_json END, profile_hash = "
                    "CASE WHEN :profile_hash IS NULL THEN profile_hash ELSE "
                    ":profile_hash END, native_session_ref = COALESCE(:native_session_ref, native_session_ref), updated_at = :now, completed_at = "
                    ":completed_at "
                    "WHERE run_ref = :run_ref"
                ),
                {
                    "status": run_status,
                    "code": code,
                    "now": now,
                    "completed_at": None if unknown else now,
                    "run_ref": str(row.run_ref),
                    "profile_json": failure_profile_json,
                    "profile_hash": failure_profile_hash,
                    "native_session_ref": stopped_native,
                },
            )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_operation_failed",
                {
                    "run_ref": str(row.run_ref),
                    "operation_ref": operation_ref,
                    "status": operation_status,
                    "failure_code": code,
                    "native_session_ref": stopped_native,
                },
            )
            if terminal_ceiling:
                assert runtime_effect is not None
                assert transport_receipt is not None
                receipt_hash = canonical_hash(transport_receipt)
                for effect in (runtime_effect, *predecessor_effects):
                    record_runtime_boundary(
                        connection,
                        identity=effect,
                        boundary="permanent_fence",
                        owner_evidence_ref="harness_provider_ceiling_"
                        + canonical_hash(
                            {
                                "responsibility_ref": effect.responsibility_ref,
                                "failure_code": code,
                                "transport_receipt_hash": receipt_hash,
                            }
                        ),
                    )
                if row.target_ref is not None:
                    recovery_ref = target_provider_ceiling_recovery_ref(
                        request_ref=str(row.request_ref),
                        run_ref=str(row.run_ref),
                        attempt_ref=str(row.attempt_ref),
                        fence_ref=str(row.fence_ref),
                        operation_ref=operation_ref,
                        failure_code=code,
                    )
                    evidence_sequence = int(
                        connection.execute(
                            text(
                                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM "
                                "ar_harness_evidence_events WHERE "
                                "operation_ref = :operation_ref"
                            ),
                            {"operation_ref": operation_ref},
                        ).scalar_one()
                    )
                    evidence = _target_provider_ceiling_evidence_event(
                        recovery_ref=recovery_ref,
                        target_ref=str(row.target_ref),
                        target_run_ref=str(row.run_ref),
                        old_root_session_ref=str(row.root_session_ref),
                        old_attempt_ref=str(row.attempt_ref),
                        old_fence_ref=str(row.fence_ref),
                        failed_operation_ref=operation_ref,
                        failed_operation_generation=int(row.generation),
                        invocation_hash=str(
                            connection.execute(
                                text(
                                    "SELECT invocation_hash FROM "
                                    "ar_harness_provider_operations WHERE "
                                    "operation_ref = :operation_ref"
                                ),
                                {"operation_ref": operation_ref},
                            ).scalar_one()
                        ),
                        failure_code=code,
                        transport_receipt=transport_receipt,
                        runtime_effects=(
                            runtime_effect,
                            *predecessor_effects,
                        ),
                        sequence=evidence_sequence,
                    )
                    connection.execute(
                        text(
                            "INSERT INTO ar_harness_evidence_events "
                            "(event_ref, operation_ref, sequence, "
                            "summary_json, summary_hash, recorded_at) VALUES "
                            "(:event_ref, :operation_ref, :sequence, "
                            ":summary_json, :summary_hash, :recorded_at)"
                        ),
                        {
                            "event_ref": evidence["event_ref"],
                            "operation_ref": operation_ref,
                            "sequence": evidence_sequence,
                            "summary_json": canonical_json(evidence),
                            "summary_hash": canonical_hash(evidence),
                            "recorded_at": now,
                        },
                    )
                self._feed.record(
                    connection,
                    "agent_runtime.harness_provider_ceiling",
                    {
                        "run_ref": str(row.run_ref),
                        "attempt_ref": str(row.attempt_ref),
                        "fence_ref": str(row.fence_ref),
                        "operation_ref": operation_ref,
                        "failure_code": code,
                        "transport_receipt_hash": receipt_hash,
                        "status": "durable_waiting",
                        "boundary": "permanent_fence",
                    },
                )
            if not unknown and not terminal_ceiling and row.target_ref is not None:
                consecutive_failures = int(
                    connection.execute(
                        text(
                            "SELECT COUNT(*) FROM "
                            "ar_harness_provider_operations WHERE run_ref = "
                            ":run_ref AND status = 'failed' AND generation > "
                            "COALESCE((SELECT MAX(generation) FROM "
                            "ar_harness_provider_operations WHERE run_ref = "
                            ":run_ref AND status = 'executed'), 0)"
                        ),
                        {"run_ref": str(row.run_ref)},
                    ).scalar_one()
                )
                if consecutive_failures < 1:
                    raise AgentRuntimeHarnessError(
                        "target_root_failure_recovery_unsafe"
                    )
                retry = AgentRuntimeHarnessRetry(
                    request_ref=str(row.request_ref),
                    target_ref=str(row.target_ref),
                    target_run_ref=str(row.run_ref),
                    operation_generation=int(row.generation),
                    failure_code=code,
                    consecutive_failures=consecutive_failures,
                    circuit_open=(code in _AUTH_CIRCUIT_CODES and consecutive_failures >= 2),
                    failed_at=now,
                    next_retry_at=(
                        now
                        + _target_root_retry_delay(consecutive_failures, failure_code=code)
                    ),
                )
        return retry

    def reserve_provider_ceiling_successor(
        self, request_ref: str
    ) -> AgentRuntimeHarnessRun:
        """Rotate a non-Target Attempt only after a signed operation ceiling."""

        if not isinstance(request_ref, str) or not request_ref:
            raise AgentRuntimeHarnessError("provider_ceiling_recovery_invalid")
        now = time.time()
        with self._database.write() as connection:
            row = connection.execute(
                text(
                    "SELECT runs.*, bindings.target_ref, operations.operation_ref "
                    "AS provider_operation_ref, operations.status AS "
                    "provider_operation_status, operations.outcome_code AS "
                    "provider_outcome_code FROM ar_harness_runs AS runs LEFT "
                    "JOIN ar_target_harness_admissions AS bindings ON "
                    "bindings.target_run_ref = runs.run_ref LEFT JOIN "
                    "ar_harness_provider_operations AS operations ON "
                    "operations.run_ref = runs.run_ref AND "
                    "operations.generation = (SELECT MAX(latest.generation) "
                    "FROM ar_harness_provider_operations AS latest WHERE "
                    "latest.run_ref = runs.run_ref) WHERE runs.request_ref = "
                    ":request_ref"
                ),
                {"request_ref": request_ref},
            ).first()
            if (
                row is None
                or row.target_ref is not None
                or row.status != "running"
                or row.failure_code not in _PROVIDER_CEILING_CODES
                or row.provider_operation_status != "failed"
                or row.provider_outcome_code != row.failure_code
            ):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_required"
                )
            generation = int(row.attempt_generation) + 1
            attempt_ref = new_ref("harness_attempt")
            root_session_ref = new_ref("harness_session")
            fence_ref = new_ref("harness_fence")
            try:
                TypedExecutionFence(
                    run_ref=str(row.run_ref),
                    attempt_ref=attempt_ref,
                    generation=generation,
                    root_session_ref=root_session_ref,
                    fence_ref=fence_ref,
                ).validate()
            except ProviderSupervisorError as error:
                raise AgentRuntimeHarnessError(
                    "harness_execution_fence_invalid"
                ) from error
            connection.execute(
                text(
                    "UPDATE ar_mcp_channel_grants SET status = 'revoked', "
                    "revoked_at = :now WHERE run_ref = :run_ref AND status = "
                    "'current'"
                ),
                {"now": now, "run_ref": str(row.run_ref)},
            )
            transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET attempt_ref = :attempt_ref, "
                    "attempt_generation = :generation, root_session_ref = "
                    ":root_session_ref, native_session_ref = NULL, fence_ref = "
                    ":fence_ref, mcp_binding_json = NULL, mcp_binding_hash = "
                    "NULL, profile_json = NULL, profile_hash = NULL, status = "
                    "'admitting', failure_code = 'provider_ceiling_recovery_pending', "
                    "completed_at = NULL, updated_at = :now WHERE run_ref = "
                    ":run_ref AND attempt_ref = :old_attempt_ref AND fence_ref "
                    "= :old_fence_ref AND status = 'running'"
                ),
                {
                    "attempt_ref": attempt_ref,
                    "generation": generation,
                    "root_session_ref": root_session_ref,
                    "fence_ref": fence_ref,
                    "now": now,
                    "run_ref": str(row.run_ref),
                    "old_attempt_ref": str(row.attempt_ref),
                    "old_fence_ref": str(row.fence_ref),
                },
            )
            if transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_conflict"
                )
            self._record_owner_change(
                connection,
                "agent_runtime.harness_provider_ceiling_recovered",
                {
                    "run_ref": str(row.run_ref),
                    "retired_attempt_ref": str(row.attempt_ref),
                    "retired_fence_ref": str(row.fence_ref),
                    "provider_operation_ref": str(row.provider_operation_ref),
                    "attempt_ref": attempt_ref,
                    "fence_ref": fence_ref,
                    "attempt_generation": generation,
                },
            )
        recovered = self.query_run(request_ref)
        if recovered is None:
            raise AgentRuntimeHarnessError(
                "provider_ceiling_recovery_invalid"
            )
        return recovered

    def append_target_root_events(
        self,
        operation_ref: str,
        events: tuple[dict[str, object], ...],
    ) -> None:
        """Append redacted root observations while one Target turn is live.

        The transport may replay the private spool from byte zero after any
        restart.  Exact rows are therefore no-ops; a changed row at the same
        operation sequence fails closed before a feed pointer is emitted.
        Non-display Harness evidence remains owned by ``complete_operation``.
        """

        if (
            not isinstance(operation_ref, str)
            or not operation_ref
            or not isinstance(events, tuple)
            or len(events) > 64
        ):
            raise AgentRuntimeHarnessError("target_root_event_invalid")
        display_events = tuple(
            event for event in events if "target_root_observation" in event
        )
        if not display_events:
            return
        now = time.time()
        with self._database.fenced_write() as connection:
            operation = connection.execute(
                text(
                    "SELECT operations.run_ref, operations.generation, "
                    "operations.status AS operation_status, runs.attempt_ref, "
                    "runs.attempt_generation, runs.root_session_ref, "
                    "runs.native_session_ref, runs.fence_ref, "
                    "admissions.target_ref FROM "
                    "ar_harness_provider_operations AS operations JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = "
                    "operations.run_ref LEFT JOIN "
                    "ar_target_harness_admissions AS admissions ON "
                    "admissions.target_run_ref = runs.run_ref WHERE "
                    "operations.operation_ref = :operation_ref"
                ),
                {"operation_ref": operation_ref},
            ).first()
            if operation is None:
                raise AgentRuntimeHarnessError("target_root_operation_not_found")
            if operation.target_ref is None:
                return
            expected_scope = _target_root_scope_from_row(operation)
            validated: list[tuple[str, int, str, str, int]] = []
            for event in display_events:
                validated.append(
                    _validated_target_root_event(
                        event,
                        expected_scope=expected_scope,
                        expected_native_session_ref=(
                            None
                            if operation.native_session_ref is None
                            else str(operation.native_session_ref)
                        ),
                    )
                )
            inserted = 0
            for (
                event_ref,
                sequence,
                summary_json,
                summary_hash,
                _raw_sequence,
            ) in validated:
                existing = connection.execute(
                    text(
                        "SELECT event_ref, operation_ref, sequence, "
                        "summary_json, summary_hash FROM "
                        "ar_harness_evidence_events WHERE (operation_ref = "
                        ":operation_ref AND sequence = :sequence) OR "
                        "event_ref = :event_ref"
                    ),
                    {
                        "operation_ref": operation_ref,
                        "sequence": sequence,
                        "event_ref": event_ref,
                    },
                ).first()
                if existing is not None:
                    if (
                        str(existing.event_ref) != event_ref
                        or str(existing.operation_ref) != operation_ref
                        or int(existing.sequence) != sequence
                        or str(existing.summary_json) != summary_json
                        or str(existing.summary_hash) != summary_hash
                    ):
                        raise AgentRuntimeHarnessError(
                            "target_root_event_conflict"
                        )
                    continue
                if operation.operation_status not in {
                    "running",
                    "unknown_outcome",
                }:
                    raise AgentRuntimeHarnessError(
                        "target_root_operation_not_current"
                    )
                connection.execute(
                    text(
                        "INSERT INTO ar_harness_evidence_events (event_ref, "
                        "operation_ref, sequence, summary_json, summary_hash, "
                        "recorded_at) VALUES (:event_ref, :operation_ref, "
                        ":sequence, :summary_json, :summary_hash, :recorded_at)"
                    ),
                    {
                        "event_ref": event_ref,
                        "operation_ref": operation_ref,
                        "sequence": sequence,
                        "summary_json": summary_json,
                        "summary_hash": summary_hash,
                        "recorded_at": now,
                    },
                )
                inserted += 1
            if inserted == 0:
                return
            target_ref = str(operation.target_ref)
            target_run_ref = str(operation.run_ref)
            stream_ref = _target_root_stream_ref(
                target_ref=target_ref,
                target_run_ref=target_run_ref,
                attempt_ref=str(operation.attempt_ref),
                attempt_generation=int(operation.attempt_generation),
                root_session_ref=str(operation.root_session_ref),
                fence_ref=str(operation.fence_ref),
            )
            head = connection.execute(
                text(
                    "SELECT operations.generation, events.sequence FROM "
                    "ar_harness_evidence_events AS events JOIN "
                    "ar_harness_provider_operations AS operations ON "
                    "operations.operation_ref = events.operation_ref WHERE "
                    "operations.run_ref = :run_ref AND json_type("
                    "events.summary_json, '$.target_root_observation') = "
                    "'object' AND json_extract(events.summary_json, "
                    "'$.target_root_observation.scope.target_run_ref') = "
                    ":scope_run_ref AND json_extract(events.summary_json, "
                    "'$.target_root_observation.scope.attempt_ref') = "
                    ":scope_attempt_ref AND json_extract(events.summary_json, "
                    "'$.target_root_observation.scope.attempt_generation') = "
                    ":scope_attempt_generation AND json_extract("
                    "events.summary_json, '$.target_root_observation.scope."
                    "root_session_ref') = :scope_root_session_ref AND "
                    "json_extract(events.summary_json, "
                    "'$.target_root_observation.scope.fence_ref') = "
                    ":scope_fence_ref ORDER BY operations.generation DESC, "
                    "events.sequence DESC LIMIT 1"
                ),
                {
                    "run_ref": target_run_ref,
                    "scope_run_ref": expected_scope["target_run_ref"],
                    "scope_attempt_ref": expected_scope["attempt_ref"],
                    "scope_attempt_generation": expected_scope[
                        "attempt_generation"
                    ],
                    "scope_root_session_ref": expected_scope[
                        "root_session_ref"
                    ],
                    "scope_fence_ref": expected_scope["fence_ref"],
                },
            ).one()
            head_cursor = _encode_target_root_cursor(
                stream_ref,
                int(head.generation),
                int(head.sequence) - _TARGET_ROOT_OBSERVATION_SEQUENCE_BASE,
            )
            self._record_owner_change(
                connection,
                "agent_runtime.target_root_observations_available",
                {
                    "target_ref": target_ref,
                    "target_run_ref": target_run_ref,
                    "stream_ref": stream_ref,
                    "head_cursor": head_cursor,
                },
            )

    def query_target_root_observations(
        self,
        target_ref: str,
        *,
        after_cursor: str | None = None,
        limit: int = 128,
    ) -> TargetRootObservationPage:
        if (
            not isinstance(target_ref, str)
            or not target_ref
            or not isinstance(limit, int)
            or isinstance(limit, bool)
            or not 1 <= limit <= 256
        ):
            raise AgentRuntimeHarnessError("target_root_observation_query_invalid")
        with self._database.read() as connection:
            runs = connection.execute(
                text(
                    "SELECT runs.run_ref, runs.attempt_ref, "
                    "runs.attempt_generation, runs.root_session_ref, "
                    "runs.native_session_ref, runs.fence_ref, runs.status, runs.profile_json, runs.profile_hash, "
                    "(SELECT MAX(generation) FROM ar_harness_provider_operations "
                    "WHERE run_ref = runs.run_ref) AS latest_generation "
                    "FROM ar_target_harness_admissions AS admissions JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = "
                    "admissions.target_run_ref WHERE admissions.target_ref = "
                    ":target_ref ORDER BY runs.created_at DESC, runs.run_ref DESC"
                ),
                {"target_ref": target_ref},
            ).all()
            if not runs:
                raise AgentRuntimeHarnessError(
                    "target_root_observation_target_not_found"
                )
            if len(runs) != 1:
                raise AgentRuntimeHarnessError(
                    "target_root_observation_target_ambiguous"
                )
            run = runs[0]
            target_run_ref = str(run.run_ref)
            attempt_ref = str(run.attempt_ref)
            attempt_generation = int(run.attempt_generation)
            root_session_ref = str(run.root_session_ref)
            fence_ref = str(run.fence_ref)
            stream_ref = _target_root_stream_ref(
                target_ref=target_ref,
                target_run_ref=target_run_ref,
                attempt_ref=attempt_ref,
                attempt_generation=attempt_generation,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
            )
            after_generation, after_sequence = _decode_target_root_cursor(
                after_cursor, expected_stream_ref=stream_ref
            )
            scope_parameters = {
                "run_ref": target_run_ref,
                "scope_run_ref": target_run_ref,
                "scope_attempt_ref": attempt_ref,
                "scope_attempt_generation": attempt_generation,
                "scope_root_session_ref": root_session_ref,
                "scope_fence_ref": fence_ref,
            }
            scope_predicate = (
                "operations.run_ref = :run_ref AND json_type("
                "events.summary_json, '$.target_root_observation') = "
                "'object' AND json_extract(events.summary_json, "
                "'$.target_root_observation.scope.target_run_ref') = "
                ":scope_run_ref AND json_extract(events.summary_json, "
                "'$.target_root_observation.scope.attempt_ref') = "
                ":scope_attempt_ref AND json_extract(events.summary_json, "
                "'$.target_root_observation.scope.attempt_generation') = "
                ":scope_attempt_generation AND json_extract("
                "events.summary_json, '$.target_root_observation.scope."
                "root_session_ref') = :scope_root_session_ref AND "
                "json_extract(events.summary_json, "
                "'$.target_root_observation.scope.fence_ref') = "
                ":scope_fence_ref"
            )
            head = connection.execute(
                text(
                    "SELECT operations.generation, events.sequence FROM "
                    "ar_harness_evidence_events AS events JOIN "
                    "ar_harness_provider_operations AS operations ON "
                    "operations.operation_ref = events.operation_ref WHERE "
                    + scope_predicate
                    + " ORDER BY operations.generation DESC, events.sequence "
                    "DESC LIMIT 1"
                ),
                scope_parameters,
            ).first()
            rows = connection.execute(
                text(
                    "SELECT events.event_ref, events.operation_ref, "
                    "events.sequence, events.summary_json, events.summary_hash, "
                    "events.recorded_at, operations.generation FROM "
                    "ar_harness_evidence_events AS events JOIN "
                    "ar_harness_provider_operations AS operations ON "
                    "operations.operation_ref = events.operation_ref WHERE "
                    + scope_predicate
                    + " AND (operations.generation > :generation OR "
                    "(operations.generation = :generation AND events.sequence "
                    "> :stored_sequence)) ORDER BY operations.generation, "
                    "events.sequence LIMIT :scan_limit"
                ),
                {
                    **scope_parameters,
                    "generation": after_generation,
                    "stored_sequence": (
                        _TARGET_ROOT_OBSERVATION_SEQUENCE_BASE + after_sequence
                    ),
                    "scan_limit": min(limit + 1, 257),
                },
            ).all()
            # Native provider sessions belong to an operation. A failed fresh
            # turn can be followed by a different native session on the same
            # logical root; the current run head must not rewrite its history.
            # Read the whole operation's accepted observation identity so a
            # conflicting native outside this page is still rejected.
            operation_natives = connection.execute(
                text(
                    "SELECT operations.operation_ref, operations.generation, "
                    "COUNT(*) AS observation_count, "
                    "COUNT(json_extract(events.summary_json, "
                    "'$.target_root_observation.root_native_session_ref')) "
                    "AS native_value_count, "
                    "COUNT(DISTINCT json_extract(events.summary_json, "
                    "'$.target_root_observation.root_native_session_ref')) "
                    "AS native_count, MIN(json_extract(events.summary_json, "
                    "'$.target_root_observation.root_native_session_ref')) "
                    "AS native_session_ref FROM ar_harness_evidence_events "
                    "AS events JOIN ar_harness_provider_operations AS operations "
                    "ON operations.operation_ref = events.operation_ref WHERE "
                    + scope_predicate
                    + " GROUP BY operations.operation_ref, operations.generation"
                ),
                scope_parameters,
            ).all()

        expected_scope = {
            "schema_ref": "meta-research/target-root-observation-scope/v1",
            "target_run_ref": target_run_ref,
            "attempt_ref": attempt_ref,
            "attempt_generation": attempt_generation,
            "root_session_ref": root_session_ref,
            "fence_ref": fence_ref,
        }
        native_session_ref = (
            None if run.native_session_ref is None else str(run.native_session_ref)
        )
        native_by_operation: dict[str, str] = {}
        for operation in operation_natives:
            operation_native = operation.native_session_ref
            if (
                int(operation.native_count) != 1
                or operation.native_value_count != operation.observation_count
                or not isinstance(operation_native, str)
                or not operation_native
                or (
                    operation.generation == run.latest_generation
                    and native_session_ref is not None
                    and operation_native != native_session_ref
                )
            ):
                raise AgentRuntimeHarnessError(
                    "target_root_observation_integrity_invalid"
                )
            native_by_operation[str(operation.operation_ref)] = operation_native
        items: list[TargetRootObservation] = []
        page_bytes = 0
        has_more = False
        for index, row in enumerate(rows):
            item = _target_root_observation_from_row(
                row,
                expected_scope=expected_scope,
                expected_native_session_ref=native_by_operation[
                    str(row.operation_ref)
                ],
                stream_ref=stream_ref,
            )
            encoded_bytes = len(item.text.encode("utf-8"))
            if len(items) >= limit or page_bytes + encoded_bytes > 256 * 1024:
                has_more = True
                break
            items.append(item)
            page_bytes += encoded_bytes
            has_more = index + 1 < len(rows)
        head_cursor = None
        if head is not None:
            head_cursor = _encode_target_root_cursor(
                stream_ref,
                int(head.generation),
                int(head.sequence) - _TARGET_ROOT_OBSERVATION_SEQUENCE_BASE,
            )
        next_cursor = (
            items[-1].cursor if items else after_cursor
        )
        return TargetRootObservationPage(
            target_ref=target_ref,
            target_run_ref=target_run_ref,
            attempt_ref=attempt_ref,
            attempt_generation=attempt_generation,
            root_session_ref=root_session_ref,
            native_session_ref=native_session_ref,
            fence_ref=fence_ref,
            stream_ref=stream_ref,
            status=_target_root_observation_status(str(run.status)),
            items=tuple(items),
            next_cursor=next_cursor,
            head_cursor=head_cursor,
            has_more=has_more,
            terminal_proof_diagnostic=(_profile_from_row(run) or {}).get("terminal_proof_diagnostic"),
        )

    def query_target_root_completion_evidence(
        self, target_ref: str
    ) -> TargetRootCompletionEvidence | None:
        """Return the final closed root message from one executed Target turn."""

        if not isinstance(target_ref, str) or not target_ref:
            raise AgentRuntimeHarnessError(
                "target_root_completion_evidence_invalid"
            )
        with self._database.read() as connection:
            runs = connection.execute(
                text(
                    "SELECT runs.run_ref, runs.attempt_ref, "
                    "runs.attempt_generation, runs.root_session_ref, "
                    "runs.native_session_ref, runs.fence_ref FROM "
                    "ar_target_harness_admissions AS admissions JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = "
                    "admissions.target_run_ref WHERE admissions.target_ref = "
                    ":target_ref ORDER BY runs.created_at DESC, runs.run_ref DESC"
                ),
                {"target_ref": target_ref},
            ).all()
            if not runs:
                raise AgentRuntimeHarnessError(
                    "target_root_observation_target_not_found"
                )
            if len(runs) != 1:
                raise AgentRuntimeHarnessError(
                    "target_root_observation_target_ambiguous"
                )
            run = runs[0]
            if run.native_session_ref is None:
                return None
            operation = connection.execute(
                text(
                    "SELECT operation_ref, generation, status FROM "
                    "ar_harness_provider_operations WHERE run_ref = :run_ref "
                    "ORDER BY generation DESC LIMIT 1"
                ),
                {"run_ref": str(run.run_ref)},
            ).first()
            if operation is None or operation.status != "executed":
                return None
            rows = connection.execute(
                text(
                    "SELECT event_ref, sequence, summary_json, summary_hash, "
                    "recorded_at FROM ar_harness_evidence_events WHERE "
                    "operation_ref = :operation_ref AND json_type("
                    "summary_json, '$.target_root_observation') IS NULL "
                    "ORDER BY sequence"
                ),
                {"operation_ref": str(operation.operation_ref)},
            ).all()
        if not rows:
            return None
        expected_scope = {
            "schema_ref": "meta-research/target-root-observation-scope/v1",
            "target_run_ref": str(run.run_ref),
            "attempt_ref": str(run.attempt_ref),
            "attempt_generation": int(run.attempt_generation),
            "root_session_ref": str(run.root_session_ref),
            "fence_ref": str(run.fence_ref),
            "native_session_ref": str(run.native_session_ref),
        }
        decoded_rows: list[tuple[object, dict[str, object]]] = []
        for row in rows:
            try:
                event = json.loads(str(row.summary_json))
            except (TypeError, json.JSONDecodeError) as error:
                raise AgentRuntimeHarnessError(
                    "target_root_completion_evidence_invalid"
                ) from error
            if (
                not isinstance(event, dict)
                or event.get("event_ref") != str(row.event_ref)
                or event.get("sequence") != int(row.sequence)
                or canonical_json(event) != str(row.summary_json)
                or canonical_hash(event) != str(row.summary_hash)
            ):
                raise AgentRuntimeHarnessError(
                    "target_root_completion_evidence_invalid"
                )
            decoded_rows.append((row, event))
        root_messages = [
            (row, event)
            for row, event in decoded_rows
            if event.get("target_root_agent_message") is True
            and event.get("actor_session_ref") == str(run.native_session_ref)
            and _target_root_scope_matches(
                event.get("target_run_scope"), expected_scope
            )
        ]
        if not root_messages:
            return None
        candidate_row, candidate_event = root_messages[-1]
        last_row, last_event = decoded_rows[-1]
        if (
            last_event.get("target_root_terminal") is not True
            or int(last_row.sequence) <= int(candidate_row.sequence)
            or not _target_root_scope_matches(
                last_event.get("target_run_scope"), expected_scope
            )
        ):
            raise AgentRuntimeHarnessError(
                "target_root_completion_evidence_invalid"
            )
        binding = candidate_event.get("target_root_completion_binding")
        if isinstance(binding, dict):
            scope = candidate_event.get("target_run_scope")
            final_text = binding.get("final_text")
            final_text_sha256 = binding.get("final_text_sha256")
            final_text_bytes = binding.get("final_text_bytes")
            workspace_ref = binding.get("workspace_ref")
            scope_workspace_ref = (
                scope.get("target_workspace_ref")
                if isinstance(scope, dict)
                else None
            )
            try:
                encoded_final_text = (
                    final_text.encode("utf-8")
                    if isinstance(final_text, str)
                    else b""
                )
            except UnicodeError as error:
                raise AgentRuntimeHarnessError(
                    "target_root_completion_evidence_invalid"
                ) from error
            if (
                set(binding)
                != {
                    "schema_ref",
                    "final_text",
                    "final_text_sha256",
                    "final_text_bytes",
                    "workspace_ref",
                }
                or binding.get("schema_ref")
                != TARGET_COMPLETION_BINDING_SCHEMA
                or not encoded_final_text
                or not isinstance(final_text_bytes, int)
                or isinstance(final_text_bytes, bool)
                or final_text_bytes != len(encoded_final_text)
                or not isinstance(final_text_sha256, str)
                or final_text_sha256
                != hashlib.sha256(encoded_final_text).hexdigest()
                or not isinstance(workspace_ref, str)
                or not workspace_ref
                or scope_workspace_ref != workspace_ref
                or not isinstance(last_event.get("target_run_scope"), dict)
                or last_event["target_run_scope"].get(
                    "target_workspace_ref"
                )
                != workspace_ref
            ):
                raise AgentRuntimeHarnessError(
                    "target_root_completion_evidence_invalid"
                )
        else:
            raise AgentRuntimeHarnessError(
                "target_root_completion_evidence_invalid"
            )
        return TargetRootCompletionEvidence(
            target_ref=target_ref,
            target_run_ref=str(run.run_ref),
            attempt_ref=str(run.attempt_ref),
            attempt_generation=int(run.attempt_generation),
            root_session_ref=str(run.root_session_ref),
            native_session_ref=str(run.native_session_ref),
            fence_ref=str(run.fence_ref),
            operation_ref=str(operation.operation_ref),
            operation_generation=int(operation.generation),
            evidence_ref=str(candidate_row.event_ref),
            evidence_sequence=int(candidate_row.sequence),
            observed_at=float(candidate_row.recorded_at),
            workspace_ref=workspace_ref,
            final_text=final_text,
            final_text_sha256=final_text_sha256,
        )

    def verify_target_root_completion_evidence(
        self,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> str:
        """Re-open the issuer ledger and bind finalization to exact evidence."""

        if (
            type(handle) is not TargetWorkHandle
            or type(evidence) is not TargetRootCompletionEvidence
        ):
            raise AgentRuntimeHarnessError(
                "target_root_completion_evidence_invalid"
            )
        current = self.query_target_root_completion_evidence(handle.target_ref)
        if (
            current is None
            or current != evidence
            or current.target_ref != handle.target_ref
            or current.target_run_ref != handle.target_run_ref
            or current.root_session_ref != handle.root_session_ref
            or current.attempt_ref != handle.execution_attempt_ref
            or current.fence_ref != handle.execution_fence_ref
        ):
            raise AgentRuntimeHarnessError(
                "target_root_completion_evidence_invalid"
            )
        return canonical_hash(projection_plain_value(current))

    def complete_operation(
        self,
        *,
        operation_ref: str,
        run_ref: str,
        native_session_ref: str,
        profile: dict[str, object],
        evidence_events: tuple[dict[str, object], ...],
        delivered_scope_json: str | None = None,
    ) -> None:
        now = time.time()
        profile_json = canonical_json(profile)
        validated_events: list[tuple[str, int, str, str]] = []
        for event in evidence_events:
            event_ref = event.get("event_ref")
            sequence = event.get("sequence")
            if (
                not isinstance(event_ref, str)
                or not isinstance(sequence, int)
                or isinstance(sequence, bool)
            ):
                raise AgentRuntimeHarnessError("harness_evidence_invalid")
            summary_json = canonical_json(event)
            validated_events.append(
                (event_ref, sequence, summary_json, canonical_hash(event))
            )
        with self._database.write() as connection:
            for event_ref, sequence, summary_json, summary_hash in validated_events:
                existing = connection.execute(
                    text(
                        "SELECT event_ref, operation_ref, sequence, "
                        "summary_json, summary_hash FROM "
                        "ar_harness_evidence_events WHERE (operation_ref = "
                        ":operation_ref AND sequence = :sequence) OR "
                        "event_ref = :event_ref"
                    ),
                    {
                        "operation_ref": operation_ref,
                        "sequence": sequence,
                        "event_ref": event_ref,
                    },
                ).first()
                if existing is not None:
                    if (
                        str(existing.event_ref) != event_ref
                        or str(existing.operation_ref) != operation_ref
                        or int(existing.sequence) != sequence
                        or str(existing.summary_json) != summary_json
                        or str(existing.summary_hash) != summary_hash
                    ):
                        raise AgentRuntimeHarnessError(
                            "harness_evidence_conflict"
                        )
                    continue
                connection.execute(
                    text(
                        "INSERT INTO ar_harness_evidence_events (event_ref, "
                        "operation_ref, sequence, summary_json, summary_hash, "
                        "recorded_at) VALUES (:event_ref, :operation_ref, "
                        ":sequence, :summary_json, :summary_hash, :now)"
                    ),
                    {
                        "event_ref": event_ref,
                        "operation_ref": operation_ref,
                        "sequence": sequence,
                        "summary_json": summary_json,
                        "summary_hash": summary_hash,
                        "now": now,
                    },
                )
            operation_transition = connection.execute(
                text(
                    "UPDATE ar_harness_provider_operations SET status = "
                    "'executed', outcome_code = NULL, completed_at = :now, "
                    "delivered_scope_json = COALESCE(:delivered_scope_json, delivered_scope_json) WHERE "
                    "operation_ref = :operation_ref AND status = 'running'"
                ),
                {
                    "now": now,
                    "delivered_scope_json": delivered_scope_json,
                    "operation_ref": operation_ref,
                },
            )
            if operation_transition.rowcount != 1:
                raise AgentRuntimeHarnessError(
                    "harness_operation_state_conflict"
                )
            run_transition = connection.execute(
                text(
                    "UPDATE ar_harness_runs SET native_session_ref = "
                    ":native_session_ref, profile_json = :profile_json, "
                    "profile_hash = :profile_hash, status = 'executed', "
                    "failure_code = NULL, updated_at = :now, completed_at = "
                    ":now WHERE run_ref = :run_ref AND status = 'running'"
                ),
                {
                    "native_session_ref": native_session_ref,
                    "profile_json": profile_json,
                    "profile_hash": canonical_hash(profile),
                    "now": now,
                    "run_ref": run_ref,
                },
            )
            if run_transition.rowcount != 1:
                raise AgentRuntimeHarnessError("harness_turn_state_conflict")
            self._record_owner_change(
                connection,
                "agent_runtime.harness_operation_completed",
                {
                    "run_ref": run_ref,
                    "operation_ref": operation_ref,
                    "profile_hash": canonical_hash(profile),
                },
            )

    def query_profile(self, run_ref: str) -> dict[str, object] | None:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT profile_json, profile_hash FROM ar_harness_runs "
                    "WHERE run_ref = :run_ref"
                ),
                {"run_ref": run_ref},
            ).one()
        return _profile_from_row(row)

    def query_profiles(self) -> list[dict[str, object]]:
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT profile_json, profile_hash FROM ar_harness_runs "
                    "WHERE profile_json IS NOT NULL ORDER BY created_at, run_ref"
                )
            ).all()
        return [cast(dict[str, object], _profile_from_row(row)) for row in rows]

    def query_status_records(
        self,
    ) -> tuple[
        tuple[AgentRuntimeHarnessRun, ...],
        tuple[AgentRuntimeHarnessOperation, ...],
    ]:
        with self._database.read() as connection:
            run_rows = connection.execute(
                text(
                    "SELECT * FROM ar_harness_runs ORDER BY created_at DESC, "
                    "run_ref DESC"
                )
            ).all()
            operation_rows = connection.execute(
                text(
                    "SELECT operations.*, runs.harness_family FROM "
                    "ar_harness_provider_operations AS operations JOIN "
                    "ar_harness_runs AS runs ON runs.run_ref = operations.run_ref "
                    "ORDER BY runs.created_at DESC, operations.generation DESC"
                )
            ).all()
        return (
            tuple(_run_from_row(row) for row in run_rows),
            tuple(_operation_from_row(row) for row in operation_rows),
        )

    def channel_is_current(self, token_hash: str) -> bool:
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT 1 FROM ar_mcp_channel_grants WHERE token_hash = "
                    ":token_hash AND status = 'current'"
                ),
                {"token_hash": token_hash},
            ).fetchone()
        return row is not None

    def _recover_interrupted_operations(self) -> None:
        now = time.time()
        with self._database.write() as connection:
            interrupted = connection.execute(
                text(
                    "SELECT COUNT(*) FROM ar_harness_provider_operations "
                    "WHERE status = 'running'"
                )
            ).scalar_one()
            admitting = connection.execute(
                text(
                    "SELECT COUNT(*) FROM ar_harness_runs WHERE status = "
                    "'admitting' AND (failure_code IS NULL OR failure_code != "
                    ":recovery_marker)"
                ),
                {"recovery_marker": TARGET_ROOT_RECOVERY_PENDING_CODE},
            ).scalar_one()
            if int(interrupted) > 0:
                connection.execute(
                    text(
                        "UPDATE ar_harness_runs SET status = CASE WHEN status "
                        "= 'suspended' THEN 'suspended' ELSE 'running' END, "
                        "failure_code = 'provider_outcome_unknown', updated_at "
                        "= :now, completed_at = NULL WHERE run_ref IN (SELECT "
                        "run_ref FROM ar_harness_provider_operations WHERE "
                        "status = 'running')"
                    ),
                    {"now": now},
                )
                connection.execute(
                    text(
                        "UPDATE ar_harness_provider_operations SET status = "
                        "'unknown_outcome', outcome_code = "
                        "'provider_outcome_unknown', completed_at = NULL WHERE "
                        "status = 'running'"
                    ),
                    {"now": now},
                )
            if int(admitting) > 0:
                connection.execute(
                    text(
                        "UPDATE ar_harness_runs SET failure_code = "
                        "'mcp_channel_admission_interrupted', updated_at = "
                        ":now, completed_at = NULL WHERE status = 'admitting' "
                        "AND (failure_code IS NULL OR failure_code != "
                        ":recovery_marker)"
                    ),
                    {
                        "now": now,
                        "recovery_marker": TARGET_ROOT_RECOVERY_PENDING_CODE,
                    },
                )
            if int(interrupted) > 0 or int(admitting) > 0:
                self._record_owner_change(
                    connection,
                    "agent_runtime.harness_recovered",
                    {
                        "unknown_operation_count": int(interrupted),
                        "recoverable_admission_count": int(admitting),
                    },
                )

    def _insert_channel_grant(
        self,
        connection,
        *,
        run_ref: str,
        grant_ref: str,
        server_instance_ref: str,
        token_hash: str,
        scope_json: str,
        scope_hash: str,
        now: float,
    ) -> None:
        if len(token_hash) != 64 or len(scope_hash) != 64:
            raise AgentRuntimeHarnessError("mcp_channel_scope_invalid")
        connection.execute(
            text(
                "INSERT INTO ar_mcp_channel_grants (grant_ref, run_ref, "
                "server_instance_ref, token_hash, scope_json, scope_hash, "
                "status, issued_at, revoked_at) VALUES (:grant_ref, :run_ref, "
                ":server_instance_ref, :token_hash, :scope_json, :scope_hash, "
                "'current', :now, NULL)"
            ),
            {
                "grant_ref": grant_ref,
                "run_ref": run_ref,
                "server_instance_ref": server_instance_ref,
                "token_hash": token_hash,
                "scope_json": scope_json,
                "scope_hash": scope_hash,
                "now": now,
            },
        )

    def _record_owner_change(
        self,
        connection,
        event_type: str,
        payload: dict[str, object],
    ) -> None:
        connection.execute(
            text(
                "UPDATE agent_runtime_state SET revision = revision + 1 "
                "WHERE singleton = 'owner'"
            )
        )
        self._feed.record(connection, event_type, payload)


def _validate_target_root_recovery_admission(
    row,
    run: AgentRuntimeHarnessRun,
) -> None:
    try:
        full_conformance = json.loads(str(row.bound_full_conformance_json))
    except (TypeError, ValueError) as error:
        raise AgentRuntimeHarnessError(
            "target_harness_admission_integrity_invalid"
        ) from error
    request = run.request
    if (
        not isinstance(full_conformance, dict)
        or canonical_json(full_conformance)
        != str(row.bound_full_conformance_json)
        or canonical_hash(full_conformance)
        != str(row.bound_full_conformance_hash)
        or row.bound_request_ref != run.request_ref
        or row.bound_idempotency_key != run.idempotency_key
        or row.bound_request_hash != run.request_hash
        or row.bound_harness_family != run.harness_family
        or row.bound_model_ref != run.model_ref
        or row.bound_auth_profile_ref != run.auth_profile_ref
        or row.launch_target_ref != row.bound_target_ref
        or row.launch_target_run_ref != run.run_ref
        or row.launch_status != "admitted"
        or request.get("request_ref") != run.request_ref
        or request.get("target_ref") != row.bound_target_ref
        or request.get("target_run_ref") != run.run_ref
        or request.get("harness_family") != run.harness_family
        or request.get("model_ref") != run.model_ref
        or request.get("auth_profile_ref") != run.auth_profile_ref
        or request.get("full_conformance_binding") != full_conformance
        or request.get("full_conformance_binding_hash")
        != row.bound_full_conformance_hash
        or request.get("target_scope_binding_hash")
        != row.bound_target_scope_hash
        or not isinstance(row.bound_target_scope_hash, str)
        or len(str(row.bound_target_scope_hash)) != 64
    ):
        raise AgentRuntimeHarnessError(
            "target_harness_admission_integrity_invalid"
        )


def _validate_target_root_recovery_scope(
    row,
    run: AgentRuntimeHarnessRun,
    *,
    operation_count: int,
    latest_operation,
    frontier,
    lifecycle,
) -> None:
    if operation_count == 0:
        if (
            latest_operation is not None
            or run.native_session_ref is not None
            or frontier is not None
            or lifecycle is not None
        ):
            raise AgentRuntimeHarnessError(
                "target_root_failure_recovery_unsafe"
            )
        return
    if latest_operation is None or frontier is None or lifecycle is None:
        raise AgentRuntimeHarnessError("target_root_failure_recovery_unsafe")
    try:
        handle = json.loads(str(frontier.current_handle_json))
        initial_handle = json.loads(str(lifecycle.initial_handle_json))
    except (TypeError, ValueError) as error:
        raise AgentRuntimeHarnessError(
            "target_root_failure_recovery_unsafe"
        ) from error
    expected_handle_fields = {
        "target_ref",
        "target_run_ref",
        "root_session_ref",
        "execution_attempt_ref",
        "execution_fence_ref",
        "execution_input_binding_ref",
        "execution_input_binding_receipt",
        "accepted_input_target_commit_refs",
        "accepted_input_asset_proofs",
        "recoverable",
    }
    if (
        not isinstance(handle, dict)
        or set(handle) != expected_handle_fields
        or handle.get("target_ref") != row.bound_target_ref
        or handle.get("target_run_ref") != run.run_ref
        or handle.get("root_session_ref") != run.root_session_ref
        or handle.get("execution_attempt_ref") != run.attempt_ref
        or handle.get("execution_fence_ref") != run.fence_ref
        or handle.get("recoverable") is not True
        or canonical_json(handle) != str(frontier.current_handle_json)
        or canonical_hash(handle) != str(frontier.current_handle_hash)
        or initial_handle != handle
        or canonical_json(initial_handle) != str(lifecycle.initial_handle_json)
        or canonical_hash(initial_handle) != str(lifecycle.initial_handle_hash)
        or frontier.launch_ref != row.bound_launch_ref
        or frontier.state != "running"
        or frontier.terminal_fact_ref is not None
        or int(frontier.state_revision) < 1
        or bool(frontier.currentness_known) is not True
        or bool(frontier.current) is not True
        or lifecycle.target_ref != row.bound_target_ref
        or lifecycle.launch_ref != row.bound_launch_ref
        or lifecycle.target_run_ref != run.run_ref
        or lifecycle.root_session_ref != run.root_session_ref
        or lifecycle.target_attempt_ref != run.attempt_ref
        or lifecycle.target_fence_ref != run.fence_ref
        or lifecycle.status != "running"
        or lifecycle.completion_ref is not None
        or lifecycle.cancel_ref is not None
        or lifecycle.cancel_reason is not None
        or lifecycle.cancel_requested_at is not None
        or lifecycle.cancelled_at is not None
    ):
        raise AgentRuntimeHarnessError("target_root_failure_recovery_unsafe")


def _target_root_reopened_status(
    run: AgentRuntimeHarnessRun,
    *,
    operation_count: int,
) -> str:
    if operation_count == 0:
        return "admitting"
    return "executed" if run.native_session_ref is not None else "admitted"


def _validate_pending_target_root_recovery(
    connection,
    run: AgentRuntimeHarnessRun,
    *,
    operation_count: int,
    latest_operation,
) -> None:
    current_grants = connection.execute(
        text(
            "SELECT COUNT(*) FROM ar_mcp_channel_grants WHERE run_ref = "
            ":run_ref AND status = 'current'"
        ),
        {"run_ref": run.run_ref},
    ).scalar_one()
    if (
        int(current_grants) != 0
        or (operation_count == 0) != (latest_operation is None)
        or (
            latest_operation is not None
            and (
                str(latest_operation.status) != "failed"
                or latest_operation.completed_at is None
                or not isinstance(latest_operation.outcome_code, str)
                or not latest_operation.outcome_code
            )
        )
    ):
        raise AgentRuntimeHarnessError("target_root_failure_recovery_unsafe")


def _target_root_retry(
    connection,
    *,
    row,
    run: AgentRuntimeHarnessRun,
    operation_count: int,
    latest_operation,
    anchor_at: float,
) -> AgentRuntimeHarnessRetry:
    if operation_count == 0:
        consecutive_failures = 1
        operation_generation = 0
        failure_code = (
            run.failure_code
            if isinstance(run.failure_code, str) and run.failure_code
            else "target_root_admission_failed"
        )
    else:
        if (
            latest_operation is None
            or str(latest_operation.status) != "failed"
            or not isinstance(latest_operation.outcome_code, str)
            or not latest_operation.outcome_code
        ):
            raise AgentRuntimeHarnessError(
                "target_root_failure_recovery_unsafe"
            )
        consecutive_failures = int(
            connection.execute(
                text(
                    "SELECT COUNT(*) FROM ar_harness_provider_operations "
                    "WHERE run_ref = :run_ref AND status = 'failed' AND "
                    "generation > COALESCE((SELECT MAX(generation) FROM "
                    "ar_harness_provider_operations WHERE run_ref = :run_ref "
                    "AND status = 'executed'), 0)"
                ),
                {"run_ref": run.run_ref},
            ).scalar_one()
        )
        operation_generation = int(latest_operation.generation)
        failure_code = str(latest_operation.outcome_code)
    if consecutive_failures < 1:
        raise AgentRuntimeHarnessError("target_root_failure_recovery_unsafe")
    return AgentRuntimeHarnessRetry(
        request_ref=run.request_ref,
        target_ref=str(row.bound_target_ref),
        target_run_ref=run.run_ref,
        operation_generation=operation_generation,
        failure_code=failure_code,
        consecutive_failures=consecutive_failures,
        failed_at=anchor_at,
        next_retry_at=(
            anchor_at + _target_root_retry_delay(
                consecutive_failures,
                failure_code=failure_code,
            )
        ),
        circuit_open=(
            failure_code in _AUTH_CIRCUIT_CODES and consecutive_failures >= 2
        ),
    )


def _target_root_retry_delay(
    consecutive_failures: int, *, failure_code: str | None = None,
) -> float:
    if consecutive_failures < 1:
        raise AgentRuntimeHarnessError("target_root_failure_recovery_unsafe")
    if failure_code in _AUTH_CIRCUIT_CODES:
        return min(
            _TARGET_BALANCE_RETRY_SECONDS
            * (2 ** min(consecutive_failures - 1, 30)),
            _TARGET_AUTH_CIRCUIT_MAX_SECONDS,
        )
    return min(
        _TARGET_ROOT_RETRY_BASE_SECONDS
        * (2 ** min(consecutive_failures - 1, 30)),
        _TARGET_ROOT_RETRY_MAX_SECONDS,
    )


def _target_root_scope_from_row(row) -> dict[str, object]:
    return {
        "schema_ref": "meta-research/target-root-observation-scope/v1",
        "target_run_ref": str(row.run_ref),
        "attempt_ref": str(row.attempt_ref),
        "attempt_generation": int(row.attempt_generation),
        "root_session_ref": str(row.root_session_ref),
        "fence_ref": str(row.fence_ref),
        "native_session_ref": (
            None
            if row.native_session_ref is None
            else str(row.native_session_ref)
        ),
    }


def _target_root_scope_matches(
    value: object,
    expected_scope: dict[str, object],
) -> bool:
    if not isinstance(value, dict):
        return False
    base_fields = {
        "schema_ref",
        "target_run_ref",
        "attempt_ref",
        "attempt_generation",
        "root_session_ref",
        "fence_ref",
        "native_session_ref",
    }
    schema_ref = value.get("schema_ref")
    if (
        schema_ref == "meta-research/target-root-observation-scope/v1"
        and set(value) != base_fields
    ) or (
        schema_ref == "meta-research/target-root-observation-scope/v2"
        and set(value) != base_fields | {"target_workspace_ref"}
    ) or schema_ref not in {
        "meta-research/target-root-observation-scope/v1",
        "meta-research/target-root-observation-scope/v2",
    }:
        return False
    for field in (
        "target_run_ref",
        "attempt_ref",
        "attempt_generation",
        "root_session_ref",
        "fence_ref",
    ):
        if value.get(field) != expected_scope.get(field):
            return False
    workspace_ref = value.get("target_workspace_ref")
    if schema_ref == "meta-research/target-root-observation-scope/v2" and not (
        workspace_ref is None
        or (isinstance(workspace_ref, str) and bool(workspace_ref))
    ):
        return False
    native_session_ref = value.get("native_session_ref")
    expected_native = expected_scope.get("native_session_ref")
    return native_session_ref is None or native_session_ref == expected_native


def _validated_target_root_event(
    event: dict[str, object],
    *,
    expected_scope: dict[str, object],
    expected_native_session_ref: str | None,
) -> tuple[str, int, str, str, int]:
    if not isinstance(event, dict):
        raise AgentRuntimeHarnessError("target_root_event_invalid")
    event_ref = event.get("event_ref")
    sequence = event.get("sequence")
    observation = event.get("target_root_observation")
    observation_fields = (
        set(observation) if isinstance(observation, dict) else set()
    )
    base_observation_fields = {
        "schema_ref",
        "scope",
        "root_native_session_ref",
        "kind",
        "stream",
        "text",
        "redacted",
        "truncated",
        "raw_sequence",
    }
    kind = observation.get("kind") if isinstance(observation, dict) else None
    valid_kind_fields = (
        kind == "command_output"
        and observation_fields == base_observation_fields
    ) or (
        kind == "output_gap"
        and observation_fields
        == base_observation_fields | {"dropped_bytes", "dropped_events"}
        and isinstance(observation.get("dropped_bytes"), int)
        and not isinstance(observation.get("dropped_bytes"), bool)
        and int(observation["dropped_bytes"]) >= 0
        and isinstance(observation.get("dropped_events"), int)
        and not isinstance(observation.get("dropped_events"), bool)
        and int(observation["dropped_events"]) >= 1
        and observation.get("truncated") is True
    )
    if (
        not isinstance(event_ref, str)
        or not event_ref.startswith("harness_observation:")
        or len(event_ref) > 96
        or not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 1
        or not _target_root_scope_matches(
            event.get("target_run_scope"), expected_scope
        )
        or not isinstance(observation, dict)
        or not valid_kind_fields
        or observation.get("schema_ref")
        != "meta-research/target-root-observation/v1"
        or not _target_root_scope_matches(
            observation.get("scope"), expected_scope
        )
        or observation.get("stream") != "stdout"
        or not isinstance(observation.get("root_native_session_ref"), str)
        or not observation["root_native_session_ref"]
        or not isinstance(observation.get("text"), str)
        or not observation["text"]
        or len(str(observation["text"]).encode("utf-8")) > 8 * 1024
        or not isinstance(observation.get("redacted"), bool)
        or not isinstance(observation.get("truncated"), bool)
        or not isinstance(observation.get("raw_sequence"), int)
        or isinstance(observation.get("raw_sequence"), bool)
        or int(observation["raw_sequence"]) < 1
        or sequence
        != _TARGET_ROOT_OBSERVATION_SEQUENCE_BASE
        + int(observation["raw_sequence"])
        or (
            expected_native_session_ref is not None
            and observation["root_native_session_ref"]
            != expected_native_session_ref
        )
    ):
        raise AgentRuntimeHarnessError("target_root_event_invalid")
    summary_json = canonical_json(event)
    if len(summary_json.encode("utf-8")) > 64 * 1024:
        raise AgentRuntimeHarnessError("target_root_event_invalid")
    return (
        event_ref,
        sequence,
        summary_json,
        canonical_hash(event),
        int(observation["raw_sequence"]),
    )


def _target_root_stream_ref(
    *,
    target_ref: str,
    target_run_ref: str,
    attempt_ref: str,
    attempt_generation: int,
    root_session_ref: str,
    fence_ref: str,
) -> str:
    return "target-root-stream:" + canonical_hash(
        {
            "target_ref": target_ref,
            "target_run_ref": target_run_ref,
            "attempt_ref": attempt_ref,
            "attempt_generation": attempt_generation,
            "root_session_ref": root_session_ref,
            "fence_ref": fence_ref,
        }
    )


def _encode_target_root_cursor(
    stream_ref: str, operation_generation: int, sequence: int
) -> str:
    payload = {
        "stream_ref": stream_ref,
        "operation_generation": operation_generation,
        "sequence": sequence,
    }
    encoded = base64.urlsafe_b64encode(
        canonical_json(payload).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return f"target-root-cursor:{encoded}.{canonical_hash(payload)}"


def _decode_target_root_cursor(
    value: str | None,
    *,
    expected_stream_ref: str,
) -> tuple[int, int]:
    if value is None:
        return 0, 0
    prefix = "target-root-cursor:"
    try:
        encoded, digest = value.removeprefix(prefix).rsplit(".", 1)
        if not value.startswith(prefix):
            raise ValueError
        padded = encoded + "=" * (-len(encoded) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        )
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AgentRuntimeHarnessError(
            "target_root_observation_cursor_invalid"
        ) from error
    generation = payload.get("operation_generation") if isinstance(payload, dict) else None
    sequence = payload.get("sequence") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or set(payload) != {"stream_ref", "operation_generation", "sequence"}
        or payload.get("stream_ref") != expected_stream_ref
        or canonical_hash(payload) != digest
        or not isinstance(generation, int)
        or isinstance(generation, bool)
        or generation < 0
        or not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 0
    ):
        raise AgentRuntimeHarnessError(
            "target_root_observation_cursor_invalid"
        )
    return generation, sequence


def _target_root_observation_from_row(
    row,
    *,
    expected_scope: dict[str, object],
    expected_native_session_ref: str | None,
    stream_ref: str,
) -> TargetRootObservation:
    try:
        event = json.loads(str(row.summary_json))
    except (TypeError, json.JSONDecodeError) as error:
        raise AgentRuntimeHarnessError(
            "target_root_observation_integrity_invalid"
        ) from error
    event_expected_scope = {
        **expected_scope,
        "native_session_ref": expected_native_session_ref,
    }
    try:
        event_ref, sequence, summary_json, summary_hash, raw_sequence = (
            _validated_target_root_event(
                event,
                expected_scope=event_expected_scope,
                expected_native_session_ref=expected_native_session_ref,
            )
        )
    except AgentRuntimeHarnessError as error:
        raise AgentRuntimeHarnessError(
            "target_root_observation_integrity_invalid"
        ) from error
    if (
        event_ref != str(row.event_ref)
        or sequence != int(row.sequence)
        or summary_json != str(row.summary_json)
        or summary_hash != str(row.summary_hash)
    ):
        raise AgentRuntimeHarnessError(
            "target_root_observation_integrity_invalid"
        )
    observation = event["target_root_observation"]
    assert isinstance(observation, dict)
    generation = int(row.generation)
    return TargetRootObservation(
        event_ref=event_ref,
        cursor=_encode_target_root_cursor(
            stream_ref, generation, raw_sequence
        ),
        operation_ref=str(row.operation_ref),
        operation_generation=generation,
        sequence=raw_sequence,
        kind=str(observation["kind"]),
        stream=str(observation["stream"]),
        text=str(observation["text"]),
        recorded_at=float(row.recorded_at),
        redacted=bool(observation["redacted"]),
        truncated=bool(observation["truncated"]),
        dropped_bytes=int(observation.get("dropped_bytes", 0)),
        dropped_events=int(observation.get("dropped_events", 0)),
    )


def _target_root_observation_status(run_status: str) -> str:
    return {
        "admitting": "connecting",
        "admitted": "connecting",
        "running": "live",
        "executed": "turn_complete",
        "failed": "terminal",
        "revoked": "replaced",
    }.get(run_status, "terminal")


def _target_successor_reservation_from_row(
    row,
) -> AgentRuntimeTargetSuccessorReservation | None:
    values = (
        row.pending_recovery_ref,
        row.pending_recovery_old_handle_json,
        row.pending_recovery_old_handle_hash,
        row.pending_recovery_generation,
        row.pending_recovery_binding_hash,
    )
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise AgentRuntimeHarnessError(
            "target_harness_recovery_reservation_invalid"
        )
    try:
        old_handle_value = json.loads(str(row.pending_recovery_old_handle_json))
    except (TypeError, ValueError) as error:
        raise AgentRuntimeHarnessError(
            "target_harness_recovery_reservation_invalid"
        ) from error
    old_handle_json = canonical_json(old_handle_value)
    old_handle_hash = canonical_hash(old_handle_value)
    generation = int(row.pending_recovery_generation)
    binding = {
        "recovery_ref": str(row.pending_recovery_ref),
        "target_ref": str(row.bound_target_ref),
        "target_run_ref": str(row.run_ref),
        "old_handle_hash": old_handle_hash,
        "new_root_session_ref": str(row.root_session_ref),
        "new_attempt_ref": str(row.attempt_ref),
        "new_fence_ref": str(row.fence_ref),
        "generation": generation,
    }
    if (
        old_handle_json != str(row.pending_recovery_old_handle_json)
        or old_handle_hash != str(row.pending_recovery_old_handle_hash)
        or generation != int(row.attempt_generation)
        or canonical_hash(binding) != str(row.pending_recovery_binding_hash)
    ):
        raise AgentRuntimeHarnessError(
            "target_harness_recovery_reservation_invalid"
        )
    return AgentRuntimeTargetSuccessorReservation(
        recovery_ref=str(row.pending_recovery_ref),
        target_ref=str(row.bound_target_ref),
        target_run_ref=str(row.run_ref),
        old_handle_json=old_handle_json,
        old_handle_hash=old_handle_hash,
        new_root_session_ref=str(row.root_session_ref),
        new_attempt_ref=str(row.attempt_ref),
        new_fence_ref=str(row.fence_ref),
        generation=generation,
        binding_hash=str(row.pending_recovery_binding_hash),
    )


def _reservation_matches(
    reservation: AgentRuntimeTargetSuccessorReservation,
    *,
    old_handle: TargetWorkHandle,
    recovery_ref: str,
    target_ref: str,
) -> bool:
    old_value = projection_plain_value(old_handle)
    return (
        reservation.recovery_ref == recovery_ref
        and reservation.target_ref == target_ref
        and reservation.target_run_ref == old_handle.target_run_ref
        and reservation.old_handle_json == canonical_json(old_value)
        and reservation.old_handle_hash == canonical_hash(old_value)
    )


def _target_successor_reservation_event(
    *,
    reservation: AgentRuntimeTargetSuccessorReservation,
    failed_operation_ref: str,
    failure_code: str,
    old_frontier_state_revision: int,
    sequence: int,
) -> dict[str, object]:
    if (
        type(reservation) is not AgentRuntimeTargetSuccessorReservation
        or not all(
            isinstance(value, str) and value
            for value in (
                reservation.recovery_ref,
                reservation.target_ref,
                reservation.target_run_ref,
                reservation.old_handle_json,
                reservation.old_handle_hash,
                reservation.new_root_session_ref,
                reservation.new_attempt_ref,
                reservation.new_fence_ref,
                reservation.binding_hash,
                failed_operation_ref,
            )
        )
        or len(reservation.old_handle_hash) != 64
        or len(reservation.binding_hash) != 64
        or failure_code not in _PROVIDER_CEILING_CODES
        or not isinstance(reservation.generation, int)
        or isinstance(reservation.generation, bool)
        or reservation.generation < 2
        or not isinstance(old_frontier_state_revision, int)
        or isinstance(old_frontier_state_revision, bool)
        or old_frontier_state_revision < 1
        or not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 1
    ):
        raise AgentRuntimeHarnessError(
            "target_harness_recovery_reservation_invalid"
        )
    reservation_value = projection_plain_value(reservation)
    event_ref = "harness_successor:" + canonical_hash(
        {
            "recovery_ref": reservation.recovery_ref,
            "binding_hash": reservation.binding_hash,
            "failed_operation_ref": failed_operation_ref,
        }
    )
    return {
        "event_ref": event_ref,
        "sequence": sequence,
        "kind": "target_successor_reservation",
        "target_successor_reservation": {
            "schema_ref": (
                "meta-research/target-successor-reservation-evidence/v1"
            ),
            "recovery_ref": reservation.recovery_ref,
            "failed_operation_ref": failed_operation_ref,
            "failure_code": failure_code,
            "old_frontier_state_revision": old_frontier_state_revision,
            "successor_reservation": reservation_value,
        },
    }


def _verified_provider_ceiling_code(
    receipt: dict[str, object] | None,
) -> str | None:
    if not isinstance(receipt, dict) or set(receipt) != {
        "schema_ref",
        "spool_ref",
        "transport_invocation_hash",
        "supervisor_receipt_hash",
        "termination_reason",
        "provider_returncode",
    }:
        return None
    invocation_hash = receipt.get("transport_invocation_hash")
    supervisor_hash = receipt.get("supervisor_receipt_hash")
    returncode = receipt.get("provider_returncode")
    reason = receipt.get("termination_reason")
    if (
        receipt.get("schema_ref")
        != "meta-research/harness-provider-transport-receipt/v1"
        or not isinstance(invocation_hash, str)
        or len(invocation_hash) != 64
        or any(character not in "0123456789abcdef" for character in invocation_hash)
        or receipt.get("spool_ref") != "provider-spool:" + invocation_hash
        or not isinstance(supervisor_hash, str)
        or len(supervisor_hash) != 64
        or any(character not in "0123456789abcdef" for character in supervisor_hash)
        or not isinstance(returncode, int)
        or isinstance(returncode, bool)
        or not isinstance(reason, str)
    ):
        return None
    return _PROVIDER_CEILING_REASON_CODES.get(reason)


def _target_provider_ceiling_evidence_event(
    *,
    recovery_ref: str,
    target_ref: str,
    target_run_ref: str,
    old_root_session_ref: str,
    old_attempt_ref: str,
    old_fence_ref: str,
    failed_operation_ref: str,
    failed_operation_generation: int,
    invocation_hash: str,
    failure_code: str,
    transport_receipt: dict[str, object],
    runtime_effects: tuple[RuntimeEffectIdentity, ...],
    sequence: int,
) -> dict[str, object]:
    if (
        not all(
            isinstance(value, str) and value
            for value in (
                recovery_ref,
                target_ref,
                target_run_ref,
                old_root_session_ref,
                old_attempt_ref,
                old_fence_ref,
                failed_operation_ref,
            )
        )
        or not isinstance(failed_operation_generation, int)
        or isinstance(failed_operation_generation, bool)
        or failed_operation_generation < 1
        or not isinstance(sequence, int)
        or isinstance(sequence, bool)
        or sequence < 1
        or len(invocation_hash) != 64
        or _verified_provider_ceiling_code(transport_receipt) != failure_code
        or not runtime_effects
    ):
        raise AgentRuntimeHarnessError("provider_ceiling_evidence_invalid")
    effect_values = [
        {
            "responsibility_ref": effect.responsibility_ref,
            "owner_scope": effect.owner_scope,
            "root_run_ref": effect.root_run_ref,
            "attempt_ref": effect.attempt_ref,
            "fence_ref": effect.fence_ref,
            "operation_ref": effect.operation_ref,
            "effect_kind": effect.effect_kind,
        }
        for effect in runtime_effects
    ]
    if len({item["responsibility_ref"] for item in effect_values}) != len(
        effect_values
    ):
        raise AgentRuntimeHarnessError("provider_ceiling_evidence_invalid")
    receipt_hash = canonical_hash(transport_receipt)
    evidence_ref = "harness_ceiling:" + canonical_hash(
        {
            "recovery_ref": recovery_ref,
            "failed_operation_ref": failed_operation_ref,
            "transport_receipt_hash": receipt_hash,
        }
    )
    return {
        "event_ref": evidence_ref,
        "sequence": sequence,
        "kind": "target_provider_ceiling",
        "target_provider_ceiling": {
            "schema_ref": (
                "meta-research/target-provider-ceiling-evidence/v1"
            ),
            "recovery_ref": recovery_ref,
            "target_ref": target_ref,
            "target_run_ref": target_run_ref,
            "old_root_session_ref": old_root_session_ref,
            "old_attempt_ref": old_attempt_ref,
            "old_fence_ref": old_fence_ref,
            "failed_operation_ref": failed_operation_ref,
            "failed_operation_generation": failed_operation_generation,
            "invocation_hash": invocation_hash,
            "failure_code": failure_code,
            "transport_receipt": transport_receipt,
            "transport_receipt_hash": receipt_hash,
            "runtime_effects": effect_values,
        },
    }


def _validate_provider_ceiling_effect(
    effect: RuntimeEffectIdentity,
    *,
    run_ref: str,
    attempt_ref: str,
    fence_ref: str,
    operation_ref: str,
) -> None:
    if (
        not isinstance(effect, RuntimeEffectIdentity)
        or effect.owner_scope != "agent_runtime"
        or effect.root_run_ref != run_ref
        or effect.attempt_ref != attempt_ref
        or effect.fence_ref != fence_ref
        or effect.operation_ref != operation_ref
        or effect.effect_kind
        not in {"harness_probe", "harness_root", "runtime_reconciliation"}
    ):
        raise AgentRuntimeHarnessError("provider_ceiling_evidence_invalid")


def _matching_target_root_human_request_effects(
    connection,
    *,
    run: AgentRuntimeHarnessRun,
    quest_ref: str,
    waiter_status: Literal["blocked", "consumed"],
    consumed_after: float | None = None,
) -> tuple[object, ...]:
    rows = connection.execute(
        text(
            "SELECT effects.*, waiters.status AS waiter_status, "
            "waiters.generation AS waiter_generation, requests.status AS "
            "request_status, requests.is_current AS request_is_current, "
            "consumptions.consumption_ref, consumptions.work_ref, "
            "consumptions.created_at AS consumption_created_at FROM "
            "owner_human_request_open_effects AS effects JOIN "
            "owner_human_request_waiters AS waiters ON waiters.request_ref = "
            "effects.request_ref AND waiters.waiter_ref = effects.waiter_ref "
            "JOIN owner_human_requests AS requests ON requests.request_ref = "
            "effects.request_ref LEFT JOIN "
            "owner_human_request_resume_consumptions AS consumptions ON "
            "consumptions.request_ref = effects.request_ref AND "
            "consumptions.waiter_ref = effects.waiter_ref AND "
            "consumptions.generation = effects.generation WHERE "
            "effects.issuer = 'agent_runtime' AND requests.issuer = "
            "'agent_runtime' AND requests.is_current = 1 AND "
            "effects.waiter_ref = :waiter_ref AND waiters.status = "
            ":waiter_status ORDER BY effects.created_at"
        ),
        {
            "waiter_ref": f"root_run:{run.run_ref}",
            "waiter_status": waiter_status,
        },
    ).all()
    matches: list[object] = []
    for row in rows:
        try:
            binding = json.loads(str(row.operation_binding_json))
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if (
            not isinstance(binding, dict)
            or canonical_json(binding) != str(row.operation_binding_json)
            or canonical_hash(binding) != str(row.operation_binding_hash)
            or binding.get("root_kind") != "target"
            or binding.get("phase") != "target_root_lifecycle"
            or binding.get("operation_id") != "human_request.open"
            or binding.get("request_owner") != "agent_runtime"
            or binding.get("quest_ref") != quest_ref
            or binding.get("task_ref") != run.run_ref
            or binding.get("attempt_ref") != run.attempt_ref
            or binding.get("root_session_ref") != run.root_session_ref
            or binding.get("fence_ref") != run.fence_ref
            or binding.get("runtime_binding_hash")
            != run.capability_binding_hash
            or binding.get("generation") != int(row.generation)
            or int(row.waiter_generation) != int(row.generation)
        ):
            continue
        if waiter_status == "blocked":
            if row.request_status != "open" or row.consumption_ref is not None:
                continue
        elif (
            row.request_status not in {"satisfied", "unsatisfied"}
            or row.consumption_ref is None
            or row.work_ref != run.run_ref
            or consumed_after is None
            or float(row.consumption_created_at) < consumed_after
        ):
            continue
        matches.append(row)
    return tuple(matches)


def _target_root_human_request_continuation_generation(
    connection, run_ref: str
) -> int | None:
    row = connection.execute(
        text(
            "SELECT runs.*, admissions.target_ref AS admission_target_ref, "
            "launches.target_ref AS launch_target_ref, "
            "launches.target_run_ref AS launch_target_run_ref, "
            "launches.quest_ref AS launch_quest_ref, launches.status AS "
            "launch_status FROM ar_harness_runs AS runs JOIN "
            "ar_target_harness_admissions AS admissions ON "
            "admissions.target_run_ref = runs.run_ref JOIN ar_target_launches "
            "AS launches ON launches.target_ref = admissions.target_ref WHERE "
            "runs.run_ref = :run_ref"
        ),
        {"run_ref": run_ref},
    ).first()
    if row is None:
        return None
    run = _run_from_row(row)
    if (
        run.status != "running"
        or run.native_session_ref is None
        or row.admission_target_ref != row.launch_target_ref
        or row.launch_target_run_ref != run_ref
        or row.launch_status not in {"admitted", "active"}
    ):
        return None
    latest = connection.execute(
        text(
            "SELECT * FROM ar_harness_provider_operations WHERE run_ref = "
            ":run_ref ORDER BY generation DESC LIMIT 1"
        ),
        {"run_ref": run_ref},
    ).first()
    if latest is None:
        return None
    marker = None
    generation = None
    if (
        latest.status == "executed"
        and latest.outcome_code == TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE
    ):
        marker = latest
        generation = int(latest.generation) + 1
        if run.failure_code != TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE:
            return None
    elif latest.status in {"running", "unknown_outcome"}:
        previous = connection.execute(
            text(
                "SELECT * FROM ar_harness_provider_operations WHERE run_ref = "
                ":run_ref AND generation = :generation"
            ),
            {"run_ref": run_ref, "generation": int(latest.generation) - 1},
        ).first()
        if (
            previous is not None
            and previous.status == "executed"
            and previous.outcome_code == TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE
        ):
            marker = previous
            generation = int(latest.generation)
    if (
        marker is None
        or generation is None
        or marker.completed_at is None
        or marker.operation_ref
        != provider_operation_ref(run_ref, "harness_turn", int(marker.generation))
        or len(
            _matching_target_root_human_request_effects(
                connection,
                run=run,
                quest_ref=str(row.launch_quest_ref),
                waiter_status="consumed",
                consumed_after=float(marker.completed_at),
            )
        )
        != 1
    ):
        return None
    return generation


def _run_from_row(row) -> AgentRuntimeHarnessRun:
    try:
        request = json.loads(str(row.request_json))
    except (TypeError, ValueError) as error:
        raise AgentRuntimeHarnessError("harness_request_corrupt") from error
    if (
        not isinstance(request, dict)
        or canonical_json(request) != str(row.request_json)
        or canonical_hash(request) != str(row.request_hash)
    ):
        raise AgentRuntimeHarnessError("harness_request_corrupt")
    mcp_binding: dict[str, object] | None = None
    if row.mcp_binding_json is not None or row.mcp_binding_hash is not None:
        try:
            decoded = json.loads(str(row.mcp_binding_json))
        except (TypeError, ValueError) as error:
            raise AgentRuntimeHarnessError("mcp_binding_corrupt") from error
        if (
            not isinstance(decoded, dict)
            or canonical_json(decoded) != str(row.mcp_binding_json)
            or canonical_hash(decoded) != str(row.mcp_binding_hash)
        ):
            raise AgentRuntimeHarnessError("mcp_binding_corrupt")
        mcp_binding = cast(dict[str, object], decoded)
    return AgentRuntimeHarnessRun(
        request_ref=str(row.request_ref),
        idempotency_key=str(row.idempotency_key),
        request=cast(dict[str, object], request),
        request_hash=str(row.request_hash),
        run_ref=str(row.run_ref),
        attempt_ref=str(row.attempt_ref),
        attempt_generation=int(row.attempt_generation),
        root_session_ref=str(row.root_session_ref),
        native_session_ref=(
            str(row.native_session_ref)
            if row.native_session_ref is not None
            else None
        ),
        fence_ref=str(row.fence_ref),
        harness_family=str(row.harness_family),
        model_ref=str(row.model_ref),
        auth_profile_ref=str(row.auth_profile_ref),
        capability_binding_hash=str(row.capability_binding_hash),
        mcp_binding=mcp_binding,
        status=str(row.status),
        failure_code=(
            str(row.failure_code) if row.failure_code is not None else None
        ),
        created_at=float(row.created_at),
        updated_at=float(row.updated_at),
    )


def _operation_from_row(row) -> AgentRuntimeHarnessOperation:
    return AgentRuntimeHarnessOperation(
        operation_ref=str(row.operation_ref),
        run_ref=str(row.run_ref),
        harness_family=str(row.harness_family),
        generation=int(row.generation),
        invocation_hash=str(row.invocation_hash),
        status=str(row.status),
        outcome_code=(
            str(row.outcome_code) if row.outcome_code is not None else None
        ),
        reconciliation_generation=int(row.reconciliation_generation),
        model_ref=row.model_ref,
        frozen_prompt=row.frozen_prompt,
        delivered_scope_json=getattr(row, "delivered_scope_json", None),
    )


def _validate_channel_material(
    run: AgentRuntimeHarnessRun,
    *,
    mcp_binding: dict[str, object],
    grant_ref: str,
    server_instance_ref: str,
    token_hash: str,
    scope: dict[str, object],
) -> None:
    operation_ids = run.request.get("required_operation_ids")
    operation_bindings = mcp_binding.get("operation_bindings")
    bound_operation_ids = (
        [
            item.get("semantic_operation_id")
            for item in operation_bindings
            if isinstance(item, dict)
        ]
        if isinstance(operation_bindings, list)
        else None
    )
    expected_scope = {
        "run_ref": run.run_ref,
        "attempt_ref": run.attempt_ref,
        "root_session_ref": run.root_session_ref,
        "fence_ref": run.fence_ref,
        "capability_binding_hash": run.capability_binding_hash,
        "operation_ids": operation_ids,
    }
    if (
        not isinstance(grant_ref, str)
        or not grant_ref
        or not isinstance(server_instance_ref, str)
        or not server_instance_ref
        or len(token_hash) != 64
        or not isinstance(operation_ids, list)
        or operation_ids != bound_operation_ids
        or mcp_binding.get("connection_grant_ref") != grant_ref
        or mcp_binding.get("server_instance_ref") != server_instance_ref
        or scope != expected_scope
    ):
        raise AgentRuntimeHarnessError("mcp_channel_scope_invalid")


def _profile_from_row(row) -> dict[str, object] | None:
    if row.profile_json is None and row.profile_hash is None:
        return None
    try:
        profile = json.loads(str(row.profile_json))
    except (TypeError, ValueError) as error:
        raise AgentRuntimeHarnessError("harness_profile_corrupt") from error
    if (
        not isinstance(profile, dict)
        or canonical_json(profile) != str(row.profile_json)
        or canonical_hash(profile) != str(row.profile_hash)
    ):
        raise AgentRuntimeHarnessError("harness_profile_corrupt")
    return cast(dict[str, object], profile)
