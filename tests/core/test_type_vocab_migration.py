from __future__ import annotations

from api import fragment as frag
from api import type_contract, type_vocab
from api.server import VincApp
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401

OWNER = type_vocab.LOCAL_OWNER
DAY = "2026-12-04"


def seed_graph_vocabulary(st):
    nodes = [
        {"id": type_vocab.concept_id("person", "node"), "type": "concept", "title": "person",
         "props": {"name": "person", "definition": "person", "scope": "theme",
                   "provenance": type_vocab.PROV_USER, "source": "test"}},
        {"id": type_vocab.decision_id("person", "node"), "type": "decision", "title": "Ratify type person",
         "props": {"decided_by": "owner", "why": "seed", "source": f"owner, {DAY}", "valid_from": DAY}},
        {"id": type_vocab.concept_id("client", "node"), "type": "concept", "title": "client",
         "props": {"name": "client", "definition": "client", "scope": "theme", "synonyms": ["customer"],
                   "provenance": type_vocab.PROV_USER, "source": "test"}},
        {"id": type_vocab.decision_id("client", "node"), "type": "decision", "title": "Ratify type client",
         "props": {"decided_by": "owner", "why": "seed", "source": f"owner, {DAY}", "valid_from": DAY}},
        {"id": type_vocab.concept_id("employs", "edge"), "type": "concept", "title": "employs",
         "props": {"name": "employs", "definition": "employs", "scope": "theme",
                   "provenance": type_vocab.PROV_USER, "source": "test"}},
        {"id": type_vocab.decision_id("employs", "edge"), "type": "decision", "title": "Ratify relation employs",
         "props": {"decided_by": "owner", "why": "seed", "source": f"owner, {DAY}", "valid_from": DAY}},
        type_vocab.proposal_node("project", "node", status=type_vocab.STATUS_PROPOSED,
                                 provenance="ingest_proposed", day=DAY),
        type_vocab.proposal_node("funds", "edge", status=type_vocab.STATUS_PROPOSED,
                                 provenance="ingest_proposed", day=DAY),
    ]
    edges = [
        {"from": type_vocab.decision_id("person", "node"), "to": type_vocab.concept_id("person", "node"), "type": "about"},
        {"from": type_vocab.decision_id("client", "node"), "to": type_vocab.concept_id("client", "node"), "type": "about"},
        {"from": type_vocab.decision_id("employs", "edge"), "to": type_vocab.concept_id("employs", "edge"), "type": "about"},
    ]
    res = type_vocab._write(st, OWNER, nodes, edges, origin="local_owner")
    assert res.get("executed") is True and not res.get("partial"), res


def rows(app, **p):
    status, res = VincApp.read_types(app, p)
    assert status == 200
    return sorted((r["kind"], r["name"], r["status"], r["provenance"], r["scope"]) for r in res["types"])


def test_the_system_origin_cannot_come_from_a_request(store):
    props = {"decided_by": "owner", "why": f"existing vocabulary on {DAY}", "migrated": True}
    assert type_contract.may_ratify(props, owner=OWNER, host_admin=False, deciders=(),
                                    origin=type_contract.SYSTEM_MIGRATION) == ""
    assert type_contract.may_ratify(props, owner=OWNER, host_admin=False, deciders=("owner",),
                                    origin="system_migration").startswith(type_contract.APP_ONLY)
    for bad in ({**props, "migrated": False}, {**props, "why": "because"}, {**props, "decided_by": "claude"}):
        assert type_contract.may_ratify(bad, owner=OWNER, host_admin=False, deciders=(),
                                        origin=type_contract.SYSTEM_MIGRATION).startswith(type_contract.APP_ONLY)
    app = app_for(store)
    status, res = VincApp.write_type_ratify(app, {"owner": OWNER, "name": "person", "_ratify_origin": "system_migration",
                                                  "decided_by": "owner", "why": f"existing vocabulary on {DAY}",
                                                  "migrated": True})
    assert status == 200 and res.get("partial")
    assert "concept:type.person" not in type_contract.load(store, OWNER).ratified


def test_ratify_needs_a_why_and_reject_and_rename_use_the_graph(store):
    from tests.core.test_type_contract import policy, write
    write(store, [policy()], owner=OWNER)
    seed_graph_vocabulary(store)
    app = app_for(store)
    status, res = VincApp.write_type_ratify(app, {"name": "project"})
    assert status == 400 and res["error"] == "why_required"
    status, res = VincApp.write_type_reject(app, {"name": "funds", "_ratify_origin": "app_session"})
    assert (status, res) == (200, {"removed": True, "name": "funds"})
    assert ("edge", "funds") not in {(r[0], r[1]) for r in rows(app)}
    assert type_vocab._proposals(store, OWNER)["record:type-proposal-relation-funds"]["status"] == "rejected"
    status, res = VincApp.write_type_rename(app, {"from_name": "project", "to_name": "venture",
                                                  "_ratify_origin": "account_key"})
    assert status == 200 and res["type"] is None


def test_a_person_ratifies_and_renames_with_a_why(store):
    from tests.core.test_type_contract import policy, write
    write(store, [policy()], owner=OWNER)
    seed_graph_vocabulary(store)
    app = app_for(store)
    status, res = VincApp.write_type_ratify(app, {"name": "project", "decided_by": "owner",
                                                  "why": "we run projects", "_ratify_origin": "local_owner"})
    assert status == 200 and not res.get("partial"), res
    assert res["type"]["status"] == "authored"
    assert ("node", "project", "authored") in {r[:3] for r in rows(app)}
    status, res = VincApp.write_type_rename(app, {"from_name": "project", "to_name": "venture",
                                                  "decided_by": "owner", "why": "clearer word",
                                                  "_ratify_origin": "local_owner"})
    assert status == 200 and res["type"]["name"] == "venture", res
    vocab = type_contract.load(store, OWNER)
    assert "project" in vocab.props["concept:type.venture"]["synonyms"]
    assert "concept:type.venture" in vocab.ratified


def test_renamed_type_leaves_the_list(store):
    from tests.core.test_type_contract import policy, write
    write(store, [policy()], owner=OWNER)
    seed_graph_vocabulary(store)
    app = app_for(store)
    VincApp.write_type_ratify(app, {"name": "project", "decided_by": "owner",
                                    "why": "we run projects", "_ratify_origin": "local_owner"})
    status, res = VincApp.write_type_rename(app, {"from_name": "project", "to_name": "venture",
                                                  "decided_by": "owner", "why": "clearer word",
                                                  "_ratify_origin": "local_owner"})
    assert status == 200 and res["type"] is not None, res
    names = [r[1] for r in rows(app)]
    assert "venture" in names and "project" not in names


def test_non_ascii_types_do_not_collide_on_empty_slug(store):
    from tests.core.test_type_contract import policy, write
    write(store, [policy()], owner=OWNER)
    res = frag.merge_fragment({
        "owner": OWNER,
        "nodes": [{"id": "k1:a", "type": "미술사조", "title": "A"},
                  {"id": "k2:b", "type": "widget", "title": "B"}],
        "edges": [],
    }, store=store)
    assert res.get("proposed_types") == [{"kind": "node", "name": "미술사조"}, {"kind": "node", "name": "widget"}]


def test_rename_without_store_returns_not_found():
    app = app_for(None)
    status, res = VincApp.write_type_rename(app, {
        "from_name": "draft_type", "to_name": "real_type",
        "decided_by": "owner", "why": "test", "_ratify_origin": "local_owner",
    })
    assert status == 404 and "type not found" in res["error"]
