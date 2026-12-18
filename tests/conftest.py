# -*- coding: utf-8 -*-
from __future__ import annotations

import os

import pytest

from _hostdirs import isolate as _isolate_host_dirs
from _tmpjail import install as _install_tmp_jail

_install_tmp_jail()

HOST_ROOT = _isolate_host_dirs()

_FLAG = "VINC_PK_NAMESPACED"


@pytest.fixture(autouse=True)
def _flag_is_not_leaked():
    before = os.environ.get(_FLAG)
    yield
    after = os.environ.get(_FLAG)
    assert after == before, (
        f"{_FLAG} 를 {before!r} → {after!r} 로 두고 나갔다. 뒤에 도는 테스트가 "
        "다른 모드로 돌게 되고, 켠 모드 잡의 초록이 거짓이 된다 — 원래 값을 "
        "되돌려 놓을 것(monkeypatch 를 쓰면 자동이다)")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: golden, fuzz and timing tests; the nightly run takes them, the merge queue does not")
