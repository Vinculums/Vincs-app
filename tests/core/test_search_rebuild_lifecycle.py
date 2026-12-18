import threading
import time
from types import SimpleNamespace

import pytest

from api.jobs import JobQueue
from api.server import VincApp
from store import embedded_backend as B


class Connection:
    def close(self):
        pass


@pytest.fixture
def app(monkeypatch):
    guard = B._DdlGuard()
    monkeypatch.setattr(B, "DDL_GUARD", guard)
    entered, release = threading.Event(), threading.Event()
    builds = []

    def build(**kwargs):
        with guard.exclusive():
            builds.append(kwargs)
            entered.set()
            assert release.wait(B.REQUEST_WAIT_S + 10)
            return {"vector": True}

    backend = SimpleNamespace(ensure_search_indexes=build)
    backend.reader_view = lambda writer=None: B._ReaderView(backend, Connection(), writer=writer)
    instance = VincApp.__new__(VincApp)
    instance.store = backend
    instance._conn_lock = threading.Lock()
    instance._reader_takes_writer = None
    instance._index_lock = threading.Lock()
    instance._index_job = None
    instance.jobs = JobQueue()
    yield instance, guard, entered, release, builds
    release.set()
    instance.jobs.shutdown(drain=True)






def test_sync_writer_is_not_deadlocked_by_request_guard(app):
    instance, guard, entered, release, builds = app
    release.set()
    assert instance._read(lambda reader: reader.ensure_search_indexes(dim=1024))[0] == 200
    assert len(builds) == 1 and guard._readers == 0


def test_rebuild_submission_coalesces_until_job_finishes(app):
    instance, guard, entered, release, builds = app
    first = instance._at_write_point("search.index", lambda: instance.store.ensure_search_indexes(), 0)
    assert entered.wait(1)
    second = instance._at_write_point("search.index", lambda: instance.store.ensure_search_indexes(), 0)
    assert first["job_id"] == second["job_id"]
    release.set()
    assert instance._index_job._done.wait(2)
    third = instance._at_write_point("search.index", lambda: instance.store.ensure_search_indexes(), 0)
    assert third["job_id"] != first["job_id"]
    assert instance._index_job._done.wait(2) and len(builds) == 2


def test_shared_requests_still_overlap(app):
    instance, guard, entered, release, builds = app
    barrier = threading.Barrier(2)
    results = []

    def read(reader):
        barrier.wait(2)
        return {"executed": True}

    threads = [threading.Thread(target=lambda: results.append(instance._read(read))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(3)
    assert len(results) == 2 and all(code == 200 for code, _ in results)
    assert guard._readers == 0
