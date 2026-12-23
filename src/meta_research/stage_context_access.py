"""Authenticated, paged reading of a stage's frozen inputs and scoped history."""
from meta_research.context_presentation import ContextReadError, ExactContextPages, context_read_page, literature_reference, reasoning_handoff_reference
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.bundle_source_projection import target_projection, target_commit_projection
from meta_research.research_pagination import DEFAULT_BYTE_PAGE_LIMIT, MAX_BYTE_PAGE_LIMIT
from meta_research.semantic_mcp import SemanticMcpError, SemanticOperation
from meta_research.target_research_note_access import read_target_research_notes

STAGE_CONTEXT_OPERATION_ID = 'research_memory.stage_context.read'


def _bundle_source(research_graph, request, context, arguments):
    if context.root_kind != 'bundle':
        raise SemanticMcpError('stage_bundle_source_unbound')
    graph = research_graph.query_target_graph(request.request_ref)
    plan = request.accepted_formal_plan
    if (graph is None or plan is None
            or graph.request_ref != request.request_ref
            or graph.run_ref != context.run_ref
            or graph.quest_ref != request.accepted_question.quest_ref
            or graph.formal_plan_ref != plan.formal_plan_ref
            or graph.plan_document_hash != canonical_hash(plan.plan_document)
            or graph.context_pack_ref != request.context_pack_ref
            or graph.context_pack_hash != request.context_pack_hash):
        raise SemanticMcpError('stage_bundle_source_unbound')
    research_graph.verify_target_graph_receipt(request_ref=graph.request_ref,
        run_ref=graph.run_ref, graph_ref=graph.graph_ref, receipt=graph.receipt,
        require_current=False, require_complete=False)
    source_ref = arguments.get('source_ref')
    source = arguments['source']
    value = None
    if source == 'bundle_initial_target_plan' and source_ref == graph.graph_ref:
        value = graph.target_plan
        if canonical_hash(value) != graph.target_plan_hash:
            raise SemanticMcpError('stage_bundle_version_unbound')
    elif source == 'bundle_target':
        target = next((item for item in graph.targets if item.target_ref == source_ref), None)
        if target is not None:
            value = target_projection(target)
    elif source == 'bundle_target_commit':
        commit = next((item for item in research_graph.query_target_commits(graph.graph_ref, commit_ref=source_ref)
                       if item.commit_ref == source_ref), None)
        if commit is not None:
            transition = research_graph.query_target_frontier_commit_transition(commit.target_ref)
            if (transition is None or transition.target_commit_ref != commit.commit_ref
                    or transition.target_ref != commit.target_ref
                    or transition.target_run_ref != commit.target_run_ref
                    or transition.issuer_receipt != commit.receipt):
                raise SemanticMcpError('stage_bundle_source_unbound')
            value = target_commit_projection(commit, research_graph=research_graph)
    if value is None:
        raise SemanticMcpError('stage_bundle_source_unbound')
    if canonical_hash(value) != arguments.get('version_ref'):
        raise SemanticMcpError('stage_bundle_version_unbound')
    return source_ref, value


def _predecessor(advancement_engine, request, source_ref):
    """Only the exact accepted predecessor frozen for this successor may cross Questions."""
    frozen = request.context_pack.get('prior_accepted_bindings', [])
    matches = [item for item in frozen if isinstance(item, dict) and source_ref in
               {item.get('outcome_ref'), item.get('commit_ref'),
                (item.get('outcome_receipt') or {}).get('subject_ref')}]
    if not matches:
        return None
    successor = advancement_engine.query_reasoning_successor_context(request.cycle_ref)
    if not isinstance(successor, dict):
        raise SemanticMcpError('stage_predecessor_source_unbound')
    for exact in successor.get('prior_accepted_bindings', []):
        expected = reasoning_handoff_reference(exact) if matches[0].get('kind') == 'ReasoningHandoffReference' else exact
        if matches[0] == expected:
            transition = exact.get('closure', {}).get('transition', {})
            if transition.get('source_quest_ref') != request.accepted_question.quest_ref:
                raise SemanticMcpError('stage_predecessor_source_unbound')
            return exact
    raise SemanticMcpError('stage_predecessor_source_unbound')


def _request(advancement_engine, agent_runtime, context):
    stage=context.root_kind
    if stage not in {'idea','plan','bundle','reasoning'}:
        raise SemanticMcpError('semantic_call_scope_stale')
    try:
        agent_runtime.verify_root_agent_runtime_scope(root_kind=stage,
            run_ref=context.run_ref,attempt_ref=context.attempt_ref,
            root_session_ref=context.root_session_ref,fence_ref=context.fence_ref,
            runtime_binding_hash=context.capability_binding_hash)
        managed=agent_runtime.query_managed_run(context.run_ref)
        if managed is None or managed.get('run_kind')!=stage+'_stage':
            raise SemanticMcpError('semantic_call_scope_stale')
        request=getattr(advancement_engine,'query_'+stage+'_stage_request')(managed['cycle_ref'])
        run=None if request is None else getattr(agent_runtime,'query_'+stage+'_stage_run')(request.request_ref)
        if run is None or (run.run_ref,run.attempt_ref,run.root_session_ref,run.fence_ref,run.runtime_binding_hash)!=(context.run_ref,context.attempt_ref,context.root_session_ref,context.fence_ref,context.capability_binding_hash):
            raise SemanticMcpError('semantic_call_scope_stale')
        return request
    except OwnerConflict as error:
        raise SemanticMcpError('semantic_call_scope_stale') from error


_COMPANION_NOTE_STRIP_KEYS = frozenset({
    "asset_content_hash",
    "asset_manifest_hash",
    "source_bytes_sha256",
})


def _strip_companion_note_hashes(note: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in note.items() if k not in _COMPANION_NOTE_STRIP_KEYS}


def _read_companion_research_notes(
    agent_runtime,
    research_graph,
    research_memory,
    human_collaboration,
    context,
    arguments,
    *,
    page_cache=None,
):
    from meta_research.errors import ContractViolation
    from meta_research.research_content import _reading_quest

    source = arguments.get('source')
    if source not in {'research_notes', 'research_note_body'}:
        raise SemanticMcpError('stage_context_source_invalid')
    if 'context_pack_ref' in arguments:
        raise ContractViolation('input.invalid', path='context_pack_ref', message='Companion calls omit context_pack_ref.')
    if 'predecessor_ref' in arguments:
        raise ContractViolation('input.invalid', path='predecessor_ref', message='Companion calls omit predecessor_ref.')
    try:
        quest_ref = _reading_quest(
            agent_runtime,
            context,
            source_quest_ref=arguments.get('source_quest_ref'),
            human_collaboration=human_collaboration,
        )
        question_ref = arguments.get('question_ref')
        if question_ref is not None:
            question = research_graph.query_question_by_ref(question_ref)
            if question is None or question.quest_ref != quest_ref:
                raise SemanticMcpError('research_note_source_unbound')
        index_page = None
        if source == 'research_notes':
            raw_value = research_memory.query_question_research_notes(
                quest_ref=quest_ref,
                question_ref=question_ref,
                offset=arguments.get('index_offset', 0),
            )
            value = {
                **raw_value,
                'items': [
                    _strip_companion_note_hashes(item) if isinstance(item, dict) else item
                    for item in raw_value.get('items', ())
                ],
            }
            source_ref = question_ref or quest_ref
            index_page = {key: raw_value[key] for key in ('offset', 'limit', 'next_offset')}
            identity = None
        else:
            source_ref = arguments.get('source_ref')
            if not isinstance(source_ref, str) or not source_ref:
                raise SemanticMcpError('research_note_source_unbound')
            raw_value = research_memory.read_question_research_note(
                quest_ref=quest_ref,
                question_ref=question_ref,
                version_ref=source_ref,
            )
            ref_obj = raw_value.get('reference')
            value = {
                'reference': _strip_companion_note_hashes(ref_obj) if isinstance(ref_obj, dict) else ref_obj,
                'body': raw_value.get('body'),
            }
            identity = ('companion', quest_ref, question_ref, source, source_ref)
        page = context_read_page(
            value,
            path=arguments.get('path', []),
            offset=arguments.get('offset', 0),
            limit=int(arguments.get('limit', DEFAULT_BYTE_PAGE_LIMIT)),
            cache=page_cache,
            identity=identity,
            source_ref=str(source_ref),
        )
    except ContextReadError as error:
        raise SemanticMcpError(error.code, error.details) from error
    except ValueError as error:
        raise SemanticMcpError(str(error)) from error
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    clean_page = {k: v for k, v in page.items() if k not in {'content_hash', 'offset_unit'}}
    return {
        **clean_page,
        'quest_ref': quest_ref,
        'source': source,
        'source_ref': source_ref,
        'index_page': index_page,
    }


def _read_stage_research_notes(advancement_engine, agent_runtime, research_memory, context, arguments, *, page_cache=None):
    source = arguments.get('source')
    if source not in {'research_notes', 'research_note_body'}:
        raise SemanticMcpError('stage_context_source_invalid')
    if 'source_quest_ref' in arguments:
        raise SemanticMcpError('content_quest_not_authorized')
    request = _request(advancement_engine, agent_runtime, context)
    if arguments.get('context_pack_ref') is not None and arguments.get('context_pack_ref') != request.context_pack_ref:
        raise SemanticMcpError('stage_context_ref_unbound')
    pack = request.context_pack
    question = request.accepted_question
    source_ref = request.context_pack_ref
    index_page = None
    try:
        note_question_ref = question.question_ref
        if 'predecessor_ref' in arguments:
            predecessor_ref = arguments['predecessor_ref']
            if not isinstance(predecessor_ref, str) or not predecessor_ref:
                raise SemanticMcpError('research_note_predecessor_unbound')
            predecessor = _predecessor(advancement_engine, request, predecessor_ref)
            if predecessor is None:
                raise SemanticMcpError('research_note_predecessor_unbound')
            note_question_ref = predecessor['closure']['transition'].get('source_question_ref')
            if not isinstance(note_question_ref, str) or not note_question_ref:
                raise SemanticMcpError('research_note_predecessor_unbound')
        if arguments.get('question_ref') is not None and arguments.get('question_ref') != note_question_ref:
            raise SemanticMcpError('research_note_source_unbound')
        if source == 'research_notes':
            value = research_memory.query_question_research_notes(
                quest_ref=question.quest_ref,
                question_ref=note_question_ref,
                offset=arguments.get('index_offset', 0),
            )
            source_ref = note_question_ref
            index_page = {key: value[key] for key in ('offset', 'limit', 'next_offset')}
            identity = None
        else:
            source_ref = arguments.get('source_ref')
            if not isinstance(source_ref, str) or not source_ref:
                raise SemanticMcpError('research_note_source_unbound')
            value = research_memory.read_question_research_note(
                quest_ref=question.quest_ref,
                question_ref=note_question_ref,
                version_ref=source_ref,
            )
            identity = (
                request.context_pack_ref,
                request.context_pack_hash,
                source,
                source_ref,
                arguments.get('version_ref'),
            )
        page = context_read_page(
            value,
            path=arguments.get('path', []),
            offset=arguments.get('offset', 0),
            limit=int(arguments.get('limit', DEFAULT_BYTE_PAGE_LIMIT)),
            cache=page_cache,
            identity=identity,
            source_ref=str(source_ref),
        )
    except ContextReadError as error:
        raise SemanticMcpError(error.code, error.details) from error
    except ValueError as error:
        raise SemanticMcpError(str(error)) from error
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {
        **page,
        'context_pack_ref': request.context_pack_ref,
        'context_pack_hash': request.context_pack_hash,
        'source': source,
        'source_ref': source_ref,
        'index_page': index_page,
    }


def read_stage_context(advancement_engine, agent_runtime, research_graph, research_memory, context, arguments, *, page_cache=None, human_collaboration=None):
    source = arguments.get('source')
    request=_request(advancement_engine,agent_runtime,context)
    if arguments.get('context_pack_ref') is not None and arguments.get('context_pack_ref')!=request.context_pack_ref:
        raise SemanticMcpError('stage_context_ref_unbound')
    pack=request.context_pack
    question=request.accepted_question
    source_ref=request.context_pack_ref
    index_page=None
    try:
        if source=='context_pack':
            value=pack
        elif source in {'bundle_initial_target_plan', 'bundle_target', 'bundle_target_commit'}:
            source_ref, value = _bundle_source(research_graph, request, context, arguments)
        elif source=='question':
            source_ref=question.content_ref
            value=research_memory.read_question_content(question.content_ref,question.content_hash)
        elif source=='literature_records':
            binding=pack.get('literature_binding')
            if binding is None:
                binding=pack.get('question_literature_input',{}).get('binding')
            if not isinstance(binding,dict) or not isinstance(binding.get('revision_ref'),str):
                raise SemanticMcpError('stage_literature_revision_unbound')
            source_ref=binding['revision_ref']
            exact=research_memory.query_question_literature_revision_ref(question_ref=question.question_ref,revision_ref=source_ref)
            if exact is None or (literature_reference(exact) if binding.get('kind')=='QuestionLiteratureReference' else exact)!=binding:
                raise SemanticMcpError('stage_literature_revision_unbound')
            value=exact['records']
        elif source in {'scientific_outcome','predecessor_closure'}:
            source_ref=arguments.get('source_ref')
            if not isinstance(source_ref,str) or not source_ref:
                raise SemanticMcpError('stage_scientific_source_unbound')
            predecessor=_predecessor(advancement_engine,request,source_ref)
            if source=='predecessor_closure':
                if predecessor is None:
                    raise SemanticMcpError('stage_predecessor_source_unbound')
                value=predecessor['closure']
            else:
                source_question_ref=question.question_ref if predecessor is None else predecessor['closure']['transition']['source_question_ref']
                value=research_graph.read_question_scientific_outcome(quest_ref=question.quest_ref,question_ref=source_question_ref,outcome_ref=source_ref)
        else:
            raise SemanticMcpError('stage_context_source_invalid')
        identity = (
            request.context_pack_ref, request.context_pack_hash, source, source_ref, arguments.get('version_ref'))
        page=context_read_page(value,path=arguments.get('path',[]),offset=arguments.get('offset',0),limit=int(arguments.get('limit',DEFAULT_BYTE_PAGE_LIMIT)),
            cache=page_cache, identity=identity, source_ref=str(source_ref))
    except ContextReadError as error:
        raise SemanticMcpError(error.code, error.details) from error
    except ValueError as error:
        raise SemanticMcpError(str(error)) from error
    except OwnerConflict as error:
        raise SemanticMcpError(error.code, error.details) from error
    return {**page,'context_pack_ref':request.context_pack_ref,'context_pack_hash':request.context_pack_hash,
        'source':source,'source_ref':source_ref,'index_page':index_page}


def stage_context_operations(*, advancement_engine, agent_runtime, research_graph, research_memory, human_collaboration=None):
    page_cache = ExactContextPages()
    return (SemanticOperation(semantic_operation_id=STAGE_CONTEXT_OPERATION_ID,
        owning_module='research_memory',
        description='Unified UTF-8 byte reader for the 8 frozen stage handoff aspects: 5 shared (context_pack, question, literature_records, scientific_outcome [6-field outcome + next_cycle/complete_quest transition], predecessor_closure) and 3 Bundle-only (bundle_initial_target_plan, bundle_target, bundle_target_commit). context_pack_ref is optional on authenticated stage channels. All sources use UTF-8 byte offsets (default 16384, max 65536).',
        return_description='Returns exact frozen stage data in canonical 8-key BytePageEnvelope ({source_ref, entry_path, text, offset, next_offset, total_bytes, complete, access_path}); complete=true and next_offset=null on EOF/empty.',
        error_descriptions={
            'semantic_call_scope_stale': 'The current stage root, attempt or fence no longer matches the Owner; recover through the current authorized root.',
            'stage_context_ref_unbound': 'context_pack_ref must match this stage request\'s frozen context.',
            'stage_bundle_source_unbound': 'The exact source is not accepted within this Bundle graph and current stage scope.',
            'stage_bundle_version_unbound': 'The source version hash does not match. Never substitute a newer version.',
            'stage_predecessor_source_unbound': 'The requested predecessor is not the exact accepted predecessor bound to this successor.',
        },
        input_schema={'type':'object','properties':{
            'context_pack_ref':{'type':'string','minLength':1,'maxLength':256},
            'source':{'type':'string','enum':[
                'context_pack','question','literature_records',
                'scientific_outcome','predecessor_closure',
                'bundle_initial_target_plan','bundle_target','bundle_target_commit',
            ]},
            'source_ref':{'type':'string','maxLength':256},
            'version_ref':{'type':'string','minLength':1,'maxLength':256},
            'path':{'type':'array','maxItems':16,'default':[],'items':{'type':'string','maxLength':256}},
            'offset':{'type':'integer','minimum':0,'default':0,'description':'Offset in UTF-8 bytes.'},
            'limit':{'type':'integer','minimum':1,'maximum':MAX_BYTE_PAGE_LIMIT,'default':DEFAULT_BYTE_PAGE_LIMIT,'description':f'Chunk size in UTF-8 bytes (1..{MAX_BYTE_PAGE_LIMIT}, default {DEFAULT_BYTE_PAGE_LIMIT}).'},
        },
            'required':['source'],'additionalProperties':False},
        output_schema={'type':'object'},
        handler=lambda context,arguments:read_stage_context(advancement_engine,agent_runtime,research_graph,research_memory,context,arguments,page_cache=page_cache,human_collaboration=human_collaboration)),
        SemanticOperation(semantic_operation_id='research_memory.research_notes.read',
            owning_module='research_memory',
            description='Read bounded research-note summaries or an exact immutable note version. context_pack_ref is optional on stage channels; Companion omits context_pack_ref/predecessor_ref and may filter by question_ref or read another authorized Quest via source_quest_ref. Explanations do not replace formal metrics or input bindings.',
            return_description='Returns canonical 8-key UTF-8 BytePageEnvelope (default 16384, max 65536; complete=true and next_offset=null at EOF/empty). Target calls omit context_pack_ref and predecessor_ref and read only this Target, its frozen upstream Targets and selected note versions. index_page.next_offset continues the version index via index_offset.',
            error_descriptions={
                'semantic_call_scope_stale': 'The current root, attempt or fence no longer matches the Owner.',
                'stage_context_ref_unbound': 'Stage context_pack_ref must match the frozen request.',
                'research_note_predecessor_unbound': 'The requested predecessor is not bound to the current stage.',
                'content_quest_not_authorized': 'Cross-Quest reading requires Companion role with active broad_research authorization.',
            },
            input_schema={'type':'object','properties':{
                'context_pack_ref':{'type':'string','minLength':1,'maxLength':256},
                'source':{'type':'string','enum':['research_notes','research_note_body']},
                'source_ref':{'type':'string','maxLength':256},
                'predecessor_ref':{'type':'string','minLength':1,'maxLength':256},
                'question_ref':{'type':'string','minLength':1,'maxLength':256,'description':'Optional Question filter (Companion may filter one Question or omit to browse the Quest).'},
                'source_quest_ref':{'type':'string','minLength':1,'maxLength':256,'description':'Companion-only authorized cross-Quest target.'},
                'path':{'type':'array','maxItems':16,'default':[],'items':{'type':'string','maxLength':256}},
                'offset':{'type':'integer','minimum':0,'default':0},'limit':{'type':'integer','minimum':1,'maximum':MAX_BYTE_PAGE_LIMIT,'default':DEFAULT_BYTE_PAGE_LIMIT},
                'index_offset':{'type':'integer','minimum':0,'default':0}},
                'required':['source'],'additionalProperties':False},
            output_schema={'type':'object'},
            handler=lambda context,arguments:(
                read_target_research_notes(agent_runtime,research_memory,context,arguments)
                if context.root_kind == 'target'
                else _read_companion_research_notes(agent_runtime,research_graph,research_memory,human_collaboration,context,arguments,page_cache=page_cache)
                if context.root_kind == 'companion'
                else _read_stage_research_notes(advancement_engine,agent_runtime,research_memory,context,arguments,page_cache=page_cache)
            )))
