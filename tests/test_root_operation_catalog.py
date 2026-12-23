from __future__ import annotations

import pytest

from meta_research.root_capabilities import (
    ALL_ROOT_ROLE_OPERATION_IDS,
    ROOT_AGENT_KINDS,
    ROOT_ROLE_OPERATION_DELTAS,
    root_operation_catalog,
)
from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS
from meta_research.semantic_mcp import SemanticMcpGateway, SemanticOperation
from meta_research.semantic_owner_gateway import (
    BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
    REASONING_ROOT_SEMANTIC_OPERATION_IDS,
    ROOT_AGENT_SEMANTIC_OPERATION_IDS,
    TARGET_ROOT_SEMANTIC_OPERATION_IDS,
)


SHARED_RESEARCH_READ_OPERATION_IDS = {
    "tools.catalog.page",
    "tools.contracts.read",
    "human_interaction.read",
    "research_memory.content.read",
}


@pytest.mark.parametrize("root_kind", ROOT_AGENT_KINDS)
def test_every_root_gets_shared_base_read_surface(root_kind):
    catalog = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind])
    assert SHARED_RESEARCH_READ_OPERATION_IDS <= catalog


@pytest.mark.parametrize("root_kind", ("companion", "idea", "plan", "bundle", "reasoning"))
def test_upstream_and_companion_roots_can_discover_and_read_exact_materials(root_kind):
    catalog = ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
    assert {
        "tools.catalog.page",
        "tools.contracts.read",
        "research_memory.assets.page",
        "research_memory.assets.lifecycle",
        "research_memory.content.read",
        "research_memory.creation_basis.read",
        "human_interaction.read",
    } <= set(catalog)
    assert not {
        "research_workspace.discover",
        "research_workspace.read",
        "research_workspace.materials.discover",
        "research_workspace.materials.read",
        "research_workspace.materials.copy",
    } & set(catalog)
    assert len(catalog) == len(set(catalog))


def test_companion_is_strictly_read_only_with_exact_count():
    catalog = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["companion"])
    assert len(catalog) == 21
    assert "assistant.content.generate" in catalog
    assert "research_memory.research_notes.read" in catalog
    assert "effects.reconcile" not in catalog
    assert "human_request.open" not in catalog
    assert "research_memory.stage_context.read" not in catalog
    assert "research_graph.quest_goal.read" not in catalog
    assert not any(op.endswith(".reconcile") and op != "effects.reconcile" for op in catalog)


def test_role_catalogs_strictly_match_single_source_of_truth_deltas():
    for root_kind in ROOT_AGENT_KINDS:
        expected = tuple(ROOT_ROLE_OPERATION_DELTAS[root_kind]) + tuple(ROOT_AGENT_COMMON_OPERATION_IDS)
        assert ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind] == expected


@pytest.mark.parametrize("root_kind", ("idea", "plan", "bundle", "reasoning"))
def test_upstream_four_stages_are_strictly_symmetric(root_kind):
    catalog = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind])
    if root_kind in {"idea", "plan"}:
        assert len(catalog) == 36
        assert catalog == set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["idea"])
        assert "research_graph.candidates.promote" not in catalog
    else:
        assert len(catalog) == 37
        assert catalog == set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["idea"]) | {
            "research_graph.candidates.promote"
        }
    assert "assistant.content.generate" not in catalog


def test_target_role_revokes_upstream_writes_and_keeps_runtime_tools():
    catalog = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["target"])
    assert len(catalog) == 30
    assert "agent_runtime.target_run.progress" in catalog
    assert "assistant.content.generate" in catalog
    assert "effects.reconcile" in catalog
    assert "agent_runtime.target_run.observe" not in catalog
    assert "research_memory.assets.intake" not in catalog
    assert "research_memory.stage_context.read" not in catalog
    assert "research_graph.question_relations.record" not in catalog
    assert not any(
        op.startswith(
            (
                "research_graph.datasets.register",
                "research_graph.datasets.reference",
                "research_graph.environments.register",
                "research_graph.environments.reference",
                "research_graph.literature.register",
                "research_graph.literature.reference",
            )
        )
        for op in catalog
    )


def test_deepfetch_and_acquisition_exact_grants():
    df = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["deepfetch"])
    acq = set(ROOT_AGENT_SEMANTIC_OPERATION_IDS["acquisition"])
    assert len(df) == 12
    assert len(acq) == 6
    assert {"effects.reconcile", "human_request.open", "deepfetch_source_action", "agent_runtime.acquisition.request"} <= df
    assert {"effects.reconcile", "human_request.open"} <= acq


def test_common_catalog_extension_reaches_every_session_catalog():
    common = ("example.read", "example.submit")
    assert "example.read" in root_operation_catalog("companion", common_operation_ids=common)
    assert "example.submit" in root_operation_catalog("companion", common_operation_ids=common)
    assert set(common) <= set(root_operation_catalog("idea", common_operation_ids=common))


def test_catalog_rejects_duplicate_or_overlapping_grants():
    with pytest.raises(ValueError, match="root_common_operation_catalog_invalid"):
        root_operation_catalog("idea", common_operation_ids=("human_request.open",) * 2)
    with pytest.raises(ValueError, match="root_operation_catalog_overlap"):
        root_operation_catalog("target", common_operation_ids=("agent_runtime.target_run.progress",))


@pytest.mark.parametrize("root_kind", ("companion", "target", "deepfetch"))
def test_role_only_effect_is_visible_but_owner_gated(root_kind):
    reconcile = SemanticOperation(
        semantic_operation_id="effects.reconcile",
        owning_module="harness",
        description="test",
        input_schema={"type": "object", "additionalProperties": False},
        output_schema={"type": "object"},
        access_mode="reconcile",
        handler=lambda _context, _arguments: {"status": "unexpected"},
    )
    effect = SemanticOperation(
        semantic_operation_id="research_graph.datasets.register",
        owning_module="research_graph",
        description="test",
        input_schema={"type": "object", "additionalProperties": False},
        output_schema={"type": "object"},
        access_mode="effect",
        reconciliation_operation_id="effects.reconcile",
        handler=lambda _context, _arguments: {"status": "unexpected"},
    )
    gateway = SemanticMcpGateway((reconcile, effect))
    connection, _binding = gateway.issue_channel(
        run_ref="run",
        attempt_ref="attempt",
        root_session_ref="session",
        fence_ref="fence",
        capability_binding_hash="a" * 64,
        operation_ids=(effect.semantic_operation_id, reconcile.semantic_operation_id),
        root_kind=root_kind,
        phase="test",
    )
    status, response = gateway.dispatch(
        connection.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": effect.semantic_operation_id, "arguments": {},
        }},
    )
    assert status == 200
    assert response is not None
    result = response["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == "access.denied"
    assert result["structuredContent"]["owner"] == "agent"
    assert result["structuredContent"]["effect_status"] == "not_applied"


def test_gateway_registers_the_live_role_catalogs():
    assert tuple(ROOT_AGENT_SEMANTIC_OPERATION_IDS) == ROOT_AGENT_KINDS
    for root_kind, catalog in ROOT_AGENT_SEMANTIC_OPERATION_IDS.items():
        assert catalog == root_operation_catalog(root_kind, common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS)
    assert BUNDLE_ROOT_SEMANTIC_OPERATION_IDS == ROOT_AGENT_SEMANTIC_OPERATION_IDS["bundle"]
    assert TARGET_ROOT_SEMANTIC_OPERATION_IDS == ROOT_AGENT_SEMANTIC_OPERATION_IDS["target"]
    assert REASONING_ROOT_SEMANTIC_OPERATION_IDS == ROOT_AGENT_SEMANTIC_OPERATION_IDS["reasoning"]
    assert set(ALL_ROOT_ROLE_OPERATION_IDS) <= {
        op for ops in ROOT_AGENT_SEMANTIC_OPERATION_IDS.values() for op in ops
    }
