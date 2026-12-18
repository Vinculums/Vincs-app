# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys

import pytest
import threading
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import rpc, tools                      # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402

_READ_ONLY = {"vinc_search", "vinc_recall", "vinc_graph", "vinc_decide",
              "vinc_domains", "vinc_suggest_ties"}
_IRREVERSIBLE = {"vinc_delete", "vinc_merge_nodes"}


class _StubBridge(Bridge):
    def __init__(self, payload=None):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self._payload = payload if payload is not None else {"ok": True}

    def request(self, method, path, params=None, body=None, timeout=60):
        return self._payload


def test_every_tool_carries_annotations():
    for spec in tools.specs():
        ann = spec.get("annotations")
        assert ann, f"{spec['name']} 에 annotations 없음 — 디렉토리 거부 사유"
        assert ann.get("title"), f"{spec['name']} 에 title 없음"
        assert "readOnlyHint" in ann, spec["name"]
        assert "openWorldHint" in ann, spec["name"]
        assert "destructiveHint" in ann, spec["name"]


def test_read_tools_are_marked_read_only():
    ann = {s["name"]: s["annotations"] for s in tools.specs()}
    for name in _READ_ONLY:
        assert ann[name]["readOnlyHint"] is True, name


def test_irreversible_tools_are_marked_destructive():
    ann = {s["name"]: s["annotations"] for s in tools.specs()}
    for name in _IRREVERSIBLE:
        assert ann[name]["readOnlyHint"] is False, name
        assert ann[name]["destructiveHint"] is True, name


def test_ingest_is_destructive_but_stays_an_editor_tool():
    ann = {s["name"]: s["annotations"] for s in tools.specs()}["vinc_ingest"]
    assert ann["readOnlyHint"] is False
    assert ann["destructiveHint"] is True
    assert ann["idempotentHint"] is True
    assert tools.tool_tier("vinc_ingest") == "editor"


def test_annotations_survive_tools_list():
    d = rpc.Dispatcher(_StubBridge())
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    for t in r["result"]["tools"]:
        assert t.get("annotations", {}).get("title"), t["name"]


def test_oversized_result_degrades_to_actionable_error():
    big = {"kind": "graph", "seed": "concept:x", "depth": 1,
           "nodes": [{"id": "concept:x", "label": "x",
                      "props": {"note": "x" * 200_000}}], "edges": []}
    d = rpc.Dispatcher(_StubBridge(big))
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_graph",
                             "arguments": {"seed_id": "concept:x"}}})
    res = r["result"]
    assert res["isError"] is True
    text = res["content"][0]["text"]
    assert "Result too large" in text
    assert "vinc_neighbors" in text and "vinc_brief" in text
    assert res["_meta"]["vinc_too_large"]["tool"] == "vinc_graph"


def _hub(seed="concept:vinc-mcp", ring=900, props_chars=300, second_ring=0):
    fat = _fat_graph(seed=seed, neighbours=ring, chars=props_chars,
                     second_ring=second_ring)
    for i, n in enumerate(fat["nodes"][1:]):
        n.update({"x": 1.25, "y": -3.5, "z": 0.0, "ppr": 0.000123, "rev": 3,
                  "updated_at": "2026-09-24T00:00:00.000Z",
                  "tags": ["t1", "t2"], "degree": (i % 7) + 1,
                  "label": f"a neighbour with a fairly long title number {i}"})
    return fat


def test_a_depth1_hub_keeps_its_ring_as_ids_titles_and_kinds():
    fat = _hub(ring=300)
    assert len(json.dumps(fat, ensure_ascii=False)) > 150_000
    out = tools._shrink_graph_result(fat, rpc.MAX_RESULT_CHARS - rpc._MARKER_RESERVE)
    assert out is not None
    seed = out["nodes"][0]
    assert seed["id"] == "concept:vinc-mcp" and seed["props"]["mission"] == "m"
    ring = out["nodes"][1:]
    assert len(ring) == 300, "고리가 잘렸다"
    assert all(set(n) == {"id", "label", "kind"} for n in ring)
    assert out["shrunk"]["ring_slimmed"] == 300 and out["shrunk"]["ring_dropped"] == 0
    assert "ring_truncated" not in out
    assert "300 of 300 direct neighbour(s)" in out["note"]


def test_a_hub_too_big_even_as_ids_leaves_the_least_connected_out_and_says_so():
    fat = _hub(ring=3000)
    budget = rpc.MAX_RESULT_CHARS - rpc._MARKER_RESERVE
    out = tools._shrink_graph_result(fat, budget)
    assert out is not None
    assert len(json.dumps(out, ensure_ascii=False)) <= rpc.MAX_RESULT_CHARS
    kept = len(out["nodes"]) - 1
    assert 0 < kept < 3000
    assert out["ring_truncated"] == 3000 - kept == out["shrunk"]["ring_dropped"]
    assert out["shrunk"]["ring_kept"] == kept and out["shrunk"]["ring_total"] == 3000
    assert f"{kept} of 3000 direct neighbour(s)" in out["note"]
    assert "vinc_neighbors node=concept:vinc-mcp" in out["note"]
    degree = {n["id"]: n["degree"] for n in _hub(ring=3000)["nodes"][1:]}
    kept_ids = {n["id"] for n in out["nodes"][1:]}
    dropped_ids = set(degree) - kept_ids
    assert min(degree[i] for i in kept_ids) >= max(degree[i] for i in dropped_ids)
    ids = kept_ids | {"concept:vinc-mcp"}
    assert all(e["source"] in ids and e["target"] in ids for e in out["edges"])


def test_a_depth1_hub_goes_through_the_dispatcher_instead_of_being_refused():
    d = rpc.Dispatcher(_StubBridge(_hub(ring=2000)))
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_graph",
                             "arguments": {"seed_id": "concept:vinc-mcp", "depth": 1}}})
    res = r["result"]
    assert res["isError"] is False, res["content"][0]["text"][:200]
    assert len(res["content"][0]["text"]) <= rpc.MAX_RESULT_CHARS
    out = json.loads(res["content"][0]["text"])
    assert out["nodes"][0]["id"] == "concept:vinc-mcp"


def test_the_shrink_note_counts_what_survived():
    fat = _fat_graph(neighbours=7, chars=10, second_ring=60)
    out = tools._shrink_graph_result(fat, 12_000)
    assert out is not None
    s = out["shrunk"]
    assert (s["ring_total"], s["ring_kept"]) == (7, 7)
    assert (s["far_total"], s["far_kept"]) == (420, 0)
    assert "7 of 7 direct neighbour(s) and 0 of 420 node(s) beyond them" in out["note"]
    assert "intact" not in out["note"]


class _RecordingBridge(_StubBridge):
    def __init__(self, payload):
        super().__init__(payload)
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((path, dict(params or {})))
        return json.loads(json.dumps(self._payload))


def _graph_args(bridge, arguments):
    d = rpc.Dispatcher(bridge)
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_graph", "arguments": arguments}})
    return json.loads(r["result"]["content"][0]["text"])


def test_depth_two_and_beyond_carry_the_node_budget_and_depth_one_does_not():
    small = {"kind": "graph", "seed": "concept:x", "depth": 2, "nodes": [], "edges": []}
    for arguments, expect in (({"seed_id": "concept:x"}, tools.GRAPH_NODE_BUDGET),
                              ({"seed_id": "concept:x", "depth": 3}, tools.GRAPH_NODE_BUDGET),
                              ({"seed_id": "concept:x", "depth": 1}, None)):
        b = _RecordingBridge(small)
        _graph_args(b, arguments)
        path, params = b.calls[-1]
        assert path == "/graph"
        assert params.get("max_nodes") == expect, arguments


def test_a_hub_with_no_depth_given_says_it_got_depth_one():
    served = {"kind": "graph", "seed": "concept:vinc-mcp", "depth": 1, "nodes": [],
              "edges": [], "depth_budget": {"requested_depth": 2, "served_depth": 1,
                                            "reach_at_requested": 640, "reach_served": 95,
                                            "max_nodes": tools.GRAPH_NODE_BUDGET}}
    out = _graph_args(_RecordingBridge(served), {"seed_id": "concept:vinc-mcp"})
    assert "served depth 1 instead of 2" in out["depth_note"]
    assert "hub" in out["depth_note"] and "640 concepts" in out["depth_note"]
    out = _graph_args(_RecordingBridge(served), {"seed_id": "concept:vinc-mcp", "depth": 2})
    assert "requested depth was lowered" in out["depth_note"]


def _fat_graph(seed="concept:agent-x", neighbours=40, chars=2500, second_ring=0):
    nodes = [{"id": seed, "label": "seed", "kind": "concept", "domain": "vinc/agent",
              "props": {"mission": "m", "reads": ["a", "b"], "never": ["merge"]},
              "one_liner": "the seed"}]
    edges = []
    for i in range(neighbours):
        nid = f"record:n{i}"
        nodes.append({"id": nid, "label": f"n{i}", "kind": "record", "domain": "vinc/x",
                      "props": {"note": "가" * chars}, "one_liner": "나" * 50})
        edges.append({"source": nid, "target": seed, "type": "RELATED_TO",
                      "evidence": "다" * 80})
        for j in range(second_ring):
            rid = f"record:n{i}-r{j}"
            nodes.append({"id": rid, "label": "second ring " * 8, "kind": "record",
                          "domain": "vinc/x", "props": {}, "one_liner": ""})
            edges.append({"source": rid, "target": nid, "type": "ATTACHES_TO",
                          "evidence": ""})
    return {"kind": "graph", "executed": True, "found": True, "seed": seed, "depth": 1,
            "nodes": nodes, "edges": edges}


def test_oversized_graph_keeps_the_seed_and_empties_neighbour_props_first():
    out = tools._shrink_graph_result(_fat_graph(), 20_000)
    assert out is not None
    seed = next(n for n in out["nodes"] if n["id"] == "concept:agent-x")
    assert seed["props"] == {"mission": "m", "reads": ["a", "b"], "never": ["merge"]}
    assert seed["one_liner"] == "the seed"
    assert out["shrunk"]["neighbour_props"] > 0
    assert out["shrunk"]["edge_evidence"] == 0
    assert all(e["evidence"] for e in out["edges"])
    assert "shrunk to fit" in out["note"]
    assert len(json.dumps(out, ensure_ascii=False)) <= 20_000


def test_oversized_graph_drops_the_second_ring_before_giving_up():
    fat = _fat_graph(neighbours=7, chars=10, second_ring=60)
    out = tools._shrink_graph_result(fat, 12_000)
    assert out is not None
    ids = {n["id"] for n in out["nodes"]}
    assert "concept:agent-x" in ids
    assert all(f"record:n{i}" in ids for i in range(7)), "직접 이웃이 잘렸다"
    assert not any("-r" in i for i in ids), "둘째 고리가 남았다"
    assert all("concept:agent-x" in (e["source"], e["target"]) for e in out["edges"])
    assert out["shrunk"]["far_nodes"] == 7 * 60 and out["shrunk"]["far_edges"] == 7 * 60
    assert "not touching the seed" in out["note"]


def test_oversized_graph_that_cannot_fit_is_still_refused():
    fat = _fat_graph(neighbours=2)
    fat["nodes"][0]["props"] = {"note": "라" * 30_000}
    assert tools._shrink_graph_result(fat, 20_000) is None


def test_oversized_graph_goes_through_the_dispatcher_as_a_shrunk_result():
    d = rpc.Dispatcher(_StubBridge(_fat_graph()))
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_graph",
                             "arguments": {"seed_id": "concept:agent-x", "depth": 1,
                                           "detail": "full"}}})
    res = r["result"]
    assert res["isError"] is False
    out = json.loads(res["content"][0]["text"])
    assert out["shrunk"]["neighbour_props"] > 0
    assert next(n for n in out["nodes"] if n["id"] == "concept:agent-x")["props"]["mission"] == "m"
    assert tools.SHRINKERS["vinc_graph"] is tools._shrink_graph_result



def test_shrunk_result_stays_under_the_limit_even_after_its_own_marker(monkeypatch):
    fat = _fat_graph(neighbours=6, chars=300)
    trimmed = json.loads(json.dumps(fat))
    trimmed["nodes"][1]["props"] = {}
    limit = len(json.dumps(trimmed, ensure_ascii=False)) + 50
    monkeypatch.setattr(rpc, "MAX_RESULT_CHARS", limit)
    d = rpc.Dispatcher(_StubBridge(fat))
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_graph",
                             "arguments": {"seed_id": "concept:agent-x", "depth": 1,
                                           "detail": "full"}}})
    res = r["result"]
    assert res["isError"] is False, res["content"][0]["text"]
    assert len(res["content"][0]["text"]) <= limit
    out = json.loads(res["content"][0]["text"])
    assert out["shrunk"]["neighbour_props"] >= 2 and "shrunk to fit" in out["note"]


@pytest.mark.parametrize("name,payload", [
    ("vinc_graph", _fat_graph(neighbours=6, chars=300, second_ring=3)),
    ("vinc_brief", {"kind": "brief", "grounds": ["a"] * 10,
                    "excerpts": [{"doc_id": "d", "text": "가" * 300}] * 10,
                    "links": {"items": [{"id": f"concept:l{i}", "type": "RELATED_TO"}
                                        for i in range(10)]}}),
    ("vinc_search", {"kind": "search", "rows": [{"id": f"doc#{i}", "snippet": "나" * 100}
                                                for i in range(40)],
                     "page": {"offset": 0, "limit": 40, "fingerprint": "abc123"},
                     "total_count": 40}),
])
def test_every_shrinker_marker_fits_in_the_reserve(name, payload):
    out = tools.SHRINKERS[name](json.loads(json.dumps(payload)), 2_000)
    assert out is not None
    bare = {k: v for k, v in out.items()
            if k not in ("shrunk", "note", "has_more", "next_cursor")}
    marker = (len(json.dumps(out, ensure_ascii=False))
              - len(json.dumps(bare, ensure_ascii=False)))
    assert 0 < marker < rpc._MARKER_RESERVE, (name, marker)


def test_normal_result_is_not_touched():
    d = rpc.Dispatcher(_StubBridge({"rows": [1, 2, 3]}))
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "vinc_domains", "arguments": {"detail": "full"}}})
    assert r["result"]["isError"] is False
    assert json.loads(r["result"]["content"][0]["text"]) == {"rows": [1, 2, 3]}


class _Srv:
    def __init__(self):
        app = MCPHTTPApp(_StubBridge(), static_token="tok")
        self.httpd = make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def preflight(self, origin):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/mcp", method="OPTIONS",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers)

    def stop(self):
        self.httpd.shutdown()


def test_cors_preflight_allows_claude_origins():
    s = _Srv()
    try:
        for origin in ("https://claude.ai", "https://claude.com",
                       "http://localhost:6274"):
            status, h = s.preflight(origin)
            assert status == 204, origin
            assert h.get("Access-Control-Allow-Origin") == origin, origin
            assert "Authorization" in h.get("Access-Control-Allow-Headers", ""), origin
    finally:
        s.stop()


def test_cors_does_not_reflect_unknown_origins():
    s = _Srv()
    try:
        status, h = s.preflight("https://evil.example")
        assert status == 204
        assert "Access-Control-Allow-Origin" not in h
    finally:
        s.stop()


def test_delete_tools_declare_owner_in_schema():
    by_name = {s["name"]: s for s in tools.specs()}
    for name in ("vinc_delete", "vinc_delete_edge", "vinc_merge_nodes"):
        props = by_name[name]["inputSchema"]["properties"]
        assert "owner" in props, f"{name} 스키마에 owner 가 없다"


def test_delete_tools_send_an_owner_scope():
    sent: list[dict] = []

    class _B(_StubBridge):
        def request(self, method, path, params=None, body=None, timeout=60):
            sent.append(body or {})
            return {"ok": True}

    b = _B()
    for name, args in (("vinc_delete", {"node_id": "concept:x"}),
                       ("vinc_delete_edge", {"from_id": "concept:a",
                                             "to_id": "concept:b",
                                             "type": "relates_to"}),
                       ("vinc_merge_nodes", {"keep_id": "concept:a",
                                             "drop_id": "concept:b"})):
        sent.clear()
        tools.call(name, args, b)
        assert sent[0].get("owner") == b.owner, f"{name} 이 owner 를 안 실었다"

    sent.clear()
    tools.call("vinc_delete", {"node_id": "concept:x", "owner": "user:victim"},
               b, forced_owner="user:alice")
    assert sent[0]["owner"] == "user:alice"


def test_hub_profile_hides_and_rejects_target():
    hub = tools.specs(hub=True)
    assert all("target" not in s["inputSchema"]["properties"] for s in hub)
    assert all("target" not in s["inputSchema"]["properties"] for s in tools.specs())

    try:
        tools.call("vinc_search", {"query": "x", "target": "remote"},
                   _StubBridge(), hub=True)
    except ValueError as exc:
        assert "target" in str(exc)
    else:
        raise AssertionError("허브 프로파일이 target:remote 를 받아들였다")


def test_bridge_does_not_retry_writes_that_may_have_landed():
    from vinc_mcp import bridge as br

    calls = {"n": 0}

    def _boom(*_a, **_k):
        calls["n"] += 1
        raise TimeoutError("read timed out")

    b = Bridge(base="http://127.0.0.1:1", token="t")
    orig = br.urllib.request.urlopen
    br.urllib.request.urlopen = _boom
    try:
        res = b.request("POST", "/ingest/fragment", body={"nodes": []},
                        retries=2, retry_delay=0)
        assert calls["n"] == 1, f"쓰기를 {calls['n']}번 보냈다"
        assert res.get("retryable") is False and "unconfirmed" in res["error"]

        calls["n"] = 0
        try:
            b.request("GET", "/search", params={"query": "x"},
                      retries=2, retry_delay=0)
        except TimeoutError:
            pass
        assert calls["n"] == 3, f"GET 재시도가 {calls['n']}회"

        calls["n"] = 0

        def _refused(*_a, **_k):
            calls["n"] += 1
            raise ConnectionRefusedError("nothing listening")

        br.urllib.request.urlopen = _refused
        try:
            b.request("POST", "/delete", body={"node": "concept:x"},
                      retries=2, retry_delay=0)
        except ConnectionRefusedError:
            pass
        assert calls["n"] == 3, f"연결 거부 재시도가 {calls['n']}회"
    finally:
        br.urllib.request.urlopen = orig
