# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import threading
import unittest
import urllib.request

from store.persistence import SnapshotPolicy
from vinc_mcp.bridge import Bridge
from vinc_mcp.http_server import MCPHTTPApp, make_server


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class PolicyDetailTest(unittest.TestCase):

    def test_never_succeeded_reports_null_age(self):
        p = SnapshotPolicy(every=300, clock=_Clock())
        d = p.detail()
        self.assertIsNone(d["age_s"], d)

    def test_age_counts_from_the_last_success_not_the_last_attempt(self):
        clk = _Clock()
        p = SnapshotPolicy(every=300, clock=clk)
        p.done("ok")
        clk.t += 120
        p.done("error: OSError")
        clk.t += 60
        d = p.detail()
        self.assertEqual(d["age_s"], 180, d)
        self.assertTrue(d["state"].startswith("error"), d)

    def test_off_says_what_off_means(self):
        off = SnapshotPolicy(every=300, clock=_Clock())
        self.assertEqual(off.last_state, "off")
        self.assertEqual(off.detail()["every_s"], 300)
        self.assertIn("note", off.detail())

        on = SnapshotPolicy(every=300, clock=_Clock())
        on.done("ok")
        self.assertNotIn("note", on.detail(), "켜진 스냅샷에 이 설명이 붙으면 거짓이다")

    def test_pending_write_is_visible(self):
        p = SnapshotPolicy(every=300, clock=_Clock())
        self.assertFalse(p.detail()["pending_write"])
        p.mark_dirty()
        self.assertTrue(p.detail()["pending_write"])


class _Bridge(Bridge):

    def __init__(self, detail):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:test")
        self._detail = detail

    def health_detail(self):
        return self._detail

    def request(self, method, path, params=None, body=None, timeout=60):
        return {"executed": False}


class HubSurfaceTest(unittest.TestCase):

    def _health(self, detail, path="/health", bridge=None):
        app = MCPHTTPApp(bridge or _Bridge(detail), static_token="t")
        httpd = make_server(app, "127.0.0.1", 0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        with urllib.request.urlopen(
                f"http://127.0.0.1:{httpd.server_address[1]}{path}", timeout=5) as r:
            return json.loads(r.read().decode())

    def test_hub_surfaces_graph_snapshot(self):
        obj = self._health({"status": "ok",
                            "snapshot": {"state": "ok", "age_s": 12,
                                         "every_s": 300.0, "pending_write": False}})
        self.assertIn("graph_snapshot", obj,
                      "허브가 사이드카의 snapshot 진단을 버렸다 — 밖에서 백업 상태를 "
                      "볼 방법이 없다(2026-08-09 결함)")
        self.assertEqual(obj["graph_snapshot"]["state"], "ok")
        self.assertEqual(obj["graph_snapshot"]["age_s"], 12)

    def test_never_succeeded_reaches_the_outside(self):
        obj = self._health({"status": "ok",
                            "snapshot": {"state": "pending", "age_s": None,
                                         "every_s": 300.0, "pending_write": True}})
        self.assertIsNone(obj["graph_snapshot"]["age_s"])
        self.assertTrue(obj["graph_snapshot"]["pending_write"])

    def test_a_failing_snapshot_makes_public_health_degraded(self):
        obj = self._health({"status": "ok",
                            "snapshot": {"state": "error: RuntimeError: x", "age_s": None,
                                         "every_s": 300.0, "pending_write": True,
                                         "consecutive_failures": 3, "failing": True}})
        self.assertEqual(obj["status"], "degraded")
        self.assertTrue(obj["snapshot_failing"])

    def test_fenced_snapshot_makes_public_health_degraded_at_once(self):
        obj = self._health({"status": "ok",
                            "snapshot": {"state": "fenced: writer changed", "age_s": 5,
                                         "every_s": 60.0, "pending_write": False}})
        self.assertEqual(obj["status"], "degraded")
        self.assertTrue(obj["snapshot_failing"])

    def test_stale_last_ok_with_pending_write_makes_public_health_degraded(self):
        fresh = self._health({"status": "ok",
                              "snapshot": {"state": "skipped", "age_s": 300,
                                           "every_s": 60.0, "pending_write": True}})
        self.assertEqual(fresh["status"], "ok")
        self.assertNotIn("snapshot_failing", fresh)

        idle = self._health({"status": "ok",
                             "snapshot": {"state": "ok", "age_s": 600,
                                          "every_s": 60.0, "pending_write": False}})
        self.assertEqual(idle["status"], "ok")
        self.assertNotIn("snapshot_failing", idle)

        stale = self._health({"status": "ok",
                              "snapshot": {"state": "skipped", "age_s": 301,
                                           "every_s": 60.0, "pending_write": True}})
        self.assertEqual(stale["status"], "degraded")
        self.assertTrue(stale["snapshot_failing"])

    def test_absent_diagnostic_does_not_break_health(self):
        obj = self._health({"status": "ok"})
        self.assertEqual(obj["status"], "ok")
        self.assertNotIn("graph_snapshot", obj)

    def test_mirror_completion_reaches_public_health_without_raw_result_fields(self):
        obj = self._health({"status": "ok", "node_mirror": {
            "state": "complete", "index_ok": True,
            "owners": ["user:private"], "id_collisions": ["concept:private"],
            "raw": "private upstream body"}})
        self.assertEqual(obj["node_mirror"], {"state": "complete", "index_ok": True})
        self.assertNotIn("private", json.dumps(obj))

    def test_old_sidecar_does_not_invent_mirror_completion(self):
        self.assertNotIn("node_mirror", self._health({"status": "ok"}))


class _LiveBridge(_Bridge):

    def __init__(self, detail):
        super().__init__(detail)
        self.calls = []

    def health_detail(self, *, live=False):
        self.calls.append(live)
        if live:
            return {k: v for k, v in self._detail.items() if k != "embed"}
        return self._detail


class HubLiveHealthTest(unittest.TestCase):

    _DETAIL = {"status": "ok", "embed": {"pending": 5},
               "snapshot": {"state": "ok", "age_s": 3, "every_s": 300.0, "pending_write": False}}

    _health = HubSurfaceTest._health

    def test_live_is_passed_to_the_sidecar(self):
        bridge = _LiveBridge(self._DETAIL)
        obj = self._health(None, "/health?live=1", bridge=bridge)
        self.assertEqual(bridge.calls, [True], "허브가 live 를 사이드카에 넘기지 않았다")
        self.assertNotIn("embed", obj, "live 응답에 스토어를 읽어야 나오는 embed 가 실렸다")
        self.assertTrue(obj["sidecar"]["reachable"])
        self.assertEqual(obj["graph_snapshot"]["state"], "ok", "메모리 값은 live 에서도 남아야 한다")

    def test_plain_health_is_unchanged(self):
        bridge = _LiveBridge(self._DETAIL)
        obj = self._health(None, "/health", bridge=bridge)
        self.assertEqual(bridge.calls, [False])
        self.assertEqual(obj["embed"], {"pending": 5}, "live 없는 /health 는 예전처럼 embed 를 싣는다")

    def test_live_zero_means_full_health(self):
        bridge = _LiveBridge(self._DETAIL)
        self._health(None, "/health?live=0", bridge=bridge)
        self.assertEqual(bridge.calls, [False])


class BridgeLivePathTest(unittest.TestCase):

    def test_live_requests_the_live_path(self):
        from unittest import mock
        seen = []

        class _Resp:
            status = 200

            def read(self):
                return b'{"status": "ok"}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(url, timeout=None):
            seen.append(url.full_url if hasattr(url, "full_url") else url)
            return _Resp()

        b = Bridge(base="http://127.0.0.1:1", token="t", owner="user:test")
        with mock.patch("vinc_mcp.bridge.urllib.request.urlopen", fake_urlopen):
            self.assertEqual(b.health_detail(live=True), {"status": "ok"})
            b.health_detail()
        self.assertEqual(seen, ["http://127.0.0.1:1/health?live=1", "http://127.0.0.1:1/health"])


if __name__ == "__main__":
    unittest.main()
