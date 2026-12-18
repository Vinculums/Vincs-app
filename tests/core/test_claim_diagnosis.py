# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402
from api import query as q  # noqa: E402

_BS = chr(92)

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


class PathTokenTests(unittest.TestCase):

    def _hint(self, text: str) -> str:
        return q._path_hint({"note": text}, "제목")

    def test_경로를_잡는다(self):
        for t in ("api/sync.py", "app/src/surfaces/view3d.ts",
                  "scripts/gate_forbidden.py"):
            self.assertEqual(self._hint(f"측정: {t} 를 읽었다"), t)

    def test_경로가_아닌_것은_안_잡는다(self):
        for t in ("and/or 둘 중 하나", "2026-08-17 에 쟀다", "경로 없음",
                  "read https://vincs.io/docs/x.html today"):
            self.assertEqual(self._hint(t), "", t)

    def test_제목에만_있어도_잡는다(self):
        self.assertEqual(q._path_hint({}, "api/sync.py carries created"),
                         "api/sync.py")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ClaimDiagnosisE2E(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _ingest(self, nodes, owner=None):
        return frag.merge_fragment({"owner": owner or self.OWNER, "nodes": nodes},
                                   store=self.store)

    def _run(self, **kw):
        return q.claim_diagnosis(owner=self.OWNER, store=self.store, **kw)

    def test_다른_표기의_두_주장이_한_짝이_된다(self):
        self._ingest([
            {"id": "record:old", "type": "record", "title": "옛 측정",
             "props": {"subject_path": "api" + _BS + "sync.py",
                       "measured_at": "2026-08-17", "measured_ref": "branch-x"}},
            {"id": "record:new", "type": "record", "title": "새 측정",
             "props": {"subject_path": "./api/sync.py",
                       "measured_at": "2026-08-24", "measured_ref": "main"}}])
        out = self._run()
        self.assertTrue(out["executed"], out)
        self.assertEqual(out["conflict_count"], 1, out["conflicts"])
        c = out["conflicts"][0]
        self.assertEqual(c["subject_path"], "api/sync.py")
        self.assertEqual(c["newer"]["id"], "record:new")
        self.assertEqual(c["older"]["id"], "record:old")
        self.assertEqual(c["newer"]["measured_ref"], "main")

    def test_판정하지_않는다(self):
        self._ingest([
            {"id": "record:a", "type": "record", "title": "A",
             "props": {"subject_path": "api/x.py", "measured_at": "2026-01-01"}},
            {"id": "record:b", "type": "record", "title": "B",
             "props": {"subject_path": "api/x.py", "measured_at": "2026-02-01"}}])
        c = self._run()["conflicts"][0]
        for banned in ("verdict", "winner", "correct", "stale", "resolved"):
            self.assertNotIn(banned, c, banned)

    def test_최신_대_나머지로_짝짓는다(self):
        self._ingest([
            {"id": f"record:m{i}", "type": "record", "title": f"M{i}",
             "props": {"subject_path": "api/y.py", "measured_at": d}}
            for i, d in enumerate(("2026-01-01", "2026-02-01", "2026-03-01"))])
        out = self._run()
        self.assertEqual(out["conflict_count"], 2, out["conflicts"])
        self.assertEqual({c["newer"]["id"] for c in out["conflicts"]}, {"record:m2"})

    def test_같은_날의_두_측정은_어긋남이_아니다(self):
        self._ingest([
            {"id": "record:s1", "type": "record", "title": "S1",
             "props": {"subject_path": "api/z.py", "measured_at": "2026-05-05"}},
            {"id": "record:s2", "type": "record", "title": "S2",
             "props": {"subject_path": "api/z.py", "measured_at": "2026-05-05"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 0, out["conflicts"])
        self.assertEqual(out["anchored_count"], 2)

    def test_날짜_없는_주장이_최신_자리를_뺏지_않는다(self):
        self._ingest([
            {"id": "record:dated", "type": "record", "title": "날짜 있음",
             "props": {"subject_path": "api/w.py", "measured_at": "2026-06-06"}},
            {"id": "record:undated", "type": "record", "title": "날짜 없음",
             "props": {"subject_path": "api/w.py"}}])
        c = self._run()["conflicts"][0]
        self.assertEqual(c["newer"]["id"], "record:dated")
        self.assertEqual(c["older"]["measured_at"], "")

    def test_혼자인_경로는_짝이_아니다(self):
        self._ingest([{"id": "record:lonely", "type": "record", "title": "L",
                       "props": {"subject_path": "api/only.py",
                                 "measured_at": "2026-07-07"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 0)
        self.assertEqual(out["anchored_count"], 1)

    def test_코드를_말하는데_경로가_없으면_닻이_없다고_센다(self):
        self._ingest([
            {"id": "record:loose", "type": "record", "title": "느슨한 주장",
             "props": {"note": "api/sync.py 가 created 를 흘린다"}},
            {"id": "record:tight", "type": "record", "title": "닻 있는 주장",
             "props": {"subject_path": "api/sync.py", "measured_at": "2026-08-24"}},
            {"id": "record:notcode", "type": "record", "title": "코드 얘기가 아님",
             "props": {"note": "가격 정책은 월 단위다"}}])
        out = self._run()
        self.assertEqual([u["id"] for u in out["unanchored"]], ["record:loose"])
        self.assertEqual(out["unanchored"][0]["path_hint"], "api/sync.py")
        self.assertEqual(out["unanchored_count"], 1)
        self.assertEqual(out["anchored_count"], 1)
        self.assertEqual(out["scanned"], 3)

    def test_남의_기록은_안_본다(self):
        self._ingest([{"id": "record:mine", "type": "record", "title": "M",
                       "props": {"subject_path": "api/s.py",
                                 "measured_at": "2026-01-01"}}])
        self._ingest([{"id": "record:theirs", "type": "record", "title": "T",
                       "props": {"subject_path": "api/s.py",
                                 "measured_at": "2026-09-09"}}], owner="user:b")
        out = self._run()
        self.assertEqual(out["scanned"], 1)
        self.assertEqual(out["conflict_count"], 0)

    def test_목록이_잘리면_밝힌다(self):
        self._ingest([
            {"id": f"record:u{i}", "type": "record", "title": f"U{i}",
             "props": {"note": f"pkg/mod{i}.py 를 봤다"}} for i in range(8)])
        out = self._run(limit=3)
        self.assertEqual(len(out["unanchored"]), 3)
        self.assertEqual(out["unanchored_count"], 8)
        self.assertTrue(out["unanchored_truncated"])

    def test_기록이_없어도_실패가_아니다(self):
        out = self._run()
        self.assertTrue(out["executed"], out)
        self.assertEqual(out["scanned"], 0)

    def test_은퇴한_옛_주장은_어긋남이_아니다(self):
        self._ingest([
            {"id": "record:gone", "type": "record", "title": "은퇴한 측정",
             "valid_until": "2026-02-01",
             "props": {"subject_path": "api/r.py", "measured_at": "2026-01-01"}},
            {"id": "record:now", "type": "record", "title": "현재 측정",
             "props": {"subject_path": "api/r.py", "measured_at": "2026-02-01"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 0, out["conflicts"])
        self.assertEqual(out["anchored_count"], 2)
        self.assertEqual(out["scanned"], 2)

    def test_오늘_끝난_주장도_은퇴했다(self):
        import datetime as dt
        today = dt.date.today().isoformat()
        self._ingest([
            {"id": "record:until-today", "type": "record", "title": "오늘까지",
             "valid_until": today,
             "props": {"subject_path": "api/t.py", "measured_at": "2026-01-01"}},
            {"id": "record:fresh", "type": "record", "title": "새 측정",
             "props": {"subject_path": "api/t.py", "measured_at": "2026-02-01"}}])
        self.assertEqual(self._run()["conflict_count"], 0)

    def test_끝날이_미래면_아직_현재다(self):
        self._ingest([
            {"id": "record:later", "type": "record", "title": "아직 유효",
             "valid_until": "2999-01-01",
             "props": {"subject_path": "api/f.py", "measured_at": "2026-01-01"}},
            {"id": "record:latest", "type": "record", "title": "새 측정",
             "props": {"subject_path": "api/f.py", "measured_at": "2026-02-01"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 1, out["conflicts"])
        self.assertEqual(out["conflicts"][0]["older"]["id"], "record:later")

    def test_대체된_주장은_어긋남이_아니다(self):
        out = frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:replaced", "type": "record", "title": "대체된 측정",
             "valid_until": "2026-03-01",
             "props": {"subject_path": "vinc:api/s2.py", "measured_at": "2026-01-01"}},
            {"id": "record:replacement", "type": "record", "title": "대체한 측정",
             "valid_from": "2026-03-01",
             "props": {"subject_path": "vinc:api/s2.py", "measured_at": "2026-03-01"}}],
            "edges": [{"from": "record:replacement", "to": "record:replaced",
                       "type": "supersedes", "evidence": "다시 쟀다"}]},
            store=self.store)
        self.assertFalse(out.get("warnings"), out)
        got = self._run()
        self.assertEqual(got["conflict_count"], 0, got["conflicts"])

    def test_은퇴한_최신_주장_대신_현재_것끼리_짝짓는다(self):
        self._ingest([
            {"id": "record:c2", "type": "record", "title": "C2", "valid_until": "2026-04-01",
             "props": {"subject_path": "api/c.py", "measured_at": "2026-03-01"}},
            {"id": "record:c1", "type": "record", "title": "C1",
             "props": {"subject_path": "api/c.py", "measured_at": "2026-02-01"}},
            {"id": "record:c0", "type": "record", "title": "C0",
             "props": {"subject_path": "api/c.py", "measured_at": "2026-01-01"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 1, out["conflicts"])
        c = out["conflicts"][0]
        self.assertEqual((c["newer"]["id"], c["older"]["id"]), ("record:c1", "record:c0"))

    def test_은퇴한_기록은_닻_없는_목록에_안_든다(self):
        self._ingest([
            {"id": "record:retired-loose", "type": "record", "title": "은퇴한 느슨한 주장",
             "valid_until": "2026-01-15",
             "props": {"note": "api/sync.py 가 created 를 흘렸다"}},
            {"id": "record:current-loose", "type": "record", "title": "현재 느슨한 주장",
             "props": {"note": "api/server.py 가 응답을 늦춘다"}}])
        out = self._run()
        self.assertEqual([u["id"] for u in out["unanchored"]], ["record:current-loose"])
        self.assertEqual(out["unanchored_count"], 1)
        self.assertEqual(out["scanned"], 2)

    def test_시점_결과는_최신_자리를_차지하지_않는다(self):
        self._ingest([
            {"id": "record:run", "type": "record", "title": "실행 결과",
             "props": {"subject_path": "vinc:api/k.py", "measured_at": "2026-03-01",
                       "claim_kind": "result"}},
            {"id": "record:k1", "type": "record", "title": "K1",
             "props": {"subject_path": "vinc:api/k.py", "measured_at": "2026-02-01"}},
            {"id": "record:k0", "type": "record", "title": "K0",
             "props": {"subject_path": "vinc:api/k.py", "measured_at": "2026-01-01"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 1, out["conflicts"])
        c = out["conflicts"][0]
        self.assertEqual((c["newer"]["id"], c["older"]["id"]), ("record:k1", "record:k0"))
        self.assertEqual(out["results_excluded"], 1)
        self.assertEqual(out["anchored_count"], 3)
        self.assertEqual(out["scanned"], 3)

    def test_시점_결과는_나머지_자리에도_오르지_않는다(self):
        self._ingest([
            {"id": "record:now", "type": "record", "title": "현재 동작",
             "props": {"subject_path": "vinc:api/m.py", "measured_at": "2026-03-01"}},
            {"id": "record:mid", "type": "record", "title": "중간 측정",
             "props": {"subject_path": "vinc:api/m.py", "measured_at": "2026-02-01"}},
            {"id": "record:run-old", "type": "record", "title": "이전 실행 결과",
             "props": {"subject_path": "vinc:api/m.py", "measured_at": "2026-01-01",
                       "claim_kind": "result"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 1, out["conflicts"])
        self.assertEqual([c["older"]["id"] for c in out["conflicts"]], ["record:mid"])
        self.assertEqual(out["results_excluded"], 1)

    def test_뺀_결과는_현재_기록만_센다(self):
        self._ingest([
            {"id": "record:r1", "type": "record", "title": "결과 1",
             "props": {"subject_path": "vinc:api/a.py", "measured_at": "2026-01-01",
                       "claim_kind": "result"}},
            {"id": "record:r2", "type": "record", "title": "결과 2",
             "props": {"subject_path": "vinc:api/b.py", "measured_at": "2026-01-02",
                       "claim_kind": "result"}},
            {"id": "record:r-gone", "type": "record", "title": "은퇴한 결과",
             "valid_until": "2026-02-01",
             "props": {"subject_path": "vinc:api/a.py", "measured_at": "2025-12-01",
                       "claim_kind": "result"}}])
        out = self._run()
        self.assertEqual(out["results_excluded"], 2)
        self.assertEqual(out["anchored_count"], 3)
        self.assertEqual(out["scanned"], 3)
        self.assertEqual(out["conflict_count"], 0)

    def test_결과가_없으면_뺀_수는_0이다(self):
        self.assertEqual(self._run()["results_excluded"], 0)

    def test_모르는_claim_kind_는_보통_주장이다(self):
        self._ingest([
            {"id": "record:n1", "type": "record", "title": "N1",
             "props": {"subject_path": "vinc:api/n.py", "measured_at": "2026-03-01",
                       "claim_kind": "Result"}},
            {"id": "record:n0", "type": "record", "title": "N0",
             "props": {"subject_path": "vinc:api/n.py", "measured_at": "2026-01-01",
                       "claim_kind": ["result"]}},
            {"id": "record:n2", "type": "record", "title": "N2",
             "props": {"subject_path": "vinc:api/n.py", "measured_at": "2026-02-01",
                       "claim_kind": "observation"}}])
        out = self._run()
        self.assertEqual(out["conflict_count"], 2, out["conflicts"])
        self.assertEqual({c["newer"]["id"] for c in out["conflicts"]}, {"record:n1"})
        self.assertEqual(out["results_excluded"], 0)

    @staticmethod
    def _change(eid: str, date: str, files: list[str]) -> dict:
        return {"id": eid, "type": "episode", "title": eid, "date": date,
                "props": {"files": files, "head_sha": "f" * 40}}

    def _stale(self) -> dict:
        return {s["claim"]["id"]: s for s in self._run()["stale"]}

    def test_확인일_이전_변경은_세지_않고_이후_변경은_센다(self):
        self._ingest([
            {"id": "record:checked", "type": "record", "title": "확인한 주장",
             "props": {"subject_path": "vinc:api/v.py", "measured_at": "2026-01-01",
                       "reviewed_at": "2026-02-15"}},
            self._change("episode:before-review", "2026-02-01", ["vinc:api/v.py"]),
            self._change("episode:after-review", "2026-03-01", ["vinc:api/v.py"])])
        hit = self._stale()["record:checked"]
        self.assertEqual(hit["change"]["id"], "episode:after-review")
        self.assertEqual(hit["changes_since"], 1)
        self.assertFalse(hit["same_day"])
        self.assertEqual(hit["claim"]["reviewed_at"], "2026-02-15")
        self.assertEqual(hit["claim"]["measured_at"], "2026-01-01")

    def test_확인일까지의_변경만_있으면_낡지_않았다(self):
        self._ingest([
            {"id": "record:quiet", "type": "record", "title": "확인 뒤 조용한 결과",
             "props": {"subject_path": "vinc:api/q.py", "measured_at": "2026-01-01",
                       "reviewed_at": "2026-02-15", "claim_kind": "result"}},
            {"id": "record:unreviewed", "type": "record", "title": "확인 안 한 결과",
             "props": {"subject_path": "vinc:api/q.py", "measured_at": "2026-01-01",
                       "claim_kind": "result"}},
            self._change("episode:q-early", "2026-02-01", ["vinc:api/q.py"]),
            self._change("episode:q-review-day", "2026-02-15", ["vinc:api/q.py"])])
        stale = self._stale()
        self.assertNotIn("record:quiet", stale)
        self.assertEqual(stale["record:unreviewed"]["changes_since"], 2)
        self.assertNotIn("reviewed_at", stale["record:unreviewed"]["claim"])

    def test_측정일보다_이른_확인일은_아무것도_바꾸지_않는다(self):
        self._ingest([
            {"id": "record:early-review", "type": "record", "title": "이른 확인일",
             "props": {"subject_path": "vinc:api/e.py", "measured_at": "2026-05-01",
                       "reviewed_at": "2026-04-01"}},
            self._change("episode:e-older", "2026-04-15", ["vinc:api/e.py"]),
            self._change("episode:e-same-day", "2026-05-01", ["vinc:api/e.py"])])
        hit = self._stale()["record:early-review"]
        self.assertEqual(hit["change"]["id"], "episode:e-same-day")
        self.assertEqual(hit["changes_since"], 1)
        self.assertTrue(hit["same_day"])

    def test_날짜가_아닌_확인일은_무시한다(self):
        self._ingest([
            {"id": f"record:bad-{i}", "type": "record", "title": f"틀린 확인일 {i}",
             "props": {"subject_path": f"vinc:api/bad{i}.py", "measured_at": "2026-01-01",
                       "reviewed_at": v}}
            for i, v in enumerate(("어제", "2026/02/15", "2026-2-15", 20260215, ""))
        ] + [self._change("episode:bad-change", "2026-02-01",
                          [f"vinc:api/bad{i}.py" for i in range(5)])])
        stale = self._stale()
        for i in range(5):
            hit = stale.get(f"record:bad-{i}")
            self.assertIsNotNone(hit, i)
            self.assertEqual(hit["changes_since"], 1)
            self.assertNotIn("reviewed_at", hit["claim"])

    def test_측정일_없는_기록은_확인일이_있어도_대상이_아니다(self):
        self._ingest([
            {"id": "record:no-measure", "type": "record", "title": "측정일 없음",
             "props": {"subject_path": "vinc:api/x2.py", "reviewed_at": "2026-01-01"}},
            self._change("episode:x2", "2026-02-01", ["vinc:api/x2.py"])])
        self.assertNotIn("record:no-measure", self._stale())


class DiagnoseContractTests(unittest.TestCase):

    def test_kind_enum_에_claims_가_있다(self):
        from vinc_mcp.tools import TOOLS
        spec = next(t for t in TOOLS if t["name"] == "vinc_diagnose")
        self.assertIn("claims", spec["inputSchema"]["properties"]["kind"]["enum"])
        self.assertIn("unanchored", spec["reference"])

    def test_참조문이_결과와_확인일을_말한다(self):
        from vinc_mcp.tools import TOOLS
        ref = next(t for t in TOOLS if t["name"] == "vinc_diagnose")["reference"]
        for word in ("claim_kind", "results_excluded", "reviewed_at"):
            self.assertIn(word, ref, word)

    def test_라우트가_claims_를_분기한다(self):
        import inspect
        from api import server
        src = inspect.getsource(server.VincApp.read_diagnose)
        self.assertIn('kind == "claims"', src)
        self.assertIn("claim_diagnosis", src)

    def test_모르는_kind_는_거절한다(self):
        import inspect
        from api import server
        src = inspect.getsource(server.VincApp.read_diagnose)
        self.assertIn("unknown diagnose kind", src)


if __name__ == "__main__":
    unittest.main()
