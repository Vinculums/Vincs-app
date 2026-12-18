from __future__ import annotations

import json
from typing import Any

from store import pkns
from store.querybase import _props_to_obj

READ_ONLY = "token_mirror_read_only"
KEYS = ("dtcg", "code_ref")
MAX_NAMED = 20
IMPORT_HINT = "vinc topic import --dtcg <resolver.json> --topic {topic} --update"


def canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def mirror_keys(stored: dict, sent: Any) -> list[str]:
    if not isinstance(stored.get("dtcg"), dict):
        return []
    sent = sent if isinstance(sent, dict) else {}
    return [key for key in KEYS if key in stored and canon(stored[key]) != canon(sent.get(key))]


def holds(props: Any) -> bool:
    return isinstance(_props_to_obj(props).get("dtcg"), dict)


def stored_mirrors(store, ids: list[str], owner: str, *, owner_explicit: bool) -> dict[str, dict]:
    if not ids:
        return {}
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = "n.concept_id IN $ids AND n.props CONTAINS '\"dtcg\"'"
    if owner_explicit:
        where += " AND n.owner_id = $owner"
        params["owner"] = owner
    rows = store.run(f"MATCH (n:Concept) WHERE {where} "
                     "RETURN n.concept_id AS id, n.props AS props, n.domain AS domain", params)
    out: dict[str, dict] = {}
    for row in rows or []:
        props = _props_to_obj(row.get("props"))
        if isinstance(props.get("dtcg"), dict):
            out[pkns.strip(str(row.get("id") or ""))] = {"props": props, "topic": str(row.get("domain") or "")}
    return out


def _describe(nid: str, mirror: dict, keys: list[str]) -> dict:
    dtcg = mirror["props"]["dtcg"]
    ref = str(mirror["props"].get("code_ref") or "")
    return {"id": nid, "topic": mirror["topic"], "keys": keys,
            "path": dtcg.get("path") or "", "file": ref.partition("#")[0]}


def _body(blocked: list[dict], what: str) -> dict:
    first = blocked[0]
    command = IMPORT_HINT.format(topic=first["topic"] or "<topic>")
    where = first["file"] or "the token file"
    if what == "merge":
        reason = ("is part of a read-only mirror of a design token file, and a merge would drop or move its "
                  "token. Change the token in " + where + " and run " + command
                  + "; add --retire-missing to end a token the file no longer has.")
    else:
        reason = ("is part of a read-only mirror of a design token file: props.dtcg and props.code_ref change "
                  "only when the file changes. Edit " + where + ", then run " + command
                  + ". Other props of the node stay editable (send props_patch with only those keys).")
    names = ", ".join(item["id"] for item in blocked[:MAX_NAMED])
    more = f" and {len(blocked) - MAX_NAMED} more" if len(blocked) > MAX_NAMED else ""
    return {"executed": False, "error": READ_ONLY,
            "note": f"{names}{more} {reason} Nothing was written.",
            "nodes": blocked[:MAX_NAMED], "node_count": len(blocked), "next": command}


def refusal(store, nodes: Any, owner: str, *, owner_explicit: bool) -> dict | None:
    sent: list[tuple[str, Any]] = []
    for node in nodes if isinstance(nodes, list) else []:
        if not isinstance(node, dict) or node.get("props") is None:
            continue
        nid = str(node.get("id") or "").strip()
        if nid.startswith("concept:"):
            sent.append((nid, node["props"]))
    if not sent:
        return None
    found = stored_mirrors(store, sorted({nid for nid, _ in sent}), owner, owner_explicit=owner_explicit)
    if not found:
        return None
    blocked: dict[str, dict] = {}
    for nid, props in sent:
        mirror = found.get(nid)
        keys = mirror_keys(mirror["props"], props) if mirror else []
        if keys:
            kept = blocked.setdefault(nid, _describe(nid, mirror, []))
            kept["keys"] = sorted({*kept["keys"], *keys})
    return _body(list(blocked.values()), "props") if blocked else None


def merge_refusal(store, ids: list[str], owner: str | None) -> dict | None:
    found = stored_mirrors(store, ids, owner or "", owner_explicit=bool(owner))
    if not found:
        return None
    return _body([_describe(nid, mirror, list(KEYS)) for nid, mirror in sorted(found.items())], "merge")
