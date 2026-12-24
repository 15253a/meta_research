from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
import pytest

from meta_research import bundle_contract, bundle_output_assembly, creation_basis, idea_contract, plan_contract, reasoning_contract
from meta_research import bundle_skill, idea_skill, plan_skill, reasoning_skill, target_execution_contract, target_run_finalizer
from meta_research.composition import OperatorAttestedPowerInhibitor, build_production_runtime
from meta_research.creation_inputs import CreationAnchor
from meta_research.owners.common import canonical_hash
from meta_research.paths import prepare_data_root
from meta_research.recorder_sources import READ_SOURCE
from meta_research.root_capabilities import (
    ROOT_AGENT_KINDS,
    _RESEARCH_GRAPH_WRITE_OPERATION_IDS,
    root_capability_profile,
    root_operation_catalog,
)
from meta_research.semantic_mcp import _CATALOG_DEFAULT_HIDDEN_OPERATION_IDS
from meta_research.semantic_owner_gateway import ROOT_AGENT_COMMON_OPERATION_IDS
from meta_research.web import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "src/meta_research/skills"

_FENCED_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_BACKTICK_SPAN_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\]\(([^)]+)\)")
_NS_TOOL_RE = re.compile(
    r"\b((?:effects|research_graph|research_memory|research_workspace|"
    r"agent_runtime|advancement_engine|human_collaboration|human_guidance|"
    r"human_interaction|human_request|assistant|tools|timeline|recorder_sources)"
    r"(?:\.[a-z0-9_*]+)+|deepfetch_source_action)(?![A-Za-z0-9_.*])"
)
_RECONCILE_RE = re.compile(r"([a-z0-9_.]+\.reconcile)\b")
_RETIRED_TOKENS = (
    # 13 easily-missed retired terms (r9 Ticket #12a-3)
    "dataset_version_ref",
    "dataset_version",
    "datasets.register_version",
    "datasets.derive",
    "prior_env_ref",
    "question_relations",
    "answer_contract",
    "experiment_briefs",
    "ASSET_BINDING_SCHEMA",
    "result_state",
    "scan_complete",
    "snapshot_offset",
    "method_contract_hash",
    "reuse_refs",
    # Additional r9 retired terms
    "asset_binding",
    "scientific_disposition",
    "result_disposition",
    "next_cursor",
    "offset_unit",
    "details.correction",
    "expected_basis_hash",
    "expected_content_hash",
    # Pre-r9 legacy tokens
    "ExhaustionProposal",
    "evidence_reuse_set",
    "plan_candidate.json",
    "measurement_unit_key",
    "held_fixed_slots",
    "exhaustion_assessment",
    "bundle_exhaustion",
    "remaining_experiment_keys",
    "next_scan_seconds",
    # Retired 6-field Question wording (now 5 fields: 3 required + 2 optional)
    "Question 六字段",
    "accepted_question 六字段",
    "六字段 Proposal",
    "六字段研究问题",
    "six-field Question",
)
_ROUTES_SCHEMA_RE = re.compile(r'"routes"|`routes`|routes\[\]|\broutes\s*:')
_INTERNAL_DB_TABLE_RE = re.compile(r"\b(?:rg|rm|ar|hc|ae)_[a-z][a-z0-9_]+\b")
_HARDCODED_TOOL_COUNT_RE = re.compile(
    r"(?:\b\d{2,}\s*(?:tools|operations)\b"
    r"|(?:共|全部|合计)\s*\d{2,}\s*(?:个|项)?\s*(?:工具|操作|接口)"
    r"|\d{2,}\s*(?:个|项)\s*(?:MCP\s*)?(?:工具|操作|接口))"
)
_NAV_RETIRED_TOKENS = ("ZIP", "2560", "2,560", "7 块", "7-block")
_NAV_RELATION_RE = re.compile(r"\brelation\w*", re.IGNORECASE)
_STAGE_SKILL_CAP_FILES = (
    "idea_stage/SKILL.md",
    "plan_stage/SKILL.md",
    "bundle_stage/SKILL.md",
    "target-execution/SKILL.md",
    "reasoning_stage/SKILL.md",
)
_GATE_C_FILES = {
    "idea": SKILLS_ROOT / "idea_stage/references/contract.md",
    "plan": SKILLS_ROOT / "plan_stage/references/contract.md",
    "bundle": SKILLS_ROOT / "bundle_stage/references/contract.md",
    "target": SKILLS_ROOT / "target-execution/references/formal-work.md",
    "reasoning": SKILLS_ROOT / "reasoning_stage/references/contract.md",
    "first_creation_understanding": SKILLS_ROOT / "first_creation/references/context-contract.md",
    "first_creation_reassessment": SKILLS_ROOT / "first_creation/references/source-evidence.md",
    "first_creation_revision": SKILLS_ROOT / "first_creation/references/literature-corrections.md",
}


def _all_skill_markdown_files() -> list[Path]:
    return sorted(SKILLS_ROOT.rglob("*.md"))


def _ten_role_grants(runtime) -> dict[str, set[str]]:
    grants: dict[str, set[str]] = {
        role: set(
            root_operation_catalog(
                role,
                common_operation_ids=ROOT_AGENT_COMMON_OPERATION_IDS,
                has_quest=True,
            )
        )
        for role in ROOT_AGENT_KINDS
    }
    with TestClient(
        create_app(runtime, base_url="http://testserver", control_key="control-secret")
    ) as client:
        boot = runtime.authentication.issue_bootstrap_token()
        auth = client.post(
            "/auth/bootstrap",
            headers={"Origin": "http://testserver"},
            json={"token": boot},
        ).json()
        headers = {
            "Origin": "http://testserver",
            "X-CSRF-Token": auth["csrf_token"],
            "Idempotency-Key": "gate-b-creation-init",
        }
        init_view = client.post("/api/v1/quest-initializations", headers=headers, json={}).json()
        draft = init_view["quest_draft"]
        anchor = CreationAnchor(
            "quest_initialization",
            init_view["initialization_id"],
            None,
            draft["revision"],
            draft["hash"],
        )
        binding = runtime.root_workspaces.bind_initialization(
            anchor.ref, init_view["intent_session"]["ref"]
        )
        work = runtime.root_workspaces.protected_creation(
            binding,
            runtime.owners.human_collaboration.creation_material_snapshot(anchor),
            operation_ref="gate-b-creation",
        )
        grants["creation"] = set(work.channel().operation_ids)
        with runtime.harnesses._recorder_channels.grant(
            "gate-b-recorder", {"quest_ref": "gate-b"}, "native"
        ) as recorder_conn:
            grants["recorder"] = set(
                next(
                    grant.operation_ids
                    for grant in runtime.harnesses._gateway._grants.values()
                    if grant.grant_ref == recorder_conn.grant_ref
                )
            )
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
        cleaned = _FENCED_BLOCK_RE.sub(
            lambda m: "\n" * m.group(0).count("\n"),
            md_path.read_text(encoding="utf-8"),
        )
        for lineno, line in enumerate(cleaned.splitlines(), 1):
            for target in _LINK_RE.findall(line):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel = target.partition("#")[0]
                dest = (md_path.parent / rel).resolve()
                if not dest.is_file() or (dest != skills_resolved and skills_resolved not in dest.parents):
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
        live_47 = gateway_ops - probes
        assert READ_SOURCE in live_47
        assert READ_SOURCE == "recorder_sources.read"
        expected_live_47 = frozenset({
            "advancement_engine.research_time.read",
            "agent_runtime.acquisition.request",
            "agent_runtime.target_run.progress",
            "assistant.content.generate",
            "deepfetch_source_action",
            "effects.reconcile",
            "human_guidance.feedback",
            "human_guidance.read",
            "human_interaction.read",
            "human_request.open",
            "recorder_sources.read",
            "research_graph.baselines.page",
            "research_graph.baselines.read",
            "research_graph.candidates.promote",
            "research_graph.datasets.page",
            "research_graph.datasets.read",
            "research_graph.datasets.reference",
            "research_graph.datasets.register",
            "research_graph.environments.page",
            "research_graph.environments.read",
            "research_graph.environments.reference",
            "research_graph.environments.register",
            "research_graph.formal_results.read",
            "research_graph.literature.page",
            "research_graph.literature.read",
            "research_graph.literature.reference",
            "research_graph.literature.register",
            "research_graph.quest_goal.evolve",
            "research_graph.quest_goal.read",
            "research_graph.question_history.read",
            "research_graph.questions.page",
            "research_graph.target_formal_results.read",
            "research_memory.assets.intake",
            "research_memory.assets.lifecycle",
            "research_memory.assets.page",
            "research_memory.content.read",
            "research_memory.creation_basis.read",
            "research_memory.research_notes.read",
            "research_memory.stage_context.read",
            "research_workspace.materials.copy",
            "research_workspace.materials.discover",
            "research_workspace.materials.read",
            "tools.catalog.page",
            "tools.contracts.read",
        })
        assert len(expected_live_47) == 44
        assert live_47 == expected_live_47, f"Unexpected live business ops diff: {live_47 ^ expected_live_47}"

        grants = _ten_role_grants(runtime)
        assert len(grants) == 10

        companion_forbidden_writes = {
            "human_request.open",
            "human_guidance.read",
            "human_guidance.feedback",
            "research_graph.quest_goal.evolve",
            "research_graph.candidates.promote",
            "research_memory.assets.intake",
            "research_workspace.materials.copy",
            "agent_runtime.acquisition.request",
            *_RESEARCH_GRAPH_WRITE_OPERATION_IDS,
        }
        assert grants["companion"].isdisjoint(companion_forbidden_writes)
        assert all(
            runtime.harnesses._gateway._operations[op].access_mode != "effect"
            for op in grants["companion"]
        ), "Companion grant contains an effectful operation"

        target_forbidden = {
            *_RESEARCH_GRAPH_WRITE_OPERATION_IDS,
            "research_graph.candidates.promote",
            "research_memory.assets.intake",
            "research_memory.stage_context.read",
        }
        assert grants["target"].isdisjoint(target_forbidden)

        assert grants["idea"] == grants["plan"]
        assert grants["bundle"] == grants["reasoning"] == grants["idea"] | {"research_graph.candidates.promote"}

        retired_ops = {
            "human_request.read",
            "human_request.responses.page",
            "human_collaboration.inputs.page",
            "human_collaboration.guidance.page",
            "human_collaboration.guidance.treatments.page",
            "research_graph.plan_evidence.page",
            "research_memory.plan_evidence.read",
            "research_memory.evidence.read",
            "research_memory.notes.read",
            "research_memory.reasoning_evidence.read",
            "research_graph.reasoning_context.read",
            "research_memory.assets.retire",
            "research_memory.assets.current",
            "research_graph.artifact_roles.adjust",
            "advancement_engine.reasoning_stage_run.observe",
            "agent_runtime.target_run.observe",
            "agent_runtime.host_compute.reconcile",
            "research_workspace.materials.feedback",
            "research_workspace.materials.acquire",
            "timeline.sources.read",
        }
        assert live_47.isdisjoint(retired_ops)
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
        live_47 = set(runtime.harnesses._gateway._operations) - probes
        assert READ_SOURCE in live_47
        allowed_all = live_47 | {"tools.call"}
        grants = _ten_role_grants(runtime)
    finally:
        runtime.close()

    def _extract_inline_tools(markdown: str) -> list[str]:
        without_fences = _FENCED_BLOCK_RE.sub("", markdown)
        tokens: list[str] = []
        for span in _BACKTICK_SPAN_RE.findall(without_fences):
            tokens.extend(_NS_TOOL_RE.findall(span))
        for block in _FENCED_BLOCK_RE.findall(markdown):
            for op in re.findall(r'"operation_id"\s*:\s*"([^"]+)"', block):
                tokens.extend(_NS_TOOL_RE.findall(op))
        return tokens

    for md_path in _all_skill_markdown_files():
        text_body = md_path.read_text(encoding="utf-8")
        for tok in _extract_inline_tools(text_body):
            if tok.endswith(".*"):
                continue
            assert tok in allowed_all, f"Unknown backticked tool {tok} in {md_path.relative_to(SKILLS_ROOT)}"

    role_main_skills = {
        "idea": SKILLS_ROOT / "idea_stage/SKILL.md",
        "plan": SKILLS_ROOT / "plan_stage/SKILL.md",
        "bundle": SKILLS_ROOT / "bundle_stage/SKILL.md",
        "target": SKILLS_ROOT / "target-execution/SKILL.md",
        "reasoning": SKILLS_ROOT / "reasoning_stage/SKILL.md",
        "deepfetch": SKILLS_ROOT / "deepfetch_v4/SKILL.md",
        "acquisition": SKILLS_ROOT / "deepfetch_v4/providers/nature-downloader/SKILL.md",
        "creation": SKILLS_ROOT / "first_creation/SKILL.md",
        "recorder": SKILLS_ROOT / "research-recorder/SKILL.md",
        "companion": SKILLS_ROOT / "companion-work.md",
    }
    assert set(role_main_skills) == set(grants)
    for role, skill_path in role_main_skills.items():
        allowed_role = grants[role] | {"tools.call"}
        for tok in _extract_inline_tools(skill_path.read_text(encoding="utf-8")):
            if tok.endswith(".*"):
                continue
            assert tok in allowed_role, f"{skill_path.relative_to(SKILLS_ROOT)} references {tok} outside {role} grant"

    # P2-10: Extend Gate B2 permission boundary check to first_creation/references/*.md.
    creation_ref_allowed = grants["creation"] | {
        "tools.call",
        "research_memory.creation_basis.read",
        "research_memory.content.read",
    }
    for ref_path in sorted((SKILLS_ROOT / "first_creation/references").glob("*.md")):
        for tok in _extract_inline_tools(ref_path.read_text(encoding="utf-8")):
            if tok.endswith(".*"):
                continue
            assert tok in creation_ref_allowed, (
                f"{ref_path.relative_to(SKILLS_ROOT)} references {tok} outside creation reference grant"
            )


def test_gate_b3_markdown_retired_terms_and_per_op_reconcile_zero() -> None:
    files = _all_skill_markdown_files()
    assert len(files) == 44, f"Expected 44 skill markdown files, found {len(files)}"
    hits: list[str] = []
    for md_path in files:
        rel = md_path.relative_to(SKILLS_ROOT).as_posix()
        text_body = md_path.read_text(encoding="utf-8")
        for m in _RECONCILE_RE.findall(text_body):
            if m != "effects.reconcile":
                hits.append(f"{rel}: per-op reconcile {m}")
        for token in _RETIRED_TOKENS:
            if token in text_body:
                hits.append(f"{rel}: retired token {token!r}")
        if _ROUTES_SCHEMA_RE.search(text_body):
            hits.append(f"{rel}: retired routes schema token")
        for table_name in _INTERNAL_DB_TABLE_RE.findall(text_body):
            if table_name != "rg_overview":
                hits.append(f"{rel}: internal db table {table_name!r}")
        if md_path.name == "SKILL.md":
            for count_hit in _HARDCODED_TOOL_COUNT_RE.findall(text_body):
                hits.append(f"{rel}: hardcoded tool count {count_hit!r}")
    nav_text = (SKILLS_ROOT / "references/research-navigation.md").read_text(encoding="utf-8")
    for token in _NAV_RETIRED_TOKENS:
        if token in nav_text:
            hits.append(f"references/research-navigation.md: retired nav token {token!r}")
    for rel_hit in _NAV_RELATION_RE.findall(nav_text):
        hits.append(f"references/research-navigation.md: retired nav relation {rel_hit!r}")
    for rel in _STAGE_SKILL_CAP_FILES:
        size = len((SKILLS_ROOT / rel).read_bytes())
        if size > 6144:
            hits.append(f"{rel}: exceeds 6144 UTF-8 bytes ({size} B)")
    assert hits == [], f"Retired tokens, leaks, or cap violations in skill docs: {hits}"


def test_gate_b4_live_semantic_operations_retired_terms_and_blackbox_hints(
    tmp_path: Path,
) -> None:
    runtime = build_production_runtime(
        prepare_data_root(tmp_path / "gate-b4"),
        power_inhibitor=OperatorAttestedPowerInhibitor(),
        startup_power_probe=False,
        startup_harness_diagnostics=False,
    )
    try:
        probes = set(_CATALOG_DEFAULT_HIDDEN_OPERATION_IDS)
        live_ops = {
            op_id: op
            for op_id, op in runtime.harnesses._gateway._operations.items()
            if op_id not in probes
        }
        assert len(live_ops) == 44
        hits: list[str] = []
        for op_id, op in sorted(live_ops.items()):
            fields = {
                "description": op.description or "",
                "return_description": op.return_description or "",
                "error_descriptions": json.dumps(op.error_descriptions or {}, ensure_ascii=False),
                "input_schema": json.dumps(op.input_schema or {}, ensure_ascii=False),
                "output_schema": json.dumps(op.output_schema or {}, ensure_ascii=False),
            }
            for field_name, blob in fields.items():
                for token in _RETIRED_TOKENS:
                    if token in blob:
                        hits.append(f"{op_id}.{field_name}: retired token {token!r}")
                if _ROUTES_SCHEMA_RE.search(blob):
                    hits.append(f"{op_id}.{field_name}: retired routes schema token")
                for table_name in _INTERNAL_DB_TABLE_RE.findall(blob):
                    if table_name != "rg_overview":
                        hits.append(f"{op_id}.{field_name}: internal db table {table_name!r}")
        assert hits == [], f"Retired terms or internal leaks in live SemanticOperation metadata: {hits}"

        # Zero-prior black-box hints for MR original abstractions in live operations & reference docs
        assert "不限算法跑分" in live_ops["research_graph.baselines.page"].description
        assert "正交" in live_ops["research_graph.baselines.page"].description
        assert "被作用物" in live_ops["research_graph.datasets.register"].description
        assert "被作用物" in live_ops["research_graph.datasets.page"].description
        assert "D1" in live_ops["research_graph.datasets.page"].description
        assert "作用场" in live_ops["research_graph.environments.register"].description
        assert "作用场" in live_ops["research_graph.environments.page"].description
        assert "E1" in live_ops["research_graph.environments.page"].description
        assert "L1" in live_ops["research_graph.literature.page"].description
        assert "非语义向量" in live_ops["research_graph.questions.page"].description
        assert "point-in-time snapshot" in live_ops["advancement_engine.research_time.read"].description
        assert "3-cycle workspace GC" in live_ops["research_memory.content.read"].description
        assert "selections" in live_ops["research_graph.datasets.read"].description
        assert "selections" in live_ops["research_graph.environments.read"].description
    finally:
        runtime.close()

    nav_md = (SKILLS_ROOT / "references/research-navigation.md").read_text(encoding="utf-8")
    custody_md = (SKILLS_ROOT / "references/materials-and-custody.md").read_text(encoding="utf-8")
    formal_md = (SKILLS_ROOT / "target-execution/references/formal-work.md").read_text(encoding="utf-8")
    assert "被作用物" in nav_md and "作用场" in nav_md
    assert "被作用物" in custody_md and "作用场" in custody_md
    assert "Target × Baseline" in nav_md and "不是" in nav_md
    assert "词法关键词检索（非语义向量）" in nav_md
    assert "content.read(entry_path=" in nav_md
    assert "content.read(source_ref, entry_path=" in custody_md
    assert "Environment" in formal_md and "E1" in formal_md and "linked_local" in formal_md


def test_gate_b5_python_prompts_retired_terms_zero() -> None:
    import ast
    import inspect
    import textwrap

    from meta_research import (
        companion,
        context_presentation,
        manual_creation,
        research_guidance,
        rg_overview,
        root_capabilities,
        system_prompt,
        timeline_summary_provider,
    )

    rendered_stage_context = context_presentation.stage_context_json(
        "idea",
        {
            "literature": context_presentation.literature_reference(
                {
                    "records": [
                        {"title": f"Paper {idx}", "summary": "Key finding"}
                        for idx in range(25)
                    ]
                }
            ),
            "prior_cycles": [
                {"cycle_index": idx, "note": f"Cycle {idx}"}
                for idx in range(15)
            ],
        },
        context_pack_ref="cp:gate-b5",
        context_pack_hash="0" * 64,
    )
    assert '"truncated":true' in rendered_stage_context
    assert '"records_preview"' in rendered_stage_context

    samples: list[tuple[str, str]] = [
        ("RESEARCH_SYSTEM_PROMPT", system_prompt.RESEARCH_SYSTEM_PROMPT),
        ("DEEPFETCH_SYSTEM_PROMPT", root_capabilities.DEEPFETCH_SYSTEM_PROMPT),
        ("ACQUISITION_SYSTEM_PROMPT", root_capabilities.ACQUISITION_SYSTEM_PROMPT),
        ("STAGE_CONTEXT_DELIVERY_GUIDANCE", context_presentation.STAGE_CONTEXT_DELIVERY_GUIDANCE),
        ("rendered_stage_context_idea", rendered_stage_context),
        ("companion_reference_instructions", research_guidance.companion_reference_instructions("companion")),
        ("manual_creation_deepfetch_auto_draft", manual_creation._DEEPFETCH_AUTO_DRAFT_DEFAULT_MESSAGE),
        (
            "manual_creation_drafting_instruction_generate",
            json.dumps(manual_creation._manual_drafting_instruction(generate_proposal=True), ensure_ascii=False),
        ),
        (
            "manual_creation_drafting_instruction_discuss",
            json.dumps(manual_creation._manual_drafting_instruction(generate_proposal=False), ensure_ascii=False),
        ),
        ("bundle_skill_instructions", bundle_skill._bundle_skill_instructions()),
        ("bundle_output_assembly_prompt", bundle_skill._bundle_output_assembly_prompt()),
        (
            "bundle_provider_correction_prompt",
            bundle_skill._provider_correction_prompt({"detail_code": "bundle_completion_synthesis_missing"}),
        ),
        (
            "rg_overview_stage",
            json.dumps(rg_overview.unavailable_rg_overview("quest_1", "test", role="stage"), ensure_ascii=False),
        ),
        (
            "rg_overview_companion",
            json.dumps(rg_overview.unavailable_rg_overview("quest_1", "test", role="companion"), ensure_ascii=False),
        ),
    ]
    for role in ROOT_AGENT_KINDS:
        samples.append((f"shared_reference_instructions:{role}", research_guidance.shared_reference_instructions(role)))
        argv = root_capability_profile(role).codex_arguments(entry_path="initial", output_language="zh")
        for arg in argv:
            if arg.startswith("developer_instructions="):
                samples.append((f"developer_instructions:{role}", json.loads(arg.split("=", 1)[1])))

    # Extract string literals inside live prompt-builder methods (ignoring internal Python variable names)
    def _prompt_literals(fn) -> str:
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
        parts: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                parts.append(node.value)
        return "\n".join(parts)

    for label, fn in (
        ("idea_skill.generate_draft", idea_skill.CodexIdeaSkillAdapter.generate_draft),
        ("plan_skill.generate_draft", plan_skill.CodexPlanSkillAdapter.generate_draft),
        ("bundle_skill.generate_draft", bundle_skill.CodexBundleSkillAdapter.generate_draft),
        ("bundle_skill.propose_target_batch", bundle_skill.CodexBundleSkillAdapter.propose_target_batch),
        ("bundle_skill.schedule_targets", bundle_skill.CodexBundleSkillAdapter.schedule_targets),
        ("reasoning_skill.generate_draft", reasoning_skill.CodexReasoningSkillAdapter.generate_draft),
        ("companion.reply", companion.CodexCompanionAdapter.reply),
        ("companion.overflow_repair", companion.CodexCompanionAdapter._build_reply_overflow_repair_prompt),
        ("timeline_summary._provider_argv", timeline_summary_provider.CodexTimelineSummaryAdapter._provider_argv),
        ("timeline_summary.summarize", timeline_summary_provider.CodexTimelineSummaryAdapter.summarize),
    ):
        samples.append((label, _prompt_literals(fn)))

    hits: list[str] = []
    for label, text_body in samples:
        for token in _RETIRED_TOKENS:
            if token in text_body:
                hits.append(f"{label}: retired token {token!r}")
        if _ROUTES_SCHEMA_RE.search(text_body):
            hits.append(f"{label}: retired routes schema token")
        for table_name in _INTERNAL_DB_TABLE_RE.findall(text_body):
            if table_name != "rg_overview":
                hits.append(f"{label}: internal db table {table_name!r}")
    assert hits == [], f"Retired tokens or internal table leaks found in Python prompts: {hits}"


def test_gate_c_stage_minimal_examples_pass_wire_schema_and_validators(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Idea (flat single-level r9 Ticket #06 contract)
    idea_raw = _extract_gate_c_example("idea")
    idea_schema = idea_skill._compile_codex_output_schema(
        idea_skill._outcome_envelope_schema("q:1", "cp:1")
    )
    Draft202012Validator(idea_schema).validate(idea_raw)
    idea_assembled = {
        **idea_raw,
        "question_ref": "q:1",
        "context_pack_ref": "cp:1",
    }
    idea_contract.validate_idea_outcome(
        idea_assembled,
        question_ref="q:1",
        context_pack_ref="cp:1",
        accepted_evidence_refs=None,
    )

    # 2. Plan (flat 3-block r9 Ticket #06 contract)
    plan_raw = _extract_gate_c_example("plan")
    base_plan_req = plan_skill._schema_template_request()
    plan_req = replace(
        base_plan_req,
        context_pack_hash=canonical_hash(base_plan_req.context_pack),
        accepted_idea_set={
            "kind": "IdeaSet",
            "question_ref": base_plan_req.question_ref,
            "candidates": [{"key": "__idea_ref__"}],
        },
    )
    plan_schema = plan_skill._compile_codex_output_schema(
        plan_skill._plan_envelope_schema(plan_req)
    )
    Draft202012Validator(plan_schema).validate(plan_raw)
    plan_assembled = plan_skill._normalize_plan_document(plan_raw, plan_req)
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
        "work_briefs": [
            {**plan_assembled["work_briefs"][0], "key": "__experiment__"}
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

    # 4. Target (uses production-derived result_schema_ref from Bundle assembly + real TargetRunFinalizer)
    bundle_candidate_mc = bundle_assembled["target_plan"]["initial_strategy_update"]["candidates"][0][
        "measurement_contract"
    ]
    bundle_result_schema_ref = bundle_candidate_mc["result_schema_ref"]
    target_raw = _extract_gate_c_example("target")
    target_ws = tmp_path / "target-ws"
    (target_ws / "implementation").mkdir(parents=True, exist_ok=True)
    (target_ws / "outputs/literature").mkdir(parents=True, exist_ok=True)
    (target_ws / "outputs/literature/sample-paper.pdf").write_bytes(
        b"%PDF-1.4 sample paper\n"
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
                        "result_schema_ref": bundle_result_schema_ref,
                    }
                ),
            ]
        )
        == 0
    )
    target_validation = target_execution_contract.validate_target_result_draft_core(
        target_raw,
        expected_schema=bundle_result_schema_ref,
        max_document_bytes=target_run_finalizer.TARGET_ROOT_MAX_RESULT_DOCUMENT_BYTES,
    )
    assert target_validation.issues == ()

    from test_target_root_finalizer import (
        _CurrentBindingBundleSkill,
        _EvidenceReader,
        _root_finalizer_fixture,
    )

    orig_target_plan = _CurrentBindingBundleSkill._target_plan

    def _qualitative_target_plan(self, request):
        document = orig_target_plan(self, request)
        for cand in document["initial_strategy_update"]["candidates"]:
            mc = cand["measurement_contract"]
            mc["result_schema"] = {"type": "object"}
            pv = mc["protocol_version"]
            pv["required_metrics"] = []
            pv["optional_metrics"] = []
        return document

    with monkeypatch.context() as scoped_patch:
        scoped_patch.setattr(_CurrentBindingBundleSkill, "_target_plan", _qualitative_target_plan)
        fin_runtime, fin_lifecycle, fin_memory, _fin_auth, fin_handle, fin_ws, fin_evidence = (
            _root_finalizer_fixture(tmp_path / "gate-c-finalizer")
        )
        try:
            (fin_ws / "outputs/literature").mkdir(parents=True, exist_ok=True)
            (fin_ws / "outputs/literature/sample-paper.pdf").write_bytes(
                b"%PDF-1.4 sample paper\n"
            )
            (fin_ws / "outputs/result.json").write_text(json.dumps(target_raw), encoding="utf-8")
            finalized = target_run_finalizer.TargetRunFinalizer(
                lifecycle=fin_lifecycle,
                memory=fin_memory,
                workspace_resolver=fin_runtime.target_run_authorities.agent_runtime,
                evidence_reader=_EvidenceReader(fin_evidence),
                measurement_authority=fin_runtime.owners.research_graph,
                graph_authority=fin_runtime.owners.research_graph,
            ).finalize(handle=fin_handle, evidence=fin_evidence)
            assert finalized.status == "completed"
            assert finalized.manifest_ref is not None
            assert finalized.target_commit_ref is not None
        finally:
            fin_runtime.close()

    # 5. Reasoning (r9 #10 flat {outcome, new_question, transition} contract)
    reasoning_raw = _extract_gate_c_example("reasoning")
    reasoning_req = reasoning_skill._schema_template_request()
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

    # 6. P2-10: First Creation Gate C examples (lightweight understanding, reassessment, lightweight revision).
    Draft202012Validator(
        creation_basis.understanding_schema(references=True, lightweight=True)
    ).validate(_extract_gate_c_example("first_creation_understanding"))
    Draft202012Validator(creation_basis.reassessment_schema()).validate(
        _extract_gate_c_example("first_creation_reassessment")
    )
    Draft202012Validator(
        creation_basis.revision_schema(references=True, lightweight=True)
    ).validate(_extract_gate_c_example("first_creation_revision"))


def test_gate_c_reasoning_turn1_developer_instructions_include_r9_t10_contract() -> None:
    reasoning_skill_md = (SKILLS_ROOT / "reasoning_stage/SKILL.md").read_text(encoding="utf-8")
    for token in ("outcome", "new_question", "transition", "complete_quest", "human_request.open"):
        assert token in reasoning_skill_md, f"Reasoning SKILL.md missing {token!r}"
    for legacy in ("CandidateCompletion", "scientific_disposition", "39 项"):
        assert legacy not in reasoning_skill_md, f"Reasoning SKILL.md still contains legacy {legacy!r}"
    argv = root_capability_profile("reasoning").codex_arguments(
        entry_path="initial",
        output_language="zh",
    )
    developer = next(
        json.loads(arg.split("=", 1)[1])
        for arg in argv
        if arg.startswith("developer_instructions=")
    )
    for token in ("complete_quest", "human_request.open", "new_question"):
        assert token in developer, f"Reasoning turn-1 developer_instructions missing {token!r}"
