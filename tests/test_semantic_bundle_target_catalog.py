from __future__ import annotations

from tool_catalog_helpers import catalog_tools

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from meta_research.bundle_protocol import (
    BundleInboxBatch,
    ContentBindingProof,
    ReceiptProof,
    TargetFrontierEntry,
    TargetLaunchAck,
    TargetLaunchRequest,
    TargetWorkHandle,
)
from meta_research.owners.common import (
    AcceptanceReceipt,
    OwnerConflict,
    OwnerSnapshot,
    canonical_hash,
)
from meta_research.owners.research_memory import (
    AcceptedImplementationRevisionContent,
)
from meta_research.semantic_owner_gateway import (
    BUNDLE_DAEMON_COMPLETION_BOUNDARIES,
    BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
    BUNDLE_TARGET_SEMANTIC_MISSING_MATRIX,
    ROOT_AGENT_SEMANTIC_OPERATION_IDS,
    TARGET_ROOT_SEMANTIC_OPERATION_IDS,
    TARGET_RUN_DAEMON_BOUNDARIES,
    TARGET_RUN_SEMANTIC_OPERATION_IDS,
    create_semantic_owner_gateway,
)


def _receipt(owner: str = "advancement_engine") -> AcceptanceReceipt:
    return AcceptanceReceipt(
        issuer=owner,
        kind="test_acceptance",
        receipt_ref=f"{owner}:receipt",
        subject_ref=f"{owner}:subject",
        payload_hash="b" * 64,
    )


def _snapshot(owner: str) -> OwnerSnapshot:
    return OwnerSnapshot(owner=owner, revision=1, facts={})


def _launch_request(target_ref: str = "target:1") -> TargetLaunchRequest:
    return TargetLaunchRequest(
        target_ref=target_ref,
        target_spec_binding=ContentBindingProof(
            subject_ref=target_ref,
            content_hash_ref="c" * 64,
        ),
        target_spec_acceptance_receipt=ReceiptProof(
            receipt_ref="rg:target-spec-receipt",
            subject_ref="c" * 64,
            verified=True,
            currentness_known=True,
            current=True,
        ),
        accepted_input_target_commit_refs=(),
        accepted_input_asset_refs=(),
        recoverable_required=True,
    )


class _FakeAdvancementEngine:
    def __init__(self) -> None:
        self.request = SimpleNamespace(
            request_ref="stage-request:1",
            cycle_ref="cycle:1",
            stage="bundle",
            epoch=3,
            context_pack_ref="context-pack:1",
            context_pack_hash="d" * 64,
            accepted_formal_plan=SimpleNamespace(
                formal_plan_ref="formal-plan:1",
                plan_document_hash="e" * 64,
            ),
            receipt=_receipt(),
        )

    def query_snapshot(self) -> OwnerSnapshot:
        return _snapshot("advancement_engine")

    def query_bundle_stage_request(self, cycle_ref: str):
        assert cycle_ref == "cycle:1"
        return self.request


class _FakeResearchMemory:
    def __init__(self) -> None:
        self.accepted_content = None
        self.accept_calls = []
        self.source_verifications = []
        self.content_verifications = []

    def query_snapshot(self) -> OwnerSnapshot:
        return _snapshot("research_memory")

    def accept_implementation_content(self, **values):
        self.accept_calls.append(values)
        request = {name: value for name, value in values.items() if name != "idempotency_key"}
        content = {
            name: request[name]
            for name in (
                "source_ref",
                "exact_version_ref",
                "implementation_revision_ref",
                "license_ref",
                "source_content_hash_ref",
                "patch_ref",
            )
        }
        content_hash = canonical_hash(content)
        self.accepted_content = AcceptedImplementationRevisionContent(
            **request,
            content=content,
            content_hash_ref=content_hash,
            accepted_at=1.0,
            source_verification_receipt=AcceptanceReceipt(
                issuer="research_memory",
                kind="reuse_source_version_verified",
                receipt_ref="rm:source-receipt",
                subject_ref=request["exact_version_ref"],
                payload_hash="3" * 64,
            ),
            content_acceptance_receipt=AcceptanceReceipt(
                issuer="research_memory",
                kind="implementation_revision_content_accepted",
                receipt_ref="rm:content-receipt",
                subject_ref=content_hash,
                payload_hash="4" * 64,
            ),
        )
        return self.accepted_content

    def query_implementation_content(self, implementation_revision_ref: str):
        if (
            self.accepted_content is None
            or self.accepted_content.implementation_revision_ref
            != implementation_revision_ref
        ):
            return None
        return self.accepted_content

    def verify_reuse_source_version(self, **values) -> None:
        self.source_verifications.append(values)
        accepted = self.accepted_content
        if accepted is None or any(
            values[name] != getattr(accepted, name)
            for name in (
                "source_ref",
                "exact_version_ref",
                "implementation_revision_ref",
                "license_ref",
                "source_content_hash_ref",
                "patch_ref",
            )
        ) or (
            values["receipt_ref"]
            != accepted.source_verification_receipt.receipt_ref
            or values["receipt_subject_ref"]
            != accepted.source_verification_receipt.subject_ref
        ):
            raise OwnerConflict("reuse_source_version_receipt_invalid")

    def verify_implementation_content(self, **values) -> None:
        self.content_verifications.append(values)
        accepted = self.accepted_content
        if accepted is None or any(
            values[name] != getattr(accepted, name)
            for name in (
                "source_ref",
                "exact_version_ref",
                "implementation_revision_ref",
                "license_ref",
                "source_content_hash_ref",
                "patch_ref",
            )
        ) or (
            values["content_hash_ref"] != accepted.content_hash_ref
            or values["receipt_ref"]
            != accepted.content_acceptance_receipt.receipt_ref
            or values["receipt_subject_ref"]
            != accepted.content_acceptance_receipt.subject_ref
        ):
            raise OwnerConflict("implementation_content_receipt_invalid")


class _FakeResearchGraph:
    def __init__(self) -> None:
        self.launch_queries = 0

    def query_snapshot(self) -> OwnerSnapshot:
        return _snapshot("research_graph")

    def query_target_launch_request(self, target_ref: str) -> TargetLaunchRequest:
        self.launch_queries += 1
        return _launch_request(target_ref)

class _FakeAgentRuntime:
    def __init__(self) -> None:
        self.scope_checks = 0
        self.stale = False
        self.launch = None
        self.launch_reads = []
        self.frontier = None
        self.inbox_reads = []
        self.runtime_binding = SimpleNamespace(
            as_dict=lambda: {
                "schema_ref": "meta-research/bundle-runtime-binding/v1",
                "packaged_skill_bundle_hash": "1" * 64,
                "instruction_set_hash": "2" * 64,
                "model_ref": "model:test",
                "harness_adapter_ref": "harness:test",
                "mcp_bindings": ["mcp:test"],
                "capability_bindings": ["cap:test"],
                "resource_bindings": ["resource:test"],
            }
        )
        self.bundle_run = SimpleNamespace(
            run_ref="bundle-run:1",
            attempt_ref="bundle-attempt:1",
            root_session_ref="bundle-session:1",
            fence_ref="bundle-fence:1",
            runtime_binding_hash="a" * 64,
            runtime_binding=self.runtime_binding,
            status="running",
        )

    def query_snapshot(self) -> OwnerSnapshot:
        return _snapshot("agent_runtime")

    def verify_bundle_runtime_scope(self, **values) -> None:
        self.scope_checks += 1
        if self.stale:
            raise OwnerConflict("bundle_runtime_scope_stale")
        assert values == {
            "run_ref": "bundle-run:1",
            "attempt_ref": "bundle-attempt:1",
            "root_session_ref": "bundle-session:1",
            "fence_ref": "bundle-fence:1",
            "runtime_binding_hash": "a" * 64,
        }

    def query_managed_run(self, run_ref: str):
        assert run_ref == "bundle-run:1"
        return {
            "run_ref": run_ref,
            "run_kind": "bundle_stage",
            "cycle_ref": "cycle:1",
            "attempt_ref": "bundle-attempt:1",
            "root_session_ref": "bundle-session:1",
            "fence_ref": "bundle-fence:1",
        }

    def query_bundle_stage_run(self, request_ref: str):
        assert request_ref == "stage-request:1"
        return self.bundle_run

    def query_bundle_dispatch_decisions(self, run_ref: str):
        assert run_ref == "bundle-run:1"
        return (
            SimpleNamespace(
                decision_ref="dispatch:1",
                run_ref="bundle-run:1",
                attempt_ref="bundle-attempt:1",
                fence_ref="bundle-fence:1",
                action="dispatch",
                selected_target_refs=("target:other", "target:1"),
            ),
        )

    def query_admitted_target_launch(self, target_ref: str):
        assert target_ref == "target:1"
        self.launch_reads.append(target_ref)
        return self.launch

    def query_target_frontier_entry(self, target_ref: str):
        assert target_ref == "target:1"
        return self.frontier

    def read_bundle_inbox(self, **values):
        self.inbox_reads.append(values)
        return BundleInboxBatch(
            after_cursor=4,
            next_cursor=4,
            generation=2,
            notices=(),
        )


class _FakeTargetAgent:
    def __init__(self, runtime: _FakeAgentRuntime) -> None:
        self._runtime = runtime

    def verify_target_semantic_context(self, **values):
        if values != {
            "target_ref": "target:1",
            "run_ref": "bundle-run:1",
            "attempt_ref": "bundle-attempt:1",
            "root_session_ref": "bundle-session:1",
            "fence_ref": "bundle-fence:1",
            "capability_binding_hash": "a" * 64,
        }:
            raise OwnerConflict("target_semantic_context_invalid")
        return ContentBindingProof(
            subject_ref="implementation:fake",
            content_hash_ref="f" * 64,
        )

    def verify_current_target_run_handle(self, handle):
        frontier = self._runtime.frontier
        if frontier is None or frontier.current_handle != handle:
            raise OwnerConflict("target_run_harness_identity_invalid")
        return handle


def _gateway():
    graph = _FakeResearchGraph()
    advancement = _FakeAdvancementEngine()
    memory = _FakeResearchMemory()
    runtime = _FakeAgentRuntime()
    target_agent = _FakeTargetAgent(runtime)
    gateway = create_semantic_owner_gateway(
        research_graph=graph,
        advancement_engine=advancement,
        research_memory=memory,
        agent_runtime=runtime,
        human_collaboration_snapshot=lambda: _snapshot("human_collaboration"),
        human_collaboration=SimpleNamespace(
            query_research_help_page=lambda **values: {"items": [], "next_cursor": None},
            query_human_request=lambda request_ref: None,
        ),
        target_run_agent=target_agent,
    )
    return gateway, graph, memory, runtime


def _issue(gateway, operation_ids, *, root_kind="bundle"):
    connection, _binding = gateway.issue_channel(
        run_ref="bundle-run:1",
        attempt_ref="bundle-attempt:1",
        root_session_ref="bundle-session:1",
        fence_ref="bundle-fence:1",
        capability_binding_hash="a" * 64,
        operation_ids=operation_ids,
        root_kind=root_kind,
        phase="primary",
    )
    return connection


def _call(gateway, connection, operation_id: str, arguments: dict[str, object]):
    status, response = gateway.dispatch(
        connection.token,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": operation_id, "arguments": arguments},
        },
    )
    assert status == 200
    assert response is not None
    return response["result"]


def test_bundle_and_target_catalogs_contain_only_registered_reconciled_operations():
    gateway, _graph, _memory, _runtime = _gateway()
    assert set(BUNDLE_ROOT_SEMANTIC_OPERATION_IDS) <= set(gateway.operation_ids)
    assert set(TARGET_RUN_SEMANTIC_OPERATION_IDS) <= set(gateway.operation_ids)

    for operation_ids in (
        BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
        TARGET_RUN_SEMANTIC_OPERATION_IDS,
    ):
        bindings = gateway.required_bindings(operation_ids)
        by_id = {item["semantic_operation_id"]: item for item in bindings}
        for binding in bindings:
            if binding["access_mode"] != "effect":
                continue
            reconcile_id = binding["reconciliation_operation_id"]
            assert reconcile_id in by_id
            assert by_id[reconcile_id]["access_mode"] == "reconcile"


def test_every_research_root_catalog_is_registered_by_the_live_gateway():
    gateway, _graph, _memory, _runtime = _gateway()
    registered = set(gateway.operation_ids)
    for root_kind, operation_ids in ROOT_AGENT_SEMANTIC_OPERATION_IDS.items():
        missing = set(operation_ids) - registered
        assert not missing, (root_kind, sorted(missing))


@pytest.mark.parametrize("root_kind", tuple(ROOT_AGENT_SEMANTIC_OPERATION_IDS))
def test_every_native_session_can_page_the_complete_live_catalog(root_kind):
    gateway, _graph, _memory, _runtime = _gateway()
    operation_ids = ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
    connection = _issue(gateway, operation_ids, root_kind=root_kind)
    offset = 0
    catalog_hash = None
    seen = set()
    while True:
        arguments = {"view": "all_contracts", "offset": offset, "limit": 7}
        if catalog_hash is not None:
            arguments["catalog_hash"] = catalog_hash
        page = _call(gateway, connection, "tools.catalog.page", arguments)
        assert page["isError"] is False
        payload = page["structuredContent"]
        seen.update(item["operation_id"] for item in payload["items"])
        catalog_hash = payload["catalog_hash"]
        if payload["next_offset"] is None:
            break
        offset = payload["next_offset"]
    expected = set(operation_ids)
    # The complete role catalog contains the DeepFetch source operation, but
    # this fixture intentionally has no SearchSourceRegistry. A service-level
    # unavailable operation is omitted from the callable catalog page.
    if root_kind == "deepfetch":
        expected.remove("deepfetch_source_action")
    assert seen == expected
    default_page = _call(gateway, connection, "tools.catalog.page", {"view": "operations", "limit": 100})
    assert default_page["isError"] is False
    default_items = default_page["structuredContent"]["items"]
    assert all(item["callable_in_current_session"] is True for item in default_items)
    assert all(item["access_mode"] != "reconcile" for item in default_items)


def test_live_bundle_channel_gates_other_role_effect_and_reconcile():
    gateway, _graph, _memory, _runtime = _gateway()
    connection = _issue(gateway, TARGET_ROOT_SEMANTIC_OPERATION_IDS, root_kind="target")
    for operation_id in (
        "research_graph.question_relations.record",
        "research_graph.question_relations.record.reconcile",
    ):
        result = _call(gateway, connection, operation_id, {})
        assert result["isError"] is True
        assert result["structuredContent"]["code"] == "capability_unavailable"
        assert result["structuredContent"]["details"]["reason"] == "root_kind_not_owner"


def test_external_content_generation_is_owner_gated_before_provider_call():
    gateway, _graph, _memory, _runtime = _gateway()
    connection = _issue(
        gateway,
        ROOT_AGENT_SEMANTIC_OPERATION_IDS["deepfetch"],
        root_kind="deepfetch",
    )
    result = _call(
        gateway,
        connection,
        "assistant.content.generate",
        {"messages": [{"role": "user", "content": "should not run"}]},
    )
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == "capability_unavailable"
    assert result["structuredContent"]["details"]["reason"] == "root_kind_not_owner"


@pytest.mark.parametrize(
    ("operation_id", "owner_kinds"),
    (
        ("research_graph.plan_evidence.page", {"plan"}),
        ("research_graph.reasoning_context.read", {"reasoning"}),
    ),
)
def test_role_only_readers_report_owner_scope_before_handler(
    operation_id, owner_kinds
):
    gateway, _graph, _memory, _runtime = _gateway()
    connection = _issue(
        gateway,
        TARGET_ROOT_SEMANTIC_OPERATION_IDS,
        root_kind="target",
    )

    contract = _call(
        gateway,
        connection,
        "tools.contracts.read",
        {"operation_id": operation_id},
    )
    contract = contract["structuredContent"]
    assert contract["callable_in_current_session"] is False
    assert set(contract["owner_root_kinds"]) == owner_kinds
    for root_kind in owner_kinds:
        owner_connection = _issue(
            gateway,
            TARGET_ROOT_SEMANTIC_OPERATION_IDS,
            root_kind=root_kind,
        )
        owner_contract = _call(
            gateway,
            owner_connection,
            "tools.contracts.read",
            {"operation_id": operation_id},
        )
        assert owner_contract["structuredContent"]["callable_in_current_session"] is True

    default_listed = _call(
        gateway,
        connection,
        "tools.catalog.page",
        {"view": "operations", "query": operation_id},
    )
    assert all(item["operation_id"] != operation_id for item in default_listed["structuredContent"]["items"])

    listed = _call(
        gateway,
        connection,
        "tools.catalog.page",
        {"view": "all_contracts", "query": operation_id},
    )
    item = next(item for item in listed["structuredContent"]["items"] if item["operation_id"] == operation_id)
    assert item["callable_in_current_session"] is False

    rejected = _call(gateway, connection, operation_id, {})
    assert rejected["isError"] is True
    assert rejected["structuredContent"]["code"] == "capability_unavailable"
    assert rejected["structuredContent"]["details"]["reason"] == "root_kind_not_owner"


@pytest.mark.parametrize(
    ("operation_id", "arguments", "expected_path"),
    (
        ("research_graph.baselines.page", {}, ["items"]),
        ("research_graph.baselines.read", {"baseline_ref": "baseline:1"}, ["status"]),
        ("research_graph.target_formal_results.read", {"target_ref": "target:1"}, ["items"]),
        ("research_graph.formal_results.read", {"ref": "variant_run:1"}, ["status"]),
        ("research_graph.datasets.page", {}, ["kind"]),
        ("research_graph.datasets.read", {}, ["status"]),
    ),
)
def test_rg_reader_output_contract_rejects_malformed_owner_return(
    operation_id, arguments, expected_path
):
    from meta_research.semantic_mcp import SemanticMcpGateway
    from meta_research.semantic_owner_gateway import (
        _baseline_operations,
        _dataset_operations,
    )

    gateway, graph, memory, runtime = _gateway()
    operations = (
        *_baseline_operations(graph, runtime),
        *_dataset_operations(graph, runtime),
    )
    malformed = tuple(
        replace(operation, handler=lambda _context, _arguments: {})
        if operation.semantic_operation_id == operation_id else operation
        for operation in operations
    )
    gateway = SemanticMcpGateway(malformed)
    connection = _issue(gateway, (operation_id,))

    result = _call(gateway, connection, operation_id, arguments)
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == "semantic_output_schema_mismatch"
    assert result["structuredContent"]["details"]["path"] == expected_path


def test_formal_catalog_closes_commands_and_preserves_dynamic_research_content():
    gateway, _graph, _memory, _runtime = _gateway()
    operation_ids = tuple(dict.fromkeys(
        (
            *BUNDLE_ROOT_SEMANTIC_OPERATION_IDS,
            *TARGET_RUN_SEMANTIC_OPERATION_IDS,
        )
    ))
    connection = _issue(gateway, operation_ids)
    status, response = gateway.dispatch(
        connection.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert status == 200
    assert response is not None

    def assert_closed(schema: dict[str, object], opaque_paths=(), path=()) -> None:
        if path in opaque_paths:
            assert schema["type"] in ("object", ["object", "null"])
            return
        schema_type = schema.get("type")
        if schema_type == "object":
            for variant_key in ("oneOf", "anyOf", "allOf"):
                variants = schema.get(variant_key)
                if isinstance(variants, list):
                    for variant in variants:
                        assert_closed(variant, opaque_paths, path)
                    return
            assert schema.get("additionalProperties") is False
            for name, child in schema.get("properties", {}).items():
                assert_closed(child, opaque_paths, (*path, name))
        elif schema_type == "array" and "items" in schema:
            assert_closed(schema["items"], opaque_paths, (*path, "items"))

    # These operations return Owner records or bounded research content directly.
    # Name each operation so a new unconstrained output cannot silently pass.
    owner_record_outputs = {
        "research_graph.quest_goal.read",
        "research_graph.quest_goal.evolve",
        "research_graph.quest_goal.evolve.reconcile",
        "human_guidance.read",
        "human_guidance.read.reconcile",
        "human_guidance.feedback",
        "human_guidance.feedback.reconcile",
        "research_workspace.materials.discover",
        "research_workspace.materials.read",
        "research_memory.research_notes.read",
        "research_memory.stage_context.read",
        "research_memory.content.read",
        "research_memory.creation_basis.read",
        "research_workspace.materials.acquire",
        "research_workspace.materials.acquire.reconcile",
        "research_workspace.materials.copy",
        "research_workspace.materials.copy.reconcile",
        "research_workspace.materials.feedback",
        "research_workspace.materials.feedback.reconcile",
        "research_graph.literature.page",
        "research_graph.questions.page",
        "research_graph.question_history.read",
        "research_graph.question_relations.read",
        "research_graph.question_relations.record",
        "research_graph.question_relations.record.reconcile",
        "human_interaction.read",
        "human_request.responses.page",
        "human_collaboration.inputs.page",
        "human_collaboration.guidance.page",
        "human_collaboration.guidance.treatments.page",
        "research_graph.artifact_roles.adjust",
        "research_graph.artifact_roles.adjust.reconcile",
        "agent_runtime.target_run.progress",
        "assistant.content.generate",
        "deepfetch_source_action",
        *("research_memory.assets." + action for action in (
            "page", "lifecycle", "current", "intake", "intake.reconcile",
            "retire", "retire.reconcile",
        )),
        *("research_graph.datasets." + action for action in (
            "register", "register.reconcile", "register_version",
            "register_version.reconcile", "reference", "reference.reconcile",
            "derive", "derive.reconcile",
        )),
        *("research_graph.literature." + action for action in (
            "read", "register", "register.reconcile", "reference", "reference.reconcile",
        )),
        *("research_graph.environments." + action for action in (
            "page", "read", "register", "register.reconcile", "reference",
            "reference.reconcile",
        )),
    }
    opaque_inputs = {
        "research_graph.literature.register": (("metadata",), ("asset_bindings", "items")),
        "research_graph.literature.reference": (("reading_bindings", "items"),),
        "research_graph.datasets.register": (("metadata",),),
        "research_graph.datasets.register_version": (
            ("metadata",), ("asset_bindings", "items"),
            ("selections", "items", "asset_binding"),
        ),
        "research_graph.environments.register": (
            ("metadata",), ("asset_bindings", "items"),
            ("selections", "items", "asset_binding"),
        ),
        "research_memory.assets.intake": (
            ("intake", "source"),
            ("intake", "provenance"),
            ("intake", "change", "evidence_bindings", "items"),
        ),
        "research_memory.assets.intake.reconcile": (
            ("intake", "source"),
            ("intake", "provenance"),
            ("intake", "change", "evidence_bindings", "items"),
        ),
        "research_workspace.materials.acquire": (("selection",),),
        "research_workspace.materials.acquire.reconcile": (("selection",),),
        "deepfetch_source_action": (("arguments",),),
    }

    for tool in catalog_tools(gateway.dispatch, connection.token):
        try:
            # Metadata/provenance and exact Owner-issued asset bindings are
            # content payloads; their surrounding command remains closed.
            assert_closed(tool["inputSchema"], opaque_inputs.get(tool["name"], ()))
            if tool["name"] in {
                "research_memory.assets.intake",
                "research_memory.assets.intake.reconcile",
            }:
                intake = tool["inputSchema"]["properties"]["intake"]
                binding = intake["properties"]["change"]["properties"]["evidence_bindings"]["items"]
                assert set(binding["properties"]) == set(binding["required"]) == {
                    "asset_ref", "version_ref", "content_hash", "manifest_hash", "receipt",
                }
                receipt = binding["properties"]["receipt"]
                assert set(receipt["properties"]) == set(receipt["required"]) == {
                    "issuer", "kind", "receipt_ref", "subject_ref", "payload_hash",
                }
            if tool["name"] in owner_record_outputs:
                assert tool["outputSchema"] == {"type": "object"}
            else:
                # HumanRequest has a fixed receipt/scope envelope around the
                # human's open-ended resolution facts; keep checking that envelope.
                dynamic_output_paths = {
                    "research_graph.plan_evidence.page": (
                        ("page",), ("evidence_catalog", "items"),
                    ),
                    "research_graph.baselines.page": (("items", "items"),),
                    "research_graph.baselines.read": (("result",),),
                    "research_graph.target_formal_results.read": (
                        ("items", "items"), ("execution_registration",), ("resource_candidates",),
                    ),
                    "research_graph.formal_results.read": (("result",),),
                    "research_graph.datasets.page": (("items", "items"),),
                    "research_graph.datasets.read": (("result",),),
                    "research_memory.plan_evidence.read": (
                        ("source_binding",), ("selected_evidence_binding",),
                    ),
                    "research_graph.reasoning_context.read": (
                        ("accepted_question_binding",),
                        ("upstream_stage_closure", "items"),
                        ("research_context",),
                    ),
                    "research_memory.reasoning_evidence.read": (
                        ("question_literature_input",),
                        ("plan_evidence_input",),
                        ("accepted_target_commit_closures", "items"),
                    ),
                    "tools.catalog.page": (
                        ("items", "items"), ("purposes", "items"), ("topics", "items"),
                    ),
                    "tools.contracts.read": (
                        ("inputSchema",), ("outputSchema",), ("errors",),
                    ),
                }
                opaque_output = (("resolution", "facts"), ("resolution", "time_budget_approval")) if tool["name"] in {
                    "human_request.open", "human_request.open.reconcile",
                } else dynamic_output_paths.get(tool["name"], ())
                assert_closed(tool["outputSchema"], opaque_output)
        except AssertionError as error:
            raise AssertionError(tool["name"]) from error


def test_bundle_inbox_read_uses_owner_cursor_and_exact_call_scope():
    gateway, _graph, _memory, runtime = _gateway()
    operation_id = "agent_runtime.bundle_inbox.read"
    connection = _issue(gateway, (operation_id,))
    listed_status, listed = gateway.dispatch(
        connection.token,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert listed_status == 200
    tool = next(
        item
        for item in listed["result"]["tools"]
        if item["name"] == operation_id
    )
    assert tool["inputSchema"]["required"] == []
    assert tool["inputSchema"]["properties"]["limit"]["default"] == 32
    assert set(tool["inputSchema"]["properties"]) == {"limit"}
    default_result = _call(gateway, connection, operation_id, {})
    assert default_result["isError"] is False

    result = _call(gateway, connection, operation_id, {"limit": 64})
    assert result["isError"] is False
    assert result["structuredContent"] == {
        "status": "current",
        "batch": {
            "after_cursor": 4,
            "next_cursor": 4,
            "generation": 2,
            "notices": [],
        },
    }
    assert runtime.inbox_reads == [
        {
            "run_ref": "bundle-run:1",
            "attempt_ref": "bundle-attempt:1",
            "fence_ref": "bundle-fence:1",
            "limit": 32,
        },
        {
            "run_ref": "bundle-run:1",
            "attempt_ref": "bundle-attempt:1",
            "fence_ref": "bundle-fence:1",
            "limit": 64,
        },
    ]


def test_missing_matrix_is_typed_and_does_not_register_placeholder_tools():
    gateway, _graph, _memory, _runtime = _gateway()
    missing_names = {item.semantic_name for item in BUNDLE_TARGET_SEMANTIC_MISSING_MATRIX}
    assert missing_names == {
        "verify_delivered_context_pack",
        "read_formal_plan",
        "submit_implementation_roles",
        "submit_execution_input_binding",
        "accept_result_assets",
        "freeze_target_implementation_workspace",
        "accept_generic_result_assets",
        "accept_generic_formal_metric",
        "accept_generic_execution_closure",
        "complete_generic_target_handoff_and_commit",
        "transact_run",
        "report_execution_blocker",
        "propose_targets",
        "control_target_work",
        "reconcile_target_submission",
    }
    assert all(
        item.reason_code and item.required_public_interface
        for item in BUNDLE_TARGET_SEMANTIC_MISSING_MATRIX
    )
    assert not any(
        operation_id.endswith(tuple(missing_names))
        for operation_id in gateway.operation_ids
    )
    assert set(BUNDLE_DAEMON_COMPLETION_BOUNDARIES).isdisjoint(
        gateway.operation_ids
    )
    assert set(TARGET_RUN_DAEMON_BOUNDARIES).isdisjoint(gateway.operation_ids)
    assert not {
        "bundle_report",
        "record_bundle_report_disposition",
        "retire_bundle_run_for_replan",
        "activate_bundle_replan",
        "propose_bundle_stage_commit",
    } & missing_names


def test_target_work_waits_for_host_admission_and_revalidates_scope():
    gateway, _graph, _memory, runtime = _gateway()
    operation_ids = (
        "agent_runtime.target_work.request",
        "agent_runtime.target_work.request.reconcile",
    )
    connection = _issue(gateway, operation_ids)
    arguments = {
        "effect_id": "launch:1",
        "target_ref": "target:1",
        "dispatch_decision_ref": "dispatch:1",
    }
    result = _call(gateway, connection, operation_ids[0], arguments)
    assert result["isError"] is False
    assert result["structuredContent"] == {
        "status": "unknown_outcome",
        "effect_id": "launch:1",
    }
    assert runtime.launch is None
    assert runtime.scope_checks == 1

    runtime.launch = SimpleNamespace(
        request=_launch_request(),
        dispatch_decision_ref="dispatch:other",
        ack=TargetLaunchAck(
            target_ref="target:1",
            operation_ref="target-launch-operation:1",
        ),
    )
    mismatched = _call(gateway, connection, operation_ids[1], arguments)
    assert mismatched["isError"] is True
    assert mismatched["structuredContent"]["code"] == "target_work_dispatch_invalid"

    runtime.launch.dispatch_decision_ref = "dispatch:1"
    for operation_id in operation_ids:
        reconciled = _call(gateway, connection, operation_id, arguments)
        assert reconciled["isError"] is False
        assert reconciled["structuredContent"] == {
            "status": "effect_confirmed",
            "effect_id": "launch:1",
            "target_ref": "target:1",
            "operation_ref": "target-launch-operation:1",
        }
    assert runtime.scope_checks == 4


def test_bundle_handler_rejects_stale_context_before_rg_or_ar_side_effects():
    gateway, graph, _memory, runtime = _gateway()
    operation_ids = (
        "agent_runtime.target_work.request",
        "agent_runtime.target_work.request.reconcile",
    )
    connection = _issue(gateway, operation_ids)
    runtime.stale = True
    result = _call(
        gateway,
        connection,
        "agent_runtime.target_work.request",
        {
            "effect_id": "launch:stale",
            "target_ref": "target:1",
            "dispatch_decision_ref": "dispatch:1",
        },
    )
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == "semantic_call_scope_stale"
    assert graph.launch_queries == 0
    assert runtime.launch_reads == []


def test_target_handler_rereads_frontier_and_rejects_a_stale_context_identity():
    gateway, _graph, _memory, runtime = _gateway()
    handle = TargetWorkHandle(
        target_ref="target:1",
        target_run_ref="bundle-run:1",
        root_session_ref="bundle-session:1",
        execution_attempt_ref="bundle-attempt:1",
        execution_fence_ref="bundle-fence:1",
        execution_input_binding_ref="execution-input:1",
        execution_input_binding_receipt=ReceiptProof(
            receipt_ref="rg:execution-input-receipt",
            subject_ref="execution-input:1",
            verified=True,
            currentness_known=True,
            current=True,
        ),
        accepted_input_target_commit_refs=(),
        accepted_input_asset_proofs=(),
        recoverable=True,
    )
    runtime.frontier = TargetFrontierEntry(
        target_ref="target:1",
        target_spec_binding=_launch_request().target_spec_binding,
        target_spec_acceptance_receipt=(
            _launch_request().target_spec_acceptance_receipt
        ),
        state_revision=1,
        state="running",
        current_handle=handle,
        terminal_fact_ref=None,
        currentness_known=True,
        current=True,
    )
    operation_ids = ("agent_runtime.target_run.observe",)
    connection = _issue(gateway, operation_ids, root_kind="target")
    result = _call(
        gateway,
        connection,
        "agent_runtime.target_run.observe",
        {"target_ref": "target:1"},
    )
    assert result["isError"] is False
    assert json.loads(result["structuredContent"]["handle_json"]) == {
        "target_ref": "target:1",
        "target_run_ref": "bundle-run:1",
        "root_session_ref": "bundle-session:1",
        "execution_attempt_ref": "bundle-attempt:1",
        "execution_fence_ref": "bundle-fence:1",
        "execution_input_binding_ref": "execution-input:1",
        "execution_input_binding_receipt": {
            "receipt_ref": "rg:execution-input-receipt",
            "subject_ref": "execution-input:1",
            "verified": True,
            "currentness_known": True,
            "current": True,
        },
        "accepted_input_target_commit_refs": [],
        "accepted_input_asset_proofs": [],
        "recoverable": True,
    }

    runtime.frontier = replace(
        runtime.frontier,
        current_handle=replace(
            handle,
            execution_fence_ref="retired-fence:1",
        ),
    )
    rejected = _call(
        gateway,
        connection,
        "agent_runtime.target_run.observe",
        {"target_ref": "target:1"},
    )
    assert rejected["isError"] is True
    assert rejected["structuredContent"]["code"] == "semantic_call_scope_stale"


def _implementation_content_arguments(effect_id: str) -> dict[str, object]:
    return {
        "effect_id": effect_id,
        "source_ref": "source:semantic-reuse",
        "exact_version_ref": "source-version:semantic-reuse-v1",
        "implementation_revision_ref": "implementation:semantic-reuse-v1",
        "verification_evidence_ref": "evidence:semantic-reuse-pin",
    }


def test_rm_implementation_content_effect_read_and_reconcile_are_exact():
    gateway, _graph, memory, runtime = _gateway()
    operation_ids = (
        "research_memory.implementation_content.accept",
        "research_memory.implementation_content.accept.reconcile",
        "research_memory.implementation_content.read",
    )
    connection = _issue(gateway, operation_ids)
    arguments = _implementation_content_arguments("implementation:accept:1")
    accepted = _call(
        gateway,
        connection,
        "research_memory.implementation_content.accept",
        arguments,
    )
    assert accepted["isError"] is False
    result = accepted["structuredContent"]
    assert result["status"] == "effect_confirmed"
    assert result["accepted"]["source_verification_receipt"] == (
        memory.accepted_content.source_verification_receipt.as_public_dict()
    )
    assert result["accepted"]["content_acceptance_receipt"] == (
        memory.accepted_content.content_acceptance_receipt.as_public_dict()
    )
    assert memory.accept_calls[0]["idempotency_key"].startswith("mcp-effect:")
    assert runtime.scope_checks == 1

    read = _call(
        gateway,
        connection,
        "research_memory.implementation_content.read",
        {"implementation_revision_ref": "implementation:semantic-reuse-v1"},
    )
    assert read["structuredContent"]["status"] == "present"
    reconciled = _call(
        gateway,
        connection,
        "research_memory.implementation_content.accept.reconcile",
        arguments,
    )
    assert reconciled["structuredContent"] == result
    assert runtime.scope_checks == 3

    conflict_arguments = {
        **arguments,
        "verification_evidence_ref": "evidence:different-pin",
    }
    conflict = _call(
        gateway,
        connection,
        "research_memory.implementation_content.accept.reconcile",
        conflict_arguments,
    )
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["code"] == (
        "implementation_content_reconciliation_conflict"
    )


@pytest.mark.parametrize("binding", ("content_hash", "source_receipt", "content_receipt"))
def test_rm_implementation_content_reconcile_rejects_inexact_owner_bindings(binding):
    gateway, _graph, memory, runtime = _gateway()
    assert {
        "research_graph.reuse_eligibility.read",
        "research_graph.reuse_inputs.verify",
    }.isdisjoint(gateway.operation_ids)
    connection = _issue(
        gateway,
        (
            "research_memory.implementation_content.accept",
            "research_memory.implementation_content.accept.reconcile",
        ),
    )
    arguments = _implementation_content_arguments("implementation:accept:binding")
    accepted = _call(
        gateway,
        connection,
        "research_memory.implementation_content.accept",
        arguments,
    )
    assert accepted["isError"] is False
    content = memory.accepted_content
    if binding == "content_hash":
        memory.accepted_content = replace(content, content_hash_ref="f" * 64)
    elif binding == "source_receipt":
        memory.accepted_content = replace(
            content,
            source_verification_receipt=replace(
                content.source_verification_receipt,
                subject_ref="source-version:different",
            ),
        )
    else:
        memory.accepted_content = replace(
            content,
            content_acceptance_receipt=replace(
                content.content_acceptance_receipt,
                subject_ref="f" * 64,
            ),
        )

    reconciled = _call(
        gateway,
        connection,
        "research_memory.implementation_content.accept.reconcile",
        arguments,
    )
    assert reconciled["isError"] is True
    assert reconciled["structuredContent"]["code"] == (
        "implementation_content_reconciliation_conflict"
    )
    assert len(memory.accept_calls) == 1
    assert runtime.scope_checks == 2
