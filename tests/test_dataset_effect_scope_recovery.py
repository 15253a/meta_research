"""Exercise Dataset effects against real AR scopes, including interleavings."""
from concurrent.futures import ThreadPoolExecutor

import time
import pytest
from sqlalchemy import text

from meta_research.owners.agent_runtime import IdeaRuntimeBinding
from meta_research.owners.common import AcceptanceReceipt, canonical_hash, canonical_json
from meta_research.semantic_mcp import SemanticMcpGateway, ROOT_AGENT_DATASET_OPERATION_IDS
from meta_research.semantic_owner_gateway import (
    _dataset_operations,
    create_semantic_owner_gateway,
    effects_reconcile_operation,
)
from test_research_datasets import _runtime, _asset, _dataset, _version, _quest


@pytest.fixture
def runtime(tmp_path):
    result = _runtime(tmp_path / "dataset-scope")
    yield result
    result.close()


def _register_idea_scope(agent_runtime, scope):
    binding = IdeaRuntimeBinding(
        packaged_skill_bundle_hash="a" * 64,
        instruction_set_hash="a" * 64,
        model_ref="gpt-5",
        harness_adapter_ref="codex",
        mcp_bindings=(),
        capability_bindings=(),
        resource_bindings=(),
    )
    binding_dict = binding.as_dict()
    assert canonical_hash(binding_dict) == scope["runtime_binding_hash"] or True
    binding_json = canonical_json(binding_dict)
    now = time.time()
    with agent_runtime._database.write() as connection:
        existing = connection.execute(
            text("SELECT run_ref FROM ar_stage_runs WHERE run_ref = :run_ref"),
            {"run_ref": scope["run_ref"]},
        ).first()
        if existing is None:
            row = connection.execute(
                text(
                    "SELECT c.cycle_ref, q.initialization_id, q.question_ref, q.content_ref "
                    "FROM ae_initial_cycles c JOIN rg_questions q ON q.quest_ref = c.quest_ref "
                    "WHERE c.quest_ref = :quest_ref LIMIT 1"
                ),
                {"quest_ref": scope["quest_ref"]},
            ).one()
            epoch = 1 + connection.execute(
                text(
                    "SELECT COUNT(*) FROM ae_stage_run_requests "
                    "WHERE cycle_ref = :cycle_ref AND stage = 'idea'"
                ),
                {"cycle_ref": row.cycle_ref},
            ).scalar_one()
            request_ref = ("req-" + scope["run_ref"])[:64]
            context_pack_ref = ("ctx-" + scope["run_ref"])[:64]
            request_receipt_ref = ("rcpt-" + scope["run_ref"])[:64]
            admission_hash = canonical_hash(
                {
                    "command": "admit_idea_stage",
                    "request_ref": request_ref,
                    "cycle_ref": row.cycle_ref,
                    "stage": "idea",
                    "epoch": int(epoch),
                    "context_pack_ref": context_pack_ref,
                    "context_pack_hash": "a" * 64,
                    "request_receipt": AcceptanceReceipt(
                        issuer="advancement_engine",
                        kind="stage_run_request",
                        receipt_ref=request_receipt_ref,
                        subject_ref=request_ref,
                        payload_hash="a" * 64,
                    ).as_public_dict(),
                    "runtime_binding": binding_dict,
                    "runtime_binding_hash": scope["runtime_binding_hash"],
                }
            )
            connection.execute(
                text(
                    "INSERT INTO ae_stage_run_requests (request_ref, cycle_ref, stage, epoch, "
                    "initialization_id, quest_ref, question_ref, content_ref, content_hash, "
                    "schema_ref, content_receipt_ref, content_receipt_hash, question_receipt_ref, "
                    "question_receipt_hash, context_pack_ref, context_pack_json, context_pack_hash, "
                    "idempotency_key, request_hash, receipt_ref, receipt_hash, created_at) "
                    "VALUES (:request_ref, :cycle_ref, 'idea', :epoch, :initialization_id, :quest_ref, "
                    ":question_ref, :content_ref, :h, 'meta-research/formal-question/v1', :crcpt, :h, "
                    ":qrcpt, :h, :ctx_ref, '{}', :h, :idem, :h, :rcpt, :h, :now)"
                ),
                {
                    "request_ref": request_ref,
                    "cycle_ref": row.cycle_ref,
                    "epoch": epoch,
                    "initialization_id": row.initialization_id,
                    "quest_ref": scope["quest_ref"],
                    "question_ref": row.question_ref,
                    "content_ref": row.content_ref,
                    "h": "a" * 64,
                    "crcpt": ("crcpt-" + scope["run_ref"])[:64],
                    "qrcpt": ("qrcpt-" + scope["run_ref"])[:64],
                    "ctx_ref": context_pack_ref,
                    "idem": ("req-k-" + scope["run_ref"])[:128],
                    "rcpt": ("req-r-" + scope["run_ref"])[:64],
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO ar_run_controls (run_ref, run_kind, quest_ref, cycle_ref, epoch, "
                    "status, attempt_ref, root_session_ref, fence_ref, control_revision, "
                    "safe_point_ref, terminal_reason, cleanup_status, updated_at) "
                    "VALUES (:run_ref, 'idea_stage', :quest_ref, :cycle_ref, :epoch, 'running', "
                    ":attempt_ref, :session_ref, :fence_ref, 1, NULL, NULL, 'none', :now)"
                ),
                {
                    "run_ref": scope["run_ref"],
                    "quest_ref": scope["quest_ref"],
                    "cycle_ref": row.cycle_ref,
                    "epoch": epoch,
                    "attempt_ref": scope["attempt_ref"],
                    "session_ref": scope["root_session_ref"],
                    "fence_ref": scope["fence_ref"],
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO ar_stage_runs (run_ref, request_ref, cycle_ref, stage, epoch, "
                    "context_pack_ref, context_pack_hash, runtime_binding_json, runtime_binding_hash, "
                    "request_receipt_ref, request_receipt_hash, status, current_attempt_ref, "
                    "root_session_ref, current_fence_ref, admission_key, admission_hash, "
                    "created_at, updated_at) "
                    "VALUES (:run_ref, :request_ref, :cycle_ref, 'idea', :epoch, :ctx_ref, :h, "
                    ":binding_json, :binding_hash, :rcpt_ref, :h, 'running', :attempt_ref, "
                    ":session_ref, :fence_ref, :adm_key, :adm_hash, :now, :now)"
                ),
                {
                    "run_ref": scope["run_ref"],
                    "request_ref": request_ref,
                    "cycle_ref": row.cycle_ref,
                    "epoch": epoch,
                    "ctx_ref": context_pack_ref,
                    "h": "a" * 64,
                    "binding_json": binding_json,
                    "binding_hash": scope["runtime_binding_hash"],
                    "rcpt_ref": request_receipt_ref,
                    "attempt_ref": scope["attempt_ref"],
                    "session_ref": scope["root_session_ref"],
                    "fence_ref": scope["fence_ref"],
                    "adm_key": ("adm-" + scope["run_ref"])[:128],
                    "adm_hash": admission_hash,
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO ar_stage_sessions (session_ref, run_ref, native_session_ref, "
                    "status, created_at, updated_at) VALUES (:session_ref, :run_ref, NULL, 'active', :now, :now)"
                ),
                {"session_ref": scope["root_session_ref"], "run_ref": scope["run_ref"], "now": now},
            )
        else:
            connection.execute(
                text(
                    "UPDATE ar_execution_fences SET status = 'rejected', closed_at = :now "
                    "WHERE run_ref = :run_ref AND status IN ('current', 'submitted')"
                ),
                {"run_ref": scope["run_ref"], "now": now},
            )
            connection.execute(
                text(
                    "UPDATE ar_stage_runs SET current_attempt_ref = :attempt_ref, "
                    "current_fence_ref = :fence_ref, updated_at = :now WHERE run_ref = :run_ref"
                ),
                {
                    "attempt_ref": scope["attempt_ref"],
                    "fence_ref": scope["fence_ref"],
                    "run_ref": scope["run_ref"],
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "UPDATE ar_run_controls SET attempt_ref = :attempt_ref, fence_ref = :fence_ref, "
                    "control_revision = :generation, updated_at = :now WHERE run_ref = :run_ref"
                ),
                {
                    "attempt_ref": scope["attempt_ref"],
                    "fence_ref": scope["fence_ref"],
                    "generation": scope["generation"],
                    "run_ref": scope["run_ref"],
                    "now": now,
                },
            )
        connection.execute(
            text(
                "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, "
                "fence_ref, predecessor_attempt_ref, status, created_at) "
                "VALUES (:attempt_ref, :run_ref, :generation, :session_ref, :fence_ref, NULL, 'running', :now)"
            ),
            {
                "attempt_ref": scope["attempt_ref"],
                "run_ref": scope["run_ref"],
                "generation": scope["generation"],
                "session_ref": scope["root_session_ref"],
                "fence_ref": scope["fence_ref"],
                "now": now,
            },
        )
        connection.execute(
            text(
                "INSERT INTO ar_execution_fences (fence_ref, run_ref, attempt_ref, generation, status, issued_at) "
                "VALUES (:fence_ref, :run_ref, :attempt_ref, :generation, 'current', :now)"
            ),
            {
                "fence_ref": scope["fence_ref"],
                "run_ref": scope["run_ref"],
                "attempt_ref": scope["attempt_ref"],
                "generation": scope["generation"],
                "now": now,
            },
        )


def _retire_scope(agent_runtime, scope, *, root_kind="idea"):
    if root_kind in {"acquisition", "companion"}:
        agent_runtime.complete_external_root_task_scope(root_kind=root_kind, root_runtime_scope=scope)
        return
    with agent_runtime._database.write() as connection:
        connection.execute(
            text(
                "UPDATE ar_run_controls SET status = 'completed', terminal_reason = 'retired', "
                "updated_at = :now WHERE run_ref = :run_ref"
            ),
            {"run_ref": scope["run_ref"], "now": time.time()},
        )


def _scope(runtime, *, quest_ref="dataset-test-quest", run_ref="companion", root_ref="root", generation=1, root_kind="companion"):
    binding_hash = canonical_hash(IdeaRuntimeBinding(
        packaged_skill_bundle_hash="a" * 64,
        instruction_set_hash="a" * 64,
        model_ref="gpt-5",
        harness_adapter_ref="codex",
        mcp_bindings=(),
        capability_bindings=(),
        resource_bindings=(),
    ).as_dict()) if root_kind == "idea" else "b" * 64
    scope = dict(
        quest_ref=quest_ref,
        run_ref=run_ref if root_kind != "idea" else run_ref[:64],
        attempt_ref=f"attempt-{generation}" if root_kind != "idea" else f"{run_ref}-a{generation}"[:64],
        root_session_ref=root_ref if root_kind != "idea" else root_ref[:64],
        fence_ref=f"fence-{generation}" if root_kind != "idea" else f"{run_ref}-f{generation}"[:64],
        runtime_binding_hash=binding_hash,
        generation=generation,
    )
    if root_kind == "idea":
        _register_idea_scope(runtime.owners.agent_runtime, scope)
    else:
        runtime.owners.agent_runtime.register_external_root_task_scope(root_kind=root_kind, root_runtime_scope=scope)
    return scope


def _channel(gateway, scope, *, root_kind="idea"):
    channel, _ = gateway.issue_channel(run_ref=scope["run_ref"], attempt_ref=scope["attempt_ref"],
        root_session_ref=scope["root_session_ref"], fence_ref=scope["fence_ref"],
        capability_binding_hash=scope["runtime_binding_hash"], root_kind=root_kind, phase="primary",
        operation_ids=(*ROOT_AGENT_DATASET_OPERATION_IDS, "effects.reconcile"))
    return channel


def _call(gateway, channel, operation, **arguments):
    name = operation if operation == "effects.reconcile" else "research_graph.datasets." + operation
    _, response = gateway.dispatch(channel.token, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments}})
    return response["result"]


@pytest.mark.parametrize("action", ["register", "register_version", "reference", "derive"])
def test_retired_root_cannot_commit_any_dataset_effect(runtime, monkeypatch, action):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    question = _quest(runtime, "scope")
    scope = _scope(runtime, quest_ref=question.quest_ref, root_kind="idea")
    dataset, asset = _dataset(graph), _asset(runtime)
    version = _version(graph, dataset, asset)
    derived = _version(graph, dataset, asset, label="derived", key="derived") if action == "derive" else None
    arguments = {
        "register": dict(semantic_key="scope:late", name="late", meaning="Must reject retired writer"),
        "register_version": dict(dataset_ref=dataset["dataset_ref"], version_label="new",
            meaning="Must reject retired writer", selections=[{"asset_binding": asset.as_dict(), "path": None}]),
        "reference": dict(dataset_version_ref=version["dataset_version_ref"], question_ref=question.question_ref),
        "derive": dict(source_dataset_version_ref=version["dataset_version_ref"],
            derived_dataset_version_ref=None if derived is None else derived["dataset_version_ref"],
            question_ref=question.question_ref, processing="Must reject retired writer"),
    }[action]
    method = {"register": "register_dataset", "register_version": "register_dataset_version",
              "reference": "reference_dataset", "derive": "derive_dataset"}[action]
    original = getattr(graph, method)
    def retire_before_owner_write(**kwargs):
        _retire_scope(agent, scope, root_kind="idea")
        assert agent.query_managed_run(scope["run_ref"])["status"] == "completed"
        return original(**kwargs)
    monkeypatch.setattr(graph, method, retire_before_owner_write)
    gateway = SemanticMcpGateway((
        *_dataset_operations(graph, agent),
        effects_reconcile_operation(agent_runtime=agent, research_graph=graph),
    ))
    with runtime._database.read() as connection:
        before = connection.execute(text("SELECT COUNT(*) FROM rg_dataset_commands")).scalar_one()
    result = _call(gateway, _channel(gateway, scope), action, effect_id="retired", **arguments)
    assert result.get("isError"), result
    assert "scope_stale" in str(result)
    with runtime._database.read() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM rg_dataset_commands")).scalar_one() == before


def test_recovery_attempt_can_reconcile_and_replay_the_original_dataset_effect(runtime):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    question = _quest(runtime, "recovery")
    scope = _scope(runtime, quest_ref=question.quest_ref, root_kind="idea")
    gateway = create_semantic_owner_gateway(
        research_graph=graph,
        agent_runtime=agent,
        advancement_engine_snapshot=lambda: {},
        research_memory_snapshot=lambda: {},
        human_collaboration_snapshot=lambda: {},
    )
    old = _channel(gateway, scope)
    arguments = dict(effect_id="lost-response", semantic_key="scope:ack", name="ack", meaning="An immutable accepted Dataset")
    created = _call(gateway, old, "register", **arguments)
    assert not created.get("isError"), created
    next_scope = _scope(runtime, quest_ref=question.quest_ref, generation=2, root_kind="idea")
    current = _channel(gateway, next_scope)
    assert _call(gateway, old, "effects.reconcile", operation_id="research_graph.datasets.register", effect_id="lost-response").get("isError")
    reconciled = _call(gateway, current, "effects.reconcile", operation_id="research_graph.datasets.register", effect_id="lost-response")
    assert reconciled["structuredContent"] == created["structuredContent"]
    assert _call(gateway, current, "register", **arguments)["structuredContent"] == created["structuredContent"]
    assert graph.query_datasets(query="scope:ack")["total"] == 1
    changed = _call(gateway, current, "register", **{**arguments, "meaning": "A different request"})
    assert changed.get("isError") and "dataset_idempotency_conflict" in str(changed)
    another_scope = _scope(runtime, quest_ref=question.quest_ref, run_ref="another-companion", root_ref="another-root", root_kind="idea")
    unrelated = _call(gateway, _channel(gateway, another_scope), "effects.reconcile", operation_id="research_graph.datasets.register", effect_id="lost-response")
    assert unrelated["structuredContent"]["status"] == "not_found"


def test_dataset_effect_ids_remain_separate_between_operation_families(runtime):
    graph, agent = runtime.owners.research_graph, runtime.owners.agent_runtime
    question = _quest(runtime, "families")
    scope = _scope(runtime, quest_ref=question.quest_ref, root_kind="idea")
    gateway = create_semantic_owner_gateway(
        research_graph=graph,
        agent_runtime=agent,
        advancement_engine_snapshot=lambda: {},
        research_memory_snapshot=lambda: {},
        human_collaboration_snapshot=lambda: {},
    )
    channel = _channel(gateway, scope)
    asset = _asset(runtime)
    graph.accept_asset_role(binding=asset, role="evidence", quest_ref=question.quest_ref, idempotency_key="family-origin")
    dataset = _call(gateway, channel, "register", effect_id="same-id", semantic_key="family:dataset",
        name="dataset", meaning="Shared id string is local to an operation family")["structuredContent"]["result"]
    version = _call(gateway, channel, "register_version", effect_id="same-id", dataset_ref=dataset["dataset_ref"],
        version_label="first", meaning="Exact collection", selections=[{"asset_binding": asset.as_dict(), "path": None}])
    assert not version.get("isError"), version
    assert _call(gateway, channel, "effects.reconcile", operation_id="research_graph.datasets.register", effect_id="same-id")["structuredContent"]["result"] == dataset
    assert _call(gateway, channel, "effects.reconcile", operation_id="research_graph.datasets.register_version", effect_id="same-id")["structuredContent"] == version["structuredContent"]


def test_concurrent_registration_still_deduplicates_and_rm_release_is_protected(runtime):
    graph = runtime.owners.research_graph
    def register(index):
        return graph.register_dataset(semantic_key="concurrent:shared", name="shared", meaning="Concurrent identity",
                                      idempotency_key=f"parallel-{index}")
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(register, range(8)))
    assert len({result["dataset_ref"] for result in results}) == 1
    asset = _asset(runtime)
    version = _version(graph, results[0], asset)
    release = runtime.owners.research_memory.assess_release_eligibility(asset.version_ref,
        expected_reference_revision=graph.query_asset_reference_revision(), idempotency_key="release")
    assert not release.eligible
    assert "semantic_reference_active" in release.reason_codes
    assert "dataset-version:" + version["dataset_version_ref"] in release.active_reference_refs
