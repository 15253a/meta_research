"""Authenticated, paged reading of a stage's frozen inputs and scoped history."""
from meta_research.context_presentation import ContextReadError, ExactContextPages, context_read_page, literature_reference, reasoning_handoff_reference
from meta_research.owners.common import OwnerConflict, canonical_hash
from meta_research.bundle_source_projection import target_projection, target_commit_projection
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
            value = target_commit_projection(commit)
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


def read_stage_context(advancement_engine, agent_runtime, research_graph, research_memory, context, arguments, *, page_cache=None, human_collaboration=None):
    source = arguments.get('source')
    if source in {'research_notes', 'research_note_body'} and context.root_kind == 'target':
        return read_target_research_notes(agent_runtime, research_memory, context, arguments)
    if source == 'creation_basis':
        from meta_research.creation_basis import read_creation_basis
        if 'context_pack_ref' in arguments:
            if context.root_kind in {'idea', 'plan', 'bundle', 'reasoning'}:
                req = _request(advancement_engine, agent_runtime, context)
                if arguments['context_pack_ref'] != req.context_pack_ref:
                    raise SemanticMcpError('stage_context_ref_unbound')
            else:
                raise SemanticMcpError('stage_context_ref_unbound')
        if 'basis_ref' not in arguments or 'expected_basis_hash' not in arguments:
            missing = 'basis_ref' if 'basis_ref' not in arguments else 'expected_basis_hash'
            raise SemanticMcpError('semantic_input_schema_mismatch', {
                'path': [missing],
                'message': f'{missing} is required for source=creation_basis.',
                'correction': 'Supply basis_ref and expected_basis_hash from the bound creation basis.',
            })
        basis_args = {
            'basis_ref': arguments['basis_ref'],
            'expected_basis_hash': arguments['expected_basis_hash'],
            'view': arguments.get('view', 'understanding'),
        }
        for key in ('source_quest_ref', 'material_key', 'snapshot_ref', 'entry_path', 'offset'):
            if key in arguments:
                basis_args[key] = arguments[key]
        if 'limit' in arguments:
            basis_args['limit'] = min(int(arguments['limit']), 65536)
        result = read_creation_basis(research_memory, agent_runtime, human_collaboration, context, basis_args)
        return {'offset_unit': 'bytes', **result, 'source': 'creation_basis'}
    if source == 'plan_evidence_page':
        from meta_research.semantic_owner_gateway import _read_plan_evidence_page
        page_args: dict[str, object] = {}
        if 'index_offset' in arguments:
            page_args['offset'] = arguments['index_offset']
        elif 'offset' in arguments:
            page_args['offset'] = arguments['offset']
        if 'limit' in arguments:
            page_args['limit'] = min(int(arguments['limit']), 256)
        result = _read_plan_evidence_page(advancement_engine, agent_runtime, research_graph, context, page_args)
        if 'context_pack_ref' in arguments and arguments['context_pack_ref'] != result['context_pack_ref']:
            raise SemanticMcpError('stage_context_ref_unbound')
        return {**result, 'source': 'plan_evidence_page', 'offset_unit': 'items'}
    if source == 'plan_evidence':
        from meta_research.semantic_owner_gateway import _read_plan_evidence_content
        for req_key in ('target_commit_ref', 'asset_version_ref', 'content_hash', 'role_ref'):
            if req_key not in arguments:
                raise SemanticMcpError('semantic_input_schema_mismatch', {
                    'path': [req_key],
                    'message': f'{req_key} is required for source=plan_evidence.',
                    'correction': 'Supply target_commit_ref, asset_version_ref, content_hash and role_ref from plan_evidence_page.',
                })
        pe_args = {
            'target_commit_ref': arguments['target_commit_ref'],
            'asset_version_ref': arguments['asset_version_ref'],
            'content_hash': arguments['content_hash'],
            'role_ref': arguments['role_ref'],
        }
        if 'offset' in arguments:
            pe_args['offset'] = arguments['offset']
        if 'limit' in arguments:
            pe_args['limit'] = min(int(arguments['limit']), 32768)
        result = _read_plan_evidence_content(advancement_engine, agent_runtime, research_graph, research_memory, context, pe_args)
        if 'context_pack_ref' in arguments and arguments['context_pack_ref'] != result['context_pack_ref']:
            raise SemanticMcpError('stage_context_ref_unbound')
        # CRITICAL OFFSET UNIT GUARD: plan_evidence slices by UTF-8 characters, never bytes.
        return {**result, 'source': 'plan_evidence', 'offset_unit': 'chars'}
    if source == 'reasoning_evidence':
        from meta_research.semantic_owner_gateway import _read_reasoning_evidence, _reasoning_stage_run
        if 'context_pack_ref' in arguments:
            req, _run = _reasoning_stage_run(advancement_engine, agent_runtime, context)
            if arguments['context_pack_ref'] != req.context_pack_ref:
                raise SemanticMcpError('stage_context_ref_unbound')
        re_args: dict[str, object] = {}
        if 'index_offset' in arguments:
            re_args['offset'] = arguments['index_offset']
        elif 'offset' in arguments:
            re_args['offset'] = arguments['offset']
        if 'limit' in arguments:
            re_args['limit'] = min(int(arguments['limit']), 32)
        if 'max_bytes' in arguments:
            re_args['max_bytes'] = arguments['max_bytes']
        result = _read_reasoning_evidence(advancement_engine, agent_runtime, context, re_args)
        return {**result, 'source': 'reasoning_evidence', 'offset_unit': 'items'}
    if source == 'reasoning_context':
        from meta_research.semantic_owner_gateway import _read_reasoning_context, _reasoning_stage_run
        req, _run = _reasoning_stage_run(advancement_engine, agent_runtime, context)
        if 'context_pack_ref' in arguments and arguments['context_pack_ref'] != req.context_pack_ref:
            raise SemanticMcpError('stage_context_ref_unbound')
        raw_context = _read_reasoning_context(advancement_engine, agent_runtime, context, {})
        try:
            page = context_read_page(
                raw_context,
                path=arguments.get('path', []),
                offset=arguments.get('offset', 0),
                limit=min(int(arguments.get('limit', 8192)), 16384),
                cache=page_cache,
                identity=(req.context_pack_ref, req.context_pack_hash, 'reasoning_context'),
            )
        except ContextReadError as error:
            raise SemanticMcpError(error.code, error.details) from error
        except ValueError as error:
            raise SemanticMcpError(str(error)) from error
        return {
            **page,
            'context_pack_ref': req.context_pack_ref,
            'context_pack_hash': req.context_pack_hash,
            'source': 'reasoning_context',
            'source_ref': req.request_ref,
            'index_page': None,
        }

    if not arguments.get('context_pack_ref'):
        raise SemanticMcpError(
            'semantic_input_schema_mismatch',
            {
                'recovery_owner': 'agent',
                'path': ['context_pack_ref'],
                'message': f"source={source!r} requires context_pack_ref.",
                'correction': 'Pass context_pack_ref from provider_context_view alongside source.',
            },
        )
    request=_request(advancement_engine,agent_runtime,context)
    if arguments.get('context_pack_ref')!=request.context_pack_ref:
        raise SemanticMcpError('stage_context_ref_unbound')
    pack=request.context_pack
    question=request.accepted_question
    source_ref=request.context_pack_ref
    index_page=None
    try:
        note_question_ref=question.question_ref
        if source in {'research_notes','research_note_body'} and 'predecessor_ref' in arguments:
            predecessor_ref=arguments['predecessor_ref']
            if not isinstance(predecessor_ref,str) or not predecessor_ref:
                raise SemanticMcpError('research_note_predecessor_unbound')
            predecessor=_predecessor(advancement_engine,request,predecessor_ref)
            if predecessor is None:
                raise SemanticMcpError('research_note_predecessor_unbound')
            note_question_ref=predecessor['closure']['transition'].get('source_question_ref')
            if not isinstance(note_question_ref,str) or not note_question_ref:
                raise SemanticMcpError('research_note_predecessor_unbound')
        if source=='context_pack':
            value=pack
        elif source in {'bundle_initial_target_plan', 'bundle_target', 'bundle_target_commit'}:
            source_ref, value = _bundle_source(research_graph, request, context, arguments)
        elif source in {'creation_understanding','creation_corrections','creation_sources'}:
            binding=pack.get('creation_basis')
            if not isinstance(binding,dict):
                raise SemanticMcpError('stage_creation_basis_unbound')
            basis=research_memory.creation_bases.for_question(question.question_ref,question.quest_ref)
            if basis is None or research_memory.creation_bases.reference(basis)!=binding:
                raise SemanticMcpError('stage_creation_basis_unbound')
            source_ref=basis['basis_ref']
            value=(basis['understanding'] if source=='creation_understanding' else basis['corrections'] if source=='creation_corrections' else research_memory.creation_bases.source_views(basis))
        elif source=='question':
            source_ref=question.content_ref
            value=research_memory.read_question_content(question.content_ref,question.content_hash)
        elif source=='research_notes':
            value=research_memory.query_question_research_notes(quest_ref=question.quest_ref,
                question_ref=note_question_ref,offset=arguments.get('index_offset',0))
            source_ref=note_question_ref
            index_page={key:value[key] for key in ('offset','limit','next_offset')}
        elif source=='research_note_body':
            source_ref=arguments.get('source_ref')
            if not isinstance(source_ref,str) or not source_ref:
                raise SemanticMcpError('research_note_source_unbound')
            value=research_memory.read_question_research_note(quest_ref=question.quest_ref,
                question_ref=note_question_ref,version_ref=source_ref)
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
        elif source in {'question_history','question_index','evidence_index'}:
            index_offset=arguments.get('index_offset',0)
            if type(index_offset)is not int or index_offset<0:
                raise SemanticMcpError('stage_context_page_invalid')
            if source=='question_history':
                value=research_graph.query_question_research_history(quest_ref=question.quest_ref,question_ref=question.question_ref,
                    offset=index_offset,limit=12,query_revision=arguments.get('query_revision'))
            elif source=='question_index':
                value=research_graph.query_active_question_page(quest_ref=question.quest_ref,offset=index_offset,limit=12,focus_question_ref=question.question_ref)
            else:
                page,refs=research_graph.query_evidence_reference_page(question.quest_ref,offset=index_offset,limit=32)
                value={**page,'items':list(refs)}
            index_page={k:v for k,v in value.items() if k in {'total_count','shown_count','offset','next_offset','query_revision'}}
            source_ref=question.question_ref if source=='question_history' else question.quest_ref
        else:
            raise SemanticMcpError('stage_context_source_invalid')
        # Source resolution and all current scope checks above run even on a
        # representation hit. Current history has no exact revision identity.
        identity = None if source in {'question_history', 'question_index', 'evidence_index', 'research_notes', 'creation_sources'} else (
            request.context_pack_ref, request.context_pack_hash, source, source_ref, arguments.get('version_ref'))
        page=context_read_page(value,path=arguments.get('path',[]),offset=arguments.get('offset',0),limit=min(int(arguments.get('limit',8192)),16384),
            cache=page_cache, identity=identity)
    except ContextReadError as error:
        raise SemanticMcpError(error.code, error.details) from error
    except ValueError as error:
        raise SemanticMcpError(str(error)) from error
    except OwnerConflict as error:
        details = error.details
        if source == 'question_history' and error.code in {'research_query_changed', 'research_query_revision_required'}:
            details = dict(details or {})
            if error.code == 'research_query_changed':
                details['path'] = ['index_offset']
                details['correction'] = 'Restart at index_offset=0 and offset=0 without query_revision.'
            else:
                details['correction'] = 'Keep the first index page query_revision; otherwise restart index_offset=0 and offset=0.'
        raise SemanticMcpError(error.code, details) from error
    return {**page,'context_pack_ref':request.context_pack_ref,'context_pack_hash':request.context_pack_hash,
        'source':source,'source_ref':source_ref,'index_page':index_page}


def stage_context_operations(*, advancement_engine, agent_runtime, research_graph, research_memory, human_collaboration=None):
    page_cache = ExactContextPages()
    return (SemanticOperation(semantic_operation_id=STAGE_CONTEXT_OPERATION_ID,
        owning_module='research_memory',
        description='Unified reader for frozen stage inputs, research notes, creation basis, plan evidence, reasoning evidence/context, and scoped history. IMPORTANT offset units: source=plan_evidence uses CHARACTER offsets (offset_unit="chars"); source=plan_evidence_page and source=reasoning_evidence paginate by item index (offset_unit="items"); source=creation_basis returns "utf8_bytes" for view=understanding, "bytes" for raw file chunks, or "entries" for directory listings; all other JSON sources use UTF-8 BYTE offsets (offset_unit="utf8_bytes"). Always check the returned offset_unit before advancing offset.',
        return_description='Returns exact bound data with an explicit offset_unit ("chars" for plan_evidence, "items" for plan_evidence_page/reasoning_evidence, "bytes"/"entries" for creation_basis source/literature views, "utf8_bytes" for all JSON byte readers). Oversized limit values are safely clamped to each source\'s server bound. For UTF-8 byte streams, returns <=16384 bytes with exact content_hash; next_offset=null ends the stream. For index_page sources, follow index_page.next_offset via index_offset and reset byte offset to 0.',
        error_descriptions={
            'semantic_call_scope_stale': 'The current stage root, attempt or fence no longer matches the Owner; recover through the current authorized root.',
            'stage_context_ref_unbound': 'context_pack_ref must match this stage request\'s frozen context.',
            'stage_bundle_source_unbound': 'The exact source is not accepted within this Bundle graph and current stage scope.',
            'stage_bundle_version_unbound': 'The source version hash does not match. Never substitute a newer version.',
            'stage_predecessor_source_unbound': 'The requested predecessor is not the exact accepted predecessor bound to this successor.',
            'stage_context_page_invalid': 'The history index offset is invalid; use the returned index_page continuation.',
            'research_query_changed': 'The Question scope or its Owner history changed; restart the history query from its first page.',
            'plan_evidence_ref_unbound': 'The requested plan evidence binding is not accepted in this Plan Quest.',
            'creation_basis_unbound': 'The requested creation basis is not authorized for the current scope.',
        },
        input_schema={'type':'object','properties':{
            'context_pack_ref':{'type':'string','minLength':1,'maxLength':256},
            'source':{'type':'string','enum':[
                'context_pack','question','literature_records',
                'creation_understanding','creation_corrections','creation_sources','creation_basis',
                'research_notes','research_note_body',
                'plan_evidence_page','plan_evidence',
                'reasoning_evidence','reasoning_context',
                'scientific_outcome','predecessor_closure',
                'question_history','question_index','evidence_index',
                'bundle_initial_target_plan','bundle_target','bundle_target_commit',
            ]},
            'source_ref':{'type':'string','maxLength':256},
            'version_ref':{'type':'string','pattern':'^[0-9a-f]{64}$'},
            'predecessor_ref':{'type':'string','minLength':1,'maxLength':256},
            'query_revision':{'type':'string','pattern':'^[0-9a-f]{64}$'},
            'path':{'type':'array','maxItems':16,'default':[],'items':{'type':'string','maxLength':256}},
            'offset':{'type':'integer','minimum':0,'default':0,'description':'Offset in characters for source=plan_evidence (offset_unit=chars), item index for plan_evidence_page/reasoning_evidence, or UTF-8 bytes for all other sources (offset_unit=utf8_bytes).'},
            'limit':{'type':'integer','minimum':1,'maximum':65536,'default':8192,'description':'Chunk size in the source\'s offset_unit (chars for plan_evidence up to 32768, items for plan_evidence_page/reasoning_evidence, UTF-8 bytes for other sources).'},
            'index_offset':{'type':'integer','minimum':0,'default':0},
            'max_bytes':{'type':'integer','minimum':1024,'maximum':32768,'default':16384},
            'basis_ref':{'type':'string','minLength':1,'maxLength':256},
            'expected_basis_hash':{'type':'string','minLength':64,'maxLength':64},
            'view':{'type':'string','enum':['understanding','source','literature'],'default':'understanding'},
            'material_key':{'type':'string','maxLength':256},
            'snapshot_ref':{'type':'string','minLength':1,'maxLength':256},
            'entry_path':{'type':'string','minLength':1,'maxLength':4096},
            'source_quest_ref':{'type':'string','minLength':1,'maxLength':256},
            'target_commit_ref':{'type':'string','minLength':1,'maxLength':256},
            'asset_version_ref':{'type':'string','minLength':1,'maxLength':256},
            'content_hash':{'type':'string','pattern':'^[0-9a-f]{64}$'},
            'role_ref':{'type':'string','minLength':1,'maxLength':256},
        },
            'required':['source'],'additionalProperties':False},
        output_schema={'type':'object'},
        handler=lambda context,arguments:read_stage_context(advancement_engine,agent_runtime,research_graph,research_memory,context,arguments,page_cache=page_cache,human_collaboration=human_collaboration)),
        SemanticOperation(semantic_operation_id='research_memory.research_notes.read',
            owning_module='research_memory',
            description='Read bounded research-note summaries or an exact immutable note version. For Stage/Target scope and byte/index pagination, read this operation\'s tools.contracts.read contract. Explanations do not replace formal metrics or input bindings.',
            return_description='Stage calls require context_pack_ref; optional predecessor_ref selects an accepted frozen predecessor within the same Quest. Target calls omit both and read only this Target, its frozen upstream Targets and selected note versions. next_offset=null ends the UTF-8 JSON byte stream even if complete=false; index_page.next_offset continues the version index via index_offset with byte offset reset to 0. index_offset pages 12 versions for Targets; source_ref selects an exact version for research_note_body. summary_only is display metadata, not an argument.',
            error_descriptions={
                'semantic_call_scope_stale': 'The current root, attempt or fence no longer matches the Owner.',
                'stage_context_ref_unbound': 'Stage context_pack_ref must match the frozen request.',
                'research_note_predecessor_unbound': 'The requested predecessor is not bound to the current stage.',
            },
            input_schema={'type':'object','properties':{
                'context_pack_ref':{'type':'string','minLength':1,'maxLength':256},
                'source':{'type':'string','enum':['research_notes','research_note_body']},
                'source_ref':{'type':'string','maxLength':256},
                'predecessor_ref':{'type':'string','minLength':1,'maxLength':256},
                'path':{'type':'array','maxItems':16,'default':[],'items':{'type':'string','maxLength':256}},
                'offset':{'type':'integer','minimum':0,'default':0},'limit':{'type':'integer','minimum':1,'maximum':16384,'default':8192},
                'index_offset':{'type':'integer','minimum':0,'default':0}},
                'required':['source'],'additionalProperties':False},
            output_schema={'type':'object'},
            handler=lambda context,arguments:read_target_research_notes(agent_runtime,research_memory,context,arguments)
                if context.root_kind == 'target' else read_stage_context(advancement_engine,agent_runtime,research_graph,research_memory,context,arguments,page_cache=page_cache)))
