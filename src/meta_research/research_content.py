"""Exact shared reading through the accepting Owners; no materialized copies."""
from __future__ import annotations

import json
import re

from sqlalchemy import text

from meta_research.context_presentation import ExactContextPages, context_read_page
from meta_research.errors import DomainRejected
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.plan_contract import adoption_binding_with_reader_quest
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    VERSION_STALE_RETRY_MESSAGE,
    bind_page,
    canonical_reader,
    carry_source_quest_ref,
    compact_summary,
    page_envelope,
    summary_head,
    with_reader_quest,
)
from meta_research.accepted_materials import DeepFetchAcceptedMaterials
from meta_research.rg_semantic_search import (
    compact_one_line,
    extract_semantic_fields,
    parse_query,
    safe_json_dict,
    score_semantic_fields,
    search_sort_key,
    summarize_structured_dict,
)


_UNSELECTED = object()


def _read_resource_selection(memory, record, *, source_ref, version_ref, selection_path,
                             entry_path, offset, limit, source_quest_ref):
    """Keep entry paths relative to a selected root, including multi-root resources."""
    from meta_research.content_selection import ContentSelection
    from meta_research.resource_selections import content_selection_ref
    selections = [ContentSelection.from_dict(value) for value in record["selections"]
                  if value["asset_binding"]["version_ref"] == version_ref]
    if selection_path is not _UNSELECTED:
        selections = [item for item in selections if item.path == selection_path]
    if not selections:
        raise OwnerConflict("content_selection_unbound")
    if len(selections) > 1:
        if entry_path is not None:
            raise OwnerConflict("content_selection_required")
        if type(offset) is not int or offset < 0 or (
            limit is not None and (type(limit) is not int or not 1 <= limit <= 65536)
        ):
            raise OwnerConflict("research_content_page_invalid")
        list_limit = DEFAULT_LIST_PAGE_LIMIT if limit is None else min(limit, MAX_LIST_PAGE_LIMIT)
        items = []
        page_selections = selections[offset:offset + list_limit]
        for selection, description in zip(page_selections, memory.describe_selections(page_selections)):
            sel_ref = content_selection_ref(selection)
            reader = canonical_reader(
                "research_memory.content.read",
                {"source_ref": source_ref, "version_ref": version_ref, "selection_path": selection.path},
                source_quest_ref=source_quest_ref,
            )
            sel_label = selection.path or "/"
            items.append({
                **summary_head(
                    ref=sel_ref,
                    label=sel_label,
                    kind="ResourceSelection",
                    summary=f"[{description.kind}] {sel_label}",
                    reader=reader,
                ),
                "selection_ref": sel_ref,
                "selection": {"version_ref": selection.asset_binding.version_ref, "path": selection.path},
                "kind": description.kind,
                "reader": reader,
            })
        next_offset = offset + len(items) if items and offset + len(items) < len(selections) else None
        return page_envelope(
            items=items,
            total=len(selections),
            offset=offset,
            limit=list_limit,
            next_offset=next_offset,
            kind="selections",
            source_ref=source_ref,
            version_ref=version_ref,
        )
    selection = selections[0]
    page = memory.read_selection_page(
        selection.asset_binding,
        selection.path,
        entry_path=entry_path,
        offset=offset,
        limit=limit,
        source_ref=source_ref,
    )
    return {
        **page,
        "source_ref": source_ref,
        "version_ref": version_ref,
        "selection": {"version_ref": selection.asset_binding.version_ref, "path": selection.path},
        "selection_ref": content_selection_ref(selection),
        "selection_path": selection.path,
    }


def _quest(agent_runtime, context):
    scope = agent_runtime.verify_root_agent_runtime_scope(
        root_kind=context.root_kind, run_ref=context.run_ref, attempt_ref=context.attempt_ref,
        root_session_ref=context.root_session_ref, fence_ref=context.fence_ref,
        runtime_binding_hash=context.capability_binding_hash)
    if not scope.get("quest_ref"):
        raise OwnerConflict("content_quest_scope_required")
    return scope["quest_ref"]


def _reading_quest(agent_runtime, context, *, source_quest_ref=None, human_collaboration=None):
    """Page selection is context, not the limit of an authorized Companion read.

    Reuse the existing receipt-bound HC authority on each cross-Quest read.
    This function is deliberately separate from the scope used for effects.
    """
    current = _quest(agent_runtime, context)
    if source_quest_ref is None or source_quest_ref == current:
        return current
    if context.root_kind != "companion" or human_collaboration is None:
        raise OwnerConflict("content_quest_not_authorized")
    authorization = human_collaboration.query_broad_research_authorization(source_quest_ref)
    if (authorization is None or authorization.get("quest_ref") != source_quest_ref
            or authorization.get("is_current") is not True
            or authorization.get("effective_decision") != "granted"):
        raise OwnerConflict("content_quest_not_authorized")
    return source_quest_ref


def read_content(graph, memory, *, quest_ref, source_ref, version_ref=None, **arguments):
    page = _read_content(graph, memory, quest_ref=quest_ref,
                         source_ref=source_ref, version_ref=version_ref, **arguments)
    if "selection" in page:
        # A selected view must not advertise the wider parent's evidence reader
        # as though it described the content just read. Resource registration
        # supplies the exact selection_ref used by execution inputs.
        return page
    # Return the Owner's exact adoption identity once the source is read. A
    # discovery title or a work-folder path never creates this authority.
    leaf = graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest_ref, ref=source_ref)
    if leaf is not None and leaf.get("kind") in {"AssetVersion", "HumanInput", "ScientificOutcome", "LiteratureSnapshot"}:
        page["selected_evidence_binding"] = adopted_source_binding(
            graph, quest_ref=quest_ref, source_ref=source_ref, leaf=leaf)
    return page


def adopted_source_binding(graph, *, quest_ref, source_ref, leaf=None):
    """Project an existing accepting Owner identity and its accurate reader."""
    if leaf is None:
        leaf = graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest_ref, ref=source_ref)
    if leaf is None or leaf.get("kind") not in {"AssetVersion", "HumanInput", "ScientificOutcome", "LiteratureSnapshot"}:
        raise OwnerConflict("plan_evidence_source_invalid")
    kind = leaf["kind"]
    binding = (graph.verify_asset_quest_scope(source_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True).as_dict()
               if kind == "AssetVersion" else leaf)
    version_ref = leaf["content_hash"] if kind == "HumanInput" else source_ref
    return {"evidence_ref": source_ref, "source_kind": kind, "source_ref": source_ref,
            "source_binding": binding,
            "reader": canonical_reader("research_memory.content.read", {
                "source_ref": source_ref, "version_ref": version_ref})}


def _strip_page_hex_noise(page: dict[str, object]) -> dict[str, object]:
    out = dict(page)
    out.pop("content_hash", None)
    out.pop("offset_unit", None)
    return out


def _read_content(graph, memory, *, quest_ref, source_ref, version_ref=None, entry_path=None, selection_path=_UNSELECTED, offset=0, limit: int | None = None, human_collaboration=None, page_cache=None, reader_source_quest_ref=None, respect_visibility: bool = True, caller_quest_ref: str | None = None, caller_session_ref: str | None = None):
    byte_limit = DEFAULT_BYTE_PAGE_LIMIT if limit is None else limit
    if selection_path is not _UNSELECTED and not source_ref.startswith(("environment_", "dataset_", "literature_", "asset_version_")):
        raise OwnerConflict("content_selection_unbound")
    def exact_page(value, *, version_token: str | None = version_ref):
        page = context_read_page(
            value,
            path=[],
            offset=offset,
            limit=byte_limit,
            cache=page_cache,
            identity=(quest_ref, source_ref, version_token, 'canonical-json', reader_source_quest_ref),
            source_ref=source_ref,
        )
        page.pop("offset_unit", None)
        return page
    if isinstance(source_ref, str) and source_ref.startswith("target_handoff_manifest_"):
        projected = _load_target_handoff_manifest_projection(
            memory,
            quest_ref=quest_ref,
            manifest_ref=source_ref,
        )
        page = exact_page(projected, version_token=source_ref)
        page.pop("content_hash", None)
        return {
            **page,
            "source_ref": source_ref,
            **({"version_ref": version_ref} if version_ref is not None else {}),
        }
    if source_ref.startswith("target_commit_"):
        # Multi-asset TargetCommit must be pinned via version_ref (never guess).
        if version_ref is None:
            raise OwnerConflict("content_version_unbound")
        _, catalog = graph.query_plan_evidence_catalog(quest_ref=quest_ref,
            target_commit_refs=(source_ref,), current_only=False)
        binding = next((item for item in catalog if item["asset_version_ref"] == version_ref), None)
        if binding is None:
            raise OwnerConflict("content_version_unbound")
        from meta_research.target_commit_evidence import target_adoption_binding
        page = memory.read_asset_content_page(version_ref, entry_path=entry_path, offset=offset, limit=limit)
        return {**page, "source_ref": source_ref, "version_ref": version_ref,
                "selected_evidence_binding": target_adoption_binding(binding)}
    if source_ref.startswith("literature_snapshot_"):
        resolved_version = version_ref or source_ref
        if resolved_version != source_ref:
            raise OwnerConflict("content_version_unbound")
        leaf = graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest_ref, ref=source_ref)
        if leaf is None or leaf.get("kind") != "LiteratureSnapshot":
            raise OwnerConflict("content_source_unbound")
        value = memory.read_literature_content_page(source_ref, entry_path=entry_path, offset=offset, limit=byte_limit)
        return {**value,
                "source_ref": source_ref, "version_ref": resolved_version,
                "source_binding": leaf}
    if source_ref.startswith(("literature_", "literature_reference_")):
        lit = graph.query_literature(source_ref, quest_ref=quest_ref)
        if lit is None:
            raise OwnerConflict("content_source_unbound")
        if selection_path is not _UNSELECTED or (
            version_ref is not None
            and version_ref != lit.get("payload_hash")
            and any(
                isinstance(s, dict)
                and (s.get("version_ref") == version_ref or s.get("asset_binding", {}).get("version_ref") == version_ref)
                for s in (lit.get("selections") or ())
            )
        ):
            sel_list = lit.get("selections") or ()
            if not any(
                isinstance(s, dict)
                and (s.get("version_ref") == version_ref or s.get("asset_binding", {}).get("version_ref") == version_ref)
                for s in sel_list
            ):
                raise OwnerConflict("content_version_unbound")
            graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
            return _read_resource_selection(memory, lit, source_ref=source_ref, version_ref=version_ref,
                selection_path=selection_path, entry_path=entry_path, offset=offset, limit=limit,
                source_quest_ref=reader_source_quest_ref)
        if version_ref is not None and version_ref != lit.get("payload_hash") and version_ref != source_ref:
            raise OwnerConflict("content_version_unbound")
        from meta_research.resource_selections import public_selection_items
        clean_lit = {
            k: (public_selection_items(v) if k == "selections" and isinstance(v, list) else v)
            for k, v in lit.items()
            if k not in {"payload_hash", "receipt", "receipt_hash", "asset_bindings", "reading_bindings"}
        }
        return {**_strip_page_hex_noise(exact_page(clean_lit, version_token=source_ref)), "source_ref": source_ref}
    if source_ref.startswith("creation_basis_"):
        with memory._database.read_snapshot() as connection:
            visible = connection.execute(text(
                "SELECT 1 FROM rm_question_creation_bases WHERE quest_ref=:quest AND basis_ref=:basis"
            ), {"quest": quest_ref, "basis": source_ref}).first()
        if visible is None:
            raise OwnerConflict("content_source_unbound")
        resolved_version = source_ref if version_ref is None else version_ref
        if resolved_version != source_ref:
            raise OwnerConflict("content_version_unbound")
        try:
            basis = memory.creation_bases.query(source_ref)
        except OwnerConflict as error:
            if error.code == "creation_basis_hash_invalid":
                raise OwnerConflict("content_version_unbound") from error
            if error.code == "creation_basis_missing":
                raise OwnerConflict("content_source_unbound") from error
            raise
        value = {
            "understanding": memory.creation_bases.understanding_view(basis),
            "sources": memory.creation_bases.source_views(basis, source_quest_ref=reader_source_quest_ref),
            "corrections": basis["corrections"],
            "search_assessment": basis["search_assessment"],
            "literature_snapshot": memory.creation_bases.public_literature_ref(basis["literature_snapshot"]),
            "predecessor": memory.creation_bases.public_basis_ref(basis["predecessor"]),
            "applicability": memory.creation_bases.public_applicability(basis.get("applicability")),
            "inherited_literature": memory.creation_bases.public_inherited_literature(basis.get("inherited_literature", [])),
        }
        return {**_strip_page_hex_noise(exact_page(value, version_token=resolved_version)), "source_ref": source_ref, "version_ref": resolved_version}
    if human_collaboration is not None:
        if source_ref.startswith("soft_constraint_"):
            value = dict(
                human_collaboration.read_research_guidance(
                    source_ref, quest_ref=quest_ref, version_ref=version_ref
                )
            )
            from meta_research.work_materials import project_agent_guidance_materials

            is_cross_quest = bool(
                reader_source_quest_ref is not None
                and caller_quest_ref is not None
                and reader_source_quest_ref != caller_quest_ref
            ) or bool(
                reader_source_quest_ref is not None and caller_quest_ref is None
            )
            with human_collaboration._database.read() as connection:
                value = project_agent_guidance_materials(
                    connection, quest_ref, value, cross_quest=is_cross_quest
                )
            value.pop("guidance_hash", None)
            value.pop("receipt_hash", None)
            value.pop("receipt", None)
            if reader_source_quest_ref is not None and isinstance(value.get("treatments_reader"), dict):
                value["treatments_reader"] = with_reader_quest(value["treatments_reader"], reader_source_quest_ref)
            # Current status and treatment count can change without changing the
            # immutable guidance version. Do not cache that live projection by it.
            page = context_read_page(value, path=[], offset=offset, limit=byte_limit, source_ref=source_ref)
            page.pop("content_hash", None)
            page.pop("offset_unit", None)
            return {**page, "source_ref": source_ref}
        if source_ref.startswith("guidance_effect_"):
            value = dict(
                human_collaboration.read_research_guidance_treatment(
                    source_ref, quest_ref=quest_ref, version_ref=version_ref
                )
            )
            value.pop("receipt", None)
            if isinstance(value.get("binding"), dict):
                clean_binding = dict(value["binding"])
                clean_binding.pop("snapshot_hash", None)
                value["binding"] = clean_binding
            if isinstance(value.get("guide_ref"), dict):
                value["guide_ref"] = {
                    k: v for k, v in value["guide_ref"].items() if k in {"constraint_ref", "revision"}
                }
            page = context_read_page(value, path=[], offset=offset, limit=byte_limit, source_ref=source_ref)
            page.pop("content_hash", None)
            page.pop("offset_unit", None)
            return {**page, "source_ref": source_ref}
        with memory._database.read_snapshot() as c:
            response=c.execute(text("SELECT request_ref FROM hc_human_request_responses WHERE response_ref=:ref"),{"ref":source_ref}).first()
        if response is not None:
            selected = human_collaboration.query_research_help_response(
                response.request_ref,source_ref,quest_ref=quest_ref)
            value = selected["response"]
            computed_hash = canonical_hash(value)
            resolved_version = computed_hash if version_ref is None else version_ref
            if computed_hash != resolved_version:
                raise OwnerConflict("content_version_unbound")
            from meta_research.human_upload_content import (
                filter_visible_response_delivery,
                human_upload_readers,
                read_human_upload,
            )
            if entry_path is not None:
                return read_human_upload(human_collaboration, quest_ref=quest_ref,
                    source_ref=source_ref, version_ref=resolved_version, entry_path=entry_path,
                    offset=offset, limit=byte_limit, respect_visibility=respect_visibility)
            public_value = dict(value)
            if respect_visibility and isinstance(public_value.get("delivery"), dict):
                with human_collaboration._database.read() as connection:
                    filtered_delivery = filter_visible_response_delivery(
                        connection,
                        quest_ref=quest_ref,
                        response_ref=source_ref,
                        delivery=public_value["delivery"],
                    )
                if filtered_delivery is not None:
                    public_value["delivery"] = filtered_delivery
                else:
                    public_value.pop("delivery", None)
            from meta_research.human_interaction_operations import _strip_public_hex64
            clean_resp = _strip_public_hex64(public_value)
            return {**_strip_page_hex_noise(exact_page(clean_resp, version_token=resolved_version)), "source_ref": source_ref,
                    "upload_readers": human_upload_readers(human_collaboration, quest_ref=quest_ref,
                        source_ref=source_ref, version_ref=resolved_version,
                        source_quest_ref=reader_source_quest_ref,
                        respect_visibility=respect_visibility)}
        if source_ref.startswith("human_request_"):
            value = dict(human_collaboration.query_research_help_request(source_ref, quest_ref=quest_ref) or {})
            if not value:
                raise OwnerConflict("content_source_unbound")
            value.pop("request_content_hash", None)
            if reader_source_quest_ref is not None and isinstance(value.get("responses_reader"), dict):
                value["responses_reader"] = with_reader_quest(value["responses_reader"], reader_source_quest_ref)
            page = context_read_page(value, path=[], offset=offset, limit=byte_limit, source_ref=source_ref)
            page.pop("content_hash", None)
            page.pop("offset_unit", None)
            return {**page, "source_ref": source_ref}
    if source_ref.startswith(("idea_content_", "plan_content_", "reasoning_content_")):
        if source_ref.startswith("idea_content_"):
            table, method, field = ("rm_idea_outcome_contents", "query_idea_outcome_content", "outcome")
        elif source_ref.startswith("plan_content_"):
            table, method, field = ("rm_plan_documents", "query_plan_document", "plan_document")
        else:
            table, method, field = ("rm_reasoning_contents", "query_reasoning_content", "scientific_outcome")
        with memory._database.read_snapshot() as connection:
            row = connection.execute(
                text(
                    f"SELECT c.submission_ref,c.payload_hash,r.quest_ref FROM {table} c "
                    "JOIN ae_stage_run_requests r ON r.request_ref=c.request_ref "
                    "WHERE c.content_ref=:ref"
                ),
                {"ref": source_ref},
            ).first()
        if row is None or row.quest_ref != quest_ref:
            raise OwnerConflict("content_source_unbound")
        if version_ref is not None and version_ref != source_ref:
            raise OwnerConflict("content_version_unbound")
        accepted = getattr(memory, method)(row.submission_ref)
        if accepted is None or accepted.content_ref != source_ref or accepted.payload_hash != row.payload_hash:
            raise OwnerConflict("content_receipt_invalid")
        value = getattr(accepted, field)
        page = exact_page(value, version_token=source_ref)
        page.pop("content_hash", None)
        return {**page, "source_ref": source_ref}
    if (version_ref is None or source_ref == version_ref) and memory.query_asset_version(source_ref) is not None:
        resolved_version = version_ref or source_ref
        try:
            graph.verify_asset_quest_scope(resolved_version, quest_ref=quest_ref, allow_terminal_diagnostics=True)
        except OwnerConflict as scope_error:
            if (
                scope_error.code == "asset_quest_scope_invalid"
                and human_collaboration is not None
                and caller_session_ref is not None
                and hasattr(human_collaboration, "is_asset_locked_in_writing_snapshot")
                and human_collaboration.is_asset_locked_in_writing_snapshot(
                    session_ref=caller_session_ref,
                    quest_ref=quest_ref,
                    version_ref=resolved_version,
                )
            ):
                pass
            else:
                raise
        if (
            respect_visibility
            and human_collaboration is not None
            and caller_session_ref is not None
        ):
            from meta_research.companion_writing import is_linked_local_asset_hidden_in_quest

            with memory._database.read() as visibility_conn:
                if is_linked_local_asset_hidden_in_quest(
                    visibility_conn,
                    quest_ref=quest_ref,
                    version_ref=resolved_version,
                ):
                    raise OwnerConflict("content_source_unbound")
        if selection_path is not _UNSELECTED:
            binding = memory.query_asset_version(resolved_version).as_binding()
            return memory.read_selection_page(binding, selection_path,
                entry_path=entry_path, offset=offset, limit=limit)
        return memory.read_asset_content_page(resolved_version, entry_path=entry_path, offset=offset, limit=limit)
    dataset = graph.query_dataset(source_ref, quest_ref=quest_ref)
    if dataset is not None:
        if version_ref is None or version_ref not in {b["version_ref"] for b in dataset["asset_bindings"]}:
            raise OwnerConflict("content_version_unbound")
        graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
        return _read_resource_selection(memory, dataset, source_ref=source_ref, version_ref=version_ref,
            selection_path=selection_path, entry_path=entry_path, offset=offset, limit=limit,
            source_quest_ref=reader_source_quest_ref)
    environment = graph.query_environment(source_ref, quest_ref=quest_ref)
    if environment is not None:
        if version_ref is None or version_ref not in {binding["version_ref"] for binding in environment["asset_bindings"]}:
            raise OwnerConflict("content_version_unbound")
        graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
        return _read_resource_selection(memory, environment, source_ref=source_ref, version_ref=version_ref,
            selection_path=selection_path, entry_path=entry_path, offset=offset, limit=limit,
            source_quest_ref=reader_source_quest_ref)
    question = graph.query_question_history_by_ref(source_ref)
    if question is not None:
        if question.quest_ref != quest_ref:
            raise OwnerConflict("content_source_unbound")
        resolved_version = question.content_ref if version_ref is None else version_ref
        if resolved_version != question.content_ref:
            raise OwnerConflict("content_version_unbound")
        value=memory.read_question_content(question.content_ref,question.content_hash)
        return {**_strip_page_hex_noise(exact_page(value, version_token=resolved_version)),
                "source_ref":source_ref,"version_ref":resolved_version}
    with memory._database.read_snapshot() as connection:
        outcome=connection.execute(text("SELECT outcome_ref,transition_json FROM rg_reasoning_outcome_decisions WHERE (outcome_ref=:ref OR scientific_outcome_ref=:ref) AND decision='accepted'"),{"ref":source_ref}).first()
        if outcome is not None:
            import json
            transition=json.loads(outcome.transition_json)
            resolved_version = version_ref or source_ref
            if resolved_version != source_ref or transition.get("source_quest_ref") != quest_ref:
                raise OwnerConflict("content_version_unbound")
            value=graph.read_question_scientific_outcome(quest_ref=quest_ref,question_ref=transition["source_question_ref"],outcome_ref=source_ref)
            return {**_strip_page_hex_noise(exact_page(value, version_token=resolved_version)),"source_ref":source_ref,"version_ref":resolved_version}
        if version_ref is None:
            revision = None
        else:
            revision=connection.execute(text("SELECT question_ref,quest_ref FROM rm_question_literature_revisions WHERE revision_ref=:ref"),{"ref":version_ref}).first()
        if revision is not None:
            binding = (
                memory.query_question_literature_revision_ref(question_ref=revision.question_ref, revision_ref=version_ref)
                if revision.quest_ref == quest_ref
                else None
            )
            if binding is None:
                raise OwnerConflict("content_version_unbound")
            record=next((r for r in binding["records"] if r["ref"]==source_ref),None)
            if record is None:raise OwnerConflict("content_source_unbound")
            page=memory.read_literature_content_page(binding["literature_snapshot_ref"], record_ref=source_ref,
                evidence_basis_ref=record["evidence_basis_ref"], entry_path=entry_path, offset=offset, limit=byte_limit)
            paper=page.pop("paper",None) or {}
            citation_source = {
                "paper_ref": source_ref,
                "question_literature_revision_ref": version_ref,
                "literature_snapshot_ref": binding["literature_snapshot_ref"],
                "title": paper.get("title"),
                "doi": paper.get("doi"),
                "url": paper.get("url"),
                "location": {
                    "unit": page.pop("offset_unit", "utf8_bytes"),
                    "offset": offset,
                    "note": "For article sections or page numbers, use locators present in the retrieved source; do not invent them.",
                },
            }
            raw_eb_ref = record.get("evidence_basis_ref")
            if isinstance(raw_eb_ref, str) and not (len(raw_eb_ref) == 64 and all(c in "0123456789abcdef" for c in raw_eb_ref)):
                citation_source["evidence_basis_ref"] = raw_eb_ref
            return {
                **page,
                "source_ref": source_ref,
                "version_ref": version_ref,
                "evidence_basis": record["evidence_basis"],
                "citation_source": citation_source,
            }
    if re.fullmatch(r"(?:bundle_report|formal_plan)_(?:[0-9a-z]{12}|[0-9a-f]{32})", source_ref):
        raise OwnerConflict("content_source_unbound", {
            "recovery_owner": "agent",
            "field_path": ["source_ref"],
            "correction": (
                "source_ref has the form of a stage outcome identifier. "
                "For an authorized Quest, use research_graph.question_history.read and copy "
                "the exact stage reader arguments."
            ),
        })
    if version_ref is None:
        with memory._database.read_snapshot() as connection:
            commit_row = connection.execute(
                text(
                    "SELECT c.commit_ref FROM ae_stage_commits c "
                    "JOIN ae_cycles cy ON cy.cycle_ref=c.cycle_ref "
                    "WHERE c.commit_ref=:ref AND cy.quest_ref=:quest"
                ),
                {"ref": source_ref, "quest": quest_ref},
            ).first()
            if commit_row is None:
                raise OwnerConflict("content_version_unbound")
    value = read_stage_content(memory, quest_ref=quest_ref, source_ref=source_ref, version_ref=version_ref,
        reader_source_quest_ref=reader_source_quest_ref)
    if value is not None:
        return {**_strip_page_hex_noise(exact_page(value, version_token=version_ref or source_ref)), "source_ref": source_ref}
    raise OwnerConflict("content_source_unbound")


_STAGE_CONTENT = (("rm_idea_outcome_contents", "query_idea_outcome_content", "outcome"),
                  ("rm_plan_documents", "query_plan_document", "plan_document"),
                  ("rm_reasoning_contents", "query_reasoning_content", "scientific_outcome"))


def read_stage_content(memory, *, quest_ref, source_ref, version_ref, reader_source_quest_ref=None):
    from meta_research.historical_research import read_historical_stage_content
    historical = read_historical_stage_content(memory, quest_ref=quest_ref,
        source_ref=source_ref, version_ref=version_ref)
    if historical is not None:
        if reader_source_quest_ref is not None and "content_reader" in historical:
            historical["content_reader"] = with_reader_quest(historical["content_reader"], reader_source_quest_ref)
        return historical
    with memory._database.read_snapshot() as connection:
        for table, method, field in _STAGE_CONTENT:
            row=connection.execute(text(f"SELECT c.submission_ref,c.payload_hash,r.quest_ref FROM {table} c "
                "JOIN ae_stage_run_requests r ON r.request_ref=c.request_ref WHERE c.content_ref=:ref"),{"ref":source_ref}).first()
            if row is None:continue
            if row.quest_ref!=quest_ref or row.payload_hash!=version_ref:raise OwnerConflict("content_version_unbound")
            accepted=getattr(memory,method)(row.submission_ref)
            if accepted is None or accepted.content_ref!=source_ref or accepted.payload_hash!=version_ref:
                raise OwnerConflict("content_receipt_invalid")
            return getattr(accepted,field)
    return None


def discover_authorized_quests(graph, human_collaboration, *, query="", offset=0, limit=DEFAULT_LIST_PAGE_LIMIT, query_revision=None):
    """Page the existing HC authority; no assistant-owned permission records."""
    from meta_research.owners.quest_goals import query_goal_revision_in_transaction
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    parsed_q = parse_query(query)
    with graph._database.read_snapshot() as connection:
        all_rows = connection.execute(text(
            "SELECT a.quest_ref,a.authorization_ref,a.revision,a.decision,q.goal_json, "
            "o.authorization_ref AS override_ref,o.revision AS override_revision "
            "FROM hc_capability_authorizations a JOIN rg_quests q ON q.quest_ref=a.quest_ref "
            "LEFT JOIN hc_capability_authorizations o ON o.authorization_ref=(SELECT latest.authorization_ref "
            "FROM hc_capability_authorizations latest WHERE latest.authorization_kind='capability' "
            "AND latest.scope_ref='quest:' || a.quest_ref AND latest.capability='broad_research' "
            "ORDER BY latest.revision DESC LIMIT 1) "
            "WHERE a.authorization_kind='broad_research' AND a.is_current=1 "
            "AND COALESCE(o.decision,a.decision)='granted' "
            "ORDER BY a.quest_ref")).all()
        matched = []
        scored_quests = []
        for row in all_rows:
            goal_revision = query_goal_revision_in_transaction(connection, quest_ref=row.quest_ref)
            goal_doc = (
                goal_revision.get("goal")
                if isinstance(goal_revision, dict) and isinstance(goal_revision.get("goal"), dict)
                else json.loads(row.goal_json)
            )
            goal_revision_ref = (
                goal_revision.get("goal_revision_ref")
                if isinstance(goal_revision, dict)
                else None
            )
            if parsed_q.is_empty:
                matched.append((row, goal_doc, goal_revision_ref))
            else:
                fields = extract_semantic_fields(goal_doc) + [("quest_ref", str(row.quest_ref), 1)]
                score = score_semantic_fields(parsed_q, fields)
                if score is not None:
                    scored_quests.append((search_sort_key(score, str(row.quest_ref)), row, goal_doc, goal_revision_ref))
        if not parsed_q.is_empty:
            scored_quests.sort(key=lambda item: item[0])
            matched = [(r, g, grev) for _, r, g, grev in scored_quests]
        revision = bind_page({"entry": "authorized_quests", "query": query},
            [[row.quest_ref, row.authorization_ref, row.revision, row.override_ref, row.override_revision, goal_revision_ref]
             for row, _goal_doc, goal_revision_ref in matched],
            offset=offset, query_revision=query_revision)
        items = []
        for row, goal_doc, goal_revision_ref in matched[offset:offset + limit]:
            authority = human_collaboration.query_broad_research_authorization(row.quest_ref)
            if (authority is None or authority["authorization_ref"] != row.authorization_ref or not authority["is_current"]
                    or authority.get("effective_decision") != "granted"):
                raise DomainRejected(
                    "precondition.failed",
                    detail_kind="version_stale",
                    path="query_revision",
                    message=VERSION_STALE_RETRY_MESSAGE,
                    legacy_code="research_query_changed",
                )
            goal_text = str(goal_doc.get("goal", ""))
            reader = _canonical_reader("research_graph.questions.page", {"source_quest_ref": row.quest_ref})
            items.append({
                **summary_head(
                    ref=row.quest_ref,
                    label=row.quest_ref,
                    kind="Quest",
                    summary=goal_text,
                    reader=reader,
                ),
                "quest_ref": row.quest_ref,
                "goal": goal_text,
                "goal_revision_ref": goal_revision_ref,
                "reader": reader,
            })
    total = len(matched)
    next_offset = offset + len(items) if items and offset + len(items) < total else None
    return page_envelope(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        query_revision=revision,
    )


def _reader(value, source_quest_ref):
    return value if source_quest_ref is None else {**value, "source_quest_ref": source_quest_ref}


def _canonical_reader(operation_id: str, arguments: dict[str, object], source_quest_ref: str | None = None) -> dict[str, object]:
    args = dict(arguments)
    if source_quest_ref is not None:
        args["source_quest_ref"] = source_quest_ref
    return {"operation_id": operation_id, "arguments": args}


def discover_questions(graph, memory, *, quest_ref, query="", offset=0, limit=DEFAULT_LIST_PAGE_LIMIT, query_revision=None, source_quest_ref=None):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    parsed = parse_query(query)
    with graph._database.read_snapshot() as c:
        from meta_research.historical_research import (
            QUESTION_HISTORY_OPERATION_ID,
            _cross_owner_question_revision,
            _existing_tables,
            question_creation_basis_descriptor,
            search_question_seven_layers_scored,
        )
        from meta_research.owners.research_graph import (
            _latest_accepted_outcomes_by_question,
            _scientific_outcome_one_line,
        )

        tables = _existing_tables(c)
        all_meta_rows = c.execute(text(
            """SELECT l.question_ref, l.status, l.updated_at,
               COALESCE(a.accepted_at, b.accepted_at, d.accepted_at, l.updated_at) AS accepted_at
               FROM rg_question_lifecycle l
               LEFT JOIN rg_questions a ON a.question_ref = l.question_ref
               LEFT JOIN rg_manual_questions b ON b.question_ref = l.question_ref
               LEFT JOIN rg_autonomous_questions d ON d.question_ref = l.question_ref
               WHERE l.quest_ref = :quest
               ORDER BY CASE l.status WHEN 'active' THEN 0 ELSE 1 END ASC,
                        accepted_at DESC,
                        l.question_ref ASC"""
        ), {"quest": quest_ref}).all()
        hits_by_q: dict[str, list[dict[str, object]]] = {}
        rev_items: list[object] = [
            [str(r.question_ref), str(r.status), r.updated_at, r.accepted_at] for r in all_meta_rows
        ]
        if parsed.is_empty:
            total = len(all_meta_rows)
            page_rows = all_meta_rows[offset : offset + limit]
            has_more = offset + limit < total
        else:
            all_q_refs = [str(r.question_ref) for r in all_meta_rows]
            row_by_q = {str(r.question_ref): r for r in all_meta_rows}
            hits_by_q, best_sort_key_by_q = search_question_seven_layers_scored(
                c,
                quest_ref=quest_ref,
                question_refs=all_q_refs,
                query=query,
                source_quest_ref=source_quest_ref,
            )
            ranked = []
            for q_ref, hits in hits_by_q.items():
                if not hits:
                    continue
                # Time-neutral relevance sort: score DESC, top-hit level priority ASC, question_ref ASC.
                best_key = best_sort_key_by_q[q_ref][:-1]
                ranked.append((*best_key, q_ref, row_by_q[q_ref]))
            ranked.sort(key=lambda item: item[:-1])
            rev_items.append(["ranked", [item[-2] for item in ranked]])
            total = len(ranked)
            page_rows = [item[-1] for item in ranked[offset : offset + limit]]
            has_more = offset + limit < total
        revision = bind_page(
            {"entry": "questions", "quest_ref": quest_ref, "query": query},
            rev_items,
            offset=offset,
            query_revision=query_revision,
        )

        items = []
        latest_outcomes = (
            _latest_accepted_outcomes_by_question(
                c,
                quest_ref=quest_ref,
                question_refs={str(r.question_ref) for r in page_rows},
            )
            if page_rows
            else {}
        )
        for row in page_rows:
            q = graph.query_question_history_by_ref(row.question_ref)
            if q is None or q.quest_ref != quest_ref:
                raise OwnerConflict("question_source_invalid")
            body = memory.read_question_content(q.content_ref, q.content_hash)
            creation_basis = question_creation_basis_descriptor(
                graph, memory, quest_ref=quest_ref, question_ref=q.question_ref,
                source_quest_ref=source_quest_ref,
            )
            latest_row = latest_outcomes.get(q.question_ref)
            latest_outcome_one_line = None
            if latest_row is not None:
                try:
                    scientific = graph.read_question_scientific_outcome(
                        quest_ref=quest_ref,
                        question_ref=q.question_ref,
                        outcome_ref=latest_row.outcome_ref,
                    )
                    latest_outcome_one_line = _scientific_outcome_one_line(scientific, max_chars=160)
                except OwnerConflict:
                    latest_outcome_one_line = None
            title = body.get("title", q.question_ref)
            objective_summary = compact_one_line(body.get("objective", ""), max_chars=200)
            chosen_summary = latest_outcome_one_line or objective_summary
            summary_source = "reasoning" if latest_outcome_one_line else "objective"
            one_line = compact_one_line(
                f"[{row.status}] {title}",
                chosen_summary,
                max_chars=200,
            ) or str(q.question_ref)
            q_reader = _canonical_reader("research_memory.content.read", {"source_ref": q.question_ref}, source_quest_ref)
            card: dict[str, object] = {
                **summary_head(
                    ref=q.question_ref,
                    label=str(title),
                    kind="Question",
                    summary=one_line,
                    reader=q_reader,
                ),
                "question_ref": q.question_ref,
                "title": title,
                "name": title,
                "parent_question_ref": q.parent_question_ref,
                "one_line": one_line,
                "summary": chosen_summary,
                "summary_source": summary_source,
                "status": row.status,
                "latest_outcome_one_line": latest_outcome_one_line,
                "creation_basis": creation_basis,
                "reader": q_reader,
                "history_reader": _canonical_reader(
                    QUESTION_HISTORY_OPERATION_ID,
                    {"question_ref": q.question_ref, "offset": 0, "limit": DEFAULT_LIST_PAGE_LIMIT},
                    source_quest_ref,
                ),
            }
            if not parsed.is_empty:
                q_hits = hits_by_q.get(q.question_ref, [])
                card["matched_hits"] = q_hits[:3]
                card["matched_hit_count"] = len(q_hits)
                if len(q_hits) > 3:
                    single_rev_parts = _cross_owner_question_revision(
                        c, tables, quest_ref=quest_ref, question_ref=q.question_ref
                    )
                    single_qrev = bind_page(
                        {
                            "operation": "question_hits",
                            "quest_ref": quest_ref,
                            "question_ref": q.question_ref,
                            "query": query,
                        },
                        single_rev_parts,
                        offset=0,
                    )
                    card["more_hits_reader"] = _canonical_reader(
                        QUESTION_HISTORY_OPERATION_ID,
                        {
                            "question_ref": q.question_ref,
                            "section": "hits",
                            "query": query,
                            "offset": 0,
                            "limit": DEFAULT_LIST_PAGE_LIMIT,
                            "query_revision": single_qrev,
                        },
                        source_quest_ref,
                    )
            items.append(card)
    next_offset = offset + len(items) if items and has_more and offset + len(items) < total else None
    return page_envelope(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        query_revision=revision,
    )


def _normalize_literature_record_ref(record_ref: str) -> str:
    from meta_research.owners.research_literature import _canonical_paper_id
    return _canonical_paper_id(str(record_ref))


def _deepfetch_paper_for_record(snapshot: dict, record_ref: str) -> dict:
    canonical = _normalize_literature_record_ref(record_ref)
    ledger_papers = (
        (snapshot.get("papers_ledger") or {}).get("papers")
        if isinstance(snapshot.get("papers_ledger"), dict)
        else None
    )
    for paper in snapshot.get("papers") or ():
        paper_record_ref = str(paper.get("record_ref") or "").strip()
        doi = str(paper.get("doi") or "").strip().lower()
        url = str(paper.get("url") or "").strip()
        matched = (
            (paper_record_ref and _normalize_literature_record_ref(paper_record_ref) == canonical)
            or (doi and f"doi:{doi}" == canonical)
            or (url and f"url:{canonical_hash(url)[:32]}" == record_ref)
        )
        if matched:
            enriched = dict(paper)
            if not enriched.get("abstract") and isinstance(ledger_papers, dict):
                entry = ledger_papers.get(paper_record_ref or record_ref) or ledger_papers.get(record_ref)
                if isinstance(entry, dict) and isinstance(entry.get("metadata"), dict):
                    abstract = entry["metadata"].get("abstract")
                    if isinstance(abstract, str) and abstract.strip():
                        enriched["abstract"] = abstract
            return enriched
    return {}


def query_quest_literature_snapshot_cards(
    conn,
    memory,
    *,
    quest_ref: str,
    source_quest_ref: str | None = None,
    parsed_query=None,
    offset: int = 0,
    limit: int = 5,
    tables: set[str] | None = None,
) -> tuple[list[dict[str, object]], int, int | None, list[list[str]]]:
    """Single source of truth for Quest-scoped accepted LiteratureSnapshot short cards.

    Enforces the exact same verified Quest scoping rule as
    `research_graph.resolve_reasoning_historical_evidence_leaf` (either direct
    `s.quest_ref = :quest`, or `s.quest_ref IS NULL` with a receipt-verified
    `rm_question_literature_revisions` adoption for `:quest`). Uses metadata-only
    reads (`read_literature_snapshot_metadata`), skips hydration when `limit <= 0`,
    and stops early on unfiltered queries once `offset + limit + 1` verified cards
    are found.
    """
    if tables is not None and "rm_literature_snapshots" not in tables:
        return [], 0, None, []
    has_revisions = tables is None or "rm_question_literature_revisions" in tables
    if has_revisions:
        rows = conn.execute(
            text(
                "SELECT s.snapshot_ref, s.quest_ref AS snapshot_quest_ref, s.completion, "
                "       s.snapshot_hash, s.limitations_json, s.accepted_at "
                "FROM rm_literature_snapshots s "
                "WHERE s.quest_ref = :quest "
                "   OR (s.quest_ref IS NULL AND EXISTS ("
                "       SELECT 1 FROM rm_question_literature_revisions r "
                "       WHERE r.quest_ref = :quest AND r.source_snapshot_ref = s.snapshot_ref"
                "   )) "
                "ORDER BY s.accepted_at DESC, s.snapshot_ref ASC"
            ),
            {"quest": quest_ref},
        ).all()
    else:
        rows = conn.execute(
            text(
                "SELECT s.snapshot_ref, s.quest_ref AS snapshot_quest_ref, s.completion, "
                "       s.snapshot_hash, s.limitations_json, s.accepted_at "
                "FROM rm_literature_snapshots s "
                "WHERE s.quest_ref = :quest "
                "ORDER BY s.accepted_at DESC, s.snapshot_ref ASC"
            ),
            {"quest": quest_ref},
        ).all()
    revision_pairs = [[str(row.snapshot_ref), str(row.snapshot_hash)] for row in rows]
    if not rows or limit <= 0:
        return [], 0, None, revision_pairs

    read_meta = getattr(memory, "read_literature_snapshot_metadata", None) if memory is not None else None
    verify_revision = (
        getattr(memory, "query_question_literature_revision_ref", None)
        if memory is not None
        else None
    )
    unfiltered = parsed_query is None or parsed_query.is_empty
    need_count = offset + limit + 1 if unfiltered else None

    cards: list[dict[str, object]] = []
    scored_cards: list[tuple[tuple, str, dict[str, object]]] = []
    has_more_unfiltered = False

    for row in rows:
        snapshot_ref = str(row.snapshot_ref)
        snapshot_quest_ref = str(row.snapshot_quest_ref) if row.snapshot_quest_ref is not None else None

        # Verify Quest adoption receipts (matches research_graph.resolve_reasoning_historical_evidence_leaf).
        verified_question_refs: list[str] = []
        if has_revisions:
            rev_rows = conn.execute(
                text(
                    "SELECT question_ref, revision_ref FROM rm_question_literature_revisions "
                    "WHERE quest_ref = :quest AND source_snapshot_ref = :snap "
                    "ORDER BY revision_number DESC, revision_ref ASC"
                ),
                {"quest": quest_ref, "snap": snapshot_ref},
            ).all()
            for rrow in rev_rows:
                q_ref = str(rrow.question_ref)
                rev_ref = str(rrow.revision_ref)
                if callable(verify_revision):
                    try:
                        verified = verify_revision(question_ref=q_ref, revision_ref=rev_ref)
                    except (OwnerConflict, ValueError, KeyError, TypeError):
                        verified = None
                    if (
                        verified is None
                        or verified.get("literature_snapshot_ref") != snapshot_ref
                    ):
                        continue
                if q_ref not in verified_question_refs:
                    verified_question_refs.append(q_ref)

        # Initialization snapshots (`quest_ref IS NULL`) MUST have a verified adoption in this Quest.
        if snapshot_quest_ref is None and not verified_question_refs:
            continue
        if snapshot_quest_ref is not None and snapshot_quest_ref != quest_ref:
            continue

        if need_count is not None and len(cards) >= need_count - 1:
            # Verify this next snapshot is valid (metadata check) before reporting has_more.
            if callable(read_meta):
                try:
                    peek_meta = read_meta(snapshot_ref)
                except (OwnerConflict, ValueError, KeyError, TypeError):
                    continue
                if peek_meta.get("quest_ref") not in {None, quest_ref}:
                    continue
            has_more_unfiltered = True
            break

        completion = str(row.completion or "")
        paper_count = 0
        fulltext_count = 0
        summary_excerpt = ""
        limitations: list[str] = []
        paper_titles: list[str] = []
        if callable(read_meta):
            try:
                meta = read_meta(snapshot_ref)
            except (OwnerConflict, ValueError, KeyError, TypeError):
                continue
            if meta.get("quest_ref") not in {None, quest_ref}:
                continue
            if meta.get("quest_ref") is None and not verified_question_refs:
                continue
            paper_count = int(meta.get("paper_count") or 0)
            fulltext_count = int(meta.get("fulltext_count") or 0)
            completion = str(meta.get("completion") or completion)
            raw_excerpt = meta.get("summary_excerpt")
            if isinstance(raw_excerpt, str) and raw_excerpt.strip():
                summary_excerpt = compact_one_line(raw_excerpt, max_chars=200)
            limitations = [str(item) for item in (meta.get("limitations") or ()) if isinstance(item, str)]
            paper_titles = [
                str(p.get("title") or "").strip()
                for p in (meta.get("papers") or ())[:4]
                if isinstance(p, dict) and str(p.get("title") or "").strip()
            ]
        else:
            try:
                parsed_lim = json.loads(str(row.limitations_json or "[]"))
                if isinstance(parsed_lim, list):
                    limitations = [str(item) for item in parsed_lim if isinstance(item, str)]
            except (TypeError, ValueError):
                limitations = []

        if not summary_excerpt:
            fallback_parts = [
                "; ".join(paper_titles[:2]) if paper_titles else None,
                limitations[0] if limitations else None,
            ]
            summary_excerpt = compact_one_line(*fallback_parts, max_chars=180)
        one_line = compact_one_line(
            f"LiteratureSnapshot ({paper_count} papers, {fulltext_count} fulltexts, {completion})",
            summary_excerpt or None,
            max_chars=200,
        ) or snapshot_ref

        snap_reader = _canonical_reader(
            "research_memory.content.read",
            {"source_ref": snapshot_ref, "version_ref": snapshot_ref},
            source_quest_ref,
        )
        card: dict[str, object] = {
            **summary_head(
                ref=snapshot_ref,
                label=f"LiteratureSnapshot ({paper_count} papers)",
                kind="LiteratureSnapshot",
                summary=one_line,
                reader=snap_reader,
            ),
            "kind": "LiteratureSnapshot",
            "snapshot_ref": snapshot_ref,
            "completion": completion,
            "paper_count": paper_count,
            "fulltext_count": fulltext_count,
            "question_refs": verified_question_refs,
            "one_line": one_line,
            **({"summary_excerpt": summary_excerpt} if summary_excerpt else {}),
            "reader": snap_reader,
        }
        if not unfiltered:
            fields: list[tuple[str, str, int]] = [
                ("snapshot_ref", snapshot_ref, 3),
                ("kind", "LiteratureSnapshot", 2),
                ("completion", completion, 1),
            ]
            if summary_excerpt:
                fields.append(("summary_excerpt", summary_excerpt, 2))
            for idx, title in enumerate(paper_titles):
                fields.append((f"paper_title_{idx}", title, 2))
            for idx, lim in enumerate(limitations[:2]):
                fields.append((f"limitation_{idx}", lim, 1))
            match = score_semantic_fields(parsed_query, fields)
            if match is None:
                continue
            scored_cards.append((match.sort_key, snapshot_ref, card))
        else:
            cards.append(card)

    if not unfiltered:
        scored_cards.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
        all_cards = [entry[2] for entry in scored_cards]
        page_cards = all_cards[offset : offset + limit]
        next_snap_offset = offset + limit if offset + limit < len(all_cards) else None
        return page_cards, len(all_cards), next_snap_offset, revision_pairs

    page_cards = cards[offset : offset + limit]
    next_snap_offset = offset + limit if has_more_unfiltered else None
    total_reported = len(rows) if has_more_unfiltered else len(cards)
    return page_cards, total_reported, next_snap_offset, revision_pairs


_FULLTEXT_RANK = {"missing": 0, "abstract_only": 1, "obtained": 2}


def _monotonic_fulltext_status(values: list[str | None]) -> str:
    best = "missing"
    best_rank = 0
    for val in values:
        if not isinstance(val, str):
            continue
        norm = val.strip().lower()
        rank = _FULLTEXT_RANK.get(norm, 0)
        if rank > best_rank:
            best = norm
            best_rank = rank
    return best


def _extract_structured_evidence_refs(stage: str, doc: object) -> set[str]:
    """Extract only structured evidence_refs from accepted Idea / Plan / Reasoning docs (NO regex prose guessing)."""
    refs: set[str] = set()
    if not isinstance(doc, dict):
        return refs

    def _add(val: object) -> None:
        if isinstance(val, str) and val.strip():
            refs.add(val.strip())

    def _add_list(items: object) -> None:
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, str):
                    _add(entry)
                elif isinstance(entry, dict):
                    _add(entry.get("evidence_ref"))
                    _add(entry.get("ref"))

    if stage == "idea":
        for cand in doc.get("candidates") or ():
            if isinstance(cand, dict):
                _add_list(cand.get("evidence_refs"))
        no_viable = doc.get("no_viable")
        if isinstance(no_viable, dict):
            _add_list(no_viable.get("evidence_refs"))
    elif stage == "plan":
        for obl in doc.get("obligations") or ():
            if isinstance(obl, dict):
                _add_list(obl.get("evidence_uses"))
                _add_list(obl.get("selected_evidence_bindings"))
                _add_list(obl.get("evidence_refs"))
        _add_list(doc.get("selected_evidence_bindings"))
    elif stage == "reasoning":
        for finding in doc.get("key_findings") or ():
            if isinstance(finding, dict):
                _add_list(finding.get("evidence_refs"))
        _add_list(doc.get("evidence_uses"))
    return refs


def _collect_literature_groups(
    c,
    graph,
    memory,
    *,
    quest_ref: str,
    paper_id_filter: str | None = None,
    source_quest_ref: str | None = None,
) -> tuple[dict[str, dict[str, object]], list[object]]:
    """Shared Quest-scoped canonical paper aggregator used by BOTH literature.page(papers) and literature.read(paper_id)."""
    normalized_filter = None if paper_id_filter is None else _normalize_literature_record_ref(paper_id_filter)
    tables = {
        str(name)
        for name in c.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).scalars().all()
    }
    rev_parts: list[object] = []

    df_rows = []
    if "rm_question_literature_revisions" in tables:
        revisions = c.execute(
            text(
                "SELECT revision_ref, revision_number FROM rm_question_literature_revisions "
                "WHERE quest_ref = :quest ORDER BY revision_ref"
            ),
            {"quest": quest_ref},
        ).all()
        rev_parts.extend([["df", str(r.revision_ref), int(r.revision_number or 0)] for r in revisions])
        df_rows = c.execute(
            text(
                "SELECT r.revision_ref, r.question_ref, "
                "json_extract(e.value, '$.ref') AS record_ref, r.accepted_at "
                "FROM rm_question_literature_revisions r, json_each(r.records_json) e "
                "WHERE r.quest_ref = :quest "
                "AND r.revision_number = ("
                "  SELECT max(x.revision_number) FROM rm_question_literature_revisions x "
                "  WHERE x.question_ref = r.question_ref"
                ") ORDER BY r.accepted_at DESC, r.revision_ref, record_ref"
            ),
            {"quest": quest_ref},
        ).all()

    manual_reg_rows = []
    manual_ref_rows = []
    if "rg_literature_facts" in tables:
        ordinary_revisions = c.execute(
            text(
                "SELECT ref, payload_hash FROM rg_literature_facts "
                "WHERE quest_ref = :quest ORDER BY ref"
            ),
            {"quest": quest_ref},
        ).all()
        rev_parts.extend([["lit", str(r.ref), str(r.payload_hash)] for r in ordinary_revisions])
        manual_reg_rows = c.execute(
            text(
                "SELECT ref, json_extract(payload_json, '$.record_ref') AS record_ref, payload_json, accepted_at "
                "FROM rg_literature_facts "
                "WHERE quest_ref = :quest AND kind = 'register' ORDER BY accepted_at DESC, ref"
            ),
            {"quest": quest_ref},
        ).all()
        manual_ref_rows = c.execute(
            text(
                "SELECT ref, json_extract(payload_json, '$.literature_ref') AS literature_ref, "
                "payload_json, accepted_at FROM rg_literature_facts "
                "WHERE quest_ref = :quest AND kind = 'reference' ORDER BY accepted_at, ref"
            ),
            {"quest": quest_ref},
        ).all()

    from meta_research.resource_selections import content_selection_ref

    refs_by_lit: dict[str, list[object]] = {}
    for row in manual_ref_rows:
        refs_by_lit.setdefault(str(row.literature_ref or ""), []).append(row)

    revision_cache: dict[tuple[str, str], dict[str, object] | None] = {}
    snapshots_cache: dict[str, dict[str, object]] = {}
    snapshot_paper_index_cache: dict[str, dict[str, dict[str, object]]] = {}
    target_by_research_ref: dict[str, str | None] = {}

    def _get_revision(q_ref: str, rev_ref: str) -> dict[str, object] | None:
        key = (q_ref, rev_ref)
        if key not in revision_cache:
            revision_cache[key] = memory.query_question_literature_revision_ref(
                question_ref=q_ref, revision_ref=rev_ref
            )
        return revision_cache[key]

    def _get_snapshot_paper_index(snapshot_ref: str) -> dict[str, dict[str, object]]:
        cached = snapshot_paper_index_cache.get(snapshot_ref)
        if cached is not None:
            return cached
        snapshot = snapshots_cache.get(snapshot_ref)
        if snapshot is None:
            snapshot = memory.read_literature_snapshot_metadata(snapshot_ref)
            snapshots_cache[snapshot_ref] = snapshot
        ledger_papers = (
            (snapshot.get("papers_ledger") or {}).get("papers")
            if isinstance(snapshot.get("papers_ledger"), dict)
            else None
        )
        index: dict[str, dict[str, object]] = {}
        for paper in snapshot.get("papers") or ():
            if not isinstance(paper, dict):
                continue
            paper_record_ref = str(paper.get("record_ref") or "").strip()
            doi = str(paper.get("doi") or "").strip().lower()
            url = str(paper.get("url") or "").strip()
            enriched = dict(paper)
            if not enriched.get("abstract") and isinstance(ledger_papers, dict) and paper_record_ref:
                entry = ledger_papers.get(paper_record_ref)
                if isinstance(entry, dict) and isinstance(entry.get("metadata"), dict):
                    abstract = entry["metadata"].get("abstract")
                    if isinstance(abstract, str) and abstract.strip():
                        enriched["abstract"] = abstract
            if paper_record_ref:
                index.setdefault(_normalize_literature_record_ref(paper_record_ref), enriched)
                index.setdefault(paper_record_ref, enriched)
            if doi:
                index.setdefault(f"doi:{doi}", enriched)
            if url:
                index.setdefault(f"url:{canonical_hash(url)[:32]}", enriched)
        snapshot_paper_index_cache[snapshot_ref] = index
        return index

    def _lookup_snapshot_paper(snapshot_ref: str, raw_rec: str, canonical: str) -> dict[str, object]:
        index = _get_snapshot_paper_index(snapshot_ref)
        paper = index.get(canonical) or index.get(raw_rec)
        if paper is not None:
            if not paper.get("abstract"):
                snapshot = snapshots_cache.get(snapshot_ref) or {}
                ledger_papers = (
                    (snapshot.get("papers_ledger") or {}).get("papers")
                    if isinstance(snapshot.get("papers_ledger"), dict)
                    else None
                )
                if isinstance(ledger_papers, dict):
                    entry = ledger_papers.get(raw_rec)
                    if isinstance(entry, dict) and isinstance(entry.get("metadata"), dict):
                        abstract = entry["metadata"].get("abstract")
                        if isinstance(abstract, str) and abstract.strip():
                            return {**paper, "abstract": abstract}
            return paper
        return {}

    groups: dict[str, dict[str, object]] = {}
    ref_to_canonical: dict[str, str] = {}
    ref_to_fulltext_status: dict[str, str] = {}

    def _get_group(canonical: str, display_id: str) -> dict[str, object]:
        grp = groups.get(canonical)
        if grp is None:
            grp = {
                "paper_id": canonical,
                "display_paper_id": display_id or canonical,
                "title": display_id or canonical,
                "source": "",
                "fulltext_statuses": [],
                "fulltext_timeline": [],
                "question_refs": [],
                "manual_regs": [],
                "df_papers": [],
                "judgments": [],
                "selections": [],
                "notes": [],
                "max_accepted_at": 0.0,
                "search_fields": [("paper_id", canonical, 3)],
            }
            groups[canonical] = grp
        return grp

    def _add_question_ref(grp: dict[str, object], q_ref: object) -> None:
        if isinstance(q_ref, str) and q_ref.strip() and q_ref not in grp["question_refs"]:
            grp["question_refs"].append(q_ref)

    for row in df_rows:
        raw_rec = str(row.record_ref or "").strip()
        if not raw_rec:
            continue
        canonical = _normalize_literature_record_ref(raw_rec)
        if normalized_filter is not None and canonical != normalized_filter:
            continue
        grp = _get_group(canonical, raw_rec)
        ref_to_canonical[canonical] = canonical
        revision = _get_revision(str(row.question_ref), str(row.revision_ref))
        if revision is None:
            raise OwnerConflict("literature_revision_invalid")
        paper = _lookup_snapshot_paper(revision["literature_snapshot_ref"], raw_rec, canonical)
        grp["df_papers"].append((row, paper))
        acc_at = float(row.accepted_at)
        grp["max_accepted_at"] = max(float(grp["max_accepted_at"]), acc_at)
        if grp["title"] == grp["display_paper_id"] and paper.get("title"):
            grp["title"] = str(paper["title"])
        if not grp["source"] and (paper.get("doi") or paper.get("url") or paper.get("source")):
            grp["source"] = str(paper.get("doi") or paper.get("url") or paper.get("source") or "")
        ft_status = paper.get("fulltext_status")
        ft_str = ft_status if isinstance(ft_status, str) else "missing"
        if isinstance(ft_status, str):
            grp["fulltext_statuses"].append(ft_status)
        grp["fulltext_timeline"].append((acc_at, ft_str))
        _add_question_ref(grp, row.question_ref)
        grp["judgments"].append({
            "question_ref": str(row.question_ref),
            "source_kind": "deepfetch_revision",
            "fulltext_status": ft_str,
            **({"reading_status": paper["reading_status"]} if isinstance(paper.get("reading_status"), str) else {}),
            "summary": compact_one_line(paper.get("abstract") or paper.get("summary") or "", max_chars=200),
            "reader": _canonical_reader(
                "research_memory.content.read",
                {"source_ref": str(row.record_ref), "version_ref": str(row.revision_ref)},
                source_quest_ref,
            ),
        })
        grp["search_fields"].append(("paper_id", raw_rec, 3))
        grp["search_fields"].extend(extract_semantic_fields(paper))

    seen_selections_by_paper: dict[str, set[tuple[str, str | None]]] = {}
    for row in manual_reg_rows:
        reg_payload = safe_json_dict(row.payload_json)
        if not reg_payload:
            continue
        raw_rec = str(row.record_ref or reg_payload.get("record_ref") or "").strip()
        if not raw_rec:
            continue
        canonical = _normalize_literature_record_ref(raw_rec)
        if normalized_filter is not None and canonical != normalized_filter:
            continue
        reg_ref = str(row.ref)
        reg_ft = str(reg_payload.get("fulltext_status") or "missing")
        grp = _get_group(canonical, raw_rec)
        ref_to_canonical[reg_ref.casefold()] = canonical
        ref_to_fulltext_status[reg_ref.casefold()] = reg_ft
        reg_record = {**reg_payload, "ref": reg_ref, "kind": "register", "accepted_at": float(row.accepted_at)}
        grp["manual_regs"].append(reg_record)
        acc_at = float(row.accepted_at)
        grp["max_accepted_at"] = max(float(grp["max_accepted_at"]), acc_at)
        if reg_payload.get("title"):
            grp["title"] = str(reg_payload["title"])
        if reg_payload.get("source"):
            grp["source"] = str(reg_payload["source"])[:1200]
        grp["fulltext_statuses"].append(reg_ft)
        grp["fulltext_timeline"].append((acc_at, reg_ft))
        grp["search_fields"].extend(extract_semantic_fields(reg_payload))
        grp["search_fields"].append(("literature_ref", reg_ref, 1))

        s_set = seen_selections_by_paper.setdefault(canonical, set())
        sels = reg_payload.get("selections") or (
            {"asset_binding": b, "path": None} for b in (reg_payload.get("asset_bindings") or ())
        )
        for sel in sels:
            if not isinstance(sel, dict):
                continue
            vref = sel.get("version_ref") or (sel.get("asset_binding") or {}).get("version_ref")
            if not isinstance(vref, str) or not vref:
                continue
            norm_entry = sel.get("path")
            if isinstance(norm_entry, str):
                norm_entry = norm_entry.strip().lstrip("/") or None
            skey = (vref, norm_entry)
            if skey in s_set:
                continue
            s_set.add(skey)
            if isinstance(sel.get("asset_binding"), dict):
                try:
                    sel_ref = content_selection_ref(sel)
                except Exception:
                    sel_ref = sel.get("selection_ref") or vref
            else:
                sel_ref = sel.get("selection_ref") or vref
            r_args: dict[str, object] = {"source_ref": reg_ref if norm_entry else vref, "version_ref": vref}
            if norm_entry:
                r_args["selection_path"] = norm_entry
            grp["selections"].append({
                "selection_ref": sel_ref,
                "version_ref": vref,
                "path": norm_entry,
                "reader": _canonical_reader("research_memory.content.read", r_args, source_quest_ref),
            })

        for ref_row in refs_by_lit.get(reg_ref, ()):
            usage = safe_json_dict(ref_row.payload_json)
            if not usage:
                continue
            ref_id = str(ref_row.ref)
            ref_to_canonical[ref_id.casefold()] = canonical
            ref_to_fulltext_status[ref_id.casefold()] = reg_ft
            _add_question_ref(grp, usage.get("question_ref"))
            grp["search_fields"].extend(extract_semantic_fields(usage))
            raw_note_sels = usage.get("selections") or usage.get("reading_bindings") or ()
            for ns in raw_note_sels:
                if not isinstance(ns, dict):
                    continue
                nvref = ns.get("version_ref") or (ns.get("asset_binding") or {}).get("version_ref")
                if not isinstance(nvref, str) or not nvref:
                    continue
                npath = ns.get("path")
                if isinstance(npath, str):
                    npath = npath.strip().lstrip("/") or None
                if npath is not None:
                    reader = _canonical_reader(
                        "research_memory.content.read",
                        {"source_ref": ref_id, "version_ref": nvref, "selection_path": npath},
                        source_quest_ref,
                    )
                    note_path: str | None = npath
                else:
                    reader = _canonical_reader(
                        "research_memory.content.read",
                        {"source_ref": nvref, "version_ref": nvref},
                        source_quest_ref,
                    )
                    res_ref = usage.get("research_ref")
                    target = None
                    if isinstance(res_ref, str) and res_ref:
                        if res_ref not in target_by_research_ref:
                            target_by_research_ref[res_ref] = graph.literature_reading_target(res_ref)
                        target = target_by_research_ref[res_ref]
                    if target is not None:
                        from meta_research.research_notes import query_target_research_notes
                        notes_meta = query_target_research_notes(memory._database, memory, target, version_ref=nvref)
                        if notes_meta and notes_meta[0]["entry_path"] is not None:
                            reader["arguments"]["entry_path"] = notes_meta[0]["entry_path"]
                    note_path = reader["arguments"].get("entry_path")
                grp["notes"].append({
                    "reference_ref": ref_id,
                    "question_ref": usage.get("question_ref"),
                    "version_ref": nvref,
                    "path": note_path,
                    "summary": compact_one_line(usage.get("reading_summary") or "", max_chars=200),
                    "reader": reader,
                })
            grp["judgments"].append({
                "reference_ref": ref_id,
                "question_ref": usage.get("question_ref"),
                "research_ref": usage.get("research_ref"),
                "source_kind": "literature_reference",
                "fulltext_status": reg_ft,
                "purpose": str(usage.get("purpose") or "")[:1200],
                "summary": compact_one_line(usage.get("reading_summary") or "", max_chars=200),
                "reader": _canonical_reader(
                    "research_memory.content.read", {"source_ref": ref_id}, source_quest_ref
                ),
            })

    # Third primary structured source: accepted stage records referencing paper_id / literature_* via structured evidence_refs.
    stage_specs = (
        ("idea", "rg_idea_outcome_decisions", "idea_content_ref", "rm_idea_outcome_contents", "outcome_json", "idea_content_ref"),
        ("plan", "rg_formal_plan_decisions", "plan_content_ref", "rm_plan_documents", "plan_document_json", "plan_content_ref"),
        ("reasoning", "rg_reasoning_outcome_decisions", "reasoning_content_ref", "rm_reasoning_contents", "scientific_outcome_json", "scientific_outcome_ref"),
    )
    for stage, d_table, c_col, m_table, doc_col, reader_col in stage_specs:
        if not ({d_table, m_table} <= tables):
            continue
        if stage == "reasoning":
            if "ae_stage_run_requests" not in tables:
                continue
            rows = c.execute(
                text(
                    "SELECT rr.question_ref, d.scientific_outcome_ref AS reader_ref, "
                    "d.decided_at, m.scientific_outcome_json AS doc_json "
                    "FROM rg_reasoning_outcome_decisions d "
                    "JOIN ae_stage_run_requests rr ON rr.request_ref = d.request_ref "
                    "JOIN rm_reasoning_contents m ON m.content_ref = d.reasoning_content_ref "
                    "WHERE rr.quest_ref = :quest AND d.decision = 'accepted'"
                ),
                {"quest": quest_ref},
            ).all()
        else:
            rows = c.execute(
                text(
                    f"SELECT d.question_ref, d.{reader_col} AS reader_ref, "
                    f"d.decided_at, m.{doc_col} AS doc_json "
                    f"FROM {d_table} d JOIN {m_table} m ON m.content_ref = d.{c_col} "
                    "WHERE d.quest_ref = :quest AND d.decision = 'accepted'"
                ),
                {"quest": quest_ref},
            ).all()
        for row in rows:
            doc = safe_json_dict(row.doc_json)
            ev_refs = _extract_structured_evidence_refs(stage, doc)
            if not ev_refs:
                continue
            matched_evs_by_paper: dict[str, list[str]] = {}
            for ev in ev_refs:
                ev_low = ev.casefold()
                if ev_low in ref_to_canonical:
                    matched_evs_by_paper.setdefault(ref_to_canonical[ev_low], []).append(ev_low)
                elif ev_low in groups:
                    matched_evs_by_paper.setdefault(ev_low, []).append(ev_low)
                else:
                    norm_ev = _normalize_literature_record_ref(ev)
                    if norm_ev in groups:
                        matched_evs_by_paper.setdefault(norm_ev, []).append(ev_low)
            decided_at = float(row.decided_at) if row.decided_at is not None else None
            for canonical, matched_evs in matched_evs_by_paper.items():
                grp = groups[canonical]
                _add_question_ref(grp, row.question_ref)
                direct_fts = [
                    ref_to_fulltext_status[ev_low]
                    for ev_low in matched_evs
                    if ev_low in ref_to_fulltext_status
                ]
                if direct_fts:
                    ft_at_judgment = _monotonic_fulltext_status(direct_fts)
                elif decided_at is not None:
                    prior_fts = [ft for ts, ft in grp["fulltext_timeline"] if ts <= decided_at]
                    ft_at_judgment = (
                        _monotonic_fulltext_status(prior_fts)
                        if prior_fts
                        else _monotonic_fulltext_status(grp["fulltext_statuses"])
                    )
                else:
                    ft_at_judgment = _monotonic_fulltext_status(grp["fulltext_statuses"])
                reader_ref = str(row.reader_ref)
                grp["judgments"].append({
                    "question_ref": str(row.question_ref),
                    "source_kind": stage,
                    "fulltext_status": ft_at_judgment,
                    "summary": summarize_structured_dict(doc, max_chars=200),
                    "reader": _canonical_reader(
                        "research_memory.content.read", {"source_ref": reader_ref}, source_quest_ref
                    ),
                })
                rev_parts.append([stage, reader_ref])

    # Finalize monotonic fulltext_status per paper without concatenating reading_status.
    for grp in groups.values():
        grp["fulltext_status"] = _monotonic_fulltext_status(grp["fulltext_statuses"])
    return groups, rev_parts


def discover_literature(
    graph,
    memory,
    *,
    quest_ref,
    query="",
    offset=0,
    limit=DEFAULT_LIST_PAGE_LIMIT,
    entry_kind: str = "papers",
    paper_id: str | None = None,
    query_revision=None,
    source_quest_ref=None,
):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    if entry_kind not in {"papers", "snapshots"}:
        raise OwnerConflict("research_library_page_invalid")
    parsed = parse_query(query)
    with memory._database.read_snapshot() as c:
        if entry_kind == "snapshots":
            snapshot_cards, snapshots_total, snapshots_next_offset, snapshot_revisions = (
                query_quest_literature_snapshot_cards(
                    c,
                    memory,
                    quest_ref=quest_ref,
                    source_quest_ref=source_quest_ref,
                    parsed_query=parsed,
                    offset=offset,
                    limit=limit,
                )
            )
            token = bind_page(
                {"entry": "literature_snapshots", "quest_ref": quest_ref, "query": query},
                snapshot_revisions,
                offset=offset,
                query_revision=query_revision,
            )
            return page_envelope(
                items=snapshot_cards,
                total=snapshots_total,
                offset=offset,
                limit=limit,
                next_offset=snapshots_next_offset,
                query_revision=token,
                entry_kind="snapshots",
            )

        groups, rev_parts = _collect_literature_groups(
            c,
            graph,
            memory,
            quest_ref=quest_ref,
            paper_id_filter=paper_id,
            source_quest_ref=source_quest_ref,
        )
        token = bind_page(
            {"entry": "literature_papers", "quest_ref": quest_ref, "query": query, "paper_id": paper_id},
            rev_parts,
            offset=offset,
            query_revision=query_revision,
        )
        ordered = sorted(groups.values(), key=lambda g: (-float(g["max_accepted_at"]), str(g["paper_id"])))
        if not parsed.is_empty:
            scored = []
            for grp in ordered:
                match = score_semantic_fields(parsed, grp["search_fields"])
                if match is not None:
                    scored.append((search_sort_key(match, str(grp["paper_id"])), grp))
            scored.sort(key=lambda pair: pair[0])
            ordered = [pair[1] for pair in scored]

        page_groups = ordered[offset : offset + limit]
        items = []
        for grp in page_groups:
            pid = str(grp["paper_id"])
            title = str(grp["title"] or pid)
            ft = str(grp["fulltext_status"])
            q_count = len(grp["question_refs"])
            j_count = len(grp["judgments"])
            main_reader = _canonical_reader(
                "research_graph.literature.read", {"paper_id": pid}, source_quest_ref
            )
            one_line = compact_one_line(title, f"[{ft}]", f"{q_count} questions, {j_count} judgments", max_chars=200)
            items.append({
                **summary_head(ref=pid, label=title, kind="Literature", summary=one_line, reader=main_reader),
                "paper_id": pid,
                "title": title,
                "source": str(grp["source"] or ""),
                "fulltext_status": ft,
                "question_count": q_count,
                "judgment_count": j_count,
                "reader": main_reader,
            })
    total = len(ordered)
    next_offset = offset + len(items) if items and offset + len(items) < total else None
    return page_envelope(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        query_revision=token,
        entry_kind="papers",
    )


def read_literature_paper(
    graph,
    memory,
    *,
    quest_ref: str,
    paper_id: str,
    section: str = "judgments",
    offset: int = 0,
    limit: int = DEFAULT_LIST_PAGE_LIMIT,
    query_revision: str | None = None,
    source_quest_ref: str | None = None,
) -> dict[str, object]:
    """Read one canonical paper_id with 3 symmetric paginated drawers: judgments | selections | notes."""
    if section not in {"judgments", "selections", "notes"}:
        raise OwnerConflict("research_library_page_invalid")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    canonical = _normalize_literature_record_ref(paper_id)
    with memory._database.read_snapshot() as c:
        groups, rev_parts = _collect_literature_groups(
            c,
            graph,
            memory,
            quest_ref=quest_ref,
            paper_id_filter=canonical,
            source_quest_ref=source_quest_ref,
        )
        grp = groups.get(canonical)
        if grp is None:
            return {"status": "not_found", "result": None}
        token = bind_page(
            {"entry": "literature_read", "quest_ref": quest_ref, "paper_id": canonical, "section": section},
            rev_parts,
            offset=offset,
            query_revision=query_revision,
        )
        drawer_items = list(grp[section])
        page_items = drawer_items[offset : offset + limit]
        next_offset = offset + len(page_items) if page_items and offset + len(page_items) < len(drawer_items) else None
        payload: dict[str, object] = {
            "status": "accepted",
            "result": {
                "paper_id": canonical,
                "title": str(grp["title"] or canonical),
                "source": str(grp["source"] or ""),
                "fulltext_status": str(grp["fulltext_status"]),
                "question_count": len(grp["question_refs"]),
                "counts": {
                    "judgments": len(grp["judgments"]),
                    "selections": len(grp["selections"]),
                    "notes": len(grp["notes"]),
                },
                "section": section,
                **page_envelope(
                    items=page_items,
                    total=len(drawer_items),
                    offset=offset,
                    limit=limit,
                    next_offset=next_offset,
                    query_revision=token,
                ),
            },
        }
        return carry_source_quest_ref(payload, source_quest_ref)


def _sanitize_mcp_content_result(result: dict[str, object]) -> dict[str, object]:
    """Strip 64-hex internal hashes from the MCP output boundary without altering internal Owner bindings."""
    from meta_research.human_interaction_operations import _strip_public_hex64
    from meta_research.resource_selections import public_selection_items

    out = {
        k: v
        for k, v in result.items()
        if not (
            k.endswith("_hash")
            or k in {"receipt", "asset_binding", "entries", "offset_unit", "materialize_limit_bytes"}
        )
    }
    sb = out.get("selected_evidence_binding")
    if isinstance(sb, dict):
        clean_sb = dict(sb)
        if isinstance(clean_sb.get("source_binding"), dict):
            clean_sb["source_binding"] = _strip_public_hex64(clean_sb["source_binding"])
        reader = clean_sb.get("reader")
        if isinstance(reader, dict) and clean_sb.get("source_kind") == "HumanInput":
            args = dict(reader.get("arguments") or {})
            args.pop("version_ref", None)
            clean_sb["reader"] = {**reader, "arguments": args}
        out["selected_evidence_binding"] = clean_sb
    if isinstance(out.get("source_binding"), dict):
        out["source_binding"] = _strip_public_hex64(out["source_binding"])
    if isinstance(out.get("selection"), dict) and isinstance(out["selection"].get("asset_binding"), dict):
        proj = public_selection_items([out["selection"]])
        if proj:
            out["selection"] = proj[0]
    if isinstance(out.get("items"), list):
        clean_items = []
        changed = False
        for item in out["items"]:
            if (
                isinstance(item, dict)
                and isinstance(item.get("selection"), dict)
                and isinstance(item["selection"].get("asset_binding"), dict)
            ):
                proj = public_selection_items([item["selection"]])
                clean_items.append({**item, "selection": proj[0]} if proj else item)
                changed = True
            else:
                clean_items.append(item)
        if changed:
            out["items"] = clean_items
    return out


def research_content_operations(*, research_graph, research_memory, agent_runtime, human_collaboration=None,
                                target_run_agent=None):
    from meta_research.asset_lifecycle_operations import asset_lifecycle_operations
    page_cache = ExactContextPages()
    initialization_materials = DeepFetchAcceptedMaterials(agent_runtime, human_collaboration, research_memory)
    def invoke(context, arguments):
        try:
            if context.phase == "creation_materials":
                if "selection_path" in arguments:
                    raise SemanticMcpError("content_selection_unbound")
                if "source_quest_ref" in arguments:
                    raise SemanticMcpError("content_quest_not_authorized")
                operation = human_collaboration._creation_material_operation(context)
                operation.authorize(context)
                work = operation.work
                source = arguments["source_ref"]
                version = arguments.get("version_ref") or source
                if work.read_basis is None or source != version:
                    raise SemanticMcpError("content_source_unbound")
                basis = research_memory.creation_bases.query(work.read_basis["basis_ref"], work.read_basis["basis_hash"])
                if not work.read_basis_historical:
                    research_memory.creation_bases.require_current(basis)
                snapshot = work.read_literature
                page_arguments = {key: value for key, value in arguments.items() if key not in {"source_ref", "version_ref"}}
                allowed_snapshots = (*work.read_inherited_literature, *((snapshot,) if snapshot is not None else ()))
                accepted_snapshot = next((item for item in allowed_snapshots if version == item["snapshot_ref"]), None)
                if accepted_snapshot is not None:
                    if research_memory.query_literature_snapshot(version).snapshot_hash != accepted_snapshot["snapshot_hash"]:
                        raise SemanticMcpError("creation_literature_unbound")
                    return _sanitize_mcp_content_result({
                        **research_memory.read_literature_content_page(version, **page_arguments),
                        "source_ref": version,
                        "version_ref": version,
                    })
                if version not in {item["binding"]["version_ref"] for item in basis["sources"] if item["binding"] is not None}:
                    raise SemanticMcpError("content_source_unbound")
                return _sanitize_mcp_content_result(research_memory.read_asset_content_page(version, **page_arguments))
            arguments = dict(arguments)
            selected_quest = arguments.pop("source_quest_ref", None)
            try:
                quest_ref = _reading_quest(agent_runtime, context,
                    source_quest_ref=selected_quest, human_collaboration=human_collaboration)
            except OwnerConflict as error:
                if error.code != "content_quest_scope_required" or context.root_kind != "deepfetch":
                    raise
                if selected_quest is not None:
                    arguments["source_quest_ref"] = selected_quest
                return _sanitize_mcp_content_result(initialization_materials.read(context, arguments))
            if context.root_kind == "deepfetch" and selected_quest is None:
                manual_page = initialization_materials.try_read_manual_material(context, arguments)
                if manual_page is not None:
                    return _sanitize_mcp_content_result(manual_page)
            caller_quest_ref = None
            if selected_quest is not None:
                try:
                    caller_quest_ref = _quest(agent_runtime, context)
                except OwnerConflict:
                    caller_quest_ref = None
            caller_session_ref = (
                context.root_session_ref
                if context.root_kind == "companion" and selected_quest is None
                else None
            )
            result = read_content(
                research_graph,
                research_memory,
                quest_ref=quest_ref,
                human_collaboration=human_collaboration,
                page_cache=page_cache,
                reader_source_quest_ref=selected_quest,
                caller_quest_ref=caller_quest_ref,
                caller_session_ref=caller_session_ref,
                **arguments,
            )
            if selected_quest is not None:
                binding = result.get("selected_evidence_binding")
                if binding is not None:
                    result["selected_evidence_binding"] = adoption_binding_with_reader_quest(binding, selected_quest)
                history_reader = result.get("lifecycle", {}).get("history_reader")
                if isinstance(history_reader, dict):
                    result["lifecycle"]["history_reader"] = with_reader_quest(history_reader, selected_quest)
                for list_key in ("items", "entries"):
                    rows = result.get(list_key)
                    if isinstance(rows, list):
                        for item in rows:
                            if isinstance(item, dict) and isinstance(item.get("reader"), dict):
                                item["reader"] = with_reader_quest(item["reader"], selected_quest)
            return _sanitize_mcp_content_result(result)
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
    operations=[SemanticOperation(semantic_operation_id="research_memory.content.read",owning_module="research_memory",
        description="Read an exact authorized source using its returned ReaderRef arguments ({"
                    "\"operation_id\": \"research_memory.content.read\", \"arguments\": {...}}). Unique immutable sources (AssetVersion, LiteratureSnapshot, Question, ScientificOutcome, idea_content_*, plan_content_*, reasoning_content_*, stage commit refs, treatment, human response/upload, creation_basis) allow omitting version_ref (Question auto-binds the latest accepted content version; idea_content_*/plan_content_*/reasoning_content_* and stage commits bind their exact immutable document without 64-hex version hashes); multi-version sources (TargetCommit, Dataset, Environment, Guidance, multi-judgment papers) require version_ref (for Dataset/Environment, version_ref identifies the bound RM asset). Companion may explicitly select source_quest_ref when current HC authority grants it. Default limit 16384 bytes (max 65536 bytes; directory list limit > 25 is clamped to 25). Directory reads list single-layer direct children (subdirectories first with recursive size, then files); reuse entry_path to drill down. Managed directory subtrees within 256 MiB and 20,000 files return a read-only access_path for local search; if access_path is null with access_path_omitted_reason='subtree_exceeds_limit', narrow entry_path (e.g. 'src'). Retained or promoted managed snapshots survive 3-cycle workspace GC and remain readable via content.read(entry_path). Single binary files are exempt from the 256 MiB directory cap and return a direct read-only access_path; unmaterialized managed plain-text single files return access_path=null; linked_local assets return custody='linked_local' with real host access_path directly and zero caching. Single-file assets accept entry_path omitted or matching the file's logical name.",
        return_description="Text and JSON sources return the canonical 8-key BytePageEnvelope ({source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}; UTF-8 byte offsets, UTF-8 char boundary safe, complete=true and next_offset=null at EOF or empty). Binary files/uploads return {source_ref, entry_path, text: null, next_offset: null, complete: true, media_type, total_bytes, access_path, hint} with a read-only in-place path and no base64. Directory pages return {source_ref, entry_path, kind: 'directory', subtree_bytes, access_path, access_path_omitted_reason?, custody?, items: [{kind: 'directory'|'file', path, size, access_path, reader}], total, offset, limit, next_offset}.",
        error_descriptions={
            "content_version_unbound": "This source requires an exact version_ref or the supplied version_ref does not match. Reopen the discovery/history ReaderRef and copy its exact arguments.",
            "content_source_unbound": "The source_ref has no readable binding here. Copy the exact ReaderRef arguments instead of substituting logical refs or unaccepted paths.",
            "content_quest_not_authorized": "The requested Quest is not currently authorized for this Companion read.",
            "content_receipt_invalid": "The stored stage source does not match its accepted receipt; do not substitute latest content.",
        },
        input_schema={"type":"object","properties":{
            "source_quest_ref":{"type":"string","minLength":1,"maxLength":256},
            "source_ref":{"type":"string","minLength":1,"maxLength":1024,
                "description":"Copy source_ref from the exact returned ReaderRef arguments."},
            "version_ref":{"type":"string","minLength":1,"maxLength":1024,
                "description":"Optional for unique immutable sources; required from ReaderRef arguments for multi-version or multi-asset sources."},
            "entry_path":{"type":"string","minLength":1,"maxLength":4096},
            "selection_path":{"type":["string","null"],"minLength":1,"maxLength":4096,
                "description":"Copy from a resource's selection reader. entry_path is relative to this selected root; null explicitly selects the whole parent."},
            "offset":{"type":"integer","minimum":0},"limit":{"type":"integer","minimum":1,"maximum":65536}},
            "required":["source_ref"],"additionalProperties":False},
        output_schema={"type":"object"},handler=invoke)]
    def discover_questions_handler(context, arguments):
        try:
            arguments = dict(arguments)
            entry_kind = arguments.pop("entry_kind", "questions")
            if entry_kind == "quests":
                _quest(agent_runtime, context)
                if context.root_kind != "companion" or human_collaboration is None or "source_quest_ref" in arguments:
                    raise OwnerConflict("content_quest_not_authorized")
                return discover_authorized_quests(research_graph, human_collaboration, **arguments)
            selected_quest = arguments.pop("source_quest_ref", None)
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=selected_quest,
                human_collaboration=human_collaboration,
            )
            return discover_questions(
                research_graph,
                research_memory,
                quest_ref=quest_ref,
                source_quest_ref=selected_quest,
                **arguments,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def discover_literature_handler(context, arguments):
        try:
            arguments = dict(arguments)
            selected_quest = arguments.pop("source_quest_ref", None)
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=selected_quest,
                human_collaboration=human_collaboration,
            )
            return discover_literature(
                research_graph,
                research_memory,
                quest_ref=quest_ref,
                source_quest_ref=selected_quest,
                **arguments,
            )
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    common_page_props = {
        "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
        "query": {
            "type": "string",
            "maxLength": 1024,
            "description": "词法关键词检索（非语义向量）。建议 2-5 核心词（支持中英混杂无空格）；精确短语或标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。",
        },
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_PAGE_LIMIT, "default": DEFAULT_LIST_PAGE_LIMIT},
        "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
    }
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_graph.questions.page",
            owning_module="research_graph",
            description=(
                "分页列出当前 Quest 已接纳的 Question 顶层卡片（默认按 active→pruned 与接纳时间排序；offset/limit 默认 20、上限 25，next_offset==null 判到底）。"
                "卡片含 summary_source ('reasoning'|'objective')；传入 query 时对 7 层已接纳内容做词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语加 \"...\"，超 32 词取前 32 词）并返回 Top 3 matched_hits 及 more_hits_reader。"
                "Companion 可传 entry_kind='quests' 发现获授权 Quest。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **common_page_props,
                    "entry_kind": {"type": "string", "enum": ["questions", "quests"]},
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=discover_questions_handler,
        )
    )
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_graph.literature.page",
            owning_module="research_graph",
            description=(
                "分页列出当前 Quest 文献（entry_kind='papers' 默认 | 'snapshots'；未转正的 Target 候选 L1 不在本页列出，须先经 candidates.promote 转正）。"
                "papers 按 canonical paper_id 聚合单调 fulltext_status (obtained>abstract_only>missing)、question_count 与 judgment_count，主 reader 永指 research_graph.literature.read(paper_id)。"
                "query 为词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语加 \"...\"，超 32 词取前 32 词）。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    **common_page_props,
                    "entry_kind": {"type": "string", "enum": ["papers", "snapshots"]},
                    "paper_id": {"type": "string", "minLength": 1, "maxLength": 1024},
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=discover_literature_handler,
        )
    )
    return (*operations, *asset_lifecycle_operations(
        research_graph, research_memory, agent_runtime, target_run_agent, human_collaboration
    ))


# ---------------------------------------------------------------------------
# r9 Ticket #09: target_handoff_manifest_* 7-key business whitelist reader
# ---------------------------------------------------------------------------

_HANDOFF_BUSINESS_WHITELIST = frozenset(
    {
        "target_ref",
        "status",
        "barrier",
        "attempted_work",
        "required_changes",
        "evidence_refs",
        "artifact_readers",
    }
)


def _strip_hex64_fields(value: object) -> object:
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for key, item in value.items():
            if isinstance(key, str) and (
                key.endswith("_hash")
                or key.endswith("_sha256")
                or key in {"handle_history", "workspace_ref", "fence_ref", "recovered_blockers", "target_run_ref", "attempt_ref"}
            ):
                continue
            if isinstance(item, str) and len(item) == 64 and all(c in "0123456789abcdef" for c in item):
                continue
            cleaned[key] = _strip_hex64_fields(item)
        return cleaned
    if isinstance(value, list):
        return [_strip_hex64_fields(item) for item in value]
    return value


def _project_target_handoff_manifest_business_view(
    *,
    target_ref: str,
    handoff: dict[str, object],
) -> dict[str, object]:
    """Project an AR TargetRunHandoff dict into the strict 7-key r9 #09 business whitelist.

    Strictly strips handle_history, workspace_ref, fence_ref, recovered_blockers,
    and all 64-hex hashes.
    """
    terminal = handoff.get("terminal") if isinstance(handoff.get("terminal"), dict) else {}
    tkind = str(terminal.get("kind") or "")
    status = "cancelled"
    barrier: dict[str, object] | None = None
    if tkind == "SemanticBarrier" or "route_dispositions" in terminal:
        status = "semantic_barrier"
        barrier = {
            "kind": "semantic_barrier",
            "origin": "agent",
            "reason": str(terminal.get("reason") or "semantic_barrier"),
        }
    elif tkind == "TechnicalBlocker" or "blocker_ref" in terminal:
        status = "technical_blocker"
        barrier = {
            "kind": "technical_blocker",
            "origin": str(terminal.get("origin") or "system"),
            "reason": str(terminal.get("reason") or "technical_blocker"),
        }
    elif tkind == "GoalWorkDisposition" or "goal_work_intent_ref" in terminal:
        status = "cancelled"
        barrier = {
            "kind": "goal_cancelled",
            "origin": "system",
            "reason": str(terminal.get("reason") or "goal_cancelled"),
        }
    elif terminal.get("barrier_kind") in {"authorization_declined", "dependency_cancelled", "goal_cancelled"}:
        status = "cancelled"
        barrier = {
            "kind": str(terminal["barrier_kind"]),
            "origin": str(terminal.get("origin") or "system"),
            "reason": str(terminal.get("reason") or terminal["barrier_kind"]),
        }
    elif tkind == "AcceptedMeasurementClosure" or "target_commit_ref" in terminal:
        status = "committed"
        barrier = None
    else:
        status = "cancelled"
        barrier = {
            "kind": str(terminal.get("barrier_kind") or "goal_cancelled"),
            "origin": str(terminal.get("origin") or "system"),
            "reason": str(terminal.get("reason") or "cancelled"),
        }

    result: dict[str, object] = {
        "target_ref": target_ref,
        "status": status,
        "barrier": barrier,
    }
    attempted_work = terminal.get("attempted_work")
    if isinstance(attempted_work, str) and attempted_work.strip():
        result["attempted_work"] = attempted_work.strip()
    required_changes = terminal.get("required_changes")
    if isinstance(required_changes, list) and required_changes:
        result["required_changes"] = [str(x) for x in required_changes if isinstance(x, str) and x]
    evidence_refs = terminal.get("evidence_refs")
    if isinstance(evidence_refs, list) and evidence_refs:
        result["evidence_refs"] = [str(x) for x in evidence_refs if isinstance(x, str) and x]
    artifact_readers = terminal.get("artifact_readers")
    if isinstance(artifact_readers, list) and artifact_readers:
        result["artifact_readers"] = _strip_hex64_fields(artifact_readers)

    return {k: v for k, v in result.items() if k in _HANDOFF_BUSINESS_WHITELIST}


def _load_target_handoff_manifest_projection(
    memory,
    *,
    quest_ref: str,
    manifest_ref: str,
) -> dict[str, object]:
    with memory._database.read_snapshot() as connection:
        row = connection.execute(
            text(
                "SELECT m.manifest_ref, m.target_ref, m.handoff_json "
                "FROM ar_target_handoff_manifests m "
                "JOIN rg_targets t ON t.target_ref = m.target_ref "
                "JOIN rg_target_graphs g ON g.graph_ref = t.graph_ref "
                "WHERE m.manifest_ref = :manifest_ref AND g.quest_ref = :quest_ref"
            ),
            {"manifest_ref": manifest_ref, "quest_ref": quest_ref},
        ).first()
    if row is None:
        raise OwnerConflict("content_source_unbound")
    try:
        handoff = json.loads(str(row.handoff_json))
    except (TypeError, ValueError) as error:
        raise OwnerConflict("content_unavailable") from error
    if not isinstance(handoff, dict):
        raise OwnerConflict("content_unavailable")
    return _project_target_handoff_manifest_business_view(
        target_ref=str(row.target_ref),
        handoff=handoff,
    )
