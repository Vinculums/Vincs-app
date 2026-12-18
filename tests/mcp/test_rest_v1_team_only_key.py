from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from vinc_mcp.http_server import MCPHTTPApp, make_server


TEAM = "0198c0de-1111-7222-8333-444455556666"
OTHER = "0198c0de-9999-7222-8333-444455556666"


class Bridge:
    owner = "user:local"

    def __init__(self):
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, params, body))
        return {"executed": True, "rows": [], "has_more": False, "next_cursor": None}


def key_spaces_allow(spaces, team):
    if spaces.get("all"):
        return True
    if team is None:
        return bool(spaces.get("personal"))
    return team in spaces.get("teams", ())


KEYS = {
    "vinc_sk_teamonly": {"personal": False, "teams": [TEAM]},
    "vinc_sk_all": {"all": True},
    "vinc_sk_personal": {"personal": True, "teams": []},
}


@pytest.fixture
def srv():
    bridge = Bridge()
    seen = []

    def verify(token, team=None):
        seen.append((token, team))
        allowed = KEYS.get(token)
        if allowed is None or not key_spaces_allow(allowed, team):
            return None
        if team:
            return {"owner": "team:" + team, "role": "editor", "scope": "full",
                    "member": "user:u1", "plan": "team"}
        return {"owner": "user:u1", "scope": "full", "plan": "free"}

    app = MCPHTTPApp(bridge, verify_key=verify)
    server = make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(method, path, key, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        h = {"Content-Type": "application/json", "Authorization": "Bearer " + key,
             **(headers or {})}
        req = urllib.request.Request(base + path, data=data, headers=h, method=method)
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as exc:
            resp = exc
        with resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)

    call.seen = seen
    call.bridge = bridge
    yield call
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_team_only_key_with_team_space_is_accepted(srv):
    status, body = srv("GET", f"/v1/me?space={TEAM}", "vinc_sk_teamonly")
    assert status == 200, body
    assert ("vinc_sk_teamonly", None) not in srv.seen


def test_team_only_key_with_team_space_on_search(srv):
    status, body = srv("POST", f"/v1/search?space={TEAM}", "vinc_sk_teamonly",
                       body={"query": "x"})
    assert status == 200, body


def test_body_space_is_not_a_route_argument(srv):
    status, body = srv("POST", "/v1/search", "vinc_sk_teamonly",
                       body={"query": "x", "space": TEAM})
    assert status == 401, body


def test_team_only_key_without_space_is_refused(srv):
    status, body = srv("GET", "/v1/me", "vinc_sk_teamonly")
    assert status == 401, body


def test_team_only_key_for_other_team_is_refused(srv):
    status, body = srv("GET", f"/v1/me?space={OTHER}", "vinc_sk_teamonly")
    assert status in (401, 404), body
    assert not any(team == OTHER and token == "vinc_sk_teamonly" and status == 200
                   for token, team in srv.seen)


@pytest.mark.parametrize("key", ["vinc_sk_all", "vinc_sk_personal"])
def test_personal_and_all_keys_unchanged_without_space(srv, key):
    status, body = srv("GET", "/v1/me", key)
    assert status == 200, body
    assert (key, None) in srv.seen


def test_all_spaces_key_with_team_space(srv):
    status, body = srv("GET", f"/v1/me?space={TEAM}", "vinc_sk_all")
    assert status == 200, body


def test_personal_key_for_team_is_refused(srv):
    status, body = srv("GET", f"/v1/me?space={TEAM}", "vinc_sk_personal")
    assert status in (401, 404), body


def test_body_too_large_still_refused(srv):
    status, body = srv("POST", f"/v1/search?space={TEAM}", "vinc_sk_teamonly",
                       body={"query": "x"}, headers={"Content-Length": str(5 * 1024 * 1024)})
    assert status == 413, body


def test_mcp_team_address_accepts_team_only_key(srv):
    status, body = srv("POST", f"/t/{TEAM}/mcp", "vinc_sk_teamonly",
                       body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                       headers={"Accept": "application/json, text/event-stream"})
    assert status == 200, body
    assert ("vinc_sk_teamonly", TEAM) in srv.seen


def test_mcp_other_team_address_refuses_team_only_key(srv):
    status, _ = srv("POST", f"/t/{OTHER}/mcp", "vinc_sk_teamonly",
                    body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                    headers={"Accept": "application/json, text/event-stream"})
    assert status == 404
