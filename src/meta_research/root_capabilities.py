from __future__ import annotations

from pathlib import Path

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from meta_research.human_guidance import GUIDANCE_OPERATION_IDS
from meta_research.quest_goal import GOAL_OPERATION_IDS
from meta_research.codex_runtime import (
    CODEX_MODEL_REF, CODEX_REASONING_EFFORT,
    CODEX_COLLABORATION_MODE, RESEARCH_STAGES, SUPPORTED_CODEX_MODEL_REFS,
    codex_root_reasoning_preset,
)
from meta_research.owners.common import canonical_hash
from meta_research.system_prompt import RESEARCH_SYSTEM_PROMPT, research_system_prompt
from meta_research.research_guidance import (
    BINDING_SKILLS_ROOT,
    shared_reference_bundle_hash, shared_reference_instructions, cycle_role_instructions,
    skills_location, target_role_reference_hash,
)
from meta_research.resource_preparation import prepared_resource, resource_preparation


RootAgentKind = Literal[
    "deepfetch",
    "acquisition",
    "companion",
    "idea",
    "plan",
    "bundle",
    "target",
    "reasoning",
]

ROOT_AGENT_KINDS: tuple[RootAgentKind, ...] = (
    "deepfetch",
    "acquisition",
    "companion",
    "idea",
    "plan",
    "bundle",
    "target",
    "reasoning",
)

RootCapabilityEntryPath = Literal[
    "initial",
    "wake",
    "resume",
    "successor",
    "recovery",
]

ROOT_CAPABILITY_ENTRY_PATHS: tuple[RootCapabilityEntryPath, ...] = (
    "initial",
    "wake",
    "resume",
    "successor",
    "recovery",
)

ROOT_CAPABILITY_PROFILE_SCHEMA = "meta-research/root-capability-profile/v3"
ROOT_CAPABILITY_DIAGNOSTIC_SCHEMA = (
    "meta-research/root-capability-diagnostic/v1"
)
CODEX_FEATURE_INVENTORY_TIMEOUT_SECONDS = 2.0

ACQUISITION_SYSTEM_PROMPT = (
    "你负责指定文献的获取与文件核实。按本请求明确的访问模式、论文线索、保存位置和必要身份工作。"
    "使用实际获取工具，逐篇交付真实状态、准确路径、格式与失败原因；获取成功不代表科学理解。"
    "除内置下载脚本外，在当前访问模式允许范围内可直接使用原生 Shell 联网下载与文件校验命令"
    "（如 curl 与 Python PDF 核验），不受限于 MCP 目录。"
    "复用持久工作区及已验证路径，当前权限仍须有效；仅修复失效环节。"
    "需要人协助时调用 human_request.open 发出请求，以正式回执确认投递；"
    "收到回应后先沿原 effect_id 调用 effects.reconcile(operation_id='human_request.open', effect_id=...) 对账、读取回应再接续。"
    "结果未知先对账，已取得文件不重复下载。普通笔记保存适用条件与失败弯路，凭据不进入笔记。"
)

DEEPFETCH_SYSTEM_PROMPT = (
    "你负责 DeepFetch v4 文献证据梳理。按宿主确认的 literature_access_mode、请求范围与内联 Skill 自主完成发现、"
    "台账维护（scripts/papers.py）、全文获取（agent_runtime.acquisition.request）、独立 Reader 分派与 summary.md 综合。"
    "外部论文发现优先使用稳定低延迟的本地直连脚本（scripts/openalex.py、scripts/arxiv.py），"
    "减少对易波动服务端 web_search 的过度依赖（仅在 OpenReview 或网页补盲时使用 web_search），"
    "二者均不属于 MCP 工具；只要不是 provided_only 模式，严禁因 tools.catalog.page 未列出搜索工具而跳过外部联网发现。"
    "不要过度防御与在机械探查上空转：不反复查帮助信息、目录结构或重复执行已通过的自检；"
    "但对文献发现本身必须充分开展多角度广度检索（合理利用主动检索预算，覆盖经典基线、代表方法族、评测基准、近两年新进展与反证/局限，切勿仅跑 1–2 次查询就草率收手）。"
    "台账坚持“广度摘要图景 + 核心全文精读”两层结构：把筛选后有价值的全部相关论文以摘要/元数据条目登记进 papers.json（不限篇数，构建完整文献图景），再从中精选最关键的 ≤10 篇发起全文获取并交由独立 Reader 精读；"
    "切勿为了凑 completion=complete 而刻意丢弃有价值的仅摘要相关文献（保留仅摘要图景条目时按契约标 limited 并注明核心篇目已精读、其余保留摘要覆盖属完全正常预期）。"
    "区分元数据线索、已获取未读、Reader 完成理解与暂定推断；不越过独立 Reader 伪造全文结论，不擅自建题。"
    "遇到登录、验证码或缺失条件阻断必须挂起整会话时，调用 human_request.open 求助并立即让出控制权；"
    "human_request.open 或 agent_runtime.acquisition.request 等有副作用调用超时或结果未知时，"
    "一律沿原 effect_id 调用 effects.reconcile 核实（若返回 running 表示后台仍在获取，"
    "应短暂等待后再对账，切勿直接按 0 全文放弃），不盲目重发。"
    "仅在权限与证据完全具备时标记 complete；存在缺口、未读或 pending Reader 时如实标记 limited 或 honest_empty。"
)


def _deepfetch_shared_reference_instructions(
    *, binding_identity_root: str | None = None
) -> str:
    reference_root = skills_location(binding_identity_root=binding_identity_root)
    return (
        f"Shared reference root: {reference_root}\n"
        f"注意：公共参考直接位于 {reference_root}/references/（即 deepfetch_skill_root 的上一级，不在 deepfetch_v4/references/ 下）；"
        "切勿因目录层级混淆而用 find 扫描宿主机父目录或旧部署副本。仅履行 DeepFetch 角色及当前授权范围内的职责。\n"
        f"- **需要人协助或处理挂起恢复**：直接读取 `{reference_root}/references/human-guidance.md` 的主动求助与回执对账部分。\n"
        f"- **宿主机直读与材料保管边界**：直接读取 `{reference_root}/references/materials-and-custody.md` 的直读与保管部分。"
    )

# This is an availability floor, not a per-turn usage checklist.  A Root may
# choose none of these tools in a turn and still have a conforming launch.
ROOT_CAPABILITY_FLOOR = (
    "tool_inventory",
    "shell",
    "file_access",
    "semantic_mcp",
    "skill",
    "plugin",
    "hook",
    "subagent",
    "stream",
    "native_session",
    "fork",
    "steer",
    "interrupt",
    "resume",
    "web_search",
    "web_fetch",
)

_CODEX_ROOT_FEATURES = (
    "multi_agent",
    "plugins",
    "remote_plugin",
    "hooks",
)

CODEX_ROOT_FEATURE_INVENTORY_NAMES = (
    "hooks",
    "multi_agent",
    "plugins",
    "remote_plugin",
    "shell_tool",
    "skill_search",
    "unified_exec",
)

_RESEARCH_GRAPH_READ_OPERATION_IDS: tuple[str, ...] = (
    "research_graph.questions.page",
    "research_graph.question_history.read",
    "research_graph.question_relations.read",
    "research_graph.baselines.page",
    "research_graph.baselines.read",
    "research_graph.target_formal_results.read",
    "research_graph.formal_results.read",
    "research_graph.datasets.page",
    "research_graph.datasets.read",
    "research_graph.environments.page",
    "research_graph.environments.read",
    "research_graph.literature.page",
    "research_graph.literature.read",
    "research_memory.assets.page",
    "research_memory.assets.lifecycle",
)

_RESEARCH_GRAPH_WRITE_OPERATION_IDS: tuple[str, ...] = (
    "research_memory.assets.intake",
    "research_graph.datasets.register",
    "research_graph.datasets.register_version",
    "research_graph.datasets.reference",
    "research_graph.datasets.derive",
    "research_graph.environments.register",
    "research_graph.environments.reference",
    "research_graph.literature.register",
    "research_graph.literature.reference",
)

_CANDIDATE_PROMOTE_OPERATION_IDS: tuple[str, ...] = (
    "research_graph.candidates.promote",
)

_RESEARCH_ACQUISITION_OPERATION_IDS: tuple[str, ...] = (
    "agent_runtime.acquisition.request",
)

_DEEPFETCH_QUEST_ONLY_OPERATION_IDS: tuple[str, ...] = (
    "research_graph.questions.page",
    "research_graph.literature.page",
    "research_graph.literature.read",
)

_ACQUISITION_QUEST_ONLY_OPERATION_IDS: tuple[str, ...] = (
    "research_memory.content.read",
)

_STAGE_BASE_OPERATION_IDS: tuple[str, ...] = (
    "effects.reconcile",
    "human_request.open",
    "research_memory.creation_basis.read",
    "advancement_engine.research_time.read",
    *GUIDANCE_OPERATION_IDS,
    *GOAL_OPERATION_IDS,
    *_RESEARCH_GRAPH_READ_OPERATION_IDS,
    *_RESEARCH_ACQUISITION_OPERATION_IDS,
    "research_memory.research_notes.read",
)

_UPSTREAM_STAGE_OPERATION_IDS: tuple[str, ...] = (
    *_STAGE_BASE_OPERATION_IDS,
    "research_memory.stage_context.read",
    "research_graph.question_relations.record",
    *_RESEARCH_GRAPH_WRITE_OPERATION_IDS,
)

ROOT_ROLE_OPERATION_DELTAS: dict[RootAgentKind, tuple[str, ...]] = {
    "deepfetch": (
        "effects.reconcile",
        "human_request.open",
        "research_memory.creation_basis.read",
        "deepfetch_source_action",
        *_RESEARCH_ACQUISITION_OPERATION_IDS,
        "research_graph.questions.page",
        "research_graph.literature.page",
        "research_graph.literature.read",
    ),
    "acquisition": (
        "effects.reconcile",
        "human_request.open",
    ),
    "companion": (
        "assistant.content.generate",
        "research_memory.creation_basis.read",
        *(
            op
            for op in _RESEARCH_GRAPH_READ_OPERATION_IDS
        ),
    ),
    "idea": _UPSTREAM_STAGE_OPERATION_IDS,
    "plan": _UPSTREAM_STAGE_OPERATION_IDS,
    "bundle": (*_UPSTREAM_STAGE_OPERATION_IDS, *_CANDIDATE_PROMOTE_OPERATION_IDS),
    "target": (
        *_STAGE_BASE_OPERATION_IDS,
        "agent_runtime.target_run.progress",
        "assistant.content.generate",
    ),
    "reasoning": (*_UPSTREAM_STAGE_OPERATION_IDS, *_CANDIDATE_PROMOTE_OPERATION_IDS),
}

# Union of all per-role operations for structural reference. Each role channel
# only receives its own exact delta plus the 4 common read-only operations.
ALL_ROOT_ROLE_OPERATION_IDS: tuple[str, ...] = tuple(dict.fromkeys(
    operation_id
    for root_kind in ROOT_AGENT_KINDS
    for operation_id in ROOT_ROLE_OPERATION_DELTAS[root_kind]
))


@dataclass(frozen=True)
class RootCapabilityProfile:
    root_kind: RootAgentKind
    capabilities: tuple[str, ...] = ROOT_CAPABILITY_FLOOR
    multi_agent_enabled: bool = True
    web_search_mode: Literal["live"] = "live"
    model_ref: str = CODEX_MODEL_REF

    @resource_preparation
    def as_dict(self) -> dict[str, object]:
        return {
            "schema_ref": ROOT_CAPABILITY_PROFILE_SCHEMA,
            "capabilities": list(self.capabilities),
            "enabled_codex_features": list(_CODEX_ROOT_FEATURES),
            "multi_agent_enabled": self.multi_agent_enabled,
            "web_search_mode": self.web_search_mode,
            "research_system_prompt_hash": canonical_hash({
                "prompt": RESEARCH_SYSTEM_PROMPT,
                "acquisition_prompt": ACQUISITION_SYSTEM_PROMPT,
                "deepfetch_prompt": DEEPFETCH_SYSTEM_PROMPT,
                "references": shared_reference_bundle_hash(),
                "index": _shared_reference_index_hash(),
            }),
            "model_ref": self.model_ref,
            "cli_reasoning_preset": codex_root_reasoning_preset(self.model_ref),
            "effective_reasoning_effort": CODEX_REASONING_EFFORT,
            "collaboration_mode": CODEX_COLLABORATION_MODE,
        }

    @property
    def digest(self) -> str:
        return canonical_hash(self.as_dict())

    def codex_arguments(
        self,
        *,
        entry_path: RootCapabilityEntryPath = "initial",
        output_language: str = "zh",
    ) -> tuple[str, ...]:
        """Return the common real CLI switches owned by this profile.

        The entry path is validated but deliberately does not alter the
        capability configuration.  Role and lifecycle callers may add resource
        or side-effect authorization overlays, never remove ordinary tools.
        """

        if entry_path not in ROOT_CAPABILITY_ENTRY_PATHS:
            raise ValueError("root_capability_entry_path_invalid")
        if output_language not in {"zh", "en"}:
            raise ValueError("output_language_invalid")
        return tuple(
            value
            for feature in _CODEX_ROOT_FEATURES
            for value in ("--enable", feature)
        ) + (
            "--config",
            'web_search="live"',
            "--config",
            "developer_instructions=" + json.dumps(
                (ACQUISITION_SYSTEM_PROMPT + f"\n本回合输出语言：{output_language}。"
                 + ("直接使用英文" if output_language == "en" else "直接使用中文")
                 + "说明获取结果与待办；委派时传递同一语言要求，保留原文、代码和准确标识。\n\n"
                 + shared_reference_instructions(self.root_kind)
                 if self.root_kind == "acquisition"
                 else (
                     DEEPFETCH_SYSTEM_PROMPT + f"\n本回合输出语言：{output_language}。"
                     + ("直接使用英文" if output_language == "en" else "直接使用中文")
                     + "撰写面向用户的综述、进度与局限说明；委派时传递同一语言要求，保留原文、代码和准确 paper_id。\n\n"
                     + _deepfetch_shared_reference_instructions()
                     if self.root_kind == "deepfetch"
                     else research_system_prompt(output_language) + "\n\n"
                     + shared_reference_instructions(self.root_kind) + "\n\n"
                     + cycle_role_instructions(self.root_kind)
                 )), ensure_ascii=False
            ),
        )

    def runtime_bindings(self) -> tuple[str, ...]:
        return (
            "root-capability-floor:v3",
            f"codex-config:model_reasoning_effort={codex_root_reasoning_preset(self.model_ref)}",
            f"codex-effective:reasoning.effort={CODEX_REASONING_EFFORT}",
            f"codex-collaboration-mode:{CODEX_COLLABORATION_MODE}",
            "root-capability-profile:sha256:" + self.digest,
            "codex-config:features.hooks=true",
            "codex-config:features.multi_agent=true",
            "codex-config:features.plugins=true",
            "codex-config:features.remote_plugin=true",
            "codex-config:web_search=live",
            "file-access-enabled",
            "hooks-enabled",
            "native-session-controls-enabled",
            "native-subagent-enabled",
            "plugins-enabled",
            "semantic-mcp-configurable",
            "shell-tool-enabled",
            "skills-enabled",
            "stream-events-enabled",
            "tool-inventory-enabled",
            "web-fetch-enabled",
            # Retain the established binding vocabulary while all consumers
            # migrate to the canonical profile hash.
            "web-fetch-live",
            "web-search-live",
        )

    def public_diagnostics(
        self,
        *,
        entry_path: RootCapabilityEntryPath = "initial",
        available_capabilities: tuple[str, ...] = (),
        used_capabilities: tuple[str, ...] = (),
        usage_observed: bool = True,
        authorized_operation_ids: tuple[str, ...] = (),
        unavailable_capabilities: Mapping[str, str] | None = None,
        usage_evidence_refs: Mapping[str, tuple[str, ...]] | None = None,
        tool_inventory_evidence_refs: tuple[str, ...] = (),
        tool_inventory_names: tuple[str, ...] = (),
        provider_feature_inventory: Mapping[str, bool] | None = None,
        provider_feature_inventory_evidence_refs: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Expose observed availability, turn usage, and grants independently.

        A configured profile is not evidence that a provider actually exposed
        every facility.  Callers therefore supply positive inventory/use
        evidence and explicit unsupported facts; everything else remains
        ``availability_not_observed`` instead of being promoted to available.
        """

        unavailable = dict(unavailable_capabilities or {})
        evidence = dict(usage_evidence_refs or {})
        provider_features = dict(provider_feature_inventory or {})
        capability_set = set(self.capabilities)
        if (
            entry_path not in ROOT_CAPABILITY_ENTRY_PATHS
            or len(available_capabilities)
            != len(set(available_capabilities))
            or not set(available_capabilities) <= capability_set
            or len(used_capabilities) != len(set(used_capabilities))
            or not set(used_capabilities) <= capability_set
            or type(usage_observed) is not bool
            or not set(unavailable) <= capability_set
            or bool(set(available_capabilities) & set(unavailable))
            or bool(set(used_capabilities) & set(unavailable))
            or any(not code or len(code) > 128 for code in unavailable.values())
            or not set(evidence) <= capability_set
            or any(
                not isinstance(refs, tuple)
                or len(refs) != len(set(refs))
                or any(not ref or len(ref) > 512 for ref in refs)
                for refs in evidence.values()
            )
            or len(authorized_operation_ids)
            != len(set(authorized_operation_ids))
            or any(
                not operation_id or len(operation_id) > 256
                for operation_id in authorized_operation_ids
            )
            or len(tool_inventory_evidence_refs)
            != len(set(tool_inventory_evidence_refs))
            or any(
                not ref or len(ref) > 512
                for ref in tool_inventory_evidence_refs
            )
            or len(tool_inventory_names) != len(set(tool_inventory_names))
            or any(
                not name or len(name) > 256 for name in tool_inventory_names
            )
            or any(
                not isinstance(name, str)
                or not name
                or len(name) > 128
                or type(enabled) is not bool
                for name, enabled in provider_features.items()
            )
            or len(provider_feature_inventory_evidence_refs)
            != len(set(provider_feature_inventory_evidence_refs))
            or bool(provider_feature_inventory_evidence_refs)
            != bool(provider_features)
            or any(
                not ref or len(ref) > 512
                for ref in provider_feature_inventory_evidence_refs
            )
        ):
            raise ValueError("root_capability_diagnostic_invalid")
        used = set(used_capabilities)
        available = set(available_capabilities) | used
        return {
            "schema_ref": ROOT_CAPABILITY_DIAGNOSTIC_SCHEMA,
            "root_kind": self.root_kind,
            "entry_path": entry_path,
            "capability_profile_hash": self.digest,
            "availability": {
                capability: (
                    {
                        "status": "capability_unavailable",
                        "reason": {"code": unavailable[capability]},
                    }
                    if capability in unavailable
                    else (
                        {"status": "available"}
                        if capability in available
                        else {"status": "availability_not_observed"}
                    )
                )
                for capability in self.capabilities
            },
            "usage": {
                capability: {
                    "status": (
                        "used"
                        if capability in used
                        else (
                            "not_used"
                            if usage_observed
                            else "usage_not_observed"
                        )
                    ),
                    "evidence_refs": list(evidence.get(capability, ())),
                }
                for capability in self.capabilities
            },
            "side_effect_authorization": {
                "status": "operation_local",
                "operation_ids": list(authorized_operation_ids),
            },
            "tool_inventory": {
                "status": (
                    "observed"
                    if tool_inventory_evidence_refs or tool_inventory_names
                    else "not_reported"
                ),
                "evidence_refs": list(tool_inventory_evidence_refs),
                "names": list(tool_inventory_names),
            },
            # Codex exec JSONL does not expose the model-visible tool
            # list. Keep its real, separately probed feature inventory apart
            # from both tool inventory and turn usage instead of fabricating a
            # ``thread.started.tools`` event.
            "provider_feature_inventory": {
                "status": "observed" if provider_features else "not_reported",
                "evidence_refs": list(
                    provider_feature_inventory_evidence_refs
                ),
                "features": provider_features,
            },
        }


@prepared_resource
def _shared_reference_index_hash() -> str:
    # The capability floor is common to all roots; role-specific navigation is
    # part of that shared installation identity, not a new authorization.
    # Identity uses the fixed logical package locator, so identical release
    # copies under different real prefixes bind the same profile.  The model
    # still receives the actual readable absolute path through codex_arguments.
    return canonical_hash({
        "navigation": {
            kind: (
                _deepfetch_shared_reference_instructions(binding_identity_root=BINDING_SKILLS_ROOT)
                if kind == "deepfetch"
                else shared_reference_instructions(kind, binding_identity_root=BINDING_SKILLS_ROOT)
            )
            for kind in ROOT_AGENT_KINDS
        },
        "role_methods": {kind: cycle_role_instructions(
            kind, binding_identity_root=BINDING_SKILLS_ROOT) for kind in ROOT_AGENT_KINDS},
        "target_references": target_role_reference_hash(),
    })


def root_capability_profile(root_kind: RootAgentKind, model_ref: str = CODEX_MODEL_REF) -> RootCapabilityProfile:
    if root_kind not in ROOT_AGENT_KINDS:
        raise ValueError("root_agent_kind_invalid")
    return RootCapabilityProfile(root_kind=root_kind, model_ref=model_ref)


def parse_codex_feature_inventory(value: str) -> dict[str, bool] | None:
    """Parse the stable human-readable ``codex features list`` surface."""

    observed: dict[str, bool] = {}
    for raw_line in value.splitlines():
        fields = raw_line.split()
        if len(fields) < 3 or fields[-1] not in {"true", "false"}:
            continue
        name = fields[0]
        if name in CODEX_ROOT_FEATURE_INVENTORY_NAMES:
            observed[name] = fields[-1] == "true"
    if set(observed) != set(CODEX_ROOT_FEATURE_INVENTORY_NAMES):
        return None
    return {
        name: observed[name] for name in CODEX_ROOT_FEATURE_INVENTORY_NAMES
    }


def capabilities_from_codex_feature_inventory(
    features: Mapping[str, bool],
) -> tuple[set[str], dict[str, str]]:
    """Project provider feature facts without calling them tool inventory."""

    if not features:
        return set(), {}
    if set(features) != set(CODEX_ROOT_FEATURE_INVENTORY_NAMES) or any(
        type(enabled) is not bool for enabled in features.values()
    ):
        raise ValueError("codex_feature_inventory_invalid")
    # ``skill_search`` describes discovery, not whether the selected Skill
    # package itself reached the model-visible prompt. Preserve that fact in
    # the provider inventory but do not overclaim the broader ``skill`` floor.
    checks = {
        "shell": features["shell_tool"] or features["unified_exec"],
        "file_access": features["shell_tool"] or features["unified_exec"],
        "plugin": features["plugins"] and features["remote_plugin"],
        "hook": features["hooks"],
        "subagent": features["multi_agent"],
    }
    return (
        {capability for capability, enabled in checks.items() if enabled},
        {
            capability: f"codex_feature_{capability}_disabled"
            for capability, enabled in checks.items()
            if not enabled
        },
    )


def codex_feature_inventory_evidence_ref(
    *,
    profile: RootCapabilityProfile,
    entry_path: RootCapabilityEntryPath,
    provider_version: str,
    features: Mapping[str, bool],
) -> str:
    if entry_path not in ROOT_CAPABILITY_ENTRY_PATHS or not provider_version:
        raise ValueError("codex_feature_inventory_invalid")
    capabilities_from_codex_feature_inventory(features)
    return "harness_provider_feature_inventory:" + canonical_hash(
        {
            "provider_version": provider_version,
            "capability_profile_hash": profile.digest,
            "entry_path": entry_path,
            "features": dict(features),
        }
    )


def codex_feature_diagnostics(
    *,
    profile: RootCapabilityProfile,
    entry_path: RootCapabilityEntryPath,
    provider_version: str,
    feature_output: str | None,
    authorized_operation_ids: tuple[str, ...] = (),
    semantic_mcp_available: bool = False,
) -> dict[str, object]:
    """Build truthful pre-turn diagnostics from a real provider feature probe."""

    features = (
        None
        if feature_output is None
        else parse_codex_feature_inventory(feature_output)
    )
    if features is None:
        return profile.public_diagnostics(
            entry_path=entry_path,
            usage_observed=False,
            authorized_operation_ids=authorized_operation_ids,
        )
    available, unavailable = capabilities_from_codex_feature_inventory(
        features
    )
    if semantic_mcp_available:
        available.add("semantic_mcp")
    evidence_ref = codex_feature_inventory_evidence_ref(
        profile=profile,
        entry_path=entry_path,
        provider_version=provider_version,
        features=features,
    )
    return profile.public_diagnostics(
        entry_path=entry_path,
        available_capabilities=tuple(
            capability
            for capability in profile.capabilities
            if capability in available
        ),
        authorized_operation_ids=authorized_operation_ids,
        usage_observed=False,
        unavailable_capabilities=unavailable,
        provider_feature_inventory=features,
        provider_feature_inventory_evidence_refs=(evidence_ref,),
    )


def _is_sha256_hex(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(ch in "0123456789abcdef" for ch in value)
    )


def validate_root_capability_diagnostics(
    value: object,
    *,
    root_kind: RootAgentKind | None = None,
    allow_historical_profile_hash: bool = False,
) -> dict[str, object]:
    """Validate one diagnostic by reconstructing the canonical projection.

    Diagnostics are intentionally independent from provider/domain results, so
    the public sidecar needs its own strict validation boundary.  Rebuilding
    the document through ``public_diagnostics`` keeps availability, usage, and
    operation authorization separate instead of accepting an arbitrary dict.
    """

    if not isinstance(value, dict):
        raise ValueError("root_capability_diagnostic_invalid")
    observed_kind = value.get("root_kind")
    if (
        observed_kind not in ROOT_AGENT_KINDS
        or root_kind is not None
        and observed_kind != root_kind
        or set(value)
        != {
            "schema_ref",
            "root_kind",
            "entry_path",
            "capability_profile_hash",
            "availability",
            "usage",
            "side_effect_authorization",
            "tool_inventory",
            "provider_feature_inventory",
        }
    ):
        raise ValueError("root_capability_diagnostic_invalid")
    profile = root_capability_profile(observed_kind)

    observed_profile_hash = value.get("capability_profile_hash")
    if allow_historical_profile_hash:
        valid_profile_hash = _is_sha256_hex(observed_profile_hash)
    else:
        allowed_profile_hashes = {profile.digest}
        if observed_kind in RESEARCH_STAGES and observed_profile_hash not in allowed_profile_hashes:
            allowed_profile_hashes.update(root_capability_profile(observed_kind, model).digest
                                          for model in SUPPORTED_CODEX_MODEL_REFS if model != profile.model_ref)
        valid_profile_hash = (
            isinstance(observed_profile_hash, str)
            and observed_profile_hash in allowed_profile_hashes
        )
    entry_path = value.get("entry_path")
    availability = value.get("availability")
    usage = value.get("usage")
    authorization = value.get("side_effect_authorization")
    tool_inventory = value.get("tool_inventory")
    provider_inventory = value.get("provider_feature_inventory")
    if (
        value.get("schema_ref") != ROOT_CAPABILITY_DIAGNOSTIC_SCHEMA
        or not valid_profile_hash
        or entry_path not in ROOT_CAPABILITY_ENTRY_PATHS
        or not isinstance(availability, dict)
        or set(availability) != set(profile.capabilities)
        or not isinstance(usage, dict)
        or set(usage) != set(profile.capabilities)
        or not isinstance(authorization, dict)
        or set(authorization) != {"status", "operation_ids"}
        or authorization.get("status") != "operation_local"
        or not isinstance(authorization.get("operation_ids"), list)
        or not isinstance(tool_inventory, dict)
        or set(tool_inventory) != {"status", "evidence_refs", "names"}
        or tool_inventory.get("status") not in {"observed", "not_reported"}
        or not isinstance(tool_inventory.get("evidence_refs"), list)
        or not isinstance(tool_inventory.get("names"), list)
        or not isinstance(provider_inventory, dict)
        or set(provider_inventory)
        != {"status", "evidence_refs", "features"}
        or provider_inventory.get("status") not in {"observed", "not_reported"}
        or not isinstance(provider_inventory.get("evidence_refs"), list)
        or not isinstance(provider_inventory.get("features"), dict)
    ):
        raise ValueError("root_capability_diagnostic_invalid")

    available_capabilities: list[str] = []
    unavailable_capabilities: dict[str, str] = {}
    used_capabilities: list[str] = []
    usage_evidence_refs: dict[str, tuple[str, ...]] = {}
    usage_observed: bool | None = None
    for capability in profile.capabilities:
        availability_item = availability.get(capability)
        usage_item = usage.get(capability)
        if not isinstance(availability_item, dict) or not isinstance(
            usage_item, dict
        ):
            raise ValueError("root_capability_diagnostic_invalid")
        availability_status = availability_item.get("status")
        if availability_status == "available":
            if set(availability_item) != {"status"}:
                raise ValueError("root_capability_diagnostic_invalid")
            available_capabilities.append(capability)
        elif availability_status == "availability_not_observed":
            if set(availability_item) != {"status"}:
                raise ValueError("root_capability_diagnostic_invalid")
        elif availability_status == "capability_unavailable":
            reason = availability_item.get("reason")
            if (
                set(availability_item) != {"status", "reason"}
                or not isinstance(reason, dict)
                or set(reason) != {"code"}
                or not isinstance(reason.get("code"), str)
            ):
                raise ValueError("root_capability_diagnostic_invalid")
            unavailable_capabilities[capability] = reason["code"]
        else:
            raise ValueError("root_capability_diagnostic_invalid")

        if set(usage_item) != {"status", "evidence_refs"} or not isinstance(
            usage_item.get("evidence_refs"), list
        ):
            raise ValueError("root_capability_diagnostic_invalid")
        usage_status = usage_item.get("status")
        if usage_status == "used":
            used_capabilities.append(capability)
        elif usage_status == "not_used":
            if usage_observed is False:
                raise ValueError("root_capability_diagnostic_invalid")
            usage_observed = True
        elif usage_status == "usage_not_observed":
            if usage_observed is True:
                raise ValueError("root_capability_diagnostic_invalid")
            usage_observed = False
        else:
            raise ValueError("root_capability_diagnostic_invalid")
        usage_evidence_refs[capability] = tuple(usage_item["evidence_refs"])

    if usage_observed is None:
        usage_observed = True
    operation_ids = tuple(authorization["operation_ids"])
    inventory_evidence_refs = tuple(tool_inventory["evidence_refs"])
    inventory_names = tuple(tool_inventory["names"])
    provider_evidence_refs = tuple(provider_inventory["evidence_refs"])
    provider_features = provider_inventory["features"]
    try:
        expected = profile.public_diagnostics(
            entry_path=entry_path,
            available_capabilities=tuple(available_capabilities),
            used_capabilities=tuple(used_capabilities),
            usage_observed=usage_observed,
            authorized_operation_ids=operation_ids,
            unavailable_capabilities=unavailable_capabilities,
            usage_evidence_refs=usage_evidence_refs,
            tool_inventory_evidence_refs=inventory_evidence_refs,
            tool_inventory_names=inventory_names,
            provider_feature_inventory=provider_features,
            provider_feature_inventory_evidence_refs=provider_evidence_refs,
        )
    except (TypeError, ValueError) as error:
        raise ValueError("root_capability_diagnostic_invalid") from error
    # Reconstruct every field while preserving the actual historical identity.
    # The only exception is the exact reviewed before/current profile pair.
    expected["capability_profile_hash"] = observed_profile_hash
    if value != expected:
        raise ValueError("root_capability_diagnostic_invalid")
    return expected


def project_codex_post_turn_diagnostics(
    pre_turn: object,
    stdout: str,
    *,
    semantic_mcp_available: bool = False,
) -> dict[str, object]:
    """Merge a sealed pre-turn probe with actual Codex JSONL turn usage.

    Codex does not report a complete model-visible tool inventory.  This
    projector therefore preserves ``tool_inventory=not_reported`` while still
    publishing what the same provider Session demonstrably used.  A successful
    required MCP startup is availability evidence, never evidence of a call.
    """

    diagnostic = validate_root_capability_diagnostics(pre_turn)
    root_kind = diagnostic["root_kind"]
    profile = root_capability_profile(root_kind)
    entry_path = diagnostic["entry_path"]
    availability = diagnostic["availability"]
    authorization = diagnostic["side_effect_authorization"]
    tool_inventory = diagnostic["tool_inventory"]
    provider_inventory = diagnostic["provider_feature_inventory"]
    assert isinstance(availability, dict)
    assert isinstance(authorization, dict)
    assert isinstance(tool_inventory, dict)
    assert isinstance(provider_inventory, dict)

    available = {
        capability
        for capability, item in availability.items()
        if isinstance(item, dict) and item.get("status") == "available"
    }
    unavailable = {
        capability: str(item["reason"]["code"])
        for capability, item in availability.items()
        if isinstance(item, dict)
        and item.get("status") == "capability_unavailable"
        and isinstance(item.get("reason"), dict)
    }
    used: set[str] = set()
    evidence: dict[str, list[str]] = {
        capability: [] for capability in profile.capabilities
    }
    event_refs: list[str] = []
    terminal = False
    native_session_refs: list[str] = []
    for raw_line in stdout.splitlines():
        try:
            event = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            continue
        event_ref = "codex_turn_event:" + canonical_hash(event)
        event_refs.append(event_ref)
        event_type = event["type"]
        capabilities = _codex_event_capabilities(event)
        if event_type == "thread.started":
            thread_id = event.get("thread_id")
            if isinstance(thread_id, str) and thread_id:
                capabilities.add("native_session")
                native_session_refs.append(thread_id)
        if event_type == "turn.completed":
            terminal = True
        for capability in capabilities:
            if capability in evidence:
                used.add(capability)
                evidence[capability].append(event_ref)

    if terminal and len(event_refs) >= 2:
        used.add("stream")
        evidence["stream"].extend((event_refs[0], event_refs[-1]))
    if terminal and entry_path != "initial" and native_session_refs:
        used.add("resume")
        evidence["resume"].append(
            "codex_resume_entry:" + canonical_hash(
                {
                    "entry_path": entry_path,
                    "native_session_ref": native_session_refs[-1],
                }
            )
        )
    available.update(used)
    # Callers invoke this projector only after the provider operation returns.
    # A required MCP server therefore initialized successfully even if the
    # lossy JSONL omitted its terminal marker. This is availability, not use.
    if semantic_mcp_available:
        available.add("semantic_mcp")
    if entry_path != "initial":
        available.add("resume")
    unavailable = {
        capability: code
        for capability, code in unavailable.items()
        if capability not in available
    }
    projected = profile.public_diagnostics(
        entry_path=entry_path,
        available_capabilities=tuple(
            capability
            for capability in profile.capabilities
            if capability in available
        ),
        used_capabilities=tuple(
            capability for capability in profile.capabilities if capability in used
        ),
        usage_observed=terminal,
        authorized_operation_ids=tuple(authorization["operation_ids"]),
        unavailable_capabilities=unavailable,
        usage_evidence_refs={
            capability: tuple(dict.fromkeys(refs))
            for capability, refs in evidence.items()
        },
        tool_inventory_evidence_refs=tuple(tool_inventory["evidence_refs"]),
        tool_inventory_names=tuple(tool_inventory["names"]),
        provider_feature_inventory=provider_inventory["features"],
        provider_feature_inventory_evidence_refs=tuple(
            provider_inventory["evidence_refs"]
        ),
    )
    projected["capability_profile_hash"] = diagnostic["capability_profile_hash"]
    return projected


def _codex_event_capabilities(event: Mapping[str, object]) -> set[str]:
    event_type = event.get("type")
    lifecycle = {
        "thread.forked": "fork",
        "turn.steered": "steer",
        "turn.interrupted": "interrupt",
        "thread.resumed": "resume",
    }
    capabilities = (
        {lifecycle[event_type]}
        if isinstance(event_type, str) and event_type in lifecycle
        else set()
    )
    if event_type != "item.completed":
        return capabilities
    item = event.get("item")
    if not isinstance(item, dict):
        return capabilities
    item_type = str(item.get("type", "")).casefold()
    tool = str(item.get("tool", "")).casefold()
    server = str(item.get("server", "")).casefold()
    if item_type in {"command_execution", "bash", "shell"} or tool in {
        "bash",
        "shell",
        "exec_command",
    }:
        capabilities.add("shell")
    if item_type in {"file_change", "read", "write", "edit"} or tool in {
        "read",
        "write",
        "edit",
        "apply_patch",
    }:
        capabilities.add("file_access")
    if (
        item_type == "mcp_tool_call"
        and server == "meta_research"
        or item_type.startswith("mcp__meta_research__")
        or tool.startswith("mcp__meta_research__")
    ):
        capabilities.add("semantic_mcp")
    if item_type == "skill" or tool == "skill":
        capabilities.add("skill")
    if (
        item_type == "plugin"
        or tool == "plugin"
        or item_type.startswith("plugin__")
        or tool.startswith("plugin__")
    ):
        capabilities.add("plugin")
    if item_type == "hook" or tool == "hook":
        capabilities.add("hook")
    if item_type == "collab_tool_call" or tool in {
        "spawn_agent",
        "wait",
        "send_message",
        "followup_task",
        "interrupt_agent",
    }:
        capabilities.add("subagent")
    if item_type in {"web_search", "websearch"}:
        action = item.get("action")
        action_type = (
            str(action.get("type", "")).casefold()
            if isinstance(action, dict)
            else ""
        )
        query = item.get("query")
        if action_type == "search":
            capabilities.add("web_search")
        elif action_type in {"open", "open_page", "fetch"} or (
            action_type == "other"
            and isinstance(query, str)
            and (not query or query.startswith(("http://", "https://")))
        ):
            capabilities.add("web_fetch")
    elif item_type in {"web_fetch", "webfetch"} or tool in {
        "web_fetch",
        "webfetch",
    }:
        capabilities.add("web_fetch")
    return capabilities


def merge_root_capability_bindings(
    existing: tuple[str, ...], root_kind: RootAgentKind, model_ref: str = CODEX_MODEL_REF
) -> tuple[str, ...]:
    """Append the canonical floor without changing adapter-specific ordering."""

    merged = list(existing)
    for binding in root_capability_profile(root_kind, model_ref).runtime_bindings():
        if binding not in merged:
            merged.append(binding)
    return tuple(merged)


def root_operation_catalog(
    root_kind: RootAgentKind,
    *,
    common_operation_ids: tuple[str, ...],
    has_quest: bool = True,
) -> tuple[str, ...]:
    """Compose a Root grant from the common catalog and registered role tools.

    Every native Session receives the complete registered role catalog for its
    static channel admission context.  For pre-Quest DeepFetch/Acquisition runs
    (``has_quest=False``), Quest-dependent operations are statically excluded at
    issuance instead of hiding them dynamically per query.
    """

    if root_kind not in ROOT_AGENT_KINDS:
        raise ValueError("root_agent_kind_invalid")
    if (
        not common_operation_ids
        or len(common_operation_ids) != len(set(common_operation_ids))
        or any(
            not operation_id or len(operation_id) > 256
            for operation_id in common_operation_ids
        )
    ):
        raise ValueError("root_common_operation_catalog_invalid")
    delta = ROOT_ROLE_OPERATION_DELTAS[root_kind]
    overlap = set(common_operation_ids) & set(delta)
    if overlap:
        raise ValueError("root_operation_catalog_overlap")
    catalog = (*delta, *common_operation_ids)
    if not has_quest:
        excluded: tuple[str, ...] = ()
        if root_kind == "deepfetch":
            excluded = _DEEPFETCH_QUEST_ONLY_OPERATION_IDS
        elif root_kind == "acquisition":
            excluded = _ACQUISITION_QUEST_ONLY_OPERATION_IDS
        if excluded:
            excluded_set = set(excluded)
            catalog = tuple(op for op in catalog if op not in excluded_set)
    return catalog


__all__ = [
    "ROOT_AGENT_KINDS",
    "ROOT_CAPABILITY_DIAGNOSTIC_SCHEMA",
    "CODEX_FEATURE_INVENTORY_TIMEOUT_SECONDS",
    "ROOT_CAPABILITY_ENTRY_PATHS",
    "ROOT_CAPABILITY_FLOOR",
    "ROOT_CAPABILITY_PROFILE_SCHEMA",
    "ROOT_ROLE_OPERATION_DELTAS",
    "ALL_ROOT_ROLE_OPERATION_IDS",
    "RootAgentKind",
    "RootCapabilityEntryPath",
    "RootCapabilityProfile",
    "merge_root_capability_bindings",
    "root_capability_profile",
    "root_operation_catalog",
    "provided_only_cli_arguments",
]


def provided_only_cli_arguments(
    argv: list[str], *, writable_root: Path, resident_mcp: bool,
) -> list[str]:
    # Run host-directly while disabling integrated external search, browser,
    # and plugin tools for provided-only runs (not an OS network sandbox).
    result = list(argv)
    denied_features = {"hooks", "plugins", "remote_plugin", "apps", "browser_use",
                       "browser_use_external", "browser_use_full_cdp_access",
                       "in_app_browser", "computer_use", "image_generation", "shell_snapshot"}
    for feature in denied_features:
        for index in range(len(result) - 1):
            if result[index:index + 2] == ["--enable", feature]:
                result[index] = "--disable"
    overlay = ["--ignore-user-config", "--ignore-rules", "--add-dir", str(writable_root),
               "--config", 'web_search="disabled"']
    for feature in sorted(denied_features):
        if ["--disable", feature] not in [result[index:index + 2] for index in range(len(result) - 1)]:
            overlay.extend(["--disable", feature])
    if not resident_mcp:
        overlay.extend(["--config", "mcp_servers={}"])
    # Options precede the resume subcommand / stdin marker.
    position = result.index("resume") if "resume" in result else (len(result) - 1 if result[-1] == "-" else len(result))
    result[position:position] = overlay
    return result
