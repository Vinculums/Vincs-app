import pytest

from api import fragment, query, role_contract, roles as api_roles
from vinc_mcp import roles as mcp_roles, tools
from test_decision_type import _fresh_store, _restore

OWNER = 'user:synthetic-role-discovery'


def role(slug, domain='ai/english/voice/girlfriend', **props):
    contract = dict(mission='Synthetic role mission', tier='execute', rung='fast',
                    never=['change production'], person_only=[], job_title=slug,
                    team='Synthetic team', team_role='member')
    contract.update(props)
    return dict(id='concept:agent-' + slug, type='concept', title=slug, domain=domain,
                one_liner='Synthetic role mission', props=contract)


@pytest.fixture(params=[False, True], ids=['plain', 'namespaced'])
def graph(request, monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'on' if request.param else 'off')
    store, keep = _fresh_store()
    try:
        yield store
    finally:
        store.close()
        _restore(keep)


def ingest(store, nodes, edges=(), owner=OWNER):
    got = fragment.merge_fragment(dict(owner=owner, nodes=nodes, edges=list(edges)), store=store)
    assert got['executed'], got
    return got


class Bridge:
    owner = OWNER
    def __init__(self, store):
        self.store, self.calls = store, []
    def request(self, method, path, params=None, **kwargs):
        self.calls.append((method, path, params))
        assert (method, path) == ('GET', '/roles')
        return api_roles.read(params.get('role'), owner=params['owner'], store=self.store,
                              limit=params.get('limit'), offset=params.get('offset', 0))


def test_topics_contracts_and_legacy_compatibility(graph):
    nodes = [role('english'), role('deep', 'science/math/teaching/advanced'),
             role('legacy', 'agent'), role('old-deep', 'vinc/agent/team/ops'),
             role('inactive', active=False), role('ordinary', mission=''),
             dict(id='concept:agent-document', type='concept', title='Document',
                  domain='ai/english', props={'doc_id': 'synthetic-doc'}),
             dict(id='concept:agent-orchestration', type='concept', title='Roster', domain='agent'),
             dict(id='concept:ordinary', type='concept', title='Ordinary', domain='agent')]
    nodes[2]['props'] = {'job_title': 'Legacy'}
    ingest(graph, nodes)
    expected = {'concept:agent-' + x for x in ('english', 'deep', 'legacy', 'old-deep')}
    got = api_roles.read(owner=OWNER, store=graph)
    assert got['executed'] and got['count'] == 4
    assert {r['id'] for r in got['roles']} == expected
    bridge = Bridge(graph)
    assert {'concept:' + p['name'] for p in mcp_roles.list_prompts(bridge)['prompts']} == expected
    for nid in expected:
        assert api_roles.read(nid, owner=OWNER, store=graph)['found']
        result = tools.call('vinc_role', {'role': nid}, bridge)
        assert result['found'] and result['id'] == nid
        assert mcp_roles.get_prompt(nid.split(':', 1)[1], {}, bridge)['messages']
    for slug in ('inactive', 'ordinary', 'document', 'orchestration'):
        assert not api_roles.read('agent-' + slug, owner=OWNER, store=graph)['found']
        with pytest.raises(ValueError, match='unknown prompt'):
            mcp_roles.get_prompt('agent-' + slug, {}, bridge)


def closed_roles():
    return [role('open'), role('hidden-flag', active=False),
            {**role('closed-column'), 'valid_until': '2000-01-01'},
            role('closed-props', valid_until='2000-01-01'),
            {**role('closed-year'), 'valid_until': '2000'},
            {**role('future-column'), 'valid_until': '2999-12-31'},
            role('future-props', valid_until='2999-12-31'),
            {**role('reopened'), 'valid_until': '2000-01-01'}]


def test_a_role_closed_only_by_valid_until_leaves_every_reader_and_a_future_date_stays(graph):
    ingest(graph, closed_roles())
    listed = {'concept:agent-' + x for x in ('open', 'future-column', 'future-props', 'reopened')}
    gone = ('hidden-flag', 'closed-column', 'closed-props', 'closed-year')
    ingest(graph, [{**role('reopened'), 'valid_until': ''}])
    assert {r['id'] for r in api_roles.read(owner=OWNER, store=graph)['roles']} == listed
    whole = api_roles.read(owner=OWNER, store=graph, roster=True)
    assert {r['id'] for r in whole['roles']} == listed and whole['count'] == 4
    assert all('valid_until' not in r for r in whole['roles'])
    bridge = Bridge(graph)
    assert {'concept:' + p['name'] for p in mcp_roles.list_prompts(bridge)['prompts']} == listed
    assert {r['id'] for r in tools.call('vinc_role', {}, bridge)['roles']} == listed
    for nid in listed:
        assert api_roles.read(nid, owner=OWNER, store=graph)['found']
        assert mcp_roles.get_prompt(nid.split(':', 1)[1], {}, bridge)['messages']
    for slug in gone:
        for ask in ('agent-' + slug, 'concept:agent-' + slug, slug):
            got = api_roles.read(ask, owner=OWNER, store=graph)
            assert got['executed'] and not got['found'], ask
        assert not tools.call('vinc_role', {'role': 'agent-' + slug}, bridge).get('found')
        with pytest.raises(ValueError, match='unknown prompt'):
            mcp_roles.get_prompt('agent-' + slug, {}, bridge)
        exported = mcp_roles.render_role_export(api_roles.read('agent-' + slug, owner=OWNER, store=graph),
                                                'skill', owner=OWNER)
        assert exported['found'] is False and 'content' not in exported


def test_a_closed_role_is_not_a_peer_and_a_future_one_is(graph):
    ingest(graph, [role('a'), {**role('gone'), 'valid_until': '2000-01-01'},
                   {**role('later'), 'valid_until': '2999-12-31'}], [
        {'from': 'concept:agent-a', 'to': 'concept:agent-gone', 'type': 'relates_to'},
        {'from': 'concept:agent-a', 'to': 'concept:agent-later', 'type': 'relates_to'}])
    got = api_roles.read('agent-a', owner=OWNER, store=graph)
    assert [e['to'] for e in got['relations']] == ['concept:agent-later']
    assert {p['id'] for p in got['peers']} == {'concept:agent-a', 'concept:agent-later'}


def test_a_role_closed_today_in_utc_is_off_the_roster_and_one_closing_tomorrow_is_on(graph, monkeypatch):
    ingest(graph, [{**role('ends-today'), 'valid_until': '2026-11-26'},
                   {**role('ends-tomorrow'), 'valid_until': '2026-11-27'},
                   role('ends-today-in-props', valid_until='2026-11-26')])
    monkeypatch.setattr(role_contract.querybase, '_today', lambda: '2026-11-26')
    assert [r['id'] for r in api_roles.read(owner=OWNER, store=graph)['roles']] == ['concept:agent-ends-tomorrow']
    monkeypatch.setattr(role_contract.querybase, '_today', lambda: '2026-11-27')
    assert api_roles.read(owner=OWNER, store=graph)['roles'] == []
    monkeypatch.setattr(role_contract.querybase, '_today', lambda: '2026-11-25')
    assert len(api_roles.read(owner=OWNER, store=graph)['roles']) == 3


@pytest.mark.parametrize('column,props_value,today,expected', [
    (None, None, '2026-11-26', True), ('', '', '2026-11-26', True),
    ('2026-11-25', None, '2026-11-26', False), ('2026-11-26', None, '2026-11-26', False),
    ('2026-11-27', None, '2026-11-26', True), (None, '2026-11-26', '2026-11-26', False),
    (None, '2026-11-27', '2026-11-26', True), ('2026-11-27', '2026-11-25', '2026-11-26', False),
    ('2026-11-25', '2026-11-27', '2026-11-26', False), ('2026', None, '2026-11-26', False),
    ('2027', None, '2026-11-26', True), ('2026-11', None, '2026-11-26', False),
    (None, False, '2026-11-26', True), (None, 20261125, '2026-11-26', True),
    ('not a date', None, '2026-11-26', True)])
def test_valid_until_from_the_column_or_props_closes_a_role_on_or_before_today(column, props_value, today, expected):
    node = role('dated', **({} if props_value is None else {'valid_until': props_value}))
    assert role_contract.is_role(node['id'], node['domain'], node['props'], valid_until=column,
                                 day=today) is expected


def test_active_false_and_proposed_still_hide_a_role_with_a_future_valid_until():
    for extra in (dict(active=False), dict(status='proposed')):
        node = role('flagged', valid_until='2999-12-31', **extra)
        assert not role_contract.is_role(node['id'], node['domain'], node['props'], valid_until='2999-12-31')
    node = role('flagged', status='retired')
    assert role_contract.is_role(node['id'], node['domain'], node['props'])


def test_a_legacy_topic_node_is_not_made_a_role_by_a_valid_until_key():
    for domain in ('agent', 'agent/principles', 'vinc/agent/roles'):
        assert not role_contract.is_role('concept:agent-principles', domain, {'valid_until': '2999-12-31'})


def test_the_events_feed_reads_only_roles_still_open(graph):
    from api import events
    ingest(graph, [role('open', reads=['doc-a']), {**role('closed-column', reads=['doc-a']), 'valid_until': '2000-01-01'},
                   role('closed-props', reads=['doc-a'], valid_until='2000-01-01'),
                   {**role('future', reads=['doc-a']), 'valid_until': '2999-12-31'}, role('off', reads=['doc-a'], active=False)])
    assert sorted(events._roles(graph, OWNER)) == ['concept:agent-future', 'concept:agent-open']


def principles_hub():
    hub = dict(id='concept:agent-principles', type='concept', title='Principles for agent work',
               domain='agent/principles', one_liner='Read the principles the task triggers.',
               props={'archive_family': 'principles', 'categories': ['work'], 'origin': 'synthetic',
                      'source': 'synthetic fixture'})
    principles = [dict(id=f'concept:principle-p{i}', type='concept', title=f'Principle {i}',
                       domain='agent/principles') for i in range(3)]
    roles = [role(s, 'agent/roles') for s in ('checker', 'curator', 'maker', 'reader')]
    edges = [{'from': p['id'], 'to': hub['id'], 'type': 'part_of', 'evidence': 'synthetic'} for p in principles]
    edges += [{'from': r['id'], 'to': hub['id'], 'type': 'relates_to', 'evidence': 'synthetic'} for r in roles]
    edges.append({'from': 'concept:agent-maker', 'to': 'concept:agent-checker', 'type': 'prerequisite_of',
                  'evidence': 'synthetic'})
    return [hub, *principles, *roles], edges


def test_principles_hub_is_not_a_role_and_paging_is_stable(graph):
    nodes, edges = principles_hub()
    ingest(graph, nodes, edges)
    expected = ['concept:agent-' + s for s in ('checker', 'curator', 'maker', 'reader')]
    whole = api_roles.read(owner=OWNER, store=graph, roster=True)
    assert [r['id'] for r in whole['roles']] == expected and whole['next_offset'] is None
    assert all('concept:agent-principles' not in (e['from'], e['to']) for e in whole['relations'])
    assert [(e['from'], e['to']) for e in whole['relations']] == [('concept:agent-maker', 'concept:agent-checker')]
    for limit in (1, 2, 3, 100):
        for _ in range(2):
            seen, offsets, offset = [], [], 0
            while True:
                page = api_roles.read(owner=OWNER, store=graph, roster=True, limit=limit, offset=offset)
                assert page['executed'], page
                seen.extend(r['id'] for r in page['roles'])
                if page['next_offset'] is None:
                    break
                assert page['next_offset'] == offset + limit
                offsets.append(offset := page['next_offset'])
            assert seen == expected, limit
            assert offsets == list(range(limit, 5, limit)), limit
    assert api_roles.read(owner=OWNER, store=graph, roster=True, limit=1, offset=3)['roles'] == []
    assert not api_roles.read('agent-principles', owner=OWNER, store=graph)['found']
    bridge = Bridge(graph)
    assert ['concept:' + p['name'] for p in mcp_roles.list_prompts(bridge)['prompts']] == expected
    listed = tools.call('vinc_role', {}, bridge)
    assert [r['id'] for r in listed['roles']] == expected
    assert not tools.call('vinc_role', {'role': 'agent-principles'}, bridge).get('found')
    maker = api_roles.read('agent-maker', owner=OWNER, store=graph)
    assert {p['id'] for p in maker['peers']} == {'concept:agent-maker', 'concept:agent-checker'}


@pytest.mark.parametrize('props', [{}, {'archive_family': 'x', 'categories': [], 'origin': 'y', 'source': 'z'},
                                   {'never': ['x'], 'person_only': []}])
def test_a_topic_node_without_a_role_key_is_not_a_role(props):
    for domain in ('agent', 'agent/principles', 'vinc/agent/roles'):
        assert not role_contract.is_role('concept:agent-principles', domain, props)
    assert role_contract.is_role('concept:agent-principles', 'agent', {**props, 'tier': 'execute'})


def test_relations_peer_contracts_and_owner_isolation(graph):
    ingest(graph, [role('a'), role('b', 'vinc/agent/roles'), role('disabled', active=False)], [
        {'from': 'concept:agent-a', 'to': 'concept:agent-b', 'type': 'prerequisite_of', 'evidence': 'synthetic'},
        {'from': 'concept:agent-a', 'to': 'concept:agent-disabled', 'type': 'relates_to'}])
    ingest(graph, [role('foreign')], owner='user:other')
    got = api_roles.read('agent-a', owner=OWNER, store=graph)
    assert [e['to'] for e in got['relations']] == ['concept:agent-b']
    assert all(p['id'] != 'concept:agent-disabled' for p in got['peers'])
    roster = api_roles.read(owner=OWNER, store=graph, roster=True, limit=1)
    assert roster['relations'] == got['relations']
    assert not api_roles.read('agent-foreign', owner=OWNER, store=graph)['found']
    assert api_roles.read(owner='user:empty-space', store=graph)['roles'] == []
    result = mcp_roles.get_prompt('agent-a', {}, Bridge(graph))
    assert 'agent-b' in result['messages'][0]['content']['text']


def test_pagination_filters_before_display_and_does_not_truncate(graph, monkeypatch):
    nodes = [role(f'page-{i:03}') for i in range(205)]
    nodes[0]['props'] = {}
    ingest(graph, nodes)
    first = api_roles.read(owner=OWNER, store=graph, limit=1)
    assert first['roles'] == [] and first['next_offset'] == 1
    seen = []
    offset = 0
    while True:
        page = api_roles.read(owner=OWNER, store=graph, roster=True, limit=100, offset=offset)
        assert page['executed'], page
        assert len(page['roles']) <= 100
        seen.extend(r['id'] for r in page['roles'])
        if page['next_offset'] is None:
            break
        offset = page['next_offset']
    assert len(seen) == len(set(seen)) == 204
    bridge = Bridge(graph)
    assert len(mcp_roles.list_prompts(bridge)['prompts']) == 204
    assert len(bridge.calls) == 3
    assert all(c[1] == '/roles' for c in bridge.calls)
    assert not api_roles.read(owner=OWNER, store=graph, roster=True, limit=101)['executed']
    assert not api_roles.read(owner=OWNER, store=graph, offset=-1)['executed']


def test_delete_and_query_errors_are_explicit(graph, monkeypatch):
    ingest(graph, [role('deleted')])
    assert query.delete_node('concept:agent-deleted', owner=OWNER, store=graph)['executed']
    assert api_roles.read(owner=OWNER, store=graph, roster=True)['roles'] == []
    monkeypatch.setattr(query, 'execute', lambda *a, **k: dict(executed=False, error='synthetic outage'))
    assert not api_roles.read(owner=OWNER, store=graph)['executed']
    with pytest.raises(ValueError, match='synthetic outage'):
        mcp_roles.list_prompts(Bridge(graph))


@pytest.mark.parametrize('props', [dict(mission=''), dict(tier='invalid'), dict(rung='opus'),
    dict(never='not a list'), dict(never=[{}]), dict(person_only=[{}]), dict(active=False)])
def test_invalid_contracts_do_not_become_roles(props):
    node = role('synthetic', **props)
    assert not role_contract.is_role(node['id'], node['domain'], node['props'])


def test_broken_page_cursor_is_an_error():
    class Broken:
        def request(self, *a, **k):
            return dict(executed=True, roles=[], next_offset=0)
    with pytest.raises(ValueError, match='pagination'):
        mcp_roles.discover_roles(Broken(), OWNER)


def test_mcp_tool_pagination_reaches_the_role_endpoint():
    class Paged:
        owner = OWNER
        def request(self, method, path, params=None, **kwargs):
            assert path == '/roles'
            assert params == dict(owner=OWNER, limit=100, offset=100)
            return dict(executed=True, roles=[], next_offset=200)
    assert tools.call('vinc_role', dict(limit=100, offset=100), Paged())['next_offset'] == 200


def test_rest_role_pagination_matches_the_committed_openapi_contract():
    from vinc_mcp import openapi_v1
    assert openapi_v1.document() == openapi_v1.generate()
    params = openapi_v1.document()['paths']['/v1/roles']['get']['parameters']
    assert {p['name'] for p in params} == {'host', 'limit', 'offset', 'rules', 'space'}
