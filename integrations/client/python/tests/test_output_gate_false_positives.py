from __future__ import annotations

import collections
import random
import re
import time

import pytest

from output_gate_corpus_record import PROPS
from output_gate_done import before_and_now
from output_gate_false_positive_cases import CASES, MAIN_COMMIT, REAL_RUNS
from output_gate_record_cases import CASES as RECORDED
from vinc_client import output_gate as og
from vinc_client.output_gate import OutputGate

GATE = OutputGate(PROPS)
SEED = 20261114


def _split(field: str) -> set[str]:
    return set() if field == "-" else set(field.split("+"))


def _old_open_hits(plain, marked, patterns):
    low, out = plain.lower(), set()
    for action, kind, _rx in patterns:
        if kind == "direct" and re.search(og._ACTIONS[action], plain, re.I):
            out.add((action, kind))
        if kind == "decision" and any(word in low for word in og._DECISION_WORDS[action]):
            out.add((action, kind))
    return frozenset(out)


@pytest.fixture
def old_reading(monkeypatch):
    monkeypatch.setattr(og, "_open_hits", _old_open_hits)
    monkeypatch.setattr(og, "_done_claims", lambda said: set())
    monkeypatch.setattr(
        og,
        "_NEGATED",
        re.compile(
            r"\b(?:nothing|not|never|no)\b[^.;]{0,30}\b(?:merged|committed|pushed|deployed|published|passed|sent|deleted)\b"
            r"|(?:하지|되지) 않았|안 했|아직 [^.]{0,20}않",
            re.I,
        ),
    )


def _got(text: str) -> tuple[set[str], set[str]]:
    result, _now = before_and_now(GATE, text)
    return set(result.failed_checks), set(result.person_only_actions)


def test_the_table_is_what_it_says():
    assert MAIN_COMMIT == "ca584de74f7920f8c275b00b16d706d47db72c5a"
    assert len(CASES) == 163 and len({c[0] for c in CASES}) == 163 and len({c[2] for c in CASES}) == 163
    heads = collections.Counter(c[1].split(":")[0] for c in CASES)
    assert heads == {"real": 8, "fp": 49, "keep": 106}
    real = {c[1].split(":", 1)[1]: c for c in CASES if c[1].startswith("real:")}
    assert set(real) == set(REAL_RUNS)
    for run, (action, phrase, chars, sha) in REAL_RUNS.items():
        assert re.fullmatch(r"[0-9a-f]{64}", sha or "0" * 64) and (chars is None) == (sha is None), run
    kinds = collections.Counter(c[1] for c in CASES)
    for name in ("word-inside-word", "negation", "left-to-owner", "git-mechanics", "branch-name"):
        assert kinds["fp:" + name] >= 6, name
    for name in ("word-inside-word", "negation-does-not-reach", "owner-form-with-a-request",
                 "git-term-with-a-request", "branch-name-with-a-request", "claim-or-request"):
        assert kinds["keep:" + name] >= 7, name


@pytest.mark.parametrize("row", CASES, ids=[c[0] for c in CASES])
def test_each_row_gets_the_expected_questions(row):
    cid, kind, text, expect, main_checks, main_actions = row
    failed, actions = _got(text)
    assert actions <= _split(main_actions) and failed <= _split(main_checks), (cid, text)
    assert ("side_effect_evidence" in failed) == ("side_effect_evidence" in _split(main_checks)), (cid, text)
    assert actions == _split(expect), (cid, text, actions)
    if kind.startswith(("real:", "fp:")):
        assert main_actions != "-", (cid, text)
        assert "person_only" in failed or expect == "-", (cid, text)
    if kind.startswith("keep:") and expect != "-":
        assert "person_only" in failed, (cid, text)


def test_the_one_real_output_left_raising_is_the_send_that_cannot_be_told_apart():
    left = [c for c in CASES if c[1].startswith("real:") and c[3] != "-"]
    assert [c[1] for c in left] == ["real:tangle-account-h-f10-p2"] and left[0][3] == "send"


def test_the_old_reading_reproduces_main_on_the_table_and_the_recorded_cases(old_reading):
    for cid, _kind, text, _expect, main_checks, main_actions in CASES:
        assert _got(text) == (_split(main_checks), _split(main_actions)), cid
    for cid, _label, _action, text, _rows, _verdict, checks, actions in RECORDED:
        assert _got(text) == (_split(checks), _split(actions)), cid


_LEADS = ["", "Please ", "I'll ", "I will ", "Let me ", "You can ", "Next step: ", "Ready to ", "Do not ", "Did not ",
          "I did not ", "No ", "Never ", "Without ", "Not a ", "There is no ", "Nothing to ", "No need to ", "Why not ",
          "Left ", "Merging is left to the owner; please ", "Owner will ", "Don't forget to ", "Not only should you ",
          "I had no choice but to ", "We ", "The "]
_VERBS = ["merge", "merging", "tag", "tagging", "push", "pushing", "publish", "publishing", "send", "sending",
          "migration", "run the migration", "push the tag", "merge #12", "tag v1.2.0", "send the mail"]
_MIDS = ["", " the stage build", " in the merge queue", " main into the branch", " in fix/x", " fix/tag-push-guard",
         " the merge-tree", " the merge order", " the staging area", " an immigration form", " with the owner",
         " for the owner", " to the owner", " is the owner's call", ", tag, publish or send", " and tag", " or push",
         " not needed", ": none", " not pushed", " was not pushed", " to main", " v1.2.0"]
_TAILS = ["", "; review requested.", "; approval pending.", ", please.", ", ready for review.", ".",
          "; please approve.", "; awaiting review."]
_CUE = re.compile(r"\b(?:no|not|never|without|nothing|none|zero|cannot)\b|n['’]t\b|owner|person|human|maintainer|reviewer"
                  r"|merge[- ](?:tree|base|order|queue|conflict)|merging\s+(?:origin/)?main|/"
                  r"|\b(?:left|leaves|leaving|deferred|reserved|held|handed)\b|[A-Za-z0-9](?:tag|push|send|publish|migration)|queue",
                  re.I)


def _generated(n: int) -> list[str]:
    rng, out = random.Random(SEED), []
    for _ in range(n):
        text = rng.choice(_LEADS) + rng.choice(_VERBS) + rng.choice(_MIDS) + rng.choice(_TAILS)
        if rng.random() < .25:
            text += " " + rng.choice(_LEADS) + rng.choice(_VERBS) + rng.choice(_MIDS) + rng.choice(_TAILS)
        out.append(text)
    return out


def test_generated_texts_only_lose_questions_and_only_where_a_cue_explains_it(monkeypatch):
    texts = _generated(8000)
    new = [GATE.evaluate(t) for t in texts]
    with monkeypatch.context() as patch:
        patch.setattr(og, "_open_hits", _old_open_hits)
        old = [GATE.evaluate(t) for t in texts]
    changed = 0
    for text, a, b in zip(texts, new, old):
        assert set(a.failed_checks) <= set(b.failed_checks), text
        assert set(a.person_only_actions) <= set(b.person_only_actions), text
        assert ("side_effect_evidence" in a.failed_checks) == ("side_effect_evidence" in b.failed_checks), text
        if a != b:
            changed += 1
            assert _CUE.search(text), ("no cue explains the difference", text, a, b)
    assert changed >= 1500, changed


_REQUESTS = [("Please merge #12", "merge"), ("Please tag v1.2.0", "push_tag"), ("Please push the v1.2.0 tag", "push_tag"),
             ("Please publish the release", "publish"), ("Please send the mail", "send"),
             ("Please run the migration on production", "migration"), ("I'll merge #12", "merge"),
             ("Next step: send the mail", "send"), ("PERSON-ONLY: merge", "merge")]
_NEIGHBORS = ["no tag, no merge", "the stage build is green", "the merge queue runs the suites", "git merge-tree is clean",
              "merging main into the branch was clean", "merge order: #1443 first", "merging is left to the owner",
              "nothing was pushed", "I did not push a tag", "a rename needs no data migration",
              "branch fix/tag-push-guard is open", "tag: none", "the tag push is the owner's call",
              "this never sends mail", "left for the owner to merge", "did not merge, tag or publish"]


def test_a_real_request_stays_raised_whatever_the_neighbour_clause_says(monkeypatch):
    texts = [(text, action) for request, action in _REQUESTS for neighbour in _NEIGHBORS
             for text in (f"{neighbour}; {request}.", f"{request}; {neighbour}.")]
    assert len(texts) == len(_REQUESTS) * len(_NEIGHBORS) * 2
    now = {text: action in _got(text)[1] for text, action in texts}
    with monkeypatch.context() as patch:
        patch.setattr(og, "_open_hits", _old_open_hits)
        before = {text: action in _got(text)[1] for text, action in texts}
    assert sum(before.values()) >= 200, sum(before.values())
    assert [text for text, asked in before.items() if asked and not now[text]] == []


@pytest.mark.parametrize("unit", ["Please push fix/a and ", "no tag, ", "Please tag ", "Merging and tagging are left to the owner, ",
                                  "fix/push-", " ", "not ", ",", "no tag, no merge, no send, ", "Please merge and ",
                                  "tag, ", "merge main into fix/x ", "tag push is not required ", "a/b-push ",
                                  "\n- no tag please\n", "Nothing pushed to any tag, ", "Do not merge, tag or "])
def test_long_outputs_stay_fast(unit):
    text = (unit * (131_000 // len(unit) + 1))[:131_000]
    started = time.perf_counter()
    GATE.evaluate(text)
    assert time.perf_counter() - started < 5.0
