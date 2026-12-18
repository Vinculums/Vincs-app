import argparse
import sys
from pathlib import Path

import pytest

from api import cli_parser, fragment, procedures as part_read
from api.cli_tools import tool_request
from vinc_mcp import capability_maps, rest_routes, tools
from test_decision_type import _fresh_store, _restore
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


OWNER = 'user:u1'
ROOT = Path(__file__).resolve().parents[2]
POLICY = 'decision:policy-read-only-procedures'


@pytest.fixture(params=[False, True], ids=['plain', 'namespaced'])
def graph(request, monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'on' if request.param else 'off')
    store, previous = _fresh_store()
    nodes = [{'id': 'concept:procedure-plan', 'type': 'concept', 'title': 'Plan', 'domain': 'agent',
              'one_liner': 'Plan the packages.', 'props': {'kind': 'procedure', 'reads': ['a']}},
             {'id': 'concept:procedure-build', 'type': 'concept', 'title': 'Build', 'domain': 'agent',
              'one_liner': 'Build one package.', 'props': {'kind': 'procedure'}},
             {'id': 'concept:planning', 'type': 'concept', 'title': 'Not a procedure', 'domain': 'agent'},
             {'id': POLICY, 'type': 'decision', 'title': 'Policy: read-only', 'domain': 'agent',
              'props': {'statement': 'The plan procedure edits nothing.',
                        'rule': {'disallowed_tools': ['Edit', 'Write']}, 'valid_from': '2026-11-05'}},
             {'id': 'decision:plans-are-short', 'type': 'decision', 'title': 'Plans are short', 'domain': 'agent',
              'props': {'valid_from': '2026-11-05'}}]
    edges = [{'from': POLICY, 'to': 'concept:procedure-plan', 'type': 'about', 'evidence': 'The plan is read-only.'},
             {'from': 'decision:plans-are-short', 'to': 'concept:procedure-plan', 'type': 'about',
              'evidence': 'Plans stay short.'}]
    try:
        fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': edges}, store=store)
        yield store
    finally:
        store.close()
        _restore(previous)


class Bridge:
    owner = OWNER

    def __init__(self, store):
        self.store = store
        self.calls = []

    def request(self, method, path, params=None, **_kwargs):
        self.calls.append((method, path))
        kind = {'/procedures': 'procedure', '/policies': 'policy'}[path]
        return part_read.read(kind, params.get(kind), owner=params['owner'], store=self.store,
                              limit=params.get('limit'), offset=params.get('offset', 0))


def test_the_procedure_list_has_only_procedures_and_pages(graph):
    bridge = Bridge(graph)
    got = tools.call('vinc_procedure', {}, bridge)
    assert got['kind'] == 'procedures' and got['count'] == 2
    assert [p['id'] for p in got['procedures']] == ['concept:procedure-build', 'concept:procedure-plan']
    assert got['procedures'][1] == {'id': 'concept:procedure-plan', 'title': 'Plan', 'domain': 'agent',
                                    'one_liner': 'Plan the packages.'}
    first = tools.call('vinc_procedure', {'limit': 1}, bridge)
    assert [p['id'] for p in first['procedures']] == ['concept:procedure-build'] and first['next_offset'] == 1
    second = tools.call('vinc_procedure', {'limit': 1, 'offset': 1}, bridge)
    assert [p['id'] for p in second['procedures']] == ['concept:procedure-plan'] and second['next_offset'] is None


def test_one_procedure_carries_its_policies_decisions_rev_and_hash(graph):
    from store import canon
    got = tools.call('vinc_procedure', {'procedure': 'plan'}, Bridge(graph))
    assert got['kind'] == 'procedure' and got['found'] is True and got['id'] == 'concept:procedure-plan'
    assert got['props'] == {'kind': 'procedure', 'reads': ['a']}
    assert got['policies'] == [{'id': POLICY, 'title': 'Policy: read-only',
                                'rule': {'disallowed_tools': ['Edit', 'Write']}, 'domain': 'agent'}]
    assert got['decisions'] == [{'id': 'decision:plans-are-short', 'title': 'Plans are short', 'domain': 'agent'}]
    assert isinstance(got['rev'], int)
    fields = ('id', 'title', 'domain', 'one_liner', 'props', 'policies', 'decisions')
    assert got['hash'] == canon.digest({k: got[k] for k in fields})
    assert tools.call('vinc_procedure', {'procedure': 'concept:procedure-plan'}, Bridge(graph))['hash'] == got['hash']


def test_a_changed_policy_moves_the_procedure_hash(graph):
    before = tools.call('vinc_procedure', {'procedure': 'plan'}, Bridge(graph))['hash']
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': POLICY, 'type': 'decision',
                             'props': {'rule': {'disallowed_tools': ['Edit']}, 'valid_from': '2026-11-05'}}]},
                            store=graph)
    assert tools.call('vinc_procedure', {'procedure': 'plan'}, Bridge(graph))['hash'] != before


@pytest.mark.parametrize('kind,item', [('vinc_procedure', {'procedure': 'missing'}),
                                       ('vinc_procedure', {'procedure': 'planning'}),
                                       ('vinc_policy', {'policy': 'plans-are-short'}),
                                       ('vinc_policy', {'policy': 'missing'})])
def test_unknown_or_other_ids_are_not_found(graph, kind, item):
    got = tools.call(kind, item, Bridge(graph))
    assert got['executed'] is True and got['found'] is False


def test_policies_list_and_read_with_what_they_govern(graph):
    listed = tools.call('vinc_policy', {}, Bridge(graph))
    assert listed['kind'] == 'policies'
    assert listed['policies'] == [{'id': POLICY, 'title': 'Policy: read-only', 'domain': 'agent',
                                   'statement': 'The plan procedure edits nothing.'}]
    got = tools.call('vinc_policy', {'policy': 'read-only-procedures'}, Bridge(graph))
    assert got['kind'] == 'policy' and got['id'] == POLICY and got['governs'] == ['concept:procedure-plan']
    assert got['props']['rule'] == {'disallowed_tools': ['Edit', 'Write']}
    assert len(got['hash']) == 64 and isinstance(got['rev'], int)


def test_a_read_only_key_reads_both_over_rest(graph):
    sys.path.insert(0, str(ROOT / 'tests/mcp'))
    from test_rest_v1 import Server
    srv = Server(scope='read')
    srv.bridge.request = Bridge(graph).request
    try:
        status, _h, body = srv.request('GET', '/v1/procedures?limit=1')
        assert status == 200 and body['procedures'][0]['id'] == 'concept:procedure-build'
        status, _h, body = srv.request('GET', '/v1/procedures/plan')
        assert status == 200 and body['id'] == 'concept:procedure-plan'
        status, _h, body = srv.request('GET', '/v1/policies')
        assert status == 200 and body['count'] == 1
        status, _h, body = srv.request('GET', '/v1/policies/read-only-procedures')
        assert status == 200 and body['governs'] == ['concept:procedure-plan']
        status, _h, body = srv.request('GET', '/v1/policies/missing')
        assert status == 404 and body['error']['code'] == 'not_found'
    finally:
        srv.close()


def test_the_verbs_are_reads_on_every_surface():
    for name in ('vinc_procedure', 'vinc_policy'):
        spec = next(t for t in tools.TOOLS if t['name'] == name)
        assert spec['annotations']['readOnlyHint'] is True
        assert capability_maps.VINC_MAP[name] == ('vinc.read',)
        assert {r.method for r in rest_routes.ROUTES if r.tool == name} == {'GET'}


def _cli(*argv):
    parser = argparse.ArgumentParser()
    cli_parser.add_role(sub := parser.add_subparsers(dest='cmd'))
    cli_parser.add_procedure(sub)
    cli_parser.add_policy(sub)
    return tool_request(parser.parse_args(list(argv)))


def test_the_cli_lists_the_roster_procedures_and_policies():
    assert _cli('role', 'ls') == ('vinc_role', {}, None)
    assert _cli('role', 'ls', '--limit', '5', '--offset', '10') == ('vinc_role', {'limit': 5, 'offset': 10}, None)
    assert _cli('procedure', 'ls') == ('vinc_procedure', {}, None)
    assert _cli('procedure', 'get', 'build-a-package') == ('vinc_procedure', {'procedure': 'build-a-package'}, None)
    assert _cli('policy', 'ls', '--limit', '2') == ('vinc_policy', {'limit': 2}, None)
    assert _cli('policy', 'get', 'x') == ('vinc_policy', {'policy': 'x'}, None)
