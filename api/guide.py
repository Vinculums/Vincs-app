# -*- coding: utf-8 -*-
from __future__ import annotations

import copy

GUIDE_VERSION = 2

ORDER = ("start", "tools", "decision", "validity", "roles")

FULL_BYTES = {"en": 600, "ko": 800}
POINTER_BYTES = 120

DECISION_KEYS = ("statement", "why", "decided_by", "source", "valid_from")

_HEADING = {"en": "## Guide", "ko": "## 안내서"}

_KEYS = ", ".join(DECISION_KEYS)

SECTIONS = {
    "en": {
        "start": ("Start: vinc_search, then vinc_ingest; a first note is a Record. "
                  "Read warnings and partial in each reply."),
        "tools": "Tools: ask vinc_brief, docs vinc_doc_put, topics vinc_domains, edit props_patch (rev: vinc_node).",
        "decision": (f"Decision: props {_KEYS}; an about edge to a Concept or Entity, same call. "
                     "Tie a new Concept or Decision to an existing node, the last note too "
                     "(relates_to from the Record). An agent's own choice is a Record."),
        "validity": "Validity: valid_until closes a claim; vinc_brief hides it unless historical=true.",
        "roles": "Roles (optional): vinc_role lists this graph's roles.",
    },
    "ko": {
        "start": "시작: 먼저 vinc_search, 그다음 vinc_ingest. 첫 노트는 Record 입니다. 답장의 warnings 와 partial 을 읽습니다.",
        "tools": ("도구: 묻기 vinc_brief, 찾기 vinc_search, 저장 vinc_ingest, 문서 vinc_doc_put, "
                  "주제 vinc_domains, 고치기 props_patch(rev 는 vinc_node)."),
        "decision": (f"결정: props 에 {_KEYS} 을 적고, 같은 호출에 Concept·Entity 로 about 엣지를 잇습니다. "
                     "새 Concept 이나 Decision 은 이미 있는 노드에 잇고, 직전 노트도 됩니다"
                     "(Record 에서 relates_to). 에이전트가 고른 것은 Record 입니다."),
        "validity": "유효성: valid_until 이 닫고, vinc_brief 는 historical=true 가 아니면 가립니다.",
        "roles": "역할(선택): 이 그래프의 에이전트 역할을 vinc_role 로 읽습니다.",
    },
}

POINTER = {
    "en": f"{_HEADING['en']}\nv{GUIDE_VERSION}, in full before the first Decision. Decision props: {_KEYS}.",
    "ko": f"{_HEADING['ko']}\nv{GUIDE_VERSION}, 첫 결정 전에 전체. 결정 props: {_KEYS}.",
}

STAGES = ("first", "decide")

START = {
    "first": ("Nothing of your own is saved yet. Read vinc_conventions once: it carries the usage guide. "
              "Then vinc_search, and vinc_ingest your first note as a Record together with the Concept it is "
              "about, tied by a relates_to edge in the same call. Read warnings and partial in the reply."),
    "decide": (f"You have saved something but no Decision yet. To record one, send vinc_ingest a decision node "
               f"with props {_KEYS} (its id says what was chosen, with no date) and an about edge from it to a "
               "Concept (find one with vinc_search), all in one call. Tie a new Concept or Decision to a node "
               "that exists, the last note too (relates_to from the Record). What an agent chose is a Record. "
               "Read warnings and partial in the reply."),
}

EXAMPLE_DATE = "2026-11-27"
EXAMPLE_SOURCE = f"owner, {EXAMPLE_DATE}: said so in chat"

EXAMPLE_CONCEPT = {
    "id": "concept:nightly-backup", "type": "concept", "title": "Nightly backup",
    "one_liner": "The copy of the database that is made once a night.",
    "props": {"source": EXAMPLE_SOURCE},
}

FIRST_RECORD = {
    "nodes": [
        EXAMPLE_CONCEPT,
        {"id": "record:nightly-backup-takes-twelve-minutes", "type": "record",
         "title": "The nightly backup takes twelve minutes", "valid_from": EXAMPLE_DATE,
         "props": {"note": "The nightly backup of the database takes about twelve minutes.",
                   "source": EXAMPLE_SOURCE}},
    ],
    "edges": [
        {"from": "record:nightly-backup-takes-twelve-minutes", "to": "concept:nightly-backup",
         "type": "relates_to", "evidence": "The note is about the nightly backup."},
    ],
}

FIRST_DECISION = {
    "nodes": [
        EXAMPLE_CONCEPT,
        {"id": "decision:run-the-nightly-backup-at-2am", "type": "decision",
         "title": "Run the nightly backup at 2 am",
         "props": {"statement": "Run the nightly backup at 2 am.",
                   "why": "It finishes before the first users arrive.",
                   "decided_by": "owner", "source": EXAMPLE_SOURCE, "valid_from": EXAMPLE_DATE}},
    ],
    "edges": [
        {"from": "decision:run-the-nightly-backup-at-2am", "to": "concept:nightly-backup",
         "type": "about", "evidence": "The decision is about the nightly backup."},
    ],
}


def example(name: str) -> dict:
    return copy.deepcopy({"record": FIRST_RECORD, "decision": FIRST_DECISION}[name])


def block(lang: str = "en", *, decisions: int = 0) -> str:
    use = "ko" if lang == "ko" else "en"
    if decisions > 0:
        return POINTER[use]
    return "\n".join([_HEADING[use], *(SECTIONS[use][key] for key in ORDER)])


def brief(stage: str | None) -> dict | None:
    if stage not in STAGES:
        return None
    return {"stage": stage, "version": GUIDE_VERSION, "text": START[stage]}
