# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import graph_read, query as q  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


class Recency(unittest.TestCase):

    def test_same_distance_newer_ranks_higher(self):
        nodes = [{"id": "old", "ts": "2025-09-28"}, {"id": "new", "ts": "2026-09-20"}]
        r = q.ppr_recent(nodes, {"old": 0.5, "new": 0.5})
        self.assertGreater(r["new"], r["old"])
        self.assertAlmostEqual(sum(r.values()), 1.0)

    def test_weight_zero_is_plain_ppr(self):
        nodes = [{"id": "a", "ts": "2020-01-01"}, {"id": "b", "ts": "2026-09-27"}]
        r = q.ppr_recent(nodes, {"a": 0.7, "b": 0.3}, weight=0.0)
        self.assertAlmostEqual(r["a"], 0.7)
        self.assertAlmostEqual(r["b"], 0.3)

    def test_unknown_time_gets_the_average(self):
        nodes = [{"id": "a", "ts": "2026-09-28"}, {"id": "b", "ts": "2025-09-28"},
                 {"id": "c", "ts": ""}]
        r = q.ppr_recent(nodes, {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3})
        self.assertLess(r["b"], r["c"])
        self.assertLess(r["c"], r["a"])

    def test_one_half_life_halves_the_recency_share(self):
        nodes = [{"id": "a", "ts": "2026-09-28"}, {"id": "b", "ts": "2026-06-30"}]
        r = q.ppr_recent(nodes, {"a": 0.5, "b": 0.5}, weight=1.0)
        self.assertAlmostEqual(r["a"] / r["b"], 2.0, places=6)

    def test_age_is_measured_from_the_newest_node_not_today(self):
        nodes = [{"id": "a", "ts": "2020-01-01"}, {"id": "b", "ts": "2019-10-03"}]
        r = q.ppr_recent(nodes, {"a": 0.5, "b": 0.5})
        self.assertAlmostEqual(r["a"] / r["b"], 1.0 / 0.75, places=6)

    def test_shifting_every_timestamp_changes_nothing(self):
        base = (("s", "2026-09-01"), ("x", "2024-01-01"), ("y", ""))

        def run(days):
            shaped = {"nodes": [{"id": i, "ts": (dt.date.fromisoformat(t)
                                                 + dt.timedelta(days=days)).isoformat()
                                 if t else ""} for i, t in base],
                      "edges": [{"source": "s", "target": "x", "type": "RELATED_TO"},
                                {"source": "s", "target": "y", "type": "RELATED_TO"}]}
            q.attach_ppr(shaped, ["s"], recent=True)
            return {n["id"]: (n["ppr"], n["ppr_recent"]) for n in shaped["nodes"]}

        self.assertEqual(run(0), run(-400))

    def test_attach_ppr_adds_the_mix_only_when_asked(self):
        def shaped():
            return {"nodes": [{"id": "s", "ts": "2026-09-01"}, {"id": "x", "ts": "2024-01-01"}],
                    "edges": [{"source": "s", "target": "x", "type": "RELATED_TO"}]}
        plain = q.attach_ppr(shaped(), ["s"])
        mixed = q.attach_ppr(shaped(), ["s"], recent=True)
        for a, b in zip(plain["nodes"], mixed["nodes"]):
            self.assertNotIn("ppr_recent", a)
            self.assertEqual(a["ppr"], b["ppr"])
            self.assertIn("ppr_recent", b)


class PrizeSubgraph(unittest.TestCase):

    def _graph(self):
        nodes = [{"id": i} for i in ("root", "a", "b", "c", "d")]
        edges = [{"source": "root", "target": "a"}, {"source": "root", "target": "b"},
                 {"source": "b", "target": "c"}, {"source": "c", "target": "d"}]
        return nodes, edges

    def test_a_far_central_node_beats_a_near_peripheral_one(self):
        nodes, edges = self._graph()
        prizes = {"root": 0.3, "a": 0.01, "b": 0.1, "c": 0.5, "d": 0.02}
        self.assertEqual(q.prize_subgraph(nodes, edges, prizes, "root", 3), ["root", "b", "c"])

    def test_connected_rooted_and_within_budget(self):
        nodes, edges = self._graph()
        prizes = {"a": 0.9, "d": 0.8}
        got = q.prize_subgraph(nodes, edges, prizes, "root", 4)
        self.assertEqual(got[0], "root")
        self.assertEqual(len(got), 4)
        if "d" in got:
            self.assertIn("c", got)

    def test_deterministic_and_unknown_root(self):
        nodes, edges = self._graph()
        self.assertEqual(q.prize_subgraph(nodes, edges, {}, "root", 3),
                         q.prize_subgraph(list(reversed(nodes)), list(reversed(edges)), {},
                                          "root", 3))
        self.assertEqual(q.prize_subgraph(nodes, edges, {}, "nope", 3), [])


def _kinds(res: dict) -> dict:
    out: dict = {}
    for n in res["nodes"]:
        out[n["kind"]] = out.get(n["kind"], 0) + 1
    return out


def _canon(res: dict) -> dict:
    return {**res, "nodes": sorted(res["nodes"], key=lambda n: n["id"]),
            "edges": sorted(res["edges"], key=lambda e: json.dumps(e, sort_keys=True))}


def _without_recent(res: dict) -> dict:
    for n in res["nodes"]:
        assert "ppr_recent" in n, n["id"]
        n.pop("ppr_recent")
    return _canon(res)


def _connected_from(res: dict, seed: str) -> set:
    adj: dict = {n["id"]: set() for n in res["nodes"]}
    for e in res["edges"]:
        adj[e["source"]].add(e["target"])
        adj[e["target"]].add(e["source"])
    seen, stack = {seed}, [seed]
    while stack:
        for u in adj[stack.pop()]:
            if u not in seen:
                seen.add(u)
                stack.append(u)
    return seen


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치")
class _Store(unittest.TestCase):
    OWNER = "tenant:local"
    SEED = "concept:seed"

    def nodes_and_edges(self) -> tuple[list, list]:
        raise NotImplementedError

    def setUp(self):
        from api import fragment as frag
        from store.backend import open_store
        from store.config import load_config
        keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
        self._keep = {k: os.environ.get(k) for k in keys}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
        os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
        cfg = load_config()
        self.store = open_store(cfg)
        self.store.provision(dim=cfg.embedding_dim)
        nodes, edges = self.nodes_and_edges()
        frag.merge_fragment({"owner": self.OWNER, "nodes": nodes, "edges": edges},
                            store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def g(self, **kw) -> dict:
        return q.graph(owner=self.OWNER, seed=self.SEED, store=self.store, **kw)


class GraphSelect(_Store):

    def nodes_and_edges(self):
        nodes = [{"id": self.SEED, "type": "concept", "title": "Seed"}]
        edges = []
        for i in range(8):
            nodes.append({"id": f"concept:leaf{i}", "type": "concept", "title": f"Leaf {i}"})
            edges.append({"from": self.SEED, "to": f"concept:leaf{i}", "type": "relates_to"})
        for j in range(6):
            nodes.append({"id": f"concept:far{j}", "type": "concept", "title": f"Far {j}"})
            edges.append({"from": "concept:leaf0", "to": f"concept:far{j}", "type": "relates_to"})
        for rid, on in (("record:s0", self.SEED), ("record:s1", self.SEED),
                        ("record:f0", "concept:far0")):
            nodes.append({"id": rid, "type": "record", "title": rid})
            edges.append({"from": rid, "to": on, "type": "relates_to"})
        nodes.append({"id": "decision:d", "type": "decision", "title": "D"})
        edges += [{"from": "decision:d", "to": f"concept:far{j}", "type": "about"}
                  for j in range(6)]
        return nodes, edges

    def test_default_is_unchanged(self):
        a = self.g(depth=2, max_nodes=10)
        self.assertNotIn("selection", a)
        self.assertFalse([n["id"] for n in a["nodes"] if "ppr_recent" in n])
        self.assertEqual(a["depth_budget"], {"requested_depth": 2, "served_depth": 1,
                                             "reach_at_requested": 14, "reach_served": 8,
                                             "max_nodes": 10})
        self.assertEqual(_kinds(a), {"concept": 9, "record": 2})
        self.assertEqual(_kinds(self.g(depth=2)), {"concept": 15, "record": 3, "decision": 1})

    def test_a_decision_seed_falls_back_to_layers_and_says_so(self):
        kw = {"seed": "decision:d", "depth": 2, "max_nodes": 5}
        res = q.graph(owner=self.OWNER, store=self.store, select="prize", **kw)
        sel = res.pop("selection")
        self.assertEqual((sel["method"], sel["requested"]), ("layers", "prize"))
        self.assertIn("concept seeds only", sel["note"])
        self.assertEqual(_without_recent(res),
                         _canon(q.graph(owner=self.OWNER, store=self.store, **kw)))

    def test_prize_keeps_the_depth_and_fills_the_budget(self):
        res = self.g(depth=2, max_nodes=10, select="prize")
        self.assertEqual(res["depth"], 2)
        self.assertNotIn("depth_budget", res)
        sel = res["selection"]
        self.assertEqual((sel["method"], sel["reach"], sel["kept"]), ("prize", 14, 10))
        self.assertEqual(_kinds(res)["concept"], 11)
        ids = {n["id"] for n in res["nodes"]}
        self.assertIn("concept:leaf0", ids)
        self.assertTrue({"record:s0", "record:s1"} <= ids)
        self.assertEqual(_connected_from(res, self.SEED), ids)
        self.assertIn("the 14 concepts", sel["note"])
        self.assertNotIn("not candidates", sel["note"])
        self.assertNotIn("prize_kept", sel)

    def test_rows_and_axes_are_read_for_the_kept_concepts_only(self):
        from unittest import mock
        seen: list = []

        def spy(fn):
            def wrapped(*a, **kw):
                seen.append(tuple(kw["ids"] if "ids" in kw else a[0]))
                return fn(*a, **kw)
            return wrapped

        with mock.patch.object(graph_read, "graph_rows_for_ids_plan", spy(q.graph_rows_for_ids_plan)), \
                mock.patch.object(graph_read, "_GRAPH_READ_PLANS",
                                  tuple(spy(f) for f in q._GRAPH_READ_PLANS)):
            res = self.g(depth=2, max_nodes=5, select="prize")
        self.assertEqual(res["selection"]["kept"], 5)
        self.assertEqual(len(seen), 1 + len(q._GRAPH_READ_PLANS))
        self.assertIn(self.SEED, seen[0])
        self.assertTrue(all(ids == seen[0] for ids in seen))
        self.assertEqual(len(seen[0]), 6)

    def test_the_cap_counts_concepts(self):
        from unittest import mock
        with mock.patch.object(graph_read, "PRIZE_REACH_CAP", 13):
            res = self.g(depth=2, max_nodes=10, select="prize")
        self.assertEqual(res["selection"]["method"], "layers")
        self.assertIn("reach 14 ", res["selection"]["note"])
        self.assertEqual(res["depth_budget"]["reach_at_requested"], 14)


class PrizeUnit(_Store):

    def nodes_and_edges(self):
        nodes = [{"id": self.SEED, "type": "concept", "title": "Seed"}]
        edges = []
        for i in range(10):
            nodes.append({"id": f"concept:n{i}", "type": "concept", "title": f"N {i}"})
            edges.append({"from": self.SEED, "to": f"concept:n{i}", "type": "relates_to"})
        for j in range(6):
            nodes.append({"id": f"record:r{j}", "type": "record", "title": f"R {j}"})
            edges.append({"from": f"record:r{j}", "to": self.SEED, "type": "relates_to"})
        return nodes, edges

    def test_a_budget_that_fits_is_the_same_as_layers(self):
        layers = self.g(depth=2, max_nodes=10)
        self.assertEqual(_kinds(layers), {"concept": 11, "record": 6})
        self.assertNotIn("depth_budget", layers)
        self.assertEqual(_without_recent(self.g(depth=2, max_nodes=10, select="prize")),
                         _canon(layers))

    def test_a_cut_keeps_the_seeds_own_records(self):
        res = self.g(depth=2, max_nodes=5, select="prize")
        self.assertEqual(res["depth"], 2)
        self.assertEqual((res["selection"]["reach"], res["selection"]["kept"]), (10, 5))
        self.assertEqual(_kinds(res), {"concept": 6, "record": 6})


class RecordOnlyReach(_Store):

    def nodes_and_edges(self):
        nodes = [{"id": self.SEED, "type": "concept", "title": "Seed"}]
        edges = []
        for i in range(2):
            nodes.append({"id": f"concept:n{i}", "type": "concept", "title": f"N {i}"})
            edges.append({"from": self.SEED, "to": f"concept:n{i}", "type": "relates_to"})
        for j in range(12):
            nodes.append({"id": f"concept:x{j}", "type": "concept", "title": f"X {j}"})
            nodes.append({"id": f"record:r{j}", "type": "record", "title": f"R {j}"})
            edges.append({"from": f"record:r{j}", "to": self.SEED, "type": "relates_to"})
            edges.append({"from": f"record:r{j}", "to": f"concept:x{j}", "type": "relates_to"})
        return nodes, edges

    def test_nothing_to_cut_falls_back_to_layers(self):
        layers = self.g(depth=2, max_nodes=5)
        self.assertEqual(layers["depth_budget"]["served_depth"], 1)
        res = self.g(depth=2, max_nodes=5, select="prize")
        sel = res.pop("selection")
        self.assertEqual((sel["method"], sel["requested"]), ("layers", "prize"))
        self.assertIn("only 2 of the 14 concepts", sel["note"])
        self.assertEqual(_without_recent(res), _canon(layers))

    def test_a_real_cut_names_what_it_could_not_rank(self):
        res = self.g(depth=2, max_nodes=1, select="prize")
        sel = res["selection"]
        self.assertEqual((sel["method"], sel["reach"], sel["kept"]), ("prize", 14, 1))
        self.assertIn("the 2 concepts", sel["note"])
        self.assertIn("12 concepts reached only through", sel["note"])
        self.assertNotIn("every concept", sel["note"])


class Surfaces(unittest.TestCase):

    def test_the_tool_passes_select(self):
        from vinc_mcp import tools

        class _B:
            owner = "tenant:local"

            def request(self, method, path, params=None, body=None, **kw):
                self.seen = params
                return {}

        b = _B()
        tools._t_graph({"seed_id": "concept:x", "select": "prize"}, b)
        self.assertEqual(b.seen["select"], "prize")
        tools._t_graph({"seed_id": "concept:x", "select": "bogus"}, b)
        self.assertNotIn("select", b.seen)
        spec = {s["name"]: s for s in tools.specs()}["vinc_graph"]
        self.assertEqual(spec["inputSchema"]["properties"]["select"]["enum"], ["layers", "prize"])


if __name__ == "__main__":
    unittest.main()
