"""Actual Plan/Bundle grants preserve Owner failures and accepted work."""
import json

from meta_research.owners.common import OwnerConflict
from meta_research.semantic_mcp import SemanticCallContext
from test_public_bundle_stage import (
    _DeterministicBundleSkill, _bundle_runtime,
    _finish_plan_stage,
)
from test_public_plan_stage import _confirm_direct_quest, _finish_idea_stage
from test_root_workspace import _bundle_context, _channel, _call


def _accepted(result):
    assert not result['isError'], result
    assert json.loads(result['content'][0]['text']) == result['structuredContent']
    return result['structuredContent']


def _failure(result, code):
    assert result['isError'], result
    failure = result['structuredContent']
    assert failure['code'] == code, failure
    assert json.loads(result['content'][0]['text']) == failure
    assert failure['details']['correction']
    return failure['details']


def test_bundle_asset_intake_conflict_reconciles_original_content_and_continues(tmp_path, monkeypatch):
    runtime = _bundle_runtime(tmp_path / 'runtime', bundle_skill_provider=_DeterministicBundleSkill())
    try:
        _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        _finish_plan_stage(runtime)
        for _ in range(8):
            runtime.bundle_stage.process_once()
            current = runtime.bundle_stage.query_current()
            if current['target_graph']['status'] == 'accepted':
                break
        channel = _channel(runtime, _bundle_context(runtime))
        operation = 'research_memory.assets.intake'
        submitted = {
            'effect_id': 'original-asset-intake',
            'intake': {
                'source_kind': 'text',
                'custody_mode': 'managed',
                'display_name': 'bundle-note.txt',
                'text': 'Original bundle observation.\n',
            },
        }
        accepted = _accepted(_call(runtime, channel, operation, **submitted))
        changed = {
            'effect_id': 'original-asset-intake',
            'intake': {
                'source_kind': 'text',
                'custody_mode': 'managed',
                'display_name': 'bundle-note.txt',
                'text': 'Changed bundle observation.\n',
            },
        }
        details = _failure(_call(runtime, channel, operation, **changed), 'asset_intake_idempotency_conflict')
        assert 'original' in details['correction']
        assert _accepted(_call(runtime, channel, 'effects.reconcile',
                               operation_id=operation, effect_id='original-asset-intake'))['result'] == accepted
        version_ref = accepted['asset']['version_ref']
        original_read = _accepted(_call(runtime, channel, 'research_memory.content.read',
                                        source_ref=version_ref, version_ref=version_ref))
        assert original_read['text'] == 'Original bundle observation.\n'
        memory = runtime.owners.research_memory
        reconcile_orig = memory.reconcile_asset_intake_by_idempotency_key

        def unavailable(*args, **kwargs):
            raise OwnerConflict('asset_store_unavailable', {
                'message': 'Asset store is unavailable.',
                'correction': 'Restore the store; keep the original submission.',
                'version_ref': version_ref,
            })

        monkeypatch.setattr(memory, 'reconcile_asset_intake_by_idempotency_key', unavailable)
        details = _failure(
            _call(runtime, channel, 'effects.reconcile',
                  operation_id=operation, effect_id='original-asset-intake'),
            'asset_store_unavailable',
        )
        assert details['version_ref'] == version_ref
        monkeypatch.setattr(memory, 'reconcile_asset_intake_by_idempotency_key', reconcile_orig)
        assert _accepted(_call(runtime, channel, 'effects.reconcile',
                               operation_id=operation, effect_id='original-asset-intake'))['result'] == accepted
        assert _accepted(_call(runtime, channel, 'research_memory.content.read',
                               source_ref=version_ref, version_ref=version_ref)) == original_read
    finally:
        runtime.close()


def test_plan_stage_context_owner_failures_keep_exact_binding_and_same_grant_continues(tmp_path, monkeypatch):
    runtime = _bundle_runtime(tmp_path / 'runtime')
    try:
        quest = _confirm_direct_quest(runtime)
        _finish_idea_stage(runtime)
        run = None
        for _ in range(4):
            assert runtime.plan_stage.process_once()
            request = runtime.plan_stage.query_current()['stage_run_request']
            if request is not None:
                run = runtime.owners.agent_runtime.query_plan_stage_run(request['request_ref'])
                if run is not None:
                    break
        assert run is not None
        plan_req = runtime.owners.advancement_engine.query_plan_stage_request(quest['cycle_ref'])
        assert plan_req is not None
        context = SemanticCallContext(run.run_ref, run.attempt_ref, run.root_session_ref, run.fence_ref,
                                      run.runtime_binding_hash, 'plan', 'primary', '')
        channel = _channel(runtime, context)
        read_op = 'research_memory.stage_context.read'
        read_args = {'context_pack_ref': plan_req.context_pack_ref, 'source': 'question'}
        content = _accepted(_call(runtime, channel, read_op, **read_args))
        assert content['offset_unit'] == 'utf8_bytes'
        original = runtime.owners.research_memory.read_question_content

        def unavailable(*args, **kwargs):
            raise OwnerConflict('question_store_unavailable', {
                'message': 'Question storage is temporarily unavailable.',
                'correction': 'Restore the source; keep the selected context_pack_ref.',
                'context_pack_ref': plan_req.context_pack_ref,
            })

        monkeypatch.setattr(runtime.owners.research_memory, 'read_question_content', unavailable)
        details = _failure(_call(runtime, channel, read_op, **read_args), 'question_store_unavailable')
        assert details['context_pack_ref'] == plan_req.context_pack_ref
        monkeypatch.setattr(runtime.owners.research_memory, 'read_question_content', original)
        assert _accepted(_call(runtime, channel, read_op, **read_args)) == content
    finally:
        runtime.close()
