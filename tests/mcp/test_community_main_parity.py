from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from vinc_mcp import account_link, community, community_tools, edverify, entitlement, hubhttp, toolcall, tools

FIXTURE = Path(__file__).parent / "fixtures" / "community_main.json"
SEED = bytes(range(32))
A = "community:0191f0aa-1111-7abc-8def-0123456789ab"
USER = "0191f0aa-3333-7abc-8def-0123456789ab"
ACCOUNT = "http://account.invalid"
WRITE, READ = community.REST_WRITE, community.REST_READ
MAIN_ACTIONS = (
    "page_save", "page_revert", "talk_create", "talk_comment", "lounge_create",
    "lounge_comment", "react", "report", "moderate", "appoint_operator", "resolve_report",
    "social_edit", "community_join", "community_leave", "community_create", "community_edit",
    "share_create", "share_version", "share_withdraw", "share_moderate", "pack_share", "agent_take",
)
MAIN_READS = ("agent_detail", "agent_export", "agent_take_preview", "agent_take_result")
PAYLOAD = {"slug": "same", "title": "Same", "body": "Text", "summary": "Edit", "baseRevision": None,
           "mutationId": "0191f0aa-9999-7abc-8def-0123456789ab", "channel": "web", "editor": "someone"}
READ_PAYLOAD = {"shareId": "0191f0aa-7777-7abc-8def-0123456789ab", "version": 1, "format": "claude"}
MEMBER = {"owner": A, "member": "user:" + USER, "scope": "full", "plan": "free"}
ERROR = {"error": {"code": "account_code", "message": "Account message.", "request_id": "r1"}}

RENAMED = (
    ("Community share reads require an authenticated account connector.",
     "Community reads require an authenticated account connector."),
    ("Community share reads require an authenticated explicit community space.",
     "Community reads require an authenticated explicit community space."),
    ("Community Agent reads require an explicit community:<uuid> space.",
     "Community reads require an explicit community:<uuid> space."),
    (", ".join(MAIN_ACTIONS), ", ".join(community.ACTIONS)),
    (", ".join(MAIN_READS), ", ".join(community.READ_ACTIONS)),
    ("Community creation requires personal identity; other writes require a community space.",
     "Community writes require an explicit community space and one of the vinc_community_<action> write tools."),
    ("Community creation uses personal identity; all other actions require community:<uuid> space.",
     "Community writes require an explicit community:<uuid> space."),
)
REMOVED = ("talk_create", "talk_comment", "lounge_create", "lounge_comment",
           "community_join", "community_leave", "community_create")
WEBSITE = ("page_save", "page_revert", "react", "report", "social_edit")
KEPT = tuple(a for a in MAIN_ACTIONS if a not in REMOVED + WEBSITE)
CHANGED = tuple("write:" + a for a in REMOVED + WEBSITE) + ("refuse:preflight:create_in_community",)
VEHICLE = {"shareId": "0191f0aa-7777-7abc-8def-0123456789ab", "reason": "x",
           "mutationId": "0191f0aa-9999-7abc-8def-0123456789ab"}


class Account:

    def __init__(self):
        self.sent, self.answer = [], (200, {"saved": True, "revision": 1, "graph": "pending"})

    def __call__(self, url, *, data=None, timeout=None, headers=None, **_):
        claims = edverify.verify_assertion(edverify.secret_to_public(SEED), headers["X-Vinc-Assertion"], max_age=120)
        assert claims and claims["exp"] - claims["iat"] == 120 and claims["jti"]
        self.sent.append({"path": url[len(ACCOUNT):], "body": data.decode("utf-8"), "timeout": timeout,
                          "claims": {k: claims[k] for k in ("iss", "aud", "typ", "sub", "bh")}})
        status, body = self.answer
        if status != 200:
            raise hubhttp.HubHTTPError(url, status, body=json.dumps(body) if status else "")

        class Reply:
            def json(self):
                return body
        return Reply()


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setattr(account_link, "hub_seed", lambda: SEED)
    monkeypatch.setattr(account_link, "account_url", lambda: ACCOUNT)
    fake = Account()
    monkeypatch.setattr(community.hubhttp, "request", fake)
    return fake


def _shape(value):
    if isinstance(value, BaseException):
        return {"raise": type(value).__name__, "text": str(value)}
    if isinstance(value, toolcall.Outcome):
        return {"kind": value.kind, "result": value.result, "message": value.message,
                "error": _shape(value.error) if value.error is not None else None}
    return value


def _run(fn):
    try:
        return _shape(fn())
    except Exception as exc:  # noqa: BLE001 — 거절도 관측값이다.
        return _shape(exc)


def _tool(name, args):
    if name not in community_tools.REST:
        return name, args
    try:
        return community_tools.from_rest(name, args)[:2]
    except ValueError:
        payload = args.get("payload") if isinstance(args.get("payload"), dict) else {}
        rest = {k: v for k, v in args.items() if k not in ("action", "payload")}
        name = community_tools.PREFIX + str(args.get("action"))
        if args.get("action") in community.ACTIONS + community.READ_ACTIONS:
            name = next(n for n in community_tools.ALL if community_tools.action_of(n) == args["action"])
            return name, {**payload, **rest, "action": args["action"]}
        return name, {**payload, **rest}


def _execute(name, args, auth=MEMBER):
    name, args = _tool(name, args)
    return toolcall.execute(name, args, None, forced_owner=auth["owner"], hub=True,
                            community_write=lambda a: community.write(auth, a),
                            community_read=lambda a: community.read(auth, a))


def _preflight(name, args, auth):
    name, args = _tool(name, {"payload": {}, **args})
    return toolcall.preflight(name, args, base_auth={"ok": True, **auth}, address_space=auth["owner"],
                              authenticate=lambda _s: {"ok": False}, valid_space=lambda _s: True)


def _cases():
    out = []
    for action in MAIN_ACTIONS:
        args = {"space": A, "action": action, "client_name": " Codex ", "payload": dict(PAYLOAD)}
        auth = MEMBER
        if action == "community_create":
            args.pop("space")
            auth = {**MEMBER, "owner": "user:" + USER}
        out.append(("write:" + action, None, lambda a=args, u=auth: _execute(WRITE, a, u)))
    for action in MAIN_READS:
        args = {"space": A, "action": action, "payload": dict(READ_PAYLOAD)}
        out.append(("read:" + action, (200, {"executed": True, "share": {"id": "s"}}),
                    lambda a=args: _execute(READ, a)))
    base = {"space": A, "action": "share_withdraw", "client_name": "Codex", "payload": dict(VEHICLE)}
    bad_writes = {
        "client_name_empty": {"client_name": ""}, "client_name_control": {"client_name": "x\nsecret"},
        "client_name_long": {"client_name": "x" * 121}, "client_name_missing": {"client_name": None},
        "payload_list": {"payload": []}, "payload_missing": {"payload": None},
        "payload_nan": {"payload": {"n": float("nan")}}, "action_unknown": {"action": "share_agent"},
        "action_read_name": {"action": "agent_detail"}, "action_website_name": {"action": "page_save"}, "action_missing": {"action": None},
    }
    for key, over in bad_writes.items():
        args = {k: v for k, v in {**base, **over}.items() if v is not None}
        out.append(("refuse:write:" + key, None, lambda a=args: _execute(WRITE, a)))
    rbase = {"space": A, "action": "agent_detail", "payload": dict(READ_PAYLOAD)}
    bad_reads = {
        "space_missing": {"space": None}, "space_personal": {"space": "personal"},
        "payload_list": {"payload": []}, "action_unknown": {"action": "agent_unknown"},
        "action_write_name": {"action": "page_save"}, "action_missing": {"action": None},
    }
    for key, over in bad_reads.items():
        args = {k: v for k, v in {**rbase, **over}.items() if v is not None}
        out.append(("refuse:read:" + key, None, lambda a=args: _execute(READ, a)))
    page = {"action": "share_withdraw", "client_name": "Codex", "payload": {"shareId": VEHICLE["shareId"]}}
    out += [
        ("refuse:direct:write_personal_owner", None,
         lambda: community.write({**MEMBER, "owner": "user:" + USER}, page)),
        ("refuse:direct:write_read_scope", None, lambda: community.write({**MEMBER, "scope": "read"}, page)),
        ("refuse:direct:write_no_member", None, lambda: community.write({**MEMBER, "member": None}, page)),
        ("refuse:direct:create_from_community", None,
         lambda: community.write(MEMBER, {**page, "action": "community_create"})),
        ("refuse:direct:read_unknown_action", None,
         lambda: community.read(MEMBER, {"action": "agent_unknown", "payload": {}})),
        ("refuse:direct:read_personal_owner", None,
         lambda: community.read({**MEMBER, "owner": "user:" + USER}, {"action": "agent_detail", "payload": {}})),
        ("refuse:direct:read_no_member", None,
         lambda: community.read({**MEMBER, "member": None}, {"action": "agent_detail", "payload": {}})),
        ("refuse:direct:unavailable_write", None, lambda: community.unavailable_write({}, None)),
        ("refuse:direct:unavailable_read", None, lambda: community.unavailable_read({}, None)),
        ("refuse:preflight:read_personal", None,
         lambda: _preflight(READ, {"action": "agent_detail"}, {**MEMBER, "owner": "user:" + USER})),
        ("refuse:preflight:create_in_community", None,
         lambda: _preflight(WRITE, {"action": "community_create"}, MEMBER)),
        ("refuse:preflight:write_personal", None,
         lambda: _preflight(WRITE, {"action": "share_withdraw"}, {**MEMBER, "owner": "user:" + USER})),
        ("refuse:preflight:generic_write_in_community", None,
         lambda: _preflight("vinc_ingest", {}, MEMBER)),
        ("refuse:preflight:read_only_key", None,
         lambda: _preflight(WRITE, {"action": "share_withdraw"}, {**MEMBER, "scope": "read"})),
    ]
    write_args = {"space": A, "action": "share_withdraw", "client_name": "Codex", "payload": dict(VEHICLE)}
    for status in (400, 401, 403, 404, 409, 410, 429, 500, 503):
        out.append((f"account:write:{status}", (status, ERROR), lambda: _execute(WRITE, write_args)))
    read_args = {"space": A, "action": "agent_detail", "payload": dict(READ_PAYLOAD)}
    for status in (400, 404, 409, 429, 500):
        out.append((f"account:read:{status}", (status, ERROR), lambda: _execute(READ, read_args)))
    return out


def _observe(account) -> dict:
    seen = {}
    for name, answer, fn in _cases():
        account.sent.clear()
        account.answer = answer or (200, {"saved": True, "revision": 1, "graph": "pending"})
        seen[name] = {"outcome": _run(fn), "sent": list(account.sent)}
    return seen


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1) + "\n"


def test_existing_actions_and_refusals_match_main(account):
    seen = _observe(account)
    named = 0
    for name, value in seen.items():
        result = (value.get("outcome") or {}).get("result")
        if isinstance(result, dict) and "space" in result:
            assert name.startswith("read:"), name
            assert result.pop("space") == {"id": A, "kind": "community"}, name
            named += 1
    if os.environ.get("WRITE_COMMUNITY_MAIN_FIXTURE") == "1":
        FIXTURE.write_text(_text(seen), encoding="utf-8", newline="\n")
        pytest.skip("wrote " + str(FIXTURE))
    main = FIXTURE.read_text(encoding="utf-8")
    for old, new in RENAMED:
        assert old in main, "a listed difference no longer occurs: " + old[:60]
        main = main.replace(old, new)
    expected = json.loads(main)
    assert set(expected) == set(seen)
    stopped = set(CHANGED) | _stopped_by_a_required_argument()
    for name, value in expected.items():
        if name in stopped:
            assert value["sent"] or not name.startswith(("write:", "read:")), "the fixture no longer sends " + name
            assert seen[name]["sent"] == [], name
            continue
        assert seen[name]["sent"] == value["sent"], name
        if name.startswith("account:"):
            assert seen[name]["outcome"] == value["outcome"], name
    assert named == len(MAIN_READS) - sum(n.startswith("read:") for n in stopped)


def _stopped_by_a_required_argument() -> set:
    out = set()
    for kind, actions, payload in (("write", KEPT, PAYLOAD), ("read", MAIN_READS, READ_PAYLOAD)):
        for action in actions:
            try:
                name, args, _raw = community_tools.from_rest(WRITE if kind == "write" else READ,
                                                             {"action": action, "payload": dict(payload)})
            except ValueError:
                out.add(f"{kind}:{action}")
                continue
            schema = tools._BY_NAME[name]["inputSchema"]
            if set(schema["required"]) - set(args) - {"client_name"}:
                out.add(f"{kind}:{action}")
    return out


def test_removed_actions_now_stop_in_the_hub(account):
    seen = _observe(account)
    for name in CHANGED:
        assert seen[name]["sent"] == [], name
    for action in REMOVED + WEBSITE:
        outcome = seen["write:" + action]["outcome"]
        assert outcome.get("raise") == "KeyError" or outcome.get("kind") in ("invalid_argument", "role_denied"), action
    for name in _stopped_by_a_required_argument():
        assert seen[name]["outcome"]["kind"] == "invalid_argument", name
    assert seen["refuse:direct:create_from_community"]["outcome"]["raise"] == "PermissionError"


def test_every_existing_write_leaves_the_hub_with_the_same_envelope(account):
    for name in community_tools.WRITE_TOOLS + community_tools.OPERATOR_TOOLS:
        action = community_tools.action_of(name)
        schema = tools._BY_NAME[name]["inputSchema"]
        args = {"space": A, "client_name": " Codex ", **PAYLOAD}
        for key in schema["required"]:
            prop = schema["properties"][key]
            args.setdefault(key, prop["enum"][0] if prop.get("enum") else
                            {"integer": 1, "boolean": True, "object": {}, "array": []}.get(prop.get("type"),
                                                                                         PAYLOAD["mutationId"]))
        if action == "topic_save":
            args = {"space": A, "client_name": " Codex ", "path": "physics", "nameEn": "Physics"}
        account.sent.clear()
        outcome = _execute(name, args)
        assert outcome.kind == "ok", (name, outcome.result)
        (sent,) = account.sent
        body = json.loads(sent["body"])
        assert sent["path"] == "/internal/mcp/community" and sent["claims"]["typ"] == "community-write"
        assert body == {"sub": USER, "community": A[10:],
                        "action": action, "payload": community_tools.payload_of(name, args), "client_name": "Codex",
                        "channel": "mcp", "scope": "full"}
