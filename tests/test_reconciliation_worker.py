from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from meta_research.composition import build_production_runtime
from meta_research.feed import DurableEvent, FeedPage
from meta_research.owners.common import OwnerConflict
from meta_research.paths import prepare_data_root
from meta_research.web import (
    _AssetIOSingleFlight,
    _PendingWorkerOperation,
    ReconciliationHealth,
    WorkerHealthUpdates,
    _await_bounded_asset_io,
    _await_monitored_worker_call,
    _event_stream,
    _process_research_assets,
    _process_quest_drafting,
    _reconcile_quest_initializations,
    create_app,
)


def test_research_asset_worker_watchdog_exposes_stuck_io_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    released = threading.Event()
    calls = 0

    def process_asset_intake_once() -> bool:
        nonlocal calls
        calls += 1
        started.set()
        released.wait(timeout=2.0)
        return False

    runtime = SimpleNamespace(
        owners=SimpleNamespace(
            research_memory=SimpleNamespace(
                process_asset_intake_once=process_asset_intake_once
            ),
            research_graph=SimpleNamespace(
                process_pending_candidate_promotions_once=lambda: False
            ),
        )
    )
    health = ReconciliationHealth()
    monkeypatch.setattr("meta_research.web.ASSET_WORKER_WATCHDOG_SECONDS", 0.03)

    async def exercise() -> None:
        worker = asyncio.create_task(_process_research_assets(runtime, health))
        assert await asyncio.to_thread(started.wait, 0.5)
        await asyncio.sleep(0.08)
        assert not worker.done()
        assert health.status == "unavailable"
        assert health.last_error == "asset_intake_io_timeout"
        assert calls == 1

        released.set()
        deadline = time.monotonic() + 2.0
        while health.status != "ready" and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert health.status == "ready"
        assert health.last_error is None

        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker

    asyncio.run(exercise())


def test_bounded_asset_route_times_out_without_releasing_a_stuck_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    released = threading.Event()

    def blocking_io() -> str:
        started.set()
        released.wait(timeout=2.0)
        return "accepted"

    monkeypatch.setattr("meta_research.web.ASSET_ROUTE_WATCHDOG_SECONDS", 0.03)

    async def exercise() -> None:
        slots = asyncio.Semaphore(1)
        with pytest.raises(Exception) as failure:
            await _await_bounded_asset_io(
                blocking_io,
                slots=slots,
                timeout_code="asset_command_io_timeout",
            )
        assert getattr(failure.value, "status_code", None) == 503
        assert getattr(failure.value, "detail", None) == {
            "code": "asset_command_io_timeout"
        }
        assert started.is_set()
        assert slots.locked()

        released.set()
        deadline = time.monotonic() + 0.5
        while slots.locked() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert not slots.locked()

    asyncio.run(exercise())


def test_handoff_retry_joins_single_flight_without_consuming_the_spare_io_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    released = threading.Event()
    calls = 0

    def blocking_handoff() -> str:
        nonlocal calls
        calls += 1
        started.set()
        released.wait(timeout=2.0)
        return "managed"

    monkeypatch.setattr("meta_research.web.ASSET_ROUTE_WATCHDOG_SECONDS", 0.03)

    async def exercise() -> None:
        slots = asyncio.Semaphore(2)
        handoffs = _AssetIOSingleFlight()
        with pytest.raises(Exception) as first_timeout:
            await handoffs.run(
                ("memory-1", "handoff-key"),
                blocking_handoff,
                slots=slots,
                timeout_code="asset_custody_io_timeout",
            )
        assert getattr(first_timeout.value, "detail", None) == {
            "code": "asset_custody_io_timeout"
        }
        assert started.is_set()

        with pytest.raises(Exception) as retry_timeout:
            await handoffs.run(
                ("memory-1", "handoff-key"),
                blocking_handoff,
                slots=slots,
                timeout_code="asset_custody_io_timeout",
            )
        assert getattr(retry_timeout.value, "detail", None) == {
            "code": "asset_custody_io_timeout"
        }
        assert calls == 1

        assert await _await_bounded_asset_io(
            lambda: "unrelated-asset-io",
            slots=slots,
            timeout_code="unrelated_io_timeout",
        ) == "unrelated-asset-io"

        with pytest.raises(Exception) as competing_handoff:
            await handoffs.run(
                ("memory-2", "other-key"),
                lambda: "must-not-start",
                slots=slots,
                timeout_code="asset_custody_io_timeout",
            )
        assert getattr(competing_handoff.value, "detail", None) == {
            "code": "asset_custody_busy"
        }
        assert calls == 1

        released.set()
        deadline = time.monotonic() + 0.5
        while slots._value != 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert slots._value == 2

    asyncio.run(exercise())


def test_worker_and_route_watchdogs_do_not_swallow_operation_timeout_errors() -> None:
    def operation_timeout() -> bool:
        raise TimeoutError("underlying operation timeout")

    async def exercise() -> None:
        health = ReconciliationHealth()
        ticker_ran = False

        async def ticker() -> None:
            nonlocal ticker_ran
            await asyncio.sleep(0.01)
            ticker_ran = True

        ticker_task = asyncio.create_task(ticker())
        with pytest.raises(TimeoutError, match="underlying operation timeout"):
            await _await_monitored_worker_call(
                operation_timeout,
                health=health,
                timeout_code="watchdog_timeout",
                on_health_change=None,
                timeout_seconds=0.03,
            )
        await ticker_task
        assert ticker_ran
        assert health.status == "ready"

        slots = asyncio.Semaphore(1)
        with pytest.raises(TimeoutError, match="underlying operation timeout"):
            await _await_bounded_asset_io(
                operation_timeout,
                slots=slots,
                timeout_code="route_watchdog_timeout",
            )
        assert not slots.locked()

    asyncio.run(exercise())


def test_worker_watchdog_keeps_a_stuck_operation_live_until_it_returns() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def blocked_operation() -> bool:
        nonlocal calls
        calls += 1
        started.set()
        release.wait(timeout=2)
        return True

    async def exercise() -> None:
        health = ReconciliationHealth()
        monitored = asyncio.create_task(
            _await_monitored_worker_call(
                blocked_operation,
                health=health,
                timeout_code="writing_operation_timeout",
                on_health_change=None,
                timeout_seconds=0.02,
            )
        )
        try:
            assert await asyncio.to_thread(started.wait, 0.5)
            deadline = time.monotonic() + 0.5
            while health.status != "unavailable" and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert health.status == "unavailable"
            assert health.last_error == "writing_operation_timeout"
            assert not monitored.done()
            assert calls == 1

            release.set()
            assert await asyncio.wait_for(monitored, timeout=0.5) is True
            assert calls == 1
        finally:
            release.set()
            if not monitored.done():
                monitored.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await monitored

    asyncio.run(exercise())


def test_retained_worker_timeout_returns_the_same_live_operation() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def blocked_operation() -> bool:
        nonlocal calls
        calls += 1
        started.set()
        release.wait(timeout=2)
        return True

    async def exercise() -> None:
        health = ReconciliationHealth()
        try:
            result = await asyncio.wait_for(
                _await_monitored_worker_call(
                    blocked_operation,
                    health=health,
                    timeout_code="writing_delivery_operation_timeout",
                    on_health_change=None,
                    retain_operation_on_timeout=True,
                    timeout_seconds=0.02,
                ),
                timeout=0.5,
            )
            assert isinstance(result, _PendingWorkerOperation)
            assert started.is_set()
            assert not result.operation.done()
            assert health.status == "unavailable"
            assert health.last_error == "writing_delivery_operation_timeout"

            release.set()
            assert await asyncio.wait_for(result.operation, timeout=0.5) is True
            assert calls == 1
        finally:
            release.set()

    asyncio.run(exercise())












def test_reconciliation_worker_is_non_blocking_and_recovers_after_io_failure() -> None:
    calls = 0

    def reconcile_once() -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            time.sleep(0.2)
            raise OSError("transient object store failure")
        return False

    runtime = SimpleNamespace(
        owners=SimpleNamespace(
            human_collaboration=SimpleNamespace(reconcile_once=reconcile_once)
        )
    )
    health = ReconciliationHealth()

    async def exercise() -> None:
        worker = asyncio.create_task(
            _reconcile_quest_initializations(runtime, health)
        )
        started = time.monotonic()
        await asyncio.sleep(0.1)
        assert time.monotonic() - started < 0.18
        deadline = time.monotonic() + 1.5
        # ``calls`` increments at invocation entry, while recovery health is
        # published only after the awaited call returns.  Wait for that whole
        # boundary instead of racing the few instructions between the two.
        while (
            calls < 2 or health.status != "ready"
        ) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert calls >= 2
        assert not worker.done()
        assert health.status == "ready"
        assert health.last_error is None
        idle_calls = calls
        await asyncio.sleep(0.25)
        assert calls == idle_calls
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass

    asyncio.run(exercise())


def test_web_lifespan_stops_provider_before_waiting_for_drafting_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    drafting_started = threading.Event()
    drafting_stopped = threading.Event()
    release_drafting = threading.Event()
    lifecycle: list[str] = []

    def process_drafting_once() -> bool:
        if drafting_started.is_set():
            return False
        drafting_started.set()
        if release_drafting.wait(timeout=2):
            lifecycle.append("drafting_stopped")
            drafting_stopped.set()
        return False

    provider = SimpleNamespace()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "lifespan-shutdown"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
    )
    original_request_stop = runtime.request_stop

    def request_stop() -> None:
        lifecycle.append("stop_requested")
        release_drafting.set()
        original_request_stop()

    monkeypatch.setattr(
        runtime.owners.human_collaboration,
        "process_drafting_once",
        process_drafting_once,
    )
    monkeypatch.setattr(runtime, "request_stop", request_stop)
    app = create_app(
        runtime,
        base_url="http://127.0.0.1:8768",
        control_key="test-control-key",
    )

    try:
        with TestClient(app):
            assert drafting_started.wait(timeout=0.5)

        assert drafting_stopped.wait(timeout=0.5)
        assert lifecycle == ["stop_requested", "drafting_stopped"]
    finally:
        release_drafting.set()
        runtime.close()


def test_unexpected_worker_failure_retries_and_is_publicly_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = SimpleNamespace()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "worker-health"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
    )
    attempts = 0

    def unexpected_failure() -> bool:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("unexpected drafting failure")

    monkeypatch.setattr(
        runtime.owners.human_collaboration,
        "process_drafting_once",
        unexpected_failure,
    )
    base_url = "http://127.0.0.1:8766"
    app = create_app(runtime, base_url=base_url, control_key="test-control-key")
    try:
        with TestClient(app, base_url=base_url) as client:
            token = runtime.authentication.issue_bootstrap_token()
            authenticated = client.post(
                "/auth/bootstrap",
                headers={"Origin": base_url},
                json={"token": token},
            )
            assert authenticated.status_code == 200

            deadline = time.monotonic() + 1
            snapshot: dict[str, object] = {}
            while time.monotonic() < deadline:
                snapshot = client.get("/api/v1/snapshot").json()
                if snapshot["readiness"]["status"] == "unavailable":
                    break
                time.sleep(0.02)

            assert snapshot["readiness"]["status"] == "unavailable"
            checks = {
                check["name"]: check for check in snapshot["readiness"]["checks"]
            }
            assert checks["quest_drafting_worker"] == {
                "name": "quest_drafting_worker",
                "status": "unavailable",
                "reason": {"code": "RuntimeError"},
            }
            deadline = time.monotonic() + 1
            while attempts < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            assert attempts >= 2
    finally:
        runtime.close()


def test_long_running_deepfetch_has_no_web_operation_watchdog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    released = threading.Event()
    calls = 0

    def process_once() -> bool:
        nonlocal calls
        calls += 1
        started.set()
        released.wait(timeout=2)
        return False

    provider = SimpleNamespace()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "deepfetch-without-web-watchdog"),
        proposal_drafter=provider,
        intent_drafting_provider=provider,
    )
    monkeypatch.setattr(runtime.deepfetch, "process_once", process_once)
    monkeypatch.setattr(
        "meta_research.web.DEEPFETCH_WORKER_WATCHDOG_SECONDS",
        0.03,
        raising=False,
    )
    base_url = "http://127.0.0.1:8766"
    app = create_app(runtime, base_url=base_url, control_key="test-control-key")
    try:
        with TestClient(app, base_url=base_url) as client:
            assert started.wait(timeout=0.5)
            time.sleep(0.08)

            readiness = client.get(
                "/internal/readiness",
                headers={"X-Meta-Research-Control": "test-control-key"},
            )
            assert readiness.status_code == 200
            assert readiness.json()["deepfetch"] == {
                "status": "ready",
                "last_error": None,
            }
            assert calls == 1
            released.set()
    finally:
        released.set()
        runtime.close()


def test_connected_sse_observes_worker_failure_and_recovery() -> None:
    failure_gate = threading.Event()
    attempts = 0

    def process_drafting_once() -> bool:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            failure_gate.wait(timeout=1)
            raise RuntimeError("unexpected drafting failure")
        return False

    runtime = SimpleNamespace(
        authentication=SimpleNamespace(session_is_valid=lambda _token: True),
        owners=SimpleNamespace(
            human_collaboration=SimpleNamespace(
                process_drafting_once=process_drafting_once
            )
        ),
        feed=SimpleNamespace(
            read_after=lambda _cursor: FeedPage(
                events=(), current_revision=1, revision_gap=False
            )
        ),
    )
    request = SimpleNamespace(
        state=SimpleNamespace(session_token="session-a"),
        is_disconnected=lambda: _async_false(),
    )

    async def exercise() -> None:
        health = ReconciliationHealth()
        updates = WorkerHealthUpdates()
        stream = _event_stream(runtime, request, 1, updates)
        worker = asyncio.create_task(
            _process_quest_drafting(runtime, health, updates.publish)
        )
        first_update = asyncio.create_task(anext(stream))
        await asyncio.sleep(0.05)
        failure_gate.set()
        unavailable_event = await asyncio.wait_for(first_update, timeout=0.5)
        assert "event: snapshot.required" in unavailable_event
        assert '"reason":"worker_health_changed"' in unavailable_event
        assert health.status == "unavailable"

        recovered_event = await asyncio.wait_for(anext(stream), timeout=1)
        assert "event: snapshot.required" in recovered_event
        assert '"reason":"worker_health_changed"' in recovered_event
        assert health.status == "ready"

        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        await stream.aclose()

    asyncio.run(exercise())


def test_new_sse_connection_reloads_snapshot_after_a_disconnected_health_change() -> None:
    updates = WorkerHealthUpdates()
    updates.publish()
    runtime = SimpleNamespace(
        authentication=SimpleNamespace(session_is_valid=lambda _token: True),
        feed=SimpleNamespace(
            read_after=lambda _cursor: FeedPage(
                events=(), current_revision=7, revision_gap=False
            )
        ),
    )
    request = SimpleNamespace(
        state=SimpleNamespace(session_token="session-a"),
        is_disconnected=lambda: _async_false(),
    )

    async def exercise() -> None:
        stream = _event_stream(runtime, request, 7, updates)
        first_frame = await asyncio.wait_for(anext(stream), timeout=0.2)
        assert "event: snapshot.required" in first_frame
        assert '"reason":"worker_health_changed"' in first_frame
        assert "id:" not in first_frame
        await stream.aclose()

    asyncio.run(exercise())


def test_sse_stops_before_delivering_an_event_after_its_session_is_revoked() -> None:
    events: list[DurableEvent] = []
    session_valid = True

    def is_valid(token: str | None) -> bool:
        return session_valid and token == "session-a"

    runtime = SimpleNamespace(
        authentication=SimpleNamespace(session_is_valid=is_valid),
        feed=SimpleNamespace(
            read_after=lambda _cursor: FeedPage(
                events=tuple(events),
                current_revision=3 if events else 2,
                revision_gap=False,
            )
        ),
    )
    request = SimpleNamespace(
        state=SimpleNamespace(session_token="session-a"),
        is_disconnected=lambda: _async_false(),
    )

    async def exercise() -> None:
        nonlocal session_valid
        stream = _event_stream(runtime, request, 2)
        assert await anext(stream) == ": keep-alive\n\n"

        session_valid = False  # Session A logs out.
        events.append(DurableEvent(3, "session_b.write", {}))

        with pytest.raises(StopAsyncIteration):
            await anext(stream)

    asyncio.run(exercise())


def test_sse_only_advances_the_durable_cursor_after_both_revision_frames() -> None:
    event = DurableEvent(3, "owner.changed", {"value": "accepted"})
    runtime = SimpleNamespace(
        authentication=SimpleNamespace(session_is_valid=lambda _token: True),
        feed=SimpleNamespace(
            read_after=lambda cursor: FeedPage(
                events=(event,) if cursor < event.revision else (),
                current_revision=event.revision,
                revision_gap=False,
            )
        ),
    )
    request = SimpleNamespace(
        state=SimpleNamespace(session_token="session-a"),
        is_disconnected=lambda: _async_false(),
    )

    async def exercise() -> None:
        interrupted = _event_stream(runtime, request, 2)
        first_frame = await anext(interrupted)
        assert "event: owner.changed" in first_frame
        assert "id:" not in first_frame
        await interrupted.aclose()

        resumed = _event_stream(runtime, request, 2)
        assert await anext(resumed) == first_frame
        commit_frame = await anext(resumed)
        assert "id: 3" in commit_frame
        assert "event: projection.updated" in commit_frame
        await resumed.aclose()

    asyncio.run(exercise())


async def _async_false() -> bool:
    return False
