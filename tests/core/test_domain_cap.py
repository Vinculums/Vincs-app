# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest                                        # noqa: E402

from api import fragment as frag                     # noqa: E402
from api import server as srv                        # noqa: E402
from vinc_mcp import tools                           # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp          # noqa: E402


def _node(nid, domain=None, title=None):
    n = {"id": nid, "type": "concept", "title": title or nid}
    if domain is not None:
        n["domain"] = domain
    return n


@pytest.fixture
def existing(monkeypatch):
    names = {"work", "research", "home"}

    def fake(*, owner=None, cfg=None, store=None):
        return set(names)

    monkeypatch.setattr(frag, "domain_names", fake)
    return names


def test_new_topic_beyond_cap_is_refused(existing):
    denial = frag._domain_gate([_node("c:1", "sideproject")],
                               store=object(), owner="user:u1", max_domains=3)
    assert denial and denial["error"] == "domain_limit_reached"
    assert denial["limit"] == 3 and denial["current"] == 3
    assert denial["attempted"] == ["sideproject"]


def test_writing_into_an_existing_topic_always_passes(existing):
    assert frag._domain_gate([_node("c:1", "work")],
                             store=object(), owner="user:u1", max_domains=3) is None


def test_nodes_without_a_topic_always_pass(existing):
    assert frag._domain_gate([_node("c:1"), _node("c:2", "")],
                             store=object(), owner="user:u1", max_domains=1) is None


def test_grandfathered_owner_keeps_working_over_the_cap(existing):
    assert frag._domain_gate([_node("c:1", "work")],
                             store=object(), owner="user:u1", max_domains=2) is None
    assert frag._domain_gate([_node("c:1", "brand-new")],
                             store=object(), owner="user:u1", max_domains=2)


def test_room_below_the_cap_allows_a_new_topic(existing):
    assert frag._domain_gate([_node("c:1", "newone")],
                             store=object(), owner="user:u1", max_domains=4) is None


def test_two_new_topics_are_rejected_together_not_partially(existing):
    denial = frag._domain_gate([_node("c:1", "alpha"), _node("c:2", "beta")],
                               store=object(), owner="user:u1", max_domains=4)
    assert denial, "3+2 > 4 이므로 통째로 거부돼야 한다"
    assert denial["attempted"] == ["alpha", "beta"]


def test_store_unreachable_does_not_block_writes(monkeypatch):
    monkeypatch.setattr(frag, "domain_names", lambda **kw: None)
    assert frag._domain_gate([_node("c:1", "x")],
                             store=object(), owner="user:u1", max_domains=1) is None


def test_merge_fragment_signature_defaults_to_unlimited():
    import inspect
    sig = inspect.signature(frag.merge_fragment)
    assert sig.parameters["max_domains"].default is None, \
        "기본값이 무제한이 아니면 sync·로컬 경로가 조용히 상한에 걸린다"


def test_sync_apply_delta_does_not_pass_a_cap():
    from api import sync
    src = Path(sync.__file__).read_text(encoding="utf-8")
    body = src[src.index("def apply_delta"):]
    assert "max_domains" not in body, \
        "sync 는 상한을 태우면 안 된다 — 유예된 사용자의 복제가 깨진다"


def test_cap_is_skipped_without_explicit_owner(monkeypatch):
    calls = []
    monkeypatch.setattr(frag, "domain_names",
                        lambda **kw: calls.append(1) or {"a", "b", "c"})
    out = frag.merge_fragment({"nodes": [_node("c:1", "zzz")]},
                              store=None, max_domains=1)
    assert out["executed"] is False
    assert calls == []


def test_reserved_agent_topic_is_never_counted(monkeypatch):
    monkeypatch.setattr(frag, "domain_names",
                        lambda **kw: {"work", "research", "home", "vinc/agent"})
    assert frag._domain_gate([_node("c:1", "vinc/agent")],
                             store=object(), owner="user:u1", max_domains=3) is None
    assert frag._domain_gate([_node("c:1", "vinc/agent/roles")],
                             store=object(), owner="user:u1", max_domains=3) is None
    denial = frag._domain_gate([_node("c:1", "brand-new")],
                               store=object(), owner="user:u1", max_domains=3)
    assert denial and denial["current"] == 3
    assert frag._domain_gate([_node("c:1", "brand-new")],
                             store=object(), owner="user:u1", max_domains=4) is None


def test_reserved_topic_matches_the_roster_domain():
    from engines import domain_hierarchy as dh
    from vinc_mcp import roles
    assert roles.DOMAIN in dh.RESERVED_TOPICS
    assert dh.is_reserved(roles.DOMAIN) and dh.is_reserved(roles.DOMAIN + "/roles")
    assert not dh.is_reserved("vinc/agentic") and not dh.is_reserved("vinc")
    assert set(roles.TOPICS) == set(dh.RESERVED_TOPICS)
    assert dh.is_reserved("vinc/agent/roles") and not dh.is_reserved("agents")
    assert not dh.is_reserved("") and not dh.is_reserved(None)


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.last = None

    def request(self, method, path, params=None, body=None, timeout=60):
        self.last = (method, path, params, body)
        return {"executed": True}


def _app(cap=5):
    return MCPHTTPApp(_StubBridge(), static_token="S", free_max_domains=cap)


def test_free_gets_the_number_and_paid_gets_nothing():
    app = _app(5)
    assert app.entitlements_for("free") == {"max_domains": 5}
    assert app.entitlements_for("curious") == {"max_domains": 5}
    assert app.entitlements_for("premium") == {}
    assert app.entitlements_for("genius") == {}
    assert app.entitlements_for("team") == {}


def test_cap_disabled_when_unset():
    assert _app(None).entitlements_for("free") == {}


def test_client_cannot_forge_entitlements():
    b = _StubBridge()
    tools.call("vinc_ingest", {"nodes": [], "_entitlements": {"max_domains": 9999}},
               b, forced_owner="user:u1", entitlements={"max_domains": 5})
    assert b.last[3]["_entitlements"] == {"max_domains": 5}


def test_entitlements_absent_when_not_granted():
    b = _StubBridge()
    tools.call("vinc_ingest", {"nodes": [], "_entitlements": {"max_domains": 1}},
               b, forced_owner="user:u1", entitlements=None)
    assert "_entitlements" not in b.last[3]


def test_only_capped_tools_carry_entitlements():
    b = _StubBridge()
    tools.call("vinc_domains", {}, b, forced_owner="user:u1",
               entitlements={"max_domains": 5})
    assert "_entitlements" not in (b.last[2] or {})


def test_sidecar_pops_the_entitlement_key():
    body = {"nodes": [], "_entitlements": {"max_domains": 5}}
    assert srv._pop_max_domains(body) == 5
    assert "_entitlements" not in body


@pytest.mark.parametrize("raw", [{}, {"_entitlements": {}}, {"_entitlements": "x"},
                                 {"_entitlements": {"max_domains": "5"}},
                                 {"_entitlements": {"max_domains": True}},
                                 {"_entitlements": {"max_domains": -1}}])
def test_malformed_entitlements_mean_unlimited(raw):
    assert srv._pop_max_domains(dict(raw)) is None
