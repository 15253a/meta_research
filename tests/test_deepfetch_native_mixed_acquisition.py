from __future__ import annotations

import copy
import json
import subprocess
from dataclasses import replace
from pathlib import Path

from meta_research.deepfetch import CodexDeepFetchAdapter
from test_deepfetch_adapter import (
    DEFAULT_ACQUISITION_EFFECT,
    RecordingAcquisitionClient,
    _bind_acquisition,
    _request,
)
from test_deepfetch_native_acquisition import NativeAcquisitionRunner


class DuplicateNativeAcquisitionRunner(NativeAcquisitionRunner):
    """The model repeats an identical native tools.call acquisition event in one turn."""

    def __call__(self, argv, prompt, timeout):
        completed = super().__call__(argv, prompt, timeout)
        if "web_evidence_gate=v1" in prompt:
            return completed
        duplicate_event = {
            "type": "item.completed",
            "item": {
                "id": "native-acquisition-duplicate",
                "type": "mcp_tool_call",
                "server": "meta_research",
                "tool": "tools.call",
                "arguments": {
                    "operation_id": "agent_runtime.acquisition.request",
                    "arguments": copy.deepcopy(DEFAULT_ACQUISITION_EFFECT),
                },
                "result": {},
                "error": None,
                "status": "completed",
            },
        }
        return subprocess.CompletedProcess(
            argv,
            completed.returncode,
            completed.stdout + "\n" + json.dumps(duplicate_event),
            completed.stderr,
        )


def test_duplicate_native_acquisitions_with_same_effect_id_reuse_one_owner_effect(tmp_path: Path) -> None:
    workspace = tmp_path / "provider"
    authority = RecordingAcquisitionClient(tmp_path / "owner-artifacts")
    runner = DuplicateNativeAcquisitionRunner(workspace, authority)
    adapter = _bind_acquisition(
        CodexDeepFetchAdapter(workspace, model_ref="gpt-test", process_runner=runner),
        authority,
    )
    request = replace(
        _request(), runtime_binding=adapter.runtime_binding(),
        job_ref="deepfetch-native-duplicate-acquisition",
    )

    result = adapter.execute(request)

    assert result.completion == "complete"
    assert len(result.fulltexts) == 1
    assert len(authority.calls) == 1
    assert len(runner.calls) == 2
    checkpoint_path = next(workspace.glob("runs/*/private/protocol.json"))
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert len(checkpoint["acquisition_request_ids"]) == 1
    assert len(checkpoint["acquisition_item_proofs"]) == 1
    assert checkpoint["acquisition_item_proofs"][0]["phase"] == "turn-1"
    assert checkpoint["acquisition_item_proofs"][0]["effect_id"] == "acq-v4-1"

    replay = adapter.execute(
        replace(request, reconcile_only=True, native_session_ref=result.native_session_ref)
    )

    assert replay == result
    assert len(authority.calls) == 1
    assert len(runner.calls) == 2
