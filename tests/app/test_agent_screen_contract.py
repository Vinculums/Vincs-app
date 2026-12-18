from __future__ import annotations

import re
import sys
import unittest

from _src import ROOT, read

sys.path.insert(0, str(ROOT))
from api import role_contract as rc  # noqa: E402


def _ts_list(src: str, name: str) -> tuple[str, ...]:
    m = re.search(rf"export const {name} = \[([^\]]*)\] as const;", src)
    assert m, name
    return tuple(re.findall(r'"([a-z]+)"', m.group(1)))


class SameContractAsTheServer(unittest.TestCase):
    def test_create_tiers_and_rungs(self):
        src = read("agent-create")
        self.assertEqual(_ts_list(src, "CREATE_TIERS"), rc.TIERS)
        self.assertEqual(_ts_list(src, "CREATE_RUNGS"), rc.RUNGS)

    def test_run_line_rungs_and_efforts(self):
        src = read("hosts")
        self.assertEqual(_ts_list(src, "RUNGS"), rc.RUNGS)
        from vinc_mcp import role_contract as mrc
        self.assertEqual(_ts_list(src, "EFFORTS"), mrc.EFFORTS)

    def test_create_sends_every_required_prop(self):
        src = read("agent-create")
        for key in rc.REQUIRED:
            self.assertRegex(src, rf"\b{key}:", key)


if __name__ == "__main__":
    unittest.main()
