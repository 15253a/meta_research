from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator
import pytest

from meta_research import bundle_contract, bundle_output_assembly, idea_contract, plan_contract, reasoning_contract
from meta_research import bundle_skill, idea_skill, plan_skill, reasoning_skill, target_execution_contract, target_run_finalizer
from meta_research.composition import OperatorAttestedPowerInhibitor, build_production_runtime
from meta_research.owners.common import canonical_hash
from meta_research.paths import prepare_data_root
from meta_research.recorder_sources import READ_SOURCE
from meta_research.root_capabilities import (
    _RESEARCH_GRAPH_WRITE_OPERATION_IDS,
    root_capability_profile,
)
from meta_research.semantic_mcp import (
    TOOL_DISCOVERY_OPERATION_IDS,
    _CATALOG_DEFAULT_HIDDEN_OPERATION_IDS,
)
from meta_research.semantic_owner_gateway import ROOT_AGENT_SEMANTIC_OPERATION_IDS
from meta_research.work_material_contract import CREATION_MATERIAL_OPERATION_IDS

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "src/meta_research/skills"

_FENCED_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_LINK_RE = re.compile(r"\]\(([^)]+)\)")
_NS_TOOL_RE = re.compile(
    r"`((?:effects|research_graph|research_memory|research_workspace|"
    r"agent_runtime|advancement_engine|human_collaboration|human_guidance|"
    r"human_interaction|human_request|assistant|tools|timeline|recorder_sources)"
    r"\.[a-z0-9_.*]+|deepfetch_source_action)`"
)
_RECONCILE_RE = re.compile(r"([a-z0-9_.]+\.reconcile)\b")
_RETIRED_TOKENS = (
    "ExhaustionProposal",
    "evidence_reuse_set",
    "plan_candidate.json",
    "measurement_unit_key",
    "held_fixed_slots",
    "exhaustion_assessment",
    "bundle_exhaustion",
    "remaining_experiment_keys",
    "next_scan_seconds",
    'offset_unit="chars"',
)
_GATE_C_FILES = {
    "idea": SKILLS_ROOT / "idea_stage/references/contract.md",
    "plan": SKILLS_ROOT / "plan_stage/references/contract.md",
    "bundle": SKILLS_ROOT / "bundle_stage/references/contract.md",
    "target": SKILLS_ROOT / "target-execution/references/formal-work.md",
    "reasoning": SKILLS_ROOT / "reasoning_stage/references/contract.md",
}


def _all_skill_markdown_files() -> list[Path]:
    return sorted(SKILLS_ROOT.rglob("*.md"))


def _ten_role_grants() -> dict[str, set[str]]:
    grants = {role: set(ops) for role, ops in ROOT_AGENT_SEMANTIC_OPERATION_IDS.items()}
    grants["creation"] = {
        *TOOL_DISCOVERY_OPERATION_IDS,
        *CREATION_MATERIAL_OPERATION_IDS,
        "effects.reconcile",
        "research_memory.creation_basis.read",
        "research_memory.content.read",
    }
    grants["recorder"] = {READ_SOURCE}
    return grants


def _extract_gate_c_example(stage: str) -> dict[str, object]:
    text_body = _GATE_C_FILES[stage].read_text(encoding="utf-8")
    pattern = re.compile(
        rf"<!--\s*gate-c:\s*{re.escape(stage)}\s*-->\s*```json\s*([\s\S]*?)```"
    )
    match = pattern.search(text_body)
    assert match is not None, f"Missing <!-- gate-c: {stage} --> block in {_GATE_C_FILES[stage]}"
    return json.loads(match.group(1))


def test_gate_a_all_44_skill_markdown_relative_links_exist() -> None:
    files = _all_skill_markdown_files()
    assert len(files) == 44, f"Expected 44 skill markdown files, found {len(files)}"
    broken: list[str] = []
    skills_resolved = SKILLS_ROOT.resolve()
    for md_path in files:
        cleaned = _FENCED_BLOCK_RE.sub("", md_path.read_text(encoding="utf-8"))
        for lineno, line in enumerate(cleaned.splitlines(), 1):
            for target in _LINK_RE.findall(line):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel = target.partition("#")[0]
                dest = (md_path.parent / rel).resolve()
                if not dest.exists() or (dest != skills_resolved and skills_resolved not in dest.parents):
                    broken.append(f"{md_path.relative_to(SKILLS_ROOT).as_posix()}:{lineno} -> {target}")
    assert broken == [], f"Broken relative markdown links: {broken}"


def test_gate_b1_production_composition_and_role_permission_redlines(tmp_path: Path) -> None:
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "gate-b"),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        probes = set(_CATALOG_DEFAULT_HIDDEN_OPERATION_IDS)
        gateway_ops = set(runtime.harnesses._gateway._operations)
        live_47 = (gateway_ops - probes) | {READ_SOURCE}
        assert len(live_47) == 47, f"Expected 47 live business operations, got {len(live_47)}"
        assert READ_SOURCE == "recorder_sources.read"

        grants = _ten_role_grants()
        assert len(grants) == 10

        companion_forbidden_writes = {
            "human_request.open",
            "human_guidance.feedback",
            "research_graph.quest_goal.evolve",
            "research_graph.question_relations.record",
            "research_memory.assets.intake",
            "research_workspace.materials.copy",
            "agent_runtime.acquisition.request",
            *_RESEARCH_GRAPH_WRITE_OPERATION_IDS,
        }
        assert grants["companion"].isdisjoint(companion_forbidden_writes)

        target_forbidden = {
            *_RESEARCH_GRAPH_WRITE_OPERATION_IDS,
            "research_memory.assets.intake",
            "research_graph.question_relations.record",
            "research_memory.stage_context.read",
        }
        assert grants["target"].isdisjoint(target_forbidden)

        assert grants["idea"] == grants["plan"] == grants["bundle"] == grants["reasoning"]

        retired_ops = {
            "human_request.read",
            "timeline.sources.read",
            "research_memory.evidence.read",
            "research_memory.notes.read",
        }
        for role, role_ops in grants.items():
            assert role_ops.isdisjoint(probes), f"{role} granted internal probes"
            assert role_ops.isdisjoint(retired_ops), f"{role} granted retired ops"
            assert not any(op.endswith(".reconcile") and op != "effects.reconcile" for op in role_ops)
            assert role_ops <= live_47, f"{role} has uncatalogued ops: {role_ops - live_47}"
    finally:
        runtime.close()


def test_gate_b2_markdown_backticked_tools_exist_and_main_skills_within_role_grants(
    tmp_path: Path,
) -> None:
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "gate-b2"),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        probes = set(_CATALOG_DEFAULT_HIDDEN_OPERATION_IDS)
        live_47 = (set(runtime.harnesses._gateway._operations) - probes) | {READ_SOURCE}
    finally:
        runtime.close()
    allowed_all = live_47 | {"tools.call"}

    for md_path in _all_skill_markdown_files():
        text_body = md_path.read_text(encoding="utf-8")
        for tok in _NS_TOOL_RE.findall(text_body):
            if tok.endswith(".*"):
                continue
            assert tok in allowed_all, f"Unknown backticked tool {tok} in {md_path.relative_to(SKILLS_ROOT)}"

    grants = _ten_role_grants()
    role_main_skills = {
        "idea": SKILLS_ROOT / "idea_stage/SKILL.md",
        "plan": SKILLS_ROOT / "plan_stage/SKILL.md",
        "bundle": SKILLS_ROOT / "bundle_stage/SKILL.md",
        "target": SKILLS_ROOT / "target-execution/SKILL.md",
        "reasoning": SKILLS_ROOT / "reasoning_stage/SKILL.md",
        "deepfetch": SKILLS_ROOT / "deepfetch_v4/SKILL.md",
        "recorder": SKILLS_ROOT / "research-recorder/SKILL.md",
        "companion": SKILLS_ROOT / "companion-work.md",
    }
    for role, skill_path in role_main_skills.items():
        allowed_role = grants[role] | {"tools.call"}
        for tok in _NS_TOOL_RE.findall(skill_path.read_text(encoding="utf-8")):
            if tok.endswith(".*"):
                continue
            assert tok in allowed_role, f"{skill_path.relative_to(SKILLS_ROOT)} references {tok} outside {role} grant"


def test_gate_b3_markdown_retired_terms_and_per_op_reconcile_zero() -> None:
    hits: list[str] = []
    for md_path in _all_skill_markdown_files():
        rel = md_path.relative_to(SKILLS_ROOT).as_posix()
        text_body = md_path.read_text(encoding="utf-8")
        for m in _RECONCILE_RE.findall(text_body):
            if m != "effects.reconcile":
                hits.append(f"{rel}: {m}")
        for token in _RETIRED_TOKENS:
            if token in text_body:
                hits.append(f"{rel}: {token}")
    assert hits == [], f"Retired tokens or per-op reconcile found in skill docs: {hits}"


def test_gate_c_stage_minimal_examples_pass_wire_schema_and_validators(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Idea
    idea_raw = _extract_gate_c_example("idea")
    idea_schema = idea_skill._compile_codex_output_schema(
        idea_skill._outcome_envelope_schema("q:1", "cp:1")
    )
    Draft202012Validator(idea_schema).validate(idea_raw)
    outcome_env = idea_raw["outcome"]
    assert isinstance(outcome_env, dict)
    idea_assembled = {
        "kind": outcome_env["kind"],
        "question_ref": "q:1",
        "context_pack_ref": "cp:1",
        **outcome_env["payload"],
    }
    idea_contract.validate_idea_outcome(
        idea_assembled,
        question_ref="q:1",
        context_pack_ref="cp:1",
        accepted_evidence_refs=set(),
    )

    # 2. Plan
    plan_raw = _extract_gate_c_example("plan")
    base_plan_req = plan_skill._schema_template_request()
    plan_req = replace(
        base_plan_req,
        context_pack_hash=canonical_hash(base_plan_req.context_pack),
        accepted_idea_set={
            "kind": "IdeaSet",
            "question_ref": base_plan_req.question_ref,
            "candidates": [{"candidate_key": "__idea_ref__"}],
        },
    )
    plan_schema = plan_skill._compile_codex_output_schema(
        plan_skill._plan_envelope_schema(plan_req)
    )
    Draft202012Validator(plan_schema).validate(plan_raw)
    plan_assembled = plan_skill._with_derived_answer_contract_hash(plan_raw["plan"], plan_req)
    plan_contract.validate_plan_document(
        plan_assembled,
        question_ref=plan_req.question_ref,
        idea_set_ref=plan_req.idea_set_ref,
        context_pack_ref=plan_req.context_pack_ref,
        context_pack_hash=plan_req.context_pack_hash,
        accepted_idea_set=plan_req.accepted_idea_set,
        evidence_by_ref={},
        evidence_reference_revision=0,
    )

    # 3. Bundle
    bundle_raw = _extract_gate_c_example("bundle")
    base_bundle_req = bundle_skill._schema_template_request()
    bundle_plan_doc = {
        **plan_assembled,
        "experiment_briefs": [
            {**plan_assembled["experiment_briefs"][0], "experiment_key": "__experiment__"}
        ],
    }
    bundle_ctx = {
        **base_bundle_req.context_pack,
        "accepted_formal_plan_binding": {
            "formal_plan_ref": base_bundle_req.formal_plan_ref,
            "plan_document": bundle_plan_doc,
        },
    }
    bundle_req = replace(
        base_bundle_req,
        plan_document=bundle_plan_doc,
        context_pack=bundle_ctx,
        context_pack_hash=canonical_hash(bundle_ctx),
    )
    raw_bundle_schema = bundle_skill._target_plan_envelope_schema(bundle_req)
    bundle_schema = bundle_skill._compile_codex_output_schema(raw_bundle_schema)
    Draft202012Validator(bundle_schema).validate(bundle_raw)
    bundle_unwrapped = idea_skill._unwrap_codex_root_output(bundle_raw, raw_bundle_schema)
    bundle_decoded = idea_skill._decode_codex_provider_output(bundle_unwrapped, raw_bundle_schema)
    bundle_assembled = bundle_output_assembly.assemble_bundle_primary(
        bundle_decoded,
        bundle_req.plan_document,
        formal_plan_ref=bundle_req.formal_plan_ref,
        context_pack_ref=bundle_req.context_pack_ref,
        context_pack_hash=bundle_req.context_pack_hash,
    )
    bundle_contract.validate_target_plan(
        bundle_assembled["target_plan"],
        formal_plan_ref=bundle_req.formal_plan_ref,
        context_pack_ref=bundle_req.context_pack_ref,
        context_pack_hash=bundle_req.context_pack_hash,
        plan_document=bundle_req.plan_document,
    )

    # 4. Target
    target_raw = _extract_gate_c_example("target")
    target_ws = tmp_path / "target-ws"
    (target_ws / "outputs/literature").mkdir(parents=True, exist_ok=True)
    (target_ws / "outputs/literature/paper-notes.md").write_text(
        "# Notes\nVerified baseline bound.\n", encoding="utf-8"
    )
    (target_ws / "outputs/result.json").write_text(json.dumps(target_raw), encoding="utf-8")
    monkeypatch.chdir(target_ws)
    assert (
        target_execution_contract.main(
            [
                "--check-result",
                json.dumps(
                    {
                        "protocol_version_ref": "proto-1",
                        "required_metric_keys": [],
                        "optional_metric_keys": [],
                        "result_schema_ref": "result-schema-v1",
                    }
                ),
            ]
        )
        == 0
    )
    target_validation = target_execution_contract.validate_target_result_draft_core(
        target_raw,
        max_document_bytes=target_run_finalizer.TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
    )
    assert target_validation.issues == ()
    target_run_finalizer._parse_result_document_value(target_raw)

    # 5. Reasoning
    reasoning_raw = _extract_gate_c_example("reasoning")
    budget_rev = "a" * 64
    reasoning_req = replace(
        reasoning_skill._schema_template_request(),
        research_time_budget_revision=budget_rev,
        research_time_snapshot={
            "quest_ref": "__quest_ref__",
            "budget_revision": budget_rev,
            "observed_at": 120.0,
            "status": "running",
            "accuracy": "exact",
            "used_seconds": 60.0,
            "remaining_seconds": 540.0,
            "overrun_seconds": None,
            "unknown_intervals": [],
        },
    )
    raw_reasoning_schema = reasoning_skill._reasoning_primary_output_schema(reasoning_req)
    reasoning_schema = reasoning_skill._compile_codex_output_schema(raw_reasoning_schema)
    Draft202012Validator(reasoning_schema).validate(reasoning_raw)
    reasoning_unwrapped = idea_skill._unwrap_codex_root_output(reasoning_raw, raw_reasoning_schema)
    reasoning_decoded = idea_skill._decode_codex_provider_output(
        reasoning_unwrapped, raw_reasoning_schema
    )
    reasoning_assembled = reasoning_skill._assemble_reasoning_output(
        reasoning_req, reasoning_decoded
    )
    reasoning_contract.validate_reasoning_stage_output(
        reasoning_assembled,
        frozen_evidence_closure=list(reasoning_req.frozen_evidence_closure),
        frozen_research_context=reasoning_req.context_pack["research_context"],
    )


def test_gate_c_reasoning_turn1_developer_instructions_include_d25_s11() -> None:
    argv = root_capability_profile("reasoning").codex_arguments(
        entry_path="initial",
        output_language="zh",
    )
    developer = next(
        json.loads(arg.split("=", 1)[1])
        for arg in argv
        if arg.startswith("developer_instructions=")
    )
    for token in ("affirmed", "denied", "uncertain", "insufficient_evidence", "claim=null", "missing_evidence"):
        assert token in developer, f"Reasoning turn-1 developer_instructions missing D2.5-S11 {token!r}"
