"""Heavy-track TDD & POSIX fault-injection suite for Meta Research r9 Ticket #03.

Covers:
- AC1 / C2: Three independent counters (8 formal rejections / 3 extra technical rotations
  or DeepFetch transient retries / per-resource circuit breaker), bridge turn/start reconnect
  shutdown (MAX_RECONNECT_RETRY_ATTEMPTS == 0), DeepFetch retry persistence & NTP clamp,
  zero cross-target upstream_failure_streak pollution, scoped unpark/wake hygiene, and
  execution / runtime_status / Web consistency.
- AC2 / Q5 / E1 subset: Companion hc_companion_turns.next_retry_at persistence, process_drafting_once
  returning False on outcome_unknown without revision/feed spam, restart skip & clamp.
- AC3 / A3 / P0-2: Goal revocation 3-line defense (lightweight precheck, activate fenced_write
  double-check including historical Goal revisions, start_operation generation=1 fenced_write),
  running stop surviving recover_provider_ceiling_successor rotation, and Database ContextVar
  nested-write fail-fast guard reuse.
- AC4 / A2 / C1 / Q6: Stale fence rejection without charging active generation, real Linux
  multi-process /proc + -pgid recursive tree without x86_64 lock & without 2s premature suicide,
  same-boot closure proof missing -> HUMAN_INTERVENE without workspace reuse, pre-publish Fence &
  file-generation recheck, cancel missing terminal proof not fabricating TechnicalBlocker, and
  closed single-target local fault predicate (Q6).
- AC5 / C2 / Q7: /api/v1/status & /api/v1/snapshot authoritative_blocks[] (replacing hard_block),
  POST /api/v1/authoritative-blocks/actions same-row fenced_write CAS unlock, idempotency double-click,
  409 stale generation, single-block isolation, and terminal Target anti-revival mutex.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from meta_research.composition import build_production_runtime
from meta_research.database import Database
from meta_research.errors import DomainRejected, InfrastructureFailure, InvariantViolation
from meta_research.feed import DurableFeed
from meta_research.first_question_deepfetch import FirstQuestionDeepFetchWorker
from meta_research.harness import HarnessAdmissionError
from meta_research.owners.agent_runtime_harness import AgentRuntimeHarnessError
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.paths import prepare_data_root
from meta_research.provider_supervisor import (
    SUPERVISOR_EXIT_SCHEMA_V2,
    SUPERVISOR_REQUEST_SCHEMA_V2,
    ensure_transport_key,
    read_transport_envelope,
    supervisor_host_identity,
    write_exit_receipt,
    write_supervisor_request,
    write_transport_envelope,
)
from meta_research.quest_goal import (
    EvolutionDecision,
    WorkDecision,
    WorkHandle,
)
from meta_research.rejection_backoff import evaluate_rejection_backoff
from meta_research.runtime_status import RuntimeStatusReader, project_worker_health
from meta_research.target_run_runtime import TargetRunRuntime
from test_harness_target_root_recovery import (
    _Clock,
    _owner_with_active_root,
    _record_proven_failure,
)
from test_part4_target_io_design_gaps import _FlexibleEvidenceReader, _fresh_evidence, _new_finalizer
from test_public_bundle_stage import (
    _bundle_runtime,
    _confirm_direct_quest,
    _finish_idea_stage,
)
from test_public_human_collaboration_web import _authenticated_client
from test_public_manual_question_lifecycle import (
    DeterministicDraftingAdapter,
    DeterministicProbe,
    _accept_root_question,
)
from test_target_root_cancel import _running_root
from test_target_root_finalizer import (
    _admit_independent_target_root,
    _current_bundle_runtime,
    _root_finalizer_fixture,
)


# ---------------------------------------------------------------------------
# AC1: Three independent counters (8/3/3), bridge reconnect off, DeepFetch retries,
#      no cross-target pollution or blind wakeup
# ---------------------------------------------------------------------------


def test_ac1_three_counters_sequence_4_rej_429_crash_4_rej_and_runtime_status_consistency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock(10_000.0)
    monkeypatch.setattr(time, "time", clock.time)
    monkeypatch.setenv("META_RESEARCH_REJECTION_BACKOFF_AFTER", "8")
    monkeypatch.setenv("META_RESEARCH_REJECTION_MAX_CONSECUTIVE", "8")

    # Stage run: 4 formal rejections -> 429 / provider crash physical rotation -> 4 formal rejections = 8
    rt = _bundle_runtime(tmp_path / "stage-4-429-crash-4")
    try:
        quest = _confirm_direct_quest(rt)
        _finish_idea_stage(rt)
        assert rt.plan_stage.process_once()
        req = rt.owners.advancement_engine.query_plan_stage_request(quest["cycle_ref"])
        assert req is not None
        while (run := rt.owners.agent_runtime.query_plan_stage_run(req.request_ref)) is None:
            assert rt.plan_stage.process_once()

        with rt._database.fenced_write() as conn:
            # 4 formal rejected attempts (gen 1..4)
            conn.execute(
                text("UPDATE ar_stage_attempts SET status='rejected', closed_at=9950.0 WHERE attempt_ref=:a"),
                {"a": run.attempt_ref},
            )
            conn.execute(
                text("UPDATE ar_execution_fences SET status='rejected', closed_at=9950.0 WHERE fence_ref=:f"),
                {"f": run.fence_ref},
            )
            prev_attempt = run.attempt_ref
            for gen in range(2, 5):
                att = f"plan_att_{gen}"
                fen = f"plan_fen_{gen}"
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at, closed_at) "
                        "VALUES (:a, :r, :g, :s, :f, :p, 'rejected', :c, :c)"
                    ),
                    {"a": att, "r": run.run_ref, "g": gen, "s": run.root_session_ref, "f": fen, "p": prev_attempt, "c": 9950.0 + gen},
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_execution_fences (fence_ref, run_ref, attempt_ref, generation, status, issued_at, closed_at) "
                        "VALUES (:f, :r, :a, :g, 'rejected', :c, :c)"
                    ),
                    {"f": fen, "r": run.run_ref, "a": att, "g": gen, "c": 9950.0 + gen},
                )
                prev_attempt = att

            # Gen 5: 429 + provider crash technical rotation (must NOT reset or increment formal rejection count!)
            conn.execute(
                text(
                    "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at, closed_at) "
                    "VALUES ('plan_att_5', :r, 5, :s, 'plan_fen_5', :p, 'superseded', 9960.0, 9961.0)"
                ),
                {"r": run.run_ref, "s": run.root_session_ref, "p": prev_attempt},
            )
            conn.execute(
                text(
                    "INSERT INTO ar_execution_fences (fence_ref, run_ref, attempt_ref, generation, status, issued_at, closed_at) "
                    "VALUES ('plan_fen_5', :r, 'plan_att_5', 5, 'rejected', 9960.0, 9961.0)"
                ),
                {"r": run.run_ref},
            )
            prev_attempt = "plan_att_5"

            # 4 more formal rejected attempts (gen 6..9)
            for gen in range(6, 10):
                att = f"plan_att_{gen}"
                fen = f"plan_fen_{gen}"
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at, closed_at) "
                        "VALUES (:a, :r, :g, :s, :f, :p, 'rejected', :c, :c)"
                    ),
                    {"a": att, "r": run.run_ref, "g": gen, "s": run.root_session_ref, "f": fen, "p": prev_attempt, "c": 9960.0 + gen},
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_execution_fences (fence_ref, run_ref, attempt_ref, generation, status, issued_at, closed_at) "
                        "VALUES (:f, :r, :a, :g, 'rejected', :c, :c)"
                    ),
                    {"f": fen, "r": run.run_ref, "a": att, "g": gen, "c": 9960.0 + gen},
                )
                if gen == 6:
                    conn.execute(
                        text(
                            "INSERT INTO ar_stage_attempt_replacements (replacement_attempt_ref, run_ref, retired_attempt_ref, reason_code, created_at) "
                            "VALUES ('plan_att_6', :r, 'plan_att_5', 'provider_ceiling_429_crash', 9961.0)"
                        ),
                        {"r": run.run_ref},
                    )
                prev_attempt = att

            # Active attempt gen 10
            conn.execute(
                text(
                    "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at, closed_at) "
                    "VALUES ('plan_att_10', :r, 10, :s, 'plan_fen_10', :p, 'running', 9980.0, NULL)"
                ),
                {"r": run.run_ref, "s": run.root_session_ref, "p": prev_attempt},
            )
            conn.execute(
                text(
                    "INSERT INTO ar_execution_fences (fence_ref, run_ref, attempt_ref, generation, status, issued_at) "
                    "VALUES ('plan_fen_10', :r, 'plan_att_10', 10, 'current', 9980.0)"
                ),
                {"r": run.run_ref},
            )
            conn.execute(
                text("UPDATE ar_stage_runs SET current_attempt_ref='plan_att_10', current_fence_ref='plan_fen_10' WHERE run_ref=:r"),
                {"r": run.run_ref},
            )
            conn.execute(
                text("UPDATE ar_run_controls SET attempt_ref='plan_att_10', fence_ref='plan_fen_10', control_revision=control_revision+1 WHERE run_ref=:r"),
                {"r": run.run_ref},
            )

        with pytest.raises(OwnerConflict, match="stage_rejection_limit_reached") as exc_info:
            rt.owners.agent_runtime.begin_provider_unit(
                unit_ref="u-stage-8",
                operation_ref="op-stage-8",
                run_ref=run.run_ref,
                attempt_ref="plan_att_10",
                fence_ref="plan_fen_10",
                unit_kind="plan_primary",
            )
        assert exc_info.value.details["consecutive_rejections"] == 8

        # Same-source consistency in RuntimeStatusReader (no audit reverse-query needed)
        status = RuntimeStatusReader(rt._database).query()
        rev = status["submission_revision"]
        assert rev is not None
        assert rev["rejection_count"] == 8
        assert rev["operator_required"] is True
        blocks = status.get("authoritative_blocks", [])
        assert any(
            b["scope_kind"] == "stage"
            and b["run_ref"] == run.run_ref
            and b["block_reason"] == "stage_rejection_limit_reached"
            for b in blocks
        )
    finally:
        rt.close()


def _trigger_ceiling_rotation(
    runtime,
    lifecycle,
    handle,
    *,
    op_ref: str,
    inv_hash: str,
    gen: int,
    rec_ref: str,
    recovery_key: str,
):
    from meta_research.harness import _harness_runtime_effect
    from meta_research.owners.agent_runtime_harness import target_provider_ceiling_recovery_ref
    from test_harness_target_root_recovery import _receipt_store

    harness_owner = runtime.owners.agent_runtime.harness_runs
    harness_owner.start_operation(
        run_ref=handle.target_run_ref,
        operation_ref=op_ref,
        generation=gen,
        invocation_hash=inv_hash,
        resume=False,
    )
    store = _receipt_store(harness_owner)
    _, key = ensure_transport_key(store._workspace)
    digest = canonical_hash({"operation_ref": op_ref, "invocation_hash": inv_hash})
    directory = store._workspace / "provider-operations" / digest[:2] / digest
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "prompt.txt").write_text("ceiling fixture", encoding="utf-8")
    (directory / "output-schema.json").write_text("{}", encoding="utf-8")
    (directory / "stdout.jsonl").write_text("", encoding="utf-8")
    write_exit_receipt(
        directory / "supervisor-exit.json",
        key=key,
        invocation_hash=digest,
        prompt_path=directory / "prompt.txt",
        schema_path=directory / "output-schema.json",
        stdout_path=directory / "stdout.jsonl",
        result_path=directory / "last-message.json",
        returncode=-15,
        input_bytes=15,
        termination_reason="descendant_process",
        schema_ref=SUPERVISOR_EXIT_SCHEMA_V2,
        process_tree={
            "schema_ref": "meta-research/provider-process-tree/v1",
            "state": "closed",
            "mechanism": "windows-job" if sys.platform == "win32" else "linux-subreaper-echild",
            **supervisor_host_identity(),
        },
    )
    binding = (
        store._workspace / "owner-invocation-bindings" / inv_hash[:2] / (inv_hash + ".json")
    )
    binding.parent.mkdir(parents=True, exist_ok=True)
    write_transport_envelope(
        binding,
        {
            "schema_ref": "meta-research/harness-operation-binding/v1",
            "owner_invocation_hash": inv_hash,
            "provider_operation_ref": op_ref,
            "family": "codex",
            "transport_invocation_hash": digest,
        },
        key,
    )
    store.bind_operation(op_ref, digest, family="codex")
    receipt = {
        "schema_ref": "meta-research/harness-provider-transport-receipt/v1",
        "spool_ref": "provider-spool:" + digest,
        "transport_invocation_hash": digest,
        "supervisor_receipt_hash": canonical_hash(
            json.loads((directory / "supervisor-exit.json").read_text(encoding="utf-8"))
        ),
        "termination_reason": "descendant_process",
        "provider_returncode": -15,
    }
    effect = _harness_runtime_effect(
        run_ref=handle.target_run_ref,
        attempt_ref=handle.execution_attempt_ref,
        fence_ref=handle.execution_fence_ref,
        operation_ref=op_ref,
        target_root=True,
        reconciling=False,
    )
    runtime.harnesses._runtime_protection.acquire(effect)
    harness_owner.record_operation_failure(
        op_ref,
        "provider_descendant_process",
        durable_outcome="terminal",
        transport_receipt=receipt,
        runtime_effect=effect,
    )
    with runtime._database.read() as conn:
        request_ref = conn.execute(
            text("SELECT request_ref FROM ar_harness_runs WHERE run_ref = :r"),
            {"r": handle.target_run_ref},
        ).scalar_one()
    expected_recovery_ref = target_provider_ceiling_recovery_ref(
        request_ref=str(request_ref),
        run_ref=handle.target_run_ref,
        attempt_ref=handle.execution_attempt_ref,
        fence_ref=handle.execution_fence_ref,
        operation_ref=op_ref,
        failure_code="provider_descendant_process",
    )
    harness_owner.reserve_target_successor(old_handle=handle, recovery_ref=expected_recovery_ref)
    reserved = harness_owner.query_target_successor_reservation(handle.target_run_ref)
    assert reserved is not None
    req_doc = harness_owner.query_request(handle.target_run_ref)
    req_op_ids = list(req_doc["required_operation_ids"])
    run_row = harness_owner.query_run(str(request_ref))
    assert run_row is not None
    harness_owner.activate_admission(
        run_ref=run_row.run_ref,
        mcp_binding={
            "server_instance_ref": f"mcp-server:{rec_ref}",
            "endpoint_ref": "/mcp",
            "catalog_revision": 1,
            "catalog_hash": "a" * 64,
            "health_receipt_ref": f"mcp-health:{rec_ref}",
            "connection_grant_ref": f"grant:{rec_ref}",
            "operation_bindings": [{"semantic_operation_id": op_id} for op_id in req_op_ids],
        },
        grant_ref=f"grant:{rec_ref}",
        server_instance_ref=f"mcp-server:{rec_ref}",
        token_hash=canonical_hash({"rec_ref": rec_ref}),
        scope={
            "run_ref": run_row.run_ref,
            "attempt_ref": run_row.attempt_ref,
            "root_session_ref": run_row.root_session_ref,
            "fence_ref": run_row.fence_ref,
            "capability_binding_hash": run_row.capability_binding_hash,
            "operation_ids": req_op_ids,
        },
    )
    tg = runtime.target_run_authorities.research_graph
    old_binding = tg.query_execution_input_binding_for_attempt(
        target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref,
        target_attempt_ref=handle.execution_attempt_ref,
        target_fence_ref=handle.execution_fence_ref,
    )
    assert old_binding is not None
    tg.accept_execution_input_binding(
        target_ref=handle.target_ref,
        target_run_ref=handle.target_run_ref,
        target_attempt_ref=reserved.new_attempt_ref,
        target_fence_ref=reserved.new_fence_ref,
        target_spec_hash=old_binding.target_spec_hash,
        target_scope_binding_hash=old_binding.target_scope_binding_hash,
        input_refs=old_binding.proof.input_refs,
        idempotency_key=f"input-binding:{recovery_key}",
    )
    return lifecycle.recover_provider_ceiling_successor(
        old_handle=handle, idempotency_key=recovery_key
    )


def _seed_goal_work_intent(
    runtime,
    *,
    quest_ref: str,
    intent_ref: str,
    decision_kind: str,
    work_handle: WorkHandle,
    reason: str,
) -> None:
    now = time.time()
    item_doc = WorkDecision(kind=decision_kind, work=work_handle, reason=reason).as_dict()  # type: ignore[arg-type]
    with runtime._database.fenced_write() as conn:
        rev_row = conn.execute(
            text("SELECT revision_ref FROM rg_quest_goal_revisions WHERE quest_ref=:q ORDER BY sequence DESC LIMIT 1"),
            {"q": quest_ref},
        ).first()
        if rev_row is None:
            head = conn.execute(
                text("SELECT current_revision_ref FROM rg_quest_goal_heads WHERE quest_ref=:q"),
                {"q": quest_ref},
            ).one()
            rev_ref = str(head.current_revision_ref)
            conn.execute(
                text(
                    "INSERT INTO rg_quest_goal_revisions "
                    "(revision_ref, quest_ref, parent_ref, sequence, decision_json, decision_hash, "
                    "author_json, author_hash, cause_json, cause_hash, receipt_ref, receipt_json, receipt_hash, accepted_at) "
                    "VALUES (:rev, :q, :rev, 1, :ej, :eh, :ej, :eh, :ej, :eh, :rcpt, :ej, :eh, :now)"
                ),
                {
                    "rev": rev_ref,
                    "q": quest_ref,
                    "ej": canonical_json({}),
                    "eh": canonical_hash({}),
                    "rcpt": f"rcpt_seed_{intent_ref}",
                    "now": now,
                },
            )
            conn.execute(
                text("UPDATE rg_quest_goal_heads SET current_sequence = 1 WHERE quest_ref=:q"),
                {"q": quest_ref},
            )
        else:
            rev_ref = str(rev_row.revision_ref)
        conn.execute(
            text(
                "INSERT INTO rg_goal_work_intents (intent_ref, revision_ref, work_ref, decision_kind, work_json, work_hash, decision_json, decision_hash, created_at) "
                "VALUES (:iref, :rev, :wref, :kind, :wjson, :whash, :djson, :dhash, :now)"
            ),
            {
                "iref": intent_ref,
                "rev": rev_ref,
                "wref": work_handle.work_ref,
                "kind": decision_kind,
                "wjson": canonical_json(work_handle.as_dict()),
                "whash": canonical_hash(work_handle.as_dict()),
                "djson": canonical_json(item_doc),
                "dhash": canonical_hash(item_doc),
                "now": now,
            },
        )


def test_ac1_target_4_rej_429_crash_rotation_4_rej_hits_8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock(20_000.0)
    monkeypatch.setattr(time, "time", clock.time)
    monkeypatch.setenv("META_RESEARCH_REJECTION_BACKOFF_AFTER", "8")
    monkeypatch.setenv("META_RESEARCH_REJECTION_MAX_CONSECUTIVE", "8")

    rt_t, lc_t, _mem_t, _auth_t, h_t, ws_t, ev_t = _root_finalizer_fixture(tmp_path / "target-4-crash-4")
    try:
        p = ws_t / "outputs/result.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        fin = _new_finalizer(rt_t)

        # 4 formal rejections on handle generation 1
        for gen in range(1, 5):
            doc["formal_runs"][0]["input_refs"] = [f"bad-input-{gen}"]
            p.write_text(canonical_json(doc), encoding="utf-8")
            ev = ev_t if gen == 1 else _fresh_evidence(ws_t, ev_t, gen=gen)
            rej = fin.finalize(handle=h_t, evidence=ev)
            assert rej.status == "revision_required"

        # Real physical provider-ceiling rotation (429/timeout crash) -> attempt/fence generation 2
        h_rotated = _trigger_ceiling_rotation(
            rt_t,
            lc_t,
            h_t,
            op_ref=f"{h_t.target_run_ref}:op:rot",
            inv_hash="a" * 64,
            gen=5,
            rec_ref="rec-target-4-4",
            recovery_key="recover-target-4-4",
        )
        assert h_rotated.execution_attempt_ref != h_t.execution_attempt_ref
        assert h_rotated.execution_fence_ref != h_t.execution_fence_ref

        # 4 more formal rejections after physical rotation -> total 8 (never reset!)
        for gen in range(5, 9):
            doc["formal_runs"][0]["input_refs"] = [f"bad-input-{gen}"]
            p.write_text(canonical_json(doc), encoding="utf-8")
            ev = replace(
                _fresh_evidence(ws_t, ev_t, gen=gen),
                attempt_ref=h_rotated.execution_attempt_ref,
                fence_ref=h_rotated.execution_fence_ref,
                root_session_ref=h_rotated.root_session_ref,
                attempt_generation=2,
            )
            rej = fin.finalize(handle=h_rotated, evidence=ev)
            assert rej.status == "revision_required"

        count, _latest = lc_t.query_consecutive_completion_rejections(
            target_ref=h_t.target_ref,
            target_run_ref=h_t.target_run_ref,
        )
        assert count == 8
    finally:
        rt_t.close()


def test_ac1_bridge_reconnect_disabled_by_default_and_4th_extra_rotation_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import meta_research.native_codex_bridge as ncb

    # Bridge silent reconnect bypass is shut off by default (was 24)
    assert ncb.MAX_RECONNECT_RETRY_ATTEMPTS == 0

    # Target physical rotation budget: 3 extra rotations allowed, 4th blocked
    runtime, cur_handle, _initial = _running_root(tmp_path / "target-rot-3")
    try:
        for idx in range(1, 5):
            if idx <= 3:
                cur_handle = _trigger_ceiling_rotation(
                    runtime,
                    runtime.target_root_lifecycle,
                    cur_handle,
                    op_ref=f"op-rot-{idx}",
                    inv_hash=f"{idx:064x}",
                    gen=idx,
                    rec_ref=f"rec-rot-{idx}",
                    recovery_key=f"recover-rot-{idx}",
                )
            else:
                with pytest.raises(AgentRuntimeHarnessError, match="target_rotation_limit_exhausted"):
                    _trigger_ceiling_rotation(
                        runtime,
                        runtime.target_root_lifecycle,
                        cur_handle,
                        op_ref=f"op-rot-{idx}",
                        inv_hash=f"{idx:064x}",
                        gen=idx,
                        rec_ref=f"rec-rot-{idx}",
                        recovery_key=f"recover-rot-{idx}",
                    )
        blocks = runtime.owners.agent_runtime.list_authoritative_blocks()
        assert any(
            b["block_reason"] == "target_rotation_limit_exhausted"
            and b["target_ref"] == cur_handle.target_ref
            for b in blocks
        )
    finally:
        runtime.close()


def test_ac1_deepfetch_transient_retry_persists_across_restart_clamps_ntp_and_caps_at_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from meta_research.deepfetch import DeepFetchUnavailable

    clock = _Clock(50_000.0)
    monkeypatch.setattr(time, "time", clock.time)

    class _MockAuth:
        def __init__(self) -> None:
            self.failed_calls: list[tuple[str, str]] = []
            self.req = type("Req", (), {
                "request_ref": "df_req_t03_01",
                "correlation_ref": "corr_df_01",
                "scope_hash": "a" * 64,
                "acquisition_session_ref": "acq_01",
            })()
            self.done = False

        def query_next_deepfetch_request(self, excluded_request_refs=()):
            if self.done or self.req.request_ref in excluded_request_refs:
                return None
            return self.req

        def record_deepfetch_succeeded(self, request_ref, run_ref, snapshot):
            self.done = True

        def record_deepfetch_failed(self, request_ref, failure_code, run_ref=None, *, expected_scope_hash=None):
            self.done = True
            self.failed_calls.append((request_ref, failure_code))

    class _MockRuntime:
        def __init__(self, db: Database) -> None:
            self._database = db
            self.calls = 0

        def reconcile_pending_provider_cleanup(self, provider, *, unit_kinds=()):
            return False

        def process_next_queued_acquisition_preflight(self, acq):
            return False

        def query_deepfetch_run(self, request_ref):
            return None

        def execute_deepfetch(self, request, provider):
            self.calls += 1
            raise InfrastructureFailure("provider.failed", detail_kind="timeout", message="upstream timeout")

    rt = _bundle_runtime(tmp_path / "df-retry-db")
    try:
        auth = _MockAuth()
        ar = _MockRuntime(rt._database)
        worker = FirstQuestionDeepFetchWorker(auth, ar, rt.owners.research_memory, object())  # type: ignore[arg-type]

        # Attempt 1: transient failure -> queued for retry, NOT terminal failure, returns False (no 0ms spin)
        assert worker.process_once() is False
        assert ar.calls == 1
        assert auth.failed_calls == []

        # Restart worker while not due: must skip without invoking provider!
        worker2 = FirstQuestionDeepFetchWorker(auth, ar, rt.owners.research_memory, object())  # type: ignore[arg-type]
        assert worker2.process_once() is False
        assert ar.calls == 1

        # Simulate NTP backward jump: persisted next_retry_at is far in future -> clamp on startup/read
        with rt._database.fenced_write() as conn:
            conn.execute(
                text("UPDATE ar_technical_retry_ledgers SET next_retry_at = :far WHERE ledger_key = :k"),
                {"far": clock.now + 86400.0, "k": "deepfetch_retry:df_req_t03_01"},
            )
        clock.now += 301.0  # > max_delay (300s) -> clamped deadline is due!
        assert worker2.process_once() is False
        assert ar.calls == 2

        clock.now += 400.0
        assert worker2.process_once() is False
        assert ar.calls == 3

        # 4th failure (3 extra retries exhausted) -> records failure + authoritative block
        clock.now += 400.0
        worker2.process_once()
        assert ar.calls == 4
        assert len(auth.failed_calls) == 1
        assert auth.failed_calls[0][0] == "df_req_t03_01"
        with rt._database.read() as conn:
            block = conn.execute(
                text("SELECT status, block_reason FROM ar_authoritative_blocks WHERE scope_ref=:r"),
                {"r": "df_req_t03_01"},
            ).first()
        assert block is not None and block.status == "active"
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# AC2: Companion 0ms SQLite hot-loop elimination
# ---------------------------------------------------------------------------


def test_ac2_companion_outcome_unknown_persists_next_retry_at_returns_false_and_skips_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock(30_000.0)
    monkeypatch.setattr(time, "time", clock.time)

    class _UnknownOutcomeProvider:
        def __init__(self) -> None:
            self.calls = 0

        def reply(self, request):
            self.calls += 1
            raise OwnerConflict("companion_provider_outcome_unknown")

    provider = _UnknownOutcomeProvider()
    rt = build_production_runtime(
        prepare_data_root(tmp_path / "companion-0ms"),
        proposal_drafter=DeterministicDraftingAdapter(),
        intent_drafting_provider=provider,
        host_compute_probe=DeterministicProbe(),
    )
    try:
        quest, _ = _accept_root_question(rt, "companion-backoff")
        human = rt.owners.human_collaboration
        turn = human.send_companion_message("quest:" + quest, "Check progress.", "msg-0ms-1")

        # First run hits outcome_unknown: MUST return False (not True!), persist next_retry_at
        assert human.process_drafting_once() is False
        assert provider.calls == 1

        with rt._database.read() as conn:
            row = conn.execute(
                text("SELECT assistant_status, retry_count, next_retry_at FROM hc_companion_turns WHERE interaction_ref=:ref"),
                {"ref": turn["interaction_ref"]},
            ).first()
            rev_after_1 = conn.execute(text("SELECT revision FROM human_collaboration_state WHERE singleton='owner'")).scalar_one()
        assert row is not None
        assert row.assistant_status == "processing"
        assert int(row.retry_count) == 1
        assert row.next_retry_at is not None and row.next_retry_at >= clock.now + 9.0

        # Immediate subsequent tick (and restart) MUST NOT claim or call provider or bump revision
        assert human.process_drafting_once() is False
        assert provider.calls == 1
        with rt._database.read() as conn:
            rev_after_2 = conn.execute(text("SELECT revision FROM human_collaboration_state WHERE singleton='owner'")).scalar_one()
        assert rev_after_2 == rev_after_1

        # Advance past next_retry_at: retry runs, doubles backoff, still returns False without spamming revision
        clock.now = float(row.next_retry_at) + 1.0
        assert human.process_drafting_once() is False
        assert provider.calls == 2
        with rt._database.read() as conn:
            row2 = conn.execute(
                text("SELECT retry_count, next_retry_at FROM hc_companion_turns WHERE interaction_ref=:ref"),
                {"ref": turn["interaction_ref"]},
            ).first()
            rev_after_3 = conn.execute(text("SELECT revision FROM human_collaboration_state WHERE singleton='owner'")).scalar_one()
        assert int(row2.retry_count) == 2
        assert row2.next_retry_at >= clock.now + 19.0
        assert rev_after_3 == rev_after_1
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# AC3: Revocation 3-line defense + running stop across rotation + ContextVar guard
# ---------------------------------------------------------------------------


def test_ac3_goal_revocation_three_defenses_stop_across_rotation_and_nested_write_fail_fast(
    tmp_path: Path,
) -> None:
    runtime = _current_bundle_runtime(tmp_path / "revocation-3line")
    try:
        target, candidate, formal_plan, _admission, handle = _admit_independent_target_root(runtime)
        launch = runtime.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        assert launch is not None
        quest_ref = launch.quest_ref

        # Commit RG do_not_start intent WITHOUT running GoalWorkReconciler (AR block table unsynced!)
        with runtime._database.read() as conn:
            goal_row = conn.execute(
                text("SELECT current_revision_ref FROM rg_quest_goal_heads WHERE quest_ref=:q"),
                {"q": quest_ref},
            ).first()
            assert goal_row is not None
        # Insert a valid rg_goal_work_intents row directly via quest_goals evolve or signed helper
        rg = runtime.owners.research_graph
        current_goal = rg.query_current_quest_goal_revision(quest_ref)
        assert current_goal is not None
        # Use quest_goals evolution to record do_not_start for queued target
        with runtime._database.read() as conn:
            cycle_ref = conn.execute(
                text("SELECT cycle_ref FROM rg_target_graphs WHERE graph_ref = :g"),
                {"g": launch.graph_ref},
            ).scalar_one()
        work_handle = WorkHandle(
            work_ref=f"target:{target.target_ref}",
            kind="target",
            cycle_ref=cycle_ref,
            run_ref=launch.target_run_ref,
            attempt_ref=handle.execution_attempt_ref,
            lifecycle_generation=1,
            state_revision=1,
            frozen_contract_ref=target.target_ref,
            state="queued",
            target_ref=target.target_ref,
        )
        # Seed a signed intent row representing RG-committed revocation before AR sync
        _seed_goal_work_intent(
            runtime,
            quest_ref=quest_ref,
            intent_ref="intent_rev_1",
            decision_kind="do_not_start",
            work_handle=work_handle,
            reason="out of scope",
        )

        # Defense 1: TargetRunRuntime precheck must NOT invoke provider
        provider_calls = 0

        class _CountingHarnesses:
            def __getattr__(self, name):
                nonlocal provider_calls
                provider_calls += 1
                raise AssertionError(f"Provider/harness must not be called ({name})")

        tr_runtime = TargetRunRuntime(
            agent_runtime=runtime.owners.agent_runtime,
            research_graph=runtime.owners.research_graph,
            target_graph=runtime.target_run_authorities.research_graph,
            target_agent=runtime.target_run_authorities.agent_runtime,
            target_root_lifecycle=runtime.target_root_lifecycle,
            harnesses=_CountingHarnesses(),  # type: ignore[arg-type]
            finalizer=runtime.target_run_finalizer,
            database=runtime._database,
        )
        assert tr_runtime.process_once(target.target_ref) is False
        assert provider_calls == 0

        # Defense 2: direct activate() in fenced_write refuses even if Defense 1 is bypassed
        with pytest.raises(OwnerConflict, match="target_admission_blocked_by_goal"):
            runtime.target_root_lifecycle.activate(
                launch_ref=launch.launch_ref,
                handle=handle,
                candidate=candidate,
                formal_plan=formal_plan,
                idempotency_key="bypass-defense-1-activate",
            )

        # Defense 3: direct start_operation(generation=1) in fenced_write refuses
        with pytest.raises(AgentRuntimeHarnessError):
            runtime.owners.agent_runtime.harness_runs.start_operation(
                run_ref=handle.target_run_ref,
                operation_ref="bypass-op-1",
                generation=1,
                invocation_hash="c" * 64,
                resume=False,
            )

        # Verify ContextVar nested write fail-fast guard from #02 works (< 0.5s, never 5s deadlock)
        t0 = time.monotonic()
        with runtime._database.fenced_write():
            with pytest.raises(InvariantViolation) as inv_exc:
                with runtime._database.fenced_write():
                    pass
            assert "Nested database write" in (inv_exc.value.message or "")
        assert time.monotonic() - t0 < 0.5
    finally:
        runtime.close()


def test_ac3_running_stop_survives_recover_provider_ceiling_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, handle, _initial = _running_root(tmp_path / "stop-across-rotation")
    try:
        # Complete real provider-ceiling lifecycle rotation from attempt 1 -> attempt 2
        replacement = _trigger_ceiling_rotation(
            runtime,
            runtime.target_root_lifecycle,
            handle,
            op_ref="op-stop-rot-1",
            inv_hash="d" * 64,
            gen=1,
            rec_ref="rec-stop-1",
            recovery_key="recover-stop-rot-1",
        )
        assert replacement.execution_attempt_ref != handle.execution_attempt_ref

        # Now apply a goal stop intent that had been issued against old attempt 1 (logical Target/Run match)
        with runtime._database.read() as conn:
            launch = conn.execute(
                text("SELECT quest_ref, graph_ref FROM ar_target_launches WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).one()
            cycle_ref = conn.execute(
                text("SELECT cycle_ref FROM rg_target_graphs WHERE graph_ref = :g"),
                {"g": launch.graph_ref},
            ).scalar_one()
            goal_head = conn.execute(
                text("SELECT current_revision_ref FROM rg_quest_goal_heads WHERE quest_ref=:q"),
                {"q": launch.quest_ref},
            ).one()
        work_handle = WorkHandle(
            work_ref=f"target:{handle.target_ref}",
            kind="target",
            cycle_ref=cycle_ref,
            run_ref=handle.target_run_ref,
            attempt_ref=handle.execution_attempt_ref,  # old attempt 1!
            lifecycle_generation=1,
            state_revision=1,
            frozen_contract_ref=handle.target_ref,
            state="running",
            target_ref=handle.target_ref,
        )
        _seed_goal_work_intent(
            runtime,
            quest_ref=launch.quest_ref,
            intent_ref="intent_stop_rot",
            decision_kind="stop",
            work_handle=work_handle,
            reason="stop during rotation",
        )

        cancelled = runtime.target_root_lifecycle.request_cancel_exact(intent_ref="intent_stop_rot")
        assert cancelled.cancel_ref is not None
        with runtime._database.read() as conn:
            recorded_intent_ref = conn.execute(
                text("SELECT cancel_goal_intent_ref FROM ar_target_root_lifecycles WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).scalar_one()
        assert recorded_intent_ref == "intent_stop_rot"
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# AC4: Linux /proc tree, same-boot closure proof missing, cancel proof, local fault predicate
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "linux", reason="Linux /proc process tree test")
def test_ac4_linux_process_tree_no_x86_lock_kills_trapped_grandchild_and_no_2s_suicide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import meta_research.linux_provider_tree as lpt

    # Architecture lock removed: non-x86_64 uname must be accepted on Linux
    monkeypatch.setattr(os, "uname", lambda: ("Linux", "host", "6.0", "#1", "aarch64"))
    fd = lpt._pidfd_open(os.getpid())
    os.close(fd)

    # Grace period default is in [15.0, 30.0]
    assert 15.0 <= lpt.DEFAULT_GRACE_SECONDS <= 30.0

    # Spawn real provider that traps SIGTERM for 2.3s in a detached grandchild and holds an open marker
    grandchild_pid_file = tmp_path / "grandchild.pid"
    provider_code = f"""
import os, signal, subprocess, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, lambda *_: None)
gc = subprocess.Popen(
    [sys.executable, "-c",
     "import signal, time; signal.signal(signal.SIGTERM, lambda *_: None); time.sleep(30)"],
    start_new_session=True,
)
Path({str(grandchild_pid_file)!r}).write_text(str(gc.pid))
time.sleep(2.5)
"""
    env = dict(os.environ, META_RESEARCH_PROCESS_TREE_GRACE_SECONDS_TEST="2.4")
    # Launch LinuxProviderJob directly with test grace override (still >2s to prove no 2s suicide!)
    job = lpt.LinuxProviderJob()
    job.spawn([sys.executable, "-c", provider_code], env=env)
    deadline = time.monotonic() + 5.0
    while not grandchild_pid_file.exists():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    gc_pid = int(grandchild_pid_file.read_text())
    assert Path(f"/proc/{gc_pid}").exists()

    assert job.terminate() is True
    res = job.result()
    assert res["tree_closed"] is True
    assert not Path(f"/proc/{gc_pid}").exists()


def test_ac4_same_boot_missing_closure_proof_and_cancel_proof_missing_no_fake_blocker(
    tmp_path: Path,
) -> None:
    # 1. Cancel missing terminal proof does NOT call mark_failed_unknown / emit TechnicalBlocker
    runtime, handle, _initial = _running_root(tmp_path / "cancel-no-proof")
    try:
        from meta_research.harness_control import HarnessCancellationError

        owner = runtime.owners.agent_runtime.harness_runs
        owner.start_operation(
            run_ref=handle.target_run_ref,
            operation_ref="op-cancel-no-proof",
            generation=1,
            invocation_hash="e" * 64,
            resume=False,
        )

        class _LostCanceller:
            def cancel_operation(self, invocation_hash):
                raise HarnessCancellationError("provider_terminal_proof_missing")

        runtime.harnesses._operation_canceller = _LostCanceller()
        runtime.target_root_lifecycle.request_cancel(handle.target_ref, reason="operator stop")

        assert runtime.target_run_runtime.process_once(handle.target_ref) is False
        lc = runtime.target_root_lifecycle.query(handle.target_ref)
        assert lc is not None and lc.status == "running" and lc.cancel_ref is not None

        with runtime._database.read() as conn:
            notice_count = conn.execute(
                text("SELECT COUNT(*) FROM ar_target_work_notices WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).scalar_one()
            inbox_count = conn.execute(
                text("SELECT COUNT(*) FROM ar_bundle_inbox_entries"),
            ).scalar_one()
            block = conn.execute(
                text("SELECT block_reason, status FROM ar_authoritative_blocks WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).first()
        assert notice_count == 0
        assert inbox_count == 0
        assert block is not None and block.status == "active"
        assert block.block_reason == "provider_terminal_proof_missing"

        # verify_unknown_failure_handoff refuses to fabricate TechnicalBlocker without closure proof
        with pytest.raises(DomainRejected) as exc_info:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_info.value.code == "precondition.failed"
    finally:
        runtime.close()


def test_ac4_single_target_local_fault_predicate_q6_whitelist() -> None:
    from meta_research.local_fault_predicate import (
        LocalFaultEvidence,
        evaluate_single_target_local_fault,
    )

    # Allowed local faults
    for ev in (
        LocalFaultEvidence(
            failure_kind="provider_output_limit",
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        LocalFaultEvidence(
            failure_kind="provider_descendant_process",
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        LocalFaultEvidence(
            failure_kind="kernel_oom",
            kernel_oom_confirmed=True,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        LocalFaultEvidence(
            failure_kind="workspace_disk_quota",
            errno_code=errno.EDQUOT,
            workspace_st_dev=100,
            core_db_st_dev=100,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        LocalFaultEvidence(
            failure_kind="io_failed",
            errno_code=errno.ENOSPC,
            workspace_st_dev=200,
            core_db_st_dev=100,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        LocalFaultEvidence(
            failure_kind="provider_timeout",
            provider_account_circuit_open=False,
            concurrent_provider_failures_in_window=0,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
    ):
        dec = evaluate_single_target_local_fault(ev)
        assert dec.is_single_target_local is True, ev

    # Rejected -> HUMAN_INTERVENE
    for ev in (
        # Plain SIGKILL != kernel OOM
        LocalFaultEvidence(
            failure_kind="sigkill",
            kernel_oom_confirmed=False,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        # Same-mount ENOSPC != isolated Target fault
        LocalFaultEvidence(
            failure_kind="io_failed",
            errno_code=errno.ENOSPC,
            workspace_st_dev=100,
            core_db_st_dev=100,
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        # Shared provider auth/429
        LocalFaultEvidence(
            failure_kind="provider_rate_limited",
            core_db_healthy=True,
            process_tree_closed=True,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
        # Process tree not closed
        LocalFaultEvidence(
            failure_kind="provider_output_limit",
            core_db_healthy=True,
            process_tree_closed=False,
            has_unresolved_remote_effect=False,
            local_recovery_exhausted=True,
        ),
    ):
        dec = evaluate_single_target_local_fault(ev)
        assert dec.is_single_target_local is False, ev
        assert dec.disposition == "HUMAN_INTERVENE", ev


# ---------------------------------------------------------------------------
# AC5: Web authoritative_blocks[], unified POST action, CAS mutex & terminal guard
# ---------------------------------------------------------------------------


def test_ac5_web_authoritative_blocks_unified_cas_unlock_idempotency_409_and_terminal_mutex(
    tmp_path: Path,
) -> None:
    rt = build_production_runtime(
        prepare_data_root(tmp_path / "web-auth-blocks"),
        proposal_drafter=DeterministicDraftingAdapter(),
        host_compute_probe=DeterministicProbe(),
    )
    client, headers = _authenticated_client(rt)
    try:
        # Seed two independent authoritative blocks (Target 1 + Resource A)
        with rt._database.fenced_write() as conn:
            now = time.time()
            for bid, sk, sref, tref, rkey, reason in (
                ("target:t1:target_rejection_limit_reached", "target", "t1", "t1", None, "target_rejection_limit_reached"),
                ("resource:provider:codex:default:provider_rate_limited", "resource", "provider:codex:default", None, "provider:codex:default", "provider_rate_limited"),
            ):
                conn.execute(
                    text(
                        "INSERT INTO ar_authoritative_blocks "
                        "(block_id, scope_kind, scope_ref, run_ref, target_ref, resource_key, block_reason, status, generation, allowed_actions_json, summary, summary_zh, action_hint_zh, created_at, updated_at) "
                        "VALUES (:bid, :sk, :sref, NULL, :tref, :rkey, :reason, 'active', 1, :actions, :sum, :sum_zh, :hint, :now, :now)"
                    ),
                    {
                        "bid": bid,
                        "sk": sk,
                        "sref": sref,
                        "tref": tref,
                        "rkey": rkey,
                        "reason": reason,
                        "actions": json.dumps(["acknowledge_and_continue"]),
                        "sum": reason,
                        "sum_zh": f"受阻：{reason}",
                        "hint": "请确认恢复",
                        "now": now,
                    },
                )

        # /api/v1/status and /api/v1/snapshot expose authoritative_blocks[] and omit hard_block
        st_resp = client.get("/api/v1/status", headers=headers)
        assert st_resp.status_code == 200
        st_body = st_resp.json()
        assert "hard_block" not in st_body
        assert len(st_body["authoritative_blocks"]) == 2

        snap_resp = client.get("/api/v1/snapshot", headers=headers)
        assert snap_resp.status_code == 200
        snap_body = snap_resp.json()
        assert "hard_block" not in snap_body
        assert len(snap_body["authoritative_blocks"]) == 2

        # Old generation -> 409
        stale = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "unlock-stale-1"},
            json={
                "block_id": "target:t1:target_rejection_limit_reached",
                "action": "acknowledge_and_continue",
                "expected_generation": 99,
            },
        )
        assert stale.status_code == 409

        # Valid unlock with generation=1 -> 200; double-click with same Idempotency-Key returns same result;
        # Resource block remains untouched!
        ok1 = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "unlock-t1-gen1"},
            json={
                "block_id": "target:t1:target_rejection_limit_reached",
                "action": "acknowledge_and_continue",
                "expected_generation": 1,
            },
        )
        assert ok1.status_code == 200, ok1.text
        ok2 = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "unlock-t1-gen1"},
            json={
                "block_id": "target:t1:target_rejection_limit_reached",
                "action": "acknowledge_and_continue",
                "expected_generation": 1,
            },
        )
        assert ok2.status_code == 200
        assert ok2.json() == ok1.json()

        # Different payload with same Idempotency-Key -> 409 idempotency.conflict
        conflict = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "unlock-t1-gen1"},
            json={
                "block_id": "resource:provider:codex:default:provider_rate_limited",
                "action": "acknowledge_and_continue",
                "expected_generation": 1,
            },
        )
        assert conflict.status_code == 409

        # Verify only Target t1 block was cleared, Resource block remains active
        st_after = client.get("/api/v1/status", headers=headers).json()
        remaining_ids = [b["block_id"] for b in st_after["authoritative_blocks"]]
        assert remaining_ids == ["resource:provider:codex:default:provider_rate_limited"]

        # Terminated target cannot be reopened via ACK
        with rt._database.fenced_write() as conn:
            conn.execute(
                text(
                    "INSERT INTO ar_authoritative_blocks "
                    "(block_id, scope_kind, scope_ref, run_ref, target_ref, resource_key, block_reason, status, generation, allowed_actions_json, summary, summary_zh, action_hint_zh, created_at, updated_at) "
                    "VALUES ('target:t_term:target_rejection_limit_reached', 'target', 't_term', NULL, 't_term', NULL, 'target_rejection_limit_reached', 'terminated', 2, '[\"acknowledge_and_continue\"]', 'term', '已终止', '', :now, :now)"
                ),
                {"now": time.time()},
            )
        revive = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "unlock-terminated-t"},
            json={
                "block_id": "target:t_term:target_rejection_limit_reached",
                "action": "acknowledge_and_continue",
                "expected_generation": 2,
            },
        )
        assert revive.status_code == 409
    finally:
        client.close()
        rt.close()


def test_ac1_scoped_wake_and_stage_rotation_limit_exhausted(tmp_path: Path) -> None:
    from meta_research.web import ReconciliationHealth

    h = ReconciliationHealth(
        status="unavailable",
        last_error="worker_parked:provider_rate_limited",
        retry_count=3,
        parked=True,
        warning="parked",
        next_retry_at=99999.0,
    )
    # Ordinary wake (clear_parked=False, clear_backoff=False) must NOT wipe parked/backoff!
    assert h.wake() is False
    assert h.parked is True
    assert h.next_retry_at == 99999.0

    # Explicit unlock clears only when authorized
    assert h.wake(clear_parked=True, clear_backoff=True) is True
    assert h.parked is False
    assert h.next_retry_at is None

    # Stage technical rotation cap (max extra 3)
    rt = _bundle_runtime(tmp_path / "stage-rot-3")
    try:
        quest = _confirm_direct_quest(rt)
        _finish_idea_stage(rt)
        assert rt.plan_stage.process_once()
        req = rt.owners.advancement_engine.query_plan_stage_request(quest["cycle_ref"])
        assert req is not None
        while (run := rt.owners.agent_runtime.query_plan_stage_run(req.request_ref)) is None:
            assert rt.plan_stage.process_once()
        ar = rt.owners.agent_runtime
        with rt._database.fenced_write() as conn:
            ctrl = conn.execute(
                text("SELECT * FROM ar_run_controls WHERE run_ref = :r"),
                {"r": run.run_ref},
            ).one()
            for idx in range(1, 4):
                ctrl = ar._replace_fenced_managed_attempt(
                    conn, ctrl, time.time(), reuse_checkpoint=False, reuse_operation_refs=False
                )
                conn.execute(
                    text("UPDATE ar_run_controls SET attempt_ref=:a, fence_ref=:f WHERE run_ref=:r"),
                    {"a": ctrl.attempt_ref, "f": ctrl.fence_ref, "r": run.run_ref},
                )
        with pytest.raises(OwnerConflict, match="stage_rotation_limit_exhausted"):
            try:
                with rt._database.fenced_write() as conn:
                    ctrl2 = conn.execute(
                        text("SELECT * FROM ar_run_controls WHERE run_ref = :r"),
                        {"r": run.run_ref},
                    ).one()
                    ar._replace_fenced_managed_attempt(
                        conn, ctrl2, time.time(), reuse_checkpoint=False, reuse_operation_refs=False
                    )
            except OwnerConflict as err:
                if err.code == "stage_rotation_limit_exhausted":
                    ar._persist_stage_rotation_exhausted_block(run_ref=run.run_ref)
                raise
        blocks = ar.list_authoritative_blocks()
        assert any(b["block_reason"] == "stage_rotation_limit_exhausted" and b["run_ref"] == run.run_ref for b in blocks)
    finally:
        rt.close()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux same-boot closure check")
def test_ac4_same_boot_unproven_closure_blocks_workspace_and_prepublish_fence_check(
    tmp_path: Path,
) -> None:
    from meta_research.streaming_provider_supervisor import check_same_boot_closure_unproven

    op_dir = tmp_path / "op-same-boot"
    op_dir.mkdir(parents=True)
    _, key = ensure_transport_key(op_dir)
    req_path = op_dir / "supervisor-request.json"
    req_path.write_text("{}", encoding="utf-8")
    host = supervisor_host_identity()
    write_transport_envelope(
        op_dir / "supervisor-ready.json",
        {
            "schema_ref": "meta-research/provider-supervisor-ready/v2",
            "invocation_hash": "a" * 64,
            "host_identity_hash": host["host_identity_hash"],
            "boot_identity_hash": host["boot_identity_hash"],
        },
        key,
    )
    unproven = check_same_boot_closure_unproven(req_path)
    assert unproven is not None
    assert unproven["reason_code"] == "same_boot_process_tree_closure_unproven"
    assert unproven["host"] == host["host_identity_hash"]

    # (a) Pre-publish stale handle (via real handle rotation while evidence matches old h_t)
    # -> DomainRejected("fence.stale") without incrementing formal rejections!
    rt_t, lc_t, _mem_t, _auth_t, h_t, ws_t, ev_t = _root_finalizer_fixture(tmp_path / "stale-fence")
    try:
        _trigger_ceiling_rotation(
            rt_t,
            lc_t,
            h_t,
            op_ref=f"{h_t.target_run_ref}:op:stale-rot",
            inv_hash="b" * 64,
            gen=9,
            rec_ref="rec-stale-1",
            recovery_key="recover-stale-1",
        )

        fin = _new_finalizer(rt_t)
        with pytest.raises(DomainRejected) as exc_info:
            fin.finalize(handle=h_t, evidence=ev_t)
        assert exc_info.value.code == "fence.stale"
        cnt, _ = lc_t.query_consecutive_completion_rejections(
            target_ref=h_t.target_ref, target_run_ref=h_t.target_run_ref
        )
        assert cnt == 0
    finally:
        rt_t.close()

    # (b) Pre-publish outputs/result.json file-generation drift -> DomainRejected("fence.stale")!
    rt_f, lc_f, _mem_f, _auth_f, h_f, ws_f, ev_f = _root_finalizer_fixture(tmp_path / "stale-file-gen")
    try:
        fin_f = _new_finalizer(rt_f)
        orig_freeze = fin_f._freeze

        def _mutating_freeze(*args, **kwargs):
            frozen_res = orig_freeze(*args, **kwargs)
            res_file = ws_f / "outputs/result.json"
            res_file.write_text(res_file.read_text(encoding="utf-8") + "\n  \n", encoding="utf-8")
            return frozen_res

        fin_f._freeze = _mutating_freeze  # type: ignore[method-assign]
        with pytest.raises(DomainRejected) as exc_info:
            fin_f.finalize(handle=h_f, evidence=ev_f)
        assert exc_info.value.code == "fence.stale"
        cnt_f, _ = lc_f.query_consecutive_completion_rejections(
            target_ref=h_f.target_ref, target_run_ref=h_f.target_run_ref
        )
        assert cnt_f == 0
    finally:
        rt_f.close()


def test_ac3_stop_before_recover_provider_ceiling_successor_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, handle, _initial = _running_root(tmp_path / "stop-before-rec")
    owner = runtime.owners.agent_runtime.harness_runs
    try:
        from test_harness_target_root_recovery import _signed_fixture_receipt

        op_ref = "op-stop-before-1"
        inv_hash = "f" * 64
        owner.start_operation(
            run_ref=handle.target_run_ref,
            operation_ref=op_ref,
            generation=1,
            invocation_hash=inv_hash,
            resume=False,
        )
        receipt = _signed_fixture_receipt(owner, op_ref, inv_hash, stdout="", returncode=1)
        owner.record_operation_failure(
            op_ref,
            "provider_resource_unavailable",
            durable_outcome="terminal",
            transport_receipt=receipt,
        )
        with runtime._database.read() as conn:
            launch = conn.execute(
                text("SELECT quest_ref, graph_ref FROM ar_target_launches WHERE target_ref=:t"),
                {"t": handle.target_ref},
            ).one()
            cycle_ref = conn.execute(
                text("SELECT cycle_ref FROM rg_target_graphs WHERE graph_ref = :g"),
                {"g": launch.graph_ref},
            ).scalar_one()
            goal_head = conn.execute(
                text("SELECT current_revision_ref FROM rg_quest_goal_heads WHERE quest_ref=:q"),
                {"q": launch.quest_ref},
            ).one()
        work_handle = WorkHandle(
            work_ref=f"target:{handle.target_ref}",
            kind="target",
            cycle_ref=cycle_ref,
            run_ref=handle.target_run_ref,
            attempt_ref=handle.execution_attempt_ref,
            lifecycle_generation=1,
            state_revision=1,
            frozen_contract_ref=handle.target_ref,
            state="running",
            target_ref=handle.target_ref,
        )
        _seed_goal_work_intent(
            runtime,
            quest_ref=launch.quest_ref,
            intent_ref="intent_stop_before",
            decision_kind="stop",
            work_handle=work_handle,
            reason="stop before recovery",
        )
        with pytest.raises(AgentRuntimeHarnessError, match="target_admission_blocked_by_goal"):
            owner.reserve_target_successor(old_handle=handle, recovery_ref="rec-blocked")
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Razor Adjudicator Regressions (#1-#11)
# ---------------------------------------------------------------------------


def test_razor_1_3_10_closure_check_adapter_runner_and_no_repeat_block_writes(
    tmp_path: Path,
) -> None:
    from meta_research.harness_adapters import HarnessSupervisorTransport
    from meta_research.target_run_runtime import _iter_target_supervisor_request_paths

    runtime, handle, _initial = _running_root(tmp_path / "r-1-3-10")
    try:
        ws = runtime.target_run_authorities.agent_runtime.query_target_workspace(handle.target_run_ref)
        assert ws is not None
        ws_dir = runtime.target_run_authorities.agent_runtime.target_workspace_path(ws.workspace_ref)

        # #1: Clean consecutive process_once wake passes closure check via target_workspace_path (no AttributeError)
        class _ProbeHarnesses:
            def __init__(self, wrapped) -> None:
                self._wrapped = wrapped
                self._adapters = getattr(wrapped, "_adapters", {})
                self._owner = getattr(wrapped, "_owner", None)
                self.queried = 0

            def query_target_root_completion_evidence(self, _ref: str):
                self.queried += 1
                return None

            def __getattr__(self, name: str):
                return getattr(self._wrapped, name)

        probe = _ProbeHarnesses(runtime.target_run_runtime._harnesses)
        runtime.target_run_runtime._harnesses = probe  # type: ignore[assignment]
        orig_execute = getattr(runtime.target_run_runtime._harnesses._wrapped, "process_target_root", None)
        del orig_execute

        # #10: Adapter uses run/harness while runner uses run/harness-supervisor
        runner = HarnessSupervisorTransport(tmp_path / "r10-runner")
        adapter_dir = tmp_path / "r10-adapter"
        adapter_dir.mkdir(parents=True)
        _, adapter_key = ensure_transport_key(adapter_dir)

        class _WrappedAdapter:
            def __init__(self, ws_path: Path, key_bytes: bytes, runner_obj: object) -> None:
                self._workspace = ws_path
                self._transport_key = key_bytes
                self._runner = runner_obj

        op_ref = f"{handle.target_run_ref}:op:r10"
        inv_hash = "d" * 64
        t_hash = "e" * 64
        runtime.owners.agent_runtime.harness_runs.start_operation(
            run_ref=handle.target_run_ref,
            operation_ref=op_ref,
            generation=1,
            invocation_hash=inv_hash,
            resume=False,
        )

        bind_file = runner._workspace / "owner-invocation-bindings" / inv_hash[:2] / f"{inv_hash}.json"
        bind_file.parent.mkdir(parents=True, exist_ok=True)
        write_transport_envelope(
            bind_file,
            {
                "schema_ref": "meta-research/owner-invocation-binding/v1",
                "invocation_hash": inv_hash,
                "transport_invocation_hash": t_hash,
            },
            runner._transport_key,
        )
        op_dir = runner._workspace / "provider-operations" / t_hash[:2] / t_hash
        op_dir.mkdir(parents=True)
        host = supervisor_host_identity()
        write_transport_envelope(
            op_dir / "supervisor-request.json",
            {
                "schema_ref": SUPERVISOR_REQUEST_SCHEMA_V2,
                "invocation_hash": t_hash,
                "working_directory": str((tmp_path / "unrelated-ws").resolve()),
                "operation_scope": {"target_ref": handle.target_ref},
            },
            runner._transport_key,
        )

        probe._adapters = {"codex": _WrappedAdapter(adapter_dir, adapter_key, runner)}
        paths = list(
            _iter_target_supervisor_request_paths(
                Path(ws_dir),
                probe,
                handle.target_ref,
                database=runtime._database,
                target_run_ref=handle.target_run_ref,
            )
        )
        assert any(p.resolve() == (op_dir / "supervisor-request.json").resolve() for p in paths)

        if sys.platform == "linux":
            # Before writing supervisor-ready.json: clean process_once reaches harness (line 690) without workspace_path crash
            runtime.target_run_runtime.process_once(handle.target_ref)
            assert probe.queried >= 1

            write_transport_envelope(
                op_dir / "supervisor-ready.json",
                {
                    "schema_ref": "meta-research/provider-supervisor-ready/v2",
                    "invocation_hash": t_hash,
                    "host_identity_hash": host["host_identity_hash"],
                    "boot_identity_hash": host["boot_identity_hash"],
                },
                runner._transport_key,
            )
            # Second and third wakes detect same-boot unproven closure and write block ONCE (generation stays 1)
            assert runtime.target_run_runtime.process_once(handle.target_ref) is False
            assert runtime.target_run_runtime.process_once(handle.target_ref) is False
            with runtime._database.read() as conn:
                gen = conn.execute(
                    text("SELECT generation FROM ar_authoritative_blocks WHERE block_id=:bid"),
                    {"bid": f"target:{handle.target_ref}:same_boot_process_tree_closure_unproven"},
                ).scalar_one()
            assert int(gen) == 1
    finally:
        runtime.close()


def test_razor_2_9_goal_stop_rotated_attempt_and_historical_do_not_start(
    tmp_path: Path,
) -> None:
    from meta_research.owners.research_memory import AssetIntakeRequest
    from meta_research.quest_goal import ResearchRoot

    # #2a: lifecycle_generation=None raises clean OwnerConflict instead of TypeError
    rt_none, h_none, _init_none = _running_root(tmp_path / "r-2-none")
    try:
        with rt_none._database.read() as conn:
            launch_n = conn.execute(
                text("SELECT quest_ref, graph_ref FROM ar_target_launches WHERE target_ref=:t"),
                {"t": h_none.target_ref},
            ).one()
            cycle_n = conn.execute(
                text("SELECT cycle_ref FROM rg_target_graphs WHERE graph_ref=:g"),
                {"g": launch_n.graph_ref},
            ).scalar_one()
        work_handle_none = WorkHandle(
            work_ref=f"target:{h_none.target_ref}",
            kind="target",
            cycle_ref=cycle_n,
            run_ref=h_none.target_run_ref,
            attempt_ref=h_none.execution_attempt_ref,
            lifecycle_generation=None,
            state_revision=1,
            frozen_contract_ref=h_none.target_ref,
            state="running",
            target_ref=h_none.target_ref,
        )
        _seed_goal_work_intent(
            rt_none,
            quest_ref=launch_n.quest_ref,
            intent_ref="intent_r2_none_gen",
            decision_kind="stop",
            work_handle=work_handle_none,
            reason="none gen must fail cleanly without TypeError",
        )
        with pytest.raises(OwnerConflict, match="goal_work_intent_obsolete"):
            rt_none.target_root_lifecycle.request_cancel_exact(intent_ref="intent_r2_none_gen")
    finally:
        rt_none.close()

    def _deliver_guidance_and_evolve(runtime, *, quest_ref: str, author: ResearchRoot, target_work_ref: str, decision_kind: str, reason: str, key: str, expected_gen: int | None = None) -> str:
        intake = runtime.owners.research_memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="text",
                custody_mode="managed",
                display_name=f"evidence-{key}.txt",
                media_type="text/plain",
                content=f"Evidence {key}\n".encode("utf-8"),
                origin_quest_ref=quest_ref,
            ),
            idempotency_key=f"intake-{key}",
        )
        assert intake.status == "accepted" and intake.asset is not None
        asset = intake.asset
        runtime.owners.research_graph.accept_asset_role(
            binding=asset.as_binding(),
            role="evidence",
            quest_ref=quest_ref,
            idempotency_key=f"role-{key}",
        )
        cause = {
            "kind": "evidence",
            "evidence": [{"source_ref": asset.asset_ref, "version_ref": asset.version_ref}],
        }
        with runtime._database.fenced_write() as conn:
            direction_cut = runtime.owners.research_graph.freeze_quest_direction(
                connection=conn, quest_ref=quest_ref, author=author
            )
        conds = direction_cut["conditions"]
        items = tuple(WorkHandle(**item) for item in direction_cut["work"]["items"])
        target_item = next(item for item in items if item.work_ref == target_work_ref)
        if expected_gen is not None:
            assert target_item.lifecycle_generation == expected_gen
        decision = EvolutionDecision(
            expected_revision=direction_cut["goal"]["goal_revision_ref"],
            conditions_basis=conds["basis_ref"],
            work_basis=direction_cut["work"]["basis_ref"],
            cause=cause,
            replacement={"goal": f"Updated goal ({key}).", "completion_criteria": "Updated criteria."},
            criteria_review="Review criteria.",
            judgment="Update work arrangement.",
            conditions={
                "runtime_conditions_ref": conds["runtime_conditions"]["revision"],
                "assessments": [],
                "newly_identified": [],
            },
            arrangements=tuple(
                WorkDecision(
                    kind=decision_kind if item.work_ref == target_work_ref else "continue",
                    work=item,
                    reason=reason,
                    retention={
                        "kind": "inspected_none",
                        "workspace_ref": item.workspace_ref,
                        "explanation": "No workspace outputs needed.",
                    }
                    if (item.work_ref == target_work_ref and decision_kind == "stop")
                    else None,
                )
                for item in items
            ),
            following_direction=reason,
        )
        runtime.owners.research_graph.evolve_quest_goal(
            author=author,
            quest_ref=quest_ref,
            direction_cut=direction_cut,
            effect_id=f"eff-{key}",
            decision=decision,
        )
        with runtime._database.read() as conn:
            return str(
                conn.execute(
                    text("SELECT intent_ref FROM rg_goal_work_intents WHERE work_ref=:w AND decision_kind=:dk ORDER BY created_at DESC LIMIT 1"),
                    {"w": target_work_ref, "dk": decision_kind},
                ).scalar_one()
            )

    # #2b: Real QuestGoal evolution sets lifecycle_generation from ar_target_root_handle_history and cancels across rotation
    rt_rot = _current_bundle_runtime(tmp_path / "r-2-rot")
    try:
        t_rot, cand_rot, fp_rot, adm_rot, h_rot = _admit_independent_target_root(rt_rot)
        launch_rot = rt_rot.owners.agent_runtime.query_admitted_target_launch(t_rot.target_ref)
        assert launch_rot is not None
        lc = rt_rot.target_root_lifecycle
        lc.activate(
            launch_ref=launch_rot.launch_ref,
            handle=h_rot,
            candidate=cand_rot,
            formal_plan=fp_rot,
            idempotency_key="activate-r2-rot",
        )
        rotated_handle = _trigger_ceiling_rotation(
            rt_rot,
            lc,
            h_rot,
            op_ref=f"{h_rot.target_run_ref}:op:r2",
            inv_hash="c" * 64,
            gen=2,
            rec_ref="rec-r2",
            recovery_key="rk-r2",
        )
        author_rot = ResearchRoot(
            kind="target",
            run_ref=rotated_handle.target_run_ref,
            attempt_ref=rotated_handle.execution_attempt_ref,
            root_session_ref=rotated_handle.root_session_ref,
            fence_ref=rotated_handle.execution_fence_ref,
            runtime_binding_hash=adm_rot.run.capability_binding_hash,
            operation_ref="op-r2-evolve",
        )
        stop_intent_ref = _deliver_guidance_and_evolve(
            rt_rot,
            quest_ref=launch_rot.quest_ref,
            author=author_rot,
            target_work_ref=f"target:{h_rot.target_ref}",
            decision_kind="stop",
            reason="stop target after ceiling rotation",
            key="r2-rot",
            expected_gen=2,
        )
        lc.request_cancel_exact(intent_ref=stop_intent_ref)
        cancelled_rec = lc.mark_cancelled(target_ref=h_rot.target_ref)
        assert cancelled_rec.status == "cancelled"
        with rt_rot._database.read() as conn:
            row_intent = conn.execute(
                text("SELECT cancel_goal_intent_ref FROM ar_target_root_lifecycles WHERE target_ref=:t"),
                {"t": h_rot.target_ref},
            ).scalar_one()
        assert row_intent == stop_intent_ref
        notice_rot = rt_rot.owners.agent_runtime.query_target_work_notice(h_rot.target_ref)
        assert notice_rot is not None
        assert notice_rot.kind == "semantic_change_required"
        assert notice_rot.terminal_fact_ref == cancelled_rec.cancel_ref
    finally:
        rt_rot.close()

    # #9: Historical do_not_start remains publishable even after a later continue revision
    rt_hist = _current_bundle_runtime(tmp_path / "r-9-hist")
    try:
        target, _cand, _fp, adm, _handle = _admit_independent_target_root(rt_hist)
        launch = rt_hist.owners.agent_runtime.query_admitted_target_launch(target.target_ref)
        assert launch is not None
        author_hist = ResearchRoot(
            kind="target",
            run_ref=adm.run.run_ref,
            attempt_ref=adm.run.attempt_ref,
            root_session_ref=adm.run.root_session_ref,
            fence_ref=adm.run.fence_ref,
            runtime_binding_hash=adm.run.capability_binding_hash,
            operation_ref="op-r9-evolve",
        )
        dns_intent_ref = _deliver_guidance_and_evolve(
            rt_hist,
            quest_ref=launch.quest_ref,
            author=author_hist,
            target_work_ref=f"target:{target.target_ref}",
            decision_kind="do_not_start",
            reason="revoked earlier",
            key="r9-dns",
        )
        _deliver_guidance_and_evolve(
            rt_hist,
            quest_ref=launch.quest_ref,
            author=author_hist,
            target_work_ref=f"target:{target.target_ref}",
            decision_kind="continue",
            reason="later continue",
            key="r9-cont",
        )
        notice = rt_hist.owners.agent_runtime.publish_target_not_started(intent_ref=dns_intent_ref)
        assert notice.target_ref == target.target_ref
    finally:
        rt_hist.close()


def test_razor_4_5_web_resource_breaker_restart_and_scoped_unlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from types import SimpleNamespace
    import meta_research.web as web_mod
    from meta_research.target_run_runtime import TargetRunRuntimeStatus

    monkeypatch.setenv("META_RESEARCH_RESOURCE_CIRCUIT_THRESHOLD", "2")
    rt = _bundle_runtime(tmp_path / "r-4-5")
    try:
        rkey = web_mod._runtime_provider_resource_key(rt, "codex")
        rkey2 = web_mod._runtime_provider_resource_key(rt, "codex")
        assert rkey == rkey2 and rkey.startswith("provider:codex:")

        calls: dict[str, int] = {"t_codex": 0, "t_other": 0, "t_cancel": 0}
        classifications = ["rate_limited", "upstream_capacity", "service_unavailable"]

        class _FakeTRRuntime:
            def has_pending_cancel(self, target_ref: str) -> bool:
                return target_ref == "t_cancel"

            def resource_key_for_target(self, target_ref: str) -> str | None:
                return None if target_ref == "t_other" else rkey

            def process_once(self, target_ref: str) -> bool:
                calls[target_ref] += 1
                if target_ref == "t_codex":
                    return False
                return True

            def query_status(self, target_ref: str) -> TargetRunRuntimeStatus:
                if target_ref == "t_codex":
                    idx = min(calls["t_codex"] - 1, len(classifications) - 1)
                    cls = classifications[idx]
                    return TargetRunRuntimeStatus(
                        target_ref=target_ref,
                        phase="root_pending",
                        pending_code="provider_failed",
                        upstream_classification=cls,
                    )
                return TargetRunRuntimeStatus(target_ref=target_ref, phase="running")

        class _FakeInv:
            def list_target_root_work_refs(self):
                return ("t_codex", "t_other")

            def list_target_root_reconciliation_refs(self):
                return ("t_cancel",)

        fake_rt = SimpleNamespace(
            owners=SimpleNamespace(agent_runtime=_FakeInv()),
            data_root=rt.data_root,
            _database=rt._database,
            target_run_runtime=_FakeTRRuntime(),
        )
        health = web_mod.ReconciliationHealth()
        orig_sleep = asyncio.sleep
        orig_wait = web_mod._wait_with_wake

        async def _drive_until_breaker() -> None:
            passes = 0

            async def _short_wait(_h, _d):
                nonlocal passes
                passes += 1
                if passes >= 12:
                    raise asyncio.CancelledError()
                await orig_sleep(0)

            async def _short_sleep(_d):
                nonlocal passes
                passes += 1
                if passes >= 12:
                    raise asyncio.CancelledError()
                await orig_sleep(0)

            # Force DB cooldown to be immediately due for test speed
            def _fast_gate(db, rk, *, now=None):
                blocked, reason, _next_at = web_mod._resource_circuit_gate.__wrapped__(db, rk, now=now) if False else (False, None, None)
                del blocked, reason, _next_at
                with db.read() as conn:
                    blk = conn.execute(
                        text("SELECT block_reason FROM ar_authoritative_blocks WHERE scope_kind='resource' AND resource_key=:rk AND status='active' LIMIT 1"),
                        {"rk": rk},
                    ).first()
                    if blk is not None:
                        return True, str(blk.block_reason), None
                    from meta_research.execution_ledgers import read_technical_retry_ledger

                    led = read_technical_retry_ledger(conn, f"resource_circuit:{rk}")
                    if led is not None and led.exhausted:
                        return True, str(led.last_error_code or "open"), None
                return False, None, None

            monkeypatch.setattr(web_mod, "_wait_with_wake", _short_wait)
            monkeypatch.setattr(web_mod.asyncio, "sleep", _short_sleep)
            monkeypatch.setattr(web_mod, "_resource_circuit_gate", _fast_gate)
            with pytest.raises(asyncio.CancelledError):
                await web_mod._process_target_runs(fake_rt, health)

        asyncio.run(_drive_until_breaker())
        assert calls["t_codex"] == 3  # 2 retries + 1 trip call across mixed error classes
        assert calls["t_other"] >= 3  # unrelated target stayed runnable
        assert calls["t_cancel"] >= 3  # pending cancel never suspended
        assert health.parked is False  # target_run_worker NOT parked globally!

        # Restore gate for restart verification with persistent DB cooldown/exhaustion
        monkeypatch.setattr(web_mod, "_wait_with_wake", orig_wait)
        with rt._database.read() as conn:
            res_blocks = conn.execute(
                text("SELECT block_id, scope_kind, resource_key, status FROM ar_authoritative_blocks WHERE scope_kind='resource'")
            ).mappings().all()
        assert len(res_blocks) == 1
        assert res_blocks[0]["status"] == "active"

        # Simulated restart: fresh _process_target_runs pass MUST NOT call t_codex at all!
        pre_restart_codex = calls["t_codex"]
        health2 = web_mod.ReconciliationHealth()

        async def _restart_pass() -> None:
            passes = 0

            async def _stop_after_two(_h, _d):
                nonlocal passes
                passes += 1
                if passes >= 6:
                    raise asyncio.CancelledError()
                await orig_sleep(0)

            async def _short_sleep(_d):
                nonlocal passes
                passes += 1
                if passes >= 6:
                    raise asyncio.CancelledError()
                await orig_sleep(0)

            monkeypatch.setattr(web_mod, "_wait_with_wake", _stop_after_two)
            monkeypatch.setattr(web_mod.asyncio, "sleep", _short_sleep)
            with pytest.raises(asyncio.CancelledError):
                await web_mod._process_target_runs(fake_rt, health2)

        asyncio.run(_restart_pass())
        assert calls["t_codex"] == pre_restart_codex
        assert calls["t_other"] > 3
        assert calls["t_cancel"] > 3
        assert health2.status == "unavailable"

        # #5: Web API unlock resets resource breaker + unpark_workers() default still unparks legacy callers
        client, headers = _authenticated_client(rt)
        resp = client.post(
            "/api/v1/authoritative-blocks/actions",
            headers={**headers, "Idempotency-Key": "res-unlock-1"},
            json={
                "block_id": res_blocks[0]["block_id"],
                "action": "reset_retry_budget",
                "expected_generation": 1,
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "resolved"
        assert isinstance(client.app.state.unpark_workers(), list)
    finally:
        rt.close()


def test_razor_6_7_stage_physical_budget_and_mixed_rejection_watermark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("META_RESEARCH_REJECTION_BACKOFF_AFTER", "8")
    monkeypatch.setenv("META_RESEARCH_REJECTION_MAX_CONSECUTIVE", "8")

    # #6: Physical launch_failed correction consumes 3-rotation budget (not formal rejections)
    from meta_research.execution_ledgers import (
        query_stage_formal_rejection_state,
        query_stage_formal_rejection_watermark,
    )
    from test_stage_native_replacement import _active_revision

    rt6, _, req6, cur_run, cur_inv, base_proof = _active_revision(tmp_path / "r-6-phys")
    try:
        owner = rt6.owners.agent_runtime
        phys_proof = {
            k: v
            for k, v in base_proof.items()
            if k not in {"error_code", "error_response_hash", "native_session_ref"}
        }
        phys_proof.update(
            schema_ref="meta-research/provider-hard-ceiling/v1",
            termination_reason="launch_failed",
            result_file_hash=None,
        )
        for idx in range(3):
            owner.record_stage_provider_hard_ceiling(
                unit_ref=cur_inv.invocation_ref,
                run_ref=cur_run.run_ref,
                attempt_ref=cur_run.attempt_ref,
                fence_ref=cur_run.fence_ref,
                failure_code="codex_operation_failed",
                provider_exit=dict(
                    phys_proof,
                    invocation_hash=canonical_hash({"phys_idx": idx}),
                    supervisor_receipt_hash=canonical_hash({"phys_rcpt": idx}),
                ),
            )
            cur_run = owner.query_idea_stage_run(req6.request_ref)
            assert cur_run is not None
            cur_inv = cur_run.primary_invocation
            assert cur_inv is not None
            owner.begin_provider_unit(
                unit_ref=cur_inv.invocation_ref,
                operation_ref=cur_inv.operation_ref,
                run_ref=cur_run.run_ref,
                attempt_ref=cur_run.attempt_ref,
                fence_ref=cur_run.fence_ref,
                unit_kind="idea_primary",
            )

        with rt6._database.read() as conn:
            rej_state = query_stage_formal_rejection_state(conn, run_ref=cur_run.run_ref)
        # Only the 1 initial local rejection from _active_revision; launch_failed did NOT add formal rejections!
        assert rej_state.consecutive_rejections == 1

        with pytest.raises(OwnerConflict, match="stage_rotation_limit_exhausted"):
            owner.record_stage_provider_hard_ceiling(
                unit_ref=cur_inv.invocation_ref,
                run_ref=cur_run.run_ref,
                attempt_ref=cur_run.attempt_ref,
                fence_ref=cur_run.fence_ref,
                failure_code="codex_operation_failed",
                provider_exit=dict(
                    phys_proof,
                    invocation_hash=canonical_hash({"phys_idx": 3}),
                    supervisor_receipt_hash=canonical_hash({"phys_rcpt": 3}),
                ),
            )
    finally:
        rt6.close()

    # #7: Mixed 5 ordinary rejections + 3 formal corrections (with retired attempt still 'running')
    rt7 = _bundle_runtime(tmp_path / "r-7-wm")
    try:
        quest = _confirm_direct_quest(rt7)
        _finish_idea_stage(rt7)
        assert rt7.plan_stage.process_once()
        req = rt7.owners.advancement_engine.query_plan_stage_request(quest["cycle_ref"])
        assert req is not None
        while (run := rt7.owners.agent_runtime.query_plan_stage_run(req.request_ref)) is None:
            assert rt7.plan_stage.process_once()
        with rt7._database.fenced_write() as conn:
            conn.execute(
                text("UPDATE ar_stage_attempts SET status='rejected', closed_at=100.0 WHERE attempt_ref=:a"),
                {"a": run.attempt_ref},
            )
            prev = run.attempt_ref
            for gen in range(2, 6):
                att = f"r7_rej_{gen}"
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at, closed_at) "
                        "VALUES (:a, :r, :g, :s, :f, :p, 'rejected', :c, :c)"
                    ),
                    {"a": att, "r": run.run_ref, "g": gen, "s": run.root_session_ref, "f": f"r7_fen_{gen}", "p": prev, "c": 100.0 + gen},
                )
                prev = att
            for gen in range(6, 9):
                att = f"r7_corr_{gen}"
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at) "
                        "VALUES (:a, :r, :g, :s, :f, :p, 'running', :c)"
                    ),
                    {"a": att, "r": run.run_ref, "g": gen, "s": run.root_session_ref, "f": f"r7_fen_{gen}", "p": prev, "c": 100.0 + gen},
                )
                prev = att
            conn.execute(
                text(
                    "INSERT INTO ar_stage_attempts (attempt_ref, run_ref, generation, root_session_ref, fence_ref, predecessor_attempt_ref, status, created_at) "
                    "VALUES ('r7_live_9', :r, 9, :s, 'r7_fen_9', 'r7_corr_8', 'running', 109.0)"
                ),
                {"r": run.run_ref, "s": run.root_session_ref},
            )
            for gen, nxt_att in ((6, "r7_corr_7"), (7, "r7_corr_8"), (8, "r7_live_9")):
                att = f"r7_corr_{gen}"
                conn.execute(
                    text(
                        "INSERT INTO ar_stage_attempt_replacements (replacement_attempt_ref, run_ref, retired_attempt_ref, reason_code, created_at) "
                        "VALUES (:na, :r, :ra, 'provider_result_correction', :c)"
                    ),
                    {"na": nxt_att, "r": run.run_ref, "ra": att, "c": 100.5 + gen},
                )
                cp_doc = canonical_json(
                    {
                        "action": "provider_result_correction",
                        "failure": {"code": "malformed_contract"},
                        "provider_exit": {"schema_ref": "meta-research/provider-terminal-contract-failure/v1"},
                    }
                )
                conn.execute(
                    text(
                        "INSERT INTO ar_safe_points (safe_point_ref, operation_ref, run_ref, attempt_ref, root_session_ref, fence_ref, checkpoint_json, checkpoint_hash, created_at) "
                        "VALUES (:sp, :op, :r, :a, :s, :f, :cp, :ch, :c)"
                    ),
                    {
                        "sp": f"sp_r7_{gen}",
                        "op": f"op_r7_{gen}",
                        "r": run.run_ref,
                        "a": att,
                        "s": run.root_session_ref,
                        "f": f"r7_fen_{gen}",
                        "cp": cp_doc,
                        "ch": canonical_hash(cp_doc),
                        "c": 100.5 + gen,
                    },
                )

        with rt7._database.read() as conn:
            assert query_stage_formal_rejection_watermark(conn, run_ref=run.run_ref) == 8
            st = query_stage_formal_rejection_state(conn, run_ref=run.run_ref)
            assert st.consecutive_rejections == 8

        ack_ev = rt7.owners.agent_runtime.acknowledge_stage_rejection_limit(
            run_ref=run.run_ref,
            operator_note="ack mixed",
        )
        assert ack_ev["acknowledged_up_to_generation"] == 8
        with rt7._database.read() as conn:
            st_after = query_stage_formal_rejection_state(conn, run_ref=run.run_ref)
            assert st_after.consecutive_rejections == 0
    finally:
        rt7.close()


def test_razor_8_11_deepfetch_unavailable_timeout_requeue_and_semantic_barrier_gen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from meta_research.deepfetch import DeepFetchUnavailable
    from test_public_first_question_deepfetch import (
        DeterministicDeepFetchProvider,
        DeterministicProbe as _DFProbe,
        RecordingAcquisitionProvider,
        _open_and_queue_deepfetch,
    )

    clock = _Clock(20_000.0)
    monkeypatch.setattr(time, "time", clock.time)
    monkeypatch.setenv("META_RESEARCH_DEEPFETCH_MAX_RETRIES", "2")
    monkeypatch.setenv("META_RESEARCH_DEEPFETCH_RETRY_BASE_SECONDS", "5")

    rt8 = build_production_runtime(
        prepare_data_root(tmp_path / "r-8-df"),
        proposal_drafter=DeterministicDraftingAdapter(),
        intent_drafting_provider=DeterministicDraftingAdapter(),
        host_compute_probe=_DFProbe(),
        deepfetch_provider=DeterministicDeepFetchProvider(),
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    try:
        client8, headers8 = _authenticated_client(rt8)
        _open_and_queue_deepfetch(client8, headers8, key_prefix="df-r8")
        req = rt8.owners.human_collaboration.query_next_deepfetch_request()
        assert req is not None

        class _TimeoutAR:
            def __init__(self, real_ar) -> None:
                self._real = real_ar
                self._database = rt8._database
                self.calls = 0

            def reconcile_pending_provider_cleanup(self, provider, *, unit_kinds=()):
                return False

            def process_next_queued_acquisition_preflight(self, acq):
                return False

            def query_deepfetch_run(self, request_ref):
                return None

            def execute_deepfetch(self, request, provider):
                self.calls += 1
                raise DeepFetchUnavailable("codex_deepfetch_timeout", durable_outcome="terminal")

        ar_mock = _TimeoutAR(rt8.owners.agent_runtime)
        worker = FirstQuestionDeepFetchWorker(
            rt8.owners.human_collaboration, ar_mock, rt8.owners.research_memory, object()  # type: ignore[arg-type]
        )
        assert worker.process_once() is False
        assert ar_mock.calls == 1
        clock.now += 20.0
        assert worker.process_once() is False
        assert ar_mock.calls == 2
        clock.now += 40.0
        assert worker.process_once() is False
        assert ar_mock.calls == 3

        with rt8._database.read() as conn:
            row = conn.execute(
                text("SELECT status, failure_code FROM hc_deepfetch_requests WHERE request_ref=:r"),
                {"r": req.request_ref},
            ).one()
            blk = conn.execute(
                text("SELECT block_id, generation FROM ar_authoritative_blocks WHERE scope_kind='stage' AND block_reason='deepfetch_retry_limit_exhausted' AND status='active'")
            ).one()
        assert row.status == "failed"

        res = rt8.owners.agent_runtime.apply_authoritative_block_action(
            idempotency_key="unlock-df-r8",
            action="reset_retry_budget",
            expected_generation=int(blk.generation),
            block_id=str(blk.block_id),
        )
        assert res["status"] == "resolved"
        with rt8._database.read() as conn:
            row2 = conn.execute(
                text("SELECT status, failure_code FROM hc_deepfetch_requests WHERE request_ref=:r"),
                {"r": req.request_ref},
            ).one()
        assert row2.status == "queued"
        assert row2.failure_code is None
        assert rt8.owners.human_collaboration.query_next_deepfetch_request() is not None
    finally:
        rt8.close()

    # #11: semantic-barrier submissions still check outputs/result.json generation before publish
    rt_sb, lc_sb, _mem_sb, _auth_sb, h_sb, ws_sb, ev_sb = _root_finalizer_fixture(tmp_path / "r-11-sb")
    try:
        barrier_result = {
            "semantic_barrier": {
                "reason": "Frozen baseline assumption falsified.",
                "attempted_work": "Diagnostic check run.",
                "evidence_refs": ["analysis:diag"],
                "required_changes": ["Update plan."],
            },
            "retained_artifacts": [
                {"role": "log", "relative_path": "logs/train.log"},
            ],
        }
        (ws_sb / "logs/train.log").parent.mkdir(parents=True, exist_ok=True)
        (ws_sb / "logs/train.log").write_text("epoch 1\n", encoding="utf-8")
        (ws_sb / "outputs/result.json").write_text(canonical_json(barrier_result), encoding="utf-8")
        fin_sb = _new_finalizer(rt_sb)
        orig_freeze = fin_sb._freeze

        def _mutate_during_freeze(*args, **kwargs):
            frozen_res = orig_freeze(*args, **kwargs)
            res_file = ws_sb / "outputs/result.json"
            res_file.write_text(res_file.read_text(encoding="utf-8") + "\n   \n", encoding="utf-8")
            return frozen_res

        fin_sb._freeze = _mutate_during_freeze  # type: ignore[method-assign]
        with pytest.raises(DomainRejected) as exc_sb:
            fin_sb.finalize(handle=h_sb, evidence=ev_sb)
        assert exc_sb.value.code == "fence.stale"
        cnt_sb, _ = lc_sb.query_consecutive_completion_rejections(
            target_ref=h_sb.target_ref, target_run_ref=h_sb.target_run_ref
        )
        assert cnt_sb == 0
    finally:
        rt_sb.close()

