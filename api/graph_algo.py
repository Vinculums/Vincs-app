# -*- coding: utf-8 -*-
from __future__ import annotations

import random
import sys
from collections import defaultdict

try:
    import vinc_graph_algo as _native
except ImportError:
    _native = None

ISOLATED = -1

DEFAULT_RESOLUTION = 1.0
DEFAULT_SEED = 20260928
MAX_LEVELS = 64
MAX_RESTARTS = 3
_COMPENSATED_SUM = sys.version_info >= (3, 12)


def _undirected(nodes, edges) -> tuple[list[str], dict[str, dict[str, float]]]:
    order: list[str] = []
    seen: set[str] = set()
    for n in nodes:
        if n and n not in seen:
            seen.add(n)
            order.append(n)
    adj: dict[str, dict[str, float]] = {n: {} for n in order}
    for e in edges:
        a, b = e[0], e[1]
        w = float(e[2]) if len(e) > 2 and e[2] is not None else 1.0
        if not a or not b or a == b or w <= 0:
            continue
        for x in (a, b):
            if x not in adj:
                adj[x] = {}
                order.append(x)
        adj[a][b] = adj[a].get(b, 0.0) + w
        adj[b][a] = adj[b].get(a, 0.0) + w
    return sorted(order), {n: dict(sorted(nb.items())) for n, nb in adj.items()}


def _relabel(assign: dict[str, object]) -> dict[str, int]:
    members: dict[object, list[str]] = defaultdict(list)
    for n, g in assign.items():
        if g != ISOLATED:
            members[g].append(n)
    ranked = sorted(members.values(), key=lambda m: (-len(m), min(m)))
    out = {n: ISOLATED for n, g in assign.items() if g == ISOLATED}
    for i, m in enumerate(ranked):
        for n in m:
            out[n] = i
    return out


def weakly_connected_components(nodes, edges) -> dict[str, int]:
    order, adj = _undirected(nodes, edges)
    parent = {n: n for n in order}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a in order:
        for b in adj[a]:
            ra, rb = find(a), find(b)
            if ra != rb:
                if rb < ra:
                    ra, rb = rb, ra
                parent[rb] = ra
    return _relabel({n: find(n) for n in order})


class _Level:

    def __init__(self, nodes: list, adj: dict, deg: dict):
        self.nodes = nodes
        self.adj = adj
        self.deg = deg


def _gain(k_v_to: float, k_v: float, k_tot: float, two_m: float, gamma: float) -> float:
    return k_v_to - gamma * k_v * k_tot / two_m


def _move_nodes(g: _Level, comm: dict, two_m: float, gamma: float, rng: random.Random) -> bool:
    tot: dict = defaultdict(float)
    for v in g.nodes:
        tot[comm[v]] += g.deg[v]
    queue = list(g.nodes)
    rng.shuffle(queue)
    queued = set(queue)
    head = 0
    moved = False
    fresh = max(comm.values(), default=-1) + 1
    while head < len(queue):
        v = queue[head]
        head += 1
        queued.discard(v)
        cur = comm[v]
        links: dict = defaultdict(float)
        for u, w in g.adj[v].items():
            links[comm[u]] += w
        kv = g.deg[v]
        tot[cur] -= kv
        best, best_gain = cur, _gain(links.get(cur, 0.0), kv, tot[cur], two_m, gamma)
        for c in sorted(links, key=str):
            if c == cur:
                continue
            gn = _gain(links[c], kv, tot[c], two_m, gamma)
            if gn > best_gain + 1e-12:
                best, best_gain = c, gn
        if best_gain < -1e-12:
            best, best_gain = fresh, 0.0
            fresh += 1
        tot[best] += kv
        if best != cur:
            comm[v] = best
            moved = True
            for u in g.adj[v]:
                if comm[u] != best and u not in queued:
                    queue.append(u)
                    queued.add(u)
    return moved


def _refine(g: _Level, comm: dict, two_m: float, gamma: float, rng: random.Random) -> dict:
    members: dict = defaultdict(list)
    for v in g.nodes:
        members[comm[v]].append(v)
    ref = {v: v for v in g.nodes}
    ref_tot = {v: g.deg[v] for v in g.nodes}
    for c in sorted(members, key=str):
        vs = members[c]
        in_c = set(vs)
        k_c = sum(g.deg[v] for v in vs)
        to_rest = {v: sum(w for u, w in g.adj[v].items() if u in in_c) for v in vs}
        order = sorted(vs)
        rng.shuffle(order)
        sub_out = dict(to_rest)
        for v in order:
            kv = g.deg[v]
            if ref[v] != v or ref_tot[v] != kv:
                continue
            if to_rest[v] < gamma * kv * (k_c - kv) / two_m:
                continue
            links: dict = defaultdict(float)
            for u, w in g.adj[v].items():
                if u in in_c and ref[u] != v:
                    links[ref[u]] += w
            best, best_gain = None, 0.0
            for t in sorted(links, key=str):
                kt = ref_tot[t]
                if sub_out[t] < gamma * kt * (k_c - kt) / two_m:
                    continue
                gn = _gain(links[t], kv, kt, two_m, gamma)
                if gn > best_gain + 1e-12:
                    best, best_gain = t, gn
            if best is None:
                continue
            ref[v] = best
            ref_tot[best] += kv
            ref_tot[v] = 0.0
            sub_out[best] = sub_out[best] + to_rest[v] - 2 * links[best]
    return {v: ref[v] for v in g.nodes}


def _aggregate(g: _Level, ref: dict) -> _Level:
    nodes = sorted(set(ref.values()), key=str)
    deg: dict = defaultdict(float)
    for v in g.nodes:
        deg[ref[v]] += g.deg[v]
    adj: dict = {n: defaultdict(float) for n in nodes}
    for v in g.nodes:
        rv = ref[v]
        for u, w in g.adj[v].items():
            ru = ref[u]
            if ru != rv:
                adj[rv][ru] += w
    return _Level(nodes, {n: dict(sorted(a.items(), key=lambda kv: str(kv[0])))
                          for n, a in adj.items()}, dict(deg))


def leiden(nodes, edges, *, resolution: float = DEFAULT_RESOLUTION,
           seed: int = DEFAULT_SEED) -> dict[str, int]:
    if _native is not None and type(seed) is int and MAX_RESTARTS >= 1:
        nodes, edges = list(nodes), list(edges)
        try:
            return _native.leiden(nodes, edges, float(resolution), _seed_key(seed),
                                  MAX_LEVELS, MAX_RESTARTS, _COMPENSATED_SUM)
        except (TypeError, UnicodeEncodeError):
            pass
    return _leiden_python(nodes, edges, resolution=resolution, seed=seed)


def _seed_key(seed: int) -> list[int]:
    n = abs(seed)
    key = []
    while n:
        key.append(n & 0xFFFFFFFF)
        n >>= 32
    return key or [0]


def _leiden_python(nodes, edges, *, resolution: float = DEFAULT_RESOLUTION,
                   seed: int = DEFAULT_SEED) -> dict[str, int]:
    order, adj = _undirected(nodes, edges)
    deg = {n: sum(adj[n].values()) for n in order}
    two_m = sum(deg.values())
    if two_m <= 0:
        return {n: ISOLATED for n in order}
    rng = random.Random(seed)
    best: dict[str, int] | None = None
    best_q = float("-inf")
    for _ in range(MAX_RESTARTS):
        g = _Level(list(order), adj, deg)
        where = {n: n for n in order}
        if best is None:
            comm = {n: i for i, n in enumerate(order)}
        else:
            comm = {n: (best[n] if best[n] != ISOLATED else len(order) + i)
                    for i, n in enumerate(order)}
        for _ in range(MAX_LEVELS):
            comm = _dense(comm)
            _move_nodes(g, comm, two_m, resolution, rng)
            if len(set(comm.values())) == len(g.nodes):
                break
            ref = _refine(g, comm, two_m, resolution, rng)
            agg = _aggregate(g, ref)
            comm = {ref_v: comm[v] for v, ref_v in ref.items()}
            where = {n: ref[w] for n, w in where.items()}
            if len(agg.nodes) == len(g.nodes):
                break
            g = agg
        final = {n: comm[where[n]] for n in order}
        for n in order:
            if deg[n] == 0:
                final[n] = ISOLATED
        final = _relabel(_split_disconnected(final, adj))
        q = _modularity_adj(order, adj, deg, two_m, final, resolution)
        if q <= best_q + 1e-12:
            break
        best, best_q = final, q
    return best if best is not None else final


def _dense(comm: dict) -> dict:
    ids: dict = {}
    out = {}
    for v in sorted(comm, key=str):
        out[v] = ids.setdefault(comm[v], len(ids))
    return out


def _split_disconnected(assign: dict, adj: dict) -> dict:
    out = dict(assign)
    by: dict = defaultdict(list)
    for n, c in assign.items():
        if c != ISOLATED:
            by[c].append(n)
    for c, ms in by.items():
        inside = set(ms)
        seen: set = set()
        part = 0
        for start in sorted(ms):
            if start in seen:
                continue
            stack = [start]
            seen.add(start)
            while stack:
                x = stack.pop()
                out[x] = (c, part)
                for u in adj.get(x, {}):
                    if u in inside and u not in seen:
                        seen.add(u)
                        stack.append(u)
            part += 1
    return out


def modularity(nodes, edges, assign: dict[str, int], *,
               resolution: float = DEFAULT_RESOLUTION) -> float:
    order, adj = _undirected(nodes, edges)
    deg = {n: sum(adj[n].values()) for n in order}
    two_m = sum(deg.values())
    if two_m <= 0:
        return 0.0
    return _modularity_adj(order, adj, deg, two_m, assign, resolution)


def _modularity_adj(order: list, adj: dict, deg: dict, two_m: float,
                    assign: dict, resolution: float) -> float:
    inside: dict = defaultdict(float)
    tot: dict = defaultdict(float)
    for n in order:
        c = assign.get(n, ISOLATED)
        tot[c] += deg[n]
        for u, w in adj[n].items():
            if assign.get(u, ISOLATED) == c:
                inside[c] += w
    q = 0.0
    for c in tot:
        if c == ISOLATED:
            continue
        q += inside[c] / two_m - resolution * (tot[c] / two_m) ** 2
    return q


def community_quality(nodes, edges, assign: dict[str, int], *,
                      resolution: float = DEFAULT_RESOLUTION) -> dict[int, dict]:
    order, adj = _undirected(nodes, edges)
    deg = {n: sum(adj[n].values()) for n in order}
    two_m = sum(deg.values())
    members: dict = defaultdict(list)
    for n in order:
        c = assign.get(n, ISOLATED)
        if c != ISOLATED:
            members[c].append(n)
    out: dict[int, dict] = {}
    for c, ms in members.items():
        inside = set(ms)
        w_in = 0.0
        w_out = 0.0
        for n in ms:
            for u, w in adj[n].items():
                if u in inside:
                    w_in += w
                else:
                    w_out += w
        w_in /= 2.0
        vol = sum(deg[n] for n in ms)
        pairs = len(ms) * (len(ms) - 1) / 2.0
        denom = min(vol, two_m - vol)
        out[c] = {
            "size": len(ms),
            "connected": _is_connected(ms, adj),
            "internal_edges": round(w_in, 4),
            "boundary_edges": round(w_out, 4),
            "density": round(w_in / pairs, 4) if pairs else 0.0,
            "conductance": round(w_out / denom, 4) if denom > 0 else 0.0,
            "modularity_share": round((w_in * 2 / two_m - resolution * (vol / two_m) ** 2)
                                      if two_m else 0.0, 4),
        }
    return out


def _is_connected(members: list[str], adj: dict) -> bool:
    if len(members) <= 1:
        return True
    inside = set(members)
    start = min(members)
    seen, stack = {start}, [start]
    while stack:
        for u in adj.get(stack.pop(), {}):
            if u in inside and u not in seen:
                seen.add(u)
                stack.append(u)
    return seen == inside
