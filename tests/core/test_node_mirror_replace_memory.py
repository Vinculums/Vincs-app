import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from store import embedded_backend as eb

ROOT = Path(__file__).resolve().parents[2]
ROWS = 300
BOUND_MB = 300

_CHILD = textwrap.dedent("""
    import json, os, random, sys
    from array import array
    sys.path.insert(0, sys.argv[2])
    from api import node_mirror
    from store.backend import open_store
    from store.config import load_config

    def status(key):
        for line in open("/proc/self/status"):
            if line.startswith(key + ":"):
                return int(line.split()[1]) // 1024
        return -1

    rows_n = int(sys.argv[3])
    store = open_store(load_config({"data_dir": sys.argv[1]}))
    store.provision(dim=1024)
    rng = random.Random(1152)
    rows = [{"id": f"concept:c{i}", "kind": "concept", "owner": "user:a",
             "title": f"Concept {i}", "text": f"Concept {i}",
             "emb": array("f", [rng.gauss(0, 1) for _ in range(1024)])}
            for i in range(rows_n)]
    node_mirror.replace(store, rows[:4], "fixture")
    with open("/proc/self/clear_refs", "w") as f:
        f.write("5")
    before = status("VmRSS")
    res = node_mirror.replace(store, rows, "fixture", stale=[
        node_mirror.vec_id("user:a", r["id"]) for r in rows[:4]])
    print(json.dumps({"before_mb": before, "hwm_mb": status("VmHWM"),
                      "index_ok": res["index_ok"], "rows": res["rows"]}))
    store.close()
""")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="VmHWM and clear_refs are Linux /proc")
def test_a_full_mirror_replace_keeps_its_peak_under_the_bound(tmp_path):
    if eb.import_driver()[0] is None:
        pytest.skip("embedded driver not installed")
    env = {**os.environ}
    out = subprocess.run([sys.executable, "-c", _CHILD, str(tmp_path / "db"), str(ROOT), str(ROWS)],
                         capture_output=True, text=True, timeout=300, env=env, cwd=str(ROOT))
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["index_ok"] and got["rows"] == ROWS, got
    grew = got["hwm_mb"] - got["before_mb"]
    assert grew < BOUND_MB, f"replace of {ROWS} rows grew the process by {grew} MB: {got}"
