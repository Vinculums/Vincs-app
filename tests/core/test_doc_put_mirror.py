from __future__ import annotations

import os

import pytest

from api import docstore
from api.server import VincApp
from store import pkns
from store.backend import open_store
from store.config import load_config

OWNER = "user:mirror-test"


@pytest.fixture(scope="module", params=["0", "1"])
def store(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND")
    before = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded")
    st = open_store(load_config({"data_dir": str(tmp_path_factory.mktemp("mirror") / "db"),
                                 "embedding_dim": 4}))
    assert st is not None
    st.provision(dim=4)
    try:
        yield st
    finally:
        st.close()
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def mirror_row(st, doc_id):
    rows = st.run("MATCH (n:Concept) WHERE n.concept_id = $id "
                  "RETURN n.title AS title, n.domain AS domain",
                  {"id": pkns.key(OWNER, f"concept:doc.{doc_id}")}) or []
    return rows[0] if rows else None


def app_for(st):
    class Jobs:
        def run_sync(self, name, fn):
            return fn()
    app = object.__new__(VincApp)
    app.store, app.jobs = st, Jobs()
    return app


def test_a_document_written_from_the_app_without_a_topic_gets_its_graph_node(store):
    status, res = VincApp.write_doc_put(app_for(store), {
        "owner": OWNER, "id": "app-plain", "title": "Plain note", "text": "# Plain note\n\nBody.\n"})
    assert status == 200 and res["executed"] is True
    row = mirror_row(store, "app-plain")
    assert row is not None
    assert row["title"] == "Plain note"
    assert (row["domain"] or "") == ""


def test_an_unchanged_resave_gives_an_older_document_its_graph_node(store):
    docstore.put_doc(store, owner=OWNER, text="# Old\n\nBody.\n", doc_id="old-plain", title="Old")
    assert mirror_row(store, "old-plain") is None
    res = docstore.put_doc(store, owner=OWNER, text="# Old\n\nBody.\n", doc_id="old-plain",
                           title="Old", mirror=True)
    assert res["skipped"] is True
    assert mirror_row(store, "old-plain") is not None


def test_a_topic_still_sets_the_mirror_domain_and_a_later_topic_moves_it(store):
    docstore.put_doc(store, owner=OWNER, text="# Later\n\nBody.\n", doc_id="later", title="Later",
                     mirror=True)
    docstore.put_doc(store, owner=OWNER, text="# Later\n\nBody two.\n", doc_id="later",
                     title="Later", topic="notes", mirror=True)
    assert mirror_row(store, "later")["domain"] == "notes"


def test_an_existing_mirror_keeps_its_curated_title(store):
    docstore.put_doc(store, owner=OWNER, text="# Kept\n\nBody.\n", doc_id="kept", title="Kept",
                     topic="notes")
    store.run("MATCH (n:Concept) WHERE n.concept_id = $id SET n.title = 'Curated'",
              {"id": pkns.key(OWNER, "concept:doc.kept")})
    docstore.put_doc(store, owner=OWNER, text="# Kept\n\nBody again.\n", doc_id="kept",
                     title="Kept", mirror=True)
    assert mirror_row(store, "kept")["title"] == "Curated"


def test_sync_and_pack_writes_without_the_flag_stay_without_a_mirror(store):
    docstore.put_doc(store, owner=OWNER, text="# Synced\n\nBody.\n", doc_id="synced", title="S")
    assert mirror_row(store, "synced") is None


FM_DOMAIN = "---\nid: fm\ndomain: notes/fm\n---\n# FM\n\nz\n"


def test_the_app_route_applies_the_front_matter_domain_to_the_mirror(store):
    status, res = VincApp.write_doc_put(app_for(store), {
        "owner": OWNER, "id": "fm1", "title": "FM", "text": FM_DOMAIN})
    assert status == 200 and res["executed"] is True
    assert not [w for w in res["warnings"] if "does not exist" in w]
    assert res["topic_basis"] == "front_matter"
    assert mirror_row(store, "fm1")["domain"] == "notes/fm"


def test_the_app_route_is_quiet_without_front_matter_domain(store):
    status, res = VincApp.write_doc_put(app_for(store), {
        "owner": OWNER, "id": "fm2", "title": "Plain", "text": "# Plain\n\nz\n"})
    assert status == 200
    assert not [w for w in res["warnings"] if "does not exist" in w]
    assert mirror_row(store, "fm2") is not None


def test_a_whitespace_topic_counts_as_no_topic_and_still_gets_the_graph_node(store):
    status, res = VincApp.write_doc_put(app_for(store), {
        "owner": OWNER, "id": "ws", "title": "Spaces", "text": "# Spaces\n\nz\n", "topic": "   "})
    assert status == 200 and res["executed"] is True
    row = mirror_row(store, "ws")
    assert row is not None and (row["domain"] or "") == ""
