# -*- coding: utf-8 -*-
from __future__ import annotations

import collections
import datetime
import hmac
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

from store.envflag import truthy

from . import account_link, events
from .role_output_gate import mask_secrets

SWITCH_ENV = "VINC_TEAM_NOTIFY"
TEAMS_ENV = "VINC_TEAM_NOTIFY_TEAMS"
APP_URL_ENV = "VINC_TEAM_NOTIFY_APP_URL"
DEFAULT_APP_URL = "https://vincs.io/app/"

KINDS = ("run.person_required", "run.waiting", "run.blocked", "decision.recorded")
TEST_EVENT = "notify.test"
CHANNEL_KINDS = ("discord", "slack", "webhook")
SENDING_STATES = ("active", "failing")

CHANNELS_PATH = "/internal/notify/channels"
REPORT_PATH = "/internal/notify/report"
CHANNELS_TYP = "notify-channels"
REPORT_TYP = "notify-report"
TEST_TYP = "notify-test"
INVALIDATE_TYP = "notify-invalidate"

CACHE_S = 60.0
ACCOUNT_TIMEOUT_S = 4.0
TITLE_MAX = 120
LIST_MAX = 5
ITEM_MAX = 60
RETRY_AFTER_MAX = 300
QUEUE_MAX = 50
SENDS_PER_TICK = 10
PAUSE_AFTER_DROPS = 3
PAUSE_STATUSES = frozenset({401, 403, 404, 410})
DROP_STATUSES = frozenset({410, 413})
TEAM_SCAN_S = 600.0
HAPPENED_AT = {"run.person_required": "ended_at", "run.waiting": "asked_at",
               "run.blocked": "at", "decision.recorded": "created"}
PAGE_LIMIT = 200
CHANNELS_MAX = 10

TEAM_RE = re.compile(
    r"team:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_CHANNEL_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,80}")

_TEXT = {
    "ko": {
        "run.person_required": "[Vinc] {role} 가 사람의 행동을 기다려요: {items}.",
        "run.waiting": "[Vinc] {role} 가 먼저 물어요 ({expires} 에 만료).",
        "run.blocked": "[Vinc] {role} 의 실행이 규칙에 막혔어요: {items}.",
        "decision.recorded": "[Vinc] 결정이 기록됐어요: {title}.",
        TEST_EVENT: "[Vinc] 테스트 알림이에요. 이 채널로 팀 알림이 와요.",
        "agent": "에이전트",
        "open_run": "실행 보기", "answer": "답하기", "open": "보기",
    },
    "en": {
        "run.person_required": "[Vinc] {role} is waiting for a person to act: {items}.",
        "run.waiting": "[Vinc] {role} asks first (expires {expires}).",
        "run.blocked": "[Vinc] A run of {role} was blocked by a rule: {items}.",
        "decision.recorded": "[Vinc] A decision was recorded: {title}.",
        TEST_EVENT: "[Vinc] This is a test notification. Team notifications arrive in this channel.",
        "agent": "an agent",
        "open_run": "Open run", "answer": "Answer", "open": "Open",
    },
}
_LINK_LABEL = {"run.person_required": "open_run", "run.waiting": "answer",
               "run.blocked": "open_run", "decision.recorded": "open", TEST_EVENT: "open"}


def enabled() -> bool:
    return truthy(os.environ.get(SWITCH_ENV))


def graph_owner(team) -> str | None:
    text = str(team or "").strip().lower()
    if TEAM_RE.fullmatch(text):
        return text
    return "team:" + text if _UUID_RE.fullmatch(text) else None


def team_id(owner: str) -> str:
    return owner[len("team:"):] if owner.startswith("team:") else owner


def allowed_teams() -> frozenset[str] | None:
    raw = os.environ.get(TEAMS_ENV) or ""
    teams = {graph_owner(t) for t in raw.split(",")} - {None}
    return frozenset(teams) or None


def clean_title(value, hide: bool) -> str:
    if hide:
        return ""
    return mask_secrets(str(value or "")).strip()[:TITLE_MAX]


def _items(values) -> list[str]:
    out = []
    for v in values or []:
        if isinstance(v, str) and v.strip():
            out.append(mask_secrets(v.strip())[:ITEM_MAX])
    return out[:LIST_MAX]


def _role_name(role: str, locale: str) -> str:
    text = str(role or "")
    if text.startswith("concept:"):
        text = text[len("concept:"):]
    return text or _TEXT[locale]["agent"]


def _clock_text(stamp: str) -> str:
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return "?"
    return when.astimezone(datetime.timezone.utc).strftime("%H:%M UTC")


def safe_data(name: str, data: dict, hide: bool) -> dict:
    data = data if isinstance(data, dict) else {}
    title = clean_title(data.get("title"), hide)
    if name == "run.person_required":
        return {"run": str(data.get("run") or ""), "role": str(data.get("role") or ""),
                "title": title, "actions": _items(data.get("actions")),
                "ended_at": str(data.get("ended_at") or "")}
    if name == "run.waiting":
        return {"run": str(data.get("run") or ""), "role": str(data.get("role") or ""),
                "space": str(data.get("space") or ""), "title": title,
                "ask": data.get("ask") if isinstance(data.get("ask"), int) else 0,
                "asked_at": str(data.get("asked_at") or ""),
                "expires_at": str(data.get("expires_at") or "")}
    if name == "run.blocked":
        return {"run": str(data.get("run") or ""), "role": str(data.get("role") or ""),
                "title": title, "checks": _items(data.get("checks")),
                "ended": bool(data.get("ended")), "at": str(data.get("at") or "")}
    if name == "decision.recorded":
        return {"decision": str(data.get("decision") or ""), "title": title,
                "about": [a for a in data.get("about") or [] if isinstance(a, str)][:20],
                "is_policy": bool(data.get("is_policy")),
                "valid_from": str(data.get("valid_from") or "")}
    return {}


def app_link(team: str, data: dict) -> str:
    base = (os.environ.get(APP_URL_ENV) or DEFAULT_APP_URL).strip() or DEFAULT_APP_URL
    query = {"space": team[len("team:"):] if team.startswith("team:") else team}
    if data.get("run"):
        query["run"] = data["run"]
    elif data.get("decision"):
        query["node"] = data["decision"]
    return base + ("&" if "?" in base else "?") + urllib.parse.urlencode(query)


def sentence(name: str, data: dict, locale: str) -> str:
    text = _TEXT.get(locale) or _TEXT["en"]
    template = text.get(name) or text[TEST_EVENT]
    items = data.get("actions") or data.get("checks") or []
    title = data.get("title") or data.get("decision") or data.get("run") or ""
    return template.format(role=_role_name(data.get("role") or "", locale if locale in _TEXT else "en"),
                           items=", ".join(items) or "-", title=title,
                           expires=_clock_text(data.get("expires_at") or ""))


def link_label(name: str, locale: str) -> str:
    return (_TEXT.get(locale) or _TEXT["en"])[_LINK_LABEL.get(name, "open")]


def discord_body(name: str, data: dict, link: str, locale: str) -> dict:
    line = sentence(name, data, locale)
    embed = {"url": link, "description": f"[{link_label(name, locale)} →]({link})"}
    if data.get("title") and name != "decision.recorded":
        embed["title"] = data["title"]
    return {"content": line, "embeds": [embed], "allowed_mentions": {"parse": []}}


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_body(name: str, data: dict, link: str, locale: str) -> dict:
    line = sentence(name, data, locale)
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": _slack_escape(line)}}]
    if data.get("title") and name != "decision.recorded":
        blocks.append({"type": "context", "elements": [
            {"type": "plain_text", "text": data["title"], "emoji": False}]})
    blocks.append({"type": "context", "elements": [
        {"type": "mrkdwn", "text": f"<{link}|{_slack_escape(link_label(name, locale))} →>"}]})
    return {"text": _slack_escape(line), "blocks": blocks}


def webhook_body(event_id: str, name: str, timestamp: str, team: str, link: str,
                 data: dict) -> dict:
    return {"type": "event", "eventId": event_id, "name": name, "timestamp": timestamp,
            "space": team, "link": link, "data": data}


def webhook_headers(keys: list[bytes], event_id: str, channel_id: str, body: bytes,
                    now: float) -> dict:
    ts = int(now)
    return {"Content-Type": "application/json", "webhook-id": event_id,
            "webhook-timestamp": str(ts),
            "webhook-signature": events.signature_header(keys, event_id, ts, body),
            "X-Vinc-Channel-Id": channel_id, "User-Agent": "vinc-notify/1"}


def retry_after(headers: dict, fallback: int) -> int:
    raw = str((headers or {}).get("retry-after") or "").strip()
    try:
        wait = int(float(raw))
    except ValueError:
        return min(fallback, RETRY_AFTER_MAX)
    return max(1, min(wait, RETRY_AFTER_MAX))


@dataclass(frozen=True)
class Channel:
    id: str
    kind: str
    name: str
    url: str
    secret: bytes | None
    events: tuple
    hide_titles: bool
    locale: str
    state: str


def parse_channel(raw) -> Channel | None:
    if not isinstance(raw, dict):
        return None
    cid, kind, url = raw.get("id"), raw.get("kind"), raw.get("url")
    if not isinstance(cid, str) or not _CHANNEL_ID_RE.fullmatch(cid) or kind not in CHANNEL_KINDS:
        return None
    try:
        events.check_url(url)
    except events.EventsError:
        return None
    secret = None
    if kind == "webhook":
        try:
            secret = events.decode_secret(raw.get("secret"))
        except events.EventsError:
            return None
    names = tuple(n for n in KINDS if n in (raw.get("events") or []))
    locale = raw.get("locale") if raw.get("locale") in _TEXT else "en"
    return Channel(id=cid, kind=kind, name=str(raw.get("name") or "")[:80], url=url,
                   secret=secret, events=names, hide_titles=raw.get("hide_titles") is True,
                   locale=locale, state=str(raw.get("state") or "active"))


@dataclass
class Lane:
    url: str = ""
    keys: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    done: collections.OrderedDict = field(default_factory=collections.OrderedDict)
    drops: int = 0
    dropped_count: int = 0
    paused: bool = False
    tests: collections.deque = field(default_factory=collections.deque)

    def signing_keys(self, now: float) -> list[bytes]:
        self.keys = [(k, until) for k, until in self.keys if until is None or until > now]
        return [k for k, _ in self.keys]


def stamp_seconds(value) -> float | None:
    text = str(value or "").strip()
    try:
        moment = datetime.datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return moment.replace(tzinfo=datetime.timezone.utc).timestamp()


@dataclass
class Team:
    owner: str
    frontier: tuple | None = None
    since: float = 0.0
    channels: list = field(default_factory=list)
    fetched_at: float = -1.0
    etag: str = ""


class AccountUnavailable(Exception):
    pass


class Notifier:

    def __init__(self, bridge, *, sender: events.Sender | None = None, clock=time.time,
                 account=None, tick_s: float | None = None, wall=time.time):
        self.bridge = bridge
        self.wall = wall
        self.sender = sender or events.Sender()
        self.clock = clock
        self.account = account or _account_post
        self.tick_s = tick_s if tick_s is not None else events._env_int(
            "VINC_TEAM_NOTIFY_TICK_S", 20, 5, 600)
        self.teams: dict[str, Team] = {}
        self.lanes: dict[tuple, Lane] = {}
        self._scanned_at = -TEAM_SCAN_S
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _team(self, owner: str) -> Team:
        with self._lock:
            team = self.teams.get(owner)
            if team is None:
                team = self.teams[owner] = Team(owner=owner)
            return team

    def _lane(self, owner: str, ch: Channel, now: float) -> Lane:
        with self._lock:
            lane = self.lanes.setdefault((owner, ch.id), Lane())
            if lane.url != ch.url:
                lane.url, lane.paused, lane.drops = ch.url, False, 0
            if ch.secret is not None:
                current = lane.signing_keys(now)
                if ch.secret not in current:
                    lane.keys = [(k, now + events.ROTATION_GRACE_S) for k in current] + [
                        (ch.secret, None)]
            return lane

    def channels(self, owner: str, *, refresh: bool = False) -> list[Channel]:
        team = self._team(owner)
        now = self.clock()
        if not refresh and team.fetched_at >= 0 and now - team.fetched_at < CACHE_S:
            return list(team.channels)
        try:
            body = self.account(CHANNELS_PATH, CHANNELS_TYP, {"team": team_id(owner)})
        except Exception as exc:                       # noqa: BLE001 — 계정이 흔들려도 주기는 돈다
            print(f"[notify] channel list unavailable: {type(exc).__name__}", file=sys.stderr,
                  flush=True)
            if refresh:
                raise AccountUnavailable() from None
            return list(team.channels)
        raw = body.get("channels") if isinstance(body, dict) else None
        found = [c for c in (parse_channel(r) for r in raw or []) if c is not None]
        with self._lock:
            team.channels = found[:CHANNELS_MAX]
            team.fetched_at = now
            team.etag = str((body or {}).get("etag") or "")
            live = {c.id for c in team.channels}
            for key in [k for k in self.lanes if k[0] == owner and k[1] not in live]:
                self.lanes[key].pending.clear()
        return list(team.channels)

    def invalidate(self, owner: str) -> None:
        team = self._team(owner)
        with self._lock:
            team.fetched_at = -1.0

    def status(self, owner: str) -> dict:
        if not enabled():
            return {"kind": "notify.status", "executed": True, "on": False, "channels": None,
                    "failing": None}
        chans = self.channels(owner)
        with self._lock:
            failing = sum(1 for c in chans if c.state != "active"
                          or self.lanes.get((owner, c.id), Lane()).paused)
        return {"kind": "notify.status", "executed": True, "on": True, "channels": len(chans),
                "failing": failing}

    def known_teams(self) -> list[str]:
        allow = allowed_teams()
        if allow is not None:
            return sorted(allow)
        now = self.clock()
        if now - self._scanned_at >= TEAM_SCAN_S:
            self._scanned_at = now
            try:
                out = self.bridge.request("GET", "/owner-stats")
                owners = (out or {}).get("owners") or {}
                for owner in owners:
                    if isinstance(owner, str) and TEAM_RE.fullmatch(owner):
                        self._team(owner)
            except Exception as exc:                   # noqa: BLE001 — 다음 주기에 다시 본다
                print(f"[notify] team list unavailable: {type(exc).__name__}", file=sys.stderr,
                      flush=True)
        with self._lock:
            return sorted(self.teams)

    def _feed(self, owner: str, since: tuple | None, kinds: tuple) -> dict:
        params = {"owner": owner, "limit": PAGE_LIMIT, "kinds": ",".join(kinds)}
        if since is not None:
            params["since"] = events.format_cursor(since)
        out = self.bridge.request("GET", "/events", params=params)
        if not isinstance(out, dict) or out.get("executed") is not True:
            raise RuntimeError("event feed unavailable")
        return out

    def tick(self) -> dict:
        stats = {"teams": 0, "queued": 0, "delivered": 0, "retrying": 0, "dropped": 0,
                 "paused": 0}
        if not enabled() or (self.account is _account_post and account_link.hub_seed() is None):
            return stats
        for owner in self.known_teams():
            try:
                self._scan(owner, stats)
            except Exception as exc:                   # noqa: BLE001 — 한 팀이 나머지를 막지 않는다
                print(f"[notify] team scan failed: {type(exc).__name__}", file=sys.stderr,
                      flush=True)
        for (owner, cid), lane in list(self.lanes.items()):
            ch = next((c for c in self._team(owner).channels if c.id == cid), None)
            if ch is not None:
                self._deliver(owner, ch, lane, stats)
        return stats

    def _scan(self, owner: str, stats: dict) -> None:
        team = self._team(owner)
        now = self.clock()
        live = [c for c in self.channels(owner) if c.state in SENDING_STATES and c.events
                and not self._lane(owner, c, now).paused]
        if not live:
            team.frontier = None
            return
        kinds = tuple(k for k in KINDS if any(k in c.events for c in live))
        if team.frontier is None:
            team.since = float(math.floor(self.wall()))
            team.frontier = events.parse_cursor(self._feed(owner, None, kinds)["cursor"])
            return
        page = self._feed(owner, team.frontier, kinds)
        stats["teams"] += 1
        for ev in page.get("events") or []:
            happened = stamp_seconds((ev.get("data") or {}).get(HAPPENED_AT.get(ev.get("name"), "")))
            if happened is None or happened < team.since:
                continue
            for ch in live:
                if ev.get("name") in ch.events and self._enqueue(owner, ch, ev, now):
                    stats["queued"] += 1
        team.frontier = events.parse_cursor(page["cursor"])

    def _enqueue(self, owner: str, ch: Channel, ev: dict, now: float) -> bool:
        lane = self._lane(owner, ch, now)
        eid = ev.get("eventId")
        if not isinstance(eid, str) or eid in lane.done or any(
                p.event["eventId"] == eid for p in lane.pending):
            return False
        lane.pending.append(events.Pending(event=ev))
        while len(lane.pending) > QUEUE_MAX:
            old = lane.pending.pop(0)
            lane.dropped_count += 1
            self._remember(lane, old.event["eventId"])
            self._report(owner, ch.id, old.event["eventId"], "dropped", "queue_full", None, now)
        return True

    @staticmethod
    def _remember(lane: Lane, eid: str) -> None:
        lane.done[eid] = None
        while len(lane.done) > events.LEDGER_CAP:
            lane.done.popitem(last=False)

    def _deliver(self, owner: str, ch: Channel, lane: Lane, stats: dict) -> None:
        now = self.clock()
        sent = 0
        for item in list(lane.pending):
            if sent >= SENDS_PER_TICK or lane.paused:
                break
            if item.next_at > now:
                continue
            sent += 1
            outcome = self._attempt(owner, ch, lane, item, now)
            stats[outcome] += 1
            if outcome == "paused":
                break

    def render(self, owner: str, ch: Channel, event_id: str, name: str, timestamp: str,
               data: dict, now: float) -> tuple[dict, bytes]:
        safe = safe_data(name, data, ch.hide_titles)
        link = app_link(owner, safe)
        if ch.kind == "discord":
            payload = discord_body(name, safe, link, ch.locale)
        elif ch.kind == "slack":
            payload = slack_body(name, safe, link, ch.locale)
        else:
            payload = webhook_body(event_id, name, timestamp, owner, link, safe)
        body = events.canonical(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "vinc-notify/1"}
        if ch.kind == "webhook":
            headers = webhook_headers(self._lane(owner, ch, now).signing_keys(now), event_id,
                                      ch.id, body, now)
        return headers, body

    def _send(self, owner: str, ch: Channel, event_id: str, name: str, timestamp: str,
              data: dict, now: float) -> tuple[int | None, dict, str | None]:
        headers, body = self.render(owner, ch, event_id, name, timestamp, data, now)
        try:
            status, got, _ = self.sender.send(ch.url, headers, body)
        except events.CallbackFailure as exc:
            return None, {}, exc.category
        except events.EventsError:
            return None, {}, "connection_refused"
        category = events.status_category(status)
        if status == 429:
            category = "rate_limited"
        return status, got, category

    def _attempt(self, owner: str, ch: Channel, lane: Lane, item, now: float) -> str:
        ev = item.event
        eid = ev["eventId"]
        status, got, category = self._send(owner, ch, eid, ev["name"],
                                           str(ev.get("timestamp") or ""), ev.get("data") or {},
                                           now)
        if category is None:
            lane.drops = 0
            self._finish(lane, item)
            self._report(owner, ch.id, eid, "delivered", None, status, now)
            return "delivered"
        if ch.kind in ("discord", "slack") and status in PAUSE_STATUSES:
            self._pause(owner, ch, lane, eid, category, status, now)
            return "paused"
        if status in DROP_STATUSES:
            return self._drop(owner, ch, lane, item, category, status, now)
        item.attempts += 1
        if item.attempts > len(events.RETRY_DELAYS):
            return self._drop(owner, ch, lane, item, category, status, now)
        delay = events.RETRY_DELAYS[item.attempts - 1]
        if status == 429:
            delay = retry_after(got, delay)
        item.next_at = now + delay
        if item.attempts == 1:
            self._report(owner, ch.id, eid, "retrying", category, status, now)
        return "retrying"

    def _finish(self, lane: Lane, item) -> None:
        if item in lane.pending:
            lane.pending.remove(item)
        self._remember(lane, item.event["eventId"])

    def _drop(self, owner, ch, lane, item, category, status, now) -> str:
        self._finish(lane, item)
        lane.drops += 1
        lane.dropped_count += 1
        self._report(owner, ch.id, item.event["eventId"], "dropped", category, status, now)
        if lane.drops >= PAUSE_AFTER_DROPS:
            self._pause(owner, ch, lane, item.event["eventId"], category, status, now)
            return "paused"
        return "dropped"

    def _pause(self, owner, ch, lane, eid, category, status, now) -> None:
        lane.paused = True
        for item in list(lane.pending):
            self._finish(lane, item)
        self._report(owner, ch.id, eid, "paused", category, status, now)

    def _report(self, owner: str, cid: str, eid: str, outcome: str, category: str | None,
                status: int | None, now: float) -> None:
        body = {"team": team_id(owner), "channel_id": cid, "event_id": eid, "outcome": outcome,
                "category": category, "http_status": status, "at": events._iso(now)}
        try:
            self.account(REPORT_PATH, REPORT_TYP, body)
        except Exception as exc:                       # noqa: BLE001 — 보고는 부가물이다
            print(f"[notify] report not delivered: {type(exc).__name__}", file=sys.stderr,
                  flush=True)

    def test(self, owner: str, channel_id: str) -> dict:
        try:
            body = self.account(CHANNELS_PATH, CHANNELS_TYP,
                                {"team": team_id(owner), "channel_id": channel_id})
        except Exception as exc:                       # noqa: BLE001 — 답은 범주 하나다
            print(f"[notify] test channel unavailable: {type(exc).__name__}", file=sys.stderr,
                  flush=True)
            return {"outcome": "dropped", "category": "account_unavailable", "http_status": None}
        raw = body.get("channels") if isinstance(body, dict) else None
        ch = next((c for c in (parse_channel(r) for r in raw or [])
                   if c is not None and c.id == channel_id), None)
        if ch is None:
            raise LookupError("no such channel in this team")
        self.invalidate(owner)
        now = self.clock()
        lane = self._lane(owner, ch, now)
        with self._lock:
            while lane.tests and lane.tests[0] <= now - 60:
                lane.tests.popleft()
            if len(lane.tests) >= events.CHALLENGES_PER_MIN:
                return {"outcome": "dropped", "category": "rate_limited", "http_status": None}
            lane.tests.append(now)
        if ch.kind == "webhook":
            return self._challenge(owner, ch, lane, now)
        eid = "evt_test_" + secrets.token_hex(12)
        data = {"run": "", "title": ""}
        status, _, category = self._send(owner, ch, eid, TEST_EVENT, events._iso(now) or "",
                                         data, now)
        if category is None:
            lane.paused, lane.drops = False, 0
            return {"outcome": "delivered", "category": None, "http_status": status}
        if ch.kind in ("discord", "slack") and status in PAUSE_STATUSES:
            lane.paused = True
            return {"outcome": "paused", "category": category, "http_status": status}
        return {"outcome": "dropped", "category": category, "http_status": status}

    def _challenge(self, owner: str, ch: Channel, lane: Lane, now: float) -> dict:
        challenge = secrets.token_urlsafe(32)
        body = events.canonical({"type": "verification", "challenge": challenge}).encode("utf-8")
        headers = webhook_headers(lane.signing_keys(now), "msg_verification_" + secrets.token_hex(8),
                                  ch.id, body, now)
        try:
            status, _, data = self.sender.send(ch.url, headers, body)
        except events.CallbackFailure as exc:
            return {"outcome": "dropped", "category": exc.category, "http_status": None}
        except events.EventsError:
            return {"outcome": "dropped", "category": "connection_refused", "http_status": None}
        category = "rate_limited" if status == 429 else events.status_category(status)
        if category is None:
            try:
                echoed = json.loads(data.decode("utf-8")).get("challenge")
            except (ValueError, AttributeError, UnicodeDecodeError):
                echoed = None
            if not isinstance(echoed, str) or not hmac.compare_digest(echoed, challenge):
                category = "challenge_failed"
        if category is not None:
            return {"outcome": "dropped", "category": category, "http_status": status}
        lane.paused, lane.drops = False, 0
        return {"outcome": "delivered", "category": None, "http_status": status}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="vinc-team-notify",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.tick_s):
            try:
                self.tick()
            except Exception as exc:                   # noqa: BLE001 — 주기는 계속 돈다
                print(f"[notify] tick failed: {type(exc).__name__}", file=sys.stderr, flush=True)


def _account_post(path: str, typ: str, payload: dict):
    seed = account_link.hub_seed()
    if seed is None:
        raise AccountUnavailable()
    return account_link.post(seed, path, typ, account_link.encode(payload),
                             timeout=ACCOUNT_TIMEOUT_S).json()


def parse_request(raw: bytes | None, *, with_channel: bool) -> tuple[str, str]:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise ValueError("the body must be a JSON object") from None
    if not isinstance(body, dict):
        raise ValueError("the body must be a JSON object")
    team = graph_owner(body.get("team")) if isinstance(body.get("team"), str) else None
    if team is None:
        raise ValueError("team must be the team id")
    cid = body.get("channel_id")
    if with_channel and (not isinstance(cid, str) or not _CHANNEL_ID_RE.fullmatch(cid)):
        raise ValueError("channel_id is required")
    return team, cid if with_channel else ""
