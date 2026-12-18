from __future__ import annotations

import json
from pathlib import Path

import pytest

from api import docstore, graphmd, routes, space_policy, space_templates
from api.server import VincApp
from store.config import load_config

TEAM = "team:0000-single-writer"
PERSON = "user:single-writer"
ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "starter-packs" / "agents" / "default-agents.json"
LANGS = ("en", "ko")
ALL = list(space_templates.TEMPLATES)
CURATOR = {"en": "Every graph write goes through the Curator", "ko": "그래프 쓰기는 모두 Curator 를 거칩니다"}
RECORD = {"en": "record-in-the-graph, if it has one", "ko": "기록 절차 record-in-the-graph 가 있으면"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv(space_templates.DRAFT_ENV, raising=False)
    space_policy._CACHE.clear()
    app = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    try:
        for owner in (TEAM, PERSON):
            code, res = routes.dispatch(app, "POST", "/ingest/pack", {"owner": owner, "pack": pack})
            assert code == 200 and res["executed"] and not res.get("partial"), res
        yield app
    finally:
        app.close()


def apply(app, owner, template, lang):
    code, res = routes.dispatch(app, "POST", "/template/apply", {"owner": owner, "template": template, "lang": lang})
    assert code == 200 and res["executed"] is True, res
    return res


def stored(app, owner):
    doc_id = docstore.resolve_conventions_doc_id(app.store, owner)
    return docstore.doc_meta(app.store, doc_id), doc_id


def served(app, owner, lang):
    code, out = routes.dispatch(app, "GET", "/conventions", {"owner": owner, "lang": lang})
    assert code == 200 and out["executed"] is True, out
    return out["text"]


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("tid", ALL)
def test_a_team_space_stores_the_single_writer_paragraph_within_the_cap(app, tid, lang):
    assert stored(app, TEAM)[0] is None
    res = apply(app, TEAM, tid, lang)
    assert res["graph_md"] == "created"
    text = served(app, TEAM, lang)
    who = text.split("\n## ")[2]
    assert CURATOR[lang] in who and RECORD[lang] in who
    assert len(text.encode()) <= space_templates.SERVED_BYTES, len(text.encode())
    checked = graphmd.check(text, store=app.store, owner=TEAM)
    assert (checked["blocks"], checked["fixes"]) == (0, 0), checked["findings"]


def test_a_second_team_apply_keeps_the_stored_file(app):
    apply(app, TEAM, space_templates.GENERAL, "en")
    meta, doc_id = stored(app, TEAM)
    again = apply(app, TEAM, "software", "en")
    assert again["graph_md"] == "exists"
    assert {"id": doc_id, "kind": "document", "reason": "exists"} in again["skipped"]
    assert stored(app, TEAM)[0] == meta


@pytest.mark.parametrize("lang", LANGS)
def test_general_stores_nothing_in_a_personal_space(app, lang):
    res = apply(app, PERSON, space_templates.GENERAL, lang)
    assert res["graph_md"] == "none"
    assert stored(app, PERSON)[0] is None


@pytest.mark.parametrize("lang", LANGS)
def test_a_personal_job_space_keeps_the_record_paragraph_only(app, lang):
    apply(app, PERSON, "software", lang)
    text = served(app, PERSON, lang)
    assert RECORD[lang] in text and CURATOR[lang] not in text


def test_closing_the_app_generator_early_closes_the_store(tmp_path, monkeypatch):
    gen = app.__wrapped__(tmp_path, monkeypatch)
    opened = next(gen)
    assert opened.store is not None
    gen.close()
    assert opened.store is None
