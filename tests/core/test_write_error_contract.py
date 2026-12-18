from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr
from unittest.mock import patch

from api import jobs as jobs_mod
from api import server as srv
from api.auth import SessionAuth
from api.jobs import CANCELLED, JobError, JobQueue
from store import request_timing
from store.embedded_backend import DdlGuardTimeout
from store.topic_transfer import TransferRefused
from tests.core.test_server import _EmptyStore, _app, running_server
from tests.mcp.test_rest_v1 import Server as RestServer


def _http(base: str, path: str, *, method: str = "GET", body: dict | None = None,
          token: str = "t-test", headers: dict[str, str] | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8"))


class WriteErrorContractTests(unittest.TestCase):

    def _mk_app(self):
        app = _app(store=_EmptyStore())
        app.auth = SessionAuth(token="t-test")
        self.addCleanup(app.close)
        return app

    def test_row1_write_errors_map_like_read_errors(self):
        cases = (
            (ValueError("bad write payload"), 400, "invalid_argument", None),
            (TransferRefused("topic_locked"), 409, "transfer_refused", None),
            (DdlGuardTimeout("ddl busy"), 503, "store_busy", "1"),
        )
        for exc, want_status, want_code, want_retry in cases:
            with self.subTest(exc=type(exc).__name__):
                app = self._mk_app()
                def boom(_body, e=exc):
                    return 200, app.jobs.run_sync("test.write", lambda: (_ for _ in ()).throw(e))
                with patch.object(app, "write_ingest", boom), running_server(app) as base:
                    status, hdrs, obj = _http(
                        base, "/ingest", method="POST",
                        body={"owner": "user:a", "nodes": [], "edges": []})
                self.assertEqual(status, want_status, obj)
                self.assertEqual(obj.get("code"), want_code, obj)
                self.assertTrue(str(obj.get("request_id") or "").startswith("req_"), obj)
                self.assertEqual(hdrs.get("Vinc-Request-Id"), obj["request_id"])
                if want_retry is not None:
                    self.assertEqual(obj.get("retry_after_s"), 1)
                    self.assertEqual(hdrs.get("Retry-After"), want_retry)

                app2 = self._mk_app()
                def read_boom(_r, e=exc):
                    raise e
                with patch.object(app2, "read_domains", lambda _p: app2._read(read_boom)), running_server(app2) as base:
                    r_status, r_hdrs, r_obj = _http(base, "/domains?owner=user:a")
                self.assertEqual(r_status, want_status, r_obj)
                self.assertEqual(r_obj.get("code"), want_code, r_obj)
                if want_retry is not None:
                    self.assertEqual(r_obj.get("retry_after_s"), 1)
                    self.assertEqual(r_hdrs.get("Retry-After"), want_retry)

    def test_row2_unstarted_timeout_is_cancelled_and_started_keeps_maybe_applied(self):
        jq = JobQueue()
        self.addCleanup(jq.shutdown, drain=False)
        started_blocker = threading.Event()
        release_blocker = threading.Event()
        self.addCleanup(release_blocker.set)
        unstarted_ran = threading.Event()

        def blocker():
            started_blocker.set()
            release_blocker.wait(5.0)
            return {"ok": True}

        jq.submit("hold", blocker)
        self.assertTrue(started_blocker.wait(2.0))

        seen_job = {}
        with self.assertRaises(JobError) as unstarted_ctx:
            jq.run_sync(
                "queued.write",
                lambda: unstarted_ran.set() or {"ran": True},
                timeout=0.05,
                on_queued=lambda j: seen_job.setdefault("job", j),
            )
        self.assertFalse(unstarted_ctx.exception.write_may_have_applied)
        self.assertTrue(unstarted_ctx.exception.timed_out)
        self.assertEqual(seen_job["job"].status, CANCELLED)
        self.assertEqual(seen_job["job"].to_dict().get("write_may_have_applied"), False)
        self.assertEqual(seen_job["job"].to_dict().get("retryable"), True)

        release_blocker.set()
        self.assertEqual(jq.run_sync("drain", lambda: {"ok": 1}, timeout=2.0), {"ok": 1})
        self.assertFalse(unstarted_ran.is_set())

        started_write = threading.Event()
        release_write = threading.Event()
        self.addCleanup(release_write.set)

        def slow_started():
            started_write.set()
            release_write.wait(5.0)
            return {"ok": True}

        with self.assertRaises(JobError) as started_ctx:
            jq.run_sync("started.write", slow_started, timeout=0.08)
        self.assertTrue(started_write.is_set())
        self.assertTrue(started_ctx.exception.write_may_have_applied)
        self.assertTrue(started_ctx.exception.timed_out)
        release_write.set()

    def test_row2_http_unstarted_vs_started_timeout_responses(self):
        app = self._mk_app()
        started_blocker = threading.Event()
        release_blocker = threading.Event()
        self.addCleanup(release_blocker.set)
        app.jobs.submit("hold", lambda: (started_blocker.set(), release_blocker.wait(5.0)) and {})
        self.assertTrue(started_blocker.wait(2.0))

        def fast_timeout(_body):
            return 200, app.jobs.run_sync("queued.write", lambda: {"ok": True}, timeout=0.05)

        with patch.object(app, "write_ingest", fast_timeout), running_server(app) as base:
            status, hdrs, obj = _http(
                base, "/ingest", method="POST",
                body={"owner": "user:a", "nodes": [], "edges": []})
        self.assertEqual(status, 503, obj)
        self.assertEqual(obj.get("code"), "write_timeout_not_started")
        self.assertIs(obj.get("write_may_have_applied"), False)
        self.assertIs(obj.get("retryable"), True)
        self.assertEqual(obj.get("retry_after_s"), 1)
        self.assertEqual(hdrs.get("Retry-After"), "1")
        release_blocker.set()

        app2 = self._mk_app()
        started_slow = threading.Event()
        release_slow = threading.Event()
        self.addCleanup(release_slow.set)

        def slow_write(_body):
            return 200, app2.jobs.run_sync(
                "slow.write",
                lambda: (started_slow.set(), release_slow.wait(5.0)) and {},
                timeout=0.08,
            )

        with patch.object(app2, "write_ingest", slow_write), running_server(app2) as base:
            status2, _hdrs2, obj2 = _http(
                base, "/ingest", method="POST",
                body={"owner": "user:a", "nodes": [], "edges": []})
        self.assertEqual(status2, 500, obj2)
        self.assertEqual(obj2.get("code"), "write_timeout")
        self.assertIs(obj2.get("write_may_have_applied"), True)
        self.assertIs(obj2.get("retryable"), False)
        self.assertTrue(str(obj2.get("job_id") or "").startswith("job-"))
        release_slow.set()

    def test_row4_and_row5_internal_error_redacts_text_and_logs_attribution(self):
        app = self._mk_app()
        secret = "MATCH (n:SecretPath) /var/private/db.lbug"
        owner = "user:alice-secret"
        want_hash = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:12]

        def crash(_body):
            return 200, app.jobs.run_sync(
                "crash.write", lambda: (_ for _ in ()).throw(RuntimeError(secret)))

        buf = io.StringIO()
        with patch.object(app, "write_ingest", crash), redirect_stderr(buf), running_server(app) as base:
            status, hdrs, obj = _http(
                base, "/ingest", method="POST",
                body={"owner": owner, "nodes": [], "edges": []},
                headers={request_timing.HEADER: request_timing.VALUE})
        logs = buf.getvalue()
        self.assertEqual(status, 500, obj)
        self.assertEqual(obj.get("code"), "internal_error")
        self.assertEqual(obj.get("error"), "internal_error")
        self.assertNotIn(secret, json.dumps(obj))
        self.assertNotIn("RuntimeError", json.dumps(obj))
        req_id = obj.get("request_id")
        self.assertTrue(req_id and req_id.startswith("req_"))
        self.assertEqual(hdrs.get("Vinc-Request-Id"), req_id)
        self.assertIn("Server-Timing", hdrs)
        self.assertIn(secret, logs)
        self.assertIn(f"owner={want_hash}", logs)
        self.assertNotIn(owner, logs)
        self.assertIn("job=job-", logs)
        self.assertIn("error=RuntimeError", logs)
        self.assertIn(f"request_id={req_id}", logs)

    def test_row3_and_row7_rest_strips_authority_and_handler_errors_are_500(self):
        from vinc_mcp import tools as mcp_tools

        rest = RestServer()
        self.addCleanup(rest.close)
        status, _hdrs, _body = rest.request(
            "POST", "/v1/search",
            body={"query": "hello", "owner": "user:victim", "debug": True})
        self.assertEqual(status, 200)
        self.assertEqual(rest.bridge.calls[-1][2]["owner"], "user:u1")
        self.assertNotIn("debug", rest.bridge.calls[-1][2])

        bad_status, _hdrs, bad_body = rest.request(
            "POST", "/v1/search",
            body={"query": "hello", "bogus_field": 1})
        self.assertEqual(bad_status, 400)
        self.assertEqual(bad_body["error"]["code"], "invalid_argument")

        for exc in (KeyError("internal_secret_key"), ValueError("internal_secret_val")):
            with self.subTest(exc=type(exc).__name__):
                with patch.object(mcp_tools, "call", side_effect=exc):
                    st, _h, err = rest.request("POST", "/v1/search", body={"query": "hello"})
                self.assertEqual(st, 500, err)
                self.assertEqual(err["error"]["code"], "internal")
                self.assertTrue(str(err["error"]["request_id"]).startswith("req_"))
                self.assertNotIn("internal_secret", json.dumps(err))

    def test_row8_boot_owner_fold_logs_still_running_with_job_id_and_flag(self):
        app = self._mk_app()
        buf1 = io.StringIO()
        started_err = JobError(
            "job job-7(owner.fold) did not finish",
            job_id="job-7", write_may_have_applied=True, timed_out=True)
        with patch.object(app.jobs, "run_sync", side_effect=started_err), redirect_stderr(buf1):
            app._fold_owner()
        line1 = buf1.getvalue()
        self.assertIn("still running (job-7)", line1)
        self.assertIn("write_may_have_applied=True", line1)
        self.assertNotIn("owner fold skipped", line1)

        buf2 = io.StringIO()
        unstarted_err = JobError(
            "job job-8(owner.fold) did not start",
            job_id="job-8", write_may_have_applied=False, timed_out=True)
        with patch.object(app.jobs, "run_sync", side_effect=unstarted_err), redirect_stderr(buf2):
            app._fold_owner()
        line2 = buf2.getvalue()
        self.assertIn("job-8", line2)
        self.assertIn("write_may_have_applied=False", line2)
        self.assertNotIn("still running", line2)

    def test_cancelled_queued_job_keeps_write_waits_clean(self):
        from store.write_waits import WriteWaits

        waits = WriteWaits()
        jq = JobQueue(waits=waits)
        self.addCleanup(jq.shutdown, drain=False)
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        jq.submit("hold", lambda: (entered.set(), release.wait(5.0)) and {"ok": 1})
        self.assertTrue(entered.wait(2.0))
        with self.assertRaises(JobError) as ctx:
            jq.run_sync("queued.write", lambda: {"ok": 2}, timeout=0.05)
        self.assertFalse(ctx.exception.write_may_have_applied)
        mid = waits.snapshot()
        self.assertEqual(mid["queue"]["waiting_now"], 0, mid)
        self.assertEqual(mid["queue"]["running"], "hold", mid)
        release.set()
        self.assertEqual(jq.run_sync("drain", lambda: {"ok": 3}, timeout=2.0), {"ok": 3})
        after = waits.snapshot()
        self.assertEqual(after["queue"]["waiting_now"], 0, after)
        self.assertIsNone(after["queue"]["running"], after)
        self.assertEqual(after["kinds"]["hold"]["run"]["n"], 1, after)
        self.assertTrue(all(b["waiting"] != "queued.write" for b in after["blockers"]), after)

    def test_rest_preserves_commit_uncertainty_maps_sidecar_codes_and_redacts_5xx(self):
        from vinc_mcp import bridge as bridge_mod, tools as mcp_tools

        rest = RestServer()
        self.addCleanup(rest.close)

        rest.bridge.override = {
            "executed": False, "error": "internal_error", "code": "internal_error",
            "retryable": False, "write_may_have_applied": True, "job_id": "job-1",
        }
        st, _h, body = rest.request(
            "PUT", "/v1/documents/retry-probe", body={"text": "hello"})
        self.assertEqual(st, 503, body)
        self.assertEqual(body["error"]["code"], "upstream_unavailable")
        self.assertEqual(
            body["error"]["details"], {"retryable": False, "write_may_have_applied": True})

        rest.bridge.override = {
            "executed": False, "error": "write_timeout_not_started",
            "code": "write_timeout_not_started", "retryable": True,
            "write_may_have_applied": False, "retry_after_s": 1,
        }
        st2, h2, body2 = rest.request("POST", "/v1/search", body={"query": "hello"})
        self.assertEqual(st2, 503, body2)
        self.assertEqual(h2.get("Retry-After"), "1")
        self.assertEqual(
            body2["error"]["details"],
            {"retryable": True, "write_may_have_applied": False, "retry_after_s": 1})

        rest.bridge.override = {
            "executed": False, "error": "bad write payload", "code": "invalid_argument",
            "request_id": "req_123",
        }
        st3, _h3, body3 = rest.request("POST", "/v1/search", body={"query": "hello"})
        self.assertEqual(st3, 400, body3)
        self.assertEqual(body3["error"]["code"], "invalid_argument")

        rest.bridge.override = {
            "executed": False, "error": "topic_locked", "code": "transfer_refused",
            "request_id": "req_124",
        }
        st4, _h4, body4 = rest.request("POST", "/v1/search", body={"query": "hello"})
        self.assertEqual(st4, 409, body4)
        self.assertEqual(body4["error"]["code"], "conflict")

        rest.bridge.override = {"executed": False, "error": "RuntimeError: SECRET_DB_TRACE"}
        st5, _h5, body5 = rest.request("POST", "/v1/search", body={"query": "hello"})
        self.assertEqual(st5, 500, body5)
        self.assertNotIn("SECRET_DB_TRACE", json.dumps(body5))

        rest.bridge.override = {
            "error": "sidecar write unconfirmed: OSError: SECRET_SOCKET",
            "error_code": "sidecar_write_unconfirmed",
        }
        st6, _h6, body6 = rest.request("POST", "/v1/search", body={"query": "hello"})
        self.assertEqual(st6, 503, body6)
        self.assertNotIn("SECRET_SOCKET", json.dumps(body6))

        rest.bridge.override = None
        for exc in (OSError("SECRET_PATH /var/private/db.lbug"),
                    bridge_mod.SidecarUnreachable("http://127.0.0.1:8787")):
            with patch.object(mcp_tools, "call", side_effect=exc):
                stx, _hx, bodyx = rest.request("POST", "/v1/search", body={"query": "hello"})
            self.assertEqual(stx, 503, bodyx)
            self.assertNotIn("SECRET_PATH", json.dumps(bodyx))
            self.assertNotIn("127.0.0.1:8787", json.dumps(bodyx))


if __name__ == "__main__":
    unittest.main()
