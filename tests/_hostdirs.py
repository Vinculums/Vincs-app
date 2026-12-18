from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

HOST_DIRS = {"VINC_AGY_CONFIG_DIR": "agy-config", "VINC_AGENTS_DIR": "agents", "VINC_CACHE_DIR": "cache"}
MARK = "VINC_TEST_HOST_ROOT"


def isolate() -> Path:
    have = os.environ.get(MARK)
    if have and all(os.environ.get(name) == str(Path(have) / sub) for name, sub in HOST_DIRS.items()):
        return Path(have)
    root = Path(tempfile.mkdtemp(prefix="vinc-host-dirs-"))
    atexit.register(shutil.rmtree, root, True)
    for name, sub in HOST_DIRS.items():
        (root / sub).mkdir()
        os.environ[name] = str(root / sub)
    os.environ[MARK] = str(root)
    return root
