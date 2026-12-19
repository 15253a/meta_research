from test_research_datasets import _runtime, _quest, _asset, _dataset
from test_dataset_effect_scope_recovery import _scope, _channel, _call
from meta_research.semantic_mcp import SemanticMcpGateway
from meta_research.semantic_owner_gateway import _dataset_operations, effects_reconcile_operation


def test_quest_dataset_discovery_and_effects_require_existing_asset_origin(tmp_path):
    runtime = _runtime(tmp_path / "scope")
    try:
        graph = runtime.owners.research_graph
        one, two = _quest(runtime, "one"), _quest(runtime, "two")
        asset = _asset(runtime)
        graph.accept_asset_role(binding=asset, role="evidence", quest_ref=one.quest_ref,
                                idempotency_key="origin")
        dataset = _dataset(graph, binding=asset, quest_ref=one.quest_ref)
        graph.reference_dataset(dataset_ref=dataset["dataset_ref"],
                                question_ref=one.question_ref, purpose="Reusable observations", idempotency_key="usage")
        gateway = SemanticMcpGateway((
            *_dataset_operations(graph, runtime.owners.agent_runtime),
            effects_reconcile_operation(
                agent_runtime=runtime.owners.agent_runtime,
                research_graph=graph,
            ),
        ))
        own = _channel(gateway, _scope(runtime, quest_ref=one.quest_ref, run_ref="one", root_ref="one-root", root_kind="idea"))
        foreign = _channel(gateway, _scope(runtime, quest_ref=two.quest_ref, run_ref="two", root_ref="two-root", root_kind="idea"))
        assert _call(gateway, own, "page", query="Qualitative")["structuredContent"]["items"][0]["dataset_ref"] == dataset["dataset_ref"]
        assert _call(gateway, foreign, "page", query="Qualitative")["structuredContent"]["items"] == []
        assert _call(gateway, foreign, "read", dataset_ref=dataset["dataset_ref"])["structuredContent"]["status"] == "not_found"
        bad = _call(gateway, foreign, "reference", effect_id="launder", dataset_ref=dataset["dataset_ref"], question_ref=two.question_ref)
        assert bad.get("isError"), bad
        bad = _call(gateway, foreign, "register", effect_id="launder-register", semantic_key="study:foreign", name="Foreign", meaning="cannot import another Quest", selections=[{"version_ref": asset.version_ref, "path": None}])
        assert bad.get("isError"), bad
        other_asset = _asset(runtime, content=b"Different Quest material", key="other")
        graph.accept_asset_role(binding=other_asset, role="evidence", quest_ref=two.quest_ref, idempotency_key="other-origin")
        bad = _call(gateway, foreign, "register", effect_id="launder-lineage",
                    semantic_key="study:launder-lineage", name="Laundered",
                    meaning="Cannot launder the first Quest's source",
                    selections=[{"version_ref": other_asset.version_ref, "path": None}],
                    source_dataset_refs=[dataset["dataset_ref"]],
                    processing="Cannot launder the first Quest's source")
        assert bad.get("isError"), bad
        assert graph.query_datasets(question_ref=two.question_ref, quest_ref=two.quest_ref)["items"] == []
    finally:
        runtime.close()
