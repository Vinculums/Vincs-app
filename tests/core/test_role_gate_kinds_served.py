import json
from pathlib import Path

from api import role_contract
from api import roles as api_roles
from vinc_mcp import role_contract as output_contract
from test_roles_findable import OWNER, graph, ingest, role

FIXTURE = Path(__file__).resolve().parents[2] / 'app' / 'tests' / 'fixtures' / 'gate-kinds.json'
SAMPLES = {'command_success': {'command': 'npm test', 'repos': ['Vinc']},
           'forbidden_actions': {'actions': ['merge']},
           'rendered_copy': {'rules': []},
           'measurement_threshold': {'measure': 'coverage', 'op': '>=', 'value': 0.8},
           'approval_recorded': {'step': 'deploy'}}
SHAPES = {'text', 'number', 'choice', 'repos', 'actions', 'rules'}


def test_the_role_read_serves_every_gate_kind_with_its_arguments(graph):
    ingest(graph, [role('checker', 'Checker')])
    one = api_roles.read('agent-checker', owner=OWNER, store=graph)
    roster = api_roles.read(None, owner=OWNER, store=graph, roster=True)
    for got in (one, roster):
        assert got['executed'] and got['gate_kinds'] == role_contract.gate_kinds()
    kinds = {k['type']: k for k in one['gate_kinds']}
    assert set(kinds) >= set(output_contract.REQUIRED_GATES) | set(output_contract.NEUTRAL_GATES) | {
        'command_success', 'forbidden_actions', 'rendered_copy'}
    assert not set(kinds) & output_contract.RETIRED_GATES
    assert {t: k['required'] for t, k in kinds.items() if k['required']} == output_contract.REQUIRED_GATES
    assert [a['name'] for a in kinds['measurement_threshold']['args']] == ['measure', 'op', 'value']
    assert kinds['measurement_threshold']['args'][1]['choices'] == list(output_contract.THRESHOLD_OPS)
    assert all(a['shape'] in SHAPES for k in kinds.values() for a in k['args'])
    assert 'gate_kinds' not in api_roles.read('agent-checker', owner=None, store=graph)


def test_every_served_kind_is_one_the_contract_accepts_with_exactly_its_arguments():
    props = {'repos': ['Vinc'], 'vocabulary': {'copy_rules': {'no_dash': {'value': 'xx'}}}}
    for kind in role_contract.gate_kinds():
        args = dict(SAMPLES.get(kind['type'], {}))
        if kind['type'] == 'rendered_copy':
            args['rules'] = ['no_dash']
        assert sorted(args) == sorted(a['name'] for a in kind['args']), kind['type']
        assert output_contract.check_valid({'type': kind['type'], **args}, frozenset({'Vinc'}), props), kind['type']
    assert not output_contract.check_valid({'type': 'approval_recorded', 'step': 'Not A Key'})


def test_the_app_fixture_is_the_served_list():
    assert json.loads(FIXTURE.read_text(encoding='utf-8')) == role_contract.gate_kinds()
