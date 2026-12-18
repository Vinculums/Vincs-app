# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import sys

from store import pkns

from . import fragment as frag
from . import role_contract, type_contract

DECISION_KEYS = ("decided_by", "why")


def person_source(decided_by: str, day: str, why: str) -> str:
    return f"{str(decided_by or 'owner').strip()}, {day}, in the Vinc app: {why}"


def wants_decision(body: dict) -> bool:
    return any(k in body for k in DECISION_KEYS)


def _stored_props(store, owner: str, nid: str) -> dict | None:
    rows = store.run("MATCH (d:Decision) WHERE d.decision_id = $id AND d.owner_id = $o RETURN d.props AS p",
                     {"id": pkns.key(owner, nid), "o": owner}) or []
    if not rows:
        return None
    raw = rows[0].get("p")
    try:
        raw = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def build(store, body: dict) -> dict:
    owner = str(body.get("owner") or "").strip()
    name = str(body.get("name") or "").strip()
    relation = str(body.get("kind") or "type").strip() == "relation"
    target = type_contract.relation_id(name) if relation else type_contract.type_id(name)
    nid = type_contract.DECISION_PREFIX + ("relation-" if relation else "") + type_contract.slug(name)
    day = str(body.get("valid_from") or datetime.date.today().isoformat())
    props = {k: body[k] for k in ("decided_by", "why", "source") if k in body}
    if not str(props.get("source") or "").strip() and str(props.get("why") or "").strip():
        props["source"] = person_source(str(props.get("decided_by") or ""), day, props["why"])
    props["valid_from"] = day
    nodes = [{"id": nid, "type": "decision", "title": f"Ratify {'relation' if relation else 'type'} {name}",
              "props": props}]
    edges = [{"from": nid, "to": target, "type": "about"}]
    old = str(body.get("supersedes") or "").strip()
    if old and old != nid:
        stored = _stored_props(store, owner, old)
        if stored is not None:
            nodes.append({"id": old, "type": "decision", "props": {**stored, "valid_until": day}})
        edges.append({"from": nid, "to": old, "type": "supersedes"})
    out = {"owner": owner, "nodes": nodes, "edges": edges}
    if body.get(role_contract.HOST_ADMIN_FLAG) is True:
        out[role_contract.HOST_ADMIN_FLAG] = True
    return out


def written(res: dict, nid: str) -> bool:
    if not isinstance(res, dict) or not res.get("executed"):
        return False
    return any(isinstance(n, dict) and n.get("id") == nid for n in res.get("stored") or ())


def undo_concept(store, owner: str, nid: str) -> str | None:
    from . import graph_edit
    try:
        out = graph_edit.delete_node(nid, owner=owner, store=store)
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
        print(f"[type_ratify] undo failed for {nid} (owner={owner}): {err}", file=sys.stderr)
        return err
    if isinstance(out, dict) and out.get("executed") is False:
        err = str(out.get("error") or out.get("note") or "delete_node did not execute")
        print(f"[type_ratify] undo failed for {nid} (owner={owner}): {err}", file=sys.stderr)
        return err
    return None


def ratify(store, body: dict, *, origin: str, concept: dict | None = None) -> dict:
    if not str(body.get("name") or "").strip() or not str(body.get("owner") or "").strip():
        return {"executed": False, "error": "invalid_request", "note": "name and owner are required"}
    fragment = build(store, body)
    owner, did = fragment["owner"], fragment["nodes"][0]["id"]
    if concept is not None:
        fragment["nodes"].append(concept)
    res = frag.merge_fragment(fragment, store=store, authored=True, read_back=True,
                              ratify_origin=origin)
    if store is not None and not written(res, did):
        undo_err = None
        if concept is not None and written(res, concept["id"]):
            undo_err = undo_concept(store, owner, concept["id"])
        reasons = [w for w in res.get("warnings") or [] if isinstance(w, str)]
        if undo_err:
            reasons.append(f"undo_failed: {undo_err}")
            return {**res, "executed": False, "partial": True, "error": "ratify_refused", "type": None,
                    "note": (f"the type decision was not written and undoing {concept['id']} failed "
                             f"({undo_err}); delete {concept['id']} or retry ratify to repair"),
                    "reasons": reasons,
                    "undo_failed": True,
                    "undo_error": undo_err,
                    "repair_needed": {"action": "delete_node", "node_id": concept["id"], "reason": undo_err}}
        return {**res, "executed": False, "partial": True, "error": "ratify_refused", "type": None,
                "note": "the type decision was not written, so nothing was ratified and nothing was left behind",
                "reasons": reasons}
    res["type"] = None
    return res
