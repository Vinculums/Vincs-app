from __future__ import annotations

import json
from urllib.parse import quote

import pytest

from test_rest_v1 import Server
from vinc_mcp import rest_routes, tools

NODE = {"kind": "node", "executed": True, "found": True,
        "node": {"id": "concept:x", "kind": "concept", "title": "Seen title", "rev": 3,
                 "props": {"mission": "Body text that a reference line leaves out."},
                 "tags": ["a"], "domain": "d"}}
DOC = {"kind": "doc.get", "executed": True, "doc_id": "guide", "text": "Whole document text.",
       "title": "Guide", "verified": True, "chunks": 1, "content_hash": "abc123",
       "updated_at": "2026-11-20T00:00:00Z"}
NODE_LINE = {"kind": "node", "executed": True, "found": True, "seen": True,
             "reference": "concept:x | Seen title | rev 3"}
DOC_LINE = {"kind": "doc.get", "executed": True, "doc_id": "guide", "seen": True,
            "reference": "guide | Guide | content_hash abc123"}
SPACE = {"id": "personal", "kind": "personal"}


class Bridge:
    owner = "user:local"

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, params, body))
        return self.reply


def _mcp(srv, name, arguments):
    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": name, "arguments": arguments}}
    status, _headers, body = srv.request("POST", "/mcp", body=rpc)
    assert status == 200
    return body["result"]


def _mcp_json(srv, name, arguments):
    result = _mcp(srv, name, arguments)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def srv():
    server = Server(scope="read")
    yield server
    server.close()


def test_without_seen_the_node_answer_is_the_stored_answer_byte_for_byte():
    bridge = Bridge(NODE)
    plain = tools.call("vinc_node", {"node_id": "concept:x"}, bridge)
    assert json.dumps(plain) == json.dumps(NODE)
    for absent in ({"seen": None}, {"seen": []}):
        out = tools.call("vinc_node", {"node_id": "concept:x", **absent}, bridge)
        assert json.dumps(out) == json.dumps(NODE)
    assert {tuple(sorted(c[2])) for c in bridge.calls} == {("node_id", "owner")}


def test_without_seen_the_document_answer_is_the_stored_answer_byte_for_byte():
    bridge = Bridge(DOC)
    plain = tools.call("vinc_doc_get", {"doc_id": "guide"}, bridge)
    assert json.dumps(plain) == json.dumps(DOC)
    for absent in ({"seen": None}, {"seen": []}):
        out = tools.call("vinc_doc_get", {"doc_id": "guide", **absent}, bridge)
        assert json.dumps(out) == json.dumps(DOC)
    assert {tuple(sorted(c[2])) for c in bridge.calls} == {("id", "owner")}


def test_a_listed_node_comes_back_as_one_reference_line():
    bridge = Bridge(NODE)
    out = tools.call("vinc_node", {"node_id": "concept:x", "seen": ["concept:y", "concept:x"]}, bridge)
    assert out == NODE_LINE
    assert "\n" not in out["reference"] and "node" not in out
    assert bridge.calls == [("GET", "/node", {"owner": "user:local", "node_id": "concept:x"}, None)]


def test_a_listed_document_comes_back_as_one_reference_line():
    bridge = Bridge(DOC)
    out = tools.call("vinc_doc_get", {"doc_id": "guide", "seen": ["guide"]}, bridge)
    assert out == DOC_LINE
    assert "text" not in out and "\n" not in out["reference"]
    assert bridge.calls == [("GET", "/doc", {"id": "guide", "owner": "user:local"}, None)]


class MapBridge:
    owner = "user:local"

    def __init__(self, nodes=None, docs=None):
        self.nodes, self.docs, self.calls = nodes or {}, docs or {}, []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, dict(params or {}), body))
        if path == "/node":
            node = self.nodes.get(params["node_id"])
            return {"kind": "node", "executed": True, "found": node is not None, "node": node}
        doc = self.docs.get(params["id"])
        if doc is None:
            return {"kind": "doc.get", "executed": False, "doc_id": params["id"], "error": "unknown doc_id"}
        return doc


def _node(node_id, title="T", rev=1):
    return {"id": node_id, "kind": "record", "title": title, "rev": rev, "props": {"body": "BODY"}}


def _doc(doc_id, title="T"):
    return {"kind": "doc.get", "executed": True, "doc_id": doc_id, "text": "BODY " + doc_id, "title": title,
            "verified": True, "chunks": 1, "content_hash": "h-" + doc_id}


NODES = {"record:a": _node("record:a", "A"), "record:a,b": _node("record:a,b", "AB"),
         "record:b": _node("record:b", "B"), "concept:x": _node("concept:x", "X"),
         " concept:x": _node(" concept:x", "Padded X")}
DOCS = {"guide": _doc("guide", "Guide"), "a": _doc("a", "A"), "a,b": _doc("a,b", "AB"), "b": _doc("b", "B"),
        " pad": _doc(" pad", "Padded"), "pad": _doc("pad", "Plain"), "x#00002": _doc("x#00002", "Literal")}


def _read_doc(doc_id, seen, bridge=None):
    return tools.call("vinc_doc_get", {"doc_id": doc_id, "seen": seen}, bridge or MapBridge(docs=DOCS))


def _read_node(node_id, seen, bridge=None):
    return tools.call("vinc_node", {"node_id": node_id, "seen": seen}, bridge or MapBridge(nodes=NODES))


def test_a_chunk_address_is_read_as_its_whole_document_and_only_that_direction_matches():
    assert _read_doc("guide#00002", ["guide"])["reference"] == "guide | Guide | content_hash h-guide"
    assert _read_doc("guide#00002", ["guide#00002"])["seen"] is True
    assert _read_doc("guide#00002", ["guide#00003"])["text"] == "BODY guide"
    assert _read_doc("guide", ["guide#00002"])["text"] == "BODY guide"


def test_a_document_named_like_a_chunk_address_is_not_matched_by_its_stripped_form():
    assert _read_doc("x#00002", ["x"])["text"] == "BODY x#00002"
    assert _read_doc("x#00002", ["x#00002"])["reference"] == "x#00002 | Literal | content_hash h-x#00002"


@pytest.mark.parametrize("requested,listed,line", [
    ("pad", [" pad"], False), (" pad", ["pad"], False), ("pad", ["pad "], False), ("pad", ["PAD"], False),
    (" pad", [" pad"], True), ("pad", ["pad"], True),
])
def test_document_ids_match_character_for_character_with_no_trimming(requested, listed, line):
    out = _read_doc(requested, listed)
    assert ("seen" in out) == line and ("text" in out) == (not line)


@pytest.mark.parametrize("requested,listed,line", [
    ("concept:x", [" concept:x"], False), (" concept:x", ["concept:x"], False),
    ("concept:x", ["concept:x "], False), ("concept:x", ["Concept:x"], False),
    (" concept:x", [" concept:x"], True), ("concept:x", ["concept:x"], True),
])
def test_node_ids_match_character_for_character_with_no_trimming(requested, listed, line):
    out = _read_node(requested, listed)
    assert ("seen" in out) == line and ("node" in out) == (not line)


@pytest.mark.parametrize("requested,listed,expected", [
    ("a", ["a,b"], "full"), ("a,b", ["a"], "full"), ("a,b", ["a", "b"], "full"),
    ("a,b", ["a,b"], "line"), ("a", ["a"], "line"),
])
def test_an_id_with_a_comma_is_one_id(requested, listed, expected):
    doc = _read_doc(requested, listed)
    assert ("seen" in doc) == (expected == "line") and ("text" in doc) == (expected == "full")
    node = _read_node("record:" + requested, ["record:" + i for i in listed])
    assert ("seen" in node) == (expected == "line") and ("node" in node) == (expected == "full")


def test_another_id_in_seen_returns_the_full_answer():
    node = Bridge(NODE)
    out = tools.call("vinc_node", {"node_id": "concept:x", "seen": ["concept:other", "concept"]}, node)
    assert json.dumps(out) == json.dumps(NODE)
    doc = Bridge(DOC)
    out = tools.call("vinc_doc_get", {"doc_id": "guide", "seen": ["guide-2", "other"]}, doc)
    assert json.dumps(out) == json.dumps(DOC)


def test_a_title_with_line_breaks_stays_one_line():
    node = {**NODE, "node": {**NODE["node"], "title": "Two\nlines\t here"}}
    out = tools.call("vinc_node", {"node_id": "concept:x", "seen": ["concept:x"]}, Bridge(node))
    assert out["reference"] == "concept:x | Two lines here | rev 3"


def test_a_node_without_a_revision_or_title_still_gets_its_id():
    node = {"kind": "node", "executed": True, "found": True, "node": {"id": "domain:vinc", "kind": "domain",
                                                                        "name": "vinc"}}
    out = tools.call("vinc_node", {"node_id": "domain:vinc", "seen": ["domain:vinc"]}, Bridge(node))
    assert out["reference"] == "domain:vinc | vinc"


@pytest.mark.parametrize("reply", [
    {"kind": "node", "executed": True, "found": False, "node": None},
    {"kind": "node", "executed": False, "error": "store_busy"},
])
def test_a_missing_or_unread_node_is_answered_whole_even_when_listed(reply):
    out = tools.call("vinc_node", {"node_id": "concept:x", "seen": ["concept:x"]}, Bridge(reply))
    assert out == reply


@pytest.mark.parametrize("reply", [
    {"kind": "doc.get", "executed": False, "doc_id": "guide", "error": "unknown doc_id"},
    {"kind": "doc.get", "executed": False, "doc_id": "guide", "error": "document is incomplete",
     "chunks": 1, "chunk_count": 2},
])
def test_a_missing_or_unread_document_is_answered_whole_even_when_listed(reply):
    out = tools.call("vinc_doc_get", {"doc_id": "guide", "seen": ["guide"]}, Bridge(reply))
    assert out == reply


def test_a_document_that_failed_its_integrity_check_is_never_hidden_behind_a_reference():
    broken = {**DOC, "verified": False}
    out = tools.call("vinc_doc_get", {"doc_id": "guide", "seen": ["guide"]}, Bridge(broken))
    assert out["text"] == DOC["text"] and "answer_note" in out and "seen" not in out


def test_mcp_returns_the_reference_line_without_an_omitted_note(srv):
    srv.bridge.override = NODE
    body = _mcp_json(srv, "vinc_node", {"node_id": "concept:x", "seen": ["concept:x"]})
    assert body == {**NODE_LINE, "space": SPACE}
    srv.bridge.override = DOC
    body = _mcp_json(srv, "vinc_doc_get", {"doc_id": "guide", "seen": ["guide"]})
    assert body == {**DOC_LINE, "space": SPACE}


def test_mcp_without_seen_or_with_another_id_is_unchanged(srv):
    srv.bridge.override = NODE
    plain = _mcp(srv, "vinc_node", {"node_id": "concept:x"})["content"][0]["text"]
    other = _mcp(srv, "vinc_node", {"node_id": "concept:x", "seen": ["concept:z"]})["content"][0]["text"]
    assert plain == other
    assert json.loads(plain)["node"]["props"] == NODE["node"]["props"]
    srv.bridge.override = DOC
    plain = _mcp(srv, "vinc_doc_get", {"doc_id": "guide"})["content"][0]["text"]
    other = _mcp(srv, "vinc_doc_get", {"doc_id": "guide", "seen": ["other"]})["content"][0]["text"]
    assert plain == other and json.loads(plain)["text"] == DOC["text"]


def test_rest_takes_one_seen_parameter_per_id(srv):
    srv.bridge.override = NODE
    node_url = "/v1/nodes/" + quote("concept:x", safe="")
    status, _h, body = srv.request("GET", node_url + "?seen=concept:y&seen=concept:x")
    assert (status, body) == (200, {**NODE_LINE, "space": SPACE})
    status, _h, body = srv.request("GET", node_url + "?seen=concept:x")
    assert (status, body) == (200, {**NODE_LINE, "space": SPACE})
    status, _h, body = srv.request("GET", node_url + "?seen=concept:y")
    assert (status, body) == (200, {**NODE, "space": SPACE})
    status, _h, body = srv.request("GET", node_url)
    assert (status, body) == (200, {**NODE, "space": SPACE})
    srv.bridge.override = DOC
    status, _h, body = srv.request("GET", "/v1/documents/guide?seen=other&seen=guide")
    assert (status, body) == (200, {**DOC_LINE, "space": SPACE})
    status, _h, body = srv.request("GET", "/v1/documents/guide")
    assert (status, body) == (200, {**DOC, "space": SPACE})


def test_rest_never_splits_a_seen_value_on_commas(srv):
    bridge = MapBridge(nodes=NODES, docs=DOCS)
    srv.bridge.request = bridge.request
    for listed in ("record:a,b", "record:a%2Cb"):
        status, _h, body = srv.request("GET", "/v1/nodes/record%3Aa?seen=" + listed)
        assert status == 200 and "node" in body and "seen" not in body
        status, _h, body = srv.request("GET", "/v1/nodes/record%3Aa%2Cb?seen=" + listed)
        assert status == 200 and body["seen"] is True and body["reference"] == "record:a,b | AB | rev 1"
        status, _h, body = srv.request("GET", "/v1/nodes/record%3Aa%2Cb?seen=record:a&seen=record:b")
        assert status == 200 and "node" in body
    for listed in ("a,b", "a%2Cb"):
        status, _h, body = srv.request("GET", "/v1/documents/a?seen=" + listed)
        assert status == 200 and body["text"] == "BODY a"
        status, _h, body = srv.request("GET", "/v1/documents/a%2Cb?seen=" + listed)
        assert status == 200 and body["seen"] is True and body["doc_id"] == "a,b"


def test_rest_matches_a_padded_id_exactly(srv):
    bridge = MapBridge(docs=DOCS)
    srv.bridge.request = bridge.request
    status, _h, body = srv.request("GET", "/v1/documents/pad?seen=%20pad")
    assert status == 200 and body["text"] == "BODY pad"
    status, _h, body = srv.request("GET", "/v1/documents/%20pad?seen=pad")
    assert status == 200 and body["text"] == "BODY  pad"
    status, _h, body = srv.request("GET", "/v1/documents/%20pad?seen=%20pad")
    assert status == 200 and body["seen"] is True


def test_only_seen_may_repeat_on_a_rest_route(srv):
    status, _h, body = srv.request("GET", "/v1/nodes/concept%3Ax?seen=a&seen=b&space=personal&space=personal")
    assert status == 400 and "repeated parameter: space" in body["error"]["message"]
    assert "seen" not in body["error"]["message"]
    status, _h, body = srv.request("GET", "/v1/events?limit=1&limit=2")
    assert status == 400 and "repeated parameter: limit" in body["error"]["message"]
    status, _h, body = srv.request("GET", "/v1/episodes?tags=a&tags=b")
    assert status == 400 and "repeated parameter: tags" in body["error"]["message"]
    assert srv.bridge.calls == []


def test_rest_and_mcp_answer_the_same_line(srv):
    srv.bridge.override = NODE
    rest = srv.request("GET", "/v1/nodes/concept%3Ax?seen=concept:x")[2]
    mcp = _mcp_json(srv, "vinc_node", {"node_id": "concept:x", "seen": ["concept:x"]})
    assert rest == mcp


BAD_SEEN = [
    "concept:x",
    {"concept:x": True},
    5,
    True,
    [""],
    ["   "],
    [5],
    [None],
    [["concept:x"]],
    ["concept:x", {"id": "concept:y"}],
    ["bad\x1fid"],
    ["x" * 1025],
    ["concept:%d" % i for i in range(201)],
]


@pytest.mark.parametrize("name,arguments", [
    ("vinc_node", {"node_id": "concept:x"}),
    ("vinc_doc_get", {"doc_id": "guide"}),
])
@pytest.mark.parametrize("bad", BAD_SEEN, ids=lambda v: repr(v)[:30])
def test_a_bad_seen_is_refused_as_invalid_argument_before_anything_runs(srv, name, arguments, bad):
    result = _mcp(srv, name, {**arguments, "seen": bad})
    assert result["isError"] is True
    meta = result["_meta"]["vinc_invalid_argument"]
    assert meta["tool"] == name and meta["argument"] == "seen"
    assert result["content"][0]["text"].startswith("Invalid argument: seen must be an array")
    assert srv.bridge.calls == []


def test_the_largest_allowed_list_is_accepted(srv):
    srv.bridge.override = NODE
    ids = ["concept:%d" % i for i in range(199)] + ["concept:x"]
    body = _mcp_json(srv, "vinc_node", {"node_id": "concept:x", "seen": ids})
    assert body["reference"] == NODE_LINE["reference"]


def test_rest_refuses_a_bad_seen_with_invalid_argument_and_no_read(srv):
    too_many = "&".join("seen=concept:%d" % i for i in range(201))
    for url in ("/v1/nodes/concept%3Ax?seen=concept:x&seen=",
                "/v1/nodes/concept%3Ax?seen=",
                "/v1/documents/guide?seen=a&seen=%20&seen=b",
                "/v1/documents/guide?seen=bad%1Fid",
                "/v1/nodes/concept%3Ax?" + too_many):
        status, _h, body = srv.request("GET", url)
        assert status == 400 and body["error"]["code"] == "invalid_argument", url
    assert srv.bridge.calls == []


def test_only_node_and_document_reads_take_seen():
    takes = {item["name"] for item in tools.TOOLS if "seen" in item["inputSchema"]["properties"]}
    assert takes == {"vinc_node", "vinc_doc_get"}
    routed = {route.tool for route in rest_routes.READ_ROUTES if "seen" in route.query}
    assert routed == {"vinc_node", "vinc_doc_get"}
    for hosted in tools.specs(hub=True) + tools.specs():
        has = "seen" in hosted["inputSchema"]["properties"]
        assert has == (hosted["name"] in {"vinc_node", "vinc_doc_get"})
