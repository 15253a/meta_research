"""Persistent, independently generated reading notes for the research timeline.

These are display summaries, never research facts or workflow prerequisites.
The worker owns discovery and generation; HTTP reads cannot enqueue model work.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from meta_research.owners.common import canonical_hash


SCHEMA = "meta-research/timeline-summaries/v1"
MAX_BATCH_NODES = 20
MAX_BATCH_BYTES = 240_000
GENERATION_TIMEOUT_SECONDS = 900
DEFAULT_SCAN_SECONDS = 300
MAX_SCAN_SECONDS = 7200
MILESTONE_WAKE_DELAY_SECONDS = 10.0
MAX_NODE_RETRIES = 3
SESSION_CALL_LIMIT = 3
# Version the prose policy independently from scheduling instructions. Preserve
# the original policy hash so a cadence-only update does not regenerate history.
# Change this value when the factual summarization policy itself changes.
SUMMARY_CONTENT_VERSION = 'research-recorder-cycle-focus-plain-language-20261114'
_EMPTY_SENTENCE = {
    "zh": "暂时没有这个阶段的工作记录。",
    "en": "No work has been recorded for this stage yet.",
}


_WORK_SOURCE_KINDS = frozenset({
    "artifact",
    "target",
    "result",
    "barrier",
    "goal_disposition",
    "cancelled",
    "public",
    "session",
})


def _is_truly_empty_stage(node: dict) -> bool:
    if node.get("kind") != "stage":
        return False
    sources = node.get("sources") or []
    stage_source = next((s for s in sources if s.get("ref") == node.get("node_key")), None)
    if stage_source is None:
        return False
    stage_binding = stage_source.get("binding") or {}
    if (
        stage_binding.get("kind") != "stage"
        or stage_binding.get("stage") != node.get("stage")
        or stage_binding.get("artifacts") != []
        or stage_binding.get("target_count", 0) != 0
        or "current" not in stage_binding
        or stage_binding["current"] is not None
    ):
        return False
    return not any(
        (s.get("binding") or {}).get("kind") in _WORK_SOURCE_KINDS
        for s in sources
    )


def _empty_stage_sources(node: dict) -> list[dict]:
    sources = [
        s for s in (node.get("sources") or [])
        if (s.get("binding") or {}).get("kind") != "gap"
    ]
    cycle_ref = node.get("cycle_ref")
    preferred = [s for s in sources if s.get("ref") == cycle_ref]
    chosen = preferred or [s for s in sources if s.get("ref") == node.get("node_key")]
    return [{k: s[k] for k in ("ref", "label") if k in s} for s in chosen[:1]]


def _empty_stage_source_refs(node: dict) -> list[str]:
    return [s["ref"] for s in _empty_stage_sources(node) if isinstance(s.get("ref"), str) and s["ref"]]


def _empty_stage_summary(node: dict, language: str) -> dict:
    return {
        "node_key": node["node_key"],
        "source_hash": node["source_hash"],
        "summary": _EMPTY_SENTENCE.get(language, _EMPTY_SENTENCE["zh"]),
        "summary_kind": "insufficient_evidence",
        "milestone": False,
        "source_refs": _empty_stage_source_refs(node),
    }


def _human_guidance_materials(node: dict) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for source in node.get("sources") or ():
        binding = source.get("binding") or {}
        if binding.get("kind") != "human_guidance":
            continue
        ref = source.get("ref")
        if not isinstance(ref, str) or not ref:
            continue
        result[ref] = {
            str(m)
            for m in (binding.get("material_refs") or ())
            if isinstance(m, str) and m
        }
    return result


def _material_visibility_contracted(old_node: dict, new_node: dict) -> bool:
    old_mats = _human_guidance_materials(old_node)
    new_mats = _human_guidance_materials(new_node)
    for ref, prev in old_mats.items():
        if prev and not prev.issubset(new_mats.get(ref, set())):
            return True
    return False


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class TimelineSummaryStore:
    def __init__(self, path: Path):
        self.path = path
        self._initialized = False
        self._lock = threading.RLock()

    @contextmanager
    def _write(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.path, timeout=5) as db:
                db.row_factory = sqlite3.Row
                if not self._initialized:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS quests (
                            quest_ref TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0,
                            native_session_ref TEXT, observed_at REAL NOT NULL DEFAULT 0,
                            session_call_count INTEGER NOT NULL DEFAULT 0,
                            scan_interval_seconds INTEGER NOT NULL DEFAULT 300,
                            next_scan_at REAL NOT NULL DEFAULT 0,
                            scan_decision_observed_at REAL NOT NULL DEFAULT -1,
                            wake_pending INTEGER NOT NULL DEFAULT 0,
                            privacy_epoch INTEGER NOT NULL DEFAULT 0
                        );
                        CREATE TABLE IF NOT EXISTS meta (
                            key TEXT PRIMARY KEY,
                            value TEXT NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS nodes (
                            quest_ref TEXT NOT NULL, node_key TEXT NOT NULL,
                            source_hash TEXT NOT NULL, source_revision INTEGER NOT NULL,
                            node_json TEXT NOT NULL, summary TEXT, summary_kind TEXT NOT NULL DEFAULT 'process',
                            milestone INTEGER NOT NULL DEFAULT 0, summary_source_hash TEXT,
                            summary_source_revision INTEGER NOT NULL DEFAULT 0,
                            summary_sources_json TEXT NOT NULL DEFAULT '[]', updated_at REAL,
                            status TEXT NOT NULL, retry_at REAL NOT NULL DEFAULT 0,
                            failures INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
                            PRIMARY KEY (quest_ref, node_key)
                        );
                        CREATE TABLE IF NOT EXISTS jobs (
                            job_ref TEXT PRIMARY KEY, quest_ref TEXT NOT NULL,
                            request_json TEXT NOT NULL, status TEXT NOT NULL,
                            created_at REAL NOT NULL, error_code TEXT,
                            retry_at REAL NOT NULL DEFAULT 0, native_session_ref TEXT
                        );
                        CREATE UNIQUE INDEX IF NOT EXISTS one_active_job_per_quest
                            ON jobs(quest_ref) WHERE status='active';
                    """)
                    quest_cols = {
                        row["name"] for row in db.execute("PRAGMA table_info(quests)").fetchall()
                    }
                    if "wake_pending" not in quest_cols:
                        db.execute("ALTER TABLE quests ADD COLUMN wake_pending INTEGER NOT NULL DEFAULT 0")
                    if "privacy_epoch" not in quest_cols:
                        db.execute("ALTER TABLE quests ADD COLUMN privacy_epoch INTEGER NOT NULL DEFAULT 0")
                    self._initialized = True
                db.execute('BEGIN IMMEDIATE')
                yield db

    @staticmethod
    def _bump(db, quest_ref: str):
        db.execute("UPDATE quests SET revision=revision+1 WHERE quest_ref=?", (quest_ref,))

    def sync(self, quest_ref: str, nodes: list[dict], now: float, language: str = "zh") -> bool:
        """Replace the observed source cut, preserving prior generated sentences."""
        empty_text = _EMPTY_SENTENCE.get(language, _EMPTY_SENTENCE["zh"])
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO quests(quest_ref) VALUES (?)", (quest_ref,))
            previous = {row['node_key']: row for row in db.execute(
                "SELECT * FROM nodes WHERE quest_ref=?", (quest_ref,))}
            changed = False
            any_visibility_contracted = False
            seen = set()
            for node in nodes:
                key = node['node_key']
                if key in seen:
                    raise ValueError("timeline_summary_duplicate_node")
                seen.add(key)
                old = previous.get(key)
                old_parsed = None
                visibility_contracted = False
                if old is None or old['source_hash'] != node['source_hash'] or not old['active']:
                    old_parsed = None if old is None else json.loads(old['node_json'])
                    prior = {} if old_parsed is None else {
                        source['ref']: source for source in old_parsed['sources']}
                    incoming = {source['ref']: source for source in node['sources']}
                    if old_parsed is not None and _material_visibility_contracted(old_parsed, node):
                        visibility_contracted = True
                        any_visibility_contracted = True
                    node = {**node, 'changes': {
                        'changed_source_refs': [ref for ref, source in incoming.items() if prior.get(ref) != source],
                        'removed_source_refs': [ref for ref in prior if ref not in incoming],
                    }}
                is_empty_stage = _is_truly_empty_stage(node)
                if old is None:
                    if is_empty_stage:
                        db.execute("""INSERT INTO nodes
                            (quest_ref,node_key,source_hash,source_revision,node_json,
                             summary,summary_kind,milestone,summary_source_hash,summary_source_revision,
                             summary_sources_json,updated_at,status)
                            VALUES (?,?,?,1,?,?, 'insufficient_evidence',0,?,1,?,?,'ready')""",
                            (quest_ref, key, node['source_hash'], _json(node),
                             empty_text, node['source_hash'], _json(_empty_stage_sources(node)), now))
                    else:
                        db.execute("""INSERT INTO nodes
                            (quest_ref,node_key,source_hash,source_revision,node_json,status)
                            VALUES (?,?,?,1,?,'pending')""",
                            (quest_ref, key, node['source_hash'], _json(node)))
                    changed = True
                elif old['source_hash'] != node['source_hash'] or not old['active']:
                    next_rev = old['source_revision'] + 1
                    if is_empty_stage:
                        db.execute("""UPDATE nodes SET source_hash=?,source_revision=?,
                            node_json=?,summary=?,summary_kind='insufficient_evidence',milestone=0,
                            summary_source_hash=?,summary_source_revision=?,summary_sources_json=?,
                            updated_at=?,status='ready',retry_at=0,failures=0,active=1
                            WHERE quest_ref=? AND node_key=?""",
                            (node['source_hash'], next_rev, _json(node), empty_text,
                             node['source_hash'], next_rev, _json(_empty_stage_sources(node)),
                             now, quest_ref, key))
                    elif visibility_contracted:
                        # Hidden material contraction: clear prior summary & bump
                        # summary_source_revision to block stale in-flight writes while
                        # letting the fresh next_rev job publish cleanly.
                        db.execute("""UPDATE nodes SET source_hash=?,source_revision=?,
                            node_json=?,summary=NULL,summary_kind='process',milestone=0,
                            summary_source_hash=NULL,summary_source_revision=?,
                            summary_sources_json='[]',updated_at=NULL,
                            status='pending',retry_at=0,failures=0,active=1
                            WHERE quest_ref=? AND node_key=?""",
                            (node['source_hash'], next_rev, _json(node), next_rev, quest_ref, key))
                    else:
                        db.execute("""UPDATE nodes SET source_hash=?,source_revision=?,
                            node_json=?,status='pending',retry_at=0,failures=0,active=1
                            WHERE quest_ref=? AND node_key=?""",
                            (node['source_hash'], next_rev, _json(node), quest_ref, key))
                    changed = True
            for key, old in previous.items():
                if key not in seen and old['active']:
                    db.execute("UPDATE nodes SET active=0 WHERE quest_ref=? AND node_key=?", (quest_ref, key))
                    changed = True
            if any_visibility_contracted:
                # Reset native session and retire queued/failed retries so no hidden
                # material memory or stale previous_summary survives across calls.
                db.execute(
                    "UPDATE quests SET native_session_ref=NULL, session_call_count=0, "
                    "privacy_epoch=privacy_epoch+1 WHERE quest_ref=?",
                    (quest_ref,),
                )
                for job in db.execute(
                    "SELECT job_ref, request_json FROM jobs WHERE quest_ref=? "
                    "AND status IN ('failed','queued') AND request_json!='{}'",
                    (quest_ref,),
                ).fetchall():
                    requested = json.loads(job['request_json']).get('nodes', [])
                    db.execute("UPDATE jobs SET request_json='{}' WHERE job_ref=?", (job['job_ref'],))
                    for item in requested:
                        db.execute(
                            "UPDATE nodes SET status='pending', retry_at=0 "
                            "WHERE quest_ref=? AND node_key=? AND status='failed' AND active=1",
                            (quest_ref, item['node_key']),
                        )
            if changed:
                self._retire_superseded(db, quest_ref)
            db.execute("UPDATE quests SET observed_at=? WHERE quest_ref=?", (now, quest_ref))
            if changed:
                self._bump(db, quest_ref)
            return changed

    @staticmethod
    def _retire_superseded(db, quest_ref):
        # A retry keeps its original basis until that observation is replaced.
        current = {row['node_key']: row for row in db.execute(
            'SELECT node_key,source_revision,active FROM nodes WHERE quest_ref=?', (quest_ref,))}
        for job in db.execute("SELECT job_ref,request_json FROM jobs WHERE quest_ref=? AND status IN ('failed','queued') AND request_json!='{}'", (quest_ref,)).fetchall():
            requested = json.loads(job['request_json'])['nodes']
            if any(n['node_key'] not in current or not current[n['node_key']]['active']
                   or n['source_revision'] != current[n['node_key']]['source_revision'] for n in requested):
                db.execute("UPDATE jobs SET request_json='{}' WHERE job_ref=?", (job['job_ref'],))
                for node in requested:
                    db.execute("""UPDATE nodes SET status='pending',retry_at=0 WHERE quest_ref=?
                        AND node_key=? AND status='failed' AND active=1""", (quest_ref, node['node_key']))

    def claim(self, now: float, language: str) -> dict | None:
        with self._write() as db:
            active = db.execute("SELECT * FROM jobs WHERE status='active' AND retry_at<=? ORDER BY created_at LIMIT 1", (now,)).fetchone()
            if active is not None:
                return {**dict(active), **json.loads(active['request_json'])}
            retry = db.execute("""SELECT * FROM jobs WHERE status IN ('failed','queued') AND retry_at<=?
                AND request_json!='{}' AND NOT EXISTS (SELECT 1 FROM jobs active
                    WHERE active.quest_ref=jobs.quest_ref AND active.status='active')
                ORDER BY retry_at,created_at LIMIT 1""", (now,)).fetchone()
            if retry is not None:
                request = json.loads(retry['request_json'])
                if retry['status'] == 'queued':
                    # These operations have never been invoked. Other queued
                    # corrections may have exhausted or replaced their root.
                    request['native_session_ref'] = self._next_native(db, retry['quest_ref'])
                db.execute("UPDATE jobs SET status='active',created_at=?,error_code=NULL,request_json=? WHERE job_ref=?",
                           (now, _json(request), retry['job_ref']))
                for node in request['nodes']:
                    db.execute("""UPDATE nodes SET status='updating' WHERE quest_ref=? AND node_key=?
                        AND source_hash=? AND active=1""", (retry['quest_ref'], node['node_key'], node['source_hash']))
                return {**dict(retry), **request, 'created_at': now, 'status': 'active'}
            first = db.execute("""SELECT quest_ref FROM nodes WHERE active=1 AND retry_at<=?
                AND status='pending'
                AND NOT EXISTS (SELECT 1 FROM jobs WHERE jobs.quest_ref=nodes.quest_ref AND jobs.status='active')
                ORDER BY retry_at,rowid LIMIT 1""", (now,)).fetchone()
            if first is None:
                return None
            quest_ref = first['quest_ref']
            selected, size = [], 0
            for row in db.execute("""SELECT * FROM nodes WHERE quest_ref=? AND active=1
                AND retry_at<=? AND status='pending' ORDER BY rowid""", (quest_ref, now)):
                node = json.loads(row['node_json'])
                node.update(previous_summary=row['summary'], source_revision=row['source_revision'])
                node_size = len(_json(node).encode('utf-8'))
                if selected and (len(selected) >= MAX_BATCH_NODES or size + node_size > MAX_BATCH_BYTES):
                    break
                selected.append(node)
                size += node_size
            quest = db.execute('SELECT * FROM quests WHERE quest_ref=?', (quest_ref,)).fetchone()
            native = self._next_native(db, quest_ref)
            request = {'nodes': selected, 'native_session_ref': native,
                       'observed_at': quest['observed_at'], 'output_language': language,
                       'privacy_epoch': int(quest['privacy_epoch'])}
            from meta_research.owners.common import random_base36
            job_ref = 'timeline-summary-' + random_base36()
            db.execute("INSERT INTO jobs(job_ref,quest_ref,request_json,status,created_at) VALUES (?,?,?,'active',?)",
                       (job_ref, quest_ref, _json(request), now))
            for node in selected:
                db.execute("UPDATE nodes SET status='updating' WHERE quest_ref=? AND node_key=?", (quest_ref, node['node_key']))
            self._bump(db, quest_ref)
            return {'job_ref': job_ref, 'quest_ref': quest_ref, 'created_at': now, **request}

    @staticmethod
    def _next_native(db, quest_ref):
        quest = db.execute('SELECT native_session_ref,session_call_count FROM quests WHERE quest_ref=?',
                           (quest_ref,)).fetchone()
        return quest['native_session_ref'] if quest['session_call_count'] < SESSION_CALL_LIMIT else None

    @staticmethod
    def _record_call(db, quest_ref, native_session_ref):
        quest = db.execute('SELECT native_session_ref,session_call_count FROM quests WHERE quest_ref=?',
                           (quest_ref,)).fetchone()
        count = quest['session_call_count'] + 1 if native_session_ref == quest['native_session_ref'] else 1
        db.execute('UPDATE quests SET native_session_ref=?,session_call_count=? WHERE quest_ref=?',
                   (native_session_ref, count, quest_ref))

    def prepare_invocation(self, job: dict) -> dict:
        """Bind a new call only after the provider confirms its spool is absent."""
        with self._write() as db:
            state = db.execute("SELECT * FROM jobs WHERE job_ref=? AND status='active'", (job['job_ref'],)).fetchone()
            if state is None:
                raise ValueError('timeline_summary_job_not_active')
            request = json.loads(state['request_json'])
            request['native_session_ref'] = self._next_native(db, state['quest_ref'])
            db.execute('UPDATE jobs SET request_json=? WHERE job_ref=?', (_json(request), job['job_ref']))
            return {**dict(state), **request}

    def defer(self, job: dict, until: float):
        """Retain the exact durable job while allowing other Quests to proceed."""
        with self._write() as db:
            db.execute("UPDATE jobs SET retry_at=? WHERE job_ref=? AND status='active'", (until, job['job_ref']))

    def scan_schedule(self, quest_ref: str) -> tuple[float, int]:
        due, interval, _ = self.scan_state(quest_ref)
        return (due, interval)

    def scan_state(self, quest_ref: str) -> tuple[float, int, bool]:
        with self._write() as db:
            row = db.execute(
                'SELECT next_scan_at,scan_interval_seconds,wake_pending FROM quests WHERE quest_ref=?',
                (quest_ref,),
            ).fetchone()
            return (
                (row['next_scan_at'], row['scan_interval_seconds'] or DEFAULT_SCAN_SECONDS, bool(row['wake_pending']))
                if row
                else (0, DEFAULT_SCAN_SECONDS, False)
            )

    def schedule_scan(self, quest_ref: str, now: float, seconds: float | None = None) -> float:
        with self._write() as db:
            db.execute('INSERT OR IGNORE INTO quests(quest_ref) VALUES (?)', (quest_ref,))
            delay = float(DEFAULT_SCAN_SECONDS) if seconds is None else max(0.0, float(seconds))
            deadline = now + delay
            db.execute('UPDATE quests SET next_scan_at=?,scan_interval_seconds=? WHERE quest_ref=?',
                       (deadline, int(delay), quest_ref))
            return deadline

    def wake_scan(self, quest_ref: str, now: float, delay_seconds: float = MILESTONE_WAKE_DELAY_SECONDS) -> float:
        with self._write() as db:
            db.execute('INSERT OR IGNORE INTO quests(quest_ref) VALUES (?)', (quest_ref,))
            row = db.execute('SELECT next_scan_at FROM quests WHERE quest_ref=?', (quest_ref,)).fetchone()
            target = now + max(0.0, float(delay_seconds))
            existing = row['next_scan_at'] if row is not None else 0.0
            deadline = target if existing <= 0 else min(existing, target)
            db.execute('UPDATE quests SET next_scan_at=?, wake_pending=1 WHERE quest_ref=?', (deadline, quest_ref))
            return deadline

    def clear_wake(self, quest_ref: str, *, min_next_scan_at: float | None = None) -> None:
        with self._write() as db:
            if min_next_scan_at is None:
                db.execute('UPDATE quests SET wake_pending=0 WHERE quest_ref=?', (quest_ref,))
            else:
                db.execute(
                    'UPDATE quests SET wake_pending=0 WHERE quest_ref=? AND next_scan_at>=?',
                    (quest_ref, min_next_scan_at),
                )

    def get_last_feed_revision(self) -> int | None:
        with self._write() as db:
            row = db.execute("SELECT value FROM meta WHERE key='last_feed_revision'").fetchone()
            if row is None:
                return None
            try:
                return int(row['value'])
            except (TypeError, ValueError):
                return None

    def set_last_feed_revision(self, revision: int) -> None:
        with self._write() as db:
            db.execute(
                "INSERT INTO meta(key, value) VALUES ('last_feed_revision', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(int(revision)),),
            )

    def publish(self, job: dict, summaries: list[dict], native_session_ref: str | None, now: float,
                *, failures: dict | None = None, consumed_model_call: bool = True):
        with self._write() as db:
            state = db.execute("SELECT status FROM jobs WHERE job_ref=?", (job['job_ref'],)).fetchone()
            if state is None or state['status'] != 'active':
                return
            requested = {node['node_key']: node for node in job['nodes']}
            if failures is not None:
                accepted_keys = [result['node_key'] for result in summaries]
                if (len(set(accepted_keys)) != len(accepted_keys)
                        or set(accepted_keys) & failures.keys()
                        or set(accepted_keys) | failures.keys() != requested.keys()):
                    raise ValueError('timeline_summary_settlement_invalid')
            for result in summaries:
                node = requested[result['node_key']]
                current = db.execute("SELECT * FROM nodes WHERE quest_ref=? AND node_key=?",
                                     (job['quest_ref'], node['node_key'])).fetchone()
                if current is None or not current['active'] or node['source_revision'] < current['summary_source_revision']:
                    continue
                # A useful first draft may finish while work progresses. Keep its
                # exact provenance and leave it pending until the newer cut is summarized.
                latest = current['source_hash'] == result['source_hash'] and current['source_revision'] == node['source_revision']
                refs = set(result['source_refs'])
                sources = [{key: source[key] for key in ('ref', 'label') if key in source}
                           for source in node['sources'] if source['ref'] in refs]
                db.execute("""UPDATE nodes SET summary=?,summary_kind=?,milestone=?,summary_source_hash=?,summary_source_revision=?,
                    summary_sources_json=?,updated_at=?,status=?,retry_at=0,failures=0
                    WHERE quest_ref=? AND node_key=?""",
                    (result['summary'], result.get('summary_kind', 'process'), bool(result.get('milestone', False)), result['source_hash'], node['source_revision'], _json(sources), now,
                     'ready' if latest else 'pending', job['quest_ref'], node['node_key']))
            quest = db.execute('SELECT * FROM quests WHERE quest_ref=?', (job['quest_ref'],)).fetchone()
            observation = job['observed_at']
            same_cut = observation == quest['observed_at']
            fallback = now + DEFAULT_SCAN_SECONDS
            existing_deadline = quest['next_scan_at'] if quest['next_scan_at'] > 0 else fallback
            deadline = min(existing_deadline, fallback) if existing_deadline > now else fallback
            decision_cut = observation if same_cut else quest['scan_decision_observed_at']
            current_privacy_epoch = int(quest['privacy_epoch'])
            privacy_superseded = int(job.get('privacy_epoch', 0)) < current_privacy_epoch
            if consumed_model_call and not privacy_superseded:
                self._record_call(db, job['quest_ref'], native_session_ref)
            db.execute('''UPDATE quests SET scan_interval_seconds=?,next_scan_at=?,
                scan_decision_observed_at=? WHERE quest_ref=?''',
                (DEFAULT_SCAN_SECONDS, deadline, decision_cut, job['quest_ref']))
            # Settle the original provider operation before scheduling corrections.
            # Distinct operation IDs keep its durable spool recoverable until this
            # transaction commits, even if the process stops before spool cleanup.
            recorded_native = native_session_ref if (consumed_model_call and not privacy_superseded) else None
            db.execute("UPDATE jobs SET status=?,error_code=?,request_json='{}',native_session_ref=? WHERE job_ref=?",
                       ('failed' if failures else 'completed',
                        'timeline_summary_output_invalid' if failures else None, recorded_native, job['job_ref']))
            retry_nodes = []
            retry_codes = []
            min_retry_at = None
            for key, feedback in (failures or {}).items():
                node = requested[key]
                current = db.execute('SELECT * FROM nodes WHERE quest_ref=? AND node_key=?',
                                     (job['quest_ref'], key)).fetchone()
                if (current is None or not current['active']
                        or current['source_revision'] != node['source_revision']
                        or current['source_hash'] != node['source_hash']):
                    continue
                count = current['failures'] + 1
                if count >= MAX_NODE_RETRIES:
                    db.execute("UPDATE nodes SET status='failed',failures=?,retry_at=0 WHERE quest_ref=? AND node_key=?",
                               (count, job['quest_ref'], key))
                    continue
                # Give newly actionable feedback one immediate correction. A
                # repeated bad response retains the existing bounded backoff.
                delay = 0 if not node.get('retry_feedback') else min(
                    MAX_SCAN_SECONDS, DEFAULT_SCAN_SECONDS * 2 ** min(max(count - 2, 0), 5))
                retry_at = now + delay
                min_retry_at = retry_at if min_retry_at is None else min(min_retry_at, retry_at)
                retry_codes.append(feedback['code'])
                db.execute("UPDATE nodes SET status='failed',failures=?,retry_at=? WHERE quest_ref=? AND node_key=?",
                           (count, retry_at, job['quest_ref'], key))
                retry_nodes.append({**node, 'retry_feedback': feedback})
            if retry_nodes:
                retry_native = None if privacy_superseded else native_session_ref
                request = {'nodes': retry_nodes, 'native_session_ref': retry_native,
                           'observed_at': job['observed_at'], 'output_language': job['output_language'],
                           'privacy_epoch': current_privacy_epoch}
                from meta_research.owners.common import random_base36
                db.execute("""INSERT INTO jobs(job_ref,quest_ref,request_json,status,created_at,error_code,retry_at,native_session_ref)
                    VALUES (?,?,?,'queued',?,?,?,?)""",
                    ('timeline-summary-' + random_base36(), job['quest_ref'], _json(request), now,
                     retry_codes[0], min_retry_at, retry_native))
            self._bump(db, job['quest_ref'])

    def fail(self, job: dict, code: str, now: float, native_session_ref: str | None = None, *, terminal: bool = False):
        with self._write() as db:
            state = db.execute("SELECT status FROM jobs WHERE job_ref=?", (job['job_ref'],)).fetchone()
            if state is None or state['status'] != 'active':
                return
            quest = db.execute("SELECT privacy_epoch FROM quests WHERE quest_ref=?", (job['quest_ref'],)).fetchone()
            current_privacy_epoch = int(quest['privacy_epoch']) if quest is not None else 0
            privacy_superseded = int(job.get('privacy_epoch', 0)) < current_privacy_epoch
            retry_at = now + DEFAULT_SCAN_SECONDS
            retryable_nodes = []
            for node in job['nodes']:
                current = db.execute("SELECT source_hash,failures FROM nodes WHERE quest_ref=? AND node_key=?",
                                     (job['quest_ref'], node['node_key'])).fetchone()
                if current is None or current['source_hash'] != node['source_hash']:
                    continue
                failures = current['failures'] + 1
                if failures >= MAX_NODE_RETRIES:
                    db.execute("""UPDATE nodes SET status='failed',failures=?,retry_at=0
                        WHERE quest_ref=? AND node_key=?""",
                        (failures, job['quest_ref'], node['node_key']))
                    continue
                retry_at = max(retry_at, now + min(MAX_SCAN_SECONDS, DEFAULT_SCAN_SECONDS * 2 ** min(failures - 1, 5)))
                db.execute("""UPDATE nodes SET status='failed',failures=?,retry_at=?
                    WHERE quest_ref=? AND node_key=?""",
                    (failures, retry_at, job['quest_ref'], node['node_key']))
                retryable_nodes.append(node)
            if privacy_superseded or code == "codex_native_session_unavailable":
                effective_native = None
                if code == "codex_native_session_unavailable":
                    db.execute("UPDATE quests SET native_session_ref=NULL WHERE quest_ref=?", (job['quest_ref'],))
            elif terminal:
                effective_native = native_session_ref or job['native_session_ref']
                self._record_call(db, job['quest_ref'], effective_native)
            elif native_session_ref:
                effective_native = native_session_ref
                db.execute("UPDATE quests SET native_session_ref=? WHERE quest_ref=?", (native_session_ref, job['quest_ref']))
            else:
                effective_native = job['native_session_ref']
            request = {
                'nodes': retryable_nodes,
                'native_session_ref': effective_native,
                'observed_at': job['observed_at'],
                'output_language': job['output_language'],
                'privacy_epoch': current_privacy_epoch,
            }
            if not retryable_nodes:
                db.execute("UPDATE jobs SET status='failed',error_code=?,request_json='{}',native_session_ref=? WHERE job_ref=?",
                           (code, effective_native, job['job_ref']))
            elif terminal:
                # Keep an immutable terminal operation if spool cleanup fails.
                # The next call retains this basis under a fresh operation ID.
                db.execute("UPDATE jobs SET status='failed',error_code=?,request_json='{}',native_session_ref=? WHERE job_ref=?",
                           (code, effective_native, job['job_ref']))
                from meta_research.owners.common import random_base36
                db.execute("""INSERT INTO jobs(job_ref,quest_ref,request_json,status,created_at,error_code,retry_at,native_session_ref)
                    VALUES (?,?,?,'queued',?,?,?,?)""",
                    ('timeline-summary-' + random_base36(), job['quest_ref'], _json(request), now,
                     code, retry_at, effective_native))
            else:
                db.execute("""UPDATE jobs SET status='failed',error_code=?,request_json=?,retry_at=?,
                           native_session_ref=? WHERE job_ref=?""",
                           (code, _json(request), retry_at, request['native_session_ref'], job['job_ref']))
            self._retire_superseded(db, job['quest_ref'])
            self._bump(db, job['quest_ref'])

    def query(self, quest_ref: str) -> dict:
        result = {'schema_ref': SCHEMA, 'quest_ref': quest_ref, 'revision': 0, 'observed_at': 0, 'nodes': []}
        if not self.path.exists():
            return result
        # Read-only URI: opening the page never creates tables, jobs, or summaries.
        with sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            quest = db.execute("SELECT * FROM quests WHERE quest_ref=?", (quest_ref,)).fetchone()
            if quest is None:
                return result
            result.update({key: quest[key] for key in ('revision', 'observed_at', 'scan_interval_seconds', 'next_scan_at') if key in quest.keys()})
            for row in db.execute("SELECT * FROM nodes WHERE quest_ref=? AND active=1 ORDER BY rowid", (quest_ref,)):
                node = json.loads(row['node_json'])
                result['nodes'].append({
                    **{key: node.get(key) for key in ('node_key','kind','question_ref','cycle_ref','stage','target_ref')},
                    **({'reassessment_pending': bool(node['reassessment_pending'])} if 'reassessment_pending' in node else {}),
                    'summary': row['summary'], 'status': row['status'], 'source_hash': row['source_hash'],
                    'summary_kind': row['summary_kind'], 'milestone': bool(row['milestone']),
                    'summarized_source_hash': row['summary_source_hash'], 'updated_at': row['updated_at'],
                    'sources': json.loads(row['summary_sources_json']),
                })
        return result


class TimelineSummaryService:
    def __init__(self, store: TimelineSummaryStore, reader: Any, provider_factory: Callable[[], Any], *,
                 clock: Callable[[], float] = time.time, language: Callable[[], str] = lambda: 'zh',
                 prompt_version: Callable[[], str] = lambda: 'research-recorder-v1'):
        self.store, self.reader = store, reader
        self._provider_factory = provider_factory
        self._provider = None
        self._clock, self._language, self._prompt_version = clock, language, prompt_version
        self._next_scan: dict[str, float] = {}
        self._woken_quests: set[str] = set()
        self._last_feed_revision: int | None = None
        self._scan_lock = threading.Lock()
        self._operation_lock = threading.Lock()
        self._stopped = False
        self.last_error: str | None = None

    def query(self, quest_ref: str) -> dict:
        return self.store.query(quest_ref)

    def notify_milestone(self, quest_ref: str, *, delay_seconds: float = MILESTONE_WAKE_DELAY_SECONDS) -> float:
        now = self._clock()
        deadline = self.store.wake_scan(quest_ref, now, delay_seconds=delay_seconds)
        with self._scan_lock:
            existing = self._next_scan.get(quest_ref)
            self._next_scan[quest_ref] = deadline if existing is None or existing <= 0 else min(existing, deadline)
            self._woken_quests.add(quest_ref)
            return self._next_scan[quest_ref]

    def _observe(self, quest_ref: str, now: float):
        # Reserve the next scan before I/O, so a failed post-generation read
        # cannot turn a publication retry into repeated source scans. Keep any
        # persisted wake_pending until sync succeeds so crashes/transient errors
        # never lose a paused-Quest refresh.
        reserved = self.store.schedule_scan(quest_ref, now)
        with self._scan_lock:
            self._next_scan[quest_ref] = reserved
        nodes = self.reader.read(quest_ref)
        language = self._language()
        version = {'language': language, 'prompt': self._prompt_version()}
        for node in nodes:
            node['source_hash'] = canonical_hash({'source': node['source_hash'], **version})
        changed = self.store.sync(quest_ref, nodes, now, language=language)
        with self._scan_lock:
            if self._next_scan.get(quest_ref) == reserved:
                self._woken_quests.discard(quest_ref)
                self.store.clear_wake(quest_ref, min_next_scan_at=reserved)
        return changed

    def _finish(self, job: dict):
        # Provenance and prose are already durable. Retaining full model spools
        # for every automatic update would duplicate the research indefinitely.
        finish = getattr(self._provider, 'finish_job', None)
        if callable(finish):
            try:
                finish(job['job_ref'])
            except Exception:
                pass  # Cleanup must never undo a published summary.

    def _poll_milestone_feed(self):
        watcher = getattr(self.reader, 'milestone_quests_since', None)
        if not callable(watcher):
            return
        if self._last_feed_revision is None:
            self._last_feed_revision = self.store.get_last_feed_revision()
        try:
            latest_rev, quests = watcher(self._last_feed_revision)
        except Exception:
            return
        for quest_ref in quests:
            self.notify_milestone(quest_ref)
        if isinstance(latest_rev, int):
            self._last_feed_revision = latest_rev
            self.store.set_last_feed_revision(latest_rev)

    def process_once(self) -> bool:
        from meta_research.timeline_summary_provider import TimelineSummaryBatchError

        if self._stopped or not self._operation_lock.acquire(blocking=False):
            return False
        try:
            self._poll_milestone_feed()
            now = self._clock()
            active_check = getattr(self.reader, 'is_quest_active', None)
            for quest_ref in self.reader.quest_refs():
                with self._scan_lock:
                    if quest_ref not in self._next_scan:
                        due, _, persisted_wake = self.store.scan_state(quest_ref)
                        self._next_scan[quest_ref] = due
                        if persisted_wake:
                            self._woken_quests.add(quest_ref)
                    due_at = self._next_scan[quest_ref]
                    woken = quest_ref in self._woken_quests
                if due_at <= now:
                    if due_at > 0 and not woken and callable(active_check) and not active_check(quest_ref):
                        continue
                    try:
                        self._observe(quest_ref, now)
                    except Exception as error:
                        # One temporarily unreadable project must not starve
                        # the recorder's other projects or its durable jobs.
                        self.last_error = getattr(error, 'code', 'timeline_summary_source_unavailable')
                        reserved = self.store.schedule_scan(quest_ref, now, DEFAULT_SCAN_SECONDS)
                        with self._scan_lock:
                            self._next_scan[quest_ref] = reserved
            job = self.store.claim(now, self._language())
            if job is None or self._stopped:
                return False
            all_empty_batch = bool(job.get('nodes')) and all(
                _is_truly_empty_stage(n) for n in job['nodes']
            )
            failures = None
            consumed_model_call = True
            if all_empty_batch:
                summaries = [
                    _empty_stage_summary(n, job['output_language'])
                    for n in job['nodes']
                ]
                native = None
                consumed_model_call = False
            else:
                try:
                    if self._provider is None:
                        self._provider = self._provider_factory()
                    state = self._provider.reconcile_job(job['job_ref'])
                    if state not in {'absent', 'terminal'}:
                        if now - job['created_at'] > GENERATION_TIMEOUT_SECONDS + 60 and self._provider.cancel_job(job['job_ref']):
                            state = self._provider.reconcile_job(job['job_ref'])
                            if state not in {'absent', 'terminal'}:
                                self.store.defer(job, now + 30)
                                return False
                            terminal = state == 'terminal'
                            self.store.fail(job, 'timeline_summary_generation_interrupted', now, terminal=terminal)
                            self._finish(job)
                        else:
                            self.store.defer(job, now + 30)
                        return False
                    if state == 'terminal':
                        summaries, native = self._provider.recover_summaries(job)
                    else:
                        job = self.store.prepare_invocation(job)
                        summaries, native = self._provider.summarize(
                            quest_ref=job['quest_ref'], nodes=job['nodes'], native_session_ref=job['native_session_ref'],
                            job_ref=job['job_ref'], output_language=job['output_language'], observed_at=job['observed_at'])
                    if self._stopped:
                        return False  # Durable provider result will be recovered on the next startup.
                except TimelineSummaryBatchError as error:
                    if self._stopped:
                        return False
                    summaries, native = error.summaries, error.native_session_ref
                    failures = error.failures
                except Exception as error:
                    code = getattr(error, 'code', 'timeline_summary_generation_unavailable')
                    self.last_error = code
                    # A lost response is not proof that the durable provider has
                    # stopped. Retain its exact job until verified terminal/absent;
                    # otherwise retry could overlap the same native Session.
                    terminal = False
                    if self._provider is not None:
                        try:
                            state = self._provider.reconcile_job(job['job_ref'])
                            if state not in {'absent', 'terminal'}:
                                self.store.defer(job, self._clock() + 30)
                                return False
                            terminal = state == 'terminal'
                        except Exception:
                            self.store.defer(job, self._clock() + 30)
                            return False
                    self.store.fail(job, code, self._clock(), getattr(error, 'native_session_ref', None), terminal=terminal)
                    self._finish(job)
                    return False
            try:
                # Observe only when due, including across restarts and batches.
                # Every sentence retains the exact snapshot it summarizes.
                # Keep the durable job active if collection/storage is down:
                # the provider replays the finished result without a new call.
                with self._scan_lock:
                    due_at = self._next_scan.get(job['quest_ref'], 0)
                if due_at <= self._clock():
                    self._observe(job['quest_ref'], self._clock())
                self.store.publish(
                    job,
                    summaries,
                    native,
                    self._clock(),
                    failures=failures,
                    consumed_model_call=consumed_model_call,
                )
                scheduled = self.store.scan_schedule(job['quest_ref'])[0]
                with self._scan_lock:
                    existing = self._next_scan.get(job['quest_ref'])
                    self._next_scan[job['quest_ref']] = scheduled if existing is None or existing <= 0 else min(existing, scheduled)
            except Exception as error:
                self.last_error = getattr(error, 'code', 'timeline_summary_publication_unavailable')
                self.store.defer(job, self._clock() + 30)
                return False
            self.last_error = 'timeline_summary_output_invalid' if failures else None
            if consumed_model_call:
                self._finish(job)
            return bool(summaries)
        finally:
            self._operation_lock.release()

    def request_stop(self):
        self._stopped = True
        if self._provider is not None:
            self._provider.request_stop()


def create_timeline_summary_service(runtime, executable: str, *, provider=None) -> TimelineSummaryService:
    from meta_research.timeline_summary_sources import TimelineSummarySourceReader
    from meta_research.system_prompt import RESEARCH_SYSTEM_PROMPT, read_output_language

    root = runtime.data_root.root / 'research-recorder'
    reader = TimelineSummarySourceReader(runtime)
    runtime.recorder_channels.reader = reader

    def create_provider():
        from meta_research.quest_drafting import _CancellableProcessRunner
        from meta_research.timeline_summary_provider import CodexTimelineSummaryAdapter
        return provider or CodexTimelineSummaryAdapter(
            root / 'provider', executable=executable, timeout_seconds=GENERATION_TIMEOUT_SECONDS,
            channels=runtime.recorder_channels, stage_provider_config=runtime.data_root.codex_home / 'config.toml',
            process_runner=_CancellableProcessRunner(protected_environment=runtime.data_root.codex_environment))

    def prompt_version():
        return canonical_hash({'policy': SUMMARY_CONTENT_VERSION, 'research_principles': RESEARCH_SYSTEM_PROMPT})

    return TimelineSummaryService(TimelineSummaryStore(root / 'summaries.sqlite3'),
        reader, create_provider,
        language=lambda: read_output_language(runtime.data_root.root), prompt_version=prompt_version)
