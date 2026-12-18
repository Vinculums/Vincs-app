import copy
import glob
import json
from pathlib import Path

import pytest

from api import fragment, role_contract as rc, roles as role_read
from api.routes import GET_ROUTES
from vinc_mcp import host_adapters, role_contract as oc, rule_catalog as cat
from vinc_mcp.role_output_gate import OutputGate
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
PACK = ROOT / 'starter-packs/agents/default-agents.json'


def _roles():
    out = []
    for path in [PACK, *sorted((ROOT / 'tests/fixtures/starter_packs').glob('*.json'))]:
        doc = json.loads(path.read_text(encoding='utf-8'))
        for node in (doc.get('fragment') or {}).get('nodes') or []:
            if str(node.get('id', '')).startswith('concept:agent-'):
                out.append((f'{path.name}:{node["id"]}', node['props']))
    return out


ROLES = _roles()

ODD = {
    'person_only': [{'action': 'merge', 'reason': 'r'}, {'action': 'merge', 'reason': 'dup'}, 'loose',
                    {'reason': 'first', 'action': 'publish', 'approval': {'by': 'relay', 'ref': 'decision:x'}}],
    'never_checks': [{'type': 'rendered_copy', 'rules': ['a']},
                     {'actions': ['edit', 'merge'], 'type': 'forbidden_actions'},
                     {'type': 'forbidden_actions', 'actions': ['push']}],
    'act_policy': {'deploy': 'ask_first', 'merge': 'never', 'odd': 3},
    'capabilities': {'allow': ['fs.read'], 'deny': ['vinc.delete', 'fs.write', 'fs.write', 'x.y'],
                     'approve': ['github.pr.merge'], 'note': 'kept'},
    'never': ['do not poll', 7],
    'disallowed_tools': ['vinc_delete', 'mcp__vinc__vinc_ingest', 'Bash', 'vinc_delete'],
    'gates': [{'id': 'person_only', 'check': {'type': 'person_only'}, 'on_fail': 'interrupt'}],
    'title_like': 'stays',
}


def _canon(fields):
    def norm(x):
        if isinstance(x, dict) and isinstance(x.get('actions'), list):
            x = {**x, 'actions': sorted(x['actions'])}
        return json.dumps(x, sort_keys=True)
    out = {}
    for k, v in fields.items():
        if isinstance(v, list):
            out[k] = sorted(map(norm, v))
        elif isinstance(v, dict):
            out[k] = {a: sorted(map(norm, b)) if isinstance(b, list) else b for a, b in v.items()}
        else:
            out[k] = v
    return out


@pytest.mark.parametrize('name,props', ROLES + [('odd', ODD)], ids=[n for n, _ in ROLES] + ['odd'])
def test_r1_fold_then_unfold_gives_the_same_fields(name, props):
    before = copy.deepcopy(props)
    view = cat.fold(props)
    assert props == before
    again = cat.apply(props, view)
    assert json.dumps(again) == json.dumps(props)
    fields = cat.unfold(view['rules'], view['kept'], raw=view.get('raw'))
    assert _canon(fields) == _canon({k: props[k] for k in cat.FIELDS if k in props and props[k] not in ([], {})})


def test_r1_lines_fold_seven_fields_into_one():
    props = {'person_only': [{'action': 'merge', 'reason': 'owner merges'}],
             'never_checks': [{'type': 'forbidden_actions', 'actions': ['merge']}],
             'act_policy': {'merge': 'never'}, 'capabilities': {'deny': ['github.pr.merge']}}
    view = cat.fold(props)
    assert [(r['what'], r['how'], r['note']) for r in view['rules']] == [('merge', 'person_only', 'owner merges')]
    assert view['kept'] == {}


def test_r1_a_new_line_unfolds_by_the_table():
    fields = cat.unfold([{'what': 'merge', 'how': 'person_only', 'note': 'owner merges',
                          'approval': {'by': 'person', 'ref': 'decision:a'}},
                         {'what': 'push', 'how': 'forbid'}, {'what': 'deploy', 'how': 'act'},
                         {'what': 'graph_write', 'how': 'ask_first'}, {'what': 'text', 'how': 'text', 'text': 'no polling'}])
    assert fields == {
        'person_only': [{'action': 'merge', 'reason': 'owner merges', 'approval': {'by': 'person', 'ref': 'decision:a'}}],
        'never_checks': [{'type': 'forbidden_actions', 'actions': ['merge', 'push']}],
        'act_policy': {'merge': 'never', 'push': 'never', 'deploy': 'act'},
        'capabilities': {'deny': ['github.pr.merge'], 'approve': ['vinc.write']},
        'never': ['no polling']}
    assert cat.fold(fields)['rules'][0]['how'] == 'person_only'
    with pytest.raises(ValueError):
        cat.unfold([{'what': 'nothing-here', 'how': 'forbid'}])


def _names():
    out = set()
    for host in host_adapters.ids():
        a = host_adapters.builtin(host)
        out |= {host, a['label']}
        for field in ('builtin_tools', 'delegate', 'vinc_servers'):
            m = a['fields'][field].get('map')
            vals = m.values() if isinstance(m, dict) else (m or [])
            for v in vals:
                out |= set(v) if isinstance(v, list) else {v}
    return out - set(oc.KNOWN_ACTIONS)


@pytest.mark.parametrize('name,props', ROLES + [('odd', ODD)], ids=[n for n, _ in ROLES] + ['odd'])
def test_r2_rule_entries_carry_no_host_names(name, props):
    names = _names()
    for line in cat.fold(props)['rules']:
        if line['how'] in ('text', 'check'):
            continue
        leaves = [v for k, v in line.items() if k not in ('note', 'label')]
        flat = [x for v in leaves for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]
        flat += [x.split(':', 1)[1] for x in flat if ':' in x]
        assert not any(x in names or '__' in x for x in flat), (line, sorted(set(flat) & names))
        assert not any(n in line['label'] for n in ('claude-code', 'Claude Code', 'mcp__'))
    assert not any(n in json.dumps(cat.catalog()) for n in ('claude-code', 'Claude Code', 'mcp__'))


def _adapters(**states):
    out = []
    for host in host_adapters.ids():
        a = host_adapters.resolve(host)
        for field, state in states.get(host, {}).items():
            a['fields'][field] = {**a['fields'][field], 'state': state,
                                  'resolves_as': oc.host_resolves_as({'state': state})}
        out.append(a)
    return out


def test_r3_tool_closed_only_where_the_adapter_maps_and_denies():
    props = {'capabilities': {'deny': ['github.pr.merge', 'x.unmapped'], 'approve': ['shell.exec']},
             'never_checks': [{'type': 'forbidden_actions', 'actions': ['push']}],
             'disallowed_tools': ['vinc_delete']}
    view = cat.view(props, _adapters())
    by = {r['what']: e for r, e in zip(view['rules'], view['enforcement'])}
    closed = {w: sorted(h for h, s in e['hosts'].items() if s == 'tool_closed') for w, e in by.items()}
    assert closed == {'merge': ['claude-code'], 'capability:x.unmapped': [], 'shell': ['claude-code'],
                      'push': [], 'graph_delete': ['claude-code']}
    assert by['push']['output_check'] is True and by['merge']['output_check'] is False
    for host in host_adapters.ids():
        if host != 'claude-code':
            assert all(e['hosts'][host] in ('text_only', 'text_only_unverified') for e in by.values())
    no_deny = _adapters(**{'claude-code': {'tools_deny': 'none'}})
    assert all(s != 'tool_closed' for e in cat.view(props, no_deny)['enforcement'] for s in e['hosts'].values())
    no_map = _adapters()
    cc = next(a for a in no_map if a['id'] == 'claude-code')
    cc['fields']['mcp_name'] = {**cc['fields']['mcp_name'], 'map': None}
    got = dict(zip([r['what'] for r in view['rules']], cat.view(props, no_map)['enforcement']))
    assert got['merge']['hosts']['claude-code'] == 'text_only' and got['shell']['hosts']['claude-code'] == 'tool_closed'


def test_r4_unverified_hosts_show_text_only_unverified():
    props = {'capabilities': {'deny': ['fs.write']}, 'never': ['be kind']}
    view = cat.view(props, _adapters(**{'claude-code': {'tools_deny': 'unverified'}}))
    line, text = view['enforcement']
    assert line['hosts']['claude-code'] == 'text_only_unverified'
    assert text['hosts']['claude-code'] == 'text_only'
    assert set(cat.BLOCKED) >= {s for e in view['enforcement'] for s in e['hosts'].values()}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    st, previous = _fresh_store()
    try:
        yield st
    finally:
        st.close()
        _restore(previous)


def test_route_serves_the_folded_view_and_the_catalog(store):
    assert GET_ROUTES['/roles/rules'] == 'read_role_rules'
    doc = json.loads(PACK.read_text(encoding='utf-8'))
    fragment.merge_fragment({'owner': OWNER, **doc['fragment']}, store=store)
    got = role_read.rules('agent-maker', owner=OWNER, store=store)
    assert got['executed'] and got['found'] and got['id'] == 'concept:agent-maker'
    assert len(got['rules']) == len(got['enforcement'])
    assert [h['id'] for h in got['hosts']] == list(host_adapters.ids())
    props = role_read.read('agent-maker', owner=OWNER, store=store)['node']['props']
    assert cat.apply(props, got) == props
    assert role_read.rules('agent-maker', owner=OWNER, host='skill', store=store)['hosts'] == [
        {'id': 'skill', 'label': host_adapters.builtin('skill')['label']}]
    assert role_read.rules(None, owner=OWNER, store=store)['catalog'] == cat.catalog()
    assert role_read.rules('agent-nobody', owner=OWNER, store=store)['found'] is False
    assert role_read.rules('agent-maker', owner=None, store=store)['executed'] is False


def test_w4_retired_kind_warns_as_dropped_and_extra_gates_drop_it():
    node = next(n for n in json.loads(PACK.read_text(encoding='utf-8'))['fragment']['nodes']
                if n['id'] == 'concept:agent-maker')
    retired = {'id': 'ko', 'check': {'type': 'korean_comment_allowed'}, 'on_fail': 'block'}
    changed = {**node, 'props': {**node['props'], 'gates': [*node['props']['gates'], retired]}}
    warned = rc.check(changed, created=False)
    assert not any('refuses this role' in w for w in warned), warned
    assert any('retired gate kind korean_comment_allowed' in w and 'drops it' in w for w in warned), warned
    result = OutputGate(node['props'], extra_gates=[retired]).evaluate('Done.', phase='output')
    assert oc.INVALID not in result.failed_checks
