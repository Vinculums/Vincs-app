# -*- coding: utf-8 -*-
from __future__ import annotations

import json

import hashlib
import threading
from collections import OrderedDict
import re

from store.querybase import (  # noqa: E402,F401  (재수출)
    LEGACY_CONVENTIONS_DOC_ID,
    _CONVENTIONS_PREFIX,
    _OWNER_TAG_RE,
    is_conventions_doc_id,
    is_conventions_chunk_id,
)

from . import guide, node_schema, space_templates
from .space_templates import provenance

SPEC_VERSION = 1

CONVENTIONS_ORIGIN = "vinc:conventions"


def conventions_doc_id(owner: str | None) -> str:
    if not owner:
        return LEGACY_CONVENTIONS_DOC_ID
    tag = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:16]
    return _CONVENTIONS_PREFIX + tag


HEADER_RE = re.compile(r"^<!--\s*vinc-graph-md:\s*(\d+)\b(.*)-->\s*$")
MARK_RE = re.compile(r"·\s*template:\s*([A-Za-z0-9_-]+)")
GEN_START_RE = re.compile(r"^<!--\s*vinc:generated start\b.*-->\s*$")
GEN_END_RE = re.compile(r"^<!--\s*vinc:generated end\s*-->\s*$")
HEADING_RE = re.compile(
    r"^##\s+(.*?)\s*(?:\[(core|vinc|schema-fixed|this graph decides|varies by topic|"
    r"스키마 고정|이 그래프가 정함|주제마다 다름)\])?\s*$")
TOOL_RE = re.compile(r"(?<![\w:/.])vinc_[a-z_]+\b(?!/|\.[a-z])")

WIRE_EDGES = ("relates_to", "prerequisite_of", "derives_from",
              "inherits_from", "connects_via", "about", "supersedes", "returns_to")

SECTIONS: tuple[tuple[str, tuple[str, str]], ...] = (
    ("what", ("What this is", "이 파일은 무엇인가")),
    ("who", ("Who writes", "누가 쓰는가")),
    ("read", ("Read before you write", "쓰기 전에 읽을 것")),
    ("ids", ("Ids", "id 짓는 법")),
    ("nodes", ("Node kinds", "노드 종류")),
    ("size", ("How big is one concept", "개념 하나의 크기")),
    ("relations", ("Relations", "관계")),
    ("writing", ("How a write behaves", "쓰기가 하는 일")),
    ("documents", ("Documents", "문서")),
    ("time", ("Time fields", "시간 필드")),
    ("validity", ("Validity", "유효구간")),
    ("provenance", ("Claim provenance", "주장의 출처")),
    ("roles", ("Roles", "역할")),
    ("topics", ("Topics", "주제")),
    ("domains", ("Domains in this graph", "이 그래프의 도메인")),
    ("vocab", ("Types in use", "사용 중인 타입")),
    ("donot", ("Do not", "하지 말 것")),
)
LEGACY_TITLES: dict[str, str] = {
    "Ratified vocabulary": "Types in use",
    "재가된 어휘": "사용 중인 타입",
}
OPTIONAL_SECTIONS = frozenset({"roles", "topics", "validity", "writing", "time", "provenance", "who", "ids"})

SCHEMA_KEYS = ("nodes", "relations", "writing", "documents", "time", "roles")


def _title(key: str, lang: str) -> str:
    en, ko = dict(SECTIONS)[key]
    return ko if lang == "ko" else en


_KIND_LINES = (
    ("concept", "Concept", "one reusable idea", "재사용되는 하나의 관념"),
    ("decision", "Decision", "what was chosen at a point in time, and why; tie it with about",
     "그때 무엇을 골랐고 왜인지. about 으로 대상에 잇는다"),
    ("record", "Record", "a note or a measurement", "메모나 측정"),
    ("episode", "Episode", "something that happened; give its date", "일어난 일. date 를 적는다"),
    ("bridge", "Bridge", "a junction between topics", "주제 사이의 매듭"),
)
_FIELD_ORDER = ("title", "domain", "tags", "one_liner", "summary", "date", "content_time",
                "valid_from", "valid_until", "props")
_REL_MEANING = (
    ("relates_to", "loose association, undirected", "느슨한 연관, 무방향"),
    ("prerequisite_of", "A comes before B", "A 가 B 보다 먼저"),
    ("derives_from", "A comes out of B", "A 가 B 에서 나왔다"),
    ("inherits_from", "A inherits from B", "A 가 B 를 상속한다"),
    ("connects_via", "a Bridge to what it joins", "Bridge 에서 그것이 잇는 대상으로"),
    ("about", "an Episode or Decision to what it is about", "Episode 나 Decision 에서 그 대상으로"),
    ("supersedes", "the new claim to the old one it replaces", "새 주장에서 그것이 대체한 옛 주장으로"),
    ("returns_to", "work handed back between two roles", "두 역할 사이에서 일을 되돌려 보냄"),
)
_EVIDENCE_REQUIRED = ("supersedes", "returns_to")


def _kept(label: str) -> list[str]:
    have = node_schema.KEPT_FIELDS.get(label, frozenset())
    return [f for f in _FIELD_ORDER if f in have]


def _evidence_edges() -> list[str]:
    from store.embedded_schema import EDGE_EVIDENCE_RELS
    back = {v: k for k, v in {**node_schema.CC_EDGES, **node_schema.EC_EDGES}.items()}
    back.update({node_schema.SUPERSEDES_REL: node_schema.SUPERSEDES_EDGE,
                 "ATTACHES_TO": "record edges", "TYPED": "typed edges"})
    return [back.get(r, r.lower()) for r in EDGE_EVIDENCE_RELS]


def _pairs() -> tuple[str, list[str]]:
    from . import fragment as _fr
    head, _sep, rest = _fr._ALLOWED_PAIRS_HINT.partition(": ")
    return head, [p.strip() for p in rest.split("; ") if p.strip()]


def schema_section(key: str, lang: str) -> list[str]:
    from . import fragment as _fr
    from . import role_contract as _rc
    from . import space_shape, type_contract
    ko = lang == "ko"
    tag = "[스키마 고정]" if ko else "[schema-fixed]"
    out = [f"## {_title(key, lang)} {tag}"]
    if key == "nodes":
        prefixes = ", ".join(f"{k}:" for k in node_schema.NODE_MAP)
        out.append(f"id 접두사가 테이블을 정한다({prefixes}). 접두사와 다른 type 은 건너뛴다(prefix_mismatch)."
                   if ko else
                   f"The id prefix picks the table ({prefixes}). A type that disagrees with it is skipped (prefix_mismatch).")
        for k, label, en, kr in _KIND_LINES:
            fields = ", ".join(_kept(label))
            out.append(f"- {label}: {kr}. 보존: {fields}." if ko else f"- {label}: {en}. Keeps {fields}.")
        ent = ", ".join(_kept(_fr._ENTITY_LABEL))
        out.append(f"- 그 밖의 type 은 Entity: {ent} 를 보존한다. 다른 Entity·Concept·Decision 과 임의의 관계 타입(TYPED, evidence·confidence·props 지원)으로 잇는다."
                   if ko else
                   f"- Any other type is an Entity: keeps {ent}, and links to other Entities, Concepts and Decisions with custom relation types (TYPED, with evidence, confidence and props).")
        tp, rp = type_contract.TYPE_PREFIX, type_contract.RELATION_PREFIX
        out.append(f"- {tp}* 타입과 {rp}* 관계는 처음 쓰일 때 바로 활성이 되고, 그 생성이 Record 로 남는다."
                   if ko else
                   f"- {tp}* and {rp}* are active from their first use, and their creation is recorded as a Record.")
        out.append("- Domain 은 주제 경로에서 저절로 생긴다. 노드로 쓰지 않는다."
                   if ko else "- Domain nodes are made from topic paths. Do not write them.")
        out.append("종류가 보존하지 않는 필드는 경고와 함께 버려진다. 제목 없는 Record·Episode 는 빈 제목, Entity 는 건너뜀."
                   if ko else
                   "A field a kind does not keep is dropped with a warning. A Record or Episode without a title stays blank; an Entity without one is skipped.")
        claim = ", ".join(_fr._CLAIM_PROPS)
        out.append(f"Record 의 예약 props: {claim}. subject_path 는 repo:path 로 쓴다."
                   if ko else
                   f"Reserved Record props: {claim}. Write subject_path as repo:path.")
    elif key == "relations":
        for name, en, kr in _REL_MEANING:
            out.append(f"- {name}: {kr}" if ko else f"- {name}: {en}")
        head, pairs = _pairs()
        out.append("허용되는 끝점 쌍(쓰기 경로가 그대로 강제한다. concept 과 decision 은 서로 바꿔 설 수 있다):"
                   if ko else f"Endpoint pairs the write path accepts {head.replace('allowed pairs ', '')}:")
        out.extend(f"  {p}" for p in pairs)
        req = (" · " if ko else " and ").join(_EVIDENCE_REQUIRED)
        stored = ", ".join(e for e in _evidence_edges() if e not in _EVIDENCE_REQUIRED)
        out.append(f"evidence 필수: {req}(없으면 그 엣지를 건너뜀). 저장만 함: {stored}. 그 밖의 엣지에서는 경고와 함께 버린다."
                   if ko else
                   f"Evidence is required on {req} (the edge is skipped without it), stored on {stored}, and dropped with a warning elsewhere.")
        out.append("맞는 쌍이 없으면 방향을 뒤집지 말고 Record 나 Episode 로 그 사실을 적는다."
                   if ko else "When no pair fits, never flip a direction to make it fit; write a Record or Episode instead.")
    elif key == "writing":
        out += (["빠진 필드는 보존된다. props 는 보낸 것이 통째로 저장된다(빠진 키는 사라진다).",
                 "키 일부만 바꾸려면 props_patch 와 vinc_node 에서 읽은 expected_rev 를 함께 보낸다.",
                 "응답을 읽는다: stored 가 남은 값이고, warnings 가 버려지거나 건너뛴 것을 모두 말하며, partial 은 일부만 들어갔다는 뜻이다. merged 수는 증거가 아니다.",
                 "create_only 는 이미 있는 id 를 거절한다.",
                 "스페이스 정책: concept:space-policy 의 props.decisions_need_person_source 가 true 면, props.decided_by(사람이나 owner)와 props.source(그 사람의 말을 인용하거나 가리킴)가 없는 decision 은 건너뛴다. 다른 종류는 그대로다. 기본은 꺼짐이다.",
                 "쓰기 시점 규칙: 결정의 props.source 가 문서 id 를 통째로 적으면 about 결정→그 미러(R2), 제목이 \"Addendum N to X\" 인 문서는 derives_from 부록→X, \"amends addendum N\" 이면 →그 부록(R3). concept:space-policy 의 props.auto_r2_source_names_doc·props.auto_r3_addendum_untied 가 true 일 때만 쓰고, 그 엣지는 origin auto:R2·auto:R3 과 근거 접두어 auto(R2):·auto(R3): 를 단다. 꺼져 있으면 응답의 auto_rules 에 suggested 로만 나온다. 기본은 꺼짐이다. 어디에도 닿지 않은 새 노드는 아무것도 더 쓰지 않고 경고와 suggest_ties 상위 3개로 답한다."]
                if ko else
                ["Omitted fields are kept. props is stored whole as sent (keys you leave out are gone).",
                 "To change some keys only, send props_patch with the expected_rev you read from vinc_node.",
                 "Read the reply: stored is what was kept, warnings name everything dropped or skipped, partial means not all of it landed. merged counts are not proof.",
                 "create_only refuses an id that already exists.",
                 "Space policy: when concept:space-policy has props.decisions_need_person_source true, a decision without props.decided_by (a person, or the owner) and props.source (quoting or citing what they said) is skipped. Other kinds are unaffected. It is off by default.",
                 "Write-time rules: a decision whose props.source names a whole document id gets about decision→that mirror (R2); a document titled \"Addendum N to X\" gets derives_from addendum→X, or →addendum N when the title says \"amends addendum N\" (R3). They write only when concept:space-policy has props.auto_r2_source_names_doc or props.auto_r3_addendum_untied true, and the edge carries origin auto:R2 or auto:R3 and an auto(R2): or auto(R3): evidence prefix. Off, they appear only as suggested in the reply's auto_rules. Both are off by default. A new node that touches nothing gets no extra write, only a warning with the top 3 suggest_ties."])
    elif key == "documents":
        out += (["정본 텍스트는 vinc_doc_put 으로 저장하고, 개념은 문서에 잇는다. 본문을 Record 에 복사하지 않는다.",
                 "valid_from·valid_until·superseded_by 는 도구 인자로 보낸다(본문 머리말은 읽지 않는다). needs_embed 가 true 면 벡터가 아직이다. 문서를 지워도 concept:doc 미러는 남는다."]
                if ko else
                ["Store canonical text through vinc_doc_put and link concepts to the document; do not copy the text into a Record.",
                 "Pass valid_from, valid_until and superseded_by as tool arguments (front matter is not read). needs_embed true means vectors are pending. Deleting a document keeps its concept:doc mirror."])
    elif key == "time":
        ct = " · ".join(lb for _k, lb, *_ in _KIND_LINES if "content_time" in _kept(lb))
        rec, dec = node_schema.INTERVAL_FIELDS["record"], node_schema.INTERVAL_FIELDS["decision"]
        con = node_schema.INTERVAL_FIELDS["concept"]
        out += ([f"- content_time({ct}): 기록이 가리키는 일이 일어난 때. YYYY[-MM[-DD]].",
                 f"- 성립 구간: Record 와 Concept 은 {con[0]}·{con[1]}, Decision 은 {dec[0]}·{dec[1]}. concept:doc 미러는 문서의 구간을 따른다. 다른 종류에는 구간이 없다.",
                 "- Episode 는 date 하나다. 생성 시각이 없어 known_at 이 거르지 못한다.",
                 f"- {dec[0]}·{dec[1]} 없이 쓴 새 Decision 과 date 없이 쓴 새 Episode 는 오늘 날짜(UTC)를 받고, warnings 가 그렇게 말한다. 실제 날짜를 알면 보낸다.",
                 "- as_of 는 그때 성립하던 것(구간), known_at 은 그때 그래프가 알던 것(생성 시각)을 읽는다. 현재·과거 상태는 저장하지 않고 날짜에서 계산한다."]
                if ko else
                [f"- content_time ({ct}): when the described thing happened. YYYY[-MM[-DD]].",
                 f"- Validity: a Record or a Concept uses {con[0]} and {con[1]}, a Decision {dec[0]} and {dec[1]}. A concept:doc mirror follows its document's interval. Other kinds have no interval.",
                 "- An Episode has its date only. It has no creation time, so known_at cannot filter it.",
                 f"- A new Decision written without {dec[0]} and {dec[1]}, or a new Episode without date, gets today's date (UTC) and a warning that says so. Send the real date when you know it.",
                 "- as_of reads what held during a period (intervals); known_at reads what the graph had recorded by then (creation time). Current or past is computed from dates, never stored."])
    elif key == "roles":
        req, tiers, rungs = ", ".join(_rc.REQUIRED), "|".join(_rc.TIERS), "|".join(_rc.RUNGS)
        topics = " · ".join(_rc.TOPICS)
        role, proc = (json.dumps(x, ensure_ascii=False) for x in _rc.EXAMPLE)
        out += ([f"Agent 역할은 Concept 이다: id 는 {_rc.ID_PREFIX}<이름>, 제목은 직무명(\"Agent role:\" 접두 없이), 주제는 {topics} 이거나 그 바로 아래. 이 접두사는 역할 전용이다.",
                 f"필수 props: {req}. tier 는 {tiers}, rung 은 {rungs}. 목록은 목록으로 둔다.",
                 "props 는 통째로 바뀌므로 props_patch 로 고치거나 되읽어 합쳐 보낸다. 변경은 그 역할에 대한 Decision 과 함께 간다.",
                 "가장 작은 유효한 역할과 절차(이름만 바꿔 쓴다):",
                 f"역할 {role}",
                 f"절차 {proc}",
                 "person_only 는 {action, reason} 목록이고 action 은 알려진 id(merge, push, deploy, deletion 등)다. gates 는 위 세 검사를 모두 담는다. never_checks 는 타입 있는 조건 목록이다.",
                 "삭제 금지: capabilities.deny: [\"vinc.delete\"]. 절차는 kind procedure 와 steps(한 줄씩)로 쓰고 procedures 에 잇는다.",
                 f"정책: Decision {_rc.POLICY_PREFIX}<이름>, 역할·절차에 about 으로 잇는다.",
                 "vinc_role 로 되읽는다(슬러그 agent-<이름>, role 을 빼면 로스터). 출력은 vinc_role_check 로 검사한다."]
                if ko else
                [f"An Agent role is a Concept: id {_rc.ID_PREFIX}<name>, titled with the job name (no \"Agent role:\" prefix), topic {topics} or one level below. The prefix is reserved for roles.",
                 f"Required props: {req}. tier is {tiers}, rung is {rungs}. Lists stay lists.",
                 "props is replaced whole, so change it with props_patch or read, merge and resend. A change ships with a Decision about the role.",
                 "The smallest valid role and procedure (rename and reuse):",
                 f"Role {role}",
                 f"Procedure {proc}",
                 "person_only is a list of {action, reason} with a known action id (merge, push, deploy, deletion and others). gates holds all three checks above. never_checks is a list of typed conditions.",
                 "Block deletes with capabilities.deny: [\"vinc.delete\"]. A procedure has kind procedure and steps (one line each) listed in procedures.",
                 f"Policy: Decision {_rc.POLICY_PREFIX}<name>, tied by about to a role or procedure.",
                 "Read it back with vinc_role (slug agent-<name>; omit role to list the roster). Check output with vinc_role_check."])
    else:
        raise KeyError(key)
    return out


LINE_WARN, LINE_FAIL = 75, 100
FORBIDDEN_GLYPHS = ("—",)


_TPL_EN = """# GRAPH.md
{header}

## What this is [this graph decides]
The house style for writing into this knowledge graph. Read it before your first write in a session.
Judging meaning is your job. [schema-fixed] sections are written from the code on every read; the rest are this graph's to change.

## Who writes [this graph decides]
Whoever writes, a person, an assistant or a role, follows the recording procedure of this graph, record-in-the-graph, if it has one.
Put props.source on what you write: who said it, or where it came from. A Decision is what a person chose (props.decided_by);
what an agent chose is a Record. Write no logs of your own activity.

## Read before you write [this graph decides]
Search first (vinc_search) and reuse the ids you get back; create no node you did not search for, and attach to an existing concept rather than make a near duplicate.

## Ids [this graph decides]
An id is a type prefix plus an English lowercase kebab slug, at most 80 characters: concept:optimistic-locking.
A date, issue key or pull request number goes in props, never in the id (S8).
A decision id says what was chosen (decision:drop-the-cache); props.why is its reason, props.statement its text (not rationale), props.rule its key for type precedence (S2, S4).
A document id is <topic>.<slug>, with no layer word (plan, spec, canon) and no date (S9).

## How big is one concept [varies by topic]
A concept is one reusable idea that stands alone: split a bag of ideas, and write what happened as an Episode.
Outside people, products, services, customers, competitors and vendors are Entity.
Our own products, features and components stay Concept; a deciding team member is the decided_by string.
Route: work → the six kinds; domain things → Entity with a type; reuse a close type before coining one.
Do not write a Concept that only summarises one document: store the document (vinc_doc_put) and link ideas to it (S11).

## Validity [this graph decides]
A Record that states how things are now carries valid_from; retire it with valid_until instead of deleting history.
An unstated valid_from reads as current for legacy visibility, so it is not hidden. Recording time is not validity.
To replace a claim, write the new one under a new id with an evidenced supersedes edge to the old one, and set valid_until on the old one (S10).
Derive currency from the dates; never store a status of stale, current or new (S7).

## Topics [this graph decides]
A topic is the domain field: area/discipline/subject, two or three levels, lowercase; paths are case-sensitive.
A new path creates its whole chain at once, so pick a leaf with vinc_domains first.
A leaf holds ten to sixty nodes: split past sixty, fold into the parent under five.

{generated}

## Do not [this graph decides]
- Do not coin a near-duplicate type; reuse a close name.
- Do not paste logs, chats or whole documents into props (S6, under 2 KB).
- Do not copy a node from another space; rewrite it under a new id and cite the old id.
"""

_TPL_KO = """# GRAPH.md
{header}

## 이 파일은 무엇인가 [이 그래프가 정함]
이 그래프에 쓰는 관례입니다. 첫 쓰기 전에 읽으십시오.
의미 판단은 쓰는 사람의 일입니다. [스키마 고정] 절은 코드가 읽을 때마다 만들고, 나머지는 이 그래프가 정합니다.

## 누가 쓰는가 [이 그래프가 정함]
누가 쓰든(사람·어시스턴트·역할) 이 그래프의 기록 절차 record-in-the-graph 가 있으면 따릅니다.
props.source 에 누가 말했는지, 어디서 왔는지 답니다. 결정은 사람이 고른 것(props.decided_by),
에이전트가 고른 것은 Record 입니다. 활동 로그는 쓰지 않습니다.

## 쓰기 전에 읽을 것 [이 그래프가 정함]
먼저 검색하고(vinc_search) 받은 id 를 재사용하십시오. 검색 없이 노드를 만들지 말고, 비슷한 개념보다 기존 개념에 붙이십시오.

## id 짓는 법 [이 그래프가 정함]
id 는 종류 접두사와 영어 소문자 kebab 슬러그(80자 이하)입니다: concept:optimistic-locking.
날짜·이슈 키·PR 번호는 props 에 두고 id 에 넣지 않습니다(S8).
결정 id 는 고른 것을 말하고(decision:drop-the-cache), 이유는 props.why, 본문은 props.statement, 우선 키는 props.rule(rationale 아님, S2·S4).
문서 id 는 <주제>.<slug> 이고 층 단어(plan, spec, canon)와 날짜가 없습니다(S9).

## 개념 하나의 크기 [주제마다 다름]
개념은 재사용되는 자립적 관념 하나입니다: 여러 관념은 쪼개고, 일어난 일은 Episode 입니다.
바깥 인물·제품·서비스·고객·경쟁사·공급사는 Entity.
우리 제품·기능·부품은 Concept, 결정자 팀원은 decided_by 문자열입니다.
갈래: 일 → 여섯 종류; 도메인 사물 → type 을 단 Entity; 새 type 보다 가까운 것을 먼저 쓴다.
문서 요약뿐인 개념은 쓰지 말고 문서를 저장해(vinc_doc_put) 이으십시오(S11).

## 유효구간 [이 그래프가 정함]
현재 상태를 말하는 Record 에는 valid_from 을 적고, 지우지 말고 valid_until 로 닫으십시오.
valid_from 이 없으면 기존 가시성에서 current 로 읽으므로 숨지 않습니다. 기록 시각은 유효기간이 아닙니다.
대체하려면 새 id 로 쓰고, 근거 있는 supersedes 엣지로 옛 주장에 잇고, 옛 주장에 valid_until 을 적으십시오(S10).
현재성은 날짜로 계산하고 stale·current·new 상태를 저장하지 마십시오(S7).

## 주제 [이 그래프가 정함]
주제는 domain 필드입니다: 영역/분야/소재, 두세 단계, 소문자(경로는 대소문자 구분).
새 경로는 사슬 전체를 한 번에 만드니 먼저 vinc_domains 에서 잎을 고르십시오.
잎은 노드 10~60개: 60을 넘으면 쪼개고, 5 아래면 부모로 접으십시오.

{generated}

## 하지 말 것 [이 그래프가 정함]
- 거의 같은 type 을 새로 만들지 마십시오.
- 로그·대화·문서 전체를 props 에 붙이지 마십시오(S6, 2 KB 이하).
- 다른 스페이스 노드는 복사하지 말고 새 id 로 쓰고 옛 id 를 인용하십시오.
"""

_HEADER = {
    "en": "<!-- vinc-graph-md: {v} · built {day}{mark} · the store is canonical, this file is a view of it -->",
    "ko": "<!-- vinc-graph-md: {v} · built {day}{mark} · 정본은 스토어이고 이 파일은 그 사본입니다 -->",
}


def _header(lang: str, day: str, template: str | None = None) -> str:
    mark = f" · template: {template}" if template else ""
    return _HEADER[lang].format(v=SPEC_VERSION, day=day, mark=mark)


def template_for(text: str | None, store=None, owner: str | None = None) -> str | None:
    mark = template_of(text)
    if space_templates.usable(mark) or store is None or not owner:
        return mark
    try:
        return provenance.applied_template(store, owner)
    except Exception:
        return None


def template_of(text: str | None) -> str | None:
    for ln in (text or "").splitlines()[:4]:
        if HEADER_RE.match(ln):
            found = MARK_RE.search(ln)
            return found.group(1) if found else None
    return None
_GEN_HEAD = {
    "en": "<!-- vinc:generated start · copied from the ontology below this line -->",
    "ko": "<!-- vinc:generated start · 여기부터 그래프에서 옮겨 적습니다 -->",
}
_GEN_TAIL = "<!-- vinc:generated end -->"
_GEN_BODY = {
    "en": ("## Domains in this graph\n{domains}\n"
           "A slash makes a tree: '{example}' files that node "
           "under '{top}', with nothing extra to author. "
           "Walk it with vinc_neighbors('domain:{top}').\n\n"
           "## Types in use\n"
           "node types: {nodes}\n"
           "edge types: {edges} (beyond the eight in Relations).\n\n"
           "## Types of this space\n{types}\n\n"
           "{guide}\n\n"
           "## Topic profiles\n"
           "A topic profile (concept:profile-<job> in topic governance/profiles) narrows the write checks for one "
           "topic and never turns a core rule off; its rules only warn. The longest applies_to prefix of a node's "
           "domain picks it. Keys:\n"
           "- applies_to: a topic prefix\n"
           "- subjects: a list of props.kind values, up to 20\n"
           "- predicates: [{{name, value_type, unit}}], up to 20, or predicates_doc\n"
           "- time_basis: one sentence\n"
           "- deciders: a subset of the space-policy list\n"
           "- doc_pattern: literals plus at most three <slug>/<n>\n"
           "- lint: {{\"<rule>\": \"warn\"}}\n"
           "Read one with vinc_conventions topic=<topic>."),
    "ko": ("## 이 그래프의 도메인\n{domains}\n"
           "슬래시가 계층이 됩니다: '{example}' 은 그 노드를 '{top}' "
           "아래 둡니다. 따로 저작할 것이 없습니다. "
           "vinc_neighbors('domain:{top}') 로 걸어 내려가십시오.\n\n"
           "## 사용 중인 타입\n"
           "노드 타입: {nodes}\n"
           "엣지 타입: {edges}(관계 절의 여덟 외에).\n\n"
           "## 이 공간의 타입\n{types}\n\n"
           "{guide}\n\n"
           "## 주제 프로파일\n"
           "주제 프로파일(주제 governance/profiles 의 concept:profile-<직무>)은 한 주제의 쓰기 검사를 좁히며 "
           "코어 규칙을 끄지 않으며 경고만 합니다. 노드의 domain 과 가장 길게 맞는 applies_to 가 고릅니다. 키:\n"
           "- applies_to: 주제 접두\n"
           "- subjects: props.kind 값의 목록, 20개까지\n"
           "- predicates: [{{name, value_type, unit}}], 20개까지, 또는 predicates_doc\n"
           "- time_basis: 한 문장\n"
           "- deciders: 공간 정책 목록의 부분집합\n"
           "- doc_pattern: 리터럴과 <slug>/<n> 최대 세 개\n"
           "- lint: {{\"<규칙>\": \"warn\"}}\n"
           "vinc_conventions topic=<주제> 로 읽습니다."),
}
_EMPTY = {
    "en": {"domains": "No domains yet. Your first import creates them.",
           "nodes": "none beyond the kinds above", "edges": "none yet", "types": "none yet"},
    "ko": {"domains": "아직 도메인이 없습니다. 첫 적재가 도메인을 만듭니다.",
           "nodes": "위 종류 외에 없음", "edges": "아직 없음", "types": "아직 없음"},
}
_MORE = {"en": "and {n} more", "ko": "외 {n}개"}

DOMAIN_LIMIT = 12
TYPE_LINES = 40
TYPE_BYTES = 480
_RELATION_MARK = {"en": " (relation)", "ko": " (관계)"}


def ratified_types(store, owner: str | None) -> list[tuple[str, str]]:
    if store is None or not owner:
        return []
    from . import type_contract
    try:
        vocab = type_contract.load(store, owner)
    except Exception:
        return []
    out = []
    for nid in vocab.ratified:
        if type_contract.is_type_id(nid):
            out.append((nid[len(type_contract.TYPE_PREFIX):], "type"))
        elif type_contract.is_relation_id(nid):
            out.append((nid[len(type_contract.RELATION_PREFIX):], "relation"))
    return sorted(out, key=lambda t: (t[1] != "type", t[0]))


def types_lines(types: list, lang: str, budget: int = TYPE_BYTES) -> list[str]:
    if not types:
        return [_EMPTY[lang]["types"]]
    lines: list[str] = []
    used = 0
    for i, (name, kind) in enumerate(types):
        line = "- " + str(name)[:80] + (_RELATION_MARK[lang] if kind == "relation" else "")
        left = len(types) - i - 1
        tail = len(("- " + _MORE[lang].format(n=len(types))).encode()) + 1 if left else 0
        if len(lines) + (2 if left else 1) > TYPE_LINES or used + len(line.encode()) + 1 + tail > budget:
            break
        lines.append(line)
        used += len(line.encode()) + 1
    if len(lines) < len(types):
        lines.append("- " + _MORE[lang].format(n=len(types) - len(lines)))
    return lines


def _lang_of(text: str) -> str:
    for _key, (_en, ko) in SECTIONS:
        if re.search(r"^##\s+" + re.escape(ko), text, re.M):
            return "ko"
    return "en"


def collect(store, *, owner: str | None = None) -> dict:
    from . import query as q

    doms: list[str] = []
    res = q.domains(owner=owner, store=store)
    if res.get("executed"):
        doms = [str(r.get("domain")) for r in res.get("rows", []) if r.get("domain")]

    decisions = sum(int(r.get("decisions") or 0) for r in res.get("rows") or []) if res.get("executed") else 0

    return {"domains": doms, "node_types": [], "edge_types": [], "decisions": decisions,
            "types": ratified_types(store, owner),
            "domain_counts": {str(r.get("domain")): int(r.get("total") or 0)
                              for r in (res.get("rows") or []) if r.get("domain")}}


def _walk_example(facts: dict) -> tuple[str, str]:
    counts = facts.get("domain_counts") or {}
    doms = [str(d) for d in facts.get("domains") or [] if d]
    tally: dict[str, int] = {}
    for d in doms:
        top = d.split("/")[0]
        tally[top] = tally.get(top, 0) + int(counts.get(d, 0) or 0)
    if not tally:
        return "topic/subtopic", "topic"
    top = max(sorted(tally), key=lambda t: tally[t])
    below = sorted((d for d in doms if d.startswith(top + "/")),
                   key=lambda d: (-int(counts.get(d, 0) or 0), d))
    return ("/".join(below[0].split("/")[:2]) if below else top + "/subtopic"), top


def generated_block(facts: dict, *, lang: str = "en", template: str | None = None,
                    type_bytes: int = TYPE_BYTES) -> str:
    e = _EMPTY[lang]
    doms = list(facts.get("domains") or [])
    example, top = _walk_example(facts)
    counts = facts.get("domain_counts") or {}
    if doms:
        shown = doms[:DOMAIN_LIMIT]
        parts = [f"{d} ({counts[d]})" if d in counts else d for d in shown]
        line = " · ".join(parts)
        if len(doms) > DOMAIN_LIMIT:
            line += " · " + _MORE[lang].format(n=len(doms) - DOMAIN_LIMIT)
    else:
        line = e["domains"]
    body = _GEN_BODY[lang].format(
        domains=line, example=example, top=top,
        guide="\n\n".join(x for x in (guide.block(lang, decisions=int(facts.get("decisions") or 0)),
                                       space_templates.job_block(template, lang)) if x),
        types="\n".join(types_lines(list(facts.get("types") or []), lang, type_bytes)),
        nodes=", ".join(facts.get("node_types") or []) or e["nodes"],
        edges=", ".join(facts.get("edge_types") or []) or e["edges"])
    return _GEN_HEAD[lang] + "\n" + body + "\n" + _GEN_TAIL


def _split(text: str) -> tuple[str, str, str] | None:
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if GEN_START_RE.match(ln)]
    ends = [i for i, ln in enumerate(lines) if GEN_END_RE.match(ln)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        return None
    return ("\n".join(lines[:starts[0]]),
            "\n".join(lines[starts[0]:ends[0] + 1]),
            "\n".join(lines[ends[0] + 1:]))


def build(store, *, owner: str | None = None, existing: str | None = None,
          lang: str | None = None, day: str = "", restamp: bool = True,
          template: str | None = None, facts: dict | None = None) -> dict:
    lang = lang if lang in ("en", "ko") else None
    facts = facts if facts is not None else collect(store, owner=owner)
    if existing:
        use = lang or _lang_of(existing)
        parts = _split(existing)
        if parts is None:
            return {"kind": "graphmd.build", "executed": False,
                    "error": "generated markers missing or unbalanced — 생성 구역을 찾지 못했다",
                    "facts": facts}
        head, _old, tail = parts
        if restamp:
            head = _restamp(head, use, day)
        used = template_for(existing, store, owner)

        def make(budget: int) -> str:
            block = generated_block(facts, lang=use, template=used, type_bytes=budget)
            return _tidy(with_schema_sections(head + "\n" + block + "\n" + tail)[0])
        return {"kind": "graphmd.build", "executed": True, "text": _fit(make, facts),
                "lang": use, "replaced": True, "facts": facts, "template": used or ""}
    use = lang or "en"
    mark = template if template and template != space_templates.GENERAL else None
    tpl = _TPL_KO if use == "ko" else _TPL_EN

    def make(budget: int) -> str:
        text = tpl.format(header=_header(use, day, mark),
                          generated=generated_block(facts, lang=use, template=mark, type_bytes=budget))
        text = _with_template_prose(text, mark, use)
        if str(owner or "").startswith("team:"):
            text = _with_single_writer(text, use)
        return _tidy(with_schema_sections(text)[0])
    return {"kind": "graphmd.build", "executed": True, "text": _fit(make, facts),
            "lang": use, "replaced": False, "facts": facts}


_BUILT_RE = re.compile(r"built (\d{4}-\d{2}-\d{2})")


REBUILT_MAX = 256
_REBUILT: OrderedDict[tuple[str, str, str], str | None] = OrderedDict()
_REBUILT_LOCK = threading.Lock()
_MISS = object()


def in_language(text: str, store, *, owner: str | None, lang: str | None,
                facts: dict | None = None) -> str | None:
    if lang not in ("en", "ko") or lang == _lang_of(text):
        return None
    template = template_of(text)
    if not template or template == space_templates.GENERAL or not space_templates.usable(template):
        return None
    found = None
    for ln in text.splitlines()[:4]:
        if HEADER_RE.match(ln):
            found = _BUILT_RE.search(ln)
            break
    if found is None:
        return None
    key = (owner or "", hashlib.sha256(text.encode("utf-8")).hexdigest(), lang)
    with _REBUILT_LOCK:
        hit = _REBUILT.get(key, _MISS)
        if hit is not _MISS:
            _REBUILT.move_to_end(key)
    if hit is None:
        return None
    if facts is None:
        facts = collect(store, owner=owner)
    if hit is not _MISS:
        out = build(store, owner=owner, existing=hit, lang=lang, restamp=False, facts=facts)
        return out["text"] if out.get("executed") else None
    rebuilt = _rebuilt(text, store, owner=owner, lang=lang, day=found.group(1),
                       template=template, facts=facts)
    with _REBUILT_LOCK:
        _REBUILT[key] = rebuilt
        _REBUILT.move_to_end(key)
        while len(_REBUILT) > REBUILT_MAX:
            _REBUILT.popitem(last=False)
    return rebuilt


def _rebuilt(text: str, store, *, owner: str | None, lang: str, day: str, template: str,
             facts: dict) -> str | None:
    stored = _split(_tidy(text))
    same = build(store, owner=owner, lang=_lang_of(text), day=day, template=template,
                 facts=facts)
    again = _split(same.get("text") or "") if same.get("executed") else None
    if stored is None or again is None or (stored[0], stored[2]) != (again[0], again[2]):
        return None
    out = build(store, owner=owner, lang=lang, day=day, template=template, facts=facts)
    return out["text"] if out.get("executed") else None


def _fit(make, facts: dict) -> str:
    budget = TYPE_BYTES
    text = make(budget)
    while facts.get("types") and budget > 0:
        over = len(text.encode()) - space_templates.SERVED_BYTES
        if over <= 0:
            break
        budget = max(0, budget - over)
        text = make(budget)
    return text


_SINGLE_WRITER = {
    "en": "Every graph write goes through the Curator; other roles and sessions hand what to record in their report.",
    "ko": "그래프 쓰기는 모두 Curator 를 거칩니다. 다른 역할과 세션은 기록할 것을 보고에 담아 넘깁니다.",
}


def _with_single_writer(text: str, lang: str) -> str:
    lines = text.splitlines()
    at = next((i for i, ln in enumerate(lines) if _is_heading(ln, "who")), None)
    if at is None:
        return text
    lines.insert(at + 1, _SINGLE_WRITER["ko" if lang == "ko" else "en"])
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def _with_template_prose(text: str, template: str | None, lang: str) -> str:
    chosen = space_templates.get(template)
    if not space_templates.adds_prose(chosen):
        return text
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if _is_heading(ln, "topics")), None)
    if start is None:
        return text
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].startswith("## ") or GEN_START_RE.match(lines[i])), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    entries = [f"- {t['name']}: {t[lang]}" for t in chosen["topics"]]
    section = chosen["section"]
    block = []
    if section:
        tag = "[이 그래프가 정함]" if lang == "ko" else "[this graph decides]"
        block = ["", f"## {section[lang]['title']} {tag}", *section[lang]["lines"]]
    return "\n".join(lines[:end] + entries + block + lines[end:]) + ("\n" if text.endswith("\n") else "")


def _is_heading(line: str, key: str) -> bool:
    return any(re.match(r"^##\s+" + re.escape(t) + r"(\s|\[|$)", line)
               for t in (*dict(SECTIONS)[key], *(old for old, new in LEGACY_TITLES.items()
                                                  if new in dict(SECTIONS)[key])))


def with_schema_sections(text: str, keys: tuple[str, ...] = SCHEMA_KEYS) -> tuple[str, list[str]]:
    lang = _lang_of(text)
    lines = text.splitlines()
    inserted: list[str] = []
    order = [k for k, _t in SECTIONS]
    for key in keys:
        sec = schema_section(key, lang)
        at = next((i for i, ln in enumerate(lines) if _is_heading(ln, key)), None)
        if at is not None:
            end = next((i for i in range(at + 1, len(lines))
                        if lines[i].startswith("## ") or GEN_START_RE.match(lines[i])), len(lines))
            while end > at + 1 and not lines[end - 1].strip():
                end -= 1
            lines = lines[:at] + sec + lines[end:]
            continue
        later = order[order.index(key) + 1:]
        nxt = next((i for i, ln in enumerate(lines) if any(_is_heading(ln, k) for k in later)), None)
        gen = next((i for i, ln in enumerate(lines) if GEN_START_RE.match(ln)), None)
        at = min((x for x in (nxt, gen) if x is not None), default=len(lines))
        lead = [""] if at > 0 and lines[at - 1].strip() else []
        lines = lines[:at] + lead + sec + [""] + lines[at:]
        inserted.append(key)
    out = "\n".join(lines).rstrip("\n") + ("\n" if text.endswith("\n") else "")
    return out, inserted


_TAG_RE = re.compile(r"\s*\[[^\]]*\]\s*$")


def _plain_title(heading: str) -> str:
    return _TAG_RE.sub("", heading).strip().lower()


_GEN_SENTINEL = "@@generated@@"


def _template_sections(lang: str) -> list[tuple[str, list[str], bool]]:
    tpl = _TPL_KO if lang == "ko" else _TPL_EN
    out: list[tuple[str, list[str], bool]] = []
    after = False
    for ln in tpl.format(header="", generated=_GEN_SENTINEL).splitlines():
        if ln == _GEN_SENTINEL:
            after = True
        elif ln.startswith("## "):
            out.append((ln[3:], [ln], after))
        elif out:
            out[-1][1].append(ln)
    return [(title, body[:next((i for i in range(len(body), 0, -1) if body[i - 1].strip()), 1)], late)
            for title, body, late in out]


def missing_sections(text: str) -> list[str]:
    lang = _lang_of(text)
    have = {_plain_title(m.group(1)) for m in (HEADING_RE.match(ln) for ln in text.splitlines()) if m}
    out = []
    for (t_en, _b1, _l1), (t_ko, _b2, _l2) in zip(_template_sections("en"), _template_sections("ko")):
        if _plain_title(t_en) not in have and _plain_title(t_ko) not in have:
            out.append(_TAG_RE.sub("", (t_ko if lang == "ko" else t_en)).strip())
    return out


def _section_key(heading: str) -> str | None:
    plain = _plain_title(heading)
    plain = next((new.lower() for old, new in LEGACY_TITLES.items() if old.lower() == plain), plain)
    return next((key for key, (en, ko) in SECTIONS if plain in (en.lower(), ko.lower())), None)


def with_missing_sections(text: str) -> tuple[str, list[str]]:
    lang = _lang_of(text)
    missing = set(missing_sections(text))
    order = [key for key, _t in SECTIONS]
    lines = text.split("\n")
    added: list[str] = []
    for heading, body, late in _template_sections(lang):
        title = _TAG_RE.sub("", heading).strip()
        if title not in missing:
            continue
        key = _section_key(heading)
        present = {}
        for n, ln in enumerate(lines):
            m = HEADING_RE.match(ln)
            if m and _section_key(m.group(1)) is not None:
                present.setdefault(_section_key(m.group(1)), n)
        later = [present[k] for k in order[order.index(key) + 1:] if k in present]
        gen = next((n for n, ln in enumerate(lines) if GEN_START_RE.match(ln)), None)
        at = min(later) if later else len(lines)
        if not late and gen is not None and at >= gen:
            at = gen
        block = list(body) + [""]
        if at >= len(lines):
            while lines and not lines[-1].strip():
                lines.pop()
            lines = lines + [""] + block
        else:
            lines = lines[:at] + block + lines[at:]
        added.append(title)
    return "\n".join(lines), added


def with_roles_section(text: str) -> tuple[str, bool]:
    out, inserted = with_schema_sections(text, ("roles",))
    return out, "roles" in inserted


def _restamp(head: str, lang: str, day: str) -> str:
    out = []
    done = False
    for ln in head.splitlines():
        if not done and HEADER_RE.match(ln):
            found = MARK_RE.search(ln)
            out.append(_header(lang, day, found.group(1) if found else None))
            done = True
        else:
            out.append(ln)
    return "\n".join(out)


def _tidy(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n"))
    return text.rstrip() + "\n"


BLOCK, FIX = "BLOCK", "FIX"


def _f(rule: str, level: str, message: str, line: int | None = None) -> dict:
    out = {"rule": rule, "level": level, "message": message}
    if line is not None:
        out["line"] = line
    return out


def _headings(lines: list[str]) -> list[tuple[int, str]]:
    out = []
    for i, ln in enumerate(lines, 1):
        m = HEADING_RE.match(ln)
        if m:
            title = m.group(1).strip()
            out.append((i, LEGACY_TITLES.get(title, title)))
    return out


def _section_body(lines: list[str], title: str) -> list[str]:
    body, inside = [], False
    for ln in lines:
        m = HEADING_RE.match(ln)
        if m:
            inside = m.group(1).strip() == title
            continue
        if inside:
            body.append(ln)
    return body


def prose_lines(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").rstrip().split("\n")
    skip, in_gen = False, False
    out = []
    for ln in lines:
        if GEN_START_RE.match(ln):
            in_gen = True
        if ln.startswith("## "):
            skip = any(_is_heading(ln, k) for k in SCHEMA_KEYS)
        if not (skip or in_gen):
            out.append(ln)
        if GEN_END_RE.match(ln):
            in_gen = False
    return out


def prose_line_count(text: str) -> int:
    return len(prose_lines(text))


def check(text: str, *, store=None, owner: str | None = None) -> dict:
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    lang = _lang_of(text)
    findings: list[dict] = []

    header_ok = any(HEADER_RE.match(ln) for ln in lines[:4])
    if not header_ok:
        findings.append(_f("header-marker", BLOCK,
                           "first lines have no `<!-- vinc-graph-md: N ... -->` marker"))

    parts = _split(text)
    if parts is None:
        findings.append(_f("generated-block", BLOCK,
                           "generated markers are missing, duplicated, or out of order"))

    heads = _headings(lines)
    titles = [t for _n, t in heads]
    idx = {t: i for i, t in enumerate(titles)}
    want = [ko if lang == "ko" else en for _k, (en, ko) in SECTIONS]
    required = [ko if lang == "ko" else en for k, (en, ko) in SECTIONS
                if k not in OPTIONAL_SECTIONS]
    present = [t for t in want if t in idx]
    if len(present) < 2:
        findings.append(_f("section-order", FIX,
                           "no recognisable sections (this checker knows en and ko only)"))
    else:
        for t in required:
            if t not in idx:
                findings.append(_f("section-order", BLOCK, f"missing section: {t}"))
        order = [idx[t] for t in present]
        if order != sorted(order):
            findings.append(_f("section-order", BLOCK,
                               "sections are out of order relative to the spec"))

    n = prose_line_count(text)
    if n > LINE_FAIL:
        findings.append(_f("length", BLOCK, f"{n} lines (hard limit {LINE_FAIL})"))
    elif n > LINE_WARN:
        findings.append(_f("length", FIX, f"{n} lines (budget {LINE_WARN})"))

    for i, ln in enumerate(lines, 1):
        for g in FORBIDDEN_GLYPHS:
            if g in ln:
                findings.append(_f("forbidden-glyph", FIX,
                                   "em-dash is not allowed in on-screen text (D38)", i))
                break

    try:
        from vinc_mcp.tools import TOOLS
        known = {t["name"] for t in TOOLS}
    except Exception:
        known = set()
    if known:
        seen: set[str] = set()
        for i, ln in enumerate(lines, 1):
            for name in TOOL_RE.findall(ln):
                if name not in known and name not in seen:
                    seen.add(name)
                    findings.append(_f("stale-tool", FIX, f"unknown tool name: {name}", i))

    facts = collect(store, owner=owner) if store is not None else None

    rel_title = _title("relations", lang)
    allowed = set(WIRE_EDGES) | set((facts or {}).get("edge_types") or [])
    for ln in _section_body(lines, rel_title):
        m = re.match(r"^-\s+([a-z][a-z0-9_]*)\s*:", ln)
        if m and m.group(1) not in allowed:
            findings.append(_f("unknown-edge", BLOCK,
                               f"relation not in the wire contract or the types in use: {m.group(1)}"))

    if facts is not None and parts is not None:
        if parts[1].strip() != generated_block(facts, lang=lang, template=template_for(text, store, owner)).strip():
            findings.append(_f("generated-drift", BLOCK,
                               "generated region does not match the store — rebuild it"))
        dom_title = _title("domains", lang)
        listed = _parse_domains(_section_body(parts[1].split("\n"), dom_title))
        for d in listed:
            if d not in set(facts.get("domains") or []):
                findings.append(_f("unknown-domain", FIX, f"domain not present in the store: {d}"))

    blocks = [x for x in findings if x["level"] == BLOCK]
    fixes = [x for x in findings if x["level"] == FIX]
    return {"kind": "graphmd.check", "executed": True, "lang": lang,
            "ok": not findings, "exit_code": 2 if blocks else (1 if fixes else 0),
            "blocks": len(blocks), "fixes": len(fixes), "findings": findings}


def _parse_domains(body: list[str]) -> list[str]:
    for ln in body:
        s = ln.strip()
        if not s:
            continue
        out = []
        for part in s.split("·"):
            name = part.strip().split("(")[0].strip()
            if name and " " not in name:
                out.append(name)
        return out
    return []
