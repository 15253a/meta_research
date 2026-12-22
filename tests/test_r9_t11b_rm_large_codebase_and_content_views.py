"""Ticket #11b POSIX & SQLite behavior tests: RM large codebase intake dedupe,
0o700 run/content-views/ hardlink cache & LRU, VerifiedContentPages seek-direct
reads, content.read single-layer directory contract, and AR target-input-assets GC.
"""
from __future__ import annotations

import errno
import hashlib
import os
from pathlib import Path
import stat
import time

import pytest

from meta_research.composition import build_production_runtime
from meta_research.owners.common import OwnerConflict
import meta_research.owners.research_memory as rm_module
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.paths import prepare_data_root


# ---------------------------------------------------------------------------
# Slice 1: _store_asset_file prior dedupe, 0o400, batched <=256 dir_fd fsync,
#          >16 MiB single-pass streaming, st_ino fingerprint, memo RSS bound
# ---------------------------------------------------------------------------


def test_11b_store_asset_file_3000_files_reintake_3_changed_skips_writes_and_batches_dir_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "large_repo"
    for bucket in range(30):
        sub = repo / f"pkg_{bucket:02d}"
        sub.mkdir(parents=True)
        for idx in range(100):
            (sub / f"mod_{idx:03d}.py").write_text(
                f"# bucket={bucket} idx={idx}\nVALUE = {bucket * 1000 + idx}\n",
                encoding="utf-8",
            )

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        # Track mkstemp calls, file fsyncs, and directory fsyncs during intake.
        orig_mkstemp = rm_module.tempfile.mkstemp
        orig_fsync = rm_module.os.fsync
        stats = {"mkstemp": 0, "file_fsync": 0, "dir_fsync": 0}

        def tracked_mkstemp(*args, **kwargs):
            stats["mkstemp"] += 1
            return orig_mkstemp(*args, **kwargs)

        def tracked_fsync(fd: int):
            st = os.fstat(fd)
            if stat.S_ISDIR(st.st_mode):
                stats["dir_fsync"] += 1
            else:
                stats["file_fsync"] += 1
            return orig_fsync(fd)

        monkeypatch.setattr(rm_module.tempfile, "mkstemp", tracked_mkstemp)
        monkeypatch.setattr(rm_module.os, "fsync", tracked_fsync)

        first = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="repository",
                custody_mode="managed",
                display_name="large_repo",
                source_locator=str(repo),
                asynchronous=True,
            ),
            idempotency_key="repo-v1",
        )
        assert first.status == "queued"
        assert memory.process_asset_intake_once()
        first = memory.query_asset_intake(first.job_ref)
        assert first.status == "accepted" and first.asset is not None

        # Initial 3,000 distinct files: batched shard dir_fd fsyncs must be <= 256!
        assert stats["mkstemp"] == 3000
        assert stats["file_fsync"] == 3000
        assert 1 <= stats["dir_fsync"] <= 256

        # Spot-check stored managed objects are 0o400.
        desc1 = memory.describe_asset_export(first.asset.version_ref)
        sample_obj = memory._object_store / rm_module._managed_asset_object_path(desc1.entries[0].sha256)
        assert stat.S_IMODE(sample_obj.stat().st_mode) == 0o400

        # Modify exactly 3 files out of 3,000 and re-intake.
        for mod_idx in range(3):
            (repo / "pkg_00" / f"mod_{mod_idx:03d}.py").write_text(
                f"# modified {mod_idx}\nVALUE = -1\n",
                encoding="utf-8",
            )

        stats["mkstemp"] = 0
        stats["file_fsync"] = 0
        stats["dir_fsync"] = 0

        second = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="repository",
                custody_mode="managed",
                display_name="large_repo",
                source_locator=str(repo),
                asynchronous=True,
            ),
            idempotency_key="repo-v2",
        )
        assert second.status == "queued"
        assert memory.process_asset_intake_once()
        second = memory.query_asset_intake(second.job_ref)
        assert second.status == "accepted" and second.asset is not None
        assert second.asset.content_hash != first.asset.content_hash

        # Only the 3 changed files should write temp files, fsync files, and fsync <= 3 shard dirs!
        assert stats["mkstemp"] == 3, stats
        assert stats["file_fsync"] == 3, stats
        assert 1 <= stats["dir_fsync"] <= 3, stats
    finally:
        runtime.close()


def test_11b_store_asset_file_over_16mib_streams_single_pass_without_double_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    big = tmp_path / "big_new.bin"
    size = 17 * 1024 * 1024  # > 16 MiB
    with big.open("wb") as handle:
        handle.seek(size - 1)
        handle.write(b"Z")
    expected_digest = hashlib.file_digest(big.open("rb"), "sha256").hexdigest()

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        opens = 0
        orig_open = rm_module._open_asset_regular_file

        def counting_open(path: Path, unavailable_code: str):
            nonlocal opens
            if Path(path) == big:
                opens += 1
            return orig_open(path, unavailable_code)

        monkeypatch.setattr(rm_module, "_open_asset_regular_file", counting_open)
        digest, rel_path = memory._store_asset_file(big, size)
        assert digest == expected_digest
        assert opens == 1, f"new >16 MiB file must stream in a single pass, got {opens} opens"
        stored = memory._object_store / rel_path
        assert stored.is_file()
        assert stat.S_IMODE(stored.stat().st_mode) == 0o400

        # When expected_hash IS provided and object already exists, skip temp write & fsync.
        orig_mkstemp = rm_module.tempfile.mkstemp
        mkstemp_calls = 0

        def fail_if_mkstemp(*args, **kwargs):
            nonlocal mkstemp_calls
            mkstemp_calls += 1
            return orig_mkstemp(*args, **kwargs)

        monkeypatch.setattr(rm_module.tempfile, "mkstemp", fail_if_mkstemp)
        digest2, rel_path2 = memory._store_asset_file(big, size, expected_hash=expected_digest)
        assert digest2 == expected_digest and rel_path2 == rel_path
        assert mkstemp_calls == 0
    finally:
        runtime.close()


def test_11b_object_fingerprints_includes_st_ino_and_memo_bounds_rss(tmp_path: Path) -> None:
    target = tmp_path / "obj"
    content_a = b"A" * 64
    content_b = b"B" * 64
    digest_a = hashlib.sha256(content_a).hexdigest()
    target.write_bytes(content_a)
    assert rm_module._file_matches(target, len(content_a), digest_a) is True

    # Replace inode with same size & identical mtime_ns but different bytes: st_ino must catch it!
    old_stat = target.stat()
    replacement = tmp_path / "obj.new"
    replacement.write_bytes(content_b)
    os.utime(replacement, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))
    replacement.replace(target)
    assert target.stat().st_ino != old_stat.st_ino
    assert target.stat().st_mtime_ns == old_stat.st_mtime_ns
    assert rm_module._file_matches(target, len(content_a), digest_a) is False

    # Verify _asset_metadata_memo enforces a bounded byte budget (not unbounded 4096 huge manifests).
    assert hasattr(rm_module, "_ASSET_METADATA_MEMO_MAX_BYTES")
    assert rm_module._ASSET_METADATA_MEMO_MAX_BYTES <= 64 * 1024 * 1024


# ---------------------------------------------------------------------------
# Slice 2 & 3: content.read single-layer directory, run/content-views/ hardlink
#              & LRU, VerifiedContentPages seek-direct, AR target-input-assets GC
# ---------------------------------------------------------------------------


def _assert_no_leaked_content_fields(payload: dict[str, object]) -> None:
    forbidden_top = {
        "entries",
        "asset_binding",
        "content_hash",
        "manifest_hash",
        "selected_hash",
        "entry_hash",
        "offset_unit",
        "materialize_limit_bytes",
    }
    leaked = forbidden_top.intersection(payload.keys())
    assert not leaked, f"Leaked forbidden top-level keys: {leaked} in {list(payload.keys())}"
    access_path = payload.get("access_path")
    if isinstance(access_path, str):
        assert "objects/sha256/assets/" not in access_path, f"Leaked 64-hex object path: {access_path}"


def test_11b_content_read_single_layer_directory_5key_limit_clamp_and_single_file_entry_path(
    tmp_path: Path,
) -> None:
    from meta_research.errors import ContractViolation

    src_dir = tmp_path / "project"
    (src_dir / "src" / "nested").mkdir(parents=True)
    (src_dir / "empty_sub").mkdir()
    (src_dir / "docs").mkdir()
    (src_dir / "README.md").write_bytes(b"readme-123")  # 10 bytes
    (src_dir / "alpha.txt").write_bytes(b"alpha")  # 5 bytes
    (src_dir / "src" / "main.py").write_bytes(b"print('hi')\n")  # 12 bytes
    (src_dir / "src" / "nested" / "util.py").write_bytes(b"x = 1\n")  # 6 bytes
    (src_dir / "docs" / "guide.md").write_bytes(b"# Guide\n")  # 8 bytes

    # Also add 30 direct files in a subdir to test limit > 25 clamping to 25.
    many = src_dir / "many"
    many.mkdir()
    for i in range(30):
        (many / f"f_{i:02d}.txt").write_bytes(b"ab")

    single_file = tmp_path / "notes.txt"
    single_file.write_text("hello world", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        dir_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="project",
                source_locator=str(src_dir),
            ),
            idempotency_key="dir-1",
        ).asset
        assert dir_asset is not None
        file_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="local_path",
                custody_mode="managed",
                display_name="notes.txt",
                source_locator=str(single_file),
                media_type="text/plain",
            ),
            idempotency_key="file-1",
        ).asset
        assert file_asset is not None

        # 1. Root listing: single-layer direct children, dirs first (lexicographic) with recursive size, files second.
        root_page = memory.read_asset_content_page(dir_asset.version_ref, limit=16384)
        _assert_no_leaked_content_fields(root_page)
        assert root_page["kind"] == "directory"
        assert root_page["entry_path"] is None
        assert "custody" not in root_page  # omitted for managed
        assert "access_path_omitted_reason" not in root_page
        assert root_page["limit"] == 25  # clamped from 16384
        assert root_page["subtree_bytes"] == 10 + 5 + 12 + 6 + 8 + 60
        assert root_page["total"] == 6
        assert [(i["kind"], i["path"], i["size"]) for i in root_page["items"]] == [
            ("directory", "docs", 8),
            ("directory", "empty_sub", 0),
            ("directory", "many", 60),
            ("directory", "src", 18),
            ("file", "README.md", 10),
            ("file", "alpha.txt", 5),
        ]
        for item in root_page["items"]:
            assert set(item.keys()) == {"kind", "path", "size", "access_path", "reader"}
            assert item["access_path"] is not None
            assert Path(item["access_path"]).exists()

        # Managed view dir is 0o700 under run/content-views/<asset_version_ref>, no description.json, hardlinked!
        view_root = Path(root_page["access_path"])
        assert view_root.parent == runtime.data_root.run / "content-views"
        assert view_root.name == dir_asset.version_ref
        assert stat.S_IMODE(view_root.stat().st_mode) == 0o700
        assert not (view_root / "description.json").exists()
        # Verify hardlink shares inode with RM object store and is 0o400.
        desc = memory.describe_asset_export(dir_asset.version_ref)
        readme_entry = next(e for e in desc.entries if e.path == "README.md")
        rm_obj = memory._object_store / rm_module._managed_asset_object_path(readme_entry.sha256)
        assert (view_root / "README.md").stat().st_ino == rm_obj.stat().st_ino
        assert stat.S_IMODE((view_root / "README.md").stat().st_mode) == 0o400

        # 2. Drill into subdir "many" with limit=16384 -> clamped & echoed as 25, paginated cleanly.
        many_p1 = memory.read_asset_content_page(dir_asset.version_ref, entry_path="many", limit=16384)
        _assert_no_leaked_content_fields(many_p1)
        assert many_p1["limit"] == 25 and many_p1["total"] == 30 and many_p1["next_offset"] == 25
        assert len(many_p1["items"]) == 25
        many_p2 = memory.read_asset_content_page(dir_asset.version_ref, entry_path="many", offset=25, limit=16384)
        assert len(many_p2["items"]) == 5 and many_p2["next_offset"] is None and many_p2["limit"] == 25

        # 3. Managed plain-text single file: access_path is None (no copy, no 64-hex leak).
        text_p1 = memory.read_asset_content_page(file_asset.version_ref)
        _assert_no_leaked_content_fields(text_p1)
        assert text_p1["text"] == "hello world"
        assert text_p1["access_path"] is None

        # Single-file entry_path accepts None OR logical filename; rejects other values with ContractViolation("input.invalid").
        text_p2 = memory.read_asset_content_page(file_asset.version_ref, entry_path="notes.txt")
        assert text_p2["text"] == "hello world" and text_p2["access_path"] is None
        with pytest.raises(ContractViolation) as caught:
            memory.read_asset_content_page(file_asset.version_ref, entry_path="wrong.txt")
        assert caught.value.code == "input.invalid"
    finally:
        runtime.close()


def test_11b_large_managed_dir_threshold_narrow_src_single_binary_exempt_and_selection_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import meta_research.owners.content_views as cv_module

    # Build a directory with:
    # - blobs/huge.bin: 300 MiB sparse binary (> 256 MiB directory cap)
    # - src/a.py, src/sub/b.py: tiny source subtree
    # - secret/other.txt: sibling outside selection
    repo = tmp_path / "mixed_repo"
    (repo / "blobs").mkdir(parents=True)
    (repo / "src" / "sub").mkdir(parents=True)
    (repo / "secret").mkdir(parents=True)
    huge = repo / "blobs" / "huge.bin"
    huge_size = 300 * 1024 * 1024
    with huge.open("wb") as handle:
        handle.seek(huge_size - 1)
        handle.write(b"\x00")
    (repo / "src" / "a.py").write_text("def a(): return 1\n", encoding="utf-8")
    (repo / "src" / "sub" / "b.py").write_text("def b(): return 2\n", encoding="utf-8")
    (repo / "secret" / "other.txt").write_text("top-secret sibling\n", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        intake = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="mixed_repo",
                source_locator=str(repo),
                asynchronous=True,
            ),
            idempotency_key="mixed-repo",
        )
        assert memory.process_asset_intake_once()
        asset = memory.query_asset_intake(intake.job_ref).asset
        assert asset is not None
        # Simulate post-3-cycle GC: original source directory is gone!
        import shutil
        shutil.rmtree(repo)

        # 1. Root > 256 MiB: returns access_path=None + access_path_omitted_reason="subtree_exceeds_limit", zero materialization!
        root_page = memory.read_asset_content_page(asset.version_ref)
        _assert_no_leaked_content_fields(root_page)
        assert root_page["access_path"] is None
        assert root_page["access_path_omitted_reason"] == "subtree_exceeds_limit"
        assert root_page["subtree_bytes"] > 256 * 1024 * 1024
        assert all(item["access_path"] is None for item in root_page["items"])
        views_dir = runtime.data_root.run / "content-views"
        assert not views_dir.exists() or not [p for p in views_dir.iterdir() if not p.name.startswith("lock-")]

        # 2. Narrowed entry_path="src": materializes ONLY src/ to <asset_version_ref>__<sub12b36>/ via os.link!
        src_page = memory.read_asset_content_page(asset.version_ref, entry_path="src")
        _assert_no_leaked_content_fields(src_page)
        assert "access_path_omitted_reason" not in src_page
        src_view = Path(src_page["access_path"])
        assert src_view.parent == views_dir
        assert src_view.name.startswith(f"{asset.version_ref}__")
        assert len(src_view.name.split("__", 1)[1]) == 12
        assert (src_view / "a.py").read_text(encoding="utf-8") == "def a(): return 1\n"
        assert (src_view / "sub" / "b.py").read_text(encoding="utf-8") == "def b(): return 2\n"
        assert not (src_view / "blobs").exists()
        assert not (src_view / "secret").exists()

        # 3. File-count limit (> 20_000 files) triggers same omitted reason cleanly (test with monkeypatched threshold=1).
        with monkeypatch.context() as patch:
            patch.setattr(cv_module, "CONTENT_VIEW_MAX_FILES", 1)
            too_many = memory.read_asset_content_page(asset.version_ref, entry_path="src")
            assert too_many["access_path"] is None
            assert too_many["access_path_omitted_reason"] == "subtree_exceeds_limit"

        # 4. Single binary > 256 MiB is EXEMPT from directory limit and returns fast via 1 os.link + os.stat!
        t0 = time.monotonic()
        bin_page = memory.read_asset_content_page(asset.version_ref, entry_path="blobs/huge.bin")
        elapsed = time.monotonic() - t0
        _assert_no_leaked_content_fields(bin_page)
        assert bin_page["text"] is None
        assert bin_page["complete"] is True
        assert bin_page["next_offset"] is None
        assert bin_page["total_bytes"] == huge_size
        assert elapsed < 2.0, f"300 MiB binary stub took too long: {elapsed:.2f}s"
        bin_path = Path(bin_page["access_path"])
        assert bin_path.is_file() and bin_path.name == "huge.bin"
        assert bin_path.parent.parent == views_dir
        desc = memory.describe_asset_export(asset.version_ref)
        huge_entry = next(e for e in desc.entries if e.path == "blobs/huge.bin")
        rm_obj = memory._object_store / rm_module._managed_asset_object_path(huge_entry.sha256)
        assert bin_path.stat().st_ino == rm_obj.stat().st_ino

        # 5. EXDEV fallback copies stream-only (durable=False) and sets 0o400.
        real_link = cv_module.os.link

        def fake_exdev(src, dst, *args, **kwargs):
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        with monkeypatch.context() as patch:
            patch.setattr(cv_module.os, "link", fake_exdev)
            sel_page = memory.read_selection_page(asset.as_binding(), "src")
            _assert_no_leaked_content_fields(sel_page)
            sel_view = Path(sel_page["access_path"])
            assert sel_view.name.startswith("content_selection_")
            assert (sel_view / "a.py").read_text(encoding="utf-8") == "def a(): return 1\n"
            assert stat.S_IMODE((sel_view / "a.py").stat().st_mode) == 0o400
            # Strict sibling isolation: secret/other.txt never leaks into selection view!
            assert not (sel_view / "secret").exists()
            assert not (sel_view / "other.txt").exists()
        assert real_link is os.link
    finally:
        runtime.close()


def test_11b_linked_local_passthrough_zero_cache_and_live_inplace_reads(tmp_path: Path) -> None:
    linked = tmp_path / "live_sim"
    (linked / "sub").mkdir(parents=True)
    live_file = linked / "sub" / "data.txt"
    live_file.write_text("initial content", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="linked_local",
                display_name="live_sim",
                source_locator=str(linked),
            ),
            idempotency_key="linked-dir",
        ).asset
        assert asset is not None

        # Directory listing returns custody="linked_local", real host path, 0 cache files.
        dir_page = memory.read_asset_content_page(asset.version_ref)
        _assert_no_leaked_content_fields(dir_page)
        assert dir_page["custody"] == "linked_local"
        assert Path(dir_page["access_path"]).resolve() == linked.resolve()
        sub_page = memory.read_asset_content_page(asset.version_ref, entry_path="sub")
        assert sub_page["custody"] == "linked_local"
        assert Path(sub_page["access_path"]).resolve() == (linked / "sub").resolve()
        views_dir = runtime.data_root.run / "content-views"
        assert not views_dir.exists() or list(views_dir.iterdir()) == []

        # User edits & appends to linked_local file in place -> reads live bytes without content_drifted!
        live_file.write_text("edited live content with extra suffix!", encoding="utf-8")
        page = memory.read_asset_content_page(asset.version_ref, entry_path="sub/data.txt", offset=7, limit=12)
        _assert_no_leaked_content_fields(page)
        assert page["text"] == "live content"
        assert page["total_bytes"] == len("edited live content with extra suffix!")
        assert Path(page["access_path"]).resolve() == live_file.resolve()
    finally:
        runtime.close()


def test_11b_verified_content_pages_seek_direct_no_full_rehash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import contextmanager

    big_text = tmp_path / "big.txt"
    body = b"0123456789abcdef" * (1024 * 1024 // 16)  # 1 MiB
    big_text.write_bytes(body)

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="local_path",
                custody_mode="managed",
                display_name="big.txt",
                source_locator=str(big_text),
                media_type="text/plain",
            ),
            idempotency_key="big-seek",
        ).asset
        assert asset is not None

        bytes_read = 0
        orig_open = rm_module._open_asset_regular_file

        class CountingStream:
            def __init__(self, inner):
                self._inner = inner

            def fileno(self):
                return self._inner.fileno()

            def seek(self, *args):
                return self._inner.seek(*args)

            def read(self, n=-1):
                nonlocal bytes_read
                chunk = self._inner.read(n)
                bytes_read += len(chunk)
                return chunk

        @contextmanager
        def counting_open(path, unavailable_code):
            with orig_open(path, unavailable_code) as handle:
                yield CountingStream(handle)

        monkeypatch.setattr(rm_module, "_open_asset_regular_file", counting_open)
        page = memory.read_asset_content_page(asset.version_ref, offset=512 * 1024, limit=64)
        assert page["text"].encode("utf-8") == body[512 * 1024 : 512 * 1024 + 64]
        assert bytes_read <= 128, f"Expected O(limit) seek-direct read, but read {bytes_read} bytes"

        # Remove original workspace file (post-GC), then truncate managed object on disk -> caught by single fstat st_size == expected_size.
        big_text.unlink()
        desc = memory.describe_asset_export(asset.version_ref)
        rm_obj = memory._object_store / rm_module._managed_asset_object_path(desc.entries[0].sha256)
        rm_obj.chmod(0o600)
        rm_obj.write_bytes(b"short")
        with pytest.raises(OwnerConflict, match="content_drifted"):
            memory.read_asset_content_page(asset.version_ref, offset=0, limit=64)
    finally:
        runtime.close()


def test_11b_content_views_concurrent_reads_and_safe_lru_eviction(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        assets = []
        for idx in range(3):
            d = tmp_path / f"dir_{idx}"
            d.mkdir()
            (d / "file.txt").write_bytes(bytes([65 + idx]) * 4096)
            asset = memory.submit_asset_intake(
                AssetIntakeRequest(
                    source_kind="directory",
                    custody_mode="managed",
                    display_name=f"dir_{idx}",
                    source_locator=str(d),
                ),
                idempotency_key=f"lru-{idx}",
            ).asset
            assert asset is not None
            assets.append(asset)

        views_root = runtime.data_root.run / "content-views"

        # Concurrent reads of the same directory + concurrent LRU evictions must never fail!
        def read_dir(ver_ref: str) -> str:
            page = memory.read_asset_content_page(ver_ref)
            return str(page["access_path"])

        def sweep_lru() -> None:
            memory._content_views.evict(max_bytes=1, grace_seconds=1800)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(read_dir, assets[0].version_ref) for _ in range(12)]
            futs += [pool.submit(sweep_lru) for _ in range(4)]
            results = [f.result(timeout=15) for f in futs]

        paths = [r for r in results if isinstance(r, str)]
        assert len(set(paths)) == 1
        v0 = Path(paths[0])
        assert v0.is_dir()

        # Materialize assets[1] and assets[2], age all 3 locks > 30 min, then touch assets[1] via active read.
        v1 = Path(read_dir(assets[1].version_ref))
        v2 = Path(read_dir(assets[2].version_ref))
        old_ts = time.time() - 3600.0
        for v in (v0, v1, v2):
            lock_file = views_root / f"lock-{v.name}"
            assert lock_file.is_file()
            os.utime(lock_file, (old_ts, old_ts))

        # Active read of assets[1] refreshes os.utime(lock_path, None), protecting v1 from eviction!
        assert Path(read_dir(assets[1].version_ref)) == v1
        assert (views_root / f"lock-{v1.name}").stat().st_mtime > old_ts + 100

        # Capture RM object inode & mode for v0 before eviction.
        desc0 = memory.describe_asset_export(assets[0].version_ref)
        rm_obj0 = memory._object_store / rm_module._managed_asset_object_path(desc0.entries[0].sha256)
        obj0_ino = rm_obj0.stat().st_ino
        assert rm_obj0.stat().st_nlink >= 2

        # Run LRU with tight max_bytes=5000 and 30-min grace: v0 & v2 evicted, v1 preserved, lock-* NEVER unlinked!
        memory._content_views.evict(max_bytes=5000, grace_seconds=1800)
        assert not v0.exists() and not v2.exists()
        assert v1.is_dir()
        for v in (v0, v1, v2):
            assert (views_root / f"lock-{v.name}").is_file(), "lock-* must NEVER be unlinked"
        # RM original object inode is completely intact & st_nlink decremented cleanly back to 1.
        assert rm_obj0.is_file()
        assert rm_obj0.stat().st_ino == obj0_ino
        assert stat.S_IMODE(rm_obj0.stat().st_mode) == 0o400
        assert rm_obj0.stat().st_nlink == 1
    finally:
        runtime.close()


def test_11b_ar_target_input_assets_cleanup_reclaims_unlinked_preserves_live(tmp_path: Path) -> None:
    import fcntl
    from meta_research.target_workspace_cleanup import cleanup_completed_workspaces

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    try:
        trr = runtime.target_run_runtime
        ws_root = Path(trr._target_agent._workspace_root)
        tia_base = ws_root.parent / "target-input-assets"
        tia_base.mkdir(parents=True, exist_ok=True, mode=0o700)

        # 1. Expired unlinked entry (st_nlink == 1, 0o500 dirs + 0o400 leaf): should be removed!
        expired = tia_base / ("a" * 64)
        (expired / "content").mkdir(parents=True, mode=0o700)
        (expired / "content" / "f.bin").write_bytes(b"expired")
        (expired / "content" / "f.bin").chmod(0o400)
        (expired / "description.json").write_text("{}", encoding="utf-8")
        (expired / "description.json").chmod(0o400)
        (expired / "content").chmod(0o500)
        expired.chmod(0o500)
        (tia_base / ("lock-" + "a" * 64)).write_text("", encoding="utf-8")

        # 2. Live hardlinked entry (st_nlink == 2 with a Target workspace): must survive!
        live = tia_base / ("b" * 64)
        (live / "content").mkdir(parents=True, mode=0o700)
        live_leaf = live / "content" / "f.bin"
        live_leaf.write_bytes(b"live")
        live_leaf.chmod(0o400)
        ws_link = tmp_path / "live_ws_link.bin"
        os.link(live_leaf, ws_link)
        (live / "content").chmod(0o500)
        live.chmod(0o500)
        (tia_base / ("lock-" + "b" * 64)).write_text("", encoding="utf-8")

        # 3. Locked unlinked entry (held by active Target startup): must be skipped!
        locked = tia_base / ("c" * 64)
        (locked / "content").mkdir(parents=True, mode=0o700)
        (locked / "content" / "f.bin").write_bytes(b"locked")
        (locked / "content" / "f.bin").chmod(0o400)
        (locked / "content").chmod(0o500)
        locked.chmod(0o500)
        lock_c = tia_base / ("lock-" + "c" * 64)
        fd = os.open(lock_c, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # dry_run=True must not delete anything!
            cleanup_completed_workspaces(trr, dry_run=True, limit=10)
            assert expired.exists() and live.exists() and locked.exists()

            # dry_run=False removes ONLY expired, leaves live & locked & all lock-* intact!
            cleanup_completed_workspaces(trr, dry_run=False, limit=10)
            assert not expired.exists()
            assert live.exists() and live_leaf.stat().st_nlink == 2
            assert locked.exists()
            assert (tia_base / ("lock-" + "a" * 64)).is_file()
        finally:
            os.close(fd)
    finally:
        runtime.close()


def test_11b_mcp_content_read_contract_clamps_limit_rejects_single_file_entry_and_strips_leaks(
    tmp_path: Path,
) -> None:
    import re
    from meta_research.research_content import research_content_operations
    from meta_research.semantic_mcp import SemanticMcpGateway
    from meta_research.semantic_owner_gateway import effects_reconcile_operation
    from test_dataset_effect_scope_recovery import _scope
    from test_public_manual_question_lifecycle import _build_runtime
    from test_research_query_continuation import _quest

    runtime = _build_runtime(tmp_path / "mcp-11b")
    try:
        quest = _quest(runtime, "mcp-11b")
        memory = runtime.owners.research_memory
        graph = runtime.owners.research_graph

        # 1. Verify content.read tool description documents single-layer dirs, 256 MiB / 20,000 cap,
        #    narrowing entry_path, single binary exemption, and linked_local passthrough.
        ops = research_content_operations(
            research_graph=graph,
            research_memory=memory,
            agent_runtime=runtime.owners.agent_runtime,
            human_collaboration=runtime.owners.human_collaboration,
        )
        content_op = next(op for op in ops if op.semantic_operation_id == "research_memory.content.read")
        desc_text = content_op.description
        for needle in (
            "256 MiB",
            "20,000",
            "subtree_exceeds_limit",
            "entry_path",
            "linked_local",
            "directory",
        ):
            assert needle in desc_text, f"Missing '{needle}' in content.read description"

        scope = _scope(
            runtime,
            quest_ref=quest.quest_ref,
            run_ref=quest.quest_ref,
            root_ref=quest.question_ref,
        )
        gateway = SemanticMcpGateway((
            *ops,
            effects_reconcile_operation(
                agent_runtime=runtime.owners.agent_runtime,
                research_graph=graph,
                research_memory=memory,
            ),
        ))
        token, _ = gateway.issue_channel(
            run_ref=scope["run_ref"],
            attempt_ref=scope["attempt_ref"],
            root_session_ref=scope["root_session_ref"],
            fence_ref=scope["fence_ref"],
            capability_binding_hash=scope["runtime_binding_hash"],
            root_kind="companion",
            phase="primary",
            operation_ids=("research_memory.content.read",),
        )

        def call(**args):
            _, payload = gateway.dispatch(
                token.token,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "research_memory.content.read", "arguments": args},
                },
            )
            return payload["result"]

        # 2. Managed directory with 28 root files + nested src/main.py
        repo = tmp_path / "mcp_repo"
        (repo / "src").mkdir(parents=True)
        (repo / "src" / "main.py").write_text("print('mcp-11b')\n", encoding="utf-8")
        for idx in range(28):
            (repo / f"f_{idx:02d}.txt").write_text(f"file {idx}\n", encoding="utf-8")
        dir_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="mcp_repo",
                source_locator=str(repo),
            ),
            idempotency_key="mcp-dir",
        ).asset
        assert dir_asset is not None
        graph.accept_asset_role(
            binding=dir_asset.as_binding(),
            role="evidence",
            quest_ref=quest.quest_ref,
            idempotency_key="mcp-dir-role",
        )

        root_res = call(source_ref=dir_asset.version_ref, limit=16384)
        assert not root_res.get("isError"), root_res
        root_page = root_res["structuredContent"]
        assert root_page["kind"] == "directory"
        assert root_page["limit"] == 25
        assert len(root_page["items"]) == 25
        assert root_page["next_offset"] == 25
        assert root_page["items"][0]["kind"] == "directory"
        assert root_page["items"][0]["path"] == "src"
        for item in root_page["items"]:
            assert set(item) == {"kind", "path", "size", "access_path", "reader"}
        forbidden = {
            "entries",
            "asset_binding",
            "content_hash",
            "manifest_hash",
            "selected_hash",
            "entry_hash",
            "offset_unit",
            "materialize_limit_bytes",
        }
        assert forbidden.isdisjoint(root_page.keys())
        assert root_page["access_path"] is not None
        assert not re.search(r"[0-9a-f]{64}", str(root_page["access_path"]))

        # Drill into src/ then src/main.py using returned readers.
        src_res = call(**root_page["items"][0]["reader"]["arguments"])
        assert not src_res.get("isError"), src_res
        src_page = src_res["structuredContent"]
        assert src_page["kind"] == "directory" and src_page["entry_path"] == "src"
        assert [i["path"] for i in src_page["items"]] == ["src/main.py"]
        file_res = call(**src_page["items"][0]["reader"]["arguments"])
        assert not file_res.get("isError"), file_res
        file_page = file_res["structuredContent"]
        assert file_page["text"] == "print('mcp-11b')\n"
        assert file_page["access_path"] is None
        assert forbidden.isdisjoint(file_page.keys())

        # 3. Single-file asset: None and exact logical filename succeed; wrong entry_path returns input.invalid.
        single_path = tmp_path / "notes.txt"
        single_path.write_text("single file body", encoding="utf-8")
        single_asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="local_path",
                custody_mode="managed",
                display_name="notes.txt",
                source_locator=str(single_path),
                media_type="text/plain",
            ),
            idempotency_key="mcp-single",
        ).asset
        assert single_asset is not None
        graph.accept_asset_role(
            binding=single_asset.as_binding(),
            role="evidence",
            quest_ref=quest.quest_ref,
            idempotency_key="mcp-single-role",
        )
        ok_none = call(source_ref=single_asset.version_ref)
        assert not ok_none.get("isError"), ok_none
        assert ok_none["structuredContent"]["text"] == "single file body"
        ok_name = call(source_ref=single_asset.version_ref, entry_path="notes.txt")
        assert not ok_name.get("isError"), ok_name
        assert ok_name["structuredContent"]["text"] == "single file body"
        bad_entry = call(source_ref=single_asset.version_ref, entry_path="other.txt")
        assert bad_entry.get("isError") is True
        assert bad_entry["structuredContent"]["code"] == "input.invalid"
    finally:
        runtime.close()


def test_11b_web_api_directory_drilldown_pagination_and_binary_download(tmp_path: Path) -> None:
    import re
    import shutil
    from fastapi.testclient import TestClient
    from meta_research.web import create_app
    from test_research_datasets import _quest, _runtime

    runtime = _runtime(tmp_path / "web-11b")
    try:
        quest = _quest(runtime, "web-11b")
        memory = runtime.owners.research_memory
        graph = runtime.owners.research_graph

        repo = tmp_path / "web_repo"
        (repo / "src").mkdir(parents=True)
        (repo / "bin").mkdir(parents=True)
        (repo / "src" / "main.py").write_text("def run():\n    return 42\n", encoding="utf-8")
        bin_bytes = b"\x00\xffWEIGHTS" * 128
        (repo / "bin" / "weights.bin").write_bytes(bin_bytes)
        for idx in range(28):
            (repo / f"doc_{idx:02d}.txt").write_text(f"doc {idx}\n", encoding="utf-8")

        asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="web_repo",
                source_locator=str(repo),
            ),
            idempotency_key="web-dir",
        ).asset
        assert asset is not None
        graph.accept_asset_role(
            binding=asset.as_binding(),
            role="evidence",
            quest_ref=quest.quest_ref,
            idempotency_key="web-dir-role",
        )
        # Simulate post-GC source workspace deletion.
        shutil.rmtree(repo)

        client = TestClient(create_app(runtime, base_url="http://testserver", control_key="isolated-test"))
        auth = client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": runtime.authentication.issue_bootstrap_token()},
        )
        assert auth.status_code == 200

        # Matches web/src/api.ts sending limit=16384; backend clamps directory page to 25.
        r1 = client.get(
            "/api/v1/research-content",
            params={
                "quest_ref": quest.quest_ref,
                "source_ref": asset.version_ref,
                "version_ref": asset.version_ref,
                "offset": 0,
                "limit": 16384,
            },
        )
        assert r1.status_code == 200, r1.text
        p1 = r1.json()
        assert p1["kind"] == "directory"
        assert p1["limit"] == 25 and p1["next_offset"] == 25 and p1["total"] == 30
        assert len(p1["items"]) == 25
        assert [item["path"] for item in p1["items"][:2]] == ["bin", "src"]
        assert [item["kind"] for item in p1["items"][:2]] == ["directory", "directory"]
        assert "entries" not in p1 and "asset_binding" not in p1 and "offset_unit" not in p1
        # Verify HTTP /api/v1/research-content strips nested internal hashes (e.g. selected_evidence_binding.source_binding).
        def _assert_no_nested_hashes(obj):
            if isinstance(obj, dict):
                for key, val in obj.items():
                    assert not (isinstance(key, str) and key.endswith("_hash")), f"Leaked key {key}"
                    assert key not in {"entries", "asset_binding", "offset_unit", "materialize_limit_bytes"}
                    _assert_no_nested_hashes(val)
            elif isinstance(obj, list):
                for item in obj:
                    _assert_no_nested_hashes(item)
            elif isinstance(obj, str):
                assert not re.fullmatch(r"[0-9a-f]{64}", obj), f"Leaked 64-hex value {obj}"

        _assert_no_nested_hashes(p1)

        r2 = client.get(
            "/api/v1/research-content",
            params={
                "quest_ref": quest.quest_ref,
                "source_ref": asset.version_ref,
                "version_ref": asset.version_ref,
                "offset": p1["next_offset"],
                "limit": 16384,
            },
        )
        assert r2.status_code == 200, r2.text
        p2 = r2.json()
        assert len(p2["items"]) == 5 and p2["next_offset"] is None

        # Drill into src/ -> src/main.py via returned reader arguments.
        src_item = next(item for item in p1["items"] if item["path"] == "src")
        r_src = client.get(
            "/api/v1/research-content",
            params={"quest_ref": quest.quest_ref, **src_item["reader"]["arguments"], "limit": 16384},
        )
        assert r_src.status_code == 200, r_src.text
        p_src = r_src.json()
        assert p_src["kind"] == "directory" and p_src["entry_path"] == "src"
        assert [item["path"] for item in p_src["items"]] == ["src/main.py"]

        r_file = client.get(
            "/api/v1/research-content",
            params={"quest_ref": quest.quest_ref, **p_src["items"][0]["reader"]["arguments"], "limit": 16384},
        )
        assert r_file.status_code == 200, r_file.text
        assert r_file.json()["text"] == "def run():\n    return 42\n"

        # Drill into bin/weights.bin -> binary stub with short-ref access_path + HTTP download works.
        r_bin = client.get(
            "/api/v1/research-content",
            params={
                "quest_ref": quest.quest_ref,
                "source_ref": asset.version_ref,
                "version_ref": asset.version_ref,
                "entry_path": "bin/weights.bin",
                "limit": 16384,
            },
        )
        assert r_bin.status_code == 200, r_bin.text
        p_bin = r_bin.json()
        assert p_bin["text"] is None and p_bin["total_bytes"] == len(bin_bytes)
        assert p_bin["access_path"] is not None
        assert not re.search(r"[0-9a-f]{64}", str(p_bin["access_path"]))

        dl = client.get(
            "/api/v1/research-content/download",
            params={
                "quest_ref": quest.quest_ref,
                "source_ref": asset.version_ref,
                "version_ref": asset.version_ref,
                "entry_path": "bin/weights.bin",
            },
        )
        assert dl.status_code == 200 and dl.content == bin_bytes
    finally:
        runtime.close()


def test_11b_review_batch_dir_fsync_propagates_oserror_and_retries_pending_shard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    src_dir = tmp_path / "fsync_repo"
    src_dir.mkdir()
    (src_dir / "a.txt").write_text("durable payload alpha", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        orig_fsync_dir = rm_module._fsync_directory
        fsync_calls: list[Path] = []
        fail_once = {"fail": True}

        def flaky_fsync_dir(directory: Path) -> None:
            fsync_calls.append(directory)
            if fail_once["fail"]:
                fail_once["fail"] = False
                raise OSError(errno.EIO, "simulated shard dir fsync failure")
            return orig_fsync_dir(directory)

        monkeypatch.setattr(rm_module, "_fsync_directory", flaky_fsync_dir)

        # 1. First intake fails during batch dir_fd fsync -> must NOT accept into DB!
        first = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="fsync_repo",
                source_locator=str(src_dir),
                asynchronous=True,
            ),
            idempotency_key="fsync-fail-job",
        )
        assert first.status == "queued"
        with pytest.raises(OSError, match="simulated shard dir fsync failure"):
            memory.process_asset_intake_once()
        after_fail = memory.query_asset_intake(first.job_ref)
        assert after_fail.status != "accepted" and after_fail.asset is None
        assert len(fsync_calls) >= 1

        # 2. Retry (which hits prior dedupe on the already-replaced object!) MUST flush the pending shard dir!
        fsync_calls.clear()
        second = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="fsync_repo",
                source_locator=str(src_dir),
                asynchronous=True,
            ),
            idempotency_key="fsync-retry-job",
        )
        assert second.status == "queued"
        assert memory.process_asset_intake_once()
        after_retry = memory.query_asset_intake(second.job_ref)
        assert after_retry.status == "accepted" and after_retry.asset is not None
        assert len(fsync_calls) == 1

        # 3. Steady-state repeat intake hits dedupe with ZERO extra shard dir_fd fsync!
        fsync_calls.clear()
        third = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="fsync_repo",
                source_locator=str(src_dir),
                asynchronous=True,
            ),
            idempotency_key="fsync-steady-job",
        )
        assert third.status == "queued"
        assert memory.process_asset_intake_once()
        after_steady = memory.query_asset_intake(third.job_ref)
        assert after_steady.status == "accepted" and after_steady.asset is not None
        assert fsync_calls == []
    finally:
        runtime.close()


def test_11b_review_managed_never_falls_back_to_mutated_source_locator(tmp_path: Path) -> None:
    repo = tmp_path / "managed_hist"
    repo.mkdir()
    orig_file = repo / "model.py"
    orig_file.write_text("VERSION = 'A'\n", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="managed_hist",
                source_locator=str(repo),
            ),
            idempotency_key="hist-vA",
        ).asset
        assert asset is not None

        # User continues editing the host directory (same size as version A!).
        orig_file.write_text("VERSION = 'B'\n", encoding="utf-8")

        # Simulate missing managed object on disk -> MUST NOT fall back to host version B
        # for either direct file read or directory view materialization!
        desc = memory.describe_asset_export(asset.version_ref)
        rm_obj = memory._object_store / rm_module._managed_asset_object_path(desc.entries[0].sha256)
        rm_obj.unlink()

        with pytest.raises(OwnerConflict, match="content_unavailable"):
            memory.read_asset_content_page(asset.version_ref, entry_path="model.py")
        with pytest.raises(OwnerConflict, match="content_unavailable"):
            memory.read_asset_content_page(asset.version_ref)
        assert not (runtime.data_root.run / "content-views" / asset.version_ref).exists()
    finally:
        runtime.close()


def test_11b_review_directory_cache_hit_is_lazy_and_special_manifest_paths_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "lazy_and_special"
    repo.mkdir()
    # Leading-space filename + deeply nested >1024-byte relative path accepted by RM.
    (repo / " leading.txt").write_text("leading-space-ok", encoding="utf-8")
    deep_dir = repo
    for idx in range(18):
        deep_dir = deep_dir / (f"segment_{idx:02d}_" + ("x" * 52))
    deep_dir.mkdir(parents=True)
    deep_file = deep_dir / "deep.txt"
    deep_file.write_text("deep-path-ok", encoding="utf-8")
    deep_rel = deep_file.relative_to(repo).as_posix()
    assert len(deep_rel.encode("utf-8")) > 1024
    for idx in range(28):
        (repo / f"p_{idx:02d}.txt").write_text(f"p{idx}", encoding="utf-8")

    runtime = build_production_runtime(prepare_data_root(tmp_path / "data"))
    memory = runtime.owners.research_memory
    try:
        asset = memory.submit_asset_intake(
            AssetIntakeRequest(
                source_kind="directory",
                custody_mode="managed",
                display_name="lazy_and_special",
                source_locator=str(repo),
            ),
            idempotency_key="lazy-special",
        ).asset
        assert asset is not None

        # First read materializes the view into run/content-views/.
        p1 = memory.read_asset_content_page(asset.version_ref, offset=0, limit=25)
        assert p1["access_path"] is not None and p1["next_offset"] == 25

        # Cache hit on page 2 (and repeated page 1) must NOT call _entry_candidates!
        candidate_calls = 0
        orig_candidates = memory._asset_content_pages._entry_candidates

        def spy_candidates(*args, **kwargs):
            nonlocal candidate_calls
            candidate_calls += 1
            return orig_candidates(*args, **kwargs)

        monkeypatch.setattr(memory._asset_content_pages, "_entry_candidates", spy_candidates)
        p2 = memory.read_asset_content_page(asset.version_ref, offset=25, limit=25)
        p1_again = memory.read_asset_content_page(asset.version_ref, offset=0, limit=25)
        assert p2["access_path"] == p1["access_path"] == p1_again["access_path"]
        assert candidate_calls == 0

        # Leading-space filename and >1024-byte nested path emitted by directory ReaderRefs round-trip cleanly!
        leading_item = next(item for item in p1["items"] + p2["items"] if item["path"] == " leading.txt")
        lead_page = memory.read_asset_content_page(
            asset.version_ref, entry_path=leading_item["reader"]["arguments"]["entry_path"]
        )
        assert lead_page["text"] == "leading-space-ok"

        deep_page = memory.read_asset_content_page(asset.version_ref, entry_path=deep_rel)
        assert deep_page["text"] == "deep-path-ok"
    finally:
        runtime.close()


