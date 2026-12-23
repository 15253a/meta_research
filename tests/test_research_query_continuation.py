import pytest
from sqlalchemy import event, text

from meta_research.errors import DomainRejected
from meta_research.owners.common import OwnerConflict
from meta_research.research_content import discover_questions
from test_public_manual_question_lifecycle import _build_runtime as _runtime, _accept_root_question

def _quest(runtime, prefix):
    quest_ref, question_ref = _accept_root_question(runtime, prefix)
    return runtime.owners.research_graph.query_question_history_by_ref(question_ref)


def test_question_page_binds_query_and_owner_state_not_other_quests(tmp_path):
    runtime = _runtime(tmp_path / 'query')
    try:
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        question = _quest(runtime, 'one')
        first = discover_questions(graph, memory, quest_ref=question.quest_ref, limit=1)
        _quest(runtime, 'unrelated')
        statements = []
        def capture(conn, cursor, statement, params, context, many):
            statements.append(statement)
        event.listen(graph._database._engine, 'before_cursor_execute', capture)
        second = discover_questions(graph, memory, quest_ref=question.quest_ref,
                                    offset=1, limit=1, query_revision=first['query_revision'])
        event.remove(graph._database._engine, 'before_cursor_execute', capture)
        assert second['items'] == []
        assert second['next_offset'] is None
        assert len([s for s in statements if s.startswith('SELECT')]) <= 2
        with pytest.raises(DomainRejected):
            discover_questions(graph, memory, quest_ref=question.quest_ref,
                               query='different', offset=1, query_revision=first['query_revision'])
        with graph._database.write() as connection:
            connection.execute(text('UPDATE rg_question_lifecycle SET status=:status WHERE question_ref=:ref'),
                               {'status': 'pruned', 'ref': question.question_ref})
        with pytest.raises(DomainRejected):
            discover_questions(graph, memory, quest_ref=question.quest_ref,
                               offset=1, query_revision=first['query_revision'])
        cont = discover_questions(graph, memory, quest_ref=question.quest_ref, offset=1)
        assert cont['items'] == [] and cont['next_offset'] is None
    finally:
        runtime.close()


def test_empty_question_search_has_explicit_meaning(tmp_path):
    runtime = _runtime(tmp_path / 'empty')
    try:
        question = _quest(runtime, 'one')
        result = discover_questions(runtime.owners.research_graph, runtime.owners.research_memory,
                                    quest_ref=question.quest_ref, query='absent-term')
        assert result['total'] == 0 and result['items'] == []
        assert result['next_offset'] is None
    finally:
        runtime.close()


@pytest.mark.parametrize('entry', ['datasets', 'environments'])
def test_resource_entry_continuation_binds_selected_owner_records(tmp_path, entry):
    from test_research_datasets import _asset, _dataset
    from test_research_environments import _environment
    runtime = _runtime(tmp_path / entry)
    try:
        graph = runtime.owners.research_graph
        if entry == 'datasets':
            binding = _asset(runtime, content=b'dataset continuation fixture', key='cont-asset')
            create = lambda key: _dataset(graph, key, binding=binding)
        else:
            create = lambda key: _environment(graph, key=key, semantic_key='equipment:' + key)
        read = getattr(graph, 'query_' + entry)
        create('one'); create('two')
        first = read(limit=1)
        second = read(limit=1, offset=first['next_offset'], query_revision=first['query_revision'])
        assert len(second['items']) == 1 and second['next_offset'] is None
        create('three')
        with pytest.raises(DomainRejected):
            read(limit=1, offset=first['next_offset'], query_revision=first['query_revision'])
    finally:
        runtime.close()


def test_literature_empty_scan_page_is_not_absence_and_reader_stays_exact(tmp_path):
    from test_literature_bounded_content import make_corpus, SmallCorpusProvider
    from meta_research.research_content import discover_literature, read_content, read_literature_paper
    runtime, request, snapshot, revision = make_corpus(tmp_path / 'literature', SmallCorpusProvider())
    try:
        graph, memory = runtime.owners.research_graph, runtime.owners.research_memory
        args = dict(quest_ref=request.accepted_question.quest_ref, query='no-such-title', limit=1)
        no_match = discover_literature(graph, memory, **args)
        assert no_match['items'] == [] and no_match['total'] == 0
        assert no_match['next_offset'] is None
        first_page = discover_literature(graph, memory, quest_ref=args['quest_ref'], limit=1)
        assert len(first_page['items']) == 1 and first_page['next_offset'] == 1
        assert first_page['total'] > 1
        second_page = discover_literature(graph, memory, quest_ref=args['quest_ref'], limit=1,
            offset=first_page['next_offset'], query_revision=first_page['query_revision'])
        assert len(second_page['items']) == 1
        selected = first_page['items'][0]
        sel_reader = selected['reader'].get('arguments', selected['reader'])
        paper = read_literature_paper(graph, memory, quest_ref=args['quest_ref'], **sel_reader)
        assert paper['status'] == 'accepted' and paper['result']['paper_id'] == selected['paper_id']
        j_reader = paper['result']['items'][0]['reader']['arguments']
        result = read_content(graph, memory, quest_ref=args['quest_ref'], **j_reader, limit=128)
        assert len(result['text'].encode()) <= 128 and result['source_ref'] == j_reader['source_ref']
        # Unrelated stage commits that do not cite any literature record must NOT
        # invalidate literature pagination, whereas genuine literature fact changes must.
        with graph._database.write() as connection:
            connection.execute(text("UPDATE rm_idea_outcome_contents SET payload_hash=:hash WHERE "
                "request_ref IN (SELECT request_ref FROM ae_stage_run_requests WHERE quest_ref=:quest)"),
                {'hash':'0' * 64,'quest':args['quest_ref']})
        still_valid = discover_literature(graph, memory, quest_ref=args['quest_ref'], limit=1,
            offset=first_page['next_offset'], query_revision=first_page['query_revision'])
        assert len(still_valid['items']) == 1
        graph.register_literature(quest_ref=args['quest_ref'], record_ref='doi:10.1000/changed-lit',
            title='Newly registered literature', source='Publisher', fulltext_status='missing',
            asset_bindings=[], idempotency_key='lit-rev-change')
        with pytest.raises(DomainRejected):
            discover_literature(graph, memory, quest_ref=args['quest_ref'], limit=1,
                offset=first_page['next_offset'], query_revision=first_page['query_revision'])
    finally:
        runtime.close()
