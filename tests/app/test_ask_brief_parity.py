# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store.embedded_backend import import_driver  # noqa: E402

from vinc_mcp.proxy_ops import _PROXY_OPS  # noqa: E402

_DRIVER, _ = import_driver()
WEB_PROXY = "brief" in _PROXY_OPS
APP = ROOT / "app"
NODE = shutil.which("node")
OWNER = "user:u1"
KEY = "vinc_ro_parity"
SEED = bytes(range(32))

NODES = [
    ("concept:payment-failure", "Payment failure", "pay", "A charge that the provider declined."),
    ("concept:payment-retry", "Payment retry", "pay", "Charging again after a failure."),
    ("concept:idempotency-key", "Idempotency key", "pay", "One key per charge so a retry never charges twice."),
    ("concept:결제-실패", "결제 실패", "결제", "결제 대행사가 승인을 거절한 상태."),
    ("concept:결제-재시도", "결제 재시도", "결제", "실패 뒤 다시 청구하는 일."),
    ("concept:merge-queue", "Merge queue", "ops", "Pull requests wait here for the full test run."),
    ("concept:hub-deploy", "Hub deploy", "ops", "The production deploy that follows a merge to main."),
    ("concept:머지-큐", "머지 큐", "운영", "전체 테스트를 기다리는 줄."),
    ("concept:허브-배포", "허브 배포", "운영", "main 머지 뒤의 운영 배포."),
    ("concept:graph-proxy", "Graph proxy", "web", "The hub forwards one allowed op with the signed owner."),
    ("concept:account-proxy", "Account proxy", "web", "The account service signs each graph request."),
    ("decision:ask-resolves-through-brief", "Ask resolves through brief", "app",
     "The app asks brief instead of ranking search hits itself."),
    ("concept:alpha-core", "alpha core", "eng", "The core of alpha."),
    ("concept:alpha-edge", "alpha edge", "eng", ""),
]

EDGES = [
    ("concept:payment-retry", "concept:payment-failure", "relates_to", "A retry follows a failure."),
    ("concept:idempotency-key", "concept:payment-retry", "relates_to", "The key makes a retry safe."),
    ("concept:결제-재시도", "concept:결제-실패", "relates_to", "재시도는 실패 뒤에 온다."),
    ("concept:hub-deploy", "concept:merge-queue", "relates_to", "A merge from the queue deploys the hub."),
    ("concept:account-proxy", "concept:graph-proxy", "relates_to", "The account signs what the hub forwards."),
    ("concept:alpha-edge", "concept:alpha-core", "relates_to", "They share one contract."),
]

QUESTIONS = [
    "Payment failure",
    "payment retry",
    "What is an idempotency key?",
    "payment",
    "결제 실패",
    "결제 재시도는 뭐야",
    "결제",
    "Merge queue",
    "머지 큐",
    "허브 배포",
    "hub deploy after merge",
    "Graph proxy",
    "proxy",
    "Ask resolves through brief",
    "alpha",
    "alpha core",
    "concept:merge-queue 는 뭐야",
    "zzqx flurb",
    "존재하지 않는 낱말들",
    "decision:ask-resolves-through-brief",
]


def _ids(res: dict) -> tuple[str, list[str]]:
    status = res.get("status")
    if status == "resolved":
        return status, [res["node"]["id"]]
    if status == "choose":
        return status, [c["id"] for c in res.get("candidates") or []]
    return "none", []


def _card_ids(card: dict) -> tuple[str, list[str]]:
    kind = card.get("kind")
    if kind == "answer":
        return "resolved", [card["id"]]
    if kind == "choose":
        return "choose", [o["id"] for o in card["options"]]
    return kind, []


@unittest.skipIf(_DRIVER is None, "embedded driver (ladybug) is not installed")
class AskBriefParityTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from api import fragment as frag
        from api.auth import SessionAuth
        from api.server import VincApp, make_server as sidecar_server
        from store.backend import open_store
        from store.config import load_config
        from vinc_mcp import edverify
        from vinc_mcp.bridge import Bridge
        from vinc_mcp.http_server import MCPHTTPApp, make_server as hub_server

        cls._tmp = tempfile.mkdtemp()
        cls._env = {k: os.environ.get(k) for k in ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ["MEMORY_DATA_DIR"] = os.path.join(cls._tmp, "store")
        cls.store = open_store(load_config())
        cls.store.provision(dim=4)
        frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": nid, "type": nid.split(":")[0], "title": title, "domain": domain,
             **({"one_liner": line} if line else {})}
            for nid, title, domain, line in NODES
        ], "edges": [
            {"from": a, "to": b, "type": rel, "evidence": why, "confidence": 0.6}
            for a, b, rel, why in EDGES
        ]}, store=cls.store)

        cls.sidecar_app = VincApp(store=cls.store, auth=SessionAuth("parity-sidecar"))
        cls.sidecar_app._query_embedding = lambda text: (None, "")
        cls.sidecar = sidecar_server(cls.sidecar_app, "127.0.0.1", 0)
        bridge = Bridge(base=f"http://127.0.0.1:{cls.sidecar.server_address[1]}", token="parity-sidecar",
                        owner=OWNER)
        cls.hub_app = MCPHTTPApp(
            bridge, account_public=edverify.secret_to_public(SEED),
            verify_key=lambda key, team=None: (
                {"owner": OWNER, "scope": "read", "plan": "free"} if key == KEY else None))
        cls.hub = hub_server(cls.hub_app, "127.0.0.1", 0)
        cls.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (cls.sidecar, cls.hub)]
        for t in cls.threads:
            t.start()
        cls.edverify = edverify
        cls.bridge = bridge
        cls.rest = {q: cls._rest_brief(q) for q in QUESTIONS}
        cls.paths = {"desktop": {q: cls._local_brief(q) for q in QUESTIONS}}
        if WEB_PROXY:
            cls.paths["web"] = {q: cls._proxy_brief(q) for q in QUESTIONS}

    @classmethod
    def tearDownClass(cls):
        for s in (cls.hub, cls.sidecar):
            s.shutdown()
            s.server_close()
        for t in cls.threads:
            t.join(timeout=5)
        cls.store.close()
        for k, v in cls._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls._tmp, ignore_errors=True)

    @classmethod
    def _rest_brief(cls, question: str) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{cls.hub.server_address[1]}/v1/brief",
            data=json.dumps({"query": question}).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"/v1/brief {question!r}: {exc.code} {exc.read()[:300]!r}") from exc

    @classmethod
    def _local_brief(cls, question: str) -> dict:
        return cls.bridge.request("GET", "/brief", params={"owner": OWNER, "query": question, "max_excerpts": "3"})

    @classmethod
    def _proxy_brief(cls, question: str) -> dict:
        now = int(time.time())
        empty = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()
        token = cls.edverify.sign_assertion(SEED, {
            "iss": "account", "aud": "mcp", "iat": now, "exp": now + 60, "bh": empty,
            "jti": uuid.uuid4().hex, "typ": "proxy", "sub": "u1", "op": "brief"})
        return cls.hub_app.graph_owner_request(
            token, {"query": question, "max_excerpts": "3", "owner": "o"})

    def test_questions_mix_korean_and_english_and_every_status(self):
        self.assertEqual(len(QUESTIONS), 20)
        self.assertTrue(any(any("가" <= ch <= "힣" for ch in q) for q in QUESTIONS))
        self.assertTrue(any(q.isascii() for q in QUESTIONS))
        statuses = {_ids(r)[0] for r in self.rest.values()}
        self.assertEqual(statuses, {"resolved", "choose", "none"}, self.rest)
        unexecuted = {q: r.get("search_error") or r.get("note") for q, r in self.rest.items()
                      if not r.get("executed")}
        self.assertEqual(unexecuted, {}, "brief did not run; is VINC_LBUG_EXT_DIR set?")

    def _same_as_rest(self, answers: dict, ids) -> None:
        same = [q for q in QUESTIONS if ids(answers[q]) == _ids(self.rest[q])]
        self.assertEqual(len(same), 20, {q: (ids(answers[q]), _ids(self.rest[q]))
                                         for q in QUESTIONS if q not in same})

    def test_the_desktop_sidecar_brief_equals_rest_brief(self):
        self._same_as_rest(self.paths["desktop"], _ids)

    @unittest.skipUnless(WEB_PROXY, "the hub does not proxy brief on this base yet")
    def test_the_web_proxy_brief_equals_rest_brief(self):
        self._same_as_rest(self.paths["web"], _ids)

    @unittest.skipIf(NODE is None or not (APP / "node_modules" / "typescript").is_dir(),
                     "node or app/node_modules/typescript is missing")
    def test_ask_cards_equal_rest_brief_20_of_20(self):
        for path, answers in self.paths.items():
            with self.subTest(path=path):
                with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
                    json.dump(answers, f, ensure_ascii=False)
                self.addCleanup(os.unlink, f.name)
                run = subprocess.run([NODE, str(APP / "tests" / "helpers" / "ask-cards.mjs"), f.name],
                                     cwd=APP, capture_output=True, text=True, timeout=120)
                self.assertEqual(run.returncode, 0, run.stderr)
                out = json.loads(run.stdout)
                self.assertEqual([a["q"] for a in out["asked"]], QUESTIONS)
                self.assertTrue(all(a["n"] == 3 for a in out["asked"]))
                self._same_as_rest(out["cards"], _card_ids)

if __name__ == "__main__":
    unittest.main()
