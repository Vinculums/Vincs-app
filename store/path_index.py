from __future__ import annotations

import json

from . import pkns, validity
from .subject_path import normalize_subject_path
from .querybase import _props_to_obj

READY_KEY = "path_index"
VALIDITY_LABELS = (("Concept", "concept_id"), ("Record", "record_id"), ("Decision", "decision_id"))
GOVERNING_LABELS = (("Record", "record_id"), ("Decision", "decision_id"))
CODE_KINDS = frozenset({"code"})
_BATCH = 500


def _normalize(value) -> str:
    return normalize_subject_path(value)


def path_of(value: str) -> str:
    return value.rstrip("/")


def subjects(props: dict) -> list[str]:
    values = []
    for key in ("subject_path", "code_ref"):
        raw = props.get(key)
        for v in raw if isinstance(raw, list) else [raw]:
            if isinstance(v, str):
                values.append(v.partition("#")[0] if key == "code_ref" else v)
    return [s for s in dict.fromkeys(_normalize(v) for v in values) if path_of(s)]


def about_code(props: dict) -> bool:
    if props.get("code_ref"):
        return True
    return str(props.get("kind") or props.get("claim_kind") or "").strip().lower() in CODE_KINDS


def chain(path: str) -> list[str]:
    path = path_of(path)
    head, sep, tail = path.partition(":")
    if not sep or len(head) < 2 or "/" in head:
        head, tail, prefix = "", path, ""
    else:
        prefix = head + ":"
    parts = [p for p in tail.split("/")]
    out = []
    for i in range(len(parts), 0, -1):
        rest = "/".join(parts[:i])
        if rest:
            out.append(prefix + rest)
    return out


def key(owner: str | None, path: str) -> str:
    return pkns.key(owner, path_of(path))


def ready(store) -> bool:
    try:
        rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                         {"k": READY_KEY}) or []
    except Exception:
        return False
    return bool(rows) and rows[0].get("v") == "ready"


def enabled(store) -> bool:
    cached = getattr(store, "_path_index_ready", None)
    if cached is None:
        cached = ready(store)
        try:
            store._path_index_ready = cached
        except Exception:
            pass
    return bool(cached)


def mark_ready(store) -> None:
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = 'ready'", {"k": READY_KEY})


def _validity(row: dict, label: str) -> tuple:
    source = _props_to_obj(row.get("props")) if label == "Decision" else row
    return source.get("valid_from"), source.get("valid_until")


def _write_dates(store, label: str, pk: str, rows: list[dict]) -> None:
    for i in range(0, len(rows), _BATCH):
        store.run(f"UNWIND $rows AS row MATCH (n:{label} {{{pk}: row.id}}) "
                  "SET n.valid_from_date = CASE WHEN row.vf = '' THEN NULL ELSE date(row.vf) END, "
                  "n.valid_until_date = CASE WHEN row.vu = '' THEN NULL ELSE date(row.vu) END, "
                  "n.valid_from_prec = row.pf, n.valid_until_prec = row.pu",
                  {"rows": rows[i:i + _BATCH]})


def _write_paths(store, label: str, pk: str, entries: list[tuple[str, str, list[str]]]) -> None:
    if not entries:
        return
    ids = [nid for nid, _o, _s in entries]
    for i in range(0, len(ids), _BATCH):
        store.run(f"MATCH (n:{label})-[g:GOVERNS]->(:Path) WHERE n.{pk} IN $ids DELETE g",
                  {"ids": ids[i:i + _BATCH]})
    nodes: dict[str, dict] = {}
    links: dict[tuple[str, str], dict] = {}
    governs: list[dict] = []
    for nid, owner, subs in entries:
        for sub in subs:
            steps = chain(sub)
            for j, step in enumerate(steps):
                k = key(owner, step)
                nodes.setdefault(k, {"key": k, "owner": owner, "path": step})
                if j + 1 < len(steps):
                    pk_parent = key(owner, steps[j + 1])
                    links.setdefault((pk_parent, k), {"p": pk_parent, "c": k})
            if steps:
                governs.append({"id": nid, "key": key(owner, steps[0]), "subject": sub})
    rows = list(nodes.values())
    for i in range(0, len(rows), _BATCH):
        store.run("UNWIND $rows AS row MERGE (p:Path {key: row.key}) "
                  "SET p.owner_id = row.owner, p.path = row.path", {"rows": rows[i:i + _BATCH]})
    pairs = list(links.values())
    for i in range(0, len(pairs), _BATCH):
        store.run("UNWIND $rows AS row MATCH (p:Path {key: row.p}), (c:Path {key: row.c}) "
                  "MERGE (p)-[:PATH_PARENT_OF]->(c)", {"rows": pairs[i:i + _BATCH]})
    for i in range(0, len(governs), _BATCH):
        store.run(f"UNWIND $rows AS row MATCH (n:{label} {{{pk}: row.id}}), (p:Path {{key: row.key}}) "
                  "MERGE (n)-[g:GOVERNS]->(p) SET g.subject = row.subject",
                  {"rows": governs[i:i + _BATCH]})


def _date_rows(label: str, rows: list[dict], report: dict | None) -> list[dict]:
    out = []
    for r in rows:
        vf, vu = _validity(r, label)
        held = validity.values(vf, vu)
        dvf, dvu = held["valid_from_date"], held["valid_until_date"]
        dvf, dvu = dvf or None, dvu or None
        pvf, pvu = held["valid_from_prec"], held["valid_until_prec"]
        if report is not None:
            for field, raw, parsed in (("valid_from", vf, dvf), ("valid_until", vu, dvu)):
                entry = {"label": label, "id": pkns.strip(r["id"]), "field": field, "value": raw}
                if str(raw or "").strip() and parsed is None:
                    report["unparsed"].append(entry)
                elif validity.stamped(raw):
                    report["stamped"].append(entry)
        out.append({"id": r["id"], "vf": dvf or "", "vu": dvu or "", "pf": pvf, "pu": pvu})
    return out


def sync_nodes(store, label: str, pk: str, rows: list[dict]) -> None:
    if not rows:
        return
    if any(label == lbl for lbl, _ in GOVERNING_LABELS):
        _write_paths(store, label, pk, [
            (r["id"], str(r.get("owner_id") or ""), subjects(_props_to_obj(r.get("props"))))
            for r in rows])


def sync_written(store, label: str, pk: str, key_: str, fields: dict) -> None:
    if not any(label == lbl for lbl, _ in GOVERNING_LABELS):
        return
    sync_nodes(store, label, pk, [{"id": key_, **fields}])


def _raw_rows(store, cypher: str) -> list[dict]:
    try:
        return store.run(cypher, raw=True) or []
    except TypeError:
        return store.run(cypher) or []


def backfill(store) -> dict:
    report: dict = {"dates": {}, "governs": 0, "paths": 0, "unparsed": [], "stamped": []}
    for label, pk in VALIDITY_LABELS + (("_DocMeta", "doc_id"),):
        have = {c for c, _t in (store.table_columns(label) or [])}
        cols = "n.props AS props" if label == "Decision" else ", ".join(
            f"n.{c} AS {c}" if c in have else f"'' AS {c}" for c in ("valid_from", "valid_until"))
        cols += ", n.valid_from_prec IS NULL AND n.valid_until_prec IS NULL AS unheld"
        rows = [r for r in _raw_rows(store, f"MATCH (n:{label}) RETURN n.{pk} AS id, n.owner_id AS owner_id, {cols}")
                if r.pop("unheld") or any(str(v or "").strip() for v in _validity(r, label))]
        dated = _date_rows(label, rows, report)
        _write_dates(store, label, pk, dated)
        report["dates"][label] = sum(1 for d in dated if d["vf"] or d["vu"])
    for label, pk in GOVERNING_LABELS:
        rows = _raw_rows(store, f"MATCH (n:{label}) RETURN n.{pk} AS id, n.owner_id AS owner_id, "
                                "n.props AS props")
        entries = []
        for r in rows:
            subs = subjects(_props_to_obj(r.get("props")))
            if subs:
                entries.append((r["id"], str(r.get("owner_id") or ""), subs))
        _write_paths(store, label, pk, entries)
        report["governs"] += sum(len(s) for _i, _o, s in entries)
    report["paths"] = int((store.run("MATCH (p:Path) RETURN count(p) AS c") or [{"c": 0}])[0]["c"])
    mark_ready(store)
    try:
        store._path_index_ready = True
    except Exception:
        pass
    return report


def strip_decision_validity_props(store) -> dict:
    rows = store.run(
        "MATCH (n:Decision) RETURN n.decision_id AS id, n.owner_id AS owner_id, n.props AS props, "
        "n.valid_from_date AS vfd, n.valid_until_date AS vud, "
        "n.valid_from_prec AS vfp, n.valid_until_prec AS vup") or []
    need_dates: list[dict] = []
    need_strip: list[dict] = []
    for r in rows:
        clean, vf, vu, had = validity.strip_props_json(r.get("props"))
        if not had:
            continue
        key_ = pkns.key(r.get("owner_id"), r["id"])
        held = validity.values(vf, vu)
        have_vf = str(r.get("vfd") or "")
        have_vu = str(r.get("vud") or "")
        if (have_vf != held["valid_from_date"] or have_vu != held["valid_until_date"]
                or r.get("vfp") != held["valid_from_prec"] or r.get("vup") != held["valid_until_prec"]):
            need_dates.append({"id": key_, "vf": held["valid_from_date"], "vu": held["valid_until_date"],
                               "pf": held["valid_from_prec"], "pu": held["valid_until_prec"]})
        need_strip.append({"id": key_, "props": clean})
    if need_dates:
        _write_dates(store, "Decision", "decision_id", need_dates)
    for i in range(0, len(need_strip), _BATCH):
        store.run("UNWIND $rows AS row MATCH (n:Decision {decision_id: row.id}) SET n.props = row.props",
                  {"rows": need_strip[i:i + _BATCH]})
    return {"backfilled": len(need_dates), "stripped": len(need_strip)}


def report_text(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, sort_keys=True, default=str)
