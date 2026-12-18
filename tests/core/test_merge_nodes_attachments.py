# -*- coding: utf-8 -*-
from __future__ import annotations

import os

import pytest

from api import fragment, query
from store import pkns
from store.backend import open_store
from store.config import load_config

OWNER = "user:merge-attach-owner"
KEEP, DROP, OTHER = "concept:ma-keep", "concept:ma-drop", "concept:ma-other"
R1, R2, R3 = "record:ma-r1", "record:ma-r2", "record:ma-r3"


@pytest.fixture(params=["0", "1"])
def store(request, tmp_path):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    st = open_store(cfg)
    st.provision(dim=cfg.embedding_dim)
    try:
        yield st
    finally:
        st.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _attach_types(st, rec: str, cid: str) -> list:
    rows = st.run("MATCH (r:Record)-[a:ATTACHES_TO]->(c:Concept) "
                  "WHERE r.record_id = $r AND c.concept_id = $c RETURN a.type AS t",
                  {"r": pkns.key(OWNER, rec), "c": pkns.key(OWNER, cid)})
    return sorted(str(row.get("t")) for row in rows)


def test_merge_keeps_one_attachment_per_record_and_type(store):
    nodes = [{"id": KEEP, "type": "concept", "title": "Keep"},
             {"id": DROP, "type": "concept", "title": "Drop"},
             {"id": OTHER, "type": "concept", "title": "Other"},
             {"id": R1, "type": "record", "title": "R1"},
             {"id": R2, "type": "record", "title": "R2"},
             {"id": R3, "type": "record", "title": "R3"}]
    edges = [
        {"from": R1, "to": KEEP, "type": "relates_to"},
        {"from": R1, "to": DROP, "type": "relates_to"},
        {"from": R1, "to": DROP, "type": "derives_from"},
        {"from": R2, "to": DROP, "type": "relates_to"},
        {"from": R2, "to": DROP, "type": "prerequisite_of"},
        {"from": R3, "to": OTHER, "type": "inherits_from"},
    ]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges},
                                  store=store)
    assert out["executed"] and out["merged"]["edges"]["created"] == len(edges), out
    assert _attach_types(store, R1, DROP) == ["derives_from", "relates_to"]

    res = query.merge_nodes(KEEP, DROP, owner=OWNER, store=store)
    assert res.get("found") and not res.get("error"), res

    assert _attach_types(store, R1, KEEP) == ["derives_from", "relates_to"]
    assert _attach_types(store, R2, KEEP) == ["prerequisite_of", "relates_to"]
    assert _attach_types(store, R3, OTHER) == ["inherits_from"]
    assert (res["repointed"], res["skipped"]) == (3, 1), res
    assert not store.run("MATCH (c:Concept) WHERE c.concept_id = $id RETURN c.concept_id",
                         {"id": pkns.key(OWNER, DROP)})
