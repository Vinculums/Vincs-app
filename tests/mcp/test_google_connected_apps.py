from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import http_server                         # noqa: E402
from vinc_mcp.bridge import Bridge                        # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402
from vinc_mcp.oauth import OAuthGate                      # noqa: E402

PATH = "/.well-known/google-connected-apps"


@pytest.fixture
def server():
    app = MCPHTTPApp(Bridge(base="http://127.0.0.1:1", token="t", owner="user:local"),
                     static_token="tok", oauth=OAuthGate("https://mcp.example", None))
    httpd = make_server(app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


def _get(port):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{PATH}")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.read(), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read(), e.geturl()


def _with_file(monkeypatch, tmp_path, text):
    f = tmp_path / "google_connected_apps.json"
    f.write_text(text, encoding="utf-8")
    monkeypatch.setattr(http_server, "_GOOGLE_CONNECTED_APPS", f)


def test_committed_file_parses_to_a_token_list():
    raw = json.loads(http_server._GOOGLE_CONNECTED_APPS.read_text(encoding="utf-8"))
    assert isinstance(raw["verification_tokens"], list)
    assert all(isinstance(t, str) and t.strip() for t in raw["verification_tokens"])


@pytest.mark.parametrize("text", ['{"verification_tokens": []}', '{"verification_tokens": ["", "  "]}',
                                  "not json", '["tok"]', '{"verification_tokens": "tok"}'])
def test_missing_until_a_token_is_committed(server, monkeypatch, tmp_path, text):
    _with_file(monkeypatch, tmp_path, text)
    code, ctype, body, _ = _get(server)
    assert code == 404
    assert "json" in (ctype or "")
    assert b"not configured" in body


def test_missing_file_is_404(server, monkeypatch, tmp_path):
    monkeypatch.setattr(http_server, "_GOOGLE_CONNECTED_APPS", tmp_path / "absent.json")
    assert _get(server)[0] == 404


def test_serves_the_tokens_in_order_without_redirect(server, monkeypatch, tmp_path):
    _with_file(monkeypatch, tmp_path, '{"verification_tokens": [" first ", "second", 3]}')
    code, ctype, body, final = _get(server)
    assert code == 200
    assert ctype.startswith("application/json")
    assert json.loads(body) == {"verification_tokens": ["first", "second"]}
    assert final.endswith(PATH)
