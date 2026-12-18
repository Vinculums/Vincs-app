# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import unittest                                      # noqa: E402

from vinc_mcp import http_server as hs               # noqa: E402


class _Handler:

    log_request = hs._Handler.log_request
    requestline = 'POST /mcp HTTP/1.1'

    def __init__(self, tag=None):
        self._owner_tag = tag
        self.lines: list[str] = []

    def log_message(self, fmt, *args):
        self.lines.append(fmt % args)


class OwnerTagTests(unittest.TestCase):
    def test_같은_owner_는_같은_태그를_준다(self):
        a = hs._owner_tag("user:019fae48-cc62-7984-b2b0-1698f4de55d4")
        self.assertEqual(a, hs._owner_tag("user:019fae48-cc62-7984-b2b0-1698f4de55d4"))
        self.assertEqual(len(a), 12)
        self.assertNotIn("019fae48", a)
        self.assertIsNone(hs._owner_tag(None))
        self.assertIsNone(hs._owner_tag(""))


class UsageLogTests(unittest.TestCase):
    def test_인증된_성공은_owner_와_함께_남는다(self):
        h = _Handler(tag="abc123def456")
        h.log_request(200, "-")
        self.assertEqual(len(h.lines), 1, "성공이 안 남으면 귀속이 다시 0 이다")
        self.assertIn("owner=abc123def456", h.lines[0])
        self.assertIn("200", h.lines[0])

    def test_익명_성공은_안_남는다(self):
        h = _Handler(tag=None)
        h.log_request(200, "-")
        self.assertEqual(h.lines, [], "/health 가 하루 1,728회다 — 남기면 로그가 프로브 로그다")

    def test_실패는_owner_를_몰라도_남는다(self):
        h = _Handler(tag=None)
        h.log_request(401, "-")
        self.assertEqual(len(h.lines), 1)
        self.assertNotIn("owner=", h.lines[0])

    def test_태그는_요청_하나를_넘기지_않는다(self):
        h = _Handler(tag="abc123def456")
        h.log_request(200, "-")
        h.log_request(200, "-")
        self.assertEqual(len(h.lines), 1,
                         "앞 요청의 owner 가 남으면 그럴듯한 거짓 집계가 만들어진다")

    def test_쿼리스트링은_잘라낸다(self):
        h = _Handler(tag="abc123def456")
        h.requestline = "GET /authorize?code=SECRET&state=x HTTP/1.1"
        h.log_request(200, "-")
        self.assertNotIn("SECRET", h.lines[0])


if __name__ == "__main__":
    unittest.main()
