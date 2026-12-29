from __future__ import annotations

from meta_research.runtime_resources import (
    HostResourceProbe, RuntimeResourceReader, SystemHostResourceProbe,
)

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

from sqlalchemy import text

from meta_research.acquisition import (
    AcquisitionProvider,
    NatureDownloaderAdapter,
)
from meta_research.auth import Authentication
from meta_research.acquisition_root import CodexAcquisitionRootAdapter
from meta_research.autonomous_creation import AutonomousCreationService
from meta_research.bundle_stage import BundleStageWorker
from meta_research.bundle_skill import CodexBundleSkillAdapter, BundleSkillProvider
from meta_research.bundle_reuse_owner_proofs import (
    BundleTargetCandidateOwnerProofVerifier,
)
from meta_research.companion import CodexCompanionAdapter
from meta_research.database import Database
from meta_research.deepfetch import (
    CodexDeepFetchAdapter,
    DeepFetchProvider,
    DeepFetchRunRequest,
)
from meta_research.feed import DurableFeed
from meta_research.error_audit import ErrorAuditStore, RestrictedDiagnosticLog
from meta_research.first_question_deepfetch import FirstQuestionDeepFetchWorker
from meta_research.harness import HarnessRuntime
from meta_research.goal_work_reconciler import GoalWorkReconciler
from meta_research.harness_control import DurableHarnessOperationCanceller
from meta_research.harness_adapters import (
    CodexHarnessAdapter,
    HarnessAdapter,
    HarnessSupervisorTransport,
    TARGET_ROOT_DEFAULT_TIMEOUT_SECONDS,
)
from meta_research.idea_skill import CodexIdeaSkillAdapter, IdeaSkillProvider
from meta_research.idea_stage import IdeaStageWorker
from meta_research.manual_creation import (
    create_manual_question_confirmation_verifier,
)
from meta_research.migration import upgrade_database
from meta_research.owners.advancement_engine import (
    AdvancementEngineInterface,
    create_advancement_engine_interface,
    create_advancement_engine_receipt_verifier,
)
from meta_research.owners.agent_runtime import (
    AgentRuntimeInterface,
    create_agent_runtime_interface,
    create_agent_runtime_receipt_verifier,
    create_host_compute_observation_reader,
)
from meta_research.owners.human_collaboration import (
    HumanCollaborationInterface,
    create_bundle_confirmation_verifier,
    create_deepfetch_request_verifier,
    create_human_collaboration_interface,
    create_human_response_verifier,
)
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_graph import (
    ResearchGraphInterface,
    TargetCommitEvidenceAuthority,
    create_research_graph_interface,
    create_research_graph_receipt_verifier,
)
from meta_research.owners.research_memory import (
    ResearchMemoryInterface,
    create_research_memory_interface,
    create_research_memory_receipt_verifier,
)
from meta_research.owners.target_run_runtime import (
    SQLiteTargetRunAgentAuthority,
    SQLiteTargetRunGraphAuthority,
    SQLiteTargetRunMemoryAuthority,
)
from meta_research.owners.target_root_lifecycle import (
    SQLiteTargetRootLifecycleAuthority,
)
from meta_research.paths import DataRoot
from meta_research.plan_skill import CodexPlanSkillAdapter, PlanSkillProvider
from meta_research.plan_stage import PlanStageWorker
from meta_research.power_inhibitors import (
    OperatorAttestedPowerInhibitor,
    ProductionPowerInhibitor,
)
from meta_research.projection import PublicProjection
from meta_research.quest_drafting import (
    HostComputeProbe,
    IntentDraftingProvider,
    NvidiaSmiProbe,
    ProposalDrafter,
    _CancellableProcessRunner,
)
from meta_research.target_commit_evidence import TargetCommitEvidenceCatalog
from meta_research.target_run_finalizer import (
    SQLiteTargetRootCompletionMemoryAuthority,
    TargetRunFinalizer,
)
from meta_research.target_run_runtime import TargetRunRuntime
from meta_research.target_raw_output import TargetRawOutputStore
from meta_research.reasoning_skill import (
    CodexReasoningSkillAdapter,
    ReasoningSkillProvider,
)
from meta_research.reasoning_stage import ReasoningStageWorker
from meta_research.quest_completion import QuestCompletionService
from meta_research.runtime_protection import (
    PowerInhibitor,
    RuntimeBoundaryRecorder,
    RuntimeEventLogger,
    RuntimeProtection,
    TelemetryExporter,
)
from meta_research.root_operation_diagnostics import (
    RootOperationDiagnosticStore,
)
from meta_research.stage_root_observations import (
    StageRawOutputPage,
    StageRootObservationPage,
    StageRootObservationReader,
)
from meta_research.stage_provider_recovery import StoppedStageProviderRecovery
from meta_research.telemetry import (
    OtlpHttpTelemetryExporter,
    validate_otlp_http_endpoint,
)
from meta_research.recorder_sources import RecorderChannels
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from meta_research.root_workspace import RootWorkspaces
from meta_research.external_mcp import ExternalMcpRuntime
from meta_research.execution_engine import (
    ExecutionEngineRuntime,
    execution_engine_for_root,
)
from meta_research.search_sources import SearchSourceRegistry


@dataclass(frozen=True)
class OwnerInterfaces:
    research_graph: ResearchGraphInterface
    advancement_engine: AdvancementEngineInterface
    research_memory: ResearchMemoryInterface
    agent_runtime: AgentRuntimeInterface
    human_collaboration: HumanCollaborationInterface


@dataclass(frozen=True)
class TargetRunAuthorities:
    research_memory: SQLiteTargetRunMemoryAuthority
    research_graph: SQLiteTargetRunGraphAuthority
    agent_runtime: SQLiteTargetRunAgentAuthority


class _DeepFetchRequestVerifierRouter:
    """Late-bound issuer router used while AR is composed before AE."""

    def __init__(self, human_verifier: object) -> None:
        self._human_verifier = human_verifier
        self._advancement_engine: AdvancementEngineInterface | None = None

    def bind_advancement_engine(
        self, advancement_engine: AdvancementEngineInterface
    ) -> None:
        self._advancement_engine = advancement_engine

    def query_deepfetch_acquisition_binding(
        self, request_ref: str
    ) -> dict[str, str] | None:
        query = getattr(
            self._human_verifier,
            "query_deepfetch_acquisition_binding",
        )
        binding = query(request_ref)
        if binding is not None or self._advancement_engine is None:
            return cast(dict[str, str] | None, binding)
        request = self._advancement_engine.query_autonomous_deepfetch_request_by_ref(request_ref)
        if request is None:
            return None
        return {
            "initialization_id": request.initialization_id,
            "acquisition_session_ref": request.acquisition_session_ref,
            "acquisition_config_hash": request.acquisition_config_hash,
            "acquisition_runtime_binding_hash": request.acquisition_runtime_binding_hash,
        }

    def query_autonomous_deepfetch_request_by_ref(self, request_ref: str):
        if self._advancement_engine is None:
            raise RuntimeError("autonomous deepfetch verifier is not bound")
        return self._advancement_engine.query_autonomous_deepfetch_request_by_ref(request_ref)

    def query_autonomous_deepfetch_request_state(
        self, request_ref: str
    ) -> dict[str, object] | None:
        if self._advancement_engine is None:
            raise RuntimeError("autonomous deepfetch verifier is not bound")
        return self._advancement_engine.query_autonomous_deepfetch_request_state(
            request_ref
        )

    def verify_deepfetch_run_request(self, **values: object) -> None:
        if values.get("creation_context_kind") == "autonomous_question_creation":
            if self._advancement_engine is None:
                raise RuntimeError("autonomous deepfetch verifier is not bound")
            self._advancement_engine.verify_autonomous_deepfetch_run_request(
                **values
            )
            return
        verify = getattr(self._human_verifier, "verify_deepfetch_run_request")
        verify(**values)


class _DeepFetchRequestAuthorityRouter:
    def __init__(
        self,
        human_collaboration: HumanCollaborationInterface,
        advancement_engine: AdvancementEngineInterface,
    ) -> None:
        self._human_collaboration = human_collaboration
        self._advancement_engine = advancement_engine

    def prepare_deepfetch_creation_basis(self, request):
        return self._human_collaboration.prepare_deepfetch_creation_basis(request)

    def query_autonomous_deepfetch_request_state(
        self, request_ref: str
    ) -> dict[str, object] | None:
        return self._advancement_engine.query_autonomous_deepfetch_request_state(
            request_ref
        )

    def query_next_deepfetch_request(
        self, excluded_request_refs: tuple[str, ...] = ()
    ) -> DeepFetchRunRequest | None:
        request = self._human_collaboration.query_next_deepfetch_request(
            excluded_request_refs
        )
        if request is not None:
            return request
        return self._advancement_engine.query_next_autonomous_deepfetch_request(
            excluded_request_refs
        )

    def record_deepfetch_succeeded(
        self, request_ref: str, run_ref: str, snapshot: object
    ) -> None:
        if (
            getattr(snapshot, "creation_context_kind", None)
            == "autonomous_question_creation"
        ):
            self._advancement_engine.record_autonomous_deepfetch_succeeded(
                request_ref=request_ref,
                run_ref=run_ref,
                snapshot=snapshot,
            )
            return
        self._human_collaboration.record_deepfetch_succeeded(
            request_ref, run_ref, snapshot  # type: ignore[arg-type]
        )

    def record_deepfetch_failed(
        self,
        request_ref: str,
        failure_code: str,
        run_ref: str | None = None,
        *,
        expected_scope_hash: str | None = None,
    ) -> None:
        autonomous = (
            self._advancement_engine.query_autonomous_deepfetch_request_by_ref(
                request_ref
            )
        )
        if autonomous is not None:
            self._advancement_engine.record_autonomous_deepfetch_failed(
                request_ref=request_ref,
                failure_code=failure_code,
                run_ref=run_ref,
            )
            return
        self._human_collaboration.record_deepfetch_failed(
            request_ref, failure_code, run_ref, expected_scope_hash=expected_scope_hash
        )


@dataclass
class ProductionRuntime:
    data_root: DataRoot
    owners: OwnerInterfaces
    authentication: Authentication
    feed: DurableFeed
    projection: PublicProjection
    idea_stage: IdeaStageWorker
    plan_stage: PlanStageWorker
    bundle_stage: BundleStageWorker
    reasoning_stage: ReasoningStageWorker
    autonomous_creation: AutonomousCreationService
    quest_completion: QuestCompletionService
    deepfetch: FirstQuestionDeepFetchWorker
    harnesses: HarnessRuntime
    recorder_channels: RecorderChannels
    external_mcp: ExternalMcpRuntime
    search_sources: SearchSourceRegistry
    root_workspaces: RootWorkspaces
    target_run_authorities: TargetRunAuthorities
    target_run_runtime: TargetRunRuntime
    target_root_lifecycle: SQLiteTargetRootLifecycleAuthority
    goal_work_reconciler: GoalWorkReconciler
    target_run_finalizer: TargetRunFinalizer
    target_root_readiness: dict[str, object]
    execution_engine: ExecutionEngineRuntime
    runtime_protection: RuntimeProtection
    root_operation_diagnostics: RootOperationDiagnosticStore
    stage_root_observations: StageRootObservationReader
    _database: Database
    _telemetry_exporter_factory: Callable[[str], TelemetryExporter]
    _provider_lifecycles: tuple[object, ...] = ()
    _resident_mcp_providers: tuple[object, ...] = ()
    _stop_requested: bool = False
    timeline_summaries: object | None = None
    resources: RuntimeResourceReader | None = None

    def configure_resident_mcp_endpoint(self, base_url: str) -> None:
        self.external_mcp.configure_endpoint(base_url)
        self.recorder_channels.url = base_url.rstrip("/") + "/mcp"
        self.root_workspaces.configure_creation_endpoint(base_url)
        for provider in self._resident_mcp_providers:
            configure = getattr(
                provider, "configure_resident_mcp_endpoint", None
            )
            if callable(configure):
                configure(base_url)

    def request_stop(self) -> None:
        if self._stop_requested:
            return
        self._stop_requested = True
        self.runtime_protection.interrupt_active(
            interruption_kind="daemon",
            reason_code="daemon_shutdown_requested",
        )
        for lifecycle in self._provider_lifecycles:
            request_stop = getattr(lifecycle, "request_stop", None)
            if callable(request_stop):
                request_stop()

    def query_target_root_readiness(self) -> dict[str, object]:
        return dict(self.target_root_readiness)

    def query_runtime_observability(self) -> dict[str, object]:
        return self.runtime_protection.query_evidence()

    def query_stage_root_observations(
        self,
        run_ref: str,
        *,
        after_cursor: str | None = None,
        limit: int = 128,
    ) -> StageRootObservationPage:
        """Read only the current Stage root's redacted observer projection."""

        return self.stage_root_observations.query(
            run_ref,
            after_cursor=after_cursor,
            limit=limit,
        )

    def query_stage_raw_output(
        self,
        run_ref: str,
        *,
        after: int = 0,
        limit: int = 64 * 1024,
        phase: str | None = None,
    ) -> StageRawOutputPage:
        """Read exact private stdout for the current Stage provider unit."""

        reader = self.stage_root_observations
        if phase is not None:
            reader = StageRootObservationReader(
                self.data_root.root,
                scope_lookup=lambda ref: self.owners.agent_runtime.query_stage_root_observation_scope(
                    ref, phase=phase
                ),
            )
        return reader.query_raw(
            run_ref,
            after=after,
            limit=limit,
        )

    def validate_telemetry_authorization_request(
        self,
        *,
        scope_ref: str,
        capability: str,
        decision: str,
        scope: dict[str, object],
        confirmation_receipt_ref: str,
    ) -> None:
        """Validate an exact OTel command before moving the HC authority head."""

        self._validate_telemetry_authorization_scope(
            scope_ref=scope_ref,
            capability=capability,
            decision=decision,
            scope=scope,
        )
        projection = self.owners.human_collaboration.query_collaboration_projection(
            ("runtime:telemetry",)
        )
        current = [
            authorization
            for authorization in projection["authorizations"]
            if authorization.get("authorization_kind") == "capability"
            and authorization.get("capability") == "opentelemetry_export"
            and authorization.get("scope_ref") == "runtime:telemetry"
            and authorization.get("is_current") is not False
        ]
        if len(current) > 1:
            raise OwnerConflict("telemetry_authorization_head_invalid")
        if current and (
            current[0].get("confirmation_receipt_ref")
            == confirmation_receipt_ref
            and current[0].get("decision") == decision
            and isinstance(current[0].get("requirement"), dict)
            and cast(dict[str, object], current[0]["requirement"]).get("scope")
            == scope
        ):
            # Exact HTTP/idempotency replay of the already-applied command.
            return

        telemetry = self.runtime_protection.query_evidence()["telemetry"]
        if not isinstance(telemetry, dict):
            raise OwnerConflict("telemetry_authorization_state_invalid")
        mode = telemetry.get("mode")
        if decision == "granted" and mode in {"active", "revocation_pending"}:
            raise OwnerConflict(
                "telemetry_revocation_pending"
                if mode == "revocation_pending"
                else "telemetry_revoke_required"
            )
        if decision == "revoked" and mode == "revocation_pending":
            raise OwnerConflict("telemetry_revocation_pending")

    @staticmethod
    def _validate_telemetry_authorization_scope(
        *,
        scope_ref: str,
        capability: str,
        decision: str,
        scope: dict[str, object],
    ) -> None:
        """Validate the installed product's exact, non-secret OTel scope."""

        if (
            scope_ref != "runtime:telemetry"
            or capability != "opentelemetry_export"
            or decision not in {"granted", "revoked"}
            or set(scope)
            != {"schema_ref", "provider", "endpoint", "credential_ref"}
            or scope.get("schema_ref")
            != "meta-research/opentelemetry-export-scope/v1"
            or scope.get("provider") != "otlp_http"
            or scope.get("credential_ref") is not None
            or not isinstance(scope.get("endpoint"), str)
        ):
            raise OwnerConflict("telemetry_authorization_scope_invalid")
        try:
            validate_otlp_http_endpoint(cast(str, scope["endpoint"]))
        except ValueError as error:
            raise OwnerConflict("telemetry_authorization_scope_invalid") from error

    def apply_telemetry_authorization(
        self, authorization: dict[str, object]
    ) -> None:
        """Apply only a current Human Collaboration authorization receipt."""

        capability = authorization.get("capability")
        decision = authorization.get("decision")
        requirement = authorization.get("requirement")
        receipt_ref = authorization.get("receipt_ref")
        if (
            authorization.get("authorization_kind") != "capability"
            or not isinstance(requirement, dict)
            or not isinstance(receipt_ref, str)
            or not isinstance(capability, str)
            or not isinstance(decision, str)
            or authorization.get("scope_ref") != "runtime:telemetry"
            or authorization.get("is_current") is False
        ):
            raise OwnerConflict("telemetry_authorization_receipt_invalid")
        scope = requirement.get("scope")
        if not isinstance(scope, dict):
            raise OwnerConflict("telemetry_authorization_receipt_invalid")
        self._validate_telemetry_authorization_scope(
            scope_ref="runtime:telemetry",
            capability=capability,
            decision=decision,
            scope=scope,
        )
        self.owners.human_collaboration.verify_capability_authorization(
            requirement=requirement,
            receipt_ref=receipt_ref,
            _expected_decision=decision,
        )
        if decision == "granted":
            exporter = self._telemetry_exporter_factory(cast(str, scope["endpoint"]))
            self.runtime_protection.enable_telemetry(
                exporter,
                authorization_ref=receipt_ref,
            )
            return
        self.runtime_protection.revoke_telemetry(
            authorization_ref=receipt_ref,
        )

    def reconcile_telemetry_authorization(self) -> None:
        """Restore a current explicit grant after a daemon incarnation change."""

        projection = self.owners.human_collaboration.query_collaboration_projection(
            ("runtime:telemetry",)
        )
        authorizations = [
            authorization
            for authorization in projection["authorizations"]
            if authorization.get("authorization_kind") == "capability"
            and authorization.get("capability") == "opentelemetry_export"
            and authorization.get("scope_ref") == "runtime:telemetry"
            and authorization.get("is_current") is not False
        ]
        if len(authorizations) > 1:
            raise OwnerConflict("telemetry_authorization_head_invalid")
        if authorizations:
            self.apply_telemetry_authorization(authorizations[0])

    def close(self) -> None:
        try:
            self.owners.advancement_engine.stop_research_time_service()
            self.request_stop()
        finally:
            try:
                self.external_mcp.close()
                self.runtime_protection.close()
            finally:
                self.root_workspaces.server_files.close()
                self._database.close()


def _configured_power_inhibitor(data_root: DataRoot) -> PowerInhibitor:
    if os.environ.get("META_RESEARCH_ASSUME_ALWAYS_ON") == "1":
        return OperatorAttestedPowerInhibitor()
    return ProductionPowerInhibitor(data_root.run / "power-inhibitor")


def build_production_runtime(
    data_root: DataRoot,
    *,
    proposal_drafter: ProposalDrafter | None = None,
    intent_drafting_provider: IntentDraftingProvider | None = None,
    host_compute_probe: HostComputeProbe | None = None,
    host_resource_probe: HostResourceProbe | None = None,
    idea_skill_provider: IdeaSkillProvider | None = None,
    plan_skill_provider: PlanSkillProvider | None = None,
    bundle_skill_provider: BundleSkillProvider | None = None,
    reasoning_skill_provider: ReasoningSkillProvider | None = None,
    target_commit_evidence_authority: TargetCommitEvidenceAuthority | None = None,
    deepfetch_provider: DeepFetchProvider | None = None,
    acquisition_provider: AcquisitionProvider | None = None,
    harness_adapters: tuple[HarnessAdapter, ...] | None = None,
    execution_engine: ExecutionEngineRuntime | None = None,
    target_root_timeout_seconds: float | None = (
        TARGET_ROOT_DEFAULT_TIMEOUT_SECONDS
    ),
    power_inhibitor: PowerInhibitor | None = None,
    startup_power_probe: bool | None = None,
    startup_harness_diagnostics: bool = True,
    telemetry_exporter_factory: Callable[[str], TelemetryExporter] | None = None,
) -> ProductionRuntime:
    codex_executable = str(data_root.deployment_codex_cli_executable())
    upgrade_database(data_root.database)
    database = Database(data_root.database)
    feed = DurableFeed(database)
    feed.ensure_initialized()
    error_audit_store = ErrorAuditStore(database, feed)
    diagnostic_log = RestrictedDiagnosticLog(data_root.daemon_log.parent / "diagnostics.jsonl")
    runtime_protection = RuntimeProtection(
        database=database,
        feed=feed,
        inhibitor=(
            power_inhibitor
            if power_inhibitor is not None
            else _configured_power_inhibitor(data_root)
        ),
        event_logger=RuntimeEventLogger(data_root.daemon_log),
        startup_probe=(
            power_inhibitor is None
            if startup_power_probe is None
            else startup_power_probe
        ),
    )
    root_operation_diagnostics = RootOperationDiagnosticStore(
        data_root.root / "root-operation-diagnostics"
    )
    with database.read() as connection:
        daemon_incarnation_ref = str(
            connection.execute(
                text(
                    "SELECT incarnation_ref FROM ar_runtime_instances WHERE "
                    "status = 'active' ORDER BY started_at DESC LIMIT 1"
                )
            ).scalar_one()
        )
    codex_provider_runner = _CancellableProcessRunner(
        protected_environment=data_root.codex_environment
    )
    companion_adapter = (
        CodexCompanionAdapter(
            data_root.root / "companion-provider",
            executable=codex_executable,
            process_runner=codex_provider_runner,
        )
        if proposal_drafter is None or intent_drafting_provider is None
        else None
    )
    proposal_drafter = proposal_drafter or companion_adapter
    intent_drafting_provider = intent_drafting_provider or companion_adapter
    assert proposal_drafter is not None
    assert intent_drafting_provider is not None
    host_compute_probe = host_compute_probe or NvidiaSmiProbe()
    idea_skill_provider = idea_skill_provider or CodexIdeaSkillAdapter(
        data_root.root / "idea-skill-provider",
        executable=codex_executable,
        process_runner=codex_provider_runner,
    )
    plan_skill_provider = plan_skill_provider or CodexPlanSkillAdapter(
        data_root.root / "plan-skill-provider",
        executable=codex_executable,
        process_runner=codex_provider_runner,
    )
    bundle_skill_provider = bundle_skill_provider or CodexBundleSkillAdapter(
        data_root.root / "bundle-skill-provider",
        executable=codex_executable,
        process_runner=codex_provider_runner,
    )
    reasoning_skill_provider = (
        reasoning_skill_provider
        or CodexReasoningSkillAdapter(
            data_root.root / "reasoning-skill-provider",
            executable=codex_executable,
            process_runner=codex_provider_runner,
        )
    )
    acquisition_provider = acquisition_provider or CodexAcquisitionRootAdapter(
        data_root.root / "acquisition-root-provider",
        NatureDownloaderAdapter(),
        executable=codex_executable,
        process_runner=codex_provider_runner,
    )

    host_compute_reader = create_host_compute_observation_reader(database)
    human_response_verifier = create_human_response_verifier(database)
    confirmation_verifier = create_bundle_confirmation_verifier(
        database=database,
        agent_runtime=host_compute_reader,
    )
    stage_request_receipts = create_advancement_engine_receipt_verifier(
        database=database
    )
    deepfetch_request_receipts = _DeepFetchRequestVerifierRouter(
        create_deepfetch_request_verifier(database=database)
    )
    attempt_receipts = create_agent_runtime_receipt_verifier(
        database=database,
        stage_request_verifier=stage_request_receipts,
    )
    research_memory_receipts = create_research_memory_receipt_verifier(
        database=database,
        object_store=data_root.objects,
        execution_verifier=attempt_receipts,
        stage_request_verifier=stage_request_receipts,
        content_views_root=data_root.content_views,
    )
    manual_question_confirmations = create_manual_question_confirmation_verifier(
        database
    )
    research_graph_receipts = create_research_graph_receipt_verifier(
        database=database,
        confirmation_verifier=confirmation_verifier,
        content_verifier=research_memory_receipts,
        asset_verifier=research_memory_receipts,
        idea_content_verifier=research_memory_receipts,
        execution_verifier=attempt_receipts,
        stage_request_verifier=stage_request_receipts,
        manual_confirmation_verifier=manual_question_confirmations,
        plan_content_verifier=research_memory_receipts,
        reasoning_content_verifier=research_memory_receipts,
    )
    attempt_receipts.bind_bundle_report_evidence_verifier(
        research_graph_receipts
    )
    human_response_verifier.bind_quest_receipt_verifier(research_graph_receipts)
    agent_runtime = create_agent_runtime_interface(
        database=database,
        feed=feed,
        host_compute_probe=host_compute_probe,
        stage_request_verifier=stage_request_receipts,
        outcome_verifier=research_graph_receipts,
        formal_plan_verifier=research_graph_receipts,
        target_graph_verifier=research_graph_receipts,
        deepfetch_request_verifier=deepfetch_request_receipts,
        acquisition_private_root=data_root.run / "acquisition-sessions",
        human_response_verifier=human_response_verifier,
        bundle_report_evidence_verifier=research_graph_receipts,
        reasoning_outcome_verifier=research_graph_receipts,
        runtime_protection=runtime_protection,
        receipt_verifier=attempt_receipts,
    )
    deepfetch_provider = deepfetch_provider or CodexDeepFetchAdapter(
        data_root.root / "deepfetch-provider",
        executable=codex_executable,
        process_runner=codex_provider_runner,
    )
    diagnostic_bound_providers: list[object] = []
    for provider in (
        proposal_drafter,
        intent_drafting_provider,
        idea_skill_provider,
        plan_skill_provider,
        bundle_skill_provider,
        reasoning_skill_provider,
        deepfetch_provider,
        acquisition_provider,
    ):
        if any(provider is bound for bound in diagnostic_bound_providers):
            continue
        bind_diagnostics = getattr(
            provider, "bind_root_operation_diagnostics_recorder", None
        )
        if callable(bind_diagnostics):
            bind_diagnostics(root_operation_diagnostics)
            diagnostic_bound_providers.append(provider)
    agent_runtime.bind_provider_quiescence_driver(
        idea_skill_provider,
        unit_kinds=("idea_primary",),
    )
    agent_runtime.bind_provider_quiescence_driver(
        plan_skill_provider,
        unit_kinds=("plan_primary",),
    )
    agent_runtime.bind_provider_quiescence_driver(
        bundle_skill_provider,
        unit_kinds=("bundle_primary", "bundle_review"),
    )
    agent_runtime.bind_provider_quiescence_driver(
        reasoning_skill_provider,
        unit_kinds=("reasoning_primary", "reasoning_review"),
    )
    agent_runtime.bind_provider_quiescence_driver(
        deepfetch_provider,
        unit_kinds=("deepfetch",),
    )
    resolved_execution_engine = execution_engine or execution_engine_for_root(data_root)
    research_graph = create_research_graph_interface(
        database=database,
        feed=feed,
        confirmation_verifier=confirmation_verifier,
        content_verifier=research_memory_receipts,
        asset_verifier=research_memory_receipts,
        receipt_verifier=research_graph_receipts,
        idea_content_verifier=research_memory_receipts,
        execution_verifier=attempt_receipts,
        stage_request_verifier=stage_request_receipts,
        manual_confirmation_verifier=manual_question_confirmations,
        human_response_verifier=human_response_verifier,
        plan_content_verifier=research_memory_receipts,
        runtime_control_verifier=attempt_receipts,
        reasoning_content_verifier=research_memory_receipts,
        execution_engine=resolved_execution_engine,
        workspace=data_root.root,
    )
    research_memory = create_research_memory_interface(
        database=database,
        object_store=data_root.objects,
        feed=feed,
        confirmation_verifier=confirmation_verifier,
        quest_verifier=research_graph_receipts,
        receipt_verifier=research_memory_receipts,
        execution_verifier=attempt_receipts,
        reference_reader=research_graph,
        manual_confirmation_verifier=manual_question_confirmations,
        human_response_verifier=human_response_verifier,
        stage_request_verifier=stage_request_receipts,
        content_views_root=data_root.content_views,
    )
    research_graph.bind_literature_source_reader(research_memory)
    target_run_memory = SQLiteTargetRunMemoryAuthority(
        database,
        feed,
        research_memory,
    )
    target_run_graph = SQLiteTargetRunGraphAuthority(
        database,
        feed,
        research_graph_receipts,
        target_run_memory,
        research_graph,
        agent_runtime,
    )
    target_run_memory.bind_implementation_bundle_revision_verifier(
        target_run_graph
    )
    research_graph_receipts.bind_target_input_asset_proof_reader(
        target_run_graph
    )
    research_graph.bind_target_formal_plan_projection_verifier(
        target_run_graph
    )
    research_graph.bind_target_candidate_proof_verifier(
        BundleTargetCandidateOwnerProofVerifier(
            research_memory,
            research_graph,
        )
    )
    resolved_target_commit_evidence_authority = (
        target_commit_evidence_authority
        or TargetCommitEvidenceCatalog(research_graph, research_memory)
    )
    research_graph_receipts.bind_target_commit_evidence_authority(
        resolved_target_commit_evidence_authority
    )
    research_memory_receipts.bind_plan_evidence_reuse_verifier(
        research_graph_receipts
    )
    manual_question_confirmations.bind_research_memory_verifier(research_memory)
    agent_runtime.bind_research_material_resolver(research_memory)
    confirmation_verifier.bind_literature_snapshot_verifier(research_memory)
    advancement_engine = create_advancement_engine_interface(
        database=database,
        feed=feed,
        quest_verifier=research_graph_receipts,
        question_verifier=research_graph_receipts,
        accepted_question_verifier=research_graph_receipts,
        evidence_verifier=research_graph_receipts,
        run_completion_verifier=attempt_receipts,
        outcome_verifier=research_graph_receipts,
        formal_plan_verifier=research_graph_receipts,
        accepted_formal_plan_verifier=research_graph_receipts,
        target_graph_verifier=research_graph_receipts,
        target_commit_verifier=research_graph_receipts,
        literature_snapshot_verifier=research_memory,
        human_response_verifier=human_response_verifier,
        runtime_control_verifier=attempt_receipts,
        question_control_verifier=research_graph_receipts,
        stage_disposition_basis_verifier=research_graph_receipts,
        current_question_verifier=research_graph_receipts,
        bundle_report_verifier=attempt_receipts,
        bundle_report_evidence_verifier=research_graph_receipts,
        reasoning_outcome_verifier=research_graph_receipts,
        question_literature_revision_verifier=research_memory_receipts,
    )
    deepfetch_request_receipts.bind_advancement_engine(advancement_engine)
    bind_dispatch_verifier = getattr(
        research_graph, "bind_autonomous_question_dispatch_verifier", None
    )
    if callable(bind_dispatch_verifier):
        bind_dispatch_verifier(advancement_engine)
    agent_runtime.bind_bundle_report_disposition_verifier(advancement_engine)
    human_collaboration = create_human_collaboration_interface(
        database=database,
        feed=feed,
        research_graph=research_graph,
        research_memory=research_memory,
        advancement_engine=advancement_engine,
        agent_runtime=agent_runtime,
        proposal_drafter=proposal_drafter,
        intent_drafting_provider=intent_drafting_provider,
        acquisition_provider=acquisition_provider,
        runtime_protection=runtime_protection,
    )
    target_run_graph.bind_human_collaboration(human_collaboration)
    owners = OwnerInterfaces(
        research_graph=research_graph,
        advancement_engine=advancement_engine,
        research_memory=research_memory,
        agent_runtime=agent_runtime,
        human_collaboration=human_collaboration,
    )
    stage_root_observations = StageRootObservationReader(
        data_root.root,
        scope_lookup=owners.agent_runtime.query_stage_root_observation_scope,
    )
    if (isinstance(plan_skill_provider, CodexPlanSkillAdapter)
            or isinstance(reasoning_skill_provider, CodexReasoningSkillAdapter)
            or isinstance(bundle_skill_provider, CodexBundleSkillAdapter)):
        stopped_recovery = StoppedStageProviderRecovery(stage_root_observations)
        agent_runtime.bind_operator_stop_reader(
            stopped_recovery.read_for_operator_resume,
            settlement_reader=stopped_recovery.read_for_operator_settlement,
        )
    autonomous_creation = AutonomousCreationService(
        human_collaboration,
        advancement_engine,
        agent_runtime,
        research_memory,
        research_graph,
        acquisition_provider,
        database=database,
        workspace=data_root.root,
    )
    quest_completion = QuestCompletionService(
        human_collaboration,
        research_graph,
        advancement_engine,
    )
    target_run_agent = SQLiteTargetRunAgentAuthority(
        database,
        feed,
        owners.agent_runtime.harness_runs,
        target_run_graph,
        target_run_memory,
        research_graph,
        agent_runtime,
        workspace_root=data_root.run / "target-workspaces",
    )
    research_graph.bind_quest_goal_custody_verifiers(
        research_memory=research_memory,
        target_run_agent=target_run_agent,
    )
    target_root_lifecycle = SQLiteTargetRootLifecycleAuthority(
        database,
        feed,
        target_run_agent,
        owners.agent_runtime,
    )
    goal_work_reconciler = GoalWorkReconciler(
        research_graph, target_root_lifecycle, advancement_engine
    )
    target_root_memory = SQLiteTargetRootCompletionMemoryAuthority(
        database,
        feed,
        research_memory,
        target_root_lifecycle,
        recovery_graph=research_graph,
        recovery_controls=advancement_engine,
    )
    research_memory.bind_asset_intake_recovery_reader(target_root_memory)
    owners.agent_runtime.bind_target_root_completion_reader(
        target_root_lifecycle
    )
    owners.agent_runtime.bind_target_completion_manifest_verifier(
        target_root_memory
    )
    owners.research_graph.bind_target_root_completion_readers(
        completion_reader=target_root_lifecycle,
        manifest_reader=target_root_memory,
    )
    owners.agent_runtime.bind_target_run_harness_verifier(target_run_agent)
    owners.research_graph.bind_target_execution_closure_verifier(
        target_run_agent
    )
    workspace_providers = {
        "idea": idea_skill_provider, "plan": plan_skill_provider,
        "bundle": bundle_skill_provider, "reasoning": reasoning_skill_provider,
        "companion": intent_drafting_provider, "acquisition": acquisition_provider,
    }
    root_workspaces = RootWorkspaces(
        advancement_engine=advancement_engine, agent_runtime=agent_runtime,
        human_collaboration=human_collaboration, research_graph=research_graph,
        target_run_agent=target_run_agent,
        bases={kind: getattr(provider, "research_workspace_root",
            data_root.root / (kind + "-workspace") / "research-workspace")
            for kind, provider in workspace_providers.items()},
        deepfetch_locator=getattr(deepfetch_provider, "research_workspace_path", None),
    )
    human_collaboration.bind_reply_workspaces(root_workspaces)
    root_workspaces.configure_creation_runtime(executable=codex_executable, credentials_home=data_root.codex_home)
    for provider in (*workspace_providers.values(), proposal_drafter, deepfetch_provider):
        bind_workspaces = getattr(provider, "bind_workspaces", None)
        if callable(bind_workspaces):
            bind_workspaces(root_workspaces)
    human_collaboration._creation_workspaces = root_workspaces
    research_memory.creation_bases.workspaces = root_workspaces
    external_mcp = ExternalMcpRuntime(data_root.root)
    search_sources = SearchSourceRegistry(data_root.root, external_mcp=external_mcp)
    human_collaboration.bind_search_sources(search_sources)
    advancement_engine.bind_search_sources(search_sources)
    bind_sources = getattr(deepfetch_provider, "bind_search_sources", None)
    if callable(bind_sources):
        bind_sources(search_sources)
    bind_materials = getattr(deepfetch_provider, "bind_accepted_materials", None)
    if callable(bind_materials):
        from meta_research.accepted_materials import DeepFetchAcceptedMaterials
        bind_materials(DeepFetchAcceptedMaterials(agent_runtime, human_collaboration, research_memory))
    recorder_channels = RecorderChannels()
    from meta_research.writing_credentials import WritingCredentials
    semantic_gateway = create_semantic_owner_gateway(
        writing_credentials=WritingCredentials(data_root.root),
        billable_ledger=external_mcp.billable_ledger,
        recorder_channels=recorder_channels,
        research_graph=owners.research_graph,
        advancement_engine=owners.advancement_engine,
        research_memory=owners.research_memory,
        agent_runtime=owners.agent_runtime,
        acquisition_provider=acquisition_provider,
        search_sources=search_sources,
        human_collaboration_snapshot=owners.human_collaboration.query_snapshot,
        human_collaboration=owners.human_collaboration,
        target_run_agent=target_run_agent,
        error_audit_store=error_audit_store,
        diagnostic_log=diagnostic_log,
    )
    recorder_channels.gateway = semantic_gateway
    root_workspaces.bind_creation_gateway(semantic_gateway)
    harness_operation_canceller = None
    target_raw_output_store = TargetRawOutputStore(
        data_root.run / "harness-supervisor"
    )
    owners.agent_runtime.harness_runs.bind_target_provider_ceiling_receipt_verifier(
        target_raw_output_store
    )
    if harness_adapters is None:
        codex_harness_transport = HarnessSupervisorTransport(
            data_root.run / "harness-supervisor",
            process_runner=codex_provider_runner,
            event_sink=owners.agent_runtime.harness_runs.append_target_root_events,
            raw_output_store=target_raw_output_store,
        )
        harness_adapters = (
            CodexHarnessAdapter(
                data_root.run / "harness",
                executable=codex_executable,
                managed_executable_for_version=data_root.validated_codex_cli_executable,
                runner=codex_harness_transport,
                codex_home=data_root.codex_home.absolute(),
                target_root_timeout_seconds=target_root_timeout_seconds,
            ),
        )
        harness_operation_canceller = DurableHarnessOperationCanceller(
            data_root.run / "harness-supervisor"
        )
    harnesses = HarnessRuntime(
        owners.agent_runtime.harness_runs,
        semantic_gateway,
        harness_adapters,
        operation_canceller=harness_operation_canceller,
        runtime_protection=runtime_protection,
        runtime_boundary_recorder=RuntimeBoundaryRecorder(database),
        daemon_incarnation_ref=daemon_incarnation_ref,
        target_raw_output_store=target_raw_output_store,
        root_operation_diagnostic_recorder=root_operation_diagnostics,
    )
    harnesses.bind_resident_mcp_scope_verifier(owners.agent_runtime)
    harnesses.bind_root_workspaces(root_workspaces)
    harnesses.bind_recorder_channels(recorder_channels)
    harnesses.bind_human_guidance_authority(owners.human_collaboration)
    for provider in (idea_skill_provider, plan_skill_provider, bundle_skill_provider, reasoning_skill_provider):
        bind_guidance = getattr(provider, "bind_human_guidance_authority", None)
        if callable(bind_guidance):
            bind_guidance(owners.human_collaboration)
    harnesses.bind_target_workspace_resolver(target_run_agent)
    if startup_harness_diagnostics:
        harnesses.run_startup_diagnostics()
    target_run_finalizer = TargetRunFinalizer(
        lifecycle=target_root_lifecycle,
        memory=target_root_memory,
        workspace_resolver=target_run_agent,
        evidence_reader=harnesses,
        measurement_authority=owners.research_graph,
        graph_authority=owners.research_graph,
    )
    bind_bundle_conformance = getattr(
        bundle_skill_provider, "bind_full_conformance_authority", None
    )
    if callable(bind_bundle_conformance):
        bind_bundle_conformance(harnesses)
    bind_batch_reader = getattr(bundle_skill_provider, "bind_batch_plan_reader", None)
    if callable(bind_batch_reader):
        from functools import partial
        from meta_research.bundle_batch_access import verified_batch_plan_reader
        bind_batch_reader(partial(verified_batch_plan_reader,
            advancement_engine=owners.advancement_engine, agent_runtime=owners.agent_runtime,
            research_graph=owners.research_graph, research_memory=owners.research_memory))
    bind_batch_sources = getattr(bundle_skill_provider, "bind_batch_source_readers", None)
    if callable(bind_batch_sources):
        from functools import partial
        from meta_research.bundle_batch_access import verified_batch_source_readers
        bind_batch_sources(partial(verified_batch_source_readers,
            advancement_engine=owners.advancement_engine, agent_runtime=owners.agent_runtime,
            research_graph=owners.research_graph, research_memory=owners.research_memory))
    bind_reasoning_conformance = getattr(
        reasoning_skill_provider, "bind_full_conformance_authority", None
    )
    if callable(bind_reasoning_conformance):
        bind_reasoning_conformance(harnesses)
    resident_mcp_providers: list[object] = []
    for provider in (
        proposal_drafter,
        intent_drafting_provider,
        idea_skill_provider,
        plan_skill_provider,
        bundle_skill_provider,
        reasoning_skill_provider,
        deepfetch_provider,
        acquisition_provider,
    ):
        if any(provider is bound for bound in resident_mcp_providers):
            continue
        bind_resident_mcp = getattr(
            provider, "bind_resident_mcp_authority", None
        )
        if callable(bind_resident_mcp):
            bind_resident_mcp(harnesses)
            resident_mcp_providers.append(provider)
    idea_stage = IdeaStageWorker(
        feed,
        owners.advancement_engine,
        owners.agent_runtime,
        owners.research_memory,
        owners.research_graph,
        idea_skill_provider,
        owners.human_collaboration,
    )
    plan_stage = PlanStageWorker(
        feed,
        owners.advancement_engine,
        owners.agent_runtime,
        owners.research_memory,
        owners.research_graph,
        plan_skill_provider,
        owners.human_collaboration,
    )
    reasoning_stage = ReasoningStageWorker(
        feed,
        owners.advancement_engine,
        owners.agent_runtime,
        owners.research_memory,
        owners.research_graph,
        reasoning_skill_provider,
        autonomous_creation=autonomous_creation,
        human_guidance=owners.human_collaboration,
    )
    deepfetch = FirstQuestionDeepFetchWorker(
        _DeepFetchRequestAuthorityRouter(
            human_collaboration,
            advancement_engine,
        ),
        agent_runtime,
        research_memory,
        deepfetch_provider,
        acquisition_provider=acquisition_provider,
    )
    from meta_research.native_session_cleanup import NativeSessionCleanup
    target_run_runtime = TargetRunRuntime(
        agent_runtime=owners.agent_runtime,
        research_graph=owners.research_graph,
        target_graph=target_run_graph,
        target_agent=target_run_agent,
        target_root_lifecycle=target_root_lifecycle,
        harnesses=harnesses,
        finalizer=target_run_finalizer,
        database=database,
        root_workspaces=root_workspaces,
        advancement_engine=owners.advancement_engine,
        native_cleanup=NativeSessionCleanup(data_root, codex_executable, acquisition_provider),
        protected_storage_roots=(data_root.objects, data_root.provider_homes,
            data_root.run / 'harness-supervisor', data_root.database),
    )
    bundle_stage = BundleStageWorker(
        feed,
        owners.advancement_engine,
        owners.agent_runtime,
        owners.research_memory,
        owners.research_graph,
        bundle_skill_provider,
        owners.human_collaboration,
        harnesses,
        stopped_provider_checkpoint=StoppedStageProviderRecovery(stage_root_observations),
        database=database,
    )
    projection = PublicProjection(
        feed,
        data_root.objects,
        owners.research_graph,
        owners.advancement_engine,
        owners.research_memory,
        owners.agent_runtime,
        owners.human_collaboration,
        idea_stage=idea_stage,
        plan_stage=plan_stage,
        bundle_stage=bundle_stage,
        reasoning_stage=reasoning_stage,
        autonomous_creation=autonomous_creation,
        quest_completion=quest_completion,
        harnesses=harnesses,
        database=database,
    )
    provider_lifecycles: list[object] = []
    for provider in (
        codex_provider_runner,
        proposal_drafter,
        intent_drafting_provider,
        idea_skill_provider,
        plan_skill_provider,
        bundle_skill_provider,
        reasoning_skill_provider,
        deepfetch_provider,
        acquisition_provider,
    ):
        if callable(getattr(provider, "request_stop", None)) and not any(
            provider is lifecycle for lifecycle in provider_lifecycles
        ):
            provider_lifecycles.append(provider)
    external_mcp.bind_scope_authority(harnesses)
    for provider in (intent_drafting_provider, idea_skill_provider, plan_skill_provider,
        bundle_skill_provider, reasoning_skill_provider, deepfetch_provider, acquisition_provider):
        bind_external = getattr(provider, "bind_external_mcp", None)
        if callable(bind_external):
            bind_external(external_mcp)
    harnesses.bind_external_mcp(external_mcp)
    human_collaboration.recover_response_deliveries()
    owners.agent_runtime.recover_root_human_requests()
    owners.human_collaboration.recover_root_library_reconnect_responses()
    runtime = ProductionRuntime(
        recorder_channels=recorder_channels,
        external_mcp=external_mcp,
        search_sources=search_sources,
        data_root=data_root,
        owners=owners,
        authentication=Authentication(database),
        feed=feed,
        projection=projection,
        idea_stage=idea_stage,
        plan_stage=plan_stage,
        bundle_stage=bundle_stage,
        reasoning_stage=reasoning_stage,
        autonomous_creation=autonomous_creation,
        quest_completion=quest_completion,
        deepfetch=deepfetch,
        harnesses=harnesses,
        target_run_authorities=TargetRunAuthorities(
            research_memory=target_run_memory,
            research_graph=target_run_graph,
            agent_runtime=target_run_agent,
        ),
        target_run_runtime=target_run_runtime,
        target_root_lifecycle=target_root_lifecycle,
        goal_work_reconciler=goal_work_reconciler,
        target_run_finalizer=target_run_finalizer,
        target_root_readiness={
            "name": "target_root_lifecycle",
            "status": "ready",
        },
        execution_engine=resolved_execution_engine,
        runtime_protection=runtime_protection,
        root_operation_diagnostics=root_operation_diagnostics,
        root_workspaces=root_workspaces,
        stage_root_observations=stage_root_observations,
        _database=database,
        _telemetry_exporter_factory=(
            telemetry_exporter_factory
            or (lambda endpoint: OtlpHttpTelemetryExporter(endpoint=endpoint))
        ),
        _provider_lifecycles=tuple(provider_lifecycles),
        _resident_mcp_providers=tuple(resident_mcp_providers),
        resources=RuntimeResourceReader(host_resource_probe or SystemHostResourceProbe(), host_compute_probe),
    )
    runtime.reconcile_telemetry_authorization()
    from meta_research.timeline_summaries import create_timeline_summary_service

    runtime.timeline_summaries = create_timeline_summary_service(runtime, codex_executable)
    runtime._provider_lifecycles += (runtime.timeline_summaries,)
    return runtime
