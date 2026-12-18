# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import os

from . import fragment as frag
from . import node_schema
from . import revstamp
from . import syncmerge
from . import query as q
from store import entity_types, validity
from store import identifiers as ididx, pkns
from store import run_state
from store import embedded_schema as _es
from store.querybase import dialect_plan

CHUNK_BYTES = 3 * 1024 * 1024
CHUNK_ITEMS = 1000

_SEL_KEY = "selected_domains"

SYNC_FIELDS: dict[str, tuple[str, ...]] = node_schema.sync_fields_table()
_SYNC_TYPES = {"concept": "Concept", "episode": "Episode", "decision": "Decision",
               "record": "Record"}
_SYNC_LABELS = tuple(_SYNC_TYPES.values())
_SYNC_PK = {lbl: frag._NODE_MAP[t][1] for t, lbl in _SYNC_TYPES.items()}
ENTITY = "entity"
_ENTITY_LABEL, _ENTITY_PK = "Entity", "entity_id"
_SYNC_TYPES[ENTITY] = _ENTITY_LABEL
_ENTITY_SYNC_LABELS = (*_SYNC_LABELS, _ENTITY_LABEL)
_SYNC_PK_ALL = {**_SYNC_PK, _ENTITY_LABEL: _ENTITY_PK}
_ENTITY_LATE = ("types", "content_time", "valid_from", "valid_until")
SYNC_FIELDS = {**SYNC_FIELDS, _ENTITY_LABEL: ("title", "domain", "tags", "props", "entity_type", *_ENTITY_LATE)}
_TYPED_REL = "TYPED"
_TYPED_PAIRS: tuple[tuple[str, str, str, str], ...] = tuple(
    (sl, _SYNC_PK_ALL[sl], dl, _SYNC_PK_ALL[dl]) for sl, dl in _es._TYPED_PAIRS)
_ENTITY_CATCHUP = "entity-catchup"
_PULLED, _DONE = "pulled", "done"


def _label_pk(ntype: str) -> tuple[str, str]:
    if ntype == ENTITY:
        return _ENTITY_LABEL, _ENTITY_PK
    return frag._NODE_MAP.get(ntype) or (_ENTITY_LABEL, _ENTITY_PK)


def typed_marker(kind: str) -> str:
    return f"{_TYPED_REL}:{kind}"


def _entity_end(nid: str) -> bool:
    return q._seed_table(nid or "")[0] == _ENTITY_LABEL
_LATE_SYNC_FIELDS: dict[str, tuple[str, ...]] = {**node_schema.late_sync_fields_table(),
                                                   _ENTITY_LABEL: _ENTITY_LATE}
_DEFAULTED_EVIDENCE_RELS = frozenset((*_es._EVIDENCE_RELS, "ATTACHES_TO"))


def _physical(value) -> bool:
    return isinstance(value, str) and pkns.SEP in value


def _snapshot(label: str, node: dict) -> dict:
    snap: dict = {}
    for f in SYNC_FIELDS.get(label, ()):
        v = node.get(f)
        if f == "props":
            if isinstance(v, str):
                try:
                    v = json.loads(v) if v else {}
                except (TypeError, ValueError):
                    v = {}
            elif v is None:
                v = {}
        elif f == "tags" and v is None:
            v = []
        snap[f] = v
    return snap


def get_base(store, node_id: str, owner: str = "") -> dict | None:
    rows = store.run("MATCH (b:_SyncBase) WHERE b.node_id = $id "
                     "RETURN b.fields AS f, b.base_rev AS rev, b.base_updated_at AS ua",
                     {"id": pkns.key(owner, node_id)})
    if not rows:
        return None
    return {"fields": syncmerge.parse_base(rows[0].get("f")),
            "rev": int(rows[0].get("rev") or 0), "ua": rows[0].get("ua") or ""}


def set_base(store, node_id: str, label: str, fields: dict, rev: int, ua: str,
             owner: str = "") -> None:
    store.run("MERGE (b:_SyncBase {node_id: $id}) "
              "SET b.label = $l, b.fields = $f, b.base_rev = $rev, b.base_updated_at = $ua",
              {"id": pkns.key(owner, node_id), "l": label,
               "f": syncmerge.dump_base(fields),
               "rev": int(rev or 0), "ua": ua or ""})


def del_base(store, node_id: str, owner: str = "") -> None:
    store.run("MATCH (b:_SyncBase) WHERE b.node_id = $id DELETE b",
              {"id": pkns.key(owner, node_id)})


def get_tombstone(store, node_id: str, owner: str = "") -> dict | None:
    where = "t.node_id = $id" + (" AND t.owner_id = $owner" if owner else "")
    params = {"id": pkns.key(owner, node_id)}
    if owner:
        params["owner"] = owner
    rows = store.run(f"MATCH (t:_Tombstone) WHERE {where} "
                     "RETURN t.deleted_at AS da, t.rev AS rev", params)
    if not rows:
        return None
    return {"deleted_at": rows[0].get("da") or "", "rev": int(rows[0].get("rev") or 0)}


def _tombstone_owner(store, node_id: str, owner: str = "") -> str:
    rows = store.run("MATCH (t:_Tombstone) WHERE t.node_id = $id RETURN t.owner_id AS o",
                     {"id": pkns.key(owner, node_id)})
    return (rows[0].get("o") or "") if rows else ""


def put_tombstone(store, node_id: str, label: str, owner: str, deleted_at: str,
                  rev: int, *, removed: bool = True) -> bool:
    held = _tombstone_owner(store, node_id, owner)
    if held and owner and held != owner:
        return False
    if not removed:
        have = get_tombstone(store, node_id, owner)
        if have is not None and have["deleted_at"] == (deleted_at or ""):
            return True
    store.run("MERGE (t:_Tombstone {node_id: $id}) SET t.label = $l, t.owner_id = $o, "
              "t.deleted_at = $da, t.rev = $rev, t.sync_seq = $seq, t.origin = 'remote'",
              {"id": pkns.key(owner, node_id), "l": label, "o": owner,
               "da": deleted_at,
               "rev": int(rev), "seq": revstamp.next_seq(store, owner)})
    return True


def del_tombstone(store, node_id: str, owner: str = "") -> None:
    where = "t.node_id = $id" + (" AND t.owner_id = $owner" if owner else "")
    params = {"id": pkns.key(owner, node_id)}
    if owner:
        params["owner"] = owner
    store.run(f"MATCH (t:_Tombstone) WHERE {where} DELETE t", params)


def put_edge_tombstone(store, src: str, rel: str, dst: str, owner: str,
                       deleted_at: str, *, removed: bool = True) -> bool:
    k = pkns.ekey(owner, src, rel, dst)
    held = store.run("MATCH (t:_EdgeTombstone) WHERE t.ekey = $k "
                     "RETURN t.owner_id AS o, t.deleted_at AS da", {"k": k})
    if held and (held[0].get("o") or "") and owner and held[0].get("o") != owner:
        return False
    if (not removed and held and (held[0].get("o") or "") == (owner or "")
            and (held[0].get("da") or "") >= (deleted_at or "")):
        return True
    store.run("MERGE (t:_EdgeTombstone {ekey: $k}) SET t.src = $s, t.rel = $r, "
              "t.dst = $d, t.owner_id = $o, t.deleted_at = $da, t.sync_seq = $seq, "
              "t.origin = 'remote'",
              {"k": k, "s": src, "r": rel, "d": dst, "o": owner,
               "da": deleted_at, "seq": revstamp.next_seq(store, owner)})
    return True


def _edge_tombstones_delta_plan(*, owner: str, since: int, entity: bool = False,
                                only_entity: bool = False) -> q.QueryPlan:
    rels = sorted(q.SYNC_EDGE_RELS)
    typed = f"t.rel STARTS WITH '{_TYPED_REL}:'"
    if only_entity:
        where = ["t.owner_id = $owner", typed]
    else:
        where = ["t.owner_id = $owner", f"(t.rel IN {json.dumps(rels)} OR t.rel STARTS WITH 'ATTACHES_TO:'"
                 + (f" OR {typed})" if entity else ")")]
    params: dict = {"owner": owner}
    if since > 0:
        where.append("t.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (t:_EdgeTombstone) WHERE {' AND '.join(where)} "
        "RETURN t.src AS src, t.rel AS rel, t.dst AS dst, "
        "t.deleted_at AS deleted_at, t.sync_seq AS sync_seq ORDER BY t.sync_seq"
    )
    return q.QueryPlan("sync_edge_tombstones", cypher, params,
                       note="edge deletion markers for delta (S4 확장)")


def _tombstones_delta_plan(*, owner: str, since: int,
                           labels: tuple[str, ...] = _SYNC_LABELS) -> q.QueryPlan:
    where = ["t.owner_id = $owner", "t.label IN $labels"]
    params: dict = {"owner": owner, "labels": list(labels)}
    if since > 0:
        where.append("t.sync_seq > $since")
        params["since"] = since
    cypher = (f"MATCH (t:_Tombstone) WHERE {' AND '.join(where)} "
              "RETURN t.node_id AS node_id, t.label AS label, t.deleted_at AS deleted_at, "
              "t.rev AS rev, t.sync_seq AS sync_seq ORDER BY t.sync_seq")
    return q.QueryPlan("sync_tombstones", cypher, params, note="owner-scoped delete markers")


_HORIZON_KEY = "tombstone_horizon"


def get_tombstone_horizon(store) -> int:
    try:
        return int(revstamp.meta_get(store, _HORIZON_KEY, "0"))
    except (TypeError, ValueError):
        return 0


def set_tombstone_horizon(store, value: int) -> None:
    cur = get_tombstone_horizon(store)
    if int(value) > cur:
        revstamp.meta_set(store, _HORIZON_KEY, int(value))


def gc_tombstones(store, *, keep_days: int = 90, now_ms: int | None = None) -> int:
    import datetime
    ms = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000) \
        if now_ms is None else now_ms
    cutoff = revstamp.fmt(ms - keep_days * 86400 * 1000)
    n = 0
    max_seq = 0
    for label in ("_Tombstone", "_EdgeTombstone", "_DocTombstone"):
        cur = store.run(f"MATCH (t:{label}) WHERE t.deleted_at < $c AND t.deleted_at <> '' "
                        "RETURN count(t) AS c, max(t.sync_seq) AS m", {"c": cutoff})
        k = int(cur[0].get("c") or 0) if cur else 0
        m = int(cur[0].get("m") or 0) if cur and cur[0].get("m") is not None else 0
        if m > max_seq:
            max_seq = m
        if k:
            store.run(f"MATCH (t:{label}) WHERE t.deleted_at < $c AND t.deleted_at <> '' "
                      "DELETE t", {"c": cutoff})
        n += k
    if n and max_seq > 0:
        set_tombstone_horizon(store, max_seq)
    return n


def get_selected_domains(store) -> list[str]:
    raw = revstamp.meta_get(store, _SEL_KEY, "")
    if not raw:
        return []
    try:
        v = json.loads(raw)
        return [str(x) for x in v] if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []


def set_selected_domains(store, domains: list[str]) -> list[str]:
    clean = sorted({str(d) for d in (domains or []) if str(d).strip()})
    revstamp.meta_set(store, _SEL_KEY, json.dumps(clean, ensure_ascii=False))
    return clean


def get_cursor(store, key: str) -> int:
    try:
        return int(revstamp.meta_get(store, f"cursor:{key}", "0"))
    except (TypeError, ValueError):
        return 0


def set_cursor(store, key: str, value: int) -> None:
    revstamp.meta_set(store, f"cursor:{key}", int(value))


_ACCOUNT_KEY = "sync_account"
_CURSOR_KEYS = ("push", "pull", "docs-push", "docs-pull")


def _account_fingerprint(remote) -> str:
    token = (getattr(remote, "token", "") or "").strip()
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:32] if token else ""


def reset_cursors_on_account_change(store, remote) -> bool:
    now = _account_fingerprint(remote)
    if not now:
        return False
    was = revstamp.meta_get(store, _ACCOUNT_KEY, "")
    if was == now:
        return False
    if was:
        for k in _CURSOR_KEYS:
            set_cursor(store, k, 0)
    revstamp.meta_set(store, _ACCOUNT_KEY, now)
    return bool(was)


def _scope(where: list[str], owner: str, domains: list[str] | None,
           var: str) -> tuple[list[str], dict]:
    params: dict = {"owner": owner}
    if domains is not None:
        where = [*where, f"{var}.domain IN $domains"]
        params["domains"] = domains
    return where, params


def _concepts_delta_plan(*, owner: str, domains: list[str] | None, since: int) -> q.QueryPlan:
    where, params = _scope(["c.owner_id = $owner"], owner, domains, "c")
    if since > 0:
        where.append("c.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (c:Concept) WHERE {' AND '.join(where)} "
        "RETURN c.concept_id AS id, c.title AS title, c.domain AS domain, "
        "c.tags AS tags, c.topic AS topic, c.one_liner AS one_liner, "
        "c.props AS props, c.updated_at AS updated_at, c.rev AS rev, "
        "c.created AS created, c.content_time AS content_time, "
        + validity.expr("c", "from") + " AS valid_from, " + validity.expr("c", "until") + " AS valid_until, "
        "c.sync_seq AS sync_seq ORDER BY c.sync_seq"
    )
    return q.QueryPlan("sync_concepts", cypher, params, note="owner+domain scoped delta")


def _episodes_delta_plan(*, owner: str, domains: list[str] | None, since: int) -> q.QueryPlan:
    where, params = _scope(["e.owner_id = $owner"], owner, domains, "e")
    if since > 0:
        where.append("e.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (e:Episode) WHERE {' AND '.join(where)} "
        "RETURN e.episode_id AS id, e.title AS title, e.domain AS domain, "
        "e.date AS date, e.summary AS summary, e.tags AS tags, e.pinned AS pinned, "
        "e.props AS props, "
        "e.updated_at AS updated_at, e.rev AS rev, e.sync_seq AS sync_seq "
        "ORDER BY e.sync_seq"
    )
    return q.QueryPlan("sync_episodes", cypher, params, note="owner+domain scoped delta")


def _decisions_delta_plan(*, owner: str, domains: list[str] | None, since: int) -> q.QueryPlan:
    where, params = _scope(["d.owner_id = $owner"], owner, domains, "d")
    if since > 0:
        where.append("d.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (d:Decision) WHERE {' AND '.join(where)} "
        "RETURN d.decision_id AS id, d.title AS title, d.domain AS domain, "
        "d.tags AS tags, d.props AS props, d.updated_at AS updated_at, "
        "d.created AS created, "
        "d.rev AS rev, d.sync_seq AS sync_seq ORDER BY d.sync_seq"
    )
    return q.QueryPlan("sync_decisions", cypher, params, note="owner+domain scoped delta")


def _decision_validity_plan(*, owner: str, keys: list[str]) -> q.QueryPlan:
    cypher = ("MATCH (d:Decision) WHERE d.owner_id = $owner AND d.decision_id IN $keys "
              "RETURN d.decision_id AS id, " + validity.decision_expr("d"))
    return q.QueryPlan("sync_decision_validity", cypher, {"owner": owner, "keys": keys},
                       note="decision validity columns for the delta rows")


def _with_decision_validity(rows: list[dict], *, owner: str, cfg, store) -> list[dict]:
    if not rows:
        return rows
    res = q.execute(_decision_validity_plan(owner=owner, keys=list(pkns.keys(owner, [pkns.strip(r["id"]) for r in rows]))),
                    cfg, store=store)
    if not res.get("executed"):
        raise RuntimeError("decision validity read failed: " + str(res.get("note") or ""))
    spans = {pkns.strip(r["id"]): r for r in res.get("rows", [])}
    return [{**r, "_vf": spans.get(pkns.strip(r["id"]), {}).get("_vf"),
             "_vu": spans.get(pkns.strip(r["id"]), {}).get("_vu")} for r in rows]


def _records_delta_plan(*, owner: str, domains: list[str] | None, since: int) -> q.QueryPlan:
    where, params = _scope(["r.owner_id = $owner"], owner, domains, "r")
    if since > 0:
        where.append("r.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (r:Record) WHERE {' AND '.join(where)} "
        "RETURN r.record_id AS id, r.title AS title, r.domain AS domain, "
        "r.tags AS tags, r.props AS props, r.updated_at AS updated_at, "
        "r.created AS created, r.content_time AS content_time, "
        + validity.expr("r", "from") + " AS valid_from, " + validity.expr("r", "until") + " AS valid_until, "
        "r.rev AS rev, r.sync_seq AS sync_seq ORDER BY r.sync_seq"
    )
    return q.QueryPlan("sync_records", cypher, params, note="owner+domain scoped delta")


def _entities_delta_plan(*, owner: str, domains: list[str] | None, since: int) -> q.QueryPlan:
    where, params = _scope(["n.owner_id = $owner"], owner, domains, "n")
    if since > 0:
        where.append("n.sync_seq > $since")
        params["since"] = since
    cypher = (
        f"MATCH (n:Entity) WHERE {' AND '.join(where)} "
        "RETURN n.entity_id AS id, n.type AS entity_type, n.title AS title, n.domain AS domain, "
        "n.tags AS tags, n.props AS props, n.updated_at AS updated_at, n.rev AS rev, "
        "n.types AS types, n.created AS created, n.content_time AS content_time, "
        + validity.expr("n", "from") + " AS valid_from, " + validity.expr("n", "until") + " AS valid_until, "
        "n.sync_seq AS sync_seq ORDER BY n.sync_seq"
    )
    return q.QueryPlan("sync_entities", cypher, params, note="owner+domain scoped delta")


def _typed_edges_plan(ids: list[str], *, owner: str, pair: tuple) -> q.QueryPlan:
    sl, sp, dl, dp = pair
    cypher = (
        f"MATCH (a:{sl})-[r:{_TYPED_REL}]->(b:{dl}) "
        f"WHERE a.{sp} IN $ids AND b.{dp} IN $ids "
        "AND a.owner_id = $owner AND b.owner_id = $owner "
        f"RETURN a.{sp} AS id, r.type AS ftype, b.{dp} AS target, '{_TYPED_REL}' AS rel, "
        "r.created AS edge_created, r.evidence AS evidence, r.confidence AS confidence, "
        "r.origin AS origin, r.props AS edge_props"
    )
    return q.QueryPlan(f"sync_typed_{sl}_{dl}", cypher,
                       {"ids": pkns.keys(owner, ids), "owner": owner},
                       note=f"{sl}->{dl} TYPED edges for sync bundle")


def _typed_ends_plan(ids: list[str], *, owner: str, pair: tuple) -> q.QueryPlan:
    sl, sp, dl, dp = pair
    ent, other = ("a", "b") if sl == _ENTITY_LABEL else ("b", "a")
    op = sp if other == "a" else dp
    ep = sp if ent == "a" else dp
    cypher = (
        f"MATCH (a:{sl})-[r:{_TYPED_REL}]->(b:{dl}) "
        f"WHERE {ent}.{ep} IN $ids AND a.owner_id = $owner AND b.owner_id = $owner "
        f"RETURN DISTINCT {other}.{op} AS id"
    )
    return q.QueryPlan(f"sync_typed_ends_{sl}_{dl}", cypher,
                       {"ids": pkns.keys(owner, ids), "owner": owner},
                       note="non-Entity ends of TYPED edges for the Entity catch-up")


def _node_from_entity(r: dict) -> dict:
    return {"id": r["id"], "type": ENTITY, "entity_type": r.get("entity_type") or "",
            "title": r.get("title") or r["id"],
            "domain": r.get("domain") or "", "tags": list(r.get("tags") or []),
            "props": _row_props(r),
            "types": entity_types.members(r.get("types"), r.get("entity_type")),
            "content_time": r.get("content_time") or "",
            "valid_from": r.get("valid_from") or "", "valid_until": r.get("valid_until") or "",
            "_created": r.get("created") or "",
            "_rev": int(r.get("rev") or 0), "_updated_at": r.get("updated_at") or "",
            "_seq": int(r.get("sync_seq") or 0)}


def _row_props(r: dict) -> dict:
    if not r.get("props"):
        return {}
    try:
        return json.loads(r["props"]) or {}
    except (TypeError, ValueError):
        return {}


def _node_from_concept(r: dict) -> dict:
    return {"id": r["id"], "type": "concept", "title": r.get("title") or r["id"],
            "domain": r.get("domain") or "", "tags": list(r.get("tags") or []),
            "props": _row_props(r),
            "content_time": r.get("content_time") or "",
            "one_liner": r.get("one_liner") or "",
            "valid_from": r.get("valid_from") or "",
            "valid_until": r.get("valid_until") or "",
            "_rev": int(r.get("rev") or 0), "_updated_at": r.get("updated_at") or "",
            "_created": r.get("created") or "",
            "_seq": int(r.get("sync_seq") or 0)}


def _node_from_decision(r: dict) -> dict:
    return {"id": r["id"], "type": "decision", "title": r.get("title") or r["id"],
            "domain": r.get("domain") or "", "tags": list(r.get("tags") or []),
            "props": validity.merge_props(_row_props(r), r.get("_vf"), r.get("_vu")),
            "_rev": int(r.get("rev") or 0), "_updated_at": r.get("updated_at") or "",
            "_created": r.get("created") or "",
            "_seq": int(r.get("sync_seq") or 0)}


def _node_from_record(r: dict) -> dict:
    return {"id": r["id"], "type": "record", "title": r.get("title") or r["id"],
            "domain": r.get("domain") or "", "tags": list(r.get("tags") or []),
            "props": _row_props(r),
            "content_time": r.get("content_time") or "",
            "valid_from": r.get("valid_from") or "",
            "valid_until": r.get("valid_until") or "",
            "_rev": int(r.get("rev") or 0), "_updated_at": r.get("updated_at") or "",
            "_created": r.get("created") or "",
            "_seq": int(r.get("sync_seq") or 0)}


def _node_from_episode(r: dict) -> dict:
    return {"id": r["id"], "type": "episode", "title": r.get("title") or r["id"],
            "domain": r.get("domain") or "", "tags": list(r.get("tags") or []),
            "date": r.get("date"), "summary": r.get("summary"),
            "props": _row_props(r),
            "_rev": int(r.get("rev") or 0), "_updated_at": r.get("updated_at") or "",
            "_seq": int(r.get("sync_seq") or 0)}


def export_delta(*, owner: str, since: int = 0, domains: list[str] | None = None,
                 everything: bool = False, with_tombstones: bool = True,
                 entity: bool = False, only_entity: bool = False,
                 cfg=None, store=None) -> dict:
    entity = entity or only_entity
    sel = None if everything else (domains if domains is not None else get_selected_domains(store))
    base = {"executed": False, "since": since, "next_cursor": since,
            "full": since <= 0, "nodes": [], "edges": [], "counts": {}}
    if everything:
        base["everything"] = True
    if entity:
        base["handles"] = [ENTITY]
    if not everything and not sel:
        base["executed"] = True
        base["note"] = "no domains selected — nothing leaves the device"
        return base
    if store is not None and since > 0 and not everything and not only_entity:
        horizon = get_tombstone_horizon(store)
        if horizon > 0 and since < horizon:
            return {**base, "executed": True, "full_resync": True,
                    "tombstone_horizon": horizon, "tombstones": [], "edge_tombstones": [],
                    "note": "cursor is older than tombstone GC horizon; perform a full resync"}

    n_rows: list[dict] = []
    if entity:
        n_res = q.execute(_entities_delta_plan(owner=owner, domains=sel, since=since),
                          cfg, store=store)
        if not n_res.get("executed"):
            base["note"] = n_res.get("note", "no reachable store")
            return base
        n_rows = n_res.get("rows", [])
    ends: set[str] = set()
    if only_entity and n_rows:
        for pair in _TYPED_PAIRS:
            if _ENTITY_LABEL not in (pair[0], pair[2]) or pair[0] == pair[2]:
                continue
            res = q.execute(_typed_ends_plan(sorted(r["id"] for r in n_rows), owner=owner, pair=pair),
                            cfg, store=store)
            ends.update(r["id"] for r in res.get("rows", []) if res.get("executed") and r.get("id"))
    if only_entity:
        c_res = (q.execute(_concepts_delta_plan(owner=owner, domains=sel, since=0), cfg, store=store)
                 if ends else {"executed": True, "rows": []})
        d_res = (q.execute(_decisions_delta_plan(owner=owner, domains=sel, since=0), cfg, store=store)
                 if ends else {"executed": True, "rows": []})
        c_res["rows"] = [r for r in c_res.get("rows", []) if r["id"] in ends]
        d_res["rows"] = [r for r in d_res.get("rows", []) if r["id"] in ends]
        e_res = r_res = {"executed": True, "rows": []}
    else:
        c_res = q.execute(_concepts_delta_plan(owner=owner, domains=sel, since=since),
                          cfg, store=store)
        if not c_res.get("executed"):
            base["note"] = c_res.get("note", "no reachable store")
            return base
        e_res = q.execute(_episodes_delta_plan(owner=owner, domains=sel, since=since),
                          cfg, store=store)
        d_res = q.execute(_decisions_delta_plan(owner=owner, domains=sel, since=since),
                          cfg, store=store)
        r_res = q.execute(_records_delta_plan(owner=owner, domains=sel, since=since),
                          cfg, store=store)

    c_rows = c_res.get("rows", [])
    e_rows = e_res.get("rows", []) if e_res.get("executed") else []
    d_rows = d_res.get("rows", []) if d_res.get("executed") else []
    d_rows = _with_decision_validity(d_rows, owner=owner, cfg=cfg, store=store)
    r_rows = r_res.get("rows", []) if r_res.get("executed") else []
    nodes = ([_node_from_concept(r) for r in c_rows]
             + [_node_from_episode(r) for r in e_rows]
             + [_node_from_decision(r) for r in d_rows]
             + [_node_from_record(r) for r in r_rows]
             + [_node_from_entity(r) for r in n_rows])

    edges: list[dict] = []
    ids = {n["id"] for n in nodes}
    if ids:
        rel_res = q.execute(q.graph_rows_for_ids_plan(sorted(ids), owner=owner),
                            cfg, store=store)
        extra_rows: list[dict] = []
        for pair in _EXTRA_EDGE_PAIRS:
            for rels in _extra_rel_groups(pair):
                res = q.execute(_extra_edges_plan(sorted(ids), owner=owner, pair=pair,
                                                  rels=rels), cfg, store=store)
                if res.get("executed"):
                    extra_rows.extend(res.get("rows", []))
        for pair in _RECORD_EDGE_PAIRS:
            res = q.execute(_record_edges_plan(sorted(ids), owner=owner, pair=pair),
                            cfg, store=store)
            if res.get("executed"):
                extra_rows.extend(res.get("rows", []))
        for pair in _SUPERSEDES_PAIRS:
            res = q.execute(_supersedes_edges_plan(sorted(ids), owner=owner, pair=pair),
                            cfg, store=store)
            if res.get("executed"):
                extra_rows.extend(res.get("rows", []))
        for pair in (_TYPED_PAIRS if n_rows else ()):
            res = q.execute(_typed_edges_plan(sorted(ids), owner=owner, pair=pair),
                            cfg, store=store)
            if res.get("executed"):
                extra_rows.extend(res.get("rows", []))
        seen = set()
        for r in [*rel_res.get("rows", []), *extra_rows]:
            ftype = r.get("ftype") or _REL_TO_FRAGMENT.get(r.get("rel") or "")
            tgt = r.get("target")
            if not ftype or not tgt or tgt not in ids or r["id"] not in ids:
                continue
            key = (r["id"], ftype, tgt)
            if key in seen:
                continue
            seen.add(key)
            e = {"from": r["id"], "to": tgt, "type": ftype}
            if r.get("edge_created"):
                e["created"] = r["edge_created"]
            e.update(_edge_signal(r))
            if r.get("edge_props"):
                e["props"] = _row_props({"props": r["edge_props"]})
            edges.append(e)

    labels = (_ENTITY_LABEL,) if only_entity else (_ENTITY_SYNC_LABELS if entity else _SYNC_LABELS)
    t_res = (q.execute(_tombstones_delta_plan(owner=owner, since=since, labels=labels),
                       cfg, store=store)
             if with_tombstones else {"executed": False})
    tombstones = [{"node_id": r["node_id"], "label": r["label"],
                   "deleted_at": r.get("deleted_at") or "", "rev": int(r.get("rev") or 0),
                   "_seq": int(r.get("sync_seq") or 0)}
                  for r in (t_res.get("rows", []) if t_res.get("executed") else [])]

    et_res = (q.execute(_edge_tombstones_delta_plan(owner=owner, since=since, entity=entity,
                                                    only_entity=only_entity),
                        cfg, store=store) if with_tombstones else {"executed": False})
    edge_tombstones = [{"src": r["src"], "rel": r["rel"], "dst": r["dst"],
                        "deleted_at": r.get("deleted_at") or "",
                        "_seq": int(r.get("sync_seq") or 0)}
                       for r in (et_res.get("rows", []) if et_res.get("executed") else [])]

    seqs = ([n["_seq"] for n in nodes if not only_entity or n["type"] == ENTITY]
            + [t["_seq"] for t in tombstones]
            + [t["_seq"] for t in edge_tombstones])
    nxt = max([since] + seqs) if seqs else since
    if store is not None and since <= 0 and not only_entity:
        nxt = max(nxt, get_tombstone_horizon(store))
    base.update({"executed": True, "nodes": nodes, "edges": edges,
                 "tombstones": tombstones, "edge_tombstones": edge_tombstones,
                 "next_cursor": nxt,
                 "counts": {"concepts": len(c_rows), "episodes": len(e_rows),
                            "entities": len(n_rows),
                            "edges": len(edges), "tombstones": len(tombstones),
                            "edge_tombstones": len(edge_tombstones)}})
    return base


_REL_TO_FRAGMENT = {rel: ft for ft, rel in frag._CC_EDGES.items()}
_REL_TO_FRAGMENT.update({rel: ft for ft, rel in frag._EC_EDGES.items()})


_EXTRA_EDGE_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("Episode", "episode_id", "Concept", "concept_id"),
    ("Episode", "episode_id", "Decision", "decision_id"),
    ("Decision", "decision_id", "Concept", "concept_id"),
    ("Decision", "decision_id", "Decision", "decision_id"),
    ("Concept", "concept_id", "Decision", "decision_id"),
    ("Record", "record_id", "Record", "record_id"),
)


_RECORD_EDGE_PAIRS: tuple[tuple[str, str], ...] = (
    ("Concept", "concept_id"),
    ("Decision", "decision_id"),
)


def _record_edges_plan(ids: list[str], *, owner: str, pair: tuple) -> "q.QueryPlan":
    dl, dp = pair
    cypher = (
        f"MATCH (a:Record)-[r:ATTACHES_TO]->(b:{dl}) "
        f"WHERE a.record_id IN $ids AND b.{dp} IN $ids "
        "AND a.owner_id = $owner AND b.owner_id = $owner "
        f"RETURN a.record_id AS id, r.type AS ftype, b.{dp} AS target, "
        "'ATTACHES_TO' AS rel, r.created AS edge_created, "
        "r.evidence AS evidence, r.confidence AS confidence, r.origin AS origin"
    )
    return q.QueryPlan(f"sync_edges_Record_{dl}", cypher,
                       {"ids": pkns.keys(owner, ids), "owner": owner},
                       note=f"Record->{dl} ATTACHES_TO edges for sync bundle")


_SUPERSEDES_PAIRS: tuple[tuple[str, str], ...] = (
    ("Record", "record_id"), ("Decision", "decision_id"), ("Concept", "concept_id"),
)


def _supersedes_edges_plan(ids: list[str], *, owner: str, pair: tuple) -> "q.QueryPlan":
    lbl, pk = pair
    cypher = (
        f"MATCH (a:{lbl})-[r:SUPERSEDES]->(b:{lbl}) "
        f"WHERE a.{pk} IN $ids AND b.{pk} IN $ids "
        "AND a.owner_id = $owner AND b.owner_id = $owner "
        f"RETURN a.{pk} AS id, 'supersedes' AS ftype, b.{pk} AS target, "
        "'SUPERSEDES' AS rel, "
        "r.created AS edge_created, r.evidence AS evidence, r.confidence AS confidence, "
        "r.origin AS origin"
    )
    return q.QueryPlan(f"sync_edges_supersedes_{lbl}", cypher,
                       {"ids": pkns.keys(owner, ids), "owner": owner},
                       note=f"{lbl}->{lbl} SUPERSEDES edges for sync bundle")


def _pair_rels(pair: tuple) -> tuple[str, ...]:
    return tuple(sorted(rel for rel in _REL_TO_FRAGMENT
                        if pair in q.SYNC_EDGE_RELS.get(rel, ())))


def _extra_rel_groups(pair: tuple) -> list[tuple[str, ...]]:
    rels = _pair_rels(pair)
    ev = tuple(r for r in rels if r in _es.EDGE_EVIDENCE_RELS)
    plain = tuple(r for r in rels if r not in _es.EDGE_EVIDENCE_RELS)
    return [g for g in (ev, plain) if g]


def _edge_signal(r: dict) -> dict:
    out: dict = {}
    defaulted = (r.get("rel") or "") in _DEFAULTED_EVIDENCE_RELS
    for field in ("evidence", "confidence"):
        v = r.get(field)
        if v is None or (defaulted and not v):
            continue
        out[field] = v
    if isinstance(r.get("origin"), str) and r["origin"]:
        out["origin"] = r["origin"]
    return out


def _extra_edges_plan(ids: list[str], *, owner: str, pair: tuple,
                      rels: tuple[str, ...] | None = None) -> "q.QueryPlan":
    sl, sp, dl, dp = pair
    rels = rels or _pair_rels(pair)
    ev = all(rel in _es.EDGE_EVIDENCE_RELS for rel in rels)
    render = lambda rt: (  # noqa: E731
        f"MATCH (a:{sl})-[r:{'|'.join(rels)}]->(b:{dl}) "
        f"WHERE a.{sp} IN $ids AND b.{dp} IN $ids "
        "AND a.owner_id = $owner AND b.owner_id = $owner "
        f"RETURN a.{sp} AS id, {rt('r')} AS rel, b.{dp} AS target, "
        "r.created AS edge_created"
        + (", r.evidence AS evidence, r.confidence AS confidence, r.origin AS origin" if ev else "")
    )
    return dialect_plan(f"sync_edges_{sl}_{dl}", render,
                       {"ids": pkns.keys(owner, ids), "owner": owner},
                       note=f"{sl}->{dl} edges for sync bundle")


def _json_bytes(x) -> int:
    return len(json.dumps(x, ensure_ascii=False).encode("utf-8"))


def _marker_chunks(tombs: list, etombs: list, limit: int) -> list[tuple[dict, int, int]]:
    out: list[tuple[dict, int, int]] = []
    cur = {"nodes": [], "edges": [], "tombstones": [], "edge_tombstones": []}
    size = count = 0
    for key, items in (("tombstones", tombs), ("edge_tombstones", etombs)):
        for t in items:
            b = _json_bytes(t)
            if count and (size + b > limit or count >= CHUNK_ITEMS):
                out.append((cur, size, count))
                cur = {"nodes": [], "edges": [], "tombstones": [], "edge_tombstones": []}
                size = count = 0
            cur[key].append(t)
            size += b
            count += 1
    if count:
        out.append((cur, size, count))
    return out


def _edges_joining(inside: dict, elist: list, placed: set, nid: str, here: set) -> list[int]:
    out = []
    for i in inside.get(nid, ()):
        if i in placed:
            continue
        other = elist[i]["to"] if elist[i]["from"] == nid else elist[i]["from"]
        if other == nid or other in here:
            out.append(i)
    return out


def chunk_bundle(bundle: dict, *, limit: int | None = None, held: list | None = None) -> list[dict]:
    limit = CHUNK_BYTES if limit is None else limit
    nodes = bundle.get("nodes") or []
    edges = bundle.get("edges") or []
    tombs = bundle.get("tombstones") or []
    etombs = bundle.get("edge_tombstones") or []
    if not (nodes or edges or tombs or etombs):
        return []

    by_id = {n["id"]: n for n in nodes}
    node_bytes = {i: _json_bytes(n) for i, n in by_id.items()}
    own: dict[str, list[dict]] = {}
    loose: list[dict] = []
    for t in tombs:
        if t.get("node_id") in by_id:
            own.setdefault(t["node_id"], []).append(t)
        else:
            loose.append(t)
    uniq: dict[tuple, dict] = {}
    for e in edges:
        uniq.setdefault((e["from"], e["type"], e["to"]), e)
    elist = list(uniq.values())
    edge_bytes = [_json_bytes(e) for e in elist]
    inside: dict[str, list[int]] = {}
    for i, e in enumerate(elist):
        if e["from"] in by_id and e["to"] in by_id:
            for end in {e["from"], e["to"]}:
                inside.setdefault(end, []).append(i)

    chunks: list[dict] = []
    sizes: list[int] = []
    counts: list[int] = []
    placed: set[int] = set()
    cur: dict = {"nodes": [], "edges": []}
    here: set[str] = set()
    size = count = 0
    for n in nodes:
        mine = own.pop(n["id"], [])
        b = node_bytes[n["id"]] + sum(_json_bytes(t) for t in mine)
        c = 1 + len(mine)
        joined = _edges_joining(inside, elist, placed, n["id"], here)
        if cur["nodes"] and (size + b + sum(edge_bytes[i] for i in joined) > limit
                             or count + c + len(joined) > CHUNK_ITEMS):
            chunks.append(cur)
            sizes.append(size)
            counts.append(count)
            cur, here, size, count = {"nodes": [], "edges": []}, set(), 0, 0
            joined = _edges_joining(inside, elist, placed, n["id"], here)
        cur["nodes"].append(n)
        here.add(n["id"])
        if mine:
            cur.setdefault("tombstones", []).extend(mine)
        for i in joined:
            cur["edges"].append(elist[i])
            placed.add(i)
        size += b + sum(edge_bytes[i] for i in joined)
        count += c + len(joined)
    if cur["nodes"]:
        chunks.append(cur)
        sizes.append(size)
        counts.append(count)

    s_ids: set[str] = set()
    s_edges: list[dict] = []
    size = count = 0
    for i, e in enumerate(elist):
        if i in placed:
            continue
        ends = {x for x in (e["from"], e["to"]) if x in by_id}
        new = ends - s_ids
        b = edge_bytes[i] + sum(node_bytes[x] for x in new)
        c = 1 + len(new)
        if s_edges and (size + b > limit or count + c > CHUNK_ITEMS):
            chunks.append({"nodes": [by_id[x] for x in sorted(s_ids)], "edges": s_edges})
            sizes.append(size)
            counts.append(count)
            s_ids, s_edges, size, count = set(), [], 0, 0
            new = ends
            b = edge_bytes[i] + sum(node_bytes[x] for x in new)
            c = 1 + len(new)
        s_ids |= new
        s_edges.append(e)
        size += b
        count += c
    if s_edges:
        chunks.append({"nodes": [by_id[x] for x in sorted(s_ids)], "edges": s_edges})
        sizes.append(size)
        counts.append(count)

    marks = _marker_chunks(loose, etombs, limit)
    if marks and chunks:
        last, m_size, m_count = marks[-1]
        if m_size + sizes[0] <= limit and m_count + counts[0] <= CHUNK_ITEMS:
            for key in ("tombstones", "edge_tombstones"):
                if last[key]:
                    chunks[0].setdefault(key, []).extend(last[key])
            sizes[0] += m_size
            marks.pop()
    out = [c for c, _, _ in marks] + chunks
    if held is None:
        return out
    big = [i for i, sz in enumerate([m[1] for m in marks] + sizes) if sz > limit]
    if not big:
        return out
    from vinc_mcp import syncclient
    hub_limit = _hub_body_limit()
    drop = set()
    for i in big:
        wire = syncclient.push_bytes(out[i])
        if wire > hub_limit:
            held.append(_held_chunk(out[i], wire, hub_limit))
            drop.add(i)
    return [c for i, c in enumerate(out) if i not in drop]


def _held_chunk(chunk: dict, wire: int, hub_limit: int) -> dict:
    ids = [n.get("id") for n in chunk.get("nodes") or []]
    refs = [edge_ref(e.get("from"), e.get("type"), e.get("to")) for e in chunk.get("edges") or []]
    deletes = [t.get("node_id") for t in chunk.get("tombstones") or []]
    edge_deletes = [edge_ref(t.get("src"), t.get("rel"), t.get("dst"))
                    for t in chunk.get("edge_tombstones") or []]
    named = refs or ids or deletes or edge_deletes
    shown = ", ".join(str(x) for x in named[:3]) + (f" and {len(named) - 3} more" if len(named) > 3 else "")
    return {"bytes": wire, "limit": hub_limit, "nodes": ids, "edges": refs, "deletes": deletes,
            "edge_deletes": edge_deletes,
            "error": (f"a sync chunk of {wire:,} bytes ({shown}) is more than the hub accepts in one request "
                      f"({hub_limit:,} bytes), so it was not sent and stays queued; shrink the notes it names "
                      "to sync it")}


def _local_snapshot(store, label: str, pk: str, nid: str,
                    owner: str = "") -> dict | None:
    cols = ", ".join("x.type AS entity_type" if c == "entity_type" else validity.column("x", c)
                     for c in SYNC_FIELDS[label])
    if label == "Decision":
        cols += ", " + validity.decision_expr("x")
    rows = store.run(f"MATCH (x:{label}) WHERE x.{pk} = $id "
                     f"RETURN {cols}, x.rev AS rev, x.updated_at AS updated_at",
                     {"id": pkns.key(owner, nid)})
    if not rows:
        return None
    r = dict(rows[0])
    if label == "Decision":
        r["props"] = validity.merge_props_json(r.get("props"), r.get("_vf"), r.get("_vu"))
    snap = _snapshot(label, r)
    snap["_rev"] = int(r.get("rev") or 0)
    snap["_ua"] = r.get("updated_at") or ""
    return snap


_BIRTH_LABELS = ("Concept", "Decision", "Record", "Entity")


def _reconcile_birth(store, label: str, pk: str, nid: str, born: str, owner: str) -> None:
    if not born or label not in _BIRTH_LABELS:
        return
    store.run(
        f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
        "AND (x.created IS NULL OR x.created = '' OR x.created > $born) "
        "SET x.created = $born",
        {"id": pkns.key(owner, nid), "owner": owner, "born": born})


def _merged_fragment_node(label: str, nid: str, ntype: str, merged: dict) -> dict:
    node = {"id": nid, "type": ntype}
    node.update(merged)
    if label == _ENTITY_LABEL:
        node["type"] = node.pop("entity_type", "") or ntype
    return frag.snapshot_node(node)


def edge_ref(src, rel, dst) -> str:
    return f"{src} -{rel}-> {dst}"


_EDGE_MARKERS_OF = ("MATCH (t:_EdgeTombstone) WHERE t.owner_id=$owner AND t.rel=$rel "
                    "AND ((t.src=$src AND t.dst=$dst) OR ($symmetric AND t.src=$dst AND t.dst=$src)) ")


def _edges_after_deletions(store, owner, bundle, refused=(), beaten=None):
    times = {n.get("id"): n.get("_updated_at") or ""
             for n in bundle.get("nodes") or [] if n.get("id") not in refused}
    carriers = {fragment: rel for rel, fragment in _REL_TO_FRAGMENT.items()}
    kept = []
    for edge in bundle.get("edges") or []:
        src, dst, kind = edge.get("from") or "", edge.get("to") or "", edge.get("type") or ""
        attached = src.startswith("record:") and not dst.startswith("record:")
        rel = ("ATTACHES_TO:" + kind if attached
               else typed_marker(kind) if _entity_end(src) or _entity_end(dst)
               else carriers.get(kind, kind))
        params = {"owner": owner, "rel": rel, "src": src, "dst": dst, "symmetric": rel == "RELATED_TO"}
        rows = store.run(_EDGE_MARKERS_OF + "RETURN t.deleted_at AS deleted_at", params)
        if rows and any(not (times.get(src, "") > (r.get("deleted_at") or "") and
                                 times.get(dst, "") > (r.get("deleted_at") or "")) for r in rows):
            continue
        kept.append(edge)
        if rows and beaten is not None:
            beaten.append(params)
    return kept


def apply_delta(*, owner: str, bundle: dict, cfg=None, store=None,
                trusted_sender: bool = False) -> dict:
    if store is None:
        return _apply_delta_once(owner=owner, bundle=bundle, store=store, trusted_sender=trusted_sender)
    from store import write_batch
    result, _first = write_batch.run_batched(
        store, lambda: _apply_delta_once(owner=owner, bundle=bundle, store=store,
                                         trusted_sender=trusted_sender),
        what="sync apply")
    return result


def _apply_delta_once(*, owner: str, bundle: dict, store, trusted_sender: bool) -> dict:
    out = {"executed": False, "applied": 0, "skipped_stale": 0, "merged": 0,
           "edges": 0, "deleted": 0, "resurrected": 0, "kept_deleted": 0, "warnings": []}
    if store is None:
        out["note"] = "no reachable store"
        return out

    from store.ownership_moves import blocked_sync_references
    moved = blocked_sync_references(store, owner=owner, payload=bundle)
    if moved:
        out.update(error="ownership_moved", moved_ids=moved,
                   warnings=["Moved content cannot be uploaded to its former space."])
        return out

    if trusted_sender:
        revstamp.note_trusted_clock(store, bundle.get("clock"))
    before = _endpoint_stamps_before(store, owner, bundle)
    writes: list[dict] = []
    stamp_advances: list[tuple] = []
    accepted_nodes: set[str] = set()
    base_updates: list[tuple] = []
    births: list[tuple] = []
    refused: list[str] = []
    protected: list[str] = []
    for n in bundle.get("nodes") or []:
        nid, ntype = n.get("id"), n.get("type")
        rid = run_state.run_id(nid)
        if rid is not None:
            nid = rid
        label = _SYNC_TYPES.get(ntype or "")
        if not nid or not label:
            out["warnings"].append(f"unsupported node — skipped ({nid or '?'})")
            continue
        if frag.prefix_mismatch(ntype, nid):
            out["warnings"].append(f"type disagrees with id prefix: skipped ({nid})")
            continue
        if ntype == ENTITY and not frag._is_open(n.get("entity_type") or ""):
            out["warnings"].append(f"entity without an open type — skipped ({nid})")
            continue
        if not trusted_sender and revstamp.beyond_ceiling(n.get("_updated_at") or ""):
            refused.append(nid)
            continue
        if _physical(nid):
            out["warnings"].append(
                f"node contains U+001F (reserved for PK namespacing) — skipped (id={nid!r})")
            continue
        pk = _label_pk(ntype)[1]
        remote_snap = _snapshot(label, n)
        unstated = [f for f in _LATE_SYNC_FIELDS.get(label, ()) if f not in n]
        r_rev, r_ua = int(n.get("_rev") or 0), n.get("_updated_at") or ""

        tomb = get_tombstone(store, nid, owner)
        if tomb:
            if tomb["deleted_at"] >= r_ua:
                out["skipped_stale"] += 1
                out["kept_deleted"] += 1
                continue
            del_tombstone(store, nid, owner)
            out["resurrected"] += 1

        births.append((label, pk, nid, n.get("_created") or ""))

        local = _local_snapshot(store, label, pk, nid, owner)
        node_protected = False
        if rid is not None and "props" in n:
            own = None if local is None else (local.get("props") or {})
            remote_snap["props"], differed = run_state.keep_own(
                remote_snap.get("props"), own, trusted=trusted_sender)
            if differed:
                protected.append(rid)
                node_protected = True
        if (rid is not None and local is not None and run_state.waiting(local.get("props"))
                and remote_snap.get("title") != local.get("title")):
            remote_snap["title"] = local.get("title")
            protected.append(rid)
            node_protected = True

        accepted_nodes.add(nid)
        if local is None:
            for f in unstated:
                remote_snap.pop(f, None)
            writes.append({"node": _merged_fragment_node(label, nid, ntype, remote_snap),
                           "ua": r_ua, "rev": r_rev})
            base_updates.append((nid, label, remote_snap, r_rev, r_ua))
            revstamp.observe_hlc(store, r_ua, trusted=trusted_sender)
            continue

        l_rev, l_ua = local.pop("_rev"), local.pop("_ua")
        base = get_base(store, nid, owner)
        base_fields = base["fields"] if base else {}
        for f in unstated:
            if f in base_fields:
                remote_snap[f] = base_fields[f]
            else:
                remote_snap.pop(f, None)
        merge_base, merge_remote = base_fields, remote_snap
        for f in _LATE_SYNC_FIELDS.get(label, ()):
            if f in base_fields or f not in remote_snap:
                continue
            if not remote_snap[f]:
                merge_remote = {**merge_remote, f: local.get(f)}
            elif not local.get(f):
                merge_base = {**merge_base, f: local.get(f)}
        remote_newer = syncmerge.node_remote_newer(l_rev, l_ua, r_rev, r_ua, nid)
        merged, conflicts = syncmerge.three_way(merge_base, local, merge_remote,
                                                remote_newer=remote_newer)

        if not syncmerge.maps_equal(merged, local):
            writes.append({"node": _merged_fragment_node(label, nid, ntype, merged),
                           "ua": revstamp.hlc_now(store),
                           "rev": max(l_rev, r_rev) + 1})
            out["merged"] += 1
        else:
            if r_ua > l_ua and not node_protected:
                stamp_advances.append((label, pk, nid, r_ua, max(l_rev, r_rev)))
            out["skipped_stale"] += 1
        base_updates.append((nid, label, remote_snap, r_rev, r_ua))
        revstamp.observe_hlc(store, r_ua, trusted=trusted_sender)

    beaten: list[dict] = []
    edges = _edges_after_deletions(store, owner, bundle, set(refused), beaten)
    ends: list = []
    if writes or edges:
        from . import type_review
        res = frag.merge_fragment(
            {"owner": owner, "nodes": [w["node"] for w in writes],
             "edges": edges}, store=store, stamp_edges=False, edge_ends=ends, keep_origin=True,
            trusted_sender=trusted_sender,
            arrival=type_review.arrival("sync", bundle.get("device_id") or bundle.get("device") or ""),
            include_written=True)
        out["executed"] = bool(res.get("executed"))
        out["edges"] = (res.get("merged") or {}).get("edges", {}).get("created", 0)
        out["warnings"] += res.get("warnings") or []
        if out["executed"]:
            for params in beaten:
                store.run(_EDGE_MARKERS_OF + "DELETE t", params)
            kept = res.get("written_nodes")
            kept = None if kept is None else set(kept)
            unwritten = {w["node"]["id"] for w in writes
                         if kept is not None and w["node"]["id"] not in kept}
        else:
            unwritten = {w["node"]["id"] for w in writes}
            stamp_advances, births, base_updates = [], [], []
            out["error"] = res.get("error") or "fragment_refused"
        if unwritten:
            out["not_written"] = sorted(unwritten)
            writes = [w for w in writes if w["node"]["id"] not in unwritten]
            births = [b for b in births if b[2] not in unwritten]
            base_updates = [b for b in base_updates if b[0] not in unwritten]
    else:
        out["executed"] = True

    for label, pk, nid, ua, rev in stamp_advances:
        store.run(f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                  "SET x.updated_at = $ua, x.rev = $rev",
                  {"id": pkns.key(owner, nid), "owner": owner,
                   "ua": ua, "rev": int(rev)})
    for w in writes:
        node = w["node"]
        label, pk = _label_pk(node["type"])
        store.run(f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                  "SET x.updated_at = $ua, x.rev = $rev, x.sync_seq = $seq",
                  {"id": pkns.key(owner, node["id"]), "owner": owner,
                   "ua": w["ua"], "rev": int(w["rev"]),
                   "seq": revstamp.next_seq(store, owner)})
    written = {(_label_pk(w["node"]["type"])[0], pkns.key(owner, w["node"]["id"])) for w in writes}
    _hand_on_edge_ends(store, owner, bundle, ends, written, {*refused, *protected})
    for label, pk, nid, born in births:
        _reconcile_birth(store, label, pk, nid, born, owner)
    for nid, label, fields, rev, ua in base_updates:
        set_base(store, nid, label, fields, rev, ua, owner)

    for t in bundle.get("tombstones") or []:
        tid, tlabel = t.get("node_id"), t.get("label")
        t_da = t.get("deleted_at") or ""
        if not trusted_sender and revstamp.beyond_ceiling(t_da):
            if tid:
                refused.append(tid)
            continue
        pk = _SYNC_PK_ALL.get(tlabel or "")
        if not tid or not pk:
            continue
        if _physical(tid):
            out["warnings"].append(f"delete marker contains U+001F (reserved for PK namespacing) "
                                   f"— skipped (id={tid!r})")
            continue
        if t_da:
            revstamp.observe_hlc(store, t_da, trusted=trusted_sender)
            t_da = min(t_da, revstamp.hlc_now(store))
        run = tlabel == "Episode" and run_state.run_id(tid) == tid
        cur = store.run(f"MATCH (x:{tlabel}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                        "RETURN x.updated_at AS ua" + (", x.props AS props" if run else ""),
                        {"id": pkns.key(owner, tid), "owner": owner})
        if cur and (cur[0].get("ua") or "") > t_da:
            if not trusted_sender and tid not in accepted_nodes and tid not in protected:
                store.run(f"MATCH (x:{tlabel}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                          "SET x.sync_seq = $seq",
                          {"id": pkns.key(owner, tid), "owner": owner,
                           "seq": revstamp.next_seq(store, owner)})
            continue
        if run and cur and not trusted_sender and run_state.unfinished(cur[0].get("props")):
            protected.append(tid)
            continue
        if cur:
            ididx.delete_target_identifiers(store, owner, tid)
            store.run(f"MATCH (x:{tlabel}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                      "DETACH DELETE x",
                      {"id": pkns.key(owner, tid), "owner": owner})
            out["deleted"] += 1
        del_base(store, tid, owner)
        put_tombstone(store, tid, tlabel, owner, t_da, int(t.get("rev") or 0), removed=bool(cur))

    for t in bundle.get("edge_tombstones") or []:
        src, rel, dst = t.get("src"), t.get("rel"), t.get("dst")
        spec = q.sync_edge_spec(rel or "")
        if not spec or not src or not dst:
            continue
        if not trusted_sender and revstamp.beyond_ceiling(t.get("deleted_at") or ""):
            refused.append(edge_ref(src, rel, dst))
            continue
        if _physical(src) or _physical(dst):
            out["warnings"].append(f"edge delete marker contains U+001F (reserved for PK "
                                   f"namespacing) — skipped ({src!r}→{dst!r})")
            continue
        carrier, subtype, ep = spec
        qualifier = " AND r.type = $subtype" if subtype is not None else ""
        extra = {"subtype": subtype} if subtype is not None else {}
        pairs = [(src, dst)]
        if rel == "RELATED_TO":
            pairs.append((dst, src))
        e_da = t.get("deleted_at") or ""
        found: list[tuple[str, dict]] = []
        after = False
        for sl, sp, dl, dp in ep:
            for s_, d_ in pairs:
                if (sl, dl) != (q._seed_table(s_)[0], q._seed_table(d_)[0]):
                    continue
                match = (f"MATCH (a:{sl})-[r:{carrier}]->(b:{dl}) "
                         f"WHERE a.{sp} = $s AND b.{dp} = $d "
                         f"AND a.owner_id = $owner AND b.owner_id = $owner{qualifier} ")
                params = {"s": pkns.key(owner, s_), "d": pkns.key(owner, d_), "owner": owner, **extra}
                rows = store.run(match + "RETURN count(r) AS c, a.updated_at AS sa, b.updated_at AS ba",
                                 params)
                if rows and int(rows[0].get("c") or 0):
                    found.append((match, params))
                    after = after or (bool(e_da) and all(
                        before.get((sl, s_), r.get("sa") or "") > e_da
                        and before.get((dl, d_), r.get("ba") or "") > e_da for r in rows))
        if after:
            continue
        for match, params in found:
            store.run(match + "DELETE r", params)
            out["edges_deleted"] = out.get("edges_deleted", 0) + 1
        put_edge_tombstone(store, src, rel, dst, owner, e_da, removed=bool(found))
        revstamp.observe_hlc(store, e_da, trusted=trusted_sender)

    out["applied"] = len(writes)
    if refused:
        out[revstamp.CLOCK_SKEW] = refused
        out["warnings"].append(revstamp.clock_skew_warning(len(refused)))
    if protected:
        out[run_state.CODE] = sorted(set(protected))
        out["warnings"].append(run_state.warning(out[run_state.CODE]))
    return out


def _hand_on_edge_ends(store, owner: str, bundle: dict, ends: list, written: set, kept: set) -> None:
    if not ends:
        return
    sent: dict[tuple[str, str], tuple[str, int, str]] = {}
    for n in bundle.get("nodes") or []:
        nid, label = n.get("id"), _SYNC_TYPES.get(n.get("type") or "")
        rid = run_state.run_id(nid)
        if rid is not None:
            nid = rid
        if not nid or not label or nid in kept or _physical(nid):
            continue
        sent[(label, pkns.key(owner, nid))] = (nid, int(n.get("_rev") or 0), n.get("_updated_at") or "")
    seen: set = set()
    for label, pk, key in ends:
        if label not in _ENTITY_SYNC_LABELS or (label, key) in written or (label, key) in seen:
            continue
        seen.add((label, key))
        match = f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
        rows = store.run(match + "RETURN x.rev AS rev, x.updated_at AS ua", {"id": key, "owner": owner})
        if not rows:
            continue
        rev, ua = int(rows[0].get("rev") or 0), rows[0].get("ua") or ""
        got = sent.get((label, key))
        if got and syncmerge.node_remote_newer(rev, ua, got[1], got[2], got[0]):
            rev, ua = max(rev, got[1]), got[2]
        store.run(match + "SET x.updated_at = $ua, x.rev = $rev, x.sync_seq = $seq",
                  {"id": key, "owner": owner, "ua": ua, "rev": rev, "seq": revstamp.next_seq(store, owner)})


def _endpoint_stamps_before(store, owner: str, bundle: dict) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for t in bundle.get("edge_tombstones") or []:
        src, rel, dst = t.get("src"), t.get("rel"), t.get("dst")
        spec = q.sync_edge_spec(rel or "")
        if not spec or not src or not dst or _physical(src) or _physical(dst):
            continue
        for sl, sp, dl, dp in spec[2]:
            for label, field, nid in ((sl, sp, src), (dl, dp, dst), (sl, sp, dst), (dl, dp, src)):
                if (label, nid) in out:
                    continue
                rows = store.run(f"MATCH (x:{label}) WHERE x.{field} = $id AND x.owner_id = $owner "
                                 "RETURN x.updated_at AS ua", {"id": pkns.key(owner, nid), "owner": owner})
                if rows:
                    out[(label, nid)] = rows[0].get("ua") or ""
    return out


def skewed_upload_items(bundle: dict) -> list[str]:
    out: list[str] = []
    for n in bundle.get("nodes") or []:
        nid, ntype = n.get("id"), n.get("type")
        rid = run_state.run_id(nid)
        if rid is not None:
            nid = rid
        if not nid or not _SYNC_TYPES.get(ntype or "") or frag.prefix_mismatch(ntype, nid):
            continue
        if revstamp.beyond_ceiling(n.get("_updated_at") or ""):
            out.append(nid)
    for t in bundle.get("tombstones") or []:
        if t.get("node_id") and revstamp.beyond_ceiling(t.get("deleted_at") or ""):
            out.append(t["node_id"])
    for t in bundle.get("edge_tombstones") or []:
        src, rel, dst = t.get("src"), t.get("rel"), t.get("dst")
        if not q.sync_edge_spec(rel or "") or not src or not dst:
            continue
        if revstamp.beyond_ceiling(t.get("deleted_at") or ""):
            out.append(edge_ref(src, rel, dst))
    return out


def apply_upload(*, owner: str, bundle: dict, cfg=None, store=None) -> dict:
    if store is not None and isinstance(bundle, dict):
        pull_cursor = bundle.get("pull_cursor")
        if isinstance(pull_cursor, int) and pull_cursor > 0:
            horizon = get_tombstone_horizon(store)
            if horizon > 0 and pull_cursor < horizon:
                return {"executed": False, "full_resync": True, "tombstone_horizon": horizon,
                        "applied": 0, "skipped_stale": 0, "merged": 0, "edges": 0,
                        "deleted": 0, "resurrected": 0, "kept_deleted": 0,
                        "note": "cursor is older than tombstone GC horizon; perform a full resync before pushing"}
    if not revstamp.declares_clock_skew(bundle):
        skewed = skewed_upload_items(bundle)
        if skewed:
            warning = revstamp.clock_skew_warning(len(skewed))
            return {"executed": False, "applied": 0, "skipped_stale": 0, "merged": 0, "edges": 0,
                    "deleted": 0, "resurrected": 0, "kept_deleted": 0, "note": warning,
                    revstamp.CLOCK_SKEW: skewed, "warnings": [warning]}
    return apply_delta(owner=owner, bundle=bundle, cfg=cfg, store=store)


HUB_URL_ENV = "VINC_SYNC_URL"
DEFAULT_HUB = "https://mcp.vincs.io"
UNTRUSTED_HUB = "untrusted_hub"


def configured_hub() -> str:
    return (os.environ.get(HUB_URL_ENV) or "").strip().rstrip("/") or DEFAULT_HUB


def trusted_hub(base, *, upload: bool = False) -> tuple[str, dict | None]:
    hub = configured_hub()
    asked = base.strip().rstrip("/") if isinstance(base, str) else base
    if asked in (None, "") or asked == hub:
        return hub, None
    what = ("this upload carries the member key and this device's whole graph" if upload
            else "this pull trusts the run states it receives")
    return hub, {"error": UNTRUSTED_HUB, "note": (
        f"Refused: {what}, so it goes only to this device's hub ({hub}), and the request "
        f"named another one. Leave base out, or set {HUB_URL_ENV} where the Vinc app starts "
        f"its engine. Nothing was started.")}


class RemoteHTTP:

    def __init__(self, token: str, base: str | None = None):
        self.token = token
        self.base = base or DEFAULT_HUB

    def pull(self, since: int, everything: bool = False) -> dict:
        from vinc_mcp import syncclient
        return syncclient.pull(since=since, token=self.token, base=self.base,
                               everything=everything)

    def pull_entities(self, since: int) -> dict:
        from vinc_mcp import syncclient
        return syncclient.pull(since=since, token=self.token, base=self.base, only=ENTITY)

    def push(self, chunks: list[dict]) -> dict:
        from vinc_mcp import syncclient
        return syncclient.push(chunks, token=self.token, base=self.base)

    def docs_pull(self, since: int, everything: bool = False) -> dict:
        from vinc_mcp import syncclient
        return syncclient.docs_pull(since=since, token=self.token, base=self.base,
                                    everything=everything)

    def docs_push(self, payload: dict) -> dict:
        from vinc_mcp import syncclient
        return syncclient.docs_push(payload, token=self.token, base=self.base)


def push_local(store, cfg, *, owner: str, remote, entity: bool = False,
               _resynced: bool = False) -> dict:
    since = get_cursor(store, "push")
    bundle = export_delta(owner=owner, since=since, entity=entity, cfg=cfg, store=store)
    if not bundle.get("executed"):
        return {"phase": "push", "executed": False, "note": bundle.get("note")}
    nodes = bundle.get("nodes") or []
    tombs = bundle.get("tombstones") or []
    etombs = bundle.get("edge_tombstones") or []
    if not nodes and not (bundle.get("edges") or []) and not tombs and not etombs:
        return {"phase": "push", "executed": True, "sent": 0, "deletes": 0, "edge_deletes": 0,
                "cursor": since}
    held: list[dict] = []
    chunks = chunk_bundle(bundle, held=held)
    pull_cur = get_cursor(store, "pull")
    if pull_cur > 0:
        chunks = [{**ch, "pull_cursor": pull_cur} for ch in chunks]
    res = remote.push(chunks)
    if res.get("full_resync") and not _resynced:
        pull_apply(store, cfg, owner=owner, remote=remote, force_full=True)
        return push_local(store, cfg, owner=owner, remote=remote, entity=entity, _resynced=True)
    refused = _refused_ids(res)
    unsent = _held_names(held) - {n["id"] for ch in chunks for n in ch.get("nodes") or []}
    sent_nodes = [n for n in nodes if n.get("id") not in unsent]
    for n in sent_nodes:
        label = _SYNC_TYPES.get(n.get("type") or "")
        if label and n.get("id") not in refused:
            set_base(store, n["id"], label, _snapshot(label, n),
                     int(n.get("_rev") or 0), n.get("_updated_at") or "", owner)
    set_cursor(store, "push", bundle["next_cursor"])
    out = {"phase": "push", "executed": True, "sent": len(sent_nodes),
           "deletes": len(tombs), "edge_deletes": len(etombs), "remote": res,
           "cursor": bundle["next_cursor"]}
    if refused or held:
        _send_again(store, owner, bundle, refused | _held_names(held))
    if refused:
        out[revstamp.CLOCK_SKEW] = sorted(refused)
        out["warnings"] = [revstamp.clock_skew_warning(len(refused))]
    if held:
        out["held"] = held
        out["warnings"] = [*out.get("warnings", []), *(h["error"] for h in held)]
    return out


def _held_names(held: list[dict]) -> set:
    return {x for h in held for key in ("nodes", "deletes", "edge_deletes") for x in h.get(key) or []}


def _refused_ids(reply) -> set:
    got = (reply or {}).get(revstamp.CLOCK_SKEW) if isinstance(reply, dict) else None
    return {r for r in got if isinstance(r, str)} if isinstance(got, list) else set()


def _send_again(store, owner: str, bundle: dict, refused: set) -> None:
    for n in bundle.get("nodes") or []:
        nid = n.get("id")
        if nid not in refused or not _SYNC_TYPES.get(n.get("type") or ""):
            continue
        label, pk = _label_pk(n.get("type") or "")
        store.run(f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
                  "SET x.sync_seq = $seq",
                  {"id": pkns.key(owner, nid), "owner": owner,
                   "seq": revstamp.next_seq(store, owner)})
    for t in bundle.get("tombstones") or []:
        if t.get("node_id") in refused:
            store.run("MATCH (t:_Tombstone) WHERE t.node_id = $id AND t.owner_id = $owner "
                      "SET t.sync_seq = $seq",
                      {"id": pkns.key(owner, t["node_id"]), "owner": owner,
                       "seq": revstamp.next_seq(store, owner)})
    for t in bundle.get("edge_tombstones") or []:
        if edge_ref(t.get("src"), t.get("rel"), t.get("dst")) in refused:
            store.run("MATCH (t:_EdgeTombstone) WHERE t.owner_id = $owner AND t.src = $s "
                      "AND t.rel = $r AND t.dst = $d SET t.sync_seq = $seq",
                      {"owner": owner, "s": t.get("src"), "r": t.get("rel"), "d": t.get("dst"),
                       "seq": revstamp.next_seq(store, owner)})


def _reconcile_missing_after_resync(store, owner: str, remote_ids: set[str],
                                    *, entity: bool = False) -> int:
    domains = get_selected_domains(store)
    if not domains:
        return 0
    removed = 0
    kinds = list(_SYNC_TYPES.items()) if entity else [
        (k, lbl) for k, lbl in _SYNC_TYPES.items() if lbl != _ENTITY_LABEL]
    for kind, label in kinds:
        _, pk = _label_pk(kind)
        rows = store.run(
            f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.domain IN $d "
            f"RETURN n.{pk} AS id",
            {"o": owner, "d": domains},
        ) or []
        for r in rows:
            nid = pkns.strip(r.get("id") or "")
            if not nid or nid in remote_ids:
                continue
            if get_base(store, nid, owner) is None:
                continue
            store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id AND n.owner_id = $o DETACH DELETE n",
                      {"id": pkns.key(owner, nid), "o": owner})
            del_base(store, nid, owner)
            removed += 1
    return removed


def pull_apply(store, cfg, *, owner: str, remote, force_full: bool = False) -> dict:
    since = 0 if force_full else get_cursor(store, "pull")
    applied = skipped = deleted = pages = 0
    warnings: list[str] = []
    protected: set[str] = set()
    entity = False
    full_resync = force_full
    remote_ids: set[str] = set()
    while pages < 1000:
        page = remote.pull(since)
        if page.get("full_resync") and not full_resync:
            full_resync = True
            since = 0
            set_cursor(store, "pull", 0)
            remote_ids.clear()
            pages += 1
            continue
        entity = entity or ENTITY in (page.get("handles") or [])
        nodes = page.get("nodes") or []
        tombs = page.get("tombstones") or []
        if full_resync:
            for n in nodes:
                nid = n.get("id")
                if isinstance(nid, str) and nid:
                    remote_ids.add(nid)
        r = apply_delta(owner=owner, bundle=page, cfg=cfg, store=store, trusted_sender=True)
        applied += r["applied"]
        skipped += r["skipped_stale"]
        deleted += r.get("deleted", 0)
        warnings += r.get("warnings") or []
        protected.update(r.get(run_state.CODE) or [])
        pages += 1
        nxt = int(page.get("next_cursor", since))
        advanced = nxt > since
        if advanced:
            since = nxt
            set_cursor(store, "pull", since)
        if (not nodes and not tombs) or not advanced:
            break
    if full_resync:
        deleted += _reconcile_missing_after_resync(store, owner, remote_ids, entity=entity)
    out = {"phase": "pull", "applied": applied, "skipped_stale": skipped,
           "deleted": deleted, "pages": pages, "cursor": since, "warnings": warnings,
           "entity": entity}
    if full_resync:
        out["full_resync"] = True
    if protected:
        out[run_state.CODE] = sorted(protected)
    return out


def entity_catchup_state(store, owner: str) -> str:
    return revstamp.meta_get(store, f"{_ENTITY_CATCHUP}:{owner}", "")


def entity_catchup(store, cfg, *, owner: str, remote) -> dict:
    key = f"{_ENTITY_CATCHUP}:{owner}"
    state = revstamp.meta_get(store, key, "")
    out: dict = {"phase": "entity-catchup", "executed": True, "state": state, "ran": False}
    if state == _DONE:
        return out
    if state != _PULLED:
        ck = f"entity-pull:{owner}"
        since = get_cursor(store, ck)
        applied = pages = 0
        while pages < 1000:
            page = remote.pull_entities(since)
            if ENTITY not in (page.get("handles") or []):
                return {**out, "executed": False, "note": "the hub does not sync Entity"}
            r = apply_delta(owner=owner, bundle=page, cfg=cfg, store=store, trusted_sender=True)
            applied += r["applied"]
            pages += 1
            nxt = int(page.get("next_cursor", since))
            advanced = nxt > since
            if advanced:
                since = nxt
                set_cursor(store, ck, since)
            if (not page.get("nodes") and not page.get("tombstones")) or not advanced:
                break
        revstamp.meta_set(store, key, _PULLED)
        out.update(pulled=applied, pages=pages)
    bundle = export_delta(owner=owner, since=0, only_entity=True, cfg=cfg, store=store)
    if not bundle.get("executed"):
        return {**out, "executed": False, "note": bundle.get("note")}
    nodes = bundle.get("nodes") or []
    if nodes or bundle.get("edges") or bundle.get("tombstones") or bundle.get("edge_tombstones"):
        held: list[dict] = []
        chunks = chunk_bundle(bundle, held=held)
        res = remote.push(chunks)
        refused = _refused_ids(res) | _held_names(held)
        for n in nodes:
            label = _SYNC_TYPES.get(n.get("type") or "")
            if label and n.get("id") not in refused:
                set_base(store, n["id"], label, _snapshot(label, n),
                         int(n.get("_rev") or 0), n.get("_updated_at") or "", owner)
        if refused:
            _send_again(store, owner, bundle, refused)
        out["sent"] = len(nodes)
    revstamp.meta_set(store, key, _DONE)
    out.update(state=_DONE, ran=True)
    return out


def _compact_bytes(x) -> int:
    return len(json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _hub_body_limit() -> int:
    from vinc_mcp import hub_http
    return hub_http.MAX_BODY


def _doc_sizes(docs: list[dict]) -> list[int]:
    return [_compact_bytes(d) for d in docs]


def too_large_docs(payload: dict, sizes: list[int] | None = None) -> list[dict]:
    from vinc_mcp import syncclient
    limit = _hub_body_limit()
    docs = payload.get("docs") or []
    sizes = _doc_sizes(docs) if sizes is None else sizes
    empty = syncclient.docs_push_bytes({"docs": [], "tombstones": []})
    out = []
    for d, own in zip(docs, sizes):
        size = empty + own
        if size > limit:
            doc_id, title = d.get("doc_id") or "?", d.get("title") or ""
            out.append({"doc_id": doc_id, "title": title, "bytes": size, "limit": limit,
                        "error": (f"document {doc_id}" + (f" ({title})" if title else "")
                                  + f" is {size:,} bytes and the hub accepts at most {limit:,} bytes in "
                                  "one request, so it was not sent and stays queued; split it into "
                                  "smaller documents to sync it")})
    return out


def _chunk_docs(payload: dict, max_bytes: int | None = None, sizes: list[int] | None = None) -> list[dict]:
    if max_bytes is None:
        max_bytes = min(1_500_000, _hub_body_limit() * 3 // 8)
    docs = payload.get("docs") or []
    sizes = _doc_sizes(docs) if sizes is None else sizes
    skip = {t["doc_id"] for t in too_large_docs(payload, sizes)}
    groups: list[list[dict]] = []
    size = 0
    for d, own in zip(docs, sizes):
        if d.get("doc_id") in skip:
            continue
        n = own + 1
        if groups and size + n > max_bytes:
            groups.append([])
            size = 0
        if not groups:
            groups.append([])
        groups[-1].append(d)
        size += n
    out: list[dict] = [{"docs": g, "tombstones": []} for g in groups]
    marks: list[tuple[list, int]] = []
    cur: list[dict] = []
    m_size = 0
    for t in payload.get("tombstones") or []:
        b = _compact_bytes(t) + 1
        if cur and (m_size + b > max_bytes or len(cur) >= CHUNK_ITEMS):
            marks.append((cur, m_size))
            cur, m_size = [], 0
        cur.append(t)
        m_size += b
    if cur:
        marks.append((cur, m_size))
    if marks and out and size + marks[0][1] <= max_bytes and len(marks[0][0]) <= CHUNK_ITEMS:
        out[-1]["tombstones"] = marks.pop(0)[0]
    return out + [{"docs": [], "tombstones": m} for m, _ in marks]


def push_docs(store, cfg, *, owner: str, remote) -> dict:
    from . import docsync
    since = get_cursor(store, "docs-push")
    payload = docsync.export_docs(store, owner=owner, since=since)
    docs = payload.get("docs") or []
    tombs = payload.get("tombstones") or []
    if not docs and not tombs:
        return {"phase": "docs-push", "executed": True, "sent": 0, "deletes": 0,
                "cursor": since}
    sizes = _doc_sizes(docs)
    too_large = too_large_docs(payload, sizes)
    agg = {"applied": 0, "updated": 0, "skipped": 0, "deleted": 0}
    refused: set = set()
    for ch in _chunk_docs(payload, sizes=sizes):
        res = remote.docs_push(ch)
        for k in agg:
            agg[k] += int(res.get(k) or 0)
        refused |= _refused_ids(res)
    cursor = int(payload.get("cursor") or since)
    set_cursor(store, "docs-push", cursor)
    out = {"phase": "docs-push", "executed": True, "sent": len(docs) - len(too_large),
           "deletes": len(tombs), "remote": agg, "cursor": cursor}
    again = refused | {t["doc_id"] for t in too_large}
    if again:
        _send_docs_again(store, owner, payload, again)
    if refused:
        out[revstamp.CLOCK_SKEW] = sorted(refused)
        out["warnings"] = [revstamp.clock_skew_warning(len(refused))]
    if too_large:
        out["too_large"] = too_large
        out["warnings"] = [*out.get("warnings", []), *(t["error"] for t in too_large)]
    return out


def _send_docs_again(store, owner: str, payload: dict, refused: set) -> None:
    from . import docstore as ds
    for d in payload.get("docs") or []:
        if d.get("doc_id") in refused:
            store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $o "
                      "SET d.sync_seq = $seq",
                      {"id": pkns.key(owner, d["doc_id"]), "o": owner,
                       "seq": ds._next_doc_seq(store, owner)})
    for t in payload.get("tombstones") or []:
        if t.get("doc_id") in refused:
            store.run("MATCH (t:_DocTombstone) WHERE t.doc_id = $id AND t.owner_id = $o "
                      "SET t.sync_seq = $seq",
                      {"id": pkns.key(owner, t["doc_id"]), "o": owner,
                       "seq": ds._next_doc_seq(store, owner)})


def pull_docs(store, cfg, *, owner: str, remote) -> dict:
    from . import docsync
    since = get_cursor(store, "docs-pull")
    page = remote.docs_pull(since)
    r = docsync.import_docs(store, owner=owner, payload=page, trusted_sender=True)
    nxt = int(page.get("cursor") or since)
    if nxt > since:
        set_cursor(store, "docs-pull", nxt)
    return {"phase": "docs-pull", "executed": True,
            "applied": r.get("applied", 0), "updated": r.get("updated", 0),
            "skipped": r.get("skipped", 0), "deleted": r.get("deleted", 0),
            "cursor": max(nxt, since)}


def owner_counts(store, owner: str) -> dict:
    from . import graphmd
    out: dict = {}
    for label in _SYNC_LABELS:
        rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN count(n) AS c",
                         {"o": owner})
        out[label] = int((rows[0].get("c") if rows else 0) or 0)
    rows = store.run("MATCH (d:_DocMeta) WHERE d.owner_id = $o RETURN d.doc_id AS id",
                     {"o": owner})
    out["docs"] = sum(1 for r in rows or []
                      if not graphmd.is_conventions_doc_id(r.get("id") or ""))
    out["nodes"] = sum(out[lbl] for lbl in _SYNC_LABELS)
    left = 0
    for label in _UNSYNCED_LABELS:
        try:
            rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN count(n) AS c",
                             {"o": owner})
        except Exception:                    # noqa: BLE001 — 옛 스키마엔 표가 없을 수 있다
            continue
        left += int((rows[0].get("c") if rows else 0) or 0)
    out["left_behind"] = left
    return out


_UNSYNCED_LABELS = tuple(lbl for lbl in frag._OWNER_SCOPED_LABELS if lbl not in _SYNC_LABELS)


def push_everything(store, cfg, *, owners: list[str], remote) -> dict:
    from . import docsync
    rep: dict = {"phase": "push-all", "executed": False, "owners": {}, "nodes": 0,
                 "edges": 0, "docs": 0, "missing": 0, "kept_deleted": 0, "left_behind": 0,
                 "warnings": []}
    for owner in owners:
        before = owner_counts(store, owner)
        bundle = export_delta(owner=owner, since=0, everything=True, with_tombstones=False,
                              cfg=cfg, store=store)
        if not bundle.get("executed"):
            raise RuntimeError(bundle.get("note") or "could not read this device's graph")
        nodes = bundle.get("nodes") or []
        edges = bundle.get("edges") or []
        held: list[dict] = []
        chunks = chunk_bundle(bundle, held=held)
        carried = sum(len(ch.get("nodes") or []) for ch in chunks)
        node_res: dict = {}
        if chunks:
            node_res = remote.push(chunks)
        doc_payload = docsync.export_docs(store, owner=owner, everything=True)
        docs = doc_payload.get("docs") or []
        sizes = _doc_sizes(docs)
        too_large = too_large_docs(doc_payload, sizes)
        doc_res = {"applied": 0, "updated": 0, "skipped": 0}
        refused = list(node_res.get(revstamp.CLOCK_SKEW) or [])
        if docs:
            for ch in _chunk_docs({"docs": docs, "tombstones": []}, sizes=sizes):
                res = remote.docs_push(ch)
                for k in doc_res:
                    doc_res[k] += int(res.get(k) or 0)
                refused += res.get(revstamp.CLOCK_SKEW) or []
                rep["warnings"] += res.get("warnings") or []
        kept_deleted = int(node_res.get("kept_deleted") or 0)
        acked_nodes = (int(node_res.get("applied") or 0)
                       + int(node_res.get("skipped_stale") or 0) - kept_deleted)
        acked_docs = sum(doc_res.values())
        missing = (max(0, before["nodes"] - len(nodes))
                   + max(0, carried - kept_deleted - acked_nodes)
                   + max(0, before["docs"] - len(docs)) + max(0, len(docs) - acked_docs) + len(held))
        rep["left_behind"] += int(before.get("left_behind") or 0)
        rep["owners"][owner] = {"before": before, "sent_nodes": len(nodes),
                                "sent_edges": len(edges), "sent_docs": len(docs),
                                "acked_nodes": acked_nodes, "acked_docs": acked_docs,
                                "kept_deleted": kept_deleted, "missing": missing}
        rep["kept_deleted"] += kept_deleted
        rep["nodes"] += len(nodes)
        rep["edges"] += len(edges)
        rep["docs"] += len(docs)
        rep["missing"] += missing
        rep["warnings"] += node_res.get("warnings") or []
        if held:
            rep.setdefault("held", []).extend(held)
            rep["warnings"] += [h["error"] for h in held]
        if too_large:
            rep.setdefault("too_large", []).extend(too_large)
            rep["warnings"] += [t["error"] for t in too_large]
        if refused:
            rep.setdefault(revstamp.CLOCK_SKEW, []).extend(refused)
    rep["executed"] = True
    return rep


def pull_everything(store, cfg, *, owner: str, remote) -> dict:
    from . import docsync
    since = pages = received = applied = skipped = kept_deleted = 0
    nodes_mode = "everything"
    warnings: list[str] = []
    while pages < 1000:
        page = remote.pull(since, everything=True)
        if not page.get("everything"):
            nodes_mode = "topics"
        nodes = page.get("nodes") or []
        received += len(nodes)
        r = apply_delta(owner=owner, bundle={**page, "tombstones": [], "edge_tombstones": []},
                        cfg=cfg, store=store, trusted_sender=True)
        applied += int(r.get("applied") or 0)
        skipped += int(r.get("skipped_stale") or 0)
        kept_deleted += int(r.get("kept_deleted") or 0)
        warnings += r.get("warnings") or []
        pages += 1
        nxt = int(page.get("next_cursor", since) or since)
        if not nodes or nxt <= since:
            break
        since = nxt
    first = remote.docs_pull(0, everything=True)
    docs = list(first.get("docs") or [])
    docs_mode = "everything"
    if not first.get("everything"):
        docs_mode = "delta"
        cur = int(first.get("cursor") or 0)
        for _ in range(1000):
            if cur <= 0:
                break
            page = remote.docs_pull(cur)
            more = page.get("docs") or []
            nxt = int(page.get("cursor") or cur)
            docs += more
            if not more or nxt <= cur:
                break
            cur = nxt
    dres = docsync.import_docs(store, owner=owner, payload={"docs": docs, "tombstones": []},
                               trusted_sender=True)
    acked_docs = sum(int(dres.get(k) or 0) for k in ("applied", "updated", "skipped"))
    missing = max(0, received - (applied + skipped)) + max(0, len(docs) - acked_docs)
    return {"phase": "pull-all", "executed": True, "received_nodes": received,
            "applied": applied, "skipped_stale": skipped, "kept_deleted": kept_deleted,
            "pages": pages, "nodes_mode": nodes_mode,
            "received_docs": len(docs), "acked_docs": acked_docs, "docs_mode": docs_mode,
            "missing": missing, "after": owner_counts(store, owner), "warnings": warnings}


_ONESHOT_KEY = "oneshot:birth-resync-v1"


def ensure_birth_resync(store) -> bool:
    if revstamp.meta_get(store, _ONESHOT_KEY, "") == "done":
        return False
    set_cursor(store, "push", 0)
    set_cursor(store, "pull", 0)
    return True


def run(store, cfg, *, owner: str, remote) -> dict:
    switched = reset_cursors_on_account_change(store, remote)
    resynced = ensure_birth_resync(store)
    pu = pull_apply(store, cfg, owner=owner, remote=remote)
    docs_ok = hasattr(remote, "docs_pull") and hasattr(remote, "docs_push")
    if docs_ok:
        try:
            dpu = pull_docs(store, cfg, owner=owner, remote=remote)
        except Exception as e:
            dpu = {"phase": "docs-pull", "executed": False, "error": str(e)}
    else:
        dpu = {"phase": "docs-pull", "executed": False, "note": "remote lacks doc sync"}
    entity = bool(pu.get("entity"))
    ph = push_local(store, cfg, owner=owner, remote=remote, entity=entity)
    if entity and hasattr(remote, "pull_entities"):
        ec = entity_catchup(store, cfg, owner=owner, remote=remote)
    else:
        ec = {"phase": "entity-catchup", "executed": False, "note": "the hub does not sync Entity"}
    if docs_ok:
        try:
            dph = push_docs(store, cfg, owner=owner, remote=remote)
        except Exception as e:
            dph = {"phase": "docs-push", "executed": False, "error": str(e)}
    else:
        dph = {"phase": "docs-push", "executed": False, "note": "remote lacks doc sync"}
    if resynced:
        revstamp.meta_set(store, _ONESHOT_KEY, "done")
    return {"executed": True, "pull": pu, "push": ph,
            "docs_pull": dpu, "docs_push": dph, "entity_catchup": ec, "birth_resync": resynced,
            "account_switched": switched}
