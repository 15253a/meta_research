"""Concurrent Writing launches create isolated sessions with zero cross-session busy and exact idempotency replay."""
import pytest

from test_public_manual_question_lifecycle import _accept_root_question, _build_runtime


@pytest.mark.parametrize("competitor_kind", ["writing", "ordinary"])
def test_writing_launch_is_isolated_from_competing_requests_and_replays_idempotently(tmp_path, competitor_kind):
    runtime = _build_runtime(tmp_path / "runtime")
    try:
        quest, _ = _accept_root_question(runtime, "atomic-writing")
        human = runtime.owners.human_collaboration
        scope = "quest:" + quest
        before = human.query_companion(scope)
        writing = {"requirements": "Keep the evidence boundary."}

        queued = human.send_companion_message(
            scope, "First writing request", "first-writing", writing_request=writing
        )
        assert queued["session_ref"] != before["session_ref"]

        # Under multi-session (#12c-1), a competing writing or ordinary request
        # MUST NOT trigger companion_session_busy; each lands in its own isolated session.
        competing = human.send_companion_message(
            scope,
            "Competing request",
            "competing-request",
            writing_request=writing if competitor_kind == "writing" else None,
        )
        assert competing["interaction_ref"] != queued["interaction_ref"]
        assert competing["session_ref"] != queued["session_ref"]
        if competitor_kind == "ordinary":
            assert competing["session_ref"] == before["session_ref"]
        else:
            assert competing["session_ref"] != before["session_ref"]

        # Idempotent replay returns the exact original turn and session.
        replay = human.send_companion_message(
            scope, "First writing request", "first-writing", writing_request=writing
        )
        assert replay["interaction_ref"] == queued["interaction_ref"]
        assert replay["session_ref"] == queued["session_ref"]
        # Primary assistant session generation is undisturbed by writing launches.
        assert human.query_companion(scope)["native_session_generation"] == before["native_session_generation"]
    finally:
        runtime.close()
