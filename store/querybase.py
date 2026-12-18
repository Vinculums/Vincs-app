# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt
import json
import re
from dataclasses import dataclass, field
from typing import Callable
from store.config import StoreConfig, load_config
from store.backend import open_store


@dataclass
class QueryPlan:
    kind: str
    cypher: str
    params: dict = field(default_factory=dict)
    note: str = ""
    display_only: bool = False
    traversal: tuple | None = None
    render: Callable | None = None

    def to_dict(self) -> dict:
        return {"kind": self.kind, "cypher": self.cypher, "params": self.params, "note": self.note}


def dialect_plan(kind: str, render: Callable, params: dict | None = None, *,
                 note: str = "") -> QueryPlan:
    from .embedded_contract import embedded_rel_type
    return QueryPlan(kind, render(embedded_rel_type), dict(params or {}), note=note, render=render)


def traversal_plan(kind: str, *, traversal: tuple, note: str = "") -> QueryPlan:
    from .embedded_contract import path_query, reach_query
    op, args, kw = traversal
    cypher, params = (reach_query if op == "reach" else path_query)(*args, **kw)
    return QueryPlan(kind, cypher, params, note=note, traversal=traversal)


def _run_plan(plan: QueryPlan, store, *, profile_ok: bool) -> list[dict]:
    from . import qplan
    from .backend import capabilities
    if plan.traversal and plan.traversal[0] in capabilities(store):
        op, args, kw = plan.traversal
        cypher, params = getattr(store, f"{op}_query")(*args, **kw)
    elif plan.render is not None:
        from .backend import rel_type
        cypher, params = plan.render(lambda var: rel_type(store, var)), plan.params
    else:
        cypher, params = plan.cypher, plan.params
    return qplan.observe(store, plan.kind, cypher, params, lambda: store.run(cypher, params),
                         source_text=cypher, allow_profile=profile_ok)


def execute(plan: QueryPlan, cfg: StoreConfig | None = None, *, store=None,
            debug: bool = False) -> dict:
    if plan.display_only:
        raise ValueError(f"display only plan {plan.kind!r} is not executable")
    cfg = cfg or load_config()
    owns = store is None
    if owns:
        store = open_store(cfg)
    base = {"kind": plan.kind, "executed": False, "rows": []}
    if debug:
        base["plan"] = plan.to_dict()
    if store is None:
        base["note"] = ("no reachable store"
                        + (" (dry plan returned)" if debug else ""))
        return base
    try:
        rows = _run_plan(plan, store, profile_ok=not owns)
        base["executed"] = True
        base["rows"] = rows
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        base["error"] = f"store query failed: {reason}"
        base["note"] = f"store 실행 실패: {reason}" + (" (dry plan returned)" if debug else "")
    finally:
        if owns:
            store.close()
    return base


def domain_counts_plan(*, owner: str | None = None) -> QueryPlan:
    if owner:
        where_e = "WHERE e.owner_id = $owner"
        where_c = "WHERE c.owner_id = $owner"
        where_r = "WHERE r.owner_id = $owner"
        where_d = "WHERE d.owner_id = $owner"
        where_n = "WHERE n.owner_id = $owner"
        params: dict = {"owner": owner}
    else:
        where_e = where_c = where_r = where_d = where_n = ""
        params = {}
    cypher = (
        f"MATCH (e:Episode) {where_e} "
        "RETURN e.domain AS domain, count(*) AS n, 'episodes' AS kind "
        "UNION ALL "
        f"MATCH (c:Concept) {where_c} "
        "RETURN c.domain AS domain, count(*) AS n, 'concepts' AS kind "
        "UNION ALL "
        f"MATCH (r:Record) {where_r} "
        "RETURN r.domain AS domain, count(*) AS n, 'records' AS kind "
        "UNION ALL "
        f"MATCH (d:Decision) {where_d} "
        "RETURN d.domain AS domain, count(*) AS n, 'decisions' AS kind "
        "UNION ALL "
        f"MATCH (n:Entity) {where_n} "
        "RETURN n.domain AS domain, count(*) AS n, 'entities' AS kind"
    )
    return QueryPlan("domains", cypher, params,
                     note="Episode+Concept+Record+Decision+Entity 집계 (open-domain discovery, data-driven)")


def domains(*, owner: str | None = None, cfg=None, store=None,
            debug: bool = False) -> dict:
    res = execute(domain_counts_plan(owner=owner), cfg, store=store, debug=debug)
    if not res.get("executed"):
        return res
    agg: dict[str, dict] = {}
    for row in res.get("rows", []):
        dom = row.get("domain") or "(none)"
        bucket = agg.setdefault(dom, {"domain": dom, "episodes": 0, "concepts": 0,
                                      "records": 0, "decisions": 0, "entities": 0})
        kind = row.get("kind")
        if kind in bucket:
            bucket[kind] += int(row.get("n") or 0)
    rows = list(agg.values())
    for r in rows:
        r["total"] = r["episodes"] + r["concepts"] + r["records"] + r["decisions"] + r["entities"]
    rows.sort(key=lambda r: (-r["total"], r["domain"]))
    res["rows"] = rows
    return res


def domain_names_plan(*, owner: str | None = None) -> QueryPlan:
    if owner:
        where_e = "WHERE e.owner_id = $owner AND e.domain IS NOT NULL"
        where_c = "WHERE c.owner_id = $owner AND c.domain IS NOT NULL"
        where_r = "WHERE r.owner_id = $owner AND r.domain IS NOT NULL"
        where_d = "WHERE d.owner_id = $owner AND d.domain IS NOT NULL"
        where_n = "WHERE n.owner_id = $owner AND n.domain IS NOT NULL"
        params: dict = {"owner": owner}
    else:
        where_e = "WHERE e.domain IS NOT NULL"
        where_c = "WHERE c.domain IS NOT NULL"
        where_r = "WHERE r.domain IS NOT NULL"
        where_d = "WHERE d.domain IS NOT NULL"
        where_n = "WHERE n.domain IS NOT NULL"
        params = {}
    cypher = (
        f"MATCH (e:Episode) {where_e} RETURN DISTINCT e.domain AS domain "
        "UNION ALL "
        f"MATCH (c:Concept) {where_c} RETURN DISTINCT c.domain AS domain "
        "UNION ALL "
        f"MATCH (r:Record) {where_r} RETURN DISTINCT r.domain AS domain "
        "UNION ALL "
        f"MATCH (d:Decision) {where_d} RETURN DISTINCT d.domain AS domain "
        "UNION ALL "
        f"MATCH (n:Entity) {where_n} RETURN DISTINCT n.domain AS domain"
    )
    return QueryPlan("domain_names", cypher, params,
                     note="주제 이름 집합 (상한 검사용 — 집계 없음)")


def domain_names(*, owner: str | None = None, cfg=None, store=None) -> set[str] | None:
    res = execute(domain_names_plan(owner=owner), cfg, store=store)
    if not res.get("executed"):
        return None
    return {d for d in (row.get("domain") for row in res.get("rows", [])) if d}


def domain_subtree_where(cols: list[str], domains: list[str], params: dict,
                         *, key: str = "dom") -> str:
    ors: list[str] = []
    for i, d in enumerate(domains):
        params[f"{key}{i}"] = d
        params[f"{key}p{i}"] = d.rstrip("/") + "/"
        for col in cols:
            ors.append(f"({col} = ${key}{i} OR {col} STARTS WITH ${key}p{i})")
    return "(" + " OR ".join(ors) + ")"


def _validity_cols(alias: str, prefix: str = "") -> str:
    from .validity import cols
    return cols(alias, prefix)


_VALIDITY_EMPTY = "'' AS valid_from, '' AS valid_until"


def _interval_cols(alias: str, label: str) -> str:
    if label in ("Concept", "Decision", "Entity"):
        return _validity_cols(alias) + ", '' AS node_props"
    return _VALIDITY_EMPTY + ", '' AS node_props"


_INTERVAL_DATE = re.compile(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?")
_INTERVAL_STAMP = re.compile(
    r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?"
    r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?:Z|[+-][0-9]{2}(?::?[0-9]{2})?)?)?")
_INTERVAL_MAX = 64


def interval_of(source) -> tuple[str, str]:
    props = _props_to_obj(source)
    return tuple(interval_value(props.get(k)) for k in ("valid_from", "valid_until"))


def row_interval(row: dict) -> tuple[str, str]:
    columns, props = interval_of(row), interval_of(row.get("node_props"))
    return columns[0] or props[0], columns[1] or props[1]


def interval_value(raw, *, stamps: bool = False) -> str:
    value = raw.strip() if isinstance(raw, str) else ""
    if len(value) > _INTERVAL_MAX:
        return ""
    return value if (_INTERVAL_STAMP if stamps else _INTERVAL_DATE).fullmatch(value) else ""


def interval_day(raw) -> str:
    value = interval_value(raw, stamps=True)
    match = _INTERVAL_STAMP.fullmatch(value) if value else None
    if match is None:
        return ""
    year, month, day = (int(g) if g else 1 for g in match.groups())
    try:
        return _dt.date(year, month, day).isoformat()
    except ValueError:
        return ""


def _today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def split_csv(val) -> list[str] | None:
    if not val:
        return None
    if isinstance(val, list):
        return val
    return [s.strip() for s in val.split(",") if s.strip()]


def validity_state(valid_from: str | None, valid_until: str | None,
                   *, now: str | None = None) -> str:
    now = now or _today()
    vf = (valid_from or "").strip()
    vu = (valid_until or "").strip()
    if vf and now < vf:
        return "future"
    if vu and now >= vu:
        return "historical"
    return "current"


_SCOPE_VALUE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def time_scope(value: str | None) -> tuple[str, str] | None:
    m = _SCOPE_VALUE.match((value or "").strip())
    if not m:
        return None
    y, mo, d = m.groups()
    try:
        if d:
            start = _dt.date(int(y), int(mo), int(d))
            end = start + _dt.timedelta(days=1)
        elif mo:
            start = _dt.date(int(y), int(mo), 1)
            end = _dt.date(int(y) + (int(mo) == 12), int(mo) % 12 + 1, 1)
        else:
            start = _dt.date(int(y), 1, 1)
            end = _dt.date(int(y) + 1, 1, 1)
    except ValueError:
        return None
    return start.isoformat(), end.isoformat()


def _pad_date(v: str) -> str:
    v = (v or "").strip()
    if len(v) == 4:
        return v + "-01-01"
    if len(v) == 7:
        return v + "-01"
    return v


def holds_during(valid_from: str | None, valid_until: str | None,
                 scope: tuple[str, str]) -> bool:
    start, end = scope
    vf, vu = _pad_date(valid_from or ""), _pad_date(valid_until or "")
    if vf and vf >= end:
        return False
    if vu and vu <= start:
        return False
    return True


_MONTHS = {m: i for i, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"),
    ("may",), ("june", "jun"), ("july", "jul"), ("august", "aug"),
    ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
    ("december", "dec")), start=1) for m in names}


_MON = r"(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\.?"


_Q_TIME = [
    ("ymd", re.compile(r"(?<![A-Za-z0-9_.:/-])((?:19|20)\d{2})[-./](\d{1,2})"
                       r"(?:[-./](\d{1,2}))?(?![A-Za-z0-9_-])")),
    ("ko", re.compile(r"(?<![A-Za-z0-9_.:/-])((?:19|20)\d{2})\s*년"
                      r"(?:\s*(\d{1,2})\s*월(?:\s*(\d{1,2})\s*일)?)?"
                      r"(?![A-Za-z0-9_/-])")),
    ("dmy", re.compile(r"(?<![A-Za-z0-9_.:/-])(\d{1,2})\s+" + _MON
                       + r"\s+((?:19|20)\d{2})\b(?![A-Za-z0-9_/-])", re.I)),
    ("mdy", re.compile(r"(?<![A-Za-z0-9_.:/-])" + _MON
                       + r"\s+(?:(\d{1,2})(?:st|nd|rd|th)?,?\s+)?"
                       + r"((?:19|20)\d{2})\b(?![A-Za-z0-9_/-])", re.I)),
    ("prep", re.compile(r"\b(?:in|during|as of)\s+((?:19|20)\d{2})\b(?![-./]\d)", re.I)),
]


def query_time(query: str) -> list[dict]:
    found: list[dict] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= s or a >= e for s, e in taken)

    for kind, rx in _Q_TIME:
        for m in rx.finditer(query or ""):
            if not free(m.start(), m.end()):
                continue
            g = m.groups()
            if kind in ("ymd", "ko"):
                y, mo, d = g[0], g[1], g[2]
            elif kind == "mdy":
                mo, d, y = str(_MONTHS[g[0].lower()]), g[1], g[2]
            elif kind == "dmy":
                d, mo, y = g[0], str(_MONTHS[g[1].lower()]), g[2]
            else:
                y, mo, d = g[0], None, None
            label = y + (f"-{int(mo):02d}" if mo else "") + (f"-{int(d):02d}" if mo and d else "")
            scope = time_scope(label)
            if scope is None:
                continue
            taken.append((m.start(), m.end()))
            if all(f["as_of"] != label for f in found):
                found.append({"as_of": label, "from": scope[0], "until": scope[1],
                              "text": m.group(0)})
    return found


def resolve_as_of(as_of: str | None, query: str) -> tuple[tuple[str, str] | None, dict | None]:
    v = (as_of or "").strip()
    if not v:
        return None, None
    if v.lower() == "query":
        hits = query_time(query)
        if len(hits) == 1:
            h = hits[0]
            return (h["from"], h["until"]), {"as_of": h["as_of"], "from": h["from"],
                                             "until": h["until"], "source": "query",
                                             "text": h["text"]}
        note = ("no absolute date was found in the query, so today's view was used"
                if not hits else
                "the query names more than one date ({}), so none was picked and "
                "today's view was used".format(", ".join(h["as_of"] for h in hits)))
        return None, {"source": "query", "applied": False, "note": note,
                      "found": [h["as_of"] for h in hits]}
    scope = time_scope(v)
    if scope is None:
        raise ValueError(f"invalid as_of {as_of!r}: use YYYY, YYYY-MM, YYYY-MM-DD or 'query'")
    return scope, {"as_of": v, "from": scope[0], "until": scope[1], "source": "argument"}


def _props_to_obj(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {"_": v}
        except Exception:
            return {}
    return {}


def _classify_chunk_error(exc: Exception) -> str:
    m = str(exc).lower()
    if "have an index" in m:
        return "index_missing"
    if "확장 미가용" in str(exc) or ("extension" in m and "미가용" in str(exc)):
        return "extension_unavailable"
    if "does not exist" in m or ("table" in m and "exist" in m):
        return "not_provisioned"
    return "error"


_STOP_TOKENS = frozenset("""
뭐 뭐야 뭔가 뭔데 무엇 무엇인가 뭡니까 어떻게 어떤 어찌 왜 언제 어디 어디서 누가 누구
얼마나 몇 며칠 인가 인가요 일까 일까요 건가 건가요 하나요 되나요 하죠 알려줘 알려주세요
설명해줘 설명해주세요 정리해줘 보여줘 궁금해 궁금합니다 해줘 해주세요 주세요 대해 대해서
관해 관해서 무슨
what what's whats which who whom whose when where why how is are was were do does did
the a an of about on in to for me tell explain show give please summarize
""".split())


_KO_SUFFIXES = ("이라는", "라는", "에서는", "에게서", "으로는", "에서의", "으로의", "에서", "에게",
                "한테", "부터", "까지", "보다", "처럼", "으로", "이란", "라면", "이는", "과는",
                "와는", "에는", "와의", "과의", "은", "는", "이", "가", "을", "를", "의", "에",
                "도", "만", "로", "와", "과", "란", "야")


def _strip_ko_suffix(tok: str) -> str:
    for suf in _KO_SUFFIXES:
        if len(tok) > len(suf) + 1 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


from store.lexical import _UnicodeSplit

QUERY_SPLIT_RE = _UnicodeSplit("-_")


def normalize_query_tokens(query: str, *, cap: int = 8) -> list[str]:
    raw = [t for t in QUERY_SPLIT_RE.split((query or "").lower()) if t]
    stemmed = [_strip_ko_suffix(t) for t in raw]
    kept = [s for t, s in zip(raw, stemmed)
            if s and t not in _STOP_TOKENS and s not in _STOP_TOKENS]
    if not kept:
        kept = [t for t in stemmed if t]
    out: list[str] = []
    for t in kept:
        if t not in out:
            out.append(t)
    return out[:cap]


LEGACY_CONVENTIONS_DOC_ID = "graph.md"

_CONVENTIONS_PREFIX = LEGACY_CONVENTIONS_DOC_ID + "~"

_OWNER_TAG_RE = re.compile(r"^[0-9a-f]{16}$")

def is_conventions_doc_id(doc_id: str) -> bool:
    if doc_id == LEGACY_CONVENTIONS_DOC_ID:
        return True
    if not doc_id.startswith(_CONVENTIONS_PREFIX):
        return False
    return bool(_OWNER_TAG_RE.match(doc_id[len(_CONVENTIONS_PREFIX):]))

DOC_MIRROR_PREFIX = "concept:doc."

def mirror_id(doc_id: str) -> str:
    return DOC_MIRROR_PREFIX + doc_id

def doc_id_of(node_id: str) -> str:
    return node_id[len(DOC_MIRROR_PREFIX):]

def is_conventions_chunk_id(chunk_id: str) -> bool:
    return is_conventions_doc_id(str(chunk_id or "").rsplit("#", 1)[0])
