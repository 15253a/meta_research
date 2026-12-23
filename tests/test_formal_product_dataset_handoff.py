"""Native content.read supplies the exact RM binding for Dataset acceptance."""
from copy import deepcopy

from sqlalchemy import text

from meta_research.semantic_mcp import SemanticMcpGateway, ROOT_AGENT_DATASET_OPERATION_IDS
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from test_dataset_effect_scope_recovery import _scope
from test_dataset_research_ref_scope import accepted_research


def _channel(gateway, scope):
    channel, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind="idea", phase="primary",
        operation_ids=(*ROOT_AGENT_DATASET_OPERATION_IDS, "research_memory.content.read", "effects.reconcile"))
    return channel


def _call(gateway, channel, operation, **arguments):
    _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": operation, "arguments": arguments}})
    return response["result"]


def _accepted(response):
    assert not response.get("isError"), response
    return response["structuredContent"]


def _counts(runtime):
    with runtime._database.read() as connection:
        return tuple(connection.execute(text("SELECT COUNT(*) FROM " + table)).scalar_one()
            for table in ("rg_datasets", "rg_dataset_references", "rg_dataset_commands"))


def test_native_formal_product_read_register_reference_and_reconcile(accepted_research):
    runtime, own, foreign, _, _, refs = accepted_research
    graph, memory, agent = runtime.owners.research_graph, runtime.owners.research_memory, runtime.owners.agent_runtime
    gateway = create_semantic_owner_gateway(
        research_graph=graph,
        agent_runtime=agent,
        research_memory=memory,
        advancement_engine_snapshot=lambda: runtime.owners.advancement_engine.query_snapshot(),
        human_collaboration_snapshot=lambda: runtime.owners.human_collaboration.query_snapshot(),
    )
    scope = _scope(runtime, quest_ref=own.quest_ref, run_ref="product-handoff", root_ref="product-handoff-root", root_kind="idea")
    channel = _channel(gateway, scope)
    facts = graph.query_target_formal_results(refs["target"])
    artifact = next(item for fact in facts for item in fact["run_artifacts"] if item["role"] == "data_asset")
    version_ref = artifact["version_ref"]
    # These are the exact native child parameters observed in T14.
    args = dict(source_ref=version_ref, version_ref=version_ref, offset=0, limit=16384)
    page = _accepted(_call(gateway, channel, "research_memory.content.read", **args))
    assert page["text"] in {"36\n", "169\n"}
    assert "asset_binding" not in page
    assert "receipt" not in page
    assert page["source_ref"] == version_ref
    binding = memory.query_asset_version(version_ref).as_binding().as_dict()
    assert binding["receipt"]["subject_ref"] == version_ref
    assert binding["asset_ref"] == artifact["asset_ref"]
    assert binding["content_hash"] == artifact["content_hash"]
    assert binding["manifest_hash"] == artifact["manifest_hash"]
    before = _counts(runtime)
    invalid = _call(gateway, channel, "research_graph.datasets.register", effect_id="forged",
        semantic_key="formal-output:forged", name="Forged", meaning="Must reject legacy 10-field binding",
        selections=[{"asset_binding": binding, "path": None}])
    assert invalid.get("isError")
    assert _counts(runtime) == before
    registered = _accepted(_call(gateway, channel, "research_graph.datasets.register",
        effect_id="product-dataset", semantic_key="formal-output:bounded-observation",
        name="Retained actual observation", meaning="Unchanged real Target output",
        selections=[{"version_ref": version_ref, "path": None}]))
    dataset = registered["result"]
    for forbidden in ("payload_hash", "receipt", "receipt_hash", "asset_bindings"):
        assert forbidden not in dataset
    reference = _accepted(_call(gateway, channel, "research_graph.datasets.reference",
        effect_id="exact-reference", dataset_ref=dataset["dataset_ref"],
        question_ref=own.question_ref, research_ref=refs["target"], purpose="Reuse the actual bounded observation"))
    assert reference["result"]["dataset_ref"] == dataset["dataset_ref"]
    # Dataset source reads return the exact content without exposing internal hashes or bindings.
    dataset_page = _accepted(_call(gateway, channel, "research_memory.content.read",
        **{**args, "source_ref": dataset["dataset_ref"]}))
    assert dataset_page["text"] == page["text"]
    assert "asset_binding" not in dataset_page
    assert "receipt" not in dataset_page
    foreign_scope = _scope(runtime, quest_ref=foreign.quest_ref,
        run_ref="foreign-product-handoff", root_ref="foreign-product-handoff-root", root_kind="idea")
    foreign_channel = _channel(gateway, foreign_scope)
    before = _counts(runtime)
    denied = _call(gateway, foreign_channel, "research_memory.content.read", **args)
    assert denied.get("isError") and "scope" in str(denied)
    denied = _call(gateway, foreign_channel, "research_graph.datasets.register", effect_id="foreign-dataset",
        semantic_key="formal-output:foreign", name="Foreign", meaning="Foreign Quest cannot adopt origin",
        selections=[{"version_ref": version_ref, "path": None}])
    assert denied.get("isError") and "scope" in str(denied)
    assert _counts(runtime) == before
    next_scope = _scope(runtime, quest_ref=own.quest_ref, run_ref="product-handoff",
        root_ref="product-handoff-root", generation=2, root_kind="idea")
    assert _call(gateway, channel, "research_memory.content.read", **args).get("isError")
    assert _call(gateway, channel, "effects.reconcile",
        operation_id="research_graph.datasets.register",
        effect_id="product-dataset").get("isError")
    current = _channel(gateway, next_scope)
    assert _accepted(_call(gateway, current, "effects.reconcile",
        operation_id="research_graph.datasets.register",
        effect_id="product-dataset")) == registered
    assert _accepted(_call(gateway, current, "effects.reconcile",
        operation_id="research_graph.datasets.reference",
        effect_id="exact-reference")) == reference
    replayed_page = _accepted(_call(gateway, current, "research_memory.content.read", **args))
    assert replayed_page["text"] == page["text"]
    assert "asset_binding" not in replayed_page
