# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api.auth import SessionAuth  # noqa: E402
from api import fragment, node_mirror, query, type_cache, write_required  # noqa: E402
from api.server import VincApp  # noqa: E402
from store import node_mirror_state, pkns, validity  # noqa: E402
from tests.core.test_space_shape_write import app_for, env, store  # noqa: E402, F401
from tests.core.test_type_contract import RATIFY, about, decision, inherits, policy, tconcept  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402
from vinc_rag import retrieval  # noqa: E402

OWNER = "user:vin-1794"


class _DirectBridge:
    def __init__(self, app):
        self.app = app
        self.owner = OWNER

    def request(self, method, path, params=None, body=None, **_kw):
        if method == "POST" and path == "/ingest/fragment":
            _status, res = VincApp.write_ingest(self.app, dict(body or {}))
            return res
        if method == "POST" and path == "/ingest/rows":
            _status, res = VincApp.write_ingest_rows(self.app, dict(body or {}))
            return res
        if method == "GET" and path == "/search":
            _status, res = VincApp.read_search(self.app, {k: v for k, v in (params or {}).items() if v is not None})
            return res
        raise AssertionError(f"unexpected bridge call: {method} {path}")


class _ParityServer:
    def __init__(self, app):
        self.bridge = _DirectBridge(app)

        def verify(key, space=None):
            if key != "vinc_sk_good":
                return None
            return {"owner": OWNER, "scope": "full", "plan": "free"}

        self.server = make_server(MCPHTTPApp(self.bridge, verify_key=verify), "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def post(self, path, body):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer vinc_sk_good"},
            method="POST",
        )
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as exc:
            resp = exc
        with resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def mcp_call(self, name, arguments):
        status, body = self.post("/mcp", {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        assert status == 200, body
        text = body["result"]["content"][0]["text"]
        return json.loads(text)


def _entity_row(store, eid):
    rows = store.run(
        "MATCH (e:Entity) WHERE e.owner_id = $o AND e.entity_id = $id "
        f"RETURN e.type AS type, e.types AS types, {validity.expr('e', 'from')} AS valid_from",
        {"o": OWNER, "id": pkns.key(OWNER, eid)},
    ) or []
    return rows[0] if rows else None


def test_expand_fills_valid_from_and_explicit_entity_type_without_guessing(store, monkeypatch):
    monkeypatch.delenv(write_required.STRICT_ENV, raising=False)
    app = app_for(store)
    status, res = VincApp.write_ingest(app, {
        "owner": OWNER,
        "nodes": [
            {"id": "person:ada", "type": "entity", "entity_type": "person", "title": "Ada", "domain": "team"},
            {"id": "service:mystery", "type": "entity", "title": "Service Mystery", "domain": "team"},
            {"id": "concept:plain", "type": "concept", "title": "Plain Concept", "domain": "team"},
        ],
        "edges": [],
    })
    assert status == 200, res
    assert res["executed"] is True
    ada = _entity_row(store, "person:ada")
    assert ada is not None
    assert ada["types"] == ["person"]
    assert ada["valid_from"]
    mystery = _entity_row(store, "service:mystery")
    assert mystery is not None
    assert mystery["types"] == []
    assert mystery["valid_from"]
    advisories = res.get("advisories") or []
    assert any(
        a.get("code") == write_required.TYPES_CODE
        and a.get("node_id") == "service:mystery"
        and a.get("will_refuse") is True
        for a in advisories
    ), advisories
    filled = res.get("filled") or []
    assert any(f.get("node_id") == "concept:plain" and f.get("from") == "write_date" for f in filled), filled


def test_expand_marks_underivable_claim_valid_from_will_refuse(store, monkeypatch):
    monkeypatch.delenv(write_required.STRICT_ENV, raising=False)
    app = app_for(store)
    status, res = VincApp.write_ingest(app, {
        "owner": OWNER,
        "nodes": [
            {
                "id": "record:claim-1",
                "type": "record",
                "title": "Latency claim",
                "domain": "perf",
                "props": {
                    "entity": "vinc-client",
                    "predicate": "release",
                    "scope": {"channel": "public"},
                    "value": "0.1.0",
                    "value_type": "version",
                },
            },
        ],
        "edges": [],
    })
    assert status == 200, res
    assert res["executed"] is True
    advisories = res.get("advisories") or []
    assert any(
        a.get("code") == write_required.CLAIM_CODE
        and a.get("node_id") == "record:claim-1"
        and a.get("will_refuse") is True
        for a in advisories
    ), advisories


def test_strict_flag_refuses_missing_types_and_valid_from_equally_on_rest_and_mcp(store, monkeypatch):
    monkeypatch.setenv(write_required.STRICT_ENV, "1")
    app = app_for(store)
    srv = _ParityServer(app)
    try:
        missing_types = {
            "nodes": [{"id": "item:bare", "type": "entity", "title": "Bare Item", "domain": "ops"}],
            "edges": [],
        }
        r_status, r_body = srv.post("/v1/fragments", missing_types)
        m_body = srv.mcp_call("vinc_ingest", missing_types)
        assert r_status == 422, r_body
        assert r_body["error"]["code"] == write_required.CODE
        assert r_body["error"]["message"] == write_required.MESSAGE
        assert m_body["executed"] is False
        assert m_body["status"] == 422
        assert m_body["error"] == write_required.CODE
        assert m_body["message"] == write_required.MESSAGE
        assert r_body["error"]["details"]["missing"] == m_body["missing"]
        assert _entity_row(store, "item:bare") is None

        missing_claim_vf = {
            "nodes": [{
                "id": "record:claim-strict",
                "type": "record",
                "title": "Strict claim",
                "domain": "perf",
                "props": {
                    "entity": "vinc-client",
                    "predicate": "release",
                    "scope": {"channel": "public"},
                    "value": "0.1.0",
                    "value_type": "version",
                },
            }],
            "edges": [],
        }
        r_status2, r_body2 = srv.post("/v1/fragments", missing_claim_vf)
        m_body2 = srv.mcp_call("vinc_ingest", missing_claim_vf)
        assert r_status2 == 422, r_body2
        assert r_body2["error"]["code"] == write_required.CODE
        assert r_body2["error"]["message"] == write_required.MESSAGE
        assert m_body2["executed"] is False
        assert m_body2["status"] == 422
        assert m_body2["error"] == write_required.CODE
        assert m_body2["message"] == write_required.MESSAGE
        assert r_body2["error"]["details"]["missing"] == m_body2["missing"]
    finally:
        srv.close()


def test_expand_is_the_same_on_rest_and_mcp(store, monkeypatch):
    monkeypatch.delenv(write_required.STRICT_ENV, raising=False)
    srv = _ParityServer(app_for(store))
    try:
        answers = {}
        for via, nid in (("rest", "rest"), ("mcp", "mcp")):
            body = {"nodes": [
                {"id": f"person:typed-{nid}", "type": "entity", "entity_type": "person", "title": f"Typed {nid}",
                 "domain": "team"},
                {"id": f"gadget:untyped-{nid}", "type": "entity", "title": f"Untyped {nid}", "domain": "team"},
            ], "edges": []}
            if via == "rest":
                status, got = srv.post("/v1/fragments", body)
                assert status == 200, got
            else:
                got = srv.mcp_call("vinc_ingest", body)
            assert got["executed"] is True, got
            typed = _entity_row(store, f"person:typed-{nid}")
            assert typed["types"] == ["person"] and typed["valid_from"]
            untyped = _entity_row(store, f"gadget:untyped-{nid}")
            assert untyped["types"] == [] and untyped["valid_from"]
            answers[via] = sorted((a["code"], a["node_id"].rsplit("-", 1)[0], a.get("will_refuse"))
                                  for a in got.get("advisories") or [] if a.get("code") == write_required.TYPES_CODE)
        assert answers["rest"] == answers["mcp"] == [(write_required.TYPES_CODE, "gadget:untyped", True)]
    finally:
        srv.close()


def test_strict_flag_refuses_rows_equally_on_rest_and_mcp(store, monkeypatch):
    monkeypatch.setenv(write_required.STRICT_ENV, "1")
    srv = _ParityServer(app_for(store))
    try:
        body = {"format": "csv", "text": "k\nbolt\n",
                "map": {"id": "entity:{k}", "title": "{k}", "topic": "parts", "type": "entity"}}
        r_status, r_body = srv.post("/v1/records/rows", body)
        m_body = srv.mcp_call("vinc_ingest_rows", body)
        assert r_status == 422, r_body
        assert r_body["error"]["code"] == write_required.CODE
        assert r_body["error"]["message"] == write_required.MESSAGE
        assert (m_body["executed"], m_body["status"], m_body["error"], m_body["message"]) == (
            False, 422, write_required.CODE, write_required.MESSAGE)
        assert r_body["error"]["details"]["missing"] == m_body["missing"]
    finally:
        srv.close()


def test_lexical_isolation_keeps_entity_types_out_of_search_and_mirror_but_in_filters(store, monkeypatch):
    monkeypatch.setenv(write_required.STRICT_ENV, "1")
    app = app_for(store)
    tb = type_cache.tc.type_id("zyxbase")
    ts = type_cache.tc.type_id("zyxsub")
    status, res = VincApp.write_ingest(app, {
        "owner": OWNER,
        "nodes": [
            {**policy(), "valid_from": "2026-01-01"},
            {**tconcept("zyxbase"), "valid_from": "2026-01-01"},
            {**tconcept("zyxsub"), "valid_from": "2026-01-01"},
        ],
        "edges": [
            inherits("zyxsub", "zyxbase"),
        ],
    })
    assert status == 200, res
    for nid, target in (("decision:type-zyxbase", tb),
                        ("decision:type-zyxsub", ts)):
        rat = fragment.merge_fragment(
            {"owner": OWNER,
             "nodes": [decision(nid, **{**RATIFY, "valid_from": "2026-01-01"})],
             "edges": [about(nid, target)]},
            store=store, authored=True, ratify_origin="local_owner",
        )
        assert rat["executed"] is True, rat
    status2, res2 = VincApp.write_ingest(app, {
        "owner": OWNER,
        "nodes": [
            {"id": "item:alpha", "type": "zyxsub", "types": ["zyxsub"], "title": "Alpha Widget",
             "domain": "catalog", "valid_from": "2026-01-01"},
            {"id": "decision:zyx-rule", "type": "decision", "title": "Zyx rule", "domain": "catalog",
             "valid_from": "2026-01-01",
             "props": {"statement": "Zyx rule", "decided_by": "owner", "source": "test", "valid_from": "2026-01-01"}},
        ],
        "edges": [
            {"from": "decision:zyx-rule", "to": tb, "type": "about"},
        ],
    })
    assert status2 == 200 and res2["executed"] is True, res2
    type_cache.CACHE.clear()

    type_hits = retrieval._node_fallback_search(store, "zyxsub", owner=OWNER)
    assert not any(h["id"] == "item:alpha" for h in type_hits), type_hits

    title_hits = retrieval._node_fallback_search(store, "Alpha Widget", owner=OWNER)
    alpha_hit = next((h for h in title_hits if h["id"] == "item:alpha"), None)
    assert alpha_hit is not None, title_hits
    assert "zyxsub" not in str(alpha_hit.get("one_liner") or "")

    assert "types" not in " ".join(node_mirror.TOKEN_COLS["Entity"]).lower()
    entity_spec = next(s for s in node_mirror.SPEC if s[0] == "Entity")
    assert entity_spec[3] == "props"
    mt = node_mirror_state.mirror_text("Alpha Widget", node_mirror_state.extra_text("entity", "{}"), "entity")
    assert "zyxsub" not in mt.lower()

    search_res = query.search("Alpha Widget", owner=OWNER, store=store, entity_type="zyxsub")
    assert any(h.get("id") == "item:alpha" for h in (search_res.get("node_hits") or [])), search_res

    inf_res = query.search("Alpha Widget", owner=OWNER, store=store, entity_type="zyxbase", infer=True)
    assert any(h.get("id") == "item:alpha" for h in (inf_res.get("node_hits") or [])), inf_res

    brief_res = query.brief("item:alpha", owner=OWNER, store=store, as_of="2026-06-01")
    force = brief_res.get("decisions_in_force") or {}
    assert any(d.get("id") == "decision:zyx-rule" for d in (force.get("decisions") or [])), brief_res

    reader_app = VincApp(store=store, auth=SessionAuth("test"))
    reader_app._query_embedding = lambda _text: (None, "no encoder")
    srv = _ParityServer(reader_app)
    try:
        for query_text, extra, expect in (("zyxsub", {}, False),
                                          ("Alpha Widget", {"entity_type": "zyxsub"}, True)):
            r_status, r_body = srv.post("/v1/search", {"query": query_text, "raw": True, **extra})
            m_body = srv.mcp_call("vinc_search", {"query": query_text, **extra})
            assert r_status == 200, r_body
            for body in (r_body, m_body):
                ids = {h.get("id") for h in (body.get("node_hits") or [])}
                assert ("item:alpha" in ids) is expect, body
    finally:
        srv.close()
        reader_app.close()


def _when(store, label, pk, nid):
    rows = store.run(
        f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.{pk} = $id "
        f"RETURN {validity.expr('n', 'from', blank=True)} AS vf",
        {"o": OWNER, "id": pkns.key(OWNER, nid)},
    ) or []
    if not rows:
        return None
    return rows[0]["vf"] or ""


def _claim_props():
    return {"entity": "vinc-client", "predicate": "release", "scope": {"channel": "public"},
            "value": "0.1.0", "value_type": "version"}


def test_expand_leaves_claim_end_only_and_blank_decisions_undated(store, monkeypatch):
    monkeypatch.delenv(write_required.STRICT_ENV, raising=False)
    monkeypatch.setattr("store.querybase._today", lambda: "2026-03-04")
    app = app_for(store)
    claim = _claim_props()
    cases = [
        ("decision:claim-open", "", write_required.CLAIM_CODE, {
            "id": "decision:claim-open", "type": "decision", "title": "Open claim", "domain": "perf",
            "props": dict(claim), write_required.STAMP: True}),
        ("decision:claim-dated", "2024-05-01", None, {
            "id": "decision:claim-dated", "type": "decision", "title": "Dated claim", "domain": "perf",
            "props": {**claim, "valid_from": "2024-05-01"}}),
        ("decision:plain", "2026-03-04", None, {
            "id": "decision:plain", "type": "decision", "title": "Plain", "domain": "perf",
            "props": {"note": "why"}}),
        ("decision:ended", "", write_required.VALID_FROM_CODE, {
            "id": "decision:ended", "type": "decision", "title": "Ended", "domain": "perf",
            "props": {"valid_until": "2026-01-01", "note": "x"}}),
        ("decision:blank", "", write_required.VALID_FROM_CODE, {
            "id": "decision:blank", "type": "decision", "title": "Blank", "domain": "perf",
            "props": {"valid_from": "", "note": "x"}}),
    ]
    for nid, vf, code, node in cases:
        status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [node], "edges": []})
        assert status == 200 and res["executed"] is True, (nid, res)
        assert _when(store, "Decision", "decision_id", nid) == vf, (nid, res)
        advisories = res.get("advisories") or []
        if code:
            assert any(a.get("code") == code and a.get("node_id") == nid and a.get("will_refuse") is True
                       for a in advisories), (nid, advisories)
        else:
            assert not any(a.get("node_id") == nid and a.get("will_refuse") for a in advisories), (nid, advisories)


def test_expand_respects_time_basis_profiles_and_doc_prefixes(store, monkeypatch):
    monkeypatch.delenv(write_required.STRICT_ENV, raising=False)
    monkeypatch.setattr("store.querybase._today", lambda: "2026-03-04")
    from api import space_policy
    space_policy._CACHE.clear()
    app = app_for(store)
    status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [{
        "id": "concept:profile-research", "type": "concept", "title": "Research profile",
        "domain": "governance/profiles", "valid_from": "2026-01-01",
        "props": {"source": "fixture", "applies_to": "research",
                  "time_basis": "the day the measurement was taken"},
    }], "edges": []})
    assert status == 200 and res["executed"] is True, res
    space_policy._CACHE.clear()
    status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [
        {"id": "decision:measured", "type": "decision", "title": "Measured", "domain": "research/eval",
         "props": {"decided_by": "owner", "source": "lab", "why": "because"}},
        {"id": "decision:elsewhere", "type": "decision", "title": "Elsewhere", "domain": "engineering/api",
         "props": {"note": "why"}},
        {"id": "record:measured", "type": "record", "title": "Measured record", "domain": "research/eval",
         "props": {"source": "x"}},
        {"id": "record:plain", "type": "record", "title": "Plain record", "domain": "engineering/api",
         "props": {"source": "x"}},
        {"id": "concept:doc.readme", "type": "concept", "title": "Readme", "domain": "docs"},
        {"id": "doc:readme", "type": "doc", "title": "Doc entity", "domain": "docs"},
        {"id": "concept:plain", "type": "concept", "title": "Plain concept", "domain": "docs"},
    ], "edges": []})
    assert status == 200 and res["executed"] is True, res
    assert _when(store, "Decision", "decision_id", "decision:measured") == ""
    assert _when(store, "Decision", "decision_id", "decision:elsewhere") == "2026-03-04"
    assert _when(store, "Record", "record_id", "record:measured") == ""
    assert _when(store, "Record", "record_id", "record:plain") == "2026-03-04"
    assert _when(store, "Concept", "concept_id", "concept:doc.readme") == ""
    assert _when(store, "Concept", "concept_id", "concept:plain") == "2026-03-04"
    rows = store.run(
        "MATCH (e:Entity) WHERE e.owner_id = $o AND e.entity_id = $id "
        f"RETURN e.types AS types, {validity.expr('e', 'from', blank=True)} AS vf",
        {"o": OWNER, "id": pkns.key(OWNER, "doc:readme")},
    ) or []
    assert rows and rows[0]["types"] == ["doc"] and (rows[0]["vf"] or "") == "", (rows, res)
    advisories = res.get("advisories") or []
    assert any(a.get("code") == write_required.VALID_FROM_CODE and a.get("node_id") == "decision:measured"
               and a.get("will_refuse") is True for a in advisories), advisories
    assert any(a.get("code") == write_required.VALID_FROM_CODE and a.get("node_id") == "record:measured"
               and a.get("will_refuse") is True for a in advisories), advisories
    spared = {"concept:doc.readme", "doc:readme", "concept:plain", "decision:elsewhere", "record:plain"}
    assert not any(a.get("node_id") in spared and a.get("will_refuse") for a in advisories), advisories


def test_strict_refuses_underivable_decisions_on_rest_and_mcp(store, monkeypatch):
    monkeypatch.setenv(write_required.STRICT_ENV, "1")
    monkeypatch.setattr("store.querybase._today", lambda: "2026-03-04")
    from api import space_policy
    space_policy._CACHE.clear()
    app = app_for(store)
    status, res = VincApp.write_ingest(app, {"owner": OWNER, "nodes": [{
        "id": "concept:profile-research", "type": "concept", "title": "Research profile",
        "domain": "governance/profiles", "valid_from": "2026-01-01",
        "props": {"source": "fixture", "applies_to": "research",
                  "time_basis": "the day the measurement was taken"},
    }], "edges": []})
    assert status == 200 and res["executed"] is True, res
    space_policy._CACHE.clear()
    srv = _ParityServer(app)
    try:
        cases = [
            ("decision:claim-strict", {
                "nodes": [{"id": "decision:claim-strict", "type": "decision", "title": "Claim",
                          "domain": "perf", "props": _claim_props()}], "edges": []}),
            ("decision:measured-strict", {
                "nodes": [{"id": "decision:measured-strict", "type": "decision", "title": "Measured",
                          "domain": "research/eval",
                          "props": {"decided_by": "owner", "source": "lab", "why": "because"}}],
                "edges": []}),
            ("decision:ended-strict", {
                "nodes": [{"id": "decision:ended-strict", "type": "decision", "title": "Ended",
                          "domain": "perf", "props": {"valid_until": "2026-01-01"}}], "edges": []}),
        ]
        for nid, body in cases:
            r_status, r_body = srv.post("/v1/fragments", body)
            m_body = srv.mcp_call("vinc_ingest", body)
            assert r_status == 422, (nid, r_body)
            assert r_body["error"]["code"] == write_required.CODE
            assert r_body["error"]["message"] == write_required.MESSAGE
            assert (m_body["executed"], m_body["status"], m_body["error"], m_body["message"]) == (
                False, 422, write_required.CODE, write_required.MESSAGE)
            assert r_body["error"]["details"]["missing"] == m_body["missing"]
            assert _when(store, "Decision", "decision_id", nid) is None, nid
        ok = {"nodes": [
            {"id": "decision:plain-strict", "type": "decision", "title": "Plain", "domain": "perf",
             "props": {"note": "why"}},
            {"id": "concept:doc.guide", "type": "concept", "title": "Guide", "domain": "docs"},
            {"id": "doc:guide", "type": "doc", "title": "Guide entity", "domain": "docs"},
        ], "edges": []}
        r_status, r_body = srv.post("/v1/fragments", ok)
        m_body = srv.mcp_call("vinc_ingest", ok)
        assert r_status == 200 and r_body["executed"] is True, r_body
        assert m_body["executed"] is True, m_body
        assert _when(store, "Decision", "decision_id", "decision:plain-strict") == "2026-03-04"
        assert _when(store, "Concept", "concept_id", "concept:doc.guide") == ""
        rows = store.run(
            "MATCH (e:Entity) WHERE e.owner_id = $o AND e.entity_id = $id "
            f"RETURN e.types AS types, {validity.expr('e', 'from', blank=True)} AS vf",
            {"o": OWNER, "id": pkns.key(OWNER, "doc:guide")},
        ) or []
        assert rows and rows[0]["types"] == ["doc"] and (rows[0]["vf"] or "") == "", (rows, r_body)

        for nid, bad_node, bad_field in (
            ("doc:no-types", {"id": "doc:no-types", "type": "entity", "title": "Doc entity", "domain": "ops"}, "types"),
            ("ent:cap", {"id": "ent:cap", "type": "entity", "entity_type": "Concept",
                         "title": "Cap", "domain": "ops"}, "types"),
        ):
            r_bad_status, r_bad = srv.post("/v1/fragments", {"nodes": [bad_node], "edges": []})
            m_bad = srv.mcp_call("vinc_ingest", {"nodes": [bad_node], "edges": []})
            assert r_bad_status == 422, (nid, r_bad)
            assert r_bad["error"]["code"] == write_required.CODE
            assert r_bad["error"]["details"]["missing"] == [{"node_id": nid, "field": bad_field}]
            assert (m_bad["executed"], m_bad["status"], m_bad["error"], m_bad["missing"]) == (
                False, 422, write_required.CODE, [{"node_id": nid, "field": bad_field}])
    finally:
        srv.close()
