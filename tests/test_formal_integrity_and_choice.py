"""Actual method choice and unmeasured work retain the normal truth boundary."""
import json

import pytest
from sqlalchemy import text

from meta_research.owners.common import OwnerConflict, canonical_json
from meta_research.owners.research_graph import _get_or_create_target_measurement_identity
from meta_research.target_commit_evidence import TargetCommitEvidenceCatalog
from test_formal_cross_baseline import _register_method
from test_open_evidence_eligibility import _accept_unmeasured, _quest_ref
from test_root_formal_entities import _accept
from test_target_root_finalizer import _root_finalizer_fixture


@pytest.mark.parametrize('evaluated', [False, True])
def test_primary_may_explicitly_select_an_existing_cross_baseline_variant(tmp_path, evaluated):
    runtime,lifecycle,memory,authority,handle,workspace,evidence = _root_finalizer_fixture(tmp_path)
    try:
        with runtime._database.write() as connection:
            initial_baseline, initial_variant = _register_method(
                connection,
                {'method_key':'initial','method_version':'1','method_contract':{'purpose':'prior baseline method'}},
                {'method':'initial'},
                accepted_at=1.0,
            )
            initial_evaluation, _created = _get_or_create_target_measurement_identity(
                connection,
                table='rg_evaluations',
                ref_column='evaluation_ref',
                ref_prefix='evaluation',
                natural={
                    'variant_ref': initial_variant,
                    'protocol_version_ref': authority.identities.protocol_version_ref,
                },
                immutable={},
                insert_only={'accepted_at': 1.0},
            )
            baseline,variant = _register_method(connection,
                {'method_key':'alternative','method_version':'1','method_contract':{'purpose':'different actual method'}},
                {'method':'count'},
                accepted_at=2.0)
        path=workspace/'outputs/result.json'; doc=json.loads(path.read_text())
        metrics=doc['runs'][0]['evaluations'][0]['metrics']
        doc['runs']=[{'run_key':'selected','status':'executed','summary':'selected variant','variant_ref':variant,
            'evaluations':[{'status':'executed','metrics':metrics}] if evaluated else []}]
        path.write_text(canonical_json(doc))
        accepted,_ = _accept(runtime,lifecycle,memory,handle,evidence)
        fact, = runtime.owners.research_graph.query_target_formal_results(handle.target_ref)
        assert fact['variant_run']['variant_ref']==variant
        graph=runtime.owners.research_graph;quest=_quest_ref(runtime)
        page=graph.query_baselines(quest_ref=quest,limit=1)
        assert page['next_offset'] is not None
        baselines=[*page['items']]
        while page['next_offset'] is not None:
            page=graph.query_baselines(quest_ref=quest,limit=1,offset=page['next_offset'],query_revision=page['query_revision'])
            baselines.extend(page['items'])
        assert {initial_baseline, baseline} <= {item['baseline_ref'] for item in baselines}
        assert len(baselines)>=2
        selected=graph.query_baseline_relations(baseline,section='variants',quest_ref=quest,variant_ref=variant)['items'][0]
        selected_runs=graph.query_baseline_relations(baseline,section='runs',quest_ref=quest,variant_ref=variant)['items']
        assert selected['recipe'] and any(run['variant_run_ref']==fact['variant_run_ref'] for run in selected_runs)
        assert graph.query_formal_result_by_ref(fact['variant_run_ref'],quest_ref=quest)['items'][0]['variant_run']['variant_ref']==variant
        if evaluated:
            assert fact['evaluation_attempt']['evaluation_ref'] != initial_evaluation
            with runtime._database.read() as connection:
                evaluation = connection.execute(
                    text('SELECT variant_ref, protocol_version_ref FROM rg_evaluations WHERE evaluation_ref = :ref'),
                    {'ref': fact['evaluation_attempt']['evaluation_ref']},
                ).mappings().one()
            assert evaluation['variant_ref'] == variant
            assert evaluation['protocol_version_ref'] == authority.identities.protocol_version_ref
        else:
            assert fact['evaluation_attempt'] is None
        assert _accept(runtime,lifecycle,memory,handle,evidence)[0]==accepted
    finally:
        runtime.close()


@pytest.mark.parametrize('corruption', ['receipt','empty_formal'])
def test_work_product_corruption_propagates_to_formal_reasoning_and_plan(tmp_path,corruption):
    runtime,graph,commit=_accept_unmeasured(tmp_path)
    try:
        quest=_quest_ref(runtime);catalog=TargetCommitEvidenceCatalog(graph,runtime.owners.research_memory)
        revision,entries=catalog.query_plan_evidence_catalog(quest_ref=quest,target_commit_refs=(commit.commit_ref,))
        kwargs=dict(quest_ref=quest,evidence_catalog=list(entries),expected_reference_revision=revision,
            evidence_reuse_set=[{'evidence_ref':entries[0]['evidence_ref'],'purpose':'Use observed work as a premise.'}])
        assert catalog.resolve_plan_evidence_reuse_leaves(**kwargs)
        with runtime._database.write() as connection:
            if corruption=='receipt':
                connection.execute(text("UPDATE rg_experiment_asset_roles SET receipt_hash=:hash WHERE role='log_asset'"),{'hash':'0'*64})
            else:
                connection.execute(text('DELETE FROM rg_target_root_formal_entities'))
        for read in (lambda:graph.query_target_formal_results(commit.target_ref),
                     lambda:graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest,ref=commit.commit_ref),
                     lambda:catalog.resolve_reasoning_target_evidence_leaves(quest_ref=quest,target_commit_refs=(commit.commit_ref,)),
                     lambda:catalog.resolve_plan_evidence_reuse_leaves(**kwargs)):
            with pytest.raises(OwnerConflict): read()
    finally:
        runtime.close()


def test_explicit_variant_from_another_quest_is_rejected(tmp_path):
    from test_research_datasets import _quest
    runtime,lifecycle,memory,authority,handle,workspace,evidence=_root_finalizer_fixture(tmp_path)
    try:
        current=_quest_ref(runtime)
        other=_quest(runtime,'foreign-formal-method')
        with runtime._database.write() as connection:
            baseline,variant=_register_method(connection,
                {'method_key':'foreign','method_version':'1','method_contract':{'purpose':'another quest method'}},
                {'method':'inspect'})
            connection.execute(text('UPDATE rg_experiment_baselines SET quest_ref=:quest WHERE baseline_ref=:ref'),
                {'quest':other.quest_ref if hasattr(other,'quest_ref') else other['quest_ref'], 'ref':baseline})
        graph=runtime.owners.research_graph
        assert graph.query_baseline(baseline,quest_ref=current) is None
        assert baseline not in {item['baseline_ref'] for item in graph.query_baselines(quest_ref=current)['items']}
        path=workspace/'outputs/result.json';doc=json.loads(path.read_text())
        doc['runs']=[{'run_key':'foreign','status':'executed','summary':'foreign variant','variant_ref':variant,'evaluations':[]}]
        path.write_text(canonical_json(doc))
        from meta_research.target_run_finalizer import TargetRootOwnerRejection
        outcome, _ = _accept(runtime, lifecycle, memory, handle, evidence)
        assert isinstance(outcome, TargetRootOwnerRejection)
        assert outcome.code == 'target_formal_variant_scope_invalid'
        assert graph.query_target_root_commit_transition(handle.target_ref) is None
    finally:
        runtime.close()
