from __future__ import annotations

import copy
import re

import pytest

from api import fragment as frag
from api import import_plan, starter_offer, starter_upgrade, starters
from api.server import VincApp
from store import pkns
from tests.core.test_first_contact_store import OWNER, app_for, store  # noqa: F401
from tests.core.test_starter_offer import (  # noqa: F401
    CHECKER, CURATE, CURATOR, FIRST, FIRST_LAST, GENERATION_SEEDS, KEEP, MAKER, NOV_A, NOV_B, RECORD, RESEARCH,
    REVIEW, app, call, entry, extend_never, plan_of, props_of, read_flat, rows_of, same_json, seed, shipped_pack,
    snapshot, stored_node, write_flat)
from tests.core.test_starter_offer import _stored_tool_keys  # noqa: F401

VARIANTS = {
    "trailing-space": lambda s: s + " ",
    "leading-space": lambda s: " " + s,
    "double-space": lambda s: s.replace(" ", "  ", 1),
    "nbsp": lambda s: s.replace(" ", " ", 1),
    "ideographic-space": lambda s: s.replace(" ", "　", 1),
    "em-space": lambda s: s.replace(" ", " ", 1),
    "newline": lambda s: s.replace(" ", "\n", 1),
    "tab": lambda s: s.replace(" ", "\t", 1),
}


def map_first_string(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        out = list(value)
        for i, item in enumerate(out):
            if isinstance(item, str):
                out[i] = fn(item)
                return out
            if isinstance(item, dict):
                out[i] = {k: (fn(v) if isinstance(v, str) else v) for k, v in item.items()}
                return out
        return out
    if isinstance(value, dict):
        return {k: (fn(v) if isinstance(v, str) else v) for k, v in value.items()}
    return value


def one_node_pack(commit: str, nid: str, change) -> dict:
    pack = copy.deepcopy(shipped_pack(commit))
    node = next(n for n in pack["fragment"]["nodes"] if n["id"] == nid)
    change(node)
    pack["fragment"] = {"nodes": [node], "edges": []}
    return pack


def put_node(st, commit: str, nid: str, change) -> None:
    status, res = VincApp._ingest_pack(app_for(st), {"owner": OWNER, "import_mode": "replace",
                                                     "pack": one_node_pack(commit, nid, change)})
    assert status == 200 and res["executed"] and not res.get("partial"), res


def pack_node_of(commit: str, nid: str) -> dict:
    return next(n for n in shipped_pack(commit)["fragment"]["nodes"] if n["id"] == nid)


def apply_ids(st, ids):
    rows = rows_of(st)
    return starter_offer.apply_account(st, OWNER, rows, starter_offer.account_plan(rows), ids=ids)


class TestWhitespaceOnlyEditsAreEdits:
    @pytest.mark.parametrize("commit,ids", GENERATION_SEEDS, ids=[c for c, _ in GENERATION_SEEDS])
    def test_every_whitespace_variant_of_every_key_the_pack_changes_is_edited_and_survives_apply(
            self, store, commit, ids):
        cases = 0
        for nid in ids:
            for key in starters.key_names(nid):
                old = read_flat(pack_node_of(commit, nid), key)
                if not starters.pack_changes(nid, key) or old is starters.ABSENT:
                    continue
                for name, fn in VARIANTS.items():
                    value = map_first_string(old, fn)
                    if same_json(value, old):
                        continue
                    put_node(store, commit, nid, lambda n, k=key, v=value: write_flat(n, k, v))
                    assert same_json(read_flat(stored_node(store, nid), key), value), (nid, key, name)
                    assert key in entry(plan_of(store), nid)["keys"], (commit, nid, key, name)
                    apply_ids(store, [nid])
                    assert same_json(read_flat(stored_node(store, nid), key), value), (commit, nid, key, name)
                    cases += 1
        assert cases > 5

    def test_the_comparison_with_the_shipped_values_is_exact(self):
        mission = starters.current_value(CURATOR, "props.mission")
        assert starters.shipped_in(CURATOR, "props.mission", mission) == ["v2", "neutral"]
        for name, fn in VARIANTS.items():
            assert starters.shipped_in(CURATOR, "props.mission", fn(mission)) == [], name
        assert starters.canon("a b") != starters.canon("a  b") != starters.canon("a b")


UNMARKED_SEEDS = {(NOV_B, nid, starters.UNMARKED_KEY) for nid in (MAKER, CHECKER)}


class TestRemovedAndEmptiedKeysStay:
    @pytest.mark.parametrize("commit,ids", GENERATION_SEEDS, ids=[c for c, _ in GENERATION_SEEDS])
    def test_a_key_the_person_removed_or_emptied_does_not_come_back(self, store, commit, ids):
        cases = 0
        for nid in ids:
            for key in starters.key_names(nid):
                old = read_flat(pack_node_of(commit, nid), key)
                if not key.startswith("props.") or not starters.pack_changes(nid, key) or old is starters.ABSENT:
                    continue
                if (commit, nid, key) in UNMARKED_SEEDS:
                    continue
                states = {"removed": starters.ABSENT}
                if isinstance(old, list) and old:
                    states["emptied"] = []
                for name, value in states.items():
                    put_node(store, commit, nid, lambda n, k=key, v=value: write_flat(n, k, v))
                    before = read_flat(stored_node(store, nid), key)
                    apply_ids(store, [nid])
                    after = read_flat(stored_node(store, nid), key)
                    assert same_json(after, before), (commit, nid, key, name)
                    cases += 1
        assert cases > 5

    def test_a_v2_curator_whose_capabilities_were_removed_is_edited_the_first_pack_never_applies(self, store):
        seed(store, "v2", edits={CURATOR: lambda n: n["props"].pop("capabilities")})
        got = entry(plan_of(store), CURATOR)
        assert got["class"] == "edited" and "props.capabilities" in got["keys"]
        apply_ids(store, [CURATOR])
        assert "capabilities" not in props_of(store, CURATOR)
        assert starters.shipped_in(CURATOR, "props.capabilities", starters.ABSENT) == ["first-pack"]
        assert starters.shipped_in(CURATOR, "props.capabilities", starters.ABSENT,
                                   {**starters.current_flat(CURATOR)}) == []

    def test_a_removed_starter_mark_and_a_removed_steps_list_are_edited(self, store):
        seed(store, "v2", edits={MAKER: lambda n: n["props"].pop("starter"),
                                 REVIEW: lambda n: n["props"].pop("steps")})
        plan = plan_of(store)
        assert entry(plan, MAKER)["keys"] == ["props.starter"] and entry(plan, REVIEW)["keys"] == ["props.steps"]
        assert "props.steps" in entry(plan, REVIEW)["reason"] and "removal" in entry(plan, REVIEW)["reason"]
        apply_ids(store, [MAKER, REVIEW])
        assert "starter" not in props_of(store, MAKER) and "steps" not in props_of(store, REVIEW)

    def test_an_emptied_gates_list_of_the_first_pack_curator_is_edited(self, store):
        seed(store, FIRST_LAST, edits={CURATOR: lambda n: n["props"].__setitem__("gates", [])})
        got = entry(plan_of(store), CURATOR)
        assert got["class"] == "edited" and "props.gates" in got["keys"]
        apply_ids(store, [CURATOR])
        assert props_of(store, CURATOR)["gates"] == []

    @pytest.mark.parametrize("nid", [MAKER, CHECKER])
    def test_a_mark_removed_from_a_node_of_the_second_build_of_2026_11_04_cannot_be_told_from_the_first_build(
            self, store, nid):
        put_node(store, NOV_B, nid, lambda n: n["props"].pop("starter"))
        assert read_flat(stored_node(store, nid), "props.starter") is starters.ABSENT
        rows = rows_of(store)
        plan = starter_offer.account_plan(rows)
        assert entry(plan, nid)["class"] == "upgradable" and "props.starter" in entry(plan, nid)["update"]
        apply_ids(store, [nid])
        assert props_of(store, nid)["starter"] is True

    @pytest.mark.parametrize("commit", [FIRST, FIRST_LAST])
    def test_a_first_pack_curator_the_role_contract_migration_already_moved_is_still_upgradable(self, store, commit):
        seed(store, commit)
        report = starter_upgrade.run(store, apply=True)
        assert CURATOR in report["accounts"][0]["upgrade"]
        got = entry(plan_of(store), CURATOR)
        assert got["class"] == "upgradable" and got["keys"] == [] and got["came_with"] == "first-pack"
        apply_ids(store, [CURATOR])
        assert entry(plan_of(store), CURATOR)["class"] == "current"

    def test_a_node_seeded_from_a_build_that_shipped_absent_keys_is_still_upgradable(self, store):
        seed(store, NOV_B)
        plan = plan_of(store)
        assert plan["counts"]["edited"] == 0 and plan["counts"]["upgradable"] == 6
        seed_a = entry(plan_of(store), RESEARCH)
        assert seed_a["class"] == "upgradable"


class TestRollbackReply:
    @pytest.mark.parametrize("commit,ids", [(NOV_B, [MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW]),
                                            (NOV_A, [MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW]),
                                            (FIRST, [CURATOR]), (FIRST_LAST, [CURATOR])],
                             ids=[NOV_B, NOV_A, FIRST, FIRST_LAST])
    def test_writing_the_previous_snapshots_back_restores_byte_equal_nodes(self, store, commit, ids):
        seed(store, commit)
        rows = {r["id"]: r for r in rows_of(store)}
        before = {nid: {**stored_node(store, nid), "domain": rows[nid]["domain"]} for nid in ids}
        written = starter_offer.run(store, apply=True)["accounts"][0]["written"]
        assert sorted(written["replaced"]) == sorted(ids) and written["refused"] == []
        assert set(written["previous"]) == set(ids)
        for nid in ids:
            assert set(written["previous"][nid]) == {"title", "tags", "one_liner", "props"}
        changed = {nid for nid in ids if stored_node(store, nid) != before[nid] | {}}
        assert changed
        back = [{"id": nid, "type": "concept", "domain": before[nid]["domain"], **written["previous"][nid]}
                for nid in ids]
        res = frag.merge_fragment({"owner": OWNER, "nodes": back, "edges": []}, store=store, read_back=True)
        assert res.get("executed") is not False and not res.get("error"), res
        for nid in ids:
            now = {**stored_node(store, nid), "domain": next(r for r in rows_of(store) if r["id"] == nid)["domain"]}
            assert same_json(now, before[nid]), nid


class TestStaleProposalIsRefused:
    def test_the_proposal_carries_the_rev_of_each_stored_node_and_create_only_for_new_nodes(self, app):
        code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        assert code == 200 and res["executed"]
        code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        assert code == 200
        revs = {r["id"]: r["rev"] for r in starter_offer.role_rows(app.store, OWNER)}
        nodes = {n["id"]: n for n in offer["pack"]["fragment"]["nodes"]}
        for nid, rev in revs.items():
            assert type(rev) is int and nodes[nid]["expected_rev"] == rev
        assert nodes[CURATOR]["create_only"] is True and nodes[RECORD]["create_only"] is True
        assert "expected_rev" not in nodes[CURATOR] and "create_only" not in nodes[MAKER]

    def test_the_import_plan_keeps_the_guard_fields_through_classify_and_select(self, app):
        call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        _code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        planned = import_plan.classify(app.store, offer["pack"]["fragment"], owner=OWNER)
        nodes, _edges = import_plan.select(planned, mode=import_plan.REPLACE, replace_ids=[MAKER, CURATOR])
        got = {n["id"]: n for n in nodes}
        assert type(got[MAKER]["expected_rev"]) is int and got[CURATOR]["create_only"] is True

    def test_an_edit_between_the_preview_and_the_apply_makes_the_apply_refuse_and_write_nothing(self, app):
        call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        _code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        code, view = call(app, "POST", "/import/preview", {"owner": OWNER, "pack": offer["pack"],
                                                          "import_mode": "replace"})
        assert code == 200 and {MAKER, CHECKER} <= {i["id"] for i in view["changed"]}
        maker = {**stored_node(app.store, MAKER)}
        edited = {"id": MAKER, "type": "concept", "domain": "agent", "title": maker["title"],
                  "valid_from": "2026-01-01",
                  "props": {**maker["props"], "never": maker["props"]["never"] + ["a rule the person added"]}}
        status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [edited], "edges": []})
        assert status == 200 and res["executed"]
        concurrent = snapshot(app.store)
        code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": offer["pack"],
                                                       "import_mode": "replace", "replace_ids": [MAKER, CHECKER]})
        assert res["executed"] is False and res["error"] == "write_conflict" and res["node_id"] == MAKER
        assert snapshot(app.store) == concurrent
        assert props_of(app.store, MAKER)["never"][-1] == "a rule the person added"

    def test_after_the_refusal_a_fresh_preview_applies_and_keeps_the_concurrent_edit(self, app):
        call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        _code, stale = call(app, "GET", "/starter-offer", {"owner": OWNER})
        maker = stored_node(app.store, MAKER)
        edited = {"id": MAKER, "type": "concept", "domain": "agent", "title": maker["title"],
                  "valid_from": "2026-01-01",
                  "props": {**maker["props"], "never": maker["props"]["never"] + ["a rule the person added"]}}
        VincApp.write_ingest(app, {"owner": OWNER, "nodes": [edited], "edges": []})
        _code, refused = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": stale["pack"],
                                                            "import_mode": "replace", "replace_ids": [MAKER]})
        assert refused["error"] == "write_conflict"
        _code, fresh = call(app, "GET", "/starter-offer", {"owner": OWNER})
        assert {n["id"]: n["class"] for n in fresh["nodes"]}[MAKER] == "edited"
        code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": fresh["pack"],
                                                       "import_mode": "replace", "replace_ids": [MAKER, CHECKER]})
        assert code == 200 and res["executed"], res
        assert sorted(res["landed"]["replaced_ids"]) == [CHECKER, MAKER]
        assert props_of(app.store, MAKER)["never"][-1] == "a rule the person added"
        assert props_of(app.store, MAKER)["writes_graph"] == []

    def test_a_node_the_person_created_after_the_preview_is_not_replaced_by_the_new_node(self, app):
        call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        _code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        assert {n["id"]: n["class"] for n in offer["nodes"]}[CURATOR] == "new"
        own = {"id": CURATOR, "type": "concept", "domain": "agent", "title": "Our curator",
               "props": {"mission": "Our own curator mission.", "tier": "knowledge"}}
        status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [own], "edges": []})
        assert status == 200 and res["executed"]
        before = snapshot(app.store)
        _code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": offer["pack"],
                                                        "import_mode": "replace", "replace_ids": [CURATOR]})
        assert res["executed"] is False and res["error"] == "write_conflict"
        assert snapshot(app.store) == before
        assert props_of(app.store, CURATOR)["mission"] == "Our own curator mission."

    def test_apply_account_refuses_only_the_node_that_changed_after_it_was_read(self, store):
        seed(store, NOV_B)
        rows = rows_of(store)
        plan = starter_offer.account_plan(rows)
        maker = stored_node(store, MAKER)
        extra = {"id": MAKER, "type": "concept", "domain": "agent", "title": maker["title"],
                 "valid_from": "2026-01-01",
                 "props": {**maker["props"], "reads": ["concept:our-house-rules"]}}
        status, res = VincApp.write_ingest(app_for(store), {"owner": OWNER, "nodes": [extra], "edges": []})
        assert status == 200 and res["executed"]
        concurrent = snapshot(store)[MAKER]
        written = starter_offer.apply_account(store, OWNER, rows, plan, ids=[MAKER, CHECKER])
        assert [r["id"] for r in written["refused"]] == [MAKER] and written["refused"][0]["error"] == "write_conflict"
        assert written["replaced"] == [CHECKER] and set(written["previous"]) == {CHECKER}
        assert snapshot(store)[MAKER] == concurrent
        assert props_of(store, CHECKER)["writes_graph"] == []


def fail_node_writes(monkeypatch, st, nids):
    orig = st.run

    def boom(query, params=None, *args, **kwargs):
        if (re.search(r"\bSET\b", query) and "Concept" in query and "props" in query and params
                and any(str(params.get("id", "")).endswith(n) for n in nids)):
            raise RuntimeError("injected failure on node write")
        return orig(query, params, *args, **kwargs)
    monkeypatch.setattr(st, "run", boom)


class TestFailedWritesAreNotReportedAsApplied:
    def test_a_node_write_that_fails_is_refused_as_write_failed_and_not_listed_as_replaced(self, store, monkeypatch):
        seed(store, NOV_B)
        before = snapshot(store)
        fail_node_writes(monkeypatch, store, [MAKER])
        written = starter_offer.run(store, apply=True)["accounts"][0]["written"]
        assert MAKER not in written["replaced"] and MAKER not in written["previous"]
        assert [(r["id"], r["error"]) for r in written["refused"]] == [(MAKER, "write_failed")]
        assert "node write failed" in written["refused"][0]["warnings"][0]
        assert sorted(written["replaced"]) == sorted([CHECKER, KEEP, CURATE, RESEARCH, REVIEW])
        assert set(written["previous"]) == set(written["replaced"])
        assert snapshot(store)[MAKER] == before[MAKER]
        monkeypatch.undo()
        retry = starter_offer.run(store, apply=True)["accounts"][0]["written"]
        assert retry["replaced"] == [MAKER] and retry["refused"] == []
        assert props_of(store, MAKER)["writes_graph"] == []

    def test_a_new_node_whose_write_fails_is_refused_and_the_other_new_node_is_created(self, store, monkeypatch):
        seed(store, NOV_B)
        starter_offer.run(store, apply=True)
        fail_node_writes(monkeypatch, store, [CURATOR])
        written = starter_offer.run(store, apply=True, include_new=True)["accounts"][0]["written"]
        assert written["created"] == [RECORD]
        assert [(r["id"], r["error"]) for r in written["refused"]] == [(CURATOR, "write_failed")]
        assert CURATOR not in {r["id"] for r in rows_of(store)}
        monkeypatch.undo()
        retry = starter_offer.run(store, apply=True, include_new=True)["accounts"][0]["written"]
        assert retry["created"] == [CURATOR] and retry["refused"] == []

    def test_a_clean_apply_reports_no_refusal(self, store):
        seed(store, NOV_B)
        written = starter_offer.run(store, apply=True, include_new=True)["accounts"][0]["written"]
        assert written["refused"] == [] and len(written["replaced"]) == 6 and len(written["created"]) == 2


def edges_of(st) -> set[tuple[str, str]]:
    rows = st.run("MATCH (a:Concept)-[r]->(b:Concept) WHERE a.owner_id = $o RETURN a.concept_id AS a, b.concept_id AS b",
                  {"o": OWNER}) or []
    return {(pkns.strip(r["a"]), pkns.strip(r["b"])) for r in rows}


def delete_edge(st, src: str, dst: str) -> None:
    st.run("MATCH (a:Concept {concept_id: $a})-[r]->(b:Concept {concept_id: $b}) DELETE r",
           {"a": pkns.key(OWNER, src), "b": pkns.key(OWNER, dst)})
    assert (src, dst) not in edges_of(st)


class TestEdgesThePersonDeletedStayDeleted:
    def test_an_edge_between_two_existing_nodes_that_was_deleted_does_not_come_back(self, store):
        seed(store, NOV_B)
        assert (RESEARCH, MAKER) in edges_of(store)
        delete_edge(store, RESEARCH, MAKER)
        kept = edges_of(store)
        starter_offer.run(store, apply=True, include_new=True)
        got = edges_of(store)
        assert (RESEARCH, MAKER) not in got
        assert kept <= got
        assert {(KEEP, CURATOR), (CURATE, CURATOR), (RECORD, CURATOR)} <= got
        assert got - kept == {(KEEP, CURATOR), (CURATE, CURATOR), (RECORD, CURATOR)}

    def test_an_edge_to_a_node_created_by_an_earlier_apply_stays_deleted_after_a_later_one(self, store):
        seed(store, NOV_B)
        starter_offer.run(store, apply=True, ids=[CURATOR, RECORD])
        assert (KEEP, CURATOR) in edges_of(store)
        delete_edge(store, KEEP, CURATOR)
        starter_offer.run(store, apply=True)
        assert (KEEP, CURATOR) not in edges_of(store)
        assert props_of(store, KEEP)["agent"] == CURATOR

    def test_an_upgraded_procedure_gets_no_edge_to_a_curator_that_already_existed(self, store):
        seed(store, NOV_B)
        own = {"id": CURATOR, "type": "concept", "domain": "agent", "title": "Our curator",
               "props": {"mission": "Our own curator mission.", "tier": "knowledge"}}
        status, res = VincApp.write_ingest(app_for(store), {"owner": OWNER, "nodes": [own], "edges": []})
        assert status == 200 and res["executed"]
        assert (KEEP, CURATOR) not in edges_of(store)
        written = starter_offer.run(store, apply=True, ids=[KEEP])["accounts"][0]["written"]
        assert written["replaced"] == [KEEP] and props_of(store, KEEP)["agent"] == CURATOR
        assert (KEEP, CURATOR) not in edges_of(store)

    def test_the_proposal_carries_only_edges_with_a_new_end_and_the_import_never_restores_a_deleted_one(self, app):
        call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": shipped_pack(NOV_B)})
        _code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        assert {(e["from"], e["to"]) for e in offer["pack"]["fragment"]["edges"]} == {
            (KEEP, CURATOR), (CURATE, CURATOR), (RECORD, CURATOR)}
        delete_edge(app.store, CHECKER, MAKER)
        code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": offer["pack"], "import_mode": "replace",
                                                       "replace_ids": [MAKER, CHECKER, KEEP]})
        assert code == 200 and res["executed"] and not res.get("partial"), res
        got = edges_of(app.store)
        assert (CHECKER, MAKER) not in got and {(KEEP, CURATOR), (CURATE, CURATOR), (RECORD, CURATOR)} <= got


class TestNodeWithoutRevIsNotOffered:
    def unguarded(self, st, commit=NOV_B):
        seed(st, commit)
        rows = rows_of(st)
        for r in rows:
            if r["id"] == MAKER:
                r["rev"] = None
        return rows

    def test_a_node_with_no_rev_is_edited_with_the_reason_and_nothing_to_update(self, store):
        rows = self.unguarded(store)
        got = entry(starter_offer.account_plan(rows), MAKER)
        assert got["class"] == "edited" and got["update"] == [] and "rev" in got["keys"]
        assert got["reasons"]["rev"] == "no rev, cannot guard" and "no rev, cannot guard" in got["reason"]
        assert starter_offer.account_plan(rows)["counts"] == {"new": 2, "current": 0, "upgradable": 5, "edited": 1}

    def test_apply_does_not_write_a_node_with_no_rev_even_when_it_is_named(self, store):
        rows = self.unguarded(store)
        plan = starter_offer.account_plan(rows)
        before = snapshot(store)
        written = starter_offer.apply_account(store, OWNER, rows, plan, ids=[MAKER])
        assert written == {"replaced": [], "created": [], "refused": [], "previous": {}}
        assert snapshot(store) == before

    def test_the_proposal_leaves_a_node_with_no_rev_as_stored_and_the_offer_does_not_count_it(self, store):
        rows = self.unguarded(store)
        plan = starter_offer.account_plan(rows)
        node = next(n for n in starter_offer.proposal_pack(rows, plan)["fragment"]["nodes"] if n["id"] == MAKER)
        assert "expected_rev" not in node and node["props"] == props_of(store, MAKER)
        assert starter_offer.situation_offer(rows, "")["count"] == 7

    def test_a_node_with_no_rev_that_has_nothing_to_update_stays_current(self, store):
        seed(store, "v2")
        rows = rows_of(store)
        for r in rows:
            r["rev"] = None
        assert starter_offer.account_plan(rows)["counts"] == {"new": 0, "current": 8, "upgradable": 0, "edited": 0}
