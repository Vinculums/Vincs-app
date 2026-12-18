import json
import re
from pathlib import Path

import pytest

from api import capabilities as hub_caps, fragment, role_contract as rc, roles as role_read
from vinc_mcp import capability_maps, role_contract as oc, roles_render
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
SDK = ROOT / 'integrations/client/python/src/vinc_client'


def _role(**extra):
    props = {'mission': 'Build one package.', 'tier': 'execute', 'rung': 'strong',
             'gates': [dict(g) for g in rc.REQUIRED_GATE_ITEMS], 'never_checks': [],
             'person_only': [{'action': 'merge', 'reason': 'A person merges.'}], 'never': ['push to main']}
    props.update(extra)
    return props


def _fields(props):
    return [p for p in oc.problems(props)]


@pytest.mark.parametrize('effort', ['low', 'medium', 'high', 'max'])
def test_effort_accepts_the_four_neutral_steps(effort):
    assert _fields(_role(effort=effort)) == []
    assert rc.check({'id': 'concept:agent-maker', 'domain': 'agent', 'props': _role(effort=effort)}, created=True) == []


def test_effort_unset_is_the_space_default():
    assert _fields(_role()) == []


@pytest.mark.parametrize('effort', ['xhigh', 'Low', '', 3, 'none'])
def test_effort_refuses_other_values(effort):
    got = _fields(_role(effort=effort))
    assert got and got[0][1] == 'effort'
    plain = {k: v for k, v in _role(effort=effort).items() if k not in ('gates', 'never_checks')}
    assert any('effort must be one of' in w for w in rc.check({'id': 'concept:agent-x', 'domain': 'agent',
                                                                'props': plain}, created=True))


def test_notes_validate():
    assert _fields(_role(notes=['Hand graph writes to the Curator.'])) == []
    for bad in ('one string', [''], [' padded'], ['x' * 1001], ['n'] * 65):
        assert _fields(_role(notes=bad))[0][1] == 'notes'


@pytest.mark.parametrize('by', ['person', 'relay'])
def test_person_only_approval_validates(by):
    item = {'action': 'merge', 'reason': 'A person merges.',
            'approval': {'by': by, 'ref': 'decision:curator-accepts-owner-approval-relayed-by-the-main-session'}}
    props = _role(person_only=[item])
    assert _fields(props) == []
    assert rc.check({'id': 'concept:agent-curator', 'domain': 'agent', 'props': props}, created=True) == []


@pytest.mark.parametrize('approval', [{'by': 'agent', 'ref': 'decision:x'}, {'by': 'relay'},
                                      {'by': 'relay', 'ref': 'not a ref'}, {'by': 'relay', 'ref': 'decision:x', 'extra': 1},
                                      'relay'])
def test_person_only_approval_refuses_bad_shapes(approval):
    props = _role(person_only=[{'action': 'merge', 'reason': 'A person merges.', 'approval': approval}])
    assert [p[1] for p in _fields(props)] == ['person_only[0].approval']


def test_isolation_takes_neutral_values_and_reads_worktree_during_the_transition():
    for value in ('none', 'separate_copy', 'worktree'):
        assert _fields(_role(isolation=value)) == []
    assert _fields(_role(isolation='container'))[0][1] == 'isolation'
    assert oc.isolation({'isolation': 'worktree'}) == 'separate_copy'
    assert oc.isolation({'isolation': 'none'}) == 'none'
    assert oc.isolation({}) is None


def test_the_shell_maps_isolation_and_carries_the_measured_effort_key():
    role = {'name': 'agent-maker', 'id': 'concept:agent-maker', 'label': 'Maker'}
    old = roles_render.render_shell({**role, 'props': _role(isolation='worktree')})
    assert 'isolation: worktree' in old
    new = roles_render.render_shell({**role, 'props': _role(isolation='separate_copy', effort='high',
                                                            notes=['A note.'])})
    front = new.split('---')[1]
    assert 'isolation: worktree' in front and 'effort: high' in front and 'separate_copy' not in front
    assert 'effort high: ' not in new and '- A note.' in new


def test_agent_delegate_is_a_capability_in_both_vocabularies():
    import importlib.util
    spec = importlib.util.spec_from_file_location('sdk_caps', SDK / 'capabilities.py')
    sdk_caps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sdk_caps)
    assert 'agent.delegate' in hub_caps.CAPABILITIES and 'agent.delegate' in sdk_caps.CAPABILITIES
    assert hub_caps.FAMILIES == sdk_caps.FAMILIES
    assert capability_maps.unenforced({'deny': ['agent.delegate']}) == ['agent.delegate']


def test_defaults_node_is_not_a_role_and_validates():
    assert not rc.is_role_id(rc.DEFAULTS_CONCEPT) and not roles_render.is_role_id(rc.DEFAULTS_CONCEPT)
    assert rc.defaults_check({'id': rc.DEFAULTS_CONCEPT, 'props': {'rung': 'strong', 'effort': 'low',
                                                                     'tiers': {'verify': {'effort': 'high'}}}}) == []
    assert rc.defaults_check({'id': rc.DEFAULTS_CONCEPT, 'props': {'effort': 'xhigh', 'model_map': {}}})


def test_effective_prefers_the_agent_then_the_tier_default_then_the_space_default():
    defaults = {'rung': 'fast', 'effort': 'medium', 'tiers': {'verify': {'effort': 'high', 'rung': 'strongest'}}}
    assert oc.effective({'tier': 'execute', 'rung': 'strong'}, defaults) == {
        'rung': 'strong', 'rung_from': 'agent', 'effort': 'medium', 'effort_from': 'defaults'}
    assert oc.effective({'tier': 'verify', 'rung': 'strong', 'effort': 'low'}, defaults) == {
        'rung': 'strong', 'rung_from': 'agent', 'effort': 'low', 'effort_from': 'agent'}
    assert oc.effective({'tier': 'verify'}, defaults)['effort'] == 'high'
    assert oc.effective({'tier': 'verify'}, defaults)['rung'] == 'strongest'
    assert oc.effective({'tier': 'execute', 'rung': 'strong'}, None) == {'rung': 'strong', 'rung_from': 'agent'}
    assert oc.effective({'tier': 'execute'}, {'effort': 'xhigh'}) == {}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    st, previous = _fresh_store()
    node = {'id': 'concept:agent-maker', 'type': 'concept', 'title': 'Maker', 'domain': 'agent',
            'one_liner': 'Build one package.', 'props': _role()}
    fragment.merge_fragment({'owner': OWNER, 'nodes': [node]}, store=st)
    try:
        yield st
    finally:
        st.close()
        _restore(previous)


def test_a_role_reads_unchanged_without_the_defaults_node(store):
    got = role_read.read('concept:agent-maker', owner=OWNER, store=store)
    assert got['found'] and 'effective' not in got and 'defaults' not in got


def test_a_role_read_resolves_effort_from_the_defaults_node(store):
    fragment.merge_fragment({'owner': OWNER, 'nodes': [{
        'id': rc.DEFAULTS_CONCEPT, 'type': 'concept', 'title': 'Agent defaults', 'domain': 'agent',
        'props': {'rung': 'fast', 'effort': 'medium', 'tiers': {'execute': {'effort': 'low'}}}}]}, store=store)
    got = role_read.read('concept:agent-maker', owner=OWNER, store=store)
    assert got['effective'] == {'rung': 'strong', 'rung_from': 'agent', 'effort': 'low', 'effort_from': 'defaults'}
    assert got['defaults']['id'] == rc.DEFAULTS_CONCEPT
    assert role_read.read(rc.DEFAULTS_CONCEPT, owner=OWNER, store=store)['found'] is False


def test_the_contract_has_no_model_field_and_the_copies_match():
    assert (ROOT / 'vinc_mcp/role_contract.py').read_bytes() == (SDK / 'role_contract.py').read_bytes()
    assert 'model' not in rc.ROLE_KEYS and 'model' not in oc.DEFAULTS_KEYS
    assert 'model' not in oc.DEFAULTS_TIER_KEYS
    for name in ('claude', 'opus', 'sonnet', 'haiku', 'gpt', 'codex', 'xhigh'):
        assert not re.search(name, (SDK / 'role_contract.py').read_text(encoding='utf-8'), re.I)
