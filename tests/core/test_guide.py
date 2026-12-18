from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from api import graphmd, guide, node_schema, query as q, space_policy, space_shape
from api.server import VincApp
from tests.core.test_first_contact_store import OWNER, app_for, ingest, situation, store  # noqa: F401
from tests.core.test_starters_store import pack_nodes
from vinc_mcp.tools import TOOLS, _FRAGMENT_SCHEMA

LANGS = ("en", "ko")
EMPTY_SPACE_CAP = {"en": 13_000, "ko": 13_312}
OWNER_CAP = 13_312
VINC_SPACE_SERVED = 12_849
SEPARATOR = len("\n\n")
GUIDE_PATH = Path(guide.__file__)

TOOL_NAMES = {t["name"] for t in TOOLS}


def read(st, lang="en", **extra):
    code, out = VincApp.read_conventions(app_for(st), {"owner": OWNER, "lang": lang, **extra})
    assert code == 200 and out["executed"] is True, out
    return out["text"]


def region(text):
    return text[text.index("<!-- vinc:generated start"):text.index("<!-- vinc:generated end")]


def guide_block(text, lang):
    heading = "## Guide" if lang == "en" else "## 안내서"
    start = text.index(heading)
    return text[start:text.index("\n\n## ", start)]


def write(st, payload):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, **payload})
    assert status == 200 and res["executed"] is True, res
    return res


def counts(st):
    tables = ("Concept", "Record", "Decision", "Episode", "Entity", "_DocMeta", "Chunk")
    out = {t: st.run(f"MATCH (n:{t}) RETURN count(n) AS n")[0]["n"] for t in tables}
    out["edges"] = st.run("MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"]
    return out


def searched(st):
    res = q.search("nightly backup", owner=OWNER, store=st, top_k=10)
    return [(h["id"], h["updated_at"]) for h in res.get("node_hits") or []]


class TestTheSource:
    def test_it_holds_five_sections_in_both_languages_and_a_version(self):
        assert isinstance(guide.GUIDE_VERSION, int) and guide.GUIDE_VERSION >= 1
        assert len(guide.ORDER) == 5 and len(set(guide.ORDER)) == 5
        for lang in LANGS:
            assert tuple(guide.SECTIONS[lang]) == guide.ORDER
            assert all(guide.SECTIONS[lang][key].strip() for key in guide.ORDER)

    def test_it_neither_reads_a_store_nor_writes_one(self):
        tree = ast.parse(GUIDE_PATH.read_text(encoding="utf-8"))
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert imported <= {"__future__", "copy"}, imported

    def test_the_text_has_no_em_dash(self):
        for lang in LANGS:
            for text in (guide.block(lang), guide.block(lang, decisions=1)):
                assert not any(g in text for g in graphmd.FORBIDDEN_GLYPHS)

    def test_the_block_is_the_full_guide_with_no_decisions_and_a_pointer_after(self):
        for lang in LANGS:
            full, pointer = guide.block(lang), guide.block(lang, decisions=1)
            assert guide.block(lang, decisions=0) == full
            assert guide.block(lang, decisions=40) == pointer
            assert all(guide.SECTIONS[lang][key] in full for key in guide.ORDER)
            assert all(guide.SECTIONS[lang][key] not in pointer for key in guide.ORDER)
            assert len(pointer.splitlines()) == 2 and f"v{guide.GUIDE_VERSION}" in pointer

    def test_the_sizes_are_inside_the_stage_limits(self):
        assert guide.FULL_BYTES == {"en": 600, "ko": 800} and guide.POINTER_BYTES == 120
        for lang in LANGS:
            assert len(guide.block(lang).encode()) <= guide.FULL_BYTES[lang], lang
            assert len(guide.block(lang, decisions=1).encode()) <= guide.POINTER_BYTES, lang


class TestTheServedText:
    def test_an_empty_space_is_served_the_full_guide_and_stays_under_the_caps(self, store):
        for lang in LANGS:
            text = read(store, lang)
            assert guide_block(text, lang) == guide.block(lang)
            assert len(text.encode()) <= EMPTY_SPACE_CAP[lang], (lang, len(text.encode()))
            assert len(text.encode()) <= OWNER_CAP

    def test_the_generated_region_carries_the_block_between_the_vocabulary_and_the_profiles(self, store):
        text = read(store)
        assert text.index("## Types in use") < text.index("## Guide") < text.index("## Topic profiles")
        assert text.index("## Guide") > text.index("<!-- vinc:generated start")
        assert text.index("## Guide") < text.index("<!-- vinc:generated end")

    def test_the_three_stages_follow_the_decision_count_and_not_the_starters(self, store):
        ingest(store, pack_nodes())
        assert guide_block(read(store), "en") == guide.block("en")
        write(store, guide.example("record"))
        assert guide_block(read(store), "en") == guide.block("en")
        write(store, guide.example("decision"))
        text = read(store)
        assert guide_block(text, "en") == guide.block("en", decisions=1)
        assert "Start:" not in text and "Tools: ask" not in text
        assert guide_block(read(store, "ko"), "ko") == guide.block("ko", decisions=1)

    def test_a_stored_conventions_document_gets_the_block_too(self, store):
        stored = graphmd.build(store, owner=OWNER, day="2026-11-27")["text"]
        stored = stored.replace(guide.block("en"), "")
        status, _ = VincApp.write_doc_put(app_for(store), {"owner": OWNER, "text": stored, "title": "GRAPH.md",
                                                           "id": graphmd.conventions_doc_id(OWNER),
                                                           "origin": graphmd.CONVENTIONS_ORIGIN})
        assert status == 200
        code, out = VincApp.read_conventions(app_for(store), {"owner": OWNER})
        assert out["source"] == "doc" and out["generated_recomputed"] is True
        assert guide_block(out["text"], "en") == guide.block("en")
        write(store, guide.example("decision"))
        assert guide_block(read(store), "en") == guide.block("en", decisions=1)

    def test_the_space_that_has_decisions_stays_inside_the_owner_cap_with_the_pointer(self):
        pointer = len(guide.block("en", decisions=1).encode())
        assert VINC_SPACE_SERVED + pointer + SEPARATOR <= OWNER_CAP

    def test_a_graph_without_a_store_reads_as_having_no_decisions(self):
        assert guide_block(graphmd.build(None, lang="en", day="2026-11-27")["text"], "en") == guide.block("en")
        assert guide_block(graphmd.build(None, lang="ko", day="2026-11-27")["text"], "ko") == guide.block("ko")

    def test_the_check_matches_the_region_at_each_stage_and_flags_no_em_dash(self, store):
        for lang in LANGS:
            text = graphmd.build(store, owner=OWNER, lang=lang, day="2026-11-27")["text"]
            res = graphmd.check(text, store=store, owner=OWNER)
            assert (res["blocks"], res["fixes"]) == (0, 0), res["findings"]
            assert "—" not in text
        write(store, guide.example("decision"))
        for lang in LANGS:
            text = graphmd.build(store, owner=OWNER, lang=lang, day="2026-11-27")["text"]
            assert graphmd.check(text, store=store, owner=OWNER)["exit_code"] == 0
        stale = graphmd.build(None, lang="en", day="2026-11-27")["text"]
        assert "generated-drift" in [f["rule"] for f in graphmd.check(stale, store=store, owner=OWNER)["findings"]]


class TestReadingWritesNothing:
    def test_reading_the_guide_leaves_nodes_documents_and_search_unchanged(self, store):
        ingest(store, pack_nodes())
        write(store, guide.example("record"))
        put = VincApp.write_doc_put(app_for(store), {"owner": OWNER, "id": "notes.backup", "title": "Backup notes",
                                                     "text": "# Backup\n\nThe nightly backup runs at night.\n"})
        assert put[0] == 200
        before = (counts(store), searched(store), situation(store))
        for lang in (*LANGS, "en"):
            assert "## Guide" in read(store, lang) or "## 안내서" in read(store, lang)
        after = (counts(store), searched(store), situation(store))
        assert before == after
        assert before[0]["Concept"] and before[0]["Record"] and before[0]["_DocMeta"] == 1

    def test_no_marker_is_stored_when_the_stage_ends(self, store):
        write(store, guide.example("record"))
        before = counts(store)
        read(store)
        write(store, guide.example("decision"))
        read(store)
        read(store)
        assert counts(store)["Decision"] == 1 and counts(store)["_DocMeta"] == before["_DocMeta"] == 0


class TestTheTextAgreesWithTheCode:
    def named(self):
        return {lang: "\n".join([*(guide.SECTIONS[lang][key] for key in guide.ORDER),
                                 guide.block(lang, decisions=1)]) for lang in LANGS}

    def test_every_tool_a_sentence_names_exists(self):
        for lang, text in self.named().items():
            found = set(graphmd.TOOL_RE.findall(text))
            assert {"vinc_search", "vinc_ingest", "vinc_brief", "vinc_doc_put", "vinc_domains", "vinc_node",
                    "vinc_role"} <= found, lang
            assert found <= TOOL_NAMES, (lang, found - TOOL_NAMES)

    def test_every_key_a_sentence_names_is_a_key_the_code_knows(self):
        brief = next(t for t in TOOLS if t["name"] == "vinc_brief")["inputSchema"]["properties"]
        fragment_node = _FRAGMENT_SCHEMA["properties"]["nodes"]["items"]["properties"]
        code = {
            "statement": "statement" in space_shape.ALIASES,
            "why": "why" in space_shape.ALIASES,
            "decided_by": "decided_by" in space_policy.missing_person_source({})[0],
            "source": "source" in space_policy.missing_person_source({})[1],
            "valid_from": node_schema.INTERVAL_FIELDS["decision"][0] == "props.valid_from",
            "valid_until": node_schema.INTERVAL_FIELDS["decision"][1] == "props.valid_until",
            "about": "about" in graphmd.WIRE_EDGES,
            "relates_to": "relates_to" in graphmd.WIRE_EDGES,
            "historical": "historical" in brief,
            "props_patch": "props_patch" in fragment_node,
            "warnings": any("warnings" in line for line in graphmd.schema_section("writing", "en")),
            "partial": any("partial" in line for line in graphmd.schema_section("writing", "en")),
        }
        for lang, text in self.named().items():
            for key, known in code.items():
                assert key in text, (lang, key)
                assert known, key

    def test_the_decision_keys_are_the_keys_of_the_example_and_of_nothing_else(self):
        node = guide.example("decision")["nodes"][1]
        assert set(node["props"]) == set(guide.DECISION_KEYS)
        for lang in LANGS:
            assert ", ".join(guide.DECISION_KEYS) in guide.SECTIONS[lang]["decision"]
            assert ", ".join(guide.DECISION_KEYS) in guide.block(lang, decisions=1)
        assert set(guide.DECISION_KEYS) - set(space_shape.ALIASES) == {"decided_by", "source", "valid_from"}


class TestTheTieRule:
    def test_the_start_line_says_a_first_note_is_a_record_in_both_languages(self):
        for lang in LANGS:
            assert "Record" in guide.SECTIONS[lang]["start"], lang

    def test_the_decision_line_ties_a_new_concept_or_decision_to_a_node_that_exists_from_the_record(self):
        for lang in LANGS:
            line = guide.SECTIONS[lang]["decision"]
            for word in ("Concept", "Decision", "Record", "relates_to", "about"):
                assert word in line, (lang, word)

    def test_the_start_brief_of_the_decide_stage_says_the_same(self):
        text = guide.START["decide"]
        for word in ("Concept", "Decision", "Record", "relates_to", "about"):
            assert word in text, word
        assert "Record" in guide.START["first"]

    def test_the_text_uses_no_example_of_the_first_session_eval(self):
        blocks = [guide.block(lang, decisions=n) for lang in LANGS for n in (0, 1)]
        texts = [*blocks, *guide.START.values(), *(v for lang in LANGS for v in guide.SECTIONS[lang].values())]
        for text in texts:
            assert not any(word in text.lower() for word in ("tomato", "balcony", "raised bed", "garden"))

    def test_the_version_moved_with_the_text_and_the_pointer_names_it(self):
        assert guide.GUIDE_VERSION >= 2
        for lang in LANGS:
            assert f"v{guide.GUIDE_VERSION}" in guide.block(lang, decisions=1)


class TestTheExamples:
    def test_the_decision_example_follows_the_rules_that_judge_a_first_decision(self):
        node = guide.example("decision")["nodes"][1]
        assert space_shape.node_hits(node, "decision", created=True, deciders=("owner",)) == []
        assert space_policy.missing_person_source(node["props"]) == []
        edge = guide.example("decision")["edges"][0]
        assert (edge["from"], edge["type"]) == (node["id"], "about") and edge["to"].startswith("concept:")

    def test_the_keys_agents_wrote_instead_are_what_the_rules_flag(self):
        node = guide.example("decision")["nodes"][1]
        node["props"]["rationale"], node["props"]["decision"] = node["props"].pop("why"), node["props"].pop("statement")
        lines = " ".join(h.line for h in space_shape.node_hits(node, "decision", created=True))
        assert "[S2]" in lines and "[S4]" in lines

    def test_the_record_then_the_decision_write_clean_in_an_empty_space(self, store):
        first = write(store, guide.example("record"))
        assert first["warnings"] == [] and not first.get("partial")
        second = write(store, guide.example("decision"))
        assert second["warnings"] == [] and not second.get("partial")
        assert [n["id"] for n in second["stored"]] == [n["id"] for n in guide.example("decision")["nodes"]]

    def test_the_decision_alone_writes_clean_and_is_tied_to_its_subject(self, store):
        res = write(store, guide.example("decision"))
        assert res["warnings"] == [] and not res.get("partial")
        edges = store.run("MATCH (d:Decision)-[r:ABOUT]->(c:Concept) RETURN count(r) AS n")
        assert edges[0]["n"] == 1

    def test_the_record_is_tied_to_a_concept(self, store):
        write(store, guide.example("record"))
        assert store.run("MATCH (r:Record)-[e]->(c:Concept) RETURN count(e) AS n")[0]["n"] == 1

    def test_a_decision_written_the_way_the_baseline_agents_wrote_it_is_warned(self, store):
        write(store, guide.example("record"))
        payload = guide.example("decision")
        props = payload["nodes"][1]["props"]
        props["rationale"], props["decision"] = props.pop("why"), props.pop("statement")
        res = write(store, payload)
        assert any(w.startswith("[S2]") for w in res["warnings"]) and any(w.startswith("[S4]") for w in res["warnings"])

    def test_the_examples_are_constants_and_example_returns_a_copy(self):
        copy = guide.example("record")
        copy["nodes"].clear()
        assert guide.FIRST_RECORD["nodes"] and json.dumps(guide.FIRST_DECISION)
        assert re.search(r"\d{4}-\d\d", guide.FIRST_DECISION["nodes"][1]["id"]) is None
