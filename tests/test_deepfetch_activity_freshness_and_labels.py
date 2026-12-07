from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from meta_research.composition import build_production_runtime
from meta_research.deepfetch import (
    CodexDeepFetchAdapter,
    DeepFetchProviderRequest,
    DeepFetchResult,
)
from meta_research.owners.common import canonical_hash
from meta_research.paths import prepare_data_root
from meta_research.provider_supervisor import (
    SUPERVISOR_HEARTBEAT_SCHEMA,
    ensure_transport_key,
    write_transport_envelope,
)

from tests.test_public_first_question_deepfetch import (
    BlockingDeepFetchProvider,
    DeterministicProbe,
    RecordingAcquisitionProvider,
    SnapshotAwareProposalDrafter,
    _authenticate,
    _open_and_queue_deepfetch,
)


def _setup_segment(tmp_path: Path) -> tuple[CodexDeepFetchAdapter, str, str, Path]:
    workspace = tmp_path / "provider"
    adapter = CodexDeepFetchAdapter(workspace)
    binding = adapter.runtime_binding()
    binding_hash = canonical_hash(binding.as_dict())
    job_ref = "deepfetch-run:freshness"
    provider_job_ref = f"{job_ref}:v4-turn:0"
    adapter._register_provider_turn(
        root_job_ref=job_ref,
        turn_number=0,
        provider_job_ref=provider_job_ref,
        runtime_binding_hash=binding_hash,
    )
    operation = adapter._provider_operation_root(provider_job_ref, binding_hash)
    segment = operation / "deepfetch-initial"
    segment.mkdir(parents=True)
    return adapter, job_ref, binding_hash, segment


def test_recent_activity_snapshot_tracks_stdout_growth_and_heartbeat(
    tmp_path: Path,
) -> None:
    adapter, job_ref, binding_hash, segment = _setup_segment(tmp_path)
    stdout = segment / "stdout.jsonl"
    stdout.write_bytes(b'{"type":"unknown.unmapped"}\n')
    first_mtime = 1_700_000_100.0
    os.utime(stdout, (first_mtime, first_mtime))

    snap1 = adapter.recent_activity_snapshot(job_ref, binding_hash)
    assert snap1["events"] == ()
    assert snap1["stdout_bytes"] == stdout.stat().st_size
    assert snap1["last_stdout_at"] == first_mtime
    assert snap1["heartbeat_at"] is None
    assert snap1["last_activity_at"] == first_mtime

    # Appending unmapped or partial bytes still increases stdout_bytes and last_stdout_at.
    with stdout.open("ab") as stream:
        stream.write(b'{"type":"item.started","item":')
    second_mtime = 1_700_000_140.0
    os.utime(stdout, (second_mtime, second_mtime))

    snap2 = adapter.recent_activity_snapshot(job_ref, binding_hash)
    assert snap2["stdout_bytes"] > snap1["stdout_bytes"]
    assert snap2["last_stdout_at"] == second_mtime
    assert snap2["last_activity_at"] == second_mtime

    # Signed supervisor-heartbeat.json updates heartbeat_at and last_activity_at.
    _key_path, key = ensure_transport_key(adapter._workspace)
    heartbeat_time = 1_700_000_195.5
    write_transport_envelope(
        segment / "supervisor-heartbeat.json",
        {
            "schema_ref": SUPERVISOR_HEARTBEAT_SCHEMA,
            "invocation_hash": "a" * 64,
            "phase": "running",
            "observed_at": heartbeat_time,
            "supervisor_process_id": 12345,
            "supervisor_process_group": 12345,
        },
        key,
    )
    snap3 = adapter.recent_activity_snapshot(job_ref, binding_hash)
    assert snap3["heartbeat_at"] == heartbeat_time
    assert snap3["last_stdout_at"] == second_mtime
    assert snap3["last_activity_at"] == heartbeat_time


def test_deepfetch_rich_allowlisted_labels_without_content_leakage(
    tmp_path: Path,
) -> None:
    adapter, job_ref, binding_hash, segment = _setup_segment(tmp_path)
    secret = "SECRET_QUERY_TOKEN https://private.invalid/secret /secret/local/path"
    raw_events = [
        {"type": "error", "message": f"Reconnecting 1/5 {secret}"},
        {
            "type": "item.started",
            "item": {"id": "r-1", "type": "reasoning", "text": secret},
        },
        {
            "type": "item.completed",
            "item": {"id": "r-2", "type": "reasoning", "text": secret},
        },
        {
            "type": "item.started",
            "item": {
                "id": "c-1",
                "type": "collab_tool_call",
                "tool": "spawn_agent",
                "prompt": secret,
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "c-2",
                "type": "collab_tool_call",
                "tool": "wait",
                "status": "completed",
                "output": secret,
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "c-3",
                "type": "collab_tool_call",
                "tool": "send_input",
                "status": "completed",
                "input": secret,
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "c-4",
                "type": "collab_tool_call",
                "tool": "close_agent",
                "status": "completed",
            },
        },
        {
            "type": "item.started",
            "item": {
                "id": "cmd-oa",
                "type": "command_execution",
                "command": f"python3 openalex.py --query '{secret}'",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "cmd-arxiv",
                "type": "command_execution",
                "command": f"python3 arxiv.py --id 2501.00001 {secret}",
                "status": "completed",
            },
        },
        {
            "type": "item.started",
            "item": {
                "id": "cmd-prep",
                "type": "command_execution",
                "command": f"python3 papers.py prepare-readers {secret}",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "cmd-upd",
                "type": "command_execution",
                "command": f"python3 papers.py upsert {secret}",
                "status": "completed",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "cmd-fin",
                "type": "command_execution",
                "command": f"python3 papers.py finalize {secret}",
                "status": "completed",
            },
        },
    ]
    (segment / "stdout.jsonl").write_bytes(
        b"".join(json.dumps(e).encode("utf-8") + b"\n" for e in raw_events)
    )

    events = adapter.recent_activity_events(job_ref, binding_hash)
    assert [e["label"] for e in events] == [
        "上游连接波动，正在自动重连",
        "正在分析与规划下一步",
        "分析推理已完成",
        "正在分派独立阅读子任务",
        "独立阅读子任务已返回结果",
        "已向独立阅读子任务补充指令",
        "独立阅读子任务已收尾",
        "正在通过 OpenAlex 检索文献",
        "arXiv 文献核验完成",
        "正在整理独立阅读任务与结果",
        "文献台账已更新",
        "文献台账校验完成",
    ]
    serialized = json.dumps(events, ensure_ascii=False)
    assert secret not in serialized
    assert "openalex.py" not in serialized
    assert "arxiv.py" not in serialized
    assert "papers.py" not in serialized
    assert all(
        set(event) == {"sequence", "category", "status", "label"}
        for event in events
    )


class SnapshotBlockingDeepFetchProvider(BlockingDeepFetchProvider):
    def __init__(self) -> None:
        super().__init__()
        self.snapshot_payload: dict[str, object] = {
            "events": (
                {
                    "sequence": 1,
                    "category": "session",
                    "status": "completed",
                    "label": "DeepFetch 会话已启动",
                },
                {
                    "sequence": 2,
                    "category": "web_search",
                    "status": "running",
                    "label": "正在通过 OpenAlex 检索文献",
                },
            ),
            "last_stdout_at": 1_700_000_500.25,
            "stdout_bytes": 4096,
            "heartbeat_at": 1_700_000_510.5,
            "last_activity_at": 1_700_000_510.5,
        }

    def recent_activity_snapshot(
        self,
        job_ref: str,
        runtime_binding_hash: str,
    ) -> dict[str, object]:
        assert job_ref
        assert runtime_binding_hash
        return self.snapshot_payload


def test_http_quest_initialization_exposes_deepfetch_freshness_outside_run(
    tmp_path: Path,
) -> None:
    provider = SnapshotBlockingDeepFetchProvider()
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "data"),
        proposal_drafter=SnapshotAwareProposalDrafter(),
        deepfetch_provider=provider,
        host_compute_probe=DeterministicProbe(),
        acquisition_provider=RecordingAcquisitionProvider(),
    )
    client, write_headers = _authenticate(runtime)
    worker_errors: list[BaseException] = []
    worker = None
    try:
        initialization_id, _queued = _open_and_queue_deepfetch(
            client, write_headers, key_prefix="freshness-http"
        )

        def run_worker() -> None:
            try:
                runtime.deepfetch.process_once()
            except BaseException as error:  # pragma: no cover
                worker_errors.append(error)

        worker = threading.Thread(target=run_worker, daemon=True)
        worker.start()
        assert provider.started.wait(timeout=5)

        response = client.get(
            f"/api/v1/quest-initializations/{initialization_id}"
        )
        assert response.status_code == 200
        deepfetch = response.json()["deepfetch"]
        assert deepfetch["last_activity_at"] == 1_700_000_510.5
        assert deepfetch["last_stdout_at"] == 1_700_000_500.25
        assert deepfetch["heartbeat_at"] == 1_700_000_510.5
        assert deepfetch["stdout_bytes"] == 4096
        assert deepfetch["recent_events"] == list(provider.snapshot_payload["events"])
        assert "recent_activity_events" not in deepfetch["run"]
        assert "last_activity_at" not in deepfetch["run"]
        assert "last_stdout_at" not in deepfetch["run"]
        assert "heartbeat_at" not in deepfetch["run"]
        assert "stdout_bytes" not in deepfetch["run"]
    finally:
        provider.release.set()
        if worker is not None:
            worker.join(timeout=5)
        client.close()
        runtime.close()
    assert worker is not None and not worker.is_alive()
    assert worker_errors == []
