"""RM asset content pages use single fstat + seek(offset) direct reads (#11b)."""
from contextlib import contextmanager
import os

import pytest
from sqlalchemy import text

from meta_research.owners.common import OwnerConflict
from meta_research.owners.research_memory import AssetIntakeRequest
import meta_research.owners.research_memory as rm
from test_public_research_asset_roles import _runtime


@pytest.fixture
def owner(tmp_path):
    runtime = _runtime(tmp_path / "root")
    yield runtime.owners.research_memory
    runtime.close()


def accepted(owner, path, body, *, custody="linked_local", key="source"):
    path.write_bytes(body)
    result = owner.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="local_path",
            custody_mode=custody,
            display_name=path.name,
            source_locator=str(path),
            media_type="text/plain",
        ),
        idempotency_key=key,
    )
    assert result.asset is not None
    return result.asset


def count_io(monkeypatch):
    observed = {"bytes": 0}
    original = rm._open_asset_regular_file

    class File:
        def __init__(self, source):
            self.source = source

        def fileno(self):
            return self.source.fileno()

        def seek(self, *args):
            return self.source.seek(*args)

        def read(self, *args):
            value = self.source.read(*args)
            observed["bytes"] += len(value)
            return value

    @contextmanager
    def opened(*args, **kwargs):
        with original(*args, **kwargs) as source:
            yield File(source)

    monkeypatch.setattr(rm, "_open_asset_regular_file", opened)
    return observed


@pytest.mark.parametrize("custody", ["linked_local", "managed"])
def test_real_owner_each_page_seeks_directly_without_full_rehash_or_copy(
    owner, tmp_path, monkeypatch, custody
):
    body = b"0123456789abcdef" * (1024 * 1024 // 16)
    path = tmp_path / "corpus.txt"
    asset = accepted(owner, path, body, custody=custody)
    before = {str(p.relative_to(owner._object_store)) for p in owner._object_store.rglob("*")}
    io = count_io(monkeypatch)
    for offset in (0, 8192, 16384):
        page = owner.read_asset_content_page(asset.version_ref, offset=offset, limit=8192)
        assert page["text"].encode() == body[offset : offset + 8192]
        assert page["source_ref"] == page["version_ref"] == asset.version_ref
        assert "content_hash" not in page
        assert "offset_unit" not in page
        if custody == "linked_local":
            assert page["custody"] == "linked_local"
            assert page["access_path"] == str(path.resolve())
        else:
            assert "custody" not in page
            assert page["access_path"] is None
    assert io["bytes"] <= 3 * 8192, io
    assert {str(p.relative_to(owner._object_store)) for p in owner._object_store.rglob("*")} == before
    assert path.read_bytes() == body


def test_linked_local_reads_live_bytes_and_reports_missing(owner, tmp_path):
    path = tmp_path / "mutable.txt"
    body = b"a" * (2 * 1024 * 1024)
    asset = accepted(owner, path, body, custody="linked_local")
    assert owner.read_asset_content_page(asset.version_ref, offset=1024 * 1024, limit=32)["text"] == "a" * 32

    # In-place modification (same size or grown) reads live bytes without content_drifted.
    with path.open("r+b") as changed:
        changed.write(b"b")
    assert owner.read_asset_content_page(asset.version_ref, offset=0, limit=8)["text"] == "baaaaaaa"
    path.write_bytes(b"live-updated-content")
    live_page = owner.read_asset_content_page(asset.version_ref, offset=0, limit=64)
    assert live_page["text"] == "live-updated-content"
    assert live_page["total_bytes"] == len(b"live-updated-content")
    assert live_page["custody"] == "linked_local"

    path.unlink()
    with pytest.raises(OwnerConflict, match="content_unavailable"):
        owner.read_asset_content_page(asset.version_ref, offset=0, limit=32)


def test_managed_object_size_mismatch_reports_content_drifted(owner, tmp_path):
    path = tmp_path / "managed.txt"
    body = b"a" * 4096
    asset = accepted(owner, path, body, custody="managed")
    path.unlink()
    assert owner.read_asset_content_page(asset.version_ref, offset=100, limit=16)["text"] == "a" * 16

    _, _, _, manifest = owner._receipt_verifier._asset_export_source(asset.version_ref)
    obj_path = owner._object_store / manifest["entries"][0]["object_path"]
    os.chmod(obj_path, 0o600)
    obj_path.write_bytes(b"short")
    with pytest.raises(OwnerConflict, match="content_drifted"):
        owner.read_asset_content_page(asset.version_ref, offset=0, limit=16)


def test_warm_byte_signature_never_bypasses_receipt_verification(owner, tmp_path, monkeypatch):
    asset = accepted(owner, tmp_path / "receipt.txt", b"accepted bytes")
    io = count_io(monkeypatch)
    owner.read_asset_content_page(asset.version_ref, limit=2)
    before = io["bytes"]
    with owner._database.write() as connection:
        connection.execute(
            text("UPDATE rm_asset_versions SET receipt_hash=:hash WHERE version_ref=:ref"),
            {"hash": "0" * 64, "ref": asset.version_ref},
        )
    with pytest.raises(OwnerConflict, match="asset_receipt_invalid"):
        owner.read_asset_content_page(asset.version_ref, offset=2, limit=2)
    assert io["bytes"] == before


def test_directory_metadata_then_exact_entry_is_bounded(owner, tmp_path, monkeypatch):
    root = tmp_path / "directory"
    root.mkdir()
    (root / "a.txt").write_bytes(b"first")
    (root / "b.txt").write_bytes(b"second")
    asset = owner.submit_asset_intake(
        AssetIntakeRequest(
            source_kind="local_path",
            custody_mode="linked_local",
            display_name="directory",
            source_locator=str(root),
        ),
        idempotency_key="directory",
    ).asset
    io = count_io(monkeypatch)
    listing = owner.read_asset_content_page(asset.version_ref, limit=1)
    assert listing["kind"] == "directory"
    assert listing["custody"] == "linked_local"
    assert listing["next_offset"] == 1
    assert len(listing["items"]) == 1
    assert listing["items"][0]["path"] == "a.txt"
    assert set(listing["items"][0]) == {"kind", "path", "size", "access_path", "reader"}
    assert "offset_unit" not in listing
    assert "entries" not in listing
    assert io["bytes"] == 0
    page = owner.read_asset_content_page(asset.version_ref, entry_path="b.txt", offset=1, limit=3)
    assert page["text"] == "eco" and len(page["text"].encode()) == 3
    with pytest.raises(OwnerConflict, match="content_entry_invalid"):
        owner.read_asset_content_page(asset.version_ref, entry_path="../b.txt")
