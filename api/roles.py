from __future__ import annotations

import datetime
import difflib
import re

from store import validity
from store import failure_codes as fc, pkns
from store.backend import open_store
from store.config import load_config

from . import events, query as q, readkit, role_contract


def _summaries(rows: list[dict]) -> dict:
    out = {}
    day = role_contract.today()
    for row in rows:
        nid = pkns.strip(row["id"])
        props = q._props_to_obj(row.get("props"))
        if role_contract.is_role(nid, row.get("domain"), props, valid_until=row.get("valid_until"), day=day):
            shown = {k: v for k, v in row.items() if k != "valid_until"}
            until = (role_contract.querybase.interval_day(row.get("valid_until"))
                     or role_contract.querybase.interval_day(props.get("valid_until")))
            shown_props = {k: props[k] for k in ("job_title", "team", "team_role") if k in props}
            if until:
                shown_props["valid_until"] = until
            out[nid] = {**shown, "id": nid, "mission": row.get("mission") or props.get("mission") or "",
                        "props": shown_props}
    return out


RESOLVE_LIMIT = 500
LIST_DEFAULT_LIMIT = 100
LIST_MAX_LIMIT = 1000
_TITLE_COLUMNS = ("RETURN n.concept_id AS id, n.title AS title, n.domain AS domain, n.props AS props, "
                  + validity.expr("n", "until") + " AS valid_until")


def clamp_limit(value) -> int:
    return readkit.clamp_limit(value, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)


def titles(*, owner: str, store, cfg=None) -> list[str]:
    cfg = cfg or load_config()
    day = role_contract.today()
    out, offset = [], 0
    while True:
        got = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND "
            "n.concept_id STARTS WITH $prefix " + _TITLE_COLUMNS + " ORDER BY n.concept_id SKIP $offset LIMIT $fetch",
            {"owner": owner, "prefix": pkns.key(owner, role_contract.ID_PREFIX), "offset": offset,
             "fetch": LIST_MAX_LIMIT}), cfg, store=store)
        if not got.get("executed"):
            return out
        rows = got["rows"]
        out += [str(r["title"]) for r in rows if r.get("title") and role_contract.is_role(
            pkns.strip(r["id"]), r.get("domain"), q._props_to_obj(r.get("props")),
            valid_until=r.get("valid_until"), day=day)]
        if len(rows) < LIST_MAX_LIMIT:
            return out
        offset += len(rows)
CANDIDATES = 3
MISS_NOTE = ("No role has this id, slug or title. A role id is concept:agent-<name>; pass the slug "
             "(agent-<name>), the bare name or the title. A miss is not proof the role does not exist: "
             "check the candidates, or omit role to list the roster.")


def _name(text) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def _core(name: str) -> str:
    return name.removeprefix("concept-").removeprefix("agent-")


def _resolve(raw: str, *, owner, cfg, store, pick: bool = True) -> dict:
    got = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id STARTS WITH "
                                "$prefix " + _COLUMNS + " ORDER BY n.concept_id LIMIT $fetch",
                                {"owner": owner, "prefix": pkns.key(owner, role_contract.ID_PREFIX),
                                 "fetch": RESOLVE_LIMIT}), cfg, store=store)
    if not got.get("executed"):
        return _error(got)
    roles = sorted(_summaries(got["rows"]).values(), key=lambda r: r["id"])
    asked = _core(_name(raw.removeprefix("concept:")))
    if not asked:
        return {"candidates": []}
    keys = {r["id"]: (r["id"][len(role_contract.ID_PREFIX):], _core(_name(r.get("title")))) for r in roles}
    exact = [r for r in roles if asked in keys[r["id"]]]
    if pick and len(exact) == 1:
        return {"id": exact[0]["id"]}

    def score(r):
        slug, title = keys[r["id"]]
        return max(difflib.SequenceMatcher(None, asked, k).ratio() + (0.2 if k and (asked in k or k in asked) else 0)
                   for k in (slug, title))
    ranked = exact or sorted((r for r in roles if score(r) >= 0.5), key=lambda r: (-score(r), r["id"]))
    return {"candidates": [{"id": r["id"], "title": r.get("title") or ""} for r in ranked[:CANDIDATES]]}


def _procedure_titles(page: list[dict], props_of: dict, *, owner, cfg, store) -> dict | None:
    ids = {r["id"]: [p for p in props_of.get(r["id"], {}).get("procedures") or []
                     if isinstance(p, str) and p.startswith(PROCEDURE_PREFIX)] for r in page}
    wanted = sorted({p for v in ids.values() for p in v})
    titles = {}
    if wanted:
        got = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id IN $ids "
                                    "RETURN n.concept_id AS id, n.title AS title",
                                    {"owner": owner, "ids": [pkns.key(owner, i) for i in wanted]}), cfg, store=store)
        if not got.get("executed"):
            return _error(got)
        titles = {pkns.strip(r["id"]): r.get("title") or "" for r in got["rows"]}
    for r in page:
        r["tier"] = props_of.get(r["id"], {}).get("tier") or ""
        r["procedures"] = [{"id": p, "title": titles[p]} for p in ids[r["id"]] if p in titles]
    return None


PROCEDURE_PREFIX = "concept:procedure-"
POLICY_PREFIX = "decision:policy-"
DECISION_PREFIX = "decision:"


def _error(got: dict) -> dict:
    return {"error": got.get("error"), "note": got.get("note", "")}


def _clamp_limits(policy: dict, budget) -> dict:
    rule = policy.get("rule")
    limits = rule.get("limits") if isinstance(rule, dict) else None
    if not isinstance(limits, dict) or not isinstance(budget, dict):
        return policy
    clamped, warnings = dict(limits), []
    for k, v in limits.items():
        cap = budget.get(k)
        if (isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(cap, (int, float))
                and not isinstance(cap, bool) and v > cap):
            clamped[k] = cap
            warnings.append(f"policy {policy['id']}: rule.limits.{k} {v} is above the role budget {cap}; "
                            f"clamped to {cap}, since a policy only narrows")
    if not warnings:
        return policy
    return {**policy, "rule": {**rule, "limits": clamped}, "warnings": warnings}


def _procedures(props: dict, *, owner: str, cfg, store, detail: bool = False,
                about: list[str] | tuple = ()) -> tuple[list[dict], list[dict], list[dict]] | dict:
    ids = [p for p in props.get("procedures") or [] if isinstance(p, str) and p.startswith(PROCEDURE_PREFIX)]
    governs: dict[str, list[str]] = {}
    decides: dict[str, list[str]] = {}
    if ids:
        edges = q.node_edges(nodes=ids, owner=owner, type="ABOUT", dir="in", limit=1000, cfg=cfg, store=store)
        if not edges.get("executed"):
            return _error(edges)
        for e in edges["edges"]:
            src = str(e.get("from", ""))
            if e.get("type") != "ABOUT" or e.get("to") not in ids:
                continue
            if src.startswith(POLICY_PREFIX):
                governs.setdefault(e["to"], []).append(src)
            elif detail and src.startswith(DECISION_PREFIX):
                decides.setdefault(e["to"], []).append(src)
    policy_ids = sorted({x for v in governs.values() for x in v})
    other_ids = sorted({x for v in decides.values() for x in v} | (set(about) if detail else set()))
    if not ids and not other_ids:
        return [], [], []
    stored: dict[str, dict] = {}
    wanted = sorted(set(policy_ids) | set(other_ids))
    if wanted:
        got = q.execute(q.QueryPlan("roles", "MATCH (n:Decision) WHERE n.owner_id = $owner AND n.decision_id IN $ids "
                                    "RETURN n.decision_id AS id, n.title AS title, n.domain AS domain, n.props AS props",
                                    {"owner": owner, "ids": [pkns.key(owner, i) for i in wanted]}), cfg, store=store)
        if not got.get("executed"):
            return _error(got)
        stored = {pkns.strip(r["id"]): r for r in got["rows"]}
    policies = [{"id": pid, "title": stored[pid].get("title") or "",
                 "rule": q._props_to_obj(stored[pid].get("props")).get("rule") or {},
                 **({"domain": stored[pid].get("domain") or ""} if detail else {})}
                for pid in policy_ids if pid in stored]
    policies = [_clamp_limits(p, props.get("budget")) for p in policies]
    decisions = [{"id": did, "title": stored[did].get("title") or "", "domain": stored[did].get("domain") or ""}
                 for did in other_ids if did in stored]
    if not ids:
        return [], policies, decisions
    known = {p["id"] for p in policies}
    cols = ("RETURN n.concept_id AS id, n.title AS title, n.one_liner AS one_liner, n.domain AS domain, "
            "n.props AS props, n.rev AS rev") if detail else "RETURN n.concept_id AS id, n.title AS title, n.props AS props"
    found = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id IN $ids " + cols,
                                  {"owner": owner, "ids": [pkns.key(owner, i) for i in ids]}), cfg, store=store)
    if not found.get("executed"):
        return _error(found)
    rows = {pkns.strip(r["id"]): r for r in found["rows"]}
    procedures = []
    left = role_contract.STEPS_BYTES
    for pid in ids:
        if pid not in rows:
            continue
        entry = {"id": pid, "policies": [x for x in sorted(governs.get(pid, [])) if x in known]}
        steps = role_contract.steps_of(q._props_to_obj(rows[pid].get("props")))
        if steps:
            size = sum(len(s.encode("utf-8")) for s in steps)
            entry["title"] = rows[pid].get("title") or ""
            if size <= left:
                entry["steps"], left = steps, left - size
            else:
                entry["steps_left_out"] = len(steps)
        if detail:
            r = rows[pid]
            entry.update(title=r.get("title") or "", one_liner=r.get("one_liner") or "", domain=r.get("domain") or "",
                         props=q._props_to_obj(r.get("props")), rev=r.get("rev"),
                         decisions=[x for x in sorted(set(decides.get(pid, []))) if x in stored])
        procedures.append(entry)
    return procedures, policies, decisions


def common_rules(agent_id: str, *, owner: str, cfg, store, budget=None, detail: bool = False) -> list[dict] | dict:
    got = q.execute(q.QueryPlan("roles", "MATCH (n:Decision) WHERE n.owner_id = $owner AND n.decision_id STARTS WITH $prefix "
                                "RETURN n.decision_id AS id, n.title AS title, n.domain AS domain, n.props AS props "
                                "ORDER BY n.decision_id",
                                {"owner": owner, "prefix": pkns.key(owner, POLICY_PREFIX)}), cfg, store=store)
    if not got.get("executed"):
        return _error(got)
    out = []
    for r in got["rows"]:
        props = q._props_to_obj(r.get("props"))
        scope = role_contract.scope_of(props)
        if scope is None or not role_contract.scope_applies(scope, agent_id):
            continue
        out.append(_clamp_limits({"id": pkns.strip(r["id"]), "title": r.get("title") or "",
                                  "rule": props.get("rule") or {}, "scope": scope,
                                  **({"domain": r.get("domain") or ""} if detail else {})}, budget))
    return out


_COLUMNS = ("RETURN n.concept_id AS id, n.title AS title, n.domain AS domain, "
            "n.one_liner AS mission, n.props AS props, " + validity.expr("n", "until") + " AS valid_until")


def _space_nodes(*, owner, cfg, store) -> dict:
    ids = (role_contract.VOCABULARY_ID, role_contract.DEFAULTS_CONCEPT)
    got = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id IN $ids "
                                "RETURN n.concept_id AS id, n.props AS props",
                                {"owner": owner, "ids": [pkns.key(owner, i) for i in ids]}), cfg, store=store)
    if not got.get("executed"):
        return {}
    return {pkns.strip(r["id"]): q._props_to_obj(r.get("props")) for r in got["rows"]}


def _with_space_vocabulary(node: dict, declared) -> dict:
    space = declared.get("vocabulary") if isinstance(declared, dict) else None
    if not isinstance(space, dict) or not space or role_contract.output_contract.vocabulary_problems(space):
        return node
    props = dict(node["node"].get("props") or {})
    own = props.get("vocabulary") if isinstance(props.get("vocabulary"), dict) else {}
    merged = {}
    for k in role_contract.output_contract.VOCABULARY_KEYS:
        theirs = space.get(k) if isinstance(space.get(k), dict) else {}
        mine = own.get(k) if isinstance(own.get(k), dict) else {}
        if theirs or mine:
            merged[k] = {**theirs, **mine}
    props["vocabulary"] = merged
    return {**node, "node": {**node["node"], "props": props}}


def _space_defaults(props) -> dict | None:
    if not isinstance(props, dict) or role_contract.output_contract.defaults_problems(props):
        return None
    return props


def _role_run_stats(store, owner: str, cfg, day: str | None = None) -> dict[str, dict]:
    today = day or role_contract.today()
    try:
        cutoff = (datetime.date.fromisoformat(today) - datetime.timedelta(days=30)).isoformat()
    except ValueError:
        cutoff = today
    got = q.execute(q.QueryPlan(
        "roles",
        "MATCH (e:Episode) WHERE e.owner_id = $owner AND e.episode_id STARTS WITH $prefix "
        "RETURN e.date AS date, e.props AS props",
        {"owner": owner, "prefix": pkns.key(owner, events.RUN_PREFIX)},
    ), cfg, store=store)
    if not got.get("executed"):
        return {}
    stats: dict[str, dict] = {}
    for row in got["rows"]:
        props = q._props_to_obj(row.get("props"))
        role = events.role_id(props.get("role"))
        if not role:
            continue
        date = str(row.get("date") or "").strip()
        entry = stats.setdefault(role, {"recent_runs_30d": 0, "last_run_at": None})
        if date:
            if date >= cutoff:
                entry["recent_runs_30d"] += 1
            if not entry["last_run_at"] or date > entry["last_run_at"]:
                entry["last_run_at"] = date
    return stats


def _resolved(raw: str, base: dict, *, owner, cfg, store, detail: bool, resolve: bool,
              run_stats: dict[str, dict] | None = None) -> dict:
    if not resolve:
        return {**base, "executed": True, "found": False}
    found = _resolve(raw, owner=owner, cfg=cfg, store=store,
                     pick=not raw.startswith(("agent-", role_contract.ID_PREFIX)))
    if "error" in found:
        return {**base, **found}
    if "id" not in found:
        return {**base, "executed": True, "found": False, **found, "note": MISS_NOTE}
    got = read(found["id"], owner=owner, store=store, cfg=cfg, detail=detail, resolve=False, run_stats=run_stats)
    return {**got, "resolved_from": raw} if got.get("found") else got


def read(role: str | None = None, *, owner: str | None = None, store=None, cfg=None,
         limit: int | None = None, offset: int = 0, roster: bool = False, detail: bool = False,
         resolve: bool = True, run_stats: dict[str, dict] | None = None) -> dict:
    out = _read(role, owner=owner, store=store, cfg=cfg, limit=limit, offset=offset,
                roster=roster, detail=detail, resolve=resolve, run_stats=run_stats)
    return {**out, "gate_kinds": role_contract.gate_kinds()} if out.get("executed") else out


ROLE_BATCH_MAX = 25


def read_many(ids, *, owner: str | None = None, store=None, cfg=None, detail: bool = False) -> dict:
    base = {"kind": "roles", "executed": False}
    wanted = [str(i).strip() for i in (ids or []) if str(i).strip()]
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    if not wanted or len(wanted) > ROLE_BATCH_MAX or len(set(wanted)) != len(wanted):
        return {**base, "error": f"roles takes 1 to {ROLE_BATCH_MAX} distinct ids", fc.KEY: fc.INVALID_ROLE_PAGINATION}
    cfg = cfg or load_config()
    owns = store is None
    if owns:
        store = open_store(cfg)
    if store is None:
        return {**base, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}
    try:
        stats = _role_run_stats(store, owner, cfg)
        reads = [read(i, owner=owner, store=store, cfg=cfg, detail=detail, resolve=False, run_stats=stats)
                 for i in wanted]
    finally:
        if owns:
            store.close()
    return {**base, "executed": True, "reads": reads, "count": len(reads)}


def _read(role: str | None, *, owner: str | None, store, cfg, limit: int | None, offset: int,
          roster: bool, detail: bool, resolve: bool, run_stats: dict[str, dict] | None = None) -> dict:
    base = {"kind": "role" if role else "roles", "executed": False}
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    if roster and limit is None:
        limit = 100
    if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
            or limit is not None and (isinstance(limit, bool) or not isinstance(limit, int)
                                     or not 1 <= limit <= (100 if roster else 1000))):
        return {**base, "error": "invalid role pagination", fc.KEY: fc.INVALID_ROLE_PAGINATION}
    raw = str(role or "").strip()
    rid = raw
    if rid and not rid.startswith("concept:"):
        rid = "concept:" + rid
    cfg = cfg or load_config()
    owns = store is None
    if owns:
        store = open_store(cfg)
    if store is None:
        return {**base, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}
    try:
        if rid and not role_contract.is_role_id(rid):
            return _resolved(raw, base, owner=owner, cfg=cfg, store=store, detail=detail, resolve=resolve,
                             run_stats=run_stats)
        params = {"owner": owner, "prefix": pkns.key(owner, role_contract.ID_PREFIX)}
        guard = "n.concept_id = $id" if rid else "n.concept_id STARTS WITH $prefix"
        tail = " ORDER BY n.concept_id"
        if rid:
            params["id"] = pkns.key(owner, rid)
        elif limit is not None:
            params.update(offset=offset, fetch=limit + 1)
            tail += " SKIP $offset LIMIT $fetch"
        result = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND "
            + guard + " " + _COLUMNS + tail, params), cfg, store=store)
        if not result["executed"]:
            return {**base, "error": result.get("error"), "note": result.get("note", "")}
        candidates = result["rows"]
        more = not rid and limit is not None and len(candidates) > limit
        if not rid and limit is not None:
            candidates = candidates[:limit]
        indexed = _summaries(candidates)
        rows = sorted(indexed.values(), key=lambda r: r["id"])
        if not rid:
            props_of = {pkns.strip(c["id"]): q._props_to_obj(c.get("props")) for c in candidates}
            failed = _procedure_titles(rows, props_of, owner=owner, cfg=cfg, store=store)
            if failed:
                return {**base, **failed}
        if rid and rid not in indexed:
            return _resolved(raw, base, owner=owner, cfg=cfg, store=store, detail=detail, resolve=resolve,
                             run_stats=run_stats)
        if not rid:
            page = rows if limit is not None else rows[offset:]
            out = {**base, "executed": True, "roles": page, "count": len(page)}
            if limit is not None:
                out["next_offset"] = offset + len(candidates) if more else None
            if not roster or not page:
                return {**out, **({"relations": []} if roster else {})}
            edges = q.node_edges(nodes=[r["id"] for r in page], owner=owner,
                                 limit=5000, cfg=cfg, store=store)
        else:
            node = q.node(rid, owner=owner, cfg=cfg, store=store)
            if not node.get("executed") or not node.get("found"):
                return {**base, **{k: v for k, v in node.items() if k != "kind"}}
            space = _space_nodes(owner=owner, cfg=cfg, store=store)
            node = _with_space_vocabulary(node, space.get(role_contract.VOCABULARY_ID))
            edges = q.node_edges(rid, owner=owner, limit=5000, cfg=cfg, store=store)
        if not edges.get("executed"):
            return {**base, "error": edges.get("error"), "note": edges.get("note", "")}
        if edges.get("edges_truncated"):
            return {**base, "error": "role relation read exceeded the edge limit"}
        peer_ids = {e[k] for e in edges["edges"] for k in ("from", "to")
                    if role_contract.is_role_id(e[k]) and e[k] not in indexed}
        if peer_ids:
            peers_result = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE "
                "n.owner_id = $owner AND n.concept_id IN $ids " + _COLUMNS,
                {"owner": owner, "ids": [pkns.key(owner, n) for n in sorted(peer_ids)]}), cfg, store=store)
            if not peers_result["executed"]:
                return {**base, "error": peers_result.get("error"), "note": peers_result.get("note", "")}
            indexed.update(_summaries(peers_result["rows"]))
        relations = [e for e in edges["edges"] if e["from"] in indexed and e["to"] in indexed
                     and e["type"] in ("PREREQUISITE_OF", "RELATED_TO", "RETURNS_TO")]
        if not rid:
            return {**out, "relations": relations}
        peers = sorted({e["from"] for e in relations} | {e["to"] for e in relations})
        has_decision = any(
            e["type"] == "ABOUT" and e["to"] == rid
            and str(e["from"]).startswith(DECISION_PREFIX)
            and not str(e["from"]).startswith(POLICY_PREFIX)
            for e in edges["edges"]
        )
        about = sorted({e["from"] for e in edges["edges"] if e["type"] == "ABOUT" and e["to"] == rid
                        and str(e["from"]).startswith(DECISION_PREFIX)}) if detail else []
        got = _procedures(node["node"].get("props") or {}, owner=owner, cfg=cfg, store=store, detail=detail, about=about)
        if isinstance(got, dict):
            return {**base, **got}
        procedures, policies, decisions = got
        common = common_rules(rid, owner=owner, cfg=cfg, store=store,
                              budget=(node["node"].get("props") or {}).get("budget"), detail=detail)
        if isinstance(common, dict):
            return {**base, **common}
        scoped = {p["id"]: p for p in common}
        policies = [{**p, "scope": scoped[p["id"]]["scope"]} if p["id"] in scoped else p for p in policies]
        bound = {p["id"] for p in policies}
        policies += [p for p in common if p["id"] not in bound]
        known = {d["id"] for d in decisions}
        defaults = _space_defaults(space.get(role_contract.DEFAULTS_CONCEPT))
        resolved = role_contract.output_contract.effective(node["node"].get("props") or {}, defaults)
        stats = run_stats if run_stats is not None else _role_run_stats(store, owner, cfg)
        role_stats = stats.get(rid) or {"recent_runs_30d": 0, "last_run_at": None}
        return {**base, "executed": True, "found": True, "node": node["node"],
                "has_decision": has_decision, "run_stats": role_stats,
                **({"effective": resolved} if defaults or "effort" in resolved else {}),
                **({"defaults": {"id": role_contract.DEFAULTS_CONCEPT, **defaults}} if defaults else {}),
                "relations": relations, "peers": [indexed[n] for n in peers],
                **({"procedures": procedures} if procedures else {}), **({"policies": policies} if policies else {}),
                **({"warnings": warned} if (warned := [w for p in policies for w in p.get("warnings") or []]) else {}),
                **({"decisions": decisions, "agent_decisions": [d for d in about if d in known]} if decisions else {})}
    finally:
        if owns:
            store.close()


def hosts(host: str | None = None, *, owner: str | None = None, store=None, cfg=None) -> dict:
    from vinc_mcp import host_adapters
    base = {"kind": "role_hosts", "owner": owner}
    if not owner:
        return {**base, "executed": False, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    known = host_adapters.ids()
    if host is not None and host not in known:
        return {**base, "executed": True, "found": False,
                "note": "no built-in host adapter has this id; known: " + ", ".join(known)}
    wanted = (host,) if host is not None else known
    got = q.execute(q.QueryPlan("roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id IN $ids "
                                "RETURN n.concept_id AS id, n.props AS props",
                                {"owner": owner, "ids": [pkns.key(owner, host_adapters.node_id(h)) for h in wanted]}),
                    cfg or load_config(), store=store)
    if not got.get("executed"):
        return {**base, "executed": False, "error": got.get("error"), "note": got.get("note", "")}
    space = {pkns.strip(r["id"]): q._props_to_obj(r.get("props")) for r in got["rows"]}
    return {**base, "executed": True, "found": True,
            "hosts": [host_adapters.resolve(h, space.get(host_adapters.node_id(h))) for h in wanted]}


def rules(role: str | None, *, owner: str | None = None, host: str | None = None, store=None, cfg=None) -> dict:
    from vinc_mcp import rule_catalog
    base = {"kind": "role_rules", "owner": owner}
    if not owner:
        return {**base, "executed": False, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    if not isinstance(role, str) or not role.strip():
        return {**base, "executed": True, "found": True, "catalog": rule_catalog.catalog(),
                "hows": list(rule_catalog.HOWS)}
    cfg = cfg or load_config()
    got = read(role, owner=owner, store=store, cfg=cfg)
    if not got.get("executed") or not got.get("found"):
        return {**base, **{k: v for k, v in got.items() if k != "kind"}}
    held = hosts(host, owner=owner, store=store, cfg=cfg)
    if not held.get("executed") or not held.get("found"):
        return {**base, **{k: v for k, v in held.items() if k not in ("kind", "owner")}}
    node = got["node"]
    return {**base, "executed": True, "found": True, "id": node.get("id"), "rev": node.get("rev"),
            **rule_catalog.view(node.get("props") or {}, held["hosts"])}
