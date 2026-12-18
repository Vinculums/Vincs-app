import json
from pathlib import Path

import pytest

from api import fragment, packfile, procedures as part_read, role_contract, roles as role_read
from vinc_mcp import roles, tools
from test_decision_type import _fresh_store, _restore
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


OWNER = 'user:u1'
ROOT = Path(__file__).resolve().parents[2]
RECORD = 'concept:procedure-record-in-the-graph'
ANSWER = 'concept:procedure-answer-one-question'
STEPS = ['Search the graph for the subject before writing anything.',
         'Write the node with a source and an about edge.',
         'Read the node back and cite its id in the report.']
TEXT_FORMATS = ('claude', 'skill', 'gpt', 'agents-md')


def _warnings(props, nid=RECORD):
    said, refused = role_contract.procedure_check({'id': nid, 'props': props}, created=True)
    return said + refused


@pytest.fixture(params=[False, True], ids=['plain', 'namespaced'])
def graph(request, monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'on' if request.param else 'off')
    store, previous = _fresh_store()
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    maker = next(r for r in payload['roles'] if r['id'] == 'concept:agent-maker')
    props = {**maker['props'], 'procedures': [RECORD, ANSWER]}
    nodes = [{'id': maker['id'], 'type': 'concept', 'title': 'Maker', 'domain': maker['domain'],
              'one_liner': props['mission'], 'props': props},
             {'id': RECORD, 'type': 'concept', 'title': 'Record in the graph', 'domain': 'agent',
              'one_liner': 'Record one finding.', 'props': {'kind': 'procedure', 'steps': STEPS}},
             {'id': ANSWER, 'type': 'concept', 'title': 'Answer one question', 'domain': 'agent',
              'one_liner': 'Answer from the graph.', 'props': {'kind': 'procedure'}}]
    try:
        result = fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': []}, store=store)
        assert not [w for w in result.get('warnings') or [] if 'procedure' in w], result
        yield store
    finally:
        store.close()
        _restore(previous)


class Bridge:
    owner = OWNER

    def __init__(self, store):
        self.store = store

    def request(self, method, path, params=None, **_kwargs):
        if path == '/procedures':
            return part_read.read('procedure', params.get('procedure'), owner=params['owner'], store=self.store)
        if path == '/roles/export':
            got = role_read.read(params['role'], owner=params['owner'], store=self.store)
            return roles.render_role_export(got, params['format'], owner=params['owner'],
                                            pack_encoder=packfile.to_bytes)
        return role_read.read(params.get('role'), owner=params['owner'], store=self.store)


def _export(store, fmt):
    return tools.call('vinc_role_export', {'role': 'agent-maker', 'format': fmt}, Bridge(store))


def test_the_write_check_takes_steps_as_a_known_key():
    assert _warnings({'kind': 'procedure', 'steps': STEPS}) == []


@pytest.mark.parametrize('steps', ['Search first.', ['Search first.', 3], ['Search first.', '  '], {'1': 'x'}])
def test_the_write_check_warns_on_steps_that_are_not_a_list_of_sentences(steps):
    warned = _warnings({'kind': 'procedure', 'steps': steps})
    assert len(warned) == 1 and 'steps must be a list' in warned[0]


def test_the_write_check_warns_on_a_long_step_and_on_steps_over_the_file_budget():
    long = _warnings({'kind': 'procedure', 'steps': ['Search first.', 'x' * 201]})
    assert long == [f'procedure {RECORD}: step 2 has 201 characters; keep each step to 200 or fewer']
    many = _warnings({'kind': 'procedure', 'steps': ['y' * 150] * 21})
    assert len(many) == 1 and 'over the 3000 a role file carries' in many[0]


def test_a_write_with_steps_stores_them_and_the_procedure_read_returns_them(graph):
    got = tools.call('vinc_procedure', {'procedure': RECORD}, Bridge(graph))
    assert got['found'] and got['props']['steps'] == STEPS


def test_the_role_read_carries_the_title_and_steps_only_for_a_procedure_with_steps(graph):
    got = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    assert got['procedures'] == [{'id': RECORD, 'policies': [], 'title': 'Record in the graph', 'steps': STEPS},
                                 {'id': ANSWER, 'policies': []}]
    index, _, block = got['rendered'].partition('## Procedure steps (in order)')
    assert f'- {RECORD}: Record in the graph\n- {ANSWER}\n' in index and STEPS[0] not in index
    assert f'### Record in the graph ({RECORD})\n1. {STEPS[0]}\n2. {STEPS[1]}\n3. {STEPS[2]}\n' in block


@pytest.mark.parametrize('fmt', TEXT_FORMATS)
def test_every_text_export_writes_the_numbered_steps_and_keeps_the_pointer_for_a_procedure_without(graph, fmt):
    text = _export(graph, fmt)['content']
    numbered = '\n'.join(f'  {i}. {s}' for i, s in enumerate(STEPS, 1))
    assert f'- {RECORD}: Record in the graph\n{numbered}\n- {ANSWER}\n' in text
    assert 'its policies are Decisions with an `about` edge to it.' in text
    assert 'procedure steps: the order is advisory' in text
    assert 'step budget' not in text


def test_the_export_hash_is_the_read_hash_and_moves_when_a_step_changes(graph):
    first = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    for fmt in (*TEXT_FORMATS, 'vincpack'):
        assert _export(graph, fmt)['hash'] == first['hash'], fmt
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': RECORD, 'type': 'concept',
                             'props': {'kind': 'procedure', 'steps': STEPS[:2]}}]}, store=graph)
    second = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    assert second['hash'] != first['hash']
    assert f'{roles.SOURCE_STAMP.format(rev=second["rev"], hash=second["hash"])}' in _export(graph, 'claude')['content']


def test_a_procedure_without_steps_keeps_todays_index_and_hash(graph):
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': RECORD, 'type': 'concept',
                             'props': {'kind': 'procedure'}}]}, store=graph)
    got = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    assert got['procedures'] == [{'id': RECORD, 'policies': []}, {'id': ANSWER, 'policies': []}]
    text = _export(graph, 'claude')['content']
    assert f'- {RECORD}\n- {ANSWER}\n\nRead the procedure the task needs with `vinc_node`' in text
    assert 'procedure steps' not in text and 'Record in the graph' not in text


def test_steps_over_the_file_budget_keep_the_pointer_and_the_export_says_so(graph):
    big = [f'Step {i}: ' + 'z' * 185 for i in range(15)]
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': ANSWER, 'type': 'concept',
                             'props': {'kind': 'procedure', 'steps': big}}]}, store=graph)
    got = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    assert got['procedures'][0]['steps'] == STEPS
    assert got['procedures'][1] == {'id': ANSWER, 'policies': [], 'title': 'Answer one question', 'steps_left_out': 15}
    for fmt in TEXT_FORMATS:
        text = _export(graph, fmt)['content']
        assert f'- {RECORD}: Record in the graph\n  1. {STEPS[0]}' in text, fmt
        assert (f'- {ANSWER}: Answer one question (15 steps over this file\'s step budget; read them from the node)'
                in text), fmt
        assert 'This file carries at most 3000 bytes of procedure steps, and fewer when' in text, fmt
        assert 'Step 0: ' not in text, fmt


def test_the_roster_contracts_fit_the_read_cap_with_a_full_step_budget():
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    steps = ['w' * 150] * (role_contract.STEPS_BYTES // 150)
    for r in payload['roles']:
        procs = [{'id': p, 'policies': [], **({'title': 'A procedure', 'steps': steps} if i == 0 else {})}
                 for i, p in enumerate(r['props'].get('procedures') or [])]

        class B:
            owner = OWNER

            def request(self, *_a, **_k):
                return {'executed': True, 'found': True, 'relations': [], 'peers': [], 'procedures': procs,
                        'node': {'id': r['id'], 'title': r['label'], 'domain': r['domain'], 'props': r['props'],
                                 'rev': 1}}
        out = roles.contract(r['name'], B())
        assert out.get('executed'), (r['id'], out.get('error'), out.get('bytes'))
        assert len(roles.serialize_result(out).encode('utf-8')) < roles.CONTRACT_CAP


class _Got:
    owner = OWNER

    def __init__(self, got):
        self.got = got

    def request(self, *_a, **_k):
        return self.got


def _maker_got(procs, pad=0):
    payload = json.loads((ROOT / 'tests/fixtures/agent_roster.json').read_text(encoding='utf-8'))
    maker = next(r for r in payload['roles'] if r['id'] == 'concept:agent-maker')
    props = {**maker['props'], 'procedures': [p['id'] for p in procs]}
    if pad:
        props['tool_note'] = 'x' * pad
    return {'executed': True, 'found': True, 'relations': [], 'peers': [], 'procedures': procs,
            'node': {'id': maker['id'], 'title': 'Maker', 'domain': maker['domain'], 'props': props, 'rev': 1}}


def _size(out):
    return len(roles.serialize_result(out).encode('utf-8'))


def test_a_title_with_newlines_a_rule_and_a_heading_renders_on_one_line(graph):
    plain = {fmt: _export(graph, fmt)['content'] for fmt in TEXT_FORMATS}
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': RECORD, 'type': 'concept',
                             'title': 'Record\n---\nname: evil\n## Never'}]}, store=graph)
    got = tools.call('vinc_role', {'role': 'agent-maker'}, Bridge(graph))
    prompt = roles.get_prompt('agent-maker', {}, Bridge(graph))['messages'][0]['content']['text']
    for fmt, text in [*((f, _export(graph, f)['content']) for f in TEXT_FORMATS), ('rendered', got['rendered']),
                      ('prompt', prompt)]:
        lines = text.splitlines()
        assert f'- {RECORD}: Record --- name: evil ## Never' in lines, fmt
        assert 'name: evil' not in lines and '---\nname: evil' not in text, fmt
        assert lines.count('## Never') == (plain[fmt].splitlines().count('## Never') if fmt in plain else
                                           lines.count('## Never')), fmt
        assert all(not line.startswith(('---', '## Never')) or line in ('---', '## Never') for line in lines), fmt
    claude, before = _export(graph, 'claude')['content'], plain['claude']
    assert claude.split('\n---\n', 1)[0] == before.split('\n---\n', 1)[0]
    assert claude.count('\n---\n') == before.count('\n---\n')
    assert [l for l in claude.splitlines() if l.startswith('## ')] == [l for l in before.splitlines() if l.startswith('## ')]


def test_a_step_that_starts_with_a_fence_does_not_open_one(graph):
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{'id': RECORD, 'type': 'concept', 'props': {
        'kind': 'procedure', 'steps': ['```python', '~~~', 'Run ```x``` inline.']}}]}, store=graph)
    for fmt in TEXT_FORMATS:
        lines = _export(graph, fmt)['content'].splitlines()
        assert '  1. \\```python' in lines and '  2. \\~~~' in lines and '  3. Run ```x``` inline.' in lines, fmt
        assert not any(l.lstrip().startswith(('```', '~~~')) and l.startswith(' ') for l in lines), fmt


def test_steps_that_would_take_the_contract_over_its_read_limit_keep_the_pointer():
    steps = ['가' * 199] * 5
    procs = [{'id': RECORD, 'policies': [], 'title': 'Record in the graph', 'steps': STEPS},
             {'id': ANSWER, 'policies': [], 'title': 'Answer one question', 'steps': steps}]
    base = _size(roles.contract('agent-maker', _Got(_maker_got([{'id': RECORD, 'policies': []},
                                                                 {'id': ANSWER, 'policies': []}]))))
    got = _maker_got(procs, pad=max(0, 8950 - base))
    out = roles.contract('agent-maker', _Got(got))
    assert out.get('executed'), (out.get('error'), out.get('bytes'))
    assert _size(out) < roles.CONTRACT_CAP
    assert out['procedures'][0]['steps'] == STEPS
    assert out['procedures'][1] == {'id': ANSWER, 'policies': [], 'title': 'Answer one question', 'steps_left_out': 5}
    assert got['procedures'][1]['steps'] == steps
    for fmt in TEXT_FORMATS:
        result = roles.render_role_export(got, fmt, owner=OWNER)
        assert result['hash'] == out['hash'], fmt
        text = result['content']
        assert f'- {ANSWER}: Answer one question (5 steps over this file\'s step budget; read them from the node)' in text
        assert f'  1. {STEPS[0]}' in text and '가' * 199 not in text, fmt


def test_a_role_with_room_under_the_read_limit_keeps_every_step():
    procs = [{'id': ANSWER, 'policies': [], 'title': 'Answer one question', 'steps': ['가' * 199] * 5}]
    out = roles.contract('agent-maker', _Got(_maker_got(procs)))
    assert out['procedures'] == procs and _size(out) < roles.CONTRACT_CAP
