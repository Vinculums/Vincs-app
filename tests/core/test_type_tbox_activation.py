from __future__ import annotations

import pytest

from api import fragment as frag
from api import type_activation, type_cache, type_contract, type_review
from tests.core.test_space_shape_write import env, store  # noqa: F401
from tests.core.test_type_contract import entity

TEAM = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"


def put(st, nodes, edges=(), arrival="person", authored=True):
    res = frag.merge_fragment({"owner": TEAM, "nodes": list(nodes), "edges": list(edges)},
                              store=st, authored=authored, arrival=arrival)
    assert res.get("executed"), res
    type_cache.CACHE.clear()
    return res


def klass(name, **props):
    return {"id": type_contract.type_id(name), "type": "concept", "title": name,
            "props": {"name": name, "definition": name, "source": "test", **props}}


def relation(name, **props):
    return {"id": type_contract.relation_id(name), "type": "concept", "title": name,
            "props": {"name": name, "definition": name, "source": "test", **props}}


def created(st):
    rows = st.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS 'record:type-created-' "
                  "RETURN r.props AS p", {"o": TEAM}) or []
    return {str(type_contract._props(r["p"])["activates"]): type_contract._props(r["p"]) for r in rows}


def active(st):
    tax = type_cache.taxonomy(st, TEAM)
    return set(tax.types) | set(tax.relations)


def test_writing_a_class_or_relation_concept_activates_it_once_with_a_tbox_path(store):
    res = put(store, [klass("software"), relation("affects")])
    assert res["activated"] == ["record:type-created-relation-affects", "record:type-created-software"]
    recs = created(store)
    assert {p["path"] for p in recs.values()} == {type_activation.TBOX}
    assert {type_contract.type_id("software"), type_contract.relation_id("affects")} <= active(store)
    again = put(store, [klass("software", definition="made things")])
    assert "activated" not in again
    assert len(created(store)) == 2


def test_classes_and_relations_named_by_a_tbox_write_activate_without_their_own_concept(store):
    put(store, [klass("software", disjoint_with=["party"]),
                relation("affects", domain=["security-advisory"], range=["concept:type.publication"],
                         inverse_of="affected_by_advisory", sub_relation_of="concept:relation.touches")],
        [{"from": type_contract.type_id("application"), "to": type_contract.type_id("software"),
          "type": "inherits_from"}])
    want = {type_contract.type_id(n) for n in ("software", "party", "security-advisory", "publication")}
    want |= {type_contract.relation_id(n) for n in ("affects", "affected_by_advisory", "touches")}
    assert want <= set(created(store))
    assert want <= active(store)
    assert all(p["path"] == type_activation.TBOX for p in created(store).values())
    assert not [r for r in type_review.review(store, TEAM)["rows"] if r["status"] == "pending"]


def test_an_inherits_from_target_activates(store):
    put(store, [klass("application"), klass("software")])
    store.run("MATCH (r:Record) WHERE r.record_id CONTAINS 'type-created-software' DETACH DELETE r")
    type_cache.CACHE.clear()
    put(store, [], [{"from": type_contract.type_id("application"), "to": type_contract.type_id("software"),
                     "type": "inherits_from"}])
    assert created(store)[type_contract.type_id("software")]["first_use"].endswith("concept:type.software")


def test_the_migration_activates_stuck_tbox_classes_once(store):
    put(store, [klass("party"), relation("affects", range=["software"])])
    store.run("MATCH (r:Record) WHERE r.record_id CONTAINS 'record:type-created-' DETACH DELETE r")
    type_cache.CACHE.clear()
    assert type_activation.migrate_all(store)["activated"] >= 3
    type_cache.CACHE.clear()
    assert {type_contract.type_id("party"), type_contract.type_id("software"),
            type_contract.relation_id("affects")} <= active(store)
    assert type_activation.migrate_all(store)["activated"] == 0


def retired_party(st):
    put(st, [klass("party")])
    assert type_activation.retire(st, TEAM, "party", "node", day="2026-01-01")
    type_cache.CACHE.clear()
    assert type_contract.type_id("party") not in active(st)


def still_retired(st):
    type_cache.CACHE.clear()
    assert type_contract.type_id("party") not in active(st)
    rec = created(st)[type_contract.type_id("party")]
    assert rec["status"] == "retired"
    assert rec["valid_until"] == "2026-01-01"


def said_retired(res):
    notes = [w for w in res.get("warnings") or [] if str(w).startswith(type_activation.RETIRED_NOTE)]
    assert len(notes) == 1 and "'party'" in notes[0], res.get("warnings")


def test_a_retired_class_stays_retired_on_a_stale_reference(store):
    retired_party(store)
    res = put(store, [klass("software", disjoint_with=["party"]), relation("employs", domain=["party"])],
              [{"from": type_contract.type_id("company"), "to": type_contract.type_id("party"),
                "type": "inherits_from"}])
    still_retired(store)
    assert not [w for w in res.get("warnings") or [] if str(w).startswith(type_activation.RETIRED_NOTE)]


def test_writing_a_retired_class_again_keeps_it_retired_and_says_so(store):
    retired_party(store)
    res = put(store, [klass("party", definition="written again")])
    still_retired(store)
    said_retired(res)
    assert "activated" not in res


def test_a_retired_class_stays_retired_when_written_together_with_an_entity_of_its_type(store):
    retired_party(store)
    res = put(store, [entity("org:z", "party"), klass("party")])
    still_retired(store)
    said_retired(res)


def test_an_unauthored_sync_write_of_a_retired_class_does_not_bring_it_back(store):
    retired_party(store)
    res = put(store, [klass("party")], authored=False, arrival="sync:dev-1")
    still_retired(store)
    said_retired(res)


def test_a_pack_write_of_a_retired_relation_does_not_bring_it_back(store):
    put(store, [relation("affects")])
    assert type_activation.retire(store, TEAM, "affects", "edge", day="2026-01-01")
    res = put(store, [relation("affects")], authored=False, arrival="pack:p-1")
    type_cache.CACHE.clear()
    assert type_contract.relation_id("affects") not in active(store)
    rec = created(store)[type_contract.relation_id("affects")]
    assert rec["status"] == "retired" and rec["valid_until"] == "2026-01-01"
    assert any(str(w).startswith(type_activation.RETIRED_NOTE) for w in res.get("warnings") or [])


def test_the_migration_leaves_a_recently_retired_class_retired(store):
    retired_party(store)
    assert type_activation.migrate(store, TEAM)["activated"] == 0
    still_retired(store)


def test_the_migration_leaves_a_class_retired_more_than_30_days_ago_retired(store, monkeypatch):
    retired_party(store)
    monkeypatch.setattr(type_review, "since", lambda days: "9999")
    assert [r["status"] for r in type_review.review(store, TEAM)["rows"]
            if r["id"] == type_contract.type_id("party")] == ["pending"]
    assert type_activation.migrate(store, TEAM)["activated"] == 0
    assert type_activation.migrate_all(store)["activated"] == 0
    still_retired(store)


def test_restore_still_brings_a_retired_class_back(store):
    retired_party(store)
    assert type_activation.restore(store, TEAM, "party", "node")
    type_cache.CACHE.clear()
    assert type_contract.type_id("party") in active(store)
    assert not created(store)[type_contract.type_id("party")].get("valid_until")


def test_first_use_keeps_its_path_when_the_same_write_defines_the_class(store):
    put(store, [entity("org:b", "carrier"), klass("carrier")], arrival="sync:dev-1")
    assert created(store)[type_contract.type_id("carrier")]["path"] == "sync"


def test_first_use_keeps_its_own_path_when_a_write_also_names_the_class(store):
    res = put(store, [entity("org:a", "vendor"), relation("supplies", domain=["vendor"])], arrival="sync:dev-1")
    recs = created(store)
    assert recs[type_contract.type_id("vendor")]["path"] == "sync"
    assert recs[type_contract.relation_id("supplies")]["path"] == type_activation.TBOX
    assert "record:type-created-vendor" in res["activated"]


def test_a_starter_or_template_offer_does_not_activate_by_being_written(store):
    res = put(store, [klass("lead", starter=True), klass("deal", template="crm", disjoint_with=["churned"])])
    assert "activated" not in res and created(store) == {}


KINDS = [("party", "node"), ("affects", "edge")]


def define(name, kind, **props):
    return klass(name, **props) if kind == "node" else relation(name, **props)


def retired_with_old_record(st, name, kind):
    put(st, [define(name, kind)])
    old = dict(created(st)[type_activation.concept_of(name, kind)])
    assert old["status"] == "active" and not old.get("valid_until")
    assert type_activation.retire(st, TEAM, name, kind, day="2026-01-01")
    type_cache.CACHE.clear()
    return {"id": type_activation.record_id(name, kind), "type": "record", "title": f"New {old['kind']} {name}",
            "props": old}


def send(st, nodes, body=None, **kw):
    res = frag.merge_fragment({"owner": TEAM, "nodes": list(nodes), "edges": [], **(body or {})}, store=st, **kw)
    type_cache.CACHE.clear()
    return res


def refused(res, name):
    lines = [w for w in res.get("warnings") or [] if str(w).startswith("retired_type_write_refused:")]
    assert len(lines) == 1 and repr(name) in lines[0] and "restore()" in lines[0], res.get("warnings")


def kept_retired(st, name, kind, before, new=frozenset()):
    type_cache.CACHE.clear()
    assert type_activation.concept_of(name, kind) not in active(st)
    rec = created(st)[type_activation.concept_of(name, kind)]
    assert rec["status"] == "retired" and rec["valid_until"] == "2026-01-01"
    assert ({k: v for k, v in created(st).items() if k not in new}, active(st) - new) == before


AUTHORED = {"person": dict(authored=True, arrival="person"), "mcp": dict(authored=True, arrival="mcp"),
            "ratify_origin": dict(authored=True, ratify_origin="person")}
FORGED = {"type_restore": True, "restore": True, "type_restore_records": ["record:type-created-party"]}


@pytest.mark.parametrize("name,kind", KINDS)
@pytest.mark.parametrize("how", sorted(AUTHORED))
@pytest.mark.parametrize("body", [None, FORGED])
def test_an_authored_write_of_an_old_active_creation_record_is_refused(store, name, kind, how, body):
    rec = retired_with_old_record(store, name, kind)
    before = (created(store), active(store))
    forged = {**rec, "restore": True} if body else rec
    res = send(store, [forged], body=body, **AUTHORED[how])
    kept_retired(store, name, kind, before)
    assert res["executed"] is False and res["error"] == "retired_type_write_refused", res
    refused(res, name)


UNAUTHORED = {"sync": dict(authored=False, arrival="sync:dev-1"), "pack": dict(authored=False, arrival="pack:p-1"),
              "import": dict(authored=True, token_import=True, arrival="import"),
              "template": dict(authored=False, template_provenance=True, arrival="template")}


@pytest.mark.parametrize("name,kind", KINDS)
@pytest.mark.parametrize("how", sorted(UNAUTHORED))
@pytest.mark.parametrize("body", [None, FORGED])
def test_an_unauthored_arrival_of_an_old_active_creation_record_is_skipped_with_a_warning(store, name, kind, how,
                                                                                          body):
    rec = retired_with_old_record(store, name, kind)
    before = (created(store), active(store))
    res = send(store, [rec, entity("org:q", "vendor")], body=body, **UNAUTHORED[how])
    kept_retired(store, name, kind, before, new={type_contract.type_id("vendor")})
    assert type_contract.type_id("vendor") in created(store)
    assert res["executed"] is True and res.get("partial") is True, res
    refused(res, name)


@pytest.mark.parametrize("name,kind", KINDS)
def test_restore_is_the_way_back_for_a_retired_class_or_relation(store, name, kind):
    retired_with_old_record(store, name, kind)
    assert type_activation.restore(store, TEAM, name, kind)
    type_cache.CACHE.clear()
    assert type_activation.concept_of(name, kind) in active(store)
    rec = created(store)[type_activation.concept_of(name, kind)]
    assert rec["status"] == "active" and not rec.get("valid_until")


@pytest.mark.parametrize("name,kind", KINDS)
def test_retiring_again_and_rewriting_a_name_that_is_not_retired_are_still_stored(store, name, kind):
    rec = retired_with_old_record(store, name, kind)
    again = {**rec, "props": {**rec["props"], "status": "retired", "valid_until": "2026-01-02"}}
    res = send(store, [again], authored=False, arrival="sync:dev-1")
    assert res["executed"] is True and not res.get("partial"), res
    assert created(store)[type_activation.concept_of(name, kind)]["valid_until"] == "2026-01-02"
    put(store, [define("vendor", "node")])
    live = dict(created(store)[type_contract.type_id("vendor")])
    res = send(store, [{"id": type_activation.record_id("vendor", "node"), "type": "record", "title": "New type vendor",
                        "props": {**live, "source": "sent again"}}], authored=True, arrival="person")
    assert res["executed"] is True and not [w for w in res.get("warnings") or []
                                            if str(w).startswith("retired_type_write_refused:")], res
    assert created(store)[type_contract.type_id("vendor")]["source"] == "sent again"
    assert type_contract.type_id("vendor") in active(store)


def test_the_restore_mark_covers_only_the_record_being_restored(store):
    from api import type_vocab
    party = retired_with_old_record(store, "party", "node")
    affects = retired_with_old_record(store, "affects", "edge")
    before = (created(store), active(store))
    res = type_vocab._write(store, TEAM, [party, affects], [], restore=(party["id"],))
    type_cache.CACHE.clear()
    assert res["executed"] is False, res
    refused(res, "affects")
    kept_retired(store, "party", "node", before)
    kept_retired(store, "affects", "edge", before)


def test_undo_merge_still_restores_the_merged_away_class(store):
    from api.server import VincApp
    from tests.core.test_space_shape_write import app_for
    from tests.core.test_type_review import OWNER, seeded, write

    def record():
        rows = store.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS $i RETURN r.props AS p",
                         {"o": OWNER, "i": type_activation.record_id("company", "node")}) or []
        assert len(rows) == 1, rows
        return type_contract._props(rows[0]["p"])

    seeded(store)
    write(store, [entity("org:acme", "company")])
    app = app_for(store)
    _, res = VincApp.write_type_merge(app, {"from_name": "company", "into": "organization", "why": "same thing",
                                            "decided_by": "owner", "_ratify_origin": "local_owner"})
    assert res["executed"] is True, res
    assert type_contract._ended(record().get("valid_until"))
    _, undo = VincApp.write_type_unmerge(app, {"decision": res["decision"], "decided_by": "owner",
                                               "_ratify_origin": "local_owner"})
    assert undo["executed"] is True, undo
    assert record()["status"] == "active" and not record().get("valid_until")
    type_cache.CACHE.clear()
    assert type_contract.type_id("company") in type_cache.taxonomy(store, OWNER).types


def records(st):
    rows = st.run("MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS 'record:type-created-' "
                  "RETURN count(r) AS n", {"o": TEAM}) or [{}]
    return rows[0].get("n")


def under_another_id(rec, name, kind, how):
    tail = rec["id"][len(type_activation.CREATED_PREFIX):]
    ids = {"case": type_activation.CREATED_PREFIX + tail.replace(name, name.capitalize()),
           "other": rec["id"] + "-b",
           "cross": type_activation.record_id(name, "node" if kind == "edge" else "edge"),
           "activates_case": rec["id"] + "-c"}
    props = {**rec["props"], "status": "active"}
    props.pop("valid_until", None)
    if how == "activates_case":
        props["activates"] = props["activates"].replace(name, name.upper())
    return {**rec, "id": ids[how], "props": props}


ANOTHER = ["case", "other", "cross", "activates_case"]


@pytest.mark.parametrize("name,kind", KINDS)
@pytest.mark.parametrize("how", ANOTHER)
@pytest.mark.parametrize("path", ["person", "sync", "pack", "import"])
def test_a_creation_record_under_another_id_does_not_bring_a_retired_name_back(store, name, kind, how, path):
    rec = retired_with_old_record(store, name, kind)
    before, n = (created(store), active(store)), records(store)
    sent = under_another_id(rec, name, kind, how)
    assert sent["id"] != rec["id"]
    paths = {"person": AUTHORED["person"], **UNAUTHORED}
    res = send(store, [sent, entity("org:q", "vendor")], **paths[path])
    if path == "person":
        assert res["executed"] is False and res["error"] == "retired_type_write_refused", res
        kept_retired(store, name, kind, before)
        assert records(store) == n
    else:
        assert res["executed"] is True and res.get("partial") is True, res
        kept_retired(store, name, kind, before, new={type_contract.type_id("vendor")})
        assert records(store) == n + 1
    refused(res, name)


@pytest.mark.parametrize("name,kind", KINDS)
def test_the_restore_mark_does_not_cover_another_id_that_activates_the_same_name(store, name, kind):
    from api import type_vocab
    rec = retired_with_old_record(store, name, kind)
    before, n = (created(store), active(store)), records(store)
    res = type_vocab._write(store, TEAM, [under_another_id(rec, name, kind, "other")], [], restore=(rec["id"],))
    type_cache.CACHE.clear()
    assert res["executed"] is False, res
    refused(res, name)
    kept_retired(store, name, kind, before)
    assert records(store) == n
    assert type_activation.restore(store, TEAM, name, kind)
    type_cache.CACHE.clear()
    assert type_activation.concept_of(name, kind) in active(store) and records(store) == n


def test_another_id_for_a_name_that_is_not_retired_is_still_stored(store):
    retired_with_old_record(store, "party", "node")
    put(store, [klass("vendor"), klass("Vendor", definition="same slug")])
    n = records(store)
    live = dict(created(store)[type_contract.type_id("vendor")])
    res = send(store, [{"id": type_activation.record_id("vendor", "node") + "-b", "type": "record",
                        "title": "New type vendor", "props": {**live, "source": "second record"}},
                       klass("supplier")], authored=True, arrival="person")
    assert res["executed"] is True and not [w for w in res.get("warnings") or []
                                            if str(w).startswith("retired_type_write_refused:")], res
    assert records(store) == n + 2
    assert {type_contract.type_id("vendor"), type_contract.type_id("supplier")} <= active(store)
    assert type_contract.type_id("party") not in active(store)
