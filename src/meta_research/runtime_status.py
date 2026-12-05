"""Bounded observational reads for the home page, never execution authority."""
from datetime import datetime, timezone
from sqlalchemy import text

from meta_research.database import Database
from meta_research.query_timing import measure_query, query_section, record_attempt

STAGES = {'idea': '研究思路', 'plan': '验证计划', 'bundle': '实验与证据', 'reasoning': '研究判断'}


def timestamp(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return str(value)


class RuntimeStatusReader:
    def __init__(self, database: Database):
        self.database = database

    def query(self):
        with measure_query('runtime_status') as timing, self.database.read_snapshot() as c:
            record_attempt()
            with query_section('position'):
                event = c.execute(text('SELECT revision, recorded_at FROM durable_feed ORDER BY revision DESC LIMIT 1')).mappings().first()
                foreground = c.execute(text('''
                    SELECT quest_ref, cycle_ref, question_ref, stage, epoch, status,
                           pending_operation_ref, updated_at
                    FROM ae_foreground_heads ORDER BY updated_at DESC, quest_ref DESC LIMIT 1
                ''')).mappings().first()
                run = None
                root = None
                waiting = None
                pending_requests = 0
                dispatch_wait = None
                if foreground is not None:
                    scope = dict(foreground)
                    run = c.execute(text('''
                        SELECT r.run_ref, r.request_ref, r.status, r.updated_at,
                               r.current_attempt_ref, r.current_fence_ref, r.root_session_ref
                        FROM ar_stage_runs r JOIN ae_stage_run_requests q ON q.request_ref=r.request_ref
                        WHERE q.quest_ref=:quest_ref AND q.cycle_ref=:cycle_ref
                          AND q.question_ref=:question_ref AND q.stage=:stage AND q.epoch=:epoch
                          AND r.cycle_ref=q.cycle_ref AND r.stage=q.stage AND r.epoch=q.epoch
                        ORDER BY r.created_at DESC, r.run_ref DESC LIMIT 1
                    '''), scope).mappings().first()
                    if run is not None:
                        if foreground['stage'] == 'bundle':
                            dispatch_wait = c.execute(text('''
                                SELECT action, rationale FROM ar_bundle_dispatch_decisions
                                WHERE run_ref=:run_ref AND attempt_ref=:current_attempt_ref
                                  AND fence_ref=:current_fence_ref
                                ORDER BY generation DESC LIMIT 1
                            '''), dict(run)).mappings().first()
                        with query_section('current_target'):
                            root = c.execute(text('''
                                SELECT r.target_ref, r.target_run_ref AS run_ref, r.status,
                                       r.updated_at, r.cancel_reason, t.target_key AS title,
                                       h.status AS execution_status, h.failure_code
                                FROM ar_target_root_lifecycles r
                                JOIN ar_target_launches l ON l.launch_ref=r.launch_ref
                                  AND l.target_ref=r.target_ref AND l.target_run_ref=r.target_run_ref
                                JOIN rg_targets t ON t.target_ref=r.target_ref AND t.graph_ref=l.graph_ref
                                LEFT JOIN ar_harness_runs h ON h.run_ref=r.target_run_ref
                                  AND h.root_session_ref=r.root_session_ref
                                  AND h.attempt_ref=r.target_attempt_ref AND h.fence_ref=r.target_fence_ref
                                WHERE l.stage_request_ref=:request_ref AND l.quest_ref=:quest_ref
                                  AND r.status NOT IN ('completed','cancelled','failed','interrupted')
                                ORDER BY r.created_at DESC, r.lifecycle_ref DESC LIMIT 1
                            '''), {**scope, **dict(run)}).mappings().first()
                            waiting = c.execute(text('''
                                SELECT h.request_ref, h.obligation, h.kind
                                FROM owner_human_requests h JOIN owner_human_request_waiters w
                                  ON w.request_ref=h.request_ref
                                WHERE h.quest_ref=:quest_ref AND h.is_current=1 AND h.status='open'
                                  AND w.status NOT IN ('consumed','released','cancelled','superseded')
                                  AND (
                                    json_extract(w.target_assertion_json,'$.run_ref')=:run_ref
                                    OR (
                                      json_extract(w.target_assertion_json,'$.root.run_ref')=:run_ref
                                      AND json_extract(w.target_assertion_json,'$.root.attempt_ref')=:current_attempt_ref
                                      AND json_extract(w.target_assertion_json,'$.root.fence_ref')=:current_fence_ref
                                      AND json_extract(w.target_assertion_json,'$.root.root_session_ref')=:root_session_ref
                                    )
                                  )
                                ORDER BY h.updated_at DESC LIMIT 1
                            '''), {**scope, **dict(run)}).mappings().first()
                    pending_requests = c.execute(text('''
                        SELECT COUNT(*) FROM owner_human_requests
                        WHERE quest_ref=:quest_ref AND is_current=1 AND status='open'
                    '''), scope).scalar_one()
            autonomous_deepfetch = None
            with query_section('autonomous_deepfetch'):
                has_autonomous_table = (
                    c.execute(
                        text(
                            "SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='ae_autonomous_deepfetch_requests'"
                        )
                    ).first()
                    is not None
                )
                auto_row = (
                    None
                    if not has_autonomous_table
                    else c.execute(text('''
                    SELECT q.request_ref, q.context_ref, q.quest_ref, q.status AS request_status,
                           q.run_ref, q.created_at, q.updated_at,
                           r.status AS run_status, r.updated_at AS run_updated_at,
                           a.started_at AS attempt_started_at,
                           (SELECT s.status FROM ar_acquisition_sessions s
                            WHERE s.quest_ref = q.quest_ref
                            ORDER BY s.updated_at DESC, s.session_ref DESC LIMIT 1) AS acquisition_status
                    FROM ae_autonomous_deepfetch_requests q
                    LEFT JOIN ar_deepfetch_runs r ON r.request_ref = q.request_ref
                    LEFT JOIN ar_deepfetch_attempts a ON a.attempt_ref = r.current_attempt_ref
                    WHERE q.status IN ('queued', 'running')
                      AND (:quest_ref IS NULL OR q.quest_ref = :quest_ref)
                    ORDER BY q.created_at DESC, q.request_ref DESC LIMIT 1
                '''), {'quest_ref': None if foreground is None else foreground['quest_ref']}).mappings().first()
                )
                if auto_row is not None:
                    started_at = auto_row['attempt_started_at'] or auto_row['created_at']
                    run_status = auto_row['run_status'] or auto_row['request_status']
                    autonomous_deepfetch = {
                        'request_ref': auto_row['request_ref'],
                        'context_ref': auto_row['context_ref'],
                        'quest_ref': auto_row['quest_ref'],
                        'status': ('running' if run_status in ('admitted', 'running')
                                   else 'accepting' if run_status == 'executed'
                                   else auto_row['request_status']),
                        'run_ref': auto_row['run_ref'],
                        'acquisition_status': auto_row['acquisition_status'],
                        'started_at': timestamp(started_at),
                        'updated_at': timestamp(auto_row['run_updated_at'] or auto_row['updated_at']),
                    }
            task = None
            state = 'idle' if foreground is None else 'pending'
            reason = None
            if foreground is not None:
                task = {'kind': 'stage', 'title': STAGES.get(foreground['stage'], foreground['stage']),
                        'run_ref': None if run is None else run['run_ref'], 'target_ref': None,
                        'status': 'pending' if run is None else run['status']}
                if root is not None:
                    task = {'kind': 'target', 'title': root['title'], 'run_ref': root['run_ref'],
                            'target_ref': root['target_ref'], 'status': root['status']}
                    # The lifecycle stays open while its exact current execution
                    # is suspended for a HumanRequest; that is not model activity.
                    if root['execution_status'] == 'suspended' and root['failure_code'] == 'human_request_wait':
                        task['status'] = 'waiting_for_human'
                raw = task['status']
                state = ('running' if raw in ('running','starting') else 'advancing' if raw == 'active'
                         else 'completed' if raw in ('completed','succeeded') else 'failed' if raw in ('failed','interrupted')
                         else 'paused' if raw in ('paused','suspended') else 'waiting' if 'wait' in raw or raw == 'blocked'
                         else 'pending')
                if foreground['status'] in ('paused','suspended'):
                    state, reason = 'paused', '当前研究已暂停'
                elif foreground['status'] in ('completed','closed'):
                    state = 'completed'
                elif waiting is not None and root is None:
                    state, reason = 'waiting', waiting['obligation']
                elif foreground['pending_operation_ref']:
                    reason = '等待当前研究控制操作完成'
                elif state == 'pending':
                    reason = '等待工作器接续当前阶段'
                elif dispatch_wait is not None and dispatch_wait['action'] == 'wait' and root is None:
                    state, reason = 'waiting', dispatch_wait['rationale']
                elif raw == 'awaiting_acceptance':
                    reason = '当前阶段输出已生成，等待系统接纳'
                elif raw == 'waiting_for_human':
                    reason = '当前实验任务等待人机协作条件，可在「需要你」中查看并回应'
                elif state == 'waiting':
                    reason = '等待当前任务的继续条件；详情中可查看具体原因'
            pending_quest_completion = None
            if foreground is not None and foreground['stage'] == 'reasoning':
                with query_section('pending_quest_completion'):
                    existing_tables = {
                        row[0]
                        for row in c.execute(
                            text(
                                "SELECT name FROM sqlite_master WHERE type='table' "
                                "AND name IN ('rg_quest_goal_heads','rg_reasoning_outcome_decisions','hc_quest_completion_contexts')"
                            )
                        ).all()
                    }
                    if {
                        'rg_quest_goal_heads',
                        'rg_reasoning_outcome_decisions',
                        'hc_quest_completion_contexts',
                    } <= existing_tables:
                        head_status = c.execute(
                            text("SELECT status FROM rg_quest_goal_heads WHERE quest_ref=:q"),
                            {'q': foreground['quest_ref']},
                        ).scalar_one_or_none()
                        if head_status == 'open':
                            cand = c.execute(
                                text('''
                                    SELECT d.outcome_ref, d.transition_ref, d.request_ref
                                    FROM rg_reasoning_outcome_decisions d
                                    JOIN ae_stage_run_requests q ON q.request_ref = d.request_ref
                                    WHERE q.quest_ref = :quest_ref AND q.cycle_ref = :cycle_ref
                                      AND q.epoch = :epoch AND q.stage = 'reasoning'
                                      AND d.transition_kind = 'candidate_completion'
                                      AND d.decision = 'accepted'
                                    ORDER BY d.decided_at DESC, d.decision_ref DESC LIMIT 1
                                '''),
                                scope,
                            ).mappings().first()
                            if cand is not None:
                                ctx = c.execute(
                                    text('''
                                        SELECT context_ref, decision
                                        FROM hc_quest_completion_contexts
                                        WHERE candidate_completion_ref=:cand_ref
                                        ORDER BY created_at DESC LIMIT 1
                                    '''),
                                    {'cand_ref': cand['transition_ref']},
                                ).mappings().first()
                                if ctx is None or ctx['decision'] != 'rejected':
                                    pending_quest_completion = {
                                        'quest_ref': foreground['quest_ref'],
                                        'source_outcome_ref': cand['outcome_ref'],
                                        'candidate_completion_ref': cand['transition_ref'],
                                        'context_ref': None if ctx is None else ctx['context_ref'],
                                        'decision': None if ctx is None else ctx['decision'],
                                    }
            observed_at = datetime.now(timezone.utc).isoformat()
            result = {
                'schema_ref': 'meta-research/runtime-status/v1',
                'revision': 0 if event is None else event['revision'],
                'revision_domain': self.database.revision_domain(),
                'observed_at': observed_at,
                'updated_at': observed_at if event is None else timestamp(event['recorded_at']),
                'state': state, 'current_task': task, 'waiting_reason': reason,
                'pending_requests': pending_requests,
                'foreground': None if foreground is None else dict(foreground),
                'autonomous_deepfetch': autonomous_deepfetch,
                'pending_quest_completion': pending_quest_completion,
            }
            result['query_diagnostics'] = timing.public()
            return result


def project_worker_health(status: dict, health: dict) -> None:
    """Make the current worker's failure visible without altering research state."""
    status['health'] = health
    foreground = status.get('foreground')
    task = status.get('current_task')
    if (not foreground or not task or status.get('state') in {'paused', 'idle'}
            or foreground.get('status') in {'completed', 'closed'}):
        return
    stage_worker = str(foreground.get('stage')) + '_stage_worker'
    current_workers = {stage_worker}
    if task.get('kind') == 'target':
        current_workers.update({'target_run_worker', 'target_root_lifecycle'})
    failure = next((check for check in health.get('checks', [])
                    if check.get('name') in current_workers and check.get('status') == 'unavailable'), None)
    if failure:
        code = (failure.get('reason') or {}).get('code', 'worker_unavailable')
        status['state'] = 'failed'
        status['waiting_reason'] = '研究推进暂时受阻：' + code
