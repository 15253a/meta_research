"""Directory creation references report partial coverage without inventing a file reader."""
import os

import pytest

from test_public_first_question_deepfetch import _authenticate
from test_public_reference_creation import reference_ready, reference_runtime


pytestmark = pytest.mark.skipif(
    os.name != "posix" or os.geteuid() != 0,
    reason="requires actual protected creation runtime",
)


def test_directory_without_selected_original_keeps_coverage_without_inventing_a_reader(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "note.txt").write_text("Original16; deliberately not retained.")
    runtime, _ = reference_runtime(tmp_path / "runtime", selection="result")
    client, headers = _authenticate(runtime)
    try:
        ready = reference_ready(runtime, client, headers, source)
        directory = next(item for item in ready["creation_basis"]["sources"] if item["binding"] is None)
        assert directory["reader"] is None
        assert directory["retained_files"] == []
        assert directory["coverage"]["read_status"] == "partial"
        assert directory["coverage"]["unread_scope"]
    finally:
        client.close()
        runtime.close()
