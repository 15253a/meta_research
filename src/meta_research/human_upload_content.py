"""Exact uploaded human materials retained in their accepting HC commands."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import secrets

from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    binary_byte_page,
    canonical_reader,
    decode_utf8_window,
    text_byte_page,
)


def _document(value, code):
    try:
        result = json.loads(value)
    except (TypeError, ValueError) as error:
        raise OwnerConflict(code) from error
    if not isinstance(result, dict):
        raise OwnerConflict(code)
    return result


def resolve_human_response_version(human, *, quest_ref: str, source_ref: str) -> str:
    """Resolve the immutable response content hash for an exact response_ref within quest_ref."""
    database = getattr(human, "_database", None)
    response_row = None
    if database is not None:
        with database.read_snapshot() as connection:
            response_row = connection.execute(
                text("SELECT request_ref FROM hc_human_request_responses WHERE response_ref=:ref"),
                {"ref": source_ref},
            ).first()
    if response_row is None:
        raise OwnerConflict("content_source_unbound")
    selected = human.query_research_help_response(
        response_row.request_ref, source_ref, quest_ref=quest_ref
    )
    return canonical_hash(selected["response"])


def _response_uploads(human, connection, quest_ref, source_ref, version_ref, *, respect_visibility: bool = False):
    response_row = connection.execute(text(
        "SELECT request_ref,command_hash FROM hc_human_request_responses WHERE response_ref=:ref"),
        {"ref": source_ref}).first()
    if response_row is None:
        raise OwnerConflict("content_source_unbound")
    selected = human.query_research_help_response(response_row.request_ref, source_ref, quest_ref=quest_ref)
    response = selected["response"]
    if canonical_hash(response) != version_ref:
        raise OwnerConflict("content_version_unbound")
    if "delivery" not in response:
        return [], {}, "human_response_spool_invalid"
    receipt = human._fact_verifier.verify_reply_delivery(request_ref=response_row.request_ref, response_ref=source_ref)
    row = connection.execute(text(
        "SELECT * FROM hc_reply_deliveries WHERE request_ref=:request AND response_ref=:response AND state='ready'"),
        {"request": response_row.request_ref, "response": source_ref}).first()
    if row is None:
        raise OwnerConflict("human_response_delivery_unverified")
    spool = _document(row.command_json, "human_response_spool_invalid")
    command = spool.get("reply")
    destination = _document(row.destination_json, "human_response_spool_invalid")
    if (not isinstance(command, dict) or canonical_hash(command) != row.command_hash
            or response_row.command_hash != row.command_hash
            or canonical_hash({"command_hash": row.command_hash, "destination": destination}) != row.manifest_hash
            or receipt.get("delivery_ref") != row.delivery_ref
            or destination.get("quest_ref") != quest_ref
            or destination.get("human_request_ref") != response_row.request_ref):
        raise OwnerConflict("human_response_spool_invalid")
    uploads = [item for item in command.get("materials", []) if item.get("kind") == "upload"]
    published = receipt.get("uploaded_files", [])
    expected = [{"workspace_ref": destination["workspace_ref"],
        "path": "inbox/" + canonical_hash({"delivery_ref": row.delivery_ref}) + "/" + item["relative_path"],
        "sha256": item["sha256"]} for item in uploads]
    if published != expected:
        raise OwnerConflict("human_response_delivery_unverified")
    visibility_by_path: dict[str, bool] = {}
    if respect_visibility and uploads:
        mat_rows = connection.execute(
            text(
                "SELECT r.selection_json, r.visible_to_agents "
                "FROM hc_work_material_references r "
                "JOIN hc_work_material_submissions s USING(submission_ref) "
                "WHERE s.idempotency_key=:key AND s.state='ready'"
            ),
            {"key": row.idempotency_key},
        ).all()
        abs_visibility: dict[str, bool] = {}
        for mat_row in mat_rows:
            try:
                sel = json.loads(mat_row.selection_json) if mat_row.selection_json else {}
            except ValueError:
                sel = {}
            abs_path = sel.get("absolute_path") if isinstance(sel, dict) else None
            if isinstance(abs_path, str):
                abs_visibility[abs_path] = bool(getattr(mat_row, "visible_to_agents", 1))
        for saved in spool.get("upload_selections", ()):
            if isinstance(saved, dict) and isinstance(saved.get("relative_path"), str):
                sel = saved.get("selection")
                abs_path = sel.get("absolute_path") if isinstance(sel, dict) else None
                if isinstance(abs_path, str) and abs_path in abs_visibility:
                    visibility_by_path[saved["relative_path"]] = abs_visibility[abs_path]
    return uploads, visibility_by_path, "human_response_spool_invalid"


def _uploads(human, *, quest_ref, source_ref, version_ref, respect_visibility: bool = False):
    database = getattr(human, "_database", None)
    if database is None:
        return [], {}, "human_response_spool_invalid"
    with database.read_snapshot() as connection:
        uploads, visibility_by_path, code = _response_uploads(
            human, connection, quest_ref, source_ref, version_ref, respect_visibility=respect_visibility
        )
    paths = set()
    for item in uploads:
        if (not isinstance(item, dict) or not isinstance(item.get("relative_path"), str)
                or not item["relative_path"] or item["relative_path"] in paths
                or not isinstance(item.get("media_type"), str)
                or not isinstance(item.get("content_base64"), str)):
            raise OwnerConflict(code)
        paths.add(item["relative_path"])
    return uploads, visibility_by_path, code


def _bytes(upload, code):
    try:
        content = base64.b64decode(upload["content_base64"], validate=True)
    except (ValueError, binascii.Error) as error:
        raise OwnerConflict(code) from error
    digest = hashlib.sha256(content).hexdigest()
    if upload.get("sha256", digest) != digest:
        raise OwnerConflict(code)
    return content, digest


def _require_no_symlink(path: Path) -> None:
    if path.is_symlink():
        raise OwnerConflict("material_unsafe")


def _safe_upload_target_path(data_root: Path, quest_ref: str, source_ref: str, entry_path: str) -> Path:
    from meta_research.server_materials import relative_parts

    for segment in (quest_ref, source_ref):
        if (
            not isinstance(segment, str)
            or not segment
            or segment in {".", ".."}
            or "/" in segment
            or "\\" in segment
            or "\x00" in segment
        ):
            raise OwnerConflict("human_response_spool_invalid")
    parts = relative_parts(entry_path)
    if not parts:
        raise OwnerConflict("content_entry_invalid")
    base = data_root / "human-uploads"
    for parent_part in (quest_ref, source_ref, *parts[:-1]):
        _require_no_symlink(base)
        base.mkdir(parents=True, exist_ok=True)
        base = base / parent_part
    _require_no_symlink(base)
    base.mkdir(parents=True, exist_ok=True)
    target = base / parts[-1]
    _require_no_symlink(target)
    return target


def _streaming_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _select_upload(
    human,
    *,
    quest_ref: str,
    source_ref: str,
    version_ref: str | None,
    entry_path: str,
    respect_visibility: bool = True,
    decode: bool = True,
):
    resolved_version = version_ref or resolve_human_response_version(
        human, quest_ref=quest_ref, source_ref=source_ref
    )
    uploads, visibility_by_path, code = _uploads(
        human,
        quest_ref=quest_ref,
        source_ref=source_ref,
        version_ref=resolved_version,
        respect_visibility=respect_visibility,
    )
    selected = [item for item in uploads if item["relative_path"] == entry_path]
    if len(selected) != 1:
        raise OwnerConflict("content_entry_invalid")
    if respect_visibility and not visibility_by_path.get(entry_path, True):
        raise OwnerConflict("material_not_visible")
    if not decode:
        return resolved_version, selected[0], b"", str(selected[0].get("sha256") or ""), code
    content, digest = _bytes(selected[0], code)
    return resolved_version, selected[0], content, digest, code


def materialize_human_upload(
    human,
    *,
    quest_ref: str,
    source_ref: str,
    version_ref: str | None = None,
    entry_path: str,
    respect_visibility: bool = False,
    resolved_upload: tuple[dict[str, object], bytes, str] | None = None,
) -> tuple[Path | None, dict[str, object], bytes, str]:
    """Lazily verify and atomically publish a read-only copy of an authorized upload."""
    if resolved_upload is not None:
        upload, content, digest = resolved_upload
        code = "human_response_spool_invalid"
        needs_decode = False
    else:
        _resolved_version, upload, content, digest, code = _select_upload(
            human,
            quest_ref=quest_ref,
            source_ref=source_ref,
            version_ref=version_ref,
            entry_path=entry_path,
            respect_visibility=respect_visibility,
            decode=False,
        )
        needs_decode = True
    root_fn = getattr(human, "_data_root_dir", None)
    data_root = root_fn() if callable(root_fn) else None
    if data_root is None:
        if needs_decode:
            content, digest = _bytes(upload, code)
        return None, upload, content, digest
    target = _safe_upload_target_path(Path(data_root), quest_ref, source_ref, entry_path)
    reuse = False
    if target.exists():
        if not target.is_file():
            raise OwnerConflict("material_unsafe")
        expected_sha = digest or (str(upload["sha256"]) if isinstance(upload.get("sha256"), str) else "")
        if not expected_sha:
            content, digest = _bytes(upload, code)
            needs_decode = False
            expected_sha = digest
        if _streaming_sha256(target) == expected_sha:
            digest = expected_sha
            reuse = True
            try:
                os.chmod(target, 0o444)
            except OSError:
                pass
    if not reuse:
        if needs_decode:
            content, digest = _bytes(upload, code)
        tmp_path = target.parent / (".upload-" + secrets.token_hex(8))
        try:
            with open(tmp_path, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.chmod(tmp_path, 0o444)
            except OSError:
                pass
            os.replace(tmp_path, target)
            if os.name == "posix":
                dir_fd = os.open(str(target.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        except BaseException:
            try:
                if tmp_path.exists():
                    os.unlink(tmp_path)
            except OSError:
                pass
            raise
    return target, upload, content, digest


def human_upload_readers(
    human,
    *,
    quest_ref,
    source_ref,
    version_ref,
    source_quest_ref=None,
    respect_visibility: bool = True,
):
    """Describe only exact retained uploads; no workspace authority is granted."""
    uploads, visibility_by_path, code = _uploads(
        human,
        quest_ref=quest_ref,
        source_ref=source_ref,
        version_ref=version_ref,
        respect_visibility=respect_visibility,
    )
    result = []
    for upload in uploads:
        if respect_visibility and not visibility_by_path.get(upload["relative_path"], True):
            continue
        content, digest = _bytes(upload, code)
        result.append(
            {
                "path": upload["relative_path"],
                "media_type": upload["media_type"],
                "content_hash": digest,
                "bytes": len(content),
                "reader": canonical_reader(
                    "research_memory.content.read",
                    {
                        "source_ref": source_ref,
                        "version_ref": version_ref,
                        "entry_path": upload["relative_path"],
                    },
                    source_quest_ref=source_quest_ref,
                ),
            }
        )
    return result


def read_human_upload(
    human,
    *,
    quest_ref,
    source_ref,
    version_ref=None,
    entry_path,
    offset=0,
    limit=DEFAULT_BYTE_PAGE_LIMIT,
    respect_visibility: bool = True,
):
    """Page one selected upload lazily and atomically with UTF-8 boundary or binary handling."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 65536:
        raise OwnerConflict("content_page_invalid")
    resolved_version, upload, content, digest, _code = _select_upload(
        human,
        quest_ref=quest_ref,
        source_ref=source_ref,
        version_ref=version_ref,
        entry_path=entry_path,
        respect_visibility=respect_visibility,
    )
    if offset > len(content):
        raise OwnerConflict("content_offset_invalid")
    window = content[offset : offset + limit]
    peek = content[offset : offset + min(4, len(content) - offset)]
    decoded_text, consumed, is_binary = decode_utf8_window(
        window,
        offset=offset,
        limit=limit,
        total_bytes=len(content),
        peek=peek,
        media_type=upload["media_type"],
        entry_path=entry_path,
    )
    if is_binary:
        target, _upload, _content, _digest = materialize_human_upload(
            human,
            quest_ref=quest_ref,
            source_ref=source_ref,
            version_ref=resolved_version,
            entry_path=entry_path,
            respect_visibility=respect_visibility,
            resolved_upload=(upload, content, digest),
        )
        return binary_byte_page(
            source_ref=source_ref,
            entry_path=entry_path,
            media_type=upload["media_type"],
            total_bytes=len(content),
            access_path=str(target) if target is not None else None,
            version_ref=resolved_version,
            content_hash=digest,
            entry_hash=digest,
        )
    complete = (len(content) == 0 and offset == 0) or (offset + consumed >= len(content))
    next_offset = None if complete else offset + consumed
    return text_byte_page(
        source_ref=source_ref,
        entry_path=entry_path,
        text=decoded_text or "",
        offset=offset,
        next_offset=next_offset,
        total_bytes=len(content),
        complete=complete,
        access_path=None,
        version_ref=resolved_version,
        media_type=upload["media_type"],
        content_hash=digest,
        entry_hash=digest,
        offset_unit="utf8_bytes",
    )
