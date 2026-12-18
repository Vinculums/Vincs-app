from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from vinc_mcp import community, community_tools, edverify, entitlement, http_server as H, tools
from vinc_mcp.bridge import Bridge
from vinc_mcp.oauth import OAuthGate
from vinc_mcp.hub_state import Store

A = "community:0191f0aa-1111-7abc-8def-0123456789ab"
B = "community:0191f0aa-2222-7abc-8def-0123456789ab"
USER = "0191f0aa-3333-7abc-8def-0123456789ab"
OPERATOR = "0191f0aa-4444-7abc-8def-0123456789ab"
SHARE = "0191f0aa-5555-7abc-8def-0123456789ab"
MUTATION = "0191f0aa-6666-7abc-8def-0123456789ab"
SEED = bytes(range(32))
WRITE = community.REST_WRITE


class MemoryBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:private")
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        assert method == "GET", "community mutations must never reach raw graph bridge"
        return {"executed": True, "owner": params["owner"], "text": params["owner"], "verified": True}


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    monkeypatch.setattr(entitlement.account_link, "hub_seed", lambda: SEED)
    state = {"requests": [], "revisions": [], "nonces": set(), "quota": [], "bridge": MemoryBridge()}
    lock = threading.Lock()

    class AccountHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            data = json.loads(raw)
            claims = edverify.verify_assertion(edverify.secret_to_public(SEED), self.headers.get("X-Vinc-Assertion"), max_age=120)
            if not claims or claims.get("iss") != "mcp" or claims.get("aud") != "account":
                return self.reply(401, {"error": "invalid_service"})
            with lock:
                state["requests"].append((self.path, data, claims))
            if self.path == "/internal/mcp/spaces":
                return self.reply(200, {"spaces": [], "communities": [{"id": A, "name": "Joined A", "role": "reader"}]})
            digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()
            if claims.get("bh") != digest or not claims.get("jti") or claims.get("sub") != data.get("sub"):
                return self.reply(401, {"error": "body_or_subject_mismatch"})
            with lock:
                if claims["jti"] in state["nonces"]:
                    return self.reply(401, {"error": "replay"})
                state["nonces"].add(claims["jti"])
            owner = "community:" + str(data.get("community"))
            if owner not in (A, B):
                return self.reply(404, {"error": "community_not_found"})
            if self.path == "/internal/mcp/community-resolve" and claims.get("typ") == "community-read":
                return self.reply(200, {"graph_owner": owner, "visibility": "public",
                                       "role": "operator" if data["sub"] == OPERATOR else "reader"})
            if self.path != "/internal/mcp/community" or claims.get("typ") != "community-write":
                return self.reply(401, {"error": "wrong_purpose"})
            if data.get("channel") != "mcp" or data.get("scope") != "full":
                return self.reply(403, {"error": "forbidden"})
            if data.get("payload", {}).get("reason") == "rules" and data["sub"] != OPERATOR:
                return self.reply(403, {"error": "protected_rules"})
            with lock:
                record = {"community": owner, "editor": data["sub"], "channel": "mcp",
                          "client_name": data["client_name"], "body": data["payload"].get("reason"),
                          "revision": len(state["revisions"]) + 1}
                state["revisions"].append(record)
            return self.reply(200, {"saved": True, "revision": record["revision"], "graph": "pending"})

    account = ThreadingHTTPServer(("127.0.0.1", 0), AccountHandler)
    threading.Thread(target=account.serve_forever, daemon=True).start()
    monkeypatch.setenv("VINC_ACCOUNT_INTERNAL_URL", "http://127.0.0.1:" + str(account.server_port))
    def verify_key(token, team=None):
        if team or token not in ("vinc_sk_user", "vinc_ro_user", "vinc_sk_operator"):
            return None
        return {"owner": "user:" + (OPERATOR if token == "vinc_sk_operator" else USER),
                "scope": "read" if token == "vinc_ro_user" else "full", "plan": "free"}

    app = H.MCPHTTPApp(state["bridge"], static_token="S", verify_key=verify_key,
                      verify_community=community.resolve, community_write=community.write)
    def quota(owner, plan):
        state["quota"].append((owner, plan))
        return state.get("quota_denial")
    app.quota_check = quota
    hub = H.make_server(app, "127.0.0.1", 0)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    state["app"], state["hub"] = app, hub
    yield state
    hub.shutdown(); hub.server_close()
    account.shutdown(); account.server_close()


def rpc(service, name, args=None, *, token="vinc_sk_user", method="tools/call"):
    if name in community_tools.REST:
        name, args, _raw = community_tools.from_rest(name, args)
    params = {"name": name, "arguments": args or {}} if method == "tools/call" else args or {}
    req = urllib.request.Request("http://127.0.0.1:" + str(service["hub"].server_port) + "/mcp",
                                 data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as response:
        envelope = json.loads(response.read())
    result = envelope.get("result") or {}
    if result.get("content") and not result.get("isError"):
        result = json.loads(result["content"][0]["text"])
    return envelope, result


def withdraw(reason="Text", **extra):
    return {"shareId": SHARE, "reason": reason, "mutationId": MUTATION, **extra}


def write_args(space=A, **over):
    return {"space": space, "action": "share_withdraw", "client_name": "Codex", "payload": withdraw(), **over}


def test_public_unjoined_reads_are_isolated_and_bill_the_actor(service):
    for owner in (A, B):
        _, result = rpc(service, "vinc_doc_get", {"space": owner, "doc_id": "page.same", "owner": "user:private"}, token="vinc_ro_user")
        assert result["owner"] == owner and result["text"] == owner
    assert service["quota"] == [("user:" + USER, "free"), ("user:" + USER, "free")]
    assert not service["revisions"]


def test_a_community_citation_roundtrips_to_the_same_owner_without_explicit_space(service):
    url = tools._cite_url("node", "concept:energy", B)
    _, result = rpc(service, "vinc_graph", {"url": url}, token="vinc_ro_user")
    assert result["owner"] == B
    assert service["bridge"].calls[-1][2]["owner"] == B
    assert service["quota"] == [("user:" + USER, "free")]


def test_write_reaches_account_revision_channel_not_raw_graph(service):
    _, result = rpc(service, WRITE, write_args(payload=withdraw("exact", channel="web", editor=OPERATOR)))
    assert result == {"saved": True, "revision": 1, "graph": "pending"}
    assert service["revisions"] == [{"community": A, "editor": USER, "channel": "mcp", "client_name": "Codex", "body": "exact", "revision": 1}]
    assert service["bridge"].calls == []


@pytest.mark.parametrize("name", ["vinc_ingest", "vinc_doc_put", "vinc_delete", "vinc_doc_extract"])
def test_generic_write_refused_before_quota_or_bridge(service, name):
    _, result = rpc(service, name, {"space": A})
    assert result["isError"] and "community" in result["content"][0]["text"].lower()
    assert service["quota"] == service["revisions"] == service["bridge"].calls == []


def test_readonly_key_cannot_call_account_mutation(service):
    _, result = rpc(service, WRITE, write_args(), token="vinc_ro_user")
    assert result["isError"] and "read-only" in result["content"][0]["text"]
    assert not service["quota"] and not service["revisions"]


def test_protected_rules_still_use_account_policy(service):
    _, denied = rpc(service, WRITE, write_args(payload=withdraw("rules")))
    assert denied["isError"] and not service["revisions"]
    _, allowed = rpc(service, WRITE, write_args(payload=withdraw("rules")), token="vinc_sk_operator")
    assert allowed["saved"] and service["revisions"][0]["editor"] == OPERATOR


@pytest.mark.parametrize("method", ["prompts/list", "prompts/get"])
def test_community_roles_never_become_prompts(service, method):
    envelope, _ = rpc(service, "", {"space": A, "name": "agent-community"}, method=method)
    assert "error" in envelope and "data" in envelope["error"]["message"]
    assert not service["bridge"].calls


def test_concurrent_requests_do_not_share_authentication_context(service):
    inputs = [(A, "vinc_sk_user", USER), (B, "vinc_sk_operator", OPERATOR)] * 4
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda item: rpc(service, WRITE, write_args(item[0]), token=item[1])[1], inputs))
    assert all(r["saved"] for r in results)
    assert len(service["revisions"]) == 8
    assert all((r["community"], r["editor"]) in ((A, USER), (B, OPERATOR)) for r in service["revisions"])
    assert len({req[2]["jti"] for req in service["requests"]}) == len(service["requests"])


@pytest.mark.parametrize("over", [{"client_name": ""}, {"client_name": "x\nsecret"}, {"client_name": "x"*121},
                                  {"payload": {}}, {"action": "share_withdraw"}, {"number": float("nan")}])
def test_invalid_tool_arguments_consume_no_quota(service, over):
    name, args, _raw = community_tools.from_rest(WRITE, write_args())
    _, result = rpc(service, name, {**args, **over})
    assert result["isError"] and not service["quota"] and not service["revisions"]


def test_an_unknown_community_tool_consumes_no_quota(service):
    envelope, result = rpc(service, "vinc_community_share_agent", {"space": A, "client_name": "Codex"})
    assert "error" in envelope or result.get("isError")
    assert not service["quota"] and not service["revisions"]


def test_missing_or_private_space_never_falls_back_to_personal(service):
    for space in ("personal", "community:not-a-uuid", "community:0191f0aa-5555-7abc-8def-0123456789ab"):
        _, result = rpc(service, WRITE, write_args(space))
        assert result["isError"]
    assert not service["bridge"].calls and not service["revisions"]


def test_quota_denial_precedes_account_mutation(service):
    service["quota_denial"] = {"isError": True, "content": [{"type": "text", "text": "quota"}]}
    _, result = rpc(service, WRITE, write_args())
    assert result["isError"] and not service["revisions"]


def test_oauth_uses_public_community_resolution_without_team_membership(service):
    gate = OAuthGate("http://local", admin_key=None, store=Store(":memory:"))
    gate.store.add_token("token", "client", "user:" + USER, "free", exp=9e9)
    service["app"].oauth = gate
    service["app"].verify_member = lambda *args: pytest.fail("joining/membership is not a public read gate")
    service["app"]._fresh_plan = lambda _owner, _plan: "free"
    _, result = rpc(service, "vinc_doc_get", {"space": B, "doc_id": "page.same"}, token="token")
    assert result["owner"] == B
    gate.store.close()


def test_whoami_separates_joined_communities_from_team_spaces(service):
    entitlement._spaces_cache.clear(); entitlement._communities_cache.clear()
    _, result = rpc(service, "vinc_whoami")
    assert result["spaces"] == [{"id": "personal", "name": "Personal", "role": "admin"}]
    assert result["communities"] == [{"id": A, "name": "Joined A", "role": "reader"}]
    assert result["communities_source"] == "account"


def test_account_write_timeout_is_explicitly_unconfirmed(monkeypatch):
    monkeypatch.setattr(entitlement.account_link, "hub_seed", lambda: SEED)
    def timeout(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(community.hubhttp, "urlopen", timeout)
    with pytest.raises(community.WriteUnconfirmed, match="read history"):
        community.write({"owner": A, "member": "user:"+USER, "scope": "full"}, write_args())


REMOVED = ("talk_create", "talk_comment", "lounge_create", "lounge_comment",
           "community_join", "community_leave", "community_create")


@pytest.mark.parametrize("action", REMOVED)
def test_removed_actions_are_refused_in_the_hub_and_never_reach_the_account(service, action):
    assert action not in community.ACTIONS
    name = community_tools.PREFIX + action
    assert name not in community_tools.ALL
    envelope, result = rpc(service, name, {"space": A, "client_name": "Codex"})
    assert "error" in envelope or result.get("isError")
    for token in ("vinc_sk_user", "S"):
        envelope, result = rpc(service, name, {"client_name": "Codex"}, token=token)
        assert "error" in envelope or result.get("isError")
    assert not [r for r in service["requests"] if r[0] == "/internal/mcp/community"]
    assert not service["quota"] and not service["revisions"] and not service["bridge"].calls


@pytest.mark.parametrize("action", REMOVED)
def test_removed_actions_are_refused_on_the_rest_route(service, action):
    args = write_args(A, action=action)
    args.pop("space")
    req = urllib.request.Request("http://127.0.0.1:"+str(service["hub"].server_port)+"/v1/community?space="+A,
                                 data=json.dumps(args).encode(),
                                 headers={"Authorization": "Bearer vinc_sk_user", "Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(req, timeout=10)
    with refused.value as response:
        assert response.status == 400
        message = json.loads(response.read())["error"]["message"]
        assert message.startswith("action=") and "share_create" in message
    assert not [r for r in service["requests"] if r[0] == "/internal/mcp/community"]
    assert not service["revisions"] and not service["bridge"].calls


def test_a_direct_write_call_with_a_removed_action_sends_nothing(monkeypatch):
    sent = []
    monkeypatch.setattr(community.hubhttp, "request", lambda *a, **k: sent.append(a) or pytest.fail("sent"))
    member = {"owner": A, "member": "user:"+USER, "scope": "full"}
    for action in REMOVED:
        with pytest.raises(PermissionError):
            community.write(member, write_args(action=action))
        with pytest.raises(PermissionError):
            community.write({**member, "owner": "user:"+USER}, write_args(action=action))
    assert not sent


def _minimal(name):
    uid = "0191f0aa-5555-7abc-8def-0123456789ab"
    shaped = {}
    schema = next(t for t in tools.TOOLS if t["name"] == name)["inputSchema"]
    out = {"space": A, "client_name": "Codex", **shaped.get(name, {})}
    for key in schema["required"]:
        prop = schema["properties"][key]
        if key in out:
            continue
        out[key] = (prop["enum"][0] if prop.get("enum") else
                    {"integer": 1, "boolean": True, "object": {}, "array": []}.get(prop.get("type"), uid))
    return out


@pytest.mark.parametrize("name", community_tools.WRITE_TOOLS)
def test_complete_phase1_action_enum_is_routed_without_generic_graph_writes(service, name):
    _, result = rpc(service, name, _minimal(name))
    assert result.get("saved"), result
    assert service["requests"][-1][1]["action"] == community_tools.action_of(name)
    assert not service["bridge"].calls


def test_every_account_action_has_a_write_tool():
    assert {community_tools.action_of(n) for n in community_tools.WRITE_TOOLS + community_tools.OPERATOR_TOOLS} == set(community.ACTIONS)


@pytest.mark.parametrize("token,reason,status", [("vinc_sk_user", "same", 200), ("vinc_ro_user", "same", 403),
                                               ("vinc_sk_user", "rules", 403)])
def test_rest_community_route_has_the_same_revision_and_permission_boundary(service, token, reason, status):
    args = write_args(A, payload=withdraw(reason))
    args.pop("space")
    req = urllib.request.Request("http://127.0.0.1:"+str(service["hub"].server_port)+"/v1/community?space="+A,
                                 data=json.dumps(args).encode(),
                                 headers={"Authorization": "Bearer "+token, "Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        assert response.status == status
    if status == 200:
        assert service["revisions"][0]["body"] == "same"
        assert service["revisions"][0]["channel"] == "mcp"
    else:
        assert not service["revisions"]
    assert not service["bridge"].calls


def _removed_names():
    return community_tools.WEB_ONLY + community_tools.OPERATOR_TOOLS


def test_the_hub_lists_exactly_the_registry_community_tools(service):
    envelope, _ = rpc(service, "", method="tools/list")
    names = [t["name"] for t in envelope["result"]["tools"] if t["name"].startswith(community_tools.PREFIX)]
    assert names == list(community_tools.LISTED) and len(names) == 12
    assert not set(names) & set(_removed_names())


@pytest.mark.parametrize("name", _removed_names())
def test_a_removed_community_tool_is_refused_naming_the_kept_tools_and_never_reaches_the_account(service, name):
    for token in ("vinc_sk_user", "vinc_sk_operator", "vinc_ro_user"):
        envelope, result = rpc(service, name, {"space": A, "client_name": "Codex"}, token=token)
        assert result["isError"] is True, envelope
        text = result["content"][0]["text"]
        assert text == community_tools.removed_message(name)
        assert all(kept in text for kept in community_tools.LISTED)
        assert ("website" in text) == (name in community_tools.WEB_ONLY)
        assert ("POST /v1/community" in text) == (name in community_tools.OPERATOR_TOOLS)
    assert not [r for r in service["requests"] if r[0] == "/internal/mcp/community"]
    assert not service["quota"] and not service["revisions"] and not service["bridge"].calls


def test_a_removed_community_tool_is_refused_in_every_tool_profile(service):
    for profile in ("read", "core", "all"):
        req = urllib.request.Request(
            "http://127.0.0.1:" + str(service["hub"].server_port) + "/mcp?profile=" + profile,
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "vinc_community_feed", "arguments": {"space": A}}}).encode(),
            headers={"Authorization": "Bearer vinc_sk_user", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as response:
            result = json.loads(response.read())["result"]
        assert result["isError"] is True
        assert result["content"][0]["text"] == community_tools.removed_message("vinc_community_feed")
    assert not service["requests"] and not service["quota"]


@pytest.mark.parametrize("action", community.WEB_ACTIONS)
def test_a_direct_write_call_with_a_website_action_sends_nothing(monkeypatch, action):
    sent = []
    monkeypatch.setattr(community.hubhttp, "request", lambda *a, **k: sent.append(a) or pytest.fail("sent"))
    with pytest.raises(PermissionError):
        community.write({"owner": A, "member": "user:" + USER, "scope": "full"}, write_args(action=action))
    assert not sent


@pytest.mark.parametrize("action", community.WEB_READ_ACTIONS)
def test_a_direct_read_call_with_a_website_action_sends_nothing(monkeypatch, action):
    sent = []
    monkeypatch.setattr(community.hubhttp, "request", lambda *a, **k: sent.append(a) or pytest.fail("sent"))
    with pytest.raises(PermissionError):
        community.read({"owner": A, "member": "user:" + USER, "scope": "full"},
                       {"action": action, "payload": {}})
    assert not sent


OPERATOR_BODIES = {
    "vinc_community_moderate_lock": ("moderate", {"action": "lock", "targetType": "post", "targetId": SHARE, "reason": "r"}),
    "vinc_community_moderate_unlock": ("moderate", {"action": "unlock", "targetType": "post", "targetId": SHARE, "reason": "r"}),
    "vinc_community_moderate_remove": ("moderate", {"action": "remove", "targetType": "post", "targetId": SHARE, "reason": "r"}),
    "vinc_community_moderate_restore": ("moderate", {"action": "restore", "targetType": "post", "targetId": SHARE, "reason": "r"}),
    "vinc_community_moderate_retire": ("moderate", {"action": "retire", "targetType": "page", "targetId": "a", "reason": "r"}),
    "vinc_community_appoint_operator": ("appoint_operator", {"handle": "kim", "reason": "r"}),
    "vinc_community_resolve_report": ("resolve_report", {"reportId": SHARE, "status": "dismissed", "reason": "r"}),
    "vinc_community_community_edit": ("community_edit", {"name": "New"}),
    "vinc_community_topic_save": ("topic_save", {"path": "physics", "nameEn": "Physics"}),
    "vinc_community_share_remove": ("share_moderate", {"action": "remove", "shareId": SHARE, "reason": "r", "mutationId": MUTATION}),
    "vinc_community_share_restore": ("share_moderate", {"action": "restore", "shareId": SHARE, "reason": "r", "mutationId": MUTATION}),
}


def test_every_operator_action_has_a_rest_body_in_this_test():
    assert set(OPERATOR_BODIES) == set(community_tools.OPERATOR_TOOLS)


@pytest.mark.parametrize("name", community_tools.OPERATOR_TOOLS)
def test_the_operator_actions_keep_running_on_the_rest_route(service, name):
    action, payload = OPERATOR_BODIES[name]
    args = {"action": action, "payload": payload, "client_name": "Codex"}
    req = urllib.request.Request("http://127.0.0.1:" + str(service["hub"].server_port) + "/v1/community?space=" + A,
                                 data=json.dumps(args).encode(),
                                 headers={"Authorization": "Bearer vinc_sk_operator", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as response:
        assert response.status == 200 and json.loads(response.read())["saved"] is True
    (sent,) = [r for r in service["requests"] if r[0] == "/internal/mcp/community"]
    assert sent[1]["action"] == action and sent[1]["payload"] == payload and sent[2]["sub"] == OPERATOR


@pytest.mark.parametrize("name", community_tools.OPERATOR_TOOLS)
def test_a_read_only_key_cannot_run_an_operator_action_on_the_rest_route(service, name):
    action, payload = OPERATOR_BODIES[name]
    args = {"action": action, "payload": payload, "client_name": "Codex"}
    req = urllib.request.Request("http://127.0.0.1:" + str(service["hub"].server_port) + "/v1/community?space=" + A,
                                 data=json.dumps(args).encode(),
                                 headers={"Authorization": "Bearer vinc_ro_user", "Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(req, timeout=10)
    with refused.value as response:
        assert response.status == 403
    assert not [r for r in service["requests"] if r[0] == "/internal/mcp/community"]


def test_the_rest_reference_documents_every_operator_field():
    reference = community_tools.REST[community.REST_WRITE]["reference"]
    for row in community_tools._OPERATOR_WRITES:
        for field in row["properties"]:
            assert field in reference, (row["action"], field)
