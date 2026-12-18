from __future__ import annotations

import pytest

from api import graphmd, situation, space_templates
from api.server import VincApp
from tests.core.test_first_contact_store import app_for as read_app
from tests.core.test_space_shape_write import app_for, env, open_at, store  # noqa: F401
from tests.core.test_type_contract import OWNER, policy, ratify, ratify_route, rconcept, tconcept, write
from tests.core.test_type_contract import about, decision, RATIFY

LANGS = ("en", "ko")
HEAD = {"en": "## Types of this space", "ko": "## 이 공간의 타입"}
NONE = {"en": "none yet", "ko": "아직 없음"}


def section(text, lang):
    lines = text.splitlines()
    at = lines.index(HEAD[lang])
    end = next(i for i in range(at + 1, len(lines)) if not lines[i].strip())
    return lines[at + 1:end]


def serve(st, lang="en"):
    code, out = VincApp.read_conventions(read_app(st), {"owner": OWNER, "lang": lang})
    assert code == 200 and out["executed"] is True, out
    return out["text"]


@pytest.mark.parametrize("lang", LANGS)
def test_a_space_with_no_ratified_type_says_none_ratified_yet(store, lang):
    write(store, [policy(), tconcept("draft", starter=True), tconcept("seed", starter=True)])
    assert section(serve(store, lang), lang) == [NONE[lang]]


@pytest.mark.parametrize("lang", LANGS)
def test_only_ratified_types_are_listed(store, lang):
    ratify(store, "person")
    write(store, [rconcept("works-for"), tconcept("draft", starter=True), tconcept("seed", starter=True)])
    assert "partial" not in ratify_route(store, "works-for", kind="relation")
    mark = " (relation)" if lang == "en" else " (관계)"
    assert section(serve(store, lang), lang) == ["- person", "- works-for" + mark]


def test_whoami_counts_ratified_and_proposed_types(store):
    ratify(store, "person")
    write(store, [tconcept("draft", starter=True), tconcept("seed", starter=True)])
    assert situation.situation(owner=OWNER, store=store)["types"] == {"active": 1, "new": 2, "ratified": 1, "proposed": 2}


def test_whoami_passes_the_type_counts_through():
    from vinc_mcp import tool_handlers
    assert "types" in tool_handlers._SITUATION_KEYS


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("n", [0, 1, 39, 40, 41, 500])
def test_the_list_stays_within_40_lines_and_its_byte_budget(lang, n):
    types = [("t" * 80 + str(i), "relation") for i in range(n)]
    out = graphmd.types_lines(types, lang)
    assert 1 <= len(out) <= graphmd.TYPE_LINES
    assert len("\n".join(out).encode()) <= graphmd.TYPE_BYTES
    if n > len(out):
        assert out[-1] == "- " + graphmd._MORE[lang].format(n=n - len(out) + 1)


@pytest.mark.parametrize("lang", LANGS)
def test_short_names_hit_the_40_line_cap(lang):
    out = graphmd.types_lines([(f"t{i}", "type") for i in range(100)], lang)
    assert len(out) == graphmd.TYPE_LINES and out[-1] == "- " + graphmd._MORE[lang].format(n=61)


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("tid", sorted(space_templates.TEMPLATES))
def test_the_worst_case_fits_the_served_cap_for_every_template(store, monkeypatch, lang, tid):
    monkeypatch.setenv(space_templates.DRAFT_ENV, "1")
    worst = [("t" * 80 + str(i), "relation") for i in range(500)]
    monkeypatch.setattr(graphmd, "ratified_types", lambda st, owner: worst)
    if tid != space_templates.GENERAL:
        code, res = VincApp.write_template_apply(read_app(store), {"owner": OWNER, "template": tid, "lang": lang})
        assert code == 200 and res["executed"] is True, res
    text = serve(store, lang)
    if tid != space_templates.GENERAL:
        assert space_templates.job_block(tid, lang) in text
    listed = section(text, lang)
    assert len(listed) <= graphmd.TYPE_LINES and listed[-1].startswith("- ")
    print("SIZE", tid, lang, len(text.encode()), len(listed))
    assert len(text.encode()) <= space_templates.SERVED_BYTES


@pytest.mark.parametrize("lang", LANGS)
def test_a_few_short_types_all_show_in_the_largest_template(store, monkeypatch, lang):
    monkeypatch.setenv(space_templates.DRAFT_ENV, "1")
    few = [(f"type{i}", "type") for i in range(5)]
    monkeypatch.setattr(graphmd, "ratified_types", lambda st, owner: few)
    code, res = VincApp.write_template_apply(read_app(store), {"owner": OWNER, "template": "marketing", "lang": lang})
    assert code == 200, res
    text = serve(store, lang)
    assert section(text, lang) == [f"- type{i}" for i in range(5)]
    assert len(text.encode()) <= space_templates.SERVED_BYTES


@pytest.mark.parametrize("lang", LANGS)
def test_the_first_use_rule_is_in_the_schema_fixed_part(lang):
    text = "\n".join(graphmd.schema_section("nodes", lang))
    assert "concept:type.*" in text and "Record" in text and "(S13)" not in text


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("tid", sorted(space_templates.TEMPLATES))
def test_the_worst_case_team_space_fits_the_served_cap(monkeypatch, tmp_path, lang, tid):
    from tests.core import test_team_graph_md as team
    worst = [("t" * 80 + str(i), "relation") for i in range(500)]
    monkeypatch.setattr(graphmd, "ratified_types", lambda st, owner: worst)
    gen = team.app.__wrapped__(tmp_path, monkeypatch)
    app = next(gen)
    try:
        team.apply(app, team.TEAM, tid, lang)
        text = team.served(app, team.TEAM, lang)
        listed = section(text, lang)
        print("TEAM", tid, lang, len(text.encode()), len(listed))
        assert len(listed) <= graphmd.TYPE_LINES
        assert len(text.encode()) <= space_templates.SERVED_BYTES
    finally:
        gen.close()
