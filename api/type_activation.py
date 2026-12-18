# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime

from store import entity_types, pkns

from . import node_schema
from . import type_contract as tc
from . import write_required

CREATED_PREFIX = "record:type-created-"
PROPOSAL_PREFIX = "record:type-proposal-"
PERSON, AGENT = "person", "agent"
TBOX = "tbox"
RETIRED_NOTE = "retired_type:"
RETIRED_WRITE_REFUSED = "retired_type_write_refused:"
CLASS_REFS = ("disjoint_with", "domain", "range")
RELATION_REFS = ("inverse_of", "sub_relation_of")


def record_id(name: str, kind: str) -> str:
    return CREATED_PREFIX + ("relation-" if kind == "edge" else "") + tc.slug(name)


def concept_of(name: str, kind: str) -> str:
    return tc.relation_id(name) if kind == "edge" else tc.type_id(name)


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def path_of(arrival: str, origin) -> str:
    head = str(arrival or "").split(":", 1)[0].strip()
    if head:
        return head
    return PERSON if origin in tc.RATIFY_ORIGINS else AGENT


def read(store, owner: str) -> dict:
    rows = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id STARTS WITH $p "
                     "RETURN r.record_id AS id, r.props AS p",
                     {"o": owner, "p": pkns.key(owner, CREATED_PREFIX)}) or []
    out = {}
    for r in rows:
        props = tc._props(r.get("p"))
        target = str(props.get("activates") or "")
        if tc.is_vocab_id(target):
            out[target] = props
    return out


def _canon(value) -> str:
    text = pkns.strip(str(value or "").strip()).strip()
    low = text.lower()
    for prefix in (tc.TYPE_PREFIX, tc.RELATION_PREFIX):
        if low.startswith(prefix):
            name = tc.slug(text[len(prefix):])
            return prefix + name if name else ""
    return ""


def _targets(rid: str, props: dict) -> set:
    raw = props.get("activates")
    out = {_canon(v) for v in (raw if isinstance(raw, list) else [raw])} - {""}
    if out:
        return out
    tail = rid[len(CREATED_PREFIX):]
    out = {tc.type_id(tail)}
    if tail.lower().startswith("relation-"):
        out.add(tc.relation_id(tail[len("relation-"):]))
    return {c for c in out if tc.is_vocab_id(c)}


def refusals(store, owner: str, nodes: list, restore=frozenset()) -> dict:
    sent: dict = {}
    for n in nodes:
        rid = pkns.strip(str(n.get("id") or "").strip()) if isinstance(n, dict) else ""
        if rid.startswith(CREATED_PREFIX) and rid not in restore and n.get("props") is not None:
            props = tc._props(n.get("props"))
            if not tc._ended(props.get("valid_until")):
                sent.setdefault(rid, []).append(props)
    if not sent or store is None or not owner:
        return {}
    rows = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id STARTS WITH $p "
                     "RETURN r.record_id AS id, r.props AS p",
                     {"o": owner, "p": pkns.key(owner, CREATED_PREFIX)}) or []
    own: dict = {}
    final: dict = {}
    for r in rows:
        rid, old = tc._id(r.get("id")), tc._props(r.get("p"))
        if tc._ended(old.get("valid_until")):
            own[rid] = old
        target = str(old.get("activates") or "")
        if tc.is_vocab_id(target):
            final[target] = old
    retired: dict = {}
    for target, old in final.items():
        if tc._ended(old.get("valid_until")) and _canon(target):
            retired.setdefault(_canon(target), old)
    out = {}
    for rid, many in sent.items():
        hit = own.get(rid)
        if hit is None:
            hit = next((retired[c] for props in many for c in sorted(_targets(rid, props)) if c in retired), None)
        if hit is None:
            continue
        what = "relation" if hit.get("kind") == "relation" else "type"
        name = str(hit.get("name") or hit.get("activates") or rid)
        out[rid] = (f"{RETIRED_WRITE_REFUSED} {what} {name!r} was retired on "
                    f"{hit.get('valid_until')}; writing {rid} without an ended valid_until would bring it back, "
                    f"so this write was refused. A retired name comes back only through "
                    f"type_activation.restore() (the undo merge path).")
    return out


def stamp(store, owner: str) -> tuple:
    rows = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id STARTS WITH $p "
                     "RETURN count(r) AS n, max(r.updated_at) AS u, sum(r.rev) AS r",
                     {"o": owner, "p": pkns.key(owner, CREATED_PREFIX)}) or [{}]
    return rows[0].get("n"), rows[0].get("u"), rows[0].get("r")


def _closed(store, owner: str) -> set:
    rows = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id STARTS WITH $p "
                     "RETURN r.props AS p", {"o": owner, "p": pkns.key(owner, PROPOSAL_PREFIX)}) or []
    out = set()
    for r in rows:
        p = tc._props(r.get("p"))
        if p.get("status") == "rejected" and p.get("name"):
            out.add(concept_of(str(p["name"]), str(p.get("kind") or "node")))
    return out


def _decided(store, owner: str) -> set:
    rows = store.run("MATCH (d:Decision)-[:ABOUT]->(c:Concept) WHERE d.owner_id = $o AND c.owner_id = $o "
                     "AND d.decision_id STARTS WITH $d RETURN c.concept_id AS c",
                     {"o": owner, "d": pkns.key(owner, tc.DECISION_PREFIX)}) or []
    return {tc._id(r.get("c")) for r in rows}


def _concepts(store, owner: str) -> dict:
    out = {}
    for prefix in (tc.TYPE_PREFIX, tc.RELATION_PREFIX):
        rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id STARTS WITH $p "
                         "RETURN c.concept_id AS id, c.props AS p", {"o": owner, "p": pkns.key(owner, prefix)}) or []
        for r in rows:
            out[tc._id(r.get("id"))] = tc._props(r.get("p"))
    return out


def node(name: str, kind: str, *, path: str, first_use: str, owner: str, at: str) -> dict:
    cid = concept_of(name, kind)
    what = "relation" if kind == "edge" else "type"
    props = {"name": name, "kind": what, "activates": cid, "path": path, "first_use": first_use,
             "space": owner, "first_seen": at, "valid_from": at[:10], "status": "active",
             "source": f"first use, {at[:10]}"}
    rec = {"id": record_id(name, kind), "type": "record", "title": f"New {what} {name}", "props": props}
    if write_required.strict():
        rec["valid_from"] = at[:10]
    return rec


def _concept_node(name: str, kind: str, at: str, path: str) -> dict:
    out = {"id": concept_of(name, kind), "type": "concept", "title": name,
           "props": {"name": name, "definition": name, "scope": "theme", "provenance": path,
                     "source": f"first use, {at[:10]}", "first_seen": at, "last_arrival": at,
                     "arrived_via": [path]}}
    if write_required.strict():
        out["valid_from"] = at[:10]
    return out


def uses(nodes: list, edges: list) -> list:
    out: list = []
    seen: set = set()
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "").strip()
        ntype = str(n.get("type") or "").strip()
        if ntype and ntype not in node_schema.NODE_MAP:
            for t in entity_types.members(n.get("types") if isinstance(n.get("types"), list) else [], ntype):
                if t in node_schema.NODE_MAP or not tc.slug(t):
                    continue
                key = ("node", tc.type_id(t))
                if key not in seen:
                    seen.add(key)
                    out.append((t, "node", nid))
    for e in edges:
        et = tc.open_relation(e)
        if not et or not tc.slug(et):
            continue
        key = ("edge", tc.relation_id(et))
        if key not in seen:
            seen.add(key)
            out.append((et, "edge", f"{str(e.get('from') or '').strip()}->{str(e.get('to') or '').strip()}"))
    return out


def _ref(value, kind: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    prefix = tc.RELATION_PREFIX if kind == "edge" else tc.TYPE_PREFIX
    v = value.strip()
    name = v[len(prefix):] if v.startswith(prefix) else v
    return "" if v.startswith("concept:") and not v.startswith(prefix) else name


def _refs(raw, kind: str) -> list:
    raw = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [n for n in (_ref(v, kind) for v in raw) if tc.slug(n)]


def defines(nodes: list, edges: list) -> list:
    out: list = []
    seen: set = set()

    def add(name: str, kind: str, first: str, direct: bool) -> None:
        if kind == "node" and name in node_schema.NODE_MAP:
            return
        key = concept_of(name, kind)
        if key not in seen:
            seen.add(key)
            out.append((name, kind, first, direct))

    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "").strip()
        if not tc.is_vocab_id(nid):
            continue
        kind = "edge" if tc.is_relation_id(nid) else "node"
        props = n.get("props") if isinstance(n.get("props"), dict) else {}
        if props.get("starter") is True or props.get("template"):
            continue
        own = str(props.get("name") or "").strip()
        add(own if own and concept_of(own, kind) == nid else _ref(nid, kind), kind, nid, True)
        for key in CLASS_REFS:
            for name in _refs(props.get(key), "node"):
                add(name, "node", nid, False)
        if kind == "edge":
            for key in RELATION_REFS:
                for name in _refs(props.get(key), "edge"):
                    add(name, "edge", nid, False)
    for e in edges:
        if not isinstance(e, dict) or str(e.get("type") or "").strip() != "inherits_from":
            continue
        to = str(e.get("to") or "").strip()
        if tc.is_type_id(to):
            add(_ref(to, "node"), "node", f"{str(e.get('from') or '').strip()}->{to}", False)
    return out


def state(store, owner: str, nodes: list | None = None, edges: list | None = None):
    if store is None or not owner or (nodes is not None and not uses(nodes, edges or [])
                                      and not defines(nodes, edges or [])):
        return None
    return read(store, owner), _decided(store, owner), _closed(store, owner), _concepts(store, owner)


def activate(store, nodes: list, edges: list, *, owner: str, path: str, sent=None, before=None, asked=None,
             check_similar: bool = True) -> tuple[list, list, set]:
    wanted = [(name, kind, first, path, False) for name, kind, first in uses(nodes, edges)]
    taken = {concept_of(w[0], w[1]) for w in wanted}
    if store is None or not owner:
        return nodes, [], set()
    if sent is None:
        sent = {str(n.get("id") or "").strip() for n in nodes if isinstance(n, dict)}
    if not any(tc.is_type_decision(i) for i in (sent if asked is None else set(sent) | set(asked))):
        wanted += [(name, kind, first, TBOX, direct) for name, kind, first, direct in defines(nodes, edges)
                   if direct or concept_of(name, kind) not in taken]
    if not wanted:
        return nodes, [], set()
    created, decided, closed, concepts = before or state(store, owner)
    created = dict(created)
    synonyms = {tc.slug(s) for k, p in concepts.items() if k in decided or k in created
                for s in (p.get("synonyms") or []) if isinstance(s, str)}
    known_node = {
        k[len(tc.TYPE_PREFIX):]
        for k in (set(created) | decided)
        if tc.is_type_id(k)
    }
    known_edge = {
        k[len(tc.RELATION_PREFIX):]
        for k in (set(created) | decided)
        if tc.is_relation_id(k)
    }
    nearest_cache: dict[tuple[str, str], list[str]] = {}
    at = now()
    extra: list = []
    notes: list = []
    done: set = set()
    for name, kind, first, how, direct in wanted:
        cid = concept_of(name, kind)
        if cid in done and not direct:
            continue
        done.add(cid)
        if direct and cid in created and tc._ended(created[cid].get("valid_until")):
            what = "relation" if kind == "edge" else "type"
            notes.append(f"{RETIRED_NOTE} {what} {name!r} was retired on {created[cid].get('valid_until')} and stays "
                         f"retired; this write kept its Concept but did not reactivate it. Its record is "
                         f"{record_id(str(created[cid].get('name') or name), kind)}.")
            continue
        if cid in created or cid in decided or cid in closed or tc.slug(name) in synonyms:
            continue
        rec = node(name, kind, path=how, first_use=first, owner=owner, at=at)
        if how == TBOX:
            rec["props"]["source"] = f"TBox write, {at[:10]}"
        if cid not in concepts and cid not in sent:
            extra.append(_concept_node(name, kind, at, how))
        extra.append(rec)
        created[cid] = rec["props"]
        slug = tc.slug(name)
        pool = known_edge if kind == "edge" else known_node
        close: list[str] = []
        if check_similar and pool:
            ckey = (kind, slug)
            if ckey not in nearest_cache:
                nearest_cache[ckey] = [k for k in tc.nearest(name, sorted(pool - {slug})) if k != slug]
            close = nearest_cache[ckey]
        pool.add(slug)
        what = "relation" if kind == "edge" else "type"
        notes.append(f"new_type: {what} {name!r} is new in this space and active from now; its creation is "
                     f"recorded as {rec['id']}" + (f". Similar: {', '.join(close)}" if close else "") + ".")
    return nodes + extra, notes, {str(n["id"]) for n in extra}


def extra_nodes(merged: list, nodes: list) -> list:
    return merged[len(nodes):]


def migrate(store, owner: str, *, day: str | None = None) -> dict:
    from . import type_review, type_vocab
    rows = [r for r in type_review.review(store, owner)["rows"] if r.get("status") == "pending"]
    if not rows:
        return {"activated": 0}
    ended = {k for k, p in read(store, owner).items() if tc._ended(p.get("valid_until"))}
    rows = [r for r in rows if concept_of(str(r.get("name") or ""), str(r.get("kind") or "node")) not in ended]
    if not rows:
        return {"activated": 0}
    concepts = _concepts(store, owner)
    today = day or datetime.date.today().isoformat()
    nodes: list = []
    for r in rows:
        name, kind = str(r.get("name") or ""), str(r.get("kind") or "node")
        paths = [p.split(":", 1)[0] for p in r.get("paths") or [] if isinstance(p, str)]
        path = paths[0] if paths else "migration"
        at = str(r.get("first_seen") or "") or today
        cid = concept_of(name, kind)
        if cid not in concepts:
            nodes.append(_concept_node(name, kind, at, path))
        rec = node(name, kind, path=path, first_use=cid, owner=owner, at=at)
        rec["props"]["migrated"] = True
        rec["props"]["source"] = f"activated by the first-use migration, {today}"
        nodes.append(rec)
    res = type_vocab._write(store, owner, nodes, [], origin=tc.SYSTEM_MIGRATION)
    return {"activated": len(rows), "partial": bool(res.get("partial"))}


def owners(store) -> list:
    out: set = set()
    for q, p in (("MATCH (c:Concept) WHERE c.concept_id CONTAINS $p RETURN DISTINCT c.owner_id AS o", "concept:type."),
                 ("MATCH (c:Concept) WHERE c.concept_id CONTAINS $p RETURN DISTINCT c.owner_id AS o",
                  "concept:relation."),
                 ("MATCH (r:Record) WHERE r.record_id CONTAINS $p RETURN DISTINCT r.owner_id AS o", PROPOSAL_PREFIX),
                 ("MATCH (e:Entity) WHERE NOT e.type IN $b RETURN DISTINCT e.owner_id AS o", "")):
        for r in store.run(q, {"p": p} if p else {"b": list(node_schema.NODE_MAP)}) or []:
            if r.get("o"):
                out.add(str(r["o"]))
    return sorted(out)


def migrate_all(store, *, log=None) -> dict:
    out = {"owners": 0, "activated": 0, "failed": 0}
    if store is None:
        return out
    for owner in owners(store):
        try:
            step = migrate(store, owner)
        except Exception as exc:  # noqa: BLE001
            out["failed"] += 1
            if log:
                log(f"activation failed: {type(exc).__name__}: {exc}")
            continue
        if step["activated"]:
            out["owners"] += 1
            out["activated"] += step["activated"]
    return out


def _set(store, owner: str, name: str, kind: str, *, until: str | None) -> bool:
    from . import type_vocab
    props = read(store, owner).get(concept_of(name, kind))
    if props is None:
        return False
    props = dict(props)
    if until:
        props["valid_until"] = until
        props["status"] = "retired"
    else:
        props.pop("valid_until", None)
        props["status"] = "active"
    what = "relation" if kind == "edge" else "type"
    rid = record_id(name, kind)
    row = {"id": rid, "type": "record", "title": f"New {what} {name}", "props": props}
    if write_required.strict():
        row["valid_from"] = str(props.get("valid_from") or datetime.date.today().isoformat())
    res = type_vocab._write(store, owner, [row], [], restore=() if until else (rid,))
    return not res.get("partial")


def retire(store, owner: str, name: str, kind: str, *, day: str | None = None) -> bool:
    return _set(store, owner, name, kind, until=day or datetime.date.today().isoformat())


def restore(store, owner: str, name: str, kind: str) -> bool:
    return _set(store, owner, name, kind, until=None)
