from __future__ import annotations

import copy
import io
import json
import random
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from api import cli, cli_target, docstore, graphmd, starter_offer, starters
from api.server import VincApp
from store import pkns
from store.backend import open_store
from store.config import load_config
from tests.core.test_first_contact_store import OWNER, app_for, ingest, situation, store  # noqa: F401
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "starter_packs"
MAKER, CHECKER, CURATOR = "concept:agent-maker", "concept:agent-checker", "concept:agent-curator"
RECORD = "concept:procedure-record-in-the-graph"
KEEP, CURATE = "concept:procedure-keep-the-graph-honest", "concept:procedure-curate-documents"
RESEARCH, REVIEW = "concept:procedure-research-from-measurement", "concept:procedure-review-claims"
FIRST, FIRST_LAST, NOV_A, NOV_B = "0fb7efb1", "50fc56a7", "2a6d82ec", "fd210056"
LEFT_OUT = ("concept:agent-steward", "concept:agent-researcher", "concept:agent-reviewer")


def shipped_pack(commit: str) -> dict:
    if commit == "v2":
        return starters.pack_share()
    return json.loads((FIXTURES / f"{commit}.json").read_text(encoding="utf-8"))


def seed(st, commit: str, owner: str = OWNER, edits=None) -> dict:
    pack = copy.deepcopy(shipped_pack(commit))
    for nid, change in (edits or {}).items():
        node = next(n for n in pack["fragment"]["nodes"] if n["id"] == nid)
        change(node)
    status, res = VincApp._ingest_pack(app_for(st), {"owner": owner, "pack": pack})
    assert status == 200 and res["executed"] and not res.get("partial"), res
    return pack


def rows_of(st, owner: str = OWNER):
    return starter_offer.role_rows(st, owner)


def plan_of(st, owner: str = OWNER) -> dict:
    return starter_offer.account_plan(rows_of(st, owner))


def classes(plan: dict) -> dict:
    return {n["id"]: n["class"] for n in plan["nodes"]}


def entry(plan: dict, nid: str) -> dict:
    return next(n for n in plan["nodes"] if n["id"] == nid)


def snapshot(st, owner: str = OWNER) -> dict:
    rows = st.run("MATCH (c:Concept) WHERE c.owner_id = $o RETURN c.concept_id AS id, c.title AS title, "
                  "c.domain AS domain, c.tags AS tags, c.one_liner AS one_liner, c.props AS props, "
                  "c.rev AS rev", {"o": owner}) or []
    return {pkns.strip(r["id"]): json.dumps({k: v for k, v in r.items() if k != "id"}, sort_keys=True,
                                            default=str) for r in rows}


def props_of(st, nid: str, owner: str = OWNER) -> dict:
    return next(r["props"] for r in rows_of(st, owner) if r["id"] == nid)


def edge_count(st) -> int:
    return (st.run("MATCH (a)-[r]->(b) RETURN count(r) AS n") or [{"n": 0}])[0]["n"]


def extend_never(node):
    node["props"]["never"] = list(node["props"]["never"]) + ["publish a draft without asking"]


def set_mission(node):
    node["props"]["mission"] = "Keep our graph tidy, our way."


def test_a_space_seeded_with_v2_is_current_and_offers_nothing(store):
    seed(store, "v2")
    plan = plan_of(store)
    assert set(classes(plan).values()) == {"current"} and plan["seeded"] is True
    assert "offer" not in situation(store)


def test_a_space_seeded_with_the_pack_of_2026_11_04_is_upgradable_and_offered_the_curator(store):
    seed(store, NOV_B)
    plan = plan_of(store)
    assert plan["counts"] == {"new": 2, "current": 0, "upgradable": 6, "edited": 0}
    assert classes(plan)[CURATOR] == classes(plan)[RECORD] == "new"
    assert entry(plan, MAKER)["update"] == ["props.disallowed_tools", "props.never", "props.procedures", "props.tool_note", "props.writes_graph"]
    assert "props.agent" in entry(plan, KEEP)["update"] and "title" in entry(plan, KEEP)["update"]
    assert entry(plan, KEEP)["came_with"] == "pack-2026-11-04"
    offer = situation(store)["offer"]
    assert offer["count"] == 8 and "2 to add, 6 to update" in offer["text"]


def test_a_maker_and_checker_without_the_starter_mark_that_match_2a6d82ec_are_upgradable_not_edited(store):
    seed(store, NOV_A)
    plan = plan_of(store)
    assert plan["counts"] == {"new": 2, "current": 0, "upgradable": 6, "edited": 0}
    for nid in (MAKER, CHECKER):
        got = entry(plan, nid)
        assert got["class"] == "upgradable" and got["keys"] == [] and got["came_with"] == "pack-2026-11-04"
        assert "props.starter" in got["update"]
    assert situation(store)["offer"]["count"] == 8
    before = snapshot(store)
    written = starter_offer.run(store, apply=True)["accounts"][0]["written"]
    assert sorted(written["replaced"]) == sorted([MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW])
    snap = snapshot(store)
    assert snap[MAKER] != before[MAKER] and snap[CHECKER] != before[CHECKER]
    assert props_of(store, MAKER) == starters.pack_node(MAKER)["props"]
    assert props_of(store, CHECKER) == starters.pack_node(CHECKER)["props"]
    assert props_of(store, MAKER)["starter"] is True


def test_a_space_seeded_from_2a6d82ec_ends_a_bulk_apply_with_no_offer_left(store):
    seed(store, NOV_A)
    assert situation(store)["offer"]["count"] == 8
    report = starter_offer.run(store, apply=True, include_new=True)
    written = report["accounts"][0]["written"]
    assert sorted(written["replaced"]) == sorted([MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW])
    assert sorted(written["created"]) == sorted([CURATOR, RECORD]) and written["refused"] == []
    plan = plan_of(store)
    assert plan["counts"] == {"new": 0, "current": 8, "upgradable": 0, "edited": 0}
    assert starter_offer.offered(plan, None) == 0
    assert "offer" not in situation(store)
    after = snapshot(store)
    again = starter_offer.run(store, apply=True, include_new=True)
    assert again["accounts"][0]["written"] == {"replaced": [], "created": [], "refused": [], "previous": {}}
    assert snapshot(store) == after


def add_key(node):
    node["props"]["person_added"] = {"note": "mine"}


def drop_tool_note(node):
    node["props"].pop("tool_note")


@pytest.mark.parametrize("change", [extend_never, add_key, drop_tool_note, set_mission],
                         ids=["extended-never", "added-key", "removed-tool-note", "changed-mission"])
def test_a_maker_without_the_starter_mark_stays_edited_when_anything_else_differs_from_2a6d82ec(store, change):
    seed(store, NOV_A, edits={MAKER: change})
    plan = plan_of(store)
    got = entry(plan, MAKER)
    assert got["class"] == "edited" and "props.starter" in got["keys"], got
    assert entry(plan, CHECKER)["class"] == "upgradable"
    before = snapshot(store)[MAKER]
    starter_offer.run(store, apply=True, include_new=True)
    assert snapshot(store)[MAKER] == before
    assert "starter" not in props_of(store, MAKER)


def test_a_v2_maker_whose_starter_mark_was_removed_stays_edited_because_its_other_keys_are_not_2a6d82ec(store):
    seed(store, "v2", edits={MAKER: lambda n: n["props"].pop("starter")})
    got = entry(plan_of(store), MAKER)
    assert got["class"] == "edited" and got["keys"] == ["props.starter"]
    before = snapshot(store)[MAKER]
    starter_offer.run(store, apply=True, include_new=True)
    assert snapshot(store)[MAKER] == before


def test_the_old_document_curator_is_upgradable_and_the_three_others_are_not_in_the_pack(store):
    seed(store, FIRST)
    plan = plan_of(store)
    assert len(plan["nodes"]) == 8 and not {n["id"] for n in plan["nodes"]} & set(LEFT_OUT)
    assert classes(plan)[CURATOR] == "upgradable"
    assert entry(plan, CURATOR)["came_with"] == "first-pack"
    assert [c for c in classes(plan).values()].count("new") == 7
    assert "props.mission" in entry(plan, CURATOR)["update"] and "title" in entry(plan, CURATOR)["update"]


def test_a_document_curator_whose_mission_was_changed_is_edited_with_the_key_and_the_reason(store):
    seed(store, FIRST, edits={CURATOR: set_mission})
    got = entry(plan_of(store), CURATOR)
    assert got["class"] == "edited" and got["keys"] == ["props.mission"]
    assert "props.mission" in got["reasons"] and "first Default Agents pack of 2026-09-05" in got["reason"]
    assert "props.mission" not in got["update"] and "title" in got["update"]


def test_a_v2_curator_with_an_edited_mission_names_the_pack_it_came_with(store):
    seed(store, "v2", edits={CURATOR: set_mission})
    got = entry(plan_of(store), CURATOR)
    assert got["class"] == "edited" and got["keys"] == ["props.mission"] and got["update"] == []
    assert "Default Agents pack of 2026-12-02" in got["reason"]
    assert "2026-09-05" not in got["reason"] and "2026-11-04" not in got["reason"]
    assert got["came_with"] == "neutral"


def test_an_extended_never_is_edited_and_a_filled_reads_is_not_a_change_the_pack_makes(store):
    def edit(node):
        extend_never(node)
        node["props"]["reads"] = ["concept:our-house-rules"]
    seed(store, NOV_B, edits={MAKER: edit})
    got = entry(plan_of(store), MAKER)
    assert got["class"] == "edited" and got["keys"] == ["props.never"]
    assert "props.reads" not in got["keys"] + got["update"]
    assert "Default Agents pack of 2026-11-04" in got["reason"]


def test_the_plan_marks_a_missing_node_new_and_a_removed_shipped_key_edited_not_current(store):
    seed(store, "v2", edits={CHECKER: lambda n: n["props"].pop("tool_note")})
    plan = plan_of(store)
    assert classes(plan)[CHECKER] == "edited" and entry(plan, CHECKER)["keys"] == ["props.tool_note"]
    assert starter_offer.account_plan([r for r in rows_of(store) if r["id"] != MAKER])["counts"]["new"] == 1


def test_the_dry_run_is_the_default_and_writes_nothing(store):
    seed(store, NOV_B)
    before = snapshot(store)
    report = starter_offer.run(store)
    assert report["applied"] is False and report["counts"]["upgradable"] == 6
    assert report["counts"]["accounts"] == 1 and report["counts"]["seeded"] == 1
    assert "written" not in report["accounts"][0]
    assert snapshot(store) == before


def test_apply_upgrades_the_upgradable_nodes_and_a_second_apply_writes_nothing(store):
    seed(store, NOV_B)
    report = starter_offer.run(store, apply=True)
    written = report["accounts"][0]["written"]
    assert sorted(written["replaced"]) == sorted([MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW])
    assert written["created"] == []
    plan = plan_of(store)
    assert plan["counts"] == {"new": 2, "current": 6, "upgradable": 0, "edited": 0}
    once = snapshot(store)
    again = starter_offer.run(store, apply=True)
    assert again["accounts"][0]["written"] == {"replaced": [], "created": [], "refused": [], "previous": {}}
    assert snapshot(store) == once
    assert props_of(store, MAKER) == starters.pack_node(MAKER)["props"]
    assert props_of(store, KEEP)["agent"] == CURATOR


def test_apply_with_include_new_adds_the_missing_nodes_and_their_edges_once(store):
    seed(store, NOV_B)
    edges = edge_count(store)
    first = starter_offer.run(store, apply=True, include_new=True)
    assert sorted(first["accounts"][0]["written"]["created"]) == sorted([CURATOR, RECORD])
    assert set(classes(plan_of(store)).values()) == {"current"}
    assert edge_count(store) > edges
    after = snapshot(store)
    again = starter_offer.run(store, apply=True, include_new=True)
    assert again["accounts"][0]["written"] == {"replaced": [], "created": [], "refused": [], "previous": {}}
    assert snapshot(store) == after


def test_the_previous_props_in_the_reply_write_a_node_back(store):
    seed(store, NOV_B)
    before = props_of(store, MAKER)
    report = starter_offer.run(store, apply=True, ids=[MAKER])
    written = report["accounts"][0]["written"]
    assert written["replaced"] == [MAKER] and written["previous"][MAKER]["props"] == before
    assert props_of(store, MAKER) != before


def test_the_first_pack_roles_outside_the_pack_are_not_touched(store):
    seed(store, FIRST)
    before = {k: v for k, v in snapshot(store).items() if k in LEFT_OUT}
    assert set(before) == set(LEFT_OUT)
    starter_offer.run(store, apply=True, include_new=True)
    after = snapshot(store)
    assert {k: after[k] for k in LEFT_OUT} == before
    assert classes(plan_of(store))[CURATOR] == "current"


def test_an_edited_node_is_never_written_by_the_bulk_apply(store):
    seed(store, NOV_B, edits={MAKER: extend_never})
    before = snapshot(store)[MAKER]
    report = starter_offer.run(store, apply=True)
    assert MAKER not in report["accounts"][0]["written"]["replaced"]
    assert snapshot(store)[MAKER] == before


def test_a_person_who_names_an_edited_node_takes_its_unedited_keys_and_keeps_the_edited_one(store):
    seed(store, NOV_B, edits={MAKER: extend_never})
    keep = props_of(store, MAKER)["never"]
    report = starter_offer.run(store, apply=True, ids=[MAKER])
    assert report["accounts"][0]["written"]["replaced"] == [MAKER]
    got = props_of(store, MAKER)
    assert got["never"] == keep
    assert got["writes_graph"] == [] and got["procedures"] == starters.pack_node(MAKER)["props"]["procedures"]
    assert starter_offer.run(store, apply=True, ids=[MAKER])["accounts"][0]["written"]["replaced"] == []


def person_value(old, rng: random.Random):
    tag = f"mine {rng.randint(1000, 9999)}"
    if old is starters.ABSENT:
        return tag
    if isinstance(old, bool):
        return not old
    if isinstance(old, str):
        return old + " " + tag
    if isinstance(old, list):
        if old and isinstance(old[0], dict):
            out = copy.deepcopy(old)
            out[0] = {**out[0], "note": tag}
            return out
        return list(old) + [tag]
    if isinstance(old, dict):
        return {**old, "mine": tag}
    return old


def read_flat(node: dict, key: str):
    if key.startswith("props."):
        return node["props"].get(key[6:], starters.ABSENT)
    return node.get(key, starters.ABSENT)


def write_flat(node: dict, key: str, value):
    target = node["props"] if key.startswith("props.") else node
    name = key[6:] if key.startswith("props.") else key
    if value is starters.ABSENT:
        target.pop(name, None)
    else:
        target[name] = value


def stored_node(st, nid: str, owner: str = OWNER) -> dict:
    row = next(r for r in rows_of(st, owner) if r["id"] == nid)
    return {"title": row["title"], "tags": row["tags"], "one_liner": row["one_liner"], "props": row["props"]}


def same_json(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


GENERATION_SEEDS = [(FIRST, [CURATOR]), (FIRST_LAST, [CURATOR]),
                    (NOV_A, [MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW]),
                    (NOV_B, [MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW]), ("v2", list(starters.PACK_IDS))]


def edited_pack(commit: str, ids, rng: random.Random, share: float):
    pack = copy.deepcopy(shipped_pack(commit))
    person = {}
    for node in pack["fragment"]["nodes"]:
        nid = node["id"]
        if nid not in ids:
            continue
        for key in starters.key_names(nid):
            if not starters.pack_changes(nid, key) or rng.random() > share:
                continue
            value = person_value(read_flat(node, key), rng)
            if starters.shipped_in(nid, key, value):
                continue
            write_flat(node, key, value)
            person[(nid, key)] = value
        node["props"]["person_added"] = {"note": f"mine {nid}"}
    return pack, person


@pytest.mark.parametrize("commit,ids", GENERATION_SEEDS, ids=[c for c, _ in GENERATION_SEEDS])
@pytest.mark.parametrize("round_", range(6))
def test_no_key_a_person_edited_is_changed_by_apply_and_added_keys_stay(store, commit, ids, round_):
    rng = random.Random(f"{commit}-{round_}")
    pack, person = edited_pack(commit, ids, rng, share=[0.15, 0.3, 0.5, 0.7, 0.9, 1.0][round_])
    status, res = VincApp._ingest_pack(app_for(store), {"owner": OWNER, "pack": pack})
    assert status == 200 and res["executed"] and not res.get("partial"), res
    before = {nid: stored_node(store, nid) for nid in ids}
    for (nid, key), value in person.items():
        assert same_json(read_flat(before[nid], key), value), (nid, key)
    count = len(rows_of(store))
    starter_offer.run(store, apply=True, ids=list(starters.PACK_IDS), include_new=True)
    assert len(rows_of(store)) >= count
    for nid in ids:
        after = stored_node(store, nid)
        assert after["props"]["person_added"] == {"note": f"mine {nid}"}
        for (n, key), value in person.items():
            if n == nid:
                assert same_json(read_flat(after, key), value), (commit, round_, nid, key)
    again = snapshot(store)
    starter_offer.run(store, apply=True, ids=list(starters.PACK_IDS), include_new=True)
    assert snapshot(store) == again


SINGLE = [(MAKER, NOV_B), (CHECKER, NOV_A), (KEEP, NOV_B), (CURATE, NOV_A), (RESEARCH, NOV_B), (REVIEW, NOV_A),
          (CURATOR, FIRST), (CURATOR, FIRST_LAST), (MAKER, "v2"), (CURATOR, "v2")]


@pytest.mark.parametrize("nid,commit", SINGLE, ids=[f"{n.split(':')[1]}-{c}" for n, c in SINGLE])
def test_a_single_edited_key_survives_apply_and_every_other_key_the_pack_changes_still_upgrades(store, nid, commit):
    rng = random.Random(f"{nid}{commit}")
    tried = 0
    for key in starters.key_names(nid):
        if not starters.pack_changes(nid, key):
            continue
        pack = copy.deepcopy(shipped_pack(commit))
        node = next(n for n in pack["fragment"]["nodes"] if n["id"] == nid)
        value = person_value(read_flat(node, key), rng)
        if starters.shipped_in(nid, key, value):
            continue
        write_flat(node, key, value)
        status, res = VincApp._ingest_pack(app_for(store), {"owner": OWNER, "pack": pack, "import_mode": "replace"})
        assert status == 200 and res["executed"], (key, res)
        assert same_json(read_flat(stored_node(store, nid), key), value), key
        tried += 1
        rows = rows_of(store)
        plan = starter_offer.account_plan(rows)
        assert key in entry(plan, nid)["keys"], (nid, commit, key)
        extra = set(entry(plan, nid)["keys"]) - {key}
        assert all(starters.is_empty(read_flat(stored_node(store, nid), k)) for k in extra), (nid, commit, key, extra)
        starter_offer.apply_account(store, OWNER, rows, plan, ids=[nid])
        after = stored_node(store, nid)
        assert same_json(read_flat(after, key), value), (nid, commit, key)
        others = [k for k in starters.key_names(nid) if k not in [key, *extra] and starters.pack_changes(nid, k)]
        want = starters.current_flat(nid)
        for other in others:
            assert same_json(read_flat(after, other), want.get(other, starters.ABSENT)
                             if other in want else starters.ABSENT), (nid, commit, key, other)
    assert tried >= 3


def test_a_node_the_person_deleted_is_not_recreated_by_the_bulk_apply_and_none_is_deleted(store):
    seed(store, NOV_B)
    keep = [r for r in rows_of(store) if r["id"] != RESEARCH]
    plan = starter_offer.account_plan(keep)
    assert classes(plan)[RESEARCH] == "new"
    ids_before = {r["id"] for r in rows_of(store)}
    starter_offer.run(store, apply=True)
    assert {r["id"] for r in rows_of(store)} >= ids_before


def test_the_situation_offer_is_read_only_and_repeated_calls_write_nothing(store):
    seed(store, NOV_B)
    before = snapshot(store)
    edges = edge_count(store)
    first = situation(store)["offer"]
    for _ in range(3):
        assert situation(store)["offer"] == first
    assert snapshot(store) == before and edge_count(store) == edges
    assert set(first) == {"count", "text"} and first["count"] == 8
    assert "do not apply it yourself" in first["text"]


def test_the_situation_offer_is_absent_when_nothing_is_on_offer_or_the_space_was_never_seeded(store):
    assert "offer" not in situation(store)
    own = {"id": MAKER, "type": "concept", "title": "Maker", "domain": "agent",
           "props": {"mission": "Ship the package end to end.", "tier": "execute"}}
    ingest(store, [own])
    assert plan_of(store)["seeded"] is False
    assert "offer" not in situation(store)
    assert starter_offer.situation_offer(rows_of(store), "") is None


def test_a_space_seeded_with_v2_has_no_offer_text(store):
    seed(store, "v2")
    assert starter_offer.situation_offer(rows_of(store), "") is None


def test_the_offer_goes_away_once_the_person_has_taken_everything(store):
    seed(store, NOV_B)
    assert "offer" in situation(store)
    starter_offer.run(store, apply=True, include_new=True)
    assert "offer" not in situation(store)


DROPPED = ("Who writes", "Read before you write", "Ids", "How big is one concept", "Topics")


def old_copy(st, drop=DROPPED) -> str:
    text = graphmd.build(st, owner=OWNER, day="2026-10-01")["text"]
    out, skipping = [], False
    for line in text.split("\n"):
        if line.startswith("## "):
            skipping = graphmd._TAG_RE.sub("", line[3:]).strip() in drop
        if graphmd.GEN_START_RE.match(line):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out).replace("The house style for writing", "Our own house style for writing")


def put_graph_md(st, text: str) -> str:
    doc_id = docstore.resolve_conventions_doc_id(st, OWNER)
    res = docstore.put_doc(st, owner=OWNER, text=text, doc_id=doc_id, title="GRAPH.md", origin=graphmd.CONVENTIONS_ORIGIN)
    assert res.get("executed"), res
    return doc_id


def test_the_graph_md_offer_lists_only_the_missing_section_titles(store):
    OLD = old_copy(store)
    put_graph_md(store, OLD)
    got = starter_offer.read(store, OWNER)["graph_md"]
    assert got["sections"] == ["Who writes", "Read before you write", "Ids", "How big is one concept", "Topics"]
    for title in ("What this is", "Validity", "Do not"):
        assert title not in got["sections"]
    assert got["expected_content_hash"]


def test_the_graph_md_proposal_keeps_every_existing_line_and_adds_only_the_missing_sections(store):
    OLD = old_copy(store)
    put_graph_md(store, OLD)
    got = starter_offer.read(store, OWNER)["graph_md"]
    proposed = got["proposed_text"]
    old_lines = OLD.splitlines()
    new_lines = proposed.splitlines()
    it = iter(new_lines)
    assert all(line in it for line in old_lines)
    assert [h for h in new_lines if h.startswith("## ")].count("## What this is [this graph decides]") == 1
    assert graphmd.missing_sections(proposed) == []
    assert not [f for f in graphmd.check(proposed)["findings"] if f["level"] == "BLOCK"]


def test_the_graph_md_offer_applies_only_on_a_matching_expected_content_hash(store):
    OLD = old_copy(store)
    doc_id = put_graph_md(store, OLD)
    got = starter_offer.read(store, OWNER)["graph_md"]
    stale = put_graph_md_edit(store, doc_id, OLD + "\nA line a person added meanwhile.\n")
    assert stale != got["expected_content_hash"]
    refused = docstore.put_doc(store, owner=OWNER, text=got["proposed_text"], doc_id=doc_id, title="GRAPH.md",
                               expected_content_hash=got["expected_content_hash"], origin=graphmd.CONVENTIONS_ORIGIN)
    assert refused["executed"] is False and refused["error"] == "write_conflict"
    assert refused["current_content_hash"] == stale
    text, _h = starter_offer.stored_graph_md(store, OWNER)
    assert "A line a person added meanwhile." in text and "## Ids" not in text
    fresh = starter_offer.read(store, OWNER)["graph_md"]
    res = docstore.put_doc(store, owner=OWNER, text=fresh["proposed_text"], doc_id=doc_id, title="GRAPH.md",
                           expected_content_hash=fresh["expected_content_hash"], origin=graphmd.CONVENTIONS_ORIGIN)
    assert res.get("executed")
    text, _h = starter_offer.stored_graph_md(store, OWNER)
    assert text == fresh["proposed_text"] and "A line a person added meanwhile." in text
    assert "graph_md" not in starter_offer.read(store, OWNER)


def put_graph_md_edit(st, doc_id: str, text: str) -> str:
    res = docstore.put_doc(st, owner=OWNER, text=text, doc_id=doc_id, title="GRAPH.md", origin=graphmd.CONVENTIONS_ORIGIN)
    assert res.get("executed"), res
    return starter_offer.stored_graph_md(st, OWNER)[1]


def test_a_space_without_a_stored_graph_md_or_with_every_section_has_no_graph_md_offer(store):
    assert "graph_md" not in starter_offer.read(store, OWNER)
    put_graph_md(store, graphmd.build(store, owner=OWNER, day="2026-11-28")["text"])
    assert "graph_md" not in starter_offer.read(store, OWNER)


def test_a_korean_stored_copy_is_offered_korean_titles_only(store):
    ko = graphmd.build(store, owner=OWNER, lang="ko", day="2026-11-28")["text"]
    trimmed = ko.replace("## 유효구간", "## 우리의 유효구간").replace("## id 짓는 법", "## 우리의 id 규칙")
    put_graph_md(store, trimmed)
    got = starter_offer.read(store, OWNER)["graph_md"]
    assert got["sections"] == ["id 짓는 법", "유효구간"]


def test_the_graph_md_sections_count_in_the_offer_of_a_seeded_space(store):
    seed(store, "v2")
    OLD = old_copy(store)
    put_graph_md(store, OLD)
    offer = situation(store)["offer"]
    assert offer["count"] == 5 and "5 GRAPH.md sections to add" in offer["text"]


@pytest.fixture(params=["0", "1"], ids=["plain", "namespaced"])
def app(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", request.param)
    a = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    yield a
    a.close()


def call(app, method, path, body):
    from api import routes
    return routes.dispatch(app, method, path, body)


def test_the_offer_route_gives_a_pack_the_import_flow_applies_only_to_the_ticked_ids(app):
    pack = copy.deepcopy(shipped_pack(NOV_B))
    maker = next(n for n in pack["fragment"]["nodes"] if n["id"] == MAKER)
    extend_never(maker)
    code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": pack})
    assert code == 200 and res["executed"]
    mine = starter_offer.role_rows(app.store, OWNER)
    edited_never = next(r for r in mine if r["id"] == MAKER)["props"]["never"]
    code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
    assert code == 200 and offer["executed"] and offer["offered"] == 8
    assert {n["id"]: n["class"] for n in offer["nodes"]}[MAKER] == "edited"
    code, view = call(app, "POST", "/import/preview", {"owner": OWNER, "pack": offer["pack"],
                                                      "import_mode": "replace"})
    assert code == 200 and view["executed"]
    changed = {i["id"] for i in view["changed"] if i["kind"] != "edge"}
    assert changed == {MAKER, CHECKER, KEEP, CURATE, RESEARCH, REVIEW}
    assert {i["id"] for i in view["new"] if i["kind"] != "edge"} == {CURATOR, RECORD}
    before = snapshot(app.store)
    code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": offer["pack"], "import_mode": "replace",
                                                   "replace_ids": [CHECKER, MAKER]})
    assert code == 200 and res["executed"], res
    assert sorted(res["landed"]["replaced_ids"]) == [CHECKER, MAKER]
    after = snapshot(app.store)
    for nid in before:
        if before[nid] != after[nid] and nid not in (CHECKER, MAKER):
            old, new = json.loads(before[nid]), json.loads(after[nid])
            assert {k for k in old if old[k] != new[k]} <= {"rev"}, nid
    assert {k for k in before if json.loads(before[k])["props"] != json.loads(after[k])["props"]} == {CHECKER, MAKER}
    assert next(r for r in starter_offer.role_rows(app.store, OWNER) if r["id"] == MAKER)["props"]["never"] == edited_never


def test_the_offer_route_reads_only(app):
    seed_app = copy.deepcopy(shipped_pack(NOV_A))
    code, res = call(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": seed_app})
    assert code == 200 and res["executed"]
    before = snapshot(app.store)
    for _ in range(2):
        code, offer = call(app, "GET", "/starter-offer", {"owner": OWNER})
        assert code == 200 and offer["counts"] == {"new": 2, "current": 0, "upgradable": 6, "edited": 0}
    assert snapshot(app.store) == before


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_TARGET", raising=False)
    monkeypatch.setattr(cli_target, "read_local_config", lambda: {})
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("VINC_PK_NAMESPACED", "1")
    path = str(tmp_path / "db")
    st = open_store(load_config({"data_dir": path, "embedding_dim": 4}))
    st.provision(dim=4)
    try:
        seed(st, NOV_B)
        seed(st, FIRST, owner="user:older-account")
    finally:
        st.close()
    return path


def invoke(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--format", "json", *args])
    return code, out.getvalue(), err.getvalue()


def test_the_cli_pack_verb_dry_runs_by_default_and_applies_upgradable_nodes_once(data):
    code, out, err = invoke(["migrate-starter-roles", "--data", data, "--pack"])
    assert code == 0, err
    dry = json.loads(out)
    assert dry["kind"] == "starter-offer" and dry["applied"] is False
    assert dry["counts"]["accounts"] == 2 and dry["counts"]["upgradable"] == 7
    assert dry["counts"]["edited"] == 0 and dry["counts"]["new"] == 2 + 7
    code, out, err = invoke(["migrate-starter-roles", "--data", data, "--pack", "--apply"])
    assert code == 0, err
    done = json.loads(out)
    assert done["applied"] is True
    assert sum(len(a["written"]["replaced"]) for a in done["accounts"]) == 7
    assert sum(len(a["written"]["created"]) for a in done["accounts"]) == 0
    code, out, _ = invoke(["migrate-starter-roles", "--data", data, "--pack", "--apply"])
    again = json.loads(out)
    assert code == 0 and again["counts"]["upgradable"] == 0
    assert sum(len(a["written"]["replaced"]) for a in again["accounts"]) == 0


def test_the_cli_pack_verb_takes_a_space_seeded_from_2a6d82ec_to_no_offer_left(tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_TARGET", raising=False)
    monkeypatch.setattr(cli_target, "read_local_config", lambda: {})
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("VINC_PK_NAMESPACED", "1")
    path = str(tmp_path / "db")
    st = open_store(load_config({"data_dir": path, "embedding_dim": 4}))
    st.provision(dim=4)
    try:
        seed(st, NOV_A)
    finally:
        st.close()
    code, out, err = invoke(["migrate-starter-roles", "--data", path, "--pack"])
    assert code == 0, err
    dry = json.loads(out)
    assert dry["counts"]["edited"] == 0 and dry["counts"]["upgradable"] == 6 and dry["counts"]["offered"] == 1
    code, out, err = invoke(["migrate-starter-roles", "--data", path, "--pack", "--apply", "--include-new"])
    assert code == 0, err
    done = json.loads(out)
    assert sum(len(a["written"]["replaced"]) for a in done["accounts"]) == 6
    assert sum(len(a["written"]["created"]) for a in done["accounts"]) == 2
    code, out, _ = invoke(["migrate-starter-roles", "--data", path, "--pack"])
    after = json.loads(out)
    assert code == 0 and after["counts"]["offered"] == 0 and after["counts"]["edited"] == 0
    assert after["counts"]["upgradable"] == 0 and after["counts"]["new"] == 0


def test_the_cli_pack_verb_without_pack_is_still_the_contract_migration(data):
    code, out, err = invoke(["migrate-starter-roles", "--data", data])
    assert code == 0, err
    assert json.loads(out)["kind"] == "migrate-starter-roles"


def test_a_store_read_with_the_wrong_key_mode_is_refused_before_any_write(store, monkeypatch):
    from api import starter_upgrade
    seed(store, NOV_B)
    before = snapshot(store)
    flipped = "0" if pkns.enabled() else "1"
    monkeypatch.setenv("VINC_PK_NAMESPACED", flipped)
    with pytest.raises(starter_upgrade.KeyModeMismatch):
        starter_offer.run(store, apply=True)
    monkeypatch.undo()
    assert snapshot(store) == before


def test_a_space_seeded_with_the_v2_build_moves_to_the_neutral_contract_with_the_same_claude_code_tools(store):
    from vinc_mcp import roles, roles_render
    seed(store, "49c831f6")
    plan = plan_of(store)
    adapter = roles.adapter_for("claude")
    roles_ = (MAKER, CHECKER, CURATOR)
    before = {nid: set(roles_render.disallowed(stored_node(store, nid)["props"], adapter)) for nid in roles_}
    for nid in roles_:
        assert classes(plan)[nid] == "upgradable" and "props.disallowed_tools" in entry(plan, nid)["update"]
    starter_offer.apply_account(store, OWNER, rows_of(store), plan, ids=list(roles_))
    for nid in roles_:
        props = stored_node(store, nid)["props"]
        assert "disallowed_tools" not in props
        assert set(roles_render.disallowed(props, adapter)) == before[nid]
