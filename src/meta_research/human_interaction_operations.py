"""Unified, cursor-paginated reader for human interaction history across a Quest.

Replaces the legacy 17-parameter 5-offset human_request.read + 4 patch .page
tools in the default catalog while preserving all Owner authorization, receipt
verification, and snapshot staleness checks.
"""
from __future__ import annotations

from meta_research.context_presentation import context_read_page
from meta_research.errors import DomainRejected
from meta_research.human_research_context import (
    _request_summary,
    _response_summary,
)
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_content import _reading_quest
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_BYTE_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
    decode_page_cursor,
    encode_page_cursor,
    page_envelope,
    summary_head,
    with_reader_quest,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

HUMAN_INTERACTION_READ_OPERATION = "human_interaction.read"
_ENTRY_KINDS = ("requests", "responses", "guidance", "treatments", "materials")


def _strip_public_hex64(value: object) -> object:
    import re

    hex64_re = re.compile(r"^(?:[A-Za-z0-9_-]+_)?[0-9a-f]{64}$")
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for key, item in value.items():
            if key in {"receipt", "receipt_hash", "payload_hash", "manifest_hash", "content_hash", "guidance_hash", "budget_revision", "snapshot_hash"} or str(key).endswith("_hash"):
                continue
            if isinstance(item, str) and hex64_re.fullmatch(item):
                continue
            cleaned[key] = _strip_public_hex64(item)
        return cleaned
    if isinstance(value, list):
        return [_strip_public_hex64(item) for item in value]
    return value


def _sanitize_public_response(human_collaboration, *, quest_ref: str | None, response: dict[str, object]) -> dict[str, object]:
    out = dict(response)
    delivery = out.get("delivery")
    if isinstance(delivery, dict):
        from meta_research.human_upload_content import filter_visible_response_delivery

        with human_collaboration._database.read() as connection:
            filtered = filter_visible_response_delivery(
                connection,
                quest_ref=quest_ref,
                response_ref=str(out.get("response_ref") or ""),
                delivery=delivery,
            )
        if filtered is not None:
            out["delivery"] = filtered
        else:
            out.pop("delivery", None)
    return _strip_public_hex64(out)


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
    revision = arguments.get("revision")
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
    query_revision = arguments.get("query_revision")
    query = str(arguments.get("query") or "")
    has_limit = "limit" in arguments
    has_offset = "offset" in arguments
    raw_offset = int(arguments.get("offset", 0))
    byte_limit = (
        int(arguments["limit"])
        if has_limit
        else int(arguments.get("byte_limit", DEFAULT_BYTE_PAGE_LIMIT))
    )
    list_limit = int(arguments["limit"]) if has_limit else DEFAULT_LIST_PAGE_LIMIT
    byte_offset = raw_offset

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
        if revision is not None and entry_kind not in {"guidance", "treatments"} and constraint_ref is None:
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["revision"],
                    "message": "revision is only valid with constraint_ref for guidance or treatments.",
                    "correction": "Pass constraint_ref with entry_kind=guidance or entry_kind=treatments.",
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
        if byte_limit < 1 or byte_limit > MAX_BYTE_PAGE_LIMIT:
            raise OwnerConflict(
                "research_help_selection_invalid",
                {
                    "path": ["limit" if has_limit else "byte_limit"],
                    "message": f"Byte limit must be between 1 and {MAX_BYTE_PAGE_LIMIT}.",
                    "correction": f"Pass limit <= {MAX_BYTE_PAGE_LIMIT}.",
                },
            )
        if explicit_entry_kind:
            contradictory = (
                (entry_kind == "requests" and (response_ref is not None or has_guidance_selectors or has_material_selectors))
                or (entry_kind == "responses" and (has_guidance_selectors or has_material_selectors))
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
                or request_ref is not None
                or response_ref is not None
                or cursor is not None
            ):
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "message": "Reading an exact treatment requires treatment_ref in an authorized Quest.",
                        "correction": "Follow the item reader from entry_kind=treatments and omit request selectors or cursor.",
                    },
                )
            value = dict(
                human_collaboration.read_research_guidance_treatment(
                    treatment_ref,
                    quest_ref=quest_ref,
                    constraint_ref=constraint_ref,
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
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            chunk.pop("content_hash", None)
            return {
                **chunk,
                "entry_kind": "treatments",
                "quest_ref": quest_ref,
                "source_ref": treatment_ref,
            }

        if constraint_ref is not None and entry_kind != "treatments":
            if (
                not quest_ref
                or request_ref is not None
                or response_ref is not None
                or cursor is not None
            ):
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "message": "Reading exact formal guidance requires constraint_ref in an authorized Quest.",
                        "correction": "Follow the item reader from entry_kind=guidance and omit request selectors or cursor.",
                    },
                )
            value = dict(
                human_collaboration.read_research_guidance(
                    constraint_ref,
                    quest_ref=quest_ref,
                    revision=revision,
                )
            )
            from meta_research.work_materials import project_agent_guidance_materials

            with human_collaboration._database.read() as connection:
                value = project_agent_guidance_materials(connection, quest_ref, value)
            value.pop("guidance_hash", None)
            value.pop("receipt_hash", None)
            value.pop("receipt", None)
            treatments_args: dict[str, object] = {
                "entry_kind": "treatments",
                "constraint_ref": constraint_ref,
            }
            if isinstance(value.get("revision"), int):
                treatments_args["revision"] = value["revision"]
            value["treatments_reader"] = _human_reader(treatments_args, carry_quest)
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            chunk.pop("content_hash", None)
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
                        "correction": "Omit cursor; use offset/limit for the selected record's UTF-8 bytes.",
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
            value["target_assertion"] = _strip_public_hex64(value.get("target_assertion"))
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
                value["response"] = _sanitize_public_response(
                    human_collaboration,
                    quest_ref=quest_ref,
                    response=response,
                )
                evaluation = response_context.get("evaluation") or {}
                value["used_by_owner_evaluation"] = response_ref in evaluation.get("response_refs", [])
                value["owner_disposition"] = (response_context.get("disposition") or {}).get("decision")
                if quest_ref:
                    from meta_research.human_upload_content import human_upload_readers

                    uploads = human_upload_readers(
                        human_collaboration,
                        quest_ref=quest_ref,
                        source_ref=response_ref,
                        version_ref=canonical_hash(response),
                        source_quest_ref=selected_quest,
                    )
                    if uploads:
                        value["upload_readers"] = uploads
                source_ref = response_ref
                resolved_kind = "responses"
            chunk = context_read_page(value, path=[], offset=byte_offset, limit=byte_limit)
            chunk.pop("content_hash", None)
            return {
                **chunk,
                "entry_kind": resolved_kind,
                "quest_ref": quest_ref,
                "source_ref": source_ref,
            }

        # --- Paginated directory listings (offset + limit across all 5 entry_kinds) ---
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
                        "correction": "Restart from offset=0 without cursor when switching entry_kind.",
                    },
                )
            cursor_revision = decoded_cursor.get("query_revision")
            if not isinstance(cursor_revision, str) or not cursor_revision:
                raise OwnerConflict(
                    "research_help_cursor_invalid",
                    {
                        "path": ["cursor"],
                        "message": "Pagination cursor is missing its query_revision.",
                        "correction": "Restart from offset=0.",
                    },
                )

        if not (entry_kind == "materials" and reference_ref is not None):
            if list_limit < 1 or list_limit > MAX_LIST_PAGE_LIMIT:
                raise OwnerConflict(
                    "research_help_page_invalid",
                    {
                        "path": ["limit"],
                        "message": f"Listing limit must be between 1 and {MAX_LIST_PAGE_LIMIT}.",
                        "correction": f"Pass limit <= {MAX_LIST_PAGE_LIMIT}.",
                    },
                )
        effective_offset = (
            raw_offset
            if has_offset
            else (int(decoded_cursor["offset"]) if decoded_cursor is not None else 0)
        )
        effective_revision = (
            query_revision
            if query_revision is not None
            else (decoded_cursor.get("query_revision") if decoded_cursor is not None else None)
        )

        if entry_kind == "requests":
            req_limit = list_limit
            if decoded_cursor is not None and decoded_cursor.get("status") != status_filter:
                raise OwnerConflict("research_help_cursor_invalid")
            page = human_collaboration.query_research_help_page(
                quest_ref=quest_ref,
                offset=effective_offset,
                limit=req_limit,
                query=query,
                status=status_filter,
                query_revision=effective_revision,
            )
            items = []
            for item in page["items"]:
                formatted = _format_request_item(item, carry_quest)
                items.append(
                    {
                        **summary_head(
                            ref=str(formatted["request_ref"]),
                            label=str(formatted.get("kind") or formatted["request_ref"]),
                            kind="HumanRequest",
                            summary=str(formatted.get("one_line") or formatted.get("business_purpose") or ""),
                            reader=formatted["reader"],
                        ),
                        **formatted,
                    }
                )
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={
                        "entry_kind": "requests",
                        **({"help_cursor": page["next_cursor"]} if page.get("next_cursor") else {}),
                        **({"status": status_filter} if status_filter is not None else {}),
                    },
                )
                if page["next_offset"] is not None
                else None
            )
            return page_envelope(
                items=items,
                total=page["total"],
                offset=page["offset"],
                limit=page["limit"],
                next_offset=page["next_offset"],
                query_revision=page["query_revision"],
                entry_kind="requests",
                quest_ref=quest_ref,
                next_cursor=next_cursor,
            )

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
                offset=effective_offset,
                limit=list_limit,
                query_revision=effective_revision,
            )
            items = []
            for resp in page["items"]:
                formatted = _format_response_item(resp, request_ref, carry_quest)
                items.append(
                    {
                        **summary_head(
                            ref=str(formatted["response_ref"]),
                            label=str(formatted.get("decision") or formatted["response_ref"]),
                            kind="HumanResponse",
                            summary=str(formatted.get("one_line") or formatted.get("note") or ""),
                            reader=formatted["reader"],
                        ),
                        **formatted,
                    }
                )
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={"entry_kind": "responses", "request_ref": request_ref},
                )
                if page["next_offset"] is not None
                else None
            )
            return page_envelope(
                items=items,
                total=page["total"],
                offset=page["offset"],
                limit=page["limit"],
                next_offset=page["next_offset"],
                query_revision=page["query_revision"],
                entry_kind="responses",
                quest_ref=quest_ref,
                request_ref=request_ref,
                next_cursor=next_cursor,
            )

        if entry_kind == "guidance":
            page = human_collaboration.query_research_guidance(
                quest_ref=quest_ref,
                query=query,
                offset=effective_offset,
                limit=list_limit,
                query_revision=effective_revision,
            )
            items = []
            for item in page["items"]:
                reader = _human_reader(
                    {
                        "entry_kind": "guidance",
                        "constraint_ref": item["constraint_ref"],
                        "revision": item["revision"],
                    },
                    carry_quest,
                )
                content_reader = with_reader_quest(item["content_reader"], carry_quest)
                items.append(
                    {
                        **summary_head(
                            ref=str(item["constraint_ref"]),
                            label=str(item.get("name") or item["constraint_ref"]),
                            kind="HumanGuidance",
                            summary=str(item.get("summary") or ""),
                            reader=reader,
                        ),
                        **item,
                        "reader": reader,
                        "content_reader": content_reader,
                    }
                )
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={"entry_kind": "guidance"},
                )
                if page["next_offset"] is not None
                else None
            )
            return page_envelope(
                items=items,
                total=page["total"],
                offset=page["offset"],
                limit=page["limit"],
                next_offset=page["next_offset"],
                query_revision=page["query_revision"],
                entry_kind="guidance",
                quest_ref=quest_ref,
                next_cursor=next_cursor,
            )

        if entry_kind == "treatments":
            if constraint_ref is None:
                raise OwnerConflict(
                    "research_help_selection_invalid",
                    {
                        "path": ["constraint_ref"],
                        "message": "entry_kind=treatments requires constraint_ref.",
                        "correction": "Follow treatments_reader from a formal guidance record.",
                    },
                )
            if decoded_cursor is not None and (
                decoded_cursor.get("constraint_ref") != constraint_ref
                or (revision is not None and decoded_cursor.get("revision") != revision)
            ):
                raise OwnerConflict("research_help_cursor_invalid")
            page = human_collaboration.query_research_guidance_treatments(
                constraint_ref,
                quest_ref=quest_ref,
                revision=revision,
                query=query,
                offset=effective_offset,
                limit=list_limit,
                query_revision=effective_revision,
            )
            items = []
            for item in page["items"]:
                reader = _human_reader(
                    {
                        "entry_kind": "treatments",
                        "constraint_ref": constraint_ref,
                        "treatment_ref": item["treatment_ref"],
                    },
                    carry_quest,
                )
                content_reader = with_reader_quest(item["content_reader"], carry_quest)
                items.append(
                    {
                        **summary_head(
                            ref=str(item["treatment_ref"]),
                            label=str(item.get("label") or item["treatment_ref"]),
                            kind="GuidanceTreatment",
                            summary=str(item.get("summary") or item.get("goal_impact") or ""),
                            reader=reader,
                        ),
                        **item,
                        "reader": reader,
                        "content_reader": content_reader,
                    }
                )
            next_cursor = (
                encode_page_cursor(
                    offset=int(page["next_offset"]),
                    query_revision=str(page["query_revision"]),
                    extra={
                        "entry_kind": "treatments",
                        "constraint_ref": constraint_ref,
                        **({"revision": revision} if revision is not None else {}),
                    },
                )
                if page["next_offset"] is not None
                else None
            )
            return page_envelope(
                items=items,
                total=page["total"],
                offset=page["offset"],
                limit=page["limit"],
                next_offset=page["next_offset"],
                query_revision=page["query_revision"],
                entry_kind="treatments",
                quest_ref=quest_ref,
                constraint_ref=constraint_ref,
                next_cursor=next_cursor,
            )

        if entry_kind == "materials":
            from meta_research.work_materials import MATERIAL_KEY_RE, quest_material_aliases, resolve_quest_material_ref

            with human_collaboration._database.read() as connection:
                material_entries = quest_material_aliases(connection, quest_ref, visible_only=False)
            alias_by_ref = {entry.reference_ref: entry.material_key for entry in material_entries}
            if reference_ref is None:
                page = human_collaboration.discover_work_materials(
                    context=context,
                    quest_ref=quest_ref,
                    offset=effective_offset,
                    limit=list_limit,
                    query=query,
                    query_revision=effective_revision,
                )
                items = []
                for ref in page["references"]:
                    src = ref["source"]
                    raw_ref = str(ref["reference_ref"])
                    public_ref = alias_by_ref.get(raw_ref) or str(ref.get("material_key") or raw_ref)
                    reader = _human_reader(
                        {
                            "entry_kind": "materials",
                            "reference_ref": public_ref,
                        },
                        None,
                    )
                    items.append(
                        {
                            **summary_head(
                                ref=public_ref,
                                label=str(src.get("absolute_path") or ref.get("description") or public_ref),
                                kind="WorkMaterial",
                                summary=str(ref.get("description") or src.get("absolute_path") or public_ref),
                                reader=reader,
                            ),
                            "reference_ref": public_ref,
                            "material_key": public_ref,
                            "path": src.get("absolute_path"),
                            "description": ref["description"],
                            "availability": ref["availability"],
                            "read_state": ref["read_state"],
                            "reader": reader,
                            **(
                                {
                                    "source_guidance": {
                                        k: v
                                        for k, v in ref["source_guidance"].items()
                                        if k != "guidance_hash" and not str(k).endswith("_hash")
                                    }
                                    if isinstance(ref["source_guidance"], dict)
                                    else ref["source_guidance"]
                                }
                                if "source_guidance" in ref
                                else {}
                            ),
                        }
                    )
                next_cursor = (
                    encode_page_cursor(
                        offset=int(page["next_offset"]),
                        query_revision=str(page["query_revision"]),
                        extra={"entry_kind": "materials"},
                    )
                    if page["next_offset"] is not None
                    else None
                )
                return page_envelope(
                    items=items,
                    total=page["total"],
                    offset=page["offset"],
                    limit=page["limit"],
                    next_offset=page["next_offset"],
                    query_revision=page["query_revision"],
                    entry_kind="materials",
                    quest_ref=quest_ref,
                    next_cursor=next_cursor,
                )
            if not MATERIAL_KEY_RE.fullmatch(reference_ref):
                raise DomainRejected("resource.not_found", message="Material was not found.")
            with human_collaboration._database.read() as connection:
                matched_entry = resolve_quest_material_ref(
                    connection, quest_ref, reference_ref, require_visible=True, allow_internal=False
                )
            if matched_entry is None:
                raise DomainRejected("resource.not_found", message="Material was not found.")
            internal_ref = matched_entry.reference_ref
            public_ref = alias_by_ref.get(internal_ref, reference_ref)
            mat_path = "" if material_path is None else str(material_path)
            mat_path_hash = canonical_hash({"path": mat_path})
            # Route strictly by actual target kind (directory vs file) BEFORE checking offset > 0.
            target_kind = (
                "directory"
                if cursor is not None
                else human_collaboration.inspect_work_material_kind(
                    reference_ref=internal_ref,
                    path=mat_path,
                    context=context,
                )
            )
            if target_kind == "directory":
                if list_limit < 1 or list_limit > MAX_LIST_PAGE_LIMIT:
                    raise OwnerConflict(
                        "research_help_page_invalid",
                        {
                            "path": ["limit"],
                            "message": f"Directory listing limit must be between 1 and {MAX_LIST_PAGE_LIMIT}.",
                        },
                    )
                if cursor is not None and not has_offset and isinstance(decoded_cursor.get("material_cursor"), str):
                    if (
                        decoded_cursor.get("reference_ref") not in {reference_ref, public_ref, internal_ref}
                        or decoded_cursor.get("path_hash") != mat_path_hash
                    ):
                        raise OwnerConflict("research_help_cursor_invalid")
                    legacy_res = human_collaboration.discover_work_materials(
                        reference_ref=internal_ref,
                        path=mat_path,
                        cursor=str(decoded_cursor["material_cursor"]),
                        limit=list_limit,
                        context=context,
                    )
                    entries = []
                    for entry in legacy_res.get("entries", []):
                        obs = entry.get("observation")
                        entry_reader_args: dict[str, object] = {
                            "entry_kind": "materials",
                            "reference_ref": public_ref,
                            "path": entry.get("path", ""),
                        }
                        if entry.get("kind") == "file" and isinstance(obs, dict) and isinstance(obs.get("observation_ref"), str):
                            entry_reader_args["observation_ref"] = obs["observation_ref"]
                        entries.append(
                            {
                                "path": entry.get("path", ""),
                                "size": int(obs["size"]) if isinstance(obs, dict) and obs.get("kind") == "file" and "size" in obs else None,
                                "access_path": entry.get("absolute_path"),
                                **({"observation": obs} if obs is not None else {}),
                                "reader": _human_reader(entry_reader_args, None),
                            }
                        )
                    return {
                        "items": entries,
                        "entries": entries,
                        "offset": effective_offset,
                        "limit": list_limit,
                        "next_offset": None,
                        "reference_ref": public_ref,
                        "material_key": public_ref,
                        "entry_kind": "materials",
                        "quest_ref": quest_ref,
                        "source_ref": public_ref,
                        "next_cursor": None,
                    }
                dir_page = human_collaboration.list_work_material_directory(
                    reference_ref=internal_ref,
                    path=mat_path,
                    offset=effective_offset,
                    limit=list_limit,
                    context=context,
                )
                entries = []
                for entry in dir_page["entries"]:
                    obs = entry.get("observation")
                    entry_reader_args = {
                        "entry_kind": "materials",
                        "reference_ref": public_ref,
                        "path": entry["path"],
                    }
                    if entry.get("kind") == "file" and isinstance(obs, dict) and isinstance(obs.get("observation_ref"), str):
                        entry_reader_args["observation_ref"] = obs["observation_ref"]
                    entries.append(
                        {
                            "path": entry["path"],
                            "size": entry.get("size"),
                            "access_path": entry.get("access_path"),
                            **({"observation": obs} if obs is not None else {}),
                            "reader": _human_reader(entry_reader_args, None),
                        }
                    )
                return page_envelope(
                    items=entries,
                    entries=entries,
                    total=dir_page["total"],
                    offset=dir_page["offset"],
                    limit=dir_page["limit"],
                    next_offset=dir_page["next_offset"],
                    entry_kind="materials",
                    quest_ref=quest_ref,
                    reference_ref=public_ref,
                    material_key=public_ref,
                    source_ref=public_ref,
                    access_path=dir_page.get("access_path"),
                    read_state=dir_page.get("read_state"),
                )
            byte_page = human_collaboration.read_work_material_byte_page(
                reference_ref=internal_ref,
                path=mat_path,
                observation_ref=observation_ref,
                offset=byte_offset,
                limit=byte_limit,
                context=context,
            )
            return {
                **byte_page,
                "reference_ref": public_ref,
                "material_key": public_ref,
                "entry_kind": "materials",
                "quest_ref": quest_ref,
                "source_ref": public_ref,
                "offset_unit": "utf8_bytes",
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
                "Read Quest human interaction history across requests, responses, "
                "formal guidance, guidance treatments, and Quest work materials using one unified entry_kind with offset+limit (list default 20/max 25, byte default 16384/max 65536). "
                "Pass exact selectors (request_ref, response_ref, constraint_ref, revision, treatment_ref, reference_ref) "
                "to read full records or expand/read Quest-scoped work materials (M1/M2) without creating a guidance read receipt. "
                "Before Quest creation (no quest_ref), only exact request_ref / response_ref reads for the caller's own HumanRequest are supported."
            ),
            return_description=(
                "Listing and directory modes return PageEnvelope {items, total, offset, limit, next_offset} with canonical {operation_id, arguments} readers (next_offset=null ends, total=0 means no match; optional qrev_ query_revision). "
                "Exact text/JSON record and file modes return 8-key UTF-8 BytePageEnvelope ({source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}; complete=true and next_offset=null on empty/EOF). "
                "Binary material files return {source_ref, entry_path, text: null, next_offset: null, complete: true, media_type, total_bytes, access_path, hint}."
            ),
            error_descriptions={
                "research_query_changed": "Underlying human collaboration records changed; restart from offset=0.",
                "research_cursor_invalid": "Legacy cursor is malformed or belongs to a different entry_kind; prefer offset + limit.",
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
                        "description": "Which human interaction view to list or read: requests, responses, guidance, treatments, or materials.",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["open", "closed"],
                        "description": "Optional status filter when entry_kind=requests.",
                    },
                    "query_revision": {
                        "type": "string",
                        "pattern": QUERY_REVISION_PATTERN,
                        "description": "Optional qrev_ token to detect underlying list changes across offset pages.",
                    },
                    "cursor": {
                        "type": "string",
                        "maxLength": 2048,
                        "description": "Legacy compatibility cursor; prefer offset + limit.",
                    },
                    "query": {
                        "type": "string",
                        "maxLength": 1024,
                        "description": "Search text for listings across requests, guidance, treatments, or materials.",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_BYTE_PAGE_LIMIT,
                        "description": "Page size: list/directory modes default 20 (max 25); byte-page modes default 16384 (max 65536).",
                    },
                    "request_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "response_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "constraint_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "treatment_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "revision": {"type": "integer", "minimum": 1},
                    "reference_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "path": {"type": "string", "maxLength": 4096},
                    "observation_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                    "offset": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Item/entry offset for listings and directories, or UTF-8 byte offset for exact records and material files.",
                    },
                    "byte_limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_BYTE_PAGE_LIMIT,
                        "description": "Legacy alias for limit on exact record / material byte reads (prefer limit).",
                    },
                },
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: read_human_interaction(
                agent_runtime, human_collaboration, context, arguments
            ),
        ),
    )
