# -*- coding: utf-8 -*-
from __future__ import annotations

from .query_base import _DIRECTED_RELS, _REVERSED_RELS


LAYOUTS = ("hub", "rank")
_LAYOUT_ALIAS = {"radial": "hub", "circle": "hub", "tree": "hub",
                 "organic": "hub", "dendro": "hub", "shell": "hub"}


def _global_rank(nodes: list[dict], directed: dict[str, set], math) -> None:
    ids = [n["id"] for n in nodes]
    inset = set(ids)
    out: dict[str, list[str]] = {}
    indeg = {i: 0 for i in ids}
    for s, targets in directed.items():
        if s not in inset:
            continue
        for t in sorted(targets):
            if t in inset:
                out.setdefault(s, []).append(t)
                indeg[t] += 1
    layer = {i: 0 for i in ids}
    queue = [i for i in ids if indeg[i] == 0]
    settled = set(queue)
    qi = 0
    while qi < len(queue):
        u = queue[qi]; qi += 1
        for v in out.get(u, ()):
            layer[v] = max(layer[v], layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                settled.add(v); queue.append(v)
    for i in ids:
        if i in settled:
            continue
        mx = -1
        for s, targets in directed.items():
            if i in targets and s in settled:
                mx = max(mx, layer[s])
        layer[i] = mx + 1
        settled.add(i)
    rows: dict[int, list[dict]] = {}
    for n in nodes:
        rows.setdefault(layer[n["id"]], []).append(n)
    cols = max(len(rows), 1)
    tallest = max((len(r) for r in rows.values()), default=1)
    y_step = 3.0 / max(tallest - 1, 1)
    band = _domain_order(nodes)
    slabs = max(len(set(band.values())), 1)
    z_step = 0.0 if slabs < 2 else 1.2 / (slabs - 1)
    for lv, row in rows.items():
        row.sort(key=lambda n: (band.get(n.get("domain") or "", 0),
                                -int(bool(n.get("pinned"))),
                                -int(n.get("degree") or 0), str(n.get("id"))))
        k = len(row)
        x = (lv - (cols - 1) / 2) * 0.5
        for j, n in enumerate(row):
            n["x"] = round(x, 6)
            n["y"] = round(((k - 1) / 2 - j) * y_step, 6)
            n["z"] = round((band.get(n.get("domain") or "", 0)
                            - (slabs - 1) / 2) * z_step, 6)
            n["x2"], n["y2"] = n["x"], n["y"]


def layout_positions(nodes: list[dict], edges: list[dict],
                     layout: str = "radial", topic_marks: bool = False,
                     cone: float = 1.0) -> list[dict]:
    import math
    GOLDEN = 2.399963229728653
    layout = _LAYOUT_ALIAS.get(layout, layout)
    if layout not in LAYOUTS:
        layout = "hub"
    adj: dict[str, set] = {}
    directed: dict[str, set] = {}
    connects: dict[str, set] = {}
    for e in edges or []:
        s, t = e.get("source"), e.get("target")
        if not s or not t:
            continue
        adj.setdefault(s, set()).add(t)
        adj.setdefault(t, set()).add(s)
        rel = e.get("type") or ""
        if rel == "CONNECTS":
            connects.setdefault(s, set()).add(t)
            connects.setdefault(t, set()).add(s)
        if rel in _DIRECTED_RELS:
            if rel in _REVERSED_RELS:
                directed.setdefault(t, set()).add(s)
            else:
                directed.setdefault(s, set()).add(t)
    if layout == "rank":
        _global_rank(nodes, directed, math)
    else:
        cone0 = min(_CONE0 * max(_CONE_MIN, min(_CONE_MAX, cone)), math.pi / 2)
        _global_hub(nodes, math, GOLDEN, topic_marks, cone0,
                    connects=connects, adj=adj)
    _dedupe_planar(nodes)
    return nodes


def _domain_path(dom: str) -> tuple[str, ...]:
    return tuple(p for p in (dom or "").split("/") if p)


def _common_prefix(paths: list[tuple[str, ...]]) -> tuple[str, ...]:
    real = [p for p in paths if p]
    if not real:
        return ()
    out = list(_shared_prefix(paths))
    if len(out) == min(len(p) for p in real):
        out = out[:-1]
    return tuple(out)


def _shared_prefix(paths: list[tuple[str, ...]]) -> tuple[str, ...]:
    real = [p for p in paths if p]
    if not real:
        return ()
    out: list[str] = []
    for i in range(min(len(p) for p in real)):
        seg = real[0][i]
        if not all(p[i] == seg for p in real):
            break
        out.append(seg)
    return tuple(out)


class _Branch:
    __slots__ = ("seg", "kids", "items", "weight")

    def __init__(self, seg: str):
        self.seg = seg
        self.kids: dict[str, "_Branch"] = {}
        self.items: list[dict] = []
        self.weight = 0

    def child(self, seg: str) -> "_Branch":
        b = self.kids.get(seg)
        if b is None:
            b = self.kids[seg] = _Branch(seg)
        return b


def _build_tree(nodes: list[dict]) -> _Branch:
    paths = [_domain_path(n.get("domain") or "") for n in nodes]
    base = _common_prefix(paths)
    root = _Branch("")
    for n, p in zip(nodes, paths):
        cur = root
        for seg in p[len(base):]:
            cur = cur.child(seg)
        cur.items.append(n)

    def weigh(b: _Branch) -> int:
        b.weight = len(b.items) + sum(weigh(k) for k in b.kids.values())
        return b.weight
    weigh(root)
    return root


def _ordered_children(b: _Branch) -> list:
    subs = sorted(b.kids.values(), key=lambda k: k.seg)
    items = sorted(b.items, key=lambda n: (-int(bool(n.get("pinned"))),
                                           -int(n.get("degree") or 0), str(n.get("id"))))
    return ([(k.weight, "branch", k.seg, k) for k in subs]
            + [(1, "node", str(n.get("id")), n) for n in items])


def _domain_order(nodes: list[dict]) -> dict[str, int]:
    root = _build_tree(nodes)
    order: dict[str, int] = {}

    def walk(b: _Branch) -> None:
        for _w, kind, _key, payload in _ordered_children(b):
            if kind == "branch":
                walk(payload)
            else:
                dom = payload.get("domain") or ""
                if dom not in order:
                    order[dom] = len(order)
    walk(root)
    return order


_R_BRANCH = (0.0, 0.52, 0.82, 1.02)
_R_LEAF = 0.5
_CONE0 = 1.15
_CONE_MIN, _CONE_MAX = 0.3, 1.4


def _mean_angle(angles: list[float], math):
    if not angles:
        return None
    cx = sum(math.cos(a) for a in angles)
    cy = sum(math.sin(a) for a in angles)
    if cx * cx + cy * cy < 1e-12:
        return None
    return math.atan2(cy, cx)


def _arc_gap(a: float, b: float, math) -> float:
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi)


def _cluster(items: list[dict], radius: float, math, center_w: float = 0.0,
             adj: dict | None = None) -> list:
    n = len(items)
    if n == 0:
        return []
    if n == 1:
        return [(0.0, 0.0)]
    w = [1.0 + math.sqrt(max(0.0, float(it.get("degree") or 0))) for it in items]
    out: list = [(0.0, 0.0)] * n
    rest = n
    rings = 1
    while 3 * rings * (rings + 1) < rest:
        rings += 1
    tot = rings * (rings + 1) // 2
    plan, start, demand = [], 0, []
    for k in range(1, rings + 1):
        cnt = rest * (k * (k + 1) // 2) // tot - start
        if cnt <= 0:
            continue
        mem = list(range(start, start + cnt))
        gaps = [(w[mem[j]] + w[mem[(j + 1) % cnt]]) / 2 for j in range(cnt)]
        plan.append((mem, gaps))
        demand.append((sum(gaps) or 1.0) + (1.0 + math.sqrt(max(0.0, center_w))
                                            if not plan[:-1] else 0.0))
        start += cnt
    radii, prev_r, prev_w = [], 0.0, 1.0 + math.sqrt(max(0.0, center_w))
    for mem, gaps in plan:
        mw = max(w[m] for m in mem)
        angular = (sum(gaps) or 1.0) / (2 * math.pi)
        radial = prev_r + 0.55 * (prev_w + mw) / 2
        rr = max(angular, radial)
        radii.append(rr)
        prev_r, prev_w = rr, mw
    scale = radius / (radii[-1] or 1.0)
    idx = {str(it.get("id")): i for i, it in enumerate(items)}
    seated: dict[int, float] = {}
    for ring_i, ((mem, gaps), rr0) in enumerate(zip(plan, radii)):
        rr = rr0 * scale
        gsum = sum(gaps) or 1.0
        off = math.pi / len(mem) if len(mem) > 1 else 0.0
        slots, acc = [], 0.0
        for g in gaps:
            slots.append(off * (ring_i % 2) + 2 * math.pi * acc / gsum)
            acc += g
        free = list(range(len(slots)))
        for m in mem:
            pick = 0
            if adj:
                aim = _mean_angle(
                    [seated[idx[nb]] for nb in sorted(adj.get(str(items[m].get("id")), ()))
                     if nb in idx and idx[nb] in seated], math)
                if aim is not None:
                    pick = min(range(len(free)),
                               key=lambda k: (round(_arc_gap(slots[free[k]], aim, math), 9), k))
            th = slots[free.pop(pick)]
            seated[m] = th
            out[m] = (rr * math.cos(th), rr * math.sin(th))
    return out


def _shell(depth: int) -> float:
    if depth < len(_R_BRANCH):
        return _R_BRANCH[depth]
    return _R_BRANCH[-1] + 0.16 * (depth - len(_R_BRANCH) + 1)


def _global_hub(nodes: list[dict], math, GOLDEN, topic_marks: bool = False,
                cone0: float = _CONE0, connects: dict | None = None,
                adj: dict | None = None) -> None:
    ends: dict[str, list[str]] = {}
    if connects:
        present = {n.get("id") for n in nodes}
        for n in nodes:
            if n.get("kind") != "bridge":
                continue
            arms = sorted(t for t in connects.get(n.get("id")) or () if t in present)
            if arms:
                ends[str(n.get("id"))] = arms
    tree_nodes = [n for n in nodes if str(n.get("id")) not in ends]
    root = _build_tree(tree_nodes)
    base = _common_prefix([_domain_path(n.get("domain") or "") for n in tree_nodes])
    seats: dict[tuple, tuple] = {}
    marks: list[dict] = []

    def basis(d):
        ax, ay, az = d
        hx, hy, hz = (1.0, 0.0, 0.0) if abs(ax) < 0.9 else (0.0, 1.0, 0.0)
        ux, uy, uz = ay * hz - az * hy, az * hx - ax * hz, ax * hy - ay * hx
        ul = math.sqrt(ux * ux + uy * uy + uz * uz) or 1.0
        ux, uy, uz = ux / ul, uy / ul, uz / ul
        vx, vy, vz = ay * uz - az * uy, az * ux - ax * uz, ax * uy - ay * ux
        return (ux, uy, uz), (vx, vy, vz)

    def spray(d, theta: float, phi: float):
        (ux, uy, uz), (vx, vy, vz) = basis(d)
        ct, st = math.cos(theta), math.sin(theta)
        cp, sp = math.cos(phi), math.sin(phi)
        return (d[0] * ct + (ux * cp + vx * sp) * st,
                d[1] * ct + (uy * cp + vy * sp) * st,
                d[2] * ct + (uz * cp + vz * sp) * st)

    def sphere(mid: float, i: int):
        z = 1.0 - 2.0 * mid
        rr = math.sqrt(max(0.0, 1.0 - z * z))
        ang = i * GOLDEN
        return (math.cos(ang) * rr, math.sin(ang) * rr, z)

    def place(b: _Branch, depth: int, d3, a0: float, a1: float, cone: float,
              path: tuple = ()) -> None:
        seats[path] = (d3, _shell(depth), (a0 + a1) / 2, a1 - a0)
        if path and topic_marks:
            mark = {
                "id": "domain:" + "/".join(path),
                "label": path[-1],
                "domain": "/".join(path[:-1]),
                "kind": "domain",
                "degree": b.weight,
                "props": {}, "tags": [], "ts": "",
            }
            rb = _shell(depth)
            mark["x"] = round(d3[0] * rb, 6)
            mark["y"] = round(d3[1] * rb, 6)
            mark["z"] = round(d3[2] * rb, 6)
            mark["x2"] = round(math.cos((a0 + a1) / 2) * rb, 6)
            mark["y2"] = round(math.sin((a0 + a1) / 2) * rb, 6)
            marks.append(mark)
        kids = _ordered_children(b)
        r_here = _shell(depth)
        span = a1 - a0
        bx2 = math.cos((a0 + a1) / 2) * r_here
        by2 = math.sin((a0 + a1) / 2) * r_here
        leafnodes = [p2 for _w, k, _k2, p2 in kids if k == "node"]
        disc = min(_R_LEAF * 0.85, 0.28 * max(r_here, 0.3) * span)
        spots = _cluster(leafnodes, disc, math, float(b.weight), adj=adj)
        leaf_i = 0
        for i, (_w, kind, _key, payload) in enumerate(kids):
            mid = (i + 0.5) / len(kids)
            nd3 = (sphere(mid, i) if depth == 0
                   else spray(d3, cone * math.sqrt(mid), i * GOLDEN))
            b0 = a0 + span * (i / len(kids))
            b1 = a0 + span * ((i + 1) / len(kids))
            if kind == "branch":
                place(payload, depth + 1, nd3, b0, b1, cone * 0.58, path + (payload.seg,))
                continue
            n = payload
            rr = r_here + _R_LEAF * (0.30 + 0.70 * math.sqrt(mid))
            n["x"] = round(nd3[0] * rr, 6)
            n["y"] = round(nd3[1] * rr, 6)
            n["z"] = round(nd3[2] * rr, 6)
            dx, dy = spots[leaf_i]
            leaf_i += 1
            n["x2"] = round(bx2 + dx, 6)
            n["y2"] = round(by2 + dy, 6)

    def seat_bridges() -> None:
        if not ends:
            return
        dom_of = {str(n.get("id")): n.get("domain") or "" for n in nodes}

        def key_of(dom: str) -> tuple:
            p = _domain_path(dom)
            while p and p not in seats:
                p = p[:-1]
            return p if p in seats else base

        groups: dict[tuple, list[dict]] = {}
        for n in nodes:
            arms = ends.get(str(n.get("id")))
            if arms:
                groups.setdefault(
                    tuple(sorted({key_of(dom_of.get(t, "")) for t in arms})), []).append(n)
        for k in sorted(groups):
            grp = sorted(groups[k], key=lambda n: (-int(n.get("degree") or 0),
                                                   str(n.get("id"))))
            arms3 = [seats[p] for p in k]
            sx, sy, sz = (sum(s[0][i] for s in arms3) for i in range(3))
            L = math.sqrt(sx * sx + sy * sy + sz * sz)
            d3 = (sx / L, sy / L, sz / L) if L > 1e-9 else arms3[0][0]
            rr = sum(s[1] for s in arms3) / len(arms3)
            cx = sum(math.cos(s[2]) for s in arms3)
            cy = sum(math.sin(s[2]) for s in arms3)
            ang = math.atan2(cy, cx) if cx * cx + cy * cy > 1e-18 else arms3[0][2]
            (ux, uy, uz), (vx, vy, vz) = basis(d3)
            disc = min(_R_LEAF * 0.85,
                       0.28 * max(rr, 0.3) * (sum(s[3] for s in arms3) / len(arms3)))
            for n, (ox, oy) in zip(grp, _cluster(grp, disc, math)):
                n["x"] = round(d3[0] * rr + ux * ox + vx * oy, 6)
                n["y"] = round(d3[1] * rr + uy * ox + vy * oy, 6)
                n["z"] = round(d3[2] * rr + uz * ox + vz * oy, 6)
                n["x2"] = round(math.cos(ang) * rr + ox, 6)
                n["y2"] = round(math.sin(ang) * rr + oy, 6)

    place(root, 0, (0.0, 0.0, 1.0), 0.0, 2 * math.pi, cone0, base)
    seat_bridges()
    nodes.extend(marks)


def _dedupe_planar(nodes: list[dict]) -> None:
    import math
    GOLDEN = 2.399963229728653
    seen: dict[tuple, list[dict]] = {}
    for n in nodes:
        x = n.get("x2", n.get("x", 0.0)) or 0.0
        y = n.get("y2", n.get("y", 0.0)) or 0.0
        seen.setdefault((round(x, 6), round(y, 6)), []).append(n)
    for (x, y), group in seen.items():
        if len(group) < 2:
            continue
        for k, n in enumerate(sorted(group, key=lambda m: str(m.get("id")))[1:]):
            eps = 0.012 * (1 + k // 8)
            ang = (k + 1) * GOLDEN
            n["x2"] = round(x + math.cos(ang) * eps, 6)
            n["y2"] = round(y + math.sin(ang) * eps, 6)
