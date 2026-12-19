"""Single-layer immutable Dataset snapshots, references, scope, and MCP surface."""
from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import text

from meta_research.errors import ContractViolation
from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.semantic_mcp import ROOT_AGENT_DATASET_OPERATION_IDS, SemanticMcpGateway
from meta_research.semantic_owner_gateway import (
    _dataset_operations,
    create_semantic_owner_gateway,
    effects_reconcile_operation,
)
from test_public_research_asset_roles import _runtime


@pytest.fixture
def runtime(tmp_path):
    result = _runtime(tmp_path / "datasets")
    yield result
    result.close()


def _quest(runtime, prefix):
    human = runtime.owners.human_collaboration
    created = human.create_quest(
        {
            "goal": f"{prefix}: compare observational research",
            "completion_criteria": "interpretable observations",
            "key_configuration": "field notes, no model training",
            "literature_scope": "open_access",
            "initial_question_direction": "Which observation changes the interpretation?",
            "material_receipts": [],
        },
        prefix + "-create",
    )
    initialization = created["initialization_id"]
    human.generate_question_proposal(
        initialization, created["quest_draft"]["hash"], prefix + "-proposal"
    )
    assert human.process_drafting_once()
    proposed = human.query_quest_creation(initialization)
    args = dict(
        quest_draft_revision=proposed["quest_draft"]["revision"],
        quest_draft_hash=proposed["quest_draft"]["hash"],
        proposal_ref=proposed["proposal"]["ref"],
        proposal_hash=proposed["proposal"]["hash"],
    )
    preview = human.preview_confirmation(initialization, **args, idempotency_key=prefix + "-preview")
    human.confirm_quest(
        initialization,
        **args,
        preview_ref=preview["confirmation_preview"]["ref"],
        preview_hash=preview["confirmation_preview"]["hash"],
        idempotency_key=prefix + "-confirm",
    )
    for _step in range(8):
        if human.query_quest_creation(initialization)["status"] == "completed":
            break
        assert human.reconcile_once()
    return runtime.owners.research_graph.query_question(initialization)


def _asset(runtime, *, content=b"Observer notes: the pattern was absent.", key="notes", asset_ref=None):
    change = None
    if asset_ref is not None:
        lifecycle = runtime.owners.research_memory.query_asset_lifecycle(asset_ref)
        change = {
            "kind": "substantive_change",
            "expected_revision": lifecycle["revision"],
            "predecessor_version_ref": lifecycle["current_version_ref"],
            "explanation": "A new collection changes the observed material.",
        }
    result = runtime.owners.research_memory.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="text",
            custody_mode="managed",
            display_name="field-notes.txt",
            content=content,
            media_type="text/plain",
            asset_ref=asset_ref,
            change=change,
        ),
        idempotency_key=key,
    )
    assert result.asset is not None
    return result.asset.as_binding()


def _selection_input(binding, path=None):
    version_ref = binding.version_ref if hasattr(binding, "version_ref") else binding["version_ref"]
    return {"version_ref": version_ref, "path": path}


def _dataset(graph, key="observations", *, binding=None, runtime=None, **overrides):
    if binding is None:
        if runtime is None:
            # Create a lightweight managed text asset directly via graph's RM verifier if available.
            raise ValueError("_dataset requires binding=... or runtime=... for single-layer datasets")
        binding = _asset(runtime, content=f"Dataset fixture content for {key}".encode(), key=f"ds-asset-{key}")
    params = {
        "semantic_key": "study:" + key,
        "name": "Qualitative field observations",
        "meaning": "Notes collected by observers; absence is a reported observation, not a model score.",
        "selections": [_selection_input(binding)],
        "metadata": {"method": {"setting": "field", "coding": ["absence", "uncertainty"]}},
        "notes": "Interpret in the observer's context.",
        "idempotency_key": key,
    }
    params.update(overrides)
    return graph.register_dataset(**params)


def test_dataset_registration_content_dedup_and_idempotency(runtime):
    graph = runtime.owners.research_graph
    quest = _quest(runtime, "dedup")
    binding = _asset(runtime, key="obs")
    graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest.quest_ref, idempotency_key="origin")

    first = _dataset(graph, "obs-1", binding=binding, quest_ref=quest.quest_ref)
    replay = _dataset(graph, "obs-1", binding=binding, quest_ref=quest.quest_ref)
    assert replay["dataset_ref"] == first["dataset_ref"]
    assert first["source"] == ""
    assert first["processing"] == ""
    assert first["source_dataset_refs"] == []
    assert first["source_count"] == 0
    assert first["sources"] == []
    read_back = graph.query_dataset(first["dataset_ref"], quest_ref=quest.quest_ref)
    assert read_back["derived"] == []
    assert read_back["derived_count"] == 0
    assert read_back["reference_count"] == 0

    same_content = _dataset(
        graph, "obs-2", semantic_key="study:obs-1", binding=binding, quest_ref=quest.quest_ref
    )
    assert same_content["dataset_ref"] == first["dataset_ref"]

    with pytest.raises(OwnerConflict, match="dataset_idempotency_conflict"):
        _dataset(graph, "obs-1", binding=binding, quest_ref=quest.quest_ref, name="Different name")


def test_dataset_requires_at_least_one_selection_and_rejects_legacy_binding(runtime):
    graph = runtime.owners.research_graph
    quest = _quest(runtime, "sel")
    binding = _asset(runtime, key="sel-asset")
    graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest.quest_ref, idempotency_key="origin")

    with pytest.raises(OwnerConflict, match="resource_selections_invalid"):
        graph.register_dataset(
            semantic_key="study:empty",
            name="Empty",
            meaning="Should fail",
            selections=[],
            quest_ref=quest.quest_ref,
            idempotency_key="empty-sel",
        )
    with pytest.raises(OwnerConflict, match="resource_selections_invalid"):
        graph.register_dataset(
            semantic_key="study:legacy",
            name="Legacy",
            meaning="Should fail",
            selections=[{"asset_binding": binding.as_dict(), "path": None}],
            quest_ref=quest.quest_ref,
            idempotency_key="legacy-sel",
        )


def test_dataset_reference_and_asset_retirement_protection(runtime):
    graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
    quest = _quest(runtime, "ref")
    binding = _asset(runtime, key="ref-asset")
    graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest.quest_ref, idempotency_key="origin")
    dataset = _dataset(graph, "ref-ds", binding=binding, quest_ref=quest.quest_ref)
    reference = graph.reference_dataset(
        dataset_ref=dataset["dataset_ref"],
        question_ref=quest.question_ref,
        purpose="Baseline qualitative observations",
        idempotency_key="ref-1",
    )
    assert reference["dataset_ref"] == dataset["dataset_ref"]
    assert graph.query_dataset(dataset["dataset_ref"], quest_ref=quest.quest_ref)["reference_count"] == 1
    assert graph.query_dataset_reference(reference["dataset_reference_ref"], quest_ref=quest.quest_ref) == reference

    refs = graph.query_dataset_asset_references(binding.version_ref)
    assert refs == (f"dataset:{dataset['dataset_ref']}",)

    revision, all_refs = graph.query_asset_reference_state(binding.version_ref)
    assert f"dataset:{dataset['dataset_ref']}" in all_refs
    lifecycle = memory.query_asset_lifecycle(binding.asset_ref)
    with pytest.raises(OwnerConflict, match="asset_retirement_blocked"):
        memory.retire_asset_version(
            binding.version_ref,
            expected_revision=lifecycle["revision"],
            expected_reference_revision=revision,
            explanation="Should stay protected by dataset snapshot",
            low_value=True,
            obsolete=False,
            incorrect=False,
            impact_understood=True,
            has_explanation_value=False,
            idempotency_key="retire-blocked",
        )


def test_dataset_lineage_order_insensitive_and_anti_oracle(runtime):
    graph = runtime.owners.research_graph
    quest_a, quest_b = _quest(runtime, "la"), _quest(runtime, "lb")
    a = _asset(runtime, content=b"A", key="a")
    b = _asset(runtime, content=b"B", key="b")
    c = _asset(runtime, content=b"C", key="c")
    for binding, key in ((a, "oa"), (b, "ob"), (c, "oc")):
        graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest_a.quest_ref, idempotency_key=key)
    graph.accept_asset_role(binding=c, role="evidence", quest_ref=quest_b.quest_ref, idempotency_key="ob-c")

    d1 = _dataset(graph, "d1", binding=a, quest_ref=quest_a.quest_ref)
    d2 = _dataset(graph, "d2", binding=b, quest_ref=quest_a.quest_ref)
    child_1 = _dataset(
        graph,
        "child-1",
        semantic_key="study:merged-child",
        binding=c,
        quest_ref=quest_a.quest_ref,
        source_dataset_refs=[d2["dataset_ref"], d1["dataset_ref"]],
        processing="Merge A and B",
    )
    child_2 = _dataset(
        graph,
        "child-2",
        semantic_key="study:merged-child",
        binding=c,
        quest_ref=quest_a.quest_ref,
        source_dataset_refs=[d1["dataset_ref"], d2["dataset_ref"]],
        processing="Merge A and B",
    )
    assert child_1["dataset_ref"] == child_2["dataset_ref"]
    assert child_1["source_dataset_refs"] == sorted([d1["dataset_ref"], d2["dataset_ref"]])
    assert child_1["source_count"] == 2
    assert len(child_1["sources"]) == 2
    assert graph.query_dataset(d1["dataset_ref"], quest_ref=quest_a.quest_ref)["derived_count"] == 1

    # Cross-type, nonexistent, and cross-Quest parent refs all fail identically.
    errors = []
    for bad_ref in ("environment_fake", "dataset_missing", d1["dataset_ref"]):
        with pytest.raises(ContractViolation) as exc:
            _dataset(
                graph,
                f"bad-{bad_ref}",
                binding=c,
                quest_ref=quest_b.quest_ref,
                source_dataset_refs=[bad_ref],
            )
        errors.append((exc.value.code, exc.value.path, exc.value.message))
    assert len(set(errors)) == 1
    assert errors[0][0] == "reference.invalid"


def test_dataset_mcp_surface_has_only_two_writes_and_zero_hashes(runtime):
    assert set(ROOT_AGENT_DATASET_OPERATION_IDS) == {
        "research_graph.datasets.page",
        "research_graph.datasets.read",
        "research_graph.datasets.register",
        "research_graph.datasets.reference",
    }
    gateway = SemanticMcpGateway((
        *_dataset_operations(runtime.owners.research_graph, runtime.owners.agent_runtime),
        effects_reconcile_operation(
            agent_runtime=runtime.owners.agent_runtime,
            research_graph=runtime.owners.research_graph,
        ),
    ))
    from test_dataset_effect_scope_recovery import _call, _channel, _scope

    quest = _quest(runtime, "mcp")
    binding = _asset(runtime, key="mcp-asset")
    runtime.owners.research_graph.accept_asset_role(
        binding=binding, role="evidence", quest_ref=quest.quest_ref, idempotency_key="origin"
    )
    channel = _channel(
        gateway, _scope(runtime, quest_ref=quest.quest_ref, run_ref="ds-mcp", root_ref="ds-mcp-r", root_kind="idea")
    )
    registered = _call(
        gateway,
        channel,
        "register",
        effect_id="eff-reg",
        semantic_key="study:mcp",
        name="MCP Dataset",
        meaning="Registered via minimal selections",
        selections=[{"version_ref": binding.version_ref}],
    )["structuredContent"]
    assert registered["status"] == "accepted"
    ds = registered["result"]
    for forbidden in ("payload_hash", "receipt", "receipt_hash", "asset_bindings"):
        assert forbidden not in ds

    page = _call(gateway, channel, "page")["structuredContent"]
    assert page["kind"] == "register"
    item = page["items"][0]
    assert item["reader"] == {
        "operation_id": "research_graph.datasets.read",
        "arguments": {"dataset_ref": ds["dataset_ref"]},
    }
    for forbidden in ("payload_hash", "receipt", "receipt_hash", "asset_bindings"):
        assert forbidden not in item
    assert _call(gateway, channel, "register_version", effect_id="nope").get("isError")
    assert _call(gateway, channel, "derive", effect_id="nope").get("isError")


def test_dataset_command_and_receipt_integrity_fail_closed(runtime):
    graph = runtime.owners.research_graph
    quest = _quest(runtime, "corrupt")
    binding = _asset(runtime, key="corrupt-asset")
    graph.accept_asset_role(binding=binding, role="evidence", quest_ref=quest.quest_ref, idempotency_key="origin")
    dataset = _dataset(graph, "corrupt-ds", binding=binding, quest_ref=quest.quest_ref)
    with graph._database.write() as connection:
        connection.execute(
            text("UPDATE rg_datasets SET receipt_hash = :bad WHERE dataset_ref = :ref"),
            {"bad": "0" * 64, "ref": dataset["dataset_ref"]},
        )
    with pytest.raises(OwnerConflict, match="dataset_receipt_invalid"):
        graph.query_dataset(dataset["dataset_ref"], quest_ref=quest.quest_ref)


def test_dataset_gateway_registers_same_two_write_operations(runtime):
    gateway = create_semantic_owner_gateway(
        advancement_engine_snapshot=lambda: runtime.owners.advancement_engine.query_snapshot(),
        research_graph=runtime.owners.research_graph,
        research_memory=runtime.owners.research_memory,
        agent_runtime=runtime.owners.agent_runtime,
        human_collaboration_snapshot=lambda: runtime.owners.human_collaboration.query_snapshot(),
    )
    op_ids = set(gateway._operations)
    assert "research_graph.datasets.register" in op_ids
    assert "research_graph.datasets.reference" in op_ids
    assert "research_graph.datasets.register_version" not in op_ids
    assert "research_graph.datasets.derive" not in op_ids
