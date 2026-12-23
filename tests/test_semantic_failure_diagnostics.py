"""Caller-visible diagnostics and recovery at the registered MCP boundary."""
import json

import pytest

from meta_research.semantic_mcp import SemanticMcpError, SemanticMcpGateway, SemanticOperation
from test_tool_discovery_registry import call, make_channel


@pytest.mark.parametrize("bounds", [{"minimum": "zero"}, {"maximum": False}, {"minimum": 3, "maximum": 2}])
def test_invalid_numeric_contract_is_rejected_before_any_channel(bounds):
    with pytest.raises(SemanticMcpError, match="semantic_operation_schema_invalid"):
        SemanticMcpGateway((SemanticOperation("invalid.read", "example", "Invalid numeric contract.",
            lambda context, arguments: {},
            {"type": "object", "properties": {"count": {"type": "integer", **bounds}}},
            {"type": "object"}),))


@pytest.mark.parametrize("bound", ["minLength", "maxLength"])
def test_null_string_bound_is_rejected_before_a_caller_can_reach_it(bound):
    with pytest.raises(SemanticMcpError, match="semantic_operation_schema_invalid"):
        SemanticMcpGateway((SemanticOperation("invalid.read", "example", "Invalid string contract.",
            lambda context, arguments: {},
            {"type": "object", "properties": {"label": {"type": "string", bound: None}}},
            {"type": "object"}),))


def gateway_with_reader():
    return SemanticMcpGateway((SemanticOperation(
        "evidence.read", "research_memory", "Read retained evidence.",
        lambda context, arguments: {"text": "retained evidence"},
        {"type": "object", "required": ["source"], "additionalProperties": False,
         "properties": {"source": {"type": "object", "required": ["path"],
             "properties": {"path": {"type": "string", "minLength": 1}},
             "additionalProperties": False}}},
        {"type": "object"}),))


@pytest.mark.parametrize("arguments,path,requirement", [
    ({}, ["source"], "required"),
    ({"source": {"path": 42}}, ["source", "path"], "type"),
    ({"source": {"path": ""}}, ["source", "path"], "minLength"),
    ({"source": {"path": "x", "token": "secret-canary"}}, ["source"], "additionalProperties"),
])
def test_caller_can_correct_nested_arguments_without_losing_channel(arguments, path, requirement):
    gateway = gateway_with_reader()
    channel = make_channel(gateway, gateway.operation_ids)
    rejected = call(gateway, channel, "evidence.read", **arguments)
    error = rejected["structuredContent"]
    assert error["code"] == "semantic_input_schema_mismatch"
    assert error["details"]["path"] == path
    assert error["details"]["requirement"] == requirement
    assert error["details"]["correction"]
    assert json.loads(rejected["content"][0]["text"]) == error
    assert "secret-canary" not in json.dumps(rejected)
    assert call(gateway, channel, "evidence.read", source={"path": "evidence.txt"})["structuredContent"] == {"text": "retained evidence"}


def test_real_catalog_range_diagnostic_leads_to_success_on_same_channel():
    gateway = gateway_with_reader()
    channel = make_channel(gateway, gateway.operation_ids)
    rejected = call(gateway, channel, "tools.catalog.page", limit=101)
    details = rejected["structuredContent"]["details"]
    assert details["path"] == ["limit"]
    assert details["requirement"] == "maximum"
    assert details["expected"] == 25
    assert call(gateway, channel, "tools.catalog.page", limit=25)["isError"] is False


@pytest.mark.parametrize("failure", ["output", "exception", "before_effect"])
def test_post_handler_failure_preserves_original_effect_for_reconciliation(failure):
    effects = {}
    def submit(context, arguments):
        if failure == "before_effect":
            return {"broken": "secret-canary"}
        effects.setdefault(context.effect_key(arguments["effect_id"]), {"status": "accepted"})
        if failure == "exception":
            raise RuntimeError("secret-canary")
        return {"broken": "secret-canary"}
    def reconcile(context, arguments):
        return effects.get(context.effect_key(arguments["effect_id"]), {"status": "not_found"})
    inputs = {"type": "object", "required": ["effect_id"], "properties": {"effect_id": {"type": "string"}}}
    outputs = {"type": "object", "required": ["status"], "properties": {"status": {"type": "string"}}}
    gateway = SemanticMcpGateway((
        SemanticOperation("example.write", "example", "Controlled post-effect failure.", submit,
            inputs, outputs, access_mode="effect", reconciliation_operation_id="example.write.reconcile"),
        SemanticOperation("example.write.reconcile", "example", "Read original effect.", reconcile,
            inputs, outputs, access_mode="reconcile")))
    channel = make_channel(gateway, gateway.operation_ids, root_kind="plan")
    result = call(gateway, channel, "example.write", effect_id="original-effect")
    assert "secret-canary" not in json.dumps(result)
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    expected = "not_found" if failure == "before_effect" else "accepted"
    if failure == "exception":
        payload = result["structuredContent"]
        assert payload["code"] == "internal.error"
        assert payload["owner"] == "system"
        assert payload["effect_status"] == "unknown"
        assert "details" not in payload
        assert payload["reconcile_reader"] == {
            "operation_id": "example.write.reconcile",
            "arguments": {"effect_id": "original-effect"},
        }
        reconcile_op = payload["reconcile_reader"]["operation_id"]
        reconcile_effect = payload["reconcile_reader"]["arguments"]["effect_id"]
    elif failure == "output":
        assert result["isError"] is False
        assert result["structuredContent"] == {"status": "accepted"}
        reconcile_op = "example.write.reconcile"
        reconcile_effect = "original-effect"
    else:
        assert result["isError"] is True
        payload = result["structuredContent"]
        assert payload["code"] == "output.invalid"
        assert payload["owner"] == "system"
        assert payload["path"] == "status"
        assert "details" not in payload
        reconcile_op = "example.write.reconcile"
        reconcile_effect = "original-effect"
    assert call(gateway, channel, reconcile_op, effect_id=reconcile_effect)["structuredContent"] == {"status": expected}
    assert len(effects) == (0 if failure == "before_effect" else 1)
