from pathlib import Path
import asyncio
import json
import shutil
import sqlite3
import sys

import pytest
from alembic import command
from sqlalchemy import text

from meta_research.errors import DomainRejected
from meta_research.harness_control import HarnessCancellationError
from meta_research.migration import upgrade_database
from meta_research.owners.common import OwnerConflict
from meta_research.owners.common import canonical_hash
from meta_research.owners.agent_runtime_harness import AgentRuntimeHarnessError
from meta_research.paths import prepare_data_root
from meta_research.quest_goal import ResearchRoot
from meta_research.native_session_cleanup import _cycle_dependencies
from migration_support import copy_shared_tables_to_revision
from test_migration_recovery import _upgrade_to_revision
from test_target_root_cancel import _running_root
from test_target_root_finalizer import _current_bundle_runtime


def test_stop_without_terminal_proof_publishes_failure_and_preserves_operation(tmp_path: Path):
    runtime, handle, initial = _running_root(tmp_path)
    try:
        owner = runtime.owners.agent_runtime.harness_runs
        operation_ref = "issue-296-unknown-operation"
        owner.start_operation(run_ref=handle.target_run_ref, operation_ref=operation_ref,
                              generation=1, invocation_hash="a" * 64, resume=False)
        admission = next(value for value in runtime.harnesses._admissions_by_request.values()
                         if value.run.run_ref == handle.target_run_ref)
        old_token = admission.connection.token
        assert runtime.harnesses.external_mcp_scope_is_current(old_token)

        class LostSupervisor:
            calls = 0

            def cancel_operation(self, invocation_hash):
                assert invocation_hash == "a" * 64
                self.calls += 1
                raise HarnessCancellationError("provider_terminal_proof_missing")

        canceller = LostSupervisor()
        runtime.harnesses._operation_canceller = canceller
        runtime.target_root_lifecycle.request_cancel(handle.target_ref, reason="operator stop")

        assert runtime.target_run_runtime.process_once(handle.target_ref) is False
        still_running = runtime.target_root_lifecycle.query(handle.target_ref)
        assert still_running.status == "running"
        assert still_running.cancel_ref is not None
        assert still_running.cancelled_at is None
        assert still_running.completion_ref is None
        assert still_running.cancel_reason == "operator stop"
        assert still_running.root_session_ref == initial.root_session_ref
        assert runtime.target_root_lifecycle.request_cancel(
            handle.target_ref, reason="operator stop") == still_running
        assert runtime.target_run_runtime.process_once(handle.target_ref) is False
        assert canceller.calls == 1
        assert runtime.target_run_runtime.has_pending_cancel(handle.target_ref) is False
        # Unlocking via operator action re-enables cancellation retry.
        blocks_before = runtime.owners.agent_runtime.list_authoritative_blocks()
        missing_proof_block = next(
            b for b in blocks_before
            if b["target_ref"] == handle.target_ref
            and b["block_reason"] == "provider_terminal_proof_missing"
        )
        runtime.owners.agent_runtime.apply_authoritative_block_action(
            idempotency_key="unlock-missing-proof-retry",
            action="confirm_process_closed_and_retry_cancel",
            expected_generation=int(missing_proof_block["generation"]),
            block_id=str(missing_proof_block["block_id"]),
        )
        assert runtime.target_run_runtime.has_pending_cancel(handle.target_ref) is True
        assert runtime.target_run_runtime.process_once(handle.target_ref) is False
        assert canceller.calls == 2
        status = runtime.target_run_runtime.query_status(handle.target_ref)
        assert (status.phase, status.pending_code, status.operator_required) == (
            "cancel_pending",
            "provider_terminal_proof_missing",
            True,
        )

        operation = owner.latest_operation(handle.target_run_ref)
        assert operation.operation_ref == operation_ref
        assert operation.status == "unknown_outcome"
        assert operation.outcome_code == "provider_terminal_proof_missing"
        # Ticket #03 AC4: cancel missing terminal proof must NOT fabricate TechnicalBlocker or Bundle Inbox entries;
        # it opens a HUMAN_INTERVENE authoritative block and preserves cancel_ref.
        assert runtime.harnesses.external_mcp_scope_is_current(old_token)
        assert runtime.owners.agent_runtime.query_target_work_notice(handle.target_ref) is None
        blocks = runtime.owners.agent_runtime.list_authoritative_blocks()
        assert any(
            b["target_ref"] == handle.target_ref
            and b["block_reason"] == "provider_terminal_proof_missing"
            and "confirm_process_closed_and_retry_cancel" in (b.get("allowed_actions") or [])
            for b in blocks
        )
        with runtime._database.read() as connection:
            assert connection.execute(text("SELECT completed_at FROM ar_harness_provider_operations "
                "WHERE operation_ref=:operation"), {"operation": operation_ref}).scalar_one() is None
            assert connection.execute(text("SELECT count(*) FROM ar_target_work_notices "
                "WHERE target_ref=:target"), {"target": handle.target_ref}).scalar_one() == 0
            assert connection.execute(text("SELECT count(*) FROM ar_bundle_inbox_entries")).scalar_one() == 0
            assert connection.execute(text("SELECT count(*) FROM ar_target_root_completions "
                "WHERE target_ref=:target"), {"target": handle.target_ref}).scalar_one() == 0
        with pytest.raises(DomainRejected) as exc_info:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_info.value.code == "precondition.failed"
    finally:
        runtime.close()


def test_unknown_failure_publication_rolls_back_and_can_retry(tmp_path: Path, monkeypatch):
    runtime, handle, _ = _running_root(tmp_path)
    try:
        owner = runtime.owners.agent_runtime.harness_runs
        operation_ref = "issue-296-atomic-unknown"
        owner.start_operation(run_ref=handle.target_run_ref, operation_ref=operation_ref,
                              generation=1, invocation_hash="c" * 64, resume=False)
        owner.record_operation_failure(operation_ref, "provider_terminal_proof_missing",
                                       durable_outcome="unknown",
                                       expected_running_run_ref=handle.target_run_ref)
        runtime.target_root_lifecycle.request_cancel(handle.target_ref, reason="stop unknown")
        with pytest.raises(DomainRejected) as exc_info:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_info.value.code == "precondition.failed"
        assert runtime.target_root_lifecycle.query(handle.target_ref).status == "running"
        assert runtime.owners.agent_runtime.query_target_work_notice(handle.target_ref) is None
        frontier = runtime.owners.agent_runtime.query_target_frontier_entry(handle.target_ref)
        assert frontier.state == "running"
        with runtime._database.read() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM ar_target_work_notices WHERE target_ref=:target"
            ), {"target": handle.target_ref}).scalar_one() == 0
        assert owner.latest_operation(handle.target_run_ref).operation_ref == operation_ref
        assert owner.latest_operation(handle.target_run_ref).status == "unknown_outcome"
    finally:
        runtime.close()


def test_unknown_failure_requires_cancel_intent_and_original_operation_diagnostic(tmp_path: Path):
    runtime, handle, _ = _running_root(tmp_path)
    try:
        owner = runtime.owners.agent_runtime.harness_runs
        owner.start_operation(run_ref=handle.target_run_ref, operation_ref="issue-296-no-proof",
                              generation=1, invocation_hash="d" * 64, resume=False)
        with pytest.raises(DomainRejected) as exc_before:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_before.value.code == "precondition.failed"
        runtime.target_root_lifecycle.request_cancel(handle.target_ref)
        with pytest.raises(DomainRejected) as exc_after:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_after.value.code == "precondition.failed"
        assert runtime.target_root_lifecycle.query(handle.target_ref).status == "running"
        assert runtime.owners.agent_runtime.query_target_work_notice(handle.target_ref) is None
    finally:
        runtime.close()


def test_unknown_failure_migration_preserves_existing_root_records(tmp_path: Path):
    seed_runtime, handle, before = _running_root(tmp_path / "seed")
    seed_db = seed_runtime.data_root.database
    seed_root_path = seed_runtime.data_root.root
    seed_objects = seed_runtime.data_root.objects
    seed_runtime.close()

    legacy_root = prepare_data_root(tmp_path / "legacy")
    shutil.copytree(seed_objects, legacy_root.objects, dirs_exist_ok=True)
    _upgrade_to_revision(legacy_root.database, "0083_reasoning_primary_source")
    copy_shared_tables_to_revision(seed_db, legacy_root.database)

    with sqlite3.connect(legacy_root.database) as connection:
        before_history = connection.execute(
            "SELECT * FROM ar_target_root_handle_history WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall()
        before_lifecycle = connection.execute(
            "SELECT * FROM ar_target_root_lifecycles WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall()

    _upgrade_to_revision(legacy_root.database, "0084_target_unknown_failure")
    _upgrade_to_revision(legacy_root.database, "0084_target_unknown_failure")
    with sqlite3.connect(legacy_root.database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0084_target_unknown_failure",
        )
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT * FROM ar_target_root_handle_history WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall() == before_history
        assert connection.execute(
            "SELECT * FROM ar_target_root_lifecycles WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall() == before_lifecycle
        ddl = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ar_target_root_lifecycles'"
        ).fetchone()[0]
        assert "'failed'" in ddl

    _upgrade_to_revision(legacy_root.database, "0088_resource_selection_index")
    with sqlite3.connect(legacy_root.database) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT * FROM ar_target_root_handle_history WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall() == before_history
        assert connection.execute(
            "SELECT * FROM ar_target_root_lifecycles WHERE target_ref=?",
            (handle.target_ref,),
        ).fetchall() == before_lifecycle
    with pytest.raises(RuntimeError, match="bundle_dispatch_batch_requires_new_data_root"):
        upgrade_database(legacy_root.database)

    runtime = _current_bundle_runtime(seed_root_path)
    try:
        assert runtime.target_root_lifecycle.query(handle.target_ref) == before
        runtime.target_root_lifecycle.request_cancel(handle.target_ref)
        owner = runtime.owners.agent_runtime.harness_runs
        owner.start_operation(run_ref=handle.target_run_ref, operation_ref="issue-296-upgraded-operation",
                              generation=1, invocation_hash="e" * 64, resume=False)
        owner.record_operation_failure("issue-296-upgraded-operation", "provider_terminal_proof_missing",
                                       durable_outcome="unknown",
                                       expected_running_run_ref=handle.target_run_ref)
        with pytest.raises(DomainRejected) as exc_info:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_info.value.code == "precondition.failed"
    finally:
        runtime.close()


@pytest.mark.skipif(sys.platform != "linux", reason="Real Linux late native receipt")
@pytest.mark.parametrize("consumer", ["owner", "daemon", "daemon_effect_retry", "daemon_missing_reconciliation_effect"])
def test_late_signed_receipt_settles_original_operation_without_erasing_failed_handoff(tmp_path: Path, consumer, monkeypatch):
    from meta_research.provider_supervisor import read_transport_envelope, write_transport_envelope
    from meta_research.harness_adapters import CodexHarnessAdapter, HarnessSupervisorTransport

    runtime, handle, _ = _running_root(tmp_path)
    process = None
    try:
        owner = runtime.owners.agent_runtime.harness_runs
        operation_ref = "issue-296-late-original-operation"
        owner_hash = "f" * 64
        owner.start_operation(run_ref=handle.target_run_ref, operation_ref=operation_ref,
                              generation=1, invocation_hash=owner_hash, resume=False)
        transport_root = runtime.harnesses._target_raw_output_store._workspace
        transport = HarnessSupervisorTransport(transport_root)
        key = transport._transport_key
        launches = transport_root / "native-launches"
        completed = transport([
            sys.executable, "-c",
            "import sys; from pathlib import Path; sys.stdin.read(); "
            "Path(sys.argv[1]).write_text('launched\\n'); sys.exit(23)", str(launches),
        ], "isolated late receipt", 4, {
            "META_RESEARCH_HARNESS_FAMILY": "codex",
            "META_RESEARCH_PROVIDER_OPERATION_REF": operation_ref,
            "META_RESEARCH_OWNER_INVOCATION_HASH": owner_hash,
            "META_RESEARCH_HARNESS_WORKSPACE": str(transport_root),
        })
        binding_path = transport_root / "owner-invocation-bindings" / owner_hash[:2] / (owner_hash + ".json")
        binding = read_transport_envelope(binding_path, key)
        digest = binding["transport_invocation_hash"]
        directory = transport_root / "provider-operations" / digest[:2] / digest
        native = read_transport_envelope(directory / "supervisor-exit.json", key)
        binding_path.unlink()  # Withhold only this operation's index until readback.
        # The owner has not received the closure yet. Ending logical work must
        # preserve this exact operation so later evidence can settle it.
        owner.record_operation_failure(operation_ref, "provider_terminal_proof_missing",
                                       durable_outcome="unknown",
                                       expected_running_run_ref=handle.target_run_ref)
        if consumer == "daemon_missing_reconciliation_effect":
            owner.begin_reconciliation(operation_ref)
            owner.record_operation_failure(operation_ref, "provider_terminal_proof_missing",
                durable_outcome="unknown", expected_running_run_ref=handle.target_run_ref)
        runtime.target_root_lifecycle.request_cancel(handle.target_ref, reason="stop unknown")
        agent_runtime = runtime.owners.agent_runtime
        with pytest.raises(DomainRejected) as exc_info:
            runtime.target_root_lifecycle.mark_failed_unknown(target_ref=handle.target_ref)
        assert exc_info.value.code == "precondition.failed"

        assert native["returncode"] == 23
        assert native["process_tree"]["state"] == "closed"
        receipt = {
            "schema_ref": "meta-research/harness-provider-transport-receipt/v1",
            "spool_ref": "provider-spool:" + digest, "transport_invocation_hash": digest,
            "supervisor_receipt_hash": canonical_hash(json.loads((directory / "supervisor-exit.json").read_text())),
            "termination_reason": native["termination_reason"], "provider_returncode": native["returncode"],
        }
        if consumer == "owner":
            runtime.harnesses._adapters["codex"] = CodexHarnessAdapter(
                transport_root, runner=transport)
            write_transport_envelope(binding_path, binding, key)
            assert runtime.target_run_runtime.process_once(handle.target_ref) is True
            reconciled = owner.latest_operation(handle.target_run_ref)
            assert (reconciled.operation_ref, reconciled.status, reconciled.outcome_code) == (
                operation_ref, "failed", "provider_terminal_reconciled")
            assert owner.query_profile(handle.target_run_ref)["provider_transport_receipts"] == [
                {"provider_operation_ref": operation_ref, **receipt}]
            assert runtime.target_root_lifecycle.query(handle.target_ref).status == "cancelled"
        else:
            from meta_research.harness import _harness_runtime_effect
            from meta_research.runtime_protection import RuntimeEffectIdentity, RuntimeProtectionUnavailable
            from meta_research.web import ReconciliationHealth, _process_target_runs

            runtime.harnesses._adapters["codex"] = CodexHarnessAdapter(
                transport_root, runner=transport)

            def unavailable_execution_resources(_kind):
                raise OSError("new execution resources are unavailable")

            monkeypatch.setattr("meta_research.target_run_runtime.root_capability_profile",
                                unavailable_execution_resources)
            provider_effect = _harness_runtime_effect(
                run_ref=handle.target_run_ref, attempt_ref=handle.execution_attempt_ref,
                fence_ref=handle.execution_fence_ref, operation_ref=operation_ref,
                target_root=True, reconciling=False)
            # An unrelated external-effect obligation is not discharged by
            # proof that the local provider process tree has ended.
            external_effect = RuntimeEffectIdentity(
                responsibility_ref="issue296-unresolved-external-effect", owner_scope="agent_runtime",
                root_run_ref=handle.target_run_ref, attempt_ref=handle.execution_attempt_ref,
                fence_ref=handle.execution_fence_ref, operation_ref="issue296-external-operation",
                effect_kind="acquisition")
            protection = runtime.harnesses._runtime_protection
            protection.acquire(provider_effect)
            protection.acquire(external_effect)
            finish_calls = []
            finish = runtime.harnesses._finish_runtime_effect

            def finish_with_lost_ack(effect, **kwargs):
                finish_calls.append(effect.responsibility_ref)
                if consumer == "daemon_effect_retry" and len(finish_calls) == 1:
                    raise RuntimeProtectionUnavailable("runtime_test_finish_unavailable")
                return finish(effect, **kwargs)

            monkeypatch.setattr(runtime.harnesses, "_finish_runtime_effect", finish_with_lost_ack)

            async def observe_then_reconcile():
                health = ReconciliationHealth()
                worker = asyncio.create_task(_process_target_runs(runtime, health))
                try:
                    async def wait_until(predicate):
                        async with asyncio.timeout(5):
                            while not predicate():
                                await asyncio.sleep(0.02)

                    await wait_until(lambda: runtime.target_run_runtime.query_status(handle.target_ref) is not None)
                    status = runtime.target_run_runtime.query_status(handle.target_ref)
                    assert (status.phase, status.pending_code) == ("cancel_pending", "provider_terminal_proof_missing")
                    assert owner.latest_operation(handle.target_run_ref).status == "unknown_outcome"
                    assert health.status == "ready"
                    # A subsequent existing-daemon sweep finds only this exact
                    # receipt and settles cancel without launching another provider turn.
                    write_transport_envelope(binding_path, binding, key)
                    await wait_until(lambda: owner.latest_operation(handle.target_run_ref).outcome_code
                                     == "provider_terminal_reconciled")
                    await wait_until(lambda: runtime.target_root_lifecycle.query(handle.target_ref).status == "cancelled")
                    await wait_until(lambda: not agent_runtime.list_target_root_reconciliation_refs())
                    await wait_until(lambda: health.status == "ready")
                    assert health.status == "ready"
                    assert agent_runtime.list_target_root_reconciliation_refs() == ()
                    with runtime._database.read() as connection:
                        statuses = dict(connection.execute(text(
                            "SELECT responsibility_ref,status FROM ar_execution_responsibilities "
                            "WHERE responsibility_ref IN (:provider,:external)"
                        ), {"provider": provider_effect.responsibility_ref,
                            "external": external_effect.responsibility_ref}).all())
                    assert statuses[provider_effect.responsibility_ref] == "finished"
                    assert statuses[external_effect.responsibility_ref] != "finished"
                    assert len(finish_calls) == (2 if consumer == "daemon_effect_retry" else 1)
                finally:
                    worker.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await worker

            asyncio.run(observe_then_reconcile())
            reconciled = owner.latest_operation(handle.target_run_ref)
            assert (reconciled.operation_ref, reconciled.status, reconciled.outcome_code) == (
                operation_ref, "failed", "provider_terminal_reconciled")
            assert owner.query_profile(handle.target_run_ref)["provider_transport_receipts"] == [
                {"provider_operation_ref": operation_ref, **receipt}]
        assert agent_runtime.query_target_work_notice(handle.target_ref) is None
        assert launches.read_text().splitlines() == ["launched"]
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
        runtime.close()
