from __future__ import annotations

TEMPLATE = {
    "id": "planning",
    "draft": False,
    "label": {"en": "Planning and design", "ko": "기획·디자인"},
    "line": {
        "en": "Plans, their reviews and design decisions. Adds the planning and design topics and a plan review.",
        "ko": "계획과 그 검토, 디자인 결정을 담습니다. planning·design 토픽과 계획 검토 절차를 더합니다.",
    },
    "topics": [
        {"name": "planning", "en": "plans and reviews", "ko": "계획과 검토"},
        {"name": "design", "en": "design work", "ko": "디자인"},
    ],
    "section": {
        "en": {"title": "Plans", "lines": ["An approval is a Decision about the plan (concept:procedure-review-a-plan)."]},
        "ko": {"title": "계획", "lines": ["승인은 계획에 about 인 Decision(concept:procedure-review-a-plan)."]},
    },
    "profiles": [
        {"id": "concept:profile-planning", "type": "concept", "title": "Profile: planning topics",
         "domain": "governance/profiles", "tags": ["profile"],
         "one_liner": "Write-time rules for nodes filed under planning; no rule is on until planning data is measured.",
         "props": {"applies_to": "planning", "lint": {}}},
        {"id": "concept:profile-design", "type": "concept", "title": "Profile: design topics",
         "domain": "governance/profiles", "tags": ["profile"],
         "one_liner": "Write-time rules for nodes filed under design: the date is the day the owner decided, "
                      "document ids follow design.<slug>.",
         "props": {"applies_to": "design", "doc_pattern": "design.<slug>",
                   "time_basis": "the day the owner decided, or for a Record the day the design was reviewed",
                   "lint": {}}},
    ],
    "procedure": {
        "nodes": [{
            "id": "concept:procedure-review-a-plan", "type": "concept", "title": "Review a plan",
            "domain": "agent", "tags": ["procedure"],
            "one_liner": "Check a plan against its goals and record who approved it before work starts.",
            "props": {
                "kind": "procedure", "agent": "concept:agent-checker",
                "description": "Check a plan against its goals and record who approved it before work starts.",
                "steps": [
                    "Read the plan and the goals it names.",
                    "List each goal the plan does not cover, with the line that shows it.",
                    "Find the Decision that approves the plan: decided_by is a person, about points at the plan.",
                    "With no such Decision, report the plan as not approved and stop.",
                    "Report what you checked as a Record about the plan.",
                ],
                "gates": [{"id": "plan_approved", "check": {"type": "approval_recorded", "step": "plan_review"},
                           "on_fail": "block"}],
            },
        }],
        "edges": [{"from": "concept:procedure-review-a-plan", "to": "concept:agent-checker",
                   "type": "relates_to", "evidence": "Procedure of the agent: read by address when the task needs it."}],
    },
    "job": {
        "en": "Document ids are planning.<slug> or design.<slug>.",
        "ko": "문서 id 는 planning.<slug>, design.<slug> 입니다.",
    },
}
