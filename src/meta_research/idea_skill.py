from __future__ import annotations

from meta_research.sealed_provider_operations import (
    ProviderOperationUnavailable as IdeaSkillUnavailable,
    ProviderTransportLimits,
    _fsync_directory,
    inspect_stage_delivered_scope,
    operation_transport_limits as _operation_transport_limits,
    hard_ceiling_checkpoint as _provider_hard_ceiling_checkpoint,
    _provider_hard_ceiling_error,
    native_session_unavailable as _provider_native_session_unavailable,
    _provider_terminal_contract_checkpoint,
    _sanitize_contract_diagnostic,
    read_completed_operation as _read_completed_operation,
    _read_result_text as _read_idea_result,
    read_business_input as _read_operation_business_input,
    completed_native_inputs,
    read_invocation as _read_operation_invocation,
    read_sealed_invocation as _read_sealed_operation_invocation,
    read_spool_text as _read_spool_text,
    _recover_failed_native_session,
    _reject_non_finite_json_constant,
    _require_success_exit,
    verify_native_session as _verified_native_session,
    verify_operation_inputs as _verified_operation_inputs,
    _verified_success_exit,
    _with_failed_native_session,
    _write_completed_operation,
    _write_durable,
    _write_exclusive,
    write_exit_marker as _write_exit_marker,
    _write_local_exit_receipt,
    PROVIDER_OPERATION_SCHEMA as _CODEX_PROVIDER_OPERATION_SCHEMA,
    _COMPLETION_ENVELOPE_MAX_BYTES,
)

from meta_research.resource_preparation import resource_preparation, prepared_resource, resource_bytes, resource_sha256
from meta_research.native_guidance import native_guidance_operation, bind_live_guidance, live_native_argv, native_human_input_history

from contextlib import ExitStack
from meta_research.external_mcp import ExternalMcpAccess, ExternalMcpError, ExternalMcpRuntime, compose_external_mcp_prompt
from meta_research.external_mcp_client import ExternalMcpClientError

from meta_research.human_guidance import (FrozenGuidanceBinding, GuidanceRuntimeScope, StageGuidanceOperation, GUIDANCE_ROOT_KINDS, guidance_prompt, human_response_prompt)

from meta_research.context_presentation import stage_context_json, stage_position_prompt, STAGE_CONTEXT_DELIVERY_GUIDANCE
from meta_research.root_workspace import RootWorkspaces, WorkspaceBinding
from meta_research.semantic_mcp import SemanticCallContext, SemanticMcpError

import base64
import hashlib
import hmac
import inspect
import json
import secrets
from copy import copy
import logging
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace, fields
from importlib.resources import files
from pathlib import Path
from typing import Callable, Protocol, cast

from meta_research.system_prompt import read_output_language
from meta_research.runtime_binding_compatibility import idea_bindings_compatible
from meta_research.delivery_scope import (
    PENDING_DELIVERED_SCOPE_FILENAME,
    build_delivered_scope_snapshot,
    render_continuation_scope_prompt,
    render_initial_scope_prompt,
    strip_scope_lines,
)
from meta_research.runtime_conditions import (
    compose_runtime_prompt, render_runtime_conditions, split_runtime_prompt, selected_stage_model,
    resume_runtime_conditions,
)
from meta_research.codex_runtime import (
    CODEX_MODEL_REF,
    CODEX_REASONING_EFFORT_BINDING,
    CODEX_REASONING_SUMMARY_CONFIG,
    codex_root_reasoning_preset_config,
    codex_service_tier_arguments,
)
from meta_research.execution_engine import parse_observed_version
from meta_research.idea_contract import (
    DISPOSITION_ACTIONS,
    IDEA_REVIEW_SCHEMA_REF,
    REVIEW_CATEGORIES,
    IdeaContractError as IdeaSkillContractError,
    accepted_evidence_refs,
    idea_validation_evidence_refs,
    material_outcome_hash,
    validate_advisory_review,
    validate_idea_outcome,
)
from meta_research.owners.agent_runtime import IdeaRuntimeBinding
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.research_guidance import (
    BINDING_SKILLS_ROOT, SHARED_REFERENCE_PATHS, shared_reference_resources,
    cycle_role_instructions, cycle_role_skill_text, prepare_cycle_role_resources,
    role_skill_source,
)
from meta_research.provider_supervisor import (
    CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
    PROVIDER_SUPERVISOR_MAX_CONTENT_BYTES,
    ProviderSupervisorError,
    ensure_transport_key,
    read_transport_envelope,
    read_transport_key_for_operation,
    read_verified_exit_receipt,
    request_supervisor_stop,
    supervisor_request_never_started,
    transport_key_hash,
    write_exit_receipt,
    write_supervisor_request,
    write_supervisor_stop_request,
)
from meta_research.root_capabilities import (
    CODEX_FEATURE_INVENTORY_TIMEOUT_SECONDS,
    RootAgentKind,
    RootCapabilityEntryPath,
    codex_feature_diagnostics,
    merge_root_capability_bindings,
    project_codex_post_turn_diagnostics,
    root_capability_profile,
)
from meta_research.root_operation_diagnostics import (
    RootOperationDiagnosticRecorder,
    root_operation_diagnostic_ref,
)
from meta_research.root_resident_mcp import (
    RootResidentMcpAuthority,
    RootResidentMcpChannels,
    RootResidentMcpError,
    RootResidentMcpRuntimeFacts,
)
from meta_research.quest_drafting import (
    PROVIDER_RESULT_MAX_BYTES,
    PROVIDER_STREAM_MAX_BYTES,
    _CancellableProcessRunner,
    _ProcessStopped,
    _text_exceeds_limit,
)


LOGGER = logging.getLogger(__name__)


_DISABLED_CODEX_FEATURES = (
    "apps",
    "browser_use",
    "computer_use",
    "image_generation",
    "memories",
)
_SEMANTIC_MCP_TOKEN_ENV = "META_RESEARCH_MCP_TOKEN"
_CODEX_ROOT_OUTPUT_KEY = "provider_output"
_CODEX_JSON_OBJECT_STRING_MARKER = (
    "x-meta-research-canonical-json-object-string"
)
_CODEX_TRANSPORT_DECODE_FAILURE_KEY = "provider_transport_decode_failure"
_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY = "provider_transport_decode_diagnostic"
_CODEX_TRANSPORT_DECODE_PATH_KEY = "provider_transport_decode_path"
_DEFAULT_JSON_OBJECT_LIMITS: dict[str, int] = {
    "max_collection_items": 10_000,
    "max_depth": 64,
    "max_integer_abs": 10**18,
    "max_nodes": 100_000,
    "max_serialized_bytes": 16 * 1024 * 1024,
    "max_string_bytes": 1024 * 1024,
}
_CODEX_FORBIDDEN_OUTPUT_SCHEMA_KEYWORDS = frozenset(
    {
        "allOf",
        "contains",
        "dependentRequired",
        "dependentSchemas",
        "else",
        "if",
        "maxContains",
        "maxProperties",
        "minContains",
        "minProperties",
        "not",
        "oneOf",
        "patternProperties",
        "prefixItems",
        "propertyNames",
        "then",
        "unevaluatedItems",
        "unevaluatedProperties",
        "uniqueItems",
    }
)
_CODEX_MAX_OBJECT_PROPERTIES = 5_000
_CODEX_MAX_OBJECT_NESTING = 10
_CODEX_MAX_ENUM_VALUES = 1_000
_CODEX_LARGE_ENUM_THRESHOLD = 250
_CODEX_MAX_LARGE_ENUM_STRING_LENGTH = 15_000
_CODEX_MAX_IDENTITY_STRING_LENGTH = 120_000
_JSON_OBJECT_LIMIT_FIELDS = frozenset(
    {
        "max_collection_items",
        "max_depth",
        "max_integer_abs",
        "max_nodes",
        "max_serialized_bytes",
        "max_string_bytes",
    }
)
_CHILD_REVIEW_TRACE_FAILURES = frozenset(
    {
        "codex_child_review_causal_order_invalid",
        "codex_child_review_child_ledger_invalid",
        "codex_child_review_child_runtime_invalid",
        "codex_child_review_delivery_invalid",
        "codex_child_review_hash_mismatch",
        "codex_child_review_lineage_invalid",
        "codex_child_review_operation_invalid",
        "codex_child_review_request_invalid",
        "codex_child_review_root_ledger_invalid",
        "codex_child_review_root_runtime_invalid",
        "codex_child_review_spawn_invalid",
        "codex_child_review_ref_mismatch",
        "codex_child_review_stdout_identity_mismatch",
        "codex_child_review_stdout_invalid",
        "codex_child_review_task_mismatch",
        "codex_child_review_terminal_invalid",
        "codex_child_review_turn_invalid",
        "codex_child_review_wait_invalid",
        "codex_child_review_result_missing",
    }
)
_SEALED_TRANSPORT_CONTRACT_FAILURES = frozenset(
    {
        "codex_output_invalid",
        "codex_native_session_missing",
        "codex_native_session_mismatch",
    }
)
_CONTRACT_FAILURE_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,95}")
_CONTRACT_FAILURE_DETAIL_FALLBACK = "provider_result_contract_invalid"


def _sanitize_contract_detail_code(
    detail_code: str | None, *, failure_code: str
) -> tuple[str, str | None]:
    fallback = (
        failure_code
        if _CONTRACT_FAILURE_CODE_RE.fullmatch(failure_code) is not None
        else _CONTRACT_FAILURE_DETAIL_FALLBACK
    )
    if not isinstance(detail_code, str) or not detail_code.strip():
        return fallback, None
    raw = detail_code.strip()
    if _CONTRACT_FAILURE_CODE_RE.fullmatch(raw) is not None:
        return raw, None
    head = raw.partition(":")[0].strip()
    if _CONTRACT_FAILURE_CODE_RE.fullmatch(head) is not None:
        return head, raw
    return fallback, raw


def _bound_feedback_item(text: str, *, limit: int = 4096) -> str:
    stripped = text.strip()
    if len(stripped) <= limit:
        return stripped
    prefix = stripped[: max(0, limit - 3)].rstrip()
    if not prefix:
        return stripped[:limit]
    return f"{prefix}..."


def _sanitize_contract_detail_path(detail_path: str | None) -> str | None:
    if not isinstance(detail_path, str):
        return None
    cleaned = detail_path.replace("\x00", " ").replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return None
    return cleaned[:512]


DEFAULT_PROVIDER_TRANSPORT_LIMITS = ProviderTransportLimits(
    prompt_max_bytes=PROVIDER_STREAM_MAX_BYTES,
    stream_max_bytes=PROVIDER_STREAM_MAX_BYTES,
    result_max_bytes=PROVIDER_RESULT_MAX_BYTES,
)


class RecoverableIdeaSkillCandidateError(IdeaSkillContractError):
    """A completed Idea candidate failed its content/result contract."""


def _validate_codex_output_schema_dialect(
    schema: dict[str, object],
) -> None:
    """Fail closed on schemas outside the provider's strict JSON subset."""

    if schema.get("type") != "object" or "anyOf" in schema:
        raise IdeaSkillUnavailable("codex_output_schema_invalid")

    budget = {
        "enum_values": 0,
        "identity_string_length": 0,
        "object_properties": 0,
    }

    def literal_string_length(value: object) -> int:
        if isinstance(value, str):
            return len(value)
        if isinstance(value, list):
            return sum(literal_string_length(item) for item in value)
        if isinstance(value, dict):
            return sum(
                len(key) + literal_string_length(item)
                for key, item in value.items()
            )
        return 0

    def walk(node: dict[str, object], object_depth: int) -> None:
        if _CODEX_FORBIDDEN_OUTPUT_SCHEMA_KEYWORDS.intersection(node):
            raise IdeaSkillUnavailable("codex_output_schema_invalid")
        if "const" in node:
            if "type" not in node:
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            budget["identity_string_length"] += literal_string_length(
                node["const"]
            )
        enum = node.get("enum")
        if enum is not None:
            if not isinstance(enum, list) or not enum:
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            budget["enum_values"] += len(enum)
            enum_string_length = sum(
                literal_string_length(value) for value in enum
            )
            budget["identity_string_length"] += enum_string_length
            if (
                len(enum) > _CODEX_LARGE_ENUM_THRESHOLD
                and enum_string_length > _CODEX_MAX_LARGE_ENUM_STRING_LENGTH
            ):
                raise IdeaSkillUnavailable("codex_output_schema_invalid")

        next_object_depth = object_depth
        if node.get("type") == "object":
            next_object_depth += 1
            if next_object_depth > _CODEX_MAX_OBJECT_NESTING:
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            properties = node.get("properties")
            required = node.get("required")
            if (
                not isinstance(properties, dict)
                or node.get("additionalProperties") is not False
                or not isinstance(required, list)
                or len(required) != len(properties)
                or len(set(required)) != len(required)
                or set(required) != set(properties)
                or any(not isinstance(key, str) for key in properties)
                or any(not isinstance(child, dict) for child in properties.values())
            ):
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            budget["object_properties"] += len(properties)
            budget["identity_string_length"] += sum(
                len(key) for key in properties
            )
            for child in properties.values():
                walk(cast(dict[str, object], child), next_object_depth)
        elif "properties" in node or "required" in node:
            raise IdeaSkillUnavailable("codex_output_schema_invalid")

        if node.get("type") == "array" and not isinstance(
            node.get("items"), dict
        ):
            raise IdeaSkillUnavailable("codex_output_schema_invalid")
        items = node.get("items")
        if isinstance(items, dict):
            walk(items, next_object_depth)

        for key in ("$defs", "definitions"):
            definitions = node.get(key)
            if definitions is None:
                continue
            if not isinstance(definitions, dict) or any(
                not isinstance(name, str) or not isinstance(child, dict)
                for name, child in definitions.items()
            ):
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            budget["identity_string_length"] += sum(
                len(name) for name in definitions
            )
            for child in definitions.values():
                walk(cast(dict[str, object], child), next_object_depth)

        union = node.get("anyOf")
        if union is not None:
            if not isinstance(union, list) or not union or any(
                not isinstance(child, dict) for child in union
            ):
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            for child in union:
                walk(cast(dict[str, object], child), next_object_depth)

        if (
            budget["object_properties"] > _CODEX_MAX_OBJECT_PROPERTIES
            or budget["enum_values"] > _CODEX_MAX_ENUM_VALUES
            or budget["identity_string_length"]
            > _CODEX_MAX_IDENTITY_STRING_LENGTH
        ):
            raise IdeaSkillUnavailable("codex_output_schema_invalid")

    walk(schema, 0)


def _compile_codex_output_schema(
    schema: dict[str, object],
) -> dict[str, object]:
    """Compile JSON Schema constants to the provider's strict schema subset.

    JSON Schema permits ``const`` to stand alone, but the Codex response-format
    endpoint requires an explicit JSON ``type`` on those schema nodes.  Keep
    the compilation deterministic so the exact provider schema can be frozen
    into RuntimeBinding and durable operation identity hashes.
    """

    def inferred_type(value: object) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, int):
            return "integer"
        if isinstance(value, float):
            return "number"
        if isinstance(value, str):
            return "string"
        if isinstance(value, list):
            return "array"
        if isinstance(value, dict):
            return "object"
        raise IdeaSkillUnavailable("codex_output_schema_invalid")

    def compile_node(node: dict[str, object]) -> dict[str, object]:
        marker = node.get(_CODEX_JSON_OBJECT_STRING_MARKER)
        if marker is not None:
            limits = _codex_json_object_limits(node)
            return {
                "type": "string",
                "minLength": 2,
                "maxLength": limits["max_serialized_bytes"],
                "description": (
                    "A canonical JSON object string (sorted keys, compact "
                    "separators, no duplicate keys). It is decoded and "
                    "validated against the frozen domain contract after the "
                    "provider returns."
                ),
            }
        compiled = dict(node)
        # ``uniqueItems`` is valid JSON Schema but is rejected by the strict
        # Structured Outputs dialect.  Uniqueness remains a domain-validator
        # concern after the provider result is decoded.
        compiled.pop("uniqueItems", None)
        one_of = compiled.pop("oneOf", None)
        if one_of is not None:
            if not isinstance(one_of, list) or "anyOf" in compiled:
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            compiled["anyOf"] = one_of
        if "const" in compiled and "type" not in compiled:
            compiled["type"] = inferred_type(compiled["const"])
        if compiled.get("type") == "array" and "items" not in compiled:
            const_items = compiled.get("const")
            if not isinstance(const_items, list) or any(
                not isinstance(item, str) for item in const_items
            ):
                raise IdeaSkillUnavailable("codex_output_schema_invalid")
            # All current frozen array constants are reference lists.  An
            # explicit item schema is still required by the strict dialect,
            # including when the exact constant is the empty list.
            compiled["items"] = {"type": "string"}
        for key in ("properties", "patternProperties", "$defs", "definitions"):
            children = compiled.get(key)
            if isinstance(children, dict):
                compiled[key] = {
                    name: compile_node(child)
                    if isinstance(child, dict)
                    else child
                    for name, child in children.items()
                }
        for key in (
            "additionalProperties",
            "contains",
            "else",
            "if",
            "items",
            "not",
            "propertyNames",
            "then",
        ):
            child = compiled.get(key)
            if isinstance(child, dict):
                compiled[key] = compile_node(child)
        for key in ("allOf", "anyOf", "prefixItems"):
            children = compiled.get(key)
            if isinstance(children, list):
                compiled[key] = [
                    compile_node(child) if isinstance(child, dict) else child
                    for child in children
                ]
        return compiled

    root_union = schema.get("oneOf")
    if isinstance(root_union, list):
        compiled_schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                _CODEX_ROOT_OUTPUT_KEY: {
                    "description": (
                        "Provider transport envelope containing exactly one "
                        "domain output variant."
                    ),
                    "anyOf": [
                        compile_node(branch)
                        if isinstance(branch, dict)
                        else branch
                        for branch in root_union
                    ],
                }
            },
            "required": [_CODEX_ROOT_OUTPUT_KEY],
        }
    else:
        compiled_schema = compile_node(schema)
    _validate_codex_output_schema_dialect(compiled_schema)
    return compiled_schema


def _codex_json_object_limits(
    schema: dict[str, object],
) -> dict[str, int]:
    marker = schema.get(_CODEX_JSON_OBJECT_STRING_MARKER)
    if (
        set(schema) != {_CODEX_JSON_OBJECT_STRING_MARKER}
        or not isinstance(marker, dict)
        or set(marker) != _JSON_OBJECT_LIMIT_FIELDS
    ):
        raise IdeaSkillUnavailable("codex_output_schema_invalid")
    limits: dict[str, int] = {}
    for name in _JSON_OBJECT_LIMIT_FIELDS:
        value = marker.get(name)
        if type(value) is not int or cast(int, value) < 1:
            raise IdeaSkillUnavailable("codex_output_schema_invalid")
        limits[name] = cast(int, value)
    return limits


def _schema_contains_json_object_transport(node: object) -> bool:
    if isinstance(node, dict):
        if _CODEX_JSON_OBJECT_STRING_MARKER in node:
            return True
        return any(
            _schema_contains_json_object_transport(value)
            for value in node.values()
        )
    if isinstance(node, list):
        return any(_schema_contains_json_object_transport(value) for value in node)
    return False


def _decode_canonical_json_object(
    value: object,
    schema: dict[str, object] | None = None,
    *,
    path: str = "$",
) -> dict[str, object]:
    limits = (
        _DEFAULT_JSON_OBJECT_LIMITS
        if schema is None
        else _codex_json_object_limits(schema)
    )

    def _fail(reason: str, fail_path: str = path) -> IdeaSkillUnavailable:
        diag = f"{fail_path}: {reason}"
        return IdeaSkillUnavailable(
            "codex_json_object_transport_invalid",
            detail_path=fail_path,
            diagnostic=diag,
            rejected_feedback=(_bound_feedback_item(diag),),
        )

    def reject_duplicate_keys(
        pairs: list[tuple[str, object]],
    ) -> dict[str, object]:
        decoded: dict[str, object] = {}
        for key, nested in pairs:
            if key in decoded:
                raise ValueError(f"duplicate key {key!r}")
            decoded[key] = nested
        return decoded

    if isinstance(value, str):

        def parse_finite_float(encoded: str) -> float:
            decoded_float = float(encoded)
            if not math.isfinite(decoded_float):
                raise ValueError(f"non-finite JSON number {encoded!r}")
            return decoded_float

        try:
            raw_bytes = value.encode("utf-8")
            if len(raw_bytes) > limits["max_serialized_bytes"]:
                raise _fail(
                    f"JSON object string exceeds max_serialized_bytes "
                    f"({len(raw_bytes)} > {limits['max_serialized_bytes']})"
                )
            decoded = json.loads(
                value,
                object_pairs_hook=reject_duplicate_keys,
                parse_constant=lambda constant: (_ for _ in ()).throw(
                    ValueError(f"non-finite JSON constant {constant!r}")
                ),
                parse_float=parse_finite_float,
            )
            if not isinstance(decoded, dict):
                raise _fail(
                    f"expected JSON object root, got {type(decoded).__name__}"
                )
        except IdeaSkillUnavailable:
            raise
        except json.JSONDecodeError as error:
            raise _fail(
                f"malformed JSON ({error.msg} at line {error.lineno}, column {error.colno})"
            ) from error
        except RecursionError as error:
            raise _fail(
                f"JSON nesting exceeded recursion limit (max_depth={limits['max_depth']})"
            ) from error
        except UnicodeError as error:
            raise _fail(f"invalid UTF-8 in JSON object string ({error})") from error
        except ValueError as error:
            raise _fail(str(error)) from error
    else:
        raise _fail(
            f"expected canonical JSON object string, got {type(value).__name__}"
        )

    state = {"nodes": 0}

    def visit(item: object, depth: int, item_path: str) -> None:
        if depth > limits["max_depth"]:
            raise _fail(
                f"nesting depth {depth} exceeds max_depth ({limits['max_depth']})",
                item_path,
            )
        state["nodes"] += 1
        if state["nodes"] > limits["max_nodes"]:
            raise _fail(
                f"JSON node count exceeds max_nodes ({limits['max_nodes']})",
                item_path,
            )
        if isinstance(item, dict):
            if depth == 0 and not item:
                raise _fail("canonical JSON object must not be empty", item_path)
            if len(item) > limits["max_collection_items"]:
                raise _fail(
                    f"object has {len(item)} entries, exceeding max_collection_items "
                    f"({limits['max_collection_items']})",
                    item_path,
                )
            for key, nested in item.items():
                child_path = f"{item_path}.{key}"
                if not isinstance(key, str):
                    raise _fail(
                        f"object key must be a string, got {type(key).__name__}",
                        child_path,
                    )
                key_bytes = len(key.encode("utf-8"))
                if key_bytes > limits["max_string_bytes"]:
                    raise _fail(
                        f"object key byte length {key_bytes} exceeds max_string_bytes "
                        f"({limits['max_string_bytes']})",
                        child_path,
                    )
                visit(nested, depth + 1, child_path)
            return
        if isinstance(item, list):
            if len(item) > limits["max_collection_items"]:
                raise _fail(
                    f"array has {len(item)} items, exceeding max_collection_items "
                    f"({limits['max_collection_items']})",
                    item_path,
                )
            for index, nested in enumerate(item):
                visit(nested, depth + 1, f"{item_path}[{index}]")
            return
        if isinstance(item, str):
            item_bytes = len(item.encode("utf-8"))
            if item_bytes > limits["max_string_bytes"]:
                raise _fail(
                    f"string byte length {item_bytes} exceeds max_string_bytes "
                    f"({limits['max_string_bytes']})",
                    item_path,
                )
            return
        if type(item) is int:
            if abs(item) > limits["max_integer_abs"]:
                raise _fail(
                    f"integer magnitude exceeds max_integer_abs ({limits['max_integer_abs']})",
                    item_path,
                )
            return
        if isinstance(item, float):
            if not math.isfinite(item):
                raise _fail("non-finite floating-point value", item_path)
            return
        if item is None or isinstance(item, bool):
            return
        raise _fail(
            f"unsupported JSON value type {type(item).__name__}",
            item_path,
        )

    try:
        visit(decoded, 0, path)
        encoded_bytes = len(canonical_json(decoded).encode("utf-8"))
        if encoded_bytes > limits["max_serialized_bytes"]:
            raise _fail(
                f"canonical JSON byte length {encoded_bytes} exceeds "
                f"max_serialized_bytes ({limits['max_serialized_bytes']})",
                path,
            )
    except IdeaSkillUnavailable:
        raise
    except (RecursionError, UnicodeError) as error:
        raise _fail(f"failed to validate JSON object ({error})", path) from error
    return decoded


def _schema_may_match(value: object, schema: dict[str, object]) -> bool:
    if _CODEX_JSON_OBJECT_STRING_MARKER in schema:
        return isinstance(value, str)
    if "const" in schema and value != schema["const"]:
        return False
    schema_type = schema.get("type")
    if schema_type == "object" and not isinstance(value, dict):
        return False
    if schema_type == "array" and not isinstance(value, list):
        return False
    if schema_type == "string" and not isinstance(value, str):
        return False
    if schema_type == "integer" and type(value) is not int:
        return False
    if schema_type == "number" and (
        isinstance(value, bool) or not isinstance(value, (int, float))
    ):
        return False
    if schema_type == "boolean" and not isinstance(value, bool):
        return False
    if schema_type == "null" and value is not None:
        return False
    if isinstance(value, dict):
        required = schema.get("required")
        # Notes were added to the provider contract after immutable legacy
        # results existed. Decode their absent field without inserting text;
        # new strict provider schemas still request a notes string.
        if isinstance(required, list) and not (set(required) - {"notes"}) <= set(value):
            return False
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, child in properties.items():
                if (
                    key in value
                    and isinstance(child, dict)
                    and not _schema_may_match(value[key], child)
                ):
                    return False
    for union_key in ("anyOf", "oneOf"):
        union = schema.get(union_key)
        if isinstance(union, list):
            return any(
                isinstance(child, dict) and _schema_may_match(value, child)
                for child in union
            )
    return True


def _detail_path_depth(detail_path: str | None) -> int:
    if not detail_path:
        return 0
    return len(re.findall(r"\.[^.\[]+|\[\d+\]", detail_path))


def _schema_branch_match_quality(
    value: object, schema: dict[str, object]
) -> tuple[bool, bool]:
    """Return ``(type_matched, required_matched)`` for shallow union-branch ranking."""
    if _CODEX_JSON_OBJECT_STRING_MARKER in schema:
        return (isinstance(value, str), False)
    if "const" in schema:
        matched = value == schema["const"]
        return (matched, matched)
    schema_type = schema.get("type")
    if schema_type == "object":
        if not isinstance(value, dict):
            return (False, False)
        required = schema.get("required")
        req_ok = (
            not isinstance(required, list)
            or (set(required) - {"notes"}) <= set(value)
        )
        return (True, req_ok)
    if schema_type == "array":
        return (isinstance(value, list), False)
    if schema_type == "string":
        return (isinstance(value, str), False)
    if schema_type == "integer":
        return (type(value) is int, False)
    if schema_type == "number":
        return (
            not isinstance(value, bool) and isinstance(value, (int, float)),
            False,
        )
    if schema_type == "boolean":
        return (isinstance(value, bool), False)
    if schema_type == "null":
        return (value is None, False)
    for union_key in ("oneOf", "anyOf"):
        union = schema.get(union_key)
        if isinstance(union, list):
            best = (False, False)
            for child in union:
                if isinstance(child, dict):
                    quality = _schema_branch_match_quality(value, child)
                    if quality > best:
                        best = quality
            return best
    return (True, False)


def _decode_codex_schema_value(
    value: object, schema: dict[str, object], *, path: str = "$"
) -> object:
    if _CODEX_JSON_OBJECT_STRING_MARKER in schema:
        return _decode_canonical_json_object(value, schema, path=path)
    for union_key in ("oneOf", "anyOf"):
        union = schema.get(union_key)
        if isinstance(union, list):
            dict_branches = [child for child in union if isinstance(child, dict)]
            matching = [
                child
                for child in dict_branches
                if _schema_may_match(value, child)
            ]
            branch_failures: list[
                tuple[bool, int, int, bool, bool, IdeaSkillUnavailable]
            ] = []
            if matching:
                for child in matching:
                    try:
                        return _decode_codex_schema_value(value, child, path=path)
                    except IdeaSkillUnavailable as error:
                        type_ok, req_ok = _schema_branch_match_quality(value, child)
                        err_path = error.detail_path or ""
                        deeper = err_path.startswith((f"{path}.", f"{path}["))
                        branch_failures.append(
                            (
                                deeper,
                                _detail_path_depth(err_path),
                                len(err_path),
                                req_ok,
                                type_ok,
                                error,
                            )
                        )
                best = max(branch_failures, key=lambda item: item[:5])
                raise best[5]

            # No branch passed _schema_may_match; probe type-compatible branches
            # solely to preserve the deepest nested child transport failure
            # (never returning a non-matching branch as valid).
            for child in dict_branches:
                type_ok, req_ok = _schema_branch_match_quality(value, child)
                if not type_ok:
                    continue
                try:
                    _decode_codex_schema_value(value, child, path=path)
                except IdeaSkillUnavailable as error:
                    err_path = error.detail_path or ""
                    deeper = err_path.startswith((f"{path}.", f"{path}["))
                    if deeper:
                        branch_failures.append(
                            (
                                deeper,
                                _detail_path_depth(err_path),
                                len(err_path),
                                req_ok,
                                type_ok,
                                error,
                            )
                        )
            if branch_failures:
                best = max(branch_failures, key=lambda item: item[:5])
                raise best[5]
            diag = (
                f"{path}: value did not match any expected schema variant "
                f"(got {type(value).__name__})"
            )
            raise IdeaSkillUnavailable(
                "codex_json_object_transport_invalid",
                detail_path=path,
                diagnostic=diag,
                rejected_feedback=(_bound_feedback_item(diag),),
            )
    if isinstance(value, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            return {
                key: (
                    _decode_codex_schema_value(
                        nested, properties[key], path=f"{path}.{key}"
                    )
                    if key in properties and isinstance(properties[key], dict)
                    else nested
                )
                for key, nested in value.items()
            }
    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            return [
                _decode_codex_schema_value(
                    nested, items, path=f"{path}[{index}]"
                )
                for index, nested in enumerate(value)
            ]
    return value


def _decode_codex_provider_output(
    output: dict[str, object],
    raw_schema: dict[str, object],
) -> dict[str, object]:
    decoded = _decode_codex_schema_value(output, raw_schema, path="$")
    if not isinstance(decoded, dict):
        diag = f"$: decoded provider output must be a JSON object, got {type(decoded).__name__}"
        raise IdeaSkillUnavailable(
            "codex_json_object_transport_invalid",
            detail_path="$",
            diagnostic=diag,
            rejected_feedback=(_bound_feedback_item(diag),),
        )
    return decoded


def _unwrap_codex_root_output(
    output: dict[str, object],
    raw_schema: dict[str, object],
) -> dict[str, object]:
    """Remove only the fixed transport wrapper added for a root union."""

    if not isinstance(raw_schema.get("oneOf"), list):
        return output
    wrapped = output.get(_CODEX_ROOT_OUTPUT_KEY)
    if set(output) == {_CODEX_ROOT_OUTPUT_KEY} and isinstance(wrapped, dict):
        return cast(dict[str, object], wrapped)
    actual_desc = (
        f"keys={sorted(output)}"
        if isinstance(output, dict)
        else f"type={type(output).__name__}"
    )
    diag = (
        f"$: root transport envelope must be {{{_CODEX_ROOT_OUTPUT_KEY!r}: <object>}}, "
        f"got {actual_desc}"
    )
    raise IdeaSkillUnavailable(
        "codex_json_object_transport_invalid",
        detail_path="$",
        diagnostic=diag,
        rejected_feedback=(_bound_feedback_item(diag),),
    )


@dataclass(frozen=True)
class IdeaSkillRequest:
    stage_request_ref: str
    question_ref: str
    context_pack_ref: str
    context_pack_hash: str
    context_pack: dict[str, object]
    accepted_question_content: dict[str, object]
    root_session_ref: str
    submission_revision: int
    runtime_binding: IdeaRuntimeBinding
    native_replacement_context: dict[str, object] | None = None
    native_session_ref: str | None = None
    predecessor_submission_ref: str | None = None
    owner_rejection_receipt_ref: str | None = None
    owner_rejection_kind: str | None = None
    owner_feedback: tuple[str, ...] = ()
    job_ref: str | None = None
    run_ref: str | None = None
    attempt_ref: str | None = None
    fence_ref: str | None = None
    replayable_primary_attempts: tuple[tuple[str, str, int], ...] = ()
    creation_understanding: dict[str, object] | None = None
    rg_overview: dict[str, object] | None = None
    provider_feedback: dict[str, object] | None = None


def stage_operation_input(request, stage: str, *, extra=None) -> dict[str, object]:
    """Bind recovery to the exact existing request, independently of its view."""
    direct = {"stage_request_ref", "run_ref", "attempt_ref", "fence_ref", "root_session_ref",
              "native_session_ref", "submission_revision", "context_pack_ref", "context_pack_hash",
              "question_ref", "cycle_ref", "quest_ref", "goal_revision_ref", "foreground_epoch",
              "idea_set_ref", "predecessor_submission_ref", "predecessor_candidate_ref",
              "owner_rejection_receipt_ref", "owner_rejection_kind", "owner_feedback", "continuation_feedback"}
    hashes = {"accepted_question_content", "accepted_idea_set", "frozen_evidence_closure",
              "plan_document", "inbox_checkpoint", "native_replacement_context",
              "predecessor_rejections", "provider_feedback"}
    value = {field.name: getattr(request, field.name) for field in fields(request) if field.name in direct}
    value.update({field.name + "_hash": canonical_hash(getattr(request, field.name))
                  for field in fields(request) if field.name in hashes})
    value["runtime_binding_hash"] = canonical_hash(request.runtime_binding.as_dict())
    return {"kind": stage + "_stage", "request": value, **({} if extra is None else {"extra": extra})}


def stage_replacement_prompt(request) -> str:
    context = request.native_replacement_context
    if context is None:
        return ""
    return ("Controlled replacement of an unavailable native session. The former execution is isolated. "
            "Continue this exact frozen work from the supplied accepted results and unresolved items; "
            "unavailable history remains unknown. No transcript has been reconstructed. "
            "Reconcile the original operation and effect records before repeating training, downloads, "
            "or HumanRequest; unknown is not failure or absence.\n"
            "native_replacement_context=" + canonical_json(context) + "\n")


def enrich_replacement_context_with_rg_rejection(
    replacement_context: dict[str, object] | None,
    *,
    decision: object | None = None,
    submission_ref: str | None = None,
    query_decision: object | None = None,
) -> dict[str, object] | None:
    if replacement_context is None:
        return None
    resolved = decision
    resolved_ref = submission_ref
    if resolved is None and callable(query_decision):
        saved_work = replacement_context.get("saved_work")
        if isinstance(saved_work, list):
            for entry in reversed(saved_work):
                if not isinstance(entry, dict):
                    continue
                execution = entry.get("execution")
                candidate_ref = (
                    execution.get("submission_ref") or execution.get("target_plan_ref")
                    if isinstance(execution, dict)
                    else None
                ) or entry.get("decision_receipt_subject_ref")
                if isinstance(candidate_ref, str) and candidate_ref:
                    queried = query_decision(candidate_ref)
                    if (
                        queried is not None
                        and getattr(queried, "decision", "rejected") == "rejected"
                        and getattr(queried, "feedback", None)
                    ):
                        resolved = queried
                        resolved_ref = candidate_ref
                        break
    if resolved is None or not getattr(resolved, "feedback", None):
        return replacement_context
    receipt = getattr(resolved, "receipt", None)
    return {
        **replacement_context,
        "latest_domain_rejection": {
            "submission_ref": resolved_ref or getattr(resolved, "submission_ref", None),
            "receipt_ref": None if receipt is None else getattr(receipt, "receipt_ref", None),
            "feedback": list(resolved.feedback),
        },
    }


@dataclass(frozen=True)
class IdeaSkillResult:
    reviewed_draft: dict[str, object]
    final_outcome: dict[str, object]
    primary_session_ref: str
    review_mode: str
    reviewer_agent_ref: str | None
    adapter_kind: str


@dataclass(frozen=True)
class IdeaSkillDraft:
    draft: dict[str, object]
    primary_session_ref: str
    adapter_kind: str


class IdeaSkillProvider(Protocol):
    def runtime_binding(self) -> IdeaRuntimeBinding: ...

    def generate_draft(self, request: IdeaSkillRequest) -> IdeaSkillDraft: ...

    def finalize_draft(
        self, request: IdeaSkillRequest, draft: IdeaSkillDraft
    ) -> IdeaSkillResult: ...

    def execute(self, request: IdeaSkillRequest) -> IdeaSkillResult: ...

    def reconcile_cancelled_job(self, job_ref: str) -> bool: ...


def validate_idea_skill_draft(
    request: IdeaSkillRequest, result: IdeaSkillDraft
) -> str:
    """Validate a primary result before AR durably binds its native Session."""

    if request.submission_revision < 1:
        raise IdeaSkillContractError("submission_revision_invalid")
    if canonical_hash(request.context_pack) != request.context_pack_hash:
        raise IdeaSkillContractError("context_pack_hash_mismatch")
    for label, value in (
        ("stage_request_ref", request.stage_request_ref),
        ("question_ref", request.question_ref),
        ("context_pack_ref", request.context_pack_ref),
        ("root_session_ref", request.root_session_ref),
        ("primary_session_ref", result.primary_session_ref),
        ("adapter_kind", result.adapter_kind),
    ):
        _require_text(value, label)
    if result.primary_session_ref == request.root_session_ref:
        raise IdeaSkillContractError("native_session_not_provider_owned")
    if request.native_session_ref is not None and (
        result.primary_session_ref != request.native_session_ref
    ):
        raise IdeaSkillContractError("root_native_session_changed")
    try:
        return validate_idea_outcome(
            result.draft,
            question_ref=request.question_ref,
            context_pack_ref=request.context_pack_ref,
            accepted_evidence_refs=idea_validation_evidence_refs(request.context_pack),
        )
    except IdeaSkillContractError as error:
        raise RecoverableIdeaSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
        ) from error


def validate_idea_skill_result(
    request: IdeaSkillRequest,
    result: IdeaSkillResult,
    *,
    predecessor_material_outcome_hash: str | None = None,
) -> tuple[str, str, str]:
    """Validate the complete Skill result and return draft/outcome/review hashes."""

    if request.submission_revision < 1:
        raise IdeaSkillContractError("submission_revision_invalid")
    if canonical_hash(request.context_pack) != request.context_pack_hash:
        raise IdeaSkillContractError("context_pack_hash_mismatch")
    for label, value in (
        ("stage_request_ref", request.stage_request_ref),
        ("question_ref", request.question_ref),
        ("context_pack_ref", request.context_pack_ref),
        ("root_session_ref", request.root_session_ref),
        ("primary_session_ref", result.primary_session_ref),
        ("adapter_kind", result.adapter_kind),
    ):
        _require_text(value, label)
    if request.native_session_ref is not None and (
        result.primary_session_ref != request.native_session_ref
    ):
        raise IdeaSkillContractError("root_native_session_changed")
    if (
        result.review_mode != "advisory_unobserved"
        or result.reviewer_agent_ref is not None
    ):
        raise RecoverableIdeaSkillCandidateError("idea_review_mode_invalid")

    evidence_refs = idea_validation_evidence_refs(request.context_pack)
    try:
        draft_hash = validate_idea_outcome(
            result.reviewed_draft,
            question_ref=request.question_ref,
            context_pack_ref=request.context_pack_ref,
            accepted_evidence_refs=evidence_refs,
        )
        outcome_hash = validate_idea_outcome(
            result.final_outcome,
            question_ref=request.question_ref,
            context_pack_ref=request.context_pack_ref,
            accepted_evidence_refs=evidence_refs,
        )
    except IdeaSkillContractError as error:
        raise RecoverableIdeaSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
        ) from error

    feedback_revision = request.owner_rejection_kind is not None
    if request.owner_rejection_kind not in {None, "domain", "completion"}:
        raise IdeaSkillContractError("owner_feedback_lineage_incomplete")
    if feedback_revision != (request.predecessor_submission_ref is not None) or (
        feedback_revision != (request.owner_rejection_receipt_ref is not None)
    ):
        raise IdeaSkillContractError("owner_feedback_lineage_incomplete")
    if feedback_revision:
        if not request.owner_feedback:
            raise IdeaSkillContractError("owner_feedback_missing")
        if request.owner_rejection_kind == "domain" and (
            predecessor_material_outcome_hash is None
            or predecessor_material_outcome_hash
            == material_outcome_hash(result.final_outcome)
        ):
            raise RecoverableIdeaSkillCandidateError(
                "owner_feedback_revision_not_material"
            )
    elif request.owner_feedback:
        raise IdeaSkillContractError("owner_feedback_without_rejection")

    review_payload = {
        "schema_ref": IDEA_REVIEW_SCHEMA_REF,
        "reviewed_draft_hash": draft_hash,
        "final_outcome_hash": outcome_hash,
    }
    try:
        review_hash = validate_advisory_review(
            review_payload, outcome_hash=outcome_hash
        )
    except IdeaSkillContractError as error:
        raise RecoverableIdeaSkillCandidateError(
            str(error),
            detail_path=error.detail_path,
            diagnostic=error.diagnostic,
        ) from error
    return draft_hash, outcome_hash, review_hash


def review_record(
    result: IdeaSkillResult,
    *,
    draft_hash: str,
    outcome_hash: str,
) -> dict[str, object]:
    return {
        "schema_ref": IDEA_REVIEW_SCHEMA_REF,
        "reviewed_draft_hash": draft_hash,
        "final_outcome_hash": outcome_hash,
    }


def _require_text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise IdeaSkillContractError(f"{label}_invalid")


def stage_provider_correction_prompt(feedback: dict[str, object] | None) -> str:
    """Render Channel-B provider_result_correction feedback for stage retries."""
    if not feedback:
        return ""
    lines = [
        "上一份输出因合同/传输校验未通过而未被接纳。请结合当前冻结上下文与下列反馈修正后重新提交：",
    ]
    detail_code = feedback.get("detail_code")
    if isinstance(detail_code, str) and detail_code.strip():
        lines.append(f"- detail_code: {detail_code.strip()}")
    detail_path = feedback.get("detail_path")
    if isinstance(detail_path, str) and detail_path.strip():
        lines.append(f"- detail_path: {detail_path.strip()}")
    diagnostic = feedback.get("diagnostic")
    if isinstance(diagnostic, str) and diagnostic.strip():
        lines.append(f"- diagnostic: {diagnostic.strip()}")
    repair_hint = feedback.get("repair_hint")
    if isinstance(repair_hint, str) and repair_hint.strip():
        lines.append(f"- repair_hint: {repair_hint.strip()}")
    lines.append(f"provider_correction_feedback={canonical_json(feedback)}")
    return "\n" + "\n".join(lines) + "\n"


def _idea_owner_rejection_prompt(request: IdeaSkillRequest) -> str:
    if not request.owner_feedback:
        return ""
    revision_requirement = (
        "请逐条审视并响应以下 Owner feedback，"
        if request.owner_rejection_kind == "domain"
        else "必须修正被指出的 structured completion 问题，"
    )
    return (
        "\n这是 Owner rejection 后在同一根 Session 中的修订。"
        f"{revision_requirement}并逐条处理正式 feedback。\n"
        f"owner_rejection_kind={request.owner_rejection_kind}\n"
        f"predecessor_submission_ref={request.predecessor_submission_ref}\n"
        f"owner_rejection_receipt_ref={request.owner_rejection_receipt_ref}\n"
        f"owner_feedback={canonical_json(list(request.owner_feedback))}\n"
    )


def stage_provider(provider, *, quest_ref=None, model_ref=None):
    """Use the same configured transport, channels and permissions for this Run."""
    if not isinstance(provider, CodexIdeaSkillAdapter):
        return provider
    if model_ref is None:
        model_ref = selected_stage_model(provider._workspace, provider._root_agent_kind,
                                         quest_ref=quest_ref, default=provider._model_ref)
    if model_ref == provider._model_ref:
        return provider
    scoped = copy(provider)
    scoped._model_ref = model_ref
    return scoped


class CodexIdeaSkillAdapter:
    """Production Adapter: one root Codex Session with advisory finalization.

    It receives immutable data and returns a schema-constrained candidate/review.
    It has no Owner Interface and cannot create receipts or advance a Stage.
    """

    _sandbox_mode = "danger-full-access"
    _root_agent_kind: RootAgentKind = "idea"
    _web_search_mode = "live"
    _reconciliation_operation_names = ("primary",)
    _provider_transport_limits = DEFAULT_PROVIDER_TRANSPORT_LIMITS

    def _sandbox_arguments(
        self,
        sandbox_read_root: Path | None,
        *,
        working_directory: Path | None = None,
        sandbox_mode_override: str | None = None,
    ) -> tuple[str, ...]:
        if sandbox_read_root is not None:
            raise IdeaSkillUnavailable("codex_sandbox_read_root_unsupported")
        return ("--sandbox", sandbox_mode_override or self._sandbox_mode)

    def _is_reconciliation_operation_name(self, operation_name: str) -> bool:
        return operation_name in self._reconciliation_operation_names

    def _transport_contract_failure_code(self, operation_name: str) -> str:
        if operation_name == "primary":
            return "idea_primary_result_contract_invalid"
        raise IdeaSkillUnavailable("codex_operation_spool_invalid")

    def __init__(
        self,
        workspace: Path,
        *,
        executable: str = "codex",
        model_ref: str = CODEX_MODEL_REF,
        timeout_seconds: float | None = None,
        process_runner: Callable[
            [list[str], str, float | None], subprocess.CompletedProcess[str]
        ]
        | None = None,
    ) -> None:
        self._workspace = workspace
        self._workspace.mkdir(parents=True, exist_ok=True)
        self._human_guidance_authority = None
        self._external_mcp: ExternalMcpRuntime | None = None
        self._workspaces: RootWorkspaces | None = None
        self._agent_workspace = self._workspace / "research-workspace"
        self._agent_workspace.mkdir(parents=True, exist_ok=True)
        self._executable = executable
        self._model_ref = model_ref
        self._timeout_seconds = timeout_seconds
        self._runner = process_runner or _CancellableProcessRunner()
        self._root_operation_diagnostic_recorder: (
            RootOperationDiagnosticRecorder | None
        ) = None
        self._root_resident_mcp = RootResidentMcpChannels(
            self._root_agent_kind
        )

    @property
    def research_workspace_root(self) -> Path:
        return self._agent_workspace

    def bind_workspaces(self, workspaces: RootWorkspaces) -> None:
        if self._workspaces is not None and self._workspaces is not workspaces:
            raise IdeaSkillUnavailable("workspace_service_conflict")
        self._workspaces = workspaces
        self._root_resident_mcp.bind_workspaces(workspaces)

    def bind_external_mcp(self, runtime: ExternalMcpRuntime) -> None:
        self._external_mcp = runtime

    def _verify_external_snapshot(self, invocation: dict[str, object]) -> None:
        if "external_mcp" in invocation:
            if self._external_mcp is None:
                raise IdeaSkillUnavailable("external_mcp_runtime_missing")
            try:
                self._external_mcp.restore_snapshot(invocation["external_mcp"], root_kind=self._root_agent_kind)
            except ExternalMcpError as error:
                raise IdeaSkillUnavailable(error.code) from error

    def _workspace_binding(self, *, run_ref, attempt_ref, root_session_ref,
                           fence_ref, runtime_binding_hash) -> WorkspaceBinding | None:
        if self._workspaces is None:
            return None
        try:
            return self._workspaces.bind_runtime(SemanticCallContext(run_ref, attempt_ref,
                root_session_ref, fence_ref, runtime_binding_hash, self._root_agent_kind,
                "primary", ""))
        except SemanticMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error

    def _creation_workspace(self, request) -> WorkspaceBinding | None:
        if self._workspaces is None:
            return None
        root_ref = request.root_session_ref
        if not root_ref:
            raise IdeaSkillUnavailable("workspace_manual_creation_scope_invalid"
                if request.creation_context_kind == "manual_question_creation"
                else "workspace_initialization_scope_invalid")
        try:
            if request.creation_context_kind == "companion_conversation":
                if request.creation_context_ref != request.initialization_id:
                    raise IdeaSkillUnavailable("workspace_companion_scope_invalid")
                return self._workspaces.bind_companion_session(request.creation_context_ref, root_ref)
            if request.creation_context_kind == "manual_question_creation":
                binding = self._workspaces.bind_manual_creation(request.creation_context_ref,
                    root_ref, request.context_generation)
                if binding.location.initialization_id != request.initialization_id:
                    raise IdeaSkillUnavailable("workspace_manual_creation_scope_invalid")
                return binding
            if request.creation_context_kind != "quest_initialization":
                raise IdeaSkillUnavailable("workspace_creation_scope_invalid")
            return self._workspaces.bind_initialization(request.initialization_id, root_ref)
        except SemanticMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error

    def bind_human_guidance_authority(self, authority) -> None:
        if self._human_guidance_authority is not None and self._human_guidance_authority is not authority:
            raise IdeaSkillUnavailable("human_guidance_authority_conflict")
        self._human_guidance_authority = authority

    def _prepare_stage_guidance(self, *, run_ref, attempt_ref, root_session_ref,
            fence_ref, runtime_binding_hash, job_ref, operation_name, prompt, resident=True,
            include_body=False, include_direction=False, native_session_ref=None):
        authority = self._human_guidance_authority
        if authority is None or self._root_agent_kind not in GUIDANCE_ROOT_KINDS:
            return prompt, None
        if None in (run_ref, attempt_ref, fence_ref, runtime_binding_hash, job_ref):
            raise IdeaSkillUnavailable("guidance_operation_invalid")
        operation = StageGuidanceOperation(GuidanceRuntimeScope(
            self._root_agent_kind, run_ref, attempt_ref, root_session_ref,
            fence_ref, runtime_binding_hash), job_ref, operation_name)
        try:
            cut = authority.freeze_operation_guidance(operation)
        except Exception as error:
            raise IdeaSkillUnavailable(str(getattr(error, "code", "guidance_preparation_failed"))) from error
        bind_live_guidance(authority, operation.scope, cut.binding)
        directory = self._workspace / "provider-operations" / canonical_hash({"job_ref": job_ref}) / operation_name
        if (directory / "invocation.json").exists():
            return prompt, cut.binding
        prior, ordered = self._prior_native_inputs(native_session_ref, run_ref=run_ref,
            root_session_ref=root_session_ref, exclude_directory=directory)
        if ordered:
            prior = tuple(reversed(prior))
        if native_session_ref is not None:
            try:
                prior += native_human_input_history(self._workspace, native_session_ref, exclude_directory=directory)
            except OwnerConflict as error:
                if error.code == "human_input_delivery_pending":
                    raise IdeaSkillUnavailable("codex_operation_reconciliation_pending") from error
                raise
        prompt += human_response_prompt(authority, operation.scope, prior)
        effective_include_direction = include_direction
        if (
            effective_include_direction
            and native_session_ref is None
            and not prior
            and cut.direction_cut is not None
            and "provider_context_view=" in prompt
        ):
            for line in prompt.splitlines():
                if line.startswith("provider_context_view="):
                    try:
                        view = json.loads(line.removeprefix("provider_context_view="))
                    except ValueError:
                        break
                    req_material = view.get("required_material") if isinstance(view, dict) else None
                    delivered_goal = req_material.get("quest_goal_revision") if isinstance(req_material, dict) else None
                    if delivered_goal is None and isinstance(view, dict):
                        sections = view.get("sections")
                        if isinstance(sections, dict):
                            delivered_goal = sections.get("quest_goal_revision")
                            if delivered_goal is None:
                                rc = sections.get("research_context")
                                if isinstance(rc, dict):
                                    delivered_goal = rc.get("quest_goal_revision")
                    direction_goal = cut.direction_cut.get("goal")
                    goal_matches = (
                        isinstance(delivered_goal, dict)
                        and isinstance(direction_goal, dict)
                        and (
                            delivered_goal == direction_goal
                            or (
                                bool(delivered_goal.get("goal_revision_ref"))
                                and delivered_goal.get("goal_revision_ref")
                                == direction_goal.get("goal_revision_ref")
                            )
                        )
                    )
                    cut_conditions = cut.direction_cut.get("conditions")
                    delivered_conditions = (
                        req_material.get("conditions")
                        if isinstance(req_material, dict) and "conditions" in req_material
                        else (
                            delivered_goal.get("conditions")
                            if isinstance(delivered_goal, dict)
                            else None
                        )
                    )
                    conditions_match = (
                        cut_conditions in (None, {}, [])
                        or cut_conditions == delivered_conditions
                    )
                    if goal_matches and conditions_match:
                        effective_include_direction = False
                    elif goal_matches and not conditions_match:
                        effective_include_direction = False
                        prompt = prompt + "\ncurrent_conditions=" + canonical_json({
                            "goal_revision_ref": delivered_goal.get("goal_revision_ref"),
                            "conditions": cut_conditions,
                        })
                    break
        return prompt + guidance_prompt(cut, resident=resident, include_body=include_body,
                                        include_direction=effective_include_direction, previous_prompts=prior), cut.binding

    def bind_resident_mcp_authority(
        self, authority: RootResidentMcpAuthority
    ) -> None:
        try:
            self._root_resident_mcp.bind_authority(authority)
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error

    def configure_resident_mcp_endpoint(self, base_url: str) -> None:
        try:
            self._root_resident_mcp.configure_endpoint(base_url)
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error

    def _resident_mcp_runtime_facts(self) -> RootResidentMcpRuntimeFacts:
        try:
            return self._root_resident_mcp.runtime_facts()
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error

    def bind_root_operation_diagnostics_recorder(
        self, recorder: RootOperationDiagnosticRecorder
    ) -> None:
        self._root_operation_diagnostic_recorder = recorder

    def _provider_wall_clock_binding(self) -> str:
        """Describe the exceptional deadline policy without inventing one."""

        if self._timeout_seconds is None:
            return "provider-timeout-seconds:none"
        return "provider-timeout-seconds:" + format(
            self._timeout_seconds, ".17g"
        )

    def _observed_provider_version(self) -> str:
        run_command = getattr(self._runner, "run_command", None)
        if callable(run_command):
            try:
                completed = run_command([self._executable, "--version"], 5.0)
                if completed.returncode == 0:
                    observed = parse_observed_version(completed.stdout)
                    if observed:
                        return observed
            except Exception:
                pass
        return "unknown"

    def _root_capability_diagnostics(
        self,
        *,
        entry_path: RootCapabilityEntryPath,
        authorized_operation_ids: tuple[str, ...] = (),
        semantic_mcp_available: bool = False,
        model_ref: str | None = None,
    ) -> dict[str, object]:
        """Probe effective Codex features when the real runner supports it."""

        profile = root_capability_profile(self._root_agent_kind, model_ref or self._model_ref)
        feature_output: str | None = None
        run_command = getattr(self._runner, "run_command", None)
        if callable(run_command):
            argv = [
                self._executable,
                *profile.codex_arguments(entry_path=entry_path, output_language=read_output_language(self._workspace)),
                "features",
                "list",
            ]
            try:
                completed = run_command(
                    argv, CODEX_FEATURE_INVENTORY_TIMEOUT_SECONDS
                )
            except Exception:
                # Feature inventory is diagnostic-only. The provider turn owns
                # its own typed launch/stop failure and must still be attempted.
                LOGGER.warning(
                    "Codex feature inventory probe unavailable",
                    exc_info=True,
                    extra={"root_kind": self._root_agent_kind},
                )
            else:
                if completed.returncode == 0 and len(completed.stdout) <= 64 * 1024:
                    feature_output = completed.stdout
        return codex_feature_diagnostics(
            profile=profile,
            entry_path=entry_path,
            provider_version=self._observed_provider_version(),
            feature_output=feature_output,
            authorized_operation_ids=authorized_operation_ids,
            semantic_mcp_available=semantic_mcp_available,
        )

    def _record_root_operation_diagnostics(
        self,
        *,
        source_ref: str,
        phase: str,
        pre_turn: object,
        stdout: str,
        semantic_mcp_available: bool,
    ) -> None:
        recorder = self._root_operation_diagnostic_recorder
        if recorder is None:
            return
        try:
            diagnostics = project_codex_post_turn_diagnostics(
                pre_turn,
                stdout,
                semantic_mcp_available=semantic_mcp_available,
            )
            recorder.record(
                operation_ref=root_operation_diagnostic_ref(
                    self._root_agent_kind,
                    source_ref=source_ref,
                    phase=phase,
                ),
                root_kind=self._root_agent_kind,
                diagnostics=diagnostics,
            )
        except Exception:
            # This is a diagnostic-only projection. Storage/projection failure
            # must never change provider identity or a Stage/Owner outcome.
            LOGGER.warning(
                "root operation diagnostic projection failed",
                exc_info=True,
                extra={"root_kind": self._root_agent_kind},
            )
            return


    def request_stop(self) -> None:
        try:
            request_stop = getattr(self._runner, "request_stop", None)
            if callable(request_stop):
                request_stop()
        finally:
            try:
                self._root_resident_mcp.release_all()
            except RootResidentMcpError as error:
                raise IdeaSkillUnavailable(error.code) from error

    def cancel_job(self, job_ref: str) -> None:
        self._request_durable_job_stop(job_ref)
        cancel_job = getattr(self._runner, "cancel_job", None)
        if callable(cancel_job):
            cancel_job(job_ref)

    def _request_durable_job_stop(self, job_ref: str) -> None:
        operation_root = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
        )
        if not operation_root.exists():
            return
        try:
            _key_path, transport_key = self._transport_key()
            for directory in operation_root.iterdir():
                invocation_path = directory / "invocation.json"
                if not directory.is_dir() or not invocation_path.is_file():
                    continue
                invocation = read_transport_envelope(
                    invocation_path, transport_key
                )
                if (
                    invocation.get("schema_ref")
                    != _CODEX_PROVIDER_OPERATION_SCHEMA
                    or invocation.get("job_ref") != job_ref
                ):
                    raise ProviderSupervisorError(
                        "provider_supervisor_stop_invalid"
                    )
                write_supervisor_stop_request(
                    directory / "supervisor-stop.json",
                    key=transport_key,
                    invocation_hash=canonical_hash(invocation),
                )
        except (OSError, ProviderSupervisorError) as error:
            raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error

    def finish_job(self, job_ref: str) -> None:
        try:
            finish_job = getattr(self._runner, "finish_job", None)
            if callable(finish_job):
                finish_job(job_ref)
        finally:
            try:
                self._root_resident_mcp.release_job(job_ref)
            except RootResidentMcpError as error:
                raise IdeaSkillUnavailable(error.code) from error

    def reconcile_cancelled_job(self, job_ref: str) -> bool:
        """Stop and verify every durable phase belonging to a terminal Run."""

        self.cancel_job(job_ref)
        return self._reconcile_cancelled_job_spools(job_ref)

    def _reconcile_cancelled_job_spools(self, job_ref: str) -> bool:
        operation_root = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
        )
        if not operation_root.exists():
            try:
                self._root_resident_mcp.release_job(job_ref)
            except RootResidentMcpError as error:
                raise IdeaSkillUnavailable(error.code) from error
            return True
        try:
            _key_path, key = self._transport_key()
            for directory in operation_root.iterdir():
                operation_name = directory.name
                if (
                    not directory.is_dir()
                    or not self._is_reconciliation_operation_name(operation_name)
                ):
                    raise ProviderSupervisorError(
                        "provider_supervisor_spool_invalid"
                    )
                invocation_path = directory / "invocation.json"
                if not invocation_path.is_file():
                    if any(directory.iterdir()):
                        raise ProviderSupervisorError(
                            "provider_supervisor_spool_invalid"
                        )
                    continue
                invocation = read_transport_envelope(invocation_path, key)
                self._verify_external_snapshot(invocation)
                transport_limits = _operation_transport_limits(invocation)
                expected_fields = {
                    "schema_ref",
                    "job_ref",
                    "operation_name",
                    "prompt_hash",
                    "output_schema_hash",
                    "native_session_ref",
                    "model_ref",
                    "mcp_url",
                    "mcp_scope_binding_hash",
                    "transport_mode",
                    *transport_limits.as_dict(),
                    "root_capability_profile",
                    "root_capability_profile_hash",
                    *_operation_workspace_fields(invocation),
                *({"guidance_binding"} if "guidance_binding" in invocation else ()),
                *({"external_mcp"} if "external_mcp" in invocation else ()),
                *({"provider_execution_binding"} if "provider_execution_binding" in invocation else ()),
                *({"execution_access_mode"} if "execution_access_mode" in invocation else ()),
                *({"execution_write_root"} if "execution_write_root" in invocation else ()),
                *({"operation_input_hash"} if "operation_input_hash" in invocation else ()),
                }
                if (
                    set(invocation) != expected_fields
                    or invocation.get("schema_ref")
                    != _CODEX_PROVIDER_OPERATION_SCHEMA
                    or invocation.get("job_ref") != job_ref
                    or invocation.get("operation_name") != operation_name
                ):
                    raise ProviderSupervisorError(
                        "provider_supervisor_spool_invalid"
                    )
                if invocation.get("transport_mode") != "durable_supervisor":
                    # An unsealed in-process runner has no cross-restart terminal
                    # proof. Keep cleanup pending instead of guessing it stopped.
                    return False
                invocation_hash = canonical_hash(invocation)
                receipt_path = directory / "supervisor-exit.json"
                if not receipt_path.is_file():
                    if not (directory / "supervisor-ready.json").is_file():
                        # No request means Popen was never attempted. A prepared
                        # request without a signed PID marker remains unknown and
                        # is retried by the next reconciliation pass.
                        if not supervisor_request_never_started(
                            directory,
                            key=key,
                            invocation_hash=invocation_hash,
                            request_schema=CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
                        ):
                            return False
                        continue
                    if not request_supervisor_stop(
                        directory,
                        key=key,
                        invocation_hash=invocation_hash,
                        ready_schema=(
                            "meta-research/codex-provider-supervisor-ready/v1"
                        ),
                    ):
                        return False
                    if not receipt_path.is_file():
                        # A dead supervisor cannot seal an exit receipt. The
                        # shared helper has instead verified/terminated every
                        # process carrying this exact operation token.
                        continue
                read_verified_exit_receipt(
                    receipt_path,
                    key=key,
                    invocation_hash=invocation_hash,
                    prompt_path=directory / "prompt.txt",
                    schema_path=directory / "output-schema.json",
                    stdout_path=directory / "stdout.jsonl",
                    result_path=directory / "last-message.json",
                )
        except (OSError, ProviderSupervisorError, IdeaSkillUnavailable):
            return False
        try:
            self._root_resident_mcp.release_job(job_ref)
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error
        return True

    @resource_preparation
    def runtime_binding(self) -> IdeaRuntimeBinding:
        resources = _idea_skill_resources()
        resident_mcp_facts = self._resident_mcp_runtime_facts()
        harness_ref, harness_artifacts = _codex_harness_manifest(self._executable)
        adapter_source_hash = _file_sha256(Path(__file__).resolve())
        resident_mcp_source_hash = _file_sha256(
            Path(__file__).with_name("root_resident_mcp.py").resolve()
        )
        supervisor_source_hash = _file_sha256(
            Path(__file__).with_name("provider_supervisor.py").resolve()
        )
        _key_path, transport_key = self._transport_key()
        output_contracts = {
            "outcome-envelope-template": _outcome_envelope_schema(
                "__question_ref__", "__context_pack_ref__"
            ),
        }
        output_contracts = {
            name: _compile_codex_output_schema(schema)
            for name, schema in output_contracts.items()
        }
        return IdeaRuntimeBinding(
            packaged_skill_bundle_hash=canonical_hash(resources),
            instruction_set_hash=canonical_hash(
                {
                    "skill_instructions": _idea_skill_instructions(
                        binding_identity_root=BINDING_SKILLS_ROOT),
                    "adapter_source_hash": adapter_source_hash,
                    "shared_adapter_source_hash": _shared_codex_adapter_source_hash(),
                    "resident_mcp_source_hash": resident_mcp_source_hash,
                    "supervisor_source_hash": supervisor_source_hash,
                }
            ),
            model_ref=self._model_ref,
            harness_adapter_ref=harness_ref,
            mcp_bindings=resident_mcp_facts.mcp_bindings,
            capability_bindings=merge_root_capability_bindings(
                (
                    "approval-policy-never",
                    "filesystem-danger-full-access",
                    "user-config-loaded",
                    *(
                        ("mcp-config-empty",)
                        if not resident_mcp_facts.mcp_bindings
                        else resident_mcp_facts.capability_bindings
                    ),
                    "native-session-resume",
                    "structured-output-json-schema",
                    "trusted-local-quest-authorization",
                ),
                self._root_agent_kind, self._model_ref,
            ),
            resource_bindings=tuple(
                f"package:meta_research.skills{'' if name in SHARED_REFERENCE_PATHS else '.idea_stage'}/{name}@sha256:"
                f"{canonical_hash(content)}"
                for name, content in resources.items()
            )
            + tuple(
                f"output-schema:{name}@sha256:{canonical_hash(schema)}"
                for name, schema in output_contracts.items()
            )
            + harness_artifacts
            + (
                f"adapter-source:meta_research.idea_skill@sha256:"
                f"{adapter_source_hash}",
                "adapter-source:meta_research.root_resident_mcp@sha256:"
                f"{resident_mcp_source_hash}",
                f"adapter-source:meta_research.provider_supervisor@sha256:"
                f"{supervisor_source_hash}",
                "disabled-codex-features:"
                + ",".join(_DISABLED_CODEX_FEATURES),
                "codex-config:approval_policy=never",
                "codex-config:features.multi_agent=true",
                CODEX_REASONING_EFFORT_BINDING,
                "codex-config:web_search=live",
                "output-route:codex-output-last-message/json-schema/v1",
                "provider-output-limits:"
                f"stream={PROVIDER_STREAM_MAX_BYTES};"
                f"result={PROVIDER_RESULT_MAX_BYTES}",
                self._provider_wall_clock_binding(),
                "runtime-policy:trusted-local-broad/v1",
                "sandbox-policy:danger-full-access",
                "transport-seal-key:sha256:"
                + transport_key_hash(transport_key),
            )
            + resident_mcp_facts.resource_bindings,
        )

    def _transport_key(self) -> tuple[Path, bytes]:
        try:
            return ensure_transport_key(self._workspace)
        except (OSError, ProviderSupervisorError) as error:
            raise IdeaSkillUnavailable(
                "codex_transport_seal_unavailable"
            ) from error

    def terminal_contract_failure_checkpoint(
        self,
        *,
        job_ref: str,
        operation_name: str,
        native_session_ref: str,
        failure_code: str,
        detail_code: str,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ) -> dict[str, object]:
        """Bind a terminal contract failure to the already-sealed operation."""

        if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", failure_code) is None:
            raise IdeaSkillUnavailable("codex_contract_failure_code_invalid")
        detail_code, _ = _sanitize_contract_detail_code(
            detail_code, failure_code=failure_code
        )
        detail_path = _sanitize_contract_detail_path(detail_path)
        clean_diagnostic = _sanitize_contract_diagnostic(diagnostic, max_chars=2048)
        directory = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": job_ref})
            / operation_name
        )
        try:
            completion = json.loads(
                _read_spool_text(
                    directory / "completed.json",
                    self._provider_transport_limits.result_max_bytes
                    + _COMPLETION_ENVELOPE_MAX_BYTES,
                )
            )
            if not isinstance(completion, dict):
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            invocation_hash = completion.get("invocation_hash")
            if not isinstance(invocation_hash, str) or len(invocation_hash) != 64:
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            envelope = json.loads(
                _read_spool_text(
                    directory / "invocation.json",
                    _COMPLETION_ENVELOPE_MAX_BYTES,
                )
            )
            invocation = (
                envelope.get("payload") if isinstance(envelope, dict) else None
            )
            if (
                not isinstance(invocation, dict)
                or canonical_hash(invocation) != invocation_hash
            ):
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            transport_limits = _operation_transport_limits(
                cast(dict[str, object], invocation)
            )
            _decoded, recovered_session, _recovered_stdout = (
                _read_completed_operation(
                    directory,
                    invocation_hash=invocation_hash,
                    native_session_ref=native_session_ref,
                    transport_limits=transport_limits,
                )
            )
            marker = _verified_success_exit(
                directory,
                invocation_hash=invocation_hash,
            )
        except IdeaSkillUnavailable:
            raise
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
        if (
            recovered_session != native_session_ref
            or marker.get("returncode") != 0
            or marker.get("termination_reason") != "completed"
        ):
            raise IdeaSkillUnavailable("codex_operation_spool_invalid")
        return self._invoke_terminal_contract_checkpoint(
            marker=marker,
            operation_name=operation_name,
            failure_code=failure_code,
            detail_code=detail_code,
            verified_native_session_ref=recovered_session,
            detail_path=detail_path,
            diagnostic=clean_diagnostic,
        )

    def _invoke_terminal_contract_checkpoint(
        self,
        *,
        marker: dict[str, object],
        operation_name: str,
        failure_code: str,
        detail_code: str,
        verified_native_session_ref: str | None,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ) -> dict[str, object]:
        clean_diagnostic = _sanitize_contract_diagnostic(diagnostic, max_chars=2048)
        kwargs: dict[str, object] = {
            "marker": marker,
            "operation_name": operation_name,
            "failure_code": failure_code,
            "detail_code": detail_code,
            "verified_native_session_ref": verified_native_session_ref,
            "detail_path": detail_path,
        }
        try:
            params = inspect.signature(self._terminal_contract_checkpoint).parameters
        except (TypeError, ValueError):
            params = {}
        if "diagnostic" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        ):
            kwargs["diagnostic"] = clean_diagnostic
        checkpoint = self._terminal_contract_checkpoint(**kwargs)
        if clean_diagnostic is not None and "contract_failure_diagnostic" not in checkpoint:
            checkpoint = {**checkpoint, "contract_failure_diagnostic": clean_diagnostic}
        return checkpoint

    def _terminal_contract_checkpoint(
        self,
        *,
        marker,
        operation_name,
        failure_code,
        detail_code,
        verified_native_session_ref,
        detail_path: str | None = None,
        diagnostic: str | None = None,
    ):
        return _provider_terminal_contract_checkpoint(
            marker,
            failure_code,
            detail_code,
            detail_path=detail_path,
            diagnostic=diagnostic,
        )

    def _sealed_transport_contract_failure(
        self,
        *,
        directory: Path,
        job_ref: str,
        operation_name: str,
        native_session_ref: str | None,
    ) -> IdeaSkillUnavailable:
        """Re-prove a transport-level contract failure from sealed raw files."""

        try:
            _key_path, transport_key = self._transport_key()
            invocation = read_transport_envelope(
                directory / "invocation.json",
                transport_key,
            )
            if not isinstance(invocation, dict):
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            self._verify_external_snapshot(invocation)
            transport_limits = _operation_transport_limits(invocation)
            expected_fields = {
                "schema_ref",
                "job_ref",
                "operation_name",
                "prompt_hash",
                "output_schema_hash",
                "native_session_ref",
                "model_ref",
                "mcp_url",
                "mcp_scope_binding_hash",
                "transport_mode",
                "root_capability_profile",
                "root_capability_profile_hash",
                *_operation_workspace_fields(invocation),
                *({"guidance_binding"} if "guidance_binding" in invocation else ()),
                *({"external_mcp"} if "external_mcp" in invocation else ()),
                *({"provider_execution_binding"} if "provider_execution_binding" in invocation else ()),
                *({"execution_access_mode"} if "execution_access_mode" in invocation else ()),
                *({"execution_write_root"} if "execution_write_root" in invocation else ()),
                *({"operation_input_hash"} if "operation_input_hash" in invocation else ()),
                *transport_limits.as_dict(),
            }
            if (
                set(invocation) != expected_fields
                or invocation.get("schema_ref")
                != _CODEX_PROVIDER_OPERATION_SCHEMA
                or invocation.get("job_ref") != job_ref
                or invocation.get("operation_name") != operation_name
                or invocation.get("native_session_ref") != native_session_ref
                or invocation.get("transport_mode")
                not in {"durable_supervisor", "unreconciled_runner"}
            ):
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            invocation_hash = canonical_hash(invocation)
            _verified_operation_inputs(
                directory,
                invocation_hash=invocation_hash,
            )
            marker = _verified_success_exit(
                directory,
                invocation_hash=invocation_hash,
            )
            if marker.get("termination_reason") != "completed":
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            hash_fields = (
                "invocation_hash",
                "prompt_hash",
                "output_schema_hash",
                "stdout_hash",
                "result_file_hash",
                "supervisor_receipt_hash",
            )
            if any(
                not isinstance(marker.get(field), str)
                or re.fullmatch(r"[0-9a-f]{64}", cast(str, marker[field])) is None
                for field in hash_fields
            ):
                raise IdeaSkillUnavailable("codex_operation_spool_invalid")
            result_path = directory / "last-message.json"
            if result_path.stat().st_size > transport_limits.result_max_bytes:
                raise IdeaSkillUnavailable("codex_output_too_large")
            with result_path.open("rb") as source:
                raw_result = source.read(transport_limits.result_max_bytes + 1)
            if len(raw_result) > transport_limits.result_max_bytes:
                raise IdeaSkillUnavailable("codex_output_too_large")
            rejected_candidate: dict[str, object] | None = None
            decode_diagnostic: str | None = None
            decode_path: str | None = None
            try:
                result_text = raw_result.decode("utf-8")
            except UnicodeDecodeError as decode_error:
                decode_path = "$"
                decode_diagnostic = (
                    f"$: provider output is not valid UTF-8 "
                    f"({decode_error.reason} at byte {decode_error.start})."
                )
                rejected_candidate = {
                    "schema_ref": "meta-research/raw-provider-candidate/v1",
                    "encoding": "base64",
                    "content": base64.b64encode(raw_result).decode("ascii"),
                    "content_hash": marker["result_file_hash"],
                }
            else:
                try:
                    decoded = json.loads(
                        result_text,
                        parse_constant=_reject_non_finite_json_constant,
                    )
                except json.JSONDecodeError as decode_error:
                    decode_path = "$"
                    decode_diagnostic = (
                        f"$: provider output is malformed JSON "
                        f"({decode_error.msg} at line {decode_error.lineno}, "
                        f"column {decode_error.colno})."
                    )
                    rejected_candidate = {
                        "schema_ref": "meta-research/raw-provider-candidate/v1",
                        "encoding": "utf-8",
                        "content": result_text,
                        "content_hash": marker["result_file_hash"],
                    }
                except ValueError as decode_error:
                    decode_path = "$"
                    decode_diagnostic = (
                        f"$: provider output JSON parse failed ({decode_error})."
                    )
                    rejected_candidate = {
                        "schema_ref": "meta-research/raw-provider-candidate/v1",
                        "encoding": "utf-8",
                        "content": result_text,
                        "content_hash": marker["result_file_hash"],
                    }
                else:
                    if not isinstance(decoded, dict):
                        decode_path = "$"
                        decode_diagnostic = (
                            f"$: provider output root must be a JSON object, "
                            f"got {type(decoded).__name__}."
                        )
                        rejected_candidate = {
                            "schema_ref": "meta-research/raw-provider-candidate/v1",
                            "encoding": "json",
                            "content": decoded,
                            "content_hash": marker["result_file_hash"],
                        }
            stdout = _read_spool_text(
                directory / "stdout.jsonl",
                transport_limits.stream_max_bytes,
            )
            try:
                observed_session_ref = _verified_native_session(
                    stdout,
                    expected=native_session_ref,
                )
            except IdeaSkillUnavailable as error:
                if error.code not in {
                    "codex_native_session_missing",
                    "codex_native_session_mismatch",
                }:
                    raise
                detail_code = error.code
                rejected_candidate = None
                observed_session_ref = None
                decode_path = None
                decode_diagnostic = f"Native session verification failed ({error.code})."
            else:
                if rejected_candidate is None:
                    raise IdeaSkillUnavailable("codex_operation_spool_invalid")
                detail_code = "codex_output_invalid"
        except IdeaSkillUnavailable:
            raise
        except (OSError, ProviderSupervisorError) as error:
            raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
        failure_code = self._transport_contract_failure_code(operation_name)
        checkpoint = self._invoke_terminal_contract_checkpoint(
            marker=marker,
            operation_name=operation_name,
            failure_code=failure_code,
            detail_code=detail_code,
            verified_native_session_ref=observed_session_ref,
            detail_path=decode_path,
            diagnostic=decode_diagnostic,
        )
        return IdeaSkillUnavailable(
            failure_code,
            recovery_checkpoint=checkpoint,
            rejected_candidate=rejected_candidate,
            native_session_ref=native_session_ref,
            rejected_native_session_ref=(
                observed_session_ref if rejected_candidate is not None else None
            ),
            rejected_detail_code=(
                detail_code if rejected_candidate is not None else None
            ),
            rejected_feedback=(
                (_bound_feedback_item(decode_diagnostic),)
                if rejected_candidate is not None and decode_diagnostic
                else ()
            ),
            detail_path=decode_path,
            diagnostic=decode_diagnostic,
        )

    @resource_preparation
    def generate_draft(self, request: IdeaSkillRequest) -> IdeaSkillDraft:
        if not idea_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise IdeaSkillUnavailable("idea_runtime_binding_drift")
        lineage = _idea_owner_rejection_prompt(request)
        provider_correction = stage_provider_correction_prompt(request.provider_feedback)
        goal_guidance = (
            "当前 Quest Goal 是本请求冻结的有效版本，可被新证据质疑；"
            "不得静默改写，正式变化只能通过 research_graph.quest_goal.evolve。"
            if request.context_pack.get("quest_goal_revision") is not None
            else "当前 Idea context 未携带 Quest Goal revision。"
        )
        primary_prompt = (
            stage_position_prompt(request, "idea") + stage_replacement_prompt(request) + STAGE_CONTEXT_DELIVERY_GUIDANCE +
            "你是 Idea 主 Agent。完成独立审阅与修订后，只在最终答复中返回单层平铺 JSON 对象："
            "{kind, candidates, recommendation, no_viable, notes}。"
            "当 kind=\"IdeaSet\" 时填写非空 candidates 数组（每项 {key, direction, rationale, unknowns, evidence_refs}）、"
            "可选 recommendation（字符串或 null）与 no_viable=null；"
            "当 kind=\"NoViableCandidate\" 时填写 candidates=null、recommendation=null 与 "
            "no_viable={summary, considered:[{approach, why_unviable}], overturn_conditions, evidence_refs}。"
            "不得创建 Question、Plan、Run、receipt、selected Idea 或 StageCommit；需要检索材料时按需通过 "
            "research_graph.* / research_memory.* / human_interaction.read 读取，"
            "并在 evidence_refs 中仅引用本 Quest 已接受的精确引用（合计最多100，可为空数组 []）。"
            f"{lineage}{provider_correction}\n"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"question_ref={request.question_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            + goal_guidance + "\n"
            f"accepted_question={canonical_json(request.accepted_question_content)}\n"
            f"provider_context_view={stage_context_json('idea', request.context_pack, context_pack_ref=request.context_pack_ref, context_pack_hash=request.context_pack_hash, rg_overview=request.rg_overview)}"
        ) if request.native_session_ref is None else (
            stage_position_prompt(request, "idea") +
            "继续当前原生会话的 Idea 工作。处理本次反馈，交回完整候选。\n"
            f"{lineage}{provider_correction}"
            f"stage_request_ref={request.stage_request_ref}\n"
            f"context_pack_ref={request.context_pack_ref}\n"
            "如缺少完成本次修正所需的材料，沿此冻结引用定向补读。\n"
        )
        schema = _outcome_envelope_schema(
            request.question_ref, request.context_pack_ref
        )
        recovered = self._recover_replaced_stage_operation(
            request, stage="idea", schema=schema,
        )
        if recovered is None:
            primary_output, primary_session, _primary_stdout = (
                self._invoke_root_operation(
                    operation_name="primary",
                    prompt=primary_prompt,
                    schema=schema,
                    native_session_ref=request.native_session_ref,
                    job_ref=request.job_ref,
                    run_ref=request.run_ref,
                    attempt_ref=request.attempt_ref,
                    root_session_ref=request.root_session_ref,
                    fence_ref=request.fence_ref,
                    runtime_binding=request.runtime_binding.as_dict(),
                    operation_input=stage_operation_input(request, "idea"),
                )
            )
        else:
            primary_output, primary_session, _original_invocation = recovered
        if primary_session is None:
            raise IdeaSkillUnavailable("codex_primary_session_missing")
        # Child/tool trace is diagnostic provenance, not part of the Idea
        # artifact contract.  A sealed, structurally valid draft must remain
        # usable even when the Harness omits or reshapes collaboration events.
        if (
            not isinstance(primary_output, dict)
            or _CODEX_TRANSPORT_DECODE_FAILURE_KEY in primary_output
            or set(primary_output) != {"kind", "candidates", "recommendation", "no_viable", "notes"}
            or primary_output.get("kind") not in {"IdeaSet", "NoViableCandidate"}
        ):
            is_decode_failure = (
                isinstance(primary_output, dict)
                and _CODEX_TRANSPORT_DECODE_FAILURE_KEY in primary_output
            )
            raise self._sealed_result_failure(
                job_ref=request.job_ref,
                operation_name="primary",
                native_session_ref=primary_session,
                failure_code="idea_primary_result_contract_invalid",
                detail_code="codex_outcome_invalid",
                detail_path=None if is_decode_failure else "$",
                diagnostic=(
                    None
                    if is_decode_failure
                    else "Result must be a flat object with exact keys {kind, candidates, recommendation, no_viable, notes}."
                ),
                rejected_candidate=primary_output,
            )
        draft_payload = dict(primary_output)
        draft_payload["question_ref"] = request.question_ref
        draft_payload["context_pack_ref"] = request.context_pack_ref
        return IdeaSkillDraft(
            draft=draft_payload,
            primary_session_ref=primary_session,
            adapter_kind="codex_cli",
        )

    def _recover_replaced_stage_operation(
        self,
        request,
        *,
        stage: str,
        schema: dict[str, object],
        operation_name: str = "primary",
        extra: dict[str, object] | None = None,
        replayable_attempts: tuple[tuple[str, str, int], ...] | None = None,
        replayable_inbox_checkpoints: tuple[dict[str, object], ...] = (),
    ) -> tuple[dict[str, object], str | None, dict[str, object]] | None:
        """Consume a retired fence's verified reply for the same reused operation."""
        attempts = (
            getattr(request, "replayable_primary_attempts", ())
            if replayable_attempts is None
            else replayable_attempts
        )
        if not attempts or request.job_ref is None:
            return None
        directory = (
            self._workspace
            / "provider-operations"
            / canonical_hash({"job_ref": request.job_ref})
            / operation_name
        )
        path = directory / "invocation.json"
        if not path.exists():
            return None
        _, key = self._transport_key()
        invocation = _read_sealed_operation_invocation(path, key=key)
        limits = _operation_transport_limits(invocation)
        original = _read_operation_business_input(directory, invocation, limits)
        original_hash = canonical_hash(original)
        if original_hash == canonical_hash(stage_operation_input(request, stage, extra=extra)):
            return None
        if (
            invocation.get("job_ref") != request.job_ref
            or invocation.get("operation_name") != operation_name
            or invocation.get("native_session_ref") != request.native_session_ref
            or invocation.get("output_schema_hash") != canonical_hash(_compile_codex_output_schema(schema))
        ):
            raise IdeaSkillUnavailable("codex_operation_identity_conflict")
        has_submission_revision = hasattr(request, "submission_revision")
        has_inbox_checkpoint = hasattr(request, "inbox_checkpoint")
        current_cp = getattr(request, "inbox_checkpoint", None) if has_inbox_checkpoint else None
        # `stage_operation_input(candidate, ...)` seals `runtime_binding_hash`
        # (including model_ref and capability_bindings), so candidate hash
        # equality enforces capability-profile equivalence across fences.
        for old_attempt, old_fence, generation in attempts:
            updates: dict[str, object] = {
                "attempt_ref": old_attempt,
                "fence_ref": old_fence,
            }
            if has_submission_revision:
                updates["submission_revision"] = generation
            candidates = [replace(request, **updates)]
            if has_inbox_checkpoint and replayable_inbox_checkpoints:
                for checkpoint in replayable_inbox_checkpoints:
                    if (
                        checkpoint.get("run_ref") == request.run_ref
                        and checkpoint.get("attempt_ref") == old_attempt
                        and checkpoint.get("fence_ref") == old_fence
                        and (
                            not isinstance(current_cp, dict)
                            or (
                                checkpoint.get("cursor") == current_cp.get("cursor")
                                and checkpoint.get("generation") == current_cp.get("generation")
                            )
                        )
                    ):
                        candidates.append(
                            replace(request, **updates, inbox_checkpoint=checkpoint)
                        )
            if any(
                canonical_hash(stage_operation_input(candidate, stage, extra=extra)) == original_hash
                for candidate in candidates
            ):
                break
        else:
            raise IdeaSkillUnavailable("codex_operation_identity_conflict")
        try:
            output, session, _ = _read_completed_operation(
                directory,
                invocation_hash=canonical_hash(invocation),
                native_session_ref=request.native_session_ref,
                transport_limits=limits,
            )
        except IdeaSkillUnavailable as error:
            if error.code not in _SEALED_TRANSPORT_CONTRACT_FAILURES:
                raise
            raise self._sealed_transport_contract_failure(
                directory=directory,
                job_ref=request.job_ref,
                operation_name=operation_name,
                native_session_ref=request.native_session_ref,
            ) from error
        try:
            decoded = _decode_codex_provider_output(
                _unwrap_codex_root_output(output, schema), schema
            )
        except IdeaSkillUnavailable as error:
            if error.code != "codex_json_object_transport_invalid":
                raise
            decoded = {_CODEX_TRANSPORT_DECODE_FAILURE_KEY: error.code}
            if error.diagnostic:
                decoded[_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY] = error.diagnostic
            if error.detail_path:
                decoded[_CODEX_TRANSPORT_DECODE_PATH_KEY] = error.detail_path
        return decoded, session, invocation

    @resource_preparation
    def finalize_draft(
        self, request: IdeaSkillRequest, draft: IdeaSkillDraft
    ) -> IdeaSkillResult:
        # Root policy organizes advisory review before returning a candidate.
        # This retained adapter seam validates/checkpoints that candidate; it
        # neither launches a review turn nor attests a review/approval event.
        if not idea_bindings_compatible(request.runtime_binding, self.runtime_binding()):
            raise IdeaSkillUnavailable("idea_runtime_binding_drift")
        if request.native_session_ref != draft.primary_session_ref:
            raise IdeaSkillUnavailable("codex_primary_session_changed")
        final_value = draft.draft
        # The structured result remains contract-validated below.  The sealed
        # stdout/ledger and verifier remain available for diagnostics, but are
        # deliberately not an acceptance gate.

        result = IdeaSkillResult(
            reviewed_draft=draft.draft,
            final_outcome=cast(dict[str, object], final_value),
            primary_session_ref=draft.primary_session_ref,
            review_mode="advisory_unobserved",
            reviewer_agent_ref=None,
            adapter_kind=draft.adapter_kind,
        )
        return result

    def execute(self, request: IdeaSkillRequest) -> IdeaSkillResult:
        draft = self.generate_draft(request)
        return self.finalize_draft(
            replace(request, native_session_ref=draft.primary_session_ref),
            draft,
        )

    def _sealed_result_failure(
        self,
        *,
        job_ref: str | None,
        operation_name: str,
        native_session_ref: str,
        failure_code: str,
        detail_code: str | None = None,
        detail_path: str | None = None,
        diagnostic: str | None = None,
        rejected_candidate: dict[str, object] | None = None,
    ) -> IdeaSkillUnavailable:
        if (
            isinstance(rejected_candidate, dict)
            and _CODEX_TRANSPORT_DECODE_FAILURE_KEY in rejected_candidate
        ):
            if diagnostic is None and isinstance(
                rejected_candidate.get(_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY), str
            ):
                diagnostic = cast(
                    str, rejected_candidate[_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY]
                )
            if detail_path is None and isinstance(
                rejected_candidate.get(_CODEX_TRANSPORT_DECODE_PATH_KEY), str
            ):
                detail_path = cast(
                    str, rejected_candidate[_CODEX_TRANSPORT_DECODE_PATH_KEY]
                )
        safe_detail_code, degraded_raw = _sanitize_contract_detail_code(
            detail_code, failure_code=failure_code
        )
        safe_detail_path = _sanitize_contract_detail_path(detail_path)
        feedback_items: list[str] = []
        if isinstance(diagnostic, str) and diagnostic.strip():
            feedback_items.append(_bound_feedback_item(diagnostic))
        if degraded_raw and all(degraded_raw not in item for item in feedback_items):
            feedback_items.append(_bound_feedback_item(degraded_raw))
        checkpoint_diagnostic = (
            feedback_items[0] if feedback_items else None
        )
        checkpoint = None
        if job_ref is not None:
            checkpoint = self.terminal_contract_failure_checkpoint(
                job_ref=job_ref,
                operation_name=operation_name,
                native_session_ref=native_session_ref,
                failure_code=failure_code,
                detail_code=safe_detail_code,
                detail_path=safe_detail_path,
                diagnostic=checkpoint_diagnostic,
            )
        return IdeaSkillUnavailable(
            failure_code,
            recovery_checkpoint=checkpoint,
            rejected_candidate=rejected_candidate,
            native_session_ref=native_session_ref,
            rejected_native_session_ref=(
                native_session_ref if rejected_candidate is not None else None
            ),
            rejected_detail_code=(
                safe_detail_code if rejected_candidate is not None else None
            ),
            rejected_feedback=tuple(feedback_items),
            detail_path=safe_detail_path,
            diagnostic=checkpoint_diagnostic,
        )

    @native_guidance_operation
    def _invoke_root_operation(
        self,
        *,
        operation_name: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        job_ref: str | None,
        run_ref: str | None,
        attempt_ref: str | None,
        root_session_ref: str,
        fence_ref: str | None,
        runtime_binding: dict[str, object] | None = None,
        runtime_binding_hash: str | None = None,
        sandbox_read_root: Path | None = None,
        operation_input: dict[str, object] | None = None,
        execution_access_mode: str | None = None,
        execution_write_root: Path | None = None,
        has_quest: bool = True,
        sandbox_mode_override: str | None = None,
    ) -> tuple[dict[str, object], str | None, str]:
        if operation_input is None and job_ref is not None:
            path = (self._workspace / "provider-operations"
                    / canonical_hash({"job_ref": job_ref}) / operation_name / "invocation.json")
            if not path.exists():
                operation_input = {"kind": "root_prompt", "prompt": prompt}
            else:
                _, key = self._transport_key()
                if "operation_input_hash" in _read_sealed_operation_invocation(path, key=key):
                    operation_input = {"kind": "root_prompt", "prompt": prompt}
        if runtime_binding_hash is None and runtime_binding is not None:
            runtime_binding_hash = canonical_hash(runtime_binding)
        prompt, guidance_binding = self._prepare_stage_guidance(
            run_ref=run_ref, attempt_ref=attempt_ref, root_session_ref=root_session_ref,
            fence_ref=fence_ref, runtime_binding_hash=runtime_binding_hash,
            job_ref=job_ref, operation_name=operation_name, prompt=prompt,
            resident=self._root_resident_mcp.enabled,
            include_direction=native_session_ref is None,
            native_session_ref=native_session_ref,
        )
        if not self._root_resident_mcp.enabled:
            return self._invoke(
                execution_access_mode=execution_access_mode,
                execution_write_root=execution_write_root,
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=job_ref,
                sandbox_read_root=sandbox_read_root,
                run_ref=run_ref,
                guidance_binding=guidance_binding,
                operation_input=operation_input,
                sandbox_mode_override=sandbox_mode_override,
            )
        if None in (run_ref, attempt_ref, fence_ref, runtime_binding_hash):
            raise IdeaSkillUnavailable("semantic_mcp_scope_invalid")
        try:
            channel_key, access = self._root_resident_mcp.acquire(
                run_ref=run_ref,
                attempt_ref=attempt_ref,
                root_session_ref=root_session_ref,
                fence_ref=fence_ref,
                capability_binding_hash=runtime_binding_hash,
                phase=operation_name,
                job_ref=job_ref,
                guidance_binding=guidance_binding,
                has_quest=has_quest,
            )
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error
        try:
            result = self._invoke(
                execution_access_mode=execution_access_mode,
                execution_write_root=execution_write_root,
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=job_ref,
                workspace_binding=access.workspace_binding,
                mcp_url=access.url,
                mcp_token=access.token,
                mcp_scope_binding_hash=access.scope_binding_hash,
                authorized_operation_ids=access.operation_ids,
                sandbox_read_root=sandbox_read_root,
                run_ref=run_ref,
                guidance_binding=guidance_binding,
                operation_input=operation_input,
                sandbox_mode_override=sandbox_mode_override,
            )
        except IdeaSkillUnavailable as error:
            if error.code != "codex_operation_reconciliation_pending":
                try:
                    self._root_resident_mcp.release(channel_key)
                except RootResidentMcpError as release_error:
                    raise IdeaSkillUnavailable(release_error.code) from error
            raise
        except Exception:
            try:
                self._root_resident_mcp.release(channel_key)
            except RootResidentMcpError as error:
                raise IdeaSkillUnavailable(error.code) from error
            raise
        try:
            self._root_resident_mcp.release(channel_key)
        except RootResidentMcpError as error:
            raise IdeaSkillUnavailable(error.code) from error
        return result

    def _invoke_optional_root_task_operation(
        self,
        *,
        operation_name: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        job_ref: str | None,
        root_runtime_scope: object,
        sandbox_read_root: Path | None = None,
        workspace_binding: WorkspaceBinding | None = None,
        execution_access_mode: str | None = None,
        execution_write_root: Path | None = None,
        sandbox_mode_override: str | None = None,
    ) -> tuple[dict[str, object], str | None, str]:
        """Use a server-derived external Root scope when one is present."""

        if root_runtime_scope is None:
            return self._invoke(
                execution_access_mode=execution_access_mode,
                execution_write_root=execution_write_root,
                operation_name=operation_name,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=job_ref,
                sandbox_read_root=sandbox_read_root,
                workspace_binding=workspace_binding,
                sandbox_mode_override=sandbox_mode_override,
            )
        required_fields = {
            "quest_ref",
            "run_ref",
            "attempt_ref",
            "root_session_ref",
            "fence_ref",
            "runtime_binding_hash",
            "generation",
        }
        if (
            not isinstance(root_runtime_scope, dict)
            or set(root_runtime_scope) != required_fields
            or any(
                not isinstance(root_runtime_scope.get(field), str)
                or not root_runtime_scope[field]
                for field in required_fields - ({"generation", "quest_ref"}
                    if self._root_agent_kind == "acquisition" and root_runtime_scope.get("quest_ref") is None
                    else {"generation"})
            )
            or not isinstance(root_runtime_scope.get("generation"), int)
            or isinstance(root_runtime_scope.get("generation"), bool)
            or cast(int, root_runtime_scope["generation"]) < 1
            or len(cast(str, root_runtime_scope["runtime_binding_hash"])) != 64
        ):
            raise IdeaSkillUnavailable("semantic_mcp_scope_invalid")
        return self._invoke_root_operation(
            execution_access_mode=execution_access_mode,
            execution_write_root=execution_write_root,
            operation_name=operation_name,
            prompt=prompt,
            schema=schema,
            native_session_ref=native_session_ref,
            job_ref=job_ref,
            run_ref=cast(str, root_runtime_scope["run_ref"]),
            attempt_ref=cast(str, root_runtime_scope["attempt_ref"]),
            root_session_ref=cast(str, root_runtime_scope["root_session_ref"]),
            fence_ref=cast(str, root_runtime_scope["fence_ref"]),
            runtime_binding_hash=cast(
                str, root_runtime_scope["runtime_binding_hash"]
            ),
            sandbox_read_root=sandbox_read_root,
            has_quest=root_runtime_scope.get("quest_ref") is not None,
            sandbox_mode_override=sandbox_mode_override,
        )

    def _prior_native_inputs(self, native_session_ref, *, run_ref=None, root_session_ref=None,
                             exclude_directory=None):
        if native_session_ref is None:
            return (), False
        _, key = self._transport_key()
        authority = self._human_guidance_authority
        order_reader = getattr(authority, "root_input_order", None)
        order = None
        if run_ref is not None and root_session_ref is not None and callable(order_reader):
            from types import SimpleNamespace
            order = order_reader(SimpleNamespace(run_ref=run_ref, root_session_ref=root_session_ref))
        inputs = list(completed_native_inputs(self._workspace, native_session_ref,
            key=key, exclude_directory=exclude_directory,
            job_refs=None if order is None else {item[1] for item in order}))
        if order is not None:
            ranked = []
            for invocation, _, text in inputs:
                matches = []
                for index, (unit_ref, operation_ref, attempt_ref, unit_kind) in enumerate(order):
                    if invocation["job_ref"] != operation_ref:
                        continue
                    phase = invocation["operation_name"]
                    if phase.startswith(("dispatch-", "target-batch-")):
                        expected = "provider_unit_" + canonical_hash({"operation_ref": operation_ref,
                            "operation_name": phase, "attempt_ref": attempt_ref})[:64]
                        if expected != unit_ref:
                            continue
                    elif not unit_kind.endswith("_" + phase):
                        continue
                    matches.append(index)
                if len(matches) == 1:
                    ranked.append((matches[0], text))
            return tuple(text for _, text in sorted(ranked)), True
        return tuple(text for _, _, text in inputs), False

    def _turn_conditions_and_scope(
        self,
        runner,
        run_ref,
        workspace_binding,
        *,
        native_session_ref=None,
        exclude_directory=None,
        extra_runtime_conditions=None,
    ) -> tuple[str, dict[str, object] | None]:
        time_conditions = (
            getattr(runner, "runtime_conditions", None)
            or extra_runtime_conditions
            or render_runtime_conditions(self._workspace, run_ref=run_ref)
        )
        if native_session_ref is not None:
            prior, ordered = self._prior_native_inputs(
                native_session_ref,
                run_ref=run_ref,
                root_session_ref=workspace_binding.location.root_session_ref if workspace_binding else None,
                exclude_directory=exclude_directory,
            )
            time_conditions = resume_runtime_conditions(
                time_conditions,
                tuple(
                    cleaned
                    for text in prior
                    if (cleaned := strip_scope_lines(split_runtime_prompt(text)[0]))
                ),
                ordered=ordered,
            )
        scope_text = ""
        delivered_scope: dict[str, object] | None = None
        if workspace_binding is not None and workspace_binding.location.cycle_ref and self._workspaces is not None:
            current_scope = self._workspaces.current_delivery_scope(workspace_binding.location)
            if native_session_ref is None:
                scope_text = render_initial_scope_prompt(current_scope, is_cycle=True)
                delivered_scope = build_delivered_scope_snapshot(
                    current_scope, sequence=1, acknowledged_dirty_invocations=()
                )
            else:
                _, key = self._transport_key()
                baseline_scope, is_dirty, dirty_invocations, next_seq = inspect_stage_delivered_scope(
                    self._workspace,
                    native_session_ref,
                    key=key,
                    exclude_directory=exclude_directory,
                )
                scope_text = render_continuation_scope_prompt(
                    current_scope, baseline_scope=baseline_scope, dirty=is_dirty
                )
                delivered_scope = build_delivered_scope_snapshot(
                    current_scope,
                    sequence=next_seq,
                    acknowledged_dirty_invocations=dirty_invocations,
                )
        combined = "\n".join(part for part in (time_conditions, scope_text) if part)
        return combined, delivered_scope

    def _turn_conditions(self, runner, run_ref, workspace_binding, *, native_session_ref=None,
                         exclude_directory=None, extra_runtime_conditions=None):
        return self._turn_conditions_and_scope(
            runner,
            run_ref,
            workspace_binding,
            native_session_ref=native_session_ref,
            exclude_directory=exclude_directory,
            extra_runtime_conditions=extra_runtime_conditions,
        )[0]

    def _invoke(
        self,
        *,
        operation_name: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        job_ref: str | None,
        mcp_url: str | None = None,
        mcp_token: str | None = None,
        mcp_scope_binding_hash: str | None = None,
        authorized_operation_ids: tuple[str, ...] = (),
        sandbox_read_root: Path | None = None,
        run_ref: str | None = None,
        workspace_binding: WorkspaceBinding | None = None,
        guidance_binding: FrozenGuidanceBinding | None = None,
        invocation_runner: object | None = None,
        provider_execution_binding: dict[str, object] | None = None,
        operation_input: dict[str, object] | None = None,
        execution_access_mode: str | None = None,
        execution_write_root: Path | None = None,
        extra_runtime_conditions: str | None = None,
        include_external_mcp: bool = True,
        sandbox_mode_override: str | None = None,
    ) -> tuple[dict[str, object], str | None, str]:
        entry_path: RootCapabilityEntryPath = (
            "resume" if native_session_ref is not None else "initial"
        )
        if native_session_ref is None and workspace_binding is not None and not workspace_binding.location.cycle_ref:
            if not authorized_operation_ids:
                material_hint = ""
            elif (
                "human_interaction.read" in authorized_operation_ids
                and "research_memory.content.read" in authorized_operation_ids
            ):
                material_hint = (
                    'Use human_interaction.read(entry_kind="materials") and '
                    "research_memory.content.read for registered external inputs. "
                )
            elif (
                (provider_execution_binding or {}).get("runtime_contract") == "host-direct-v1"
                or any(op.startswith("research_workspace.materials.") for op in authorized_operation_ids)
            ):
                material_hint = (
                    "Inspect mounted host paths read-only or use granted workspace "
                    "material operations for registered external inputs. "
                )
            else:
                material_hint = ""
            if sandbox_mode_override == "read-only":
                prompt += (
                    "\n\nYour working directory is " + str(workspace_binding.directory)
                    + " (read-only). Inspect files read-only; do not modify or create files. "
                    + material_hint
                )
            else:
                prompt += (
                    "\n\nYour working directory is " + str(workspace_binding.directory)
                    + ". Use native tools for your work files and inbox. "
                    + material_hint
                    + "File presence does not admit a formal asset."
                )
        raw_schema = schema
        if native_session_ref is None and isinstance(raw_schema.get("oneOf"), list):
            prompt = (
                f"{prompt}\n\nProvider transport envelope: return exactly "
                f'{{"{_CODEX_ROOT_OUTPUT_KEY}": <domain output>}}. '
                "The nested value is the requested domain output; do not add "
                "any other root key."
            )
        if native_session_ref is None and _schema_contains_json_object_transport(raw_schema):
            prompt = (
                f"{prompt}\n\nProvider transport encoding: every schema field "
                "described as a canonical JSON object string must contain a "
                "compact JSON object with sorted keys, no duplicate keys, and "
                "no surrounding prose. The adapter decodes it before the "
                "frozen domain validator runs."
            )
        schema = _compile_codex_output_schema(raw_schema)
        transport_limits = self._provider_transport_limits
        _validate_provider_inputs(
            prompt,
            schema,
            transport_limits=transport_limits,
        )
        with ExitStack() as external_channels:
            external_mcp_access = None
            if (
                include_external_mcp
                and self._external_mcp is not None
                and execution_access_mode != "provided_only"
            ):
                directory = self._workspace / "provider-operations" / canonical_hash({"job_ref": job_ref}) / operation_name
                binding = None
                legacy = False
                if job_ref is not None and (directory / "invocation.json").exists():
                    try:
                        sealed = json.loads((directory / "invocation.json").read_text(encoding="utf-8"))
                        binding = sealed["payload"].get("external_mcp")
                        legacy = binding is None
                    except (OSError, ValueError, KeyError, TypeError) as error:
                        raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
                identity = canonical_json({"workspace": str(self._workspace.resolve()), "job_ref": job_ref,
                    "operation_name": operation_name, "call_ref": None if job_ref is not None else secrets.token_hex(16)})
                try:
                    snapshot = self._external_mcp.operation_snapshot(operation_identity=identity,
                        root_kind=self._root_agent_kind, task_prompt=prompt, binding=binding, legacy_empty=legacy)
                    if not legacy:
                        prior, ordered = self._prior_native_inputs(native_session_ref, run_ref=run_ref,
                            root_session_ref=workspace_binding.location.root_session_ref if workspace_binding else None)
                        prompt = compose_external_mcp_prompt(prompt, snapshot, resume=native_session_ref is not None,
                            previous_prompts=prior, ordered=ordered)
                        external_mcp_access = external_channels.enter_context(self._external_mcp.channel(snapshot, resident_token=mcp_token))
                except (ExternalMcpError, ExternalMcpClientError) as error:
                    raise IdeaSkillUnavailable(error.code) from error
            if job_ref is not None:
                operation_root = self._workspace / "provider-operations"
                directory = (
                    operation_root
                    / canonical_hash({"job_ref": job_ref})
                    / operation_name
                )
                result = self._invoke_durable(
                    execution_access_mode=execution_access_mode,
                    execution_write_root=execution_write_root,
                    directory=directory,
                    operation_name=operation_name,
                    job_ref=job_ref,
                    prompt=prompt,
                    schema=schema,
                    native_session_ref=native_session_ref,
                    mcp_url=mcp_url,
                    mcp_token=mcp_token,
                    mcp_scope_binding_hash=mcp_scope_binding_hash,
                    authorized_operation_ids=authorized_operation_ids,
                    sandbox_read_root=sandbox_read_root,
                    transport_limits=transport_limits,
                    workspace_binding=workspace_binding,
                    run_ref=run_ref,
                    guidance_binding=guidance_binding,
                    external_mcp_access=external_mcp_access,
                    invocation_runner=invocation_runner,
                    provider_execution_binding=provider_execution_binding,
                    operation_input=operation_input,
                    extra_runtime_conditions=extra_runtime_conditions,
                    sandbox_mode_override=sandbox_mode_override,
                )
            else:
                prompt = compose_runtime_prompt(
                    prompt, self._turn_conditions(invocation_runner, run_ref, workspace_binding,
                        native_session_ref=native_session_ref,
                        extra_runtime_conditions=extra_runtime_conditions)
                )
                _validate_provider_inputs(prompt, schema, transport_limits=transport_limits)
                model_ref = selected_stage_model(self._workspace, self._root_agent_kind, run_ref=run_ref, default=self._model_ref)
                pre_turn_diagnostics = self._root_capability_diagnostics(
                    model_ref=model_ref,
                    entry_path=entry_path,
                    authorized_operation_ids=authorized_operation_ids,
                    semantic_mcp_available=False,
                )
                with tempfile.TemporaryDirectory(
                    prefix="idea-provider-", dir=self._workspace
                ) as raw_directory:
                    invoked = self._invoke_once(
                        model_ref=model_ref,
                        run_ref=run_ref,
                        operation_name=operation_name,
                        execution_access_mode=execution_access_mode,
                        execution_write_root=execution_write_root,
                        directory=Path(raw_directory),
                        prompt=prompt,
                        schema=schema,
                        native_session_ref=native_session_ref,
                        job_ref=None,
                        stdout_path=None,
                        invocation_hash=None,
                        mcp_url=mcp_url,
                        mcp_token=mcp_token,
                        mcp_scope_binding_hash=mcp_scope_binding_hash,
                        sandbox_read_root=sandbox_read_root,
                        transport_limits=transport_limits,
                        workspace_binding=workspace_binding,
                        external_mcp_access=external_mcp_access,
                        invocation_runner=invocation_runner,
                        sandbox_mode_override=sandbox_mode_override,
                    )
                    result = (*invoked, pre_turn_diagnostics)
            if self._root_operation_diagnostic_recorder is not None:
                self._record_root_operation_diagnostics(
                    source_ref=(
                        job_ref
                        if job_ref is not None
                        else (
                            f"native-session:{result[1]}:prompt:"
                            + canonical_hash(prompt)
                        )
                    ),
                    phase=operation_name,
                    pre_turn=result[3],
                    stdout=result[2],
                    semantic_mcp_available=mcp_url is not None,
                )
            try:
                unwrapped = _unwrap_codex_root_output(result[0], raw_schema)
                decoded = _decode_codex_provider_output(unwrapped, raw_schema)
            except IdeaSkillUnavailable as error:
                if error.code != "codex_json_object_transport_invalid":
                    raise
                # Make the stage's existing top-level shape check fail so its
                # stage-specific sealed terminal contract remains authoritative.
                decoded = {_CODEX_TRANSPORT_DECODE_FAILURE_KEY: error.code}
                if error.diagnostic:
                    decoded[_CODEX_TRANSPORT_DECODE_DIAGNOSTIC_KEY] = error.diagnostic
                if error.detail_path:
                    decoded[_CODEX_TRANSPORT_DECODE_PATH_KEY] = error.detail_path
            return decoded, result[1], result[2]

    def _invoke_durable(
        self,
        *,
        directory: Path,
        operation_name: str,
        job_ref: str,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        mcp_url: str | None,
        mcp_token: str | None,
        mcp_scope_binding_hash: str | None,
        authorized_operation_ids: tuple[str, ...],
        sandbox_read_root: Path | None,
        transport_limits: ProviderTransportLimits,
        run_ref: str | None = None,
        workspace_binding: WorkspaceBinding | None = None,
        guidance_binding: FrozenGuidanceBinding | None = None,
        external_mcp_access: ExternalMcpAccess | None = None,
        invocation_runner: object | None = None,
        provider_execution_binding: dict[str, object] | None = None,
        operation_input: dict[str, object] | None = None,
        execution_access_mode: str | None = None,
        execution_write_root: Path | None = None,
        extra_runtime_conditions: str | None = None,
        sandbox_mode_override: str | None = None,
    ) -> tuple[dict[str, object], str | None, str, dict[str, object]]:
        runner = self._runner if invocation_runner is None else invocation_runner
        directory.mkdir(parents=True, exist_ok=True)
        invocation_path = directory / "invocation.json"
        delivered_scope: dict[str, object] | None = None
        if invocation_path.exists():
            try:
                persisted_prompt = _read_spool_text(
                    directory / "prompt.txt", transport_limits.prompt_max_bytes
                )
                _key_path, key = self._transport_key()
                previous = _read_sealed_operation_invocation(invocation_path, key=key)
                model_ref = previous.get("model_ref")
                if not isinstance(model_ref, str) or not model_ref:
                    raise IdeaSkillUnavailable("codex_operation_spool_invalid")
                prompt_hash = previous.get("prompt_hash")
                if (
                    not isinstance(prompt_hash, str)
                    or len(prompt_hash) != 64
                    or any(character not in "0123456789abcdef" for character in prompt_hash)
                ):
                    raise IdeaSkillUnavailable("codex_operation_identity_conflict")
                if prompt_hash != canonical_hash(persisted_prompt):
                    raise IdeaSkillUnavailable("codex_operation_spool_invalid")
                _conditions, original_prompt = split_runtime_prompt(persisted_prompt)
            except (OSError, UnicodeDecodeError, ValueError, ProviderSupervisorError) as error:
                raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
            if original_prompt != prompt:
                # Rendering is not the business recovery authority. A repeated
                # exact operation reconciles its sealed original input and view.
                try:
                    business_text = _read_spool_text(directory / "business-input.json", transport_limits.prompt_max_bytes)
                    business = json.loads(business_text)
                    if (operation_input is None or not isinstance(business, dict)
                            or canonical_json(business) != business_text
                            or canonical_hash(business) != canonical_hash(operation_input)
                            or previous.get("operation_input_hash") != canonical_hash(operation_input)):
                        raise IdeaSkillUnavailable("codex_operation_spool_invalid")
                except (OSError, ValueError, ProviderSupervisorError) as error:
                    raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
            # The signed invocation below still verifies the entire stored
            # prompt and every operation binding before this input is used.
            prompt = persisted_prompt
        else:
            model_ref = selected_stage_model(self._workspace, self._root_agent_kind, run_ref=run_ref, default=self._model_ref)
            turn_conditions, delivered_scope = self._turn_conditions_and_scope(
                invocation_runner,
                run_ref,
                workspace_binding,
                native_session_ref=native_session_ref,
                exclude_directory=directory,
                extra_runtime_conditions=extra_runtime_conditions,
            )
            prompt = compose_runtime_prompt(prompt, turn_conditions)
        _validate_provider_inputs(prompt, schema, transport_limits=transport_limits)
        capability_profile = root_capability_profile(self._root_agent_kind, model_ref)
        entry_path: RootCapabilityEntryPath = (
            "resume" if native_session_ref is not None else "initial"
        )
        diagnostics_for_projection = self._root_capability_diagnostics(
            model_ref=model_ref,
            entry_path=entry_path,
            authorized_operation_ids=authorized_operation_ids,
            semantic_mcp_available=False,
        )
        invocation_base = {
            "schema_ref": _CODEX_PROVIDER_OPERATION_SCHEMA,
            "job_ref": job_ref,
            "operation_name": operation_name,
            "workspace_binding": None if workspace_binding is None else workspace_binding.seal(),
            "working_directory": str(workspace_binding.directory if workspace_binding else self._agent_workspace.resolve()),
            "prompt_hash": canonical_hash(prompt),
            "output_schema_hash": canonical_hash(schema),
            "native_session_ref": native_session_ref,
            "model_ref": model_ref,
            "root_capability_profile": capability_profile.as_dict(),
            "root_capability_profile_hash": capability_profile.digest,
            "mcp_url": mcp_url,
            "mcp_scope_binding_hash": mcp_scope_binding_hash,
            **({} if provider_execution_binding is None else {"provider_execution_binding": provider_execution_binding}),
            **({} if execution_access_mode is None else {"execution_access_mode": execution_access_mode}),
            **({} if execution_write_root is None else {"execution_write_root": str(execution_write_root)}),
            **({} if sandbox_mode_override is None else {"sandbox_mode_override": sandbox_mode_override}),
            **({} if external_mcp_access is None else {"external_mcp": external_mcp_access.binding()}),
            **({} if guidance_binding is None else {"guidance_binding": guidance_binding.as_dict()}),
            **({} if operation_input is None else {"operation_input_hash": canonical_hash(operation_input)}),
            **transport_limits.as_dict(),
        }
        current_transport_mode = (
            "durable_supervisor"
            if callable(getattr(runner, "run_durable_job", None))
            else "unreconciled_runner"
        )
        invocation = {
            **invocation_base,
            "transport_mode": current_transport_mode,
        }
        _key_path, transport_key = self._transport_key()
        invocation_json = _sealed_operation_invocation(invocation, transport_key)
        invocation_hash = canonical_hash(invocation)
        if not invocation_path.exists() and any(directory.iterdir()):
            raise IdeaSkillUnavailable("codex_operation_spool_invalid")
        created = _write_exclusive(invocation_path, invocation_json)
        if created and delivered_scope is not None:
            _write_durable(
                directory / PENDING_DELIVERED_SCOPE_FILENAME,
                canonical_json(delivered_scope),
            )
        if created and operation_input is not None:
            _ensure_durable_text(directory / "business-input.json", canonical_json(operation_input))
        if not created:
            persisted_invocation = _read_operation_invocation(
                invocation_path,
                key=transport_key,
                expected_base=invocation_base,
            )
            if operation_input is not None:
                _ensure_durable_text(directory / "business-input.json", canonical_json(operation_input))
            persisted_transport_mode = cast(
                str, persisted_invocation["transport_mode"]
            )
            invocation = persisted_invocation
            transport_limits = _operation_transport_limits(
                persisted_invocation
            )
            _validate_provider_inputs(
                prompt,
                schema,
                transport_limits=transport_limits,
            )
            invocation_hash = canonical_hash(persisted_invocation)
            provider_started = directory / "provider-started.json"
            effect_files = (
                directory / "stdout.jsonl",
                directory / "last-message.json",
                directory / ".last-message.supervisor.tmp",
                directory / "supervisor-exit.json",
                directory / "exit.json",
                directory / "completed.json",
            )
            if provider_started.exists() or any(
                path.exists() for path in effect_files
            ):
                try:
                    completed = _read_completed_operation(
                        directory,
                        invocation_hash=invocation_hash,
                        native_session_ref=native_session_ref,
                        transport_limits=transport_limits,
                    )
                    if not isinstance(diagnostics_for_projection, dict):
                        raise IdeaSkillUnavailable(
                            "codex_operation_spool_invalid"
                        )
                    return (*completed, diagnostics_for_projection)
                except IdeaSkillUnavailable as error:
                    if error.code in _SEALED_TRANSPORT_CONTRACT_FAILURES:
                        raise self._sealed_transport_contract_failure(
                            directory=directory,
                            job_ref=job_ref,
                            operation_name=operation_name,
                            native_session_ref=native_session_ref,
                        ) from error
                    raise
            if persisted_transport_mode != "durable_supervisor":
                raise IdeaSkillUnavailable(
                    "codex_operation_reconciliation_pending"
                )

        _ensure_durable_text(directory / "prompt.txt", prompt)
        try:
            result = self._invoke_once(
                model_ref=model_ref,
                run_ref=run_ref,
                operation_name=operation_name,
                execution_access_mode=execution_access_mode,
                execution_write_root=execution_write_root,
                directory=directory,
                prompt=prompt,
                schema=schema,
                native_session_ref=native_session_ref,
                job_ref=job_ref,
                stdout_path=directory / "stdout.jsonl",
                invocation_hash=invocation_hash,
                mcp_url=mcp_url,
                mcp_token=mcp_token,
                mcp_scope_binding_hash=mcp_scope_binding_hash,
                sandbox_read_root=sandbox_read_root,
                transport_limits=transport_limits,
                workspace_binding=workspace_binding,
                external_mcp_access=external_mcp_access,
                invocation_runner=invocation_runner,
                sandbox_mode_override=sandbox_mode_override,
            )
        except IdeaSkillUnavailable as error:
            if error.code in _SEALED_TRANSPORT_CONTRACT_FAILURES:
                raise self._sealed_transport_contract_failure(
                    directory=directory,
                    job_ref=job_ref,
                    operation_name=operation_name,
                    native_session_ref=native_session_ref,
                ) from error
            if error.code == "codex_cli_unavailable":
                # Popen never occurred, so retrying this prepared operation is safe.
                _remove_operation_spool(directory)
            raise
        _write_completed_operation(
            directory,
            invocation_hash=invocation_hash,
            decoded=result[0],
            native_session_ref=result[1],
            transport_limits=transport_limits,
            delivered_scope=delivered_scope,
        )
        if not isinstance(diagnostics_for_projection, dict):
            raise IdeaSkillUnavailable("codex_operation_spool_invalid")
        return (*result, diagnostics_for_projection)

    def _reasoning_preset_config(self, model_ref: str) -> str:
        return codex_root_reasoning_preset_config(model_ref, workspace=self._workspace)

    def _invoke_once(
        self,
        *,
        model_ref: str,
        run_ref: str | None = None,
        operation_name: str = "primary",
        directory: Path,
        prompt: str,
        schema: dict[str, object],
        native_session_ref: str | None,
        job_ref: str | None,
        stdout_path: Path | None,
        invocation_hash: str | None,
        transport_limits: ProviderTransportLimits,
        mcp_url: str | None = None,
        mcp_token: str | None = None,
        mcp_scope_binding_hash: str | None = None,
        sandbox_read_root: Path | None = None,
        workspace_binding: WorkspaceBinding | None = None,
        external_mcp_access: ExternalMcpAccess | None = None,
        invocation_runner: object | None = None,
        execution_access_mode: str | None = None,
        execution_write_root: Path | None = None,
        sandbox_mode_override: str | None = None,
    ) -> tuple[dict[str, object], str | None, str]:
        runner = self._runner if invocation_runner is None else invocation_runner
        working_directory = workspace_binding.directory if workspace_binding else self._agent_workspace.resolve()
        mcp_values = (mcp_url, mcp_token, mcp_scope_binding_hash)
        if any(value is not None for value in mcp_values) and (
            any(not isinstance(value, str) or not value for value in mcp_values)
            or len(cast(str, mcp_scope_binding_hash)) != 64
        ):
            raise IdeaSkillUnavailable("semantic_mcp_invocation_invalid")
        semantic_mcp_enabled = all(value is not None for value in mcp_values)
        directory.mkdir(parents=True, exist_ok=True)
        schema_path = directory / "output-schema.json"
        result_path = directory / "last-message.json"
        schema_json = canonical_json(schema)
        if schema_path.exists():
            if schema_path.read_text(encoding="utf-8") != schema_json:
                raise IdeaSkillUnavailable("codex_operation_identity_conflict")
        else:
            _write_durable(schema_path, schema_json)
        # The authenticated effect channel is owned by the current operation
        # tree. Root reconnects and native children share it.
        capability_profile = root_capability_profile(self._root_agent_kind, model_ref)
        argv = [
            self._executable,
            "exec",
            *capability_profile.codex_arguments(output_language=read_output_language(self._workspace)),
            "--skip-git-repo-check",
            "--strict-config",
            "--config",
            "mcp_servers={}",
            *(external_mcp_access.codex_arguments() if external_mcp_access is not None else ()),
            *(
                (
                    "--config",
                    f'mcp_servers.meta_research.url="{mcp_url}"',
                    "--config",
                    (
                        "mcp_servers.meta_research.bearer_token_env_var="
                        f'"{_SEMANTIC_MCP_TOKEN_ENV}"'
                    ),
                    "--config",
                    "mcp_servers.meta_research.required=true",
                    "--config",
                    (
                        "mcp_servers.meta_research."
                        'default_tools_approval_mode="approve"'
                    ),
                )
                if semantic_mcp_enabled
                else ()
            ),
            "--config",
            'approval_policy="never"',
            "--config",
            self._reasoning_preset_config(model_ref),
            "--config",
            CODEX_REASONING_SUMMARY_CONFIG,
            *codex_service_tier_arguments(self._workspace),
            *(
                value
                for feature in _DISABLED_CODEX_FEATURES
                for value in ("--disable", feature)
            ),
            *self._sandbox_arguments(
                sandbox_read_root,
                working_directory=working_directory,
                sandbox_mode_override=sandbox_mode_override,
            ),
            "--model",
            model_ref,
            "--cd",
            str(working_directory),
            "--json",
            "--output-schema",
            str(schema_path),
            "--output-last-message",
            str(result_path),
        ]
        if execution_access_mode == "provided_only":
            from meta_research.root_capabilities import provided_only_cli_arguments
            argv = provided_only_cli_arguments(argv, writable_root=execution_write_root or working_directory,
                                               resident_mcp=semantic_mcp_enabled)
        if native_session_ref is None:
            argv.append("-")
        else:
            argv.extend(["resume", native_session_ref, "-"])
        try:
            if isinstance(runner, _CancellableProcessRunner) and shutil.which(self._executable) is None:
                raise IdeaSkillUnavailable("codex_cli_unavailable")
            try:
                argv = live_native_argv(
                    argv,
                    directory,
                    enabled=isinstance(runner, _CancellableProcessRunner),
                    force_transport=self._root_agent_kind in {"acquisition", "companion"},
                    passthrough_exec=(
                        self._root_agent_kind == "companion"
                        or (
                            self._root_agent_kind == "acquisition"
                            and execution_access_mode == "provided_only"
                        )
                    ),
                )
            except (OSError, ValueError, KeyError, TypeError, ProviderSupervisorError) as error:
                raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
            environment = (
                {
                    _SEMANTIC_MCP_TOKEN_ENV: cast(str, mcp_token),
                    "NO_PROXY": _loopback_no_proxy(),
                    "no_proxy": _loopback_no_proxy(),
                }
                if semantic_mcp_enabled
                else None
            )
            if workspace_binding is not None:
                environment = {**(environment or {}), "META_RESEARCH_PROVIDER_CWD": str(working_directory)}
            if external_mcp_access is not None:
                environment = {**(environment or {}), **external_mcp_access.environment()}
            if job_ref is None:
                completed = (
                    runner(
                        argv,
                        prompt,
                        self._timeout_seconds,
                        environment,
                    )
                    if environment is not None
                    else runner(argv, prompt, self._timeout_seconds)
                )
            else:
                run_job = getattr(runner, "run_job", None)
                if not callable(run_job):
                    raise IdeaSkillUnavailable("codex_job_control_unavailable")
                durable_job = getattr(runner, "run_durable_job", None)
                supervised = False
                if callable(durable_job) and stdout_path is not None:
                    if invocation_hash is None:
                        raise IdeaSkillUnavailable(
                            "codex_operation_identity_missing"
                        )
                    _key_path, transport_key = self._transport_key()
                    supervisor_request_path = directory / "supervisor-request.json"
                    try:
                        supervisor_payload: dict[str, object] = {
                            "schema_ref": CODEX_SUPERVISOR_REQUEST_SCHEMA_V2,
                            "invocation_hash": invocation_hash,
                            "working_directory": str(working_directory),
                            "argv": argv,
                            "timeout_seconds": self._timeout_seconds,
                            "stream_max_bytes": (
                                transport_limits.stream_max_bytes
                            ),
                            "result_max_bytes": (
                                transport_limits.result_max_bytes
                            ),
                            "prompt_path": str(directory / "prompt.txt"),
                            "schema_path": str(schema_path),
                            "stdout_path": str(stdout_path),
                            "result_path": str(result_path),
                            "lock_path": str(directory / "supervisor.lock"),
                            "ready_path": str(
                                directory / "supervisor-ready.json"
                            ),
                            "started_path": str(
                                directory / "provider-started.json"
                            ),
                            "receipt_path": str(
                                directory / "supervisor-exit.json"
                            ),
                            "stop_path": str(
                                directory / "supervisor-stop.json"
                            ),
                        }
                        supervisor_payload["prompt_max_bytes"] = (
                            transport_limits.prompt_max_bytes
                        )
                        supervisor_payload["operation_scope"] = _provider_operation_scope(
                            run_ref=run_ref,
                            workspace_binding=workspace_binding,
                            job_ref=job_ref,
                            operation_name=operation_name,
                            root_kind=self._root_agent_kind,
                            model_ref=model_ref,
                        )
                        write_supervisor_request(
                            supervisor_request_path,
                            supervisor_payload,
                            transport_key,
                        )
                    except (OSError, ProviderSupervisorError) as error:
                        raise IdeaSkillUnavailable(
                            "codex_operation_spool_unavailable"
                        ) from error
                    durable_arguments: list[object] = [
                        job_ref,
                        argv,
                        prompt,
                        self._timeout_seconds,
                        stdout_path,
                        directory / "pid.json",
                        supervisor_request_path,
                    ]
                    if environment is not None:
                        durable_arguments.append(environment)
                    if isinstance(runner, _CancellableProcessRunner):
                        completed = durable_job(
                            *durable_arguments,
                            stdout_max_bytes=transport_limits.stream_max_bytes,
                        )
                    else:
                        # Third-party/test runners predate the optional runner
                        # read limit.  Their signed supervisor request still
                        # carries and enforces the immutable transport limits.
                        completed = durable_job(*durable_arguments)
                    supervised = True
                else:
                    streaming_job = getattr(runner, "run_streaming_job", None)
                    if callable(streaming_job) and stdout_path is not None:
                        # Host-owned live spool, with the existing local signed
                        # exit receipt. This runner does not claim durability
                        # across daemon loss or a supervisor-owned outcome.
                        completed = streaming_job(
                            job_ref, argv, prompt, self._timeout_seconds,
                            stdout_path, environment,
                            stdout_max_bytes=transport_limits.stream_max_bytes,
                        )
                    else:
                        completed = (
                            run_job(
                                job_ref,
                                argv,
                                prompt,
                                self._timeout_seconds,
                                environment,
                            )
                            if environment is not None
                            else run_job(job_ref, argv, prompt, self._timeout_seconds)
                        )
        except _ProcessStopped as error:
            raise IdeaSkillUnavailable("codex_cli_stopped") from error
        except FileNotFoundError as error:
            raise IdeaSkillUnavailable("codex_cli_unavailable") from error
        except subprocess.TimeoutExpired as error:
            raise IdeaSkillUnavailable("codex_cli_timeout") from error
        except OSError as error:
            raise IdeaSkillUnavailable("codex_cli_io_unavailable") from error
        failed_native_session_ref = _recover_failed_native_session(
            completed.stdout,
            expected=native_session_ref,
        )
        if _text_exceeds_limit(
            completed.stdout, transport_limits.stream_max_bytes
        ) or _text_exceeds_limit(
            completed.stderr, transport_limits.stream_max_bytes
        ):
            raise IdeaSkillUnavailable(
                "codex_output_too_large",
                native_session_ref=failed_native_session_ref,
            )
        if stdout_path is not None and not stdout_path.exists():
            _write_durable(stdout_path, completed.stdout)
        effective_returncode = completed.returncode
        try:
            if invocation_hash is not None:
                if not supervised:
                    _write_local_exit_receipt(
                        directory,
                        invocation_hash=invocation_hash,
                        returncode=completed.returncode,
                        input_bytes=len(prompt.encode("utf-8")),
                        process_tree=getattr(completed, "process_tree", None),
                        codex_home=(
                            Path(str(environment["CODEX_HOME"]))
                            if isinstance(environment, dict) and isinstance(environment.get("CODEX_HOME"), str)
                            else Path(str(getattr(runner, "_protected_environment", {})["CODEX_HOME"]))
                            if isinstance(getattr(runner, "_protected_environment", {}), dict)
                            and isinstance(getattr(runner, "_protected_environment", {}).get("CODEX_HOME"), str)
                            else None
                        ),
                        operation_scope=_provider_operation_scope(
                            run_ref=run_ref,
                            workspace_binding=workspace_binding,
                            job_ref=job_ref,
                            operation_name=operation_name,
                            root_kind=self._root_agent_kind,
                            model_ref=model_ref,
                        ),
                    )
                exit_marker = _write_exit_marker(
                    directory,
                    invocation_hash=invocation_hash,
                )
                effective_returncode = cast(int, exit_marker["returncode"])
                if effective_returncode == 75 and (directory / "native-turn-start.json").is_file():
                    from meta_research.native_codex_bridge import extract_native_error_classification

                    raise IdeaSkillUnavailable(
                        "codex_operation_reconciliation_pending",
                        upstream_classification=extract_native_error_classification(completed.stdout),
                    )
                native_failure = _provider_native_session_unavailable(directory, exit_marker, native_session_ref)
                if native_failure is not None:
                    raise native_failure
                if (effective_returncode == 1
                        and exit_marker.get("termination_reason") == "completed"
                        and (directory / "native-turn-start.json").is_file()):
                    # The wrapper exit is not a native outcome. Read only the
                    # signed original turn, retaining its actual native identity
                    # and terminal proof (or leaving an unresolved turn pending).
                    return _read_completed_operation(directory, invocation_hash=invocation_hash,
                        native_session_ref=native_session_ref, transport_limits=transport_limits)
                hard_ceiling = _provider_hard_ceiling_error(exit_marker)
                if hard_ceiling is not None:
                    raise hard_ceiling
        except IdeaSkillUnavailable as error:
            raise _with_failed_native_session(
                error,
                native_session_ref=failed_native_session_ref,
            ) from error
        if effective_returncode != 0:
            from meta_research.error_contract import PROVIDER_INSUFFICIENT_BALANCE
            from meta_research.harness_adapters import (
                _codex_turn_insufficient_balance,
                _looks_like_auth_failure,
                _parse_jsonl,
                _stream_has_auth_failure,
            )
            from meta_research.native_codex_bridge import extract_native_error_classification

            events = _parse_jsonl(completed.stdout)
            # Check structured JSONL events first before isolated legacy stderr heuristic.
            if _codex_turn_insufficient_balance(events):
                failure_code = PROVIDER_INSUFFICIENT_BALANCE
            elif _stream_has_auth_failure(completed.stdout) or _looks_like_auth_failure(
                completed.stderr
            ):
                failure_code = "provider_auth_revoked"
            else:
                failure_code = "codex_cli_failed"
            raise IdeaSkillUnavailable(
                failure_code,
                native_session_ref=failed_native_session_ref,
                upstream_classification=extract_native_error_classification(events),
            )
        try:
            decoded = json.loads(
                _read_idea_result(
                    result_path,
                    result_max_bytes=transport_limits.result_max_bytes,
                ),
                parse_constant=_reject_non_finite_json_constant,
            )
        except IdeaSkillUnavailable as error:
            raise _with_failed_native_session(
                error,
                native_session_ref=failed_native_session_ref,
            ) from error
        except (
            OSError,
            UnicodeDecodeError,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            raise IdeaSkillUnavailable(
                "codex_output_invalid",
                native_session_ref=failed_native_session_ref,
            ) from error
        if not isinstance(decoded, dict):
            raise IdeaSkillUnavailable(
                "codex_output_invalid",
                native_session_ref=failed_native_session_ref,
            )
        return (
            cast(dict[str, object], decoded),
            _verified_native_session(
                completed.stdout,
                expected=native_session_ref,
            ),
            completed.stdout,
        )


def _sealed_operation_invocation(
    invocation: dict[str, object], key: bytes
) -> str:
    payload = canonical_json(invocation)
    return canonical_json(
        {
            "payload": invocation,
            "seal": hmac.new(
                key,
                payload.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest(),
        }
    )


def _operation_workspace_fields(invocation: dict[str, object]) -> set[str]:
    fields = {"workspace_binding", "working_directory"}
    if not fields.intersection(invocation):
        return set()
    directory = invocation.get("working_directory")
    binding = invocation.get("workspace_binding")
    if (not isinstance(directory, str) or not Path(directory).is_absolute()
        or binding is not None and (not isinstance(binding, dict)
            or binding.get("working_directory") != directory)):
        raise IdeaSkillUnavailable("codex_operation_spool_invalid")
    return fields


def _provider_operation_scope(
    *, run_ref: str | None, workspace_binding: WorkspaceBinding | None,
    job_ref: str | None, operation_name: str, root_kind: str,
    model_ref: str,
) -> dict[str, object]:
    scope: dict[str, object] = {
        "operation_name": operation_name,
        "root_kind": root_kind,
        "model_ref": model_ref,
    }
    if isinstance(job_ref, str) and job_ref:
        scope["job_ref"] = job_ref
        scope["operation_ref"] = job_ref
    if isinstance(run_ref, str) and run_ref:
        scope["run_ref"] = run_ref
    if workspace_binding is not None:
        location = workspace_binding.location
        for key in (
            "workspace_ref", "root_session_ref", "work_ref", "quest_ref",
            "cycle_ref", "request_ref", "target_ref",
        ):
            value = getattr(location, key, None)
            if isinstance(value, str) and value:
                scope[key] = value
    return scope


def _loopback_no_proxy() -> str:
    configured = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    values = [item.strip() for item in configured.split(",") if item.strip()]
    for loopback in ("127.0.0.1", "localhost", "::1"):
        if loopback not in values:
            values.append(loopback)
    return ",".join(values)


def _validate_provider_inputs(
    prompt: str,
    schema: dict[str, object],
    *,
    transport_limits: ProviderTransportLimits,
) -> None:
    _validate_codex_output_schema_dialect(schema)
    if len(prompt.encode("utf-8")) > transport_limits.prompt_max_bytes:
        raise IdeaSkillUnavailable("codex_prompt_too_large")
    if (
        len(canonical_json(schema).encode("utf-8"))
        > transport_limits.result_max_bytes
    ):
        raise IdeaSkillUnavailable("codex_output_schema_too_large")


def _ensure_durable_text(path: Path, value: str) -> None:
    if _write_exclusive(path, value):
        return
    try:
        persisted = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise IdeaSkillUnavailable("codex_operation_spool_invalid") from error
    if persisted != value:
        raise IdeaSkillUnavailable("codex_operation_identity_conflict")


def _remove_operation_spool(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)


def _codex_harness_manifest(
    executable: str,
) -> tuple[str, tuple[str, ...]]:
    resolved = shutil.which(executable)
    if resolved is None:
        raise IdeaSkillUnavailable("codex_cli_unavailable")
    entry = Path(resolved).resolve()
    try:
        artifacts = _discover_harness_artifacts(entry)
    except OSError as error:
        raise IdeaSkillUnavailable("codex_cli_identity_unavailable") from error
    manifest = {
        str(path): _file_sha256(path)
        for path in sorted(artifacts, key=lambda item: str(item))
    }
    manifest_hash = canonical_hash(manifest)
    return (
        "codex-cli/exec-json-schema/v1;"
        f"entry={entry};identity=artifact-manifest;"
        f"artifact_manifest_sha256={manifest_hash}",
        tuple(
            f"harness-artifact:{path}@sha256:{digest}"
            for path, digest in manifest.items()
        ),
    )


def _discover_harness_artifacts(entry: Path) -> set[Path]:
    pending = [entry]
    artifacts: set[Path] = set()
    while pending:
        path = pending.pop().resolve()
        if path in artifacts or not path.is_file():
            continue
        artifacts.add(path)
        try:
            raw = resource_bytes(path) if path.stat().st_size <= 2_000_000 else b""
        except OSError as error:
            raise IdeaSkillUnavailable("codex_cli_identity_unavailable") from error
        if not raw or b"\0" in raw:
            continue
        text = raw.decode("utf-8", errors="ignore")
        first_line = text.splitlines()[0] if text.splitlines() else ""
        if first_line.startswith("#!"):
            try:
                shebang = shlex.split(first_line[2:].strip())
            except ValueError:
                shebang = []
            if shebang:
                interpreter = shebang[0]
                if Path(interpreter).name == "env" and len(shebang) > 1:
                    interpreter = shebang[1]
                resolved_interpreter = shutil.which(interpreter)
                if resolved_interpreter is not None:
                    pending.append(Path(resolved_interpreter))
        for line in text.splitlines():
            if not re.match(r"^\s*exec(?:\s|$)", line):
                continue
            try:
                tokens = shlex.split(line.strip())
            except ValueError:
                continue
            for token in tokens[1:]:
                candidate = Path(token)
                if candidate.is_absolute() and candidate.is_file():
                    pending.append(candidate)
                elif "/" not in token:
                    resolved_token = shutil.which(token)
                    if resolved_token is not None:
                        pending.append(Path(resolved_token))
        if path.name == "codex.js":
            native = _codex_native_binary(path)
            if native is not None:
                pending.append(native)
    return artifacts


def _codex_native_binary(entrypoint: Path) -> Path | None:
    node_modules = next(
        (parent for parent in entrypoint.parents if parent.name == "node_modules"),
        None,
    )
    if node_modules is None:
        return None
    machine = platform.machine().lower()
    if sys.platform.startswith("linux") and machine in {"x86_64", "amd64"}:
        package_name = "codex-linux-x64"
        target = "x86_64-unknown-linux-musl"
    elif sys.platform.startswith("linux") and machine in {"aarch64", "arm64"}:
        package_name = "codex-linux-arm64"
        target = "aarch64-unknown-linux-musl"
    elif sys.platform == "darwin" and machine in {"x86_64", "amd64"}:
        package_name = "codex-darwin-x64"
        target = "x86_64-apple-darwin"
    elif sys.platform == "darwin" and machine in {"aarch64", "arm64"}:
        package_name = "codex-darwin-arm64"
        target = "aarch64-apple-darwin"
    else:
        return None
    candidate = (
        node_modules
        / "@openai"
        / package_name
        / "vendor"
        / target
        / "bin"
        / "codex"
    )
    return candidate if candidate.is_file() else None


def _file_sha256(path: Path) -> str:
    try:
        return resource_sha256(path)
    except OSError as error:
        raise IdeaSkillUnavailable("codex_cli_identity_unavailable") from error


def _shared_codex_adapter_source_hash() -> str:
    """Hash the shared compiler/transport seam inherited by stage adapters."""

    return canonical_hash({name: _file_sha256(Path(__file__).with_name(name)) for name in (
        "idea_skill.py", "sealed_provider_operations.py", "root_workspace.py", "root_resident_mcp.py",
        "provider_supervisor.py", "quest_drafting.py", "resource_preparation.py",
        "context_presentation.py", "cycle_position.py", "native_guidance.py", "native_codex_bridge.py")})


@prepared_resource
def _idea_skill_resources() -> dict[str, str]:
    package = files("meta_research.skills.idea_stage")
    resources = (
        ("SKILL.md", package / "SKILL.md"),
        ("references/io-contract.md", package / "references" / "io-contract.md"),
        ("references/contract.md", package / "references" / "contract.md"),
    )
    try:
        prepare_cycle_role_resources()
        return {
            **shared_reference_resources(),
            **{
                name: cycle_role_skill_text("idea") if name == "SKILL.md" else resource.read_text(encoding="utf-8")
                for name, resource in resources
            },
        }
    except (OSError, UnicodeError, ModuleNotFoundError) as error:
        raise IdeaSkillUnavailable("idea_skill_resource_unavailable") from error


def _idea_skill_instructions(*, binding_identity_root: str | None = None) -> str:
    return cycle_role_instructions("idea", binding_identity_root=binding_identity_root)


def _outcome_schema(question_ref: str = "", context_pack_ref: str = "") -> dict[str, object]:
    del question_ref, context_pack_ref
    candidate = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "key": {"type": "string", "minLength": 1},
            "direction": {"type": "string", "minLength": 1},
            "rationale": {"type": "string", "minLength": 1},
            "unknowns": {"type": "string"},
            "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1}},
        },
        "required": ["key", "direction", "rationale", "unknowns", "evidence_refs"],
    }
    no_viable = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string", "minLength": 1},
            "considered": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "approach": {"type": "string", "minLength": 1},
                        "why_unviable": {"type": "string", "minLength": 1},
                    },
                    "required": ["approach", "why_unviable"],
                },
            },
            "overturn_conditions": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string", "minLength": 1},
            },
            "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1}},
        },
        "required": ["summary", "considered", "overturn_conditions", "evidence_refs"],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "kind": {"type": "string", "enum": ["IdeaSet", "NoViableCandidate"]},
            "candidates": {
                "anyOf": [
                    {"type": "null"},
                    {"type": "array", "minItems": 1, "items": candidate},
                ]
            },
            "recommendation": {
                "anyOf": [
                    {"type": "null"},
                    {"type": "string", "minLength": 1},
                ]
            },
            "no_viable": {
                "anyOf": [
                    {"type": "null"},
                    no_viable,
                ]
            },
            "notes": {"type": "string"},
        },
        "required": ["kind", "candidates", "recommendation", "no_viable", "notes"],
    }


def _outcome_envelope_schema(
    question_ref: str, context_pack_ref: str
) -> dict[str, object]:
    return _outcome_schema(question_ref, context_pack_ref)
