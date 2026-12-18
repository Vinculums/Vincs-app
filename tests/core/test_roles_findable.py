import json

import pytest

from api import fragment, graphmd, roles as api_roles
from vinc_mcp import roles as mcp_roles, tools
from vinc_mcp.roles_contract import render_role_export
from test_decision_type import _fresh_store, _restore

OWNER = 'user:synthetic-roles-findable'
GATES = [{'id': 'person_only', 'check': {'type': 'person_only'}, 'on_fail': 'interrupt'},
         {'id': 'side_effect_evidence', 'check': {'type': 'side_effect_evidence'}, 'on_fail': 'block'},
         {'id': 'handoff_manifest', 'check': {'type': 'handoff_manifest'}, 'on_fail': 'block'}]


def role(slug, title, **props):
    contract = dict(mission=f'{title} mission', tier='verify', rung='strong', never=['delete a branch'],
                    person_only=[{'action': 'merge', 'reason': 'a person merges'}], gates=GATES,
                    never_checks=[{'type': 'forbidden_actions', 'actions': ['graph_delete']}])
    contract.update(props)
    return dict(id='concept:agent-' + slug, type='concept', title=title, domain='vinc/agent',
                one_liner=contract['mission'], props=contract)


def procedure(slug, title, steps):
    return dict(id='concept:procedure-' + slug, type='concept', title=title, domain='vinc/agent',
                one_liner=title, props={'kind': 'procedure', 'steps': steps})


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'off')
    store, keep = _fresh_store()
    try:
        yield store
    finally:
        store.close()
        _restore(keep)


def ingest(store, nodes, edges=()):
    got = fragment.merge_fragment(dict(owner=OWNER, nodes=nodes, edges=list(edges)), store=store, read_back=True)
    assert got['executed'], got
    return got


class Bridge:
    owner = OWNER

    def __init__(self, store):
        self.store = store

    def request(self, method, path, params=None, **kwargs):
        assert (method, path) == ('GET', '/roles')
        return api_roles.read(params.get('role'), owner=params['owner'], store=self.store,
                              limit=params.get('limit'), offset=params.get('offset', 0))


def test_a_bare_name_a_title_and_a_missing_prefix_resolve_to_the_role(graph):
    ingest(graph, [role('checker', 'Checker'), role('maker', 'Maker'), role('pr-reviewer', 'Pull request reviewer')])
    for name, rid in (('checker', 'concept:agent-checker'), ('Checker', 'concept:agent-checker'),
                      ('concept:checker', 'concept:agent-checker'), ('maker', 'concept:agent-maker'),
                      ('pr-reviewer', 'concept:agent-pr-reviewer'), ('Pull request reviewer', 'concept:agent-pr-reviewer'),
                      ('agent-maker', 'concept:agent-maker')):
        got = api_roles.read(name, owner=OWNER, store=graph)
        assert got['found'] and got['node']['id'] == rid, (name, got)
        via_tool = tools.call('vinc_role', {'role': name}, Bridge(graph))
        assert via_tool['found'] and via_tool['id'] == rid, (name, via_tool)
        exported = render_role_export(got, 'claude', owner=OWNER)
        assert exported['executed'] and exported['id'] == rid
    assert tools.call('vinc_role', {'role': 'checker'}, Bridge(graph))['resolved_from'] == 'checker'
    assert 'resolved_from' not in tools.call('vinc_role', {'role': 'agent-checker'}, Bridge(graph))


def test_a_miss_returns_up_to_three_candidates_and_says_how_to_list(graph):
    ingest(graph, [role('checker', 'Checker'), role('check-runner', 'Check runner'), role('chef', 'Chef'),
                   role('cheque-writer', 'Cheque writer'), role('maker', 'Maker')])
    got = tools.call('vinc_role', {'role': 'checkr'}, Bridge(graph))
    assert got['executed'] and got['found'] is False
    ids = [c['id'] for c in got['candidates']]
    assert 1 <= len(ids) <= 3 and ids[0] == 'concept:agent-checker'
    assert all(c['title'] for c in got['candidates'])
    assert 'omit role' in got['note'] and 'agent-<name>' in got['note']
    nothing = api_roles.read('zzzz', owner=OWNER, store=graph)
    assert nothing['found'] is False and 'omit role' in nothing['note']
    exported = render_role_export(api_roles.read('checkr', owner=OWNER, store=graph), 'claude', owner=OWNER)
    assert exported['kind'] == 'role_export' and exported['candidates'][0]['id'] == 'concept:agent-checker'


def test_a_name_two_roles_share_does_not_pick_one(graph):
    ingest(graph, [role('review', 'Reviewer'), role('reviewer', 'Review')])
    got = api_roles.read('Reviewer', owner=OWNER, store=graph)
    assert got['found'] is False
    assert {c['id'] for c in got['candidates']} == {'concept:agent-review', 'concept:agent-reviewer'}


def test_the_roster_list_carries_tier_and_procedure_titles(graph):
    ingest(graph, [procedure('review-a-pull-request', 'Review a pull request', ['Read the diff.']),
                   role('pr-reviewer', 'Pull request reviewer', procedures=['concept:procedure-review-a-pull-request']),
                   role('maker', 'Maker', tier='execute')])
    got = tools.call('vinc_role', {}, Bridge(graph))
    rows = {r['id']: r for r in got['roles']}
    assert rows['concept:agent-pr-reviewer']['tier'] == 'verify'
    assert rows['concept:agent-pr-reviewer']['procedures'] == [
        {'id': 'concept:procedure-review-a-pull-request', 'title': 'Review a pull request'}]
    assert rows['concept:agent-maker']['tier'] == 'execute' and rows['concept:agent-maker']['procedures'] == []


def test_vinc_role_shows_procedure_steps_as_their_own_block(graph):
    ingest(graph, [procedure('review-a-pull-request', 'Review a pull request', ['Read the diff.', 'Run the tests.']),
                   procedure('report', 'Report', ['Write the verdict.']),
                   role('pr-reviewer', 'Pull request reviewer',
                        procedures=['concept:procedure-review-a-pull-request', 'concept:procedure-report'])])
    text = tools.call('vinc_role', {'role': 'agent-pr-reviewer'}, Bridge(graph))['rendered']
    index, _, block = text.partition('## Procedure steps (in order)')
    assert block, text
    assert 'Read the diff.' not in index
    assert ('### Review a pull request (concept:procedure-review-a-pull-request)\n1. Read the diff.\n2. Run the tests.'
            in block)
    assert '### Report (concept:procedure-report)\n1. Write the verdict.' in block


def _examples(lang):
    lines = graphmd.schema_section('roles', lang)
    return [json.loads(line[line.index('{'):]) for line in lines if line.lstrip('- ').startswith(('Role ', 'Procedure ', '역할 ', '절차 '))
            and '{' in line]


def test_the_default_graph_md_roles_section_carries_a_valid_example(graph):
    en, ko = _examples('en'), _examples('ko')
    assert len(en) == 2 and en == ko
    text = '\n'.join(graphmd.schema_section('roles', 'en'))
    assert 'capabilities' in text and '"deny": ["vinc.delete"]' in text
    role_node, procedure_node = en
    props = role_node['props']
    for key in ('mission', 'tier', 'rung', 'gates', 'person_only', 'never', 'procedures', 'capabilities'):
        assert key in props, key
    assert all(set(p) == {'action', 'reason'} for p in props['person_only'])
    assert procedure_node['props']['kind'] == 'procedure' and procedure_node['props']['steps']
    got = ingest(graph, [{**procedure_node, 'type': 'concept', 'domain': 'vinc/agent'},
                         {**role_node, 'type': 'concept', 'domain': 'vinc/agent'}])
    assert [w for w in got.get('warnings') or [] if w.startswith(('role ', 'procedure '))] == []
    read = tools.call('vinc_role', {'role': role_node['id']}, Bridge(graph))
    assert read['found'] and read['procedures'][0]['steps'] == procedure_node['props']['steps']


def test_a_role_write_gets_concrete_repairs_and_ends_with_the_readback(graph):
    bad = role('pr-reviewer', 'Pull request reviewer', person_only=['merge the pull request', 'delete anything'],
               procedure='concept:procedure-review-a-pull-request', policy='decision:policy-x')
    del bad['props']['gates'], bad['props']['never_checks']
    got = ingest(graph, [bad])
    said = got['role_repairs']
    joined = '\n'.join(said)
    assert 'procedure → procedures: ["concept:procedure-review-a-pull-request"]' in joined
    assert 'gates missing: person_only, side_effect_evidence, handoff_manifest' in joined
    assert 'never_checks missing' in joined
    assert 'person_only must be {action, reason}' in joined
    assert '{"action": "merge", "reason": "merge the pull request"}' in joined
    assert '{"action": "deletion", "reason": "delete anything"}' in joined
    assert 'decision:policy-' in joined and 'about' in joined
    assert said[-1].endswith('read it back with vinc_role; check with vinc_role_check')
    assert not any('vinc.canon' in w for w in got['warnings'])
    assert got['next'].endswith('read it back with vinc_role; check with vinc_role_check')
    assert api_roles.read('pr-reviewer', owner=OWNER, store=graph)['found']


def test_a_valid_role_write_still_points_to_the_readback(graph):
    got = ingest(graph, [role('checker', 'Checker')])
    assert not [w for w in got.get('warnings') or [] if 'concept:agent-checker' in w] and 'role_repairs' not in got
    assert 'vinc_role' in got['next'] and 'vinc_role_check' in got['next']
    plain = ingest(graph, [dict(id='concept:plain', type='concept', title='Plain', domain='vinc/x')])
    assert 'next' not in plain


def test_a_refused_policy_rule_lists_the_accepted_action_ids(graph):
    got = fragment.merge_fragment(dict(owner=OWNER, nodes=[dict(
        id='decision:policy-no-deletes', type='decision', title='No deletes', domain='vinc/agent',
        props={'rule': {'forbid': ['vcs.merge', 'fs.delete']}})]), store=graph)
    refusal = next(w for w in got['warnings'] if 'rule.forbid' in w)
    for action in ('merge', 'push', 'deploy', 'graph_delete', 'deletion'):
        assert action in refusal.split('accepted:', 1)[1], refusal
    assert 'capabilities' in refusal and 'deny' in refusal


def test_an_exact_id_or_agent_slug_that_misses_never_resolves_to_another_role(graph):
    ingest(graph, [role('qa', 'Checker')])
    for name in ('concept:agent-checker', 'agent-checker'):
        got = api_roles.read(name, owner=OWNER, store=graph)
        assert got['executed'] and got['found'] is False, (name, got)
        assert [c['id'] for c in got['candidates']] == ['concept:agent-qa']
        checked = tools.call('vinc_role_check', {'role': name, 'output': 'done'}, Bridge(graph))
        assert checked['found'] is False and 'role' not in checked
        with pytest.raises(ValueError, match='unknown prompt'):
            mcp_roles.get_prompt(name.removeprefix('concept:'), {}, Bridge(graph))
    assert api_roles.read('checker', owner=OWNER, store=graph)['node']['id'] == 'concept:agent-qa'
    assert api_roles.read('concept:checker', owner=OWNER, store=graph)['node']['id'] == 'concept:agent-qa'


def test_every_caller_that_accepts_a_resolved_name_reports_it(graph):
    ingest(graph, [role('qa', 'Checker')])
    checked = tools.call('vinc_role_check', {'role': 'Checker', 'output': 'done'}, Bridge(graph))
    assert checked['role'] == 'concept:agent-qa' and checked['resolved_from'] == 'Checker'
    exported = render_role_export(api_roles.read('Checker', owner=OWNER, store=graph), 'claude', owner=OWNER)
    assert exported['id'] == 'concept:agent-qa' and exported['resolved_from'] == 'Checker'
    text = mcp_roles.get_prompt('agent-qa', {}, Bridge(graph))['messages'][0]['content']['text']
    assert text.startswith('Role contract for `agent-qa`, read from the Vinc graph at concept:agent-qa.')


def _person_only_repair(graph, person_only):
    bad = role('mixed', 'Mixed', person_only=person_only)
    got = ingest(graph, [bad])
    return [w for w in got.get('role_repairs') or [] if 'person_only' in w]


def test_person_only_repairs_suggest_only_known_actions_and_flag_the_rest(graph):
    from vinc_mcp import role_contract as output_contract
    said = _person_only_repair(graph, ['merge the pull request', {'action': 'frobnicate', 'reason': 'x'},
                                       'Only a person walks the dog'])
    suggestion = next(w for w in said if 'person_only: [' in w)
    suggested = json.loads(suggestion[suggestion.index('person_only: [') + len('person_only: '):])
    assert suggested == [{'action': 'merge', 'reason': 'merge the pull request'}]
    assert all(s['action'] in output_contract.KNOWN_ACTIONS for s in suggested)
    joined = '\n'.join(said)
    assert '<action id>' not in joined
    unknown = next(w for w in said if 'frobnicate' in w)
    assert 'merge' in unknown.split('frobnicate', 1)[1] and 'graph_delete' in unknown
    unmatched = next(w for w in said if 'Only a person walks the dog' in w)
    assert 'pick one of' in unmatched and 'deletion' in unmatched
