# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
from typing import Any, Callable

from . import embedded_schema as _schema
from . import validity as _validity
from .backend import operation

_DUMP_VERSION = 2


def _narrow_to_existing(store, table: str, wanted: list[str], probe: str) -> list[str] | None:
    columns = operation(store, "table_columns")
    info = columns(table) if columns is not None else None
    if info:
        have = {name for name, _ in info}
        return [c for c in wanted if c in have]
    try:
        store.run(probe)
    except Exception:
        return None
    raise RuntimeError(
        f"{table}: 전량 투영이 실패했는데 실제 열 목록을 알아낼 수 없다 — "
        "빈 집합으로 넘기면 이 라벨의 행이 조용히 사라진다")


def export_store(store, *, raw: bool = False, skip: tuple[str, ...] = ()) -> dict:
    def _q(q: str):
        return store.run(q, raw=True) if raw else store.run(q)

    node_specs = _schema.node_table_specs()
    nodes: dict[str, list[dict]] = {}
    for label, spec in node_specs.items():
        if label in skip:
            continue
        cols = spec["cols"]
        proj = ", ".join(f"n.{c} AS {c}" for c in cols)
        try:
            rows = _q(f"MATCH (n:{label}) RETURN {proj}")
        except Exception:
            have = _narrow_to_existing(store, label, cols,
                                       f"MATCH (n:{label}) RETURN count(n) AS c")
            if have is None:
                rows = []
            elif spec["pk"] not in have:
                raise RuntimeError(f"{label}: pk {spec['pk']} 열이 없다 — 이관 불가")
            else:
                proj = ", ".join(f"n.{c} AS {c}" for c in have)
                rows = _q(f"MATCH (n:{label}) RETURN {proj}")
        nodes[label] = rows or []
    edges: list[dict] = []
    for spec in _schema.rel_table_specs():
        label, src, dst, props = spec["label"], spec["from"], spec["to"], spec["props"]
        src_pk = node_specs[src]["pk"]
        dst_pk = node_specs[dst]["pk"]
        proj = [f"a.{src_pk} AS _from", f"b.{dst_pk} AS _to"]
        proj += [f"r.{p} AS {p}" for p in props]
        try:
            rows = _q(
                f"MATCH (a:{src})-[r:{label}]->(b:{dst}) RETURN {', '.join(proj)}")
        except Exception:
            have = _narrow_to_existing(
                store, label, list(props),
                f"MATCH ()-[r:{label}]->() RETURN count(r) AS c")
            if have is None:
                rows = []
            else:
                proj = [f"a.{src_pk} AS _from", f"b.{dst_pk} AS _to"]
                proj += [f"r.{p} AS {p}" for p in have]
                rows = _q(
                    f"MATCH (a:{src})-[r:{label}]->(b:{dst}) RETURN {', '.join(proj)}")
        for r in rows or []:
            edges.append({"label": label, "from": r.pop("_from"),
                          "to": r.pop("_to"), "from_label": src, "to_label": dst,
                          "props": r})
    return {"dump_version": _DUMP_VERSION, "schema_version": _schema.SCHEMA_VERSION,
            "nodes": nodes, "edges": edges, "meta": _export_meta(store, raw=raw)}


def _export_meta(store, *, raw: bool = False) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for label, spec in _schema.meta_table_specs().items():
        proj = ", ".join(f"n.{c} AS {c}" for c in spec["cols"])
        try:
            q = f"MATCH (n:{label}) RETURN {proj}"
            out[label] = (store.run(q, raw=True) if raw else store.run(q)) or []
        except Exception:
            out[label] = []
    return out


_META_SKIP = {("_SchemaMeta", "schema_version")}


def _import_meta(store, meta: dict[str, list[dict]]) -> int:
    n = 0
    for label, spec in _schema.meta_table_specs().items():
        pk, cols = spec["pk"], spec["cols"]
        setc = _set_clause(cols, pk)
        for row in meta.get(label) or []:
            if (label, row.get(pk)) in _META_SKIP:
                continue
            store.run(f"MERGE (n:{label} {{{pk}: ${pk}}}){setc}", _row_params(_held(label, row), cols))
            n += 1
    return n


def _held(label: str, row: dict) -> dict:
    if label not in ("Concept", "Record", "Decision", "_DocMeta"):
        return row
    if label == "Decision":
        clean, vf, vu, had = _validity.strip_props_json(row.get("props"))
        out = {**row, "props": clean} if had else row
        if row.get("valid_from_prec") is not None or row.get("valid_until_prec") is not None or not had:
            return out
        return {**out, **_validity.values(vf, vu)}
    if row.get("valid_from_prec") is not None or row.get("valid_until_prec") is not None:
        return row
    vf, vu = row.get("valid_from"), row.get("valid_until")
    if vf in (None, "") and vu in (None, ""):
        return row
    return {**row, **_validity.values(vf, vu)}


def _row_params(row: dict, cols: list[str]) -> dict:
    return {c: _validity.param(c, row.get(c)) for c in cols}


def _set_clause(cols: list[str], pk: str) -> str:
    setters = [f"n.{c} = " + (_validity.cast_value(c, f"${c}") if _validity.is_cast(c) else f"${c}")
               for c in cols if c != pk]
    return (" SET " + ", ".join(setters)) if setters else ""


def import_store(store, dump: dict, *, dim: int) -> dict:
    store.provision(dim=dim)
    node_specs = _schema.node_table_specs()
    n_count = e_count = 0
    for label, rows in (dump.get("nodes") or {}).items():
        spec = node_specs.get(label)
        if not spec:
            continue
        pk, cols = spec["pk"], spec["cols"]
        setc = _set_clause(cols, pk)
        for row in rows:
            params = _row_params(_held(label, row), cols)
            store.run(f"MERGE (n:{label} {{{pk}: ${pk}}}){setc}", params)
            n_count += 1
    rel_by_label: dict[str, list[dict]] = {}
    for s in _schema.rel_table_specs():
        rel_by_label.setdefault(s["label"], []).append(s)
    for edge in dump.get("edges") or []:
        specs = rel_by_label.get(edge["label"])
        if not specs:
            continue
        want = (edge.get("from_label"), edge.get("to_label"))
        if all(want):
            specs = [s for s in specs if (s["from"], s["to"]) == want] or specs
        props = edge.get("props") or {}
        setr = (" SET " + ", ".join(f"r.{p} = $much_{p}" for p in props)) if props else ""
        params = {"_s": edge["from"], "_d": edge["to"]}
        params.update({f"much_{p}": v for p, v in props.items()})
        for spec in specs:
            src, dst = spec["from"], spec["to"]
            src_pk, dst_pk = node_specs[src]["pk"], node_specs[dst]["pk"]
            store.run(
                f"MATCH (a:{src}), (b:{dst}) "
                f"WHERE a.{src_pk} = $_s AND b.{dst_pk} = $_d "
                f"MERGE (a)-[r:{edge['label']}]->(b){setr}", params)
        e_count += 1
    meta_count = _import_meta(store, dump.get("meta") or {})
    if n_count > 0:
        from . import identifiers
        identifiers.reset_ready(store)
        identifiers.backfill_identifiers(store, apply=True)
    return {"nodes": n_count, "edges": e_count, "meta": meta_count}


def rebuild_store(src, dst, *, model: str, dim: int,
                  requeue: Callable[[Any, str], dict]) -> dict:
    from . import pkns

    discard = ("ChunkVec", "NodeVec")
    dump = export_store(src, raw=pkns.enabled(), skip=discard)
    if pkns.enabled():
        specs = _schema.node_table_specs()
        for label in ("Concept", "Record", "Decision", "Episode", "Bridge", "Entity"):
            pk = specs[label]["pk"]
            bare = [r.get(pk) for r in dump["nodes"].get(label) or []
                    if r.get(pk) and pkns.SEP not in str(r.get(pk))]
            if bare:
                raise RuntimeError(
                    f"{label}: 네임스페이싱이 켜진 런타임인데 논리 키 행이 {len(bare)}건이다"
                    f"(예: {bare[0]!r}). 재구축은 키를 고치지 못한다 — "
                    "scripts/migrate_pk_namespacing.py 로 먼저 합성할 것")
    dropped, node_dropped = (_count_rows(src, label) for label in discard)
    stats = import_store(dst, dump, dim=dim)
    dst.ensure_search_indexes(dim=dim)
    sw = requeue(dst, model)
    docs = dst.run("MATCH (d:_DocMeta) RETURN count(d) AS c") or []
    return {"model": model, "dim": dim, "vectors_dropped": dropped,
            "node_vectors_dropped": node_dropped,
            "nodes": stats["nodes"], "edges": stats["edges"], "meta": stats["meta"],
            "docs": int(docs[0]["c"]) if docs else 0,
            "requeued": sw.get("requeued", 0)}


def _count_rows(store, label: str) -> int:
    try:
        rows = store.run(f"MATCH (n:{label}) RETURN count(n) AS c") or []
    except Exception:
        return 0
    return int(rows[0]["c"]) if rows else 0


def vector_dim(store, table: str = "ChunkVec") -> int | None:
    columns = operation(store, "table_columns")
    for name, typ in (columns(table) if columns is not None else None) or []:
        if name == "embedding":
            m = re.search(r"(\d+)", typ)
            return int(m.group(1)) if m else None
    return None


def migrate_dim_if_needed(data_dir: str, *, model: str, target_dim: int,
                          requeue: Callable[[Any, str], dict]) -> dict:
    import os
    import time

    from . import persistence
    from .backend import open_store
    from .config import load_config

    out: dict = {"kind": "embed.dim.migrate", "data": data_dir, "model": model,
                 "target_dim": target_dim, "changed": False}
    if not os.path.exists(data_dir):
        out["note"] = "no store yet — provision at boot creates it at the target width"
        return out
    t0 = time.perf_counter()
    src = open_store(load_config({"data_dir": data_dir}))
    if src is None:
        raise RuntimeError("store open failed (driver)")
    out_dir = f"{data_dir}.rebuild-{target_dim}"
    try:
        cur = vector_dim(src, "ChunkVec")
        out["current_dim"] = cur
        if cur is None:
            out["note"] = "ChunkVec not provisioned — nothing to migrate"
            return out
        if cur == target_dim:
            return out
        for part, _req in persistence._parts(out_dir):
            persistence._rm(part)
        dst = open_store(load_config({"data_dir": out_dir, "embedding_model": model}))
        if dst is None:
            raise RuntimeError("rebuild target open failed (driver)")
        try:
            dst.provision(dim=target_dim)
            res = rebuild_store(src, dst, model=model, dim=target_dim, requeue=requeue)
        finally:
            dst.close()
    finally:
        src.close()
    if res["docs"] != res["requeued"]:
        for part, _req in persistence._parts(out_dir):
            persistence._rm(part)
        raise RuntimeError(f"rebuild requeued {res['requeued']} of {res['docs']} documents — "
                           "the new store is discarded and the old one stays in place")
    keep = f"{data_dir}.pre-{cur}"
    for part, _req in persistence._parts(keep):
        persistence._rm(part)
    for part, _req in persistence._parts(data_dir):
        if os.path.exists(part):
            os.replace(part, keep + part[len(data_dir):])
    for part, _req in persistence._parts(out_dir):
        if os.path.exists(part):
            os.replace(part, data_dir + part[len(out_dir):])
    out.update(res)
    out.update(changed=True, previous_dim=cur, kept=keep,
               wall_s=round(time.perf_counter() - t0, 2))
    snap = persistence.resolve_snapshot_path()
    if snap:
        import shutil
        from .synced_copy import copy_tree
        vol = f"{snap}.pre-{cur}"
        try:
            for part, _req in persistence._parts(vol):
                persistence._rm(part)
            for part, _req in persistence._parts(keep):
                if os.path.isdir(part):
                    copy_tree(part, vol + part[len(keep):], copy_function=shutil.copyfile)
                elif os.path.exists(part):
                    shutil.copyfile(part, vol + part[len(keep):])
            out["kept_on_volume"] = vol
        except Exception as exc:                               # noqa: BLE001
            out["kept_on_volume_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _main_rebuild(args, open_store, load_config, requeue) -> int:
    import os
    import sys

    if not (args.out and args.model):
        print("[ERROR] rebuild 에는 --out 과 --model 이 필요하다", file=sys.stderr)
        return 2
    if os.path.exists(args.out):
        print(f"[ERROR] 대상이 이미 있다: {args.out}", file=sys.stderr)
        return 2
    src = open_store(load_config())
    dst_cfg = load_config({"data_dir": args.out, "embedding_model": args.model})
    dst = open_store(dst_cfg)
    if src is None or dst is None:
        print("[ERROR] 스토어 연결 실패 (드라이버/자격 확인).", file=sys.stderr)
        return 1
    try:
        out = rebuild_store(src, dst, model=args.model, dim=dst_cfg.embedding_dim,
                            requeue=requeue)
    finally:
        src.close()
        dst.close()
    print(f"[rebuild] → {args.out} · dim={out['dim']} 노드 {out['nodes']} · 엣지 "
          f"{out['edges']} · 메타 {out['meta']} · 문서 {out['docs']} · 재큐 "
          f"{out['requeued']} · 버린 벡터 {out['vectors_dropped']}")
    if out["docs"] != out["requeued"]:
        print(f"[ERROR] 재큐가 문서 수와 다르다({out['requeued']} != {out['docs']}) "
              "— 재임베딩이 일부/전부 일어나지 않는다", file=sys.stderr)
        return 1
    return 0


def main() -> None:
    import argparse
    import sys
    from .backend import open_store
    from .config import load_config

    ap = argparse.ArgumentParser(
        description="Vinc 논리 스토어 이관(T4) — 데이터 디렉토리 간 export/import.")
    ap.add_argument("mode", choices=["export", "import", "rebuild"])
    ap.add_argument("--file", help="덤프 JSON 경로(export/import 필수)")
    ap.add_argument("--out", help="rebuild 대상 데이터 디렉토리(비어 있어야 한다)")
    ap.add_argument("--model", help="rebuild 후 임베딩 모델(HF id)")
    args = ap.parse_args()

    if args.mode == "rebuild":
        print("[ERROR] rebuild 는 `python -m api.cli store-rebuild --out … --model …` 로 "
              "옮겨졌다 — store 층은 재큐 정책을 모른다", file=sys.stderr)
        sys.exit(2)
    if not args.file:
        ap.error("--file 이 필요하다")

    cfg = load_config()
    store = open_store(cfg)
    if store is None:
        print("[ERROR] 스토어 연결 실패 (드라이버/자격 확인).", file=sys.stderr)
        sys.exit(1)
    try:
        if args.mode == "export":
            dump = export_store(store)
            with open(args.file, "w", encoding="utf-8") as f:
                json.dump(dump, f, ensure_ascii=False)
            nn = sum(len(v) for v in dump["nodes"].values())
            print(f"[export] 드라이버={store.driver_name} 노드 {nn} · 엣지 "
                  f"{len(dump['edges'])} → {args.file}")
        else:
            with open(args.file, encoding="utf-8") as f:
                dump = json.load(f)
            stats = import_store(store, dump, dim=cfg.embedding_dim)
            print(f"[import] 드라이버={store.driver_name} 노드 {stats['nodes']} · "
                  f"엣지 {stats['edges']} ← {args.file}")
    finally:
        store.close()


if __name__ == "__main__":
    main()


COPY_BATCH = 500


def _batches(rows: list, n: int):
    for i in range(0, len(rows), n):
        yield rows[i:i + n]


def _filled(v) -> bool:
    return v is not None and v != []


def _merge_rows(label: str, pk: str, cols: list[str], part: list[dict]) -> tuple[str, dict]:
    part = [_held(label, r) for r in part]
    use = [c for c in cols if c != pk and any(_filled(r.get(c)) for r in part)]
    dated = {n for n, t in (_schema._NODE_TABLES.get(label) or {}).get("cols", []) if t == "DATE"}
    dated -= {c for c in use if _validity.is_cast(c)}
    sets = ", ".join(f"n.{c} = date(row.{c})" if c in dated else f"n.{c} = " + _validity.cast_value(c, f"row.{c}")
                     for c in use)
    q = f"UNWIND $rows AS row MERGE (n:{label} {{{pk}: row.{pk}}})" + (f" SET {sets}" if sets else "")
    return q, {"rows": [{c: (_date_text(r.get(c)) if c in dated else _validity.param(c, r.get(c)))
                         for c in [pk, *use]} for r in part]}


def _date_text(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def copy_store(src, dst, *, dim: int, batch: int = COPY_BATCH, progress=None) -> dict:
    from . import pkns
    raw = pkns.enabled()
    dump = export_store(src, raw=raw)
    want = vector_dim(src)
    if want is not None and want != dim and (dump["nodes"].get("ChunkVec") or dump["nodes"].get("NodeVec")):
        raise RuntimeError(f"vector width differs: source {want}, target {dim}")
    dst.provision(dim=dim)
    node_specs = _schema.node_table_specs()
    total = sum(len(r) for r in dump["nodes"].values()) + len(dump["edges"]) \
        + sum(len(r) for r in dump["meta"].values())
    done = 0

    def _tick(n):
        nonlocal done
        done += n
        if progress:
            progress(done, total)

    def _w(q, params):
        return dst.run(q, params, raw=True) if raw else dst.run(q, params)

    for label, rows in dump["nodes"].items():
        spec = node_specs.get(label)
        if not spec or not rows:
            continue
        for part in _batches(rows, batch):
            _w(*_merge_rows(label, spec["pk"], spec["cols"], part))
            _tick(len(part))
    groups: dict[tuple, list[dict]] = {}
    for e in dump["edges"]:
        key = (e["label"], e["from_label"], e["to_label"], tuple(sorted(e.get("props") or {})))
        groups.setdefault(key, []).append(e)
    for (label, fl, tl, props), edges in groups.items():
        fpk, tpk = node_specs[fl]["pk"], node_specs[tl]["pk"]
        for part in _batches(edges, batch):
            use = [p for p in props if any(_filled((e.get("props") or {}).get(p)) for e in part)]
            sets = ", ".join(f"r.{p} = row.p_{p}" for p in use)
            q = (f"UNWIND $rows AS row MATCH (a:{fl}), (b:{tl}) WHERE a.{fpk} = row.s AND b.{tpk} = row.d "
                 f"MERGE (a)-[r:{label}]->(b)" + (f" SET {sets}" if sets else ""))
            _w(q, {"rows": [{"s": e["from"], "d": e["to"],
                             **{f"p_{p}": (e.get("props") or {}).get(p) for p in use}} for e in part]})
            _tick(len(part))
    for label, spec in _schema.meta_table_specs().items():
        pk, cols = spec["pk"], spec["cols"]
        rows = [r for r in dump["meta"].get(label) or [] if (label, r.get(pk)) not in _META_SKIP]
        if not rows:
            continue
        for part in _batches(rows, batch):
            _w(*_merge_rows(label, pk, cols, part))
            _tick(len(part))
    dst.ensure_search_indexes(dim=dim)
    from . import identifiers
    identifiers.reset_ready(dst)
    src_tables = src.table_names() if hasattr(src, "table_names") else set()
    if "_IdentifierIndex" in src_tables and identifiers.index_ready(src, None):
        dspec = _schema.derived_table_specs()["_IdentifierIndex"]
        dcols = dspec["cols"]
        proj = ", ".join(f"n.{c} AS {c}" for c in dcols)
        q = f"MATCH (n:_IdentifierIndex) RETURN {proj}"
        id_rows = (src.run(q, raw=True) if raw else src.run(q)) or []
        for part in _batches(id_rows, batch):
            _w(*_merge_rows("_IdentifierIndex", dspec["pk"], dcols, part))
    elif any(dump["nodes"].values()):
        identifiers.backfill_identifiers(dst, apply=True)
    else:
        identifiers.mark_ready(dst, None)
    return verify_copy(dump, dst, raw=raw, batch=batch)


def verify_copy(dump: dict, dst, *, raw: bool = False, batch: int = COPY_BATCH) -> dict:
    def _r(q, params):
        return dst.run(q, params, raw=True) if raw else dst.run(q, params)

    node_specs = _schema.node_table_specs()
    tables: dict[str, dict] = {}
    missing = 0

    def _count(label: str, pk: str, keys: list) -> int:
        found = 0
        for part in _batches(keys, batch):
            rows = _r(f"UNWIND $ks AS k MATCH (n:{label}) WHERE n.{pk} = k RETURN count(n) AS c",
                      {"ks": part}) or [{"c": 0}]
            found += int(rows[0]["c"])
        return found

    for label, rows in dump["nodes"].items():
        if not rows or label not in node_specs:
            continue
        pk = node_specs[label]["pk"]
        keys = sorted({r[pk] for r in rows if r.get(pk) is not None})
        found = _count(label, pk, keys)
        tables[label] = {"source": len(keys), "found": found}
        missing += max(0, len(keys) - found)
    for label, spec in _schema.meta_table_specs().items():
        pk = spec["pk"]
        keys = sorted({r[pk] for r in dump["meta"].get(label) or []
                       if r.get(pk) is not None and (label, r.get(pk)) not in _META_SKIP})
        if not keys:
            continue
        found = _count(label, pk, keys)
        tables[label] = {"source": len(keys), "found": found}
        missing += max(0, len(keys) - found)
    groups: dict[tuple, set] = {}
    for e in dump["edges"]:
        groups.setdefault((e["label"], e["from_label"], e["to_label"]), set()).add((e["from"], e["to"]))
    edge_tables: dict[str, dict] = {}
    for (label, fl, tl), pairs in groups.items():
        fpk, tpk = node_specs[fl]["pk"], node_specs[tl]["pk"]
        found = 0
        for part in _batches(sorted(pairs), batch):
            rows = _r(f"UNWIND $ps AS p MATCH (a:{fl})-[r:{label}]->(b:{tl}) "
                      f"WHERE a.{fpk} = p.s AND b.{tpk} = p.d RETURN count(DISTINCT [a.{fpk}, b.{tpk}]) AS c",
                      {"ps": [{"s": s, "d": d} for s, d in part]}) or [{"c": 0}]
            found += int(rows[0]["c"])
        t = edge_tables.setdefault(label, {"source": 0, "found": 0})
        t["source"] += len(pairs)
        t["found"] += found
        missing += max(0, len(pairs) - found)
    return {"tables": tables, "edges": edge_tables, "missing": missing,
            "nodes": sum(len(r) for r in dump["nodes"].values()), "edge_rows": len(dump["edges"])}
