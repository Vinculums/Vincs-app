from __future__ import annotations

import json
import os

import pytest

from api import fragment, node_read, query
from store import pkns
from store.backend import open_store
from store.config import load_config

OWNER = "user:concept-interval"
HUB = "concept:cvi-hub"
JUNK_HUB = "concept:cvi-junk-hub"
OWNER_NODE = "person:cvi-owner"
INTERVAL = ("valid_from", "valid_until")
ROW_KEYS = {"rel", "dir", "id", "title", "domain", "one_liner", "rev", "updated_at",
            "valid_from", "valid_until"}
LINK_KEYS = {"id", "title", "domain", "type", "subtype", "dir", "evidence", "confidence", "note",
             "valid_from", "valid_until", "props"}
HUGE = "9" * 300_000


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("cvi") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    nodes = [
        {"id": HUB, "type": "concept", "title": "Hub", "created": "2026-08-01"},
        {"id": "concept:cvi-closed", "type": "concept", "title": "Closed concept",
         "created": "2026-08-02", "valid_from": "2026-01-01", "valid_until": "2026-11-01"},
        {"id": "concept:cvi-until", "type": "concept", "title": "Concept closed without a start",
         "created": "2026-08-02", "valid_until": "2026-11"},
        {"id": "concept:cvi-open", "type": "concept", "title": "Open concept",
         "created": "2026-08-03", "valid_from": "2026-09"},
        {"id": "concept:cvi-undated", "type": "concept", "title": "Undated concept",
         "created": "2026-08-04"},
        {"id": "decision:cvi-closed", "type": "decision", "title": "Closed rule",
         "created": "2026-09-01", "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "decision:cvi-open", "type": "decision", "title": "Open rule",
         "created": "2026-09-02", "props": {"valid_from": "2026-09-02", "statement": "x"}},
        {"id": "decision:cvi-undated", "type": "decision", "title": "Undated rule",
         "created": "2026-09-03", "props": {"statement": "x"}},
        {"id": "record:cvi-note", "type": "record", "title": "Note", "created": "2026-09-05"},
        {"id": OWNER_NODE, "type": "Person", "title": "Owner", "domain": "people/rules"},
        {"id": JUNK_HUB, "type": "concept", "title": "Junk hub", "created": "2026-08-01"},
        {"id": "concept:cvi-junk", "type": "concept", "title": "Concept with a bad interval",
         "created": "2026-08-02", "valid_from": "2026-01-01", "valid_until": "2026-02-02"},
        {"id": "decision:cvi-junk", "type": "decision", "title": "Rule with a bad interval",
         "created": "2026-09-01", "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "record:cvi-junk", "type": "record", "title": "Record with a bad interval",
         "created": "2026-09-05", "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
    ]
    concepts = ("closed", "until", "open", "undated")
    edges = [{"from": f"concept:cvi-{k}", "to": HUB, "type": "relates_to", "evidence": "near"}
             for k in concepts]
    edges += [{"from": f"decision:cvi-{k}", "to": HUB, "type": "about", "evidence": "about it"}
              for k in ("closed", "open", "undated")]
    edges += [{"from": "record:cvi-note", "to": f"concept:cvi-{k}", "type": "derives_from",
               "evidence": "derived"} for k in concepts]
    edges += [{"from": f"concept:cvi-{k}", "to": OWNER_NODE, "type": "decided_by",
               "evidence": "review"} for k in concepts]
    edges += [{"from": f"decision:cvi-{k}", "to": OWNER_NODE, "type": "decided_by",
               "evidence": "review"} for k in ("closed", "open", "undated")]
    edges += [{"from": f"{kind}:cvi-junk", "to": JUNK_HUB, "type": rel, "evidence": "near"}
              for kind, rel in (("concept", "relates_to"), ("decision", "about"),
                                ("record", "derives_from"))]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=store)
    assert not [w for w in out.get("warnings", []) if "skipped" in w], out
    key = lambda nid: pkns.key(OWNER, nid)
    store.run("MATCH (n:Decision) WHERE n.decision_id = $k SET n.props = $p",
              {"k": key("decision:cvi-junk"),
               "p": json.dumps({"valid_from": "2026-09-01T00:00:00Z", "valid_until": HUGE})})
    for label, pk, nid, raw in (("Concept", "concept_id", "concept:cvi-junk", ("2026-1-1", HUGE)),
                                ("Decision", "decision_id", "decision:cvi-junk",
                                 ("2026-09-01T00:00:00Z", HUGE)),
                                ("Record", "record_id", "record:cvi-junk", (HUGE, "next week"))):
        store.run(f"MATCH (n:{label}) WHERE n.{pk} = $k SET n.valid_from_date = NULL, "
                  "n.valid_until_date = NULL, "
                  "n.valid_from_prec = $f, n.valid_until_prec = $u",
                  {"k": key(nid), "f": "X" + raw[0], "u": "X" + raw[1]})
    try:
        yield store
    finally:
        store.close()
        for key_, value in previous.items():
            if value is None:
                os.environ.pop(key_, None)
            else:
                os.environ[key_] = value


def _rows(st, node):
    out = query.neighbors(node, owner=OWNER, store=st)
    assert out["executed"] and out["found"], out
    return {r["id"]: r for r in out["neighbors"]}


def _interval(row):
    return row["valid_from"], row["valid_until"]


def _links(st, node):
    out = node_read._entity_links(st, node, owner=OWNER)
    assert out["executed"], out
    return {i["id"]: i for i in out["items"]}


def test_a_concept_seed_shows_the_interval_of_each_concept_neighbour(st):
    got = _rows(st, HUB)
    assert _interval(got["concept:cvi-closed"]) == ("2026-01-01", "2026-11-01")
    assert _interval(got["concept:cvi-until"]) == ("", "2026-11")
    assert _interval(got["concept:cvi-open"]) == ("2026-09", "")
    assert _interval(got["concept:cvi-undated"]) == ("", "")


def test_a_concept_row_shows_the_same_interval_as_the_node_itself(st):
    row = _rows(st, HUB)["concept:cvi-closed"]
    node = query.node("concept:cvi-closed", owner=OWNER, store=st)["node"]
    assert _interval(row) == (node["valid_from"], node["valid_until"])


def test_a_record_seed_shows_the_interval_of_the_concepts_it_attaches_to(st):
    got = _rows(st, "record:cvi-note")
    assert _interval(got["concept:cvi-closed"]) == ("2026-01-01", "2026-11-01")
    assert _interval(got["concept:cvi-until"]) == ("", "2026-11")
    assert _interval(got["concept:cvi-open"]) == ("2026-09", "")
    assert _interval(got["concept:cvi-undated"]) == ("", "")


def test_an_entity_seed_shows_the_interval_of_the_concepts_and_decisions_typed_to_it(st):
    got = _rows(st, OWNER_NODE)
    assert _interval(got["concept:cvi-closed"]) == ("2026-01-01", "2026-11-01")
    assert _interval(got["concept:cvi-open"]) == ("2026-09", "")
    assert _interval(got["concept:cvi-undated"]) == ("", "")
    assert _interval(got["decision:cvi-closed"]) == ("2026-09-01", "2026-11-25")


def test_a_decision_seed_shows_the_interval_of_a_concept_it_points_at(st):
    got = _rows(st, "decision:cvi-closed")
    assert _interval(got[HUB]) == ("", "")
    assert _interval(got[OWNER_NODE]) == ("", "")


def test_concept_rows_keep_their_keys(st):
    for seed in (HUB, "record:cvi-note", OWNER_NODE):
        for row in query.neighbors(seed, owner=OWNER, store=st)["neighbors"]:
            assert ROW_KEYS <= row.keys() and set(row) - ROW_KEYS <= {"subtype"}, row
            assert all(isinstance(row[k], str) for k in INTERVAL), row


def test_entity_links_give_a_decision_target_its_interval_from_props(st):
    got = _links(st, OWNER_NODE)
    assert _interval(got["decision:cvi-closed"]) == ("2026-09-01", "2026-11-25")
    assert _interval(got["decision:cvi-open"]) == ("2026-09-02", "")
    assert _interval(got["decision:cvi-undated"]) == ("", "")


def test_entity_links_give_a_concept_target_its_interval_from_its_columns(st):
    got = _links(st, OWNER_NODE)
    assert _interval(got["concept:cvi-closed"]) == ("2026-01-01", "2026-11-01")
    assert _interval(got["concept:cvi-until"]) == ("", "2026-11")
    assert _interval(got["concept:cvi-open"]) == ("2026-09", "")
    assert _interval(got["concept:cvi-undated"]) == ("", "")


def test_the_node_read_shows_the_interval_of_each_entity_link(st):
    out = query.node_context(owner=OWNER, node=OWNER_NODE, store=st)
    assert out["executed"], out
    got = {i["id"]: i for i in out["links"]["items"]}
    assert _interval(got["decision:cvi-closed"]) == ("2026-09-01", "2026-11-25")
    assert _interval(got["decision:cvi-open"]) == ("2026-09-02", "")
    assert _interval(got["concept:cvi-closed"]) == ("2026-01-01", "2026-11-01")
    assert _interval(got["concept:cvi-undated"]) == ("", "")


def test_entity_links_keep_their_keys(st):
    items = node_read._entity_links(st, OWNER_NODE, owner=OWNER, with_evidence=True)["items"]
    assert items
    for item in items:
        assert LINK_KEYS - {"props"} <= item.keys(), item
        assert set(item) - LINK_KEYS <= {"evidence_text"}, item
        assert all(isinstance(item[k], str) for k in INTERVAL), item


def test_a_value_set_straight_in_the_store_reads_as_unset_in_every_neighbour_row(st):
    out = query.neighbors(JUNK_HUB, owner=OWNER, store=st)
    rows = {r["id"]: r for r in out["neighbors"]}
    assert set(rows) == {"concept:cvi-junk", "decision:cvi-junk", "record:cvi-junk"}
    for row in rows.values():
        assert _interval(row) == ("", ""), row
    assert len(json.dumps(out)) < 5_000


def test_a_value_set_straight_in_the_store_reads_as_unset_in_the_entity_links(st):
    store_edges = [{"from": "concept:cvi-junk", "to": OWNER_NODE, "type": "decided_by",
                    "evidence": "review"},
                   {"from": "decision:cvi-junk", "to": OWNER_NODE, "type": "decided_by",
                    "evidence": "review"}]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [], "edges": store_edges}, store=st)
    assert not [w for w in out.get("warnings", []) if "skipped" in w], out
    links = node_read._entity_links(st, OWNER_NODE, owner=OWNER)
    got = {i["id"]: i for i in links["items"]}
    assert _interval(got["concept:cvi-junk"]) == ("", "")
    assert _interval(got["decision:cvi-junk"]) == ("", "")
    assert len(json.dumps(links)) < 20_000
