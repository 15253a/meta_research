"""Retained static web_dist asset integrity check.

Retired 6-bucket MaterialUnderstanding / statement-level Diff reassessment /
legacy literature_sources tests were removed in Ticket #05; the new 3-block
MaterialUnderstanding, diff-less Reassessment, simplified LiteratureRevision,
and 5-field Question contracts are tested in
tests/test_r9_t05_creation_deepfetch_contract.py.
"""
from pathlib import Path
import re


def test_web_dist_index_html_assets_exist_on_disk():
    import meta_research

    dist_root = Path(meta_research.__file__).resolve().parent / "web_dist"
    index_html = (dist_root / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="(/assets/[^"]+)"', index_html)
    assert refs, "index.html must reference built /assets/* bundles"
    for rel in refs:
        asset_path = dist_root / rel.lstrip("/")
        assert asset_path.is_file() and asset_path.stat().st_size > 0, (
            f"Missing or empty built static asset referenced by web_dist/index.html: {rel}"
        )
