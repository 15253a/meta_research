from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys

import pytest

from meta_research.deepfetch import (
    DeepFetchUnavailable,
    _deepfetch_skill_root,
    _import_v4_public_artifacts,
)
from test_deepfetch_adapter import PROTOTYPE_FINAL, PROTOTYPE_LEDGER, _empty_reading


@pytest.mark.parametrize("origins", [[], [{"receipt_ref": "rm_asset_receipt_d3acf857920143a0a1c2ea45c8a28d3c"}]])
def test_provided_material_receipt_is_not_a_supplemental_discovery_receipt(tmp_path, origins):
    """The actual final CLI must explain the same boundary as the host importer."""
    paper_id = "doi:10.1000/example@" + hashlib.sha256(b"published").hexdigest()[:12]
    ledger = copy.deepcopy(PROTOTYPE_LEDGER)
    paper = ledger["papers"].pop(next(iter(ledger["papers"])))
    paper["identity"]["paper_id"] = paper_id
    paper.update(paper_version="published", discovery_origins=origins, fulltext_path=None)
    paper["reading"] = _empty_reading()
    ledger.update(schema_version="deepfetch.papers.v4.1", paper_order=[paper_id],
                  papers={paper_id: paper}, missing_fulltexts=[paper_id],
                  limitations=["Provided material does not contain the full paper."])
    ledger["run"].update(dimensions_used=[], active_search_elapsed_seconds=0)
    public = tmp_path / "public"
    (public / "fulltext").mkdir(parents=True)
    (public / "papers.json").write_text(json.dumps(ledger), encoding="utf-8")
    (public / "summary.md").write_text(f"Provided material only [{paper_id}].", encoding="utf-8")
    envelope = copy.deepcopy(PROTOTYPE_FINAL)
    envelope.update(completion="limited", limitations=ledger["limitations"])
    envelope["workflow"]["reader_assignments"] = []

    completed = subprocess.run([
        sys.executable, str(_deepfetch_skill_root() / "scripts" / "papers.py"),
        "validate", "--out-dir", str(public), "--final",
        "--literature-access-mode", "provided_only",
    ], capture_output=True, text=True)
    if origins:
        assert completed.returncode != 0
        assert "provided_only requires discovery_origins=[]" in completed.stdout + completed.stderr
        with pytest.raises(DeepFetchUnavailable, match="deepfetch_source_provenance_invalid"):
            _import_v4_public_artifacts(public, envelope, acquisition_request_ids=(),
                acquisition_item_proofs=(), literature_access_mode="provided_only")
    else:
        assert completed.returncode == 0, completed.stdout + completed.stderr
        imported = _import_v4_public_artifacts(public, envelope, acquisition_request_ids=(),
            acquisition_item_proofs=(), literature_access_mode="provided_only")
        assert imported[5]["papers"][paper_id]["discovery_origins"] == []
        assert imported[0] == "limited"


def test_without_supplemental_sources_rejects_invented_discovery_origins_at_upsert_and_validate(tmp_path):
    """When host disables discovery_origins (no supplemental sources), upsert & validate fail fast."""
    import os

    script = str(_deepfetch_skill_root() / "scripts" / "papers.py")
    public = tmp_path / "public"
    env = {
        **os.environ,
        "META_RESEARCH_DEEPFETCH_PUBLIC_OUTPUT_ROOT": str(public),
        "META_RESEARCH_DEEPFETCH_ALLOW_DISCOVERY_ORIGINS": "0",
    }
    init = subprocess.run(
        [sys.executable, script, "init", "--topic", "Time series XAI", "--intensity", "medium"],
        capture_output=True, text=True, env=env,
    )
    assert init.returncode == 0, init.stdout + init.stderr

    bad_payload = tmp_path / "bad.json"
    bad_payload.write_text(json.dumps({
        "title": "Axiomatic Attribution for Deep Networks",
        "arxiv_id": "1703.01365v2",
        "paper_version": "v2",
        "discovery_origins": [{"receipt_ref": "arxiv_search:1703.01365:2026-12-07"}],
    }), encoding="utf-8")
    bad_upsert = subprocess.run(
        [sys.executable, script, "upsert", "--input", str(bad_payload)],
        capture_output=True, text=True, env=env,
    )
    assert bad_upsert.returncode != 0
    assert "discovery_origins must be []" in bad_upsert.stdout + bad_upsert.stderr

    good_payload = tmp_path / "good.json"
    good_payload.write_text(json.dumps({
        "title": "Axiomatic Attribution for Deep Networks",
        "arxiv_id": "1703.01365v2",
        "paper_version": "v2",
        "discovery_origins": [],
    }), encoding="utf-8")
    good_upsert = subprocess.run(
        [sys.executable, script, "upsert", "--input", str(good_payload)],
        capture_output=True, text=True, env=env,
    )
    assert good_upsert.returncode == 0, good_upsert.stdout + good_upsert.stderr

    # Also verify validate catches manually tampered non-empty discovery_origins in oa_only mode
    ledger_path = public / "papers.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    paper = next(iter(ledger["papers"].values()))
    paper["discovery_origins"] = [{"receipt_ref": "openalex_search:1703.01365:2026-12-07"}]
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    bad_validate = subprocess.run(
        [sys.executable, script, "validate", "--final", "--literature-access-mode", "oa_only"],
        capture_output=True, text=True, env=env,
    )
    assert bad_validate.returncode != 0
    assert "discovery_origins must be []" in bad_validate.stdout + bad_validate.stderr

