from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from api import query as q  # noqa: E402


class _Store:

    def __init__(self, known: set[str]):
        self.known = known

    def run(self, cypher: str, params: dict | None = None) -> list[dict]:
        if "ALL SHORTEST" in cypher:
            return []
        rows = [{"id": i, "title": i, "domain": ""} for i in sorted(self.known)]
        needle = ""
        for v in (params or {}).values():
            if isinstance(v, str):
                needle = v
                break
        hit = [r for r in rows if needle and needle.split(":", 1)[-1] in r["id"]]
        return hit or []

    def close(self):
        pass


def _path(a: str, b: str, known: set[str]) -> dict:
    return q.shortest_path(a, b, cfg=None, store=_Store(known))


class PathWalksConceptsOnlyTests(unittest.TestCase):
    def test_a_record_paired_with_a_concept_is_refused(self):
        r = _path("record:some-measurement-2026-09-07", "concept:hub",
                  {"record:some-measurement-2026-09-07", "concept:hub"})
        self.assertFalse(r["found"])
        self.assertIn("a record paths only to another record", r.get("error", ""))
        self.assertIn("record:some-measurement-2026-09-07", r.get("error", ""))
        self.assertIn("vinc_neighbors", r.get("hint", ""))

    def test_an_episode_endpoint_is_named_too(self):
        r = _path("episode:pick-a", "episode:pick-b",
                  {"episode:pick-a", "episode:pick-b"})
        self.assertIn("not a pathable node id", r.get("error", ""))
        self.assertIn("episode:pick-a", r["error"])
        self.assertIn("episode:pick-b", r["error"])

    def test_two_concepts_with_no_path_still_talk_about_depth(self):
        r = _path("concept:a", "concept:b", {"concept:a", "concept:b"})
        self.assertFalse(r["found"])
        self.assertIn("no path within max_depth", r.get("error", ""))
        self.assertIn("max_depth", r.get("hint", ""))
        self.assertNotIn("not a pathable node id", r.get("error", ""))

    def test_an_unknown_id_is_still_unknown(self):
        r = _path("concept:ghost", "concept:a", {"concept:a"})
        self.assertIn("unknown node", r.get("error", ""))
        self.assertNotIn("not a pathable node id", r.get("error", ""))

    def test_the_tool_description_names_pathable_and_refused_kinds(self):
        from vinc_mcp import tools
        spec = next(t for t in tools.TOOLS if t["name"] == "vinc_path")
        desc = tools.served_description("vinc_path")
        self.assertIn("TYPED", desc)
        self.assertIn("refused", desc)
        props = spec["inputSchema"]["properties"]
        for k in ("a", "b"):
            self.assertIn("entity", props[k]["description"].lower())


if __name__ == "__main__":
    unittest.main()
