from __future__ import annotations

import base64
import json
import sys
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import community, edverify, entitlement, hubhttp  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp  # noqa: E402
from vinc_mcp.hub_state import Store  # noqa: E402
from vinc_mcp.oauth import OAuthGate  # noqa: E402

SEED = bytes((i * 7 + 3) & 0xFF for i in range(32))
PUBLIC = edverify.secret_to_public(SEED)
ACCOUNT = "http://account.test"
FROZEN = 1790000000.75
COMMUNITY = "community:0f0e0d0c-0b0a-4908-8706-050403020100"
TEAM = "team-pub-1"

REPLIES = {
    "/internal/mcp/verify-key": {"sub": "u1", "plan": "free", "scope": "full", "key_space": "personal",
                                 "graph_owner": "team:t1", "role": "editor"},
    "/internal/mcp/team-membership": {"graph_owner": "team:t1", "role": "editor"},
    "/internal/mcp/spaces": {"spaces": [], "communities": []},
    "/internal/mcp/plan": {"sub": "u1", "plan": "free"},
    "/internal/mcp/community-resolve": {"graph_owner": COMMUNITY, "visibility": "public", "role": "reader"},
    "/internal/mcp/community": {"executed": True},
    "/internal/mcp/community-read": {"executed": True},
}


class _Reply:
    def __init__(self, data: bytes):
        self._data, self.status, self.headers = data, 200, {}

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.setenv("VINC_MCP_ED25519_SEED", base64.b64encode(SEED).decode())
    monkeypatch.setenv("VINC_ACCOUNT_INTERNAL_URL", ACCOUNT + "/")
    monkeypatch.delenv("VINC_SELF_HOSTED", raising=False)
    monkeypatch.setattr(entitlement, "_cache", {})
    monkeypatch.setattr(entitlement, "_spaces_cache", {})
    monkeypatch.setattr(entitlement, "_communities_cache", {})
    monkeypatch.setattr(time, "time", lambda: FROZEN)
    counter = {"n": 0}

    def fixed_uuid4():
        counter["n"] += 1
        return uuid.UUID(int=0xA0000000000040008000000000000000 + counter["n"])

    monkeypatch.setattr(uuid, "uuid4", fixed_uuid4)
    sent: list[dict] = []

    def fake_urlopen(req, *, timeout):
        sent.append({"method": req.get_method(), "url": req.full_url,
                     "headers": dict(req.header_items()), "body": req.data.decode("utf-8"),
                     "timeout": timeout})
        path = req.full_url[len(ACCOUNT):]
        return _Reply(json.dumps(REPLIES[path]).encode("utf-8"))

    monkeypatch.setattr(hubhttp, "urlopen", fake_urlopen)

    def run(call):
        counter["n"] = 0
        sent.clear()
        out = call()
        for item in sent:
            item["claims"] = edverify.verify_assertion(PUBLIC, item["headers"]["X-vinc-assertion"])
        return out, [dict(item) for item in sent]

    return run


def _connect_app():
    gate = OAuthGate("https://mcp.test", admin_key=None, store=Store(":memory:"))
    app = MCPHTTPApp(_StubBridge(), oauth=gate, mcp_seed=SEED, account_public=PUBLIC,
                     connect_url="https://vincs.io/connect")
    meta = {"client_id": "client-1", "client_name": "Claude", "redirect_uri": "https://claude.ai/cb"}
    app.oauth.begin_connect = lambda params: ("req-golden-1", meta)
    return app


GOLDEN = {'community.read': [{'body': '{"sub":"u1","community":"0f0e0d0c-0b0a-4908-8706-050403020100","action":"agent_detail","payload":{"shareId":"0f0e0d0c-0b0a-4908-8706-050403020101","version":5}}',
                     'claims': {'aud': 'account',
                                'bh': 'D2jMKcelTcz0nP8LujgWnE1nHxMDyyTQHm5kZMrdUF0',
                                'exp': 1790000120,
                                'iat': 1790000000,
                                'iss': 'mcp',
                                'jti': 'a0000000000040008000000000000001',
                                'sub': 'u1',
                                'typ': 'community-read'},
                     'headers': {'Accept': 'application/json',
                                 'Content-type': 'application/json',
                                 'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJEMmpNS2NlbFRjejBuUDhMdWpnV25FMW5IeE1EeXlUUUhtNWtaTXJkVUYwIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwic3ViIjoidTEiLCJ0eXAiOiJjb21tdW5pdHktcmVhZCJ9.v6UYQ5-UTc8I8C9P-G_nWRu7Jt8dhaxae1es7eo5Dw-kIml1a41gL6FjB5K0y7KODLW5hfW-qJdIciLftr_gCA'},
                     'method': 'POST',
                     'timeout': 4,
                     'url': 'http://account.test/internal/mcp/community-read'}],
 'community.resolve': [{'body': '{"sub":"u1","community":"0f0e0d0c-0b0a-4908-8706-050403020100"}',
                        'claims': {'aud': 'account',
                                   'bh': 'PyWVBtBXdm2rH3g1dJcOP_PaMSsHZ4Zn-4tHR96StWc',
                                   'exp': 1790000120,
                                   'iat': 1790000000,
                                   'iss': 'mcp',
                                   'jti': 'a0000000000040008000000000000001',
                                   'sub': 'u1',
                                   'typ': 'community-read'},
                        'headers': {'Accept': 'application/json',
                                    'Content-type': 'application/json',
                                    'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJQeVdWQnRCWGRtMnJIM2cxZEpjT1BfUGFNU3NIWjRabi00dEhSOTZTdFdjIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwic3ViIjoidTEiLCJ0eXAiOiJjb21tdW5pdHktcmVhZCJ9.BM3nT7oKdl_Dnxl5fKIy03P06Studa1x9tOBdPJgW4ZJSUGi6kJhQswUt6QUFigIA0qYn0tpxRCccjI9jvoFCA'},
                        'method': 'POST',
                        'timeout': 4,
                        'url': 'http://account.test/internal/mcp/community-resolve'}],
 'community.write': [{'body': '{"sub":"u1","community":"0f0e0d0c-0b0a-4908-8706-050403020100","action":"share_withdraw","payload":{"shareId":"0f0e0d0c-0b0a-4908-8706-050403020101","reason":"Héllo '
                              '본문","mutationId":"0f0e0d0c-0b0a-4908-8706-050403020102"},"client_name":"Claude","channel":"mcp","scope":"full"}',
                      'claims': {'aud': 'account',
                                 'bh': 'V-znrdVYpogbSDcsky2N4O1K6jTg9fRRzpr0Cr4_7BA',
                                 'exp': 1790000120,
                                 'iat': 1790000000,
                                 'iss': 'mcp',
                                 'jti': 'a0000000000040008000000000000001',
                                 'sub': 'u1',
                                 'typ': 'community-write'},
                      'headers': {'Accept': 'application/json',
                                  'Content-type': 'application/json',
                                  'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJWLXpucmRWWXBvZ2JTRGNza3kyTjRPMUs2alRnOWZSUnpwcjBDcjRfN0JBIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwic3ViIjoidTEiLCJ0eXAiOiJjb21tdW5pdHktd3JpdGUifQ.qsA3KvznLzn1i4dUJ1oc7VEUsSg7njiTVennfJE6G4tmrC1xGzemHtjeVannbzjhfXmhaWoldpyuJEiVpjIqAw'},
                      'method': 'POST',
                      'timeout': 30,
                      'url': 'http://account.test/internal/mcp/community'}],
 'entitlement.list_communities': [{'body': '{"sub":"u1"}',
                                   'claims': {'aud': 'account',
                                              'bh': 'ucdaPW5lUlCI2iAmyrs1Z1QKftDykGzPdDfUs9zymYA',
                                              'exp': 1790000120,
                                              'iat': 1790000000,
                                              'iss': 'mcp',
                                              'jti': 'a0000000000040008000000000000001',
                                              'typ': 'spaces'},
                                   'headers': {'Accept': 'application/json',
                                               'Content-type': 'application/json',
                                               'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJ1Y2RhUFc1bFVsQ0kyaUFteXJzMVoxUUtmdER5a0d6UGREZlVzOXp5bVlBIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoic3BhY2VzIn0.k0-XZdf9kLPSoITOdgD9xZfM8hIKVHTR_-CdJrxzrU_hKIdvLurjx6xcsCMWOP_NwM1SMZVJtqUq-TeJoLIJAQ'},
                                   'method': 'POST',
                                   'timeout': 4.0,
                                   'url': 'http://account.test/internal/mcp/spaces'}],
 'entitlement.list_spaces': [{'body': '{"sub":"u1"}',
                              'claims': {'aud': 'account',
                                         'bh': 'ucdaPW5lUlCI2iAmyrs1Z1QKftDykGzPdDfUs9zymYA',
                                         'exp': 1790000120,
                                         'iat': 1790000000,
                                         'iss': 'mcp',
                                         'jti': 'a0000000000040008000000000000001',
                                         'typ': 'spaces'},
                              'headers': {'Accept': 'application/json',
                                          'Content-type': 'application/json',
                                          'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJ1Y2RhUFc1bFVsQ0kyaUFteXJzMVoxUUtmdER5a0d6UGREZlVzOXp5bVlBIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoic3BhY2VzIn0.k0-XZdf9kLPSoITOdgD9xZfM8hIKVHTR_-CdJrxzrU_hKIdvLurjx6xcsCMWOP_NwM1SMZVJtqUq-TeJoLIJAQ'},
                              'method': 'POST',
                              'timeout': 4.0,
                              'url': 'http://account.test/internal/mcp/spaces'}],
 'entitlement.lookup_plan': [{'body': '{"sub":"u1"}',
                              'claims': {'aud': 'account',
                                         'bh': 'ucdaPW5lUlCI2iAmyrs1Z1QKftDykGzPdDfUs9zymYA',
                                         'exp': 1790000120,
                                         'iat': 1790000000,
                                         'iss': 'mcp',
                                         'jti': 'a0000000000040008000000000000001',
                                         'typ': 'plan'},
                              'headers': {'Accept': 'application/json',
                                          'Content-type': 'application/json',
                                          'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJ1Y2RhUFc1bFVsQ0kyaUFteXJzMVoxUUtmdER5a0d6UGREZlVzOXp5bVlBIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoicGxhbiJ9.WIlNRX4LSrp5NonXksIqrdiEVltWOFu1JYFu0UTjs8jHkE_QWUChmB_h-9UfgfHg5Kl_l65DrEsKIfp5OzgDCw'},
                              'method': 'POST',
                              'timeout': 4.0,
                              'url': 'http://account.test/internal/mcp/plan'}],
 'entitlement.verify_key': [{'body': '{"key":"vinc_sk_golden"}',
                             'claims': {'aud': 'account',
                                        'bh': 'mNWqxgUxmTnk2vMLu8IS3l25S4tPY6Lq4jvMQ6aUPGo',
                                        'exp': 1790000120,
                                        'iat': 1790000000,
                                        'iss': 'mcp',
                                        'jti': 'a0000000000040008000000000000001',
                                        'typ': 'verify-key'},
                             'headers': {'Accept': 'application/json',
                                         'Content-type': 'application/json',
                                         'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJtTldxeGdVeG1Ubmsydk1MdThJUzNsMjVTNHRQWTZMcTRqdk1RNmFVUEdvIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoidmVyaWZ5LWtleSJ9.jCfai0djyqVXn_ZIV3x_Vlv7KSWJy-I18ZC9rPLDEX317GcwChKmiRcs2mxeqyQae2b-Ajg2RgcUHpf1BvtVDA'},
                             'method': 'POST',
                             'timeout': 4.0,
                             'url': 'http://account.test/internal/mcp/verify-key'}],
 'entitlement.verify_key(team)': [{'body': '{"key":"vinc_sk_golden","team":"team-pub-1"}',
                                   'claims': {'aud': 'account',
                                              'bh': 'BtuOn70cS-AIRABQVSGSf9hytzPPXqq0CycxIQ-34UQ',
                                              'exp': 1790000120,
                                              'iat': 1790000000,
                                              'iss': 'mcp',
                                              'jti': 'a0000000000040008000000000000001',
                                              'typ': 'verify-key'},
                                   'headers': {'Accept': 'application/json',
                                               'Content-type': 'application/json',
                                               'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJCdHVPbjcwY1MtQUlSQUJRVlNHU2Y5aHl0elBQWHFxMEN5Y3hJUS0zNFVRIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoidmVyaWZ5LWtleSJ9.l3ove0r29QIM0wgl3mo0vrD3HoH_iNoMxp0gHxQrXdG22NEvg72doKha_BppWr-6kkaWpbE0dziwHyYGJPqwCQ'},
                                   'method': 'POST',
                                   'timeout': 4.0,
                                   'url': 'http://account.test/internal/mcp/verify-key'}],
 'entitlement.verify_member': [{'body': '{"sub":"u1","team":"team-pub-1"}',
                                'claims': {'aud': 'account',
                                           'bh': 'e9kpvYeC7zyoCgdsJPlRMl2nTgv7Zjq4he2o5Cl-15k',
                                           'exp': 1790000120,
                                           'iat': 1790000000,
                                           'iss': 'mcp',
                                           'jti': 'a0000000000040008000000000000001',
                                           'typ': 'team-membership'},
                                'headers': {'Accept': 'application/json',
                                            'Content-type': 'application/json',
                                            'X-vinc-assertion': 'eyJhdWQiOiJhY2NvdW50IiwiYmgiOiJlOWtwdlllQzd6eW9DZ2RzSlBsUk1sMm5UZ3Y3WmpxNGhlMm81Q2wtMTVrIiwiZXhwIjoxNzkwMDAwMTIwLCJpYXQiOjE3OTAwMDAwMDAsImlzcyI6Im1jcCIsImp0aSI6ImEwMDAwMDAwMDAwMDQwMDA4MDAwMDAwMDAwMDAwMDAxIiwidHlwIjoidGVhbS1tZW1iZXJzaGlwIn0.2kzMtY-N_QxcUT2RId4CiiCfe61nO2Hi93XgFCD-3Nr8_VdoVp3ikaYofWNaljDZidK_gBHoHWDT1eatXi6rAw'},
                                'method': 'POST',
                                'timeout': 4.0,
                                'url': 'http://account.test/internal/mcp/team-membership'}],
 'http_server.begin_member_connect': {'claims': {'aud': 'account',
                                                 'client_id': 'client-1',
                                                 'client_name': 'Claude',
                                                 'exp': 1790000600,
                                                 'iat': 1790000000,
                                                 'iss': 'mcp',
                                                 'redirect_uri': 'https://claude.ai/cb',
                                                 'req': 'req-golden-1',
                                                 'typ': 'cra'},
                                      'location': 'https://vincs.io/connect#req=req-golden-1&cra=eyJhdWQiOiJhY2NvdW50IiwiY2xpZW50X2lkIjoiY2xpZW50LTEiLCJjbGllbnRfbmFtZSI6IkNsYXVkZSIsImV4cCI6MTc5MDAwMDYwMCwiaWF0IjoxNzkwMDAwMDAwLCJpc3MiOiJtY3AiLCJyZWRpcmVjdF91cmkiOiJodHRwczovL2NsYXVkZS5haS9jYiIsInJlcSI6InJlcS1nb2xkZW4tMSIsInR5cCI6ImNyYSJ9.TxEUOadISVNe5KD6Hp20cZQPoAgps1B7bsYKIv3roeI1a1PyzaOR4t_FAnQu1aPhlpxHzB-f9RFpt7cEwn7hAA'}}


CASES = {
    "entitlement.verify_key": lambda: entitlement.verify_key("vinc_sk_golden"),
    "entitlement.verify_key(team)": lambda: entitlement.verify_key("vinc_sk_golden", TEAM),
    "entitlement.verify_member": lambda: entitlement.verify_member("u1", TEAM),
    "entitlement.list_spaces": lambda: entitlement.list_spaces("u1"),
    "entitlement.list_communities": lambda: entitlement.list_communities("u1"),
    "entitlement.lookup_plan": lambda: entitlement.lookup_plan("u1"),
    "community.resolve": lambda: community.resolve("u1", COMMUNITY),
    "community.write": lambda: community.write(
        {"owner": COMMUNITY, "member": "user:u1", "scope": "full"},
        {"action": "share_withdraw", "payload": {"shareId": "0f0e0d0c-0b0a-4908-8706-050403020101", "reason": "Héllo 본문",
                                                 "mutationId": "0f0e0d0c-0b0a-4908-8706-050403020102"},
         "client_name": " Claude "}),
    "community.read": lambda: community.read(
        {"owner": COMMUNITY, "member": "user:u1"},
        {"action": "agent_detail", "payload": {"shareId": "0f0e0d0c-0b0a-4908-8706-050403020101", "version": 5}}),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_hub_to_account_call_sends_the_pinned_bytes(wire, name):
    _, sent = wire(CASES[name])
    assert sent == GOLDEN[name]


def test_the_member_connect_request_assertion_is_pinned(wire):
    location, sent = wire(lambda: _connect_app().begin_member_connect({}))
    assert sent == []
    assert location == GOLDEN["http_server.begin_member_connect"]["location"]
    cra = location.split("&cra=", 1)[1]
    assert edverify.verify_assertion(PUBLIC, cra) == GOLDEN["http_server.begin_member_connect"]["claims"]
