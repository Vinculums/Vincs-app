from __future__ import annotations

from api import fragment as frag
from api import situation, space_policy, type_contract, type_review, type_vocab
from api.server import VincApp
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401
from tests.core.test_type_contract import entity, policy
from tests.core.test_type_contract import write as _write

OWNER = type_vocab.LOCAL_OWNER


def write(st, nodes):
    return _write(st, nodes, owner=OWNER)


def ratify(st, name, why="we use it"):
    status, res = VincApp.write_type_ratify(app_for(st), {"owner": OWNER, "name": name, "decided_by": "owner",
                                                          "why": why, "_ratify_origin": "local_owner"})
    assert status == 200 and not res.get("partial"), res


def seeded(st):
    write(st, [policy()])
    space_policy._CACHE.clear()
    write(st, [{"id": type_contract.type_id("organization"), "type": "concept", "title": "organization",
                "props": {"name": "organization", "definition": "a body of people", "source": "test"}}])
    ratify(st, "organization")


def arrive(st, path, *, name="vendor"):
    cid = type_contract.type_id(name)
    res = frag.merge_fragment({"owner": OWNER, "nodes": [{"id": cid, "type": "concept", "title": name,
                                                         "props": {"name": name, "source": path}}], "edges": []},
                              store=st, arrival=path)
    assert res.get("executed"), res


def rows(st):
    return {r["name"]: r for r in type_review.review(st, OWNER)["rows"]}


def test_a_class_from_any_path_is_listed_once_with_its_paths_counts_and_nearest_names(store):
    seeded(store)
    arrive(store, "sync:dev-1")
    first = rows(store)["vendor"]
    assert first["paths"] == ["sync:dev-1", "tbox"] and first["first_seen"]
    arrive(store, "pack:p-9")
    write(store, [entity("org:acme", "organisation"), entity("org:beta", "organisation"), entity("org:c", "vendor")])
    got = rows(store)
    assert set(got) == {"vendor", "organisation"}
    assert got["vendor"]["paths"] == ["pack:p-9", "sync:dev-1", "tbox"]
    assert got["vendor"]["created_by_path"] == "tbox" and got["vendor"]["status"] == "active"
    assert got["organisation"]["similar_to"] == [{"name": "organization", "why": "spelling"}]
    assert got["organisation"]["count"] == 2
    assert got["vendor"]["first_seen"] == first["first_seen"]
    assert got["vendor"]["entities"] == 1
    assert got["organisation"]["entities"] == 2
    assert got["organisation"]["nearest"] == ["organization"]
    assert "organization" not in got


def test_the_whoami_count_and_the_route_match_the_list(store):
    seeded(store)
    arrive(store, "template")
    write(store, [entity("org:acme", "supplier")])
    listed = type_review.review(store, OWNER)
    assert listed["count"] == 2
    assert situation.type_counts(store, OWNER)["proposed"] == listed["count"]
    status, res = VincApp.read_type_review(app_for(store), {})
    assert status == 200 and res["count"] == 2 and [r["name"] for r in res["rows"]] == [r["name"] for r in listed["rows"]]


def test_a_rejected_class_leaves_the_list_and_comes_back_marked_when_it_arrives_again(store):
    seeded(store)
    write(store, [entity("org:acme", "supplier")])
    app = app_for(store)
    status, res = VincApp.write_type_reject(app, {"name": "supplier", "_ratify_origin": "app_session"})
    assert status == 200 and res["removed"] is True, res
    assert "supplier" not in rows(store)
    write(store, [entity("org:beta", "supplier")])
    again = rows(store)["supplier"]
    assert again["rejected_before"] is True and again["entities"] == 2


def test_merge_retypes_entities_with_a_checked_decision_and_undo_restores_them(store):
    seeded(store)
    write(store, [entity("org:acme", "company"), entity("org:beta", "company")])
    app = app_for(store)
    status, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "organization", "why": ""})
    assert res == {"executed": False, "error": "why_required"}
    status, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "organization", "why": "same"})
    assert res["executed"] is False, "an agent or API key cannot merge types"
    status, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "nothing", "why": "same",
                                                 "_ratify_origin": "local_owner"})
    assert res["error"] == "merge_target_not_ratified"
    status, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "organization", "why": "same thing",
                                                 "decided_by": "owner", "_ratify_origin": "local_owner"})
    assert status == 200 and res["executed"] is True and res["retyped"] == 2, res
    assert "company" not in rows(store)
    vocab = type_contract.load(store, OWNER)
    assert vocab.decisions[res["decision"]]["why"] == "same thing"
    assert "company" in vocab.props[type_contract.type_id("organization")]["synonyms"]
    typed = store.run("MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.type AS t", {"o": OWNER})
    assert {r["t"] for r in typed} == {"organization"}
    status, undo = VincApp.write_type_unmerge(app, {"decision": res["decision"], "decided_by": "owner",
                                                    "_ratify_origin": "local_owner"})
    assert undo["executed"] is True and undo["restored"] == 2, undo
    typed = store.run("MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.type AS t", {"o": OWNER})
    assert {r["t"] for r in typed} == {"company"}
    vocab = type_contract.load(store, OWNER)
    assert "company" not in (vocab.props[type_contract.type_id("organization")].get("synonyms") or [])
    assert vocab.decisions[res["decision"]].get("valid_until")
    assert rows(store)["company"]["entities"] == 2


def test_the_list_writes_nothing(store):
    seeded(store)
    write(store, [entity("org:acme", "supplier")])
    before = store.run("MATCH (n) RETURN count(n) AS n")[0]["n"]
    type_review.review(store, OWNER)
    assert store.run("MATCH (n) RETURN count(n) AS n")[0]["n"] == before


def _concept_rev(st, cid):
    from store import pkns
    got = st.run("MATCH (c:Concept) WHERE c.concept_id = $i RETURN c.rev AS r, c.props AS p",
                 {"i": pkns.key(OWNER, cid)})
    return got[0]["r"], type_contract._props(got[0]["p"])


def test_an_identical_arrival_does_not_make_a_new_revision(store):
    seeded(store)
    cid = type_contract.type_id("vendor")
    revs = []
    for path in ("person", "person", "", "", "pack:p-1", "pack:p-1"):
        res = frag.merge_fragment({"owner": OWNER, "nodes": [{"id": cid, "type": "concept", "title": "vendor",
                                                             "props": {"name": "vendor", "source": "x"}}],
                                   "edges": []}, store=store, arrival=path)
        assert res.get("executed"), res
        revs.append(_concept_rev(store, cid)[0])
    assert revs[0] == revs[1] == revs[2] == revs[3]
    assert revs[4] == revs[5]
    rev, props = _concept_rev(store, cid)
    assert props["arrived_via"] == ["pack:p-1", "person"] and "last_seen" not in props


def test_undo_restores_each_entity_types_exactly(store):
    seeded(store)
    write(store, [{**entity("org:acme", "company"), "types": ["company", "organization"]},
                  {**entity("org:beta", "company"), "types": ["company", "vendor"]}])
    app = app_for(store)
    before = sorted((r["t"], sorted(r["ts"])) for r in store.run(
        "MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.type AS t, e.types AS ts", {"o": OWNER}))
    _, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "organization", "why": "same",
                                            "decided_by": "owner", "_ratify_origin": "local_owner"})
    assert res["executed"] and res["retyped"] == 2, res
    _, undo = VincApp.write_type_unmerge(app, {"decision": res["decision"], "decided_by": "owner",
                                               "_ratify_origin": "local_owner"})
    assert undo["executed"] and undo["restored"] == 2, undo
    after = sorted((r["t"], sorted(r["ts"])) for r in store.run(
        "MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.type AS t, e.types AS ts", {"o": OWNER}))
    assert after == before


def test_an_unauthored_write_cannot_add_a_synonym_to_a_type(store):
    seeded(store)
    cid = type_contract.type_id("organization")
    for kwargs in ({"arrival": "pack:p-1"}, {"keep_origin": True, "arrival": "sync:d"}, {"template_provenance": True}):
        res = frag.merge_fragment({"owner": OWNER, "nodes": [{"id": cid, "type": "concept", "title": "organization",
                                                             "props": {"name": "organization", "source": "x",
                                                                       "synonyms": ["shell-co"]}}],
                                   "edges": []}, store=store, **kwargs)
        assert any(w.startswith("type_synonyms_refused") for w in res.get("warnings") or []), res
    assert "shell-co" not in (type_contract.load(store, OWNER).props[cid].get("synonyms") or [])
    write(store, [entity("org:x", "shell-co")])
    assert "shell-co" in rows(store)


def test_a_rejected_class_comes_back_when_it_arrives_by_a_new_path(store):
    seeded(store)
    arrive(store, "sync:dev-1")
    app = app_for(store)
    status, res = VincApp.write_type_reject(app, {"name": "vendor", "_ratify_origin": "app_session"})
    assert res["removed"] is True, res
    assert "vendor" not in rows(store)
    arrive(store, "sync:dev-1")
    assert "vendor" not in rows(store)
    arrive(store, "pack:new-1")
    back = rows(store)["vendor"]
    assert back["rejected_before"] is True and "pack:new-1" in back["paths"]


def _synonyms(st):
    return type_contract.load(st, OWNER).props[type_contract.type_id("organization")].get("synonyms") or []


def _with_synonym(name):
    return {"owner": OWNER, "nodes": [{"id": type_contract.type_id("organization"), "type": "concept",
                                       "title": "organization",
                                       "props": {"name": "organization", "definition": "a body of people",
                                                 "source": "x", "synonyms": [name]}}], "edges": []}


def test_an_agent_or_api_key_write_cannot_add_a_synonym(store):
    seeded(store)
    for i, origin in enumerate(("", "account_key", "mcp")):
        res = frag.merge_fragment(_with_synonym(f"alias-{i}"), store=store, authored=True, ratify_origin=origin)
        assert any(w.startswith("type_synonyms_refused") for w in res.get("warnings") or []), res
    status, res = VincApp.write_ingest(app_for(store), _with_synonym("alias-route"))
    assert any(w.startswith("type_synonyms_refused") for w in res.get("warnings") or []), res
    assert _synonyms(store) == []


def test_a_token_import_cannot_add_a_synonym(store):
    seeded(store)
    res = frag.merge_fragment(_with_synonym("alias-token"), store=store, authored=True, token_import=True)
    assert any(w.startswith("type_synonyms_refused") for w in res.get("warnings") or []), res
    assert _synonyms(store) == []


def test_the_app_session_may_set_a_synonym_and_others_keep_it(store):
    seeded(store)
    res = frag.merge_fragment(_with_synonym("org"), store=store, authored=True, ratify_origin="app_session")
    assert not any(w.startswith("type_synonyms_refused") for w in res.get("warnings") or []), res
    assert _synonyms(store) == ["org"]
    frag.merge_fragment(_with_synonym("other"), store=store, authored=True, ratify_origin="mcp")
    assert _synonyms(store) == ["org"]


def test_an_agent_cannot_retire_a_type(store):
    seeded(store)
    write(store, [entity("org:acme", "supplier")])
    status, res = VincApp.write_type_reject(app_for(store), {"theme_id": "default", "name": "supplier",
                                                             "_ratify_origin": "agent"})
    assert status == 403 and res["error"] == type_contract.APP_ONLY
    assert type_contract.type_id("supplier") in type_contract.load(store, OWNER).ratified


def test_first_use_in_a_team_space_writes_one_record_and_a_second_use_none(store):
    team = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"
    first = frag.merge_fragment({"owner": team, "nodes": [entity("org:a", "advisory"), entity("org:z", "advisory")],
                                 "edges": [{"from": "org:a", "to": "org:z", "type": "affected_by_advisory"}]},
                                store=store, authored=True, arrival="sync:dev-1")
    assert first["activated"] == ["record:type-created-advisory", "record:type-created-relation-affected_by_advisory"]
    again = frag.merge_fragment({"owner": team, "nodes": [entity("org:b", "advisory")],
                                 "edges": [{"from": "org:b", "to": "org:a", "type": "affected_by_advisory"}]},
                                store=store, authored=True, arrival="pack:p")
    assert "activated" not in again
    recs = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS 'record:type-created-' "
                     "RETURN r.props AS p", {"o": team})
    assert len(recs) == 2
    props = [type_contract._props(r["p"]) for r in recs]
    assert {p["path"] for p in props} == {"sync"} and {p["space"] for p in props} == {team}
    assert {p["first_use"] for p in props} == {"org:a", "org:a->org:z"}
    from api import type_cache
    tax = type_cache.taxonomy(store, team)
    assert type_contract.type_id("advisory") in tax.types
    assert type_contract.relation_id("affected_by_advisory") in tax.relations


def _created(st, owner):
    rows = st.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS 'record:type-created-' "
                  "RETURN r.record_id AS id", {"o": owner}) or []
    return sorted(str(r["id"]).rsplit("record:", 1)[-1] for r in rows)


def _concept(st, owner, cid):
    return bool(st.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id CONTAINS $c RETURN c.concept_id",
                       {"o": owner, "c": cid}))


def test_a_write_whose_only_node_is_refused_activates_nothing(store):
    res = frag.merge_fragment({"owner": OWNER, "nodes": [{"id": "gizmo:a", "type": "gizmo"}], "edges": []},
                              store=store, authored=True)
    assert "activated" not in res and not res["merged"]["nodes"]["created"]
    assert _created(store, OWNER) == [] and not _concept(store, OWNER, type_contract.type_id("gizmo"))
    assert not any(w.startswith("new_type:") for w in res.get("warnings", []))


def test_only_the_kept_nodes_type_activates_when_another_is_refused(store):
    res = frag.merge_fragment({"owner": OWNER, "nodes": [entity("gadget:a", "gadget"),
                                                         {"id": "gizmo:b", "type": "gizmo"}],
                               "edges": [{"from": "gadget:a", "to": "gizmo:b", "type": "wired_to"}]},
                              store=store, authored=True)
    assert res["activated"] == ["record:type-created-gadget"]
    assert _created(store, OWNER) == ["type-created-gadget"]
    assert _concept(store, OWNER, type_contract.type_id("gadget"))
    assert not _concept(store, OWNER, type_contract.type_id("gizmo"))
    assert not _concept(store, OWNER, type_contract.relation_id("wired_to"))


def test_the_migration_activates_pending_types_once_and_keeps_their_first_day(store):
    from api import type_activation, type_cache
    seeded(store)
    arrive(store, "sync:dev-1", name="vendor")
    store.run("MATCH (r:Record) WHERE r.record_id CONTAINS 'record:type-created-' DETACH DELETE r")
    type_cache.CACHE.clear()
    pending = [r for r in type_review.review(store, OWNER)["rows"] if r["status"] == "pending"]
    assert [r["name"] for r in pending] == ["vendor"]
    first = pending[0]["first_seen"][:10]
    assert type_activation.migrate_all(store)["activated"] >= 1
    assert type_activation.migrate_all(store)["activated"] == 0
    rows = type_cache.read(store, OWNER)
    assert type_contract.type_id("vendor") in type_cache.compile_rows(rows, first).types
    assert rows.created[type_contract.type_id("vendor")]["migrated"] is True


def test_first_use_passes_a_policy_that_needs_a_person_source_on_decisions(store):
    write(store, [policy(decisions_need_person_source=True)])
    space_policy._CACHE.clear()
    res = frag.merge_fragment({"owner": OWNER, "nodes": [entity("org:p", "pilot")], "edges": []},
                              store=store, authored=True)
    assert res["activated"] == ["record:type-created-pilot"], res
    assert type_contract.type_id("pilot") in type_contract.load(store, OWNER).ratified


def test_rename_merge_and_unmerge_work_from_an_app_session_and_not_an_api_key_under_a_person_source_policy(store):
    team = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"
    _write(store, [policy(decisions_need_person_source=True)], owner=team)
    space_policy._CACHE.clear()
    _write(store, [entity("org:a", "company"), entity("org:b", "company"), entity("org:c", "organization"),
                   entity("org:d", "vendr")], owner=team)
    app = app_for(store)
    base = {"owner": team, "decided_by": "owner", "_host_admin": True}
    for origin in ("api_key", "agent", "missing"):
        status, res = VincApp.write_type_merge(app, {**base, "from_name": "company", "into": "organization",
                                                     "why": "same", "_ratify_origin": origin})
        assert res["executed"] is False, (origin, res)
        status, res = VincApp.write_type_rename(app, {**base, "from_name": "vendr",
                                                      "to_name": "vendor", "_ratify_origin": origin})
        assert res["type"] is None, (origin, res)
    vocab = type_contract.load(store, team)
    assert type_contract.type_id("vendr") in vocab.ratified and type_contract.type_id("vendor") not in vocab.ratified
    status, res = VincApp.write_type_rename(app, {**base, "from_name": "vendr",
                                                  "to_name": "vendor", "_ratify_origin": "app_session"})
    assert status == 200 and res["type"] and res["type"]["name"] == "vendor", res
    status, res = VincApp.write_type_merge(app, {**base, "from_name": "company", "into": "organization",
                                                 "why": "same thing", "_ratify_origin": "app_session"})
    assert status == 200 and res["executed"] is True and res["retyped"] == 2, res
    status, undo = VincApp.write_type_unmerge(app, {**base, "decision": res["decision"], "_ratify_origin": "api_key"})
    assert undo["executed"] is False, undo
    status, undo = VincApp.write_type_unmerge(app, {**base, "decision": res["decision"],
                                                    "_ratify_origin": "app_session"})
    assert undo["executed"] is True and undo["restored"] == 2, undo
    vocab = type_contract.load(store, team)
    assert type_contract.type_id("vendor") in vocab.ratified
    assert type_contract.type_id("company") in vocab.ratified
