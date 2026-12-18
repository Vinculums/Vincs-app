from __future__ import annotations

from store import validity
from store import path_index, pkns, temporal_predicate
from store.querybase import _props_to_obj, holds_during, interval_value, time_scope

_KINDS = {
    "record": ("Record", "record_id", "columns", True),
    "decision": ("Decision", "decision_id", "columns", True),
    "concept": ("Concept", "concept_id", "columns", True),
    "bridge": ("Bridge", "bridge_id", None, True),
    "episode": ("Episode", "episode_id", "date", False),
    "entity": ("Entity", "entity_id", "columns", True),
}
_NOT_ENTITY = frozenset(_KINDS) | {"domain"}


def parse(as_of: str | None, known_at: str | None):
    info: dict = {}
    scopes = []
    for name, value in (("as_of", as_of), ("known_at", known_at)):
        v = (value or "").strip()
        if not v:
            scopes.append(None)
            continue
        scope = time_scope(v)
        if scope is None:
            raise ValueError(f"invalid {name} {value!r}: use YYYY, YYYY-MM or YYYY-MM-DD")
        scopes.append(scope)
        info[name] = {"value": v, "from": scope[0], "until": scope[1]}
    return scopes[0], scopes[1], info


def _by_kind(ids) -> dict[str, list[str]]:
    by_kind: dict[str, list[str]] = {}
    for nid in sorted({i for i in ids if isinstance(i, str)}):
        kind = nid.split(":", 1)[0]
        if ":" in nid and kind not in _NOT_ENTITY:
            kind = "entity"
        if kind in _KINDS:
            by_kind.setdefault(kind, []).append(nid)
    return by_kind


def _verdict_columns(interval: str | None, has_created: bool) -> list[str]:
    cols = []
    if interval in ("columns", "props"):
        cols.append(temporal_predicate.holds_column("n"))
    elif interval == "date":
        cols.append(f"{temporal_predicate.episode_starts_before('n')} AS holds")
    if has_created:
        cols.append("coalesce(n.created, '') AS created")
    return cols


def query_verdicts(store, ids, *, owner: str | None, as_of_scope) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for kind, nids in _by_kind(ids).items():
        label, pk, interval, has_created = _KINDS[kind]
        cols = [f"n.{pk} AS id"] + _verdict_columns(interval, has_created)
        scope = " WHERE n.owner_id = $owner" if owner else ""
        rows = store.run(f"UNWIND $ids AS k MATCH (n:{label} {{{pk}: k}}){scope} "
                         f"RETURN {', '.join(cols)}",
                         {"ids": pkns.keys(owner, nids), "owner": owner or "",
                          **temporal_predicate.params(as_of_scope)}) or []
        for r in rows:
            out[pkns.strip(r.get("id") or "")] = {
                "holds": r.get("holds") is not False, "created": str(r.get("created") or ""),
                "has_created": has_created}
    return out


def _scan_verdicts(store, ids, *, owner: str | None, as_of_scope) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for kind, nids in _by_kind(ids).items():
        label, pk, interval, has_created = _KINDS[kind]
        cols = [f"n.{pk} AS id"]
        if interval == "columns":
            cols += [validity.expr("n", "from") + " AS vf", validity.expr("n", "until") + " AS vu"]
        if interval == "props":
            cols.append("n.props AS props")
        if interval == "date":
            cols.append("n.date AS date")
        if has_created:
            cols.append("n.created AS created")
        scope = " AND n.owner_id = $owner" if owner else ""
        rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} IN $ids{scope} "
                         f"RETURN {', '.join(cols)}",
                         {"ids": pkns.keys(owner, nids), "owner": owner or ""})
        for r in rows:
            vf, vu = r.get("vf"), r.get("vu")
            if interval == "props":
                props = _props_to_obj(r.get("props"))
                vf, vu = props.get("valid_from"), props.get("valid_until")
            vf, vu = interval_value(vf, stamps=True), interval_value(vu, stamps=True)
            date = str(r.get("date") or "")
            holds = True
            if as_of_scope is not None:
                holds = (holds_during(date, "", as_of_scope) if date
                         else holds_during(vf, vu, as_of_scope))
            out[pkns.strip(r.get("id") or "")] = {
                "holds": holds, "created": str(r.get("created") or ""),
                "has_created": has_created}
    return out


class Gate:

    def __init__(self, store, ids, *, owner, as_of_scope, known_scope):
        self.as_of, self.known = as_of_scope, known_scope
        read = query_verdicts if path_index.enabled(store) else _scan_verdicts
        self.times = read(store, ids, owner=owner, as_of_scope=as_of_scope)
        self.hidden_validity = self.hidden_known = 0
        self.hidden_known_ids: set[str] = set()
        self.unknown_known: set[str] = set()

    def _holds(self, t: dict) -> bool:
        return self.as_of is None or t["holds"]

    def _known(self, nid: str, t: dict) -> bool:
        if self.known is None:
            return True
        created = t["created"][:10]
        if not created:
            self.unknown_known.add(nid)
            return True
        return created < self.known[1]

    def keep(self, nid: str) -> bool:
        t = self.times.get(nid)
        if t is None:
            return True
        if not self._holds(t):
            self.hidden_validity += 1
            return False
        if not self._known(nid, t):
            self.hidden_known += 1
            self.hidden_known_ids.add(nid)
            return False
        return True

    def stamp(self, res: dict, info: dict) -> dict:
        res["time_scope"] = {**res.get("time_scope", {}), **info} if isinstance(
            res.get("time_scope"), dict) else info
        if self.as_of is not None:
            res["validity_filtered"] = int(res.get("validity_filtered") or 0) + self.hidden_validity
        if self.known is not None:
            res["known_at_filtered"] = self.hidden_known
            res["known_at_unknown"] = len(self.unknown_known)
            if self.unknown_known:
                res["known_at_note"] = ("nodes with no stored creation time were kept and "
                                        "counted in known_at_unknown; their recording time "
                                        "is not known")
        return res


KINDS = ("neighbors", "graph", "path", "recall")


def apply(kind: str, res, *, store, owner, as_of=None, known_at=None, seed=None):
    if kind not in KINDS:
        raise ValueError(f"temporal_read does not filter {kind!r} results")
    if not isinstance(res, dict) or not ((as_of or "").strip() or (known_at or "").strip()):
        return res
    try:
        a, k, info = parse(as_of, known_at)
    except ValueError as exc:
        return {"executed": False, "error": f"invalid_time_scope: {exc}", "note": str(exc)}
    if not res.get("executed", True):
        return res
    ids: list[str] = []
    if kind == "neighbors":
        ids = [n.get("id") for n in res.get("neighbors") or []]
    elif kind == "graph":
        ids = [n.get("id") for n in res.get("nodes") or []]
    elif kind == "path":
        ids = [i for p in res.get("paths") or [] for i in p.get("ids") or []]
    elif kind == "recall":
        ids = [r.get("id") for r in res.get("rows") or []]
    gate = Gate(store, [i for i in ids if i and i != seed], owner=owner,
                as_of_scope=a, known_scope=k)
    keep = gate.keep
    if kind == "neighbors":
        kept = [n for n in res.get("neighbors") or [] if keep(n.get("id"))]
        by_rel: dict[str, int] = {}
        for n in kept:
            by_rel[n.get("rel")] = by_rel.get(n.get("rel"), 0) + 1
        res.update(neighbors=kept, by_rel=by_rel, count=len(kept))
    elif kind == "graph":
        nodes = [n for n in res.get("nodes") or [] if n.get("id") == seed or keep(n.get("id"))]
        alive = {n.get("id") for n in nodes}
        res["nodes"] = nodes
        res["edges"] = [e for e in res.get("edges") or []
                        if e.get("source") in alive and e.get("target") in alive]
    elif kind == "path":
        paths = [p for p in res.get("paths") or [] if all(keep(i) for i in p.get("ids") or [])]
        res["paths"], res["count"] = paths, len(paths)
        res["found"] = bool(paths)
    elif kind == "recall":
        res["rows"] = [r for r in res.get("rows") or [] if keep(r.get("id"))]
    return gate.stamp(res, info)
