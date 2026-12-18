from __future__ import annotations

import os

from store import entity_types, envflag, pkns, validity
from store.querybase import DOC_MIRROR_PREFIX

from . import node_schema

STRICT_ENV = "VINC_STRICT_ENTITY_TYPES"
CODE = "missing_types_or_valid_from"
STAMP = "_stamp_valid_from"
STATUS = 422
GENERIC = "entity"
MESSAGE = ("Refused: every Entity needs types[] (send a type other than entity, or entity_type), and every "
           "concept, record, decision and entity needs a top-level valid_from. Nothing was written.")
TYPES_CODE = "entity_types_missing"
VALID_FROM_CODE = "valid_from_missing"
CLAIM_CODE = "claim_valid_from_missing"
MAX_LISTED = 32
_DATED = {"Concept": "concept_id", "Record": "record_id", "Decision": "decision_id", "Entity": "entity_id"}
_ADVICE = {
    TYPES_CODE: "This Entity has no types[]. Send its class as type or entity_type; nothing is guessed "
                "from the id or the text. With VINC_STRICT_ENTITY_TYPES=1 this write is refused.",
    VALID_FROM_CODE: "This node has no top-level valid_from and none could be derived. Send valid_from; "
                     "with VINC_STRICT_ENTITY_TYPES=1 this write is refused.",
    CLAIM_CODE: "This structured claim has no valid_from; recording time is not validity, so none was "
                "filled. Send valid_from; with VINC_STRICT_ENTITY_TYPES=1 this write is refused.",
}


def strict() -> bool:
    return envflag.truthy(os.environ.get(STRICT_ENV))


def declared(types, type_) -> list[str]:
    return [t for t in entity_types.members(types, type_) if t.lower() != GENERIC]


def with_entity_type(node):
    if not isinstance(node, dict):
        return node
    raw = node.get("entity_type")
    named = raw.strip() if isinstance(raw, str) else ""
    if not named or named.lower() == GENERIC or named.lower() in node_schema.NODE_MAP:
        return node
    ntype = str(node.get("type") or "").strip()
    if not ntype or ntype.lower() == GENERIC:
        return {**node, "type": named}
    if ntype in node_schema.NODE_MAP or ntype == named:
        return node
    sent = node.get("types") if isinstance(node.get("types"), list) else []
    return {**node, "types": [*sent, named]}


def _label(ntype: str) -> str:
    if not ntype:
        return ""
    if ntype not in node_schema.NODE_MAP:
        return "Entity"
    label = node_schema.NODE_MAP[ntype][0]
    return label if label in _DATED else ""


def _claim(node) -> bool:
    from . import authoring
    try:
        return bool(authoring._identity(node))
    except (ValueError, TypeError):
        return False


def _day(raw) -> str:
    return node_schema.normalize_time(str(raw)) if isinstance(raw, str) and raw.strip() else ""


def _stored(store, owner: str, wanted: dict[str, set[str]]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for label, ids in wanted.items():
        if not ids:
            continue
        pk = _DATED[label]
        scoped = label in node_schema.OWNER_SCOPED_LABELS
        keys = sorted(pkns.key(owner, i) if scoped else i for i in ids)
        extra = ", n.type AS t, n.types AS ts" if label == "Entity" else ""
        rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} IN $ids RETURN n.{pk} AS id, "
                         f"{validity.expr('n', 'from')} AS vf{extra}", {"ids": keys}) or []
        for row in rows:
            out[(label, pkns.strip(str(row.get("id") or "")))] = row
    return out


def _stamp_decision(store, owner: str, node: dict, profiles: list) -> bool:
    props = node.get("props")
    if props is not None and not isinstance(props, dict):
        return False
    if isinstance(props, dict) and "valid_from" in props and not _day(props.get("valid_from")):
        return False
    if _claim(node):
        return False
    return not _basis(store, owner, node, profiles)


def _basis(store, owner: str, node: dict, profiles: list) -> bool:
    from . import space_policy, space_profile
    if not profiles:
        try:
            profiles.append(tuple(space_policy.profiles(store, owner)))
        except Exception:
            profiles.append(())
    profile = space_profile.match(profiles[0], node.get("domain")) if profiles[0] else None
    return bool(profile is not None and profile.time_basis)


def prepare(store, nodes: list, *, owner: str, day: str) -> tuple[list, list[dict], list[dict]]:
    if not day:
        return nodes, [], []
    from .fragment import _screen_node, _with_type
    prepared, wanted = [], {label: set() for label in _DATED}
    for node in nodes:
        node = _with_type(with_entity_type(node)) if isinstance(node, dict) else node
        prepared.append(node)
        if not isinstance(node, dict) or _screen_node(node):
            continue
        nid = str(node.get("id") or "").strip()
        label = _label(str(node.get("type") or "").strip())
        is_doc = nid.startswith(("doc:", DOC_MIRROR_PREFIX))
        if label and (label == "Entity" or not is_doc):
            wanted[label].add(nid)
    held = _stored(store, owner, wanted)
    profiles: list = []
    out, filled, gaps = [], [], []
    for node in prepared:
        if not isinstance(node, dict) or _screen_node(node):
            out.append(node)
            continue
        nid = str(node.get("id") or "").strip()
        ntype = str(node.get("type") or "").strip()
        label = _label(ntype)
        if not label or nid not in wanted[label]:
            out.append(node)
            continue
        row = held.get((label, nid))
        matched = row is not None
        if label == "Entity":
            sent = node.get("types")
            kept = sent if isinstance(sent, list) else (row or {}).get("ts") if matched else []
            if not declared(kept, ntype):
                gaps.append({"node_id": nid, "field": "types", "code": TYPES_CODE})
        if nid.startswith(("doc:", DOC_MIRROR_PREFIX)):
            out.append(node)
            continue
        if label == "Decision" and STAMP in node:
            node = {k: v for k, v in node.items() if k != STAMP}
        props = node.get("props") if isinstance(node.get("props"), dict) else {}
        if label == "Decision":
            top = _day(props.get("valid_from"))
            until = _day(props.get("valid_until"))
            sent_blank = "valid_from" in props and not top
        else:
            top, until = _day(node.get("valid_from")), _day(node.get("valid_until"))
            sent_blank = "valid_from" in node and node.get("valid_from") is not None and not top
        if top or (matched and (row or {}).get("vf") and not sent_blank):
            out.append(node)
            continue
        if (label == "Decision" and not matched and not until
                and _stamp_decision(store, owner, node, profiles)):
            out.append({**node, STAMP: True})
            continue
        claim = label in ("Record", "Decision") and _claim(node)
        promoted = "" if label == "Decision" else _day(props.get("valid_from"))
        if (not matched and not claim and not until and not sent_blank and label != "Decision"
                and not (label == "Record" and _basis(store, owner, node, profiles))):
            value = promoted or day
            node = {**node, "valid_from": value}
            filled.append({"node_id": nid, "field": "valid_from", "value": value,
                           "from": "props.valid_from" if promoted else "write_date"})
        else:
            gaps.append({"node_id": nid, "field": "valid_from",
                         "code": CLAIM_CODE if claim else VALID_FROM_CODE})
        out.append(node)
    return out, filled, gaps


def refusal(gaps: list[dict]) -> dict:
    return {"merged": None, "executed": False, "error": CODE, "status": STATUS, "message": MESSAGE,
            "note": MESSAGE, "missing": [{"node_id": g["node_id"], "field": g["field"]} for g in gaps[:MAX_LISTED]],
            "missing_count": len(gaps)}


def advise(result: dict, filled: list[dict], gaps: list[dict]) -> dict:
    if filled:
        result["filled"] = filled[:MAX_LISTED]
    if not gaps:
        return result
    advisories = result.setdefault("advisories", [])
    seen = {(a.get("code"), a.get("node_id")) for a in advisories if isinstance(a, dict)}
    for a in advisories:
        if isinstance(a, dict) and a.get("code") == CLAIM_CODE:
            a["will_refuse"] = True
    for gap in gaps[:MAX_LISTED]:
        if (gap["code"], gap["node_id"]) in seen:
            continue
        advisories.append({"code": gap["code"], "node_id": gap["node_id"], "field": gap["field"],
                           "automatic": False, "will_refuse": True, "message": _ADVICE[gap["code"]]})
    return result
