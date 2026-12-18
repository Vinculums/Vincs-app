import base64
import hashlib
import hmac
import http.client
import json
import re
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from uuid import uuid4

import pytest

from vinc_mcp import edverify, http_server as hs

SEED = bytes(range(32))
PERSON = "0191f0aa-1111-7abc-8def-0123456789ab"
TEAM = "team:0191f0aa-2222-7abc-8def-0123456789ab"
OTHER = "0191f0aa-3333-7abc-8def-0123456789ab"
SECRET = "s3cr3t-actor-tag-value"
EMAIL = "person@example.com"


class _Bridge:
    owner = None

    def request(self, *a, **k):
        return {}


@pytest.fixture
def hub(monkeypatch):
    app = hs.MCPHTTPApp(_Bridge(), static_token="t", account_public=edverify.secret_to_public(SEED))
    monkeypatch.setattr(app, "proxy_op", lambda *a, **k: {"ok": True})
    def resolve(header, space=None, presented_at=None):
        if header == "Bearer tok":
            return {"ok": True, "owner": f"user:{PERSON}", "plan": "free", "scope": "full", "source": "oauth"}
        if header == "Bearer team":
            return {"ok": True, "owner": TEAM, "plan": "team", "scope": "full", "source": "apikey",
                    "role": "editor", "member": f"user:{OTHER}"}
        return {"ok": False, "owner": None, "plan": None, "scope": None, "source": None}
    monkeypatch.setattr(app, "resolve_auth", resolve)
    server = ThreadingHTTPServer(("127.0.0.1", 0), hs._Handler)
    server.app = app
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _post(url, body, headers):
    raw = json.dumps(body).encode()
    req = urllib.request.Request(url, data=raw, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def _signed(args, **claims):
    raw = json.dumps(args).encode()
    now = int(time.time())
    payload = {"typ": "proxy", "iss": "account", "aud": "mcp", "sub": PERSON, "op": "domains",
               "scope": "full", "iat": now, "exp": now + 60, "jti": uuid4().hex,
               "bh": base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode(), **claims}
    return edverify.sign_assertion(SEED, payload)


def _lines(capsys):
    time.sleep(0.2)
    return [l for l in capsys.readouterr().out.splitlines() if l.startswith("[http]")]


def _plain_hashes(person):
    out = set()
    for raw in (person, f"user:{person}"):
        for algo in ("md5", "sha1", "sha256", "sha512"):
            h = hashlib.new(algo, raw.encode()).hexdigest()
            out.update({h, h[:8], h[:12], h[:16]})
    return out


def _assert_no_person(lines):
    for line in lines:
        rest = re.sub(r" owner=[0-9a-f]{12}", "", line)
        for person in (PERSON, OTHER):
            assert person not in line
            assert person[:8] not in rest
            for h in _plain_hashes(person):
                assert h not in rest
        assert "user:" not in line
        assert "@" not in line
        assert EMAIL not in line
        assert SECRET not in line
        assert all(re.fullmatch(r"[0-9a-f]{12}", m) for m in re.findall(r"actor=(\S+)", line))


def test_token_request_is_tagged_agent(hub, capsys):
    status = _post(hub + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                             "clientInfo": {"name": "t", "version": "1"}}},
                   {"Authorization": "Bearer tok", "Accept": "application/json, text/event-stream"})
    assert status == 200
    lines = _lines(capsys)
    tagged = [l for l in lines if " owner=" in l]
    assert len(tagged) == 1
    assert tagged[0].endswith(f"owner={hs._owner_tag('user:' + PERSON)} channel=agent client=t tool=-")
    _assert_no_person(lines)


@pytest.mark.parametrize("claims, space", [
    ({}, f"user:{PERSON}"),
    ({"typ": "proxy-team", "graph_owner": TEAM, "role": "viewer"}, TEAM),
])
def test_signed_account_proxy_request_is_tagged_web(hub, capsys, claims, space):
    args = {}
    status = _post(hub + "/internal/graph-owner", args, {"X-Vinc-Assertion": _signed(args, **claims)})
    assert status == 200
    lines = _lines(capsys)
    tagged = [l for l in lines if " owner=" in l]
    assert len(tagged) == 1
    assert tagged[0].endswith(f"owner={hs._owner_tag(space)} channel=web")
    _assert_no_person(lines)


def test_unsigned_proxy_request_carries_no_tag_or_channel(hub, capsys):
    status = _post(hub + "/internal/graph-owner", {}, {"X-Vinc-Assertion": "bad"})
    assert status == 401
    lines = _lines(capsys)
    assert lines and all("owner=" not in l and "channel=" not in l for l in lines)
    _assert_no_person(lines)


def test_every_tagged_line_has_a_channel():
    class H:
        log_request = hs._Handler.log_request
        requestline = "POST /mcp HTTP/1.1"

        def __init__(self):
            self.lines = []

        def log_message(self, fmt, *args):
            self.lines.append(fmt % args)

    h = H()
    for channel in ("agent", "web", None):
        h._owner_tag, h._channel = "abc123def456", channel
        h.log_request(200, "-")
    assert len(h.lines) == 3
    assert all(" channel=agent" in l or " channel=web" in l for l in h.lines)
    h.log_request(200, "-")
    assert len(h.lines) == 3


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "1"}}}
MCP_ACCEPT = "application/json, text/event-stream"


def test_actor_tag_is_monthly_keyed_and_per_member(monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    jan, jan2, feb = 1768000000, 1769000000, 1771000000
    a = hs._actor_tag(f"user:{PERSON}", TEAM, jan)
    assert re.fullmatch(r"[0-9a-f]{12}", a)
    assert hs._actor_tag(f"user:{PERSON}", TEAM, jan2) == a
    assert hs._actor_tag(f"user:{PERSON}", TEAM, feb) != a
    assert hs._actor_tag(f"user:{OTHER}", TEAM, jan) != a
    key = hmac.new(SECRET.encode(), b"2026-01", hashlib.sha256).digest()
    assert a == hmac.new(key, f"user:{PERSON}".encode(), hashlib.sha256).hexdigest()[:12]
    assert a not in _plain_hashes(PERSON)
    assert hs._actor_tag(TEAM, TEAM, jan) is None
    assert hs._actor_tag(f"user:{PERSON}", f"user:{PERSON}", jan) is None
    assert hs._actor_tag(f"user:{PERSON}", None, jan) is None


@pytest.mark.parametrize("value", [None, ""])
def test_missing_secret_logs_no_actor(hub, capsys, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("VINC_ACTOR_TAG_SECRET", raising=False)
    else:
        monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", value)
    assert hs._actor_tag(f"user:{PERSON}", TEAM) is None
    assert _post(hub + "/mcp", INIT, {"Authorization": "Bearer tok", "Accept": MCP_ACCEPT}) == 200
    args = {}
    assert _post(hub + "/internal/graph-owner", args, {"X-Vinc-Assertion": _signed(args)}) == 200
    lines = _lines(capsys)
    assert len([l for l in lines if " owner=" in l]) == 2
    assert all("actor=" not in l for l in lines)
    _assert_no_person(lines)


def test_team_agent_request_tags_the_member(hub, capsys, monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    assert _post(hub + "/mcp", INIT, {"Authorization": "Bearer team", "Accept": MCP_ACCEPT}) == 200
    lines = _lines(capsys)
    tagged = [l for l in lines if " owner=" in l]
    assert len(tagged) == 1
    assert tagged[0].endswith(
        f"owner={hs._owner_tag(TEAM)} channel=agent actor={hs._actor_tag('user:' + OTHER, TEAM)} client=t tool=-")
    _assert_no_person(lines)


def test_team_web_request_tags_the_acting_member(hub, capsys, monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    args = {}
    claims = {"typ": "proxy-team", "graph_owner": TEAM, "role": "viewer"}
    assert _post(hub + "/internal/graph-owner", args, {"X-Vinc-Assertion": _signed(args, **claims)}) == 200
    lines = _lines(capsys)
    tagged = [l for l in lines if " owner=" in l]
    assert len(tagged) == 1
    assert tagged[0].endswith(
        f"owner={hs._owner_tag(TEAM)} channel=web actor={hs._actor_tag('user:' + PERSON, TEAM)}")
    _assert_no_person(lines)


def test_personal_space_lines_carry_no_actor(hub, capsys, monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    assert _post(hub + "/mcp", INIT, {"Authorization": "Bearer tok", "Accept": MCP_ACCEPT}) == 200
    args = {}
    assert _post(hub + "/internal/graph-owner", args, {"X-Vinc-Assertion": _signed(args)}) == 200
    lines = _lines(capsys)
    tagged = [l for l in lines if " owner=" in l]
    assert len(tagged) == 2
    assert all(l.endswith(f"owner={hs._owner_tag('user:' + PERSON)} channel=agent client=t tool=-")
               or l.endswith(f"owner={hs._owner_tag('user:' + PERSON)} channel=web") for l in tagged)
    assert all("actor=" not in l for l in lines)
    _assert_no_person(lines)


def test_roster_cannot_attribute_team_lines(hub, capsys, monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    team_claims = {"typ": "proxy-team", "graph_owner": TEAM, "role": "viewer"}
    for claims in ({}, team_claims):
        args = {}
        assert _post(hub + "/internal/graph-owner", args, {"X-Vinc-Assertion": _signed(args, **claims)}) == 200
    assert _post(hub + "/mcp", INIT, {"Authorization": "Bearer tok", "Accept": MCP_ACCEPT}) == 200
    lines = _lines(capsys)
    roster = {hs._owner_tag(f"user:{p}"): f"user:{p}" for p in (PERSON, OTHER)}
    known = {}
    for line in lines:
        owner = re.search(r" owner=([0-9a-f]{12})", line)
        actor = re.search(r" actor=([0-9a-f]{12})", line)
        if owner and actor and owner.group(1) in roster:
            known[actor.group(1)] = roster[owner.group(1)]
    team_actors = [re.search(r" actor=([0-9a-f]{12})", l).group(1)
                   for l in lines if f"owner={hs._owner_tag(TEAM)}" in l]
    assert team_actors
    assert not known
    assert all(a not in known for a in team_actors)


def test_keep_alive_does_not_carry_the_actor(hub, capsys, monkeypatch):
    monkeypatch.setenv("VINC_ACTOR_TAG_SECRET", SECRET)
    host, port = hub[len("http://"):].split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        body = json.dumps(INIT).encode()
        conn.request("POST", "/mcp", body=body, headers={
            "Authorization": "Bearer team", "Accept": MCP_ACCEPT, "Content-Type": "application/json"})
        first = conn.getresponse()
        first.read()
        assert first.status == 200
        conn.request("POST", "/internal/graph-owner", body=b"{}", headers={
            "X-Vinc-Assertion": "bad", "Content-Type": "application/json"})
        second = conn.getresponse()
        second.read()
        assert second.status == 401
    finally:
        conn.close()
    lines = _lines(capsys)
    assert len(lines) == 2
    assert " actor=" in lines[0]
    assert "actor=" not in lines[1] and "owner=" not in lines[1]
    _assert_no_person(lines)
