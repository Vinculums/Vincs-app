# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.rpc import _tool_specs                  # noqa: E402
from vinc_mcp.tools import TOOLS                     # noqa: E402

SERVED = {t['name']: t for t in _tool_specs()}
HUB = {t['name']: t for t in _tool_specs(hub=True)}
from vinc_mcp.tools import HOST_TOOLS                # noqa: E402
REF = {t["name"]: t["reference"] for t in TOOLS + HOST_TOOLS}

NUMERIC = ("integer", "number")


def _params(tool):
    return (tool.get("inputSchema") or {}).get("properties") or {}


def _numeric_params():
    for t in TOOLS:
        for name, spec in _params(t).items():
            if spec.get("type") in NUMERIC:
                yield t["name"], name, spec


@pytest.mark.parametrize("tool,param,spec", list(_numeric_params()),
                         ids=lambda v: v if isinstance(v, str) else "")
def test_numeric_params_declare_bounds(tool, param, spec):
    assert spec.get("minimum") is not None, f"{tool}.{param}: minimum 없음"
    assert spec.get("maximum") is not None, f"{tool}.{param}: maximum 없음"
    assert spec["minimum"] <= spec["maximum"], f"{tool}.{param}: min>max"


@pytest.mark.parametrize("tool,param,spec", list(_numeric_params()),
                         ids=lambda v: v if isinstance(v, str) else "")
def test_numeric_defaults_are_inside_their_own_bounds(tool, param, spec):
    d = spec.get("default")
    if d is None or spec.get("minimum") is None or spec.get("maximum") is None:
        return
    assert spec["minimum"] <= d <= spec["maximum"], \
        f"{tool}.{param}: 기본 {d} 가 {spec['minimum']}~{spec['maximum']} 밖"


def test_bounds_are_not_merely_prose():
    for tool, param, spec in _numeric_params():
        desc = spec.get("description") or ""
        if "–" in desc or "~" in desc:
            assert spec.get("maximum") is not None, \
                f"{tool}.{param}: 설명엔 범위가 있는데 스키마엔 없다"


def test_diagnose_exposes_member_limit():
    spec = _params([t for t in TOOLS if t["name"] == "vinc_diagnose"][0])
    assert "member_limit" in spec, "vinc_diagnose 가 상한을 인자로 안 연다"
    assert spec["member_limit"]["type"] == "integer"


def test_diagnose_documents_the_truncation_contract():
    desc = REF["vinc_diagnose"]
    assert "members_truncated" in desc
    assert "member_limit" in desc


class _RecordingBridge(Bridge):

    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.seen = None

    def request(self, method, path, params=None, body=None, timeout=60):
        self.seen = {"method": method, "path": path, "params": params or {}}
        return {"executed": True}


def _run(name, args):
    bridge = _RecordingBridge()
    [t for t in TOOLS if t["name"] == name][0]["run"](args, bridge)
    return bridge.seen


def test_member_limit_reaches_the_sidecar():
    seen = _run("vinc_diagnose", {"kind": "communities", "member_limit": 500})
    assert seen["params"].get("member_limit") == 500


def test_member_limit_is_omitted_when_unset():
    seen = _run("vinc_diagnose", {})
    assert "member_limit" not in seen["params"]


def test_historical_reaches_the_sidecar_and_is_silent_when_unset():
    for name in ("vinc_search", "vinc_brief"):
        seen = _run(name, {"query": "q", "historical": True})
        assert seen["params"].get("historical") == "true", name
        seen = _run(name, {"query": "q"})
        assert not seen["params"].get("historical"), name


THIN_BEFORE = ("vinc_graph", "vinc_suggest_ties", "vinc_domains", "vinc_recall", "vinc_decide")


@pytest.mark.parametrize("name", THIN_BEFORE)
def test_previously_thin_descriptions_now_carry_guidance(name):
    desc = REF[name]
    assert len(desc) >= 250, f"{name}: 참조문이 {len(desc)}자 — 계약이 없다"
    assert "Returns" in desc, f"{name}: 무엇이 돌아오는지 안 적혀 있다"


@pytest.mark.parametrize("name", THIN_BEFORE)
def test_read_only_tools_say_so(name):
    assert SERVED[name]["annotations"].get("readOnlyHint") is True


def test_every_tool_has_a_description():
    missing = [n for n, t in SERVED.items() if not (t.get("description") or "").strip()]
    assert not missing, f"설명 없는 도구: {missing}"


def test_served_descriptions_are_exactly_the_canonical_ones():
    from vinc_mcp.tools import served_description
    names = {t["name"] for t in TOOLS}
    assert names <= set(HUB), "허브 목록에 빠진 도구가 있다"
    drift = [n for n, t in {**HUB, **SERVED}.items() if t["description"] != served_description(n)]
    assert not drift, f"tools.py 와 tools/list 설명이 다른 도구: {drift}"


def test_summaries_are_short_and_link_their_own_anchor():
    from vinc_mcp.tools import DOCS_BASE, SUMMARY_MAX, _SUMMARY
    for name, spec in HUB.items():
        summary, _, link = spec["description"].partition("\n\n")
        assert summary == _SUMMARY[name]
        assert len(summary) <= SUMMARY_MAX, f"{name}: 요약 {len(summary)}자"
        assert link == "Docs: " + DOCS_BASE + "#" + name, f"{name}: {link!r}"


def test_every_tool_keeps_its_full_contract_as_a_reference():
    from vinc_mcp.tools import _SUMMARY
    for name in HUB:
        assert REF[name].strip(), f"{name}: 참조문이 없다"
        assert len(REF[name]) >= len(_SUMMARY[name]), f"{name}: 참조문이 요약보다 짧다"


def test_long_parameter_text_is_not_served():
    import json
    assert "x-reference" not in json.dumps(list(HUB.values()))
    assert "x-reference" not in json.dumps(list(SERVED.values()))


def test_allowed_pairs_mirror_matches_the_server(monkeypatch=None):
    from api.fragment import _ALLOWED_PAIRS_HINT as server_hint
    from vinc_mcp.tools import _ALLOWED_PAIRS_HINT as mcp_hint
    assert mcp_hint == server_hint, (
        "허용 쌍 문장이 갈렸다 — api/fragment.py 가 정본이다.\n"
        f"  server: {server_hint!r}\n  mcp   : {mcp_hint!r}")


@pytest.mark.parametrize("name", ["vinc_ingest"])
def test_edge_contract_reaches_the_host(name):
    from vinc_mcp.tools import _ALLOWED_PAIRS_HINT
    assert _ALLOWED_PAIRS_HINT in REF[name], f"{name}: 허용 쌍이 참조문에 없다"


@pytest.mark.parametrize("name,field", [("vinc_ingest", "type")])
def test_fragment_edge_schema_admits_decision(name, field):
    edges = (SERVED[name]["inputSchema"]["properties"]["edges"]["items"]["properties"])
    assert "decision" in edges[field]["description"], \
        "엣지 type 설명이 아직 concept→concept 만 말한다"


def test_node_type_routing_lists_every_dedicated_table():
    from vinc_mcp.tools import _FRAGMENT_SCHEMA
    node_type_desc = (_FRAGMENT_SCHEMA["properties"]["nodes"]["items"]
                      ["properties"]["type"]["description"])
    ingest_desc = REF["vinc_ingest"]
    for t in ("record", "concept", "domain", "bridge", "episode", "decision"):
        assert t in node_type_desc, f"노드 type 설명에 {t} 가 없다"
        assert t in ingest_desc, f"vinc_ingest 참조문의 라우팅 목록에 {t} 가 없다"


def test_served_tools_match_the_list():
    from vinc_mcp import tools as _t
    assert len(SERVED) == len(TOOLS) - len(_t._ACCOUNT_ONLY_TOOLS), (
        f"로컬 서빙 {len(SERVED)}개 vs TOOLS {len(TOOLS)}개")
    assert {t["name"] for t in TOOLS} <= set(HUB)


def test_writes_and_conventions_carry_the_target_back():
    from vinc_mcp import tools as T

    seen: dict = {}

    class _FakeBridge:
        owner = "user:local"

        def request(self, *a, **k):
            seen["called"] = True
            return {"executed": True, "owner": "user:from-server"}

    for name in ("vinc_conventions", "vinc_ingest", "vinc_doc_put"):
        assert name in T._IDENTITY_TOOLS, f"{name} 이 정체 도구 목록에서 빠졌다"

    out = T.call("vinc_conventions", {}, _FakeBridge())
    assert out["target"] == "local"
    assert out["owner"] == "user:from-server"


def test_a_server_that_is_the_remote_does_not_answer_the_target_question():
    from vinc_mcp import tools as T

    class _FakeBridge:
        owner = "user:local"

        def request(self, *a, **k):
            return {"executed": True, "owner": "user:hosted"}

    out = T.call("vinc_ingest", {"nodes": []}, _FakeBridge(), hub=True)
    assert "target" not in out, "자기가 곧 원격인 서버가 target 을 답했다"
    assert out["owner"] == "user:hosted"
    assert T.call("vinc_ingest", {"nodes": []}, _FakeBridge())["target"] == "local"


def test_recall_row_shape_names_every_projected_field():
    import re

    from api.query import recall_plan

    fields = set(re.findall(r"AS (\w+)", recall_plan().cypher))
    assert fields, "recall_plan 투영에서 필드를 못 뽑았다 — 정규식이 어긋났다"
    desc = REF["vinc_recall"]
    missing = [f for f in fields if f not in desc]
    assert not missing, f"vinc_recall 참조문에 없는 투영 필드: {missing}"


def test_recall_reserved_columns_documented_as_not_vinc_ingest_settable():
    desc = REF["vinc_recall"]
    for field in ("tenant", "workspace", "access_count", "last_access"):
        assert field in desc, f"vinc_recall 설명에 예약 필드 '{field}' 가 없다"
    assert "vinc_ingest" in desc, "예약 필드가 vinc_ingest 로 안 채워진다는 설명이 없다"


def test_identity_stamp_stays_off_the_read_tools():
    from vinc_mcp import tools as T

    class _FakeBridge:
        owner = "user:local"

        def request(self, *a, **k):
            return {"executed": True, "rows": []}

    out = T.call("vinc_search", {"query": "x"}, _FakeBridge())
    assert "target" not in out


def _destructive() -> list[str]:
    from vinc_mcp import tools as _t
    rest_only = {t["name"] for t in _t.REST_ONLY_TOOLS}
    return sorted(n for n in _t._ANNOTATIONS if _t.tool_tier(n) == "admin" and n not in rest_only)


def test_the_annotation_table_still_marks_destructive_tools():
    names = _destructive()
    assert len(names) >= 3, f"파괴적 도구가 {names} 뿐이다 — 주석표를 확인할 것"
    for n in names:
        assert n in SERVED, n


def test_every_destructive_tool_names_a_cheaper_move_first():
    others = {t["name"] for t in TOOLS}
    for name in _destructive():
        assert "dry_run" in SERVED[name]["description"], f"{name}: 요약이 미리보기를 안 말한다"
        named = {o for o in others if o != name and o in REF[name]}
        assert named, f"{name}: 더 싼 앞단계도 되돌릴 수 있는 대안도 안 가리킨다"


def test_the_irreversible_merge_points_at_the_reversible_half():
    assert "vinc_merge_reject" in SERVED["vinc_merge_nodes"]["description"]
    assert "reversible" in REF["vinc_merge_nodes"].lower()


def test_delete_says_to_look_before_not_after():
    assert "preview_digest from a dry_run:true call" in SERVED["vinc_delete"]["description"]
    d = REF["vinc_delete"]
    assert "vinc_neighbors" in d, "지우기 전에 볼 도구를 안 가리킨다"
    assert "after the fact" in d, "사후 집계라는 것을 안 말한다"
def test_degraded_states_are_named_not_just_listed():
    search = REF["vinc_search"]
    assert "vector_note" in search
    assert "timeout" in search.lower(), "vector_note 의 실패 갈래가 참조문에 없다"
    assert "text matching alone" in search, "열화 상태의 결과가 무엇인지 안 말한다"

    doc_get = REF["vinc_doc_get"]
    assert "verified" in doc_get
    assert "FALSE" in doc_get or "false" in doc_get, "verified 가 거짓일 때를 안 말한다"
    assert "incomplete" in doc_get, "무결성 실패의 결과(본문이 잘림)를 안 말한다"


def test_the_reference_says_what_the_default_shape_cuts_and_what_to_cite():
    from vinc_mcp.tools import TOOLS, _RAW_PROP, _RAW_PROP_BRIEF, _RAW_PROP_TITLES
    assert "a node hit without one: cite its `id`" in REF["vinc_search"]
    assert "cite `cite_id`." in REF["vinc_brief"] and "where it is missing" not in REF["vinc_brief"]
    raw = _RAW_PROP_TITLES["x-reference"]
    for phrase in ("cut to at most 120", "never cut", "first row of each doc_id",
                   "node hit's cite_id when it equals its id",
                   "neighbors result with a cut title carries a short `omitted`"):
        assert phrase in raw and phrase not in _RAW_PROP["x-reference"], phrase
    for gone in ("concept:doc.<doc_id>", "section", "one_liner", "body_cite", "widened", "quote source"):
        assert gone not in raw, gone
    props = {t["name"]: t["inputSchema"]["properties"]["raw"] for t in TOOLS
             if "raw" in t.get("inputSchema", {}).get("properties", {})}
    assert props["vinc_search"] is _RAW_PROP_TITLES and props["vinc_neighbors"] is _RAW_PROP_TITLES
    assert props["vinc_brief"] is _RAW_PROP_BRIEF and props["vinc_node"] is _RAW_PROP
    brief = _RAW_PROP_BRIEF["x-reference"]
    assert brief.startswith(_RAW_PROP["x-reference"]) and _RAW_PROP_BRIEF["description"] == _RAW_PROP["description"]
    for phrase in ("longer than 120 characters", "quotes source", "links items title", "…=cut title.",
                   "candidate titles, node.title and every cite_id stay whole", "widened when false",
                   "one_liner when body_src is doc", "body_cite"):
        assert phrase in brief and phrase not in _RAW_PROP["x-reference"], phrase


class _AnswerBridge:
    owner = "user:local"

    def __init__(self, out):
        self.out = out

    def request(self, *a, **k):
        return dict(self.out)


def test_the_silent_failure_tools_tell_the_reader_to_speak():
    from vinc_mcp import tools as T
    failed = {"executed": True, "rows": [], "arms": "fts", "vector_note": "TimeoutError: timed out"}
    for name in ("vinc_search", "vinc_brief"):
        out = T.call(name, {"query": "q"}, _AnswerBridge(failed))
        assert "say so" in out.get("answer_note", "").lower(), f"{name}: 말하라는 지시가 없다"
    out = T.call("search", {"query": "q"}, _AnswerBridge(failed), hub=True)
    assert "say so" in out.get("answer_note", "").lower(), "search: 말하라는 지시가 없다"
    out = T.call("vinc_doc_get", {"doc_id": "d"}, _AnswerBridge({"executed": True, "verified": False,
                                                               "text": "abc"}))
    assert "say so" in out.get("answer_note", "").lower(), "vinc_doc_get: 말하라는 지시가 없다"


def test_benign_and_clean_results_carry_no_answer_note():
    from vinc_mcp import tools as T
    for out in ({"executed": True, "rows": []},
                {"executed": True, "rows": [], "vector_note": "rebuilding", "vector_rebuilding": True},
                {"executed": True, "rows": [], "vector_note": "runtime", "encoder_runtime_warning": True}):
        assert "answer_note" not in T.call("vinc_search", {"query": "q"}, _AnswerBridge(out))
    ok = T.call("vinc_doc_get", {"doc_id": "d"}, _AnswerBridge({"executed": True, "verified": True}))
    assert "answer_note" not in ok


def test_preview_tools_describe_the_preview_then_apply_flow():
    from api.mutation_preview import HINTS, NEXT_STEP
    tools = [n for n, t in SERVED.items() if "preview_digest" in _params(t)]
    assert set(tools) >= {"vinc_delete", "vinc_delete_edge", "vinc_merge_nodes", "vinc_doc_delete"}
    for name in tools:
        for word in ("dry_run", "preview_digest"):
            assert word in SERVED[name]["description"], f"{name}: 요약이 {word} 를 말하지 않는다"
        for word in ("dry_run", "preview_digest", "operation_id", "preview_conflict",
                     "preview:{", "Applied, returns"):
            assert word in REF[name], f"{name}: 참조문이 {word} 를 말하지 않는다"
    assert "preview_digest" in NEXT_STEP and "without dry_run" in NEXT_STEP
    assert "dry_run:true" in HINTS["preview_conflict"]


def test_conditional_document_write_names_its_conditions():
    from api.mutation_contract import WRITE_CONFLICT_HINT
    tools = [n for n, t in SERVED.items() if "expected_content_hash" in _params(t)]
    assert "vinc_doc_put" in tools
    for name in tools:
        assert "expected_content_hash" in SERVED[name]["description"], name
        for word in ("expected_content_hash", "create_only", "operation_id",
                     "write_conflict", "current_content_hash"):
            assert word in REF[name], f"{name}: 참조문이 {word} 를 말하지 않는다"
    assert "Read it again" in WRITE_CONFLICT_HINT


_INJECTED_FIELDS = ("operation_id", "create_only", "preview_digest", "dry_run",
                    "expected_content_hash")


@pytest.mark.parametrize("field", _INJECTED_FIELDS)
def test_every_injected_field_is_named_in_the_description(field):
    tools = [n for n, t in SERVED.items() if field in _params(t)]
    assert tools, f"{field} 를 받는 도구가 없다"
    for name in tools:
        assert _params(SERVED[name])[field].get("description"), f"{name}.{field}: 인자 설명이 없다"
        assert field in REF[name], f"{name}: 참조문이 {field} 를 말하지 않는다"


def test_operation_id_writes_say_how_to_retry():
    tools = [n for n, t in SERVED.items() if "operation_id" in _params(t)]
    assert set(tools) >= {"vinc_ingest", "vinc_delete", "vinc_delete_edge", "vinc_merge_nodes",
                          "vinc_merge_reject", "vinc_doc_put", "vinc_doc_delete",
                          "vinc_doc_extract_apply", "vinc_operation_status"}
    for name in set(tools) - {"vinc_operation_status"}:
        assert "vinc_operation_status" in _params(SERVED[name])["operation_id"]["description"], name
        for word in ("vinc_operation_status", "replayed:true"):
            assert word in REF[name], f"{name}: 참조문이 {word} 를 말하지 않는다"


def test_conditional_ingest_names_its_conditions():
    assert "props_patch" in SERVED["vinc_ingest"]["description"]
    d = REF["vinc_ingest"]
    for word in ("create_only", "expected_rev", "props_patch", "write_conflict", "current_rev"):
        assert word in d, f"vinc_ingest: 참조문이 {word} 를 말하지 않는다"


def test_ingest_summary_keeps_the_read_before_write_covenant():
    d = SERVED["vinc_ingest"]["description"]
    assert "vinc_search" in d and "vinc_conventions" in d and "warnings" in d


def test_community_read_names_the_pack_version_not_a_release():
    import re
    d = REF["vinc_community_agent_export"]
    assert "pack_version 2" in d
    for text in (d, HUB["vinc_community_agent_export"]["description"]):
        assert not re.search(r"\b0\.\d+\.\d+\b", text), "설명이 데스크톱 출하 번호를 단정한다"


def test_delete_edge_type_enum_is_the_handler_list():
    from api import query
    spec = SERVED["vinc_delete_edge"]["inputSchema"]["properties"]["type"]
    expected = (set(query._FRAGMENT_EDGE_TO_REL) | set(query._FRAGMENT_EDGE_TO_REL.values())
                | {"ATTACHES_TO", "TYPED"})
    assert set(spec["enum"]) == expected
    for value in spec["enum"]:
        rel = query._FRAGMENT_EDGE_TO_REL.get(value.lower(), value.upper())
        assert rel in query.SYNC_EDGE_RELS or rel == "TYPED", f"{value} 는 핸들러가 지울 수 없는 타입이다"


def test_delete_edge_refuses_a_type_outside_the_enum_before_the_bridge():
    from vinc_mcp import tools as T

    class _Bridge:
        owner = "user:test"

        def request(self, *a, **k):
            raise AssertionError("거절은 사이드카에 닿기 전이어야 한다")

    from vinc_mcp import toolcall
    with pytest.raises(T.InvalidArgument) as err:
        toolcall.call("vinc_delete_edge", {"from_id": "concept:a", "to_id": "concept:b",
                                           "type": "connects_via"}, _Bridge())
    assert "ATTACHES_TO" in err.value.text


def test_delete_edge_accepts_the_physical_name_vinc_edges_returns():
    from vinc_mcp import tools as T
    seen = []

    class _Bridge:
        owner = "user:test"

        def request(self, *a, **k):
            seen.append((a, k))
            return {"kind": "delete_edge", "executed": True, "found": False}

    T.call("vinc_delete_edge", {"from_id": "concept:a", "to_id": "concept:b",
                                "type": "RELATED_TO"}, _Bridge())
    assert seen, "물리 관계명이 사이드카에 닿기 전에 거절됐다"


def test_role_check_output_limit_matches_the_handler():
    from vinc_mcp import tools as T
    spec = SERVED["vinc_role_check"]["inputSchema"]["properties"]["output"]
    assert spec["maxLength"] == 131072
    out = T._t_role_check({"role": "agent-dev-core", "output": "x" * (spec["maxLength"] + 1)},
                          bridge=None)
    assert out["error"] == "output_required"
