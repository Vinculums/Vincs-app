# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from store import validity
from store import pkns

from . import space_profile, space_shape

POLICY_ID = "concept:space-policy"

DECISIONS_NEED_PERSON_SOURCE = "decisions_need_person_source"

AUTO_R2_SOURCE_NAMES_DOC = "auto_r2_source_names_doc"

AUTO_R3_ADDENDUM_UNTIED = "auto_r3_addendum_untied"

DEFAULTS: dict[str, bool] = {DECISIONS_NEED_PERSON_SOURCE: False,
                             AUTO_R2_SOURCE_NAMES_DOC: False,
                             AUTO_R3_ADDENDUM_UNTIED: False}

LINT = "lint"

DECIDERS = "deciders"

TYPE_CHECKS = "type_checks"

TYPE_CHECK_LEVELS = ("warn", "refuse")

TTL_S = 30.0

_LEVELS = ("warn", "off")

_ALL_RULES = ("*", "all")


@dataclass(frozen=True)
class Policy:
    flags: dict
    lint: dict
    deciders: tuple
    profiles: tuple = ()
    type_checks: str = "warn"


_CACHE: dict[tuple[int, str], tuple[float, Policy]] = {}

_NOT_A_PERSON = re.compile(
    r"^(?:agent|concept:agent|role:|claude|assistant|ai|bot|llm|model|gpt|curator|maker|checker|reader)"
    r"(?![a-z])", re.I)


def _props(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw else {}
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _level(value) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in _LEVELS else ""


def parse_lint(raw) -> dict[str, str]:
    if isinstance(raw, str):
        raw = {space_shape.ALL_RULES_KEY: raw}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip().upper() if isinstance(key, str) else ""
        name = space_shape.ALL_RULES_KEY if name.lower() in _ALL_RULES else name
        level = _level(value)
        known = space_shape.RULES.get(name) or space_profile.RULES.get(name)
        if level and (name == space_shape.ALL_RULES_KEY or (known is not None and known.switchable)):
            out[name] = level
    return out


def parse_deciders(raw) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(dict.fromkeys(d.strip() for d in raw if isinstance(d, str) and d.strip()))


def _profiles(store, owner: str, deciders: tuple) -> tuple:
    try:
        rows = store.run("MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id STARTS WITH $prefix "
                         "RETURN n.concept_id AS id, n.props AS p, " + validity.expr("n", "from") + " AS valid_from, " + validity.expr("n", "until") + " AS valid_until "
                         f"ORDER BY n.concept_id LIMIT {int(space_profile.LOAD_LIMIT)}",
                         {"owner": owner, "prefix": pkns.key(owner, space_profile.PROFILE_PREFIX)}) or []
        return space_profile.load(
            [{"id": pkns.strip(str(r.get("id") or "")), "props": _props(r.get("p")),
              "valid_from": r.get("valid_from"), "valid_until": r.get("valid_until")} for r in rows],
            space_deciders=deciders)
    except Exception:
        return ()


def _load(store, owner: str) -> Policy:
    rows = store.run("MATCH (n:Concept) WHERE n.concept_id = $id AND n.owner_id = $owner "
                     "RETURN n.props AS p", {"id": pkns.key(owner, POLICY_ID), "owner": owner})
    stored = _props(rows[0].get("p")) if rows else {}
    flags = {k: stored[k] if type(stored.get(k)) is bool else v for k, v in DEFAULTS.items()}
    deciders = parse_deciders(stored.get(DECIDERS))
    return Policy(flags, parse_lint(stored.get(LINT)), deciders, _profiles(store, owner, deciders),
                  parse_type_checks(stored.get(TYPE_CHECKS)))


def parse_type_checks(raw) -> str:
    text = raw.strip().lower() if isinstance(raw, str) else ""
    return text if text in TYPE_CHECK_LEVELS else TYPE_CHECK_LEVELS[0]


def type_checks(store, owner: str) -> str:
    return _policy(store, owner).type_checks


def not_a_person(named: str) -> bool:
    return not named.strip() or bool(_NOT_A_PERSON.match(named.strip()))


def _policy(store, owner: str) -> Policy:
    slot = (id(store), owner or "")
    now = time.monotonic()
    hit = _CACHE.get(slot)
    if hit and now - hit[0] < TTL_S:
        return hit[1]
    policy = _load(store, owner)
    _CACHE[slot] = (now, policy)
    return policy


def read(store, owner: str) -> dict[str, bool]:
    return dict(_policy(store, owner).flags)


def shape(store, owner: str) -> tuple[dict[str, str], tuple[str, ...]]:
    policy = _policy(store, owner)
    return dict(policy.lint), policy.deciders


def fresh(store, owner: str) -> Policy:
    return _load(store, owner)


def profiles(store, owner: str) -> tuple:
    return _policy(store, owner).profiles


def forget(store, owner: str) -> None:
    _CACHE.pop((id(store), owner or ""), None)


def stored_props(store, owner: str, nid: str) -> dict | None:
    rows = store.run("MATCH (n:Decision) WHERE n.decision_id = $id AND n.owner_id = $owner "
                     "RETURN n.props AS p", {"id": pkns.key(owner, nid), "owner": owner})
    return _props(rows[0].get("p")) if rows else None


def missing_person_source(props) -> list[str]:
    props = props if isinstance(props, dict) else {}
    missing = []
    who = props.get("decided_by")
    if not isinstance(who, str) or not who.strip() or _NOT_A_PERSON.match(who.strip()):
        missing.append("props.decided_by naming a person or the owner")
    said = props.get("source")
    if not isinstance(said, str) or not said.strip():
        missing.append("props.source quoting or citing what the person said")
    return missing


def refusal(store, node: dict, owner: str) -> str | None:
    nid = (node.get("id") or "").strip()
    props = node["props"] if isinstance(node.get("props"), dict) else stored_props(store, owner, nid)
    missing = missing_person_source(props)
    if not missing:
        return None
    return (f"decision {nid} skipped: this space requires a person as the source of every Decision "
            f"({POLICY_ID} {DECISIONS_NEED_PERSON_SOURCE}). Missing: {'; '.join(missing)}. Nothing was "
            f"written for this node. Record an agent's own choice as a Record, or send the decision "
            f"with who decided it and what they said.")
