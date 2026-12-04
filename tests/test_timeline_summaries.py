from copy import deepcopy
from pathlib import Path
import sqlite3

import pytest

from meta_research.owners.common import canonical_hash
from meta_research.quest_drafting import DraftingUnavailable
from meta_research.timeline_summaries import TimelineSummaryService, TimelineSummaryStore


def node(value='正在核验独立受试者数据。'):
    return {'node_key': 'stage:c1:plan', 'kind': 'stage', 'question_ref': 'q1',
            'cycle_ref': 'c1', 'stage': 'plan', 'target_ref': None,
            'content': {'finding': value}, 'source_hash': canonical_hash(value),
            'sources': [{'ref': 'accepted-plan-1', 'label': 'Plan'}]}


class Reader:
    def __init__(self):
        self.nodes = {'quest-1': [node()]}
        self.calls = 0
        self.broken = set()

    def quest_refs(self):
        return list(self.nodes)

    def read(self, quest_ref):
        self.calls += 1
        if quest_ref in self.broken:
            raise OSError('source unavailable')
        return deepcopy(self.nodes[quest_ref])


class Provider:
    def __init__(self):
        self.calls = []
        self.results = {}
        self.pending = False
        self.cancelled = []
        self.failure = None
        self.after_generate = lambda: None
        self.finished = []

    def reconcile_job(self, job_ref):
        return 'pending' if self.pending else 'terminal' if job_ref in self.results else 'absent'

    def cancel_job(self, job_ref):
        self.cancelled.append(job_ref)
        self.pending = False
        return True

    def summarize(self, **request):
        if request['job_ref'] in self.results:
            return self.results[request['job_ref']]
        self.calls.append(deepcopy(request))
        if self.failure:
            raise self.failure
        result = ([{'node_key': n['node_key'], 'source_hash': n['source_hash'],
                    'summary': n['content']['finding'], 'source_refs': [n['sources'][0]['ref']]}
                   for n in request['nodes']], request['native_session_ref'] or 'native-recorder-1')
        self.results[request['job_ref']] = result
        self.after_generate()
        return result

    def recover_summaries(self, job):
        return self.results[job['job_ref']]

    def request_stop(self):
        pass

    def finish_job(self, job_ref):
        self.finished.append(job_ref)


@pytest.fixture
def recorder(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'recorder' / 'summaries.sqlite3')
    reader, provider, now = Reader(), Provider(), [100.0]
    service = TimelineSummaryService(store, reader, lambda: provider, clock=lambda: now[0])
    return service, store, reader, provider, now


def test_queries_are_read_only_and_worker_backfills_without_any_page(recorder):
    service, store, reader, provider, _ = recorder
    assert service.query('quest-1')['nodes'] == []
    assert not store.path.exists()
    assert not provider.calls and reader.calls == 0
    assert service.process_once()
    result = service.query('quest-1')
    assert result['nodes'][0]['summary'] == node()['content']['finding']
    assert result['nodes'][0]['status'] == 'ready'
    revision = result['revision']
    for _ in range(5):
        assert service.query('quest-1')['revision'] == revision
        assert not service.process_once()
    assert len(provider.calls) == 1


def test_unchanged_inputs_do_not_regenerate_and_restart_reuses_native(recorder):
    service, store, reader, provider, now = recorder
    assert service.process_once()
    revision = service.query('quest-1')['revision']
    now[0] += 301
    assert not service.process_once()
    assert service.query('quest-1')['revision'] == revision
    reader.nodes['quest-1'] = [node('按被试独立划分完成验证，仍缺少外部队列复核。')]
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert not restarted.process_once()
    now[0] += 301
    assert restarted.process_once()
    assert provider.calls[-1]['native_session_ref'] == 'native-recorder-1'
    assert len(provider.calls) == 2
    assert restarted.query('quest-1')['nodes'][0]['summary'].startswith('按被试')


def test_changed_source_during_generation_preserves_provenance_then_updates(recorder):
    service, _, reader, provider, now = recorder
    def changed():
        now[0] += 301
        reader.nodes.update({'quest-1': [node('新增独立队列，正在复核。')]})
    provider.after_generate = changed
    assert service.process_once()
    result = service.query('quest-1')['nodes'][0]
    assert result['status'] == 'pending'
    assert result['source_hash'] != result['summarized_source_hash']
    assert result['summary'] == node()['content']['finding']
    assert service.process_once()
    result = service.query('quest-1')['nodes'][0]
    assert result['status'] == 'ready'
    assert result['source_hash'] == result['summarized_source_hash']
    assert result['summary'] == '新增独立队列，正在复核。'


def test_failure_keeps_previous_sentence_and_retries_with_recovered_session(recorder):
    service, _, reader, provider, now = recorder
    assert service.process_once()
    old = service.query('quest-1')['nodes'][0]['summary']
    now[0] += 301
    reader.nodes['quest-1'] = [node('两个外部队列可用。')]
    provider.failure = DraftingUnavailable('timeline_summary_output_invalid', native_session_ref='native-recovered')
    assert not service.process_once()
    assert service.query('quest-1')['nodes'][0]['status'] == 'failed'
    assert service.query('quest-1')['nodes'][0]['summary'] == old
    assert not service.process_once()
    assert len(provider.calls) == 2
    provider.failure = None
    now[0] += 301
    assert service.process_once()
    assert provider.calls[-1]['native_session_ref'] == 'native-recovered'
    assert service.query('quest-1')['nodes'][0]['summary'] == '两个外部队列可用。'


def test_partial_publication_persists_good_node_and_retries_only_rejected_node(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'partial.sqlite3')
    good = node('已核验的进展。')
    bad = {**node('待补读的进展。'), 'node_key': 'stage:c2:plan', 'cycle_ref': 'c2'}
    store.sync('quest-1', [good, bad], 100)
    job = store.claim(100, 'zh')
    accepted = {'node_key': good['node_key'], 'source_hash': good['source_hash'],
                'summary': '已核验的进展。', 'source_refs': ['accepted-plan-1']}
    feedback = {'code': 'unallowed_source_refs', 'source_refs': ['foreign-source'],
                'message': 'Choose a source allowed for this node before resubmitting.'}
    store.publish(job, [accepted], 'native-recorder', 101,
                  failures={bad['node_key']: feedback})
    rows = {n['node_key']: n for n in store.query('quest-1')['nodes']}
    assert rows[good['node_key']]['status'] == 'ready'
    assert rows[bad['node_key']]['status'] == 'failed'
    assert rows[bad['node_key']]['summary'] is None
    # Settlement is idempotent and the correction survives service restart.
    store.publish(job, [accepted], 'native-recorder', 102,
                  failures={bad['node_key']: feedback})
    restarted = TimelineSummaryStore(store.path)
    correction = restarted.claim(102, 'zh')
    assert correction['native_session_ref'] == 'native-recorder'
    assert len(correction['nodes']) == 1
    retry_node = correction['nodes'][0]
    assert retry_node['node_key'] == bad['node_key']
    assert retry_node['source_hash'] == bad['source_hash']
    assert retry_node['retry_feedback'] == feedback
    assert correction['observed_at'] == job['observed_at']
    with sqlite3.connect(store.path) as db:
        assert db.execute('SELECT count(*) FROM jobs').fetchone()[0] == 2


def test_changed_source_retires_only_its_correction_and_keeps_published_sibling(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'changed-partial.sqlite3')
    good = node()
    bad = {**node('旧资料。'), 'node_key': 'stage:c2:plan', 'cycle_ref': 'c2'}
    store.sync('quest-1', [good, bad], 100)
    job = store.claim(100, 'zh')
    accepted = {'node_key': good['node_key'], 'source_hash': good['source_hash'],
                'summary': '已完成核验。', 'source_refs': ['accepted-plan-1']}
    store.publish(job, [accepted], 'native-recorder', 101,
                  failures={bad['node_key']: {'code': 'unallowed_source_refs', 'source_refs': ['foreign-source'], 'message': 'Choose an allowed source.'}})
    changed = {**bad, 'source_hash': canonical_hash('new source')}
    store.sync('quest-1', [good, changed], 102)
    correction = store.claim(103, 'zh')
    assert [n['node_key'] for n in correction['nodes']] == [bad['node_key']]
    assert correction['nodes'][0]['source_hash'] == changed['source_hash']
    assert 'retry_feedback' not in correction['nodes'][0]
    assert store.query('quest-1')['nodes'][0]['status'] == 'ready'


def test_repeated_bad_correction_backs_off_without_starving_its_sibling(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'isolated-retries.sqlite3')
    first = node('第一项。')
    second = {**node('第二项。'), 'node_key': 'stage:c2:plan', 'cycle_ref': 'c2'}
    feedback = {'code': 'unallowed_source_refs', 'source_refs': ['foreign-source'], 'message': 'Choose an allowed source.'}
    store.sync('quest-1', [first, second], 100)
    job = store.claim(100, 'zh')
    store.publish(job, [], 'native-recorder', 101,
                  failures={n['node_key']: feedback for n in (first, second)})
    correction = store.claim(102, 'zh')
    assert [n['node_key'] for n in correction['nodes']] == [first['node_key'], second['node_key']]
    store.publish(
        correction,
        [{'node_key': second['node_key'], 'source_hash': second['source_hash'],
          'summary': '第二项已核验。', 'source_refs': ['accepted-plan-1']}],
        'native-recorder',
        103,
        failures={first['node_key']: feedback},
    )
    assert store.claim(402, 'zh') is None
    third = {**node('第三项新节点。'), 'node_key': 'stage:c3:plan', 'cycle_ref': 'c3'}
    store.sync('quest-1', [first, second, third], 104)
    sibling = store.claim(104, 'zh')
    assert [n['node_key'] for n in sibling['nodes']] == [third['node_key']]
    store.publish(sibling, [{'node_key': third['node_key'], 'source_hash': third['source_hash'],
                            'summary': '第三项已核验。', 'source_refs': ['accepted-plan-1']}], 'native-recorder', 105)
    assert store.claim(402, 'zh') is None
    retry = store.claim(403, 'zh')
    assert [n['node_key'] for n in retry['nodes']] == [first['node_key']]
    assert retry['nodes'][0]['retry_feedback'] == feedback


def test_partial_settlement_does_not_retry_replaced_observation(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'replaced-partial.sqlite3')
    before = node('旧资料。')
    store.sync('quest-1', [before], 100)
    job = store.claim(100, 'zh')
    after = node('新资料。')
    store.sync('quest-1', [after], 101)
    store.publish(job, [], 'native-recorder', 102, failures={before['node_key']: {
        'code': 'unallowed_source_refs', 'source_refs': ['foreign-source'], 'message': 'Choose an allowed source.'}})
    new_job = store.claim(103, 'zh')
    assert new_job['nodes'][0]['source_hash'] == after['source_hash']
    assert 'retry_feedback' not in new_job['nodes'][0]


def test_partial_settlement_requires_disjoint_complete_outcomes(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'invalid-partial.sqlite3')
    store.sync('quest-1', [node()], 100)
    job = store.claim(100, 'zh')
    with pytest.raises(ValueError, match='settlement_invalid'):
        store.publish(job, [], 'native-recorder', 101, failures={})
    assert store.claim(102, 'zh')['job_ref'] == job['job_ref']
    assert store.query('quest-1')['nodes'][0]['summary'] is None


def test_saved_tentative_finding_keeps_its_kind_and_sources_when_refresh_fails(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'summary-kinds.sqlite3')
    store.sync('quest-1', [node('初步发现改善，等待独立数据复核。')], 100)
    job = store.claim(100, 'zh')
    basis = job['nodes'][0]
    store.publish(job, [{'node_key': basis['node_key'], 'source_hash': basis['source_hash'],
        'summary': '初步发现改善，等待独立数据复核。', 'summary_kind': 'tentative_finding',
        'source_refs': ['accepted-plan-1']}], 'recorder-1', 101)
    store.sync('quest-1', [node('已增加新的数据，尚待分析。')], 500)
    refresh = store.claim(500, 'zh')
    store.fail(refresh, 'timeline_summary_output_invalid', 501)
    result = TimelineSummaryStore(store.path).query('quest-1')['nodes'][0]
    assert {key: result[key] for key in ('summary', 'summary_kind', 'status', 'sources')} == {
        'summary': '初步发现改善，等待独立数据复核。', 'summary_kind': 'tentative_finding',
        'status': 'failed', 'sources': [{'ref': 'accepted-plan-1', 'label': 'Plan'}],
    }
    assert result['source_hash'] != result['summarized_source_hash']


def test_pending_durable_job_after_restart_is_not_launched_twice(recorder):
    service, store, reader, provider, now = recorder
    service._observe('quest-1', now[0])
    job = store.claim(now[0], 'zh')
    provider.pending = True
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert not restarted.process_once()
    assert not provider.calls
    assert store.claim(now[0] + 31, 'zh')['job_ref'] == job['job_ref']
    provider.pending = False
    now[0] += 31
    assert restarted.process_once()
    assert provider.calls[0]['job_ref'] == job['job_ref']
    assert provider.calls[0]['nodes'] == job['nodes']


def test_finished_result_survives_publication_source_failure(recorder):
    service, store, reader, provider, now = recorder
    def unavailable():
        now[0] += 301
        reader.broken.add('quest-1')
    provider.after_generate = unavailable
    assert not service.process_once()
    active = store.claim(now[0] + 31, 'zh')
    assert active['job_ref'] == provider.calls[0]['job_ref']
    reader.broken.clear()
    now[0] += 31
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert restarted.process_once()
    assert len(provider.calls) == 1  # durable result replay, no new model call
    assert restarted.query('quest-1')['nodes'][0]['status'] == 'ready'


def test_source_failure_of_one_quest_does_not_block_another(recorder):
    service, _, reader, provider, _ = recorder
    reader.broken.add('quest-1')
    reader.nodes['quest-2'] = [node('第二个项目独立推进。')]
    assert service.process_once()
    assert provider.calls[0]['quest_ref'] == 'quest-2'
    assert service.query('quest-1')['nodes'] == []
    assert service.query('quest-2')['nodes'][0]['status'] == 'ready'


def test_source_and_prompt_versions_trigger_updates_but_queries_never_do(recorder):
    service, _, _, provider, now = recorder
    assert service.process_once()
    service._prompt_version = lambda: 'recorder-v2'
    for _ in range(3):
        service.query('quest-1')
    assert len(provider.calls) == 1
    now[0] += 301
    assert service.process_once()
    assert len(provider.calls) == 2
    assert provider.calls[0]['nodes'][0]['source_hash'] != provider.calls[1]['nodes'][0]['source_hash']


def test_timed_out_pending_job_must_confirm_cancellation_before_retry(recorder):
    service, store, _, provider, now = recorder
    service._observe('quest-1', now[0])
    job = store.claim(now[0], 'zh')
    provider.pending = True
    now[0] += 961
    assert not service.process_once()
    assert provider.cancelled == [job['job_ref']]
    assert not provider.calls
    now[0] += 301
    assert service.process_once()
    assert provider.calls[0]['job_ref'] == job['job_ref']
    assert provider.calls[0]['nodes'] == job['nodes']


def test_failed_read_retries_original_basis_when_missing_material_returns(recorder):
    service, store, reader, provider, now = recorder
    provider.failure = DraftingUnavailable('timeline_summary_source_unavailable')
    assert not service.process_once()
    original = provider.calls[0]
    now[0] += 301
    provider.failure = None
    assert service.process_once()
    retry = provider.calls[1]
    assert retry['job_ref'] == original['job_ref']
    assert retry['nodes'] == original['nodes']
    assert store.query('quest-1')['nodes'][0]['status'] == 'ready'


def test_superseded_failed_read_does_not_block_new_observation(recorder):
    service, store, reader, provider, now = recorder
    provider.failure = DraftingUnavailable('timeline_summary_source_unavailable')
    assert not service.process_once()
    original = provider.calls[0]
    reader.nodes['quest-1'] = [node('新的观察不能补成旧请求的依据。')]
    now[0] += 301
    provider.failure = None
    assert service.process_once()
    assert provider.calls[1]['job_ref'] != original['job_ref']
    assert provider.calls[1]['nodes'] != original['nodes']
    assert store.query('quest-1')['nodes'][0]['summary'] == '新的观察不能补成旧请求的依据。'


def test_milestone_survives_storage_and_failed_refresh(recorder):
    _, store, _, _, _ = recorder
    store.sync('quest-1', [node()], 100)
    job = store.claim(100, 'zh')
    store.publish(job, [{'node_key': job['nodes'][0]['node_key'],
        'source_hash': job['nodes'][0]['source_hash'], 'summary': '初步发现改善，仍需独立复核。',
        'summary_kind': 'tentative_finding', 'milestone': True,
        'source_refs': ['accepted-plan-1']}], 'native-recorder', 101)
    assert store.query('quest-1')['nodes'][0]['milestone'] is True


def test_failed_node_backoff_does_not_block_other_pending_nodes(recorder):
    _, store, _, _, _ = recorder
    store.sync('quest-1', [node()], 100)
    original = store.claim(100, 'zh')
    store.fail(original, 'timeline_summary_source_unavailable', 101)
    other = dict(node('另一节点已有完整材料。'), node_key='stage:c2:plan')
    store.sync('quest-1', [node(), other], 102)
    next_job = store.claim(102, 'zh')
    assert [n['node_key'] for n in next_job['nodes']] == ['stage:c2:plan']
    store.publish(next_job, [{'node_key': other['node_key'], 'source_hash': other['source_hash'],
        'summary': '另一节点已有完整材料。', 'source_refs': ['accepted-plan-1']}], 'native', 103)
    assert store.claim(401, 'zh')['job_ref'] == original['job_ref']


def test_active_old_job_failure_after_new_scan_cannot_block_current_basis(recorder):
    _, store, _, _, _ = recorder
    store.sync('quest-1', [node()], 100)
    original = store.claim(100, 'zh')
    store.sync('quest-1', [node('已观察到新的版本。')], 101)
    store.fail(original, 'timeline_summary_source_unavailable', 102)
    current = store.claim(103, 'zh')
    assert current['job_ref'] != original['job_ref']
    assert current['nodes'][0]['content']['finding'] == '已观察到新的版本。'


def test_late_duplicate_completion_cannot_replace_newer_summary(recorder):
    service, store, reader, provider, now = recorder
    assert service.process_once()
    old_request = provider.calls[0]
    now[0] += 301
    reader.nodes['quest-1'] = [node('已完成新的外部验证。')]
    assert service.process_once()
    store.publish(old_request, provider.results[old_request['job_ref']][0], 'old-native', now[0])
    store.fail(old_request, 'late_failure', now[0])
    result = service.query('quest-1')['nodes'][0]
    assert result['summary'] == '已完成新的外部验证。'
    assert result['status'] == 'ready'


def test_stop_leaves_durable_completion_for_next_startup(recorder):
    service, store, reader, provider, now = recorder
    provider.after_generate = service.request_stop
    assert not service.process_once()
    assert not service.process_once()
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert restarted.process_once()
    assert len(provider.calls) == 1
    assert restarted.query('quest-1')['nodes'][0]['status'] == 'ready'


def test_disappeared_nodes_are_hidden_and_stale_generation_cannot_restore_them(recorder):
    service, _, reader, provider, now = recorder
    def removed():
        now[0] += 301
        reader.nodes.update({'quest-1': []})
    provider.after_generate = removed
    assert service.process_once()
    assert service.query('quest-1')['nodes'] == []


def test_lost_provider_response_cannot_launch_a_second_job(recorder, monkeypatch):
    service, store, _, provider, now = recorder

    def response_lost(**request):
        provider.calls.append(request)
        provider.pending = True
        raise DraftingUnavailable('codex_job_outcome_unknown')

    monkeypatch.setattr(provider, 'summarize', response_lost)
    assert not service.process_once()
    job_ref = provider.calls[0]['job_ref']
    now[0] += 31
    assert not service.process_once()
    assert len(provider.calls) == 1
    assert store.claim(now[0] + 31, 'zh')['job_ref'] == job_ref
    assert service.query('quest-1')['nodes'][0]['status'] == 'updating'


def test_unpublishable_finished_job_does_not_starve_other_quests(recorder):
    service, _, reader, provider, now = recorder
    reader.nodes['quest-2'] = [node('另一个项目可正常生成。')]
    def unavailable():
        now[0] += 301
        reader.broken.add('quest-1')
    provider.after_generate = unavailable
    assert not service.process_once()
    assert service.process_once()
    assert service.query('quest-2')['nodes'][0]['status'] == 'ready'
    assert [call['quest_ref'] for call in provider.calls] == ['quest-1', 'quest-2']
    reader.broken.clear()
    now[0] += 31
    assert service.process_once()
    assert service.query('quest-1')['nodes'][0]['status'] == 'ready'
    assert len(provider.calls) == 2


def test_terminal_jobs_release_full_inputs_only_after_publication(recorder):
    service, store, reader, provider, now = recorder
    def unavailable():
        now[0] += 301
        reader.broken.add('quest-1')
    provider.after_generate = unavailable
    assert not service.process_once()
    assert provider.finished == []
    with sqlite3.connect(store.path) as db:
        assert 'finding' in db.execute('SELECT request_json FROM jobs').fetchone()[0]
    reader.broken.clear()
    now[0] += 31
    assert service.process_once()
    assert provider.finished == [provider.calls[0]['job_ref']]
    with sqlite3.connect(store.path) as db:
        assert db.execute('SELECT request_json FROM jobs').fetchone()[0] == '{}'
    assert service.query('quest-1')['nodes'][0]['sources']


def test_default_scan_waits_five_minutes_and_survives_restart(recorder):
    service, store, reader, provider, now = recorder
    assert service.process_once()
    assert reader.calls == 1
    first = store.query('quest-1')
    assert first['scan_interval_seconds'] == 300
    assert first['next_scan_at'] == 400
    reader.nodes['quest-1'] = [node('新结果等待到扫描时间读取。')]
    now[0] = 399
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert not restarted.process_once()
    assert reader.calls == 1 and len(provider.calls) == 1
    now[0] = 400
    assert restarted.process_once()
    assert reader.calls == 2 and len(provider.calls) == 2


def test_milestone_wakeup_shortens_scan_to_ten_seconds_and_survives_publish(recorder):
    service, store, reader, provider, now = recorder
    reader.active = {'quest-1': True}
    feed_events = [(1, set())]
    reader.is_quest_active = lambda q: reader.active.get(q, True)
    reader.milestone_quests_since = lambda rev: feed_events[-1]
    assert service.process_once()
    assert store.query('quest-1')['next_scan_at'] == 400
    assert service.notify_milestone('quest-1') == 110.0
    reader.nodes['quest-1'] = [node('Target 提交触发 10s 唤醒。')]
    now[0] = 109
    assert not service.process_once()
    now[0] = 110
    assert service.process_once()
    assert len(provider.calls) == 2

    reader.active['quest-1'] = False
    reader.nodes['quest-1'] = [node('已停机 Quest 在普通周期被跳过，直至里程碑唤醒。')]
    now[0] += 305
    assert not service.process_once()
    assert len(provider.calls) == 2
    reader.active['quest-1'] = True
    assert service.process_once()  # active scan runs now (415) and reserves next scan at 715
    assert len(provider.calls) == 3
    now[0] = 500
    reader.nodes['quest-1'] = [node('Milestone feed triggers 10s wakeup from idle deadline.')]
    feed_events.append((2, {'quest-1'}))
    assert not service.process_once()  # schedules 10s wake without immediate run before +10s
    assert store.query('quest-1')['next_scan_at'] == 510.0
    now[0] = 510
    assert service.process_once()
    assert len(provider.calls) == 4


def test_truly_empty_stage_is_settled_by_system_without_provider_call(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'empty-stage.sqlite3')
    empty_stage = {
        'node_key': 'stage:c1:plan',
        'kind': 'stage',
        'quest_ref': 'quest-1',
        'question_ref': 'q1',
        'cycle_ref': 'c1',
        'stage': 'plan',
        'source_hash': 'e' * 64,
        'sources': [
            {'ref': 'c1', 'label': 'cycle', 'binding': {'kind': 'cycle', 'version': 1}},
            {'ref': 'stage:c1:plan', 'label': '阶段运行状态', 'binding': {
                'kind': 'stage', 'stage': 'plan', 'artifacts': [], 'target_count': 0, 'current': None}},
        ],
    }
    reader = Reader()
    reader.nodes['quest-1'] = [empty_stage]
    provider = Provider()
    service = TimelineSummaryService(store, reader, lambda: provider, clock=lambda: 100.0)
    assert not service.process_once()
    assert provider.calls == []
    row = store.query('quest-1')['nodes'][0]
    assert row['status'] == 'ready'
    assert row['summary_kind'] == 'insufficient_evidence'
    assert row['summary'] == '暂时没有这个阶段的工作记录。'


def test_node_retries_stop_after_three_failures_and_corrections_merge_into_one_batch(tmp_path):
    store = TimelineSummaryStore(tmp_path / 'retry.sqlite3')
    n1 = node('节点1')
    n2 = {**node('节点2'), 'node_key': 'stage:c2:plan', 'cycle_ref': 'c2'}
    store.sync('quest-1', [n1, n2], 0)
    first = store.claim(0, 'zh')
    fb = {k: {'code': 'unallowed_source_refs', 'source_refs': ['bad'], 'message': 'fix'}
          for k in (n1['node_key'], n2['node_key'])}
    store.publish(first, [], 'native-1', 1, failures=fb)
    second = store.claim(2, 'zh')
    assert {n['node_key'] for n in second['nodes']} == {n1['node_key'], n2['node_key']}
    assert all(n.get('retry_feedback') for n in second['nodes'])
    store.publish(second, [], 'native-1', 3, failures=fb)
    third = store.claim(304, 'zh')
    assert {n['node_key'] for n in third['nodes']} == {n1['node_key'], n2['node_key']}
    store.publish(third, [], 'native-1', 305, failures=fb)
    assert store.claim(10000, 'zh') is None
    assert all(row['status'] == 'failed' for row in store.query('quest-1')['nodes'])


def test_source_read_failure_is_not_retried_before_five_minutes_even_after_restart(recorder):
    service, store, reader, provider, now = recorder
    reader.broken.add('quest-1')
    assert not service.process_once()
    now[0] = 399
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert not restarted.process_once()
    assert reader.calls == 1 and not provider.calls
    reader.broken.clear()
    now[0] = 400
    assert restarted.process_once()
    assert reader.calls == 2



def test_failed_publication_read_cannot_bypass_scan_cadence(recorder):
    service, _, reader, provider, now = recorder
    def source_down_after_long_generation():
        now[0] += 301
        reader.broken.add('quest-1')
    provider.after_generate = source_down_after_long_generation
    assert not service.process_once()
    assert reader.calls == 2
    now[0] += 31
    assert service.process_once()  # Replays the already completed original snapshot.
    assert reader.calls == 2 and len(provider.calls) == 1


def test_later_historical_batch_keeps_default_scan_cadence(recorder):
    service, store, reader, provider, now = recorder
    reader.nodes['quest-1'] = [dict(node(), node_key=f'stage:c{i}:plan') for i in range(21)]
    assert service.process_once()
    assert len(provider.calls[0]['nodes']) == 20
    deadline = store.query('quest-1')['next_scan_at']
    now[0] += 50
    restarted = TimelineSummaryService(TimelineSummaryStore(store.path), reader, lambda: provider, clock=lambda: now[0])
    assert restarted.process_once()
    result = store.query('quest-1')
    assert result['scan_interval_seconds'] == 300
    assert result['next_scan_at'] == deadline
    assert reader.calls == 1 and len(provider.calls) == 2


def test_terminal_provider_failure_rotates_without_reusing_uncleaned_spool(recorder, monkeypatch):
    service, store, reader, provider, now = recorder
    for i in range(2):
        reader.nodes['quest-1'] = [node(f'Completed summary {i}')]
        assert service.process_once()
        now[0] += 301
    reader.nodes['quest-1'] = [node('Third attempt fails after the model exits.')]
    original_reconcile = provider.reconcile_job
    original_summarize = provider.summarize
    failed = set()

    def failed_summarize(**request):
        provider.calls.append(deepcopy(request))
        failed.add(request['job_ref'])
        raise DraftingUnavailable('codex_cli_failed', native_session_ref=request['native_session_ref'])

    monkeypatch.setattr(provider, 'summarize', failed_summarize)
    monkeypatch.setattr(provider, 'reconcile_job', lambda ref: 'terminal' if ref in failed else original_reconcile(ref))
    monkeypatch.setattr(provider, 'finish_job', lambda ref: (_ for _ in ()).throw(OSError('cleanup unavailable')))
    assert not service.process_once()
    failed_request = provider.calls[-1]
    monkeypatch.setattr(provider, 'summarize', original_summarize)
    now[0] += 301
    assert service.process_once()
    assert provider.calls[-1]['job_ref'] != failed_request['job_ref']
    assert provider.calls[-1]['nodes'] == failed_request['nodes']
    assert provider.calls[-1]['native_session_ref'] is None


def test_pending_and_terminal_replay_do_not_consume_extra_session_calls(recorder, monkeypatch):
    service, store, reader, provider, now = recorder
    assert service.process_once()
    now[0] += 301
    reader.nodes['quest-1'] = [node('Second operation loses its response.')]
    original = provider.summarize

    def response_lost(**request):
        result = original(**request)
        provider.pending = True
        raise DraftingUnavailable('codex_job_outcome_unknown')

    monkeypatch.setattr(provider, 'summarize', response_lost)
    assert not service.process_once()
    pending_request = provider.calls[-1]
    for _ in range(3):
        now[0] += 31
        assert not service.process_once()
        assert store.claim(now[0] + 31, 'zh')['native_session_ref'] == pending_request['native_session_ref']
    provider.pending = False
    monkeypatch.setattr(provider, 'summarize', original)
    now[0] += 31
    assert service.process_once()
    assert len(provider.calls) == 2
    now[0] += 301
    reader.nodes['quest-1'] = [node('Third real operation stays in the current native root.')]
    assert service.process_once()
    assert provider.calls[-1]['native_session_ref'] == pending_request['native_session_ref']
    now[0] += 301
    reader.nodes['quest-1'] = [node('Fourth real operation uses a fresh native root.')]
    assert service.process_once()
    assert provider.calls[-1]['native_session_ref'] is None


def test_cancellation_without_terminal_receipt_keeps_active_session(recorder, monkeypatch):
    service, store, _, provider, now = recorder
    service._observe('quest-1', now[0])
    active = store.claim(now[0], 'zh')
    provider.pending = True
    monkeypatch.setattr(provider, 'cancel_job', lambda job_ref: True)
    now[0] += 961
    assert not service.process_once()
    recovered = store.claim(now[0] + 31, 'zh')
    assert recovered['job_ref'] == active['job_ref']
    assert recovered['native_session_ref'] == active['native_session_ref']
    assert recovered['status'] == 'active'
    assert not provider.calls
    assert not provider.finished
    assert service.query('quest-1')['nodes'][0]['status'] == 'updating'
