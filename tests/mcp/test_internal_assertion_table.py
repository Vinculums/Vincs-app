# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import sys
import threading
import time
import tokenize
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp import http_server as hs         # noqa: E402

FIXTURE = Path(__file__).with_name("fixtures") / "internal_assertion_answers.json"
ACCT_SEED = bytes((i * 11 + 5) & 0xFF for i in range(32))
TEAM = "team:0198c0de-1111-7222-8333-444455556666"
COMMUNITY = "community:0198c0de-2222-7333-8444-555566667777"
SUBJECT = "0198c0de-3333-7444-8555-666677778888"

ACCEPTED: dict[str, dict[str, tuple[dict, bytes]]] = {
    "/internal/purge-owner": {"purge": ({"sub": "u1"}, b"{}")},
    "/internal/purge-team": {"purge-team": ({"sub": "u1", "graph_owner": TEAM}, b"{}")},
    "/internal/graph-owner": {
        "proxy": ({"sub": "u1", "op": "domains"}, b"{}"),
        "proxy-team": ({"sub": "u1", "op": "domains", "graph_owner": TEAM, "role": "viewer"}, b"{}"),
        "proxy-conversion": ({"sub": SUBJECT, "op": "topic-conversion:preflight"}, b"{}"),
        "proxy-community": ({"sub": "u1", "op": "domains", "graph_owner": COMMUNITY,
                             "role": "reader", "visibility": "public"}, b"{}"),
    },
    "/internal/quota": {"quota": ({"sub": "account"}, b'{"spaces":[{"owner":"user:u1"}]}')},
    "/internal/usage": {"usage": ({"sub": "operator"}, b"{}")},
    "/internal/retired-tool-keys": {"usage": ({"sub": "operator"}, b"{}")},
    "/internal/weekly-metrics": {"usage": ({"sub": "operator"}, b"{}")},
}
TYPS = sorted({t for typs in ACCEPTED.values() for t in typs} | {"aa", "cra"})


class _Bridge:

    def __init__(self):
        self.calls = 0

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        self.calls += 1
        return {"executed": True, "owners": {}}


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _sign(claims: dict, raw: bytes, *, drop: tuple[str, ...] = (), **over) -> str:
    now = int(time.time())
    body = {"iss": "account", "aud": "mcp", "iat": now, "exp": now + 120,
            "bh": _bh(raw), "jti": uuid.uuid4().hex, **claims, **over}
    for key in drop:
        body.pop(key, None)
    return ev.sign_assertion(ACCT_SEED, body)


def _cases(route: str) -> list[tuple[str, list[tuple[str, bytes]]]]:
    accepted = ACCEPTED[route]
    typ, (claims, raw) = next(iter(accepted.items()))
    out = [(f"ok:{t}", [(_sign({**c, "typ": t}, r), r)]) for t, (c, r) in accepted.items()]
    for wrong in [t for t in TYPS if t not in accepted] + ["", typ.upper()]:
        out.append((f"typ:{wrong or '(empty)'}", [(_sign({**claims, "typ": wrong}, raw), raw)]))
    out.append(("typ:(missing)", [(_sign(claims, raw), raw)]))
    out.append(("bh:missing", [(_sign({**claims, "typ": typ}, raw, drop=("bh",)), raw)]))
    out.append(("bh:other-body", [(_sign({**claims, "typ": typ}, raw, bh=_bh(b'{"x":1}')), raw)]))
    out.append(("jti:missing", [(_sign({**claims, "typ": typ}, raw, drop=("jti",)), raw)]))
    once = _sign({**claims, "typ": typ}, raw)
    out.append(("jti:reused", [(once, raw), (once, raw)]))
    return out


def _post(port: int, route: str, assertion: str, raw: bytes) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("POST", route, body=raw, headers={
            "Content-Type": "application/json", "X-Vinc-Assertion": assertion})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def observe() -> dict[str, dict[str, dict]]:
    saved = {k: os.environ.get(k) for k in ("VINC_PK_NAMESPACED", "VINC_SELF_HOSTED")}
    os.environ["VINC_PK_NAMESPACED"] = "1"
    os.environ.pop("VINC_SELF_HOSTED", None)
    bridge = _Bridge()
    app = hs.MCPHTTPApp(bridge, static_token="t", account_public=ev.secret_to_public(ACCT_SEED))
    httpd = hs.make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        table: dict[str, dict[str, dict]] = {}
        for route in ACCEPTED:
            row = table[route] = {}
            for name, sends in _cases(route):
                answers = []
                for assertion, raw in sends:
                    before = bridge.calls
                    status, body = _post(port, route, assertion, raw)
                    answer = {"status": status, "sidecar": bridge.calls > before}
                    if status != 200:
                        answer["body"] = body
                    answers.append(answer)
                row[name] = answers[0] if len(answers) == 1 else answers
        return table
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _served_routes() -> set[str]:
    src = Path(hs.__file__).read_text(encoding="utf-8")
    found = set()
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.STRING and tok.string[:1] in "\"'":
            text = tok.string.strip("\"'")
            if text.startswith("/internal/") and "/" not in text[len("/internal/"):] and " " not in text:
                found.add(text)
    return found


def test_the_table_covers_every_internal_route_the_hub_serves():
    assert _served_routes() == set(ACCEPTED), (
        "허브의 /internal/* 경로와 이 표의 경로가 다르다. 새 경로는 ACCEPTED 에 줄을 더하고 "
        "기대값을 다시 쓴다")


def test_every_internal_route_answers_as_on_main():
    want = json.loads(FIXTURE.read_text(encoding="utf-8"))["answers"]
    got = observe()
    diffs = [f"{route} {case}: main {want.get(route, {}).get(case)!r}, now {answer!r}"
             for route, row in got.items() for case, answer in row.items()
             if want.get(route, {}).get(case) != answer]
    missing = [f"{route} {case}" for route, row in want.items() for case in row
               if case not in got.get(route, {})]
    assert not diffs and not missing, "\n".join(diffs + ["표에서 빠진 경우: " + m for m in missing])


def test_wrong_typ_and_missing_or_other_digest_are_refused_before_the_sidecar():
    for route, row in observe().items():
        for case, answer in row.items():
            if case.startswith(("typ:", "bh:")) or (case.startswith("jti:") and route != "/internal/quota"):
                last = answer[-1] if isinstance(answer, list) else answer
                assert last["status"] == 401 and not last["sidecar"], (route, case, answer)
            if case.startswith("ok:"):
                assert answer["status"] == 200, (route, case, answer)
        first, _second = row["jti:reused"]
        assert first["status"] == 200, (route, row["jti:reused"])


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: python tests/mcp/test_internal_assertion_table.py --write")
    import subprocess
    rev = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.strip()
    routes = []
    for route, row in sorted(observe().items()):
        cases = ",\n".join(f"   {json.dumps(case)}: {json.dumps(answer, sort_keys=True)}"
                           for case, answer in sorted(row.items()))
        routes.append(f"  {json.dumps(route)}: {{\n{cases}\n  }}")
    FIXTURE.write_text('{\n "answers": {\n' + ",\n".join(routes)
                       + f'\n }},\n "generated_from": "{rev}"\n}}\n', encoding="utf-8")
    print(f"wrote {FIXTURE.relative_to(ROOT)} from {rev}")
