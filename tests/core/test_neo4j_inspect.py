# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.auth import SessionAuth  # noqa: E402
from api.server import VincApp  # noqa: E402
from store import config as sc  # noqa: E402
from store import neo4j_backend  # noqa: E402

URI = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
USER = os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j")
PASSWORD = os.environ.get("VINC_CONFORMANCE_NEO4J_PASSWORD", "")
needs_neo4j = pytest.mark.skipif(not URI, reason="VINC_CONFORMANCE_NEO4J_URI 없음")


@pytest.fixture()
def app():
    home = Path(tempfile.mkdtemp()) / ".vinc"
    saved = os.environ.pop("MEMORY_DATA_DIR", None)
    with mock.patch.object(sc, "vinc_home", lambda: home):
        a = VincApp(sc.load_config({"data_dir": str(home / "db")}), store=None, auth=SessionAuth("t"))
        a.home = home
        yield a
    if saved is not None:
        os.environ["MEMORY_DATA_DIR"] = saved


def _clean():
    from store.neo4j_backend import Neo4jBackend
    s = Neo4jBackend(URI, user=USER, password=PASSWORD, writer=False)
    try:
        with s._driver.session(database=s.database) as sess:
            sess.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
            for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
                sess.run(f"DROP INDEX {_index} IF EXISTS").consume()
    finally:
        s.close()


def _body(**kw):
    return {"uri": URI or "bolt://127.0.0.1:7687", "database": "neo4j", "user": USER,
            "password": PASSWORD or "x", **kw}


def test_틀린_주소와_빠진_비밀번호는_400(app):
    code, out = app.write_config_inspect_database(_body(uri="http://h:7474"))
    assert code == 400 and out["error"] == "bad_location"
    code, out = app.write_config_inspect_database(_body(password=""))
    assert code == 400 and "password" in out["error"]


def test_위치는_예전_키와_섞지_않는다(app):
    code, out = app.write_config({"location": {"kind": "account"}, "mode": "local"})
    assert code == 400


def test_계정과_폴더_위치를_적는다(app):
    code, view = app.write_config({"location": {"kind": "account"}, "mode_chosen": True})
    assert code == 200 and view["location"] == {"kind": "account"} and view["mode"] == "account"
    folder = str(Path(tempfile.mkdtemp()) / "picked")
    code, view = app.write_config({"location": {"kind": "folder", "path": folder}})
    assert code == 200, view
    assert view["location"] == {"kind": "folder", "path": folder} and view["mode"] == "local"


def test_닿지_않는_주소는_ok_가_아니다(app):
    code, out = app.write_config_inspect_database(_body(uri="bolt://127.0.0.1:1"))
    assert code == 200 and out["ok"] is False
    assert out["problem"] in ("unreachable", "driver_missing")


def test_이_기계_밖으로_가는_평문만_위험이다():
    from store.neo4j_backend import inspect_database
    far = inspect_database("bolt://vinc-check.invalid:7687", user="neo4j", password="x", database="neo4j", timeout_s=2)
    assert "unencrypted_transport" in far["risks"]
    near = inspect_database("bolt://127.0.0.1:1", user="neo4j", password="x", database="neo4j", timeout_s=2)
    assert "unencrypted_transport" not in near["risks"]
    secure = inspect_database("bolt+s://vinc-check.invalid:7687", user="neo4j", password="x", database="neo4j", timeout_s=2)
    assert "unencrypted_transport" not in secure["risks"]


def _foreign():
    from store.neo4j_backend import Neo4jBackend
    s = Neo4jBackend(URI, user=USER, password=PASSWORD, writer=False)
    try:
        with s._driver.session(database=s.database) as sess:
            sess.run("CREATE (:Customer {name: 'acme'})").consume()
    finally:
        s.close()


@needs_neo4j
def test_빈_데이터베이스(app):
    _clean()
    code, out = app.write_config_inspect_database(_body())
    assert code == 200 and out["ok"], out
    assert out["auth_ok"] and out["version_supported"] and out["write_permission"] is True
    assert out["vinc_schema_version"] is None and out["vinc_counts"] == {"nodes": 0, "docs": 0}
    assert out["foreign_labels"]["nodes"] == 0
    assert "unencrypted_transport" not in out["risks"]
    assert PASSWORD not in json.dumps(out)
    from store.neo4j_backend import Neo4jBackend
    s = Neo4jBackend(URI, user=USER, password=PASSWORD, writer=False)
    try:
        assert s.run("MATCH (n) RETURN count(n) AS c") == [{"c": 0}]
    finally:
        s.close()


@needs_neo4j
def test_Vinc_그래프와_남의_데이터를_센다(app):
    _clean()
    from store.neo4j_backend import Neo4jBackend
    s = Neo4jBackend(URI, user=USER, password=PASSWORD, heartbeat=False)
    try:
        s.provision(dim=4)
        s.run("CREATE (:Concept {concept_id: 'c1', title: 'one'}), (:Concept {concept_id: 'c2', title: 'two'})")
        s.run("CREATE (:_DocMeta {doc_id: 'd1'})")
        s.run("CREATE (:Customer {name: 'acme'}), (:Customer {name: 'globex'}), (:Invoice {n: 1})")
        code, out = app.write_config_inspect_database(_body())
        holder = s.holder
    finally:
        s.close()
    assert out["ok"], out
    from store.embedded_schema import SCHEMA_VERSION
    assert out["vinc_schema_version"] == SCHEMA_VERSION
    assert out["vinc_counts"] == {"nodes": 2, "docs": 1}
    assert out["foreign_labels"] == {"count": 2, "names": ["Customer", "Invoice"], "nodes": 3}
    assert "foreign_data_present" in out["risks"]
    assert out["writer_lease"] == {"holder": holder, "active": True}


@needs_neo4j
def test_틀린_비밀번호와_없는_데이터베이스(app):
    code, out = app.write_config_inspect_database(_body(password="definitely-wrong"))
    assert out["ok"] is False and out["problem"] == "auth_failed"
    assert "definitely-wrong" not in json.dumps(out)
    code, out = app.write_config_inspect_database(_body(database="nosuchdb"))
    assert out["ok"] is False and out["problem"] == "database_not_found", out


@needs_neo4j
def test_위험은_확인해야_적고_비밀번호는_파일에_없다(app):
    _clean()
    loc = {"kind": "database", "engine": "neo4j", "uri": URI, "database": "neo4j", "user": USER,
           "secret_ref": "vinc-database:test"}
    _foreign()
    code, out = app.write_config({"location": loc, "password": PASSWORD})
    assert code == 409 and out["error"] == "risky_database"
    assert "foreign_data_present" in out["check"]["risks"]
    assert not (app.home / "config.json").exists()
    code, out = app.write_config({"location": loc, "password": "definitely-wrong", "accept_risk": True})
    assert code == 400 and out["error"] == "auth_failed"
    code, view = app.write_config({"location": loc, "password": PASSWORD, "accept_risk": True,
                                   "mode_chosen": True})
    assert code == 200, view
    assert view["location"] == loc and view["mode"] == "local" and view["restart_needed"] is True
    text = (app.home / "config.json").read_text(encoding="utf-8")
    assert PASSWORD not in text and json.loads(text)["mode"] == "database"
    code, view = app.write_config({"location": {"kind": "folder"}})
    assert code == 200 and view["location"] == {"kind": "folder", "path": None}
    assert json.loads((app.home / "config.json").read_text(encoding="utf-8"))["database"]["uri"] == URI


@needs_neo4j
def test_느린_왕복만으로도_확인이_필요하다(app):
    _clean()
    loc = {"kind": "database", "engine": "neo4j", "uri": URI, "database": "neo4j", "user": USER,
           "secret_ref": "vinc-database:test"}
    with mock.patch.object(neo4j_backend, "REMOTE_LATENCY_MS", -1.0):
        code, out = app.write_config({"location": loc, "password": PASSWORD})
    assert code == 409 and out["error"] == "risky_database"
    assert out["check"]["risks"] == ["remote_latency"] and out["check"]["foreign_labels"]["nodes"] == 0
    assert not (app.home / "config.json").exists()
