"""The host supplies directories from Owner bindings, never a manifest of their contents."""
import json
from pathlib import Path
from types import SimpleNamespace

from meta_research.delivery_scope import (
    WORK_DIRECTORIES_UPDATE_PREFIX,
    build_delivered_scope_snapshot,
    render_continuation_scope_prompt,
)
from meta_research.root_workspace import RootWorkspaces, WorkspaceBinding, WorkspaceLocation


def test_native_paths_follow_the_foregrounds_three_cycle_window(tmp_path):
    def work(cycle, kind):
        directory = tmp_path / (cycle + kind)
        directory.mkdir()
        (directory / 'observation').write_text(cycle)
        return WorkspaceLocation('workspace:' + directory.name, kind, 'root:' + directory.name,
            'work:' + directory.name, directory, 'quest', cycle, 'request:' + directory.name)

    cycles = {cycle: [work(cycle, kind) for kind in ('idea', 'plan')]
              for cycle in ('old', 'previous2', 'previous1', 'now', 'foreign')}
    missing = cycles['previous2'][0]
    (missing.directory / 'observation').unlink()
    missing.directory.rmdir()
    current = cycles['now'][1]
    requests = {item.request_ref: SimpleNamespace(request_ref=item.request_ref, stage=item.root_kind)
                for values in cycles.values() for item in values}
    locations = {item.work_ref: item for values in cycles.values() for item in values}
    def run(request_ref):
        return SimpleNamespace(run_ref='work:' + request_ref.split(':', 1)[1])
    ae = SimpleNamespace(query_recent_workspace_cycles=lambda quest: ('now', 'previous1', 'previous2'),
        query_cycle_stage_requests=lambda cycle: [requests[item.request_ref] for item in cycles[cycle]])
    host = RootWorkspaces(advancement_engine=ae, agent_runtime=SimpleNamespace(
        query_idea_stage_run=run, query_plan_stage_run=run), human_collaboration=None,
        research_graph=None, target_run_agent=None, bases={})
    host._runtime_location = locations.__getitem__
    entries = host.native_directories(WorkspaceBinding(current, 'fence'))
    assert {item['work_ref'] for item in entries} == {item.work_ref for cycle in ('previous1','previous2','now')
                                                      for item in cycles[cycle] if item != missing}
    assert [item['work_ref'] for item in entries if item['access'] == 'read_write'] == [current.work_ref]
    assert all((Path(item['directory']) / 'observation').read_text() == item['cycle_ref'] for item in entries)
    assert not missing.directory.exists()

    baseline = build_delivered_scope_snapshot(host.current_delivery_scope(current))
    ae.query_recent_workspace_cycles = lambda quest: ('newer', 'now', 'previous1')
    current_scope = host.current_delivery_scope(current)
    update = render_continuation_scope_prompt(current_scope, baseline_scope=baseline, dirty=False)
    assert update.startswith(WORK_DIRECTORIES_UPDATE_PREFIX)
    changed = json.loads(update.split('=', 1)[1])
    assert changed['mode'] == 'delta'
    assert changed['removed'] == [cycles['previous2'][1].workspace_ref]
    assert changed['added'] == []
    assert {row['workspace_ref'] for row in current_scope['work_directories']} == {
        item.workspace_ref for cycle in ('now', 'previous1') for item in cycles[cycle]}
    assert all(set(row) == {'workspace_ref', 'root_kind', 'cycle_ref', 'directory', 'access'}
               for row in current_scope['work_directories'])
    next_baseline = build_delivered_scope_snapshot(current_scope)
    assert render_continuation_scope_prompt(current_scope, baseline_scope=next_baseline, dirty=False) == ''
