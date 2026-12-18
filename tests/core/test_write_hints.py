from __future__ import annotations

from api.server import VincApp
from tests.core.test_first_contact_store import OWNER, app_for, ingest, store  # noqa: F401
from tests.core.test_starters_store import pack_nodes


def node(nid, title, domain="work", kind="concept"):
    typed = {"types": ["organization"]} if kind == "entity" else {}
    return {"id": nid, "type": kind, "title": title, "domain": domain, **typed}


def topic_lines(res):
    return [w for w in res["warnings"] if w.startswith("new topic ")]


def duplicate_lines(res):
    return [w for w in res["warnings"] if "looks like the existing" in w]


def test_a_new_topic_names_the_nearest_existing_topics(store):
    ingest(store, [node("concept:standup", "Standup", "work/meetings"),
                   node("concept:roadmap", "Roadmap", "work"),
                   node("concept:bread", "Bread", "cooking"),
                   node("concept:tax", "Tax", "tax")])
    res = ingest(store, [node("concept:retro", "Retro", "meetings"),
                         node("concept:review", "Review", "meetings")])
    assert res["topic_hints"] == [{"topic": "meetings",
                                   "nearest": ["work/meetings", "cooking", "tax"]}]
    assert topic_lines(res) == [
        "new topic `meetings` created; existing topics nearby: `work/meetings`, `cooking`, "
        "`tax`. Reuse one if it is the same subject (vinc_domains lists them)."]
    assert res["merged"]["nodes"] == {"created": 2, "matched": 0}
    assert "partial" not in res


def test_a_reused_topic_gets_no_hint(store):
    ingest(store, [node("concept:standup", "Standup", "work/meetings")])
    res = ingest(store, [node("concept:retro", "Retro", "work/meetings")])
    assert "topic_hints" not in res and topic_lines(res) == []


def test_the_first_topic_of_an_empty_graph_gets_no_hint(store):
    res = ingest(store, [node("concept:retro", "Retro", "meetings")])
    assert "topic_hints" not in res and topic_lines(res) == []


def test_starter_topics_do_not_count_as_existing_topics(store):
    ingest(store, pack_nodes())
    res = ingest(store, [node("concept:retro", "Retro", "meetings")])
    assert "topic_hints" not in res and topic_lines(res) == []


def test_a_new_node_with_the_title_of_an_existing_node_is_named(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    res = ingest(store, [node("concept:hearth-app", "hearth.")])
    assert res["possible_duplicates"] == [{"id": "concept:hearth-app",
                                           "existing_id": "concept:hearth", "title": "Hearth"}]
    assert duplicate_lines(res) == [
        "`concept:hearth-app` looks like the existing `concept:hearth`; reuse that id or merge "
        "with vinc_merge_nodes."]
    assert res["merged"]["nodes"] == {"created": 1, "matched": 0}
    assert "partial" not in res


def test_a_close_title_is_named_and_an_unrelated_one_is_not(store):
    ingest(store, [node("concept:hearth", "Hearth"), node("concept:pay", "Payment retry policy")])
    res = ingest(store, [node("concept:hearth-app", "Hearth app"),
                         node("concept:menu", "Dinner menu")])
    assert res["possible_duplicates"] == [{"id": "concept:hearth-app",
                                           "existing_id": "concept:hearth", "title": "Hearth"}]


def test_a_pair_the_owner_rejected_as_different_is_not_named(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    status, res = VincApp.write_merge_reject(app_for(store), {
        "owner": OWNER, "a": "concept:hearth", "b": "concept:hearth-app", "note": "different"})
    assert status == 200 and res["executed"] is True, res
    res = ingest(store, [node("concept:hearth-app", "Hearth")])
    assert "possible_duplicates" not in res and duplicate_lines(res) == []


def test_a_node_that_supersedes_the_match_in_the_same_call_is_not_named(store):
    ingest(store, [node("decision:pay", "Retry payments nightly", kind="decision")])
    res = ingest(store, [node("decision:pay-v2", "Retry payments nightly", kind="decision")],
                 [{"from": "decision:pay-v2", "to": "decision:pay", "type": "supersedes",
                   "evidence": "the nightly retry moved to a new rule"}])
    assert "possible_duplicates" not in res


def test_another_kind_with_the_same_title_is_not_a_duplicate(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    res = ingest(store, [node("decision:hearth", "Hearth")])
    assert "possible_duplicates" not in res and duplicate_lines(res) == []


def test_nodes_created_in_the_same_call_are_not_duplicates_of_each_other(store):
    res = ingest(store, [node("concept:a", "Hearth"), node("concept:b", "Hearth")])
    assert "possible_duplicates" not in res


def test_an_update_to_an_existing_id_never_gets_a_duplicate_hint(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    ingest(store, [node("concept:hearth-copy", "Hearth")])
    res = ingest(store, [{**node("concept:hearth-copy", "Hearth"), "one_liner": "changed"}])
    assert res["merged"]["nodes"] == {"created": 0, "matched": 1}
    assert "possible_duplicates" not in res and duplicate_lines(res) == []


def test_a_starter_node_counts_as_an_existing_node(store):
    ingest(store, pack_nodes())
    res = ingest(store, [node("concept:curate-docs", "Curate documents (Curator procedure)")])
    assert [d["existing_id"] for d in res["possible_duplicates"]] == [
        "concept:procedure-curate-documents"]


def test_at_most_twenty_created_nodes_are_checked(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    res = ingest(store, [node(f"concept:hearth-{i:02d}", "Hearth") for i in range(25)])
    assert [d["id"] for d in res["possible_duplicates"]] == [
        f"concept:hearth-{i:02d}" for i in range(20)]
    assert len(duplicate_lines(res)) == 20
    assert res["merged"]["nodes"] == {"created": 25, "matched": 0}
    assert "partial" not in res


def test_hints_leave_the_other_warnings_and_counts_alone(store):
    ingest(store, [node("concept:hearth", "Hearth", "work")])
    res = ingest(store, [node("concept:hearth-app", "Hearth", "home")])
    rest = [w for w in res["warnings"] if w not in topic_lines(res) + duplicate_lines(res)]
    assert len(rest) == 1 and rest[0].startswith("concept:hearth-app is not connected to anything")
    assert len(topic_lines(res)) == 1 and len(duplicate_lines(res)) == 1
    assert res["merged"] == {"nodes": {"created": 1, "matched": 0}, "edges": {"created": 0}}


def cross_lines(res):
    return [w for w in res["warnings"] if "in the other layer" in w]


def test_a_new_concept_close_to_an_existing_entity_is_named_with_the_boundary(store):
    ingest(store, [node("entity:acme", "Acme Corp", kind="entity")])
    res = ingest(store, [node("concept:acme", "Acme corp.")])
    assert res["cross_layer_duplicates"] == [{"id": "concept:acme", "existing_id": "entity:acme",
                                              "title": "Acme Corp"}]
    lines = cross_lines(res)
    assert len(lines) == 1 and "`concept:acme`" in lines[0] and "`entity:acme`" in lines[0]
    assert "decision:outside-parties-are-entities-and-our-own-product-parts-are-concepts" in lines[0]
    assert res["merged"]["nodes"] == {"created": 1, "matched": 0}
    assert "partial" not in res


def test_a_new_entity_close_to_an_existing_concept_is_named(store):
    ingest(store, [node("concept:hearth", "Hearth")])
    res = ingest(store, [node("entity:hearth", "Hearth", kind="entity")])
    assert res["cross_layer_duplicates"] == [{"id": "entity:hearth",
                                              "existing_id": "concept:hearth", "title": "Hearth"}]
    assert "partial" not in res


def test_an_unrelated_title_in_the_other_layer_is_not_named(store):
    ingest(store, [node("entity:acme", "Acme Corp", kind="entity")])
    res = ingest(store, [node("concept:menu", "Dinner menu")])
    assert "cross_layer_duplicates" not in res and cross_lines(res) == []


def test_the_other_layer_pool_is_capped_at_twenty(store):
    from api import write_hints
    ingest(store, [node(f"entity:acme-{i}", f"Acme {i}", kind="entity") for i in range(30)])
    rows = write_hints._ranked_candidates(store, "entity", {"acme"}, {"acme"}, owner=OWNER)
    assert len(rows) == write_hints.CROSS_MAX == 20


def test_an_exact_duplicate_is_found_among_many_titles_sharing_a_token(store):
    filler = [node(f"entity:payment-{i:03d}", f"Payment vendor {i:03d}", kind="entity")
              for i in range(500)]
    ingest(store, filler + [node("entity:payment-gateway", "Payment Gateway", kind="entity")])
    res = ingest(store, [node("concept:payment-gateway", "Payment gateway")])
    assert res["cross_layer_duplicates"] == [{"id": "concept:payment-gateway",
                                              "existing_id": "entity:payment-gateway",
                                              "title": "Payment Gateway"}]


def test_the_hints_add_a_fixed_number_of_store_queries(store, monkeypatch):
    from api import write_hints
    ingest(store, [node(f"entity:acme-{i}", f"Acme {i}", kind="entity") for i in range(50)]
           + [node("concept:hearth", "Hearth")])
    calls = []
    real = store.run

    def counting(q, params=None, *a, **k):
        calls.append(q)
        return real(q, params, *a, **k)

    monkeypatch.setattr(store, "run", counting)
    before = len(calls)
    hints, _ = write_hints.write_hints(store, [node("concept:acme", "Acme")], [],
                                       {"concept:acme": "concept"}, ["concept:acme"], None,
                                       owner=OWNER)
    assert hints["cross_layer_duplicates"]
    assert len(calls) - before == 3


def test_a_write_that_is_not_authored_gets_no_cross_layer_hint(store):
    from api import fragment
    ingest(store, [node("entity:acme", "Acme Corp", kind="entity")])
    res = fragment.merge_fragment({"owner": OWNER, "nodes": [node("concept:acme", "Acme Corp")]},
                                  store=store, authored=False)
    assert res["merged"]["nodes"]["created"] == 1
    assert "cross_layer_duplicates" not in res and cross_lines(res) == []
