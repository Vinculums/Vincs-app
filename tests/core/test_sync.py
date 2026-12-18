# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import sync  # noqa: E402

OWNER = "user:alice"


def test_delta_plans_scope_owner_and_selected_domains():
    for plan in (sync._concepts_delta_plan(owner=OWNER, domains=["work"], since=0),
                 sync._episodes_delta_plan(owner=OWNER, domains=["work"], since=0)):
        assert "owner_id = $owner" in plan.cypher
        assert "domain IN $domains" in plan.cypher
        assert plan.params["owner"] == OWNER
        assert plan.params["domains"] == ["work"]


def test_since_zero_is_full_export_not_delta():
    p0 = sync._concepts_delta_plan(owner=OWNER, domains=["d"], since=0)
    assert "sync_seq >" not in p0.cypher and "since" not in p0.params
    p1 = sync._concepts_delta_plan(owner=OWNER, domains=["d"], since=5)
    assert "c.sync_seq > $since" in p1.cypher and p1.params["since"] == 5


def test_export_with_no_selection_emits_nothing():
    class _NoStore:
        def run(self, *a, **k):
            raise AssertionError("선택이 없으면 스토어를 조회하면 안 된다")

    out = sync.export_delta(owner=OWNER, since=0, domains=[], store=_NoStore())
    assert out["executed"] and out["nodes"] == [] and "no domains selected" in out["note"]


def test_about_edges_covered_by_rel_map_and_plan():
    assert sync._REL_TO_FRAGMENT["ABOUT"] == "about"
    assert sync._REL_TO_FRAGMENT["RELATED_TO"] == "relates_to"
    p = sync._extra_edges_plan(["episode:e1", "concept:c1"], owner=OWNER,
                               pair=("Episode", "episode_id", "Concept", "concept_id"))
    assert "MATCH (a:Episode)-[r:ABOUT]->(b:Concept)" in p.cypher
    assert "r.evidence AS evidence, r.confidence AS confidence" in p.cypher
    assert "a.episode_id IN $ids" in p.cypher
    assert "b.concept_id IN $ids" in p.cypher
    assert "a.owner_id = $owner" in p.cypher
    assert "b.owner_id = $owner" in p.cypher
    assert ("Decision", "decision_id", "Concept", "concept_id") in sync._EXTRA_EDGE_PAIRS
    assert ("Concept", "concept_id", "Decision", "decision_id") in sync._EXTRA_EDGE_PAIRS


def test_export_carries_about_edges_when_both_endpoints_in_bundle():
    class _SubFake:
        def __init__(self, responses):
            self.responses = responses
        def run(self, cypher, params=None):
            for key, rows in self.responses.items():
                if key in cypher:
                    return rows
            return []
        def close(self):
            pass

    fake = _SubFake({
        "MATCH (c:Concept) WHERE": [
            {"id": "concept:c1", "title": "C1", "domain": "d", "sync_seq": 1}],
        "MATCH (e:Episode) WHERE": [
            {"id": "episode:e1", "title": "E1", "domain": "d", "sync_seq": 2}],
        "MATCH (a:Episode)-[r:ABOUT]->(b:Concept)": [
            {"id": "episode:e1", "rel": "ABOUT", "target": "concept:c1"},
            {"id": "episode:ghost", "rel": "ABOUT", "target": "concept:c1"}],
    })
    out = sync.export_delta(owner=OWNER, since=0, domains=["d"], store=fake)
    assert out["executed"]
    assert {"from": "episode:e1", "to": "concept:c1", "type": "about"} in out["edges"]
    assert all(e["from"] != "episode:ghost" for e in out["edges"])


def test_edge_signal_drops_alter_defaults_but_keeps_authored_zero():
    assert sync._edge_signal({"rel": "RELATED_TO", "evidence": "", "confidence": 0.0}) == {}
    assert sync._edge_signal({"rel": "ATTACHES_TO", "evidence": "why",
                              "confidence": 0.4}) == {"evidence": "why", "confidence": 0.4}
    assert sync._edge_signal({"rel": "RETURNS_TO", "evidence": "back",
                              "confidence": 0.0}) == {"evidence": "back", "confidence": 0.0}
    assert sync._edge_signal({"rel": "ABOUT", "evidence": None, "confidence": None}) == {}
    for pair in sync._EXTRA_EDGE_PAIRS:
        for rels in sync._extra_rel_groups(pair):
            plan = sync._extra_edges_plan(["x"], owner=OWNER, pair=pair, rels=rels)
            assert f"-[r:{'|'.join(rels)}]->" in plan.cypher
    assert "r.evidence AS evidence" in sync._record_edges_plan(
        ["x"], owner=OWNER, pair=("Concept", "concept_id")).cypher


def test_edge_tombstone_plan_scopes_owner_and_rels():
    p = sync._edge_tombstones_delta_plan(owner=OWNER, since=0)
    assert "t.owner_id = $owner" in p.cypher
    assert "ABOUT" in p.cypher and "RELATED_TO" in p.cypher
    assert "since" not in p.params
    p5 = sync._edge_tombstones_delta_plan(owner=OWNER, since=5)
    assert "t.sync_seq > $since" in p5.cypher and p5.params["since"] == 5


class _SubFake:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []
    def run(self, cypher, params=None):
        self.calls.append((cypher, dict(params or {})))
        for key, rows in self.responses.items():
            if key in cypher:
                return rows
        return []
    def close(self):
        pass


def test_export_carries_edge_tombstones_and_advances_cursor():
    fake = _SubFake({
        "MATCH (t:_EdgeTombstone)": [
            {"src": "concept:a", "rel": "RELATED_TO", "dst": "concept:b",
             "deleted_at": "2026-07-19T00:00:00.000Z", "sync_seq": 7}],
    })
    out = sync.export_delta(owner=OWNER, since=0, domains=["d"], store=fake)
    assert out["executed"]
    assert out["edge_tombstones"] == [
        {"src": "concept:a", "rel": "RELATED_TO", "dst": "concept:b",
         "deleted_at": "2026-07-19T00:00:00.000Z", "_seq": 7}]
    assert out["next_cursor"] == 7
    assert out["counts"]["edge_tombstones"] == 1


def test_chunks_carry_edge_tombstones_once():
    ch = sync.chunk_bundle({"nodes": [_node(0)], "edges": [],
                            "edge_tombstones": [{"src": "a", "rel": "ABOUT", "dst": "b"}]})
    assert ch[0]["edge_tombstones"] == [{"src": "a", "rel": "ABOUT", "dst": "b"}]
    only = sync.chunk_bundle({"nodes": [], "edges": [],
                              "edge_tombstones": [{"src": "a", "rel": "ABOUT", "dst": "b"}]})
    assert len(only) == 1 and only[0]["edge_tombstones"]


def test_apply_deletes_edge_and_repropagates():
    fake = _SubFake({"RETURN count(r) AS c": [{"c": 1}]})
    out = sync.apply_delta(owner=OWNER, bundle={
        "nodes": [], "edges": [],
        "edge_tombstones": [{"src": "concept:a", "rel": "RELATED_TO",
                             "dst": "concept:b", "deleted_at": "2026-07-19T00:00:00.000Z"}],
    }, store=fake)
    assert out["edges_deleted"] == 2
    et = [(c, p) for c, p in fake.calls if "MERGE (t:_EdgeTombstone" in c]
    assert et, "재전파용 자기 표식이 기록돼야 한다"
    assert et[0][1]["da"] == "2026-07-19T00:00:00.000Z"


def test_apply_edge_tombstone_scopes_owner():
    fake = _SubFake({"RETURN count(r) AS c": [{"c": 1}]})
    sync.apply_delta(owner=OWNER, bundle={
        "nodes": [], "edges": [],
        "edge_tombstones": [{"src": "concept:a", "rel": "RELATED_TO",
                             "dst": "concept:b", "deleted_at": "2026-07-19T00:00:00.000Z"}],
    }, store=fake)
    reads = [(c, p) for c, p in fake.calls if "RETURN count(r)" in c]
    deletes = [(c, p) for c, p in fake.calls if "DELETE r" in c]
    assert reads and deletes
    for cypher, params in reads + deletes:
        assert "a.owner_id = $owner" in cypher and "b.owner_id = $owner" in cypher
        assert params["owner"] == OWNER


class _MetaFake(_SubFake):
    def __init__(self, responses=None):
        super().__init__(responses)
        self.meta = {}

    def run(self, cypher, params=None):
        p = dict(params or {})
        if "MERGE (m:_SyncMeta {key: $k})" in cypher:
            self.calls.append((cypher, p))
            self.meta[p["k"]] = p["v"]
            return []
        if "MATCH (m:_SyncMeta) WHERE m.key = $k " in cypher:
            self.calls.append((cypher, p))
            return [{"v": self.meta[p["k"]]}] if p["k"] in self.meta else []
        return super().run(cypher, params)


def test_apply_node_tombstone_scopes_owner_and_bounds_future_deleted_at(monkeypatch):
    now = 1_800_000_000_000
    monkeypatch.setattr(sync.revstamp, "_wall_ms", lambda: now)
    sent = sync.revstamp._fmt(now + 4 * 60 * 1000)
    far = _SubFake({"RETURN x.updated_at AS ua": [{"ua": "2020-01-01T00:00:00.000Z"}]})
    refused = sync.apply_delta(owner=OWNER, bundle={
        "nodes": [], "edges": [],
        "tombstones": [{"node_id": "concept:victim", "label": "Concept",
                        "deleted_at": "2099-01-01T00:00:00.000Z"}],
    }, store=far)
    assert refused["deleted"] == 0 and refused["clock_skew"] == ["concept:victim"], refused
    assert not [c for c, _ in far.calls if "DETACH DELETE x" in c or "MERGE (t:_Tombstone" in c]
    fake = _MetaFake({"RETURN x.updated_at AS ua": [{"ua": "2020-01-01T00:00:00.000Z"}]})
    out = sync.apply_delta(owner=OWNER, bundle={
        "nodes": [], "edges": [],
        "tombstones": [{"node_id": "concept:victim", "label": "Concept", "deleted_at": sent}],
    }, store=fake)
    assert out["deleted"] == 1
    checks = [(c, p) for c, p in fake.calls if "RETURN x.updated_at AS ua" in c]
    deletes = [(c, p) for c, p in fake.calls if "DETACH DELETE x" in c]
    assert checks and deletes
    for cypher, params in checks + deletes:
        assert "x.owner_id = $owner" in cypher
        assert params["owner"] == OWNER
    tomb = [(c, p) for c, p in fake.calls if "MERGE (t:_Tombstone" in c]
    assert tomb, "재전파용 자기 tombstone 이 기록돼야 한다"
    assert tomb[0][1]["da"] == sent, "스큐 안의 삭제는 보낸 시각 그대로 적는다(스토어마다 같은 시각)"
    assert sync.revstamp.hlc_now(fake) > sent, "받는 쪽 시계가 그 삭제 시각을 따라간다"
    held = _MetaFake({"RETURN x.updated_at AS ua": [{"ua": "2020-01-01T00:00:00.000Z"}]})
    beyond = sync.revstamp._fmt(now + 24 * 60 * 60 * 1000)
    out = sync.apply_delta(owner=OWNER, trusted_sender=True, bundle={
        "nodes": [], "edges": [], "clock": sync.revstamp._fmt(now),
        "tombstones": [{"node_id": "concept:victim", "label": "Concept", "deleted_at": beyond}],
    }, store=held)
    tomb = [(c, p) for c, p in held.calls if "MERGE (t:_Tombstone" in c]
    assert out["deleted"] == 1 and tomb and tomb[0][1]["da"] < sent, out
    assert sync.revstamp.hlc_now(held) < sent, "따라가지 않은 먼 삭제는 시계를 밀지 않는다"


def test_apply_stamp_loop_scopes_owner():
    fake = _SubFake()
    sync.apply_delta(owner=OWNER, bundle={
        "nodes": [_node(0)], "edges": [],
    }, store=fake)
    stamps = [(c, p) for c, p in fake.calls
              if "SET x.updated_at = $ua, x.rev = $rev, x.sync_seq = $seq" in c]
    assert stamps, "노드가 있으면 스탬프 루프가 최소 한 번 돌아야 한다"
    for cypher, params in stamps:
        assert "AND x.owner_id = $owner" in cypher
        assert params["owner"] == OWNER


def _n(ua: str, rev: int) -> dict:
    return {"id": "concept:x", "type": "concept", "_updated_at": ua, "_rev": rev}


def test_node_tiebreak_updated_at_then_rev_then_id():
    from api import syncmerge
    older, newer = "2026-01-01T00:00:00.000Z", "2026-06-01T00:00:00.000Z"
    assert syncmerge.node_remote_newer(1, older, 2, newer, "c:x") is True
    assert syncmerge.node_remote_newer(2, newer, 1, older, "c:x") is False
    assert syncmerge.node_remote_newer(1, newer, 2, newer, "c:x") is True
    assert syncmerge.node_remote_newer(2, newer, 2, newer, "c:x") is False


def _node(i: int, pad: int = 0) -> dict:
    return {"id": f"concept:{i}", "type": "concept", "title": "x" * pad, "_seq": i}


def test_chunks_are_self_contained_for_edges():
    nodes = [_node(i, pad=200) for i in range(6)]
    edges = [{"from": "concept:0", "to": "concept:5", "type": "relates_to"}]
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": edges}, limit=600)
    assert len(chunks) > 1
    for ch in chunks:
        have = {n["id"] for n in ch["nodes"]}
        for e in ch["edges"]:
            assert e["from"] in have and e["to"] in have, "엣지 끝점이 청크에 없다"
    carried = [e for ch in chunks for e in ch["edges"]]
    assert carried == edges


def test_small_bundle_stays_single_chunk():
    nodes = [_node(i) for i in range(3)]
    edges = [{"from": "concept:0", "to": "concept:1", "type": "relates_to"}]
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": edges})
    assert len(chunks) == 1
    assert len(chunks[0]["nodes"]) == 3 and chunks[0]["edges"] == edges


def test_chunking_carries_tombstones():
    tombs = [{"node_id": "concept:x", "label": "Concept", "deleted_at": "2026", "_seq": 3}]
    ch = sync.chunk_bundle({"nodes": [_node(0)], "edges": [], "tombstones": tombs})
    assert ch[0]["tombstones"] == tombs
    ch2 = sync.chunk_bundle({"nodes": [], "edges": [], "tombstones": tombs})
    assert len(ch2) == 1 and ch2[0]["tombstones"] == tombs
    assert sync.chunk_bundle({"nodes": [], "edges": [], "tombstones": []}) == []


def test_tombstone_plan_scopes_owner_and_synced_labels():
    p = sync._tombstones_delta_plan(owner="user:a", since=0)
    assert "t.owner_id = $owner" in p.cypher
    assert "t.label IN $labels" in p.cypher
    assert p.params["labels"] == ["Concept", "Episode", "Decision", "Record"]
    assert "sync_seq >" not in p.cypher
    p1 = sync._tombstones_delta_plan(owner="user:a", since=7)
    assert "t.sync_seq > $since" in p1.cypher and p1.params["since"] == 7


def test_selected_domains_roundtrip_and_normalize():
    class _Mem:
        def __init__(self):
            self.kv = {}

        def run(self, cypher, params=None):
            p = params or {}
            if cypher.startswith("MERGE (m:_SyncMeta"):
                self.kv[p["k"]] = p["v"]
                return []
            return [{"v": self.kv.get(p.get("k"), "")}]

    m = _Mem()
    assert sync.get_selected_domains(m) == []
    assert sync.set_selected_domains(m, ["b", "a", "a", " "]) == ["a", "b"]
    assert sync.get_selected_domains(m) == ["a", "b"]


def test_delta_plans_carry_the_two_time_columns():
    c = sync._concepts_delta_plan(owner=OWNER, domains=["d"], since=0)
    assert "c.created AS created" in c.cypher
    assert "c.content_time AS content_time" in c.cypher
    d = sync._decisions_delta_plan(owner=OWNER, domains=["d"], since=0)
    assert "d.created AS created" in d.cypher
    assert "content_time" not in d.cypher
    e = sync._episodes_delta_plan(owner=OWNER, domains=["d"], since=0)
    assert "created" not in e.cypher and "content_time" not in e.cypher


def test_bundle_carries_birth_as_a_stamp_and_content_time_as_a_field():
    n = sync._node_from_concept({"id": "concept:a", "title": "A", "domain": "d",
                                 "created": "2020-01-01T00:00:00.000Z",
                                 "content_time": "1905", "rev": 2,
                                 "updated_at": "u", "sync_seq": 3})
    assert n["_created"] == "2020-01-01T00:00:00.000Z"
    assert n["content_time"] == "1905"
    assert "created" not in n
    assert sync._node_from_decision({"id": "decision:a", "created": "x"})["_created"] == "x"
    assert "content_time" in sync.SYNC_FIELDS["Concept"]
    assert "content_time" not in sync.SYNC_FIELDS["Episode"]
    assert "content_time" not in sync.SYNC_FIELDS["Decision"]


def test_birth_reconciles_to_the_earliest_and_never_leaves_the_owner():
    class _Rec:
        def __init__(self):
            self.stmts = []

        def run(self, cypher, params=None):
            self.stmts.append((cypher, params or {}))
            return []

    s = _Rec()
    sync._reconcile_birth(s, "Concept", "concept_id", "concept:a", "2020-01-01", OWNER)
    cy, pa = s.stmts[0]
    assert "x.owner_id = $owner" in cy
    assert "x.created IS NULL" in cy
    assert "x.created > $born" in cy
    assert pa["born"] == "2020-01-01" and pa["owner"] == OWNER

    s2 = _Rec()
    sync._reconcile_birth(s2, "Concept", "concept_id", "concept:a", "", OWNER)
    assert s2.stmts == []
    s3 = _Rec()
    sync._reconcile_birth(s3, "Episode", "episode_id", "episode:a", "2020-01-01", OWNER)
    assert s3.stmts == []


def test_gc_tombstones_deletes_past_horizon_for_all_three_labels():
    fake = _SubFake({"RETURN count(t) AS c": [{"c": 3}]})
    n = sync.gc_tombstones(fake, keep_days=90, now_ms=1_700_000_000_000)
    assert n == 9
    dels = [c for c, _ in fake.calls if "DELETE t" in c]
    assert any("_Tombstone" in c for c in dels)
    assert any("_EdgeTombstone" in c for c in dels)
    assert any("_DocTombstone" in c for c in dels)
    cy, pa = fake.calls[0]
    assert "t.deleted_at <> ''" in cy
    assert pa["c"] == sync.revstamp._fmt(1_700_000_000_000 - 90 * 86400 * 1000)
