from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta_research.owners.common import (
    AcceptanceReceipt,
    AcceptedFormalPlanBinding,
    OwnerConflict,
    canonical_hash,
    canonical_json,
)
from meta_research.owners.target_run_runtime import SQLiteTargetRunGraphAuthority
from meta_research.bundle_protocol import ExperimentBrief
from meta_research.target_run_runtime import TargetRunRuntime
from sqlalchemy import create_engine, text
from test_target_run_owner import _records


def _r9_authority(refs, *, plan=False):
    engine = create_engine("sqlite://")
    spec = {"candidate": {"direct_accepted_input_asset_refs": list(refs)}}
    with engine.begin() as db:
        db.execute(text("CREATE TABLE rg_targets(target_ref TEXT, graph_ref TEXT, spec_json TEXT, spec_hash TEXT)"))
        db.execute(text("CREATE TABLE rg_target_input_asset_role_proofs(target_ref TEXT, asset_ref TEXT, idempotency_key TEXT)"))
        db.execute(text("INSERT INTO rg_targets VALUES ('target', 'graph', :json, :hash)"),
                   {"json": canonical_json(spec), "hash": canonical_hash(spec)})
    owner = object.__new__(SQLiteTargetRunGraphAuthority)
    owner._database = SimpleNamespace(read=engine.connect, read_snapshot=engine.connect)
    owner._memory = SimpleNamespace(query_input_asset=lambda **kw: None)
    owner.query_input_asset_projection = lambda **kw: None
    if not plan:
        owner._domain_reader = SimpleNamespace(query_target_dependency_asset_bindings=lambda _: ("quest", ()))
        return owner

    def _rcpt(ref: str) -> AcceptanceReceipt:
        return AcceptanceReceipt("research_graph", "test", "receipt_" + ref, ref, "a" * 64)

    plan_document = {
        "selected_evidence_bindings": [
            {
                "entity_kind": "target_commit",
                "category": "experiment",
                "canonical_ref": f"commit_{n}",
                "quest_ref": "quest",
                "reader": {
                    "operation_id": "research_memory.content.read",
                    "arguments": {"source_ref": f"commit_{n}", "version_ref": f"version_{n}"},
                },
                "metadata": {},
            }
            for n in (1, 2)
        ]
    }
    binding = AcceptedFormalPlanBinding(
        "plan", "content", canonical_hash(plan_document), None,
        _rcpt("content"), _rcpt("plan"), "stage_commit", _rcpt("stage_commit"), plan_document,
    )
    bundle_context = {"accepted_formal_plan_binding": binding.as_dict()}
    with engine.begin() as db:
        db.execute(text("CREATE TABLE rg_target_graphs(graph_ref TEXT, quest_ref TEXT, formal_plan_ref TEXT, plan_content_ref TEXT, plan_document_hash TEXT, context_pack_ref TEXT, context_pack_hash TEXT, request_ref TEXT)"))
        db.execute(text("CREATE TABLE ae_stage_run_requests(request_ref TEXT, context_pack_ref TEXT, context_pack_json TEXT, context_pack_hash TEXT)"))
        db.execute(text("INSERT INTO rg_target_graphs VALUES ('graph','quest','plan','content',:planhash,'bundle_context',:hash,'bundle_request')"),
                   {"planhash": binding.plan_document_hash, "hash": canonical_hash(bundle_context)})
        db.execute(text("INSERT INTO ae_stage_run_requests VALUES ('bundle_request','bundle_context',:json,:hash)"),
                   {"json": canonical_json(bundle_context), "hash": canonical_hash(bundle_context)})
    owner._domain_reader = SimpleNamespace(
        query_target_dependency_asset_bindings=lambda _: ("quest", ()),
        query_target_commit_input_asset_bindings=lambda **kw: {ref: () for ref in kw["target_commit_refs"]},
        query_target_measurement_domain_authority=lambda _: SimpleNamespace(
            graph_ref="graph",
            target_spec_hash=canonical_hash(spec),
            accepted_formal_plan_binding_hash=canonical_hash(binding.as_dict()),
        ),
    )
    return owner


def test_only_selected_evidence_source_provides_companion_artifacts():
    owner = _r9_authority(('commit_1',), plan=True)
    assert owner.selected_evidence_target_commits('target') == {'commit_1': ('commit_1',)}


def test_unselected_foreign_evidence_cannot_supply_companions():
    owner = _r9_authority(('evidence_not_in_this_plan',), plan=True)
    with pytest.raises(OwnerConflict, match='target_input_evidence_not_selected'):
        owner.selected_evidence_target_commits('target')


def test_evidence_source_commit_tamper_cannot_supply_foreign_artifacts():
    owner = _r9_authority(('commit_1',), plan=True)
    original = owner._domain_reader.query_target_measurement_domain_authority('target')
    # The adopted Commit set is fixed by the accepting Owner's exact Plan
    # binding; replacing that authority cannot authorize foreign companions.
    owner._domain_reader.query_target_measurement_domain_authority = lambda _: SimpleNamespace(
        **{**vars(original), 'accepted_formal_plan_binding_hash': 'f' * 64})
    with pytest.raises(OwnerConflict, match='target_input_reference_scope_invalid'):
        owner.selected_evidence_target_commits('target')


def test_no_selected_evidence_has_no_companion_expansion():
    owner = _r9_authority(())
    assert owner.selected_evidence_target_commits('target') == {}


def test_target_prompt_has_complete_selected_science_without_unrelated_briefs():
    candidate, plan, handle, _preflight, request = _records()
    unrelated = ExperimentBrief('unselected-experiment', 'UNRELATED_BRIEF_SENTINEL', (), ('unit-unrelated',))
    plan = replace(plan, briefs=plan.briefs + (unrelated,))
    prompt = TargetRunRuntime._root_prompt(
        execution_contract={'measurement_contract': {'protocol_version': {'required_metric_keys':['f1']}}},
        handle=handle, candidate=candidate, formal_plan=plan,
        launch=SimpleNamespace(graph_ref="graph:target", stage_request_ref="stage-request:target", request=SimpleNamespace(target_spec_binding=request.target_spec_binding)),
        frozen_input_manifest_path='/isolated/frozen/manifest.json',
        research_context={'cycle_ref': 'cycle:target', 'graph_ref': 'graph:target', 'stage_request_ref': 'stage-request:target', 'target_ref': handle.target_ref, 'cycle_position': {'cycle_ref': 'cycle:target', 'round': 1,
            'cycle_focus': 'Audit patient split', 'focus_source': {'request_ref': 'fixture-start'}},
            'question':{'objective':'Is the patient split leakage-free?'},
            'obligations':[{'statement':'Audit actual patient overlap'}],
            'experiment_briefs':[{'goal':'Get independent split evidence'}],
            'plan_notes':'diagnostic priority', 'bundle_notes':'中文'*6000})
    assert 'patient split leakage-free' in prompt
    assert 'Audit actual patient overlap' in prompt
    assert 'Get independent split evidence' in prompt
    assert 'diagnostic priority' in prompt
    assert 'UNRELATED_BRIEF_SENTINEL' not in prompt
    assert '中文'*6000 in prompt
    assert 'exact_context_path' not in prompt
    assert prompt.startswith('当前你处于第 1 轮 Cycle（cycle:target）的 Target 阶段。当前 cycle focus 是：‘Audit patient split’。')
    assert '"execution_input_binding_receipt"' not in prompt
    assert 'Skill source:' in prompt
    context = json.loads(prompt.split('Exact Owner context:\n', 1)[1])
    assert context['execution_contract']['measurement_contract']['protocol_version']['required_metric_keys'] == ['f1']
    source = Path(prompt.split('Skill source: ', 1)[1].splitlines()[0])
    method = source.read_text(encoding='utf-8')
    assert 'evaluation_protocol' in method
    assert 'outputs/result.json' in method
    assert 'null' in method
