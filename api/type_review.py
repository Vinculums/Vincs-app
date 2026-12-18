# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json

from store import pkns

from . import node_schema
from . import type_activation
from . import type_cache
from . import type_contract as tc
from .type_ratify import person_source
from .type_vocab import STATUS_PROPOSED

PERSON, SYNC, PACK, IMPORT, TEMPLATE = "person", "sync", "pack", "import", "template"
MERGE_PREFIX = tc.DECISION_PREFIX + "merge-"
UNDO_PREFIX = tc.DECISION_PREFIX + "unmerge-"
NEW_DAYS = 30


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def arrival(kind: str, ref: str = "") -> str:
    ref = str(ref or "").strip()
    return f"{kind}:{ref}" if ref else kind


def stamp_arrivals(store, fragment: dict, path: str) -> None:
    if store is None or not isinstance(fragment, dict):
        return
    owner = str(fragment.get("owner") or "").strip()
    nodes = [n for n in fragment.get("nodes") or [] if isinstance(n, dict)
             and tc.is_vocab_id(str(n.get("id") or "").strip())]
    if not owner or not nodes:
        return
    try:
        rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id IN $ids "
                         "RETURN c.concept_id AS id, c.props AS p",
                         {"o": owner, "ids": [pkns.key(owner, str(n["id"]).strip()) for n in nodes]}) or []
    except Exception:  # noqa: BLE001
        rows = []
    have = {tc._id(r.get("id")): tc._props(r.get("p")) for r in rows}
    at = now()
    for n in nodes:
        old = have.get(str(n["id"]).strip(), {})
        props = dict(n.get("props") or {})
        known = {p for p in (old.get("arrived_via") or []) if isinstance(p, str)}
        if not path and not known:
            continue
        if old and (not path or path in known):
            props["arrived_via"] = sorted(known)
            for key in ("first_seen", "last_arrival"):
                if old.get(key):
                    props[key] = str(old[key])
                else:
                    props.pop(key, None)
        else:
            props["arrived_via"] = sorted(known | {path})
            props["first_seen"] = str(old.get("first_seen") or at)
            props["last_arrival"] = at
        props.pop("last_seen", None)
        n["props"] = props


def _proposals(store, owner: str) -> dict:
    from . import type_vocab
    return type_vocab._proposals(store, owner)


def _usage(store, owner: str) -> tuple[dict, dict]:
    nodes: dict = {}
    for r in store.run("MATCH (e:Entity) WHERE e.owner_id = $o "
                       "RETURN e.type AS t, e.types AS ts, e.created AS c, e.updated_at AS u", {"o": owner}) or []:
        for t in type_contract_members(r.get("ts"), r.get("t")):
            _count(nodes, t, r)
    rels: dict = {}
    try:
        rows = store.run("MATCH (a:Entity)-[r:TYPED]->(b) WHERE a.owner_id = $o "
                         "RETURN r.type AS t, r.created AS c, '' AS u", {"o": owner}) or []
    except Exception:  # noqa: BLE001
        rows = []
    for r in rows:
        if str(r.get("t") or "").strip():
            _count(rels, str(r["t"]).strip(), r)
    return nodes, rels


def type_contract_members(types, type_) -> list[str]:
    from store import entity_types
    return [t for t in entity_types.members(types if isinstance(types, list) else [], type_)
            if t not in node_schema.NODE_MAP]


def _count(into: dict, name: str, row: dict) -> None:
    slot = into.setdefault(name, {"n": 0, "first": "", "last": ""})
    slot["n"] += 1
    for when in (str(row.get("c") or ""), str(row.get("u") or "")):
        if when and (not slot["first"] or when < slot["first"]):
            slot["first"] = when
        if when > slot["last"]:
            slot["last"] = when


def since(days: int) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat()


def review(store, owner: str, *, days: int = NEW_DAYS) -> dict:
    if store is None or not owner:
        return {"count": 0, "rows": []}
    cached = type_cache.read(store, owner)
    tax = type_cache.taxonomy(store, owner)
    decided = type_activation._decided(store, owner)
    created = {k: v for k, v in cached.created.items()
               if str(v.get("first_seen") or "") >= since(days) and k not in decided}
    ratified = (set(tax.types) | set(tax.relations)) - set(created)
    synonyms = {tc.slug(s): k for k in ratified for s in (cached.concepts.get(k, {}).get("synonyms") or [])
                if isinstance(s, str)}
    known = {"node": sorted(k[len(tc.TYPE_PREFIX):] for k in ratified if tc.is_type_id(k)),
             "edge": sorted(k[len(tc.RELATION_PREFIX):] for k in ratified if tc.is_relation_id(k))}
    rows: dict = {}

    def row(name: str, kind: str) -> dict | None:
        cid = tc.relation_id(name) if kind == "edge" else tc.type_id(name)
        if not tc.slug(name) or cid in ratified or synonyms.get(tc.slug(name)) in ratified:
            return None
        return rows.setdefault(cid, {"id": cid, "name": name, "kind": kind, "paths": [], "first_seen": "",
                                     "last_seen": "", "entities": 0, "nearest": [], "rejected_before": False,
                                     "starter": False, "status": "active" if cid in created else "pending",
                                     "created_by_path": "", "first_use": "", "record": "", "similar_to": []})

    def seen(r: dict, first: str, last: str) -> None:
        if first and (not r["first_seen"] or first < r["first_seen"]):
            r["first_seen"] = first
        if last > r["last_seen"]:
            r["last_seen"] = last

    for cid, props in cached.concepts.items():
        kind = "edge" if tc.is_relation_id(cid) else "node"
        prefix = tc.RELATION_PREFIX if kind == "edge" else tc.TYPE_PREFIX
        r = row(str(props.get("name") or cid[len(prefix):]), kind)
        if r is None:
            continue
        r["paths"] = sorted({*r["paths"], *[p for p in props.get("arrived_via") or [] if isinstance(p, str)]})
        if props.get("starter") is True or props.get("template"):
            r["starter"] = True
            r["paths"] = sorted({*r["paths"], TEMPLATE})
        seen(r, str(props.get("first_seen") or ""), str(props.get("last_arrival") or props.get("first_seen") or ""))
    for cid, props in created.items():
        kind = "edge" if tc.is_relation_id(cid) else "node"
        r = row(str(props.get("name") or ""), kind)
        if r is None:
            continue
        if tc._ended(props.get("valid_until")):
            r["status"] = "retired"
        r["created_by_path"] = str(props.get("path") or "")
        r["first_use"] = str(props.get("first_use") or "")
        r["record"] = type_activation.record_id(r["name"], kind)
        r["paths"] = sorted({*r["paths"], *([r["created_by_path"]] if r["created_by_path"] else [])})
        seen(r, str(props.get("first_seen") or ""), str(props.get("first_seen") or ""))
    used_nodes, used_rels = _usage(store, owner)
    for kind, used in (("node", used_nodes), ("edge", used_rels)):
        for name, slot in used.items():
            r = row(name, kind)
            if r is not None:
                r["entities"] += slot["n"]
                seen(r, slot["first"], slot["last"])
    proposals = _proposals(store, owner)
    for props in proposals.values():
        name, kind = str(props.get("name") or ""), str(props.get("kind") or "node")
        if props.get("status") == STATUS_PROPOSED and name:
            r = row(name, kind)
            if r is not None:
                r["paths"] = sorted({*r["paths"], PERSON})
    merges = {str(p.get("merged_from") or ""): d for d, p in tc.load(store, owner).decisions.items()
              if d.startswith(MERGE_PREFIX) and tc.valid_at(p, datetime.date.today().isoformat())}
    out = []
    for cid, r in rows.items():
        closed = proposals.get(_proposal_id(r["name"], r["kind"])) or {}
        if closed.get("status") == "rejected":
            gone = str(closed.get("rejected_at") or closed.get("valid_until") or "")
            if not r["last_seen"] or r["last_seen"] <= gone:
                continue
            r["rejected_before"] = True
        elif closed.get("status") in ("merged", "renamed") and not r["entities"] and cid not in cached.concepts:
            continue
        r["nearest"] = [k for k in tc.nearest(r["name"], known[r["kind"]]) if k != tc.slug(r["name"])]
        r["similar_to"] = similar(r["name"], r["kind"], known[r["kind"]], synonyms)
        r["count"] = r["entities"]
        if closed.get("status") in ("merged", "renamed"):
            r["status"] = str(closed["status"])
        if r["kind"] == "node" and r["name"] in merges:
            r["merge_decision"] = merges[r["name"]]
            r["status"] = "merged"
        out.append(r)
    out.sort(key=lambda r: (r["kind"], r["name"].lower()))
    return {"count": len(out), "rows": out}


def similar(name: str, kind: str, known: list, synonyms: dict) -> list:
    me = tc.slug(name)
    out = []
    hit = synonyms.get(me)
    if hit:
        out.append({"name": hit.split(".", 1)[-1], "why": "synonym"})
    for k in known:
        if k != me and _distance(me, k) <= max(1, min(len(me), len(k)) // 4) \
                and all(o["name"] != k for o in out):
            out.append({"name": k, "why": "spelling"})
    return out[:tc.NEAREST]


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _proposal_id(name: str, kind: str) -> str:
    from . import type_vocab
    return type_vocab.proposal_id(name, kind)


def count(store, owner: str) -> int:
    return sum(1 for r in review(store, owner)["rows"] if r["status"] in ("active", "pending"))


def _entities_of(store, owner: str, name: str) -> list[dict]:
    rows = store.run("MATCH (e:Entity) WHERE e.owner_id = $o "
                     "RETURN e.entity_id AS id, e.type AS t, e.types AS ts, e.rev AS rev", {"o": owner}) or []
    return [r for r in rows if name == str(r.get("t") or "") or name in (r.get("ts") or [])]


def _set_types(store, owner: str, nid: str, rev, main: str, types: list) -> None:
    from . import revstamp
    st = revstamp.make_stamp(store, {"rev": rev, "owner": owner})
    store.run("MATCH (e:Entity) WHERE e.entity_id = $id AND e.owner_id = $o "
              "SET e.type = $t, e.types = $ts, e.updated_at = $ua, e.rev = $rev, e.sync_seq = $seq",
              {"id": pkns.key(owner, nid), "o": owner, "t": main, "ts": types,
               "ua": st["updated_at"], "rev": st["rev"], "seq": st["sync_seq"]})


def _retype(store, owner: str, rows: list[dict], old: str, new: str) -> list[dict]:
    before = []
    for r in rows:
        prev_types = [t for t in (r.get("ts") or []) if isinstance(t, str)]
        types = [new if t == old else t for t in prev_types]
        types = [t for i, t in enumerate(types) if t and t not in types[:i]]
        main = new if str(r.get("t") or "") == old else str(r.get("t") or "")
        nid = tc._id(r.get("id"))
        _set_types(store, owner, nid, r.get("rev"), main, types)
        before.append({"id": nid, "type": str(r.get("t") or ""), "types": prev_types})
    return before


def merge_id(from_name: str, into: str) -> str:
    return f"{MERGE_PREFIX}{tc.slug(from_name)}-into-{tc.slug(into)}"


def merge(store, owner: str, from_name: str, into: str, *, why: str, decided_by: str, origin,
          host_admin: bool = False, day: str | None = None) -> dict:
    from . import type_vocab
    day = day or datetime.date.today().isoformat()
    if not str(why or "").strip():
        return {"executed": False, "error": "why_required"}
    target = tc.type_id(into)
    tax = type_cache.taxonomy(store, owner)
    if target not in tax.types:
        return {"executed": False, "error": "merge_target_not_ratified",
                "note": f"{into!r} is not a ratified class in this space"}
    if tc.type_id(from_name) == target:
        return {"executed": False, "error": "merge_into_itself"}
    entities = _entities_of(store, owner, from_name)
    did = merge_id(from_name, into)
    props = {"decided_by": decided_by, "why": why, "valid_from": day, "action": "merge_type",
             "merged_from": from_name, "merged_into": into,
             "retyped": json.dumps(sorted(tc._id(r.get("id")) for r in entities)),
             "before": json.dumps([{"id": tc._id(r.get("id")), "type": str(r.get("t") or ""),
                                    "types": [t for t in (r.get("ts") or []) if isinstance(t, str)]}
                                   for r in entities]),
             "source": person_source(decided_by, day, why)}
    concept = dict(tax.definitions.get(target) or {})
    concept["synonyms"] = sorted({*(s for s in concept.get("synonyms") or [] if isinstance(s, str)), from_name}
                                 - {concept.get("name") or into})
    nodes = [{"id": did, "type": "decision", "title": f"Merge type {from_name} into {into}", "props": props},
             {"id": target, "type": "concept", "title": str(concept.get("name") or into), "props": concept}]
    res = type_vocab._write(store, owner, nodes, [{"from": did, "to": target, "type": "about"}], origin=origin, host_admin=host_admin)
    if res.get("partial") or res.get("error") or res.get("executed") is False:
        return {"executed": False, "error": res.get("error") or "merge_refused", "warnings": res.get("warnings") or []}
    n = len(_retype(store, owner, entities, from_name, into))
    type_vocab.close_proposal(store, owner, from_name, "node", status="merged", day=day)
    type_activation.retire(store, owner, from_name, "node", day=day)
    return {"executed": True, "decision": did, "retyped": n, "from": from_name, "into": into}


def undo_merge(store, owner: str, decision: str, *, why: str, decided_by: str, origin,
               host_admin: bool = False, day: str | None = None) -> dict:
    from . import type_vocab
    day = day or datetime.date.today().isoformat()
    vocab = tc.load(store, owner)
    props = vocab.decisions.get(decision)
    if not decision.startswith(MERGE_PREFIX) or props is None:
        return {"executed": False, "error": "no_such_merge"}
    if not tc.valid_at(props, day) and tc._ended(props.get("valid_until")):
        return {"executed": False, "error": "merge_already_undone"}
    old, into = str(props.get("merged_from") or ""), str(props.get("merged_into") or "")
    try:
        before = {str(b.get("id")): b for b in json.loads(props.get("before") or "[]") if isinstance(b, dict)}
    except ValueError:
        before = {}
    target = tc.type_id(into)
    concept = dict(vocab.props.get(target) or {})
    concept["synonyms"] = [s for s in concept.get("synonyms") or [] if s != old]
    uid = UNDO_PREFIX + decision[len(MERGE_PREFIX):]
    nodes = [{"id": uid, "type": "decision", "title": f"Undo merge of type {old} into {into}",
              "props": {"decided_by": decided_by, "why": why, "valid_from": day, "action": "unmerge_type",
                        "source": person_source(decided_by, day, why)}},
             {"id": decision, "type": "decision", "title": f"Merge type {old} into {into}",
              "props": {**props, "valid_until": day}},
             {"id": target, "type": "concept", "title": str(concept.get("name") or into), "props": concept}]
    edges = [{"from": uid, "to": decision, "type": "supersedes", "evidence": f"undo merge {old} into {into}"},
             {"from": uid, "to": target, "type": "about"}]
    res = type_vocab._write(store, owner, nodes, edges, origin=origin, host_admin=host_admin)
    if res.get("partial") or res.get("error") or res.get("executed") is False:
        return {"executed": False, "error": res.get("error") or "undo_refused", "warnings": res.get("warnings") or []}
    restored = 0
    for r in _entities_of(store, owner, into):
        b = before.get(tc._id(r.get("id")))
        if b is None:
            continue
        _set_types(store, owner, tc._id(r.get("id")), r.get("rev"), str(b.get("type") or ""),
                   [t for t in b.get("types") or [] if isinstance(t, str)])
        restored += 1
    type_activation.restore(store, owner, old, "node")
    return {"executed": True, "decision": uid, "restored": restored, "from": into, "into": old}
