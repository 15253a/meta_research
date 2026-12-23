from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Callable, Literal

from meta_research.human_guidance import FrozenGuidanceBinding
from meta_research import __version__
from meta_research.owners.common import OwnerConflict, canonical_hash, new_ref
from meta_research.root_capabilities import (
    ALL_ROOT_ROLE_OPERATION_IDS,
    ROOT_AGENT_KINDS,
    ROOT_ROLE_OPERATION_DELTAS,
    RootAgentKind,
)
from meta_research.error_contract import (
    EffectStatus,
    RecoveryOwner,
    _is_business_unauthorized_code,
    _sanitize_agent_value,
    error_contract_from_core_error,
    error_contract_from_legacy,
)
from meta_research.error_audit import (
    ErrorAuditStore,
    RestrictedDiagnosticLog,
    _mark_audit_degraded,
)
from meta_research.error_sanitization import redact_text, redact_value
from meta_research.errors import (
    CORE_ERROR_TYPES,
    ContractViolation,
    DomainRejected,
    InvariantViolation,
    ProtocolViolation,
)
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS
from meta_research.tool_navigation import (
    PURPOSES,
    call_tool,
    common_operations,
    normalize_reader_call,
    operation_summary,
    purpose_overview,
    purpose_paths,
)


MCP_PROTOCOL_VERSION = "2025-06-18"
ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS = (
    "human_request.open",
)
ROOT_AGENT_ACQUISITION_OPERATION_IDS = (
    "agent_runtime.acquisition.request",
)
ROOT_AGENT_DATASET_OPERATION_IDS = (
    "research_graph.datasets.page",
    "research_graph.datasets.read",
    "research_graph.datasets.register",
    "research_graph.datasets.reference",
)
ROOT_AGENT_ENVIRONMENT_OPERATION_IDS = (
    "research_graph.environments.page",
    "research_graph.environments.read",
    "research_graph.environments.register",
    "research_graph.environments.reference",
)
ROOT_AGENT_LITERATURE_OPERATION_IDS = (
    "research_graph.literature.register",
    "research_graph.literature.reference",
    "research_graph.literature.read",
)
TOOL_DISCOVERY_OPERATION_IDS = (
    "tools.catalog.page",
    "tools.contracts.read",
)
ROOT_AGENT_COMMON_OPERATION_IDS = (
    *TOOL_DISCOVERY_OPERATION_IDS,
    "human_interaction.read",
    "research_memory.content.read",
)

_ROLE_ONLY_OPERATION_OWNERS: dict[str, frozenset[RootAgentKind]] = {
    operation_id: frozenset(
        root_kind
        for root_kind, role_operations in ROOT_ROLE_OPERATION_DELTAS.items()
        if operation_id in role_operations
    )
    for operation_id in ALL_ROOT_ROLE_OPERATION_IDS
    if operation_id not in (*ROOT_AGENT_COMMON_OPERATION_IDS, "effects.reconcile")
}

_READER_DRIVEN_EXACT_READERS: dict[str, str] = {
    "research_graph.literature.read": "research_graph.literature.page",
    "research_graph.formal_results.read": "research_graph.baselines.page",
    "research_graph.target_formal_results.read": "research_graph.baselines.page",
    "research_memory.assets.lifecycle": "research_memory.assets.page",
}

_MIGRATED_INPUT_INVALID_OPERATIONS: frozenset[str] = frozenset({
    "research_graph.quest_goal.read",
    "research_graph.questions.page",
    "research_graph.question_history.read",
    "research_graph.baselines.page",
    "research_graph.baselines.read",
    "research_graph.target_formal_results.read",
    "research_graph.formal_results.read",
    "research_graph.datasets.page",
    "research_graph.datasets.read",
    "research_graph.environments.page",
    "research_graph.environments.read",
    "research_graph.literature.page",
    "research_graph.literature.read",
    "research_memory.assets.page",
    "research_memory.assets.lifecycle",
    "human_interaction.read",
})

_CATALOG_DEFAULT_HIDDEN_OPERATION_IDS: frozenset[str] = frozenset(
    {
        # Harness conformance snapshot & host-probe tools (never granted to business roles)
        "advancement_engine.snapshot.read",
        "agent_runtime.snapshot.read",
        "human_collaboration.snapshot.read",
        "research_graph.snapshot.read",
        "research_memory.snapshot.read",
        "agent_runtime.host_compute.observe",
        "research_graph.quest_receipt.verify",
    }
)


class SemanticMcpError(RuntimeError):
    def __init__(self, code: str, details: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class SemanticCallContext:
    run_ref: str
    attempt_ref: str
    root_session_ref: str
    fence_ref: str
    capability_binding_hash: str
    root_kind: RootAgentKind | None
    phase: str
    operation_id: str
    guidance_binding: FrozenGuidanceBinding | None = None
    authorized_operation_ids: tuple[str, ...] = ()
    channel_grant_ref: str = ""
    grant_operation_ids: tuple[str, ...] = ()

    def effect_key(self, effect_id: str) -> str:
        if not effect_id or len(effect_id) > 128:
            raise SemanticMcpError("semantic_effect_id_invalid")
        operation_id = self.operation_id
        for suffix in (".reconcile", ".observe", ".submit"):
            operation_id = operation_id.removesuffix(suffix)
        return "mcp-effect:" + canonical_hash(
            {
                "run_ref": self.run_ref,
                "attempt_ref": self.attempt_ref,
                "root_session_ref": self.root_session_ref,
                "fence_ref": self.fence_ref,
                "capability_binding_hash": self.capability_binding_hash,
                "root_kind": self.root_kind,
                "phase": self.phase,
                "operation_id": operation_id,
                "effect_id": effect_id,
            }
        )

    def operation_ref(self, effect_id: str | None = None) -> str:
        return "mcp-operation:" + canonical_hash(
            {
                "run_ref": self.run_ref,
                "root_session_ref": self.root_session_ref,
                "root_kind": self.root_kind,
                "phase": self.phase,
                "operation_id": self.operation_id,
                "effect_id": effect_id,
            }
        )

    def correlation_ref(self) -> str:
        return "mcp-correlation:" + canonical_hash(
            {
                "run_ref": self.run_ref,
                "root_session_ref": self.root_session_ref,
                "root_kind": self.root_kind,
            }
        )

    def dataset_effect_key(self, effect_id: str) -> str:
        """Keep a Dataset effect discoverable after a technical Root recovery."""
        return self._research_index_effect_key(effect_id, "datasets", ROOT_AGENT_DATASET_OPERATION_IDS)

    def environment_effect_key(self, effect_id: str) -> str:
        """Keep an Environment effect discoverable after a technical Root recovery."""
        return self._research_index_effect_key(effect_id, "environments", ROOT_AGENT_ENVIRONMENT_OPERATION_IDS)

    def _research_index_effect_key(self, effect_id: str, family_name: str, operations: tuple[str, ...]) -> str:
        if not isinstance(effect_id, str) or not effect_id or len(effect_id) > 128:
            raise SemanticMcpError("semantic_effect_id_invalid")
        family = self.operation_id
        if family not in operations:
            prefix = "dataset" if family_name == "datasets" else "environment"
            raise SemanticMcpError(prefix + "_effect_operation_invalid")
        return "mcp-effect:" + canonical_hash({
            "run_ref": self.run_ref, "root_session_ref": self.root_session_ref,
            "root_kind": self.root_kind, "phase": self.phase,
            "operation_family": family, "effect_id": effect_id,
        })

    def human_request_effect_key(self, effect_id: str) -> str:
        """Bind one HumanRequest effect to the logical task across recovery Attempts."""

        if not effect_id or len(effect_id) > 128:
            raise SemanticMcpError("semantic_effect_id_invalid")
        return "mcp-effect:" + canonical_hash(
            {
                "run_ref": self.run_ref,
                "root_session_ref": self.root_session_ref,
                "root_kind": self.root_kind,
                "phase": self.phase,
                "operation_family": ROOT_AGENT_HUMAN_REQUEST_OPERATION_IDS[0],
                "effect_id": effect_id,
            }
        )

    def acquisition_effect_key(self, effect_id: str) -> str:
        """Bind one Acquisition request to the logical task across recovery."""

        if not effect_id or len(effect_id) > 128:
            raise SemanticMcpError("semantic_effect_id_invalid")
        return "mcp-effect:" + canonical_hash(
            {
                "run_ref": self.run_ref,
                "root_session_ref": self.root_session_ref,
                "root_kind": self.root_kind,
                "phase": self.phase,
                "operation_family": ROOT_AGENT_ACQUISITION_OPERATION_IDS[0],
                "effect_id": effect_id,
            }
        )


@dataclass(frozen=True)
class SemanticOperation:
    semantic_operation_id: str
    owning_module: str
    description: str
    handler: Callable[
        [SemanticCallContext, dict[str, object]], dict[str, object]
    ]
    input_schema: dict[str, object]
    output_schema: dict[str, object]
    access_mode: Literal["read", "effect", "reconcile", "verify"] = "read"
    reconciliation_operation_id: str | None = None
    operation_contract_version: str = "v1"
    unavailable_reason: Callable[[SemanticCallContext], str | None] | None = None
    return_description: str = ""
    error_descriptions: dict[str, str] = field(default_factory=dict)
    external_billable: bool = False

    def tool(self) -> dict[str, object]:
        return {
            "name": self.semantic_operation_id,
            "title": self.semantic_operation_id,
            "description": self.description,
            "inputSchema": deepcopy(self.input_schema),
            "outputSchema": deepcopy(self.output_schema),
        }

    def binding(self) -> dict[str, object]:
        return {
            "semantic_operation_id": self.semantic_operation_id,
            "operation_contract_version": self.operation_contract_version,
            "owning_module": self.owning_module,
            "access_mode": self.access_mode,
            "input_schema_hash": canonical_hash(self.input_schema),
            "output_schema_hash": canonical_hash(self.output_schema),
            "reconciliation_operation_id": self.reconciliation_operation_id,
            "discovered_tool_name": self.semantic_operation_id,
            "contract_documentation_hash": canonical_hash({
                "description": self.description, "returns": self.return_description,
                "errors": self.error_descriptions}),
        }


@dataclass(frozen=True)
class McpConnection:
    token: str
    grant_ref: str


@dataclass(frozen=True)
class ResidentMcpBinding:
    server_instance_ref: str
    endpoint_ref: str
    catalog_revision: int
    catalog_hash: str
    health_receipt_ref: str
    connection_grant_ref: str
    operation_bindings: tuple[dict[str, object], ...]
    root_kind: RootAgentKind | None
    phase: str
    deployment_profile: str = "local_resident_streamable_http"
    transport: str = "streamable_http"
    protocol_version: str = MCP_PROTOCOL_VERSION
    guidance_binding: FrozenGuidanceBinding | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "server_instance_ref": self.server_instance_ref,
            "deployment_profile": self.deployment_profile,
            "endpoint_ref": self.endpoint_ref,
            "transport": self.transport,
            "protocol_version": self.protocol_version,
            "catalog_revision": self.catalog_revision,
            "catalog_hash": self.catalog_hash,
            "health_receipt_ref": self.health_receipt_ref,
            "operation_bindings": list(self.operation_bindings),
            "connection_grant_ref": self.connection_grant_ref,
            "root_kind": self.root_kind,
            "phase": self.phase,
            **({} if self.guidance_binding is None else {"guidance_binding": self.guidance_binding.as_dict()}),
        }


@dataclass(frozen=True)
class _ChannelGrant:
    grant_ref: str
    run_ref: str
    attempt_ref: str
    root_session_ref: str
    fence_ref: str
    capability_binding_hash: str
    operation_ids: tuple[str, ...]
    root_kind: RootAgentKind | None
    phase: str
    guidance_binding: FrozenGuidanceBinding | None = None


class SemanticMcpGateway:
    """A narrow MCP facade over registered high-level Owner operations.

    Construction registers an owned contract snapshot. Changes to a caller's
    schema dictionaries take effect only in a new gateway registration, with
    its own server and grants. Handlers and availability checks remain live.
    """

    def __init__(
        self,
        operations: tuple[SemanticOperation, ...],
        *,
        error_audit_store: ErrorAuditStore | None = None,
        diagnostic_log: RestrictedDiagnosticLog | None = None,
    ) -> None:
        if not operations:
            raise SemanticMcpError("semantic_operation_catalog_empty")
        ordered = tuple(sorted((replace(item,
            input_schema=deepcopy(item.input_schema),
            output_schema=deepcopy(item.output_schema),
            error_descriptions=deepcopy(item.error_descriptions))
            for item in (*operations, *self._discovery_operations())),
            key=lambda item: item.semantic_operation_id))
        if len({item.semantic_operation_id for item in ordered}) != len(ordered):
            raise SemanticMcpError("semantic_operation_id_duplicate")
        self._operations = {item.semantic_operation_id: item for item in ordered}
        self._validate_catalog(ordered)
        self._catalog_revision = 1
        self._operation_bindings = {item.semantic_operation_id: item.binding() for item in ordered}
        self._catalog_hash = canonical_hash(list(self._operation_bindings.values()))
        self._server_instance_ref = new_ref("mcp_server")
        self._health_receipt_ref = new_ref("mcp_health")
        self._grants: dict[str, _ChannelGrant] = {}
        self._error_audit_store = error_audit_store
        self._diagnostic_log = diagnostic_log

    @property
    def operation_ids(self) -> tuple[str, ...]:
        return tuple(self._operations)

    def query_status(self) -> dict[str, object]:
        health_payload = {
            "server_instance_ref": self._server_instance_ref,
            "deployment_profile": "local_resident_streamable_http",
            "transport": "streamable_http",
            "protocol_version": MCP_PROTOCOL_VERSION,
            "catalog_revision": self._catalog_revision,
            "catalog_hash": self._catalog_hash,
        }
        return {
            **health_payload,
            "status": "ready",
            "operation_ids": list(self.operation_ids),
            "health_receipt": {
                "issuer": "semantic_mcp_gateway",
                "kind": "resident_health",
                "receipt_ref": self._health_receipt_ref,
                "subject_ref": self._server_instance_ref,
                "payload_hash": canonical_hash(health_payload),
            },
        }

    def required_bindings(
        self, operation_ids: tuple[str, ...]
    ) -> tuple[dict[str, object], ...]:
        if (
            not operation_ids
            or len(operation_ids) != len(set(operation_ids))
            or any(item not in self._operations for item in operation_ids)
        ):
            raise SemanticMcpError("required_semantic_operation_unavailable")
        selected = set(operation_ids)
        if any(
            operation.access_mode == "effect"
            and operation.reconciliation_operation_id not in selected
            for operation in (self._operations[item] for item in operation_ids)
        ):
            raise SemanticMcpError(
                "required_semantic_reconciliation_unavailable"
            )
        return tuple(dict(self._operation_bindings[item]) for item in operation_ids)

    def issue_channel(
        self,
        *,
        run_ref: str,
        attempt_ref: str,
        root_session_ref: str,
        fence_ref: str,
        capability_binding_hash: str,
        operation_ids: tuple[str, ...],
        root_kind: RootAgentKind | None,
        phase: str,
        guidance_binding: FrozenGuidanceBinding | None = None,
    ) -> tuple[McpConnection, ResidentMcpBinding]:
        if (
            not run_ref
            or not attempt_ref
            or not root_session_ref
            or not fence_ref
            or len(capability_binding_hash) != 64
            or not operation_ids
            or len(operation_ids) != len(set(operation_ids))
            or (root_kind is not None and root_kind not in ROOT_AGENT_KINDS)
            or not isinstance(phase, str)
            or not phase
            or len(phase) > 128
        ):
            raise SemanticMcpError("mcp_channel_scope_invalid")
        bindings = self.required_bindings(operation_ids)
        token = secrets.token_urlsafe(32)
        grant_ref = new_ref("mcp_grant")
        grant = _ChannelGrant(
            grant_ref=grant_ref,
            run_ref=run_ref,
            attempt_ref=attempt_ref,
            root_session_ref=root_session_ref,
            fence_ref=fence_ref,
            capability_binding_hash=capability_binding_hash,
            operation_ids=operation_ids,
            root_kind=root_kind,
            phase=phase,
            guidance_binding=guidance_binding,
        )
        self._grants[_token_hash(token)] = grant
        return (
            McpConnection(token=token, grant_ref=grant_ref),
            ResidentMcpBinding(
                server_instance_ref=self._server_instance_ref,
                endpoint_ref="/mcp",
                catalog_revision=self._catalog_revision,
                catalog_hash=self._catalog_hash,
                health_receipt_ref=self._health_receipt_ref,
                connection_grant_ref=grant_ref,
                operation_bindings=bindings,
                root_kind=root_kind,
                phase=phase,
                guidance_binding=guidance_binding,
            ),
        )

    def revoke_channel(self, token: str) -> None:
        self._grants.pop(_token_hash(token), None)

    def dispatch(
        self, token: str | None, message: object, *,
        allowed_operation_ids: tuple[str, ...] | None = None,
    ) -> tuple[int, dict[str, object] | None]:
        grant = self._grants.get(_token_hash(token or ""))
        if grant is None:
            return 401, {
                "error": {
                    "code": "mcp_channel_authentication_required",
                    "message": "A current scope-bound MCP channel is required.",
                }
            }
        if not isinstance(message, dict):
            return 400, _jsonrpc_error(None, -32600, "invalid_request")
        request_id = message.get("id")
        if message.get("jsonrpc") != "2.0" or not isinstance(
            message.get("method"), str
        ):
            return 400, _jsonrpc_error(request_id, -32600, "invalid_request")
        method = message["method"]
        operation_ids = tuple(item for item in grant.operation_ids
                              if allowed_operation_ids is None or item in allowed_operation_ids)
        context = SemanticCallContext(
            run_ref=grant.run_ref, attempt_ref=grant.attempt_ref,
            root_session_ref=grant.root_session_ref, fence_ref=grant.fence_ref,
            capability_binding_hash=grant.capability_binding_hash, root_kind=grant.root_kind,
            phase=grant.phase, operation_id="", guidance_binding=grant.guidance_binding,
            authorized_operation_ids=operation_ids, channel_grant_ref=grant.grant_ref,
            grant_operation_ids=grant.operation_ids)
        if method == "notifications/initialized":
            return 202, None
        if method == "initialize":
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "meta-research-semantic-gateway",
                        "version": __version__,
                    },
                    "instructions": (
                        "按当前授权调用 Owner，正式接纳以其回执为准。已知 reader 可直接调用或经 tools.call 调用。"
                        "有用途目录时，tools.catalog.page 按 purpose 展开，tools.contracts.read 按 operation_id 查合同。"
                        "本服务的 content 文本与 structuredContent 是同一结果。在原生 JS 中可用 "
                        "text({isError:r.isError,value:r.structuredContent ?? r.content}) 展示一次。"
                        "isError=true 时查看 code 和 details，结果未知时沿原操作对账。"
                        "capability_unavailable 可指未注册、未获授或服务不可用，content_version_unbound 指当前范围未绑定该版本。"
                        "工作目录按宿主授予的路径和读写范围使用原生工具，外部 MCP 使用其实际入口。\n"
                        + json.dumps(self._overview(context), ensure_ascii=False, separators=(",", ":"))
                    ),
                },
            }
        if method == "ping":
            return 200, {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "tools": self._provider_tools(context)
                },
            }
        if method != "tools/call":
            return 200, _jsonrpc_error(request_id, -32601, "method_not_found")
        params = message.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return 200, _jsonrpc_error(request_id, -32602, "invalid_params")
        operation_id = params["name"]
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return 200, _jsonrpc_error(request_id, -32602, "invalid_params")
        if operation_id == "tools.call":
            normalized_call = normalize_reader_call(arguments)
            checked_call = normalized_call if normalized_call is not None else arguments
            problem = _schema_problem(checked_call, call_tool()["inputSchema"])
            if problem is not None:
                return 200, {"jsonrpc": "2.0", "id": request_id,
                             "result": _contract_tool_error(
                                 "semantic_input_schema_mismatch", problem,
                                 context=context, phase="input_validation",
                                 error_audit_store=self._error_audit_store)}
            # Select the original identity before all existing authorization,
            # validation and dispatch. Never recurse or create an effect identity.
            operation_id = str(checked_call["operation_id"])
            arguments = checked_call["arguments"]
        operation = self._operations.get(operation_id)
        if operation is None or operation_id not in operation_ids:
            if operation is not None and operation.access_mode in {"effect", "reconcile"}:
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _contract_tool_error(
                        "capability_unavailable",
                        {
                            "reason": "not_granted",
                            "call_execution": "not_started",
                            "current_root_kind": context.root_kind,
                        },
                        context=replace(context, operation_id=operation_id),
                        operation=operation,
                        phase="admission",
                        error_audit_store=self._error_audit_store,
                    ),
                }
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _tool_error("capability_unavailable"),
            }
        unavailable = self._unavailable_reason(operation_id, context)
        if unavailable is not None:
            if unavailable == "root_kind_not_owner":
                owners = _ROLE_ONLY_OPERATION_OWNERS.get(operation_id)
                owner_note = (
                    f" Allowed roots: {', '.join(sorted(owners))}."
                    if owners
                    else ""
                )
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _core_tool_error(
                        DomainRejected(
                            "access.denied",
                            detail_kind="root_kind_not_owner",
                            message=(
                                f"Operation '{operation_id}' is not owned by root kind "
                                f"'{context.root_kind}'.{owner_note}"
                            ),
                        ),
                        context=replace(context, operation_id=operation_id),
                        operation=operation,
                        phase="admission",
                        error_audit_store=self._error_audit_store,
                    ),
                }
            if operation.access_mode in {"effect", "reconcile"}:
                owners = _ROLE_ONLY_OPERATION_OWNERS.get(operation_id)
                admission_details: dict[str, object] = {
                    "reason": unavailable,
                    "call_execution": "not_started",
                    "current_root_kind": context.root_kind,
                }
                if owners:
                    admission_details["owner_root_kinds"] = sorted(owners)
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _contract_tool_error(
                        "capability_unavailable",
                        admission_details,
                        context=replace(context, operation_id=operation_id),
                        operation=operation,
                        phase="admission",
                        error_audit_store=self._error_audit_store,
                    ),
                }
            return 200, {"jsonrpc": "2.0", "id": request_id,
                         "result": _tool_error("capability_unavailable", {"reason": unavailable})}
        problem = _schema_problem(arguments, operation.input_schema)
        if problem is not None:
            if operation_id in _MIGRATED_INPUT_INVALID_OPERATIONS:
                message = "Input violates this field constraint; this call did not run."
                if problem.get("expected") == "exactly_one_matching_variant" or problem.get("constraint") in {"oneOf", "not"}:
                    message = "Mutually exclusive or incomplete argument combination; check the allowed branch fields for this operation."
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _core_tool_error(
                        ContractViolation(
                            "input.invalid",
                            path=problem.get("path"),
                            expected=problem.get("expected"),
                            message=message,
                            legacy_code="semantic_input_schema_mismatch",
                        ),
                        context=replace(context, operation_id=operation_id),
                        operation=operation,
                        phase="input_validation",
                        error_audit_store=self._error_audit_store,
                        diagnostic_log=self._diagnostic_log,
                    ),
                }
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _contract_tool_error("semantic_input_schema_mismatch", {
                    **problem, "operation_id": operation_id,
                    "category": "arguments", "execution_stage": "input_validation",
                    "call_execution": "not_started",
                    "message": "Input violates this field constraint; this call did not run.",
                    "correction": "Fix the indicated field using expected. If reconciling an earlier uncertain effect, call effects.reconcile with its original operation_id and effect_id.",
                }, context=replace(context, operation_id=operation_id),
                   operation=operation, phase="input_validation",
                   error_audit_store=self._error_audit_store),
            }
        try:
            context = replace(context, operation_id=operation_id)
            result = operation.handler(context, arguments)
        except CORE_ERROR_TYPES as error:
            effect_id = (
                arguments.get("effect_id")
                if isinstance(arguments.get("effect_id"), str)
                else None
            )
            reconcile_reader = (
                error.reconcile_reader
                or _build_reconcile_reader(operation, arguments, effect_id)
            )
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _core_tool_error(
                    error,
                    context=context,
                    operation=operation,
                    phase="handler",
                    effect_id=effect_id,
                    reconcile_reader=reconcile_reader,
                    error_audit_store=self._error_audit_store,
                    diagnostic_log=self._diagnostic_log,
                ),
            }
        except SemanticMcpError as error:
            details = dict(error.details or {})
            if error.code in operation.error_descriptions:
                details.setdefault("message", operation.error_descriptions[error.code])
            if operation.access_mode == "effect":
                # The wrapper cannot infer transaction outcome from an Owner code.
                # Keep any more precise phase/outcome supplied by that Owner.
                recovery = _post_handler_failure(operation, arguments, "handler")
                for key in ("operation_id", "execution_stage", "effect_status",
                            "effect_id", "reconciliation_operation_id", "correction"):
                    if key == "effect_status" and details.get("call_execution") == "not_started":
                        continue
                    if key in recovery:
                        details.setdefault(key, recovery[key])
                if _is_business_unauthorized_code(error.code):
                    details["effect_status"] = "rejected"
                    details.setdefault("call_execution", "not_started")
                    details["correction"] = (
                        "This operation is not authorized for the current root or phase and did not start an effect. "
                        "Stop calling it from this root or hand off to an authorized root."
                    )
            elif operation.access_mode == "reconcile":
                details.setdefault("operation_id", operation.semantic_operation_id)
                details.setdefault("execution_stage", "handler")
                details.setdefault("effect_status", "not_applied")
                details.setdefault("call_execution", "not_started")
            effect_id = (
                arguments.get("effect_id")
                if isinstance(arguments.get("effect_id"), str)
                else None
            )
            reconcile_reader = _build_reconcile_reader(operation, arguments, effect_id)
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _contract_tool_error(
                    error.code,
                    details or None,
                    context=context,
                    operation=operation,
                    phase=str(details.get("execution_stage") or "handler"),
                    effect_id=effect_id,
                    reconcile_reader=reconcile_reader,
                    error_audit_store=self._error_audit_store,
                ),
            }
        except Exception as error:
            from meta_research.database import core_error_from_sqlite

            effect_id = (
                arguments.get("effect_id")
                if isinstance(arguments.get("effect_id"), str)
                else None
            )
            reconcile_reader = _build_reconcile_reader(operation, arguments, effect_id)
            core_err = core_error_from_sqlite(error) or InvariantViolation("internal.error")
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _core_tool_error(
                    core_err,
                    context=context,
                    operation=operation,
                    phase="handler",
                    effect_id=effect_id,
                    reconcile_reader=reconcile_reader,
                    native_type=type(error).__name__,
                    raw_exc=error,
                    error_audit_store=self._error_audit_store,
                    diagnostic_log=self._diagnostic_log,
                ),
            }
        # Post-commit output validation & UTF-8 JSON serialization (strictly orthogonal to committed effect).
        effect_id = (
            arguments.get("effect_id")
            if isinstance(arguments.get("effect_id"), str)
            else None
        )
        output_problem: dict[str, object] | None = None
        encoded: str | None = None
        serialize_error: Exception | None = None
        try:
            output_problem = _schema_problem(result, operation.output_schema)
            if output_problem is None:
                encoded = json.dumps(
                    result, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                )
                encoded.encode("utf-8")
        except Exception as error:
            serialize_error = error
        if output_problem is not None or serialize_error is not None:
            if operation.access_mode == "effect":
                rebuild_effect_id = effect_id or _derived_reconcile_effect_id(
                    operation.semantic_operation_id, arguments
                )
                if rebuild_effect_id is not None:
                    rebuilt = self._try_rebuild_effect_output(
                        context=context,
                        operation=operation,
                        arguments=arguments,
                        effect_id=rebuild_effect_id,
                    )
                    if rebuilt is not None:
                        rebuilt_payload, rebuilt_encoded = rebuilt
                        return 200, {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "result": {
                                "content": [{"type": "text", "text": rebuilt_encoded}],
                                "structuredContent": rebuilt_payload,
                                "isError": False,
                            },
                        }
            if serialize_error is not None:
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _core_tool_error(
                        ProtocolViolation(
                            "output.invalid",
                            message="Handler output could not be serialized to valid UTF-8 JSON.",
                        ),
                        context=context,
                        operation=operation,
                        phase="output_validation",
                        effect_id=effect_id,
                        effect_status=(
                            EffectStatus.APPLIED
                            if operation.access_mode == "effect"
                            else EffectStatus.NOT_STARTED
                        ),
                        reconcile_reader=None,
                        native_type=type(serialize_error).__name__,
                        raw_exc=serialize_error,
                        error_audit_store=self._error_audit_store,
                        diagnostic_log=self._diagnostic_log,
                    ),
                }
            assert output_problem is not None
            if operation.access_mode == "effect":
                return 200, {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": _core_tool_error(
                        ProtocolViolation(
                            "output.invalid",
                            path=output_problem.get("path"),
                            expected=output_problem.get("expected"),
                            message="Handler output violates its contract after commit.",
                            legacy_code="semantic_output_schema_mismatch",
                        ),
                        context=context,
                        operation=operation,
                        phase="output_validation",
                        effect_id=effect_id,
                        effect_status=EffectStatus.APPLIED,
                        reconcile_reader=None,
                        error_audit_store=self._error_audit_store,
                        diagnostic_log=self._diagnostic_log,
                    ),
                }
            return 200, {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _contract_tool_error(
                    "semantic_output_schema_mismatch",
                    {
                        **_post_handler_failure(operation, arguments, "output_validation"),
                        **output_problem,
                    },
                    context=context,
                    operation=operation,
                    phase="output_validation",
                    effect_id=effect_id,
                    reconcile_reader=None,
                    error_audit_store=self._error_audit_store,
                ),
            }
        assert encoded is not None
        return 200, {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": encoded}],
                "structuredContent": result,
                "isError": False,
            },
        }

    def _try_rebuild_effect_output(
        self,
        *,
        context: SemanticCallContext,
        operation: SemanticOperation,
        arguments: dict[str, object],
        effect_id: str,
    ) -> tuple[dict[str, object], str] | None:
        """Attempt read-only authoritative receipt reconstruction after post-commit output failure.

        Never synthesizes success from a failed/waiting inner result or mismatched effect_id,
        and never allows validation/serialization exceptions to escape.
        """
        try:
            rec_op_id = operation.reconciliation_operation_id or "effects.reconcile"
            rec_op = self._operations.get(rec_op_id)
            if rec_op is None or rec_op.access_mode != "reconcile":
                return None
            rec_args: dict[str, object] = (
                {"operation_id": operation.semantic_operation_id, "effect_id": effect_id}
                if rec_op_id == "effects.reconcile"
                else {"effect_id": effect_id}
            )
            _append_reconcile_extras(rec_args, operation.semantic_operation_id, arguments)
            reconciled = rec_op.handler(replace(context, operation_id=rec_op_id), rec_args)
            if not isinstance(reconciled, dict):
                return None
            rec_status = reconciled.get("status")
            if not isinstance(rec_status, str) or rec_status not in {
                "accepted",
                "applied",
                "effect_confirmed",
            }:
                return None
            reconciled_effect_id = reconciled.get("effect_id")
            if (
                reconciled_effect_id is not None
                and reconciled_effect_id != effect_id
            ):
                return None
            non_success_statuses = {
                "failed",
                "waiting",
                "queued",
                "processing",
                "running",
                "in_progress",
                "pending",
                "not_applied",
                "not_found",
                "unknown",
                "unknown_outcome",
            }
            inner = reconciled.get("result")
            if isinstance(inner, dict):
                inner_status = inner.get("status")
                if inner_status is not None and (
                    not isinstance(inner_status, str)
                    or inner_status in non_success_statuses
                ):
                    return None
                inner_effect_id = inner.get("effect_id")
                if inner_effect_id is not None and inner_effect_id != effect_id:
                    return None
            schema = operation.output_schema
            branch_schemas: list[dict[str, object]] = (
                [schema] if isinstance(schema, dict) else []
            )
            if isinstance(schema, dict):
                for kw in ("oneOf", "anyOf"):
                    branches = schema.get(kw)
                    if isinstance(branches, list):
                        branch_schemas.extend(
                            branch for branch in branches if isinstance(branch, dict)
                        )
            expects_result_envelope = any(
                "result" in set(branch.get("required", ()))
                or (
                    isinstance(branch.get("properties"), dict)
                    and "result" in branch["properties"]
                )
                for branch in branch_schemas
            )
            candidates: list[dict[str, object]] = []
            # 1. If the operation returns an unwrapped record (schema does not define a
            #    `result` envelope), prefer the authoritative inner `result` dict directly.
            if not expects_result_envelope and isinstance(inner, dict):
                if _schema_problem(inner, schema) is None:
                    candidates.append(inner)
            # 2. Otherwise (or when no unwrapped `result` exists), validate the top-level
            #    reconciled payload (restoring batch_status for acquisition when present).
            if not candidates and (expects_result_envelope or inner is None):
                top_candidate = dict(reconciled)
                if (
                    operation.semantic_operation_id == "agent_runtime.acquisition.request"
                    and isinstance(top_candidate.get("batch_status"), str)
                ):
                    batch_status = str(top_candidate.pop("batch_status"))
                    top_candidate["status"] = batch_status
                if _schema_problem(top_candidate, schema) is None:
                    candidates.append(top_candidate)
                elif rec_status == "accepted":
                    seen_status_consts: set[str] = set()
                    for branch in branch_schemas:
                        branch_props = branch.get("properties")
                        if not isinstance(branch_props, dict):
                            continue
                        status_schema = branch_props.get("status")
                        if not isinstance(status_schema, dict):
                            continue
                        status_const = status_schema.get("const")
                        if not isinstance(status_const, str):
                            status_enum = status_schema.get("enum")
                            if (
                                isinstance(status_enum, (list, tuple))
                                and len(status_enum) == 1
                                and isinstance(status_enum[0], str)
                            ):
                                status_const = status_enum[0]
                        if (
                            isinstance(status_const, str)
                            and status_const not in seen_status_consts
                        ):
                            seen_status_consts.add(status_const)
                            restored = {**top_candidate, "status": status_const}
                            if _schema_problem(restored, schema) is None:
                                candidates.append(restored)
                                break
            if not candidates:
                return None
            chosen = candidates[0]
            rebuilt_encoded = json.dumps(
                chosen, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            rebuilt_encoded.encode("utf-8")
            return chosen, rebuilt_encoded
        except Exception:
            return None

    def _unavailable_reason(self, operation_id: str, context: SemanticCallContext) -> str | None:
        operation = self._operations.get(operation_id)
        if operation is None:
            return "not_registered"
        if operation_id not in context.authorized_operation_ids:
            return "not_granted"
        # ProtectedCreation is a companion-owned, narrowly scoped runtime.
        # Its material copy/read operations are the explicit exception to the
        # general companion effect gate, while still honoring unavailable_reason.
        creation_material_exception = (
            context.root_kind == "companion"
            and context.phase == "creation_materials"
            and operation_id in (*CREATION_MATERIAL_OPERATION_IDS, "effects.reconcile")
        )
        owners = _ROLE_ONLY_OPERATION_OWNERS.get(operation_id)
        if (
            owners
            and context.root_kind not in owners
            and not creation_material_exception
        ):
            return "root_kind_not_owner"
        if (
            context.root_kind == "companion"
            and operation.access_mode in {"effect", "reconcile"}
            and not creation_material_exception
        ):
            return "root_kind_not_owner"
        if operation.unavailable_reason is not None:
            try:
                return operation.unavailable_reason(replace(context, operation_id=operation_id))
            except Exception:
                return "availability_check_failed"
        return None

    def _discovery_operations(self) -> tuple[SemanticOperation, ...]:
        return (
            SemanticOperation(
                "tools.catalog.page", "harness",
                "Start with currently available research purposes and a few common operations (offset/limit default 20, max 25, next_offset == null ends). Select purpose/topic or non-blank query to search authorized operations including exact readers; blank/whitespace query stays in overview. "
                "Optional query_revision (qrev_) detects catalog changes without binding limit; tool_catalog_changed requires restarting at offset 0.",
                self._catalog_page,
                {"type": "object", "additionalProperties": False, "properties": {
                    "purpose": {"type": "string", "enum": list(PURPOSES), "description": "Research purpose from the overview; expands only this purpose's registered operations."},
                    "topic": {"type": "string", "minLength": 1, "description": "Exact topic from a purpose page, e.g. Human Interact or Literature."},
                    "view": {"type": "string", "enum": ["overview", "operations", "all_contracts"],
                             "description": "Default overview without filters; operations enumerates callable non-reconcile operations; all_contracts inspects all granted contracts including effects.reconcile and reader-driven exact readers."},
                    "include_reconcile": {"type": "boolean", "default": False,
                                          "description": "Default false: hide effects.reconcile recovery from default discovery. Does not expose internal/exact-only operations."},
                    "detail": {"type": "boolean", "default": False,
                               "description": "Default false: return concise summaries. Pass true to include compact input_schema and returns summary inline on each item so callers can skip tools.contracts.read."},
                    "offset": {"type": "integer", "minimum": 0, "default": 0,
                               "description": "Entry offset (0-based) for operations, all_contracts, or overview."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 20,
                              "description": "Maximum operations returned per page (default 20, max 25)."},
                    "query": {"type": "string", "maxLength": 1024, "default": "",
                              "description": "Search text across authorized operation id, owner, or description (blank/whitespace keeps overview)."},
                    "query_revision": {"type": "string", "pattern": "^(?:qrev_[0-9a-z]{12}|[0-9a-f]{64})$",
                                       "description": "Optional qrev_ token returned by the first page; not bound to limit."},
                    "catalog_hash": {"type": "string", "pattern": "^(?:qrev_[0-9a-z]{12}|[0-9a-f]{64})$",
                                     "description": "Alias for query_revision from the preceding page; never an authorization."},
                }},
                {"type": "object", "required": ["items", "offset", "next_offset", "total"],
                 "properties": {"items": {"type": "array", "items": {"type": "object"}},
                    "purposes": {"type": "array", "items": {"type": "object"}},
                    "topics": {"type": "array", "items": {"type": "object"}},
                    "current_root_kind": {"type": "string"},
                    "callable_total": {"type": "integer"},
                    "limit": {"type": "integer"},
                    "overview_total": {"type": "integer"},
                    "query_revision": {"type": "string"},
                    "offset": {"type": "integer"}, "next_offset": {"type": ["integer", "null"]},
                    "total": {"type": "integer"}, "catalog_hash": {"type": "string"}},
                 "additionalProperties": False},
                return_description="Overview returns purposes with callable readers and paginated common items. Purpose/filter or view=operations returns paginated compact operation summaries; next_offset=null ends the page and total==0 means no match.",
                error_descriptions={"tool_catalog_changed": "The grant, filters or available contracts changed vs supplied query_revision/catalog_hash. Restart from offset 0."}),
            SemanticOperation(
                "tools.contracts.read", "harness",
                "Read the live schema, return and error contract for one exact currently granted operation_id. "
                "Unknown, ungranted or unavailable operations return capability_unavailable with a reason. "
                "The contract is descriptive; tools/call rechecks current authority and service availability.",
                self._contract_read,
                {"type": "object", "additionalProperties": False, "required": ["operation_id"],
                 "properties": {"operation_id": {"type": "string", "minLength": 1, "maxLength": 256}}},
                {"type": "object", "required": [
                    "operation_id", "name", "title", "description", "inputSchema",
                    "outputSchema", "owning_module", "access_mode",
                    "callable_in_current_session",
                    "operation_contract_version", "reconciliation_operation_id",
                    "returns", "errors",
                ], "properties": {
                    "operation_id": {"type": "string"}, "name": {"type": "string"},
                    "title": {"type": "string"}, "description": {"type": "string"},
                    "inputSchema": {"type": "object"}, "outputSchema": {"type": "object"},
                    "owning_module": {"type": "string"},
                    "access_mode": {"type": "string"},
                    "callable_in_current_session": {"type": "boolean"},
                    "owner_root_kinds": {"type": "array", "items": {"type": "string"}},
                    "operation_contract_version": {"type": "string"},
                    "reconciliation_operation_id": {"type": ["string", "null"]},
                    "returns": {"type": "string"}, "errors": {"type": "object"},
                }, "additionalProperties": False},
                return_description="Returns the registered operation's exact input/output schema and description plus ownership, mode, reconciliation, return and error documentation. Call its unchanged identity through tools.call or directly through MCP tools/call.",
                error_descriptions={"capability_unavailable": "details.reason distinguishes not_registered, not_granted and the current service's unavailable reason; no hidden contract is returned."}),
        )

    def _available_operations(self, context: SemanticCallContext):
        return [operation for name, operation in self._operations.items()
                if self._unavailable_reason(name, context) is None]

    def _catalog_operations(self, context: SemanticCallContext):
        """Return granted operations whose contracts remain inspectable.

        A role-owned effect is part of the session's registered MCP surface even
        when this root cannot execute it. Service and configuration failures are
        omitted so a catalog page does not promise an unavailable handler. A
        static role-authorization failure remains visible because it describes
        a registered contract that another session may own.
        """
        return [
            operation
            for name, operation in self._operations.items()
            if name in context.authorized_operation_ids
            and self._catalog_contract_visible_reason(
                self._unavailable_reason(name, context)
            )
        ]

    @staticmethod
    def _catalog_contract_visible_reason(reason: str | None) -> bool:
        return (
            reason is None
            or reason == "root_kind_not_owner"
            or reason.endswith("_unauthorized")
        )

    def _filtered_catalog_operations(
        self,
        context: SemanticCallContext,
        *,
        callable_only: bool = True,
        include_reconcile: bool | None = None,
        include_internal: bool = False,
        include_exact_readers: bool = False,
    ):
        operations = self._catalog_operations(context)
        if callable_only:
            operations = [
                op
                for op in operations
                if self._unavailable_reason(op.semantic_operation_id, context) is None
            ]
        if not include_internal:
            visible_ids = {op.semantic_operation_id for op in operations}
            hidden = set(_CATALOG_DEFAULT_HIDDEN_OPERATION_IDS)
            if not include_exact_readers:
                for exact_reader_id, parent_page_id in _READER_DRIVEN_EXACT_READERS.items():
                    if parent_page_id in visible_ids:
                        hidden.add(exact_reader_id)
            operations = [
                op
                for op in operations
                if op.semantic_operation_id not in hidden
            ]
        if include_reconcile is False:
            operations = [op for op in operations if op.access_mode != "reconcile"]
        elif include_reconcile is None:
            non_reconcile = [op for op in operations if op.access_mode != "reconcile"]
            if any(
                op.semantic_operation_id not in TOOL_DISCOVERY_OPERATION_IDS
                for op in non_reconcile
            ):
                operations = non_reconcile
        return operations

    def _overview(self, context: SemanticCallContext) -> dict[str, object]:
        operations = self._filtered_catalog_operations(context)
        if not set(TOOL_DISCOVERY_OPERATION_IDS) <= {op.semantic_operation_id for op in operations}:
            return {}
        return {
            "purposes": [{"purpose": item["purpose"], "summary": item["summary"]}
                         for item in purpose_overview(operations)],
            "common_operations": [{"operation_id": item["operation_id"], "summary": item["summary"]}
                                  for item in common_operations(operations)],
        }

    def _provider_tools(self, context: SemanticCallContext) -> list[dict[str, object]]:
        operations = self._available_operations(context)
        names = {op.semantic_operation_id for op in operations}
        if set(TOOL_DISCOVERY_OPERATION_IDS) <= names:
            return [self._operations[name].tool() for name in TOOL_DISCOVERY_OPERATION_IDS] + [call_tool()]
        # Narrow host channels (e.g. the recorder's one read-only source) have
        # no discovery grant. Keep their actual contracts directly usable.
        return [operation.tool() for operation in operations]

    def _catalog_page(self, context: SemanticCallContext, arguments: dict[str, object]) -> dict[str, object]:
        from meta_research.research_pagination import (
            DEFAULT_LIST_PAGE_LIMIT,
            MAX_LIST_PAGE_LIMIT,
            bind_page,
        )
        raw_query = str(arguments.get("query") or "")
        query = raw_query.strip().casefold()
        purpose, topic = arguments.get("purpose"), arguments.get("topic")
        raw_view = arguments.get("view")
        all_contracts = raw_view == "all_contracts"
        callable_only = not all_contracts
        raw_include_reconcile = arguments.get("include_reconcile")
        if raw_include_reconcile is None:
            include_reconcile: bool | None = (
                True
                if (all_contracts or topic == "Unknown outcomes and recovery")
                else None
            )
        else:
            include_reconcile = bool(raw_include_reconcile)
        include_internal = all_contracts
        include_exact_readers = all_contracts or bool(query)
        available = self._filtered_catalog_operations(
            context,
            callable_only=callable_only,
            include_reconcile=include_reconcile,
            include_internal=include_internal,
            include_exact_readers=include_exact_readers,
        )
        operations = [operation for operation in available
                      if (purpose is None or any(p == purpose for p, _ in purpose_paths(operation.semantic_operation_id, operation.owning_module, operation.access_mode)))
                      and (topic is None or any(t == topic and (purpose is None or p == purpose)
                           for p, t in purpose_paths(operation.semantic_operation_id, operation.owning_module, operation.access_mode)))
                      and (not query or query in (operation.semantic_operation_id + " " + operation.owning_module + " " + operation.description).casefold())]
        view = "operations" if all_contracts else (raw_view or ("operations" if purpose or topic or query else "overview"))
        detail = bool(arguments.get("detail", False))
        offset, limit = int(arguments.get("offset", 0)), int(arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT))
        if offset < 0 or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
            raise SemanticMcpError("semantic_input_schema_mismatch")
        expected = arguments.get("query_revision") or arguments.get("catalog_hash")
        try:
            qrev = bind_page(
                {
                    "entry": "tools_catalog",
                    "grant": context.channel_grant_ref,
                    "query": query,
                    "purpose": purpose,
                    "topic": topic,
                    "view": raw_view or view,
                    "callable_only": callable_only,
                    "include_reconcile": include_reconcile,
                    "include_internal": include_internal,
                    "detail": detail,
                },
                {
                    "registered": self._catalog_hash,
                    "ops": [operation.semantic_operation_id for operation in operations],
                },
                offset=offset,
                query_revision=expected,
                require_revision=False,
            )
        except OwnerConflict as error:
            raise SemanticMcpError("tool_catalog_changed", {"restart_offset": 0}) from error
        if view == "overview":
            callable_ids = {
                op.semantic_operation_id
                for op in operations
                if self._unavailable_reason(op.semantic_operation_id, context) is None
            }
            by_name = {op.semantic_operation_id: op for op in operations}
            all_overview_items = [
                self._operation_summary(by_name[item["operation_id"]], context, detail=detail)
                for item in common_operations(operations)
            ]
            paged_overview = all_overview_items[offset:offset + limit]
            next_overview_offset = (
                offset + len(paged_overview)
                if paged_overview and offset + len(paged_overview) < len(all_overview_items)
                else None
            )
            enriched_purposes = []
            for entry in purpose_overview(operations):
                purpose_name = entry["purpose"]
                in_purpose = [
                    op
                    for op in operations
                    if any(
                        p == purpose_name
                        for p, _ in purpose_paths(
                            op.semantic_operation_id, op.owning_module, op.access_mode
                        )
                    )
                ]
                total_ops = len(in_purpose)
                callable_ops = sum(
                    1 for op in in_purpose if op.semantic_operation_id in callable_ids
                )
                enriched_purposes.append(
                    {
                        **entry,
                        "total_operations": total_ops,
                        "callable_operations": callable_ops,
                        "inspectable_only_operations": total_ops - callable_ops,
                        "callable_in_current_session": callable_ops > 0,
                    }
                )
            return {
                "purposes": enriched_purposes,
                "items": paged_overview,
                "current_root_kind": context.root_kind,
                "callable_total": len(callable_ids),
                "offset": offset,
                "limit": limit,
                "next_offset": next_overview_offset,
                "total": len(operations),
                "overview_total": len(all_overview_items),
                "query_revision": qrev,
                "catalog_hash": qrev,
            }
        topics = sorted({t for operation in operations for p, t in purpose_paths(operation.semantic_operation_id, operation.owning_module, operation.access_mode)
                         if p == purpose}) if purpose else []
        paged_ops = operations[offset:offset + limit]
        return {"items": [self._operation_summary(operation, context, detail=detail) for operation in paged_ops],
                "topics": [{"topic": value, "reader": {"operation_id": "tools.catalog.page", "arguments": {"purpose": purpose, "topic": value}}}
                           for value in topics],
                "offset": offset, "limit": limit,
                "next_offset": offset + len(paged_ops) if paged_ops and offset + len(paged_ops) < len(operations) else None,
                "total": len(operations), "query_revision": qrev, "catalog_hash": qrev}

    def _operation_summary(
        self, operation: SemanticOperation, context: SemanticCallContext, *, detail: bool = False
    ) -> dict[str, object]:
        reason = self._unavailable_reason(operation.semantic_operation_id, context)
        owners = _ROLE_ONLY_OPERATION_OWNERS.get(operation.semantic_operation_id)
        return {
            **operation_summary(operation, detail=detail),
            "callable_in_current_session": reason is None,
            **({"owner_root_kinds": sorted(owners)} if owners else {}),
        }

    def _contract_read(self, context: SemanticCallContext, arguments: dict[str, object]) -> dict[str, object]:
        operation_id = str(arguments["operation_id"])
        reason = self._unavailable_reason(operation_id, context)
        if reason is not None and not self._catalog_contract_visible_reason(reason):
            raise SemanticMcpError("capability_unavailable", {"reason": reason})
        operation = self._operations[operation_id]
        owners = _ROLE_ONLY_OPERATION_OWNERS.get(operation_id)
        return {**operation.tool(), "operation_id": operation_id,
                "owning_module": operation.owning_module, "access_mode": operation.access_mode,
                "callable_in_current_session": reason is None,
                **({"owner_root_kinds": sorted(owners)} if owners else {}),
                "operation_contract_version": operation.operation_contract_version,
                "reconciliation_operation_id": operation.reconciliation_operation_id,
                "returns": "Success: isError=false; structuredContent matches outputSchema. content contains the same JSON. "
                           "Operation-specific pagination, units and acceptance semantics are in description and schemas. "
                           + operation.return_description,
                "errors": {"description": "Failure: isError=true; text contains the same JSON code/details as structuredContent. "
                           "Owner codes/details remain intact; normal Owner status is business state, not a transport failure. "
                           "A revoked or stale channel returns HTTP 401 mcp_channel_authentication_required. "
                           "Input diagnostics identify path, requirement and expected without echoing submitted values. "
                           "For an uncertain effect result, use reconciliation_operation_id (effects.reconcile) with the original operation_id and effect_id before any new write. "
                           "Handler failures do not establish whether an effect committed. Host/tool contract defects require host repair, not changing research conclusions.",
                           "operation_codes": dict(operation.error_descriptions),
                           "gateway_codes": ["capability_unavailable", "semantic_input_schema_mismatch",
                                             "semantic_output_schema_mismatch", "semantic_operation_failed"]}}

    def _validate_catalog(
        self, operations: tuple[SemanticOperation, ...]
    ) -> None:
        for operation in operations:
            if (
                not operation.semantic_operation_id
                or not operation.owning_module
                or not operation.description
                or not isinstance(operation.return_description, str)
                or not isinstance(operation.error_descriptions, dict)
                or any(not isinstance(code, str) or not code or not isinstance(description, str)
                       or not description for code, description in operation.error_descriptions.items())
                or (operation.unavailable_reason is not None and not callable(operation.unavailable_reason))
                or not _valid_schema_contract(operation.input_schema)
                or not _valid_schema_contract(operation.output_schema)
                or operation.input_schema.get("type") != "object"
                or operation.output_schema.get("type") != "object"
                or operation.access_mode
                not in {"read", "effect", "reconcile", "verify"}
            ):
                raise SemanticMcpError("semantic_operation_schema_invalid")
            if operation.access_mode == "effect":
                reconciliation_id = operation.reconciliation_operation_id
                reconciliation = self._operations.get(reconciliation_id or "")
                if (
                    reconciliation is None
                    or reconciliation.access_mode != "reconcile"
                    or (
                        reconciliation_id != "effects.reconcile"
                        and reconciliation.owning_module != operation.owning_module
                    )
                ):
                    raise SemanticMcpError(
                        "semantic_effect_reconciliation_required"
                    )
            elif operation.reconciliation_operation_id is not None:
                raise SemanticMcpError("semantic_operation_schema_invalid")


_COMBINATOR_OR_VALUE_KEYS = frozenset(
    {"const", "enum", "oneOf", "anyOf", "allOf", "if", "not"}
)


def _json_equal(left: object, right: object) -> bool:
    """Compare decoded JSON values while distinguishing bool from int."""

    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, dict) and isinstance(right, dict):
        return set(left) == set(right) and all(
            _json_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _json_equal(left_item, right_item) for left_item, right_item in zip(left, right)
        )
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return type(left) is type(right) and left == right


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _valid_schema_contract(schema: object, *, allow_implicit_type: bool = False) -> bool:
    if not isinstance(schema, dict):
        return False
    schema_type = schema.get("type")
    if "type" in schema:
        if isinstance(schema_type, list):
            return bool(schema_type) and all(
                isinstance(member, str)
                and _valid_schema_contract({**schema, "type": member}, allow_implicit_type=allow_implicit_type)
                for member in schema_type
            )
        if schema_type not in {
            "object",
            "array",
            "string",
            "integer",
            "number",
            "boolean",
            "null",
        }:
            return False
    elif not allow_implicit_type and not (_COMBINATOR_OR_VALUE_KEYS & set(schema)):
        return False

    enum = schema.get("enum")
    if "enum" in schema and (not isinstance(enum, list) or not enum):
        return False
    if "pattern" in schema:
        pattern = schema["pattern"]
        if not isinstance(pattern, str):
            return False
        try:
            re.compile(pattern)
        except re.error:
            return False
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        if key in schema and not _is_non_negative_int(schema[key]):
            return False
    if (
        "minLength" in schema
        and "maxLength" in schema
        and schema["minLength"] > schema["maxLength"]
    ):
        return False
    if (
        "minItems" in schema
        and "maxItems" in schema
        and schema["minItems"] > schema["maxItems"]
    ):
        return False
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        return False
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key in schema and not _is_finite_number(schema[key]):
            return False
    if "minimum" in schema and "maximum" in schema and schema["minimum"] > schema["maximum"]:
        return False
    if (
        "exclusiveMinimum" in schema
        and "exclusiveMaximum" in schema
        and schema["exclusiveMinimum"] >= schema["exclusiveMaximum"]
    ):
        return False
    if "required" in schema:
        required = schema["required"]
        if (
            not isinstance(required, list)
            or not all(isinstance(item, str) and item for item in required)
            or len(required) != len(set(required))
        ):
            return False
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        return False
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict) or not all(
            isinstance(name, str)
            and name
            and _valid_schema_contract(property_schema, allow_implicit_type=allow_implicit_type)
            for name, property_schema in properties.items()
        ):
            return False
    if "items" in schema and not _valid_schema_contract(
        schema["items"], allow_implicit_type=allow_implicit_type
    ):
        return False
    for comb in ("oneOf", "anyOf", "allOf"):
        if comb in schema:
            branches = schema[comb]
            if not isinstance(branches, list) or not branches or not all(
                _valid_schema_contract(branch, allow_implicit_type=True) for branch in branches
            ):
                return False
    for cond in ("if", "then", "else", "not"):
        if cond in schema and not _valid_schema_contract(
            schema[cond], allow_implicit_type=True
        ):
            return False
    return True


def _matches_schema(value: object, schema: dict[str, object]) -> bool:
    return _schema_problem(value, schema) is None


def _matches_json_type(value: object, schema_type: str) -> bool:
    if schema_type == "object":
        return isinstance(value, dict)
    if schema_type == "array":
        return isinstance(value, list)
    if schema_type == "string":
        return isinstance(value, str)
    if schema_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if schema_type == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
    if schema_type == "boolean":
        return isinstance(value, bool)
    return value is None


def _not_expected_summary(not_schema: dict[str, object]) -> object:
    if set(not_schema) == {"required"} and isinstance(not_schema["required"], list):
        return {"forbidden_fields": list(not_schema["required"])}
    return "must_not_match_disallowed_variant"


def _branch_discriminator_values(branch: dict[str, object], key: str) -> list[object]:
    props = branch.get("properties")
    if not isinstance(props, dict):
        return []
    prop = props.get(key)
    if not isinstance(prop, dict):
        return []
    if "const" in prop:
        return [prop["const"]]
    if isinstance(prop.get("enum"), list):
        return list(prop["enum"])
    return []


def _best_branch_problem(
    value: object,
    branches: list[dict[str, object]],
    failures: list[dict[str, object] | None],
    path: tuple[str | int, ...],
    keyword: str,
) -> dict[str, object]:
    if isinstance(value, dict):
        # Detect single-field discriminator mismatch across all variants without echoing values.
        prop_sets = [
            set(branch["properties"])
            for branch in branches
            if isinstance(branch, dict) and isinstance(branch.get("properties"), dict)
        ]
        if prop_sets and len(prop_sets) == len(branches):
            common_props = set.intersection(*prop_sets)
            disc_candidates = []
            for key in sorted(common_props):
                per_branch = [_branch_discriminator_values(branch, key) for branch in branches]
                if all(per_branch):
                    disc_candidates.append((key, per_branch))
            if len(disc_candidates) == 1:
                disc_key, per_branch = disc_candidates[0]
                if disc_key in value:
                    submitted_val = value[disc_key]
                    if not any(
                        any(_json_equal(submitted_val, allowed) for allowed in opts)
                        for opts in per_branch
                    ):
                        all_allowed: list[object] = []
                        for opts in per_branch:
                            for opt in opts:
                                if not any(_json_equal(opt, seen) for seen in all_allowed):
                                    all_allowed.append(opt)
                        return {
                            "path": [*path, disc_key],
                            "requirement": "enum" if len(all_allowed) > 1 else "const",
                            "expected": all_allowed if len(all_allowed) > 1 else all_allowed[0],
                        }

        scored: list[tuple[tuple[int, int, int, int], dict[str, object]]] = []
        for idx, (branch, failure) in enumerate(zip(branches, failures)):
            if failure is None or not isinstance(branch, dict):
                continue
            props = branch.get("properties")
            disc_matches = 0
            disc_mismatches = 0
            if isinstance(props, dict):
                for key, prop_schema in props.items():
                    if not isinstance(prop_schema, dict) or key not in value:
                        continue
                    if "const" in prop_schema:
                        if _json_equal(value[key], prop_schema["const"]):
                            disc_matches += 1
                        else:
                            disc_mismatches += 1
                    elif isinstance(prop_schema.get("enum"), list):
                        if any(_json_equal(value[key], opt) for opt in prop_schema["enum"]):
                            disc_matches += 1
                        else:
                            disc_mismatches += 1
            req = branch.get("required")
            req_present = (
                sum(1 for key in req if key in value) if isinstance(req, list) else 0
            )
            failure_depth = max(0, len(failure["path"]) - len(path))
            score = (
                1 if disc_matches > 0 and disc_mismatches == 0 else 0,
                disc_matches - disc_mismatches,
                req_present + (1 if failure["requirement"] not in {"type", "const"} else 0),
                failure_depth,
                -idx,
            )
            scored.append((score, failure))
        if scored:
            scored.sort(key=lambda item: item[0], reverse=True)
            best_score, best_failure = scored[0]
            if best_score[0] > 0 or len(best_failure["path"]) > len(path):
                return best_failure

    deepest = [
        failure
        for failure in failures
        if failure is not None and len(failure["path"]) > len(path)
    ]
    if deepest:
        return max(deepest, key=lambda item: len(item["path"]))
    return {"path": list(path), "requirement": keyword, "expected": "matching_variant"}


def _schema_problem(
    value: object, schema: dict[str, object], path: tuple[str | int, ...] = (),
) -> dict[str, object] | None:
    """Explain the first failed contract check without echoing submitted values."""

    def problem(requirement: str, expected: object, at=path):
        return {"path": list(at), "requirement": requirement, "expected": expected}

    if "const" in schema and not _json_equal(value, schema["const"]):
        return problem("const", schema["const"])
    enum = schema.get("enum")
    if isinstance(enum, list) and not any(_json_equal(value, item) for item in enum):
        return problem("enum", enum)
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        if any(_matches_schema(value, {**schema, "type": member}) for member in schema_type):
            return None
        # Preserve the actual constraint when the value has an allowed type.
        for member in schema_type:
            candidate = _schema_problem(value, {**schema, "type": member}, path)
            if candidate is not None and candidate["requirement"] != "type":
                return candidate
        return problem("type", schema_type)
    if isinstance(schema_type, str) and not _matches_json_type(value, schema_type):
        return problem("type", schema_type)

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                return problem("required", "present", (*path, name))
        if schema.get("additionalProperties") is False and any(name not in properties for name in value):
            # Unknown property names can themselves contain secrets; show allowed names.
            return problem("additionalProperties", list(properties))
        for name, child in properties.items():
            if name in value:
                failure = _schema_problem(value[name], child, (*path, name))
                if failure is not None:
                    return failure
    elif isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            return problem("minItems", schema["minItems"])
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return problem("maxItems", schema["maxItems"])
        if schema.get("uniqueItems") is True:
            seen_items: list[object] = []
            for item in value:
                if any(_json_equal(item, prev) for prev in seen_items):
                    return problem("uniqueItems", True)
                seen_items.append(item)
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                failure = _schema_problem(item, items, (*path, index))
                if failure is not None:
                    return failure
    elif isinstance(value, str):
        for key, failed in (
            ("minLength", len(value) < schema.get("minLength", 0)),
            ("maxLength", len(value) > schema.get("maxLength", len(value))),
        ):
            if failed:
                return problem(key, schema[key])
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            return problem("pattern", schema["pattern"])
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        for key, failed in (
            ("minimum", "minimum" in schema and value < schema["minimum"]),
            ("maximum", "maximum" in schema and value > schema["maximum"]),
            ("exclusiveMinimum", "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]),
            ("exclusiveMaximum", "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]),
        ):
            if failed:
                return problem(key, schema[key])

    if "allOf" in schema:
        for branch in schema["allOf"]:
            failure = _schema_problem(value, branch, path)
            if failure is not None:
                return failure
    if "if" in schema:
        if _schema_problem(value, schema["if"], path) is None:
            if "then" in schema:
                failure = _schema_problem(value, schema["then"], path)
                if failure is not None:
                    return failure
        elif "else" in schema:
            failure = _schema_problem(value, schema["else"], path)
            if failure is not None:
                return failure
    if "not" in schema and _schema_problem(value, schema["not"], path) is None:
        return problem("not", _not_expected_summary(schema["not"]))
    for keyword in ("oneOf", "anyOf"):
        if keyword in schema:
            branches = schema[keyword]
            failures = [_schema_problem(value, branch, path) for branch in branches]
            matched = sum(1 for item in failures if item is None)
            if keyword == "oneOf":
                if matched > 1:
                    return problem("oneOf", "exactly_one_matching_variant")
                if matched == 0:
                    return _best_branch_problem(value, branches, failures, path, keyword)
            elif matched == 0:
                return _best_branch_problem(value, branches, failures, path, keyword)
    return None


def _post_handler_failure(
    operation: SemanticOperation, arguments: dict[str, object], stage: str,
) -> dict[str, object]:
    details: dict[str, object] = {
        "operation_id": operation.semantic_operation_id,
        "category": "tool_contract" if stage == "output_validation" else "host_failure",
        "execution_stage": stage,
        "message": ("Handler output violates its contract."
                    if stage == "output_validation" else "Handler failed without a valid receipt."),
        "correction": "Report this operation to the tool owner; do not alter research facts to bypass it.",
    }
    if operation.access_mode == "effect":
        details.update({
            "effect_status": "unknown",
            "reconciliation_operation_id": operation.reconciliation_operation_id,
            "correction": "Reconcile via effects.reconcile with the original operation_id and effect_id first. Preserve accepted work; do not resubmit while the outcome is unknown.",
        })
        if isinstance(arguments.get("effect_id"), str):
            details["effect_id"] = arguments["effect_id"]
    elif operation.access_mode == "reconcile":
        details.update({
            "effect_status": "not_applied",
            "call_execution": "not_started",
            "correction": "Reconciliation read failed without modifying state; retry the read once the underlying issue clears.",
        })
        if isinstance(arguments.get("effect_id"), str):
            details["effect_id"] = arguments["effect_id"]
    return details


def _jsonrpc_error(
    request_id: object, code: int, message: str
) -> dict[str, object]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _append_reconcile_extras(
    args: dict[str, object],
    target_operation_id: str,
    arguments: dict[str, object],
) -> None:
    """Attach operation-specific optional reconciliation keys supported by `effects.reconcile`."""
    if target_operation_id == "human_request.open":
        predecessor = arguments.get("predecessor_request_ref")
        if isinstance(predecessor, str) and predecessor.strip():
            args["predecessor_request_ref"] = predecessor.strip()
    elif target_operation_id in {"human_guidance.read", "human_guidance.feedback"}:
        delivery_ref = arguments.get("delivery_ref")
        if isinstance(delivery_ref, str) and delivery_ref.strip():
            args["delivery_ref"] = delivery_ref.strip()


def _derived_reconcile_effect_id(
    target_operation_id: str,
    arguments: dict[str, object],
) -> str | None:
    """Reuse existing business-key derivation when caller omitted optional effect_id."""
    if target_operation_id == "human_guidance.read":
        delivery_ref = arguments.get("delivery_ref")
        if isinstance(delivery_ref, str) and delivery_ref.strip():
            return f"delivery-read:{delivery_ref.strip()}"
    elif target_operation_id == "human_request.open":
        target_ref = arguments.get("target_ref")
        if isinstance(target_ref, str) and target_ref.strip():
            return f"cap-auth:{target_ref.strip()}"
    return None


def _build_reconcile_reader(
    operation: SemanticOperation,
    arguments: dict[str, object],
    effect_id: str | None,
) -> dict[str, object] | None:
    """Derive a valid, non-self-referential reconciliation reader for mutating effects only.

    Reconcile read failures (`access_mode == "reconcile"`) MUST NEVER emit a self-referential
    reconcile_reader or spawn a reconcile task targeting reconcile itself.
    """
    if operation.access_mode != "effect":
        return None
    resolved_effect_id = (
        effect_id
        if isinstance(effect_id, str) and effect_id.strip()
        else _derived_reconcile_effect_id(operation.semantic_operation_id, arguments)
    )
    if resolved_effect_id is None:
        return None
    rec_op = operation.reconciliation_operation_id or "effects.reconcile"
    if rec_op == "effects.reconcile" and operation.semantic_operation_id == "effects.reconcile":
        return None
    args: dict[str, object] = (
        {"operation_id": operation.semantic_operation_id, "effect_id": resolved_effect_id}
        if rec_op == "effects.reconcile"
        else {"effect_id": resolved_effect_id}
    )
    _append_reconcile_extras(args, operation.semantic_operation_id, arguments)
    return {"operation_id": rec_op, "arguments": args}


def _tool_error(code: str, details: dict[str, object] | None = None) -> dict[str, object]:
    payload = redact_value(
        {"code": code, **({"details": details} if details is not None else {})}
    )
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ),
            }
        ],
        "structuredContent": payload,
        "isError": True,
    }


# Strict whitelist of safe structural keys permitted in unmigrated legacy MCP bridge details.
# Stops raw `details` passthrough (no `actual`, `handoff`, `native_error`, `headers`, secrets, etc.).
_SAFE_LEGACY_MCP_DETAIL_KEYS = frozenset({
    "path",
    "field_path",
    "requirement",
    "expected",
    "message",
    "correction",
    "reason",
    "reason_code",
    "fields",
    "maximum",
    "required_bytes",
    "restart_offset",
    "execution_stage",
    "call_execution",
    "effect_id",
    "reconciliation_operation_id",
    "expected_effect_id",
    "operation_id",
    "category",
    "owner_root_kinds",
    "current_root_kind",
    "source_ref",
    "source_hash",
    "version_ref",
    "context_pack_ref",
    "target_ref",
    "run_ref",
    "attempt_ref",
    "fence_ref",
    "root_session_ref",
    "status",
    "next_retry_at",
    "reasons",
    "http_status",
    "outcome",
    "call_ref",
    "protocol",
})


def _audit_best_effort(
    error_audit_store: ErrorAuditStore | None,
    contract,
    *,
    effect: bool,
    reconcile: bool = False,
) -> None:
    if error_audit_store is None or reconcile:
        return
    if not effect and contract.recovery_owner is RecoveryOwner.AGENT:
        return
    recorder = getattr(error_audit_store, "record_best_effort", None)
    if callable(recorder):
        recorder(contract)
        return
    try:
        error_audit_store.record(contract)
    except Exception as exc:
        _mark_audit_degraded(type(exc).__name__)


def _tool_envelope_error(envelope: dict[str, object]) -> dict[str, object]:
    safe_envelope = redact_value(envelope)
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    safe_envelope,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ),
            }
        ],
        "structuredContent": safe_envelope,
        "isError": True,
    }


def _core_tool_error(
    error: Exception,
    *,
    context: SemanticCallContext | None = None,
    operation: SemanticOperation | None = None,
    phase: str = "handler",
    effect_id: str | None = None,
    effect_status: EffectStatus | None = None,
    reconcile_reader: dict[str, object] | None = None,
    native_type: str | None = None,
    raw_exc: BaseException | None = None,
    error_audit_store: ErrorAuditStore | None = None,
    diagnostic_log: RestrictedDiagnosticLog | None = None,
) -> dict[str, object]:
    operation_id = (
        operation.semantic_operation_id
        if operation is not None
        else context.operation_id
        if context is not None and context.operation_id
        else "mcp"
    )
    effect = operation is not None and operation.access_mode == "effect"
    operation_ref = context.operation_ref(effect_id) if context is not None else None
    scope_refs = (
        {
            "run_ref": context.run_ref,
            "attempt_ref": context.attempt_ref,
        }
        if context is not None
        else None
    )
    contract = error_contract_from_core_error(
        error,
        phase=phase,
        operation_id=operation_id,
        effect=effect,
        effect_status=effect_status,
        operation_ref=operation_ref,
        effect_id=effect_id,
        correlation_ref=(context.correlation_ref() if context is not None else None),
        external_billable=bool(operation.external_billable if operation is not None else False),
        reconcile_reader=reconcile_reader,
        scope_refs=scope_refs,
        native_type=native_type,
    )
    _audit_best_effort(
        error_audit_store,
        contract,
        effect=effect,
        reconcile=(operation is not None and operation.access_mode == "reconcile"),
    )
    if diagnostic_log is not None and (
        raw_exc is not None or contract.recovery_owner is not RecoveryOwner.AGENT
    ):
        diagnostic_log.record(contract, exc=raw_exc or error)
    return _tool_envelope_error(contract.as_agent_envelope())


def _contract_tool_error(
    code: str,
    details: dict[str, object] | None = None,
    *,
    context: SemanticCallContext | None = None,
    operation: SemanticOperation | None = None,
    phase: str = "handler",
    effect_id: str | None = None,
    reconcile_reader: dict[str, object] | None = None,
    error_audit_store: ErrorAuditStore | None = None,
) -> dict[str, object]:
    operation_id = (
        operation.semantic_operation_id
        if operation is not None
        else context.operation_id
        if context is not None and context.operation_id
        else "mcp"
    )
    effect = operation is not None and operation.access_mode == "effect"
    operation_ref = (
        context.operation_ref(effect_id)
        if context is not None
        else None
    )
    contract_input: dict[str, object] = dict(details or {})
    if context is not None:
        contract_input.setdefault("run_ref", context.run_ref)
        contract_input.setdefault("attempt_ref", context.attempt_ref)
    contract = error_contract_from_legacy(
        code,
        contract_input,
        phase=phase,
        operation_id=operation_id,
        effect=effect,
        operation_ref=operation_ref,
        effect_id=effect_id,
        correlation_ref=(context.correlation_ref() if context is not None else None),
        external_billable=bool(operation.external_billable if operation is not None else False),
        reconcile_reader=reconcile_reader,
    )
    _audit_best_effort(
        error_audit_store,
        contract,
        effect=effect,
        reconcile=(operation is not None and operation.access_mode == "reconcile"),
    )

    envelope = contract.as_agent_envelope()
    projected: dict[str, object] = {
        "owner": envelope["owner"],
        "effect_status": envelope["effect_status"],
        "path": envelope["path"],
    }
    if "expected" in envelope:
        projected["expected"] = envelope["expected"]
    if "message" in envelope:
        projected["message"] = envelope["message"]
    if "reconcile_reader" in envelope:
        projected["reconcile_reader"] = envelope["reconcile_reader"]
    if contract.field_path:
        projected["field_path"] = list(contract.field_path)
    if contract.correction:
        projected["correction"] = redact_text(contract.correction)
    projected["category"] = contract.category

    # Copy ONLY whitelisted safe legacy structural fields (all sanitized); drop arbitrary raw keys.
    for key, value in (details or {}).items():
        if key not in _SAFE_LEGACY_MCP_DETAIL_KEYS:
            continue
        if key == "path" and isinstance(value, list):
            projected["path"] = _sanitize_agent_value(value)
        elif key not in projected or projected[key] is None:
            projected[key] = _sanitize_agent_value(value)

    return _tool_error(contract.legacy_code or contract.code, projected)


def _token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
