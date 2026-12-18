from __future__ import annotations

import datetime as dt
import json
import re

from store import pkns
from store import validity as _vy
from store.querybase import (
    DOC_MIRROR_PREFIX,
    _props_to_obj,
    doc_id_of,
    holds_during,
    interval_value,
    mirror_id,
    resolve_as_of,
    time_scope,
    validity_state,
)

FIELDS = ("created_at", "updated_at", "content_time", "valid_from", "valid_until",
          "superseded_by")
KINDS = {"concept": ("Concept", "concept_id"), "record": ("Record", "record_id"),
         "decision": ("Decision", "decision_id"), "episode": ("Episode", "episode_id")}

LINEAGE_CAP = 256

_EARLIEST_ZONE = dt.timedelta(hours=14)
_DATE_ONLY = re.compile(r"\d{4}(?:-\d{2}){0,2}")


def instant(value):
    if not value:
        return None
    value = str(value).strip()
    if re.fullmatch(r"\d{4}(?:-\d{2}){0,2}", value):
        scope = time_scope(value)
        if scope:
            value = scope[0]
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=dt.timezone.utc) if parsed.tzinfo is None else parsed.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def _start_instant(value):
    start = instant(value)
    if start is not None and _DATE_ONLY.fullmatch(str(value).strip()):
        return start - _EARLIEST_ZONE
    return start


def overlaps_scope(valid_from, valid_until, scope):
    vf, vu = instant(valid_from), instant(valid_until)
    if (valid_from and vf is None) or (valid_until and vu is None):
        return holds_during(valid_from, valid_until, scope)
    start, end = instant(scope[0]), instant(scope[1])
    if start is None or end is None:
        return holds_during(valid_from, valid_until, scope)
    return bool((vf is None or vf < end) and (vu is None or start < vu)
                and not (vf and vu and vf >= vu))


def interval_visible(valid_from, valid_until, *, mode=None, historical: bool = False,
                     scope=None, now=None) -> bool:
    if mode == "current":
        state = metadata({"valid_from": valid_from or None,
                          "valid_until": valid_until or None}, now=now)["validity"]
        return state not in ("historical", "future")
    if scope is not None:
        return overlaps_scope(valid_from, valid_until, scope)
    if historical:
        return True
    return validity_state(valid_from, valid_until, now=now) != "historical"


def row_visible(row: dict, *, mode=None, historical: bool = False,
                scope=None, now=None) -> bool:
    t = row.get("temporal") if isinstance(row.get("temporal"), dict) else None
    if mode == "current":
        if t is not None:
            return (t.get("validity") not in ("historical", "future")
                    and t.get("claim_status") != "superseded")
        return interval_visible(row.get("valid_from"), row.get("valid_until"),
                                mode="current", now=now)
    src = t if t is not None else row
    return interval_visible(src.get("valid_from"), src.get("valid_until"),
                            mode=mode, historical=historical, scope=scope, now=now)


def known_at_state(created_at, known_scope_or_until) -> bool | None:
    if known_scope_or_until is None:
        return True
    if isinstance(known_scope_or_until, tuple):
        until = instant(known_scope_or_until[1])
    elif isinstance(known_scope_or_until, dt.datetime):
        until = known_scope_or_until
    else:
        until = instant(known_scope_or_until)
    if until is None:
        return True
    created = instant(created_at)
    if created is None:
        return None
    return created < until


def decision_in_force(temporal: dict, *, as_of_scope=None) -> bool:
    if temporal.get("claim_status") in ("conflict", "cycle", "superseded", "unknown"):
        return False
    if as_of_scope is None:
        return temporal.get("validity") == "current"
    return overlaps_scope(temporal.get("valid_from"), temporal.get("valid_until"), as_of_scope)


def metadata(row, *, now=None, scope=None):
    props = _props_to_obj(row.get("props_raw", row.get("props")))
    out = {key: row.get(key) or None for key in FIELDS}
    out["created_at"] = row.get("created_at") or row.get("created") or None
    if row.get("kind", row.get("node_kind")) == "episode":
        out["content_time"] = row.get("content_time") or row.get("date") or None
    if row.get("kind", row.get("node_kind")) == "decision":
        for key in ("valid_from", "valid_until"):
            out[key] = out[key] or props.get(key) or None
    out["superseded_by"] = out["superseded_by"] or props.get("superseded_by") or None
    ends = {k: out[k] for k in ("valid_from", "valid_until")}
    out.update({k: interval_value(v, stamps=True) or None for k, v in ends.items()})
    vf, vu = instant(out["valid_from"]), instant(out["valid_until"])
    now = instant(now) if now else dt.datetime.now(dt.timezone.utc)
    invalid = any(ends[k] and instant(out[k]) is None for k in ends)
    invalid = invalid or bool(vf and vu and vf >= vu)
    if invalid:
        state = "unknown"
    elif vu and now >= vu:
        state = "historical"
    elif vf and now < _start_instant(out["valid_from"]):
        state = "future"
    elif not vf and not vu:
        state = "unknown"
    else:
        state = "current"
    out.update(validity=state, interval_known=bool(vf or vu) and not invalid,
               interval_invalid=bool(invalid),
               holds_in_scope=(overlaps_scope(out["valid_from"], out["valid_until"], scope)
                               if scope and not invalid else None),
               supersession=[], supersedes=[], claim_status="unscoped", conflicts=[])
    return out


FLAT = FIELDS + ("validity",)


def stamp(row, source=None, **kw):
    row["temporal"] = metadata(source if source is not None else row, **kw)
    for key in FIELDS:
        row.setdefault(key, row["temporal"][key])
    row.setdefault("validity", row["temporal"]["validity"])
    return row


def drop_flat(result):
    for key in ("rows", "node_hits"):
        for row in result.get(key) or []:
            if isinstance(row, dict) and isinstance(row.get("temporal"), dict):
                for field in FLAT:
                    row.pop(field, None)
    return result


def mode_scope(mode, historical, as_of, query):
    if mode not in (None, "general", "current", "historical"):
        raise ValueError("mode must be general, current or historical")
    if mode == "current" and historical:
        raise ValueError("current mode conflicts with historical=true")
    scope, info = resolve_as_of(as_of, query)
    if mode == "current" and as_of:
        raise ValueError("current mode conflicts with as_of; use general or historical")
    if mode == "current":
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        scope = time_scope(today)
        info = {"mode": "current", "as_of": today, "from": scope[0], "until": scope[1], "source": "clock"}
    return bool(historical or mode == "historical"), scope, info


def node_sources(store, ids, *, owner=None):
    out = {}
    for kind, (label, pk) in KINDS.items():
        selected = sorted({i for i in ids if i and i.split(":", 1)[0] == kind})
        if not selected:
            continue
        cols = [f"n.{pk} AS id", "n.props AS props_raw", "n.updated_at AS updated_at", "n.owner_id AS owner_id"]
        if kind != "episode":
            cols.append("n.created AS created")
        if kind in ("record", "concept"):
            cols.append("n.content_time AS content_time")
        if kind == "episode":
            cols.append("n.date AS content_time")
        if kind in ("record", "concept", "decision"):
            cols += [_vy.expr("n", "from") + " AS valid_from", _vy.expr("n", "until") + " AS valid_until"]
        own = " AND n.owner_id = $owner" if owner else ""
        rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} IN $ids{own} RETURN " + ", ".join(cols),
                         {"ids": pkns.keys(owner, selected), "owner": owner or ""}) or []
        for row in rows:
            row = dict(row)
            nid = pkns.strip(row.get("id") or "")
            out[nid] = {**row, "kind": kind}
    entity_ids = sorted({
        i for i in ids
        if i and ":" in i and i.split(":", 1)[0] not in ("concept", "record", "decision", "episode", "bridge", "domain")
    })
    if entity_ids:
        own = " AND n.owner_id = $owner" if owner else ""
        rows = store.run(
            f"MATCH (n:Entity) WHERE n.entity_id IN $ids{own} "
            "RETURN n.entity_id AS id, n.props AS props_raw, n.updated_at AS updated_at, n.owner_id AS owner_id, "
            "n.created AS created, n.content_time AS content_time, "
            + _vy.expr("n", "from") + " AS valid_from, " + _vy.expr("n", "until") + " AS valid_until",
            {"ids": pkns.keys(owner, entity_ids), "owner": owner or ""}) or []
        for row in rows:
            row = dict(row)
            nid = pkns.strip(row.get("id") or "")
            out[nid] = {**row, "kind": "entity"}
    mirrors = {nid: doc_id_of(nid) for nid in out if nid.startswith(DOC_MIRROR_PREFIX)}
    docs = doc_sources(store, mirrors.values(), owner=owner)
    for nid, doc_id in mirrors.items():
        if doc_id in docs:
            out[nid].update({key: docs[doc_id].get(key) for key in FIELDS})
            out[nid]["doc_id"] = doc_id
    return out


def doc_sources(store, ids, *, owner=None):
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    own = " AND d.owner_id = $owner" if owner else ""
    cols = ", ".join(_vy.column("d", k) for k in FIELDS)
    return {r.get("id"): r for r in store.run(
        f"MATCH (d:_DocMeta) WHERE d.doc_id IN $ids{own} "
        f"RETURN d.doc_id AS id, d.title AS t, {cols}",
        {"ids": pkns.keys(owner, ids), "owner": owner or ""}) or []}


def supersession_edges(store, sources, *, owner=None):
    edges = []
    for kind in ("record", "decision", "concept"):
        label, pk = KINDS[kind]
        ids = [nid for nid, r in sources.items() if r.get("kind") == kind]
        if not ids:
            continue
        own = " AND a.owner_id = $owner AND b.owner_id = $owner" if owner else " AND a.owner_id = b.owner_id"
        for r in store.run(f"MATCH (a:{label})-[e:SUPERSEDES]->(b:{label}) "
                           f"WHERE (a.{pk} IN $ids OR b.{pk} IN $ids){own} "
                           f"RETURN a.{pk} AS new, b.{pk} AS old, e.evidence AS evidence",
                           {"ids": pkns.keys(owner, ids), "owner": owner or ""}) or []:
            new, old = pkns.strip(r.get("new") or ""), pkns.strip(r.get("old") or "")
            if kind == "concept" and not all(i.startswith(DOC_MIRROR_PREFIX) for i in (new, old)):
                continue
            edges.append({"new": new, "old": old, "evidence": str(r.get("evidence") or "").strip()})
    return edges


def claim_key(row):
    p = _props_to_obj(row.get("props_raw", row.get("props")))
    if not all(k in p and p[k] is not None for k in ("entity", "predicate", "scope")):
        return None
    if not p["entity"] or not p["predicate"]:
        return None
    return (row.get("owner_id"),) + tuple(json.dumps(p[k], sort_keys=True) for k in ("entity", "predicate", "scope"))


def annotate_claims(hits, sources, edges, *, scope=None):
    by_id = {h["id"]: h for h in hits if h.get("id")}
    adjacency = {}
    for edge in edges:
        if edge["evidence"]:
            adjacency.setdefault(edge["new"], set()).add(edge["old"])

    def reaches(start, target):
        seen, todo = set(), list(adjacency.get(start, ()))
        while todo:
            nid = todo.pop()
            if nid == target:
                return True
            if nid not in seen:
                seen.add(nid)
                todo.extend(adjacency.get(nid, ()))
        return False

    cyclic = {nid for nid in adjacency if reaches(nid, nid)}
    retired = set()
    for edge in edges:
        new, old = edge["new"], edge["old"]
        if new not in by_id or old not in by_id:
            continue
        n, o = by_id[new]["temporal"], by_id[old]["temporal"]
        cycle = new in cyclic or old in cyclic if edge["evidence"] else False
        key = claim_key(sources.get(new, {}))
        comparable = key is not None and key == claim_key(sources.get(old, {}))
        comparable = comparable and n["interval_known"] and o["interval_known"] and (
            _interval(n)[0] < _interval(o)[1] and _interval(o)[0] < _interval(n)[1])
        status = "cycle" if cycle else "unsupported" if not edge["evidence"] else "comparable" if comparable else "uncomparable"
        o["supersession"].append({**edge, "status": status})
        n["supersedes"].append({**edge, "status": status})
        if cycle:
            n["claim_status"] = o["claim_status"] = "cycle"
        elif edge["evidence"] and comparable and (n["holds_in_scope"] if scope else n["validity"] == "current"):
            o["claim_status"] = "superseded"
            retired.add(old)
    groups = {}
    for nid, hit in by_id.items():
        key = claim_key(sources.get(nid, {}))
        if key is not None:
            groups.setdefault((hit.get("kind"), key), []).append(hit)
            if hit["temporal"]["claim_status"] == "unscoped":
                hit["temporal"]["claim_status"] = "date_unknown" if hit["temporal"]["validity"] == "unknown" else "candidate"
    for group in groups.values():
        active = [h for h in group if h["id"] not in retired and h["temporal"]["interval_known"] and not h["temporal"]["interval_invalid"] and (
            h["temporal"]["holds_in_scope"] if scope else h["temporal"]["validity"] == "current")]
        missing = object()
        values = {h["id"]: _props_to_obj(sources.get(h["id"], {}).get("props_raw")).get("value", missing)
                  for h in active}
        intervals = {h["id"]: _interval(h["temporal"]) for h in active}
        for hit in active:
            value = values[hit["id"]]
            if value is missing:
                continue
            for other in active:
                other_value = values[other["id"]]
                if other is hit or other_value is missing or value == other_value:
                    continue
                left, right = intervals[hit["id"]], intervals[other["id"]]
                if left[0] < right[1] and right[0] < left[1]:
                    hit["temporal"]["conflicts"].append(other["id"])
                    if hit["temporal"]["claim_status"] != "cycle":
                        hit["temporal"]["claim_status"] = "conflict"
    return retired


def _interval(t):
    return (instant(t["valid_from"]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
            instant(t["valid_until"]) or dt.datetime.max.replace(tzinfo=dt.timezone.utc))


def _demoting(e):
    return bool(e.get("evidence")) and e.get("status") in ("comparable", "uncomparable")


def chain_moved_on(context):
    older = {}
    for row in context:
        for e in row["temporal"].get("supersession") or ():
            if _demoting(e):
                older.setdefault(e.get("new"), set()).add(row.get("id"))
    todo = [r.get("id") for r in context if r["temporal"]["validity"] == "current"]
    moved = {r.get("id") for r in context if r["temporal"]["validity"] == "historical"}
    reached = set()
    while todo:
        for old in older.get(todo.pop(), ()):
            if old not in reached:
                reached.add(old)
                todo.append(old)
    return frozenset(moved | reached)


def superseded_old_end(row, current_ids=frozenset(), moved_on=frozenset()):
    own_current = row["temporal"]["validity"] == "current"
    return any(_demoting(e) and (not own_current or e.get("new") in current_ids or e.get("new") in moved_on)
               for e in row["temporal"].get("supersession") or ())


def current_order(rows, sources=None, window=None, moved_on=frozenset()):
    sources = sources or {}
    def relevance(r):
        if "rrf_score" in r or "score" in r:
            return (float(r.get("rrf_score") or r.get("score") or 0),)
        return (r.get("hit_tokens", 0), r.get("title_tokens", 0), -float(r.get("distance") or 0))
    if window is None:
        rows.sort(key=lambda r: (r["temporal"]["validity"] != "current", tuple(-v for v in relevance(r))))
    else:
        current_ids = frozenset(r.get("id") for r in rows if r["temporal"]["validity"] == "current")
        demote = lambda r: superseded_old_end(r, current_ids, moved_on)  # noqa: E731
        rows.sort(key=lambda r: tuple(-v for v in relevance(r)))
        rows[:window] = sorted(rows[:window], key=lambda r: 2 if demote(r)
                               else 0 if r["temporal"]["validity"] == "current" else 1)
    groups = {}
    for i, row in enumerate(rows):
        key = claim_key(sources.get(row.get("id"), {}))
        if key and row["temporal"]["interval_known"]:
            groups.setdefault((row.get("kind"), key, relevance(row), row["temporal"]["validity"]), []).append(i)
    for positions in groups.values():
        ordered = sorted((rows[i] for i in positions), key=lambda r: instant(r["temporal"]["valid_from"]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
        for i, row in zip(positions, ordered):
            rows[i] = row
    if window == 0:
        rows.sort(key=demote)


def authorship(props):
    props = _props_to_obj(props)
    out = {}
    if props.get("unverified") is True:
        out["unverified"] = True
    who = props.get("authored_by")
    if isinstance(who, str) and who.strip():
        out["authored_by"] = who.strip()
    return out


def finish_nodes(store, hits, *, owner=None, scope=None, current=False, known_at=None, stats=None,
                 window=None, now=None):
    sources = node_sources(store, [h.get("id") for h in hits], owner=owner)
    edges, seen_edges = [], set()
    exhausted = True
    for _ in range(8):
        found = supersession_edges(store, sources, owner=owner)
        for edge in found:
            key = (edge["new"], edge["old"])
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append(edge)
        lineage = {e[k] for e in edges for k in ("new", "old")}
        missing = lineage - sources.keys()
        if not missing:
            exhausted = False
            break
        if len(lineage) > LINEAGE_CAP:
            break
        loaded = node_sources(store, missing, owner=owner)
        if not loaded:
            break
        sources.update(loaded)
    for hit in hits:
        hit.setdefault("kind", sources.get(hit.get("id"), {}).get("kind", ""))
        stamp(hit, sources.get(hit.get("id"), hit), scope=scope, now=now)
        hit.update(authorship(sources.get(hit.get("id"), {}).get("props_raw")))
    if known_at:
        until = instant(time_scope(known_at)[1])
        if stats is not None:
            stats.setdefault("known_hidden", set()).update(
                h["id"] for h in hits if known_at_state(h["temporal"]["created_at"], until) is False)
            stats.setdefault("known_unknown", set()).update(
                h["id"] for h in hits if known_at_state(h["temporal"]["created_at"], until) is None)
        hits[:] = [h for h in hits if known_at_state(h["temporal"]["created_at"], until) is not False]
    represented = {h["id"] for h in hits if h.get("id")}
    context = list(hits)
    for nid, source in sources.items():
        if nid not in represented:
            extra = stamp({"id": nid, "kind": source["kind"]}, source, scope=scope, now=now)
            if not known_at or known_at_state(extra["temporal"]["created_at"], time_scope(known_at)) is not False:
                context.append(extra)
    retired = annotate_claims(context, sources, [] if exhausted else edges,
                              scope=None if current else scope)
    if exhausted:
        for hit in hits:
            hit["temporal"]["supersession_incomplete"] = True
            hit["temporal"]["claim_status"] = "unknown"
    if current:
        if stats is not None:
            stats.setdefault("current_hidden", set()).update(
                h["id"] for h in hits if h["id"] in retired or not row_visible(h, mode="current", now=now))
        hits[:] = [h for h in hits if h["id"] not in retired and row_visible(h, mode="current", now=now)]
        moved_on = chain_moved_on(context)
        current_order(hits, sources, window=window, moved_on=moved_on)
        if stats is not None and window is not None:
            ids = frozenset(h["id"] for h in hits if h["temporal"]["validity"] == "current")
            stats["old_ends"] = {h["id"] for h in hits if superseded_old_end(h, ids, moved_on)}
    return hits


def finish_docs(store, rows, *, owner=None, scope=None, current=False, known_at=None,
                stats=None, now=None):
    docs = {r.get("doc_id"): r for r in rows if r.get("doc_id")}
    hits = [{"id": mirror_id(did), "kind": "concept",
             **{key: row.get("temporal", row).get(key) for key in FIELDS}}
            for did, row in docs.items()]
    finish_nodes(store, hits, owner=owner, scope=scope, current=current, known_at=known_at,
                 stats=stats, now=now)
    states = {doc_id_of(h["id"]): h["temporal"] for h in hits}
    if current:
        rows[:] = [r for r in rows if r.get("doc_id") in states]
    for row in rows:
        if row.get("doc_id") in states:
            row["temporal"] = dict(states[row["doc_id"]])


_real_finish_docs = finish_docs


def _default_doc_id(row: dict) -> str:
    rid = str(row.get("id") or "")
    return str(row.get("doc_id") or (rid.rsplit("#", 1)[0] if "#" in rid else ""))


def filter_doc_rows(store, rows: list[dict], *, owner=None, mode=None,
                    historical: bool = False, scope=None, known_at=None,
                    known_until=None, doc_id_fn=None, doc_validity=None,
                    now=None, keep_temporal: bool = True,
                    on_validity_cut=None) -> dict:
    get_doc = doc_id_fn or _default_doc_id
    out = list(rows)
    dropped_validity_ids: set[str] = set()
    dropped_known_ids: set[str] = set()
    dropped_validity_rows = 0
    dropped_lineage_rows = 0
    dropped_known_rows = 0
    doc_states: dict[str, dict] = {}
    if not out:
        if mode == "current" and on_validity_cut is not None:
            on_validity_cut(0)
        return {"rows": out, "dropped_validity_ids": dropped_validity_ids,
                "dropped_known_ids": dropped_known_ids,
                "dropped_validity_rows": 0, "dropped_lineage_rows": 0,
                "dropped_known_rows": 0, "doc_states": doc_states}
    cutoff = known_until
    if cutoff is None and known_at:
        ts = time_scope(known_at)
        cutoff = instant(ts[1]) if ts else None
    if cutoff is not None and mode != "current" and hasattr(store, "run"):
        ids = [get_doc(r) for r in out]
        meta = doc_sources(store, ids, owner=owner)
        kept = []
        for r, did in zip(out, ids):
            if known_at_state((meta.get(did) or {}).get("created_at"), cutoff) is False:
                dropped_known_rows += 1
                if did:
                    dropped_known_ids.add(did)
            else:
                kept.append(r)
        out = kept
    if mode == "current" and out:
        for r in out:
            r["doc_id"] = get_doc(r)
        meta = doc_sources(store, [r.get("doc_id") for r in out], owner=owner)
        stamp_kw = {"scope": scope, **({"now": now} if now is not None else {})}
        for r in out:
            stamp(r, meta.get(r.get("doc_id"), {}), **stamp_kw)
        visible = []
        for r in out:
            if row_visible(r, mode="current", now=now):
                visible.append(r)
            else:
                dropped_validity_rows += 1
                if r.get("doc_id"):
                    dropped_validity_ids.add(r["doc_id"])
        if on_validity_cut is not None:
            on_validity_cut(dropped_validity_rows)
        pre_lin = list(visible)
        fstats: dict = {}
        finish_kw = {"owner": owner, "scope": scope, "current": True, "known_at": known_at}
        if now is not None:
            finish_kw["now"] = now
        if finish_docs is _real_finish_docs:
            finish_kw["stats"] = fstats
        finish_docs(store, visible, **finish_kw)
        kept_obj_ids = {id(r) for r in visible}
        known_mirrors = {doc_id_of(nid) for nid in fstats.get("known_hidden", ())}
        for r in pre_lin:
            if id(r) not in kept_obj_ids:
                did = r.get("doc_id") or ""
                if did in known_mirrors:
                    dropped_known_rows += 1
                    if did:
                        dropped_known_ids.add(did)
                else:
                    dropped_validity_rows += 1
                    dropped_lineage_rows += 1
                    if did:
                        dropped_validity_ids.add(did)
        doc_states = {r["doc_id"]: dict(r["temporal"]) for r in visible if r.get("doc_id") and "temporal" in r}
        if not keep_temporal:
            for r in visible:
                r.pop("temporal", None)
        out = visible
    elif (scope is not None or not historical) and out:
        vmap = doc_validity
        if vmap is None and hasattr(store, "run"):
            meta = doc_sources(store, [get_doc(r) for r in out], owner=owner)
            vmap = {did: (str(m.get("valid_from") or ""), str(m.get("valid_until") or ""))
                    for did, m in meta.items()}
        if vmap:
            kept = []
            for r in out:
                did = get_doc(r)
                vf, vu = vmap.get(did, ("", ""))
                if interval_visible(vf, vu, mode=mode, historical=historical, scope=scope, now=now):
                    kept.append(r)
                else:
                    dropped_validity_rows += 1
                    if did:
                        dropped_validity_ids.add(did)
            out = kept
    return {"rows": out, "dropped_validity_ids": dropped_validity_ids,
            "dropped_known_ids": dropped_known_ids,
            "dropped_validity_rows": dropped_validity_rows,
            "dropped_lineage_rows": dropped_lineage_rows,
            "dropped_known_rows": dropped_known_rows,
            "doc_states": doc_states}


def filter_node_hits(store, hits: list[dict], *, owner=None, mode=None,
                     historical: bool = False, scope=None, known_until=None,
                     validity_map: dict | None = None, stats: dict | None = None,
                     track_distance: bool = False, now=None) -> tuple[list[dict], int]:
    out = list(hits)
    fresh_dropped = 0
    if not out:
        return out, 0
    if validity_map is not None and (mode == "current" or scope is not None or not historical):
        gone = stats.setdefault("dropped_ids", set()) if stats is not None else set()
        kept = []
        for h in out:
            hid = h.get("id")
            iv = validity_map.get(hid, ("", ""))
            if interval_visible(*iv, mode=mode, historical=historical, scope=scope, now=now):
                kept.append(h)
            else:
                if hid not in gone:
                    gone.add(hid)
                    fresh_dropped += 1
                if stats is not None:
                    stats["dropped_not_current"] = len(gone)
                    if track_distance:
                        try:
                            d = float(h.get("distance"))
                        except (TypeError, ValueError):
                            d = None
                        if d is not None and d < stats.get("best_dropped_distance", float("inf")):
                            stats["best_dropped_distance"] = d
        out = kept
    if known_until is not None and mode != "current" and out:
        sources = node_sources(store, [h.get("id") for h in out], owner=owner)
        gone_k = stats.setdefault("known_hidden", set()) if stats is not None else set()
        kept = []
        for h in out:
            created = metadata(sources.get(h.get("id"), {}))["created_at"]
            if known_at_state(created, known_until) is False:
                gone_k.add(h.get("id"))
            else:
                kept.append(h)
        out = kept
    return out, fresh_dropped
