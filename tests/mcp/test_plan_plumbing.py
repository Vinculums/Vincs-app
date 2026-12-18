# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import entitlement                     # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp          # noqa: E402
from vinc_mcp.hub_state import Store                 # noqa: E402


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")

    def request(self, method, path, params=None, body=None, timeout=60):
        return {"executed": True}


def test_known_plans_pass_through(caplog):
    with caplog.at_level(logging.WARNING, logger="vinc.mcp.entitlement"):
        for p in ("free", "premium"):
            assert entitlement.normalize_plan(p, source="t") == p
    assert not caplog.records


def test_transition_and_retired_plans_fold_without_noise(caplog):
    with caplog.at_level(logging.WARNING, logger="vinc.mcp.entitlement"):
        assert entitlement.normalize_plan("genius", source="verify-key") == "premium"
        assert entitlement.normalize_plan("team", source="account-assertion") == "premium"
        assert entitlement.normalize_plan("curious", source="verify-key") == "free"
        assert entitlement.normalize_plan("pro", source="verify-key") == "free"
    assert not caplog.records


def test_team_plan_field_passes_only_what_the_account_sent():
    assert entitlement._team_plan_field({}, source="t") == {}
    assert entitlement._team_plan_field({"team_plan": "free"}, source="t") == {"team_plan": "free"}
    assert entitlement._team_plan_field({"team_plan": "curious"}, source="t") == {"team_plan": "free"}
    assert entitlement._team_plan_field({"team_plan": "premium"}, source="t") == {"team_plan": "premium"}
    assert entitlement._team_plan_field({"team_plan": "genius"}, source="t") == {"team_plan": "premium"}
    assert entitlement._team_plan_field({"team_plan": "team"}, source="t") == {"team_plan": "premium"}


def test_unknown_plan_degrades_to_free_but_warns(caplog):
    with caplog.at_level(logging.WARNING, logger="vinc.mcp.entitlement"):
        assert entitlement.normalize_plan("enterprise", source="verify-key") == "free"
    assert any("enterprise" in r.getMessage() for r in caplog.records), \
        "미지 등급 강등이 조용하면 안 된다"


def test_missing_plan_is_free_without_noise(caplog):
    with caplog.at_level(logging.WARNING, logger="vinc.mcp.entitlement"):
        assert entitlement.normalize_plan(None, source="oauth") == "free"
    assert not caplog.records


_QCFG = {"free_limit": 3}
_TEAM_ID = "0191f0aa-1111-7abc-8def-0123456789ab"
_TEAM = f"team:{_TEAM_ID}"


def _app(cfg=None):
    return MCPHTTPApp(_StubBridge(), static_token="S", store=Store(":memory:"),
                      quota_config=cfg or _QCFG)


def test_paid_and_legacy_genius_are_not_metered_and_leave_no_counter():
    app = _app()
    for owner, plan in (("user:p1", "premium"), ("user:g1", "genius")):
        for _ in range(50):
            assert app.quota_check(owner, plan) is None
    assert app.store.usage_rows() == []


def test_free_and_legacy_curious_denial_names_the_plan_the_reset_and_the_plans_page():
    app = _app()
    for owner, plan in (("user:u1", "free"), ("user:u2", "curious")):
        for _ in range(3):
            assert app.quota_check(owner, plan) is None
        denial = app.quota_check(owner, plan)
        text = denial["content"][0]["text"]
        assert "Free plan" in text and "00:00 UTC" in text
        assert "vincs.io/pricing" in text
        assert "Curious" not in text and "Genius" not in text and "Premium" not in text
        q = denial["_meta"]["vinc_quota"]
        assert q["limit"] == 3 and 0 < q["retry_after_s"] <= 86400
        assert q["resets_at"].endswith("T00:00:00Z")


def _team_app(team_plan=None, member_plan="free"):
    def verify(raw, space=None):
        if not space:
            return None
        resp = {"owner": _TEAM, "plan": member_plan, "scope": "full", "role": "editor"}
        if team_plan is not None:
            resp["team_plan"] = team_plan
        return resp
    return MCPHTTPApp(_StubBridge(), store=Store(":memory:"), quota_config=_QCFG,
                      verify_key=verify)


def test_a_team_space_takes_its_owner_plan_not_the_member_plan():
    app = _team_app(team_plan="free", member_plan="premium")
    auth = app.resolve_auth("Bearer vinc_sk_k", _TEAM_ID)
    assert auth["ok"] and auth["owner"] == _TEAM and auth["plan"] == "free"
    for _ in range(3):
        assert app.quota_check(_TEAM, auth["plan"]) is None
    assert app.quota_check(_TEAM, auth["plan"]) is not None

    for raw_paid in ("premium", "genius"):
        app = _team_app(team_plan=raw_paid, member_plan="free")
        assert app.resolve_auth("Bearer vinc_sk_k", _TEAM_ID)["plan"] == "premium"

    app = _team_app(team_plan="curious", member_plan="premium")
    assert app.resolve_auth("Bearer vinc_sk_k", _TEAM_ID)["plan"] == "free"


def test_a_team_space_is_premium_until_the_account_sends_the_owner_plan():
    app = _team_app(team_plan=None, member_plan="free")
    assert app.resolve_auth("Bearer vinc_sk_k", _TEAM_ID)["plan"] == "premium"


def test_fresh_plan_uses_cache_within_ttl(monkeypatch):
    app = _app()
    app.store.set_owner_plan("user:u1", "premium")
    calls = []
    monkeypatch.setattr(entitlement, "lookup_plan", lambda sub: calls.append(sub) or "free")
    assert app._fresh_plan("user:u1", "free") == "premium"
    assert calls == []


def test_fresh_plan_requeries_after_ttl(monkeypatch):
    app = _app()
    app.store.set_owner_plan("user:u1", "free", now=0.0)
    monkeypatch.setattr(entitlement, "lookup_plan", lambda sub: "premium")
    assert app._fresh_plan("user:u1", "free") == "premium"
    assert app.store.get_owner_plan_age("user:u1")[0] == "premium"


def test_fresh_plan_keeps_last_known_when_account_is_down(monkeypatch):
    app = _app()
    app.store.set_owner_plan("user:u1", "premium", now=0.0)
    monkeypatch.setattr(entitlement, "lookup_plan", lambda sub: None)
    assert app._fresh_plan("user:u1", "premium") == "premium"


def test_fresh_plan_falls_back_to_token_when_nothing_cached(monkeypatch):
    app = _app()
    monkeypatch.setattr(entitlement, "lookup_plan", lambda sub: None)
    assert app._fresh_plan("user:u1", "premium") == "premium"


def test_fresh_plan_folds_pre_deploy_genius_cache_and_token_to_premium(monkeypatch):
    app = _app()
    app.store.set_owner_plan("user:u1", "genius")
    monkeypatch.setattr(entitlement, "lookup_plan", lambda sub: None)
    assert app._fresh_plan("user:u1", "free") == "premium"
    assert app._fresh_plan("user:u2", "genius") == "premium"


def test_fresh_plan_leaves_non_user_owners_alone(monkeypatch):
    app = _app()
    monkeypatch.setattr(entitlement, "lookup_plan",
                        lambda sub: (_ for _ in ()).throw(AssertionError("호출되면 안 됨")))
    assert app._fresh_plan("team:abc", "premium") == "premium"
    assert app._fresh_plan("team:abc", "genius") == "premium"


def test_fresh_plan_is_noop_without_store(monkeypatch):
    app = MCPHTTPApp(_StubBridge(), static_token="S")
    monkeypatch.setattr(entitlement, "lookup_plan",
                        lambda sub: (_ for _ in ()).throw(AssertionError("호출되면 안 됨")))
    assert app._fresh_plan("user:u1", "premium") == "premium"
    assert app._fresh_plan("user:u1", "genius") == "premium"


def test_owner_plan_age_reports_missing_and_fresh():
    s = Store(":memory:")
    assert s.get_owner_plan_age("user:nobody") == (None, None)
    s.set_owner_plan("user:u1", "premium")
    plan, age = s.get_owner_plan_age("user:u1")
    assert plan == "premium" and age is not None and age < 5.0
