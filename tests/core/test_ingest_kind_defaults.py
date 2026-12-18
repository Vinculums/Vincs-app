import io
import json
import os
from contextlib import redirect_stdout
from unittest.mock import patch

import pytest

from store import pkns
from api import cli, fragment as frag
from api import temporal_read
from api.server import VincApp
from store import querybase
from store.backend import open_store
from store.config import load_config
from vinc_mcp import rpc
from vinc_mcp.bridge import Bridge

OWNER = "user:kind-defaults"
DAY = "2026-03-04"


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setattr(querybase, "_today", lambda: DAY)
    st = open_store(load_config({"data_dir": str(tmp_path / "db"), "embedding_dim": 4}))
    st.provision(dim=4)
    try:
        yield st
    finally:
        st.close()


def _app(store):
    class Jobs:
        def run_sync(self, name, fn, **_kw):
            return fn()
    app = object.__new__(VincApp)
    app.store, app.jobs = store, Jobs()
    return app


def ingest(store, nodes, edges=(), owner=OWNER):
    status, res = VincApp.write_ingest(_app(store), {"owner": owner, "nodes": list(nodes),
                                                     "edges": list(edges)})
    assert status == 200
    return res


def stored(res, nid):
    return next(n for n in res["stored"] if n["id"] == nid)


def filled(res):
    return [w for w in res["warnings"] if "filled with today's date" in w]


def row(store, nid, owner=OWNER):
    if nid.startswith("episode:"):
        got = store.run("MATCH (n:Episode) WHERE n.episode_id = $k RETURN n.date AS date",
                        {"k": pkns.key(owner, nid)})
        return {"date": got[0]["date"] or ""}
    from store import validity
    got = store.run("MATCH (n:Decision) WHERE n.decision_id = $k "
                    "RETURN n.props AS props, n.valid_from_date AS d, "
                    + validity.expr("n", "from", blank=True) + " AS vf",
                    {"k": pkns.key(owner, nid)})
    props = json.loads(got[0]["props"] or "{}")
    assert "valid_from" not in props and "valid_until" not in props
    value = got[0]["vf"] or ""
    assert str(got[0]["d"] or "") == value[:10]
    return {"valid_from": value}


def test_new_decision_without_validity_start_gets_today_and_a_warning(store):
    res = ingest(store, [{"id": "decision:d1", "type": "decision", "title": "Pick A",
                          "props": {"note": "why"}}])
    assert res["executed"] and res["merged"]["nodes"]["created"] == 1
    assert stored(res, "decision:d1")["props"] == {"note": "why", "valid_from": DAY}
    assert filled(res) == [
        f"decision:d1 has no props.valid_from: filled with today's date {DAY} (UTC). "
        "Send props.valid_from to record when the decision took effect."]
    res = ingest(store, [{"id": "decision:d2", "type": "decision", "title": "Pick B"}])
    assert row(store, "decision:d2")["valid_from"] == DAY
    assert len(filled(res)) == 1 and "decision:d2" in filled(res)[0]


def test_new_episode_without_date_gets_today_and_a_warning(store):
    res = ingest(store, [{"id": "episode:e1", "type": "episode", "title": "Launch"},
                         {"id": "episode:e2", "type": "episode", "title": "Blank", "date": ""}])
    assert res["executed"] and res["merged"]["nodes"]["created"] == 2
    assert stored(res, "episode:e1")["date"] == DAY == stored(res, "episode:e2")["date"]
    assert filled(res)[0] == (f"episode:e1 has no date: filled with today's date {DAY} (UTC). "
                              "Send date to record when it happened.")
    assert len(filled(res)) == 2


def test_a_new_decision_with_only_an_end_is_not_given_a_start(store, monkeypatch):
    monkeypatch.delenv("VINC_STRICT_ENTITY_TYPES", raising=False)
    res = ingest(store, [{"id": "decision:ended", "type": "decision", "title": "Ended",
                          "props": {"valid_until": "2026-01-01"}}])
    assert res["executed"] and filled(res) == []
    assert stored(res, "decision:ended")["props"] == {"valid_until": "2026-01-01"}
    assert not any("inverted" in w for w in res["warnings"])


def test_the_writers_own_value_is_kept(store):
    res = ingest(store, [
        {"id": "decision:own", "type": "decision", "title": "Own",
         "props": {"valid_from": "2025-01-02"}},
        {"id": "episode:own", "type": "episode", "title": "Own", "date": "2025-05-06"},
        {"id": "episode:promoted", "type": "episode", "title": "Promoted",
         "props": {"date": "2024-07"}},
    ])
    assert filled(res) == []
    assert row(store, "decision:own")["valid_from"] == "2025-01-02"
    assert row(store, "episode:own")["date"] == "2025-05-06"
    assert row(store, "episode:promoted")["date"] == "2024-07"


def test_an_update_does_not_restamp_a_stored_date(store, monkeypatch):
    monkeypatch.delenv("VINC_STRICT_ENTITY_TYPES", raising=False)
    ingest(store, [{"id": "decision:old", "type": "decision", "title": "Old",
                    "props": {"valid_from": "2025-01-02", "note": "n"}},
                   {"id": "episode:old", "type": "episode", "title": "Old", "date": "2025-05-06"}])
    res = ingest(store, [{"id": "decision:old", "type": "decision", "tags": ["x"]},
                         {"id": "episode:old", "type": "episode", "title": "Renamed"}])
    assert filled(res) == [] and res["merged"]["nodes"]["matched"] == 2
    assert row(store, "decision:old")["valid_from"] == "2025-01-02"
    assert row(store, "episode:old")["date"] == "2025-05-06"
    from store import pkns
    rev = store.run("MATCH (n:Decision) WHERE n.decision_id = $id RETURN n.rev AS rev",
                    {"id": pkns.key(OWNER, "decision:old")})[0]["rev"]
    res = ingest(store, [{"id": "decision:old", "type": "decision",
                          "props_patch": {"note": "m"}, "expected_rev": rev}])
    assert filled(res) == []
    assert stored(res, "decision:old")["props"] == {"valid_from": "2025-01-02", "note": "m"}
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "decision:legacy", "type": "decision", "title": "Legacy"},
        {"id": "episode:legacy", "type": "episode", "title": "Legacy"}]}, store=store)
    res = ingest(store, [{"id": "decision:legacy", "type": "decision", "tags": ["y"]},
                         {"id": "episode:legacy", "type": "episode", "tags": ["y"]}])
    assert filled(res) == []
    assert row(store, "decision:legacy")["valid_from"] == ""
    assert row(store, "episode:legacy")["date"] == ""


def test_sync_pack_and_community_writes_are_not_filled(store):
    nodes = [{"id": "decision:copy", "type": "decision", "title": "Copy"},
             {"id": "episode:copy", "type": "episode", "title": "Copy"}]
    res = frag.merge_fragment({"owner": OWNER, "nodes": nodes}, store=store)
    assert filled(res) == []
    assert row(store, "episode:copy")["date"] == ""
    community = "community:00000000-0000-7000-8000-000000000001"
    res = frag.merge_fragment({"owner": community, "nodes": nodes}, store=store,
                              authored=True, read_back=True)
    assert filled(res) == [] and not any("has no 'about' edge" in w for w in res["warnings"])


def _sidecar_bridge(store, owner):
    class StoreBridge(Bridge):
        def __init__(self):
            super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)

        def request(self, method, path, params=None, body=None, **_kw):
            assert path == "/ingest/fragment"
            status, res = VincApp.write_ingest(_app(store), dict(body))
            assert status == 200
            return res
    return StoreBridge()


ORPHAN = [{"id": "decision:orphan", "type": "decision", "title": "Orphan"}]


def _assert_receipt(res, nid="decision:orphan"):
    assert res["executed"] and not res.get("partial")
    assert any(w.startswith(f"{nid} has no 'about' edge") for w in res["warnings"]), res
    assert any(w.startswith(f"{nid} has no props.valid_from") for w in res["warnings"]), res


def test_orphan_and_filled_warnings_reach_the_mcp_tool_result(store):
    bridge = _sidecar_bridge(store, OWNER)
    reply = rpc.Dispatcher(bridge).handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "vinc_ingest", "arguments": {"nodes": ORPHAN}}})
    result = reply["result"]
    assert result["isError"] is False
    _assert_receipt(json.loads(result["content"][0]["text"]))


def test_orphan_and_filled_warnings_reach_rest_v1_and_the_cli(store):
    from tests.mcp.test_rest_v1 import Server
    server = Server(role="editor")
    try:
        server.bridge.request = _sidecar_bridge(store, "user:u1").request
        status, _, res = server.request("POST", "/v1/fragments", body={"nodes": ORPHAN})
        assert status == 200
        _assert_receipt(res)
        out = io.StringIO()
        node = [{**ORPHAN[0], "id": "decision:orphan-cli"}]
        with patch.dict("os.environ", {"VINC_API_KEY": "vinc_sk_good",
                                      "VINC_API_URL": server.base}), redirect_stdout(out), \
                patch.object(server.server.RequestHandlerClass, "log_message", lambda *a: None):
            code = cli.main(["--target", "account", "call", "vinc_ingest",
                             "--args", json.dumps({"nodes": node})])
        assert code == 0
        _assert_receipt(json.loads(out.getvalue()), "decision:orphan-cli")
    finally:
        server.close()


def test_a_graph_written_through_ingest_keeps_every_decision_and_episode_in_dated_lists(store):
    from vinc_rag import retrieval as R
    decisions = [f"decision:d{i}" for i in range(4)]
    episodes = [f"episode:e{i}" for i in range(4)]
    nodes = [{"id": "concept:topic", "type": "concept", "title": "Topic"}]
    nodes += [{"id": d, "type": "decision", "title": d, "props": {"note": d}} for d in decisions]
    nodes += [{"id": e, "type": "episode", "title": e} for e in episodes]
    edges = [{"from": n, "to": "concept:topic", "type": "about"} for n in decisions + episodes]
    res = ingest(store, nodes, edges)
    assert res["merged"]["nodes"]["created"] == 9 and len(filled(res)) == 8
    scopes = [querybase.time_scope(DAY), querybase.time_scope(DAY[:7]), querybase.time_scope(DAY[:4])]
    vf = R._validity_for_ids(store, decisions, owner=OWNER)
    assert all(R._visible(*vf[d], historical=False, scope=None) for d in decisions)
    for scope in scopes:
        assert [d for d in decisions if not R._visible(*vf[d], historical=False, scope=scope)] == []
        gate = temporal_read.Gate(store, decisions + episodes, owner=OWNER,
                                  as_of_scope=scope, known_scope=None)
        assert [n for n in decisions + episodes if not gate.keep(n)] == [], scope
