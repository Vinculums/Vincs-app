# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Iterable

from store import domain_hierarchy, querybase
from store.querybase import interval_of, validity_state

from . import space_shape
from .space_shape import Hit, Rule, filled

PROFILE_PREFIX = "concept:profile-"
PROFILE_TOPIC = "governance/profiles"
STARTER_TOPICS = (*domain_hierarchy.RESERVED_TOPICS, PROFILE_TOPIC)
PREDICATE_LIMIT = 20
LIST_LIMIT = 20
SHOWN_NAMES = 5
SECTION_LINES = 40
LOAD_LIMIT = 50
TEXT_LIMIT = 200
DOC_ID_LIMIT = 160
PLACEHOLDER_LIMIT = 3
IGNORED_SHOWN = 6

RULES: dict[str, Rule] = {r.id: r for r in (
    Rule("P1", "a decision's about target has a kind the topic profile does not list as a subject"),
    Rule("P2", "a claim does not follow the predicates of the topic profile"),
    Rule("P3", "a record or decision has no valid_from where the topic profile says what it means"),
    Rule("P4", "decided_by is not on the list of deciders of the topic profile"),
    Rule("P5", "a document id does not follow the doc_pattern of the topic profile"),
    Rule("P6", "a key of a topic profile is ignored"),
)}

_PLACEHOLDERS = {"<slug>": r"[a-z0-9]+(?:-[a-z0-9]+)*", "<n>": r"[0-9]+"}
_TOKEN = re.compile(r"(<[a-z]+>)")
_LITERAL = re.compile(r"[A-Za-z0-9._-]*")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class Predicate:
    name: str
    value_type: str = ""
    unit: str = ""


@dataclass(frozen=True)
class Profile:
    id: str
    applies_to: str
    subjects: tuple[str, ...] = ()
    predicates: tuple[Predicate, ...] = ()
    predicates_doc: str = ""
    time_basis: str = ""
    deciders: tuple[str, ...] = ()
    doc_pattern: str = ""
    lint: dict = field(default_factory=dict)
    ignored: tuple[str, ...] = ()

    @property
    def wholly_ignored(self) -> bool:
        kept = (self.subjects, self.predicates, self.predicates_doc, self.time_basis, self.deciders, self.doc_pattern, self.lint)
        return bool(self.ignored) and not any(kept)


def _within(domain, topics: tuple[str, ...]) -> bool:
    where = domain_hierarchy.normalize(domain if isinstance(domain, str) else "")
    return any(where == t or where.startswith(t + domain_hierarchy.SEP) for t in topics)


def is_starter_topic(domain) -> bool:
    return _within(domain, STARTER_TOPICS)


def is_profile_topic(domain) -> bool:
    return _within(domain, (PROFILE_TOPIC,))


def on(lint: dict | None, rule: str) -> bool:
    lint = lint or {}
    return (lint.get(rule) or lint.get(space_shape.ALL_RULES_KEY) or RULES[rule].default) != space_shape.OFF


def text_of(value, limit: int = TEXT_LIMIT) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_CONTROL.sub(" ", value).split())[:limit]


@lru_cache(maxsize=64)
def _doc_regex(pattern: str):
    parts = _TOKEN.split(pattern)
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            if part not in _PLACEHOLDERS:
                return None
            out.append(_PLACEHOLDERS[part])
        else:
            if not _LITERAL.fullmatch(part) or (0 < i < len(parts) - 1 and not part):
                return None
            out.append(re.escape(part))
    if len(parts) // 2 > PLACEHOLDER_LIMIT:
        return None
    return re.compile("".join(out))


def _few(names: Iterable[str]) -> str:
    names = list(names)
    return ", ".join(names[:SHOWN_NAMES]) + (f" and {len(names) - SHOWN_NAMES} more" if len(names) > SHOWN_NAMES else "")


def _capped(lines: list[str]) -> tuple[str, ...]:
    if len(lines) <= IGNORED_SHOWN:
        return tuple(lines)
    return (*lines[:IGNORED_SHOWN - 1], f"and {len(lines) - IGNORED_SHOWN + 1} more entries are ignored")


def _listed(raw, key: str, noun: str, ignored: list[str]) -> tuple[str, ...]:
    if raw is None or raw == []:
        return ()
    names = tuple(dict.fromkeys(n for n in (text_of(x, 60) for x in raw) if n)) if isinstance(raw, list) else ()
    if not names:
        ignored.append(f"props.{key} is not a list of {noun}, so it is ignored")
    elif len(names) > LIST_LIMIT:
        ignored.append(f"props.{key} lists {len(names)} and only the first {LIST_LIMIT} are read")
        names = names[:LIST_LIMIT]
    return names


def _predicates(raw, ignored: list[str]) -> tuple[Predicate, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        ignored.append("props.predicates is not a list of {name, value_type, unit}, so it is ignored")
        return ()
    out: dict[str, Predicate] = {}
    nameless = 0
    for item in raw:
        name = text_of(item.get("name"), 80) if isinstance(item, dict) else ""
        if not name:
            nameless += 1
            continue
        out.setdefault(name.casefold(), Predicate(name, text_of(item.get("value_type"), 30),
                                                  text_of(item.get("unit"), 30)))
    if nameless:
        ignored.append(f"props.predicates has {nameless} entr{'y' if nameless == 1 else 'ies'} without a name, which {'is' if nameless == 1 else 'are'} ignored")
    found = list(out.values())
    if len(found) > PREDICATE_LIMIT:
        ignored.append(f"props.predicates lists {len(found)} and only the first {PREDICATE_LIMIT} are read; put the "
                       "rest in a document and name it in props.predicates_doc")
        found = found[:PREDICATE_LIMIT]
    return tuple(found)


def _deciders(raw, space_deciders: Iterable[str], ignored: list[str]) -> tuple[str, ...]:
    names = _listed(raw, "deciders", "names", ignored)
    listed = {d.strip().casefold() for d in space_deciders if isinstance(d, str) and d.strip()}
    if not listed or not names:
        return names
    kept = tuple(d for d in names if d.casefold() in listed)
    dropped = [d for d in names if d not in kept]
    if dropped:
        ignored.append(f"props.deciders names {_few(dropped[:3])}, which the space "
                       "policy does not list; a profile can only narrow the deciders, so those names are ignored")
    return kept


def _lint(raw, ignored: list[str]) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        ignored.append("props.lint is not an object of rule: warn, so it is ignored")
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip().upper()
        level = value.strip().lower() if isinstance(value, str) else ""
        if name not in space_shape.RULES:
            ignored.append(f"props.lint names {text_of(str(key), 20)}, which is not a core rule, so that entry is ignored")
        elif level == space_shape.OFF:
            ignored.append(f"props.lint turns {name} off; a profile cannot turn off or weaken a core rule, so that entry is ignored")
        elif level != space_shape.WARN:
            ignored.append(f"props.lint gives {name} the level {text_of(str(value), 20)}; only warn is accepted, so that entry is ignored")
        elif space_shape.RULES[name].switchable:
            out[name] = space_shape.WARN
    return out


def _size(props: dict) -> int:
    try:
        return space_shape.props_bytes(props)
    except (TypeError, ValueError, UnicodeError):
        return 0


def parse(nid: str, props, *, space_deciders: Iterable[str] = ()) -> Profile:
    props = props if isinstance(props, dict) else {}
    nid = text_of(nid, 120)
    ignored: list[str] = []
    raw = props.get("applies_to")
    applies = domain_hierarchy.normalize(text_of(raw, 120)) if isinstance(raw, str) else ""
    if not applies:
        ignored.append("props.applies_to is not a topic prefix, so the profile applies nowhere")
    size = _size(props)
    if size > space_shape.PROPS_LIMIT:
        ignored.append(f"props are {size} bytes, over {space_shape.PROPS_LIMIT}, so the whole profile is ignored")
        return Profile(id=nid, applies_to=applies, ignored=_capped(ignored))
    pattern = ""
    if props.get("doc_pattern") is not None:
        pattern = text_of(props.get("doc_pattern"), 120)
        if not pattern or _doc_regex(pattern) is None:
            ignored.append("props.doc_pattern is not a pattern of literals with at most "
                           f"{PLACEHOLDER_LIMIT} of <slug> and <n>, each set apart by a literal, so it is ignored")
            pattern = ""
    return Profile(
        id=nid, applies_to=applies, subjects=_listed(props.get("subjects"), "subjects", "concept kinds", ignored),
        predicates=_predicates(props.get("predicates"), ignored),
        predicates_doc=text_of(props.get("predicates_doc"), 120),
        time_basis=text_of(props.get("time_basis")),
        deciders=_deciders(props.get("deciders"), space_deciders, ignored),
        doc_pattern=pattern, lint=_lint(props.get("lint"), ignored), ignored=_capped(ignored))


def load(rows: Iterable[dict], *, space_deciders: Iterable[str] = (), now: str | None = None) -> tuple[Profile, ...]:
    now = now or querybase._today()
    twins: dict[str, list[Profile]] = {}
    for row in sorted(rows, key=lambda r: str(r.get("id") or "")):
        nid = str(row.get("id") or "")
        if not nid.startswith(PROFILE_PREFIX):
            continue
        if validity_state(*interval_of(row), now=now) != "current":
            continue
        profile = parse(nid, row.get("props"), space_deciders=space_deciders)
        if profile.applies_to:
            twins.setdefault(profile.applies_to, []).append(profile)
    out = []
    for found in twins.values():
        winner, *lost = [p for p in found if not p.wholly_ignored] or found
        if lost:
            line = f"{_few(p.id for p in lost)} has the same applies_to and is shadowed by this profile, the lowest id, and ignored"
            winner = replace(winner, ignored=(line, *winner.ignored)[:IGNORED_SHOWN])
        out.append(winner)
    return tuple(out)


def match(profiles: Iterable[Profile], domain) -> Profile | None:
    where = domain_hierarchy.normalize(domain if isinstance(domain, str) else "")
    best = None
    for p in profiles:
        if where and (where == p.applies_to or where.startswith(p.applies_to + domain_hierarchy.SEP)):
            if best is None or len(p.applies_to) > len(best.applies_to):
                best = p
    return best


def narrowed(lint: dict | None, profile: Profile) -> dict:
    lint = lint or {}
    if space_shape.ALL_RULES_KEY in lint:
        return dict(lint)
    return {**{rule: level for rule, level in profile.lint.items() if rule not in lint}, **lint}


def kind_of(props) -> str:
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            return ""
    kind = props.get("kind") if isinstance(props, dict) else None
    return kind.strip() if isinstance(kind, str) else ""


def _claim(nid: str, props: dict, profile: Profile) -> list[Hit]:
    given = props.get("predicate")
    name = given.strip() if isinstance(given, str) else ""
    if not name:
        return []
    where = f"topic {profile.applies_to} (profile {profile.id})"
    known = next((p for p in profile.predicates if p.name.casefold() == name.casefold()), None)
    if known is None:
        if not profile.predicates or profile.predicates_doc:
            return []
        line = (f"[P2] {nid}: props.predicate \"{text_of(name, 40)}\" is not a predicate of {where} "
                f"({_few(p.name for p in profile.predicates)}); "
                "use one of them, or have the profile list it.")
        return [Hit("P2", nid, line)]
    out = []
    given_type = props.get("value_type")
    if known.value_type and filled(given_type) and str(given_type).strip().casefold() != known.value_type.casefold():
        out.append(f"[P2] {nid}: props.value_type \"{text_of(str(given_type), 30)}\" differs from \"{known.value_type}\", "
                   f"the type of predicate {known.name} in {where}; write value_type \"{known.value_type}\".")
    if known.unit:
        unit = props.get("unit")
        if not filled(unit):
            out.append(f"[P2] {nid}: props.unit is not set; predicate {known.name} is measured in {known.unit} in "
                       f"{where}; add unit \"{known.unit}\".")
        elif str(unit).strip() != known.unit:
            out.append(f"[P2] {nid}: props.unit \"{text_of(str(unit), 30)}\" differs from \"{known.unit}\", the unit "
                       f"of predicate {known.name} in {where}; write unit \"{known.unit}\".")
    return [Hit("P2", nid, line) for line in out]


def _basis(nid: str, node: dict, props: dict, profile: Profile) -> list[Hit]:
    if filled(node.get("valid_from")) or filled(props.get("valid_from")):
        return []
    line = (f"[P3] {nid}: no valid_from; in topic {profile.applies_to} valid_from means {profile.time_basis} "
            f"(profile {profile.id}), so send that date.")
    return [Hit("P3", nid, line)]


def _decided(nid: str, props: dict, profile: Profile) -> list[Hit]:
    allowed = {d.casefold() for d in profile.deciders}
    who = props.get("decided_by")
    named = who.strip() if isinstance(who, str) else ""
    if space_shape.is_decider(named, allowed):
        return []
    listed = _few(profile.deciders)
    head = f"[P4] {nid}: "
    if named:
        head += f"props.decided_by \"{text_of(named, 40)}\" is not a decider"
    else:
        head += "no props.decided_by"
    line = (f"{head} in topic {profile.applies_to} ({listed}; profile {profile.id}); name who decided it, or write "
            "an agent's own choice as a Record.")
    return [Hit("P4", nid, line, shadowed_by="S1")]


def node_hits(node: dict, ntype: str, profile: Profile, *, created: bool, lint: dict | None = None) -> list[Hit]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not nid or not isinstance(props, dict):
        return []
    out: list[Hit] = []
    if ntype in ("decision", "record"):
        if on(lint, "P2"):
            out += _claim(nid, props, profile)
        if created and profile.time_basis and on(lint, "P3"):
            out += _basis(nid, node, props, profile)
    if ntype == "decision" and profile.deciders and on(lint, "P4"):
        out += _decided(nid, props, profile)
    return out


def subject_hits(nid: str, profile: Profile, kinds: dict[str, str], lint: dict | None = None) -> list[Hit]:
    if not profile.subjects or not kinds or not on(lint, "P1") or not all(kinds.values()):
        return []
    allowed = {s.casefold() for s in profile.subjects}
    if any(k.casefold() in allowed for k in kinds.values()):
        return []
    shown = ", ".join(f"{t} ({k})" for t, k in list(kinds.items())[:3])
    line = (f"[P1] {nid}: it is about {shown}, and none has a kind listed for topic {profile.applies_to} "
            f"({_few(profile.subjects)}; profile {profile.id}); write it about a Concept of one of those kinds.")
    return [Hit("P1", nid, line)]


def doc_hits(doc_id: str, profile: Profile | None, lint: dict | None = None) -> list[Hit]:
    if profile is None or not profile.doc_pattern or not on(lint, "P5"):
        return []
    regex = _doc_regex(profile.doc_pattern)
    if regex is None or (len(doc_id) <= DOC_ID_LIMIT and regex.fullmatch(doc_id)):
        return []
    line = (f"[P5] document {doc_id}: the id does not match {profile.doc_pattern}, the document pattern of topic "
            f"{profile.applies_to} (profile {profile.id}); rename it to fit the pattern.")
    return [Hit("P5", doc_id, line)]


def problem_hits(profile: Profile, lint: dict | None = None) -> list[Hit]:
    if not on(lint, "P6"):
        return []
    return [Hit("P6", profile.id, f"[P6] {profile.id}: {why}.") for why in profile.ignored]


def written_hits(node: dict, *, space_deciders: Iterable[str] = (), lint: dict | None = None) -> list[Hit]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not nid.startswith(PROFILE_PREFIX) or not isinstance(props, dict) or not on(lint, "P6"):
        return []
    profile = parse(nid, props, space_deciders=space_deciders)
    out = problem_hits(profile, lint)
    where = domain_hierarchy.normalize(node.get("domain") if isinstance(node.get("domain"), str) else "")
    if where and where != PROFILE_TOPIC and not where.startswith(PROFILE_TOPIC + domain_hierarchy.SEP):
        out.append(Hit("P6", nid, f"[P6] {nid}: write a profile in topic {PROFILE_TOPIC}, not "
                                  f"\"{text_of(where, 60)}\"."))
    return out


def section(profile: Profile | None, topic: str) -> list[str]:
    topic = domain_hierarchy.normalize(text_of(topic, 120))
    if profile is None:
        return [f"## Topic profile for {topic}", f"No topic profile applies to {topic}; only the core rules above do."]
    head = [f"## Topic profile for {topic} [{profile.id}, applies to {profile.applies_to}]",
            "It narrows the core rules for this topic: it adds warnings and never turns one off. Each rule only warns."]
    if profile.subjects:
        head.append(f"- subjects [P1]: a decision is about a Concept whose props.kind is {', '.join(profile.subjects)}.")
    body: list[str] = []
    if profile.predicates or profile.predicates_doc:
        more = f" The rest are in document {profile.predicates_doc}." if profile.predicates_doc else ""
        head.append(f"- predicates [P2]: props.predicate, props.value_type and props.unit follow these.{more}")
        body = [f"  - {p.name}: {', '.join(x for x in (p.value_type, p.unit) if x) or 'any'}" for p in profile.predicates]
    tail: list[str] = []
    if profile.time_basis:
        tail.append(f"- time_basis [P3]: valid_from means {profile.time_basis}")
    if profile.deciders:
        tail.append(f"- deciders [P4]: props.decided_by names {', '.join(profile.deciders)}.")
    if profile.doc_pattern:
        tail.append(f"- doc_pattern [P5]: a new document id matches {profile.doc_pattern}")
    if profile.lint:
        tail.append(f"- lint: {', '.join(f'{k} {v}' for k, v in sorted(profile.lint.items()))}.")
    tail += [f"- ignored [P6]: {why}." for why in profile.ignored]
    room = SECTION_LINES - len(head) - len(tail)
    if len(body) > room:
        body = body[:max(room - 1, 0)] + [f"  - and {len(body) - max(room - 1, 0)} more"]
    return "\n".join(head + body + tail).splitlines()[:SECTION_LINES]


def with_section(text: str, profile: Profile | None, topic: str) -> str:
    return text.rstrip("\n") + "\n\n" + "\n".join(section(profile, topic)) + "\n"
