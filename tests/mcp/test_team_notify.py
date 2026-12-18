from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import threading
import time
import uuid

import pytest

from vinc_mcp import edverify as ev, events, http_server as hs, team_notify as tn

TEAM_ID = "0198c0de-1111-7222-8333-444455556666"
TEAM = "team:" + TEAM_ID
SECRET_RAW = b"s" * 32
SECRET = "whsec_" + base64.b64encode(SECRET_RAW).decode()
ACCT_SEED = bytes((i * 7 + 3) & 0xFF for i in range(32))
LEAK = "ghp_abcdefghijklmnopqrstu"

DISCORD = {"id": "ch_discord", "kind": "discord", "name": "Ops",
           "url": "https://discord.com/api/webhooks/1/abc", "secret": None,
           "events": list(tn.KINDS), "hide_titles": False, "locale": "ko", "state": "active"}
SLACK = {"id": "ch_slack", "kind": "slack", "name": "Team",
         "url": "https://hooks.slack.com/services/T/B/x", "secret": None,
         "events": list(tn.KINDS), "hide_titles": False, "locale": "en", "state": "active"}
HOOK = {"id": "ch_hook", "kind": "webhook", "name": "CI",
        "url": "https://hooks.example.com/vinc", "secret": SECRET,
        "events": list(tn.KINDS), "hide_titles": False, "locale": "en", "state": "failing"}


def ev_of(name, eid="evt_a", **data):
    base = {"run.person_required": {"run": "episode:run-1", "role": "concept:agent-maker",
                                    "title": "Ship it", "actions": ["merge"],
                                    "ended_at": "2026-11-20T03:00:00Z"},
            "run.waiting": {"run": "episode:run-1", "role": "concept:agent-maker", "space": TEAM,
                            "title": "Ship it", "ask": 1, "asked_at": "2026-11-20T04:00:00Z",
                            "expires_at": "2026-11-20T05:20:00Z"},
            "run.blocked": {"run": "episode:run-1", "role": "concept:agent-maker",
                            "title": "Ship it", "checks": ["action_never:merge"], "ended": False,
                            "at": "2026-11-20T03:00:00Z"},
            "decision.recorded": {"decision": "decision:policy-x", "title": "Policy X",
                                  "about": ["concept:a"], "is_policy": True,
                                  "valid_from": "2026-11-20",
                                  "created": "2026-11-20T03:00:00.000Z"}}[name]
    return {"eventId": eid, "name": name, "timestamp": "2026-11-20T03:00:00.000Z",
            "data": {**base, **data}, "_pos": ["n", 7]}


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Sender:
    def __init__(self):
        self.sent: list[tuple[str, dict, bytes]] = []
        self.answers: list = []
        self.echo = True

    def send(self, url, headers, body):
        self.sent.append((url, headers, body))
        answer = self.answers.pop(0) if self.answers else (204, {})
        if isinstance(answer, Exception):
            raise answer
        if len(answer) == 3:
            return answer
        payload = json.loads(body)
        if payload.get("type") == "verification" and self.echo:
            return 200, {}, json.dumps({"challenge": payload["challenge"]}).encode()
        return answer[0], answer[1], b""

    def bodies(self):
        return [json.loads(b) for _, _, b in self.sent]


class Account:
    def __init__(self, channels):
        self.channels = channels
        self.paused: list[dict] = []
        self.calls: list[tuple[str, str, dict]] = []

    def __call__(self, path, typ, payload):
        self.calls.append((path, typ, payload))
        if path == tn.CHANNELS_PATH:
            if payload.get("channel_id"):
                one = [c for c in self.channels + self.paused if c["id"] == payload["channel_id"]]
                return {"team": payload["team"], "channels": one, "etag": "e2"}
            return {"team": payload["team"], "channels": self.channels, "etag": "e1"}
        return {"ok": True}

    def reports(self):
        return [p for path, _, p in self.calls if path == tn.REPORT_PATH]


class Bridge:
    def __init__(self):
        self.page: list[dict] = []
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, dict(params or {})))
        if path == "/events":
            if "since" not in (params or {}):
                return {"executed": True, "events": [], "cursor": "5.0"}
            page, self.page = self.page, []
            return {"executed": True, "events": page, "cursor": "9.0"}
        return {"executed": True, "owners": {TEAM: {}, "user:x": {}}}


@pytest.fixture()
def rig(monkeypatch):
    monkeypatch.setenv(tn.SWITCH_ENV, "on")
    monkeypatch.delenv(tn.TEAMS_ENV, raising=False)
    monkeypatch.delenv(tn.APP_URL_ENV, raising=False)
    clock, sender, bridge = Clock(), Sender(), Bridge()
    account = Account([DISCORD])
    notifier = tn.Notifier(bridge, sender=sender, clock=clock, account=account, tick_s=3600,
                           wall=lambda: 1_763_000_000.0)
    return notifier, sender, account, bridge, clock


def prime(rig, *evs):
    notifier, _, _, bridge, _ = rig
    notifier.tick()
    bridge.page = list(evs)
    return notifier.tick()


@pytest.mark.parametrize("name", tn.KINDS)
def test_each_event_reaches_a_discord_channel_in_its_locale(rig, name):
    _, sender, account, _, _ = rig
    stats = prime(rig, ev_of(name))
    assert stats["delivered"] == 1
    body = sender.bodies()[0]
    assert body["allowed_mentions"] == {"parse": []}
    assert body["content"].startswith("[Vinc] ")
    assert {"run.person_required": "기다려요", "run.waiting": "먼저 물어요",
            "run.blocked": "막혔어요", "decision.recorded": "결정이 기록됐어요"}[name] in body["content"]
    assert "space=0198c0de-1111-7222-8333-444455556666" in body["embeds"][0]["url"]
    assert account.reports()[-1]["outcome"] == "delivered"
    assert account.reports()[-1]["channel_id"] == "ch_discord"


def test_slack_body_is_text_and_blocks_in_english(rig):
    notifier, sender, account, _, _ = rig
    account.channels = [SLACK]
    prime(rig, ev_of("run.waiting"))
    body = sender.bodies()[0]
    assert body["text"] == "[Vinc] agent-maker asks first (expires 05:20 UTC)."
    assert [b["type"] for b in body["blocks"]] == ["section", "context", "context"]
    assert "|Answer →>" in body["blocks"][-1]["elements"][0]["text"]
    assert sender.sent[0][0] == SLACK["url"]


def test_generic_webhook_is_signed_with_the_channel_header(rig):
    _, sender, account, _, clock = rig
    account.channels = [HOOK]
    prime(rig, ev_of("run.blocked", eid="evt_b"))
    url, headers, raw = sender.sent[0]
    body = json.loads(raw)
    assert set(body) == {"type", "eventId", "name", "timestamp", "space", "link", "data"}
    assert body["type"] == "event" and body["eventId"] == "evt_b" and body["space"] == TEAM
    assert headers["X-Vinc-Channel-Id"] == "ch_hook" and headers["webhook-id"] == "evt_b"
    assert "X-MCP-Subscription-Id" not in headers
    mac = hmac.new(SECRET_RAW, f"evt_b.{headers['webhook-timestamp']}.".encode() + raw,
                   hashlib.sha256).digest()
    assert headers["webhook-signature"] == "v1," + base64.b64encode(mac).decode()


def test_titles_are_masked_cut_and_hidden(rig):
    notifier, sender, account, _, _ = rig
    long_title = f"Deploy with {LEAK} " + "x" * 300
    account.channels = [HOOK, {**SLACK, "hide_titles": True}]
    prime(rig, ev_of("run.person_required", title=long_title))
    hook, slack = sender.bodies()
    assert LEAK not in json.dumps(hook) and LEAK not in json.dumps(slack)
    assert len(hook["data"]["title"]) == tn.TITLE_MAX
    assert slack["blocks"][1]["type"] == "context" and "Deploy" not in json.dumps(slack)
    assert set(hook["data"]) == {"run", "role", "title", "actions", "ended_at"}


def test_a_404_from_discord_pauses_the_channel_without_retry(rig):
    notifier, sender, account, bridge, clock = rig
    sender.answers = [(404, {})]
    stats = prime(rig, ev_of("run.blocked", eid="evt_1"), ev_of("run.waiting", eid="evt_2"))
    assert stats["paused"] == 1 and len(sender.sent) == 1
    assert account.reports()[-1] == {"team": TEAM_ID, "channel_id": "ch_discord", "event_id": "evt_1",
                                     "outcome": "paused", "category": "http_4xx",
                                     "http_status": 404, "at": events._iso(clock.t)}
    clock.t += 400
    bridge.page = [ev_of("run.blocked", eid="evt_3")]
    notifier.tick()
    assert len(sender.sent) == 1


def test_a_429_waits_for_retry_after_capped_at_300_seconds(rig):
    notifier, sender, account, _, clock = rig
    sender.answers = [(429, {"retry-after": "9999"}), (204, {})]
    stats = prime(rig, ev_of("run.waiting"))
    assert stats["retrying"] == 1
    assert account.reports()[-1]["outcome"] == "retrying"
    assert account.reports()[-1]["category"] == "rate_limited"
    clock.t += 299
    notifier.tick()
    assert len(sender.sent) == 1
    clock.t += 1
    assert notifier.tick()["delivered"] == 1
    assert account.reports()[-1]["outcome"] == "delivered"


def test_retry_after_seconds_follow_the_header():
    assert tn.retry_after({"retry-after": "12"}, 5) == 12
    assert tn.retry_after({}, 30) == 30
    assert tn.retry_after({"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}, 5) == 5


def test_5xx_retries_five_times_then_drops_and_three_drops_pause(rig):
    notifier, sender, account, bridge, clock = rig
    sender.answers = [(503, {})] * 15
    prime(rig, ev_of("run.blocked", eid="e1"), ev_of("run.blocked", eid="e2"),
          ev_of("run.blocked", eid="e3"))
    for _ in range(6):
        clock.t += 301
        notifier.tick()
    outcomes = [(r["event_id"], r["outcome"]) for r in account.reports()]
    assert outcomes.count(("e1", "dropped")) == 1
    assert ("e3", "paused") in outcomes
    assert len(sender.sent) == 15


def test_a_private_address_is_refused_by_the_real_sender(rig):
    notifier, _, account, _, _ = rig
    notifier.sender = events.Sender(resolver=lambda *a, **k: [(2, 1, 6, "", ("10.0.0.5", 443))])
    out = notifier.test(TEAM, "ch_discord")
    assert out == {"outcome": "dropped", "category": "connection_refused", "http_status": None}


def test_the_test_send_reports_its_outcome_and_unpauses(rig):
    notifier, sender, account, _, _ = rig
    sender.answers = [(404, {}), (200, {})]
    assert notifier.test(TEAM, "ch_discord") == {"outcome": "paused", "category": "http_4xx",
                                                 "http_status": 404}
    assert notifier.status(TEAM)["failing"] == 1
    assert notifier.test(TEAM, "ch_discord") == {"outcome": "delivered", "category": None,
                                                 "http_status": 200}
    assert notifier.status(TEAM) == {"kind": "notify.status", "executed": True, "on": True,
                                     "channels": 1, "failing": 0}
    assert "테스트 알림" in sender.bodies()[-1]["content"]
    with pytest.raises(LookupError):
        notifier.test(TEAM, "ch_missing")
    for _ in range(4):
        notifier.test(TEAM, "ch_discord")
    assert notifier.test(TEAM, "ch_discord")["category"] == "rate_limited"


def test_channels_are_cached_for_60_seconds_and_invalidate_drops_the_cache(rig):
    notifier, _, account, _, clock = rig
    notifier.channels(TEAM)
    notifier.channels(TEAM)
    clock.t += 59
    notifier.channels(TEAM)
    count = lambda: sum(1 for p, _, _ in account.calls if p == tn.CHANNELS_PATH)
    assert count() == 1
    clock.t += 1
    notifier.channels(TEAM)
    assert count() == 2
    notifier.invalidate(TEAM)
    notifier.channels(TEAM)
    assert count() == 3
    assert account.calls[0] == (tn.CHANNELS_PATH, tn.CHANNELS_TYP, {"team": TEAM_ID})


def test_paused_or_malformed_channels_are_never_sent(rig):
    notifier, sender, account, _, _ = rig
    account.channels = [{**DISCORD, "state": "paused"}, {**HOOK, "secret": None},
                        {**SLACK, "url": "http://hooks.slack.com/x"}]
    prime(rig, ev_of("run.blocked"))
    assert sender.sent == []


def test_switch_off_sends_nothing_and_opens_no_webhook_runtime(rig, monkeypatch):
    notifier, sender, account, bridge, _ = rig
    monkeypatch.setenv(tn.SWITCH_ENV, "off")
    assert prime(rig, ev_of("run.blocked"))["delivered"] == 0
    assert sender.sent == [] and account.calls == [] and bridge.calls == []
    assert notifier.status(TEAM)["on"] is False
    monkeypatch.setenv(tn.SWITCH_ENV, "on")
    monkeypatch.delenv("VINC_EVENTS_WEBHOOK", raising=False)
    app = hs.MCPHTTPApp(Bridge(), static_token="t")
    assert app.notifier is not None and app._dispatcher.events is None
    app.notifier.stop()
    monkeypatch.delenv(tn.SWITCH_ENV)
    assert hs.MCPHTTPApp(Bridge(), static_token="t").notifier is None


def test_the_team_allowlist_limits_which_teams_are_read(rig, monkeypatch):
    notifier, _, _, bridge, _ = rig
    other = "team:0198c0de-9999-7222-8333-444455556666"
    monkeypatch.setenv(tn.TEAMS_ENV, other)
    assert notifier.known_teams() == [other]
    monkeypatch.setenv(tn.TEAMS_ENV, "all")
    assert notifier.known_teams() == [TEAM]


def _sign(claims: dict, raw: bytes) -> str:
    now = int(time.time())
    bh = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()
    return ev.sign_assertion(ACCT_SEED, {"iss": "account", "aud": "mcp", "iat": now,
                                         "exp": now + 120, "bh": bh, "jti": uuid.uuid4().hex,
                                         **claims})


@pytest.fixture()
def hub(rig, monkeypatch):
    notifier = rig[0]
    app = hs.MCPHTTPApp(Bridge(), static_token="t",
                        account_public=ev.secret_to_public(ACCT_SEED))
    if app.notifier is not None:
        app.notifier.stop()
    app.notifier = notifier
    httpd = hs.make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def post(route, payload, typ):
        raw = json.dumps(payload).encode()
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        try:
            conn.request("POST", route, body=raw, headers={
                "Content-Type": "application/json",
                "X-Vinc-Assertion": _sign({"typ": typ}, raw)})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"{}")
        finally:
            conn.close()
    try:
        yield post, rig
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_the_test_route_sends_one_message_and_answers_the_outcome(hub):
    post, (notifier, sender, account, _, _) = hub
    status, body = post("/internal/notify/test", {"team": TEAM_ID, "channel_id": "ch_discord"},
                        "notify-test")
    assert (status, body) == (200, {"status": "ok", "outcome": "delivered", "category": None,
                                    "http_status": 204})
    assert len(sender.sent) == 1
    assert post("/internal/notify/test", {"team": TEAM, "channel_id": "ch_nope"},
                "notify-test")[0] == 404
    assert post("/internal/notify/test", {"team": TEAM, "channel_id": "ch_discord"},
                "notify-invalidate")[0] == 401
    assert post("/internal/notify/test", {"team": "user:x", "channel_id": "ch_discord"},
                "notify-test")[0] == 400


def test_the_invalidate_route_drops_the_cache(hub):
    post, (notifier, _, account, _, _) = hub
    notifier.channels(TEAM)
    assert post("/internal/notify/invalidate", {"team": TEAM_ID}, "notify-invalidate") == (
        200, {"status": "ok", "team": TEAM})
    notifier.channels(TEAM)
    assert sum(1 for p, _, _ in account.calls if p == tn.CHANNELS_PATH) == 2


def test_both_routes_answer_off_when_the_switch_is_off(hub, monkeypatch):
    post, (_, sender, account, _, _) = hub
    monkeypatch.setenv(tn.SWITCH_ENV, "off")
    off = (503, {"status": "off", "error": "team_notify_off"})
    assert post("/internal/notify/test", {"team": TEAM, "channel_id": "ch_discord"},
                "notify-test") == off
    assert post("/internal/notify/invalidate", {"team": TEAM}, "notify-invalidate") == off
    assert sender.sent == [] and account.calls == []


def test_the_app_status_op_answers_through_the_team_proxy(hub, monkeypatch):
    post, (notifier, _, _, _, _) = hub
    raw = b"{}"
    app = hs.MCPHTTPApp(Bridge(), static_token="t", account_public=ev.secret_to_public(ACCT_SEED))
    if app.notifier is not None:
        app.notifier.stop()
    app.notifier = notifier
    claims = {"typ": "proxy-team", "sub": "u1", "op": "notify-status", "graph_owner": TEAM,
              "role": "viewer"}
    assert app.graph_owner_request(_sign(claims, raw), {}, raw_body=raw) == {
        "kind": "notify.status", "executed": True, "on": True, "channels": 1, "failing": 0}
    monkeypatch.setenv(tn.SWITCH_ENV, "off")
    assert app.graph_owner_request(_sign(claims, raw), {}, raw_body=raw)["on"] is False


def test_the_test_send_reaches_a_paused_channel_by_id_and_unpauses_it(rig):
    notifier, sender, account, _, _ = rig
    account.channels = []
    account.paused = [{**SLACK, "state": "paused"}]
    assert notifier.test(TEAM, "ch_slack") == {"outcome": "delivered", "category": None,
                                               "http_status": 204}
    assert account.calls[-1] == (tn.CHANNELS_PATH, tn.CHANNELS_TYP,
                                 {"team": TEAM_ID, "channel_id": "ch_slack"})
    assert notifier.channels(TEAM) == []
    assert len(sender.sent) == 1


def test_team_ids_arrive_bare_or_as_graph_owners():
    assert tn.parse_request(b'{"team":"0198C0DE-1111-7222-8333-444455556666"}',
                            with_channel=False) == (TEAM, "")
    assert tn.parse_request(('{"team":"%s","channel_id":"c1"}' % TEAM).encode(),
                            with_channel=True) == (TEAM, "c1")
    with pytest.raises(ValueError):
        tn.parse_request(b'{"team":"user:x"}', with_channel=False)


def test_slack_fallback_text_is_escaped_like_the_blocks():
    body = tn.slack_body("decision.recorded", {"decision": "decision:x", "title": "<!channel> & hi"},
                         "https://x/", "en")
    assert "<!channel>" not in body["text"]
    assert body["text"] == "[Vinc] A decision was recorded: &lt;!channel&gt; &amp; hi."


def test_a_webhook_test_is_a_signed_challenge_the_receiver_must_echo(rig):
    notifier, sender, account, _, _ = rig
    account.channels = [HOOK]
    assert notifier.test(TEAM, "ch_hook") == {"outcome": "delivered", "category": None,
                                              "http_status": 200}
    _, headers, raw = sender.sent[-1]
    body = json.loads(raw)
    assert set(body) == {"type", "challenge"} and body["type"] == "verification"
    assert headers["webhook-id"].startswith("msg_verification_")
    assert headers["X-Vinc-Channel-Id"] == "ch_hook"
    mac = hmac.new(SECRET_RAW, f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode()
                   + raw, hashlib.sha256).digest()
    assert headers["webhook-signature"] == "v1," + base64.b64encode(mac).decode()
    sender.echo = False
    assert notifier.test(TEAM, "ch_hook") == {"outcome": "dropped", "category": "challenge_failed",
                                              "http_status": 204}
    sender.answers = [(200, {}, b'{"challenge":"wrong"}'), (500, {}, b"")]
    assert notifier.test(TEAM, "ch_hook")["category"] == "challenge_failed"
    assert notifier.test(TEAM, "ch_hook") == {"outcome": "dropped", "category": "http_5xx",
                                              "http_status": 500}


def test_events_from_before_this_process_took_the_team_are_not_sent(rig):
    notifier, sender, _, _, _ = rig
    prime(rig, ev_of("decision.recorded", eid="old", created="2025-01-01T00:00:00.000Z"),
          ev_of("run.blocked", eid="new", at="2026-11-20T03:00:00Z"),
          ev_of("run.waiting", eid="nostamp", asked_at=""))
    assert len(sender.sent) == 1 and "막혔어요" in sender.bodies()[0]["content"]


def test_a_channel_that_leaves_and_returns_keeps_its_ledger(rig):
    notifier, sender, account, bridge, clock = rig
    prime(rig, ev_of("run.blocked", eid="evt_same"))
    account.channels = []
    clock.t += 61
    notifier.tick()
    account.channels = [DISCORD]
    clock.t += 61
    bridge.page = [ev_of("run.blocked", eid="evt_same")]
    notifier.tick()
    assert len(sender.sent) == 1
