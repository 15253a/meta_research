"""Bounded observational reads for the home page, never execution authority."""
from datetime import datetime, timezone
import json
import re
import time
from sqlalchemy import text

from meta_research.database import Database
from meta_research.error_audit import ERROR_AUDIT_EVENT_TYPE
from meta_research.query_timing import measure_query, query_section, record_attempt
from meta_research.rejection_backoff import evaluate_rejection_backoff

TARGET_REJECTION_LIMIT_ACK_EVENT = "target_root_lifecycle.rejection_limit_acknowledged"
STAGE_REJECTION_LIMIT_ACK_EVENT = "agent_runtime.stage_rejection_limit_acknowledged"

STAGES = {'idea': '研究思路', 'plan': '验证计划', 'bundle': '实验与证据', 'reasoning': '研究判断'}

_CHECK_COMPONENT_LABELS: dict[str, str] = {
    'idea_stage': '研究思路调度器',
    'idea_stage_worker': '研究思路调度器',
    'plan_stage': '验证计划调度器',
    'plan_stage_worker': '验证计划调度器',
    'bundle_stage': '实验与证据调度器',
    'bundle_stage_worker': '实验与证据调度器',
    'reasoning_stage': '研究判断调度器',
    'reasoning_stage_worker': '研究判断调度器',
    'target_run_worker': '实验任务执行器',
    'target_runs': '实验任务执行器',
    'target_root_lifecycle': '实验产物结算器',
    'target_root': '实验产物结算器',
    'database': '本地事实数据库',
    'object_store': '产物对象存储',
    'owner_interfaces': '核心账本服务',
    'durable_feed': '事件日志流',
    'projection': '状态投影服务',
    'autonomous_creation_worker': '自动建题服务',
    'quest_completion_worker': '结题收口服务',
    'goal_work_reconciler': '目标变更协调器',
    'research_asset_intake_worker': '研究资料导入器',
    'research_asset_verification_worker': '研究资料核验器',
}

_HEALTH_REASON_MAP: dict[str, tuple[str, str]] = {
    'codex_usage_limit': (
        '模型调用额度已用尽，工作器已暂停推进',
        '额度恢复后可继续推进，当前会话与研究记录已完整保留',
    ),
    'codex_contract_failure_detail_code_invalid': (
        '阶段输出契约校验触发内部异常，工作器已暂停推进',
        '请检查当前阶段输出与调度日志，修复并重启工作器后继续',
    ),
    'target_root_artifact_storage_unavailable': (
        '实验产物入库存储暂不可用',
        '请检查磁盘空间与产物存储目录权限后重试',
    ),
    'provider_cutover_in_progress': (
        '模型服务正在切换中，请稍候片刻',
        '切换完成后会自动恢复推进',
    ),
    'provider_unavailable': (
        '模型服务暂不可达，无法继续推进当前阶段',
        '请检查模型接口连接、鉴权状态与网络代理配置',
    ),
    'gateway_unavailable': (
        '语义工具网关暂不可用',
        '请检查后台服务健康状态或重启守护进程',
    ),
    'worker_not_started': (
        '对应后台工作器尚未启动',
        '请检查守护进程启动状态并确认工作器已就绪',
    ),
    'worker_exited': (
        '对应后台工作器异常退出',
        '请查看后台错误日志并重启工作器恢复推进',
    ),
}

_REJECTION_CODE_LABELS: dict[str, str] = {
    'baseline_method_version_content_conflict': '方法合同字段与已登记基线不一致',
    'baseline_method_identity_required': '缺少基线方法身份必填字段',
    'target_root_artifact_symlink_forbidden': '产物目录包含符号链接，需改为实体文件',
    'target_root_commit_domain_invalid': '产物路径角色归属存在冲突',
    'target_formal_implementation_selection_required': '正式运行缺少实现代码路径声明',
    'target_formal_reused_evaluation_invalid': '复用的评测结果引用与账本记录不匹配',
    'target_formal_reused_run_invalid': '复用的方法运行引用无效',
    'plan_reuse_material_ref_invalid': '复用材料引用超出有效范围',
    'codex_bundle_target_batch_invalid': '实验派单输出未满足阶段格式要求',
    'formal_target_candidate_experiment_invalid': '派单目标引用了计划外的实验编号',
    'bundle_target_contract_invalid': '实验派单参数未满足契约要求',
    'bundle_result_contract_invalid': '实验汇总输出未满足契约要求',
    'reasoning_citation_invalid': '研究判断引用了无效或跨项目证据',
    'reasoning_insufficient_evidence_claim_forbidden': '证据不足时不应填写肯定性结论声明',
    'provider_result_correction': '阶段输出格式校验未通过，正在自动修正',
}

_CORE_HEALTH_CHECK_NAMES = frozenset({
    'database', 'object_store', 'owner_interfaces', 'durable_feed', 'projection',
    'idea_stage', 'idea_stage_worker',
    'plan_stage', 'plan_stage_worker',
    'bundle_stage', 'bundle_stage_worker',
    'reasoning_stage', 'reasoning_stage_worker',
    'target_run_worker', 'target_runs',
    'target_root_lifecycle', 'target_root',
})

_SHA64_RE = re.compile(r'\b[0-9a-fA-F]{32,64}\b')


def _normalize_stage(stage: object) -> str:
    return str(stage or '').strip().lower()


def matching_worker_check_names(stage: object, *, include_target: bool = False) -> set[str]:
    """Return both bare (`*_stage`) and worker (`*_stage_worker`) check names for a stage."""
    normalized = _normalize_stage(stage)
    names: set[str] = set()
    if normalized:
        names.add(f'{normalized}_stage')
        names.add(f'{normalized}_stage_worker')
    if include_target or normalized == 'bundle':
        names.update({'target_run_worker', 'target_runs', 'target_root_lifecycle', 'target_root'})
    return names


def describe_health_check_zh(check: dict) -> dict:
    """Produce a deterministic plain-Chinese alert object for any non-ready health check."""
    name = str(check.get('name') or 'worker')
    status_val = str(check.get('status') or 'unavailable')
    reason_obj = check.get('reason')
    code = str(reason_obj.get('code') or status_val) if isinstance(reason_obj, dict) else status_val
    component = _CHECK_COMPONENT_LABELS.get(name, f'后台组件（{name}）')
    parked = bool(check.get('parked'))
    warning = check.get('warning') if isinstance(check.get('warning'), str) and check['warning'].strip() else None
    if code in _HEALTH_REASON_MAP:
        reason_zh, action_zh = _HEALTH_REASON_MAP[code]
    elif parked:
        reason_zh = '工作器因连续异常已暂停自动重试'
        action_zh = '请核查失败原因并在修复后恢复推进'
    elif status_val == 'stale':
        reason_zh = '状态投影暂时落后于最新事件'
        action_zh = '系统会自动追赶同步，若长时间未恢复请刷新页面'
    else:
        reason_zh = f'{component}当前暂不可用，阶段推进受阻'
        action_zh = '可展开技术详情查看原因代码并检查后台服务状态'
    if warning and not _SHA64_RE.search(warning) and len(warning) <= 160 and any('\u4e00' <= ch <= '\u9fff' for ch in warning):
        reason_zh = warning
    return {
        'check_name': name,
        'component_label': component,
        'status': status_val,
        'reason_code': code,
        'reason_zh': reason_zh,
        'action_zh': action_zh,
        'parked': parked,
        'severity': 'hard_block' if status_val == 'unavailable' else 'warn',
    }


def summarize_health_alerts(
    checks: list[dict] | tuple[dict, ...] | None,
    *,
    foreground: dict | None = None,
    current_task: dict | None = None,
) -> tuple[list[dict], dict | None]:
    """Summarize all non-ready core/active health checks and return (alerts, primary_hard_block)."""
    raw_checks = [c for c in (checks or ()) if isinstance(c, dict)]
    stage = foreground.get('stage') if isinstance(foreground, dict) else None
    include_target = (
        isinstance(current_task, dict) and current_task.get('kind') == 'target'
    ) or _normalize_stage(stage) == 'bundle'
    active_names = matching_worker_check_names(stage, include_target=include_target)
    relevant_names = _CORE_HEALTH_CHECK_NAMES | active_names

    alerts: list[dict] = []
    seen_names: set[str] = set()
    for check in raw_checks:
        if check.get('status') == 'ready':
            continue
        name = str(check.get('name') or '')
        if name in seen_names:
            continue
        if name in relevant_names or check.get('parked'):
            seen_names.add(name)
            alerts.append(describe_health_check_zh(check))

    primary: dict | None = None
    for alert in alerts:
        if alert['check_name'] in active_names and alert['status'] == 'unavailable':
            primary = alert
            break
    if primary is None:
        for alert in alerts:
            if alert['check_name'] in {'database', 'object_store', 'owner_interfaces', 'durable_feed'} and alert['status'] == 'unavailable':
                primary = alert
                break
    return alerts, primary


def _sanitize_plain_detail(raw: object, *, max_chars: int = 140) -> str | None:
    if isinstance(raw, (list, tuple)):
        parts = [str(item).strip() for item in raw if isinstance(item, str) and item.strip()]
        text_val = '；'.join(parts)
    elif isinstance(raw, str):
        text_val = raw.strip()
    else:
        return None
    if not text_val:
        return None
    # Strip 32-64 hex SHA hashes so users see human-readable path/field diagnostics instead of hashes.
    cleaned = _SHA64_RE.sub('[校验值已省略]', text_val)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 1].rstrip() + '…'
    return cleaned or None


def describe_rejection_zh(
    code: str | None,
    detail_code: str | None = None,
    feedback: object = None,
) -> tuple[str, str | None]:
    """Return (plain_chinese_reason, optional_sanitized_detail) for a stage/target rejection."""
    primary_code = (detail_code or code or '').strip()
    fallback_code = (code or '').strip()
    reason_zh = (
        _REJECTION_CODE_LABELS.get(primary_code)
        or _REJECTION_CODE_LABELS.get(fallback_code)
        or '交卷内容未通过格式或事实校验，正在按反馈修正'
    )
    detail_zh = _sanitize_plain_detail(feedback)
    return reason_zh, detail_zh


def _existing_tables(connection, names: tuple[str, ...]) -> set[str]:
    placeholders = ','.join(f':t{i}' for i in range(len(names)))
    params = {f't{i}': name for i, name in enumerate(names)}
    rows = connection.execute(
        text(f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({placeholders})"),
        params,
    ).all()
    return {str(row[0]) for row in rows}


def query_active_rejection_summary(
    connection,
    *,
    foreground: dict | None,
    run: dict | None,
    root: dict | None,
) -> dict | None:
    """Query consecutive submission-revision count and latest plain-Chinese blocker for active Target or Stage."""
    if not isinstance(foreground, dict):
        return None
    if foreground.get('status') in {'completed', 'closed'}:
        return None

    tables = _existing_tables(
        connection,
        (
            'ar_target_root_completions',
            'ar_target_root_completion_rejections',
            'ar_stage_attempts',
            'ar_stage_completion_rejections',
            'ar_stage_attempt_replacements',
            'ar_safe_points',
            'rg_target_graph_rejections',
        ),
    )

    # 1. Active Target completion rejections (highest priority when a Target is currently running)
    if (
        isinstance(root, dict)
        and root.get('target_ref')
        and root.get('run_ref')
        and {'ar_target_root_completions', 'ar_target_root_completion_rejections'} <= tables
    ):
        target_ref = str(root['target_ref'])
        target_run_ref = str(root['run_ref'])
        ack_gen = 0
        ack_rev = 0
        ack_row = connection.execute(
            text(
                "SELECT revision, json_extract(payload_json, '$.acknowledged_up_to_generation') AS ack_gen "
                "FROM durable_feed WHERE event_type = :event_type "
                "AND json_extract(payload_json, '$.target_ref') = :target_ref "
                "AND json_extract(payload_json, '$.target_run_ref') = :target_run_ref "
                "ORDER BY revision DESC LIMIT 1"
            ),
            {
                'event_type': TARGET_REJECTION_LIMIT_ACK_EVENT,
                'target_ref': target_ref,
                'target_run_ref': target_run_ref,
            },
        ).first()
        if ack_row is not None:
            try:
                ack_rev = int(ack_row.revision or 0)
            except (TypeError, ValueError):
                ack_rev = 0
            if ack_row.ack_gen is not None:
                try:
                    ack_gen = int(ack_row.ack_gen)
                except (TypeError, ValueError):
                    ack_gen = 0

        comp_rows = connection.execute(
            text(
                "SELECT c.generation, c.accepted_at, c.candidate_rejection_code, c.candidate_rejection_feedback, "
                "       r.code AS rej_code, r.feedback AS rej_feedback, r.rejected_at AS rej_at "
                "FROM ar_target_root_completions c "
                "LEFT JOIN ar_target_root_completion_rejections r ON r.completion_ref = c.completion_ref "
                "WHERE c.target_ref = :target_ref AND c.target_run_ref = :target_run_ref "
                "ORDER BY c.generation DESC"
            ),
            {'target_ref': target_ref, 'target_run_ref': target_run_ref},
        ).mappings().all()
        count = 0
        latest = None
        for row in comp_rows:
            gen = int(row['generation'])
            is_rejected = row['rej_code'] is not None or row['candidate_rejection_code'] is not None
            if not is_rejected or gen <= ack_gen:
                break
            count += 1
            if latest is None:
                latest = row
        if count > 0 and latest is not None:
            now = time.time()
            anchor_raw = latest['rej_at'] or latest['accepted_at']
            anchor_at = float(anchor_raw) if isinstance(anchor_raw, (int, float)) else now
            decision, next_retry_at = evaluate_rejection_backoff(
                consecutive_rejections=count,
                anchor_at=anchor_at,
                now=now,
            )
            limit_audited = connection.execute(
                text(
                    "SELECT 1 FROM durable_feed WHERE event_type = :event_type "
                    "AND revision > :ack_rev "
                    "AND json_extract(payload_json, '$.correlation_ref') = :corr "
                    "AND json_extract(payload_json, '$.legacy_code') = 'target_rejection_limit_reached' "
                    "LIMIT 1"
                ),
                {
                    'event_type': ERROR_AUDIT_EVENT_TYPE,
                    'ack_rev': ack_rev,
                    'corr': f"target_run:{target_ref}:{target_run_ref}",
                },
            ).first() is not None
            operator_required = decision == 'limit_reached' or limit_audited
            disposition = (
                'operator_required'
                if operator_required
                else ('backoff_pending' if decision == 'backoff_pending' else 'revising')
            )
            last_code = str(latest['rej_code'] or latest['candidate_rejection_code'] or 'target_completion_rejected')
            last_feedback = latest['rej_feedback'] or latest['candidate_rejection_feedback']
            reason_zh, detail_zh = describe_rejection_zh(last_code, None, last_feedback)
            return {
                'scope': 'target',
                'target_ref': target_ref,
                'run_ref': target_run_ref,
                'stage': _normalize_stage(foreground.get('stage')) or 'bundle',
                'title': str(root.get('title') or target_ref),
                'rejection_count': count,
                'warning_level': 'warn' if (operator_required or count >= 3) else 'info',
                'disposition': disposition,
                'operator_required': operator_required,
                'next_retry_at': timestamp(next_retry_at) if (disposition == 'backoff_pending' and next_retry_at is not None) else None,
                'last_code': last_code,
                'last_reason_zh': reason_zh,
                'last_detail_zh': detail_zh,
                'rejected_at': timestamp(latest['rej_at'] or latest['accepted_at']),
            }

    # 2. Active Stage rejections (reuses owner post-acknowledgement generation rules)
    if not isinstance(run, dict) or not run.get('run_ref'):
        return None
    if not (
        tables
        & {
            'ar_stage_attempts',
            'ar_stage_completion_rejections',
            'ar_stage_attempt_replacements',
            'rg_target_graph_rejections',
        }
    ):
        return None
    run_ref = str(run['run_ref'])
    request_ref = str(run.get('request_ref') or '')
    current_attempt_ref = str(run.get('current_attempt_ref') or '') or None
    stage_key = _normalize_stage(foreground.get('stage'))

    feed_cols = {
        str(row[1])
        for row in connection.execute(text("PRAGMA table_info(durable_feed)")).all()
    }
    has_full_feed = {'event_type', 'payload_json'} <= feed_cols

    ack_gen = 0
    ack_at = 0.0
    ack_rev = 0
    stage_ack_row = (
        connection.execute(
            text(
                "SELECT revision, "
                "       json_extract(payload_json, '$.acknowledged_up_to_generation') AS ack_gen, "
                "       json_extract(payload_json, '$.acknowledged_at') AS ack_at "
                "FROM durable_feed WHERE event_type = :event_type "
                "AND json_extract(payload_json, '$.run_ref') = :run_ref "
                "ORDER BY revision DESC LIMIT 1"
            ),
            {'event_type': STAGE_REJECTION_LIMIT_ACK_EVENT, 'run_ref': run_ref},
        ).first()
        if has_full_feed
        else None
    )
    if stage_ack_row is not None:
        try:
            ack_rev = int(stage_ack_row.revision or 0)
        except (TypeError, ValueError):
            ack_rev = 0
        if stage_ack_row.ack_gen is not None:
            try:
                ack_gen = int(stage_ack_row.ack_gen)
            except (TypeError, ValueError):
                ack_gen = 0
        if stage_ack_row.ack_at is not None:
            try:
                ack_at = float(stage_ack_row.ack_at)
            except (TypeError, ValueError):
                ack_at = 0.0

    consecutive = 0
    anchor_at: float | None = None
    attempt_gen_by_ref: dict[str, int] = {}
    if 'ar_stage_attempts' in tables:
        attempt_rows = connection.execute(
            text(
                "SELECT attempt_ref, generation, status, closed_at FROM ar_stage_attempts "
                "WHERE run_ref = :run_ref ORDER BY generation DESC"
            ),
            {'run_ref': run_ref},
        ).all()
        for row in attempt_rows:
            attempt_gen_by_ref[str(row.attempt_ref)] = int(row.generation)
        for row in attempt_rows:
            if (current_attempt_ref is not None and str(row.attempt_ref) == current_attempt_ref) or (
                row.status in {'running', 'active', 'pending'}
            ):
                continue
            if row.status != 'rejected' or int(row.generation) <= ack_gen:
                break
            consecutive += 1
            if anchor_at is None and row.closed_at is not None:
                anchor_at = float(row.closed_at)

    def _is_post_ack(attempt_ref: str | None, event_ts: float) -> bool:
        if ack_gen > 0 and attempt_ref and attempt_ref in attempt_gen_by_ref:
            return attempt_gen_by_ref[attempt_ref] > ack_gen
        if ack_at > 0.0 and event_ts > 0.0:
            return event_ts > ack_at
        if ack_gen > 0 and not attempt_gen_by_ref:
            return False
        return True

    latest_event: tuple[float, str, str | None, object] | None = None
    rejection_rows_count = 0

    if 'ar_stage_completion_rejections' in tables:
        sc_rows = connection.execute(
            text(
                "SELECT attempt_ref, reason_code, detail_code, feedback_json, rejected_at "
                "FROM ar_stage_completion_rejections WHERE run_ref = :run_ref "
                "ORDER BY rejected_at DESC, rejection_ref DESC"
            ),
            {'run_ref': run_ref},
        ).mappings().all()
        post_ack_sc = [
            row
            for row in sc_rows
            if _is_post_ack(
                str(row['attempt_ref']) if row['attempt_ref'] else None,
                float(row['rejected_at'] or 0.0),
            )
        ]
        rejection_rows_count = max(rejection_rows_count, len(post_ack_sc))
        if post_ack_sc:
            top = post_ack_sc[0]
            fb = None
            if top['feedback_json']:
                try:
                    fb = json.loads(str(top['feedback_json']))
                except (TypeError, ValueError):
                    fb = top['feedback_json']
            ts = float(top['rejected_at'] or 0.0)
            latest_event = (ts, str(top['reason_code'] or ''), top['detail_code'], fb)

    if {'ar_stage_attempt_replacements', 'ar_safe_points'} <= tables:
        rep_rows = connection.execute(
            text(
                "SELECT replacement_attempt_ref, retired_attempt_ref, created_at "
                "FROM ar_stage_attempt_replacements "
                "WHERE run_ref = :run_ref AND reason_code = 'provider_result_correction' "
                "ORDER BY created_at DESC, replacement_attempt_ref DESC"
            ),
            {'run_ref': run_ref},
        ).mappings().all()
        post_ack_reps = [
            row
            for row in rep_rows
            if _is_post_ack(
                str(row['retired_attempt_ref']) if row['retired_attempt_ref'] else None,
                float(row['created_at'] or 0.0),
            )
        ]
        rejection_rows_count = max(rejection_rows_count, len(post_ack_reps))
        if post_ack_reps:
            top = post_ack_reps[0]
            ts = float(top['created_at'] or 0.0)
            sp_rows = connection.execute(
                text(
                    "SELECT checkpoint_json FROM ar_safe_points "
                    "WHERE run_ref = :run_ref AND attempt_ref = :attempt_ref "
                    "ORDER BY created_at DESC, safe_point_ref DESC LIMIT 8"
                ),
                {'run_ref': run_ref, 'attempt_ref': str(top['retired_attempt_ref'])},
            ).mappings().all()
            cp: dict = {}
            for sp_row in sp_rows:
                raw_cp = sp_row['checkpoint_json']
                if not raw_cp:
                    continue
                try:
                    loaded = json.loads(str(raw_cp))
                except (TypeError, ValueError):
                    continue
                if isinstance(loaded, dict):
                    if not cp:
                        cp = loaded
                    if isinstance(loaded.get('provider_exit'), dict) or loaded.get('failure_code'):
                        cp = loaded
                        break
            pe = cp.get('provider_exit') if isinstance(cp.get('provider_exit'), dict) else {}
            code = str(pe.get('failure_code') or cp.get('failure_code') or 'provider_result_correction')
            detail = (
                pe.get('contract_failure_detail_code')
                if isinstance(pe.get('contract_failure_detail_code'), str)
                else (cp.get('detail_code') if isinstance(cp.get('detail_code'), str) else None)
            )
            diag_path = pe.get('contract_failure_detail_path') if isinstance(pe.get('contract_failure_detail_path'), str) else None
            diag_text = pe.get('contract_failure_diagnostic') if isinstance(pe.get('contract_failure_diagnostic'), str) else None
            diag = f"{diag_path}: {diag_text}" if diag_path and diag_text else (diag_text or diag_path or cp.get('diagnostic') or cp.get('repair_hint'))
            if latest_event is None or ts >= latest_event[0]:
                latest_event = (ts, code, detail, diag)

    if stage_key == 'bundle' and request_ref and 'rg_target_graph_rejections' in tables:
        tg_rows = connection.execute(
            text(
                "SELECT attempt_ref, reason_code, feedback_json, rejected_at "
                "FROM rg_target_graph_rejections WHERE request_ref = :req OR run_ref = :run_ref "
                "ORDER BY rejected_at DESC"
            ),
            {'req': request_ref, 'run_ref': run_ref},
        ).mappings().all()
        post_ack_tg = [
            row
            for row in tg_rows
            if _is_post_ack(
                str(row['attempt_ref']) if row['attempt_ref'] else None,
                float(row['rejected_at'] or 0.0),
            )
        ]
        rejection_rows_count = max(rejection_rows_count, len(post_ack_tg))
        if post_ack_tg:
            top = post_ack_tg[0]
            ts = float(top['rejected_at'] or 0.0)
            fb = None
            if top['feedback_json']:
                try:
                    fb = json.loads(str(top['feedback_json']))
                except (TypeError, ValueError):
                    fb = top['feedback_json']
            if latest_event is None or ts >= latest_event[0]:
                latest_event = (ts, str(top['reason_code'] or 'target_graph_rejected'), None, fb)

    total_count = max(consecutive, rejection_rows_count)
    if total_count <= 0:
        return None
    ts, code, detail_code, feedback = latest_event or (0.0, 'stage_completion_rejected', None, None)
    now = time.time()
    effective_anchor = anchor_at if anchor_at is not None else (ts if ts > 0 else now)
    decision, next_retry_at = evaluate_rejection_backoff(
        consecutive_rejections=total_count,
        anchor_at=effective_anchor,
        now=now,
    )
    stage_limit_audited = (
        connection.execute(
            text(
                "SELECT 1 FROM durable_feed WHERE event_type = :event_type "
                "AND revision > :ack_rev "
                "AND json_extract(payload_json, '$.legacy_code') = 'stage_rejection_limit_reached' "
                "AND json_extract(payload_json, '$.details.run_ref') = :run_ref "
                "LIMIT 1"
            ),
            {
                'event_type': ERROR_AUDIT_EVENT_TYPE,
                'ack_rev': ack_rev,
                'run_ref': run_ref,
            },
        ).first()
        is not None
        if has_full_feed
        else False
    )
    operator_required = decision == 'limit_reached' or stage_limit_audited
    disposition = (
        'operator_required'
        if operator_required
        else ('backoff_pending' if decision == 'backoff_pending' else 'revising')
    )
    reason_zh, detail_zh = describe_rejection_zh(code, detail_code, feedback)
    return {
        'scope': 'stage',
        'target_ref': None,
        'run_ref': run_ref,
        'stage': stage_key,
        'title': STAGES.get(stage_key, stage_key),
        'rejection_count': total_count,
        'warning_level': 'warn' if (operator_required or total_count >= 3) else 'info',
        'disposition': disposition,
        'operator_required': operator_required,
        'next_retry_at': timestamp(next_retry_at) if (disposition == 'backoff_pending' and next_retry_at is not None) else None,
        'last_code': detail_code or code,
        'last_reason_zh': reason_zh,
        'last_detail_zh': detail_zh,
        'rejected_at': timestamp(ts) if ts > 0 else None,
    }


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
            with query_section('submission_revision'):
                submission_revision = query_active_rejection_summary(
                    c,
                    foreground=None if foreground is None else dict(foreground),
                    run=None if run is None else dict(run),
                    root=None if root is None else dict(root),
                )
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
                'submission_revision': submission_revision,
            }
            result['query_diagnostics'] = timing.public()
            return result


def project_worker_health(status: dict, health: dict) -> None:
    """Make the current worker's failure visible without altering research state."""
    status['health'] = health
    foreground = status.get('foreground')
    task = status.get('current_task')
    checks = health.get('checks', []) if isinstance(health, dict) else []
    alerts, primary = summarize_health_alerts(checks, foreground=foreground, current_task=task)
    status['health_alerts'] = alerts
    status['hard_block'] = primary
    if (not foreground or not task or status.get('state') in {'paused', 'idle'}
            or foreground.get('status') in {'completed', 'closed'}):
        return
    include_target = task.get('kind') == 'target' or _normalize_stage(foreground.get('stage')) == 'bundle'
    current_workers = matching_worker_check_names(foreground.get('stage'), include_target=include_target)
    failure = next((check for check in checks
                    if check.get('name') in current_workers and check.get('status') == 'unavailable'), None)
    if failure:
        alert = describe_health_check_zh(failure)
        code = alert['reason_code']
        status['hard_block'] = alert
        if not any(item.get('check_name') == alert['check_name'] for item in alerts):
            status['health_alerts'] = [alert, *alerts]
        status['state'] = 'failed'
        status['waiting_reason'] = f"研究推进暂时受阻：{alert['component_label']} — {alert['reason_zh']}（{code}）"
