"""Idempotent pre-revision sync of DeepFetch papers into Research Graph Literature."""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.research_memory import AssetIntakeRequest

_STATUS_MAP: dict[str, str] = {
    "obtained": "obtained",
    "abstract_only": "abstract_only",
    "missing": "missing",
    "accepted": "obtained",
    "retrieved": "obtained",
    "unavailable": "missing",
    "not_attempted": "waiting_user",
}


def _truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    cutoff = encoded[:max_bytes]
    while cutoff:
        try:
            return cutoff.decode("utf-8")
        except UnicodeDecodeError:
            cutoff = cutoff[:-1]
    return ""


def _truncate_reading_summary(value: str, snapshot_ref: str, max_bytes: int = 65536) -> str:
    if len(value.encode("utf-8")) <= max_bytes:
        return value
    suffix = f"\n[...truncated; full record in RM snapshot {snapshot_ref}]"
    suffix_bytes = len(suffix.encode("utf-8"))
    if suffix_bytes >= max_bytes:
        return _truncate_utf8(value, max_bytes)
    prefix = _truncate_utf8(value, max_bytes - suffix_bytes)
    return prefix + suffix


def _raw_fulltext_bytes(fulltext: dict[str, Any]) -> bytes:
    content = fulltext.get("content")
    if isinstance(content, bytes):
        raw = content
    elif isinstance(content, str):
        if content.startswith("base64:"):
            raw = base64.b64decode(content[7:])
        else:
            raw = content.encode("utf-8")
    else:
        raise OwnerConflict("deepfetch_fulltext_content_invalid")
    expected_hash = fulltext.get("content_hash")
    if isinstance(expected_hash, str) and len(expected_hash) == 64:
        envelope_hash = canonical_hash(
            {"media_type": fulltext.get("media_type"), "content": content}
        )
        if envelope_hash != expected_hash and hashlib.sha256(raw).hexdigest() != expected_hash:
            raise OwnerConflict("deepfetch_fulltext_hash_mismatch")
    return raw


def _ledger_entry_for_paper(
    ledger_papers: dict[str, Any],
    *,
    record_ref: str,
    doi: str,
    url: str,
) -> dict[str, Any]:
    direct = ledger_papers.get(record_ref)
    if isinstance(direct, dict):
        return direct
    for entry in ledger_papers.values():
        if not isinstance(entry, dict):
            continue
        identity = entry.get("identity")
        entry_doi = (
            identity.get("doi")
            if isinstance(identity, dict) and identity.get("doi") is not None
            else entry.get("doi")
        )
        if doi and str(entry_doi or "").strip().lower() == doi:
            return entry
        metadata = entry.get("metadata")
        source_urls = metadata.get("source_urls") if isinstance(metadata, dict) else None
        if url:
            if isinstance(source_urls, list) and any(
                str(candidate or "").strip() == url for candidate in source_urls
            ):
                return entry
            if str(entry.get("url") or "").strip() == url:
                return entry
    return {}


def _reading_summary_for_paper(ledger_entry: dict[str, Any], snapshot_ref: str) -> str:
    if not ledger_entry:
        return ""
    reading = ledger_entry.get("reading")
    reading_dict = reading if isinstance(reading, dict) else {}
    reading_status = str(reading_dict.get("status") or "").strip()
    understanding = str(reading_dict.get("understanding_summary") or "").strip()
    pre_understanding = ledger_entry.get("pre_understanding")
    pre_summary = (
        str(pre_understanding.get("summary") or "").strip()
        if isinstance(pre_understanding, dict)
        else ""
    )
    metadata = ledger_entry.get("metadata")
    abstract = (
        str(metadata.get("abstract") or "").strip()
        if isinstance(metadata, dict)
        else ""
    )
    parts: list[str] = []
    if reading_status:
        parts.append(f"reading_status={reading_status}")
    if understanding:
        parts.append(understanding)
    elif pre_summary:
        parts.append(pre_summary)
    elif abstract:
        parts.append(abstract)
    if not parts:
        return ""
    return _truncate_reading_summary("\n".join(parts), snapshot_ref, 65536)


def sync_deepfetch_literature_to_rg(
    *,
    quest_ref: str,
    question_ref: str,
    snapshot_ref: str,
    research_graph: Any,
    research_memory: Any,
) -> tuple[str, ...]:
    """Idempotently register and reference a DeepFetch snapshot's papers in RG Literature."""
    if not (
        callable(getattr(research_graph, "register_literature", None))
        and callable(getattr(research_graph, "reference_literature", None))
        and callable(getattr(research_graph, "reconcile_literature_operation", None))
        and callable(getattr(research_memory, "read_literature_snapshot", None))
    ):
        return ()

    snapshot = research_memory.read_literature_snapshot(snapshot_ref)
    if not isinstance(snapshot, dict):
        return ()

    raw_papers = snapshot.get("papers") or ()
    raw_fulltexts = snapshot.get("fulltexts") or ()
    ledger = snapshot.get("papers_ledger")
    ledger_papers = (
        ledger.get("papers")
        if isinstance(ledger, dict) and isinstance(ledger.get("papers"), dict)
        else {}
    )

    fulltexts_by_record_ref: dict[str, dict[str, Any]] = {}
    fulltexts_by_url: dict[str, dict[str, Any]] = {}
    for ft in raw_fulltexts:
        if not isinstance(ft, dict):
            continue
        ft_record_ref = str(ft.get("record_ref") or "").strip()
        ft_url = str(ft.get("paper_url") or "").strip()
        if ft_record_ref and ft_record_ref not in fulltexts_by_record_ref:
            fulltexts_by_record_ref[ft_record_ref] = ft
        if ft_url and ft_url not in fulltexts_by_url:
            fulltexts_by_url[ft_url] = ft

    reference_refs: list[str] = []
    for paper in raw_papers:
        if not isinstance(paper, dict):
            continue
        doi = str(paper.get("doi") or "").strip().lower()
        url = str(paper.get("url") or "").strip()
        source_kind = str(paper.get("source_kind") or "").strip()
        record_ref = str(paper.get("record_ref") or "").strip()
        if not record_ref:
            if doi:
                record_ref = f"doi:{doi}"
            elif url:
                record_ref = f"url:{canonical_hash(url)[:32]}"
            else:
                record_ref = f"df:{canonical_hash(paper)[:32]}"

        raw_status = str(paper.get("fulltext_status") or "unavailable").strip()
        rg_status = _STATUS_MAP.get(raw_status, "missing")
        fulltext = fulltexts_by_record_ref.get(record_ref) or (
            fulltexts_by_url.get(url) if url else None
        )
        raw_bytes: bytes | None = None
        raw_sha: str | None = None
        if rg_status == "obtained":
            if fulltext is None:
                rg_status = "missing"
            else:
                raw_bytes = _raw_fulltext_bytes(fulltext)
                raw_sha = hashlib.sha256(raw_bytes).hexdigest()

        reg_key_payload: dict[str, object] = {
            "quest_ref": quest_ref,
            "record_ref": record_ref,
            "content_hash": raw_sha,
        }
        if raw_sha is None:
            reg_key_payload["snapshot_ref"] = snapshot_ref
        reg_key = "df-reg:" + canonical_hash(reg_key_payload)
        ref_key = "df-ref:" + canonical_hash(
            {
                "quest_ref": quest_ref,
                "question_ref": question_ref,
                "snapshot_ref": snapshot_ref,
                "record_ref": record_ref,
            }
        )

        registered = research_graph.reconcile_literature_operation(
            operation="register",
            idempotency_key=reg_key,
        )
        if registered is None:
            asset_bindings: tuple[object, ...] = ()
            if rg_status == "obtained":
                assert raw_bytes is not None and raw_sha is not None and fulltext is not None
                intake_key = "df-ft:" + canonical_hash(
                    {
                        "quest_ref": quest_ref,
                        "record_ref": record_ref,
                        "content_hash": raw_sha,
                    }
                )
                media_type = str(
                    fulltext.get("media_type") or "application/octet-stream"
                ).strip() or "application/octet-stream"
                ext = {
                    "application/pdf": ".pdf",
                    "text/html": ".html",
                    "text/markdown": ".md",
                    "text/plain": ".txt",
                    "application/xml": ".xml",
                    "text/xml": ".xml",
                }.get(media_type, ".bin")
                display_name = f"paper-{raw_sha[:16]}{ext}"
                intake = research_memory.submit_asset_intake(
                    AssetIntakeRequest(
                        source_kind="file",
                        custody_mode="managed",
                        display_name=display_name,
                        media_type=media_type,
                        content=raw_bytes,
                        origin_quest_ref=quest_ref,
                        asynchronous=False,
                        provenance={
                            "origin": "deepfetch",
                            "snapshot_ref": snapshot_ref,
                            "record_ref": record_ref,
                        },
                    ),
                    idempotency_key=intake_key,
                )
                if intake.asset is None:
                    raise OwnerConflict("deepfetch_fulltext_asset_intake_failed")
                asset_bindings = (intake.asset.as_binding(),)

            title = (
                _truncate_utf8(str(paper.get("title") or "").strip(), 65536)
                or _truncate_utf8(record_ref, 65536)
                or "untitled"
            )
            source = (
                _truncate_utf8(url or doi or source_kind or "deepfetch", 1024)
                or "deepfetch"
            )
            metadata: dict[str, object] = {"origin": "deepfetch"}
            if doi:
                metadata["doi"] = doi
            if url:
                metadata["url"] = url
            if source_kind:
                metadata["source_kind"] = source_kind
            registered = research_graph.register_literature(
                quest_ref=quest_ref,
                record_ref=record_ref,
                title=title,
                source=source,
                fulltext_status=rg_status,
                asset_bindings=asset_bindings,
                metadata=metadata,
                idempotency_key=reg_key,
            )

        literature_ref = str(registered["ref"])
        ledger_entry = _ledger_entry_for_paper(
            ledger_papers,
            record_ref=record_ref,
            doi=doi,
            url=url,
        )
        reading_summary = _reading_summary_for_paper(ledger_entry, snapshot_ref)
        reference = research_graph.reference_literature(
            quest_ref=quest_ref,
            literature_ref=literature_ref,
            question_ref=question_ref,
            purpose="deepfetch_creation:" + snapshot_ref,
            reading_summary=reading_summary,
            idempotency_key=ref_key,
        )
        reference_refs.append(str(reference["ref"]))

    return tuple(reference_refs)
