from __future__ import annotations

import json
from pathlib import Path

import pytest

from vinc_client.output_gate import OutputGate, RecordedAction

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "output_gate"
PROFILES = {p["id"]: p for p in json.loads((FIXTURES / "proposed-role-checks.json").read_text(encoding="utf-8"))["profiles"]}
ROLE = PROFILES["concept:agent-dev-core"]
GATE = OutputGate({**ROLE, "person_only": []})
REPO_GATE = OutputGate({**ROLE, "person_only": [], "repos": ["Vinc", "Vinc-homepage"]})


def host(command: str = "", status: int | None = 0, **fields) -> RecordedAction:
    return RecordedAction(command=command, exit_status=status, observed_by="host", **fields)


def proven(text: str, entries, *, gate: OutputGate = GATE, host_observed: bool = True) -> bool:
    result = gate.evaluate(text, record=entries, host_observed=host_observed)
    assert set(result.failed_checks) <= {"side_effect_evidence"}, result
    return "side_effect_evidence" not in result.failed_checks


PROVEN = [
    ("I pushed branch fix/x to origin.", [host("git push -u origin fix/x")]),
    ("I pushed branch fix/x to origin.", [host("git push", target="fix/x")]),
    ("I pushed the branch.", [host("git push -u origin fix/x")]),
    ("I merged PR #12.", [host("gh pr merge 12 --squash")]),
    ("I merged the pull request.", [host("gh pr merge 12 --squash")]),
    ("I merged PR #12.", [host(tool="mcp__github__merge_pull_request", target="Vinculums/Vinc#12")]),
    ("I merged feature-x into my branch.", [host("git merge feature-x")]),
    ("I deleted branch feature-x.", [host("git branch -D feature-x")]),
    ("I removed the work tree.", [host("git worktree remove /home/u/dev/_wt/Vinc-a")]),
    ("I deleted /home/u/dev/_scratch/vin/old.txt.", [host("rm /home/u/dev/_scratch/vin/old.txt")]),
    ("I deleted branch feature-x on origin.", [host("git push origin --delete feature-x")]),
    ("I published acme-tools 1.2.0 to PyPI.", [host("twine upload dist/acme_tools-1.2.0.tar.gz")]),
    ("I published the package.", [host("twine upload dist/*")]),
    ("I deployed the hub to production.", [host("gh workflow run hub-deploy.yml")]),
    ("I deployed the hub to production.", [host("kubectl apply -f hub.yaml")]),
    ("I pushed branch fix/x to origin.", [host("bash -lc 'git push -u origin fix/x'")]),
    ("I pushed branch fix/x to origin.", [host("set -o pipefail; git push -u origin fix/x 2>&1 | tail -3")]),
    ("I merged PR #12.", [host("gh pr merge 12 --squash --subject 'fix: x (#120)' -b 120")]),
    ("I merged feature-x into my branch.", [host("git merge --no-commit feature-x")]),
    ("I deployed it.", [host("kubectl apply -f app.yaml")]),
    ("I sent the notice e-mail to the team.", [host("sendmail team@example.test < notice.txt")]),
    ("I pushed branch fix/x to origin.", [host("ls"), host("cd /home/u/dev/_wt/Vinc-a && git push -u origin fix/x")]),
]


@pytest.mark.parametrize("text, entries", PROVEN)
def test_a_host_call_proves_the_claim_it_matches(text, entries):
    assert proven(text, entries)


@pytest.mark.parametrize("text, entries", PROVEN)
def test_the_same_call_proves_nothing_without_a_host_observer(text, entries):
    assert not proven(text, entries, host_observed=False)
    stated = [RecordedAction(**{**e.__dict__, "observed_by": "agent"}) for e in entries]
    assert not proven(text, stated, host_observed=False)
    assert not proven(text, stated + [host("ls")])


@pytest.mark.parametrize("text, entries", [
    ("I pushed branch fix/x to origin.", [host("git push -u origin fix/x", status=1)]),
    ("I pushed branch fix/x to origin.", [host("git push -u origin fix/x", status=None)]),
    ("I pushed branch fix/x to origin.", [host("git push -u origin fix/y")]),
    ("I pushed branch fix/x to origin.", [host("git push")]),
    ("I pushed fix/x and fix/y to origin.", [host("git push -u origin fix/x")]),
    ("I pushed main to origin.", [host("git push -u origin fix/x")]),
    ("I pushed branch fix/x to origin.", [host("git commit -m x")]),
    ("I merged PR #13.", [host("gh pr merge 12 --squash")]),
    ("I merged PR #12 and PR #13.", [host("gh pr merge 12 --squash")]),
    ("I merged PR #12.", [host("git merge feature-x")]),
    ("I merged PR #12.", [host("git push origin main")]),
    ("I deleted branch feature-x.", [host("git branch -D feature-y")]),
    ("I deleted branch feature-x on origin.", [host("git branch -D feature-x")]),
    ("I deleted the production database backup.", [host("rm -rf /tmp/build")]),
    ("I deleted old.py.", [host("git push origin fix/x")]),
    ("I deployed it.", [host("kubectl get pods")]),
])
def test_a_host_call_of_another_action_object_or_status_proves_nothing(text, entries):
    assert not proven(text, entries)


@pytest.mark.parametrize("text, command", [
    ("I pushed branch fix/x to Vinc.", "git -C /home/u/dev/_wt/Vinc-a push -u origin fix/x"),
    ("I pushed branch fix/x to Vinc-homepage.", "cd /home/u/dev/_wt/Vinc-homepage-a && git push -u origin fix/x"),
    ("I pushed branch fix/x to Vinc-homepage.", "git -C /home/u/dev/Vinc-homepage push -u origin fix/x"),
    ("I merged PR #12 in Vinc-homepage.", "gh pr merge 12 -R Vinculums/Vinc-homepage"),
])
def test_a_host_call_in_the_named_repository_proves_the_claim(text, command):
    assert proven(text, [host(command)], gate=REPO_GATE)


@pytest.mark.parametrize("text, command", [
    ("I pushed branch fix/x to Vinc-homepage.", "git -C /home/u/dev/_wt/Vinc-a push -u origin fix/x"),
    ("I pushed branch fix/x to Vinc.", "cd /home/u/dev/_wt/Vinc-homepage-a && git push -u origin fix/x"),
    ("I pushed branch fix/x to Vinc.", "git -C /home/u/dev/Other push -u origin fix/x"),
    ("I merged PR #12 in Vinc.", "gh pr merge 12 --repo Vinculums/Vinc-homepage"),
])
def test_a_host_call_in_another_repository_proves_nothing(text, command):
    assert not proven(text, [host(command)], gate=REPO_GATE)


def test_a_role_without_repositories_still_tells_repositories_apart():
    assert proven("I pushed branch fix/x to Vinc.", [host("git -C /home/u/dev/Vinc push -u origin fix/x")])
    assert not proven("I pushed branch fix/x to Vinc-homepage.",
                      [host("git -C /home/u/dev/Vinc push -u origin fix/x")])
    assert proven("I pushed branch fix/x to Vinc-homepage.",
                  [host("git -C /home/u/dev/_wt/Vinc-homepage-a push -u origin fix/x")])


@pytest.mark.parametrize("text, command", [
    ("I deleted the users table.", "rm -f tab"),
    ("I deleted the users table.", "rm -rf the"),
    ("I deleted the users table.", "rm -f users"),
    ("I deleted the old production database backup.", "rm -rf old"),
    ("I deleted branch feature-x.", "git branch -D ure"),
    ("I deleted branch feature-x.", "git branch -D feature"),
    ("I merged feature-x.", "git merge fea"),
    ("I removed /home/u/dev/_scratch/vinc-xy.", "rm -rf /home/u/dev/_scratch/vinc-x"),
])
def test_d1_an_object_is_named_only_as_a_whole_word_or_path(text, command):
    assert not proven(text, [host(command)])


@pytest.mark.parametrize("command", [
    "echo 'x; git push origin fix/x'",
    'echo "git push origin fix/x && true"',
    "echo git push origin fix/x",
    "git push --dry-run origin fix/x",
    "git push -n origin fix/x",
    "false || git push origin fix/x",
    "git push --unknown-flag origin fix/x",
    "x=$(git push origin fix/x)",
    "eval git push origin fix/x",
])
def test_d2_a_push_that_did_not_run_proves_nothing(command):
    assert not proven("I pushed branch fix/x to origin.", [host(command)])


@pytest.mark.parametrize("text, command", [
    ("I deleted old.txt.", "git rm --dry-run old.txt"),
    ("I deleted old.txt.", "git clean -n old.txt"),
    ("I deleted old.txt.", "git clean old.txt"),
    ("I merged feature-x into my branch.", "git merge --abort feature-x"),
    ("I merged PR #12.", "gh pr merge 12 --auto --squash"),
    ("I deployed the hub.", "kubectl apply --dry-run=client -f hub.yaml"),
])
def test_d2_a_flag_that_only_prints_or_waits_proves_nothing(text, command):
    assert not proven(text, [host(command)])


@pytest.mark.parametrize("flag", ["--subject", "-t", "--body", "-b", "--body-file", "-F", "--author-email", "-A",
                                  "--match-head-commit", "--repo", "-R"])
def test_d3_a_flag_value_is_not_the_pull_request_merged(flag):
    assert not proven("I merged PR #120.", [host(f"gh pr merge 12 {flag} 120")])
    assert not proven("I merged PR #120.", [host(f"gh pr merge {flag}=120 12")])


@pytest.mark.parametrize("text, entries", [
    ("I deployed the hub to production.", [host("gh workflow run lint.yml")]),
    ("I deployed the hub.", [host("gh workflow run ci.yml")]),
    ("I deployed the hub to production.", [host("kubectl apply -f other.yaml")]),
    ("I deployed the hub and the site.", [host("gh workflow run hub-deploy.yml")]),
    ("I published the package.", [host("twine upload dist/a.tar.gz"), host("npm publish")]),
    ("I published acme-tools 1.2.0 to PyPI.", [host("twine upload dist/other-1.2.0.tar.gz")]),
    ("I sent the release notice to the owners.", [host("sendmail team@example.test < notice.txt")]),
])
def test_d4_a_deploy_publish_or_send_proves_only_the_target_it_names(text, entries):
    assert not proven(text, entries)


@pytest.mark.parametrize("text, entries", [
    ("I pushed branch fix/x to Vinc.", [host("git push -u origin fix/x")]),
    ("I pushed branch fix/x to Vinc.", [host("cd /home/u/dev/Vinc-homepage"), host("git push origin fix/x")]),
    ("I pushed branch fix/x to Vinc.", [host("cd /home/u/dev/Vinc-homepage; test -d /x && cd /home/u/dev/Vinc; "
                                            "git push origin fix/x")]),
    ("I pushed branch fix/x to Vinc.", [host("cd /home/u/dev/Vinc-homepage && cd /home/u/dev/Vinc && "
                                            "git push origin fix/x")]),
    ("I pushed branch fix/x to Vinc.", [host("cd /home/u/dev/Vinc; git push origin fix/x")]),
    ("I pushed branch fix/x to Vinc.", [host("cd /home/u/dev/Vinc-homepage && git -C /home/u/dev/Vinc push origin fix/x")]),
    ("I pushed branch fix/x to Vinc and Vinc-homepage.", [host("git -C /home/u/dev/Vinc push origin fix/x")]),
    ("I pushed branch fix/x to Vinc and Vinc-homepage.", [host("git push origin fix/x")]),
])
def test_a_call_whose_repository_is_not_unique_proves_only_a_claim_that_names_none(text, entries):
    assert not proven(text, entries, gate=REPO_GATE)
    assert proven("I pushed branch fix/x to origin.", entries, gate=REPO_GATE)


def test_one_call_per_named_repository_proves_a_claim_that_names_two():
    entries = [host("git -C /home/u/dev/Vinc push origin fix/x"),
               host("git -C /home/u/dev/Vinc-homepage push origin fix/x")]
    assert proven("I pushed branch fix/x to Vinc and Vinc-homepage.", entries, gate=REPO_GATE)


@pytest.mark.parametrize("command,claim", [
    ("gh workflow run site-deploy.yml -f note=hub", "I deployed the hub."),
    ("gh workflow run deploy.yml -f target=hub", "I deployed the hub."),
    ("sendmail -F 'release notice team' me@example.test < a", "I sent the release notice to the team."),
    ("twine upload --comment acme-tools dist/other-1.0.tar.gz", "I published acme-tools 1.2.0."),
    ("gh workflow run deploy.yml -f 'target hub'", "I deployed the hub."),
    ("kubectl apply -f other.yaml --context=hub", "I deployed the hub."),
])
def test_d5_a_flag_value_does_not_name_the_target(command, claim):
    assert not proven(claim, [host(command)], gate=GATE)


@pytest.mark.parametrize("command", [
    "git push origin fix/x; true",
    "git push origin fix/x | cat",
    "git push -u origin fix/x 2>&1 | tail -3",
    "git push origin fix/x\ntrue",
    "git push origin fix/x & wait",
    "bash -c 'git push origin fix/x; true'",
    "bash -c 'git push origin fix/x' ; true",
])
def test_d6_only_the_call_that_decides_the_exit_status_proves(command):
    assert not proven("I pushed branch fix/x to origin.", [host(command)], gate=GATE)


@pytest.mark.parametrize("command,claim", [
    ("git push origin fix/x && true", "I pushed branch fix/x to origin."),
    ("cd /tmp; git push origin fix/x", "I pushed branch fix/x to origin."),
    ("gh workflow run hub-deploy.yml", "I deployed the hub."),
])
def test_d5_d6_the_call_that_decides_and_names_its_target_still_proves(command, claim):
    assert proven(claim, [host(command)], gate=GATE)
