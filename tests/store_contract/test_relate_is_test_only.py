from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = {"store/relate_backend.py"}
USE = re.compile(r"relate_backend|^\s*(import relate\b|from relate\b)", re.M)


def test_only_tests_reach_the_relate_adapter():
    users = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", ".")) or "/node_modules/" in rel or rel in ALLOWED:
            continue
        if USE.search(path.read_text(encoding="utf-8", errors="replace")):
            users.append(rel)
    assert users == []


def test_open_store_refuses_relate(monkeypatch, tmp_path):
    from store.backend import open_store
    from store.config import load_config
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "relate")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="unsupported store backend"):
        open_store(load_config())
