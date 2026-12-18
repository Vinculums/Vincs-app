from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from api import graphmd, space_shape
from api.server import VincApp
from tests.core.test_first_contact_store import OWNER, app_for, ingest, store  # noqa: F401
from vinc_mcp.tools import TOOLS

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "graphmd_default_before_the_rewrite.json"
LANGS = ("en", "ko")
PROSE_LINES = 50
BODY_BUDGET = {"en": 11_400, "ko": 12_200}
GUIDE_CEILING = {"en": 600, "ko": 800}
BUNDLE_CAP = 13_000
TOOL_NAMES = {t["name"] for t in TOOLS}
DAY = "2026-11-27"


def default(lang):
    return graphmd.build(None, lang=lang, day=DAY)["text"]


def without_guide(text):
    for head in ("## Guide", "## 안내서"):
        at = text.find("\n\n" + head + "\n")
        if at >= 0:
            text = text[:at] + text[text.find("\n\n## ", at + 2):]
    return text


def served(st, lang):
    code, out = VincApp.read_conventions(app_for(st), {"owner": OWNER, "lang": lang})
    assert code == 200 and out["executed"] is True and out["source"] == "default", out
    return out["text"]


def section(text, key, lang):
    lines = text.split("\n")
    start = next(i for i, ln in enumerate(lines) if graphmd._is_heading(ln, key))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start + 1:end]).strip()


def stored_copies():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("lang", LANGS)
def test_the_prose_is_at_most_50_lines(lang):
    n = graphmd.prose_line_count(default(lang))
    assert n <= PROSE_LINES, n
    assert n == len(graphmd.prose_lines(default(lang)))


@pytest.mark.parametrize("lang", LANGS)
def test_the_served_body_of_an_empty_space_fits_the_budget_and_leaves_room_for_the_guide(store, lang):
    text = served(store, lang)
    assert text == default(lang).replace(f"built {DAY}", f"built {text.split('built ')[1][:10]}")
    body = len(without_guide(text).encode())
    assert body <= BODY_BUDGET[lang], body
    assert body + GUIDE_CEILING[lang] <= BUNDLE_CAP


@pytest.mark.parametrize("lang", LANGS)
def test_the_prose_sections_follow_the_design_table(lang):
    text = default(lang)
    tagged = [m.group(1).strip() for ln in text.split("\n") if (m := graphmd.HEADING_RE.match(ln))
              and re.search(r"\[(this graph decides|varies by topic|이 그래프가 정함|주제마다 다름)\]\s*$", ln)]
    wanted = [graphmd._title(k, lang) for k in ("what", "who", "read", "ids", "size", "validity", "topics", "donot")]
    assert tagged == wanted


@pytest.mark.parametrize("lang", LANGS)
def test_the_check_is_clean_there_is_no_em_dash_and_every_tool_exists(lang):
    text = default(lang)
    res = graphmd.check(text)
    assert (res["blocks"], res["fixes"], res["exit_code"]) == (0, 0, 0), res["findings"]
    assert "—" not in text
    assert set(graphmd.TOOL_RE.findall(text)) <= TOOL_NAMES


@pytest.mark.parametrize("lang", LANGS)
def test_a_stored_copy_keeps_its_prose_byte_for_byte(lang):
    old = stored_copies()[lang]
    assert "주장의 출처" in old or "Claim provenance" in old
    rebuilt = graphmd.build(None, existing=old, day="2026-12-01", restamp=False)
    assert rebuilt["executed"] and rebuilt["replaced"] and rebuilt["lang"] == lang
    assert "\n".join(graphmd.prose_lines(rebuilt["text"])) == "\n".join(graphmd.prose_lines(old))
    assert graphmd.check(old)["blocks"] == 0


@pytest.mark.parametrize("lang", LANGS)
def test_a_stored_copy_is_served_with_its_own_prose_through_the_read_path(store, lang):
    old = stored_copies()[lang]
    status, _ = VincApp.write_doc_put(app_for(store), {"owner": OWNER, "text": old, "title": "GRAPH.md",
                                                       "id": graphmd.conventions_doc_id(OWNER),
                                                       "origin": graphmd.CONVENTIONS_ORIGIN})
    assert status == 200
    code, out = VincApp.read_conventions(app_for(store), {"owner": OWNER})
    assert code == 200 and out["source"] == "doc" and out["generated_recomputed"] is True
    assert "\n".join(graphmd.prose_lines(out["text"])) == "\n".join(graphmd.prose_lines(old))


def test_the_old_provenance_section_is_not_in_the_default_but_a_copy_that_has_it_still_passes():
    for lang in LANGS:
        text = default(lang)
        assert not any(graphmd._is_heading(ln, "provenance") for ln in text.split("\n"))
        for word in ("reviewed_at", "reconciliation_note", "Claim provenance", "주장의 출처"):
            assert word not in text, (lang, word)
        for word in ("Vinc-Node", "decisis"):
            assert word not in text, (lang, word)
        assert "provenance" in graphmd.OPTIONAL_SECTIONS
        old = stored_copies()[lang]
        assert any(graphmd._is_heading(ln, "provenance") for ln in old.split("\n"))
        assert graphmd.check(old)["exit_code"] == 0


def test_the_new_sections_are_optional_so_older_files_do_not_block():
    for key in ("who", "ids"):
        assert key in graphmd.OPTIONAL_SECTIONS
    keys = [k for k, _ in graphmd.SECTIONS]
    assert keys.index("what") < keys.index("who") < keys.index("read") < keys.index("ids") < keys.index("nodes")
    for lang in LANGS:
        old = stored_copies()[lang]
        assert not any(graphmd._is_heading(ln, "who") or graphmd._is_heading(ln, "ids") for ln in old.split("\n"))


@pytest.mark.parametrize("lang", LANGS)
def test_the_text_fixes_no_single_writer_and_names_the_recording_procedure(lang):
    prose = "\n".join(graphmd.prose_lines(default(lang)))
    who = section(default(lang), "who", lang)
    assert "record-in-the-graph" in who
    assert "Curator" not in prose and "decisions_need_person_source" not in prose
    for word in ("only", "오직", "만 씁니다"):
        assert word not in who
    assert "props.source" in who and "props.decided_by" in who and "Record" in who


NATURAL_RECORD = {"nodes": [{"id": "record:balcony-tomato-note-2026-11-27", "type": "record",
                             "title": "Tomatoes need six hours of sun", "props": {"note": "read in a book"}}]}
NATURAL_DECISION = {"nodes": [{"id": "decision:use-raised-bed-2026-11-27", "type": "decision", "title": "Use a raised bed",
                               "props": {"rationale": "Drainage is better."}}]}


def write(st, payload):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, **payload})
    assert status == 200 and res["executed"] is True, res
    return res


def test_the_natural_first_writes_still_draw_s8_and_s2(store):
    record = write(store, NATURAL_RECORD)
    assert any(w.startswith("[S8]") for w in record["warnings"]), record["warnings"]
    decision = write(store, NATURAL_DECISION)
    tags = {w[:4] for w in decision["warnings"]}
    assert {"[S8]", "[S2]"} <= tags, decision["warnings"]


@pytest.mark.parametrize("lang", LANGS)
def test_the_ids_section_answers_both_warnings(lang):
    ids = section(default(lang), "ids", lang)
    date_word = "date" if lang == "en" else "날짜"
    assert date_word in ids and "(S8)" in ids
    assert "props.why" in ids and "props.statement" in ids and "S2" in ids and "S4" in ids
    assert "decision:" in ids and "rationale" in ids
    assert "80" in ids and "<" in ids


def test_a_decision_written_the_way_the_ids_section_says_has_no_s2_s4_or_s8_hit():
    node = {"id": "decision:drop-the-cache", "props": {"statement": "Drop the cache.", "why": "It served stale reads.",
                                                       "decided_by": "owner", "source": "owner, said so in chat",
                                                       "valid_from": "2026-11-27"}}
    assert space_shape.node_hits(node, "decision", created=True, deciders=("owner",)) == []
    assert space_shape.id_problems("concept:optimistic-locking") == []


def test_the_spec_version_stays_at_1_and_the_header_says_so():
    assert graphmd.SPEC_VERSION == 1
    for lang in LANGS:
        assert "vinc-graph-md: 1 " in default(lang).split("\n")[1]


def test_the_two_languages_stay_line_for_line_parallel():
    assert len(default("en").split("\n")) == len(default("ko").split("\n"))


def test_a_space_that_holds_a_node_reads_the_same_default_prose(store):
    ingest(store, [{"id": "concept:one", "type": "concept", "title": "One"}])
    for lang in LANGS:
        assert graphmd.prose_lines(served(store, lang))[2:] == graphmd.prose_lines(default(lang))[2:]


@pytest.mark.parametrize("lang", LANGS)
def test_a_stored_copy_with_the_old_vocabulary_heading_passes_and_rebuilds_to_the_new_heading(lang):
    old_head, new_head = {"en": ("## Ratified vocabulary", "## Types in use"),
                          "ko": ("## 재가된 어휘", "## 사용 중인 타입")}[lang]
    old = stored_copies()[lang]
    assert old_head in old
    res = graphmd.check(old)
    assert res["blocks"] == 0 and not [f for f in res["findings"] if f["rule"] == "section-order"], res["findings"]
    rebuilt = graphmd.build(None, existing=old, day="2026-12-07")["text"]
    assert new_head in rebuilt and old_head not in rebuilt
    assert graphmd.check(rebuilt)["blocks"] == 0
    assert any(graphmd._is_heading(ln, "vocab") for ln in old.split("\n"))
    assert graphmd._section_key(old_head[3:]) == "vocab"


@pytest.mark.parametrize("lang", LANGS)
def test_a_new_file_names_the_vocabulary_section_types_in_use(lang):
    text = default(lang)
    assert {"en": "\n## Types in use\n", "ko": "\n## 사용 중인 타입\n"}[lang] in text
    assert "## Ratified vocabulary" not in text and "## 재가된 어휘" not in text
