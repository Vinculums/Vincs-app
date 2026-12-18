# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds       # noqa: E402
from api import docsync              # noqa: E402
from api import graphmd              # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()

DAY = "2026-08-01"


class TemplateTests(unittest.TestCase):
    def _built(self, lang):
        r = graphmd.build(None, lang=lang, day=DAY)
        self.assertTrue(r["executed"])
        return r["text"]

    def test_shipped_templates_pass_their_own_rules(self):
        for lang in ("en", "ko"):
            with self.subTest(lang=lang):
                res = graphmd.check(self._built(lang))
                self.assertEqual(res["exit_code"], 0, res["findings"])
                self.assertEqual(res["lang"], lang)

    def test_templates_fit_the_line_budget(self):
        for lang in ("en", "ko"):
            n = graphmd.prose_line_count(self._built(lang))
            self.assertLessEqual(n, graphmd.LINE_WARN, f"{lang}: {n} prose lines")

    def test_templates_are_line_for_line_parallel(self):
        n_en = len(self._built("en").rstrip().split("\n"))
        n_ko = len(self._built("ko").rstrip().split("\n"))
        self.assertEqual(n_en, n_ko, "EN/ko 템플릿 줄 수가 어긋났다(1:1 규격 위반)")

    def test_optional_sections_ship_in_both_templates_in_order(self):
        for lang, (roles, topics, docs) in (("en", ("## Roles", "## Topics", "## Documents")),
                                            ("ko", ("## 역할", "## 주제", "## 문서"))):
            with self.subTest(lang=lang):
                text = self._built(lang)
                i_d, i_r, i_t = text.index(docs), text.index(roles), text.index(topics)
                i_g = text.index(graphmd._GEN_HEAD[lang])
                self.assertTrue(i_d < i_r < i_t < i_g, (i_d, i_r, i_t, i_g))
                self.assertIn("concept:agent-", text)
                self.assertIn("decision:policy-", text)
                self.assertIn("vinc/agent", text)

    def test_a_file_without_the_optional_sections_still_passes(self):
        lines = self._built("en").split("\n")
        i = lines.index("## Roles [schema-fixed]")
        j = lines.index(graphmd._GEN_HEAD["en"])
        stripped = "\n".join(lines[:i] + lines[j:])
        res = graphmd.check(stripped)
        self.assertEqual(res["exit_code"], 0, res["findings"])
        self.assertNotIn("section-order", [f["rule"] for f in res["findings"]])

    def test_optional_section_out_of_order_blocks(self):
        lines = self._built("en").split("\n")
        i = lines.index("## Topics [this graph decides]")
        block, rest = lines[i:i + 3], lines[:i] + lines[i + 3:]
        k = rest.index("## Documents [schema-fixed]")
        res = graphmd.check("\n".join(rest[:k] + block + [""] + rest[k:]))
        self.assertIn("section-order", [f["rule"] for f in res["findings"]])
        self.assertEqual(res["exit_code"], 2)

    def test_legacy_core_vinc_tags_still_validate(self):
        old = self._built("ko")
        for new, legacy in (("[이 그래프가 정함]", "[core]"), ("[주제마다 다름]", "[core]"),
                            ("[스키마 고정]", "[vinc]")):
            old = old.replace(new, legacy)
        res = graphmd.check(old)
        self.assertEqual(res["exit_code"], 0, res["findings"])

    def test_missing_header_blocks(self):
        text = self._built("en").split("\n", 2)[2]
        res = graphmd.check(text)
        self.assertEqual(res["exit_code"], 2)
        self.assertIn("header-marker", [f["rule"] for f in res["findings"]])

    def test_broken_markers_block(self):
        text = self._built("en").replace(graphmd._GEN_TAIL, "")
        res = graphmd.check(text)
        self.assertIn("generated-block", [f["rule"] for f in res["findings"]])
        self.assertEqual(res["exit_code"], 2)

    def test_unknown_edge_blocks(self):
        text = self._built("en").replace(
            "- about: an Episode or Decision to what it is about",
            "- refutes: Concept to Concept.")
        res = graphmd.check(text)
        rules = [f["rule"] for f in res["findings"]]
        self.assertIn("unknown-edge", rules)
        self.assertEqual(res["exit_code"], 2)

    def test_wire_edges_are_always_allowed_without_a_store(self):
        res = graphmd.check(self._built("ko"))
        self.assertNotIn("unknown-edge", [f["rule"] for f in res["findings"]])

    def test_wire_edges_are_exactly_what_ingest_accepts(self):
        from api import fragment
        self.assertEqual(set(graphmd.WIRE_EDGES), set(fragment._EDGE_TYPES))

    def test_a_relations_section_listing_supersedes_passes(self):
        text = self._built("en").replace(
            "- about: Episode or Decision to Concept or Decision.",
            "- about: Episode or Decision to Concept or Decision.\n"
            "- supersedes: new to old, same kind, with evidence.")
        self.assertNotIn("unknown-edge", [f["rule"] for f in graphmd.check(text)["findings"]])

    def test_the_generated_region_names_the_evidenced_schema_edges(self):
        for lang in ("en", "ko"):
            with self.subTest(lang=lang):
                block = graphmd.generated_block({}, lang=lang)
                self.assertNotIn("edge types: none beyond the six above", block)
                self.assertNotIn("엣지 타입: 위 여섯 외에 없음", block)
                rel = "\n".join(graphmd.schema_section("relations", lang))
                self.assertIn("supersedes", rel)
                self.assertIn("returns_to", rel)
        en = graphmd.generated_block({}, lang="en")
        self.assertIn("edge types: none yet (beyond the eight in Relations).\n", en)
        ratified = graphmd.generated_block({"edge_types": ["refutes"]}, lang="en")
        self.assertIn("edge types: refutes (beyond the eight in Relations)", ratified)

    def test_the_walk_sentence_names_a_top_level_topic_of_this_graph(self):
        other = {"domains": ["work/alpha/deep", "work/zebra", "research/papers"],
                 "domain_counts": {"work/alpha/deep": 9, "work/zebra": 4, "research/papers": 5}}
        en = graphmd.generated_block(other, lang="en")
        self.assertIn("'work/alpha' files that node under 'work'", en)
        self.assertIn("vinc_neighbors('domain:work')", en)
        self.assertNotIn("domain:vinc", en)
        self.assertNotIn("'vinc/design'", en)
        ko = graphmd.generated_block(other, lang="ko")
        self.assertIn("'work/alpha' 은 그 노드를 'work' 아래", ko)
        self.assertIn("vinc_neighbors('domain:work')", ko)
        mine = {"domains": ["vinc/ai/eval", "vinc/design/surfaces", "agent/maker"],
                "domain_counts": {"vinc/ai/eval": 98, "vinc/design/surfaces": 79, "agent/maker": 3}}
        self.assertIn("vinc_neighbors('domain:vinc')", graphmd.generated_block(mine, lang="en"))
        self.assertIn("'vinc/ai' files that node under 'vinc'", graphmd.generated_block(mine, lang="en"))

    def test_the_walk_sentence_is_deterministic_and_has_a_fallback(self):
        tie = {"domains": ["b/x", "a/y"], "domain_counts": {"b/x": 3, "a/y": 3}}
        self.assertEqual(graphmd._walk_example(tie), ("a/y", "a"))
        self.assertEqual(graphmd._walk_example({"domains": ["solo"]}), ("solo/subtopic", "solo"))
        for lang in ("en", "ko"):
            empty = graphmd.generated_block({}, lang=lang)
            self.assertIn("domain:topic", empty)
            self.assertNotIn("domain:vinc", empty)

    def test_em_dash_is_a_fix(self):
        text = self._built("en").replace("reuse a close name.", "reuse — a close name.")
        res = graphmd.check(text)
        self.assertEqual(res["exit_code"], 1)
        self.assertEqual([f["rule"] for f in res["findings"]], ["forbidden-glyph"])

    def test_stale_tool_name_is_a_fix(self):
        text = self._built("en").replace("vinc_doc_put", "vinc_doc_upsert")
        res = graphmd.check(text)
        self.assertIn("stale-tool", [f["rule"] for f in res["findings"]])
        self.assertEqual(res["exit_code"], 1)

    def test_a_code_path_that_starts_with_a_tool_prefix_is_not_a_stale_tool(self):
        text = self._built("en") + "\n- A decision about code keeps props.code_ref (Vinc:vinc_mcp/tools.py#dispatch), under vinc_mcp/.\n"
        res = graphmd.check(text)
        self.assertEqual([f for f in res["findings"] if f["rule"] == "stale-tool"], [])

    def test_a_bare_stale_tool_name_is_still_found_beside_a_code_path(self):
        text = self._built("en") + "\n- Use vinc_bogus_tool, not Vinc:vinc_mcp/tools.py.\n"
        res = graphmd.check(text)
        stale = [f["message"] for f in res["findings"] if f["rule"] == "stale-tool"]
        self.assertEqual(stale, ["unknown tool name: vinc_bogus_tool"])

    def test_too_long_blocks(self):
        text = self._built("en") + "\nfiller\n" * 60
        res = graphmd.check(text)
        levels = {f["rule"]: f["level"] for f in res["findings"]}
        self.assertEqual(levels.get("length"), graphmd.BLOCK)

    def test_section_out_of_order_blocks(self):
        lines = self._built("en").split("\n")
        i = lines.index("## Relations [schema-fixed]")
        j = lines.index("## Documents [schema-fixed]")
        lines[i], lines[j] = lines[j], lines[i]
        res = graphmd.check("\n".join(lines))
        self.assertIn("section-order", [f["rule"] for f in res["findings"]])

    def test_unknown_language_degrades_to_one_fix(self):
        res = graphmd.check("# GRAPH.md\n<!-- vinc-graph-md: 1 -->\n\n## Qu'est-ce que c'est\n"
                            "<!-- vinc:generated start -->\n<!-- vinc:generated end -->\n")
        rules = [f["rule"] for f in res["findings"]]
        self.assertEqual(rules.count("section-order"), 1)
        self.assertEqual(res["exit_code"], 1)

    def test_build_preserves_prose_and_replaces_only_the_block(self):
        original = self._built("en").replace(
            "- Do not coin a near-duplicate type; reuse a close name.",
            "- Do not coin a near-duplicate type; reuse a close name.\n- My own house rule.")
        out = graphmd.build(None, existing=original, day="2026-09-09")
        self.assertTrue(out["executed"])
        self.assertTrue(out["replaced"])
        self.assertIn("- My own house rule.", out["text"])
        self.assertIn("built 2026-09-09", out["text"])
        self.assertNotIn("built 2026-08-01", out["text"])

    def test_unknown_lang_falls_back_instead_of_crashing(self):
        out = graphmd.build(None, lang="fr", day=DAY)
        self.assertTrue(out["executed"])
        self.assertEqual(out["lang"], "en")

    def test_build_refuses_a_file_with_broken_markers(self):
        out = graphmd.build(None, existing="# GRAPH.md\n\n## What this is [this graph decides]\nhi\n")
        self.assertFalse(out["executed"])
        self.assertIn("markers", out["error"])


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ValiditySectionTests(unittest.TestCase):

    def test_both_templates_carry_the_section(self):
        for lang, body in (("en", graphmd._TPL_EN), ("ko", graphmd._TPL_KO)):
            self.assertIn("valid_from", body, lang)
            self.assertIn("valid_until", body, lang)

    def test_the_load_bearing_clause_is_stated_not_implied(self):
        self.assertIn("unstated valid_from reads as current", graphmd._TPL_EN)
        self.assertIn("current 로 읽으므로", graphmd._TPL_KO)

    def test_the_section_is_optional_so_older_files_do_not_block(self):
        self.assertIn("validity", graphmd.OPTIONAL_SECTIONS)

    def test_it_has_a_place_in_the_order(self):
        keys = [k for k, _ in graphmd.SECTIONS]
        self.assertIn("validity", keys)
        self.assertLess(keys.index("documents"), keys.index("validity"))

    def test_the_stored_status_enum_is_forbidden_in_the_house_style(self):
        self.assertIn("never store a status of stale, current or new", graphmd._TPL_EN)
        self.assertIn("저장하지 마십시오", graphmd._TPL_KO)


class _StoreCase(unittest.TestCase):

    def _open(self, name):
        from store.backend import open_store
        from store.config import load_config
        st = open_store(load_config({"data_dir": os.path.join(self._tmp, name)}))
        st.provision(dim=4)
        return st

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._saved = {k: os.environ.get(k) for k in
                       ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ.pop("MEMORY_DATA_DIR", None)
        self.A = self._open("A")

    def tearDown(self):
        self.A.close()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _seed_domains(self):
        for i, dom in enumerate(("research", "product")):
            self.A.run(
                "MERGE (c:Concept {concept_id: $id}) SET c.owner_id = $o, c.domain = $d, "
                "c.title = $t", {"id": f"concept:c{i}", "o": "user:a", "d": dom, "t": f"c{i}"})


class StoreTests(_StoreCase):
    def test_empty_graph_gets_a_sentence_not_an_empty_list(self):
        text = graphmd.build(self.A, owner="user:a", day=DAY)["text"]
        self.assertIn("No domains yet", text)
        self.assertEqual(graphmd.check(text, store=self.A, owner="user:a")["exit_code"], 0)

    def test_domains_land_in_the_generated_region(self):
        self._seed_domains()
        text = graphmd.build(self.A, owner="user:a", day=DAY)["text"]
        self.assertIn("research", text)
        self.assertIn("product", text)
        self.assertEqual(graphmd.check(text, store=self.A, owner="user:a")["exit_code"], 0)

    def test_hand_editing_the_generated_region_is_drift(self):
        self._seed_domains()
        text = graphmd.build(self.A, owner="user:a", day=DAY)["text"]
        tampered = text.replace("research", "reserch")
        res = graphmd.check(tampered, store=self.A, owner="user:a")
        rules = [f["rule"] for f in res["findings"]]
        self.assertIn("generated-drift", rules)
        self.assertIn("unknown-domain", rules)
        self.assertEqual(res["exit_code"], 2)

    def test_stale_file_is_drift_after_the_graph_grows(self):
        text = graphmd.build(self.A, owner="user:a", day=DAY)["text"]
        self._seed_domains()
        res = graphmd.check(text, store=self.A, owner="user:a")
        self.assertIn("generated-drift", [f["rule"] for f in res["findings"]])
        rebuilt = graphmd.build(self.A, owner="user:a", existing=text, day=DAY)["text"]
        self.assertEqual(graphmd.check(rebuilt, store=self.A, owner="user:a")["exit_code"], 0)

    def _put_conventions(self, text="# GRAPH.md\nOptimistic concurrency is an example.\n",
                         owner="user:a", doc_id=None):
        return ds.put_doc(self.A, owner=owner, text=text,
                          doc_id=doc_id or graphmd.conventions_doc_id(owner),
                          title="GRAPH.md", origin=graphmd.CONVENTIONS_ORIGIN)

    def test_hidden_from_the_document_list(self):
        self._put_conventions()
        ds.put_doc(self.A, owner="user:a", text="# Real\nOptimistic concurrency in practice.\n",
                   title="Real")
        ids = [d["doc_id"] for d in ds.list_docs(self.A, owner="user:a")["docs"]]
        self.assertNotIn(graphmd.conventions_doc_id("user:a"), ids)
        self.assertEqual(len(ids), 1)

    def test_the_legacy_fixed_id_is_hidden_too(self):
        self._put_conventions(doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID)
        ids = [d["doc_id"] for d in ds.list_docs(self.A, owner="user:a")["docs"]]
        self.assertEqual(ids, [])

    def test_a_document_merely_named_like_it_is_not_hidden(self):
        ds.put_doc(self.A, owner="user:a", text="# notes\n본문\n",
                   doc_id="graph.md~notes", title="notes")
        ids = [d["doc_id"] for d in ds.list_docs(self.A, owner="user:a")["docs"]]
        self.assertEqual(ids, ["graph.md~notes"])

    def test_still_reachable_by_exact_id(self):
        self._put_conventions()
        got = ds.get_doc(self.A, graphmd.conventions_doc_id("user:a"), owner="user:a")
        self.assertTrue(got.get("executed"))
        self.assertIn("GRAPH.md", got.get("text") or "")

    def test_hidden_from_the_left_tree(self):
        from api import query as q
        self._put_conventions()
        tree = q.nav_tree(owner="user:a", store=self.A)
        blob = repr(tree)
        self.assertNotIn(graphmd.conventions_doc_id("user:a"), blob)

    def test_conventions_doc_never_syncs(self):
        conv = graphmd.conventions_doc_id("user:a")
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\nrules\n",
                   doc_id=conv, title="Conventions",
                   origin=graphmd.CONVENTIONS_ORIGIN)
        ds.put_doc(self.A, owner="user:a", text="# 보통 문서\n본문\n", title="보통")

        delta = docsync.export_docs(self.A, owner="user:a", since=0)
        ids = [d["doc_id"] for d in delta["docs"]]
        self.assertNotIn(conv, ids)
        self.assertEqual(len(ids), 1)
        self.assertGreaterEqual(delta["cursor"], 2)

        B = self._open("B")
        try:
            docs = [{"doc_id": d, "title": "theirs", "text": "# theirs\n",
                     "updated_at": "2099", "origin": ""}
                    for d in (graphmd.LEGACY_CONVENTIONS_DOC_ID, conv)]
            res = docsync.import_docs(B, owner="user:b", payload={"docs": docs,
                                                                  "tombstones": []})
            self.assertEqual(res["applied"], 0)
            self.assertEqual(res["skipped"], 2)
            for d in (graphmd.LEGACY_CONVENTIONS_DOC_ID, conv):
                self.assertFalse(ds.get_doc(B, d).get("executed"), d)
        finally:
            B.close()


class SearchFilterTests(unittest.TestCase):

    def _arms(self, rows, top_k=10):
        from api import query as q

        class Stub:
            def fulltext_search(self, *_a, **_k):
                return [dict(r) for r in rows]
        return q._chunk_arms(Stub(), "x", None, top_k, None)[0]

    def test_conventions_chunks_are_dropped(self):
        conv = graphmd.conventions_doc_id("user:a")
        out = self._arms([{"id": "graph.md#00000", "text": "legacy conventions"},
                          {"id": f"{conv}#00000", "text": "conventions"},
                          {"id": "doc-42#00000", "text": "real"}])
        self.assertEqual([r["id"] for r in out], ["doc-42#00000"])

    def test_a_document_merely_named_like_it_survives(self):
        rows = [{"id": "graph.md-notes#00000", "text": "mine"},
                {"id": "graph.md~notes#00000", "text": "mine too"}]
        out = self._arms(rows)
        self.assertEqual([r["id"] for r in out],
                         ["graph.md-notes#00000", "graph.md~notes#00000"])

    def test_filtering_happens_before_the_top_k_cut(self):
        rows = [{"id": f"graph.md#{i:05d}", "text": "c"} for i in range(3)]
        rows += [{"id": f"doc-{i}#00000", "text": "r"} for i in range(3)]
        out = self._arms(rows, top_k=3)
        self.assertEqual(len(out), 3)
        self.assertTrue(all(r["id"].startswith("doc-") for r in out))


class ToolContractTests(unittest.TestCase):

    def test_conventions_is_a_read_only_tool(self):
        from vinc_mcp import tools
        spec = next(t for t in tools.specs() if t["name"] == "vinc_conventions")
        self.assertTrue(spec["annotations"]["readOnlyHint"])
        self.assertNotIn("required", spec["inputSchema"])

    def test_ingest_points_at_conventions(self):
        from vinc_mcp import tools
        self.assertIn("vinc_conventions", tools.served_description("vinc_ingest"))

    def test_tool_routes_to_the_sidecar_route(self):
        from vinc_mcp import tools
        from vinc_mcp.bridge import Bridge

        class Stub(Bridge):
            def __init__(self):
                super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
                self.seen = None

            def request(self, method, path, params=None, body=None):
                self.seen = (method, path, params)
                return {"ok": True}

        b = Stub()
        tools.call("vinc_conventions", {}, b)
        self.assertEqual(b.seen[0], "GET")
        self.assertEqual(b.seen[1], "/conventions")
        self.assertEqual(b.seen[2]["owner"], "user:local")

    def test_web_proxy_allowlist_carries_it(self):
        from vinc_mcp.http_server import _PROXY_OPS
        self.assertEqual(_PROXY_OPS.get("conventions"), ("GET", "/conventions"))
        self.assertEqual(_PROXY_OPS.get("conventions-build"),
                         ("POST", "/conventions/build"))


class ConventionsRouteTests(_StoreCase):

    def _app(self):
        from api.server import VincApp
        return VincApp(store=self.A)

    def test_default_when_no_document_yet(self):
        self._seed_domains()
        code, out = self._app().read_conventions({"owner": "user:a"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["source"], "default")
        self.assertTrue(out["missing"])
        self.assertIn("research", out["text"])
        self.assertIn("relates_to", out["text"])

    def test_the_owners_own_document_wins(self):
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n내 관례\n",
                   doc_id=graphmd.conventions_doc_id("user:a"), title="GRAPH.md",
                   origin=graphmd.CONVENTIONS_ORIGIN)
        code, out = self._app().read_conventions({"owner": "user:a"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["source"], "doc")
        self.assertNotIn("missing", out)
        self.assertIn("내 관례", out["text"])
        self.assertEqual(out["schema_sections"], "generated")
        self.assertIn("supersedes", out["text"])

    def test_the_response_names_the_id_the_app_must_write_to(self):
        app = self._app()
        code, out = app.read_conventions({"owner": "user:a"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["doc_id"], graphmd.conventions_doc_id("user:a"))
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n내 관례\n",
                   doc_id=out["doc_id"], title="GRAPH.md")
        self.assertIn("내 관례", app.read_conventions({"owner": "user:a"})[1]["text"])

    def test_a_second_owner_can_write_its_own_conventions(self):
        app = self._app()
        first = app.write_conventions_build({"owner": "user:a"})[1]
        self.assertTrue(first["executed"], first)
        second = app.write_conventions_build({"owner": "team:t1"})
        self.assertEqual(second[0], 200, second[1])
        self.assertTrue(second[1]["doc"]["executed"], second[1]["doc"])
        self.assertNotEqual(graphmd.conventions_doc_id("user:a"),
                            graphmd.conventions_doc_id("team:t1"))
        for owner in ("user:a", "team:t1"):
            got = app.read_conventions({"owner": owner})[1]
            self.assertEqual(got["source"], "doc", owner)

    def test_the_owner_holding_the_legacy_id_keeps_that_seat(self):
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n구 자리\n",
                   doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID, title="GRAPH.md",
                   origin=graphmd.CONVENTIONS_ORIGIN)
        app = self._app()
        got = app.read_conventions({"owner": "user:a"})[1]
        self.assertEqual(got["doc_id"], graphmd.LEGACY_CONVENTIONS_DOC_ID)
        self.assertIn("구 자리", got["text"])
        app.write_conventions_build({"owner": "user:a"})
        self.assertFalse(
            ds.get_doc(self.A, graphmd.conventions_doc_id("user:a"), owner="user:a").get("executed"),
            "구 자리를 쥔 owner 에게 둘째 사본이 생겼다")

    def test_the_legacy_seat_does_not_block_anybody_else(self):
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n먼저 쓴 사람\n",
                   doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID, title="GRAPH.md")
        app = self._app()
        code, res = app.write_conventions_build({"owner": "user:b"})
        self.assertEqual(code, 200, res)
        self.assertTrue(res["doc"]["executed"], res["doc"])
        self.assertNotIn("먼저 쓴 사람", app.read_conventions({"owner": "user:b"})[1]["text"])

    def test_a_raw_put_naming_the_legacy_id_lands_on_the_owners_seat(self):
        from store import pkns
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n점유자\n",
                   doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID, title="GRAPH.md")
        res = ds.put_doc(self.A, owner="user:b", text="# GRAPH.md\n둘째\n",
                         doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID, title="GRAPH.md")
        self.assertTrue(res["executed"], res)
        expected = (graphmd.LEGACY_CONVENTIONS_DOC_ID if pkns.enabled()
                    else graphmd.conventions_doc_id("user:b"))
        self.assertEqual(res["doc_id"], expected)
        legacy = ds.get_doc(self.A, graphmd.LEGACY_CONVENTIONS_DOC_ID, owner="user:a")
        self.assertIn("점유자", legacy.get("text", "") or "".join(c.get("text", "") for c in legacy.get("chunks", [])), legacy)
        again = ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n점유자 갱신\n",
                           doc_id=graphmd.LEGACY_CONVENTIONS_DOC_ID, title="GRAPH.md")
        self.assertEqual(again["doc_id"], graphmd.LEGACY_CONVENTIONS_DOC_ID, again)

    def test_language_choice_applies_to_the_default(self):
        code, out = self._app().read_conventions({"owner": "user:a", "lang": "ko"})
        self.assertEqual(code, 200, out)
        self.assertIn("노드 종류", out["text"])

    def test_the_route_is_actually_wired(self):
        import contextlib, json as _json, threading, urllib.request
        from api.auth import SessionAuth
        from api.server import make_server

        app = self._app()
        app.auth = SessionAuth(token="t-graphmd")
        httpd = make_server(app, host="127.0.0.1", port=0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{httpd.server_address[1]}/conventions?owner=user:a")
            req.add_header("Authorization", "Bearer t-graphmd")
            with contextlib.closing(urllib.request.urlopen(req, timeout=5)) as resp:
                self.assertEqual(resp.status, 200)
                out = _json.loads(resp.read().decode("utf-8"))
            self.assertEqual(out["source"], "default")
            self.assertIn("relates_to", out["text"])
        finally:
            httpd.shutdown()

    def test_build_route_saves_and_keeps_the_prose(self):
        app = self._app()
        code, first = app.write_conventions_build({"owner": "user:a"})
        self.assertEqual(code, 200, first)
        mine = first["text"].replace("- Do not coin a near-duplicate type; reuse a close name.",
                                     "- Do not coin a near-duplicate type; reuse a close name.\n- My rule.")
        ds.put_doc(self.A, owner="user:a", text=mine,
                   doc_id=graphmd.conventions_doc_id("user:a"), title="GRAPH.md")
        self._seed_domains()
        code, second = app.write_conventions_build({"owner": "user:a"})
        self.assertEqual(code, 200, second)
        self.assertIn("- My rule.", second["text"])
        self.assertIn("research", second["text"])
        stored = ds.get_doc(self.A, graphmd.conventions_doc_id("user:a"), owner="user:a")
        self.assertEqual(stored.get("text"), second["text"])

    def test_build_route_needs_an_owner(self):
        code, out = self._app().write_conventions_build({})
        self.assertEqual(code, 400)
        self.assertIn("owner", out["error"])

    def test_another_owner_does_not_see_it(self):
        ds.put_doc(self.A, owner="user:a", text="# GRAPH.md\n내 관례\n",
                   doc_id=graphmd.conventions_doc_id("user:a"), title="GRAPH.md")
        code, out = self._app().read_conventions({"owner": "user:b"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["source"], "default")
        self.assertNotIn("내 관례", out["text"])


if __name__ == "__main__":
    unittest.main()


class GeneratedSchemaSectionTests(unittest.TestCase):

    def _sec(self, key, lang="en"):
        return "\n".join(graphmd.schema_section(key, lang))

    def test_every_allowed_pair_clause_appears_in_relations(self):
        from api import fragment as fr
        rest = fr._ALLOWED_PAIRS_HINT.partition(": ")[2]
        for lang in ("en", "ko"):
            rel = self._sec("relations", lang)
            for clause in (c.strip() for c in rest.split("; ") if c.strip()):
                self.assertIn(clause, rel, lang)

    def test_node_kinds_list_the_fields_each_table_keeps(self):
        from api import fragment as fr
        nodes = self._sec("nodes")
        for label in ("Record", "Decision", "Concept", "Episode"):
            line = next(ln for ln in nodes.splitlines() if ln.startswith(f"- {label}:"))
            for f in graphmd._kept(label):
                self.assertIn(f, line, label)
        for prefix in fr._NODE_MAP:
            self.assertIn(f"{prefix}:", nodes)

    def test_a_changed_constant_changes_the_section(self):
        from unittest import mock
        from api import fragment as fr
        with mock.patch.object(fr, "_CLAIM_PROPS", fr._CLAIM_PROPS + ("probe_field",)):
            self.assertIn("probe_field", self._sec("nodes"))
        self.assertNotIn("probe_field", self._sec("nodes"))

    def test_evidence_is_required_only_where_the_write_path_skips_without_it(self):
        rel = self._sec("relations")
        line = next(ln for ln in rel.splitlines() if ln.startswith("Evidence is required"))
        self.assertIn("supersedes and returns_to", line)
        self.assertNotIn("relates_to", line.split("stored on")[0])

    def test_en_and_ko_sections_are_line_parallel(self):
        for key in graphmd.SCHEMA_KEYS:
            self.assertEqual(len(graphmd.schema_section(key, "en")),
                             len(graphmd.schema_section(key, "ko")), key)

    def test_an_owner_documents_wrong_schema_text_is_replaced(self):
        built = graphmd.build(None, lang="en", day="d")["text"]
        wrong = built.replace("Evidence is required on", "Evidence is optional; it was once required on")
        self.assertNotEqual(wrong, built)
        fixed, inserted = graphmd.with_schema_sections(wrong)
        self.assertEqual(inserted, [])
        self.assertNotIn("Evidence is optional", fixed)
        self.assertEqual(fixed, built)

    def test_missing_sections_are_inserted_in_spec_order_outside_the_generated_region(self):
        built = graphmd.build(None, lang="en", day="d")["text"]
        lines = built.splitlines()
        keep, skip = [], False
        for ln in lines:
            if ln.startswith("## "):
                skip = any(graphmd._is_heading(ln, k) for k in graphmd.SCHEMA_KEYS)
            elif graphmd.GEN_START_RE.match(ln):
                skip = False
            if not skip:
                keep.append(ln)
        bare = "\n".join(keep) + "\n"
        out, inserted = graphmd.with_schema_sections(bare)
        self.assertEqual(sorted(inserted), sorted(graphmd.SCHEMA_KEYS))
        order = [k for k, _ in graphmd.SECTIONS]
        seen = [k for ln in out.splitlines() for k in order if graphmd._is_heading(ln, k)]
        self.assertEqual(seen, sorted(seen, key=order.index))
        gen = next(i for i, ln in enumerate(out.splitlines()) if graphmd.GEN_START_RE.match(ln))
        for key in graphmd.SCHEMA_KEYS:
            at = next(i for i, ln in enumerate(out.splitlines()) if graphmd._is_heading(ln, key))
            self.assertLess(at, gen, key)
        self.assertEqual(graphmd.with_schema_sections(out), (out, []))

    def test_the_prose_budget_does_not_count_schema_sections(self):
        built = graphmd.build(None, lang="en", day="d")["text"]
        total = len(built.rstrip().split("\n"))
        prose = graphmd.prose_line_count(built)
        schema = sum(len(graphmd.schema_section(k, "en")) for k in graphmd.SCHEMA_KEYS)
        self.assertLess(prose, total - schema + 1)
        self.assertLessEqual(prose, graphmd.LINE_WARN)
