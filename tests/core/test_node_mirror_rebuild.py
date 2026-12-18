# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest

from api import node_mirror
from api import server as sv
from api import encoder_client as ec
from api.server import VincApp
from store.embedded_schema import SCHEMA_VERSION

try:
    import ladybug                          # noqa: F401
    _DRIVER = True
except Exception:
    _DRIVER = None

DIM = 4


def _vec(*xs):
    v = list(xs) + [0.0] * (DIM - len(xs))
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


class Text(unittest.TestCase):
    def test_the_title_comes_first(self):
        self.assertEqual(node_mirror.mirror_text("Alpha", "a one liner"),
                         "Alpha. a one liner")

    def test_a_bare_title_keeps_no_trailing_dot(self):
        self.assertEqual(node_mirror.mirror_text("Alpha", ""), "Alpha")

    def test_the_extra_is_clipped(self):
        out = node_mirror.mirror_text("A", "x" * (node_mirror.EXTRA_CHARS + 50))
        self.assertEqual(len(out), node_mirror.EXTRA_CHARS + 3)

    def test_an_episode_keeps_a_longer_extra_than_other_kinds(self):
        long = "x" * 900
        self.assertEqual(len(node_mirror.mirror_text("A", long, "episode")), 600 + 3)
        for kind in ("concept", "record", "decision", ""):
            self.assertEqual(len(node_mirror.mirror_text("A", long, kind)),
                             node_mirror.EXTRA_CHARS + 3)

    def test_freshness_check_uses_the_episode_length(self):
        from store import node_mirror_state as st
        summary = "w " * 400
        text = st.mirror_text("T", st.extra_text("episode", summary), "episode")
        hit = {"id": "e1", "kind": "episode", "text": text}
        row = {"id": "e1", "title": "T", "extra": summary}
        kept, state = st.validate(lambda *_a, **_k: [row], [hit], owner="o")
        self.assertEqual((len(kept), state["stale_candidates"]), (1, 0))


class _FakeStore:

    driver_name = "fake"
    scoped_chunk_search = True

    def __init__(self, nodes, index_works=True):
        self._nodes = nodes
        self.mirror: list[dict] = []
        self.reader_open = 0
        self._index_works = index_works

    def reader_view(self):
        self.reader_open += 1
        return _FakeReader(self)

    def node_vector_search(self, embedding, top_k, *, owner=None, use_index=False):
        if not self._index_works:
            return []
        return [{"id": m["node_id"]} for m in self.mirror
                if owner is None or m["owner_id"] == owner][:top_k]

    def run(self, query, params=None):
        params = params or {}
        if query.startswith("MATCH (c:"):
            label = query.split("MATCH (c:", 1)[1].split(")", 1)[0]
            owner = params.get("o")
            return [{"id": n["id"], "title": n["title"], "owner": n["owner"],
                     "extra": n.get("extra") or ""}
                    for n in self._nodes
                    if n["label"] == label and (owner is None or n["owner"] == owner)]
        if query.startswith("MATCH (n:NodeVec)") and "RETURN n.embedding" in query:
            return [{"e": m["embedding"]} for m in self.mirror][:1]
        if query.startswith("MATCH (n:NodeVec)") and "RETURN n.vec_id" in query:
            o = params.get("o")
            return [{"v": m["vec_id"], "t": m.get("text", ""), "m": m["model"],
                     "r": m.get("runtime", "")}
                    for m in self.mirror if o is None or m["owner_id"] == o]
        if query.startswith("MATCH (n:NodeVec)") and "n.vec_id IN $v" in query:
            gone = set(params["v"])
            self.mirror = [m for m in self.mirror if m["vec_id"] not in gone]
            return []
        if query.startswith("MATCH (n:NodeVec)"):
            keep = set(params.get("o") or [])
            self.mirror = [m for m in self.mirror if m["owner_id"] not in keep]
            return []
        if query.startswith("UNWIND $rows"):
            for r in params["rows"]:
                if any(m["vec_id"] == r["vid"] for m in self.mirror):
                    raise RuntimeError(
                        f"Found duplicated primary key value {r['vid']}")
                self.mirror.append({"vec_id": r["vid"], "node_id": r["id"],
                                    "owner_id": r["owner"], "title": r["title"],
                                    "text": r["text"], "runtime": params["runtime"],
                                    "model": params["m"], "embedding": r["emb"]})
            return []
        return []



    def close(self):
        pass


class _FakeReader:

    def __init__(self, backend):
        self._b = backend
        self.closed = False

    def run(self, query, params=None):
        return self._b.run(query, params)

    def node_vector_search(self, embedding, top_k, *, owner=None, use_index=False):
        return self._b.node_vector_search(embedding, top_k, owner=owner, use_index=use_index)

    def close(self):
        self.closed = True
        self._b.reader_open -= 1


def _nodes():
    return [{"label": "Concept", "id": "concept:a", "title": "Alpha",
             "owner": "user:mine", "extra": "one liner"},
            {"label": "Record", "id": "record:b", "title": "Bravo",
             "owner": "user:mine"},
            {"label": "Concept", "id": "concept:c", "title": "Charlie",
             "owner": "user:theirs"}]


class Collect(unittest.TestCase):
    def test_an_owner_scope_is_actually_applied(self):
        rows, _ = node_mirror.collect(_FakeStore(_nodes()), "user:mine")
        self.assertEqual(sorted(r["id"] for r in rows), ["concept:a", "record:b"])

    def test_no_owner_means_every_owner(self):
        rows, _ = node_mirror.collect(_FakeStore(_nodes()), None)
        self.assertEqual(len(rows), 3)

    def test_every_row_carries_its_owner(self):
        rows, _ = node_mirror.collect(_FakeStore(_nodes()), None)
        self.assertEqual({r["owner"] for r in rows}, {"user:mine", "user:theirs"})

    def test_the_same_id_in_two_spaces_is_not_a_collision(self):
        both = _nodes() + [{"label": "Concept", "id": "concept:a", "title": "Alpha",
                            "owner": "user:theirs", "extra": "one liner"}]
        rows, collisions = node_mirror.collect(_FakeStore(both), None)
        self.assertEqual(collisions, [])
        self.assertEqual(sorted(r["owner"] for r in rows if r["id"] == "concept:a"),
                         ["user:mine", "user:theirs"])

    def test_one_id_living_in_two_tables_inside_one_space_is_a_collision(self):
        dupe = _nodes() + [{"label": "Decision", "id": "concept:a", "title": "Alpha dup",
                            "owner": "user:mine"}]
        rows, collisions = node_mirror.collect(_FakeStore(dupe), None)
        self.assertEqual(len(rows), 3, "겹친 것 하나가 나머지를 데려가면 안 된다")
        self.assertEqual(collisions, [{"id": "concept:a", "owner": "user:mine",
                                       "kept": "concept", "dropped": "decision"}])

    def test_a_clean_graph_reports_no_collision(self):
        self.assertEqual(node_mirror.collect(_FakeStore(_nodes()), None)[1], [])

    def test_the_search_surface_is_the_title_plus_the_one_liner(self):
        rows, _ = node_mirror.collect(_FakeStore(_nodes()), "user:mine")
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id["concept:a"]["text"], "Alpha. one liner")
        self.assertEqual(by_id["concept:a"]["title"], "Alpha")
        self.assertEqual(by_id["record:b"]["text"], "Bravo")

    def test_a_record_and_a_decision_carry_their_own_body(self):
        nodes = [{"label": "Record", "id": "record:r", "title": "Hub restart measured",
                  "owner": "user:mine",
                  "extra": '{"subject_path": "vinc:api/server.py", "note": "restart took 26 s"}'},
                 {"label": "Decision", "id": "decision:d", "title": "Keep one replica",
                  "owner": "user:mine",
                  "extra": '{"measured_ref": "main 1234567890abcdef", "why": "two replicas share one SMB file"}'}]
        rows, _ = node_mirror.collect(_FakeStore(nodes), "user:mine")
        by_id = {r["id"]: r["text"] for r in rows}
        self.assertEqual(by_id["record:r"], "Hub restart measured. restart took 26 s")
        self.assertEqual(by_id["decision:d"], "Keep one replica. two replicas share one SMB file")


class PropsBody(unittest.TestCase):

    def setUp(self):
        from store.node_mirror_state import props_body
        self.body = props_body

    def test_the_named_body_keys_come_first(self):
        self.assertEqual(self.body({"why": "a much longer reason than the note", "note": "n"}), "n")

    def test_otherwise_the_longest_text_value(self):
        self.assertEqual(self.body({"why": "short reason here", "ruling": "the longer ruling text wins"}),
                         "the longer ruling text wins")

    def test_addresses_and_markers_are_never_the_body(self):
        self.assertEqual(self.body({"subject_path": "vinc:api/a-very-long-path/that/is/long.py",
                                    "measured_ref": "main abcdef1234567890 at the hub"}), "")

    def test_bad_or_empty_props_give_no_body(self):
        for raw in (None, "", "not json", "[1, 2]", {"note": "   "}, {"why": "too short"}):
            self.assertEqual(self.body(raw), "", raw)

    def test_collection_and_validation_build_the_same_text(self):
        from store.node_mirror_state import validate
        props = '{"note": "restart took 26 s"}'
        text = node_mirror.mirror_text("Hub restart", node_mirror.extra_text("record", props))
        hits = [{"id": "record:r", "kind": "record", "text": text}]

        def run(cypher, params):
            return [{"id": "record:r", "title": "Hub restart", "extra": props}] if "Record" in cypher else []

        kept, state = validate(run, hits, owner="user:mine")
        self.assertEqual(state["stale_candidates"], 0)
        self.assertEqual([h["id"] for h in kept], ["record:r"])


class Replace(unittest.TestCase):
    def rows(self, *owners):
        return [{"id": f"n{i}", "kind": "concept", "owner": o, "title": f"t{i}",
                 "text": f"t{i}", "emb": _vec(1, 0)} for i, o in enumerate(owners)]


    def test_it_only_clears_the_owners_it_is_replacing(self):
        s = _FakeStore([])
        s.mirror = [{"vec_id": "user:theirs#old", "node_id": "old",
                     "owner_id": "user:theirs", "title": "x",
                     "model": "e5", "embedding": _vec(1, 0)}]
        node_mirror.replace(s, self.rows("user:mine"), "e5")
        self.assertEqual({m["owner_id"] for m in s.mirror},
                         {"user:mine", "user:theirs"})

    def test_the_old_rows_of_that_owner_are_gone(self):
        s = _FakeStore([])
        s.mirror = [{"vec_id": "user:mine#stale", "node_id": "stale",
                     "owner_id": "user:mine", "title": "x",
                     "model": "e5", "embedding": _vec(1, 0)}]
        node_mirror.replace(s, self.rows("user:mine"), "e5")
        self.assertNotIn("stale", [m["node_id"] for m in s.mirror])

    def test_it_reports_when_the_index_did_not_come_back(self):
        s = _FakeStore([], index_works=False)
        self.assertFalse(node_mirror.replace(s, self.rows("user:mine"), "e5")["index_ok"])


    def test_a_healthy_rebuild_says_the_index_answers(self):
        s = _FakeStore([])
        self.assertTrue(node_mirror.replace(s, self.rows("user:mine"), "e5")["index_ok"])

    def test_a_long_list_still_lands_whole(self):
        s = _FakeStore([])
        rows = self.rows(*(["user:mine"] * (node_mirror.INSERT_BATCH * 2 + 7)))
        node_mirror.replace(s, rows, "e5")
        self.assertEqual(len(s.mirror), len(rows))


class RebuildRoute(unittest.TestCase):

    def setUp(self):
        self.store = _FakeStore(_nodes())
        self.app = VincApp(store=self.store)
        self._prev = os.environ.get("VINC_EMBED_ENCODE")
        os.environ["VINC_EMBED_ENCODE"] = "http://encoder.invalid"
        self._real_post = ec._encode_post
        self.calls: list[tuple] = []

        def fake_post(url, texts, kind, timeout):
            self.calls.append((url, tuple(texts), kind, self.store.reader_open))
            ec._ENCODER_RESPONSE_RUNTIME.set("test-runtime")
            ec._ENCODER_RESPONSE_INSTANCE.set("test-instance")
            return [_vec(1, 0)] * len(texts)
        ec._encode_post = fake_post

    def tearDown(self):
        ec._encode_post = self._real_post
        os.environ.pop("VINC_EMBED_ENCODE", None)
        if self._prev is not None:
            os.environ["VINC_EMBED_ENCODE"] = self._prev

    def test_it_fills_every_owner_and_builds_the_index(self):
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual(code, 200)
        self.assertEqual(res["rows"], 3)
        self.assertEqual(sorted(res["owners"]), ["user:mine", "user:theirs"])

    def test_local_encoder_restart_aborts_before_mirror_swap(self):
        saved_batch = node_mirror._MIRROR_BATCH
        node_mirror._MIRROR_BATCH = 1
        calls = 0

        def restarting_post(url, texts, kind, timeout):
            nonlocal calls
            calls += 1
            ec._ENCODER_RESPONSE_RUNTIME.set("same-runtime")
            ec._ENCODER_RESPONSE_INSTANCE.set("before" if calls == 1 else "after")
            return [_vec(1, 0)] * len(texts)

        ec._encode_post = restarting_post
        try:
            code, res = self.app.write_node_mirror_rebuild({})
        finally:
            node_mirror._MIRROR_BATCH = saved_batch
        self.assertEqual(code, 502)
        self.assertIn("instance changed", res["error"])
        self.assertEqual(self.store.mirror, [])

    def test_an_owner_can_be_named(self):
        code, res = self.app.write_node_mirror_rebuild({"owner": "user:mine"})
        self.assertEqual((code, res["rows"]), (200, 2))

    def test_the_passages_are_encoded_as_passages(self):
        self.app.write_node_mirror_rebuild({})
        self.assertTrue(self.calls)
        self.assertEqual({c[2] for c in self.calls}, {"passage"})

    def test_the_reader_is_closed_before_the_encoding_starts(self):
        self.app.write_node_mirror_rebuild({})
        self.assertTrue(self.calls)
        self.assertEqual([c[3] for c in self.calls], [0] * len(self.calls),
                         "인코딩 중에 리더 뷰가 열려 있었다")
        self.assertEqual(self.store.reader_open, 0, "리더 뷰가 새어 나갔다")

    def test_the_result_names_the_colliding_ids(self):
        self.app = VincApp(store=_FakeStore(_nodes() + [
            {"label": "Decision", "id": "concept:a", "title": "dup",
             "owner": "user:mine"}]))
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual((code, res["rows"]), (200, 3))
        self.assertEqual(res["id_collision_count"], 1)
        self.assertEqual(res["id_collisions"][0]["id"], "concept:a")

    def test_a_multi_space_graph_rebuilds_whole(self):
        self.app = VincApp(store=_FakeStore(_nodes() + [
            {"label": "Concept", "id": "concept:a", "title": "Alpha",
             "owner": "user:theirs", "extra": "one liner"}]))
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual((code, res["rows"]), (200, 4))
        self.assertEqual(res["id_collision_count"], 0)

    def test_the_result_says_whether_the_index_answers(self):
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual(code, 200)
        self.assertTrue(res["index_ok"])
        self.app = VincApp(store=_FakeStore(_nodes(), index_works=False))
        self.assertFalse(self.app.write_node_mirror_rebuild({})[1]["index_ok"])

    def test_no_encoder_is_a_refusal_not_a_silent_skip(self):
        os.environ.pop("VINC_EMBED_ENCODE", None)
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual(code, 503)
        self.assertFalse(res["executed"])

    def test_a_short_encoder_reply_aborts_before_touching_the_mirror(self):
        ec._encode_post = lambda url, texts, kind, timeout: [_vec(1, 0)]
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual(code, 502)
        self.assertEqual(self.store.mirror, [])

    def test_an_empty_graph_is_not_an_error(self):
        self.app = VincApp(store=_FakeStore([]))
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual((code, res["rows"]), (200, 0))

    def test_two_rebuilds_do_not_overlap(self):
        self.app._mirror_lock.acquire()
        try:
            code, res = self.app.write_node_mirror_rebuild({})
        finally:
            self.app._mirror_lock.release()
        self.assertEqual(code, 409)

    def test_the_lock_is_released_when_it_fails(self):
        ec._encode_post = lambda url, texts, kind, timeout: []
        self.app.write_node_mirror_rebuild({})
        self.assertTrue(self.app._mirror_lock.acquire(blocking=False))
        self.app._mirror_lock.release()

    def test_the_route_is_registered(self):
        h = sv._Handler.__new__(sv._Handler)
        h.server = type("S", (), {"app": self.app})()
        self.assertEqual(h._route_post("/node-mirror/rebuild", {})[0], 200)
        self.assertEqual(h._route_post("/node-mirror/nope", {})[0], 404)


class RebuildReuse(unittest.TestCase):

    def setUp(self):
        self.nodes = _nodes()
        self.store = _FakeStore(self.nodes)
        self.app = VincApp(store=self.store)
        self._saved = (ec._encode_post, ec._ENCODER_RUNTIME, ec._ENCODER_BUILD,
                       sv.docstore.embed_model_state, os.environ.get("VINC_EMBED_ENCODE"))
        self._saved_model = os.environ.pop("VINC_EMBED_MODEL", None)
        os.environ["VINC_EMBED_ENCODE"] = "http://encoder.invalid"
        ec._ENCODER_RUNTIME, ec._ENCODER_BUILD = "rt", "b1"
        sv.docstore.embed_model_state = lambda _s: {"stored": "bge"}
        self.encoded: list[str] = []

        def fake_post(url, texts, kind, timeout):
            self.encoded.extend(texts)
            ec._ENCODER_RESPONSE_RUNTIME.set(ec._ENCODER_RUNTIME)
            ec._ENCODER_RESPONSE_INSTANCE.set("i")
            return [_vec(1, 0)] * len(texts)
        ec._encode_post = fake_post

    def tearDown(self):
        (ec._encode_post, ec._ENCODER_RUNTIME, ec._ENCODER_BUILD,
         sv.docstore.embed_model_state, prev) = self._saved
        os.environ.pop("VINC_EMBED_ENCODE", None)
        if prev is not None:
            os.environ["VINC_EMBED_ENCODE"] = prev
        os.environ.pop("VINC_EMBED_MODEL", None)
        if self._saved_model is not None:
            os.environ["VINC_EMBED_MODEL"] = self._saved_model

    def rebuild(self):
        self.encoded.clear()
        code, res = self.app.write_node_mirror_rebuild({})
        self.assertEqual(code, 200)
        return res

    def test_a_second_rebuild_with_nothing_changed_touches_nothing(self):
        self.assertEqual(self.rebuild()["encoded"], 3)
        res = self.rebuild()
        self.assertTrue(res["unchanged"])
        self.assertEqual(self.encoded, [])

    def test_a_renamed_node_is_the_only_one_encoded(self):
        self.rebuild()
        self.nodes[1]["title"] = "Bravo two"
        res = self.rebuild()
        self.assertEqual((res["encoded"], res["removed"]), (1, 1))
        self.assertEqual(self.encoded, ["Bravo two"])
        self.assertEqual(sorted(m["text"] for m in self.store.mirror),
                         ["Alpha. one liner", "Bravo two", "Charlie"])

    def test_a_deleted_node_leaves_the_mirror(self):
        self.rebuild()
        del self.nodes[1]
        res = self.rebuild()
        self.assertEqual((res["encoded"], res["removed"]), (0, 1))
        self.assertEqual(sorted(m["node_id"] for m in self.store.mirror),
                         ["concept:a", "concept:c"])
        self.assertTrue(res["index_ok"])

    def test_a_new_runtime_encodes_everything_again(self):
        self.rebuild()
        ec._ENCODER_RUNTIME = "rt2"
        self.assertEqual(self.rebuild()["encoded"], 3)
        self.assertEqual({m["runtime"] for m in self.store.mirror}, {"rt2"})

    def test_the_encoders_model_labels_the_mirror_while_the_stored_key_is_still_the_previous_one(self):
        self.rebuild()
        os.environ["VINC_EMBED_MODEL"] = "bge-ko"
        res = self.rebuild()
        self.assertEqual(res["encoded"], 3)
        self.assertEqual({m["model"] for m in self.store.mirror}, {"bge-ko"})
        self.assertTrue(self.rebuild()["unchanged"])

    def test_without_a_build_id_it_rebuilds_whole_as_before(self):
        self.rebuild()
        ec._ENCODER_BUILD = ""
        self.assertEqual(self.rebuild()["encoded"], 3)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class RealStore(unittest.TestCase):

    OWNER = "user:mirror-e2e"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from api import fragment as frag
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=DIM)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:alpha", "type": "concept", "title": "Alpha",
             "one_liner": "the first letter"},
            {"id": "record:bravo", "type": "record", "title": "Bravo"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_a_rebuild_leaves_a_mirror_you_can_search(self):
        rows, _ = node_mirror.collect(self.store, self.OWNER)
        self.assertEqual(sorted(r["id"] for r in rows),
                         ["concept:alpha", "record:bravo"])
        for i, r in enumerate(rows):
            r["emb"] = _vec(1, 0) if r["id"] == "concept:alpha" else _vec(0, 1)
        node_mirror.replace(self.store, rows, "test")
        hits = self.store.node_vector_search(_vec(1, 0), 5, owner=self.OWNER)
        self.assertEqual(hits[0]["id"], "concept:alpha")
        self.assertEqual(hits[0]["title"], "Alpha")

    def test_an_incremental_swap_keeps_unchanged_rows_and_the_index(self):
        from array import array
        rows, _ = node_mirror.collect(self.store, self.OWNER)
        for r in rows:
            r["emb"] = array("f", _vec(1, 0) if r["id"] == "concept:alpha" else _vec(0, 1))
        node_mirror.replace(self.store, rows, "test", "rt")
        have = node_mirror.existing(self.store, self.OWNER)
        self.assertEqual(len(have), 2)
        self.assertEqual(node_mirror.plan(rows, have, "test", "rt"), ([], []))
        self.assertTrue(node_mirror.index_answers(self.store))

        bravo = next(r for r in rows if r["id"] == "record:bravo")
        bravo["text"] = "Bravo renamed"
        todo, stale = node_mirror.plan(rows, have, "test", "rt")
        self.assertEqual([r["id"] for r in todo], ["record:bravo"])
        res = node_mirror.replace(self.store, todo, "test", "rt", stale=stale)
        self.assertTrue(res["index_ok"])
        texts = sorted(t for t, _m, _r in node_mirror.existing(self.store, self.OWNER).values())
        self.assertEqual(texts, ["Alpha. the first letter", "Bravo renamed"])
        hits = self.store.node_vector_search(_vec(1, 0), 1, owner=self.OWNER)
        self.assertEqual(hits[0]["id"], "concept:alpha", "안 바뀐 행의 벡터가 사라졌다")

    def test_runtime_stamp_detects_legacy_and_mixed_vectors(self):
        from api import query as q
        rows, _ = node_mirror.collect(self.store, self.OWNER)
        for row in rows:
            row["emb"] = _vec(1, 0)
        node_mirror.replace(self.store, rows, "test", "ort=1.30.0;tok=0.23.2;np=2.5.3")
        self.assertEqual(q._encoder_runtime_warning(
            self.store, self.OWNER, "ort=1.30.0;tok=0.23.2;np=2.5.3"), "")
        other = {**rows[0], "id": "concept:other", "owner": "user:other"}
        node_mirror.replace(self.store, [other], "test", "ort=1.29.0;tok=0.23.2;np=2.5.3")
        self.assertEqual(q._encoder_runtime_warning(
            self.store, self.OWNER, "ort=1.30.0;tok=0.23.2;np=2.5.3"), "")
        self.assertIn("mismatch", q._encoder_runtime_warning(
            self.store, self.OWNER, "ort=1.29.0;tok=0.23.2;np=2.5.3"))
        self.store.run("MATCH (n:NodeVec) WHERE n.node_id = 'record:bravo' "
                       "SET n.encoder_runtime = 'ort=1.29.0;tok=0.23.2;np=2.5.3'")
        self.assertIn("mismatch", q._encoder_runtime_warning(
            self.store, self.OWNER, "ort=1.30.0;tok=0.23.2;np=2.5.3"))
        self.store.run("MATCH (n:NodeVec) WHERE n.node_id = 'record:bravo' "
                       "SET n.encoder_runtime = ''")
        self.assertIn("unknown encoder runtime", q._encoder_runtime_warning(
            self.store, self.OWNER, "ort=1.30.0;tok=0.23.2;np=2.5.3"))

    def test_two_spaces_can_hold_the_same_node_id(self):
        rows = [{"id": "concept:agent-steward", "kind": "concept", "owner": o,
                 "title": "Agent role: steward", "text": "Agent role: steward",
                 "emb": _vec(1, 0)} for o in (self.OWNER, "team:other")]
        res = node_mirror.replace(self.store, rows, "test")
        self.assertEqual(res["rows"], 2)
        n = (self.store.run("MATCH (n:NodeVec) RETURN count(n) AS n") or [{}])[0]["n"]
        self.assertEqual(n, 2)
        hits = self.store.node_vector_search(_vec(1, 0), 5, owner="team:other")
        self.assertEqual([h["id"] for h in hits], ["concept:agent-steward"])

    def test_an_old_store_is_rekeyed_on_boot(self):
        self.store.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = '17'")
        self.store.migrate(dim=DIM)
        rows = [{"id": "concept:same", "kind": "concept", "owner": o, "title": "t",
                 "text": "t", "emb": _vec(1, 0)} for o in ("user:a", "user:b")]
        node_mirror.replace(self.store, rows, "test")
        v = (self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' "
                            "RETURN m.value AS v") or [{}])[0]["v"]
        self.assertEqual(v, str(SCHEMA_VERSION))

    def test_a_failed_rekey_does_not_record_the_new_version(self):
        self.store.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = '17'")
        real = self.store._node_vec_rekeyed
        self.store._node_vec_rekeyed = lambda: False
        try:
            self.store.migrate(dim=DIM)
        finally:
            self.store._node_vec_rekeyed = real
        v = (self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' "
                            "RETURN m.value AS v") or [{}])[0]["v"]
        self.assertEqual(v, "17", "고치지 못했는데 고쳤다고 기록하면 안 된다")
        self.store.migrate(dim=DIM)
        v = (self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' "
                            "RETURN m.value AS v") or [{}])[0]["v"]
        self.assertEqual(v, str(SCHEMA_VERSION), "다음 기동이 다시 시도해서 끝내야 한다")

    def test_running_it_twice_does_not_double_the_rows(self):
        rows, _ = node_mirror.collect(self.store, self.OWNER)
        for r in rows:
            r["emb"] = _vec(1, 0)
        node_mirror.replace(self.store, rows, "test")
        node_mirror.replace(self.store, rows, "test")
        n = (self.store.run("MATCH (n:NodeVec) WHERE n.owner_id = $o "
                            "RETURN count(n) AS n", {"o": self.OWNER}) or [{}])[0]["n"]
        self.assertEqual(n, len(rows))


if __name__ == "__main__":
    unittest.main()
