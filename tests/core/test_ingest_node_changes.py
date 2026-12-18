import pytest

from api.server import VincApp
from store import querybase
from store.backend import open_store
from store.config import load_config

OWNER = "user:node-changes"
DAY = "2026-03-04"


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setattr(querybase, "_today", lambda: DAY)
    st = open_store(load_config({"data_dir": str(tmp_path / "db"), "embedding_dim": 4}))
    st.provision(dim=4)
    try:
        yield st
    finally:
        st.close()


def _app(store):
    class Jobs:
        def run_sync(self, name, fn, **_kw):
            return fn()
    app = object.__new__(VincApp)
    app.store, app.jobs = store, Jobs()
    return app


def ingest(store, nodes):
    status, res = VincApp.write_ingest(_app(store), {"owner": OWNER, "nodes": list(nodes), "edges": []})
    assert status == 200
    assert res.get("executed") is True, res
    return res


def _decision(title, body="We ship it."):
    return {"id": "decision:ship-it", "type": "decision", "title": title, "domain": "vinc/design",
            "props": {"statement": body}}


def test_create_then_update_then_unchanged(store):
    first = ingest(store, [_decision("Ship it")])
    assert first["changes"] == [{"id": "decision:ship-it", "kind": "decision", "change": "created"}]

    second = ingest(store, [_decision("Ship it now")])
    assert second["changes"] == [{"id": "decision:ship-it", "kind": "decision", "change": "updated"}]

    third = ingest(store, [_decision("Ship it now")])
    assert third["changes"] == [{"id": "decision:ship-it", "kind": "decision", "change": "unchanged"}]


def test_existing_fields_are_kept(store):
    res = ingest(store, [_decision("Ship it")])
    assert res["merged"]["nodes"] == {"created": 1, "matched": 0}
    assert [n["id"] for n in res["stored"]] == ["decision:ship-it"]


def test_one_entry_per_written_node(store):
    res = ingest(store, [_decision("Ship it"),
                         {"id": "concept:shipping", "type": "concept", "title": "Shipping",
                          "domain": "vinc/design"}])
    assert sorted((c["id"], c["kind"], c["change"]) for c in res["changes"]) == [
        ("concept:shipping", "concept", "created"), ("decision:ship-it", "decision", "created")]
