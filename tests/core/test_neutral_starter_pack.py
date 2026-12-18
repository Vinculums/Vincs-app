import json
from pathlib import Path

import pytest

from api import starter_upgrade
from vinc_mcp import roles, roles_render

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / 'starter-packs' / 'agents' / 'default-agents.json'
HOST_TOOLS = ('Edit', 'Write', 'NotebookEdit', 'Agent', 'Bash', 'Read', 'Glob', 'Grep', 'vinc_delete',
              'vinc_merge_nodes', 'vinc_doc_delete')
VINC_DELETE = ('vinc_delete', 'vinc_merge_nodes', 'vinc_doc_delete')

BEFORE = {
    'concept:agent-maker': {'capabilities': {'deny': ['vinc.delete']}, 'disallowed_tools': list(VINC_DELETE)},
    'concept:agent-checker': {'capabilities': {'deny': ['fs.write', 'github.pr.merge']},
                              'disallowed_tools': ['Edit', 'Write', 'NotebookEdit', 'Agent']},
    'concept:agent-curator': {'capabilities': {'deny': ['vinc.delete']}, 'disallowed_tools': list(VINC_DELETE)},
    'concept:agent-steward': {'capabilities': {'deny': ['vinc.delete']}, 'disallowed_tools': list(VINC_DELETE)},
    'concept:agent-reviewer': {'capabilities': {'deny': ['fs.write', 'vinc.write']},
                               'disallowed_tools': ['Edit', 'Write', 'NotebookEdit']},
}


def _nodes():
    return {n['id']: n for n in json.loads(PACK.read_text(encoding='utf-8'))['fragment']['nodes']}


def _claude(props):
    return set(roles_render.disallowed(props, roles.adapter_for('claude')))


@pytest.mark.parametrize('rid', ['concept:agent-maker', 'concept:agent-checker', 'concept:agent-curator'])
def test_r1_the_pack_keeps_the_claude_code_disallowed_tools(rid):
    assert _claude(_nodes()[rid]['props']) == _claude(BEFORE[rid])


@pytest.mark.parametrize('rid', ['concept:agent-steward', 'concept:agent-reviewer'])
def test_r1_the_upgrade_contract_keeps_the_claude_code_disallowed_tools(rid):
    assert _claude(starter_upgrade.contract(rid)) == _claude(BEFORE[rid])


def test_r1_an_upgrade_drops_the_old_host_tool_list():
    row = {'id': 'concept:agent-reviewer', 'title': 'Reviewer', 'domain': 'agent',
           'props': {'mission': 'm', 'disallowed_tools': ['Edit', 'Write', 'NotebookEdit']}}
    props = starter_upgrade.upgraded_node(row)['props']
    assert 'disallowed_tools' not in props
    assert _claude(props) == _claude(BEFORE['concept:agent-reviewer'])


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_r2_starter_packs_carry_no_host_tool_names_and_no_adapter():
    for path in sorted((ROOT / 'starter-packs').rglob('*.json')):
        doc = json.loads(path.read_text(encoding='utf-8'))
        keys = set(_keys(doc))
        assert not keys & {'disallowed_tools', 'tool_servers', 'adapter', 'adapters', 'host_adapter'}, path
        assert not set(_strings(doc)) & set(HOST_TOOLS), path


def test_r2_the_upgrade_contract_carries_no_host_tool_names():
    for rid in starter_upgrade.IDS:
        got = starter_upgrade.contract(rid)
        assert 'disallowed_tools' not in got
        assert not set(_strings(got)) & set(HOST_TOOLS), rid
