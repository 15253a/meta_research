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
            "research_graph.datasets.derive",
            "research_graph.datasets.page",
            "research_graph.datasets.read",
            "research_graph.datasets.reference",
            "research_graph.datasets.register",
            "research_graph.datasets.register_version",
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
            "research_graph.question_relations.read",
            "research_graph.question_relations.record",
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
        assert len(expected_live_47) == 48
        assert live_47 == expected_live_47, f"Unexpected live business ops diff: {live_47 ^ expected_live_47}"

        grants = _ten_role_grants(runtime)
        assert len(grants) == 10

        companion_forbidden_writes = {
            "human_request.open",
            "human_guidance.read",
            "human_guidance.feedback",
            "research_graph.quest_goal.evolve",
            "research_graph.question_relations.record",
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
            "research_graph.question_relations.record",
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

    # P2-10 / P0-11: Non-empty evidence_uses without wire obligation_key passes schema, backfill, and validator.
    plan_with_uses = json.loads(json.dumps(plan_raw))
    ev_ref = "evidence_" + ("a" * 32)
    tc_ref = "target_commit_" + ("b" * 32)
    av_ref = "asset_version_" + ("c" * 32)
    plan_with_uses["plan"]["selected_evidence_bindings"] = [
        {"evidence_ref": ev_ref}
    ]
    plan_with_uses["plan"]["coverage"][0]["disposition"] = "gap"
    plan_with_uses["plan"]["coverage"][0]["evidence_uses"] = [
        {
            "evidence_ref": ev_ref,
            "supported_claim": "Baseline commit supports primary check.",
            "support_boundary": "Single dataset split only.",
            "contributing_idea_refs": ["__idea_ref__"],
        }
    ]
    ev_catalog_entry = {
        "schema_ref": "meta-research/evidence-ref/v1",
        "evidence_ref": ev_ref,
        "asset_version_ref": av_ref,
        "asset_ref": "asset_" + ("d" * 32),
        "content_hash": "1" * 64,
        "manifest_hash": "2" * 64,
        "target_commit_root_ref": tc_ref,
        "provenance_closure_refs": ["t-1", "run-1", "ea-1"],
        "capabilities": ["result"],
        "eligibility_token_ref": "cur:1",
        "integrity_receipt_ref": "int:1",
        "availability_receipt_ref": "int:1",
        "currentness_receipt_ref": "cur:1",
        "asset_receipt": {
            "status": "accepted",
            "issuer": "research_memory",
            "kind": "asset_acceptance",
            "receipt_ref": "int:1",
            "subject_ref": av_ref,
            "payload_hash": "3" * 64,
        },
        "role_ref": f"role:{tc_ref}",
        "role_receipt": {
            "status": "accepted",
            "issuer": "research_graph",
            "kind": "asset_role_acceptance",
            "receipt_ref": "cur:1",
            "subject_ref": f"role:{tc_ref}",
            "payload_hash": "4" * 64,
        },
    }
    plan_req_with_ev = replace(
        plan_req,
        context_pack={
            **plan_req.context_pack,
            "evidence_catalog": [ev_catalog_entry],
        },
        context_pack_hash=canonical_hash(
            {
                **plan_req.context_pack,
                "evidence_catalog": [ev_catalog_entry],
            }
        ),
    )
    plan_schema_with_ev = plan_skill._compile_codex_output_schema(
        plan_skill._plan_envelope_schema(plan_req_with_ev)
    )
    Draft202012Validator(plan_schema_with_ev).validate(plan_with_uses)
    plan_assembled_with_ev = plan_skill._with_derived_answer_contract_hash(
        plan_with_uses["plan"], plan_req_with_ev
    )
    assert (
        plan_assembled_with_ev["coverage"][0]["evidence_uses"][0]["obligation_key"]
        == plan_assembled_with_ev["coverage"][0]["obligation_key"]
    )
    plan_contract.validate_plan_document(
        plan_assembled_with_ev,
        question_ref=plan_req_with_ev.question_ref,
        idea_set_ref=plan_req_with_ev.idea_set_ref,
        context_pack_ref=plan_req_with_ev.context_pack_ref,
        context_pack_hash=plan_req_with_ev.context_pack_hash,
        accepted_idea_set=plan_req_with_ev.accepted_idea_set,
        evidence_by_ref={ev_ref: ev_catalog_entry},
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

    # 4. Target (uses production-derived result_schema_ref from Bundle assembly + real TargetRunFinalizer)
    bundle_candidate_mc = bundle_assembled["target_plan"]["initial_strategy_update"]["candidates"][0][
        "measurement_contract"
    ]
    bundle_result_schema_ref = bundle_candidate_mc["result_schema_ref"]
    target_raw = _extract_gate_c_example("target")
    target_ws = tmp_path / "target-ws"
    (target_ws / "implementation").mkdir(parents=True, exist_ok=True)
    (target_ws / "outputs/literature").mkdir(parents=True, exist_ok=True)
    (target_ws / "outputs/literature/sample-paper.txt").write_text(
        "Sample Paper Title\nExact baseline bound proof text.\n", encoding="utf-8"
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
    assert target_validation.copied_identity_mismatch is None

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
            (fin_ws / "outputs/literature/sample-paper.txt").write_text(
                "Sample Paper Title\nExact baseline bound proof text.\n", encoding="utf-8"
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

    # P2-10 / P0-21: insufficient_evidence permits support_scope: [] through wire schema + contract.
    reasoning_empty_scope = json.loads(json.dumps(reasoning_raw))
    if "provider_output" in reasoning_empty_scope:
        reasoning_empty_scope["provider_output"]["scientific_outcome"]["disposition"] = "insufficient_evidence"
        reasoning_empty_scope["provider_output"]["scientific_outcome"]["support_scope"] = []
    else:
        reasoning_empty_scope["scientific_outcome"]["disposition"] = "insufficient_evidence"
        reasoning_empty_scope["scientific_outcome"]["support_scope"] = []
    Draft202012Validator(reasoning_schema).validate(reasoning_empty_scope)
    r_unwrapped = idea_skill._unwrap_codex_root_output(reasoning_empty_scope, raw_reasoning_schema)
    r_decoded = idea_skill._decode_codex_provider_output(r_unwrapped, raw_reasoning_schema)
    r_assembled = reasoning_skill._assemble_reasoning_output(reasoning_req, r_decoded)
    reasoning_contract.validate_reasoning_stage_output(
        r_assembled,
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


def test_gate_c_reasoning_turn1_developer_instructions_include_d25_s11() -> None:
    reasoning_skill_md = (SKILLS_ROOT / "reasoning_stage/SKILL.md").read_text(encoding="utf-8")
    disposition_lines = [
        line.strip()
        for line in reasoning_skill_md.splitlines()
        if line.strip().startswith(("- `affirmed`：", "- `denied`：", "- `uncertain`：", "- `insufficient_evidence`："))
    ]
    assert len(disposition_lines) == 4
    assert {line.split("`")[1] for line in disposition_lines} == {
        "affirmed",
        "denied",
        "uncertain",
        "insufficient_evidence",
    }
    argv = root_capability_profile("reasoning").codex_arguments(
        entry_path="initial",
        output_language="zh",
    )
    developer = next(
        json.loads(arg.split("=", 1)[1])
        for arg in argv
        if arg.startswith("developer_instructions=")
    )
    for line in disposition_lines:
        assert line in developer, f"Reasoning turn-1 developer_instructions missing D2.5-S11 line {line!r}"
