from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from api import fragment, space_policy, sync, write_rules
from api.neighbors import node_edges
from api.server import VincApp
from store import embedded_schema as es
from store import pkns
from store.backend import open_store
from store.config import load_config

OWNER = "user:rules-test"

DEFAULT_PACK = Path(__file__).resolve().parents[2] / "starter-packs" / "agents" / "default-agents.json"


def _open(path):
    st = open_store(load_config({"data_dir": str(path), "embedding_dim": 4}))
    assert st is not None
    st.provision(dim=4)
    return st


@pytest.fixture(params=["0", "1"])
def store(request, tmp_path):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND")
    before = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded")
    st = _open(tmp_path / "db")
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
    return app


def put(st, doc_id, title, text=None, **extra):
    status, res = VincApp.write_doc_put(app_for(st), {
        "owner": OWNER, "id": doc_id, "title": title,
        "text": text if text is not None else f"# {title}\n\nbody\n", **extra})
    assert status == 200 and res["executed"] is True, res
    return res


def ingest(st, nodes, edges=()):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, "nodes": list(nodes),
                                                     "edges": list(edges)})
    assert status == 200 and res["executed"] is True, res
    return res


def turn_on(st, *rules):
    keys = {write_rules.R2: space_policy.AUTO_R2_SOURCE_NAMES_DOC,
            write_rules.R3: space_policy.AUTO_R3_ADDENDUM_UNTIED}
    ingest(st, [{"id": space_policy.POLICY_ID, "type": "concept", "title": "Space policy",
                 "props": {keys[r]: True for r in rules}}])


def mirror_domain(st, doc_id):
    rows = st.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.domain AS d",
                  {"id": pkns.key(OWNER, f"concept:doc.{doc_id}")}) or []
    return rows[0]["d"] if rows else None


def edges_of(st, nid, type=None):
    res = node_edges(nid, owner=OWNER, dir="out", store=st)
    assert res["executed"], res
    return [e for e in res["edges"] if type is None or e["type"] == type]


PARENT = "vinc.plan.review"


def addendum(n, tail=""):
    return f"Addendum {n} to {PARENT}: step {n}{tail}"


def test_r1_front_matter_domain_fills_an_empty_mirror(store):
    res = put(store, "fm", "FM", "---\ndomain: notes/fm\n---\n\n# FM\n\nz\n")
    assert mirror_domain(store, "fm") == "notes/fm"
    assert res["topic"] == "notes/fm" and res["topic_basis"] == "front_matter"
    assert not [w for w in res["warnings"] if "has no topic" in w]


def test_r1_an_addendum_takes_its_parents_topic(store):
    put(store, PARENT, "Plan", topic="research/eval/rag")
    res = put(store, f"{PARENT}.addendum-1", addendum(1))
    assert mirror_domain(store, f"{PARENT}.addendum-1") == "research/eval/rag"
    assert res["topic_basis"] == f"addendum_target:{PARENT}"


def test_r1_an_amending_addendum_takes_the_amended_addendums_topic(store):
    put(store, PARENT, "Plan", topic="research/eval/rag")
    put(store, f"{PARENT}.addendum-6", addendum(6), topic="research/nodes")
    res = put(store, f"{PARENT}.addendum-7", addendum(7, " (amends addendum 6)"))
    assert mirror_domain(store, f"{PARENT}.addendum-7") == "research/nodes"
    assert res["topic_basis"] == f"addendum_target:{PARENT}.addendum-6"


def test_r1_an_authored_topic_wins_and_a_kept_topic_is_not_overwritten(store):
    text = "---\ndomain: notes/fm\n---\n\n# A\n\nz\n"
    res = put(store, "a", "A", text, topic="product/hub")
    assert mirror_domain(store, "a") == "product/hub" and res["topic_basis"] == "authored"
    res = put(store, "a", "A", text + "more\n")
    assert mirror_domain(store, "a") == "product/hub" and res["topic_basis"] == "kept"


def test_r1_changing_the_topic_moves_the_mirror(store):
    put(store, "m", "M", topic="old/place")
    put(store, "m", "M", topic="new/place")
    assert mirror_domain(store, "m") == "new/place"
    domains = {e["to"] for e in edges_of(store, "concept:doc.m", "IN_DOMAIN")}
    assert "domain:new/place" in domains and "domain:old/place" not in domains


def test_r1_never_applies_the_mention_topic(store):
    ingest(store, [{"id": "concept:fusion-ranker", "type": "concept", "title": "Fusion Ranker",
                    "domain": "research/x"}])
    res = put(store, "notes", "Notes", "# Notes\n\nThe Fusion Ranker decides. Fusion Ranker again.\n")
    assert mirror_domain(store, "notes") == ""
    assert res["topic_basis"] == "none" and "topic" not in res
    assert res["topic_suggestion"] == {"topic": "research/x", "basis": "mentions",
                                       "mentions": res["topic_suggestion"]["mentions"],
                                       "applied": False}
    assert any("has no topic" in w and "research/x" in w for w in res["warnings"])


def test_r1_no_topic_and_no_basis_warns_and_stays_empty(store):
    res = put(store, "bare", "Bare")
    assert mirror_domain(store, "bare") == "" and res["topic_basis"] == "none"
    assert any("concept:doc.bare has no topic" in w for w in res["warnings"])


def test_r3_is_a_suggestion_while_the_owner_has_not_turned_it_on(store):
    put(store, PARENT, "Plan")
    res = put(store, f"{PARENT}.addendum-2", addendum(2))
    assert [(r["rule"], r["state"], r["to"]) for r in res["auto_rules"]] == [
        ("R3", "suggested", f"concept:doc.{PARENT}")]
    assert edges_of(store, f"concept:doc.{PARENT}.addendum-2", "DERIVES_FROM") == []


def test_r3_writes_a_marked_derives_from_when_on(store):
    turn_on(store, write_rules.R3)
    put(store, PARENT, "Plan")
    res = put(store, f"{PARENT}.addendum-5", addendum(5))
    assert res["auto_rules"][0]["state"] == "written"
    [e] = edges_of(store, f"concept:doc.{PARENT}.addendum-5", "DERIVES_FROM")
    assert e["to"] == f"concept:doc.{PARENT}" and e["origin"] == "auto:R3"
    assert e["evidence"] == f"auto(R3): Title: {addendum(5)}"
    assert not [w for w in res["warnings"] if "is not connected" in w]


def test_r3_amends_points_to_the_addenda_not_the_parent(store):
    turn_on(store, write_rules.R3)
    put(store, PARENT, "Plan")
    put(store, f"{PARENT}.addendum-6", addendum(6))
    put(store, f"{PARENT}.addendum-7", addendum(7, " (amends addendum 6)"))
    put(store, f"{PARENT}.addendum-9", addendum(9, " (amends addenda 6 and 7; registered)"))
    to7 = {e["to"] for e in edges_of(store, f"concept:doc.{PARENT}.addendum-7", "DERIVES_FROM")}
    to9 = {e["to"] for e in edges_of(store, f"concept:doc.{PARENT}.addendum-9", "DERIVES_FROM")}
    assert to7 == {f"concept:doc.{PARENT}.addendum-6"}
    assert to9 == {f"concept:doc.{PARENT}.addendum-6", f"concept:doc.{PARENT}.addendum-7"}


@pytest.mark.parametrize("title", [
    "Notes on Addendum 3 to vinc.plan.review", "Addendum to vinc.plan.review",
    "addendum 3 to vinc.plan.review", "Paper 1 revision plan", "Addendum three to vinc.plan.review"])
def test_r3_does_not_fire_on_ordinary_titles(store, title):
    turn_on(store, write_rules.R3)
    put(store, PARENT, "Plan")
    res = put(store, "other", title)
    assert "auto_rules" not in res
    assert edges_of(store, "concept:doc.other", "DERIVES_FROM") == []


def test_r3_warns_when_the_target_is_missing(store):
    turn_on(store, write_rules.R3)
    res = put(store, "lonely.addendum-1", "Addendum 1 to nowhere.plan: x")
    assert any("nowhere.plan" in w and "no derives_from" in w for w in res["warnings"])
    assert edges_of(store, "concept:doc.lonely.addendum-1", "DERIVES_FROM") == []


def decision(nid, source):
    return {"id": nid, "type": "decision", "title": nid.split(":")[1],
            "props": {"source": source}}


def test_r2_ties_a_decision_to_the_document_its_source_names(store):
    turn_on(store, write_rules.R2)
    put(store, "governance.workspace-environment", "Env")
    src = "Approved in governance.workspace-environment section 7."
    res = ingest(store, [decision("decision:use-the-server", src)])
    assert res["auto_rules"][0]["state"] == "written"
    [e] = edges_of(store, "decision:use-the-server", "ABOUT")
    assert e["to"] == "concept:doc.governance.workspace-environment" and e["origin"] == "auto:R2"
    assert e["evidence"] == (f'auto(R2): props.source names governance.workspace-environment: '
                             f'"{src}"')
    assert not [w for w in res["warnings"] if "has no 'about' edge" in w]


def test_r2_longest_whole_id_wins_and_prefixes_do_not_match(store):
    turn_on(store, write_rules.R2)
    put(store, PARENT, "Plan")
    put(store, f"{PARENT}.addendum-11", addendum(11))
    ingest(store, [decision("decision:one-corpus", f"Recorded in {PARENT}.addendum-11 by the owner"),
                   decision("decision:near-miss", f"See {PARENT}-v2 and {PARENT}x for context")])
    assert [e["to"] for e in edges_of(store, "decision:one-corpus", "ABOUT")] == [
        f"concept:doc.{PARENT}.addendum-11"]
    assert edges_of(store, "decision:near-miss", "ABOUT") == []


def test_r2_is_a_suggestion_while_off_and_reads_only_props_source(store):
    put(store, "governance.workspace-environment", "Env")
    res = ingest(store, [{"id": "decision:bg", "type": "decision", "title": "bg",
                          "props": {"source": "the owner said so",
                                    "context": "Routing follows governance.workspace-environment"}},
                         decision("decision:off", "Approved in governance.workspace-environment")])
    assert [(r["from"], r["state"]) for r in res["auto_rules"]] == [("decision:off", "suggested")]
    assert edges_of(store, "decision:off", "ABOUT") == []
    assert any("decision:off has no 'about' edge" in w for w in res["warnings"])


def test_named_doc_unit():
    ids = ["a.plan", "a.plan.addendum-1", "gov.env"]
    assert write_rules.named_doc("per a.plan.addendum-1, ok", ids) == "a.plan.addendum-1"
    assert write_rules.named_doc("see a.plan.", ids) == "a.plan"
    assert write_rules.named_doc("see a.plan.x and gov.envy", ids) == ""
    assert write_rules.named_doc("xa.plan", ids) == ""
    assert write_rules.named_doc(None, ids) == ""


def test_r4_a_new_concept_with_no_edge_warns_and_writes_nothing(store):
    ingest(store, [{"id": "concept:existing", "type": "concept", "title": "Existing",
                    "domain": "x/y", "tags": ["t"]}])
    res = ingest(store, [{"id": "concept:alone", "type": "concept", "title": "Alone",
                          "domain": "x/y", "tags": ["t"]}])
    assert any(w.startswith("concept:alone is not connected") for w in res["warnings"])
    assert res["unconnected"][0]["id"] == "concept:alone"
    assert [s["id"] for s in res["unconnected"][0]["suggest_ties"]][:1] == ["concept:existing"]
    assert res["merged"]["edges"]["created"] == 0 and not res.get("partial")
    assert edges_of(store, "concept:alone", "RELATED_TO") == []


def test_r4_a_connected_concept_is_quiet(store):
    ingest(store, [{"id": "concept:existing", "type": "concept", "title": "Existing"}])
    res = ingest(store, [{"id": "concept:joined", "type": "concept", "title": "Joined"}],
                 [{"from": "concept:joined", "to": "concept:existing", "type": "relates_to",
                   "evidence": "e"}])
    assert "unconnected" not in res
    assert not [w for w in res["warnings"] if "is not connected" in w]


def test_r4_a_batch_that_only_touches_itself_is_an_island(store):
    ingest(store, [{"id": "concept:existing", "type": "concept", "title": "Existing"}])
    res = ingest(store, [{"id": "concept:i1", "type": "concept", "title": "I1"},
                         {"id": "concept:i2", "type": "concept", "title": "I2"}],
                 [{"from": "concept:i1", "to": "concept:i2", "type": "relates_to", "evidence": "e"}])
    assert any("connect only to each other" in w for w in res["warnings"])
    edge = {"from": "concept:i1", "to": "concept:existing", "type": "relates_to"}
    assert res["unconnected"] == [{"batch": ["concept:i1", "concept:i2"], "suggest_ties": [
        {"id": "concept:existing", "reason": "written_before", "edge": edge}]}]
    assert any("likely concept:existing" in w for w in res["warnings"])


def test_r4_a_new_document_mirror_with_no_edge_warns(store):
    ingest(store, [{"id": "concept:existing", "type": "concept", "title": "Existing"}])
    res = put(store, "fresh", "Fresh", topic="x/y")
    assert res["unconnected"][0]["id"] == "concept:doc.fresh"
    assert any(w.startswith("concept:doc.fresh is not connected") for w in res["warnings"])


def test_a_human_edge_has_no_origin_and_ingest_cannot_forge_one(store):
    ingest(store, [{"id": "concept:a", "type": "concept", "title": "A"},
                    {"id": "concept:b", "type": "concept", "title": "B"}],
           [{"from": "concept:a", "to": "concept:b", "type": "relates_to", "evidence": "human",
             "origin": "auto:R2"}])
    [e] = edges_of(store, "concept:a", "RELATED_TO")
    assert "origin" not in e
    rows = store.run("MATCH (a:Concept)-[r:RELATED_TO]->(b:Concept) WHERE a.concept_id = $a "
                     "RETURN r.origin AS o", {"a": pkns.key(OWNER, "concept:a")})
    assert rows[0]["o"] in ("", None) and not write_rules.is_auto(rows[0]["o"])


def test_a_human_tie_blocks_the_rule_and_a_rerun_keeps_one_auto_edge(store):
    put(store, PARENT, "Plan")
    put(store, f"{PARENT}.addendum-3", addendum(3))
    ingest(store, [], [{"from": f"concept:doc.{PARENT}", "to": f"concept:doc.{PARENT}.addendum-3",
                        "type": "relates_to", "evidence": "human"}])
    turn_on(store, write_rules.R3)
    res = put(store, f"{PARENT}.addendum-3", addendum(3), text="# changed\n\nnew\n")
    assert [r["state"] for r in res["auto_rules"]] == ["already_tied"]
    assert edges_of(store, f"concept:doc.{PARENT}.addendum-3", "DERIVES_FROM") == []
    first = put(store, f"{PARENT}.addendum-4", addendum(4))
    again = put(store, f"{PARENT}.addendum-4", addendum(4), text="# again\n\nbody two\n")
    assert [first["auto_rules"][0]["state"], again["auto_rules"][0]["state"]] == [
        "written", "already_tied"]
    assert len(edges_of(store, f"concept:doc.{PARENT}.addendum-4", "DERIVES_FROM")) == 1


def test_sync_carries_origin_both_ways(store, tmp_path):
    turn_on(store, write_rules.R3)
    put(store, PARENT, "Plan")
    put(store, f"{PARENT}.addendum-8", addendum(8))
    bundle = sync.export_delta(owner=OWNER, since=0, everything=True, store=store)
    [sent] = [e for e in bundle["edges"] if e["type"] == "derives_from"]
    assert sent["origin"] == "auto:R3" and sent["evidence"].startswith("auto(R3): ")
    other = _open(tmp_path / "peer")
    try:
        out = sync.apply_delta(owner=OWNER, bundle=bundle, store=other)
        assert out["executed"], out
        [e] = edges_of(other, f"concept:doc.{PARENT}.addendum-8", "DERIVES_FROM")
        assert e["origin"] == "auto:R3"
        back = sync.export_delta(owner=OWNER, since=0, everything=True, store=other)
        assert [e["origin"] for e in back["edges"] if e["type"] == "derives_from"] == ["auto:R3"]
    finally:
        other.close()


def test_schema_v25_adds_origin_to_every_evidence_relation():
    assert es.SCHEMA_VERSION >= 25
    v25 = sorted(set(es.migration_statements(24)) - set(es.migration_statements(25)))
    assert v25 == sorted(f"ALTER TABLE {r} ADD origin STRING DEFAULT ''"
                         for r in es.EDGE_ORIGIN_RELS if r != "TYPED")
    assert set(es.EDGE_ORIGIN_RELS) == set(es.EDGE_EVIDENCE_RELS)
    for spec in es.rel_table_specs():
        assert ("origin" in spec["props"]) == (spec["label"] in es.EDGE_ORIGIN_RELS)
    assert not write_rules.is_auto("") and not write_rules.is_auto(None)
    assert write_rules.is_auto("auto:R2")


def test_an_old_store_gains_origin_and_its_edges_read_as_human(store, tmp_path):
    old = _open(tmp_path / "old")
    try:
        VincApp.write_ingest(app_for(old), {"owner": OWNER, "nodes": [
            {"id": "concept:a", "type": "concept", "title": "A"},
            {"id": "concept:b", "type": "concept", "title": "B"}], "edges": [
            {"from": "concept:a", "to": "concept:b", "type": "relates_to", "evidence": "old"}]})
        old.run("ALTER TABLE RELATED_TO DROP origin")
        old.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '24'")
    finally:
        old.close()
    old = _open(tmp_path / "old")
    try:
        rows = old.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
        assert rows[0]["v"] == str(es.SCHEMA_VERSION)
        rows = old.run("MATCH ()-[r:RELATED_TO]->() RETURN r.origin AS o, r.evidence AS e")
        assert [(r["o"], r["e"]) for r in rows] == [("", "old")]
        [e] = edges_of(old, "concept:a", "RELATED_TO")
        assert "origin" not in e and e["evidence"] == "old"
    finally:
        old.close()


def test_r4_is_quiet_in_an_empty_graph_and_for_records(store):
    res = ingest(store, [{"id": "concept:first", "type": "concept", "title": "First"}])
    assert "unconnected" not in res
    res = ingest(store, [{"id": "record:note", "type": "record", "title": "Note"}])
    assert "unconnected" not in res and not [w for w in res["warnings"] if "not connected" in w]


def test_r4_caps_the_tie_lookups_on_a_large_unconnected_write(store):
    ingest(store, [{"id": "concept:existing", "type": "concept", "title": "Existing"}])
    n = write_rules.UNCONNECTED_LIMIT + 3
    res = ingest(store, [{"id": f"concept:bulk-{i:02d}", "type": "concept", "title": f"Bulk {i}"}
                         for i in range(n)])
    assert len(res["unconnected"]) == n
    assert sum(w.endswith("is not connected to anything") or "is not connected to anything:" in w
               for w in res["warnings"]) == write_rules.UNCONNECTED_LIMIT
    assert any(w.startswith("3 more new nodes are not connected") for w in res["warnings"])


def seed_starter_pack(st):
    pack = json.loads(DEFAULT_PACK.read_text(encoding="utf-8"))
    status, res = app_for(st)._ingest_pack({"owner": OWNER, "pack": pack})
    assert status == 200 and res["executed"] and not res.get("partial"), res
    return len(pack["fragment"]["nodes"])


FIRST_DECISION = (
    [{"id": "concept:balcony-tomato-bed", "type": "concept", "title": "Balcony tomato bed",
      "domain": "garden", "one_liner": "The planter setup for the balcony tomatoes.",
      "props": {"source": "owner, 2026-11-27"}},
     {"id": "decision:grow-tomatoes-in-a-raised-bed", "type": "decision",
      "title": "Grow the tomatoes in a raised bed", "domain": "garden",
      "props": {"decided_by": "owner", "source": "owner, 2026-11-27: said so in chat",
                "why": "Drainage is better and the balcony floor stays dry.",
                "valid_from": "2026-11-27"}}],
    [{"from": "decision:grow-tomatoes-in-a-raised-bed", "to": "concept:balcony-tomato-bed",
      "type": "about", "evidence": "The decision is about the bed."}])

FIRST_RECORD = (
    [{"id": "concept:balcony-garden", "type": "concept", "title": "Balcony garden",
      "domain": "garden", "one_liner": "The plants on the balcony.",
      "props": {"source": "owner, 2026-11-27"}},
     {"id": "record:tomatoes-need-six-hours-of-sun", "type": "record",
      "title": "Tomatoes need six hours of sun", "domain": "garden", "valid_from": "2026-11-27",
      "props": {"source": "owner, 2026-11-27: read it in a book"}}],
    [{"from": "record:tomatoes-need-six-hours-of-sun", "to": "concept:balcony-garden",
      "type": "relates_to", "evidence": "The record is about the garden."}])


@pytest.mark.parametrize("payload", [FIRST_DECISION, FIRST_RECORD], ids=["decision", "record"])
def test_r4_the_first_write_in_a_space_with_only_the_starter_pack_has_no_warnings(store, payload):
    assert seed_starter_pack(store) > 0
    nodes, edges = payload
    res = ingest(store, nodes, edges)
    assert res["warnings"] == []
    assert "unconnected" not in res


def test_r4_after_a_first_write_a_second_pair_tied_to_nothing_is_an_island(store):
    seed_starter_pack(store)
    ingest(store, *FIRST_DECISION)
    nodes, edges = FIRST_RECORD
    res = ingest(store, nodes, edges)
    assert any("connect only to each other" in w for w in res["warnings"])


@pytest.mark.parametrize("domain", ["agent", "agent/release", "vinc/agent", "vinc/agent/roles",
                                    "governance/profiles", "governance/profiles/jobs"])
def test_r4_nodes_in_the_starter_topics_are_not_other_nodes(store, domain):
    ingest(store, [{"id": "concept:starter-node", "type": "concept", "title": "Starter node",
                    "domain": domain, "tags": ["t"]}])
    res = ingest(store, [{"id": "concept:alone", "type": "concept", "title": "Alone",
                          "domain": "x/y", "tags": ["t"]}])
    assert "unconnected" not in res
    assert not [w for w in res["warnings"] if "not connected" in w]


@pytest.mark.parametrize("domain", ["agents", "vinc/agentic", "vinc", "governance",
                                    "governance/profiles-old", "x/agent"])
def test_r4_a_node_in_a_lookalike_topic_is_still_another_node(store, domain):
    ingest(store, [{"id": "concept:lookalike", "type": "concept", "title": "Lookalike",
                    "domain": domain, "tags": ["t"]}])
    res = ingest(store, [{"id": "concept:alone", "type": "concept", "title": "Alone",
                          "domain": "x/y", "tags": ["t"]}])
    assert res["unconnected"][0]["id"] == "concept:alone"


@pytest.mark.parametrize("kind", ["decision", "record"])
def test_r4_starter_topics_hold_every_node_type_without_counting(store, kind):
    node = {"id": f"{kind}:starter-{kind}", "type": kind, "title": "Starter", "domain": "vinc/agent",
            "props": {"source": "x"}}
    ingest(store, [node])
    res = ingest(store, [{"id": "concept:alone", "type": "concept", "title": "Alone"}])
    assert "unconnected" not in res


def test_r4_a_node_without_a_topic_is_another_node(store):
    ingest(store, [{"id": "concept:untopiced", "type": "concept", "title": "Untopiced"}])
    res = ingest(store, [{"id": "concept:alone", "type": "concept", "title": "Alone"}])
    assert res["unconnected"][0]["id"] == "concept:alone"


@pytest.mark.parametrize("with_starters", [False, True], ids=["user-only", "with-starter-pack"])
@pytest.mark.parametrize("payload", [FIRST_DECISION, FIRST_RECORD], ids=["decision", "record"])
def test_r4_one_user_node_keeps_the_island_warning_for_a_pair_tied_to_nothing(
        store, with_starters, payload):
    if with_starters:
        seed_starter_pack(store)
    ingest(store, [{"id": "concept:my-first-note", "type": "concept", "title": "My first note",
                    "domain": "garden", "tags": ["t"]}])
    nodes, edges = payload
    res = ingest(store, nodes, edges)
    assert any("connect only to each other" in w and "form an island" in w for w in res["warnings"])
    row = res["unconnected"][0]
    assert row["batch"] == sorted(n["id"] for n in nodes)
    assert [t["id"] for t in row["suggest_ties"]] == ["concept:my-first-note"]
    assert row["suggest_ties"][0]["reason"] == "written_before"
    assert "concept:my-first-note" in (row["suggest_ties"][0]["edge"]["from"], row["suggest_ties"][0]["edge"]["to"])


@pytest.mark.parametrize("with_starters", [False, True], ids=["user-only", "with-starter-pack"])
def test_r4_one_user_node_keeps_the_warning_for_an_unlinked_concept_and_record(store, with_starters):
    if with_starters:
        seed_starter_pack(store)
    ingest(store, [{"id": "concept:my-first-note", "type": "concept", "title": "My first note",
                    "domain": "garden", "tags": ["t"]}])
    nodes, _ = FIRST_RECORD
    res = ingest(store, nodes)
    assert any(w.startswith("concept:balcony-garden is not connected") for w in res["warnings"])
    assert res["unconnected"][0]["id"] == "concept:balcony-garden"


def test_r4_a_profile_node_beside_the_starter_pack_does_not_make_a_first_write_an_island(store):
    seed_starter_pack(store)
    ingest(store, [{"id": "concept:profile-gardening", "type": "concept", "title": "Profile gardening",
                    "domain": "governance/profiles", "props": {"source": "fixture"}}])
    nodes, edges = FIRST_DECISION
    res = ingest(store, nodes, edges)
    assert "unconnected" not in res
    assert not [w for w in res["warnings"] if "island" in w or "not connected" in w]


PROFILE_NODE = {"id": "concept:profile-gardening", "type": "concept", "title": "Profile gardening",
                "domain": "governance/profiles", "props": {"applies_to": "garden", "source": "fixture"}}


@pytest.mark.parametrize("payload", [FIRST_DECISION, FIRST_RECORD], ids=["decision", "record"])
def test_the_first_write_into_a_new_topic_in_a_space_with_the_pack_and_a_profile_has_no_warnings(store, payload):
    seed_starter_pack(store)
    ingest(store, [PROFILE_NODE])
    nodes, edges = payload
    res = ingest(store, nodes, edges)
    assert res["warnings"] == []
    assert "topic_hints" not in res and "unconnected" not in res


def test_a_second_new_topic_after_a_user_topic_still_names_its_neighbours_and_not_the_profile_topic(store):
    seed_starter_pack(store)
    ingest(store, [PROFILE_NODE])
    ingest(store, *FIRST_DECISION)
    res = ingest(store, [{"id": "concept:bread", "type": "concept", "title": "Bread", "domain": "gardening",
                          "tags": ["t"]}])
    assert res["topic_hints"] == [{"topic": "gardening", "nearest": ["garden"]}]


@pytest.mark.parametrize("domain", ["agent", "agent/release", "vinc/agent", "vinc/agent/roles",
                                    "governance/profiles", "governance/profiles/jobs", "garden",
                                    "agents", "governance", "governance/profiles-old", "x/agent", "", None])
def test_one_predicate_decides_the_island_rule_and_the_topic_hints(store, domain):
    from api import space_profile, write_hints
    node = {"id": "concept:probe", "type": "concept", "title": "Probe", "tags": ["t"]}
    ingest(store, [{**node, **({"domain": domain} if domain else {})}])
    starter = space_profile.is_starter_topic(domain)
    assert write_rules._has_others(store, OWNER, []) is (not starter)
    kept = write_hints.topics_before(store, OWNER)
    assert (domain in kept) is (bool(domain) and not starter)
    assert write_hints.topic_hints([{**node, "id": "concept:next", "domain": domain or ""}],
                                   {"concept:next": "concept"}, {"elsewhere"}) == (
        [] if starter or not domain else [{"topic": domain, "nearest": ["elsewhere"]}])


def test_the_topic_a_profile_sits_in_is_not_a_top_level_topic_for_document_ids(store):
    seed_starter_pack(store)
    ingest(store, [PROFILE_NODE])
    res = put(store, "notes.weekly-sync", "Weekly sync")
    assert not [w for w in res.get("warnings", []) if "[S9]" in w]


PEOPLE = (("concept:person-ana-souza", "Ana Souza"), ("concept:person-elena-varga", "Elena Varga"),
          ("concept:person-grace-liu", "Grace Liu"))

SAME_TITLE_EDGE = {"from": "concept:doc.maya-chen", "to": "concept:person-maya-chen",
                   "type": "relates_to", "evidence": "same title"}


def people(st, *extra):
    ingest(st, [{"id": i, "type": "concept", "title": t, "domain": "people/team", "tags": ["person"]}
                for i, t in PEOPLE] + list(extra))


def maya(nid="concept:person-maya-chen", title="Maya Chen"):
    return {"id": nid, "type": "concept", "title": title, "domain": "people/alumni"}


def first_ties(res):
    [row] = res["unconnected"]
    return [s["id"] for s in row["suggest_ties"]]


@pytest.mark.parametrize("title,text", [
    ("Maya Chen", None),
    ("maya-chen.md", "# Maya Chen\n\nDesigner on the sync team.\n"),
])
def test_r4_a_document_is_offered_the_node_with_its_title_first(store, title, text):
    people(store, maya())
    res = put(store, "maya-chen", title, text, topic="people/team")
    assert first_ties(res)[0] == "concept:person-maya-chen"
    assert res["unconnected"][0]["suggest_ties"][0]["reason"] == "same_title"
    assert res["suggested_edges"] == [SAME_TITLE_EDGE]
    [w] = [w for w in res["warnings"] if w.startswith("concept:doc.maya-chen is not connected")]
    assert '"concept:person-maya-chen"' in w and "as is" in w
    again = ingest(store, [], res["suggested_edges"])
    assert again["merged"]["edges"]["created"] == 1
    assert [e["to"] for e in edges_of(store, "concept:doc.maya-chen", "RELATED_TO")] == [
        "concept:person-maya-chen"]


def test_r4_without_a_same_title_node_the_ties_are_unchanged(store):
    people(store, maya("concept:person-ravi-iyer", "Ravi Iyer"))
    res = put(store, "maya-chen", "Maya Chen", topic="people/team")
    assert first_ties(res) == [i for i, _ in PEOPLE]
    assert {s["reason"] for s in res["unconnected"][0]["suggest_ties"]} == {"same_domain"}
    assert "suggested_edges" not in res
    from api.ties import suggest_ties
    out = suggest_ties(owner=OWNER, node="concept:doc.maya-chen", store=store)
    assert [(s["id"], s["score"], s["signals"]["title"]) for s in out["suggestions"]] == [
        (i, 1.0, 0.0) for i, _ in PEOPLE]


def test_r4_a_rejected_merge_pair_is_not_offered_by_its_title(store):
    from api.merge_candidates import reject_merge_pair
    people(store, maya(), maya("concept:maya-chen-notes"))
    assert reject_merge_pair(owner=OWNER, a_id="concept:doc.maya-chen",
                             b_id="concept:person-maya-chen", store=store)["executed"]
    res = put(store, "maya-chen", "Maya Chen", topic="people/team")
    ties = first_ties(res)
    assert ties[0] == "concept:maya-chen-notes" and "concept:person-maya-chen" not in ties
    assert res["suggested_edges"] == [{**SAME_TITLE_EDGE, "to": "concept:maya-chen-notes"}]


def test_suggest_ties_ranks_a_same_title_concept_first(store):
    from api.ties import suggest_ties
    people(store, maya(), {"id": "concept:maya", "type": "concept", "title": "Maya Chen",
                           "domain": "people/team", "tags": ["person"]})
    out = suggest_ties(owner=OWNER, node="concept:maya", store=store)
    top = out["suggestions"][0]
    assert top["id"] == "concept:person-maya-chen" and top["reason"] == "same_title"
    assert top["title_match"] == "exact_title" and "title" in out["formula"]
