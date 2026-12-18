# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Iterable

from store.node_id import ID_LIMIT, id_body
from store.querybase import is_conventions_doc_id

from . import role_contract

WARN, OFF = "warn", "off"

PER_NODE = 5
PER_CALL = 20
PROPS_LIMIT = 2048
MIRROR_PREFIX = "concept:doc."
SPACE_POLICY_ID = "concept:space-policy"
ALL_RULES_KEY = "*"

CLAIM_AXES = ("entity", "predicate", "scope", "value")
STATE_KEYS = ("active", "valid_to", "retired_on")
VALIDITY_WORDS = ("retired", "superseded", "deprecated", "expired", "inactive")
LAYER_WORDS = ("plan", "spec", "canon")
NOT_CHOSEN_ALIASES = ("rejected", "alternative_not_chosen")

ALIASES = {
    "why": ("rationale", "reason", "motive"),
    "statement": ("choice", "choices", "chosen", "decision", "rule_text"),
    "options": ("rejected", "alternative_not_chosen", "options_considered"),
    "consequences": ("effects", "effect_on_existing_nodes"),
}
ALIAS_CANON = {alias: canon for canon, names in ALIASES.items() for alias in names}

_DATE = re.compile(r"(?<!\d)20\d\d-(?:0[1-9]|1[0-2])(?:-(?:0[1-9]|[12]\d|3[01]))?(?!\d)")
_ISSUE_KEY = re.compile(r"(?:^|-)(?:vin|lin)-?\d+(?:-|$)")
_PULL_NUMBER = re.compile(r"(?:^|-)(?:pr|pull)-?\d+(?:-|$)")
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}")
_VALIDITY_VALUE = re.compile(r"(?:%s)(?![a-z])" % "|".join(VALIDITY_WORDS))


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    default: str = WARN
    switchable: bool = True


RULES: dict[str, Rule] = {r.id: r for r in (
    Rule("S1", "decided_by is not on the list of deciders"),
    Rule("S2", "a decision has no why"),
    Rule("S3", "a decision has no about target that is a concept and not a document mirror"),
    Rule("S4", "a key is an alias of a canonical key"),
    Rule("S5", "a value is written with some but not all of entity, predicate and scope", default=OFF),
    Rule("S6", "props are over 2 KB"),
    Rule("S7", "props store a state key"),
    Rule("S8", "an id is over 80 characters or carries a date, an issue key or a pull request number"),
    Rule("S9", "a document id has a layer word, a date or a first part that is not a topic"),
    Rule("S10", "supersedes without a closing valid_until on the old node", switchable=False),
    Rule("S11", "a concept derived from a document has no neighbour outside document mirrors"),
    Rule("S12", "a number or version value has no value_type"),
    Rule("S13", "retired: a type or relation is active from its first use"),
)}


@dataclass(frozen=True)
class Hit:
    rule: str
    node: str
    line: str
    via: str = ""
    shadowed_by: str = ""


def level(lint: dict | None, rule: str) -> str:
    lint = lint or {}
    return lint.get(rule) or lint.get(ALL_RULES_KEY) or RULES[rule].default


def enabled(lint: dict | None, rule: str) -> bool:
    return level(lint, rule) != OFF


def filled(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def props_bytes(props: dict) -> int:
    return len(json.dumps(props, ensure_ascii=False).encode("utf-8"))


def is_mirror(nid: str) -> bool:
    return nid.startswith(MIRROR_PREFIX)


def _size_exempt(nid: str) -> bool:
    return (role_contract.is_role_id(nid) or nid.startswith(role_contract.PROCEDURE_PREFIX)
            or nid.startswith(role_contract.POLICY_PREFIX) or nid == SPACE_POLICY_ID)


def _names_a_decider(named: str, allowed: set[str]) -> bool:
    head = re.split(r"[\s,;:(]", named.casefold(), maxsplit=1)[0]
    return head in allowed and named[len(head):len(head) + 1] in (",", ";", ":", "(", " ", "\t")


def is_decider(named: str, allowed: set[str]) -> bool:
    return bool(named) and (named.casefold() in allowed or _names_a_decider(named, allowed))


def _decider(nid: str, props: dict, deciders: Iterable[str]) -> list[Hit]:
    allowed = {d.strip().casefold() for d in deciders if isinstance(d, str) and d.strip()}
    if not allowed:
        return []
    who = props.get("decided_by")
    named = who.strip() if isinstance(who, str) else ""
    if is_decider(named, allowed):
        return []
    listed = ", ".join(sorted(allowed))
    if not named:
        line = (f"[S1] {nid}: no props.decided_by; name who decided it ({listed}), "
                "or write an agent's own choice as a Record.")
    else:
        line = (f"[S1] {nid}: props.decided_by \"{named[:40]}\" is not a listed decider ({listed}); "
                "name who decided it, or write an agent's own choice as a Record.")
    return [Hit("S1", nid, line)]


def _names(keys: list[str]) -> str:
    named = [f"props.{k}" for k in keys]
    return named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]


def _same(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    return a == b


def _why(nid: str, props: dict) -> list[Hit]:
    if filled(props.get("why")):
        return []
    found = [a for a in ALIASES["why"] if filled(props.get(a))]
    if len(found) == 1:
        line = f"[S2] {nid}: props.why is missing but props.{found[0]} holds it; rename that key to why."
    elif found:
        line = f"[S2] {nid}: props.why is missing but {_names(found)} hold it; merge them into props.why."
    else:
        line = f"[S2] {nid}: no props.why; add one sentence saying why this was chosen."
    return [Hit("S2", nid, line, via="why" if found else "")]


def _aliases(nid: str, props: dict) -> list[Hit]:
    out = []
    for canon, names in ALIASES.items():
        found = [a for a in names if a in props]
        if not found:
            continue
        if not filled(props.get(canon)):
            if len(found) == 1:
                line = f"[S4] {nid}: props.{found[0]} is an alias; write it as props.{canon}."
            else:
                line = f"[S4] {nid}: {_names(found)} are aliases of {canon}; merge them into props.{canon}."
        else:
            same = [a for a in found if _same(props[a], props[canon])]
            other = [a for a in found if a not in same]
            parts = []
            if same:
                parts.append(f"{_names(same)} repeat{'s' if len(same) == 1 else ''} props.{canon}; "
                             f"remove {'it' if len(same) == 1 else 'them'}")
            if other:
                parts.append(f"{_names(other)} differ{'s' if len(other) == 1 else ''} from props.{canon}; merge "
                             f"{'its' if len(other) == 1 else 'their'} text into {canon}, then remove "
                             f"{'it' if len(other) == 1 else 'them'}")
            line = f"[S4] {nid}: " + "; ".join(parts) + "."
        if canon == "options" and any(a in NOT_CHOSEN_ALIASES for a in found):
            line += " Move each rejected item into props.options as {option, why_not}, so what was not chosen keeps its reason."
        out.append(Hit("S4", nid, line, via=canon))
    return out


def value_kind(value) -> str:
    if type(value) in (int, float):
        return "number"
    if isinstance(value, str) and _VERSION.fullmatch(value.strip()):
        return "version"
    return ""


def _claim_axes(nid: str, props: dict) -> list[Hit]:
    have = [a for a in CLAIM_AXES if filled(props.get(a))]
    if not filled(props.get("value")):
        return []
    given = [a for a in CLAIM_AXES if a != "value" and a in have]
    if not 0 < len(given) < 3:
        return []
    missing = [a for a in CLAIM_AXES if a not in have]
    line = (f"[S5] {nid}: claim axes are partly written (has {', '.join(have)}; missing "
            f"{', '.join(missing)}); write entity, predicate, scope and value together, or none of them.")
    return [Hit("S5", nid, line)]


def _value_type(nid: str, props: dict) -> list[Hit]:
    if not all(filled(props.get(a)) for a in CLAIM_AXES) or filled(props.get("value_type")):
        return []
    kind = value_kind(props.get("value"))
    if not kind:
        return []
    line = (f"[S12] {nid}: props.value is a {kind} but props.value_type is not set; "
            f"add value_type \"{kind}\" so claims compare by value, not by text.")
    return [Hit("S12", nid, line)]


def _size(nid: str, props: dict) -> list[Hit]:
    if _size_exempt(nid):
        return []
    size = props_bytes(props)
    if size <= PROPS_LIMIT:
        return []
    line = (f"[S6] {nid}: props are {size} bytes, over {PROPS_LIMIT}; keep the claim short and move the long "
            "text to a document (vinc_doc_put), cited in props.source.")
    return [Hit("S6", nid, line)]


def _state_keys(nid: str, props: dict) -> list[Hit]:
    own = role_contract.ROSTER_KEYS if role_contract.is_role_id(nid) else ()
    found = [k for k in STATE_KEYS if k in props and k not in own]
    status = props.get("status")
    if isinstance(status, str) and _VALIDITY_VALUE.match(status.strip().lower()):
        found.insert(0, "status")
    if not found:
        return []
    line = (f"[S7] {nid}: {_names(found)} stores whether the node still holds; use the valid_until column to "
            "retire it and drop the key (props.retired_by may stay as the reason).")
    return [Hit("S7", nid, line)]


def id_problems(nid: str) -> list[str]:
    body = id_body(nid)
    out = []
    if len(body) > ID_LIMIT:
        out.append(f"is {len(body)} characters, over {ID_LIMIT}")
    found = _DATE.search(body)
    if found:
        out.append(f"carries the date {found.group(0)}")
    key = _ISSUE_KEY.search(body) or _PULL_NUMBER.search(body)
    if key:
        out.append(f"carries the number {key.group(0).strip('-')}")
    return out


def _id(nid: str) -> list[Hit]:
    problems = id_problems(nid)
    if not problems:
        return []
    line = (f"[S8] {nid}: the id {'; '.join(problems)}; choose a shorter id that names the thing, and keep "
            "dates, issue keys and pull request numbers in props.")
    return [Hit("S8", nid, line)]


def node_hits(node: dict, ntype: str, *, created: bool, lint: dict | None = None,
              deciders: Iterable[str] = ()) -> list[Hit]:
    nid = str(node.get("id") or "").strip()
    if not nid:
        return []
    props = node.get("props")
    out: list[Hit] = []
    if isinstance(props, dict):
        if ntype == "decision":
            if enabled(lint, "S1"):
                out += _decider(nid, props, deciders)
            if enabled(lint, "S2"):
                out += _why(nid, props)
            if enabled(lint, "S4"):
                out += _aliases(nid, props)
        if ntype in ("decision", "record"):
            if enabled(lint, "S5"):
                out += _claim_axes(nid, props)
            if enabled(lint, "S12"):
                out += _value_type(nid, props)
        if enabled(lint, "S6"):
            out += _size(nid, props)
        if enabled(lint, "S7"):
            out += _state_keys(nid, props)
    if created and enabled(lint, "S8") and not is_mirror(nid):
        out += _id(nid)
    return out


def subject_line(nid: str, mirrors: list[str], decisions: int) -> str:
    ends = ", ".join(mirrors[:3] + ([f"{decisions} decision(s)"] if decisions else []))
    return (f"[S3] {nid}: its only about targets are document mirrors or decisions ({ends}); which Concept it "
            "governs is not known here, so find it with vinc_search or vinc_decide and add an about edge to it, or write "
            "the Concept it governs if there is none.")


def subject_gap(targets: Iterable[str]) -> tuple[str, list[str], int]:
    mirrors, decisions, concepts = [], 0, 0
    for t in targets:
        if t.startswith("decision:"):
            decisions += 1
        elif is_mirror(t):
            mirrors.append(t)
        else:
            concepts += 1
    if concepts:
        return "ok", mirrors, decisions
    return ("none" if not mirrors and not decisions else "mirror"), mirrors, decisions


def island_hit(nid: str, neighbours: Iterable[str]) -> list[Hit]:
    if is_mirror(nid):
        return []
    others = [n for n in neighbours if n != nid]
    if not others or not all(is_mirror(n) for n in others):
        return []
    line = (f"[S11] {nid}: it derives only from document mirrors and has no other neighbour; connect it to what "
            "it is about, or do not write a concept that only summarises one document.")
    return [Hit("S11", nid, line)]


def declared_topics(text: str | None) -> set[str]:
    out: set[str] = set()
    inside = False
    for line in (text or "").splitlines():
        if line.startswith("## "):
            inside = re.match(r"##\s+(?:Topics|주제)\b", line) is not None
            continue
        found = re.match(r"-\s+([a-z][a-z0-9_-]*)\s*:", line) if inside else None
        if found:
            out.add(found.group(1))
    return out


def doc_problems(doc_id: str, topics: Iterable[str]) -> list[str]:
    topics = sorted({t for t in topics if t})
    parts = doc_id.split(".")
    out = []
    if topics and parts[0] not in topics:
        out.append(f"starts with \"{parts[0]}\", which is not a top-level topic ({', '.join(topics[:8])})")
    found = _DATE.search(doc_id)
    if found:
        out.append(f"carries the date {found.group(0)}")
    layered = [p for p in parts[1:] if p in LAYER_WORDS]
    tail = parts[-1].rsplit("-", 1)[-1]
    if tail in LAYER_WORDS and tail not in layered:
        layered.append(tail)
    if layered:
        out.append(f"has the layer word \"{layered[0]}\"")
    return out


def doc_hits(doc_id: str, topics: Iterable[str], lint: dict | None = None) -> list[Hit]:
    if not enabled(lint, "S9") or is_conventions_doc_id(doc_id):
        return []
    problems = doc_problems(doc_id, topics)
    if not problems:
        return []
    line = (f"[S9] document {doc_id}: the id {'; '.join(problems)}; use <top-level-topic>.<slug> with no layer "
            "word and no date.")
    return [Hit("S9", doc_id, line)]


def render(hits: list[Hit], *, per_node: int = PER_NODE, per_call: int = PER_CALL) -> list[str]:
    covered = {(h.node, h.via) for h in hits if h.rule == "S2" and h.via}
    fired = {(h.node, h.rule) for h in hits}
    by_node: dict[str, dict[str, None]] = {}
    for h in sorted(hits, key=lambda h: (h.rule[0] != "S", int(h.rule[1:]))):
        if h.rule == "S4" and h.via and (h.node, h.via) in covered:
            continue
        if h.shadowed_by and (h.node, h.shadowed_by) in fired:
            continue
        by_node.setdefault(h.node, {})[h.line] = None
    out: list[str] = []
    seen: set[str] = set()
    for node, found in by_node.items():
        lines = list(found)
        if len(lines) > per_node:
            hidden = len(lines) - per_node + 1
            lines = lines[:per_node - 1] + [
                f"[shape] {node}: {hidden} more shape warnings not shown (limit {per_node} per node)."]
        for line in lines:
            if line not in seen:
                seen.add(line)
                out.append(line)
    if len(out) > per_call:
        hidden = len(out) - per_call + 1
        out = out[:per_call - 1] + [f"[shape] {hidden} more shape warnings not shown (limit {per_call} per call)."]
    return out
