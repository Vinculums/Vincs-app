from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import httpbody  # noqa: E402

TE = {"Transfer-Encoding": "chunked"}


def _read(raw: bytes, headers=TE, limit=1000):
    return httpbody.read_body(headers, io.BytesIO(raw), limit)


def test_a_chunked_body_is_decoded():
    assert _read(b"4\r\n{\"a\"\r\n3\r\n:1}\r\n0\r\n\r\n") == b'{"a":1}'


def test_chunk_extensions_and_trailers_are_skipped():
    raw = b"5;name=v\r\nhello\r\n0\r\nX-Trailer: 1\r\n\r\nNEXT"
    rfile = io.BytesIO(raw)
    assert httpbody.read_body(TE, rfile, 100) == b"hello"
    assert rfile.read() == b"NEXT"


def test_hex_sizes_and_case_are_read():
    assert _read(b"A\r\n0123456789\r\n0\r\n\r\n") == b"0123456789"
    assert _read(b"a\r\n0123456789\r\n0\r\n\r\n", headers={"Transfer-Encoding": "Chunked"}) == b"0123456789"


def test_a_chunked_body_over_the_limit_is_refused():
    with pytest.raises(httpbody.BodyTooLarge):
        _read(b"8\r\n12345678\r\n8\r\n12345678\r\n0\r\n\r\n", limit=10)


@pytest.mark.parametrize("raw", [
    b"zz\r\nhello\r\n0\r\n\r\n",
    b"\r\nhello\r\n0\r\n\r\n",
    b"5\r\nhel",
    b"5\r\nhelloXX0\r\n\r\n",
    b"-5\r\nhello\r\n0\r\n\r\n",
    b"5\r\nhello\r\n",
    b"11111111111111111\r\nx\r\n0\r\n\r\n",
])
def test_a_malformed_chunked_body_is_refused(raw):
    with pytest.raises(httpbody.BadContentLength):
        _read(raw)


def test_transfer_encoding_with_content_length_is_refused():
    with pytest.raises(httpbody.BadContentLength):
        _read(b"5\r\nhello\r\n0\r\n\r\n", headers={**TE, "Content-Length": "5"})


@pytest.mark.parametrize("te", ["gzip", "gzip, chunked", "chunked, gzip", "identity"])
def test_other_transfer_codings_are_refused(te):
    with pytest.raises(httpbody.BadContentLength):
        _read(b"5\r\nhello\r\n0\r\n\r\n", headers={"Transfer-Encoding": te})


def test_a_content_length_body_is_read_as_before():
    assert httpbody.read_body({"Content-Length": "5"}, io.BytesIO(b"helloX"), 100) == b"hello"


def _message_headers(*pairs):
    import email.message
    m = email.message.Message()
    for k, v in pairs:
        m[k] = v
    return m


@pytest.mark.parametrize("first, second", [("chunked", "gzip"), ("gzip", "chunked"), ("chunked", "chunked")])
def test_repeated_transfer_encoding_lines_are_read_as_one_list(first, second):
    headers = _message_headers(("Transfer-Encoding", first), ("Transfer-Encoding", second))
    with pytest.raises(httpbody.BadContentLength):
        httpbody.read_body(headers, io.BytesIO(b"5\r\nhello\r\n0\r\n\r\nNEXT"), 100)


def test_a_single_chunked_line_in_message_headers_is_read():
    headers = _message_headers(("Transfer-Encoding", "chunked"))
    assert httpbody.read_body(headers, io.BytesIO(b"5\r\nhello\r\n0\r\n\r\n"), 100) == b"hello"


def test_the_rest_reader_refuses_chunked_with_content_length_as_a_body_error():
    from vinc_mcp import hub_http
    headers = _message_headers(("Content-Length", "15"), ("Transfer-Encoding", "chunked"))
    with pytest.raises(hub_http.BodyRefused) as err:
        hub_http.read_json_body(headers, io.BytesIO(b"5\r\nhello\r\n0\r\n\r\n"))
    assert err.value.reason == "bad_length"


def test_the_rest_reader_reads_a_chunked_json_object_and_bounds_it():
    from vinc_mcp import hub_http
    headers = _message_headers(("Transfer-Encoding", "chunked"))
    assert hub_http.read_json_body(headers, io.BytesIO(b"7\r\n{\"a\":1}\r\n0\r\n\r\n")) == {"a": 1}
    with pytest.raises(hub_http.BodyRefused) as err:
        hub_http.read_json_body(headers, io.BytesIO(b"7\r\n{\"a\":1}\r\n0\r\n\r\n"), limit=3)
    assert err.value.reason == "too_large"
