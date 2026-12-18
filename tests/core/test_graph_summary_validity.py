from __future__ import annotations

import json
import os

import pytest

from api import fragment, query, server
from store import read_projection
from store.backend import open_store
from store.config import load_config

OWNER = "user:graph-validity"
HUB = "concept:graph-validity-hub"
INTERVAL = ("valid_from", "valid_until")


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("validity") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    nodes = [
        {"id": HUB, "type": "concept", "title": "Interval hub", "created": "2026-08-01"},
        {"id": "decision:closed", "type": "decision", "title": "Closed rule",
         "created": "2026-09-01", "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-20"}},
        {"id": "decision:current", "type": "decision", "title": "Current rule",
         "created": "2026-09-02", "props": {"valid_from": "2026-09-02"}},
        {"id": "decision:undated", "type": "decision", "title": "Undated rule", "created": "2026-09-03"},
        {"id": "record:retired", "type": "record", "title": "Retired claim", "created": "2026-09-04",
         "valid_from": "2026-09-04", "valid_until": "2026-10-07"},
        {"id": "record:undated", "type": "record", "title": "Undated claim", "created": "2026-09-05"},
        {"id": "concept:retired", "type": "concept", "title": "Retired concept",
         "valid_from": "2026-08-01", "valid_until": "2026-11-01"},
        {"id": "concept:plain", "type": "concept", "title": "Plain concept"},
        {"id": "episode:run", "type": "episode", "title": "A run", "date": "2026-10-07"},
    ]
    edges = [{"from": n["id"], "to": HUB, "type": "about" if n["type"] in ("decision", "episode")
              else "relates_to" if n["type"] == "concept" else "derives_from", "evidence": "about it"}
             for n in nodes[1:]]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=store)
    assert not [w for w in out.get("warnings", []) if "skipped" in w], out
    try:
        yield store
    finally:
        store.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _graph(st):
    return query.graph(owner=OWNER, seed=HUB, depth=1, store=st)


def _by_id(out):
    return {n["id"]: n for n in out["nodes"]}


def test_the_stored_graph_keeps_a_decision_interval_in_props_only(st):
    nodes = _by_id(_graph(st))
    assert nodes["decision:closed"]["valid_until"] == ""
    assert nodes["decision:closed"]["props"]["valid_until"] == "2026-11-20"


def test_summary_neighbours_carry_the_interval_of_every_kind(st):
    got = _by_id(read_projection.graph_summary(_graph(st)))
    assert got["decision:closed"]["valid_until"] == "2026-11-20"
    assert got["decision:closed"]["valid_from"] == "2026-09-01"
    assert got["decision:current"]["valid_from"] == "2026-09-02"
    assert "valid_until" not in got["decision:current"]
    assert (got["record:retired"]["valid_from"], got["record:retired"]["valid_until"]) == (
        "2026-09-04", "2026-10-07")
    assert (got["concept:retired"]["valid_from"], got["concept:retired"]["valid_until"]) == (
        "2026-08-01", "2026-11-01")
    for nid in ("decision:undated", "record:undated", "concept:plain", "episode:run"):
        assert not {"valid_from", "valid_until"} & got[nid].keys()


def test_summary_adds_only_interval_fields_to_each_neighbour(st):
    full = _graph(st)
    got = _by_id(read_projection.graph_summary(json.loads(json.dumps(full))))
    for n in full["nodes"]:
        if n["id"] == HUB:
            assert got[HUB] == n
            continue
        old = {k: n[k] for k in read_projection.GRAPH_NODE_KEYS if k in n}
        assert {k: v for k, v in got[n["id"]].items() if k not in INTERVAL} == old


def test_the_sidecar_route_summary_shows_the_closed_decision(st):
    code, body = server._projected("graph", {"owner": OWNER, "detail": "summary"}, (200, _graph(st)))
    assert code == 200 and body["detail"] == "summary"
    assert _by_id(body)["decision:closed"]["valid_until"] == "2026-11-20"
    assert server._projected("graph", {"owner": OWNER}, _graph(st)) == _graph(st)
