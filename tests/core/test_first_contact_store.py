from __future__ import annotations

import os
import threading

import pytest

from api import space_policy
from api.neighbors import node_edges
from api.server import VincApp
from store.backend import open_store
from store.config import load_config

OWNER = "user:first-contact"


@pytest.fixture(params=["0", "1"])
def store(request, tmp_path):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND")
    before = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded")
    st = open_store(load_config({"data_dir": str(tmp_path / "db"), "embedding_dim": 4}))
    st.provision(dim=4)
    space_policy._CACHE.clear()
    try:
        yield st
    finally:
        st.close()
        space_policy._CACHE.clear()
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def app_for(st):
    class Jobs:
        def run_sync(self, name, fn):
            return fn()
    app = object.__new__(VincApp)
    app.store, app.jobs = st, Jobs()
    app._conn_lock, app._reader_takes_writer = threading.Lock(), None
    return app


def ingest(st, nodes, edges=()):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, "nodes": list(nodes),
                                                     "edges": list(edges)})
    assert status == 200 and res["executed"] is True, res
    return res


def put(st, doc_id, title):
    status, res = VincApp.write_doc_put(app_for(st), {"owner": OWNER, "id": doc_id, "title": title,
                                                      "text": f"# {title}\n\nbody\n"})
    assert status == 200 and res["executed"] is True, res


def situation(st):
    from api import routes
    assert routes.GET_ROUTES["/situation"] == "read_situation"
    status, res = VincApp.read_situation(app_for(st), {"owner": OWNER})
    assert status == 200 and res["executed"] is True, res
    return res


def about_edges(st, nid):
    res = node_edges(nid, owner=OWNER, dir="out", store=st)
    return [e for e in res["edges"] if e["type"] == "ABOUT"]


def concept(nid, domain):
    return {"id": nid, "type": "concept", "title": nid.split(":")[1], "domain": domain}


def decision(nid, domain):
    return {"id": nid, "type": "decision", "title": nid.split(":")[1], "domain": domain}


def test_an_empty_graph_suggests_saving_something_first(store):
    res = situation(store)
    assert res["counts"] == {"concepts": 0, "records": 0, "decisions": 0, "episodes": 0, "entities": 0}
    assert res["documents"] == 0 and res["top_domains"] == [] and res["graph_md"] == "default"
    assert len(res["first_actions"]) == 2
    assert "vinc_ingest" in res["first_actions"][0]


def test_situation_counts_kinds_documents_and_top_domains(store):
    ingest(store, [concept("concept:hearth", "hearth/product"),
                   concept("concept:local-first", "hearth/product"),
                   decision("decision:beta-in-january", "hearth/planning")],
           [{"from": "decision:beta-in-january", "to": "concept:hearth", "type": "about"}])
    put(store, "notes.weekly-sync", "Weekly sync")
    res = situation(store)
    assert res["counts"] == {"concepts": 2, "records": 0, "decisions": 1, "episodes": 0, "entities": 0}
    assert res["documents"] == 1
    assert res["top_domains"][0] == {"domain": "hearth/product", "nodes": 2}
    assert res["graph_md"] == "default"
    assert len(res["first_actions"]) == 2
    assert "hearth/product" in res["first_actions"][0]
    assert "GRAPH.md" in res["first_actions"][1]
    assert OWNER not in " ".join(res["first_actions"])


def test_a_topic_description_is_neither_a_node_nor_a_document(store):
    from api import topic_description
    ingest(store, [concept("concept:a1", "hearth/product"), concept("concept:a2", "hearth/product")])
    put(store, "notes.weekly-sync", "Weekly sync")
    cur = topic_description.read(store, owner=OWNER, domain="hearth/product")
    res = topic_description.put(store, owner=OWNER, node="domain:hearth/product", text="About product.",
                                expected_content_hash=cur["content_hash"])
    assert res.get("executed") is True, res
    got = situation(store)
    assert got["counts"]["concepts"] == 2
    assert got["top_domains"] == [{"domain": "hearth/product", "nodes": 2}]
    assert got["documents"] == 1


def test_situation_sees_an_own_graph_md(store):
    from api import docstore
    ingest(store, [concept("concept:hearth", "hearth/product")])
    doc_id = docstore.resolve_conventions_doc_id(store, OWNER)
    status, _ = VincApp.write_doc_put(app_for(store), {
        "owner": OWNER, "id": doc_id, "title": "GRAPH.md", "text": "# GRAPH.md\n\nOur rules.\n"})
    assert status == 200
    res = situation(store)
    assert res["graph_md"] == "own"
    assert all("GRAPH.md" not in a for a in res["first_actions"])


def test_an_orphan_decision_gets_a_ready_about_edge_to_a_concept_of_the_same_call(store):
    tied = ingest(store, [concept("concept:hearth", "hearth/product"),
                          decision("decision:tied", "hearth/product")],
                  [{"from": "decision:tied", "to": "concept:hearth", "type": "about"}])
    assert "suggested_edges" not in tied
    assert not [w for w in tied["warnings"] if "has no 'about' edge" in w]
    res = ingest(store, [concept("concept:hearth", "hearth/product"),
                         decision("decision:beta-in-january", "hearth/product")])
    ready = {"from": "decision:beta-in-january", "to": "concept:hearth", "type": "about"}
    assert res["suggested_edges"] == [ready]
    assert any("decision:beta-in-january has no 'about' edge" in w and '"concept:hearth"' in w
               for w in res["warnings"])
    again = ingest(store, [], res["suggested_edges"])
    assert again["merged"]["edges"]["created"] == 1
    assert [e["to"] for e in about_edges(store, "decision:beta-in-january")] == ["concept:hearth"]


def test_an_orphan_decision_is_offered_a_stored_concept_of_its_topic(store):
    ingest(store, [concept("concept:sync-engine", "hearth/sync"),
                   concept("concept:pricing", "hearth/business")])
    res = ingest(store, [decision("decision:rewrite-sync", "hearth/sync")])
    assert res["suggested_edges"] == [{"from": "decision:rewrite-sync",
                                       "to": "concept:sync-engine", "type": "about"}]


def test_an_orphan_decision_with_nothing_to_point_at_gets_no_made_up_edge(store):
    res = ingest(store, [decision("decision:alone", "nowhere/at-all")])
    assert "suggested_edges" not in res
    [w] = [w for w in res["warnings"] if "decision:alone has no 'about' edge" in w]
    assert "no concept in this call or in its topic" in w and "concept:..." not in w
