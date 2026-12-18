# -*- coding: utf-8 -*-
from __future__ import annotations

import os

import pytest

from api import procutil


def test_posix_경로는_신호0으로_조회한다():
    assert procutil.pid_alive(os.getpid()) is True
    assert procutil.pid_alive(4_000_000) is False


def test_windows_분기는_조회만_한다():
    class FakeKernel32:

        def __init__(self, handle: int, wait: int):
            self._handle, self._wait, self.closed = handle, wait, []
            self.OpenProcess = _Fn(lambda access, inherit, pid: self._handle)
            self.WaitForSingleObject = _Fn(lambda h, ms: self._wait)
            self.CloseHandle = _Fn(self.closed.append)

    class _Fn:

        def __init__(self, fn):
            self._fn, self.restype, self.argtypes = fn, None, None

        def __call__(self, *a):
            return self._fn(*a)

    k = FakeKernel32(1234, 0x102)
    assert procutil.alive_windows(4242, k) is True
    assert k.closed == [1234], "핸들을 반드시 닫는다"

    assert procutil.alive_windows(4242, FakeKernel32(0, 0x102)) is False
    assert procutil.alive_windows(4242, FakeKernel32(1234, 0)) is False


def test_windows_분기에_os_kill_이_없다():
    src = __import__("inspect").getsource(procutil.alive_windows)
    assert "os.kill" not in src


def test_구현_사본을_다시_만들지_않는다():
    from api import server
    from vinc_mcp import bridge

    assert server.pid_alive is procutil.pid_alive
    assert bridge._pid_alive is procutil.pid_alive, \
        "브리지가 다시 자기 사본을 갖는다 — 한쪽만 고쳐지면 Windows 에서 앱이 죽는다"
    assert bridge._pid_alive(os.getpid()) is True


def test_세션이_죽은_pid_면_stale_로_본다(tmp_path, monkeypatch):
    import json

    from vinc_mcp import bridge as B

    sess = tmp_path / "session.json"
    sess.write_text(json.dumps({"port": 55555, "token": "t", "pid": 4_000_000}),
                    encoding="utf-8")
    monkeypatch.setattr(B, "_session_path", lambda: str(sess))

    br = B.Bridge()
    assert br._read_session() is None, "죽은 pid 의 세션은 attach 대상이 아니다"

    sess.write_text(json.dumps({"port": 55555, "token": "t", "pid": os.getpid()}),
                    encoding="utf-8")
    got = br._read_session()
    assert got and got["port"] == 55555


@pytest.mark.parametrize("payload", [
    {"token": "t", "pid": 1},
    {"port": 0, "token": "t"},
])
def test_포트가_없으면_세션이_아니다(tmp_path, monkeypatch, payload):
    import json

    from vinc_mcp import bridge as B

    sess = tmp_path / "session.json"
    sess.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(B, "_session_path", lambda: str(sess))
    assert B.Bridge()._read_session() is None
