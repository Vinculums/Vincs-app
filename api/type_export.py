from __future__ import annotations

import re
from pathlib import Path

from store import schema_file, temporal_predicate
from store.querybase import time_scope

from . import type_contract as tc
from .type_cache import Taxonomy, _relation_ref

DATA_NS = "https://vincs.io/data#"
PREFIX = "vinc-data"
OWL_NAME = "vinc-data.owl.ttl"
SHACL_NAME = "vinc-data.shapes.ttl"
_SCHEMA_TOKEN = re.compile(r"(?<![\w-])vinc:")


def _local(nid: str) -> str:
    body = nid.split(":", 1)[1]
    return body.split(".", 1)[1] if "." in body else body


def schema_doc(tax: Taxonomy) -> dict:
    edges, axioms = {}, {}
    for r, info in tax.relations.items():
        name = _local(r)
        ax = {}
        for k in ("symmetric", "transitive"):
            if info[k]:
                ax[k] = True
        p = tax.definitions.get(r, {})
        for k in ("asymmetric", "irreflexive"):
            if p.get(k) is True:
                ax[k] = True
        if p.get("at_most_one") in ("parent", "child"):
            ax["at_most_one"] = p["at_most_one"]
        if info["super_relations"]:
            direct = tc._relation_name(_relation_ref(p.get("sub_relation_of")))
            if direct:
                ax["sub_relation_of"] = direct
        if info["domain"] and info["range"]:
            edges[name] = {"from": [_local(t) for t in info["domain"]], "to": [_local(t) for t in info["range"]]}
        else:
            ax["derived"] = True
        axioms[name] = ax
    return {"edges": edges, "axioms": {"relations": axioms}}


def _to_data_ns(text: str) -> str:
    text = text.replace(schema_file.ns, DATA_NS).replace(f"<{schema_file.ns.rstrip('#')}>", f"<{DATA_NS.rstrip('#')}>")
    return _SCHEMA_TOKEN.sub(f"{PREFIX}:", text)


def _q(nid: str) -> str:
    return f"{PREFIX}:{_local(nid)}"


def _disjoint_pairs(tax: Taxonomy) -> list:
    return sorted({tuple(sorted((a, b))) for a in tax.types
                   for b in tc._names(tax.definitions.get(a, {}), "disjoint_with") if b in tax.types})


def _disjoint_map(tax: Taxonomy) -> dict:
    out: dict = {}
    for a, b in _disjoint_pairs(tax):
        out.setdefault(a, set()).add(b)
        out.setdefault(b, set()).add(a)
    return out


def entity_counts(store, owner: str, day: str) -> dict:
    rows = store.run("MATCH (e:Entity) WHERE e.owner_id = $o AND e.types IS NOT NULL AND "
                     f"{temporal_predicate.overlap('e')} UNWIND e.types AS x WITH e, lower(trim(x)) AS t "
                     "RETURN t AS t, count(DISTINCT e.entity_id) AS n",
                     {"o": owner, **temporal_predicate.params(time_scope(day))}) or []
    out: dict = {}
    for r in rows:
        name = str(r.get("t") or "").strip()
        if name:
            tid = tc.type_id(name)
            out[tid] = out.get(tid, 0) + int(r.get("n") or 0)
    return out


def decision_counts(tax: Taxonomy, decisions: list) -> dict:
    seen: dict = {}
    for did, target, props in decisions:
        if target in tax.types and tc.valid_at(props, tax.as_of):
            seen.setdefault(target, set()).add(did)
    return {t: len(ds) for t, ds in seen.items()}


def render_owl(tax: Taxonomy) -> str:
    head = _to_data_ns(schema_file.render_owl(schema_doc(tax))).rstrip("\n")
    lines = [head, ""]
    lines += [f"{_q(t)} a owl:Class ." for t in sorted(tax.types)]
    for t in sorted(tax.types):
        lines += [f"{_q(t)} rdfs:subClassOf {_q(p)} ." for p in sorted(tax.parents.get(t, ()))]
    lines += [f"{_q(a)} owl:disjointWith {_q(b)} ." for a, b in _disjoint_pairs(tax)]
    for r, info in sorted(tax.relations.items()):
        if info["inverse"] and r < info["inverse"]:
            lines.append(f"{_q(r)} owl:inverseOf {_q(info['inverse'])} .")
    return "\n".join(lines) + "\n"


def render_shacl(tax: Taxonomy) -> str:
    return _to_data_ns(schema_file.render_shacl(schema_doc(tax)))


def export(tax: Taxonomy, out_dir: Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in ((OWL_NAME, render_owl(tax)), (SHACL_NAME, render_shacl(tax))):
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


FORMATS = ("json", "owl", "shacl")


def _status(target: str, tax: Taxonomy, decisions: list) -> str:
    if target in tax.types or target in tax.relations:
        return "ratified"
    started = [p for _, t, p in decisions if t == target and tc._day(p.get("valid_from")) <= tax.as_of]
    return "ended" if started else "proposed"


def listing(tax: Taxonomy, rows, entities: dict | None = None) -> dict:
    types, relations = [], []
    disjoint, decided, entities = _disjoint_map(tax), decision_counts(tax, rows.decisions), entities or {}
    for nid in sorted(rows.concepts):
        if not tc.is_vocab_id(nid):
            continue
        row = {"id": nid, "name": _local(nid), "status": _status(nid, tax, rows.decisions)}
        if tc.is_type_id(nid):
            if nid in tax.types:
                row["parents"] = sorted(_local(p) for p in tax.parents.get(nid, ()))
                row["disjoint"] = sorted(disjoint.get(nid, ()))
                row["entities"] = entities.get(nid, 0)
                row["decisions"] = decided.get(nid, 0)
            types.append(row)
        else:
            info = tax.relations.get(nid)
            if info:
                row.update({"domain": [_local(t) for t in info["domain"]],
                            "range": [_local(t) for t in info["range"]],
                            **({"inverse": _local(info["inverse"])} if info["inverse"] else {})})
            relations.append(row)
    return {"as_of": tax.as_of, "types": types, "relations": relations}


def read(store, owner: str, fmt: str = "json", as_of: str | None = None, *, space: str = "") -> dict:
    from . import type_cache
    tax = type_cache.taxonomy(store, owner, space=space, as_of=as_of)
    if fmt == "owl":
        return {"format": fmt, "as_of": tax.as_of, "prefix": PREFIX, "namespace": DATA_NS, "text": render_owl(tax)}
    if fmt == "shacl":
        return {"format": fmt, "as_of": tax.as_of, "prefix": PREFIX, "namespace": DATA_NS, "text": render_shacl(tax)}
    return {"format": "json", **listing(tax, type_cache.read(store, owner), entity_counts(store, owner, tax.as_of))}
