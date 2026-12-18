import json
from pathlib import Path

import pytest

from api import fragment, role_contract as rc, roles as role_read
from api.routes import GET_ROUTES
from store import hub_contract
from vinc_mcp import capability_maps, host_adapters, role_contract as oc, roles_render
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
CC = host_adapters.node_id('claude-code')


LADDER = {'strongest': 'fable', 'strong': 'opus', 'fast': 'sonnet', 'cheapest': 'haiku'}


def _host_node(host, props):
    return {'id': host_adapters.node_id(host), 'type': 'concept', 'title': f'Host {host}', 'domain': 'agent',
            'props': props}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    st, previous = _fresh_store()
    try:
        yield st
    finally:
        st.close()
        _restore(previous)


def test_r1_builtin_files_cover_claude_code_and_every_export_format():
    assert set(host_adapters.ids()) == set(host_adapters.FORMAT_HOSTS.values())
    assert set(host_adapters.FORMAT_HOSTS) == set(roles_render.ROLE_EXPORT_FORMATS)
    for host in host_adapters.ids():
        adapter = json.loads((ROOT / 'vinc_mcp/host_adapters' / f'{host}.json').read_text(encoding='utf-8'))
        assert oc.host_adapter_problems(adapter) == [], host
        assert adapter['delivery']['format'] == next(f for f, h in host_adapters.FORMAT_HOSTS.items() if h == host)


def test_r1_claude_code_adapter_holds_todays_exact_values():
    fields = host_adapters.builtin('claude-code')['fields']
    assert fields['model']['map'] == LADDER
    assert fields['limits']['map'] == {'model_calls': 'maxTurns'}
    assert fields['limits']['state'] == 'enforced' and fields['limits']['verified'] == '2026-11-29'
    assert tuple(fields['vinc_servers']['map']) == ('vinc', 'claude_ai_Vinc')
    builtins = fields['builtin_tools']['map']
    assert {t: c for c, names in builtins.items() for t in names if c != 'agent.delegate'} == {
        t: capability_maps.BUILTIN_MAP[t] for t in ('Read', 'Glob', 'Grep', 'Write', 'Edit', 'NotebookEdit', 'Bash')}
    assert fields['tools_deny']['key'] == 'disallowedTools'
    assert fields['isolation']['map'] == {'separate_copy': 'worktree'}
    assert fields['effort']['key'] == 'effort' and set(fields['effort']['map']) == set(oc.EFFORTS)
    assert set(fields['effort']['map'].values()) <= set(fields['effort']['values'])
    assert fields['mcp_name']['map'] == 'mcp__{server}__{tool}'


def test_r2_space_override_changes_only_the_keys_it_sets(store):
    fragment.merge_fragment({'owner': OWNER, 'nodes': [_host_node('claude-code', {
        'fields': {'model': {'map': {'strong': 'claude-opus-5-5'}}},
        'agents': {'concept:agent-curator': {'model_calls': 40}}})]}, store=store)
    got = role_read.hosts('claude-code', owner=OWNER, store=store)
    host = got['hosts'][0]
    assert host['space'] == {'id': CC, 'applied': True}
    model = host['fields']['model']
    assert model['map'] == {**LADDER, 'strong': 'claude-opus-5-5'}
    assert model['space_keys'] == ['strong']
    assert host['fields']['effort'] == {**host_adapters.builtin('claude-code')['fields']['effort'],
                                       'resolves_as': 'enforced', 'space_keys': [], 'space_verified': None}
    assert host['agents'] == {'concept:agent-curator': {'model_calls': 40}}


def test_r2_the_host_node_is_not_a_role(store):
    assert not rc.is_role_id(CC) and not roles_render.is_role_id(CC)
    fragment.merge_fragment({'owner': OWNER, 'nodes': [_host_node('claude-code', {'extra_deny': ['WebFetch']})]},
                            store=store)
    assert role_read.read(None, owner=OWNER, store=store)['roles'] == []


def test_r3_route_resolves_every_host_with_a_verified_date_per_field(store):
    assert GET_ROUTES['/roles/hosts'] == 'read_role_hosts'
    got = role_read.hosts(owner=OWNER, store=store)
    assert got['executed'] and [h['id'] for h in got['hosts']] == list(host_adapters.ids())
    for host in got['hosts']:
        assert set(host['fields']) == set(oc.HOST_FIELDS)
        for name, field in host['fields'].items():
            assert 'verified' in field and 'source' in field and field['resolves_as'] in oc.HOST_STATES, (host, name)
        assert host['space'] is None
    cc = next(h for h in got['hosts'] if h['id'] == 'claude-code')
    assert {n for n, f in cc['fields'].items() if f['state'] == 'unverified'} == set()
    assert cc['fields']['effort']['verified'] == '2026-12-02' and cc['fields']['effort']['resolves_as'] == 'enforced'
    assert cc['fields']['limits']['resolves_as'] == 'enforced'
    assert all(f['verified'] == '2026-11-29' for n, f in cc['fields'].items() if n not in ('effort', 'limits'))
    assert role_read.hosts('gemini-cli', owner=OWNER, store=store)['found'] is False
    assert role_read.hosts(owner=None, store=store)['executed'] is False


def test_r3_route_is_served_by_the_sidecar(store):
    from api.server import VincApp
    from api.auth import SessionAuth
    from store.config import load_config
    app = VincApp(load_config(), store=store, auth=SessionAuth('t'))
    try:
        code, body = app.read_role_hosts({'owner': OWNER, 'host': 'skill'})
    finally:
        app.close()
    assert code == 200 and body['hosts'][0]['id'] == 'skill'


@pytest.mark.parametrize('props', [
    {'fields': {'model': {'map': {'strong': 'has space'}}}},
    {'fields': {'effort': {'map': {'max': 'ultra'}}}},
    {'fields': {'effort': {'map': {'xhigh': 'xhigh'}}}},
    {'fields': {'tools_deny': {'map': {'x': 'y'}}}},
    {'fields': {'model': {'map': {'strong': 'opus'}, 'state': 'enforced'}}},
    {'agents': {'concept:agent-curator': {'effort': 'xhigh'}}},
    {'agents': {'concept:agent-curator': {'model_calls': 0}}},
    {'extra_deny': 'Bash'},
    {'colour': 'red'},
])
def test_write_check_refuses_a_bad_override(store, props):
    out = fragment.merge_fragment({'owner': OWNER, 'nodes': [_host_node('claude-code', props)]}, store=store)
    assert any(w.startswith(f'host adapter {CC}: refused') for w in out['warnings']), out
    assert role_read.hosts('claude-code', owner=OWNER, store=store)['hosts'][0]['space'] is None


def test_write_check_refuses_an_override_for_an_unknown_host_or_a_none_field(store):
    out = fragment.merge_fragment({'owner': OWNER, 'nodes': [_host_node('gemini-cli', {'extra_deny': ['x']})]}, store=store)
    assert any('no built-in adapter' in w for w in out['warnings']), out
    out = fragment.merge_fragment({'owner': OWNER, 'nodes': [_host_node('vincpack', {
        'fields': {'model': {'map': {'strong': 'opus'}}}})]}, store=store)
    assert any('nothing to map' in w for w in out['warnings']), out


def test_the_defaults_node_warns_on_write(store):
    out = fragment.merge_fragment({'owner': OWNER, 'nodes': [{
        'id': rc.DEFAULTS_CONCEPT, 'type': 'concept', 'title': 'Agent defaults', 'domain': 'agent',
        'props': {'effort': 'xhigh'}}]}, store=store)
    assert any(w.startswith(rc.DEFAULTS_CONCEPT) and 'effort' in w for w in out['warnings']), out


def test_r5_unverified_fields_resolve_as_text_only(monkeypatch):
    adapter = host_adapters.builtin('claude-code')
    adapter['fields']['effort'] = {'key': None, 'map': None, 'state': 'unverified', 'source': None, 'verified': None}
    adapter['fields']['isolation'] = {'key': None, 'map': None, 'state': 'none', 'source': 'docs', 'verified': None}
    adapter['fields']['approval'] = {'key': 'approval_policy', 'map': None, 'state': 'global_only',
                                     'source': 'docs', 'verified': '2026-11-29'}
    assert oc.host_adapter_problems(adapter) == []
    monkeypatch.setattr(host_adapters, '_load', lambda: {'claude-code': adapter})
    fields = host_adapters.resolve('claude-code')['fields']
    assert fields['effort']['resolves_as'] == 'text_only' and fields['effort']['state'] == 'unverified'
    assert fields['isolation']['resolves_as'] == 'none'
    assert fields['approval']['resolves_as'] == 'global_only'
    assert fields['model']['resolves_as'] == 'enforced'


@pytest.mark.parametrize('bad', [
    {'state': 'unverified', 'verified': '2026-11-29'},
    {'state': 'enforced', 'verified': None},
    {'state': 'none', 'source': None},
    {'state': 'probably'},
])
def test_builtin_shape_refuses_a_state_without_its_evidence(bad):
    adapter = host_adapters.builtin('claude-code')
    adapter['fields']['effort'] = {**adapter['fields']['effort'], **bad}
    assert oc.host_adapter_problems(adapter)


def test_the_prefix_lives_in_the_hub_contract():
    assert host_adapters.PREFIX == hub_contract.ROLE_HOST_PREFIX == rc.HOST_PREFIX
    assert hub_contract.ROLE_HOST_PREFIX.startswith(hub_contract.ROLE_ID_PREFIX)


def test_the_sidecar_bundle_carries_the_builtin_files():
    spec = (ROOT / 'packaging/sidecar.spec').read_text(encoding='utf-8')
    assert '"host_adapters" / "*.json"' in spec and '"vinc_mcp.host_adapters"' in spec
