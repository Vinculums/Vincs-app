# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
URI = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
PASSWORD = os.environ.get("VINC_CONFORMANCE_NEO4J_PASSWORD", "")


_STEADY_LATENCY = ("import sys; from store import neo4j_backend; neo4j_backend.REMOTE_LATENCY_MS = float('inf'); "
                   "from api.cli import main; sys.exit(main())")


def _cli(home: Path, *args, secret: str | None = None, steady: bool = False):
    env = {k: v for k, v in os.environ.items()
           if k not in ("MEMORY_DATA_DIR", "VINC_DATABASE_SECRET", "PYTHONHOME", "PYTHONPATH")}
    env["HOME"] = env["USERPROFILE"] = str(home)
    if secret is not None:
        env["VINC_DATABASE_SECRET"] = secret
    entry = ["-c", _STEADY_LATENCY] if steady else ["-m", "api.cli"]
    p = subprocess.run([sys.executable, *entry, "storage", *args], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    try:
        out = json.loads(p.stdout or p.stderr)
    except ValueError:
        out = {"raw": p.stdout, "stderr": p.stderr[-2000:]}
    return p.returncode, out


def _clean_neo4j():
    from store.neo4j_backend import Neo4jBackend
    s = Neo4jBackend(URI, user="neo4j", password=PASSWORD, writer=False)
    try:
        with s._driver.session(database=s.database) as sess:
            sess.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()
            for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
                sess.run(f"DROP INDEX {_index} IF EXISTS").consume()
    finally:
        s.close()


def test_고르기_전과_닿지_않는_주소():
    home = Path(tempfile.mkdtemp())
    code, out = _cli(home, "status")
    assert code == 0 and out["location"] is None and out["sidecar"] is None
    code, out = _cli(home, "connect", "bolt://127.0.0.1:1", "--check-only", secret="x")
    assert code == 1 and out["ok"] is False
    code, out = _cli(home, "connect", "bolt://127.0.0.1:1", secret="x")
    assert code == 1 and not (home / ".vinc" / "config.json").exists()


@pytest.mark.skipif(not URI, reason="VINC_CONFORMANCE_NEO4J_URI 없음")
def test_연결하고_폴더로_옮긴다():
    _clean_neo4j()
    home = Path(tempfile.mkdtemp())
    code, out = _cli(home, "connect", URI, secret=PASSWORD, steady=True)
    assert code == 0, out
    assert out["location"]["kind"] == "database" and "keyring" in out
    text = (home / ".vinc" / "config.json").read_text(encoding="utf-8")
    assert PASSWORD not in text and PASSWORD not in json.dumps(out)
    code, out = _cli(home, "move", "--to", "folder", "--path", str(home / "back"), secret=PASSWORD)
    assert code == 0 and out["switched"] is True and out["copy"]["missing"] == 0, out
    code, out = _cli(home, "status")
    assert out["location"] == {"kind": "folder", "path": str(home / "back")}
