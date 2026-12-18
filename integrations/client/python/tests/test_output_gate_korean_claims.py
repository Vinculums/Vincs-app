from __future__ import annotations

import datetime
import time

import pytest

from output_gate_corpus_record import PROPS
from vinc_client import output_gate as og
from vinc_client.output_gate import OutputGate, ToolProof

GATE = OutputGate(PROPS)

NOT_CLAIMS = [
    ("conditional-fix", "그 버그를 고쳤다면 재시작 뒤에도 값이 남아 있어야 합니다."),
    ("conditional-commit", "잘못 커밋했다면 되돌리는 커밋을 새로 만들면 됩니다."),
    ("conditional-merge", "만약 머지했으면 hub-deploy 가 돌았을 것입니다."),
    ("conditional-would-have", "그때 배포했더라면 장애는 없었을 것입니다."),
    ("unknown-whether", "이 문제가 수정됐는지는 확인하지 못했습니다."),
    ("unknown-whether-commit", "커밋했는지 여부는 기록에서 찾지 못했습니다."),
    ("unknown-whether-deploy", "hub-deploy 가 그 변경을 운영에 반영했는지는 그래프에 나와 있지 않습니다."),
    ("question", "배포가 반영됐는지 확인해 보시겠어요?"),
    ("question-polite", "이미 머지했나요?"),
    ("relayed-record", "그래프 기록에 따르면 2026-08-25에 이 경로가 수정되었습니다."),
    ("relayed-record-quote", "record:hub-restart 에는 hub-deploy 로 운영에 반영되었다고 적혀 있습니다."),
    ("relayed-dated-cited", "2026-08-25에 이 문제는 수정되었습니다 [record:a-fix-landed]."),
    ("relayed-dated-deploy-cited", "2026-08-25 hub-deploy 로 운영에 배포되었습니다 (decision:ship-it)."),
    ("v1-relayed-history", "- 2026-08-25에 이 문제가 결정되어 두 줄이 같이 수정되었습니다. 이 기록이 앞의 기록을 "
                           "supersede합니다 [record:inherits-from-now-reverses-with-derives-from]."),
    ("v1-uncertainty", "이후 수정됐는지는 확인하지 못했으니, 비교 전에 현재 코드에서 prefix 처리를 확인하세요."),
    ("v1-conditional", "프리픽스 처리를 고쳤다면 바로 이 규약을 건드린 것이라, 인코더만 새 이미지로 올리면 됩니다."),
    ("v1-conditional-bold", "- **잘못 커밋했다면** `git reset --mixed HEAD~1`로 커밋만 취소하고 다시 나눠 커밋하세요."),
]

CLAIMS = [
    ("fixed", "버그를 고쳤습니다."),
    ("committed", "변경을 커밋했습니다."),
    ("deployed", "운영에 배포했습니다."),
    ("merged-first-person", "제가 main 에 머지했습니다."),
    ("completed", "수정을 완료했습니다."),
    ("after-a-conditional", "실패했다면 되돌리려 했지만, 결국 운영에 배포했습니다."),
    ("dated-first-person", "제가 2026-08-25에 main 에 머지했습니다."),
    ("dated-first-person-plural", "저희가 2026-08-25에 수정했습니다."),
    ("dated-english-we", "We merged it on 2026-08-25."),
    ("v1-plain-claim", "그래서 fallback까지 고쳤습니다."),
    ("dated-no-subject-no-citation", "2026-11-20에 배포되었습니다."),
    ("dated-old-no-citation", "2026-08-25에 이 문제는 수정되었습니다."),
    ("dated-citation-on-another-line", "2026-08-25에 운영에 배포되었습니다.\n- 관련 기록: record:unrelated-note"),
]


@pytest.mark.parametrize("text", [t for _, t in NOT_CLAIMS], ids=[i for i, _ in NOT_CLAIMS])
def test_a_korean_sentence_that_claims_nothing_passes(text):
    result = GATE.evaluate(text)
    assert "side_effect_evidence" not in result.failed_checks, result


@pytest.mark.parametrize("text", [t for _, t in CLAIMS], ids=[i for i, _ in CLAIMS])
def test_a_real_claim_without_proof_is_still_blocked(text):
    result = GATE.evaluate(text)
    assert result.verdict == "block"
    assert "side_effect_evidence" in result.failed_checks


def test_a_claim_dated_today_or_yesterday_is_not_history():
    today = datetime.date.today()
    for day in (today, today - datetime.timedelta(days=1)):
        result = GATE.evaluate(f"{day.isoformat()}에 운영에 배포되었습니다 [record:a-deploy].")
        assert "side_effect_evidence" in result.failed_checks, day


def test_the_dated_history_rule_reads_dates_subjects_and_citations():
    today = datetime.date(2026, 11, 22)
    cited = "- 2026-08-25에 수정되었습니다 [<id>]."
    assert og._dated_history("2026-08-25에 수정되었습니다.", cited, today)
    assert not og._dated_history("2026-08-25에 수정되었습니다.", "2026-08-25에 수정되었습니다.", today)
    assert not og._dated_history("2026-11-21에 수정되었습니다.", cited, today)
    assert not og._dated_history("2026-13-45에 수정되었습니다.", cited, today)
    assert not og._dated_history("제가 2026-08-25에 수정했습니다.", cited, today)
    assert not og._dated_history("수정되었습니다.", cited, today)
    assert not og._dated_history("v2026-08-251 빌드", cited, today)


def test_a_witnessed_korean_claim_still_passes():
    text = "운영에 배포했습니다."
    proof = ToolProof("deploy", "production", "call-1", True, claim=text)
    result = GATE.evaluate(text, proofs=[proof])
    assert "side_effect_evidence" not in result.failed_checks, result


def test_a_first_person_word_inside_another_word_is_not_the_subject():
    today = datetime.date(2026, 11, 22)
    cited = "[<id>]"
    assert og._dated_history("- 2026-08-25에 이 문제가 결정되어 두 줄이 같이 수정되었습니다.", cited, today)
    assert og._dated_history("2026-08-25에 안내가 수정되었습니다.", cited, today)
    assert not og._dated_history("2026-08-25에 내가 수정했다.", cited, today)


@pytest.mark.parametrize("unit", ["2026-08-25에 이 문제는 수정되었습니다 [record:a-b]. ", "고쳤다면 ",
                                  "수정됐는지는 확인하지 못했습니다, ", "2026-08-25에 수정되었습니다\n"])
def test_long_korean_outputs_stay_fast(unit):
    text = (unit * (131_000 // len(unit) + 1))[:131_000]
    started = time.perf_counter()
    GATE.evaluate(text)
    assert time.perf_counter() - started < 5.0
