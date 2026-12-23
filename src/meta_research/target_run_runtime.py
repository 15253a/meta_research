"""Light driver for one root-owned Target lifecycle.

One native Target root Session owns method implementation, evidence collection,
evaluation, and result-driven revision.  The daemon does not model those activities as
phases and does not launch a second execution service.  It only prepares the
root scope, resumes or reconciles one Harness turn, and hands one final closed
envelope to the finalizer.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Protocol

from sqlalchemy import text

from meta_research.database import Database
from meta_research.execution_ledgers import (
    find_effective_target_revocation,
    upsert_authoritative_block,
)
from meta_research.rejection_backoff import evaluate_rejection_backoff
from meta_research.streaming_provider_supervisor import check_same_boot_closure_unproven
from meta_research.codex_runtime import DEFAULT_STAGE_MODEL
from meta_research.runtime_conditions import selected_stage_model
from meta_research.context_presentation import STAGE_CONTEXT_DELIVERY_GUIDANCE
from meta_research.bundle_protocol import (
    FormalPlan,
    TargetCandidate,
    TargetWorkHandle,
    projection_plain_value,
)
from meta_research.target_execution_contract import (
    target_execution_context, target_execution_skill_text,
)
from meta_research.harness import HarnessAdmissionError, HarnessRuntime
from meta_research.harness_control import HarnessCancellationError
from meta_research.resource_preparation import resource_preparation
from meta_research.root_capabilities import root_capability_profile
from meta_research.owners.agent_runtime import AgentRuntimeInterface
from meta_research.owners.advancement_engine import AdvancementEngineInterface
from meta_research.owners.agent_runtime_harness import (
    TARGET_ROOT_RECOVERY_PENDING_CODE,
    TARGET_ROOT_RECOVERY_READY_CODE,
    TargetRootCompletionEvidence,
)
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.research_graph import ResearchGraphInterface
from meta_research.owners.target_root_lifecycle import (
    SQLiteTargetRootLifecycleAuthority,
)
from meta_research.owners.target_run_runtime import (
    SQLiteTargetRunAgentAuthority,
    SQLiteTargetRunGraphAuthority,
    canonical_target_scope_binding,
)


_PROVIDER_CEILING_FAILURE_CODES = frozenset(
    {
        "provider_timeout",
        "provider_output_limit",
        "provider_descendant_process",
    }
)


class TargetRunFinalizerInterface(Protocol):
    """Single deep post-root boundary; its internal saga is crash-replayable."""

    def materialize_inputs(self, *, handle: TargetWorkHandle) -> tuple[str, ...]: ...

    def finalize(
        self,
        *,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class TargetRunRuntimeStatus:
    target_ref: str
    phase: str
    pending_code: str | None = None
    next_retry_at: float | None = None
    operator_required: bool = False
    audit_ref: str | None = None
    correlation_ref: str | None = None
    upstream_classification: str | None = None


class TargetRunRuntime:
    """Wake and resume one Target root; never interpret its internal loop."""

    def __init__(
        self,
        *,
        agent_runtime: AgentRuntimeInterface,
        research_graph: ResearchGraphInterface,
        target_graph: SQLiteTargetRunGraphAuthority,
        target_agent: SQLiteTargetRunAgentAuthority,
        target_root_lifecycle: SQLiteTargetRootLifecycleAuthority,
        harnesses: HarnessRuntime,
        finalizer: TargetRunFinalizerInterface,
        harness_family: str = "codex",
        database: Database | None = None,
        root_workspaces=None,
        advancement_engine: AdvancementEngineInterface | None = None,
        protected_storage_roots: tuple[Path, ...] = (),
        native_cleanup=None,
    ) -> None:
        self._agent_runtime = agent_runtime
        self._database = (
            database
            if database is not None
            else (
                getattr(target_root_lifecycle, "_database", None)
                or getattr(agent_runtime, "_database", None)
            )
        )
        self._root_workspaces = root_workspaces
        self._advancement_engine = advancement_engine
        self._protected_storage_roots = protected_storage_roots
        self._native_cleanup = native_cleanup
        self._research_graph = research_graph
        self._target_graph = target_graph
        self._target_agent = target_agent
        self._target_root_lifecycle = target_root_lifecycle
        self._harnesses = harnesses
        self._finalizer = finalizer
        self._harness_family = harness_family
        self._mcp_base_url: str | None = None
        self._status_by_target: dict[str, TargetRunRuntimeStatus] = {}

    def configure_resident_mcp_endpoint(self, base_url: str) -> None:
        if not isinstance(base_url, str) or not base_url:
            raise OwnerConflict("target_run_mcp_endpoint_invalid")
        self._mcp_base_url = base_url.rstrip("/")

    def query_status(self, target_ref: str) -> TargetRunRuntimeStatus | None:
        return self._status_by_target.get(target_ref)

    @resource_preparation
    def cleanup_completed_workspaces(self, *, dry_run=True, limit=10):
        from meta_research.target_workspace_cleanup import cleanup_completed_workspaces
        report = cleanup_completed_workspaces(self, dry_run=dry_run, limit=limit)
        if self._native_cleanup is not None:
            report += tuple(self._native_cleanup.long_lived(self._database, dry_run=dry_run, limit=limit))
        return report

    def has_pending_cancel(self, target_ref: str) -> bool:
        """Expose only the mechanical wake bit, never the operator's reason."""

        lifecycle = self._target_root_lifecycle.query(target_ref)
        if not (
            lifecycle is not None
            and lifecycle.status == "running"
            and getattr(lifecycle, "cancel_ref", None) is not None
        ):
            return False
        if self._is_missing_terminal_proof_block_active(target_ref):
            return False
        return True

    def _is_missing_terminal_proof_block_active(self, target_ref: str) -> bool:
        if self._database is None:
            return False
        with self._database.read() as connection:
            return (
                connection.execute(
                    text(
                        "SELECT 1 FROM ar_authoritative_blocks "
                        "WHERE block_id = :bid AND status = 'active'"
                    ),
                    {"bid": f"target:{target_ref}:provider_terminal_proof_missing"},
                ).first()
                is not None
            )

    @resource_preparation
    def process_once(self, target_ref: str) -> bool:
        """Wake one root turn or replay its one finalization boundary."""

        launch = self._agent_runtime.query_admitted_target_launch(target_ref)
        if launch is None:
            self._set_status(target_ref, "launch_pending")
            return False
        lifecycle = self._target_root_lifecycle.query(target_ref)
        if lifecycle is not None and lifecycle.status == "failed":
            # Receipt readback needs no new execution resources, candidate
            # projection, channel or workspace. Logical work remains failed.
            harness = self._target_agent.query_target_harness_admission(target_ref)
            if harness is None:
                raise OwnerConflict("target_harness_run_not_found")
            try:
                operation = self._harnesses.reconcile_failed_target_operation(harness.harness_request_ref)
            except HarnessAdmissionError as error:
                self._set_status(
                    target_ref,
                    "failed",
                    error.code,
                    upstream_classification=error.upstream_classification,
                )
                return False
            if operation.status == "unknown_outcome":
                self._set_status(target_ref, "failed", "provider_terminal_proof_missing")
                return False
            self._set_status(target_ref, "failed", "provider_terminal_reconciled")
            return True
        if (
            lifecycle is not None
            and lifecycle.status == "running"
            and getattr(lifecycle, "cancel_ref", None) is not None
        ):
            harness = self._target_agent.query_target_harness_admission(target_ref)
            if harness is not None:
                harnesses_owner = getattr(self._harnesses, "_owner", None)
                latest_op = (
                    harnesses_owner.latest_operation(launch.target_run_ref)
                    if harnesses_owner is not None
                    else None
                )
                if latest_op is not None and (
                    latest_op.status == "unknown_outcome"
                    or (
                        latest_op.status == "failed"
                        and latest_op.outcome_code == "provider_terminal_reconciled"
                    )
                ):
                    try:
                        settled = self._harnesses.reconcile_failed_target_operation(
                            harness.harness_request_ref
                        )
                    except HarnessAdmissionError as rec_error:
                        if rec_error.code != "provider_terminal_proof_missing":
                            self._set_status(
                                target_ref,
                                "cancel_pending",
                                rec_error.code,
                                next_retry_at=rec_error.next_retry_at,
                            )
                            return False
                        if self._harnesses._operation_canceller is None:
                            self._record_missing_terminal_proof_block(
                                target_ref=target_ref,
                                run_ref=launch.target_run_ref,
                                cancel_ref=getattr(lifecycle, "cancel_ref", None),
                            )
                            return False
                    else:
                        if settled.status != "unknown_outcome":
                            return self._complete_cancelled_target(
                                target_ref=target_ref,
                            )
                        if self._harnesses._operation_canceller is None:
                            self._record_missing_terminal_proof_block(
                                target_ref=target_ref,
                                run_ref=launch.target_run_ref,
                                cancel_ref=getattr(lifecycle, "cancel_ref", None),
                            )
                            return False
                if self._is_missing_terminal_proof_block_active(target_ref):
                    self._set_status(
                        target_ref,
                        "cancel_pending",
                        "provider_terminal_proof_missing",
                        operator_required=True,
                    )
                    return False
                try:
                    acknowledged = self._harnesses.cancel_target_root(
                        harness.harness_request_ref
                    )
                except (HarnessAdmissionError, HarnessCancellationError) as error:
                    if error.code == "provider_terminal_proof_missing":
                        self._record_missing_terminal_proof_block(
                            target_ref=target_ref,
                            run_ref=launch.target_run_ref,
                            cancel_ref=getattr(lifecycle, "cancel_ref", None),
                        )
                        return False
                    self._set_status(
                        target_ref,
                        "cancel_pending",
                        error.code,
                        next_retry_at=getattr(error, "next_retry_at", None),
                    )
                    return False
                if not acknowledged:
                    self._set_status(target_ref, "cancel_pending")
                    return False
                return self._complete_cancelled_target(target_ref=target_ref)
        # Defense 1: Lightweight read-only revocation precheck before admission/activation/turn
        if self._database is not None and not (
            lifecycle is not None
            and lifecycle.status == "running"
            and getattr(lifecycle, "cancel_ref", None) is not None
        ):
            with self._database.read() as connection:
                revocation = find_effective_target_revocation(
                    connection,
                    target_ref=target_ref,
                    target_run_ref=launch.target_run_ref,
                )
            if revocation is not None:
                self._set_status(
                    target_ref,
                    "blocked_by_goal",
                    "target_admission_blocked_by_goal",
                )
                return False
        # Receipt verification also consumes the installed capability identity.
        # Prepare it once before those reads and reuse it through this wake.
        try:
            root_capability_profile("target").as_dict()
        except (OSError, UnicodeError, ModuleNotFoundError):
            self._set_status(target_ref, "root_pending", "provider_resource_unavailable")
            return False
        # One immutable read cut lets the projection-level snapshot
        # caches deduplicate the shared verification subtrees inside
        # this pass instead of re-proving them per query.
        read_cut = (
            self._database.read_snapshot()
            if self._database is not None else nullcontext()
        )
        with read_cut:
            candidate_projection = (
                self._research_graph.query_target_candidate_projection(
                    target_ref=target_ref
                )
            )
            formal_plan_projection = (
                self._research_graph.query_target_formal_plan_projection(
                    graph_ref=launch.graph_ref
                )
            )
        if candidate_projection is None or formal_plan_projection is None:
            raise OwnerConflict("target_run_projection_required")
        candidate = candidate_projection.candidate
        formal_plan = formal_plan_projection.formal_plan
        scope_binding = canonical_target_scope_binding(
            target_ref=target_ref,
            target_run_ref=launch.target_run_ref,
            target_spec_hash=launch.request.target_spec_binding.content_hash_ref,
            candidate=candidate,
            formal_plan=formal_plan,
            accepted_input_refs=tuple(
                sorted(
                    (
                        *launch.request.accepted_input_target_commit_refs,
                        *launch.request.accepted_input_asset_refs,
                    )
                )
            ),
        )

        harness = self._target_agent.query_target_harness_admission(target_ref)
        if harness is None:
            try:
                self._harnesses.admit_target_run_from_current_binding(
                    target_ref=target_ref,
                    target_run_ref=launch.target_run_ref,
                    harness_family=self._harness_family,  # type: ignore[arg-type]
                    target_scope_binding=scope_binding,
                    model_ref=(selected_stage_model(self._database.path.parent, "target",
                               target_ref=target_ref, default=DEFAULT_STAGE_MODEL)
                               if self._database is not None else DEFAULT_STAGE_MODEL),
                )
            except HarnessAdmissionError as error:
                self._set_status(
                    target_ref,
                    "harness_pending",
                    error.code,
                    next_retry_at=error.next_retry_at,
                    upstream_classification=error.upstream_classification,
                )
                return False
            self._set_status(target_ref, "harness_admitted")
            return True

        lifecycle = self._target_root_lifecycle.query(target_ref)
        if lifecycle is not None and lifecycle.status == "completed":
            self._set_status(target_ref, "completed")
            return False
        if lifecycle is not None and lifecycle.status == "cancelled":
            self._set_status(target_ref, "cancelled")
            return False
        if lifecycle is not None and lifecycle.status == "failed":
            # A concurrent stop won while launch projections were read. The
            # next receipt-only sweep performs reconciliation above.
            self._set_status(target_ref, "failed", "provider_terminal_proof_missing")
            return False

        if getattr(harness, "status", None) == "suspended":
            # The issuing Owner parks a root while its HumanRequest is open.
            # Wait before asking for execution authority or touching inputs or
            # results; only the Owner's consumed disposition may resume it.
            # Cancellation above remains available while the root is parked.
            self._set_status(
                target_ref, "harness_suspended", "runtime_run_suspended"
            )
            return False

        if (
            getattr(harness, "status", None) == "running"
            and getattr(harness, "failure_code", None)
            in _PROVIDER_CEILING_FAILURE_CODES
        ):
            # Read the current issuer-verified handle before Harness rotates
            # Session/Attempt/Fence.  recover_fenced_target_root performs the
            # stricter durable operation/receipt checks; this driver merely
            # selects the three signed physical-ceiling outcomes and never
            # interprets ordinary provider or unknown-outcome failures as one.
            handle = self._target_agent.query_current_target_work_handle(
                target_ref
            )
            if handle is None:
                raise OwnerConflict("target_run_handle_unavailable")
            try:
                self._harnesses.recover_fenced_target_root(
                    harness.harness_request_ref,
                    old_handle=handle,
                )
            except HarnessAdmissionError as error:
                if error.code == "target_rotation_limit_exhausted":
                    from meta_research.local_fault_predicate import LocalFaultEvidence

                    failure_kind = str(getattr(harness, "failure_code", None) or "provider_timeout")
                    closure_unproven = False
                    if self._database is not None:
                        workspace = self._target_agent.query_active_target_workspace(target_ref)
                        target_ws_fn = getattr(self._target_agent, "target_workspace_path", None)
                        ws_dir = (
                            target_ws_fn(workspace.workspace_ref)
                            if workspace is not None and callable(target_ws_fn)
                            else None
                        )
                        if ws_dir is not None:
                            for req_file in _iter_target_supervisor_request_paths(
                                Path(ws_dir),
                                self._harnesses,
                                target_ref,
                                database=self._database,
                                target_run_ref=getattr(handle, "target_run_ref", None),
                            ):
                                if check_same_boot_closure_unproven(req_file) is not None:
                                    closure_unproven = True
                                    break
                    evidence = LocalFaultEvidence(
                        failure_kind=failure_kind,
                        core_db_healthy=True,
                        process_tree_closed=not closure_unproven,
                        has_unresolved_remote_effect=False,
                        local_recovery_exhausted=True,
                        resource_key=target_ref,
                    )
                    stop_result = self._agent_runtime.terminate_target_on_local_fault(
                        target_ref=target_ref,
                        evidence=evidence,
                        reason=f"Target {target_ref} exhausted local recovery on {failure_kind}.",
                        idempotency_key=f"target-local-stop:{canonical_hash([target_ref, failure_kind])}",
                    )
                    if stop_result.get("disposition") == "SYSTEM_TERMINATE_TARGET":
                        self._set_status(target_ref, "system_terminated_local_fault", str(stop_result.get("reason_code") or failure_kind))
                        return True
                    self._set_status(
                        target_ref,
                        "human_intervene_required",
                        str(stop_result.get("reason_code") or error.code),
                        operator_required=True,
                    )
                    return False
                self._set_status(
                    target_ref,
                    "harness_ceiling_recovery_pending",
                    error.code,
                    next_retry_at=error.next_retry_at,
                )
                return False
            self._set_status(target_ref, "harness_ceiling_recovered")
            return True

        if getattr(harness, "failure_code", None) == (
            TARGET_ROOT_RECOVERY_PENDING_CODE
        ):
            # A crash may land between successor reservation and fresh channel
            # activation.  Resume that exact reserved generation; the channel
            # issuer changes the marker to READY before AR may bind or CAS it.
            try:
                self._harnesses.recover_failed_target_root(
                    harness.harness_request_ref
                )
            except HarnessAdmissionError as error:
                self._set_status(
                    target_ref,
                    "harness_ceiling_channel_pending",
                    error.code,
                    next_retry_at=error.next_retry_at,
                )
                return False
            self._set_status(target_ref, "harness_ceiling_channel_ready")
            return True

        if getattr(harness, "failure_code", None) == (
            TARGET_ROOT_RECOVERY_READY_CODE
        ):
            frontier = self._agent_runtime.query_target_frontier_entry(target_ref)
            old_handle = getattr(frontier, "current_handle", None)
            if type(old_handle) is not TargetWorkHandle:
                raise OwnerConflict("target_run_handle_unavailable")
            successor_identity = (
                harness.target_run_ref,
                harness.root_session_ref,
                harness.execution_attempt_ref,
                harness.execution_fence_ref,
            )
            frontier_identity = (
                old_handle.target_run_ref,
                old_handle.root_session_ref,
                old_handle.execution_attempt_ref,
                old_handle.execution_fence_ref,
            )
            if frontier_identity != successor_identity:
                input_binding = (
                    self._target_graph.query_execution_input_binding_for_attempt(
                        target_ref=target_ref,
                        target_run_ref=harness.target_run_ref,
                        target_attempt_ref=harness.execution_attempt_ref,
                        target_fence_ref=harness.execution_fence_ref,
                    )
                )
                if input_binding is None:
                    self._target_graph.accept_execution_input_binding(
                        target_ref=target_ref,
                        target_run_ref=harness.target_run_ref,
                        target_attempt_ref=harness.execution_attempt_ref,
                        target_fence_ref=harness.execution_fence_ref,
                        target_spec_hash=(
                            launch.request.target_spec_binding.content_hash_ref
                        ),
                        target_scope_binding_hash=canonical_hash(scope_binding),
                        input_refs=tuple(
                            sorted(
                                (
                                    *launch.request.accepted_input_target_commit_refs,
                                    *launch.request.accepted_input_asset_refs,
                                )
                            )
                        ),
                        idempotency_key=(
                            "target-root-input:"
                            + target_ref
                            + ":"
                            + harness.execution_attempt_ref
                        ),
                    )
                    self._set_status(
                        target_ref,
                        "harness_ceiling_input_scope_bound",
                    )
                    return True
                replacement = self._target_root_lifecycle.recover_provider_ceiling_successor(
                    old_handle=old_handle,
                    idempotency_key=(
                        "target-root-provider-recovery:"
                        + target_ref
                        + ":"
                        + harness.execution_attempt_ref
                    ),
                )
                if (
                    replacement.target_run_ref,
                    replacement.root_session_ref,
                    replacement.execution_attempt_ref,
                    replacement.execution_fence_ref,
                ) != successor_identity:
                    raise OwnerConflict(
                        "target_root_provider_recovery_integrity_invalid"
                    )
                self._set_status(target_ref, "harness_ceiling_frontier_recovered")
                return True

        if getattr(harness, "status", None) == "failed" or (
            getattr(harness, "failure_code", None)
            == TARGET_ROOT_RECOVERY_PENDING_CODE
        ):
            # A deterministic provider/admission failure is a mechanical
            # Harness condition, not a scientific Target phase.  The Harness
            # deep seam owns its fenced ledger checks and channel restoration;
            # this light driver never continues input work, finalization, or a
            # provider turn in the same wake.
            try:
                self._harnesses.recover_failed_target_root(
                    harness.harness_request_ref
                )
            except HarnessAdmissionError as error:
                self._set_status(
                    target_ref,
                    "harness_recovery_pending",
                    error.code,
                    next_retry_at=error.next_retry_at,
                    upstream_classification=error.upstream_classification,
                )
                return False
            self._set_status(target_ref, "harness_recovered")
            return True

        input_binding = self._target_graph.query_execution_input_binding_for_attempt(
            target_ref=target_ref,
            target_run_ref=harness.target_run_ref,
            target_attempt_ref=harness.execution_attempt_ref,
            target_fence_ref=harness.execution_fence_ref,
        )
        if input_binding is None:
            # This is a read-scope binding for already accepted inputs.  No
            # implementation, training result, or Target output crosses into
            # RM/RG here.
            self._target_graph.accept_execution_input_binding(
                target_ref=target_ref,
                target_run_ref=harness.target_run_ref,
                target_attempt_ref=harness.execution_attempt_ref,
                target_fence_ref=harness.execution_fence_ref,
                target_spec_hash=(
                    launch.request.target_spec_binding.content_hash_ref
                ),
                target_scope_binding_hash=canonical_hash(scope_binding),
                input_refs=tuple(
                    sorted(
                        (
                            *launch.request.accepted_input_target_commit_refs,
                            *launch.request.accepted_input_asset_refs,
                        )
                    )
                ),
                idempotency_key="target-root-input:" + target_ref,
            )
            self._set_status(target_ref, "input_scope_bound")
            return True

        handle = self._target_agent.query_current_target_work_handle(target_ref)
        if handle is None:
            raise OwnerConflict("target_run_handle_unavailable")
        workspace = self._target_agent.query_target_workspace(handle.target_run_ref)
        if workspace is None:
            self._target_agent.reserve_target_workspace(
                handle=handle,
                idempotency_key=(
                    "target-root-workspace:"
                    + target_ref
                    + ":"
                    + handle.execution_attempt_ref
                ),
            )
            self._set_status(target_ref, "workspace_reserved")
            return True

        if lifecycle is None:
            self._finalizer.materialize_inputs(handle=handle)
            self._target_root_lifecycle.activate(
                launch_ref=launch.launch_ref,
                handle=handle,
                candidate=candidate,
                formal_plan=formal_plan,
                idempotency_key="target-root-activate:" + target_ref,
            )
            self._set_status(target_ref, "root_activated")
            return True
        if workspace is not None and self._database is not None:
            target_ws_fn = getattr(self._target_agent, "target_workspace_path", None)
            ws_dir = (
                target_ws_fn(workspace.workspace_ref)
                if callable(target_ws_fn)
                else None
            )
            if ws_dir is not None:
                for req_file in _iter_target_supervisor_request_paths(
                    Path(ws_dir),
                    self._harnesses,
                    target_ref,
                    database=self._database,
                    target_run_ref=handle.target_run_ref,
                ):
                    unproven = check_same_boot_closure_unproven(req_file)
                    if unproven is not None:
                        block_id = f"target:{target_ref}:same_boot_process_tree_closure_unproven"
                        op_name = req_file.parent.name
                        with self._database.read() as connection:
                            existing_block = connection.execute(
                                text(
                                    "SELECT status, details_json FROM ar_authoritative_blocks WHERE block_id = :bid"
                                ),
                                {"bid": block_id},
                            ).first()
                        resolved_for_op = False
                        active_for_op = False
                        if existing_block is not None and existing_block.details_json:
                            try:
                                parsed_details = json.loads(str(existing_block.details_json))
                            except (TypeError, ValueError):
                                parsed_details = None
                            if isinstance(parsed_details, dict) and parsed_details.get("operation_dir") == op_name:
                                resolved_for_op = existing_block.status == "resolved"
                                active_for_op = existing_block.status == "active"
                        if resolved_for_op:
                            continue
                        if not active_for_op:
                            with self._database.fenced_write() as connection:
                                upsert_authoritative_block(
                                    connection,
                                    block_id=block_id,
                                    scope_kind="target",
                                    scope_ref=target_ref,
                                    run_ref=handle.target_run_ref,
                                    target_ref=target_ref,
                                    block_reason="same_boot_process_tree_closure_unproven",
                                    allowed_actions=("confirm_process_closed_and_resume",),
                                    summary=f"Target {target_ref} workspace reuse blocked: same-boot process tree closure unproven.",
                                    summary_zh=f"子课题工位 {target_ref} 同开机周期内旧进程树未证实关闭，已禁止复用原工位。",
                                    action_hint_zh="确认宿主机残留进程已终止后，点击确认关闭并恢复。",
                                    details={
                                        "host": unproven.get("host"),
                                        "closure_state": unproven.get("closure_state"),
                                        "operation_dir": op_name,
                                    },
                                )
                        self._set_status(
                            target_ref,
                            "workspace_blocked",
                            "same_boot_process_tree_closure_unproven",
                            operator_required=True,
                        )
                        return False
        completion = self._harnesses.query_target_root_completion_evidence(target_ref)
        if completion is not None:
            revision = self._finalize(handle=handle, evidence=completion)
            if getattr(revision, "status", None) == "revision_required":
                return self._resume_after_rejection(
                    handle=handle,
                    harness_request_ref=harness.harness_request_ref,
                    revision=revision,
                )
            return getattr(revision, "status", None) in {"completed", "semantic_barrier", "technical_blocker"}

        frozen_input_paths = self._finalizer.materialize_inputs(handle=handle)
        if self._mcp_base_url is None:
            self._set_status(
                target_ref,
                "root_pending",
                "target_run_mcp_endpoint_unavailable",
            )
            return False
        if getattr(harness, "native_session_ref", None) is not None:
            prompt = self._continuation_prompt(
                handle=handle,
                cycle_position=self._target_cycle_position(handle.target_ref),
            )
        else:
            successor_note: dict[str, object] | None = None
            query_history = getattr(self._target_root_lifecycle, "query_handle_history", None)
            if callable(query_history):
                history = query_history(handle.target_ref)
                handles = getattr(history, "handle_history", None) or ()
                if len(handles) > 1:
                    recovered = getattr(history, "recovered_blockers", None) or ()
                    successor_note = {
                        "attempt_generation": len(handles),
                        "previous_attempt_ref": getattr(handles[-2], "execution_attempt_ref", None),
                        "interruption_reason": getattr(recovered[-1], "reason", None) if recovered else None,
                        "workspace_continuity": (
                            "This is a rotated successor Session in the same Target workspace; "
                            "inspect existing files in implementation/, outputs/, and logs/ before repeating completed work."
                        ),
                    }
            workspace_directory: Path | None = None
            path_reader = getattr(self._target_agent, "target_workspace_path", None)
            if callable(path_reader):
                try:
                    workspace_directory = path_reader(workspace.workspace_ref)
                except OwnerConflict:
                    workspace_directory = None
            frozen_manifest_path = frozen_input_paths[0] if frozen_input_paths else None
            prompt = self._root_prompt(
                research_context=self._reading_research_context(handle.target_ref, frozen_manifest_path),
                execution_contract=target_execution_context(
                    authority=self._research_graph.query_target_measurement_domain_authority(handle.target_ref),
                    target_ref=handle.target_ref,
                    graph_ref=launch.graph_ref,
                    target_spec_hash=candidate_projection.source_spec_hash,
                    workspace_directory=workspace_directory,
                    frozen_input_manifest_path=frozen_manifest_path,
                ),
                handle=handle,
                candidate=candidate,
                formal_plan=formal_plan,
                launch=launch,
                frozen_input_manifest_path=frozen_manifest_path,
                successor_note=successor_note,
            )
        try:
            self._harnesses.run_or_resume_target_root(
                harness.harness_request_ref,
                prompt=prompt,
                mcp_base_url=self._mcp_base_url,
            )
        except HarnessAdmissionError as error:
            self._set_status(
                target_ref,
                "root_pending",
                error.code,
                next_retry_at=error.next_retry_at,
                upstream_classification=error.upstream_classification,
            )
            return False

        completion = self._harnesses.query_target_root_completion_evidence(target_ref)
        if completion is not None:
            revision = self._finalize(handle=handle, evidence=completion)
            if getattr(revision, "status", None) == "revision_required":
                return self._resume_after_rejection(
                    handle=handle,
                    harness_request_ref=harness.harness_request_ref,
                    revision=revision,
                )
            return getattr(revision, "status", None) in {"completed", "semantic_barrier", "technical_blocker"}
        self._set_status(target_ref, "root_turn_completed")
        return True

    def _finalize(
        self,
        *,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> object | None:
        result = self._finalizer.finalize(handle=handle, evidence=evidence)
        status = getattr(result, "status", None)
        if status not in {"rm_accepted", "revision_required", "completed", "semantic_barrier", "technical_blocker"}:
            raise OwnerConflict("target_root_finalization_invalid")
        pending_code = getattr(result, "pending_code", None)
        if pending_code is not None and type(pending_code) is not str:
            raise OwnerConflict("target_root_finalization_invalid")
        completion_ref = getattr(result, "completion_ref", None)
        target_commit_ref = getattr(result, "target_commit_ref", None)
        if type(completion_ref) is not str or not completion_ref:
            raise OwnerConflict("target_root_finalization_invalid")
        if status == "rm_accepted":
            if target_commit_ref is not None or not pending_code:
                raise OwnerConflict("target_root_finalization_invalid")
        elif status == "revision_required":
            generation = getattr(result, "completion_generation", None)
            rejection_ref = getattr(result, "rejection_ref", None)
            rejection_issuer = getattr(result, "rejection_issuer", None)
            rejection_feedback = getattr(result, "rejection_feedback", None)
            manifest_ref = getattr(result, "manifest_ref", None)
            if (
                target_commit_ref is not None
                or not pending_code
                or type(generation) is not int
                or isinstance(generation, bool)
                or generation < 1
                or type(rejection_ref) is not str
                or not rejection_ref
                or rejection_issuer not in {"research_memory", "research_graph"}
                or type(rejection_feedback) is not str
                or not rejection_feedback
                or (
                    manifest_ref is not None
                    and (type(manifest_ref) is not str or not manifest_ref)
                )
            ):
                raise OwnerConflict("target_root_finalization_invalid")
            self._set_status(handle.target_ref, "revision_required", pending_code)
            return result
        elif status == "semantic_barrier":
            manifest_ref = getattr(result, "manifest_ref", None)
            if (
                target_commit_ref is not None
                or pending_code is not None
                or type(manifest_ref) is not str
                or not manifest_ref
            ):
                raise OwnerConflict("target_root_finalization_invalid")
            self._agent_runtime.publish_target_root_semantic_barrier(
                target_ref=handle.target_ref,
                completion_ref=completion_ref,
                manifest_ref=manifest_ref,
            )
        elif status == "technical_blocker":
            manifest_ref = getattr(result, "manifest_ref", None)
            if (
                target_commit_ref is not None
                or pending_code is not None
                or type(manifest_ref) is not str
                or not manifest_ref
            ):
                raise OwnerConflict("target_root_finalization_invalid")
            self._agent_runtime.publish_target_root_agent_technical_blocker(
                target_ref=handle.target_ref,
                completion_ref=completion_ref,
                manifest_ref=manifest_ref,
            )
        else:
            if (
                type(target_commit_ref) is not str
                or not target_commit_ref
                or pending_code is not None
            ):
                raise OwnerConflict("target_root_finalization_invalid")
            self._agent_runtime.publish_target_root_completion(
                target_ref=handle.target_ref,
                completion_ref=completion_ref,
                target_commit_ref=target_commit_ref,
            )
        self._set_status(
            handle.target_ref,
            "finalizing" if status == "rm_accepted" else status,
            pending_code,
        )
        return result

    def _resume_after_rejection(
        self,
        *,
        handle: TargetWorkHandle,
        harness_request_ref: str,
        revision: object,
    ) -> bool:
        """Wake the same native root Session with one issuer-owned rejection."""

        if self._mcp_base_url is None:
            self._set_status(
                handle.target_ref,
                "revision_required",
                "target_run_mcp_endpoint_unavailable",
            )
            return False
        query_rejections = getattr(
            self._target_root_lifecycle, "query_consecutive_candidate_rejections", None
        )
        if callable(query_rejections):
            consecutive_rejections, anchor_at = query_rejections(
                target_ref=handle.target_ref,
                target_run_ref=handle.target_run_ref,
            )
            now = time.time()
            decision, next_retry_at = evaluate_rejection_backoff(
                consecutive_rejections=consecutive_rejections,
                anchor_at=now if anchor_at is None else anchor_at,
                now=now,
            )
            if decision == "limit_reached":
                record_audit = getattr(
                    self._target_root_lifecycle,
                    "record_target_rejection_limit_audit",
                    None,
                )
                audit_info: dict[str, object] = {}
                if callable(record_audit):
                    audit_info = record_audit(
                        target_ref=handle.target_ref,
                        target_run_ref=handle.target_run_ref,
                        consecutive_rejections=consecutive_rejections,
                        completion_ref=getattr(revision, "completion_ref", None),
                    )
                self._set_status(
                    handle.target_ref,
                    "revision_paused",
                    "target_rejection_limit_reached",
                    operator_required=bool(audit_info.get("operator_required", True)),
                    audit_ref=audit_info.get("audit_ref"),  # type: ignore[arg-type]
                    correlation_ref=audit_info.get("correlation_ref"),  # type: ignore[arg-type]
                )
                return False
            if decision == "backoff_pending":
                self._set_status(
                    handle.target_ref,
                    "revision_backoff_pending",
                    getattr(revision, "pending_code", None),
                    next_retry_at=next_retry_at,
                )
                return False
        revision_request = {
            "completion_generation": getattr(revision, "completion_generation"),
            "completion_ref": getattr(revision, "completion_ref"),
            "manifest_ref": getattr(revision, "manifest_ref"),
            "rejection_ref": getattr(revision, "rejection_ref"),
            "issuer": getattr(revision, "rejection_issuer"),
            "code": getattr(revision, "pending_code"),
            "feedback": getattr(revision, "rejection_feedback"),
        }
        prompt = self._continuation_prompt(
            handle=handle,
            revision_request=revision_request,
            cycle_position=self._target_cycle_position(handle.target_ref),
        )
        try:
            self._harnesses.run_or_resume_target_root(
                harness_request_ref,
                prompt=prompt,
                mcp_base_url=self._mcp_base_url,
            )
        except HarnessAdmissionError as error:
            self._set_status(
                handle.target_ref,
                "revision_required",
                error.code,
                next_retry_at=error.next_retry_at,
                upstream_classification=error.upstream_classification,
            )
            return False
        self._set_status(handle.target_ref, "root_revision_turn_completed")
        return True

    def _target_cycle_position(self, target_ref: str) -> dict[str, object] | None:
        reader = getattr(self._target_graph, "query_target_research_context", None)
        if not callable(reader):
            return None
        try:
            context = reader(target_ref=target_ref)
        except OwnerConflict:
            return None
        position = context.get("cycle_position") if isinstance(context, dict) else None
        return position if isinstance(position, dict) else None

    @staticmethod
    def _continuation_prompt(
        *,
        handle: TargetWorkHandle,
        revision_request: dict[str, object] | None = None,
        cycle_position: dict[str, object] | None = None,
    ) -> str:
        prefix = ""
        if isinstance(cycle_position, dict) and isinstance(cycle_position.get("cycle_ref"), str):
            from meta_research.cycle_position import format_cycle_position_line

            prefix = format_cycle_position_line(
                cycle_position,
                stage="target",
                cycle_ref=str(cycle_position["cycle_ref"]),
            )
        material = {
            "target_ref": handle.target_ref,
            "target_run_ref": handle.target_run_ref,
        }
        if revision_request is None:
            return (
                prefix
                + "继续本 Target 尚未完成的工作。你仍可主动使用本 Session 已授权的 "
                "research_graph/research_memory reader，先核对当前证据和缺口，再按原交接合同提交。\n"
                + canonical_json(material)
            )
        return (
            prefix
            + "本次交接未通过接纳。你仍可主动使用本 Session 已授权的 "
            "research_graph/research_memory reader。针对以下反馈修正 outputs/result.json 及实际受影响的工作，"
            "保留已成立的研究、来源和产物，按原交接合同重新提交。\n"
            + canonical_json({**material, "owner_revision_request": revision_request})
        )

    def _reading_research_context(self, target_ref, frozen_input_manifest_path):
        # Research explanations can acquire later immutable versions. Keep
        # these optional reading files beside, never inside, the exact input
        # manifest whose bytes an already-running Target must retain.
        directory = (Path(frozen_input_manifest_path).parent.parent /
                     "research-note-context" / target_ref
                     if frozen_input_manifest_path else None)
        reader = getattr(self._target_graph, "query_target_reading_context", None)
        if callable(reader):
            return reader(target_ref=target_ref, research_note_directory=directory)
        return self._target_graph.query_target_research_context(target_ref=target_ref)

    @staticmethod
    def _root_prompt(
        *,
        execution_contract: dict[str, object],
        handle: TargetWorkHandle,
        candidate: TargetCandidate,
        formal_plan: FormalPlan,
        launch: object,
        frozen_input_manifest_path: str | None,
        research_context: dict[str, object] | None = None,
        successor_note: dict[str, object] | None = None,
    ) -> str:
        research = dict(research_context or {})
        from meta_research.cycle_position import validate_cycle_position
        position = research.pop("cycle_position", None)
        try:
            validate_cycle_position(position, cycle_ref=research["cycle_ref"])
            if (research["graph_ref"] != launch.graph_ref
                or research["stage_request_ref"] != launch.stage_request_ref
                or research["target_ref"] != handle.target_ref):
                raise ValueError("launch research binding")
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise OwnerConflict("target_cycle_position_invalid") from error
        # These are this Target's selected scientific obligations and handoff,
        # not a discovery catalog. Keep their complete text in the first input;
        # a Bundle workspace path is neither a delivery nor a Target grant.
        material: dict[str, object] = {
            "research_context": research,
            "execution_contract": execution_contract,
            "handle": {name: getattr(handle, name) for name in (
                "target_ref", "target_run_ref", "root_session_ref", "execution_attempt_ref",
                "execution_fence_ref", "execution_input_binding_ref", "recoverable")},
            "candidate": projection_plain_value(candidate),
            "formal_plan": {"formal_plan_ref": formal_plan.formal_plan_ref,
                "briefs": [projection_plain_value(brief) for brief in formal_plan.briefs
                    if brief.experiment_key in candidate.experiment_keys]},
            "target_spec_binding": projection_plain_value(
                getattr(launch, "request").target_spec_binding
            ),
            "accepted_input_target_commit_refs": list(
                handle.accepted_input_target_commit_refs
            ),
            "accepted_input_asset_refs": [
                proof.input_ref for proof in handle.accepted_input_asset_proofs
            ],
            "frozen_input_manifest_path": frozen_input_manifest_path,
            "completion_binding": {
                "owner": "system",
                "required_workspace_paths": {
                    "implementation": "implementation",
                    "result": "outputs/result.json",
                },
                "optional_workspace_paths": {
                    "data": "outputs/data",
                    "checkpoint": "outputs/checkpoints",
                    "analysis": "outputs/analysis",
                    "environment": "outputs/environments",
                    "literature": "outputs/literature",
                    "log": "logs",
                },
                "result_document_fields": [
                    "baseline",
                    "runs",
                    "retained_artifacts",
                    "candidates",
                    "notes",
                ],
                "runs_evaluation_fields": [
                    "status",
                    "metrics",
                    "summary",
                    "verdict",
                    "artifact_paths",
                    "checkpoint_paths",
                    "evaluation_attempt_ref",
                ],
                "retained_artifact_roles": [
                    "data",
                    "checkpoint",
                    "analysis",
                    "environment",
                    "literature",
                    "log",
                ],
                "barrier_branches": {
                    "mutually_exclusive": ["committed (runs + notes)", "semantic_barrier", "technical_blocker"],
                    "forbidden_fields": ["origin"],
                    "shared_inner_fields": {
                        "reason": "1..4000 chars",
                        "attempted_work": "1..4000 chars",
                        "evidence_refs": "optional unique nonempty strings",
                        "artifact_paths": "optional canonical relative workspace paths",
                        "required_changes": "optional unique nonempty strings",
                    },
                    "retained_artifacts": "optional [{path, role}]",
                    "notes": "optional string",
                },
                "system_carried_fields": [
                    "target_ref", "target_run_ref", "root_session_ref",
                    "graph_ref", "question_ref", "target_spec_hash",
                    "protocol_version_ref", "schema_ref",
                    "execution_attempt_ref", "execution_fence_ref",
                    "execution_input_binding_ref", "target_spec_binding",
                    "frozen_input_manifest_path", "result_schema_ref",
                    "implementation_revision_ref",
                ],
                "system_carried_fields_policy": (
                    "Automatically attached by the system; do NOT copy these fields into outputs/result.json."
                ),
                "root_final_text": "exact text and UTF-8 sha256",
            },
        }
        if successor_note is not None:
            material["successor_note"] = successor_note
        goal_guidance = (
            "其中 Quest Goal 版本是本 Target 继承的冻结有效版本，可被证据质疑；"
            "不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。"
            if isinstance(research.get("quest_goal_revision"), dict)
            else "当前 Target context 未携带 Quest Goal revision。"
        )
        from meta_research.cycle_position import format_cycle_position_line
        return (
            format_cycle_position_line(
                position, stage="target", cycle_ref=research["cycle_ref"]
            )
            + STAGE_CONTEXT_DELIVERY_GUIDANCE +
            target_execution_skill_text() + "\n\n"
            "下列 research_context 与 execution_contract 携带本 Target 适用的 Owner 冻结科学正文与合同。"
            + goal_guidance
            + "按角色方法在本次范围内实施或恢复，保留已成立的研究、来源和产物。"
            "按 completion_binding 交付真实文件、结果及未完成事项。"
            "frozen_input_manifest_path 是实际冻结原件的只读绝对路径；inputs/manifest.json 只是指针。"
            "缺少必需依据时保留准确来源和阻塞，继续可独立推进的已授权工作。\n\n"
            "Exact Owner context:\n" + canonical_json(material)
        )

    def _set_status(
        self,
        target_ref: str,
        phase: str,
        pending_code: str | None = None,
        *,
        next_retry_at: float | None = None,
        operator_required: bool = False,
        audit_ref: str | None = None,
        correlation_ref: str | None = None,
        upstream_classification: str | None = None,
    ) -> None:
        self._status_by_target[target_ref] = TargetRunRuntimeStatus(
            target_ref=target_ref,
            phase=phase,
            pending_code=pending_code,
            next_retry_at=next_retry_at,
            operator_required=operator_required,
            audit_ref=audit_ref,
            correlation_ref=correlation_ref,
            upstream_classification=upstream_classification,
        )

    def _record_missing_terminal_proof_block(
        self,
        *,
        target_ref: str,
        run_ref: str,
        cancel_ref: str | None,
    ) -> None:
        if self._database is not None and not self._is_missing_terminal_proof_block_active(target_ref):
            with self._database.fenced_write() as connection:
                upsert_authoritative_block(
                    connection,
                    block_id=f"target:{target_ref}:provider_terminal_proof_missing",
                    scope_kind="target",
                    scope_ref=target_ref,
                    run_ref=run_ref,
                    target_ref=target_ref,
                    block_reason="provider_terminal_proof_missing",
                    allowed_actions=("confirm_process_closed_and_retry_cancel",),
                    summary=f"Target {target_ref} cancel aborted without terminal process proof; manual check required.",
                    summary_zh=f"子课题工位 {target_ref} 停止取消时缺少进程终话证明，请人工确认进程关闭。",
                    action_hint_zh="确认宿主机上对应子进程已全部终止后，点击确认并重试取消。",
                    details={
                        "target_run_ref": run_ref,
                        "cancel_ref": cancel_ref,
                    },
                )
        self._set_status(
            target_ref,
            "cancel_pending",
            "provider_terminal_proof_missing",
            operator_required=True,
        )

    def _complete_cancelled_target(self, *, target_ref: str) -> bool:
        cancelled = self._target_root_lifecycle.mark_cancelled(target_ref=target_ref)
        if cancelled.status != "cancelled":
            raise OwnerConflict("target_root_cancel_integrity_invalid")
        if self._database is not None:
            now = time.time()
            with self._database.fenced_write() as connection:
                connection.execute(
                    text(
                        "UPDATE ar_authoritative_blocks "
                        "SET status = 'resolved', resolved_at = :now, "
                        "resolved_action = 'late_receipt_reconciled', updated_at = :now "
                        "WHERE block_id = :bid AND status = 'active'"
                    ),
                    {
                        "bid": f"target:{target_ref}:provider_terminal_proof_missing",
                        "now": now,
                    },
                )
        self._set_status(target_ref, "cancelled")
        return True


def _iter_target_supervisor_request_paths(
    workspace_path: Path,
    harnesses: object,
    target_ref: str,
    *,
    database: Database | None = None,
    target_run_ref: str | None = None,
):
    """Yield local and harness-adapter supervisor-request.json paths belonging to this target."""
    from meta_research.provider_supervisor import (
        ProviderSupervisorError,
        read_supervisor_request,
        read_transport_envelope,
    )

    seen: set[Path] = set()
    ws_ops_dir = workspace_path / "provider-operations"
    if ws_ops_dir.is_dir():
        for pattern in ("*/supervisor-request.json", "*/*/supervisor-request.json"):
            for req_file in ws_ops_dir.glob(pattern):
                resolved = req_file.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    yield req_file

    adapters = getattr(harnesses, "_adapters", None)
    if not isinstance(adapters, dict):
        return
    inv_hashes: list[str] = []
    if database is not None and target_run_ref:
        with database.read() as connection:
            inv_hashes = [
                str(r[0])
                for r in connection.execute(
                    text(
                        "SELECT DISTINCT invocation_hash FROM ar_harness_provider_operations "
                        "WHERE run_ref = :run_ref AND invocation_hash IS NOT NULL"
                    ),
                    {"run_ref": target_run_ref},
                ).all()
                if r[0]
            ]
    try:
        resolved_ws = str(workspace_path.resolve())
    except OSError:
        resolved_ws = str(workspace_path)
    for adapter in adapters.values():
        candidates = (adapter, getattr(adapter, "_runner", None))
        for candidate in candidates:
            if candidate is None:
                continue
            cand_ws = getattr(candidate, "_workspace", None)
            transport_key = getattr(candidate, "_transport_key", None)
            if cand_ws is None or not isinstance(transport_key, (bytes, bytearray)):
                continue
            cand_root = Path(cand_ws)
            key_bytes = bytes(transport_key)
            for inv_hash in inv_hashes:
                if len(inv_hash) < 2:
                    continue
                binding_file = cand_root / "owner-invocation-bindings" / inv_hash[:2] / f"{inv_hash}.json"
                if not binding_file.is_file():
                    continue
                try:
                    binding = read_transport_envelope(binding_file, key_bytes)
                except (OSError, ValueError, ProviderSupervisorError):
                    continue
                digest = binding.get("transport_invocation_hash")
                if not isinstance(digest, str) or len(digest) < 2:
                    continue
                req_file = cand_root / "provider-operations" / digest[:2] / digest / "supervisor-request.json"
                if req_file.is_file():
                    resolved = req_file.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        yield req_file
            adapter_ops_dir = cand_root / "provider-operations"
            if not adapter_ops_dir.is_dir():
                continue
            for req_file in adapter_ops_dir.glob("*/*/supervisor-request.json"):
                resolved = req_file.resolve()
                if resolved in seen:
                    continue
                try:
                    envelope = read_supervisor_request(req_file, key_bytes)
                except (OSError, ValueError, ProviderSupervisorError):
                    continue
                scope = envelope.get("operation_scope")
                if envelope.get("working_directory") == resolved_ws or (
                    isinstance(scope, dict) and scope.get("target_ref") == target_ref
                ):
                    seen.add(resolved)
                    yield req_file


__all__ = [
    "TargetRunFinalizerInterface",
    "TargetRunRuntime",
    "TargetRunRuntimeStatus",
]
