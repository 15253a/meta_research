"""Unified, cursor-paginated reader for human interaction history across a Quest.

Replaces the legacy 17-parameter 5-offset human_request.read + 4 patch .page
tools in the default catalog while preserving all Owner authorization, receipt
verification, and snapshot staleness checks.
"""
from __future__ import annotations

from meta_research.context_presentation import context_read_page
from meta_research.human_research_context import (
    _request_content_hash,
    _request_summary,
    _response_summary,
)
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_content import _reading_quest
from meta_research.research_pagination import decode_page_cursor, encode_page_cursor
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

HUMAN_INTERACTION_READ_OPERATION = "human_interaction.read"
_ENTRY_KINDS = ("requests", "responses", "inputs", "guidance", "treatments", "materials")


def _human_reader(arguments: dict[str, object], source_quest_ref: str | None) -> dict[str, object]:
    payload = dict(arguments)
    if source_quest_ref is not None:
        payload["source_quest_ref"] = source_quest_ref
    return {"operation_id": HUMAN_INTERACTION_READ_OPERATION, "arguments": payload}


def _content_reader(arguments: dict[str, object], source_quest_ref: str | None) -> dict[str, object]:
    payload = dict(arguments)
    if source_quest_ref is not None:
        payload["source_quest_ref"] = source_quest_ref
    return {"operation_id": "research_memory.content.read", "arguments": payload}


def _format_response_item(
    response: dict[str, object],
    request_ref: str,
    source_quest_ref: str | None,
) -> dict[str, object]:
    summary = _response_summary(response, request_ref)
    summary["reader"] = _human_reader(
        {
            "entry_kind": "responses",
            "request_ref": request_ref,
            "response_ref": response["response_ref"],
            "version_ref": summary["response_content_hash"],
        },
        source_quest_ref,
    )
    return summary


def _format_request_item(
    request: dict[str, object],
    source_quest_ref: str | None,
) -> dict[str, object]:
    summary = _request_summary(request)
    summary["reader"] = _human_reader(
        {
            "entry_kind": "requests",
            "request_ref": request["request_ref"],
            "version_ref": summary["request_content_hash"],
        },
        source_quest_ref,
    )
    summary["responses_reader"] = _human_reader(
        {
            "entry_kind": "responses",
            "request_ref": request["request_ref"],
        },
        source_quest_ref,
    )
    latest = summary.get("latest_response")
    if isinstance(latest, dict):
        latest["reader"] = _human_reader(
            {
                "entry_kind": "responses",
                "request_ref": request["request_ref"],
                "response_ref": latest["response_ref"],
                "version_ref": latest["response_content_hash"],
            },
            source_quest_ref,
        )
    return summary


def read_human_interaction(
    agent_runtime,
    human_collaboration,
    context,
    arguments: dict[str, object],
) -> dict[str, object]:
    """Read human requests, responses, proactive inputs, formal guidance, or treatments."""
    explicit_entry_kind = "entry_kind" in arguments
    selected_quest = arguments.get("source_quest_ref")
    request_ref = arguments.get("request_ref")
    response_ref = arguments.get("response_ref")
    constraint_ref = arguments.get("constraint_ref")
    treatment_ref = arguments.get("treatment_ref")
    version_ref = arguments.get("version_ref")
    reference_ref = arguments.get("reference_ref")
    material_path = arguments.get("path")
    observation_ref = arguments.get("observation_ref")
    if not explicit_entry_kind and (
        reference_ref is not None or material_path is not None or observation_ref is not None
    ):
        entry_kind = "materials"
    else:
        entry_kind = str(arguments.get("entry_kind") or "requests")
    status_filter = arguments.get("status")
    cursor = arguments.get("cursor")
    query = str(arguments.get("query") or "")
    limit = int(arguments.get("limit", 12))
    byte_offset = int(arguments.get("offset", 0))
    byte_limit = int(arguments.get("byte_limit", 8192))

    try:
        scope = agent_runtime.verify_root_agent_runtime_scope(
            root_kind=context.root_kind,
            run_ref=context.run_ref,
            attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash,
        )
        quest_ref = scope.get("quest_ref")
        if entry_kind == "materials" and selected_quest is not None and selected_quest != quest_ref:
            raise OwnerConflict("content_quest_not_authorized")
        if selected_quest is not None:
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=selected_quest,
                human_collaboration=human_collaboration,
            )
        carry_quest = quest_ref if selected_quest is not None else None

        # Reject contradictory entry_kind + selector combinations upfront instead of silently switching modes.
        has_req_selectors = request_ref is not None or response_ref is not None
        has_guidance_selectors = constraint_ref is not None or treatment_ref is not None
        has_material_selectors = (
            reference_ref is not None or material_path is not None or observation_ref is not None
        )
        if sum((has_req_selectors, has_guidance_selectors, has_material_selectors)) > 1:
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "message": "Cannot mix request/response, guidance/treatment, and material selectors.",
                    "correction": "Supply selectors matching one entry_kind only.",
                },
            )
        if version_ref is not None and not (has_req_selectors or has_guidance_selectors):
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["version_ref"],
                    "message": "version_ref requires an exact record selector.",
                    "correction": "Omit version_ref for listings or supply the matching selector.",
                },
            )
        if status_filter is not None and entry_kind != "requests":
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["status"],
                    "message": "status filter is only valid for entry_kind=requests.",
                    "correction": "Omit status or set entry_kind=requests.",
                },
            )
        if (material_path is not None or observation_ref is not None) and reference_ref is None:
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["path" if material_path is not None else "observation_ref"],
                    "message": "path and observation_ref require reference_ref.",
                    "correction": "Pass reference_ref from entry_kind=materials.",
                },
            )
        if entry_kind != "materials" and byte_limit > 16384:
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["byte_limit"],
                    "message": "byte_limit must be <= 16384 unless entry_kind=materials.",
                    "correction": "Pass byte_limit <= 16384 or use entry_kind=materials for material files.",
                },
            )
        if explicit_entry_kind:
            contradictory = (
                (entry_kind == "inputs" and (has_req_selectors or has_guidance_selectors or has_material_selectors or version_ref is not None))
                or (entry_kind == "requests" and (response_ref is not None or has_guidance_selectors or has_material_selectors))
                or (entry_kind == "responses" and (has_guidance_selectors or has_material_selectors or (version_ref is not None and response_ref is None)))
                or (entry_kind == "guidance" and (has_req_selectors or has_material_selectors or treatment_ref is not None))
                or (entry_kind == "treatments" and (has_req_selectors or has_material_selectors))
                or (entry_kind == "materials" and (has_req_selectors or has_guidance_selectors))
            )
            if contradictory:
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "path": ["entry_kind"],
                        "message": f"Selectors do not match entry_kind={entry_kind}.",
                        "correction": "Align entry_kind with the supplied selectors or follow the returned item reader.",
                    },
                )

        # --- Exact full-record reads (byte-paginated with offset_unit="utf8_bytes") ---
        if treatment_ref is not None:
            if (
                not quest_ref
                or version_ref is None
                or request_ref is not None
                or response_ref is not None
                or cursor is not None
            ):
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "message": "Reading an exact treatment requires treatment_ref and version_ref in an authorized Quest.",
                        "correction": "Follow the item reader from entry_kind=treatments and omit request selectors or cursor.",
                    },
                )
            value = human_collaboration.read_research_guidance_treatment(
                treatment_ref,
                quest_ref=quest_ref,
                constraint_ref=constraint_ref,
                version_ref=version_ref,
            )
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            return {
                **chunk,
                "entry_kind": "treatments",
                "quest_ref": quest_ref,
                "source_ref": treatment_ref,
            }

        if constraint_ref is not None and entry_kind != "treatments":
            if (
                not quest_ref
                or version_ref is None
                or request_ref is not None
                or response_ref is not None
                or cursor is not None
            ):
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "message": "Reading exact formal guidance requires constraint_ref and version_ref in an authorized Quest.",
                        "correction": "Follow the item reader from entry_kind=guidance and omit request selectors or cursor.",
                    },
                )
            value = dict(
                human_collaboration.read_research_guidance(
                    constraint_ref,
                    quest_ref=quest_ref,
                    version_ref=version_ref,
                )
            )
            value["treatments_reader"] = _human_reader(
                {
                    "entry_kind": "treatments",
                    "constraint_ref": constraint_ref,
                    "version_ref": version_ref,
                },
                carry_quest,
            )
            from meta_research.human_upload_content import human_upload_readers

            uploads = human_upload_readers(
                human_collaboration,
                quest_ref=quest_ref,
                source_ref=constraint_ref,
                version_ref=value["guidance_hash"],
                source_quest_ref=selected_quest,
            )
            if uploads:
                value["upload_readers"] = uploads
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            return {
                **chunk,
                "entry_kind": "guidance",
                "quest_ref": quest_ref,
                "source_ref": constraint_ref,
            }

        if request_ref is not None and (response_ref is not None or entry_kind != "responses"):
            if cursor is not None or constraint_ref is not None or treatment_ref is not None:
                raise OwnerConflict(
                    "research_help_cursor_invalid",
                    {
                        "message": "Exact request/response reads cannot be combined with cursor or guidance selectors.",
                        "correction": "Omit cursor; use offset/byte_limit for the selected record's UTF-8 bytes.",
                    },
                )
            request = (
                human_collaboration.query_research_help_request(request_ref, quest_ref=quest_ref)
                if quest_ref
                else human_collaboration.query_human_request(request_ref, materialize_expiration=False)
            )
            if request is None or request.get("quest_ref") != quest_ref:
                raise OwnerConflict("research_help_request_unbound")
            if not quest_ref:
                binding = (request.get("open_effect") or {}).get("operation_binding") or {}
                if (
                    binding.get("task_ref") != context.run_ref
                    or binding.get("root_session_ref") != context.root_session_ref
                ):
                    raise OwnerConflict("research_help_request_unbound")
            if response_ref is None and version_ref is not None:
                if version_ref != _request_content_hash(request):
                    raise OwnerConflict("content_version_unbound")
            value: dict[str, object] = {
                key: request.get(key)
                for key in (
                    "request_ref",
                    "quest_ref",
                    "kind",
                    "obligation",
                    "business_purpose",
                    "target_assertion",
                    "acceptance_conditions",
                    "required_authorization",
                    "status",
                    "current",
                    "predecessor_request_ref",
                    "successor_request_ref",
                )
            }
            value["request_content_hash"] = _request_content_hash(request)
            if response_ref is None:
                if quest_ref:
                    value["response_count"] = request["response_count"]
                    value["responses_reader"] = _human_reader(
                        {"entry_kind": "responses", "request_ref": request_ref},
                        carry_quest,
                    )
                else:
                    value["responses"] = [
                        _format_response_item(resp, request_ref, carry_quest)
                        for resp in request.get("responses", [])
                    ]
                source_ref = request_ref
                resolved_kind = "requests"
            else:
                response_context = (
                    human_collaboration.query_research_help_response(
                        request_ref, response_ref, quest_ref=quest_ref
                    )
                    if quest_ref
                    else request
                )
                response = (
                    response_context["response"]
                    if quest_ref
                    else next(
                        (
                            item
                            for item in request.get("responses", [])
                            if item.get("response_ref") == response_ref
                        ),
                        None,
                    )
                )
                if response is None:
                    raise OwnerConflict("research_help_response_unbound")
                if version_ref is not None and version_ref != canonical_hash(response):
                    raise OwnerConflict("content_version_unbound")
                value["response"] = response
                value["response_content_hash"] = canonical_hash(response)
                evaluation = response_context.get("evaluation") or {}
                value["used_by_owner_evaluation"] = response_ref in evaluation.get("response_refs", [])
                value["owner_disposition"] = (response_context.get("disposition") or {}).get("decision")
                if quest_ref:
                    from meta_research.human_upload_content import human_upload_readers

                    uploads = human_upload_readers(
                        human_collaboration,
                        quest_ref=quest_ref,
                        source_ref=response_ref,
                        version_ref=value["response_content_hash"],
                        source_quest_ref=selected_quest,
                    )
                    if uploads:
                        value["upload_readers"] = uploads
                source_ref = response_ref
                resolved_kind = "responses"
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            return {
                key: item
                for key, item in {
                    **chunk,
                    "entry_kind": resolved_kind,
                    "quest_ref": quest_ref,
                    "source_ref": source_ref,
                }.items()
                if item is not None
            }

        # --- Paginated directory listings (unified opaque cursor across all 5 entry_kinds) ---
        if not isinstance(quest_ref, str) or not quest_ref:
            raise OwnerConflict("research_help_request_required")
        if response_ref is not None:
            raise OwnerConflict(
                "research_help_response_unbound",
                {
                    "message": "response_ref requires its request_ref.",
                    "correction": "Supply both request_ref and response_ref from the response reader.",
                },
            )

        decoded_cursor = None
        if cursor is not None:
            decoded_cursor = decode_page_cursor(cursor)
            if decoded_cursor.get("entry_kind") != entry_kind:
                raise OwnerConflict(
                    "research_help_cursor_invalid",
                    {
                        "path": ["cursor"],
                        "message": "Pagination cursor belongs to a different entry_kind.",
                        "correction": "Restart from the first page without cursor when switching entry_kind.",
                    },
                )
            cursor_revision = decoded_cursor.get("query_revision")
            if not isinstance(cursor_revision, str) or not cursor_revision:
                raise OwnerConflict(
                    "research_help_cursor_invalid",
                    {
                        "path": ["cursor"],
                        "message": "Pagination cursor is missing its query_revision.",
                        "correction": "Restart from the first page without cursor.",
                    },
                )

        if entry_kind == "requests":
            req_limit = limit
            inner_cursor = None if decoded_cursor is None else decoded_cursor.get("help_cursor")
            if decoded_cursor is not None and (
                not isinstance(inner_cursor, str)
                or decoded_cursor.get("status") != status_filter
            ):
                raise OwnerConflict("research_help_cursor_invalid")
            page = human_collaboration.query_research_help_page(
                quest_ref=quest_ref,
                cursor=inner_cursor,
                limit=req_limit,
                query=query,
                status=status_filter,
            )
            if decoded_cursor is not None and decoded_cursor["query_revision"] != page["query_revision"]:
                raise OwnerConflict(
                    "research_query_changed",
                    {
                        "path": ["cursor"],
                        "message": "Human request records changed while paging.",
                        "correction": "Restart from the first page without cursor.",
                    },
                )
            items = [_format_request_item(item, carry_quest) for item in page["items"]]
            next_offset_val = min(
                (int(decoded_cursor["offset"]) if decoded_cursor else 0) + req_limit,
                2**63 - 1,
            )
            next_cursor = (
                encode_page_cursor(
                    offset=next_offset_val,
                    query_revision=str(page["query_revision"]),
                    extra={
                        "entry_kind": "requests",
                        "help_cursor": page["next_cursor"],
                        **({"status": status_filter} if status_filter is not None else {}),
                    },
                )
                if page["next_cursor"] is not None
                else None
            )
            return {
                "entry_kind": "requests",
                "quest_ref": quest_ref,
                "items": items,
                "next_cursor": next_cursor,
                "query_revision": page["query_revision"],
                "result_state": page["result_state"],
                "scan_complete": page["scan_complete"],
            }

        if entry_kind == "responses":
            if request_ref is None:
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "path": ["request_ref"],
                        "message": "entry_kind=responses requires request_ref.",
                        "correction": "Supply request_ref from entry_kind=requests.",
                    },
                )
            if decoded_cursor is not None and decoded_cursor.get("request_ref") != request_ref:
                raise OwnerConflict("research_help_cursor_invalid")
            page = human_collaboration.query_research_response_page(
                quest_ref=quest_ref,
                request_ref=request_ref,
                offset=int(decoded_cursor["offset"]) if decoded_cursor else 0,
                limit=limit,
                query_revision=decoded_cursor.get("query_revision") if decoded_cursor else None,
            )
            items = [_format_response_item(resp, request_ref, carry_quest) for resp in page["items"]]
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={"entry_kind": "responses", "request_ref": request_ref},
                )
                if page["next_offset"] is not None
                else None
            )
            return {
                "entry_kind": "responses",
                "quest_ref": quest_ref,
                "request_ref": request_ref,
                "items": items,
                "next_cursor": next_cursor,
                "query_revision": page["query_revision"],
                "result_state": page["result_state"],
                "scan_complete": page["scan_complete"],
            }

        if entry_kind == "inputs":
            page = human_collaboration.query_research_inputs(
                quest_ref=quest_ref,
                query=query,
                offset=int(decoded_cursor["offset"]) if decoded_cursor else 0,
                limit=limit,
                query_revision=decoded_cursor.get("query_revision") if decoded_cursor else None,
            )
            items = [
                {
                    **item,
                    "reader": _content_reader(item["reader"], carry_quest),
                }
                for item in page["items"]
            ]
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={"entry_kind": "inputs"},
                )
                if page["next_offset"] is not None
                else None
            )
            return {
                "entry_kind": "inputs",
                "quest_ref": quest_ref,
                "items": items,
                "next_cursor": next_cursor,
                "query_revision": page["query_revision"],
                "result_state": page["result_state"],
                "scan_complete": page["scan_complete"],
            }

        if entry_kind == "guidance":
            page = human_collaboration.query_research_guidance(
                quest_ref=quest_ref,
                query=query,
                offset=int(decoded_cursor["offset"]) if decoded_cursor else 0,
                limit=limit,
                query_revision=decoded_cursor.get("query_revision") if decoded_cursor else None,
            )
            items = [
                {
                    **item,
                    "reader": _human_reader(
                        {
                            "entry_kind": "guidance",
                            "constraint_ref": item["constraint_ref"],
                            "version_ref": item["content_reader"]["version_ref"],
                        },
                        carry_quest,
                    ),
                    "content_reader": _content_reader(item["content_reader"], carry_quest),
                }
                for item in page["items"]
            ]
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={"entry_kind": "guidance"},
                )
                if page["next_offset"] is not None
                else None
            )
            return {
                "entry_kind": "guidance",
                "quest_ref": quest_ref,
                "items": items,
                "next_cursor": next_cursor,
                "query_revision": page["query_revision"],
                "result_state": page["result_state"],
                "scan_complete": page["scan_complete"],
            }

        if entry_kind == "treatments":
            if constraint_ref is None or version_ref is None:
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "path": ["constraint_ref" if constraint_ref is None else "version_ref"],
                        "message": "entry_kind=treatments requires constraint_ref and version_ref.",
                        "correction": "Follow treatments_reader from a formal guidance record.",
                    },
                )
            if decoded_cursor is not None and (
                decoded_cursor.get("constraint_ref") != constraint_ref
                or decoded_cursor.get("version_ref") != version_ref
            ):
                raise OwnerConflict("research_help_cursor_invalid")
            page = human_collaboration.query_research_guidance_treatments(
                constraint_ref,
                quest_ref=quest_ref,
                version_ref=version_ref,
                offset=int(decoded_cursor["offset"]) if decoded_cursor else 0,
                limit=limit,
                query_revision=decoded_cursor.get("query_revision") if decoded_cursor else None,
            )
            items = [
                {
                    **item,
                    "reader": _human_reader(
                        {
                            "entry_kind": "treatments",
                            "constraint_ref": constraint_ref,
                            "treatment_ref": item["treatment_ref"],
                            "version_ref": item["content_reader"]["version_ref"],
                        },
                        carry_quest,
                    ),
                    "content_reader": _content_reader(item["content_reader"], carry_quest),
                }
                for item in page["items"]
            ]
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={
                        "entry_kind": "treatments",
                        "constraint_ref": constraint_ref,
                        "version_ref": version_ref,
                    },
                )
                if page["next_offset"] is not None
                else None
            )
            return {
                "entry_kind": "treatments",
                "quest_ref": quest_ref,
                "constraint_ref": constraint_ref,
                "items": items,
                "next_cursor": next_cursor,
                "query_revision": page["query_revision"],
                "result_state": page["result_state"],
                "scan_complete": page["scan_complete"],
            }

        if entry_kind == "materials":
            if reference_ref is None:
                offset_val = int(decoded_cursor["offset"]) if decoded_cursor else 0
                page = human_collaboration.discover_work_materials(
                    context=context,
                    offset=offset_val,
                    limit=limit,
                )
                items = []
                for ref in page["references"]:
                    src = ref["source"]
                    items.append(
                        {
                            "reference_ref": ref["reference_ref"],
                            "kind": src.get("kind"),
                            "path": src.get("absolute_path"),
                            "description": ref["description"],
                            "availability": ref["availability"],
                            "read_state": ref["read_state"],
                            "reader": _human_reader(
                                {
                                    "entry_kind": "materials",
                                    "reference_ref": ref["reference_ref"],
                                },
                                None,
                            ),
                            **({"source_guidance": ref["source_guidance"]} if "source_guidance" in ref else {}),
                        }
                    )
                next_cursor = (
                    encode_page_cursor(
                        offset=int(page["next_offset"]),
                        query_revision="materials",
                        extra={"entry_kind": "materials"},
                    )
                    if page["next_offset"] is not None
                    else None
                )
                return {
                    "entry_kind": "materials",
                    "quest_ref": quest_ref,
                    "items": items,
                    "next_cursor": next_cursor,
                }
            mat_path = "" if material_path is None else str(material_path)
            mat_path_hash = canonical_hash({"path": mat_path})
            if cursor is not None:
                if (
                    decoded_cursor.get("reference_ref") != reference_ref
                    or decoded_cursor.get("path_hash") != mat_path_hash
                    or not isinstance(decoded_cursor.get("material_cursor"), str)
                ):
                    raise OwnerConflict("research_help_cursor_invalid")
                result = human_collaboration.discover_work_materials(
                    reference_ref=reference_ref,
                    path=mat_path,
                    cursor=str(decoded_cursor["material_cursor"]),
                    limit=limit,
                    context=context,
                )
                mode = "discover"
            elif (
                observation_ref is not None
                or byte_offset > 0
                or "byte_limit" in arguments
            ):
                result = human_collaboration.read_work_material(
                    reference_ref=reference_ref,
                    path=mat_path,
                    observation_ref=observation_ref,
                    offset=byte_offset,
                    max_bytes=byte_limit,
                    context=context,
                )
                mode = "read"
            else:
                try:
                    result = human_collaboration.read_work_material(
                        reference_ref=reference_ref,
                        path=mat_path,
                        offset=byte_offset,
                        max_bytes=byte_limit,
                        context=context,
                    )
                    mode = "read"
                except OwnerConflict as error:
                    if error.code != "material_file_required":
                        raise
                    result = human_collaboration.discover_work_materials(
                        reference_ref=reference_ref,
                        path=mat_path,
                        limit=limit,
                        context=context,
                    )
                    mode = "discover"
            if mode == "discover":
                entries = []
                for entry in result.get("entries", []):
                    obs = entry.get("observation")
                    entry_reader_args: dict[str, object] = {
                        "entry_kind": "materials",
                        "reference_ref": reference_ref,
                        "path": entry.get("path", ""),
                    }
                    if entry.get("kind") == "file" and isinstance(obs, dict) and isinstance(obs.get("observation_ref"), str):
                        entry_reader_args["observation_ref"] = obs["observation_ref"]
                    entries.append(
                        {
                            **entry,
                            "reader": _human_reader(entry_reader_args, None),
                        }
                    )
                next_cursor = (
                    encode_page_cursor(
                        offset=0,
                        query_revision="materials",
                        extra={
                            "entry_kind": "materials",
                            "reference_ref": reference_ref,
                            "path_hash": mat_path_hash,
                            "material_cursor": str(result["next_cursor"]),
                        },
                    )
                    if result.get("next_cursor") is not None
                    else None
                )
                return {
                    **result,
                    "entries": entries,
                    "entry_kind": "materials",
                    "quest_ref": quest_ref,
                    "source_ref": reference_ref,
                    "next_cursor": next_cursor,
                }
            return {
                **result,
                "entry_kind": "materials",
                "quest_ref": quest_ref,
                "source_ref": reference_ref,
                "offset_unit": "bytes",
            }

        raise OwnerConflict("research_help_selection_invalid")
    except (OwnerConflict, ValueError) as error:
        code = getattr(error, "code", str(error))
        details = getattr(error, "details", None)
        if code == "research_query_changed":
            details = dict(details or {})
            details["path"] = ["cursor"]
            details["correction"] = "Owner records changed; restart from the first page without cursor."
        raise SemanticMcpError(code, details) from error


def human_interaction_operations(*, agent_runtime, human_collaboration) -> tuple[SemanticOperation, ...]:
    return (
        SemanticOperation(
            semantic_operation_id=HUMAN_INTERACTION_READ_OPERATION,
            owning_module="human_collaboration",
            description=(
                "Read Quest human interaction history across requests, responses, proactive inputs, "
                "formal guidance, guidance treatments, and Quest work materials using one unified entry_kind and opaque cursor. "
                "Pass exact selectors (request_ref, response_ref, constraint_ref, treatment_ref, version_ref, reference_ref) "
                "to read full records or expand/read Quest-scoped work materials without creating a guidance read receipt. "
                "Before Quest creation (no quest_ref), only exact request_ref / response_ref reads for the caller's own HumanRequest are supported."
            ),
            return_description=(
                "Listing mode returns structured items with canonical {operation_id, arguments} readers and "
                "next_cursor (null ends the listing; pass next_cursor as cursor to continue). "
                "Exact record mode returns UTF-8 byte pages (offset_unit=utf8_bytes) with content_hash and upload_readers, "
                "or material file/directory pages."
            ),
            error_descriptions={
                "research_query_changed": "Underlying human collaboration records changed; restart without cursor.",
                "research_cursor_invalid": "Cursor is malformed or belongs to a different entry_kind; restart without cursor.",
                "research_help_selection_invalid": "Invalid combination of entry_kind and exact selectors.",
                "content_version_unbound": "version_ref does not match the exact stored record hash.",
                "content_quest_not_authorized": "Materials are strictly restricted to the current Quest.",
            },
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "entry_kind": {
                        "type": "string",
                        "enum": list(_ENTRY_KINDS),
                        "default": "requests",
                        "description": "Which human interaction view to list or read: requests, responses, inputs, guidance, treatments, or materials.",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["open", "closed"],
                        "description": "Optional status filter when entry_kind=requests.",
                    },
                    "cursor": {
                        "type": "string",
                        "maxLength": 2048,
                        "description": "Opaque continuation cursor returned in next_cursor by the previous page.",
                    },
                    "query": {
                        "type": "string",
                        "maxLength": 1024,
                        "description": "Case-insensitive search text for requests, inputs, or guidance.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "default": 12,
                        "description": "Maximum entries per page.",
                    },
                    "request_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "response_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "constraint_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "treatment_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "version_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "reference_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "path": {"type": "string", "maxLength": 4096},
                    "observation_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Byte offset when reading an exact full record or material file.",
                    },
                    "byte_limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 65536,
                        "default": 8192,
                        "description": "Byte window size when reading an exact full record or material file.",
                    },
                },
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: read_human_interaction(
                agent_runtime, human_collaboration, context, arguments
            ),
        ),
    )
