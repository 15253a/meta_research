"""Exact shared reading through the accepting Owners; no materialized copies."""
from __future__ import annotations

import json
import re

from sqlalchemy import text

from meta_research.context_presentation import ExactContextPages, context_read_page
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.plan_contract import adoption_binding_with_reader_quest
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    bind_page,
    canonical_reader,
    page_envelope,
    summary_head,
    with_reader_quest,
)
from meta_research.accepted_materials import DeepFetchAcceptedMaterials
from meta_research.rg_semantic_search import (
    compact_one_line,
    extract_semantic_fields,
    parse_query,
    score_semantic_fields,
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
        list_limit = DEFAULT_LIST_PAGE_LIMIT if limit is None else limit
        if type(offset) is not int or offset < 0 or type(list_limit) is not int or not 1 <= list_limit <= MAX_LIST_PAGE_LIMIT:
            raise OwnerConflict("research_content_page_invalid")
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
                "selection": selection.as_dict(),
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
            offset_unit="selection",
        )
    selection = selections[0]
    page = memory.read_selection_page(selection.asset_binding, selection.path,
                                     entry_path=entry_path, offset=offset, limit=limit)
    return {**page, "source_ref": source_ref, "version_ref": version_ref,
        "selection": selection.as_dict(), "selection_ref": content_selection_ref(selection),
        "selection_path": selection.path}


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


def _read_content(graph, memory, *, quest_ref, source_ref, version_ref=None, entry_path=None, selection_path=_UNSELECTED, offset=0, limit: int | None = None, human_collaboration=None, page_cache=None, reader_source_quest_ref=None, respect_visibility: bool = True):
    byte_limit = DEFAULT_BYTE_PAGE_LIMIT if limit is None else limit
    if selection_path is not _UNSELECTED and not source_ref.startswith(("environment_", "dataset_", "literature_", "asset_version_")):
        raise OwnerConflict("content_selection_unbound")
    def exact_page(value, *, version_token: str | None = version_ref):
        return context_read_page(
            value,
            path=[],
            offset=offset,
            limit=byte_limit,
            cache=page_cache,
            identity=(quest_ref, source_ref, version_token, 'canonical-json', reader_source_quest_ref),
            source_ref=source_ref,
        )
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
        if version_ref is None:
            raise OwnerConflict("content_version_unbound")
        lit = graph.query_literature(source_ref, quest_ref=quest_ref)
        if lit is None:
            raise OwnerConflict("content_source_unbound")
        if (
            selection_path is not _UNSELECTED
            or (
                version_ref != lit["payload_hash"]
                and any(
                    isinstance(s, dict)
                    and s.get("asset_binding", {}).get("version_ref") == version_ref
                    for s in (lit.get("selections") or ())
                )
            )
        ):
            sel_list = lit.get("selections") or ()
            if not any(
                isinstance(s, dict)
                and s.get("asset_binding", {}).get("version_ref") == version_ref
                for s in sel_list
            ):
                raise OwnerConflict("content_version_unbound")
            graph.verify_asset_quest_scope(version_ref, quest_ref=quest_ref, allow_terminal_diagnostics=True)
            return _read_resource_selection(memory, lit, source_ref=source_ref, version_ref=version_ref,
                selection_path=selection_path, entry_path=entry_path, offset=offset, limit=limit,
                source_quest_ref=reader_source_quest_ref)
        if version_ref != lit["payload_hash"]:
            raise OwnerConflict("content_version_unbound")
        return {**exact_page(lit), "source_ref": source_ref, "version_ref": version_ref}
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
        return {**exact_page(value, version_token=resolved_version), "source_ref": source_ref, "version_ref": resolved_version}
    if human_collaboration is not None:
        if source_ref.startswith("soft_constraint_"):
            value = dict(
                human_collaboration.read_research_guidance(
                    source_ref, quest_ref=quest_ref, version_ref=version_ref
                )
            )
            from meta_research.work_materials import project_agent_guidance_materials

            with human_collaboration._database.read() as connection:
                value = project_agent_guidance_materials(connection, quest_ref, value)
            value.pop("guidance_hash", None)
            value.pop("receipt_hash", None)
            value.pop("receipt", None)
            if reader_source_quest_ref is not None and isinstance(value.get("treatments_reader"), dict):
                value["treatments_reader"] = with_reader_quest(value["treatments_reader"], reader_source_quest_ref)
            # Current status and treatment count can change without changing the
            # immutable guidance version. Do not cache that live projection by it.
            page = context_read_page(value, path=[], offset=offset, limit=byte_limit, source_ref=source_ref)
            page.pop("content_hash", None)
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
            return {**exact_page(public_value, version_token=resolved_version),"source_ref":source_ref,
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
            return {**page, "source_ref": source_ref}
    if source_ref.startswith(("idea_content_", "plan_content_")):
        table, method, field = (
            ("rm_idea_outcome_contents", "query_idea_outcome_content", "outcome")
            if source_ref.startswith("idea_content_")
            else ("rm_plan_documents", "query_plan_document", "plan_document")
        )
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
        graph.verify_asset_quest_scope(resolved_version, quest_ref=quest_ref, allow_terminal_diagnostics=True)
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
        return {**exact_page(value, version_token=resolved_version),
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
            return {**exact_page(value, version_token=resolved_version),"source_ref":source_ref,"version_ref":resolved_version}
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
                    "unit": page.get("offset_unit", "serialized_source_character"),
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
    if isinstance(source_ref, str) and source_ref.startswith("target_handoff_manifest_"):
        return _read_target_handoff_manifest_page(
            memory,
            quest_ref=quest_ref,
            manifest_ref=source_ref,
            version_ref=version_ref,
        )
    if version_ref is None:
        with memory._database.read_snapshot() as connection:
            commit_row = connection.execute(
                text(
                    "SELECT c.receipt_hash FROM ae_stage_commits c "
                    "JOIN ae_cycles cy ON cy.cycle_ref=c.cycle_ref "
                    "WHERE c.commit_ref=:ref AND cy.quest_ref=:quest"
                ),
                {"ref": source_ref, "quest": quest_ref},
            ).first()
            if commit_row is not None:
                version_ref = str(commit_row.receipt_hash)
    if version_ref is None:
        raise OwnerConflict("content_version_unbound")
    value = read_stage_content(memory, quest_ref=quest_ref, source_ref=source_ref, version_ref=version_ref,
        reader_source_quest_ref=reader_source_quest_ref)
    if value is not None:
        return {**exact_page(value, version_token=version_ref),"source_ref":source_ref,"version_ref":version_ref}
    if re.fullmatch(r"(?:bundle_report|formal_plan)_(?:[0-9a-z]{12}|[0-9a-f]{32})", source_ref):
        raise OwnerConflict("content_source_unbound", {
            "recovery_owner": "agent",
            "field_path": ["source_ref"],
            "correction": (
                "source_ref has the form of a stage outcome identifier. "
                "For an authorized Quest, use research_graph.question_history.read and copy "
                "the stage reader's source_ref and version_ref together."
            ),
        })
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
    normalized_query = query.lower()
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
            if not normalized_query or normalized_query in json.dumps(goal_doc, ensure_ascii=False).lower():
                matched.append((row, goal_doc, goal_revision_ref))
        revision = bind_page({"entry": "authorized_quests", "query": query},
            [[row.quest_ref, row.authorization_ref, row.revision, row.override_ref, row.override_revision, goal_revision_ref]
             for row, _goal_doc, goal_revision_ref in matched],
            offset=offset, query_revision=query_revision)
        items = []
        for row, goal_doc, goal_revision_ref in matched[offset:offset + limit]:
            authority = human_collaboration.query_broad_research_authorization(row.quest_ref)
            if (authority is None or authority["authorization_ref"] != row.authorization_ref or not authority["is_current"]
                    or authority.get("effective_decision") != "granted"):
                raise OwnerConflict("research_query_changed")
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


def _compile_record_ref_pattern(rec_low: str) -> re.Pattern[str]:
    """Match a canonical record_ref with ASCII boundaries without splitting on CJK prose."""
    return re.compile(
        r"(?<![A-Za-z0-9_./:-])"
        + re.escape(rec_low)
        + r"(?![A-Za-z0-9_/\-:~%#?=&+])(?!\.[A-Za-z0-9_])"
    )


def discover_questions(graph, memory, *, quest_ref, query="", offset=0, limit=DEFAULT_LIST_PAGE_LIMIT, query_revision=None, source_quest_ref=None):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    parsed = parse_query(query)
    with graph._database.read_snapshot() as c:
        revision_rows = c.execute(text("SELECT question_ref,status,updated_at FROM rg_question_lifecycle "
            "WHERE quest_ref=:quest ORDER BY question_ref"), {"quest": quest_ref}).all()
        revision = bind_page({"entry": "questions", "quest_ref": quest_ref, "query": query},
            [list(row) for row in revision_rows], offset=offset, query_revision=query_revision)
        if parsed.is_empty:
            total = len(revision_rows)
            rows=c.execute(text("""SELECT l.question_ref,l.status FROM rg_question_lifecycle l
                WHERE l.quest_ref=:quest
                ORDER BY l.updated_at DESC,l.question_ref LIMIT :limit OFFSET :offset"""),
                {"quest":quest_ref,"limit":limit+1,"offset":offset}).all()
            page_rows = rows[:limit]
            has_more = len(rows) > limit
        else:
            all_rows = c.execute(text("""SELECT l.question_ref,l.status,
                COALESCE(ac.content_json,bc.content_json,dc.question_json) AS body_json
                FROM rg_question_lifecycle l
                LEFT JOIN rg_questions a ON a.question_ref=l.question_ref
                LEFT JOIN rg_manual_questions b ON b.question_ref=l.question_ref
                LEFT JOIN rg_autonomous_questions d ON d.question_ref=l.question_ref
                LEFT JOIN rm_formal_question_contents ac ON ac.content_ref=a.content_ref
                LEFT JOIN rm_manual_question_contents bc ON bc.content_ref=b.content_ref
                LEFT JOIN rm_autonomous_question_contents dc ON dc.content_ref=d.content_ref
                WHERE l.quest_ref=:quest ORDER BY l.question_ref"""),
                {"quest": quest_ref}).all()
            scored = []
            for row in all_rows:
                try:
                    raw_body = json.loads(row.body_json) if row.body_json else {}
                except (TypeError, ValueError):
                    raw_body = {}
                fields = extract_semantic_fields(raw_body, allow_hex64=parsed.allow_hex64)
                fields.append(("question_ref", str(row.question_ref), 1))
                match = score_semantic_fields(parsed, fields)
                if match is not None:
                    scored.append((match.sort_key, str(row.question_ref), row))
            # Time-neutral relevance ranking: score DESC, question_ref ASC
            scored.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
            total = len(scored)
            page_rows = [entry[2] for entry in scored[offset:offset + limit]]
            has_more = offset + limit < total
        items=[]
        from meta_research.owners.research_graph import (
            _latest_accepted_outcomes_by_question,
            _scientific_outcome_one_line,
        )
        from meta_research.question_relations import question_creation_basis_descriptor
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
            q=graph.query_question_history_by_ref(row.question_ref)
            if q is None or q.quest_ref!=quest_ref:raise OwnerConflict("question_source_invalid")
            body=memory.read_question_content(q.content_ref,q.content_hash)
            relation_count=c.execute(text(
                "SELECT count(*) FROM rg_question_relations WHERE quest_ref=:quest "
                "AND (left_question_ref=:question OR right_question_ref=:question)"),
                {"quest":quest_ref,"question":q.question_ref}).scalar_one()
            creation_basis=question_creation_basis_descriptor(
                graph, memory, quest_ref=quest_ref, question_ref=q.question_ref,
                source_quest_ref=source_quest_ref)
            latest_row = latest_outcomes.get(q.question_ref)
            latest_outcome_ref = None
            latest_outcome_disposition = None
            latest_outcome_one_line = None
            if latest_row is not None:
                latest_outcome_ref = latest_row.outcome_ref
                latest_outcome_disposition = latest_row.scientific_disposition
                try:
                    scientific = graph.read_question_scientific_outcome(
                        quest_ref=quest_ref,
                        question_ref=q.question_ref,
                        outcome_ref=latest_row.outcome_ref,
                    )
                    latest_outcome_disposition = scientific.get("disposition", latest_outcome_disposition)
                    latest_outcome_one_line = _scientific_outcome_one_line(
                        scientific, fallback_disposition=latest_outcome_disposition
                    )
                except OwnerConflict:
                    if latest_outcome_disposition:
                        latest_outcome_one_line = f"[{latest_outcome_disposition}]"
            title = body.get("title", q.question_ref)
            objective_summary = compact_one_line(body.get("objective", ""), max_chars=200)
            one_line = compact_one_line(
                f"[{row.status}] {title}",
                latest_outcome_one_line or objective_summary,
                max_chars=200,
            ) or str(q.question_ref)
            q_reader = _canonical_reader("research_memory.content.read", {"source_ref": q.question_ref, "version_ref": q.content_ref}, source_quest_ref)
            items.append({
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
                "summary": objective_summary,
                "status": row.status,
                "latest_outcome_ref": latest_outcome_ref,
                "latest_outcome_disposition": latest_outcome_disposition,
                "latest_outcome_one_line": latest_outcome_one_line,
                "relation_count": relation_count,
                "creation_basis": creation_basis,
                "reader": q_reader,
                "history_reader": _canonical_reader("research_graph.question_history.read", {"question_ref": q.question_ref, "offset": 0, "limit": DEFAULT_LIST_PAGE_LIMIT}, source_quest_ref),
            })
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


def discover_literature(graph, memory, *, quest_ref, query="", offset=0, limit=DEFAULT_LIST_PAGE_LIMIT, record_ref=None, query_revision=None, source_quest_ref=None, snapshot_offset=0):
    if type(snapshot_offset) is not int or snapshot_offset < 0 or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_LIST_PAGE_LIMIT:
        raise OwnerConflict("research_library_page_invalid")
    normalized_filter = None if record_ref is None else _normalize_literature_record_ref(record_ref)
    parsed = parse_query(query)
    with memory._database.read_snapshot() as c:
        revisions = c.execute(text("SELECT revision_ref,revision_number FROM rm_question_literature_revisions "
            "WHERE quest_ref=:quest ORDER BY revision_ref"), {"quest": quest_ref}).all()
        ordinary_revisions = c.execute(text("SELECT ref,payload_hash FROM rg_literature_facts WHERE quest_ref=:quest ORDER BY ref"), {"quest": quest_ref}).all()

        df_rows = c.execute(text("""
            SELECT r.revision_ref, r.question_ref,
                   json_extract(e.value,'$.ref') AS record_ref, r.accepted_at
            FROM rm_question_literature_revisions r, json_each(r.records_json) e
            WHERE r.quest_ref=:quest
              AND r.revision_number=(SELECT max(x.revision_number) FROM rm_question_literature_revisions x WHERE x.question_ref=r.question_ref)
            ORDER BY r.accepted_at DESC, r.revision_ref, record_ref"""),
            {"quest": quest_ref}).all()
        # Decouple query_revision from unrelated stage commits in at most 3 SQL queries
        # (one per _STAGE_CONTENT table, instead of O(R x S) per-record SQL scans).
        df_record_set = sorted({
            str(row.record_ref)
            for row in df_rows
            if row.record_ref
            and (normalized_filter is None or _normalize_literature_record_ref(row.record_ref) == normalized_filter)
        })
        target_records_low = [(rec, rec.casefold(), _compile_record_ref_pattern(rec.casefold())) for rec in df_record_set]
        judgment_revisions_set: set[tuple[str, str]] = set()
        stage_sources_by_rec: dict[str, list[tuple[str, str, str, str, str, str]]] = {}
        if target_records_low:
            for table, method, field in _STAGE_CONTENT:
                document_column = "plan_document_json" if table == "rm_plan_documents" else "payload_json"
                stage_rows = c.execute(text(
                    f"SELECT a.content_ref,a.payload_hash,a.submission_ref,r.question_ref,a.{document_column} AS doc_json "
                    f"FROM {table} a JOIN ae_stage_run_requests r ON r.request_ref=a.request_ref "
                    "WHERE r.quest_ref=:quest ORDER BY a.accepted_at DESC, a.content_ref"),
                    {"quest": quest_ref},
                ).all()
                for row in stage_rows:
                    doc_low = str(row.doc_json or "").casefold()
                    if not doc_low:
                        continue
                    matched_any = False
                    for rec, rec_low, rec_pattern in target_records_low:
                        if rec_low in doc_low and rec_pattern.search(doc_low):
                            matched_any = True
                            bucket = stage_sources_by_rec.setdefault(rec, [])
                            bucket.append((
                                method, field,
                                str(row.content_ref), str(row.payload_hash),
                                str(row.submission_ref), str(row.question_ref),
                            ))
                    if matched_any:
                        judgment_revisions_set.add((str(row.content_ref), str(row.payload_hash)))
        judgment_revisions = [list(pair) for pair in sorted(judgment_revisions_set)]
        snap_limit = 5 if (record_ref is None and (offset == 0 or snapshot_offset > 0)) else 0
        snapshot_cards, snapshots_total, snapshots_next_offset, snapshot_revisions = query_quest_literature_snapshot_cards(
            c,
            memory,
            quest_ref=quest_ref,
            source_quest_ref=source_quest_ref,
            parsed_query=parsed,
            offset=snapshot_offset,
            limit=snap_limit,
        )
        query_revision_token = bind_page(
            {"entry": "literature", "quest_ref": quest_ref, "query": query, "record_ref": record_ref},
            [list(row) for row in revisions] + judgment_revisions + [list(row) for row in ordinary_revisions] + snapshot_revisions,
            offset=offset or snapshot_offset,
            query_revision=query_revision,
        )

        manual_reg_rows = c.execute(text(
            "SELECT ref, payload_json, accepted_at FROM rg_literature_facts "
            "WHERE quest_ref=:quest AND kind='register' ORDER BY accepted_at DESC, ref"),
            {"quest": quest_ref}).all()
        manual_ref_rows = c.execute(text(
            "SELECT ref, json_extract(payload_json,'$.literature_ref') AS literature_ref, payload_json, accepted_at "
            "FROM rg_literature_facts WHERE quest_ref=:quest AND kind='reference' ORDER BY accepted_at, ref"),
            {"quest": quest_ref}).all()

        refs_by_lit = {}
        for row in manual_ref_rows:
            refs_by_lit.setdefault(row.literature_ref, []).append(row)

        snapshots = {}
        def get_snapshot(snapshot_ref):
            if snapshot_ref not in snapshots:
                snapshots[snapshot_ref] = memory.read_literature_snapshot_metadata(snapshot_ref)
            return snapshots[snapshot_ref]

        groups = {}
        def get_group(canonical):
            group = groups.get(canonical)
            if group is None:
                group = {"canonical": canonical, "deepfetch": [], "manual": [], "max_accepted_at": 0.0}
                groups[canonical] = group
            return group

        for row in df_rows:
            canonical = _normalize_literature_record_ref(row.record_ref)
            if normalized_filter is not None and canonical != normalized_filter:
                continue
            group = get_group(canonical)
            group["deepfetch"].append(row)
            group["max_accepted_at"] = max(group["max_accepted_at"], float(row.accepted_at))

        for row in manual_reg_rows:
            try:
                raw_payload = json.loads(row.payload_json)
            except (TypeError, ValueError):
                raw_payload = {}
            rec = raw_payload.get("record_ref") or ""
            canonical = _normalize_literature_record_ref(rec)
            if normalized_filter is not None and canonical != normalized_filter:
                continue
            group = get_group(canonical)
            group["manual"].append(row)
            group["max_accepted_at"] = max(group["max_accepted_at"], float(row.accepted_at))

        filtered = []
        scored_groups = []
        for group in sorted(groups.values(), key=lambda g: (-g["max_accepted_at"], g["canonical"])):
            df_papers = []
            for row in group["deepfetch"]:
                revision = memory.query_question_literature_revision_ref(question_ref=row.question_ref, revision_ref=row.revision_ref)
                if revision is None:
                    raise OwnerConflict("literature_revision_invalid")
                snapshot = get_snapshot(revision["literature_snapshot_ref"])
                df_papers.append((row, _deepfetch_paper_for_record(snapshot, row.record_ref)))
            group["df_papers"] = df_papers
            if not parsed.is_empty:
                fields = [("record_ref", group["canonical"], 3)]
                for reg in group["manual"]:
                    try:
                        reg_payload = json.loads(reg.payload_json)
                    except (TypeError, ValueError):
                        reg_payload = {}
                    fields.extend(extract_semantic_fields(reg_payload, allow_hex64=parsed.allow_hex64))
                    fields.append(("literature_ref", str(reg.ref), 1))
                    for ref_row in refs_by_lit.get(reg.ref, ()):
                        try:
                            ref_payload = json.loads(ref_row.payload_json)
                        except (TypeError, ValueError):
                            ref_payload = {}
                        fields.extend(extract_semantic_fields(ref_payload, allow_hex64=parsed.allow_hex64))
                for row, paper in df_papers:
                    fields.append(("record_ref", str(row.record_ref), 3))
                    fields.extend(extract_semantic_fields(paper, allow_hex64=parsed.allow_hex64))
                match = score_semantic_fields(parsed, fields)
                if match is None:
                    continue
                scored_groups.append((match.sort_key, group["canonical"], group))
            else:
                filtered.append(group)
        if not parsed.is_empty:
            # Time-neutral relevance ranking: score DESC, canonical ref ASC
            scored_groups.sort(key=lambda entry: (tuple(-x for x in entry[0]), entry[1]))
            filtered = [entry[2] for entry in scored_groups]

        items = []
        for group in filtered[offset:offset + limit]:
            judgments = []
            if group["manual"]:
                verified_regs = [graph.query_literature(row.ref, quest_ref=quest_ref) for row in group["manual"]]
                preferred = next((reg for reg in verified_regs if reg["fulltext_status"] == "obtained"), verified_regs[0])
                readers = []
                seen_selections: set[tuple[str, str | None]] = set()
                for reg in verified_regs:
                    sels = reg.get("selections") or (
                        {"asset_binding": b, "path": None} for b in reg["asset_bindings"]
                    )
                    for sel in sels:
                        vref = sel["asset_binding"]["version_ref"]
                        norm_entry = sel.get("path")
                        if isinstance(norm_entry, str):
                            norm_entry = norm_entry.strip().lstrip("/") or None
                        skey = (vref, norm_entry)
                        if skey not in seen_selections:
                            seen_selections.add(skey)
                            r_args = {"source_ref": reg["ref"] if norm_entry else vref, "version_ref": vref}
                            if norm_entry:
                                r_args["selection_path"] = norm_entry
                            readers.append(_canonical_reader("research_memory.content.read", r_args, source_quest_ref))
                for reg in verified_regs:
                    for ref_row in refs_by_lit.get(reg["ref"], ()):
                        usage = graph.query_literature(ref_row.ref, quest_ref=quest_ref)
                        j_readers = [_canonical_reader("research_memory.content.read", {"source_ref": b["version_ref"], "version_ref": b["version_ref"]}, source_quest_ref) for b in usage["reading_bindings"]]
                        target = graph.literature_reading_target(usage["research_ref"])
                        if j_readers and target is not None:
                            from meta_research.research_notes import query_target_research_notes
                            for reader in j_readers:
                                notes = query_target_research_notes(memory._database, memory, target, version_ref=reader["arguments"]["version_ref"])
                                if notes and notes[0]["entry_path"] is not None:
                                    reader["arguments"]["entry_path"] = notes[0]["entry_path"]
                        judgments.append({
                            "reference_ref": ref_row.ref,
                            "payload_hash": usage["payload_hash"],
                            "question_ref": usage["question_ref"],
                            "research_ref": usage["research_ref"],
                            "purpose": usage["purpose"][:1200],
                            "summary": compact_one_line(usage["reading_summary"], max_chars=200),
                            "reader": _canonical_reader("research_graph.literature.read", {"literature_ref": ref_row.ref}, source_quest_ref),
                            "readers": j_readers,
                        })
                item = {
                    "record_ref": preferred["record_ref"],
                    "literature_ref": preferred["ref"],
                    "literature_payload_hash": preferred["payload_hash"],
                    "name": preferred["title"],
                    "source": preferred["source"][:1200],
                    "fulltext_status": preferred["fulltext_status"],
                    "reader": _canonical_reader("research_graph.literature.read", {"literature_ref": preferred["ref"]}, source_quest_ref),
                    "readers": readers,
                    "judgments": judgments,
                }
            else:
                item = None

            if group["df_papers"]:
                primary_df, primary_paper = group["df_papers"][0]
                question_refs = list(dict.fromkeys(row.question_ref for row, _ in group["df_papers"]))
                seen_stage = set()
                df_records = list(dict.fromkeys(row.record_ref for row, _ in group["df_papers"]))
                for rec in df_records:
                    for method, field, content_ref, payload_hash, submission_ref, question_ref in stage_sources_by_rec.get(rec, ()):
                        key = (content_ref, payload_hash)
                        if key in seen_stage:
                            continue
                        seen_stage.add(key)
                        accepted = getattr(memory, method)(submission_ref)
                        if accepted is None:
                            raise OwnerConflict("literature_judgment_source_invalid")
                        value = getattr(accepted, field)
                        stage_reader_args = {"source_ref": content_ref}
                        if not content_ref.startswith(("idea_content_", "plan_content_")):
                            stage_reader_args["version_ref"] = payload_hash
                        judgments.append({
                            "question_ref": question_ref,
                            "summary": summarize_structured_dict(value, max_chars=200),
                            "reader": _canonical_reader("research_memory.content.read", stage_reader_args, source_quest_ref),
                        })
                df_abstract = compact_one_line(
                    primary_paper.get("abstract")
                    or primary_paper.get("summary")
                    or ((preferred.get("metadata") or {}).get("abstract") if item is not None else None)
                    or "",
                    max_chars=200,
                )
                df_reader = _canonical_reader("research_memory.content.read", {"source_ref": primary_df.record_ref, "version_ref": primary_df.revision_ref}, source_quest_ref)
                if item is None:
                    item = {
                        "record_ref": primary_df.record_ref,
                        "question_ref": primary_df.question_ref,
                        "question_refs": question_refs,
                        "name": primary_paper.get("title", primary_df.record_ref),
                        "summary": df_abstract,
                        "reader": df_reader,
                        "judgments": judgments,
                    }
                else:
                    item["question_ref"] = primary_df.question_ref
                    item["question_refs"] = question_refs
                    item["deepfetch_reader"] = df_reader
                    if df_abstract:
                        item["summary"] = df_abstract
            first_judgment = next((j.get("summary") or j.get("purpose") for j in item["judgments"] if j.get("summary") or j.get("purpose")), None)
            one_line = compact_one_line(
                item.get("name") or item.get("record_ref"),
                f"[{item['fulltext_status']}]" if item.get("fulltext_status") else None,
                first_judgment or item.get("summary") or item.get("source"),
                max_chars=200,
            ) or str(item.get("record_ref") or "")
            item["one_line"] = one_line
            head_ref = str(item.get("record_ref") or item.get("literature_ref") or "")
            items.append({
                **summary_head(
                    ref=head_ref,
                    label=str(item.get("name") or head_ref),
                    kind="Literature",
                    summary=one_line,
                    reader=item["reader"],
                ),
                **item,
            })
    total = len(filtered)
    next_offset = offset + len(items) if items and offset + len(items) < total else None
    return page_envelope(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        query_revision=query_revision_token,
        snapshots=snapshot_cards,
        snapshots_total=snapshots_total,
        snapshots_next_offset=snapshots_next_offset,
        offset_unit="items",
    )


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
                    return {**research_memory.read_literature_content_page(version, **page_arguments),
                        "source_ref": version, "version_ref": version}
                if version not in {item["binding"]["version_ref"] for item in basis["sources"] if item["binding"] is not None}:
                    raise SemanticMcpError("content_source_unbound")
                return research_memory.read_asset_content_page(version, **page_arguments)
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
                return initialization_materials.read(context, arguments)
            if context.root_kind == "deepfetch" and selected_quest is None:
                manual_page = initialization_materials.try_read_manual_material(context, arguments)
                if manual_page is not None:
                    return manual_page
            result = read_content(research_graph,research_memory,quest_ref=quest_ref,human_collaboration=human_collaboration,page_cache=page_cache,
                reader_source_quest_ref=selected_quest, **arguments)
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
            return result
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error
    operations=[SemanticOperation(semantic_operation_id="research_memory.content.read",owning_module="research_memory",
        description="Read an exact authorized source using its returned ReaderRef arguments ({"
                    "\"operation_id\": \"research_memory.content.read\", \"arguments\": {...}}). Unique immutable sources (AssetVersion, LiteratureSnapshot, Question, ScientificOutcome, idea_content_*, plan_content_*, treatment, human response/upload, creation_basis) allow omitting version_ref (Question auto-binds the latest accepted content version; idea_content_*/plan_content_* bind their exact immutable document without 64-hex version hashes); multi-version sources (TargetCommit, Dataset, Environment, Guidance, multi-judgment papers) require version_ref (for Dataset/Environment, version_ref identifies the bound RM asset). Companion may explicitly select source_quest_ref when current HC authority grants it. Default limit 16384 bytes (max 65536 bytes; list/dir max 25).",
        return_description="Text and JSON sources return the canonical 8-key BytePageEnvelope ({source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}; UTF-8 byte offsets, UTF-8 char boundary safe, complete=true and next_offset=null at EOF or empty). Binary files/uploads return {source_ref, entry_path, text: null, next_offset: null, complete: true, media_type, total_bytes, access_path, hint} with a read-only in-place path and no base64. Directory pages return PageEnvelope ({items, total, offset, limit, next_offset}) with {path, size, access_path, reader} entries.",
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
    for name,reader in (("research_graph.questions.page",discover_questions),("research_graph.literature.page",discover_literature)):
        def discover(context,arguments,reader=reader):
            try:
                arguments = dict(arguments)
                entry_kind = arguments.pop("entry_kind", "questions")
                if entry_kind == "quests":
                    _quest(agent_runtime, context)
                    if context.root_kind != "companion" or human_collaboration is None or "source_quest_ref" in arguments:
                        raise OwnerConflict("content_quest_not_authorized")
                    return discover_authorized_quests(research_graph, human_collaboration, **arguments)
                selected_quest = arguments.pop("source_quest_ref", None)
                quest_ref = _reading_quest(agent_runtime, context,
                    source_quest_ref=selected_quest, human_collaboration=human_collaboration)
                return reader(research_graph, research_memory, quest_ref=quest_ref,
                    source_quest_ref=selected_quest, **arguments)
            except OwnerConflict as error:raise SemanticMcpError(error.code, error.details) from error
        properties={"source_quest_ref":{"type":"string","minLength":1,"maxLength":256}, "query":{"type":"string","maxLength":1024},"offset":{"type":"integer","minimum":0},
                    "limit":{"type":"integer","minimum":1,"maximum":MAX_LIST_PAGE_LIMIT,"default":DEFAULT_LIST_PAGE_LIMIT},
                    "query_revision":{"type":"string","pattern":QUERY_REVISION_PATTERN}}
        if reader is discover_questions:properties["entry_kind"]={"type":"string","enum":["questions","quests"]}
        if reader is discover_literature:
            properties["record_ref"] = {"type": "string", "minLength": 1, "maxLength": 1024}
            properties["snapshot_offset"] = {"type": "integer", "minimum": 0}
        operations.append(SemanticOperation(semantic_operation_id=name,owning_module=name.split('.')[0],
            description="Discover accepted sources by research clues (offset/limit, default 20, max 25, next_offset == null ends, total == 0 means no match). For questions.page, Companion can first select entry_kind=quests to page current HC-authorized Quest identities. Companion may set source_quest_ref for another currently HC-authorized Quest; other roots retain the current Quest. Follow each canonical {\"operation_id\", \"arguments\"} reader. Optional query_revision (qrev_) detects source changes without binding limit; research_query_changed requires restarting at offset=0. Literature also links accepted Question-specific judgments to their exact content.",
            input_schema={"type":"object","properties":properties,"additionalProperties":False},output_schema={"type":"object"},handler=discover))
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


def _read_target_handoff_manifest_page(
    memory,
    *,
    quest_ref: str,
    manifest_ref: str,
    version_ref: str | None = None,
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
    projected = _project_target_handoff_manifest_business_view(
        target_ref=str(row.target_ref),
        handoff=handoff,
    )
    page = exact_page(projected, version_token=manifest_ref)
    page.pop("content_hash", None)
    return {
        **page,
        "source_ref": manifest_ref,
        **({"version_ref": version_ref} if version_ref is not None else {}),
    }
