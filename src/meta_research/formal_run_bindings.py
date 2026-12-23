"""Resolve per-execution code and local inputs from the accepted completion.

The finalizer and both formal registration paths share the current selection
fingerprint protocol. A declared revision is only an assertion about frozen bytes.
"""
from __future__ import annotations

import json

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.target_content_issue import TargetContentIssue, target_content_issue

SELECTION_MANIFEST_SCHEMA = 'meta-research/target-root-completion-manifest/v2'


def _selection_entries(entries, selections, schema):
    if schema != SELECTION_MANIFEST_SCHEMA:
        raise OwnerConflict('target_root_manifest_protocol_unsupported')
    result = []
    for ordinal, item in enumerate(selections):
        original = next((entry for entry in entries if entry['declared_relative_path'] == item['declared_relative_path']), {})
        note = {'research_note': original['research_note']} if original.get('research_note') is not None else {}
        result.append({**item, **note, 'ordinal': ordinal, 'binding': item['asset_binding'],
                       'content_hash': item['asset_binding']['content_hash'],
                       'selection_protocol': SELECTION_MANIFEST_SCHEMA})
    return result


def manifest_selection_entries(manifest):
    return _selection_entries([entry.as_dict() for entry in manifest.entries],
        getattr(manifest, 'selections', ()), getattr(manifest, 'schema_ref', None))


def db_manifest_selection_entries(manifest):
    payload = json.loads(manifest['payload_json'])
    return _selection_entries(json.loads(manifest['entries_json']),
                              payload.get('selections', ()), payload.get('schema_ref'))



def implementation_binding(entries, paths=None, asserted_revision=None, *, declared_runs=(), run_key=None,
                           fallback_revision_ref=None, fallback_tree_hash=None, verify_only=False):
    available = [entry for entry in entries if entry['role'] == 'implementation']
    run_label = f' for Run {run_key!r}' if run_key else ''
    if paths == []:
        selected = []
    elif paths is None:
        available_whole = [entry for entry in available if entry.get('path') is None]
        if not available:
            selected = []
        elif len(available_whole) == 1:
            selected = available_whole
        else:
            raise target_content_issue(
                'target_formal_implementation_selection_required',
                f'implementation_paths must be supplied{run_label} when multiple implementation selections exist '
                'or no unique whole implementation directory is retained.',
                verify_only=verify_only,
            )
    else:
        if (not isinstance(paths, list)
                or any(not isinstance(path, str) for path in paths)
                or len(set(paths)) != len(paths)):
            raise target_content_issue(
                'target_formal_implementation_paths_invalid',
                f'implementation_paths{run_label} must be [] or a list of distinct relative path strings '
                'pointing to retained implementation assets.',
                verify_only=verify_only,
            )
        selected = [entry for entry in available if entry['declared_relative_path'] in paths]
        if len(selected) != len(paths):
            missing = [path for path in paths if path not in {entry['declared_relative_path'] for entry in available}]
            raise target_content_issue(
                'target_formal_implementation_path_not_bound',
                f'implementation_paths{run_label} references unbound implementation paths {missing!r}.',
                verify_only=verify_only,
            )
    from meta_research.owners.common import short_ref_from_hash
    if not selected:
        # Explicit paths == [] ALWAYS derives an independent no-implementation fingerprint
        # (never inherit another Run's manifest-level implementation_revision_ref).
        if paths != [] and fallback_revision_ref and fallback_tree_hash:
            return fallback_revision_ref, fallback_tree_hash
        tree_hash = canonical_hash({'schema_ref': 'meta-research/target-root-no-implementation/v1', 'run_key': run_key or 'primary'})
        revision = short_ref_from_hash('target_impl', tree_hash)
        return revision, tree_hash
    tree_hash = implementation_set_hash(selected)
    revision = short_ref_from_hash('target_impl', tree_hash)
    if asserted_revision is not None and asserted_revision != revision:
        if verify_only:
            raise OwnerConflict('target_formal_implementation_revision_mismatch')
        error = TargetContentIssue('target_formal_implementation_revision_mismatch')
        for index, run in enumerate(declared_runs or ()):
            if (isinstance(run, dict)
                    and run.get('status', 'executed') not in {'blocked', 'cancelled', 'not_executed'}
                    and run.get('run_key') == run_key):
                field = f'$.runs[{index}].implementation_revision_ref'
                supplied = json.dumps(asserted_revision, ensure_ascii=False)
                if len(supplied) > 256:
                    supplied = f'a value of {len(asserted_revision)} characters'
                error.feedback = (
                    f'{field} asserts {supplied}. '
                    f'The accepted implementation selection for this Run resolves to {revision}. '
                    'Check implementation_paths against the code actually used by this Run. '
                    'Do not supply implementation_revision_ref on a new Run (this revision assertion is optional: '
                    'omit it to let the Owner bind the frozen selection, or provide its verified revision). '
                    'Preserve the recorded work.')
                break
        if not getattr(error, 'feedback', None):
            error.feedback = (
                f'implementation_revision_ref asserts {asserted_revision!r}, but the accepted implementation '
                f'selection{run_label} resolves to {revision!r}. Omit implementation_revision_ref or update it.'
            )
        raise error
    return revision, tree_hash


def implementation_set_hash(entries):
    if not entries or any(entry.get('selection_protocol') != SELECTION_MANIFEST_SCHEMA for entry in entries):
        raise OwnerConflict('target_root_manifest_protocol_unsupported')
    return canonical_hash({'schema_ref': 'meta-research/target-root-implementation-set/v2',
        'artifacts': sorted([{'path': entry['declared_relative_path'],
            'kind': entry['artifact_kind'], 'tree_hash': entry['tree_hash']}
            for entry in entries], key=lambda value: value['path'])})


def _producer_reuses_evaluation_attempt(producer):
    evaluations = producer.get('evaluations') if isinstance(producer, dict) else None
    if not isinstance(evaluations, list):
        return False
    return any(
        isinstance(attempt, dict)
        and attempt.get('status', 'executed') not in {'blocked', 'cancelled', 'not_executed'}
        and bool(attempt.get('evaluation_attempt_ref'))
        for attempt in evaluations
    )


def resolve_local_inputs(document, entries, run, *, verify_only=False):
    """Resolve earlier producers once into input refs and signed selection scopes."""
    from meta_research.resource_selections import content_selection_ref

    selections = run.get('local_inputs', [])
    run_key = run.get('run_key')
    if not isinstance(selections, list) or len(selections) > 100:
        raise target_content_issue(
            'target_formal_local_input_invalid',
            f'local_inputs for Run {run_key!r} must be a list of at most 100 objects with '
            'producer_run_key and artifact_path. Correct local_inputs and finish another normal turn.',
            verify_only=verify_only,
        )
    raw_declared = document.get('runs')
    declared = raw_declared if isinstance(raw_declared, list) else []
    indexes = {item['run_key']: index for index, item in enumerate(declared)
               if isinstance(item, dict)
               and item.get('status', 'executed') not in {'blocked', 'cancelled', 'not_executed'}
               and isinstance(item.get('run_key'), str)}
    current = indexes.get(run_key)
    refs, scopes = [], []
    collected: list[TargetContentIssue] = []

    def report_issue(code: str, feedback: str) -> None:
        issue = target_content_issue(code, feedback, verify_only=verify_only)
        if verify_only:
            raise issue
        collected.append(issue)

    for choice in selections:
        if (not isinstance(choice, dict) or set(choice) != {'producer_run_key', 'artifact_path'}
                or not all(isinstance(value, str) and value for value in choice.values())):
            report_issue(
                'target_formal_local_input_invalid',
                f'Each local_inputs item in Run {run_key!r} must be an object with exact nonempty strings '
                'producer_run_key and artifact_path. Correct local_inputs and finish another normal turn.',
            )
            continue
        producer_index = indexes.get(choice['producer_run_key'])
        if current is None or producer_index is None or producer_index >= current:
            report_issue(
                'target_formal_local_input_order_invalid',
                f'Run {run_key!r} local_inputs references producer_run_key {choice["producer_run_key"]!r}, '
                'which must appear strictly earlier in runs. Reorder or fix local_inputs and finish another turn.',
            )
            continue
        producer = declared[producer_index]
        if (producer.get('variant_run_ref')
                or _producer_reuses_evaluation_attempt(producer)
                or producer.get('status', 'executed') not in {'executed', 'failed'}):
            report_issue(
                'target_formal_local_input_producer_invalid',
                f'Run {run_key!r} local_inputs references producer_run_key {choice["producer_run_key"]!r}, '
                'which must be a new executed/failed Run (not a reused variant_run_ref, single-key reused evaluation_attempt_ref, or unexecuted Run).',
            )
            continue
        owned = [*(producer.get('artifact_paths') or []), *(producer.get('checkpoint_paths') or [])]
        if choice['artifact_path'] not in owned:
            report_issue(
                'target_formal_local_input_ownership_invalid',
                f'Run {run_key!r} local_inputs path {choice["artifact_path"]!r} is not declared in '
                f'producer {choice["producer_run_key"]!r} artifact_paths or checkpoint_paths.',
            )
            continue
        matches = [entry for entry in entries if entry['declared_relative_path'] == choice['artifact_path']
                   and entry['role'] in {'checkpoint', 'analysis', 'data', 'environment', 'literature', 'log'}]
        if len(matches) != 1:
            report_issue(
                'target_formal_local_input_path_not_bound',
                f'Run {run_key!r} local_inputs path {choice["artifact_path"]!r} is not uniquely bound '
                'to a retained checkpoint, analysis, data, environment, literature, or log asset in this completion.',
            )
            continue
        match = matches[0]
        selection = {'asset_binding': match['binding'], 'path': match['path']}
        selection_ref = content_selection_ref(selection)
        refs.append(selection_ref if match['path'] is not None else match['binding']['version_ref'])
        scopes.append({**choice, **selection, 'selection_ref': selection_ref})
    if len(refs) != len(set(refs)):
        report_issue(
            'target_formal_local_input_invalid',
            f'Run {run_key!r} local_inputs contains duplicate local input selections resolving to the same asset. '
            'Remove duplicates and finish another normal turn.',
        )
    if collected:
        from meta_research.formal_entities import combine_target_content_issues
        raise combine_target_content_issues(collected)
    return refs, scopes
