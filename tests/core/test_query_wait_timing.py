import threading
from contextlib import contextmanager

import pytest

from store import embedded_backend as eb, request_timing as timing


def test_wait_excludes_held_body_and_preserves_suppression(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(timing.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(timing.time, "thread_time", lambda: 0.0)
    exited = []
    @contextmanager
    def guard():
        clock[0] += .02
        try:
            yield "acquired"
        except ValueError:
            exited.append("suppressed")
        finally:
            clock[0] += 10
    with timing.capture() as collected:
        with timing.wait("ddl_shared_wait", guard()) as value:
            assert value == "acquired"
            clock[0] += 20
            raise ValueError("private material")
    assert exited == ["suppressed"]
    assert collected.values["ddl_shared_wait"] == pytest.approx(20)
    assert not timing.active()


@pytest.mark.parametrize("diagnostic", [False, True])
def test_wait_passes_acquisition_error_without_entering_body(diagnostic):
    @contextmanager
    def failed():
        raise eb.DdlGuardTimeout("private acquisition error")
        yield
    with timing.capture() as collected:
        manager = timing.wait("ddl_shared_wait", failed()) if diagnostic else failed()
        with pytest.raises(eb.DdlGuardTimeout):
            with manager:
                pytest.fail("acquisition failed")
    assert ("ddl_shared_wait" in collected.values) == diagnostic
    assert "private" not in str(collected.values)


def test_ddl_read_wait_is_separate_from_execution_and_hold(monkeypatch):
    guard = eb._DdlGuard()
    monkeypatch.setattr(eb, "DDL_GUARD", guard)
    clock = [0.0]
    monkeypatch.setattr(timing.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(timing.time, "thread_time", lambda: 0.0)
    real_shared = guard.shared
    @contextmanager
    def delayed_shared():
        clock[0] += .05
        with real_shared():
            yield
    monkeypatch.setattr(guard, "shared", delayed_shared)
    class Result:
        def get_column_names(self): return ["value"]
        def has_next(self): return False
    class Raw:
        def execute(self, *_args):
            assert guard._readers == 1
            clock[0] += .1
            return Result()
    with timing.capture() as collected:
        assert eb._exec_to_dicts(eb._Conn(Raw()), "RETURN 1", None) == []
    assert collected.values["ddl_shared_wait"] == pytest.approx(50)
    assert collected.values["db_execute"] == pytest.approx(100)
    assert guard._readers == 0


def test_real_guard_timeout_is_measured_and_released(monkeypatch):
    guard = eb._DdlGuard()
    held, release = threading.Event(), threading.Event()
    def writer():
        with guard.exclusive():
            held.set()
            release.wait(5)
    thread = threading.Thread(target=writer)
    thread.start()
    assert held.wait(5)
    try:
        with timing.capture() as collected:
            with pytest.raises(eb.DdlGuardTimeout):
                with timing.wait("ddl_shared_wait", guard.shared(timeout=.02)):
                    pytest.fail("reader entered during DDL")
        assert collected.values["ddl_shared_wait"] >= 10
        assert guard._readers == 0
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive() and guard._owner is None






