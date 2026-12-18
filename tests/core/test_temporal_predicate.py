from __future__ import annotations

import datetime as _dt
import os
import random

import pytest

from api import fragment, query, temporal_read
from api.server import _as_of_scope
from store import path_index, querybase, temporal_predicate, validity
from store.backend import open_store
from store.config import load_config

OWNER = "user:temporal-predicate"
HUB = "concept:predicate-hub"


@pytest.fixture(scope="module", params=["off", "on"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("tp") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    try:
        yield store
    finally:
        store.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _date(rng):
    day = _dt.date(2025, 1, 1) + _dt.timedelta(days=rng.randrange(800))
    return ("", day.isoformat()[:4], day.isoformat()[:7], day.isoformat())[rng.randrange(4)]


def _odd(rng):
    day = (_dt.date(2025, 1, 1) + _dt.timedelta(days=rng.randrange(800))).isoformat()
    return (day + f"T{rng.randrange(24):02d}:30:00Z", day + "T23:00:00-05:00", day[:5] + "02-30",
            "next week", "2026-1-1", "", day, day[:7])[rng.randrange(8)]


def _node(kind, nid, vf, vu):
    interval = {**({"valid_from": vf} if vf else {}), **({"valid_until": vu} if vu else {})}
    base = {"id": nid, "type": kind, "title": nid, "created": "2025-01-01"}
    return {**base, "props": interval} if kind == "decision" else {**base, **interval}


def test_where_is_empty_without_a_scope_or_for_undated_labels():
    assert temporal_predicate.where("n", "Record", None) == ""
    assert temporal_predicate.where("n", "Bridge", ("2026-01-01", "2027-01-01")) == ""
    assert "n.date" in temporal_predicate.where("n", "Episode", ("2026-01-01", "2027-01-01"))
    assert "valid_until_date > date($scope_start)" in temporal_predicate.where(
        "n", "Decision", ("2026-01-01", "2027-01-01"))
    assert temporal_predicate.params(None) == {"scope_start": "0001-01-01",
                                               "scope_end": "9999-12-31"}


def test_the_statement_predicate_matches_holds_during(st):
    rng = random.Random(1421)
    cases, nodes = {}, []
    for i in range(90):
        kind = ("record", "concept", "decision")[i % 3]
        vf, vu = _date(rng), _date(rng)
        if i % 9 == 0:
            vu = vf
        nid = f"{kind}:tp-{i}"
        nodes.append(_node(kind, nid, vf, vu))
        cases[nid] = (vf, vu)
    fragment.merge_fragment({"owner": OWNER, "nodes": nodes}, store=st)
    labels = {"record": ("Record", "record_id"), "concept": ("Concept", "concept_id"),
              "decision": ("Decision", "decision_id")}
    for i in range(60):
        kind = ("record", "concept", "decision")[i % 3]
        vf, vu = _odd(rng), _odd(rng)
        nid = f"{kind}:tp-odd-{i}"
        fragment.merge_fragment({"owner": OWNER, "nodes": [_node(kind, nid, "", "")]}, store=st)
        label, pk = labels[kind]
        st.run(f"MATCH (n:{label}) WHERE n.title = $t SET " + validity.set_clause("n"),
               {"t": nid, **validity.params(vf, vu)})
        cases[nid] = (vf, vu)
    scopes = [querybase.time_scope(v) for v in ("2025", "2025-06", "2026-02-28", "2026")]
    scopes += [querybase.time_scope(_date(rng) or "2026") for _ in range(16)]
    for scope in scopes:
        got = temporal_read.query_verdicts(st, list(cases), owner=OWNER, as_of_scope=scope)
        for nid, (vf, vu) in cases.items():
            want = querybase.holds_during(querybase.interval_value(vf, stamps=True),
                                          querybase.interval_value(vu, stamps=True), scope)
            assert got[nid]["holds"] is want, (nid, vf, vu, scope)


def test_a_neighbors_page_under_as_of_is_full(st):
    nodes = [{"id": HUB, "type": "concept", "title": "hub", "created": "2025-01-01"}]
    edges = []
    for i in range(12):
        retired = i % 2 == 0
        nid = f"record:page-{i:02d}"
        nodes.append({"id": nid, "type": "record", "title": nid, "created": "2025-01-01",
                      "valid_from": "2025-01-01",
                      **({"valid_until": "2025-06-01"} if retired else {})})
        edges.append({"from": nid, "to": HUB, "type": "derives_from", "evidence": "page"})
    nodes += [{"id": "episode:page-late", "type": "episode", "title": "late", "date": "2027-02"},
              {"id": "episode:page-early", "type": "episode", "title": "early", "date": "2025"}]
    edges += [{"from": e, "to": HUB, "type": "about", "evidence": "page"}
              for e in ("episode:page-late", "episode:page-early")]
    fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=st)
    assert path_index.enabled(st)
    scope = _as_of_scope({"as_of": "2026"}, st)
    assert scope == ("2026-01-01", "2027-01-01")
    res = query.neighbors(HUB, owner=OWNER, limit=5, store=st, as_of_scope=scope)
    got = [n["id"] for n in res["neighbors"]]
    assert len(got) == 5
    assert got[0] == "episode:page-early"
    assert all(int(i.rsplit("-", 1)[1]) % 2 == 1 for i in got[1:])
    wide = query.neighbors(HUB, owner=OWNER, limit=50, store=st, as_of_scope=scope)
    assert "episode:page-late" not in {n["id"] for n in wide["neighbors"]}
    assert len(wide["neighbors"]) == 7
    timed = temporal_read.apply("neighbors", res, store=st, owner=OWNER, as_of="2026", seed=HUB)
    assert len(timed["neighbors"]) == 5
    plain = query.neighbors(HUB, owner=OWNER, limit=50, store=st)
    assert len(plain["neighbors"]) == 14
