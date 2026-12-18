from __future__ import annotations

import json
import os
import types

import pytest

from api import fragment, graphmd, space_policy, space_shape
from api.server import VincApp
from store import pkns
from store.backend import open_store
from store.config import load_config

OWNER = "user:shape-test"
GOOD = {"decided_by": "owner", "source": "owner said so", "valid_from": "2026-11-26", "why": "it is cheaper"}


def open_at(path):
    st = open_store(load_config({"data_dir": str(path), "embedding_dim": 4}))
    assert st is not None
    st.provision(dim=4)
    return st


@pytest.fixture(params=["0", "1"])
def env(request):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND")
    before = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded")
    space_policy._CACHE.clear()
    try:
        yield request.param
    finally:
        space_policy._CACHE.clear()
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture
def store(env, tmp_path):
    st = open_at(tmp_path / "db")
    try:
        yield st
    finally:
        st.close()


def app_for(st):
    class Jobs:
        def run_sync(self, name, fn):
            return fn()
    app = object.__new__(VincApp)
    app.store, app.jobs = st, Jobs()
    return app


def ingest(st, nodes, edges=()):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, "nodes": list(nodes), "edges": list(edges)})
    assert status == 200 and res["executed"] is True, res
    return res


def shape_lines(res):
    return [w for w in res["warnings"] if w.startswith(("[S", "[shape]")) or "[S3]" in w]


def concept(nid, title="C", **props):
    return {"id": nid, "type": "concept", "title": title, "props": {"source": "x", **props}}


def decision(nid, **props):
    return {"id": nid, "type": "decision", "title": "D", "props": props}


def about(src, dst):
    return {"from": src, "to": dst, "type": "about"}


def policy(**props):
    return concept(space_policy.POLICY_ID, "Space policy", **props)


class TestAuthoredWrites:
    def test_a_decision_without_why_warns_and_the_write_is_not_partial(self, store):
        ingest(store, [concept("concept:subject")])
        res = ingest(store, [decision("decision:use-x", **{**GOOD, "why": ""})], [about("decision:use-x", "concept:subject")])
        assert any(w.startswith("[S2] decision:use-x:") for w in res["warnings"])
        assert "partial" not in res
        assert res["merged"]["nodes"]["created"] == 1
        assert res["stored"][0]["props"]["why"] == ""

    def test_a_validity_word_status_on_a_single_fresh_write_warns(self, store):
        res = ingest(store, [{"id": "record:one", "type": "record", "title": "R",
                              "props": {"source": "x", "status": "retired"}}])
        (line,) = [w for w in res["warnings"] if w.startswith("[S7]")]
        assert "props.status" in line and "valid_until column" in line and "partial" not in res

    def test_active_false_on_a_role_write_gives_no_s7_and_on_a_concept_it_still_does(self, store):
        role = {"id": "concept:agent-reader", "type": "concept", "title": "Reader", "domain": "vinc/agent/roles",
                "props": {"mission": "Answer one question.", "tier": "verify", "rung": "fast", "never": ["write"],
                          "person_only": [], "active": False, "status": "proposed"}}
        res = ingest(store, [role])
        assert [w for w in res["warnings"] if "[S7]" in w] == [] and "partial" not in res
        again = ingest(store, [{**role, "props": {**role["props"], "retired_on": "2026-11-20"}}])
        (line,) = [w for w in again["warnings"] if w.startswith("[S7]")]
        assert "props.retired_on" in line and "props.active" not in line
        res = ingest(store, [concept("concept:reader-note", active=False)])
        (line,) = [w for w in res["warnings"] if w.startswith("[S7]")]
        assert line.startswith("[S7] concept:reader-note:") and "props.active" in line

    def test_status_retired_on_a_role_write_gets_s7_naming_props_status_and_proposed_does_not(self, store):
        role = {"id": "concept:agent-reader", "type": "concept", "title": "Reader", "domain": "vinc/agent/roles",
                "props": {"mission": "Answer one question.", "tier": "verify", "rung": "fast", "never": ["write"],
                          "person_only": [], "active": False, "status": "proposed"}}
        assert [w for w in ingest(store, [role])["warnings"] if "[S7]" in w] == []
        res = ingest(store, [{**role, "props": {**role["props"], "status": "retired"}}])
        (line,) = [w for w in res["warnings"] if w.startswith("[S7]")]
        assert line.startswith("[S7] concept:agent-reader:") and "props.status" in line
        assert "props.active" not in line and "use the valid_until column to retire it and drop the key" in line

    def test_a_role_closed_by_valid_until_on_write_gets_no_shape_line_and_no_unknown_key_line(self, store):
        role = {"id": "concept:agent-reader", "type": "concept", "title": "Reader", "domain": "vinc/agent/roles",
                "valid_from": "2026-01-01", "valid_until": "2026-11-20",
                "props": {"mission": "Answer one question.", "tier": "verify", "rung": "fast", "never": ["write"],
                          "person_only": [], "valid_until": "2026-11-20"}}
        res = ingest(store, [role])
        assert shape_lines(res) == [] and not [w for w in res["warnings"] if "valid_until" in w]

    def test_a_progress_status_on_a_single_fresh_write_does_not_warn(self, store):
        for i, note in enumerate(("done; approved by the owner", "proposal, pending", "owner confirmed")):
            res = ingest(store, [{"id": f"record:note{i}", "type": "record", "title": "R",
                                  "props": {"source": "x", "status": note}}])
            assert shape_lines(res) == [], note

    def test_a_paragraph_value_record_is_quiet_until_s5_is_turned_on(self, store):
        node = {"id": "record:paragraph", "type": "record", "title": "R",
                "props": {"source": "x", "scope": "KO reduced corpus", "value": "recall rose from 0.41 to 0.47 " * 12}}
        assert shape_lines(ingest(store, [node])) == []
        ingest(store, [policy(lint={"S5": "warn"})])
        assert [w for w in shape_lines(ingest(store, [node])) if w.startswith("[S5] record:paragraph")]

    def test_a_number_without_value_type_warns_by_default_as_s12(self, store):
        node = {"id": "record:number", "type": "record", "title": "R", "valid_from": "2026-01-01",
                "props": {"source": "x", "entity": "e", "predicate": "p", "scope": "s", "value": 3}}
        assert [w for w in shape_lines(ingest(store, [node])) if w.startswith("[S12] record:number")]

    def test_a_clean_decision_gets_no_shape_line(self, store):
        ingest(store, [concept("concept:subject")])
        res = ingest(store, [decision("decision:use-y", **GOOD)], [about("decision:use-y", "concept:subject")])
        assert shape_lines(res) == []

    def test_many_violations_still_leave_partial_off(self, store):
        nodes = [{"id": f"record:r{i}", "type": "record", "title": "R", "props": {"source": "x", "active": False}}
                 for i in range(30)]
        res = ingest(store, nodes)
        lines = shape_lines(res)
        assert 0 < len(lines) <= space_shape.PER_CALL
        assert lines[-1].startswith("[shape]")
        assert "partial" not in res and res["merged"]["nodes"]["created"] == 30

    def test_a_dropped_node_still_sets_partial(self, store):
        res = ingest(store, [{"id": "record:ok", "type": "record", "title": "R", "props": {"active": False}},
                             {"id": "record:big", "type": "record", "title": "R",
                              "props": {"body": "x" * (600 * 1024)}}])
        assert res.get("partial") is True
        assert any(w.startswith("[S7] record:ok") for w in res["warnings"])

    def test_a_policy_with_only_booleans_reads_as_before(self, store):
        ingest(store, [policy(**{space_policy.DECISIONS_NEED_PERSON_SOURCE: False})])
        assert space_policy.read(store, OWNER) == {space_policy.DECISIONS_NEED_PERSON_SOURCE: False,
                                                   space_policy.AUTO_R2_SOURCE_NAMES_DOC: False,
                                                   space_policy.AUTO_R3_ADDENDUM_UNTIED: False}
        assert space_policy.shape(store, OWNER) == ({}, ())

    def test_the_policy_is_read_for_lint_and_deciders(self, store):
        ingest(store, [policy(lint={"S2": "off", "S99": "off", "S6": "refuse"}, deciders=["owner", 4])])
        assert space_policy.shape(store, OWNER) == ({"S2": "off"}, ("owner",))

    def test_a_listed_decider_rule_warns_about_session(self, store):
        ingest(store, [policy(deciders=["owner"]), concept("concept:subject")])
        res = ingest(store, [decision("decision:use-z", **{**GOOD, "decided_by": "session"})],
                     [about("decision:use-z", "concept:subject")])
        assert [w for w in shape_lines(res) if w.startswith("[S1]")]

    def test_one_rule_off_leaves_the_others(self, store):
        ingest(store, [policy(lint={"S2": "off"})])
        res = ingest(store, [{"id": "record:a", "type": "record", "title": "R", "props": {"active": False}},
                             decision("decision:no-why", decided_by="owner")])
        starts = {w[:4] for w in shape_lines(res)}
        assert "[S7]" in starts and "[S2]" not in starts

    def test_all_lint_off_is_heard_within_the_cache_window(self, store, monkeypatch):
        clock = [1000.0]
        monkeypatch.setattr(space_policy, "time", types.SimpleNamespace(monotonic=lambda: clock[0]))
        node = {"id": "record:a", "type": "record", "title": "R", "props": {"active": False}}
        assert shape_lines(ingest(store, [node]))
        ingest(store, [policy(lint={"*": "off"})])
        assert shape_lines(ingest(store, [node])) == []
        store.run("MATCH (n:Concept) WHERE n.concept_id = $k SET n.props = $p",
                  {"k": pkns.key(OWNER, space_policy.POLICY_ID), "p": json.dumps({})})
        clock[0] += 29
        assert shape_lines(ingest(store, [node])) == []
        clock[0] += 2
        assert shape_lines(ingest(store, [node]))

    def test_a_long_id_is_blamed_only_when_the_node_is_created(self, store):
        nid = "record:" + "a" * 81
        node = {"id": nid, "type": "record", "title": "R", "props": {"source": "x"}}
        assert [w for w in shape_lines(ingest(store, [node])) if w.startswith("[S8]")]
        assert shape_lines(ingest(store, [node])) == []

    def test_props_patch_is_judged_on_the_props_that_will_be_stored(self, store):
        ingest(store, [decision("decision:p", **GOOD), concept("concept:subject")], [about("decision:p", "concept:subject")])
        rev = store.run("MATCH (n:Decision) WHERE n.decision_id = $id RETURN n.rev AS rev",
                        {"id": pkns.key(OWNER, "decision:p")})[0]["rev"]
        res = ingest(store, [{"id": "decision:p", "type": "decision", "expected_rev": rev,
                              "props_patch": {"valid_until": "2026-12-01"}}])
        assert shape_lines(res) == []
        assert res["stored"][0]["props"]["why"] == "it is cheaper"


class TestSubjects:
    def mirror(self, store):
        ingest(store, [concept("concept:doc.product.launch", "Launch doc")])

    def test_a_mirror_only_decision_is_an_orphan_and_no_ready_edge_is_offered(self, store):
        self.mirror(store)
        res = ingest(store, [concept("concept:launch", "Launch"), decision("decision:ship-it", **GOOD)],
                     [about("decision:ship-it", "concept:doc.product.launch")])
        (line,) = [w for w in res["warnings"] if "[S3]" in w]
        assert "concept:doc.product.launch" in line and "vinc_search" in line and "vinc_decide" in line
        assert "as is" not in line and "edges item" not in line and "concept:launch" not in line
        assert "suggested_edges" not in res
        assert "partial" not in res

    def test_a_decision_about_only_another_decision_is_an_orphan(self, store):
        ingest(store, [concept("concept:subject"), decision("decision:first", **GOOD)],
               [about("decision:first", "concept:subject")])
        res = ingest(store, [decision("decision:second", **GOOD)], [about("decision:second", "decision:first")])
        assert [w for w in res["warnings"] if "[S3]" in w and "1 decision(s)" in w]

    def test_a_concept_target_beside_a_mirror_passes(self, store):
        self.mirror(store)
        ingest(store, [concept("concept:launch", "Launch")])
        res = ingest(store, [decision("decision:ship-it", **GOOD)],
                     [about("decision:ship-it", "concept:doc.product.launch"), about("decision:ship-it", "concept:launch")])
        assert not [w for w in res["warnings"] if "[S3]" in w or "about" in w and "no 'about'" in w]

    def test_a_decision_with_no_about_keeps_its_old_line(self, store):
        res = ingest(store, [decision("decision:lonely", **GOOD)])
        assert [w for w in res["warnings"] if w.startswith("decision:lonely has no 'about' edge")]
        assert not [w for w in res["warnings"] if "[S3]" in w]

    def test_s3_off_restores_the_old_judgement(self, store):
        ingest(store, [policy(lint={"S3": "off"})])
        self.mirror(store)
        res = ingest(store, [decision("decision:ship-it", **GOOD)], [about("decision:ship-it", "concept:doc.product.launch")])
        assert not [w for w in res["warnings"] if "[S3]" in w or "no 'about'" in w]

    def test_about_target_never_offers_a_document_mirror(self, store):
        mirror = "concept:doc.product.launch"
        types = {"decision:d": "decision"}
        rules = {"auto_rules": [{"from": "decision:d", "to": mirror, "type": "about", "state": "suggested"}]}
        assert fragment._about_target(store, "decision:d", types, OWNER, rules) is None
        types["concept:real"] = "concept"
        assert fragment._about_target(store, "decision:d", types, OWNER, rules) == "concept:real"
        assert fragment._about_target(store, "decision:d", types, OWNER, None) == "concept:real"

    def test_a_non_mirror_auto_rule_suggestion_is_still_first(self, store):
        types = {"decision:d": "decision", "concept:real": "concept"}
        rules = {"auto_rules": [{"from": "decision:d", "to": "concept:chosen", "type": "about", "state": "suggested"}]}
        assert fragment._about_target(store, "decision:d", types, OWNER, rules) == "concept:chosen"


class TestIslands:
    def test_a_concept_that_only_summarises_a_document_is_an_island(self, store):
        ingest(store, [concept("concept:doc.product.launch", "Launch doc")])
        res = ingest(store, [concept("concept:launch-summary", "Launch summary")],
                     [{"from": "concept:launch-summary", "to": "concept:doc.product.launch", "type": "derives_from"}])
        assert [w for w in res["warnings"] if w.startswith("[S11] concept:launch-summary")]
        assert "partial" not in res

    def test_a_second_neighbour_removes_it(self, store):
        ingest(store, [concept("concept:doc.product.launch", "Launch doc"), concept("concept:other", "Other")])
        res = ingest(store, [concept("concept:launch-summary", "Launch summary")],
                     [{"from": "concept:launch-summary", "to": "concept:doc.product.launch", "type": "derives_from"},
                      {"from": "concept:launch-summary", "to": "concept:other", "type": "relates_to"}])
        assert not [w for w in res["warnings"] if "[S11]" in w]


class TestSupersedes:
    def test_the_existing_warning_is_the_s10_check(self, store):
        ingest(store, [concept("concept:subject"), decision("decision:old", **GOOD), decision("decision:new", **GOOD)],
               [about("decision:old", "concept:subject"), about("decision:new", "concept:subject")])
        edge = {"from": "decision:new", "to": "decision:old", "type": "supersedes", "evidence": "replaced"}
        res = ingest(store, [], [edge])
        assert [w for w in res["warnings"] if "supersedes decision:new" in w and "valid_until" in w]

    def test_lint_cannot_switch_it_off(self, store):
        ingest(store, [policy(lint={"S10": "off"})])
        assert space_policy.shape(store, OWNER) == ({}, ())
        ingest(store, [concept("concept:subject"), decision("decision:old", **GOOD), decision("decision:new", **GOOD)],
               [about("decision:old", "concept:subject"), about("decision:new", "concept:subject")])
        edge = {"from": "decision:new", "to": "decision:old", "type": "supersedes", "evidence": "replaced"}
        res = ingest(store, [], [edge])
        assert [w for w in res["warnings"] if "supersedes decision:new" in w and "valid_until" in w]

    def test_a_closed_old_node_passes(self, store):
        ingest(store, [concept("concept:subject"), decision("decision:old", **GOOD, valid_until="2026-11-27"),
                       decision("decision:new", **{**GOOD, "valid_from": "2026-11-27"})],
               [about("decision:old", "concept:subject"), about("decision:new", "concept:subject")])
        edge = {"from": "decision:new", "to": "decision:old", "type": "supersedes", "evidence": "replaced"}
        res = ingest(store, [], [edge])
        assert not [w for w in res["warnings"] if "supersedes decision:new" in w]


class TestDocuments:
    def put(self, st, doc_id, **extra):
        body = {"owner": OWNER, "title": "T", "text": "# T\n\nbody\n", **extra}
        if doc_id:
            body["id"] = doc_id
        status, res = VincApp.write_doc_put(app_for(st), body)
        assert status == 200 and res["executed"] is True, res
        return res

    def topics(self, st):
        ingest(st, [{"id": "concept:p", "type": "concept", "title": "P", "domain": "product/x", "props": {"source": "x"}}])

    def test_a_new_document_with_a_bad_id_warns(self, store):
        self.topics(store)
        res = self.put(store, "vinc.plan.launch-2026-11-18")
        (line,) = [w for w in res["warnings"] if w.startswith("[S9]")]
        assert "not a top-level topic" in line and "2026-11-18" in line and "layer word" in line

    def test_a_good_id_a_generated_id_and_an_edit_pass(self, store):
        self.topics(store)
        assert not [w for w in self.put(store, "product.launch")["warnings"] if w.startswith("[S9]")]
        assert not [w for w in self.put(store, None)["warnings"] if w.startswith("[S9]")]
        first = self.put(store, "vinc.runbook")
        again = self.put(store, "vinc.runbook", text="# T\n\nchanged\n")
        assert any(w.startswith("[S9]") for w in first["warnings"])
        assert not any(w.startswith("[S9]") for w in again["warnings"])

    def test_a_topic_declared_in_the_conventions_topics_section_is_not_flagged(self, store):
        self.topics(store)
        text = "## Topics [this graph decides]\n- product: what Vinc does\n- design: how it looks\n"
        self.put(store, graphmd.conventions_doc_id(OWNER), text=text)
        assert not [w for w in self.put(store, "design.tokens")["warnings"] if w.startswith("[S9]")]
        assert [w for w in self.put(store, "vinc.tokens")["warnings"] if w.startswith("[S9]")]

    def test_a_space_without_a_conventions_document_does_not_scan_its_documents_on_every_put(self, store, monkeypatch):
        from api import docstore
        self.topics(store)
        calls = []
        real = docstore._unknown_doc
        monkeypatch.setattr(docstore, "_unknown_doc", lambda *a, **k: calls.append(a) or real(*a, **k))
        res = self.put(store, "vinc.runbook")
        assert [w for w in res["warnings"] if w.startswith("[S9]")]
        assert calls == []

    def test_s9_off_is_heard(self, store):
        self.topics(store)
        ingest(store, [policy(lint={"S9": "off"})])
        assert not [w for w in self.put(store, "vinc.runbook")["warnings"] if w.startswith("[S9]")]


class TestUnauthoredWritesAreUntouched:
    FRAGMENT = {"owner": OWNER,
                "nodes": [concept("concept:doc.product.launch", "Launch doc"),
                          {"id": "decision:" + "x" * 90, "type": "decision", "title": "D",
                           "props": {"decided_by": "session", "choice": "a", "active": False, "scope": "c",
                                     "pad": "z" * 2200}},
                          {"id": "record:vin-9-r", "type": "record", "title": "R", "valid_from": "2026-01-01",
                           "props": {"active": False, "value": 3, "scope": "s", "entity": "e", "predicate": "p"}},
                          concept("concept:launch-summary", "Summary")],
                "edges": [about("decision:" + "x" * 90, "concept:doc.product.launch"),
                          {"from": "concept:launch-summary", "to": "concept:doc.product.launch",
                           "type": "derives_from"}]}

    def run(self, tmp_path, name, **kw):
        st = open_at(tmp_path / name)
        try:
            space_policy._CACHE.clear()
            return json.dumps(fragment.merge_fragment(json.loads(json.dumps(self.FRAGMENT)), store=st, **kw),
                              sort_keys=True)
        finally:
            st.close()

    def boom(self, *a, **k):
        raise AssertionError("a shape check ran")

    @pytest.mark.parametrize("kw", [{}, {"authored": False}, {"authored": True, "token_import": True},
                                    {"authored": False, "read_back": True}])
    @pytest.mark.slow
    def test_results_are_byte_identical_with_or_without_the_checks(self, env, tmp_path, monkeypatch, kw):
        with_checks = self.run(tmp_path, "a", **kw)
        for target in (space_shape, fragment):
            for name in ("node_hits", "render", "island_hit", "_island_hits", "_shape_warnings", "subject_gap"):
                if hasattr(target, name):
                    monkeypatch.setattr(target, name, self.boom)
        monkeypatch.setattr(space_policy, "shape", self.boom)
        without = self.run(tmp_path, "b", **kw)
        assert with_checks == without
        assert "[S" not in with_checks

    def test_the_same_fragment_authored_does_warn(self, env, tmp_path):
        res = json.loads(self.run(tmp_path, "c", authored=True, read_back=True))
        tags = {w[:4] for w in res["warnings"] if w.startswith("[S")}
        assert {"[S2]", "[S3]", "[S4]", "[S12", "[S7]", "[S8]", "[S11"} <= tags
        assert "[S5]" not in tags
        assert "[S1]" not in tags
        assert [w for w in res["warnings"] if w.startswith("[shape] decision:") and "more shape warnings" in w]
        assert "partial" not in res


class CountingStore:
    def __init__(self):
        self.queries = []

    def run(self, query, params=None):
        self.queries.append(query)
        if "count(*)" in query:
            return [{"c": 1}]
        if "AS d, c.concept_id AS c" in query:
            return [{"d": key, "c": "concept:doc.x"} for key in params["ids"]]
        return []


class TestOrphanJudgementIsBatched:
    def test_one_query_for_the_about_targets_of_every_decision_in_the_call(self, env):
        store = CountingStore()
        types = {f"decision:d{i}": "decision" for i in range(40)}
        hits, warnings = [], []
        fragment._warn_orphan_decisions(store, types, warnings, owner=OWNER, hits=hits)
        assert len([q for q in store.queries if "AS d, c.concept_id AS c" in q]) == 1
        assert sorted(h.node for h in hits) == sorted(types) and all(h.rule == "S3" for h in hits)

    def test_large_calls_are_chunked_not_per_decision(self, env):
        store = CountingStore()
        fragment._about_concepts(store, OWNER, [f"decision:d{i}" for i in range(1200)])
        assert len(store.queries) == 3

    def test_the_old_judgement_adds_no_query_when_s3_is_off(self, env):
        store = CountingStore()
        types = {f"decision:d{i}": "decision" for i in range(5)}
        fragment._warn_orphan_decisions(store, types, [], owner=OWNER, hits=None)
        assert not [q for q in store.queries if "AS d, c.concept_id AS c" in q]
