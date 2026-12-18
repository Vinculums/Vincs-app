from __future__ import annotations

TEMPLATE = {
    "id": "marketing",
    "draft": False,
    "label": {"en": "Marketing and operations", "ko": "마케팅·운영"},
    "line": {
        "en": "Campaigns, channels and day to day operations. Adds the marketing and operations topics.",
        "ko": "캠페인, 채널, 일상 운영을 담습니다. marketing·operations 토픽을 더합니다.",
    },
    "topics": [
        {"name": "marketing", "en": "campaigns and channels", "ko": "캠페인과 채널"},
        {"name": "operations", "en": "day to day operations", "ko": "운영"},
    ],
    "section": {
        "en": {"title": "Evidence", "lines": ["A Record is dated the day its evidence was collected."]},
        "ko": {"title": "근거", "lines": ["Record 날짜는 근거를 모은 날입니다."]},
    },
    "profiles": [{
        "id": "concept:profile-marketing", "type": "concept", "title": "Profile: marketing topics",
        "domain": "governance/profiles", "tags": ["profile"],
        "one_liner": "Write-time rules for nodes filed under marketing: the date a node carries is the day the "
                     "owner decided (for a Record, the day its evidence was collected), and document ids follow "
                     "marketing.<slug>.",
        "props": {"applies_to": "marketing", "doc_pattern": "marketing.<slug>",
                  "time_basis": "the day the owner decided, or for a Record the day its evidence was collected, "
                                "not the source's publication date and not a campaign start",
                  "lint": {}},
    }],
    "procedure": None,
    "job": {
        "en": "Document ids are marketing.<slug> or operations.<slug>.",
        "ko": "문서 id 는 marketing.<slug>, operations.<slug> 입니다.",
    },
}
