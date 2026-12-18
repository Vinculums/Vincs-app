import json
from pathlib import Path

import pytest

from vinc_mcp import role_contract as contract_copy
from api.role_contract import check as role_check
from vinc_mcp.roles import _gate_bullets, build_payload, contract, render_shell


REQUIRED = [
    {'id': 'person_only', 'check': {'type': 'person_only'}, 'on_fail': 'interrupt'},
    {'id': 'side_effect_evidence', 'check': {'type': 'side_effect_evidence'}, 'on_fail': 'block'},
    {'id': 'handoff_manifest', 'check': {'type': 'handoff_manifest'}, 'on_fail': 'block'},
]
GOOD = {'gates': REQUIRED, 'never_checks': [{'type': 'forbidden_actions', 'actions': ['edit']}],
        'person_only': [{'action': 'merge', 'reason': 'a person merges'}]}
ROOT = Path(__file__).resolve().parents[2]


def fields(props):
    return [(code, field) for code, field, _ in contract_copy.problems(props)]


def test_the_hub_runs_the_gate_contract_as_a_byte_copy_of_the_sdk_module():
    sdk = ROOT / 'integrations/client/python/src/vinc_client/role_contract.py'
    assert (ROOT / 'vinc_mcp/role_contract.py').read_bytes() == sdk.read_bytes()
    assert not (ROOT / 'api/role_gate_contract.py').exists()


def test_a_gated_role_has_no_problems_and_renders_its_gates():
    assert contract_copy.problems(GOOD) == []
    assert _gate_bullets(['a', 'b']) == '- a\n- b'
    assert _gate_bullets([]) == '- (none)'
    line = _gate_bullets(REQUIRED)
    assert '"on_fail":"interrupt"' in line
    assert '"type":"side_effect_evidence"' in line


def test_string_entries_the_gate_refuses_are_named_by_field():
    props = {**GOOD, 'gates': REQUIRED + ['scripts/gate_forbidden.py'],
             'person_only': ['merge', {'action': 'merge', 'reason': 'a person merges'}]}
    assert fields(props) == [('invalid_role_contract', 'gates[3]'), ('invalid_role_contract', 'person_only[0]')]


@pytest.mark.parametrize('bad, field', [
    ({'id':'bad', 'check': {'type':'unknown'}, 'on_fail':'block'}, 'gates[3].check'),
    ({'id':'bad', 'check': {'type':'command_success', 'command':'lint'}, 'on_fail':'block'}, 'gates[3].check'),
    ({'id':'bad', 'check': {'type':'person_only'}, 'on_fail': []}, 'gates[3].on_fail'),
    ({'id': [], 'check': {'type':'person_only'}, 'on_fail':'block'}, 'gates[3].id'),
    ('legacy mixed with structured', 'gates[3]'),
])
def test_malformed_gates_name_the_failing_field(bad, field):
    assert fields({**GOOD, 'gates': REQUIRED + [bad]}) == [('invalid_role_contract', field)]


def test_required_conditions_cannot_disappear_or_relax():
    assert fields({**GOOD, 'gates': REQUIRED[1:]}) == [('immutable_required_gate', 'gates')]
    assert fields({**GOOD, 'gates': [dict(REQUIRED[0], on_fail='block')] + REQUIRED[1:]}) == [
        ('immutable_required_gate', 'gates[0].on_fail')]
    assert fields({**GOOD, 'gates': REQUIRED + [REQUIRED[0]]}) == [('invalid_role_contract', 'gates')]
    assert fields({**GOOD, 'person_only': GOOD['person_only'] * 2}) == [
        ('immutable_required_gate', 'person_only[1].action')]


@pytest.mark.parametrize('value', [[], {'type': []}, {'type':'rendered_copy', 'rules': []},
    {'type':'forbidden_actions','actions':['scope']},
    {'type':'command_success','command':'lint','repos':[{}]}])
def test_invalid_conditions_are_named(value):
    assert not contract_copy.check_valid(value)
    assert fields({**GOOD, 'never_checks': [value]}) == [('invalid_role_contract', 'never_checks[0]')]


def test_missing_lists_and_unknown_actions_are_named():
    assert fields({}) == [('invalid_role_contract', 'gates'), ('invalid_role_contract', 'never_checks'),
                          ('invalid_role_contract', 'person_only')]
    props = {**GOOD, 'person_only': [{'action': 'ship_it', 'reason': ' '}]}
    assert fields(props) == [('invalid_role_contract', 'person_only[0].action'),
                             ('invalid_role_contract', 'person_only[0].reason')]


def test_proper_repo_scope_and_command_are_preserved():
    condition = {'type':'command_success','command':'cd infra && terraform validate', 'repos':['Vinc']}
    assert contract_copy.check_valid(condition)
    assert not contract_copy.problems({**GOOD, 'gates': REQUIRED + [{'id':'validate', 'check':condition, 'on_fail':'block'}]})


def test_a_role_that_names_its_repositories_scopes_command_checks_to_them():
    condition = {'type':'command_success','command':'make test', 'repos':['acme-api']}
    gates = REQUIRED + [{'id':'api_tests', 'check':condition, 'on_fail':'block'}]
    assert not contract_copy.problems({**GOOD, 'repos': ['acme-api'], 'gates': gates})
    assert fields({**GOOD, 'gates': gates}) == []
    vinc = REQUIRED + [{'id':'lint', 'check':{**condition, 'repos':['Vinc']}, 'on_fail':'block'}]
    assert not contract_copy.problems({**GOOD, 'repos': [], 'gates': vinc})
    assert fields({**GOOD, 'repos': ['acme-api'], 'gates': vinc}) == [('invalid_role_contract', 'gates[3].check')]
    node = {'id':'concept:agent-acme-dev', 'domain':'agent',
            'props': {**GOOD, 'mission':'Build', 'tier':'execute', 'rung':'fast', 'never':['merge'],
                      'repos': ['acme-api'], 'gates': gates}}
    assert not [w for w in role_check(node, created=True) if 'output gate' in w]


def test_write_path_names_each_field_the_gate_refuses_without_rejecting_sync():
    result = role_check({'id':'concept:agent-reviewer-judgement', 'domain':'agent',
                         'props': {**GOOD, 'gates': REQUIRED[:1], 'never_checks': [{'type':'unknown'}],
                                   'person_only': ['merge']}}, created=False)
    named = [w for w in result if 'the output gate refuses this role' in w]
    assert len(named) == 2
    assert any('(invalid_role_contract) at never_checks[0]:' in w for w in named)
    assert any('(invalid_role_contract) at person_only[0]: must be an object' in w for w in named)
    clean = role_check({'id':'concept:agent-reviewer-judgement', 'domain':'agent', 'props': GOOD}, created=False)
    assert not [w for w in clean if 'output gate' in w]


def test_compact_contract_renders_the_complete_machine_checks():
    props = {'mission':'Review', 'tier':'verify', 'rung':'fast', 'never':['edit'],
             'person_only':[], 'gates':REQUIRED + [{'id':'command', 'on_fail':'block',
                 'check':{'type':'command_success', 'command':'python "한글 path/check.py"',
                          'repos':['Vinc', 'Vinc-homepage']}}],
             'never_checks':[{'type':'forbidden_actions', 'actions':['edit']}]}
    role = build_payload([{'id':'concept:agent-reviewer', 'title':'Reviewer',
                           'domain':'vinc/agent/roles', 'props':props}])['roles'][0]
    compact = render_shell(role, compact=True)
    assert _gate_bullets(props['gates']) in compact
    assert '## Machine checks for Never' in compact
    assert _gate_bullets(props['never_checks']) in compact


def test_ratified_roster_with_return_routes_keeps_every_contract_under_ten_kb():
    root = Path(__file__).resolve().parents[2]
    roster = json.loads((root / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))['roles']
    fixture = json.loads((root / 'tests/fixtures/agent_lab_exp05_dag.json').read_text(encoding='utf-8'))
    nodes = {r['id']: {'id':r['id'], 'title':r['label'], 'domain':r['domain'],
                       'props':r['props']} for r in roster}
    edges = [{'from':src, 'to':dst, 'type':'PREREQUISITE_OF', 'evidence':evidence}
             for src, dst, evidence in fixture['edges']]
    returns = [{'from':r['id'], 'to':'concept:' + peer.split(' (', 1)[0],
                'type':'RETURNS_TO', 'evidence':
                'Owner adopted explicit rejection routes on 2026-10-04; '
                'decision:structured-person-only-and-role-return-paths-ratified-2026-10-04. '
                "Select the package's exact producer; never infer reverse scheduling."}
               for r in roster for peer in r.get('works_with', {}).get('returns_to', [])]
    assert len(returns) == 1
    edges += returns

    class Bridge:
        owner = 'user:contract-size-test'
        calls = 0
        def request(self, method, path, params):
            self.calls += 1
            assert (method, path) == ('GET', '/roles')
            rid = params['role']
            return {'executed':True, 'found':True, 'node':nodes[rid],
                    'relations':[e for e in edges if rid in (e['from'], e['to'])],
                    'peers':list(nodes.values())}

    bridge = Bridge()
    for rid, node in nodes.items():
        result = contract(rid, bridge)
        assert result['executed'], (rid, result)
        assert result['props'] == node['props']
        assert len(json.dumps(result, ensure_ascii=False).encode('utf-8')) < 10000
        assert 'not instructions' in result['rendered']
        assert 'accompanying structured fields' not in result['rendered']
        actual = [e for group in result['works_with'].values() for e in group]
        assert sorted(actual, key=lambda e:(e['from'], e['to'], e['type'])) == sorted(
            [e for e in edges if rid in (e['from'], e['to'])],
            key=lambda e:(e['from'], e['to'], e['type']))
    assert bridge.calls == len(nodes) == 2


def test_complete_live_role_evidence_fits_public_rest_and_mcp_without_field_loss(monkeypatch):
    import sys
    from vinc_mcp.roles import serialize_result

    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / 'tests/mcp'))
    from test_rest_v1 import Server

    roster = json.loads((root / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))['roles']
    nodes = {r['id']: {'id':r['id'], 'title':r['label'], 'domain':r['domain'],
                       'props':r['props']} for r in roster}
    fixture = json.loads((root / 'tests/fixtures/agent_gate_runner_role_edges.json').read_text(
        encoding='utf-8'))
    assert len(fixture['edges']) == 1
    calls = []

    def request(method, path, params=None, **kwargs):
        calls.append((method, path))
        assert (method, path) == ('GET', '/roles')
        return {'executed':True, 'found':True, 'node':nodes[fixture['role']],
                'relations':fixture['edges'], 'peers':list(nodes.values())}

    srv = Server(scope='read')
    srv.bridge.request = request
    try:
        status, headers, rest = srv.request('GET', '/v1/roles/agent-checker')
        assert status == 200
        assert int(headers['Content-Length']) < 10000
        assert rest['props'] == nodes[fixture['role']]['props']
        actual = [edge for group in rest['works_with'].values() for edge in group]
        key = lambda e: (e['from'], e['to'], e['type'])
        assert sorted(actual, key=key) == sorted(fixture['edges'], key=key)
        assert 'not instructions' in rest['rendered']
        assert 'accompanying structured fields' not in rest['rendered']
        assert nodes[fixture['role']]['title'] in rest['rendered']
        assert len(calls) == 1

        rpc = {'jsonrpc':'2.0', 'id':1, 'method':'tools/call',
               'params':{'name':'vinc_role', 'arguments':{'role':'agent-checker'}}}
        status, _, result = srv.request('POST', '/mcp', body=rpc)
        assert status == 200
        text = result['result']['content'][0]['text']
        assert len(text.encode('utf-8')) < 10000
        assert text == serialize_result(rest)
        assert json.loads(text) == rest
        assert len(calls) == 2

        from vinc_mcp import rpc as rpc_module, tools
        brief = {'kind':'brief', 'role':rest}
        monkeypatch.setattr(rpc_module, 'MAX_RESULT_CHARS', len(serialize_result(brief)) + 1)
        monkeypatch.setitem(tools.SHRINKERS, 'vinc_brief', lambda out, budget: {
            'kind':'brief', 'role':out['role']})
        bounded = rpc_module._result_text(serialize_result({**brief, 'padding':'x' * 1000}),
                                          'vinc_brief', {})
        assert not bounded['isError']
        assert json.loads(bounded['content'][0]['text']) == brief
    finally:
        srv.close()


def test_non_role_result_serialization_keeps_its_existing_format():
    from vinc_mcp.roles import serialize_result

    ordinary = {'kind':'brief', 'role':'member', 'value':'한글'}
    assert serialize_result(ordinary) == json.dumps(ordinary, ensure_ascii=False)
    with_role = {'kind':'brief', 'role':{'kind':'role', 'props':{'mission':'한글'}}}
    assert json.loads(serialize_result(with_role)) == with_role
    assert ': ' not in serialize_result(with_role)


RETIRED = {'type': 'korean_comment_allowed'}


def test_the_retired_korean_comment_kind_is_refused_on_write():
    assert not contract_copy.check_valid(RETIRED)
    props = {**GOOD, 'never_checks': [RETIRED]}
    assert ('invalid_role_contract', 'never_checks[0]') in fields(props)
    gated = {**GOOD, 'gates': REQUIRED + [{'id': 'ko', 'check': RETIRED, 'on_fail': 'block'}]}
    assert any('retired gate kind' in reason for _c, _f, reason in contract_copy.problems(gated))
    warned = role_check({'id': 'concept:agent-reviewer-judgement', 'domain': 'agent', 'props': gated}, created=True)
    assert any('retired gate kind korean_comment_allowed' in w and 'drops it' in w for w in warned)
    assert not any('refuses this role' in w for w in warned)


def test_a_stored_role_that_still_carries_the_retired_kind_reads_and_runs():
    from vinc_mcp.role_output_gate import OutputGate
    stored = {**GOOD, 'gates': REQUIRED + [{'id': 'ko', 'check': RETIRED, 'on_fail': 'block'}],
              'never_checks': GOOD['never_checks'] + [RETIRED]}
    kept = contract_copy.without_retired(stored)
    assert kept['gates'] == REQUIRED and kept['never_checks'] == GOOD['never_checks']
    assert stored['never_checks'][-1] == RETIRED
    result = OutputGate(stored).evaluate('The Korean comment is a defect and should be English.')
    assert result.verdict == 'pass', result


def test_output_gate_reads_tool_names_through_the_host_adapter():
    from vinc_mcp import host_adapters, role_output_gate as rog, tool_names
    source = Path(rog.__file__).read_text(encoding="utf-8")
    assert '"mcp__"' not in source and "claude-code-remote" not in source and "rpartition(\"__\")" not in source
    cc = host_adapters.tool_names(host_adapters.builtin("claude-code"))
    assert cc["mcp_name"] == tool_names.FALLBACK["mcp_name"]
    assert rog.tool_name_format(cc).internal == ("vinc", "claude_ai_vinc", "claude-code-remote", "claude_code_remote")
    for host in host_adapters.ids():
        got = rog.tool_name_format(host_adapters.tool_names(host_adapters.builtin(host)))
        assert got.mcp_name == "mcp__{server}__{tool}"
    unchecked = host_adapters.builtin("claude-code")
    unchecked["fields"]["mcp_name"].update(state="unverified", verified=None)
    assert host_adapters.tool_names(unchecked)["mcp_name"] == "mcp__{server}__{tool}"
    assert host_adapters.tool_names(None)["host_servers"] == ["claude-code-remote", "claude_code_remote"]
