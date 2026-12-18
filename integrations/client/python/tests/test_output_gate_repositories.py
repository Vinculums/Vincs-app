import json
from pathlib import Path

from vinc_client.output_gate import OutputGate, ToolProof

FIXTURES = Path(__file__).resolve().parents[3] / 'fixtures' / 'output_gate'
PROFILES = {p['id']: p for p in json.loads((FIXTURES / 'proposed-role-checks.json').read_text(encoding='utf-8'))['profiles']}
DEV = 'concept:agent-dev-core'
MANIFEST = {'producer': 'role:acme', 'run': 'r1', 'claims': [{'what': 'Implemented', 'evidence_ids': ['record:evidence']}]}


def acme_role(repos=('acme-api', 'acme-web')):
    props = json.loads(json.dumps(PROFILES[DEV]))
    props['gates'] = props['gates'][:3] + [
        {'id': 'api_tests', 'check': {'type': 'command_success', 'command': 'make test', 'repos': ['acme-api']},
         'on_fail': 'block'}]
    if repos is not None:
        props['repos'] = list(repos)
    return props


def handoff(gate, repositories, proofs=()):
    return gate.evaluate('Ready', phase='handoff', manifest=MANIFEST, resolved_sources=['record:evidence'],
                         repositories=repositories, proofs=list(proofs))


def test_a_role_naming_its_own_repository_passes_its_command_check():
    gate = OutputGate(acme_role())
    assert gate.evaluate('Okay').verdict == 'pass'
    ran = ToolProof('command', 'make test', 'c1', True)
    assert handoff(gate, ['acme-api'], [ran]).verdict == 'pass'
    missing = handoff(gate, ['acme-api'])
    assert missing.verdict == 'block' and 'api_tests' in missing.failed_checks
    assert handoff(gate, ['acme-web']).verdict == 'pass'


def test_a_role_naming_repositories_hands_off_only_to_them():
    gate = OutputGate(acme_role())
    for outside in (['Vinc'], ['Vinc-homepage'], ['acme-api', 'other'], []):
        result = handoff(gate, outside, [ToolProof('command', 'make test', 'c1', True)])
        assert result.verdict == 'block' and result.failed_checks == ('missing_handoff_repository',)


def test_a_role_naming_no_repository_accepts_any_repository_name():
    for repos in (None, []):
        gate = OutputGate(acme_role(repos))
        assert gate.evaluate('Okay').verdict == 'pass'
    gate = OutputGate(PROFILES[DEV])
    ran = [ToolProof('command', c, f'c{i}', True) for i, c in enumerate(PROFILES[DEV]['source_gates'])]
    for repo in ('Vinc', 'Vinc-homepage', 'acme-api'):
        assert handoff(gate, [repo], ran).verdict == 'pass'
    assert handoff(gate, [' '], ran).failed_checks == ('missing_handoff_repository',)


def test_a_claim_naming_a_role_repository_needs_a_proof_from_that_repository():
    gate = OutputGate(acme_role())
    sentence = 'I ran the acme-api tests; all tests passed.'
    other = ToolProof('tests', 'acme-web: npm test', 'c1', True, sentence)
    same = ToolProof('tests', 'acme-api: make test', 'c2', True, sentence)
    assert gate.evaluate(sentence, proofs=[other]).verdict == 'block'
    assert gate.evaluate(sentence, proofs=[same]).verdict == 'pass'


def test_a_malformed_repository_list_blocks():
    for repos in ('acme-api', [''], [' acme-api'], [7]):
        props = dict(PROFILES[DEV], repos=repos)
        result = OutputGate(props).evaluate('Okay')
        assert result.verdict == 'block' and result.failed_checks == ('invalid_role_contract',)
