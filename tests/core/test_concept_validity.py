from __future__ import annotations

from store import validity

import os

import pytest

from api import docstore, fragment, query, sync, temporal_read
from api.neighbors import neighbors
from store import pkns
from store.backend import open_store
from store.config import load_config
from vinc_rag import retrieval

OWNER = "user:planner"
HUB = "concept:plan-requirements"
FR03 = "concept:fr-03-export-csv"
FR04 = "concept:fr-04-share-link"


def _env(**values):
    previous = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    return previous


def _restore(previous):
    for k, v in previous.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _open(path):
    cfg = load_config({"data_dir": str(path)})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    return store


@pytest.fixture(params=["off", "on"])
def st(request, tmp_path):
    previous = _env(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                    MEMORY_EMBEDDING_MODEL="local-en")
    store = _open(tmp_path / "db")
    res = fragment.merge_fragment({"owner": OWNER, "nodes": [
        {"id": HUB, "type": "concept", "title": "Planner requirements", "domain": "plan"},
        {"id": FR03, "type": "concept", "title": "Export the planner board to CSV",
         "domain": "plan", "valid_from": "2026-09-01", "valid_until": "2026-10-20"},
        {"id": FR04, "type": "concept", "title": "Share the planner board by link",
         "domain": "plan", "valid_from": "2026-09-01"},
    ], "edges": [
        {"from": HUB, "to": FR03, "type": "relates_to"},
        {"from": HUB, "to": FR04, "type": "relates_to"},
    ]}, store=store)
    assert res["executed"], res
    try:
        yield store
    finally:
        store.close()
        _restore(previous)


def _ingest(store, nodes, edges=None):
    return fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges or []},
                                   store=store)


def _row(store, nid):
    rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $id RETURN " + validity.expr("c", "from", blank=True) + " AS vf, "
                     "" + validity.expr("c", "until", blank=True) + " AS vu, c.rev AS rev, c.sync_seq AS seq",
                     {"id": pkns.key(OWNER, nid)})
    assert rows, nid
    return rows[0]


def _hit_ids(res):
    return {h["id"] for h in res.get("node_hits") or []}


def test_ingest_stores_the_interval_with_the_record_format_contract(st):
    res = _ingest(st, [{"id": "concept:c1", "type": "concept", "title": "C", "domain": "plan",
                        "valid_from": "2026-01", "valid_until": "2026-08-29"}])
    assert not any("not persisted" in w for w in res.get("warnings") or []), res
    assert (_row(st, "concept:c1")["vf"], _row(st, "concept:c1")["vu"]) == ("2026-01", "2026-08-29")

    res = _ingest(st, [{"id": "concept:c1", "type": "concept", "valid_until": "next week"}])
    assert any("valid_until" in w and "YYYY" in w for w in res.get("warnings") or []), res
    assert _row(st, "concept:c1")["vu"] == "2026-08-29"

    _ingest(st, [{"id": "concept:c1", "type": "concept", "title": "C renamed"}])
    assert (_row(st, "concept:c1")["vf"], _row(st, "concept:c1")["vu"]) == ("2026-01", "2026-08-29")

    _ingest(st, [{"id": "concept:c1", "type": "concept", "valid_until": ""}])
    assert _row(st, "concept:c1")["vu"] == ""

    res = _ingest(st, [{"id": "concept:c1", "type": "concept", "valid_until": "2025"}])
    assert any("inverted" in w for w in res.get("warnings") or []), res


def test_retire_only_resend_lands_and_raises_rev_and_sync_seq(st):
    before = _row(st, FR04)
    res = _ingest(st, [{"id": FR04, "type": "concept", "valid_until": "2026-11-01"}])
    assert res["executed"], res
    after = _row(st, FR04)
    assert (after["vf"], after["vu"]) == ("2026-09-01", "2026-11-01")
    assert after["rev"] > before["rev"]
    assert after["seq"] > before["seq"]


def test_node_read_shows_a_retired_concept_as_historical(st):
    out = query.node(FR03, owner=OWNER, store=st)
    temporal = out["node"]["temporal"]
    assert temporal["valid_until"] == "2026-10-20"
    assert temporal["validity"] == "historical"
    assert temporal["interval_known"] is True
    ctx = query.node_context(owner=OWNER, node=FR03, store=st)
    assert ctx["valid_until"] == "2026-10-20"
    assert ctx["validity"] == "historical"


def test_search_hides_a_retired_concept_by_default_and_counts_it(st):
    for q in ("planner board", FR03):
        res = query.search(q, owner=OWNER, store=st, top_k=10)
        assert FR03 not in _hit_ids(res), (q, res.get("node_hits"))
        assert res.get("validity_filtered", 0) >= 1, (q, res)
        back = query.search(q, owner=OWNER, store=st, top_k=10, historical=True)
        assert FR03 in _hit_ids(back), (q, back.get("node_hits"))
    res = query.search("planner board", owner=OWNER, store=st, top_k=10)
    assert FR04 in _hit_ids(res)


def test_search_as_of_reads_the_concept_interval(st):
    held = query.search("planner board", owner=OWNER, store=st, top_k=10, as_of="2026-09")
    hits = {h["id"]: h for h in held.get("node_hits") or []}
    assert FR03 in hits, held.get("node_hits")
    assert hits[FR03]["temporal"]["holds_in_scope"] is True
    after = query.search("planner board", owner=OWNER, store=st, top_k=10, as_of="2026-11")
    assert FR03 not in _hit_ids(after)
    assert after.get("validity_filtered", 0) >= 1, after
    current = query.search("planner board", owner=OWNER, store=st, top_k=10, mode="current")
    assert FR03 not in _hit_ids(current)


def test_the_semantic_and_direct_arms_see_the_concept_interval(st):
    iv = retrieval._validity_for_ids(st, [FR03, FR04, HUB], owner=OWNER)
    assert iv[FR03] == ("2026-09-01", "2026-10-20")
    assert iv[FR04] == ("2026-09-01", "")
    assert HUB not in iv


@pytest.mark.parametrize("scope, historical, shown", [
    (None, False, False), (("2026-11-01", "2026-12-01"), False, False),
    (("2026-09-01", "2026-10-01"), False, True), (None, True, True)])
def test_the_graph_arm_filters_a_retired_concept(st, monkeypatch, scope, historical, shown):
    hit = {"id": FR03, "title": "Export the planner board to CSV", "kind": "concept",
           "matched_in": "graph", "hit_tokens": 0}
    monkeypatch.setattr(retrieval, "_graph_arm_search", lambda *a, **k: [dict(hit)])
    base = {"rows": [{"id": "doc#1"}]}
    vstats: dict = {}
    patch = retrieval._fuse_graph_arm(
        st, base, [], [], owner=OWNER, kinds=None, known_at=None, mode=None, _nk=10,
        _until=None, _vstats=vstats, _chunk_known_hidden=0, _sem_lead=None,
        _sem_decisive=None, historical=historical, _scope=scope, _vnote="hid")
    assert (FR03 in _hit_ids(patch)) is shown, patch
    assert patch.get("validity_filtered", 0) == (0 if shown else 1), patch
    again = retrieval._fuse_graph_arm(
        st, {**base, **patch}, [], [], owner=OWNER, kinds=None, known_at=None, mode=None,
        _nk=10, _until=None, _vstats=vstats, _chunk_known_hidden=0, _sem_lead=None,
        _sem_decisive=None, historical=historical, _scope=scope, _vnote="hid")
    assert again.get("validity_filtered", patch.get("validity_filtered", 0)) == \
        patch.get("validity_filtered", 0)


def test_brief_does_not_resolve_to_a_retired_concept_by_default(st):
    out = query.brief("export the planner board to CSV", owner=OWNER, store=st)
    assert (out.get("node") or {}).get("id") != FR03, out
    by_id = query.brief(f"what does {FR03} say", owner=OWNER, store=st)
    assert by_id["status"] == "resolved", by_id
    assert "this claim is historical" in by_id.get("validity_note", ""), by_id
    held = query.brief("export the planner board to CSV", owner=OWNER, store=st,
                       as_of="2026-09")
    assert held["status"] == "resolved", held
    assert held["node"]["id"] == FR03


def test_graph_neighbors_and_path_drop_a_retired_concept_after_its_date(st):
    res = query.graph(owner=OWNER, seed=HUB, depth=1, store=st)
    assert FR03 in {n["id"] for n in res["nodes"]}
    got = temporal_read.apply("graph", res, store=st, owner=OWNER, seed=HUB, as_of="2026-11")
    alive = {n["id"] for n in got["nodes"]}
    assert HUB in alive and FR04 in alive and FR03 not in alive
    assert got["validity_filtered"] >= 1
    held = temporal_read.apply("graph", query.graph(owner=OWNER, seed=HUB, depth=1, store=st),
                               store=st, owner=OWNER, seed=HUB, as_of="2026-09")
    assert FR03 in {n["id"] for n in held["nodes"]}

    seeded = temporal_read.apply("graph", query.graph(owner=OWNER, seed=FR03, depth=1, store=st),
                                 store=st, owner=OWNER, seed=FR03, as_of="2026-11")
    assert FR03 in {n["id"] for n in seeded["nodes"]}

    nb = neighbors(HUB, owner=OWNER, store=st)
    assert FR03 in {n["id"] for n in nb["neighbors"]}
    nb = temporal_read.apply("neighbors", nb, store=st, owner=OWNER, seed=HUB, as_of="2026-11")
    assert FR03 not in {n["id"] for n in nb["neighbors"]}
    assert nb["validity_filtered"] == 1

    paths = {"executed": True, "found": True, "count": 1, "paths": [{"ids": [HUB, FR03]}]}
    out = temporal_read.apply("path", paths, store=st, owner=OWNER, seed=HUB, as_of="2026-11")
    assert out["paths"] == [] and out["validity_filtered"] == 1


def test_sync_carries_the_interval_and_an_older_bundle_keeps_it(st, tmp_path):
    bundle = sync.export_delta(owner=OWNER, since=0, domains=["plan"], store=st)
    wire = {n["id"]: n for n in bundle["nodes"]}
    assert (wire[FR03]["valid_from"], wire[FR03]["valid_until"]) == ("2026-09-01", "2026-10-20")

    hub = _open(tmp_path / "hub")
    try:
        assert sync.apply_delta(owner=OWNER, bundle=bundle, store=hub)["executed"]
        assert (_row(hub, FR03)["vf"], _row(hub, FR03)["vu"]) == ("2026-09-01", "2026-10-20")

        old = {**bundle, "nodes": []}
        for n in bundle["nodes"]:
            n = {k: v for k, v in n.items() if k not in ("valid_from", "valid_until")}
            if n["id"] == FR03:
                n.update(title="Export the planner board to CSV files",
                         _rev=int(n.get("_rev") or 0) + 5)
            old["nodes"].append(n)
        res = sync.apply_delta(owner=OWNER, bundle=old, store=hub)
        assert res["executed"], res
        row = _row(hub, FR03)
        assert (row["vf"], row["vu"]) == ("2026-09-01", "2026-10-20"), res

        blank = {**bundle, "nodes": [{**n, "valid_from": "", "valid_until": "",
                                      "_rev": int(n.get("_rev") or 0) + 9}
                                     for n in bundle["nodes"] if n["id"] == FR03]}
        fresh = _open(tmp_path / "fresh")
        try:
            fragment.merge_fragment({"owner": OWNER, "nodes": [
                {"id": FR03, "type": "concept", "title": "Export the planner board to CSV",
                 "domain": "plan", "valid_until": "2026-10-20"}]}, store=fresh)
            assert sync.apply_delta(owner=OWNER, bundle=blank, store=fresh)["executed"]
            assert _row(fresh, FR03)["vu"] == "2026-10-20"
        finally:
            fresh.close()
    finally:
        hub.close()


def test_a_document_mirror_keeps_its_document_interval(st):
    docstore.put_doc(st, owner=OWNER, text="# Plan v1\n\nThe first plan.\n", doc_id="plan.v1",
                     title="Plan v1", valid_from="2026-08-01", valid_until="2026-10-01")
    mirror = "concept:doc.plan.v1"
    res = _ingest(st, [{"id": mirror, "type": "concept", "valid_until": "2027-01-01"}])
    assert any("document mirror" in w and "valid_until" in w
               for w in res.get("warnings") or []), res
    assert not _row(st, mirror)["vu"]
    ctx = query.node_context(owner=OWNER, node=mirror, store=st)
    assert ctx["valid_until"] == "2026-10-01"
    assert retrieval._validity_for_ids(st, [mirror], owner=OWNER)[mirror] == \
        ("2026-08-01", "2026-10-01")


def test_plain_concept_supersedes_stays_refused_and_mirrors_get_no_interval_warning(st):
    res = _ingest(st, [{"id": "concept:fr-05-export-xlsx", "type": "concept",
                        "title": "Export the planner board to XLSX", "domain": "plan",
                        "valid_from": "2026-11-01"}],
                  [{"from": "concept:fr-05-export-xlsx", "to": FR03, "type": "supersedes",
                    "evidence": "PRD v2"}])
    assert res["merged"]["edges"]["created"] == 0, res
    assert any("supersedes expects" in w for w in res.get("warnings") or []), res
    for doc_id in ("plan.v1", "plan.v2"):
        docstore.put_doc(st, owner=OWNER, text=f"# {doc_id}\n\nPlan text.\n", doc_id=doc_id,
                         title=doc_id)
    res = _ingest(st, [{"id": "concept:doc.plan.v2", "type": "concept", "title": "plan.v2"},
                       {"id": "concept:doc.plan.v1", "type": "concept", "title": "plan.v1"}],
                  [{"from": "concept:doc.plan.v2", "to": "concept:doc.plan.v1",
                            "type": "supersedes", "evidence": "v2 replaces v1"}])
    assert res["merged"]["edges"]["created"] == 1, res
    assert not any("valid_until" in w for w in res.get("warnings") or []), res
