# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest

from api import cli
from api import server as srv
from store import persistence


class _Recorder:

    def __init__(self):
        self.calls = 0

    def __call__(self, *a, **k):
        self.calls += 1
        return None


class _Patched:

    def __init__(self, state: str, *, allow_empty: bool | None = None):
        self.state, self.allow_empty = state, allow_empty
        self.rec = _Recorder()

    def __enter__(self):
        self._restore = persistence.restore_if_missing
        self._serve = srv.serve
        self._env = os.environ.get(persistence.BOOTSTRAP_ENV)
        persistence.restore_if_missing = lambda *_a, **_k: self.state
        srv.serve = self.rec
        if self.allow_empty is None:
            os.environ.pop(persistence.BOOTSTRAP_ENV, None)
        else:
            os.environ[persistence.BOOTSTRAP_ENV] = "1" if self.allow_empty else "0"
        return self.rec

    def __exit__(self, *exc):
        persistence.restore_if_missing = self._restore
        srv.serve = self._serve
        if self._env is None:
            os.environ.pop(persistence.BOOTSTRAP_ENV, None)
        else:
            os.environ[persistence.BOOTSTRAP_ENV] = self._env
        return False


def _serve(state: str, *, allow_empty: bool | None = None):
    with _Patched(state, allow_empty=allow_empty) as rec:
        with tempfile.TemporaryDirectory() as d:
            code = cli.main(["serve", "--target", "local", "--data",
                             os.path.join(d, "db"), "--port", "0"])
    return code, rec.calls


class ServeGateTest(unittest.TestCase):

    def test_restore_error_stops_boot(self):
        code, calls = _serve("error: PermissionError: [Errno 13] Permission denied")
        self.assertEqual(calls, 0, "복원 실패인데 스토어를 열었다 — 빈 그래프 서빙 경로")
        self.assertEqual(code, 1, "실패는 0 이 아닌 종료코드여야 엔트리포인트가 알아챈다")

    def test_empty_stops_boot_unless_explicitly_allowed(self):
        code, calls = _serve("empty")
        self.assertEqual((code, calls), (1, 0), "empty 를 그냥 통과시키면 같은 사고가 난다")

        code, calls = _serve("empty", allow_empty=True)
        self.assertEqual(calls, 1, "진짜 첫 기동은 옵트인으로 열려 있어야 한다")

    def test_healthy_states_boot_normally(self):
        for state in ("off", "present", "restored"):
            with self.subTest(state=state):
                _, calls = _serve(state)
                self.assertEqual(calls, 1, f"{state} 인데 기동을 막았다")


class VerdictTest(unittest.TestCase):

    def test_only_three_states_pass(self):
        for ok in ("off", "present", "restored"):
            self.assertIsNone(persistence.restore_state_is_fatal(ok), ok)

    def test_unknown_state_is_fatal(self):
        for bad in ("error: OSError", "weird", "", "partial"):
            with self.subTest(state=bad):
                self.assertIsNotNone(persistence.restore_state_is_fatal(bad))

    def test_message_says_what_to_do(self):
        msg = persistence.restore_state_is_fatal("empty")
        self.assertIn(persistence.BOOTSTRAP_ENV, msg)
        msg = persistence.restore_state_is_fatal("error: PermissionError")
        self.assertIn("영속본", msg)


if __name__ == "__main__":
    unittest.main()
