"""Exercise the shipped Root/Stage guidance and its available resource tools."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from meta_research.bundle_skill import _bundle_skill_resources
from meta_research.idea_skill import _idea_skill_resources
from meta_research.plan_skill import _plan_skill_resources
from meta_research.reasoning_skill import _reasoning_skill_resources
from meta_research.root_capabilities import (
    ROOT_AGENT_KINDS,
    ROOT_CAPABILITY_ENTRY_PATHS,
    root_capability_profile,
)
from meta_research.semantic_owner_gateway import ROOT_AGENT_SEMANTIC_OPERATION_IDS
from meta_research.target_execution_contract import target_execution_skill_text


def _root_instructions(root_kind, entry_path="initial"):
    argv = root_capability_profile(root_kind).codex_arguments(entry_path=entry_path)
    encoded = next(value.split("=", 1)[1] for value in argv
                   if value.startswith("developer_instructions="))
    return json.loads(encoded)


def _root_reference(root_kind, name, entry_path="initial"):
    instructions = _root_instructions(root_kind, entry_path)
    assert f"references/{name}" in instructions
    match = re.search(r"^Shared reference root: (.+)$", instructions, re.MULTILINE)
    assert match, "reference pointers must identify the installed package root"
    root = Path(match.group(1))
    assert root.is_absolute()
    body = (root / "references" / name).read_text(encoding="utf-8")
    assert body.strip() and body not in instructions
    return body


def _delivered_stage_resources(tmp_path, load_resources):
    from test_public_guidance_delivery import _developer
    from test_root_capability_floor import _invoke_root_without_tool_activity

    root_kind = {
        _idea_skill_resources: "idea",
        _plan_skill_resources: "plan",
        _bundle_skill_resources: "bundle",
        _reasoning_skill_resources: "reasoning",
    }[load_resources]
    resources = load_resources()
    _, argv = _invoke_root_without_tool_activity(tmp_path, root_kind=root_kind)
    developer = _developer(argv)
    source = Path(developer.split("Role skill source: ", 1)[1].splitlines()[0])
    assert source.read_text(encoding="utf-8") == resources["SKILL.md"]
    assert resources["SKILL.md"].strip() in developer
    return resources, source, developer


def _read_link(source, body, relative):
    assert f"]({relative})" in body
    path = (source.parent / relative.split("#", 1)[0]).resolve()
    return path, path.read_text(encoding="utf-8")


@pytest.mark.parametrize("root_kind", ROOT_AGENT_KINDS)
@pytest.mark.parametrize("entry_path", ROOT_CAPABILITY_ENTRY_PATHS)
def test_every_root_launch_pairs_six_discovery_entries_with_actual_tools(root_kind, entry_path):
    if root_kind == "acquisition":
        # Acquisition receives a concrete download task, not Cycle discovery duties.
        instructions = _root_instructions(root_kind, entry_path)
        assert "references/research-navigation.md" not in instructions
        assert "references/cycle-work.md" not in instructions
        human = _root_reference(root_kind, "human-guidance.md", entry_path)
        _root_reference(root_kind, "materials-and-custody.md", entry_path)
        assert "human_request.open" in human
        assert "human_request.open" in ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
        return
    if root_kind == "deepfetch":
        # DeepFetch receives a dedicated literature synthesis prompt (not Cycle six-entry navigation).
        instructions = _root_instructions(root_kind, entry_path)
        assert "references/research-navigation.md" not in instructions
        assert "references/cycle-work.md" not in instructions
        human = _root_reference(root_kind, "human-guidance.md", entry_path)
        _root_reference(root_kind, "materials-and-custody.md", entry_path)
        assert "human_request.open" in human
        available = ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
        for operation in (
            "research_graph.questions.page",
            "research_graph.literature.page",
            "human_interaction.read",
            "research_memory.content.read",
            "human_request.open",
        ):
            assert operation in available
        assert "human_request.read" not in available
        for operation in (
            "research_graph.baselines.page",
            "research_graph.datasets.page",
            "research_graph.environments.page",
        ):
            assert operation not in available
        return
    instructions = _root_reference(root_kind, "research-navigation.md", entry_path)
    available = ROOT_AGENT_SEMANTIC_OPERATION_IDS[root_kind]
    for operation in (
        "research_graph.questions.page",
        "research_graph.baselines.page",
        "research_graph.datasets.page",
        "research_graph.environments.page",
        "research_graph.literature.page",
        "human_interaction.read",
        "research_memory.content.read",
    ):
        assert operation in instructions
    for operation in (
        "research_graph.questions.page",
        "research_graph.literature.page",
        "human_interaction.read",
        "research_memory.content.read",
    ):
        assert operation in available
    assert "human_request.read" not in available
    if root_kind != "deepfetch":
        for operation in (
            "research_graph.baselines.page",
            "research_graph.datasets.page",
            "research_graph.environments.page",
        ):
            assert operation in available
    for operation in (
        "research_graph.environments.register",
        "research_graph.environments.reference",
    ):
        assert operation in instructions
        if root_kind in {"idea", "plan", "bundle", "reasoning"}:
            assert operation in available
        else:
            assert operation not in available
    assert "六入口" in instructions


@pytest.mark.parametrize("load_resources", (
    _idea_skill_resources,
    _plan_skill_resources,
    _bundle_skill_resources,
    _reasoning_skill_resources,
))
def test_shipped_stage_resources_route_shared_entry_rules_and_preserve_independent_review(tmp_path, load_resources):
    resources, source, developer = _delivered_stage_resources(tmp_path, load_resources)
    _, navigation = _read_link(source, resources["SKILL.md"], "../references/research-navigation.md")
    _, guidance = _read_link(source, resources["SKILL.md"], "../references/research-guidance.md")
    assert navigation == resources["references/research-navigation.md"]
    assert guidance == resources["references/research-guidance.md"]
    assert navigation not in developer and guidance not in developer
    assert "六入口" in navigation
    assert "research-navigation.md" in guidance
    assert "research_graph.environments.page" in navigation
    instructions = "\n".join(resources.values())
    assert "五入口" not in instructions
    assert "独立" in resources["SKILL.md"] or "子智能体" in resources["SKILL.md"]
    assert "独立审阅" in guidance or "独立子智能体" in guidance


@pytest.mark.parametrize("load_resources", (_bundle_skill_resources, _reasoning_skill_resources))
def test_shipped_handoff_guidance_carries_both_resource_candidates_and_checks_admission(tmp_path, load_resources):
    resources, source, developer = _delivered_stage_resources(tmp_path, load_resources)
    skill = resources["SKILL.md"]
    custody_path, custody = _read_link(source, skill, "../references/materials-and-custody.md")
    navigation_path, navigation = _read_link(custody_path, custody, "research-navigation.md")
    _, formal = _read_link(navigation_path, navigation, "../target-execution/references/formal-work.md")
    assert custody == resources["references/materials-and-custody.md"]
    assert navigation == resources["references/research-navigation.md"]
    assert custody not in developer and navigation not in developer and formal not in developer
    for term in (
        "candidates.datasets",
        "candidates.environments",
        "candidates.literature",
        "artifact_paths",
        "retained_artifacts",
    ):
        assert term in formal
    _, owner_ops = _read_link(source, skill, "references/owner-operations.md")
    assert owner_ops not in developer
    assert "research_graph.candidates.promote" in skill
    assert ("读回" in skill or "读回" in owner_ops) and (
        "登记" in skill or "接纳" in skill or "转正" in skill
    )


def test_target_candidate_pointer_reaches_the_packaged_formal_handoff(tmp_path):
    from test_public_guidance_delivery import _developer
    from test_root_capability_floor import _invoke_root_without_tool_activity

    instructions = target_execution_skill_text()
    source = Path(instructions.split("Skill source: ", 1)[1].splitlines()[0])
    skill = source.read_text(encoding="utf-8")
    _, argv = _invoke_root_without_tool_activity(tmp_path, root_kind="target")
    developer = _developer(argv)
    assert skill.strip() in developer
    assert "六入口" in _root_reference("target", "research-navigation.md")
    assert "outputs/result.json" in skill
    assert "references/formal-work.md" in instructions
    _, formal = _read_link(source, skill, "references/formal-work.md")
    assert formal not in developer and formal not in instructions
    for term in (
        "candidates.datasets",
        "candidates.environments",
        "candidates.literature",
        "artifact_paths",
        "retained_artifacts",
        "semantic_barrier",
    ):
        assert term in formal
