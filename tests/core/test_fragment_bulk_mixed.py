from __future__ import annotations

import copy
import itertools
import json
import random

import pytest

from api import fragment, graph_edit, revstamp
from tests.core.test_fragment_bulk import OTHER, OWNER, _open, _write, dump, mode  # noqa: F401
from tests._slow import seeds


_FIRST_USE_CLOCK = ("first_seen", "last_arrival")


def _first_use_clock_masked(out):
    for key, row in out["nodes"].items():
        if "type-created-" in key or "concept:type." in key or "concept:relation." in key:
            props = json.loads(row["props"]) if isinstance(row.get("props"), str) else row.get("props")
            if isinstance(props, dict):
                row["props"] = json.dumps({k: ("<clock>" if k in _FIRST_USE_CLOCK else v) for k, v in props.items()},
                                          sort_keys=True)
    return out


def dump2(store):
    out = _first_use_clock_masked(dump(store))
    out["entities"] = sorted(json.dumps({k: v for k, v in r["n"].items() if not k.startswith("_")}, sort_keys=True, default=str)
                             for r in store.run("MATCH (n:Entity) RETURN n") or [])
    out["typed"] = sorted(json.dumps([r["s"], r["d"], {k: v for k, v in r["r"].items() if not k.startswith("_")}],
                                     sort_keys=True, default=str)
                          for r in store.run("MATCH (a)-[r:TYPED]->(b) RETURN coalesce(a.concept_id, a.entity_id, a.record_id) AS s, "
                                             "coalesce(b.concept_id, b.entity_id, b.record_id) AS d, r AS r") or [])
    return out


def prior():
    nodes = [{"id": f"concept:e{i}", "type": "concept", "title": f"Existing {i}"} for i in range(8)]
    nodes += [{"id": f"record:e{i}", "type": "record", "title": f"ExistingR {i}"} for i in range(8)]
    nodes += [{"id": "decision:e0", "type": "decision", "title": "ED0"}, {"id": "widget:e0", "type": "widget", "title": "EW0"},
              {"id": "concept:legacy-bare", "type": "concept", "title": "bare"}]
    return {"owner": OWNER, "nodes": nodes, "edges": [{"from": "concept:e0", "to": "concept:e1", "type": "relates_to"},
                                                      {"from": "record:e0", "to": "record:e1", "type": "supersedes", "evidence": "old"}]}


def fuzz_fragment(seed: int) -> dict:
    rng = random.Random(seed)
    new_c = [f"concept:n{i}" for i in range(10)]
    new_r = [f"record:n{i}" for i in range(10)]
    new_d = [f"decision:n{i}" for i in range(3)]
    nodes = [{"id": i, "type": "concept", "title": f"api/n.py:{i}"} for i in new_c]
    nodes += [{"id": i, "type": "record", "title": f"NR {i}", "props": {"row": {"k": 1}}} for i in new_r]
    nodes += [{"id": i, "type": "decision", "title": f"ND {i}"} for i in new_d]
    nodes += [{"id": "bridge:n0", "type": "bridge", "title": "NB"}, {"id": "widget:n0", "type": "widget", "title": "NW"},
              {"id": "concept:agent-x", "type": "concept", "title": "Agent X"},
              {"id": "concept:e1", "type": "concept", "title": "Existing 1 renamed"}]
    if rng.random() < 0.5:
        nodes.append({"id": "record:n2", "type": "record", "title": "NR repeated"})
    if rng.random() < 0.5:
        nodes.append({"id": "record:subj", "type": "record", "title": "S", "props": {"subject_path": "repo:a/b.py"}})
    rng.shuffle(nodes)
    ex_c = [f"concept:e{i}" for i in range(8)] + ["concept:legacy-bare", "legacy-bare"]
    ex_r = [f"record:e{i}" for i in range(8)]
    pool = {"c": new_c + ex_c + ["concept:agent-x"], "r": new_r + ex_r + ["record:subj"], "d": new_d + ["decision:e0"],
            "any": new_c + new_r + new_d + ex_c + ex_r + ["bridge:n0", "widget:n0", "widget:e0", "concept:ghost", "domain:x/y"]}
    edges = []
    for _ in range(rng.randrange(40, 90)):
        t = rng.choices(["relates_to", "derives_from", "prerequisite_of", "inherits_from", "about", "supersedes", "connects_via",
                         "returns_to", "typed"], weights=(30, 12, 8, 4, 10, 8, 4, 2, 6))[0]
        if t == "about":
            a, b = rng.choice(pool["d"]), rng.choice(pool["c"] + pool["d"])
        elif t == "supersedes":
            k = rng.choice("rd")
            a, b = rng.choice(pool[k]), rng.choice(pool[k])
        elif t == "connects_via":
            a, b = "bridge:n0", rng.choice(pool["c"])
        elif t == "returns_to":
            a, b = "concept:agent-x", rng.choice(["concept:agent-x", "concept:n1"])
        elif t == "typed":
            a, b = rng.choice(["widget:n0", "widget:e0", rng.choice(pool["c"])]), rng.choice(["widget:n0", "widget:e0", rng.choice(pool["c"])])
            t = "uses"
        elif rng.random() < 0.5:
            a, b = rng.choice(pool["c"]), rng.choice(pool["c"])
        elif rng.random() < 0.5:
            a, b = rng.choice(pool["r"]), rng.choice(pool["r"] + pool["c"])
        else:
            a, b = rng.choice(pool["any"]), rng.choice(pool["any"])
        e = {"from": a, "to": b, "type": t}
        if rng.random() < 0.4 or t in ("supersedes", "returns_to"):
            e["evidence"] = f"why {rng.randrange(3)}"
        if rng.random() < 0.15:
            e["confidence"] = rng.choice([0.4, 0.9])
        edges.append(e)
        if rng.random() < 0.08:
            edges.append(dict(e))
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


def _go(tmp_path, monkeypatch, frag, *, stamp_edges, clock, authored=False, before=None):
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            for step in (before or [prior()]):
                _write(st, step, monkeypatch, batch=False)
        res = []
        for st, flag in ((b, True), (s, False)):
            if clock == "moving":
                tick = itertools.count(1_800_000_000_000, 5)
                monkeypatch.setattr(revstamp, "_wall_ms", lambda t=tick: next(t))
            res.append(_write(st, frag, monkeypatch, batch=flag, stamp_edges=stamp_edges, authored=authored))
        assert res[0] == res[1]
        assert dump2(b) == dump2(s)
        return dump2(s)
    finally:
        b.close(); s.close()


@pytest.mark.parametrize("seed", seeds(3))
@pytest.mark.parametrize("stamp_edges", [True, False])
@pytest.mark.parametrize("clock", ["frozen", "moving"])
def test_fuzz_partial_flush_matches_one_at_a_time(mode, seed, stamp_edges, clock, tmp_path, monkeypatch):
    final = _go(tmp_path, monkeypatch, fuzz_fragment(seed), stamp_edges=stamp_edges, clock=clock)
    assert final["edges"]


SPANS = (None, ("2026-02-01", None), (None, "2026-03-01"), ("2026-02-01", "2026-02-15"), ("2026-03-01", "2026-04-01"))


def _span_fields(span) -> dict:
    return {} if span is None else {k: v for k, v in zip(("valid_from", "valid_until"), span) if v}


def link_prior() -> dict:
    nodes = [{"id": f"record:e{i}", "type": "record", "title": f"ER {i}", **_span_fields(SPANS[i % len(SPANS)])}
             for i in range(8)]
    nodes += [{"id": f"concept:e{i}", "type": "concept", "title": f"EC {i}"} for i in range(4)]
    nodes += [{"id": "decision:e0", "type": "decision", "title": "ED0", "props": {"valid_from": "2026-01-01"}},
              {"id": "decision:e1", "type": "decision", "title": "ED1"},
              {"id": "concept:doc.old-a", "type": "concept", "title": "Doc A"}]
    return {"owner": OWNER, "nodes": nodes, "edges": [{"from": "record:e1", "to": "record:e0", "type": "supersedes", "evidence": "old"},
                                                      {"from": "record:e0", "to": "concept:e0", "type": "relates_to"}]}


def theirs_prior() -> dict:
    return {"owner": OTHER, "nodes": [{"id": "record:theirs", "type": "record", "title": "TR"},
                                      {"id": "concept:theirs", "type": "concept", "title": "TC"}], "edges": []}


def link_fragment(seed: int) -> dict:
    rng = random.Random(1000 + seed)
    new_r = [f"record:m{i}" for i in range(14)]
    new_c = [f"concept:m{i}" for i in range(4)]
    new_d = [f"decision:m{i}" for i in range(3)]
    nodes = [{"id": i, "type": "record", "title": f"MR {i}", "props": {"row": {"n": n}}, **_span_fields(rng.choice(SPANS))}
             for n, i in enumerate(new_r)]
    nodes += [{"id": i, "type": "concept", "title": f"MC {i}"} for i in new_c]
    nodes += [{"id": i, "type": "decision", "title": f"MD {i}", "props": {"valid_until": "2026-05-01"} if rng.random() < 0.5 else {}}
              for i in new_d]
    nodes += [{"id": "concept:doc.new-a", "type": "concept", "title": "Doc NA"},
              {"id": "concept:doc.new-b", "type": "concept", "title": "Doc NB"},
              {"id": "record:e2", "type": "record", "title": "ER 2 renamed"}]
    if rng.random() < 0.5:
        nodes.append({"id": "record:m3", "type": "record", "title": "MR repeated"})
    rng.shuffle(nodes)
    old_r = [f"record:e{i}" for i in range(8)]
    old_c = [f"concept:e{i}" for i in range(4)]
    targets_c = new_c + old_c + ["concept:theirs", "concept:ghost", "decision:e0", "decision:e1"] + new_d
    kinds = ["relates_to", "derives_from", "prerequisite_of", "inherits_from"]
    edges = []
    for _ in range(rng.randrange(60, 110)):
        pick = rng.random()
        if pick < 0.40:
            a = rng.choice(new_r + ["record:e2"]) if rng.random() < 0.85 else rng.choice(old_r)
            b = rng.choice(new_r + old_r + ["record:theirs", "record:ghost", "record:m0"])
            if rng.random() < 0.05:
                b = a
            e = {"from": a, "to": b, "type": "supersedes"}
            if rng.random() < 0.92:
                e["evidence"] = f"newer {rng.randrange(3)}"
        elif pick < 0.50:
            a, b = rng.choice(new_d + ["decision:e0"]), rng.choice(new_d + ["decision:e1", "decision:e0"])
            e = {"from": a, "to": b, "type": "supersedes", "evidence": "d"}
        elif pick < 0.55:
            e = {"from": rng.choice(["concept:doc.new-a", "concept:doc.old-a"]), "to": rng.choice(["concept:doc.new-b", "concept:doc.old-a", "concept:doc.new-a"]),
                 "type": "supersedes", "evidence": "doc"}
        elif pick < 0.90:
            e = {"from": rng.choice(new_r + old_r), "to": rng.choice(targets_c), "type": rng.choice(kinds)}
            if rng.random() < 0.4:
                e["evidence"] = f"why {rng.randrange(3)}"
        else:
            e = {"from": rng.choice(new_c + old_c), "to": rng.choice(new_c + old_c + new_r), "type": rng.choice(kinds)}
        if rng.random() < 0.15:
            e["confidence"] = rng.choice([0.4, 0.9])
        if rng.random() < 0.05:
            e["created"] = "2026-01-02"
        if rng.random() < 0.05:
            e["props"] = {"k": 1}
        edges.append(e)
        if rng.random() < 0.12:
            edges.append(dict(e, **({"evidence": "changed"} if rng.random() < 0.5 else {})))
        if rng.random() < 0.06:
            edges.append(dict(e, type=rng.choice(kinds)))
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


@pytest.mark.parametrize("seed", seeds(5))
@pytest.mark.parametrize("stamp_edges", [True, False])
@pytest.mark.parametrize("clock", ["frozen", "moving"])
def test_supersedes_and_record_links_match_one_at_a_time(mode, seed, stamp_edges, clock, tmp_path, monkeypatch):
    final = _go(tmp_path, monkeypatch, link_fragment(seed), stamp_edges=stamp_edges, clock=clock, authored=seed % 2 == 1,
                before=[link_prior(), theirs_prior()])
    assert any(e[0] == "SUPERSEDES" for e in final["edges"]) and any(e[0] == "ATTACHES_TO" for e in final["edges"])


@pytest.mark.slow


def test_the_link_fuzz_collects_both_routes(mode, tmp_path, monkeypatch):
    from api import fragment_bulk
    seen = {"SUPERSEDES": 0, "ATTACHES_TO": 0, "typed": 0, "holds": 0, "flush": 0}
    real_add, real_holds, real_flush = (fragment_bulk.BulkWrites.add, fragment_bulk.BulkWrites.holds,
                                        fragment_bulk.BulkWrites.flush)

    def add(self, rel, *a, **k):
        seen[rel] = seen.get(rel, 0) + 1
        seen["typed"] += bool(k.get("etype"))
        return real_add(self, rel, *a, **k)

    def holds(self, *a, **k):
        out = real_holds(self, *a, **k)
        seen["holds"] += bool(out)
        return out

    def flush(self):
        seen["flush"] += 1
        return real_flush(self)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "add", add)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "holds", holds)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "flush", flush)
    for seed in range(4):
        (tmp_path / str(seed)).mkdir()
        _go(tmp_path / str(seed), monkeypatch, link_fragment(seed), stamp_edges=True, clock="frozen",
            before=[link_prior(), theirs_prior()])
    print("link fuzz:", seen)
    assert seen["SUPERSEDES"] > 40 and seen["ATTACHES_TO"] > 40 and seen["typed"] == seen["ATTACHES_TO"]
    assert seen["holds"] > 5 and seen["flush"] > 20


def _spans_case(old_span, new_span, how):
    old = {"id": "record:old", "type": "record", "title": "Old", **_span_fields(old_span)}
    new = {"id": "record:new", "type": "record", "title": "New", **_span_fields(new_span)}
    prior_nodes = {"existing": [old], "new": [], "both": []}[how]
    nodes = {"existing": [new], "new": [new, old], "both": [new, old]}[how]
    return ({"owner": OWNER, "nodes": prior_nodes, "edges": []},
            {"owner": OWNER, "nodes": nodes, "edges": [{"from": "record:new", "to": "record:old", "type": "supersedes", "evidence": "newer"}]})


@pytest.mark.parametrize("how", ["existing", "new"])
@pytest.mark.parametrize("old_span", [None, (None, "2026-02-01"), ("2026-01-01", "2026-02-10")])
@pytest.mark.parametrize("new_span", [None, ("2026-02-01", None)])
def test_supersedes_interval_warnings_match(mode, how, old_span, new_span, tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_STRICT_ENTITY_TYPES", raising=False)
    first, second = _spans_case(old_span, new_span, how)
    final = _go(tmp_path, monkeypatch, second, stamp_edges=True, clock="frozen", authored=True, before=[first])
    assert any(e[0] == "SUPERSEDES" for e in final["edges"])


def test_interval_warnings_come_from_the_bulk_path(mode, tmp_path, monkeypatch):
    from api import fragment_bulk
    first, second = _spans_case(None, ("2026-02-01", None), "existing")
    b = _open(tmp_path, "b")
    try:
        _write(b, first, monkeypatch, batch=False)
        queries = []
        real = b.run

        def spy(q, p=None, **kw):
            queries.append(q)
            return real(q, p, **kw)
        b.run = spy
        out, _ends = _write(b, second, monkeypatch, batch=True)
        b.run = real
    finally:
        b.close()
    assert any("has no valid_until" in str(w) for w in out["warnings"])
    assert not any("RETURN n.valid_from AS vf" in q for q in queries)


def test_recreated_supersedes_and_attach_edges_drop_their_deletion_markers(mode, tmp_path, monkeypatch):
    frag = {"owner": OWNER,
            "nodes": [{"id": "record:t0", "type": "record", "title": "T0"}, {"id": "record:t1", "type": "record", "title": "T1"},
                      {"id": "concept:t2", "type": "concept", "title": "T2"}],
            "edges": [{"from": "record:t1", "to": "record:t0", "type": "supersedes", "evidence": "newer"},
                      {"from": "record:t1", "to": "concept:t2", "type": "relates_to"},
                      {"from": "record:t1", "to": "concept:t2", "type": "derives_from"}]}
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            fragment.merge_fragment(copy.deepcopy(frag), store=st)
            assert graph_edit.delete_edge("record:t1", "supersedes", "record:t0", owner=OWNER, store=st).get("found")
            assert graph_edit.delete_edge("record:t1", "relates_to", "concept:t2", owner=OWNER, store=st).get("found")
            assert graph_edit.delete_node("record:t1", owner=OWNER, store=st).get("found")
            assert dump(st)["tombstones"]
        again = {**frag, "nodes": frag["nodes"][1:2]}
        assert _write(b, again, monkeypatch, batch=True) == _write(s, again, monkeypatch, batch=False)
        assert dump2(b) == dump2(s)
        assert dump(b)["tombstones"] == []
        assert sum(1 for e in dump(b)["edges"] if e[0] == "ATTACHES_TO") == 2
    finally:
        b.close(); s.close()


def _rows(n_old: int, n_new: int) -> tuple[dict, dict]:
    old = {"owner": OWNER, "nodes": [{"id": f"record:old-{i}", "type": "record", "title": f"Old {i}"} for i in range(n_old)]
           + [{"id": f"concept:c-{i}", "type": "concept", "title": f"C {i}"} for i in range(5)], "edges": []}
    new = {"owner": OWNER, "nodes": [{"id": f"record:new-{i}", "type": "record", "title": f"New {i}"} for i in range(n_new)],
           "edges": []}
    for i in range(n_new):
        new["edges"] += [{"from": f"record:new-{i}", "to": f"record:old-{(i * 3) % n_old}", "type": "supersedes", "evidence": "newer"},
                         {"from": f"record:new-{i}", "to": f"concept:c-{i % 5}", "type": "relates_to"},
                         {"from": f"record:new-{i}", "to": f"concept:c-{(i + 1) % 5}", "type": "derives_from", "evidence": "d"}]
        if i:
            new["edges"].append({"from": f"record:new-{i}", "to": f"record:new-{i - 1}", "type": "supersedes", "evidence": "chain"})
    return old, new


def test_statement_count_with_supersedes_and_record_links_does_not_grow(mode, tmp_path, monkeypatch):
    from tests.core.test_fragment_bulk import _Counting
    counts = {}
    for n in (20, 200):
        store = _open(tmp_path, f"rows-{n}")
        try:
            old, new = _rows(max(n, 20), n)
            fragment.merge_fragment(old, store=store)
            counted = _Counting(store)
            out = fragment.merge_fragment(new, store=counted)
            assert out["merged"]["edges"]["created"] == len(new["edges"])
            counts[n] = counted.statements
        finally:
            store.close()
    assert counts[200] <= counts[20] + 12
    assert counts[200] < 90


def test_rows_with_supersedes_and_record_links_match(mode, tmp_path, monkeypatch):
    old, new = _rows(30, 40)
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            _write(st, old, monkeypatch, batch=False)
        assert _write(b, new, monkeypatch, batch=True, authored=True) == _write(s, new, monkeypatch, batch=False, authored=True)
        assert dump2(b) == dump2(s)
        assert sum(1 for e in dump(b)["edges"] if e[0] == "SUPERSEDES") == 40 + 39
    finally:
        b.close(); s.close()


def _bulk_edge_cpu(tmp_path, name: str, padding: int) -> float:
    import time

    class Timing:
        def __init__(self, inner):
            self._inner = inner
            self.cpu = 0.0

        def run(self, query, params=None, **kw):
            if "-[r:SUPERSEDES]->" not in query:
                return self._inner.run(query, params, **kw)
            start = time.process_time()
            try:
                return self._inner.run(query, params, **kw)
            finally:
                self.cpu += time.process_time() - start

        def __getattr__(self, attr):
            return getattr(self._inner, attr)

    store = _open(tmp_path, name)
    try:
        existing = {"owner": OWNER, "nodes": [{"id": f"record:pad-{i}", "type": "record", "title": f"P{i}"}
                                              for i in range(padding)], "edges": []}
        fragment.merge_fragment(existing, store=store)
        rows = 1000
        new = {"owner": OWNER, "nodes": [{"id": f"record:new-{i}", "type": "record", "title": f"N{i}"} for i in range(rows)],
               "edges": [{"from": f"record:new-{i}", "to": f"record:pad-{(i * 2 + k) % 700}", "type": "supersedes", "evidence": "n"}
                         for i in range(rows) for k in (0, 1)]}
        timed = Timing(store)
        out = fragment.merge_fragment(new, store=timed)
        assert out["merged"]["edges"]["created"] == 2 * rows
        return timed.cpu
    finally:
        store.close()


def test_the_bulk_edge_statement_does_not_slow_down_with_the_size_of_the_store(mode, tmp_path):
    small = _bulk_edge_cpu(tmp_path, "small", 700)
    large = _bulk_edge_cpu(tmp_path, "large", 7000)
    print("bulk edge statement cpu:", round(small, 3), round(large, 3))
    assert large < 2 * small + 0.1


@pytest.mark.slow


def test_fuzz_actually_takes_the_partial_flush_branches(mode, tmp_path, monkeypatch):
    from api import fragment_bulk
    seen = {"settle": 0, "settle_full": 0, "flush": 0, "add": 0, "stamp_existing": 0}
    real_settle, real_flush, real_add = (fragment_bulk.BulkWrites.settle, fragment_bulk.BulkWrites.flush,
                                         fragment_bulk.BulkWrites.add)

    def settle(self, a, b):
        seen["settle"] += 1
        if a in self._stamped or b in self._stamped:
            seen["settle_full"] += 1
        return real_settle(self, a, b)

    def flush(self):
        seen["flush"] += 1
        return real_flush(self)

    def add(self, *a, **k):
        seen["add"] += 1
        if any(x.rsplit(":", 1)[-1].startswith("e") for x in (str(a[2]), str(a[3]))):
            seen["stamp_existing"] += 1
        return real_add(self, *a, **k)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "settle", settle)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "flush", flush)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "add", add)
    for seed in range(4):
        _go(tmp_path / str(seed), monkeypatch, fuzz_fragment(seed), stamp_edges=True, clock="frozen") if (tmp_path / str(seed)).mkdir() is None else None
    print("branches taken:", seen)
    assert seen["settle"] > 20 and seen["settle_full"] > 5 and seen["settle"] > seen["settle_full"]
    assert seen["stamp_existing"] > 10


def test_bare_and_foreign_existing_endpoints(mode, tmp_path, monkeypatch):
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            _write(st, prior(), monkeypatch, batch=False)
            _write(st, {"owner": OTHER, "nodes": [{"id": "concept:theirs", "type": "concept", "title": "T"}], "edges": []},
                   monkeypatch, batch=False)
        frag = {"owner": OWNER, "nodes": [{"id": "concept:n0", "type": "concept", "title": "N0"}, {"id": "concept:n1", "type": "concept", "title": "N1"}],
                "edges": [{"from": "concept:n0", "to": "legacy-bare", "type": "relates_to"},
                          {"from": "concept:n0", "to": "concept:legacy-bare", "type": "derives_from"},
                          {"from": "concept:n1", "to": "concept:theirs", "type": "relates_to"},
                          {"from": "concept:n1", "to": "domain:x/y", "type": "relates_to"},
                          {"from": "concept:n1", "to": "widget:e0", "type": "relates_to"},
                          {"from": "concept:e3", "to": "concept:n1", "type": "prerequisite_of"},
                          {"from": "concept:e3", "to": "concept:e4", "type": "prerequisite_of"}]}
        ra = _write(b, frag, monkeypatch, batch=True)
        rb = _write(s, frag, monkeypatch, batch=False)
        assert ra == rb
        assert dump2(b) == dump2(s)
    finally:
        b.close(); s.close()


def test_recreated_node_with_edge_tombstone_to_an_existing_node(mode, tmp_path, monkeypatch):
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        frag = {"owner": OWNER, "nodes": [{"id": "concept:n0", "type": "concept", "title": "N0"}],
                "edges": [{"from": "concept:n0", "to": "concept:e2", "type": "relates_to"},
                          {"from": "concept:e3", "to": "concept:n0", "type": "derives_from"}]}
        for st in (b, s):
            _write(st, prior(), monkeypatch, batch=False)
            fragment.merge_fragment(copy.deepcopy(frag), store=st)
            assert graph_edit.delete_edge("concept:n0", "relates_to", "concept:e2", owner=OWNER, store=st).get("found")
            assert graph_edit.delete_node("concept:n0", owner=OWNER, store=st).get("found")
            assert dump(st)["tombstones"]
        ra = _write(b, frag, monkeypatch, batch=True)
        rb = _write(s, frag, monkeypatch, batch=False)
        assert ra == rb and dump2(b) == dump2(s)
    finally:
        b.close(); s.close()


def test_failing_detach_delete_leaves_a_node_that_a_rewrite_heals(mode, tmp_path, monkeypatch):
    s = _open(tmp_path, "heal")
    try:
        frag = {"owner": OWNER, "nodes": [{"id": "concept:h", "type": "concept", "title": "api/h.py:run color.alert.9"}], "edges": []}
        fragment.merge_fragment(copy.deepcopy(frag), store=s)
        want = dump(s)["identifiers"]
        real = s.run

        def flaky(q, p=None, **kw):
            if "DETACH DELETE" in q:
                raise RuntimeError("simulated")
            return real(q, p, **kw)
        s.run = flaky
        done = graph_edit.delete_node("concept:h", owner=OWNER, store=s)
        s.run = real
        assert done.get("error")
        alive = s.run("MATCH (n:Concept) WHERE n.concept_id CONTAINS 'concept:h' RETURN count(n) AS c")[0]["c"]
        print("after failed DETACH DELETE: node rows", alive, "identifier rows", len(dump(s)["identifiers"]))
        left = [r for r in dump(s)["identifiers"] if '"kind": "ready"' not in r]
        assert alive == 1 and left == []
        fragment.merge_fragment(copy.deepcopy(frag), store=s)
        assert dump(s)["identifiers"] == want
    finally:
        s.close()


def test_dry_run_delete_keeps_identifier_rows(mode, tmp_path):
    s = _open(tmp_path, "dry")
    try:
        fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": "concept:d", "type": "concept", "title": "api/d.py:run color.alert.9"}], "edges": []}, store=s)
        before = dump(s)["identifiers"]
        out = graph_edit.delete_node("concept:d", owner=OWNER, store=s, dry_run=True)
        assert out.get("dry_run") and dump(s)["identifiers"] == before and before
    finally:
        s.close()


def test_existing_pairs_stay_one_at_a_time(mode, tmp_path, monkeypatch):
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            _write(st, prior(), monkeypatch, batch=False)
        frag = {"owner": OWNER, "nodes": [{"id": "concept:n0", "type": "concept", "title": "N0"}],
                "edges": [{"from": "concept:e0", "to": "concept:e1", "type": "relates_to"},
                          {"from": "concept:e1", "to": "concept:e0", "type": "relates_to", "evidence": "r"},
                          {"from": "concept:e2", "to": "concept:e3", "type": "relates_to"},
                          {"from": "concept:n0", "to": "concept:e0", "type": "relates_to"}]}
        ra = _write(b, frag, monkeypatch, batch=True)
        rb = _write(s, frag, monkeypatch, batch=False)
        assert ra == rb and dump2(b) == dump2(s)
        assert rb[0]["merged"]["edges"].get("unchanged") or rb[0]["merged"]["edges"].get("skipped_duplicate")
    finally:
        b.close(); s.close()


def test_drop_node_shadows_tries_both_statements(mode, tmp_path):
    s = _open(tmp_path, "shadows")
    try:
        fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": "concept:sh", "type": "concept", "title": "api/s.py:run"}], "edges": []}, store=s)
        real = s.run
        ran = []

        def spy(q, p=None, **kw):
            if "_SyncBase" in q and "DELETE" in q:
                ran.append(q)
            return real(q, p, **kw)
        s.run = spy
        s._remnants.add("NodeVec")
        try:
            graph_edit._drop_node_shadows(s, "concept:sh", OWNER, "concept:sh")
            raised = False
        except Exception:
            raised = True
        finally:
            s._remnants.discard("NodeVec"); s.run = real
        assert raised and ran, (raised, ran)
    finally:
        s.close()


def test_sync_delete_removes_identifier_rows_before_the_node(mode, tmp_path, monkeypatch):
    from api import sync
    s = _open(tmp_path, "syncdel")
    try:
        fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": "concept:sd", "type": "concept", "title": "api/sd.py:run color.alert.9"}], "edges": []}, store=s)
        bundle = {"nodes": [], "edges": [], "tombstones": [{"node_id": "concept:sd", "label": "Concept",
                                                              "deleted_at": revstamp._fmt(1_800_000_000_000 + 10_000), "rev": 5}]}
        before = [r for r in dump(s)["identifiers"] if '"kind": "ready"' not in r]
        real = s.run

        def flaky(q, p=None, **kw):
            if "DETACH DELETE x" in q:
                raise RuntimeError("simulated")
            return real(q, p, **kw)
        s.run = flaky
        try:
            sync.apply_delta(owner=OWNER, store=s, bundle=copy.deepcopy(bundle))
        except Exception:
            pass
        s.run = real
        alive = s.run("MATCH (n:Concept) WHERE n.concept_id CONTAINS 'concept:sd' RETURN count(n) AS c")[0]["c"]
        left = [r for r in dump(s)["identifiers"] if '"kind": "ready"' not in r]
        print("sync delete failing at DETACH DELETE: node rows", alive, "identifier rows", len(left))
        assert alive == 1 and sorted(left) == sorted(before) and before
        sync.apply_delta(owner=OWNER, store=s, bundle=copy.deepcopy(bundle))
        assert s.run("MATCH (n:Concept) WHERE n.concept_id CONTAINS 'concept:sd' RETURN count(n) AS c")[0]["c"] == 0
    finally:
        s.close()


def stored_prior() -> dict:
    nodes = [{"id": f"record:s{i}", "type": "record", "title": f"api/orders_{i}.py:handle ORD-{i:03d}",
              "domain": f"vinc/bulk/d{i % 3}", "props": {"row": {"n": i, "note": f"ticket BENCH-{i} src/orders/v0/h_{i}.py"}},
              **_span_fields(SPANS[i % len(SPANS)])} for i in range(14)]
    nodes += [{"id": f"concept:s{i}", "type": "concept", "title": f"Stored concept {i}", "domain": "vinc/bulk/c"}
              for i in range(8)]
    nodes += [{"id": "decision:s0", "type": "decision", "title": "SD0"}, {"id": "decision:s1", "type": "decision", "title": "SD1"},
              {"id": "concept:doc.s-a", "type": "concept", "title": "Doc SA"}, {"id": "concept:doc.s-b", "type": "concept", "title": "Doc SB"}]
    edges = [{"from": "record:s1", "to": "record:s0", "type": "supersedes", "evidence": "old"},
             {"from": "record:s2", "to": "record:s0", "type": "supersedes", "evidence": "older", "confidence": 0.4},
             {"from": "record:s3", "to": "record:s4", "type": "relates_to", "evidence": "pair"},
             {"from": "record:s5", "to": "record:s6", "type": "derives_from", "evidence": "d", "confidence": 0.9},
             {"from": "record:s7", "to": "concept:s0", "type": "relates_to"},
             {"from": "record:s8", "to": "concept:s1", "type": "relates_to", "evidence": "e", "confidence": 0.5},
             {"from": "record:s8", "to": "concept:s1", "type": "derives_from", "evidence": "e2"},
             {"from": "concept:s0", "to": "concept:s1", "type": "relates_to"},
             {"from": "concept:s2", "to": "concept:s1", "type": "relates_to", "evidence": "back"},
             {"from": "concept:s3", "to": "concept:s4", "type": "prerequisite_of", "evidence": "pre"},
             {"from": "decision:s0", "to": "concept:s2", "type": "about"},
             {"from": "decision:s1", "to": "decision:s0", "type": "supersedes", "evidence": "d"},
             {"from": "concept:doc.s-b", "to": "concept:doc.s-a", "type": "supersedes", "evidence": "doc"}]
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


def stored_fragment(seed: int) -> dict:
    rng = random.Random(5000 + seed)
    recs = [f"record:s{i}" for i in range(14)]
    cons = [f"concept:s{i}" for i in range(8)]
    decs = ["decision:s0", "decision:s1"]
    new_r = [f"record:t{i}" for i in range(4)]
    nodes = []
    for i, rid in enumerate(recs):
        if rng.random() < 0.7:
            node = {"id": rid, "type": "record", "title": f"api/orders_{i}.py:handle ORD-{i:03d}",
                    "domain": f"vinc/bulk/d{i % 3}", "props": {"row": {"n": i, "note": f"ticket BENCH-{i} src/orders/v0/h_{i}.py"}},
                    **_span_fields(SPANS[i % len(SPANS)])}
            roll = rng.random()
            if roll < 0.3:
                node["props"] = {"row": {"n": i + 1, "note": f"ticket BENCH-{i + 50} src/orders/v1/h_{i}.py"}}
            elif roll < 0.5:
                node["title"] = f"api/orders_{i}.py:handle_v2 ORD-{i:03d}"
            elif roll < 0.6:
                node["domain"] = "vinc/bulk/moved"
            elif roll < 0.7:
                node.update(_span_fields(rng.choice(SPANS)))
            nodes.append(node)
    for i, cid in enumerate(cons):
        if rng.random() < 0.6:
            nodes.append({"id": cid, "type": "concept", "title": f"Stored concept {i}" + (" renamed" if rng.random() < 0.3 else ""),
                          "domain": "vinc/bulk/c"})
    if rng.random() < 0.7:
        nodes.append({"id": "decision:s0", "type": "decision", "title": "SD0" + (" renamed" if rng.random() < 0.5 else "")})
    if rng.random() < 0.5:
        nodes.append({"id": "concept:doc.s-a", "type": "concept", "title": "Doc SA"})
    nodes += [{"id": i, "type": "record", "title": f"api/new_{i[-1]}.py:run", "props": {"row": {"k": 1}}} for i in new_r]
    if rng.random() < 0.5:
        nodes.append({"id": "record:s9", "type": "record", "title": "repeated"})
    nodes.append({"id": "concept:theirs", "type": "concept", "title": "mine now?"})
    rng.shuffle(nodes)
    kinds = ["relates_to", "derives_from", "prerequisite_of", "inherits_from"]
    evidence = [None, "pair", "same", "changed", "why"]
    edges = []
    held = stored_prior()["edges"]
    mirrored = {("record:s3", "record:s4"), ("concept:s0", "concept:s1")}
    resent = rng.sample([e for e in held if (e["from"], e["to"]) not in mirrored], rng.randrange(7, len(held) - 1))
    for e in resent:
        e = dict(e)
        roll = rng.random()
        if roll < 0.2:
            e["evidence"] = "changed"
        elif roll < 0.3:
            e.pop("evidence", None)
        elif roll < 0.4:
            e["confidence"] = rng.choice([0.4, 0.5, 0.9])
        elif roll < 0.5 and e["type"] in kinds:
            e["from"], e["to"] = e["to"], e["from"]
        edges.append(e)
    edges += [{"from": "record:s4", "to": "record:s3", "type": "relates_to", "evidence": rng.choice(["pair", "flip"])},
              {"from": "concept:s1", "to": "concept:s0", "type": "relates_to", **({"evidence": "flip"} if rng.random() < 0.5 else {})}]
    for _ in range(rng.randrange(70, 130)):
        pick = rng.random()
        if pick < 0.22:
            a, b = rng.choice(recs + new_r), rng.choice(recs + new_r + ["record:ghost", "record:theirs"])
            e = {"from": a, "to": b, "type": rng.choice(["relates_to", "relates_to", "derives_from"]), "evidence": rng.choice(evidence[1:])}
            if rng.random() < 0.1:
                e.pop("evidence")
        elif pick < 0.40:
            a, b = rng.choice(recs + new_r), rng.choice(recs + new_r)
            e = {"from": a, "to": b, "type": "supersedes", "evidence": rng.choice(["old", "older", "newer", "x"])}
            if rng.random() < 0.08:
                e.pop("evidence")
        elif pick < 0.62:
            e = {"from": rng.choice(recs + new_r), "to": rng.choice(cons + decs + ["concept:ghost", "concept:theirs"]), "type": rng.choice(kinds)}
            if rng.random() < 0.6:
                e["evidence"] = rng.choice(evidence[1:])
        elif pick < 0.82:
            e = {"from": rng.choice(cons), "to": rng.choice(cons + decs), "type": rng.choice(kinds)}
            if rng.random() < 0.4:
                e["evidence"] = rng.choice(evidence[1:])
        elif pick < 0.90:
            e = {"from": rng.choice(decs), "to": rng.choice(cons + decs), "type": rng.choice(["about", "supersedes"]), "evidence": "d"}
        else:
            e = {"from": rng.choice(["concept:doc.s-a", "concept:doc.s-b"]), "to": rng.choice(["concept:doc.s-b", "concept:doc.s-a"]),
                 "type": "supersedes", "evidence": "doc"}
        if rng.random() < 0.2:
            e["confidence"] = rng.choice([0.4, 0.5, 0.9])
        if rng.random() < 0.05:
            e["created"] = "2026-01-02"
        if rng.random() < 0.04:
            e["props"] = {"k": 1}
        edges.append(e)
        if rng.random() < 0.1:
            edges.append(dict(e, **({"evidence": "again"} if rng.random() < 0.5 else {})))
        if rng.random() < 0.1 and e["type"] in kinds:
            edges.append({**e, "from": e["to"], "to": e["from"]})
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


def stored_theirs() -> dict:
    return {"owner": OTHER, "nodes": [{"id": "record:theirs", "type": "record", "title": "TR"},
                                      {"id": "concept:theirs", "type": "concept", "title": "TC"}], "edges": []}


def _erase_some(store):
    done = [graph_edit.delete_edge("record:s3", "relates_to", "record:s4", owner=OWNER, store=store),
            graph_edit.delete_edge("record:s7", "attaches_to", "concept:s0", owner=OWNER, store=store)]
    return done


@pytest.mark.parametrize("seed", seeds(8))
@pytest.mark.parametrize("stamp_edges", [True, False])
@pytest.mark.parametrize("clock", ["frozen", "moving"])
def test_matched_nodes_and_links_between_stored_nodes_match_one_at_a_time(mode, seed, stamp_edges, clock, tmp_path, monkeypatch):
    final = _go(tmp_path, monkeypatch, stored_fragment(seed), stamp_edges=stamp_edges, clock=clock, authored=seed % 2 == 1,
                before=[stored_prior(), stored_theirs()])
    assert any(e[0] == "SUPERSEDES" for e in final["edges"]) and final["identifiers"]


@pytest.mark.slow


def test_the_matched_fuzz_takes_each_new_branch(mode, tmp_path, monkeypatch):
    from api import fragment_bulk
    seen = {"hit": 0, "hit_changed": 0, "hit_same": 0, "miss": 0, "mirror": 0, "attach": 0, "supersedes": 0,
            "synced": 0, "matched_nodes": 0, "prefetched": 0}
    real_take, real_sync, real_add_node, real_pf = (fragment_bulk.BulkWrites.take, fragment_bulk.BulkWrites.sync_entries,
                                                    fragment_bulk.BulkWrites.add_node, fragment_bulk.BulkWrites.prefetch)

    def take(self, name, ks, kd, *, symmetric):
        out = real_take(self, name, ks, kd, symmetric=symmetric)
        if out is fragment_bulk.MISS:
            seen["miss"] += 1
            seen["mirror"] += (name, ks, kd) in self.mirrored
        else:
            seen["hit"] += 1
            seen["hit_changed" if out is None else "hit_same"] += 1
            seen["attach"] += name.startswith("ATTACHES_TO")
            seen["supersedes"] += name == "SUPERSEDES"
        return out

    def sync(self, *a, **k):
        seen["synced"] += 1
        return real_sync(self, *a, **k)

    def add_node(self, label, pk, key, cols, values, current=None):
        seen["matched_nodes"] += current is not None
        return real_add_node(self, label, pk, key, cols, values, current)

    def prefetch(self, probes):
        seen["prefetched"] += len(probes)
        return real_pf(self, probes)
    for name, fn in (("take", take), ("sync_entries", sync), ("add_node", add_node), ("prefetch", prefetch)):
        monkeypatch.setattr(fragment_bulk.BulkWrites, name, fn)
    for seed in range(4):
        (tmp_path / str(seed)).mkdir()
        _go(tmp_path / str(seed), monkeypatch, stored_fragment(seed), stamp_edges=True, clock="frozen",
            before=[stored_prior(), stored_theirs()])
    print("matched fuzz:", seen)
    assert seen["hit_same"] > 20 and seen["hit_changed"] > 20 and seen["miss"] > 10 and seen["mirror"] > 0
    assert seen["attach"] > 10 and seen["supersedes"] > 10
    assert seen["synced"] > 30 and seen["matched_nodes"] > 30 and seen["prefetched"] > 100


def _reimport(n: int, *, bump: int = 0, links: int = 3) -> tuple[dict, dict]:
    old = {"owner": OWNER, "nodes": [{"id": f"record:old-{i}", "type": "record", "title": f"Old {i}"} for i in range(max(n, 20))]
           + [{"id": f"concept:c-{i}", "type": "concept", "title": f"C {i}"} for i in range(5)], "edges": []}
    rows = {"owner": OWNER, "nodes": [{"id": f"record:r-{i}", "type": "record", "title": f"Row {i}", "domain": "vinc/bulk/rows",
                                       "props": {"row": {"n": i + bump, "note": f"ticket BENCH-{i + 100 * bump} src/orders/v{bump}/h_{i}.py"}}}
                                      for i in range(n)], "edges": []}
    for i in range(n):
        rows["edges"] += [{"from": f"record:r-{i}", "to": f"record:r-{(i + 1) % n}", "type": "relates_to", "evidence": "next"},
                          {"from": f"record:r-{i}", "to": f"record:old-{(i * 3) % max(n, 20)}", "type": "supersedes", "evidence": "newer"},
                          {"from": f"record:r-{i}", "to": f"concept:c-{i % 5}", "type": "relates_to"}][:links]
    return old, rows


def test_statement_count_of_a_re_import_does_not_grow(mode, tmp_path, monkeypatch):
    from tests.core.test_fragment_bulk import _Counting
    counts = {}
    for n in (30, 300):
        store = _open(tmp_path, f"reimport-{n}")
        try:
            old, rows = _reimport(n)
            fragment.merge_fragment(old, store=store)
            fragment.merge_fragment(copy.deepcopy(rows), store=store)
            _o, changed = _reimport(n, bump=1)
            counted = _Counting(store)
            out = fragment.merge_fragment(changed, store=counted)
            assert out["merged"]["nodes"] == {"created": 0, "matched": n}
            assert out["merged"]["edges"]["created"] == len(changed["edges"])
            counts[n] = counted.statements
        finally:
            store.close()
    assert counts[300] <= counts[30] + 12
    assert counts[300] < 120


@pytest.mark.parametrize("bump", [0, 1])
@pytest.mark.parametrize("links", [3, 1])
def test_a_re_import_of_stored_rows_matches_one_at_a_time(mode, bump, links, tmp_path, monkeypatch):
    old, rows = _reimport(40, links=links)
    _o, again = _reimport(40, bump=bump, links=links)
    final = _go(tmp_path, monkeypatch, again, stamp_edges=True, clock="moving", authored=True, before=[old, rows])
    assert sum(1 for e in final["edges"] if e[0] == "SUPERSEDES") >= 40 * (links > 1) and final["identifiers"]


def test_a_re_import_without_an_owner_matches(mode, tmp_path, monkeypatch):
    old, rows = _reimport(25)
    _o, again = _reimport(25, bump=1)
    for frag in (old, rows, again):
        frag.pop("owner")
    batched, single = _open(tmp_path, "batched"), _open(tmp_path, "single")
    try:
        for step in (old, rows):
            for st in (batched, single):
                _write(st, step, monkeypatch, batch=False)
        assert _write(batched, again, monkeypatch, batch=True) == _write(single, again, monkeypatch, batch=False)
        assert dump2(batched) == dump2(single)
    finally:
        batched.close(); single.close()


def test_links_between_stored_nodes_sent_alone_are_bulked(mode, tmp_path, monkeypatch):
    from tests.core.test_fragment_bulk import _Counting
    counts = {}
    for n in (20, 200):
        store = _open(tmp_path, f"alone-{n}")
        try:
            old, rows = _reimport(n)
            fragment.merge_fragment(old, store=store)
            fragment.merge_fragment(copy.deepcopy(rows), store=store)
            alone = {"owner": OWNER, "nodes": [], "edges": rows["edges"]}
            counted = _Counting(store)
            out = fragment.merge_fragment(alone, store=counted)
            assert out["merged"]["edges"]["created"] == len(rows["edges"])
            assert out["merged"]["edges"]["unchanged"] == 2 * n
            counts[n] = counted.statements
        finally:
            store.close()
    assert counts[200] <= counts[20] + 8
    assert counts[200] < 60


def test_a_link_from_a_new_node_to_a_stored_node_the_call_declares_is_bulked(mode, tmp_path, monkeypatch):
    from tests.core.test_fragment_bulk import _Counting
    counts = {}
    for n in (20, 200):
        store = _open(tmp_path, f"declared-{n}")
        try:
            fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": f"concept:d-{i}", "type": "concept", "title": f"D{i}"}
                                                              for i in range(n)], "edges": []}, store=store)
            frag = {"owner": OWNER,
                    "nodes": [{"id": f"concept:d-{i}", "type": "concept", "title": f"D{i} again"} for i in range(n)]
                    + [{"id": f"concept:n-{i}", "type": "concept", "title": f"N{i}"} for i in range(n)],
                    "edges": [{"from": f"concept:n-{i}", "to": f"concept:d-{i}", "type": "relates_to"} for i in range(n)]}
            counted = _Counting(store)
            out = fragment.merge_fragment(frag, store=counted)
            assert out["merged"]["nodes"] == {"created": n, "matched": n} and out["merged"]["edges"]["created"] == n
            counts[n] = counted.statements
        finally:
            store.close()
    assert counts[200] <= counts[20] + 8
    final = _compare_declared(tmp_path, monkeypatch)
    assert final["edges"]


def _compare_declared(tmp_path, monkeypatch):
    prior_step = {"owner": OWNER,
                  "nodes": [{"id": f"concept:d-{i}", "type": "concept", "title": f"D{i}",
                             "valid_from": "2026-01-01"} for i in range(6)],
                  "edges": []}
    frag = {"owner": OWNER,
            "nodes": [{"id": f"concept:d-{i}", "type": "concept", "title": f"D{i} again"} for i in range(6)]
            + [{"id": f"concept:n-{i}", "type": "concept", "title": f"N{i}"} for i in range(6)],
            "edges": [{"from": f"concept:n-{i}", "to": f"concept:d-{(i + 1) % 6}", "type": "relates_to", "evidence": "x"} for i in range(6)]
            + [{"from": f"concept:d-{i}", "to": f"concept:n-{i}", "type": "derives_from"} for i in range(6)]}
    return _go(tmp_path, monkeypatch, frag, stamp_edges=True, clock="moving", authored=True, before=[prior_step])


def test_stored_links_recreated_after_a_delete_drop_their_deletion_markers(mode, tmp_path, monkeypatch):
    old, rows = _reimport(8)
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            _write(st, old, monkeypatch, batch=False)
            _write(st, rows, monkeypatch, batch=False)
            assert graph_edit.delete_edge("record:r-1", "supersedes", "record:old-3", owner=OWNER, store=st).get("found")
            assert graph_edit.delete_edge("record:r-2", "relates_to", "record:r-3", owner=OWNER, store=st).get("found")
            assert dump(st)["tombstones"]
        assert _write(b, rows, monkeypatch, batch=True) == _write(s, rows, monkeypatch, batch=False)
        assert dump2(b) == dump2(s)
        assert dump(b)["tombstones"] == []
    finally:
        b.close(); s.close()


def test_stale_identifier_rows_of_a_matched_node_are_removed(mode, tmp_path, monkeypatch):
    frag = {"owner": OWNER, "nodes": [{"id": "record:i0", "type": "record", "title": "api/a.py:run ORD-001"},
                                      {"id": "record:i1", "type": "record", "title": "plain words only"},
                                      {"id": "record:i2", "type": "record", "title": "store/b.py:write ORD-002"}], "edges": []}
    again = {"owner": OWNER, "nodes": [{"id": "record:i0", "type": "record", "title": "api/a.py:run ORD-009"},
                                       {"id": "record:i1", "type": "record", "title": "now store/c.py:read"},
                                       {"id": "record:i2", "type": "record", "title": "store/b.py:write ORD-002"}], "edges": []}
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        for st in (b, s):
            _write(st, frag, monkeypatch, batch=False)
            st.run("MERGE (i:_IdentifierIndex {entry_id: $e}) SET i.owner_id = $o, i.term = 'ORD-777', i.kind = 'record', "
                   "i.target_id = 'record:i2', i.chunk_id = '', i.field = 'title', i.count = 1",
                   {"e": f"{OWNER}\trecord\trecord:i2\ttitle\tORD-777", "o": OWNER})
        writes = []
        real = b.run

        def spy(q, p=None, **kw):
            if "MERGE (i:_IdentifierIndex" in q:
                writes.append(len(p["rows"]))
            return real(q, p, **kw)
        b.run = spy
        _write(b, again, monkeypatch, batch=True)
        b.run = real
        _write(s, again, monkeypatch, batch=False)
        assert dump(b)["identifiers"] == dump(s)["identifiers"]
        assert not any("ORD-777" in r or "ORD-001" in r for r in dump(b)["identifiers"])
        assert sum(writes) < len([r for r in dump(b)["identifiers"] if '"kind": "record"' in r])
    finally:
        b.close(); s.close()

