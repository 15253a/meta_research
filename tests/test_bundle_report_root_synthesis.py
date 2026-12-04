"""Preserve the actual accepted Chinese root synthesis at the report boundary."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from meta_research.bundle_protocol import BundleReplanBasis, BundleReport, BundleProtocolError, canonical_projection_bytes, validate_bundle_report, validate_closed_bundle_projection
from meta_research.owners.common import canonical_json
from test_bundle_batch_replan import _BatchReplan
from test_public_bundle_stage import _accept_real_target_root_commit
from test_target_root_finalizer import _current_bundle_runtime
from test_quest_research_time import _control


def _actual_basis():
    basis = json.loads((Path(__file__).parent/'fixtures/bundle_replan_basis_real_274.json').read_text(encoding='utf-8'))['basis']
    basis.pop('source_target_commit_refs', None)
    return basis


class _ActualSynthesis(_BatchReplan):
    def propose_target_batch(self, request):
        result = super().propose_target_batch(request)
        self.basis = _actual_basis()
        result.replan_basis = self.basis
        return result


def test_accepted_chinese_synthesis_survives_pause_restart_without_new_model(tmp_path):
    provider = _ActualSynthesis()
    runtime = _current_bundle_runtime(tmp_path/'real-synthesis', bundle_skill=provider)
    try:
        _accept_real_target_root_commit(runtime)
        owner = runtime.owners.agent_runtime
        request_ref = runtime.bundle_stage.query_current()['stage_run_request']['request_ref']
        run = owner.query_bundle_stage_run(request_ref)
        graph = runtime.owners.research_graph.query_target_graph(request_ref)
        commits = runtime.owners.research_graph.query_target_commits(graph.graph_ref)
        for _ in range(8):
            runtime.bundle_stage.process_once()
            decisions = owner.query_bundle_dispatch_decisions(run.run_ref)
            if decisions and decisions[-1].action == 'replan_required':
                break
        decision = decisions[-1]
        assert decision.state['batch_replan']['basis'] == provider.basis
        encoded = canonical_json(provider.basis)
        assert len(encoded.encode('utf-8')) > 4096
        assert owner.query_bundle_run_report(run.run_ref) is None
        _control(runtime, graph.quest_ref, 'pause', 'accepted-synthesis-maintenance-pause')
        root = runtime.data_root.root
        runtime.close()
        runtime = _current_bundle_runtime(root, bundle_skill=provider)
        owner = runtime.owners.agent_runtime
        _control(runtime, graph.quest_ref, 'resume', 'accepted-synthesis-maintenance-resume')
        for _ in range(16):
            runtime.bundle_stage.process_once()
            if runtime.owners.advancement_engine.query_bundle_stage_commit(request_ref) is not None:
                break
        report = owner.query_bundle_run_report(run.run_ref)
        assert report is not None
        assert report.report.replan_synthesis == BundleReplanBasis(
            work_summary=provider.basis['work_summary'],
            limitations=tuple(provider.basis['limitations']),
            unfinished_work=tuple(provider.basis['unfinished_work']),
            next_focus=provider.basis['next_focus'],
        )
        assert report.report.accepted_target_commit_refs == tuple(c.commit_ref for c in commits)
        assert owner.query_bundle_dispatch_decisions(run.run_ref)[-1] == decision
        assert owner.query_bundle_stage_run(request_ref).attempt_ref == decision.attempt_ref
        assert len(provider.batches) == 1 and provider.coordination == []
        committed = runtime.owners.advancement_engine.query_bundle_stage_commit(request_ref)
        assert committed is not None
        assert committed.closure['bundle_report']['replan_synthesis']['work_summary'] == provider.basis['work_summary']
        # The next Stage reads the actual accepted closure, not an enum-only
        # substitute. Do not invoke a new model in this engineering regression.
        runtime.reasoning_stage.process_once()
        request = runtime.owners.advancement_engine.query_reasoning_stage_request(graph.cycle_ref)
        assert request is not None
        assert _contains(request.context_pack, provider.basis['work_summary'])
    finally:
        runtime.close()


def _contains(value, expected):
    if value == expected:
        return True
    if isinstance(value, dict):
        return any(_contains(item, expected) for item in value.values())
    if isinstance(value, list):
        return any(_contains(item, expected) for item in value)
    return False


def _report(text, *, replan_synthesis=None):
    return BundleReport(disposition='replan_required', stage_request_ref='request', formal_plan_ref='plan',
        accepted_target_commit_refs=('target-commit:1',), accepted_evaluation_attempt_refs=(), metric_result_refs=(),
        execution_attempt_refs=(), execution_fence_refs=(), checkpoint_artifact_refs=(),
        realized_experiment_keys=(), remaining_experiment_keys=('unfinished',), semantic_change_required=(text,),
        replan_synthesis=replan_synthesis)


def test_long_synthesis_is_exact_and_still_obeys_whole_report_capacity():
    basis = _actual_basis()
    synth = BundleReplanBasis(
        work_summary=basis['work_summary'],
        limitations=tuple(basis['limitations']),
        unfinished_work=tuple(basis['unfinished_work']),
        next_focus=basis['next_focus'],
    )
    report = _report('Need successor Plan.', replan_synthesis=synth)
    assert len(validate_bundle_report(report)) == 64
    assert report.replan_synthesis == synth
    with pytest.raises(BundleProtocolError, match='budget'):
        validate_closed_bundle_projection(report, max_serialized_bytes=len(canonical_projection_bytes(report))-1)


def test_long_synthesis_does_not_weaken_other_reference_field_limits():
    value = canonical_json(_actual_basis())
    report = replace(_report('short reason'), evidence_refs=(value,))
    with pytest.raises(BundleProtocolError, match='oversized text'):
        validate_bundle_report(report)
