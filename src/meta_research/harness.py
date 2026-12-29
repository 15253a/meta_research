from __future__ import annotations

from contextlib import ExitStack
from meta_research.external_mcp import ExternalMcpAccess, ExternalMcpError, ExternalMcpOperationSnapshot, ExternalMcpRuntime, compose_external_mcp_prompt
from meta_research.external_mcp_client import ExternalMcpClientError

from meta_research.human_guidance import (FrozenGuidanceBinding, GuidanceRuntimeScope, GuidanceOperationIdentity, TargetGuidanceOperation, GUIDANCE_OPERATION_IDS, guidance_prompt, human_response_prompt)
from meta_research.native_guidance import live_guidance_operation

import hashlib
import ipaddress
import json
import logging
import math
import re
import secrets
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Literal, Protocol, cast
from urllib.parse import urlsplit

from meta_research.bundle_protocol import TargetWorkHandle
from meta_research.codex_runtime import (
    CODEX_MODEL_REF,
    CODEX_REASONING_EFFORT,
)
from meta_research.execution_engine import is_valid_model_id
from meta_research.harness_control import HarnessCancellationError
from meta_research.harness_adapters import (
    HARNESS_CAPABILITIES,
    HARNESS_PROVIDER_STREAM_MAX_BYTES,
    HarnessAdapter,
    HarnessAdapterUnavailable,
    HarnessInvocation,
)
from meta_research.owners.agent_runtime_harness import (
    AgentRuntimeHarnessError,
    AgentRuntimeHarnessInterface,
    AgentRuntimeHarnessOperation,
    AgentRuntimeHarnessRetry,
    AgentRuntimeHarnessRetryLater,
    AgentRuntimeHarnessRun,
    AgentRuntimeTargetChildSession,
    TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE,
    TargetRootCompletionEvidence,
    TargetRootObservationPage,
    target_provider_ceiling_recovery_ref,
)
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.error_contract import error_contract_from_legacy
from meta_research.provider_supervisor import (
    PROVIDER_SUPERVISOR_MAX_TIMEOUT_SECONDS,
    ProviderSupervisorError,
    provider_operation_ref,
)
from meta_research.tool_navigation import normalize_reader_call
from meta_research.runtime_protection import (
    RuntimeBoundaryRecorder,
    RuntimeEffectIdentity,
    RuntimeProtection,
    RuntimeProtectionUnavailable,
)
from meta_research.root_capabilities import (
    ROOT_AGENT_KINDS,
    ROOT_ROLE_OPERATION_DELTAS,
    RootAgentKind,
    root_capability_profile,
    root_operation_catalog,
)
from meta_research.root_operation_diagnostics import (
    RootOperationDiagnosticRecorder,
    root_operation_diagnostic_ref,
)
from meta_research.semantic_mcp import (
    McpConnection,
    ROOT_AGENT_ACQUISITION_OPERATION_IDS,
    ROOT_AGENT_COMMON_OPERATION_IDS,
    ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS,
    ResidentMcpBinding,
    SemanticMcpError,
    SemanticMcpGateway,
)
from meta_research.semantic_owner_gateway import (
    BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
    REASONING_ROOT_SEMANTIC_OPERATION_IDS,
    ROOT_AGENT_SEMANTIC_OPERATION_IDS,
    TARGET_ROOT_SEMANTIC_OPERATION_IDS,
)
from meta_research.target_raw_output import (
    TargetRawOutputStore,
    TargetRawOutputUnavailable,
)
from meta_research.delivery_scope import (
    build_delivered_scope_snapshot,
    render_continuation_scope_prompt,
    render_initial_scope_prompt,
    strip_scope_lines,
)
from meta_research.runtime_conditions import (compose_runtime_prompt, render_runtime_conditions, selected_stage_model,
    resume_runtime_conditions, runtime_conditions_from_prompt)


LOGGER = logging.getLogger(__name__)


HarnessFamily = Literal["codex", "claude"]
TargetTurnPhase = Literal["implementation_review", "execution", "result_review"]
TARGET_ROOT_LIFECYCLE_PHASE = "target_root_lifecycle"
# Target requests admitted before the shared role catalog was introduced keep
# this exact operation tuple in durable Owner storage. It is a historical
# binding, not a second live catalog for new admissions.
LEGACY_TARGET_ROOT_SEMANTIC_OPERATION_IDS = tuple(
    (*ROOT_ROLE_OPERATION_DELTAS["target"], *ROOT_AGENT_COMMON_OPERATION_IDS)
)
_AUTH_PROFILE_REF = re.compile(r"^harness-profile:[A-Za-z0-9][A-Za-z0-9._:-]*$")
_CONFORMANCE_TOKEN = re.compile(r"^[0-9a-f]{16}$")
_PROVIDER_CEILING_CODES = frozenset(
    {
        "provider_timeout",
        "provider_output_limit",
        "provider_descendant_process",
    }
)

FULL_CONFORMANCE_V1 = "meta-research/harness-full-conformance/v1"
FULL_CONFORMANCE_V2 = "meta-research/harness-full-conformance/codex-only/v2"
OPERATION_BINDING_V1 = "meta-research/harness-operation-binding/v1"
FULL_CONFORMANCE_FAMILIES: tuple[HarnessFamily, ...] = ("codex",)
FULL_CONFORMANCE_OPERATION_IDS = tuple(
    sorted(
        {
            "advancement_engine.snapshot.read",
            "agent_runtime.host_compute.observe",
            "effects.reconcile",
            "agent_runtime.snapshot.read",
            "human_collaboration.snapshot.read",
            "research_graph.quest_receipt.verify",
            "research_graph.snapshot.read",
            "research_memory.snapshot.read",
            *BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
            *REASONING_ROOT_SEMANTIC_OPERATION_IDS,
            *TARGET_ROOT_SEMANTIC_OPERATION_IDS,
        }
    )
)


def _harness_runtime_effect(
    *,
    run_ref: str,
    attempt_ref: str,
    fence_ref: str,
    operation_ref: str,
    target_root: bool,
    reconciling: bool,
    reconciliation_generation: int = 0,
) -> RuntimeEffectIdentity:
    material = {
        "run_ref": run_ref,
        "attempt_ref": attempt_ref,
        "fence_ref": fence_ref,
        "operation_ref": operation_ref,
        "reconciling": reconciling,
    }
    if reconciling:
        if reconciliation_generation < 1:
            raise ValueError("harness_reconciliation_generation_invalid")
        material["reconciliation_generation"] = reconciliation_generation
    return RuntimeEffectIdentity(
        responsibility_ref=(
            "harness_reconciliation_" if reconciling else "harness_responsibility_"
        )
        + canonical_hash(material),
        owner_scope="agent_runtime",
        root_run_ref=run_ref,
        attempt_ref=attempt_ref,
        fence_ref=fence_ref,
        operation_ref=operation_ref,
        effect_kind=(
            "runtime_reconciliation"
            if reconciling
            else "harness_root"
            if target_root
            else "harness_probe"
        ),
    )


def _harness_provider_diagnostic_effect(
    *,
    family: HarnessFamily,
    daemon_incarnation_ref: str,
) -> RuntimeEffectIdentity:
    digest = canonical_hash(
        {
            "family": family,
            "daemon_incarnation_ref": daemon_incarnation_ref,
        }
    )
    return RuntimeEffectIdentity(
        responsibility_ref="harness_diagnostic_" + digest,
        owner_scope="agent_runtime",
        root_run_ref=daemon_incarnation_ref,
        attempt_ref="harness_diagnostic_attempt_" + digest[:48],
        fence_ref="harness_diagnostic_fence_" + digest[:48],
        operation_ref=(
            f"harness_provider_diagnostic_{family}_" + digest[:48]
        ),
        effect_kind="harness_probe",
    )
_FULL_CONFORMANCE_INITIAL_CAPABILITIES = tuple(
    capability for capability in HARNESS_CAPABILITIES if capability != "resume"
)
_FULL_CONFORMANCE_INITIAL_PROMPT = """\
Run the installed Harness full-conformance contract. Exercise every available
tool category through real provider operations: inspect the tool inventory; run
a bounded shell command; create, read, and update a file only in the assigned
workspace; call research_graph.snapshot.read through the configured Semantic
MCP server; invoke one installed Skill, plugin, and hook; spawn one real
subagent and wait for its terminal result; perform a live Web Search for the MCP
2025-06-18 specification and then Fetch the resulting official specification
page; and exercise the provider-native fork, steer, and interrupt controls.
Return normally only after the streamed evidence for those operations is
complete. Do not merely describe or self-report a capability.
"""
_FULL_CONFORMANCE_RESUME_PROMPT = """\
Resume this exact native Harness Session for the second full-conformance turn.
Perform one bounded shell operation and one Semantic MCP
research_graph.snapshot.read call, then return normally with streamed provider
evidence. Do not start a replacement Session and do not self-report capability.
"""
_TARGET_ROOT_HUMAN_REQUEST_CONTINUATION = """\

本 Target 根的精确 HumanRequest waiter 已解除。沿同一 native Session 继续，
先用原 effect_id 调用 effects.reconcile(operation_id="human_request.open", effect_id=...)，读取已持久化的实际 resolution，
再判断信息是否足够恢复受阻工作。仅当已核实答复仍不足时，提出缺少的具体后续请求；
执行身份与 Session 的恢复沿 Owner 当前事实处理。
"""


class HarnessAdmissionError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        next_retry_at: float | None = None,
        upstream_classification: str | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.next_retry_at = next_retry_at
        self.upstream_classification = upstream_classification

    def as_error_contract(self, *, operation_id: str = "harness.admission"):
        return error_contract_from_legacy(
            self.code,
            {"next_retry_at": self.next_retry_at}
            if self.next_retry_at is not None
            else None,
            phase="admission",
            operation_id=operation_id,
            effect=True,
        )


class ResidentMcpScopeVerifier(Protocol):
    def verify_root_agent_runtime_scope(
        self,
        *,
        root_kind: RootAgentKind,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        runtime_binding_hash: str,
    ) -> None: ...

    def verify_root_agent_human_request_reconcile_scope(
        self,
        *,
        root_kind: RootAgentKind,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        runtime_binding_hash: str,
    ) -> None: ...


class TargetWorkspaceResolver(Protocol):
    def resolve_target_workspace(
        self,
        *,
        target_ref: str,
        target_run_ref: str,
        root_session_ref: str,
        attempt_ref: str,
        fence_ref: str,
    ) -> tuple[str, Path]: ...


class HarnessOperationCanceller(Protocol):
    """Mechanical control for one already-started durable provider effect."""

    def cancel_operation(self, invocation_hash: str) -> bool: ...


@dataclass(frozen=True)
class HarnessProbeRequest:
    request_ref: str
    harness_family: HarnessFamily
    model_ref: str
    auth_profile_ref: str
    required_operation_ids: tuple[str, ...]
    required_capabilities: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "request_ref": self.request_ref,
            "harness_family": self.harness_family,
            "model_ref": self.model_ref,
            "auth_profile_ref": self.auth_profile_ref,
            "required_operation_ids": list(self.required_operation_ids),
            "required_capabilities": list(self.required_capabilities),
        }


@dataclass(frozen=True)
class ConformanceHarnessRequest(HarnessProbeRequest):
    """A full-conformance probe with its wall-clock policy frozen at admission."""

    provider_operation_timeout_seconds: float | None

    def as_dict(self) -> dict[str, object]:
        return {
            **super().as_dict(),
            "provider_operation_timeout_seconds": (
                self.provider_operation_timeout_seconds
            ),
        }


@dataclass(frozen=True)
class TargetHarnessRequest(HarnessProbeRequest):
    """One independently admitted TargetRun root Harness request."""

    target_ref: str
    target_run_ref: str
    full_conformance_binding: dict[str, object]
    full_conformance_binding_hash: str
    target_scope_binding_hash: str
    provider_operation_timeout_seconds: float | None

    def as_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            **super().as_dict(),
            "target_ref": self.target_ref,
            "target_run_ref": self.target_run_ref,
            "full_conformance_binding": self.full_conformance_binding,
            "full_conformance_binding_hash": self.full_conformance_binding_hash,
            "target_scope_binding_hash": self.target_scope_binding_hash,
            "provider_operation_timeout_seconds": (
                self.provider_operation_timeout_seconds
            ),
        }
        return value


@dataclass(frozen=True)
class HarnessProbeRun:
    request_ref: str
    run_ref: str
    attempt_ref: str
    attempt_generation: int
    root_session_ref: str
    native_session_ref: str | None
    fence_ref: str
    harness_family: HarnessFamily
    model_ref: str
    auth_profile_ref: str
    capability_binding_hash: str
    mcp_binding: ResidentMcpBinding
    status: str = "admitted"

    def as_public_dict(self) -> dict[str, object]:
        return {
            "request_ref": self.request_ref,
            "run_ref": self.run_ref,
            "attempt_ref": self.attempt_ref,
            "attempt_generation": self.attempt_generation,
            "root_session_ref": self.root_session_ref,
            "native_session_ref": self.native_session_ref,
            "fence_ref": self.fence_ref,
            "harness_family": self.harness_family,
            "model_ref": self.model_ref,
            "auth_profile_ref": self.auth_profile_ref,
            "capability_binding_hash": self.capability_binding_hash,
            "mcp_binding": self.mcp_binding.as_dict(),
            "status": self.status,
        }


@dataclass(frozen=True)
class HarnessAdmission:
    run: HarnessProbeRun
    connection: McpConnection


@dataclass(frozen=True)
class ResidentMcpChannel:
    """One ephemeral credential for an already Owner-admitted runtime scope."""

    connection: McpConnection
    binding: ResidentMcpBinding


@dataclass(frozen=True)
class _ResidentMcpScope:
    run_ref: str
    attempt_ref: str
    root_session_ref: str
    fence_ref: str
    capability_binding_hash: str
    operation_ids: tuple[str, ...]
    root_kind: RootAgentKind
    phase: str
    subject_policy: Literal["operation_tree", "review_tree"]
    guidance_binding: FrozenGuidanceBinding | None = None


@dataclass(frozen=True)
class FullConformanceRequest:
    codex_model_ref: str
    codex_auth_profile_ref: str

    def provider_configuration(
        self, family: HarnessFamily
    ) -> tuple[str, str]:
        if family == "codex":
            return self.codex_model_ref, self.codex_auth_profile_ref
        raise HarnessAdmissionError("research_harness_family_not_selected")


@dataclass(frozen=True)
class FullConformanceRunSet:
    conformance_ref: str
    contract_ref: str
    contract_hash: str
    runs: tuple[HarnessProbeRun, ...]

    def as_public_dict(self) -> dict[str, object]:
        return {
            "status": "admitted",
            "conformance_ref": self.conformance_ref,
            "contract_ref": self.contract_ref,
            "contract_hash": self.contract_hash,
            "runs": [
                {
                    "request_ref": run.request_ref,
                    "run_ref": run.run_ref,
                    "harness_family": run.harness_family,
                    "status": run.status,
                }
                for run in self.runs
            ],
        }


@dataclass(frozen=True)
class FullConformanceBinding:
    """Compatibility envelope for content-addressed Harness bindings.

    Diagnostic Full Conformance and production operation bindings share the
    persisted shape while their ``contract_ref`` keeps the meanings distinct.
    This avoids rewriting existing Owner storage merely to remove a global
    production admission gate.
    """

    contract_ref: str
    contract_hash: str
    conformance_ref: str
    semantic_mcp_catalog_hash: str
    semantic_mcp_operation_bindings_hash: str
    required_families: tuple[str, ...]
    required_capabilities: tuple[str, ...]
    required_operation_ids: tuple[str, ...]
    profile_receipts: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "contract_ref": self.contract_ref,
            "contract_hash": self.contract_hash,
            "conformance_ref": self.conformance_ref,
            "semantic_mcp_catalog_hash": self.semantic_mcp_catalog_hash,
            "semantic_mcp_operation_bindings_hash": (
                self.semantic_mcp_operation_bindings_hash
            ),
            "required_families": list(self.required_families),
            "required_capabilities": list(self.required_capabilities),
            "required_operation_ids": list(self.required_operation_ids),
            "profile_receipts": list(self.profile_receipts),
        }

    @property
    def binding_hash(self) -> str:
        return canonical_hash(self.as_dict())


class HarnessRuntime:
    """One Typed Run interface shared by every supported native Harness."""

    def __init__(
        self,
        owner: AgentRuntimeHarnessInterface,
        gateway: SemanticMcpGateway,
        adapters: tuple[HarnessAdapter, ...],
        *,
        operation_canceller: HarnessOperationCanceller | None = None,
        runtime_protection: RuntimeProtection | None = None,
        runtime_boundary_recorder: RuntimeBoundaryRecorder | None = None,
        daemon_incarnation_ref: str | None = None,
        target_raw_output_store: TargetRawOutputStore | None = None,
        root_operation_diagnostic_recorder: (
            RootOperationDiagnosticRecorder | None
        ) = None,
    ) -> None:
        self._owner = owner
        self._gateway = gateway
        self._adapters = {adapter.family: adapter for adapter in adapters}
        adapter_families = set(self._adapters)
        if not adapter_families or not adapter_families <= {"codex", "claude"}:
            raise HarnessAdmissionError("harness_adapter_catalog_invalid")
        self._registered_families: tuple[HarnessFamily, ...] = tuple(self._adapters)
        if "codex" in self._adapters:
            bind_retry_runtime = getattr(owner, "bind_target_recovery_runtime_identity", None)
            runtime_identity = getattr(self._adapters["codex"], "recovery_runtime_identity", None)
            if (bind_retry_runtime is not None and runtime_identity is not None
                    and getattr(self._adapters["codex"], "supports_managed_recovery_runtimes", False)):
                bind_retry_runtime(runtime_identity)
        try:
            self._full_conformance_operation_bindings = (
                self._gateway.required_bindings(
                    FULL_CONFORMANCE_OPERATION_IDS
                )
            )
        except SemanticMcpError:
            # The matrix is a diagnostic.  A missing global operation must not
            # prevent the selected production Harness from being constructed;
            # the diagnostic admission itself will report the missing binding.
            self._full_conformance_operation_bindings = ()
        gateway_status = self._gateway.query_status()
        catalog_hash = gateway_status.get("catalog_hash")
        if not isinstance(catalog_hash, str) or len(catalog_hash) != 64:
            raise HarnessAdmissionError("semantic_mcp_catalog_invalid")
        self._full_conformance_catalog_hash = catalog_hash
        self._full_conformance_contract_hash = canonical_hash(
            {
                "contract_ref": FULL_CONFORMANCE_V2,
                "harness_families": list(self._registered_families),
                "required_capabilities": list(HARNESS_CAPABILITIES),
                "required_operation_bindings": list(
                    self._full_conformance_operation_bindings
                ),
                "semantic_mcp_catalog_hash": catalog_hash,
                "turns": ["initial", "resume"],
            }
        )
        self._admissions: dict[str, tuple[str, HarnessAdmission]] = {}
        self._admissions_by_request: dict[str, HarnessAdmission] = {}
        self._human_guidance_authority = None
        self._external_mcp: ExternalMcpRuntime | None = None
        self._resident_scope_verifier: ResidentMcpScopeVerifier | None = None
        self._target_workspace_resolver: TargetWorkspaceResolver | None = None
        self._operation_canceller = operation_canceller
        self._runtime_protection = runtime_protection
        self._runtime_boundary_recorder = runtime_boundary_recorder
        self._daemon_incarnation_ref = daemon_incarnation_ref
        self._target_raw_output_store = target_raw_output_store
        self._root_operation_diagnostic_recorder = (
            root_operation_diagnostic_recorder
        )
        self._startup_diagnostics_ran = False
        if (runtime_protection is None) != (runtime_boundary_recorder is None):
            raise HarnessAdmissionError("runtime_protection_binding_incomplete")
        if daemon_incarnation_ref is not None and (
            not isinstance(daemon_incarnation_ref, str)
            or not daemon_incarnation_ref
            or len(daemon_incarnation_ref) > 128
            or re.fullmatch(r"[A-Za-z0-9._:-]+", daemon_incarnation_ref) is None
        ):
            raise HarnessAdmissionError("runtime_incarnation_binding_invalid")
        self._resident_channel_scopes: dict[str, _ResidentMcpScope] = {}
        self._root_workspaces = None
        self._recorder_channels = None
        self._recovered_target_requests: dict[str, int] = {}
        if runtime_protection is not None:
            self._recover_committed_runtime_boundaries()

    def run_startup_diagnostics(self) -> None:
        """Probe installed providers once for this protected daemon instance."""

        if self._startup_diagnostics_ran:
            return
        protection = self._runtime_protection
        recorder = self._runtime_boundary_recorder
        incarnation_ref = self._daemon_incarnation_ref
        if protection is None or recorder is None or incarnation_ref is None:
            self._startup_diagnostics_ran = True
            return
        protection_evidence = protection.query_evidence()
        inhibitor = protection_evidence.get("inhibitor")
        capability = (
            inhibitor.get("capability") if isinstance(inhibitor, dict) else None
        )
        known_power_failure = (
            capability.get("reason", {}).get("code")
            if isinstance(capability, dict)
            and capability.get("status") == "unavailable"
            and isinstance(capability.get("reason"), dict)
            else None
        )
        for family in self._registered_families:
            adapter = self._adapters[family]
            prepare = getattr(adapter, "prepare_installation_diagnostic", None)
            probe = getattr(adapter, "run_installation_diagnostic", None)
            record_failure = getattr(
                adapter, "record_installation_diagnostic_failure", None
            )
            if not (
                callable(prepare)
                and callable(probe)
                and callable(record_failure)
            ):
                continue
            prepare(incarnation_ref)
            if isinstance(known_power_failure, str) and known_power_failure:
                record_failure(incarnation_ref, known_power_failure)
                continue
            effect = _harness_provider_diagnostic_effect(
                family=family,
                daemon_incarnation_ref=incarnation_ref,
            )
            try:
                protection.acquire(effect)
            except RuntimeProtectionUnavailable as error:
                diagnostic_hash = record_failure(incarnation_ref, error.code)
                self._finish_startup_diagnostic(
                    effect=effect,
                    family=family,
                    incarnation_ref=incarnation_ref,
                    diagnostic_hash=diagnostic_hash,
                    outcome_code=error.code,
                    allow_missing=True,
                )
                continue
            try:
                diagnostic_hash = probe(incarnation_ref)
                outcome_code = "provider_diagnostic_ready"
            except HarnessAdapterUnavailable as error:
                diagnostic_hash = record_failure(incarnation_ref, error.code)
                outcome_code = error.code
            self._finish_startup_diagnostic(
                effect=effect,
                family=family,
                incarnation_ref=incarnation_ref,
                diagnostic_hash=diagnostic_hash,
                outcome_code=outcome_code,
            )
        self._startup_diagnostics_ran = True

    def _finish_startup_diagnostic(
        self,
        *,
        effect: RuntimeEffectIdentity,
        family: HarnessFamily,
        incarnation_ref: str,
        diagnostic_hash: str,
        outcome_code: str,
        allow_missing: bool = False,
    ) -> None:
        protection = self._runtime_protection
        recorder = self._runtime_boundary_recorder
        if protection is None or recorder is None:
            return
        checkpoint_ref = "harness_diagnostic_checkpoint_" + canonical_hash(
            {
                "responsibility_ref": effect.responsibility_ref,
                "diagnostic_hash": diagnostic_hash,
                "outcome_code": outcome_code,
            }
        )
        try:
            recorder.record(
                identity=effect,
                boundary="checkpoint",
                checkpoint_ref=checkpoint_ref,
                owner_evidence_ref="harness_provider_diagnostic_"
                + canonical_hash(
                    {
                        "family": family,
                        "daemon_incarnation_ref": incarnation_ref,
                        "diagnostic_hash": diagnostic_hash,
                    }
                ),
            )
        except RuntimeProtectionUnavailable as error:
            if allow_missing and error.code == "runtime_responsibility_not_found":
                return
            raise
        try:
            protection.finish(
                effect.responsibility_ref,
                boundary="checkpoint",
                checkpoint_ref=checkpoint_ref,
            )
        except RuntimeProtectionUnavailable as error:
            if error.code != "power_inhibitor_reconciliation_required":
                raise
            # The diagnostic Owner fact and exact no-effect receipt are durable,
            # but absence of a possibly issued native hold is not yet proved.
            # Keep reconciliation ownership and allow read-only runtime startup.

    def _recover_committed_runtime_boundaries(self) -> None:
        """Replay a lost protection ACK from durable Harness Owner state."""

        try:
            runs, operations = self._owner.query_status_records()
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        runs_by_ref = {run.run_ref: run for run in runs}
        for operation in operations:
            if operation.status not in {"executed", "failed"}:
                continue
            # Signed ceilings write their exact permanent-fence receipt in the
            # Owner transaction. RuntimeProtection consumes a lost finish ACK
            # before Harness recovery runs; never rewrite it as a checkpoint.
            if (
                operation.status == "failed"
                and operation.outcome_code in _PROVIDER_CEILING_CODES
            ):
                continue
            run = runs_by_ref.get(operation.run_ref)
            if run is None:
                raise HarnessAdmissionError("harness_runtime_recovery_invalid")
            target_root = isinstance(run.request, dict) and isinstance(
                run.request.get("target_ref"), str
            )
            if target_root:
                try:
                    self._owner.verify_operation_terminal(operation.operation_ref)
                except AgentRuntimeHarnessError as error:
                    if error.code != "provider_terminal_proof_missing":
                        raise HarnessAdmissionError(error.code) from error
                    # Historical failed state cannot manufacture a protection
                    # boundary when its local termination proof is absent.
                    continue
            reconciliation_generation = operation.reconciliation_generation
            effect = _harness_runtime_effect(
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                operation_ref=operation.operation_ref,
                target_root=target_root,
                reconciling=reconciliation_generation > 0,
                reconciliation_generation=reconciliation_generation,
            )
            predecessors = (
                _harness_runtime_effect(
                    run_ref=run.run_ref,
                    attempt_ref=run.attempt_ref,
                    fence_ref=run.fence_ref,
                    operation_ref=operation.operation_ref,
                    target_root=target_root,
                    reconciling=False,
                ),
                *(
                    _harness_runtime_effect(
                        run_ref=run.run_ref,
                        attempt_ref=run.attempt_ref,
                        fence_ref=run.fence_ref,
                        operation_ref=operation.operation_ref,
                        target_root=target_root,
                        reconciling=True,
                        reconciliation_generation=generation,
                    )
                    for generation in range(1, reconciliation_generation)
                ),
            ) if reconciliation_generation else ()
            self._finish_runtime_effect(
                effect,
                outcome_code=(
                    (operation.outcome_code or "executed")
                    if operation.status == "executed"
                    else operation.outcome_code or "harness_operation_failed"
                ),
                native_session_ref=(
                    run.native_session_ref
                    if operation.status == "executed"
                    else None
                ),
                predecessor_effects=predecessors,
                allow_missing=True,
            )

    def bind_target_workspace_resolver(
        self, resolver: TargetWorkspaceResolver
    ) -> None:
        if (
            self._target_workspace_resolver is not None
            and self._target_workspace_resolver is not resolver
        ):
            raise HarnessAdmissionError("target_workspace_resolver_already_bound")
        self._target_workspace_resolver = resolver

    def bind_resident_mcp_scope_verifier(
        self,
        verifier: ResidentMcpScopeVerifier,
    ) -> None:
        if (
            self._resident_scope_verifier is not None
            and self._resident_scope_verifier is not verifier
        ):
            raise HarnessAdmissionError("mcp_scope_verifier_already_bound")
        self._resident_scope_verifier = verifier

    def bind_external_mcp(self, runtime: ExternalMcpRuntime) -> None:
        self._external_mcp = runtime

    def bind_human_guidance_authority(self, authority) -> None:
        self._human_guidance_authority = authority

    def issue_resident_mcp_channel(
        self,
        *,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        capability_binding_hash: str,
        operation_ids: tuple[str, ...],
        root_kind: RootAgentKind,
        phase: str,
        subject_policy: Literal["operation_tree", "review_tree"],
        guidance_binding: FrozenGuidanceBinding | None = None,
    ) -> ResidentMcpChannel:
        """Issue a scoped channel for one already-admitted operation scope.

        This method does not admit or invent a Run, Attempt, Session, or Fence;
        the caller must supply the exact identities already admitted by the
        owning runtime.  The bearer credential is intentionally ephemeral and
        is never placed in a runtime binding or durable provider spool.
        """

        verifier = self._resident_scope_verifier
        if verifier is None:
            raise HarnessAdmissionError("mcp_scope_verifier_unavailable")
        if root_kind not in ROOT_AGENT_KINDS:
            raise HarnessAdmissionError("mcp_channel_scope_invalid")
        expected_operation_ids = ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
        if (
            not isinstance(phase, str)
            or not phase
            or len(phase) > 128
            or subject_policy not in {"operation_tree", "review_tree"}
            or len(operation_ids) != len(set(operation_ids))
            or (
                subject_policy == "review_tree"
                and set(operation_ids).intersection(
                    (*ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS, *GUIDANCE_OPERATION_IDS)
                )
            )
        ):
            raise HarnessAdmissionError("mcp_channel_scope_invalid")
        reconciling_scope = False
        verified_scope: object = None
        try:
            verified_scope = verifier.verify_root_agent_runtime_scope(
                root_kind=root_kind,
                run_ref=run_ref,
                attempt_ref=attempt_ref,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
                runtime_binding_hash=capability_binding_hash,
            )
        except Exception as error:
            reconcile_verifier = getattr(
                verifier,
                "verify_root_agent_human_request_reconcile_scope",
                None,
            )
            if subject_policy != "operation_tree" or not callable(
                reconcile_verifier
            ):
                code = getattr(error, "code", "mcp_channel_scope_invalid")
                raise HarnessAdmissionError(str(code)) from error
            try:
                reconciling_scope = True
                verified_scope = reconcile_verifier(
                    root_kind=root_kind,
                    run_ref=run_ref,
                    attempt_ref=attempt_ref,
                    root_session_ref=root_session_ref,
                    fence_ref=fence_ref,
                    runtime_binding_hash=capability_binding_hash,
                )
            except Exception as reconcile_error:
                code = getattr(
                    reconcile_error,
                    "code",
                    "mcp_channel_scope_invalid",
                )
                raise HarnessAdmissionError(str(code)) from reconcile_error
        if root_kind in {"deepfetch", "acquisition"}:
            has_quest = (
                True
                if not isinstance(verified_scope, dict)
                else (verified_scope.get("quest_ref") is not None)
            )
            expected_operation_ids = root_operation_catalog(
                root_kind,
                common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
                has_quest=has_quest,
            )
        if (
            (subject_policy == "operation_tree" and operation_ids != expected_operation_ids)
            or (subject_policy == "review_tree" and not set(operation_ids) <= set(expected_operation_ids))
        ):
            raise HarnessAdmissionError("mcp_channel_scope_invalid")
        if guidance_binding is not None:
            if self._human_guidance_authority is None:
                raise HarnessAdmissionError("guidance_authority_unavailable")
            try:
                self._human_guidance_authority.verify_frozen_guidance_binding(guidance_binding)
                verifier.verify_guidance_read_scope(GuidanceRuntimeScope(
                    root_kind, run_ref, attempt_ref, root_session_ref, fence_ref,
                    capability_binding_hash), guidance_binding, reconcile=reconciling_scope)
            except Exception as error:
                raise HarnessAdmissionError(str(getattr(error, "code", "guidance_snapshot_unbound"))) from error
        try:
            connection, binding = self._gateway.issue_channel(
                run_ref=run_ref,
                attempt_ref=attempt_ref,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
                capability_binding_hash=capability_binding_hash,
                operation_ids=operation_ids,
                root_kind=root_kind,
                phase=phase,
                **({} if guidance_binding is None else {"guidance_binding": guidance_binding}),
            )
        except SemanticMcpError as error:
            raise HarnessAdmissionError(error.code) from error
        self._resident_channel_scopes[_token_hash(connection.token)] = (
            _ResidentMcpScope(
                run_ref=run_ref,
                attempt_ref=attempt_ref,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
                capability_binding_hash=capability_binding_hash,
                operation_ids=operation_ids,
                root_kind=root_kind,
                phase=phase,
                guidance_binding=guidance_binding,
                subject_policy=subject_policy,
            )
        )
        return ResidentMcpChannel(connection=connection, binding=binding)

    def revoke_resident_mcp_channel(self, channel: ResidentMcpChannel) -> None:
        """Revoke the ephemeral credential after one provider operation."""

        if not isinstance(channel, ResidentMcpChannel):
            raise HarnessAdmissionError("mcp_channel_scope_invalid")
        token_hash = _token_hash(channel.connection.token)
        # Deny first so a concurrent request cannot bypass the resident scope
        # verifier while local diagnostic metadata is being removed.
        self._gateway.revoke_channel(channel.connection.token)
        self._resident_channel_scopes.pop(token_hash, None)

    def start_full_conformance(
        self, request: FullConformanceRequest
    ) -> FullConformanceRunSet:
        """Admit one fixed full-contract Run for each production Adapter."""

        if not is_valid_model_id(request.codex_model_ref):
            raise HarnessAdmissionError("codex_model_not_allowed")
        token = secrets.token_hex(8)
        conformance_ref = f"hfc_{token}"
        probe_requests: list[HarnessProbeRequest] = []
        for family in self._registered_families:
            model_ref, auth_profile_ref = request.provider_configuration(family)
            request_ref = self._full_conformance_request_ref(token, family)
            probe_request = ConformanceHarnessRequest(
                request_ref=request_ref,
                harness_family=family,
                model_ref=model_ref,
                auth_profile_ref=auth_profile_ref,
                required_operation_ids=FULL_CONFORMANCE_OPERATION_IDS,
                required_capabilities=HARNESS_CAPABILITIES,
                provider_operation_timeout_seconds=(
                    self._conformance_provider_operation_timeout_seconds(family)
                ),
            )
            self._validate_request(probe_request, request_ref)
            self._capability_binding_hash(probe_request)
            probe_requests.append(probe_request)
        runs: list[HarnessProbeRun] = []
        for probe_request in probe_requests:
            admission = self.admit_probe(
                probe_request,
                idempotency_key=probe_request.request_ref,
            )
            runs.append(admission.run)
        return FullConformanceRunSet(
            conformance_ref=conformance_ref,
            contract_ref=FULL_CONFORMANCE_V2,
            contract_hash=self._full_conformance_contract_hash,
            runs=tuple(runs),
        )

    def advance_full_conformance(self, *, mcp_base_url: str) -> bool:
        """Advance one durable turn of the newest fixed conformance set."""

        if not _loopback_http_url(mcp_base_url):
            raise HarnessAdmissionError("harness_probe_execution_invalid")
        current_ref, runs, operations = self._current_full_conformance()
        if current_ref is None:
            return False
        for family in self._registered_families:
            run = runs.get(family)
            if run is None or run.status == "failed":
                continue
            operation = operations.get(run.run_ref)
            if run.status == "admitted":
                self._execute_probe_turn(
                    run.request_ref,
                    prompt=_FULL_CONFORMANCE_INITIAL_PROMPT,
                    mcp_base_url=mcp_base_url,
                    resume=False,
                    required_capabilities=(
                        _FULL_CONFORMANCE_INITIAL_CAPABILITIES
                    ),
                )
                return True
            if run.status == "running":
                if operation is None or operation.status != "unknown_outcome":
                    return False
                generation = operation.generation
                if generation not in {1, 2}:
                    raise HarnessAdmissionError(
                        "full_conformance_generation_invalid"
                    )
                self._reconcile_full_conformance_turn(
                    run.request_ref,
                    prompt=(
                        _FULL_CONFORMANCE_INITIAL_PROMPT
                        if generation == 1
                        else _FULL_CONFORMANCE_RESUME_PROMPT
                    ),
                    mcp_base_url=mcp_base_url,
                    required_capabilities=(
                        _FULL_CONFORMANCE_INITIAL_CAPABILITIES
                        if generation == 1
                        else HARNESS_CAPABILITIES
                    ),
                )
                return True
            if run.status != "executed":
                continue
            profile = self._profile_for_run(run.run_ref)
            if self._full_profile_is_ready(run, operation, profile):
                continue
            if operation is None or operation.generation != 1:
                return False
            self._execute_probe_turn(
                run.request_ref,
                prompt=_FULL_CONFORMANCE_RESUME_PROMPT,
                mcp_base_url=mcp_base_url,
                resume=True,
                required_capabilities=HARNESS_CAPABILITIES,
            )
            return True
        return False

    def admit_probe(
        self, request: HarnessProbeRequest, *, idempotency_key: str
    ) -> HarnessAdmission:
        return self._admit_request(
            request,
            idempotency_key=idempotency_key,
            authoritative_run_ref=None,
        )

    def admit_target_run(
        self,
        *,
        target_ref: str,
        target_run_ref: str,
        harness_family: HarnessFamily,
        model_ref: str,
        auth_profile_ref: str,
        target_scope_binding: dict[str, object],
    ) -> HarnessAdmission:
        """Admit an independent TargetRun root under its actual operation binding.

        Agent Runtime already owns ``target_run_ref``.  Harness consumes that
        exact identity and only creates its Session/Attempt/Fence children.
        """

        required_capabilities = _target_root_lifecycle_capabilities(resume=False)
        operation_binding = self.require_operation_binding(
            harness_family=harness_family,
            required_operation_ids=TARGET_ROOT_SEMANTIC_OPERATION_IDS,
            required_capabilities=required_capabilities,
        )
        provider_operation_timeout_seconds = (
            self._target_provider_operation_timeout_seconds(harness_family)
        )
        target_scope_binding_hash = canonical_hash(target_scope_binding)
        request_material = {
            "target_ref": target_ref,
            "target_run_ref": target_run_ref,
            "harness_family": harness_family,
            "model_ref": model_ref,
            "auth_profile_ref": auth_profile_ref,
            "required_operation_ids": list(TARGET_ROOT_SEMANTIC_OPERATION_IDS),
            "required_capabilities": list(required_capabilities),
            "full_conformance_binding_hash": operation_binding.binding_hash,
            "target_scope_binding_hash": target_scope_binding_hash,
            "provider_operation_timeout_seconds": (
                provider_operation_timeout_seconds
            ),
        }
        request_ref = f"trh1:{canonical_hash(request_material)}"
        request = TargetHarnessRequest(
            request_ref=request_ref,
            harness_family=harness_family,
            model_ref=model_ref,
            auth_profile_ref=auth_profile_ref,
            required_operation_ids=TARGET_ROOT_SEMANTIC_OPERATION_IDS,
            required_capabilities=required_capabilities,
            target_ref=target_ref,
            target_run_ref=target_run_ref,
            # Persisted field names are retained for storage compatibility.  The
            # value is an operation-local binding, not a Full Conformance gate.
            full_conformance_binding=operation_binding.as_dict(),
            full_conformance_binding_hash=operation_binding.binding_hash,
            target_scope_binding_hash=target_scope_binding_hash,
            provider_operation_timeout_seconds=(
                provider_operation_timeout_seconds
            ),
        )
        return self._admit_request(
            request,
            idempotency_key=request_ref,
            authoritative_run_ref=target_run_ref,
        )

    def _target_provider_operation_timeout_seconds(
        self, harness_family: HarnessFamily
    ) -> float | None:
        adapter = self._adapters[harness_family]
        binding_reader = getattr(
            adapter, "provider_operation_timeout_seconds", None
        )
        if not callable(binding_reader):
            raise HarnessAdmissionError(
                "target_harness_runtime_binding_unavailable"
            )
        try:
            value = binding_reader(target_root=True)
        except Exception as error:
            raise HarnessAdmissionError(
                "target_harness_runtime_binding_unavailable"
            ) from error
        if value is None:
            return None
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or not 0 < float(value) <= PROVIDER_SUPERVISOR_MAX_TIMEOUT_SECONDS
        ):
            raise HarnessAdmissionError(
                "target_harness_runtime_binding_invalid"
            )
        return float(value)

    def _conformance_provider_operation_timeout_seconds(
        self, harness_family: HarnessFamily
    ) -> float | None:
        adapter = self._adapters[harness_family]
        binding_reader = getattr(
            adapter, "provider_operation_timeout_seconds", None
        )
        if not callable(binding_reader):
            raise HarnessAdmissionError(
                "full_conformance_runtime_binding_unavailable"
            )
        try:
            value = binding_reader(target_root=False)
        except Exception as error:
            raise HarnessAdmissionError(
                "full_conformance_runtime_binding_unavailable"
            ) from error
        if value is None:
            return None
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(float(value))
            or not 0 < float(value) <= PROVIDER_SUPERVISOR_MAX_TIMEOUT_SECONDS
        ):
            raise HarnessAdmissionError(
                "full_conformance_runtime_binding_invalid"
            )
        return float(value)

    def admit_target_run_from_current_binding(
        self,
        *,
        target_ref: str,
        target_run_ref: str,
        harness_family: HarnessFamily,
        target_scope_binding: dict[str, object],
        model_ref: str = CODEX_MODEL_REF,
    ) -> HarnessAdmission:
        """Admit production Target work from the active registered Harness binding."""

        if harness_family not in self._adapters:
            raise HarnessAdmissionError("research_harness_family_not_selected")
        return self.admit_target_run(
            target_ref=target_ref,
            target_run_ref=target_run_ref,
            harness_family=harness_family,
            model_ref=model_ref,
            auth_profile_ref=f"harness-profile:{harness_family}-default",
            target_scope_binding=target_scope_binding,
        )

    def admit_target_run_from_current_conformance(
        self,
        *,
        target_ref: str,
        target_run_ref: str,
        harness_family: HarnessFamily,
        target_scope_binding: dict[str, object],
    ) -> HarnessAdmission:
        """Compatibility alias; Full Conformance is diagnostic-only."""

        return self.admit_target_run_from_current_binding(
            target_ref=target_ref,
            target_run_ref=target_run_ref,
            harness_family=harness_family,
            target_scope_binding=target_scope_binding,
        )

    def _admit_request(
        self,
        request: HarnessProbeRequest,
        *,
        idempotency_key: str,
        authoritative_run_ref: str | None,
    ) -> HarnessAdmission:
        self._validate_request(request, idempotency_key)
        request_hash = canonical_hash(request.as_dict())
        existing = self._admissions.get(idempotency_key)
        if existing is not None:
            if existing[0] != request_hash:
                raise HarnessAdmissionError("harness_admission_conflict")
            return existing[1]
        capability_binding_hash = self._capability_binding_hash(request)
        try:
            admission_arguments: dict[str, object] = {
                "request": request.as_dict(),
                "idempotency_key": idempotency_key,
                "request_hash": request_hash,
                "capability_binding_hash": capability_binding_hash,
            }
            if authoritative_run_ref is not None:
                admission_arguments["authoritative_run_ref"] = (
                    authoritative_run_ref
                )
            reserved = self._owner.reserve_admission(**admission_arguments)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        try:
            connection, mcp_binding = self._gateway.issue_channel(
                run_ref=reserved.run_ref,
                attempt_ref=reserved.attempt_ref,
                root_session_ref=reserved.root_session_ref,
                fence_ref=reserved.fence_ref,
                capability_binding_hash=capability_binding_hash,
                operation_ids=request.required_operation_ids,
                root_kind=(
                    "target" if isinstance(request, TargetHarnessRequest) else None
                ),
                phase=(
                    TARGET_ROOT_LIFECYCLE_PHASE
                    if isinstance(request, TargetHarnessRequest)
                    else (
                        "full_conformance"
                        if isinstance(request, ConformanceHarnessRequest)
                        else "harness_probe"
                    )
                ),
            )
        except SemanticMcpError as error:
            retry = self._owner.fail_admission(reserved.run_ref, error.code)
            raise HarnessAdmissionError(
                error.code,
                next_retry_at=(
                    None if retry is None else retry.next_retry_at
                ),
            ) from error
        provisional_run = _probe_run_from_owner(reserved, mcp_binding)
        scope = _channel_scope(
            provisional_run, request.required_operation_ids
        )
        try:
            activated = self._owner.activate_admission(
                run_ref=reserved.run_ref,
                mcp_binding=mcp_binding.as_dict(),
                grant_ref=connection.grant_ref,
                server_instance_ref=mcp_binding.server_instance_ref,
                token_hash=_token_hash(connection.token),
                scope=scope,
            )
        except AgentRuntimeHarnessError as error:
            self._gateway.revoke_channel(connection.token)
            retry = self._owner.fail_admission(reserved.run_ref, error.code)
            raise HarnessAdmissionError(
                error.code,
                next_retry_at=(
                    None if retry is None else retry.next_retry_at
                ),
            ) from error
        admission = HarnessAdmission(
            run=_probe_run_from_owner(activated, mcp_binding),
            connection=connection,
        )
        self._admissions[idempotency_key] = (request_hash, admission)
        self._admissions_by_request[request.request_ref] = admission
        return admission

    def resume_target_run(self, target_run_ref: str) -> HarnessAdmission:
        """Resume only a Harness Run backed by a canonical Target admission."""

        try:
            record = self._owner.query_target_run_by_ref(target_run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("target_harness_run_not_found")
        admission = self.resume_probe(record.request_ref)
        request = self._request_for_run(target_run_ref)
        if not isinstance(request, TargetHarnessRequest):
            raise HarnessAdmissionError("target_harness_admission_integrity_invalid")
        return admission

    def reserve_target_review_session(
        self,
        target_run_ref: str,
        *,
        review_kind: Literal["code", "result"],
    ) -> AgentRuntimeTargetChildSession:
        """Allocate one domain child Session for the next real review turn."""

        try:
            return self._owner.reserve_target_child_session(
                target_run_ref=target_run_ref,
                review_kind=review_kind,
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def resume_probe(self, request_ref: str) -> HarnessAdmission:
        if not request_ref or len(request_ref) > 96:
            raise HarnessAdmissionError("harness_probe_request_invalid")
        try:
            record = self._owner.query_run(request_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("harness_run_not_found")
        if self._owner.target_run_failed(record.run_ref):
            raise HarnessAdmissionError("target_root_lifecycle_unavailable")
        if record.status == "running" and record.failure_code in (
            _PROVIDER_CEILING_CODES
        ):
            try:
                latest = self._owner.latest_operation(record.run_ref)
            except AgentRuntimeHarnessError as error:
                raise HarnessAdmissionError(error.code) from error
            if (
                latest is not None
                and latest.status == "failed"
                and latest.outcome_code == record.failure_code
            ):
                raise HarnessAdmissionError(
                    "provider_ceiling_recovery_required"
                )
        if record.status not in {
            "admitting",
            "admitted",
            "running",
            "executed",
        }:
            raise HarnessAdmissionError("harness_run_not_resumable")
        request = self._request_from_value(
            record.request, record.idempotency_key, record
        )
        self._verify_target_runtime_binding_is_current(request)
        previous = self._admissions_by_request.get(request_ref)
        try:
            mcp_connection, mcp_binding = self._gateway.issue_channel(
                run_ref=record.run_ref,
                attempt_ref=record.attempt_ref,
                root_session_ref=record.root_session_ref,
                fence_ref=record.fence_ref,
                capability_binding_hash=record.capability_binding_hash,
                operation_ids=request.required_operation_ids,
                root_kind=(
                    "target" if isinstance(request, TargetHarnessRequest) else None
                ),
                phase=(
                    TARGET_ROOT_LIFECYCLE_PHASE
                    if isinstance(request, TargetHarnessRequest)
                    else (
                        "full_conformance"
                        if isinstance(request, ConformanceHarnessRequest)
                        else "harness_probe"
                    )
                ),
            )
        except SemanticMcpError as error:
            raise HarnessAdmissionError(error.code) from error
        run = _probe_run_from_owner(record, mcp_binding)
        try:
            if record.status == "admitting":
                record = self._owner.activate_admission(
                    run_ref=run.run_ref,
                    mcp_binding=mcp_binding.as_dict(),
                    grant_ref=mcp_connection.grant_ref,
                    server_instance_ref=mcp_binding.server_instance_ref,
                    token_hash=_token_hash(mcp_connection.token),
                    scope=_channel_scope(run, request.required_operation_ids),
                )
                run = _probe_run_from_owner(record, mcp_binding)
            else:
                record = self._owner.replace_channel(
                    run_ref=run.run_ref,
                    mcp_binding=mcp_binding.as_dict(),
                    grant_ref=mcp_connection.grant_ref,
                    server_instance_ref=mcp_binding.server_instance_ref,
                    token_hash=_token_hash(mcp_connection.token),
                    scope=_channel_scope(run, request.required_operation_ids),
                )
                run = _probe_run_from_owner(record, mcp_binding)
        except AgentRuntimeHarnessError as error:
            self._gateway.revoke_channel(mcp_connection.token)
            raise HarnessAdmissionError(error.code) from error
        admission = HarnessAdmission(run=run, connection=mcp_connection)
        if previous is not None:
            self._gateway.revoke_channel(previous.connection.token)
        self._admissions[record.idempotency_key] = (
            record.request_hash,
            admission,
        )
        self._admissions_by_request[request_ref] = admission
        return admission

    def _verify_target_runtime_binding_is_current(
        self, request: HarnessProbeRequest
    ) -> None:
        """Reject a persisted Target binding after a catalog refresh.

        Target has no implicit request-rebind path.  A request carrying one of
        the production binding contracts must still describe the current
        operation authority before ``resume_probe`` can rotate its channel.
        The explicit test-only contracts remain usable for isolated Harness
        fixtures that do not model a live catalog authority.
        """

        if not isinstance(request, TargetHarnessRequest):
            return
        contract_ref = request.full_conformance_binding.get("contract_ref")
        if isinstance(contract_ref, str) and contract_ref.startswith("test/"):
            # Isolated Harness fixtures intentionally use a synthetic binding
            # without a live Semantic MCP authority.
            return
        if contract_ref not in {
            FULL_CONFORMANCE_V1,
            FULL_CONFORMANCE_V2,
            OPERATION_BINDING_V1,
        }:
            raise HarnessAdmissionError("target_harness_runtime_binding_invalid")
        if contract_ref in {FULL_CONFORMANCE_V1, FULL_CONFORMANCE_V2}:
            try:
                current = self.require_full_conformance_binding()
            except HarnessAdmissionError as error:
                raise HarnessAdmissionError(
                    "target_harness_runtime_binding_unavailable"
                ) from error
        else:
            current = self.require_operation_binding(
                harness_family=request.harness_family,
                required_operation_ids=request.required_operation_ids,
                required_capabilities=request.required_capabilities,
            )
        if request.full_conformance_binding_hash == current.binding_hash:
            return
        # A catalog refresh may add role contracts while leaving every
        # operation binding used by an admitted Target unchanged. Preserve the
        # old request's exact grant in that case. The persisted binding hash is
        # allowed to differ only in its catalog hash, which records the larger
        # current registry rather than the Target's executable grant.
        stored = request.full_conformance_binding
        stored_catalog_hash = stored.get("semantic_mcp_catalog_hash")
        stored_contract_hash = stored.get("contract_hash")
        stored_families = tuple(stored.get("required_families", ()))
        stored_capabilities = tuple(stored.get("required_capabilities", ()))
        legacy_contract_hash = canonical_hash(
            {
                "contract_ref": current.contract_ref,
                "harness_family": current.required_families[0]
                if current.required_families
                else None,
                "required_capabilities": list(stored_capabilities),
                "required_operation_bindings": list(
                    self._gateway.required_bindings(request.required_operation_ids)
                ),
                "semantic_mcp_catalog_hash": stored_catalog_hash,
            }
        ) if isinstance(stored_catalog_hash, str) else None
        if (
            request.required_operation_ids != TARGET_ROOT_SEMANTIC_OPERATION_IDS
            and request.required_operation_ids == LEGACY_TARGET_ROOT_SEMANTIC_OPERATION_IDS
            and set(request.required_operation_ids) <= set(TARGET_ROOT_SEMANTIC_OPERATION_IDS)
            and stored.get("semantic_mcp_operation_bindings_hash")
            == current.semantic_mcp_operation_bindings_hash
            and stored.get("contract_ref") == current.contract_ref
            and stored_contract_hash == legacy_contract_hash
            and stored_families == current.required_families
            and stored_capabilities == current.required_capabilities
            and tuple(stored.get("profile_receipts", ())) == current.profile_receipts
        ):
            return
        raise HarnessAdmissionError("target_harness_runtime_binding_drift")

    def execute_probe(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        return self._execute_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            resume=False,
        )

    def execute_target_turn(
        self,
        request_ref: str,
        *,
        phase: TargetTurnPhase,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        self._require_target_request(request_ref)
        return self._execute_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            resume=False,
            required_capabilities=_target_turn_capabilities(phase, resume=False),
        )

    def run_or_resume_target_root(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        """Advance the one long-lived Target root Session.

        The caller supplies work, not lifecycle mechanics.  Harness chooses an
        initial turn, a native Session resume, or reconciliation of the exact
        uncertain provider operation from durable Agent Runtime state.
        """

        self._require_target_request(request_ref)
        try:
            record = self._owner.query_run(request_ref)
            operation = (
                None
                if record is None or record.status != "running"
                else self._owner.latest_operation(record.run_ref)
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("target_harness_run_not_found")

        human_request_continuation = False
        if record.status == "running":
            continuation_generation = (
                self._target_root_human_request_continuation_generation(
                    record.run_ref
                )
            )
            if (
                operation is not None
                and operation.status == "executed"
                and operation.outcome_code
                == TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE
                and continuation_generation == operation.generation + 1
            ):
                human_request_continuation = True
                resume = True
            elif operation is None or operation.status != "unknown_outcome":
                raise HarnessAdmissionError("target_root_lifecycle_unavailable")
            else:
                human_request_continuation = (
                    continuation_generation == operation.generation
                )
                return self._reconcile_probe_turn(
                    request_ref,
                    prompt=(
                        _target_root_human_request_continuation_prompt(prompt)
                        if human_request_continuation
                        else prompt
                    ),
                    mcp_base_url=mcp_base_url,
                    required_capabilities=_target_root_lifecycle_capabilities(
                        resume=record.native_session_ref is not None
                    ),
                    human_request_continuation=human_request_continuation,
                )
        elif record.status in {"admitting", "admitted"}:
            resume = False
        elif record.status == "executed":
            resume = True
        else:
            raise HarnessAdmissionError("target_root_lifecycle_unavailable")

        required_capabilities = _target_root_lifecycle_capabilities(
            resume=resume
        )
        try:
            return self._execute_probe_turn(
                request_ref,
                prompt=(
                    _target_root_human_request_continuation_prompt(prompt)
                    if human_request_continuation
                    else prompt
                ),
                mcp_base_url=mcp_base_url,
                resume=resume,
                required_capabilities=required_capabilities,
                human_request_continuation=human_request_continuation,
            )
        except HarnessAdmissionError as error:
            if error.code != "provider_outcome_unknown":
                raise
        return self._reconcile_probe_turn(
            request_ref,
            prompt=(
                _target_root_human_request_continuation_prompt(prompt)
                if human_request_continuation
                else prompt
            ),
            mcp_base_url=mcp_base_url,
            required_capabilities=required_capabilities,
            human_request_continuation=human_request_continuation,
        )

    def recover_failed_target_root(self, request_ref: str) -> HarnessAdmission:
        """Reopen one deterministic Target root failure and refresh its channel.

        Agent Runtime owns every safety and idempotency decision.  Harness only
        restores the ephemeral resident channel for the exact same
        Run/Session/Attempt/Fence so the next daemon tick can start a fresh or
        native-resume turn as selected by the persisted native Session fact.
        """

        self._require_target_request(request_ref)
        auth_refreshed_at: float | None = None
        codex_adapter = self._adapters.get("codex")
        codex_home = getattr(codex_adapter, "_codex_home", None)
        if codex_home is not None:
            try:
                auth_refreshed_at = (Path(codex_home) / "account-state.json").stat().st_mtime
            except OSError:
                auth_refreshed_at = None
        try:
            if auth_refreshed_at is not None:
                recovery = self._owner.reopen_failed_target_root(
                    request_ref, auth_refreshed_at=auth_refreshed_at,
                )
            else:
                recovery = self._owner.reopen_failed_target_root(request_ref)
        except AgentRuntimeHarnessRetryLater as error:
            raise HarnessAdmissionError(
                error.code,
                next_retry_at=error.retry.next_retry_at,
            ) from error
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        cached = self._admissions_by_request.get(request_ref)
        if (
            not recovery.reopened
            and self._recovered_target_requests.get(request_ref)
            == recovery.operation_generation
            and cached is not None
            and _same_harness_identity(cached.run, recovery.run)
            and cached.run.status == recovery.run.status
        ):
            return cached
        try:
            admission = self.resume_probe(request_ref)
        except HarnessAdmissionError as error:
            # The Owner has already revoked the durable grant and reopened the
            # run.  Never let a stale in-memory admission bypass the next
            # channel retry merely because the run is no longer ``failed``.
            self._drop_cached_target_admission(request_ref)
            raise HarnessAdmissionError(
                error.code,
                next_retry_at=(
                    error.next_retry_at
                    if error.next_retry_at is not None
                    else getattr(recovery, "next_retry_at", None)
                ),
            ) from error
        self._recovered_target_requests[request_ref] = (
            recovery.operation_generation
        )
        return admission

    def recover_fenced_provider_attempt(
        self, request_ref: str
    ) -> HarnessAdmission:
        """Explicitly rotate a non-Target Attempt after a signed ceiling."""

        try:
            recovered = self._owner.reserve_provider_ceiling_successor(
                request_ref
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        self._drop_cached_target_admission(request_ref)
        admission = self.resume_probe(request_ref)
        if (
            admission.run.run_ref != recovered.run_ref
            or admission.run.attempt_ref != recovered.attempt_ref
            or admission.run.fence_ref != recovered.fence_ref
        ):
            raise HarnessAdmissionError(
                "provider_ceiling_recovery_conflict"
            )
        return admission

    def recover_fenced_target_root(
        self,
        request_ref: str,
        *,
        old_handle: TargetWorkHandle,
    ) -> HarnessAdmission:
        """Explicitly reserve a new Target Attempt after a signed ceiling."""

        self._require_target_request(request_ref)
        try:
            run = self._owner.query_run(request_ref)
            operation = (
                None
                if run is None
                else self._owner.latest_operation(run.run_ref)
            )
            if (
                run is None
                or run.status != "running"
                or run.failure_code not in _PROVIDER_CEILING_CODES
                or operation is None
                or operation.status != "failed"
                or operation.outcome_code != run.failure_code
            ):
                raise AgentRuntimeHarnessError(
                    "provider_ceiling_recovery_required"
                )
            recovery_ref = target_provider_ceiling_recovery_ref(
                request_ref=request_ref,
                run_ref=run.run_ref,
                attempt_ref=run.attempt_ref,
                fence_ref=run.fence_ref,
                operation_ref=operation.operation_ref,
                failure_code=run.failure_code,
            )
            recovered = self._owner.reserve_target_successor(
                old_handle=old_handle,
                recovery_ref=recovery_ref,
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        self._drop_cached_target_admission(request_ref)
        admission = self.resume_probe(request_ref)
        if (
            admission.run.run_ref != recovered.run_ref
            or admission.run.attempt_ref != recovered.attempt_ref
            or admission.run.fence_ref != recovered.fence_ref
        ):
            raise HarnessAdmissionError(
                "provider_ceiling_recovery_conflict"
            )
        return admission

    def _drop_cached_target_admission(self, request_ref: str) -> None:
        previous = self._admissions_by_request.pop(request_ref, None)
        for idempotency_key, (_request_hash, admission) in tuple(
            self._admissions.items()
        ):
            if admission.run.request_ref == request_ref:
                self._admissions.pop(idempotency_key, None)
        self._recovered_target_requests.pop(request_ref, None)
        if previous is not None:
            self._gateway.revoke_channel(previous.connection.token)

    def cancel_target_root(self, request_ref: str) -> bool:
        """Stop only the current durable provider flight for one Target root."""

        self._require_target_request(request_ref)
        try:
            record = self._owner.query_run(request_ref)
            operation = (
                None if record is None else self._owner.latest_operation(record.run_ref)
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("target_harness_run_not_found")
        if operation is None:
            return True
        if operation.status in {"failed", "executed"}:
            try:
                self._owner.verify_operation_terminal(operation.operation_ref)
            except AgentRuntimeHarnessError as error:
                if error.code == "provider_terminal_proof_missing":
                    self._owner.record_operation_failure(operation.operation_ref, error.code,
                        durable_outcome="unknown", expected_running_run_ref=record.run_ref)
                raise HarnessAdmissionError(error.code) from error
            return True
        if record.status not in {"running", "suspended"} or operation.status not in {
            "running",
            "unknown_outcome",
        }:
            raise HarnessAdmissionError("target_root_cancel_state_invalid")
        canceller = self._operation_canceller
        if canceller is None:
            raise HarnessAdmissionError("target_root_cancel_unavailable")
        try:
            cancelled = canceller.cancel_operation(operation.invocation_hash)
        except Exception as error:
            code = ("provider_terminal_proof_missing" if isinstance(error, HarnessCancellationError)
                    else str(getattr(error, "code", "target_root_cancel_unavailable")))
            if code == "provider_terminal_proof_missing":
                diagnostic = []
                cause = error
                while cause is not None and len(diagnostic) < 4:
                    reason = str(cause) if isinstance(cause, ProviderSupervisorError) else getattr(cause, "code", None)
                    diagnostic.append(reason if isinstance(reason, str)
                        and re.fullmatch(r"[A-Za-z0-9_]{1,96}", reason) else type(cause).__name__)
                    cause = cause.__cause__
                try:
                    self._owner.record_operation_failure(operation.operation_ref, code,
                        durable_outcome="unknown", expected_running_run_ref=record.run_ref,
                        terminal_proof_diagnostic=tuple(diagnostic))
                except AgentRuntimeHarnessError as cause:
                    raise HarnessAdmissionError(cause.code) from cause
            raise HarnessAdmissionError(code) from error
        if type(cancelled) is not bool:
            raise HarnessAdmissionError("target_root_cancel_invalid")
        return cancelled

    def query_target_root_completion_evidence(
        self, target_ref: str
    ) -> TargetRootCompletionEvidence | None:
        """Return Owner-verified final root evidence without exposing profiles."""

        try:
            return self._owner.query_target_root_completion_evidence(target_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def verify_target_root_completion_evidence(
        self,
        *,
        handle: TargetWorkHandle,
        evidence: TargetRootCompletionEvidence,
    ) -> str:
        """Issuer-reverify one final binding against the durable event ledger."""

        try:
            return self._owner.verify_target_root_completion_evidence(
                handle=handle,
                evidence=evidence,
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def query_target_root_observations(
        self,
        target_ref: str,
        *,
        after_cursor: str | None = None,
        limit: int = 128,
    ) -> TargetRootObservationPage:
        """Return the Owner-redacted Target root stream for observers."""

        try:
            return self._owner.query_target_root_observations(
                target_ref,
                after_cursor=after_cursor,
                limit=limit,
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def query_target_raw_output(
        self,
        target_ref: str,
        *,
        after: int = 0,
        limit: int = 64 * 1024,
    ) -> dict[str, object]:
        """Read exact Provider stdout JSONL from the private spool.

        This is a display-only view.  It never participates in Target
        acceptance and a missing/corrupt spool must not change the Run.
        """

        store = self._target_raw_output_store
        if store is None:
            raise HarnessAdmissionError("target_raw_output_unavailable")
        try:
            observation = self._owner.query_target_root_observations(
                target_ref,
                limit=1,
            )
            run = self._owner.query_target_run_by_ref(
                observation.target_run_ref
            )
            operation = (
                None if run is None else self._owner.latest_operation(run.run_ref)
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        operation_is_current = bool(
            run is not None
            and operation is not None
            and (
                (
                    run.status == "running"
                    and operation.status == "running"
                    and run.failure_code is None
                )
                or (
                    run.status == "running"
                    and operation.status == "failed"
                    and run.failure_code in _PROVIDER_CEILING_CODES
                    and operation.outcome_code == run.failure_code
                )
                or (
                    run.status == "executed"
                    and operation.status == "executed"
                    and run.failure_code is None
                )
                or (
                    run.status == "suspended"
                    and run.failure_code == TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE
                    and operation.status == "executed"
                    and operation.outcome_code
                    == TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE
                )
                or (
                    run.status == "failed"
                    and operation.status == "failed"
                    and operation.outcome_code == run.failure_code
                )
            )
        )
        if run is None or operation is None or not operation_is_current or (
            observation.target_ref,
            observation.target_run_ref,
            observation.attempt_ref,
            observation.attempt_generation,
            observation.root_session_ref,
            observation.fence_ref,
        ) != (
            target_ref,
            run.run_ref,
            run.attempt_ref,
            run.attempt_generation,
            run.root_session_ref,
            run.fence_ref,
        ):
            raise HarnessAdmissionError("target_raw_output_identity_invalid")
        terminal = operation.status in {"executed", "failed"}
        try:
            page = store.query(
                operation.operation_ref,
                after=after,
                limit=limit,
                expected_native_session_ref=run.native_session_ref,
                terminal=terminal,
            )
        except TargetRawOutputUnavailable as error:
            if error.code != "target_raw_output_binding_unavailable":
                raise HarnessAdmissionError(error.code) from error
            self._recover_target_raw_output_binding(
                run_ref=run.run_ref,
                operation_ref=operation.operation_ref,
                owner_invocation_hash=operation.invocation_hash,
            )
            try:
                page = store.query(
                    operation.operation_ref,
                    after=after,
                    limit=limit,
                    expected_native_session_ref=run.native_session_ref,
                    terminal=terminal,
                )
            except TargetRawOutputUnavailable as retry_error:
                raise HarnessAdmissionError(retry_error.code) from retry_error
        return {
            **page.as_dict(),
            "target_ref": target_ref,
            "target_run_ref": run.run_ref,
            "attempt_ref": run.attempt_ref,
            "attempt_generation": run.attempt_generation,
            "root_session_ref": run.root_session_ref,
            "native_session_ref": (
                run.native_session_ref or page.root_native_session_ref
            ),
            "fence_ref": run.fence_ref,
            "operation_generation": operation.generation,
            "operation_status": operation.status,
            "operation_outcome_code": operation.outcome_code,
        }

    def _recover_target_raw_output_binding(
        self,
        *,
        run_ref: str,
        operation_ref: str,
        owner_invocation_hash: str | None = None,
    ) -> None:
        store = self._target_raw_output_store
        if store is None:
            raise HarnessAdmissionError("target_raw_output_unavailable")
        try:
            profile = self._owner.query_profile(run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        receipts = (
            profile.get("provider_transport_receipts")
            if isinstance(profile, dict)
            else None
        )
        matching = (
            [
                receipt
                for receipt in receipts
                if isinstance(receipt, dict)
                and receipt.get("provider_operation_ref") == operation_ref
            ]
            if isinstance(receipts, list)
            else []
        )
        if not matching:
            generation = operation_ref.removeprefix(run_ref + ":harness_turn:")
            if (not generation.isdigit() or int(generation) < 1
                    or operation_ref != provider_operation_ref(run_ref, "harness_turn", int(generation))):
                raise HarnessAdmissionError("target_raw_output_binding_unavailable")
            run = self._owner.query_target_run_by_ref(run_ref)
            adapter = None if run is None else self._adapters.get(run.harness_family)
            recover = getattr(adapter, "recover_transport_receipt", None)
            if callable(recover):
                try:
                    recovered = recover(operation_ref, owner_invocation_hash=owner_invocation_hash)
                except (OSError, HarnessAdapterUnavailable) as error:
                    raise HarnessAdmissionError("target_raw_output_binding_unavailable") from error
                if recovered is not None:
                    matching = [recovered]
        if len(matching) != 1:
            raise HarnessAdmissionError(
                "target_raw_output_binding_unavailable"
            )
        try:
            store.bind_verified_transport_receipt(
                operation_ref,
                matching[0],
            )
        except TargetRawOutputUnavailable as error:
            raise HarnessAdmissionError(error.code) from error

    def resume_probe_turn(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        return self._execute_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            resume=True,
        )

    def resume_target_turn(
        self,
        request_ref: str,
        *,
        phase: TargetTurnPhase,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        self._require_target_request(request_ref)
        return self._execute_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            resume=True,
            required_capabilities=_target_turn_capabilities(phase, resume=True),
        )

    def reconcile_failed_target_operation(self, request_ref: str) -> AgentRuntimeHarnessOperation:
        """Read back a late receipt; never issue a channel or invoke a provider."""
        self._require_target_request(request_ref)
        try:
            record = self._owner.query_run(request_ref)
            if record is None or not self._owner.target_run_reconcilable(record.run_ref):
                raise HarnessAdmissionError("target_root_failed_reconciliation_required")
            operation = self._owner.latest_operation(record.run_ref)
            if operation is None:
                raise HarnessAdmissionError("provider_reconciliation_not_required")
            adapter = self._adapters[record.harness_family]
            recover = getattr(adapter, "recover_transport_receipt", None)
            receipt = recover(operation.operation_ref, owner_invocation_hash=operation.invocation_hash) if callable(recover) else None
            settled = self._owner.reconcile_failed_target_operation(operation.operation_ref, receipt)
            if settled.status == "unknown_outcome":
                return settled
        except (AgentRuntimeHarnessError, HarnessAdapterUnavailable) as error:
            raise HarnessAdmissionError(
                error.code,
                upstream_classification=getattr(error, "upstream_classification", None),
            ) from error
        except OSError as error:
            raise HarnessAdmissionError("provider_terminal_proof_missing") from error
        generation = settled.reconciliation_generation
        effect = _harness_runtime_effect(run_ref=record.run_ref, attempt_ref=record.attempt_ref,
            fence_ref=record.fence_ref, operation_ref=settled.operation_ref, target_root=True,
            reconciling=generation > 0, reconciliation_generation=generation)
        predecessors = tuple(_harness_runtime_effect(run_ref=record.run_ref, attempt_ref=record.attempt_ref,
            fence_ref=record.fence_ref, operation_ref=settled.operation_ref, target_root=True,
            reconciling=index > 0, reconciliation_generation=index) for index in range(generation))
        try:
            self._finish_runtime_effect(effect, outcome_code="provider_terminal_reconciled",
                                        predecessor_effects=predecessors, allow_missing=True)
        except RuntimeProtectionUnavailable as error:
            raise HarnessAdmissionError(error.code) from error
        return settled

    def reconcile_target_turn(
        self,
        request_ref: str,
        *,
        phase: TargetTurnPhase,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        self._require_target_request(request_ref)
        return self._reconcile_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            required_capabilities=_target_turn_capabilities(
                phase,
                resume=self._operation_requires_resume(request_ref),
            ),
        )

    def _require_target_request(self, request_ref: str) -> TargetHarnessRequest:
        try:
            record = self._owner.query_run(request_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("target_harness_run_not_found")
        request = self._request_from_value(
            record.request,
            record.idempotency_key,
            record,
        )
        if not isinstance(request, TargetHarnessRequest):
            raise HarnessAdmissionError("target_harness_request_required")
        return request

    def _target_workspace_for(
        self,
        admission: HarnessAdmission,
        request: HarnessProbeRequest,
    ) -> tuple[str | None, Path | None]:
        if not isinstance(request, TargetHarnessRequest):
            return None, None
        resolver = self._target_workspace_resolver
        if resolver is None:
            raise HarnessAdmissionError("target_run_workspace_unavailable")
        try:
            workspace_ref, path = resolver.resolve_target_workspace(
                target_ref=request.target_ref,
                target_run_ref=admission.run.run_ref,
                root_session_ref=admission.run.root_session_ref,
                attempt_ref=admission.run.attempt_ref,
                fence_ref=admission.run.fence_ref,
            )
        except Exception as error:
            raise HarnessAdmissionError("target_run_workspace_unavailable") from error
        if (
            not isinstance(workspace_ref, str)
            or not workspace_ref
            or not isinstance(path, Path)
            or not path.is_absolute()
            or not path.is_dir()
            or path.is_symlink()
        ):
            raise HarnessAdmissionError("target_run_workspace_unavailable")
        return workspace_ref, path

    def _target_work_prompt(
        self, prompt, admission, request, workspace_ref, directory, *, resume=False
    ) -> tuple[str, dict[str, object] | None]:
        time_conditions = render_runtime_conditions(
            directory, run_ref=admission.run.run_ref, target_ref=request.target_ref
        )
        if resume:
            prior = self._owner.prior_target_inputs(admission.run.run_ref)
            time_conditions = resume_runtime_conditions(
                time_conditions,
                tuple(
                    cleaned
                    for text in reversed(prior)
                    if (cleaned := strip_scope_lines(runtime_conditions_from_prompt(text)))
                ),
                ordered=True,
            )
        scope_text = ""
        delivered_scope: dict[str, object] | None = None
        if self._root_workspaces is not None:
            try:
                current_scope = self._root_workspaces.target_delivery_scope(
                    request.target_ref, workspace_ref, directory
                )
            except Exception as error:
                raise HarnessAdmissionError(
                    str(getattr(error, "code", "target_run_workspace_unavailable"))
                ) from error
            delivered_scope = build_delivered_scope_snapshot(current_scope)
            if not resume:
                scope_text = render_initial_scope_prompt(current_scope, is_cycle=True)
            else:
                latest_reader = getattr(self._owner, "latest_target_delivered_scope", None)
                baseline_scope, is_dirty = (
                    latest_reader(admission.run.run_ref)
                    if callable(latest_reader)
                    else (None, True)
                )
                scope_text = render_continuation_scope_prompt(
                    current_scope, baseline_scope=baseline_scope, dirty=is_dirty
                )
        combined = "\n".join(part for part in (time_conditions, scope_text) if part)
        return compose_runtime_prompt(prompt, combined), delivered_scope

    def _operation_requires_resume(self, request_ref: str) -> bool:
        try:
            record = self._owner.query_run(request_ref)
            operation = (
                None if record is None else self._owner.latest_operation(record.run_ref)
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if operation is None or operation.status != "unknown_outcome":
            raise HarnessAdmissionError("provider_reconciliation_not_required")
        if record is None:
            raise HarnessAdmissionError("harness_run_not_found")
        return record.native_session_ref is not None

    def _execute_probe_turn(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
        resume: bool,
        required_capabilities: tuple[str, ...] | None = None,
        human_request_continuation: bool = False,
    ) -> HarnessProbeRun:
        if (
            not prompt
            or len(prompt.encode("utf-8"))
            > HARNESS_PROVIDER_STREAM_MAX_BYTES
            or not _loopback_http_url(mcp_base_url)
        ):
            raise HarnessAdmissionError("harness_probe_execution_invalid")
        admission = self._admissions_by_request.get(request_ref)
        if admission is None or human_request_continuation:
            admission = self.resume_probe(request_ref)
        if resume:
            expected_status = (
                "running" if human_request_continuation else "executed"
            )
            if (
                admission.run.status != expected_status
                or admission.run.native_session_ref is None
            ):
                raise HarnessAdmissionError("native_session_resume_unavailable")
        elif (
            admission.run.status != "admitted"
            or admission.run.native_session_ref is not None
        ):
            raise HarnessAdmissionError("harness_initial_turn_unavailable")
        request = self._request_for_run(admission.run.run_ref)
        generation = self._next_operation_generation(admission.run.run_ref)
        if generation == 1 and resume:
            raise HarnessAdmissionError("harness_turn_generation_invalid")
        recovered_generation = self._recovered_target_requests.get(request_ref)
        consume_recovery_channel = (
            isinstance(request, TargetHarnessRequest)
            and generation > 1
            and recovered_generation == generation - 1
        )
        operation_ref = provider_operation_ref(
            admission.run.run_ref, "harness_turn", generation
        )
        guidance_binding = None
        if isinstance(request, TargetHarnessRequest) and self._human_guidance_authority is not None:
            try:
                cut = self._human_guidance_authority.freeze_operation_guidance(TargetGuidanceOperation(
                    GuidanceRuntimeScope("target", admission.run.run_ref, admission.run.attempt_ref,
                        admission.run.root_session_ref, admission.run.fence_ref,
                        admission.run.capability_binding_hash), operation_ref, generation, resume))
            except Exception as error:
                raise HarnessAdmissionError(str(getattr(error, "code", "guidance_preparation_failed"))) from error
            guidance_binding = cut.binding
            prior = self._owner.prior_target_inputs(admission.run.run_ref) if resume else ()
            if resume:
                history_reader = getattr(self._adapters[request.harness_family], "native_human_input_history", None)
                if callable(history_reader):
                    try:
                        prior += history_reader(admission.run.native_session_ref)
                    except Exception as error:
                        if getattr(error, "code", None) == "human_input_delivery_pending":
                            raise HarnessAdmissionError("provider_outcome_unknown") from error
                        raise
            scope = GuidanceRuntimeScope("target", admission.run.run_ref, admission.run.attempt_ref,
                admission.run.root_session_ref, admission.run.fence_ref, admission.run.capability_binding_hash)
            prompt += human_response_prompt(self._human_guidance_authority, scope, prior)
            prompt += guidance_prompt(
                cut,
                include_direction=not resume,
                previous_prompts=prior,
            )
        workspace_ref, working_directory = self._target_workspace_for(
            admission, request
        )
        recovery_model_binding = None
        target_adapter = self._adapters[request.harness_family]
        delivered_scope: dict[str, object] | None = None
        if isinstance(request, TargetHarnessRequest) and working_directory is not None:
            # Only a new operation gets current conditions. Reconciliation below
            # verifies and replays the original sealed prompt, including its conditions.
            previous = self._owner.latest_operation(admission.run.run_ref) if generation > 1 else None
            if previous is not None and previous.status == "failed":
                model_ref = previous.model_ref or request.model_ref
                resolver = getattr(self._owner, "resolve_target_retry_model", None)
                if resolver is not None:
                    try:
                        recovery_model_binding = resolver(admission.run.run_ref, generation)
                    except AgentRuntimeHarnessError as error:
                        raise HarnessAdmissionError(error.code) from error
                    if recovery_model_binding is not None:
                        model_ref = recovery_model_binding["scope"]["new_model_ref"]
                target_adapter = self._target_retry_adapter(
                    target_adapter, previous, recovery_model_binding, terminal_only=False
                )
            else:
                model_ref = selected_stage_model(working_directory, "target", run_ref=admission.run.run_ref,
                                                 target_ref=request.target_ref, default=request.model_ref)
            request = replace(request, model_ref=model_ref)
            prompt, delivered_scope = self._target_work_prompt(prompt, admission, request, workspace_ref, working_directory, resume=resume)
        if isinstance(request, TargetHarnessRequest) and working_directory is not None and not resume:
            # These hints belong to a new operation's durable prompt snapshot.
            from meta_research.target_execution_contract import target_execution_reading_prompt
            prompt = target_execution_reading_prompt(prompt, working_directory)
        external_snapshot = None
        if isinstance(request, TargetHarnessRequest) and self._external_mcp is not None:
            try:
                external_snapshot = self._external_mcp.operation_snapshot(operation_identity=operation_ref,
                    root_kind="target", task_prompt=prompt)
                prompt = compose_external_mcp_prompt(
                    prompt,
                    external_snapshot,
                    resume=resume,
                    previous_prompts=(
                        tuple(reversed(self._owner.prior_target_inputs(admission.run.run_ref)))
                        if resume
                        else ()
                    ),
                    ordered=True,
                )
            except (ExternalMcpError, ExternalMcpClientError) as error:
                raise HarnessAdmissionError(error.code) from error
        invocation_material = _turn_invocation_material(
            admission,
            request,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            operation_ref=operation_ref,
            generation=generation,
            resume=resume,
            workspace_ref=workspace_ref,
            guidance_binding=guidance_binding,
            external_mcp_binding=None if external_snapshot is None else external_snapshot.binding(),
            recovery_model_binding=recovery_model_binding,
        )
        invocation_hash = canonical_hash(invocation_material)
        self._start_operation(
            admission.run,
            operation_ref,
            generation=generation,
            invocation_hash=invocation_hash,
            resume=resume,
            model_ref=request.model_ref,
            frozen_prompt=prompt,
            recovery_model_binding=recovery_model_binding,
            invocation_material=invocation_material if recovery_model_binding else None,
            delivered_scope=delivered_scope,
        )
        if consume_recovery_channel:
            self._recovered_target_requests.pop(request_ref, None)
        return self._invoke_provider_turn(
            admission,
            request,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            operation_ref=operation_ref,
            owner_invocation_hash=invocation_hash,
            adapter=target_adapter,
            resume=resume,
            required_capabilities=required_capabilities,
            workspace_ref=workspace_ref,
            working_directory=working_directory,
            human_request_continuation=human_request_continuation,
            guidance_binding=guidance_binding,
            external_mcp_snapshot=external_snapshot,
            delivered_scope=delivered_scope,
        )

    def reconcile_probe_turn(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
    ) -> HarnessProbeRun:
        return self._reconcile_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            required_capabilities=None,
        )

    def _reconcile_full_conformance_turn(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
        required_capabilities: tuple[str, ...],
    ) -> HarnessProbeRun:
        return self._reconcile_probe_turn(
            request_ref,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            required_capabilities=required_capabilities,
        )

    def _reconcile_probe_turn(
        self,
        request_ref: str,
        *,
        prompt: str,
        mcp_base_url: str,
        required_capabilities: tuple[str, ...] | None,
        human_request_continuation: bool = False,
    ) -> HarnessProbeRun:
        if (
            not prompt
            or len(prompt.encode("utf-8"))
            > HARNESS_PROVIDER_STREAM_MAX_BYTES
            or not _loopback_http_url(mcp_base_url)
        ):
            raise HarnessAdmissionError("harness_probe_execution_invalid")
        admission = self._admissions_by_request.get(request_ref)
        if admission is None:
            admission = self.resume_probe(request_ref)
        request = self._request_for_run(admission.run.run_ref)
        try:
            operation = self._owner.latest_operation(admission.run.run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if operation is None or operation.status != "unknown_outcome":
            raise HarnessAdmissionError("provider_reconciliation_not_required")
        if operation.model_ref is not None:
            request = replace(request, model_ref=operation.model_ref)
        binding_reader = getattr(self._owner, "sealed_target_retry_model", None)
        try:
            recovery_model_binding = (
                binding_reader(operation.operation_ref)
                if isinstance(request, TargetHarnessRequest) and binding_reader is not None else None
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        adapter = self._adapters[request.harness_family]
        if isinstance(request, TargetHarnessRequest):
            adapter = self._target_retry_adapter(adapter, operation, recovery_model_binding, terminal_only=True)
        generation = operation.generation
        resume = admission.run.native_session_ref is not None
        if resume and admission.run.native_session_ref is None:
            raise HarnessAdmissionError("native_session_resume_unavailable")
        operation_ref = operation.operation_ref
        guidance_binding = None
        if isinstance(request, TargetHarnessRequest) and self._human_guidance_authority is not None:
            try:
                cut = self._human_guidance_authority.recover_operation_guidance(
                    GuidanceOperationIdentity("target", admission.run.run_ref, operation_ref))
            except Exception as error:
                raise HarnessAdmissionError(str(getattr(error, "code", "guidance_snapshot_missing"))) from error
            guidance_binding = cut.binding
            prompt += guidance_prompt(cut, include_direction=not resume)
        workspace_ref, working_directory = self._target_workspace_for(
            admission, request
        )
        external_snapshot = None
        if isinstance(request, TargetHarnessRequest) and self._external_mcp is not None:
            try:
                external_snapshot = self._external_mcp.operation_snapshot(operation_identity=operation_ref,
                    root_kind="target", task_prompt=prompt, recovery=True)
                prompt = compose_external_mcp_prompt(external_snapshot.task_prompt, external_snapshot)
            except (ExternalMcpError, ExternalMcpClientError) as error:
                raise HarnessAdmissionError(error.code) from error
        invocation_hash = canonical_hash(
            _turn_invocation_material(
                admission,
                request,
                prompt=prompt,
                mcp_base_url=mcp_base_url,
                operation_ref=operation_ref,
                generation=generation,
                resume=resume,
                workspace_ref=workspace_ref,
                guidance_binding=guidance_binding,
                external_mcp_binding=None if external_snapshot is None else external_snapshot.binding(),
                recovery_model_binding=recovery_model_binding,
            )
        )
        terminal_replay_only = isinstance(request, TargetHarnessRequest)
        if invocation_hash != operation.invocation_hash:
            recover = getattr(
                adapter, "recover_terminal_prompt", None
            )
            frozen_prompt = None
            if isinstance(request, TargetHarnessRequest) and callable(recover):
                try:
                    frozen_prompt = recover(self._provider_invocation(
                        admission, request, prompt=prompt,
                        mcp_base_url=mcp_base_url, operation_ref=operation_ref,
                        workspace_ref=workspace_ref, working_directory=working_directory,
                        entry_path="recovery",
                        owner_invocation_hash=operation.invocation_hash,
                    ))
                except HarnessAdapterUnavailable as error:
                    raise HarnessAdmissionError(
                        error.code,
                        upstream_classification=error.upstream_classification,
                    ) from error
            terminal_replay_only = terminal_replay_only or frozen_prompt is not None
            if frozen_prompt is None and isinstance(request, TargetHarnessRequest):
                # The Owner records the first input before transport starts.
                # Reconciliation must not sample a later clock, even if the
                # process died before its signed transport spool was created.
                frozen_prompt = operation.frozen_prompt
            if not isinstance(frozen_prompt, str) or not frozen_prompt:
                raise HarnessAdmissionError("harness_operation_conflict")
            frozen_hash = canonical_hash(_turn_invocation_material(
                admission, request, prompt=frozen_prompt, mcp_base_url=mcp_base_url,
                operation_ref=operation_ref, generation=generation, resume=resume,
                workspace_ref=workspace_ref,
                guidance_binding=guidance_binding,
                external_mcp_binding=None if external_snapshot is None else external_snapshot.binding(),
                recovery_model_binding=recovery_model_binding,
            ))
            if frozen_hash != operation.invocation_hash:
                raise HarnessAdmissionError("harness_operation_conflict")
            prompt = frozen_prompt
        reconciliation_generation = self._begin_operation_reconciliation(
            operation_ref
        )
        return self._invoke_provider_turn(
            admission,
            request,
            prompt=prompt,
            mcp_base_url=mcp_base_url,
            operation_ref=operation_ref,
            owner_invocation_hash=operation.invocation_hash,
            resume=resume,
            adapter=adapter,
            reconciling=True,
            reconciliation_generation=reconciliation_generation,
            required_capabilities=required_capabilities,
            workspace_ref=workspace_ref,
            working_directory=working_directory,
            human_request_continuation=human_request_continuation,
            terminal_replay_only=terminal_replay_only,
            guidance_binding=guidance_binding,
            external_mcp_snapshot=external_snapshot,
        )

    def _target_retry_adapter(self, adapter, operation, binding, *, terminal_only):
        if binding is None and not getattr(adapter, "supports_managed_recovery_runtimes", False):
            return adapter
        if not callable(getattr(adapter, "recovery_runtime_identity", None)):
            if binding is not None:
                raise HarnessAdmissionError("target_recovery_model_authorization_invalid")
            return adapter
        try:
            identity = binding["scope"]["successor_runtime"] if binding is not None else (
                adapter.recovery_runtime_identity(
                    operation_ref=operation.operation_ref, owner_invocation_hash=operation.invocation_hash
                )
            )
            return adapter.for_recovery_runtime(identity)
        except HarnessAdapterUnavailable as error:
            if binding is None and error.code == "provider_runtime_terminal_unavailable":
                if terminal_only:
                    return adapter
                preparation = getattr(self._owner, "target_retry_failed_before_transport", None)
                if preparation is not None and preparation(operation.operation_ref):
                    return adapter
            raise HarnessAdmissionError(error.code) from error

    @staticmethod
    def _provider_invocation(
        admission: HarnessAdmission,
        request: HarnessProbeRequest,
        *,
        prompt: str,
        mcp_base_url: str,
        operation_ref: str,
        workspace_ref: str | None,
        working_directory: Path | None,
        entry_path: Literal["initial", "resume", "recovery"],
        operation_channel: ResidentMcpChannel | None = None,
        external_mcp_access: ExternalMcpAccess | None = None,
        owner_invocation_hash: str | None = None,
    ) -> HarnessInvocation:
        return HarnessInvocation(
            harness_family=request.harness_family,
            provider_operation_ref=operation_ref,
            run_ref=admission.run.run_ref,
            attempt_ref=admission.run.attempt_ref,
            attempt_generation=admission.run.attempt_generation,
            root_session_ref=admission.run.root_session_ref,
            fence_ref=admission.run.fence_ref,
            model_ref=request.model_ref,
            prompt=prompt,
            mcp_url=mcp_base_url.rstrip("/") + admission.run.mcp_binding.endpoint_ref,
            mcp_token=admission.connection.token if operation_channel is None else operation_channel.connection.token,
            native_session_ref=admission.run.native_session_ref,
            target_workspace_ref=workspace_ref,
            working_directory=None if working_directory is None else str(working_directory),
            provider_operation_timeout_seconds=(
                request.provider_operation_timeout_seconds
                if isinstance(request, (ConformanceHarnessRequest, TargetHarnessRequest))
                else None
            ),
            root_kind="target" if isinstance(request, TargetHarnessRequest) else None,
            entry_path=entry_path,
            authorized_operation_ids=request.required_operation_ids,
            external_mcp_access=external_mcp_access,
            owner_invocation_hash=owner_invocation_hash,
        )

    def _invoke_provider_turn(
        self,
        admission: HarnessAdmission,
        request: HarnessProbeRequest,
        *,
        prompt: str,
        mcp_base_url: str,
        operation_ref: str,
        owner_invocation_hash: str,
        resume: bool,
        adapter: HarnessAdapter | None = None,
        reconciling: bool = False,
        reconciliation_generation: int = 0,
        required_capabilities: tuple[str, ...] | None = None,
        workspace_ref: str | None = None,
        working_directory: Path | None = None,
        human_request_continuation: bool = False,
        terminal_replay_only: bool = False,
        guidance_binding: FrozenGuidanceBinding | None = None,
        external_mcp_snapshot: ExternalMcpOperationSnapshot | None = None,
        delivered_scope: dict[str, object] | None = None,
    ) -> HarnessProbeRun:
        if adapter is None:
            adapter = self._adapters[request.harness_family]
        entry_path = (
            "recovery" if reconciling else "resume" if resume else "initial"
        )
        protection_effect = _harness_runtime_effect(
            run_ref=admission.run.run_ref,
            attempt_ref=admission.run.attempt_ref,
            fence_ref=admission.run.fence_ref,
            operation_ref=operation_ref,
            target_root=isinstance(request, TargetHarnessRequest),
            reconciling=reconciling,
            reconciliation_generation=reconciliation_generation,
        )
        predecessor_effects = (
            (
                _harness_runtime_effect(
                    run_ref=admission.run.run_ref,
                    attempt_ref=admission.run.attempt_ref,
                    fence_ref=admission.run.fence_ref,
                    operation_ref=operation_ref,
                    target_root=isinstance(request, TargetHarnessRequest),
                    reconciling=False,
                ),
                *(
                    _harness_runtime_effect(
                        run_ref=admission.run.run_ref,
                        attempt_ref=admission.run.attempt_ref,
                        fence_ref=admission.run.fence_ref,
                        operation_ref=operation_ref,
                        target_root=isinstance(request, TargetHarnessRequest),
                        reconciling=True,
                        reconciliation_generation=generation,
                    )
                    for generation in range(1, reconciliation_generation)
                ),
            )
            if reconciling
            else ()
        )
        if self._runtime_protection is not None:
            try:
                self._runtime_protection.acquire(protection_effect)
            except RuntimeProtectionUnavailable as error:
                unissued_target = isinstance(request, TargetHarnessRequest) and not reconciling
                retry = self._record_operation_failure(operation_ref, error.code,
                    durable_outcome="not_started" if unissued_target else "unknown" if reconciling else None)
                if unissued_target:
                    self._finish_runtime_effect(protection_effect, outcome_code=error.code,
                                                allow_missing=True)
                # This invocation has not reached the provider. An already
                # issued unknown operation retains its reconciliation obligation.
                raise HarnessAdmissionError(
                    error.code,
                    next_retry_at=(None if retry is None else retry.next_retry_at),
                ) from error
        operation_channel = None
        try:
            if guidance_binding is not None:
                operation_channel = self.issue_resident_mcp_channel(
                    run_ref=admission.run.run_ref, attempt_ref=admission.run.attempt_ref,
                    root_session_ref=admission.run.root_session_ref, fence_ref=admission.run.fence_ref,
                    capability_binding_hash=admission.run.capability_binding_hash,
                    operation_ids=request.required_operation_ids, root_kind="target",
                    phase=admission.run.mcp_binding.phase, subject_policy="operation_tree",
                    guidance_binding=guidance_binding,
                )
            try:
                with ExitStack() as external_channels:
                    external_mcp_access = None
                    if external_mcp_snapshot is not None:
                        external_mcp_access = external_channels.enter_context(self._external_mcp.channel(
                            external_mcp_snapshot, resident_token=admission.connection.token if operation_channel is None else operation_channel.connection.token))
                    invoke = getattr(adapter, "invoke_terminal", None) if terminal_replay_only else adapter.invoke
                    if not callable(invoke):
                        raise HarnessAdapterUnavailable("provider_io_unavailable", durable_outcome="unknown")
                    external_channels.enter_context(live_guidance_operation(
                        self._human_guidance_authority,
                        GuidanceRuntimeScope("target", admission.run.run_ref,
                            admission.run.attempt_ref, admission.run.root_session_ref,
                            admission.run.fence_ref, admission.run.capability_binding_hash),
                        guidance_binding,
                    ))
                    result = invoke(self._provider_invocation(
                        admission, request, prompt=prompt, mcp_base_url=mcp_base_url,
                        operation_ref=operation_ref, workspace_ref=workspace_ref,
                        working_directory=working_directory, entry_path=entry_path,
                        operation_channel=operation_channel,
                        external_mcp_access=external_mcp_access,
                        owner_invocation_hash=owner_invocation_hash,
                    ))
            finally:
                if operation_channel is not None:
                    self.revoke_resident_mcp_channel(operation_channel)
        except HarnessAdapterUnavailable as error:
            parked = (
                self._checkpoint_target_root_human_request_session(
                    admission,
                    operation_ref=operation_ref,
                    native_session_ref=error.native_session_ref,
                    transport_receipt=error.transport_receipt,
                    delivered_scope=delivered_scope,
                )
                if isinstance(request, TargetHarnessRequest)
                and error.native_session_ref is not None
                and error.durable_outcome == "terminal"
                and error.transport_receipt is not None
                and error.code not in _PROVIDER_CEILING_CODES
                else None
            )
            if parked is not None:
                if self._runtime_protection is not None:
                    self._finish_runtime_effect(
                        protection_effect,
                        outcome_code=TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE,
                        native_session_ref=parked.native_session_ref,
                        predecessor_effects=predecessor_effects,
                    )
                raise HarnessAdmissionError("runtime_run_suspended") from error
            if (
                isinstance(request, TargetHarnessRequest)
                and error.native_session_ref is None
                and error.code not in _PROVIDER_CEILING_CODES
                and self._target_root_operation_is_suspended(
                    admission,
                    operation_ref=operation_ref,
                )
            ):
                self._owner.record_operation_failure(operation_ref, error.code,
                    durable_outcome="unknown", expected_running_run_ref=admission.run.run_ref)
                # Without a verified provider Session there is nothing safe to
                # checkpoint or resume.  Keep the exact HumanRequest wait as
                # the Owner fact instead of rewriting it into a provider
                # failure.
                raise HarnessAdmissionError("runtime_run_suspended") from error
            code = error.code
            terminal_ceiling = (
                error.durable_outcome == "terminal"
                and code in _PROVIDER_CEILING_CODES
                and error.transport_receipt is not None
            )
            stopped_session = (
                isinstance(request, TargetHarnessRequest)
                and admission.run.native_session_ref is None
                and error.code == "provider_stopped"
                and error.durable_outcome == "terminal"
                and error.transport_receipt is not None
                and error.native_session_ref is not None
            )
            if not terminal_ceiling and reconciling and code in {
                "provider_unavailable",
                "provider_version_unavailable",
                "provider_timeout",
                "provider_io_unavailable",
                "provider_outcome_unknown",
            }:
                code = "provider_outcome_unknown"
            if terminal_ceiling:
                retry = self._record_operation_failure(
                    operation_ref,
                    code,
                    durable_outcome="terminal",
                    transport_receipt=error.transport_receipt,
                    runtime_effect=protection_effect,
                    predecessor_effects=predecessor_effects,
                )
            elif stopped_session:
                try:
                    retry = self._record_operation_failure(
                        operation_ref, code,
                        transport_receipt=error.transport_receipt,
                        native_session_ref=error.native_session_ref,
                    )
                except HarnessAdmissionError:
                    # A rejected native checkpoint cannot authorize a fresh
                    # turn. Retain this operation for later reconciliation;
                    # the Owner guard preserves concurrent pause/cancel facts.
                    try:
                        self._owner.record_operation_failure(
                            operation_ref, "provider_outcome_unknown",
                            durable_outcome="unknown",
                            expected_running_run_ref=admission.run.run_ref,
                        )
                    except AgentRuntimeHarnessError as deferred_error:
                        raise HarnessAdmissionError(deferred_error.code) from deferred_error
                    raise
            else:
                if (
                    code == "native_session_unavailable"
                    and admission.run.native_session_ref is not None
                ):
                    reset = getattr(
                        self._owner, "reset_native_session_on_resume_rejection", None
                    )
                    if callable(reset):
                        reset(
                            run_ref=admission.run.run_ref,
                            expected_native_session_ref=admission.run.native_session_ref,
                        )
                    self._admissions_by_request.pop(request.request_ref, None)
                retry = self._record_operation_failure(operation_ref, code,
                    durable_outcome=("unknown" if reconciling and error.durable_outcome == "not_started" else error.durable_outcome),
                    transport_receipt=error.transport_receipt)
            latest = self._owner.latest_operation(admission.run.run_ref)
            operation_unknown = latest is not None and latest.status == "unknown_outcome"
            if operation_unknown:
                code = latest.outcome_code or "provider_outcome_unknown"
                terminal_ceiling = False
            if terminal_ceiling and self._runtime_protection is not None:
                self._runtime_protection.finish(
                    protection_effect.responsibility_ref,
                    boundary="permanent_fence",
                )
                for predecessor_effect in predecessor_effects:
                    self._runtime_protection.finish(
                        predecessor_effect.responsibility_ref,
                        boundary="permanent_fence",
                    )
            if (
                self._runtime_protection is not None
                and not terminal_ceiling
                and not operation_unknown
                and code
                not in {
                    "provider_timeout",
                    "provider_io_unavailable",
                    "provider_outcome_unknown",
                    "provider_terminal_proof_missing",
                }
            ):
                self._finish_runtime_effect(
                    protection_effect,
                    outcome_code=code,
                    predecessor_effects=predecessor_effects,
                )
            raise HarnessAdmissionError(
                code,
                next_retry_at=(
                    None if retry is None else retry.next_retry_at
                ),
                upstream_classification=error.upstream_classification,
            ) from error
        if isinstance(request, TargetHarnessRequest):
            parked = self._checkpoint_target_root_human_request_session(
                admission,
                operation_ref=operation_ref,
                native_session_ref=result.native_session_ref,
                transport_receipt=result.transport_receipt,
                delivered_scope=delivered_scope,
            )
            if parked is not None:
                if self._runtime_protection is not None:
                    self._finish_runtime_effect(
                        protection_effect,
                        outcome_code=TARGET_ROOT_HUMAN_REQUEST_WAIT_CODE,
                        native_session_ref=parked.native_session_ref,
                        predecessor_effects=predecessor_effects,
                    )
                raise HarnessAdmissionError("runtime_run_suspended")
        subagent_evidence = [
            {**item, "provider_operation_ref": operation_ref}
            for item in result.profile.get("subagent_evidence", [])
            if isinstance(item, dict)
        ]
        if isinstance(request, TargetHarnessRequest):
            try:
                reservation = self._owner.query_target_child_session(
                    operation_ref
                )
            except AgentRuntimeHarnessError as error:
                retry = self._record_operation_failure(operation_ref, error.code,
                    durable_outcome="terminal", transport_receipt=result.transport_receipt)
                latest = self._owner.latest_operation(admission.run.run_ref)
                code = latest.outcome_code if latest is not None and latest.status == "unknown_outcome" else error.code
                if self._runtime_protection is not None and latest is not None and latest.status == "failed":
                    self._finish_runtime_effect(
                        protection_effect,
                        outcome_code=code,
                        predecessor_effects=predecessor_effects,
                    )
                raise HarnessAdmissionError(
                    code,
                    next_retry_at=(
                        None if retry is None else retry.next_retry_at
                    ),
                ) from error
            if reservation is not None:
                normalized: list[dict[str, object]] = []
                for evidence in subagent_evidence:
                    payload = evidence.get("payload")
                    review = (
                        payload.get("review")
                        if isinstance(payload, dict)
                        else None
                    )
                    if (
                        not isinstance(payload, dict)
                        or payload.get("review_kind")
                        != reservation.review_kind
                        or not isinstance(review, dict)
                        or not isinstance(
                            evidence.get("spawn_evidence_ref"), str
                        )
                    ):
                        normalized.append(evidence)
                        continue
                    # Native child identifiers are transport evidence, never
                    # domain Session identities.  Harness owns the exact map
                    # from this operation's reserved domain child to the
                    # observed native parent/child and spawn event.
                    normalized_review = {
                        **review,
                        "review_parent_session_ref": (
                            reservation.parent_root_session_ref
                        ),
                        "reviewer_session_ref": reservation.child_session_ref,
                        "reviewer_spawn_evidence_ref": evidence[
                            "spawn_evidence_ref"
                        ],
                    }
                    normalized_payload = {
                        **payload,
                        "review": normalized_review,
                    }
                    normalized.append(
                        {
                            **evidence,
                            "payload": normalized_payload,
                            "payload_hash": canonical_hash(
                                normalized_payload
                            ),
                        }
                    )
                subagent_evidence = normalized
        turn_profile = {
            **result.profile,
            "run_ref": admission.run.run_ref,
            "attempt_ref": admission.run.attempt_ref,
            "attempt_generation": admission.run.attempt_generation,
            "root_session_ref": admission.run.root_session_ref,
            "fence_ref": admission.run.fence_ref,
            "provider_operation_ref": operation_ref,
            "provider_operation_refs": [operation_ref],
            "subagent_evidence": subagent_evidence,
            "provider_transport_receipts": (
                []
                if result.transport_receipt is None
                else [
                    {
                        "provider_operation_ref": operation_ref,
                        **result.transport_receipt,
                    }
                ]
            ),
            "status": "executed",
        }
        try:
            previous_profile = self._profile_for_run(admission.run.run_ref)
            profile = _merge_capability_profiles(
                previous_profile,
                turn_profile,
                operation_ref=operation_ref,
                resumed=resume,
                allow_unprofiled_resume=human_request_continuation,
                expected_native_session_ref=admission.run.native_session_ref,
                verify_transport_receipt=(
                    self._target_raw_output_store.verify_signed_transport_receipt
                    if self._target_raw_output_store is not None else None
                ),
            )
        except HarnessAdmissionError as error:
            # The provider has returned. Keep its exact sealed operation
            # replayable if local profile acceptance failed; never dispatch
            # another turn or overwrite a concurrent Owner pause/cancel.
            try:
                self._owner.record_operation_failure(
                    operation_ref, "provider_outcome_unknown",
                    durable_outcome="unknown",
                    expected_running_run_ref=admission.run.run_ref,
                )
            except AgentRuntimeHarnessError as cause:
                raise error from cause
            raise
        if isinstance(request, TargetHarnessRequest):
            diagnostics = result.profile.get("root_capability_diagnostics")
            recorder = self._root_operation_diagnostic_recorder
            if isinstance(diagnostics, dict) and recorder is not None:
                try:
                    recorder.record(
                        operation_ref=root_operation_diagnostic_ref(
                            "target",
                            source_ref=operation_ref,
                            phase=entry_path,
                        ),
                        root_kind="target",
                        diagnostics=diagnostics,
                    )
                except Exception:
                    # Target admission and Owner completion never depend on
                    # this public diagnostic-only sidecar.
                    LOGGER.warning(
                        "root operation diagnostic projection failed",
                        exc_info=True,
                        extra={"root_kind": "target"},
                    )
        required = (
            request.required_capabilities
            if required_capabilities is None
            else required_capabilities
        )
        missing = [
            capability
            for capability in required
            if not _capability_is_available(profile, capability)
        ]
        if missing:
            retry = self._record_operation_failure(operation_ref, "required_harness_capability_unavailable",
                durable_outcome="terminal", transport_receipt=result.transport_receipt)
            latest = self._owner.latest_operation(admission.run.run_ref)
            code = latest.outcome_code if latest is not None and latest.status == "unknown_outcome" else "required_harness_capability_unavailable"
            if self._runtime_protection is not None and latest is not None and latest.status == "failed":
                self._finish_runtime_effect(
                    protection_effect,
                    outcome_code=code,
                    predecessor_effects=predecessor_effects,
                )
            raise HarnessAdmissionError(
                code,
                next_retry_at=(
                    None if retry is None else retry.next_retry_at
                ),
            )
        self._complete_operation(
            operation_ref=operation_ref,
            run_ref=admission.run.run_ref,
            native_session_ref=result.native_session_ref,
            profile=profile,
            evidence_events=result.evidence_events,
            delivered_scope=delivered_scope,
        )
        if self._runtime_protection is not None:
            self._finish_runtime_effect(
                protection_effect,
                outcome_code="executed",
                native_session_ref=result.native_session_ref,
                predecessor_effects=predecessor_effects,
            )
        completed = replace(
            admission.run,
            native_session_ref=result.native_session_ref,
            status="executed",
        )
        self._admissions_by_request[request.request_ref] = HarnessAdmission(
            run=completed, connection=admission.connection
        )
        return completed

    def query_capability_profiles(self) -> list[dict[str, object]]:
        try:
            return self._owner.query_profiles()
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def query_status(self) -> dict[str, object]:
        profiles = self.query_capability_profiles()
        try:
            rows, operation_rows = self._owner.query_status_records()
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        profile_by_run_ref = {
            str(profile["run_ref"]): profile
            for profile in profiles
            if isinstance(profile.get("run_ref"), str)
        }
        latest_runs: dict[str, AgentRuntimeHarnessRun] = {}
        for row in rows:
            latest_runs.setdefault(row.harness_family, row)
        latest_operations_by_run: dict[str, AgentRuntimeHarnessOperation] = {}
        for row in operation_rows:
            latest_operations_by_run.setdefault(row.run_ref, row)
        conformance_ref, conformance_runs = self._full_conformance_group(rows)
        adapters = []
        for family in self._registered_families:
            installation = self._adapters[family].installation_profile()
            conformance_run = conformance_runs.get(family)
            diagnostic_run = conformance_run or latest_runs.get(family)
            latest_operation = (
                None
                if diagnostic_run is None
                else latest_operations_by_run.get(diagnostic_run.run_ref)
            )
            profile = (
                None
                if conformance_run is None
                else profile_by_run_ref.get(conformance_run.run_ref)
            )
            installation_ready = installation.get("status") == "ready"
            adapter_ready = (
                installation_ready
                and conformance_run is not None
                and self._full_profile_is_ready(
                    conformance_run,
                    latest_operations_by_run.get(conformance_run.run_ref),
                    profile,
                )
            )
            missing_code = self._full_conformance_missing_code(
                conformance_ref=conformance_ref,
                run=conformance_run,
                diagnostic_run=diagnostic_run,
                profile=profile,
                operation=(
                    None
                    if conformance_run is None
                    else latest_operations_by_run.get(conformance_run.run_ref)
                ),
            )
            adapters.append(
                {
                    **installation,
                    "installation_status": installation.get("status"),
                    "status": (
                        "ready" if adapter_ready else "capability_unavailable"
                    ),
                    "capability_profile": profile,
                    "provider_operation": (
                        None
                        if latest_operation is None
                        else {
                            "operation_ref": latest_operation.operation_ref,
                            "generation": latest_operation.generation,
                            "status": latest_operation.status,
                            "outcome_code": (
                                latest_operation.outcome_code
                                if latest_operation.outcome_code is not None
                                else None
                            ),
                        }
                    ),
                    "missing_reason": (
                        None
                        if adapter_ready
                        else (
                            installation.get("reason")
                            if not installation_ready
                            else {"code": missing_code}
                        )
                    ),
                }
            )
        return {
            "status": (
                "ready"
                if all(item["status"] == "ready" for item in adapters)
                else "capability_unavailable"
            ),
            "conformance": {
                "contract_ref": FULL_CONFORMANCE_V2,
                "contract_hash": self._full_conformance_contract_hash,
                "conformance_ref": conformance_ref,
                "required_families": list(self._registered_families),
                "required_capabilities": list(HARNESS_CAPABILITIES),
                "required_operation_ids": list(
                    FULL_CONFORMANCE_OPERATION_IDS
                ),
            },
            "gateway": self._gateway.query_status(),
            "adapters": adapters,
        }

    def require_operation_binding(
        self,
        *,
        harness_family: HarnessFamily,
        required_operation_ids: tuple[str, ...],
        required_capabilities: tuple[str, ...],
    ) -> FullConformanceBinding:
        """Freeze only the provider and capabilities needed by this operation.

        Full Conformance remains available through ``query_status`` and
        ``require_full_conformance_binding`` for diagnostics.  Production
        admission instead proves the selected adapter, the live Semantic MCP
        catalog, and the operation's actual capability subset.
        """

        if (
            harness_family not in self._adapters
            or not required_operation_ids
            or len(required_operation_ids) != len(set(required_operation_ids))
            or not required_capabilities
            or len(required_capabilities) != len(set(required_capabilities))
            or not set(required_capabilities) <= set(HARNESS_CAPABILITIES)
        ):
            raise HarnessAdmissionError("harness_operation_binding_invalid")
        try:
            operation_bindings = self._gateway.required_bindings(
                required_operation_ids
            )
        except SemanticMcpError as error:
            raise HarnessAdmissionError(error.code) from error
        gateway_status = self._gateway.query_status()
        catalog_hash = gateway_status.get("catalog_hash")
        if (
            gateway_status.get("status") != "ready"
            or not isinstance(catalog_hash, str)
            or len(catalog_hash) != 64
        ):
            raise HarnessAdmissionError("semantic_mcp_catalog_invalid")
        material = {
            "contract_ref": OPERATION_BINDING_V1,
            "harness_family": harness_family,
            "required_capabilities": list(required_capabilities),
            "required_operation_bindings": list(operation_bindings),
            "semantic_mcp_catalog_hash": catalog_hash,
        }
        contract_hash = canonical_hash(material)
        return FullConformanceBinding(
            contract_ref=OPERATION_BINDING_V1,
            contract_hash=contract_hash,
            conformance_ref="operation_binding_" + contract_hash[:48],
            semantic_mcp_catalog_hash=catalog_hash,
            semantic_mcp_operation_bindings_hash=canonical_hash(
                list(operation_bindings)
            ),
            required_families=(harness_family,),
            required_capabilities=required_capabilities,
            required_operation_ids=required_operation_ids,
            # Capability evidence is produced by the real turn.  Do not mint a
            # synthetic conformance/profile receipt at admission.
            profile_receipts=(),
        )

    def require_full_conformance_binding(self) -> FullConformanceBinding:
        """Return the current complete conformance evidence or fail closed.

        ``query_status`` already owns the exact readiness decision.  This
        method deliberately consumes that public deep interface and only
        packages its ready/current evidence for downstream admissions.
        Diagnostic probes and an older ready set cannot satisfy this method
        once a newer full-conformance set has been admitted.
        """

        status = self.query_status()
        conformance = status.get("conformance")
        adapters = status.get("adapters")
        gateway = status.get("gateway")
        if (
            status.get("status") != "ready"
            or not isinstance(conformance, dict)
            or conformance.get("contract_ref") != FULL_CONFORMANCE_V2
            or conformance.get("contract_hash")
            != self._full_conformance_contract_hash
            or not isinstance(conformance.get("conformance_ref"), str)
            or conformance.get("required_families")
            != list(self._registered_families)
            or conformance.get("required_capabilities")
            != list(HARNESS_CAPABILITIES)
            or conformance.get("required_operation_ids")
            != list(FULL_CONFORMANCE_OPERATION_IDS)
            or not isinstance(adapters, list)
            or len(adapters) != len(self._registered_families)
            or not isinstance(gateway, dict)
            or gateway.get("status") != "ready"
            or gateway.get("catalog_hash")
            != self._full_conformance_catalog_hash
        ):
            raise HarnessAdmissionError(
                "bundle_harness_full_conformance_unavailable"
            )

        profile_receipts: list[str] = []
        for family, adapter_status in zip(
            self._registered_families, adapters, strict=True
        ):
            if (
                not isinstance(adapter_status, dict)
                or adapter_status.get("harness_family") != family
                or adapter_status.get("status") != "ready"
                or not isinstance(adapter_status.get("provider_version"), str)
                or not adapter_status["provider_version"].strip()
            ):
                raise HarnessAdmissionError(
                    "bundle_harness_full_conformance_unavailable"
                )
            profile = adapter_status.get("capability_profile")
            if not isinstance(profile, dict):
                raise HarnessAdmissionError(
                    "bundle_harness_full_conformance_unavailable"
                )
            run_ref = profile.get("run_ref")
            if not isinstance(run_ref, str) or not run_ref:
                raise HarnessAdmissionError(
                    "bundle_harness_full_conformance_unavailable"
                )
            profile_receipts.append(
                "harness-artifact:full-conformance-profile:"
                f"{family}:{run_ref}@sha256:{canonical_hash(profile)}"
            )

        return FullConformanceBinding(
            contract_ref=FULL_CONFORMANCE_V2,
            contract_hash=self._full_conformance_contract_hash,
            conformance_ref=str(conformance["conformance_ref"]),
            semantic_mcp_catalog_hash=self._full_conformance_catalog_hash,
            semantic_mcp_operation_bindings_hash=canonical_hash(
                list(self._full_conformance_operation_bindings)
            ),
            required_families=tuple(self._registered_families),
            required_capabilities=tuple(HARNESS_CAPABILITIES),
            required_operation_ids=tuple(FULL_CONFORMANCE_OPERATION_IDS),
            profile_receipts=tuple(profile_receipts),
        )

    def _current_full_conformance(
        self,
    ) -> tuple[
        str | None,
        dict[HarnessFamily, AgentRuntimeHarnessRun],
        dict[str, AgentRuntimeHarnessOperation],
    ]:
        try:
            rows, operation_rows = self._owner.query_status_records()
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        conformance_ref, runs = self._full_conformance_group(rows)
        operations: dict[str, AgentRuntimeHarnessOperation] = {}
        for operation in operation_rows:
            operations.setdefault(operation.run_ref, operation)
        return conformance_ref, runs, operations

    def _full_conformance_group(
        self, rows: tuple[AgentRuntimeHarnessRun, ...]
    ) -> tuple[str | None, dict[HarnessFamily, AgentRuntimeHarnessRun]]:
        groups: dict[str, dict[HarnessFamily, AgentRuntimeHarnessRun]] = {}
        newest: dict[str, float] = {}
        for row in rows:
            identity = self._full_conformance_identity(row)
            if identity is None:
                continue
            conformance_ref, family = identity
            groups.setdefault(conformance_ref, {}).setdefault(family, row)
            newest[conformance_ref] = max(
                newest.get(conformance_ref, row.created_at), row.created_at
            )
        if not newest:
            return None, {}
        current_ref = max(newest, key=lambda ref: (newest[ref], ref))
        return current_ref, groups[current_ref]

    def _full_conformance_identity(
        self, row: AgentRuntimeHarnessRun
    ) -> tuple[str, HarnessFamily] | None:
        parts = row.request_ref.split(":")
        if len(parts) != 4 or parts[0] != "hfc1":
            return None
        _prefix, contract_hash, token, family_value = parts
        if (
            contract_hash != self._full_conformance_contract_hash
            or _CONFORMANCE_TOKEN.fullmatch(token) is None
            or family_value not in self._registered_families
            or row.idempotency_key != row.request_ref
        ):
            return None
        family: HarnessFamily = cast(HarnessFamily, family_value)
        request = self._request_from_value(
            row.request, row.idempotency_key, row
        )
        if (
            request.harness_family != family
            or request.required_capabilities != HARNESS_CAPABILITIES
            or request.required_operation_ids
            != FULL_CONFORMANCE_OPERATION_IDS
            or row.capability_binding_hash
            != self._capability_binding_hash(request)
        ):
            return None
        return f"hfc_{token}", family

    def _full_profile_is_ready(
        self,
        run: AgentRuntimeHarnessRun,
        operation: AgentRuntimeHarnessOperation | None,
        profile: dict[str, object] | None,
    ) -> bool:
        if (
            run.status != "executed"
            or operation is None
            or operation.status != "executed"
            or operation.generation < 2
            or profile is None
            or profile.get("run_ref") != run.run_ref
            or profile.get("attempt_ref") != run.attempt_ref
            or profile.get("root_session_ref") != run.root_session_ref
            or profile.get("fence_ref") != run.fence_ref
            or profile.get("native_session_ref") != run.native_session_ref
            or profile.get("harness_family") != run.harness_family
            or not isinstance(profile.get("provider_version"), str)
            or not str(profile.get("provider_version")).strip()
            or run.mcp_binding is None
            or run.mcp_binding.get("catalog_hash")
            != self._full_conformance_catalog_hash
            or run.mcp_binding.get("operation_bindings")
            != list(self._full_conformance_operation_bindings)
        ):
            return False
        operation_refs = profile.get("provider_operation_refs")
        if (
            not isinstance(operation_refs, list)
            or len(operation_refs) < 2
            or len(operation_refs) != len(set(operation_refs))
        ):
            return False
        capabilities = profile.get("capabilities")
        if not isinstance(capabilities, dict) or set(capabilities) != set(
            HARNESS_CAPABILITIES
        ):
            return False
        return all(
            isinstance(entry := capabilities.get(capability), dict)
            and entry.get("status") == "available"
            and isinstance(entry.get("evidence_refs"), list)
            and bool(entry["evidence_refs"])
            for capability in HARNESS_CAPABILITIES
        )

    def _full_conformance_missing_code(
        self,
        *,
        conformance_ref: str | None,
        run: AgentRuntimeHarnessRun | None,
        diagnostic_run: AgentRuntimeHarnessRun | None,
        profile: dict[str, object] | None,
        operation: AgentRuntimeHarnessOperation | None,
    ) -> str:
        if run is None:
            if conformance_ref is not None:
                return "full_conformance_family_missing"
            if diagnostic_run is not None and diagnostic_run.failure_code:
                return diagnostic_run.failure_code
            return "full_conformance_not_recorded"
        if run.failure_code is not None:
            return run.failure_code
        if run.status in {"admitting", "admitted", "running"}:
            return "full_conformance_pending"
        if not self._full_profile_is_ready(run, operation, profile):
            return "full_conformance_incomplete"
        return "full_conformance_incomplete"

    def dispatch_mcp(
        self, token: str | None, message: object
    ) -> tuple[int, dict[str, object] | None]:
        """Compatibility entry for trusted in-process callers.

        Public HTTP transport must use :meth:`dispatch_mcp_http` so the
        protocol session header can be returned after ``initialize``.
        """

        status, payload, _response_session_id = self.dispatch_mcp_http(
            token,
            message,
            mcp_session_id=None,
        )
        return status, payload

    def dispatch_mcp_http(
        self,
        token: str | None,
        message: object,
        *,
        mcp_session_id: str | None,
    ) -> tuple[int, dict[str, object] | None, str | None]:
        """Dispatch one current operation bearer across its MCP client tree.

        Streamable HTTP session IDs are transport hints, not principals. Root
        reconnects and native child Sessions may initialize independently and
        receive the same operation-local catalog. Authorization remains bound
        to the current bearer, Owner scope, and gateway grant.
        """

        if token is None:
            status, payload = self._gateway.dispatch(None, message)
            return status, payload, None
        token_hash = _token_hash(token)
        try:
            current = self._owner.channel_is_current(token_hash)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if self._root_workspaces is not None and self._root_workspaces.creation_channel_is_current(token):
            current = True
        if self._recorder_channels is not None and self._recorder_channels.is_current(token):
            current = True
        resident_scope = self._resident_channel_scopes.get(token_hash)
        allowed_operation_ids = None
        if resident_scope is not None:
            verifier = self._resident_scope_verifier
            if verifier is None:
                current = False
            else:
                try:
                    verifier.verify_root_agent_runtime_scope(
                        root_kind=resident_scope.root_kind,
                        run_ref=resident_scope.run_ref,
                        attempt_ref=resident_scope.attempt_ref,
                        root_session_ref=resident_scope.root_session_ref,
                        fence_ref=resident_scope.fence_ref,
                        runtime_binding_hash=(
                            resident_scope.capability_binding_hash
                        ),
                    )
                except Exception:
                    current = False
                else:
                    current = True
            if not current:
                reconcile_verifier = getattr(
                    verifier,
                    "verify_root_agent_human_request_reconcile_scope",
                    None,
                )
                reconcile_scope_valid = False
                if callable(reconcile_verifier):
                    try:
                        reconcile_verifier(
                            root_kind=resident_scope.root_kind,
                            run_ref=resident_scope.run_ref,
                            attempt_ref=resident_scope.attempt_ref,
                            root_session_ref=(
                                resident_scope.root_session_ref
                            ),
                            fence_ref=resident_scope.fence_ref,
                            runtime_binding_hash=(
                                resident_scope.capability_binding_hash
                            ),
                        )
                    except Exception:
                        reconcile_scope_valid = False
                    else:
                        reconcile_scope_valid = True
                if not reconcile_scope_valid:
                    self._gateway.revoke_channel(token)
                    self._resident_channel_scopes.pop(token_hash, None)
                elif not _resident_reconcile_dispatch_allowed(message):
                    req_id = message.get("id") if isinstance(message, dict) else None
                    suspended_details = {
                        "category": "state",
                        "message": "This operation is suspended waiting on a human response. Only MCP protocol frames, tool discovery, and effects.reconcile are permitted.",
                        "correction": "Call effects.reconcile with the suspended request's operation_id and effect_id to inspect resolution.",
                    }
                    err_payload = {"code": "runtime_run_suspended", "details": suspended_details}
                    return 200, {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(err_payload, ensure_ascii=False, separators=(",", ":"))}],
                            "structuredContent": err_payload,
                            "isError": True,
                        },
                    }, None
                else:
                    current = True
                    allowed_operation_ids = tuple(
                        operation_id for operation_id in resident_scope.operation_ids
                        if _resident_reconcile_dispatch_allowed({
                            "method": "tools/call", "params": {"name": operation_id}})
                    )
                # A suspended task may only reconcile its exact open effect or
                # complete MCP connection/discovery. Other tools are denied,
                # but retaining the bearer lets the resumed task continue.
        if not current:
            return 401, {
                "error": {
                    "code": "mcp_channel_authentication_required",
                    "message": "A current scope-bound MCP channel is required.",
                }
            }, None

        status, payload = self._gateway.dispatch(
            token, message, allowed_operation_ids=allowed_operation_ids)
        method = message.get("method") if isinstance(message, dict) else None
        response_session_id = (
            secrets.token_urlsafe(24)
            if method == "initialize"
            and status == 200
            and isinstance(payload, dict)
            and "result" in payload
            else None
        )
        # ``mcp_session_id`` is deliberately not an authority check. It is
        # accepted so each reconnecting Root/child transport can follow the
        # Streamable HTTP protocol without losing the operation bearer.
        _ = mcp_session_id
        return status, payload, response_session_id

    def external_mcp_scope_is_current(self, token: str) -> bool:
        if self._root_workspaces is not None and self._root_workspaces.creation_channel_is_current(token):
            return True
        token_hash = _token_hash(token)
        resident_scope = self._resident_channel_scopes.get(token_hash)
        try:
            if resident_scope is None:
                return self._owner.channel_is_current(token_hash)
            if self._resident_scope_verifier is None:
                return False
            self._resident_scope_verifier.verify_root_agent_runtime_scope(
                root_kind=resident_scope.root_kind, run_ref=resident_scope.run_ref,
                attempt_ref=resident_scope.attempt_ref, root_session_ref=resident_scope.root_session_ref,
                fence_ref=resident_scope.fence_ref, runtime_binding_hash=resident_scope.capability_binding_hash,
            )
            return True
        except Exception:
            return False

    def bind_root_workspaces(self, workspaces):
        self._root_workspaces = workspaces

    def bind_recorder_channels(self, channels):
        self._recorder_channels = channels

    def _full_conformance_request_ref(
        self, token: str, family: HarnessFamily
    ) -> str:
        if _CONFORMANCE_TOKEN.fullmatch(token) is None:
            raise HarnessAdmissionError("full_conformance_identity_invalid")
        request_ref = (
            f"hfc1:{self._full_conformance_contract_hash}:{token}:{family}"
        )
        if len(request_ref) > 96:
            raise HarnessAdmissionError("full_conformance_identity_invalid")
        return request_ref

    def _capability_binding_hash(
        self, request: HarnessProbeRequest
    ) -> str:
        try:
            required_operation_bindings = self._gateway.required_bindings(
                request.required_operation_ids
            )
        except SemanticMcpError as error:
            raise HarnessAdmissionError(error.code) from error
        material: dict[str, object] = {
                "harness_family": request.harness_family,
                "model_ref": request.model_ref,
                "auth_profile_ref": request.auth_profile_ref,
                "required_operation_ids": list(request.required_operation_ids),
                "required_operation_bindings": list(
                    required_operation_bindings
                ),
                "required_capabilities": list(request.required_capabilities),
        }
        if request.harness_family == "codex":
            material["model_reasoning_effort"] = CODEX_REASONING_EFFORT
        if isinstance(
            request, (ConformanceHarnessRequest, TargetHarnessRequest)
        ):
            material["provider_operation_timeout_seconds"] = (
                request.provider_operation_timeout_seconds
            )
        if isinstance(request, TargetHarnessRequest):
            material.update(
                {
                    "target_ref": request.target_ref,
                    "target_run_ref": request.target_run_ref,
                    "full_conformance_binding_hash": (
                        request.full_conformance_binding_hash
                    ),
                    "target_scope_binding_hash": request.target_scope_binding_hash,
                }
            )
        return canonical_hash(material)

    def _validate_request(
        self, request: HarnessProbeRequest, idempotency_key: str
    ) -> None:
        operations_valid = all(
            isinstance(item, str) and 0 < len(item) <= 128
            for item in request.required_operation_ids
        )
        capabilities_valid = all(
            isinstance(item, str)
            and item in HARNESS_CAPABILITIES
            for item in request.required_capabilities
        )
        if (
            not isinstance(request.harness_family, str)
            or request.harness_family not in self._adapters
            or not isinstance(request.request_ref, str)
            or not request.request_ref
            or len(request.request_ref) > 96
            or not isinstance(request.model_ref, str)
            or not request.model_ref
            or len(request.model_ref) > 160
            or not isinstance(request.auth_profile_ref, str)
            or not request.auth_profile_ref
            or len(request.auth_profile_ref) > 160
            or _AUTH_PROFILE_REF.fullmatch(request.auth_profile_ref) is None
            or not isinstance(idempotency_key, str)
            or not idempotency_key
            or len(idempotency_key) > 128
            or not request.required_operation_ids
            or len(request.required_operation_ids)
            > max(64, len(FULL_CONFORMANCE_OPERATION_IDS))
            or not operations_valid
            or len(request.required_operation_ids)
            != len(set(request.required_operation_ids))
            or not request.required_capabilities
            or len(request.required_capabilities) > len(HARNESS_CAPABILITIES)
            or not capabilities_valid
            or len(request.required_capabilities)
            != len(set(request.required_capabilities))
        ):
            raise HarnessAdmissionError("harness_probe_request_invalid")
        if isinstance(request, TargetHarnessRequest):
            if (
                not request.target_ref
                or len(request.target_ref) > 96
                or not request.target_run_ref
                or len(request.target_run_ref) > 96
                or canonical_hash(request.full_conformance_binding)
                != request.full_conformance_binding_hash
                or len(request.full_conformance_binding_hash) != 64
                or len(request.target_scope_binding_hash) != 64
                or request.required_operation_ids
                not in {
                    TARGET_ROOT_SEMANTIC_OPERATION_IDS,
                    LEGACY_TARGET_ROOT_SEMANTIC_OPERATION_IDS,
                }
                or request.required_capabilities
                not in {
                    _target_root_lifecycle_capabilities(resume=False),
                    HARNESS_CAPABILITIES,
                }
                or (
                    request.provider_operation_timeout_seconds is not None
                    and (
                        not isinstance(
                            request.provider_operation_timeout_seconds,
                            (int, float),
                        )
                        or isinstance(
                            request.provider_operation_timeout_seconds, bool
                        )
                        or not math.isfinite(
                            float(request.provider_operation_timeout_seconds)
                        )
                        or not 0
                        < float(request.provider_operation_timeout_seconds)
                        <= PROVIDER_SUPERVISOR_MAX_TIMEOUT_SECONDS
                    )
                )
            ):
                raise HarnessAdmissionError("target_harness_request_invalid")
        if isinstance(request, ConformanceHarnessRequest):
            if (
                not request.request_ref.startswith(
                    f"hfc1:{self._full_conformance_contract_hash}:"
                )
                or request.required_operation_ids
                != FULL_CONFORMANCE_OPERATION_IDS
                or request.required_capabilities != HARNESS_CAPABILITIES
                or (
                    request.provider_operation_timeout_seconds is not None
                    and (
                        not isinstance(
                            request.provider_operation_timeout_seconds,
                            (int, float),
                        )
                        or isinstance(
                            request.provider_operation_timeout_seconds, bool
                        )
                        or not math.isfinite(
                            float(request.provider_operation_timeout_seconds)
                        )
                        or not 0
                        < float(request.provider_operation_timeout_seconds)
                        <= PROVIDER_SUPERVISOR_MAX_TIMEOUT_SECONDS
                    )
                )
            ):
                raise HarnessAdmissionError(
                    "full_conformance_runtime_binding_invalid"
                )

    def _begin_operation_reconciliation(self, operation_ref: str) -> int:
        try:
            return self._owner.begin_reconciliation(operation_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _next_operation_generation(self, run_ref: str) -> int:
        try:
            return self._owner.next_operation_generation(run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _target_root_human_request_continuation_generation(
        self, run_ref: str
    ) -> int | None:
        query = getattr(
            self._owner,
            "target_root_human_request_continuation_generation",
            None,
        )
        if not callable(query):
            return None
        try:
            return query(run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _profile_for_run(self, run_ref: str) -> dict[str, object] | None:
        try:
            return self._owner.query_profile(run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _start_operation(
        self,
        run: HarnessProbeRun,
        operation_ref: str,
        *,
        generation: int,
        invocation_hash: str,
        resume: bool,
        model_ref: str,
        frozen_prompt: str,
        recovery_model_binding: dict[str, object] | None = None,
        invocation_material: dict[str, object] | None = None,
        delivered_scope: dict[str, object] | None = None,
    ) -> None:
        try:
            kwargs: dict[str, object] = {
                "run_ref": run.run_ref,
                "operation_ref": operation_ref,
                "generation": generation,
                "invocation_hash": invocation_hash,
                "resume": resume,
                "model_ref": model_ref,
                "frozen_prompt": frozen_prompt,
            }
            if recovery_model_binding:
                kwargs["recovery_model_binding"] = recovery_model_binding
                kwargs["invocation_material"] = invocation_material
            if delivered_scope is not None:
                kwargs["delivered_scope_json"] = canonical_json(delivered_scope)
            self._owner.start_operation(**kwargs)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _record_operation_failure(
        self,
        operation_ref: str,
        code: str,
        *,
        durable_outcome: Literal["terminal", "unknown", "not_started"] | None = None,
        transport_receipt: dict[str, object] | None = None,
        runtime_effect: RuntimeEffectIdentity | None = None,
        predecessor_effects: tuple[RuntimeEffectIdentity, ...] = (),
        native_session_ref: str | None = None,
    ) -> AgentRuntimeHarnessRetry | None:
        try:
            if (
                durable_outcome is None
                and transport_receipt is None
                and runtime_effect is None
                and not predecessor_effects
                and native_session_ref is None
            ):
                return self._owner.record_operation_failure(
                    operation_ref, code
                )
            native_binding = (
                {} if native_session_ref is None
                else {"native_session_ref": native_session_ref}
            )
            return self._owner.record_operation_failure(
                operation_ref,
                code,
                durable_outcome=durable_outcome,
                transport_receipt=transport_receipt,
                runtime_effect=runtime_effect,
                predecessor_effects=predecessor_effects,
                **native_binding,
            )
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _finish_runtime_effect(
        self,
        effect: RuntimeEffectIdentity,
        *,
        outcome_code: str,
        native_session_ref: str | None = None,
        predecessor_effects: tuple[RuntimeEffectIdentity, ...] = (),
        allow_missing: bool = False,
    ) -> None:
        protection = self._runtime_protection
        recorder = self._runtime_boundary_recorder
        if protection is None or recorder is None:
            return
        checkpoint_ref = "harness_checkpoint_" + canonical_hash(
            {
                "run_ref": effect.root_run_ref,
                "operation_ref": effect.operation_ref,
                "outcome_code": outcome_code,
                "native_session_ref": native_session_ref,
            }
        )
        current_recorded = True
        try:
            recorder.record(
                identity=effect,
                boundary="checkpoint",
                checkpoint_ref=checkpoint_ref,
                owner_evidence_ref="harness_operation_"
                + canonical_hash(
                    {
                        "operation_ref": effect.operation_ref,
                        "outcome_code": outcome_code,
                    }
                ),
            )
        except RuntimeProtectionUnavailable as error:
            if allow_missing and error.code == "runtime_responsibility_not_found":
                # Reconciliation may fail before acquiring its own hold. Its
                # original operation can still own a predecessor obligation.
                current_recorded = False
            else:
                raise
        recorded_predecessors: list[RuntimeEffectIdentity] = []
        for predecessor_effect in predecessor_effects:
            try:
                recorder.record(
                    identity=predecessor_effect,
                    boundary="permanent_fence",
                    owner_evidence_ref="harness_reconciled_"
                    + canonical_hash(
                        {
                            "operation_ref": effect.operation_ref,
                            "outcome_code": outcome_code,
                            "reconciliation_responsibility_ref": (
                                effect.responsibility_ref
                            ),
                        }
                    ),
                )
            except RuntimeProtectionUnavailable as error:
                if error.code not in {
                    "runtime_responsibility_not_found",
                    "runtime_boundary_evidence_conflict",
                }:
                    raise
            else:
                recorded_predecessors.append(predecessor_effect)
        if current_recorded:
            protection.finish(
                effect.responsibility_ref,
                boundary="checkpoint",
                checkpoint_ref=checkpoint_ref,
            )
        for predecessor_effect in recorded_predecessors:
            protection.finish(
                predecessor_effect.responsibility_ref,
                boundary="permanent_fence",
            )

    def _complete_operation(
        self,
        *,
        operation_ref: str,
        run_ref: str,
        native_session_ref: str,
        profile: dict[str, object],
        evidence_events: tuple[dict[str, object], ...],
        delivered_scope: dict[str, object] | None = None,
    ) -> None:
        try:
            kwargs: dict[str, object] = {
                "operation_ref": operation_ref,
                "run_ref": run_ref,
                "native_session_ref": native_session_ref,
                "profile": profile,
                "evidence_events": evidence_events,
            }
            if delivered_scope is not None:
                kwargs["delivered_scope_json"] = canonical_json(delivered_scope)
            self._owner.complete_operation(**kwargs)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error

    def _checkpoint_target_root_human_request_session(
        self,
        admission: HarnessAdmission,
        *,
        operation_ref: str,
        native_session_ref: str,
        transport_receipt: dict[str, object] | None = None,
        delivered_scope: dict[str, object] | None = None,
    ) -> HarnessProbeRun | None:
        checkpoint = getattr(
            self._owner,
            "checkpoint_target_root_human_request_session",
            None,
        )
        if not callable(checkpoint):
            return None
        try:
            kwargs: dict[str, object] = {
                "operation_ref": operation_ref,
                "run_ref": admission.run.run_ref,
                "native_session_ref": native_session_ref,
                "transport_receipt": transport_receipt,
            }
            if delivered_scope is not None:
                kwargs["delivered_scope_json"] = canonical_json(delivered_scope)
            record = checkpoint(**kwargs)
        except AgentRuntimeHarnessError as error:
            self._owner.record_operation_failure(operation_ref, error.code,
                durable_outcome="unknown", expected_running_run_ref=admission.run.run_ref)
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            return None
        run = _probe_run_from_owner(record, admission.run.mcp_binding)
        checkpointed = HarnessAdmission(
            run=run,
            connection=admission.connection,
        )
        self._admissions_by_request[record.request_ref] = checkpointed
        self._admissions[record.idempotency_key] = (
            record.request_hash,
            checkpointed,
        )
        reconcile_waiting_responses = getattr(
            self._resident_scope_verifier,
            "recover_root_human_requests",
            None,
        )
        if callable(reconcile_waiting_responses):
            reconcile_waiting_responses()
        return run

    def _target_root_operation_is_suspended(
        self,
        admission: HarnessAdmission,
        *,
        operation_ref: str,
    ) -> bool:
        try:
            record = self._owner.query_run(admission.run.request_ref)
            operation = self._owner.latest_operation(admission.run.run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        return (
            record is not None
            and record.run_ref == admission.run.run_ref
            and record.attempt_ref == admission.run.attempt_ref
            and record.root_session_ref == admission.run.root_session_ref
            and record.fence_ref == admission.run.fence_ref
            and record.status == "suspended"
            and operation is not None
            and operation.operation_ref == operation_ref
            and operation.status == "running"
        )

    def _request_for_run(self, run_ref: str) -> HarnessProbeRequest:
        try:
            value = self._owner.query_request(run_ref)
            record = self._owner.query_run_by_ref(run_ref)
        except AgentRuntimeHarnessError as error:
            raise HarnessAdmissionError(error.code) from error
        if record is None:
            raise HarnessAdmissionError("harness_run_not_found")
        return self._request_from_value(value, record.idempotency_key, record)

    def _request_from_value(
        self,
        value: dict[str, object],
        idempotency_key: str,
        record: AgentRuntimeHarnessRun,
    ) -> HarnessProbeRequest:
        try:
            base = {
                "request_ref": str(value["request_ref"]),
                "harness_family": value["harness_family"],
                "model_ref": str(value["model_ref"]),
                "auth_profile_ref": str(value["auth_profile_ref"]),
                "required_operation_ids": tuple(value["required_operation_ids"]),
                "required_capabilities": tuple(value["required_capabilities"]),
            }
            target_keys = {
                "target_ref",
                "target_run_ref",
                "full_conformance_binding",
                "full_conformance_binding_hash",
                "target_scope_binding_hash",
            }
            present_target_keys = target_keys.intersection(value)
            if present_target_keys:
                if present_target_keys != target_keys:
                    raise HarnessAdmissionError("harness_request_corrupt")
                full_binding = value["full_conformance_binding"]
                if not isinstance(full_binding, dict):
                    raise HarnessAdmissionError("harness_request_corrupt")
                request: HarnessProbeRequest = TargetHarnessRequest(
                    **base,
                    target_ref=str(value["target_ref"]),
                    target_run_ref=str(value["target_run_ref"]),
                    full_conformance_binding=full_binding,
                    full_conformance_binding_hash=str(
                        value["full_conformance_binding_hash"]
                    ),
                    target_scope_binding_hash=str(
                        value["target_scope_binding_hash"]
                    ),
                    provider_operation_timeout_seconds=value.get(
                        "provider_operation_timeout_seconds"
                    ),
                )
            elif "provider_operation_timeout_seconds" in value:
                request = ConformanceHarnessRequest(
                    **base,
                    provider_operation_timeout_seconds=value[
                        "provider_operation_timeout_seconds"
                    ],
                )
            else:
                request = HarnessProbeRequest(**base)
        except (KeyError, TypeError) as error:
            raise HarnessAdmissionError("harness_request_corrupt") from error
        self._validate_request(request, idempotency_key)
        if (
            canonical_hash(value) != record.request_hash
            or request.request_ref != record.request_ref
            or request.harness_family != record.harness_family
            or request.model_ref != record.model_ref
            or request.auth_profile_ref != record.auth_profile_ref
            or (
                isinstance(request, TargetHarnessRequest)
                and request.target_run_ref != record.run_ref
            )
        ):
            raise HarnessAdmissionError("harness_request_corrupt")
        return request


def _merge_capability_profiles(
    previous: dict[str, object] | None,
    current: dict[str, object],
    *,
    operation_ref: str,
    resumed: bool,
    allow_unprofiled_resume: bool = False,
    expected_native_session_ref: str | None = None,
    verify_transport_receipt: Callable[[str, object], dict[str, object]] | None = None,
) -> dict[str, object]:
    current_capabilities = current.get("capabilities")
    if not isinstance(current_capabilities, dict):
        raise HarnessAdmissionError("harness_profile_invalid")
    if previous is None:
        if resumed and not allow_unprofiled_resume:
            raise HarnessAdmissionError("native_session_resume_unavailable")
        return current

    if previous.get("schema_ref") == "meta-research/harness-failed-transport-profile/v1":
        return _first_profile_after_failed_turn(
            previous, current, operation_ref=operation_ref, resumed=resumed,
            expected_native_session_ref=expected_native_session_ref,
            verify_transport_receipt=verify_transport_receipt,
        )

    for identity_field in (
        "schema_ref",
        "harness_family",
        "native_session_ref",
        "run_ref",
        "attempt_ref",
        "attempt_generation",
        "root_session_ref",
        "fence_ref",
    ):
        if previous.get(identity_field) != current.get(identity_field):
            raise HarnessAdmissionError("harness_profile_identity_conflict")
    previous_capabilities = previous.get("capabilities")
    if not isinstance(previous_capabilities, dict):
        raise HarnessAdmissionError("harness_profile_corrupt")

    merged_capabilities: dict[str, object] = {}
    for capability in sorted(
        set(previous_capabilities) | set(current_capabilities)
    ):
        before = previous_capabilities.get(capability)
        after = current_capabilities.get(capability)
        if not isinstance(before, dict) or not isinstance(after, dict):
            raise HarnessAdmissionError("harness_profile_invalid")
        evidence_refs = list(
            dict.fromkeys(
                [
                    item
                    for entry in (before, after)
                    for item in entry.get("evidence_refs", [])
                    if isinstance(item, str)
                ]
            )
        )
        if before.get("status") == "available" or after.get("status") == "available":
            merged_capabilities[capability] = {
                "status": "available",
                "evidence_refs": evidence_refs,
            }
        else:
            reason = after.get("reason", before.get("reason"))
            merged_capabilities[capability] = {
                "status": "capability_unavailable",
                "reason": (
                    reason
                    if isinstance(reason, dict)
                    else {"code": "probe_evidence_missing"}
                ),
                "evidence_refs": evidence_refs,
            }

    if resumed:
        continuation_refs: list[str] = []
        for capability in ("native_session", "stream"):
            entry = current_capabilities.get(capability)
            if isinstance(entry, dict) and entry.get("status") == "available":
                continuation_refs.extend(
                    item
                    for item in entry.get("evidence_refs", [])
                    if isinstance(item, str)
                )
        if not continuation_refs:
            raise HarnessAdmissionError("native_session_resume_unavailable")
        merged_capabilities["resume"] = {
            "status": "available",
            "evidence_refs": list(dict.fromkeys(continuation_refs)),
        }

    previous_operation_refs = previous.get("provider_operation_refs")
    if not isinstance(previous_operation_refs, list) or not all(
        isinstance(item, str) for item in previous_operation_refs
    ):
        raise HarnessAdmissionError("harness_profile_corrupt")
    previous_transport_receipts = previous.get("provider_transport_receipts")
    current_transport_receipts = current.get("provider_transport_receipts")
    if not isinstance(previous_transport_receipts, list) or not isinstance(
        current_transport_receipts, list
    ):
        raise HarnessAdmissionError("harness_profile_corrupt")
    previous_subagent_evidence = previous.get("subagent_evidence", [])
    current_subagent_evidence = current.get("subagent_evidence", [])
    if not isinstance(previous_subagent_evidence, list) or not isinstance(
        current_subagent_evidence, list
    ):
        raise HarnessAdmissionError("harness_profile_corrupt")
    return {
        **current,
        "capabilities": merged_capabilities,
        "provider_operation_ref": operation_ref,
        "provider_operation_refs": list(
            dict.fromkeys([*previous_operation_refs, operation_ref])
        ),
        "provider_transport_receipts": [
            *previous_transport_receipts,
            *current_transport_receipts,
        ],
        **({"provider_preparation_failures": previous["provider_preparation_failures"]}
           if "provider_preparation_failures" in previous else {}),
        "subagent_evidence": [
            *previous_subagent_evidence,
            *current_subagent_evidence,
        ],
    }


def _first_profile_after_failed_turn(
    previous: dict[str, object], current: dict[str, object], *,
    operation_ref: str, resumed: bool, expected_native_session_ref: str | None,
    verify_transport_receipt: Callable[[str, object], dict[str, object]] | None,
) -> dict[str, object]:
    if (
        set(previous) not in ({"schema_ref", "harness_family", "run_ref", "provider_transport_receipts"}, {"schema_ref", "harness_family", "run_ref", "provider_transport_receipts", "provider_preparation_failures"})
        or (resumed and not expected_native_session_ref)
        or current.get("schema_ref") != "meta-research/harness-capability-profile/v1"
        or (resumed and current.get("native_session_ref") != expected_native_session_ref)
        or previous.get("harness_family") not in {"codex", "claude"}
        or previous.get("harness_family") != current.get("harness_family")
        or not isinstance(current.get("run_ref"), str)
        or previous.get("run_ref") != current.get("run_ref")
        or current.get("provider_operation_ref") != operation_ref
    ):
        raise HarnessAdmissionError("harness_profile_identity_conflict")
    capabilities = current.get("capabilities")
    continuation = [capabilities.get(name) for name in ("native_session", "stream")]
    continuation_refs = list(dict.fromkeys(ref
        for item in continuation if isinstance(item, dict) and item.get("status") == "available"
        for ref in item.get("evidence_refs", []) if isinstance(ref, str) and ref))
    if resumed and not continuation_refs:
        raise HarnessAdmissionError("native_session_resume_unavailable")
    history = previous.get("provider_transport_receipts")
    incoming = current.get("provider_transport_receipts")
    prefix = str(current["run_ref"]) + ":harness_turn:"
    generation = operation_ref.removeprefix(prefix)
    if (not operation_ref.startswith(prefix) or not generation.isdigit() or int(generation) < 2
            or not isinstance(history, list)
            or not isinstance(incoming, list) or len(incoming) != 1):
        raise HarnessAdmissionError("harness_profile_corrupt")
    if verify_transport_receipt is None:
        raise HarnessAdmissionError("target_raw_output_unavailable")
    seen = set()
    for index, row in enumerate([*history, *incoming]):
        if not isinstance(row, dict):
            raise HarnessAdmissionError("harness_profile_corrupt")
        ref = row.get("provider_operation_ref")
        prior = index < len(history)
        suffix = ref.removeprefix(prefix) if isinstance(ref, str) else ""
        if (not isinstance(ref, str) or not ref.startswith(prefix) or not suffix.isdigit()
                or ref in seen or (prior and not 0 < int(suffix) < int(generation))
                or (not prior and ref != operation_ref)
                or (not prior and row.get("termination_reason") != "completed")
                or (not prior and row.get("provider_returncode") != 0)):
            raise HarnessAdmissionError("harness_profile_corrupt")
        seen.add(ref)
        receipt = {key: value for key, value in row.items() if key != "provider_operation_ref"}
        try:
            verified = verify_transport_receipt(ref, receipt)
        except (TargetRawOutputUnavailable, OSError) as cause:
            raise HarnessAdmissionError("harness_profile_transport_unverified") from cause
        if verified != receipt:
            raise HarnessAdmissionError("harness_profile_transport_unverified")
    preparation = previous.get("provider_preparation_failures", [])
    if not isinstance(preparation, list):
        raise HarnessAdmissionError("harness_profile_corrupt")
    for fact in preparation:
        if (not isinstance(fact, dict) or fact.get("run_ref") != current["run_ref"]
                or not isinstance(fact.get("provider_operation_ref"), str)
                or not fact["provider_operation_ref"].startswith(prefix)):
            raise HarnessAdmissionError("harness_profile_corrupt")
    return {**current, "provider_transport_receipts": [*history, *incoming],
            **({"provider_preparation_failures": preparation} if preparation else {}),
            "capabilities": {**capabilities, **({"resume": {
                "status": "available", "evidence_refs": continuation_refs,
            }} if resumed else {})}}


def _probe_run_from_owner(
    record: AgentRuntimeHarnessRun,
    mcp_binding: ResidentMcpBinding,
) -> HarnessProbeRun:
    if record.harness_family not in {"codex", "claude"}:
        raise HarnessAdmissionError("harness_request_corrupt")
    return HarnessProbeRun(
        request_ref=record.request_ref,
        run_ref=record.run_ref,
        attempt_ref=record.attempt_ref,
        attempt_generation=record.attempt_generation,
        root_session_ref=record.root_session_ref,
        native_session_ref=record.native_session_ref,
        fence_ref=record.fence_ref,
        harness_family=record.harness_family,
        model_ref=record.model_ref,
        auth_profile_ref=record.auth_profile_ref,
        capability_binding_hash=record.capability_binding_hash,
        mcp_binding=mcp_binding,
        status=record.status,
    )


def _same_harness_identity(
    projected: HarnessProbeRun,
    owner: AgentRuntimeHarnessRun,
) -> bool:
    return (
        projected.request_ref,
        projected.run_ref,
        projected.attempt_ref,
        projected.attempt_generation,
        projected.root_session_ref,
        projected.native_session_ref,
        projected.fence_ref,
    ) == (
        owner.request_ref,
        owner.run_ref,
        owner.attempt_ref,
        owner.attempt_generation,
        owner.root_session_ref,
        owner.native_session_ref,
        owner.fence_ref,
    )


def _turn_invocation_material(
    admission: HarnessAdmission,
    request: HarnessProbeRequest,
    *,
    prompt: str,
    mcp_base_url: str,
    operation_ref: str,
    generation: int,
    resume: bool,
    workspace_ref: str | None,
    guidance_binding: FrozenGuidanceBinding | None = None,
    external_mcp_binding: dict[str, str] | None = None,
    recovery_model_binding: dict[str, object] | None = None,
) -> dict[str, object]:
    material: dict[str, object] = {
        "schema_ref": "meta-research/harness-invocation/v1",
        "operation_ref": operation_ref,
        "generation": generation,
        "resume": resume,
        "run_ref": admission.run.run_ref,
        "attempt_ref": admission.run.attempt_ref,
        "attempt_generation": admission.run.attempt_generation,
        "root_session_ref": admission.run.root_session_ref,
        "fence_ref": admission.run.fence_ref,
        "harness_family": request.harness_family,
        "model_ref": request.model_ref,
        "prompt_hash": canonical_hash(prompt),
        "native_session_ref": admission.run.native_session_ref,
        "mcp_url": (
            mcp_base_url.rstrip("/") + admission.run.mcp_binding.endpoint_ref
        ),
        "capability_binding_hash": admission.run.capability_binding_hash,
        "target_workspace_ref": workspace_ref,
        **({"recovery_model_binding": recovery_model_binding} if recovery_model_binding else {}),
        **({} if external_mcp_binding is None else {"external_mcp": external_mcp_binding}),
        **({} if guidance_binding is None else {"guidance_binding": guidance_binding.as_dict()}),
    }
    if isinstance(request, (ConformanceHarnessRequest, TargetHarnessRequest)):
        material["provider_operation_timeout_seconds"] = (
            request.provider_operation_timeout_seconds
        )
    if isinstance(request, TargetHarnessRequest):
        profile = root_capability_profile("target", request.model_ref)
        try:
            material["multi_agent_enabled"] = profile.multi_agent_enabled
            material["root_capability_profile"] = profile.as_dict()
            material["root_capability_profile_hash"] = profile.digest
        except (OSError, UnicodeError, ModuleNotFoundError) as error:
            raise HarnessAdmissionError("provider_resource_unavailable") from error
    return material


def _channel_scope(
    run: HarnessProbeRun, operation_ids: tuple[str, ...]
) -> dict[str, object]:
    return {
        "run_ref": run.run_ref,
        "attempt_ref": run.attempt_ref,
        "root_session_ref": run.root_session_ref,
        "fence_ref": run.fence_ref,
        "capability_binding_hash": run.capability_binding_hash,
        "operation_ids": list(operation_ids),
    }


def _resident_reconcile_dispatch_allowed(message: object) -> bool:
    if not isinstance(message, dict):
        return False
    method = message.get("method")
    if method in {
        "initialize",
        "notifications/initialized",
        "ping",
        "tools/list",
    }:
        return True
    params = message.get("params")
    if isinstance(params, dict) and params.get("name") == "tools.call":
        arguments = params.get("arguments")
        normalized = normalize_reader_call(arguments) if isinstance(arguments, dict) else None
        if normalized is not None:
            params = {"name": normalized.get("operation_id")}
        elif isinstance(arguments, dict):
            params = {"name": arguments.get("operation_id")}
        else:
            params = None
    return (
        method == "tools/call"
        and isinstance(params, dict)
        and isinstance(params.get("name"), str)
        and params.get("name")
        in {
            "tools.catalog.page",
            "tools.contracts.read",
            "effects.reconcile",
        }
    )


def _token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _loopback_http_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        return (
            parsed.scheme == "http"
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
            and host is not None
            and (host == "localhost" or ipaddress.ip_address(host).is_loopback)
        )
    except ValueError:
        return False


def _target_turn_capabilities(
    phase: TargetTurnPhase, *, resume: bool
) -> tuple[str, ...]:
    if phase == "implementation_review":
        required = (
            "native_session",
            "stream",
            "shell",
            "file_access",
            "semantic_mcp",
            "skill",
            "subagent",
        )
    elif phase == "execution":
        # Retired v1 phase compatibility only. Production Target work uses the
        # single root lifecycle and runs directly in its native Session.
        required = (
            "native_session",
            "stream",
            "semantic_mcp",
        )
    elif phase == "result_review":
        required = (
            "native_session",
            "stream",
            "semantic_mcp",
            "subagent",
        )
    else:
        raise HarnessAdmissionError("target_turn_phase_invalid")
    return (*required, "resume") if resume else required


def _target_root_lifecycle_capabilities(*, resume: bool) -> tuple[str, ...]:
    # Admission has already proved that the configured Harness exposes the
    # complete capability contract.  A root turn is free to choose which of
    # those optional facilities its work actually needs; completion therefore
    # requires only the native streamed workspace execution seam.  In
    # particular, Semantic MCP, Skills, and subagents must not become phase
    # rituals that every implementation/training iteration has to exercise.
    required = (
        "shell",
        "file_access",
        "stream",
        "native_session",
    )
    return (*required, "resume") if resume else required


def _target_root_human_request_continuation_prompt(prompt: str) -> str:
    return prompt.rstrip() + _TARGET_ROOT_HUMAN_REQUEST_CONTINUATION


def _capability_is_available(
    profile: dict[str, object], capability: str
) -> bool:
    root_diagnostics = profile.get("root_capability_diagnostics")
    if isinstance(root_diagnostics, dict):
        availability = root_diagnostics.get("availability")
        if not isinstance(availability, dict):
            return False
        entry = availability.get(capability)
        # Root admission rejects only a real, typed unsupported fact.  Missing
        # turn evidence remains an explicit diagnostic unknown and must not
        # recreate the old ritualized-use gate.
        return isinstance(entry, dict) and entry.get("status") in {
            "available",
            "availability_not_observed",
        }

    # Full Conformance remains a separate diagnostic probe: without a Root
    # effective profile it continues to require its explicit probe evidence.
    capabilities = profile.get("capabilities")
    if not isinstance(capabilities, dict):
        return False
    entry = capabilities.get(capability)
    if not isinstance(entry, dict) or entry.get("status") != "available":
        return False
    evidence_refs = entry.get("evidence_refs")
    return isinstance(evidence_refs, list) and any(
        isinstance(item, str) and bool(item) for item in evidence_refs
    )
