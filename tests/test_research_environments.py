"""Environment resources reuse exact RM content without adding an execution lifecycle."""
from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import text

from meta_research.errors import ContractViolation
from meta_research.environment_operations import environment_operations
from meta_research.owners.common import OwnerConflict
from meta_research.semantic_mcp import ROOT_AGENT_ENVIRONMENT_OPERATION_IDS, SemanticMcpGateway
from meta_research.semantic_owner_gateway import (
    create_semantic_owner_gateway,
    effects_reconcile_operation,
)
from test_dataset_effect_scope_recovery import _retire_scope, _scope
from test_research_datasets import _asset, _quest, _runtime
from test_dataset_research_ref_scope import accepted_research


@pytest.fixture
def runtime(tmp_path):
    result = _runtime(tmp_path / "environment-index")
    yield result
    result.close()


def _environment(graph, *, key="equipment", **values):
    arguments = dict(semantic_key="laboratory:eeg", name="Existing EEG equipment",
        meaning="Reusable recording equipment; availability and calibration must be checked for use.",
        source="Laboratory B, station EEG-7; reported by its operator",
        metadata={"capabilities": ["EEG acquisition"], "conditions": "Booking required"},
        notes="The description identifies the resource, not a frozen physical state.")
    return graph.register_environment(**{**arguments, **values}, idempotency_key=key)


def _channel(gateway, scope):
    channel, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind="idea", phase="primary",
        operation_ids=(*ROOT_AGENT_ENVIRONMENT_OPERATION_IDS, "effects.reconcile"))
    return channel


def _call(gateway, channel, operation, **arguments):
    name = operation if operation == "effects.reconcile" else "research_graph.environments." + operation
    _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments}})
    return response["result"]


def _accepted(response):
    assert not response.get("isError"), response
    return response["structuredContent"]["result"]


def test_existing_equipment_directory_and_service_need_no_asset_or_build_target(runtime):
    graph = runtime.owners.research_graph
    question = _quest(runtime, "existing-resources")
    assets_before = {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()}
    with runtime._database.read() as connection:
        targets_before = connection.execute(text("SELECT count(*) FROM rg_targets")).scalar_one()
    for key, source in (
        ("equipment", "Laboratory B, station EEG-7; reported by its operator"),
        ("installation", "/mnt/research/installed-simulator; existing installation on machine A"),
        ("service", "https://simulator.example.test; operator-provided resettable service"),
    ):
        resource = _environment(graph, key=key, semantic_key="existing:" + key,
            source=source, quest_ref=question.quest_ref)
        usage = graph.reference_environment(environment_ref=resource["environment_ref"],
            question_ref=question.question_ref, purpose="Available resource for a later study",
            idempotency_key="use-" + key)
        assert resource["asset_bindings"] == []
        assert resource["source"] == source
        read_back = graph.query_environment(resource["environment_ref"], quest_ref=question.quest_ref)
        assert read_back["reference_count"] == 1
        assert read_back["derived"] == [] and read_back["derived_count"] == 0
        assert {k: v for k, v in read_back.items() if k not in {"derived", "derived_count", "reference_count"}} == resource
        assert graph.query_environment_reference(usage["environment_reference_ref"]) == usage
    with runtime._database.read() as connection:
        assert connection.execute(text("SELECT count(*) FROM rg_targets")).scalar_one() == targets_before
    assert {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()} == assets_before
    assert graph.query_environments(question_ref=question.question_ref)["total"] == 3


def _public_env(record, *, ref_key="environment_ref"):
    return {
        **{k: v for k, v in record.items() if k not in {"payload_hash", "receipt", "receipt_hash", "asset_bindings"}},
        **({"selections": [{"version_ref": s["asset_binding"]["version_ref"], "path": s["path"]} for s in record["selections"]]} if "selections" in record else {}),
        **({"selection_readers": [{"selection_ref": sr["selection_ref"], "selection": {"version_ref": sr["selection"]["asset_binding"]["version_ref"], "path": sr["selection"]["path"]}, "reader": dict(sr["reader"])} for sr in record["selection_readers"]]} if "selection_readers" in record else {}),
        "reader": {"operation_id": "research_graph.environments.read", "arguments": {ref_key: record[ref_key]}},
    }


def _strip_summary_head(items):
    return [{k: v for k, v in item.items() if k not in {"ref", "label", "kind", "summary", "reader", "derived_count", "reference_count"}} for item in items]


def test_environment_pages_preserve_metadata_and_do_not_discover_other_quests(runtime):
    graph = runtime.owners.research_graph
    one, two = _quest(runtime, "one"), _quest(runtime, "two")
    expected = {_environment(graph, key=f"one-{index}", semantic_key=f"one:{index}",
        quest_ref=one.quest_ref)["environment_ref"] for index in range(3)}
    foreign = _environment(graph, key="two", quest_ref=two.quest_ref)
    first = graph.query_environments(quest_ref=one.quest_ref, limit=2)
    second = graph.query_environments(quest_ref=one.quest_ref, offset=first["next_offset"], limit=2,
                                     query_revision=first["query_revision"])
    items = first["items"] + second["items"]
    assert first["total"] == 3 and len(first["items"]) == 2
    assert len(second["items"]) == 1 and second["next_offset"] is None
    assert {item["environment_ref"] for item in items} == expected
    assert all(item["metadata"]["conditions"] == "Booking required" for item in items)
    assert graph.query_environment(foreign["environment_ref"], quest_ref=one.quest_ref) is None
    found_two = graph.query_environments(query="EEG-7", quest_ref=two.quest_ref)["items"]
    assert [it["environment_ref"] for it in found_two] == [foreign["environment_ref"]]
    assert found_two[0]["metadata"] == foreign["metadata"] and found_two[0]["source"] == foreign["source"]
    for arguments in ({"limit": 101}, {"offset": -1}, {"environment_ref": "e", "question_ref": "q"}):
        with pytest.raises(OwnerConflict, match="environment_page"):
            graph.query_environments(**arguments)


def test_new_snapshot_and_machine_adaptation_preserve_original_content_and_usage(runtime):
    graph = runtime.owners.research_graph
    question = _quest(runtime, "adaptation")
    assets_before = {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()}
    original_asset = _asset(runtime, content=b"Simulator configured for machine A.", key="original")
    graph.accept_asset_role(binding=original_asset, role="evidence", quest_ref=question.quest_ref,
        idempotency_key="original-origin")
    original = _environment(graph, key="original", semantic_key="simulator:traffic",
        source="/mnt/simulator on machine A", selections=[{"version_ref": original_asset.version_ref, "path": None}], quest_ref=question.quest_ref)
    usage = graph.reference_environment(environment_ref=original["environment_ref"],
        question_ref=question.question_ref, purpose="Original experiment on machine A", idempotency_key="original-use")
    adapted_asset = _asset(runtime, content=b"Simulator adapted for machine B.", key="adapted",
        asset_ref=original_asset.asset_ref)
    graph.accept_asset_role(binding=adapted_asset, role="evidence", quest_ref=question.quest_ref,
        idempotency_key="adapted-origin")
    adapted = _environment(graph, key="adapted", semantic_key=original["semantic_key"],
        source="/mnt/simulator on machine B", selections=[{"version_ref": adapted_asset.version_ref, "path": None}],
        source_environment_refs=[original["environment_ref"]], quest_ref=question.quest_ref)
    assert adapted["environment_ref"] != original["environment_ref"]
    assert adapted["source_environment_refs"] == [original["environment_ref"]]
    assert adapted["source_count"] == 1
    assert [s["ref"] for s in adapted["sources"]] == [original["environment_ref"]]
    original_reloaded = graph.query_environment(original["environment_ref"])
    assert original_reloaded["derived_count"] == 1
    assert [d["ref"] for d in original_reloaded["derived"]] == [adapted["environment_ref"]]
    assert graph.query_environment_reference(usage["environment_reference_ref"]) == usage
    assert usage["environment_ref"] == original["environment_ref"]
    assert original["asset_bindings"][0]["version_ref"] == original_asset.version_ref
    assert adapted["asset_bindings"][0]["version_ref"] == adapted_asset.version_ref
    page_items = _strip_summary_head(graph.query_environments(semantic_key=original["semantic_key"], quest_ref=question.quest_ref)["items"])
    assert [item["environment_ref"] for item in page_items] == [original["environment_ref"], adapted["environment_ref"]]
    assert runtime.owners.research_memory.materialize_asset(original_asset.version_ref).content == b"Simulator configured for machine A."
    assert {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()} == (
        assets_before | {original_asset.version_ref, adapted_asset.version_ref})
    with pytest.raises(ContractViolation) as exc:
        _environment(graph, key="missing-source", source_environment_refs=["environment_missing"], quest_ref=question.quest_ref)
    assert exc.value.code == "reference.invalid"


def test_environment_rejects_legacy_asset_binding_payload(runtime):
    graph = runtime.owners.research_graph
    binding = _asset(runtime)
    with pytest.raises(OwnerConflict, match="resource_selections_invalid"):
        _environment(graph, selections=[{"asset_binding": binding.as_dict(), "path": None}])
    assert graph.query_environments()["total"] == 0


def test_environment_binding_itself_retains_shared_rm_content(runtime):
    graph = runtime.owners.research_graph
    binding = _asset(runtime)
    environment = _environment(graph, selections=[{"version_ref": binding.version_ref, "path": None}])
    assert graph.query_environment_asset_references(binding.version_ref) == (
        "environment:" + environment["environment_ref"],)
    release = runtime.owners.research_memory.assess_release_eligibility(binding.version_ref,
        expected_reference_revision=graph.query_asset_reference_revision(), idempotency_key="release")
    assert not release.eligible
    assert "semantic_reference_active" in release.reason_codes
    assert "environment:" + environment["environment_ref"] in release.active_reference_refs


@pytest.mark.parametrize("action", ["register", "reference"])
def test_retired_real_root_cannot_commit_environment_effect(runtime, monkeypatch, action):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    question = _quest(runtime, "retired")
    scope = _scope(runtime, quest_ref=question.quest_ref, root_kind="idea")
    resource = _environment(graph, quest_ref=question.quest_ref)
    arguments = {
        "register": dict(semantic_key="late", name="Late resource", meaning="Reject retired writer", source="Lab B"),
        "reference": dict(environment_ref=resource["environment_ref"], question_ref=question.question_ref),
    }[action]
    method = {"register": "register_environment", "reference": "reference_environment"}[action]
    original = getattr(graph, method)

    def retire_before_owner_write(**kwargs):
        _retire_scope(agent, scope, root_kind="idea")
        assert agent.query_managed_run(scope["run_ref"])["status"] == "completed"
        return original(**kwargs)

    monkeypatch.setattr(graph, method, retire_before_owner_write)
    gateway = SemanticMcpGateway((
        *environment_operations(graph, agent),
        effects_reconcile_operation(agent_runtime=agent, research_graph=graph),
    ))
    with runtime._database.read() as connection:
        before = connection.execute(text("SELECT count(*) FROM rg_environment_commands")).scalar_one()
    response = _call(gateway, _channel(gateway, scope), action, effect_id="retired", **arguments)
    assert response.get("isError") and "scope_stale" in str(response), response
    with runtime._database.read() as connection:
        assert connection.execute(text("SELECT count(*) FROM rg_environment_commands")).scalar_one() == before


def test_real_root_mcp_blocks_foreign_resources_content_and_question_writes(runtime):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    one, two = _quest(runtime, "scope-one"), _quest(runtime, "scope-two")
    own = _environment(graph, key="own", quest_ref=one.quest_ref)
    foreign_asset = _asset(runtime)
    graph.accept_asset_role(binding=foreign_asset, role="evidence", quest_ref=two.quest_ref, idempotency_key="foreign-origin")
    foreign = _environment(graph, key="foreign", quest_ref=two.quest_ref, selections=[{"version_ref": foreign_asset.version_ref, "path": None}])
    gateway = SemanticMcpGateway((
        *environment_operations(graph, agent),
        effects_reconcile_operation(agent_runtime=agent, research_graph=graph),
    ))
    channel = _channel(gateway, _scope(runtime, quest_ref=one.quest_ref, root_kind="idea"))
    own_read = _accepted(_call(gateway, channel, "read", environment_ref=own["environment_ref"]))
    assert own_read["counts"] == {"selections": 0, "references": 0, "derived": 0}
    assert own_read["section"] == "selections" and own_read["items"] == []
    assert own_read["environment_ref"] == own["environment_ref"]
    assert own_read["name"] == own["name"] and own_read["meaning"] == own["meaning"]
    assert _call(gateway, channel, "read", environment_ref=foreign["environment_ref"])["structuredContent"]["status"] == "not_found"
    page_items = _call(gateway, channel, "page")["structuredContent"]["items"]
    assert [item["environment_ref"] for item in page_items] == [own["environment_ref"]]
    cases = (
        ("reference", dict(environment_ref=foreign["environment_ref"], question_ref=one.question_ref), "asset_quest_scope_invalid"),
        ("reference", dict(environment_ref=own["environment_ref"], question_ref=two.question_ref), "environment_question_scope_invalid"),
        ("register", dict(source_environment_refs=[foreign["environment_ref"]]), "reference.invalid"),
        ("register", dict(selections=[{"version_ref": foreign_asset.version_ref, "path": None}]), "asset_quest_scope_invalid"),
    )
    for index, (action, arguments, code) in enumerate(cases):
        if action == "register":
            arguments = dict(semantic_key="forbidden", name="Foreign resource", meaning="Cannot import another Quest",
                source="foreign source", **arguments)
        response = _call(gateway, channel, action, effect_id=f"forbidden-{index}", **arguments)
        assert response.get("isError") and code in str(response), response
    assert graph.query_environments(question_ref=one.question_ref)["total"] == 0
    assert graph.query_environments(question_ref=two.question_ref)["total"] == 0
    assert graph.query_environments()["total"] == 2


def test_real_root_can_adopt_exact_equipment_from_another_quest_without_new_assets(runtime):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    origin, destination = _quest(runtime, "equipment-origin"), _quest(runtime, "equipment-adopter")
    equipment = _environment(graph, quest_ref=origin.quest_ref)
    assets_before = {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()}
    gateway = SemanticMcpGateway((
        *environment_operations(graph, agent),
        effects_reconcile_operation(agent_runtime=agent, research_graph=graph),
    ))
    channel = _channel(gateway, _scope(runtime, quest_ref=destination.quest_ref, root_kind="idea"))

    assert _call(gateway, channel, "page")["structuredContent"]["items"] == []
    assert _call(gateway, channel, "read", environment_ref=equipment["environment_ref"])["structuredContent"]["status"] == "not_found"
    usage = _accepted(_call(gateway, channel, "reference", effect_id="adopt-equipment",
        environment_ref=equipment["environment_ref"], question_ref=destination.question_ref,
        purpose="Reuse the same recording station, subject to booking and calibration."))

    assert usage["environment_ref"] == equipment["environment_ref"]
    assert _accepted(_call(gateway, channel, "read", environment_ref=equipment["environment_ref"]))["environment_ref"] == equipment["environment_ref"]
    assert [item["environment_ref"] for item in _call(gateway, channel, "page")["structuredContent"]["items"]] == [equipment["environment_ref"]]
    origin_read = graph.query_environment(equipment["environment_ref"], quest_ref=origin.quest_ref)
    assert origin_read["derived"] == [] and origin_read["derived_count"] == 0 and origin_read["reference_count"] == 0
    assert {k: v for k, v in origin_read.items() if k not in {"derived", "derived_count", "reference_count"}} == equipment
    assert graph.query_environments()["total"] == 1
    assert {item.version_ref for item in runtime.owners.research_memory.query_asset_inventory()} == assets_before


def test_cross_quest_digital_adoption_needs_every_binding_and_keeps_exact_shared_content(runtime):
    from meta_research.research_content import read_content

    graph, memory, agent = runtime.owners.research_graph, runtime.owners.research_memory, runtime.owners.agent_runtime
    origin, destination = _quest(runtime, "digital-origin"), _quest(runtime, "digital-adopter")
    bindings = [_asset(runtime, content=content, key=key) for key, content in
                (("simulator", b"Original simulator"), ("configuration", b"Original configuration"))]
    for index, binding in enumerate(bindings):
        graph.accept_asset_role(binding=binding, role="evidence", quest_ref=origin.quest_ref,
            idempotency_key=f"digital-origin-{index}")
    environment = _environment(graph, quest_ref=origin.quest_ref, selections=[{"version_ref": item.version_ref, "path": None} for item in bindings])
    assets_before = {item.version_ref for item in memory.query_asset_inventory()}
    gateway = SemanticMcpGateway((
        *environment_operations(graph, agent),
        effects_reconcile_operation(agent_runtime=agent, research_graph=graph),
    ))
    channel = _channel(gateway, _scope(runtime, quest_ref=destination.quest_ref, root_kind="idea"))
    payload = dict(effect_id="adopt-digital", environment_ref=environment["environment_ref"],
        question_ref=destination.question_ref, purpose="Use the accepted original simulator and configuration")
    graph.accept_asset_role(binding=bindings[0], role="evidence", quest_ref=destination.quest_ref,
        idempotency_key="adopt-first-binding")
    rejected = _call(gateway, channel, "reference", **payload)
    assert rejected.get("isError") and "asset_quest_scope_invalid" in str(rejected)
    assert graph.query_environments(question_ref=destination.question_ref)["total"] == 0
    with pytest.raises(OwnerConflict, match="asset_quest_scope_invalid"):
        graph.reference_environment(**{key: value for key, value in payload.items() if key != "effect_id"},
            idempotency_key="direct-incomplete-adoption")
    graph.accept_asset_role(binding=bindings[1], role="evidence", quest_ref=destination.quest_ref,
        idempotency_key="adopt-second-binding")
    with pytest.raises(OwnerConflict, match="content_source_unbound"):
        read_content(graph, memory, quest_ref=destination.quest_ref,
            source_ref=environment["environment_ref"], version_ref=bindings[0].version_ref)
    accepted = _call(gateway, channel, "reference", **payload)
    _accepted(accepted)
    assert _call(gateway, channel, "reference", **payload)["structuredContent"] == accepted["structuredContent"]
    assert _accepted(_call(gateway, channel, "read", environment_ref=environment["environment_ref"]))["environment_ref"] == environment["environment_ref"]
    for binding, expected in zip(bindings, ("Original simulator", "Original configuration")):
        page = read_content(graph, memory, quest_ref=destination.quest_ref,
            source_ref=environment["environment_ref"], version_ref=binding.version_ref)
        assert page["version_ref"] == binding.version_ref
        assert page["asset_ref"] == binding.asset_ref
        assert "asset_binding" not in page
        assert page["text"] == expected
    assert [item["environment_ref"] for item in graph.query_environments()["items"]] == [environment["environment_ref"]]
    assert {item.version_ref for item in memory.query_asset_inventory()} == assets_before


def test_damaged_reference_cannot_make_another_quests_resource_visible(runtime):
    graph = runtime.owners.research_graph
    origin, destination = _quest(runtime, "proof-origin"), _quest(runtime, "proof-adopter")
    environment = _environment(graph, quest_ref=origin.quest_ref)
    usage = graph.reference_environment(environment_ref=environment["environment_ref"],
        question_ref=destination.question_ref, idempotency_key="proof-adoption")
    with runtime._database.write() as connection:
        connection.execute(text("UPDATE rg_environment_references SET receipt_hash=:hash "
            "WHERE environment_reference_ref=:ref"),
            {"hash": "0" * 64, "ref": usage["environment_reference_ref"]})
    with pytest.raises(OwnerConflict, match="environment_receipt_invalid"):
        graph.query_environment(environment["environment_ref"], quest_ref=destination.quest_ref)
    with pytest.raises(OwnerConflict, match="environment_receipt_invalid"):
        graph.query_environments(quest_ref=destination.quest_ref)
    origin_read = graph.query_environment(environment["environment_ref"], quest_ref=origin.quest_ref)
    assert origin_read["derived"] == [] and origin_read["derived_count"] == 0 and origin_read["reference_count"] == 0
    assert {k: v for k, v in origin_read.items() if k not in {"derived", "derived_count", "reference_count"}} == environment


def test_recovered_real_root_reconciles_both_effect_families_without_duplicate_snapshots(runtime):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    question = _quest(runtime, "recovery")
    gateway = create_semantic_owner_gateway(
        research_graph=graph,
        agent_runtime=agent,
        advancement_engine_snapshot=lambda: {},
        research_memory_snapshot=lambda: {},
        human_collaboration_snapshot=lambda: {},
    )
    first_scope = _scope(runtime, quest_ref=question.quest_ref, root_kind="idea")
    old = _channel(gateway, first_scope)
    arguments = dict(effect_id="lost-response", semantic_key="recovery:eeg", name="EEG equipment",
        meaning="Existing equipment available by booking", source="Laboratory B, EEG-7")
    created = _call(gateway, old, "register", **arguments)
    resource = _accepted(created)
    reference_arguments = dict(effect_id="lost-response", environment_ref=resource["environment_ref"],
        question_ref=question.question_ref, purpose="Future observational study")
    used = _call(gateway, old, "reference", **reference_arguments)
    usage = _accepted(used)
    next_scope = _scope(runtime, quest_ref=question.quest_ref, generation=2, root_kind="idea")
    current = _channel(gateway, next_scope)
    assert _call(gateway, old, "effects.reconcile", operation_id="research_graph.environments.register", effect_id="lost-response").get("isError")
    for action, original, payload in (("register", created, arguments), ("reference", used, reference_arguments)):
        reconciled = _call(gateway, current, "effects.reconcile", operation_id="research_graph.environments." + action, effect_id="lost-response")
        assert reconciled["structuredContent"] == original["structuredContent"]
        assert _call(gateway, current, action, **payload)["structuredContent"] == original["structuredContent"]
    assert _accepted(_call(gateway, current, "read", environment_reference_ref=usage["environment_reference_ref"])) == usage
    assert [item["environment_reference_ref"] for item in _call(gateway, current, "page", question_ref=question.question_ref)["structuredContent"]["items"]] == [usage["environment_reference_ref"]]
    assert graph.query_environments(semantic_key="recovery:eeg")["total"] == 1
    changed = _call(gateway, current, "register", **{**arguments, "meaning": "A different request"})
    assert changed.get("isError") and "environment_idempotency_conflict" in str(changed)
    other_scope = _scope(runtime, quest_ref=question.quest_ref, run_ref="other-companion", root_ref="other-root", root_kind="idea")
    unrelated = _call(gateway, _channel(gateway, other_scope), "effects.reconcile", operation_id="research_graph.environments.register", effect_id="lost-response")
    assert unrelated["structuredContent"]["status"] == "not_applied"


def test_accepted_target_environment_and_dataset_share_content_and_actual_run(accepted_research):
    from meta_research.research_content import read_content
    from test_research_datasets import _dataset

    runtime, own, _, _, _, refs = accepted_research
    graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
    facts = graph.query_target_formal_results(refs["target"])
    artifact = next(item for fact in facts for item in fact["run_artifacts"] if item["role"] == "data_asset")
    binding = memory.query_asset_version(artifact["version_ref"]).as_binding()
    with runtime._database.read() as connection:
        before = connection.execute(text("SELECT count(*) FROM rm_asset_versions")).scalar_one()
    dataset = _dataset(graph, "environment-fixtures", binding=binding, quest_ref=own.quest_ref)
    environment = _environment(graph, key="completed-environment", quest_ref=own.quest_ref,
        semantic_key="simulator:retained-fixtures", source=refs["target"],
        selections=[{"version_ref": binding.version_ref, "path": None}], meaning="Retained simulation fixtures from the actual completed work.")
    usage = graph.reference_environment(environment_ref=environment["environment_ref"],
        question_ref=own.question_ref, research_ref=refs["run"], purpose="Reuse the existing simulator fixtures",
        idempotency_key="completed-environment-usage")
    assert usage["research_ref"] == refs["run"]
    assert environment["asset_bindings"] == dataset["asset_bindings"] == [binding.as_dict()]
    page = read_content(graph, memory, quest_ref=own.quest_ref,
        source_ref=environment["environment_ref"], version_ref=binding.version_ref)
    assert page["version_ref"] == binding.version_ref
    assert page["asset_ref"] == binding.asset_ref
    assert "asset_binding" not in page
    assert page["text"] in {"36\n", "169\n"}
    assert graph.query_target_formal_results(refs["target"]) == facts
    with runtime._database.read() as connection:
        assert connection.execute(text("SELECT count(*) FROM rm_asset_versions")).scalar_one() == before
