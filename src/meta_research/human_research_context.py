"""Bounded human research advice, readable from any authenticated Quest root."""
from __future__ import annotations

from meta_research.research_content import _reading_quest
from meta_research.context_presentation import bounded_text, context_read_page
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.research_pagination import (
    DEFAULT_BYTE_PAGE_LIMIT,
    DEFAULT_LIST_PAGE_LIMIT,
    canonical_reader,
    summary_head,
    with_reader_quest,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

HUMAN_RESEARCH_READ_OPERATION = "human_interaction.read"


def human_research_reader() -> dict[str, object]:
    return canonical_reader(
        HUMAN_RESEARCH_READ_OPERATION,
        {"entry_kind": "requests", "limit": DEFAULT_LIST_PAGE_LIMIT},
    )


def read_human_research_context(agent_runtime, human_collaboration, context, arguments):
    """Read human records within the root or the selected HC-authorized Quest."""
    page_fields = None
    try:
        scope = agent_runtime.verify_root_agent_runtime_scope(
            root_kind=context.root_kind, run_ref=context.run_ref,
            attempt_ref=context.attempt_ref, root_session_ref=context.root_session_ref,
            fence_ref=context.fence_ref, runtime_binding_hash=context.capability_binding_hash)
        quest_ref = scope.get("quest_ref")
        if "source_quest_ref" in arguments:
            quest_ref = _reading_quest(agent_runtime, context, source_quest_ref=arguments["source_quest_ref"],
                human_collaboration=human_collaboration)
        request_ref = arguments.get("request_ref")
        response_ref = arguments.get("response_ref")
        constraint_ref = arguments.get("constraint_ref")
        treatment_ref = arguments.get("treatment_ref")
        if treatment_ref is not None or arguments.get("entry_kind") == "treatments":
            if (not quest_ref or constraint_ref is None or request_ref is not None
                    or response_ref is not None or arguments.get("cursor") is not None):
                raise OwnerConflict("research_help_selection_invalid", {
                    "message": "Treatment history requires constraint_ref in an authorized Quest.",
                    "correction": "Follow the guidance treatments_reader or an exact treatment reader; omit request selectors.",
                })
            if treatment_ref is not None:
                value = human_collaboration.read_research_guidance_treatment(treatment_ref,
                    quest_ref=quest_ref, constraint_ref=constraint_ref, version_ref=arguments.get("version_ref"))
                source_ref = treatment_ref
            else:
                page_fields = ("treatment_offset", "query_revision")
                value = human_collaboration.query_research_guidance_treatments(constraint_ref,
                    quest_ref=quest_ref, version_ref=arguments.get("version_ref"),
                    offset=arguments.get("treatment_offset", 0), query_revision=arguments.get("query_revision"))
                source_ref = constraint_ref
        elif constraint_ref is not None:
            if request_ref is not None or response_ref is not None or arguments.get("cursor") is not None:
                raise OwnerConflict("research_help_selection_invalid", {
                    "message": "constraint_ref cannot be combined with request_ref, response_ref or cursor.",
                    "correction": "Read the exact guidance with constraint_ref/version_ref only.",
                })
            if not quest_ref:
                raise OwnerConflict("content_source_unbound")
            value = human_collaboration.read_research_guidance(
                constraint_ref, quest_ref=quest_ref, version_ref=arguments.get("version_ref"))
            source_ref = constraint_ref
        elif arguments.get("entry_kind") == "guidance":
            if not quest_ref or request_ref is not None or response_ref is not None or arguments.get("cursor") is not None:
                raise OwnerConflict("research_help_selection_invalid", {
                    "message": "Guidance listing requires a Quest and no request_ref, response_ref or cursor.",
                    "correction": "Use entry_kind=guidance in the authorized Quest; omit exact-request selectors.",
                })
            page_fields = ("guidance_offset", "query_revision")
            value = human_collaboration.query_research_guidance(quest_ref=quest_ref,
                query=arguments.get("query", ""), offset=arguments.get("guidance_offset", 0),
                limit=arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT),
                query_revision=arguments.get("query_revision"))
            source_ref = quest_ref
        elif arguments.get("entry_kind") == "responses":
            if not quest_ref or request_ref is None or response_ref is not None or arguments.get("cursor") is not None:
                raise OwnerConflict("research_help_selection_invalid", {
                    "message": "entry_kind=responses requires request_ref in a Quest; response_ref and cursor are not allowed.",
                    "correction": "Supply request_ref; use response_offset/query_revision for response pages.",
                })
            page_fields = ("response_offset", "query_revision")
            value = human_collaboration.query_research_response_page(quest_ref=quest_ref,
                request_ref=request_ref, offset=arguments.get("response_offset", 0),
                limit=arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT),
                query_revision=arguments.get("query_revision"))
            value = {**value, "items": [_response_summary(response, request_ref) for response in value["items"]]}
            source_ref = request_ref
        elif request_ref is None:
            if not isinstance(quest_ref, str) or not quest_ref:
                raise OwnerConflict("research_help_request_required")
            if response_ref is not None:
                raise OwnerConflict("research_help_response_unbound", {
                    "message": "response_ref requires its request_ref.",
                    "correction": "Use both references from the exact response reader.",
                })
            page_fields = ("cursor", "cursor")
            req_offset = arguments.get("offset", 0)
            req_limit = arguments.get("limit", DEFAULT_LIST_PAGE_LIMIT)
            page = human_collaboration.query_research_help_page(
                quest_ref=quest_ref, offset=req_offset, cursor=arguments.get("cursor"),
                limit=req_limit,
                query_revision=arguments.get("query_revision"),
                **({"query": arguments["query"]} if arguments.get("query") else {}))
            items = [_request_summary(item) for item in page["items"]]
            value = {"schema_ref": "meta-research/human-research-context/v1",
                     "summary_only": True, "items": items,
                     "total": page.get("total", len(items)),
                     "offset": page.get("offset", req_offset),
                     "limit": page.get("limit", req_limit),
                     "next_offset": page.get("next_offset"),
                     "formal_guidance_reader": canonical_reader(HUMAN_RESEARCH_READ_OPERATION, {"entry_kind": "guidance"}),
                     "next_cursor": page.get("next_cursor"), "selection": "recent_quest_requests"}
            if "query_revision" in page:
                value["query_revision"] = page["query_revision"]
            source_ref = quest_ref
        else:
            if arguments.get("cursor") is not None:
                raise OwnerConflict("research_help_cursor_invalid", {
                    "message": "cursor cannot be combined with an exact request_ref.",
                    "correction": "Omit cursor; use offset/limit for the selected request's bytes.",
                })
            request = (human_collaboration.query_research_help_request(request_ref, quest_ref=quest_ref)
                       if quest_ref else human_collaboration.query_human_request(request_ref, materialize_expiration=False))
            if request is None or request.get("quest_ref") != quest_ref:
                raise OwnerConflict("research_help_request_unbound")
            if not quest_ref:
                binding = (request.get("open_effect") or {}).get("operation_binding") or {}
                if binding.get("task_ref") != context.run_ref or binding.get("root_session_ref") != context.root_session_ref:
                    raise OwnerConflict("research_help_request_unbound")
            if response_ref is None and arguments.get("version_ref") is not None:
                if arguments["version_ref"] != _request_content_hash(request):
                    raise OwnerConflict("content_version_unbound")
            value = {key: request.get(key) for key in (
                "request_ref", "quest_ref", "kind", "obligation", "business_purpose",
                "target_assertion", "acceptance_conditions", "required_authorization",
                "status", "current", "predecessor_request_ref", "successor_request_ref")}
            value["request_content_hash"] = _request_content_hash(request)
            if response_ref is None:
                if quest_ref:
                    value["response_count"] = request["response_count"]
                    value["responses_reader"] = request["responses_reader"]
                else:
                    value["responses"] = [_response_summary(response, request_ref)
                                          for response in request.get("responses", [])]
            else:
                response_context = (human_collaboration.query_research_help_response(
                    request_ref, response_ref, quest_ref=quest_ref) if quest_ref else request)
                response = (response_context["response"] if quest_ref else
                    next((item for item in request.get("responses", []) if item.get("response_ref") == response_ref), None))
                if response is None:
                    raise OwnerConflict("research_help_response_unbound")
                if arguments.get("version_ref") is not None and arguments["version_ref"] != canonical_hash(response):
                    raise OwnerConflict("content_version_unbound")
                value["response"] = response
                value["response_content_hash"] = canonical_hash(response)
                evaluation = response_context.get("evaluation") or {}
                value["used_by_owner_evaluation"] = response_ref in evaluation.get("response_refs", [])
                value["owner_disposition"] = (response_context.get("disposition") or {}).get("decision")
            source_ref = response_ref or request_ref
        if quest_ref and response_ref is not None:
            from meta_research.human_upload_content import human_upload_readers
            upload_version = value["response_content_hash"]
            uploads = human_upload_readers(human_collaboration,
                quest_ref=quest_ref, source_ref=source_ref, version_ref=upload_version,
                source_quest_ref=arguments.get("source_quest_ref"))
            if uploads:
                value["upload_readers"] = uploads
        if arguments.get("source_quest_ref") is not None:
            # Only generated navigation descriptors gain the selector. Exact
            # human text, response facts and delivery workspace bindings stay intact.
            entries = [value, *value.get("items", [])]
            for item in entries:
                for key in ("reader", "responses_reader", "formal_guidance_reader", "treatments_reader", "content_reader"):
                    if key in item and isinstance(item[key], dict):
                        item[key] = with_reader_quest(item[key], quest_ref)
                latest = item.get("latest_response")
                if latest is not None and isinstance(latest.get("reader"), dict):
                    latest["reader"] = with_reader_quest(latest["reader"], quest_ref)
        chunk = context_read_page(value, path=[], offset=arguments.get("offset", 0),
                                  limit=arguments.get("limit", DEFAULT_BYTE_PAGE_LIMIT))
    except (OwnerConflict, ValueError) as error:
        code = getattr(error, "code", str(error))
        details = getattr(error, "details", None)
        if page_fields is not None and code in {"research_query_changed", "research_query_revision_required"}:
            offset_field, revision_field = page_fields
            details = dict(details or {})
            details["path"] = [offset_field if code == "research_query_changed" else revision_field]
            if offset_field == "cursor":
                details["correction"] = "Restart without cursor and with offset=0; use the new next_cursor."
            elif code == "research_query_revision_required":
                details["message"] = f"Continuation requires the first page's {revision_field}."
                details["correction"] = f"Keep {revision_field}; otherwise restart with {offset_field}=0 and offset=0."
            else:
                details["correction"] = f"Restart with {offset_field}=0 and offset=0, without {revision_field}; use the new revision."
        raise SemanticMcpError(code, details) from error
    result = {**chunk, "quest_ref": quest_ref, "source_ref": source_ref}
    if value.get("next_cursor") is not None:
        result["next_cursor"] = value.get("next_cursor")
    return result


def _request_content_hash(request):
    return canonical_hash({key: request.get(key) for key in (
        "request_ref", "quest_ref", "kind", "obligation", "business_purpose",
        "target_assertion", "acceptance_conditions", "required_authorization")})


def _response_summary(response, request_ref):
    from meta_research.rg_semantic_search import compact_one_line, summarize_structured_dict
    decision = response.get("decision")
    note_text = str(response.get("note") or "").strip()
    facts_brief = summarize_structured_dict(response.get("facts") or {}, max_chars=100) if not note_text else ""
    one_line = compact_one_line(f"[{decision}]" if decision else None, note_text or facts_brief, max_chars=160)
    resp_hash = (
        str(response["response_content_hash"])
        if isinstance(response.get("response_content_hash"), str)
        else canonical_hash(response)
    )
    reader = canonical_reader(
        HUMAN_RESEARCH_READ_OPERATION,
        {"entry_kind": "responses", "request_ref": request_ref,
         "response_ref": response["response_ref"], "version_ref": resp_hash},
    )
    return {
        **summary_head(
            ref=str(response["response_ref"]),
            label=str(decision or response["response_ref"]),
            kind="HumanResponse",
            summary=one_line or str(response["response_ref"]),
            reader=reader,
        ),
        "response_ref": response["response_ref"], "decision": decision,
        "one_line": one_line,
        "note": bounded_text(response.get("note", ""), 1024),
        "facts": bounded_text(response.get("facts", {}), 512),
        "response_content_hash": resp_hash,
        "reader": reader,
    }


def _request_summary(request):
    from meta_research.rg_semantic_search import compact_one_line, summarize_structured_dict
    responses = request.get("responses", [])
    latest = _response_summary(responses[-1], request["request_ref"]) if responses else None
    asked = compact_one_line(request.get("business_purpose") or request.get("obligation"), max_chars=96)
    if responses:
        raw_latest = responses[-1]
        dec = raw_latest.get("decision") or ""
        reply_body = str(raw_latest.get("note") or "").strip() or summarize_structured_dict(raw_latest.get("facts") or {}, max_chars=72)
        answered = f"答复: [{dec}] {reply_body}".strip() if dec else f"答复: {reply_body}".strip()
    else:
        answered = "待答复"
    one_line = compact_one_line(f"[{request['status']}] 请求: {asked}", answered, max_chars=200)
    reader = canonical_reader(
        HUMAN_RESEARCH_READ_OPERATION,
        {"entry_kind": "requests", "request_ref": request["request_ref"],
         "version_ref": _request_content_hash(request)},
    )
    return {
        **summary_head(
            ref=str(request["request_ref"]),
            label=str(request.get("kind") or request["request_ref"]),
            kind="HumanRequest",
            summary=one_line,
            reader=reader,
        ),
        "request_ref": request["request_ref"], "kind": request["kind"],
        "status": request["status"], "current": request.get("current"),
        "one_line": one_line,
        "request_content_hash": _request_content_hash(request),
        "obligation": bounded_text(request["obligation"], 512),
        "business_purpose": bounded_text(request["business_purpose"], 1024),
        "response_count": request.get("response_count", len(responses)),
        "latest_response": latest,
        "responses_reader": canonical_reader(
            HUMAN_RESEARCH_READ_OPERATION,
            {"entry_kind": "responses", "request_ref": request["request_ref"], "offset": 0},
        ),
        "reader": reader,
    }
