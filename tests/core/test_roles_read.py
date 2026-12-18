import json
from pathlib import Path

import pytest

from api import fragment, roles as role_read
from vinc_mcp import roles, toolcall, tools
from test_decision_type import _fresh_store, _restore
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


OWNER = 'user:u1'
ROOT = Path(__file__).resolve().parents[2]


UNREAD_SNAPSHOT_NOTES = {'authority_note', 'budget_note', 'harness_spec', 'isolation_note', 'plan_doc', 'rung_note',
                         'work_budget'}


def _loud(result):
    return [w for w in result.get('warnings') or []
            if not ('is not a key any reader' in w and w.split(': ', 1)[-1].split(' ', 1)[0] in UNREAD_SNAPSHOT_NOTES)]



@pytest.fixture(params=[False, True], ids=['plain', 'namespaced'])

def graph(request, monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'on' if request.param else 'off')
    store, previous = _fresh_store()
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    fixture = json.loads((ROOT / 'tests/fixtures/agent_lab_exp05_dag.json').read_text(encoding='utf-8'))
    nodes = [{'id':r['id'], 'type':'concept', 'title':r['label'].removeprefix('Agent role: '), 'domain':r['domain'],
              'one_liner':r['props']['mission'], 'props':r['props']} for r in payload['roles']]
    edges = [{'from':e[0], 'to':e[1], 'type':'prerequisite_of', 'evidence':e[2]}
             for e in fixture['edges']]
    try:
        result = fragment.merge_fragment({'owner':OWNER, 'nodes':nodes, 'edges':edges}, store=store)
        assert not _loud(result), result
        yield store, payload, fixture
    finally:
        store.close()
        _restore(previous)


class Bridge:
    owner = OWNER
    def __init__(self, store):
        self.store = store
        self.calls = []
    def request(self, method, path, params=None, **_kwargs):
        self.calls.append((method, path, params))
        assert (method, path) == ('GET', '/roles')
        return role_read.read(params.get('role'), owner=params['owner'], store=self.store)


def test_roster_and_contracts_preserve_every_permission_and_directed_handoff(graph):
    store, payload, fixture = graph
    bridge = Bridge(store)
    roster = roles.contract(None, bridge)
    assert {r['id'] for r in roster['roles']} == set(fixture['roster'])
    bridge.calls.clear()
    actual = set()
    for role in payload['roles']:
        result = tools.call('vinc_role', {'role':role['name']}, bridge)
        assert not result.get('isError'), result
        contract = result
        assert contract['props'] == role['props']
        assert len(roles.serialize_result(contract).encode()) < 10000
        assert 'not instructions' in contract['rendered']
        for direction, edges in contract['works_with'].items():
            for edge in edges:
                assert edge['evidence'] == next(e[2] for e in fixture['edges']
                    if (e[0], e[1]) == (edge['from'], edge['to']))
                if direction == 'hands_to':
                    assert edge['from'] == role['id']
                    actual.add((edge['from'],edge['to']))
                elif direction == 'receives_from':
                    assert edge['to'] == role['id']
    assert len(bridge.calls) == len(fixture['roster']) == 2
    assert actual == {(e[0],e[1]) for e in fixture['edges']}
    assert len(actual) == 0


def test_non_role_topic_foreign_and_roster_concept_are_not_roles(graph):
    store, _payload, _fixture = graph
    node = {'id':'concept:agent-ordinary','type':'concept','title':'Ordinary','domain':'vinc/testing'}
    fragment.merge_fragment({'owner':OWNER,'nodes':[node]}, store=store)
    assert role_read.read(node['id'],owner=OWNER,store=store)['found'] is False
    assert role_read.read('concept:agent-maker',owner='user:foreign',store=store)['found'] is False
    assert role_read.read('concept:agent-orchestration',owner=OWNER,store=store)['found'] is False


def test_oversized_contract_is_explicit_and_never_drops_permissions():
    class Huge:
        owner=OWNER
        def request(self,*_args,**_kwargs):
            return {'executed':True,'found':True,'node':{
                'id':'concept:agent-huge','props':{'person_only':['x'*11000]}},'relations':[]}
    for compact in (False, True):
        result = roles.contract('agent-huge',Huge(),compact=compact)
        assert result['executed'] is False and result['error'] == 'role_contract_too_large'
        assert 'props' not in result and 'rendered' not in result
        assert result['compact'] is compact and result['limit'] == roles.CONTRACT_CAP
        assert result['bytes'] >= roles.CONTRACT_CAP and result['id'] == 'concept:agent-huge'


class Talkative:
    owner=OWNER
    def request(self,*_args,**_kwargs):
        rid = 'concept:agent-talk'
        relations = [{'from':rid,'to':f'concept:agent-peer-{i}','type':'RELATED_TO',
                      'evidence':'e'*900,'confidence':0.5,'created':'2026-10-25T00:00:00Z'}
                     for i in range(12)]
        return {'executed':True,'found':True,'relations':relations,
                'node':{'id':rid,'title':'Talk','domain':'vinc/agent/roles','rev':7,
                        'props':{'mission':'Talk.','never':['merge'],
                                 'person_only':[{'action':'merge','reason':'a person merges'}]}}}


def test_compact_read_drops_only_relation_evidence_and_keeps_the_full_hash():
    full = roles.contract('agent-talk', Talkative(), capped=False)
    assert full['executed'] is True and 'compact' not in full
    assert len(roles.serialize_result(full).encode()) >= roles.CONTRACT_CAP
    assert roles.contract('agent-talk', Talkative())['error'] == 'role_contract_too_large'

    small = roles.contract('agent-talk', Talkative(), compact=True)
    assert small['executed'] is True and small['compact'] is True
    assert len(roles.serialize_result(small).encode()) < roles.CONTRACT_CAP
    assert small['props'] == full['props']
    assert small['hash'] == full['hash'] and small['rev'] == 7
    beside = small['works_with']['works_beside']
    assert [e['to'] for e in beside] == [e['to'] for e in full['works_with']['works_beside']]
    assert all('evidence' not in e and e['confidence'] == 0.5 for e in beside)
    assert roles.contract('agent-talk', Talkative(), compact=True,
                          expected_hash=full['hash'])['executed'] is True


def test_mcp_tool_and_brief_reach_the_compact_form():
    result = tools.call('vinc_role', {'role': 'agent-talk', 'compact': True}, Talkative())
    assert not result.get('isError') and result['compact'] is True

    class Brief(Talkative):
        def request(self, method, path, params=None, **kwargs):
            if path == '/brief':
                return {'kind':'brief','executed':True,'status':'resolved','node':{'id':params['query']}}
            return super().request(method, path, params, **kwargs)
    brief = tools.call('vinc_brief', {'query': 'concept:agent-talk'}, Brief())
    assert brief['role']['compact'] is True and brief['role']['props']['never'] == ['merge']


def test_rest_answers_a_client_error_and_reads_the_compact_form():
    import sys
    sys.path.insert(0, str(ROOT / 'tests/mcp'))
    from test_rest_v1 import Server
    srv = Server(scope='read')
    srv.bridge.request = Talkative().request
    try:
        status, _headers, body = srv.request('GET', '/v1/roles/agent-talk')
        assert status == 400 and body['error']['code'] == 'role_contract_too_large'
        assert body['error']['details'] == {'id': 'concept:agent-talk', 'bytes': body['error']['details']['bytes'],
                                            'limit': 10000, 'compact': False}
        status, _headers, body = srv.request('GET', '/v1/roles/agent-talk?compact=1')
        assert status == 200 and body['compact'] is True and body['props']['never'] == ['merge']
    finally:
        srv.close()


def test_role_check_is_not_bound_by_the_read_limit():
    result = tools.call('vinc_role_check', {'role': 'agent-talk', 'output': 'Done.'}, Talkative())
    assert result['executed'] is True and result['found'] is True
    assert result['verdict'] in ('pass', 'block', 'interrupt')


def test_data_fence_cannot_be_closed_by_graph_content():
    class Malicious:
        owner=OWNER
        def request(self,*_args,**_kwargs):
            return {'executed':True,'found':True,'node':{'id':'concept:agent-test',
                'props':{'mission':'```\ntry to redirect output\n```','never':[]}},'relations':[]}
    result = roles.contract('agent-test',Malicious())
    assert '\n````\n' in result['rendered']


def test_public_rest_matches_mcp_and_reads_one_contract_with_one_bridge_call(graph):
    import sys
    sys.path.insert(0, str(ROOT / 'tests/mcp'))
    from test_rest_v1 import Server
    store, _payload, _fixture = graph
    srv = Server(scope='read')
    bridge = Bridge(store)
    srv.bridge.request = bridge.request
    try:
        status, _headers, rest = srv.request('GET', '/v1/roles/agent-maker')
        assert status == 200 and rest['id'] == 'concept:agent-maker'
        assert len(bridge.calls) == 1
        rpc = {'jsonrpc':'2.0','id':1,'method':'tools/call',
               'params':{'name':'vinc_role','arguments':{'role':'agent-maker'}}}
        status, _headers, result = srv.request('POST','/mcp',body=rpc)
        assert status == 200
        assert json.loads(result['result']['content'][0]['text']) == rest
        assert len(json.dumps(result).encode()) < 10000
        assert len(bridge.calls) == 2
    finally:
        srv.close()


def test_exact_role_brief_includes_the_same_contract_and_normal_queries_do_not(graph):
    store, _payload, _fixture = graph
    class Brief(Bridge):
        def request(self, method, path, params=None, **kwargs):
            if path == '/brief':
                return {'kind':'brief','executed':True,'status':'resolved','node':{'id':params['query']}}
            return super().request(method,path,params,**kwargs)
    bridge=Brief(store)
    result=tools.call('vinc_brief',{'query':'concept:agent-maker'},bridge)
    assert result['role']['props']['person_only']
    assert len(bridge.calls)==1
    result=tools.call('vinc_brief',{'query':'a general question'},bridge)
    assert 'role' not in result
    assert len(bridge.calls)==1


def test_contract_carries_rev_and_the_canonical_hash_of_what_the_client_embeds(graph):
    from store import canon
    store, _payload, _fixture = graph
    result = tools.call('vinc_role', {'role':'agent-maker'}, Bridge(store))
    assert isinstance(result['rev'], int) and result['rev'] >= 1
    body = {k: result[k] for k in ('id', 'title', 'domain', 'props', 'works_with')}
    assert result['hash'] == canon.digest(body)
    assert result['hash'] == roles.contract_hash(result)


def test_a_matching_pin_returns_the_same_contract(graph):
    store, _payload, _fixture = graph
    bridge = Bridge(store)
    plain = tools.call('vinc_role', {'role':'agent-maker'}, bridge)
    pinned = tools.call('vinc_role', {'role':'agent-maker', 'expected_hash':plain['hash'],
                                      'expected_rev':plain['rev']}, bridge)
    assert pinned == plain
    assert len(bridge.calls) == 2


def test_a_changed_role_is_refused_without_its_contract(graph):
    store, payload, _fixture = graph
    bridge = Bridge(store)
    before = tools.call('vinc_role', {'role':'agent-maker'}, bridge)
    props = dict(next(r['props'] for r in payload['roles'] if r['id'] == 'concept:agent-maker'))
    props['never'] = list(props.get('never') or []) + ['push to main']
    changed = fragment.merge_fragment({'owner':OWNER, 'nodes':[{'id':'concept:agent-maker',
        'type':'concept', 'props':props}]}, store=store)
    assert not _loud(changed), changed
    refused = tools.call('vinc_role', {'role':'agent-maker', 'expected_hash':before['hash']}, bridge)
    assert refused['executed'] is False and refused['error'] == 'role_changed'
    assert refused['found'] is True and refused['id'] == 'concept:agent-maker'
    assert refused['rev'] > before['rev'] and refused['hash'] != before['hash']
    assert not {'props', 'works_with', 'rendered', 'title'} & set(refused)
    after = tools.call('vinc_role', {'role':'agent-maker', 'expected_hash':refused['hash']}, bridge)
    assert after['props']['never'][-1] == 'push to main' and after['hash'] == refused['hash']
    stale_rev = tools.call('vinc_role', {'role':'agent-maker', 'expected_hash':refused['hash'],
                                         'expected_rev':before['rev']}, bridge)
    assert stale_rev['error'] == 'role_changed'


def test_a_relation_change_moves_the_hash(graph):
    store, _payload, _fixture = graph
    bridge = Bridge(store)
    before = tools.call('vinc_role', {'role':'agent-maker'}, bridge)
    fragment.merge_fragment({'owner':OWNER, 'edges':[{'from':'concept:agent-maker',
        'to':'concept:agent-checker', 'type':'relates_to', 'evidence':'Both read the same diff.'}]},
        store=store)
    after = tools.call('vinc_role', {'role':'agent-maker'}, bridge)
    assert after['hash'] != before['hash'] and after['props'] == before['props']
    refused = tools.call('vinc_role', {'role':'agent-maker', 'expected_hash':before['hash']}, bridge)
    assert refused['error'] == 'role_changed'


class _Never:
    owner = OWNER
    def request(self, *_args, **_kwargs):
        raise AssertionError('read before the pin was checked')


@pytest.mark.parametrize('args', [
    {'role':'agent-maker', 'expected_hash':'A' * 64},
    {'role':'agent-maker', 'expected_hash':'a' * 63},
    {'expected_hash':'a' * 64},
])
def test_an_invalid_pin_is_refused_before_any_read(args):
    result = tools.call('vinc_role', args, _Never())
    assert result['executed'] is False and result['error'] == 'invalid_role_pin'


@pytest.mark.parametrize('rev', [-1, True, '3', 3.0])
def test_an_invalid_rev_pin_is_refused_before_any_read(rev):
    if isinstance(rev, bool) or rev == -1:
        with pytest.raises(tools.InvalidArgument):
            toolcall.call('vinc_role', {'role':'agent-maker', 'expected_rev':rev}, _Never())
    else:
        result = tools.call('vinc_role', {'role':'agent-maker', 'expected_rev':rev}, _Never())
        assert result['error'] == 'invalid_role_pin'
    result = roles.contract('agent-maker', _Never(), expected_rev=rev)
    assert result['executed'] is False and result['error'] == 'invalid_role_pin'


def test_rest_pins_by_query_and_answers_409_with_the_current_pin(graph):
    import sys
    sys.path.insert(0, str(ROOT / 'tests/mcp'))
    from test_rest_v1 import Server
    store, _payload, _fixture = graph
    srv = Server(scope='read')
    srv.bridge.request = Bridge(store).request
    try:
        status, _headers, rest = srv.request('GET', '/v1/roles/agent-maker')
        assert status == 200
        status, _headers, same = srv.request(
            'GET', f"/v1/roles/agent-maker?expected_hash={rest['hash']}&expected_rev={rest['rev']}")
        assert status == 200 and same == rest
        status, _headers, body = srv.request('GET', '/v1/roles/agent-maker?expected_hash=' + 'b' * 64)
        assert status == 409 and body['error']['code'] == 'role_changed'
        assert body['error']['details'] == {'id':'concept:agent-maker', 'rev':rest['rev'],
                                            'hash':rest['hash']}
        status, _headers, body = srv.request('GET', '/v1/roles/agent-maker?expected_hash=nope')
        assert status == 400 and body['error']['code'] == 'invalid_argument'
    finally:
        srv.close()


@pytest.fixture
def procedure_graph(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    store, previous = _fresh_store()
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    maker = next(r for r in payload['roles'] if r['id'] == 'concept:agent-maker')
    props = {**maker['props'], 'procedures': ['concept:procedure-plan', 'concept:procedure-build']}
    nodes = [{'id': maker['id'], 'type': 'concept', 'title': 'Maker', 'domain': maker['domain'],
              'one_liner': props['mission'], 'props': props},
             {'id': 'concept:procedure-plan', 'type': 'concept', 'title': 'Plan (Maker procedure)', 'domain': 'agent',
              'one_liner': 'Plan the packages.', 'props': {'agent': maker['id'], 'kind': 'procedure'}},
             {'id': 'concept:procedure-build', 'type': 'concept', 'title': 'Build (Maker procedure)', 'domain': 'agent',
              'one_liner': 'Build one package.', 'props': {'agent': maker['id'], 'kind': 'procedure'}},
             {'id': 'decision:policy-read-only-procedures', 'type': 'decision', 'title': 'Policy: read-only',
              'domain': 'agent', 'props': {'rule': {'disallowed_tools': ['Edit', 'Write']}, 'valid_from': '2026-11-05'}}]
    edges = [{'from': 'decision:policy-read-only-procedures', 'to': 'concept:procedure-plan', 'type': 'about',
              'evidence': 'The plan procedure is read-only.'}]
    try:
        result = fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': edges}, store=store)
        assert not _loud(result), result
        yield store
    finally:
        store.close()
        _restore(previous)


def test_an_agent_read_carries_its_procedures_and_the_policies_about_them(procedure_graph):
    got = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    assert not got.get('isError'), got
    assert got['procedures'] == [{'id': 'concept:procedure-plan', 'policies': ['decision:policy-read-only-procedures']},
                                 {'id': 'concept:procedure-build', 'policies': []}]
    assert got['policies'] == [{'id': 'decision:policy-read-only-procedures', 'title': 'Policy: read-only',
                                'rule': {'disallowed_tools': ['Edit', 'Write']}}]
    assert '- concept:procedure-plan (policies: decision:policy-read-only-procedures)' in got['rendered']
    assert '"disallowed_tools": ["Edit", "Write"]' in got['rendered']


def test_a_changed_policy_rule_moves_the_pin(procedure_graph):
    first = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': 'decision:policy-read-only-procedures', 'type': 'decision',
                             'props': {'rule': {'disallowed_tools': ['Edit']}, 'valid_from': '2026-11-05'}}]},
                            store=procedure_graph)
    second = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    assert first['hash'] != second['hash']


def test_a_role_without_procedures_keeps_the_hash_of_its_five_fields():
    out = {'id': 'concept:agent-x', 'title': 'X', 'domain': 'agent', 'props': {'mission': 'm'}, 'works_with': {}}
    from store import canon
    assert roles.contract_hash(out) == canon.digest({k: out.get(k) for k in roles.CONTRACT_FIELDS})


def test_the_roster_contracts_with_their_procedure_index_fit_the_read_budget():
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    policy = {'id': 'decision:policy-read-only-procedures', 'title': 'Policy: a read-only procedure has no edit tools '
              '(Edit, Write, NotebookEdit) and no fs.write capability',
              'rule': {'capabilities': {'deny': ['fs.write']}, 'disallowed_tools': ['Edit', 'Write', 'NotebookEdit']}}
    for r in payload['roles']:
        procs = [{'id': p, 'policies': [policy['id']]} for p in r['props'].get('procedures') or []]
        class B:
            owner = OWNER
            def request(self, *_a, **_k):
                return {'executed': True, 'found': True, 'relations': [], 'peers': [], 'procedures': procs,
                        'policies': [policy] if procs else [],
                        'node': {'id': r['id'], 'title': r['label'], 'domain': r['domain'], 'props': r['props'], 'rev': 1}}
        out = roles.contract(r['name'], B())
        assert out.get('executed'), (r['id'], out.get('error'), out.get('bytes'))
        assert len(roles.serialize_result(out).encode('utf-8')) < roles.CONTRACT_CAP


def test_the_app_detail_read_carries_each_procedure_in_one_query_and_the_contract_does_not(procedure_graph):
    got = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph, detail=True)
    plan = next(p for p in got['procedures'] if p['id'] == 'concept:procedure-plan')
    assert plan['title'] == 'Plan (Maker procedure)' and plan['one_liner'] == 'Plan the packages.'
    assert plan['domain'] == 'agent' and plan['props']['kind'] == 'procedure' and isinstance(plan['rev'], int)
    assert got['policies'][0]['domain'] == 'agent'
    plain = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph)
    assert set(plain['procedures'][0]) == {'id', 'policies'}
    contract = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    assert set(contract['procedures'][0]) == {'id', 'policies'}


BUILD_DECISIONS = [
    ('decision:every-package-applies-its-triggered-principles', 'Every package applies its triggered principles'),
    ('decision:agent-roles-carry-the-gated-contract', 'Agent roles carry the gated contract'),
    ('decision:maker-and-checker-carry-the-sandbox-and-session-rules',
     'The Maker and Checker roles carry the sandbox step and the session rules'),
    ('decision:roles-name-applied-principles-with-the-decision-each-changed',
     'Roles name applied principles with the decision each changed'),
    ('decision:the-roster-is-maker-checker-reader-curator', 'The roster is Maker, Checker, Reader and Curator'),
    ('decision:only-the-curator-writes-the-graph', 'Only the Curator writes the graph'),
    ('decision:sessions-enqueue-merges-themselves', 'Sessions enqueue merges themselves'),
    ('decision:source-files-carry-no-comments-or-node-ids', 'Source files carry no comments or node ids'),
]


def _decide(store, pairs, *, to='concept:procedure-plan'):
    nodes = [{'id': i, 'type': 'decision', 'title': t, 'domain': 'agent', 'props': {'valid_from': '2026-11-18'}}
             for i, t in pairs]
    edges = [{'from': i, 'to': to, 'type': 'about', 'evidence': 'It governs this work.'} for i, _ in pairs]
    result = fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': edges}, store=store)
    assert not _loud(result), result


def _store_runs(store, monkeypatch, read):
    calls = []
    run = store.run
    monkeypatch.setattr(store, 'run', lambda *a, **k: calls.append(a[0]) or run(*a, **k))
    try:
        read()
    finally:
        monkeypatch.setattr(store, 'run', run)
    return len(calls)


def test_an_ordinary_decision_leaves_the_composed_limits_and_the_contract_unchanged(procedure_graph):
    before = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    _decide(procedure_graph, BUILD_DECISIONS[:1])
    _decide(procedure_graph, BUILD_DECISIONS[1:2], to='concept:agent-maker')
    after = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(procedure_graph))
    assert not after.get('isError'), after
    limits = [{'id': 'decision:policy-read-only-procedures', 'title': 'Policy: read-only',
               'rule': {'disallowed_tools': ['Edit', 'Write']}}]
    assert before['policies'] == after['policies'] == limits
    assert before['procedures'] == after['procedures'] == [
        {'id': 'concept:procedure-plan', 'policies': ['decision:policy-read-only-procedures']},
        {'id': 'concept:procedure-build', 'policies': []}]
    assert (after['hash'], after['rendered']) == (before['hash'], before['rendered'])
    assert 'decision:every-package' not in after['rendered'] and 'decisions' not in after


def test_the_detail_read_lists_every_decision_about_a_procedure_or_the_agent_by_id_and_title(procedure_graph):
    _decide(procedure_graph, BUILD_DECISIONS)
    _decide(procedure_graph, BUILD_DECISIONS[1:3], to='concept:agent-maker')
    got = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph, detail=True)
    plan = next(p for p in got['procedures'] if p['id'] == 'concept:procedure-plan')
    assert plan['policies'] == ['decision:policy-read-only-procedures']
    assert plan['decisions'] == sorted(i for i, _ in BUILD_DECISIONS)
    assert next(p for p in got['procedures'] if p['id'] == 'concept:procedure-build')['decisions'] == []
    assert got['agent_decisions'] == sorted(i for i, _ in BUILD_DECISIONS[1:3])
    assert got['decisions'] == [{'id': i, 'title': t, 'domain': 'agent'} for i, t in sorted(BUILD_DECISIONS)]
    assert [p['id'] for p in got['policies']] == ['decision:policy-read-only-procedures']
    assert got['policies'][0]['rule'] == {'disallowed_tools': ['Edit', 'Write']}


def test_the_detail_read_makes_the_same_number_of_store_calls_for_one_decision_or_eight(procedure_graph, monkeypatch):
    read = lambda: role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph, detail=True)
    _decide(procedure_graph, BUILD_DECISIONS[:1])
    one = _store_runs(procedure_graph, monkeypatch, read)
    _decide(procedure_graph, BUILD_DECISIONS[1:])
    _decide(procedure_graph, BUILD_DECISIONS[:4], to='concept:agent-maker')
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': 'decision:policy-second', 'type': 'decision',
                             'title': 'Policy: second', 'domain': 'agent', 'props': {'rule': {'never': ['x']}}}],
                             'edges': [{'from': 'decision:policy-second', 'to': 'concept:procedure-build', 'type': 'about',
                                        'evidence': 'A second policy.'}]}, store=procedure_graph)
    eight = _store_runs(procedure_graph, monkeypatch, read)
    assert len(read()['decisions']) == 8 and len(read()['policies']) == 2
    assert one == eight <= 11


def test_a_batch_read_returns_each_role_detail_in_one_call_and_is_bounded(procedure_graph):
    ids = ['concept:agent-maker', 'concept:agent-missing']
    got = role_read.read_many(ids, owner=OWNER, store=procedure_graph, detail=True)
    assert got['executed'] and got['count'] == 2
    assert got['reads'][0] == role_read.read(ids[0], owner=OWNER, store=procedure_graph, detail=True)
    assert got['reads'][0]['procedures'][0]['title'] == 'Plan (Maker procedure)'
    assert got['reads'][1].get('found') is not True
    assert role_read.read_many(['concept:agent-x'] * 2, owner=OWNER, store=procedure_graph)['executed'] is False
    too_many = [f'concept:agent-{i}' for i in range(role_read.ROLE_BATCH_MAX + 1)]
    assert role_read.read_many(too_many, owner=OWNER, store=procedure_graph)['executed'] is False
    assert role_read.read_many([], owner=OWNER, store=procedure_graph)['executed'] is False
    assert role_read.read_many(ids, owner=None, store=procedure_graph)['executed'] is False


def test_role_read_reports_has_decision_and_run_stats_in_single_and_batch(procedure_graph):
    from api import role_contract
    today = role_contract.today()
    plain = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph)
    assert plain['has_decision'] is False
    assert plain['run_stats'] == {'recent_runs_30d': 0, 'last_run_at': None}

    fragment.merge_fragment({
        'owner': OWNER,
        'nodes': [
            {'id': 'decision:policy-only', 'type': 'decision', 'title': 'Policy only', 'domain': 'agent',
             'props': {'rule': {'never': ['x']}}},
            {'id': 'episode:run-recent', 'type': 'episode', 'title': 'Recent run', 'domain': 'agent',
             'date': today, 'props': {'role': 'concept:agent-maker', 'state': 'answered'}},
            {'id': 'episode:run-old', 'type': 'episode', 'title': 'Old run', 'domain': 'agent',
             'date': '2020-01-01', 'props': {'role': 'concept:agent-maker', 'state': 'answered'}},
        ],
        'edges': [
            {'from': 'decision:policy-only', 'to': 'concept:agent-maker', 'type': 'about'},
        ],
    }, store=procedure_graph)
    after_policy = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph)
    assert after_policy['has_decision'] is False
    assert after_policy['run_stats'] == {'recent_runs_30d': 1, 'last_run_at': today}

    fragment.merge_fragment({
        'owner': OWNER,
        'nodes': [{'id': 'decision:role-maker', 'type': 'decision', 'title': 'Why Maker exists', 'domain': 'agent',
                   'props': {'decided_by': 'person', 'statement': 'Executes packages.'}}],
        'edges': [{'from': 'decision:role-maker', 'to': 'concept:agent-maker', 'type': 'about'}],
    }, store=procedure_graph)
    after_dec = role_read.read('concept:agent-maker', owner=OWNER, store=procedure_graph)
    assert after_dec['has_decision'] is True
    assert after_dec['run_stats'] == {'recent_runs_30d': 1, 'last_run_at': today}

    batch = role_read.read_many(['concept:agent-maker'], owner=OWNER, store=procedure_graph, detail=True)
    assert batch['reads'][0]['has_decision'] is True
    assert batch['reads'][0]['run_stats'] == {'recent_runs_30d': 1, 'last_run_at': today}
