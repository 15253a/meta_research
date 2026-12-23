from __future__ import annotations

from meta_research.deepfetch_sources import source_operations

from meta_research.stage_context_access import stage_context_operations
from meta_research.work_materials import material_operations
from meta_research.environment_operations import (
    environment_operations,
    reconcile_environment_operation,
)
from meta_research.literature_operations import (
    literature_operations,
    reconcile_literature_operation,
)
from meta_research.candidate_promote_operations import (
    candidate_promote_operations,
    reconcile_candidate_promote_operation,
)

from collections.abc import Callable
import json
import math
from dataclasses import dataclass, replace
from typing import cast

from sqlalchemy import text

from meta_research.acquisition import (
    ACQUISITION_ROUTE_POLICY,
    AcquisitionBatchExecution,
    AcquisitionBatchRequest,
    AcquisitionItemResult,
    AcquisitionPaper,
    AcquisitionProvider,
    AcquisitionUnavailable,
    aggregate_batch_status,
    freeze_acquisition_item_artifacts,
)
from meta_research.bundle_contract import (
    target_execution_assertion,
    target_execution_authorization_requirement,
    target_execution_help_context,
)
from meta_research.bundle_protocol import (
    BundleProtocolError,
    TargetFrontierEntry,
    TargetLaunchRequest,
    projection_plain_value,
    validate_bundle_inbox_batch,
    validate_closed_bundle_projection,
    validate_target_launch_request,
)
from meta_research.owners.advancement_engine import AdvancementEngineInterface
from meta_research.owners.agent_runtime import (
    _TARGET_AUTHORIZATION_ACCEPTANCE_CONDITIONS,
    _TARGET_AUTHORIZATION_OBLIGATION,
    _TARGET_AUTHORIZATION_PURPOSE,
    AgentRuntimeInterface,
    BundleStageRun,
)
from meta_research.research_content import _reading_quest
from meta_research.owners.common import (
    AcceptanceReceipt,
    OwnerConflict,
    OwnerSnapshot,
    canonical_hash,
    canonical_json,
)
from meta_research.owners.human_requests import HUMAN_REQUEST_KINDS
from meta_research.owners.research_graph import ResearchGraphInterface
from meta_research.owners.research_memory import ResearchMemoryInterface
from meta_research.semantic_mcp import (
    ROOT_AGENT_ACQUISITION_OPERATION_IDS,
    ROOT_AGENT_COMMON_OPERATION_IDS,
    ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS,
    SemanticCallContext,
    SemanticMcpError,
    SemanticMcpGateway,
    SemanticOperation,
)
from meta_research.error_audit import ErrorAuditStore, RestrictedDiagnosticLog
from meta_research.root_capabilities import (
    ROOT_AGENT_KINDS,
    RootAgentKind,
    root_operation_catalog,
)
from meta_research.target_run_semantic import (
    TARGET_RUN_DAEMON_BOUNDARIES,
    TARGET_RUN_SEMANTIC_OPERATION_IDS,
    target_run_semantic_operations,
)
from meta_research.owners.target_run_runtime import SQLiteTargetRunAgentAuthority


ROOT_AGENT_SEMANTIC_OPERATION_IDS: dict[
    RootAgentKind, tuple[str, ...]
] = {
    root_kind: root_operation_catalog(
        root_kind,
        common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
    )
    for root_kind in ROOT_AGENT_KINDS
}

BUNDLE_ROOT_SEMANTIC_OPERATION_IDS = ROOT_AGENT_SEMANTIC_OPERATION_IDS["bundle"]
REASONING_ROOT_SEMANTIC_OPERATION_IDS = ROOT_AGENT_SEMANTIC_OPERATION_IDS[
    "reasoning"
]
TARGET_ROOT_SEMANTIC_OPERATION_IDS = ROOT_AGENT_SEMANTIC_OPERATION_IDS["target"]

# These boundaries are intentionally not Semantic MCP tools.  The Bundle
# daemon deterministically reconstructs the fixed report from issuer-owned
# facts and then advances one idempotent Owner transaction per tick.  Listing
# them beside the root catalog prevents the absence of Agent-callable tools
# from being misreported as a missing production contract.
BUNDLE_DAEMON_COMPLETION_BOUNDARIES = (
    "bundle_stage.bundle_report.build",
    "agent_runtime.bundle_report.accept",
    "agent_runtime.bundle_report.reconcile",
    "advancement_engine.bundle_report_disposition.record",
    "agent_runtime.bundle_replan_run.retire",
    "advancement_engine.bundle_replan.activate",
    "advancement_engine.bundle_stage.commit",
)

@dataclass(frozen=True, slots=True)
class MissingSemanticOwnerOperation:
    semantic_name: str
    owning_module: str
    reason_code: str
    required_public_interface: str


@dataclass(frozen=True, slots=True)
class _RootHumanRequestCommand:
    request_kind: str
    obligation: str
    business_purpose: str
    condition: dict[str, object]
    acceptance_conditions: tuple[str, ...]
    required_authorization: dict[str, object] | None
    predecessor_request_ref: str | None


BUNDLE_TARGET_SEMANTIC_MISSING_MATRIX = (
    MissingSemanticOwnerOperation(
        "verify_delivered_context_pack",
        "agent_runtime",
        "delivered_context_pack_verifier_unavailable",
        "verify the exact context pack delivered to this native Session, rather "
        "than only rereading the AE request binding",
    ),
    MissingSemanticOwnerOperation(
        "read_formal_plan",
        "research_graph",
        "formal_plan_content_currentness_query_unavailable",
        "read a FormalPlan by FormalPlanRef with its canonical content hash and "
        "the current RG receipt that directly binds that hash",
    ),
    MissingSemanticOwnerOperation(
        "submit_implementation_roles",
        "research_graph",
        "implementation_role_acceptance_unavailable",
        "accept and reconcile Target implementation roles",
    ),
    MissingSemanticOwnerOperation(
        "submit_execution_input_binding",
        "research_graph",
        "target_execution_input_binding_unavailable",
        "accept and reconcile the exact TargetRun execution-input closure",
    ),
    MissingSemanticOwnerOperation(
        "accept_result_assets",
        "research_memory",
        "target_result_asset_acceptance_unavailable",
        "accept and reconcile Target result assets as a typed result closure",
    ),
    MissingSemanticOwnerOperation(
        "freeze_target_implementation_workspace",
        "agent_runtime+research_memory",
        "target_private_workspace_freeze_unavailable",
        "allocate an Owner-private workspace for one TargetRun, freeze its "
        "relative tree after the Harness turn, and reconcile RM bundle plus "
        "per-Target usage acceptance",
    ),
    MissingSemanticOwnerOperation(
        "accept_generic_result_assets",
        "research_memory",
        "target_generic_result_asset_acceptance_unavailable",
        "accept only entries from the generic port's signed terminal output "
        "manifest and reconcile them by the original effect identity",
    ),
    MissingSemanticOwnerOperation(
        "accept_generic_formal_metric",
        "research_graph",
        "target_generic_formal_metric_acceptance_unavailable",
        "accept and reconcile a Metric bound to the generic operation, exit "
        "receipt, and RM-accepted result entries without an Experiment identity",
    ),
    MissingSemanticOwnerOperation(
        "accept_generic_execution_closure",
        "agent_runtime",
        "target_generic_execution_closure_unavailable",
        "accept and reconcile the generic execution, result assets, Metric, "
        "and fresh result-review closure without legacy Experiment fields",
    ),
    MissingSemanticOwnerOperation(
        "complete_generic_target_handoff_and_commit",
        "agent_runtime+research_graph",
        "target_generic_handoff_commit_unavailable",
        "expose distinct issuer-owned, independently reconcilable APIs to "
        "publish the exact generic TargetRun handoff and then accept TargetCommit "
        "without requiring legacy Experiment result identities",
    ),
    MissingSemanticOwnerOperation(
        "transact_run",
        "agent_runtime",
        "target_run_transaction_unavailable",
        "perform and reconcile a typed TargetRun transition (the existing specific "
        "transition methods do not define one generic transaction protocol)",
    ),
    MissingSemanticOwnerOperation(
        "report_execution_blocker",
        "agent_runtime",
        "target_blocker_report_unavailable",
        "record and reconcile a blocker without also inventing a replacement or "
        "terminal handoff",
    ),
    MissingSemanticOwnerOperation(
        "propose_targets",
        "agent_runtime+research_graph",
        "target_proposal_transaction_unavailable",
        "submit and reconcile one cross-Owner rolling proposal operation without "
        "exposing AR/RG half-commits",
    ),
    MissingSemanticOwnerOperation(
        "control_target_work",
        "agent_runtime",
        "target_control_operation_unavailable",
        "submit and reconcile a typed Target control intent",
    ),
    MissingSemanticOwnerOperation(
        "reconcile_target_submission",
        "research_graph",
        "generic_target_submission_reconciliation_unavailable",
        "reconcile an arbitrary Target submission; the catalog exposes only the "
        "specific TargetCommit reconciliation that RG can prove",
    ),
)


def create_semantic_owner_gateway(
    *,
    research_graph: ResearchGraphInterface,
    agent_runtime: AgentRuntimeInterface,
    acquisition_provider: AcquisitionProvider | None = None,
    advancement_engine: AdvancementEngineInterface | None = None,
    research_memory: ResearchMemoryInterface | None = None,
    advancement_engine_snapshot: Callable[[], OwnerSnapshot] | None = None,
    research_memory_snapshot: Callable[[], OwnerSnapshot] | None = None,
    human_collaboration_snapshot: Callable[[], OwnerSnapshot],
    human_collaboration=None,
    target_run_agent: SQLiteTargetRunAgentAuthority | None = None,
    search_sources=None,
    recorder_channels=None,
    writing_credentials=None,
    error_audit_store: ErrorAuditStore | None = None,
    diagnostic_log: RestrictedDiagnosticLog | None = None,
) -> SemanticMcpGateway:
    """Bind semantic operations to public Owner interfaces only.

    The callback arguments remain temporarily compatible with callers that have
    not yet supplied the full AE/RM interfaces.  The formal Bundle/Target catalog
    is registered only when the full AE interface is supplied; no unavailable
    placeholder tool is ever exposed.
    """

    ae_snapshot = (
        advancement_engine.query_snapshot
        if advancement_engine is not None
        else advancement_engine_snapshot
    )
    rm_snapshot = (
        research_memory.query_snapshot
        if research_memory is not None
        else research_memory_snapshot
    )
    if ae_snapshot is None or rm_snapshot is None:
        raise ValueError("semantic owner snapshot interface unavailable")

    operations = [
        *source_operations(agent_runtime, search_sources),
        *(material_operations(human_collaboration) if human_collaboration is not None else ()),
        *(
            _snapshot_operation(owner_name, query_snapshot)
            for owner_name, query_snapshot in (
                ("research_graph", research_graph.query_snapshot),
                ("advancement_engine", ae_snapshot),
                ("research_memory", rm_snapshot),
                ("agent_runtime", agent_runtime.query_snapshot),
                ("human_collaboration", human_collaboration_snapshot),
            )
        ),
        effects_reconcile_operation(
            agent_runtime=agent_runtime,
            research_graph=research_graph,
            research_memory=research_memory,
            human_collaboration=human_collaboration,
        ),
        SemanticOperation(
            semantic_operation_id="agent_runtime.host_compute.observe",
            owning_module="agent_runtime",
            description="Observe host compute once under a stable effect identity.",
            input_schema=_effect_input_schema(),
            output_schema=_effect_result_schema(),
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            handler=lambda context, arguments: _observe_host_compute(
                agent_runtime, context, arguments
            ),
        ),
        SemanticOperation(
            semantic_operation_id="research_graph.quest_receipt.verify",
            owning_module="research_graph",
            description="Verify an exact issuer-owned Quest acceptance receipt.",
            input_schema=_receipt_verification_input_schema(),
            output_schema=_verified_receipt_schema(),
            access_mode="verify",
            handler=lambda context, arguments: _verify_quest_receipt(
                research_graph, context, arguments
            ),
        ),
        *_dataset_operations(research_graph, agent_runtime, human_collaboration),
        *environment_operations(research_graph, agent_runtime, human_collaboration),
        *literature_operations(research_graph, agent_runtime, human_collaboration, research_memory=research_memory),
        *candidate_promote_operations(research_graph, agent_runtime),
        *_baseline_operations(research_graph, agent_runtime, human_collaboration),
        *_root_agent_human_request_operations(
            agent_runtime=agent_runtime,
            research_memory=research_memory,
            research_graph=research_graph,
        ),
        *_root_agent_acquisition_operations(
            agent_runtime=agent_runtime,
            acquisition_provider=acquisition_provider,
        ),
    ]
    if human_collaboration is not None:
        from meta_research.human_interaction_operations import human_interaction_operations
        from meta_research.human_guidance_operations import human_guidance_operations
        from meta_research.quest_goal_operations import quest_goal_operations
        operations.extend(human_guidance_operations(human_collaboration))
        operations.extend(quest_goal_operations(
            research_graph=research_graph,
            human_collaboration=human_collaboration,
        ))
        operations.extend(human_interaction_operations(
            agent_runtime=agent_runtime, human_collaboration=human_collaboration))
    from meta_research.historical_research import question_history_operations
    operations.append(question_history_operations(
        research_graph=research_graph, agent_runtime=agent_runtime,
        human_collaboration=human_collaboration, research_memory=research_memory))
    if advancement_engine is not None:
        if research_memory is None:
            raise ValueError("formal semantic catalog requires research memory")
        operations.extend(
            (
                _research_time_operation(advancement_engine, agent_runtime),
                *stage_context_operations(advancement_engine=advancement_engine,
                    agent_runtime=agent_runtime,research_graph=research_graph,research_memory=research_memory,
                    human_collaboration=human_collaboration),
            )
        )
    if target_run_agent is not None:
        operations.extend(
            target_run_semantic_operations(
                agent_runtime=agent_runtime,
                target_agent=target_run_agent,
            )
        )
    from meta_research.research_content import research_content_operations
    operations.extend(research_content_operations(research_graph=research_graph,
        research_memory=research_memory, agent_runtime=agent_runtime,
        human_collaboration=human_collaboration, target_run_agent=target_run_agent))
    from meta_research.creation_basis import creation_basis_operations
    operations.extend(
        creation_basis_operations(
            research_memory,
            agent_runtime,
            human_collaboration,
            advancement_engine=advancement_engine,
        )
    )
    from meta_research.writing_content import content_model_operation
    operations.append(content_model_operation(agent_runtime, human_collaboration, writing_credentials))
    if recorder_channels is not None:
        operations.append(recorder_channels.operation)
    return SemanticMcpGateway(
        tuple(operations),
        error_audit_store=error_audit_store,
        diagnostic_log=diagnostic_log,
    )


def _research_time_operation(advancement_engine, agent_runtime):
    def read(context, arguments):
        if context.root_kind not in {"idea", "plan", "bundle", "target", "reasoning"}:
            raise SemanticMcpError("quest_research_time_root_unauthorized")
        try:
            quest_ref = _reading_quest(agent_runtime, context)
            return advancement_engine.query_research_time(quest_ref)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    return SemanticOperation(
        semantic_operation_id="advancement_engine.research_time.read",
        owning_module="advancement_engine",
        description=(
            "Read the authenticated root's current shared Quest research time before a new work decision, "
            "after a long call or a human reply. Seconds are Quest elapsed effective time, shared by parallel "
            "agents and cumulative across Cycles. Human pause and service downtime are excluded; HumanRequest "
            "waiting counts. Returns the planning budget, used, remaining/overrun, accuracy, observation time and budget "
            "revision. Unlimited or unknown amounts are null, never a false zero. An observation is not a new budget change. "
            "Budgets (Appetite soft estimates) and Agent-planned stage times are advisory: reaching, exceeding or being unable to measure them "
            "never blocks handoff, scheduling, acceptance or successor work and does not require an extension first. "
            "Record deviations and adjust work by research value within actual resource and permission boundaries. "
            "research_time_extension is optional planning collaboration."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema=_research_time_schema(),
        handler=read,
        error_descriptions={
            "quest_research_time_root_unauthorized": "Only an authenticated research root can read this clock. Use the current root's granted channel.",
            "quest_research_time_not_found": "No Quest clock exists for this scope. Keep remaining time unknown and report the missing start evidence.",
            "content_quest_scope_required": "The current operation has no accepted Quest scope; do not substitute a foreground or other Quest.",
        },
    )


def _research_time_schema():
    seconds = {"type": "number", "minimum": 0}
    nullable_seconds = {"type": ["number", "null"], "minimum": 0}
    interval = {
        "type": "object", "additionalProperties": False,
        "required": ["start", "end", "reason"],
        "properties": {"start": {"type": "number"}, "end": {"type": "number"},
                       "reason": _string(max_length=256)},
    }
    correction = {
        "type": "object", "additionalProperties": False,
        "required": ["approval_ref", "confirmed_remaining_seconds", "reason", "observed_at",
                     "previous_confirmed_used_seconds", "previous_unknown_intervals"],
        "properties": {
            "approval_ref": _string(max_length=256), "confirmed_remaining_seconds": seconds,
            "reason": _string(max_length=4000), "observed_at": {"type": "number"},
            "previous_confirmed_used_seconds": seconds,
            "previous_unknown_intervals": {"type": "array", "items": interval},
        },
    }
    properties = {
        "quest_ref": _string(max_length=256), "budget_revision": _hash_schema(),
        "approved_seconds": nullable_seconds, "used_seconds": nullable_seconds,
        "confirmed_used_seconds": seconds, "remaining_seconds": nullable_seconds,
        "overrun_seconds": nullable_seconds, "observed_at": {"type": "number"},
        "last_accounted_at": {"type": "number"},
        "accuracy": {"type": "string", "enum": ["exact", "unknown"]},
        "status": {"type": "string", "enum": ["not_started", "running", "paused", "stopped", "completed"]},
        "unknown_intervals": {"type": "array", "items": interval},
        "budget_kind": {"type": "string", "enum": ["finite", "unlimited"]},
        "budget_policy": {"type": "string", "const": "advisory"},
        "shared": {"type": "boolean", "const": True}, "clock_policy": _string(),
        "measurement_basis": {"type": "string", "enum": ["recorded_intervals", "human_confirmation"]},
        "accounting_corrections": {"type": "array", "items": correction},
    }
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": [name for name in properties if name != "last_accounted_at"]}


def _baseline_operations(research_graph, agent_runtime, human_collaboration=None):
    from meta_research.research_pagination import QUERY_REVISION_PATTERN, carry_source_quest_ref

    def read(context, arguments, *, page):
        arguments = dict(arguments)
        try:
            selected_quest = arguments.pop("source_quest_ref", None)
            quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=selected_quest,
                human_collaboration=human_collaboration)
            if page:
                paged = research_graph.query_baselines(**arguments, quest_ref=quest_ref)
                return carry_source_quest_ref(paged, selected_quest)
            result = research_graph.query_baseline(arguments["baseline_ref"], quest_ref=quest_ref)
            if result is not None:
                section_page = research_graph.query_baseline_relations(**arguments, quest_ref=quest_ref)
                if section_page is None:
                    result = None
                else:
                    result["reusable_entities"] = section_page
                    result = carry_source_quest_ref(result, selected_quest)
            return {"status": "not_found" if result is None else "accepted", "result": result}
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    return (
        SemanticOperation(
            semantic_operation_id="research_graph.baselines.page", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "在当前 Quest 发现可复用的 Baseline 方法版本（Baseline 指任意科研形态的可复用演进锚点，不限于 ML 模型，涵盖清洗/仿真/文献/推导流程，与派单轴 Target 在 Run/Evaluation 处正交；offset/limit 默认 20、上限 25，next_offset == null 判到底，total == 0 为无匹配；可选 qrev_ query_revision；可选 key 按精确 method_key 过滤）。"
                "query 为词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语/标识符加 \"...\"，仅搜已接纳 accepted 记录，超 32 词取前 32 词），"
                "跨 7 层匹配方法合同、Variant 配方、Evaluation 协议、真实 Run／Attempt 输入与结果说明、源码 implementation_asset 及 Artifact/target_commit 描述。"
                "返回 matched_hits（Top 3）、matched_hit_count 与 matched_sections[]；reader 统一采用 {\"operation_id\", \"arguments\"}。"
            ),
            input_schema={"type": "object", "properties": {"source_quest_ref": _string(max_length=256),
                "query": {"type": "string", "maxLength": 1024, "description": "词法关键词检索（非语义向量）；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。"},
                "key": _string(max_length=1024),
                "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20},
                "offset": {"type": "integer", "minimum": 0}}, "additionalProperties": False},
            output_schema={"type": "object", "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
                "total": {"type": "integer", "minimum": 0},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                "offset_unit": {"type": "string", "enum": ["items"]},
                "next_offset": {"type": ["integer", "null"], "minimum": 0},
                "query_revision": {"type": "string"},
                "selection_required": {"type": "boolean"},
                "automatic_merge": {"type": "boolean"},
            }, "required": ["items", "total", "offset", "limit", "next_offset"],
               "additionalProperties": False},
            handler=lambda context, arguments: read(context, arguments, page=True)),
        SemanticOperation(
            semantic_operation_id="research_graph.baselines.read", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "读取当前 Quest 内一个精确 Baseline 演进锚点（不限于 ML 模型，与派单轴 Target 正交），并用单轴 section（默认 variants；可选 variants/runs/evaluations/attempts/metrics/artifacts）与可选子过滤展开已接纳实体（offset/limit 默认 20、上限 25，next_offset == null 判到底）。"
                "section='artifacts' 时，不传子过滤含 target_commit 级综合分析，传 Run/Eval 子过滤仅返该粒度直接产物。"
                "query 为词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语加 \"...\"，仅搜已接纳记录，超 32 词取前 32 词）。"
                "不存在或跨 Quest 的 baseline_ref／子过滤返回 {status:'not_found', result:null}；遇到 version_stale 请省略 query_revision 从 offset=0 重查。"
            ),
            input_schema={"type": "object", "properties": {"source_quest_ref": _string(max_length=256), "baseline_ref": _string(max_length=1024),
                "section": {"type": "string", "enum": ["variants", "runs", "evaluations", "attempts", "metrics", "artifacts"], "default": "variants"},
                "variant_ref": _string(max_length=1024),
                "variant_run_ref": _string(max_length=1024),
                "evaluation_ref": _string(max_length=1024),
                "evaluation_attempt_ref": _string(max_length=1024),
                "query": {"type": "string", "maxLength": 1024, "description": "词法关键词检索（非语义向量）；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。"},
                "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                "offset": {"type": "integer", "minimum": 0}},
                "required": ["baseline_ref"], "additionalProperties": False},
            output_schema={"type": "object", "properties": {
                "status": {"type": "string", "enum": ["accepted", "not_found"]},
                "result": {"type": ["object", "null"]},
            }, "required": ["status", "result"], "additionalProperties": False},
            handler=lambda context, arguments: read(context, arguments, page=False)),
        SemanticOperation(
            semantic_operation_id="research_graph.target_formal_results.read", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "读取当前 Quest 内一个精确 Target 的完整正式结果卡（items）与分页产物列表（artifacts，artifacts_offset/artifacts_limit 默认 20/上限 25）。"
                "不存在或跨 Quest 的 target_ref 返回 {status:'not_found', result:null}。每个 reader 采用 {\"operation_id\": \"research_memory.content.read\", \"arguments\": {...}}。"
            ),
            input_schema={"type": "object", "properties": {
                "source_quest_ref": _string(max_length=256),
                "target_ref": _string(max_length=1024),
                "artifacts_offset": {"type": "integer", "minimum": 0, "default": 0},
                "artifacts_limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20},
            },
                "required": ["target_ref"], "additionalProperties": False},
            output_schema={
                "type": "object",
                "oneOf": [
                    {
                        "type": "object",
                        "properties": {
                            "status": {"type": "string", "const": "not_found"},
                            "result": {"type": "null"},
                        },
                        "required": ["status", "result"],
                        "additionalProperties": False,
                    },
                    {
                        "type": "object",
                        "properties": {
                            "items": {"type": "array", "items": {"type": "object"}},
                        },
                        "required": ["items"],
                        "additionalProperties": True,
                    },
                ],
            },
            handler=lambda context, arguments: _formal_results_read(research_graph, agent_runtime, context, arguments, human_collaboration)),
        SemanticOperation(
            semantic_operation_id="research_graph.formal_results.read", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "Read one exact formal result by its bare ref (variant_run_, evaluation_attempt_ or metric_result_ prefix), including Run-only executions and full untruncated metric_result dictionaries, "
                "with paginated items[] and canonical {\"operation_id\", \"arguments\"} artifact readers carrying selection_path. "
                "Missing or cross-Quest ref returns {status:'not_found', result:null}."
            ),
            input_schema={"type": "object", "properties": {
                "source_quest_ref": _string(max_length=256),
                "ref": _string(max_length=1024),
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20},
            },
                "required": ["ref"], "additionalProperties": False},
            output_schema={"type": "object", "properties": {
                "status": {"type": "string", "enum": ["accepted", "not_found"]},
                "result": {
                    "type": ["object", "null"],
                    "properties": {
                        "target_commit_ref": {"type": ["string", "null"]},
                        "target_commit_refs": {"type": "array", "items": {"type": "string"}},
                    },
                    "additionalProperties": True,
                },
            }, "required": ["status", "result"], "additionalProperties": False},
            handler=lambda context, arguments: _formal_result_by_ref_read(research_graph, agent_runtime, context, arguments, human_collaboration)),
    )


def _artifact_role_adjust(research_graph, agent_runtime, context, arguments):
    scope = _dataset_scope(agent_runtime, context)
    quest_ref = scope.get("quest_ref") if isinstance(scope, dict) else None
    if not isinstance(quest_ref, str) or not quest_ref:
        raise SemanticMcpError("artifact_role_quest_scope_required")
    effect_key = context.effect_key(arguments["effect_id"])
    payload = {key: value for key, value in arguments.items() if key != "effect_id"}
    def effect_scope():
        _dataset_scope(agent_runtime, context)
    try:
        result = research_graph.adjust_experiment_artifact_role(
            **payload, idempotency_key=effect_key, quest_ref=quest_ref,
            effect_scope=effect_scope)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {"status": "accepted", "result": result}


def _artifact_role_adjust_reconcile(research_graph, agent_runtime, context, arguments):
    _dataset_scope(agent_runtime, context, reconcile=True)
    effect_key = context.effect_key(arguments["effect_id"])
    try:
        result = research_graph.reconcile_artifact_role_adjustment(
            idempotency_key=effect_key)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {"status": "not_found" if result is None else "accepted", "result": result}


_SHORT_ARTIFACT_ROLES = {
    "implementation_asset": "implementation",
    "checkpoint_artifact": "checkpoint",
    "log_asset": "log",
    "analysis_asset": "analysis",
    "data_asset": "data",
    "environment_asset": "environment",
    "literature_asset": "literature",
    "result_content": "result",
    "implementation": "implementation",
    "checkpoint": "checkpoint",
    "log": "log",
    "analysis": "analysis",
    "data": "data",
    "environment": "environment",
    "literature": "literature",
    "result": "result",
}


def _short_role(raw_role: object) -> str:
    return _SHORT_ARTIFACT_ROLES.get(str(raw_role), str(raw_role))


_FORMAL_PRIVATE_KEYS = frozenset({
    "asset_binding",
    "content_hash",
    "manifest_hash",
    "receipt",
    "receipt_hash",
    "payload_hash",
    "inputs_hash",
    "metrics_hash",
    "required_metrics_hash",
    "tree_hash",
    "implementation_tree_hash",
    "target_spec_hash",
    "completion_payload_hash",
    "manifest_payload_hash",
    "authority_hash",
    "completion_receipt",
    "manifest_receipt",
    "accepted_input_asset_proofs",
    "produced_selections",
    "checkpoint_role_refs_hash",
    "forward_contract_hash",
    "method_contract_hash",
    "recipe_hash",
    "protocol_hash",
    "execution_result_hash",
    "execution_receipt_hash",
})


def _strip_formal_hex_noise(value: object, *, _in_metrics: bool = False) -> object:
    """Recursively strip internal hashes/receipts from formal result MCP views without truncating metric_result.metrics."""
    if _in_metrics:
        return value
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for k, v in value.items():
            if k in _FORMAL_PRIVATE_KEYS or (
                isinstance(k, str)
                and (
                    k.endswith("_hash")
                    or k.endswith("_receipt")
                    or k.endswith("_sha256")
                    or k == "sha256"
                    or k.endswith("_digest")
                )
            ):
                continue
            cleaned[k] = _strip_formal_hex_noise(v, _in_metrics=(k == "metrics"))
        return cleaned
    if isinstance(value, list):
        return [_strip_formal_hex_noise(item, _in_metrics=False) for item in value]
    return value


def _formal_results_read(research_graph, agent_runtime, context, arguments, human_collaboration=None):
    from meta_research.research_pagination import carry_source_quest_ref

    try:
        quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=arguments.get("source_quest_ref"),
            human_collaboration=human_collaboration)
        try:
            result = research_graph.query_target_result_handoff(arguments["target_ref"], quest_ref=quest_ref)
        except OwnerConflict as error:
            if error.code == "formal_result_quest_scope_invalid":
                return {"status": "not_found", "result": None}
            raise
        source_quest_ref = arguments.get("source_quest_ref")
        projected = _target_content_readers(result, source_quest_ref)
        artifacts_offset = int(arguments.get("artifacts_offset", 0))
        artifacts_limit = int(arguments.get("artifacts_limit", 20))
        all_artifacts: list[dict[str, object]] = []
        seen_artifacts: set[tuple[str, str | None, str | None]] = set()

        _INTERNAL_NOISE_KEYS = frozenset({"asset_binding", "content_hash", "manifest_hash", "receipt"})

        def _strip_binding_noise(item: dict[str, object]) -> dict[str, object]:
            cleaned = {k: v for k, v in item.items() if k not in _INTERNAL_NOISE_KEYS}
            if isinstance(cleaned.get("selection"), dict):
                sel = {k: v for k, v in cleaned["selection"].items() if k not in _INTERNAL_NOISE_KEYS}
                if "path" in sel and cleaned.get("selection_path") is None:
                    cleaned["selection_path"] = sel["path"]
                cleaned["selection"] = sel
            return cleaned

        def _append_artifact(entry: dict[str, object], *, group: str, variant_run_ref: str | None = None) -> None:
            role_short = _short_role(entry.get("role"))
            vref = entry.get("version_ref")
            sel_path = entry.get("selection_path")
            if sel_path is None and isinstance(entry.get("selection"), dict):
                sel_path = entry["selection"].get("path")
            dedup_key = (role_short, vref if isinstance(vref, str) else None, sel_path if isinstance(sel_path, str) else None)
            if dedup_key in seen_artifacts:
                return
            seen_artifacts.add(dedup_key)
            projected_entry = {
                **_strip_binding_noise(entry),
                "role": role_short,
                "selection_path": sel_path,
                "artifact_group": group,
                **({"variant_run_ref": variant_run_ref} if variant_run_ref else {}),
            }
            all_artifacts.append(projected_entry)

        clean_items: list[dict[str, object]] = []
        for card in projected.get("items", []):
            run_ref = card.get("variant_run_ref")
            clean_card = dict(card)
            for key in ("implementation_artifacts", "run_artifacts", "evaluation_artifacts"):
                entries_list = card.get(key, [])
                for entry in entries_list:
                    _append_artifact(entry, group=key, variant_run_ref=run_ref)
                if key in clean_card:
                    clean_card[key] = [_strip_binding_noise(e) for e in entries_list]
            clean_items.append(clean_card)
        projected["items"] = clean_items
        for entry in projected.pop("target_commit_artifacts", ()) or ():
            _append_artifact(
                {**entry, "reader": _asset_reader(entry, source_quest_ref=source_quest_ref)},
                group="target_commit_artifacts",
            )
        artifacts_total = len(all_artifacts)
        paged_artifacts = all_artifacts[artifacts_offset : artifacts_offset + artifacts_limit]
        next_artifacts_offset = (
            artifacts_offset + len(paged_artifacts)
            if paged_artifacts and artifacts_offset + len(paged_artifacts) < artifacts_total
            else None
        )
        raw_rc = projected.get("resource_candidates")
        if isinstance(raw_rc, dict):
            clean_rc = {
                k: v for k, v in raw_rc.items()
                if k != "manifest_receipt"
            }
            for ckey in ("dataset_candidates", "environment_candidates", "literature_candidates"):
                if isinstance(clean_rc.get(ckey), list):
                    clean_rc[ckey] = [
                        _strip_binding_noise(item)
                        for item in clean_rc[ckey]
                        if isinstance(item, dict)
                    ]
            projected["resource_candidates"] = clean_rc
        response_payload = _strip_formal_hex_noise({
            **projected,
            "artifacts": paged_artifacts,
            "artifacts_total": artifacts_total,
            "artifacts_offset": artifacts_offset,
            "artifacts_limit": artifacts_limit,
            "next_artifacts_offset": next_artifacts_offset,
        })
        return carry_source_quest_ref(response_payload, source_quest_ref)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def _formal_result_by_ref_read(research_graph, agent_runtime, context, arguments, human_collaboration=None):
    from meta_research.research_pagination import carry_source_quest_ref

    try:
        quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=arguments.get("source_quest_ref"),
            human_collaboration=human_collaboration)
        result = research_graph.query_formal_result_by_ref(
            arguments["ref"],
            quest_ref=quest_ref,
            offset=int(arguments.get("offset", 0)),
            limit=int(arguments.get("limit", 20)),
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if result is None:
        projected = None
    else:
        source_quest_ref = arguments.get("source_quest_ref")
        projected = _target_fact_readers(result, source_quest_ref)
        if isinstance(projected.get("items"), list):
            projected["items"] = [
                _target_fact_readers(item, source_quest_ref)
                for item in projected["items"]
            ]
        projected = carry_source_quest_ref(_strip_formal_hex_noise(projected), source_quest_ref)
    return {"status": "not_found" if projected is None else "accepted",
            "result": projected}


def _asset_reader(binding, *, source_ref=None, source_quest_ref=None):
    from meta_research.research_pagination import canonical_reader
    args = {"source_ref": source_ref or binding["version_ref"], "version_ref": binding["version_ref"]}
    sel_path = binding.get("selection_path")
    if sel_path is None and isinstance(binding.get("selection"), dict):
        sel_path = binding["selection"].get("path")
    if isinstance(sel_path, str) and sel_path:
        args["selection_path"] = sel_path
    return canonical_reader("research_memory.content.read", args, source_quest_ref=source_quest_ref)


def _target_fact_readers(fact, source_quest_ref):
    _strip = frozenset({"asset_binding", "content_hash", "manifest_hash", "receipt"})
    def _clean(entry):
        out = {k: v for k, v in entry.items() if k not in _strip}
        if isinstance(out.get("selection"), dict):
            out["selection"] = {k: v for k, v in out["selection"].items() if k not in _strip}
        out["reader"] = _asset_reader(entry, source_quest_ref=source_quest_ref)
        return out
    return {**fact, **{key: [_clean(entry) for entry in fact[key]]
        for key in ("implementation_artifacts", "run_artifacts", "evaluation_artifacts", "target_commit_artifacts") if key in fact}}


def _target_content_readers(result, source_quest_ref):
    candidates = result["resource_candidates"]
    return {**result, "items": [_target_fact_readers(fact, source_quest_ref) for fact in result["items"]],
        "resource_candidates": {**candidates, **{key: [{**item,
            **({"reader": _asset_reader({**item["asset_binding"],
                **({"selection": item["selection"]} if "selection" in item else {})},
                source_quest_ref=source_quest_ref)}
               if isinstance(item.get("asset_binding"), dict) else {})} for item in candidates.get(key, ())]
            for key in ("dataset_candidates", "environment_candidates", "literature_candidates")}}}


def _dataset_content_readers(result, source_quest_ref):
    from meta_research.owners.resource_snapshots import (
        public_reference_record,
        public_snapshot_record,
    )

    if "dataset_reference_ref" in result and "dataset_ref" in result and "selections" not in result:
        return public_reference_record(result, kind="dataset", source_quest_ref=source_quest_ref)
    return public_snapshot_record(result, kind="dataset", source_quest_ref=source_quest_ref)


def _dataset_operations(research_graph, agent_runtime, human_collaboration=None):
    """Global discovery and scope-bound semantic effects; RM owns every byte."""
    selection_item = {
        "type": "object",
        "properties": {
            "version_ref": _string(max_length=1024),
            "path": {"type": ["string", "null"], "minLength": 1, "maxLength": 4096},
        },
        "required": ["version_ref"],
        "additionalProperties": False,
    }
    common = {"effect_id": _string(max_length=128), "notes": {"type": "string"}}
    payloads = {
        "register": (
            {
                "semantic_key": _string(max_length=1024),
                "name": _string(max_length=1024),
                "meaning": _string(max_length=65536),
                "source": {"type": "string", "maxLength": 1024},
                "processing": {"type": "string", "maxLength": 65536},
                "source_dataset_refs": {
                    "type": "array",
                    "maxItems": 64,
                    "items": {"type": "string"},
                },
                "selections": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 256,
                    "items": selection_item,
                },
                "metadata": {"type": "object"},
            },
            ["semantic_key", "name", "meaning", "selections"],
        ),
        "reference": (
            {
                "dataset_ref": _string(max_length=1024),
                "question_ref": _string(max_length=1024),
                "research_ref": _string(max_length=1024),
                "purpose": {"type": "string"},
            },
            ["dataset_ref", "question_ref"],
        ),
    }
    descriptions = {
        "register": (
            "登记当前 Quest 可复用的单层不可变 Dataset 快照（被作用物：被剥离并固化的静态观测集合；"
            "运行/仿真/接入/物理环境请改用 environments.register）。"
            "统一传 selections: [{version_ref, path?}]（必填 1..256 项，path=null 或省略表示整个资产），"
            "系统门后自动恢复 RM 权威绑定，无需手抄底层资产绑定或 64 位哈希。"
            "source 可选；纯同类型多父血缘传 source_dataset_refs（0..64 个唯一 dataset_* 短号，"
            "按集合内容寻址去重使顺序无关）与可选 processing 说明加工过程；跨类型关系通过 Target/Reference/source 表达。"
            "相同内容自动复用，不同内容形成新 dataset_ref，旧引用不漂移。"
        ),
        "reference": (
            "记录本 Quest 的 Question 对精确 Dataset 快照（dataset_ref）的使用；"
            "该快照绑定的资产须已在当前 Quest 正式接纳范围内。"
            "可用 research_ref 关联当前 Quest 已有的 Baseline／Variant／VariantRun／Evaluation／EvaluationAttempt／Target／TargetCommit，"
            "以 purpose 和 notes 说明用途。关联表示研究关系，归属、生产、结果与执行授权各按对应 Owner 事实核验。"
        ),
    }
    result = []
    for action, (properties, required) in payloads.items():
        operation_id = f"research_graph.datasets.{action}"
        result.append(SemanticOperation(
            semantic_operation_id=operation_id, owning_module="research_graph",
            description=descriptions[action] + " Use effects.reconcile with this operation_id and effect_id if an acknowledgement is uncertain.",
            input_schema={"type": "object", "properties": {**common, **properties},
                          "required": ["effect_id", *required], "additionalProperties": False},
            output_schema={"type": "object"}, access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            handler=lambda context, arguments, action=action: _dataset_effect(
                research_graph, agent_runtime, context, arguments, action, reconcile=False),
        ))
    result.extend((
        SemanticOperation(
            semantic_operation_id="research_graph.datasets.page", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "分页发现当前 Quest 登记或使用的单层 Dataset 快照（被作用物；offset/limit 默认 20、上限 25，next_offset == null 判到底，total == 0 为无匹配；可选 qrev_ query_revision）。"
                "query 为词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语加 \"...\"，超 32 词取前 32 词；可与 question_ref 组合筛选）。"
                "卡片仅含拓扑 3 计数 {source_count, derived_count, reference_count}，主 reader 始终指向 research_graph.datasets.read(section='selections')。"
                "注意：此处仅含已转正的正式 RG 快照；Target 刚交付尚未转正的 D1 候选请查 Target 结果卡，转正用 research_graph.candidates.promote。"
            ),
            input_schema={"type": "object", "properties": {"source_quest_ref": _string(max_length=256),
                "query": {"type": "string", "maxLength": 1024, "description": "词法关键词检索（非语义向量）；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。"}, "semantic_key": _string(max_length=1024),
                "dataset_ref": _string(max_length=1024),
                "question_ref": _string(max_length=1024),
                "query_revision": {"type": "string", "pattern": "^qrev_[0-9a-z]{12}$"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20}},
                "additionalProperties": False}, output_schema={"type": "object", "properties": {
                    "kind": {"type": "string", "enum": ["register", "reference"]},
                    "items": {"type": "array", "items": {"type": "object"}},
                    "total": {"type": "integer", "minimum": 0},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25},
                    "offset_unit": {"type": "string", "enum": ["items"]},
                    "next_offset": {"type": ["integer", "null"], "minimum": 0},
                    "query_revision": {"type": "string"},
                }, "required": ["kind", "items", "total", "offset", "limit", "offset_unit", "next_offset"],
                   "additionalProperties": False},
            handler=lambda context, arguments: _dataset_read(research_graph, agent_runtime, context, arguments, page=True, human_collaboration=human_collaboration)),
        SemanticOperation(
            semantic_operation_id="research_graph.datasets.read", owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "Read one exact single-layer Dataset snapshot with 3 symmetric paginated drawers: "
                "section='selections' (default) | 'references' | 'derived'. "
                "Header carries source_count, Quest-authorized sources[], and counts={selections, references, derived}. "
                "Missing or cross-Quest ref returns {status:'not_found', result:null}. On version_stale, omit query_revision and restart at offset=0."
            ),
            input_schema={"type": "object", "properties": {"source_quest_ref": _string(max_length=256),
                "dataset_ref": _string(max_length=1024),
                "dataset_reference_ref": _string(max_length=1024),
                "section": {"type": "string", "enum": ["selections", "references", "derived"], "default": "selections"},
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20},
                "query_revision": {"type": "string", "pattern": "^qrev_[0-9a-z]{12}$"}},
                "additionalProperties": False}, output_schema={"type": "object", "properties": {
                    "status": {"type": "string", "enum": ["accepted", "not_found"]},
                    "result": {"type": ["object", "null"]},
                }, "required": ["status", "result"], "additionalProperties": False},
            handler=lambda context, arguments: _dataset_read(research_graph, agent_runtime, context, arguments, page=False, human_collaboration=human_collaboration)),
    ))
    return tuple(result)


def _dataset_scope(agent_runtime, context, *, reconcile=False):
    if context.root_kind is None:
        raise SemanticMcpError("dataset_root_scope_required")
    verify = (agent_runtime.verify_root_agent_human_request_reconcile_scope if reconcile
              else agent_runtime.verify_root_agent_runtime_scope)
    try:
        return verify(root_kind=context.root_kind, run_ref=context.run_ref, attempt_ref=context.attempt_ref,
                      root_session_ref=context.root_session_ref, fence_ref=context.fence_ref,
                      runtime_binding_hash=context.capability_binding_hash)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def _dataset_effect(research_graph, agent_runtime, context, arguments, action, *, reconcile):
    effect_key = context.dataset_effect_key(arguments["effect_id"])
    if reconcile:
        _dataset_scope(agent_runtime, context, reconcile=True)
        try:
            result = research_graph.reconcile_dataset_operation(operation=action, idempotency_key=effect_key)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
        return {
            "status": "not_found" if result is None else "accepted",
            "result": None if result is None else _dataset_content_readers(result, None),
        }
    scope = _dataset_scope(agent_runtime, context)
    payload = {key: value for key, value in arguments.items() if key != "effect_id"}
    if action == "register":
        payload["quest_ref"] = scope["quest_ref"]
    def effect_scope():
        # RG calls this trusted closure inside its fenced writer transaction.
        current = _dataset_scope(agent_runtime, context)
        if current.get("quest_ref") != scope.get("quest_ref"):
            raise SemanticMcpError("dataset_quest_scope_invalid")
        if action == "reference":
            question = research_graph.query_question_history_by_ref(payload["question_ref"])
            if question is None or question.quest_ref != current.get("quest_ref"):
                raise SemanticMcpError("dataset_question_scope_invalid")
            if payload.get("research_ref") is not None:
                research_graph.verify_dataset_research_ref_scope(
                    payload["research_ref"], quest_ref=current["quest_ref"])
            research_graph.verify_dataset_quest_scope(payload["dataset_ref"], quest_ref=current["quest_ref"])
    handler = {"register": research_graph.register_dataset,
               "reference": research_graph.reference_dataset}[action]
    try:
        result = handler(**payload, idempotency_key=effect_key, effect_scope=effect_scope)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {"status": "accepted", "result": _dataset_content_readers(result, None)}


def _slim_snapshot_page_card(item: dict[str, object], *, kind: str, source_quest_ref: str | None) -> dict[str, object]:
    from meta_research.research_pagination import canonical_reader

    ref_key = "dataset_ref" if kind == "dataset" else "environment_ref"
    ref_op = "research_graph.datasets.read" if kind == "dataset" else "research_graph.environments.read"
    ref_id = str(item.get("ref") or item.get(ref_key) or "")
    card: dict[str, object] = {
        "ref": ref_id,
        "label": str(item.get("label") or item.get("name") or ref_id),
        "kind": str(item.get("kind") or ("Dataset" if kind == "dataset" else "Environment")),
        "summary": str(item.get("summary") or item.get("one_line") or item.get("meaning") or ""),
        "semantic_key": str(item.get("semantic_key") or ""),
        "name": str(item.get("name") or item.get("label") or ref_id),
        "reader": canonical_reader(ref_op, {ref_key: ref_id}, source_quest_ref=source_quest_ref),
        "source_count": int(item.get("source_count") or 0),
        "derived_count": int(item.get("derived_count") or 0),
        "reference_count": int(item.get("reference_count") or 0),
    }
    if ref_key in item:
        card[ref_key] = item[ref_key]
    if kind == "environment" and "source" in item:
        card["source"] = item["source"]
    return card


def _dataset_read(research_graph, agent_runtime, context, arguments, *, page, human_collaboration=None):
    from meta_research.owners.resource_snapshots import read_snapshot_drawer_view

    arguments = dict(arguments)
    source_quest_ref = arguments.pop("source_quest_ref", None)
    try:
        quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=source_quest_ref,
            human_collaboration=human_collaboration)
        if page:
            result = research_graph.query_datasets(**arguments, quest_ref=quest_ref)
            if result.get("kind") == "register":
                items = [_slim_snapshot_page_card(item, kind="dataset", source_quest_ref=source_quest_ref) for item in result["items"]]
            else:
                items = [_dataset_content_readers(item, source_quest_ref) for item in result["items"]]
            return {**result, "items": items}
        section = arguments.pop("section", "selections")
        offset = arguments.pop("offset", 0)
        limit = arguments.pop("limit", 20)
        query_revision = arguments.pop("query_revision", None)
        if len(arguments) != 1:
            raise SemanticMcpError("dataset_read_ref_invalid", {
                "message": "Provide exactly one of dataset_ref or dataset_reference_ref.",
                "correction": "Use the single reference returned by the dataset directory."})
        field, ref = next(iter(arguments.items()))
        if field == "dataset_ref":
            result = read_snapshot_drawer_view(
                research_graph,
                kind="dataset",
                ref=ref,
                quest_ref=quest_ref,
                section=section,
                offset=offset,
                limit=limit,
                query_revision=query_revision,
                source_quest_ref=source_quest_ref,
            )
            return {"status": "not_found" if result is None else "accepted", "result": result}
        result = research_graph.query_dataset_reference(ref, quest_ref=quest_ref)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {"status": "not_found" if result is None else "accepted",
            "result": None if result is None else _dataset_content_readers(result, source_quest_ref)}


def _bundle_target_operations(
    *,
    advancement_engine: AdvancementEngineInterface,
    research_graph: ResearchGraphInterface,
    research_memory: ResearchMemoryInterface,
    agent_runtime: AgentRuntimeInterface,
) -> tuple[SemanticOperation, ...]:
    target_effects = (_target_work_operations(agent_runtime),)
    return (
        SemanticOperation(
            semantic_operation_id="advancement_engine.bundle_stage_run.observe",
            owning_module="advancement_engine",
            description="Observe the current AE-owned Bundle StageRunRequest.",
            input_schema=_empty_schema(),
            output_schema=_bundle_stage_run_output_schema(),
            handler=lambda context, arguments: _observe_bundle_stage_run(
                advancement_engine, agent_runtime, context, arguments
            ),
        ),
        SemanticOperation(
            semantic_operation_id="agent_runtime.bundle_run_binding.observe",
            owning_module="agent_runtime",
            description="Observe the exact current Bundle Run runtime binding.",
            input_schema=_empty_schema(),
            output_schema=_bundle_run_binding_output_schema(),
            handler=lambda context, arguments: _observe_bundle_run_binding(
                advancement_engine, agent_runtime, context, arguments
            ),
        ),
        *_implementation_content_operations(research_memory, agent_runtime),
        SemanticOperation(
            semantic_operation_id="research_graph.target_launch_request.read",
            owning_module="research_graph",
            description="Read the exact current RG-authored Target launch envelope.",
            input_schema=_target_ref_schema(),
            output_schema=_target_launch_request_output_schema(),
            handler=lambda context, arguments: _read_target_launch_request(
                advancement_engine, research_graph, agent_runtime, context, arguments
            ),
        ),
        *(item for pair in target_effects for item in pair),
        SemanticOperation(
            semantic_operation_id="agent_runtime.target_frontier.read",
            owning_module="agent_runtime",
            description="Read one authoritative compact Target frontier entry.",
            input_schema=_target_ref_schema(),
            output_schema=_target_frontier_output_schema(),
            handler=lambda context, arguments: _read_target_frontier(
                advancement_engine, research_graph, agent_runtime, context, arguments
            ),
        ),
        SemanticOperation(
            semantic_operation_id="agent_runtime.bundle_inbox.read",
            owning_module="agent_runtime",
            description="Read one bounded durable Bundle Inbox batch.",
            input_schema=_bundle_inbox_input_schema(),
            output_schema=_bundle_inbox_output_schema(),
            handler=lambda context, arguments: _read_bundle_inbox(
                agent_runtime, context, arguments
            ),
        ),
    )


def _reasoning_operations(
    *,
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
) -> tuple[SemanticOperation, ...]:
    return (
        SemanticOperation(
            semantic_operation_id=(
                "advancement_engine.reasoning_stage_run.observe"
            ),
            owning_module="advancement_engine",
            description=(
                "Observe the exact current AE Reasoning StageRunRequest and "
                "its AR scope."
            ),
            input_schema=_empty_schema(),
            output_schema=_reasoning_stage_run_output_schema(),
            handler=lambda context, arguments: _observe_reasoning_stage_run(
                advancement_engine,
                agent_runtime,
                context,
                arguments,
            ),
        ),
        SemanticOperation(
            semantic_operation_id="research_memory.reasoning_evidence.read",
            owning_module="research_memory",
            description=(
                "Read bounded, paginated issuer-frozen literature, Plan, and accepted Target "
                "evidence inputs for the current Reasoning Run. Oversized sections include an "
                "exact stage_context.read reader."
            ),
            input_schema=_closed_object(
                {
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
                    "max_bytes": {"type": "integer", "minimum": 1024, "maximum": 32768, "default": 16384},
                },
                required=(),
            ),
            output_schema=_reasoning_evidence_output_schema(),
            handler=lambda context, arguments: _read_reasoning_evidence(
                advancement_engine,
                agent_runtime,
                context,
                arguments,
            ),
        ),
        SemanticOperation(
            semantic_operation_id="research_graph.reasoning_context.read",
            owning_module="research_graph",
            description=(
                "Read the accepted Question, upstream closure, and frozen "
                "research context for the current Reasoning Run."
            ),
            input_schema=_empty_schema(),
            output_schema=_reasoning_context_output_schema(),
            handler=lambda context, arguments: _read_reasoning_context(
                advancement_engine,
                agent_runtime,
                context,
                arguments,
            ),
        ),
    )


def _implementation_content_operations(
    research_memory: ResearchMemoryInterface,
    agent_runtime: AgentRuntimeInterface,
) -> tuple[SemanticOperation, SemanticOperation, SemanticOperation]:
    effect_id = "research_memory.implementation_content.accept"
    reconcile_id = effect_id + ".reconcile"
    effect_schema = _implementation_content_effect_input_schema()
    effect_output = _implementation_content_effect_output_schema()
    return (
        SemanticOperation(
            semantic_operation_id=effect_id,
            owning_module="research_memory",
            description=(
                "Accept one immutable RM Implementation Revision source/content "
                "record with independently subject-bound receipts."
            ),
            input_schema=effect_schema,
            output_schema=effect_output,
            access_mode="effect",
            reconciliation_operation_id=reconcile_id,
            handler=lambda context, arguments: _accept_implementation_content(
                research_memory,
                agent_runtime,
                context,
                arguments,
            ),
        ),
        SemanticOperation(
            semantic_operation_id=reconcile_id,
            owning_module="research_memory",
            description=(
                "Reconcile an RM Implementation Revision acceptance by its "
                "caller-known immutable identity and exact payload."
            ),
            input_schema=effect_schema,
            output_schema=effect_output,
            access_mode="reconcile",
            handler=lambda context, arguments: _reconcile_implementation_content(
                research_memory,
                agent_runtime,
                context,
                arguments,
            ),
        ),
        SemanticOperation(
            semantic_operation_id="research_memory.implementation_content.read",
            owning_module="research_memory",
            description=(
                "Read one immutable RM Implementation Revision content record."
            ),
            input_schema=_implementation_content_read_input_schema(),
            output_schema=_implementation_content_read_output_schema(),
            handler=lambda context, arguments: _read_implementation_content(
                research_memory,
                agent_runtime,
                context,
                arguments,
            ),
        ),
    )


def _target_work_operations(
    agent_runtime: AgentRuntimeInterface,
) -> tuple[SemanticOperation, SemanticOperation]:
    effect_id = "agent_runtime.target_work.request"
    reconcile_id = effect_id + ".reconcile"
    return (
        SemanticOperation(
            semantic_operation_id=effect_id,
            owning_module="agent_runtime",
            description=(
                "Read an opaque ack after Bundle publishes the dispatch's Target launches."
            ),
            input_schema=_target_work_input_schema(),
            output_schema=_target_work_output_schema(),
            access_mode="effect",
            reconciliation_operation_id=reconcile_id,
            handler=lambda context, arguments: _reconcile_target_work(
                agent_runtime, context, arguments
            ),
        ),
        SemanticOperation(
            semantic_operation_id=reconcile_id,
            owning_module="agent_runtime",
            description="Reconcile the exact Target launch bound to this Bundle dispatch.",
            input_schema=_target_work_input_schema(),
            output_schema=_target_work_output_schema(),
            access_mode="reconcile",
            handler=lambda context, arguments: _reconcile_target_work(
                agent_runtime, context, arguments
            ),
        ),
    )


def _root_agent_human_request_operations(
    *,
    agent_runtime: AgentRuntimeInterface,
    research_memory: ResearchMemoryInterface | None,
    research_graph: ResearchGraphInterface | None = None,
) -> tuple[SemanticOperation, ...]:
    (open_id,) = ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS
    return (
        SemanticOperation(
            semantic_operation_id=open_id,
            owning_module="agent_runtime",
            description=(
                "自主完成 Agent 或系统可完成的工作；为确需人类判断、资源或行动的条件打开当前已认证根操作的 HumanRequest，"
                "由 Agent 明确选择 request_kind，服务确定归属和 local waiter；持有该 operation bearer 的参与 Session 可调用。"
                "严禁使用 human_request.open 请求结题确认（Quest 完成审批必须由 Reasoning 直接提交 transition.kind='complete_quest'，自动呈现首页交付确认卡）。"
                "【高风险单工位授权（Q3-slim）】Bundle 根请求高风险 Target 授权时，仅需传 {request_kind: 'capability_authorization', target_ref, reason?, effect_id?}："
                "系统自动从活跃 Bundle frontier 定位目标、冻结 target_spec_hash、缺省派生 effect_id='cap-auth:{target_ref}'，并按逻辑键 (quest_ref, target_ref, target_spec_hash) 跨换代承接已有授权。"
                "通用请求中，capability_authorization 必须提供 required_authorization（capability/destination/duration/exclusions），"
                "其他分类省略该字段；condition.guidance_asset_ref 仅用于 external_material_api_access 或 offline_action，引用已接纳资产版本。"
                "condition.background 记录背景，attempted_work 逐项记录真实 action/result（未尝试用 []），"
                "problem 说明困难或缺少条件，requested_delivery 说明应交付内容，impact 说明后续影响。"
                "这些发起时事实与当前请求修订一起保存，页面与 Markdown/HTML/PDF 共用；导出不补造尝试，不自动提交答复，也不启动助手。"
                "acceptance_conditions 提供 1–32 条非空、去除首尾空格后互不重复的条件。"
                "research_time_extension 为正式阻塞式人类审批（用于向人类正式申请调整规划时间预算）："
                "在 condition.time_extension 提供正数 requested_additional_seconds（系统自动冻结当前预算版本）；"
                "说明已做工作、缺口、后续价值与估计不确定性，等待人类确认批复或拒绝。确认前若发生超时或丢包，沿 effects.reconcile(operation_id='human_request.open', effect_id=... 或 target_ref=...) 对账。"
            ),
            input_schema=_root_human_request_open_input_schema(),
            output_schema=_root_human_request_output_schema(),
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            handler=lambda context, arguments: _open_root_agent_human_request(
                agent_runtime,
                research_memory,
                context,
                arguments,
                research_graph=research_graph,
            ),
            error_descriptions={
                "research_time_extension_invalid": "Supply condition.time_extension with a positive finite requested_additional_seconds. The system freezes the current budget revision behind the gate.",
                "research_time_budget_stale": "The approved budget revision changed. Reconcile via effects.reconcile(operation_id='human_request.open', effect_id=...) first before submitting a new request.",
                "quest_research_time_root_unauthorized": "Only an authenticated Idea, Plan, Bundle, Target or Reasoning root can request time. Supporting roles return the need to their research root.",
                "target_authorization_target_not_found": "Pass a valid high-risk target_ref belonging to the active Bundle frontier.",
                "target_authorization_risk_class_invalid": "Only risk_class='high' Targets require capability_authorization.",
            },
        ),
    )


def _root_agent_acquisition_operations(
    *,
    agent_runtime: AgentRuntimeInterface,
    acquisition_provider: AcquisitionProvider | None,
) -> tuple[SemanticOperation, ...]:
    (request_id,) = ROOT_AGENT_ACQUISITION_OPERATION_IDS
    return (
        SemanticOperation(
            semantic_operation_id=request_id,
            owning_module="agent_runtime",
            description=(
                "Request one bounded full-text batch through the Quest's existing "
                "Acquisition Session. Provider, route, Session and private storage "
                "are selected by the server. New or waiting batches require a configured Provider; "
                "otherwise acquisition_provider_unavailable is returned. An already recorded result "
                "can still be replayed without a Provider; effects.reconcile never invokes one "
                "and returns status='waiting' (with batch_status='running') while an active batch is still executing."
            ),
            input_schema=_root_acquisition_request_input_schema(),
            output_schema=_root_acquisition_output_schema(),
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            handler=lambda context, arguments: _request_root_agent_acquisition(
                agent_runtime,
                acquisition_provider,
                context,
                arguments,
            ),
        ),
    )


def _request_root_agent_acquisition(
    owner: AgentRuntimeInterface,
    provider: AcquisitionProvider | None,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    session_ref = _root_agent_acquisition_session_ref(
        owner,
        context,
        allow_suspended=False,
    )
    request = _root_agent_acquisition_request(
        session_ref=session_ref,
        effect_key=effect_key,
        arguments=arguments,
    )
    try:
        recorded = owner.query_acquisition_request(
            session_ref,
            request.request_id,
        )
        if recorded is not None:
            if recorded.request.identity_payload() != request.identity_payload():
                raise SemanticMcpError("acquisition_request_identity_conflict")
        if recorded is None or recorded.status == "waiting_user":
            if provider is None:
                raise SemanticMcpError("acquisition_provider_unavailable")
            execution = owner.acquire_literature(
                session_ref,
                request,
                provider,
            )
        else:
            execution = recorded
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return _root_agent_acquisition_result(
        effect_id=effect_id,
        execution=execution,
    )


def _reconcile_root_agent_acquisition(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    session_ref = _root_agent_acquisition_session_ref(
        owner,
        context,
        allow_suspended=True,
    )
    request_id = _root_agent_acquisition_request_id(effect_key)
    try:
        row_status, execution = owner.reconcile_acquisition_request(
            session_ref, request_id
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if execution is None:
        if row_status is None:
            return {
                "effect_id": effect_id,
                "request_id": request_id,
                "status": "not_applied",
                "result": None,
            }
        if row_status == "failed":
            return {
                "effect_id": effect_id,
                "request_id": request_id,
                "status": "failed",
                "batch_status": row_status,
            }
        return {
            "effect_id": effect_id,
            "request_id": request_id,
            "status": "waiting",
            "batch_status": row_status,
        }
    return _root_agent_acquisition_result(
        effect_id=effect_id,
        execution=execution,
    )


def _root_agent_acquisition_session_ref(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
    *,
    allow_suspended: bool,
) -> str:
    if context.root_kind is None:
        raise SemanticMcpError("root_agent_acquisition_effect_unauthorized")
    try:
        verify_scope = (
            owner.verify_root_agent_human_request_reconcile_scope
            if allow_suspended
            else owner.verify_root_agent_runtime_scope
        )
        scope = verify_scope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        quest_ref = scope.get("quest_ref")
        acquisition_session_ref = scope.get("acquisition_session_ref")
        if isinstance(quest_ref, str) and quest_ref:
            session = owner.query_acquisition_session(quest_ref=quest_ref)
        elif (
            context.root_kind == "deepfetch"
            and isinstance(acquisition_session_ref, str)
            and acquisition_session_ref
        ):
            session = owner.query_acquisition_session(
                session_ref=acquisition_session_ref
            )
        else:
            raise SemanticMcpError("root_agent_acquisition_effect_unauthorized")
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if session is None:
        raise SemanticMcpError("acquisition_session_not_found")
    return session.session_ref


def _root_agent_acquisition_request(
    *,
    session_ref: str,
    effect_key: str,
    arguments: dict[str, object],
) -> AcquisitionBatchRequest:
    targets = arguments.get("targets")
    if not isinstance(targets, list):
        raise SemanticMcpError("acquisition_target_invalid")
    papers: list[AcquisitionPaper] = []
    for target in targets:
        if not isinstance(target, dict):
            raise SemanticMcpError("acquisition_target_invalid")
        source_urls = target.get("source_urls")
        if not isinstance(source_urls, list):
            raise SemanticMcpError("acquisition_target_invalid")
        papers.append(
            AcquisitionPaper(
                paper_id=cast(str, target["paper_id"]),
                title=cast(str, target["title"]),
                doi=cast(str | None, target.get("doi")),
                arxiv_id=cast(str | None, target.get("arxiv_id")),
                source_urls=tuple(cast(list[str], source_urls)),
            )
        )
    return AcquisitionBatchRequest(
        request_id=_root_agent_acquisition_request_id(effect_key),
        route_policy=ACQUISITION_ROUTE_POLICY,
        papers=tuple(papers),
        session_ref=session_ref,
    )


def _root_agent_acquisition_request_id(effect_key: str) -> str:
    return "mcp_acquisition_" + effect_key.removeprefix("mcp-effect:")


def _root_agent_acquisition_result(
    *,
    effect_id: str,
    execution: AcquisitionBatchExecution,
) -> dict[str, object]:
    papers_by_id = {paper.paper_id: paper for paper in execution.request.papers}
    verified_results: list[AcquisitionItemResult] = []
    for item in execution.results:
        if item.status == "obtained":
            paper = papers_by_id.get(item.paper_id)
            if paper is None:
                raise SemanticMcpError("acquisition_result_identity_mismatch")
            try:
                (item,) = freeze_acquisition_item_artifacts(
                    replace(execution.request, papers=(paper,)),
                    (item,),
                )
            except AcquisitionUnavailable as error:
                if error.code not in {
                    "acquisition_artifact_invalid",
                    "acquisition_artifact_drift",
                }:
                    raise SemanticMcpError(error.code) from error
                item = replace(
                    item,
                    status="missing",
                    path=None,
                    format=None,
                    failure={
                        "code": error.code,
                        "detail": (
                            "Owner 无法重新验证该全文文件；不会返回路径或重放 Provider。"
                        ),
                    },
                    content_sha256=None,
                    content_bytes=None,
                )
        verified_results.append(item)
    return {
        "effect_id": effect_id,
        "request_id": execution.request_id,
        "status": aggregate_batch_status(tuple(verified_results)),
        "results": [
            _root_agent_acquisition_item_result(item)
            for item in verified_results
        ],
    }


def _root_agent_acquisition_item_result(
    item: AcquisitionItemResult,
) -> dict[str, object]:
    result: dict[str, object] = {
        "paper_id": item.paper_id,
        "status": item.status,
    }
    if item.status == "obtained":
        if (
            item.path is None
            or item.format is None
            or item.content_sha256 is None
            or item.content_bytes is None
        ):
            raise SemanticMcpError("acquisition_verified_result_invalid")
        result.update(
            {
                "verified_path": item.path,
                "format": item.format,
                "content_sha256": item.content_sha256,
                "content_bytes": item.content_bytes,
            }
        )
    else:
        if item.failure is None:
            raise SemanticMcpError("acquisition_failure_result_invalid")
        result["failure"] = item.failure
    return result


def _open_q3_slim_capability_authorization(
    owner: AgentRuntimeInterface,
    research_graph: ResearchGraphInterface | None,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    """Q3-slim single-target high-risk authorization: {request_kind, target_ref, reason?, effect_id?}."""
    if context.root_kind != "bundle":
        raise SemanticMcpError("root_agent_human_request_effect_unauthorized")
    raw_target_ref = arguments.get("target_ref")
    if not isinstance(raw_target_ref, str) or not raw_target_ref.strip():
        raise SemanticMcpError("root_agent_human_request_condition_invalid")
    target_ref = raw_target_ref.strip()
    reason = arguments.get("reason")
    reason_text = reason.strip() if isinstance(reason, str) and reason.strip() else ""
    raw_effect_id = arguments.get("effect_id")
    effect_id = (
        raw_effect_id.strip()
        if isinstance(raw_effect_id, str) and raw_effect_id.strip()
        else f"cap-auth:{target_ref}"
    )
    resolved_args = {**arguments, "effect_id": effect_id}
    effect_id, effect_key = _semantic_effect_key(context, resolved_args)
    scope = _root_agent_human_request_scope(owner, context)
    if research_graph is None:
        raise SemanticMcpError("capability_unavailable", {"reason": "research_graph_unavailable"})
    with research_graph._database.read_snapshot() as connection:
        row = connection.execute(
            text(
                "SELECT t.target_ref, t.graph_ref, t.spec_json, t.spec_hash, "
                "g.quest_ref, g.request_ref AS stage_request_ref, g.run_ref "
                "FROM rg_targets t JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "WHERE t.target_ref = :target_ref AND g.quest_ref = :quest_ref"
            ),
            {"target_ref": target_ref, "quest_ref": scope.get("quest_ref")},
        ).first()
    if row is None or str(row.run_ref) != context.run_ref:
        raise SemanticMcpError("target_authorization_target_not_found")
    try:
        spec = json.loads(str(row.spec_json))
    except (TypeError, ValueError) as error:
        raise SemanticMcpError("target_authorization_target_not_found") from error
    if not isinstance(spec, dict) or spec.get("risk_class") != "high":
        raise SemanticMcpError("target_authorization_risk_class_invalid")

    projection = research_graph.query_target_candidate_projection(target_ref=target_ref)
    target_spec_hash = (
        projection.projection_digest
        if projection is not None
        else str(row.spec_hash)
    )
    quest_ref = str(row.quest_ref)
    stage_request_ref = str(row.stage_request_ref)
    graph_ref = str(row.graph_ref)

    # Deduplicate by logical business key (quest_ref, target_ref, target_spec_hash).
    for existing in owner.query_human_requests(quest_ref=quest_ref, include_history=True):
        if existing.get("kind") != "capability_authorization" or existing.get("current") is not True:
            continue
        req_auth = existing.get("required_authorization")
        req_scope = req_auth.get("scope") if isinstance(req_auth, dict) else None
        if (
            isinstance(req_scope, dict)
            and req_scope.get("quest_ref") == quest_ref
            and req_scope.get("target_ref") == target_ref
            and req_scope.get("target_spec_hash") == target_spec_hash
        ):
            waiters = existing.get("direct_waiters") or []
            waiter_ref = (
                waiters[0].get("waiter_ref")
                if waiters and isinstance(waiters[0], dict)
                else f"root_run:{context.run_ref}"
            )
            return {
                "status": str(existing.get("status") or "open"),
                "effect_id": effect_id,
                "request_ref": existing.get("request_ref"),
                "waiter_ref": waiter_ref,
                "request_kind": "capability_authorization",
            }

    generation = _root_human_request_generation(
        owner,
        scope=scope,
        context=context,
        predecessor_request_ref=None,
        request_kind="capability_authorization",
        effect_id=effect_id,
    )
    operation_binding = _root_human_request_operation_binding(
        scope, context, generation=generation
    )
    target_condition = target_execution_assertion(
        quest_ref=quest_ref,
        stage_request_ref=stage_request_ref,
        graph_ref=graph_ref,
        target_ref=target_ref,
        target_spec_hash=target_spec_hash,
        risk_class="high",
    )
    help_context = target_execution_help_context(spec)
    if reason_text:
        help_context = {
            **help_context,
            "problem": reason_text[:4000],
            "impact": reason_text[:4000],
        }
    target_assertion: dict[str, object] = {
        "schema_ref": "meta-research/root-agent-human-request-target/v1",
        "root": {
            "run_kind": scope["run_kind"],
            "run_ref": context.run_ref,
            "attempt_ref": context.attempt_ref,
            "root_session_ref": context.root_session_ref,
            "fence_ref": context.fence_ref,
            "waiter_generation": generation,
        },
        "condition": target_condition,
        "help_context": help_context,
    }
    required_authorization = target_execution_authorization_requirement(
        quest_ref=quest_ref,
        stage_request_ref=stage_request_ref,
        graph_ref=graph_ref,
        target_ref=target_ref,
        target_spec_hash=target_spec_hash,
    )
    try:
        request = owner.open_human_request_effect(
            effect_key=effect_key,
            effect_id=effect_id,
            operation_binding=operation_binding,
            predecessor_request_ref=None,
            request_kind="capability_authorization",
            obligation=_TARGET_AUTHORIZATION_OBLIGATION,
            business_purpose=_TARGET_AUTHORIZATION_PURPOSE,
            target_assertion=target_assertion,
            acceptance_conditions=_TARGET_AUTHORIZATION_ACCEPTANCE_CONDITIONS,
            direct_waiter={
                "waiter_ref": scope["waiter_ref"],
                "generation": generation,
                "target_assertion": target_assertion,
                "wait_scope": "local",
                "other_blockers": [],
            },
            quest_ref=quest_ref,
            required_authorization=required_authorization,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    waiters = request.get("direct_waiters") or []
    waiter_ref = (
        waiters[0].get("waiter_ref")
        if waiters and isinstance(waiters[0], dict)
        else scope["waiter_ref"]
    )
    return {
        "status": str(request.get("status") or "open"),
        "effect_id": effect_id,
        "request_ref": request.get("request_ref"),
        "waiter_ref": waiter_ref,
        "request_kind": "capability_authorization",
    }


def _open_root_agent_human_request(
    owner: AgentRuntimeInterface,
    research_memory: ResearchMemoryInterface | None,
    context: SemanticCallContext,
    arguments: dict[str, object],
    *,
    research_graph: ResearchGraphInterface | None = None,
) -> dict[str, object]:
    if (
        arguments.get("request_kind") == "capability_authorization"
        and "target_ref" in arguments
        and "obligation" not in arguments
    ):
        return _open_q3_slim_capability_authorization(
            owner, research_graph, context, arguments
        )
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    scope = _root_agent_human_request_scope(owner, context)
    command = _root_human_request_command(arguments)
    if command.request_kind == "research_time_extension" and context.root_kind not in {
        "idea", "plan", "bundle", "target", "reasoning",
    }:
        raise SemanticMcpError("quest_research_time_root_unauthorized")
    if (
        command.request_kind == "system_operation_help"
        and command.predecessor_request_ref is not None
    ):
        # Keep the Agent-visible effect identity stable while giving each
        # repeat-failure revision its own replay key and immutable open receipt.
        effect_key = _human_request_successor_effect_key(
            effect_key, command.predecessor_request_ref
        )
    guidance_asset_ref = command.condition.get("guidance_asset_ref")
    if isinstance(guidance_asset_ref, str):
        try:
            guidance = (
                None
                if research_memory is None
                else research_memory.query_asset_version(guidance_asset_ref)
            )
        except OwnerConflict as error:
            raise SemanticMcpError(
                "root_agent_human_request_guidance_invalid"
            ) from error
        if guidance is None:
            raise SemanticMcpError("root_agent_human_request_guidance_invalid")
    try:
        generation = _root_human_request_generation(
            owner,
            scope=scope,
            context=context,
            predecessor_request_ref=command.predecessor_request_ref,
            request_kind=command.request_kind,
            effect_id=effect_id,
        )
    except SemanticMcpError as error:
        # This validation precedes the effect Owner call. Do not turn a known
        # argument rejection into an unresolved business effect.
        raise SemanticMcpError(error.code, {
            **(error.details or {}),
            "execution_stage": "precondition_validation",
            "call_execution": "not_started",
            "effect_status": "not_applied",
            "correction": "Correct the predecessor/effect identity using the original request. This submission was rejected before opening an effect; preserve any earlier uncertain submission unchanged.",
        }) from error
    operation_binding = _root_human_request_operation_binding(
        scope,
        context,
        generation=generation,
    )
    required_authorization = _root_human_request_required_authorization(
        command.required_authorization,
        effect_id=effect_id,
        operation_binding=operation_binding,
    )
    target_assertion = _root_human_request_target(
        scope,
        context,
        command.condition,
        operation_binding=operation_binding,
    )
    _validate_bound_target_authorization(
        target_assertion,
        required_authorization,
    )
    try:
        request = owner.open_human_request_effect(
            effect_key=effect_key,
            effect_id=effect_id,
            operation_binding=operation_binding,
            predecessor_request_ref=command.predecessor_request_ref,
            request_kind=command.request_kind,
            obligation=command.obligation,
            business_purpose=command.business_purpose,
            target_assertion=target_assertion,
            acceptance_conditions=command.acceptance_conditions,
            direct_waiter={
                "waiter_ref": scope["waiter_ref"],
                "generation": generation,
                "target_assertion": target_assertion,
                "wait_scope": "local",
                "other_blockers": [],
            },
            quest_ref=scope.get("quest_ref"),
            required_authorization=required_authorization,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return _root_human_request_result(
        request=request,
        context=context,
    )


def _root_human_request_required_authorization(
    authorization: dict[str, object] | None,
    *,
    effect_id: str,
    operation_binding: dict[str, object],
) -> dict[str, object] | None:
    if authorization is None:
        return None
    if _valid_bound_target_authorization(authorization):
        return authorization
    return {
        "capability": authorization["capability"],
        "scope": {
            "schema_ref": (
                "meta-research/root-human-request-capability-scope/v1"
            ),
            "human_request_effect_id": effect_id,
            "quest_ref": operation_binding["quest_ref"],
            "task_ref": operation_binding["task_ref"],
            "root_session_ref": operation_binding["root_session_ref"],
            "operation_id": operation_binding["operation_id"],
            "attempt_ref": operation_binding["attempt_ref"],
            "generation": operation_binding["generation"],
            "destination": authorization["destination"],
            "duration": authorization["duration"],
            "exclusions": authorization["exclusions"],
        },
    }


def _reconcile_root_agent_human_request(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    predecessor = arguments.get("predecessor_request_ref")
    if isinstance(predecessor, str):
        effect_key = _human_request_successor_effect_key(effect_key, predecessor)
    try:
        request = owner.reconcile_human_request_effect(
            effect_key, follow_current_revision=predecessor is None
        )
    except OwnerConflict as error:
        if error.code == "effect_not_found":
            return {"status": "not_applied", "effect_id": effect_id, "result": None}
        raise SemanticMcpError(error.code, error.details) from error
    if request is None:
        return {"status": "not_applied", "effect_id": effect_id, "result": None}
    open_effect = request.get("open_effect")
    if not isinstance(open_effect, dict) or open_effect.get("effect_id") != effect_id:
        raise SemanticMcpError("human_request_open_effect_invalid")
    return _root_human_request_result(
        request=request,
        context=context,
        reconcile=True,
    )


def _human_request_successor_effect_key(
    logical_effect_key: str, predecessor_request_ref: str
) -> str:
    return "mcp-effect:" + canonical_hash({
        "logical_effect_key": logical_effect_key,
        "predecessor_request_ref": predecessor_request_ref.strip(),
    })


def _root_agent_human_request_scope(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
) -> dict[str, object]:
    if context.root_kind is None:
        raise SemanticMcpError("root_agent_human_request_effect_unauthorized")
    try:
        owner.verify_root_agent_runtime_scope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        return owner.verify_root_agent_human_request_scope(
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def _root_human_request_command(
    arguments: dict[str, object],
) -> _RootHumanRequestCommand:
    request_kind = arguments.get("request_kind")
    obligation = arguments.get("obligation")
    condition = arguments.get("condition")
    acceptance_conditions = arguments.get("acceptance_conditions")
    authorization = arguments.get("required_authorization")
    predecessor_request_ref = arguments.get("predecessor_request_ref")
    target_bound = (
        isinstance(condition, dict)
        and condition.get("schema_ref")
        == "meta-research/root-agent-human-request-target/v1"
    )
    extension = condition.get("time_extension") if isinstance(condition, dict) else None
    if (request_kind == "research_time_extension") != (extension is not None):
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "research_time_extension requires condition.time_extension; other kinds omit it.",
            "correction": "Supply condition.time_extension with a positive finite requested_additional_seconds.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if request_kind == "capability_authorization" and authorization is None:
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "capability_authorization requires required_authorization.",
            "correction": "Describe the exact capability, destination, duration and exclusions being authorized (or target scope for execute_high_risk_target).",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if request_kind != "capability_authorization" and authorization is not None:
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "required_authorization is only valid for request_kind=capability_authorization.",
            "correction": "Omit required_authorization or select request_kind=capability_authorization.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if target_bound and (
        request_kind != "capability_authorization"
        or not _valid_bound_target_authorization(authorization)
    ):
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "Target-bound authorization requests require request_kind=capability_authorization and required_authorization with capability='execute_high_risk_target' and exact target scope.",
            "correction": "Provide matching required_authorization.capability/scope for the target-bound request, or omit target-bound condition fields for a generic request.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if (
        not target_bound
        and request_kind == "capability_authorization"
        and not _valid_generic_human_request_authorization(authorization)
    ):
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "Generic capability_authorization requires required_authorization with capability, destination, duration and exclusions.",
            "correction": "Provide capability, destination, duration and exclusions in required_authorization.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if (
        request_kind not in HUMAN_REQUEST_KINDS
        or not isinstance(obligation, str)
        or not obligation.strip()
        or not isinstance(condition, dict)
        or not condition
        or not _valid_root_human_request_condition(condition)
        or not isinstance(acceptance_conditions, list)
        or not acceptance_conditions
        or len(acceptance_conditions) > 32
        or not all(
            isinstance(item, str) and bool(item.strip())
            for item in acceptance_conditions
        )
        or (
            predecessor_request_ref is not None
            and (
                not isinstance(predecessor_request_ref, str)
                or not predecessor_request_ref.strip()
            )
        )
        or (
            isinstance(condition, dict)
            and "guidance_asset_ref" in condition
            and request_kind
            not in {"external_material_api_access", "offline_action"}
        )
    ):
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments",
            "message": "HumanRequest arguments failed validation (generic requests require condition.impact; target-bound requests require schema_ref, root, condition).",
            "correction": "Fix the invalid field and submit again. This submission did not start an effect.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    normalized_conditions = tuple(
        str(item).strip() for item in acceptance_conditions
    )
    if len(set(normalized_conditions)) != len(normalized_conditions):
        raise SemanticMcpError("root_agent_human_request_condition_invalid", {
            "category": "arguments", "message": "acceptance_conditions must be unique after trimming.",
            "correction": "Remove repeated conditions. This submission did not start an effect.",
            "execution_stage": "before_owner_submission", "call_execution": "not_started", "effect_status": "not_applied",
        })
    if target_bound:
        business_purpose = _TARGET_AUTHORIZATION_PURPOSE
    else:
        raw_purpose = condition.get("problem") or condition.get("background") or obligation
        business_purpose = str(raw_purpose).strip()[:4000] or obligation.strip()[:4000]
    return _RootHumanRequestCommand(
        request_kind=str(request_kind),
        obligation=obligation,
        business_purpose=business_purpose,
        condition=condition,
        acceptance_conditions=normalized_conditions,
        required_authorization=(
            authorization if isinstance(authorization, dict) else None
        ),
        predecessor_request_ref=(
            predecessor_request_ref.strip()
            if isinstance(predecessor_request_ref, str)
            else None
        ),
    )


def _valid_generic_human_request_authorization(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {
            "capability",
            "destination",
            "duration",
            "exclusions",
        }
        and all(
            isinstance(value.get(name), str) and bool(value.get(name))
            for name in ("capability", "destination", "duration")
        )
        and isinstance(value.get("exclusions"), list)
        and all(
            isinstance(item, str) and bool(item)
            for item in cast(list[object], value.get("exclusions"))
        )
    )


def _valid_root_human_request_authorization(value: object) -> bool:
    return _valid_bound_target_authorization(value) or _valid_generic_human_request_authorization(value)


def _valid_time_extension(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"requested_additional_seconds"}
        and type(value["requested_additional_seconds"]) in {int, float}
        and math.isfinite(value["requested_additional_seconds"])
        and 0 < value["requested_additional_seconds"] <= 9_007_199_254_740_991
    )


def _valid_root_human_request_condition(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    help_fields = {"background", "attempted_work", "problem", "requested_delivery"}
    allowed_generic = {"impact", "safe_response", *help_fields, "guidance_asset_ref", "time_extension"}
    if "impact" in value and set(value) <= allowed_generic:
        return (
            isinstance(value.get("impact"), str)
            and bool(value.get("impact"))
            and (
                "safe_response" not in value
                or isinstance(value.get("safe_response"), str)
                and bool(value.get("safe_response"))
            )
            and all(
                name not in value
                or isinstance(value[name], str) and bool(value[name].strip())
                for name in ("background", "problem", "requested_delivery")
            )
            and (
                "attempted_work" not in value
                or isinstance(value["attempted_work"], list)
                and len(value["attempted_work"]) <= 32
                and all(
                    isinstance(attempt, dict)
                    and set(attempt) == {"action", "result"}
                    and all(
                        isinstance(attempt[name], str) and bool(attempt[name].strip())
                        for name in ("action", "result")
                    )
                    for attempt in value["attempted_work"]
                )
            )
            and (
                "guidance_asset_ref" not in value
                or isinstance(value.get("guidance_asset_ref"), str)
                and bool(value.get("guidance_asset_ref"))
            )
            and (
                "time_extension" not in value or _valid_time_extension(value["time_extension"])
            )
        )
    if set(value) - {"help_context"} != {"schema_ref", "root", "condition"}:
        return False
    if "help_context" in value and not _valid_root_human_request_condition(value["help_context"]):
        return False
    root = value.get("root")
    target = value.get("condition")
    return (
        value.get("schema_ref")
        == "meta-research/root-agent-human-request-target/v1"
        and isinstance(root, dict)
        and set(root)
        == {
            "run_kind",
            "run_ref",
            "attempt_ref",
            "root_session_ref",
            "fence_ref",
            "waiter_generation",
        }
        and root.get("run_kind") == "bundle_stage"
        and all(
            isinstance(root.get(name), str) and bool(root.get(name))
            for name in (
                "run_ref",
                "attempt_ref",
                "root_session_ref",
                "fence_ref",
            )
        )
        and isinstance(root.get("waiter_generation"), int)
        and not isinstance(root.get("waiter_generation"), bool)
        and cast(int, root.get("waiter_generation")) >= 1
        and isinstance(target, dict)
        and set(target)
        == {
            "schema_ref",
            "operation",
            "quest_ref",
            "stage_request_ref",
            "graph_ref",
            "target_ref",
            "target_spec_hash",
            "risk_class",
        }
        and target.get("schema_ref")
        == "meta-research/target-execution-assertion/v1"
        and target.get("operation") == "execute_target"
        and target.get("risk_class") == "high"
        and all(
            isinstance(target.get(name), str) and bool(target.get(name))
            for name in (
                "quest_ref",
                "stage_request_ref",
                "graph_ref",
                "target_ref",
                "target_spec_hash",
            )
        )
        and len(cast(str, target.get("target_spec_hash"))) == 64
    )


def _valid_bound_target_authorization(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {"capability", "scope"}:
        return False
    scope = value.get("scope")
    return (
        value.get("capability") == "execute_high_risk_target"
        and isinstance(scope, dict)
        and set(scope)
        == {
            "authorization_mode",
            "quest_ref",
            "stage_request_ref",
            "graph_ref",
            "target_ref",
            "target_spec_hash",
        }
        and scope.get("authorization_mode") == "single_target"
        and all(
            isinstance(scope.get(name), str) and bool(scope.get(name))
            for name in (
                "quest_ref",
                "stage_request_ref",
                "graph_ref",
                "target_ref",
                "target_spec_hash",
            )
        )
        and len(cast(str, scope.get("target_spec_hash"))) == 64
    )


def _validate_bound_target_authorization(
    target_assertion: dict[str, object],
    required_authorization: dict[str, object] | None,
) -> None:
    target = target_assertion.get("condition")
    if (
        target_assertion.get("schema_ref")
        != "meta-research/root-agent-human-request-target/v1"
        or not isinstance(target, dict)
        or target.get("schema_ref")
        != "meta-research/target-execution-assertion/v1"
    ):
        return
    expected = target_execution_authorization_requirement(
        quest_ref=cast(str, target["quest_ref"]),
        stage_request_ref=cast(str, target["stage_request_ref"]),
        graph_ref=cast(str, target["graph_ref"]),
        target_ref=cast(str, target["target_ref"]),
        target_spec_hash=cast(str, target["target_spec_hash"]),
    )
    if required_authorization != expected:
        raise SemanticMcpError("root_agent_human_request_condition_invalid")


def _root_human_request_generation(
    owner: AgentRuntimeInterface,
    *,
    scope: dict[str, object],
    context: SemanticCallContext,
    predecessor_request_ref: str | None,
    request_kind: str,
    effect_id: str,
) -> int:
    generation = scope.get("waiter_generation")
    if not isinstance(generation, int) or isinstance(generation, bool):
        raise SemanticMcpError("root_agent_human_request_scope_invalid")
    if predecessor_request_ref is None:
        return generation
    predecessor = owner.query_human_request(predecessor_request_ref)
    if predecessor is not None:
        prior_effect = predecessor.get("open_effect")
        prior_binding = (
            prior_effect.get("operation_binding")
            if isinstance(prior_effect, dict) else None
        )
        if (
            not isinstance(prior_binding, dict)
            or prior_binding.get("quest_ref") != scope.get("quest_ref")
            or prior_binding.get("task_ref") != context.run_ref
            or prior_binding.get("root_session_ref") != context.root_session_ref
        ):
            raise SemanticMcpError("human_request_predecessor_invalid")
    if predecessor is not None and request_kind == "system_operation_help":
        prior_effect = predecessor.get("open_effect")
        if (
            predecessor.get("kind") == "system_operation_help"
            and isinstance(prior_effect, dict)
            and prior_effect.get("effect_id") != effect_id
        ):
            raise SemanticMcpError("human_request_predecessor_invalid", {
                "field": "effect_id",
                "expected_effect_id": prior_effect.get("effect_id"),
                "predecessor_request_ref": predecessor_request_ref,
                "message": "A repeat system failure continues the predecessor's effect_id. An unrelated new request does not name that predecessor.",
            })
    waiters = None if predecessor is None else predecessor.get("direct_waiters")
    if (
        not isinstance(waiters, list)
        or len(waiters) != 1
        or not isinstance(waiters[0], dict)
        or not isinstance(waiters[0].get("generation"), int)
        or isinstance(waiters[0].get("generation"), bool)
    ):
        raise SemanticMcpError("human_request_predecessor_invalid")
    return max(generation, int(waiters[0]["generation"]) + 1)


def _root_human_request_operation_binding(
    scope: dict[str, object],
    context: SemanticCallContext,
    *,
    generation: int,
) -> dict[str, object]:
    if context.root_kind is None:
        raise SemanticMcpError("root_agent_human_request_effect_unauthorized")
    quest_ref = scope.get("quest_ref")
    initialized_deepfetch = (
        context.root_kind == "deepfetch"
        and scope.get("run_kind") == "deepfetch"
        and isinstance(scope.get("initialization_id"), str)
        and bool(scope["initialization_id"])
        and isinstance(scope.get("acquisition_session_ref"), str)
        and bool(scope["acquisition_session_ref"])
    )
    pre_quest = quest_ref is None and (
        context.root_kind == "acquisition" or initialized_deepfetch
    )
    if not pre_quest and (not isinstance(quest_ref, str) or not quest_ref):
        raise SemanticMcpError("root_agent_human_request_scope_invalid")
    return {
        "quest_ref": quest_ref,
        "task_ref": context.run_ref,
        "root_session_ref": context.root_session_ref,
        "operation_id": ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
        "attempt_ref": context.attempt_ref,
        "generation": generation,
        "request_owner": "agent_runtime",
        "root_kind": context.root_kind,
        "phase": context.phase,
        "fence_ref": context.fence_ref,
        "runtime_binding_hash": context.capability_binding_hash,
    }


def _root_human_request_target(
    scope: dict[str, object],
    context: SemanticCallContext,
    condition: dict[str, object],
    *,
    operation_binding: dict[str, object],
) -> dict[str, object]:
    if condition.get("schema_ref") == (
        "meta-research/root-agent-human-request-target/v1"
    ):
        expected_root = {
            "run_kind": scope["run_kind"],
            "run_ref": context.run_ref,
            "attempt_ref": context.attempt_ref,
            "root_session_ref": context.root_session_ref,
            "fence_ref": context.fence_ref,
            "waiter_generation": operation_binding["generation"],
        }
        target = condition.get("condition")
        if (
            context.root_kind != "bundle"
            or condition.get("root") != expected_root
            or not isinstance(target, dict)
            or target.get("schema_ref")
            != "meta-research/target-execution-assertion/v1"
            or target.get("operation") != "execute_target"
            or target.get("quest_ref") != scope.get("quest_ref")
            or target.get("risk_class") != "high"
        ):
            raise SemanticMcpError("root_agent_human_request_condition_invalid")
        return condition
    root = {
        "run_kind": scope["run_kind"],
        "run_ref": context.run_ref,
        "attempt_ref": context.attempt_ref,
        "root_session_ref": context.root_session_ref,
        "fence_ref": context.fence_ref,
        "waiter_generation": operation_binding["generation"],
        "root_kind": operation_binding["root_kind"],
        "phase": operation_binding["phase"],
        "operation_id": operation_binding["operation_id"],
        "request_owner": operation_binding["request_owner"],
    }
    if isinstance(scope.get("target_ref"), str):
        root["target_ref"] = scope["target_ref"]
    return {
        "schema_ref": "meta-research/root-agent-human-request-target/v1",
        "root": root,
        "condition": condition,
    }


def _root_human_request_result(
    *,
    request: dict[str, object],
    context: SemanticCallContext,
    reconcile: bool = False,
) -> dict[str, object]:
    waiters = request.get("direct_waiters")
    open_effect = request.get("open_effect")
    binding = (
        None
        if not isinstance(open_effect, dict)
        else open_effect.get("operation_binding")
    )
    task_yield = (
        None if not isinstance(open_effect, dict) else open_effect.get("yield")
    )
    receipt = (
        None if not isinstance(open_effect, dict) else open_effect.get("receipt")
    )
    if (
        request.get("issuer") != "agent_runtime"
        or not isinstance(open_effect, dict)
        or not isinstance(binding, dict)
        or not isinstance(task_yield, dict)
        or not isinstance(receipt, dict)
        or not isinstance(waiters, list)
        or len(waiters) != 1
        or not isinstance(waiters[0], dict)
        or waiters[0].get("waiter_ref") != task_yield.get("waiter_ref")
        or waiters[0].get("generation") != binding.get("generation")
        or open_effect.get("effect_id") is None
        or receipt.get("kind") != "human_request_open"
        or receipt.get("subject_ref") != request.get("request_ref")
        or binding.get("request_owner") != "agent_runtime"
        or binding.get("task_ref") != context.run_ref
        or binding.get("root_session_ref") != context.root_session_ref
        or binding.get("root_kind") != context.root_kind
        or binding.get("operation_id")
        != ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0]
        or not reconcile
        and request.get("kind") != "capability_authorization"
        and (
            binding.get("attempt_ref") != context.attempt_ref
            or binding.get("fence_ref") != context.fence_ref
            or binding.get("runtime_binding_hash")
            != context.capability_binding_hash
            or binding.get("phase") != context.phase
        )
    ):
        raise SemanticMcpError("root_agent_human_request_artifact_invalid")
    request_status = request.get("status")
    waiter_status = waiters[0].get("status")
    if (
        not isinstance(request.get("request_ref"), str)
        or not isinstance(request_status, str)
        or not isinstance(waiter_status, str)
    ):
        raise SemanticMcpError("root_agent_human_request_artifact_invalid")
    if waiter_status == "consumed":
        resume_requirement = "consumed"
    elif waiter_status == "released":
        resume_requirement = "owner_validation_released"
    elif waiter_status == "blocked" and request_status == "satisfied":
        resume_requirement = "owner_validation_required"
    elif waiter_status == "blocked" and request_status == "open":
        resume_requirement = "human_response_required"
    else:
        resume_requirement = "closed"
    predecessor_request_ref = request.get("predecessor_request_ref")
    successor_request_ref = request.get("successor_request_ref")
    lineage: dict[str, object] = {}
    if isinstance(predecessor_request_ref, str):
        lineage["predecessor_request_ref"] = predecessor_request_ref
    if isinstance(successor_request_ref, str):
        lineage["successor_request_ref"] = successor_request_ref
    result = {
        "status": "condition_reported",
        "effect_id": open_effect["effect_id"],
        "request_ref": request["request_ref"],
        "request_owner": "agent_runtime",
        "operation_binding": binding,
        "waiter": {
            "waiter_ref": waiters[0]["waiter_ref"],
            "generation": waiters[0]["generation"],
        },
        "task_yield": task_yield,
        "receipt": receipt,
        "lineage": lineage,
        "condition": {
            "schema_ref": "meta-research/blocking-human-request-condition/v1",
            "code": "blocking_human_request",
            "request_ref": request["request_ref"],
            "request_kind": request["kind"],
            "request_status": request_status,
            "waiter_status": waiter_status,
            "resume_requirement": resume_requirement,
        },
    }
    resolution = _root_human_request_resolution(request)
    if resolution is not None:
        result["resolution"] = resolution
    return result


def _root_human_request_resolution(
    request: dict[str, object],
) -> dict[str, object] | None:
    """Expose the exact safe Response used by the issuing Owner's disposition."""

    evaluation = request.get("evaluation")
    disposition = request.get("disposition")
    responses = request.get("responses")
    if (
        request.get("status") not in {"satisfied", "unsatisfied", "declined"}
        or not isinstance(evaluation, dict)
        or not isinstance(disposition, dict)
        or not isinstance(responses, list)
        or disposition.get("decision") != request.get("status")
    ):
        return None
    response_refs = evaluation.get("response_refs")
    evidence_refs = evaluation.get("accepted_evidence_refs")
    reason = evaluation.get("reason")
    if (
        not isinstance(response_refs, list)
        or not response_refs
        or not isinstance(evidence_refs, list)
        or not isinstance(reason, dict)
        or not isinstance(reason.get("code"), str)
    ):
        raise SemanticMcpError("root_agent_human_request_artifact_invalid")
    selected = next(
        (
            response
            for response in reversed(responses)
            if isinstance(response, dict)
            and response.get("response_ref") in response_refs
        ),
        None,
    )
    if (
        selected is None
        or not isinstance(selected.get("response_ref"), str)
        or selected.get("decision") not in {"provided", "declined", "deferred"}
        or not isinstance(selected.get("facts"), dict)
        or not isinstance(selected.get("note"), str)
        or any(not isinstance(item, str) for item in evidence_refs)
    ):
        raise SemanticMcpError("root_agent_human_request_artifact_invalid")
    return {
        "response_ref": selected["response_ref"],
        "decision": selected["decision"],
        "facts": selected["facts"],
        "note": selected["note"],
        "disposition": disposition["decision"],
        "reason_code": reason["code"],
        "accepted_evidence_refs": evidence_refs,
        **({"delivery": selected["delivery"]} if "delivery" in selected else {}),
        **({"time_budget_approval": selected["time_budget_approval"]} if "time_budget_approval" in selected else {}),
    }


def effects_reconcile_operation(
    *,
    agent_runtime: AgentRuntimeInterface | None = None,
    research_graph: ResearchGraphInterface | None = None,
    research_memory: ResearchMemoryInterface | None = None,
    human_collaboration: HumanCollaborationInterface | None = None,
) -> SemanticOperation:
    """Build the unified read-only `effects.reconcile` SemanticOperation for a gateway."""

    return SemanticOperation(
        semantic_operation_id="effects.reconcile",
        owning_module="harness",
        description=(
            "Unified pure read-only effect reconciliation for all active write effects. "
            "Supply the original operation_id and effect_id; pass optional predecessor_request_ref "
            "only for human_request.open or delivery_ref only for human_guidance.read/feedback."
        ),
        input_schema=_effects_reconcile_input_schema(),
        output_schema={"type": "object"},
        access_mode="reconcile",
        handler=lambda context, arguments: _dispatch_effects_reconcile(
            context=context,
            arguments=arguments,
            agent_runtime=agent_runtime,
            research_graph=research_graph,
            research_memory=research_memory,
            human_collaboration=human_collaboration,
        ),
    )


def _snapshot_operation(
    owner_name: str,
    query_snapshot: Callable[[], OwnerSnapshot],
) -> SemanticOperation:
    return SemanticOperation(
        semantic_operation_id=f"{owner_name}.snapshot.read",
        owning_module=owner_name,
        description=f"Read the current public {owner_name} Owner snapshot.",
        input_schema=_empty_schema(),
        output_schema={
            "type": "object",
            "required": ["owner", "status", "revision", "facts"],
            "properties": {
                "owner": _string(),
                "status": _string(),
                "revision": {"type": "integer"},
                "facts": {"type": "object"},
            },
            "additionalProperties": False,
        },
        handler=lambda _context, _arguments: {
            "owner": owner_name,
            **query_snapshot().as_public_dict(),
        },
    )


def _verify_bundle_scope(
    owner: AgentRuntimeInterface, context: SemanticCallContext
) -> None:
    try:
        owner.verify_bundle_runtime_scope(
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
    except OwnerConflict as error:
        raise SemanticMcpError("semantic_call_scope_stale") from error


def _bundle_stage_run(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
) -> tuple[object, BundleStageRun]:
    _verify_bundle_scope(agent_runtime, context)
    managed = agent_runtime.query_managed_run(context.run_ref)
    cycle_ref = None if managed is None else managed.get("cycle_ref")
    if (
        managed is None
        or managed.get("run_kind") != "bundle_stage"
        or managed.get("attempt_ref") != context.attempt_ref
        or managed.get("root_session_ref") != context.root_session_ref
        or managed.get("fence_ref") != context.fence_ref
        or not isinstance(cycle_ref, str)
    ):
        raise SemanticMcpError("semantic_call_scope_stale")
    request = advancement_engine.query_bundle_stage_request(cycle_ref)
    if request is None:
        raise SemanticMcpError("bundle_stage_run_unavailable")
    run = agent_runtime.query_bundle_stage_run(request.request_ref)
    if run is None or (
        run.run_ref != context.run_ref
        or run.attempt_ref != context.attempt_ref
        or run.root_session_ref != context.root_session_ref
        or run.fence_ref != context.fence_ref
        or run.runtime_binding_hash != context.capability_binding_hash
    ):
        raise SemanticMcpError("semantic_call_scope_stale")
    return request, run


def _observe_bundle_stage_run(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    _arguments: dict[str, object],
) -> dict[str, object]:
    request, _run = _bundle_stage_run(advancement_engine, agent_runtime, context)
    accepted = request.accepted_formal_plan
    if accepted is None:
        raise SemanticMcpError("bundle_formal_plan_binding_unavailable")
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "cycle_ref": request.cycle_ref,
        "stage": request.stage,
        "epoch": request.epoch,
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "formal_plan_ref": accepted.formal_plan_ref,
        "formal_plan_content_hash": accepted.plan_document_hash,
        "request_receipt": request.receipt.as_public_dict(),
    }


def _observe_bundle_run_binding(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    _arguments: dict[str, object],
) -> dict[str, object]:
    request, run = _bundle_stage_run(advancement_engine, agent_runtime, context)
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "run_ref": run.run_ref,
        "attempt_ref": run.attempt_ref,
        "root_session_ref": run.root_session_ref,
        "fence_ref": run.fence_ref,
        "run_status": run.status,
        "runtime_binding_hash": run.runtime_binding_hash,
        "runtime_binding": run.runtime_binding.as_dict(),
    }


def _reasoning_stage_run(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
):
    try:
        agent_runtime.verify_reasoning_runtime_scope(
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
    except OwnerConflict as error:
        raise SemanticMcpError("semantic_call_scope_stale") from error
    managed = agent_runtime.query_managed_run(context.run_ref)
    cycle_ref = None if managed is None else managed.get("cycle_ref")
    if (
        managed is None
        or managed.get("run_kind") != "reasoning_stage"
        or managed.get("attempt_ref") != context.attempt_ref
        or managed.get("root_session_ref") != context.root_session_ref
        or managed.get("fence_ref") != context.fence_ref
        or not isinstance(cycle_ref, str)
    ):
        raise SemanticMcpError("semantic_call_scope_stale")
    request = advancement_engine.query_reasoning_stage_request(cycle_ref)
    if request is None:
        raise SemanticMcpError("reasoning_stage_run_unavailable")
    run = agent_runtime.query_reasoning_stage_run(request.request_ref)
    if run is None or (
        run.run_ref != context.run_ref
        or run.attempt_ref != context.attempt_ref
        or run.root_session_ref != context.root_session_ref
        or run.fence_ref != context.fence_ref
        or run.runtime_binding_hash != context.capability_binding_hash
    ):
        raise SemanticMcpError("semantic_call_scope_stale")
    return request, run


def _observe_reasoning_stage_run(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    _arguments: dict[str, object],
) -> dict[str, object]:
    request, run = _reasoning_stage_run(
        advancement_engine, agent_runtime, context
    )
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "cycle_ref": request.cycle_ref,
        "stage": request.stage,
        "epoch": request.epoch,
        "context_pack_ref": request.context_pack_ref,
        "context_pack_hash": request.context_pack_hash,
        "request_receipt": request.receipt.as_public_dict(),
        "run_ref": run.run_ref,
        "attempt_ref": run.attempt_ref,
        "root_session_ref": run.root_session_ref,
        "fence_ref": run.fence_ref,
        "runtime_binding_hash": run.runtime_binding_hash,
    }


def _bounded_reasoning_section(
    value: object, *, budget: int, context_pack_ref: str, path: list[str]
) -> tuple[object, bool]:
    raw = canonical_json(value).encode("utf-8")
    if len(raw) <= budget:
        return value, False
    reader = {
        "operation": "research_memory.stage_context.read",
        "context_pack_ref": context_pack_ref,
        "source": "context_pack",
        "path": path,
        "offset": 0,
        "limit": 8192,
    }
    if isinstance(value, dict):
        return {
            "summary_only": True,
            "source_utf8_bytes": len(raw),
            "field_names": sorted(str(k) for k in list(value)[:16]),
            "field_count": len(value),
            "reader": reader,
        }, True
    return {
        "summary_only": True,
        "source_utf8_bytes": len(raw),
        "reader": reader,
    }, True


def _read_reasoning_evidence(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    request, _run = _reasoning_stage_run(
        advancement_engine, agent_runtime, context
    )
    offset = arguments.get("offset", 0)
    limit = arguments.get("limit", 8)
    max_bytes = arguments.get("max_bytes", 16384)
    if (
        type(offset) is not int or offset < 0
        or type(limit) is not int or not 1 <= limit <= 32
        or type(max_bytes) is not int or not 1024 <= max_bytes <= 32768
    ):
        raise SemanticMcpError("reasoning_evidence_query_invalid")
    pack = request.context_pack
    section_budget = max(512, max_bytes // 4)
    lit_value, lit_truncated = _bounded_reasoning_section(
        pack["question_literature_input"],
        budget=section_budget,
        context_pack_ref=request.context_pack_ref,
        path=["question_literature_input"],
    )
    plan_value, plan_truncated = _bounded_reasoning_section(
        pack["plan_evidence_input"],
        budget=section_budget,
        context_pack_ref=request.context_pack_ref,
        path=["plan_evidence_input"],
    )
    all_closures = list(pack["accepted_target_commit_closures"])
    total_commits = len(all_closures)
    used_bytes = (
        len(canonical_json(lit_value).encode("utf-8"))
        + len(canonical_json(plan_value).encode("utf-8"))
        + 512
    )
    remaining_budget = max(512, max_bytes - used_bytes)
    page_items: list[object] = []
    truncated = lit_truncated or plan_truncated
    consumed = 0
    for idx, item in enumerate(all_closures[offset : offset + limit]):
        item_bytes = len(canonical_json(item).encode("utf-8"))
        if item_bytes <= remaining_budget:
            page_items.append(item)
            remaining_budget -= item_bytes + 1
            consumed += 1
        elif consumed == 0:
            summarized, _ = _bounded_reasoning_section(
                item,
                budget=max(256, remaining_budget),
                context_pack_ref=request.context_pack_ref,
                path=["accepted_target_commit_closures", str(offset + idx)],
            )
            page_items.append(summarized)
            truncated = True
            consumed += 1
            break
        else:
            truncated = True
            break
    next_offset = (
        offset + consumed if offset + consumed < total_commits else None
    )
    if next_offset is not None:
        truncated = True
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "context_pack_hash": request.context_pack_hash,
        "question_literature_input": lit_value,
        "plan_evidence_input": plan_value,
        "accepted_target_commit_closures": page_items,
        "offset": offset,
        "limit": limit,
        "total_target_commits": total_commits,
        "shown_target_commits": len(page_items),
        "next_offset": next_offset,
        "truncated": truncated,
        "exact_reader": {
            "operation": "research_memory.stage_context.read",
            "context_pack_ref": request.context_pack_ref,
            "source": "context_pack",
            "path": [],
            "offset": 0,
            "limit": 8192,
        },
    }


def _read_reasoning_context(
    advancement_engine: AdvancementEngineInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    _arguments: dict[str, object],
) -> dict[str, object]:
    request, _run = _reasoning_stage_run(
        advancement_engine, agent_runtime, context
    )
    pack = request.context_pack
    return {
        "status": "current",
        "request_ref": request.request_ref,
        "context_pack_hash": request.context_pack_hash,
        "accepted_question_binding": pack["accepted_question_binding"],
        "upstream_stage_closure": pack["upstream_stage_closure"],
        "research_context": pack["research_context"],
    }


def _accept_implementation_content(
    research_memory: ResearchMemoryInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    _verify_bundle_scope(agent_runtime, context)
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    try:
        accepted = research_memory.accept_implementation_content(
            **_implementation_content_arguments(arguments),
            idempotency_key=effect_key,
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    _require_exact_implementation_content(accepted, arguments)
    return {
        "status": "effect_confirmed",
        "effect_id": effect_id,
        "accepted": _implementation_content_public(accepted),
    }


def _reconcile_implementation_content(
    research_memory: ResearchMemoryInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    _verify_bundle_scope(agent_runtime, context)
    effect_id, _effect_key = _semantic_effect_key(context, arguments)
    try:
        accepted = research_memory.query_implementation_content(
            str(arguments["implementation_revision_ref"])
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if accepted is None:
        return {"status": "unknown_outcome", "effect_id": effect_id}
    _require_exact_implementation_content(accepted, arguments)
    return {
        "status": "effect_confirmed",
        "effect_id": effect_id,
        "accepted": _implementation_content_public(accepted),
    }


def _read_implementation_content(
    research_memory: ResearchMemoryInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    _verify_bundle_scope(agent_runtime, context)
    try:
        accepted = research_memory.query_implementation_content(
            str(arguments["implementation_revision_ref"])
        )
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    if accepted is None:
        return {"status": "absent"}
    return {
        "status": "present",
        "accepted": _implementation_content_public(accepted),
    }


def _implementation_content_arguments(
    arguments: dict[str, object],
) -> dict[str, object]:
    return {
        "source_ref": str(arguments["source_ref"]),
        "exact_version_ref": str(arguments["exact_version_ref"]),
        "implementation_revision_ref": str(
            arguments["implementation_revision_ref"]
        ),
        "verification_evidence_ref": str(arguments["verification_evidence_ref"]),
        "license_ref": arguments.get("license_ref"),
        "source_content_hash_ref": arguments.get("source_content_hash_ref"),
        "patch_ref": arguments.get("patch_ref"),
    }


def _require_exact_implementation_content(
    accepted: object,
    arguments: dict[str, object],
) -> None:
    expected = _implementation_content_arguments(arguments)
    fields = [name for name, value in expected.items() if getattr(accepted, name) != value]
    if fields:
        raise SemanticMcpError("implementation_content_reconciliation_conflict", {
            "fields": fields,
            "message": "These fields differ from the accepted implementation content.",
            "correction": "Reconcile with the original submission; keep its accepted revision and payload.",
        })
    expected_content = {
        name: expected[name]
        for name in (
            "source_ref",
            "exact_version_ref",
            "implementation_revision_ref",
            "license_ref",
            "source_content_hash_ref",
            "patch_ref",
        )
    }
    if (
        accepted.content != expected_content
        or accepted.content_hash_ref != canonical_hash(expected_content)
        or accepted.source_verification_receipt.subject_ref
        != accepted.exact_version_ref
        or accepted.content_acceptance_receipt.subject_ref
        != accepted.content_hash_ref
    ):
        raise SemanticMcpError("implementation_content_reconciliation_conflict", {
            "message": "Accepted content, hash or receipts do not match the exact binding.",
            "correction": "Inspect the retained content and receipts; keep the original submission unchanged.",
        })


def _implementation_content_public(accepted: object) -> dict[str, object]:
    value: dict[str, object] = {
        "implementation_revision_ref": accepted.implementation_revision_ref,
        "source_ref": accepted.source_ref,
        "exact_version_ref": accepted.exact_version_ref,
        "verification_evidence_ref": accepted.verification_evidence_ref,
        "content_json": canonical_json(accepted.content),
        "content_hash_ref": accepted.content_hash_ref,
        "accepted_at": accepted.accepted_at,
        "source_verification_receipt": (
            accepted.source_verification_receipt.as_public_dict()
        ),
        "content_acceptance_receipt": (
            accepted.content_acceptance_receipt.as_public_dict()
        ),
    }
    for name in ("license_ref", "source_content_hash_ref", "patch_ref"):
        item = getattr(accepted, name)
        if item is not None:
            value[name] = item
    return value


def _verify_bundle_read_target(
    advancement_engine: AdvancementEngineInterface,
    research_graph: ResearchGraphInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    target_ref: str,
) -> None:
    request, run = _bundle_stage_run(advancement_engine, agent_runtime, context)
    graph = research_graph.query_target_graph(request.request_ref)
    if (graph is None or graph.run_ref != run.run_ref or graph.request_ref != request.request_ref
            or not any(target.target_ref == target_ref for target in graph.targets)):
        raise SemanticMcpError("target_outside_bundle_graph")


def _read_target_launch_request(
    advancement_engine: AdvancementEngineInterface,
    research_graph: ResearchGraphInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    target_ref = str(arguments["target_ref"])
    _verify_bundle_read_target(advancement_engine, research_graph, agent_runtime, context, target_ref)
    try:
        request = research_graph.query_target_launch_request(target_ref)
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    try:
        validate_target_launch_request(request)
    except BundleProtocolError as error:
        raise SemanticMcpError("target_launch_request_invalid") from error
    return {"status": "current", "request": _launch_request_public(request)}


def _reconcile_target_work(
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    _verify_bundle_scope(agent_runtime, context)
    effect_id, _effect_key = _semantic_effect_key(context, arguments)
    target_ref = str(arguments["target_ref"])
    decision_ref = str(arguments["dispatch_decision_ref"])
    _verify_target_dispatch(
        agent_runtime, context, target_ref=target_ref, decision_ref=decision_ref,
    )
    launch = agent_runtime.query_admitted_target_launch(target_ref)
    if launch is None:
        return {"status": "unknown_outcome", "effect_id": effect_id}
    if launch.dispatch_decision_ref != decision_ref:
        raise SemanticMcpError("target_work_dispatch_invalid")
    ack = launch.ack
    return {
        "status": "effect_confirmed",
        "effect_id": effect_id,
        "target_ref": ack.target_ref,
        "operation_ref": ack.operation_ref,
    }


def _verify_target_dispatch(
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    *,
    target_ref: str,
    decision_ref: str,
) -> None:
    matches = tuple(
        decision
        for decision in agent_runtime.query_bundle_dispatch_decisions(context.run_ref)
        if decision.decision_ref == decision_ref
    )
    if len(matches) != 1:
        raise SemanticMcpError("target_work_dispatch_invalid")
    decision = matches[0]
    if (
        decision.run_ref != context.run_ref
        or decision.attempt_ref != context.attempt_ref
        or decision.fence_ref != context.fence_ref
        or decision.action != "dispatch"
        or target_ref not in decision.selected_target_refs
    ):
        raise SemanticMcpError("target_work_dispatch_invalid")


def _read_target_frontier(
    advancement_engine: AdvancementEngineInterface,
    research_graph: ResearchGraphInterface,
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    target_ref = str(arguments["target_ref"])
    _verify_bundle_read_target(advancement_engine, research_graph, agent_runtime, context, target_ref)
    entry = agent_runtime.query_target_frontier_entry(target_ref)
    if entry is None:
        return {"status": "absent"}
    if entry.state == "terminal":
        # AR verified the entry against the sealed launch. Once RG commits
        # the result, a new launch request for this Target is no longer valid.
        commit = research_graph.query_target_frontier_commit_transition(target_ref)
        if commit is not None:
            handle = entry.current_handle
            if (entry.target_ref != target_ref or handle.target_ref != target_ref
                    or commit.target_ref != target_ref or commit.target_commit_ref != entry.terminal_fact_ref
                    or commit.target_run_ref != handle.target_run_ref
                    or commit.execution_attempt_ref != handle.execution_attempt_ref
                    or commit.execution_fence_ref != handle.execution_fence_ref):
                raise SemanticMcpError("target_frontier_currentness_invalid")
            return {"status": "present", "entry": _frontier_public(entry)}
    request = research_graph.query_target_launch_request(target_ref)
    if (
        entry.target_spec_binding != request.target_spec_binding
        or entry.target_spec_acceptance_receipt
        != request.target_spec_acceptance_receipt
    ):
        raise SemanticMcpError("target_frontier_currentness_invalid")
    return {"status": "present", "entry": _frontier_public(entry)}


def _read_bundle_inbox(
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    _verify_bundle_scope(agent_runtime, context)
    limit = arguments.get("limit", 32)
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
        or limit > 128
    ):
        raise SemanticMcpError("bundle_inbox_cursor_invalid")
    batch = agent_runtime.read_bundle_inbox(
        run_ref=context.run_ref,
        attempt_ref=context.attempt_ref,
        fence_ref=context.fence_ref,
        limit=limit,
    )
    try:
        validate_bundle_inbox_batch(batch)
    except BundleProtocolError as error:
        raise SemanticMcpError("bundle_inbox_batch_invalid") from error
    return {"status": "current", "batch": projection_plain_value(batch)}


def _observe_target_run(
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    entry = _target_frontier_for_context(
        agent_runtime, context, str(arguments["target_ref"])
    )
    return {"status": "current", "entry": _frontier_public(entry)}


def _target_frontier_for_context(
    agent_runtime: AgentRuntimeInterface,
    context: SemanticCallContext,
    target_ref: str,
) -> TargetFrontierEntry:
    entry = agent_runtime.query_target_frontier_entry(target_ref)
    if entry is None:
        raise SemanticMcpError("target_run_unavailable")
    handle = entry.current_handle
    if (
        entry.currentness_known is not True
        or entry.current is not True
        or handle.target_run_ref != context.run_ref
        or handle.execution_attempt_ref != context.attempt_ref
        or handle.root_session_ref != context.root_session_ref
        or handle.execution_fence_ref != context.fence_ref
    ):
        raise SemanticMcpError("semantic_call_scope_stale")
    try:
        validate_closed_bundle_projection(entry, "TargetFrontierEntry")
    except BundleProtocolError as error:
        raise SemanticMcpError("target_frontier_invalid") from error
    return entry


def _receipt_from_argument(value: object) -> AcceptanceReceipt:
    if not isinstance(value, dict) or value.get("status") != "accepted":
        raise SemanticMcpError("owner_receipt_invalid")
    return AcceptanceReceipt(
        issuer=str(value["issuer"]),
        kind=str(value["kind"]),
        receipt_ref=str(value["receipt_ref"]),
        subject_ref=str(value["subject_ref"]),
        payload_hash=str(value["payload_hash"]),
    )


def _frontier_public(entry: TargetFrontierEntry) -> dict[str, object]:
    value = projection_plain_value(entry)
    if not isinstance(value, dict):
        raise SemanticMcpError("target_frontier_invalid")
    if value.get("terminal_fact_ref") is None:
        value.pop("terminal_fact_ref", None)
    return value


def _launch_request_public(request: TargetLaunchRequest) -> dict[str, object]:
    value = projection_plain_value(request)
    if not isinstance(value, dict):
        raise SemanticMcpError("target_launch_request_invalid")
    return value


def _effect_input_schema() -> dict[str, object]:
    return _closed_object(
        {"effect_id": _string(max_length=128)}, required=("effect_id",)
    )


def _root_acquisition_request_input_schema() -> dict[str, object]:
    return _closed_object(
        {
            "effect_id": _string(max_length=128),
            "targets": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": _closed_object(
                    {
                        "paper_id": _string(max_length=512),
                        "title": _string(max_length=2000),
                        "doi": {"anyOf": [_string(max_length=512), {"type": "null"}]},
                        "arxiv_id": {"anyOf": [_string(max_length=512), {"type": "null"}]},
                        "source_urls": {
                            "type": "array",
                            "maxItems": 20,
                            "items": _string(max_length=4096),
                        },
                    },
                    required=("paper_id", "title", "source_urls"),
                ),
            },
        },
        required=("effect_id", "targets"),
    )


def _root_acquisition_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "effect_id": _string(max_length=128),
            "request_id": _string(max_length=128),
            "status": _string(
                enum=(
                    "obtained",
                    "partial",
                    "waiting_user",
                    "missing",
                    "running",
                    "unknown_outcome",
                )
            ),
            "results": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "items": _closed_object(
                    {
                        "paper_id": _string(max_length=512),
                        "status": _string(
                            enum=("obtained", "waiting_user", "missing")
                        ),
                        "verified_path": _string(max_length=4096),
                        "format": _string(enum=("pdf", "html", "xml")),
                        "content_sha256": _hash_schema(),
                        "content_bytes": {"type": "integer"},
                        "failure": _closed_object(
                            {
                                "code": _string(max_length=256),
                                "detail": _string(max_length=4000),
                            },
                            required=("code", "detail"),
                        ),
                    },
                    required=("paper_id", "status"),
                ),
            },
        },
        required=("effect_id", "request_id", "status"),
    )


def _effects_reconcile_input_schema() -> dict[str, object]:
    return _closed_object(
        {
            "operation_id": {
                **_string(max_length=128),
                "description": "Exact active write operation_id whose uncertain outcome should be reconciled.",
            },
            "effect_id": _string(max_length=128),
            "target_ref": {
                **_string(max_length=128),
                "description": "Optional target_ref; only valid for operation_id='human_request.open' capability_authorization lookups (derives effect_id='cap-auth:{target_ref}').",
            },
            "predecessor_request_ref": {
                **_string(max_length=96),
                "description": "Optional predecessor_request_ref; only valid for operation_id='human_request.open' successor lookups.",
            },
            "delivery_ref": {
                **_string(max_length=96),
                "description": "Optional delivery_ref; only valid for human_guidance.read or human_guidance.feedback.",
            },
        },
        required=("operation_id",),
    )


def _normalize_effects_reconcile_result(
    target_op: str,
    raw: dict[str, object],
    effect_id: str,
) -> dict[str, object]:
    """Normalize every `effects.reconcile` return to top-level status in
    {not_applied, waiting, accepted, failed}.
    """
    if target_op == "research_workspace.materials.copy":
        state = raw.get("state")
        if state == "absent":
            return {"status": "not_applied", "state": "absent", "result": None}
        if state == "pending":
            return {**raw, "status": "waiting"}
        if state == "failed":
            return {**raw, "status": "failed"}
        return {**raw, "status": "accepted"}

    if target_op == "agent_runtime.acquisition.request":
        raw_status = raw.get("status")
        if raw_status in {"unknown_outcome", "not_found", "not_applied", None}:
            return {**raw, "status": "not_applied", "result": None}
        if raw_status in {"running", "waiting_user", "waiting", "queued", "processing"}:
            batch = raw.get("batch_status") or raw_status
            return {**raw, "status": "waiting", "batch_status": batch}
        if raw_status == "failed":
            batch = raw.get("batch_status") or raw_status
            return {**raw, "status": "failed", "batch_status": batch}
        batch = raw.get("batch_status") or raw_status
        return {**raw, "status": "accepted", "batch_status": batch}

    if target_op == "human_request.open":
        raw_status = raw.get("status")
        if raw_status in {"not_applied", "not_found", None}:
            return {"status": "not_applied", "effect_id": effect_id, "result": None}
        if raw_status in {"waiting", "queued", "processing", "in_progress"}:
            return {**raw, "status": "waiting"}
        if raw_status == "failed":
            return {**raw, "status": "failed"}
        return {**raw, "status": "accepted"}

    if target_op in {"human_guidance.read", "human_guidance.feedback"}:
        raw_status = raw.get("status")
        if raw_status in {"not_found", "not_applied"}:
            return {"status": "not_applied", "effect_id": effect_id, "result": None}
        if raw_status in {"waiting", "queued", "processing"}:
            return {**raw, "status": "waiting"}
        if raw_status == "failed":
            return {**raw, "status": "failed"}
        return {**raw, "status": "accepted"}

    raw_status = raw.get("status")
    if raw_status in {"not_found", "unknown_outcome", "not_applied", "absent", None}:
        return {**raw, "status": "not_applied"}
    if raw_status in {
        "queued",
        "processing",
        "running",
        "in_progress",
        "pending",
        "waiting",
        "waiting_user",
    }:
        return {**raw, "status": "waiting"}
    if raw_status == "failed":
        return {**raw, "status": "failed"}
    return {**raw, "status": "accepted"}


def _resolve_reconcile_effect_id(arguments: dict[str, object]) -> str:
    target_op = str(arguments["operation_id"])
    raw_effect_id = arguments.get("effect_id")
    target_ref = arguments.get("target_ref")
    if target_ref is not None and target_op != "human_request.open":
        raise SemanticMcpError(
            "semantic_input_schema_mismatch",
            {
                "path": ["target_ref"],
                "message": "target_ref is only valid when operation_id='human_request.open'.",
                "correction": "Omit target_ref or pass operation_id='human_request.open'.",
                "execution_stage": "input_validation",
                "call_execution": "not_started",
                "effect_status": "not_applied",
            },
        )
    if isinstance(raw_effect_id, str) and raw_effect_id.strip():
        return raw_effect_id
    if (
        target_op == "human_request.open"
        and isinstance(target_ref, str)
        and target_ref.strip()
    ):
        return f"cap-auth:{target_ref.strip()}"
    raise SemanticMcpError(
        "semantic_input_schema_mismatch",
        {
            "path": ["effect_id"],
            "requirement": "required",
            "expected": "present",
            "message": "effect_id is required (or pass target_ref for human_request.open capability_authorization).",
            "correction": "Supply effect_id from the original write call.",
            "execution_stage": "input_validation",
            "call_execution": "not_started",
            "effect_status": "not_applied",
        },
    )


def _dispatch_effects_reconcile(
    *,
    context: SemanticCallContext,
    arguments: dict[str, object],
    agent_runtime: AgentRuntimeInterface,
    research_graph: ResearchGraphInterface,
    research_memory: ResearchMemoryInterface | None,
    human_collaboration: object | None,
) -> dict[str, object]:
    effect_id = _resolve_reconcile_effect_id(arguments)
    resolved_args = {**arguments, "effect_id": effect_id}
    raw = _dispatch_effects_reconcile_raw(
        context=context,
        arguments=resolved_args,
        agent_runtime=agent_runtime,
        research_graph=research_graph,
        research_memory=research_memory,
        human_collaboration=human_collaboration,
    )
    return _normalize_effects_reconcile_result(
        str(arguments["operation_id"]),
        raw,
        effect_id,
    )


def _dispatch_effects_reconcile_raw(
    *,
    context: SemanticCallContext,
    arguments: dict[str, object],
    agent_runtime: AgentRuntimeInterface,
    research_graph: ResearchGraphInterface,
    research_memory: ResearchMemoryInterface | None,
    human_collaboration: object | None,
) -> dict[str, object]:
    target_op = str(arguments["operation_id"])
    effect_id = str(arguments["effect_id"])
    predecessor = arguments.get("predecessor_request_ref")
    delivery_ref = arguments.get("delivery_ref")
    if predecessor is not None and target_op != "human_request.open":
        raise SemanticMcpError(
            "semantic_input_schema_mismatch",
            {
                "path": ["predecessor_request_ref"],
                "message": "predecessor_request_ref is only valid when operation_id='human_request.open'.",
                "correction": "Omit predecessor_request_ref or pass operation_id='human_request.open'.",
            },
        )
    if delivery_ref is not None and target_op not in {"human_guidance.read", "human_guidance.feedback"}:
        raise SemanticMcpError(
            "semantic_input_schema_mismatch",
            {
                "path": ["delivery_ref"],
                "message": "delivery_ref is only valid when operation_id is 'human_guidance.read' or 'human_guidance.feedback'.",
                "correction": "Omit delivery_ref for other operations.",
            },
        )
    granted = context.grant_operation_ids or context.authorized_operation_ids
    if target_op not in granted:
        raise SemanticMcpError(
            "capability_unavailable",
            {
                "reason": "not_granted",
                "operation_id": target_op,
                "call_execution": "not_started",
                "current_root_kind": context.root_kind,
            },
        )
    target_ctx = replace(context, operation_id=target_op)
    if target_op == "agent_runtime.host_compute.observe":
        return _reconcile_host_compute(agent_runtime, target_ctx, {"effect_id": effect_id})
    if target_op == "human_request.open":
        sub_args: dict[str, object] = {"effect_id": effect_id}
        if predecessor is not None:
            sub_args["predecessor_request_ref"] = predecessor
        return _reconcile_root_agent_human_request(agent_runtime, target_ctx, sub_args)
    if target_op == "agent_runtime.acquisition.request":
        return _reconcile_root_agent_acquisition(agent_runtime, target_ctx, {"effect_id": effect_id})
    if target_op.startswith("research_graph.datasets."):
        action = target_op.removeprefix("research_graph.datasets.")
        if action in {"register", "reference"}:
            return _dataset_effect(
                research_graph, agent_runtime, target_ctx, {"effect_id": effect_id}, action, reconcile=True
            )
    if target_op.startswith("research_graph.environments."):
        action = target_op.removeprefix("research_graph.environments.")
        if action in {"register", "reference"}:
            return reconcile_environment_operation(
                graph=research_graph, agent_runtime=agent_runtime, context=target_ctx, action=action, effect_id=effect_id
            )
    if target_op.startswith("research_graph.literature."):
        action = target_op.removeprefix("research_graph.literature.")
        if action in {"register", "reference"}:
            return reconcile_literature_operation(
                graph=research_graph, agent_runtime=agent_runtime, context=target_ctx, action=action, effect_id=effect_id
            )
    if target_op == "research_graph.candidates.promote":
        from meta_research.candidate_promote_operations import reconcile_candidate_promote_operation
        return reconcile_candidate_promote_operation(
            graph=research_graph, agent_runtime=agent_runtime, context=target_ctx, effect_id=effect_id
        )
    if target_op == "research_memory.assets.intake":
        if research_memory is None:
            raise SemanticMcpError("capability_unavailable", {"reason": "research_memory_unavailable"})
        from meta_research.asset_lifecycle_operations import reconcile_asset_intake
        return reconcile_asset_intake(
            research_memory, agent_runtime, context=target_ctx, effect_id=effect_id
        )
    if target_op in {"human_guidance.read", "human_guidance.feedback"}:
        if human_collaboration is None:
            raise SemanticMcpError("capability_unavailable", {"reason": "human_collaboration_unavailable"})
        from meta_research.human_guidance_operations import reconcile_human_guidance
        return reconcile_human_guidance(
            human_collaboration,
            target_ctx,
            kind=target_op.rsplit(".", 1)[-1],
            effect_id=effect_id,
            delivery_ref=cast(str | None, delivery_ref),
        )
    if target_op == "research_graph.quest_goal.evolve":
        if human_collaboration is None:
            raise SemanticMcpError("capability_unavailable", {"reason": "human_collaboration_unavailable"})
        from meta_research.quest_goal_operations import reconcile_quest_goal_evolution
        return reconcile_quest_goal_evolution(
            research_graph=research_graph,
            human_collaboration=human_collaboration,
            context=target_ctx,
            effect_id=effect_id,
        )
    if target_op == "research_workspace.materials.copy":
        if human_collaboration is None:
            raise SemanticMcpError("capability_unavailable", {"reason": "human_collaboration_unavailable"})
        try:
            return human_collaboration.reconcile_creation_copy(context=target_ctx, effect_id=effect_id)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
    raise SemanticMcpError(
        "capability_unavailable",
        {"reason": "reconciliation_unsupported", "operation_id": target_op},
    )


def _root_human_request_open_input_schema() -> dict[str, object]:
    help_fields = {
        "background": {
            **_string(max_length=4000),
            "description": "Recorded research background needed to understand this request.",
        },
        "attempted_work": {
            "type": "array",
            "maxItems": 32,
            "description": "Actual actions and their observed results; use [] if no work was attempted.",
            "items": _closed_object(
                {"action": _string(max_length=4000), "result": _string(max_length=4000)},
                required=("action", "result"),
            ),
        },
        "problem": {
            **_string(max_length=4000),
            "description": "The current difficulty or missing condition, expressed for the human reader.",
        },
        "requested_delivery": {
            **_string(max_length=4000),
            "description": "The specific judgment, material, permission, or action the human should return.",
        },
        "impact": _string(max_length=4000),
    }
    target_wrapper_schema = _closed_object(
        {
            "schema_ref": _string(enum=("meta-research/root-agent-human-request-target/v1",)),
            "root": _closed_object(
                {
                    "run_kind": _string(),
                    "run_ref": _string(),
                    "attempt_ref": _string(),
                    "root_session_ref": _string(),
                    "fence_ref": _string(),
                    "waiter_generation": {"type": "integer", "minimum": 1},
                },
                required=("run_kind", "run_ref", "attempt_ref", "root_session_ref", "fence_ref", "waiter_generation"),
            ),
            "condition": _closed_object(
                {
                    "schema_ref": _string(),
                    "operation": _string(),
                    "quest_ref": _string(),
                    "stage_request_ref": _string(),
                    "graph_ref": _string(),
                    "target_ref": _string(),
                    "target_spec_hash": _hash_schema(),
                    "risk_class": _string(),
                },
                required=(
                    "schema_ref", "operation", "quest_ref", "stage_request_ref",
                    "graph_ref", "target_ref", "target_spec_hash", "risk_class",
                ),
            ),
            "help_context": _closed_object(help_fields),
        },
        required=("schema_ref", "root", "condition"),
    )
    q3_slim_capability_auth_schema = _closed_object(
        {
            "request_kind": _string(enum=("capability_authorization",)),
            "target_ref": {
                **_string(max_length=128),
                "description": "High-risk Target identifier from the active Bundle frontier. System freezes target_spec_hash behind the gate.",
            },
            "reason": {
                **_string(max_length=4000),
                "description": "Optional human-readable explanation of why this high-risk Target needs approval.",
            },
            "effect_id": {
                **_string(max_length=128),
                "description": "Optional idempotency key; defaults deterministically to cap-auth:{target_ref}.",
            },
        },
        required=("request_kind", "target_ref"),
    )
    general_schema = _closed_object(
        {
            "effect_id": _string(max_length=128),
            "request_kind": {
                **_string(enum=tuple(sorted(HUMAN_REQUEST_KINDS))),
                "description": (
                    "Agent-selected kind: library_reconnect for library access; "
                    "external_material_api_access for internet, material, or API "
                    "human work; offline_action for human research judgment, "
                    "expert advice, fieldwork or physical/offline action; "
                    "capability_authorization for formal permission; "
                    "system_operation_help for a Meta Research runtime failure; "
                    "research_time_extension for formal blocking human approval to adjust the Quest planning budget."
                ),
            },
            "obligation": {
                **_string(max_length=8000),
                "description": "Raw Agent-written short title.",
            },
            "condition": _closed_object(
                {
                    **help_fields,
                    "time_extension": _closed_object({
                        "requested_additional_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 9_007_199_254_740_991},
                    }, required=("requested_additional_seconds",)),
                    "guidance_asset_ref": {
                        **_string(max_length=96),
                        "description": "One already accepted Research Asset version.",
                    },
                    "schema_ref": _string(),
                    "root": target_wrapper_schema["properties"]["root"],
                    "condition": target_wrapper_schema["properties"]["condition"],
                    "help_context": _closed_object(help_fields),
                },
            ),
            "acceptance_conditions": {
                "type": "array",
                "items": _string(max_length=2000),
            },
            "required_authorization": _closed_object(
                {
                    "capability": _string(max_length=256),
                    "destination": _string(max_length=1000),
                    "duration": _string(max_length=1000),
                    "exclusions": _string_array(),
                    "scope": _closed_object(
                        {
                            "authorization_mode": _string(),
                            "quest_ref": _string(),
                            "stage_request_ref": _string(),
                            "graph_ref": _string(),
                            "target_ref": _string(),
                            "target_spec_hash": _hash_schema(),
                        },
                        required=(
                            "authorization_mode", "quest_ref", "stage_request_ref",
                            "graph_ref", "target_ref", "target_spec_hash",
                        ),
                    ),
                },
                required=("capability",),
            ),
            "predecessor_request_ref": {
                **_string(max_length=96),
                "description": "Continue a terminal request lineage only. A repeated system_operation_help must retain that predecessor's effect_id; an unrelated new request omits this field. Reconcile via effects.reconcile with operation_id='human_request.open', the same effect_id, and predecessor_request_ref.",
            },
        },
        required=(
            "effect_id",
            "request_kind",
            "obligation",
            "condition",
            "acceptance_conditions",
        ),
    )
    return {"type": "object", "oneOf": [q3_slim_capability_auth_schema, general_schema]}


def _workspace_reply_schema() -> dict[str, object]:
    workspace_file = _closed_object({"workspace_ref": _string(max_length=256),
        "path": _string(max_length=1024), "sha256": _hash_schema()},
        required=("workspace_ref", "path", "sha256"))
    location = {name: _string(max_length=256) for name in (
        "workspace_ref", "root_kind", "root_session_ref", "work_ref", "status")}
    location.update({name: {"type": ["string", "null"], "maxLength": 256} for name in (
        "quest_ref", "cycle_ref", "request_ref", "target_ref", "initialization_id")})
    location_schema = _closed_object({**location, "context_generation": {"type": "integer", "minimum": 1}},
                                     required=tuple(location))
    properties = {**location, **{name: _string(max_length=256) for name in (
        "delivery_ref", "manifest_hash", "human_request_ref", "response_ref", "schema_ref")},
        "stage_request_ref": {"type": ["string", "null"], "maxLength": 256},
        "reply_file": workspace_file, "uploaded_files": {"type": "array", "maxItems": 99, "items": workspace_file},
        "linked_locators": {"type": "array", "maxItems": 100, "items": _closed_object({
            "kind": _string(enum=("linked_local",)), "locator": _string(max_length=16000),
            "description": _string(max_length=4000), "observed_kind": _string(enum=("file", "directory"))},
            required=("kind", "locator", "description", "observed_kind"))}}
    required = tuple(properties)
    properties["context_generation"] = {"type": "integer", "minimum": 1}
    properties["work_materials"] = {"type": "array", "items": _closed_object(
        {"reference_ref": _string(max_length=256)}, required=("reference_ref",))}
    receiver = {"kind": _string(enum=("request",)), "request_ref": _string(max_length=256),
        "issuer": _string(max_length=256), "request_revision": {"type": "integer"},
        "waiter_ref": _string(max_length=256),
        "roots": {"type": "array", "minItems": 1, "maxItems": 1, "items": location_schema}}
    properties["receiving_identity"] = _closed_object(receiver, required=tuple(receiver))
    return _closed_object(properties, required=required)


def _root_human_request_output_schema() -> dict[str, object]:
    operation_binding = _closed_object(
        {
            "quest_ref": {"type": ["string", "null"], "maxLength": 256},
            "task_ref": _string(max_length=256),
            "root_session_ref": _string(max_length=256),
            "operation_id": _string(
                enum=(ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],)
            ),
            "attempt_ref": _string(max_length=256),
            "generation": {"type": "integer"},
            "request_owner": _string(enum=("agent_runtime",)),
            "root_kind": _string(enum=tuple(ROOT_AGENT_KINDS)),
            "phase": _string(max_length=128),
            "fence_ref": _string(max_length=256),
            "runtime_binding_hash": _hash_schema(),
        },
        required=(
            "quest_ref",
            "task_ref",
            "root_session_ref",
            "operation_id",
            "attempt_ref",
            "generation",
            "request_owner",
            "root_kind",
            "phase",
            "fence_ref",
            "runtime_binding_hash",
        ),
    )
    waiter = _closed_object(
        {
            "waiter_ref": _string(max_length=128),
            "generation": {"type": "integer"},
        },
        required=("waiter_ref", "generation"),
    )
    task_yield = _closed_object(
        {
            "schema_ref": _string(
                enum=("meta-research/human-request-task-yield/v1",)
            ),
            "status": _string(enum=("yielded",)),
            "request_ref": _string(max_length=96),
            "task_ref": _string(max_length=256),
            "root_session_ref": _string(max_length=256),
            "operation_id": _string(
                enum=(ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],)
            ),
            "attempt_ref": _string(max_length=256),
            "generation": {"type": "integer"},
            "request_owner": _string(enum=("agent_runtime",)),
            "waiter_ref": _string(max_length=128),
        },
        required=(
            "schema_ref",
            "status",
            "request_ref",
            "task_ref",
            "root_session_ref",
            "operation_id",
            "attempt_ref",
            "generation",
            "request_owner",
            "waiter_ref",
        ),
    )
    general_output = _closed_object(
        {
            "status": _string(enum=("condition_reported",)),
            "effect_id": _string(max_length=128),
            "request_ref": _string(max_length=96),
            "request_owner": _string(enum=("agent_runtime",)),
            "operation_binding": operation_binding,
            "waiter": waiter,
            "task_yield": task_yield,
            "receipt": _receipt_schema(),
            "lineage": _closed_object(
                {
                    "predecessor_request_ref": _string(max_length=96),
                    "successor_request_ref": _string(max_length=96),
                }
            ),
            "resolution": _closed_object(
                {
                    "response_ref": _string(max_length=64),
                    "decision": _string(
                        enum=("provided", "declined", "deferred")
                    ),
                    "facts": {"type": "object"},
                    "note": _string(max_length=4000, min_length=0),
                    "disposition": _string(enum=("satisfied", "unsatisfied", "declined")),
                    "reason_code": _string(max_length=128),
                    "accepted_evidence_refs": {
                        "type": "array",
                        "items": _string(max_length=512),
                    },
                    "delivery": _workspace_reply_schema(),
                    "time_budget_approval": {"type": "object"},
                },
                required=(
                    "response_ref",
                    "decision",
                    "facts",
                    "note",
                    "disposition",
                    "reason_code",
                    "accepted_evidence_refs",
                ),
            ),
            "condition": _closed_object(
                {
                    "schema_ref": _string(
                        enum=(
                            "meta-research/blocking-human-request-condition/v1",
                        )
                    ),
                    "code": _string(enum=("blocking_human_request",)),
                    "request_ref": _string(max_length=96),
                    "request_kind": _string(
                        enum=tuple(sorted(HUMAN_REQUEST_KINDS))
                    ),
                    "request_status": _string(
                        enum=(
                            "open",
                            "satisfied",
                            "unsatisfied",
                            "declined",
                            "withdrawn",
                            "expired",
                            "superseded",
                        )
                    ),
                    "waiter_status": _string(
                        enum=("blocked", "released", "consumed", "cancelled")
                    ),
                    "resume_requirement": _string(
                        enum=(
                            "human_response_required",
                            "owner_validation_required",
                            "owner_validation_released",
                            "consumed",
                            "closed",
                        )
                    ),
                },
                required=(
                    "schema_ref",
                    "code",
                    "request_ref",
                    "request_kind",
                    "request_status",
                    "waiter_status",
                    "resume_requirement",
                ),
            ),
        },
        required=(
            "status",
            "effect_id",
            "request_ref",
            "request_owner",
            "operation_binding",
            "waiter",
            "task_yield",
            "receipt",
            "lineage",
            "condition",
        ),
    )
    q3_slim_output = _closed_object(
        {
            "status": _string(),
            "effect_id": _string(max_length=128),
            "request_ref": _string(max_length=96),
            "waiter_ref": _string(max_length=128),
            "request_kind": _string(enum=("capability_authorization",)),
        },
        required=("status", "effect_id", "request_ref", "waiter_ref", "request_kind"),
    )
    return {"type": "object", "oneOf": [q3_slim_output, general_output]}


def _semantic_effect_key(
    context: SemanticCallContext, arguments: dict[str, object]
) -> tuple[str, str]:
    effect_id = arguments.get("effect_id")
    if not isinstance(effect_id, str):
        raise SemanticMcpError("semantic_effect_id_invalid")
    if context.operation_id in ROOT_AGENT_ACQUISITION_OPERATION_IDS:
        return effect_id, context.acquisition_effect_key(effect_id)
    if context.operation_id in ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS:
        return effect_id, context.human_request_effect_key(effect_id)
    return effect_id, context.effect_key(effect_id)


def _observe_host_compute(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    observation = owner.observe_host_compute(effect_key)
    return {
        "status": "effect_confirmed",
        "effect_id": effect_id,
        "result": observation.as_public_dict(),
    }


def _reconcile_host_compute(
    owner: AgentRuntimeInterface,
    context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    effect_id, effect_key = _semantic_effect_key(context, arguments)
    observation = owner.reconcile_host_compute(effect_key)
    if observation is None:
        return {"status": "unknown_outcome", "effect_id": effect_id}
    return {
        "status": "effect_confirmed",
        "effect_id": effect_id,
        "result": observation.as_public_dict(),
    }


def _receipt_verification_input_schema() -> dict[str, object]:
    return _closed_object(
        {
            **{
                name: _string()
                for name in (
                    "initialization_id",
                    "quest_ref",
                    "proposal_ref",
                    "proposal_hash",
                    "confirmation_ref",
                )
            },
            "receipt": _receipt_schema(),
        },
        required=(
            "initialization_id",
            "quest_ref",
            "proposal_ref",
            "proposal_hash",
            "confirmation_ref",
            "receipt",
        ),
    )


def _verify_quest_receipt(
    owner: ResearchGraphInterface,
    _context: SemanticCallContext,
    arguments: dict[str, object],
) -> dict[str, object]:
    receipt = _receipt_from_argument(arguments["receipt"])
    try:
        owner.verify_quest_receipt(
            initialization_id=str(arguments["initialization_id"]),
            quest_ref=str(arguments["quest_ref"]),
            proposal_ref=str(arguments["proposal_ref"]),
            proposal_hash=str(arguments["proposal_hash"]),
            confirmation_ref=str(arguments["confirmation_ref"]),
            receipt=receipt,
        )
    except OwnerConflict as error:
        raise SemanticMcpError("receipt_verification_failed") from error
    return {"status": "verified", **receipt.as_public_dict() | {"status": "verified"}}


def _implementation_content_effect_input_schema() -> dict[str, object]:
    return _closed_object(
        {
            "effect_id": _string(max_length=128),
            "source_ref": _string(max_length=256),
            "exact_version_ref": _string(max_length=256),
            "implementation_revision_ref": _string(max_length=256),
            "verification_evidence_ref": _string(max_length=256),
            "license_ref": _string(max_length=256),
            "source_content_hash_ref": _hash_schema(),
            "patch_ref": _string(max_length=256),
        },
        required=(
            "effect_id",
            "source_ref",
            "exact_version_ref",
            "implementation_revision_ref",
            "verification_evidence_ref",
        ),
    )


def _implementation_content_effect_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("effect_confirmed", "unknown_outcome")),
            "effect_id": _string(max_length=128),
            "accepted": _implementation_content_schema(),
        },
        required=("status", "effect_id"),
    )


def _implementation_content_read_input_schema() -> dict[str, object]:
    return _closed_object(
        {"implementation_revision_ref": _string(max_length=256)},
        required=("implementation_revision_ref",),
    )


def _implementation_content_read_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("absent", "present")),
            "accepted": _implementation_content_schema(),
        },
        required=("status",),
    )


def _implementation_content_schema() -> dict[str, object]:
    return _closed_object(
        {
            "implementation_revision_ref": _string(max_length=256),
            "source_ref": _string(max_length=256),
            "exact_version_ref": _string(max_length=256),
            "license_ref": _string(max_length=256),
            "source_content_hash_ref": _hash_schema(),
            "patch_ref": _string(max_length=256),
            "verification_evidence_ref": _string(max_length=256),
            "content_json": _string(max_length=16_384),
            "content_hash_ref": _hash_schema(),
            "accepted_at": {"type": "number"},
            "source_verification_receipt": _receipt_schema(),
            "content_acceptance_receipt": _receipt_schema(),
        },
        required=(
            "implementation_revision_ref",
            "source_ref",
            "exact_version_ref",
            "verification_evidence_ref",
            "content_json",
            "content_hash_ref",
            "accepted_at",
            "source_verification_receipt",
            "content_acceptance_receipt",
        ),
    )


def _target_work_input_schema() -> dict[str, object]:
    return _closed_object(
        {
            "effect_id": _string(max_length=128),
            "target_ref": _string(),
            "dispatch_decision_ref": _string(),
        },
        required=("effect_id", "target_ref", "dispatch_decision_ref"),
    )


def _target_work_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("effect_confirmed", "unknown_outcome")),
            "effect_id": _string(max_length=128),
            "target_ref": _string(),
            "operation_ref": _string(),
        },
        required=("status", "effect_id"),
    )


def _bundle_stage_run_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("current",)),
            "request_ref": _string(),
            "cycle_ref": _string(),
            "stage": _string(enum=("bundle",)),
            "epoch": {"type": "integer"},
            "context_pack_ref": _string(),
            "context_pack_hash": _hash_schema(),
            "formal_plan_ref": _string(),
            "formal_plan_content_hash": _hash_schema(),
            "request_receipt": _receipt_schema(),
        },
        required=(
            "status",
            "request_ref",
            "cycle_ref",
            "stage",
            "epoch",
            "context_pack_ref",
            "context_pack_hash",
            "formal_plan_ref",
            "formal_plan_content_hash",
            "request_receipt",
        ),
    )


def _bundle_run_binding_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("current",)),
            "request_ref": _string(),
            "run_ref": _string(),
            "attempt_ref": _string(),
            "root_session_ref": _string(),
            "fence_ref": _string(),
            "run_status": _string(),
            "runtime_binding_hash": _hash_schema(),
            "runtime_binding": _runtime_binding_schema(),
        },
        required=(
            "status",
            "request_ref",
            "run_ref",
            "attempt_ref",
            "root_session_ref",
            "fence_ref",
            "run_status",
            "runtime_binding_hash",
            "runtime_binding",
        ),
    )


def _reasoning_stage_run_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("current",)),
            "request_ref": _string(),
            "cycle_ref": _string(),
            "stage": _string(enum=("reasoning",)),
            "epoch": {"type": "integer", "minimum": 1},
            "context_pack_ref": _string(),
            "context_pack_hash": _hash_schema(),
            "request_receipt": _receipt_schema(),
            "run_ref": _string(),
            "attempt_ref": _string(),
            "root_session_ref": _string(),
            "fence_ref": _string(),
            "runtime_binding_hash": _hash_schema(),
        },
        required=(
            "status",
            "request_ref",
            "cycle_ref",
            "stage",
            "epoch",
            "context_pack_ref",
            "context_pack_hash",
            "request_receipt",
            "run_ref",
            "attempt_ref",
            "root_session_ref",
            "fence_ref",
            "runtime_binding_hash",
        ),
    )


def _reasoning_evidence_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("current",)),
            "request_ref": _string(),
            "context_pack_hash": _hash_schema(),
            "question_literature_input": {"type": "object"},
            "plan_evidence_input": {"type": "object"},
            "accepted_target_commit_closures": {
                "type": "array",
                "items": {"type": "object"},
            },
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
            "total_target_commits": {"type": "integer", "minimum": 0},
            "shown_target_commits": {"type": "integer", "minimum": 0},
            "next_offset": {"type": ["integer", "null"], "minimum": 0},
            "truncated": {"type": "boolean"},
            "exact_reader": _closed_object(
                {
                    "operation": _string(),
                    "context_pack_ref": _string(),
                    "source": _string(),
                    "path": _string_array(),
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1},
                },
                required=("operation", "context_pack_ref", "source", "path", "offset", "limit"),
            ),
        },
        required=(
            "status",
            "request_ref",
            "context_pack_hash",
            "question_literature_input",
            "plan_evidence_input",
            "accepted_target_commit_closures",
            "offset",
            "limit",
            "total_target_commits",
            "shown_target_commits",
            "next_offset",
            "truncated",
            "exact_reader",
        ),
    )


def _reasoning_context_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("current",)),
            "request_ref": _string(),
            "context_pack_hash": _hash_schema(),
            "accepted_question_binding": {"type": "object"},
            "upstream_stage_closure": {
                "type": "array",
                "items": {"type": "object"},
            },
            "research_context": {"type": "object"},
        },
        required=(
            "status",
            "request_ref",
            "context_pack_hash",
            "accepted_question_binding",
            "upstream_stage_closure",
            "research_context",
        ),
    )


def _target_ref_schema() -> dict[str, object]:
    return _closed_object({"target_ref": _string()}, required=("target_ref",))


def _target_launch_request_output_schema() -> dict[str, object]:
    return _closed_object(
        {"status": _string(enum=("current",)), "request": _launch_request_schema()},
        required=("status", "request"),
    )


def _target_frontier_output_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("absent", "present")),
            "entry": _frontier_schema(),
        },
        required=("status",),
    )


def _bundle_inbox_input_schema() -> dict[str, object]:
    return _closed_object(
        {"limit": {"type": "integer", "minimum": 1, "maximum": 128, "default": 32}},
        required=(),
    )


def _bundle_inbox_output_schema() -> dict[str, object]:
    return _closed_object(
        {"status": _string(enum=("current",)), "batch": _inbox_batch_schema()},
        required=("status", "batch"),
    )


def _launch_request_schema() -> dict[str, object]:
    return _closed_object(
        {
            "target_ref": _string(),
            "target_spec_binding": _content_binding_schema(),
            "target_spec_acceptance_receipt": _receipt_proof_schema(),
            "accepted_input_target_commit_refs": _string_array(),
            "accepted_input_asset_refs": _string_array(),
            "recoverable_required": {"type": "boolean"},
        },
        required=(
            "target_ref",
            "target_spec_binding",
            "target_spec_acceptance_receipt",
            "accepted_input_target_commit_refs",
            "accepted_input_asset_refs",
            "recoverable_required",
        ),
    )


def _frontier_schema() -> dict[str, object]:
    return _closed_object(
        {
            "target_ref": _string(),
            "target_spec_binding": _content_binding_schema(),
            "target_spec_acceptance_receipt": _receipt_proof_schema(),
            "state_revision": {"type": "integer"},
            "state": _string(),
            "current_handle": _target_handle_schema(),
            "terminal_fact_ref": _string(),
            "currentness_known": {"type": "boolean"},
            "current": {"type": "boolean"},
        },
        required=(
            "target_ref",
            "target_spec_binding",
            "target_spec_acceptance_receipt",
            "state_revision",
            "state",
            "current_handle",
            "currentness_known",
            "current",
        ),
    )


def _target_handle_schema() -> dict[str, object]:
    return _closed_object(
        {
            "target_ref": _string(),
            "target_run_ref": _string(),
            "root_session_ref": _string(),
            "execution_attempt_ref": _string(),
            "execution_fence_ref": _string(),
            "execution_input_binding_ref": _string(),
            "execution_input_binding_receipt": _receipt_proof_schema(),
            "accepted_input_target_commit_refs": _string_array(),
            "accepted_input_asset_proofs": {
                "type": "array",
                "items": _accepted_input_asset_schema(),
            },
            "recoverable": {"type": "boolean"},
        },
        required=(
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
        ),
    )


def _accepted_input_asset_schema() -> dict[str, object]:
    return _closed_object(
        {
            "asset_ref": _string(),
            "rm_acceptance_receipt": _receipt_proof_schema(),
            "rg_role_receipt": _receipt_proof_schema(),
            "selection_ref": {"type": ["string", "null"]},
            "selection_path": {"type": ["string", "null"]},
            "asset_version_ref": {"type": ["string", "null"]},
        },
        required=("asset_ref", "rm_acceptance_receipt", "rg_role_receipt",
                  "selection_ref", "selection_path", "asset_version_ref"),
    )


def _inbox_batch_schema() -> dict[str, object]:
    return _closed_object(
        {
            "after_cursor": {"type": "integer"},
            "next_cursor": {"type": "integer"},
            "generation": {"type": "integer"},
            "notices": {"type": "array", "items": _target_notice_schema()},
        },
        required=("after_cursor", "next_cursor", "generation", "notices"),
    )


def _target_notice_schema() -> dict[str, object]:
    fields = {
        name: _string()
        for name in (
            "notice_ref",
            "terminal_transition_ref",
            "kind",
            "target_ref",
            "target_run_ref",
            "execution_attempt_ref",
            "execution_fence_ref",
            "terminal_fact_ref",
            "handoff_manifest_ref",
            "handoff_manifest_sha256",
            "compact_reason",
            "payload_sha256",
        )
    }
    fields.update(
        {
            "sequence": {"type": "integer"},
            "pending_obligation_refs": _string_array(),
        }
    )
    return _closed_object(fields, required=tuple(fields))


def _runtime_binding_schema() -> dict[str, object]:
    return _closed_object(
        {
            "schema_ref": _string(),
            "packaged_skill_bundle_hash": _hash_schema(),
            "instruction_set_hash": _hash_schema(),
            "model_ref": _string(),
            "harness_adapter_ref": _string(),
            "mcp_bindings": _string_array(),
            "capability_bindings": _string_array(),
            "resource_bindings": _string_array(),
        },
        required=(
            "schema_ref",
            "packaged_skill_bundle_hash",
            "instruction_set_hash",
            "model_ref",
            "harness_adapter_ref",
            "mcp_bindings",
            "capability_bindings",
            "resource_bindings",
        ),
    )


def _receipt_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("accepted",)),
            "issuer": _string(),
            "kind": _string(),
            "receipt_ref": _string(),
            "subject_ref": _string(),
            "payload_hash": _hash_schema(),
        },
        required=(
            "status",
            "issuer",
            "kind",
            "receipt_ref",
            "subject_ref",
            "payload_hash",
        ),
    )


def _verified_receipt_schema() -> dict[str, object]:
    schema = _receipt_schema()
    schema["properties"]["status"] = _string(enum=("verified",))
    return schema


def _receipt_proof_schema() -> dict[str, object]:
    return _closed_object(
        {
            "receipt_ref": _string(),
            "subject_ref": _string(),
            "verified": {"type": "boolean"},
            "currentness_known": {"type": "boolean"},
            "current": {"type": "boolean"},
        },
        required=(
            "receipt_ref",
            "subject_ref",
            "verified",
            "currentness_known",
            "current",
        ),
    )


def _content_binding_schema() -> dict[str, object]:
    return _closed_object(
        {"subject_ref": _string(), "content_hash_ref": _hash_schema()},
        required=("subject_ref", "content_hash_ref"),
    )


def _effect_result_schema() -> dict[str, object]:
    return _closed_object(
        {
            "status": _string(enum=("effect_confirmed", "unknown_outcome")),
            "effect_id": _string(max_length=128),
            "result": {"type": "object"},
        },
        required=("status", "effect_id"),
    )


def _empty_schema() -> dict[str, object]:
    return _closed_object({})


def _closed_object(
    properties: dict[str, object], *, required: tuple[str, ...] = ()
) -> dict[str, object]:
    return {
        "type": "object",
        "required": list(required),
        "properties": properties,
        "additionalProperties": False,
    }


def _string(
    *,
    max_length: int = 4096,
    min_length: int = 1,
    enum: tuple[str, ...] | None = None,
) -> dict[str, object]:
    value: dict[str, object] = {
        "type": "string",
        "minLength": min_length,
        "maxLength": max_length,
    }
    if enum is not None:
        value["enum"] = list(enum)
    return value


def _hash_schema() -> dict[str, object]:
    return {"type": "string", "minLength": 64, "maxLength": 64}


def _string_array() -> dict[str, object]:
    return {"type": "array", "items": _string()}


__all__ = [
    "BUNDLE_DAEMON_COMPLETION_BOUNDARIES",
    "BUNDLE_ROOT_SEMANTIC_OPERATION_IDS",
    "REASONING_ROOT_SEMANTIC_OPERATION_IDS",
    "ROOT_AGENT_SEMANTIC_OPERATION_IDS",
    "BUNDLE_TARGET_SEMANTIC_MISSING_MATRIX",
    "MissingSemanticOwnerOperation",
    "TARGET_RUN_DAEMON_BOUNDARIES",
    "TARGET_ROOT_SEMANTIC_OPERATION_IDS",
    "TARGET_RUN_SEMANTIC_OPERATION_IDS",
    "create_semantic_owner_gateway",
]
