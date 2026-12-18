from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import query as q  # noqa: E402
from store.querybase import execute  # noqa: E402

PRODUCTION = ("api", "store", "engines", "vinc_mcp", "vinc_rag", "vinc_store", "scripts")


class _Store:
    def __init__(self):
        self.calls = []

    def run(self, cypher, params=None):
        self.calls.append(cypher)
        return []


class DisplayOnlyPlanTests(unittest.TestCase):
    def test_decide_plan_is_display_only(self):
        self.assertTrue(q.decide_plan("t").display_only)

    def test_execute_refuses_a_display_only_plan(self):
        store = _Store()
        with self.assertRaises(ValueError):
            execute(q.decide_plan("t"), store=store)
        self.assertEqual(store.calls, [])

    def test_decide_does_not_run_the_display_plan(self):
        store = _Store()
        q.decide("t", store=store)
        self.assertNotIn(q.decide_plan("t").cypher, store.calls)

    def test_production_code_only_renders_decide_plan(self):
        offenders = []
        for top in PRODUCTION:
            for path in sorted((ROOT / top).rglob("*.py")) if (ROOT / top).is_dir() else ():
                tree = ast.parse(path.read_text(encoding="utf-8"))
                parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Call) and getattr(node.func, "attr",
                            getattr(node.func, "id", None)) == "decide_plan"):
                        continue
                    parent = parents.get(id(node))
                    if isinstance(parent, ast.Attribute) and parent.attr == "to_dict":
                        continue
                    if isinstance(parent, ast.Assign):
                        names = {t.id for t in parent.targets if isinstance(t, ast.Name)}
                        if names and self._only_rendered(tree, names):
                            continue
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(offenders, [])

    @staticmethod
    def _only_rendered(tree, names):
        parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in names and isinstance(node.ctx, ast.Load):
                parent = parents.get(id(node))
                if not (isinstance(parent, ast.Attribute) and parent.attr == "to_dict"):
                    return False
        return True


if __name__ == "__main__":
    unittest.main()
