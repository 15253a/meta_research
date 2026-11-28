"""Research-purpose labels over registered operations, never an authority source."""
from __future__ import annotations

import re

_SUMMARY_MAX_CHARS = 160
_COMPANION_LEAD_RE = re.compile(r"^(?:Companion\s+may\b[^.。]*[.。]\s*)+")
_COMPANION_CLAUSE_RE = re.compile(r"\s*Companion\s+may\b[^.。]*[.。]?")
_SENTENCE_SPLIT_RE = re.compile(r"(?:\.(?=\s|$)|[。；]|;\s)")

PURPOSES = {
    "RG": "Find research history, relationships and exact readers through six research views.",
    "RM": "Read exact retained content and versions; preserve materials and manage their lifecycle.",
    "WF": "Observe work and handoffs, submit authorized work, reconcile unknown outcomes and resume the original root.",
    "HC": "Current requests, replies and formal guidance/feedback; history is also reachable through RG Human Interact.",
    "Tools": "Find available operations and read their exact contracts.",
    "Other": "Other currently registered and authorized capabilities.",
}


def purpose_paths(name: str, owner: str, access_mode: str) -> tuple[tuple[str, str], ...]:
    """Presentation inferred from the operation identity in the live registration.

    One operation may have several useful routes; every route keeps its identity.
    Unknown registrations remain discoverable without adding another allowlist.
    """
    paths = _primary_paths(name, owner)
    if access_mode == "reconcile":
        return (*paths, ("WF", "Unknown outcomes and recovery"))
    return paths


def _primary_paths(name: str, owner: str) -> tuple[tuple[str, str], ...]:
    if name.startswith("tools."):
        return (("Tools", "Contracts"),)
    if name == "advancement_engine.research_time.read":
        return (("WF", "Research time and work planning"), ("HC", "Research time extensions"))
    if name.startswith(("human_request.", "human_guidance.", "human_collaboration.", "human_interaction.")):
        if name == "human_interaction.read":
            return (("HC", "Requests and replies"), ("RG", "Human Interact"))
        paths = [("HC", "Requests and replies" if name.startswith("human_request.") else "Guidance and feedback")]
        if name in {
            "human_request.read",
            "human_request.responses.page",
            "human_collaboration.inputs.page",
            "human_collaboration.guidance.page",
            "human_collaboration.guidance.treatments.page",
        }:
            paths.append(("RG", "Human Interact"))
        return tuple(paths)
    for prefix, topic in (("research_graph.datasets.", "Dataset"),
                          ("research_graph.environments.", "Environment"),
                          ("research_graph.baselines.", "Baseline"),
                          ("research_graph.literature.", "Literature")):
        if name.startswith(prefix):
            return (("RG", topic),)
    if name.startswith("research_graph."):
        topic = "Baseline" if name.startswith(("research_graph.target_formal_results.", "research_graph.formal_results.", "research_graph.artifact_roles.")) else "Question"
        paths = [("RG", topic)]
        if name.startswith(("research_graph.quest_goal.", "research_graph.target_launch_request.")):
            paths.append(("WF", "Research control"))
        return tuple(paths)
    if name.startswith("research_memory."):
        topic = "Custody and lifecycle" if name.startswith(("research_memory.assets.", "research_memory.implementation_content.accept")) else "Exact content and versions"
        return (("RM", topic),)
    if name.startswith("research_workspace.materials."):
        return (("RM", "Material delivery"),)
    if owner in {"agent_runtime", "advancement_engine"} or name.startswith(("agent_runtime.", "advancement_engine.")):
        return (("WF", "Operations and handoffs"),)
    if name.startswith(("assistant.", "deepfetch_", "timeline.")):
        return (("WF", "Supporting work"),)
    return (("Other", owner),)


def _clean_summary(description: str, *, max_chars: int = _SUMMARY_MAX_CHARS) -> str:
    text = " ".join(str(description).split())
    cleaned = _COMPANION_LEAD_RE.sub("", text).strip() or text
    first = _SENTENCE_SPLIT_RE.split(cleaned, maxsplit=1)[0].strip()
    first = _COMPANION_CLAUSE_RE.sub("", first).strip() or cleaned
    if len(first) <= max_chars:
        return first
    clipped = first[: max_chars - 1].rstrip()
    for sep in (" ", "，", ",", "、", "：", ":"):
        pos = clipped.rfind(sep)
        if pos >= max_chars - 40:
            clipped = clipped[:pos].rstrip(" ,，、：:")
            break
    return clipped + "…"


_COMPACT_SCHEMA_KEYS = (
    "type",
    "enum",
    "const",
    "default",
    "pattern",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
)


def compact_input_schema(schema: object, *, depth: int = 0) -> dict[str, object]:
    """Produce a compact input schema for inline catalog discovery without verbose prose."""
    if not isinstance(schema, dict) or depth > 4:
        return {}
    compact: dict[str, object] = {}
    for key in _COMPACT_SCHEMA_KEYS:
        if key in schema:
            compact[key] = schema[key]
    if any(branch in schema for branch in ("oneOf", "anyOf", "allOf")):
        compact["has_branch_constraints"] = True
    required = schema.get("required")
    if isinstance(required, list) and required:
        compact["required"] = list(required)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        compact["properties"] = {
            prop_name: compact_input_schema(prop_schema, depth=depth + 1)
            for prop_name, prop_schema in properties.items()
        }
    items = schema.get("items")
    if isinstance(items, dict):
        compact["items"] = compact_input_schema(items, depth=depth + 1)
    return compact


def normalize_reader_call(payload: object) -> dict[str, object] | None:
    """Normalize canonical or legacy reader descriptors into {'operation_id', 'arguments'}.

    Supported forms (canonical + one-version legacy compatibility):
    1. Canonical: {'operation_id': '<op>', 'arguments': {...}}
    2. Legacy operation+arguments: {'operation': '<op>', 'arguments': {...}}
    3. Legacy operation/operation_id+args: {'operation'|'operation_id': '<op>', 'args': {...}}
    4. Legacy flat top-level: {'operation'|'operation_id': '<op>', '<k>': ...}
    Returns None for ambiguous, conflicting, or structurally invalid inputs.
    """
    if not isinstance(payload, dict):
        return None
    has_op_id = "operation_id" in payload
    has_op = "operation" in payload
    if has_op_id == has_op:
        return None
    op_key = "operation_id" if has_op_id else "operation"
    op_val = payload[op_key]
    if not isinstance(op_val, str) or not 1 <= len(op_val) <= 256:
        return None
    has_arguments = "arguments" in payload
    has_args = "args" in payload
    if has_arguments and has_args:
        return None
    if has_arguments:
        if set(payload) != {op_key, "arguments"} or not isinstance(payload["arguments"], dict):
            return None
        return {"operation_id": op_val, "arguments": dict(payload["arguments"])}
    if has_args:
        if set(payload) != {op_key, "args"} or not isinstance(payload["args"], dict):
            return None
        return {"operation_id": op_val, "arguments": dict(payload["args"])}
    flat_args = {key: value for key, value in payload.items() if key != op_key}
    return {"operation_id": op_val, "arguments": flat_args}


def operation_summary(operation, *, detail: bool = False) -> dict[str, object]:
    summary: dict[str, object] = {
        "operation_id": operation.semantic_operation_id,
        "owning_module": operation.owning_module,
        "access_mode": operation.access_mode,
        "summary": _clean_summary(operation.description),
        "required_arguments": list(operation.input_schema.get("required", [])),
        "contract_reader": {
            "operation_id": "tools.contracts.read",
            "arguments": {"operation_id": operation.semantic_operation_id},
        },
        "reconciliation_operation_id": operation.reconciliation_operation_id,
    }
    if detail:
        summary["input_schema"] = compact_input_schema(operation.input_schema)
        summary["returns"] = (
            _clean_summary(operation.return_description)
            if getattr(operation, "return_description", "")
            else ""
        )
    return summary


def purpose_overview(operations) -> list[dict[str, object]]:
    present = {purpose for op in operations for purpose, _ in purpose_paths(op.semantic_operation_id, op.owning_module, op.access_mode)}
    return [{"purpose": purpose, "summary": summary,
             "reader": {"operation_id": "tools.catalog.page", "arguments": {"purpose": purpose}}}
            for purpose, summary in PURPOSES.items() if purpose in present]


def common_operations(operations, *, detail: bool = False):
    by_name = {op.semantic_operation_id: op for op in operations}
    human_entry = (
        "human_interaction.read"
        if "human_interaction.read" in by_name
        else "human_request.read"
    )
    priority = (
        "research_memory.content.read",
        "research_graph.questions.page",
        "research_graph.baselines.page",
        "research_graph.datasets.page",
        "research_graph.environments.page",
        "research_graph.literature.page",
        human_entry,
    )
    return [operation_summary(by_name[name], detail=detail) for name in priority if name in by_name]


def call_tool() -> dict[str, object]:
    # Transport projection, not a grant or a second semantic operation registry.
    return {"name": "tools.call", "description": "Call one exact operation with its original arguments using canonical {operation_id, arguments} (legacy reader descriptors are also accepted). Known readers can be called directly; otherwise use tools.catalog.page(detail=true) or tools.contracts.read as needed. The target's live grant, input/output contract, handler and errors apply unchanged.",
            "inputSchema": {"type": "object", "additionalProperties": False,
                "required": ["operation_id", "arguments"], "properties": {
                    "operation_id": {"type": "string", "minLength": 1, "maxLength": 256},
                    "arguments": {"type": "object"}}}}
