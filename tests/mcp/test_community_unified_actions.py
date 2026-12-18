from __future__ import annotations

import base64
import hashlib
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from vinc_mcp import community, community_tools, edverify, entitlement, http_server as H, tools
from vinc_mcp.bridge import Bridge

A = "community:0191f0aa-1111-7abc-8def-0123456789ab"
USER = "0191f0aa-3333-7abc-8def-0123456789ab"
POST = "0191f0aa-5555-7abc-8def-0123456789ab"
REPLY = "0191f0aa-6666-7abc-8def-0123456789ab"
MUTATION = "0191f0aa-9999-7abc-8def-0123456789ab"
SEED = bytes(range(32))
UNIFIED_ONLY = "This action works in the unified public community only."

WRITE_ROUTE = ("/internal/mcp/community", "community-write", 30,
               ("sub", "community", "action", "payload", "client_name", "channel", "scope"))
READ_ROUTE = ("/internal/mcp/community-read", "community-read", 4, ("sub", "community", "action", "payload"))
CONTRACT = {
    "topic_save": (WRITE_ROUTE, ("path", "nameEn", "nameKo", "order", "featured", "status", "mutationId"),
                   {"path": "physics/energy", "nameEn": "Energy", "nameKo": "에너지", "order": 3,
                    "featured": True, "status": "active", "mutationId": MUTATION}),
}


class MemoryBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:private")
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        raise AssertionError("community actions must never reach the raw graph bridge")


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    monkeypatch.setattr(entitlement.account_link, "hub_seed", lambda: SEED)
    state = {"requests": [], "nonces": set(), "quota": [], "answer": None, "bridge": MemoryBridge()}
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
            claims = edverify.verify_assertion(edverify.secret_to_public(SEED),
                                               self.headers.get("X-Vinc-Assertion"), max_age=120)
            digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()
            data = json.loads(raw)
            if (not claims or claims.get("iss") != "mcp" or claims.get("aud") != "account"
                    or claims.get("bh") != digest or claims.get("sub") != data.get("sub")):
                return self.reply(401, {"error": {"code": "not_authenticated", "message": "Invalid service assertion."}})
            with lock:
                if claims["jti"] in state["nonces"]:
                    return self.reply(401, {"error": {"code": "not_authenticated", "message": "Service assertion already used."}})
                state["nonces"].add(claims["jti"])
            if self.path == "/internal/mcp/community-resolve":
                return self.reply(200, {"graph_owner": "community:" + data["community"], "visibility": "public", "role": "reader"})
            with lock:
                state["requests"].append({"path": self.path, "raw": raw, "claims": claims})
            status, body = state["answer"] or (200, {"executed": True, "ok": True})
            return self.reply(status, body)

    account = ThreadingHTTPServer(("127.0.0.1", 0), AccountHandler)
    threading.Thread(target=account.serve_forever, daemon=True).start()
    monkeypatch.setenv("VINC_ACCOUNT_INTERNAL_URL", "http://127.0.0.1:" + str(account.server_port))

    def verify_key(token, team=None):
        if team or token != "vinc_sk_user":
            return None
        return {"owner": "user:" + USER, "scope": "full", "plan": "free"}

    app = H.MCPHTTPApp(state["bridge"], static_token="S", verify_key=verify_key, verify_community=community.resolve,
                      community_write=community.write, community_read=community.read)

    def quota(owner, plan):
        state["quota"].append((owner, plan))
        return None
    app.quota_check = quota
    hub = H.make_server(app, "127.0.0.1", 0)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    state["hub"] = hub
    yield state
    hub.shutdown(); hub.server_close()
    account.shutdown(); account.server_close()


def rpc(service, name, args):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    req = urllib.request.Request("http://127.0.0.1:" + str(service["hub"].server_port) + "/mcp",
                                 data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer vinc_sk_user", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.loads(response.read())["result"]


def rest(service, path, args):
    req = urllib.request.Request("http://127.0.0.1:" + str(service["hub"].server_port) + path + "?space=" + A,
                                 data=json.dumps(args).encode(),
                                 headers={"Authorization": "Bearer vinc_sk_user", "Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read())


def parsed(result):
    assert result["content"][0]["type"] == "text"
    return json.loads(result["content"][0]["text"])


def operator(service, action, payload, **over):
    body = {"action": action, "payload": payload, "client_name": "  Claude Code  ", **over}
    return rest(service, "/v1/community", body)


def test_the_allowlists_hold_the_registry_and_operator_actions_only():
    assert community.ACTIONS[-1] == "topic_save"
    assert community.UNIFIED_WRITES == ("topic_save",)
    assert set(community.UNIFIED_WRITES) == set(CONTRACT)
    web = set(community.WEB_ACTIONS) | set(community.WEB_READ_ACTIONS)
    assert web == {"page_save", "page_revert", "react", "report", "social_edit", "post_create", "post_reply",
                   "feed", "post", "topics"}
    assert not web & (set(community.ACTIONS) | set(community.READ_ACTIONS))


@pytest.mark.parametrize("action", sorted(CONTRACT))
def test_topic_save_reaches_the_account_route_with_exactly_its_body(service, action):
    (path, typ, timeout, envelope), names, payload = CONTRACT[action]
    assert tuple(payload) == names
    status, body = operator(service, action, payload)
    assert status == 200 and body["executed"] is True
    (sent,) = service["requests"]
    expected = {"sub": USER, "community": A[10:], "action": action, "payload": payload,
                "client_name": "Claude Code", "channel": "mcp", "scope": "full"}
    assert sent["path"] == path and tuple(json.loads(sent["raw"])) == envelope
    assert sent["raw"] == json.dumps(expected, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    claims = sent["claims"]
    assert (claims["typ"], claims["iss"], claims["aud"], claims["sub"]) == (typ, "mcp", "account", USER)
    assert claims["exp"] - claims["iat"] == 120 and claims["jti"]
    assert not service["bridge"].calls


def test_the_operator_tool_schema_names_every_argument_the_account_reads():
    _route, names, _payload = CONTRACT["topic_save"]
    tool = next(t for t in community_tools.OPERATOR_SPECS if t["name"] == community_tools.tool_for("topic_save"))
    assert set(names) <= set(tool["inputSchema"]["properties"])
    assert "unified" in tool["reference"]


REFUSED = [
    ("topic_save", {"nameEn": "Energy"}, "payload.path must be a topic path"),
    ("topic_save", {"path": "", "nameEn": "Energy"}, "payload.path must be a topic path"),
    ("topic_save", {"path": "physics", "newPath": "maths", "nameEn": "P"}, "payload takes only path, nameEn"),
    ("topic_save", {"path": "physics"}, "payload.nameEn must be text of 1..120 characters"),
    ("topic_save", {"path": "physics", "nameEn": "x" * 121}, "payload.nameEn must be text"),
    ("topic_save", {"path": "physics", "nameEn": "P", "nameKo": None}, "payload.nameKo must be text"),
    ("topic_save", {"path": "physics", "nameEn": "P", "order": 1.5}, "payload.order must be an integer"),
    ("topic_save", {"path": "physics", "nameEn": "P", "order": True}, "payload.order must be an integer"),
    ("topic_save", {"path": "physics", "nameEn": "P", "order": "1"}, "payload.order must be an integer"),
    ("topic_save", {"path": "physics", "nameEn": "P", "order": 1_000_001}, "payload.order must be an integer"),
    ("topic_save", {"path": "physics", "nameEn": "P", "featured": "yes"}, "payload.featured must be true or false"),
    ("topic_save", {"path": "physics", "nameEn": "P", "status": "archived"}, "payload.status must be active or hidden"),
    ("topic_save", {"path": "physics", "nameEn": "P", "mutationId": "not-a-uuid"}, "payload.mutationId must be a UUID"),
    ("topic_save", {"path": "physics", "nameEn": "P", "mutationId": None}, "payload.mutationId must be a UUID"),
]


@pytest.mark.parametrize("action,payload,fragment", REFUSED)
def test_shape_the_account_would_refuse_is_refused_in_the_hub_before_quota_or_request(service, action, payload, fragment):
    status, body = operator(service, action, payload)
    assert status == 400 and body["error"]["code"] == "invalid_argument"
    message = body["error"]["message"]
    assert message.startswith("Invalid argument: " + fragment)
    assert message.endswith(f" for {action}. Nothing was run.")
    assert service["requests"] == [] and service["quota"] == [] and not service["bridge"].calls


ACCEPTED = [
    ("topic_save", {"path": "physics", "nameEn": " P ", "nameKo": "", "order": -1_000_000,
                    "featured": False, "status": "hidden"}),
    ("topic_save", {"path": "/Physics/", "nameEn": "P", "order": 3.0}),
    ("topic_save", {"path": "physics", "nameEn": "P", "mutationId": MUTATION.upper()}),
]


@pytest.mark.parametrize("action,payload", ACCEPTED)
def test_values_the_account_accepts_leave_the_hub_unchanged(service, action, payload):
    status, body = operator(service, action, payload)
    assert status == 200 and body["executed"] is True, body
    (sent,) = service["requests"]
    assert json.loads(sent["raw"])["payload"] == payload


def test_an_action_argument_or_an_old_tool_name_is_refused_before_a_request(service):
    for name in ("vinc_community_agent_detail", "vinc_community_share_withdraw"):
        result = rpc(service, name, {"space": A, "action": "feed", "client_name": "Codex"})
        assert result["content"][0]["text"] == (
            f"Invalid argument: {name} takes its fields directly; there is no action argument. Nothing was run.")
    for old, listed in (("vinc_community_read", community_tools.READ_TOOLS),
                        ("vinc_community_write", community_tools.WRITE_TOOLS)):
        result = rpc(service, old, {"space": A, "action": "feed", "payload": {}, "client_name": "Codex"})
        assert result["isError"] is True
        assert all(name in result["content"][0]["text"] for name in listed)
        assert "vinc_community_feed" not in result["content"][0]["text"]
    assert service["requests"] == [] and service["quota"] == []


WEB_REFUSALS = [("/v1/community", a, {"body": "x", "client_name": "z"}) for a in community.WEB_ACTIONS] + [
    ("/v1/community/read", a, {}) for a in community.WEB_READ_ACTIONS]


@pytest.mark.parametrize("path,action,payload", WEB_REFUSALS, ids=lambda v: v if isinstance(v, str) and "/" not in v else None)
def test_rest_refuses_every_website_action_and_sends_nothing(service, path, action, payload):
    extra = {"client_name": "Codex"} if path == "/v1/community" else {}
    status, body = rest(service, path, {"action": action, "payload": payload, **extra})
    message = body["error"]["message"]
    assert status == 400 and body["error"]["code"] == "invalid_argument"
    assert message.startswith(f"action={action!r} is not accepted; it moved to the website; use one of: ")
    assert action not in message.split("use one of: ")[1].split(", ")
    assert service["requests"] == [] and service["quota"] == [] and not service["bridge"].calls


ACCOUNT_REFUSALS = [
    ("replayed mutation", 409, "edit_conflict",
     "This mutation identifier already belongs to another request.", "conflict"),
    ("not the unified space", 400, "bad_request", UNIFIED_ONLY, "invalid_argument"),
    ("rate limit", 429, "too_many_requests", "Please wait before writing again.", "quota_exceeded"),
]


@pytest.mark.parametrize("why,status,code,message,rest_code", ACCOUNT_REFUSALS)
def test_account_refusals_reach_the_caller_with_the_existing_mapping(service, why, status, code, message, rest_code):
    error = {"code": code, "message": message, "request_id": "req-1"}
    service["answer"] = (status, {"error": error})
    withdraw = {"shareId": POST, "reason": "r", "mutationId": MUTATION}
    result = rpc(service, "vinc_community_share_withdraw", {"space": A, "client_name": "Codex", **withdraw})
    assert result["isError"] is True
    assert parsed(result) == {"executed": False, "isError": True, "status": status, "error": error}
    rest_status, rest_body = operator(service, "topic_save", {"path": "physics", "nameEn": "P"})
    assert rest_status == status and rest_body["error"]["code"] == rest_code
    assert len(service["requests"]) == 2


def test_the_registry_read_in_a_community_that_is_not_the_unified_space(service):
    error = {"code": "bad_request", "message": UNIFIED_ONLY, "request_id": "req-2"}
    service["answer"] = (400, {"error": error})
    read = {"shareId": POST, "version": 1}
    result = rpc(service, "vinc_community_agent_detail", {"space": A, **read})
    assert result["isError"] is True
    assert parsed(result) == {"executed": False, "isError": True, "status": 400, "error": error}
    status, body = rest(service, "/v1/community/read", {"action": "agent_detail", "payload": read})
    assert status == 400 and body["error"]["code"] == "invalid_argument"


def test_rest_routes_take_the_kept_actions_and_refuse_bad_shape_without_a_request(service):
    status, body = operator(service, "topic_save", {"path": "physics", "nameEn": "P"})
    assert status == 200 and body["executed"] is True
    status, body = rest(service, "/v1/community/read", {"action": "agent_detail", "payload": {"shareId": POST}})
    assert status == 200 and body["executed"] is True
    status, body = operator(service, "topic_save", {"path": "Physics!", "nameEn": "P"})
    assert status == 400 and "path must be a topic path" in json.dumps(body)
    assert [json.loads(r["raw"])["action"] for r in service["requests"]] == ["topic_save", "agent_detail"]
