from __future__ import annotations

import contextlib
import json

import pytest

from api import docsync, graph_edit, revstamp, sync
from api import fragment as frag
from store import pkns
from store.backend import open_store
from store.config import load_config
from store.embedded_backend import import_driver
from vinc_mcp import syncclient

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="embedded driver unavailable")

OWNER = "user:horizon-dev"
T0 = 1_800_000_000_000
DAY = 24 * 60 * 60 * 1000


class _Clocks:

    def __init__(self):
        self.hub = T0

    def __call__(self) -> int:
        return self.hub

    @contextlib.contextmanager
    def at_hub(self):
        yield


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    clocks = _Clocks()
    monkeypatch.setattr(revstamp, "_wall_ms", clocks)
    opened = []

    def make(name):
        cfg = load_config({"data_dir": str(tmp_path / name), "buffer_pool_mb": 64})
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        opened.append(st)
        return st

    hub, dev1, dev2 = make("hub"), make("dev1"), make("dev2")

    def post(base, path, token, payload, *, timeout):
        body = json.loads(json.dumps(payload))
        with clocks.at_hub():
            if path == "/sync/push":
                out = sync.apply_upload(owner=OWNER, bundle=body["bundle"], store=hub)
            elif path == "/sync/pull":
                out = revstamp.with_clock(sync.export_delta(
                    owner=OWNER, since=int(body["since"]), domains=["horizon"], store=hub))
            elif path == "/sync/docs-push":
                out = docsync.import_upload(hub, owner=OWNER, payload=body["payload"])
            elif path == "/sync/docs-pull":
                out = revstamp.with_clock(docsync.export_docs(
                    hub, owner=OWNER, since=int(body["since"])))
            else:
                raise AssertionError(path)
        return json.loads(json.dumps(out, default=str))

    monkeypatch.setattr(syncclient, "_post", post)
    for st in (dev1, dev2):
        sync.set_selected_domains(st, ["horizon"])
    try:
        yield hub, dev1, dev2, clocks, sync.RemoteHTTP("vinc_sk_test", "http://hub.test")
    finally:
        for st in opened:
            st.close()


def _write(store, nid: str, title: str):
    res = frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": nid, "type": "concept", "title": title, "domain": "horizon"}], "edges": []}, store=store)
    assert res["executed"], res


def _row(store, nid: str):
    rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o "
                     "RETURN c.title AS title, c.updated_at AS ua",
                     {"id": pkns.key(OWNER, nid), "o": OWNER})
    return rows[0] if rows else None


def test_stale_device_behind_tombstone_gc_resyncs_without_reviving_or_losing_local_edits(world):
    hub, dev1, dev2, clocks, remote = world
    _write(dev1, "concept:gone", "initial")
    _write(dev1, "concept:keep", "keep-v1")
    sync.run(dev1, None, owner=OWNER, remote=remote)
    sync.run(dev2, None, owner=OWNER, remote=remote)
    assert _row(dev2, "concept:gone") is not None
    assert sync.get_cursor(dev2, "pull") > 0

    clocks.hub += 1 * DAY
    _write(dev2, "concept:gone", "stale-offline-edit")
    _write(dev2, "concept:keep", "keep-local-edit")
    _write(dev2, "concept:local-new", "created-offline")

    clocks.hub += 1 * DAY
    res = graph_edit.delete_node("concept:gone", owner=OWNER, store=dev1)
    assert res["executed"], res
    sync.run(dev1, None, owner=OWNER, remote=remote)
    assert _row(hub, "concept:gone") is None
    assert sync.get_tombstone(hub, "concept:gone", OWNER) is not None

    clocks.hub += 91 * DAY
    removed = sync.gc_tombstones(hub, keep_days=90, now_ms=clocks.hub)
    assert removed >= 1
    assert sync.get_tombstone(hub, "concept:gone", OWNER) is None
    assert sync.get_tombstone_horizon(hub) > 0

    out = sync.run(dev2, None, owner=OWNER, remote=remote)
    assert out["pull"].get("full_resync") is True

    assert _row(hub, "concept:gone") is None
    assert _row(dev2, "concept:gone") is None
    assert _row(hub, "concept:local-new")["title"] == "created-offline"
    assert _row(dev2, "concept:local-new")["title"] == "created-offline"
    assert _row(hub, "concept:keep")["title"] == "keep-local-edit"
    assert _row(dev2, "concept:keep")["title"] == "keep-local-edit"


def test_direct_stale_push_forces_full_resync_before_applying(world):
    hub, dev1, dev2, clocks, remote = world
    _write(dev1, "concept:gone", "initial")
    sync.run(dev1, None, owner=OWNER, remote=remote)
    sync.run(dev2, None, owner=OWNER, remote=remote)

    clocks.hub += 1 * DAY
    _write(dev2, "concept:gone", "stale-offline-edit")
    _write(dev2, "concept:local-only", "must-survive")

    clocks.hub += 1 * DAY
    assert graph_edit.delete_node("concept:gone", owner=OWNER, store=dev1)["executed"]
    sync.run(dev1, None, owner=OWNER, remote=remote)

    clocks.hub += 91 * DAY
    assert sync.gc_tombstones(hub, keep_days=90, now_ms=clocks.hub) >= 1

    res = sync.push_local(dev2, None, owner=OWNER, remote=remote)
    assert res["executed"] is True
    assert _row(hub, "concept:gone") is None
    assert _row(dev2, "concept:gone") is None
    assert _row(hub, "concept:local-only")["title"] == "must-survive"
