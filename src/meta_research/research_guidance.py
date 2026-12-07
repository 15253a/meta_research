"""Canonical packaged references, disclosed through role-scoped pointers."""
from __future__ import annotations

from importlib.resources import files
from pathlib import Path, PurePosixPath

from meta_research.owners.common import canonical_hash
from meta_research.resource_preparation import prepared_resource

SHARED_REFERENCE_NAMES = (
    "research-guidance.md", "human-guidance.md", "research-navigation.md",
    "cycle-work.md", "materials-and-custody.md",
)
SHARED_REFERENCE_PATHS = frozenset(f"references/{name}" for name in SHARED_REFERENCE_NAMES)

# Fixed POSIX package locator used solely for binding identity.  Two identical
# release copies installed under different real prefixes must share one
# execution identity, so hashed instruction text interpolates this logical
# locator instead of the deployment path.  Text actually delivered to the
# model keeps the real, readable absolute path from ``shared_reference_root``.
BINDING_SKILLS_ROOT = "/meta_research/skills"


def skills_location(
    *components: str, binding_identity_root: str | None = None
) -> str:
    """Return a skills location for either a binding hash or live instructions.

    ``components`` is a package-relative path (or its parts), never an absolute
    path: the live branch joins it onto ``shared_reference_root`` so the native
    filesystem spelling (including Windows separators) is preserved, while the
    binding branch joins it onto the fixed POSIX logical root.
    """
    relative = PurePosixPath(*components)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"skills location must be package-relative: {relative}")
    if binding_identity_root is None:
        return str(shared_reference_root().joinpath(*relative.parts))
    return str(PurePosixPath(binding_identity_root) / relative)


def role_skill_source(
    directory: str, *, binding_identity_root: str | None = None
) -> str:
    """Render the role ``SKILL.md`` locator, real or binding-logical."""
    return skills_location(directory, "SKILL.md", binding_identity_root=binding_identity_root)

CYCLE_ROLE_DIRECTORIES = {
    "idea": "idea_stage", "plan": "plan_stage", "bundle": "bundle_stage",
    "target": "target-execution", "reasoning": "reasoning_stage",
}


@prepared_resource
def cycle_role_skill_text(root_kind: str) -> str:
    """Share one prepared read between adapter binding and Harness delivery."""
    return (shared_reference_root() / CYCLE_ROLE_DIRECTORIES[root_kind] / "SKILL.md").read_text(encoding="utf-8")


@prepared_resource
def cycle_role_instructions(
    root_kind: str, *, binding_identity_root: str | None = None
) -> str:
    """Maintain the selected role method in Harness instructions, not turn data.

    ``binding_identity_root`` renders the same prose with the fixed logical
    package locator so an execution identity never depends on the deployment
    prefix.  Live instructions pass ``None`` and keep the real readable path.
    """
    directory = CYCLE_ROLE_DIRECTORIES.get(root_kind)
    if directory is None:
        return ""
    source = role_skill_source(directory, binding_identity_root=binding_identity_root)
    return (f"Role skill source: {source}\n"
            "Resolve role reference links relative to this source directory.\n"
            + cycle_role_skill_text(root_kind))


@prepared_resource
def target_role_reference_hash() -> str:
    """Bind Target's required references through its existing Harness profile.

    The other Cycle adapters already bind their complete role resource bundles.
    Target runs directly through the Harness, so its references belong here.
    """
    root = shared_reference_root() / "target-execution" / "references"
    return canonical_hash({name: (root / name).read_text(encoding="utf-8")
                           for name in ("formal-work.md", "data-preservation.md")})


@prepared_resource
def prepare_cycle_role_resources() -> None:
    """Prepare the shared role identity inside each adapter's resource boundary."""
    for root_kind in CYCLE_ROLE_DIRECTORIES:
        cycle_role_instructions(root_kind)
    target_role_reference_hash()


@prepared_resource
def shared_reference_root() -> Path:
    """Installed file root used by native tools, independent of their cwd."""
    return Path(__file__).with_name("skills").resolve()


@prepared_resource
def shared_reference_resources() -> dict[str, str]:
    package = files("meta_research.skills") / "references"
    return {f"references/{name}": (package / name).read_text(encoding="utf-8")
            for name in SHARED_REFERENCE_NAMES}


@prepared_resource
def shared_reference_bundle_hash() -> str:
    return canonical_hash({"references": shared_reference_resources(),
                           "writing": shared_writing_resources()})


@prepared_resource
def shared_writing_resources() -> dict[str, str]:
    """Bind the one shared method and its required references, never a Writing root."""
    root = shared_reference_root() / "writing-report"
    names = ("SKILL.md", "references/context-and-handoff.md", "references/scientific-writing.md",
             "references/report-writing.md", "references/paper-v1-advisory.md",
             "references/presentation-v1-advisory.md", "agents/openai.yaml")
    return {name: (root / name).read_text(encoding="utf-8") for name in names}


def shared_writing_instructions(
    root_kind: str, *, binding_identity_root: str | None = None
) -> str:
    if root_kind not in {*CYCLE_ROLE_DIRECTORIES, "companion"}:
        return ""
    # Validate all linked resources at the existing preparation boundary. A
    # missing installed reference must not silently select an older skill.
    shared_writing_resources()
    return ("\nShared writing skill source: "
            + skills_location("writing-report", "SKILL.md", binding_identity_root=binding_identity_root)
            + "\n写作或修改论文、报告、配套 PPT、提纲或局部稿件时，读取这份共用 writing-report Skill，"
            "按任务读取其中的文体、证据与交接参考；在当前任务、目录和权限内完成写作。"
            "正式文件需独立审阅、实际渲染及视觉检查；局部工作按请求范围检查。\n")


def companion_reference_instructions(
    root_kind: str, *, binding_identity_root: str | None = None
) -> str:
    if root_kind != "companion":
        return ""
    return ("\nCompanion role source: "
            + skills_location("companion-work.md", binding_identity_root=binding_identity_root)
            + "\nCreation role source: "
            + skills_location("first_creation", "SKILL.md", binding_identity_root=binding_identity_root)
            + "\n按本次业务分支读取并遵循相应主指导：日常交流及独立写作使用 Companion；"
            "创建理解、重评、首题单会话生成及 manual_question_creation 仅读取 first_creation 主文件按分支执行"
            "（常规首次摸底跳过参考文档、浅层快扫目录与入口说明后直接收敛；仅在重评、文献综合或 manual 窗口按条件读取对应参考）。"
            "解释系统运行、阶段成果或时间线摘要时，先从 Companion role source 读取当前主指导，"
            "再按其中入口核对相关流程规则和研究事实。"
            "续轮或压缩后缺少适用规则时从这些准确入口恢复；始终使用本次实际提供的响应 schema，"
            "manual 窗口可生成或重写完整六字段 Proposal 供人编辑，用户正式确认由原入口处理。\n")


def shared_reference_instructions(
    root_kind: str, *, binding_identity_root: str | None = None
) -> str:
    """Point native readers at the sole packaged source without inlining it.

    Only the structured package pointer is interpolated from
    ``binding_identity_root`` when hashing an execution identity; all prose
    stays byte-identical, and live rendering passes ``None``.
    """
    reference_root = skills_location(binding_identity_root=binding_identity_root)
    purposes = {
        "research-guidance.md": ("安排投入、持续会话或委派审阅", "判断研究价值、协作需要与连续工作"),
        "human-guidance.md": ("主动求助、接收指导或处理人类输入与材料", "把人的参与、指导与附带材料统一接入研究并保持协作连续性"),
        "research-navigation.md": ("发现积累、追溯依据或复用成果", "从六个研究视角理解过程、内容、用途与来源"),
        "cycle-work.md": ("阶段接续、建题、后继选题或正式目标演化", "处理问题发展、目标重审与实际工作衔接"),
        "materials-and-custody.md": ("读取挂载材料、加工副本、正式保管或了解工作区回收", "安排按需阅读、正式保管与生命周期"),
    }
    cycle_roles = {"idea", "plan", "bundle", "target", "reasoning"}
    names = SHARED_REFERENCE_NAMES
    if root_kind == "acquisition":
        return (
            f"Shared reference root: {reference_root}\n"
            f"公共参考直接位于 {reference_root}/references/ 下；文件内链接相对该文件。"
            "已有完整且有效的正文直接使用；按需读取与指定获取有关的部分。"
            "原件不可读时如实报告，不以其他版本替代。\n"
            f"- 需要人协助访问或收到回应时，直接读取 `{reference_root}/references/human-guidance.md` 的「主动发起与接续 HumanRequest」部分。\n"
            f"- 接收全文、核实文件、交付或整理持久工作区时，直接读取 `{reference_root}/references/materials-and-custody.md` 的「文档与读取位置」与「当前工作目录与回复材料」部分（无 Quest 时不具备 research_memory.content.read，仅可凭精确 request_ref + response_ref 经 human_interaction.read 读取回应；Acquisition 不具备 research_memory.assets.intake）。"
        )
    elif root_kind == "companion":
        purposes["cycle-work.md"] = ("解释阶段职责、跳过、轮次接续或目标变化", "理解研究流程，实际执行仍由对应研究角色承担")
    elif root_kind not in cycle_roles:
        names = tuple(name for name in names if name != "cycle-work.md")
    return (
        f"Shared reference root: {reference_root}\n"
        "公共参考中的 references/... 相对此安装目录；文件内链接相对该文件。"
        "已有完整且仍有效的正文时直接使用；触发相关工作时，通过原生文件工具读取对应部分。"
        "读取失败如实报告缺少的文件，不使用其他版本替代。\n"
        f"当前角色：{root_kind}。仅履行本角色及当前授权范围内的职责。"
        "Cycle 阶段提交、正式指导确认及目标演化规则仅适用于获得相应职责和工具的研究根；"
        "Acquisition 负责指定获取，Companion／Writing 按各自请求协作，不因此接管 Cycle。\n"
        + "\n".join(f"- **{purposes[name][0]}**：读取 `references/{name}`，{purposes[name][1]}。" for name in names)
        + shared_writing_instructions(root_kind, binding_identity_root=binding_identity_root)
        + companion_reference_instructions(root_kind, binding_identity_root=binding_identity_root)
    )
