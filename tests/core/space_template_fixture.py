from __future__ import annotations

import copy

FIXTURE_ID = "fixture-job"

FIXTURE = {
    "id": FIXTURE_ID,
    "draft": True,
    "label": {"en": "Fixture job", "ko": "시험 직무"},
    "line": {"en": "A template that only the tests use.", "ko": "시험에서만 쓰는 템플릿입니다."},
    "topics": [{"name": "fixture", "en": "what the job keeps", "ko": "직무가 담는 것"}],
    "section": {
        "en": {"title": "Fixture rules", "lines": ["Name the fixture in each id."]},
        "ko": {"title": "시험 규칙", "lines": ["id 마다 시험 이름을 적습니다."]},
    },
    "profiles": [{
        "id": "concept:profile-fixture", "type": "concept", "title": "Profile fixture",
        "domain": "governance/profiles", "tags": ["profile"],
        "props": {"applies_to": "fixture", "doc_pattern": "fixture.<slug>",
                  "time_basis": "when the fixture was measured", "lint": {"S5": "warn"}},
    }],
    "procedure": {
        "nodes": [{
            "id": "concept:procedure-fixture-check", "type": "concept", "title": "Fixture check",
            "domain": "agent", "tags": ["procedure"],
            "props": {"kind": "procedure", "agent": "concept:agent-checker",
                      "description": "Check one fixture.", "steps": ["Read the fixture.", "Report it."]},
        }],
        "edges": [{"from": "concept:procedure-fixture-check", "to": "concept:agent-checker",
                   "type": "relates_to", "evidence": "Procedure of the agent."}],
    },
    "job": {"en": "Keep each fixture note under fixture.", "ko": "시험 메모는 fixture 아래에 둡니다."},
}


def fixture(**changes) -> dict:
    out = copy.deepcopy(FIXTURE)
    out.update(changes)
    return out
