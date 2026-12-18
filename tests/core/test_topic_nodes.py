from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from api import cli, cli_output, cli_target, docstore, fragment, graph_read, query, remote_client, routes, topic_description
from api.cli_tools import tool_request
from api.server import VincApp
from store import pkns
from store.backend import open_store
from store.config import app_store_config
from vinc_mcp import capability_maps, rest_routes, toolcall, tools
from vinc_mcp.bridge import Bridge

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "mcp"))
from test_rest_v1 import Server as RestServer  # noqa: E402

OWNER = "user:u1"
OTHER = "user:other-owner"
TEAM = "0198c0de-1111-7222-8333-444455556666"


def _open(path: Path):
    s = open_store(app_store_config(str(path)))
    s.migrate(dim=768)
    return s


@pytest.fixture(params=[False, True], ids=["plain", "namespaced"])
def seeded_store(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if request.param else "off")
    store = _open(tmp_path / "db")
    try:
        fragment.merge_fragment(
            {
                "owner": OWNER,
                "nodes": [
                    {"id": "concept:design-tokens", "type": "concept", "title": "Design Tokens", "domain": "vinc/design",
                     "one_liner": "Named design values",
                     "valid_from": "2026-01-01", "valid_until": "2027-01-01",
                     "props": {"dtcg": {"path": "color.primary", "value": "#112233"}, "owner_note": "keep"}},
                    {"id": "concept:token-scale", "type": "concept", "title": "Token Scale", "domain": "vinc/design/tokens",
                     "props": {"scale": [1, 2, 3]}},
                    {"id": "episode:design-review", "type": "episode", "title": "Design Review", "domain": "vinc/design", "date": "2026-11-01",
                     "props": {"attendees": 3}},
                    {"id": "record:contrast-ratio", "type": "record", "title": "Contrast Ratio", "domain": "vinc/design",
                     "valid_from": "2026-02-01", "props": {"ratio": 4.5}},
                    {"id": "decision:use-tokens", "type": "decision", "title": "Use Tokens", "domain": "vinc/design",
                     "props": {"status": "accepted"}},
                    {"id": "person:ada", "type": "Person", "title": "Ada", "domain": "vinc/design",
                     "props": {"role": "designer"}},
                    {"id": "concept:sibling", "type": "concept", "title": "Sibling", "domain": "vinc/design-system"},
                    {"id": "concept:other-topic", "type": "concept", "title": "Other Topic", "domain": "vinc/ai"},
                ],
                "edges": [],
            },
            store=store,
        )
        docstore.put_doc(
            store,
            owner=OWNER,
            text="About design",
            doc_id=docstore.doc_id_for_origin(OWNER, topic_description.ORIGIN + ":vinc/design"),
            title="Topic description: vinc/design",
            origin=topic_description.ORIGIN,
            topic="vinc/design",
            link=False,
        )
        fragment.merge_fragment(
            {
                "owner": OTHER,
                "nodes": [
                    {"id": "concept:foreign", "type": "concept", "title": "Foreign Concept", "domain": "vinc/design"},
                    {"id": "person:bob", "type": "Person", "title": "Bob", "domain": "vinc/design/tokens"},
                ],
                "edges": [],
            },
            store=store,
        )
        yield store
    finally:
        store.close()


class _StoreBridge(Bridge):
    def __init__(self, store, owner=OWNER):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)
        self.app = VincApp(store=store)
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, dict(params or {})))
        _code, obj = routes.dispatch(self.app, method, path, dict(params or {}))
        return obj


def test_topic_nodes_subtree_vs_exact_and_mirror_and_owner_isolation(seeded_store):
    res = query.topic_nodes("vinc/design/", owner=OWNER, store=seeded_store)
    assert res["executed"] is True
    assert res["kind"] == "topic_nodes"
    assert res["topic"] == "vinc/design"
    assert res["exact"] is False
    ids = [r["id"] for r in res["rows"]]
    assert res["total"] == 6
    assert res["truncated"] is False
    assert res["next_offset"] is None
    assert set(ids) == {
        "concept:design-tokens",
        "concept:token-scale",
        "episode:design-review",
        "record:contrast-ratio",
        "decision:use-tokens",
        "person:ada",
    }
    assert "concept:sibling" not in ids
    assert "concept:other-topic" not in ids
    assert "concept:foreign" not in ids
    assert "person:bob" not in ids
    desc_mirror_id = "concept:doc." + docstore.doc_id_for_origin(OWNER, topic_description.ORIGIN + ":vinc/design")
    assert desc_mirror_id not in ids
    assert all(not id_val.startswith(OWNER + pkns.SEP) for id_val in ids)
    assert all(set(row) == {"id", "kind", "title", "domain"} for row in res["rows"])
    assert res["rows"] == sorted(res["rows"], key=lambda r: (r["kind"], r["title"], r["id"]))

    exact_res = query.topic_nodes("vinc/design", exact=True, owner=OWNER, store=seeded_store)
    assert exact_res["executed"] is True
    assert exact_res["exact"] is True
    assert exact_res["total"] == 5
    assert "concept:token-scale" not in [r["id"] for r in exact_res["rows"]]


@pytest.mark.parametrize(
    ("kind_arg", "expected_ids"),
    [
        ("concept", ["concept:design-tokens", "concept:token-scale"]),
        ("Concept", ["concept:design-tokens", "concept:token-scale"]),
        ("episode", ["episode:design-review"]),
        ("record", ["record:contrast-ratio"]),
        ("decision", ["decision:use-tokens"]),
        ("entity", ["person:ada"]),
    ],
)
def test_topic_nodes_filters_by_kind(seeded_store, kind_arg, expected_ids):
    res = query.topic_nodes("vinc/design", kind=kind_arg, owner=OWNER, store=seeded_store)
    assert res["executed"] is True
    assert [r["id"] for r in res["rows"]] == expected_ids
    assert all(r["kind"] == kind_arg.lower() for r in res["rows"])


def test_topic_nodes_pagination(seeded_store):
    p1 = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=0, store=seeded_store)
    p2 = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=2, store=seeded_store)
    p3 = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=4, store=seeded_store)
    p4 = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=10, store=seeded_store)
    assert (p1["total"], p1["truncated"], p1["next_offset"]) == (6, True, 2)
    assert (p2["total"], p2["truncated"], p2["next_offset"]) == (6, True, 4)
    assert (p3["total"], p3["truncated"], p3["next_offset"]) == (6, False, None)
    assert (p4["total"], p4["truncated"], p4["next_offset"], p4["rows"]) == (6, False, None, [])
    collected = p1["rows"] + p2["rows"] + p3["rows"]
    assert len(collected) == 6
    assert len({r["id"] for r in collected}) == 6


@pytest.mark.parametrize("bad_topic", ["", "   ", "///", "(none)"])
def test_topic_nodes_rejects_invalid_topic(seeded_store, bad_topic):
    res = query.topic_nodes(bad_topic, owner=OWNER, store=seeded_store)
    assert res["executed"] is False
    assert res["error"].startswith("invalid_topic:")


@pytest.mark.parametrize("bad_kind", ["", "unknown", "concepts", "bridge", "domain"])
def test_topic_nodes_rejects_invalid_kind(seeded_store, bad_kind):
    res = query.topic_nodes("vinc/design", kind=bad_kind, owner=OWNER, store=seeded_store)
    assert res["executed"] is False
    assert res["error"].startswith("invalid_kind:")


def test_topic_nodes_consistent_with_domains_mirror_exclusion(seeded_store):
    dom_rows = {r["domain"]: r for r in query.domains(owner=OWNER, store=seeded_store)["rows"]}
    listed = query.topic_nodes("vinc/design", exact=True, owner=OWNER, store=seeded_store)
    assert dom_rows["vinc/design"]["topic_descriptions"] == 1
    assert listed["total"] == dom_rows["vinc/design"]["total"]

    desc_mirror_id = "concept:doc." + docstore.doc_id_for_origin(OWNER, topic_description.ORIGIN + ":vinc/design")
    docstore.put_doc(
        seeded_store,
        owner=OWNER,
        text="Manual note",
        doc_id="topic.design-notes",
        title="Topic Design Notes",
        origin="manual",
        topic="vinc/design",
        link=False,
    )
    dom_after = {r["domain"]: r for r in query.domains(owner=OWNER, store=seeded_store)["rows"]}["vinc/design"]
    listed_after = query.topic_nodes("vinc/design", exact=True, owner=OWNER, store=seeded_store)
    listed_ids = [r["id"] for r in listed_after["rows"]]
    assert listed_after["total"] == dom_after["total"] == listed["total"] + 1
    assert "concept:doc.topic.design-notes" in listed_ids
    assert desc_mirror_id not in listed_ids


def test_mcp_tool_validation_and_http_execution(seeded_store):
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_topic_nodes")
    assert spec["annotations"]["readOnlyHint"] is True
    assert tools.tool_tier("vinc_topic_nodes") == "viewer"
    assert capability_maps.VINC_MAP["vinc_topic_nodes"] == ("vinc.read",)

    bridge = _StoreBridge(seeded_store)
    for bad in (
        {},
        {"topic": "   "},
        {"topic": "(none)"},
        {"topic": "vinc/design", "kind": "concepts"},
        {"topic": "vinc/design", "limit": 0},
        {"topic": "vinc/design", "limit": 1001},
        {"topic": "vinc/design", "offset": -1},
    ):
        with pytest.raises(tools.InvalidArgument):
            toolcall.call("vinc_topic_nodes", bad, bridge)
    assert bridge.calls == []

    out = toolcall.call("vinc_topic_nodes", {"topic": "vinc/design", "kind": "entity"}, bridge)
    assert out["executed"] is True
    assert [r["id"] for r in out["rows"]] == ["person:ada"]

    srv = RestServer(role="viewer", scope="read")
    srv.bridge.request = bridge.request
    try:
        status, _, rpc_body = srv.request(
            "POST",
            "/mcp",
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "vinc_topic_nodes",
                    "arguments": {"topic": "vinc/design", "kind": "record", "owner": OTHER},
                },
            },
        )
        assert status == 200
        payload = json.loads(rpc_body["result"]["content"][0]["text"])
        assert payload["executed"] is True
        assert [r["id"] for r in payload["rows"]] == ["record:contrast-ratio"]
        assert bridge.calls[-1][2]["owner"] == OWNER
    finally:
        srv.close()


def test_sidecar_read_topic_nodes_errors(seeded_store):
    app = VincApp(store=seeded_store)
    for params in (
        {"owner": OWNER},
        {"topic": "(none)", "owner": OWNER},
        {"topic": "vinc/design", "kind": "bogus", "owner": OWNER},
        {"topic": "vinc/design", "limit": "abc", "owner": OWNER},
        {"topic": "vinc/design", "offset": "abc", "owner": OWNER},
        {"topic": "vinc/design", "limit": "0", "owner": OWNER},
        {"topic": "vinc/design", "offset": "-1", "owner": OWNER},
    ):
        code, obj = routes.dispatch(app, "GET", "/topic-nodes", params)
        assert code == 400 and obj["executed"] is False


def test_rest_v1_topic_nodes_coercion_errors_and_capability(seeded_store):
    route = next(r for r in rest_routes.READ_ROUTES if r.tool == "vinc_topic_nodes")
    assert (route.method, route.path) == ("GET", "/v1/topics/nodes")

    srv = RestServer(role="viewer", scope="read")
    bridge = _StoreBridge(seeded_store)
    srv.bridge.request = bridge.request
    try:
        status, _, body = srv.request(
            "GET",
            f"/v1/topics/nodes?topic=vinc%2Fdesign&kind=concept&exact=true&limit=1&offset=0&space={TEAM}",
        )
        assert status == 200
        assert body["exact"] is True
        assert body["total"] == 0
        assert body["rows"] == []
        assert bridge.calls[-1][2]["owner"] == "team:" + TEAM

        status, _, body = srv.request(
            "GET",
            "/v1/topics/nodes?topic=vinc%2Fdesign&kind=concept&exact=false&limit=1&offset=1",
        )
        assert status == 200
        assert body["exact"] is False
        assert body["total"] == 2
        assert body["offset"] == 1
        assert body["truncated"] is False
        assert body["next_offset"] is None
        assert [r["id"] for r in body["rows"]] == ["concept:token-scale"]
        assert bridge.calls[-1][2]["owner"] == OWNER

        for bad_path in (
            "/v1/topics/nodes",
            "/v1/topics/nodes?topic=(none)",
            "/v1/topics/nodes?topic=vinc/design&kind=bogus",
            "/v1/topics/nodes?topic=vinc/design&exact=maybe",
            "/v1/topics/nodes?topic=vinc/design&limit=0",
            "/v1/topics/nodes?topic=vinc/design&offset=-1",
        ):
            status, _, err = srv.request("GET", bad_path)
            assert status == 400 and err["error"]["code"] == "invalid_argument", (bad_path, status, err)
    finally:
        srv.close()


def test_cli_topic_ls_local_and_account(tmp_path, monkeypatch):
    assert "topic" in cli_target.TOOL_CMDS
    assert cli_output.LIST_FIELDS["topic ls"] == "rows"

    parser = cli.build_parser()
    parsed = parser.parse_args(
        ["topic", "ls", "vinc/design", "--kind", "concept", "--exact", "--limit", "5", "--offset", "1", "--owner", OWNER]
    )
    assert tool_request(parsed) == (
        "vinc_topic_nodes",
        {"owner": OWNER, "topic": "vinc/design", "kind": "concept", "exact": True, "limit": 5, "offset": 1},
        None,
    )

    monkeypatch.setenv("VINC_PK_NAMESPACED", "off")
    db_dir = tmp_path / "cli_db"
    store = _open(db_dir)
    fragment.merge_fragment(
        {
            "owner": OWNER,
            "nodes": [
                {"id": "concept:alpha", "type": "concept", "title": "Alpha", "domain": "vinc/design"},
                {"id": "concept:beta", "type": "concept", "title": "Beta", "domain": "vinc/design/sub"},
            ],
            "edges": [],
        },
        store=store,
    )
    store.close()

    monkeypatch.setenv("MEMORY_DATA_DIR", str(db_dir))
    monkeypatch.setenv("VINC_TARGET", "local")
    monkeypatch.setattr("api.cli_tools.attached_bridge", lambda _args: None)

    out_human = io.StringIO()
    with redirect_stdout(out_human):
        code = cli.main(["--format", "human", "topic", "ls", "vinc/design", "--owner", OWNER])
    assert code == 0
    assert out_human.getvalue() == (
        "concept:alpha\tconcept\tAlpha\tvinc/design\n"
        "concept:beta\tconcept\tBeta\tvinc/design/sub\n"
    )

    out_json = io.StringIO()
    with redirect_stdout(out_json):
        code = cli.main(["--format", "json", "topic", "ls", "vinc/design", "--exact", "--owner", OWNER])
    assert code == 0
    parsed_json = json.loads(out_json.getvalue())
    assert parsed_json["total"] == 1
    assert [r["id"] for r in parsed_json["rows"]] == ["concept:alpha"]

    out_ndjson = io.StringIO()
    with redirect_stdout(out_ndjson):
        code = cli.main(["--format", "ndjson", "topic", "ls", "vinc/design", "--owner", OWNER])
    assert code == 0
    lines = [json.loads(line) for line in out_ndjson.getvalue().splitlines()]
    assert [row["id"] for row in lines] == ["concept:alpha", "concept:beta"]

    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_API_URL", "https://api.test")
    seen = []

    class _Resp:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return json.dumps(self.payload).encode("utf-8")

    def fake_urlopen(request, **_kw):
        seen.append(request)
        return _Resp({"kind": "topic_nodes", "executed": True, "topic": "vinc/design", "exact": True,
                      "rows": [{"id": "concept:alpha", "kind": "concept", "title": "Alpha", "domain": "vinc/design"}],
                      "total": 1, "offset": 0, "truncated": False, "next_offset": None})

    monkeypatch.setattr(remote_client, "urlopen", fake_urlopen)
    out_acct = io.StringIO()
    err_acct = io.StringIO()
    with redirect_stdout(out_acct), redirect_stderr(err_acct):
        code = cli.main([
            "--target", "account", "--space", TEAM, "--format", "json",
            "topic", "ls", "vinc/design", "--kind", "concept", "--exact", "--limit", "5", "--offset", "2",
        ])
    assert code == 0 and err_acct.getvalue() == ""
    url = urlsplit(seen[0].full_url)
    assert seen[0].get_method() == "GET"
    assert url.path == "/v1/topics/nodes"
    assert parse_qs(url.query) == {
        "topic": ["vinc/design"],
        "kind": ["concept"],
        "exact": ["true"],
        "limit": ["5"],
        "offset": ["2"],
        "space": [TEAM],
    }
    assert "owner" not in parse_qs(url.query)


BASE_KEYS = ["id", "kind", "title", "domain"]
PROPS_KEYS = BASE_KEYS + ["props", "one_liner", "valid_from", "valid_until"]
EXPECTED_PROPS = {
    "concept:design-tokens": ({"dtcg": {"path": "color.primary", "value": "#112233"}, "owner_note": "keep"},
                              "Named design values", "2026-01-01", "2027-01-01"),
    "concept:token-scale": ({"scale": [1, 2, 3]}, "", "", ""),
    "episode:design-review": ({"attendees": 3}, "", "", ""),
    "record:contrast-ratio": ({"ratio": 4.5}, "", "2026-02-01", ""),
    "decision:use-tokens": ({"status": "accepted"}, "", "", ""),
    "person:ada": ({"role": "designer"}, "", "", ""),
}


def _strip_props(rows):
    return [{k: r[k] for k in BASE_KEYS} for r in rows]


class _SpyExecute:
    def __init__(self, monkeypatch, fail_on=None):
        self.plans = []
        self._real = graph_read.execute
        self._fail_on = fail_on
        monkeypatch.setattr(graph_read, "execute", self)

    def __call__(self, plan, *args, **kwargs):
        self.plans.append(plan)
        if plan.kind == self._fail_on:
            return {"executed": False, "error": "store_unavailable: props read failed", "note": "spy"}
        return self._real(plan, *args, **kwargs)

    def named(self, name):
        return [p for p in self.plans if p.kind == name]


def test_topic_nodes_props_adds_props_one_liner_and_validity_to_each_row(seeded_store):
    res = query.topic_nodes("vinc/design", owner=OWNER, props=True, store=seeded_store)
    assert res["executed"] is True
    assert res["total"] == 6 and res["truncated"] is False and res["next_offset"] is None
    assert all(list(r) == PROPS_KEYS for r in res["rows"])
    got = {r["id"]: (r["props"], r["one_liner"], r["valid_from"], r["valid_until"]) for r in res["rows"]}
    assert got == EXPECTED_PROPS
    plain = query.topic_nodes("vinc/design", owner=OWNER, store=seeded_store)
    assert _strip_props(res["rows"]) == plain["rows"]
    assert {k: v for k, v in res.items() if k != "rows"} == {k: v for k, v in plain.items() if k != "rows"}


def test_topic_nodes_without_props_is_unchanged(seeded_store):
    default = query.topic_nodes("vinc/design", owner=OWNER, store=seeded_store)
    explicit = query.topic_nodes("vinc/design", owner=OWNER, props=False, store=seeded_store)
    assert explicit == default
    assert all(list(r) == BASE_KEYS for r in default["rows"])
    assert list(default) == ["kind", "executed", "topic", "exact", "rows", "total", "offset",
                             "truncated", "next_offset"]


def test_topic_nodes_props_respects_kind_exact_and_owner_scope(seeded_store):
    only = query.topic_nodes("vinc/design", kind="concept", owner=OWNER, props=True, store=seeded_store)
    assert [r["id"] for r in only["rows"]] == ["concept:design-tokens", "concept:token-scale"]
    assert all(list(r) == PROPS_KEYS for r in only["rows"])
    exact = query.topic_nodes("vinc/design", exact=True, owner=OWNER, props=True, store=seeded_store)
    assert "concept:token-scale" not in [r["id"] for r in exact["rows"]]
    foreign = query.topic_nodes("vinc/design", owner=OTHER, props=True, store=seeded_store)
    assert [r["id"] for r in foreign["rows"]] == ["concept:foreign", "person:bob"]
    assert [r["props"] for r in foreign["rows"]] == [{}, {}]
    assert all("owner_note" not in json.dumps(r["props"]) for r in foreign["rows"])


def test_topic_nodes_props_paging_is_stable_and_matches_plain_paging(seeded_store):
    pages, offset = [], 0
    while offset is not None:
        with_props = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=offset, props=True,
                                       store=seeded_store)
        plain = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=offset, store=seeded_store)
        assert with_props["executed"] is True
        assert (with_props["total"], with_props["offset"], with_props["truncated"], with_props["next_offset"]) == (
            plain["total"], plain["offset"], plain["truncated"], plain["next_offset"])
        assert _strip_props(with_props["rows"]) == plain["rows"]
        pages.append(with_props)
        offset = with_props["next_offset"]
    assert [p["offset"] for p in pages] == [0, 2, 4]
    collected = [r for p in pages for r in p["rows"]]
    full = query.topic_nodes("vinc/design", owner=OWNER, limit=1000, props=True, store=seeded_store)
    assert collected == full["rows"]
    assert len({r["id"] for r in collected}) == 6
    again = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=2, props=True, store=seeded_store)
    assert again["rows"] == pages[1]["rows"]


def test_topic_nodes_props_are_read_for_the_returned_page_only(seeded_store, monkeypatch):
    plain = query.topic_nodes("vinc/design", owner=OWNER, store=seeded_store)
    page_ids = {r["id"] for r in plain["rows"][2:4]}
    spy = _SpyExecute(monkeypatch)
    res = query.topic_nodes("vinc/design", owner=OWNER, limit=2, offset=2, props=True, store=seeded_store)
    assert {r["id"] for r in res["rows"]} == page_ids
    listing = spy.named("topic_nodes")
    assert 1 <= len(listing) <= 2 and all("props" not in p.cypher and "LIMIT" in p.cypher for p in listing)
    reads = spy.named("topic_nodes_props")
    assert reads and len(reads) <= 2
    requested = {pkns.strip(i) for plan in reads for i in plan.params["ids"]}
    assert requested == page_ids
    assert all("n.props" in plan.cypher for plan in reads)


def test_topic_nodes_props_reads_nothing_when_the_page_is_empty_or_props_is_off(seeded_store, monkeypatch):
    spy = _SpyExecute(monkeypatch)
    off = query.topic_nodes("vinc/design", owner=OWNER, limit=2, store=seeded_store)
    assert off["executed"] is True and spy.named("topic_nodes_props") == []
    beyond = query.topic_nodes("vinc/design", owner=OWNER, offset=50, props=True, store=seeded_store)
    assert (beyond["rows"], beyond["total"], beyond["truncated"], beyond["next_offset"]) == ([], 6, False, None)
    assert spy.named("topic_nodes_props") == []


def test_topic_nodes_props_read_failure_is_an_error_not_a_partial_page(seeded_store, monkeypatch):
    _SpyExecute(monkeypatch, fail_on="topic_nodes_props")
    res = query.topic_nodes("vinc/design", owner=OWNER, props=True, store=seeded_store)
    assert res["executed"] is False
    assert res["error"].startswith("store_unavailable")
    assert res["rows"] == [] and res["total"] == 0 and res["topic"] == "vinc/design"


@pytest.mark.parametrize("bad", [0, 1001, True, "5"])
def test_topic_nodes_props_keeps_the_limit_range(seeded_store, bad):
    res = query.topic_nodes("vinc/design", owner=OWNER, limit=bad, props=True, store=seeded_store)
    assert res["executed"] is False and res["error"].startswith("invalid_limit:")
    assert query.topic_nodes("vinc/design", owner=OWNER, limit=1000, props=True, store=seeded_store)["executed"] is True


def test_mcp_topic_nodes_props_argument(seeded_store):
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_topic_nodes")
    assert spec["inputSchema"]["properties"]["props"]["type"] == "boolean"
    assert spec["inputSchema"]["properties"]["props"]["default"] is False
    assert "props" not in spec["inputSchema"].get("required", [])

    bridge = _StoreBridge(seeded_store)
    out = toolcall.call("vinc_topic_nodes", {"topic": "vinc/design", "kind": "concept", "props": True}, bridge)
    assert out["executed"] is True
    assert all(list(r) == PROPS_KEYS for r in out["rows"])
    assert bridge.calls[-1][2]["props"] == "true"
    assert {r["id"]: r["props"] for r in out["rows"]}["concept:design-tokens"]["owner_note"] == "keep"

    plain = toolcall.call("vinc_topic_nodes", {"topic": "vinc/design", "kind": "concept"}, bridge)
    assert "props" not in bridge.calls[-1][2]
    assert all(list(r) == BASE_KEYS for r in plain["rows"])
    off = toolcall.call("vinc_topic_nodes", {"topic": "vinc/design", "kind": "concept", "props": False}, bridge)
    assert "props" not in bridge.calls[-1][2] and off == plain


def test_sidecar_topic_nodes_props_param(seeded_store):
    app = VincApp(store=seeded_store)
    base = {"topic": "vinc/design", "kind": "record", "owner": OWNER}
    code, with_props = routes.dispatch(app, "GET", "/topic-nodes", {**base, "props": "true"})
    assert code == 200
    assert with_props["rows"] == [{
        "id": "record:contrast-ratio", "kind": "record", "title": "Contrast Ratio", "domain": "vinc/design",
        "props": {"ratio": 4.5}, "one_liner": "", "valid_from": "2026-02-01", "valid_until": ""}]
    for off in ({}, {"props": "false"}, {"props": ""}):
        code, plain = routes.dispatch(app, "GET", "/topic-nodes", {**base, **off})
        assert code == 200
        assert all(list(r) == BASE_KEYS for r in plain["rows"])


def test_rest_v1_topic_nodes_props_query(seeded_store):
    route = next(r for r in rest_routes.READ_ROUTES if r.tool == "vinc_topic_nodes")
    assert "props" in route.query

    srv = RestServer(role="viewer", scope="read")
    bridge = _StoreBridge(seeded_store)
    srv.bridge.request = bridge.request
    try:
        status, _, body = srv.request(
            "GET", "/v1/topics/nodes?topic=vinc%2Fdesign&kind=concept&limit=1&offset=0&props=true")
        assert status == 200
        assert [list(r) for r in body["rows"]] == [PROPS_KEYS]
        assert body["rows"][0]["one_liner"] == "Named design values"
        assert (body["total"], body["truncated"], body["next_offset"]) == (2, True, 1)
        assert bridge.calls[-1][2]["props"] == "true"

        status, _, body = srv.request(
            "GET", "/v1/topics/nodes?topic=vinc%2Fdesign&kind=concept&limit=1&offset=1&props=true")
        assert status == 200
        assert [r["id"] for r in body["rows"]] == ["concept:token-scale"]
        assert (body["truncated"], body["next_offset"]) == (False, None)

        status, _, body = srv.request("GET", "/v1/topics/nodes?topic=vinc%2Fdesign&kind=concept&props=false")
        assert status == 200
        assert all(list(r) == BASE_KEYS for r in body["rows"])
        assert "props" not in bridge.calls[-1][2]

        status, _, err = srv.request("GET", "/v1/topics/nodes?topic=vinc%2Fdesign&props=maybe")
        assert status == 400 and err["error"]["code"] == "invalid_argument"
    finally:
        srv.close()


def test_cli_topic_ls_props_flag_local_and_account(tmp_path, monkeypatch):
    parser = cli.build_parser()
    parsed = parser.parse_args(["topic", "ls", "vinc/design", "--props", "--limit", "5", "--owner", OWNER])
    assert tool_request(parsed) == (
        "vinc_topic_nodes", {"owner": OWNER, "topic": "vinc/design", "props": True, "limit": 5}, None)
    plain = parser.parse_args(["topic", "ls", "vinc/design", "--owner", OWNER])
    assert "props" not in tool_request(plain)[1]

    monkeypatch.setenv("VINC_PK_NAMESPACED", "off")
    db_dir = tmp_path / "cli_props_db"
    store = _open(db_dir)
    fragment.merge_fragment(
        {
            "owner": OWNER,
            "nodes": [
                {"id": "concept:alpha", "type": "concept", "title": "Alpha", "domain": "vinc/design",
                 "one_liner": "First", "valid_from": "2026-03-01", "props": {"k": "v"}},
                {"id": "concept:beta", "type": "concept", "title": "Beta", "domain": "vinc/design/sub"},
            ],
            "edges": [],
        },
        store=store,
    )
    store.close()
    monkeypatch.setenv("MEMORY_DATA_DIR", str(db_dir))
    monkeypatch.setenv("VINC_TARGET", "local")
    monkeypatch.setattr("api.cli_tools.attached_bridge", lambda _args: None)

    out_json = io.StringIO()
    with redirect_stdout(out_json):
        code = cli.main(["--format", "json", "topic", "ls", "vinc/design", "--props", "--owner", OWNER])
    assert code == 0
    rows = json.loads(out_json.getvalue())["rows"]
    assert [list(r) for r in rows] == [PROPS_KEYS, PROPS_KEYS]
    assert rows[0]["props"] == {"k": "v"} and rows[0]["one_liner"] == "First"
    assert rows[0]["valid_from"] == "2026-03-01" and rows[1]["props"] == {}

    out_nd = io.StringIO()
    with redirect_stdout(out_nd):
        code = cli.main(["--format", "ndjson", "topic", "ls", "vinc/design", "--props", "--owner", OWNER])
    assert code == 0
    assert [json.loads(line)["props"] for line in out_nd.getvalue().splitlines()] == [{"k": "v"}, {}]

    out_human = io.StringIO()
    with redirect_stdout(out_human):
        code = cli.main(["--format", "human", "topic", "ls", "vinc/design", "--props", "--owner", OWNER])
    assert code == 0
    assert out_human.getvalue() == (
        "concept:alpha\tconcept\tAlpha\tvinc/design\n"
        "  one_liner: First\n"
        "  valid_from: 2026-03-01\n"
        "  props: {\"k\": \"v\"}\n"
        "concept:beta\tconcept\tBeta\tvinc/design/sub\n"
    )

    out_plain = io.StringIO()
    with redirect_stdout(out_plain):
        code = cli.main(["--format", "human", "topic", "ls", "vinc/design", "--owner", OWNER])
    assert code == 0
    assert out_plain.getvalue() == (
        "concept:alpha\tconcept\tAlpha\tvinc/design\n"
        "concept:beta\tconcept\tBeta\tvinc/design/sub\n"
    )

    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_API_URL", "https://api.test")
    seen = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return json.dumps({"kind": "topic_nodes", "executed": True, "topic": "vinc/design", "exact": False,
                               "rows": [], "total": 0, "offset": 0, "truncated": False,
                               "next_offset": None}).encode("utf-8")

    def fake_urlopen(request, **_kw):
        seen.append(request)
        return _Resp()

    monkeypatch.setattr(remote_client, "urlopen", fake_urlopen)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = cli.main(["--target", "account", "--space", TEAM, "--format", "json",
                         "topic", "ls", "vinc/design", "--props", "--limit", "5"])
    assert code == 0
    url = urlsplit(seen[0].full_url)
    assert url.path == "/v1/topics/nodes"
    assert parse_qs(url.query) == {"topic": ["vinc/design"], "props": ["true"], "limit": ["5"], "space": [TEAM]}


UNFILED = ["concept:loose-end", "concept:type.person", "decision:no-home", "record:type-created-person"]


def _add_unfiled(store):
    fragment.merge_fragment(
        {"owner": OWNER, "nodes": [
            {"id": "concept:loose-end", "type": "concept", "title": "Loose End"},
            {"id": "decision:no-home", "type": "decision", "title": "No Home", "domain": ""},
        ], "edges": []},
        store=store,
    )
    fragment.merge_fragment(
        {"owner": OTHER, "nodes": [{"id": "concept:foreign-loose", "type": "concept", "title": "Foreign Loose"}],
         "edges": []},
        store=store,
    )


def test_topic_nodes_unfiled_lists_exactly_the_none_row_of_domains(seeded_store):
    _add_unfiled(seeded_store)
    none_row = {r["domain"]: r for r in query.domains(owner=OWNER, store=seeded_store)["rows"]}["(none)"]
    out = query.topic_nodes(None, unfiled=True, owner=OWNER, store=seeded_store)
    assert out["executed"] is True and out["unfiled"] is True and out["topic"] == ""
    assert sorted(r["id"] for r in out["rows"]) == UNFILED
    assert out["total"] == none_row["total"] == len(UNFILED)
    assert [r["id"] for r in query.topic_nodes(None, unfiled=True, kind="decision", owner=OWNER,
                                               store=seeded_store)["rows"]] == ["decision:no-home"]
    both = query.topic_nodes("vinc/design", unfiled=True, owner=OWNER, store=seeded_store)
    assert both["executed"] is False and both["error"].startswith("invalid_topic")
    assert "unfiled" not in query.topic_nodes("vinc/design", owner=OWNER, store=seeded_store)


def test_mcp_sidecar_rest_and_cli_accept_unfiled(seeded_store):
    _add_unfiled(seeded_store)
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_topic_nodes")
    assert spec["inputSchema"]["properties"]["unfiled"]["type"] == "boolean"
    assert "unfiled:true" in spec["reference"]
    from vinc_mcp import tool_reference
    assert "unfiled" in json.dumps(json.loads(tool_reference.serialized()))
    bridge = _StoreBridge(seeded_store)
    for bad in ({"unfiled": False}, {"unfiled": "yes"}, {"topic": "vinc/design", "unfiled": True}):
        with pytest.raises(tools.InvalidArgument):
            toolcall.call("vinc_topic_nodes", bad, bridge)
    assert bridge.calls == []
    out = toolcall.call("vinc_topic_nodes", {"unfiled": True}, bridge)
    assert sorted(r["id"] for r in out["rows"]) == UNFILED
    assert bridge.calls[-1][2].get("unfiled") == "true" and "topic" not in bridge.calls[-1][2]

    app = VincApp(store=seeded_store)
    code, obj = routes.dispatch(app, "GET", "/topic-nodes", {"unfiled": "true", "owner": OWNER})
    assert code == 200 and obj["total"] == len(UNFILED)
    code, obj = routes.dispatch(app, "GET", "/topic-nodes", {"unfiled": "true", "topic": "vinc/ai", "owner": OWNER})
    assert code == 400
    route = next(r for r in rest_routes.READ_ROUTES if r.tool == "vinc_topic_nodes")
    assert "unfiled" in route.query

    parser = cli.build_parser()
    assert tool_request(parser.parse_args(["topic", "ls", "--unfiled", "--owner", OWNER])) == (
        "vinc_topic_nodes", {"owner": OWNER, "unfiled": True}, None)
    assert "unfiled" not in tool_request(parser.parse_args(["topic", "ls", "vinc/design", "--owner", OWNER]))[1]


@pytest.mark.parametrize("namespaced", [False, True], ids=["plain", "namespaced"])
def test_topic_nodes_pages_in_the_query(namespaced, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if namespaced else "off")
    store = _open(tmp_path / "db")
    try:
        nodes = [{"id": f"concept:big-{i:02d}", "type": "concept", "title": f"Big {i % 7}",
                  "domain": "vinc/big"} for i in range(17)]
        nodes += [{"id": f"record:big-{i:02d}", "type": "record", "title": f"Rec {i:02d}",
                   "domain": "vinc/big/sub"} for i in range(8)]
        fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": []}, store=store)
        seen_rows: list[int] = []
        plans: list[str] = []
        real = graph_read.execute

        def counting(plan, cfg=None, store=None):
            res = real(plan, cfg, store=store)
            if plan.kind == "topic_nodes":
                plans.append(plan.cypher)
                seen_rows.append(len(res.get("rows", [])))
            return res

        monkeypatch.setattr(graph_read, "execute", counting)
        pages = [query.topic_nodes("vinc/big", owner=OWNER, limit=10, offset=o, store=store) for o in (0, 10, 20)]
        assert all(p["executed"] and p["total"] == 25 for p in pages)
        assert [p["next_offset"] for p in pages] == [10, 20, None]
        ids = [r["id"] for p in pages for r in p["rows"]]
        assert sorted(ids) == sorted(n["id"] for n in nodes)
        assert len(ids) == len(set(ids))
        flat = [r for p in pages for r in p["rows"]]
        assert flat == sorted(flat, key=lambda r: (r["kind"], r["title"], r["id"]))
        assert all(n <= 10 for n in seen_rows)
        assert sum(seen_rows) == 25
        assert all("ORDER BY title, id" in c and "LIMIT" in c for c in plans)
    finally:
        store.close()
