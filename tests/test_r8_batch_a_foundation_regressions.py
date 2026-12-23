from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from meta_research.bundle_dispatch_recovery import recover_rejected_target_batch
from meta_research.bundle_output_assembly import assemble_bundle_primary, assemble_strategy_update
from meta_research.bundle_skill import (
    BundleSkillRequest,
    BundleTargetBatchRequest,
    CodexBundleSkillAdapter,
)
from meta_research.bundle_target_contract import (
    FORMAL_STRATEGY_UPDATE_SCHEMA_REF,
    BundleTargetContractError,
)
from meta_research.daemon import DAEMON_CONNECTION_DRAIN_SECONDS, DAEMON_STOP_DEADLINE_SECONDS
from meta_research.errors import ContractViolation
from meta_research.evidence_resolution import resolve_quest_evidence_ref
from meta_research.feed import FeedPage
from meta_research.idea_skill import CodexIdeaSkillAdapter, IdeaSkillUnavailable
from meta_research.owners.agent_runtime import _target_frontier_dispatch_lineage_is_current
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.paths import prepare_data_root, read_runtime_state
from meta_research.plan_skill import CodexPlanSkillAdapter
from meta_research.reasoning_contract import validate_scientific_outcome
from meta_research.reasoning_skill import CodexReasoningSkillAdapter
from meta_research.web import (
    SESSION_COOKIE,
    WorkerHealthUpdates,
    _ShutdownAwareStreamingResponse,
    _chat_reply_stream,
    _event_stream,
    create_app,
)
from test_bundle_skill_adapter import (
    _FullConformanceAuthority,
    _SequenceRunner,
    _fake_codex,
    _inbox_checkpoint,
    _measurement_contract,
    _plan_document,
    _question_content,
    _target_plan,
)
from test_public_bundle_stage import (
    _confirm_direct_quest,
    _finish_idea_stage,
    _finish_plan_stage,
)
from test_public_idea_stage import _DeterministicIdeaSkill
from test_public_idea_stage import _confirm_direct_quest as _confirm_idea_quest
from test_public_idea_stage import _runtime as _idea_runtime
from test_public_plan_stage import (
    _DeterministicIdeaSkill as _PlanIdeaSkill,
    _DeterministicPlanSkill,
    _DomainThenCompletionRejectedPlanSkill,
    _finish_idea_stage as _finish_plan_idea_stage,
    _runtime as _plan_runtime,
)
from test_reasoning_contract import _research_context, _scientific_outcome
from test_research_library_web import _asset as _library_asset
from test_research_library_web import _quest as _library_quest
from test_research_library_web import _runtime as _library_runtime
from test_stage_terminal_contract_authority import _provider_evidence
from test_target_root_finalizer import _current_bundle_runtime


_SNAKE_CASE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,95}$")


def _r8_plan_document() -> dict[str, object]:
    plan = _plan_document()
    plan["obligations"][0]["key"] = "gap:fold0"
    plan["gap_set"] = ["gap:fold0"]
    brief = deepcopy(plan["work_briefs"][0])
    brief["key"] = "fold0_baselines_and_structure_diagnosis"
    brief["obligation_keys"] = ["gap:fold0"]
    plan["work_briefs"] = [brief]
    return plan


def _r8_f1_target_batch_payload() -> dict[str, object]:
    """Sanitized compact replica of r8 15b2fbcf.../target-batch-1/last-message.json."""
    mc = _measurement_contract("fold0", "fold0_baseline_bottleneck_and_temporal_improvement_followup")
    mc["experiment_keys"] = ["fold0_baselines_and_temporal_structure_diagnosis_followup"]
    return {
        "action": "propose_targets",
        "rationale": "Re-propose a converged followup target.",
        "replan_basis": None,
        "strategy_update": {
            "candidates": [
                {
                    "candidate": {
                        "code_changed": False,
                        "depends_on_labels": [],
                        "direct_accepted_input_asset_refs": [],
                        "experiment_keys": ["fold0_baselines_and_temporal_structure_diagnosis_followup"],
                        "implementation_revision_ref": None,
                        "local_label": "fold0_baseline_bottleneck_and_temporal_improvement_followup",
                        "routes": [
                            {
                                "known_external_operation_refs": [],
                                "route_ref": "fold0_baseline_bottleneck_and_temporal_improvement_followup",
                            }
                        ],
                    },
                    "measurement_contract": mc,
                    "risk_class": "normal",
                }
            ],
            "notes": "Retain accepted TargetCommit.",
            "requires_accepted_labels": [],
            "strategy_complete": False,
        },
    }


def _r8_f1_primary_payload() -> dict[str, object]:
    batch_cand = _r8_f1_target_batch_payload()["strategy_update"]["candidates"][0]
    return {
        "target_plan": {
            "rationale": "Initial bundle plan with out-of-plan experiment key.",
            "notes": "Initial notes.",
            "initial_strategy_update": {
                "candidates": [batch_cand],
                "requires_accepted_labels": [],
                "strategy_complete": False,
            },
        }
    }


def _bundle_context(plan: dict[str, object]) -> tuple[dict[str, object], str]:
    question_binding = {
        "question_ref": "question:bundle-1",
        "content_hash": canonical_hash(_question_content()),
    }
    formal_plan_binding = {
        "formal_plan_ref": "formal-plan:bundle-1",
        "plan_document": plan,
        "plan_document_hash": canonical_hash(plan),
        "answer_contract_hash": "a" * 64,
    }
    context = {
        "schema_ref": "meta-research/bundle-context-pack/v1",
        "cycle_ref": "cycle:bundle-1",
        "cycle_position": {
            "cycle_ref": "cycle:bundle-1",
            "round": 1,
            "cycle_focus": "Audit frozen scientific inputs",
            "focus_source": {"request_ref": "fixture-start"},
        },
        "accepted_question_binding": question_binding,
        "accepted_formal_plan_binding": formal_plan_binding,
    }
    return context, canonical_hash(context)


def _bundle_adapter(tmp_path: Path, output: dict[str, object]) -> CodexBundleSkillAdapter:
    tmp_path.mkdir(parents=True, exist_ok=True)
    runner = _SequenceRunner([output])
    adapter = CodexBundleSkillAdapter(
        tmp_path / "provider",
        executable=str(_fake_codex(tmp_path / "codex")),
        process_runner=runner,
    )
    adapter.bind_full_conformance_authority(_FullConformanceAuthority())
    adapter.configure_resident_mcp_endpoint("http://127.0.0.1:8765")
    return adapter


def test_bundle_target_contract_error_separates_snake_case_code_and_diagnostic() -> None:
    cases = [
        ("Target local label_invalid", "target_local_label_invalid"),
        ("ImplementationRevisionRef_invalid", "implementation_revision_ref_invalid"),
        ("FormalStrategyUpdate exceeds byte budget", "formal_strategy_update_byte_budget_exceeded"),
        (
            "formal_target_candidate_experiment_invalid:candidates[0].candidate.experiment_keys",
            "formal_target_candidate_experiment_invalid",
        ),
    ]
    for raw_message, expected_code in cases:
        err = BundleTargetContractError(raw_message)
        assert str(err) == raw_message
        assert hasattr(err, "code"), f"missing .code on BundleTargetContractError({raw_message!r})"
        assert _SNAKE_CASE_CODE_RE.fullmatch(err.code), f"non-snake_case code: {err.code!r}"
        assert err.code == expected_code

    explicit = BundleTargetContractError(
        "formal_target_candidate_experiment_invalid:candidates[0].candidate.experiment_keys",
        code="formal_target_candidate_experiment_invalid",
        detail_path="candidates[0].candidate.experiment_keys",
        diagnostic="allowed keys: ['fold0_baselines_and_structure_diagnosis']",
    )
    assert explicit.code == "formal_target_candidate_experiment_invalid"
    assert explicit.detail_path == "candidates[0].candidate.experiment_keys"
    assert "fold0_baselines_and_structure_diagnosis" in (explicit.diagnostic or "")


def test_f1_bundle_primary_target_batch_and_recovery_never_explode_on_r8_payload(tmp_path: Path) -> None:
    plan = _r8_plan_document()
    context, context_hash = _bundle_context(plan)

    # 1. Primary path (bundle_skill.py:1434)
    primary_adapter = _bundle_adapter(tmp_path / "primary", _r8_f1_primary_payload())
    primary_req = BundleSkillRequest(
        accepted_question_content=_question_content(),
        stage_request_ref="stage-request:r8-f1",
        run_ref="bundle-run:r8-f1",
        attempt_ref="bundle-attempt:r8-f1",
        fence_ref="bundle-fence:r8-f1",
        cycle_ref="cycle:bundle-1",
        question_ref="question:bundle-1",
        formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:bundle-1",
        context_pack_hash=context_hash,
        context_pack=context,
        plan_document=plan,
        root_session_ref="ar-session:r8-f1",
        runtime_binding=primary_adapter.runtime_binding(),
        inbox_checkpoint=_inbox_checkpoint(
            run_ref="bundle-run:r8-f1",
            attempt_ref="bundle-attempt:r8-f1",
            fence_ref="bundle-fence:r8-f1",
        ),
        job_ref="bundle-job:primary",
    )
    with pytest.raises(IdeaSkillUnavailable) as primary_exc:
        primary_adapter.generate_draft(primary_req)
    assert primary_exc.value.code == "bundle_primary_result_contract_invalid"
    assert primary_exc.value.recovery_checkpoint is not None
    assert primary_exc.value.recovery_checkpoint["contract_failure_detail_code"] == (
        "formal_target_candidate_experiment_invalid"
    )
    assert primary_exc.value.recovery_checkpoint.get("contract_failure_detail_path") == (
        "candidates[0].candidate.experiment_keys"
    )
    assert any(
        "candidates[0].candidate.experiment_keys" in item
        and "fold0_baselines_and_structure_diagnosis" in item
        for item in primary_exc.value.rejected_feedback
    )

    # 2. Target-batch path (bundle_skill.py:1774) and 3. Dispatch recovery path (bundle_dispatch_recovery.py:231)
    valid_plan = _plan_document()
    valid_target_plan = _target_plan(valid_plan, context_hash)
    valid_target_plan["completion_contract"]["experiments"][0]["brief"]["experiment_key"] = (
        "fold0_baselines_and_structure_diagnosis"
    )
    valid_target_plan["completion_contract"]["experiments"][0]["semantic_inputs"]["experiment_key"] = (
        "fold0_baselines_and_structure_diagnosis"
    )
    valid_target_plan["completion_contract"]["plan_document_hash"] = canonical_hash(plan)
    cand0 = valid_target_plan["initial_strategy_update"]["candidates"][0]
    cand0["candidate"]["experiment_keys"] = ["fold0_baselines_and_structure_diagnosis"]
    cand0["semantic_inputs"][0]["experiment_key"] = "fold0_baselines_and_structure_diagnosis"
    cand0["measurement_contract"]["experiment_keys"] = ["fold0_baselines_and_structure_diagnosis"]

    batch_adapter = _bundle_adapter(tmp_path / "batch", _r8_f1_target_batch_payload())
    batch_req = BundleTargetBatchRequest(
        cycle_ref="cycle:bundle-1",
        cycle_position=context["cycle_position"],
        stage_request_ref="stage-request:r8-f1",
        run_ref="bundle-run:r8-f1",
        attempt_ref="bundle-attempt:r8-f1",
        fence_ref="bundle-fence:r8-f1",
        graph_ref="target-graph:r8-f1",
        formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:bundle-1",
        context_pack_hash=context_hash,
        plan_document=plan,
        initial_target_plan=valid_target_plan,
        base_generation=0,
        base_head_receipt={"receipt_ref": "head:1"},
        current_targets=(
            {
                "target_ref": "target:1",
                "target_key": "target:fold0",
                "spec_hash": canonical_hash(cand0),
                "spec": cand0,
                "dependency_refs": [],
                "receipt": {},
            },
        ),
        target_commits=(
            {
                "commit_ref": "commit:1",
                "target_ref": "target:1",
                "closure_hash": "8" * 64,
            },
        ),
        root_session_ref="ar-session:r8-f1",
        native_session_ref="codex-bundle-primary:1",
        runtime_binding=batch_adapter.runtime_binding(),
        inbox_checkpoint=_inbox_checkpoint(
            run_ref="bundle-run:r8-f1",
            attempt_ref="bundle-attempt:r8-f1",
            fence_ref="bundle-fence:r8-f1",
        ),
        job_ref="bundle-job:batch",
    )
    with pytest.raises(IdeaSkillUnavailable) as batch_exc:
        batch_adapter.propose_target_batch(batch_req)
    assert batch_exc.value.code == "bundle_review_result_contract_invalid"
    assert batch_exc.value.recovery_checkpoint is not None
    assert batch_exc.value.recovery_checkpoint["contract_failure_detail_code"] == (
        "formal_target_candidate_experiment_invalid"
    )
    assert batch_exc.value.recovery_checkpoint.get("contract_failure_detail_path") == (
        "candidates[0].candidate.experiment_keys"
    )
    assert any(
        "candidates[0].candidate.experiment_keys" in item
        and "fold0_baselines_and_structure_diagnosis" in item
        for item in batch_exc.value.rejected_feedback
    )

    with pytest.raises(IdeaSkillUnavailable) as recovery_exc:
        recover_rejected_target_batch(batch_adapter, batch_req, "target-batch-1")
    assert recovery_exc.value.code == "bundle_review_result_contract_invalid"
    assert recovery_exc.value.recovery_checkpoint is not None
    assert recovery_exc.value.recovery_checkpoint["contract_failure_detail_code"] == (
        "formal_target_candidate_experiment_invalid"
    )
    assert recovery_exc.value.recovery_checkpoint.get("contract_failure_detail_path") == (
        "candidates[0].candidate.experiment_keys"
    )
    assert any(
        "candidates[0].candidate.experiment_keys" in item
        and "fold0_baselines_and_structure_diagnosis" in item
        for item in recovery_exc.value.rejected_feedback
    )


def test_shared_base_sealed_result_failure_degrades_invalid_detail_code_across_stages(tmp_path: Path) -> None:
    assert CodexPlanSkillAdapter._sealed_result_failure is CodexIdeaSkillAdapter._sealed_result_failure

    # Create a minimal valid sealed spool operation using the Bundle primary runner.
    plan = _r8_plan_document()
    context, context_hash = _bundle_context(plan)
    adapter = _bundle_adapter(tmp_path / "shared-base", _r8_f1_primary_payload())
    req = BundleSkillRequest(
        accepted_question_content=_question_content(),
        stage_request_ref="stage-request:shared",
        run_ref="bundle-run:shared",
        attempt_ref="bundle-attempt:shared",
        fence_ref="bundle-fence:shared",
        cycle_ref="cycle:bundle-1",
        question_ref="question:bundle-1",
        formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:bundle-1",
        context_pack_hash=context_hash,
        context_pack=context,
        plan_document=plan,
        root_session_ref="ar-session:shared",
        runtime_binding=adapter.runtime_binding(),
        inbox_checkpoint=_inbox_checkpoint(
            run_ref="bundle-run:shared",
            attempt_ref="bundle-attempt:shared",
            fence_ref="bundle-fence:shared",
        ),
        job_ref="bundle-job:shared",
    )
    try:
        adapter.generate_draft(req)
    except IdeaSkillUnavailable:
        pass

    raw_bad_code = "BadCode:with [spaces].and/chars"
    raw_bad_path = "line1\nline2\r\x00"
    for adapter_cls in (CodexIdeaSkillAdapter, CodexPlanSkillAdapter, CodexBundleSkillAdapter, CodexReasoningSkillAdapter):
        probe = adapter_cls(tmp_path / "shared-base" / "provider")
        err = probe._sealed_result_failure(
            job_ref="bundle-job:shared",
            operation_name="primary",
            native_session_ref="codex-bundle-primary:1",
            failure_code="idea_primary_result_contract_invalid",
            detail_code=raw_bad_code,
            detail_path=raw_bad_path,
            rejected_candidate={"bad": True},
        )
        assert err.code == "idea_primary_result_contract_invalid"
        assert err.recovery_checkpoint is not None
        assert _SNAKE_CASE_CODE_RE.fullmatch(
            str(err.recovery_checkpoint["contract_failure_detail_code"])
        )
        assert err.recovery_checkpoint["contract_failure_detail_code"] != "codex_contract_failure_detail_code_invalid"
        assert _SNAKE_CASE_CODE_RE.fullmatch(str(err.rejected_detail_code))
        sanitized_path = err.recovery_checkpoint.get("contract_failure_detail_path")
        assert isinstance(sanitized_path, str) and "\n" not in sanitized_path and "\r" not in sanitized_path
        assert any(raw_bad_code in item for item in err.rejected_feedback)


def test_s0_2_retry_copy_completed_primary_invocation_keeps_monotonic_clock(tmp_path: Path) -> None:
    runtime = _current_bundle_runtime(tmp_path / "clock-monotonic")
    try:
        _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)
        run = None
        for _ in range(12):
            runtime.bundle_stage.process_once()
            projection = runtime.bundle_stage.query_current()["stage_run_request"]
            if projection is None:
                continue
            run = runtime.owners.agent_runtime.query_bundle_stage_run(projection["request_ref"])
            if run is not None and run.primary_draft is not None:
                break
        assert run is not None and run.primary_draft is not None
        owner = runtime.owners.agent_runtime

        earlier = float(run.primary_invocation.prepared_at if hasattr(run.primary_invocation, "prepared_at") else time.time()) - 4405.0
        with runtime._database.write() as connection:
            connection.execute(
                text(
                    "UPDATE ar_stage_attempts SET primary_recorded_at = :earlier "
                    "WHERE attempt_ref = :attempt"
                ),
                {"earlier": earlier, "attempt": run.attempt_ref},
            )
            connection.execute(
                text(
                    "UPDATE ar_stage_provider_invocations SET completed_at = :earlier "
                    "WHERE attempt_ref = :attempt AND phase = 'primary'"
                ),
                {"earlier": earlier, "attempt": run.attempt_ref},
            )

        review_unit_ref = "bundle-review-clock-test"
        review_op_ref = run.primary_invocation.operation_ref + ":batch-1"
        owner.begin_provider_unit(
            unit_ref=review_unit_ref,
            operation_ref=review_op_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            unit_kind="bundle_review",
        )
        owner.record_stage_provider_hard_ceiling(
            unit_ref=review_unit_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            failure_code="bundle_review_result_contract_invalid",
            provider_exit=_provider_evidence(
                failure_code="bundle_review_result_contract_invalid",
                detail_code="bundle_target_batch_invalid",
            ),
        )
        successor = owner.query_bundle_stage_run(run.request_ref)
        assert successor is not None and successor.attempt_ref != run.attempt_ref
        with runtime._database.read() as connection:
            inv = connection.execute(
                text(
                    "SELECT status, prepared_at, completed_at FROM ar_stage_provider_invocations "
                    "WHERE attempt_ref = :attempt AND phase = 'primary'"
                ),
                {"attempt": successor.attempt_ref},
            ).one()
            att = connection.execute(
                text(
                    "SELECT primary_recorded_at FROM ar_stage_attempts WHERE attempt_ref = :attempt"
                ),
                {"attempt": successor.attempt_ref},
            ).one()
        assert inv.status == "completed"
        assert inv.completed_at is not None
        assert float(inv.completed_at) >= float(inv.prepared_at), (
            f"clock inversion: completed_at={inv.completed_at} < prepared_at={inv.prepared_at}"
        )
        assert att.primary_recorded_at == earlier
    finally:
        runtime.close()


def test_f8_a_reasoning_misspelled_and_foreign_asset_version_do_not_deadlock(tmp_path: Path) -> None:
    runtime = _library_runtime(tmp_path / "reasoning-asset-scope")
    try:
        q1 = _library_quest(runtime, "q1")
        q2 = _library_quest(runtime, "q2")
        foreign_asset = _library_asset(runtime, key="foreign")
        graph = runtime.owners.research_graph
        graph.accept_asset_role(
            binding=foreign_asset,
            role="evidence",
            quest_ref=q2.quest_ref,
            idempotency_key="foreign-role",
        )

        assert graph.resolve_reasoning_historical_evidence_leaf(
            quest_ref=q1.quest_ref,
            ref="asset_version_misspelled_missing",
        ) is None
        assert graph.resolve_reasoning_historical_evidence_leaf(
            quest_ref=q1.quest_ref,
            ref=foreign_asset.version_ref,
        ) is None

        def resolver(ref: str, path: str) -> object:
            return resolve_quest_evidence_ref(
                q1.quest_ref,
                ref,
                research_graph=graph,
                research_memory=runtime.owners.research_memory,
                path=path,
            )

        for bad_ref in ("asset_version_misspelled_missing", foreign_asset.version_ref):
            outcome = _scientific_outcome()
            outcome["key_findings"][0]["evidence_refs"] = [bad_ref]
            with pytest.raises(ContractViolation) as exc:
                validate_scientific_outcome(
                    outcome,
                    frozen_evidence_closure=[],
                    frozen_research_context=_research_context(),
                    evidence_ref_resolver=resolver,
                )
            assert exc.value.code == "reference.invalid"
            assert exc.value.path == "outcome.key_findings[0].evidence_refs[0]"
    finally:
        runtime.close()


def test_f8_a_reject_stage_completion_candidate_closes_old_attempt_across_stages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Idea local completion rejection
    idea_rt = _idea_runtime(tmp_path / "idea-reject", _DeterministicIdeaSkill())
    try:
        _confirm_idea_quest(idea_rt)
        started = idea_rt.idea_stage.start("idea-reject-start")
        assert idea_rt.idea_stage.process_once()
        owner = idea_rt.owners.agent_runtime
        run = owner.query_idea_stage_run(started["stage_run_request"]["request_ref"])
        assert run is not None and run.primary_draft is not None
        rejection = owner.reject_stage_local_candidate(
            unit_ref=run.primary_invocation.invocation_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            primary_draft_hash=run.primary_draft.draft_hash,
            native_session_ref=run.native_session_ref,
            candidate={"phase": "local", "result": run.primary_draft.draft},
            reason_code="idea_local_result_contract_invalid",
            detail_code="codex_output_invalid",
            feedback=("Fix Idea output.",),
        )
        assert owner.query_stage_completion_rejection(run.attempt_ref) == rejection
        with idea_rt._database.read() as connection:
            att = connection.execute(
                text("SELECT status, closed_at, created_at FROM ar_stage_attempts WHERE attempt_ref = :ref"),
                {"ref": run.attempt_ref},
            ).one()
        assert att.status == "rejected"
        assert att.closed_at is not None and float(att.closed_at) >= float(att.created_at)
    finally:
        idea_rt.close()

    # 2. Plan primary completion rejection AND Gen 2 completion rejection after domain rejection
    plan_rt = _plan_runtime(
        tmp_path / "plan-reject",
        idea_skill=_PlanIdeaSkill(),
        plan_skill=_DeterministicPlanSkill(no_gap=False),
    )
    try:
        _confirm_direct_quest(plan_rt)
        _finish_plan_idea_stage(plan_rt)
        owner = plan_rt.owners.agent_runtime
        run1 = None
        for _ in range(4):
            assert plan_rt.plan_stage.process_once()
            plan_view = plan_rt.plan_stage.query_current()
            req = plan_view["stage_run_request"]
            if req is not None:
                run1 = owner.query_plan_stage_run(req["request_ref"])
                if run1 is not None:
                    break
        assert run1 is not None
        owner.begin_provider_unit(
            unit_ref=run1.primary_invocation.invocation_ref,
            operation_ref=run1.primary_invocation.operation_ref,
            run_ref=run1.run_ref,
            attempt_ref=run1.attempt_ref,
            fence_ref=run1.fence_ref,
            unit_kind="plan_primary",
        )
        rej1 = owner.reject_stage_completion_candidate(
            unit_ref=run1.primary_invocation.invocation_ref,
            run_ref=run1.run_ref,
            attempt_ref=run1.attempt_ref,
            fence_ref=run1.fence_ref,
            native_session_ref="native-plan-session:1",
            candidate={"phase": "primary", "result": {"bad": True}},
            reason_code="plan_primary_result_contract_invalid",
            detail_code="plan_reuse_material_ref_invalid",
            feedback=("Invalid reuse_material_refs.",),
        )
        assert owner.query_stage_completion_rejection(run1.attempt_ref) == rej1
        with plan_rt._database.read() as connection:
            att1 = connection.execute(
                text("SELECT status, closed_at FROM ar_stage_attempts WHERE attempt_ref = :ref"),
                {"ref": run1.attempt_ref},
            ).one()
        assert att1.status == "rejected" and att1.closed_at is not None
    finally:
        plan_rt.close()

    # 3. Gen 2 attempt with predecessor_attempt_ref IS NOT NULL (after RG domain rejection)
    monkeypatch.setenv("META_RESEARCH_REJECTION_BACKOFF_BASE_SECONDS", "0")
    plan_gen2_rt = _plan_runtime(
        tmp_path / "gen2-domain-then-completion-reject",
        idea_skill=_PlanIdeaSkill(),
        plan_skill=_DomainThenCompletionRejectedPlanSkill(),
    )
    try:
        _confirm_direct_quest(plan_gen2_rt)
        _finish_plan_idea_stage(plan_gen2_rt)
        with monkeypatch.context() as bypass:
            bypass.setattr(plan_gen2_rt.plan_stage, "_assemble_plan_draft_evidence", lambda _req, draft: draft)
            bypass.setattr(plan_gen2_rt.plan_stage, "_assemble_plan_result_evidence", lambda _req, result: result)
            for _ in range(12):
                plan_gen2_rt.plan_stage.process_once()
                current = plan_gen2_rt.plan_stage.query_current()
                if current["plan_acceptance"]["status"] == "rejected":
                    break
        for _ in range(12):
            plan_gen2_rt.plan_stage.process_once()
            current = plan_gen2_rt.plan_stage.query_current()
            if current["run"] is not None and current["run"]["attempt_generation"] == 3:
                break
        current = plan_gen2_rt.plan_stage.query_current()
        assert current["run"] is not None and current["run"]["attempt_generation"] == 3
        with plan_gen2_rt._database.read() as connection:
            gen2_row = connection.execute(
                text(
                    "SELECT generation, predecessor_attempt_ref, status, closed_at "
                    "FROM ar_stage_attempts WHERE run_ref = :run AND generation = 2"
                ),
                {"run": current["run"]["run_ref"]},
            ).one()
        assert gen2_row.predecessor_attempt_ref is not None
        assert gen2_row.status == "rejected"
        assert gen2_row.closed_at is not None
    finally:
        plan_gen2_rt.close()

    # 4. Bundle local completion rejection
    bundle_rt = _current_bundle_runtime(tmp_path / "bundle-local-reject")
    try:
        _confirm_direct_quest(bundle_rt)
        _finish_idea_stage(bundle_rt)
        _finish_plan_stage(bundle_rt)
        for _ in range(8):
            view = bundle_rt.bundle_stage.query_current()
            req = view["stage_run_request"]
            if req is not None:
                b_run = bundle_rt.owners.agent_runtime.query_bundle_stage_run(req["request_ref"])
                if b_run is not None and b_run.primary_draft is not None:
                    break
            bundle_rt.bundle_stage.process_once()
        b_owner = bundle_rt.owners.agent_runtime
        b_run = b_owner.query_bundle_stage_run(bundle_rt.bundle_stage.query_current()["stage_run_request"]["request_ref"])
        assert b_run is not None and b_run.primary_draft is not None
        b_rej = b_owner.reject_stage_local_candidate(
            unit_ref=b_run.primary_invocation.invocation_ref,
            run_ref=b_run.run_ref,
            attempt_ref=b_run.attempt_ref,
            fence_ref=b_run.fence_ref,
            primary_draft_hash=b_run.primary_draft.draft_hash,
            native_session_ref=b_run.native_session_ref,
            candidate={"phase": "local", "result": b_run.primary_draft.draft},
            reason_code="bundle_local_result_contract_invalid",
            detail_code="bundle_result_contract_invalid",
            feedback=("Fix bundle candidate.",),
        )
        assert b_owner.query_stage_completion_rejection(b_run.attempt_ref) == b_rej
        with bundle_rt._database.read() as connection:
            b_att = connection.execute(
                text("SELECT status, closed_at FROM ar_stage_attempts WHERE attempt_ref = :ref"),
                {"ref": b_run.attempt_ref},
            ).one()
        assert b_att.status == "rejected" and b_att.closed_at is not None
    finally:
        bundle_rt.close()


def test_s2_3_sse_stream_closes_immediately_on_app_shutdown(tmp_path: Path) -> None:
    runtime = _idea_runtime(tmp_path / "sse-unit", _DeterministicIdeaSkill())
    try:
        app = create_app(runtime, base_url="http://127.0.0.1:18999", control_key="ctrl-key-1234567890")
        request_shutdown = getattr(app.state, "request_shutdown", None)
        assert callable(request_shutdown), "app.state.request_shutdown must be installed"
        shutdown_signal = getattr(app.state, "stream_shutdown", None)
        assert shutdown_signal is not None

        async def exercise() -> None:
            async def _not_disconnected() -> bool:
                return False

            token = runtime.authentication.issue_session().token
            request = SimpleNamespace(
                state=SimpleNamespace(session_token=token),
                is_disconnected=_not_disconnected,
            )
            current_rev = runtime.feed.current_revision()
            updates = WorkerHealthUpdates()
            stream_with_updates = _event_stream(runtime, request, current_rev, updates, shutdown=shutdown_signal)
            stream_no_updates = _event_stream(runtime, request, current_rev, None, shutdown=shutdown_signal)
            chat_stream = _chat_reply_stream(
                runtime,
                request,
                lambda: {"turn_ref": "t1", "status": "running", "text": ""},
                {"turn_ref": "t1", "status": "running", "text": ""},
                shutdown=shutdown_signal,
            )
            assert await asyncio.wait_for(anext(stream_no_updates), timeout=1.5) == ": keep-alive\n\n"
            assert "event: message" in await asyncio.wait_for(anext(chat_stream), timeout=0.5)

            waiter_task = asyncio.create_task(anext(stream_with_updates))
            chat_waiter = asyncio.create_task(anext(chat_stream))
            await asyncio.sleep(0.05)
            request_shutdown()
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(waiter_task, timeout=0.5)
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(anext(stream_no_updates), timeout=0.5)
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(chat_waiter, timeout=0.5)

        asyncio.run(exercise())
    finally:
        runtime.close()


@pytest.mark.skipif(
    os.name != "posix",
    reason="the foreground-daemon exit-code assertion requires POSIX signals",
)
def test_s2_3_daemon_stop_with_live_sse_has_zero_shutdown_timeout_or_5xx_in_stderr(
    tmp_path: Path,
) -> None:
    data_root = prepare_data_root(tmp_path / "sse-daemon-stop")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    command = [sys.executable, "-c", "from meta_research.cli import main; raise SystemExit(main())"]
    environment = dict(os.environ)
    environment.update({"TMPDIR": "/dev/shm", "SQLITE_TMPDIR": "/dev/shm"})
    stderr_path = tmp_path / "daemon.stderr.log"
    stderr_handle = stderr_path.open("w+", encoding="utf-8")
    daemon_process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "meta_research.daemon",
            "--data-root",
            str(data_root.root),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr_handle,
        env=environment,
    )
    stream_socket: socket.socket | None = None
    try:
        ready_deadline = time.monotonic() + 20.0
        while time.monotonic() < ready_deadline:
            state = read_runtime_state(data_root)
            if state is not None and state.status == "running":
                break
            if daemon_process.poll() is not None:
                raise AssertionError(f"daemon exited early: {daemon_process.returncode}")
            time.sleep(0.05)
        else:
            raise AssertionError("daemon did not become running")

        issued: subprocess.CompletedProcess[str] | None = None
        session_deadline = time.monotonic() + 20.0
        while time.monotonic() < session_deadline:
            candidate = subprocess.run(
                [*command, "session", "--data-root", str(data_root.root), "--json"],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
                env=environment,
            )
            if candidate.returncode == 0:
                issued = candidate
                break
            time.sleep(0.05)
        assert issued is not None
        bootstrap_token = str(json.loads(issued.stdout)["bootstrap_token"])
        base_url = f"http://127.0.0.1:{port}"
        with httpx.Client(base_url=base_url, timeout=5, trust_env=False) as client:
            exchanged = client.post("/auth/bootstrap", headers={"Origin": base_url}, json={"token": bootstrap_token})
            exchanged.raise_for_status()
            cookie_header = "; ".join(f"{cookie.name}={cookie.value}" for cookie in client.cookies.jar)

        stream_socket = socket.create_connection(("127.0.0.1", port), timeout=5)
        stream_socket.sendall(
            (
                "GET /api/v1/events HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                "Accept: text/event-stream\r\n"
                f"Cookie: {cookie_header}\r\n"
                "Connection: keep-alive\r\n\r\n"
            ).encode("ascii")
        )
        response = b""
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            response += stream_socket.recv(4096)
            if b"\r\n\r\n" in response and (b"event:" in response or b": keep-alive" in response):
                break
        assert response.startswith(b"HTTP/1.1 200 OK\r\n")

        daemon_exit_codes: list[int] = []
        daemon_reaped = threading.Event()

        def reap_daemon() -> None:
            daemon_exit_codes.append(daemon_process.wait())
            daemon_reaped.set()

        reaper = threading.Thread(target=reap_daemon, daemon=True)
        reaper.start()
        stop_started = time.monotonic()
        stopped = subprocess.run(
            [*command, "stop", "--data-root", str(data_root.root), "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
            env=environment,
        )
        stop_elapsed = time.monotonic() - stop_started
        assert daemon_reaped.wait(timeout=10)
        stderr_handle.flush()
        daemon_stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
        assert stopped.returncode == 0
        assert daemon_exit_codes == [0]
        assert stop_elapsed < DAEMON_CONNECTION_DRAIN_SECONDS - 1.0, (
            f"SSE delayed daemon stop to {stop_elapsed:.2f}s (drain={DAEMON_CONNECTION_DRAIN_SECONDS}s)"
        )
        assert "timeout graceful shutdown exceeded" not in daemon_stderr
        assert "Exception in ASGI application" not in daemon_stderr
        assert "CancelledError" not in daemon_stderr
    finally:
        if stream_socket is not None:
            stream_socket.close()
        if daemon_process.poll() is None:
            daemon_process.kill()
            daemon_process.wait(timeout=5)
        stderr_handle.close()


def test_p0_1_oversized_diagnostic_bounds_feedback_for_ar_rejection(tmp_path: Path) -> None:
    plan = _r8_plan_document()
    context, context_hash = _bundle_context(plan)
    oversized_payload = _r8_f1_primary_payload()
    oversized_key = "k" * 4096
    oversized_payload["target_plan"]["initial_strategy_update"]["candidates"][0]["candidate"][
        "experiment_keys"
    ] = [oversized_key]

    adapter = _bundle_adapter(tmp_path / "p0-1-primary", oversized_payload)
    req = BundleSkillRequest(
        accepted_question_content=_question_content(),
        stage_request_ref="stage-request:p0-1",
        run_ref="bundle-run:p0-1",
        attempt_ref="bundle-attempt:p0-1",
        fence_ref="bundle-fence:p0-1",
        cycle_ref="cycle:bundle-1",
        question_ref="question:bundle-1",
        formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:p0-1",
        context_pack_hash=context_hash,
        context_pack=context,
        plan_document=plan,
        root_session_ref="ar-session:p0-1",
        runtime_binding=adapter.runtime_binding(),
        inbox_checkpoint=_inbox_checkpoint(
            run_ref="bundle-run:p0-1",
            attempt_ref="bundle-attempt:p0-1",
            fence_ref="bundle-fence:p0-1",
        ),
        job_ref="bundle-job:p0-1",
    )
    with pytest.raises(IdeaSkillUnavailable) as caught:
        adapter.generate_draft(req)
    assert caught.value.rejected_feedback
    assert all(
        isinstance(item, str) and bool(item.strip()) and len(item) <= 4096
        for item in caught.value.rejected_feedback
    )
    assert any(
        "candidates[0].candidate.experiment_keys" in item
        and "fold0_baselines_and_structure_diagnosis" in item
        for item in caught.value.rejected_feedback
    )

    bundle_rt = _current_bundle_runtime(tmp_path / "p0-1-ar-rt")
    try:
        _confirm_direct_quest(bundle_rt)
        _finish_idea_stage(bundle_rt)
        _finish_plan_stage(bundle_rt)
        for _ in range(8):
            view = bundle_rt.bundle_stage.query_current()
            req_view = view["stage_run_request"]
            if req_view is not None:
                run = bundle_rt.owners.agent_runtime.query_bundle_stage_run(req_view["request_ref"])
                if run is not None:
                    break
            bundle_rt.bundle_stage.process_once()
        run = bundle_rt.owners.agent_runtime.query_bundle_stage_run(
            bundle_rt.bundle_stage.query_current()["stage_run_request"]["request_ref"]
        )
        assert run is not None
        owner = bundle_rt.owners.agent_runtime
        owner.begin_provider_unit(
            unit_ref=run.primary_invocation.invocation_ref,
            operation_ref=run.primary_invocation.operation_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            unit_kind="bundle_primary",
        )
        rejection = owner.reject_stage_completion_candidate(
            unit_ref=run.primary_invocation.invocation_ref,
            run_ref=run.run_ref,
            attempt_ref=run.attempt_ref,
            fence_ref=run.fence_ref,
            native_session_ref="native-bundle-p0-1",
            candidate=oversized_payload,
            reason_code=caught.value.code,
            detail_code=caught.value.rejected_detail_code or "formal_target_candidate_experiment_invalid",
            feedback=caught.value.rejected_feedback,
        )
        assert rejection.attempt_ref == run.attempt_ref
    finally:
        bundle_rt.close()


def test_p0_2_oversized_strategy_update_protocol_error_converts_to_correction(tmp_path: Path) -> None:
    plan = _plan_document()
    context, context_hash = _bundle_context(plan)
    valid_target_plan = _target_plan(plan, context_hash)
    cand0 = valid_target_plan["initial_strategy_update"]["candidates"][0]
    exp_key = cand0["candidate"]["experiment_keys"][0]

    def _heavy_candidate(idx: int) -> dict[str, object]:
        label = f"heavy_target_{idx}"
        mc = _measurement_contract("fold0", label)
        mc["experiment_keys"] = [exp_key]
        refs = [f"asset_version_{idx}_{i}_" + ("x" * (4096 - len(f"asset_version_{idx}_{i}_"))) for i in range(700)]
        return {
            "candidate": {
                "code_changed": False,
                "depends_on_labels": [],
                "direct_accepted_input_asset_refs": refs,
                "experiment_keys": [exp_key],
                "implementation_revision_ref": None,
                "local_label": label,
                "routes": [{"known_external_operation_refs": [], "route_ref": label}],
            },
            "measurement_contract": mc,
            "risk_class": "normal",
        }

    oversized_batch_output = {
        "action": "propose_targets",
        "rationale": "Propose three large candidates within provider limit.",
        "replan_basis": None,
        "strategy_update": {
            "candidates": [_heavy_candidate(1), _heavy_candidate(2), _heavy_candidate(3)],
            "notes": "Heavy refs.",
            "requires_accepted_labels": [],
            "strategy_complete": False,
        },
    }
    batch_adapter = _bundle_adapter(tmp_path / "p0-2-batch", oversized_batch_output)
    batch_req = BundleTargetBatchRequest(
        cycle_ref="cycle:bundle-1",
        cycle_position=context["cycle_position"],
        stage_request_ref="stage-request:p0-2",
        run_ref="bundle-run:p0-2",
        attempt_ref="bundle-attempt:p0-2",
        fence_ref="bundle-fence:p0-2",
        graph_ref="target-graph:p0-2",
        formal_plan_ref="formal-plan:bundle-1",
        context_pack_ref="context-pack:bundle-1",
        context_pack_hash=context_hash,
        plan_document=plan,
        initial_target_plan=valid_target_plan,
        base_generation=0,
        base_head_receipt={"receipt_ref": "head:1"},
        current_targets=(
            {
                "target_ref": "target:1",
                "target_key": "target:fold0",
                "spec_hash": canonical_hash(cand0),
                "spec": cand0,
                "dependency_refs": [],
                "receipt": {},
            },
        ),
        target_commits=({"commit_ref": "commit:1", "target_ref": "target:1", "closure_hash": "8" * 64},),
        root_session_ref="ar-session:p0-2",
        native_session_ref="codex-bundle-primary:1",
        runtime_binding=batch_adapter.runtime_binding(),
        inbox_checkpoint=_inbox_checkpoint(
            run_ref="bundle-run:p0-2",
            attempt_ref="bundle-attempt:p0-2",
            fence_ref="bundle-fence:p0-2",
        ),
        job_ref="bundle-job:p0-2",
    )
    for caller in (
        lambda: batch_adapter.propose_target_batch(batch_req),
        lambda: recover_rejected_target_batch(batch_adapter, batch_req, "target-batch-1"),
    ):
        with pytest.raises(IdeaSkillUnavailable) as exc:
            caller()
        assert exc.value.code == "bundle_review_result_contract_invalid"
        assert exc.value.recovery_checkpoint is not None
        assert exc.value.recovery_checkpoint.get("contract_failure_detail_path") == "$"
        assert any("byte budget" in item for item in exc.value.rejected_feedback)


def test_p1_1_reasoning_asset_corruption_not_hidden_as_bad_citation(tmp_path: Path) -> None:
    runtime = _library_runtime(tmp_path / "reasoning-asset-corrupt")
    try:
        quest = _library_quest(runtime, "q1")
        asset = _library_asset(runtime, key="local")
        graph = runtime.owners.research_graph
        graph.accept_asset_role(
            binding=asset,
            role="evidence",
            quest_ref=quest.quest_ref,
            idempotency_key="local-role",
        )
        with runtime._database.write() as connection:
            connection.execute(
                text("UPDATE rg_asset_roles SET receipt_hash = :bad WHERE version_ref = :ref"),
                {"bad": "0" * 64, "ref": asset.version_ref},
            )
        with pytest.raises(OwnerConflict, match="asset_role_receipt_invalid"):
            graph.resolve_reasoning_historical_evidence_leaf(
                quest_ref=quest.quest_ref,
                ref=asset.version_ref,
            )
    finally:
        runtime.close()


def test_p1_2_target_frontier_lineage_requires_closed_rejected_attempt(tmp_path: Path) -> None:
    bundle_rt = _current_bundle_runtime(tmp_path / "p1-2-lineage")
    try:
        _confirm_direct_quest(bundle_rt)
        _finish_idea_stage(bundle_rt)
        _finish_plan_stage(bundle_rt)
        owner = bundle_rt.owners.agent_runtime
        run = None
        for _ in range(8):
            view = bundle_rt.bundle_stage.query_current()
            req_view = view["stage_run_request"]
            if req_view is not None:
                run = owner.query_bundle_stage_run(req_view["request_ref"])
                if run is not None and run.primary_draft is not None:
                    break
            bundle_rt.bundle_stage.process_once()
        assert run is not None and run.primary_draft is not None
        gen1_attempt_ref = run.attempt_ref
        gen1_fence_ref = run.fence_ref
        owner.reject_stage_local_candidate(
            unit_ref=run.primary_invocation.invocation_ref,
            run_ref=run.run_ref,
            attempt_ref=gen1_attempt_ref,
            fence_ref=gen1_fence_ref,
            primary_draft_hash=run.primary_draft.draft_hash,
            native_session_ref=run.native_session_ref,
            candidate={"phase": "local", "result": run.primary_draft.draft},
            reason_code="bundle_local_result_contract_invalid",
            detail_code="bundle_result_contract_invalid",
            feedback=("Fix bundle output.",),
        )
        gen2_run = owner.query_bundle_stage_run(run.request_ref)
        assert gen2_run is not None
        stage_run = SimpleNamespace(
            run_ref=gen2_run.run_ref,
            root_session_ref=gen2_run.root_session_ref,
            current_attempt_ref=gen2_run.attempt_ref,
            current_fence_ref=gen2_run.fence_ref,
            status="running",
        )
        dispatch = SimpleNamespace(
            run_ref=gen2_run.run_ref,
            attempt_ref=gen1_attempt_ref,
            fence_ref=gen1_fence_ref,
        )
        with bundle_rt._database.read() as connection:
            assert _target_frontier_dispatch_lineage_is_current(
                connection, stage_run=stage_run, dispatch=dispatch
            )

        with bundle_rt._database.write() as connection:
            connection.execute(
                text("UPDATE ar_stage_attempts SET closed_at = NULL WHERE attempt_ref = :ref"),
                {"ref": gen1_attempt_ref},
            )
            assert not _target_frontier_dispatch_lineage_is_current(
                connection, stage_run=stage_run, dispatch=dispatch
            )
            connection.execute(
                text(
                    "UPDATE ar_stage_attempts SET status = 'running', closed_at = NULL "
                    "WHERE attempt_ref = :ref"
                ),
                {"ref": gen1_attempt_ref},
            )
            assert not _target_frontier_dispatch_lineage_is_current(
                connection, stage_run=stage_run, dispatch=dispatch
            )
    finally:
        bundle_rt.close()


def test_p1_3_worker_health_updates_concurrent_waiters_never_lose_wakeups() -> None:
    async def exercise() -> None:
        updates = WorkerHealthUpdates()
        w0 = asyncio.create_task(updates.wait_after(0, 1.0))
        await asyncio.sleep(0.02)
        updates.publish()
        w1 = asyncio.create_task(updates.wait_after(1, 1.0))
        assert await asyncio.wait_for(w0, timeout=0.5) == 1
        await asyncio.sleep(0.02)
        updates.publish()
        assert await asyncio.wait_for(w1, timeout=0.5) == 2

        a = asyncio.create_task(updates.wait_after(2, 1.0))
        b = asyncio.create_task(updates.wait_after(2, 1.0))
        await asyncio.sleep(0.02)
        updates.publish()
        assert await asyncio.wait_for(a, timeout=0.5) == 3
        assert await asyncio.wait_for(b, timeout=0.5) == 3

    asyncio.run(exercise())


def test_p1_4_stalled_sse_send_aborts_immediately_on_shutdown(tmp_path: Path) -> None:
    runtime = _idea_runtime(tmp_path / "stalled-sse", _DeterministicIdeaSkill())
    try:
        app = create_app(runtime, base_url="http://127.0.0.1:18999", control_key="ctrl-key-1234567890")
        request_shutdown = app.state.request_shutdown
        shutdown_signal = app.state.stream_shutdown
        token_info = runtime.authentication.issue_session()

        async def exercise() -> None:
            async def endless_stream():
                yield "data: first\n\n"
                await asyncio.sleep(30)

            response = _ShutdownAwareStreamingResponse(
                endless_stream(),
                media_type="text/event-stream",
                shutdown=shutdown_signal,
            )
            body_send_entered = asyncio.Event()
            never = asyncio.Event()

            async def stalled_send(message: dict[str, object]) -> None:
                if message["type"] == "http.response.body":
                    body_send_entered.set()
                    await never.wait()

            task = asyncio.create_task(response.stream_response(stalled_send))
            await asyncio.wait_for(body_send_entered.wait(), timeout=0.5)

            app_body_entered = asyncio.Event()

            async def stalled_app_send(message: dict[str, object]) -> None:
                if message["type"] == "http.response.body":
                    app_body_entered.set()
                    await never.wait()

            async def _receive() -> dict[str, object]:
                await never.wait()
                return {"type": "http.disconnect"}

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/api/v1/events",
                "raw_path": b"/api/v1/events",
                "query_string": b"",
                "root_path": "",
                "headers": [
                    (b"host", b"127.0.0.1:18999"),
                    (b"accept", b"text/event-stream"),
                    (b"cookie", f"{SESSION_COOKIE}={token_info.token}".encode("ascii")),
                ],
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 18999),
            }
            app_task = asyncio.create_task(app(scope, _receive, stalled_app_send))
            await asyncio.wait_for(app_body_entered.wait(), timeout=1.0)

            request_shutdown()
            await asyncio.wait_for(task, timeout=0.5)
            await asyncio.wait_for(app_task, timeout=0.5)

        asyncio.run(exercise())
    finally:
        runtime.close()
