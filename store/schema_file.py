from __future__ import annotations

import json
import sys
import types
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "schema" / "vinc.schema.yaml"
store_module = PATH.parent.parent / "store" / "schema_gen.py"
api_module = PATH.parent.parent / "api" / "node_schema_gen.py"
owl_file = PATH.parent / "vinc.owl.ttl"
shacl_file = PATH.parent / "vinc.shapes.ttl"
ns = "https://vincs.io/schema#"


_axiom_keys = frozenset({"symmetric", "asymmetric", "irreflexive", "transitive", "at_most_one",
                        "sub_relation_of", "derived"})
_simple_only = ("irreflexive", "asymmetric", "at_most_one")


class AxiomError(ValueError):
    pass


def load(path: Path = PATH) -> dict:
    text = path.read_text(encoding="utf-8")
    doc = json.loads("\n".join(l for l in text.splitlines() if not l.startswith("#")))
    check_axioms(doc)
    return doc


def non_simple(relations: dict) -> set[str]:
    out = {r for r, a in relations.items() if a.get("transitive")}
    grew = True
    while grew:
        grew = False
        for r, a in relations.items():
            if r not in out and any(relations.get(s, {}).get("sub_relation_of") == r for s in out):
                out.add(r)
                grew = True
    return out


def check_axioms(doc: dict) -> None:
    ax = doc.get("axioms")
    if ax is None:
        return
    labels = doc.get("labels", {})
    edges = doc.get("edges", {})
    for k in ax.get("disjoint_node_kinds", []):
        if k not in labels:
            raise AxiomError(f"disjoint node kind {k} is not a label")
    rels = ax.get("relations", {})
    for r, a in rels.items():
        extra = set(a) - _axiom_keys
        if extra:
            raise AxiomError(f"{r}: unknown axiom {sorted(extra)}")
        if a.get("derived"):
            if r in edges:
                raise AxiomError(f"{r}: a derived relation must not be a stored edge")
        elif r not in edges:
            raise AxiomError(f"{r}: not a stored edge and not derived")
        sup = a.get("sub_relation_of")
        if sup is not None and sup not in rels:
            raise AxiomError(f"{r}: sub_relation_of {sup} is not declared")
        if a.get("at_most_one") not in (None, "parent", "child"):
            raise AxiomError(f"{r}: at_most_one must be parent or child")
        if a.get("symmetric") and a.get("asymmetric"):
            raise AxiomError(f"{r}: symmetric and asymmetric")
    for r in rels:
        cur, path = r, []
        while cur is not None:
            if cur in path:
                raise AxiomError(f"{r}: sub_relation_of cycle")
            path.append(cur)
            cur = rels[cur].get("sub_relation_of")
    for r in sorted(non_simple(rels)):
        bad = [k for k in _simple_only if rels[r].get(k)]
        if bad:
            raise AxiomError(f"{r}: {', '.join(bad)} needs a simple relation, "
                             f"but {r} is transitive or has a transitive sub-relation")


def _labels(v):
    return v if isinstance(v, str) or v is None else tuple(v)


def _pairs(v) -> tuple:
    return tuple(tuple(p) for p in v)


def _block(name: str, ann: str, value) -> list[str]:
    if isinstance(value, dict) and value:
        lines = [f"{name}: {ann} = {{"]
        lines += [f"    {k!r}: {v!r}," for k, v in value.items()]
        return lines + ["}"]
    if isinstance(value, list | tuple) and value:
        o, c = ("[", "]") if isinstance(value, list) else ("(", ")")
        return [f"{name}: {ann} = {o}"] + [f"    {v!r}," for v in value] + [c]
    return [f"{name}: {ann} = {value!r}"]


def _set_text(pairs) -> str:
    return "{" + ", ".join(repr(p) for p in pairs) + "}"


def render_store_module(doc: dict) -> str:
    c = doc["constants"]
    v = doc["versions"]
    groups = {g: {l: {"pk": s["key"], "cols": list(s["columns"].items())}
                  for l, s in doc["labels"].items() if s["group"] == g}
              for g in ("node", "meta", "derived")}
    rels = []
    for l, e in doc["edges"].items():
        if "pairs" in e:
            src, dst = _pairs(e["pairs"]), None
        else:
            src, dst = _labels(e["from"]), _labels(e["to"])
        rels.append((l, src, dst, list(e["columns"].items())))
    out = ["from __future__ import annotations", "", f"schema_version = {doc['version']}"]
    out += [f"path_index_version = {v['path_index']}",
            f"node_vec_rekey_version = {v['node_vec_rekey']}",
            f"episode_time_backfill_version = {v['episode_time_backfill']}",
            f"domain_hierarchy_version = {v['domain_hierarchy']}",
            f"validity_precision_version = {v['validity_precision']}",
            f"decision_validity_version = {v['decision_validity']}",
            f"validity_strings_drop_version = {v['validity_strings_drop']}",
            f"entity_types_version = {v['entity_types']}", ""]
    for name, g in (("node_tables", "node"), ("meta_tables", "meta"), ("derived_tables", "derived")):
        out += _block(name, "dict[str, dict]", groups[g]) + [""]
    out += _block("tracked_labels", "tuple[str, ...]", tuple(c["tracked"])) + [""]
    out += _block("edge_birth_rels", "tuple[str, ...]", tuple(c["edge_birth"])) + [""]
    out += _block("index_rels", "tuple[str, ...]", tuple(c["index_rels"])) + [""]
    out += _block("evidence_rels_v3", "tuple[str, ...]", tuple(c["evidence_rels_v3"])) + [""]
    out += _block("page_labels", "tuple[str, ...]", tuple(c["page_labels"])) + [""]
    out += _block("semantic_labels", "tuple[str, ...]", tuple(c["semantic_labels"])) + [""]
    out += [f"louvain_projected_rel = {c['louvain_rel']!r}"]
    out += _block("louvain_projected_labels", "tuple[str, ...]", tuple(c["louvain_labels"])) + [""]
    out += _block("rel_tables", "list[tuple]", rels) + [""]
    for name, key in (("v22_pairs", "v22_pairs"), ("standard_record_pairs", "standard_record_pairs")):
        out += [f"{name}: dict[str, set[tuple[str, str]]] = {{"]
        out += [f"    {k!r}: {_set_text(_pairs(p))}," for k, p in c[key].items()]
        out += ["}", ""]
    out += _block("migrations", "tuple[tuple[int, tuple[str, ...]], ...]",
                  tuple((m["version"], tuple(m["statements"])) for m in doc["migrations"]))
    out += [""] + _block("drops", "tuple[tuple[int, tuple[tuple[str, tuple[str, ...]], ...]], ...]",
                         tuple((m["version"], tuple((l, tuple(c)) for l, c in m["columns"].items()))
                               for m in doc.get("drops", ())))
    return "\n".join(out) + "\n"


def render_api_module(doc: dict) -> str:
    n = doc["node_schema"]
    out = ["from __future__ import annotations", ""]
    out += _block("NODE_MAP", "dict[str, tuple[str, str]]", {k: tuple(v) for k, v in n["node_map"].items()}) + [""]
    out += _block("CC_EDGES", "dict[str, str]", n["cc_edges"]) + [""]
    out += _block("EC_EDGES", "dict[str, str]", n["ec_edges"]) + [""]
    out += [f"SUPERSEDES_EDGE = {n['supersedes']['edge']!r}", f"SUPERSEDES_REL = {n['supersedes']['rel']!r}"]
    out += _block("SUPERSEDES_KINDS", "tuple[str, ...]", tuple(n["supersedes"]["kinds"])) + [""]
    out += _block("OWNER_SCOPED_LABELS", "tuple[str, ...]", tuple(n["owner_scoped_labels"])) + [""]
    out += ["KEPT_FIELDS: dict[str, frozenset[str]] = {"]
    out += [f"    {k!r}: frozenset({tuple(v)!r})," for k, v in n["kept_fields"].items()]
    out += ["}", "", f"CONTRACT_FIELDS: frozenset[str] = frozenset({tuple(n['contract_fields'])!r})", ""]
    out += _block("INTERVAL_FIELDS", "dict[str, tuple[str, str]]",
                  {k: tuple(v) for k, v in n["interval_fields"].items()}) + [""]
    out += _block("NODE_FIELD_SPECS", "dict[str, tuple[tuple[str, ...], ...]]",
                  {k: tuple(tuple(f) for f in fs) for k, fs in n["node_fields"].items()}) + [""]
    rels = doc.get("axioms", {}).get("relations", {})
    out += _block("AXIOM_RELATIONS", "dict[str, dict[str, object]]", {r: dict(a) for r, a in rels.items()}) + [""]
    out += _block("AXIOM_EDGE_ENDS", "dict[str, tuple[tuple[str, str], ...]]",
                  {r: _edge_ends(doc, r) for r in rels if r in doc["edges"]}) + [""]
    labels = sorted({x for r in rels if r in doc["edges"] for p in _edge_ends(doc, r) for x in p})
    out += _block("AXIOM_LABELS", "dict[str, tuple[str, bool]]",
                  {l: (doc["labels"][l]["key"], "owner_id" in doc["labels"][l]["columns"]) for l in labels})
    return "\n".join(out) + "\n"


def _edge_ends(doc: dict, rel: str) -> tuple[tuple[str, str], ...]:
    e = doc["edges"][rel]
    if "pairs" in e:
        return tuple(tuple(p) for p in e["pairs"])
    f, t = e["from"], e["to"]
    fs = [f] if isinstance(f, str) else list(f)
    ts = [t] if isinstance(t, str) else list(t)
    return tuple((a, b) for a in fs for b in ts)


def _kinds_name(kinds) -> str:
    return "_or_".join(sorted(kinds))


def _ref(kinds, named: dict) -> str:
    ks = tuple(sorted(set(kinds)))
    if len(ks) == 1:
        return f"vinc:{ks[0]}"
    named.setdefault(ks, 0)
    named[ks] += 1
    return f"vinc:{_kinds_name(ks)}"


def _ttl_list(items) -> str:
    return "( " + " ".join(items) + " )"


def _prefixes(extra: tuple[str, ...] = ()) -> list[str]:
    out = [f"@prefix vinc: <{ns}> .",
           "@prefix owl: <http://www.w3.org/2002/07/owl#> .",
           "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .",
           "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> ."]
    return out + list(extra) + [""]


_owl_axiom_types = (("symmetric", "owl:SymmetricProperty"), ("asymmetric", "owl:AsymmetricProperty"),
                    ("irreflexive", "owl:IrreflexiveProperty"), ("transitive", "owl:TransitiveProperty"))


def render_owl(doc: dict) -> str:
    ax = doc.get("axioms", {})
    rels = ax.get("relations", {})
    ends = {r: _edge_ends(doc, r) for r in doc["edges"]}
    kinds = sorted({k for ps in ends.values() for p in ps for k in p} | set(ax.get("disjoint_node_kinds", [])))
    named: dict = {}
    body = []
    for r, ps in ends.items():
        froms = sorted({a for a, _ in ps})
        tos = sorted({b for _, b in ps})
        lines = [f"vinc:{r} a owl:ObjectProperty"]
        lines += [f"    rdfs:domain {_ref(froms, named)}", f"    rdfs:range {_ref(tos, named)}"]
        a = rels.get(r, {})
        lines += [f"    a {t}" for k, t in _owl_axiom_types if a.get(k)]
        if a.get("at_most_one") == "parent":
            lines.append("    a owl:InverseFunctionalProperty")
        elif a.get("at_most_one") == "child":
            lines.append("    a owl:FunctionalProperty")
        if a.get("sub_relation_of"):
            lines.append(f"    rdfs:subPropertyOf vinc:{a['sub_relation_of']}")
        body.append(" ;\n".join(lines) + " .")
        if set(ps) != {(x, y) for x in froms for y in tos}:
            for x in froms:
                tgt = _ref([y for f, y in ps if f == x], named)
                body.append(f"vinc:{x} rdfs:subClassOf [ a owl:Restriction ; owl:onProperty vinc:{r} ; "
                            f"owl:allValuesFrom {tgt} ] .")
    for r, a in rels.items():
        if not a.get("derived"):
            continue
        lines = [f"vinc:{r} a owl:ObjectProperty"]
        lines += [f"    a {t}" for k, t in _owl_axiom_types if a.get(k)]
        body.append(" ;\n".join(lines) + " .")
    head = [f"<{ns.rstrip('#')}> a owl:Ontology .", ""]
    head += [f"vinc:{k} a owl:Class ." for k in kinds] + [""]
    for ks in sorted(named):
        head.append(f"vinc:{_kinds_name(ks)} a owl:Class .")
        head += [f"vinc:{k} rdfs:subClassOf vinc:{_kinds_name(ks)} ." for k in ks]
    disjoint = ax.get("disjoint_node_kinds", [])
    if disjoint:
        head += ["", f"[] a owl:AllDisjointClasses ; owl:members {_ttl_list(f'vinc:{k}' for k in disjoint)} ."]
    return "\n".join(_prefixes() + head + [""] + body) + "\n"


def _s8_pattern() -> tuple[str, str]:
    from store.node_id import ID_LIMIT
    return f"^([^:]*:)?.{{0,{ID_LIMIT}}}$", f"the id without its kind prefix is over {ID_LIMIT} characters"


def render_shacl(doc: dict) -> str:
    out = _prefixes(("@prefix sh: <http://www.w3.org/ns/shacl#> .",))
    for r in doc["edges"]:
        ps = _edge_ends(doc, r)
        alts = []
        for x in sorted({a for a, _ in ps}):
            ok = " ".join(f"[ sh:class vinc:{y} ]" for y in sorted({y for f, y in ps if f == x}))
            alts.append(f"[ sh:class vinc:{x} ; sh:property [ sh:path vinc:{r} ; sh:or ( {ok} ) ] ]")
        out.append(f"vinc:{r}_shape a sh:NodeShape ;\n    sh:targetSubjectsOf vinc:{r} ;\n"
                   f"    sh:message \"{r}: endpoint pair not allowed by the schema file\" ;\n"
                   f"    sh:or (\n        " + "\n        ".join(alts) + "\n    ) .")
    pattern, title = _s8_pattern()
    out.append(f"vinc:S8_id_shape a sh:NodeShape ;\n    sh:targetSubjectsOf vinc:id ;\n"
               f"    sh:property [ sh:path vinc:id ; sh:pattern {json.dumps(pattern)} ;\n"
               f"        sh:message {json.dumps('S8: ' + title)} ] .")
    return "\n".join(out) + "\n"


def module_from_source(kind: str) -> types.ModuleType:
    path = store_module if kind == "store" else api_module
    render = render_store_module if kind == "store" else render_api_module
    print(f"vinc: {path} does not parse; using {PATH} until vinc schema write runs",
          file=sys.stderr)
    mod = types.ModuleType(path.stem)
    exec(compile(render(load()), str(path), "exec"), mod.__dict__)
    return mod


def generate(doc: dict | None = None) -> dict[Path, str]:
    doc = doc or load()
    return {store_module: render_store_module(doc), api_module: render_api_module(doc),
            owl_file: render_owl(doc), shacl_file: render_shacl(doc)}


def write(doc: dict | None = None) -> list[str]:
    paths = []
    for path, text in generate(doc).items():
        path.write_text(text, encoding="utf-8")
        paths.append(str(path))
    return paths


def stale(doc: dict | None = None) -> list[str]:
    return [str(p) for p, text in generate(doc).items()
            if not p.exists() or p.read_text(encoding="utf-8") != text]


def _catalog_type(t: str) -> str:
    return t.replace("{dim}", "").upper()


def check(store, doc: dict | None = None) -> dict:
    doc = doc or load()
    drift: list[str] = []
    rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v") or []
    stored = rows[0].get("v") if rows else None
    if str(stored) != str(doc["version"]):
        drift.append(f"version: file {doc['version']}, store {stored}")
    for lbl, spec in doc["labels"].items():
        info = store.table_columns(lbl)
        if info is None:
            drift.append(f"{lbl}: missing")
            continue
        have = {name: typ.upper() for name, typ in info}
        if info and info[0][0] != spec["key"]:
            drift.append(f"{lbl}: key {info[0][0]} != {spec['key']}")
        for col, typ in spec["columns"].items():
            want = _catalog_type(typ)
            got = have.get(col)
            if got is None:
                drift.append(f"{lbl}.{col}: missing")
            elif not got.startswith(want.split("[")[0]):
                drift.append(f"{lbl}.{col}: type {got} != {want}")
    for m in doc.get("drops", ()):
        if int(stored or 0) < m["version"]:
            continue
        for lbl, cols in m["columns"].items():
            have = {name for name, _t in (store.table_columns(lbl) or [])}
            drift += [f"{lbl}.{col}: dropped in v{m['version']}, still present" for col in cols if col in have]
    return {"kind": "schema.check", "executed": True, "ok": not drift, "drift": drift,
            "version": doc["version"], "store_version": stored}


if __name__ == "__main__":
    print("\n".join(write()))
