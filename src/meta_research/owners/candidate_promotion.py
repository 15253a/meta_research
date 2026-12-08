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
        return {
            "status": "in_progress",
            "result": {
                "commit_ref": str(row.commit_ref),
                "message": (
                    "Promotion was interrupted while in progress; retry with the exact same "
                    "effect_id and arguments to complete idempotently."
                ),
            },
        }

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
            indexed = assign_candidate_short_ids(candidates_payload)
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
                        artifact_path = str(entry.get("artifact_path") or "")
                        name = dataset_text(entry.get("name"), "name")
                        purpose = dataset_text(entry.get("purpose"), "meaning")
                        sk = dataset_text(
                            _normalized_candidate_semantic_key(kind_name, name, artifact_path),
                            "semantic_key",
                        )
                        norm_sels, norm_bindings = resource_selections([entry["selection"]])
                        norm_sel_dicts = [item.as_dict() for item in norm_sels]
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
                                    "normalized_sel_dicts": norm_sel_dicts,
                                    "env_source": env_source,
                                },
                            )
                        )
                    else:  # literature
                        selection = entry.get("selection")
                        if isinstance(selection, dict) and selection.get("path") is not None:
                            raise OwnerConflict(
                                "candidate_promote_literature_subpath_unsupported",
                                details=_precondition_details(
                                    candidate_id=cid,
                                    commit_ref=commit_ref,
                                    artifact_path=entry.get("artifact_path"),
                                    selected_path=selection.get("path"),
                                    message=(
                                        f"Literature candidate {cid!r} points to subpath {selection.get('path')!r} "
                                        "inside a directory asset; ordinary literature registration supports whole-file assets only."
                                    ),
                                ),
                            )
                        title = dataset_text(entry.get("title"), "title")
                        source = dataset_text(entry.get("source"), "source")
                        fulltext_status = str(entry.get("fulltext_status") or "")
                        if fulltext_status not in {"obtained", "missing", "waiting_user"}:
                            raise OwnerConflict(
                                "literature_fulltext_status_invalid",
                                details=_precondition_details(candidate_id=cid, commit_ref=commit_ref),
                            )
                        raw_record_ref = entry.get("record_ref")
                        record_ref = dataset_text(
                            raw_record_ref.strip()
                            if isinstance(raw_record_ref, str) and raw_record_ref.strip()
                            else "target-lit:" + canonical_hash({"title": title, "source": source})[:24],
                            "record_ref",
                        )
                        lit_purpose = dataset_text(
                            normalized_notes or f"Promoted from target commit {commit_ref}",
                            "purpose",
                        )
                        reading_summary = dataset_text(
                            str(entry.get("reading_summary") or ""),
                            "reading_summary",
                            optional=True,
                        )
                        asset_bindings = (
                            (entry["asset_binding"],)
                            if fulltext_status == "obtained" and isinstance(entry.get("asset_binding"), dict)
                            else ()
                        )
                        if (fulltext_status == "obtained") != bool(asset_bindings):
                            raise OwnerConflict(
                                "candidate_promote_literature_binding_missing",
                                details=_precondition_details(candidate_id=cid, commit_ref=commit_ref),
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
                        connection.execute(
                            text(
                                "INSERT INTO rg_candidate_promote_commands "
                                "(idempotency_key, quest_ref, commit_ref, request_hash, status, result_json, recorded_at) "
                                "VALUES (:key, :quest, :commit, :req_hash, 'in_progress', '{}', :recorded_at)"
                            ),
                            {
                                "key": idempotency_key,
                                "quest": quest_ref,
                                "commit": commit_ref,
                                "req_hash": request_hash,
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
            dataset_version_refs: list[str] = []
            environment_refs: list[str] = []
            literature_refs: list[str] = []

            for cid, kind_name, cand, pre in selected_plan:
                if kind_name == "dataset":
                    artifact_path = str(pre["artifact_path"])
                    name = str(pre["name"])
                    purpose = str(pre["purpose"])
                    sk = str(pre["semantic_key"])
                    normalized_sel_dicts = pre["normalized_sel_dicts"]
                    selection = cand["selection"]

                    # Reuse existing parent dataset_ref in current Quest for same semantic_key.
                    with self._database.read() as connection:
                        parent_row = connection.execute(
                            text(
                                "SELECT dataset_ref FROM rg_datasets "
                                "WHERE semantic_key = :sk AND origin_quest_ref = :quest "
                                "ORDER BY accepted_at ASC, dataset_ref ASC LIMIT 1"
                            ),
                            {"sk": sk, "quest": quest_ref},
                        ).first()
                    if parent_row is not None:
                        dataset_ref = str(parent_row.dataset_ref)
                        reused_parent = True
                    else:
                        reg_ds = self.register_dataset(
                            semantic_key=sk,
                            name=name,
                            meaning=purpose,
                            metadata={
                                "origin": "target_candidate_promote",
                                "commit_ref": commit_ref,
                                "target_ref": target_ref,
                                "artifact_path": artifact_path,
                            },
                            notes=normalized_notes,
                            quest_ref=quest_ref,
                            idempotency_key=sub_key(cid, "ds-reg"),
                            effect_scope=effect_scope,
                        )
                        dataset_ref = str(reg_ds["dataset_ref"])
                        reused_parent = False

                    matched_version_ref: str | None = None
                    with self._database.read() as connection:
                        ver_rows = connection.execute(
                            text(
                                "SELECT dataset_version_ref, payload_json FROM rg_dataset_versions "
                                "WHERE dataset_ref = :ds AND origin_quest_ref = :quest "
                                "ORDER BY accepted_at ASC, dataset_version_ref ASC"
                            ),
                            {"ds": dataset_ref, "quest": quest_ref},
                        ).all()
                    for vrow in ver_rows:
                        try:
                            vpayload = json.loads(str(vrow.payload_json))
                        except (TypeError, ValueError):
                            continue
                        if vpayload.get("selections") == normalized_sel_dicts:
                            matched_version_ref = str(vrow.dataset_version_ref)
                            break

                    if matched_version_ref is not None:
                        dataset_version_ref = matched_version_ref
                    else:
                        version_label = "v-" + canonical_hash(
                            {"commit_ref": commit_ref, "selections": normalized_sel_dicts}
                        )[:16]
                        reg_ver = self.register_dataset_version(
                            dataset_ref=dataset_ref,
                            version_label=version_label,
                            meaning=purpose,
                            selections=[selection],
                            metadata={
                                "origin": "target_candidate_promote",
                                "commit_ref": commit_ref,
                                "target_ref": target_ref,
                                "artifact_path": artifact_path,
                            },
                            notes=normalized_notes,
                            quest_ref=quest_ref,
                            idempotency_key=sub_key(cid, "ds-ver"),
                            effect_scope=effect_scope,
                        )
                        dataset_version_ref = str(reg_ver["dataset_version_ref"])

                    ref_ds = self.reference_dataset(
                        dataset_version_ref=dataset_version_ref,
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
                    if dataset_version_ref not in dataset_version_refs:
                        dataset_version_refs.append(dataset_version_ref)
                    promoted.append(
                        {
                            "candidate_id": cid,
                            "kind": "dataset",
                            "semantic_key": sk,
                            "dataset_ref": dataset_ref,
                            "dataset_version_ref": dataset_version_ref,
                            "dataset_reference_ref": dataset_reference_ref,
                            "reused_parent_dataset": reused_parent,
                        }
                    )

                elif kind_name == "environment":
                    artifact_path = str(pre["artifact_path"])
                    name = str(pre["name"])
                    purpose = str(pre["purpose"])
                    sk = str(pre["semantic_key"])
                    normalized_sel_dicts = pre["normalized_sel_dicts"]
                    env_source = str(pre["env_source"])
                    selection = cand["selection"]

                    matched_env_ref: str | None = None
                    prior_env_ref: str | None = None
                    with self._database.read() as connection:
                        env_rows = connection.execute(
                            text(
                                "SELECT environment_ref, payload_json FROM rg_environments "
                                "WHERE semantic_key = :sk AND origin_quest_ref = :quest "
                                "ORDER BY accepted_at ASC, environment_ref ASC"
                            ),
                            {"sk": sk, "quest": quest_ref},
                        ).all()
                    for erow in env_rows:
                        prior_env_ref = str(erow.environment_ref)
                        try:
                            epayload = json.loads(str(erow.payload_json))
                        except (TypeError, ValueError):
                            continue
                        if epayload.get("selections") == normalized_sel_dicts:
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
                            selections=[selection],
                            metadata={
                                "origin": "target_candidate_promote",
                                "commit_ref": commit_ref,
                                "target_ref": target_ref,
                                "artifact_path": artifact_path,
                            },
                            notes=normalized_notes,
                            source_environment_ref=prior_env_ref,
                            quest_ref=quest_ref,
                            idempotency_key=sub_key(cid, "env-reg"),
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
                    if isinstance(cand.get("artifact_path"), str) and cand["artifact_path"].strip():
                        lit_meta["artifact_path"] = cand["artifact_path"]

                    reg_lit = self.register_literature(
                        quest_ref=quest_ref,
                        record_ref=record_ref,
                        title=title,
                        source=source,
                        fulltext_status=fulltext_status,
                        asset_bindings=asset_bindings,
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
                "dataset_version_refs": dataset_version_refs,
                "environment_refs": environment_refs,
                "literature_refs": literature_refs,
            }

            # 5. Phase 2 ledger finalize: transition `in_progress` -> `applied`.
            with self._database.fenced_write() as connection:
                if effect_scope is not None:
                    effect_scope()
                connection.execute(
                    text(
                        "UPDATE rg_candidate_promote_commands "
                        "SET status = 'applied', result_json = :result_json, recorded_at = :recorded_at "
                        "WHERE idempotency_key = :key AND quest_ref = :quest AND request_hash = :req_hash"
                    ),
                    {
                        "key": idempotency_key,
                        "quest": quest_ref,
                        "req_hash": request_hash,
                        "result_json": canonical_json(result_payload),
                        "recorded_at": time.time(),
                    },
                )
            return result_payload
