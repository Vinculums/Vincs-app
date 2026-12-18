from __future__ import annotations

from api import space_policy, type_contract, type_vocab
from api.server import VincApp
from store import pkns
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401
from tests.core.test_type_contract import policy
from tests.core.test_type_contract import write as _write

TEAM = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"


def propose(st, name, kind):
    type_vocab._write(st, TEAM, [type_vocab.proposal_node(name, kind, status=type_vocab.STATUS_PROPOSED,
                                                          provenance="user", day="2026-12-05")], [])


def seeded(st, name, kind):
    _write(st, [policy(decisions_need_person_source=True)], owner=TEAM, admin=True)
    space_policy._CACHE.clear()
    propose(st, name, kind)


def app_for_team(st):
    return app_for(st)


def app_ratify(st, name, origin="app_session"):
    body = {"name": name, "why": "we use it", "decided_by": "owner",
            "owner": TEAM, "_host_admin": True}
    if origin is not None:
        body["_ratify_origin"] = origin
    return VincApp.write_type_ratify(app_for_team(st), body)


def concept(st, cid):
    rows = st.run("MATCH (c:Concept) WHERE c.concept_id = $id RETURN c.concept_id AS id",
                  {"id": pkns.key(TEAM, cid)}) or []
    return bool(rows)


def decision(st, did):
    rows = st.run("MATCH (d:Decision) WHERE d.decision_id = $id RETURN d.decision_id AS id",
                  {"id": pkns.key(TEAM, did)}) or []
    return bool(rows)


def status_of(st, name, kind):
    for row in type_vocab.list_types(st, TEAM):
        if row["name"] == name and row["kind"] == kind:
            return row["status"]
    return None


def test_an_app_session_ratifies_a_proposed_relation_in_a_team_space(store):
    seeded(store, "affected_by_advisory", "edge")
    status, res = app_ratify(store, "affected_by_advisory")
    assert status == 200 and res.get("executed") is not False and not res.get("partial"), res
    assert decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))
    assert status_of(store, "affected_by_advisory", "edge") == "authored"


def test_an_app_session_ratifies_a_proposed_type_in_a_team_space(store):
    seeded(store, "advisory", "node")
    status, res = app_ratify(store, "advisory")
    assert status == 200 and not res.get("partial"), res
    assert decision(store, type_vocab.decision_id("advisory", "node"))
    assert status_of(store, "advisory", "node") == "authored"


def test_an_api_key_origin_is_refused_and_leaves_no_concept(store):
    seeded(store, "affected_by_advisory", "edge")
    status, res = app_ratify(store, "affected_by_advisory", origin="account_key")
    assert res.get("executed") is False and res.get("error"), res
    assert not concept(store, type_contract.relation_id("affected_by_advisory"))
    assert not decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))
    assert status_of(store, "affected_by_advisory", "edge") == "proposed"


def arrive_edge(st, rel):
    _write(st, [{"id": "concept:pkg-a", "type": "concept", "title": "a", "props": {"source": "test"}},
                {"id": "concept:adv-b", "type": "concept", "title": "b", "props": {"source": "test"}}],
           [{"from": "concept:pkg-a", "to": "concept:adv-b", "type": rel}], owner=TEAM, admin=True)


def test_a_refused_decision_leaves_no_concept_and_says_executed_false(store):
    seeded(store, "affected_by_advisory", "edge")
    status, res = app_ratify(store, "affected_by_advisory", origin="missing")
    assert status == 200 and res["executed"] is False and res["error"] == "ratify_refused", res
    assert res["reasons"]
    assert not concept(store, type_contract.relation_id("affected_by_advisory"))
    assert status_of(store, "affected_by_advisory", "edge") == "proposed"


def test_a_retry_after_a_refusal_ratifies_whole(store):
    seeded(store, "affected_by_advisory", "edge")
    app_ratify(store, "affected_by_advisory", origin="account_key")
    status, res = app_ratify(store, "affected_by_advisory")
    assert res.get("executed") is not False and not res.get("partial"), res
    assert concept(store, type_contract.relation_id("affected_by_advisory"))
    assert decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))


def test_an_orphan_concept_left_by_the_old_path_is_completed_by_a_ratify(store):
    seeded(store, "affected_by_advisory", "edge")
    type_vocab._write(store, TEAM, [type_vocab.ratify_concept(store, TEAM, "affected_by_advisory", "edge")], [])
    assert concept(store, type_contract.relation_id("affected_by_advisory"))
    status, res = app_ratify(store, "affected_by_advisory")
    assert res.get("executed") is not False and not res.get("partial"), res
    assert decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))
    assert status_of(store, "affected_by_advisory", "edge") == "authored"


def test_the_decision_source_cites_the_persons_why():
    from api import type_ratify
    frag = type_ratify.build(None, {"owner": TEAM, "name": "x", "decided_by": "owner", "why": "we need it",
                                    "kind": "relation", "valid_from": "2026-12-06"})
    assert frag["nodes"][0]["props"]["source"] == "owner, 2026-12-06, in the Vinc app: we need it"
    kept = type_ratify.build(None, {"owner": TEAM, "name": "x", "decided_by": "owner", "why": "w", "source": "s"})
    assert kept["nodes"][0]["props"]["source"] == "s"


def _through_proxy(st, via):
    import base64
    import hashlib
    import time
    import uuid
    from vinc_mcp import edverify
    from vinc_mcp.bridge import Bridge
    from vinc_mcp.http_server import MCPHTTPApp

    seed = bytes(range(32))
    hub = app_for_team(st)

    class HubBridge(Bridge):
        def __init__(self):
            super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")

        def request(self, method, path, params=None, body=None, timeout=60):
            assert (method, path) == ("POST", "/types/ratify")
            return VincApp.write_type_ratify(hub, dict(body))[1]

    app = MCPHTTPApp(HubBridge(), static_token="S", account_public=edverify.secret_to_public(seed))
    now = int(time.time())
    bh = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()
    claims = {"iss": "account", "aud": "mcp", "iat": now, "exp": now + 60, "bh": bh, "jti": uuid.uuid4().hex,
              "typ": "proxy-team", "sub": "u-1", "op": "types-ratify", "graph_owner": TEAM, "role": "admin",
              **({"via": via} if via else {})}
    return app.graph_owner_request(edverify.sign_assertion(seed, claims),
                                   {"name": "affected_by_advisory", "why": "we use it",
                                    "decided_by": "owner"})


def test_the_web_app_session_ratifies_through_the_team_proxy(store):
    seeded(store, "affected_by_advisory", "edge")
    res = _through_proxy(store, "session")
    assert res.get("executed") is not False and not res.get("partial"), res
    assert decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))


def test_a_key_through_the_team_proxy_is_refused_whole(store):
    seeded(store, "affected_by_advisory", "edge")
    res = _through_proxy(store, None)
    assert res["executed"] is False and res["error"] == "ratify_refused", res
    assert not concept(store, type_contract.relation_id("affected_by_advisory"))


def team_with(st, *names):
    seeded(st, names[0], "node")
    for name in names:
        if name != names[0]:
            propose(st, name, "node")
        status, res = app_ratify(st, name)
        assert res.get("executed") is not False and not res.get("partial"), res


def route(st, method, body, origin="app_session"):
    body = {"owner": TEAM, "_host_admin": True, "decided_by": "owner", **body}
    if origin is not None:
        body["_ratify_origin"] = origin
    return getattr(VincApp, method)(app_for_team(st), body)[1]


def test_an_app_session_merges_and_unmerges_a_type_in_a_team_space(store):
    from api import type_review
    team_with(store, "organization")
    _write(store, [{"id": "entity:acme", "type": "vendor", "title": "acme", "props": {"source": "test"}}],
           owner=TEAM, admin=True)
    res = route(store, "write_type_merge", {"from_name": "vendor", "into": "organization", "why": "same thing"})
    assert res.get("executed") is True, res
    did = type_review.merge_id("vendor", "organization")
    assert decision(store, did)
    res = route(store, "write_type_unmerge", {"decision": did, "why": "they differ"})
    assert res.get("executed") is True, res
    assert decision(store, type_review.UNDO_PREFIX + did[len(type_review.MERGE_PREFIX):])


def test_an_app_session_renames_a_type_in_a_team_space(store):
    team_with(store, "advisory")
    res = route(store, "write_type_rename", {"from_name": "advisory", "to_name": "security_advisory",
                                             "why": "clearer"})
    assert res.get("type") and not res.get("error"), res
    assert decision(store, type_vocab.decision_id("security_advisory", "node"))


def test_a_refused_rename_leaves_no_new_concept(store):
    team_with(store, "advisory")
    res = route(store, "write_type_rename", {"from_name": "advisory", "to_name": "security_advisory"},
                origin="account_key")
    assert res.get("type") is None and res.get("error"), res
    assert not concept(store, type_contract.type_id("security_advisory"))


def test_a_refused_merge_writes_no_decision_and_no_synonym(store):
    from api import type_review
    team_with(store, "organization")
    _write(store, [{"id": "entity:acme", "type": "vendor", "title": "acme", "props": {"source": "test"}}],
           owner=TEAM, admin=True)
    res = route(store, "write_type_merge", {"from_name": "vendor", "into": "organization", "why": "same"},
                origin="account_key")
    assert res.get("executed") is False, res
    assert not decision(store, type_review.merge_id("vendor", "organization"))
    assert "vendor" not in (type_contract.load(store, TEAM).props[type_contract.type_id("organization")]
                            .get("synonyms") or [])


def test_type_decisions_cite_the_persons_why(store):
    from api import type_review
    team_with(store, "organization")
    _write(store, [{"id": "entity:acme", "type": "vendor", "title": "acme", "props": {"source": "test"}}],
           owner=TEAM, admin=True)
    route(store, "write_type_merge", {"from_name": "vendor", "into": "organization", "why": "same thing"})
    props = type_contract.load(store, TEAM).decisions[type_review.merge_id("vendor", "organization")]
    assert props["source"].endswith("in the Vinc app: same thing")


def test_a_refused_ratify_reports_failure_even_when_decision_id_already_exists(store):
    seeded(store, "affected_by_advisory", "edge")
    status, first = app_ratify(store, "affected_by_advisory")
    assert status == 200 and first.get("executed") is not False and not first.get("partial"), first
    assert decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))

    status, refused = app_ratify(store, "affected_by_advisory", origin="account_key")
    assert status == 200 and refused["executed"] is False and refused["error"] == "ratify_refused", refused
    assert refused["reasons"]

    status, matched = app_ratify(store, "affected_by_advisory")
    assert status == 200 and matched.get("executed") is True and not matched.get("partial"), matched


def test_a_refused_rename_reports_failure_even_when_decision_id_already_exists(store):
    team_with(store, "advisory", "security_advisory")
    assert decision(store, type_vocab.decision_id("security_advisory", "node"))
    res = route(store, "write_type_rename", {"from_name": "advisory", "to_name": "security_advisory"},
                origin="account_key")
    assert res.get("executed") is False and res.get("type") is None and res.get("error") == "rename_refused", res


def test_a_failed_ratify_undo_returns_executed_false_with_repair_marker(store, monkeypatch, capsys):
    from api import graph_edit
    seeded(store, "affected_by_advisory", "edge")

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(graph_edit, "delete_node", boom)
    status, res = app_ratify(store, "affected_by_advisory", origin="account_key")
    cid = type_contract.relation_id("affected_by_advisory")
    assert status == 200 and res["executed"] is False and res["error"] == "ratify_refused", res
    assert res["undo_failed"] is True
    assert "RuntimeError: disk full" in res["undo_error"]
    assert res["repair_needed"] == {"action": "delete_node", "node_id": cid, "reason": "RuntimeError: disk full"}
    assert any("undo_failed: RuntimeError: disk full" in r for r in res["reasons"])
    assert cid in res["note"]
    assert concept(store, cid)
    assert not decision(store, type_vocab.decision_id("affected_by_advisory", "edge"))
    assert cid in capsys.readouterr().err


def test_a_failed_rename_undo_returns_executed_false_with_repair_marker(store, monkeypatch, capsys):
    from api import graph_edit
    team_with(store, "advisory")

    def boom(*args, **kwargs):
        raise RuntimeError("store locked")

    monkeypatch.setattr(graph_edit, "delete_node", boom)
    res = route(store, "write_type_rename", {"from_name": "advisory", "to_name": "security_advisory"},
                origin="account_key")
    cid = type_contract.type_id("security_advisory")
    assert res["executed"] is False and res["type"] is None and res["error"] == "rename_refused", res
    assert res["undo_failed"] is True
    assert "RuntimeError: store locked" in res["undo_error"]
    assert res["repair_needed"] == {"action": "delete_node", "node_id": cid, "reason": "RuntimeError: store locked"}
    assert any("undo_failed: RuntimeError: store locked" in r for r in res["reasons"])
    assert cid in res["note"]
    assert concept(store, cid)
    assert not decision(store, type_vocab.decision_id("security_advisory", "node"))
    assert cid in capsys.readouterr().err


def test_a_non_executed_delete_node_reports_undo_failed(store, monkeypatch, capsys):
    from api import graph_edit
    seeded(store, "affected_by_advisory", "edge")
    monkeypatch.setattr(graph_edit, "delete_node", lambda *a, **k: {"executed": False, "error": "no reachable store"})
    status, res = app_ratify(store, "affected_by_advisory", origin="account_key")
    cid = type_contract.relation_id("affected_by_advisory")
    assert status == 200 and res["executed"] is False and res["undo_failed"] is True, res
    assert res["undo_error"] == "no reachable store"
    assert res["repair_needed"] == {"action": "delete_node", "node_id": cid, "reason": "no reachable store"}
    assert cid in capsys.readouterr().err
