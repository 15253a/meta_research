"""Selected Stage material travels through the public intake and exact reader."""
import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta_research.owners.common import canonical_hash
from meta_research.semantic_mcp import SemanticCallContext
from meta_research.semantic_owner_gateway import create_semantic_owner_gateway
from test_dataset_effect_scope_recovery import _scope
from test_root_workspace import _make, _channel, _call, _accepted
from test_root_human_request_lifecycle import _open_arguments
from test_public_plan_stage import _confirm_direct_quest


def channel(runtime, question=None, generation=1, *, stage_name='intake-stage'):
    if question is None:
        _confirm_direct_quest(runtime)
    admitted = runtime.idea_stage.start(stage_name)
    run = runtime.owners.agent_runtime.query_idea_stage_run(
        admitted['stage_run_request']['request_ref']
    )
    assert run is not None
    context = SemanticCallContext(
        run.run_ref,
        run.attempt_ref,
        run.root_session_ref,
        run.fence_ref,
        run.runtime_binding_hash,
        'idea',
        'primary',
        '',
    )
    resident = _channel(runtime, context)

    def call(operation, **arguments):
        return _call(runtime, resident, operation, **arguments)

    return context, call


def context_channel(runtime, context):
    from meta_research.root_capabilities import ROOT_ROLE_OPERATION_DELTAS
    from meta_research.semantic_mcp import ROOT_AGENT_COMMON_OPERATION_IDS

    gateway = create_semantic_owner_gateway(
        research_graph=runtime.owners.research_graph,
        research_memory=runtime.owners.research_memory,
        agent_runtime=runtime.owners.agent_runtime,
        advancement_engine=runtime.owners.advancement_engine,
        human_collaboration=runtime.owners.human_collaboration,
        human_collaboration_snapshot=runtime.owners.human_collaboration.query_snapshot,
    )
    allowed = tuple(
        ROOT_ROLE_OPERATION_DELTAS[context.root_kind] + ROOT_AGENT_COMMON_OPERATION_IDS
    )
    token, _ = gateway.issue_channel(
        run_ref=context.run_ref,
        attempt_ref=context.attempt_ref,
        root_session_ref=context.root_session_ref,
        fence_ref=context.fence_ref,
        capability_binding_hash=context.capability_binding_hash,
        root_kind=context.root_kind,
        phase=context.phase,
        operation_ids=allowed,
    )

    def call(operation, **arguments):
        _, result = gateway.dispatch(
            token.token,
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': operation, 'arguments': arguments}},
        )
        return result['result']

    return call


def _retire_idea_run(runtime, run_ref: str) -> None:
    from sqlalchemy import text as sql_text

    with runtime.owners.agent_runtime._database.write() as conn:
        conn.execute(
            sql_text("UPDATE ar_run_controls SET status = 'completed' WHERE run_ref = :run_ref"),
            {"run_ref": run_ref},
        )


def _seed_material(runtime, quest_ref, path, description):
    human = runtime.owners.human_collaboration
    selection = runtime.root_workspaces.server_files.inspect(str(path), description=description)
    submission = {
        'receiver': {'kind': 'acquired', 'quest_ref': quest_ref, 'roots': []},
        'selections': [selection],
        'description': description,
    }
    with human._database.fenced_write() as connection:
        ref = human._insert_material_submission(
            connection,
            command=submission,
            key='seed-' + canonical_hash({'quest': quest_ref, 'path': str(path)}),
            anchor_kind='acquired',
            anchor_ref=quest_ref,
            validate_receiver=False,
        )
    return human.query_material_submission(ref)


@pytest.mark.parametrize('custody', ['managed', 'linked_local'])
@pytest.mark.parametrize('directory', [False, True])
def test_selected_workspace_binary_or_directory_has_exact_reader_and_replay(tmp_path, custody, directory):
    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(quest_ref=confirmed['quest_ref'], question_ref=confirmed['question_ref'])
        context, call = channel(runtime, question, stage_name=f'intake-{custody}-{directory}')
        location = runtime.owners.human_collaboration._root_workspaces.bind_runtime(context).location
        source = location.directory / 'selected'
        literal = b'\xff\x00selected binary\x80'
        if directory:
            source.mkdir()
            (source / 'empty').mkdir()
            (source / 'data.bin').write_bytes(literal)
            (source / 'notes.txt').write_text('A separately selected directory entry.')
        else:
            source.write_bytes(literal)
        (location.directory / 'unselected.bin').write_bytes(b'not selected')
        args = {'effect_id':'select', 'intake': {'source_kind':'local_path', 'custody_mode':custody,
            'display_name':'selected', 'source': {'kind':'workspace',
                'workspace_ref':location.workspace_ref, 'path':'selected'}}}
        result = call('research_memory.assets.intake', **args)
        assert not result['isError'], result
        accepted = result['structuredContent']
        assert accepted['status'] == 'accepted', accepted
        assert accepted['asset']['custody_modes'] == [custody]
        assert 'producer_kind' not in accepted['asset']['provenance']
        reader = accepted['reader']
        args_read = dict(reader['arguments'])
        if directory:
            manifest = call(reader['operation_id'], **args_read)['structuredContent']
            assert {entry['path'] for entry in manifest['items'] if entry['kind'] == 'file'} == {'data.bin', 'notes.txt'}
            assert {entry['path'] for entry in manifest['items'] if entry['kind'] == 'directory'} == {'empty'}
            args_read['entry_path'] = 'data.bin'
        page = call(reader['operation_id'], **args_read)
        assert not page['isError'], page
        assert page['structuredContent']['text'] is None and page['structuredContent']['complete'] is True
        assert 'encoding' not in page['structuredContent'] and Path(page['structuredContent']['access_path']).read_bytes() == literal
        assert call('research_memory.assets.intake', **args)['structuredContent'] == accepted
        assert call('effects.reconcile', operation_id='research_memory.assets.intake', effect_id='select')['structuredContent']['result'] == accepted
        if not directory:
            source.unlink()
            assert call('effects.reconcile', operation_id='research_memory.assets.intake', effect_id='select')['structuredContent']['result'] == accepted
            after = call(reader['operation_id'], **args_read)
            assert after['isError'] is (custody == 'linked_local')
    finally:
        runtime.close()


def test_intake_checks_current_source_authority_and_keeps_declared_provenance_unverified(tmp_path):
    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(quest_ref=confirmed['quest_ref'], question_ref=confirmed['question_ref'])
        context, call = channel(runtime, question, stage_name='intake-auth')
        human = runtime.owners.human_collaboration
        location = human._root_workspaces.bind_runtime(context).location
        (location.directory / 'sample.bin').write_bytes(b'\xffsample')
        source = {'kind':'workspace', 'workspace_ref':location.workspace_ref, 'path':'sample.bin'}
        intake = {'source_kind':'local_path', 'custody_mode':'managed', 'display_name':'sample.bin', 'source':source}
        missing = call('research_memory.assets.intake', effect_id='missing',
            intake={**intake, 'source':{**source, 'path':'missing.bin'}})
        assert missing['structuredContent']['code'] == 'material_missing'
        denied = call('research_memory.assets.intake', effect_id='denied',
            intake={**intake, 'source':{**source, 'workspace_ref':'not-authorized'}})
        assert denied['structuredContent']['code'] == 'workspace_not_visible'
        traversal = call('research_memory.assets.intake', effect_id='traversal',
            intake={**intake, 'source':{**source, 'path':'../outside'}})
        assert traversal['structuredContent']['code'] == 'material_path_invalid'
        ambiguous = call('research_memory.assets.intake', effect_id='ambiguous', intake={**intake, 'text':'wrong'})
        assert ambiguous['isError']
        forged = call('research_memory.assets.intake', effect_id='forged',
            intake={**intake, 'provenance':{'producer_kind':'target_workspace'}})
        assert forged['structuredContent']['code'] == 'target_note_provenance_reserved'
        absent = call('effects.reconcile', operation_id='research_memory.assets.intake', effect_id='unknown')
        assert absent['structuredContent'] == {'status':'not_applied', 'result':None}
        accepted = call('research_memory.assets.intake', effect_id='declared',
            intake={**intake, 'provenance':{'claim':'Provided by a collaborator; not independently verified.'}})
        assert not accepted['isError'], accepted
        provenance = accepted['structuredContent']['asset']['provenance']
        assert provenance['source_work']['work_ref'] == context.run_ref
        assert provenance['declared_provenance']['claim'].startswith('Provided by')
        assert 'producer_kind' not in provenance
        stale_channel = context_channel(runtime, context)
        _retire_idea_run(runtime, context.run_ref)
        stale = stale_channel('research_memory.assets.intake', effect_id='stale', intake=intake)
        assert stale['isError'] and 'scope_stale' in stale['structuredContent']['code']
    finally:
        runtime.close()


@pytest.mark.parametrize('custody', ['managed', 'linked_local'])
def test_material_directory_intake_retains_original_receiver_and_selected_subtree(tmp_path, custody):
    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(quest_ref=confirmed['quest_ref'], question_ref=confirmed['question_ref'])
        context, call = channel(runtime, question, stage_name=f'intake-mat-{custody}')
        original = tmp_path / 'external'
        original.mkdir()
        (original / 'keep.bin').write_bytes(b'\xfeexternal')
        (original / 'not-selected.bin').write_bytes(b'untouched')
        registered = _seed_material(runtime, confirmed['quest_ref'], original, 'Received data for analysis.')
        reference = registered['references'][0]['reference_ref']
        args = {'effect_id':'external', 'intake':{'source_kind':'local_path', 'custody_mode':custody,
            'display_name':'keep.bin', 'source':{'kind':'material', 'reference_ref':reference, 'path':'keep.bin'}}}
        accepted = call('research_memory.assets.intake', **args)
        assert not accepted['isError'], accepted
        value = accepted['structuredContent']
        assert value['status'] == 'accepted', value
        assert value['asset']['provenance']['receiver'] == registered['receiver']
        assert 'producer_kind' not in value['asset']['provenance']
        roles = runtime.owners.research_graph.query_asset_roles(
            quest_ref=confirmed['quest_ref'],
            role='quest_source_material',
            version_refs=(value['asset']['version_ref'],),
        )
        assert len(roles) == 1
        assert roles[0].quest_ref == confirmed['quest_ref']
        reader = value['reader']
        page = call(reader['operation_id'], **reader['arguments'])
        assert page['structuredContent']['text'] is None and Path(page['structuredContent']['access_path']).read_bytes() == b'\xfeexternal'
        assert (original / 'not-selected.bin').read_bytes() == b'untouched'
        (original / 'keep.bin').unlink()
        assert call('effects.reconcile', operation_id='research_memory.assets.intake', effect_id='external')['structuredContent']['result'] == value
    finally:
        runtime.close()


def test_large_linked_local_material_intake_streams_synchronously_and_survives_lease_sweep(tmp_path):
    from sqlalchemy import text as sql_text

    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(quest_ref=confirmed['quest_ref'], question_ref=confirmed['question_ref'])
        context, call = channel(runtime, question, stage_name='intake-large-linked')
        big = tmp_path / 'large-dataset.bin'
        with big.open('wb') as f:
            f.truncate(65 * 1024 * 1024)
        registered = _seed_material(runtime, confirmed['quest_ref'], big, 'Large 65MiB dataset.')
        reference = registered['references'][0]['reference_ref']
        args = {'effect_id':'large-linked', 'intake':{'source_kind':'local_path', 'custody_mode':'linked_local',
            'display_name':'large-dataset.bin', 'source':{'kind':'material', 'reference_ref':reference, 'path':''}}}
        accepted = call('research_memory.assets.intake', **args)
        assert not accepted['isError'], accepted
        value = accepted['structuredContent']
        assert value['status'] == 'accepted', value
        assert value['asset']['custody_modes'] == ['linked_local']
        assert value['asset']['byte_count'] == 65 * 1024 * 1024
        roles = runtime.owners.research_graph.query_asset_roles(
            quest_ref=confirmed['quest_ref'],
            role='quest_source_material',
            version_refs=(value['asset']['version_ref'],),
        )
        assert len(roles) == 1
        # Verify effect_scope_required=1 rows are never reset to queued by lease expiry
        memory = runtime.owners.research_memory
        with memory._database.write() as conn:
            conn.execute(
                sql_text(
                    "INSERT INTO rm_asset_intakes "
                    "(job_ref, idempotency_key, request_hash, status, attempt_count, next_attempt_at, "
                    "request_json, request_source_kind, request_custody_mode, started_at, created_at, updated_at) "
                    "VALUES ('job-sync-test', 'key-sync-test', :request_hash, 'processing', 1, 0, "
                    ":request_json, 'local_path', 'linked_local', 1.0, 1.0, 1.0)"
                ),
                {"request_hash": "a" * 64, "request_json": '{"effect_scope_required":true}'},
            )
        memory.process_asset_intake_once()
        with memory._database.read() as conn:
            row = conn.execute(sql_text("SELECT status FROM rm_asset_intakes WHERE job_ref='job-sync-test'")).one()
            assert row.status == 'processing'
    finally:
        runtime.close()


@pytest.mark.parametrize('boundary', ['source_change', 'revocation'])
@pytest.mark.parametrize('custody', ['managed', 'linked_local'])
@pytest.mark.parametrize('directory', [False, True])
def test_intake_rechecks_source_and_fence_before_accepting_prepared_bytes(tmp_path, monkeypatch, boundary, custody, directory):
    import hashlib
    import os
    import meta_research.server_materials as server_materials
    from meta_research.owners.research_memory import _file_matches

    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        question = SimpleNamespace(quest_ref=confirmed['quest_ref'], question_ref=confirmed['question_ref'])
        context, call = channel(runtime, question, stage_name=f'intake-recheck-{boundary}-{custody}-{directory}')
        location = runtime.root_workspaces.bind_runtime(context).location
        source = location.directory / 'selected.txt'
        if directory:
            source.mkdir()
        content_source = source / 'entry.txt' if directory else source
        content_source.write_bytes(b'original bytes')
        source_stat = source.stat()
        content_stat = content_source.stat()
        observed = server_materials.observation(source_stat)
        observe = server_materials.observation
        if boundary == 'source_change':
            # Coarse timestamps and a warm fingerprint must not turn unchanged
            # metadata into proof of unchanged original bytes.
            assert _file_matches(content_source, 14, hashlib.sha256(b'original bytes').hexdigest())
            monkeypatch.setattr(server_materials, 'observation', lambda info:
                observed if (info.st_dev, info.st_ino) == (source_stat.st_dev, source_stat.st_ino)
                else observe(info))
        memory = runtime.owners.research_memory
        original = memory._accept_prepared_asset
        def intervene(*args, **kwargs):
            monkeypatch.setattr(memory, '_accept_prepared_asset', original)
            if boundary == 'source_change':
                content_source.write_bytes(b'changed bytes!')
                os.utime(content_source, ns=(content_stat.st_atime_ns, content_stat.st_mtime_ns))
                assert server_materials.observation(source.stat()) == observed
            else:
                _retire_idea_run(runtime, context.run_ref)
            return original(*args, **kwargs)
        monkeypatch.setattr(memory, '_accept_prepared_asset', intervene)
        result = call('research_memory.assets.intake', effect_id='changed-before-accept',
            intake={'source_kind':'directory' if directory else 'local_path', 'custody_mode':custody, 'display_name':'selected.txt',
                'source':{'kind':'workspace', 'workspace_ref':location.workspace_ref, 'path':'selected.txt'}})
        assert not result['isError'], result
        value = result['structuredContent']
        assert value['asset'] is None
        assert value['status'] == ('queued' if boundary == 'source_change' else 'failed')
        if boundary == 'revocation':
            assert 'scope_stale' in value['failure']['code']
    finally:
        runtime.close()


@pytest.mark.parametrize('source_kind', ['workspace', 'material'])
@pytest.mark.parametrize('outcome', ['accepted', 'failed', 'exhausted', 'queued'])
def test_lost_intake_ack_reconciles_exact_operation_while_suspended_without_original(tmp_path, monkeypatch, source_kind, outcome):
    from dataclasses import replace

    class LostAck(BaseException):
        pass

    runtime = _make(tmp_path / 'runtime')
    try:
        confirmed = _confirm_direct_quest(runtime)
        admitted = runtime.idea_stage.start('intake-lost-ack')
        run = runtime.owners.agent_runtime.query_idea_stage_run(admitted['stage_run_request']['request_ref'])
        assert run is not None
        context = SemanticCallContext(run.run_ref, run.attempt_ref, run.root_session_ref,
            run.fence_ref, run.runtime_binding_hash, 'idea', 'primary', 'research_memory.assets.intake')
        resident = _channel(runtime, context)
        call = context_channel(runtime, context)
        location = runtime.root_workspaces.bind_runtime(context).location
        original = location.directory / 'original.bin'
        if outcome == 'failed':
            original.mkdir()
            outside = location.directory / 'outside.bin'
            outside.write_bytes(b'original identity')
            (original / 'unsupported-link').symlink_to(outside)
        else:
            original.write_bytes(b'\xfforiginal identity')
        if outcome == 'exhausted':
            monkeypatch.setattr('meta_research.owners.research_memory.ASSET_INTAKE_MAX_ATTEMPTS', 1)
        source = {'kind':'workspace', 'workspace_ref':location.workspace_ref, 'path':'original.bin'}
        if source_kind == 'material':
            registered = _seed_material(runtime, confirmed['quest_ref'], original, 'Material used for exact reconciliation.')
            source = {'kind':'material', 'reference_ref':registered['references'][0]['reference_ref'], 'path':''}
        args = {'effect_id':'lost-ack', 'intake': {'source_kind':'directory' if outcome in {'exhausted', 'queued'} else 'local_path', 'custody_mode':'linked_local',
            'display_name':'original.bin', 'source':source}}
        memory = runtime.owners.research_memory
        submit = memory.submit_asset_intake
        committed = []
        def lose_ack(*a, **kw):
            result = submit(*a, **kw)
            committed.append(result.as_public_dict())
            raise LostAck()
        with monkeypatch.context() as fault:
            fault.setattr(memory, 'submit_asset_intake', lose_ack)
            with pytest.raises(LostAck):
                call('research_memory.assets.intake', **args)
        expected_status = outcome if outcome in {'accepted', 'queued'} else 'failed'
        assert committed[0]['status'] == expected_status
        if outcome in {'failed', 'exhausted'}:
            assert committed[0]['failure']['code'] == ('asset_intake_retry_exhausted' if outcome == 'exhausted' else 'asset_source_symlink_unsupported')
        _accepted(_call(runtime, resident, 'human_request.open',
            **_open_arguments('wait-after-lost-ack', 'offline_action')))
        assert runtime.owners.agent_runtime.query_managed_run(context.run_ref)['status'] == 'suspended'
        if original.is_dir():
            (original / 'unsupported-link').unlink()
            original.rmdir()
        else:
            original.unlink()
        reconciled = _call(runtime, resident, 'effects.reconcile', operation_id='research_memory.assets.intake', effect_id='lost-ack')
        assert not reconciled['isError'], reconciled
        from meta_research.asset_lifecycle_operations import _public_intake_result
        expected_reconcile_status = 'waiting' if expected_status == 'queued' else expected_status
        assert reconciled['structuredContent'] == {'status':expected_reconcile_status, 'result':_public_intake_result(committed[0])}
        new_work = _call(runtime, resident, 'research_memory.assets.intake', **{**args, 'effect_id':'new-work'})
        assert new_work['isError']
        assert new_work['structuredContent']['code'] == 'runtime_run_suspended'
        assert _call(runtime, resident, 'effects.reconcile', operation_id='research_memory.assets.intake', effect_id='unknown')['structuredContent'] == {
            'status':'not_applied', 'result':None}
        stale = context_channel(runtime, replace(context, fence_ref='old-fence'))
        denied = stale('effects.reconcile', operation_id='research_memory.assets.intake', effect_id='lost-ack')
        assert denied['isError'] and 'scope_stale' in denied['structuredContent']['code']
    finally:
        runtime.close()
