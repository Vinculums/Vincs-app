# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import itertools
import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment, graph_edit, revstamp  # noqa: E402
from store import write_batch  # noqa: E402
from store.backend import open_store  # noqa: E402
from store.config import app_store_config  # noqa: E402
from tests._slow import seeds

OWNER = "user:bulk"
OTHER = "user:other"
CLOCK = 1_800_000_000_000
LABELS = (("Concept", "concept_id"), ("Record", "record_id"), ("Decision", "decision_id"),
          ("Episode", "episode_id"), ("Bridge", "bridge_id"))
KINDS = ("concept", "record", "decision", "episode")
EDGE_TYPES = ("relates_to", "derives_from", "prerequisite_of", "inherits_from", "about", "supersedes",
              "connects_via", "mentions")


def _open(tmp_path, name: str):
    store = open_store(app_store_config(str(tmp_path / name)))
    if store is None:
        pytest.skip("embedded driver (ladybug) is not installed")
    store.migrate(dim=768)
    return store


@pytest.fixture(params=["plain", "namespaced"])
def mode(request, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if request.param == "namespaced" else "off")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    monkeypatch.setattr(revstamp, "_wall_ms", lambda: CLOCK)
    monkeypatch.setattr(fragment, "_REPO_CACHE", {})
    return request.param


def _clean(row: dict) -> dict:
    return {k: v for k, v in row.items() if not k.startswith("_")}


def dump(store) -> dict:
    out: dict = {"nodes": {}, "edges": [], "meta": {}, "identifiers": []}
    for label, pk in LABELS:
        for r in store.run(f"MATCH (n:{label}) RETURN n") or []:
            out["nodes"][f"{label}:{r['n'][pk]}"] = _clean(r["n"])
    edges = []
    from store.backend import rel_type
    rt = rel_type(store, "r")
    for r in store.run(f"MATCH (a)-[r]->(b) WHERE {rt} <> 'IN_DOMAIN' AND {rt} <> 'PARENT_OF' "
                       f"RETURN labels(a) AS al, a AS a, {rt} AS t, r AS r, labels(b) AS bl, b AS b") or []:
        ends = []
        for node in (r["a"], r["b"]):
            ends.append(next((str(node[pk]) for _l, pk in LABELS if node.get(pk) is not None), "?"))
        edges.append([r["t"], ends, _clean(r["r"])])
    out["edges"] = sorted(edges, key=lambda e: json.dumps(e, sort_keys=True, default=str))
    out["domains"] = sorted(
        [r["n"], r["d"]] for r in store.run(
            "MATCH (n)-[:IN_DOMAIN]->(d:Domain) RETURN coalesce(n.concept_id, n.record_id, "
            "n.decision_id, n.episode_id) AS n, d.name AS d") or [])
    for r in store.run("MATCH (m:_SyncMeta) RETURN m.key AS k, m.value AS v") or []:
        out["meta"][r["k"]] = r["v"]
    out["tombstones"] = sorted(r["k"] for r in store.run("MATCH (t:_EdgeTombstone) RETURN t.ekey AS k") or [])
    out["identifiers"] = sorted(
        json.dumps(_clean(r["i"]), sort_keys=True, default=str)
        for r in store.run("MATCH (i:_IdentifierIndex) RETURN i") or [])
    return out


def _title(rng: random.Random, i: int) -> str:
    return rng.choice([f"Bench title {i}", f"api/fragment.py:merge_{i}", f"color.alert.{i}", f"Note {i}"])


def random_fragment(seed: int, *, size: int, existing: list[str], owner: str | None = OWNER) -> dict:
    rng = random.Random(seed)
    nodes: list[dict] = []
    by_kind: dict[str, list[str]] = {k: [] for k in KINDS}
    for i in range(size):
        kind = rng.choices(KINDS, weights=(60, 20, 10, 10))[0]
        nid = f"{kind}:r{seed}-{i}"
        if rng.random() < 0.06 and by_kind[kind]:
            nid = rng.choice(by_kind[kind])
        node = {"id": nid, "type": kind, "title": _title(rng, i), "domain": f"vinc/bulk/d{rng.randrange(5)}"}
        if rng.random() < 0.4:
            node["props"] = {"row": {"n": i, "note": f"row {i}"}}
        if rng.random() < 0.15:
            node["tags"] = [f"t{rng.randrange(4)}" for _ in range(rng.randrange(3))]
        if rng.random() < 0.05:
            node["props"] = {"subject_path": f"repo:path/{i}.py", "measured_at": "2026-01"}
        if rng.random() < 0.03:
            node["title"] = "x" * 20_000
        nodes.append(node)
        by_kind[kind].append(nid)
    everything = [i for ids in by_kind.values() for i in ids] + list(existing) + [f"concept:ghost-{seed}"]
    concepts = by_kind["concept"] + [i for i in existing if i.startswith("concept:")]

    def pick(kind: str) -> str:
        pool = by_kind[kind] if kind != "concept" else concepts
        return rng.choice(pool) if pool and rng.random() < 0.9 else rng.choice(everything)

    edges = []
    for _ in range(int(size * 1.2)):
        etype = rng.choices(EDGE_TYPES, weights=(45, 15, 10, 5, 10, 5, 5, 5))[0]
        if etype == "about":
            a, b = pick(rng.choice(("decision", "episode"))), pick("concept")
        elif etype == "supersedes":
            kind = rng.choice(("record", "decision"))
            a, b = pick(kind), pick(kind)
        elif etype in ("connects_via", "mentions"):
            a, b = rng.choice(everything), rng.choice(everything)
        else:
            a, b = pick("concept"), pick("concept")
        if rng.random() < 0.04:
            b = a
        edge = {"from": a, "to": b, "type": etype}
        if rng.random() < 0.4 or etype == "supersedes":
            edge["evidence"] = f"because {rng.randrange(3)}"
        if rng.random() < 0.2:
            edge["confidence"] = rng.choice([0.5, 0.9, "high"])
        if rng.random() < 0.05:
            edge["created"] = "2026-01-02"
        if rng.random() < 0.05:
            edge["props"] = {"k": 1}
        edges.append(edge)
        if rng.random() < 0.1:
            edges.append(dict(edge))
        if rng.random() < 0.08:
            edges.append({**edge, "from": b, "to": a, **({"evidence": "rev"} if rng.random() < 0.5 else {})})
    fragment_in = {"nodes": nodes, "edges": edges}
    if owner is not None:
        fragment_in["owner"] = owner
    return fragment_in


def _write(store, frag: dict, monkeypatch, *, batch: bool, **kw):
    if batch:
        monkeypatch.delenv("VINC_FRAGMENT_BATCH", raising=False)
    else:
        monkeypatch.setenv("VINC_FRAGMENT_BATCH", "off")
    ends: list = []
    result = fragment.merge_fragment(copy.deepcopy(frag), store=store, edge_ends=ends, **kw)
    return json.loads(json.dumps(result, sort_keys=True, default=str)), ends


def _compare(tmp_path, monkeypatch, steps, **kw):
    batched, single = _open(tmp_path, "batched"), _open(tmp_path, "single")
    try:
        for frag in steps:
            a = _write(batched, frag, monkeypatch, batch=True, **kw)
            b = _write(single, frag, monkeypatch, batch=False, **kw)
            assert a == b
            assert dump(batched) == dump(single)
        return dump(batched)
    finally:
        batched.close()
        single.close()


@pytest.mark.parametrize("seed", seeds(8))
@pytest.mark.parametrize("authored", [False, True], ids=["plain-write", "authored"])
def test_random_fragments_match_one_statement_at_a_time(mode, seed, authored, tmp_path, monkeypatch):
    first = random_fragment(seed, size=60, existing=[])
    kept = [n["id"] for n in first["nodes"]][:25]
    second = random_fragment(seed + 100, size=60, existing=kept)
    second["nodes"] += [dict(n, title="renamed " + n["title"][:20]) for n in first["nodes"][:12]]
    final = _compare(tmp_path, monkeypatch, [first, second], authored=authored)
    assert final["nodes"] and final["edges"]


@pytest.mark.parametrize("stamp_edges", [True, False])
def test_edge_ends_and_stamps_match(mode, stamp_edges, tmp_path, monkeypatch):
    frag = random_fragment(41, size=80, existing=[])
    _compare(tmp_path, monkeypatch, [frag], stamp_edges=stamp_edges)


def test_fragment_without_an_owner_matches(mode, tmp_path, monkeypatch):
    frag = random_fragment(7, size=50, existing=[], owner=None)
    _compare(tmp_path, monkeypatch, [frag])


def test_edges_between_nodes_of_another_owner_match(mode, tmp_path, monkeypatch):
    theirs = {"owner": OTHER, "nodes": [{"id": f"concept:theirs-{i}", "type": "concept", "title": f"T{i}"}
                                        for i in range(6)], "edges": []}
    mine = random_fragment(3, size=40, existing=[f"concept:theirs-{i}" for i in range(6)])
    _compare(tmp_path, monkeypatch, [theirs, mine])


def test_reverse_edge_after_a_flush_is_still_a_duplicate(mode, tmp_path, monkeypatch):
    frag = {"owner": OWNER,
            "nodes": [{"id": f"concept:rv-{i}", "type": "concept", "title": f"R{i}"} for i in range(4)],
            "edges": [{"from": "concept:rv-0", "to": "concept:rv-1", "type": "relates_to"},
                      {"from": "concept:rv-2", "to": "concept:rv-3", "type": "relates_to"},
                      {"from": "concept:rv-2", "to": "concept:rv-3", "type": "relates_to", "evidence": "again"},
                      {"from": "concept:rv-1", "to": "concept:rv-0", "type": "relates_to"},
                      {"from": "concept:rv-3", "to": "concept:rv-2", "type": "relates_to", "evidence": "back"}]}
    final = _compare(tmp_path, monkeypatch, [frag])
    assert sum(1 for e in final["edges"] if e[0] == "RELATED_TO") == 2


def test_a_recreated_edge_drops_its_deletion_marker(mode, tmp_path, monkeypatch):
    frag = {"owner": OWNER,
            "nodes": [{"id": f"concept:tb-{i}", "type": "concept", "title": f"T{i}"} for i in range(3)],
            "edges": [{"from": "concept:tb-0", "to": "concept:tb-1", "type": "relates_to"},
                      {"from": "concept:tb-1", "to": "concept:tb-2", "type": "derives_from"}]}

    def erase(store):
        gone = [graph_edit.delete_edge("concept:tb-0", "relates_to", "concept:tb-1", owner=OWNER, store=store),
                graph_edit.delete_edge("concept:tb-1", "derives_from", "concept:tb-2", owner=OWNER, store=store)]
        gone += [graph_edit.delete_node(f"concept:tb-{i}", owner=OWNER, store=store) for i in range(3)]
        return [bool(g.get("found")) for g in gone]

    batched, single = _open(tmp_path, "batched"), _open(tmp_path, "single")
    try:
        for store in (batched, single):
            fragment.merge_fragment(copy.deepcopy(frag), store=store)
            assert erase(store) == [True] * 5
            assert dump(store)["tombstones"]
        assert _write(batched, frag, monkeypatch, batch=True) == _write(single, frag, monkeypatch, batch=False)
        assert dump(batched) == dump(single)
        assert dump(batched)["tombstones"] == []
    finally:
        batched.close()
        single.close()


def test_the_random_fragments_reach_the_bulk_path(mode, tmp_path, monkeypatch):
    from api import fragment_bulk
    seen = {"nodes": 0, "edges": 0, "flushes": 0}
    for name, key in (("add_node", "nodes"), ("add", "edges"), ("flush", "flushes")):
        real = getattr(fragment_bulk.BulkWrites, name)

        def wrap(self, *a, _real=real, _key=key, **k):
            seen[_key] += 1
            return _real(self, *a, **k)
        monkeypatch.setattr(fragment_bulk.BulkWrites, name, wrap)
    _compare(tmp_path, monkeypatch, [random_fragment(0, size=60, existing=[])])
    assert seen["nodes"] > 20 and seen["edges"] > 10 and seen["flushes"] > 2


class _Counting:
    def __init__(self, store):
        self._store = store
        self.statements = 0

    def run(self, query, params=None, **kw):
        self.statements += 1
        return self._store.run(query, params, **kw)

    def __getattr__(self, name):
        return getattr(self._store, name)


def _linked(n: int) -> dict:
    nodes = [{"id": f"concept:c-{i}", "type": "concept", "title": f"C{i}", "domain": "vinc/bulk/a"}
             for i in range(n)]
    edges = [{"from": f"concept:c-{i}", "to": f"concept:c-{(i * 7 + 1) % n}", "type": "relates_to"}
             for i in range(n) if (i * 7 + 1) % n != i]
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


def test_statement_count_does_not_grow_with_the_fragment(mode, tmp_path, monkeypatch):
    counts = {}
    for n in (30, 300):
        store = _open(tmp_path, f"count-{n}")
        try:
            counted = _Counting(store)
            result = fragment.merge_fragment(_linked(n), store=counted)
            assert result["merged"]["nodes"]["created"] == n
            counts[n] = counted.statements
        finally:
            store.close()
    assert counts[300] <= counts[30] + 4
    assert counts[300] < 60


def test_a_failing_bulk_statement_falls_back_to_one_statement_at_a_time(mode, tmp_path, monkeypatch, capsys):
    store = _open(tmp_path, "flaky")
    real = store.run
    failed = []

    def flaky(query, params=None, **kw):
        batch = write_batch.current(store)
        if batch is not None and not failed and query.startswith("UNWIND $rows AS row MATCH (a:Concept"):
            failed.append(query)
            exc = RuntimeError("Binder exception: simulated")
            batch.fail(exc)
            raise exc
        return real(query, params, **kw)

    store.run = flaky
    try:
        out = fragment.merge_fragment(_linked(40), store=store)
        assert failed
        assert out["merged"]["nodes"] == {"created": 40, "matched": 0}
        assert out["merged"]["edges"]["created"] > 30
        assert "fell back to one statement at a time" in capsys.readouterr().err
    finally:
        store.run = real
        store.close()


def test_a_deleted_node_leaves_no_identifier_rows(mode, tmp_path, monkeypatch):
    store = _open(tmp_path, "idents")
    try:
        frag = {"owner": OWNER, "nodes": [{"id": "concept:ident-a", "type": "concept",
                                           "title": "api/fragment.py:merge_fragment color.alert.600"},
                                          {"id": "concept:ident-b", "type": "concept",
                                           "title": "store/identifiers.py:write_entries"}], "edges": []}
        fragment.merge_fragment(copy.deepcopy(frag), store=store)
        rows = lambda t: store.run("MATCH (i:_IdentifierIndex) WHERE i.target_id = $t RETURN count(i) AS c",
                                   {"t": t})[0]["c"]
        assert rows("concept:ident-a") and rows("concept:ident-b")
        done = graph_edit.delete_node("concept:ident-a", owner=OWNER, store=store)
        assert done["found"]
        assert rows("concept:ident-a") == 0
        fragment.merge_fragment(copy.deepcopy(frag), store=store)
        fresh = _open(tmp_path, "idents-fresh")
        try:
            fragment.merge_fragment(copy.deepcopy(frag), store=fresh)
            assert dump(store)["identifiers"] == dump(fresh)["identifiers"]
        finally:
            fresh.close()
    finally:
        store.close()


@pytest.mark.parametrize("case", ["supersedes", "connects", "attaches", "returns_to"])
def test_each_edge_route_can_be_the_first_edge_after_only_deferred_nodes(mode, case, tmp_path, monkeypatch):
    if case == "supersedes":
        frag = {"owner": OWNER, "nodes": [{"id": "record:s0", "type": "record", "title": "S0"},
                                          {"id": "record:s1", "type": "record", "title": "S1"}],
                "edges": [{"from": "record:s1", "to": "record:s0", "type": "supersedes", "evidence": "newer"}]}
    elif case == "connects":
        frag = {"owner": OWNER, "nodes": [{"id": "bridge:b0", "type": "bridge", "title": "B0"},
                                          {"id": "concept:c0", "type": "concept", "title": "C0"}],
                "edges": [{"from": "bridge:b0", "to": "concept:c0", "type": "connects_via", "role": "r"}]}
    elif case == "attaches":
        frag = {"owner": OWNER, "nodes": [{"id": "record:a0", "type": "record", "title": "A0"},
                                          {"id": "concept:c0", "type": "concept", "title": "C0"}],
                "edges": [{"from": "record:a0", "to": "concept:c0", "type": "derives_from"}]}
    else:
        frag = {"owner": OWNER, "nodes": [{"id": "concept:agent-a", "type": "concept", "title": "Agent A"},
                                          {"id": "concept:agent-b", "type": "concept", "title": "Agent B"}],
                "edges": [{"from": "concept:agent-a", "to": "concept:agent-b", "type": "returns_to",
                           "evidence": "back"}]}
    final = _compare(tmp_path, monkeypatch, [frag])
    assert final["edges"]


def _fail_nodevec_delete(store, call):
    store._remnants.add("NodeVec")
    try:
        return call()
    finally:
        store._remnants.discard("NodeVec")


def _identifier_rows(store, target):
    return store.run("MATCH (i:_IdentifierIndex) WHERE i.target_id = $t RETURN count(i) AS c", {"t": target})[0]["c"]


def test_a_failing_delete_node_leaves_no_identifier_rows(mode, tmp_path, monkeypatch):
    stores = []
    try:
        for name in ("bulk", "single"):
            store = _open(tmp_path, name)
            stores.append(store)
            frag = {"owner": OWNER, "nodes": [{"id": "concept:gone", "type": "concept",
                                               "title": "OLDTERM-111 api/old.py:run"}], "edges": []}
            fragment.merge_fragment(copy.deepcopy(frag), store=store)
            assert _identifier_rows(store, "concept:gone")
            done = _fail_nodevec_delete(store, lambda: graph_edit.delete_node("concept:gone", owner=OWNER, store=store))
            assert done.get("error")
            assert store.run("MATCH (n:Concept) WHERE n.concept_id CONTAINS 'gone' RETURN count(n) AS c")[0]["c"] == 0
            assert _identifier_rows(store, "concept:gone") == 0
        again = {"owner": OWNER, "nodes": [{"id": "concept:gone", "type": "concept",
                                            "title": "NEWTITLE-222 api/new.py:run"}], "edges": []}
        _write(stores[0], again, monkeypatch, batch=True)
        _write(stores[1], again, monkeypatch, batch=False)
        assert dump(stores[0])["identifiers"] == dump(stores[1])["identifiers"]
        assert not any("OLDTERM" in row for row in dump(stores[0])["identifiers"])
    finally:
        for store in stores:
            store.close()


def test_a_failing_merge_nodes_leaves_no_identifier_rows(mode, tmp_path):
    store = _open(tmp_path, "merge")
    try:
        fragment.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "concept:keep", "type": "concept", "title": "Keep"},
            {"id": "concept:drop", "type": "concept", "title": "OLDTERM-111 api/old.py:run"}], "edges": []},
            store=store)
        assert _identifier_rows(store, "concept:drop")
        done = _fail_nodevec_delete(store, lambda: graph_edit.merge_nodes(
            "concept:keep", "concept:drop", owner=OWNER, store=store))
        assert done.get("error")
        assert store.run("MATCH (n:Concept) WHERE n.concept_id CONTAINS 'drop' RETURN count(n) AS c")[0]["c"] == 0
        assert _identifier_rows(store, "concept:drop") == 0
    finally:
        store.close()


def _links_to_existing(n_old: int, n_new: int, *, only_bulk: bool = False) -> tuple[dict, dict]:
    old = {"owner": OWNER,
           "nodes": [{"id": f"concept:old-{i}", "type": "concept", "title": f"Old {i}"} for i in range(n_old)]
                    + [{"id": f"record:old-{i}", "type": "record", "title": f"Old record {i}"} for i in range(n_old)]
                    + [{"id": f"decision:old-{i}", "type": "decision", "title": f"Old decision {i}"}
                       for i in range(3)],
           "edges": [{"from": "concept:old-0", "to": "concept:old-1", "type": "relates_to"},
                     {"from": "record:old-0", "to": "record:old-1", "type": "derives_from", "evidence": "e"}]}
    new = {"owner": OWNER,
           "nodes": [{"id": f"concept:new-{i}", "type": "concept", "title": f"New {i}", "domain": "vinc/links/a"}
                     for i in range(n_new)]
                    + [{"id": f"record:new-{i}", "type": "record", "title": f"New record {i}"} for i in range(n_new)]
                    + [{"id": "decision:new-0", "type": "decision", "title": "New decision"}],
           "edges": []}
    rng = random.Random(5)
    for i in range(n_new):
        j = rng.randrange(n_old)
        new["edges"] += [
            {"from": f"concept:new-{i}", "to": f"concept:old-{j}", "type": "relates_to"},
            {"from": f"concept:old-{j}", "to": f"concept:new-{(i + 1) % n_new}", "type": "derives_from",
             "evidence": "back", "confidence": 0.5},
            {"from": f"record:new-{i}", "to": f"record:old-{j}", "type": "relates_to", "evidence": "same batch"},
            {"from": f"record:new-{i}", "to": f"concept:old-{j}", "type": "relates_to"},
            {"from": f"concept:new-{i}", "to": f"concept:ghost-{i % 3}", "type": "relates_to"},
        ][:3 if only_bulk else 5]
    new["edges"] += [] if only_bulk else [{"from": "concept:old-0", "to": "concept:new-0", "type": "relates_to"},
                     {"from": "concept:new-0", "to": "concept:old-0", "type": "relates_to", "evidence": "dup"},
                     {"from": "decision:new-0", "to": "concept:old-1", "type": "about"},
                     {"from": "decision:new-0", "to": "decision:old-1", "type": "derives_from"},
                     {"from": "concept:new-1", "to": "decision:old-2", "type": "derives_from"},
                     {"from": "concept:new-2", "to": "concept:new-3", "type": "relates_to"}]
    return old, new


@pytest.mark.parametrize("stamp_edges", [True, False])
def test_links_from_new_nodes_to_existing_nodes_match(mode, stamp_edges, tmp_path, monkeypatch):
    from api import fragment_bulk
    added = {"edges": 0}
    real = fragment_bulk.BulkWrites.add

    def counting(self, *a, **k):
        added["edges"] += 1
        return real(self, *a, **k)
    monkeypatch.setattr(fragment_bulk.BulkWrites, "add", counting)
    old, new = _links_to_existing(12, 10)
    final = _compare(tmp_path, monkeypatch, [old, new], stamp_edges=stamp_edges)
    assert added["edges"] > 25
    assert any(e[1][1].startswith("concept:old-") for e in final["edges"])


def test_links_to_nodes_of_another_owner_match(mode, tmp_path, monkeypatch):
    theirs = {"owner": OTHER, "nodes": [{"id": f"concept:old-{i}", "type": "concept", "title": f"Theirs {i}"}
                                        for i in range(6)], "edges": []}
    old, new = _links_to_existing(6, 6)
    _compare(tmp_path, monkeypatch, [theirs, new])


def test_statement_count_with_links_to_existing_nodes_does_not_grow(mode, tmp_path, monkeypatch):
    counts = {}
    for n_old, n_new in ((30, 25), (300, 250)):
        store = _open(tmp_path, f"links-{n_new}")
        try:
            old, new = _links_to_existing(n_old, n_new, only_bulk=True)
            fragment.merge_fragment(old, store=store)
            counted = _Counting(store)
            fragment.merge_fragment(new, store=counted)
            counts[n_new] = counted.statements
        finally:
            store.close()
    assert counts[250] <= counts[25] + 12
    assert counts[250] < 80


def _mixed_fragment():
    nodes = [{"id": f"concept:n{i}", "type": "concept", "title": f"api/mod{i}.py:run_{i} color.alert.{i}", "domain": "vinc/p/a"} for i in range(6)]
    nodes += [{"id": "decision:d0", "type": "decision", "title": "D0", "domain": "vinc/p/a"},
              {"id": "record:r0", "type": "record", "title": "R0"},
              {"id": "record:r1", "type": "record", "title": "R1"},
              {"id": "concept:e1", "type": "concept", "title": "E1-updated"}]
    edges = [
        {"from": "concept:n0", "to": "concept:n1", "type": "relates_to"},
        {"from": "concept:n0", "to": "concept:old1", "type": "relates_to"},
        {"from": "concept:n0", "to": "concept:n2", "type": "derives_from", "evidence": "e", "confidence": 0.7},
        {"from": "concept:n1", "to": "concept:n0", "type": "relates_to", "evidence": "rev"},
        {"from": "decision:d0", "to": "concept:n0", "type": "about"},
        {"from": "decision:d0", "to": "concept:old1", "type": "about"},
        {"from": "concept:n0", "to": "concept:n0", "type": "prerequisite_of"},
        {"from": "concept:n2", "to": "concept:n0", "type": "prerequisite_of"},
        {"from": "record:r0", "to": "record:r1", "type": "supersedes", "evidence": "s"},
        {"from": "record:r0", "to": "concept:n0", "type": "relates_to"},
        {"from": "concept:n0", "to": "concept:n3", "type": "inherits_from"},
        {"from": "concept:n0", "to": "concept:n4", "type": "relates_to", "created": "2026-01-02"},
        {"from": "concept:n0", "to": "concept:n5", "type": "relates_to"},
    ]
    return {"owner": OWNER, "nodes": nodes, "edges": edges}


def _prior():
    return {"owner": OWNER, "nodes": [{"id": "concept:old1", "type": "concept", "title": "Old1"},
                                      {"id": "concept:e1", "type": "concept", "title": "E1"}], "edges": []}


@pytest.mark.parametrize("stamp_edges", [True, False])
@pytest.mark.parametrize("clock", ["frozen", "moving"])
def test_endpoint_stamps_across_bulk_and_one_at_a_time_edges(mode, stamp_edges, clock, tmp_path, monkeypatch):
    batched, single = _open(tmp_path, "batched"), _open(tmp_path, "single")
    try:
        for frag in (_prior(), _mixed_fragment()):
            res = []
            for st, flag in ((batched, True), (single, False)):
                if clock == "moving":
                    tick = itertools.count(1_800_000_000_000, 7)
                    monkeypatch.setattr(revstamp, "_wall_ms", lambda t=tick: next(t))
                res.append(_write(st, frag, monkeypatch, batch=flag, stamp_edges=stamp_edges, authored=True))
            assert res[0] == res[1]
            assert dump(batched) == dump(single)
        final = dump(batched)
    finally:
        batched.close(); single.close()
    n0 = final["nodes"]["Concept:concept:n0"]
    if stamp_edges:
        assert n0["rev"] >= 10, n0["rev"]
    else:
        assert n0["rev"] == 1


def test_stamp_values_are_the_last_handed_out_in_both_paths(mode, tmp_path, monkeypatch):
    tick = itertools.count(1_800_000_000_000, 3)
    monkeypatch.setattr(revstamp, "_wall_ms", lambda: next(tick))
    frag = {"owner": OWNER, "nodes": [{"id": f"concept:s{i}", "type": "concept", "title": f"S{i}"} for i in range(4)],
            "edges": [{"from": "concept:s0", "to": "concept:s1", "type": "relates_to"},
                      {"from": "concept:s0", "to": "concept:s2", "type": "relates_to"},
                      {"from": "concept:s3", "to": "concept:s0", "type": "derives_from"}]}
    b, s = _open(tmp_path, "b"), _open(tmp_path, "s")
    try:
        _write(b, frag, monkeypatch, batch=True)
        tick2 = itertools.count(1_800_000_000_000, 3)
        monkeypatch.setattr(revstamp, "_wall_ms", lambda: next(tick2))
        _write(s, frag, monkeypatch, batch=False)
        rb = {r["i"]: r for r in b.run("MATCH (n:Concept) RETURN n.concept_id AS i, n.rev AS rev, n.updated_at AS ua, n.sync_seq AS seq")}
        rs = {r["i"]: r for r in s.run("MATCH (n:Concept) RETURN n.concept_id AS i, n.rev AS rev, n.updated_at AS ua, n.sync_seq AS seq")}
        assert rb == rs
        assert [rs[k]["rev"] for k in sorted(rs)][0] >= 4
    finally:
        b.close(); s.close()
