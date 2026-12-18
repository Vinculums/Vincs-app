import pytest

from api import fragment, query, role_contract, roles as role_read
from test_decision_type import _fresh_store, _restore

OWNER = 'user:u1'
MAKER, CHECKER = 'concept:agent-maker', 'concept:agent-checker'


def _agent(rid, title):
    return {'id': rid, 'type': 'concept', 'title': title, 'domain': 'agent',
            'one_liner': title + ' works.', 'props': {'tier': 'execute', 'mission': title + ' works.'}}


def _rule(slug, scope):
    return {'id': 'decision:policy-' + slug, 'type': 'decision', 'title': slug, 'domain': 'agent',
            'props': {'rule': {'forbid': ['merge']}, **({'scope': scope} if scope is not None else {})}}


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    store, previous = _fresh_store()
    nodes = [_agent(MAKER, 'Maker'), _agent(CHECKER, 'Checker'),
             _rule('everyone', {'kind': 'space'}),
             _rule('maker-only', {'kind': 'agents', 'agents': [MAKER]}),
             _rule('checker-only', {'kind': 'agents', 'agents': [CHECKER]}),
             _rule('unscoped', None)]
    try:
        result = fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': []}, store=store)
        assert result.get('executed') is not False, result
        yield store
    finally:
        store.close()
        _restore(previous)


def _ids(got):
    return sorted(p['id'] for p in got.get('policies') or [])


def test_an_agent_resolves_only_the_common_rules_in_its_scope(scoped):
    maker = role_read.read(MAKER, owner=OWNER, store=scoped)
    checker = role_read.read(CHECKER, owner=OWNER, store=scoped)
    assert _ids(maker) == ['decision:policy-everyone', 'decision:policy-maker-only']
    assert _ids(checker) == ['decision:policy-checker-only', 'decision:policy-everyone']
    everyone = next(p for p in maker['policies'] if p['id'] == 'decision:policy-everyone')
    assert everyone['scope'] == {'kind': 'space'} and everyone['rule'] == {'forbid': ['merge']}


def test_a_scope_change_moves_the_rule_between_agents(scoped):
    rev = query.node('decision:policy-maker-only', owner=OWNER, store=scoped)['node']['rev']
    got = fragment.merge_fragment({'owner': OWNER, 'nodes': [
        {'id': 'decision:policy-maker-only', 'type': 'decision', 'expected_rev': rev,
         'props_patch': {'scope': {'kind': 'agents', 'agents': [CHECKER]}}}]}, store=scoped)
    assert got.get('executed') is not False, got
    assert _ids(role_read.read(MAKER, owner=OWNER, store=scoped)) == ['decision:policy-everyone']
    assert 'decision:policy-maker-only' in _ids(role_read.read(CHECKER, owner=OWNER, store=scoped))
    rev = query.node('decision:policy-maker-only', owner=OWNER, store=scoped)['node']['rev']
    got = fragment.merge_fragment({'owner': OWNER, 'nodes': [
        {'id': 'decision:policy-maker-only', 'type': 'decision', 'expected_rev': rev,
         'props_patch': {'scope': {'kind': 'space', 'agents': []}}}]}, store=scoped)
    assert got.get('executed') is not False and not any('refused' in w for w in got.get('warnings') or []), got
    assert 'decision:policy-maker-only' in _ids(role_read.read(MAKER, owner=OWNER, store=scoped))


@pytest.mark.parametrize('scope,agent,expected', [
    ({'kind': 'space'}, MAKER, True),
    ({'kind': 'space', 'agents': []}, CHECKER, True),
    ({'kind': 'agents', 'agents': [MAKER]}, MAKER, True),
    ({'kind': 'agents', 'agents': [MAKER]}, CHECKER, False),
    ({'kind': 'agents', 'agents': []}, MAKER, False),
    ({'kind': 'procedures'}, MAKER, False),
    (None, MAKER, False),
])
def test_scope_applies(scope, agent, expected):
    assert role_contract.scope_applies(scope, agent) is expected


@pytest.mark.parametrize('scope', [
    'space', {'kind': 'everyone'}, {'kind': 'agents'}, {'kind': 'agents', 'agents': ['decision:policy-x']},
    {'kind': 'space', 'agents': [MAKER]},
])
def test_the_policy_contract_refuses_a_malformed_scope(scope):
    _, refused = role_contract.policy_check({'id': 'decision:policy-x', 'props': {'rule': {'forbid': ['merge']},
                                                                                 'scope': scope}}, created=True)
    assert refused and 'scope' in refused[0]


@pytest.mark.parametrize('scope', [{'kind': 'space'}, {'kind': 'agents', 'agents': [MAKER, CHECKER]}])
def test_the_policy_contract_accepts_a_scope(scope):
    _, refused = role_contract.policy_check({'id': 'decision:policy-x', 'props': {'rule': {'forbid': ['merge']},
                                                                                 'scope': scope}}, created=True)
    assert refused == []
