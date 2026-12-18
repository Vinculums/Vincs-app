import copy
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import fragment, share
from api.cli_tools import tool_request
from vinc_mcp import host_adapters, roles, roles_contract
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
FORMATS = ('skill', 'claude', 'gpt', 'agents-md')


def _got(props, rid='concept:agent-x', defaults=None):
    base = {'mission': 'Do the work.', 'tier': 'execute', 'rung': 'strong'}
    return {'executed': True, 'found': True, 'relations': [], 'peers': [],
            'node': {'id': rid, 'title': 'X', 'domain': 'agent', 'rev': 1, 'tags': [], 'props': {**base, **props}},
            **({'defaults': defaults} if defaults else {})}


def _export(props, fmt='claude', **kw):
    out = roles_contract.render_role_export(_got(props, defaults=kw.pop('defaults', None)), fmt, owner=OWNER, **kw)
    assert out['executed'], out
    return out['content']


def _front(text):
    return text.split('\n---\n', 1)[0].split('\n')[1:]


def _adapter(**states):
    got = roles.adapter_for('claude')
    for name, state in states.items():
        got['fields'][name] = {**got['fields'][name], 'resolves_as': state}
    return got


def test_r1_enforced_claude_code_fields_keep_their_front_matter_bytes():
    props = {'budget': {'model_calls': 100}, 'isolation': 'worktree',
             'capabilities': {'deny': ['vinc.delete', 'shell.exec']}, 'disallowed_tools': ['Agent']}
    front = _front(_export(props))
    assert front[2:] == ['model: opus', 'isolation: worktree', 'maxTurns: 100',
                         'disallowedTools: Agent, Bash, mcp__vinc__vinc_delete, mcp__vinc__vinc_delete_edge, '
                         'mcp__vinc__vinc_doc_delete, mcp__vinc__vinc_merge_nodes, mcp__claude_ai_Vinc__vinc_delete, '
                         'mcp__claude_ai_Vinc__vinc_delete_edge, mcp__claude_ai_Vinc__vinc_doc_delete, '
                         'mcp__claude_ai_Vinc__vinc_merge_nodes']


def test_r1_the_neutral_isolation_maps_to_worktree_in_claude_code_only():
    assert 'isolation: worktree' in _front(_export({'isolation': 'separate_copy'}))
    assert not any(line.startswith('isolation') for line in _front(_export({'isolation': 'none'})))
    text = _export({'isolation': 'separate_copy'}, 'agents-md')
    assert 'isolation separate_copy: this host has no per-agent isolation' in text


def test_r2_format_claude_and_host_claude_code_are_one_request():
    def ask(**kw):
        args = SimpleNamespace(cmd='role', rolecmd='export', owner=None, id='agent-maker', out=None,
                               vinc_server=None, **kw)
        return tool_request(args)
    assert ask(format='skill', host='claude-code') == ask(format='claude', host=None)
    assert ask(format='skill', host='agents-md')[1]['format'] == 'agents-md'
    assert host_adapters.FORMAT_HOSTS['claude'] == 'claude-code'


def test_r4_space_notes_come_before_agent_notes_without_repeats():
    defaults = {'id': 'concept:agent-defaults', 'notes': ['Use the team space.', 'Ask before deleting.']}
    props = {'notes': ['Ask before deleting.', 'Name the issue in the branch.']}
    for fmt in FORMATS:
        text = _export(props, fmt, defaults=defaults)
        block = text[text.index('## Notes'):]
        found = [n for n in ('Use the team space.', 'Ask before deleting.', 'Name the issue in the branch.')
                 if n in block]
        assert found == ['Use the team space.', 'Ask before deleting.', 'Name the issue in the branch.'], fmt
        assert block.count('Ask before deleting.') == 1, fmt
    assert '## Notes' not in _export({})


def test_r6_an_unverified_field_is_text_never_a_guessed_key():
    shell = _export({'effort': 'high'}, adapter=_adapter(effort='unverified'))
    assert not any(line.startswith('effort') for line in _front(shell))
    assert 'rung strong, effort high.' in shell
    assert '- effort high: the host has no verified setting this file fills; advisory' in shell


def test_the_measured_claude_code_effort_is_a_front_matter_key():
    shell = _export({'effort': 'high'})
    assert _front(shell)[2:4] == ['model: opus', 'effort: high']
    assert 'has no verified setting this file fills' not in shell


def test_a_denied_agent_delegate_closes_the_agent_tool_without_a_named_tool():
    front = _front(_export({'capabilities': {'deny': ['agent.delegate', 'fs.write']}}))
    tools = next(line for line in front if line.startswith('disallowedTools: '))[17:].split(', ')
    assert {'Agent', 'Write', 'Edit', 'NotebookEdit'} <= set(tools) and 'Bash' not in tools
    for fmt in ('codex', 'cursor', 'antigravity'):
        assert 'disallowedTools' not in _export({'capabilities': {'deny': ['agent.delegate']}}, fmt)


def test_r6_limits_become_text_when_the_adapter_does_not_enforce_them():
    entry = roles.build_payload([_got({'budget': {'model_calls': 40}})['node']])['roles'][0]
    enforced = roles.render_shell(entry, adapter=_adapter())
    loose = roles.render_shell(entry, adapter=_adapter(limits='text_only', effort='enforced'))
    assert 'maxTurns: 40' in _front(enforced)
    assert not any('maxTurns' in line for line in _front(loose))
    assert '- model_calls: 40 (stated limit the host does not enforce' in loose


def test_an_enforced_effort_uses_the_adapter_key_and_a_space_agent_layer_wins():
    adapter = _adapter(effort='enforced')
    adapter['agents'] = {'concept:agent-x': {'model': 'claude-opus-5-5', 'model_calls': 7}}
    entry = roles.build_payload([_got({'effort': 'max', 'budget': {'model_calls': 40}})['node']])['roles'][0]
    front = _front(roles.render_shell(entry, adapter=adapter))
    assert front[2:5] == ['model: claude-opus-5-5', 'effort: max', 'maxTurns: 7']


def test_r3_the_host_constants_are_gone_from_code():
    names = ('RUNG_TO_MODEL', 'HOST_BUDGET_FIELDS', 'CLAUDE_CODE_BUILTINS', 'OPENCLAW_BUILTINS',
             'VINC_SERVERS', 'claude_code_disallowed')
    hits = [f'{p.relative_to(ROOT)}: {n}' for p in (ROOT / 'vinc_mcp').rglob('*.py')
            for n in names if re.search(r'\b' + n + r'\b', p.read_text(encoding='utf-8'))]
    assert hits == []


def test_r5_the_renderer_names_no_workspace_path_or_issue_key():
    text = (ROOT / 'vinc_mcp/roles_render.py').read_text(encoding='utf-8')
    assert not re.search(r'/home/|~/dev|_scratch|\bVIN-\d+|Vinculums/|decision:agent-model-ladder', text)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    st, previous = _fresh_store()
    try:
        yield st
    finally:
        st.close()
        _restore(previous)


def test_a_pack_cannot_carry_the_host_admin_flag(store, monkeypatch):
    seen = []
    real = fragment.merge_fragment

    def spy(body, **kw):
        seen.append(copy.deepcopy(body))
        return real(body, **kw)
    monkeypatch.setattr(share.frag, 'merge_fragment', spy)
    node = {'id': host_adapters.node_id('claude-code'), 'type': 'concept', 'title': 'Host', 'domain': 'agent',
            'props': {'fields': {'model': {'map': {'strong': 'claude-opus-5-5'}}}}}
    pack = {'vinc_pack': share.PACK_VERSION, 'kind': 'share', 'manifest': {},
            'fragment': {'nodes': [node], 'edges': [], '_host_admin': True}}
    share.import_share_pack(pack, owner=OWNER, store=store)
    assert seen and all('_host_admin' not in body for body in seen)
