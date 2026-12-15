from __future__ import annotations

import time
from typing import Protocol

from meta_research.acquisition import AcquisitionProvider
from meta_research.deepfetch import DeepFetchProvider, DeepFetchUnavailable
from meta_research.errors import InfrastructureFailure
from meta_research.execution_ledgers import (
    DEFAULT_DEEPFETCH_RETRY_BASE_SECONDS,
    DEFAULT_DEEPFETCH_RETRY_MAX_SECONDS,
    clamp_all_retry_deadlines_on_startup,
    deepfetch_max_extra_retries,
    read_technical_retry_ledger,
    record_technical_retry_attempt,
    reset_technical_retry_ledger,
)
from meta_research.owners.agent_runtime import AgentRuntimeInterface
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import ResearchMemoryInterface
from meta_research.quest_drafting import DraftingUnavailable


class DeepFetchRequestAuthority(Protocol):
    def query_next_deepfetch_request(
        self, excluded_request_refs: tuple[str, ...] = ()
    ): ...

    def record_deepfetch_succeeded(
        self, request_ref: str, run_ref: str, snapshot: object
    ) -> None: ...

    def record_deepfetch_failed(
        self,
        request_ref: str,
        failure_code: str,
        run_ref: str | None = None,
        *,
        expected_scope_hash: str | None = None,
    ) -> None: ...


_TRANSIENT_DEEPFETCH_CODES = frozenset(
    {
        "codex_deepfetch_timeout",
        "codex_deepfetch_rate_limited",
        "codex_deepfetch_unavailable",
        "deepfetch_provider_timeout",
        "deepfetch_provider_unavailable",
    }
)


def _handle_deepfetch_transient_failure(
    db,
    request: DeepFetchRunRequest,
    *,
    error_code: str,
    detail_kind: str | None,
) -> bool:
    """Record one transient failure in the durable ledger; return True to defer."""
    if db is None or not hasattr(db, "fenced_write"):
        return False
    with db.fenced_write() as connection:
        allowed, exhausted, _ = record_technical_retry_attempt(
            connection,
            ledger_key=f"deepfetch_retry:{request.request_ref}",
            ledger_kind="deepfetch_retry",
            scope_kind="deepfetch",
            scope_ref=request.request_ref,
            max_retries=deepfetch_max_extra_retries(),
            error_code=error_code,
            detail_kind=detail_kind,
            resource_key=f"deepfetch:{detail_kind or error_code}",
            base_delay_seconds=DEFAULT_DEEPFETCH_RETRY_BASE_SECONDS,
            max_delay_seconds=DEFAULT_DEEPFETCH_RETRY_MAX_SECONDS,
            block_scope_kind="stage",
            block_run_ref=request.request_ref,
            block_reason="deepfetch_retry_limit_exhausted",
            block_summary=(
                f"DeepFetch {request.request_ref} exhausted transient retries ({error_code})."
            ),
            block_summary_zh=(
                f"DeepFetch 任务 {request.request_ref} 瞬态重试已耗尽（{error_code}）。"
            ),
            block_action_hint_zh="确认网络或上游恢复后点击重置重试预算以重新拉取。",
            block_allowed_actions=("reset_retry_budget",),
        )
    return allowed and not exhausted


class FirstQuestionDeepFetchWorker:
    """Deep module coordinating HC authority, AR execution, and RM acceptance."""

    def __init__(
        self,
        request_authority: DeepFetchRequestAuthority,
        agent_runtime: AgentRuntimeInterface,
        research_memory: ResearchMemoryInterface,
        provider: DeepFetchProvider,
        *,
        acquisition_provider: AcquisitionProvider | None = None,
    ) -> None:
        self._request_authority = request_authority
        self._agent_runtime = agent_runtime
        self._research_memory = research_memory
        self._provider = provider
        self._acquisition_provider = acquisition_provider
        db = getattr(self._agent_runtime, "_database", None)
        if db is not None and hasattr(db, "fenced_write"):
            with db.fenced_write() as connection:
                clamp_all_retry_deadlines_on_startup(connection)

    def process_once(self) -> bool:
        if self._agent_runtime.reconcile_pending_provider_cleanup(
            self._provider,
            unit_kinds=("deepfetch",),
        ):
            return True
        if (
            self._acquisition_provider is not None
            and self._agent_runtime.process_next_queued_acquisition_preflight(
                self._acquisition_provider
            )
        ):
            return True
        blocked_request_refs: set[str] = set()
        db = getattr(self._agent_runtime, "_database", None)
        while True:
            request = self._request_authority.query_next_deepfetch_request(
                tuple(sorted(blocked_request_refs))
            )
            if request is None:
                return False
            if db is not None and hasattr(db, "read"):
                with db.read() as connection:
                    retry_state = read_technical_retry_ledger(
                        connection,
                        f"deepfetch_retry:{request.request_ref}",
                        max_delay_seconds=DEFAULT_DEEPFETCH_RETRY_MAX_SECONDS,
                    )
                if retry_state is not None and (
                    retry_state.exhausted
                    or (
                        retry_state.next_retry_at is not None
                        and time.time() < retry_state.next_retry_at
                    )
                ):
                    blocked_request_refs.add(request.request_ref)
                    continue
            executed_run = None
            try:
                existing_run = self._agent_runtime.query_deepfetch_run(request.request_ref)
                if (
                    existing_run is not None
                    and existing_run.status == "executed"
                    and existing_run.correlation_ref == request.correlation_ref
                ):
                    # Already executed in AR before crash/restart: resume RM/HC handoff directly
                    # from the frozen request without re-preparing creation basis or re-invoking provider.
                    run = existing_run
                else:
                    prepare = getattr(self._request_authority, "prepare_deepfetch_creation_basis", None)
                    if callable(prepare):
                        request = prepare(request)
                    run = self._agent_runtime.execute_deepfetch(request, self._provider)
                executed_run = run
                snapshot = self._research_memory.accept_literature_snapshot(request, run)
                self._request_authority.record_deepfetch_succeeded(
                    request.request_ref,
                    run.run_ref,
                    snapshot,
                )
                if db is not None and hasattr(db, "fenced_write"):
                    with db.fenced_write() as connection:
                        reset_technical_retry_ledger(
                            connection, f"deepfetch_retry:{request.request_ref}"
                        )
            except InfrastructureFailure as error:
                if executed_run is not None:
                    blocked_request_refs.add(request.request_ref)
                    continue
                if db is None or not hasattr(db, "fenced_write"):
                    raise
                if _handle_deepfetch_transient_failure(
                    db,
                    request,
                    error_code=error.code,
                    detail_kind=getattr(error, "detail_kind", None),
                ):
                    blocked_request_refs.add(request.request_ref)
                    continue
                run = self._agent_runtime.query_deepfetch_run(request.request_ref)
                self._request_authority.record_deepfetch_failed(
                    request.request_ref,
                    error.code,
                    None if run is None else run.run_ref,
                    expected_scope_hash=request.scope_hash,
                )
                return False
            except DraftingUnavailable as error:
                self._request_authority.record_deepfetch_failed(
                    request.request_ref,
                    error.code,
                    expected_scope_hash=request.scope_hash,
                )
            except DeepFetchUnavailable as error:
                if error.code in {
                    "deepfetch_acquisition_waiting_user",
                    "deepfetch_provider_reconciliation_pending",
                }:
                    blocked_request_refs.add(request.request_ref)
                    continue
                if error.code == "deepfetch_provider_stopped":
                    return True
                if (
                    executed_run is None
                    and error.code in _TRANSIENT_DEEPFETCH_CODES
                    and db is not None
                    and hasattr(db, "fenced_write")
                ):
                    if _handle_deepfetch_transient_failure(
                        db,
                        request,
                        error_code=error.code,
                        detail_kind=error.code,
                    ):
                        blocked_request_refs.add(request.request_ref)
                        continue
                    run = self._agent_runtime.query_deepfetch_run(request.request_ref)
                    self._request_authority.record_deepfetch_failed(
                        request.request_ref,
                        error.code,
                        None if run is None else run.run_ref,
                        expected_scope_hash=request.scope_hash,
                    )
                    return False
                run = self._agent_runtime.query_deepfetch_run(request.request_ref)
                self._request_authority.record_deepfetch_failed(
                    request.request_ref,
                    error.code,
                    None if run is None else run.run_ref,
                    expected_scope_hash=request.scope_hash,
                )
            except OwnerConflict as error:
                if error.code.startswith("power_inhibitor_"):
                    blocked_request_refs.add(request.request_ref)
                    continue
                if error.code == "deepfetch_run_busy":
                    blocked_request_refs.add(request.request_ref)
                    continue
                if error.code == "deepfetch_acquisition_not_ready":
                    session = self._agent_runtime.query_acquisition_session(
                        session_ref=request.acquisition_session_ref
                    )
                    if session is not None and session.status in {"waiting_user", "probing", "acquiring", "ready"}:
                        blocked_request_refs.add(request.request_ref)
                        continue
                if error.code in {
                    "deepfetch_attempt_fence_stale",
                    "deepfetch_run_cancelled",
                    "runtime_run_suspended",
                    "runtime_fence_revoked",
                    "runtime_reconciliation_required",
                    "runtime_incarnation_stale",
                    "terminal_run_cannot_reopen",
                }:
                    # A predecessor Attempt is no longer authoritative.  Its late
                    # completion must not write failure state onto the successor.
                    return True
                if executed_run is not None and error.code in {
                    "literature_snapshot_custody_unavailable",
                }:
                    blocked_request_refs.add(request.request_ref)
                    continue
                run = executed_run or self._agent_runtime.query_deepfetch_run(request.request_ref)
                self._request_authority.record_deepfetch_failed(
                    request.request_ref,
                    error.code,
                    None if run is None else run.run_ref,
                    expected_scope_hash=request.scope_hash,
                )
            return True
