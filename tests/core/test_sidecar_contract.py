# -*- coding: utf-8 -*-
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import routes  # noqa: E402

CONTRACT = ROOT / "api" / "contract" / "sidecar.json"
SERVER = ROOT / "api" / "server.py"
METHODS = ("get", "post")
_PARAM = re.compile(r"\{([^{}/]+)\}")


def _contract() -> dict:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def _operations(doc: dict):
    for path, item in doc["paths"].items():
        for m in METHODS:
            if m in item:
                yield m.upper(), path, item[m], item


def _sidecar_ops(doc: dict):
    return [(m, p, op, it) for m, p, op, it in _operations(doc)
            if op["x-served-by"] == "sidecar"]


def _server_routes():
    exact: dict[tuple[str, str], str | None] = {("GET", p): h for p, h in routes.GET_ROUTES.items()}
    exact.update({("POST", p): h for p, h in routes.POST_ROUTES.items()})
    exact.update(routes.UNAUTHENTICATED_ROUTES)
    prefix: dict[tuple[str, str], str | None] = {
        ("GET", p): h for p, h in routes.GET_PREFIX_ROUTES.items()}
    prefix.update({("POST", p): h for p, h in routes.POST_PREFIX_ROUTES.items()})
    return exact, prefix


def _ingest_engines() -> set[str]:
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    app_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "VincApp")
    fn = next(f for f in app_cls.body if isinstance(f, ast.FunctionDef) and f.name == "submit_ingest")
    out = set()
    for node in ast.walk(fn):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name)
                and node.left.id == "engine" and isinstance(node.comparators[0], ast.Constant)):
            out.add(node.comparators[0].value)
    return out


def _template_prefix(path: str) -> str | None:
    params = _PARAM.findall(path)
    if not params:
        return None
    head, _, last = path.rpartition("/")
    if len(params) != 1 or last != "{" + params[0] + "}":
        return "?"
    return head + "/"


def _covering_prefix(method: str, path: str, prefixes) -> str | None:
    for m, p in prefixes:
        if m == method and path.startswith(p) and "/" not in path[len(p):]:
            return p
    return None


def test_계약은_OpenAPI_3_1_이고_연산마다_두_표지가_있다():
    doc = _contract()
    assert doc["openapi"] == "3.1.0"
    seen = set()
    for m, p, op, item in _operations(doc):
        assert isinstance(op.get("x-internal"), bool), f"{m} {p}: x-internal 이 참·거짓이 아니다"
        assert op.get("x-served-by") in ("sidecar", "account"), f"{m} {p}: x-served-by"
        assert op.get("operationId") and op["operationId"] not in seen, f"{m} {p}: operationId"
        seen.add(op["operationId"])
        assert op.get("responses"), f"{m} {p}: responses 가 비었다"
        if op["x-served-by"] == "account":
            assert op["x-internal"] is False, f"{m} {p}: 계정 경로가 내부용으로 적혔다"
    for p, item in doc["paths"].items():
        assert p.startswith("/") and (p == "/" or not p.endswith("/")), p
        assert set(item) <= {"get", "post", "parameters"}, f"{p}: 모르는 키 {set(item)}"
        declared = {x["name"] for x in item.get("parameters", [])
                    if x.get("in") == "path" and x.get("required") is True}
        assert declared == set(_PARAM.findall(p)), f"{p}: 경로 매개변수 선언이 템플릿과 다르다"


def test_서버_라우트가_전부_계약에_있다():
    exact, prefix = _server_routes()
    ops = {(m, p) for m, p, _, _ in _sidecar_ops(_contract())}
    templ = {(m, _template_prefix(p)) for m, p in ops if _template_prefix(p)}
    missing = sorted(f"{m} {p}" for m, p in exact if (m, p) not in ops)
    missing += sorted(f"{m} {p}{{...}}" for m, p in prefix if (m, p) not in templ)
    assert not missing, ("계약에 없는 사이드카 라우트(api/contract/sidecar.json 에 적고, 앱이 "
                         f"부르지 않으면 x-internal: true): {missing}")


def test_계약의_사이드카_연산이_전부_서버에_있다():
    exact, prefix = _server_routes()
    ghost = []
    for m, p, op, _ in _sidecar_ops(_contract()):
        tp = _template_prefix(p)
        if tp is not None:
            if (m, tp) not in prefix:
                ghost.append(f"{m} {p}")
        elif (m, p) not in exact and _covering_prefix(m, p, prefix) is None:
            ghost.append(f"{m} {p}")
    assert not ghost, f"계약이 약속하는데 서버에 없는 라우트: {ghost}"


def test_operationId_는_서버_핸들러_이름이다():
    exact, prefix = _server_routes()
    engines = _ingest_engines()
    wrong = []
    for m, p, op, _ in _sidecar_ops(_contract()):
        want = None
        tp = _template_prefix(p)
        if tp is not None:
            want = prefix.get((m, tp))
        elif (m, p) in exact:
            want = exact[(m, p)]
            if want is None:
                want = p.strip("/").replace("/", "_").replace("-", "_")
        else:
            cover = _covering_prefix(m, p, prefix)
            last = p.rsplit("/", 1)[1]
            want = f"{prefix[(m, cover)]}_{last}"
            if cover == "/ingest/":
                assert last in engines, f"{m} {p}: submit_ingest 가 모르는 엔진 {last}"
        if op["operationId"] != want:
            wrong.append(f"{m} {p}: {op['operationId']} != {want}")
    assert not wrong, wrong


class _RecordingApp:

    def __init__(self):
        self.store = SimpleNamespace()

    def __getattr__(self, name):
        def handler(*_args, **_kwargs):
            return 299, {"handler": name}
        return handler


def test_계약의_연산이_실제_디스패치에서_그_핸들러에_닿는다():
    exact, _ = _server_routes()
    app = _RecordingApp()
    seen = 0
    for m, p, op, _ in _sidecar_ops(_contract()):
        if (m, p) in exact and exact[(m, p)] is None:
            continue
        if (m, p) in {("POST", "/connect/callback")}:
            continue
        concrete = _PARAM.sub("x", p)
        code, body = routes.dispatch(app, m, concrete, {})
        assert code == 299, f"{m} {p}: 디스패치가 핸들러에 닿지 않았다 ({code} {body})"
        want = op["operationId"]
        if _template_prefix(p) is None and (m, p) not in exact:
            want = want.rsplit("_", 1)[0]
        assert body["handler"] == want, f"{m} {p}: {body['handler']} != {want}"
        seen += 1
    assert seen > 80, f"디스패치를 탄 연산이 너무 적다: {seen}"
