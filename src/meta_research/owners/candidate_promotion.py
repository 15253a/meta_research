"""One-click gate-behind promotion of verified Target resource candidates into RG.

Zero hashes, zero asset_binding, zero long version_ref, zero manual semantic_key
required from the Agent. Performs full Owner-identical upfront preflight before
touching DB, serializes parent-shell lookup+create per database, and records a
two-phase command ledger (`in_progress` -> `applied`) so crashes never report
false `not_applied` and mismatched retries with the same `effect_id` are blocked.
"""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from typing import Callable, Protocol, Sequence
import weakref

from sqlalchemy import text

from meta_research.dataset_contract import dataset_asset_binding, dataset_metadata, dataset_text
from meta_research.owners.asset_lifecycle import assert_asset_usable
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json
from meta_research.owners.resource_snapshots import normalize_source_refs, raise_invalid_source_ref
from meta_research.resource_selections import resource_selections, verify_resource_selections
from meta_research.target_result_summary import assign_candidate_short_ids


_CANDIDATE_ID_RE = re.compile(r"^[DEL][1-9][0-9]*$")
_NON_WORD_RE = re.compile(r"[^\w]+", flags=re.UNICODE)
_DB_LOCKS_GUARD = threading.Lock()
_DB_LOCKS: "weakref.WeakKeyDictionary[object, threading.RLock]" = weakref.WeakKeyDictionary()


def _lock_for_database(database: object) -> threading.RLock:
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(database)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[database] = lock
        return lock


def _precondition_details(**extra: object) -> dict[str, object]:
    return {
        "execution_stage": "precondition_validation",
        "call_execution": "not_started",
        "effect_status": "not_applied",
        **extra,
    }


def _truncate_utf8(text_value: str, max_bytes: int) -> str:
    encoded = text_value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text_value
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip("-")


def _normalized_candidate_semantic_key(kind: str, label: str, artifact_path: str) -> str:
    """Derive a deterministic, Unicode-preserving semantic_key from the full label.

    Independent of filename so distinct Unicode labels like `训练集1` and `测试集1`
    never collide, while identical logical names across Targets share one parent.
    """
    del artifact_path
    normalized = unicodedata.normalize("NFKC", (label or "").strip().lower())
    slug = _NON_WORD_RE.sub("-", normalized).replace("_", "-").strip("-")
    if not slug:
        slug = canonical_hash({"kind": kind, "label": normalized})[:16]
    prefix = f"{kind}:"
    key = prefix + slug
    if len(key.encode("utf-8")) > 128:
        digest = canonical_hash({"kind": kind, "label": normalized})[:12]
        max_slug_bytes = 128 - len(prefix.encode("utf-8")) - len(digest) - 1
        trimmed_slug = _truncate_utf8(slug, max(1, max_slug_bytes))
        key = f"{prefix}{trimmed_slug}-{digest}" if trimmed_slug else f"{prefix}{digest}"
    return key


class ResearchCandidatePromotionInterface(Protocol):
    def promote_target_candidates(
        self,
        *,
        commit_ref: str,
        candidate_ids: Sequence[str],
        quest_ref: str,
        idempotency_key: str,
        notes: str = "",
        effect_scope: Callable[[], None] | None = None,
    ) -> dict[str, object]: ...

    def reconcile_candidate_promote(
        self,
        *,
        idempotency_key: str,
        quest_ref: str,
    ) -> dict[str, object] | None: ...

    def process_pending_candidate_promotions_once(self) -> bool: ...


class ResearchCandidatePromotionMixin:
    def reconcile_candidate_promote(
        self,
        *,
        idempotency_key: str,
        quest_ref: str,
    ) -> dict[str, object] | None:
        if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
            raise OwnerConflict("candidate_promote_idempotency_key_invalid")
        with self._database.read() as connection:
            row = connection.execute(
                text(
                    "SELECT quest_ref, commit_ref, status, result_json "
                    "FROM rg_candidate_promote_commands WHERE idempotency_key = :key"
                ),
                {"key": idempotency_key},
            ).first()
        if row is None:
            return None
        if str(row.quest_ref) != quest_ref:
            raise OwnerConflict("candidate_promote_quest_scope_invalid")
        status = str(row.status)
        if status == "applied":
            return {"status": "applied", "result": json.loads(str(row.result_json))}
        try:
            in_progress_meta = json.loads(str(row.result_json))
        except ValueError:
            in_progress_meta = {}
        if isinstance(in_progress_meta, dict) and in_progress_meta.get("recovery_exhausted") is True:
            return {
                "status": "failed",
                "result": {
                    "commit_ref": str(row.commit_ref),
                    "recovery_exhausted": True,
                    "message": (
                        "Background candidate promotion recovery reached the retry limit; "
                        "human intervention required."
                    ),
                },
            }
        return {
            "status": "in_progress",
            "result": {
                "commit_ref": str(row.commit_ref),
                "message": (
                    "Promotion was interrupted while in progress; background recovery or "
                    "exact idempotent replay will complete it."
                ),
            },
        }

    def process_pending_candidate_promotions_once(self) -> bool:
        """Complete interrupted ``in_progress`` candidate promotions in the background.

        Reuses the frozen ``candidate_ids``, ``notes``, and original ``idempotency_key``
        WITHOUT checking any retired Attempt Fence. Applies exponential backoff (5-60s)
        up to 10 attempts before marking ``recovery_exhausted`` for HUMAN_INTERVENE.
        """
        now = time.time()
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT idempotency_key, quest_ref, commit_ref, request_hash, result_json "
                    "FROM rg_candidate_promote_commands "
                    "WHERE status = 'in_progress' "
                    "AND COALESCE(json_extract(result_json, '$.recovery_exhausted'), 0) != 1 "
                    "AND COALESCE(json_extract(result_json, '$.next_retry_at'), 0.0) <= :now "
                    "ORDER BY recorded_at ASC LIMIT 8"
                ),
                {"now": now},
            ).fetchall()
        for row in rows:
            try:
                meta = json.loads(str(row.result_json))
            except ValueError:
                continue
            if not isinstance(meta, dict):
                continue
            if meta.get("recovery_exhausted") is True:
                continue
            candidate_ids = meta.get("candidate_ids")
            if not isinstance(candidate_ids, list) or not candidate_ids:
                continue
            next_retry_at = float(meta.get("next_retry_at") or 0.0)
            if next_retry_at > now:
                continue
            notes_value = str(meta.get("notes") or "")
            attempts = int(meta.get("recovery_attempts") or 0)
            try:
                self.promote_target_candidates(
                    commit_ref=str(row.commit_ref),
                    candidate_ids=candidate_ids,
                    quest_ref=str(row.quest_ref),
                    idempotency_key=str(row.idempotency_key),
                    notes=notes_value,
                    effect_scope=None,
                )
                return True
            except Exception as exc:
                attempts += 1
                exhausted = attempts >= 10
                delay = min(60.0, 5.0 * (2 ** max(0, attempts - 1)))
                updated_meta = {
                    **meta,
                    "recovery_attempts": attempts,
                    "next_retry_at": now + delay,
                    "recovery_exhausted": exhausted,
                    "last_error_type": type(exc).__name__,
                }
                with self._database.fenced_write() as connection:
                    connection.execute(
                        text(
                            "UPDATE rg_candidate_promote_commands "
                            "SET result_json = :result_json, recorded_at = :recorded_at "
                            "WHERE idempotency_key = :key AND status = 'in_progress'"
                        ),
                        {
                            "key": str(row.idempotency_key),
                            "result_json": canonical_json(updated_meta),
                            "recorded_at": now,
                        },
                    )
                return True
        return False

    def promote_target_candidates(
        self,
        *,
        commit_ref: str,
        candidate_ids: Sequence[str],
        quest_ref: str,
        idempotency_key: str,
        notes: str = "",
        effect_scope: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
            raise OwnerConflict(
                "candidate_promote_idempotency_key_invalid",
                details=_precondition_details(),
            )
        if not isinstance(commit_ref, str) or not commit_ref.strip():
            raise OwnerConflict(
                "candidate_promote_commit_invalid",
                details=_precondition_details(message="commit_ref must be a non-empty string."),
            )
        if not isinstance(candidate_ids, (list, tuple)) or not candidate_ids or len(candidate_ids) > 64:
            raise OwnerConflict(
                "candidate_promote_ids_invalid",
                details=_precondition_details(message="candidate_ids must contain 1..64 short IDs such as ['D1', 'E1']."),
            )
        normalized_ids: list[str] = []
        seen_ids: set[str] = set()
        for raw_id in candidate_ids:
            if not isinstance(raw_id, str):
                raise OwnerConflict(
                    "candidate_promote_ids_invalid",
                    details=_precondition_details(message=f"candidate_id must be a string, got {type(raw_id).__name__}."),
                )
            cid = raw_id.strip().upper()
            if not _CANDIDATE_ID_RE.fullmatch(cid):
                raise OwnerConflict(
                    "candidate_promote_ids_invalid",
                    details=_precondition_details(
                        invalid_candidate_id=raw_id,
                        message=f"Invalid candidate_id {raw_id!r}; expected short ID like 'D1', 'E1', or 'L1'.",
                    ),
                )
            if cid in seen_ids:
                raise OwnerConflict(
                    "candidate_promote_duplicate_ids",
                    details=_precondition_details(duplicate_candidate_id=cid),
                )
            seen_ids.add(cid)
            normalized_ids.append(cid)
        if not isinstance(notes, str) or "\x00" in notes or len(notes.encode("utf-8")) > 4096:
            raise OwnerConflict(
                "candidate_promote_notes_invalid",
                details=_precondition_details(message="notes must be a UTF-8 string up to 4096 bytes."),
            )
        normalized_notes = notes.strip()
        commit_ref = commit_ref.strip()

        request_hash = canonical_hash(
            {
                "commit_ref": commit_ref,
                "candidate_ids": normalized_ids,
                "notes": normalized_notes,
                "quest_ref": quest_ref,
            }
        )

        with _lock_for_database(self._database):
            # 1. Fast-path idempotent replay / conflict check (covers both `applied` and `in_progress`).
            with self._database.read() as connection:
                existing_cmd = connection.execute(
                    text(
                        "SELECT quest_ref, request_hash, status, result_json "
                        "FROM rg_candidate_promote_commands WHERE idempotency_key = :key"
                    ),
                    {"key": idempotency_key},
                ).first()
            if existing_cmd is not None:
                if str(existing_cmd.quest_ref) != quest_ref or str(existing_cmd.request_hash) != request_hash:
                    raise OwnerConflict(
                        "candidate_promote_idempotency_conflict",
                        details=_precondition_details(effect_id_conflict=True),
                    )
                if str(existing_cmd.status) == "applied":
                    return json.loads(str(existing_cmd.result_json))
                try:
                    existing_meta = json.loads(str(existing_cmd.result_json))
                except ValueError:
                    existing_meta = {}
                if (
                    isinstance(existing_meta, dict)
                    and existing_meta.get("recovery_exhausted") is True
                ):
                    raise OwnerConflict(
                        "candidate_promote_recovery_exhausted",
                        details={
                            "commit_ref": commit_ref,
                            "recovery_exhausted": True,
                            "message": (
                                "Background candidate promotion recovery reached the retry limit; "
                                "human intervention is required."
                            ),
                        },
                    )

            # 2. Full upfront read-only validation BEFORE any DB mutation.
            with self._database.read() as connection:
                commit_row = connection.execute(
                    text(
                        "SELECT c.commit_ref, c.target_ref, g.graph_ref, g.quest_ref, g.cycle_ref, g.formal_plan_ref "
                        "FROM rg_target_commits c "
                        "JOIN rg_targets t ON t.target_ref = c.target_ref "
                        "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                        "WHERE c.commit_ref = :commit_ref AND g.quest_ref = :quest_ref"
                    ),
                    {"commit_ref": commit_ref, "quest_ref": quest_ref},
                ).first()
                if commit_row is None:
                    raise OwnerConflict(
                        "candidate_promote_commit_not_found",
                        details=_precondition_details(
                            commit_ref=commit_ref,
                            message=f"TargetCommit {commit_ref!r} was not found in the current Quest.",
                        ),
                    )
                target_ref = str(commit_row.target_ref)
                question_row = connection.execute(
                    text(
                        "SELECT question_ref FROM rg_formal_plan_decisions "
                        "WHERE formal_plan_ref = :fp AND quest_ref = :quest AND decision = 'accepted' "
                        "ORDER BY decided_at DESC LIMIT 1"
                    ),
                    {"fp": str(commit_row.formal_plan_ref), "quest": quest_ref},
                ).first()
                if question_row is None:
                    question_row = connection.execute(
                        text(
                            "SELECT question_ref FROM ae_cycles "
                            "WHERE cycle_ref = :cycle AND quest_ref = :quest LIMIT 1"
                        ),
                        {"cycle": str(commit_row.cycle_ref), "quest": quest_ref},
                    ).first()
            if question_row is None or not str(question_row.question_ref or "").strip():
                raise OwnerConflict(
                    "candidate_promote_question_not_found",
                    details=_precondition_details(commit_ref=commit_ref),
                )
            question_ref = str(question_row.question_ref)
            if self.query_question_history_by_ref(question_ref) is None:
                raise OwnerConflict(
                    "candidate_promote_question_not_found",
                    details=_precondition_details(commit_ref=commit_ref, question_ref=question_ref),
                )
            self.verify_dataset_research_ref_scope(commit_ref, quest_ref=quest_ref)

            facts = self.query_target_formal_results(target_ref)
            candidates_payload = self._target_resource_candidates(target_ref, facts=facts)
            if (
                candidates_payload.get("status") != "accepted"
                or candidates_payload.get("target_commit_ref") != commit_ref
            ):
                raise OwnerConflict(
                    "candidate_promote_commit_not_found",
                    details=_precondition_details(commit_ref=commit_ref),
                )

            # Assign short IDs using the exact same single source of truth as T2-D3 display!
            indexed = assign_candidate_short_ids({
                "candidates": {
                    "datasets": candidates_payload.get("dataset_candidates") or [],
                    "environments": candidates_payload.get("environment_candidates") or [],
                    "literature": candidates_payload.get("literature_candidates") or [],
                }
            })
            by_id: dict[str, tuple[str, dict[str, object]]] = {}
            for kind_key, kind_name in (
                ("datasets", "dataset"),
                ("environments", "environment"),
                ("literature", "literature"),
            ):
                for entry in indexed[kind_key]:
                    by_id[str(entry["candidate_id"])] = (kind_name, entry)

            missing_ids = [cid for cid in normalized_ids if cid not in by_id]
            if missing_ids:
                raise OwnerConflict(
                    "candidate_promote_id_not_found",
                    details=_precondition_details(
                        commit_ref=commit_ref,
                        invalid_candidate_ids=missing_ids,
                        available_candidate_ids=list(by_id),
                        message=(
                            f"Unknown candidate_id(s) {missing_ids!r} on commit {commit_ref!r}; "
                            f"available candidate_ids: {list(by_id)!r}."
                        ),
                    ),
                )

            # Full Owner-identical preflight of EVERY selected candidate BEFORE any write!
            selected_plan: list[tuple[str, str, dict[str, object], dict[str, object]]] = []
            try:
                dataset_text(quest_ref, "quest_ref")
                dataset_text(question_ref, "question_ref")
                dataset_text(normalized_notes, "notes", optional=True)
                for cid in normalized_ids:
                    kind_name, entry = by_id[cid]
                    if kind_name in {"dataset", "environment"}:
                        if not isinstance(entry.get("selection"), dict):
                            raise OwnerConflict(
                                "candidate_promote_selection_missing",
                                details=_precondition_details(candidate_id=cid, commit_ref=commit_ref),
                            )
                        artifact_path = str(entry.get("path") or entry.get("artifact_path") or "")
                        raw_purpose = entry.get("summary") if entry.get("summary") is not None else entry.get("purpose")
                        purpose = dataset_text(raw_purpose, "meaning")
                        raw_sk = entry.get("semantic_key")
                        fallback_label = artifact_path.rstrip("/").split("/")[-1] or kind_name
                        name = dataset_text(
                            raw_sk.strip()
                            if isinstance(raw_sk, str) and raw_sk.strip()
                            else fallback_label,
                            "name",
                        )
                        sk = dataset_text(
                            raw_sk.strip()
                            if isinstance(raw_sk, str) and raw_sk.strip()
                            else _normalized_candidate_semantic_key(kind_name, fallback_label, artifact_path),
                            "semantic_key",
                        )
                        raw_processing = entry.get("processing")
                        processing = dataset_text(
                            raw_processing if isinstance(raw_processing, str) else "",
                            "processing",
                            optional=True,
                        )
                        source_field = (
                            "source_dataset_refs"
                            if kind_name == "dataset"
                            else "source_environment_refs"
                        )
                        source_prefix = "dataset_" if kind_name == "dataset" else "environment_"
                        source_refs = normalize_source_refs(
                            entry.get(source_field),
                            field=source_field,
                            prefix=source_prefix,
                        )
                        norm_sels, norm_bindings = resource_selections([entry["selection"]])
                        norm_sel_dicts = [item.as_dict() for item in norm_sels]
                        selection_inputs = [
                            {
                                "version_ref": item.asset_binding.version_ref,
                                "path": item.path,
                            }
                            for item in norm_sels
                        ]
                        norm_binding_dicts = [
                            item.as_dict() for item in sorted(norm_bindings, key=lambda b: b.version_ref)
                        ]
                        verify_resource_selections(
                            self._asset_verifier,
                            norm_sel_dicts,
                            asset_bindings=norm_binding_dicts,
                            current=True,
                        )
                        for b in norm_binding_dicts:
                            self.verify_asset_quest_scope(b["version_ref"], quest_ref=quest_ref)
                        for src_ref in source_refs:
                            try:
                                parent = (
                                    self.query_dataset(src_ref, quest_ref=quest_ref, include_lineage_views=False)
                                    if kind_name == "dataset"
                                    else self.query_environment(src_ref, quest_ref=quest_ref, include_lineage_views=False)
                                )
                            except OwnerConflict as error:
                                if error.code in {
                                    "dataset_quest_scope_invalid",
                                    "environment_quest_scope_invalid",
                                    "asset_quest_scope_invalid",
                                }:
                                    raise_invalid_source_ref(source_field)
                                raise
                            if parent is None:
                                raise_invalid_source_ref(source_field)
                        if kind_name == "dataset":
                            with self._database.read() as connection:
                                for b in norm_binding_dicts:
                                    assert_asset_usable(connection, b["version_ref"])
                        env_source = f"target_commit:{commit_ref}:{artifact_path}"
                        if kind_name == "environment":
                            dataset_text(env_source, "source")
                        dataset_metadata(
                            {
                                "origin": "target_candidate_promote",
                                "commit_ref": commit_ref,
                                "target_ref": target_ref,
                                "artifact_path": artifact_path,
                            }
                        )
                        selected_plan.append(
                            (
                                cid,
                                kind_name,
                                entry,
                                {
                                    "artifact_path": artifact_path,
                                    "name": name,
                                    "purpose": purpose,
                                    "semantic_key": sk,
                                    "processing": processing,
                                    "source_refs": source_refs,
                                    "normalized_sel_dicts": norm_sel_dicts,
                                    "selection_inputs": selection_inputs,
                                    "env_source": env_source,
                                },
                            )
                        )
                    else:  # literature
                        selection = entry.get("selection")
                        sel_path = selection.get("path") if isinstance(selection, dict) else None
                        lit_artifact_path = str(entry.get("path") or entry.get("artifact_path") or "")
                        raw_summary = entry.get("summary") if entry.get("summary") is not None else entry.get("reading_summary")
                        reading_summary = dataset_text(str(raw_summary or ""), "reading_summary", optional=True)
                        raw_title = entry.get("title")
                        title = dataset_text(
                            raw_title.strip()
                            if isinstance(raw_title, str) and raw_title.strip()
                            else (lit_artifact_path.rstrip("/").split("/")[-1] or str(raw_summary or "")[:120]),
                            "title",
                        )
                        raw_source = entry.get("source")
                        source = dataset_text(
                            raw_source.strip()
                            if isinstance(raw_source, str) and raw_source.strip()
                            else (f"target_commit:{commit_ref}:{lit_artifact_path}" if lit_artifact_path else f"target_commit:{commit_ref}"),
                            "source",
                        )
                        fulltext_status = str(entry.get("fulltext_status") or "")
                        if fulltext_status not in {"obtained", "abstract_only", "missing"}:
                            raise OwnerConflict(
                                "literature_fulltext_status_invalid",
                                details=_precondition_details(candidate_id=cid, commit_ref=commit_ref),
                            )
                        raw_record_ref = entry.get("paper_id") or entry.get("record_ref")
                        from meta_research.owners.research_literature import _canonical_paper_id
                        record_ref = _canonical_paper_id(dataset_text(
                            raw_record_ref.strip()
                            if isinstance(raw_record_ref, str) and raw_record_ref.strip()
                            else "target-lit:" + canonical_hash({
                                "title": title,
                                "source": source,
                                "path": sel_path or lit_artifact_path,
                            })[:24],
                            "record_ref",
                        ))
                        lit_purpose = dataset_text(
                            normalized_notes or f"Promoted from target commit {commit_ref}",
                            "purpose",
                        )
                        asset_bindings = (
                            (entry["asset_binding"],)
                            if fulltext_status == "obtained" and isinstance(entry.get("asset_binding"), dict)
                            else ()
                        )
                        lit_selections = (
                            [{"asset_binding": entry["asset_binding"], "path": sel_path}]
                            if fulltext_status == "obtained" and isinstance(entry.get("asset_binding"), dict)
                            else None
                        )
                        if (fulltext_status == "obtained") != bool(asset_bindings):
                            raise OwnerConflict(
                                "candidate_promote_literature_binding_missing",
                                details=_precondition_details(candidate_id=cid, commit_ref=commit_ref),
                            )
                        if lit_selections:
                            norm_lit_sels, norm_lit_bindings = resource_selections(lit_selections)
                            verify_resource_selections(
                                self._asset_verifier,
                                [item.as_dict() for item in norm_lit_sels],
                                asset_bindings=[
                                    item.as_dict()
                                    for item in sorted(norm_lit_bindings, key=lambda b: b.version_ref)
                                ],
                                current=True,
                            )
                        with self._database.read() as connection:
                            for raw_binding in asset_bindings:
                                parsed_binding = dataset_asset_binding(raw_binding)
                                self._verify_dataset_asset(parsed_binding, current=True)
                                self.verify_asset_quest_scope(parsed_binding.version_ref, quest_ref=quest_ref)
                                assert_asset_usable(connection, parsed_binding.version_ref)
                        selected_plan.append(
                            (
                                cid,
                                kind_name,
                                entry,
                                {
                                    "title": title,
                                    "source": source,
                                    "fulltext_status": fulltext_status,
                                    "record_ref": record_ref,
                                    "purpose": lit_purpose,
                                    "reading_summary": reading_summary,
                                    "asset_bindings": asset_bindings,
                                    "selections": lit_selections,
                                    "artifact_path": lit_artifact_path,
                                },
                            )
                        )
            except OwnerConflict as error:
                details = dict(error.details or {})
                details.setdefault("execution_stage", "precondition_validation")
                details.setdefault("call_execution", "not_started")
                details.setdefault("effect_status", "not_applied")
                raise OwnerConflict(error.code, details) from error

            # 3. Phase 1 ledger lock: persist `in_progress` row BEFORE any sub-write so
            #    mid-flight crashes never report false `not_applied` or allow mismatched replay.
            if existing_cmd is None:
                with self._database.fenced_write() as connection:
                    if effect_scope is not None:
                        effect_scope()
                    raced = connection.execute(
                        text(
                            "SELECT quest_ref, request_hash, status, result_json "
                            "FROM rg_candidate_promote_commands WHERE idempotency_key = :key"
                        ),
                        {"key": idempotency_key},
                    ).first()
                    if raced is not None:
                        if str(raced.quest_ref) != quest_ref or str(raced.request_hash) != request_hash:
                            raise OwnerConflict(
                                "candidate_promote_idempotency_conflict",
                                details=_precondition_details(effect_id_conflict=True),
                            )
                        if str(raced.status) == "applied":
                            return json.loads(str(raced.result_json))
                    else:
                        in_progress_payload = canonical_json(
                            {
                                "candidate_ids": normalized_ids,
                                "notes": normalized_notes,
                                "recovery_attempts": 0,
                                "next_retry_at": 0.0,
                                "recovery_exhausted": False,
                            }
                        )
                        connection.execute(
                            text(
                                "INSERT INTO rg_candidate_promote_commands "
                                "(idempotency_key, quest_ref, commit_ref, request_hash, status, result_json, recorded_at) "
                                "VALUES (:key, :quest, :commit, :req_hash, 'in_progress', :result_json, :recorded_at)"
                            ),
                            {
                                "key": idempotency_key,
                                "quest": quest_ref,
                                "commit": commit_ref,
                                "req_hash": request_hash,
                                "result_json": in_progress_payload,
                                "recorded_at": time.time(),
                            },
                        )

            # 4. Execute sub-writes sequentially (each uses its own fenced_write() + effect_scope).
            def sub_key(cid: str, step: str) -> str:
                return "cand:" + canonical_hash(
                    {"parent": idempotency_key, "cid": cid, "step": step}
                )[:48]

            promoted: list[dict[str, object]] = []
            dataset_refs: list[str] = []
            environment_refs: list[str] = []
            literature_refs: list[str] = []

            for cid, kind_name, cand, pre in selected_plan:
                if kind_name == "dataset":
                    artifact_path = str(pre["artifact_path"])
                    name = str(pre["name"])
                    purpose = str(pre["purpose"])
                    sk = str(pre["semantic_key"])
                    processing = str(pre["processing"])
                    source_refs = list(pre["source_refs"])
                    normalized_sel_dicts = pre["normalized_sel_dicts"]
                    selection_inputs = list(pre["selection_inputs"])

                    ds_reg_key = sub_key(cid, "ds-reg")
                    matched_ds_ref: str | None = None
                    with self._database.read() as connection:
                        own_ds_cmd = connection.execute(
                            text(
                                "SELECT result_ref FROM rg_dataset_commands "
                                "WHERE idempotency_key = :key AND operation = 'register'"
                            ),
                            {"key": ds_reg_key},
                        ).first()
                        ds_rows = (
                            ()
                            if own_ds_cmd is not None
                            else connection.execute(
                                text(
                                    "SELECT dataset_ref, payload_json FROM rg_datasets "
                                    "WHERE semantic_key = :sk AND origin_quest_ref = :quest "
                                    "ORDER BY accepted_at ASC, dataset_ref ASC"
                                ),
                                {"sk": sk, "quest": quest_ref},
                            ).all()
                        )
                    if own_ds_cmd is not None:
                        dataset_ref = str(own_ds_cmd.result_ref)
                        reused_ds = False
                    else:
                        for drow in ds_rows:
                            try:
                                dpayload = json.loads(str(drow.payload_json))
                            except (TypeError, ValueError):
                                continue
                            if (
                                dpayload.get("selections") == normalized_sel_dicts
                                and sorted(dpayload.get("source_dataset_refs") or ()) == source_refs
                            ):
                                matched_ds_ref = str(drow.dataset_ref)
                                break

                        if matched_ds_ref is not None:
                            dataset_ref = matched_ds_ref
                            reused_ds = True
                        else:
                            reg_ds = self.register_dataset(
                                semantic_key=sk,
                                name=name,
                                meaning=purpose,
                                selections=selection_inputs,
                                source_dataset_refs=source_refs,
                                processing=processing,
                                metadata={
                                    "origin": "target_candidate_promote",
                                    "commit_ref": commit_ref,
                                    "target_ref": target_ref,
                                    "artifact_path": artifact_path,
                                },
                                notes=normalized_notes,
                                quest_ref=quest_ref,
                                idempotency_key=ds_reg_key,
                                effect_scope=effect_scope,
                            )
                            dataset_ref = str(reg_ds["dataset_ref"])
                            reused_ds = False

                    ref_ds = self.reference_dataset(
                        dataset_ref=dataset_ref,
                        question_ref=question_ref,
                        purpose=purpose,
                        research_ref=commit_ref,
                        notes=normalized_notes,
                        idempotency_key=sub_key(cid, "ds-ref"),
                        effect_scope=effect_scope,
                    )
                    dataset_reference_ref = str(ref_ds["dataset_reference_ref"])
                    if dataset_ref not in dataset_refs:
                        dataset_refs.append(dataset_ref)
                    promoted.append(
                        {
                            "candidate_id": cid,
                            "kind": "dataset",
                            "semantic_key": sk,
                            "dataset_ref": dataset_ref,
                            "dataset_reference_ref": dataset_reference_ref,
                            "reused_dataset": reused_ds,
                        }
                    )

                elif kind_name == "environment":
                    artifact_path = str(pre["artifact_path"])
                    name = str(pre["name"])
                    purpose = str(pre["purpose"])
                    sk = str(pre["semantic_key"])
                    processing = str(pre["processing"])
                    source_refs = list(pre["source_refs"])
                    normalized_sel_dicts = pre["normalized_sel_dicts"]
                    selection_inputs = list(pre["selection_inputs"])
                    env_source = str(pre["env_source"])

                    env_reg_key = sub_key(cid, "env-reg")
                    matched_env_ref: str | None = None
                    with self._database.read() as connection:
                        own_env_cmd = connection.execute(
                            text(
                                "SELECT result_ref FROM rg_environment_commands "
                                "WHERE idempotency_key = :key AND operation = 'register'"
                            ),
                            {"key": env_reg_key},
                        ).first()
                        env_rows = (
                            ()
                            if own_env_cmd is not None
                            else connection.execute(
                                text(
                                    "SELECT environment_ref, payload_json FROM rg_environments "
                                    "WHERE semantic_key = :sk AND origin_quest_ref = :quest "
                                    "ORDER BY accepted_at ASC, environment_ref ASC"
                                ),
                                {"sk": sk, "quest": quest_ref},
                            ).all()
                        )
                    if own_env_cmd is not None:
                        environment_ref = str(own_env_cmd.result_ref)
                        reused_env = False
                    else:
                        for erow in env_rows:
                            try:
                                epayload = json.loads(str(erow.payload_json))
                            except (TypeError, ValueError):
                                continue
                            if (
                                epayload.get("selections") == normalized_sel_dicts
                                and sorted(epayload.get("source_environment_refs") or ()) == source_refs
                            ):
                                matched_env_ref = str(erow.environment_ref)
                                break

                        if matched_env_ref is not None:
                            environment_ref = matched_env_ref
                            reused_env = True
                        else:
                            reg_env = self.register_environment(
                                semantic_key=sk,
                                name=name,
                                meaning=purpose,
                                source=env_source,
                                selections=selection_inputs,
                                source_environment_refs=source_refs,
                                processing=processing,
                                metadata={
                                    "origin": "target_candidate_promote",
                                    "commit_ref": commit_ref,
                                    "target_ref": target_ref,
                                    "artifact_path": artifact_path,
                                },
                                notes=normalized_notes,
                                quest_ref=quest_ref,
                                idempotency_key=env_reg_key,
                                effect_scope=effect_scope,
                            )
                            environment_ref = str(reg_env["environment_ref"])
                            reused_env = False

                    ref_env = self.reference_environment(
                        environment_ref=environment_ref,
                        question_ref=question_ref,
                        purpose=purpose,
                        research_ref=commit_ref,
                        notes=normalized_notes,
                        idempotency_key=sub_key(cid, "env-ref"),
                        effect_scope=effect_scope,
                    )
                    environment_reference_ref = str(ref_env["environment_reference_ref"])
                    if environment_ref not in environment_refs:
                        environment_refs.append(environment_ref)
                    promoted.append(
                        {
                            "candidate_id": cid,
                            "kind": "environment",
                            "semantic_key": sk,
                            "environment_ref": environment_ref,
                            "environment_reference_ref": environment_reference_ref,
                            "reused_environment": reused_env,
                        }
                    )

                else:  # literature
                    title = str(pre["title"])
                    source = str(pre["source"])
                    fulltext_status = str(pre["fulltext_status"])
                    record_ref = str(pre["record_ref"])
                    lit_purpose = str(pre["purpose"])
                    reading_summary = str(pre["reading_summary"])
                    asset_bindings = pre["asset_bindings"]
                    lit_meta: dict[str, object] = {
                        "origin": "target_candidate_promote",
                        "commit_ref": commit_ref,
                        "target_ref": target_ref,
                    }
                    if isinstance(pre.get("artifact_path"), str) and pre["artifact_path"].strip():
                        lit_meta["artifact_path"] = pre["artifact_path"]

                    reg_lit = self.register_literature(
                        quest_ref=quest_ref,
                        record_ref=record_ref,
                        title=title,
                        source=source,
                        fulltext_status=fulltext_status,
                        asset_bindings=asset_bindings,
                        selections=pre.get("selections"),
                        metadata=lit_meta,
                        idempotency_key=sub_key(cid, "lit-reg"),
                        effect_scope=effect_scope,
                    )
                    literature_ref = str(reg_lit["ref"])
                    ref_lit = self.reference_literature(
                        quest_ref=quest_ref,
                        literature_ref=literature_ref,
                        question_ref=question_ref,
                        purpose=lit_purpose,
                        research_ref=commit_ref,
                        reading_summary=reading_summary,
                        reading_bindings=(),
                        idempotency_key=sub_key(cid, "lit-ref"),
                        effect_scope=effect_scope,
                    )
                    literature_reference_ref = str(ref_lit["ref"])
                    if literature_ref not in literature_refs:
                        literature_refs.append(literature_ref)
                    promoted.append(
                        {
                            "candidate_id": cid,
                            "kind": "literature",
                            "record_ref": record_ref,
                            "literature_ref": literature_ref,
                            "literature_reference_ref": literature_reference_ref,
                        }
                    )

            result_payload: dict[str, object] = {
                "commit_ref": commit_ref,
                "target_ref": target_ref,
                "promoted": promoted,
                "dataset_refs": dataset_refs,
                "environment_refs": environment_refs,
                "literature_refs": literature_refs,
            }

            # 5. Phase 2 ledger finalize: CAS `in_progress` -> `applied`; return winner on cross-process race.
            with self._database.fenced_write() as connection:
                if effect_scope is not None:
                    effect_scope()
                update_result = connection.execute(
                    text(
                        "UPDATE rg_candidate_promote_commands "
                        "SET status = 'applied', result_json = :result_json, recorded_at = :recorded_at "
                        "WHERE idempotency_key = :key AND quest_ref = :quest "
                        "AND request_hash = :req_hash AND status = 'in_progress'"
                    ),
                    {
                        "key": idempotency_key,
                        "quest": quest_ref,
                        "req_hash": request_hash,
                        "result_json": canonical_json(result_payload),
                        "recorded_at": time.time(),
                    },
                )
                if update_result.rowcount == 0:
                    winner = connection.execute(
                        text(
                            "SELECT status, result_json FROM rg_candidate_promote_commands "
                            "WHERE idempotency_key = :key AND quest_ref = :quest "
                            "AND request_hash = :req_hash"
                        ),
                        {
                            "key": idempotency_key,
                            "quest": quest_ref,
                            "req_hash": request_hash,
                        },
                    ).first()
                    if winner is not None and str(winner.status) == "applied":
                        return json.loads(str(winner.result_json))
                    raise OwnerConflict("candidate_promote_finalize_conflict")
            return result_payload
