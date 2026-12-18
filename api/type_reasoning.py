from __future__ import annotations

import datetime
import hashlib
import json
import os
import threading
import time
from collections import deque

from store import pkns

from . import type_contract as tc
from . import type_reads

KIND = "type_reasoning"
MAX_NODES = 50_000
MAX_EDGES = 200_000
MAX_TRIPLES = 2_000_000
MAX_SECONDS = 120.0
MEMORY_SHARE = 0.75
SAMPLE = 200
_CHECK_EVERY = 4096


class Stop(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Budget:
    def __init__(self, *, max_seconds: float, max_triples: int, memory=None, share: float = MEMORY_SHARE,
                 clock=time.monotonic):
        self.clock = clock
        self.deadline = clock() + max_seconds
        self.max_triples = max_triples
        self.memory = memory
        self.share = share
        self._ticks = 0

    def tick(self, triples: int = 0) -> None:
        if triples > self.max_triples:
            raise Stop("triple_cap")
        self._ticks += 1
        if self._ticks % _CHECK_EVERY:
            return
        self.check()

    def check(self) -> None:
        if self.clock() > self.deadline:
            raise Stop("time_cap")
        if self.memory is not None and memory_pressed(self.memory, self.share):
            raise Stop("memory_watch")


def cgroup_memory():
    from store import memwatch
    cg = memwatch.Cgroup.find()
    return cg.read if cg is not None else None


def memory_pressed(read, share: float) -> bool:
    try:
        snap = read() or {}
    except Exception:
        return False
    cur, limit = snap.get("current"), snap.get("limit")
    return bool(cur and limit and cur >= share * limit)


def _name(nid: str, prefix: str) -> str:
    return nid[len(prefix):] if nid.startswith(prefix) else nid


def load(store, owner: str, *, max_nodes: int = MAX_NODES, max_edges: int = MAX_EDGES) -> dict:
    o = owner
    count = (store.run("MATCH (m:Entity) WHERE m.owner_id = $o RETURN count(m) AS n", {"o": o}) or [{}])[0].get("n") or 0
    if count > max_nodes:
        raise Stop("node_cap")
    ecount = (store.run("MATCH (a:Entity)-[r:TYPED]->(b:Entity) WHERE a.owner_id = $o AND b.owner_id = $o "
                        "RETURN count(r) AS n", {"o": o}) or [{}])[0].get("n") or 0
    if ecount > max_edges:
        raise Stop("edge_cap")
    nodes = {}
    for r in store.run("MATCH (m:Entity) WHERE m.owner_id = $o RETURN m.entity_id AS id, m.type AS t, m.types AS ts",
                       {"o": o}) or []:
        nodes[pkns.strip(r["id"])] = {t for t in [r.get("t"), *(r.get("ts") or [])] if t}
    edges = []
    for r in store.run("MATCH (a:Entity)-[r:TYPED]->(b:Entity) WHERE a.owner_id = $o AND b.owner_id = $o "
                       "RETURN a.entity_id AS a, b.entity_id AS b, r.type AS t", {"o": o}) or []:
        if r.get("t"):
            edges.append((pkns.strip(r["a"]), str(r["t"]), pkns.strip(r["b"])))
    return {"nodes": nodes, "edges": edges}


def _tbox(tax) -> dict:
    rels = {}
    for rid, info in tax.relations.items():
        name = _name(rid, tc.RELATION_PREFIX)
        p = tax.definitions.get(rid, {})
        d = info.get("max_depth")
        rels[name] = {"super": [_name(s, tc.RELATION_PREFIX) for s in info["super_relations"]],
                      "subs": {_name(s, tc.RELATION_PREFIX) for s in info["sub_relations"]},
                      "inverse": _name(info["inverse"], tc.RELATION_PREFIX) if info["inverse"] else "",
                      "symmetric": info["symmetric"], "transitive": info["transitive"],
                      "depth": max(1, min(type_reads.MAX_DEPTH, d)) if isinstance(d, int) else type_reads.DEFAULT_DEPTH,
                      "domain": [_name(t, tc.TYPE_PREFIX) for t in info["domain"]],
                      "range": [_name(t, tc.TYPE_PREFIX) for t in info["range"]],
                      "asymmetric": p.get("asymmetric") is True, "irreflexive": p.get("irreflexive") is True}
    return rels


def _close_edges(edges, rels, budget: Budget) -> dict:
    by: dict = {}
    todo = deque()

    def add(s, r, o, rule):
        bucket = by.setdefault(r, {})
        key = (s, o)
        if key in bucket:
            return
        bucket[key] = rule
        todo.append((s, r, o))
        budget.tick(sum(len(b) for b in by.values()) if len(todo) % 1024 == 0 else 0)

    for s, r, o in edges:
        add(s, r, o, "asserted")
    out_index: dict = {}
    in_index: dict = {}
    while todo:
        s, r, o = todo.popleft()
        info = rels.get(r)
        out_index.setdefault((r, s), set()).add(o)
        in_index.setdefault((r, o), set()).add(s)
        if info is None:
            continue
        for sup in info["super"]:
            add(s, sup, o, "prp-spo1")
        if info["inverse"]:
            add(o, info["inverse"], s, "prp-inv")
        for other, oi in rels.items():
            if oi["inverse"] == r:
                add(o, other, s, "prp-inv")
        if info["symmetric"]:
            add(o, r, s, "prp-symp")
        if info["transitive"]:
            for nxt in list(out_index.get((r, o), ())):
                add(s, r, nxt, "prp-trp")
            for prev in list(in_index.get((r, s), ())):
                add(prev, r, o, "prp-trp")
        budget.tick(sum(len(b) for b in by.values()))
    return by


def _covered(edges, rels) -> set:
    stored = {(s, r, o) for s, r, o in edges}
    out = set(stored)
    for s, r, o in stored:
        for name, info in rels.items():
            if r in info["subs"]:
                out.add((s, name, o))
            if info["inverse"] == r:
                out.add((o, name, s))
            if name == r and info["symmetric"]:
                out.add((o, name, s))
    adj: dict = {}
    for s, r, o in stored:
        adj.setdefault(r, {}).setdefault(s, set()).add(o)
    for name, info in rels.items():
        if not info["transitive"]:
            continue
        names = {name, *info["subs"]}
        graph: dict = {}
        for n in names:
            for s, outs in adj.get(n, {}).items():
                graph.setdefault(s, set()).update(outs)
        for start in graph:
            seen = {start: 0}
            q = deque([start])
            while q:
                x = q.popleft()
                if seen[x] >= info["depth"]:
                    continue
                for y in graph.get(x, ()):
                    if y not in seen:
                        seen[y] = seen[x] + 1
                        q.append(y)
                        out.add((start, name, y))
    return out


def reason(tax, data: dict, budget: Budget, *, sample: int = SAMPLE) -> dict:
    rels = _tbox(tax)
    nodes, edges = data["nodes"], data["edges"]
    closed = _close_edges(edges, rels, budget)
    covered = _covered(edges, rels)
    entailed_edges, counts = [], {}
    for r, bucket in sorted(closed.items()):
        for (s, o), rule in bucket.items():
            if rule == "asserted" or (s, r, o) in covered:
                continue
            counts[rule] = counts.get(rule, 0) + 1
            if len(entailed_edges) < sample:
                entailed_edges.append({"from": s, "rel": r, "to": o, "rule": rule})
    budget.check()
    types = {t: tc.type_id(t) for t in set().union(*nodes.values())} if nodes else {}
    inferred: dict = {}
    for r, bucket in closed.items():
        info = rels.get(r)
        if info is None:
            continue
        for (s, o) in bucket:
            for t in info["domain"]:
                inferred.setdefault(s, {}).setdefault(t, ("prp-dom", r))
            for t in info["range"]:
                inferred.setdefault(o, {}).setdefault(t, ("prp-rng", r))
        budget.tick()
    entailed_types, members = [], {}
    for nid in sorted(set(nodes) | set(inferred)):
        asserted = {types.get(t) or tc.type_id(t) for t in nodes.get(nid, ())}
        base = tax.memberships(asserted)
        full = set(base)
        for t, (rule, r) in sorted(inferred.get(nid, {}).items()):
            tid = tc.type_id(t)
            gained = tax.memberships([tid]) - base
            full |= tax.memberships([tid])
            if tid in gained:
                counts[rule] = counts.get(rule, 0) + 1
                if len(entailed_types) < sample:
                    entailed_types.append({"node": nid, "type": t, "rule": rule, "rel": r})
        members[nid] = (base, full)
    inconsistencies = []
    for nid, (base, full) in members.items():
        for a in sorted(full):
            for b in sorted(full):
                if a < b and tax.disjoint_with(a, b):
                    inconsistencies.append({"rule": "cax-dw", "node": nid,
                                            "types": [_name(a, tc.TYPE_PREFIX), _name(b, tc.TYPE_PREFIX)],
                                            "via": "asserted" if a in base and b in base else "entailed"})
    stored = {(s, r, o) for s, r, o in edges}
    for r, bucket in sorted(closed.items()):
        info = rels.get(r) or {}
        for (s, o) in bucket:
            via = "asserted" if (s, r, o) in stored else "entailed"
            if info.get("irreflexive") and s == o:
                inconsistencies.append({"rule": "prp-irp", "from": s, "rel": r, "to": o, "via": via})
            if info.get("asymmetric") and s <= o and (o, s) in bucket:
                both = via == "asserted" and (o, r, s) in stored
                inconsistencies.append({"rule": "prp-asyp", "from": s, "rel": r, "to": o,
                                        "via": "asserted" if both else "entailed"})
    by_rule: dict = {}
    for i in inconsistencies:
        by_rule[i["rule"]] = by_rule.get(i["rule"], 0) + 1
    return {"input": {"nodes": len(nodes), "edges": len(edges), "types": len(tax.types),
                      "relations": len(tax.relations),
                      "triples": sum(len(b) for b in closed.values()) + sum(len(v) for v in inferred.values())},
            "entailments": {"counts": counts, "total": sum(counts.values()),
                            "edges": entailed_edges, "types": entailed_types},
            "inconsistencies": {"counts": by_rule, "total": len(inconsistencies),
                                "items": inconsistencies[:sample]},
            "consistent": not inconsistencies}


def _peak_rss() -> int | None:
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except Exception:
        return None


def run(store, owner: str, *, as_of: str | None = None, max_nodes: int = MAX_NODES, max_edges: int = MAX_EDGES,
        max_triples: int = MAX_TRIPLES, max_seconds: float = MAX_SECONDS, memory=None,
        share: float = MEMORY_SHARE, clock=time.monotonic) -> dict:
    from . import type_cache, type_export
    started = clock()
    head = {"kind": KIND, "owner": owner, "stored_in_graph": False,
            "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "caps": {"max_nodes": max_nodes, "max_edges": max_edges, "max_triples": max_triples,
                     "max_seconds": max_seconds, "memory_share": share}}
    budget = Budget(max_seconds=max_seconds, max_triples=max_triples, memory=memory, share=share, clock=clock)
    try:
        budget.check()
        tax = type_cache.taxonomy(store, owner, as_of=as_of)
        head["as_of"] = tax.as_of
        head["export"] = {"format": "owl", "prefix": type_export.PREFIX,
                          "sha256": hashlib.sha256(type_export.render_owl(tax).encode()).hexdigest()}
        data = load(store, owner, max_nodes=max_nodes, max_edges=max_edges)
        budget.check()
        body = reason(tax, data, budget)
        out = {**head, "state": "done", **body}
    except Stop as stop:
        out = {**head, "state": "stopped", "reason": stop.reason}
    out["seconds"] = round(clock() - started, 3)
    rss = _peak_rss()
    if rss is not None:
        out["peak_rss_mib"] = rss // (1024 * 1024)
    return out


def report_path(data_dir: str, owner: str) -> str:
    digest = hashlib.sha256(owner.encode()).hexdigest()[:32]
    base = data_dir if os.path.isdir(data_dir) else os.path.dirname(os.path.abspath(data_dir))
    return os.path.join(base, "reports", "type-reasoning", f"{digest}.json")


def save(data_dir: str | None, report: dict) -> str | None:
    if not data_dir:
        return None
    from store.atomicjson import write_json_0600
    path = report_path(data_dir, report["owner"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_json_0600(path, report)
    return path


def load_report(data_dir: str | None, owner: str) -> dict | None:
    if not data_dir:
        return None
    try:
        with open(report_path(data_dir, owner), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("owner") == owner else None


class Jobs:
    def __init__(self, data_dir: str | None, *, memory=cgroup_memory, runner=run, thread=threading.Thread):
        self.data_dir = data_dir
        self.memory = memory
        self.runner = runner
        self.thread = thread
        self._lock = threading.Lock()
        self._running: dict | None = None
        self._last: dict = {}

    def start(self, open_reader, owner: str, *, as_of=None, max_nodes=None, max_seconds=None) -> dict:
        read = self.memory() if callable(self.memory) else None
        with self._lock:
            if self._running is not None:
                return {"kind": KIND, "executed": False, "state": "busy",
                        "running_owner_is_you": self._running["owner"] == owner}
            if read is not None and memory_pressed(read, MEMORY_SHARE):
                return {"kind": KIND, "executed": False, "state": "refused", "reason": "memory_watch"}
            self._running = {"owner": owner, "since": time.time()}
        caps = {"max_nodes": min(int(max_nodes or MAX_NODES), MAX_NODES),
                "max_seconds": min(float(max_seconds or MAX_SECONDS), MAX_SECONDS)}

        def work():
            report = {"kind": KIND, "owner": owner, "state": "failed", "stored_in_graph": False}
            try:
                from store import memwatch
                with memwatch.phase("types.reason"), open_reader() as store:
                    report = self.runner(store, owner, as_of=as_of, memory=read, **caps)
            except Exception as exc:
                report = {**report, "error": f"{type(exc).__name__}: {exc}"}
            try:
                save(self.data_dir, report)
            except Exception:
                report["saved"] = False
            finally:
                with self._lock:
                    self._last[owner] = report
                    self._running = None

        self.thread(target=work, name="types-reason", daemon=True).start()
        return {"kind": KIND, "executed": True, "state": "started", "caps": caps}

    def report(self, owner: str) -> dict:
        with self._lock:
            running = self._running is not None and self._running["owner"] == owner
            last = self._last.get(owner)
        last = last or load_report(self.data_dir, owner)
        out = {"kind": KIND, "running": running, "stored_in_graph": False}
        if last is None:
            return {**out, "state": "running" if running else "none"}
        return {**out, **last, "running": running}
