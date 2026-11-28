"""Bounded human research advice, readable from any authenticated Quest root."""
from __future__ import annotations

from meta_research.research_content import _reading_quest
from meta_research.context_presentation import bounded_text, context_read_page
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation

HUMAN_RESEARCH_READ_OPERATION = "human_request.read"


def human_research_reader() -> dict[str, object]:
    return {"operation": HUMAN_RESEARCH_READ_OPERATION, "offset": 0, "limit": 8192}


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
            page = human_collaboration.query_research_help_page(
                quest_ref=quest_ref, cursor=arguments.get("cursor"),
                **({"query": arguments["query"]} if arguments.get("query") else {}))
            page_fields = ("input_offset", "input_query_revision")
            inputs = human_collaboration.query_research_inputs(quest_ref=quest_ref,
                offset=arguments.get("input_offset",0),limit=12,query=arguments.get("query",""),
                **({"query_revision": arguments["input_query_revision"]} if "input_query_revision" in arguments else {}))
            value = {"research_inputs":inputs,"schema_ref": "meta-research/human-research-context/v1",
                     "summary_only": True, "items": [_request_summary(item) for item in page["items"]],
                     "formal_guidance_reader": {"operation": HUMAN_RESEARCH_READ_OPERATION,
                                                "entry_kind": "guidance"},
                     "next_cursor": page["next_cursor"], "selection": "recent_quest_requests"}
            for key in ("query_revision", "result_state", "scan_complete"):
                if key in page:
                    value[key] = page[key]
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
        if quest_ref and ((constraint_ref is not None and treatment_ref is None
                and arguments.get("entry_kind") != "treatments") or response_ref is not None):
            from meta_research.human_upload_content import human_upload_readers
            upload_version = (value["guidance_hash"] if constraint_ref is not None
                              else value["response_content_hash"])
            uploads = human_upload_readers(human_collaboration,
                quest_ref=quest_ref, source_ref=source_ref, version_ref=upload_version,
                source_quest_ref=arguments.get("source_quest_ref"))
            if uploads:
                value["upload_readers"] = uploads
        if arguments.get("source_quest_ref") is not None:
            # Only generated navigation descriptors gain the selector. Exact
            # human text, response facts and delivery workspace bindings stay intact.
            entries = [value, *value.get("items", []), *value.get("research_inputs", {}).get("items", [])]
            for item in entries:
                for key in ("reader", "responses_reader", "formal_guidance_reader", "treatments_reader", "content_reader"):
                    if key in item:
                        item[key] = {**item[key], "source_quest_ref": quest_ref}
                latest = item.get("latest_response")
                if latest is not None and "reader" in latest:
                    latest["reader"] = {**latest["reader"], "source_quest_ref": quest_ref}
        chunk = context_read_page(value, path=[], offset=arguments.get("offset", 0),
                                  limit=arguments.get("limit", 8192))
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
    return {key: item for key, item in {
        **chunk, "quest_ref": quest_ref, "source_ref": source_ref,
        "next_cursor": value.get("next_cursor")}.items() if item is not None}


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
    return {"response_ref": response["response_ref"], "decision": decision,
            "one_line": one_line,
            "note": bounded_text(response.get("note", ""), 1024),
            "facts": bounded_text(response.get("facts", {}), 512),
            "response_content_hash": canonical_hash(response),
            "reader": {**human_research_reader(), "request_ref": request_ref,
                       "response_ref": response["response_ref"], "version_ref": canonical_hash(response)}}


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
    return {"request_ref": request["request_ref"], "kind": request["kind"],
            "status": request["status"], "current": request.get("current"),
            "one_line": one_line,
            "request_content_hash": _request_content_hash(request),
            "obligation": bounded_text(request["obligation"], 512),
            "business_purpose": bounded_text(request["business_purpose"], 1024),
            "response_count": request.get("response_count", len(responses)),
            "latest_response": latest,
            "responses_reader": {"operation": HUMAN_RESEARCH_READ_OPERATION, "entry_kind": "responses",
                                 "request_ref": request["request_ref"], "response_offset": 0},
            "reader": {**human_research_reader(), "request_ref": request["request_ref"],
                       "version_ref": _request_content_hash(request)}}


def human_research_context_operation(*, agent_runtime, human_collaboration):
    return SemanticOperation(
        semantic_operation_id=HUMAN_RESEARCH_READ_OPERATION,
        owning_module="human_collaboration",
        description=("Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. 读取当前 Quest 跨阶段、Target 和 Cycle 的人类输入。列表模式同时返回最多 12 条请求摘要和最多 12 条主动提交材料；"
                     "先沿 next_offset 读完当前 UTF-8 字节页，再用 next_cursor 翻旧请求；query 检索请求研究说明和主动材料，"
                     "按 research_inputs.next_offset 设置 input_offset，并携带 research_inputs.query_revision 为 input_query_revision 独立翻页。"
                     "正式指导沿 formal_guidance_reader 的 entry_kind=guidance 发现；以 guidance_offset 和 query_revision 续页，"
                     "constraint_ref/version_ref 纯读已提交原文、力度、作用范围及当前状态；"
                     "沿 treatments_reader 的 entry_kind=treatments、constraint_ref/version_ref、treatment_offset/query_revision 读所有历史处理，"
                     "保留实际 root/run/operation 归属，包括后来被解决的评估。沿 treatment_ref/version_ref 准确读取处理结果、理由、changes 与 goal_impact。"
                     "无处理时明确 treatment_state=not_processed；历史纯读不产生已读回执或把助手讨论作为指导。"
                     "页间研究事实变化返回 research_query_changed，重启该范围查询。切换任一列表页时将字节 offset 归零。"
                     "主动材料的 reader 交给 research_memory.content.read；精确请求使用 request_ref，"
                     "精确回复同时提供 request_ref 和 response_ref，携带 reader 的 version_ref 并省略 cursor。offset／limit 按 UTF-8 字节重建原文与 hash。"
                     "请求目录只附最新回复；沿 responses_reader 的 entry_kind=responses 及 request_ref 查询全部历史回复，"
                     "以 response_offset 和 query_revision 独立续页。每条回复提供准确 reader，目录不准备请求的完整执行生命周期。"
                     "正式指导和回复的详情在 upload_readers 提供上传附件的精确内容入口，沿 reader 的 source_ref/version_ref/entry_path 读取原已接纳上传字节，无需原接收工作区权限。"
                     "也可改用更专一的单视图分页工具：human_request.responses.page、human_collaboration.inputs.page、human_collaboration.guidance.page、human_collaboration.guidance.treatments.page（均使用统一 offset/limit/query_revision）。"
                     "delivery.reply_file／uploaded_files 也保留原工作区的相对路径与 SHA-256，原接收根可从获授目录读取；外部原目录沿当前获授的工作材料引用读取。无 Quest 的原根须提供精确 request_ref／response_ref。人类交付是工作材料，按 Agent 判断再正式入库或登记。执行授权按对应 Owner 事实核验。"),
        input_schema={"type": "object", "properties": {"source_quest_ref": {"type": "string", "minLength": 1, "maxLength": 256},
            "entry_kind": {"type": "string", "enum": ["guidance", "responses", "treatments"]},
            "guidance_offset": {"type": "integer", "minimum": 0},
            "treatment_offset": {"type": "integer", "minimum": 0},
            "treatment_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "response_offset": {"type": "integer", "minimum": 0},
            "constraint_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "version_ref": {"type": "string", "minLength": 1, "maxLength": 256},
            "query_revision": {"type": "string", "minLength": 1, "maxLength": 256},
            "input_query_revision": {"type": "string", "minLength": 1, "maxLength": 256},
            "input_offset": {"type":"integer","minimum":0},
            "query": {"type":"string","maxLength":1024},
            "cursor": {"type": "string", "maxLength": 256},
            "request_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "response_ref": {"type": "string", "minLength": 1, "maxLength": 96},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 16384}},
            "additionalProperties": False},
        output_schema={"type": "object", "properties": {
            "text": {"type": "string"}, "encoding": {"type": "string"},
            "content_hash": {"type": "string"},
            "path": {"type": "array", "items": {"type": "string"}},
            "offset": {"type": "integer"}, "offset_unit": {"type": "string"},
            "returned_bytes": {"type": "integer"}, "total_bytes": {"type": "integer"},
            "next_offset": {"type": "integer"}, "complete": {"type": "boolean"},
            "quest_ref": {"type": "string"}, "source_ref": {"type": "string"},
            "next_cursor": {"type": "string"}}, "additionalProperties": False},
        handler=lambda context, arguments: read_human_research_context(
            agent_runtime, human_collaboration, context, arguments))


def _carry_human_item_quest(items, quest_ref):
    for item in items:
        for key in ("reader", "content_reader", "treatments_reader", "responses_reader"):
            if key in item and isinstance(item[key], dict):
                item[key] = {**item[key], "source_quest_ref": quest_ref}


def human_research_context_operations(*, agent_runtime, human_collaboration):
    source_quest_schema = {"type": "string", "minLength": 1, "maxLength": 256}
    revision_schema = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
    page_props = {
        "source_quest_ref": source_quest_schema,
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "query_revision": revision_schema,
    }

    def run_page(context, arguments, fetcher):
        try:
            selected_quest = arguments.get("source_quest_ref")
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=selected_quest,
                human_collaboration=human_collaboration,
            )
            result = fetcher(quest_ref, arguments)
            if selected_quest is not None and isinstance(result.get("items"), list):
                _carry_human_item_quest(result["items"], quest_ref)
            return result
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def responses_page(quest_ref, arguments):
        page = human_collaboration.query_research_response_page(
            quest_ref=quest_ref,
            request_ref=arguments["request_ref"],
            offset=arguments.get("offset", 0),
            limit=arguments.get("limit", 12),
            query_revision=arguments.get("query_revision"),
        )
        return {
            **page,
            "items": [
                _response_summary(response, arguments["request_ref"])
                for response in page["items"]
            ],
        }

    def inputs_page(quest_ref, arguments):
        return human_collaboration.query_research_inputs(
            quest_ref=quest_ref,
            query=arguments.get("query", ""),
            offset=arguments.get("offset", 0),
            limit=arguments.get("limit", 12),
            query_revision=arguments.get("query_revision"),
        )

    def guidance_page(quest_ref, arguments):
        return human_collaboration.query_research_guidance(
            quest_ref=quest_ref,
            query=arguments.get("query", ""),
            offset=arguments.get("offset", 0),
            limit=arguments.get("limit", 12),
            query_revision=arguments.get("query_revision"),
        )

    def treatments_page(quest_ref, arguments):
        return human_collaboration.query_research_guidance_treatments(
            arguments["constraint_ref"],
            quest_ref=quest_ref,
            version_ref=arguments["version_ref"],
            offset=arguments.get("offset", 0),
            limit=arguments.get("limit", 12),
            query_revision=arguments.get("query_revision"),
        )

    return (
        human_research_context_operation(
            agent_runtime=agent_runtime,
            human_collaboration=human_collaboration,
        ),
        SemanticOperation(
            semantic_operation_id="human_request.responses.page",
            owning_module="human_collaboration",
            description="Companion may select another HC-authorized source_quest_ref. Page all responses for one exact request_ref using standard offset, limit, and query_revision.",
            input_schema={
                "type": "object",
                "properties": {
                    **page_props,
                    "request_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                },
                "required": ["request_ref"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: run_page(context, arguments, responses_page),
        ),
        SemanticOperation(
            semantic_operation_id="human_collaboration.inputs.page",
            owning_module="human_collaboration",
            description="Companion may select another HC-authorized source_quest_ref. Page proactive human research inputs in this Quest by query using standard offset, limit, and query_revision.",
            input_schema={
                "type": "object",
                "properties": {
                    **page_props,
                    "query": {"type": "string", "maxLength": 1024},
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: run_page(context, arguments, inputs_page),
        ),
        SemanticOperation(
            semantic_operation_id="human_collaboration.guidance.page",
            owning_module="human_collaboration",
            description="Companion may select another HC-authorized source_quest_ref. Page confirmed formal human guidance in this Quest by query using standard offset, limit, and query_revision.",
            input_schema={
                "type": "object",
                "properties": {
                    **page_props,
                    "query": {"type": "string", "maxLength": 1024},
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: run_page(context, arguments, guidance_page),
        ),
        SemanticOperation(
            semantic_operation_id="human_collaboration.guidance.treatments.page",
            owning_module="human_collaboration",
            description="Companion may select another HC-authorized source_quest_ref. Page all treatment assessments for one formal guidance constraint_ref and version_ref using standard offset, limit, and query_revision.",
            input_schema={
                "type": "object",
                "properties": {
                    **page_props,
                    "constraint_ref": {"type": "string", "minLength": 1, "maxLength": 96},
                    "version_ref": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "required": ["constraint_ref", "version_ref"],
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: run_page(context, arguments, treatments_page),
        ),
    )
