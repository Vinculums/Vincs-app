# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import adapter_common as ac  # noqa: E402
from store import embedded_backend as eb  # noqa: E402
from store import neo4j_backend as nb  # noqa: E402


def _embedded_fold(rows, top_k):
    best: dict[str, dict] = {}
    for r in rows:
        best.setdefault(r.get("id"), r)
    out = list(best.values())[:int(top_k)]
    return out


def _neo4j_fold(rows, top_k):
    best: dict[str, dict] = {}
    for r in rows:
        best.setdefault(r.get("id"), r)
    return list(best.values())[:int(top_k)]


def _rows(*spec):
    out = []
    for i, (cid, d) in enumerate(spec):
        r = {"text": f"t{i}", "distance": d}
        if cid is not ...:
            r["id"] = cid
        out.append(r)
    return out


_CASES = {
    "빈 입력": (_rows(), 3),
    "한 행": (_rows(("a", .1)), 1),
    "한 부모의 자식 여럿은 첫 행 하나": (_rows(("a", .1), ("a", .2), ("a", .3)), 5),
    "부모가 섞여도 첫 등장 순서": (_rows(("a", .1), ("b", .2), ("a", .25), ("c", .3), ("b", .4)), 3),
    "동점 거리는 들어온 순서": (_rows(("b", .2), ("a", .2), ("c", .2), ("a", .2)), 3),
    "동점이 top_k 경계에 걸린다": (_rows(("a", .1), ("b", .2), ("c", .2), ("d", .2)), 2),
    "id 키가 없는 행은 하나로 접힌다": (_rows((..., .1), ("a", .2), (..., .3)), 5),
    "id 가 None 인 행과 키가 없는 행은 같은 자리": (_rows(("a", .1), (None, .2), (..., .3), ("b", .4)), 5),
    "부모가 하나도 없다": (_rows((..., .1), (..., .2)), 2),
    "top_k 0": (_rows(("a", .1), ("b", .2)), 0),
    "top_k 가 부모 수와 같다": (_rows(("a", .1), ("b", .2), ("a", .3)), 2),
    "top_k 가 부모 수보다 하나 작다": (_rows(("a", .1), ("b", .2), ("c", .3)), 2),
    "top_k 가 부모 수보다 크다": (_rows(("a", .1), ("b", .2)), 10),
    "top_k 가 문자열": (_rows(("a", .1), ("b", .2), ("c", .3)), "2"),
    "top_k 가 실수면 내림": (_rows(("a", .1), ("b", .2), ("c", .3)), 2.9),
    "top_k 가 음수면 뒤에서 자른다": (_rows(("a", .1), ("b", .2), ("c", .3)), -1),
    "id 가 숫자와 문자열로 섞인다": (_rows((1, .1), ("1", .2), (1, .3)), 5),
}


@pytest.mark.parametrize("rows,top_k", list(_CASES.values()), ids=list(_CASES))
def test_세_구현의_접기가_같다(rows, top_k):
    want = _embedded_fold(rows, top_k)
    assert _neo4j_fold(rows, top_k) == want
    got = ac.fold_children(rows, top_k)
    assert got == want
    assert [id(r) for r in got] == [id(r) for r in want]


@pytest.mark.parametrize("rows,top_k,exc", [
    (_rows(("a", .1)), None, TypeError),
    ([{"id": ["a"], "distance": .1}], 1, TypeError),
])
def test_세_구현이_같은_예외를_낸다(rows, top_k, exc):
    for fold in (_embedded_fold, _neo4j_fold, ac.fold_children):
        with pytest.raises(exc):
            fold(rows, top_k)


def test_접기는_입력을_고치지_않는다():
    rows = _rows(("a", .1), ("a", .2), ("b", .3))
    before = [dict(r) for r in rows]
    ac.fold_children(rows, 2)
    assert rows == before


_CHILD_ROWS = _rows(("a", .1), ("a", .15), ("b", .2), (..., .22), ("c", .3), ("b", .35), ("d", .4))




@pytest.mark.parametrize("top_k", [0, 1, 2, 3, 4, 5, 9])
def test_Neo4j_벡터_검색이_접기를_거친다(top_k):
    backend = object.__new__(nb.Neo4jBackend)
    seen = []

    def run(cypher, params=None):
        if "SHOW INDEXES" in cypher:
            return []
        seen.append(dict(params or {}))
        return list(_CHILD_ROWS)

    backend.run = run
    got = backend.vector_search([1.0], top_k)
    assert got == _neo4j_fold(_CHILD_ROWS, top_k)
    assert seen[0]["k"] == top_k * ac.CHILD_FANOUT




def test_임베디드_사설_이름은_같은_객체다():
    assert eb._filter_clause is ac.filter_clause
    assert eb._Result is ac.Result
    assert eb._CHUNK_FILTER_KEYS is ac.CHUNK_FILTER_KEYS
    assert eb.EmbeddedBackend._OVERSAMPLE == ac.OVERSAMPLE == 5


def test_Neo4j_어댑터는_임베디드_어댑터를_부르지_않는다():
    src = Path(nb.__file__).read_text(encoding="utf-8")
    assert "embedded_backend" not in src
    assert nb.filter_clause is ac.filter_clause
    assert nb.Result is ac.Result
    assert nb.fold_children is ac.fold_children


def test_결과_묶음은_neo4j_Result_모양이다():
    r = ac.Result([{"x": 1}, {"x": 2}])
    assert list(r) == [{"x": 1}, {"x": 2}]
    assert r.single() == {"x": 1}
    assert r.data() == [{"x": 1}, {"x": 2}]
    assert ac.Result([]).single() is None


def test_필터가_없으면_빈_술어다():
    params: dict = {}
    assert ac.filter_clause("p", None, params) == ""
    assert ac.filter_clause("p", {}, params) == ""
    assert params == {}


def test_필터_술어는_열_순서이고_None_은_건너뛴다():
    from store import pkns
    params: dict = {}
    got = ac.filter_clause("p", {"doc_id": "d1", "layer": None, "owner_id": "u"}, params)
    assert got == "WHERE p.owner_id = $owner_id AND p.doc_id = $doc_id "
    assert params == {"owner_id": "u", "doc_id": pkns.key("u", "d1")}


def test_WHERE_가_이미_있는_자리는_AND_로_붙는다():
    params: dict = {}
    assert ac.filter_clause("p", {"layer": "L"}, params, keyword="AND") == "AND p.layer = $layer "


def test_모르는_필터_키는_던진다():
    with pytest.raises(ValueError, match="unsupported chunk search filter: zzz"):
        ac.filter_clause("p", {"owner_id": "u", "zzz": 1}, {})
