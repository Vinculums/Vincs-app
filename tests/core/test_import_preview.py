from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import docstore as ds  # noqa: E402
from api import fragment as frag  # noqa: E402
from api import import_plan, query, routes, share  # noqa: E402
from api.server import VincApp  # noqa: E402
from store.config import load_config  # noqa: E402

BOB, ALICE = "user:bob", "user:alice"
ROLE = "concept:agent-importer"
RUN = "episode:run-import-1"
DOC_TEXT = "The existing document text stays exactly as it was written."


def _role_props(gates):
    return {"mission": "Import packs carefully.", "tier": "execute", "gates": gates}


def _seed(st):
    frag.merge_fragment({"owner": BOB, "nodes": [
        {"id": "concept:changed", "type": "concept", "title": "Old title", "domain": "test/import",
         "props": {"keep": 1}},
        {"id": "concept:same", "type": "concept", "title": "Same", "domain": "test/import"},
        {"id": ROLE, "type": "concept", "title": "Importer", "domain": "agent",
         "props": _role_props(["gate-a"])},
        {"id": RUN, "type": "episode", "title": "run", "props": {"state": "done", "run_id": "import-1"}},
    ], "edges": [
        {"from": "concept:changed", "type": "relates_to", "to": "concept:same", "evidence": "seeded"},
    ]}, store=st)
    frag.merge_fragment({"owner": ALICE, "nodes": [
        {"id": "concept:alice-own", "type": "concept", "title": "Alice's", "domain": "test/import"},
    ]}, store=st)
    put = ds.put_doc(st, owner=BOB, text=DOC_TEXT, title="Kept", origin="kept.md")
    assert put["executed"], put
    return put["doc_id"]


def _pack():
    return {"vinc_pack": share.PACK_VERSION, "kind": "share", "manifest": {},
            "fragment": {"nodes": [
                {"id": "concept:fresh", "type": "concept", "title": "Fresh", "domain": "test/import"},
                {"id": "concept:changed", "type": "concept", "title": "New title",
                 "domain": "test/import", "props": {"keep": 2}},
                {"id": "concept:same", "type": "concept", "title": "Same", "domain": "test/import"},
                {"id": ROLE, "type": "concept", "title": "Importer", "domain": "agent",
                 "props": _role_props(["gate-b"])},
                {"id": "concept:alice-own", "type": "concept", "title": "Taken", "domain": "test/import"},
                {"id": RUN, "type": "episode", "title": "run", "props": {"run_id": "import-1"}},
            ], "edges": [
                {"from": "concept:fresh", "type": "relates_to", "to": "concept:same"},
                {"from": "concept:changed", "type": "relates_to", "to": "concept:same",
                 "evidence": "replaced"},
                {"from": "concept:same", "type": "prerequisite_of", "to": "concept:changed"},
            ]},
            "documents": [
                {"text": DOC_TEXT, "title": "Kept", "origin": "kept.md"},
                {"text": "A brand new document arrives with the pack.", "title": "New", "origin": "new.md"},
            ]}


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_PK_NAMESPACED", raising=False)
    a = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    a.doc_id = a.jobs.run_sync("test.seed", lambda: {"doc_id": _seed(a.store)})["doc_id"]
    a.jobs.run_sync("test.settle", lambda: None)
    yield a
    a.close()


def _snapshot(st) -> str:
    tables = st.run("CALL show_tables() RETURN *", raw=True)
    names = {t["name"] for t in tables}
    assert {"_SyncMeta", "_DocMeta", "Chunk", "Concept", "RELATED_TO"} <= names
    rows = []
    for t in sorted(tables, key=lambda t: t["name"]):
        name = t["name"]
        query_text = (f"MATCH (n:{name}) RETURN n AS n" if t["type"] == "NODE"
                      else f"MATCH (a)-[r:{name}]->(b) RETURN a AS a, r AS r, b AS b")
        for r in st.run(query_text, {}):
            rows.append([name, json.dumps(r, sort_keys=True, default=str)])
    assert any(name == "_SyncMeta" and "last_hlc" in row for name, row in rows)
    return json.dumps(sorted(rows), ensure_ascii=False)


def _post(app, path, body):
    return routes.dispatch(app, "POST", path, body)


def _node(app, nid, owner=BOB):
    return query.node(nid, owner=owner, store=app.store).get("node") or {}


def _kept(app, nid, owner=BOB):
    node = _node(app, nid, owner)
    return {k: node.get(k) for k in ("title", "domain", "tags", "props", "one_liner", "summary", "owner_id")}


def _by_id(items, key="id"):
    return {i.get(key): i for i in items}


@pytest.mark.parametrize("body", [
    {"pack": _pack()},
    {"fragment": _pack()["fragment"]},
    {"docs": [{"origin": "kept.md", "title": "Kept"}, {"origin": "other.md", "title": "Other"}]},
], ids=["pack", "fragment", "docs"])
def test_preview_leaves_the_store_byte_equal(app, body):
    before = _snapshot(app.store)
    code, res = _post(app, "/import/preview", {"owner": BOB, **body})
    assert code == 200 and res["executed"] and res["kind"] == "import_preview", res
    after = _snapshot(app.store)
    gone = set(map(tuple, json.loads(before))) - set(map(tuple, json.loads(after)))
    came = set(map(tuple, json.loads(after))) - set(map(tuple, json.loads(before)))
    assert after == before, {"before": sorted(gone), "after": sorted(came)}


def test_preview_sorts_new_changed_and_skipped(app):
    code, res = _post(app, "/import/preview", {"owner": BOB, "pack": _pack()})
    assert code == 200, res
    assert res["target"] == BOB and res["truncated"] is False
    assert set(_by_id(res["new"])) >= {"concept:fresh"}
    changed = _by_id([i for i in res["changed"] if i["kind"] != "edge"])
    assert set(changed) == {"concept:changed", ROLE}
    assert set(changed["concept:changed"]["fields"]) == {"title", "props"}
    assert "gates" in changed[ROLE]["role_fields"]
    skipped = {i.get("id") or i.get("edge"): i["reason"] for i in res["skipped"]}
    assert skipped["concept:same"] == "exists"
    assert skipped["concept:alice-own"] == "owner_conflict"
    assert skipped[RUN] == "run_state_protected"
    edges_new = {i["edge"] for i in res["new"] if i["kind"] == "edge"}
    assert edges_new == {"concept:fresh|relates_to|concept:same", "concept:same|prerequisite_of|concept:changed"}
    assert {i["edge"] for i in res["changed"] if i["kind"] == "edge"} == {
        "concept:changed|relates_to|concept:same"}
    assert res["counts"]["new"] == {"nodes": 1, "edges": 2, "documents": 1}
    assert res["counts"]["changed"] == {"nodes": 2, "edges": 1, "documents": 0}
    assert res["counts"]["skipped"] == {"nodes": 3, "edges": 0, "documents": 1}


def test_preview_of_a_document_list_reads_by_origin(app):
    code, res = _post(app, "/import/preview", {"owner": BOB, "docs": [
        {"origin": "kept.md", "title": "Kept"},
        {"origin": "kept.md", "title": "Kept", "content_hash": ds._sha(DOC_TEXT)},
        {"origin": "other.md", "title": "Other"}]})
    assert code == 200, res
    assert res["counts"]["new"]["documents"] == 1
    assert res["counts"]["changed"]["documents"] == 1
    assert res["counts"]["skipped"]["documents"] == 1
    assert res["changed"][0]["id"] == app.doc_id


def _assert_existing_untouched(app, before_changed, before_role, before_edge):
    assert _kept(app, "concept:changed") == before_changed
    assert _kept(app, ROLE) == before_role
    assert _edge_evidence(app) == before_edge
    doc = ds.get_doc(app.store, app.doc_id, owner=BOB)
    assert doc["text"] == DOC_TEXT


def _edge_evidence(app):
    rows = app.store.run("MATCH (a:Concept)-[r:RELATED_TO]->(b:Concept) "
                         "WHERE a.concept_id = $s AND b.concept_id = $d RETURN r.evidence AS ev",
                         {"s": "concept:changed", "d": "concept:same"})
    return [r["ev"] for r in rows]


@pytest.mark.parametrize("mode", [None, "add_new"])
def test_apply_without_mode_or_add_new_never_changes_existing(app, mode):
    before = (_kept(app, "concept:changed"), _kept(app, ROLE), _edge_evidence(app))
    body = {"owner": BOB, "pack": _pack(), **({"import_mode": mode} if mode else {})}
    code, res = _post(app, "/ingest/pack", body)
    assert code == 200 and res["executed"], res
    assert res["import_mode"] == "add_new"
    _assert_existing_untouched(app, *before)
    assert _node(app, "concept:fresh")["title"] == "Fresh"
    assert "concept:fresh" in res["landed"]["created_ids"]
    assert res["landed"]["replaced_ids"] == []
    titles = {d["title"] for d in ds.list_docs(app.store, owner=BOB)["docs"]}
    assert titles == {"Kept", "New"}
    assert _node(app, "concept:alice-own", owner=ALICE)["title"] == "Alice's"


def test_replace_needs_the_mode_and_touches_only_replace_ids(app):
    role_before = _kept(app, ROLE)
    code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": _pack(), "replace_ids": ["concept:changed"]})
    assert code == 400 and res["error"] == "replace_ids_need_replace_mode"
    code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": _pack(), "import_mode": "replace",
                                            "replace_ids": ["concept:changed"]})
    assert code == 200 and res["executed"], res
    assert _node(app, "concept:changed")["title"] == "New title"
    assert _kept(app, ROLE) == role_before
    assert _edge_evidence(app) == ["seeded"]
    assert res["landed"]["replaced_ids"] == ["concept:changed"]


def test_replace_without_ids_overwrites_every_existing_item(app):
    code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": _pack(), "import_mode": "replace"})
    assert code == 200, res
    assert _node(app, "concept:changed")["title"] == "New title"
    assert sorted(res["landed"]["replaced_ids"]) == sorted(["concept:changed", ROLE])


def test_unknown_mode_is_refused(app):
    code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": _pack(), "import_mode": "merge"})
    assert code == 400 and res["error"] == "invalid_import_mode"


def test_preview_counts_match_what_add_new_lands(app):
    _code, prev = _post(app, "/import/preview", {"owner": BOB, "pack": _pack()})
    _code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": _pack(), "import_mode": "add_new"})
    landed = res["landed"]
    assert landed["nodes"]["created"] == prev["counts"]["new"]["nodes"]
    assert landed["edges"]["created"] == prev["counts"]["new"]["edges"]
    assert landed["documents"]["created"] == prev["counts"]["new"]["documents"]
    assert sorted(landed["created_ids"]) == sorted(i["id"] for i in prev["new"] if i["kind"] == "concept")
    total = sum(prev["counts"][s][k] for s in ("changed", "skipped") for k in ("nodes", "edges", "documents"))
    assert landed["skipped"] == total


def test_declared_ids_classify_edges_to_nodes_from_an_earlier_chunk(app):
    first = {"nodes": [{"id": "concept:chunk-a", "type": "concept", "title": "A", "domain": "test/import"},
                       {"id": "concept:chunk-b", "type": "concept", "title": "B", "domain": "test/import"}],
             "edges": []}
    second = {"nodes": [], "edges": [{"from": "concept:chunk-a", "type": "relates_to", "to": "concept:chunk-b"}]}
    pack = {**_pack(), "documents": []}
    _code, alone = _post(app, "/import/preview", {"owner": BOB, "pack": {**pack, "fragment": second}})
    assert alone["skipped"][0]["reason"] == "endpoint_missing"
    _code, res = _post(app, "/import/preview", {"owner": BOB, "pack": {**pack, "fragment": second},
                                                "declared_ids": ["concept:chunk-a", "concept:chunk-b"]})
    assert res["counts"]["new"]["edges"] == 1 and res["new"][0]["edge"] == \
        "concept:chunk-a|relates_to|concept:chunk-b"
    _post(app, "/ingest/pack", {"owner": BOB, "pack": {**pack, "fragment": first}})
    _code, after = _post(app, "/ingest/pack", {"owner": BOB, "pack": {**pack, "fragment": second}})
    assert after["landed"]["edges"]["created"] == 1


def test_operation_id_returns_a_receipt_and_replays(app):
    body = {"owner": BOB, "pack": _pack(), "import_mode": "add_new",
            "operation_id": "0b8f5d5e-8a3c-5a77-9a59-3f43b8e9c001"}
    _code, first = _post(app, "/ingest/pack", dict(body))
    assert first["operation_id"] == body["operation_id"] and first["receipt"]["state"] == "committed", first
    assert "concept:fresh" in first["landed"]["created_ids"]
    _code, again = _post(app, "/ingest/pack", dict(body))
    assert again.get("replayed") is True


def test_fragment_import_mode_add_new_keeps_existing(app):
    before = _kept(app, "concept:changed")
    fragment = _pack()["fragment"]
    code, res = _post(app, "/ingest/fragment", {"owner": BOB, **fragment, "import_mode": "add_new"})
    assert code == 200 and res["executed"], res
    assert _kept(app, "concept:changed") == before
    assert _node(app, "concept:fresh")["title"] == "Fresh"
    code, res = _post(app, "/ingest/fragment", {"owner": BOB, **fragment, "import_mode": "nope"})
    assert code == 400


def test_fragment_without_import_mode_is_unchanged(app):
    code, res = _post(app, "/ingest/fragment", {"owner": BOB, "nodes": [
        {"id": "concept:changed", "type": "concept", "title": "Edited", "domain": "test/import",
         "valid_from": "2026-01-01"}]})
    assert code == 200 and "landed" not in res and "import_mode" not in res
    assert _node(app, "concept:changed")["title"] == "Edited"


def test_put_file_create_only_refuses_an_existing_document(app):
    import base64
    body = {"owner": BOB, "filename": "kept.md", "id": app.doc_id, "create_only": True,
            "data_b64": base64.b64encode(b"Replacement text").decode()}
    code, res = _post(app, "/doc/put-file", body)
    assert code == 200 and res.get("error") == "write_conflict", res
    assert ds.get_doc(app.store, app.doc_id, owner=BOB)["text"] == DOC_TEXT
    code, res = _post(app, "/doc/put-file", {**body, "create_only": "yes"})
    assert code == 400


def test_python_default_still_replaces(app):
    pack = _pack()
    pack["fragment"]["nodes"] = [n for n in pack["fragment"]["nodes"] if n["id"] not in (RUN, "concept:alice-own")]
    res = share.import_share_pack(pack, owner=BOB, store=app.store)
    assert "landed" not in res
    assert _node(app, "concept:changed")["title"] == "New title"


def _cli_args(tmp_path, replace):
    path = tmp_path / "pack.json"
    path.write_text(json.dumps(_pack()), encoding="utf-8")
    return SimpleNamespace(cmd="import", pack=str(path), owner=BOB, replace=replace)


def test_cli_import_adds_only_new_and_replace_restores_the_old_behaviour(app, tmp_path):
    from api import cli_parser, cli_transport
    parsed = cli_parser.build_parser().parse_args(["import", "--pack", "x.json", "--owner", BOB, "--replace"])
    assert parsed.replace is True
    method, path, _params, body = cli_transport._route(_cli_args(tmp_path, False), None)
    assert (method, path, body["import_mode"]) == ("POST", "/ingest/pack", import_plan.DEFAULT_PACK_MODE)
    _post(app, path, body)
    assert _node(app, "concept:changed")["title"] == "Old title"
    _m, _p, _q, body = cli_transport._route(_cli_args(tmp_path, True), None)
    assert body["import_mode"] == "replace"
    _post(app, path, body)
    assert _node(app, "concept:changed")["title"] == "New title"


BELIEF_FRAGMENT = {"nodes": [{"id": "record:belief-x", "type": "record", "title": "b"},
                             {"id": "concept:other-fresh", "type": "concept", "title": "F",
                              "domain": "test/import"}]}
CAPPED_FRAGMENT = {"nodes": [{"id": "concept:capped", "type": "concept", "title": "C",
                              "domain": "test/brandnew"}]}


def test_fragment_add_new_reports_no_landed_ids_when_the_belief_check_refuses(app):
    code, res = _post(app, "/ingest/fragment", {"owner": BOB, **BELIEF_FRAGMENT, "import_mode": "add_new"})
    assert code == 200 and res["executed"] is False and res["error"] == "invalid_belief", res
    assert _node(app, "concept:other-fresh") == {}
    assert res.get("landed", {}).get("created_ids", []) == []


def test_fragment_add_new_reports_no_landed_ids_when_the_topic_cap_refuses(app):
    code, res = _post(app, "/ingest/fragment", {"owner": BOB, **CAPPED_FRAGMENT, "import_mode": "add_new",
                                                "_entitlements": {"max_domains": 0}})
    assert code == 200 and res["executed"] is False and res["error"] == "domain_limit_reached", res
    assert res.get("landed", {}).get("created_ids", []) == []


def test_pack_add_new_reports_no_landed_ids_when_the_topic_cap_refuses(app):
    pack = {**_pack(), "documents": [], "fragment": CAPPED_FRAGMENT}
    code, res = _post(app, "/ingest/pack", {"owner": BOB, "pack": pack, "_entitlements": {"max_domains": 0}})
    assert res["executed"] is False and res["error"] == "domain_limit_reached", res
    assert "landed" not in res and _node(app, "concept:capped") == {}


@pytest.mark.parametrize("fragment,error,cap", [
    (BELIEF_FRAGMENT, "invalid_belief", None),
    (CAPPED_FRAGMENT, "domain_limit_reached", 0),
], ids=["belief", "topic-cap"])
def test_fragment_preview_reports_the_same_refusal_as_the_write(app, fragment, error, cap):
    extra = {"_entitlements": {"max_domains": cap}} if cap is not None else {}
    before = _snapshot(app.store)
    _code, prev = _post(app, "/import/preview", {"owner": BOB, "fragment": fragment, **extra})
    assert _snapshot(app.store) == before
    _code, res = _post(app, "/ingest/fragment", {"owner": BOB, **fragment, "import_mode": "add_new", **extra})
    assert res["error"] == error and prev["refused"]["error"] == error, (prev, res)
    assert prev["counts"]["new"] == {"nodes": 0, "edges": 0, "documents": 0}
    assert len(res.get("landed", {}).get("created_ids", [])) == prev["counts"]["new"]["nodes"]
