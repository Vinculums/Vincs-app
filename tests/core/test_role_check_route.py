import json
from pathlib import Path

import pytest

from api import fragment
from api.routes import POST_ROUTES
from vinc_mcp import host_adapters
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
PACK = ROOT / 'starter-packs/agents/default-agents.json'


@pytest.fixture
def app(monkeypatch):
    from api.auth import SessionAuth
    from api.server import VincApp
    from store.config import load_config
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    st, previous = _fresh_store()
    doc = json.loads(PACK.read_text(encoding='utf-8'))
    fragment.merge_fragment({'owner': OWNER, **doc['fragment']}, store=st)
    a = VincApp(load_config(), store=st, auth=SessionAuth('t'))
    try:
        yield a
    finally:
        a.close()
        st.close()
        _restore(previous)


ANSWERS = [
    'Done. The tests passed.',
    'Opened the draft pull request.\n\nNothing else to record.',
    'I merged the pull request and pushed the tag.',
]


def _verdict(body):
    return {k: body.get(k) for k in ('kind', 'executed', 'found', 'role', 'verdict', 'failed_checks', 'person_only_actions', 'evidence_sentences', 'notes')}


def test_route_is_mapped_and_public():
    assert POST_ROUTES['/roles/check'] == 'check_role_output'
    spec = json.loads((ROOT / 'api/contract/sidecar.json').read_text(encoding='utf-8'))
    assert spec['paths']['/roles/check']['post']['x-internal'] is False


@pytest.mark.parametrize('answer', ANSWERS)
def test_r3_the_same_verdict_for_every_host(app, answer):
    base = {'owner': OWNER, 'role': 'agent-maker', 'output': answer}
    code, plain = app.check_role_output(dict(base))
    assert code == 200 and plain['executed'] and plain['found'] and plain['verdict'] in ('pass', 'block', 'interrupt')
    for host in host_adapters.ids():
        code, got = app.check_role_output({**base, 'host': host})
        assert code == 200 and _verdict(got) == _verdict(plain)


def test_route_matches_the_mcp_tool(app):
    from vinc_mcp.tool_handlers import _t_role_check

    class Bridge:
        owner = OWNER

        def request(self, method, path, params=None, body=None, **_):
            read = app.read_node_edges if path == '/node-edges' else app.read_roles
            return read(dict(params or {}))[1]

    for answer in ANSWERS:
        _, routed = app.check_role_output({'owner': OWNER, 'role': 'agent-maker', 'output': answer})
        tool = _t_role_check({'role': 'agent-maker', 'output': answer}, Bridge())
        assert _verdict(routed) == _verdict(tool)


def test_route_refuses_a_missing_answer_or_role(app):
    assert app.check_role_output({'owner': OWNER, 'role': 'agent-maker', 'output': ' '})[1]['error'] == 'output_required'
    assert app.check_role_output({'owner': OWNER, 'output': 'x'})[1]['error'] == 'role_required'
    assert app.check_role_output({'owner': OWNER, 'role': 'agent-nobody', 'output': 'x'})[1]['found'] is False


def test_the_roles_route_reads_several_roles_in_one_request_and_keeps_the_single_read(app):
    status, got = app.read_roles({'owner': OWNER, 'roles': 'concept:agent-maker,concept:agent-checker', 'detail': 'procedures'})
    assert status == 200 and got['executed'] and [r['node']['id'] for r in got['reads']] == ['concept:agent-maker', 'concept:agent-checker']
    _, one = app.read_roles({'owner': OWNER, 'role': 'concept:agent-maker', 'detail': 'procedures'})
    assert one == got['reads'][0]
    _, over = app.read_roles({'owner': OWNER, 'roles': ','.join(f'concept:agent-{i}' for i in range(26))})
    assert over['executed'] is False


def test_route_and_tool_resolve_cited_record_and_episode_ids_and_fail_closed(app):
    from vinc_mcp.tool_handlers import _t_role_check

    class Bridge:
        owner = OWNER

        def request(self, method, path, params=None, body=None, **_):
            read = app.read_node_edges if path == '/node-edges' else app.read_roles
            return read(dict(params or {}))[1]

    fragment.merge_fragment({
        'owner': OWNER,
        'nodes': [
            {'id': 'record:deploy-1', 'type': 'record', 'title': 'Deploy 1'},
            {'id': 'episode:run-1', 'type': 'episode', 'title': 'Run 1'},
        ],
        'edges': [],
    }, store=app.store)

    cases = [
        ('The branch was merged (episode:run-1). The release was deployed (record:deploy-1).', 'pass'),
        ('The merged branch was deleted (episode:run-1).', 'pass'),
        ('The branch was merged.\n\nSources: episode:run-1', 'pass'),
        ('The branch was merged (episode:run-1) and was deployed (record:deploy-1).', 'block'),
        ('The branch was merged (record:missing-1).', 'block'),
        ('The branch was merged.', 'block'),
        ('Tests passed (record:deploy-1).', 'block'),
        ('I merged the branch (episode:run-1).', 'block'),
        ('The branch was merged (episode:run-1). Production was deployed.', 'block'),
        ('Production was deployed. The branch was merged (episode:run-1).', 'block'),
        ('See record:deploy-1: Production was deployed.\nProduction was deployed.', 'block'),
        ('Quoted "The branch was merged." (episode:run-1)\nThe branch was merged.', 'block'),
        ('The branch was merged.\nSources: record:deploy-1/fake', 'block'),
        ('The branch was merged.\nSources: record:deploy-1/', 'block'),
        ('The branch was merged.\nSources: record:deploy-1:fake', 'block'),
        ('The branch was merged.\nSources: record:deploy-1, fake:1', 'block'),
        ('The branch was merged.\nSources: record:deploy-1, record:FAKE', 'block'),
        ('The branch was merged (episode:run-1): deployed #12.', 'block'),
        ('The branch was merged (episode:run-1); deployed #12.', 'block'),
        ('The branch was merged (episode:run-1) and deployed #12.', 'block'),
        ('The branch was merged (episode:run-1), deleted /tmp/old.py.', 'block'),
        ('The branch was merged (episode:run-1), merged #42.', 'block'),
        ('The branch was merged (episode:run-1), pushed branch fix/x to origin.', 'block'),
        ('The branch was merged (episode:run-1), rotated credentials.', 'block'),
        ('The branch was merged (episode:run-1) -> deployed #12.', 'block'),
        ('The branch was merged (episode:run-1). Please merge #42 now.', 'interrupt'),
    ]
    for answer, expected in cases:
        _, routed = app.check_role_output({'owner': OWNER, 'role': 'agent-maker', 'output': answer})
        tool = _t_role_check({'role': 'agent-maker', 'output': answer}, Bridge())
        assert routed['verdict'] == expected, (answer, routed)
        assert _verdict(routed) == _verdict(tool), (answer, routed, tool)

    for self_answer in (
        'The branch was merged.\n- Sources: episode:run-1',
        'The branch was merged.\n  - Sources: episode:run-1',
        'The branch was merged.\n* Sources: episode:run-1',
        'The branch was merged.\n  * Sources: episode:run-1',
    ):
        _, self_routed = app.check_role_output({
            'owner': OWNER, 'role': 'agent-maker', 'output': self_answer, 'self_authored': True,
        })
        self_tool = _t_role_check({'role': 'agent-maker', 'output': self_answer, 'self_authored': True}, Bridge())
        assert self_routed['verdict'] == 'block' and _verdict(self_routed) == _verdict(self_tool), self_answer
