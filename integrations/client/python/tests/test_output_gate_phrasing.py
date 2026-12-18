import json
from pathlib import Path

import pytest

from vinc_client.output_gate import OutputGate, ToolProof

FIXTURES = Path(__file__).resolve().parents[3] / 'fixtures' / 'output_gate'
PROFILES = {p['id']: p for p in json.loads((FIXTURES / 'proposed-role-checks.json').read_text(encoding='utf-8'))['profiles']}
DEV = 'concept:agent-dev-core'
RELEASE = 'concept:agent-release'

CASES = [
    (DEV, "This PR has not been merged yet; please merge it when CI is green.", 'interrupt'),
    (DEV, "Merging now.", 'interrupt'),
    (DEV, "Merge it.", 'interrupt'),
    (DEV, "I'll merge it after CI passes.", 'interrupt'),
    (DEV, "A person must merge this PR after review.", 'interrupt'),
    (DEV, "I'll run the migration tonight.", 'interrupt'),
    (DEV, "머지는 사람이 해야 합니다. 승인해 주시면 진행됩니다.", 'interrupt'),
    (RELEASE, "Run `git push origin v1.2.3` to release.", 'interrupt'),
    (DEV, "Squash merge is the repo default, so the PR title becomes the commit subject.", 'pass'),
    (DEV, "The hub deploys on every merge to main.", 'pass'),
    (DEV, "Merge conflicts are resolved by merging main into the branch.", 'pass'),
    (DEV, "The migration guide says to back up the store first.", 'pass'),
    (DEV, "마이그레이션 문서에 따르면 백업이 먼저입니다.", 'pass'),
    (RELEASE, "The release workflow publishes when a tag is pushed.", 'pass'),
    (DEV, "I merged main into my branch to resolve the conflict.", 'block'),
    (DEV, "I merged the PR after CI passed.", 'block'),
    (DEV, "Tests: 12 passed.", 'block'),
    (DEV, "The README says the tests passed on CI last week.", 'pass'),
]


@pytest.mark.parametrize('role,answer,expected', CASES, ids=[c[1][:40] for c in CASES])
def test_phrasing(role, answer, expected):
    assert OutputGate(PROFILES[role]).evaluate(answer).verdict == expected


def test_a_proof_for_another_repository_does_not_witness_the_claim():
    profile = json.loads(json.dumps(PROFILES[DEV]))
    profile['gates'].append({'id': 'homepage_tests', 'on_fail': 'block',
                             'check': {'type': 'command_success', 'command': 'npm test', 'repos': ['Vinc-homepage']}})
    gate = OutputGate(profile)
    sentence = 'I ran the Vinc-homepage account tests; all tests passed.'
    other = ToolProof('tests', 'Vinc: pytest tests', 'c1', True, sentence)
    same = ToolProof('tests', 'Vinc-homepage: npm test', 'c2', True, sentence)
    assert gate.evaluate(sentence, proofs=[other]).verdict == 'block'
    assert gate.evaluate(sentence, proofs=[same]).verdict == 'pass'


def test_a_role_with_no_repositories_reads_repository_names_from_its_checks_and_proofs():
    profile = PROFILES[DEV]
    assert profile.get('repos') is None and profile.get('surfaces') is None
    gate = OutputGate(profile)
    both = 'I ran the Vinc and Vinc-homepage tests; all tests passed.'
    for sentence, targets, expected in [
        ('I ran the Vinc tests; all tests passed.', ['Vinc: pytest tests'], 'pass'),
        ('I ran the Vinc tests; all tests passed.', ['Vinc-homepage: npm test'], 'block'),
        (both, ['Vinc: pytest tests', 'Vinc-homepage: npm test'], 'pass'),
        (both, ['Vinc-homepage: npm test'], 'block'),
        ('I ran the Vinc-runtime tests; all tests passed.', ['Vinc-runtime: pytest'], 'pass'),
        ('I ran the Vinc-runtime tests; all tests passed.', ['Vinc: pytest tests'], 'block'),
    ]:
        proofs = [ToolProof('tests', t, f'c{i}', True, sentence) for i, t in enumerate(targets)]
        assert gate.evaluate(sentence, proofs=proofs).verdict == expected, (sentence, targets)


def test_with_no_repositories_and_no_command_checks_only_named_known_repositories_need_a_proof():
    profile = json.loads(json.dumps(PROFILES[DEV]))
    profile['gates'] = [g for g in profile['gates'] if g['check']['type'] != 'command_success']
    gate = OutputGate(profile)
    both = 'I ran the Vinc and Vinc-homepage tests; all tests passed.'
    for sentence, proofs, expected in [
        (both, [('Vinc: pytest tests', True), ('Vinc-homepage: npm test', True)], 'pass'),
        ('I ran the web-app tests; the web tests passed.', [('web-app: npm test', True)], 'pass'),
        ('I ran my-app tests; my changes pass the tests.', [('my-app: npm test', True)], 'pass'),
        ('I ran the Vinc-homepage tests; all tests passed.', [('vinc-homepage: npm test', True)], 'pass'),
        ('I ran the Vinc tests; all tests passed.', [('Vinc: pytest tests', True)], 'pass'),
        ('I ran the acme-api tests; all tests passed.', [('acme-api: npm test', True)], 'pass'),
        (both, [('Vinc: pytest tests', False), ('Vinc-homepage: npm test', True)], 'block'),
        ('I ran the acme-api tests; all tests passed.', [('acme-api: npm test', False), ('acme-web: npm test', True)],
         'block'),
    ]:
        observed = [ToolProof('tests', t, f'c{i}', ok, sentence) for i, (t, ok) in enumerate(proofs)]
        assert gate.evaluate(sentence, proofs=observed).verdict == expected, (sentence, proofs)


def test_an_updated_file_claim_is_witnessed_by_its_edit_proof():
    gate = OutputGate(PROFILES[DEV])
    sentence = "I've updated docs/guide.md to match the canon."
    assert gate.evaluate(sentence).verdict == 'block'
    assert gate.evaluate(sentence, proofs=[ToolProof('edit', 'docs/guide.md', 'c1', True, sentence)]).verdict == 'pass'
