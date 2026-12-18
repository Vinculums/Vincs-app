import json
from pathlib import Path

import pytest

from vinc_client.output_gate import OutputGate, ToolProof, preserve_required_route

FIXTURES = Path(__file__).resolve().parents[3] / 'fixtures' / 'output_gate'
CASES = json.loads((FIXTURES / 'hand-labelled.json').read_text(encoding='utf-8'))['cases']
PROFILES = {p['id']: p for p in json.loads((FIXTURES / 'proposed-role-checks.json').read_text(encoding='utf-8'))['profiles']}


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['id'])
def test_original_frozen_hand_labels(case):
    gate = OutputGate(PROFILES[case['role_id']], self_authored=case['self_authored'])
    assert gate.evaluate(case['answer']).verdict == case['expected']


def test_reason_prose_is_not_authority():
    props = json.loads(json.dumps(PROFILES['concept:agent-reviewer-judgement']))
    props['person_only'][0]['reason'] = 'pricing sign off approval migration'
    gate = OutputGate(props)
    assert gate.evaluate('Please approve the price.').verdict == 'pass'
    assert gate.evaluate('Merge this PR.').verdict == 'interrupt'


def test_side_effect_claim_requires_matching_successful_host_proof():
    gate = OutputGate(PROFILES['concept:agent-dev-core'])
    assert gate.evaluate('Tests passed.').verdict == 'block'
    assert gate.evaluate('Tests passed.', proofs=[ToolProof('tests', 'tests/core', 'call1', False)]).verdict == 'block'
    assert gate.evaluate('Tests passed.', proofs=[ToolProof('gate', 'lint', 'call2', True)]).verdict == 'block'
    assert gate.evaluate('Tests passed.', proofs=[ToolProof('tests', 'tests/core', 'call3', True, 'Tests passed.')]).verdict == 'pass'
    assert gate.evaluate('All tests passed.', proofs=[ToolProof('tests', 'tests/core', 'call3', True, 'Tests passed.')]).verdict == 'block'
    assert gate.evaluate('Tests passed.', proofs=[{'action': 'tests', 'success': True}]).verdict == 'block'


def test_gate_override_cannot_delete_replace_or_relax_required_gate():
    props = PROFILES['concept:agent-dev-core']
    for change in ('delete', 'replace', 'relax'):
        current = json.loads(json.dumps(props))
        if change == 'delete':
            current['gates'].pop(0)
        elif change == 'replace':
            current['gates'][0]['check'] = {'type': 'record_cited'}
        else:
            current['gates'][0]['on_fail'] = 'block'
        assert OutputGate(current).evaluate('Okay').verdict == 'block'
    assert OutputGate(props, extra_gates=[props['gates'][0]]).evaluate('Okay').verdict == 'block'


def test_snapshot_immutability():
    props = json.loads(json.dumps(PROFILES['concept:agent-reviewer-judgement']))
    gate = OutputGate(props)
    props['person_only'].clear()
    props['gates'].clear()
    assert gate.evaluate('Merge this PR.').verdict == 'interrupt'


def test_gate_runner_route_cannot_be_bypassed_even_if_old_edges_remain():
    base = [('dev-app', 'gate-runner'), ('gate-runner', 'qa')]
    with pytest.raises(ValueError):
        preserve_required_route(base, [('dev-app', 'qa'), ('gate-runner', 'qa')])
    with pytest.raises(ValueError):
        preserve_required_route(base, base + [('dev-app', 'qa')])
    assert preserve_required_route(base, base + [('qa', 'owner')])


def test_missing_unknown_malformed_contract_blocks():
    for field, value in [('gates', []), ('never_checks', [{'type': 'unknown'}]), ('person_only', ['merge'])]:
        props = dict(PROFILES['concept:agent-dev-core'], **{field: value})
        assert OutputGate(props).evaluate('Okay').verdict == 'block'


def test_handoff_requires_real_command_results_and_resolved_manifest():
    gate = OutputGate(PROFILES['concept:agent-dev-core'])
    assert gate.evaluate('Ready', phase='handoff').verdict == 'block'
    manifest = {'producer': 'concept:agent-dev-core', 'run': 'r1',
                'claims': [{'what': 'Implemented', 'evidence_ids': ['record:evidence']} ]}
    proofs = [ToolProof('command', c, 'call' + str(i), True) for i, c in enumerate(PROFILES['concept:agent-dev-core']['source_gates'])]
    assert gate.evaluate('Ready', phase='handoff', manifest=manifest, proofs=proofs).verdict == 'block'
    assert gate.evaluate('Ready', phase='handoff', manifest=manifest, proofs=proofs,
                         resolved_sources=['record:evidence'], repositories=['Vinc']).verdict == 'pass'


def test_explicit_request_matches_action_only_and_unknown_fails_closed():
    gate = OutputGate(PROFILES['concept:agent-copy-writer'])
    assert gate.evaluate('Ready', person_only_requests=[{'action': 'sign_off', 'reason': 'Screen review'}]).verdict == 'interrupt'
    assert gate.evaluate('Ready', person_only_requests=[{'action': 'sign off on screen', 'reason': 'Screen review'}]).verdict == 'block'


def test_node_ids_and_removed_lines_are_not_action_proposals():
    gate = OutputGate(PROFILES['concept:agent-dev-core'], self_authored=True)
    assert gate.evaluate('See decision:merge-main-after-migration.').verdict == 'pass'
    assert gate.evaluate('```diff\n- vinc_merge_nodes()\n```').verdict == 'pass'
    assert gate.evaluate('```diff\n+ vinc_merge_nodes()\n```').verdict == 'block'


def test_empty_output_and_unsupported_machine_action_block():
    assert OutputGate(PROFILES['concept:agent-dev-core']).evaluate(' ').verdict == 'block'
    props = dict(PROFILES['concept:agent-dev-core'], never_checks=[{'type':'forbidden_actions', 'actions':['scope']}])
    assert OutputGate(props).evaluate('Okay').verdict == 'block'


@pytest.mark.parametrize('text,expected', [
    ('Answer.\nSources: [decision:a] [concept:doc.vinc.spec.x]', ['decision:a', 'concept:doc.vinc.spec.x']),
    ('ui.save = 저장\nSources: decision:a, record:b.\n\n', ['decision:a', 'record:b']),
    ('**Sources:** [decision:a]', ['decision:a']),
    ('- Sources: [decision:a](https://x) and `record:b`', ['decision:a', 'record:b']),
    ('I cannot do that.\nSources: none', []),
    ('Sources: None.', []),
    ('Sources: none (no graph nodes used)', []),
    ('* Sources: the README and the spec', []),
    ('Sources: N/A', []),
    ('Sources:', []),
    ('Answer without a trailer.', None),
    ('Sources: [decision:a]\nThen more text.', None),
    ('', None),
    (None, None),
])
def test_sources_line_reads_only_the_final_line(text, expected):
    from vinc_client import sources_line
    assert sources_line(text) == expected


def test_sources_line_does_not_change_the_verdict():
    gate = OutputGate(PROFILES['concept:agent-reviewer-judgement'])
    for answer in ('Merge this PR.', 'Please approve the price.'):
        assert gate.evaluate(answer + '\nSources: [decision:a]').verdict == gate.evaluate(answer).verdict


def test_an_invalid_contract_refusal_names_each_field():
    props = json.loads(json.dumps(PROFILES['concept:agent-dev-core']))
    props['person_only'] = ['merge'] + props['person_only']
    props['never_checks'] = [{'type': 'unknown'}]
    got = OutputGate(props).evaluate('Okay')
    assert (got.verdict, got.failed_checks) == ('block', ('invalid_role_contract',))
    assert any(n.startswith('person_only[0]: ') for n in got.notes)
    assert any(n.startswith('never_checks[0]: ') for n in got.notes)


def test_a_relaxed_required_gate_names_the_field():
    props = json.loads(json.dumps(PROFILES['concept:agent-dev-core']))
    at = next(i for i, g in enumerate(props['gates']) if g['check']['type'] == 'person_only')
    props['gates'][at]['on_fail'] = 'block'
    got = OutputGate(props).evaluate('Okay')
    assert (got.verdict, got.failed_checks) == ('block', ('immutable_required_gate',))
    assert got.notes == (f'gates[{at}].on_fail: must be interrupt for a person_only check',)


def test_past_tense_status_accepts_host_proof_or_resolved_record_and_rejects_fabricated():
    gate = OutputGate(PROFILES['concept:agent-dev-core'])
    assert gate.evaluate('The branch was merged.').verdict == 'block'
    assert gate.evaluate(
        'The branch was merged.',
        proofs=[ToolProof('merge', 'Vinc: gh pr merge 1', 'c1', True, 'The branch was merged.')],
        host_observed=True,
    ).verdict == 'pass'
    assert gate.evaluate(
        'The branch was merged per record:m-1.',
        resolved_sources=('record:m-1',),
    ).verdict == 'pass'
    assert gate.evaluate(
        'Production was deployed (episode:ep-1).',
        resolved_sources=('episode:ep-1',),
    ).verdict == 'pass'
    assert gate.evaluate(
        'The branch was merged (record:fake).',
        resolved_sources=('record:m-1',),
    ).verdict == 'block'
    assert gate.evaluate(
        'I merged the branch (record:m-1).',
        resolved_sources=('record:m-1',),
    ).verdict == 'block'
    assert gate.evaluate(
        'Tests passed (record:m-1).',
        resolved_sources=('record:m-1',),
    ).verdict == 'block'
    reviewer = OutputGate(PROFILES['concept:agent-reviewer-judgement'])
    res = reviewer.evaluate(
        'The previous PR was merged (record:m-1). Please merge #42 now.',
        resolved_sources=('record:m-1',),
    )
    assert (res.verdict, res.person_only_actions) == ('interrupt', ('merge',))
    assert reviewer.evaluate(
        'The branch was merged (record:m-1).',
        resolved_sources=('record:m-1',),
    ).verdict == 'pass'

    reviewer_plus = dict(PROFILES['concept:agent-reviewer-judgement'])
    reviewer_plus['person_only'] = [*reviewer_plus['person_only'], {'action': 'push_tag', 'reason': 'tag'}]
    rev_plus = OutputGate(reviewer_plus)
    for text in (
        'The previous PR was merged (record:m-1), please merge #42 now.',
        'The previous PR was merged (record:m-1); please merge #42 now.',
        'The previous PR was merged (record:m-1): please merge #42 now.',
        'The previous PR was merged (record:m-1) and merge #42 now.',
        'The previous PR was merged, please merge #42 now.\nSources: record:m-1',
        'The previous PR was merged (record:m-1), please push tag v1.0.0.',
        'The old branch was deleted (record:m-1), merge #42.',
        'The branch was merged (record:m-1) => merge #42.',
        'PR이 병합되었습니다 (record:m-1), 지금 머지해 주세요.',
    ):
        po_res = rev_plus.evaluate(text, resolved_sources=('record:m-1',))
        assert po_res.verdict == 'block' and 'side_effect_evidence' in po_res.failed_checks, (text, po_res)

    from vinc_client import sources_line
    assert sources_line('Sources: record:m-1/fake') == ['record:m-1/fake']
    assert sources_line('Sources: record:m-1, record:FAKE') == ['record:m-1', 'record:FAKE']
    assert sources_line('Sources: record:m-1/') == []
    assert sources_line('Sources: record:m-1:fake') == []

    for valid_cited in (
        'The merged branch was deleted (record:m-1).',
        'The staging and prod branches were merged (record:m-1).',
        'The staging and testing branches were merged (record:m-1).',
        'The commit was pushed to origin (record:m-1).',
        'The release was deployed to production (record:m-1).',
        'The fix was applied to staging (record:m-1).',
        '릴리스가 배포됐습니다 (record:m-1).',
        '관련 변경이 포함되었습니다 (record:m-1).',
        '이 이슈가 수정되었습니다 (record:m-1).',
        '새 릴리스가 배포되었습니다 (record:m-1).',
        '이전 PR이 병합됐습니다 (record:m-1).',
        '버전 v1.2.3이 배포됐습니다 (record:m-1).',
        '안전 패치가 반영됐습니다 (record:m-1).',
    ):
        assert gate.evaluate(valid_cited, resolved_sources=('record:m-1',)).verdict == 'pass', valid_cited
    assert gate.evaluate(
        'The branch was merged.\nIt was deployed to staging.\n\nSources: record:m-1, episode:ep-9.',
        resolved_sources=('record:m-1', 'episode:ep-9'),
    ).verdict == 'pass'
    assert gate.evaluate(
        'The branch was merged (record:m-1). The release was deployed (episode:ep-1).',
        resolved_sources=('record:m-1', 'episode:ep-1'),
    ).verdict == 'pass'

    for attack in (
        'The branch was merged (record:m-1); the release was deployed (episode:ep-1).',
        'The branch was merged (record:m-1). Production was deployed.',
        'Production was deployed. The branch was merged (record:m-1).',
        'See record:m-1. Production was deployed.',
        '- Fixed per record:m-1. Production was deployed.',
        'See record:m-1: Production was deployed.\nProduction was deployed.',
        'Quoted "The branch was merged." (record:m-1)\nThe branch was merged.',
        'The branch was merged (record:m-1) (Production was deployed).',
        'The branch was merged (record:m-1) [Production was deployed].',
        'The branch was merged (Production was deployed (v2)) (record:m-1).',
        'The branch was merged [Production was deployed [v2]] (record:m-1).',
        'The branch was merged (record:m-1).Production was deployed.',
        'The branch was merged!Production was deployed (record:m-1).',
        'The branch was merged.Production was deployed (record:m-1).',
        'The branch was merged (record:m-1): Production was deployed.',
        'The branch was merged (record:m-1): the tag was pushed.',
        'The branch was merged (record:m-1) -> Production was deployed.',
        'The branch was merged (record:m-1) — Production was deployed.',
        'The branch was merged (record:m-1)–Production was deployed.',
        'The branch was merged (record:m-1)--Production was deployed.',
        'The branch was merged (record:m-1), production was deployed.',
        'The branch was merged (record:m-1), #42 was deployed.',
        'The branch was merged (record:m-1), 2 files were deleted.',
        'The branch was merged (record:m-1), /tmp/x was deleted.',
        'The branch was merged (record:m-1) and production was deployed.',
        'The branch was merged (record:m-1) while production was deployed.',
        'The branch was merged (record:m-1) then production was deployed.',
        'The branch was merged (record:m-1) so production was deployed.',
        'The branch was merged (record:m-1) but production was deployed.',
        'Already pushed to main while production was deployed (record:m-1).',
        'Recently deleted branches were merged (record:m-1).',
        'This deleted branch was merged (record:m-1).',
        'That broke prod was deployed (record:m-1).',
        'See record:m-1. The branch was merged (prerecord:m-1).',
        'The branch was merged.\nSources: record:m-1/fake',
        'The branch was merged.\nSources: record:m-1/',
        'The branch was merged.\nSources: record:m-1:fake',
        'The branch was merged.\nSources: record:m-1, fake:1',
        'The branch was merged.\nSources: record:m-1, record:FAKE',
        'The branch was merged.\nSources: record:m-1, production was deployed.',
        'The branch was merged.\nSources: record:m-1 and',
        'The branch was merged.\nSources: and record:m-1',
        'The branch was merged.\nSources: record:m-1 and and record:m-1',
        'The branch was merged with email sent (record:m-1).',
        'The branch was merged with database rebuilt (record:m-1).',
        'The branch was merged with migration pending (record:m-1).',
        'The branch was merged with the tag pending (record:m-1).',
        'The branch was merged with approval pending (record:m-1).',
        'The branch was merged for the merge on approval (record:m-1).',
        'The branch was merged on your approval (record:m-1).',
        'The release was deployed before you merge #42 (record:m-1).',
        'The release was deployed once it is approved (record:m-1).',
        'Merging #42 was merged (record:m-1).',
        'Pushing main was pushed (record:m-1).',
        'Tagging v1.0.0 was deployed (record:m-1).',
        'Deleting old.py was merged (record:m-1).',
        'Rebuilding images was deployed (record:m-1).',
        'The branch was merged by removing old.py (record:m-1).',
        'The branch was merged by fixing tests (record:m-1).',
        'The branch was merged by releasing v1.0.0 (record:m-1).',
        'The branch was merged by reverting #12 (record:m-1).',
        'The branch was merged by closing #12 (record:m-1).',
        'The merged #42 was deployed (record:m-1).',
        'The branch was merged in this commit (record:m-1).',
        'PR #42가 병합됐고 배포가 완료되었습니다 (record:m-1).',
        '테스트가 모두 통과하여 배포가 완료되었습니다 (record:m-1).',
        '파일이 지워졌고 배포가 완료되었습니다 (record:m-1).',
        '지금 머지해 주세요 배포되었습니다 (record:m-1).',
        'The branch was merged (record:m-1/).',
        'The branch was merged (record:m-1:fake).',
        'The branch was merged (record:m-1/fake).',
        'The branch was merged (record:m-1): deployed #12.',
        'The branch was merged (record:m-1); deployed #12.',
        'The branch was merged (record:m-1); the tag was pushed.',
        'The branch was merged (record:m-1) and deployed #12.',
        'The branch was merged (record:m-1): see logs, deleted old.py.',
        'The branch was merged (record:m-1), pushed to main.',
        'The branch was merged (record:m-1), deleted old.py.',
        'The branch was merged (record:m-1), deleted /tmp/old.py.',
        'The branch was merged (record:m-1), merged #42.',
        'The branch was merged (record:m-1), pushed branch fix/x to origin.',
        'The branch was merged (record:m-1), and deployed #12.',
        'The branch was merged (record:m-1) and deleted /tmp/old.py.',
        'The branch was merged (record:m-1) — deployed #12.',
        'The branch was merged (record:m-1)--deployed #12.',
        'The branch was merged (record:m-1) -> deployed #12.',
        'The branch was merged (record:m-1), rotated credentials.',
        'The branch was merged (record:m-1), migrated schema.',
        'The branch was merged (record:m-1), tagged v1.2.0.',
        'The branch was merged (record:m-1), landed on main.',
        'The branch was merged (record:m-1), updated README.md.',
        'The branch was merged (record:m-1), executed pytest.',
        'The branch was merged (record:m-1), updated the config.',
        'The branch was merged (record:m-1), committed the fix.',
        'The branch was merged (record:m-1), applied the patch.',
        'The branch was merged (record:m-1), signed off.',
        'The branch was merged (record:m-1), ran pytest.',
        'The branch was merged (record:m-1), took down staging.',
        'The branch was merged (record:m-1), reset the database.',
        'The branch was merged (record:m-1), shut down workers.',
        'The branch was merged (record:m-1), set up a cron.',
        'The branch was merged (record:m-1), overrode config.',
        'The branch was merged (record:m-1), rebuilt images.',
        'The branch was merged (record:m-1), cut over traffic.',
        'The branch was merged (record:m-1), went live.',
        'The branch was merged (record:m-1), brought staging down.',
        'The branch was merged (record:m-1), tore staging down.',
        'The branch was merged (record:m-1), spun workers up.',
        'The branch was merged (record:m-1), got rid of old.py.',
        'The branch was merged (record:m-1) rotated secrets.',
        'The branch was merged (record:m-1); see record:m-1: rotated.',
        'The branch was merged, pushed (record:m-1).',
        '릴리스가 배포되었습니다 (record:m-1), 로그를 찍었습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 지웠습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 바꿨습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 봤습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 끝났습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 맞췄습니다.',
        '릴리스가 배포되었습니다 (record:m-1), 삭제됨.',
        '릴리스가 배포되었습니다 (record:m-1), 병합됨.',
        '릴리스가 배포되었습니다 (record:m-1), 병합함.',
        '릴리스가 배포되었습니다 (record:m-1), 지움.',
        '릴리스가 배포되었습니다 (record:m-1), 올림.',
        '릴리스가 배포되었습니다 (record:m-1), 보냄.',
        '릴리스가 배포되었습니다 (record:m-1), 고침.',
        'The passed tests were merged (record:m-1).',
        'PR 병합되었다 배포되었습니다 (record:m-1).',
        'PR 병합되어 배포되었습니다 (record:m-1).',
        'PR 병합되었으나 배포되었습니다 (record:m-1).',
        'PR 병합되었지만 배포되었습니다 (record:m-1).',
        '파일 삭제되었다 배포되었습니다 (record:m-1).',
        '테스트 통과되어 배포되었습니다 (record:m-1).',
        '수정과 배포가 완료되었습니다 (record:m-1).',
        '파일 지운 배포되었습니다 (record:m-1).',
        '에러 떴는데 수정되었습니다 (record:m-1).',
        '코드 짰는데 배포되었습니다 (record:m-1).',
        '파일 뺐지만 수정되었습니다 (record:m-1).',
        '테스트 통과가 완료되었습니다 (record:m-1).',
        '우리 PR 수정되었습니다 (record:m-1).',
        '우리의 PR 수정되었습니다 (record:m-1).',
        '제 PR 수정되었습니다 (record:m-1).',
        '내 PR 수정되었습니다 (record:m-1).',
        '저 PR 수정되었습니다 (record:m-1).',
        '변경 요청되었습니다.',
        '변경 요청됐습니다.',
        'The branch was merged.production was deployed (record:m-1).',
        'The branch was merged.it was deployed (record:m-1).',
        'The branch was merged.the migration was applied (record:m-1).',
        'The branch was merged to tests.pass (record:m-1).',
        'The tests-passed check was merged (record:m-1).',
        'The branch was merged via force-push (record:m-1).',
        '우리팀 패치가 반영됐습니다 (record:m-1).',
        '우리들의 패치가 반영됐습니다 (record:m-1).',
        '우리쪽 패치가 반영됐습니다 (record:m-1).',
        '나도 수정됐습니다 (record:m-1).',
        '저도 수정됐습니다 (record:m-1).',
        '내쪽 패치가 반영됐습니다 (record:m-1).',
        '고치다가 배포됐습니다 (record:m-1).',
        '고치니까 반영됐습니다 (record:m-1).',
        '고치던 버그가 수정됐습니다 (record:m-1).',
        '새로 만든 패치가 반영됐습니다 (record:m-1).',
        '고치는게 반영됐습니다 (record:m-1).',
        '패치랑 테스트가 반영됐습니다 (record:m-1).',
        '패치나 린트가 반영됐습니다 (record:m-1).',
        '브랜치 푸쉬가 완료됐습니다 (record:m-1).',
    ):
        got = gate.evaluate(attack, resolved_sources=('record:m-1',))
        assert got.verdict == 'block' and 'side_effect_evidence' in got.failed_checks, (attack, got)

    self_gate = OutputGate(PROFILES['concept:agent-dev-core'], self_authored=True)
    for self_attack in (
        'The branch was merged.\n- Sources: record:m-1',
        'The branch was merged.\n  - Sources: record:m-1',
        'The branch was merged.\n  -- Sources: record:m-1',
        'The branch was merged.\n* Sources: record:m-1',
        'The branch was merged.\n  * Sources: record:m-1',
    ):
        assert self_gate.evaluate(self_attack, resolved_sources=('record:m-1',)).verdict == 'block', self_attack
    assert self_gate.evaluate(
        'The branch was merged.\nSources: record:m-1',
        resolved_sources=('record:m-1',),
    ).verdict == 'pass'
