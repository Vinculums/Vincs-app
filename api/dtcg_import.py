from __future__ import annotations

from typing import Any

from store import validity
from store import pkns
from store import querybase as _qb
from store.querybase import _props_to_obj

from . import dtcg, graph_edit
from . import fragment as frag
from .dtcg_mirror import canon
from .graph_read import _normalize_topic_arg

KIND = "ingest:tokens"
EDGE_MARK = "dtcg-import: "
DEFAULT_ENTRY = "resolver.json"
MAX_ITEMS = 15_000
MAX_LISTED = 200
MAX_WARNINGS = 50
MAX_SHOWN_CHARS = 400
BOOLEANS = ("update", "retire_missing", "dry_run")
SHOWN_FIELDS = ("value", "type", "description", "deprecated")


class Refusal(Exception):
    def __init__(self, error: str, note: str, **extra):
        super().__init__(note)
        self.body = {"executed": False, "error": error, "note": note, **extra}


def _invalid(note: str) -> Refusal:
    return Refusal("invalid_tokens_request", note)


def request(body: dict) -> dict:
    files = body.get("files")
    if not isinstance(files, list) or not files:
        raise _invalid("files must be a non-empty list of {name, text}")
    clean = []
    for item in files:
        if not (isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("text"), str)):
            raise _invalid("each file must be {name, text} with both as strings")
        clean.append({"name": item["name"], "text": item["text"]})
    entry = body.get("entry")
    entry = DEFAULT_ENTRY if entry is None else entry
    if not isinstance(entry, str):
        raise _invalid("entry must be the name of the resolver file")
    try:
        topic = _normalize_topic_arg(body.get("topic"))
    except ValueError as exc:
        raise _invalid(str(exc)) from None
    prefix = body.get("prefix")
    if prefix is not None and not (isinstance(prefix, str) and prefix.strip()):
        raise _invalid("prefix must be a non-empty string")
    out: dict = {"files": clean, "entry": entry, "topic": topic, "prefix": prefix.strip() if prefix else None}
    for key in BOOLEANS:
        value = body.get(key)
        if value is not None and type(value) is not bool:
            raise _invalid(f"{key} must be true or false")
        out[key] = bool(value)
    if out["retire_missing"] and not out["update"]:
        raise _invalid("retire_missing ends tokens that a later file dropped, so it goes with update: true")
    return out


def build(parsed: dtcg.Parsed, topic: str, prefix: str) -> dict:
    out = dtcg.to_fragment(parsed, topic, prefix)
    root, *tokens = out["nodes"]
    edges = [{**edge, "evidence": EDGE_MARK + edge["evidence"]} for edge in out["edges"]]
    if len(out["nodes"]) + len(edges) > MAX_ITEMS:
        raise dtcg.DtcgError(dtcg.TOO_LARGE, f"the files make {len(out['nodes'])} nodes and {len(edges)} edges; "
                             f"one import takes at most {MAX_ITEMS} together")
    return {"root": root, "tokens": tokens, "edges": edges, "warnings": list(out["warnings"])}


def convert(req: dict) -> dict:
    prefix = req["prefix"] or dtcg.default_prefix(req["topic"])
    from . import type_contract
    if type_contract.reserved_token_prefix(prefix):
        raise _invalid(f"the token prefix {prefix!r} is reserved for document mirrors and type or relation "
                       "Concepts; choose another prefix")
    parsed = dtcg.parse(req["files"], req["entry"])
    return {"parsed": parsed, "prefix": prefix, "built": build(parsed, req["topic"], prefix)}


def receipt_arguments(req: dict) -> dict:
    digest = dtcg.sha256(canon([[f["name"], f["text"]] for f in req["files"]]))
    return {"files_sha256": digest, **{k: req[k] for k in ("entry", "topic", "prefix", "update", "retire_missing")}}


def _unavailable() -> Refusal:
    return Refusal("token_state_unavailable", "the stored token set could not be read; try again shortly")


def _stored(store, topic: str, owner: str) -> dict:
    rows = store.run(
        "MATCH (n:Concept) WHERE n.domain = $d AND n.owner_id = $o AND n.props CONTAINS '\"dtcg\"' "
        "RETURN n.concept_id AS id, n.props AS props, " + validity.expr("n", "until") + " AS valid_until", {"d": topic, "o": owner})
    if rows is None:
        raise _unavailable()
    roots: dict[str, dict] = {}
    tokens: dict[str, dict] = {}
    for row in rows:
        nid = pkns.strip(str(row.get("id") or ""))
        props = _props_to_obj(row.get("props"))
        spec = props.get("dtcg")
        if not isinstance(spec, dict):
            continue
        entry = {"id": nid, "props": props, "valid_until": str(row.get("valid_until") or "")}
        if spec.get("role") == dtcg.ROLE_SET:
            roots[nid] = entry
        elif isinstance(spec.get("path"), str):
            if spec["path"] in tokens:
                raise Refusal(dtcg.INCONSISTENT_SET,
                              f"two nodes carry the token path {spec['path']}: {tokens[spec['path']]['id']} and {nid}")
            tokens[spec["path"]] = entry
    return {"roots": roots, "tokens": tokens}


def _taken(store, ids: list[str], owner: str) -> list[str]:
    if not ids:
        return []
    rows = store.run("MATCH (n:Concept) WHERE n.concept_id IN $ids RETURN n.concept_id AS id",
                     {"ids": pkns.keys(owner, ids)})
    if rows is None:
        raise _unavailable()
    return sorted(pkns.strip(str(row.get("id") or "")) for row in rows)


def _edges(store, ids: list[str], owner: str) -> dict[tuple[str, str], str]:
    if not ids:
        return {}
    rows = store.run(
        "MATCH (a:Concept)-[r:DERIVES_FROM]->(b:Concept) WHERE a.concept_id IN $ids AND a.owner_id = $o "
        "RETURN a.concept_id AS a, b.concept_id AS b, r.evidence AS ev", {"ids": pkns.keys(owner, ids), "o": owner})
    if rows is None:
        raise _unavailable()
    return {(pkns.strip(str(row["a"])), pkns.strip(str(row["b"]))): str(row.get("ev") or "") for row in rows}


def _leaf(spec: dict, field: str) -> Any:
    head, _, rest = field.partition(".")
    value = spec.get(head)
    return value.get(rest) if rest and isinstance(value, dict) else value


def _fields(old: dict, new: dict) -> list[str]:
    out: list[str] = []
    for key in sorted(set(old) | set(new)):
        if key == "retired" or canon(old.get(key)) == canon(new.get(key)):
            continue
        before, after = old.get(key), new.get(key)
        if key == "contexts" and isinstance(before, dict) and isinstance(after, dict):
            out.extend(f"contexts.{name}" for name in sorted(set(before) | set(after))
                       if canon(before.get(name)) != canon(after.get(name)))
        else:
            out.append(key)
    return out


def _changes(old: dict, new: dict, fields: list[str]) -> dict:
    out: dict = {}
    for field in fields:
        if field.partition(".")[0] not in (*SHOWN_FIELDS, "contexts"):
            continue
        before, after = _leaf(old, field), _leaf(new, field)
        if max(len(canon(before)), len(canon(after))) <= MAX_SHOWN_CHARS:
            out[field] = {"before": before, "after": after}
    return out


def _sources(old_root: dict | None, new_root: dict) -> list[dict]:
    previous: dict[str, str] = {}
    if old_root:
        spec = old_root["props"]["dtcg"]
        resolver = spec.get("resolver") if isinstance(spec.get("resolver"), dict) else {}
        previous[str(resolver.get("name"))] = str(resolver.get("sha256"))
        for item in spec.get("files") or []:
            if isinstance(item, dict):
                previous[str(item.get("name"))] = str(item.get("sha256"))
    spec = new_root["props"]["dtcg"]
    now = [(spec["resolver"]["name"], spec["resolver"]["sha256"])] + [(f["name"], f["sha256"]) for f in spec["files"]]
    return [{"name": name, "sha256": digest, **({"previous_sha256": previous[name], "changed": previous[name] != digest}
                                                  if old_root and name in previous else {})}
            for name, digest in now]


def _refuse_taken(taken: list[str], update: bool) -> Refusal:
    named = ", ".join(taken[:10]) + (f" and {len(taken) - 10} more" if len(taken) > 10 else "")
    advice = ("These ids are not tokens of this topic's set. Pick another --prefix, or remove or rename those nodes."
              if update else
              "A first import only creates. Pick another --prefix, or import with update: true if they are an "
              "earlier import of this set.")
    return Refusal("token_exists", f"{len(taken)} node(s) with these ids already exist: {named}. {advice} "
                   "Nothing was written.", ids=taken[:MAX_LISTED], id_count=len(taken))


def inspect(store, req: dict, converted: dict, owner: str) -> dict:
    topic, update = req["topic"], req["update"]
    state = _stored(store, topic, owner)
    roots, stored = state["roots"], state["tokens"]
    if len(roots) > 1:
        raise Refusal(dtcg.AMBIGUOUS_SET, "this topic holds more than one token set: " + ", ".join(sorted(roots)))
    built = converted["built"]
    if not update and (roots or stored):
        held = next(iter(roots), None) or next(iter(stored.values()))["id"]
        raise Refusal("token_set_exists",
                      f"{topic} already holds the token set {held} with {len(stored)} token(s). A first import only "
                      "creates; to refresh it from the files, import again with update: true. Nothing was written.",
                      set=held, tokens=len(stored))
    if update and roots:
        held = next(iter(roots))
        if req["prefix"] and f"concept:{req['prefix']}" != held:
            raise Refusal("prefix_mismatch", f"{topic} holds the token set {held}; import with prefix "
                          f"{held.removeprefix('concept:')} or leave the prefix out. Nothing was written.", set=held)
        if built["root"]["id"] != held:
            built = build(converted["parsed"], topic, held.removeprefix("concept:"))
    root = built["root"]
    have_root = roots.get(root["id"])
    in_file = {node["props"]["dtcg"]["path"]: node for node in built["tokens"]}
    create: list[dict] = [] if have_root else [root]
    for path, node in in_file.items():
        have = stored.get(path)
        if have is None:
            create.append(node)
        elif have["id"] != node["id"]:
            raise Refusal("token_id_changed", f"{path} is stored as {have['id']} but the files now give it the id "
                          f"{node['id']}; import with the prefix of the stored set. Nothing was written.", path=path)
    taken = _taken(store, [node["id"] for node in create], owner)
    if taken:
        raise _refuse_taken(taken, update)
    today = _qb._today()
    patch: list[dict] = []
    changed: list[dict] = []
    restored: list[dict] = []
    unchanged = 0
    for path in sorted(stored.keys() & in_file.keys()):
        have, node = stored[path], in_file[path]
        old, new = have["props"]["dtcg"], node["props"]["dtcg"]
        fields = _fields(old, new)
        if canon(have["props"].get("code_ref")) != canon(node["props"]["code_ref"]):
            fields.append("code_ref")
        marker = old.get("retired")
        if not fields and not marker:
            unchanged += 1
            continue
        item = {"id": have["id"], "type": "concept",
                "props": {**have["props"], "dtcg": new, "code_ref": node["props"]["code_ref"]}}
        if marker and have["valid_until"] == marker:
            item["valid_until"] = ""
            restored.append({"id": have["id"], "path": path})
        patch.append(item)
        if fields:
            changed.append({"id": have["id"], "path": path, "fields": fields, "changes": _changes(old, new, fields)})
    missing: list[dict] = []
    retire: list[dict] = []
    for path in sorted(stored.keys() - in_file.keys()):
        have = stored[path]
        ends = have["valid_until"]
        if req["retire_missing"] and not ends:
            ends = today
            retire.append({"id": have["id"], "type": "concept", "valid_until": today,
                           "props": {**have["props"], "dtcg": {**have["props"]["dtcg"], "retired": today}}})
        missing.append({"id": have["id"], "path": path, "valid_until": ends})
    root_node = None
    root_changed = False
    if have_root:
        new_spec = root["props"]["dtcg"]
        root_changed = (canon(have_root["props"]["dtcg"]) != canon(new_spec)
                        or canon(have_root["props"].get("code_ref")) != canon(root["props"]["code_ref"]))
        if root_changed:
            root_node = {"id": root["id"], "type": "concept",
                         "props": {**have_root["props"], "dtcg": new_spec, "code_ref": root["props"]["code_ref"]}}
    present_ids = [stored[path]["id"] for path in stored.keys() & in_file.keys()]
    current = _edges(store, present_ids, owner)
    desired = {(edge["from"], edge["to"]): edge for edge in built["edges"]}
    send: list[dict] = []
    kept = same = 0
    for key, edge in desired.items():
        had = current.get(key)
        if had is None or (had.startswith(EDGE_MARK) and had != edge["evidence"]):
            send.append(edge)
        elif had.startswith(EDGE_MARK):
            same += 1
        else:
            kept += 1
    prune = sorted(key for key, evidence in current.items() if key not in desired and evidence.startswith(EDGE_MARK))
    rewritten = [edge for edge in send if (edge["from"], edge["to"]) in current]
    nodes = [*([root_node] if root_node else []), *create, *patch, *retire]
    return {"topic": topic, "mode": "update" if update else "create", "root": root["id"], "built": built,
            "created_root": have_root is None, "root_changed": root_changed, "nodes": nodes, "edges": send,
            "prune": prune, "created": len(create) - (have_root is None), "changed": changed, "restored": restored,
            "unchanged": unchanged, "missing": missing, "retired": len(retire), "in_file": len(in_file),
            "edge_counts": {"created": len(send) - len(rewritten), "updated": len(rewritten), "unchanged": same,
                            "kept": kept, "pruned": len(prune)},
            "sources": _sources(have_root, root)}


def _listed(items: list[dict]) -> dict:
    return {"items": items[:MAX_LISTED], "truncated": len(items) > MAX_LISTED}


def _next(plan: dict) -> str | None:
    parts = []
    if plan["changed"]:
        parts.append(f"{len(plan['changed'])} token(s) changed in the mirror. The import records no Decision: if a "
                     "change was a design decision, record it with vinc_ingest as a decision with an about edge to "
                     "the token node (ids in changed).")
    unended = [item for item in plan["missing"] if not item["valid_until"]]
    if unended:
        parts.append(f"{len(unended)} stored token(s) are no longer in the files and were kept. Import again with "
                     "retire_missing: true to end their validity.")
    return " ".join(parts) or None


def report(plan: dict, merged: dict | None, pruned: int, *, dry_run: bool) -> dict:
    changed, missing = _listed(plan["changed"]), _listed(plan["missing"])
    out: dict = {
        "kind": KIND, "executed": True, "topic": plan["topic"], "set": plan["root"], "mode": plan["mode"],
        "tokens": {"in_file": plan["in_file"], "created": plan["created"], "changed": len(plan["changed"]),
                   "unchanged": plan["unchanged"], "missing": len(plan["missing"]), "retired": plan["retired"],
                   "restored": len(plan["restored"])},
        "set_created": plan["created_root"], "set_changed": plan["root_changed"],
        "edges": {**plan["edge_counts"], "pruned": pruned if not dry_run else len(plan["prune"])},
        "sources": plan["sources"], "changed": changed["items"], "missing": missing["items"],
        "restored": plan["restored"][:MAX_LISTED],
    }
    if changed["truncated"] or missing["truncated"]:
        out["lists_truncated"] = True
    warnings = [*plan["built"]["warnings"], *((merged or {}).get("warnings") or [])]
    if warnings:
        out["warnings"] = warnings[:MAX_WARNINGS]
        if len(warnings) > MAX_WARNINGS:
            out["warnings_truncated"] = True
    hint = _next(plan)
    if hint:
        out["next"] = hint
    if dry_run:
        out.update(dry_run=True, would_write={"nodes": len(plan["nodes"]), "edges": len(plan["edges"]),
                                              "prune_edges": len(plan["prune"])})
    elif merged:
        out.update({k: merged[k] for k in ("merged", "partial", "owner", "id_conflicts") if k in merged})
    return out


def preview(store, req: dict, converted: dict, owner: str) -> dict:
    return report(inspect(store, req, converted, owner), None, 0, dry_run=True)


def apply(store, req: dict, converted: dict, *, owner: str, owner_arg: str | None,
          max_domains: int | None) -> dict:
    plan = inspect(store, req, converted, owner)
    merged = {"merged": {"nodes": {"created": 0, "matched": 0}, "edges": {"created": 0}}, "executed": True,
              "owner": owner, "warnings": []}
    if plan["nodes"] or plan["edges"]:
        merged = frag.merge_fragment({"owner": owner_arg, "nodes": plan["nodes"], "edges": plan["edges"]},
                                     store=store, arrival="import", max_domains=max_domains, read_back=False,
                                     authored=True, token_import=True)
        if merged.get("executed") is not True or merged.get("error"):
            return {"kind": KIND, **merged}
    pruned = 0
    failed: list[str] = []
    for src, dst in plan["prune"]:
        done = graph_edit.delete_edge(src, "derives_from", dst, owner=owner, store=store)
        if done.get("found"):
            pruned += 1
        elif done.get("error"):
            failed.append(f"{src} -> {dst}: {done['error']}")
    out = report(plan, merged, pruned, dry_run=False)
    if failed:
        out["partial"] = True
        out["warnings"] = [*out.get("warnings", []), *(f"edge not pruned: {item}" for item in failed)][:MAX_WARNINGS]
    return out
