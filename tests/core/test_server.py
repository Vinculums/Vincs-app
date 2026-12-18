# -*- coding: utf-8 -*-
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import pkns  # noqa: E402


def _pk(nid: str, owner: str = "user:a") -> str:
    return pkns.key(owner, nid)

from api import cli  # noqa: E402
from api.auth import SessionAuth  # noqa: E402
from api.server import VincApp, make_server  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()

_TOKEN = "test-token-abc"


@contextlib.contextmanager
def running_server(app):
    httpd = make_server(app, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        app.close()


def _req(base, path, *, method="GET", body=None, token=_TOKEN):
    url = base + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if token is not None:
        r.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _cli_json(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli.main(argv)
    return json.loads(buf.getvalue())


def _app(store=None):
    return VincApp(store=store, auth=SessionAuth(_TOKEN))


class _EmptyStore:

    driver_name = "fake"

    def reader_view(self): return self
    def run(self, cypher, params=None): return []
    def fulltext_search(self, text, top_k, filters=None): return []
    def vector_search(self, embedding, top_k, filters=None): return []
    def close(self): pass


CLI_OPENERS = (
    "api.brief", "api.decide_read", "api.diagnose", "api.graph_edit", "api.merge_candidates",
    "api.nav", "api.neighbors", "api.node_read", "api.query", "store.querybase",
    "vinc_rag.retrieval",
)


@contextlib.contextmanager
def cli_store(store):
    import importlib
    mods = [importlib.import_module(name) for name in CLI_OPENERS]
    old = [m.open_store for m in mods]
    for m in mods:
        m.open_store = lambda *a, **k: store
    try:
        yield
    finally:
        for m, o in zip(mods, old):
            m.open_store = o


class CliStoreOpenersTests(unittest.TestCase):

    @staticmethod
    def _openers() -> set[str]:
        import ast
        import api.query as query_module
        root = Path(query_module.__file__).resolve().parents[1]
        tree = ast.parse(Path(query_module.__file__).read_text(encoding="utf-8"))
        sources = set()
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                if node.level == 1 and node.module:
                    sources.add(f"api.{node.module}")
                elif node.level == 0 and node.module in ("store.querybase", "vinc_rag.retrieval"):
                    sources.add(node.module)
        found = set()
        for name in sorted(sources):
            path = root.joinpath(*name.split(".")).with_suffix(".py")
            module = ast.parse(path.read_text(encoding="utf-8"))
            if any(isinstance(n, ast.Name) and n.id == "open_store" and isinstance(n.ctx, ast.Load)
                   for n in ast.walk(module)):
                found.add(name)
        for path in sorted((root / "api").glob("*.py")):
            module = ast.parse(path.read_text(encoding="utf-8"))
            if any(isinstance(n, ast.Attribute) and n.attr == "open_store"
                   and isinstance(n.value, ast.Name) and n.value.id in ("query", "_query", "q")
                   for n in ast.walk(module)):
                found.add("api.query")
        return found

    def test_the_table_is_exactly_the_modules_that_read_open_store(self):
        self.assertEqual(set(CLI_OPENERS), self._openers())

    @staticmethod
    def _public_calls():
        from api import (brief, decide_read, diagnose, graph_edit, merge_candidates, nav,
                         neighbors, node_read, preference)
        from store import querybase
        from vinc_rag import retrieval
        owner = "user:opener"
        return {
            "api.brief": lambda: brief.brief("x", owner=owner),
            "api.decide_read": lambda: decide_read.decide_paths(["repo:path"], owner=owner),
            "api.diagnose": lambda: diagnose.communities(owner=owner),
            "api.graph_edit": lambda: graph_edit.owner_stats(),
            "api.merge_candidates": lambda: merge_candidates.list_merge_rejections(owner=owner),
            "api.nav": lambda: nav.nav_tree(owner=owner),
            "api.neighbors": lambda: neighbors.node_edges(node="concept:a", owner=owner),
            "api.node_read": lambda: node_read._node_context(owner=owner, node="concept:a"),
            "api.query": lambda: preference.tag("episode:e", ["t"], owner=owner),
            "store.querybase": lambda: querybase.execute(
                querybase.QueryPlan("probe", "RETURN 1 AS one", {})),
            "vinc_rag.retrieval": lambda: retrieval.search("probe", owner=owner),
        }

    def test_a_public_call_in_each_listed_module_reaches_that_modules_open_store(self):
        import importlib
        from unittest import mock
        calls = self._public_calls()
        self.assertEqual(set(calls), set(CLI_OPENERS))
        for name, call in calls.items():
            seen: list[str] = []
            module = importlib.import_module(name)
            with mock.patch.object(module, "open_store", lambda *a, **k: seen.append(name)):
                try:
                    call()
                except Exception:
                    pass
            self.assertTrue(seen, f"{name}.open_store 는 이 호출이 거치는 자리가 아니다")

    def test_every_listed_module_gets_the_stand_in_and_gets_its_own_name_back(self):
        import importlib
        mods = [importlib.import_module(name) for name in CLI_OPENERS]
        before = [m.open_store for m in mods]
        sentinel = object()
        with cli_store(sentinel):
            self.assertTrue(all(m.open_store(None) is sentinel for m in mods))
        self.assertEqual([m.open_store for m in mods], before)


class AuthTests(unittest.TestCase):
    def test_health_no_auth(self):
        with running_server(_app()) as base:
            code, obj = _req(base, "/health", token=None)
            self.assertEqual(code, 200)
            self.assertIn(obj["status"], ("ok", "degraded"))


class HealthContractTests(unittest.TestCase):

    def test_no_store_is_degraded(self):
        with running_server(_app(store=None)) as base:
            code, obj = _req(base, "/health")
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "degraded")
            self.assertIn("store", obj.get("error", ""))

    def test_no_store_carries_the_open_error(self):
        from store.embedded_backend import EmbeddedBackend
        old = EmbeddedBackend.last_open_error
        EmbeddedBackend.last_open_error = "RuntimeError: IO exception: Failed to load library"
        try:
            with running_server(_app(store=None)) as base:
                code, obj = _req(base, "/health")
                self.assertEqual(code, 200)
                self.assertEqual(obj["status"], "degraded")
                self.assertIn("Failed to load library", obj["open_error"])
        finally:
            EmbeddedBackend.last_open_error = old

    def test_no_store_without_open_error_stays_quiet(self):
        from store.embedded_backend import EmbeddedBackend
        old = EmbeddedBackend.last_open_error
        EmbeddedBackend.last_open_error = ""
        try:
            with running_server(_app(store=None)) as base:
                self.assertNotIn("open_error", _req(base, "/health")[1])
        finally:
            EmbeddedBackend.last_open_error = old

    def test_provision_error_surfaced(self):
        app = VincApp(store=None, auth=SessionAuth(_TOKEN),
                      provision_error="RuntimeError: boom")
        with running_server(app) as base:
            code, obj = _req(base, "/health")
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "degraded")
            self.assertEqual(obj["provision_error"], "RuntimeError: boom")

    def test_healthy_store_is_ok(self):
        class _FakeStore:
            driver_name = "fake"

            def close(self):
                pass
        with running_server(_app(store=_FakeStore())) as base:
            code, obj = _req(base, "/health", token=None)
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "ok")


    def test_fts_and_node_mirror_remnants_are_surfaced(self):
        class _FakeStore:
            driver_name = "fake"
            fts_index_remnant = False
            node_vector_index_remnant = False

            def close(self):
                pass
        store = _FakeStore()
        with running_server(_app(store=store)) as base:
            obj = _req(base, "/health")[1]
            self.assertNotIn("fts_index", obj)
            store.fts_index_remnant = store.node_vector_index_remnant = True
            obj = _req(base, "/health")[1]
            self.assertEqual(obj.get("fts_index"), "remnant")
            self.assertNotIn("node_vector_index", obj)
            self.assertNotIn("vector_index", obj)

    def test_live_probe_does_not_read_the_store(self):
        class _FakeStore:
            driver_name = "fake"

            def close(self):
                pass
        app = _app(store=_FakeStore())
        calls = []
        app.embed_health = lambda: calls.append(1) or {"pending": 0}
        with running_server(app) as base:
            code, obj = _req(base, "/health?live=1")
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "ok")
            self.assertNotIn("embed", obj)
            self.assertEqual(calls, [], "생존 확인이 스토어를 읽었다")
            code, obj = _req(base, "/health")
            self.assertEqual(obj.get("embed"), {"pending": 0})
            self.assertEqual(calls, [1])

    def test_live_probe_still_reports_a_degraded_store(self):
        with running_server(_app(store=None)) as base:
            code, obj = _req(base, "/health?live=1", token=None)
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "degraded")

    def test_embed_apply_pause_switch(self):
        class _FakeStore:
            driver_name = "fake"

            def close(self):
                pass
        from api import docstore
        calls = []
        real = docstore.apply_embeddings
        docstore.apply_embeddings = lambda *a, **k: calls.append(a) or {"embedded": 0}
        old = os.environ.get("VINC_EMBED_APPLY_PAUSED")
        try:
            with running_server(_app(store=_FakeStore())) as base:
                os.environ["VINC_EMBED_APPLY_PAUSED"] = "on"
                code, obj = _req(base, "/embed/apply", method="POST",
                                 body={"doc_id": "d1", "embeddings": {}})
                self.assertEqual(code, 503)
                self.assertEqual(obj, {"executed": False,
                                       "error": "embedding_apply_paused"})
                self.assertEqual(calls, [])
                self.assertIs(_req(base, "/health")[1]
                              .get("embed_apply_paused"), True)

                os.environ["VINC_EMBED_APPLY_PAUSED"] = ""
                code, _ = _req(base, "/embed/apply", method="POST",
                               body={"doc_id": "d1", "embeddings": {}})
                self.assertEqual(code, 200)
                self.assertEqual(len(calls), 1)
                self.assertNotIn("embed_apply_paused",
                                 _req(base, "/health")[1])
        finally:
            docstore.apply_embeddings = real
            if old is None:
                os.environ.pop("VINC_EMBED_APPLY_PAUSED", None)
            else:
                os.environ["VINC_EMBED_APPLY_PAUSED"] = old

    def test_health_reports_the_effective_rag_switches(self):
        old = {k: os.environ.pop(k, None) for k in ("VINC_BRIEF_RULE", "VINC_NODE_COLBERT")}
        try:
            with running_server(_app(store=None)) as base:
                self.assertEqual(_req(base, "/health")[1].get("retrieval_switches"),
                                 {"VINC_NODE_COLBERT": "off", "VINC_BRIEF_RULE": "production"})
                os.environ["VINC_BRIEF_RULE"] = "v3"
                self.assertEqual(_req(base, "/health")[1]["retrieval_switches"]["VINC_BRIEF_RULE"],
                                 "v3")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_missing_token_401(self):
        with running_server(_app()) as base:
            code, obj = _req(base, "/recall", token=None)
            self.assertEqual(code, 401)

    def test_wrong_token_401(self):
        with running_server(_app()) as base:
            code, _ = _req(base, "/recall", token="nope")
            self.assertEqual(code, 401)

    def test_unknown_route_404(self):
        with running_server(_app()) as base:
            self.assertEqual(_req(base, "/nope")[0], 404)
            self.assertEqual(_req(base, "/nope", method="POST", body={})[0], 404)


@unittest.skipIf(_DRIVER is None, "embedded driver not installed")
class EmbedHealthAndPendingTests(unittest.TestCase):

    def test_embed_pending_and_health_with_real_reader_view(self):
        import tempfile
        from unittest import mock
        from api import docstore
        from store.backend import open_store
        from store.config import StoreConfig

        with tempfile.TemporaryDirectory() as td:
            store = open_store(StoreConfig(data_dir=os.path.join(td, "db")))
            try:
                store.provision(dim=4)
                res = docstore.put_doc(store, owner="user:a", doc_id="d-embed",
                                       title="Pending", text="Pending chunk text.")
                self.assertTrue(res["executed"], res)
                closed = []
                orig_reader_view = store.reader_view

                def tracked_reader_view(*a, **kw):
                    rv = orig_reader_view(*a, **kw)
                    orig_close = rv.close

                    def close_and_mark():
                        closed.append(True)
                        return orig_close()

                    rv.close = close_and_mark
                    return rv

                store.reader_view = tracked_reader_view
                app = _app(store=store)
                with running_server(app) as base:
                    code, body = _req(base, "/embed/pending")
                    self.assertEqual(code, 200, body)
                    self.assertEqual([c["doc_id"] for c in body["chunks"]], ["d-embed"])
                    hcode, health = _req(base, "/health")
                    self.assertEqual(hcode, 200, health)
                    self.assertEqual(health["embed"]["pending"], 1)
                    self.assertNotIn("pending_without_chunks_error", health["embed"])
                    before = len(closed)
                    self.assertGreaterEqual(before, 2)
                    with mock.patch.object(docstore, "embed_model_state", side_effect=RuntimeError("boom")):
                        with self.assertRaises(RuntimeError):
                            app.embed_health()
                    self.assertEqual(len(closed), before + 1)
            finally:
                store.close()


class StoreUnavailableReadTests(unittest.TestCase):

    READ_ROUTES = [
        "/recall?query=x&owner=u", "/domains?owner=u", "/view?owner=u",
        "/ledger?owner=u", "/share?owner=u", "/coupling?owner=u&a=a&b=b",
        "/promote-candidates?owner=u", "/suggest-ties?owner=u&node=concept:a",
        "/diagnose?owner=u", "/merge-candidates?owner=u", "/merge-rejections?owner=u",
        "/neighbors?owner=u&node=concept:a",
        "/path?owner=u&a=concept:a&b=concept:b", "/learner?owner=u",
        "/graph?owner=u&layout=none", "/search?query=x", "/decide?topic=t",
        "/doc?id=d1", "/docs?owner=u", "/conventions?owner=u", "/nav-tree?owner=u",
        "/doc/highlights?doc_id=d1&concept_id=concept:a",
        "/doc/context?owner=u&doc_id=d1",
        "/node-context?owner=u&node=concept:a", "/brief?owner=u&query=x",
        "/edge-context?owner=u&src=concept:a&dst=concept:b&type=RELATED_TO",
        "/ledger-drilldown?owner=u&domain=d&mark=m",
        "/docs-in-range?owner=u&start=2020-01-01&end=2030-01-01",
        "/sync/domains?owner=u", "/sync/pull-delta?owner=u",
        "/sync/docs-export?owner=u", "/embed/pending", "/owner-stats",
    ]

    def test_read_routes_refuse_instead_of_answering_empty(self):
        with cli_store(None), running_server(_app(store=None)) as base:
            for path in self.READ_ROUTES:
                code, obj = _req(base, path)
                self.assertEqual(code, 503, f"{path} 가 읽을 수 없는 스토어에 {code} 로 답했다")
                self.assertFalse(obj.get("executed", False), path)
                self.assertEqual(obj.get("error"), "no reachable store", path)
                for empty_field in ("nodes", "rows", "chunks", "docs", "items"):
                    self.assertNotIn(empty_field, obj, f"{path} 가 {empty_field} 를 실었다")

    def test_refusal_carries_the_open_error(self):
        from store.embedded_backend import EmbeddedBackend
        old = EmbeddedBackend.last_open_error
        EmbeddedBackend.last_open_error = (
            "RuntimeError: IO exception: Could not set lock on file (Error: 33)")
        try:
            with cli_store(None), running_server(_app(store=None)) as base:
                code, obj = _req(base, "/graph?owner=u&layout=none")
                self.assertEqual(code, 503)
                self.assertIn("Could not set lock", obj["open_error"])
        finally:
            EmbeddedBackend.last_open_error = old

    def test_health_still_answers_200(self):
        with cli_store(None), running_server(_app(store=None)) as base:
            code, obj = _req(base, "/health", token=None)
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "degraded")

    WRITE_ROUTES = [
        ("/pin", {"node": "concept:a"}), ("/tag", {"node": "concept:a", "tags": ["x"]}),
        ("/touch", {"node": "concept:a"}), ("/activate", {"node": "concept:a"}),
        ("/backup", {"out": "x.vincpack"}), ("/ingest", {"nodes": []}),
        ("/delete", {"id": "concept:a"}),
        ("/delete-edge", {"src": "concept:a", "dst": "concept:b", "type": "RELATED_TO"}),
        ("/merge-nodes", {"a": "concept:a", "b": "concept:b"}),
        ("/merge-reject", {"a": "concept:a", "b": "concept:b"}),
        ("/doc/put", {"text": "x"}), ("/doc/delete", {"doc_id": "d1"}),
        ("/conventions/build", {}), ("/doc/put-file", {"name": "a.md", "bytes_b64": ""}),
        ("/doc/extract", {"doc_id": "d1"}), ("/doc/reembed", {"doc_id": "d1"}),
        ("/evidence/backfill", {}), ("/embed/apply", {"items": []}),
        ("/domain/rename", {"src": "a", "dst": "b"}),
        ("/sync/domains", {"domains": []}), ("/sync/apply-delta", {"delta": {}}),
        ("/sync/docs-apply", {"docs": []}), ("/sync/purge-owner", {"owner": "user:u"}),
        ("/sync", {"token": "vinc_sk_x"}),
        ("/ingest/recall", {"items": []}),
    ]

    def test_write_routes_refuse_instead_of_raising_attributeerror(self):
        with cli_store(None), running_server(_app(store=None)) as base:
            for path, body in self.WRITE_ROUTES:
                code, obj = _req(base, path, method="POST", body=body)
                self.assertEqual(code, 503,
                                 f"{path} 가 쓸 수 없는 스토어에 {code} 로 답했다")
                self.assertFalse(obj.get("executed", False), path)
                self.assertEqual(obj.get("error"), "no reachable store", path)
                self.assertNotIn("NoneType", json.dumps(obj), path)

    def test_write_refusal_carries_the_open_error(self):
        from store.embedded_backend import EmbeddedBackend
        old = EmbeddedBackend.last_open_error
        EmbeddedBackend.last_open_error = (
            "RuntimeError: Storage exception: Checksum verification failed, "
            "the WAL file is corrupted.")
        try:
            with cli_store(None), running_server(_app(store=None)) as base:
                code, obj = _req(base, "/sync", method="POST",
                                 body={"token": "vinc_sk_x"})
                self.assertEqual(code, 503)
                self.assertIn("WAL file is corrupted", obj["open_error"])
        finally:
            EmbeddedBackend.last_open_error = old

    def test_store_free_writes_still_answer(self):
        with cli_store(None), running_server(_app(store=None)) as base:
            for path, body in (("/connect/start", {}),):
                code, _ = _req(base, path, method="POST", body=body)
                self.assertNotEqual(code, 503,
                                    f"{path} 는 스토어 없이도 답해야 한다")

    def test_unknown_post_route_is_still_404_not_503(self):
        with cli_store(None), running_server(_app(store=None)) as base:
            code, _ = _req(base, "/nope", method="POST", body={})
            self.assertEqual(code, 404)

    def test_writes_pass_through_when_the_store_is_open(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, _ = _req(base, "/sync/domains", method="POST", body={"domains": []})
            self.assertNotEqual(code, 503)

    def test_open_store_is_still_the_signal_for_a_live_store(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, obj = _req(base, "/graph?owner=u&layout=none")
            self.assertEqual(code, 200)
            self.assertTrue(obj["executed"])


class EquivalenceTests(unittest.TestCase):

    GET_CASES = [
        ("/learner?owner=u", ["learner", "--owner", "u"]),
        ("/graph?owner=u", ["graph", "--owner", "u"]),
        ("/plan/recall?query=x", ["plan", "recall", "--query", "x"]),
        ("/plan/decide?topic=t", ["plan", "decide", "--topic", "t"]),
    ]

    POST_CASES = [
        ("/pin", {"episode": "e1"}, ["pin", "--episode", "e1"]),
        ("/tag", {"episode": "e1", "tags": ["a", "b"]}, ["tag", "--episode", "e1", "--tags", "a,b"]),
        ("/touch", {"episode": "e1"}, ["touch", "--episode", "e1"]),
        ("/activate", {"owner": "u"}, ["activate", "--owner", "u"]),
    ]

    def test_get_endpoints_match_cli(self):
        with running_server(_app(store=_EmptyStore())) as base, cli_store(_EmptyStore()):
            for path, argv in self.GET_CASES:
                code, http_obj = _req(base, path)
                self.assertEqual(code, 200, path)
                self.assertEqual(http_obj, _cli_json(argv), f"불일치: {path}")

    def test_post_endpoints_match_cli(self):
        with running_server(_app(store=_EmptyStore())) as base, cli_store(_EmptyStore()):
            for path, body, argv in self.POST_CASES:
                code, http_obj = _req(base, path, method="POST", body=body)
                self.assertEqual(code, 200, path)
                self.assertEqual(http_obj, _cli_json(argv), f"불일치: {path}")


class CursorRouteTests(unittest.TestCase):

    class _Store:
        driver_name = "fake"
        def __init__(self):
            self.rows = [{"id": f"d#{i:05d}", "text": f"본문 {i}", "score": float(99 - i)}
                         for i in range(30)]
        def reader_view(self): return self
        def fulltext_search(self, t, k, f=None): return [dict(r) for r in self.rows[:int(k)]]
        def run(self, cypher, params=None): return []
        def close(self): pass

    def test_무효_커서는_400_명시_오류다(self):
        with running_server(_app(store=self._Store())) as base:
            code, obj = _req(base, "/search?query=x&cursor=%EC%93%B0%EB%A0%88%EA%B8%B0")
            self.assertEqual(code, 400, "무효 커서가 200 으로 조용히 폴백했다")
            self.assertTrue(str(obj.get("error", "")).startswith("invalid_cursor"))
            self.assertEqual(obj.get("rows"), [])

    def test_next_cursor_로_이어_읽으면_누락_중복이_없다(self):
        import urllib.parse
        with running_server(_app(store=self._Store())) as base:
            code, page1 = _req(base, "/search?query=x&top_k=10")
            self.assertEqual(code, 200)
            self.assertTrue(page1["has_more"])
            self.assertEqual(page1["total_count"], 30)
            cur = urllib.parse.quote(page1["next_cursor"], safe="")
            code, page2 = _req(base, f"/search?query=x&top_k=10&cursor={cur}")
            self.assertEqual(code, 200)
            ids1 = {r["id"] for r in page1["rows"]}
            ids2 = {r["id"] for r in page2["rows"]}
            self.assertEqual(len(ids1), 10)
            self.assertEqual(len(ids2), 10)
            self.assertFalse(ids1 & ids2, "페이지 사이에 중복이 있다")


class ResponsivenessTests(unittest.TestCase):

    def test_read_responds_while_job_running(self):
        app = _app(store=_EmptyStore())
        release = threading.Event()
        started = threading.Event()

        def slow():
            started.set()
            release.wait(2.0)
            return {"done": True}

        with running_server(app) as base:
            job = app.jobs.submit("slow", slow)
            self.assertTrue(started.wait(1.0), "잡이 시작되지 않음")
            self.assertFalse(job._done.is_set(), "잡이 이미 끝남 — 테스트 무효")
            code, obj = _req(base, "/recall?owner=u")
            self.assertEqual(code, 200)
            self.assertIn("executed", obj)
            self.assertEqual(app.jobs.get(job.id).status, "running")
            release.set()
            job._done.wait(2.0)


class AsyncJobTests(unittest.TestCase):
    def test_ingest_returns_202_and_pollable(self):
        app = VincApp(store=_EmptyStore(), auth=SessionAuth(_TOKEN), ingest={
            "recall": lambda store, body: {"engine": "recall", "executed": True,
                                           "ingested": len(body.get("episodes") or [])}})
        with running_server(app) as base:
            code, obj = _req(base, "/ingest/recall", method="POST",
                             body={"episodes": [{"episode_id": "x"}]})
            self.assertEqual(code, 202)
            jid = obj["job_id"]
            for _ in range(50):
                s, jobj = _req(base, f"/jobs/{jid}")
                if jobj["status"] in ("done", "error"):
                    break
            self.assertEqual(jobj["status"], "done", jobj)
            self.assertEqual(jobj["result"]["ingested"], 1)

    def test_unknown_ingest_engine_400(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, _ = _req(base, "/ingest/bogus", method="POST", body={})
            self.assertEqual(code, 400)

    def test_backup_missing_out_400(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, _ = _req(base, "/backup", method="POST", body={})
            self.assertEqual(code, 400)


class FakeStoreDataTests(unittest.TestCase):

    class _Reader:
        def __init__(self, rows): self._rows = rows
        def run(self, cypher, params=None): return list(self._rows)
        def fulltext_search(self, t, k, f=None): return list(self._rows)[:k]
        def vector_search(self, e, k, f=None): return list(self._rows)[:k]
        def close(self): pass

    class _Store:
        driver_name = "fake"
        def __init__(self, rows): self.rows = rows; self.writes = []
        def reader_view(self): return FakeStoreDataTests._Reader(self.rows)
        def run(self, cypher, params=None): self.writes.append((cypher, params)); return list(self.rows)
        def close(self): pass

    def test_recall_returns_reader_rows(self):
        rows = [{"id": "a", "title": "A"}]
        app = _app(store=self._Store(rows))
        with running_server(app) as base:
            code, obj = _req(base, "/recall?owner=u")
            self.assertEqual(code, 200)
            self.assertTrue(obj["executed"])
            self.assertEqual(obj["rows"], rows)

    def test_pin_write_goes_through_writer(self):
        store = self._Store([{"id": "a", "pinned": True}])
        app = _app(store=store)
        with running_server(app) as base:
            code, obj = _req(base, "/pin", method="POST", body={"episode": "a"})
            self.assertEqual(code, 200)
            self.assertTrue(obj["executed"])
            self.assertTrue(any("SET e.pinned" in c for c, _ in store.writes))


@contextlib.contextmanager
def _encode_stub(vector, *, seen: dict | None = None, delay: float = 0.0,
                 runtime: str | None = None, build: str | None = None,
                 model: str | None = None):
    import json as _json
    import threading as _th
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from api import encoder_client as _ec
    saved_runtime = _ec._ENCODER_RUNTIME
    saved_build = _ec._ENCODER_BUILD
    if not saved_runtime:
        _ec._ENCODER_RUNTIME = "test-runtime"
    if not saved_build:
        _ec._ENCODER_BUILD = "test-build"
    runtime = _ec._ENCODER_RUNTIME if runtime is None else runtime
    build = _ec._ENCODER_BUILD if build is None else build

    class _H(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def do_POST(self):
            if delay:
                time.sleep(delay)
            n = int(self.headers.get("Content-Length") or 0)
            body = _json.loads(self.rfile.read(n) or b"{}")
            if seen is not None:
                seen.update(body)
                seen["_authorization"] = self.headers.get("Authorization")
            reply = {"vectors": [list(vector)], "encoder_runtime": runtime,
                     "encoder_build": build}
            if model is not None:
                reply["model"] = model
            out = _json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    _th.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
        _ec._ENCODER_RUNTIME = saved_runtime
        _ec._ENCODER_BUILD = saved_build


class QueryEmbeddingWiringTests(unittest.TestCase):

    class _Reader:
        scoped_chunk_search = True

        def __init__(self, outer): self.o = outer
        def run(self, cypher, params=None): return []
        def fulltext_search(self, t, k, f=None): return [{"id": "c1", "text": "본문", "score": 1.0}]
        def vector_search(self, e, k, f=None):
            self.o.seen_vec.append(list(e))
            return [{"id": "c1", "text": "본문", "distance": 0.1}]
        def close(self): pass

    class _Store:
        driver_name = "fake"
        def __init__(self, outer): self.o = outer
        def reader_view(self): return QueryEmbeddingWiringTests._Reader(self.o)
        def run(self, cypher, params=None): return []
        def close(self): pass

    def setUp(self):
        self.seen_vec = []
        self._saved = {k: os.environ.get(k)
                       for k in ("VINC_EMBED_ENCODE", "VINC_EMBED_ENCODE_TIMEOUT",
                                 "VINC_EMBED_ENCODE_TOKEN")}
        from api import encoder_client as ec
        from api import server as srv
        self.srv = srv
        self.ec = ec
        self._consts = {k: getattr(ec, k) for k in
                        ("_QVEC_TIMEOUT", "_QVEC_COLD_TIMEOUT")}

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in self._consts.items():
            setattr(self.ec, k, v)

    def _search(self):
        app = _app(store=self._Store(self))
        try:
            return app.read_search({"query": "양자역학", "owner": "u"})[1]
        finally:
            app.jobs.shutdown(drain=True)

    def test_창구가_없으면_시도조차_안_하고_FTS_로_답한다(self):
        os.environ.pop("VINC_EMBED_ENCODE", None)
        res = self._search()
        self.assertEqual(res.get("arms"), "fts")
        self.assertFalse(res.get("vector_note"), "시도하지 않았는데 사유가 남았다")
        self.assertEqual(self.seen_vec, [], "창구가 없는데 벡터 팔이 돌았다")

    def test_창구가_있으면_벡터_팔이_실제로_돈다(self):
        with _encode_stub([0.5, 0.5, 0.0, 0.0]) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            res = self._search()
        self.assertEqual(res.get("arms"), "fts+vector",
                         "쿼리 임베딩이 흐르지 않는다 — write-only 회귀")
        self.assertEqual(self.seen_vec, [[0.5, 0.5, 0.0, 0.0]],
                         "vector_search 가 받은 벡터가 창구 응답과 다르다")

    def test_remote_runtime_mismatch_does_not_label_an_old_vector_as_new(self):
        with _encode_stub([0.5, 0.5, 0.0, 0.0], runtime="old-encoder") as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            res = self._search()
        self.assertEqual(res.get("arms"), "fts")
        self.assertIn("remote encoder runtime differs", res.get("vector_note") or "")
        self.assertEqual(self.seen_vec, [])

    def _search_with_stored_model(self, stored, **stub):
        from unittest import mock
        state = {"stored": stored, "migrating": False, "pending": 0}
        with mock.patch.object(self.srv.docstore, "embed_model_state",
                               return_value=state), \
                _encode_stub([0.5, 0.5, 0.0, 0.0], **stub) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            return self._search()

    def test_창구의_모델이_저장_모델과_다르면_벡터_팔을_뺀다(self):
        res = self._search_with_stored_model("BAAI/bge-m3", model="intfloat/multilingual-e5-base")
        self.assertEqual(res.get("arms"), "fts")
        self.assertIn("differs from the stored vectors' model", res.get("vector_note") or "")
        self.assertEqual(self.seen_vec, [], "다른 모델의 질의 벡터로 벡터 팔이 돌았다")

    def test_모델이_같거나_한쪽을_모르면_막지_않는다(self):
        for stored, model in (("BAAI/bge-m3", "BAAI/bge-m3"),
                              ("BAAI/bge-m3", None),
                              ("", "BAAI/bge-m3")):
            self.seen_vec.clear()
            res = self._search_with_stored_model(stored, model=model)
            self.assertEqual(res.get("arms"), "fts+vector", (stored, model, res))

    def test_remote_build_mismatch_with_same_runtime_refuses_old_model(self):
        with _encode_stub([0.5, 0.5, 0.0, 0.0], build="old-build") as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            res = self._search()
        self.assertEqual(res.get("arms"), "fts")
        self.assertIn("remote encoder build differs", res.get("vector_note") or "")
        self.assertEqual(self.seen_vec, [])

    def test_local_encoder_without_deployment_build_still_serves_vectors(self):
        from api import encoder_client as ec
        saved_build = ec._ENCODER_BUILD
        saved_required = ec._ENCODER_BUILD_REQUIRED
        saved_runtime = ec._ENCODER_RUNTIME
        remote_runtime = saved_runtime or "test-runtime"
        try:
            with _encode_stub([0.5, 0.5, 0.0, 0.0], build="") as url:
                ec._ENCODER_BUILD = ""
                ec._ENCODER_BUILD_REQUIRED = False
                ec._ENCODER_RUNTIME = ""
                os.environ["VINC_EMBED_ENCODE"] = url
                res = self._search()
            self.assertEqual(res.get("arms"), "fts+vector")
            self.assertEqual(ec._ENCODER_RESPONSE_RUNTIME.get(), remote_runtime)
        finally:
            ec._ENCODER_BUILD = saved_build
            ec._ENCODER_BUILD_REQUIRED = saved_required
            ec._ENCODER_RUNTIME = saved_runtime

    def test_창구가_죽어도_검색은_답하고_사유를_남긴다(self):
        os.environ["VINC_EMBED_ENCODE"] = "http://127.0.0.1:9"
        self.ec._QVEC_TIMEOUT = 0.3
        self.ec._QVEC_COLD_TIMEOUT = 0.3
        res = self._search()
        self.assertEqual(res.get("arms"), "fts")
        self.assertTrue(res.get("vector_note"), "조용히 강등됐다 — 사유가 없다")
        self.assertEqual(self.seen_vec, [])

    def test_모델_이행_중에는_벡터_팔을_쓰지_않는다(self):
        def _meta_rows(cypher):
            if "_SchemaMeta" in cypher:
                return [{"v": "model-A"}]
            if "needs_embed" in cypher:
                return [{"c": 7}]
            return []

        class _MigReader(QueryEmbeddingWiringTests._Reader):
            def run(self, cypher, params=None):
                return _meta_rows(cypher)

        class _MigStore(QueryEmbeddingWiringTests._Store):
            def reader_view(self):
                return _MigReader(self.o)

            def run(self, cypher, params=None):
                return _meta_rows(cypher)

        with _encode_stub([1.0, 0, 0, 0]) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            app = _app(store=_MigStore(self))
            try:
                res = app.read_search({"query": "양자역학", "owner": "u"})[1]
            finally:
                app.jobs.shutdown(drain=True)
        self.assertEqual(res.get("arms"), "fts", "이행 중인데 벡터 팔이 돌았다")
        self.assertIn("migration", res.get("vector_note") or "",
                      "이행 때문이라는 사유가 응답에 없다 — 조용한 강등")
        self.assertEqual(res.get("embed_migration"), {"pending": 7},
                         "이행 진행도(embed_migration.pending)가 구조화되지 않았다")
        self.assertEqual(self.seen_vec, [])

    def _probe_while_computing(self, state, probe):
        from unittest import mock
        app = _app(store=self._Store(self))
        out = []

        def hook(_reader, **_kw):
            if not out:
                out.append(None)
                t = threading.Thread(target=lambda: out.append(probe(app)))
                t.start()
                t.join(5)
            return state

        try:
            with mock.patch.object(self.srv.docstore, "embed_model_state", side_effect=hook):
                app._embed_migrating()
        finally:
            app.jobs.shutdown(drain=True)
        self.assertEqual(len(out), 2, "끼어든 스레드가 끝나지 않았다")
        return out[1]

    def test_계산_중에_들어온_검색도_이행_중임을_본다(self):
        note = self._probe_while_computing(
            {"stored": "model-A", "migrating": True, "pending": 7},
            lambda app: app._embed_migrating())
        self.assertIn("migration", note, "계산이 끝나기 전에 '이행 아님'이 게시됐다")

    def test_계산_중에_들어온_검색도_저장_모델과_대조한다(self):
        with _encode_stub([0.5, 0.5, 0.0, 0.0], model="intfloat/multilingual-e5-base") as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            vec, note = self._probe_while_computing(
                {"stored": "BAAI/bge-m3", "migrating": False, "pending": 0},
                lambda app: app._query_embedding("양자역학"))
        self.assertIsNone(vec, "계산 창 안에서 모델 대조가 건너뛰어졌다")
        self.assertIn("differs from the stored vectors' model", note)

    def test_일상_편집의_pending_은_벡터_팔을_내리지_않는다(self):
        def _meta_rows(cypher, params):
            if "_SchemaMeta" in cypher:
                k = (params or {}).get("k")
                return [{"v": "model-A"}] if k == "embed_model" else []
            if "needs_embed" in cypher:
                return [{"c": 1}]
            return []

        class _EditReader(QueryEmbeddingWiringTests._Reader):
            def run(self, cypher, params=None):
                r = _meta_rows(cypher, params)
                return r if r else super().run(cypher, params)

        class _EditStore(QueryEmbeddingWiringTests._Store):
            def reader_view(self):
                return _EditReader(self.o)

            def run(self, cypher, params=None):
                return _meta_rows(cypher, params)

        with _encode_stub([1.0, 0, 0, 0]) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            app = _app(store=_EditStore(self))
            try:
                res = app.read_search({"query": "양자역학", "owner": "u"})[1]
            finally:
                app.jobs.shutdown(drain=True)
        self.assertEqual(res.get("arms"), "fts+vector",
                         "편집 1건의 pending 이 벡터 팔을 내렸다 — 과잉 게이트")
        self.assertFalse(res.get("vector_note"), res.get("vector_note"))
        self.assertEqual(self.seen_vec, [[1.0, 0, 0, 0]])

    def test_쿼리에는_query_kind_로_요청한다(self):
        seen: dict = {}
        with _encode_stub([1.0, 0.0, 0.0, 0.0], seen=seen) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            self._search()
        self.assertEqual(seen.get("kind"), "query", f"kind 가 틀렸다: {seen}")
        self.assertEqual(seen.get("texts"), ["양자역학"])

    def test_창구에_토큰이_필요하면_실어_보낸다(self):
        seen: dict = {}
        with _encode_stub([1.0, 0.0, 0.0, 0.0], seen=seen) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            os.environ["VINC_EMBED_ENCODE_TOKEN"] = "s3cret"
            self._search()
        self.assertEqual(seen.get("_authorization"), "Bearer s3cret",
                         f"인코더 토큰을 안 실었다: {seen.get('_authorization')!r}")

    def test_토큰이_없으면_헤더를_붙이지_않는다(self):
        seen: dict = {}
        with _encode_stub([1.0, 0.0, 0.0, 0.0], seen=seen) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            os.environ.pop("VINC_EMBED_ENCODE_TOKEN", None)
            self._search()
        self.assertIsNone(seen.get("_authorization"))


class BriefArmsTests(unittest.TestCase):

    def setUp(self):
        self.seen_vec = []
        self._saved = os.environ.get("VINC_EMBED_ENCODE")
        self._saved_to = os.environ.get("VINC_EMBED_ENCODE_TIMEOUT")

    def tearDown(self):
        for k, v in (("VINC_EMBED_ENCODE", self._saved),
                     ("VINC_EMBED_ENCODE_TIMEOUT", self._saved_to)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _brief(self, store=None):
        app = _app(store=store or QueryEmbeddingWiringTests._Store(self))
        try:
            return app.read_brief({"query": "양자역학", "owner": "u"})[1]
        finally:
            app.jobs.shutdown(drain=True)

    def test_창구가_있으면_brief_도_두_팔을_말한다(self):
        with _encode_stub([0.5, 0.5, 0.0, 0.0]) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            res = self._brief()
        self.assertEqual(res.get("arms"), "fts+vector",
                         "brief 가 어느 팔이 돌았는지 말하지 않는다")

    def test_창구가_죽으면_brief_도_강등을_말한다(self):
        os.environ["VINC_EMBED_ENCODE"] = "http://127.0.0.1:9"
        os.environ["VINC_EMBED_ENCODE_TIMEOUT"] = "0.3"
        res = self._brief()
        self.assertEqual(res.get("arms"), "fts", "벡터 팔이 죽었는데 brief 는 침묵했다")
        self.assertTrue(res.get("vector_note"), "조용히 강등됐다 — 사유가 없다")

    def test_창구가_없으면_빈_필드를_붙이지_않는다(self):
        os.environ.pop("VINC_EMBED_ENCODE", None)
        res = self._brief()
        self.assertEqual(res.get("arms"), "fts")
        self.assertFalse(res.get("vector_note"), "시도하지 않았는데 사유가 남았다")



    def test_FTS_잔해면_청크_팔이_섰다고_말하고_빌드를_걸지_않는다(self):
        built = []

        class _FtsRemnantReader(QueryEmbeddingWiringTests._Reader):
            fts_index_remnant = True

            def run(self, cypher, params=None):
                return [{"c": 3}] if "count(" in cypher else []

            def fulltext_search(self, t, k, f=None):
                raise RuntimeError("Binder exception: Table Chunk doesn't have an index "
                                   "with name chunk_ft.")

            def ensure_search_indexes(self, *, dim=None):
                built.append(dim)
                return {}

        class _FtsRemnantStore(QueryEmbeddingWiringTests._Store):
            def reader_view(self): return _FtsRemnantReader(self.o)

        os.environ.pop("VINC_EMBED_ENCODE", None)
        app = _app(store=_FtsRemnantStore(self))
        try:
            res = app.read_search({"query": "양자역학", "owner": "u"})[1]
        finally:
            app.jobs.shutdown(drain=True)
        self.assertTrue(str(res.get("error") or "").startswith("fts_index_remnant"), res)
        self.assertEqual(built, [], "다시 서지 않는 FTS 색인을 검색이 또 빌드하려 했다")

    def test_청크_팔이_통째로_죽으면_돌지_않은_팔의_이름을_안_단다(self):
        class _DeadReader(QueryEmbeddingWiringTests._Reader):
            def vector_search(self, e, k, f=None):
                raise RuntimeError("Binder exception: extension VECTOR 확장 미가용")

        class _DeadStore(QueryEmbeddingWiringTests._Store):
            def reader_view(self): return _DeadReader(self.o)

        with _encode_stub([1.0, 0.0, 0.0, 0.0]) as url:
            os.environ["VINC_EMBED_ENCODE"] = url
            app = _app(store=_DeadStore(self))
            try:
                got = {"search": app.read_search({"query": "양자역학", "owner": "u"})[1],
                       "brief": app.read_brief({"query": "양자역학", "owner": "u"})[1]}
            finally:
                app.jobs.shutdown(drain=True)
        for name, res in got.items():
            self.assertNotIn("vector", res.get("arms") or "",
                             f"{name}: 벡터 팔이 안 돌았는데 응답이 그 이름을 달았다")
            self.assertTrue(res.get("vector_note"),
                            f"{name}: 팔이 통째로 죽었는데 화면이 읽을 신호가 없다")
            self.assertIsNot(res.get("vector_rebuilding"), True,
                             f"{name}: 진짜 실패를 양성 재빌드와 같은 톤으로 그린다")


class QueryEmbeddingColdStartTests(unittest.TestCase):

    def setUp(self):
        from api import encoder_client as ec
        self.ec = ec
        self._consts = {k: getattr(ec, k) for k in
                        ("_QVEC_TIMEOUT", "_QVEC_COLD_TIMEOUT",
                         "_QVEC_WARM_WINDOW", "_QVEC_COLD_COOLDOWN")}
        ec._QVEC_TIMEOUT = 0.2
        ec._QVEC_COLD_TIMEOUT = 1.5
        ec._QVEC_WARM_WINDOW = 300.0
        ec._QVEC_COLD_COOLDOWN = 60.0
        self._saved_url = os.environ.get("VINC_EMBED_ENCODE")

    def tearDown(self):
        for k, v in self._consts.items():
            setattr(self.ec, k, v)
        if self._saved_url is None:
            os.environ.pop("VINC_EMBED_ENCODE", None)
        else:
            os.environ["VINC_EMBED_ENCODE"] = self._saved_url

    @contextlib.contextmanager
    def _app_at(self, url):
        os.environ["VINC_EMBED_ENCODE"] = url
        app = _app(_EmptyStore())
        try:
            yield app
        finally:
            app.jobs.shutdown(drain=True)

    def test_한_번도_성공_못_했으면_긴_상한으로_한_번_더_간다(self):
        with _encode_stub([1.0, 0.0], delay=0.6) as url, self._app_at(url) as app:
            vec, note = app._query_embedding("양자역학")
        self.assertEqual(vec, [1.0, 0.0], f"콜드스타트를 못 넘겼다: {note}")

    def test_방금_성공했으면_시간_초과를_바쁨으로_보고_안_기다린다(self):
        with _encode_stub([1.0, 0.0], delay=3.0) as url, self._app_at(url) as app:
            app.encoder._qvec_ok = time.monotonic()
            t0 = time.monotonic()
            vec, note = app._query_embedding("양자역학")
            elapsed = time.monotonic() - t0
        self.assertIsNone(vec)
        self.assertTrue(note, "조용히 강등됐다 — 사유가 없다")
        self.assertLess(elapsed, self.ec._QVEC_COLD_TIMEOUT,
                        "웜인데 긴 상한까지 기다렸다 — 바쁜 인코더에 사용자를 세웠다")

    def test_인코더가_죽어_있으면_긴_상한을_무는_질의는_하나뿐이다(self):
        with _encode_stub([1.0, 0.0], delay=3.0) as url, self._app_at(url) as app:
            t0 = time.monotonic()
            self.assertIsNone(app._query_embedding("q1")[0])
            first = time.monotonic() - t0
            t1 = time.monotonic()
            self.assertIsNone(app._query_embedding("q2")[0])
            second = time.monotonic() - t1
            self.assertGreater(app.encoder._qvec_cold_until, time.monotonic(),
                               "긴 시도가 실패했는데 쿨다운이 안 걸렸다")
        self.assertGreaterEqual(first, self.ec._QVEC_COLD_TIMEOUT,
                                "첫 질의가 긴 상한을 물지 않았다 — 시나리오가 안 섰다")
        self.assertLess(second, self.ec._QVEC_COLD_TIMEOUT,
                        "죽은 인코더에 두 번째 질의도 긴 상한을 물었다")

    def test_성공_한_번이_다음_시간_초과를_바쁨으로_바꾼다(self):
        with _encode_stub([1.0, 0.0]) as url, self._app_at(url) as app:
            self.assertEqual(app._query_embedding("양자역학")[0], [1.0, 0.0])
            self.assertFalse(app._claim_cold_retry(),
                             "방금 성공했는데 콜드 자격을 준다 — 성공이 기록되지 않았다")

    def test_긴_시도가_끝나면_다음_질의가_다시_자격을_얻는다(self):
        self.ec._QVEC_COLD_COOLDOWN = 0.0
        with _encode_stub([1.0, 0.0], delay=3.0) as url, self._app_at(url) as app:
            self.assertIsNone(app._query_embedding("q1")[0])
            self.assertTrue(app._claim_cold_retry(),
                            "긴 시도가 끝났는데 자격이 안 돌아온다 — 플래그가 샜다")

    def test_긴_상한은_한_번에_한_스레드만_문다(self):
        app = _app()
        try:
            self.assertTrue(app._claim_cold_retry(), "콜드인데 자격을 안 준다")
            self.assertFalse(app._claim_cold_retry(),
                             "이미 기다리는 스레드가 있는데 또 자격을 줬다")
        finally:
            app.jobs.shutdown(drain=True)


class IngestRouteTests(unittest.TestCase):

    class _Store:
        driver_name = "fake"
        def run(self, cypher, params=None):
            return []
        def close(self): pass

    def test_no_theme_id_required(self):
        app = _app(store=self._Store())
        with running_server(app) as base:
            code, obj = _req(base, "/ingest", method="POST", body={
                "nodes": [{"id": "concept:a", "type": "concept", "title": "A"}],
                "edges": []})
            self.assertEqual(code, 200)
            self.assertTrue(obj["executed"])
            self.assertEqual(obj["merged"]["nodes"], {"created": 1, "matched": 0})

    def test_no_store_refuses_instead_of_degrading(self):
        with running_server(_app()) as base:
            code, obj = _req(base, "/ingest", method="POST", body={
                "nodes": [{"id": "concept:a", "type": "concept", "title": "A"}]})
            self.assertEqual(code, 503)
            self.assertFalse(obj["executed"])
            self.assertEqual(obj["error"], "no reachable store")

    def test_ingest_and_ingest_fragment_are_the_same_path(self):
        app = _app(store=self._Store())
        with running_server(app) as base:
            a = _req(base, "/ingest", method="POST", body={
                "nodes": [{"id": "concept:x", "type": "concept"}]})[1]
            b = _req(base, "/ingest/fragment", method="POST", body={
                "nodes": [{"id": "concept:x", "type": "concept"}]})[1]
            self.assertEqual(a["merged"], b["merged"])


class ThemeTypeRouteTests(unittest.TestCase):

    def test_theme_routes_are_gone_and_types_reads_from_graph(self):
        app = _app(store=_EmptyStore())
        with running_server(app) as base:
            for method, path, body in (
                ("GET", "/themes", None),
                ("POST", "/themes", {"theme_id": "new-one", "title": "N"}),
                ("POST", "/themes/activate", {"theme_id": "fashion"}),
            ):
                code, _ = _req(base, path, method=method, body=body)
                self.assertEqual(code, 404, (method, path))
            code, obj = _req(base, "/types?status=proposed")
            self.assertEqual(code, 200)
            self.assertEqual(obj, {"types": []})

    def test_ratify_without_a_why_is_refused(self):
        app = _app(store=_EmptyStore())
        with running_server(app) as base:
            code, obj = _req(base, "/types/ratify", method="POST",
                             body={"name": "concept"})
            self.assertEqual(code, 400)
            self.assertEqual(obj["error"], "why_required")

    def test_types_works_without_theme_id(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, obj = _req(base, "/types")
            self.assertEqual(code, 200)
            self.assertEqual(obj, {"types": []})


class DeleteEdgeRouteTests(unittest.TestCase):
    def test_route_requires_fields(self):
        with running_server(_app(store=_EmptyStore())) as base:
            code, obj = _req(base, "/delete-edge", method="POST",
                             body={"from": "concept:a"})
            self.assertEqual(code, 400)
            code, obj = _req(base, "/delete-edge", method="POST",
                             body={"from": "concept:a", "to": "concept:b",
                                   "type": "relates_to"})
            self.assertEqual(code, 200)


class ConnectFlowTests(unittest.TestCase):

    def test_full_roundtrip_delivers_key_once(self):
        with running_server(_app()) as base:
            code, st = _req(base, "/connect/start", method="POST", body={})
            self.assertEqual(code, 200)
            state = st["state"]
            self.assertGreaterEqual(len(state), 32)
            code, obj = _req(base, f"/connect/status?state={state}")
            self.assertEqual((code, obj["status"]), (200, "pending"))
            code, obj = _req(base, "/connect/callback", method="POST", token=None,
                             body={"state": state, "key": "vinc_sk_abc123",
                                   "email": "u@example.com", "username": "someuser"})
            self.assertEqual((code, obj["status"]), (200, "ok"))
            code, obj = _req(base, f"/connect/status?state={state}")
            self.assertEqual(code, 200)
            self.assertEqual(obj["status"], "delivered")
            self.assertEqual(obj["key"], "vinc_sk_abc123")
            self.assertEqual(obj["email"], "u@example.com")
            self.assertEqual(obj["username"], "someuser")
            code, obj = _req(base, f"/connect/status?state={state}")
            self.assertEqual(obj["status"], "expired")

    def test_callback_username_optional_defaults_empty(self):
        with running_server(_app()) as base:
            _, st = _req(base, "/connect/start", method="POST", body={})
            state = st["state"]
            code, obj = _req(base, "/connect/callback", method="POST", token=None,
                             body={"state": state, "key": "vinc_sk_nouser",
                                   "email": "u@example.com"})
            self.assertEqual((code, obj["status"]), (200, "ok"))
            code, obj = _req(base, f"/connect/status?state={state}")
            self.assertEqual(obj["username"], "")

    def test_callback_carries_an_optional_mcp_key(self):
        with running_server(_app()) as base:
            for sent, want in (("vinc_sk_mcp123", "vinc_sk_mcp123"),
                               ("vinc_ro_mcp456", "vinc_ro_mcp456"),
                               ("not-a-key", ""), (None, "")):
                _, st = _req(base, "/connect/start", method="POST", body={})
                body = {"state": st["state"], "key": "vinc_sk_app", "email": "u@example.com"}
                if sent is not None:
                    body["mcp_key"] = sent
                code, obj = _req(base, "/connect/callback", method="POST", token=None, body=body)
                self.assertEqual((code, obj["status"]), (200, "ok"), sent)
                code, obj = _req(base, f"/connect/status?state={st['state']}")
                self.assertEqual((obj["status"], obj["key"], obj["mcp_key"]),
                                 ("delivered", "vinc_sk_app", want), sent)

    def test_callback_rejects_bad_state_key_and_reuse(self):
        with running_server(_app()) as base:
            _, st = _req(base, "/connect/start", method="POST", body={})
            state = st["state"]
            code, _ = _req(base, "/connect/callback", method="POST", token=None,
                           body={"state": "ghost", "key": "vinc_sk_x"})
            self.assertEqual(code, 400)
            code, _ = _req(base, "/connect/callback", method="POST", token=None,
                           body={"state": state, "key": "hunter2"})
            self.assertEqual(code, 400)
            code, _ = _req(base, "/connect/callback", method="POST", token=None,
                           body={"state": state, "key": "vinc_sk_ok"})
            self.assertEqual(code, 200)
            code, _ = _req(base, "/connect/callback", method="POST", token=None,
                           body={"state": state, "key": "vinc_sk_evil"})
            self.assertEqual(code, 400)

    def test_callback_origin_whitelist(self):
        with running_server(_app()) as base:
            _, st = _req(base, "/connect/start", method="POST", body={})
            state = st["state"]
            url = base + "/connect/callback"
            data = json.dumps({"state": state, "key": "vinc_sk_x"}).encode()
            r = urllib.request.Request(url, data=data, method="POST")
            r.add_header("Content-Type", "application/json")
            r.add_header("Origin", "https://evil.example")
            try:
                with urllib.request.urlopen(r, timeout=5) as resp:
                    code = resp.status
            except urllib.error.HTTPError as e:
                code = e.code
            self.assertEqual(code, 403)

    def test_start_and_status_require_auth(self):
        with running_server(_app()) as base:
            code, _ = _req(base, "/connect/start", method="POST", body={}, token=None)
            self.assertEqual(code, 401)
            code, _ = _req(base, "/connect/status?state=x", token=None)
            self.assertEqual(code, 401)

    def _preflight(self, base: str, origin: str):
        r = urllib.request.Request(base + "/connect/callback", method="OPTIONS")
        r.add_header("Origin", origin)
        r.add_header("Access-Control-Request-Method", "POST")
        r.add_header("Access-Control-Request-Headers", "content-type")
        r.add_header("Access-Control-Request-Private-Network", "true")
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.headers.get("Access-Control-Allow-Private-Network")

    def test_preflight_grants_private_network_to_connect_origin(self):
        with running_server(_app()) as base:
            self.assertEqual(self._preflight(base, "https://vincs.io"), "true")

    def test_preflight_denies_private_network_to_others(self):
        with running_server(_app()) as base:
            self.assertIsNone(self._preflight(base, "https://evil.example"))


class DocPutValidationTests(unittest.TestCase):
    def test_bad_create_does_not_reach_document_write(self):
        from unittest.mock import patch
        with running_server(_app(_EmptyStore())) as base, patch("api.docstore.put_doc") as put:
            for fields in ({"title": "A"}, {"text": None, "title": "A"},
                           {"text": [], "title": "A"}, {"text": "body", "title": ""},
                           {"text": "body", "title": "   "},
                           {"text": "body", "title": "", "id": "new-doc"}):
                with self.subTest(fields=fields):
                    code, res = _req(base, "/doc/put", method="POST",
                                     body={"owner": "user:a", **fields})
                    self.assertEqual(code, 400, res)
                    self.assertFalse(res["executed"])
            put.assert_not_called()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DocRouteE2E(unittest.TestCase):

    def setUp(self):
        import os
        import tempfile
        from store.config import load_config
        from store.backend import open_store
        self._tmp = tempfile.mkdtemp()
        self._saved = {k: os.environ.get(k) for k in
                       ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ.pop("MEMORY_DATA_DIR", None)
        import os as _os
        self.store = open_store(load_config({"data_dir": _os.path.join(self._tmp, "store")}))
        self.assertIsNotNone(self.store, "임베디드 스토어 open 실패")
        self.store.provision(dim=4)
        self.app = VincApp(store=self.store, auth=SessionAuth(_TOKEN))

    def tearDown(self):
        import os
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_reembed_without_stack_keeps_write_queue_alive(self):
        with running_server(self.app) as base:
            code, put = _req(base, "/doc/put", method="POST",
                             body={"owner": "user:a", "text": "# 회귀\n\n본문.\n",
                                   "title": "회귀"})
            self.assertEqual(code, 200)
            did = put["doc_id"]
            code, re_ = _req(base, "/doc/reembed", method="POST",
                             body={"owner": "user:a", "id": did})
            self.assertEqual(code, 200, f"reembed 가 500 을 냈다: {re_}")
            if not re_.get("executed"):
                self.assertIn("note", re_, "강등이면 사유를 밝혀야 한다")
            code, ex = _req(base, "/doc/extract", method="POST",
                            body={"owner": "user:a", "id": did, "apply": False})
            self.assertEqual(code, 200, "reembed 뒤 쓰기 큐가 죽었다(워커 사망 회귀)")
            self.assertTrue(ex.get("executed"))
            code, docs = _req(base, "/docs?owner=user:a")
            self.assertEqual(code, 200)

    def test_saved_title_is_findable_without_body_or_node_matches(self):
        title = "QA-TEST 01 stressed user"
        with running_server(self.app) as base:
            code, saved = _req(base, "/doc/put", method="POST", body={
                "owner": "user:a", "title": title, "text": "An unrelated body."})
            self.assertEqual(code, 200)
            _req(base, "/doc/put", method="POST", body={
                "owner": "user:b", "title": title, "text": "Other account."})
            from urllib.parse import urlencode
            params = urlencode({"owner": "user:a", "title": title.lower(), "detail": "summary"})
            code, matches = _req(base, "/docs?" + params)
            self.assertEqual(code, 200)
            self.assertEqual([d["doc_id"] for d in matches["docs"]], [saved["doc_id"]])
            self.assertEqual(matches["docs"][0]["title"], title)
            _, no_match = _req(base, "/docs?" + urlencode({"owner": "user:a", "title": "QA-TEST"}))
            self.assertEqual(no_match["docs"], [])
            _, kept = _req(base, "/doc/put", method="POST", body={
                "owner": "user:a", "id": saved["doc_id"], "text": "An unrelated body."})
            self.assertEqual(kept["title"], title)
            code, cleared = _req(base, "/doc/put", method="POST", body={
                "owner": "user:a", "id": saved["doc_id"], "title": "", "text": "An unrelated body."})
            self.assertEqual(code, 200)
            self.assertEqual(cleared["title"], "")
            code, untitled = _req(base, "/doc/put", method="POST", body={
                "owner": "user:a", "id": "cli.beta", "title": None, "text": "Beta body."})
            self.assertEqual(code, 200)
            self.assertTrue(untitled["executed"])

    def test_doc_crud_over_http(self):
        text = "# HTTP 편집\n\n" + "정본 편집 표면 왕복. " * 60
        with running_server(self.app) as base:
            code, put = _req(base, "/doc/put", method="POST",
                             body={"owner": "user:a", "text": text, "title": "t"})
            self.assertEqual(code, 200)
            did = put["doc_id"]
            self.assertTrue(put["executed"] and not put["skipped"])
            code, err = _req(base, "/doc/put", method="POST", body={"text": "x"})
            self.assertEqual(code, 400)
            code, got = _req(base, f"/doc?id={did}&owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(got["verified"])
            self.assertEqual(got["text"], text)
            code, lst = _req(base, "/docs?owner=user:a")
            self.assertEqual(code, 200)
            self.assertEqual(lst["count"], 1)
            code, put2 = _req(base, "/doc/put", method="POST",
                              body={"owner": "user:a", "text": "짧아짐", "id": did, "title": "t"})
            self.assertFalse(put2["skipped"])
            code, got2 = _req(base, f"/doc?id={did}&owner=user:a")
            self.assertEqual(got2["text"], "짧아짐")
            code, put3 = _req(base, "/doc/put", method="POST", body={
                "owner": "user:a", "id": did, "title": "t",
                "text": "---\ndomain: demo\n---\n# t\n\n## 개념하나\n\n"
                        "한 줄 핵심입니다.\n본문에서 개념하나를 다룬다.\n"})
            self.assertEqual(code, 200)
            code, prop = _req(base, "/doc/extract", method="POST",
                              body={"id": did, "owner": "user:a"})
            self.assertEqual(code, 200)
            self.assertEqual([c["title"] for c in prop["candidates"]], ["개념하나"])
            code, ap = _req(base, "/doc/extract", method="POST",
                            body={"id": did, "owner": "user:a", "apply": True})
            self.assertEqual(ap["applied"]["created"], 1)
            import urllib.parse as _up
            code, ctx = _req(base, "/node-context?node="
                             + _up.quote("concept:개념하나") + "&owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(ctx["executed"])
            self.assertEqual(ctx["one_liner"], "한 줄 핵심입니다.")
            self.assertEqual(ctx["arm"], "mentions")
            self.assertGreater(len(ctx["excerpts"]), 0)
            code, _ = _req(base, "/doc/extract", method="POST", body={"id": did})
            self.assertEqual(code, 400)
            self.store.run(
                "MERGE (x:Concept {concept_id:$i}) SET x.title='X', "
                "x.one_liner='엑스', x.owner_id='user:a'", {"i": _pk("concept:x")})
            self.store.run(
                "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
                "MERGE (a)-[r:DERIVES_FROM]->(b) SET r.evidence='근거 구절', "
                "r.confidence=0.6",
                {"a": _pk("concept:개념하나"), "b": _pk("concept:x")})
            code, ec = _req(base, "/edge-context?src=" + _up.quote("concept:개념하나")
                            + "&dst=concept:x&type=DERIVES_FROM&owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(ec["executed"])
            self.assertEqual(ec["evidence"], "근거 구절")
            self.assertEqual(ec["dst"]["title"], "X")
            code, bad = _req(base, "/edge-context?src=a&dst=b&type=MENTIONS&owner=user:a")
            self.assertFalse(bad["executed"])
            self.store.run("MERGE (c:Concept {concept_id:$i}) "
                           "SET c.stem='개념하나'", {"i": _pk("concept:개념하나")})
            code, hl = _req(base, "/doc/highlights?doc_id=" + did
                            + "&concept_id=" + _up.quote("concept:개념하나") + "&owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(hl["executed"])
            self.assertEqual(hl["method"], "tokens")
            self.store.run("MERGE (e:Episode {episode_id:$i}) SET e.owner_id='user:a', "
                           "e.title='EV', e.date='2026-05-15', e.domain='d'",
                           {"i": _pk("ev1")})
            code, rng = _req(base, "/docs-in-range?start=2026-05-01&end=2026-06-01&owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(rng["executed"])
            self.assertIn("ev1", {i["id"] for i in rng["items"]})
            code, nav = _req(base, "/nav-tree?owner=user:a")
            self.assertEqual(code, 200)
            self.assertTrue(nav["executed"])
            self.assertNotIn(did, {d["doc_id"] for d in nav["unfiled"]})
            landed = {d["node_id"] for g in nav["domains"] for d in g["docs"]}
            self.assertIn("concept:개념하나", landed)
            code, _ = _req(base, "/nav-tree")
            self.assertEqual(code, 400)
            code, dele = _req(base, "/doc/delete", method="POST",
                              body={"id": did, "owner": "user:a"})
            self.assertTrue(dele["executed"])
            code, gone = _req(base, f"/doc?id={did}&owner=user:a")
            self.assertIn("error", gone)

    def test_doc_put_carries_origin(self):
        with running_server(self.app) as base:
            body = {"owner": "user:a", "text": "# 파일\n\n본문.", "title": "노트"}
            code, a = _req(base, "/doc/put", method="POST",
                           body={**body, "origin": "notes.md"})
            self.assertEqual(code, 200)
            code, b = _req(base, "/doc/put", method="POST",
                           body={**body, "origin": "other.md"})
            self.assertEqual(code, 200)
            self.assertNotEqual(a["doc_id"], b["doc_id"])
            code, lst = _req(base, "/docs?owner=user:a")
            self.assertEqual(code, 200)
            by_origin = {d["origin"]: d["doc_id"] for d in lst["docs"]}
            self.assertEqual(by_origin.get("notes.md"), a["doc_id"])
            code, again = _req(base, "/doc/put", method="POST",
                               body={**body, "origin": "notes.md", "id": a["doc_id"]})
            self.assertTrue(again["executed"] and again["skipped"])
            code, kept = _req(base, "/doc/put", method="POST",
                              body={**body, "id": a["doc_id"]})
            self.assertEqual(code, 200)
            self.assertTrue(kept["skipped"])
            code, got = _req(base, f"/doc?id={a['doc_id']}&owner=user:a")
            self.assertEqual(got["origin"], "notes.md")
            code, cleared = _req(base, "/doc/put", method="POST",
                                 body={**body, "id": a["doc_id"], "origin": ""})
            self.assertEqual(code, 200)
            self.assertFalse(cleared["skipped"])
            self.assertEqual(cleared["replaced"], 0)
            code, got = _req(base, f"/doc?id={a['doc_id']}&owner=user:a")
            self.assertEqual(got["origin"], "")

    def test_doc_put_file_route(self):
        import base64 as _b64
        with running_server(self.app) as base:
            payload = "# 파일 입구\n\n본문 한 줄.\n".encode("utf-8")
            code, res = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "입구.md",
                "data_b64": _b64.b64encode(payload).decode()})
            self.assertEqual(code, 200, res)
            self.assertTrue(res["executed"], res)
            self.assertEqual(res["source_format"], "text")
            did = res["doc_id"]
            code, lst = _req(base, "/docs?owner=user:a")
            row = next(d for d in lst["docs"] if d["doc_id"] == did)
            self.assertEqual((row["title"], row["origin"]), ("입구", "입구.md"))
            code, got = _req(base, f"/doc?id={did}&owner=user:a")
            self.assertEqual(got["text"], payload.decode("utf-8"))
            code, cp = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "메모.txt",
                "data_b64": _b64.b64encode("한글 메모".encode("cp949")).decode()})
            self.assertTrue(cp["executed"], cp)
            code, got2 = _req(base, f"/doc?id={cp['doc_id']}&owner=user:a")
            self.assertEqual(got2["text"], "한글 메모")
            code, bad = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "sheet.xlsx",
                "data_b64": _b64.b64encode(b"PK\x03\x04").decode()})
            self.assertEqual(code, 200)
            self.assertFalse(bad["executed"])
            self.assertEqual(bad["error"], "unsupported_format")
            code, pdf = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "x.pdf",
                "data_b64": _b64.b64encode(b"%PDF-1.4\nnope").decode()})
            self.assertFalse(pdf["executed"])
            self.assertIn(pdf["error"], ("pdf_support_missing", "pdf_unreadable"))
            code, _ = _req(base, "/doc/put-file", method="POST",
                           body={"filename": "a.md", "data_b64": "aGk="})
            self.assertEqual(code, 400)
            code, _ = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "a.md", "data_b64": "!!not base64!!"})
            self.assertEqual(code, 400)
            code, _ = _req(base, "/doc/put-file", method="POST", body={
                "owner": "user:a", "filename": "a.md", "data_b64": ""})
            self.assertEqual(code, 400)

    def test_sync_docs_export_and_apply_routes(self):
        with running_server(self.app) as base:
            code, put = _req(base, "/doc/put", method="POST",
                             body={"owner": "user:a", "text": "동기화 본문.",
                                   "title": "S", "origin": "s.md"})
            self.assertEqual(code, 200)
            did = put["doc_id"]
            code, exp = _req(base, "/sync/docs-export?owner=user:a&since=0")
            self.assertEqual(code, 200, exp)
            self.assertEqual([d["doc_id"] for d in exp["docs"]], [did])
            self.assertGreaterEqual(exp["cursor"], 1)
            self.assertRegex(exp["clock"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
            from store import pkns
            code, other = _req(base, "/sync/docs-apply", method="POST",
                               body={"owner": "user:b", "payload": exp})
            self.assertEqual(code, 200, other)
            expected_other = (1, 0) if pkns.enabled() else (0, 1)
            self.assertEqual((other["applied"], other["skipped"]), expected_other)
            code, _ = _req(base, "/doc/delete", method="POST",
                           body={"id": did, "owner": "user:a"})
            self.assertEqual(code, 200)
            code, back = _req(base, "/sync/docs-apply", method="POST",
                              body={"owner": "user:a", "payload": exp})
            self.assertEqual(code, 200, back)
            self.assertEqual((back["applied"], back["skipped"]), (0, 1))
            from api import revstamp
            later = revstamp._fmt(revstamp._wall_ms() + 60_000)
            recreated = {**exp, "docs": [{**d, "updated_at": later} for d in exp["docs"]]}
            code, back = _req(base, "/sync/docs-apply", method="POST",
                              body={"owner": "user:a", "payload": recreated})
            self.assertEqual(code, 200, back)
            self.assertEqual(back["applied"], 1)
            code, got = _req(base, f"/doc?id={did}&owner=user:a")
            self.assertEqual(got["text"], "동기화 본문.")


if __name__ == "__main__":
    unittest.main()


class DebugPlanOptInTests(unittest.TestCase):

    class _Store:
        driver_name = "fake"
        def reader_view(self): return self
        def run(self, cypher, params=None): return []
        def close(self): pass

    def _get(self, path):
        with running_server(_app(store=self._Store())) as base:
            return _req(base, path)[1]

    def test_기본_응답에는_plan_이_없다(self):
        for path in ("/recall?query=x&owner=u", "/domains?owner=u"):
            res = self._get(path)
            self.assertNotIn("plan", res, f"{path} 가 plan 을 실었다")
            self.assertNotIn("u", str(res.get("plan") or ""), "owner 가 에코됐다")

    def test_debug_로만_열린다(self):
        res = self._get("/recall?query=x&owner=u&debug=true")
        self.assertEqual(res["plan"]["kind"], "recall")
        self.assertIn("cypher", res["plan"])

    def test_문자열_false_는_켜지지_않는다(self):
        for falsy in ("false", "0", "no", "off", ""):
            res = self._get(f"/recall?query=x&owner=u&debug={falsy}")
            self.assertNotIn("plan", res, f"debug={falsy!r} 인데 plan 이 실렸다")

    def test_plan_전용_라우트는_그대로다(self):
        res = self._get("/plan/recall?query=x")
        self.assertEqual(res["kind"], "recall")
        self.assertIn("cypher", res)


class EnvelopeAndDocListTests(unittest.TestCase):

    class _Store:
        driver_name = "fake"
        def __init__(self, n=0): self.n = n
        def reader_view(self): return self
        def run(self, cypher, params=None):
            if "MATCH (d:_DocMeta)" in cypher and "RETURN d.doc_id" in cypher:
                return [{"doc_id": f"d{i:03d}", "title": f"문서 {i}", "origin": "o",
                         "chunks": 3, "updated_at": f"2026-08-{(i % 28) + 1:02d}",
                         "needs_embed": 0, "created_at": "", "content_time": ""}
                        for i in range(self.n)]
            return []
        def close(self): pass

    def _get(self, path, n=0):
        with running_server(_app(store=self._Store(n))) as base:
            return _req(base, path)[1]

    def test_kind_가_모든_봉투에_있다(self):
        cases = {
            "/recall?query=x&owner=u": "recall",
            "/domains?owner=u": "domains",
            "/graph?owner=u&seed=concept:a": "graph",
            "/suggest-ties?owner=u&node=concept:a": "suggest_ties",
        }
        for path, kind in cases.items():
            res = self._get(path)
            self.assertEqual(res.get("kind"), kind, f"{path} 봉투에 kind 가 없다: {res}")
            self.assertIn("executed", res, f"{path} 에 executed 가 없다")

    def test_문서_목록_기본은_전량이다__navtree_보호(self):
        res = self._get("/docs?owner=u", n=40)
        self.assertEqual(res["count"], 40)
        self.assertNotIn("has_more", res, "전량 호출의 응답 형태가 바뀌었다")
        self.assertIn("topics", res["docs"][0], "full 인데 파생 필드가 빠졌다")

    def test_limit_을_주면_잘리고_커서가_따라온다(self):
        res = self._get("/docs?owner=u&limit=10&detail=summary", n=40)
        self.assertEqual(res["count"], 10)
        self.assertEqual(res["total_count"], 40)
        self.assertTrue(res["has_more"])
        self.assertTrue(res["next_cursor"])

    def test_커서로_다음_장을_이어_읽는다(self):
        first = self._get("/docs?owner=u&limit=30&detail=summary", n=40)
        nxt = self._get(
            f"/docs?owner=u&limit=30&detail=summary&cursor={first['next_cursor']}", n=40)
        self.assertEqual(nxt["count"], 10)
        self.assertFalse(nxt["has_more"])
        self.assertIsNone(nxt["next_cursor"])
        self.assertEqual(nxt["docs"][0]["doc_id"], "d030", "장 경계가 어긋났다")

    def test_요약형은_파생_필드를_아예_계산하지_않는다(self):
        res = self._get("/docs?owner=u&limit=5&detail=summary", n=40)
        d = res["docs"][0]
        self.assertEqual(set(d), {"doc_id", "title", "updated_at", "chunks"},
                         f"요약형에 군더더기가 실렸다: {sorted(d)}")


class FailureEnvelopeTests(unittest.TestCase):

    class _Store:
        driver_name = "fake"
        def reader_view(self): return self
        def run(self, cypher, params=None): return []
        def close(self): pass

    def _get(self, path):
        with running_server(_app(store=self._Store())) as base:
            return _req(base, path)[1]

    def test_실패에도_kind_와_executed_가_있다(self):
        for path, kind in (("/decide?topic=%EC%97%86%EB%8A%94%EA%B2%83&owner=u", "decide"),
                           ("/graph?owner=u&seed=concept:%EC%97%86%EB%8A%94%EA%B2%83", "graph"),
                           ("/neighbors?owner=u&node=concept:%EC%97%86%EB%8A%94%EA%B2%83", "neighbors"),
                           ("/suggest-ties?owner=u&node=concept:%EC%97%86%EB%8A%94%EA%B2%83", "suggest_ties")):
            res = self._get(path)
            self.assertEqual(res.get("kind"), kind, f"{path}: {res}")
            self.assertTrue(res.get("executed"), f"{path} 가 실행조차 안 한 것으로 보고했다")
            self.assertFalse(res.get("found", False), f"{path} 가 찾았다고 보고했다")

    def test_실패는_다음_행동을_말한다(self):
        for path in ("/decide?topic=%EC%97%86%EB%8A%94%EA%B2%83&owner=u",
                     "/graph?owner=u&seed=concept:%EC%97%86%EB%8A%94%EA%B2%83",
                     "/neighbors?owner=u&node=concept:%EC%97%86%EB%8A%94%EA%B2%83",
                     "/suggest-ties?owner=u&node=concept:%EC%97%86%EB%8A%94%EA%B2%83"):
            res = self._get(path)
            hint = res.get("hint") or ""
            self.assertTrue(hint, f"{path} 에 hint 가 없다")
            self.assertIn("vinc_search", hint,
                          f"{path} 의 hint 가 다음 수를 안 준다: {hint!r}")

    def test_decide_는_정확_일치라는_것을_말한다(self):
        res = self._get("/decide?topic=view&owner=u")
        self.assertIn("exactly", res["hint"])
        self.assertIn("concept:view", res["hint"], "예시 id 가 없다")


class BadReadInputTests(unittest.TestCase):

    CASES = (
        ("/node-edges", {"owner": "u", "nodes": "not-json"},
         {"executed": False, "error": "invalid nodes JSON array"}),
        ("/roles", {"owner": "u", "limit": "x"},
         {"executed": False, "error": "invalid role pagination"}),
    )

    def test_http_route_answers_400_with_the_handler_body(self):
        import urllib.parse
        with running_server(_app(store=_EmptyStore())) as base:
            for path, params, body in self.CASES:
                got = _req(base, path + "?" + urllib.parse.urlencode(params))
                self.assertEqual(got, (400, body), path)

    def test_in_process_bridge_gets_the_same_400(self):
        from unittest.mock import patch
        from api.cli_tools import _InProcessBridge
        bridge = _InProcessBridge(_app(store=_EmptyStore()))
        seen = []
        with patch("api.cli_tools.diagnostics.trace",
                   lambda method, route, status, *a, **k: seen.append(status)):
            got = [bridge.request("GET", path, params) for path, params, _ in self.CASES]
        self.assertEqual((seen, got), ([400, 400], [body for _, _, body in self.CASES]))


class SyncFlagTests(unittest.TestCase):

    BUSY = (409, {"error": "a sync is already in progress"})

    def _hold_worker(self, app):
        hold = threading.Event()
        app.jobs.submit("hold", lambda: hold.wait(5) and {})
        return hold

    def _wait(self, app, accepted):
        job = app.jobs.get(accepted[1]["job_id"])
        self.assertTrue(job._done.wait(5), "sync 잡이 끝나지 않았다")
        return job

    def test_overlapping_presses_make_exactly_one_job(self):
        from unittest.mock import patch
        store = _EmptyStore()
        app = _app(store=store)
        calls, entered, release = [], threading.Event(), threading.Event()

        def fake_run(st, *a, **k):
            if st is not store:
                return {"executed": True}
            calls.append(1)
            entered.set()
            release.wait(5)
            return {"executed": True}

        with patch("api.server.sync.run", fake_run):
            hold = self._hold_worker(app)
            gate = threading.Barrier(8)
            answers = []

            def press():
                gate.wait(5)
                answers.append(app.submit_sync({"token": "k"}))

            threads = [threading.Thread(target=press) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
            accepted = [a for a in answers if a[0] == 202]
            self.assertEqual(len(accepted), 1, [a[0] for a in answers])
            self.assertEqual([a for a in answers if a[0] != 202], [self.BUSY] * 7)
            self.assertEqual(app._submit_move("sync:push-all", dict)[0], 409)
            hold.set()
            self.assertTrue(entered.wait(5), "sync 잡이 시작되지 않았다")
            self.assertEqual(app.submit_sync({"token": "k"}), self.BUSY)
            release.set()
            self._wait(app, accepted[0])
            self.assertEqual(len(calls), 1)
            again = app.submit_sync({"token": "k"})
            self.assertEqual(again[0], 202)
            self._wait(app, again)
            self.assertEqual(len(calls), 2)

    def test_a_job_that_raises_still_clears_the_flag(self):
        from unittest.mock import patch
        app = _app(store=_EmptyStore())

        def boom(*a, **k):
            raise RuntimeError("remote went away")

        with patch("api.server.sync.run", boom):
            first = app.submit_sync({"token": "k"})
            self.assertEqual(first[0], 202)
            self.assertEqual(self._wait(app, first).status, "error")
            second = app.submit_sync({"token": "k"})
            self.assertEqual(second[0], 202)
            self.assertEqual(self._wait(app, second).status, "error")

    def test_a_job_refused_before_it_runs_still_clears_the_flag(self):
        from api.jobs import JobQueue

        def refuse(job):
            raise RuntimeError("write refused")

        app = VincApp(store=_EmptyStore(), auth=SessionAuth(_TOKEN),
                      jobs=JobQueue(on_before_run=refuse))
        first = app.submit_sync({"token": "k"})
        self.assertEqual(self._wait(app, first).status, "error")
        second = app.submit_sync({"token": "k"})
        self.assertEqual(second[0], 202)
        self.assertEqual(self._wait(app, second).status, "error")

    def test_ledger_drilldown_allows_empty_root_domain_and_subtree(self):
        from unittest.mock import patch
        calls = []

        def fake_drill(**kw):
            calls.append(kw)
            return {"executed": True, "domain": kw.get("domain", ""), "mark": kw["mark"], "items": [], "total": 0}

        with patch("api.server.q.ledger_drilldown", side_effect=fake_drill):
            with running_server(_app(store=_EmptyStore())) as base:
                code, obj = _req(base, "/ledger-drilldown?owner=user:a&mark=orphan")
                self.assertEqual(code, 200)
                self.assertTrue(obj["executed"])
                code2, _ = _req(base, "/ledger-drilldown?owner=user:a&domain=&mark=orphan")
                self.assertEqual(code2, 200)
                code3, _ = _req(base, "/ledger-drilldown?owner=user:a&domain=phys&mark=orphan&subtree=true")
                self.assertEqual(code3, 200)
                code4, err = _req(base, "/ledger-drilldown?owner=user:a&domain=phys")
                self.assertEqual(code4, 400)
                self.assertEqual(err.get("error"), "missing field: mark")
        self.assertEqual(calls[0]["domain"], "")
        self.assertFalse(calls[0]["subtree"])
        self.assertEqual(calls[1]["domain"], "")
        self.assertEqual(calls[2]["domain"], "phys")
        self.assertTrue(calls[2]["subtree"])
