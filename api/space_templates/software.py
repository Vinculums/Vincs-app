from __future__ import annotations

TEMPLATE = {
    "id": "software",
    "draft": False,
    "label": {"en": "Software development", "ko": "소프트웨어 개발"},
    "line": {
        "en": "Product, code, infrastructure and the rules a team keeps. Adds four topics and the code claim procedure.",
        "ko": "제품, 코드, 인프라와 팀의 규칙을 담습니다. 토픽 넷과 코드 주장 절차를 더합니다.",
    },
    "topics": [
        {"name": "product", "en": "what users get", "ko": "제품"},
        {"name": "engineering", "en": "code", "ko": "코드"},
        {"name": "platform", "en": "infrastructure", "ko": "인프라"},
        {"name": "governance", "en": "rules", "ko": "규칙"},
    ],
    "section": {
        "en": {"title": "Code claims", "lines": [
            "A claim about code follows concept:procedure-record-a-code-claim."]},
        "ko": {"title": "코드 주장", "lines": ["concept:procedure-record-a-code-claim 을 따릅니다."]},
    },
    "profiles": [],
    "procedure": {
        "nodes": [{
            "id": "concept:procedure-record-a-code-claim", "type": "concept", "title": "Record a code claim",
            "domain": "agent", "tags": ["procedure"],
            "one_liner": "Write a claim about code with the path it is about and the day and commit it was "
                         "looked at, so a check can find it.",
            "props": {
                "kind": "procedure", "agent": "concept:agent-curator",
                "description": "Write a claim about code with the path it is about and the day and commit it was "
                               "looked at, so a check can find it.",
                "steps": [
                    "Source files carry no node ids; the link runs from the graph to the code.",
                    "A Concept or Decision about code keeps props.code_ref as repo:path or repo:path#symbol.",
                    "A Record or Decision about code carries props.subject_path as repo:path: an exact file, or a "
                    "directory prefix ending in /, not a glob.",
                    "A commit or pull request that follows a Decision names the Decision id in its message.",
                    "When files move, move code_ref and subject_path with them.",
                    "measured_at is the day the code or the system was actually looked at.",
                    "measured_ref is the commit, branch or run looked at, one per record.",
                    "reviewed_at is set only after the record was checked again against the code.",
                    "An inferred date is marked inferred in props.reconciliation_note.",
                    "Keep nodes lean: long text goes to a document, props hold what judging needs.",
                ],
            },
        }],
        "edges": [{"from": "concept:procedure-record-a-code-claim", "to": "concept:agent-curator",
                   "type": "relates_to", "evidence": "Procedure of the agent: read by address when the task needs it."}],
    },
    "job": {
        "en": "Document ids look like product.<slug>.",
        "ko": "문서 id 는 product.<slug> 꼴입니다.",
    },
}
