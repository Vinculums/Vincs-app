from __future__ import annotations

import json

import pytest

from api import graph_edit, revstamp, sync
from api import fragment as frag
from store import pkns
from store.backend import open_store
from store.config import load_config
from store.embedded_backend import import_driver
from vinc_mcp import syncclient

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="임베디드 드라이버(ladybug) 미설치")

A = "user:entity-dev"
B = "user:entity-other"
KEYS = {"vinc_sk_a": A, "vinc_sk_b": B}
DOMAIN = "people"
OLD_HANDLES = {"handles": ["clock_skew"]}


@pytest.fixture()
def net(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    opened = []
    ns = type("Net", (), {})()
    ns.old_hub = False
    ns.fail_push = 0
    ns.traffic = []

    def make(name):
        cfg = load_config({"data_dir": str(tmp_path / name), "buffer_pool_mb": 64})
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        opened.append(st)
        return st

    hub, dev, dev2 = make("hub"), make("device"), make("device2")

    def post(base, path, token, payload, *, timeout):
        owner = KEYS[token]
        body = json.loads(json.dumps(payload))
        if path == "/sync/push":
            if ns.fail_push:
                ns.fail_push -= 1
                raise syncclient.SyncError("remote /sync/push unreachable: ConnectionError")
            bundle = body["bundle"]
            if ns.old_hub:
                bundle = {**bundle, "nodes": [n for n in bundle.get("nodes") or []
                                              if n.get("type") != sync.ENTITY]}
            out = sync.apply_upload(owner=owner, bundle=bundle, store=hub)
            ns.traffic.append(("up", bundle))
        elif path == "/sync/pull":
            handles = body.get("handles")
            entity = (not ns.old_hub and isinstance(handles, list) and "entity" in handles)
            only = entity and body.get("only") == "entity"
            out = revstamp.with_clock(sync.export_delta(
                owner=owner, since=int(body["since"]), domains=[DOMAIN], entity=entity,
                only_entity=only, store=hub))
            ns.traffic.append(("down", out))
        elif path in ("/sync/docs-push", "/sync/docs-pull"):
            out = {"docs": [], "next_cursor": int(body.get("since") or 0)} \
                if path == "/sync/docs-pull" else {"applied": 0}
        else:
            raise AssertionError(path)
        return json.loads(json.dumps(out, default=str))

    monkeypatch.setattr(syncclient, "_post", post)
    for st in (dev, dev2):
        sync.set_selected_domains(st, [DOMAIN])
    ns.hub, ns.dev, ns.dev2 = hub, dev, dev2
    try:
        yield ns
    finally:
        for st in opened:
            st.close()


def _run(st, owner=A, *, old_client=False, monkeypatch=None):
    token = next(k for k, v in KEYS.items() if v == owner)
    remote = sync.RemoteHTTP(token, "http://hub.test")
    if old_client:
        monkeypatch.setattr(syncclient, "HANDLES", OLD_HANDLES)

        class Old:
            def pull(self, since, everything=False):
                return real.pull(since, everything)

            def push(self, chunks):
                return real.push(chunks)

        real, remote = remote, Old()
    try:
        out = sync.run(st, None, owner=owner, remote=remote)
    finally:
        if old_client:
            monkeypatch.setattr(syncclient, "HANDLES", {"handles": ["clock_skew", "entity"]})
    assert out["executed"], out
    return out


def _write(st, nodes=(), edges=(), owner=A):
    res = frag.merge_fragment({"owner": owner, "nodes": list(nodes), "edges": list(edges)}, store=st)
    assert res["executed"], res
    return res


def _person(nid="person:ada", title="Ada", **extra):
    return {"id": nid, "type": "person", "title": title, "domain": DOMAIN,
            "tags": ["t1"], "props": {"born": "1815"}, **extra}


def _concept(nid="concept:engine"):
    return {"id": nid, "type": "concept", "title": nid, "domain": DOMAIN}


def _works_on(**extra):
    return {"from": "person:ada", "to": "concept:engine", "type": "works_on",
            "evidence": "letter", "confidence": 0.8, "props": {"since": "1842"}, **extra}


def _knows():
    return {"from": "person:ada", "to": "person:babbage", "type": "knows"}


def _seed(st, owner=A):
    _write(st, [_person(), _person("person:babbage", "Babbage"), _concept()],
           [_works_on(), _knows()], owner=owner)


def _entity(st, nid="person:ada", owner=A):
    rows = st.run("MATCH (x:Entity) WHERE x.entity_id = $id AND x.owner_id = $o "
                  "RETURN x.type AS type, x.title AS title, x.tags AS tags, x.props AS props, "
                  "x.domain AS domain, x.rev AS rev",
                  {"id": pkns.key(owner, nid), "o": owner})
    return rows[0] if rows else None


def _typed(st, src="person:ada", dst="concept:engine", dl="Concept", dp="concept_id", owner=A):
    rows = st.run(f"MATCH (a:Entity)-[r:TYPED]->(b:{dl}) WHERE a.entity_id = $s AND b.{dp} = $d "
                  "AND a.owner_id = $o RETURN r.type AS type, r.evidence AS evidence, "
                  "r.confidence AS confidence, r.props AS props",
                  {"s": pkns.key(owner, src), "d": pkns.key(owner, dst), "o": owner})
    return rows[0] if rows else None


def _entities(st, owner=None) -> int:
    rows = st.run("MATCH (x:Entity) " + ("WHERE x.owner_id = $o " if owner else "")
                  + "RETURN count(x) AS c", {"o": owner} if owner else {})
    return int(rows[0]["c"])


def _entity_rows_down(net) -> int:
    return sum(1 for way, b in net.traffic if way == "down"
               for n in b.get("nodes") or [] if n.get("type") == sync.ENTITY)


def test_an_entity_and_its_typed_edges_written_on_one_device_appear_on_the_other(net):
    _seed(net.dev)
    first = _run(net.dev)
    assert first["entity_catchup"]["state"] == "done", first
    _run(net.dev2)
    for st in (net.hub, net.dev2):
        got = _entity(st)
        assert got and got["type"] == "person" and got["title"] == "Ada", got
        assert list(got["tags"]) == ["t1"] and json.loads(got["props"]) == {"born": "1815"}
        assert got["domain"] == DOMAIN
        edge = _typed(st)
        assert edge and edge["type"] == "works_on" and edge["evidence"] == "letter", edge
        assert edge["confidence"] == pytest.approx(0.8)
        assert json.loads(edge["props"]) == {"since": "1842"}
        assert _typed(st, dst="person:babbage", dl="Entity", dp="entity_id")["type"] == "knows"


def test_an_edit_and_deletes_propagate(net):
    _seed(net.dev)
    _run(net.dev)
    _run(net.dev2)
    _write(net.dev, [_person(title="Ada Lovelace")])
    _run(net.dev)
    _run(net.dev2)
    assert _entity(net.dev2)["title"] == "Ada Lovelace"
    res = graph_edit.delete_edge("person:ada", "works_on", "concept:engine", owner=A, store=net.dev)
    assert res["found"], res
    _run(net.dev)
    _run(net.dev2)
    assert _typed(net.hub) is None and _typed(net.dev2) is None
    assert _typed(net.dev2, dst="person:babbage", dl="Entity", dp="entity_id")
    res = graph_edit.delete_node("person:babbage", owner=A, store=net.dev)
    assert res.get("executed"), res
    _run(net.dev)
    _run(net.dev2)
    assert _entity(net.hub, "person:babbage") is None
    assert _entity(net.dev2, "person:babbage") is None
    assert _entity(net.dev2)["title"] == "Ada Lovelace"


def test_another_owners_entity_never_syncs(net):
    _seed(net.hub, owner=B)
    _seed(net.dev2, owner=B)
    _run(net.dev)
    assert _entities(net.dev) == 0
    _run(net.dev2, owner=B)
    assert _entities(net.hub, A) == 0
    _run(net.dev)
    assert _entities(net.dev) == 0
    assert _entities(net.hub, B) == 2
    assert sync.entity_catchup_state(net.dev, A) == "done"


def test_an_older_client_pulling_from_an_upgraded_hub_sees_no_change(net, monkeypatch):
    _seed(net.hub)
    out = _run(net.dev, old_client=True, monkeypatch=monkeypatch)
    assert _entities(net.dev) == 0
    assert _entity_rows_down(net) == 0
    assert not any(t["rel"].startswith("TYPED") for way, b in net.traffic if way == "down"
                   for t in b.get("edge_tombstones") or [])
    plain = sync.export_delta(owner=A, since=0, domains=[DOMAIN], store=net.hub)
    assert out["pull"]["cursor"] == plain["next_cursor"]
    assert out["entity_catchup"]["executed"] is False
    assert sync.entity_catchup_state(net.dev, A) == ""


def test_an_upgraded_client_against_an_older_hub_keeps_working(net):
    net.old_hub = True
    _seed(net.dev)
    out = _run(net.dev)
    assert out["pull"]["entity"] is False
    assert out["entity_catchup"]["executed"] is False
    assert sync.entity_catchup_state(net.dev, A) == ""
    assert not any(n.get("type") == sync.ENTITY for way, b in net.traffic if way == "up"
                   for n in b.get("nodes") or [])
    assert _entities(net.hub) == 0
    assert _entity(net.dev)["title"] == "Ada"


def test_a_client_that_upgrades_after_its_cursor_passed_existing_entities_gets_them_all(net, monkeypatch):
    _write(net.hub, [_person("person:hub", "Hub"), _concept("concept:hub")],
           [{"from": "person:hub", "to": "concept:hub", "type": "studies"}])
    _seed(net.dev)
    _run(net.dev, old_client=True, monkeypatch=monkeypatch)
    _write(net.hub, [_concept("concept:later")])
    _run(net.dev, old_client=True, monkeypatch=monkeypatch)
    assert sync.get_cursor(net.dev, "pull") > 0 and sync.get_cursor(net.dev, "push") > 0
    assert _entity(net.dev, "person:hub") is None and _entities(net.hub, A) == 1
    out = _run(net.dev)
    assert out["entity_catchup"]["ran"] and out["entity_catchup"]["state"] == "done", out
    assert _entity(net.dev, "person:hub")["title"] == "Hub"
    assert _typed(net.dev, "person:hub", "concept:hub")["type"] == "studies"
    assert _entity(net.hub)["title"] == "Ada" and _typed(net.hub)["type"] == "works_on"
    again = _run(net.dev)
    assert again["entity_catchup"]["ran"] is False


def test_an_interrupted_catch_up_resumes(net, monkeypatch):
    _write(net.hub, [_person("person:hub", "Hub")])
    _seed(net.dev)
    _run(net.dev, old_client=True, monkeypatch=monkeypatch)
    real = sync.entity_catchup

    def broken(store, cfg, *, owner, remote):
        net.fail_push = 1
        with pytest.raises(syncclient.SyncError):
            real(store, cfg, owner=owner, remote=remote)
        return {"phase": "entity-catchup", "executed": False}

    monkeypatch.setattr(sync, "entity_catchup", broken)
    _run(net.dev)
    assert sync.entity_catchup_state(net.dev, A) == "pulled"
    assert _entity(net.dev, "person:hub")["title"] == "Hub"
    assert _entity(net.hub) is None
    monkeypatch.setattr(sync, "entity_catchup", real)
    out = _run(net.dev)
    assert out["entity_catchup"]["ran"] and sync.entity_catchup_state(net.dev, A) == "done"
    assert _entity(net.hub)["title"] == "Ada" and _typed(net.hub)["type"] == "works_on"


def _times(st, nid="person:ada", owner=A):
    from store import validity
    return st.run("MATCH (x:Entity) WHERE x.entity_id = $id AND x.owner_id = $o RETURN x.types AS types, "
                  "x.created AS created, x.content_time AS content_time, " + validity.cols("x"),
                  {"id": pkns.key(owner, nid), "o": owner})[0]


def test_types_validity_and_birth_travel_between_devices(net):
    _write(net.dev, [_person(types=["person", "mathematician"], valid_from="1833", valid_until="1852-11",
                             content_time="1843", created="1833-06-05")])
    _run(net.dev)
    _run(net.dev2)
    want = _times(net.dev)
    assert want["types"] == ["person", "mathematician"]
    for st in (net.hub, net.dev2):
        got = _times(st)
        assert got["types"] == ["person", "mathematician"], got
        assert (got["valid_from"], got["valid_until"], got["content_time"]) == ("1833", "1852-11", "1843")
        assert got["created"] == want["created"]
    _write(net.dev2, [_person(types=["person"], valid_until="")])
    _run(net.dev2)
    _run(net.dev)
    got = _times(net.dev)
    assert got["types"] == ["person"] and got["valid_until"] == "" and got["valid_from"] == "1833", got


def test_a_bundle_without_the_new_fields_falls_back_and_clears_nothing(net):
    _write(net.hub, [_person(types=["person", "mathematician"], valid_from="1833")])
    old = {"id": "person:ada", "type": sync.ENTITY, "entity_type": "person", "title": "Ada Lovelace",
           "domain": DOMAIN, "tags": ["t1"], "props": {"born": "1815"}, "_rev": 9,
           "_updated_at": revstamp.hlc_now(net.hub)}
    fresh = {**old, "id": "person:new", "title": "New"}
    out = sync.apply_upload(owner=A, bundle={"nodes": [old, fresh], "edges": []}, store=net.hub)
    assert out["applied"] == 2, out
    got = _times(net.hub)
    assert _entity(net.hub)["title"] == "Ada Lovelace"
    assert got["types"] == ["person", "mathematician"] and got["valid_from"] == "1833", got
    assert _times(net.hub, "person:new")["types"] == ["person"]


def _stamp(st, nid="person:ada", owner=A):
    row = st.run("MATCH (x:Entity) WHERE x.entity_id = $id AND x.owner_id = $o "
                 "RETURN x.rev AS rev, x.updated_at AS ua, x.type AS type",
                 {"id": pkns.key(owner, nid), "o": owner})[0]
    return int(row["rev"] or 0), row["ua"] or "", row["type"]


def _synced_pair(net):
    _write(net.dev, [_person(types=["person"], valid_from="1833")])
    _run(net.dev)
    _run(net.dev2)
    assert _times(net.dev2)["types"] == ["person"]


def test_concurrent_types_edits_converge_and_the_first_to_reach_the_hub_wins_as_for_a_concept(net):
    _synced_pair(net)
    _write(net.dev, [_concept()])
    _run(net.dev)
    _run(net.dev2)
    _write(net.dev, [_person(types=["mathematician", "person"]), {**_concept(), "title": "Engine A"}])
    _write(net.dev2, [_person(types=["poet"]), {**_concept(), "title": "Engine B"}])
    want = _times(net.dev)["types"]
    assert want != _times(net.dev2)["types"] and want != ["person"]
    _run(net.dev)
    _run(net.dev2)
    _run(net.dev)
    for st in (net.hub, net.dev, net.dev2):
        got = _times(st)
        assert got["types"] == want, (got, want)
        assert _stamp(st)[2] == want[0], _stamp(st)
        assert got["valid_from"] == "1833"
        title = st.run("MATCH (c:Concept) WHERE c.concept_id = $id RETURN c.title AS t",
                       {"id": pkns.key(A, "concept:engine")})[0]["t"]
        assert title == "Engine A", title
    stamps = {_stamp(st)[:2] for st in (net.hub, net.dev, net.dev2)}
    assert len(stamps) == 1, stamps


def test_a_validity_edit_and_a_types_edit_on_two_devices_both_survive(net):
    _synced_pair(net)
    _write(net.dev, [_person(valid_until="1852-11")])
    _write(net.dev2, [_person(types=["person", "mathematician"])])
    _run(net.dev)
    _run(net.dev2)
    _run(net.dev)
    for st in (net.hub, net.dev, net.dev2):
        got = _times(st)
        assert got["types"] == ["person", "mathematician"], got
        assert got["valid_until"] == "1852-11" and got["valid_from"] == "1833", got
        assert _stamp(st)[2] == "person"


def _node_tombs(net, way="down"):
    return [t for w, b in net.traffic if w == way for t in b.get("tombstones") or []]


def test_entity_and_typed_edge_tombstones_carry_over_and_skip_a_client_without_entity(net, monkeypatch):
    _seed(net.dev)
    _run(net.dev)
    _run(net.dev2)
    assert _typed(net.dev2) and _entity(net.dev2, "person:babbage")
    assert graph_edit.delete_edge("person:ada", "works_on", "concept:engine", owner=A, store=net.dev)["found"]
    assert graph_edit.delete_node("person:babbage", owner=A, store=net.dev).get("executed")
    _run(net.dev)
    assert sync.get_tombstone(net.hub, "person:babbage", A), "the hub keeps the Entity tombstone"
    held = sync.export_delta(owner=A, since=0, domains=[DOMAIN], entity=True, store=net.hub)
    assert any(t["node_id"] == "person:babbage" for t in held["tombstones"]), held["tombstones"]
    assert any(t["rel"].startswith("TYPED") for t in held["edge_tombstones"]), held["edge_tombstones"]
    net.traffic.clear()
    _run(net.dev2, old_client=True, monkeypatch=monkeypatch)
    assert not any(t["node_id"] == "person:babbage" for t in _node_tombs(net))
    assert not any(t["rel"].startswith("TYPED") for w, b in net.traffic if w == "down"
                   for t in b.get("edge_tombstones") or [])
    assert _entity(net.dev2, "person:babbage") and _typed(net.dev2)
    plain = sync.export_delta(owner=A, since=0, domains=[DOMAIN], store=net.hub)
    assert not any(t["node_id"] == "person:babbage" for t in plain["tombstones"])
    assert not any(t["rel"].startswith("TYPED") for t in plain["edge_tombstones"])
    net.traffic.clear()
    _run(net.dev2)
    assert _entity(net.dev2, "person:babbage") is None
    assert _typed(net.dev2) is None
    assert _typed(net.dev2, dst="person:babbage", dl="Entity", dp="entity_id") is None
    assert _entity(net.dev2)["title"] == "Ada"
    assert sync.get_tombstone(net.dev2, "person:babbage", A), "the receiver keeps the tombstone to re-propagate"
