# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

URI = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
pytestmark = pytest.mark.skipif(not URI, reason="VINC_CONFORMANCE_NEO4J_URI 없음")


def _open(**kw):
    from store.neo4j_backend import Neo4jBackend
    return Neo4jBackend(URI, user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                        password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"], **kw)


@pytest.fixture(autouse=True)
def _clean():
    s = _open(writer=False)
    try:
        with s._driver.session(database=s.database) as sess:
            sess.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
            for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
                sess.run(f"DROP INDEX {_index} IF EXISTS").consume()
    finally:
        s.close()
    yield


def test_뒤에_연_쪽은_읽기_전용이고_쓰기는_서버가_거절한다():
    a = _open(heartbeat=False)
    b = _open(heartbeat=False)
    try:
        assert a.writer_state()["writer"] is True
        assert b.read_only is True and a.holder in b.read_only_reason
        a.run("CREATE (:LeaseProbe {v: 1})")
        assert b.run("MATCH (p:LeaseProbe) RETURN p.v AS v") == [{"v": 1}]
        from store.neo4j_backend import StoreReadOnly
        with pytest.raises(StoreReadOnly, match="read-only: another Vinc process holds the writer lease"):
            b.run("CREATE (:LeaseProbe {v: 2})")
    finally:
        b.close()
        a.close()


def test_쥔_쪽이_닫으면_바로_넘어간다():
    a = _open(heartbeat=False)
    b = _open(heartbeat=False)
    try:
        assert b.read_only
        a.close()
        assert b.try_acquire() is True and b.read_only is False
        b.run("CREATE (:LeaseProbe {v: 3})")
    finally:
        b.close()


def test_쥔_쪽이_죽으면_만료_뒤에_넘어간다():
    a = _open(heartbeat=False, lease_ttl_s=1.5)
    b = _open(heartbeat=False)
    try:
        assert b.read_only
        time.sleep(2.0)
        assert b.try_acquire() is True
        assert a.try_acquire() is False and a.read_only is True
    finally:
        b.close()
        a._stop.set()
        a._driver.close()


def test_박동이_임대를_늘린다():
    a = _open(lease_ttl_s=3.0)
    b = _open(heartbeat=False)
    try:
        time.sleep(4.0)
        assert b.try_acquire() is False
    finally:
        b.close()
        a.close()


def _drop_lease_constraint():
    s = _open(writer=False)
    try:
        with s._driver.session(database=s.database) as sess:
            sess.run("MATCH (l:_VincWriterLease) DELETE l").consume()
            sess.run("DROP CONSTRAINT vinc_writer_lease_key IF EXISTS").consume()
    finally:
        s.close()


def _lease_nodes() -> int:
    s = _open(writer=False)
    try:
        return s.run("MATCH (l:_VincWriterLease) RETURN count(l) AS n")[0]["n"]
    finally:
        s.close()


def test_동시에_집어도_하나만_쓴다():
    import threading
    bad = []
    for attempt in range(10):
        _drop_lease_constraint()
        opened, errors = [], []
        start = threading.Barrier(8)

        def go():
            try:
                start.wait()
                opened.append(_open(heartbeat=False))
            except Exception as exc:                        # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=go) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        try:
            writers = sum(1 for b in opened if not b.read_only)
            nodes = _lease_nodes()
            if errors or writers != 1 or nodes != 1:
                bad.append((attempt, writers, nodes, errors))
        finally:
            for b in opened:
                b.close()
    assert not bad, bad


def test_같은_설치의_죽은_프로세스가_남긴_임대는_바로_되찾는다():
    import subprocess
    from store.neo4j_backend import installation_holder
    inst = "0123456789abcdef0123456789abcdef"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    a = _open(heartbeat=False, holder=installation_holder(inst, pid=dead.pid), lease_ttl_s=600)
    try:
        assert a.writer_state()["writer"] is True
        other = _open(heartbeat=False, holder=installation_holder("f" * 32), lease_ttl_s=600)
        assert other.read_only, "다른 설치는 만료까지 기다린다"
        other.close()
        b = _open(heartbeat=False, holder=installation_holder(inst), lease_ttl_s=600)
        try:
            assert b.writer_state()["writer"] is True
        finally:
            b.close()
    finally:
        a._driver.close()


def test_살아_있는_같은_설치의_임대는_빼앗지_않는다():
    from store.neo4j_backend import installation_holder
    inst = "0123456789abcdef0123456789abcdef"
    a = _open(heartbeat=False, holder=installation_holder(inst, pid=os.getppid()), lease_ttl_s=600)
    b = _open(heartbeat=False, holder=installation_holder(inst), lease_ttl_s=600)
    try:
        assert a.writer_state()["writer"] is True and b.read_only
    finally:
        b.close()
        a.close()
