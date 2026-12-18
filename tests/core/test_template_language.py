from __future__ import annotations

import json

import pytest

from api import docstore, graphmd, routes, space_templates
from tests.core.test_job_templates import JOBS, OWNER, PACK, space  # noqa: F401

LANGS = ("en", "ko")


def served(app, lang):
    code, res = routes.dispatch(app, "GET", "/conventions", {"owner": OWNER, "lang": lang})
    assert code == 200 and res["executed"], res
    return res["text"]


def applied(app, tid, lang):
    body = {"owner": OWNER, "template": tid, **({"lang": lang} if lang else {})}
    code, res = routes.dispatch(app, "POST", "/template/apply", body)
    assert code == 200 and res["executed"] is True, res
    assert res["graph_md"] == "created", res
    return res


def check_limits(text, base, tid, lang):
    assert len(text.encode()) <= space_templates.SERVED_BYTES, len(text.encode())
    assert len(text.encode()) - base <= space_templates.TEMPLATE_BYTES, len(text.encode()) - base
    assert graphmd._lang_of(text) == lang
    assert graphmd.template_of(text) == tid
    assert space_templates.job_block(tid, lang) in text


@pytest.mark.parametrize("tid", JOBS)
@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("sent", ["same", "omitted"])
def test_the_served_language_stays_after_a_template_is_applied(space, tid, lang, sent):
    app, _ = space
    before = served(app, lang)
    assert graphmd._lang_of(before) == lang
    applied(app, tid, lang if sent == "same" else None)
    check_limits(served(app, lang), len(before.encode()), tid, lang)


@pytest.mark.parametrize("tid", JOBS)
def test_a_person_edited_copy_keeps_its_own_language(space, tid):
    app, _ = space
    applied(app, tid, "en")
    doc_id = docstore.resolve_conventions_doc_id(app.store, OWNER)
    got = docstore.get_doc(app.store, doc_id, owner=OWNER)
    mine = got["text"].rstrip() + "\n\nA line a person wrote.\n"
    code, res = routes.dispatch(app, "POST", "/doc/put", {"owner": OWNER, "id": doc_id, "text": mine,
                                                         "title": "GRAPH.md"})
    assert code == 200 and res.get("executed"), res
    text = served(app, "ko")
    assert graphmd._lang_of(text) == "en" and "A line a person wrote." in text


TEAM = "team:0000-template-language"
PERSON = "user:template-language"
OWNERS = (OWNER, TEAM, PERSON)


@pytest.fixture
def spaces(space):
    app, _ = space
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    for owner in (TEAM, PERSON):
        code, res = routes.dispatch(app, "POST", "/ingest/pack", {"owner": owner, "pack": pack})
        assert code == 200 and res["executed"] and not res.get("partial"), res
    graphmd._REBUILT.clear()
    yield app
    graphmd._REBUILT.clear()


def read(app, owner, lang=None):
    code, res = routes.dispatch(app, "GET", "/conventions", {"owner": owner, **({"lang": lang} if lang else {})})
    assert code == 200 and res["executed"], res
    return res["text"]


def apply_to(app, owner, tid, lang=None):
    body = {"owner": owner, "template": tid, **({"lang": lang} if lang else {})}
    code, res = routes.dispatch(app, "POST", "/template/apply", body)
    assert code == 200 and res["executed"] is True, res
    return res


@pytest.mark.parametrize("owner", OWNERS)
@pytest.mark.parametrize("lang", LANGS)
def test_an_apply_without_lang_keeps_the_stored_language(spaces, owner, lang):
    app = spaces
    code, res = routes.dispatch(app, "POST", "/conventions/build", {"owner": owner, "lang": lang})
    assert code == 200 and res["executed"], res
    res = apply_to(app, owner, JOBS[0])
    assert res["lang"] == lang and res["graph_md"] == "exists", res
    assert graphmd._lang_of(read(app, owner)) == lang


@pytest.mark.parametrize("owner", OWNERS)
def test_an_apply_without_lang_on_a_bare_space_stores_english(spaces, owner):
    app = spaces
    res = apply_to(app, owner, JOBS[0])
    assert res["lang"] == "en" and res["graph_md"] == "created", res
    assert graphmd._lang_of(read(app, owner)) == "en"


@pytest.mark.parametrize("owner", OWNERS)
@pytest.mark.parametrize("lang", LANGS)
def test_the_served_rebuild_is_cached_and_follows_the_graph(spaces, monkeypatch, owner, lang):
    app = spaces
    other = "ko" if lang == "en" else "en"
    apply_to(app, owner, JOBS[0], lang)
    calls = []
    real = graphmd._rebuilt
    monkeypatch.setattr(graphmd, "_rebuilt", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = read(app, owner, other)
    assert graphmd._lang_of(first) == other and graphmd.template_of(first) == JOBS[0]
    assert read(app, owner, other) == first
    assert len(calls) == 1
    code, res = routes.dispatch(app, "POST", "/ingest", {"owner": owner, "nodes": [
        {"id": "concept:cached-rebuild", "type": "concept", "title": "Cached rebuild",
         "domain": "cachedrebuild/fresh"}]})
    assert code == 200 and res.get("executed"), res
    warm = read(app, owner, other)
    assert "cachedrebuild/fresh" in warm and len(calls) == 1
    graphmd._REBUILT.clear()
    assert read(app, owner, other) == warm and len(calls) == 2
