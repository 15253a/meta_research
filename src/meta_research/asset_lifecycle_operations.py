import hashlib
import os
from pathlib import Path
import stat

from meta_research.errors import ContractViolation
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.research_content import _quest, _reading_quest, _reader
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from sqlalchemy import text


_TARGET_NOTE_SCHEMA = "meta-research/target-workspace-note/v1"
_TARGET_NOTE_PATHS = frozenset(
    {"outputs/analysis/research-note.md", "handoff/final-message.md"}
)
_TARGET_NOTE_RESERVED_PROVENANCE = frozenset(
    {
        "producer_kind",
        "target_ref",
        "target_run_ref",
        "workspace_ref",
        "relative_path",
        "source_content_hash",
        "source_locator",
    }
)


_PRIVATE_ASSET_FIELDS = frozenset({"content_hash", "manifest_hash", "receipt", "receipt_hash"})


def _public_asset_dict(raw: dict[str, object] | None) -> dict[str, object] | None:
    if raw is None:
        return None
    out = {k: v for k, v in raw.items() if k not in _PRIVATE_ASSET_FIELDS}
    if "provenance" in out:
        prov = out["provenance"]
        if isinstance(prov, dict):
            clean_prov = {
                k: v
                for k, v in prov.items()
                if k not in {"original_source", "source_locator", "source_content_hash"}
                and not k.endswith("_hash")
            }
            if isinstance(clean_prov.get("source"), dict):
                src = dict(clean_prov["source"])
                ref_val = src.get("reference_ref")
                if isinstance(ref_val, str) and ref_val.startswith("material:"):
                    src.pop("reference_ref", None)
                clean_prov["source"] = src
            out["provenance"] = clean_prov
    return out


def _public_intake_result(raw: dict[str, object] | None) -> dict[str, object] | None:
    if raw is None:
        return None
    out = {k: v for k, v in raw.items() if k not in _PRIVATE_ASSET_FIELDS}
    if isinstance(out.get("asset"), dict):
        out["asset"] = _public_asset_dict(out["asset"])
    return out


def _public_lifecycle_changes(changes: object) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    if not isinstance(changes, list):
        return out
    for ch in changes:
        if not isinstance(ch, dict):
            continue
        item = {k: v for k, v in ch.items() if k not in _PRIVATE_ASSET_FIELDS}
        if "evidence_bindings" in item:
            bindings = item.pop("evidence_bindings")
            if isinstance(bindings, list):
                item["evidence_version_refs"] = [
                    str(b["version_ref"])
                    for b in bindings
                    if isinstance(b, dict) and isinstance(b.get("version_ref"), str)
                ]
        out.append(item)
    return out


def _compact_target_note_result(raw: dict[str, object]) -> dict[str, object]:
    """Return a zero-hash public MCP projection for target_workspace_note intake/replay/reconcile."""
    asset = raw.get("asset")
    compact_asset: dict[str, object] | None = None
    reader: dict[str, object] | None = None
    if isinstance(asset, dict):
        vref = asset.get("version_ref")
        compact_asset = {
            k: asset[k]
            for k in (
                "asset_ref",
                "version_ref",
                "memory_ref",
                "version_number",
                "source_kind",
                "display_name",
                "media_type",
                "byte_count",
                "custody_modes",
                "accepted_at",
            )
            if k in asset
        }
        if isinstance(vref, str) and vref:
            reader = {
                "operation_id": "research_memory.content.read",
                "arguments": {"source_ref": vref},
            }
    return {
        "job_ref": raw.get("job_ref"),
        "status": raw.get("status"),
        "source_kind": raw.get("source_kind"),
        "custody_mode": raw.get("custody_mode"),
        "attempt_count": raw.get("attempt_count"),
        "asset": compact_asset,
        "reader": reader,
        "failure_code": raw.get("failure_code"),
    }


def reconcile_asset_intake(memory, agent_runtime, *, context, effect_id: str) -> dict[str, object]:
    try:
        verified = agent_runtime.verify_root_agent_human_request_reconcile_scope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        quest_ref = verified.get("quest_ref")
        if not isinstance(quest_ref, str) or not quest_ref:
            raise OwnerConflict("content_quest_scope_required")
        effect_key = "mcp-asset:" + canonical_hash(
            {
                "run_ref": context.run_ref,
                "root_session_ref": context.root_session_ref,
                "root_kind": context.root_kind,
                "action": "intake",
                "effect_id": effect_id,
            }
        )
        target_replay = memory.query_target_note_intake_effect_record(effect_key)
        if target_replay is not None:
            result = _compact_target_note_result(target_replay["result"])
            return {"status": result["status"], "result": result}
        result = memory.reconcile_asset_intake_by_idempotency_key(effect_key)
        return {
            "status": "not_found" if result is None else result.status,
            "result": _public_intake_result(None if result is None else result.as_public_dict()),
        }
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def asset_lifecycle_operations(graph, memory, agent_runtime, target_run_agent=None, human_collaboration=None):
    string = {"type": "string", "minLength": 1, "maxLength": 16000}
    integer = {"type": "integer", "minimum": 0}

    def scope(context, version_ref=None, *, reconcile=False):
        if reconcile:
            verified = agent_runtime.verify_root_agent_human_request_reconcile_scope(
                root_kind=context.root_kind,
                run_ref=context.run_ref,
                attempt_ref=context.attempt_ref,
                root_session_ref=context.root_session_ref,
                fence_ref=context.fence_ref,
                runtime_binding_hash=context.capability_binding_hash,
            )
            quest_ref = verified.get("quest_ref")
            if not isinstance(quest_ref, str) or not quest_ref:
                raise OwnerConflict("content_quest_scope_required")
        else:
            quest_ref = _quest(agent_runtime, context)
        if version_ref is not None:
            graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref)
        return quest_ref

    def key(context, effect_id, action):
        return "mcp-asset:" + canonical_hash(
            {
                "run_ref": context.run_ref,
                "root_session_ref": context.root_session_ref,
                "root_kind": context.root_kind,
                "action": action,
                "effect_id": effect_id,
            }
        )

    def read(context, arguments, action):
        try:
            quest = _reading_quest(agent_runtime, context, source_quest_ref=arguments.get("source_quest_ref"),
                human_collaboration=human_collaboration)
            def status(asset_ref, version_ref=None):
                from meta_research.research_pagination import with_reader_quest
                value = memory.query_asset_status(asset_ref, version_ref=version_ref)
                history = value["history_reader"]
                return {**value, "history_reader": with_reader_quest(history, arguments.get("source_quest_ref"))}
            if action == "page":
                from meta_research.research_pagination import (
                    DEFAULT_LIST_PAGE_LIMIT,
                    MAX_LIST_PAGE_LIMIT,
                    bind_page,
                    canonical_reader,
                    carry_source_quest_ref,
                    page_envelope,
                    summary_head,
                )
                from meta_research.rg_semantic_search import (
                    extract_semantic_fields,
                    parse_query,
                    score_semantic_fields,
                    search_sort_key,
                )
                offset = arguments.get("offset", 0)
                limit = arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT)
                if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
                    raise OwnerConflict("content_page_invalid")
                query = str(arguments.get("query", ""))
                query_revision = arguments.get("query_revision")
                parsed = parse_query(query)
                with memory._database.read() as connection:
                    raw_rows = (
                        connection.execute(
                            text(
                                "WITH family_scope AS ("
                                "SELECT a.asset_ref FROM rm_assets a WHERE "
                                "EXISTS (SELECT 1 FROM rg_asset_roles r WHERE r.asset_ref=a.asset_ref AND r.quest_ref=:quest) "
                                "OR EXISTS (SELECT 1 FROM rm_asset_changes c WHERE c.asset_ref=a.asset_ref "
                                "AND c.kind='initial' AND json_extract(c.payload_json,'$.origin_quest_ref')=:quest)), "
                                "manifest_versions AS ("
                                "SELECT DISTINCT v.asset_ref,v.version_ref,v.version_number,v.display_name,v.media_type,v.source_kind "
                                "FROM rm_target_root_completion_manifests m "
                                "JOIN rg_targets t ON t.target_ref=m.target_ref "
                                "JOIN rg_target_graphs g ON g.graph_ref=t.graph_ref "
                                "JOIN rg_target_commits c ON c.target_ref=t.target_ref "
                                "JOIN rg_target_root_measurements accepted ON accepted.target_ref=t.target_ref "
                                "AND accepted.manifest_ref=m.manifest_ref "
                                "JOIN json_each(m.entries_json) e "
                                "JOIN rm_asset_versions v ON v.version_ref=json_extract(e.value,'$.binding.version_ref') "
                                "WHERE g.quest_ref=:quest), "
                                "candidates AS ("
                                "SELECT f.asset_ref,NULL AS exact_version_ref,v.display_name,v.media_type,v.source_kind "
                                "FROM family_scope f "
                                "JOIN rm_asset_versions v ON v.version_ref=("
                                "  SELECT v2.version_ref FROM rm_asset_versions v2 "
                                "  WHERE v2.asset_ref=f.asset_ref ORDER BY v2.version_number DESC LIMIT 1) "
                                "UNION ALL SELECT asset_ref,version_ref,display_name,media_type,source_kind FROM ("
                                "SELECT m.*,ROW_NUMBER() OVER (PARTITION BY m.asset_ref ORDER BY m.version_number DESC) AS selected "
                                "FROM manifest_versions m WHERE NOT EXISTS "
                                "(SELECT 1 FROM family_scope f WHERE f.asset_ref=m.asset_ref)) WHERE selected=1) "
                                "SELECT c.asset_ref,c.exact_version_ref,c.display_name,c.media_type,c.source_kind "
                                "FROM candidates c "
                                "JOIN rm_assets a ON a.asset_ref=c.asset_ref "
                                "ORDER BY a.created_at DESC,a.asset_ref"
                            ),
                            {"quest": quest},
                        )
                        .all()
                    )
                if parsed.is_empty:
                    all_refs = [(str(r.asset_ref), r.exact_version_ref) for r in raw_rows]
                else:
                    scored = []
                    for r in raw_rows:
                        fields = extract_semantic_fields(
                            {
                                "asset_ref": str(r.asset_ref),
                                "version_ref": str(r.exact_version_ref or ""),
                                "display_name": str(r.display_name or ""),
                                "media_type": str(r.media_type or ""),
                                "source_kind": str(r.source_kind or ""),
                            }
                        )
                        match = score_semantic_fields(parsed, fields)
                        if match is not None:
                            scored.append((search_sort_key(match, str(r.asset_ref)), (str(r.asset_ref), r.exact_version_ref)))
                    scored.sort(key=lambda pair: pair[0])
                    all_refs = [pair[1] for pair in scored]
                qrev = bind_page(
                    {"entry": "assets", "quest_ref": quest, "query": query},
                    [[a, str(v or "")] for a, v in all_refs],
                    offset=offset,
                    query_revision=query_revision,
                )
                total = len(all_refs)
                items = []
                source_quest_ref = arguments.get("source_quest_ref")
                for asset_ref, exact_version_ref in all_refs[offset : offset + limit]:
                    # Main SQL already enforces quest_ref scope; no redundant N+1 verify_asset_quest_scope here.
                    lifecycle = status(asset_ref, exact_version_ref)
                    version_ref = lifecycle['version_ref']
                    asset = memory.query_asset_version(version_ref)
                    lifecycle_state = lifecycle['state']
                    reader = canonical_reader(
                        "research_memory.content.read",
                        {"source_ref": version_ref, "version_ref": version_ref},
                        source_quest_ref=source_quest_ref,
                    )
                    pub_asset = _public_asset_dict(asset.as_public_dict()) or {}
                    pub_asset["lifecycle_state"] = lifecycle_state
                    items.append(
                        {
                            **summary_head(
                                ref=version_ref,
                                label=str(asset.display_name or asset_ref),
                                kind="AssetVersion",
                                summary=f"[{lifecycle_state}] {asset.media_type} ({asset.source_kind})",
                                reader=reader,
                            ),
                            "asset": pub_asset,
                            "lifecycle": lifecycle,
                            "reader": reader,
                        }
                    )
                next_offset = offset + len(items) if items and offset + len(items) < total else None
                return carry_source_quest_ref(
                    page_envelope(
                        items=items,
                        total=total,
                        offset=offset,
                        limit=limit,
                        next_offset=next_offset,
                        query_revision=qrev,
                    ),
                    source_quest_ref,
                )
            version_ref = arguments["version_ref"]
            graph.verify_asset_quest_scope(version_ref, quest_ref=quest)
            asset = memory.query_asset_version(version_ref)
            if action == "lifecycle":
                from meta_research.research_pagination import carry_source_quest_ref, with_reader_quest
                lifecycle = dict(memory.query_asset_lifecycle(asset.asset_ref))
                lifecycle["reference_revision"] = graph.query_asset_reference_revision()
                source_quest_ref = arguments.get("source_quest_ref")
                lifecycle["changes"] = _public_lifecycle_changes(lifecycle.get("changes"))
                versions = []
                for item in lifecycle.get("versions", []):
                    entry = {k: v for k, v in item.items() if k not in _PRIVATE_ASSET_FIELDS and k != "changes"}
                    entry_reader = entry.get("reader")
                    if isinstance(entry_reader, dict):
                        entry["reader"] = with_reader_quest(entry_reader, source_quest_ref)
                    else:
                        entry["reader"] = with_reader_quest(
                            {
                                "operation_id": "research_memory.content.read",
                                "arguments": {"source_ref": entry["version_ref"], "version_ref": entry["version_ref"]},
                            },
                            source_quest_ref,
                        )
                    versions.append(entry)
                lifecycle["versions"] = versions
                if isinstance(lifecycle.get("current_version_ref"), str) and lifecycle["current_version_ref"]:
                    curr_ref = lifecycle["current_version_ref"]
                    lifecycle["current_reader"] = with_reader_quest(
                        lifecycle.get("current_reader")
                        or {
                            "operation_id": "research_memory.content.read",
                            "arguments": {"source_ref": curr_ref, "version_ref": curr_ref},
                        },
                        source_quest_ref,
                    )
                return carry_source_quest_ref(lifecycle, source_quest_ref)
            lifecycle = status(asset.asset_ref)
            current = memory.query_current_asset(asset.asset_ref)
            return {
                "lifecycle": lifecycle,
                "asset": None if current is None else current.as_public_dict(),
            }
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def effect(context, arguments, action, reconcile):
        try:
            quest = scope(context, reconcile=reconcile)
            effect_key = key(context, arguments["effect_id"], action)
            if action == "intake":
                values = dict(arguments["intake"])
                if sum(name in values for name in ("text", "source", "target_workspace_note")) != 1:
                    raise OwnerConflict("asset_source_payload_ambiguous", {
                        "message": "intake requires exactly one of text, source or target_workspace_note.",
                        "correction": "Keep only the payload matching the intended source. This submission did not start an effect.",
                        "execution_stage": "before_source_resolution", "call_execution": "not_started", "effect_status": "not_applied",
                    })
                selector = values.pop("target_workspace_note", None)
                source_selector = values.pop("source", None)
                selected_source = None
                text_value = values.pop("text", None)
                if selector is not None:
                    if values.get("asset_ref") is not None or values.get("change") is not None:
                        raise OwnerConflict("target_note_selector_invalid")
                    if "provenance" in values:
                        raise OwnerConflict("target_note_provenance_reserved")
                    if target_run_agent is None:
                        raise OwnerConflict("target_note_intake_unavailable")
                    resolved_target_ref, relative_path = _resolve_target_note_selector(
                        selector=selector,
                        context=context,
                        target_run_agent=target_run_agent,
                    )
                    replay = memory.query_target_note_intake_effect_record(
                        effect_key
                    )
                    if replay is not None:
                        _verify_target_note_replay(
                            replay["binding"],
                            values=values,
                            quest_ref=quest,
                            target_ref=resolved_target_ref,
                            relative_path=relative_path,
                        )
                        result = _compact_target_note_result(replay["result"])
                        return {
                            "status": result["status"],
                            "result": result,
                        } if reconcile else result
                    if reconcile:
                        return {"status": "not_found", "result": None}
                    graph.verify_target_quest_scope(resolved_target_ref, quest_ref=quest)
                    workspace, workspace_path = target_run_agent.resolve_target_note_workspace(
                        resolved_target_ref
                    )
                    if workspace.target_ref != resolved_target_ref:
                        raise OwnerConflict("target_note_workspace_invalid")
                    content = _read_target_note_bytes(
                        workspace_path=workspace_path,
                        relative_path=relative_path,
                    )
                    content_hash = hashlib.sha256(content).hexdigest()
                    expected = _build_target_note_provenance(
                        target_ref=resolved_target_ref,
                        target_run_ref=workspace.target_run_ref,
                        workspace_ref=workspace.workspace_ref,
                        relative_path=relative_path,
                        content_hash=content_hash,
                    )
                    values["content"] = content
                    values["provenance"] = expected
                elif source_selector is not None:
                    from meta_research.asset_intake_sources import resolve_intake_source
                    _reject_target_note_provenance(values.get("provenance"))
                    selected_source = resolve_intake_source(human_collaboration, context, source_selector)
                    values["source_locator"] = selected_source.locator
                    values["provenance"] = {**selected_source.provenance,
                        "declared_provenance": values.get("provenance", {})}
                else:
                    _reject_target_note_provenance(values.get("provenance"))
                    if not isinstance(text_value, str):
                        raise OwnerConflict("asset_content_required")
                    values["content"] = text_value.encode("utf-8")
                # Resolve minimal change.evidence_version_refs gate-behind into full AcceptedAssetBinding dicts.
                if isinstance(values.get("change"), dict) and "evidence_version_refs" in values["change"]:
                    raw_change = dict(values["change"])
                    ev_refs = raw_change.pop("evidence_version_refs")
                    raw_change["evidence_bindings"] = [
                        graph.verify_asset_quest_scope(vref, quest_ref=quest).as_dict()
                        for vref in ev_refs
                    ]
                    values["change"] = raw_change
                values["origin_quest_ref"] = quest
                values["effect_scope_required"] = True
                request = AssetIntakeRequest(**values)
                change = request.change
                if change is not None:
                    scope(context, change["predecessor_version_ref"])
                    for binding in change.get("evidence_bindings", []):
                        scope(context, binding["version_ref"])

                is_material_source = (
                    isinstance(source_selector, dict)
                    and source_selector.get("kind") == "material"
                )
                role_idempotency_key = canonical_hash(
                    {"intake_effect_key": effect_key, "role": "quest_source_material"}
                )

                def _accept_material_role_in_tx(connection, binding) -> None:
                    graph.accept_asset_role_in_transaction(
                        connection,
                        binding=binding,
                        role="quest_source_material",
                        quest_ref=quest,
                        idempotency_key=role_idempotency_key,
                    )

                if selected_source is not None:
                    replay = memory.query_asset_intake_by_idempotency_key(effect_key, request)
                    if replay is not None and replay.status in {"accepted", "failed"}:
                        return _public_intake_result(replay.as_public_dict())
                    observed_source = selected_source.inspect()

                def effect_scope():
                    if scope(context) != quest:
                        raise OwnerConflict("asset_quest_scope_invalid")
                    if selector is not None:
                        ws2, ws2_path = target_run_agent.resolve_target_note_workspace(
                            resolved_target_ref
                        )
                        if (
                            ws2.target_ref != workspace.target_ref
                            or ws2.target_run_ref != workspace.target_run_ref
                            or ws2.workspace_ref != workspace.workspace_ref
                        ):
                            raise OwnerConflict("target_note_workspace_invalid")
                        current_content = _read_target_note_bytes(
                            workspace_path=ws2_path,
                            relative_path=relative_path,
                        )
                        if hashlib.sha256(current_content).hexdigest() != content_hash:
                            raise OwnerConflict("target_note_source_changed")
                    if selected_source is not None:
                        current = resolve_intake_source(human_collaboration, context, source_selector)
                        if (current.locator != selected_source.locator
                            or current.provenance != selected_source.provenance
                            or current.inspect() != observed_source):
                            raise OwnerConflict("asset_source_changed_during_intake")
                    if change is not None:
                        scope(context, change["predecessor_version_ref"])
                        for binding in change.get("evidence_bindings", []):
                            scope(context, binding["version_ref"])

                if selector is not None:
                    result = memory.submit_target_note_intake(
                        request,
                        idempotency_key=effect_key,
                        effect_scope=effect_scope,
                    )
                    return _compact_target_note_result(result.as_public_dict())
                elif is_material_source:
                    result = memory.submit_asset_intake(
                        request,
                        idempotency_key=effect_key,
                        effect_scope=effect_scope,
                        on_accepted_in_transaction=_accept_material_role_in_tx,
                    )
                else:
                    result = memory.submit_asset_intake(
                        request,
                        idempotency_key=effect_key,
                        effect_scope=effect_scope,
                    )
                return _public_intake_result(result.as_public_dict())
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    read_descriptions = {
        "page": (
            "Page accepted asset families in the current Quest with canonical {\"operation_id\", \"arguments\"} readers (offset/limit, default 20, max 25, next_offset == null ends, total == 0 means no match; optional qrev_ query_revision). "
            "query is lexical keyword search (not vector search; 2-5 keywords CN/EN mixed ok; \"...\" for exact phrases; >32 terms truncated to first 32). "
            "Family-authorized assets use lifecycle selection while manifest-only assets use the newest matching accepted version. "
            "Companion may select source_quest_ref for another currently HC-authorized Quest and carry it in returned readers. "
            "On version_stale, omit query_revision and restart at offset=0."
        ),
        "lifecycle": (
            "Read the lifecycle history (single top-level changes[]), supersession chain, correction explanations, and per-version canonical {\"operation_id\", \"arguments\"} readers for one exact asset version_ref. "
            "Exact historical content.read keeps original bytes. "
            "Companion may select source_quest_ref for another currently HC-authorized Quest."
        ),
    }
    operations = []
    from meta_research.research_pagination import (
        DEFAULT_LIST_PAGE_LIMIT,
        MAX_LIST_PAGE_LIMIT,
        QUERY_REVISION_PATTERN,
    )
    for action in ("page", "lifecycle"):
        properties = (
            {
                "query": {
                    "type": "string",
                    "maxLength": 1024,
                    "description": "词法关键词检索（非语义向量）；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。",
                },
                "offset": integer,
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_PAGE_LIMIT, "default": DEFAULT_LIST_PAGE_LIMIT},
                "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
            }
            if action == "page"
            else {"version_ref": string}
        )
        operations.append(
            SemanticOperation(
                semantic_operation_id="research_memory.assets." + action,
                owning_module="research_memory",
                description=read_descriptions[action],
                input_schema={
                    "type": "object",
                    "properties": {**properties, "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256}},
                    "required": [] if action == "page" else ["version_ref"],
                    "additionalProperties": False,
                },
                output_schema={"type": "object"},
                handler=lambda c, a, action=action: read(c, a, action),
            )
        )
    intake_schema = {
        "type": "object",
        "properties": {
            "source_kind": {"type": "string", "enum": ["text", "file", "local_path", "directory"]},
            "custody_mode": {"type": "string", "enum": ["managed", "linked_local"]},
            "display_name": string,
            "media_type": string,
            "text": {"type": "string", "maxLength": 16000000},
            "source": {
                "type": "object",
                "oneOf": [
                    {"type": "object", "properties": {"kind": {"const": "workspace"},
                        "workspace_ref": string, "path": {"type": "string", "minLength": 1, "maxLength": 4096}},
                     "required": ["kind", "workspace_ref", "path"], "additionalProperties": False},
                    {"type": "object", "properties": {"kind": {"const": "material"},
                        "reference_ref": string, "path": {"type": "string", "maxLength": 4096}},
                     "required": ["kind", "reference_ref", "path"], "additionalProperties": False},
                ]
            },
            "target_workspace_note": {
                "type": "object",
                "properties": {
                    "target_ref": string,
                    "relative_path": {
                        "type": "string",
                        "enum": sorted(_TARGET_NOTE_PATHS),
                    },
                },
                "required": ["relative_path"],
                "additionalProperties": False,
            },
            "provenance": {"type": "object"},
            "asset_ref": string,
            "change": {"type": "object"},
        },
        "required": ["source_kind", "custody_mode", "display_name"],
        "additionalProperties": False,
        "oneOf": [
            {"required": ["text"], "properties": {"source_kind": {"enum": ["text", "file"]},
                 "custody_mode": {"const": "managed"}},
             "allOf": [{"not": {"required": ["target_workspace_note"]}}, {"not": {"required": ["source"]}}]},
            {
                "required": ["target_workspace_note"],
                "allOf": [
                    {"not": {"required": ["text"]}},
                    {"not": {"required": ["provenance"]}},
                    {"not": {"required": ["source"]}},
                ],
                "properties": {"source_kind": {"enum": ["text", "file"]}, "custody_mode": {"const": "managed"}},
            },
            {"required": ["source"], "properties": {"source_kind": {"enum": ["local_path", "directory"]}},
             "allOf": [{"not": {"required": ["text"]}}, {"not": {"required": ["target_workspace_note"]}}]},
        ],
    }
    intake_schema["properties"]["change"] = {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["supplement", "substantive_change", "correction"],
            },
            "predecessor_version_ref": string,
            "expected_revision": integer,
            "explanation": string,
            "error": {
                **string,
                "description": "Required for correction. Describe the actual error.",
            },
            "scope": {
                **string,
                "description": "Required for correction. State the affected scientific scope.",
            },
            "evidence_version_refs": {
                "type": "array",
                "minItems": 1,
                "maxItems": 32,
                "items": {"type": "string", "minLength": 1, "maxLength": 1024},
                "description": "Required for correction. Supply accepted asset_version_* refs (resolved gate-behind).",
            },
            "impact": {
                "type": "array",
                "maxItems": 256,
                "items": {
                    "type": "object",
                    "properties": {
                        "work_ref": string,
                        "judgment": {
                            "type": "string",
                            "enum": ["unaffected", "recheck", "redo", "unknown"],
                        },
                        "explanation": string,
                    },
                    "required": ["work_ref", "judgment", "explanation"],
                    "additionalProperties": False,
                },
            },
            "no_affected_work_explanation": {
                **string,
                "description": "Required for correction when impact is omitted or empty. Explain the checked scope and why no work is affected. If impact is uncertain, list the actual work with judgment unknown instead.",
            },
        },
        "required": [
            "kind",
            "predecessor_version_ref",
            "expected_revision",
            "explanation",
        ],
        "additionalProperties": False,
        "allOf": [
            {
                "if": {"properties": {"kind": {"const": "correction"}}},
                "then": {
                    "required": ["error", "scope", "evidence_version_refs"],
                    "anyOf": [
                        {
                            "required": ["impact"],
                            "properties": {"impact": {"minItems": 1}},
                        },
                        {"required": ["no_affected_work_explanation"]},
                    ],
                },
            }
        ],
    }
    intake_description = (
        "Intake text, non-running Target workspace notes, or authorized Workspace/material files and directories into Research Memory as an immutable AssetVersion. "
        "For target_workspace_note pass only relative_path (and target_ref — required for Idea/Plan/Bundle/Reasoning, optional only inside a Target session); "
        "the system resolves the committed or latest terminal workspace, verifies non-running state, hashes behind the gate, and replays frozen bytes on retry. "
        "Select source_kind=local_path or directory plus source and managed/linked_local custody; supports atomic supplement, substantive_change, or correction against a predecessor. "
        "Caller provenance stays declarative; inspect queued or uncertain outcomes via effects.reconcile with operation_id='research_memory.assets.intake' and effect_id."
    )
    intake_properties = {
        "intake": intake_schema,
        "effect_id": {"type": "string", "minLength": 1, "maxLength": 128},
    }
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_memory.assets.intake",
            owning_module="research_memory",
            access_mode="effect",
            reconciliation_operation_id="effects.reconcile",
            description=intake_description,
            input_schema={
                "type": "object",
                "properties": intake_properties,
                "required": list(intake_properties),
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda c, a: effect(c, a, "intake", False),
        )
    )
    return tuple(operations)


def _resolve_target_note_selector(
    *, selector: object, context, target_run_agent
) -> tuple[str, str]:
    allowed = {"target_ref", "relative_path"}
    if not isinstance(selector, dict) or not set(selector) <= allowed:
        raise OwnerConflict("target_note_selector_invalid")
    relative_path = selector.get("relative_path")
    if not isinstance(relative_path, str) or relative_path not in _TARGET_NOTE_PATHS:
        raise OwnerConflict("target_note_selector_invalid")
    raw_target_ref = selector.get("target_ref")
    if raw_target_ref is not None and (not isinstance(raw_target_ref, str) or not raw_target_ref):
        raise ContractViolation(
            "input.invalid",
            message="target_ref must be a non-empty string when provided.",
            legacy_code="target_note_selector_invalid",
        )
    if context.root_kind == "target":
        own_target_ref = target_run_agent.resolve_target_ref_for_run(context.run_ref)
        if raw_target_ref is not None and raw_target_ref != own_target_ref:
            raise OwnerConflict("target_note_workspace_invalid")
        return own_target_ref, relative_path
    if not raw_target_ref:
        raise ContractViolation(
            "input.invalid",
            message="target_ref is required when intaking target_workspace_note from this stage.",
            legacy_code="target_note_target_ref_required",
        )
    return raw_target_ref, relative_path


def _build_target_note_provenance(
    *,
    target_ref: str,
    target_run_ref: str,
    workspace_ref: str,
    relative_path: str,
    content_hash: str,
) -> dict[str, object]:
    return {
        "schema_ref": _TARGET_NOTE_SCHEMA,
        "producer_kind": "target_workspace",
        "target_ref": target_ref,
        "target_run_ref": target_run_ref,
        "workspace_ref": workspace_ref,
        "relative_path": relative_path,
        "source_content_hash": content_hash,
        "source_locator": (
            "target-workspace://"
            + workspace_ref
            + "/"
            + relative_path
        ),
    }


def _reject_target_note_provenance(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise OwnerConflict("asset_provenance_invalid")
    if (
        value.get("schema_ref") == _TARGET_NOTE_SCHEMA
        or bool(set(value) & _TARGET_NOTE_RESERVED_PROVENANCE)
    ):
        raise OwnerConflict("target_note_provenance_reserved")


def _verify_target_note_replay(
    binding: object,
    *,
    values: dict[str, object],
    quest_ref: str,
    target_ref: str,
    relative_path: str,
) -> None:
    if not isinstance(binding, dict):
        raise OwnerConflict("asset_intake_idempotency_conflict")
    stored_selector = binding.get("selector")
    stored_intake = binding.get("intake")
    expected_intake_logical = {
        "source_kind": values.get("source_kind"),
        "custody_mode": values.get("custody_mode"),
        "display_name": str(values.get("display_name", "")).strip(),
        "media_type": str(
            values.get("media_type", "application/octet-stream")
        ).strip(),
        "asset_ref": values.get("asset_ref"),
        "asynchronous": False,
        "origin_quest_ref": quest_ref,
        "effect_scope_required": True,
    }
    if (
        binding.get("schema_ref") != "meta-research/target-note-intake-effect/v1"
        or binding.get("quest_ref") != quest_ref
        or not isinstance(stored_selector, dict)
        or stored_selector.get("target_ref") != target_ref
        or stored_selector.get("relative_path") != relative_path
        or not isinstance(stored_intake, dict)
        or any(stored_intake.get(k) != v for k, v in expected_intake_logical.items())
    ):
        raise OwnerConflict("asset_intake_idempotency_conflict")


def _read_target_note_bytes(*, workspace_path: Path, relative_path: str) -> bytes:
    try:
        path = Path(workspace_path)
        if stat.S_ISLNK(path.lstat().st_mode):
            raise OwnerConflict("target_note_symlink_forbidden")
        root = path.resolve(strict=True)
    except OwnerConflict:
        raise
    except OSError as error:
        raise OwnerConflict("target_note_workspace_invalid") from error
    relative = Path(relative_path)
    target_path = root.joinpath(relative)
    current = root
    for part in relative.parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as error:
            raise OwnerConflict("target_note_source_unavailable") from error
        if stat.S_ISLNK(mode):
            raise OwnerConflict("target_note_symlink_forbidden")
    resolved = target_path.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()):
        raise OwnerConflict("target_note_path_invalid")
    try:
        with target_path.open("rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > 16_000_000:
                raise OwnerConflict("target_note_source_invalid")
            content = source.read(16_000_001)
            after = os.fstat(source.fileno())
    except OwnerConflict:
        raise
    except OSError as error:
        raise OwnerConflict("target_note_source_unavailable") from error
    if (
        len(content) > 16_000_000
        or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    ):
        raise OwnerConflict("target_note_source_changed")
    try:
        content.decode("utf-8")
    except UnicodeError as error:
        raise OwnerConflict("target_note_utf8_required") from error
    return content
