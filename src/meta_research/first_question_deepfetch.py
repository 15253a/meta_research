from __future__ import annotations

from typing import Protocol

from meta_research.acquisition import AcquisitionProvider
from meta_research.deepfetch import DeepFetchProvider, DeepFetchUnavailable
from meta_research.errors import InfrastructureFailure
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
        while True:
            request = self._request_authority.query_next_deepfetch_request(
                tuple(sorted(blocked_request_refs))
            )
            if request is None:
                return False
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
            except InfrastructureFailure:
                if executed_run is not None:
                    blocked_request_refs.add(request.request_ref)
                    continue
                raise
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
