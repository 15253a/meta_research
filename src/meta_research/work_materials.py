from __future__ import annotations

from dataclasses import dataclass
import base64
import binascii
import json
import hashlib
import os
from pathlib import Path
import re
import secrets
import time
from sqlalchemy import text

from meta_research.errors import DomainRejected
from meta_research.owners.common import OwnerConflict, canonical_hash, canonical_json, new_ref
from meta_research.research_pagination import bind_page
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.work_material_contract import WORK_MATERIAL_OPERATION_IDS, CREATION_MATERIAL_OPERATION_IDS
from meta_research.material_processing import MaterialProcessingMixin, material_treatments


@dataclass(frozen=True)
class MaterialSubmission:
    receiver: dict[str, object]
    selections: tuple[dict[str, object], ...]
    description: str
    uploads: tuple[dict[str, object], ...] = ()
    visible_to_agents: bool = True

    @classmethod
    def parse(cls, value):
        if (not isinstance(value, dict) or set(value) - {"receiver", "selections", "description", "uploads", "visible_to_agents"}
                or not {"receiver", "selections", "description"} <= set(value)):
            raise OwnerConflict("material_submission_invalid")
        receiver, selections, description = value["receiver"], value["selections"], value["description"]
        visible_to_agents = value.get("visible_to_agents", True)
        if (not isinstance(receiver, dict) or receiver.get("kind") not in {"creation", "manual", "current", "quest", "request", "acquired"}
            or not isinstance(selections, list) or not 0 <= len(selections) <= 100
            or not isinstance(description, str) or len(description) > 4000
            or type(visible_to_agents) is not bool):
            raise OwnerConflict("material_submission_invalid")
        uploads = value.get("uploads", [])
        if (not isinstance(uploads, list) or len(uploads) > 20 or not (selections or uploads)
                or (uploads and receiver.get("kind") not in {"creation", "manual", "current", "quest"})):
            raise OwnerConflict("material_submission_invalid")
        names = set()
        total = 0
        from meta_research.root_workspace import _relative_parts
        for upload in uploads:
            if (not isinstance(upload, dict) or set(upload) != {"relative_path", "media_type", "content_base64"}
                    or not isinstance(upload["media_type"], str) or not 1 <= len(upload["media_type"]) <= 256
                    or not isinstance(upload["content_base64"], str) or len(upload["content_base64"]) > 12 * 1024 * 1024):
                raise OwnerConflict("material_upload_invalid")
            try:
                parts = _relative_parts(upload["relative_path"])
                content = base64.b64decode(upload["content_base64"], validate=True)
            except (SemanticMcpError, ValueError, binascii.Error) as error:
                raise OwnerConflict("material_upload_invalid") from error
            name = upload["relative_path"]
            if (name in names or any(part.startswith('.delivery-') or part == '.delivery.json' for part in parts)
                    or any(name.startswith(prior + '/') or prior.startswith(name + '/') for prior in names)):
                raise OwnerConflict("material_upload_invalid")
            names.add(name)
            total += len(content)
            if total > 8 * 1024 * 1024:
                raise OwnerConflict("material_upload_too_large")
        return cls(receiver, tuple(selections), description, tuple(uploads), visible_to_agents)

    def as_dict(self):
        return {
            "receiver": self.receiver,
            "selections": list(self.selections),
            "description": self.description,
            **({"uploads": list(self.uploads)} if self.uploads else {}),
            **({"visible_to_agents": False} if not self.visible_to_agents else {}),
        }


MATERIAL_KEY_RE = re.compile(r"^M([1-9]\d*)$")


@dataclass(frozen=True, slots=True)
class MaterialAliasEntry:
    material_key: str
    reference_ref: str
    submission_ref: str
    ordinal: int
    created_at: float
    visible_to_agents: bool
    selection: dict[str, object]
    description: str
    ready: bool = True


def _sqlite_tables(connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).all()
    }


def _material_alias_entries_from_rows(rows) -> tuple[MaterialAliasEntry, ...]:
    entries: list[MaterialAliasEntry] = []
    seen: set[str] = set()
    for row in rows:
        ref = str(row.reference_ref)
        if ref in seen:
            continue
        seen.add(ref)
        selection = json.loads(row.selection_json) if row.selection_json else {}
        command = json.loads(row.command_json) if row.command_json else {}
        state = str(getattr(row, "state", "ready") or "ready")
        entries.append(
            MaterialAliasEntry(
                material_key=f"M{len(entries) + 1}",
                reference_ref=ref,
                submission_ref=str(row.submission_ref),
                ordinal=int(row.ordinal),
                created_at=float(row.created_at),
                visible_to_agents=bool(getattr(row, "visible_to_agents", 1)),
                selection=selection if isinstance(selection, dict) else {},
                description=str(command.get("description") or "").strip(),
                ready=(state == "ready"),
            )
        )
    return tuple(entries)


def _quest_material_where_clauses(tables: set[str]) -> list[str]:
    quest_clauses = [
        "json_extract(s.receiver_json,'$.quest_ref')=:quest",
        "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root WHERE json_extract(root.value,'$.quest_ref')=:quest)",
    ]
    if "hc_manual_question_creations" in tables:
        quest_clauses.append(
            "(s.anchor_kind='manual' AND EXISTS (SELECT 1 FROM hc_manual_question_creations m WHERE m.context_ref=s.anchor_ref AND m.quest_ref=:quest))"
        )
    if "rg_quests" in tables:
        quest_clauses.append(
            "(s.anchor_kind='creation' AND EXISTS (SELECT 1 FROM rg_quests q WHERE q.initialization_id=s.anchor_ref AND q.quest_ref=:quest))"
        )
        req_clauses = [
            "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root JOIN rg_quests q ON q.initialization_id=json_extract(root.value,'$.initialization_id') WHERE q.quest_ref=:quest)"
        ]
        if {"ar_deepfetch_runs", "hc_deepfetch_requests"} <= tables:
            req_clauses.append(
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref JOIN rg_quests q ON q.initialization_id=d.initialization_id WHERE q.quest_ref=:quest)"
            )
        quest_clauses.append(f"(s.anchor_kind IN ('request','acquired') AND ({' OR '.join(req_clauses)}))")
    return quest_clauses


def count_visible_quest_materials(connection, quest_ref: str) -> int:
    """Pure SQL count of ready, agent-visible Quest work materials (zero JSON/object materialization)."""
    if not isinstance(quest_ref, str) or not quest_ref:
        return 0
    tables = _sqlite_tables(connection)
    if not {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
        return 0
    quest_clauses = _quest_material_where_clauses(tables)
    return int(
        connection.execute(
            text(
                "SELECT COUNT(DISTINCT r.reference_ref) "
                "FROM hc_work_material_references r "
                "JOIN hc_work_material_submissions s USING(submission_ref) "
                "WHERE s.state = 'ready' "
                "AND r.visible_to_agents = 1 "
                "AND s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
                "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') "
                f"AND ({' OR '.join(quest_clauses)})"
            ),
            {"quest": quest_ref},
        ).scalar_one()
        or 0
    )


def quest_material_aliases(
    connection, quest_ref: str, *, visible_only: bool = False
) -> tuple[MaterialAliasEntry, ...]:
    """Assign stable Quest-scoped M1/M2/... aliases in chronological `(created_at ASC, ordinal ASC)` order.

    ALL persisted references for the Quest (including pending/aborted deliveries and
    hidden materials) reserve their monotonic ordinal at registration time so neither
    delayed delivery recovery nor toggling `visible_to_agents` ever shifts M2 -> M1.
    """
    if not isinstance(quest_ref, str) or not quest_ref:
        return ()
    tables = _sqlite_tables(connection)
    if not {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
        return ()
    quest_clauses = _quest_material_where_clauses(tables)
    rows = connection.execute(
        text(
            "SELECT r.reference_ref, r.submission_ref, r.ordinal, r.selection_json, "
            "r.visible_to_agents, s.state, s.command_json, s.created_at "
            "FROM hc_work_material_references r "
            "JOIN hc_work_material_submissions s USING(submission_ref) "
            "WHERE s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
            "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') "
            f"AND ({' OR '.join(quest_clauses)}) "
            "ORDER BY s.created_at ASC, r.ordinal ASC, r.reference_ref ASC"
        ),
        {"quest": quest_ref},
    ).all()
    entries = _material_alias_entries_from_rows(rows)
    if visible_only:
        return tuple(item for item in entries if item.ready and item.visible_to_agents)
    return entries


def resolve_quest_material_ref(
    connection,
    quest_ref: str,
    ref: str,
    *,
    require_visible: bool = True,
    allow_internal: bool = True,
) -> MaterialAliasEntry | None:
    """Resolve `M1/M2/...` (or internal `material:<64hex>` behind the gate) within a Quest."""
    if not isinstance(ref, str) or not ref:
        return None
    entries = quest_material_aliases(connection, quest_ref, visible_only=False)
    matched: MaterialAliasEntry | None = None
    if MATERIAL_KEY_RE.fullmatch(ref):
        matched = next((item for item in entries if item.material_key == ref), None)
    elif allow_internal:
        matched = next((item for item in entries if item.reference_ref == ref), None)
    if matched is None:
        return None
    if require_visible and not (matched.ready and matched.visible_to_agents):
        return None
    return matched


def scope_material_alias_map(
    connection,
    *,
    quest_ref: str | None = None,
    initialization_id: str | None = None,
    manual_creation_ref: str | None = None,
) -> dict[str, str]:
    """Return `{internal_reference_ref: 'M1'}` in stable chronological order for Quest or creation scope."""
    tables = _sqlite_tables(connection)
    if not quest_ref and manual_creation_ref and "hc_manual_question_creations" in tables:
        row = connection.execute(
            text("SELECT quest_ref FROM hc_manual_question_creations WHERE context_ref=:ref"),
            {"ref": manual_creation_ref},
        ).first()
        if row is not None and row.quest_ref:
            quest_ref = str(row.quest_ref)
    if not quest_ref and initialization_id and "rg_quests" in tables:
        row = connection.execute(
            text("SELECT quest_ref FROM rg_quests WHERE initialization_id=:init"),
            {"init": initialization_id},
        ).first()
        if row is not None and row.quest_ref:
            quest_ref = str(row.quest_ref)
    if quest_ref:
        return {
            entry.reference_ref: entry.material_key
            for entry in quest_material_aliases(connection, quest_ref, visible_only=False)
        }
    if not initialization_id:
        return {}
    if not {"hc_work_material_references", "hc_work_material_submissions"} <= tables:
        return {}
    req_clauses = [
        "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root WHERE json_extract(root.value,'$.initialization_id')=:init)"
    ]
    if {"ar_deepfetch_runs", "hc_deepfetch_requests"} <= tables:
        req_clauses.append(
            "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref WHERE d.initialization_id=:init)"
        )
    rows = connection.execute(
        text(
            "SELECT r.reference_ref, r.submission_ref, r.ordinal, r.selection_json, "
            "1 AS visible_to_agents, s.state, s.command_json, s.created_at "
            "FROM hc_work_material_references r "
            "JOIN hc_work_material_submissions s USING(submission_ref) "
            "WHERE ("
            "(s.anchor_kind='creation' AND s.anchor_ref=:init) OR "
            f"(s.anchor_kind IN ('request','acquired') AND ({' OR '.join(req_clauses)}))"
            ") ORDER BY s.created_at ASC, r.ordinal ASC, r.reference_ref ASC"
        ),
        {"init": initialization_id},
    ).all()
    return {
        entry.reference_ref: entry.material_key
        for entry in _material_alias_entries_from_rows(rows)
    }


def project_agent_guidance_materials(
    connection,
    quest_ref: str,
    guidance_record: dict[str, object],
    *,
    cross_quest: bool = False,
) -> dict[str, object]:
    """Filter hidden work materials and project internal material refs to M1/M2 on Agent guidance reads.

    When cross_quest=True, omits all target-Quest M1 paths/refs/readers and sets
    external_materials_omitted_count ONLY when the target Quest has N > 0 ready visible materials.
    """
    entries = quest_material_aliases(connection, quest_ref, visible_only=False)
    visible_alias_by_ref = {
        entry.reference_ref: entry.material_key
        for entry in entries
        if entry.ready and entry.visible_to_agents
    }
    projected = dict(guidance_record)
    if cross_quest:
        projected["work_materials"] = []
        omitted_count = len(visible_alias_by_ref)
        if omitted_count > 0:
            projected["external_materials_omitted_count"] = omitted_count
        else:
            projected.pop("external_materials_omitted_count", None)
    else:
        raw_submissions = projected.get("work_materials")
        if isinstance(raw_submissions, list):
            projected_submissions: list[dict[str, object]] = []
            for sub in raw_submissions:
                if not isinstance(sub, dict):
                    continue
                raw_refs = sub.get("references")
                if not isinstance(raw_refs, list):
                    continue
                visible_refs: list[dict[str, object]] = []
                for item in raw_refs:
                    if not isinstance(item, dict):
                        continue
                    if not item.get("visible_to_agents", True):
                        continue
                    internal_ref = str(item.get("reference_ref") or "")
                    alias = visible_alias_by_ref.get(internal_ref)
                    if alias is None:
                        continue
                    visible_refs.append(
                        {
                            "reference_ref": alias,
                            "material_key": alias,
                            "kind": item.get("kind"),
                            "description": item.get("description"),
                            "path": item.get("path"),
                            "absolute_path": item.get("absolute_path"),
                            "read_state": item.get("read_state"),
                            "reader": {
                                "operation_id": "human_interaction.read",
                                "arguments": {"entry_kind": "materials", "reference_ref": alias},
                            },
                        }
                    )
                if visible_refs or not raw_refs:
                    projected_submissions.append(
                        {
                            "description": sub.get("description"),
                            "state": sub.get("state"),
                            "references": visible_refs,
                        }
                    )
            projected["work_materials"] = projected_submissions
    raw_guidance = projected.get("guidance")
    if isinstance(raw_guidance, dict) and (
        "work_material_refs" in raw_guidance or "work_materials" in raw_guidance
    ):
        projected["guidance"] = {
            k: v
            for k, v in raw_guidance.items()
            if k not in {"work_material_refs", "work_materials"}
        }
    return projected


def materials_page_revision(
    connection,
    *,
    quest_ref: str,
    query: str = "",
    rows=None,
    offset: int = 0,
    query_revision: str | None = None,
) -> str:
    """Shared deterministic qrev_ token for Quest-scoped visible ready work materials."""
    if rows is None:
        rows = connection.execute(
            text(
                "SELECT r.reference_ref, r.submission_ref "
                "FROM hc_work_material_references r "
                "JOIN hc_work_material_submissions s USING(submission_ref) "
                "WHERE s.state='ready' AND r.visible_to_agents=1 AND ("
                "(s.anchor_kind='quest' AND s.anchor_ref=:quest) OR "
                "(s.anchor_kind='guidance' AND EXISTS ("
                "SELECT 1 FROM hc_soft_constraints c WHERE c.constraint_ref=s.anchor_ref "
                "AND c.scope_ref=:scope)) OR "
                "(s.anchor_kind='creation' AND EXISTS ("
                "SELECT 1 FROM rg_quests q WHERE q.quest_ref=:quest "
                "AND q.initialization_id=s.anchor_ref)) OR "
                "(s.anchor_kind IN ('request','acquired') AND ("
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                "JOIN rg_quests q ON q.initialization_id=json_extract(root.value,'$.initialization_id') "
                "WHERE q.quest_ref=:quest) OR "
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                "JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') "
                "JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref "
                "JOIN rg_quests q ON q.initialization_id=d.initialization_id "
                "WHERE q.quest_ref=:quest)))) "
                "ORDER BY s.created_at ASC, r.ordinal ASC, r.reference_ref ASC"
            ),
            {"quest": quest_ref, "scope": "quest:" + quest_ref},
        ).all()
    return bind_page(
        {"entry": "work_materials", "quest_ref": quest_ref, "query": query},
        [[str(row.reference_ref), str(row.submission_ref)] for row in rows],
        offset=offset,
        query_revision=query_revision,
    )


def material_reference(database, reference_ref):
    with database.read() as connection:
        row = connection.execute(text("SELECT r.*, s.receiver_json, s.command_json, s.command_hash, s.state, s.created_at, s.anchor_kind, s.anchor_ref "
            "FROM hc_work_material_references r JOIN hc_work_material_submissions s USING (submission_ref) "
            "WHERE r.reference_ref=:ref"), {"ref": reference_ref}).first()
        if row is None or row.state != "ready":
            raise OwnerConflict("material_reference_not_found")
        selection = json.loads(row.selection_json)
        command = json.loads(row.command_json)
        receiver = json.loads(row.receiver_json)
        if canonical_hash(selection) != row.selection_hash or canonical_hash(command) != row.command_hash or command["receiver"] != receiver:
            raise OwnerConflict("material_receipt_invalid")
        source_guidance = None
        if row.anchor_kind == "guidance":
            from meta_research.owners.human_collaboration_ladder import guidance_binding_from_row
            guide_row = connection.execute(text("SELECT * FROM hc_soft_constraints WHERE constraint_ref=:ref"),
                {"ref": row.anchor_ref}).first()
            if guide_row is None:
                raise OwnerConflict("material_receipt_invalid")
            binding = guidance_binding_from_row(guide_row)
            guidance = binding["guidance"]
            source_guidance = {
                "constraint_ref": binding["constraint_ref"],
                "revision": binding.get("revision"),
                **{key: guidance.get(key) for key in ("text", "assistant_understanding", "applies_to", "semantic_scope", "strength")},
                "preserve_conditions": guidance.get("preserve_conditions", []),
                "scope_confirmation": "confirmed" if guidance.get("semantic_scope") is not None else "legacy_unconfirmed",
            }
        accesses = connection.execute(text("SELECT result_json,actor FROM hc_work_material_accesses WHERE reference_ref=:ref ORDER BY created_at,access_ref"), {"ref": reference_ref}).all()
    facts = []
    for access in accesses:
        value = json.loads(access.result_json)
        actor = access.actor if value.get("reader_kind") == "root" else "browser" if value.get("reader_kind") == "browser" else None
        facts.append({**value, "actor": actor})
    ranges = [fact for fact in facts if fact["operation"] == "read" and "error" not in fact]
    return {"reference_ref": row.reference_ref, "submission_ref": row.submission_ref, "receiver": receiver,
            "source": selection, "description": command["description"], "registered_at": row.created_at,
            "visible_to_agents": bool(getattr(row, "visible_to_agents", 1)),
            "availability": facts[-1].get("availability", "available") if facts else "available",
            "read_state": "read" if ranges else "not_read", "read_ranges": ranges,
            "failures": [fact for fact in facts if "error" in fact], "unexpanded": selection["kind"] == "directory",
            "reader": {"reference_ref": row.reference_ref}, "treatments": material_treatments(database, reference_ref=row.reference_ref),
            **({"source_guidance": source_guidance} if source_guidance is not None else {})}


def material_submission(database, submission_ref):
    with database.read() as connection:
        row = connection.execute(text("SELECT * FROM hc_work_material_submissions WHERE submission_ref=:ref"), {"ref": submission_ref}).first()
        if row is None or row.state != "ready":
            raise OwnerConflict("material_reference_not_found")
        references = connection.execute(text("SELECT reference_ref FROM hc_work_material_references WHERE submission_ref=:ref ORDER BY ordinal"), {"ref": submission_ref}).all()
    command = json.loads(row.command_json)
    if canonical_hash(command) != row.command_hash or command['receiver'] != json.loads(row.receiver_json):
        raise OwnerConflict('material_receipt_invalid')
    uploads = []
    for root in command['receiver'].get('roots', []):
        for upload in command.get('uploads', []):
            uploads.append({**root, 'media_type': upload['media_type'], 'file': {
                'workspace_ref': root['workspace_ref'],
                'path': 'inbox/' + canonical_hash({'delivery_ref': submission_ref}) + '/' + upload['relative_path'],
                'sha256': hashlib.sha256(base64.b64decode(upload['content_base64'], validate=True)).hexdigest()}})
    return {"submission_ref": submission_ref, "receiver": json.loads(row.receiver_json),
            "references": [material_reference(database, item.reference_ref) for item in references],
            "description": command["description"], "state": "saved", "created_at": row.created_at,
            **({'uploads': uploads} if uploads else {})}


def material_submissions_for(database, anchor_kind, anchor_ref):
    with database.read() as connection:
        rows = connection.execute(text("SELECT submission_ref FROM hc_work_material_submissions WHERE anchor_kind=:kind AND anchor_ref=:anchor AND state='ready' ORDER BY created_at,submission_ref"), {"kind": anchor_kind, "anchor": anchor_ref}).all()
    return [material_submission(database, row.submission_ref) for row in rows]


class WorkMaterialsMixin(MaterialProcessingMixin):
    def creation_material_snapshot(self, anchor):
        from meta_research.creation_inputs import material_snapshot
        return material_snapshot(self, anchor)

    def begin_creation_material_operation(self, inputs, binding, operation_ref):
        from meta_research.creation_inputs import CreationMaterialOperation
        operation = CreationMaterialOperation(self, inputs, binding, operation_ref)
        if not hasattr(self, "_creation_material_operations"):
            self._creation_material_operations = {}
        self._creation_material_operations[operation_ref] = operation
        return operation

    def _creation_material_operation(self, context):
        operation = getattr(self, "_creation_material_operations", {}).get(context.run_ref)
        if operation is None:
            raise OwnerConflict("creation_material_scope_invalid")
        operation.authorize(context)
        return operation

    def material_receiver(self, kind, anchor_ref):
        if kind == "creation":
            view = self.query_quest_creation(anchor_ref)
            return {"kind": kind, "initialization_id": anchor_ref, "draft_revision": view["quest_draft"]["revision"],
                    "draft_hash": view["quest_draft"]["hash"], "root_session_ref": view["intent_session"]["ref"]}
        if kind == "manual":
            view = self.query_manual_question_creation(anchor_ref)
            return {"kind": kind, "context_ref": anchor_ref, "quest_ref": view["quest_ref"],
                    "parent_question_ref": view["parent_question_ref"], "generation": view["generation"]}
        if kind == "quest":
            if not isinstance(anchor_ref, str) or not anchor_ref or self._research_graph.query_quest_by_ref(anchor_ref) is None:
                raise OwnerConflict("material_receiver_invalid")
            return {"kind": "quest", "quest_ref": anchor_ref}
        raise OwnerConflict("material_receiver_invalid")

    def current_material_receiver(self, quest_ref, question_ref=None):
        return self._root_workspaces.current_material_receiver(quest_ref, question_ref)

    def _validate_material_receiver(self, receiver):
        kind = receiver["kind"]
        if kind == "creation":
            view = self.query_quest_creation(receiver.get("initialization_id"))
            if view["status"] in {"completed", "cancelled"}:
                raise OwnerConflict("material_receiver_closed")
            current = self.material_receiver(kind, receiver["initialization_id"])
        elif kind == "manual":
            view = self.query_manual_question_creation(receiver.get("context_ref"))
            if view["status"] in {"completed", "cancelled"}:
                raise OwnerConflict("material_receiver_closed")
            current = self.material_receiver(kind, receiver["context_ref"])
        elif kind == "current":
            current = self.current_material_receiver(receiver.get("quest_ref"), receiver.get("question_ref"))
        elif kind == "quest":
            current = self.material_receiver("quest", receiver.get("quest_ref"))
        else:
            raise OwnerConflict("material_receiver_invalid")
        if receiver != current:
            raise OwnerConflict("material_receiver_stale")

    def _material_replay(self, connection, key, command):
        row = connection.execute(text("SELECT * FROM hc_work_material_submissions WHERE idempotency_key=:key"), {"key": key}).first()
        if row is not None and row.command_hash != canonical_hash(command):
            raise OwnerConflict("material_idempotency_conflict")
        return row

    def _prepare_material_submission(self, value):
        submission = MaterialSubmission.parse(value)
        paths = set()
        for selection in submission.selections:
            self._root_workspaces.server_files.validate_selection(selection)
            if selection["absolute_path"] in paths:
                raise OwnerConflict("material_selection_duplicate")
            paths.add(selection["absolute_path"])
        return submission

    def _insert_material_submission(self, connection, *, command, key, anchor_kind, anchor_ref,
                                    state="ready", validate_receiver=True):
        replay = self._material_replay(connection, key, command)
        if replay is not None:
            if replay.state == 'pending' and state == 'ready' and command.get('uploads'):
                if replay.anchor_kind != anchor_kind:
                    raise OwnerConflict('material_idempotency_conflict')
                self._validate_material_receiver(command['receiver'])
                connection.execute(text("UPDATE hc_work_material_submissions SET state='ready',anchor_ref=:anchor WHERE submission_ref=:ref AND state='pending'"),
                    {'anchor': anchor_ref, 'ref': replay.submission_ref})
                self._feed.record(connection, 'human_collaboration.work_materials_submitted',
                    {'submission_ref': replay.submission_ref, 'anchor_kind': anchor_kind, 'anchor_ref': anchor_ref})
            return replay.submission_ref
        submission = MaterialSubmission.parse(command)
        if validate_receiver:
            self._validate_material_receiver(submission.receiver)
        reference = "material_submission:" + canonical_hash({"key": key})
        if submission.uploads and state != 'pending':
            raise OwnerConflict('material_upload_pending')
        connection.execute(text("INSERT INTO hc_work_material_submissions (submission_ref,idempotency_key,command_hash,command_json,receiver_json,anchor_kind,anchor_ref,state,created_at) "
            "VALUES (:ref,:key,:hash,:command,:receiver,:kind,:anchor,:state,:now)"),
            {"ref": reference, "key": key, "hash": canonical_hash(command), "command": canonical_json(command),
             "receiver": canonical_json(submission.receiver), "kind": anchor_kind, "anchor": anchor_ref, "state": state, "now": time.time()})
        visible_flag = 1 if submission.visible_to_agents else 0
        for ordinal, selection in enumerate(submission.selections):
            ref = "material:" + canonical_hash({"submission": reference, "ordinal": ordinal})
            connection.execute(text("INSERT INTO hc_work_material_references (reference_ref,submission_ref,ordinal,selection_json,selection_hash,visible_to_agents) VALUES (:ref,:submission,:ordinal,:selection,:hash,:visible)"),
                {"ref": ref, "submission": reference, "ordinal": ordinal, "selection": canonical_json(selection), "hash": canonical_hash(selection), "visible": visible_flag})
        for root in submission.receiver.get("roots", []):
            connection.execute(text("INSERT INTO hc_work_material_roots (submission_ref,workspace_ref) VALUES (:ref,:workspace)"),
                {"ref": reference, "workspace": root["workspace_ref"]})
        if state == 'ready':
            self._feed.record(connection, "human_collaboration.work_materials_submitted", {"submission_ref": reference, "anchor_kind": anchor_kind, "anchor_ref": anchor_ref})
        return reference

    def _data_root_dir(self) -> Path:
        return Path(self._database.path).resolve().parent

    def _persist_uploaded_materials(self, *, base_dir: Path, uploads: tuple[dict[str, object], ...], description: str) -> list[dict[str, object]]:
        from meta_research.root_workspace import _relative_parts
        import secrets
        resolved_base = base_dir.resolve()
        resolved_base.mkdir(parents=True, exist_ok=True)
        selections = []
        for upload in uploads:
            parts = _relative_parts(str(upload["relative_path"]))
            if not parts:
                raise OwnerConflict("material_upload_invalid")
            target = resolved_base.joinpath(*parts)
            parent = resolved_base
            for part in parts[:-1]:
                parent = parent / part
                if parent.is_symlink():
                    raise OwnerConflict("material_unsafe")
                parent.mkdir(exist_ok=True)
            if target.is_symlink():
                raise OwnerConflict("material_unsafe")
            content = base64.b64decode(str(upload["content_base64"]), validate=True)
            digest = hashlib.sha256(content).hexdigest()
            reuse = False
            if target.exists():
                if not target.is_file():
                    raise OwnerConflict("material_unsafe")
                if hashlib.sha256(target.read_bytes()).hexdigest() == digest:
                    reuse = True
            if reuse:
                try:
                    os.chmod(target, 0o444)
                except OSError:
                    pass
            if not reuse:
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
            selection = self._root_workspaces.server_files.inspect(
                str(target.resolve()),
                description=description or str(upload["relative_path"]),
            )
            selections.append(selection)
        return selections

    def _materialize_work_material_command(self, *, command: dict[str, object], key: str, anchor_kind: str, anchor_ref: str, quest_ref: str | None = None) -> dict[str, object]:
        submission = MaterialSubmission.parse(command)
        if not submission.uploads:
            return command
        submission_dir = "material_submission_" + canonical_hash({"key": key})
        if anchor_kind == "creation":
            base_dir = self._data_root_dir() / "initializations" / str(anchor_ref) / "uploaded-materials" / submission_dir
        else:
            qref = quest_ref or submission.receiver.get("quest_ref")
            if not isinstance(qref, str) or not qref:
                raise OwnerConflict("material_receiver_invalid")
            base_dir = self._data_root_dir() / "quests" / qref / "uploaded-materials" / submission_dir
        with self._database.read() as connection:
            existing = connection.execute(text("SELECT * FROM hc_work_material_submissions WHERE idempotency_key=:key"), {"key": key}).first()
        if existing is not None and existing.state == "ready":
            saved_cmd = json.loads(existing.command_json)
            if (saved_cmd.get("receiver") != submission.receiver
                    or saved_cmd.get("description") != submission.description
                    or bool(saved_cmd.get("visible_to_agents", True)) != submission.visible_to_agents):
                raise OwnerConflict("material_idempotency_conflict")
            saved_selections = list(saved_cmd.get("selections") or [])
            if len(saved_selections) != len(submission.selections) + len(submission.uploads):
                raise OwnerConflict("material_idempotency_conflict")
            if saved_selections[:len(submission.selections)] != list(submission.selections):
                raise OwnerConflict("material_idempotency_conflict")
            resolved_base = base_dir.resolve()
            for sel, upload in zip(saved_selections[len(submission.selections):], submission.uploads):
                expected_path = str((resolved_base / str(upload["relative_path"])).resolve())
                if sel.get("absolute_path") != expected_path:
                    raise OwnerConflict("material_idempotency_conflict")
                target_file = Path(expected_path)
                content = base64.b64decode(str(upload["content_base64"]), validate=True)
                if not target_file.is_file() or hashlib.sha256(target_file.read_bytes()).digest() != hashlib.sha256(content).digest():
                    raise OwnerConflict("material_idempotency_conflict")
            return saved_cmd
        upload_selections = self._persist_uploaded_materials(
            base_dir=base_dir,
            uploads=submission.uploads,
            description=submission.description,
        )
        return {
            "receiver": submission.receiver,
            "selections": [*submission.selections, *upload_selections],
            "description": submission.description,
            **({"visible_to_agents": False} if not submission.visible_to_agents else {}),
        }

    def _prepare_material_upload_delivery(self, command, key, anchor_kind):
        """Persist the exact pending command before any inbox publication.

        A retry completes the same delivery. A failed receiving-root write or
        final authority transaction leaves a traceable, protected pending
        submission rather than unowned files or a false accepted result.
        """
        submission = MaterialSubmission.parse(command)
        if not submission.uploads:
            return
        with self._database.fenced_write() as connection:
            existing = self._material_replay(connection, key, command)
            if existing is not None and existing.state == 'ready':
                return
            if existing is not None and existing.anchor_kind != anchor_kind:
                raise OwnerConflict('material_idempotency_conflict')
            reference = self._insert_material_submission(connection, command=command, key=key,
                anchor_kind=anchor_kind, anchor_ref='pending:' + canonical_hash({'key': key}), state='pending')
        self._root_workspaces.deliver_current_material(submission.receiver, delivery_ref=reference,
            files=tuple((item['relative_path'], base64.b64decode(item['content_base64'], validate=True))
                        for item in submission.uploads))

    def register_work_materials(self, *, anchor_kind, anchor_ref, command, idempotency_key):
        if anchor_kind not in {"creation", "manual"} or not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise OwnerConflict("material_submission_invalid")
        submission = MaterialSubmission.parse(command)
        receiver_anchor = submission.receiver.get("initialization_id" if anchor_kind == "creation" else "context_ref")
        if submission.receiver["kind"] != anchor_kind or receiver_anchor != anchor_ref:
            raise OwnerConflict("material_receiver_invalid")
        if submission.uploads:
            quest_ref = None
            if anchor_kind == "manual":
                quest_ref = submission.receiver.get("quest_ref")
                if not isinstance(quest_ref, str) or not quest_ref:
                    quest_ref = self.query_manual_question_creation(anchor_ref)["quest_ref"]
            command = self._materialize_work_material_command(
                command=command,
                key=idempotency_key,
                anchor_kind=anchor_kind,
                anchor_ref=anchor_ref,
                quest_ref=quest_ref,
            )
        with self._database.read() as connection:
            replay = self._material_replay(connection, idempotency_key, command)
        if replay is not None:
            return self.query_material_submission(replay.submission_ref)
        self._prepare_material_submission(command)
        with self._database.fenced_write() as connection:
            ref = self._insert_material_submission(connection, command=command, key=idempotency_key,
                anchor_kind=anchor_kind, anchor_ref=anchor_ref)
        return self.query_material_submission(ref)

    def set_work_material_visibility(self, reference_ref: str, *, visible_to_agents: bool) -> dict[str, object]:
        if not isinstance(reference_ref, str) or not reference_ref or type(visible_to_agents) is not bool:
            raise OwnerConflict("material_visibility_invalid")
        with self._database.fenced_write() as connection:
            row = connection.execute(
                text(
                    "SELECT r.reference_ref, s.state FROM hc_work_material_references r "
                    "JOIN hc_work_material_submissions s USING (submission_ref) WHERE r.reference_ref = :ref"
                ),
                {"ref": reference_ref},
            ).first()
            if row is None or row.state != "ready":
                raise OwnerConflict("material_reference_not_found")
            connection.execute(
                text("UPDATE hc_work_material_references SET visible_to_agents = :visible WHERE reference_ref = :ref"),
                {"visible": 1 if visible_to_agents else 0, "ref": reference_ref},
            )
            self._feed.record(
                connection,
                "human_collaboration.work_material_visibility_updated",
                {"reference_ref": reference_ref, "visible_to_agents": visible_to_agents},
            )
        return self.query_work_material(reference_ref)

    def query_quest_work_materials(self, quest_ref: str, *, limit: int = 100) -> list[dict[str, object]]:
        if not isinstance(quest_ref, str) or not quest_ref:
            return []
        with self._database.read() as connection:
            rows = connection.execute(
                text(
                    "SELECT r.reference_ref FROM hc_work_material_references r "
                    "JOIN hc_work_material_submissions s USING(submission_ref) "
                    "WHERE s.state='ready' AND s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
                    "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') AND ("
                    "json_extract(s.receiver_json,'$.quest_ref')=:quest OR "
                    "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                    "WHERE json_extract(root.value,'$.quest_ref')=:quest) OR "
                    "(s.anchor_kind='creation' AND EXISTS (SELECT 1 FROM rg_quests q "
                    "WHERE q.initialization_id=s.anchor_ref AND q.quest_ref=:quest)) OR "
                    "(s.anchor_kind IN ('request','acquired') AND ("
                    "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                    "JOIN rg_quests q ON q.initialization_id=json_extract(root.value,'$.initialization_id') "
                    "WHERE q.quest_ref=:quest) OR "
                    "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                    "JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') "
                    "JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref "
                    "JOIN rg_quests q ON q.initialization_id=d.initialization_id "
                    "WHERE q.quest_ref=:quest)))) "
                    "ORDER BY s.created_at DESC, r.ordinal ASC, r.reference_ref ASC LIMIT :limit"
                ),
                {"quest": quest_ref, "limit": limit},
            ).all()
        return [self.query_work_material(row.reference_ref) for row in rows]

    def query_material_submission(self, submission_ref):
        return material_submission(self._database, submission_ref)

    def query_work_materials(self, anchor_kind, anchor_ref):
        return material_submissions_for(self._database, anchor_kind, anchor_ref)

    def query_work_material(self, reference_ref):
        return material_reference(self._database, reference_ref)

    def _material_visible_workspaces(self, context):
        locations = self._root_workspaces.receiving_locations(context)
        visible = {location.workspace_ref for location in locations}
        if context.root_kind != "companion":
            return visible
        companion = self.query_companion_work_context(context.root_session_ref)
        if companion is None or not companion.get("quest_ref"):
            return visible
        quest_ref = companion["quest_ref"]
        if not any(location.quest_ref == quest_ref for location in locations):
            return visible
        # Only registered inputs gain visibility. Their frozen receiver stays the
        # original research root; generic workspace access is unchanged.
        with self._database.read() as connection:
            rows = connection.execute(text(
                "SELECT DISTINCT w.workspace_ref FROM hc_work_material_roots w "
                "JOIN hc_work_material_submissions s USING(submission_ref), "
                "json_each(s.receiver_json, '$.roots') root "
                "WHERE s.state='ready' AND json_extract(root.value, '$.workspace_ref')=w.workspace_ref "
                "AND json_extract(root.value, '$.quest_ref')=:quest"
            ), {"quest": quest_ref}).all()
        visible.update(row.workspace_ref for row in rows)
        return visible

    def _authorize_material(self, reference, context):
        if context is None:
            return
        if not reference.get("visible_to_agents", True):
            raise DomainRejected("resource.not_found", message="Material was not found.")
        if context.phase == "creation_materials":
            self._creation_material_operation(context).authorize(context, reference["reference_ref"])
            return
        visible = self._material_visible_workspaces(context)
        receiver = reference["receiver"]
        if (not visible.intersection(root["workspace_ref"] for root in receiver.get("roots", []))
                and reference["reference_ref"] not in self._quest_directory_references(context)):
            raise DomainRejected("resource.not_found", message="Material was not found.")

    def _quest_directory_references(self, context):
        # The current runtime binding is checked on every call. Persistent
        # server references (including human uploads/directories, acquired
        # server materials, and initialization-phase HumanRequest deliveries)
        # remain visible across receiving-work/Cycle boundaries.
        location = self._root_workspaces.bind_runtime(context).location
        if not location.quest_ref:
            return set()
        with self._database.read() as connection:
            rows = connection.execute(text(
                "SELECT r.reference_ref FROM hc_work_material_references r "
                "JOIN hc_work_material_submissions s USING(submission_ref) "
                "WHERE s.state='ready' AND r.visible_to_agents=1 AND s.anchor_kind IN ('creation','manual','guidance','input','request','acquired') "
                "AND json_extract(r.selection_json,'$.kind') IN ('directory','file') AND ("
                "json_extract(s.receiver_json,'$.quest_ref')=:quest OR "
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                "WHERE json_extract(root.value,'$.quest_ref')=:quest) OR "
                "(s.anchor_kind='creation' AND EXISTS (SELECT 1 FROM rg_quests q "
                "WHERE q.initialization_id=s.anchor_ref AND q.quest_ref=:quest)) OR "
                "(s.anchor_kind IN ('request','acquired') AND ("
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                "JOIN rg_quests q ON q.initialization_id=json_extract(root.value,'$.initialization_id') "
                "WHERE q.quest_ref=:quest) OR "
                "EXISTS (SELECT 1 FROM json_each(s.receiver_json,'$.roots') root "
                "JOIN ar_deepfetch_runs dr ON dr.run_ref=json_extract(root.value,'$.work_ref') "
                "JOIN hc_deepfetch_requests d ON d.request_ref=dr.request_ref "
                "JOIN rg_quests q ON q.initialization_id=d.initialization_id "
                "WHERE q.quest_ref=:quest))))"
            ), {"quest": location.quest_ref}).all()
        return {row.reference_ref for row in rows}

    def _record_material_access(self, reference_ref, actor, path, value):
        with self._database.fenced_write() as connection:
            connection.execute(text("INSERT INTO hc_work_material_accesses (access_ref,reference_ref,path,actor,result_json,created_at) VALUES (:ref,:reference,:path,:actor,:result,:now)"),
                {"ref": new_ref("material_access"), "reference": reference_ref, "path": path, "actor": actor,
                 "result": canonical_json(value), "now": time.time()})
            if value.get("operation") == "read" and "error" not in value:
                self._feed.record(connection, "human_collaboration.work_material_read", {"reference_ref": reference_ref,
                    "actor": actor if value.get("reader_kind") == "root" else "browser"})

    def _resolve_material_ref_for_context(self, reference_ref: str, context) -> str:
        if not isinstance(reference_ref, str) or not MATERIAL_KEY_RE.fullmatch(reference_ref):
            return reference_ref
        if context is None:
            raise OwnerConflict("material_reference_not_found")
        if context.phase == "creation_materials":
            operation = self._creation_material_operation(context)
            for idx, item in enumerate(operation.inputs.references, start=1):
                key = item.get("material_key") or f"M{idx}"
                if key == reference_ref:
                    return str(item["reference_ref"])
            raise DomainRejected("resource.not_found", message="Material was not found.")
        quest_ref = None
        init_id = None
        try:
            location = self._root_workspaces.bind_runtime(context).location
            quest_ref = location.quest_ref
            init_id = location.initialization_id
        except Exception:
            scope = self._material_scope(context)
            quest_ref = scope.get("quest_ref") if isinstance(scope, dict) else None
        with self._database.read() as connection:
            if quest_ref:
                entry = resolve_quest_material_ref(
                    connection, quest_ref, reference_ref, require_visible=True, allow_internal=False
                )
                if entry is not None:
                    return entry.reference_ref
            elif init_id:
                alias_map = scope_material_alias_map(connection, initialization_id=init_id)
                for internal_ref, key in alias_map.items():
                    if key == reference_ref:
                        return internal_ref
        raise DomainRejected("resource.not_found", message="Material was not found.")

    def _alias_map_for_context(self, context) -> dict[str, str]:
        if context is None:
            return {}
        if context.phase == "creation_materials":
            operation = self._creation_material_operation(context)
            return {
                str(item["reference_ref"]): str(item.get("material_key") or f"M{idx}")
                for idx, item in enumerate(operation.inputs.references, start=1)
            }
        quest_ref = None
        init_id = None
        try:
            location = self._root_workspaces.bind_runtime(context).location
            quest_ref = location.quest_ref
            init_id = location.initialization_id
        except Exception:
            scope = self._material_scope(context)
            quest_ref = scope.get("quest_ref") if isinstance(scope, dict) else None
        if not quest_ref and not init_id:
            return {}
        with self._database.read() as connection:
            return scope_material_alias_map(
                connection, quest_ref=quest_ref, initialization_id=init_id
            )

    def discover_work_materials(
        self,
        *,
        reference_ref=None,
        path="",
        cursor=None,
        limit=50,
        query="",
        query_revision=None,
        context=None,
        actor="browser",
        offset=0,
        quest_ref=None,
    ):
        if reference_ref is None:
            if (
                type(offset) is not int
                or offset < 0
                or type(limit) is not int
                or not 1 <= limit <= 100
                or not isinstance(query, str)
                or len(query) > 1024
            ):
                raise OwnerConflict("material_page_invalid")
            from meta_research.rg_semantic_search import extract_semantic_fields, parse_query, score_semantic_fields, search_sort_key

            parsed_q = parse_query(query)
            if context is not None and context.phase == "creation_materials":
                operation = self._creation_material_operation(context)
                all_refs = [
                    {
                        **operation.reference_view(item["reference_ref"]),
                        "material_key": str(item.get("material_key") or f"M{idx + 1}"),
                    }
                    for idx, item in enumerate(operation.inputs.references)
                ]
                if not parsed_q.is_empty:
                    scored_refs = []
                    for item in all_refs:
                        fields = extract_semantic_fields(
                            {
                                "material_key": item.get("material_key"),
                                "reference_ref": item.get("reference_ref"),
                                "description": item.get("description"),
                                "path": (item.get("source") or {}).get("absolute_path"),
                            }
                        )
                        match = score_semantic_fields(parsed_q, fields)
                        if match is not None:
                            scored_refs.append((search_sort_key(match, str(item.get("material_key") or item.get("reference_ref") or "")), item))
                    scored_refs.sort(key=lambda pair: pair[0])
                    filtered_refs = [item for _, item in scored_refs]
                else:
                    filtered_refs = all_refs
                revision = bind_page(
                    {
                        "entry": "creation_materials",
                        "set_hash": operation.inputs.set_hash,
                        "query": query,
                    },
                    [[item.get("reference_ref"), item.get("material_key")] for item in filtered_refs],
                    offset=offset,
                    query_revision=query_revision,
                )
                total = len(filtered_refs)
                page_refs = filtered_refs[offset : offset + limit]
                next_offset = offset + len(page_refs) if page_refs and offset + len(page_refs) < total else None
                return {
                    "references": page_refs,
                    "total": total,
                    "offset": offset,
                    "limit": limit,
                    "next_offset": next_offset,
                    "query_revision": revision,
                    "material_set_hash": operation.inputs.set_hash,
                }
            visible = None if context is None else sorted(self._material_visible_workspaces(context))
            directories = [] if context is None else sorted(self._quest_directory_references(context))
            with self._database.read() as connection:
                sql_query = (
                    "SELECT r.reference_ref, s.submission_ref "
                    "FROM hc_work_material_references r "
                    "JOIN hc_work_material_submissions s USING(submission_ref) "
                    "WHERE s.state='ready'"
                )
                params: dict[str, object] = {}
                if visible is not None:
                    sql_query += (
                        " AND r.visible_to_agents=1 AND ("
                        "EXISTS (SELECT 1 FROM hc_work_material_roots w "
                        "WHERE w.submission_ref=s.submission_ref "
                        "AND w.workspace_ref IN (SELECT value FROM json_each(:visible))) "
                        "OR r.reference_ref IN (SELECT value FROM json_each(:directories)))"
                    )
                    params["visible"] = json.dumps(visible)
                    params["directories"] = json.dumps(directories)
                all_rows = connection.execute(
                    text(sql_query + " ORDER BY s.created_at ASC, r.ordinal ASC, r.reference_ref ASC"),
                    params,
                ).all()
            alias_map = self._alias_map_for_context(context)
            quest_scope = quest_ref or (self._material_scope(context).get("quest_ref") if context is not None else None)
            if quest_scope:
                with self._database.read() as connection:
                    revision = materials_page_revision(
                        connection,
                        quest_ref=quest_scope,
                        query=query,
                        rows=all_rows,
                        offset=offset,
                        query_revision=query_revision,
                    )
            else:
                revision = bind_page(
                    {"entry": "work_materials", "quest_ref": quest_scope, "query": query},
                    [[str(row.reference_ref), str(row.submission_ref)] for row in all_rows],
                    offset=offset,
                    query_revision=query_revision,
                )
            all_items = []
            scored_items = []
            for row in all_rows:
                item = self.query_work_material(row.reference_ref)
                alias = alias_map.get(str(row.reference_ref))
                if alias is not None:
                    item = {**item, "material_key": alias}
                if not parsed_q.is_empty:
                    fields = extract_semantic_fields(
                        {
                            "material_key": item.get("material_key"),
                            "reference_ref": item.get("reference_ref"),
                            "description": item.get("description"),
                            "path": (item.get("source") or {}).get("absolute_path"),
                        }
                    )
                    match = score_semantic_fields(parsed_q, fields)
                    if match is None:
                        continue
                    scored_items.append((search_sort_key(match, str(item.get("material_key") or item.get("reference_ref") or "")), item))
                else:
                    all_items.append(item)
            if not parsed_q.is_empty:
                scored_items.sort(key=lambda pair: pair[0])
                all_items = [item for _, item in scored_items]
            total = len(all_items)
            references_out = all_items[offset : offset + limit]
            next_offset = offset + len(references_out) if references_out and offset + len(references_out) < total else None
            retained = []
            if context is not None and quest_scope:
                retained = material_treatments(
                    self._database,
                    quest_ref=quest_scope,
                    offset=offset,
                    limit=limit + 1,
                    selected_only=True,
                )
            return {
                "references": references_out,
                "total": total,
                "offset": offset,
                "limit": limit,
                "next_offset": next_offset,
                "query_revision": revision,
                "retained_treatments": retained[:limit],
            }
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        reference = self.query_work_material(reference_ref)
        self._authorize_material(reference, context)
        if context is not None and context.phase == "creation_materials":
            reference = self._creation_material_operation(context).reference_view(reference_ref)
        actor = context.run_ref if context is not None else actor
        try:
            result = self._root_workspaces.server_files.discover(reference["source"], actor=actor + ":" + reference_ref, path=path, cursor=cursor, limit=limit)
        except OwnerConflict as error:
            self._record_material_access(reference_ref, actor, path, {"operation": "discover", "error": error.code, "availability": error.code, "path": path})
            raise
        self._record_material_access(reference_ref, actor, path, {"operation": "discover", "availability": "available", "path": path})
        self._authorize_material(reference, context)
        public_ref = self._alias_map_for_context(context).get(reference_ref, reference_ref) if (context is not None and context.phase != "creation_materials") else reference_ref
        return {"reference_ref": public_ref, **result, "read_state": reference["read_state"]}

    def inspect_work_material_kind(self, *, reference_ref, path="", context=None) -> str:
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        reference = self.query_work_material(reference_ref)
        self._authorize_material(reference, context)
        if context is not None and context.phase == "creation_materials":
            reference = self._creation_material_operation(context).reference_view(reference_ref)
        return self._root_workspaces.server_files.inspect_reference_kind(reference["source"], path=path)

    def list_work_material_directory(self, *, reference_ref, path="", offset=0, limit=20, context=None, actor="browser"):
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        reference = self.query_work_material(reference_ref)
        self._authorize_material(reference, context)
        if context is not None and context.phase == "creation_materials":
            reference = self._creation_material_operation(context).reference_view(reference_ref)
        actor = context.run_ref if context is not None else actor
        try:
            result = self._root_workspaces.server_files.list_directory_page(
                reference["source"], path=path, offset=offset, limit=limit
            )
        except OwnerConflict as error:
            self._record_material_access(
                reference_ref,
                actor,
                path,
                {"operation": "discover", "error": error.code, "availability": error.code, "path": path},
            )
            raise
        self._record_material_access(
            reference_ref, actor, path, {"operation": "discover", "availability": "available", "path": path}
        )
        self._authorize_material(reference, context)
        public_ref = (
            self._alias_map_for_context(context).get(reference_ref, reference_ref)
            if (context is not None and context.phase != "creation_materials")
            else reference_ref
        )
        return {"reference_ref": public_ref, **result, "read_state": reference["read_state"]}

    def read_work_material_byte_page(
        self,
        *,
        reference_ref,
        path="",
        observation_ref=None,
        offset=0,
        limit=16384,
        context=None,
        actor="browser",
    ):
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        reference = self.query_work_material(reference_ref)
        self._authorize_material(reference, context)
        actor = context.run_ref if context is not None else actor
        try:
            value = self._root_workspaces.server_files.read_byte_page(
                reference["source"],
                path=path,
                observation_ref=observation_ref,
                offset=offset,
                limit=limit,
            )
        except OwnerConflict as error:
            self._record_material_access(
                reference_ref,
                actor,
                path,
                {"operation": "read", "error": error.code, "availability": error.code, "path": path},
            )
            raise
        witness = None
        self._authorize_material(reference, context)
        if context is not None and context.phase == "creation_materials":
            operation = self._creation_material_operation(context)
            legacy_like = {
                "observation": value.get("observation"),
                "offset": offset,
                "eof": bool(value.get("complete")),
            }
            witness = operation.witness(reference_ref, path, legacy_like)
        self._record_material_access(
            reference_ref,
            actor,
            path,
            {
                "operation": "read",
                "path": path,
                "reader_kind": "root" if context is not None else "browser",
                "observation_ref": (value.get("observation") or {}).get("observation_ref"),
                "offset": offset,
                "bytes": len(value["text"].encode("utf-8")) if isinstance(value.get("text"), str) else 0,
                "eof": bool(value.get("complete")),
                "availability": "available",
                **({"witness": witness.as_dict(), "fence_ref": operation.fence_ref} if witness else {}),
            },
        )
        public_ref = (
            self._alias_map_for_context(context).get(reference_ref, reference_ref)
            if (context is not None and context.phase != "creation_materials")
            else reference_ref
        )
        return {
            **value,
            "source_ref": public_ref,
            "reference_ref": public_ref,
            **({"read_witness": witness.as_dict()} if witness else {}),
        }

    def read_work_material(self, *, reference_ref, path="", observation_ref=None, offset=0, max_bytes=65536, context=None, actor="browser", record_file_required_error: bool = True):
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        reference = self.query_work_material(reference_ref)
        self._authorize_material(reference, context)
        actor = context.run_ref if context is not None else actor
        try:
            value = self._root_workspaces.server_files.read(reference["source"], path=path, observation_ref=observation_ref, offset=offset, max_bytes=max_bytes)
        except OwnerConflict as error:
            if not (error.code == "material_file_required" and not record_file_required_error):
                self._record_material_access(reference_ref, actor, path, {"operation": "read", "error": error.code, "availability": error.code, "path": path})
            raise
        witness = None
        self._authorize_material(reference, context)
        if context is not None and context.phase == "creation_materials":
            operation = self._creation_material_operation(context)
            witness = operation.witness(reference_ref, path, value)
        self._record_material_access(reference_ref, actor, path, {"operation": "read", "path": path,
            "reader_kind": "root" if context is not None else "browser",
            "observation_ref": value["observation"]["observation_ref"], "offset": offset, "bytes": value["bytes"],
            "eof": value["eof"], "availability": "available",
            **({"witness": witness.as_dict(), "fence_ref": operation.fence_ref} if witness else {})})
        public_ref = self._alias_map_for_context(context).get(reference_ref, reference_ref) if (context is not None and context.phase != "creation_materials") else reference_ref
        return {"reference_ref": public_ref, **value,
                **({"read_witness": witness.as_dict()} if witness else {})}

    def discover_creation_materials(self, *, initialization_id=None, context_ref=None, **arguments):
        kind, anchor = ("creation", initialization_id) if initialization_id is not None else ("manual", context_ref)
        self.material_receiver(kind, anchor)
        allowed = {ref["reference_ref"] for item in self.query_work_materials(kind, anchor) for ref in item["references"]}
        reference = arguments.get("reference_ref")
        if reference is None:
            return {"references": [self.query_work_material(ref) for ref in sorted(allowed)], "next_offset": None}
        if reference not in allowed:
            raise DomainRejected("resource.not_found", message="Material was not found.")
        return self.discover_work_materials(**arguments)

    def read_creation_material(self, *, initialization_id=None, context_ref=None, **arguments):
        kind, anchor = ("creation", initialization_id) if initialization_id is not None else ("manual", context_ref)
        self.material_receiver(kind, anchor)
        allowed = {ref["reference_ref"] for item in self.query_work_materials(kind, anchor) for ref in item["references"]}
        if arguments["reference_ref"] not in allowed:
            raise DomainRejected("resource.not_found", message="Material was not found.")
        return self.read_work_material(**arguments)

    def copy_creation_material(self, *, context, effect_id, reference_ref, path, observation_ref, max_bytes=1048576):
        from meta_research.creation_inputs import material_bytes
        from meta_research.material_processing import RuntimeMaterialOperation
        reference_ref = self._resolve_material_ref_for_context(reference_ref, context)
        creation = context.phase == "creation_materials"
        operation = (
            self._creation_material_operation(context)
            if creation
            else RuntimeMaterialOperation(self, context)
        )
        operation.authorize(context, reference_ref)
        if type(max_bytes) is not int or not 1 <= max_bytes <= 8 * 1024**2:
            raise OwnerConflict("creation_copy_limit_invalid")
        request = {"reference_ref": reference_ref, "path": path,
                   "observation_ref": observation_ref, "max_bytes": max_bytes}
        key = context.effect_key(effect_id) if creation else self._material_effect_key(context, effect_id, "copy")
        request_hash = canonical_hash(request)
        with self._database.fenced_write() as connection:
            if creation:
                active = connection.execute(text("SELECT state,fence_ref FROM hc_creation_material_operations WHERE operation_ref=:ref"),
                    {"ref": operation.operation_ref}).one()
                if active.state != "active" or active.fence_ref != operation.fence_ref:
                    raise OwnerConflict("creation_material_scope_invalid")
            row = connection.execute(text("SELECT * FROM hc_creation_material_copies WHERE effect_key=:key"), {"key": key}).first()
            if row is not None:
                if row.request_hash != request_hash:
                    raise OwnerConflict("creation_copy_identity_conflict")
                return self.reconcile_creation_copy(context=context, effect_id=effect_id)
            connection.execute(text("INSERT INTO hc_creation_material_copies "
                "(effect_key,operation_ref,fence_ref,request_hash,state) VALUES (:key,:operation,:fence,:hash,'pending')"),
                {"key": key, "operation": operation.operation_ref, "fence": operation.fence_ref, "hash": request_hash})
        try:
            reference = self.query_work_material(reference_ref)
            with self._root_workspaces.server_files._open_reference(reference["source"], path) as (_, observed):
                if observed["kind"] != "file" or observed["observation_ref"] != observation_ref:
                    raise OwnerConflict("material_source_changed")
                if int(observed["size"]) > max_bytes:
                    raise OwnerConflict("creation_copy_too_large", {"path": ["max_bytes"],
                        "required_bytes": int(observed["size"]), "maximum": 8 * 1024**2,
                        "message": "The observed file exceeds max_bytes.",
                        "correction": "Reconcile first. If failed, use paged reads or a new copy with a sufficient allowed limit."})
            suffix = Path(path or reference["source"]["absolute_path"]).suffix
            if len(suffix) > 24 or not all(character.isalnum() or character == "." for character in suffix):
                suffix = ""
            digest, witnesses, offset = hashlib.sha256(), [], 0
            with operation.work.new_copy(key, suffix) as (stream, name):
                while True:
                    page = self.read_work_material(context=context, reference_ref=reference_ref,
                        path=path, observation_ref=observation_ref, offset=offset, max_bytes=min(65536, max_bytes - offset + 1))
                    content = material_bytes(page)
                    offset += len(content)
                    if offset > max_bytes:
                        raise OwnerConflict("creation_copy_too_large", {"path": ["max_bytes"],
                            "required_bytes_at_least": offset, "maximum": 8 * 1024**2,
                            "message": "Reading the file exceeded max_bytes.",
                            "correction": "Reconcile first. If failed, rediscover the file and use paged reads or a new copy."})
                    stream.write(content)
                    digest.update(content)
                    witnesses.append(page.get("read_witness") or {"reference_ref": reference_ref, "path": path,
                        "observation_ref": observation_ref, "offset": page["offset"], "length": len(content), "actor": context.run_ref})
                    if page["eof"]:
                        break
                    if not content:
                        raise OwnerConflict("material_source_changed")
                details = os.fstat(stream.fileno())
                receipt = {"state": "ready", "effect_key": key,
                    "work_file": {"kind": "work_file", "work_ref": operation.work.work_ref, "path": name, "trial_ref": key},
                    "working_path": (str(operation.work.work_directory / name) if creation
                        else str(operation.work.location.directory / name)),
                    "source": {"kind": "original_file", "reference_ref": reference_ref, "path": path, "observation_ref": observation_ref},
                    "bytes": offset, "sha256": digest.hexdigest(), "read_witnesses": witnesses,
                    "device": details.st_dev, "inode": details.st_ino}
            operation.authorize(context, reference_ref)
            with self._database.fenced_write() as connection:
                connection.execute(text("UPDATE hc_creation_material_copies SET state='ready',receipt_json=:receipt WHERE effect_key=:key AND state='pending'"),
                    {"key": key, "receipt": canonical_json(receipt)})
            return receipt
        except BaseException:
            with self._database.fenced_write() as connection:
                connection.execute(text("UPDATE hc_creation_material_copies SET state='failed' WHERE effect_key=:key AND state='pending'"), {"key": key})
            raise

    def reconcile_creation_copy(self, *, context, effect_id):
        from meta_research.material_processing import RuntimeMaterialOperation
        creation = context.phase == "creation_materials"
        operation = (
            self._creation_material_operation(context)
            if creation
            else RuntimeMaterialOperation(self, context, read_only=True)
        )
        key = context.effect_key(effect_id) if creation else self._material_effect_key(context, effect_id, "copy")
        with self._database.read() as connection:
            row = connection.execute(text("SELECT * FROM hc_creation_material_copies WHERE effect_key=:key"), {"key": key}).first()
        if row is None:
            return {"state": "absent"}
        if row.operation_ref != operation.operation_ref or row.fence_ref != operation.fence_ref:
            raise OwnerConflict("creation_material_scope_invalid")
        if row.state != "ready":
            return {"state": row.state}
        receipt = json.loads(row.receipt_json)
        operation.work.copy_receipt_available(receipt)
        return receipt


def material_operations(human):
    def call(context, arguments):
        try:
            if context.operation_id == WORK_MATERIAL_OPERATION_IDS[0]:
                return human.discover_work_materials(context=context, **arguments)
            if context.operation_id == WORK_MATERIAL_OPERATION_IDS[1]:
                return human.read_work_material(context=context, **arguments)
            return human.copy_creation_material(context=context, **arguments)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
    properties = {"reference_ref": {"type": "string", "maxLength": 96}, "path": {"type": "string", "maxLength": 4096}}
    return (SemanticOperation(WORK_MATERIAL_OPERATION_IDS[0], "human_collaboration",
        "Discover saved work material references visible to this actual root and eligible earlier work. Human directory references stay read-only and visible to current authorized roots throughout their Quest while their original receiver remains unchanged. A registered Quest Companion also sees submitted inputs for its Quest. Expand one original server directory at a time without preloading, hashing, copying or formal RM intake. Entries and unexpanded scope do not prove reading or understanding. Use observation_ref from an entry for a bounded read.", call,
        {"type": "object", "properties": {**properties, "cursor": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, "additionalProperties": False}, {"type": "object"}),
        SemanticOperation(WORK_MATERIAL_OPERATION_IDS[1], "human_collaboration",
        "Read at most 65536 requested bytes from a saved server material reference. observation_ref is optional: when omitted, the server computes and returns the current observation_ref on-the-fly; when supplied, strict identity validation applies. Recheck original source identity and current root visibility. Returns UTF-8 or base64, exact byte interval, observation.observation_ref and EOF; records successful ranges and failures without claiming comprehension. No RM binding is required.", call,
        {"type": "object", "properties": {**properties, "observation_ref": {"type": "string", "minLength": 1}, "offset": {"type": "integer", "minimum": 0, "default": 0}, "max_bytes": {"type": "integer", "minimum": 1, "maximum": 65536, "default": 65536}}, "required": ["reference_ref"], "additionalProperties": False}, {"type": "object"}),
        SemanticOperation(CREATION_MATERIAL_OPERATION_IDS[2], "human_collaboration",
        "Copy one explicitly requested observed original file into independent editable work using the shared observed-file copier. Creation operations keep their isolated work. Reads bounded original ranges; default 1MiB, maximum 8MiB; no directory recursion. Retry unchanged effect_id or reconcile via effects.reconcile; edited copies are never overwritten. Neither copies nor new outputs are automatically retained.", call,
        {"type": "object", "properties": {**properties, "observation_ref": {"type": "string", "minLength": 1}, "effect_id": {"type": "string", "minLength": 1, "maxLength": 128}, "max_bytes": {"type": "integer", "minimum": 1, "maximum": 8388608}},
         "required": ["reference_ref", "path", "observation_ref", "effect_id"], "additionalProperties": False}, {"type": "object"}, "effect", "effects.reconcile"))
