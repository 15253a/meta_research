"""Environment indexing through the existing scoped Root owner gateway."""
from meta_research.owners.common import OwnerConflict
from meta_research.owners.resource_snapshots import (
    public_reference_record,
    public_snapshot_record,
)
from meta_research.research_content import _reading_quest
from meta_research.research_pagination import (
    DEFAULT_LIST_PAGE_LIMIT,
    MAX_LIST_PAGE_LIMIT,
    QUERY_REVISION_PATTERN,
)
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation


def _scope(agent_runtime, context, *, reconcile=False):
    if context.root_kind is None:
        raise OwnerConflict("environment_root_scope_required")
    verify = (
        agent_runtime.verify_root_agent_human_request_reconcile_scope
        if reconcile
        else agent_runtime.verify_root_agent_runtime_scope
    )
    scope = verify(
        root_kind=context.root_kind,
        run_ref=context.run_ref,
        attempt_ref=context.attempt_ref,
        root_session_ref=context.root_session_ref,
        fence_ref=context.fence_ref,
        runtime_binding_hash=context.capability_binding_hash,
    )
    if not scope.get("quest_ref"):
        raise OwnerConflict("environment_quest_scope_required")
    return scope


def _public_env(record, *, action=None, source_quest_ref=None):
    if record is None:
        return None
    if action == "reference" or (
        "environment_reference_ref" in record and "environment_ref" in record and "selections" not in record
    ):
        return public_reference_record(record, kind="environment", source_quest_ref=source_quest_ref)
    return public_snapshot_record(record, kind="environment", source_quest_ref=source_quest_ref)


def reconcile_environment_operation(
    *, graph, agent_runtime, context, action: str, effect_id: str
) -> dict[str, object]:
    try:
        key = context.environment_effect_key(effect_id)
        _scope(agent_runtime, context, reconcile=True)
        result = graph.reconcile_environment_operation(operation=action, idempotency_key=key)
        return {
            "status": "not_found" if result is None else "accepted",
            "result": _public_env(result, action=action),
        }
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error


def environment_operations(graph, agent_runtime, human_collaboration=None):
    string = {"type": "string", "minLength": 1, "maxLength": 1024}
    selection_item = {
        "type": "object",
        "properties": {
            "version_ref": string,
            "path": {"type": ["string", "null"], "minLength": 1, "maxLength": 4096},
        },
        "required": ["version_ref"],
        "additionalProperties": False,
    }
    schemas = {
        "register": (
            {
                "semantic_key": string,
                "name": string,
                "source": string,
                "meaning": {"type": "string", "minLength": 1, "maxLength": 65536},
                "processing": {"type": "string", "maxLength": 65536},
                "source_environment_refs": {
                    "type": "array",
                    "maxItems": 64,
                    "items": {"type": "string"},
                },
                "metadata": {"type": "object"},
                "selections": {
                    "type": "array",
                    "maxItems": 256,
                    "items": selection_item,
                },
            },
            ["semantic_key", "name", "meaning", "source"],
        ),
        "reference": (
            {
                "environment_ref": string,
                "question_ref": string,
                "research_ref": string,
                "purpose": {"type": "string", "maxLength": 65536},
            },
            ["environment_ref", "question_ref"],
        ),
    }
    descriptions = {
        "register": (
            "登记当前 Quest 可复用的单层不可变 Environment 快照（作用场：提供执行前提、物理或虚拟规律、"
            "外部接入渠道或有状态交互反馈的载体；静态观测样本请改用 datasets.register）。"
            "source 必填，写真实来源、持久路径、安装/服务位置或设备设施身份与位置；metadata 保留能力和已知条件。"
            "selections 可选（0..256 项，允许空数组支撑物理实体/远程服务），统一传 {version_ref, path?}，"
            "系统门后自动恢复 RM 权威绑定，无需手抄底层资产绑定或 64 位哈希。"
            "纯同类型多父血缘传 source_environment_refs（0..64 个唯一 environment_* 短号，按集合内容寻址去重使顺序无关）"
            "与可选 processing 说明演进/适配过程；相同内容自动复用，不同内容形成新 environment_ref，旧引用不漂移。"
        ),
        "reference": (
            "关联当前 Quest 的 Question 对已知精确 Environment 快照的用途，research_ref 可关联本 Quest 已有 Baseline/Variant/VariantRun 等实际工作。"
            "可引用其他 Quest 的环境；其每个数字绑定须已在当前 Quest 正式接纳，无数字绑定的设备设施可直接引用。"
            "成功引用后本 Quest 可发现和读取该快照。用途记录不表示资源已可用、权限已授予或运行条件已更改。"
        ),
    }

    def effect(context, arguments, action, reconcile):
        try:
            key = context.environment_effect_key(arguments["effect_id"])
            if reconcile:
                _scope(agent_runtime, context, reconcile=True)
                result = graph.reconcile_environment_operation(operation=action, idempotency_key=key)
                return {
                    "status": "not_found" if result is None else "accepted",
                    "result": _public_env(result, action=action),
                }
            scope = _scope(agent_runtime, context)
            payload = {name: value for name, value in arguments.items() if name != "effect_id"}
            if action == "register":
                payload["quest_ref"] = scope["quest_ref"]

            def effect_scope():
                current = _scope(agent_runtime, context)
                if current["quest_ref"] != scope["quest_ref"]:
                    raise OwnerConflict("environment_quest_scope_invalid")
                if action == "reference":
                    question = graph.query_question_history_by_ref(payload["question_ref"])
                    if question is None or question.quest_ref != current["quest_ref"]:
                        raise OwnerConflict("environment_question_scope_invalid")
                    graph.verify_environment_quest_scope(
                        payload["environment_ref"], quest_ref=current["quest_ref"]
                    )

            handler = graph.register_environment if action == "register" else graph.reference_environment
            result = handler(**payload, idempotency_key=key, effect_scope=effect_scope)
            return {"status": "accepted", "result": _public_env(result, action=action)}
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    def read(context, arguments, page):
        from meta_research.owners.resource_snapshots import read_snapshot_drawer_view
        from meta_research.semantic_owner_gateway import _slim_snapshot_page_card

        try:
            arguments = dict(arguments)
            source_quest_ref = arguments.pop("source_quest_ref", None)
            quest_ref = _reading_quest(
                agent_runtime,
                context,
                source_quest_ref=source_quest_ref,
                human_collaboration=human_collaboration,
            )
            if page:
                result = graph.query_environments(**arguments, quest_ref=quest_ref)
                if result.get("kind") == "register":
                    items = [_slim_snapshot_page_card(item, kind="environment", source_quest_ref=source_quest_ref) for item in result["items"]]
                else:
                    items = [_public_env(item, source_quest_ref=source_quest_ref) for item in result["items"]]
                return {**result, "items": items}
            section = arguments.pop("section", "selections")
            offset = arguments.pop("offset", 0)
            limit = arguments.pop("limit", 20)
            query_revision = arguments.pop("query_revision", None)
            if len(arguments) != 1:
                raise OwnerConflict(
                    "environment_read_ref_invalid",
                    {
                        "fields": ["environment_ref", "environment_reference_ref"],
                        "message": "Expected exactly one Environment reference.",
                        "correction": "Pass environment_ref or environment_reference_ref, not both.",
                    },
                )
            field, ref = next(iter(arguments.items()))
            if field == "environment_ref":
                result = read_snapshot_drawer_view(
                    graph,
                    kind="environment",
                    ref=ref,
                    quest_ref=quest_ref,
                    section=section,
                    offset=offset,
                    limit=limit,
                    query_revision=query_revision,
                    source_quest_ref=source_quest_ref,
                )
                return {"status": "not_found" if result is None else "accepted", "result": result}
            result = graph.query_environment_reference(ref, quest_ref=quest_ref)
            return {
                "status": "not_found" if result is None else "accepted",
                "result": _public_env(result, source_quest_ref=source_quest_ref),
            }
        except OwnerConflict as error:
            raise SemanticMcpError(error.code, error.details) from error

    operations = []
    for action, (properties, required) in schemas.items():
        name = "research_graph.environments." + action
        operations.append(
            SemanticOperation(
                semantic_operation_id=name,
                owning_module="research_graph",
                description=descriptions[action]
                + " Use effects.reconcile with this operation_id and effect_id if an acknowledgement is uncertain.",
                access_mode="effect",
                reconciliation_operation_id="effects.reconcile",
                input_schema={
                    "type": "object",
                    "properties": {
                        **properties,
                        "effect_id": {"type": "string", "minLength": 1, "maxLength": 128},
                        "notes": {"type": "string", "maxLength": 65536},
                    },
                    "required": ["effect_id", *required],
                    "additionalProperties": False,
                },
                output_schema={"type": "object"},
                handler=lambda context, arguments, action=action: effect(context, arguments, action, False),
            )
        )
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_graph.environments.page",
            owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "分页发现本 Quest 登记或使用的单层 Environment 快照（作用场）。query 为词法关键词检索（非语义向量，建议 2-5 核心词支持中英混杂，精确短语加 \"...\"，超 32 词取前 32 词；可与 question_ref 组合筛选）。"
                "卡片含拓扑 3 计数 {source_count, derived_count, reference_count} 与 source；主 reader 始终指向 research_graph.environments.read(section='selections')。"
                "用 offset/limit 续页（默认 20、上限 25，next_offset == null 判到底，total == 0 为无匹配）；可选 query_revision（qrev_）检测变更，version_stale 后省略重开。"
                "注意：此处仅含已转正的正式 RG 快照；Target 刚交付尚未转正的 E1 候选请查 Target 结果卡，转正用 research_graph.candidates.promote。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "source_quest_ref": string,
                    "query": {"type": "string", "maxLength": 1024, "description": "词法关键词检索（非语义向量）；建议 2-5 核心词支持中英混杂；精确短语/标识符加 \"...\"；仅搜已接纳记录；超 32 词取前 32 词。"},
                    "semantic_key": string,
                    "environment_ref": string,
                    "question_ref": string,
                    "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_LIST_PAGE_LIMIT,
                        "default": DEFAULT_LIST_PAGE_LIMIT,
                    },
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: read(context, arguments, True),
        )
    )
    operations.append(
        SemanticOperation(
            semantic_operation_id="research_graph.environments.read",
            owning_module="research_graph",
            description=(
                "Companion may select another HC-authorized source_quest_ref for reading; carry that selector when following returned readers. "
                "Read one exact single-layer Environment snapshot with 3 symmetric paginated drawers: "
                "section='selections' (default) | 'references' | 'derived'. "
                "Header carries source_count, Quest-authorized sources[], and counts={selections, references, derived}. "
                "Missing or cross-Quest ref returns {status:'not_found', result:null}. On version_stale, omit query_revision and restart at offset=0."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "source_quest_ref": string,
                    "environment_ref": string,
                    "environment_reference_ref": string,
                    "section": {"type": "string", "enum": ["selections", "references", "derived"], "default": "selections"},
                    "offset": {"type": "integer", "minimum": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_PAGE_LIMIT, "default": DEFAULT_LIST_PAGE_LIMIT},
                    "query_revision": {"type": "string", "pattern": QUERY_REVISION_PATTERN},
                },
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=lambda context, arguments: read(context, arguments, False),
        )
    )
    return tuple(operations)
