from test_target_root_finalizer import _completion_handoff
"""Historical Baseline navigation uses accepted work and exact content readers."""
import json

import pytest
from sqlalchemy import text

from meta_research.errors import DomainRejected
from meta_research.owners.common import canonical_json, OwnerConflict
from test_root_formal_entities import _accept
from test_target_root_finalizer import _root_finalizer_fixture


@pytest.fixture
def completed_work(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    path = workspace / "outputs/result.json"
    document = json.loads(path.read_text())
    metrics = document["runs"][0]["evaluations"][0]["metrics"]
    checkpoints = [item.relative_path for item in _completion_handoff(workspace, evidence).artifacts if item.role == "checkpoint"]
    document["runs"] = [
        {
            "run_key": "spectral-diagnostic-run",
            "status": "executed",
            "summary": "spectral diagnostic run",
            "variant": {"run": "spectral-diagnostic-run"},
            "checkpoint_paths": checkpoints,
            "evaluations": [
                {"status": "executed", "summary": "calibration-assessment", "metrics": metrics},
                {"status": "executed", "metrics": metrics},
            ],
        },
        {
            "run_key": "negative-observation",
            "status": "executed",
            "summary": "negative observation run",
            "variant": {"run": "negative-observation"},
            "checkpoint_paths": checkpoints,
            "evaluations": [],
        },
    ]
    path.write_text(canonical_json(document))
    _accept(runtime, lifecycle, memory, handle, evidence)
    graph = runtime.owners.research_graph
    quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
    facts = graph.query_target_formal_results(handle.target_ref)
    variant_ref = facts[0]["variant_run"]["variant_ref"]
    with runtime._database.read() as connection:
        baseline_ref = connection.execute(
            text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
            {"ref": variant_ref},
        ).scalar_one()
    yield runtime, graph, quest, baseline_ref, variant_ref
    runtime.close()


def test_research_clues_from_actual_runs_and_assessments_find_parent_baseline(completed_work):
    _, graph, quest, baseline, _ = completed_work
    for clue in ("spectral-diagnostic-run", "calibration-assessment", "negative-observation", "result_content"):
        page = graph.query_baselines(quest_ref=quest, query=clue)
        assert [item["baseline_ref"] for item in page["items"]] == [baseline], clue
        assert page["total"] == 1 and page["next_offset"] is None


def test_registered_baseline_contract_accepts_deep_relations_and_rejects_unbound_filters(completed_work):
    from meta_research.semantic_mcp import SemanticMcpGateway
    from meta_research.semantic_owner_gateway import _baseline_operations
    from test_dataset_effect_scope_recovery import _scope
    runtime, graph, quest, baseline, variant = completed_work
    scope = _scope(runtime, quest_ref=quest)
    gateway = SemanticMcpGateway(_baseline_operations(graph, runtime.owners.agent_runtime))
    operation = 'research_graph.baselines.read'
    channel, _ = gateway.issue_channel(run_ref=scope['run_ref'], attempt_ref=scope['attempt_ref'],
        root_session_ref=scope['root_session_ref'], fence_ref=scope['fence_ref'],
        capability_binding_hash=scope['runtime_binding_hash'], root_kind='companion', phase='primary',
        operation_ids=(operation,))
    def call(arguments):
        _, response = gateway.dispatch(channel.token, {'jsonrpc':'2.0','id':1,'method':'tools/call',
            'params':{'name':operation,'arguments':arguments}})
        return response['result']
    page = call({'baseline_ref':baseline,'section':'runs','variant_ref':variant,'limit':1})
    assert not page.get('isError'), page
    contents = page['structuredContent']['result']['reusable_entities']
    run = contents['items'][0]['variant_run_ref']
    invalid = call({'baseline_ref':baseline,'variant_run_ref':run})
    assert invalid.get('isError') and 'input.invalid' in str(invalid)
    runtime.owners.agent_runtime.complete_external_root_task_scope(root_kind='companion',root_runtime_scope=scope)
    denied = call({'baseline_ref':baseline,'section':'runs'})
    assert denied.get('isError') and 'scope_stale' in str(denied)


def test_each_deep_relation_pages_independently_and_returns_callable_exact_readers(completed_work):
    runtime, graph, quest, baseline, variant = completed_work
    variants = graph.query_baseline_relations(baseline, quest_ref=quest, section="variants", limit=1)
    assert len(variants["items"]) == 1 and variants["next_offset"] == 1
    second_variant = graph.query_baseline_relations(
        baseline, quest_ref=quest, section="variants", limit=1,
        offset=variants["next_offset"], query_revision=variants["query_revision"],
    )
    assert len(second_variant["items"]) == 1 and second_variant["next_offset"] is None
    assert second_variant["items"][0]["variant_ref"] != variants["items"][0]["variant_ref"]
    runs = graph.query_baseline_relations(baseline, quest_ref=quest, section="runs", limit=1)
    first_run = runs["items"][0]
    second = graph.query_baseline_relations(baseline, quest_ref=quest,
        section="runs", limit=1, offset=runs["next_offset"], query_revision=runs["query_revision"])
    assert len(second["items"]) == 1 and second["next_offset"] is None
    assert second["items"][0]["variant_run_ref"] != first_run["variant_run_ref"]
    for item in [first_run, second["items"][0]]:
        assert item["reader"]["operation_id"] == "research_graph.formal_results.read"
        assert graph.query_formal_result_by_ref(quest_ref=quest, **item["reader"]["arguments"])
    attempts = graph.query_baseline_relations(baseline, quest_ref=quest, section="attempts", limit=1)
    assert attempts["next_offset"] == 1
    later = graph.query_baseline_relations(baseline, quest_ref=quest, section="attempts", limit=1,
        offset=attempts["next_offset"], query_revision=attempts["query_revision"])
    assert later["items"][0]["evaluation_attempt_ref"] != attempts["items"][0]["evaluation_attempt_ref"]
    assert later["next_offset"] is None
    artifacts = graph.query_baseline_relations(baseline, quest_ref=quest, section="artifacts", limit=1)
    from meta_research.research_content import read_content
    artifact = artifacts["items"][0]
    assert artifact["reader"]["operation_id"] == "research_memory.content.read"
    exact = read_content(graph, runtime.owners.research_memory, quest_ref=quest, **artifact["reader"]["arguments"])
    assert exact["version_ref"] == artifact["version_ref"]
    assert "asset_binding" not in exact
    assert "lifecycle_history" not in artifact


def test_continuation_detects_insert_delete_and_scope_change_but_not_other_owner_changes(completed_work):
    from types import SimpleNamespace
    from test_baseline_discovery_search import _baseline
    runtime, graph, quest, baseline, variant = completed_work
    _baseline(runtime, SimpleNamespace(quest_ref=quest), "newer-method", accepted_at=9999999999.0)
    first = graph.query_baselines(quest_ref=quest, limit=1)
    assert graph.query_baselines(quest_ref=quest, limit=1, offset=1)["items"][0]["baseline_ref"] == baseline
    with runtime._database.write() as connection:
        connection.execute(text("UPDATE research_graph_state SET revision=revision+1 WHERE singleton='owner'"))
    second = graph.query_baselines(quest_ref=quest, limit=1, offset=1, query_revision=first["query_revision"])
    assert second["items"][0]["baseline_ref"] == baseline
    with pytest.raises(DomainRejected) as err_scope:
        graph.query_baselines(quest_ref=quest, query="different", limit=1, offset=1,
                              query_revision=first["query_revision"])
    assert err_scope.value.code == "precondition.failed" and err_scope.value.detail_kind == "version_stale"
    inserted = _baseline(runtime, SimpleNamespace(quest_ref=quest), "inserted-method", accepted_at=9999999998.0)
    with pytest.raises(DomainRejected) as err_insert:
        graph.query_baselines(quest_ref=quest, limit=1, offset=1, query_revision=first["query_revision"])
    assert err_insert.value.code == "precondition.failed" and err_insert.value.detail_kind == "version_stale"
    refreshed = graph.query_baselines(quest_ref=quest, limit=1)
    with runtime._database.write() as connection:
        connection.execute(text("DELETE FROM rg_baseline_method_versions WHERE baseline_ref=:ref"), {"ref": inserted})
        connection.execute(text("DELETE FROM rg_experiment_baselines WHERE baseline_ref=:ref"), {"ref": inserted})
    with pytest.raises(DomainRejected) as err_delete:
        graph.query_baselines(quest_ref=quest, limit=1, offset=1, query_revision=refreshed["query_revision"])
    assert err_delete.value.code == "precondition.failed" and err_delete.value.detail_kind == "version_stale"
    relations = graph.query_baseline_relations(baseline, section="runs", quest_ref=quest, limit=1)
    with pytest.raises(DomainRejected) as err_rel:
        graph.query_baseline_relations(baseline, section="attempts", quest_ref=quest, limit=1,
            offset=1, query_revision=relations["query_revision"])
    assert err_rel.value.code == "precondition.failed" and err_rel.value.detail_kind == "version_stale"


def test_description_search_keeps_actual_run_attribution_within_multi_method_target(tmp_path):
    runtime, lifecycle, memory, authority, handle, workspace, evidence = _root_finalizer_fixture(tmp_path)
    try:
        path = workspace / "outputs/result.json"
        document = json.loads(path.read_text())
        primary = document["runs"][0]
        metrics = primary["evaluations"][0]["metrics"]
        document["runs"] = [
            {
                "run_key": "primary-method-work",
                "artifact_paths": primary.get("artifact_paths", ["logs/train.log"]),
                "checkpoint_paths": primary.get("checkpoint_paths", []),
                "evaluations": [{"status": "executed", "metrics": metrics}],
            },
            {
                "run_key": "distinct-method-work",
                "baseline": {
                    "key": "descriptive-method",
                    "version": "1",
                    "description": "independent descriptive method",
                },
                "variant": {"procedure": "count"},
                "evaluations": [],
            },
        ]
        path.write_text(canonical_json(document))
        _accept(runtime, lifecycle, memory, handle, evidence)
        graph = runtime.owners.research_graph
        quest = graph.query_target_graph(authority.stage_request_ref).quest_ref
        primary_fact = next(
            fact for fact in graph.query_target_formal_results(handle.target_ref)
            if fact["run_key"] == "primary-method-work"
        )
        with runtime._database.read() as connection:
            primary_baseline = connection.execute(
                text("SELECT baseline_ref FROM rg_experiment_variants WHERE variant_ref = :ref"),
                {"ref": primary_fact["variant_run"]["variant_ref"]},
            ).scalar_one()
        primary = graph.query_baselines(quest_ref=quest, query="primary-method-work")
        assert [item["baseline_ref"] for item in primary["items"]] == [primary_baseline]
        distinct = graph.query_baselines(quest_ref=quest, query="distinct-method-work")
        assert len(distinct["items"]) == 1
        assert distinct["items"][0]["baseline_ref"] != primary_baseline
    finally:
        runtime.close()
