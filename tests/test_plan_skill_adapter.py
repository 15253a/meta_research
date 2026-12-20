from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from importlib.resources import files
import hashlib
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from provider_supervisor_support import closed_tree_fixture

from meta_research.idea_skill import _compile_codex_output_schema
from meta_research.owners.agent_runtime import (
    PlanRuntimeBinding,
    _stage_material_hash_matches,
)
from meta_research.owners.common import canonical_hash, canonical_json
from meta_research.plan_contract import legacy_material_plan_hash, material_plan_hash
from meta_research.plan_skill import (
    CodexPlanSkillAdapter,
    PlanSkillContractError,
    PlanSkillRequest,
    PlanSkillResult,
    PlanSkillUnavailable,
    _plan_envelope_schema,
    _validate_request,
    validate_plan_skill_result,
    _with_derived_answer_contract_hash,
)
from meta_research.semantic_owner_gateway import (
    ROOT_AGENT_SEMANTIC_OPERATION_IDS,
)


def _receipt(
    issuer: str, kind: str, receipt_ref: str, subject_ref: str, fill: str
) -> dict[str, object]:
    return {
        "status": "accepted",
        "issuer": issuer,
        "kind": kind,
        "receipt_ref": receipt_ref,
        "subject_ref": subject_ref,
        "payload_hash": fill * 64,
    }


_IDEA_SET: dict[str, object] = {
    "kind": "IdeaSet",
    "question_ref": "question:1",
    "context_pack_ref": "idea-context:1",
    "candidates": [
        {
            "candidate_key": "topology",
            "direction": "比较拓扑一致性与像素重建。",
            "rationale": "结构偏置不同。",
            "evidence_boundary": {
                "accepted_evidence_refs": [],
                "supported": "研究范围已经固定。",
                "inferred": "拓扑约束可能改善召回。",
                "unknown": "跨设备稳健性未知。",
            },
        }
    ],
    "recommendation": None,
}


_QUESTION_BINDING: dict[str, object] = {
    "initialization_id": "initialization:1",
    "quest_ref": "quest:1",
    "question_ref": "question:1",
    "content_ref": "question-content:1",
    "content_hash": "a" * 64,
    "schema_ref": "meta-research/question-content/v1",
    "content_receipt": _receipt(
        "research_memory",
        "question_content_acceptance",
        "receipt:rm-question-1",
        "question-content:1",
        "b",
    ),
    "question_receipt": _receipt(
        "research_graph",
        "root_question_acceptance",
        "receipt:rg-question-1",
        "question:1",
        "c",
    ),
}


_IDEA_BINDING: dict[str, object] = {
    "outcome_ref": "idea-set:1",
    "outcome_kind": "idea_set",
    "content_ref": "idea-content:1",
    "payload_hash": "d" * 64,
    "outcome_hash": canonical_hash(_IDEA_SET),
    "content_receipt": _receipt(
        "research_memory",
        "idea_outcome_content_acceptance",
        "receipt:rm-idea-1",
        "idea-content:1",
        "e",
    ),
    "outcome_receipt": _receipt(
        "research_graph",
        "idea_outcome_accepted",
        "receipt:rg-idea-1",
        "idea-set:1",
        "f",
    ),
    "stage_commit_ref": "stage-commit:idea-1",
    "stage_commit_receipt": _receipt(
        "advancement_engine",
        "stage_commit",
        "receipt:ae-idea-1",
        "stage-commit:idea-1",
        "1",
    ),
    "idea_set": _IDEA_SET,
}


def _context_pack() -> dict[str, object]:
    return {
        "cycle_position": {"cycle_ref": "cycle:1", "round": 1, "cycle_focus": "Compare evidence and limitations", "focus_source": {"draft_hash": "a" * 64}},
        "schema_ref": "meta-research/plan-context-pack/v1",
        "cycle_ref": "cycle:1",
        "accepted_question_binding": _QUESTION_BINDING,
        "accepted_idea_set_binding": _IDEA_BINDING,
        "evidence_catalog": [],
        "evidence_reference_revision": 0,
    }


def _runtime_binding() -> PlanRuntimeBinding:
    return PlanRuntimeBinding(
        packaged_skill_bundle_hash="1" * 64,
        instruction_set_hash="2" * 64,
        model_ref="test-model",
        harness_adapter_ref="test-harness",
        mcp_bindings=(),
        capability_bindings=("structured-output",),
        resource_bindings=("test-resource",),
    )


def _request(**changes: object) -> PlanSkillRequest:
    context_pack = _context_pack()
    values: dict[str, object] = {
        "stage_request_ref": "stage-request:plan-1",
        "cycle_ref": "cycle:1",
        "question_ref": "question:1",
        "idea_set_ref": "idea-set:1",
        "context_pack_ref": "plan-context:1",
        "context_pack_hash": canonical_hash(context_pack),
        "context_pack": context_pack,
        "accepted_question_content": {
            "objective": "哪种约束保留稀有形态？",
            "completion_criteria": "比较召回与适用边界。",
            "scope_and_constraints": "低照度、多设备。",
        },
        "accepted_idea_set": _IDEA_SET,
        "root_session_ref": "ar-session:1",
        "submission_revision": 1,
        "runtime_binding": _runtime_binding(),
    }
    values.update(changes)
    return PlanSkillRequest(**values)  # type: ignore[arg-type]


def _plan(goal: str = "比较跨设备形态召回。") -> dict[str, object]:
    answer_contract: dict[str, object] = {
        "source_question_ref": "question:1",
        "source_idea_set_ref": "idea-set:1",
        "obligations": [
            {
                "obligation_key": "cross-device",
                "statement": "确定拓扑约束是否跨设备改善形态召回。",
                "minimum_support": "至少两种设备的可复查比较。",
                "question_trace": ["unknown_statement", "answer_shape"],
                "idea_relevance": [
                    {
                        "idea_ref": "topology",
                        "role": "experiment_lens",
                        "rationale": "现有证据不足，需要形成可证伪实验语义。",
                    }
                ],
            }
        ],
    }
    answer_contract["answer_contract_hash"] = canonical_hash(answer_contract)
    return {
        "schema_ref": "meta-research/plan-document/v1",
        "kind": "PlanDocument",
        "question_ref": "question:1",
        "idea_set_ref": "idea-set:1",
        "context_pack_ref": "plan-context:1",
        "answer_contract": answer_contract,
        "evidence_reuse_set": [],
        "coverage": [
            {
                "obligation_key": "cross-device",
                "disposition": "gap",
                "evidence_uses": [],
                "insufficiency": "当前闭包没有跨设备比较。",
            }
        ],
        "gap_set": ["cross-device"],
        "experiment_briefs": [
            {
                "experiment_key": "cross-device-topology",
                "gap_obligation_keys": ["cross-device"],
                "goal": goal,
                "characteristics": "同一形态任务比较拓扑与像素目标。",
                "boundary_constraints": "固定数据划分和测量口径，改变设备域。",
                "semantic_delta": "Baseline 为像素目标，Variant 加入拓扑约束。",
                "contributing_idea_refs": ["topology"],
            }
        ],
        "idea_trace": [
            {
                "idea_ref": "topology",
                "obligation_roles": [
                    {
                        "obligation_key": "cross-device",
                        "role": "experiment_lens",
                    }
                ],
            }
        ],
        "bundle_disposition": "experiments_required",
        "evidence_accounting": [],
        "source_bindings": {
            "question_ref": "question:1",
            "idea_set_ref": "idea-set:1",
            "context_pack_ref": "plan-context:1",
            "context_pack_hash": canonical_hash(_context_pack()),
            "evidence_reference_revision": 0,
            "selected_evidence_bindings": [],
        },
    }


def _result(
    *,
    draft: dict[str, object] | None = None,
    final: dict[str, object] | None = None,
    findings: tuple[dict[str, str], ...] = (),
    dispositions: tuple[dict[str, str], ...] = (),
) -> PlanSkillResult:
    draft = draft or _plan()
    return PlanSkillResult(
        reviewed_draft=draft,
        final_plan=final or draft,


        primary_session_ref="codex-plan-primary:1",
        review_mode="advisory_unobserved",
        reviewer_agent_ref=None,
        adapter_kind="codex_cli",
    )


def test_packaged_plan_skill_is_the_runtime_authority(tmp_path) -> None:
    from meta_research.plan_skill import _plan_skill_instructions
    from test_public_guidance_delivery import _developer
    from test_root_capability_floor import _invoke_root_without_tool_activity

    package = files("meta_research.skills.plan_stage")
    source = Path(_plan_skill_instructions().split("Role skill source: ", 1)[1].splitlines()[0])
    assert source.resolve() == Path(str(package / "SKILL.md")).resolve()
    skill = source.read_text(encoding="utf-8")
    contract = (source.parent / "references" / "contract.md").read_text(
        encoding="utf-8"
    )
    operations = (source.parent / "references" / "owner-operations.md").read_text(
        encoding="utf-8"
    )
    _, argv = _invoke_root_without_tool_activity(tmp_path, root_kind="plan")
    developer = _developer(argv)

    assert skill.strip() in developer
    assert "references/contract.md" in skill and "references/owner-operations.md" in skill
    assert contract not in developer and operations not in developer
    assert "StageCommit" in contract and "Owner" in contract
    assert "AnswerContract" in contract
    assert "obligations" in contract
    assert "experiment_key" in contract and "Brief" in contract
    assert "TODO-IMPL" not in operations
    assert "Owner" in operations and "effects.reconcile" in operations


def test_adapter_preserves_the_complete_adopted_set_and_derives_skip_from_empty_briefs():
    plan = _plan()
    for key in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition"):
        plan.pop(key)
    plan["experiment_briefs"] = []
    selected = [{
        "evidence_ref": f"material:{index}", "source_kind": "AssetVersion",
        "source_ref": f"material:{index}",
        "source_binding": {"asset_ref": f"asset:{index}", "version_ref": f"material:{index}"},
        "reader": {"operation": "research_memory.content.read", "args": {
            "source_ref": f"asset:{index}", "version_ref": f"material:{index}",
        }},
    } for index in range(34)]
    plan["selected_evidence_bindings"] = deepcopy(selected)

    normalized = _with_derived_answer_contract_hash(plan, _request())

    expected = [{**item, "reader": {"operation_id": item["reader"]["operation"], "arguments": item["reader"]["args"]}} for item in selected]
    assert normalized["source_bindings"]["selected_evidence_bindings"] == expected
    assert "selected_evidence_bindings" not in normalized
    assert normalized["evidence_reuse_set"] == []
    assert normalized["gap_set"] == ["cross-device"]
    assert normalized["bundle_disposition"] == "no_new_experiment_required"


def test_validator_accepts_exact_plan_and_owner_feedback_requires_material_change() -> None:
    draft_hash, final_hash, review_hash = validate_plan_skill_result(
        _request(), _result()
    )
    assert draft_hash == final_hash == canonical_hash(_plan())
    assert review_hash

    predecessor = _plan()
    request = _request(
        submission_revision=2,
        native_session_ref="codex-plan-primary:1",
        predecessor_submission_ref="plan-submission:1",
        owner_rejection_receipt_ref="receipt:rg-plan-rejection-1",
        owner_rejection_kind="domain",
        owner_feedback=("ExperimentBrief 必须明确跨设备比较。",),
    )
    with pytest.raises(
        PlanSkillContractError, match="owner_feedback_revision_not_material"
    ):
        validate_plan_skill_result(
            request,
            _result(),
            predecessor_material_plan_hash=material_plan_hash(predecessor),
        )

    representation_only = deepcopy(predecessor)
    representation_only["experiment_briefs"][0]["reuse_material_refs"] = []
    with pytest.raises(
        PlanSkillContractError, match="owner_feedback_revision_not_material"
    ):
        validate_plan_skill_result(
            request,
            _result(draft=representation_only),
            predecessor_material_plan_hash=material_plan_hash(predecessor),
        )

    successor = _plan("在至少两种设备上比较形态召回。")
    validate_plan_skill_result(
        request,
        _result(draft=successor),
        predecessor_material_plan_hash=material_plan_hash(predecessor),
    )


def test_owner_feedback_treats_omitted_and_empty_reuse_refs_as_same_material() -> None:
    predecessor = _plan()
    successor = deepcopy(predecessor)
    successor["experiment_briefs"][0]["reuse_material_refs"] = []
    assert material_plan_hash(predecessor) == material_plan_hash(successor)


def test_legacy_plan_material_hash_remains_available_for_frozen_documents() -> None:
    predecessor = _plan()
    legacy = deepcopy(predecessor)
    legacy["experiment_briefs"][0]["reuse_material_refs"] = []

    assert material_plan_hash(legacy) == material_plan_hash(predecessor)
    assert legacy_material_plan_hash(legacy) != material_plan_hash(legacy)


def test_plan_stage_material_hash_compatibility_rejects_content_change() -> None:
    legacy = deepcopy(_plan())
    legacy["experiment_briefs"][0]["reuse_material_refs"] = []
    stored_hash = legacy_material_plan_hash(legacy)
    changed = deepcopy(legacy)
    changed["experiment_briefs"][0]["goal"] += " 修改"

    assert _stage_material_hash_matches("plan", legacy, stored_hash)
    assert not _stage_material_hash_matches("plan", changed, stored_hash)


def test_large_legal_idea_set_keeps_actual_provider_schemas_within_budget() -> None:
    idea_set = deepcopy(_IDEA_SET)
    template = deepcopy(_IDEA_SET["candidates"][0])
    idea_set["candidates"] = [
        {
            **deepcopy(template),
            "candidate_key": f"candidate-{index:03d}",
            "direction": f"比较机制候选 {index:03d}。",
        }
        for index in range(200)
    ]
    idea_binding = {
        **deepcopy(_IDEA_BINDING),
        "outcome_hash": canonical_hash(idea_set),
        "idea_set": idea_set,
    }
    context_pack = {
        **_context_pack(),
        "accepted_idea_set_binding": idea_binding,
    }
    request = _request(
        accepted_idea_set=idea_set,
        context_pack=context_pack,
        context_pack_hash=canonical_hash(context_pack),
    )

    _validate_request(request)
    _compile_codex_output_schema(_plan_envelope_schema(request))


class _SequenceRunner:
    def __init__(
        self,
        outputs: list[dict[str, object]],
        *,
        emit_review_trace: bool = True,
        emit_primary_review_trace: bool = False,
    ) -> None:
        self._outputs = iter(outputs)
        self._emit_review_trace = emit_review_trace
        self._emit_primary_review_trace = emit_primary_review_trace
        self.calls: list[tuple[list[str], str, dict[str, object]]] = []
        self.environments: list[dict[str, str] | None] = []

    def __call__(
        self,
        argv: list[str],
        prompt: str,
        timeout: float,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del timeout
        self.environments.append(environment)
        schema_path = Path(argv[argv.index("--output-schema") + 1])
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        output_path = Path(argv[argv.index("--output-last-message") + 1])
        output = next(self._outputs)
        output_path.write_text(json.dumps(output, ensure_ascii=False), encoding="utf-8")
        self.calls.append((argv, prompt, schema))
        thread_id = "codex-plan-primary:1"
        events: list[dict[str, object]] = [
            {"type": "thread.started", "thread_id": thread_id}
        ]
        properties = schema.get("properties", {})
        if self._emit_primary_review_trace and "plan" in properties:
            reviewer = "codex-plan-primary-reviewer:1"
            for tool, status in (("spawn_agent", "pending_init"), ("wait", "completed")):
                events.append(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": f"collab-primary-{tool}:1",
                            "type": "collab_tool_call",
                            "tool": tool,
                            "sender_thread_id": thread_id,
                            "receiver_thread_ids": [reviewer],
                            "agents_states": {reviewer: {"status": status}},
                            "status": "completed",
                        },
                    }
                )
        if self._emit_review_trace and "reviewer_agent_ref" in properties:
            reviewer = output["reviewer_agent_ref"]
            for tool, status in (("spawn_agent", "pending_init"), ("wait", "completed")):
                events.append(
                    {
                        "type": "item.completed",
                        "item": {
                            "id": f"collab-{tool}:1",
                            "type": "collab_tool_call",
                            "tool": tool,
                            "sender_thread_id": thread_id,
                            "receiver_thread_ids": [reviewer],
                            "agents_states": {reviewer: {"status": status}},
                            "status": "completed",
                        },
                    }
                )
        completed = subprocess.CompletedProcess(
            argv,
            0,
            stdout="\n".join(json.dumps(event) for event in events),
            stderr="",
        )
        completed.process_tree = closed_tree_fixture()
        return completed

    def run_job(
        self, job_ref: str, argv: list[str], prompt: str, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        del job_ref
        return self(argv, prompt, timeout)


def _fake_codex(path: Path) -> Path:
    path.write_text("#!/bin/sh\nprintf 'codex-plan-test 1\\n'\n", encoding="utf-8")
    path.chmod(0o700)
    return path


def test_production_adapter_uses_one_native_root_with_advisory_finalization(
    tmp_path: Path,
) -> None:
    draft = _plan()
    runner = _SequenceRunner(
        [
            {"plan": draft},
            {
                "reviewer_agent_ref": "codex-plan-reviewer:1",

                "final_plan": draft,

            },
        ]
    )
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
        model_ref="test-model",
    )
    binding = adapter.runtime_binding()
    request = _request(runtime_binding=binding)

    result = adapter.execute(request)
    validate_plan_skill_result(request, result)

    assert result.primary_session_ref == "codex-plan-primary:1"
    assert result.review_mode == "advisory_unobserved"
    assert result.reviewer_agent_ref is None
    assert binding.model_ref == "test-model"
    assert "codex-effective:reasoning.effort=max" in binding.resource_bindings
    assert (
        "codex-config:model_reasoning_effort=ultra"
        in binding.capability_bindings
    )
    assert any(
        item.startswith(
            "adapter-source:meta_research.idea_skill@sha256:"
        )
        for item in binding.resource_bindings
    )
    assert len(runner.calls) == 1
    primary_argv, primary_prompt, primary_schema = runner.calls[0]
    assert primary_argv[:2] == [str(tmp_path / "codex"), "exec"]
    assert "--json" in primary_argv
    assert 'model_reasoning_effort="ultra"' in primary_argv
    from meta_research.research_guidance import shared_reference_resources
    assert all(body not in primary_prompt for body in shared_reference_resources().values())
    assert any("Shared reference root:" in value for value in primary_argv)
    assert "AcceptedQuestionBinding" in primary_prompt
    assert "完整 IdeaSet" in primary_prompt
    assert "EvidenceRef" in primary_prompt
    assert "research_graph.baselines.page" in primary_prompt
    assert "TargetCommit" in primary_prompt
    assert "evidence_accounting is required" in primary_prompt
    assert primary_schema["properties"]["plan"]["properties"]["answer_contract"]


def test_plan_primary_turn_uses_its_exact_resident_operation_tree(
    tmp_path: Path,
) -> None:
    operation_ids = ROOT_AGENT_SEMANTIC_OPERATION_IDS["plan"]
    operation_bindings = tuple(
        {"semantic_operation_id": operation_id}
        for operation_id in operation_ids
    )
    conformance = SimpleNamespace(
        contract_ref="meta-research/harness-operation-binding/v1",
        contract_hash="3" * 64,
        conformance_ref="operation-binding:plan",
        semantic_mcp_catalog_hash="4" * 64,
        semantic_mcp_operation_bindings_hash=canonical_hash(
            list(operation_bindings)
        ),
        required_families=("codex",),
        required_capabilities=("semantic_mcp",),
        required_operation_ids=operation_ids,
        profile_receipts=(),
        as_dict=lambda: {"root_kind": "plan", "catalog": "4" * 64},
    )
    channel = SimpleNamespace(
        connection=SimpleNamespace(token="plan-token", grant_ref="plan-grant"),
        binding=SimpleNamespace(
            endpoint_ref="/mcp",
            catalog_hash="4" * 64,
            connection_grant_ref="plan-grant",
            operation_bindings=operation_bindings,
            root_kind="plan",
            phase="primary",
        ),
    )
    authority = Mock()
    authority.require_operation_binding.return_value = conformance
    authority.issue_resident_mcp_channel.return_value = channel
    runner = _SequenceRunner([{"plan": _plan()}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "resident-plan",
        executable=str(_fake_codex(tmp_path / "resident-codex")),
        process_runner=runner,
    )
    adapter.bind_resident_mcp_authority(authority)
    adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8766")
    request = _request(
        run_ref="plan-run:1",
        attempt_ref="plan-attempt:1",
        fence_ref="plan-fence:1",
        runtime_binding=adapter.runtime_binding(),
    )

    adapter.generate_draft(request)

    scope = authority.issue_resident_mcp_channel.call_args.kwargs
    assert scope["root_kind"] == "plan"
    assert scope["subject_policy"] == "operation_tree"
    assert scope["operation_ids"] == operation_ids
    authority.revoke_resident_mcp_channel.assert_called_once_with(channel)
    assert runner.environments[0] is not None
    assert runner.environments[0]["META_RESEARCH_MCP_TOKEN"] == "plan-token"


def test_production_adapter_derives_answer_contract_hash_after_each_turn(
    tmp_path: Path,
) -> None:
    primary = _plan()
    primary_answer = primary["answer_contract"]
    assert isinstance(primary_answer, dict)
    primary_answer.pop("answer_contract_hash")

    final = deepcopy(primary)
    final_answer = final["answer_contract"]
    assert isinstance(final_answer, dict)
    final_answer["answer_contract_hash"] = "0" * 64

    runner = _SequenceRunner(
        [
            {"plan": primary},
            {
                "reviewer_agent_ref": "codex-plan-reviewer:derived-hash",

                "final_plan": final,

            },
        ]
    )
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-derived-hash",
        executable=str(_fake_codex(tmp_path / "codex-derived-hash")),
        process_runner=runner,
    )
    request = _request(runtime_binding=adapter.runtime_binding())

    result = adapter.execute(request)

    validate_plan_skill_result(request, result)
    for plan in (result.reviewed_draft, result.final_plan):
        answer_contract = plan["answer_contract"]
        assert isinstance(answer_contract, dict)
        derived_hash = answer_contract["answer_contract_hash"]
        contract_without_hash = {
            key: value
            for key, value in answer_contract.items()
            if key != "answer_contract_hash"
        }
        assert derived_hash == canonical_hash(contract_without_hash)

    for _argv, _prompt, schema in runner.calls:
        plan_schema = schema["properties"].get(
            "plan", schema["properties"].get("final_plan")
        )
        assert isinstance(plan_schema, dict)
        answer_schema = plan_schema["properties"]["answer_contract"]
        assert "answer_contract_hash" not in answer_schema["properties"]
        assert "answer_contract_hash" not in answer_schema["required"]


def test_production_adapter_decodes_the_owners_binding_without_losing_source_fields(tmp_path):
    selected = {
        "evidence_ref": "asset-version:retained", "source_kind": "AssetVersion",
        "source_ref": "asset-version:retained",
        "source_binding": {"asset_ref": "asset:retained", "version_ref": "asset-version:retained",
                           "content_hash": "b" * 64, "manifest_hash": "c" * 64,
                           "receipt": {"receipt_ref": "receipt:actual-owner", "owner_specific_detail": "retained"}},
        "reader": {"operation": "research_memory.content.read", "args": {
            "source_ref": "asset:retained", "version_ref": "asset-version:retained",
        }},
    }
    output = _plan()
    for key in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition"):
        output.pop(key)
    output["notes"] = "Use the retained material for the arranged comparison."
    output["experiment_briefs"][0]["reuse_material_refs"] = [selected["evidence_ref"]]
    output["selected_evidence_bindings"] = [deepcopy(selected)]
    runner = _SequenceRunner([{"plan": output}])
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-owner-binding", executable=str(_fake_codex(tmp_path / "codex-owner-binding")),
        process_runner=runner,
    )
    request = _request(runtime_binding=adapter.runtime_binding())

    result = adapter.execute(request)

    validate_plan_skill_result(request, result)
    expected_selected = {**selected, "reader": {"operation_id": selected["reader"]["operation"], "arguments": selected["reader"]["args"]}}
    assert result.final_plan["source_bindings"]["selected_evidence_bindings"] == [expected_selected]
    assert result.final_plan["evidence_reuse_set"] == []


def test_production_adapter_does_not_require_child_trace(
    tmp_path: Path,
) -> None:
    plan = _plan()
    runner = _SequenceRunner(
        [
            {"plan": plan},
            {
                "reviewer_agent_ref": "plan-root-review:1",

                "final_plan": plan,

            },
        ],
        emit_review_trace=False,
    )
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider-root-review",
        executable=str(_fake_codex(tmp_path / "codex-root-review")),
        process_runner=runner,
    )
    request = _request(
        runtime_binding=adapter.runtime_binding(),
        job_ref="plan-missing-review-trace-job",
    )

    result = adapter.execute(request)

    assert result.review_mode == "advisory_unobserved"
    assert result.reviewer_agent_ref is None
    assert len(runner.calls) == 1


def test_durable_plan_primary_shape_failure_is_terminal_and_not_replayed(
    tmp_path: Path,
) -> None:
    draft = _plan()
    workspace = tmp_path / "durable-plan-shape"
    runner = _SequenceRunner(
        [
            {"plan": None},
            {
                "reviewer_agent_ref": "codex-plan-reviewer:shape",

                "final_plan": None,

            },
        ]
    )
    adapter = CodexPlanSkillAdapter(
        workspace,
        executable=str(_fake_codex(tmp_path / "codex-plan-shape")),
        model_ref="test-model",
        process_runner=runner,
    )
    request = _request(
        runtime_binding=adapter.runtime_binding(),
        job_ref="plan-shape-job",
    )

    with pytest.raises(
        PlanSkillUnavailable, match="plan_primary_result_contract_invalid"
    ) as caught:
        adapter.execute(request)
    assert caught.value.recovery_checkpoint is not None
    assert caught.value.recovery_checkpoint["contract_failure_code"] == (
        "plan_primary_result_contract_invalid"
    )
    assert caught.value.recovery_checkpoint["contract_failure_detail_code"] == (
        "codex_plan_invalid"
    )
    assert len(runner.calls) == 1

    no_replay = _SequenceRunner([])
    restarted = CodexPlanSkillAdapter(
        workspace,
        executable=str(tmp_path / "codex-plan-shape"),
        model_ref="test-model",
        process_runner=no_replay,
    )
    with pytest.raises(
        PlanSkillUnavailable, match="plan_primary_result_contract_invalid"
    ):
        restarted.execute(
            replace(request, runtime_binding=restarted.runtime_binding())
        )
    assert no_replay.calls == []


def test_successor_reconciles_only_a_signed_reply_with_matching_owner_lineage(tmp_path):
    runner = _SequenceRunner([{"plan": _plan()}])
    adapter = CodexPlanSkillAdapter(tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")), process_runner=runner)
    prior = _request(runtime_binding=adapter.runtime_binding(), job_ref="original-plan-job",
                     run_ref="plan-run", attempt_ref="prior-attempt", fence_ref="retired-fence")
    draft = adapter.generate_draft(prior)
    successor = replace(prior, attempt_ref="new-attempt", fence_ref="current-fence",
                        submission_revision=2, replayable_primary_attempts=(
                            (prior.attempt_ref, prior.fence_ref, prior.submission_revision),))
    assert adapter.generate_draft(successor) == draft
    for altered in (
        replace(successor, owner_feedback=("A different requested revision",)),
        replace(successor, root_session_ref="another-root"),
        replace(successor, replayable_primary_attempts=(("foreign-attempt", prior.fence_ref, 1),)),
    ):
        with pytest.raises(PlanSkillUnavailable, match="codex_operation_identity_conflict"):
            adapter.generate_draft(altered)
    assert len(runner.calls) == 1


@pytest.mark.parametrize(("output", "detail"), [
    (["invalid root"], "codex_output_invalid"),
    ({"plan": dict(_plan(), selected_evidence_bindings=[{"source_binding": "not JSON"}])}, "plan_selected_evidence_invalid"),
], ids=["raw-json-array", "invalid-binding-encoding"])
def test_replaced_plan_reports_the_original_signed_rejection(tmp_path, output, detail):
    runner = _SequenceRunner([output])
    adapter = CodexPlanSkillAdapter(tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")), process_runner=runner)
    prior = _request(runtime_binding=adapter.runtime_binding(), job_ref="original-plan-job",
        run_ref="plan-run", attempt_ref="first-attempt", fence_ref="first-fence")
    current = replace(prior, attempt_ref="next-attempt", fence_ref="next-fence", submission_revision=2,
        replayable_primary_attempts=((prior.attempt_ref, prior.fence_ref, 1),))

    with pytest.raises(PlanSkillUnavailable, match="^plan_primary_result_contract_invalid$") as first:
        adapter.generate_draft(prior)
    with pytest.raises(PlanSkillUnavailable, match="^plan_primary_result_contract_invalid$") as replay:
        adapter.generate_draft(current)
    assert first.value.rejected_candidate
    assert replay.value.rejected_candidate == first.value.rejected_candidate
    assert replay.value.rejected_detail_code == first.value.rejected_detail_code == detail
    assert replay.value.rejected_native_session_ref == first.value.rejected_native_session_ref == "codex-plan-primary:1"
    assert replay.value.recovery_checkpoint == first.value.recovery_checkpoint
    assert first.value.recovery_checkpoint["contract_failure_detail_code"] == detail
    assert len(runner.calls) == 1


def test_durable_plan_primary_treats_collaboration_trace_as_diagnostic(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "durable-plan-primary-phase"
    runner = _SequenceRunner(
        [{"plan": _plan()}],
        emit_primary_review_trace=True,
    )
    adapter = CodexPlanSkillAdapter(
        workspace,
        executable=str(_fake_codex(tmp_path / "codex-plan-primary-phase")),
        process_runner=runner,
    )
    request = _request(
        runtime_binding=adapter.runtime_binding(),
        job_ref="plan-primary-phase-job",
    )

    draft = adapter.generate_draft(request)

    assert draft.primary_session_ref == "codex-plan-primary:1"
    assert len(runner.calls) == 1

    no_replay = _SequenceRunner([])
    restarted = CodexPlanSkillAdapter(
        workspace,
        executable=str(tmp_path / "codex-plan-primary-phase"),
        process_runner=no_replay,
    )
    replay = restarted.generate_draft(
        replace(request, runtime_binding=restarted.runtime_binding())
    )
    assert replay == draft
    assert no_replay.calls == []


def test_owner_feedback_is_present_in_both_successor_prompts(tmp_path: Path) -> None:
    successor = _plan("按 RG 反馈增加明确的跨设备对照。")
    runner = _SequenceRunner(
        [
            {"plan": successor},
            {

                "final_plan": successor,

            },
        ]
    )
    adapter = CodexPlanSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
    )
    request = _request(
        runtime_binding=adapter.runtime_binding(),
        submission_revision=2,
        native_session_ref="codex-plan-primary:1",
        predecessor_submission_ref="plan-submission:1",
        owner_rejection_receipt_ref="receipt:rg-plan-rejection-1",
        owner_rejection_kind="domain",
        owner_feedback=("ExperimentBrief 必须明确跨设备比较。",),
    )

    result = adapter.execute(request)

    assert result.primary_session_ref == "codex-plan-primary:1"
    assert len(runner.calls) == 1
    for _argv, prompt, _schema in runner.calls:
        assert "owner_rejection_kind=domain" in prompt
        assert "plan-submission:1" in prompt
        assert "receipt:rg-plan-rejection-1" in prompt
        assert "必须明确跨设备比较" in prompt


def test_plan_assembly_deduplicates_shared_metric_result_and_aligns_accounting() -> None:
    from meta_research.owners.common import OwnerConflict
    from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings

    ev_keep = "evidence_" + "a" * 32
    ev_dup = "evidence_" + "b" * 32

    def _tc(ev_ref: str, tc_ref: str, run_ref: str):
        return {
            "schema_ref": "meta-research/evidence-ref/v1",
            "evidence_ref": ev_ref,
            "asset_version_ref": f"av:{tc_ref}",
            "asset_ref": f"asset:{tc_ref}",
            "content_hash": "1" * 64,
            "manifest_hash": "2" * 64,
            "target_commit_root_ref": tc_ref,
            "provenance_closure_refs": ["t1", run_ref, "ea:shared"],
            "capabilities": ["result"],
            "eligibility_token_ref": "elig:1",
            "integrity_receipt_ref": "int:1",
            "availability_receipt_ref": "avail:1",
            "currentness_receipt_ref": "cur:1",
            "asset_receipt": {"status": "accepted", "issuer": "rm", "kind": "k", "receipt_ref": "int:1", "subject_ref": f"av:{tc_ref}", "payload_hash": "3" * 64},
            "role_ref": f"role:{tc_ref}",
            "role_receipt": {"status": "accepted", "issuer": "rg", "kind": "k", "receipt_ref": "cur:1", "subject_ref": f"role:{tc_ref}", "payload_hash": "4" * 64},
        }

    frozen_catalog = [_tc(ev_keep, "tc:1", "run:shared"), _tc(ev_dup, "tc:2", "run:shared")]
    fake_commits = [
        SimpleNamespace(
            commit_ref="tc:1",
            closure={"metric_result": {"metric_result_ref": "metric:shared", "receipt": {"receipt_ref": "r:1"}}},
        ),
        SimpleNamespace(
            commit_ref="tc:2",
            closure={"metric_result": {"metric_result_ref": "metric:shared", "receipt": {"receipt_ref": "r:2"}}},
        ),
    ]

    class _FakeRg:
        def query_target_commits_for_quest(self, _quest_ref: str):
            return fake_commits

        def query_plan_evidence_catalog(self, **_kwargs):
            raise OwnerConflict("target_commit_evidence_authority_unavailable")

    plan = _plan()
    plan["coverage"] = [
        {
            "obligation_key": "cross-device",
            "disposition": "covered",
            "evidence_uses": [
                {
                    "obligation_key": "cross-device",
                    "evidence_ref": ev_keep,
                    "supported_claim": "claim 1",
                    "support_boundary": "bound 1",
                    "contributing_idea_refs": ["topology"],
                },
                {
                    "obligation_key": "cross-device",
                    "evidence_ref": ev_dup,
                    "supported_claim": "claim 2",
                    "support_boundary": "bound 2",
                    "contributing_idea_refs": ["topology"],
                },
                {
                    "obligation_key": "cross-device",
                    "evidence_ref": ev_dup,
                    "supported_claim": "claim 1",
                    "support_boundary": "bound 1",
                    "contributing_idea_refs": ["topology"],
                },
            ],
            "insufficiency": None,
        }
    ]
    plan["experiment_briefs"][0]["reuse_material_refs"] = [ev_dup]
    plan["source_bindings"]["selected_evidence_bindings"] = [
        {"evidence_ref": ev_keep},
        {"evidence_ref": ev_dup},
    ]
    plan["evidence_accounting"] = []

    assembled = assemble_plan_selected_evidence_bindings(
        plan,
        frozen_catalog=frozen_catalog,
        research_graph=_FakeRg(),
        quest_ref="quest:1",
    )
    assert [b["evidence_ref"] for b in assembled["source_bindings"]["selected_evidence_bindings"]] == [ev_keep]
    assert [u["evidence_ref"] for u in assembled["coverage"][0]["evidence_uses"]] == [ev_keep, ev_keep]
    assert [u["supported_claim"] for u in assembled["coverage"][0]["evidence_uses"]] == ["claim 1", "claim 2"]
    assert [u["evidence_ref"] for u in assembled["evidence_reuse_set"]] == [ev_keep, ev_keep]
    assert [u["supported_claim"] for u in assembled["evidence_reuse_set"]] == ["claim 1", "claim 2"]
    assert assembled["experiment_briefs"][0]["reuse_material_refs"] == [ev_keep]
    assert assembled["evidence_accounting"] == [
        {
            "evidence_ref": ev_keep,
            "target_commit_ref": "tc:1",
            "status": "adopted",
            "reason": "Adopted in Plan selected_evidence_bindings.",
        }
    ]

    # P1-B: target_commit_evidence_authority_unavailable must propagate as OwnerConflict
    plan["source_bindings"]["selected_evidence_bindings"] = [{"evidence_ref": "evidence_" + "c" * 32, "source_kind": "TargetCommit", "source_ref": "tc:3"}]
    with pytest.raises(OwnerConflict, match="target_commit_evidence_authority_unavailable"):
        assemble_plan_selected_evidence_bindings(
            plan,
            frozen_catalog=[],
            research_graph=_FakeRg(),
            quest_ref="quest:1",
        )


def test_plan_wire_schema_omits_obligation_key_and_backfills_from_coverage() -> None:
    from meta_research.plan_contract import PLAN_TEXT_MAX_CHARS

    request = _request()
    schema = _compile_codex_output_schema(_plan_envelope_schema(request))
    plan_props = schema["properties"]["plan"]["properties"]
    use_schema = plan_props["coverage"]["items"]["properties"]["evidence_uses"]["items"]
    assert "obligation_key" not in use_schema["properties"]
    assert "obligation_key" not in use_schema["required"]
    assert set(use_schema["required"]) == {
        "evidence_ref",
        "supported_claim",
        "support_boundary",
        "contributing_idea_refs",
    }
    assert use_schema["properties"]["supported_claim"]["maxLength"] == PLAN_TEXT_MAX_CHARS

    wire_plan = _plan()
    for key in ("source_bindings", "evidence_reuse_set", "gap_set", "idea_trace", "bundle_disposition"):
        wire_plan.pop(key)
    wire_plan["notes"] = ""
    wire_plan["experiment_briefs"] = []
    wire_plan["selected_evidence_bindings"] = [{"evidence_ref": "asset_version_1"}]
    wire_plan["coverage"] = [
        {
            "obligation_key": "cross-device",
            "disposition": "covered",
            "evidence_uses": [
                {
                    "evidence_ref": "asset_version_1",
                    "supported_claim": "Supported claim.",
                    "support_boundary": "Bound.",
                    "contributing_idea_refs": ["topology"],
                }
            ],
            "insufficiency": None,
        }
    ]
    assembled = _with_derived_answer_contract_hash(wire_plan, request)
    assert assembled["coverage"][0]["evidence_uses"][0]["obligation_key"] == "cross-device"
    assert assembled["evidence_reuse_set"][0]["obligation_key"] == "cross-device"

    wire_plan["coverage"][0]["evidence_uses"][0]["obligation_key"] = "wrong-key"
    with pytest.raises(PlanSkillContractError, match="plan_evidence_use_invalid") as exc_info:
        _with_derived_answer_contract_hash(wire_plan, request)
    assert exc_info.value.diagnostic is not None and "wrong-key" in exc_info.value.diagnostic


def test_plan_assembly_maps_unique_raw_target_commit_ref_and_diagnoses_ambiguous() -> None:
    from meta_research.plan_evidence_assembly import assemble_plan_selected_evidence_bindings

    ev_a = "evidence_" + "a" * 32
    ev_b = "evidence_" + "b" * 32
    tc_unique = "target_commit_" + "1" * 32
    tc_ambig = "target_commit_" + "2" * 32

    def _entry(ev: str, tc: str) -> dict[str, object]:
        return {
            "schema_ref": "meta-research/evidence-ref/v1",
            "evidence_ref": ev,
            "asset_version_ref": "asset_version_" + ev[-4:],
            "asset_ref": "asset_" + ev[-4:],
            "content_hash": "1" * 64,
            "manifest_hash": "2" * 64,
            "target_commit_root_ref": tc,
            "provenance_closure_refs": ["prov:1"],
            "capabilities": ["read"],
            "eligibility_token_ref": "role_receipt_" + ev[-4:],
            "integrity_receipt_ref": "asset_receipt_" + ev[-4:],
            "availability_receipt_ref": "asset_receipt_" + ev[-4:],
            "currentness_receipt_ref": "role_receipt_" + ev[-4:],
            "asset_receipt": {
                "status": "accepted",
                "issuer": "research_memory",
                "kind": "asset_acceptance",
                "receipt_ref": "asset_receipt_" + ev[-4:],
                "subject_ref": "asset_version_" + ev[-4:],
                "payload_hash": "3" * 64,
            },
            "role_ref": "role_" + ev[-4:],
            "role_receipt": {
                "status": "accepted",
                "issuer": "research_graph",
                "kind": "asset_role_acceptance",
                "receipt_ref": "role_receipt_" + ev[-4:],
                "subject_ref": "role_" + ev[-4:],
                "payload_hash": "4" * 64,
            },
        }

    class _FakeRg:
        def query_plan_evidence_catalog(self, *, quest_ref: str, target_commit_refs=None, current_only=True):
            del quest_ref, current_only
            if target_commit_refs == (tc_unique,):
                return 1, (_entry(ev_a, tc_unique),)
            if target_commit_refs == (tc_ambig,):
                return 1, (_entry(ev_a, tc_ambig), _entry(ev_b, tc_ambig))
            return 1, ()

    plan = _plan()
    plan["coverage"][0]["evidence_uses"] = [
        {
            "obligation_key": "cross-device",
            "evidence_ref": tc_unique,
            "supported_claim": "claim",
            "support_boundary": "bound",
            "contributing_idea_refs": ["topology"],
        }
    ]
    plan["evidence_reuse_set"] = deepcopy(plan["coverage"][0]["evidence_uses"])
    plan["experiment_briefs"][0]["reuse_material_refs"] = [tc_unique]
    plan["source_bindings"]["selected_evidence_bindings"] = [{"evidence_ref": tc_unique}]
    plan["evidence_accounting"] = []

    assembled = assemble_plan_selected_evidence_bindings(
        plan, frozen_catalog=[], research_graph=_FakeRg(), quest_ref="quest:1",
    )
    assert [b["evidence_ref"] for b in assembled["source_bindings"]["selected_evidence_bindings"]] == [ev_a]
    assert assembled["coverage"][0]["evidence_uses"][0]["evidence_ref"] == ev_a
    assert assembled["evidence_reuse_set"][0]["evidence_ref"] == ev_a
    assert assembled["experiment_briefs"][0]["reuse_material_refs"] == [ev_a]
    assert assembled["evidence_accounting"][0]["evidence_ref"] == ev_a

    ambig_plan = _plan()
    ambig_plan["source_bindings"]["selected_evidence_bindings"] = [{"evidence_ref": tc_ambig}]
    with pytest.raises(PlanSkillContractError, match="plan_selected_evidence_unknown") as exc_info:
        assemble_plan_selected_evidence_bindings(
            ambig_plan, frozen_catalog=[], research_graph=_FakeRg(), quest_ref="quest:1",
        )
    assert exc_info.value.diagnostic is not None
    assert "evidence_<32hex>" in exc_info.value.diagnostic

    # Adapter path (_with_derived_answer_contract_hash) must propagate raw target_commit_* remap across all plan fields.
    req = _request()
    req.context_pack["evidence_catalog"] = [_entry(ev_a, tc_unique)]
    wire_plan = _plan()
    wire_plan["coverage"][0]["evidence_uses"] = [
        {
            "evidence_ref": tc_unique,
            "supported_claim": "claim via adapter",
            "support_boundary": "bound",
            "contributing_idea_refs": ["topology"],
        }
    ]
    wire_plan["evidence_reuse_set"] = [
        {
            "obligation_key": "cross-device",
            "evidence_ref": tc_unique,
            "supported_claim": "claim via adapter",
            "support_boundary": "bound",
            "contributing_idea_refs": ["topology"],
        }
    ]
    wire_plan["experiment_briefs"][0]["reuse_material_refs"] = [tc_unique]
    wire_plan["evidence_accounting"] = [
        {
            "evidence_ref": tc_unique,
            "target_commit_ref": tc_unique,
            "status": "adopted",
            "reason": "Adopted raw target_commit ref.",
        }
    ]
    wire_plan["source_bindings"].pop("selected_evidence_bindings", None)
    wire_plan["selected_evidence_bindings"] = [{"evidence_ref": tc_unique}]
    out_plan = _with_derived_answer_contract_hash(wire_plan, req)
    assert [b["evidence_ref"] for b in out_plan["source_bindings"]["selected_evidence_bindings"]] == [ev_a]
    assert out_plan["coverage"][0]["evidence_uses"][0]["evidence_ref"] == ev_a
    assert out_plan["coverage"][0]["evidence_uses"][0]["obligation_key"] == "cross-device"
    assert out_plan["evidence_reuse_set"][0]["evidence_ref"] == ev_a
    assert out_plan["experiment_briefs"][0]["reuse_material_refs"] == [ev_a]
    assert out_plan["evidence_accounting"][0]["evidence_ref"] == ev_a
