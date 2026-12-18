from __future__ import annotations

import re

from api import diagnose

_EDGE = re.compile(r"MATCH \(x:([\w:]+)\)-\[:(\w+)\]->\(y:([\w:]+)\)")
_NODE = re.compile(r"MATCH \(n:(\w+)\)")
NODES = {"concept:a": "Concept", "decision:b": "Decision", "record:c": "Record",
         "episode:d": "Episode"}
EDGES = [("concept:a", "RELATED_TO", "decision:b"), ("record:c", "ATTACHES_TO", "concept:a"),
         ("episode:d", "ABOUT", "record:c"), ("decision:b", "DERIVES_FROM", "concept:a")]


class _Store:
    def __init__(self):
        self.queries = []

    def run(self, query, params=None):
        self.queries.append(query)
        m = _EDGE.search(query)
        if m:
            froms, rel, tos = m.group(1).split(":"), m.group(2), m.group(3).split(":")
            return [{"a": a, "b": b} for a, r, b in EDGES
                    if r == rel and NODES[a] in froms and NODES[b] in tos]
        m = _NODE.search(query)
        if m:
            return [{"id": i} for i, lbl in NODES.items() if lbl == m.group(1)]
        return []


def test_one_edge_query_per_relation_table():
    st = _Store()
    nodes, edges = diagnose._algo_graph(st, "user:u", diagnose.ALGO_REL_TABLES)
    edge_queries = [q for q in st.queries if "]->" in q]
    assert len(edge_queries) == len(diagnose.ALGO_REL_TABLES)
    assert all("x.owner_id = $o AND y.owner_id = $o" in q for q in edge_queries)
    assert any("coalesce(x.concept_id, x.decision_id" in q for q in edge_queries)
    assert sorted(nodes) == sorted(NODES)
    assert sorted(edges) == sorted((a, b) for a, _r, b in EDGES)


def test_unscoped_projection_has_no_owner_filter():
    st = _Store()
    _nodes, edges = diagnose._algo_graph(st, None, diagnose.ALGO_REL_TABLES)
    assert not any("owner_id" in q for q in st.queries)
    assert set(edges) == {(a, b) for a, _r, b in EDGES}


def test_label_filter_keeps_the_concept_only_projection():
    st = _Store()
    _nodes, edges = diagnose._algo_graph(st, None, ("RELATED_TO",), ("Concept",))
    assert edges == []
    assert any("MATCH (x:Concept)-[:RELATED_TO]->(y:Concept)" in q for q in st.queries)
