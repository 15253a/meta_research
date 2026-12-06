"""A real Plan Owner chain adopts exact human and asset sources without fake Runs."""
from dataclasses import replace
import pytest

from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.owners.research_memory import AssetIntakeRequest
from meta_research.plan_skill import _with_derived_answer_contract_hash, _plan_document_schema
from meta_research.reasoning_contract import plan_evidence_reuse_leaves
from meta_research.research_content import read_content, discover_literature
from meta_research.target_commit_evidence import TargetCommitEvidenceCatalog
from test_public_plan_stage import _DeterministicPlanSkill, _DeterministicIdeaSkill, _runtime, _confirm_direct_quest, _finish_idea_stage


def _finish_plan_and_skipped_bundle(runtime):
    for _step in range(16):
        if runtime.plan_stage.query_current()['stage_commit'] is not None:
            break
        assert runtime.plan_stage.process_once()
    else:
        raise AssertionError('Plan did not complete')
    for _step in range(8):
        if runtime.bundle_stage.query_current()['stage_commit'] is not None:
            return
        assert runtime.bundle_stage.process_once()
    raise AssertionError('No-gap Bundle did not skip')


class _GenericPlan(_DeterministicPlanSkill):
    def __init__(self, kind):
        super().__init__(no_gap=True)
        self.kind=kind
        self.runtime=None
        self.reads=[]

    def _document(self, request):
        runtime=self.runtime;graph=runtime.owners.research_graph;memory=runtime.owners.research_memory
        quest=request.context_pack['accepted_question_binding']['quest_ref']
        if self.kind=='HumanInput':
            page=runtime.owners.human_collaboration.query_research_help_page(quest_ref=quest)
            latest=page['items'][0]['responses'][-1]
            ref=latest['response_ref'];reader={'source_ref':ref,'version_ref':canonical_hash(latest)}
        elif self.kind=='LiteratureSnapshot':
            page=discover_literature(graph,memory,quest_ref=quest)
            df_reader=page['items'][0].get('deepfetch_reader',page['items'][0]['reader'])
            ref=df_reader['arguments']['version_ref']
            revision=memory.query_question_literature_revision_ref(question_ref=page['items'][0]['question_ref'],revision_ref=ref)
            ref=revision['literature_snapshot_ref']
            assert 'evidence_ref' in _plan_document_schema(request)['properties']['selected_evidence_bindings']['items']['properties']
            reader={'source_ref':ref,'version_ref':ref}
        else:
            candidates=[memory.query_asset_version(role.version_ref) for role in graph.query_asset_roles(quest_ref=quest)]
            selected=next(asset for asset in candidates if asset.display_name=='Plan fixture observation')
            ref=selected.version_ref;reader={'source_ref':ref,'version_ref':ref}
        read=read_content(graph,memory,quest_ref=quest,human_collaboration=runtime.owners.human_collaboration,**reader)
        assert read['text']
        self.reads.append(read)
        entry=read['selected_evidence_binding']
        self.selected_evidence_bindings=[entry]
        document=super()._document(request)
        document['coverage'][0]['evidence_uses'][0]['supported_claim']='The source records the observation and its context.'
        document['coverage'][0]['evidence_uses'][0]['support_boundary']='A reported observation; no causal or experimental claim.'
        return _with_derived_answer_contract_hash(document,request)


@pytest.mark.parametrize('kind',['HumanInput','AssetVersion','LiteratureSnapshot'])
def test_generic_source_discovery_read_formal_plan_and_rebuilt_reasoning_closure(tmp_path,kind):
    plan=_GenericPlan(kind)
    if kind=='LiteratureSnapshot':
        from test_public_reasoning_stage import _reasoning_runtime, _confirm_deepfetch_quest, _DeterministicReasoningSkill
        runtime=_reasoning_runtime(tmp_path/'generic-plan',reasoning_skill=_DeterministicReasoningSkill(),idea_skill=_DeterministicIdeaSkill(),plan_skill=plan)
    else:
        runtime=_runtime(tmp_path/'generic-plan',idea_skill=_DeterministicIdeaSkill(),plan_skill=plan)
    plan.runtime=runtime
    try:
        quest=(_confirm_deepfetch_quest(runtime) if kind=='LiteratureSnapshot' else _confirm_direct_quest(runtime))
        if kind=='HumanInput':
            opened=runtime.owners.agent_runtime.open_human_request(
                request_kind='offline_action',
                obligation='Provide lighting observation for test user plan input',
                business_purpose='Record exact lighting condition.',
                target_assertion={'quest_ref':quest['quest_ref']},
                acceptance_conditions=('Provide observation.',),
                direct_waiter={'waiter_ref':'generic-plan-waiter','generation':1,'target_assertion':{'quest_ref':quest['quest_ref']},'wait_scope':'local','other_blockers':[]},
                quest_ref=quest['quest_ref'],
                idempotency_key='test-user-plan-req')
            runtime.owners.human_collaboration.respond_to_human_request(
                opened['request_ref'],
                decision='provided',
                facts={'observation':'Test user: observation was made only under the stated lighting; interpretation outside it is unknown.'},
                note='Test user observation.',
                idempotency_key='test-user-plan-input')
        elif kind=='AssetVersion':
            asset=runtime.owners.research_memory.submit_asset_intake(AssetIntakeRequest(
                source_kind='text',custody_mode='managed',display_name='Plan fixture observation',
                content=b'Test observation: the structure was visible under the stated lighting.\n'),
                idempotency_key='plan-observation').asset
            runtime.owners.research_graph.accept_asset_role(binding=asset.as_binding(),role='quest_source_material',
                quest_ref=quest['quest_ref'],idempotency_key='plan-observation-scope')
        _finish_idea_stage(runtime)
        _finish_plan_and_skipped_bundle(runtime)
        request=runtime.owners.advancement_engine.query_bundle_stage_request(quest['cycle_ref'])
        accepted=request.accepted_formal_plan
        assert plan.reads
        submission=runtime.plan_stage.query_current()['run']['submission_ref']
        stored=runtime.owners.research_memory.query_plan_document(submission)
        assert stored.plan_document==accepted.plan_document
        selected=accepted.plan_document['source_bindings']['selected_evidence_bindings']
        assert selected[0]['source_kind']==kind
        leaves=runtime.owners.research_graph.resolve_plan_evidence_reuse_leaves(
            quest_ref=quest['quest_ref'],accepted_formal_plan=accepted)
        assert len(leaves)==1 and leaves[0].role==kind
        leaf=leaves[0].as_public_dict()
        assert leaf['source_variant_run_ref'] is leaf['target_commit_ref'] is leaf['evidence_asset_receipt'] is None
        normalized=plan_evidence_reuse_leaves({'plan_evidence_input':{'kind':'accepted',
            'formal_plan_binding':accepted.as_dict(),'evidence_reuse_set':accepted.plan_document['evidence_reuse_set'],
            'evidence_reuse_closure':[leaf]}})
        assert normalized==[leaf['source_binding']]
        assert runtime.owners.research_graph.resolve_plan_evidence_reuse_leaves(
            quest_ref=quest['quest_ref'],accepted_formal_plan=accepted)==leaves
        with pytest.raises(OwnerConflict):
            TargetCommitEvidenceCatalog(runtime.owners.research_graph,runtime.owners.research_memory).verify_plan_evidence_catalog(
                quest_ref='foreign-quest',evidence_catalog=selected,expected_reference_revision=1,
                require_current=False,require_complete=False)
    finally:
        runtime.close()


def test_initial_snapshot_requires_verified_question_adoption(tmp_path):
    from sqlalchemy import text
    from test_public_reasoning_stage import _reasoning_runtime, _confirm_deepfetch_quest, _DeterministicReasoningSkill
    runtime=_reasoning_runtime(tmp_path/'initial-snapshot',reasoning_skill=_DeterministicReasoningSkill())
    try:
        quest=_confirm_deepfetch_quest(runtime)
        memory=runtime.owners.research_memory;graph=runtime.owners.research_graph
        record=discover_literature(graph,memory,quest_ref=quest['quest_ref'])['items'][0]
        df_reader=record.get('deepfetch_reader',record['reader'])
        revision=memory.query_question_literature_revision_ref(question_ref=record['question_ref'],revision_ref=df_reader['arguments']['version_ref'])
        ref=revision['literature_snapshot_ref']
        assert memory.query_literature_snapshot(ref).quest_ref is None
        assert graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest['quest_ref'],ref=ref)['kind']=='LiteratureSnapshot'
        assert graph.resolve_reasoning_historical_evidence_leaf(quest_ref='foreign-quest',ref=ref) is None
        with memory._database.write() as connection:
            connection.execute(text("UPDATE rm_question_literature_revisions SET receipt_hash=:bad WHERE revision_ref=:ref"),{'bad':'0'*64,'ref':revision['revision_ref']})
        with pytest.raises(OwnerConflict):
            graph.resolve_reasoning_historical_evidence_leaf(quest_ref=quest['quest_ref'],ref=ref)
    finally:
        runtime.close()
