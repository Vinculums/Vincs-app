from __future__ import annotations

from store.backend import Seed
from store.embedded_contract import safe_name

from . import type_cache
from . import type_contract as tc

PARAMS = ("entity_type", "rel_type", "infer", "include_inferred")
DEFAULT_DEPTH = 6
MAX_DEPTH = 12


def _flag(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def asked(entity_type=None, rel_type=None, infer=None, include_inferred=None) -> bool:
    return any(v not in (None, "") for v in (entity_type, rel_type, infer, include_inferred))


def _name(nid: str, prefix: str) -> str:
    return nid[len(prefix):] if nid.startswith(prefix) else nid


class Spec:
    def __init__(self, store, owner, *, entity_type=None, rel_type=None, infer=None,
                 include_inferred=None, as_of=None):
        self.entity_type = str(entity_type).strip() if entity_type else ""
        self.rel_type = str(rel_type).strip() if rel_type else ""
        self.infer = _flag(infer, False)
        self.include_inferred = _flag(include_inferred, True)
        self.warnings: list[dict] = []
        self.tax = type_cache.taxonomy(store, owner, as_of=as_of) if owner else None
        types = self.tax.types if self.tax else frozenset()
        rels = self.tax.relations if self.tax else {}
        self.types = {self.entity_type} if self.entity_type else set()
        self.subtypes: set = set()
        if self.entity_type and not safe_name(self.entity_type):
            self._bad(self.entity_type, "kind")
        elif self.entity_type:
            tid = tc.type_id(self.entity_type)
            if tid in types:
                if self.infer:
                    self.subtypes = {_name(t, tc.TYPE_PREFIX) for t in self.tax.expand(tid)} - self.types
            elif self.entity_type not in tc.BUILTIN_KINDS:
                self.warnings.append({"code": "unknown_type", "name": self.entity_type,
                                      "message": f"{self.entity_type!r} is not a ratified kind in this space; "
                                                 "only rows that assert exactly this name match."})
        self.rule: dict = {}
        self.sub_rels: set = set()
        if self.rel_type and not safe_name(self.rel_type):
            self._bad(self.rel_type, "relation")
        elif self.rel_type:
            rid = tc.relation_id(self.rel_type)
            if rid in rels:
                self.rule = rels[rid] if self.infer else {}
                self.sub_rels = {_name(r, tc.RELATION_PREFIX) for r in self.rule.get("sub_relations", [])}
            else:
                self.warnings.append({"code": "unknown_type", "name": self.rel_type,
                                      "message": f"{self.rel_type!r} is not a ratified relation in this space; "
                                                 "only stored edges of exactly this name match."})

    def _bad(self, name: str, what: str) -> None:
        self.warnings.append({"code": "unknown_type", "name": name,
                              "message": f"{name!r} is not a valid {what} name; nothing matches it."})

    def reach_names(self, names) -> tuple | None:
        names = tuple(sorted(set(names)))
        bad = [n for n in names if not safe_name(n)]
        for n in bad:
            self._bad(n, "relation or kind")
        return None if bad else names

    @property
    def inverse(self) -> str:
        inv = self.rule.get("inverse") or ""
        return _name(inv, tc.RELATION_PREFIX) if inv else ""

    @property
    def symmetric(self) -> bool:
        return bool(self.rule.get("symmetric"))

    @property
    def transitive(self) -> bool:
        return bool(self.rule.get("transitive"))

    @property
    def depth(self) -> int:
        d = self.rule.get("max_depth")
        return max(1, min(MAX_DEPTH, d)) if isinstance(d, int) else DEFAULT_DEPTH

    def allowed_types(self) -> set:
        return self.types | self.subtypes

    def expanded(self) -> dict:
        out: dict = {"infer": self.infer, "as_of": self.tax.as_of if self.tax else None}
        if self.entity_type:
            out["entity_type"] = sorted(self.allowed_types())
        if self.rel_type:
            out["rel_type"] = sorted({self.rel_type, *self.sub_rels})
            if self.inverse:
                out["inverse"] = self.inverse
            if self.symmetric:
                out["symmetric"] = True
            if self.transitive:
                out["transitive"] = {"max_depth": self.depth}
        return out


def _entity_types(store, owner, ids) -> dict:
    from store import pkns
    if not ids:
        return {}
    keys = [pkns.key(owner, i) for i in ids]
    rows = store.run("MATCH (m:Entity) WHERE m.entity_id IN $ids AND m.owner_id = $o "
                     "RETURN m.entity_id AS id, m.type AS t, m.types AS ts", {"ids": keys, "o": owner}) or []
    out = {}
    for r in rows:
        out[pkns.strip(r["id"])] = {t for t in [r.get("t"), *(r.get("ts") or [])] if t}
    return out


def _builtin(nid: str) -> str:
    from .query_base import _seed_table
    label = _seed_table(nid)[0]
    return label.lower() if label != "Entity" else ""


def _mark(row: dict, by: str, via: dict) -> dict:
    row = dict(row)
    row["inferred"] = True
    row["inferred_by"] = sorted({*row.get("inferred_by", []), by})
    row["via"] = [*row.get("via", []), via]
    return row


def _flip(d: str) -> str:
    return {"in": "out", "out": "in"}.get(d, d)


def apply(store, owner: str, node: str, rows: list[dict], spec: Spec) -> list[dict]:
    keyed: dict = {}

    def put(row: dict) -> None:
        k = (row.get("rel"), row.get("id"), row.get("dir"))
        old = keyed.get(k)
        if old is None or (old.get("inferred") and not row.get("inferred")):
            keyed[k] = row

    for r in rows:
        sub = r.get("subtype") or ""
        if not spec.rel_type:
            put(r)
        elif sub == spec.rel_type or (not sub and str(r.get("rel")) == spec.rel_type.upper()):
            put(r)
            if spec.symmetric and r.get("dir") in ("in", "out"):
                put(_mark({**r, "dir": _flip(r["dir"])}, "symmetric",
                          {"rel": spec.rel_type, "stored_dir": r["dir"]}))
        elif sub and sub in spec.sub_rels:
            put(_mark({**r, "subtype": spec.rel_type}, "sub_relation", {"rel": sub}))
        elif sub and spec.inverse and sub == spec.inverse:
            put(_mark({**r, "subtype": spec.rel_type, "dir": _flip(r.get("dir") or "")},
                      "inverse", {"rel": sub, "stored_dir": r.get("dir")}))
    edge_types = spec.reach_names({spec.rel_type, *spec.sub_rels}) if spec.transitive else None
    target = spec.reach_names(spec.allowed_types()) if spec.transitive and spec.entity_type else ()
    if edge_types and target is not None and node and _builtin(node) == "":
        target = target or None
        for direction in ("in", "out"):
            reached = store.reach(Seed("Entity", node), spec.depth, rels=("TYPED",),
                                  target_labels=("Entity",), edge_types=edge_types,
                                  target_types=target, direction=direction,
                                  with_depth=True, owner=owner)
            for hit in reached or []:
                hops = int(hit.get("hops") or 0)
                if hops < 2:
                    continue
                from store import pkns
                nid = pkns.strip(hit["id"])
                put(_mark({"rel": "TYPED", "dir": direction, "id": nid, "title": nid, "domain": "",
                           "one_liner": "", "rev": 0, "updated_at": "", "valid_from": None,
                           "valid_until": None, "subtype": spec.rel_type},
                          "transitive", {"rel": spec.rel_type, "hops": hops}))
    out = list(keyed.values())
    if spec.entity_type:
        types = _entity_types(store, owner, sorted({r["id"] for r in out if not _builtin(r["id"])}))
        allowed = spec.allowed_types()
        kept = []
        for r in out:
            asserted = types.get(r["id"]) or ({_builtin(r["id"])} - {""})
            if spec.types & asserted:
                kept.append(r)
            elif asserted & allowed:
                kept.append(_mark(r, "subtype", {"type": sorted(asserted & allowed)[0],
                                                 "kind_of": spec.entity_type}))
        out = kept
    _titles(store, owner, out)
    if not spec.include_inferred:
        out = [r for r in out if not r.get("inferred")]
    out.sort(key=lambda r: (str(r.get("rel")), str(r.get("id")), str(r.get("subtype") or ""),
                            str(r.get("dir") or "")))
    return out


def _titles(store, owner, rows) -> None:
    from store import pkns
    need = [r["id"] for r in rows if r.get("inferred") and r.get("title") == r.get("id") and not _builtin(r["id"])]
    if not need:
        return
    got = store.run("MATCH (m:Entity) WHERE m.entity_id IN $ids AND m.owner_id = $o "
                    "RETURN m.entity_id AS id, m.title AS t, m.domain AS d",
                    {"ids": [pkns.key(owner, i) for i in need], "o": owner}) or []
    by = {pkns.strip(r["id"]): r for r in got}
    for r in rows:
        hit = by.get(r["id"])
        if hit and r.get("title") == r["id"]:
            r["title"] = hit.get("t") or r["id"]
            r["domain"] = r.get("domain") or hit.get("d") or ""


def edges_apply(store, owner: str, ids: list, edges: list[dict], spec: Spec) -> list[dict]:
    out = []
    for e in edges:
        sub = e.get("subtype") or ""
        if spec.rel_type:
            if sub == spec.rel_type:
                out.append(e)
                if spec.symmetric:
                    out.append(_mark({**e, "from": e["to"], "to": e["from"]}, "symmetric",
                                     {"from": e["from"], "to": e["to"], "rel": sub}))
            elif sub and sub in spec.sub_rels:
                out.append(_mark({**e, "subtype": spec.rel_type}, "sub_relation", {"rel": sub}))
            elif sub and spec.inverse and sub == spec.inverse:
                out.append(_mark({**e, "from": e["to"], "to": e["from"], "subtype": spec.rel_type},
                                 "inverse", {"from": e["from"], "to": e["to"], "rel": sub}))
        else:
            out.append(e)
    if spec.entity_type:
        ends = sorted({x for e in out for x in (e["from"], e["to"]) if x not in ids and not _builtin(x)})
        types = _entity_types(store, owner, ends)
        allowed = spec.allowed_types()
        kept = []
        for e in out:
            candidates = (e["to"] if e["from"] in ids else e["from"],) if ids else (e["from"], e["to"])
            asserted = set().union(*(types.get(c) or ({_builtin(c)} - {""}) for c in candidates))
            if spec.types & asserted:
                kept.append(e)
            elif asserted & allowed:
                kept.append(_mark(e, "subtype", {"type": sorted(asserted & allowed)[0],
                                                 "kind_of": spec.entity_type}))
        out = kept
    if not spec.include_inferred:
        out = [e for e in out if not e.get("inferred")]
    out.sort(key=lambda e: (e["from"], e["to"], e["type"], str(e.get("subtype", "")),
                            str(e.get("evidence")), str(e.get("confidence"))))
    return out


def node_filter(store, owner: str, ids, spec: Spec) -> dict:
    keep = {i: [] for i in dict.fromkeys(i for i in ids if i)}
    if spec.entity_type and keep:
        types = _entity_types(store, owner, [i for i in keep if not _builtin(i)])
        allowed = spec.allowed_types()
        for i in list(keep):
            asserted = types.get(i) or ({_builtin(i)} - {""})
            if spec.types & asserted:
                continue
            if asserted & allowed:
                keep[i].append(("subtype", {"type": sorted(asserted & allowed)[0],
                                            "kind_of": spec.entity_type}))
            else:
                del keep[i]
    if spec.rel_type and keep:
        from .neighbors import node_edges
        names = {spec.rel_type, *spec.sub_rels, *([spec.inverse] if spec.inverse else [])}
        touch: dict = {}
        ids_ = list(keep)
        for k in range(0, len(ids_), 100):
            res = node_edges(nodes=ids_[k:k + 100], owner=owner, limit=5000, store=store)
            for e in res.get("edges") or []:
                sub = e.get("subtype") or ""
                if sub not in names:
                    continue
                for x in (e["from"], e["to"]):
                    if x in keep and (touch.get(x) is None or sub == spec.rel_type):
                        touch[x] = sub
        for i in list(keep):
            sub = touch.get(i)
            if sub is None:
                del keep[i]
            elif sub != spec.rel_type:
                keep[i].append(("sub_relation" if sub in spec.sub_rels else "inverse", {"rel": sub}))
    return keep


def mark_rows(rows, keep: dict, spec: Spec, key: str = "id") -> list:
    out = []
    for r in rows or []:
        if not isinstance(r, dict) or r.get(key) not in keep:
            continue
        for by, via in keep[r[key]]:
            r = _mark(r, by, via)
        out.append(r)
    if not spec.include_inferred:
        out = [r for r in out if not r.get("inferred")]
    return out


def respond(res: dict, spec: Spec) -> dict:
    res["expanded"] = spec.expanded()
    if spec.warnings:
        res["warnings"] = spec.warnings
    return res


def graph_apply(store, owner: str, seed: str, res: dict, spec: Spec) -> dict:
    edges = []
    for e in res.get("edges") or []:
        t = e.get("type") or ""
        if not spec.rel_type or t == spec.rel_type:
            edges.append(e)
        elif t in spec.sub_rels:
            edges.append(_mark({**e, "type": spec.rel_type}, "sub_relation", {"rel": t}))
        elif spec.inverse and t == spec.inverse:
            edges.append(_mark({**e, "type": spec.rel_type, "source": e.get("target"),
                                "target": e.get("source")}, "inverse", {"rel": t}))
    nodes = res.get("nodes") or []
    if spec.entity_type:
        keep = _kind_keep(store, owner, [n.get("id") for n in nodes], spec)
    else:
        keep = {n.get("id"): [] for n in nodes}
    keep.setdefault(seed, [])
    if spec.rel_type:
        ends = {seed} | {x for e in edges for x in (e.get("source"), e.get("target"))}
        keep = {i: m for i, m in keep.items() if i in ends}
    edges = [e for e in edges if e.get("source") in keep and e.get("target") in keep]
    if not spec.include_inferred:
        edges = [e for e in edges if not e.get("inferred")]
    linked = {seed} | {x for e in edges for x in (e.get("source"), e.get("target"))}
    out = mark_rows(nodes, {i: m for i, m in keep.items() if i in linked or not spec.rel_type}, spec)
    if not any(n.get("id") == seed for n in out):
        out = [n for n in nodes if n.get("id") == seed] + out
    return respond({**res, "nodes": out, "edges": edges}, spec)


def _kind_keep(store, owner, ids, spec: Spec) -> dict:
    only = Spec.__new__(Spec)
    only.__dict__.update(spec.__dict__)
    only.rel_type = ""
    return node_filter(store, owner, ids, only)


def path_apply(store, owner: str, a: str, b: str, res: dict, spec: Spec, max_depth: int) -> dict:
    if spec.rel_type and not _builtin(a) and not _builtin(b):
        res = {**res, **_typed_paths(store, owner, a, b, spec, max_depth)}
    elif spec.rel_type:
        spec.warnings.append({"code": "rel_type_needs_entities",
                              "message": "rel_type on a path needs two entity ends; ignored."})
    paths = res.get("paths") or []
    if spec.entity_type and paths:
        inner = {i for p in paths for i in p["ids"][1:-1]}
        keep = _kind_keep(store, owner, sorted(inner), spec)
        kept = []
        for p in paths:
            if all(i in keep for i in p["ids"][1:-1]):
                marks = [m for i in p["ids"][1:-1] for m in keep[i]]
                for by, via in marks:
                    p = _mark(p, by, via)
                kept.append(p)
        paths = kept
    if not spec.include_inferred:
        paths = [p for p in paths if not p.get("inferred")]
    found = bool(paths)
    res = {**res, "paths": paths, "count": len(paths), "found": found,
           "length": paths[0]["length"] if found else None}
    if found:
        res.pop("error", None)
        res.pop("hint", None)
    return respond(res, spec)


def _typed_paths(store, owner, a, b, spec: Spec, max_depth: int) -> dict:
    from store import pkns
    depth = max(1, min(int(max_depth), 8))
    names = (spec.reach_names({spec.rel_type, *spec.sub_rels, *([spec.inverse] if spec.inverse else [])})
             if safe_name(spec.rel_type) else None)
    if not names:
        return {"paths": [], "error": f"no {spec.rel_type!r} path: not a valid relation name"}

    def dist(seed, d):
        hits = store.reach(Seed("Entity", seed), d, rels=("TYPED",), target_labels=("Entity",),
                           edge_types=names, direction="both", with_depth=True, owner=owner) or []
        out = {pkns.strip(h["id"]): int(h.get("hops") or 0) for h in hits}
        out[seed] = 0
        return out
    da = dist(a, depth)
    if b not in da:
        return {"paths": [], "error": f"no {spec.rel_type} path within max_depth={depth}"}
    length = da[b]
    db = dist(b, length)
    on = {i: da[i] for i in da if i in db and da[i] + db[i] == length}
    from .neighbors import node_edges
    ids = sorted(on)
    step: dict = {}
    for k in range(0, len(ids), 100):
        for e in (node_edges(nodes=ids[k:k + 100], owner=owner, limit=5000, store=store)
                  .get("edges") or []):
            sub, f, t = e.get("subtype") or "", e["from"], e["to"]
            if sub in names and f in on and t in on and abs(on[f] - on[t]) == 1:
                lo, hi = (f, t) if on[f] < on[t] else (t, f)
                step.setdefault(lo, {})[hi] = sub
    seqs = [([a], [])]
    for _ in range(length):
        seqs = [(s + [n], subs + [r]) for s, subs in seqs for n, r in sorted(step.get(s[-1], {}).items())]
        seqs = seqs[:25]
    titles = _title_map(store, owner, ids)
    paths = []
    for s, subs in seqs:
        if s[-1] != b:
            continue
        p = {"ids": s, "titles": [titles.get(i, i) for i in s], "length": length}
        for r in sorted({r for r in subs if r != spec.rel_type}):
            p = _mark(p, "sub_relation" if r in spec.sub_rels else "inverse", {"rel": r})
        paths.append(p)
    return {"paths": paths}


def _title_map(store, owner, ids) -> dict:
    from store import pkns
    rows = store.run("MATCH (m:Entity) WHERE m.entity_id IN $ids AND m.owner_id = $o "
                     "RETURN m.entity_id AS id, m.title AS t",
                     {"ids": [pkns.key(owner, i) for i in ids], "o": owner}) or []
    return {pkns.strip(r["id"]): r.get("t") or pkns.strip(r["id"]) for r in rows}


def read(store, cfg, owner, kw: dict, inner, post):
    import re
    from store.backend import open_store
    from store.config import load_config
    from .query_base import _store_scope
    as_of = kw.get("as_of")
    kw = {**kw, "as_of": as_of if isinstance(as_of, str) and re.match(r"^\d{4}", as_of) else None}
    with _store_scope(store, cfg or load_config(), open_store) as st:
        res = inner(st)
        if st is None or not isinstance(res, dict) or not res.get("executed") or not owner:
            return res
        return post(st, Spec(st, owner, **kw), res)


_TYPED_ARGS = ("entity_type", "rel_type", "infer", "include_inferred")


def dispatch(fn, args: dict, positional: tuple, post, *, drop_as_of: bool = False):
    args = {k: v for k, v in args.items() if k != "type_reads"}
    typed = {k: args.pop(k) for k in _TYPED_ARGS}
    pos = [args.pop(p) for p in positional]
    store = args.pop("store", None)
    as_of = args.pop("as_of", None) if drop_as_of else args.get("as_of")
    return read(store, args.get("cfg"), args.get("owner"), {**typed, "as_of": as_of},
                lambda st: fn(*pos, **{**args, "store": st}), post)


def hits_apply(store, owner, res: dict, spec: Spec, fields=("node_hits",)) -> dict:
    for f in fields:
        if isinstance(res.get(f), list):
            keep = node_filter(store, owner, [r.get("id") for r in res[f] if isinstance(r, dict)], spec)
            res[f] = mark_rows(res[f], keep, spec)
    return respond(res, spec)


def brief_apply(store, owner, res: dict, spec: Spec) -> dict:
    res = dict(res)
    if isinstance(res.get("candidates"), list):
        keep = node_filter(store, owner, [c.get("id") for c in res["candidates"] if isinstance(c, dict)], spec)
        res["candidates"] = mark_rows(res["candidates"], keep, spec)
    links = res.get("links")
    node = (res.get("node") or {}).get("id") or ""
    if isinstance(links, dict) and isinstance(links.get("items"), list):
        rows = [{**i, "rel": i.get("type")} for i in links["items"]]
        items = [{k: v for k, v in r.items() if k != "rel"} for r in apply(store, owner, node, rows, spec)]
        res["links"] = {**links, "items": items, "count": len(items)}
    return respond(res, spec)
