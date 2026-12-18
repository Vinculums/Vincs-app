from __future__ import annotations

import io
import json
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from uuid import uuid4

import pytest

from api import cli, dtcg, dtcg_export, dtcg_import, dtcg_mirror, fragment, import_plan, query, routes, share
from api.cli_parser import _UsageError
from api.cli_tools import _InProcessBridge, tool_request
from api.server import VincApp
from store.backend import open_store
from store.config import app_store_config
from vinc_mcp import capability_maps, rest_api, rest_routes, toolcall, tools

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "mcp"))
from test_rest_v1 import Server as RestServer  # noqa: E402

SPROUT = ROOT / "tests" / "fixtures" / "dtcg" / "sprout"
NAMES = ("resolver.json", "base.tokens.json", "light.tokens.json", "dark.tokens.json")
TOPIC = "sprout/design/tokens"
ROOT_ID = "concept:sprout-design-tokens"
MOISTURE = "concept:sprout-design-tokens.semantic.moisture-low"
OWNER = "user:u1"


def originals() -> list[dict]:
    return [{"name": n, "text": (SPROUT / n).read_text(encoding="utf-8")} for n in NAMES]


def swap(files: list[dict], name: str, old: str, new: str) -> list[dict]:
    assert any(old in f["text"] for f in files if f["name"] == name), (name, old)
    return [{**f, "text": f["text"].replace(old, new)} if f["name"] == name else f for f in files]


MOISTURE_LOW = '"moisture-low": { "$value": "{color.alert.600}" }'


def moisture_to_800() -> list[dict]:
    files = originals()
    for name in ("light.tokens.json", "dark.tokens.json"):
        files = swap(files, name, MOISTURE_LOW, MOISTURE_LOW.replace("600", "800"))
    return files


def with_focus() -> list[dict]:
    files = originals()
    for name in ("light.tokens.json", "dark.tokens.json"):
        files = swap(files, name, MOISTURE_LOW + " } }", MOISTURE_LOW + ',\n  "focus": { "$value": "{color.water.500}" } } }')
    return files


def without_text() -> list[dict]:
    files = swap(originals(), "light.tokens.json", '  "text":         { "$value": "{color.soil.900}" },\n', "")
    return swap(files, "dark.tokens.json", '  "text":         { "$value": "{color.sand.50}" },\n', "")


def assert_equal_files(exported: list[dict], files: list[dict] | None = None) -> None:
    files = files or originals()
    assert [f["name"] for f in exported] == [f["name"] for f in files]
    for got, want in zip(exported, files):
        assert dtcg.same(json.loads(got["text"]), json.loads(want["text"])), want["name"]


@pytest.fixture(params=[False, True], ids=["plain", "namespaced"])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if request.param else "off")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    s = open_store(app_store_config(str(tmp_path / "db")))
    s.migrate(dim=768)
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def app(store):
    instance = VincApp(store=store)
    try:
        yield instance
    finally:
        instance.jobs.shutdown()


def tokens(app, files=None, **body) -> dict:
    code, out = routes.dispatch(app, "POST", "/ingest/tokens",
                                {"owner": OWNER, "topic": TOPIC, "files": files or originals(), **body})
    assert code == 200
    return out


def write(app, nodes, edges=None, **body) -> dict:
    code, out = routes.dispatch(app, "POST", "/ingest/fragment",
                                {"owner": OWNER, "nodes": nodes, "edges": edges or [], **body})
    assert code == 200
    return out


def node(store, nid) -> dict:
    return query.node(nid, owner=OWNER, store=store)["node"]


def props(store, nid) -> dict:
    raw = node(store, nid)["props"]
    return json.loads(raw) if isinstance(raw, str) else raw


def snapshot(store) -> dict:
    return {r["id"]: r["props"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.props AS props")}


def count(store, label) -> int:
    return store.run(f"MATCH (n:{label}) RETURN count(n) AS n")[0]["n"]


def edges(store) -> dict[tuple[str, str], str]:
    rows = store.run("MATCH (a:Concept)-[r:DERIVES_FROM]->(b:Concept) "
                     "RETURN a.concept_id AS a, b.concept_id AS b, r.evidence AS ev")
    from store import pkns
    return {(pkns.strip(r["a"]), pkns.strip(r["b"])): r["ev"] for r in rows}


@pytest.fixture
def seeded(app):
    out = tokens(app)
    assert out["executed"] is True and out["merged"] == {"nodes": {"created": 22, "matched": 0},
                                                         "edges": {"created": 8}}
    return app


def test_the_guide_sample_imports_as_22_nodes_and_8_edges_and_exports_back_equal(seeded, store):
    mirror = edges(store)
    assert len(mirror) == 8
    assert all(ev.startswith(dtcg_import.EDGE_MARK) and ".tokens.json:L" in ev for ev in mirror.values())
    pair = (f"{ROOT_ID}.semantic.accent", f"{ROOT_ID}.color.leaf.600")
    assert "light.tokens.json:L" in mirror[pair] and "{color.leaf.600}" in mirror[pair]
    exported = dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)
    assert exported["executed"] is True and exported["tokens"] == 21 and exported["warnings"] == []
    assert_equal_files(exported["files"])
    assert dtcg.diff_files(exported["files"], {f["name"]: f["text"] for f in originals()}) == []
    accent = props(store, f"{ROOT_ID}.semantic.accent")
    assert accent["dtcg"]["contexts"] == {"theme/light": "{color.leaf.600}", "theme/dark": "{color.leaf.300}"}
    assert accent["code_ref"] == "light.tokens.json#semantic.accent"


def test_the_import_report_names_counts_sources_and_the_set(seeded):
    out = tokens(seeded, update=True)
    assert out["mode"] == "update" and out["set"] == ROOT_ID
    assert out["tokens"] == {"in_file": 21, "created": 0, "changed": 0, "unchanged": 21, "missing": 0,
                             "retired": 0, "restored": 0}
    assert out["edges"] == {"created": 0, "updated": 0, "unchanged": 8, "kept": 0, "pruned": 0}
    assert [s["name"] for s in out["sources"]] == list(NAMES)
    assert all(s["changed"] is False and s["previous_sha256"] == s["sha256"] for s in out["sources"])
    assert "next" not in out


def test_props_patch_of_props_dtcg_is_refused_with_the_way_to_change_the_file(seeded, store):
    before = node(store, MOISTURE)
    patch = {"dtcg": {"contexts": {"theme/light": "{color.alert.800}"}}}
    out = write(seeded, [{"id": MOISTURE, "type": "concept", "expected_rev": before["rev"], "props_patch": patch}])
    assert out["executed"] is False and out["error"] == dtcg_mirror.READ_ONLY
    assert out["nodes"][0]["id"] == MOISTURE and out["nodes"][0]["keys"] == ["dtcg"]
    assert out["nodes"][0]["file"] == "light.tokens.json" and out["nodes"][0]["path"] == "semantic.moisture-low"
    assert "light.tokens.json" in out["note"] and "vinc topic import --dtcg" in out["note"]
    assert f"--topic {TOPIC} --update" in out["next"]
    assert node(store, MOISTURE)["rev"] == before["rev"]
    assert props(store, MOISTURE)["dtcg"]["contexts"]["theme/light"] == "{color.alert.600}"


def test_every_other_way_to_change_the_mirror_is_refused_and_user_props_stay_editable(seeded, store):
    rev = node(store, MOISTURE)["rev"]
    refused = [
        {"props_patch": {"code_ref": "other.json#x"}, "expected_rev": rev},
        {"props_patch": {"dtcg": None}, "expected_rev": rev},
        {"props": {"note": "dropped the mirror"}},
        {"props": {**props(store, MOISTURE), "code_ref": "x"}},
    ]
    for extra in refused:
        out = write(seeded, [{"id": MOISTURE, "type": "concept", **extra}])
        assert out["executed"] is False and out["error"] == dtcg_mirror.READ_ONLY, extra
    root = write(seeded, [{"id": ROOT_ID, "type": "concept", "props": {"role": "set"}}])
    assert root["error"] == dtcg_mirror.READ_ONLY and root["nodes"][0]["id"] == ROOT_ID
    assert node(store, MOISTURE)["rev"] == rev

    fresh = node(store, MOISTURE)["rev"]
    ok = write(seeded, [{"id": MOISTURE, "type": "concept", "expected_rev": fresh,
                         "props_patch": {"note": "sensor threshold, owner: Mina"}}])
    assert ok["executed"] is True and not ok.get("error")
    after = props(store, MOISTURE)
    assert after["note"] == "sensor threshold, owner: Mina"
    assert after["dtcg"]["contexts"]["theme/light"] == "{color.alert.600}"
    assert after["code_ref"] == "light.tokens.json#semantic.moisture-low"

    whole = write(seeded, [{"id": MOISTURE, "type": "concept", "props": {**after, "reviewed": True}}])
    assert whole["executed"] is True and props(store, MOISTURE)["reviewed"] is True
    title = write(seeded, [{"id": MOISTURE, "type": "concept", "title": "semantic.moisture-low (sensor)"}])
    assert title["executed"] is True


def test_the_guard_only_looks_at_nodes_that_carry_a_mirror(seeded, store):
    plain = "concept:sprout-notes"
    write(seeded, [{"id": plain, "type": "concept", "title": "Notes", "domain": TOPIC,
                    "props": {"code_ref": "docs/notes.md#intro"}}])
    rev = node(store, plain)["rev"]
    out = write(seeded, [{"id": plain, "type": "concept", "expected_rev": rev,
                          "props_patch": {"code_ref": "docs/notes.md#next", "dtcg": {"hand": "made"}}}])
    assert out["executed"] is True and not out.get("error")
    assert props(store, plain)["code_ref"] == "docs/notes.md#next"
    calls = []
    original = dtcg_mirror.stored_mirrors

    def spy(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)

    dtcg_mirror.stored_mirrors = spy
    try:
        write(seeded, [{"id": "record:x", "type": "record", "title": "r", "domain": TOPIC, "props": {"a": 1}}])
        assert calls == []
        write(seeded, [{"id": plain, "type": "concept", "title": "Notes again"}])
        assert calls == []
        write(seeded, [{"id": plain, "type": "concept", "props": {"k": 1}}])
        assert calls == [[plain]]
    finally:
        dtcg_mirror.stored_mirrors = original


def test_merging_a_token_into_another_node_is_refused_and_a_preview_says_so(seeded, store):
    keep, drop = f"{ROOT_ID}.semantic.accent", f"{ROOT_ID}.semantic.water"
    code, out = routes.dispatch(seeded, "POST", "/merge-nodes", {"owner": OWNER, "keep": keep, "drop": drop})
    assert code == 200 and out["executed"] is False and out["error"] == dtcg_mirror.READ_ONLY
    assert {n["id"] for n in out["nodes"]} == {keep, drop}
    assert node(store, drop)["id"] == drop
    code, preview = routes.dispatch(seeded, "POST", "/merge-nodes",
                                    {"owner": OWNER, "keep": keep, "drop": drop, "dry_run": True})
    assert preview["executed"] is False and preview["error"] == dtcg_mirror.READ_ONLY
    write(seeded, [{"id": "concept:a-one", "type": "concept", "title": "a"},
                   {"id": "concept:a-two", "type": "concept", "title": "b"}])
    code, done = routes.dispatch(seeded, "POST", "/merge-nodes",
                                 {"owner": OWNER, "keep": "concept:a-one", "drop": "concept:a-two"})
    assert done["executed"] is True and not done.get("error")


def pack_of(nodes: list[dict]) -> dict:
    return {"vinc_pack": share.PACK_VERSION, "fragment": {"nodes": nodes, "edges": []}}


def pack_node(store, props_of) -> dict:
    return {"id": MOISTURE, "type": "concept", "title": "x", "domain": TOPIC, "props": props_of(props(store, MOISTURE))}


def import_pack(app, nodes, **body) -> dict:
    code, out = routes.dispatch(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": pack_of(nodes), **body})
    assert code == 200
    return out


def test_a_user_pack_import_cannot_rewrite_or_drop_the_mirror_in_any_mode(seeded, store):
    before = props(store, MOISTURE)
    variants = {
        "tampered dtcg": lambda p: {**p, "dtcg": {**p["dtcg"], "description": "tampered"}},
        "tampered code_ref": lambda p: {**p, "code_ref": "other.json#x"},
        "props without dtcg": lambda p: {"note": "gone"},
    }
    for label, change in variants.items():
        for mode in sorted(import_plan.MODES):
            out = import_pack(seeded, [pack_node(store, change)], import_mode=mode)
            if mode == import_plan.ADD_NEW:
                assert out.get("error") != dtcg_mirror.READ_ONLY, (label, mode, out)
            else:
                assert out["executed"] is False and out["error"] == dtcg_mirror.READ_ONLY, (label, mode, out)
                assert out["nodes"][0]["id"] == MOISTURE and out["nodes"][0]["file"] == "light.tokens.json"
                assert "vinc topic import --dtcg" in out["note"]
            assert props(store, MOISTURE) == before, (label, mode)
    default = import_pack(seeded, [pack_node(store, variants["props without dtcg"])])
    assert default.get("error") != dtcg_mirror.READ_ONLY
    assert props(store, MOISTURE) == before


def test_a_user_pack_with_the_same_mirror_still_imports_and_its_other_props_land(seeded, store):
    out = import_pack(seeded, [pack_node(store, lambda p: p)], import_mode=import_plan.REPLACE)
    assert out["executed"] is True and not out.get("error")
    out = import_pack(seeded, [pack_node(store, lambda p: {**p, "note": "from a pack"})],
                      import_mode=import_plan.REPLACE)
    assert out["executed"] is True and not out.get("error")
    after = props(store, MOISTURE)
    assert after["note"] == "from a pack" and after["dtcg"]["contexts"]["theme/light"] == "{color.alert.600}"


def test_the_local_and_inbox_pack_path_is_guarded_the_same_way(seeded, store):
    before = props(store, MOISTURE)
    pack = pack_of([pack_node(store, lambda p: {"note": "gone"})])
    out = share.import_share_pack(pack, owner=OWNER, store=store, mode=import_plan.REPLACE)
    assert out["executed"] is False and out["error"] == dtcg_mirror.READ_ONLY
    assert props(store, MOISTURE) == before


def test_the_device_sync_channel_stays_unguarded_on_purpose(seeded, store):
    node_ = {"id": MOISTURE, "type": "concept", "props": {"replicated": True}}
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [node_], "edges": []}, store=store, stamp_edges=False)
    assert out["executed"] is True and not out.get("error")
    assert props(store, MOISTURE) == {"replicated": True}


def test_update_changes_only_the_mirror_prunes_import_edges_keeps_user_props_and_writes_no_decision(seeded, store):
    ok = write(seeded, [{"id": MOISTURE, "type": "concept", "expected_rev": node(store, MOISTURE)["rev"],
                         "props_patch": {"note": "keep me", "owner_team": "field"}}])
    assert ok["executed"] is True
    elsewhere = (f"{ROOT_ID}.semantic.water", f"{ROOT_ID}.semantic.text")
    theirs = (MOISTURE, f"{ROOT_ID}.color.alert.800")
    write(seeded, [], [{"from": a, "to": b, "type": "derives_from", "evidence": f"hand-made: {a} follows {b}"}
                       for a, b in (elsewhere, theirs)])
    revs = {nid: node(store, nid)["rev"] for nid in (MOISTURE, ROOT_ID, f"{ROOT_ID}.semantic.accent")}
    before_titles = {r["id"]: r["title"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.title AS title")}
    decisions = count(store, "Decision")
    files = moisture_to_800()

    out = tokens(seeded, files, update=True)
    assert out["executed"] is True and out["mode"] == "update"
    assert out["tokens"]["changed"] == 1 and out["tokens"]["unchanged"] == 20 and out["tokens"]["created"] == 0
    changed = out["changed"][0]
    assert changed["id"] == MOISTURE and changed["path"] == "semantic.moisture-low"
    assert changed["fields"] == ["contexts.theme/dark", "contexts.theme/light"]
    assert changed["changes"]["contexts.theme/light"] == {"before": "{color.alert.600}", "after": "{color.alert.800}"}
    assert out["set_changed"] is True
    assert [s["name"] for s in out["sources"] if s["changed"]] == ["light.tokens.json", "dark.tokens.json"]
    assert "Decision" in out["next"]
    assert out["edges"] == {"created": 0, "updated": 0, "unchanged": 7, "kept": 1, "pruned": 1}

    mirror = edges(store)
    old = (MOISTURE, f"{ROOT_ID}.color.alert.600")
    assert old not in mirror
    assert mirror[theirs].startswith("hand-made") and mirror[elsewhere].startswith("hand-made")
    assert len(mirror) == 9
    after = props(store, MOISTURE)
    assert after["note"] == "keep me" and after["owner_team"] == "field"
    assert after["dtcg"]["contexts"] == {"theme/light": "{color.alert.800}", "theme/dark": "{color.alert.800}"}
    assert node(store, MOISTURE)["rev"] > revs[MOISTURE] and node(store, ROOT_ID)["rev"] > revs[ROOT_ID]
    assert node(store, f"{ROOT_ID}.semantic.accent")["rev"] == revs[f"{ROOT_ID}.semantic.accent"]
    assert count(store, "Decision") == decisions
    assert {r["id"]: r["title"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.title AS title")
            } == before_titles
    exported = dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)
    assert_equal_files(exported["files"], files)
    assert dtcg.diff_files(exported["files"], {f["name"]: f["text"] for f in files}) == []


def test_an_edge_the_import_made_gets_the_new_evidence_when_only_the_lines_move(seeded, store):
    stored = snapshot(store)
    moved = [{**f, "text": "\n" + f["text"]} if f["name"] == "light.tokens.json" else f for f in originals()]
    before = edges(store)
    out = tokens(seeded, moved, update=True)
    assert out["tokens"]["changed"] == 0 and out["tokens"]["unchanged"] == 21
    assert out["edges"] == {"created": 0, "updated": 5, "unchanged": 3, "kept": 0, "pruned": 0}
    after = edges(store)
    assert set(after) == set(before) and sum(after[k] != before[k] for k in before) == 5
    assert all(v.startswith(dtcg_import.EDGE_MARK) for v in after.values())
    now = snapshot(store)
    assert {k for k in now if now[k] != stored[k]} == {ROOT_ID}


def test_an_update_with_nothing_new_writes_nothing(seeded, store):
    revs = {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")}
    out = tokens(seeded, update=True)
    assert out["merged"] == {"nodes": {"created": 0, "matched": 0}, "edges": {"created": 0}}
    assert {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")} == revs


def test_update_adds_new_tokens_with_their_alias_edges(seeded, store):
    out = tokens(seeded, with_focus(), update=True)
    assert out["tokens"]["created"] == 1 and out["tokens"]["in_file"] == 22 and out["tokens"]["changed"] == 0
    assert out["edges"]["created"] == 1 and out["merged"]["nodes"] == {"created": 1, "matched": 1}
    focus = f"{ROOT_ID}.semantic.focus"
    assert (focus, f"{ROOT_ID}.color.water.500") in edges(store)
    assert props(store, focus)["dtcg"]["contexts"]["theme/dark"] == "{color.water.500}"


def test_tokens_missing_from_the_files_are_reported_and_kept_and_retire_missing_ends_them(seeded, store):
    files = without_text()
    text = f"{ROOT_ID}.semantic.text"
    out = tokens(seeded, files, update=True)
    assert out["tokens"]["missing"] == 1 and out["tokens"]["retired"] == 0
    assert out["missing"] == [{"id": text, "path": "semantic.text", "valid_until": ""}]
    assert "retire_missing" in out["next"] and node(store, text)["id"] == text
    assert not node(store, text).get("valid_until")

    ended = tokens(seeded, files, update=True, retire_missing=True)
    today = dtcg_import._qb._today()
    assert ended["tokens"]["retired"] == 1 and ended["missing"][0]["valid_until"] == today
    assert node(store, text)["valid_until"] == today
    assert props(store, text)["dtcg"]["retired"] == today
    again = tokens(seeded, files, update=True, retire_missing=True)
    assert again["tokens"]["retired"] == 0 and again["missing"][0]["valid_until"] == today
    exported = dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)
    assert exported["executed"] is True and exported["stale"] == ["semantic.text"]
    assert_equal_files(exported["files"], files)

    back = tokens(seeded, originals(), update=True)
    assert back["tokens"]["restored"] == 1 and back["restored"] == [{"id": text, "path": "semantic.text"}]
    assert not node(store, text).get("valid_until")
    assert "retired" not in props(store, text)["dtcg"]
    assert dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)["stale"] == []


def test_a_validity_the_user_set_is_not_overwritten_by_retire_or_restore(seeded, store):
    text = f"{ROOT_ID}.semantic.text"
    write(seeded, [{"id": text, "type": "concept", "valid_until": "2026-03-01"}])

    out = tokens(seeded, without_text(), update=True, retire_missing=True)
    assert out["tokens"]["retired"] == 0 and out["missing"][0]["valid_until"] == "2026-03-01"
    assert node(store, text)["valid_until"] == "2026-03-01"
    tokens(seeded, originals(), update=True)
    assert node(store, text)["valid_until"] == "2026-03-01"


def test_update_uses_the_prefix_of_the_stored_set_and_refuses_a_different_one(app, store):
    assert tokens(app, prefix="sprout")["set"] == "concept:sprout"
    out = tokens(app, moisture_to_800(), update=True)
    assert out["executed"] is True and out["set"] == "concept:sprout" and out["tokens"]["changed"] == 1
    clash = tokens(app, update=True, prefix="other")
    assert clash["executed"] is False and clash["error"] == "prefix_mismatch" and "concept:sprout" in clash["note"]
    assert count(store, "Concept") == 22


def test_update_on_an_empty_topic_creates_the_set(app, store):
    out = tokens(app, update=True)
    assert out["executed"] is True and out["mode"] == "update" and out["set_created"] is True
    assert out["tokens"]["created"] == 21 and count(store, "Concept") == 22


def test_a_first_import_refuses_when_the_topic_or_an_id_is_taken_and_writes_nothing(seeded, store):
    again = tokens(seeded)
    assert again["executed"] is False and again["error"] == "token_set_exists"
    assert again["set"] == ROOT_ID and "update: true" in again["note"]
    other_topic = tokens(seeded, topic="sprout/elsewhere", prefix="sprout-design-tokens")
    assert other_topic["error"] == "token_exists" and other_topic["id_count"] == 22
    assert ROOT_ID in other_topic["ids"] and "--prefix" in other_topic["note"]
    assert count(store, "Concept") == 22 and len(edges(store)) == 8
    write(seeded, [{"id": "concept:free-prefix.color.leaf.600", "type": "concept", "title": "taken", "domain": "x/y"}])
    one = tokens(seeded, topic="sprout/third", prefix="free-prefix")
    assert one["error"] == "token_exists" and one["ids"] == ["concept:free-prefix.color.leaf.600"]
    assert count(store, "Concept") == 23


def test_an_update_refuses_an_id_that_belongs_to_another_node(seeded, store):
    bigger = swap(originals(), "base.tokens.json", '"6": { "$value": { "value": 24, "unit": "px" } } },',
                  '"6": { "$value": { "value": 24, "unit": "px" } },\n             "8": { "$value": { "value": 32, "unit": "px" } } },')
    write(seeded, [{"id": f"{ROOT_ID}.space.8", "type": "concept", "title": "mine", "domain": "elsewhere"}])
    out = tokens(seeded, bigger, update=True)
    assert out["executed"] is False and out["error"] == "token_exists" and out["ids"] == [f"{ROOT_ID}.space.8"]
    assert count(store, "Concept") == 23


def test_the_same_operation_id_replays_and_a_changed_file_conflicts(app, store):
    op = str(uuid4())
    first = tokens(app, operation_id=op)
    assert first["executed"] is True and first["receipt"]["state"] == "committed"
    revs = {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")}
    again = tokens(app, operation_id=op)
    assert again["replayed"] is True and again["merged"] == first["merged"]
    assert again["receipt"]["request_hash"] == first["receipt"]["request_hash"]
    assert {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")} == revs
    conflict = tokens(app, moisture_to_800(), operation_id=op)
    assert conflict["executed"] is False and conflict["error"] == "operation_id_conflict"
    assert count(store, "Concept") == 22
    status = routes.dispatch(app, "GET", "/operation-status", {"owner": OWNER, "operation_id": op})[1]
    assert status["found"] is True and status["state"] == "committed"


def test_a_refused_update_with_an_operation_id_writes_nothing(seeded, store):
    revs = {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")}
    bad = tokens(seeded, update=True, prefix="other", operation_id=str(uuid4()))
    assert bad["executed"] is False and bad["error"] == "prefix_mismatch"
    assert {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")} == revs


def test_an_alias_to_an_unknown_token_warns_stores_the_value_and_blocks_nothing(app, store):
    ghost_files = swap(originals(), "light.tokens.json", MOISTURE_LOW + " } }",
                       MOISTURE_LOW + ', "ghost": { "$value": "{color.nowhere.100}" } } }')
    out = tokens(app, ghost_files)
    assert out["executed"] is True and out["tokens"]["created"] == 22
    assert any("{color.nowhere.100}" in w and "no token file defines" in w for w in out["warnings"])
    assert out["edges"]["created"] == 8 and len(edges(store)) == 8
    ghost = props(store, f"{ROOT_ID}.semantic.ghost")
    assert ghost["dtcg"]["contexts"]["theme/light"] == "{color.nowhere.100}"


def with_files(**changes) -> list[dict]:
    return [{"name": n, "text": changes.get(n, (SPROUT / n).read_text(encoding="utf-8"))} for n in NAMES]


def doc(name, change) -> str:
    value = json.loads((SPROUT / name).read_text(encoding="utf-8"))
    change(value)
    return json.dumps(value, indent=2)


REFUSED = {
    "group $extends": (dtcg.UNSUPPORTED_FEATURE, lambda: with_files(**{
        "light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update({"$extends": "{base}"}))})),
    "group $root": (dtcg.UNSUPPORTED_FEATURE, lambda: with_files(**{
        "base.tokens.json": doc("base.tokens.json", lambda v: v["color"]["leaf"].update(
            {"$root": {"$value": "#000"}}))})),
    "json pointer": (dtcg.UNSUPPORTED_FEATURE, lambda: with_files(**{
        "light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update(
            {"alias": {"$ref": "#/semantic/text/$value"}}))})),
    "partial reference": (dtcg.UNSUPPORTED_FEATURE, lambda: with_files(**{
        "light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update(
            {"mix": {"$type": "string", "$value": "x {color.leaf.600} y"}}))})),
    "non orthogonal modifiers": (dtcg.UNSUPPORTED_RESOLVER, lambda: with_files(**{
        "resolver.json": doc("resolver.json", lambda v: (v["modifiers"].update({"extra": {"contexts": {
            "a": [{"$ref": "light.tokens.json"}], "b": [{"$ref": "dark.tokens.json"}]}}}),
            v["resolutionOrder"].append({"$ref": "#/modifiers/extra"})))})),
    "resolver version": (dtcg.UNSUPPORTED_RESOLVER, lambda: with_files(**{
        "resolver.json": doc("resolver.json", lambda v: v.update({"version": "2024.01"}))})),
    "inline source": (dtcg.UNSUPPORTED_RESOLVER, lambda: with_files(**{
        "resolver.json": doc("resolver.json", lambda v: v["sets"]["base"]["sources"].append(
            {"color": {"$type": "color", "x": {"$value": "#fff"}}}))})),
    "bad json": (dtcg.INVALID, lambda: with_files(**{"base.tokens.json": '{"color": {'})),
    "missing file": (dtcg.INVALID, lambda: [f for f in originals() if f["name"] != "dark.tokens.json"]),
    "no type": (dtcg.INVALID, lambda: with_files(**{
        "base.tokens.json": doc("base.tokens.json", lambda v: v.update({"misc": {"plain": {"$value": 1}}}))})),
    "alias cycle": (dtcg.INVALID, lambda: with_files(**{
        "light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update(
            {"a": {"$value": "{semantic.b}"}, "b": {"$value": "{semantic.a}"}}))})),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_each_unsupported_or_invalid_input_is_refused_by_name_and_nothing_is_written(app, store, name):
    code, files = REFUSED[name]
    for update in (False, True):
        out = tokens(app, files(), update=update)
        assert out["executed"] is False and out["error"] == code, (name, out)
        assert out["kind"] == "ingest:tokens" and out["note"]
        if code != dtcg.INVALID or name != "missing file":
            assert out.get("file") and out.get("line"), (name, out)
        if code != dtcg.INVALID:
            assert out["feature"] and "unsupported by Vinc" in out["note"]
    assert count(store, "Concept") == 0 and edges(store) == {}


def test_a_refused_update_leaves_the_stored_set_as_it_was(seeded, store):
    revs = {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")}
    bad = with_files(**{"light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update(
        {"$extends": "{x}"}))})
    out = tokens(seeded, bad, update=True)
    assert out["error"] == dtcg.UNSUPPORTED_FEATURE
    assert {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")} == revs
    assert len(edges(store)) == 8


def test_dry_run_reports_without_writing(app, store):
    out = tokens(app, dry_run=True)
    assert out["executed"] is True and out["dry_run"] is True and out["mode"] == "create"
    assert out["would_write"] == {"nodes": 22, "edges": 8, "prune_edges": 0}
    assert out["tokens"]["created"] == 21 and "merged" not in out
    assert count(store, "Concept") == 0 and edges(store) == {}
    tokens(app)
    revs = {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")}
    preview = tokens(app, moisture_to_800(), update=True, dry_run=True)
    assert preview["dry_run"] is True and preview["tokens"]["changed"] == 1
    assert preview["would_write"] == {"nodes": 2, "edges": 1, "prune_edges": 1}
    assert preview["changed"][0]["id"] == MOISTURE and "next" in preview
    assert {r["id"]: r["rev"] for r in store.run("MATCH (n:Concept) RETURN n.concept_id AS id, n.rev AS rev")} == revs
    assert len(edges(store)) == 8
    taken = tokens(app, dry_run=True)
    assert taken["executed"] is False and taken["error"] == "token_set_exists" and taken["dry_run"] is True


def test_request_errors_are_named(app):
    def send(body):
        code, out = routes.dispatch(app, "POST", "/ingest/tokens", {"owner": OWNER, "topic": TOPIC, **body})
        assert code == 200
        return out

    for body, word in (({"files": []}, "files"), ({"files": [{"name": "a"}]}, "{name, text}"),
                       ({"files": [{"name": "a", "text": "{}"}], "topic": "  "}, "topic"),
                       ({"update": "yes"}, "update"), ({"retire_missing": True}, "update: true"),
                       ({"prefix": 3}, "prefix"), ({"entry": 3}, "entry")):
        out = send({"files": originals(), **body})
        assert out["executed"] is False and out["error"] == "invalid_tokens_request", body
        assert word in out["note"], (body, out["note"])
    code, out = routes.dispatch(app, "POST", "/ingest/tokens", {"owner": OWNER, "files": originals()})
    assert out["error"] == "invalid_tokens_request" and "topic" in out["note"]


def test_files_over_the_text_limit_are_refused_before_any_work(app, store, monkeypatch):
    monkeypatch.setattr(dtcg, "MAX_TEXT_BYTES", 200)
    out = tokens(app)
    assert out["executed"] is False and out["error"] == dtcg.TOO_LARGE
    assert count(store, "Concept") == 0


def test_one_import_takes_at_most_15000_nodes_and_edges():
    assert dtcg_import.MAX_ITEMS == 15_000


def test_more_items_than_one_write_takes_are_refused(app, store, monkeypatch):
    monkeypatch.setattr(dtcg_import, "MAX_ITEMS", 25)
    out = tokens(app)
    assert out["executed"] is False and out["error"] == dtcg.TOO_LARGE and "at most 25" in out["note"]
    assert count(store, "Concept") == 0


def test_parsing_runs_on_the_request_thread_and_only_the_store_work_in_the_job(app, store, monkeypatch):
    seen = {}

    def spy(name, fn):
        def wrapper(*args, **kwargs):
            seen[name] = threading.current_thread().name
            return fn(*args, **kwargs)
        return wrapper

    monkeypatch.setattr(dtcg_import, "convert", spy("convert", dtcg_import.convert))
    monkeypatch.setattr(dtcg_import, "apply", spy("apply", dtcg_import.apply))
    assert tokens(app)["executed"] is True
    assert seen["convert"] == threading.current_thread().name
    assert seen["apply"] == "vinc-job-worker" and seen["apply"] != seen["convert"]


def test_the_tool_is_an_editor_write_tool_counted_against_the_daily_limit():
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_tokens_import")
    assert tools.tool_tier("vinc_tokens_import") == "editor"
    assert spec["annotations"]["readOnlyHint"] is False and len(spec["summary"]) <= 300
    assert spec["inputSchema"]["required"] == ["files", "topic"]
    assert {"operation_id", "dry_run", "update", "retire_missing", "prefix", "entry"} <= set(
        spec["inputSchema"]["properties"])
    assert "vinc_tokens_import" in tools.CAPPED_TOOLS and "vinc_tokens_import" in capability_maps._VINC_WRITE
    assert len(tools.TOOLS) == 55


def test_the_mcp_tool_imports_through_the_sidecar_route(app, store):
    bridge = _InProcessBridge(app)
    bridge.owner = OWNER
    out = toolcall.call("vinc_tokens_import", {"files": originals(), "topic": TOPIC, "dry_run": True}, bridge)
    assert out["executed"] is True and out["dry_run"] is True
    out = toolcall.call("vinc_tokens_import", {"files": originals(), "topic": TOPIC,
                                               "operation_id": str(uuid4())}, bridge)
    assert out["executed"] is True and out["merged"]["nodes"]["created"] == 22
    assert_equal_files(dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)["files"])
    again = toolcall.call("vinc_tokens_import", {"files": originals(), "topic": TOPIC}, bridge)
    assert again["error"] == "token_set_exists"


def test_rest_v1_posts_the_files_and_maps_failures(app, store):
    route = next(r for r in rest_routes.WRITE_ROUTES if r.tool == "vinc_tokens_import")
    assert (route.method, route.path) == ("POST", "/v1/topics/tokens")
    assert {"files", "topic", "update", "retire_missing", "dry_run", "operation_id"} <= set(route.body)
    srv = RestServer(role="editor", scope="full")
    bridge = _InProcessBridge(app)
    bridge.owner = OWNER
    srv.bridge.request = bridge.request
    try:
        body = {"files": originals(), "topic": TOPIC}
        status, _, out = srv.request("POST", "/v1/topics/tokens", body=body)
        assert status == 200 and out["merged"]["nodes"]["created"] == 22, out
        status, _, out = srv.request("POST", "/v1/topics/tokens", body=body)
        assert status == 409 and out["error"]["code"] == "conflict"
        assert out["error"]["details"]["error"] == "token_set_exists"
        bad = with_files(**{"light.tokens.json": doc("light.tokens.json", lambda v: v["semantic"].update(
            {"$extends": "{x}"}))})
        status, _, out = srv.request("POST", "/v1/topics/tokens", body={**body, "update": True, "files": bad})
        assert status == 400 and out["error"]["code"] == "invalid_argument"
        assert out["error"]["details"]["error"] == dtcg.UNSUPPORTED_FEATURE
        assert out["error"]["details"]["feature"] and out["error"]["details"]["file"] == "light.tokens.json"
        status, _, out = srv.request("POST", "/v1/topics/tokens", body={"files": originals()})
        assert status == 400
        patch = {"nodes": [{"id": MOISTURE, "type": "concept", "props": {"note": "x"}}]}
        status, _, out = srv.request("POST", "/v1/fragments", body=patch)
        assert status == 409 and out["error"]["code"] == "conflict"
        assert out["error"]["details"]["error"] == dtcg_mirror.READ_ONLY
        assert out["error"]["details"]["nodes"][0]["file"] == "light.tokens.json"
    finally:
        srv.close()


def test_rest_failure_rows_for_every_import_refusal():
    cases = [
        (dtcg.UNSUPPORTED_FEATURE, 400, "invalid_argument"), (dtcg.UNSUPPORTED_RESOLVER, 400, "invalid_argument"),
        (dtcg.INVALID, 400, "invalid_argument"), ("invalid_tokens_request", 400, "invalid_argument"),
        (dtcg.TOO_LARGE, 413, "payload_too_large"), ("token_set_exists", 409, "conflict"),
        ("token_exists", 409, "conflict"), ("prefix_mismatch", 409, "conflict"),
        ("token_id_changed", 409, "conflict"), (dtcg.AMBIGUOUS_SET, 409, "conflict"),
        ("token_state_unavailable", 503, "upstream_unavailable"),
    ]
    for error, status, code in cases:
        got = rest_api._failure("vinc_tokens_import", {"kind": "ingest:tokens", "executed": False,
                                                       "error": error, "note": "n"})
        assert got[:2] == (status, code), error
    got = rest_api._failure("vinc_merge_nodes", {"executed": False, "error": dtcg_mirror.READ_ONLY, "note": "n"})
    assert got[:2] == (409, "conflict")


def test_cli_parser_reads_the_resolver_and_the_files_it_references(tmp_path):
    folder = tmp_path / "design"
    (folder / "tokens").mkdir(parents=True)
    for name in NAMES:
        (folder / name).write_text((SPROUT / name).read_text(encoding="utf-8"), encoding="utf-8")
    resolver = json.loads((folder / "resolver.json").read_text(encoding="utf-8"))
    resolver["sets"]["extra"] = {"sources": [{"$ref": "https://example.com/t.json"},
                                              {"$ref": "tokens/missing.json"}, {"$ref": "#/sets/base"}]}
    (folder / "resolver.json").write_text(json.dumps(resolver), encoding="utf-8")
    (folder / "unrelated.json").write_text("{}", encoding="utf-8")
    op = str(uuid4())
    args = cli.build_parser().parse_args(
        ["topic", "import", "--dtcg", str(folder / "resolver.json"), "--topic", TOPIC, "--prefix", "sp", "--update",
         "--retire-missing", "--dry-run", "--operation-id", op, "--owner", OWNER])
    name, sent, destructive = tool_request(args)
    assert (name, destructive) == ("vinc_tokens_import", f"retire missing tokens in {TOPIC}")
    assert sorted(f["name"] for f in sent["files"]) == sorted(NAMES)
    assert sent["files"][0]["name"] == "resolver.json" and sent["entry"] == "resolver.json"
    assert {k: v for k, v in sent.items() if k != "files"} == {
        "owner": OWNER, "topic": TOPIC, "entry": "resolver.json", "prefix": "sp", "update": True,
        "retire_missing": True, "dry_run": True, "operation_id": op}
    plain = cli.build_parser().parse_args(["topic", "import", "--dtcg", str(folder / "resolver.json"),
                                           "--topic", TOPIC])
    assert set(tool_request(plain)[1]) == {"topic", "files", "entry"}
    with pytest.raises(ValueError, match="--dtcg"):
        tool_request(cli.build_parser().parse_args(["topic", "import", "--dtcg", str(folder / "nope.json"),
                                                    "--topic", TOPIC]))
    with pytest.raises(_UsageError, match="--dtcg"):
        cli.build_parser().parse_args(["topic", "import", "--topic", TOPIC])
    with pytest.raises(_UsageError, match="--topic"):
        cli.build_parser().parse_args(["topic", "import", "--dtcg", "r.json"])


def test_cli_sends_a_resolver_that_is_not_json_so_the_server_names_the_line(tmp_path):
    from api import cli_tokens
    (tmp_path / "resolver.json").write_text('{"version": ', encoding="utf-8")
    files, entry = cli_tokens.read_resolver(str(tmp_path / "resolver.json"))
    assert entry == "resolver.json" and [f["name"] for f in files] == ["resolver.json"]


@pytest.fixture
def local_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "off")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    db_dir = tmp_path / "cli_db"
    s = open_store(app_store_config(str(db_dir)))
    s.migrate(dim=768)
    s.close()
    monkeypatch.setenv("MEMORY_DATA_DIR", str(db_dir))
    monkeypatch.setenv("VINC_TARGET", "local")
    monkeypatch.setattr("api.cli_tools.attached_bridge", lambda _args: None)


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_cli_imports_the_sample_then_checks_it_in_sync_and_updates_after_an_edit(local_cli, tmp_path):
    resolver = str(SPROUT / "resolver.json")
    base = ["--format", "json", "topic", "import", "--dtcg", resolver, "--topic", TOPIC, "--owner", OWNER]
    code, out, _ = run_cli(*base, "--dry-run")
    assert code == 0 and json.loads(out)["dry_run"] is True
    code, out, _ = run_cli(*base)
    result = json.loads(out)
    assert code == 0 and result["merged"]["nodes"]["created"] == 22 and result["edges"]["created"] == 8
    code, out, err = run_cli(*base)
    assert code == 1 and out == "" and json.loads(err)["error"].startswith("token_set_exists: ")
    code, out, _ = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check",
                           str(SPROUT), "--owner", OWNER)
    assert code == 0 and json.loads(out)["in_sync"] is True

    folder = tmp_path / "edited"
    folder.mkdir()
    for name in NAMES:
        (folder / name).write_text((SPROUT / name).read_text(encoding="utf-8"), encoding="utf-8")
    light = json.loads((folder / "light.tokens.json").read_text(encoding="utf-8"))
    light["semantic"]["moisture-low"]["$value"] = "{color.alert.800}"
    (folder / "light.tokens.json").write_text(json.dumps(light, indent=2), encoding="utf-8")
    check = ["--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check", str(folder),
             "--owner", OWNER]
    code, _, err = run_cli(*check)
    assert code == 1 and json.loads(err)["drift"][0]["path"] == "semantic.moisture-low"
    update = ["--format", "json", "topic", "import", "--dtcg", str(folder / "resolver.json"), "--topic", TOPIC,
              "--owner", OWNER, "--update"]
    code, out, _ = run_cli(*update)
    changed = json.loads(out)
    assert code == 0 and [c["path"] for c in changed["changed"]] == ["semantic.moisture-low"]
    code, out, _ = run_cli(*check)
    assert code == 0 and json.loads(out)["in_sync"] is True
    code, out, err = run_cli("--format", "human", *update[2:])
    assert code == 0 and "update concept:sprout-design-tokens in sprout/design/tokens" in out
    assert "21 unchanged" in out


def test_cli_prints_a_refusal_with_its_reason(local_cli, tmp_path):
    folder = tmp_path / "bad"
    folder.mkdir()
    for name in NAMES:
        (folder / name).write_text((SPROUT / name).read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "light.tokens.json").write_text(
        doc("light.tokens.json", lambda v: v["semantic"].update({"$extends": "{x}"})), encoding="utf-8")
    code, out, err = run_cli("--format", "human", "topic", "import", "--dtcg", str(folder / "resolver.json"),
                             "--topic", TOPIC, "--owner", OWNER)
    assert code == 1 and out == ""
    assert "unsupported_dtcg_feature" in err and "light.tokens.json" in err and "unsupported by Vinc" in err


def test_a_large_set_imports_and_updates_inside_the_job_budget(app, store):
    docs = {"resolver.json": {"version": "2025.10", "sets": {"b": {"sources": [{"$ref": "t.json"}]}},
                              "resolutionOrder": [{"$ref": "#/sets/b"}]}}
    big = {"c": {"$type": "color"}}
    for i in range(1500):
        big["c"][f"t{i}"] = {"$value": "#ffffff" if i % 5 == 0 else "{c.t%d}" % (i - i % 5)}
    docs["t.json"] = big
    files = [{"name": n, "text": json.dumps(v)} for n, v in docs.items()]
    out = tokens(app, files)
    assert out["executed"] is True and out["tokens"]["created"] == 1500 and out["edges"]["created"] == 1200
    big["c"]["t1"] = {"$value": "{c.t5}"}
    again = tokens(app, [{"name": "resolver.json", "text": files[0]["text"]},
                         {"name": "t.json", "text": json.dumps(big)}], update=True)
    assert again["tokens"]["changed"] == 1 and again["edges"]["created"] == 1 and again["edges"]["pruned"] == 1
    assert dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)["tokens"] == 1500
