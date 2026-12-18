# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_CACHE: dict[str, bool] = {}


def _crash(child: str, *args: str) -> str:
    d = os.path.join(tempfile.mkdtemp(), "store")
    r = subprocess.run([sys.executable, "-c", child, str(ROOT), d, *args],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"잔해 판정용 자식이 실패했다: {r.stderr[-1500:]}")
    return d


def _open(d: str):
    from store.backend import open_store
    from store.config import load_config
    s = open_store(load_config({"data_dir": d}))
    s.provision(dim=4)
    return s


def leaves_remnant(kind: str, child: str, *args: str) -> bool:
    if kind in _CACHE:
        return _CACHE[kind]
    from store.embedded_backend import IndexRemnant
    s = _open(_crash(child, *args))
    try:
        try:
            s.ensure_search_indexes()
            found = False
        except IndexRemnant:
            found = True
    finally:
        s.close()
    _CACHE[kind] = found
    return found


def skip_reason() -> str:
    try:
        import ladybug
        ver = getattr(ladybug, "__version__", "?")
    except ImportError:
        ver = "?"
    return (f"ladybug {ver} 는 드롭 뒤 체크포인트 없이 죽어도 잔해를 남기지 않는다 — "
            f"잔해 경로는 0.18.x 가 남긴 파일에만 해당한다(tests/_remnant_probe.py)")


def needs(kind: str, child: str, *args: str):
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):
            if not leaves_remnant(kind, child, *args):
                self.skipTest(skip_reason())
            return fn(self, *a, **kw)
        return wrapper
    return deco


def without(kind: str, child: str, *args: str):
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):
            if leaves_remnant(kind, child, *args):
                self.skipTest("이 엔진은 잔해를 남긴다 — 잔해 테스트들이 그 경로를 본다")
            return fn(self, *a, **kw)
        return wrapper
    return deco
