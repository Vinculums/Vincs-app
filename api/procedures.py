from __future__ import annotations

from store import failure_codes as fc, pkns
from store.backend import open_store
from store.config import load_config

from . import query as q, readkit, role_contract
from .roles import POLICY_PREFIX, PROCEDURE_PREFIX, _procedures

KINDS = {"procedure": (PROCEDURE_PREFIX, "Concept", "concept_id"),
         "policy": (POLICY_PREFIX, "Decision", "decision_id")}
PLURAL = {"procedure": "procedures", "policy": "policies"}
DEFAULT_PAGE = 100
MAX_PAGE = 1000


def clamp_limit(value) -> int:
    return readkit.clamp_limit(value, default=DEFAULT_PAGE, maximum=MAX_PAGE)


def _listing(kind: str, *, owner: str, limit: int | None, offset: int, cfg, store) -> dict:
    prefix, label, col = KINDS[kind]
    params = {"owner": owner, "prefix": pkns.key(owner, prefix)}
    tail = f" ORDER BY n.{col}"
    if limit is not None:
        params.update(offset=offset, fetch=limit + 1)
        tail += " SKIP $offset LIMIT $fetch"
    extra = ", n.one_liner AS one_liner" if label == "Concept" else ""
    got = q.execute(q.QueryPlan(PLURAL[kind], f"MATCH (n:{label}) WHERE n.owner_id = $owner AND n.{col} STARTS WITH "
                                f"$prefix RETURN n.{col} AS id, n.title AS title, n.domain AS domain, "
                                f"n.props AS props{extra}" + tail, params), cfg, store=store)
    base = {"kind": PLURAL[kind], "executed": False}
    if not got.get("executed"):
        return {**base, "error": got.get("error"), "note": got.get("note", "")}
    rows = got["rows"]
    more = limit is not None and len(rows) > limit
    rows = rows[:limit] if limit is not None else rows[offset:]
    items = []
    for r in rows:
        props = q._props_to_obj(r.get("props"))
        item = {"id": pkns.strip(r["id"]), "title": r.get("title") or "", "domain": r.get("domain") or ""}
        if label == "Concept":
            item["one_liner"] = r.get("one_liner") or ""
        else:
            item["statement"] = props.get("statement") if isinstance(props.get("statement"), str) else ""
            scope = role_contract.scope_of(props)
            if scope is not None:
                item["scope"] = scope
                item["rule"] = props.get("rule") if isinstance(props.get("rule"), dict) else {}
        items.append(item)
    out = {**base, "executed": True, PLURAL[kind]: items, "count": len(items)}
    if limit is not None:
        out["next_offset"] = offset + len(rows) if more else None
    return out


def _procedure(pid: str, *, owner: str, cfg, store) -> dict:
    base = {"kind": "procedure", "executed": False}
    got = _procedures({"procedures": [pid]}, owner=owner, cfg=cfg, store=store, detail=True)
    if isinstance(got, dict):
        return {**base, **got}
    procedures, policies, decisions = got
    if not procedures:
        return {**base, "executed": True, "found": False}
    entry = procedures[0]
    known = {d["id"]: d for d in decisions}
    return {**base, "executed": True, "found": True, "node": {
                "id": pid, "title": entry.get("title") or "", "domain": entry.get("domain") or "",
                "one_liner": entry.get("one_liner") or "", "props": entry.get("props") or {}, "rev": entry.get("rev")},
            "policies": [{k: v for k, v in p.items() if k != "warnings"} for p in policies],
            "decisions": [known[d] for d in entry.get("decisions") or [] if d in known]}


def _policy(pid: str, *, owner: str, cfg, store) -> dict:
    base = {"kind": "policy", "executed": False}
    node = q.node(pid, owner=owner, cfg=cfg, store=store)
    if not node.get("executed"):
        return {**base, **{k: v for k, v in node.items() if k != "kind"}}
    if not node.get("found"):
        return {**base, "executed": True, "found": False}
    edges = q.node_edges(pid, owner=owner, type="ABOUT", dir="out", limit=1000, cfg=cfg, store=store)
    if not edges.get("executed"):
        return {**base, "error": edges.get("error"), "note": edges.get("note", "")}
    stored = node["node"]
    return {**base, "executed": True, "found": True, "node": {
                "id": pid, "title": stored.get("title") or "", "domain": stored.get("domain") or "",
                "props": stored.get("props") or {}, "rev": stored.get("rev")},
            "governs": sorted({str(e["to"]) for e in edges["edges"]
                               if e.get("type") == "ABOUT" and e.get("from") == pid})}


def read(kind: str, item: str | None = None, *, owner: str | None = None, store=None, cfg=None,
         limit: int | None = None, offset: int = 0) -> dict:
    prefix = KINDS[kind][0]
    base = {"kind": kind if item else PLURAL[kind], "executed": False}
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
            or limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)
                                     or not 1 <= limit <= MAX_PAGE)):
        return {**base, "error": f"invalid {kind} pagination", fc.KEY: fc.INVALID_ROLE_PAGINATION}
    pid = str(item or "").strip()
    if pid and not pid.startswith(prefix):
        pid = prefix + pid
    if item is not None and (not pid or pid == prefix or any(c.isspace() for c in pid)):
        return {**base, "executed": True, "found": False}
    cfg = cfg or load_config()
    owns = store is None
    if owns:
        store = open_store(cfg)
    if store is None:
        return {**base, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}
    try:
        if not pid:
            return _listing(kind, owner=owner, limit=limit, offset=offset, cfg=cfg, store=store)
        return (_procedure if kind == "procedure" else _policy)(pid, owner=owner, cfg=cfg, store=store)
    finally:
        if owns:
            store.close()
