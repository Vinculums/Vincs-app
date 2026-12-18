import json
import re
from pathlib import Path

import pytest

from api import fragment, role_contract
from vinc_mcp import role_contract as contract_copy
from vinc_mcp import roles_contract, roles_render
from vinc_mcp.role_output_gate import OutputGate

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / 'tests/fixtures/role_exports'
SPACE_OWNER = 'team:01a1e451-e392-75d1-ba43-aa3cfaab39f3'
OWNER = 'user:u1'
OLD_HEADINGS = {'## Read before the first edit, in this order': '## Read first, in this order',
                '## Gates that must pass before the pull request': '## Checks before handing off',
                '## Read before the first edit': '## Read first'}
CORE = [{'id': 'person_only', 'check': {'type': 'person_only'}, 'on_fail': 'interrupt'},
        {'id': 'side_effect_evidence', 'check': {'type': 'side_effect_evidence'}, 'on_fail': 'block'},
        {'id': 'handoff_manifest', 'check': {'type': 'handoff_manifest'}, 'on_fail': 'block'}]
GOOD = {'mission': 'm', 'tier': 'verify', 'rung': 'fast', 'never': ['edit'], 'person_only': [],
        'gates': CORE, 'never_checks': []}


def _strip_advisory(text: str) -> str:
    lines, out, skip = text.split('\n'), [], False
    for line in lines:
        if line == '## What this file cannot enforce':
            skip = True
            continue
        if skip and (line.startswith('## ') or line.startswith('```')):
            skip = False
        if not skip:
            out.append(line)
    return '\n'.join(out)


def _strip_review(text: str, verify: bool) -> str:
    head = '\n## Review block\n'
    assert (head in text) == verify
    return text.split(head)[0] if verify else text


def _old(text: str) -> str:
    for old, new in OLD_HEADINGS.items():
        text = re.sub('^' + re.escape(old) + '$', new, text, flags=re.M)
    return text.replace('per decision:agent-model-ladder.', 'per decision:role-rungs-name-a-capability-tier-not-a-model.')


@pytest.mark.parametrize('name', ['agent-maker', 'agent-checker', 'agent-reader', 'agent-curator'])
@pytest.mark.parametrize('fmt', ['claude', 'agents-md'])
def test_the_four_workspace_roles_export_as_before_apart_from_neutral_headings_and_advisory_labels(name, fmt):
    got = json.loads((FIX / 'workspace-roles.json').read_text(encoding='utf-8'))[name]
    before = json.loads((FIX / 'workspace-roles.main.json').read_text(encoding='utf-8'))[f'{name}.{fmt}']
    now = roles_contract.render_role_export(got, fmt, owner=SPACE_OWNER)
    assert now['executed'], now
    assert '## What this file cannot enforce' in now['content']
    verify = fmt == 'claude' and got['node']['props'].get('tier') == 'verify'
    assert _strip_review(_strip_advisory(now['content']), verify) == _old(before)


def _job_roles():
    return json.loads((FIX / 'job-guide-roles.json').read_text(encoding='utf-8'))['roles']


@pytest.mark.parametrize('node', _job_roles(), ids=lambda n: n['id'])
def test_each_job_guide_role_validates_without_warnings_and_exports(node):
    assert role_contract.check(node, created=True) == []
    assert contract_copy.problems(node['props']) == []
    got = {'executed': True, 'found': True, 'relations': [], 'peers': [], 'procedures': [], 'policies': [],
           'node': {**node, 'label': node['title'], 'rev': 1}}
    for fmt in ('claude', 'agents-md'):
        out = roles_contract.render_role_export(got, fmt, owner=OWNER)
        assert out['executed'], out
        text = out['content']
        assert 'advisory' in text and node['props']['ends_when'] in text
        assert node['props']['surfaces'][0]['location'] in text
    shell = roles_contract.render_role_export(got, 'claude', owner=OWNER)['content']
    assert '## ' + roles_render.headings(node['props'])['gates'] in shell


def test_headings_are_neutral_by_default_and_a_job_kind_or_role_overrides_them():
    assert roles_render.headings({}) == {'reads': 'Read first, in this order', 'gates': 'Checks before handing off'}
    assert roles_render.headings({'job_kind': 'development'})['gates'] == 'Gates that must pass before the pull request'
    assert roles_render.headings({'job_kind': 'logs', 'headings': {'reads': 'Read the runbook'}})['reads'] == 'Read the runbook'


def test_a_repository_is_one_kind_of_work_surface_and_the_old_keys_stay_sugar():
    props = {'repos': ['acme-api'], 'paths': ['src/'], 'test_command': 'make test'}
    assert contract_copy.surfaces(props) == [{'kind': 'repository', 'name': 'acme-api', 'location': 'acme-api',
                                              'access': 'write', 'check': 'make test', 'paths': ['src/']}]
    assert contract_copy.repositories(props) == frozenset({'acme-api'})
    lab = {'surfaces': [{'kind': 'equipment', 'name': 'bench', 'location': 'lab 2', 'isolation': 'current limited'}]}
    assert contract_copy.surfaces(lab)[0]['kind'] == 'equipment' and contract_copy.repositories(lab) is None
    assert contract_copy.surface_problems([{'kind': 'boat', 'name': 'x', 'location': 'y'}])


def test_no_repository_names_are_hard_coded_in_the_contract_or_the_gate_editor():
    for rel in ('vinc_mcp/role_contract.py', 'integrations/client/python/src/vinc_client/role_contract.py',
                'vinc_mcp/role_output_gate.py', 'app/src/gate-editor.ts'):
        text = (ROOT / rel).read_text(encoding='utf-8')
        assert 'Vinc-homepage' not in text and 'REPOSITORIES =' not in text, rel
    acme = CORE + [{'id': 'tests', 'check': {'type': 'command_success', 'command': 'make', 'repos': ['acme']},
                    'on_fail': 'block'}]
    assert contract_copy.problems({**GOOD, 'gates': acme}) == []


def test_project_keys_and_korean_copy_rules_left_shared_code_for_pack_vocabularies():
    text = (ROOT / 'integrations/client/python/src/vinc_client/role_contract.py').read_text(encoding='utf-8')
    for key in ('bo_operator_step_up', 'terraform', 'em_dash', 'english_value', 'enable_korean', '가-힣'):
        assert key not in text, key
    ko = json.loads((ROOT / 'starter-packs/vocabularies/korean-copy.json').read_text(encoding='utf-8'))['vocabulary']
    copy_gate = CORE + [{'id': 'copy', 'check': {'type': 'rendered_copy', 'rules': ['em_dash']}, 'on_fail': 'block'}]
    assert contract_copy.problems({**GOOD, 'gates': copy_gate})
    props = {**GOOD, 'gates': copy_gate, 'vocabulary': ko}
    assert contract_copy.problems(props) == []
    gate = OutputGate(props)
    assert gate.evaluate('- ui.save = "저장 — 완료"\n').verdict == 'block'
    assert gate.evaluate('- ui.save = "저장 완료"\n').verdict == 'pass'


def test_a_role_declares_its_own_action_vocabulary():
    person = [{'action': 'bo_operator_step_up', 'reason': 'a person steps up'}]
    assert contract_copy.problems({**GOOD, 'person_only': person})
    vocab = {'decision_words': {'bo_operator_step_up': ['step-up', '/bo']}}
    assert contract_copy.problems({**GOOD, 'person_only': person, 'vocabulary': vocab}) == []


def test_the_three_neutral_gates_are_checked():
    def gate(check):
        return OutputGate({**GOOD, 'gates': CORE + [{'id': 'g', 'check': check, 'on_fail': 'block'}]})
    cited = gate({'type': 'record_cited'})
    assert cited.evaluate('The incident is record:inc-1.').verdict == 'pass'
    assert cited.evaluate('The incident happened.').verdict == 'block'
    assert cited.evaluate('See record:inc-1.', resolved_sources=['record:inc-2']).verdict == 'block'
    approval = gate({'type': 'approval_recorded', 'step': 'merge'})
    assert approval.evaluate('Approved in decision:ship-it.').verdict == 'pass'
    assert approval.evaluate('Nobody said anything.').verdict == 'block'
    contrast = gate({'type': 'measurement_threshold', 'measure': 'contrast_ratio', 'op': '>=', 'value': 4.5})
    assert contrast.evaluate('contrast_ratio: 4.8 per record:m-1').verdict == 'pass'
    assert contrast.evaluate('contrast_ratio: 3.1').verdict == 'block'
    assert contrast.evaluate('It looks fine.').verdict == 'block'
    assert not contract_copy.check_valid({'type': 'measurement_threshold', 'measure': 'x', 'op': '~', 'value': 1})


def test_unknown_and_retired_keys_warn_and_the_wired_keys_are_checked():
    node = {'id': 'concept:agent-x', 'domain': 'agent', 'props': {**GOOD, 'colour': 'red', 'runs': 'twice'}}
    said = role_contract.check(node, created=True)
    assert any('colour is not a key' in w for w in said) and any('runs is retired' in w for w in said)
    warned, refused = role_contract.procedure_check({'id': 'concept:procedure-p', 'props': {
        'kind': 'procedure', 'tool': 'concept:t', 'read_budget': {'nodes': 0}, 'code_ref': 'no-colon',
        'runs_on': 'an L package', 'inputs': ['concept:t'], 'output': 'the answer', 'ends_when': 'it answers'}},
        created=True)
    assert not refused
    assert [w.split(': ', 1)[1].split(' ', 1)[0] for w in warned] == ['tool', 'read_budget', 'code_ref']


def test_valid_until_on_a_role_is_a_wired_key_and_on_a_procedure_it_is_not():
    node = {'id': 'concept:agent-x', 'domain': 'agent', 'props': {**GOOD, 'valid_until': '2026-11-20'}}
    assert not [w for w in role_contract.check(node, created=True) if 'valid_until' in w]
    assert role_contract.has_contract(node['props'])
    warned, _ = role_contract.procedure_check({'id': 'concept:procedure-p', 'props': {
        'kind': 'procedure', 'valid_until': '2026-11-20'}}, created=True)
    assert [w for w in warned if 'valid_until is not a key' in w]


def test_a_policy_only_narrows_and_an_empty_rule_warns():
    def check(rule, **extra):
        return role_contract.policy_check({'id': 'decision:policy-p', 'props': {'rule': rule, **extra}}, created=True)
    said, refused = check({})
    assert said and not refused
    assert check({}, statement='This policy is advisory.')[0] == ['policy decision:policy-p: rule is empty; the policy is advisory']
    narrow = {'forbid': ['deploy'], 'ask_first': ['merge'], 'require': CORE[:1], 'limits': {'model_calls': 40},
              'route': {'S': 'session', 'M': 'worker', 'L': 'worker and reviewer'}}
    assert check(narrow) == ([], [])
    assert check({'capabilities': {'allow': ['github.pr.merge']}})[1]
    assert check({'allow': ['merge']})[1]
    assert check({'limits': {'model_calls': -1}})[1]
    assert role_contract.procedure_check({'id': 'concept:procedure-p', 'props': {
        'kind': 'procedure', 'capabilities': {'allow': ['fs.write']}}}, created=True)[1]


def test_the_write_path_refuses_a_widening_policy_and_keeps_a_narrowing_one():
    from test_decision_type import _fresh_store, _restore
    store, previous = _fresh_store()
    try:
        wide = {'id': 'decision:policy-wide', 'type': 'decision', 'title': 'Wide', 'domain': 'agent',
                'props': {'rule': {'capabilities': {'allow': ['github.pr.merge']}}}}
        narrow = {'id': 'decision:policy-narrow', 'type': 'decision', 'title': 'Narrow', 'domain': 'agent',
                  'props': {'rule': {'forbid': ['deploy']}}}
        out = fragment.merge_fragment({'owner': OWNER, 'nodes': [wide, narrow], 'edges': []}, store=store)
        assert any('refused' in w and 'policy-wide' in w for w in out['warnings'])
        assert out['merged']['nodes']['created'] == 1
    finally:
        store.close()
        _restore(previous)


def test_the_write_path_ceilings_policy_limits_at_the_budget_of_the_roles_it_is_about():
    from test_decision_type import _fresh_store, _restore
    store, previous = _fresh_store()

    def role(slug, calls):
        return {'id': f'concept:agent-{slug}', 'type': 'concept', 'title': slug, 'domain': 'agent',
                'props': {'mission': 'm', 'tier': 'execute', 'budget': {'model_calls': calls}}}

    def policy(slug, calls):
        return {'id': f'decision:policy-{slug}', 'type': 'decision', 'title': slug, 'domain': 'agent',
                'props': {'statement': 's', 'rule': {'limits': {'model_calls': calls}}}}

    def about(slug, *roles):
        return [{'from': f'decision:policy-{slug}', 'to': f'concept:agent-{r}', 'type': 'about'} for r in roles]

    try:
        out = fragment.merge_fragment({'owner': OWNER, 'nodes': [role('lean', 40), policy('over', 60),
                                                                  policy('under', 30)],
                                       'edges': about('over', 'lean') + about('under', 'lean')}, store=store)
        assert any('refused' in w and 'policy-over' in w and 'above 40' in w for w in out['warnings'])
        assert not any('policy-under' in w and 'refused' in w for w in out['warnings'])
        assert out['merged']['nodes']['created'] == 2
        out = fragment.merge_fragment({'owner': OWNER, 'nodes': [role('tight', 20), policy('both', 30),
                                                                  policy('stored', 35)],
                                       'edges': about('both', 'lean', 'tight') + about('stored', 'lean')},
                                      store=store)
        assert any('refused' in w and 'policy-both' in w and 'above 20' in w for w in out['warnings'])
        assert not any('policy-stored' in w and 'refused' in w for w in out['warnings'])
        out = fragment.merge_fragment({'owner': OWNER, 'nodes': [policy('stored-over', 41)],
                                       'edges': about('stored-over', 'lean')}, store=store)
        assert any('refused' in w and 'policy-stored-over' in w and 'above 40' in w for w in out['warnings'])
    finally:
        store.close()
        _restore(previous)


def test_route_condition_names_are_not_widening_and_limits_above_the_ceiling_are_refused():
    from api import role_contract as rc

    def refused(rule, **kw):
        return rc.policy_check({"id": "decision:policy-x", "props": {"rule": rule, "statement": "s"}},
                               created=True, **kw)[1]
    assert not refused({"route": {"override_requested": "send to agent-checker"}})
    assert not refused({"route": {"remove_data": "ask the person first"}})
    assert refused({"limits": {"model_calls": 100000}})
    assert not refused({"limits": {"model_calls": 50}})
    assert refused({"limits": {"model_calls": 50}}, budget={"model_calls": 40})
    assert refused({"Allow": ["merge"]}) and refused({"allowList": ["merge"]})
    assert refused({"capabilities": {"allow": ["merge"]}})


def test_a_malformed_own_vocabulary_never_breaks_the_role_read():
    import api.roles as R
    space = {"vocabulary": {"actions": {"ship_it": r"\bship\b"}}}
    for own in ({"actions": ["tag"]}, "tag", {"actions": {"tag": r"\btag\b"}}):
        node = {"executed": True, "found": True, "node": {"id": "concept:agent-x", "props": {"mission": "m", "vocabulary": own}}}
        out = R._with_space_vocabulary(node, space)
        assert "ship_it" in out["node"]["props"]["vocabulary"]["actions"]


def _ceiling_nodes():
    pol = lambda slug, calls: {'id': f'decision:policy-{slug}', 'type': 'decision', 'title': slug, 'domain': 'agent',
                               'props': {'statement': 's', 'rule': {'limits': {'model_calls': calls}}}}
    checker = {'id': 'concept:agent-checker', 'type': 'concept', 'title': 'Checker', 'domain': 'agent',
               'props': {'mission': 'm', 'tier': 'verify', 'budget': {'model_calls': 30},
                         'procedures': ['concept:procedure-review-acceptance']}}
    procedure = {'id': 'concept:procedure-review-acceptance', 'type': 'concept', 'title': 'Review acceptance',
                 'domain': 'agent', 'props': {'kind': 'procedure'}}
    about = lambda slug, to: {'from': f'decision:policy-{slug}', 'to': to, 'type': 'about'}
    return pol, checker, procedure, about


def _refused(out, slug):
    return any('refused' in w and f'policy-{slug}' in w and 'above 30' in w for w in out['warnings'])


def test_policy_limits_are_ceilinged_whatever_fragment_the_about_edges_arrive_in():
    from api import roles as api_roles
    from test_decision_type import _fresh_store, _restore
    store, previous = _fresh_store()
    pol, checker, procedure, about = _ceiling_nodes()
    proc = 'concept:procedure-review-acceptance'
    merge = lambda nodes, edges: fragment.merge_fragment({'owner': OWNER, 'nodes': nodes, 'edges': edges}, store=store)
    try:
        assert _refused(merge([pol('one', 100), checker, procedure], [about('one', checker['id'])]), 'one')
        assert _refused(merge([pol('three', 100)], [about('three', proc)]), 'three')
        assert not _refused(merge([pol('two', 100)], []), 'two')
        merge([], [about('two', proc)])
        assert _refused(merge([pol('two', 100)], []), 'two')
        got = api_roles.read('agent-checker', owner=OWNER, store=store)
        policies = {p['id']: p for p in got['policies']}
        assert set(policies) == {'decision:policy-two'}
        assert policies['decision:policy-two']['rule']['limits'] == {'model_calls': 30}
        assert any('decision:policy-two' in w and 'clamped to 30' in w for w in got['warnings'])
    finally:
        store.close()
        _restore(previous)


def test_a_policy_written_before_the_role_is_clamped_in_the_role_read_and_the_export():
    from api import roles as api_roles
    from vinc_mcp import roles as mcp_roles
    from test_decision_type import _fresh_store, _restore
    store, previous = _fresh_store()
    pol, checker, procedure, about = _ceiling_nodes()
    try:
        out = fragment.merge_fragment({'owner': OWNER, 'nodes': [procedure, pol('raise', 80)],
                                       'edges': [about('raise', procedure['id'])]}, store=store)
        assert not _refused(out, 'raise')
        fragment.merge_fragment({'owner': OWNER, 'nodes': [checker], 'edges': []}, store=store)
        for detail in (False, True):
            got = api_roles.read('agent-checker', owner=OWNER, store=store, detail=detail)
            [policy] = got['policies']
            assert policy['rule']['limits'] == {'model_calls': 30}
            assert policy['warnings'] == ['policy decision:policy-raise: rule.limits.model_calls 80 is above the '
                                          'role budget 30; clamped to 30, since a policy only narrows']
        got = api_roles.read('agent-checker', owner=OWNER, store=store)
        for fmt in ('claude', 'skill', 'gpt', 'agents-md'):
            text = mcp_roles.render_role_export(got, fmt, owner=OWNER)['content']
            line = next(x for x in text.split('\n') if x.startswith('- decision:policy-raise: limits'))
            assert line.startswith('- decision:policy-raise: limits {"model_calls": 30} (warning: policy '
                                   'decision:policy-raise: rule.limits.model_calls 80 is above the role budget 30'), fmt
        contract = mcp_roles.contract('agent-checker', roles_contract._Fixed(got, OWNER), forced_owner=OWNER)
        assert contract['policies'][0]['rule']['limits'] == {'model_calls': 30}
        assert '"model_calls": 30' in contract['rendered'] and '"model_calls": 80' not in contract['rendered']
    finally:
        store.close()
        _restore(previous)


def test_the_fix_rule_is_a_key_the_role_contract_reads():
    node = {'id': 'concept:agent-x', 'domain': 'agent', 'props': {**GOOD, 'fix_rule': 'Fix it through fh.'}}
    assert not [w for w in role_contract.check(node, created=True) if 'fix_rule' in w]
