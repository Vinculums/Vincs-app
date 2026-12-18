# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q          # noqa: E402
from vinc_mcp import tools          # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402

OWNER = "user:alice"


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"executed": False}


def test_subgraph_ids_plan_scopes_seed_and_reached():
    p = q.subgraph_ids_plan("concept:x", depth=2, owner=OWNER)
    assert "n.owner_id = $owner" in p.cypher
    assert "m.owner_id = $owner" in p.cypher
    assert p.params["owner"] == OWNER


def test_graph_rows_plan_scopes_rows_and_edge_targets():
    p = q.graph_rows_for_ids_plan(["concept:x"], owner=OWNER)
    assert "c.owner_id = $owner" in p.cypher
    assert "d.owner_id = $owner" in p.cypher
    assert p.params["owner"] == OWNER


def test_seed_lookup_plan_scopes_owned_tables():
    for seed in ("concept:x", "episode:e1", "record:r1", "entity:n1"):
        p = q.seed_lookup_plan(seed, owner=OWNER)
        assert "n.owner_id = $owner" in p.cypher, seed
    assert "MATCH (n:Entity)" in q.seed_lookup_plan("theory:x", owner=OWNER).cypher
    assert "MATCH (n:Concept)" in q.seed_lookup_plan("bare", owner=OWNER).cypher
    pb = q.seed_lookup_plan("bridge:b1", owner=OWNER)
    assert "(n.owner_id = $owner OR n.owner_id = '')" in pb.cypher
    assert pb.params["owner"] == OWNER


def test_bridge_axis_plans_scope_owner():
    pred = "owner_id = $owner OR"
    assert pred in q.bridge_ties_plan(owner=OWNER).cypher
    assert pred in q.bridge_coupling_plan(a="a", b="b", owner=OWNER).cypher
    assert pred in q.bridge_rows_plan(owner=OWNER, domain="d").cypher
    assert pred in q.bridge_neighbors_plan("concept:x", owner=OWNER).cypher
    assert "e.owner_id = $owner" in q.episode_rows_plan(owner=OWNER, domain="d").cypher
    assert "rc.owner_id = $owner" in q.record_rows_plan(owner=OWNER, domain="d").cypher
    assert "n.owner_id = $owner" in q.entity_subgraph_ids_plan("entity:x", owner=OWNER).cypher
    assert "e.owner_id = $owner" in q.entity_rows_for_ids_plan(["entity:x"], owner=OWNER).cypher


def test_decide_resolve_plan_scopes_and_parenthesizes_or():
    p = q.decide_topic_resolve_plan("t", owner=OWNER)
    assert "c.owner_id = $owner" in p.cypher
    where = p.cypher.split("WHERE", 1)[1]
    assert where.strip().startswith("("), p.cypher
    assert ") AND c.owner_id" in p.cypher


def test_plans_stay_global_without_owner():
    assert "owner_id" not in q.subgraph_ids_plan("concept:x").cypher
    assert "owner_id" not in q.graph_rows_for_ids_plan(["c"]).cypher
    assert "owner_id" not in q.decide_topic_resolve_plan("t").cypher
    assert "owner_id" not in q.seed_lookup_plan("concept:x").cypher


def test_node_fallback_search_scopes_concept_and_record():
    seen = {}

    class _S:
        def run(self, cypher, params):
            seen["cypher"], seen["params"] = cypher, params
            return []

    q._node_fallback_search(_S(), "hello world", limit=5, owner=OWNER)
    assert "c.owner_id = $owner" in seen["cypher"]
    assert "r.owner_id = $owner" in seen["cypher"]
    assert seen["params"]["owner"] == OWNER

    seen.clear()
    q._node_fallback_search(_S(), "hello", limit=5)
    assert "owner_id" not in seen["cypher"]


class _ChunkSpy:

    scoped_chunk_search = True

    def __init__(self):
        self.ft_filters: list = []
        self.vec_filters: list = []

    def run(self, cypher, params=None):
        return []

    def fulltext_search(self, text, k, filters=None):
        self.ft_filters.append(filters)
        return [{"id": "d1#0", "text": "본문", "score": 1.0}]

    def vector_search(self, embedding, k, filters=None):
        self.vec_filters.append(filters)
        return [{"id": "d1#0", "text": "본문", "distance": 0.1}]


def test_search_pushes_owner_into_both_chunk_arms():
    s = _ChunkSpy()
    q.search("hello", owner=OWNER, store=s, query_embedding=[0.1] * 8)
    assert s.ft_filters and s.ft_filters[0].get("owner_id") == OWNER, s.ft_filters
    assert s.vec_filters and s.vec_filters[0].get("owner_id") == OWNER, s.vec_filters


def test_search_keeps_existing_filters_alongside_owner():
    s = _ChunkSpy()
    q.search("hello", owner=OWNER, store=s, filters={"layer": "plan"})
    f = s.ft_filters[0]
    assert f.get("owner_id") == OWNER and f.get("layer") == "plan", f


def test_search_stays_global_without_owner():
    s = _ChunkSpy()
    q.search("hello", store=s)
    assert "owner_id" not in (s.ft_filters[0] or {}), s.ft_filters


def test_search_refuses_chunk_arms_when_store_cannot_scope():

    class _Unscoped(_ChunkSpy):
        scoped_chunk_search = False

    s = _Unscoped()
    res = q.search("hello", owner=OWNER, store=s)
    assert not s.ft_filters, "무스코프 스토어에 청크 검색을 돌렸다"
    assert not res.get("rows"), res.get("rows")
    assert str(res.get("error") or "").startswith("owner_scope_unsupported"), res
    assert "node_hits" in res


def test_every_read_tool_sends_owner_to_sidecar():
    b = _StubBridge()
    cases = [
        ("vinc_search", {"query": "x"}),
        ("vinc_decide", {"topic": "x"}),
        ("vinc_graph", {"seed_id": "concept:x"}),
        ("vinc_recall", {}),
        ("vinc_domains", {}),
        ("vinc_suggest_ties", {"node": "concept:x"}),
    ]
    for name, args in cases:
        b.calls.clear()
        tools.call(name, args, b, forced_owner=OWNER)
        params = b.calls[0][2] or {}
        assert params.get("owner") == OWNER, f"{name} 이 owner 를 안 보냄"


def test_share_concepts_plan_always_scopes_owner():
    from api import share

    for kw in ({}, {"domain": "d"}, {"ids": ["concept:x"]}):
        p = share._concepts_plan(owner=OWNER, **kw)
        assert "c.owner_id = $owner" in p.cypher, kw
        assert p.params["owner"] == OWNER, kw


def test_share_episodes_plan_scopes_owner():
    from api import share

    p = share._episodes_plan(owner=OWNER)
    assert "e.owner_id = $owner" in p.cypher
    assert p.params["owner"] == OWNER


def test_ingest_write_carries_forced_owner():
    b = _StubBridge()
    tools.call("vinc_ingest", {"nodes": [{"id": "c:x", "type": "concept"}],
                               "owner": "user:victim"}, b, forced_owner=OWNER)
    assert b.calls[0][3]["owner"] == OWNER
