from __future__ import annotations

TEMPLATE = {
    "id": "research",
    "draft": False,
    "label": {"en": "Research", "ko": "연구"},
    "line": {
        "en": "Measurements, sources and findings. Adds the research topic and its profile.",
        "ko": "측정, 출처, 발견을 담습니다. research 토픽과 그 프로파일을 더합니다.",
    },
    "topics": [{"name": "research", "en": "measurements and findings", "ko": "측정과 발견"}],
    "section": {
        "en": {"title": "Findings", "lines": ["A finding is a Record dated the day it was measured."]},
        "ko": {"title": "발견", "lines": ["발견은 측정한 날짜의 Record 입니다."]},
    },
    "profiles": [{
        "id": "concept:profile-research", "type": "concept", "title": "Profile: research topics",
        "domain": "governance/profiles", "tags": ["profile"],
        "one_liner": "Write-time rules for nodes filed under research: the date a node carries is the day the "
                     "measurement was made (for a Decision, the day the owner decided), and document ids follow "
                     "research.<slug>.",
        "props": {"applies_to": "research", "doc_pattern": "research.<slug>",
                  "time_basis": "the day the measurement was made (props.measured_at), or for a Decision the day "
                                "the owner decided",
                  "lint": {}},
    }],
    "procedure": None,
    "job": {
        "en": "Document ids are research.<slug>.",
        "ko": "문서 id 는 research.<slug> 입니다.",
    },
}
