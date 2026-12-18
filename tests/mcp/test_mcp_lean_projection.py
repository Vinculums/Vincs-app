import copy
import json

from store import read_projection as rp
from vinc_mcp import rest_routes, tools


SEED = "concept:seed"
INTERVAL = ("valid_from", "valid_until")


def _node(nid, **over):
    n = {"id": nid, "label": f"Title {nid}", "domain": "vinc/x", "kind": "concept", "degree": 3,
         "props": {"note": "body " * 20}, "tags": ["t"], "ts": "2026-11-18T00:00:00Z",
         "content_ts": "", "one_liner": "line", "rev": 4, "updated_at": "2026-11-18T00:00:00Z",
         "valid_from": "", "valid_until": "", "ppr": 0.01, "x": 0.1, "y": 0.2, "z": 0.3,
         "x2": 0.4, "y2": 0.5}
    n.update(over)
    return n


def _graph():
    return {"kind": "graph", "executed": True, "seed": SEED, "depth": 2, "found": True,
            "basis": "recorded",
            "nodes": [_node(SEED), _node("concept:a"), _node("decision:b", kind="decision")],
            "edges": [{"source": SEED, "target": "concept:a", "type": "RELATED_TO",
                       "cross_domain": False, "evidence": "seen"},
                      {"source": "concept:a", "target": "decision:b", "type": "DERIVES_FROM",
                       "cross_domain": True, "confidence": 0}]}


class _Bridge:
    owner = "user:u"

    def __init__(self, result):
        self.result = result
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, dict(params or {})))
        return copy.deepcopy(self.result)


def test_graph_summary_keeps_seed_whole_and_slims_the_rest():
    full = _graph()
    got = rp.graph_summary(copy.deepcopy(full))
    assert got["detail"] == "summary"
    assert got["nodes"][0] == full["nodes"][0]
    assert got["nodes"][1] == {"id": "concept:a", "label": "Title concept:a", "kind": "concept",
                               "domain": "vinc/x", "degree": 3, "rev": 4}
    assert got["edges"][0] == {"source": SEED, "target": "concept:a", "type": "RELATED_TO",
                               "evidence": "seen"}
    assert got["edges"][1]["confidence"] == 0 and got["edges"][1]["cross_domain"] is True
    assert len(json.dumps(got)) < len(json.dumps(full))


def test_graph_summary_is_idempotent_and_leaves_other_shapes_alone():
    once = rp.graph_summary(_graph())
    assert rp.graph_summary(once) is once
    miss = {"kind": "graph", "executed": True, "found": False}
    assert rp.graph_summary(miss) is miss
    assert rp.project("graph", "full", miss) is miss


def test_prize_ppr_recent_survives_the_summary():
    g = _graph()
    g["nodes"][1]["ppr_recent"] = 0.2
    assert rp.graph_summary(g)["nodes"][1]["ppr_recent"] == 0.2


def _interval_graph():
    g = _graph()
    g["nodes"] = [
        _node(SEED),
        _node("decision:closed", kind="decision",
              props={"valid_from": "2026-10-01", "valid_until": "2026-11-20", "statement": "x"}),
        _node("decision:open", kind="decision", props={"valid_from": "2026-11-01"}),
        _node("decision:plain", kind="decision", props={"statement": "x"}),
        _node("record:old", kind="record", valid_from="2026-09-01", valid_until="2026-10-01"),
        _node("record:undated", kind="record"),
        _node("concept:retired", valid_until="2026-11-01"),
        _node("concept:plain"),
        _node("episode:e", kind="episode"),
    ]
    g["edges"] = []
    return g


def _neighbours(out):
    return {n["id"]: n for n in out["nodes"] if n["id"] != SEED}


def test_graph_summary_carries_the_interval_of_every_kind():
    got = _neighbours(rp.graph_summary(_interval_graph()))
    assert (got["decision:closed"]["valid_from"], got["decision:closed"]["valid_until"]) == (
        "2026-10-01", "2026-11-20")
    assert got["decision:open"]["valid_from"] == "2026-11-01"
    assert "valid_until" not in got["decision:open"]
    assert (got["record:old"]["valid_from"], got["record:old"]["valid_until"]) == (
        "2026-09-01", "2026-10-01")
    assert "valid_from" not in got["concept:retired"]
    assert got["concept:retired"]["valid_until"] == "2026-11-01"
    for nid in ("decision:plain", "record:undated", "concept:plain", "episode:e"):
        assert not {"valid_from", "valid_until"} & got[nid].keys()


def test_graph_summary_adds_the_interval_and_changes_no_existing_key():
    full = _interval_graph()
    got = rp.graph_summary(copy.deepcopy(full))
    for n in full["nodes"][1:]:
        old = {k: n[k] for k in rp.GRAPH_NODE_KEYS if k in n}
        new = _neighbours(got)[n["id"]]
        assert {k: v for k, v in new.items() if k not in INTERVAL} == old
        assert set(new) - set(old) <= set(INTERVAL)
    assert got["nodes"][0] == full["nodes"][0]


def test_a_decision_interval_comes_from_props_even_when_they_arrive_as_text():
    g = _interval_graph()
    g["nodes"][1]["props"] = json.dumps(g["nodes"][1]["props"])
    g["nodes"][2]["props"] = "not json"
    got = _neighbours(rp.graph_summary(g))
    assert got["decision:closed"]["valid_until"] == "2026-11-20"
    assert "valid_from" not in got["decision:open"]


def test_a_decision_column_is_not_read_and_a_record_prop_is_not_read():
    g = _interval_graph()
    g["nodes"][1] = _node("decision:closed", kind="decision", valid_until="2026-01-01", props={})
    g["nodes"][4] = _node("record:old", kind="record", props={"valid_until": "2026-01-01"})
    got = _neighbours(rp.graph_summary(g))
    assert "valid_until" not in got["decision:closed"] and "valid_until" not in got["record:old"]


def test_graph_summary_adds_no_bytes_to_nodes_without_an_interval():
    full = _graph()
    got = rp.graph_summary(copy.deepcopy(full))
    assert got["nodes"][1:] == [{k: n[k] for k in rp.GRAPH_NODE_KEYS if k in n}
                                for n in full["nodes"][1:]]


def test_vinc_graph_shows_the_closed_decision_through_either_sidecar():
    full = _interval_graph()
    bridge = _Bridge(full)
    out = tools.call("vinc_graph", {"seed_id": SEED, "depth": 1}, bridge)
    assert _neighbours(out)["decision:closed"]["valid_until"] == "2026-11-20"
    summary = rp.graph_summary(copy.deepcopy(full))
    assert tools.call("vinc_graph", {"seed_id": SEED, "depth": 1}, _Bridge(summary)) == out
    assert tools.call("vinc_graph", {"seed_id": SEED, "detail": "full"}, _Bridge(full))["nodes"] == full["nodes"]


def test_vinc_graph_defaults_to_summary_and_asks_the_sidecar_for_it():
    bridge = _Bridge(_graph())
    out = tools.call("vinc_graph", {"seed_id": SEED, "depth": 2}, bridge)
    assert bridge.calls[0][2]["detail"] == "summary"
    assert out["detail"] == "summary"
    assert "props" in out["nodes"][0] and "props" not in out["nodes"][1]


def test_vinc_graph_full_returns_the_sidecar_body_unchanged():
    bridge = _Bridge(_graph())
    out = tools.call("vinc_graph", {"seed_id": SEED, "detail": "full"}, bridge)
    assert "detail" not in bridge.calls[0][2]
    assert out["nodes"] == _graph()["nodes"] and "detail" not in out


def test_vinc_domains_summary_and_full():
    rows = {"kind": "domains", "executed": True,
            "rows": [{"domain": "vinc/x", "episodes": 1, "concepts": 2, "records": 0,
                      "decisions": 3, "total": 6}]}
    out = tools.call("vinc_domains", {}, _Bridge(rows))
    assert out["rows"] == [{"domain": "vinc/x", "total": 6}] and out["detail"] == "summary"
    bridge = _Bridge(rows)
    assert tools.call("vinc_domains", {"detail": "full"}, bridge) == rows
    assert bridge.calls[0][2]["detail"] is None


def test_sidecar_routes_stay_full_unless_asked():
    from api import server
    assert server._projected("graph", {"owner": "u"}, _graph()) == _graph()
    code, body = server._projected("graph", {"owner": "u", "detail": "summary"}, (200, _graph()))
    assert code == 200 and body["detail"] == "summary"


def test_detail_is_in_the_schema_and_the_v1_routes():
    spec = {t["name"]: t["inputSchema"]["properties"] for t in tools.TOOLS}
    for name in ("vinc_graph", "vinc_domains"):
        assert spec[name]["detail"]["enum"] == ["summary", "full"]
        assert spec[name]["detail"]["default"] == "summary"
    routes = [r for r in rest_routes.ROUTES if r.tool in ("vinc_graph", "vinc_domains")]
    assert routes and all("detail" in (r.query + r.body) for r in routes)


def test_graph_cache_shares_one_entry_across_details():
    from api.graph_cache import cache_key
    base = {"owner": "u", "domain": "vinc/x"}
    assert cache_key(base) == cache_key({**base, "detail": "summary"}) == cache_key({**base, "detail": "full"})
