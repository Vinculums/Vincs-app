# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import preference as pref   # noqa: E402
from api import query as q           # noqa: E402
from api import fragment as frag     # noqa: E402

A, B = "user:a", "user:b"


class CapturingStore:
    def __init__(self, responder=None, owner_id=A):
        self.calls: list[tuple[str, dict]] = []
        self.responder = responder
        self.owner_id = owner_id

    def run(self, cypher, params=None):
        self.calls.append((cypher, dict(params or {})))
        if self.responder is not None:
            r = self.responder(cypher, params or {})
            if r is not None:
                return r
        low = cypher.lower()
        if "count(" in low:
            return [{"c": 1}]
        if "return" in low and ("rev as rev" in low or "as rev" in low):
            row = {"rev": 0, "title": "x", "domain": "", "tags": [], "props": "",
                   "date": "", "summary": "", "owner_id": self.owner_id,
                   "val": None, "owner": self.owner_id}
            return [row]
        return []

    def cyphers(self) -> str:
        return "\n".join(c for c, _ in self.calls)


def test_pref_plans_scope_owner_when_given():
    for plan in (pref.pin_plan("episode:x", owner=A),
                 pref.tag_plan("episode:x", ["t"], owner=A),
                 pref.touch_plan("episode:x", owner=A)):
        assert "e.owner_id = $owner" in plan.cypher, plan.cypher
        assert plan.params.get("owner") == A


def test_pref_plans_unscoped_when_owner_none():
    for plan in (pref.pin_plan("episode:x"),
                 pref.tag_plan("episode:x", ["t"]),
                 pref.touch_plan("episode:x")):
        assert "owner_id" not in plan.cypher
        assert "owner" not in plan.params


def test_delete_scopes_owner_in_every_statement():
    s = CapturingStore()
    q.delete_node("concept:x", owner=A, store=s)
    body = s.cyphers()
    assert body.count("n.owner_id = $owner") >= 2
    assert "DETACH DELETE" in body
    for _, p in s.calls:
        if "owner" in [k for k in p]:
            assert p["owner"] == A


def test_delete_unscoped_when_owner_none():
    s = CapturingStore()
    q.delete_node("concept:x", store=s)
    assert "owner_id = $owner" not in s.cyphers()


def test_delete_scopes_bridge_by_owner():
    s = CapturingStore()
    out = q.delete_node("bridge:x", owner=A, store=s)
    assert out["found"] is True
    assert all("owner_id = $owner" in c for c in s.cyphers() if "DETACH DELETE" in c)
    assert any(p.get("owner") == A for _, p in s.calls)


def test_delete_refuses_label_without_owner_column(monkeypatch):
    monkeypatch.setitem(q._SEED_TABLES, "widget", ("Widget", "widget_id"))
    s = CapturingStore()
    out = q.delete_node("widget:x", owner=A, store=s)
    assert out["found"] is False
    assert "refused" in (out.get("note") or "")
    assert "DETACH DELETE" not in s.cyphers()


def test_merge_exists_gate_scopes_owner():
    s = CapturingStore()
    q.merge_nodes("concept:keep", "concept:drop", owner=A, store=s)
    first = s.calls[0][0]
    assert "c.owner_id = $owner" in first, first
    assert s.calls[0][1].get("owner") == A


def test_merge_aborts_when_node_not_owned():
    def responder(cypher, params):
        if "count(" in cypher.lower():
            return [{"c": 0}]
        return None
    s = CapturingStore(responder=responder)
    out = q.merge_nodes("concept:keep", "concept:drop", owner=A, store=s)
    assert out.get("found") is False
    assert "DETACH DELETE" not in s.cyphers()


def test_ingest_refuses_cross_tenant_node_takeover():
    def responder(cypher, params):
        if "as rev" in cypher.lower() and "concept" in cypher.lower():
            return [{"rev": 0, "title": "b-owned", "domain": "", "tags": [],
                     "props": "", "owner_id": B}]
        return None
    s = CapturingStore(responder=responder, owner_id=B)
    out = frag.merge_fragment(
        {"owner": A, "nodes": [{"id": "concept:x", "type": "concept", "title": "hijack"}],
         "edges": []}, store=s)
    assert "MERGE (n:Concept" not in s.cyphers()
    assert any("another tenant" in w for w in out.get("warnings", []))


def test_ingest_refuses_to_claim_an_ownerless_node():
    for empty in ("", None):
        def responder(cypher, params, empty=empty):
            if "as rev" in cypher.lower() and "bridge" in cypher.lower():
                return [{"rev": 0, "title": "legacy", "status": "", "source_domain": "",
                         "target_domain": "", "props": "", "owner_id": empty}]
            return None
        s = CapturingStore(responder=responder, owner_id=empty)
        out = frag.merge_fragment(
            {"owner": A, "nodes": [{"id": "bridge:legacy", "type": "bridge", "title": "claimed"}],
             "edges": []}, store=s)
        assert "MERGE (n:Bridge" not in s.cyphers(), empty
        assert out["id_conflicts"] == ["bridge:legacy"], empty
        assert any("has no owner" in w for w in out["warnings"]), out["warnings"]


def test_ingest_stamps_own_new_node():
    def responder(cypher, params):
        if "as rev" in cypher.lower():
            return []
        return None
    s = CapturingStore(responder=responder)
    frag.merge_fragment(
        {"owner": A, "nodes": [{"id": "concept:new", "type": "concept", "title": "mine"}],
         "edges": []}, store=s)
    body = s.cyphers()
    assert "MERGE (n:Concept" in body
    assert any(p.get("owner_id") == A for _, p in s.calls)


def test_ingest_edge_scopes_endpoints_under_forced_owner():
    def responder(cypher, params):
        if "as rev" in cypher.lower():
            return []
        return None
    s = CapturingStore(responder=responder)
    frag.merge_fragment({
        "owner": A,
        "nodes": [{"id": "concept:s", "type": "concept"},
                  {"id": "concept:d", "type": "concept"}],
        "edges": [{"from": "concept:s", "to": "concept:d", "type": "relates_to"}],
    }, store=s)
    edge_cyphers = [c for c, _ in s.calls if "RELATED_TO" in c or "relates" in c.lower()]
    joined = "\n".join(edge_cyphers)
    assert "a.owner_id = $owner" in joined and "b.owner_id = $owner" in joined, joined


def test_rename_domain_requires_owner():
    s = CapturingStore()
    out = q.rename_domain(owner="", old="physics", new="x", store=s)
    assert out["executed"] is False
    assert "owner" in (out.get("error") or "")
    assert not s.calls, "거부됐는데 쿼리가 나갔다"


def test_cross_tenant_collision_is_reported_as_a_field_not_just_prose():
    def responder(cypher, params):
        if "as rev" in cypher.lower() and "concept" in cypher.lower():
            return [{"rev": 0, "title": "b-owned", "domain": "", "tags": [],
                     "props": "", "owner_id": B}]
        return None
    s = CapturingStore(responder=responder, owner_id=B)
    out = frag.merge_fragment(
        {"owner": A, "nodes": [{"id": "concept:x", "type": "concept", "title": "mine"}],
         "edges": []}, store=s)

    assert out["id_conflicts"] == ["concept:x"]
    assert out["merged"]["nodes"] == {"created": 0, "matched": 0}
    assert out["partial"] is True
    msg = " ".join(out["warnings"])
    assert "every retry" in msg and "different id" in msg


def test_no_conflict_field_when_nothing_collided():
    def responder(cypher, params):
        if "as rev" in cypher.lower():
            return []
        return None
    s = CapturingStore(responder=responder, owner_id=A)
    out = frag.merge_fragment(
        {"owner": A, "nodes": [{"id": "concept:fresh", "type": "concept", "title": "t"}],
         "edges": []}, store=s)
    assert "id_conflicts" not in out
