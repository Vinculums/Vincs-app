from __future__ import annotations

import contextlib
import json

import pytest

from api import docstore as ds
from api import docsync, revstamp, sync
from api import fragment as frag
from api import query as q
from store import pkns
from store.backend import open_store
from store.config import load_config
from store.embedded_backend import import_driver
from vinc_mcp import syncclient

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="임베디드 드라이버(ladybug) 미설치")

A = "user:marker-dev"
B = "user:marker-other"
T0 = 1_800_000_000_000
SECOND = 1000
MINUTE = 60 * SECOND
HOUR = 60 * MINUTE
DAY = 24 * HOUR
SKEW = "clock_skew"


class _Clocks:

    def __init__(self):
        self.hub = T0
        self.offset = 0
        self.side = "device"
        self.sends_clock = True

    def __call__(self) -> int:
        return self.hub + (0 if self.side == "hub" else self.offset)

    @contextlib.contextmanager
    def at_hub(self):
        before, self.side = self.side, "hub"
        try:
            yield
        finally:
            self.side = before


def _markers(path: str, body: dict, out: dict) -> tuple[int, int]:
    if path == "/sync/push":
        bundle = body.get("bundle") or {}
        return len(bundle.get("tombstones") or []) + len(bundle.get("edge_tombstones") or []), 0
    if path == "/sync/pull":
        return 0, len(out.get("tombstones") or []) + len(out.get("edge_tombstones") or [])
    if path == "/sync/docs-push":
        return len((body.get("payload") or {}).get("tombstones") or []), 0
    return 0, len(out.get("tombstones") or [])


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    clocks = _Clocks()
    monkeypatch.setattr(revstamp, "_wall_ms", clocks)
    opened = []
    traffic: list[tuple[str, int, int]] = []

    def make(name):
        cfg = load_config({"data_dir": str(tmp_path / name), "buffer_pool_mb": 64})
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        opened.append(st)
        return st

    hub, dev, dev2 = make("hub"), make("device"), make("device2")

    def post(base, path, token, payload, *, timeout):
        body = json.loads(json.dumps(payload))
        with clocks.at_hub():
            if path == "/sync/push":
                out = sync.apply_upload(owner=A, bundle=body["bundle"], store=hub)
            elif path == "/sync/pull":
                out = revstamp.with_clock(sync.export_delta(
                    owner=A, since=int(body["since"]), domains=["marker"], store=hub))
            elif path == "/sync/docs-push":
                out = docsync.import_upload(hub, owner=A, payload=body["payload"])
            elif path == "/sync/docs-pull":
                out = revstamp.with_clock(docsync.export_docs(hub, owner=A, since=int(body["since"])))
            else:
                raise AssertionError(path)
        out = json.loads(json.dumps(out, default=str))
        if not clocks.sends_clock:
            out.pop("clock", None)
        traffic.append((path, *_markers(path, body, out)))
        return out

    monkeypatch.setattr(syncclient, "_post", post)
    for st in (dev, dev2):
        sync.set_selected_domains(st, ["marker"])
    try:
        yield hub, dev, dev2, clocks, sync.RemoteHTTP("vinc_sk_test", "http://hub.test"), traffic
    finally:
        for st in opened:
            st.close()


def _write(store, title, nid="concept:n", owner=A):
    res = frag.merge_fragment({"owner": owner, "nodes": [
        {"id": nid, "type": "concept", "title": title, "domain": "marker"}], "edges": []}, store=store)
    assert res["executed"], res


def _row(store, nid="concept:n", owner=A):
    rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o "
                     "RETURN c.title AS title, c.updated_at AS ua",
                     {"id": pkns.key(owner, nid), "o": owner})
    return rows[0] if rows else None


def _edges(store):
    rows = store.run("MATCH (a:Concept)-[r:RELATED_TO]-(b:Concept) WHERE a.concept_id = $s "
                     "AND b.concept_id = $d RETURN count(r) AS c",
                     {"s": pkns.key(A, "concept:s"), "d": pkns.key(A, "concept:d")})
    return int(rows[0]["c"]) if rows else 0


def _doc(store, did, owner=A):
    rows = store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id RETURN d.content_hash AS h",
                     {"id": pkns.key(owner, did)})
    return rows[0]["h"] if rows else None


def _put_doc(store, did, text):
    assert ds.put_doc(store, owner=A, text=text, doc_id=did, title="Note",
                      origin="marker-note").get("executed")


def _run(dev, remote, clocks, offset=None):
    before = clocks.offset
    if offset is not None:
        clocks.offset = offset
    try:
        out = sync.run(dev, None, owner=A, remote=remote)
    finally:
        clocks.offset = before
    assert out["executed"], out
    assert SKEW not in out["push"] and SKEW not in out["docs_push"], out
    return out


def _seed_hub(hub, clocks, did):
    with clocks.at_hub():
        res = frag.merge_fragment({"owner": A, "nodes": [
            {"id": nid, "type": "concept", "title": nid, "domain": "marker"}
            for nid in ("concept:n", "concept:s", "concept:d")],
            "edges": [{"from": "concept:s", "to": "concept:d", "type": "relates_to"}]}, store=hub)
        assert res["executed"], res
        _put_doc(hub, did, "a note on the hub")


@pytest.mark.parametrize("behind", [2 * HOUR, 26 * HOUR, 400 * DAY], ids=["2h", "26h", "400d"])
def test_a_slow_device_that_deletes_a_node_it_received_as_new_deletes_it_on_the_hub(world, behind):
    hub, dev, _dev2, clocks, remote, _traffic = world
    clocks.offset = -behind
    clocks.hub += SECOND
    with clocks.at_hub():
        _write(hub, "made on the hub", nid="concept:fresh")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    got = _row(dev, "concept:fresh")
    assert got is not None and got["title"] == "made on the hub"
    clock = revstamp._fmt(int(revstamp.meta_get(dev, "last_hlc", "0")))
    clocks.hub += SECOND
    assert q.delete_node("concept:fresh", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    out = _run(dev, remote, clocks)
    assert _row(hub, "concept:fresh") is None, out
    for _ in range(2):
        clocks.hub += SECOND
        _run(dev, remote, clocks)
    assert _row(hub, "concept:fresh") is None and _row(dev, "concept:fresh") is None
    assert clock >= got["ua"]


def test_a_node_a_fast_device_made_and_the_hub_then_deleted_is_deleted_on_the_device(world):
    hub, dev, _dev2, clocks, remote, _traffic = world
    clocks.offset = 4 * MINUTE
    _run(dev, remote, clocks)
    _write(dev, "made on a fast device", nid="concept:fresh")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    got = _row(hub, "concept:fresh")
    assert got is not None and got["title"] == "made on a fast device"
    clocks.hub += SECOND
    with clocks.at_hub():
        assert q.delete_node("concept:fresh", owner=A, store=hub).get("executed")
    clocks.hub += SECOND
    out = _run(dev, remote, clocks)
    assert _row(dev, "concept:fresh") is None, out
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    assert _row(hub, "concept:fresh") is None and _row(dev, "concept:fresh") is None


@pytest.mark.parametrize("sends_clock", [True, False], ids=["hub-sends-its-clock", "hub-sends-no-clock"])
def test_a_new_node_stamped_far_ahead_does_not_hold_the_device_clock(world, sends_clock):
    hub, dev, _dev2, clocks, remote, _traffic = world
    clocks.sends_clock = sends_clock
    _run(dev, remote, clocks)
    now = clocks.hub
    clocks.hub = revstamp._parse_ms("2999-01-01T00:00:00.000Z")
    with clocks.at_hub():
        _write(hub, "far", nid="concept:far")
    clocks.hub = now + SECOND
    first = sync.run(dev, None, owner=A, remote=remote)
    assert _row(dev, "concept:far")["title"] == "far"
    assert first["push"].get(SKEW, []) in ([], ["concept:far"]), first
    clocks.hub += SECOND
    _write(dev, "after the far node", nid="concept:after")
    assert _row(dev, "concept:after")["ua"] <= revstamp._fmt(clocks() + revstamp.MAX_SKEW_MS)
    clocks.hub += SECOND
    out = sync.run(dev, None, owner=A, remote=remote)
    assert out["push"].get(SKEW, []) in ([], ["concept:far"]), out
    assert _row(hub, "concept:after")["title"] == "after the far node"


def _per_sync(traffic, start):
    return sum(t[1] for t in traffic[start:]), sum(t[2] for t in traffic[start:])


@pytest.mark.parametrize("offset", [0, -2 * HOUR], ids=["in-step", "2h-slow"])
def test_deletion_markers_cross_once_and_then_stop(world, offset):
    hub, dev, _dev2, clocks, remote, traffic = world
    clocks.offset = offset
    did = ds.doc_id_for_origin(A, "marker-note")
    _seed_hub(hub, clocks, did)
    _run(dev, remote, clocks)
    assert _row(dev) is not None and _edges(dev) == 1 and _doc(dev, did) is not None
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    assert ds.delete_doc(dev, did, owner=A).get("executed")
    counts = []
    for _ in range(6):
        clocks.hub += SECOND
        start = len(traffic)
        _run(dev, remote, clocks)
        counts.append(_per_sync(traffic, start))
    assert _row(hub) is None and _edges(hub) == 0 and _doc(hub, did) is None
    assert _row(dev) is None and _edges(dev) == 0 and _doc(dev, did) is None
    assert counts == [(3, 0), (0, 3), (0, 0), (0, 0), (0, 0), (0, 0)], counts


def test_a_second_device_learns_each_deletion_and_echoes_it_once(world):
    hub, dev, dev2, clocks, remote, traffic = world
    did = ds.doc_id_for_origin(A, "marker-note")
    _seed_hub(hub, clocks, did)
    _run(dev, remote, clocks)
    _run(dev2, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    counts = []
    for _ in range(4):
        clocks.hub += SECOND
        start = len(traffic)
        _run(dev2, remote, clocks)
        counts.append(_per_sync(traffic, start))
        _run(dev, remote, clocks)
    assert _row(dev2) is None and _edges(dev2) == 0
    assert counts[0] == (2, 2) and counts[1:] == [(0, 0)] * 3, counts


def test_a_deletion_made_after_the_node_and_edge_are_made_again_still_crosses(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    did = ds.doc_id_for_origin(A, "marker-note")
    _seed_hub(hub, clocks, did)
    for st in (dev, dev2):
        _run(st, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    for st in (dev, dev2, dev):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_row(st) for st in (hub, dev, dev2)] == [None] * 3
    assert [_edges(st) for st in (hub, dev, dev2)] == [0, 0, 0]
    clocks.hub += SECOND
    _write(dev2, "made again")
    assert frag.merge_fragment({"owner": A, "nodes": [], "edges": [
        {"from": "concept:s", "to": "concept:d", "type": "relates_to"}]}, store=dev2)["executed"]
    for st in (dev2, dev, dev2, dev):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["made again"] * 3
    assert [_edges(st) for st in (hub, dev2)] == [1, 1]
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev2).get("executed")
    for st in (dev, dev2, dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_row(st) for st in (hub, dev, dev2)] == [None] * 3
    assert [_edges(st) for st in (hub, dev, dev2)] == [0, 0, 0]


def _gone_at(store, nid="concept:n"):
    got = sync.get_tombstone(store, nid, A)
    return got["deleted_at"] if got else None


@pytest.mark.parametrize("behind", [2 * HOUR, 26 * HOUR, 400 * DAY], ids=["2h", "26h", "400d"])
def test_a_slow_device_that_makes_a_node_again_after_its_deletion_reaches_the_hub(world, behind):
    hub, _dev, dev2, clocks, remote, traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    _run(dev2, remote, clocks, offset=-behind)
    clocks.hub += 10 * SECOND
    with clocks.at_hub():
        assert q.delete_node("concept:n", owner=A, store=hub).get("executed")
    gone_at = _gone_at(hub)
    clocks.hub += 10 * SECOND
    _run(dev2, remote, clocks, offset=-behind)
    assert _row(dev2) is None and _gone_at(dev2) == gone_at
    clocks.hub += SECOND
    start = len(traffic)
    _run(dev2, remote, clocks, offset=-behind)
    assert _per_sync(traffic, start) == (0, 0)
    clocks.hub += 10 * SECOND
    clocks.offset = -behind
    _write(dev2, "made again after the deletion")
    clocks.offset = 0
    assert _row(dev2)["ua"] > gone_at
    for _ in range(2):
        clocks.hub += SECOND
        _run(dev2, remote, clocks, offset=-behind)
    assert [(_row(st) or {}).get("title") for st in (hub, dev2)] == ["made again after the deletion"] * 2


def test_a_fast_devices_deletion_keeps_its_time_and_a_later_node_reaches_the_deleter(world):
    hub, dev, dev2, clocks, remote, traffic = world
    fast = 4 * MINUTE
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    _run(dev, remote, clocks, offset=fast)
    _run(dev2, remote, clocks)
    clocks.hub += 30 * SECOND
    clocks.offset = fast
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    clocks.offset = 0
    gone_at = _gone_at(dev)
    for st, off in ((dev, fast), (dev, fast), (dev2, 0)):
        clocks.hub += SECOND
        _run(st, remote, clocks, offset=off)
    assert [_gone_at(st) for st in (hub, dev, dev2)] == [gone_at] * 3
    assert int(revstamp.meta_get(hub, "last_hlc", "0")) >= revstamp._parse_ms(gone_at)
    start = len(traffic)
    for st, off in ((dev, fast), (dev2, 0), (dev, fast)):
        clocks.hub += SECOND
        _run(st, remote, clocks, offset=off)
    assert _per_sync(traffic, start) == (0, 0)
    clocks.hub += 10 * SECOND
    _write(dev2, "made again on the second device")
    assert _row(dev2)["ua"] > gone_at
    for st, off in ((dev2, 0), (dev, fast), (dev2, 0), (dev, fast)):
        clocks.hub += SECOND
        _run(st, remote, clocks, offset=off)
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["made again on the second device"] * 3


def test_a_known_deletion_sent_back_with_an_earlier_time_ends_at_that_time_everywhere(world):
    hub, dev, dev2, clocks, remote, traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    for st in (dev, dev2):
        _run(st, remote, clocks)
    clocks.hub += 10 * SECOND
    with clocks.at_hub():
        assert q.delete_node("concept:n", owner=A, store=hub).get("executed")
    gone_at = _gone_at(hub)
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_gone_at(st) for st in (hub, dev, dev2)] == [gone_at] * 3
    cut = revstamp._fmt(revstamp._parse_ms(gone_at) - 5 * SECOND)
    later = revstamp._fmt(revstamp._parse_ms(gone_at) - 2 * SECOND)
    clocks.hub += SECOND
    with clocks.at_hub():
        out = sync.apply_upload(owner=A, store=hub, bundle={
            "nodes": [], "edges": [], revstamp.HANDLES: [revstamp.CLOCK_SKEW],
            "tombstones": [{"node_id": "concept:n", "label": "Concept", "deleted_at": cut, "rev": 1}]})
    assert _gone_at(hub) == cut, out
    counts = []
    for st in (dev, dev2, dev, dev2):
        clocks.hub += SECOND
        start = len(traffic)
        _run(st, remote, clocks)
        counts.append(_per_sync(traffic, start))
    assert [_gone_at(st) for st in (hub, dev, dev2)] == [cut] * 3
    assert counts == [(1, 1), (1, 1), (0, 0), (0, 0)], counts
    clocks.hub += SECOND
    with clocks.at_hub():
        out = sync.apply_upload(owner=A, store=hub, bundle={
            "edges": [], revstamp.HANDLES: [revstamp.CLOCK_SKEW],
            "nodes": [{"id": "concept:n", "type": "concept", "title": "made again on an old app",
                       "domain": "marker", "tags": [], "props": {}, "_rev": 1, "_updated_at": later}]})
    assert out["kept_deleted"] == 0, out
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["made again on an old app"] * 3


def _edit_ends_and_link(store, title):
    assert frag.merge_fragment({"owner": A, "nodes": [
        {"id": "concept:s", "type": "concept", "title": "s " + title, "domain": "marker"},
        {"id": "concept:d", "type": "concept", "title": "d " + title, "domain": "marker"}], "edges": [
        {"from": "concept:s", "to": "concept:d", "type": "relates_to"}]}, store=store)["executed"]


def test_an_edge_the_deleter_adds_back_after_its_deletion_crossed_stays(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    _run(dev, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    assert [_edges(st) for st in (hub, dev)] == [0, 0]
    clocks.hub += SECOND
    assert frag.merge_fragment({"owner": A, "nodes": [], "edges": [
        {"from": "concept:s", "to": "concept:d", "type": "relates_to"}]}, store=dev)["executed"]
    for _ in range(3):
        clocks.hub += SECOND
        _run(dev, remote, clocks)
        assert [_edges(st) for st in (hub, dev)] == [1, 1]
    assert hub.run("MATCH (t:_EdgeTombstone) RETURN t.ekey AS k") == []
    clocks.hub += SECOND
    _run(dev2, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [1, 1, 1]


def test_an_edge_made_again_elsewhere_survives_the_deleters_first_echo(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    for st in (dev, dev2):
        _run(st, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [0, 0, 0]
    clocks.hub += SECOND
    _edit_ends_and_link(dev2, "edited")
    for st in (dev2, dev, dev2, dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [1, 1, 1]


def test_an_edge_deleted_made_again_and_deleted_again_is_gone_everywhere(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    for st in (dev, dev2):
        _run(st, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev2).get("executed")
    for st in (dev2, dev):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    clocks.hub += SECOND
    _edit_ends_and_link(dev2, "again")
    for st in (dev2, dev):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [1, 1, 1]
    clocks.hub += SECOND
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    for st in (dev, dev2, dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [0, 0, 0]


def test_an_edge_marker_spares_only_an_edge_whose_both_ends_are_later(world):
    hub, _dev, _dev2, clocks, _remote, _traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    marker = {"src": "concept:s", "rel": "RELATED_TO", "dst": "concept:d"}

    def kept():
        return hub.run("MATCH (t:_EdgeTombstone) WHERE t.owner_id = $o RETURN t.deleted_at AS da", {"o": A})

    with clocks.at_hub():
        clocks.hub += SECOND
        before = revstamp._fmt(clocks.hub)
        clocks.hub += SECOND
        _write(hub, "s later", nid="concept:s")
        clocks.hub += SECOND
        between = revstamp._fmt(clocks.hub)
        clocks.hub += SECOND
        _write(hub, "d later", nid="concept:d")
        out = sync.apply_delta(owner=A, store=hub, bundle={
            "nodes": [], "edges": [], "edge_tombstones": [{**marker, "deleted_at": before}]})
        assert out.get("edges_deleted", 0) == 0 and _edges(hub) == 1 and kept() == [], out
        out = sync.apply_delta(owner=A, store=hub, bundle={
            "nodes": [], "edges": [], "edge_tombstones": [{**marker, "deleted_at": between}]})
        assert _edges(hub) == 0 and kept() == [{"da": between}], out


def _doc_marker(store, did, owner=A):
    rows = store.run("MATCH (t:_DocTombstone) WHERE t.doc_id = $id "
                     "RETURN t.owner_id AS o, t.deleted_at AS da", {"id": pkns.key(owner, did)})
    return rows[0] if rows else None


def test_a_document_deleted_on_one_device_is_deleted_on_the_other(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    did = ds.doc_id_for_origin(A, "marker-note")
    _put_doc(dev, did, "written on the first device")
    _run(dev, remote, clocks)
    clocks.hub += SECOND
    _run(dev2, remote, clocks)
    assert _doc(dev2, did) == _doc(hub, did) == _doc(dev, did) is not None
    stale = docsync.export_docs(dev, owner=A)
    clocks.hub += SECOND
    assert ds.delete_doc(dev, did, owner=A).get("executed")
    gone_at = _doc_marker(dev, did)["da"]
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    assert _doc(hub, did) is None
    clocks.hub += SECOND
    out = _run(dev2, remote, clocks)
    assert _doc(dev2, did) is None, out
    assert out["docs_pull"]["deleted"] == 1, out
    assert _doc_marker(hub, did) == {"o": A, "da": gone_at}
    clocks.hub += SECOND
    with clocks.at_hub():
        again = docsync.import_upload(hub, owner=A, payload={
            **stale, revstamp.HANDLES: [revstamp.CLOCK_SKEW]})
    assert again["applied"] == 0 and again["skipped"] == 1, again
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_doc(st, did) for st in (hub, dev, dev2)] == [None] * 3


@pytest.mark.parametrize("behind", [0, 26 * HOUR], ids=["in-step", "26h-slow"])
def test_a_document_made_again_after_its_deletion_reaches_every_store(world, behind):
    hub, dev, dev2, clocks, remote, _traffic = world
    did = ds.doc_id_for_origin(A, "marker-note")
    _put_doc(dev, did, "first text")
    _run(dev, remote, clocks)
    _run(dev2, remote, clocks, offset=-behind)
    clocks.hub += SECOND
    assert ds.delete_doc(dev, did, owner=A).get("executed")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    clocks.hub += SECOND
    _run(dev2, remote, clocks, offset=-behind)
    assert _doc(dev2, did) is None
    clocks.hub += SECOND
    clocks.offset = -behind
    _put_doc(dev2, did, "made again on the second device")
    clocks.offset = 0
    for st, off in ((dev2, -behind), (dev, 0), (dev2, -behind)):
        clocks.hub += SECOND
        _run(st, remote, clocks, offset=off)
    want = ds._sha("made again on the second device")
    assert [_doc(st, did) for st in (hub, dev, dev2)] == [want] * 3


def test_a_document_deletion_names_no_document_of_another_owner(world):
    hub, _dev, _dev2, clocks, _remote, _traffic = world
    did = "shared-looking-id"
    with clocks.at_hub():
        assert ds.put_doc(hub, owner=B, text="the other owner's note", doc_id=did,
                          title="Other").get("executed")
        out = docsync.import_upload(hub, owner=A, payload={
            "docs": [], "tombstones": [{"doc_id": did, "deleted_at": revstamp._fmt(clocks.hub)}],
            revstamp.HANDLES: [revstamp.CLOCK_SKEW]})
        assert out["deleted"] == 0, out
        assert _doc(hub, did, owner=B) is not None and _doc_marker(hub, did, owner=A) is None
        assert _doc_marker(hub, did, owner=B) is None
        out = docsync.import_upload(hub, owner=A, payload={
            "docs": [], "tombstones": [{"doc_id": "nobody-has-it", "deleted_at": revstamp._fmt(clocks.hub)}],
            revstamp.HANDLES: [revstamp.CLOCK_SKEW]})
        assert out["deleted"] == 0 and _doc_marker(hub, "nobody-has-it") is None, out


def test_another_owners_upload_moves_the_shared_hub_clock_only_up_to_the_skew_bound(world, monkeypatch):
    hub, dev, _dev2, clocks, _remote, _traffic = world
    remote_b = sync.RemoteHTTP("vinc_sk_test_b", "http://hub.test")

    def post_b(base, path, token, payload, *, timeout):
        body = json.loads(json.dumps(payload))
        with clocks.at_hub():
            if path == "/sync/push":
                got = sync.apply_upload(owner=B, bundle=body["bundle"], store=hub)
            elif path == "/sync/pull":
                got = revstamp.with_clock(sync.export_delta(
                    owner=B, since=int(body["since"]), domains=["marker"], store=hub))
            elif path == "/sync/docs-push":
                got = docsync.import_upload(hub, owner=B, payload=body["payload"])
            else:
                got = revstamp.with_clock(docsync.export_docs(hub, owner=B, since=int(body["since"])))
        return json.loads(json.dumps(got, default=str))

    monkeypatch.setattr(syncclient, "_post", post_b)
    with clocks.at_hub():
        _write(hub, "A v0", nid="concept:a")
        _write(hub, "B v0", nid="concept:b", owner=B)
        b_first = _row(hub, "concept:b", owner=B)["ua"]
    clocks.hub += SECOND
    assert sync.run(dev, None, owner=B, remote=remote_b)["executed"]
    assert _row(dev, "concept:b", owner=B)["title"] == "B v0"
    with clocks.at_hub():
        edge = revstamp._fmt(clocks.hub + revstamp.MAX_SKEW_MS)
        far = revstamp._fmt(clocks.hub + revstamp.MAX_SKEW_MS + MINUTE)
        out = sync.apply_upload(owner=A, store=hub, bundle={
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A at the edge", "domain": "marker",
                       "tags": [], "props": {}, "_rev": 5, "_updated_at": edge},
                      {"id": "concept:a2", "type": "concept", "title": "A too far", "domain": "marker",
                       "tags": [], "props": {}, "_rev": 1, "_updated_at": far}],
            "edges": [], revstamp.HANDLES: [revstamp.CLOCK_SKEW]})
        assert out[SKEW] == ["concept:a2"], out
        assert 0 <= int(revstamp.meta_get(hub, "last_hlc", "0")) - revstamp._parse_ms(edge) < 10
        clocks.hub += SECOND
        _write(hub, "B on the hub", nid="concept:b", owner=B)
        b_hub = _row(hub, "concept:b", owner=B)["ua"]
    assert b_first < edge < b_hub <= revstamp._fmt(revstamp._parse_ms(edge) + 10)
    clocks.hub += SECOND
    assert sync.run(dev, None, owner=B, remote=remote_b)["executed"]
    assert _row(dev, "concept:b", owner=B)["title"] == "B on the hub"
    clocks.hub += SECOND
    _write(dev, "B on the device", nid="concept:b", owner=B)
    assert _row(dev, "concept:b", owner=B)["ua"] > b_hub
    clocks.hub += SECOND
    out = sync.run(dev, None, owner=B, remote=remote_b)
    assert SKEW not in out["push"], out
    assert _row(hub, "concept:b", owner=B)["title"] == "B on the device"


def test_a_node_deleted_and_recreated_with_the_same_content_stays_on_the_hub(world):
    hub, dev, dev2, clocks, remote, traffic = world
    with clocks.at_hub():
        assert frag.merge_fragment({"owner": A, "nodes": [
            {"id": "concept:n", "type": "concept", "title": "v0", "domain": "marker",
             "tags": ["alpha"], "props": {"k": 1}}], "edges": []}, store=hub)["executed"]
        clocks.hub += SECOND
        assert frag.merge_fragment({"owner": A, "nodes": [
            {"id": "concept:n", "type": "concept", "title": "same title", "domain": "marker",
             "tags": ["alpha"], "props": {"k": 1}}], "edges": []}, store=hub)["executed"]
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["same title"] * 3
    hub_cursor = sync.export_delta(owner=A, since=0, domains=["marker"], store=hub)["next_cursor"]
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    t_da = _gone_at(dev)
    assert t_da is not None and _row(dev) is None
    clocks.hub += SECOND
    assert frag.merge_fragment({"owner": A, "nodes": [
        {"id": "concept:n", "type": "concept", "title": "same title", "domain": "marker",
         "tags": ["alpha"], "props": {"k": 1}}], "edges": []}, store=dev)["executed"]
    r_ua = _row(dev)["ua"]
    assert r_ua > t_da
    clocks.hub += SECOND
    start = len(traffic)
    _run(dev, remote, clocks)
    first_markers = _per_sync(traffic, start)
    assert first_markers == (1, 0), first_markers
    assert _row(hub) is not None and _row(hub)["title"] == "same title"
    assert _row(hub)["ua"] == r_ua
    hub_rev = hub.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o RETURN c.rev AS r",
                      {"id": pkns.key(A, "concept:n"), "o": A})[0]["r"]
    assert hub_rev == 2
    assert sync.export_delta(owner=A, since=hub_cursor, domains=["marker"], store=hub)["nodes"] == []
    assert _gone_at(hub) is None
    assert _row(dev) is not None and _row(dev)["title"] == "same title"
    counts = []
    for st in (dev2, dev, dev2, dev):
        clocks.hub += SECOND
        start = len(traffic)
        _run(st, remote, clocks)
        counts.append(_per_sync(traffic, start))
    assert counts == [(0, 0), (0, 0), (0, 0), (0, 0)], counts
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["same title"] * 3
    assert [_gone_at(st) for st in (hub, dev2)] == [None, None]
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev2).get("executed")
    for st in (dev2, dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_row(st) for st in (hub, dev, dev2)] == [None] * 3


def test_a_recreated_same_content_node_survives_chunked_and_split_bundles(world, monkeypatch):
    hub, dev, _dev2, clocks, remote, _traffic = world
    with clocks.at_hub():
        _write(hub, "same title")
        _write(hub, "doomed", nid="concept:doomed")
        _write(hub, "split same", nid="concept:split")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    assert q.delete_node("concept:doomed", owner=A, store=dev).get("executed")
    assert q.delete_node("concept:split", owner=A, store=dev).get("executed")
    t_split = _gone_at(dev, "concept:split")
    clocks.hub += SECOND
    _write(dev, "same title")
    _write(dev, "split same", nid="concept:split")
    split_ua = _row(dev, "concept:split")["ua"]
    assert split_ua > t_split
    bundle = json.loads(json.dumps(sync.export_delta(
        owner=A, since=sync.get_cursor(dev, "push"), domains=["marker"], store=dev)))
    split_node = next(n for n in bundle["nodes"] if n["id"] == "concept:split")
    split_tomb = next(t for t in bundle["tombstones"] if t["node_id"] == "concept:split")
    chunked_bundle = {
        **bundle,
        "nodes": [n for n in bundle["nodes"] if n["id"] != "concept:split"],
        "tombstones": [t for t in bundle["tombstones"] if t["node_id"] != "concept:split"],
    }
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 1)
    chunks = sync.chunk_bundle(chunked_bundle)
    assert len(chunks) >= 2
    with clocks.at_hub():
        for ch in chunks:
            out = sync.apply_upload(owner=A, bundle={**ch, **syncclient.HANDLES}, store=hub)
            assert out["executed"], out
        b1 = sync.apply_upload(owner=A, bundle={
            "nodes": [split_node], "edges": [], **syncclient.HANDLES}, store=hub)
        b2 = sync.apply_upload(owner=A, bundle={
            "nodes": [], "edges": [], "tombstones": [split_tomb], **syncclient.HANDLES}, store=hub)
        assert b1["executed"] and b2["executed"]
    assert (_row(hub) or {}).get("title") == "same title" and _gone_at(hub) is None
    assert _row(hub, "concept:doomed") is None and _gone_at(hub, "concept:doomed") is not None
    assert (_row(hub, "concept:split") or {}).get("title") == "split same"
    assert _gone_at(hub, "concept:split") is None


def test_a_recreated_same_content_node_converges_when_another_device_deleted_in_between(world):
    hub, dev, dev2, clocks, remote, traffic = world
    with clocks.at_hub():
        _write(hub, "same title")
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    assert q.delete_node("concept:n", owner=A, store=dev2).get("executed")
    clocks.hub += SECOND
    _write(dev, "same title")
    clocks.hub += SECOND
    _run(dev, remote, clocks)
    assert (_row(hub) or {}).get("title") == "same title" and _gone_at(hub) is None
    for st in (dev2, dev, dev2, dev):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [(_row(st) or {}).get("title") for st in (hub, dev, dev2)] == ["same title"] * 3
    start = len(traffic)
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert _per_sync(traffic, start) == (0, 0)


def test_edge_deletion_with_same_content_recreated_endpoints_still_deletes_the_edge(world):
    hub, dev, dev2, clocks, remote, _traffic = world
    _seed_hub(hub, clocks, ds.doc_id_for_origin(A, "marker-note"))
    for st in (dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [1, 1, 1]
    clocks.hub += SECOND
    assert q.delete_edge("concept:s", "relates_to", "concept:d", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    assert q.delete_node("concept:s", owner=A, store=dev).get("executed")
    assert q.delete_node("concept:d", owner=A, store=dev).get("executed")
    clocks.hub += SECOND
    _write(dev, "concept:s", nid="concept:s")
    _write(dev, "concept:d", nid="concept:d")
    for st in (dev, dev2, dev, dev2):
        clocks.hub += SECOND
        _run(st, remote, clocks)
    assert [_edges(st) for st in (hub, dev, dev2)] == [0, 0, 0]
    assert [(_row(st, "concept:s") or {}).get("title") for st in (hub, dev, dev2)] == ["concept:s"] * 3
    assert [(_row(st, "concept:d") or {}).get("title") for st in (hub, dev, dev2)] == ["concept:d"] * 3
