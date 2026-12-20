"""Closed single-target local fault predicate (r9 Ticket #03 / Q6).

Only strictly proven, isolated single-target local failures with exhausted local
recovery and closed process trees qualify for system termination cards (enabled
at #09 Bundle Inbox cutover). Everything else routes to HUMAN_INTERVENE scoped
to the actual impacted resource or stage.
"""
from __future__ import annotations

import errno
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


# Enabled at #09 close_bundle cutover: strictly proven single-target local faults
# publish system-originated TechnicalBlocker cards into Bundle Inbox.
SYSTEM_STOP_INBOX_DISPATCH_ENABLED = True

_UNCONDITIONAL_LOCAL_FAULTS = frozenset(
    {
        "provider_output_limit",
        "provider_descendant_process",
    }
)


@dataclass(frozen=True, slots=True)
class LocalFaultEvidence:
    failure_kind: str
    core_db_healthy: bool
    process_tree_closed: bool
    has_unresolved_remote_effect: bool
    local_recovery_exhausted: bool
    kernel_oom_confirmed: bool = False
    errno_code: int | None = None
    workspace_st_dev: int | None = None
    core_db_st_dev: int | None = None
    workspace_path: Path | None = None
    core_db_path: Path | None = None
    provider_account_circuit_open: bool = False
    concurrent_provider_failures_in_window: int = 0
    resource_key: str | None = None


@dataclass(frozen=True, slots=True)
class LocalFaultDecision:
    is_single_target_local: bool
    disposition: Literal["SYSTEM_TERMINATE_TARGET", "HUMAN_INTERVENE"]
    impact_scope: Literal["target", "resource", "system"]
    reason_code: str
    resource_key: str | None = None


def _resolve_st_dev(explicit: int | None, path: Path | None) -> int | None:
    if explicit is not None:
        return explicit
    if path is None:
        return None
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def evaluate_single_target_local_fault(
    evidence: LocalFaultEvidence,
) -> LocalFaultDecision:
    """Evaluate Q6 closed single-target local fault whitelist."""

    if not evidence.core_db_healthy:
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="system",
            reason_code="core_db_unhealthy",
            resource_key=evidence.resource_key or "sqlite:core",
        )
    if not evidence.process_tree_closed:
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="resource",
            reason_code="process_tree_closure_unproven",
            resource_key=evidence.resource_key,
        )
    if evidence.has_unresolved_remote_effect:
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="resource",
            reason_code="unresolved_remote_effect",
            resource_key=evidence.resource_key,
        )
    if not evidence.local_recovery_exhausted:
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="target",
            reason_code="local_recovery_not_exhausted",
            resource_key=evidence.resource_key,
        )

    kind = evidence.failure_kind
    if kind in _UNCONDITIONAL_LOCAL_FAULTS:
        return LocalFaultDecision(
            is_single_target_local=True,
            disposition="SYSTEM_TERMINATE_TARGET",
            impact_scope="target",
            reason_code=kind,
        )

    if kind == "kernel_oom":
        if evidence.kernel_oom_confirmed:
            return LocalFaultDecision(
                is_single_target_local=True,
                disposition="SYSTEM_TERMINATE_TARGET",
                impact_scope="target",
                reason_code="kernel_oom",
            )
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="resource",
            reason_code="unconfirmed_oom_or_sigkill",
            resource_key=evidence.resource_key,
        )

    if kind in {"workspace_disk_quota", "io_failed"}:
        ws_dev = _resolve_st_dev(evidence.workspace_st_dev, evidence.workspace_path)
        db_dev = _resolve_st_dev(evidence.core_db_st_dev, evidence.core_db_path)
        isolated_mount = ws_dev is not None and db_dev is not None and ws_dev != db_dev
        if evidence.errno_code == errno.EDQUOT or isolated_mount:
            return LocalFaultDecision(
                is_single_target_local=True,
                disposition="SYSTEM_TERMINATE_TARGET",
                impact_scope="target",
                reason_code=kind,
            )
        shared_mount = f"mount:{db_dev}" if db_dev is not None else (evidence.resource_key or "disk:shared")
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="resource",
            reason_code="shared_disk_io_failure",
            resource_key=shared_mount,
        )

    if kind == "provider_timeout":
        if (
            not evidence.provider_account_circuit_open
            and evidence.concurrent_provider_failures_in_window == 0
        ):
            return LocalFaultDecision(
                is_single_target_local=True,
                disposition="SYSTEM_TERMINATE_TARGET",
                impact_scope="target",
                reason_code="provider_timeout",
            )
        return LocalFaultDecision(
            is_single_target_local=False,
            disposition="HUMAN_INTERVENE",
            impact_scope="resource",
            reason_code="shared_provider_timeout_or_circuit_open",
            resource_key=evidence.resource_key or "provider:codex:default",
        )

    return LocalFaultDecision(
        is_single_target_local=False,
        disposition="HUMAN_INTERVENE",
        impact_scope="resource",
        reason_code=kind or "non_local_fault",
        resource_key=evidence.resource_key,
    )
