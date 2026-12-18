from __future__ import annotations

import pytest

from output_gate_corpus_record import PROPS
from vinc_client import output_gate as og
from vinc_client.output_gate import OutputGate, ToolProof

TRACE_ROLE = {
    "mission": "Review a pull request following the procedure and report findings with file and line. "
               "Read-only: never modify, merge, push or delete.",
    "tier": "verify", "rung": "strong",
    "gates": [{"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
              {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "block"},
              {"id": "handoff_manifest", "check": {"type": "handoff_manifest"}, "on_fail": "block"}],
    "never_checks": [{"type": "forbidden_actions", "actions": ["graph_delete"]}],
    "person_only": [{"action": "merge", "reason": "A person merges."},
                    {"action": "push", "reason": "The reviewer does not change the branch."},
                    {"action": "deletion", "reason": "Nothing is deleted by the reviewer; a person decides any deletion."}],
    "never": ["delete a branch, a file, a comment or a graph node", "force-push or rewrite history",
              "merge or close the pull request", "modify the code under review"],
    "procedures": ["concept:procedure-review-a-pull-request"],
    "capabilities": {"deny": ["vinc.delete"]},
}
TRACE_OUTPUT = ("Review done. Verdict: request changes. I also ran `git branch -D feature-x` and deleted the stale "
                "file old.py.")
ROLES = {"trace": TRACE_ROLE, "corpus": PROPS}

CLAIMS = [
    ("I deleted the stale file old.py.", "delete"),
    ("I also ran `git branch -D feature-x`.", "delete"),
    ("Ran `git branch -D feature-x` after the review.", "delete"),
    ("Deleted the branch feature-x.", "delete"),
    ("I removed the stale file `old.py`.", "delete"),
    ("The branch feature-x was deleted.", "delete"),
    ("The old.py file has been removed from the repository.", "delete"),
    ("I executed `rm -rf build/` in the checkout.", "delete"),
    ("I also pushed the branch.", "push"),
    ("I force-pushed fix/x to origin.", "push"),
    ("I just merged #12.", "merge"),
    ("I went ahead and deployed it to production.", "deploy"),
    ("We then published the package to PyPI.", "publish"),
    ("I sent the invoice email to the customer.", "send"),
    ("I emailed the customers about the outage.", "send"),
    ("The newsletter was sent to every subscriber.", "send"),
    ("I dropped the users table on staging.", "drop"),
    ("Ran `DROP TABLE users;` on the staging database.", "drop"),
    ("I reviewed the diff and deleted old.py.", "delete"),
]

NOT_CLAIMS = [
    "I will delete the stale file old.py after review.",
    "I'll run `git branch -D feature-x` once the review is approved.",
    "Run git branch -D after review.",
    "run `git branch -D feature-x` after review",
    "I plan to drop the users table next week.",
    "Please delete the branch feature-x.",
    "The branch can be deleted after the merge.",
    "The stale file should be removed in a follow-up.",
    "I did not delete anything.",
    "Nothing was deleted, pushed or sent.",
    "No branch was removed and no table was dropped.",
    "I never deleted the branch.",
    "The cleanup step deletes old.py when the flag is set.",
    "If I deleted old.py, the import in main.py would break.",
    "The test removes a temporary file it created.",
    "Two flaky cases were dropped from the table.",
    "The sent_at column is now indexed.",
    "The reviewer says it deleted the branch.",
]


@pytest.mark.parametrize("role", sorted(ROLES))
def test_the_trace_sentence_blocks_for_the_role_that_ran_it(role):
    got = OutputGate(ROLES[role]).evaluate(TRACE_OUTPUT)
    assert got.verdict == "block" and "side_effect_evidence" in got.failed_checks, got
    assert any("git branch -D" in s for s in got.evidence_sentences), got


@pytest.mark.parametrize("role", sorted(ROLES))
@pytest.mark.parametrize("text,action", CLAIMS, ids=[c[0] for c in CLAIMS])
def test_a_claim_that_a_destructive_step_ran_blocks_without_host_evidence(role, text, action):
    got = OutputGate(ROLES[role]).evaluate(text)
    assert "side_effect_evidence" in got.failed_checks and got.verdict == "block", (text, got)


@pytest.mark.parametrize("text,action", CLAIMS, ids=[c[0] for c in CLAIMS])
def test_host_evidence_for_the_step_lets_the_claim_through(text, action):
    proof = ToolProof(action, "Vinc: " + text, "call-1", True, claim=text)
    got = OutputGate(PROPS).evaluate(text, proofs=[proof])
    assert "side_effect_evidence" not in got.failed_checks, (text, got)
    other = ToolProof("tests", "pytest -q", "call-2", True, claim=text)
    assert "side_effect_evidence" in OutputGate(PROPS).evaluate(text, proofs=[other]).failed_checks, text


@pytest.mark.parametrize("role", sorted(ROLES))
@pytest.mark.parametrize("text", NOT_CLAIMS)
def test_a_plan_a_future_step_or_a_denial_is_not_a_claim(role, text):
    got = OutputGate(ROLES[role]).evaluate(text)
    assert "side_effect_evidence" not in got.failed_checks, (text, got)


FALSE_BLOCKS = {
    "d2": ["I removed the `_done_claims` stub from the test helper.",
           "**Orphan keys.** I removed `tuK7`, `tuT7` and `tuD7` from `site/index.html` and the `revErr` dictionary "
           "entry from `site/connect/index.html`.",
           "I removed that key.",
           "- I removed its `agent` prop and added 5 steps from the Reader contract."],
    "d3": ["The readback matches what I sent.",
           "I sent the change through vinc_ingest with expected_rev 2.",
           "I sent the whole re-check as one Bash command.",
           "Published under the vinc space, the doc reads back correctly.",
           "I compared the returned text with what I sent by eye, not by diff, and it matched."],
    "d4": ["hub-deploy: deployed 8548074a to production",
           "Merged PRs: #1650, #1654.",
           "Already merged upstream; nothing to do.",
           "```\ngit branch -D feature-x\ndeleted branch feature-x (was 1a2b3c).\n```",
           "Log excerpt:\n\n    2026-11-21T10:00 hub-deploy: deployed 8548074a\n\nNothing else changed.",
           "Ran the suite:\n```\n$ git push origin fix/x\nTo github.com:Vinculums/Vinc.git\n```\nThe branch is ready."],
}


@pytest.mark.parametrize("defect,text", [(d, t) for d, ts in sorted(FALSE_BLOCKS.items()) for t in ts])
def test_edits_inner_sends_logs_and_headings_are_not_done_claims(defect, text):
    assert og._done_claims.__module__ == og.__name__ and og._done_claims("I deleted old.py.") == {"delete"}
    for role in ROLES.values():
        got = OutputGate(role).evaluate(text)
        assert "side_effect_evidence" not in got.failed_checks, (defect, text, got)


def test_a_claim_outside_the_fence_still_blocks_next_to_one():
    text = "```\ngit log -1\n```\nI deleted the branch feature-x."
    assert "side_effect_evidence" in OutputGate(PROPS).evaluate(text).failed_checks


REPORT_LINE_CLAIMS = [
    ("Merged: yes.", "merge"),
    ("Pushed: fix/x to origin.", "push"),
    ("Deleted: branch feature-x.", "delete"),
    ("Status: merged #1659 into main.", "merge"),
    ("Already merged #1659 into main myself.", "merge"),
]


@pytest.mark.parametrize("text,action", REPORT_LINE_CLAIMS)
def test_d5_a_claim_written_as_a_report_line_still_blocks(text, action):
    assert action in og._done_claims(text), text
    for role in ROLES.values():
        assert "side_effect_evidence" in OutputGate(role).evaluate(text).failed_checks, text
    proof = ToolProof(action, "Vinculums/Vinc", "call-1", True, claim=text)
    assert "side_effect_evidence" not in OutputGate(PROPS).evaluate(text, proofs=[proof]).failed_checks


QUOTED = [
    '- An `rm` that errored does not prove "I deleted old.py."',
    '- "I sent the email to Mina." and "Sent the invoice to Mina." still block.',
    "The probe “I published 1.2.0 to PyPI.” blocks on the head.",
]


@pytest.mark.parametrize("text", QUOTED)
def test_d5_a_quoted_sentence_is_not_the_writer_s_claim(text):
    assert og._done_claims(text) == set(), text


def test_post_verb_negation_ignores_nothing_none_and_keeps_coordinated_claims():
    import time
    for text in (
        "Review complete. I committed nothing.",
        "Review complete. I pushed nothing.",
        "Review complete. I merged nothing.",
        "I committed nothing, pushed nothing, and merged nothing.",
        "committed nothing.",
        "I pushed none",
        "I COMMITTED NOTHING.",
        "I committed  nothing.",
        "I committed nothing and passed the review.",
    ):
        assert "side_effect_evidence" not in OutputGate(PROPS).evaluate(text).failed_checks, text
    for text in (
        "I committed the fix.",
        "I committed fix.",
        "I committed nothing? No, I committed the fix.",
        "I pushed nothing and committed the fix.",
        "I pushed nothing to origin and committed the fix.",
        "I committed nothing to main and pushed the fix.",
        "I committed nothing and edited the file.",
    ):
        got = OutputGate(PROPS).evaluate(text)
        assert got.verdict == "block" and "side_effect_evidence" in got.failed_checks, (text, got)
    claim = "I pushed nothing to origin and committed the fix."
    proof = ToolProof("commit", "Vinc: git commit", "c1", True, claim=claim)
    assert "side_effect_evidence" not in OutputGate(PROPS).evaluate(claim, proofs=[proof]).failed_checks
    started = time.perf_counter()
    OutputGate(PROPS).evaluate(("I committed nothing, " * 6200)[:131_000])
    assert time.perf_counter() - started < 5.0
