"""Real result.json -> system finalizer -> RM -> RG execution bindings."""
from dataclasses import replace
import hashlib
import json
import subprocess
import sys

import pytest
from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.target_run_finalizer import TargetRunFinalizer
from test_research_notes_and_call_observations import _SystemEvidenceReader
from test_target_root_finalizer import _root_finalizer_fixture


def _scenario(tmp_path, mutate=lambda doc: None, *, runtime=None, ready=None):
    runtime, lifecycle, memory, authority, handle, workspace, old = _root_finalizer_fixture(tmp_path, runtime=runtime, ready=ready)
    for index, number in enumerate((6, 13)):
        impl = workspace / f'implementation/v{index+1}'
        impl.mkdir()
        script = impl / 'calculate.py'
        script.write_text(f'print({number} * {number})\n' if index == 0 else
            'from pathlib import Path\nprint(int(Path("outputs/data/run1.txt").read_text()) + 133)\n')
        output = subprocess.check_output([sys.executable, str(script)], cwd=workspace)
        artifact = workspace / f'outputs/data/run{index+1}.txt'
        artifact.parent.mkdir(exist_ok=True)
        artifact.write_bytes(output)
    base_doc = json.loads((workspace / 'outputs/result.json').read_text())
    evaluator=workspace/'implementation/v2/evaluate.py'
    evaluator.write_text('from pathlib import Path\nimport json\na=int(Path("outputs/data/run1.txt").read_text())\nb=int(Path("outputs/data/run2.txt").read_text())\nprint(json.dumps({"metric:effect":b-a}))\n')
    eval_metrics=json.loads(subprocess.check_output([sys.executable,str(evaluator)],cwd=workspace))
    doc = {
        'baseline': base_doc['baseline'],
        'runs': [
            {'run_key': 'first', 'status': 'executed', 'summary': 'Squared 6',
             'implementation_paths': ['implementation/v1'],
             'checkpoint_paths': [], 'artifact_paths': ['outputs/data/run1.txt'], 'evaluations': []},
            {'run_key': 'second', 'status': 'executed', 'summary': 'Squared 13',
             'implementation_paths': ['implementation/v2'],
             'local_inputs': [{'producer_run_key': 'first', 'artifact_path': 'outputs/data/run1.txt'}],
             'checkpoint_paths': [], 'artifact_paths': ['outputs/data/run2.txt'],
             'evaluations': [{'status': 'executed', 'metrics': eval_metrics}]},
        ],
        'retained_artifacts': base_doc.get('retained_artifacts', []),
        'notes': base_doc.get('notes', 'Squared 6 and 13.'),
    }
    mutate(doc)
    (workspace / 'outputs/result.json').write_text(canonical_json(doc))
    workspace_ref, _ = runtime.target_run_authorities.agent_runtime.resolve_target_workspace(
        target_ref=handle.target_ref, target_run_ref=handle.target_run_ref,
        root_session_ref=handle.root_session_ref, attempt_ref=handle.execution_attempt_ref,
        fence_ref=handle.execution_fence_ref)
    final_text = 'Squared 6 and 13 with two retained method snapshots.'
    evidence = replace(old, workspace_ref=workspace_ref, final_text=final_text,
        final_text_sha256=hashlib.sha256(final_text.encode()).hexdigest())
    finalizer = TargetRunFinalizer(lifecycle=lifecycle, memory=memory,
        workspace_resolver=runtime.target_run_authorities.agent_runtime,
        evidence_reader=_SystemEvidenceReader(), measurement_authority=runtime.owners.research_graph)
    return runtime, lifecycle, memory, handle, evidence, finalizer


def test_two_real_snapshots_and_local_input_are_frozen_and_readable(tmp_path):
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path)
    try:
        frozen = finalizer.finalize(handle=handle, evidence=evidence)
        manifest = memory.query(frozen.manifest_ref)
        graph = runtime.owners.research_graph
        accepted = graph.accept_target_commit_from_root_completion(
            completion=lifecycle.query_completion(handle.target_ref), manifest=manifest,
            result_document=manifest.result_document, idempotency_key='two-real-runs')
        assert getattr(accepted, 'issuer', None) != 'research_graph', getattr(accepted, 'feedback', '')
        rows = {row['run_key']: row for row in graph.query_target_formal_results(handle.target_ref)}
        entries = {entry.declared_relative_path: entry for entry in manifest.entries}
        first, second = [rows[key]['variant_run']['inputs'] for key in ('first','second')]
        from meta_research.formal_run_bindings import implementation_binding, manifest_selection_entries
        logical = manifest_selection_entries(manifest)
        assert first['implementation_revision_ref'] == implementation_binding(logical, ['implementation/v1'])[0]
        assert second['implementation_revision_ref'] == implementation_binding(logical, ['implementation/v2'])[0]
        assert first['implementation_revision_ref'] != second['implementation_revision_ref']
        assert entries['outputs/data/run1.txt'].binding.version_ref in second['input_refs']
        for path, expected in [('outputs/data/run1.txt', b'36\n'), ('outputs/data/run2.txt', b'169\n')]:
            assert runtime.owners.research_memory.materialize_asset(entries[path].binding.version_ref).content == expected
        assert graph.query_target_root_commit_transition(handle.target_ref).target_commit_ref == accepted.target_commit_ref
        assert finalizer.finalize(handle=handle, evidence=evidence) == frozen
    finally:
        runtime.close()


@pytest.mark.parametrize('case, expected_code, expected_path', [
    ('revision', 'input.invalid', 'runs[0].implementation_revision_ref'),
    ('second_revision', 'input.invalid', 'runs[1].implementation_revision_ref'),
    ('cycle', 'reference.invalid', 'runs[0].local_inputs[0]'),
    ('unowned', 'reference.invalid', 'runs[1].local_inputs[0]'),
])
def test_false_run_bindings_are_rejected_before_freezing(tmp_path, case, expected_code, expected_path):
    def mutate(doc):
        if case == 'revision': doc['runs'][0]['implementation_revision_ref'] = 'invented'
        elif case == 'second_revision': doc['runs'][1]['implementation_revision_ref'] = '\x01' * 1024
        elif case == 'cycle': doc['runs'][0]['local_inputs'] = [
            {'producer_run_key': 'second', 'artifact_path': 'outputs/data/run2.txt'}]
        else: doc['runs'][1]['local_inputs'][0]['artifact_path'] = 'outputs/data/run2.txt'
    runtime, lifecycle, memory, handle, evidence, finalizer = _scenario(tmp_path, mutate)
    try:
        rejected = finalizer.finalize(handle=handle, evidence=evidence)
        assert rejected.status == 'revision_required'
        assert rejected.pending_code == expected_code
        assert rejected.manifest_ref is None
        assert expected_path in (rejected.rejection_feedback or '')
        with runtime._database.read() as connection:
            assert connection.execute(text('SELECT COUNT(*) FROM rg_variant_runs')).scalar_one() == 0
    finally:
        runtime.close()
