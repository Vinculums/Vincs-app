# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field

from engines import domain_hierarchy

from . import edge_routing
from . import node_schema
from .fragment_bulk import MISS, BulkWrites, edge_name
from . import revstamp
from . import role_contract
from . import space_policy
from . import space_profile
from . import space_shape
from . import write_hints
from . import write_required
from store import entity_types, identifiers as ididx, path_index, pkns, validity, write_batch
from store import querybase as _qb
from store.querybase import _props_to_obj, domain_names
from store.topic_conversion_guard import guard_active
from store.embedded_schema import EDGE_EVIDENCE_RELS, EDGE_ORIGIN_RELS, wiki_pairs_open

_NODE_MAP = node_schema.NODE_MAP
_CC_EDGES = node_schema.CC_EDGES
_EC_EDGES = node_schema.EC_EDGES
_SUPERSEDES_EDGE, _SUPERSEDES_REL = node_schema.SUPERSEDES_EDGE, node_schema.SUPERSEDES_REL
_SUPERSEDES_KINDS = node_schema.SUPERSEDES_KINDS
_OWNER_SCOPED_LABELS = node_schema.OWNER_SCOPED_LABELS
_KEPT_FIELDS = node_schema.KEPT_FIELDS
_CONTRACT_FIELDS = node_schema.CONTRACT_FIELDS
_INTERVAL_FIELDS = node_schema.INTERVAL_FIELDS
_split_subject = node_schema.split_subject
_norm_subject_path = node_schema.normalize_subject_path

_Ends = tuple[tuple[str, str], tuple[str, str]]

_SEMANTIC_TYPES = edge_routing.SEMANTIC_KINDS

_EDGE_TYPES = edge_routing.EDGE_TYPES

_ENTITY_LABEL, _ENTITY_ID, _TYPED_REL = "Entity", "entity_id", "TYPED"

DEFAULT_OWNER = "tenant:local"


def _is_open(ntype: str) -> bool:
    return bool(ntype) and ntype not in _NODE_MAP


def prefix_mismatch(ntype: str, nid: str) -> str:
    prefix = nid.split(":", 1)[0] if ":" in nid else ""
    return prefix if prefix in _NODE_MAP and prefix != ntype else ""


_key = pkns.key


class _OpenTypes:

    def __init__(self, fragment: dict):
        self.theme_id = (fragment.get("theme_id") or "").strip() if fragment else ""
        self.stored: list[dict] = []
        self.proposed: list[dict] = []
        self.known: set[tuple[str, str]] = set()
        self.synonyms: set[str] = set()

    def seed_known(self, vocab_before) -> None:
        if not vocab_before:
            return
        from . import type_contract
        created, decided, closed, concepts = vocab_before
        for cid in set(created) | set(decided) | set(closed):
            if type_contract.is_relation_id(cid):
                self.known.add(("edge", cid[len(type_contract.RELATION_PREFIX):]))
            elif type_contract.is_type_id(cid):
                self.known.add(("node", cid[len(type_contract.TYPE_PREFIX):]))
        self.synonyms = {
            slug
            for k, p in concepts.items()
            if k in decided or k in created
            for s in (p.get("synonyms") or [])
            if isinstance(s, str)
            for slug in (type_contract.slug(s),)
            if slug
        }

    def fold(self, kind: str, name: str) -> None:
        if not name or (kind == "edge" and name in _EDGE_TYPES):
            return
        entry = {"kind": kind, "name": name}
        if entry not in self.stored:
            self.stored.append(entry)

    def propose(self) -> list[dict]:
        from . import type_contract
        for entry in self.stored:
            kind, name = entry["kind"], entry["name"]
            slug = type_contract.slug(name)
            if slug and ((kind, slug) in self.known or slug in self.synonyms):
                continue
            self.proposed.append(entry)
        return self.proposed


class _Dropped(str):
    pass


_ALREADY_WARNED = {("Entity", "domain"), ("Entity", "props"), ("Bridge", "domain")}
_KEPT_ELSEWHERE = {("Decision", "valid_from"): "props.valid_from",
                   ("Decision", "valid_until"): "props.valid_until"}


_ISO_INSTANT_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})?)?$")


def _iso_instant(v) -> str:
    s = v.strip() if isinstance(v, str) else ""
    if not _ISO_INSTANT_RE.match(s):
        return ""
    try:
        datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return s


def _decision_interval(props: dict, stored_raw, nid: str, warnings: list[str]) -> dict:
    out, stored = props, None
    for key in ("valid_from", "valid_until"):
        if key not in props:
            if stored is None:
                stored = _props_to_obj(stored_raw)
            if stored.get(key) not in (None, ""):
                out = {**out, key: stored[key]}
            continue
        raw = props.get(key)
        if raw is None:
            continue
        norm = node_schema.normalize_time(str(raw))
        if norm or not str(raw).strip():
            if norm != raw:
                out = {**out, key: norm}
            continue
        if stored is None:
            stored = _props_to_obj(stored_raw)
        out = dict(out)
        if stored.get(key) is not None:
            out[key] = stored[key]
        else:
            out.pop(key, None)
        warnings.append(_Dropped(
            f"props.{key} '{raw}' is not YYYY[-MM[-DD]] (id={nid}) — kept the stored "
            f"value; a malformed date is not stored as a validity interval"))
    vf, vu = str(out.get("valid_from") or ""), str(out.get("valid_until") or "")
    if vf and vu and vu < vf:
        warnings.append(
            f"validity interval inverted — props.valid_until '{vu}' precedes "
            f"props.valid_from '{vf}' (id={nid}); stored as sent, but no instant "
            f"falls inside it")
    return out


def snapshot_node(node: dict) -> dict:
    if str(node.get("type") or "").strip().lower() != "decision":
        return node
    props = dict(node["props"]) if isinstance(node.get("props"), dict) else {}
    for key in ("valid_from", "valid_until"):
        props.setdefault(key, None)
    return {**node, "props": props}


def _kind_default_day(*, authored: bool, owner: str) -> str:
    if not authored or wiki_pairs_open(owner):
        return ""
    return _qb._today()


def _filled_warning(nid: str, field: str, day: str, when: str) -> str:
    return (f"{nid} has no {field}: filled with today's date {day} (UTC). "
            f"Send {field} to record {when}.")


def _warn_unkept_fields(node: dict, label: str, nid: str,
                        warnings: list[str]) -> None:
    kept = _KEPT_FIELDS.get(label)
    if kept is None:
        return
    for f in sorted(_CONTRACT_FIELDS - kept):
        if node.get(f) is None or (label, f) in _ALREADY_WARNED:
            continue
        where = _KEPT_ELSEWHERE.get((label, f))
        warnings.append(_Dropped(
            f"node.{f} not persisted on {label} (id={nid}) — no such column; "
            f"the value was dropped, not stored"
            + (f"; a {label} keeps it in {where}" if where else "")))


_READBACK_BUDGET = 256 * 1024

_CLAIM_PROPS = ("subject_path", "measured_at", "measured_ref")


_REPO_CACHE: dict[tuple[int, str], tuple[float, set[str]]] = {}
_REPO_CACHE_TTL = 300.0


def _known_repos(store, owner: str) -> set[str]:
    import time as _time
    key = (id(store), owner or "")
    hit = _REPO_CACHE.get(key)
    now = _time.monotonic()
    if hit and hit[0] > now:
        return hit[1]
    repos: set[str] = set()
    for label in ("Record", "Decision"):
        try:
            rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.props CONTAINS 'subject_path' "
                             "RETURN n.props AS p", {"o": owner}) or []
        except Exception:
            rows = []
        for r in rows:
            try:
                sp = (json.loads(r.get("p") or "{}") or {}).get("subject_path")
            except (TypeError, ValueError):
                continue
            for v in (sp if isinstance(sp, list) else [sp]):
                if isinstance(v, str):
                    repo, _path = _split_subject(_norm_subject_path(v))
                    if repo:
                        repos.add(repo)
    _REPO_CACHE[key] = (now + _REPO_CACHE_TTL, repos)
    return repos


def _subject_repo_warnings(norm: str, nid: str, warnings: list[str], known_repos=None) -> None:
    repo, path = _split_subject(norm)
    if path and not repo:
        warnings.append(
            f"props.subject_path '{norm}' names no repository (id={nid}) — stored, "
            f"but a bare path cannot be compared across repositories; write it as repo:path")
    elif repo and known_repos is not None:
        known = known_repos()
        if known and repo not in known:
            warnings.append(
                f"props.subject_path repository '{repo}' is new to this graph (id={nid}) — stored; "
                f"if it is a typo it makes a namespace of its own (known: {', '.join(sorted(known)[:8])})")
            known.add(repo)


def _claim_props(props, label: str, nid: str, warnings: list[str], known_repos=None):
    if not isinstance(props, dict) or not any(k in props for k in _CLAIM_PROPS):
        return props
    out = props
    if label != "Record":
        for k in _CLAIM_PROPS:
            if k in props:
                if label == "Decision" and k == "subject_path":
                    for raw in (props[k] if isinstance(props[k], list) else [props[k]]):
                        if isinstance(raw, str):
                            _subject_repo_warnings(_norm_subject_path(raw), nid, warnings, known_repos)
                    continue
                warnings.append(
                    f"props.{k} is a claim field carried by Record only (id={nid}) — "
                    f"stored on {label}, but the claim review will not read it there")
        return out
    raw = props.get("subject_path")
    if raw is not None:
        norm = _norm_subject_path(raw)
        if norm != raw:
            out = {**props, "subject_path": norm}
        _subject_repo_warnings(norm, nid, warnings, known_repos)
    at = props.get("measured_at")
    if at is not None:
        if not node_schema.normalize_time(str(at)):
            warnings.append(
                f"props.measured_at '{at}' is not YYYY[-MM[-DD]] (id={nid}) — stored "
                f"as sent, but claims cannot be ordered against it")
    return out


def _stored_nodes(store, types: dict[str, str], owner: str,
                  warnings: list[str]) -> tuple[list[dict], int]:
    groups: dict[tuple[str, str], list[str]] = {}
    for nid, ntype in types.items():
        label, pk = (_ENTITY_LABEL, _ENTITY_ID) if _is_open(ntype) else _NODE_MAP[ntype]
        if not _KEPT_FIELDS.get(label):
            continue
        groups.setdefault((label, pk), []).append(nid)
    out: list[dict] = []
    dropped = 0
    budget = _READBACK_BUDGET
    for (label, pk), ids in groups.items():
        cols = sorted(_KEPT_FIELDS[label])
        scoped = label in _OWNER_SCOPED_LABELS
        bind = list(pkns.keys(owner, ids)) if scoped else list(ids)
        proj = "".join(", " + _validity_read(c) for c in cols)
        if label == "Decision":
            proj += ", " + validity.decision_expr("n")
        try:
            rows = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} IN $ids"
                + (" AND n.owner_id = $owner" if scoped else "")
                + f" RETURN n.{pk} AS _k{proj}",
                {"ids": bind, "owner": owner})
        except Exception as e:
            warnings.append(f"read-back failed for {label}: {type(e).__name__}")
            continue
        for r in rows:
            nid = pkns.strip(r.get("_k") or "")
            if nid not in types:
                continue
            node: dict = {"id": nid, "kind": types[nid]}
            if label == "Decision" and "props" in cols:
                r = {**r, "props": validity.merge_props(r.get("props"), r.get("_vf"), r.get("_vu"))}
            for c in cols:
                v = r.get(c)
                node[c] = (_props_to_obj(v) if c == "props"
                           else list(v) if isinstance(v, list) else v or "")
            size = len(json.dumps(node, ensure_ascii=False, default=str))
            if size > budget:
                dropped += 1
                continue
            budget -= size
            out.append(node)
    expected = sum(len(v) for v in groups.values())
    if len(out) + dropped < expected:
        warnings.append(
            f"read-back returned {len(out) + dropped} of {expected} merged nodes — "
            "`stored` is incomplete, do not read it as what was written")
    return out, dropped


def _with_type(node: dict) -> dict:
    sent = node.get("types")
    if (node.get("type") or "").strip() or not isinstance(sent, list):
        return node
    first = entity_types.members(sent, "")
    return {**node, "type": first[0]} if first else node


def _screen_node(node: dict) -> str | None:
    ntype = (node.get("type") or "").strip()
    nid = (node.get("id") or "").strip()
    if not ntype:
        return f"node without type — skipped ({nid or '?'})"
    if not nid:
        return f"node without id — skipped (type={ntype})"
    if pkns.has_sep(node):
        return f"node contains U+001F (reserved for PK namespacing) — skipped (id={nid})"
    mismatch = prefix_mismatch(ntype, nid)
    if mismatch:
        return (
            f"node type {ntype!r} disagrees with its id prefix {mismatch!r}: skipped "
            f"(id={nid}). The prefix names the table, so this would store a second row "
            f"under the same id. Send type {mismatch!r} or use an id without that prefix.")
    if _is_open(ntype) and not (node.get("title") or "").strip():
        return f"entity node.title required: id={nid} (type={ntype})"
    _t = node.get("title")
    if isinstance(_t, str) and len(_t) > 16_384:
        return f"node.title too large — skipped (id={nid}, {len(_t)} chars > 16384)"
    _tg = node.get("tags")
    if isinstance(_tg, list) and (len(_tg) > 256
            or any(isinstance(t, str) and len(t) > 2048 for t in _tg)):
        return f"node.tags too large — skipped (id={nid})"
    _pr = node.get("props")
    if _pr is not None:
        try:
            if len(json.dumps(_pr, ensure_ascii=False)) > 512 * 1024:
                return f"node.props too large — skipped (id={nid}, >512KB serialized)"
        except (TypeError, ValueError):
            pass
    return None


def _owner_conflict(current: dict, owner: str, nid: str, *, owner_scoped: bool,
                    owner_explicit: bool, matched: bool) -> str | None:
    if not (owner_scoped and owner_explicit and matched):
        return None
    existing_owner = current.get("owner_id") or ""
    if existing_owner == owner:
        return None
    held = "owned by another tenant" if existing_owner else "has no owner (a legacy row)"
    return (f"id {nid} {held} — skipped. Nothing was written for "
            f"this node, and every retry will be skipped the same way: node ids are "
            f"one global namespace, so this slug is not available to you. Author it "
            f"under a different id.")


def _tri_state(raw, source: str, nid: str, warnings: list[str]) -> str | None:
    if raw is None:
        return None
    norm = node_schema.normalize_time(str(raw))
    if norm or not str(raw).strip():
        return norm
    warnings.append(_Dropped(f"{source} '{raw}' is not YYYY[-MM[-DD]] — kept the stored "
                             f"value (id={nid})"))
    return None


def _plan_join(*parts) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    for part_sets, part_warns in parts:
        sets.update(part_sets)
        warns.extend(part_warns)
    return sets, warns


def _plan_promote(sets: dict, warns: list[str], current: dict, matched: bool, nid: str,
                  col: str, val: str, source: str) -> None:
    held = str(current.get(col) or "")
    if not matched or not held:
        sets[col] = val
    elif held != val:
        warns.append(
            f"{source} not promoted — {col} already holds a value and was kept "
            f"(id={nid}); send {col} at the top level to change it")


def _plan_entity(node: dict, ntype: str, nid: str, owner: str, current: dict, *, matched: bool,
                 owner_explicit: bool, theme_id: str,
                 theme_explicit: bool, now: str | None = None) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    sent = node.get("types")
    sets["types"] = write_required.declared(sent if isinstance(sent, list)
                                            else current.get("types") if matched else [], ntype)
    sets["type"] = ntype
    sets["title"] = str(node.get("title")).strip()
    if node.get("tags") is not None:
        sets["tags"] = [str(t) for t in (node.get("tags") or [])]
    elif not matched:
        sets["tags"] = []
    if not matched or (theme_explicit and theme_id):
        sets["theme_id"] = theme_id
    if node.get("domain") is not None:
        sets["domain"] = domain_hierarchy.normalize(node["domain"])
    if node.get("props") is not None:
        sets["props"] = json.dumps(node["props"], ensure_ascii=False, sort_keys=True)
    if owner_explicit or not matched:
        sets["owner_id"] = owner
    if not matched:
        sets["created"] = _iso_instant(node.get("created")) or now or ""
    return _plan_join((sets, warns), _plan_content_time(node, nid, current, matched=matched),
                      _plan_validity(node, nid, current))


def _plan_shared(store, node: dict, label: str, ntype: str, nid: str, owner: str,
                 current: dict, *, matched: bool, default_day: str) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    if label in ("Episode", "Record"):
        _title = node.get("title")
        if _title is not None and str(_title).strip():
            sets["title"] = str(_title)
        elif _title is not None:
            sets["title"] = ""
            warns.append(
                f"{ntype} node.title empty — left blank, not set to the id "
                f"(id={nid})")
        elif not matched:
            warns.append(
                f"{ntype} node has no title — left blank, not set to the id "
                f"(id={nid})")
    elif node.get("title") is not None:
        sets["title"] = str(node["title"]) or nid
    elif not matched:
        sets["title"] = nid
    if node.get("domain") is not None:
        if label == "Bridge":
            warns.append(_Dropped(
                f"node.domain not persisted on Bridge (id={nid}); "
                "Bridge has source_domain/target_domain instead, not settable via fragment ingest"))
        else:
            sets["domain"] = domain_hierarchy.normalize(node["domain"])
    if node.get("tags") is not None and "tags" in _KEPT_FIELDS[label]:
        sets["tags"] = [str(t) for t in (node.get("tags") or [])]
    _pv = node.get("props")
    stamp = bool(node.pop(write_required.STAMP, False)) if label == "Decision" else False
    if label == "Decision" and isinstance(_pv, dict):
        _pv = _decision_interval(_pv, current.get("props"), nid, warns)
    if (stamp and default_day and not matched
            and (_pv is None or isinstance(_pv, dict))
            and not str((_pv or {}).get("valid_from") or "").strip()
            and not str((_pv or {}).get("valid_until") or "").strip()):
        _pv = {**(_pv or {}), "valid_from": default_day}
        warns.append(_filled_warning(nid, "props.valid_from", default_day,
                                     "when the decision took effect"))
    if _pv is not None:
        sets["props"] = json.dumps(_claim_props(_pv, label, nid, warns,
                                                known_repos=lambda: _known_repos(store, owner)),
                                   ensure_ascii=False, sort_keys=True)
    return sets, warns


def _plan_one_liner(node: dict, nid: str, current: dict, *, matched: bool) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    _props = node.get("props") if isinstance(node.get("props"), dict) else {}
    if node.get("one_liner") is not None:
        sets["one_liner"] = str(node["one_liner"])
    elif "one_liner" not in node:
        _src = "one_liner" if _props.get("one_liner") else "note"
        cand = _props.get(_src)
        if isinstance(cand, str) and cand.strip():
            _plan_promote(sets, warns, current, matched, nid, "one_liner", cand.strip(),
                          f"props.{_src}")
    return sets, warns


def _plan_content_time(node: dict, nid: str, current: dict, *,
                       matched: bool) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    _cp = node.get("props") if isinstance(node.get("props"), dict) else {}
    _raw = node.get("content_time")
    _promoted = False
    if _raw is None and "content_time" not in node:
        _cand = _cp.get("content_time")
        _raw = _cand if isinstance(_cand, str) else None
        _promoted = _raw is not None
    _norm = _tri_state(_raw, "content_time", nid, warns)
    if _norm is not None and not _promoted:
        sets["content_time"] = _norm
    elif _norm:
        _plan_promote(sets, warns, current, matched, nid, "content_time", _norm,
                      "props.content_time")
    return sets, warns


def _plan_validity(node: dict, nid: str, current: dict) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    if nid.startswith(_qb.DOC_MIRROR_PREFIX):
        for _vcol in ("valid_from", "valid_until"):
            if node.get(_vcol) is not None:
                warns.append(_Dropped(
                    f"node.{_vcol} not persisted on document mirror (id={nid}) — the "
                    "document's interval applies; set it with vinc_doc_put"))
        return sets, warns
    for _vcol in ("valid_from", "valid_until"):
        _vnorm = _tri_state(node.get(_vcol), _vcol, nid, warns)
        if _vnorm is not None:
            sets[_vcol] = _vnorm
    _vf = sets.get("valid_from", current.get("valid_from") or "")
    _vu = sets.get("valid_until", current.get("valid_until") or "")
    if _vf and _vu and _vu < _vf:
        warns.append(
            f"validity interval inverted — valid_until '{_vu}' precedes "
            f"valid_from '{_vf}' (id={nid}); stored as sent, but no instant "
            f"falls inside it")
    return sets, warns


def _plan_episode(node: dict, nid: str, current: dict, *, matched: bool,
                  default_day: str) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    _props = node.get("props") if isinstance(node.get("props"), dict) else {}
    for _col in ("date", "summary"):
        _val = node.get(_col)
        _promoted = False
        if _val is None:
            _cand = _props.get(_col)
            if not isinstance(_cand, str) or not _cand.strip():
                continue
            _val, _promoted = _cand.strip(), True
        _val = str(_val)
        if _col == "date":
            _dn = _tri_state(_val, "props.date" if _promoted else "date", nid, warns)
            if _dn is None:
                continue
            _val = _dn
        if _promoted:
            _plan_promote(sets, warns, current, matched, nid, _col, _val, f"props.{_col}")
        else:
            sets[_col] = _val
    if default_day and not matched and not sets.get("date"):
        sets["date"] = default_day
        warns.append(_filled_warning(nid, "date", default_day, "when it happened"))
    return sets, warns


def _plan_birth_and_owner(store, node: dict, label: str, nid: str, owner: str, *,
                          matched: bool, owner_explicit: bool,
                          now: str | None = None) -> tuple[dict, list[str]]:
    sets: dict = {}
    warns: list[str] = []
    if label in ("Concept", "Record", "Decision", "Bridge") and not matched:
        _born = _iso_instant(node.get("created"))
        if node.get("created") and not _born:
            warns.append(_Dropped(
                f"created '{node['created']}' is not an ISO date or timestamp — "
                f"ignored, the write time was stamped instead (id={nid})"))
        sets["created"] = _born or now or revstamp.hlc_now(store)
    if label in ("Record", "Concept", "Episode", "Bridge", "Decision") \
            and (owner_explicit or not matched):
        sets["owner_id"] = owner
    if label == "Record":
        sets["tenant_id"] = "tenant:local"
    return sets, warns


def _plan_authored(store, node: dict, label: str, ntype: str, nid: str, owner: str,
                   current: dict, *, matched: bool, owner_explicit: bool,
                   default_day: str, now: str | None = None) -> tuple[dict, list[str]]:
    none: tuple[dict, list[str]] = ({}, [])
    return _plan_join(
        _plan_shared(store, node, label, ntype, nid, owner, current,
                     matched=matched, default_day=default_day),
        _plan_one_liner(node, nid, current, matched=matched) if label == "Concept" else none,
        _plan_content_time(node, nid, current, matched=matched)
        if label in ("Concept", "Record") else none,
        _plan_validity(node, nid, current) if label in ("Record", "Concept") else none,
        _plan_episode(node, nid, current, matched=matched, default_day=default_day)
        if label == "Episode" else none,
        _plan_birth_and_owner(store, node, label, nid, owner, matched=matched,
                              owner_explicit=owner_explicit, now=now))


def _numeric_budget(props) -> dict:
    budget = props.get("budget") if isinstance(props, dict) else None
    if not isinstance(budget, dict):
        return {}
    return {k: v for k, v in budget.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)}


def _role_procedures(props) -> set[str]:
    procs = props.get("procedures") if isinstance(props, dict) else None
    return {p for p in procs or [] if isinstance(p, str) and p.startswith(role_contract.PROCEDURE_PREFIX)}


def _policy_ceilings(store, nodes: list, edges: list, owner: str) -> dict[str, dict]:
    limited = set()
    for n in nodes:
        nid = (n.get("id") or "").strip() if isinstance(n, dict) else ""
        props = n.get("props") if isinstance(n, dict) else None
        rule = props.get("rule") if isinstance(props, dict) else None
        if nid.startswith(role_contract.POLICY_PREFIX) and isinstance(rule, dict) and isinstance(rule.get("limits"), dict):
            limited.add(nid)
    if not limited:
        return {}
    targets: dict[str, set[str]] = {}
    for e in edges:
        if not isinstance(e, dict) or (e.get("type") or "").strip().lower() != "about":
            continue
        src, dst = (e.get("from") or "").strip(), (e.get("to") or "").strip()
        if src in limited and dst:
            targets.setdefault(src, set()).add(dst)
    scoped = "Concept" in _OWNER_SCOPED_LABELS
    if store is not None:
        rows = store.run("MATCH (a:Decision)-[:ABOUT]->(b:Concept) WHERE a.owner_id = $owner AND a.decision_id IN $ids "
                         "RETURN a.decision_id AS src, b.concept_id AS dst",
                         {"owner": owner, "ids": [_key(owner, p) for p in sorted(limited)]}) or []
        for row in rows:
            dst = pkns.strip(row["dst"]) if scoped else row["dst"]
            targets.setdefault(pkns.strip(row["src"]), set()).add(dst)
    if not targets:
        return {}
    roles: dict[str, tuple[dict, set[str]]] = {}
    if store is not None:
        rows = store.run("MATCH (n:Concept) WHERE n.owner_id = $owner AND n.concept_id STARTS WITH $prefix "
                         "RETURN n.concept_id AS id, n.props AS props",
                         {"owner": owner, "prefix": _key(owner, role_contract.ID_PREFIX) if scoped
                          else role_contract.ID_PREFIX}) or []
        for row in rows:
            rid = pkns.strip(row["id"]) if scoped else row["id"]
            if role_contract.is_role_id(rid):
                props = _props_to_obj(row.get("props"))
                roles[rid] = (_numeric_budget(props), _role_procedures(props))
    for n in nodes:
        nid = (n.get("id") or "").strip() if isinstance(n, dict) else ""
        if role_contract.is_role_id(nid):
            props = n.get("props")
            stored_budget, stored_procs = roles.get(nid, ({}, set()))
            budget = _numeric_budget(props) if isinstance(props, dict) and "budget" in props else stored_budget
            procs = _role_procedures(props) if isinstance(props, dict) and "procedures" in props else stored_procs
            roles[nid] = (budget, procs)
    ceilings: dict[str, dict] = {}
    for pid, about in targets.items():
        ceiling: dict = {}
        for rid, (budget, procs) in roles.items():
            if rid in about or procs & about:
                for k, v in budget.items():
                    ceiling[k] = min(ceiling[k], v) if k in ceiling else v
        if ceiling:
            ceilings[pid] = ceiling
    return ceilings


@dataclass
class NodePlan:
    nid: str
    ntype: str
    label: str = ""
    pk: str = ""
    key: str = ""
    is_entity: bool = False
    matched: bool = False
    current: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)
    tracked: tuple = ()
    skip: str | None = None
    warnings: list = field(default_factory=list)

    def changed_fields(self) -> list[str]:
        if not self.matched:
            return []
        return [c for c in self.tracked if c in self.plan
                and revstamp.differs({c: self.current.get(c)}, {c: self.plan[c]})]

    def role_fields(self) -> list[str]:
        if self.label != "Concept" or not role_contract.is_role_id(self.nid) or "props" not in self.plan:
            return []
        if "props" not in self.changed_fields():
            return []
        old, new = _props_to_obj(self.current.get("props")), _props_to_obj(self.plan["props"])
        return sorted(k for k in set(old) | set(new)
                      if revstamp.differs({k: old.get(k)}, {k: new.get(k)}))


def _current_columns(label: str, owner_scoped: bool) -> list[str]:
    cols = ["n.rev AS rev"] + [_validity_read(c) for c in revstamp.tracked_fields(label)]
    if label == "Decision":
        cols.append(validity.decision_expr("n"))
    if owner_scoped:
        cols.append("n.owner_id AS owner_id")
    return cols


def _hydrate_current(label: str, current: dict) -> dict:
    if label != "Decision" or not current:
        return current
    vf, vu = current.get("_vf"), current.get("_vu")
    out = {k: v for k, v in current.items() if k not in ("_vf", "_vu")}
    out["props"] = validity.merge_props_json(out.get("props"), vf, vu)
    return out


_DERIVED_LABELS = frozenset({"Concept", "Record", "Decision"})


def _validity_read(col: str) -> str:
    if col in ("valid_from", "valid_until"):
        return f"{validity.expr('n', col[6:])} AS {col}"
    return f"n.{col} AS {col}"


def _validity_columns(label: str, sets: list[str], params: dict) -> list[str]:
    if label in ("Concept", "Record", "Entity"):
        raw = {c: params.pop(c) for c in ("valid_from", "valid_until") if c in params}
    elif label == "Decision" and "props" in params:
        clean, vf, vu, had = validity.strip_props_json(params.get("props"))
        if had:
            params["props"] = clean
        raw = {"valid_from": vf, "valid_until": vu}
    else:
        return sets
    sets = [s for s in sets if s not in ("n.valid_from = $valid_from", "n.valid_until = $valid_until")]
    for col, value in raw.items():
        bound = col[6:]
        held = validity.values(value if bound == "from" else None, value if bound == "until" else None)
        for suffix in ("date", "prec"):
            params[f"{col}_{suffix}"] = held[f"{col}_{suffix}"]
            value = f"${col}_{suffix}"
            sets.append(f"n.{col}_{suffix} = {validity.cast_value(col + '_' + suffix, value)}")
    return sets


def plan_node(store, node: dict, owner: str, *, owner_explicit: bool = False,
              theme_id: str = "", theme_explicit: bool = False, default_day: str = "",
              policy_budget: dict | None = None, now: str | None = None,
              bulk: BulkWrites | None = None) -> NodePlan:
    node = _with_type(node)
    ntype = (node.get("type") or "").strip()
    nid = (node.get("id") or "").strip()
    out = NodePlan(nid=nid, ntype=ntype)
    warnings = out.warnings
    skip = _screen_node(node)
    if skip:
        warnings.append(skip)
        out.skip = "too_big" if "too large" in skip else "invalid"
        return out
    out.is_entity = is_entity = _is_open(ntype)
    label, pk = (_ENTITY_LABEL, _ENTITY_ID) if is_entity else _NODE_MAP[ntype]
    out.label, out.pk = label, pk
    _warn_unkept_fields(node, label, nid, warnings)
    owner_scoped = label in _OWNER_SCOPED_LABELS
    out.key = key = _key(owner, nid) if owner_scoped else nid

    out.tracked = tracked = revstamp.tracked_fields(label)
    if tracked:
        known = bulk.known.get((label, nid)) if bulk is not None else None
        if known is not None:
            current = _hydrate_current(label, known)
            matched = bool(known)
        else:
            cur_rows = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} = $id RETURN "
                + ", ".join(_current_columns(label, owner_scoped)), {"id": key})
            matched = bool(cur_rows)
            current = _hydrate_current(label, cur_rows[0]) if cur_rows else {}
    else:
        exists = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id RETURN count(n) AS c",
                           {"id": key})
        matched = bool(exists and exists[0].get("c"))
        current = {}
    out.matched, out.current = matched, current

    skip = _owner_conflict(current, owner, nid, owner_scoped=owner_scoped,
                           owner_explicit=owner_explicit, matched=matched)
    if skip:
        warnings.append(skip)
        out.skip = "owner_conflict"
        return out

    if label == "Concept" and role_contract.is_role_id(nid):
        warnings.extend(role_contract.check(node, created=not matched,
                                            stored_domain=current.get("domain")))
    if label in ("Concept", "Decision"):
        retired = role_contract.retired_tool_key_refusals(node, current.get("props"))
        if retired:
            warnings.extend(retired)
            out.skip = "refused"
            return out
        said, refused = (role_contract.procedure_check(node, created=not matched) if label == "Concept"
                         else role_contract.policy_check(node, created=not matched, budget=policy_budget))
        warnings.extend(said + (role_contract.vocabulary_check(node) + role_contract.defaults_check(node)
                                if label == "Concept" else []))
        if label == "Concept":
            refused = refused + role_contract.host_check(node)[1]
        if refused:
            warnings.extend(refused)
            out.skip = "refused"
            return out

    from . import write_rules
    refusal = write_rules.code_path_refusal(label, nid, node.get("props"))
    if refusal:
        warnings.append(refusal)
        out.skip = "refused"
        return out

    if is_entity:
        plan, plan_warnings = _plan_entity(node, ntype, nid, owner, current, matched=matched,
                                           owner_explicit=owner_explicit, theme_id=theme_id,
                                           theme_explicit=theme_explicit,
                                           now=now or revstamp.hlc_now(store))
    elif label != "Domain":
        plan, plan_warnings = _plan_authored(store, node, label, ntype, nid, owner, current,
                                             matched=matched, owner_explicit=owner_explicit,
                                             default_day=default_day, now=now)
    else:
        plan, plan_warnings = {}, []
    warnings.extend(plan_warnings)
    out.plan = plan
    return out


def merge_node(store, node: dict, owner: str, warnings: list[str],
                *, owner_explicit: bool = False, theme_id: str = "",
                theme_explicit: bool = False,
                conflicts: list[str] | None = None,
                default_day: str = "",
                policy_budget: dict | None = None,
                bulk: BulkWrites | None = None,
                changes: list[dict] | None = None) -> str | None:
    if guard_active(store):
        from .topic_conversion import check_write
        check_write(store, owner, node)
    planned = plan_node(store, node, owner, owner_explicit=owner_explicit, theme_id=theme_id,
                        theme_explicit=theme_explicit, default_day=default_day,
                        policy_budget=policy_budget, bulk=bulk)
    warnings.extend(planned.warnings)
    if planned.skip:
        if planned.skip == "owner_conflict" and conflicts is not None:
            conflicts.append(planned.nid)
        return None
    nid, label, pk, key = planned.nid, planned.label, planned.pk, planned.key
    is_entity, matched, current = planned.is_entity, planned.matched, planned.current
    plan, tracked = planned.plan, planned.tracked
    sets = [f"n.{col} = ${col}" for col in plan]
    params = {"id": key, **plan}

    def _set(col, val):
        sets.append(f"n.{col} = ${col}")
        params[col] = val

    change = "created" if not matched else "updated" if plan else "unchanged"
    if tracked:
        incoming = {c: params[c] for c in tracked if c in params}
        if matched and not revstamp.differs(current, incoming):
            change = "unchanged"
        if not matched or revstamp.differs(current, incoming):
            _set("updated_at", revstamp.hlc_now(store))
            _set("rev", int(current.get("rev") or 0) + 1)
            _set("sync_seq", revstamp.next_seq(store, owner))

    sets = _validity_columns(label, sets, params)
    set_clause = (" SET " + ", ".join(sets)) if sets else ""
    deferred = bulk is not None and bool(sets)
    if deferred:
        span_src = current if matched else {}
        if label == "Decision":
            eff_props = _props_to_obj(plan["props"] if "props" in plan else span_src.get("props"))
            span_update = {c: str(eff_props.get(c) or "") for c in ("valid_from", "valid_until")}
        else:
            span_update = {c: plan[c] for c in ("valid_from", "valid_until") if c in plan}
        bulk.add_node(label, pk, key, tuple(c for c in params if c != "id"), {c: params[c] for c in params if c != "id"},
                      {**span_src, **span_update})
    else:
        try:
            store.run(f"MERGE (n:{label} {{{pk}: $id}}){set_clause}", params)
        except Exception as exc:
            warnings.append(f"node write failed — skipped (id={nid}, label={label}): {exc}")
            return None

    if label in _DERIVED_LABELS and path_index.enabled(store):
        derived = {**current, **plan}
        derived.setdefault("owner_id", owner)
        if deferred:
            bulk.add_derived(label, pk, key, derived)
        else:
            try:
                path_index.sync_written(store, label, pk, key, derived)
            except Exception as exc:
                warnings.append(f"path index not updated (id={nid}): {exc}")

    if "domain" in params and label in domain_hierarchy.DOMAIN_LABELS:
        try:
            domain_hierarchy.link_node(store, label, key, params["domain"])
        except Exception as exc:
            warnings.append(f"domain hierarchy not updated (id={nid}): {exc}")

    if label != "Domain" and not nid.startswith(_qb.DOC_MIRROR_PREFIX):
        eff = {**current, **plan}
        eff_owner = str(eff.get("owner_id") or owner or "")
        kind_tag = "entity" if is_entity else label.lower()
        fields = dict(title=str(eff.get("title") or ""), props=eff.get("props"),
                      one_liner=str(eff.get("one_liner") or ""), summary=str(eff.get("summary") or ""))
        if deferred and matched:
            if ididx.node_indexable(eff_owner, kind_tag, nid):
                bulk.sync_entries(eff_owner, kind_tag, nid, ididx.build_node_entries(eff_owner, kind_tag, nid, **fields))
        elif deferred:
            bulk.add_entries(ididx.build_node_entries(eff_owner, kind_tag, nid, **fields))
        else:
            ididx.sync_node_identifiers(store, eff_owner, kind_tag, nid, **fields)

    if changes is not None:
        changes.append({"id": nid, "kind": planned.ntype, "change": change})
    return "matched" if matched else "created"


_merge_node = merge_node


_ERR_DISALLOWED_PAIR = "edge_disallowed_pair"

_ALLOWED_PAIRS_HINT = (
    "allowed pairs (concept and decision are interchangeable endpoints, "
    "except relates_to, which never takes a decision): "
    "supersedes = new→old of the same kind (record→record, decision→decision, "
    "concept:doc.*→concept:doc.*), with nonempty evidence; "
    "relates_to = concept→concept; "
    "prerequisite_of|derives_from|inherits_from = concept|decision → concept|decision; "
    "relates_to|derives_from = record→record, two distinct records, with nonempty evidence; "
    "returns_to = distinct role concepts, with nonempty evidence; "
    "record → concept|decision for any of those four; "
    "connects_via = bridge → concept|decision; "
    "about = episode|decision → concept|decision, decision→open-entity; "
    "any-type = open-entity↔open-entity|concept|decision (TYPED)"
)

_EDGE_WARN_REASONS = {
    "undeclared_endpoint":
        "endpoint not found — it is not in this payload's `nodes`, and no node with "
        "that id exists in the store under your ownership. Check the id (they are "
        "exact and type-prefixed), or author the node in this same call",
    "skipped_endpoint":
        "endpoint was declared but did not merge — it was skipped earlier in this same "
        "call, so its edges went down with it. Fix the node first: the reason is in the "
        "node warnings above (missing title, id owned by another tenant, and so on)",
    "unsupported_type": f"unsupported edge type; {_ALLOWED_PAIRS_HINT}",
}

_EDGE_WARN_SAMPLE = 8


def _warn_edge(warnings: list[str], rollup: dict[str, list[str]] | None,
               reason: str, label: str, full: str) -> None:
    if rollup is None:
        warnings.append(full)
    else:
        rollup.setdefault(reason, []).append(label)


def _flush_edge_warnings(rollup: dict[str, list[str]], warnings: list[str]) -> None:
    for reason, labels in rollup.items():
        head = labels[:_EDGE_WARN_SAMPLE]
        rest = len(labels) - len(head)
        warnings.append(
            f"{len(labels)} edge(s) skipped — {_EDGE_WARN_REASONS[reason]}: "
            f"{', '.join(head)}" + (f" (+{rest} more)" if rest > 0 else ""))


def _edge_exists(store, rel: str, ends: _Ends, src: str, dst: str,
                 *, owner: str | None = None, osc: bool = False) -> bool:
    (sl, sp), (dl, dp) = ends
    own = f" AND a.owner_id = $owner AND b.owner_id = $owner" if osc else ""
    r = store.run(f"MATCH (a:{sl})-[:{rel}]->(b:{dl}) "
                  f"WHERE a.{sp} = $s AND b.{dp} = $d{own} RETURN count(*) AS c",
                  {"s": src, "d": dst, **({"owner": owner} if osc else {})})
    return bool(r and r[0].get("c"))


def _edge_values(store, rel: str, ends: _Ends, src: str, dst: str,
                 *, owner: str | None = None, osc: bool = False) -> dict | None:
    if rel not in EDGE_EVIDENCE_RELS:
        return {} if _edge_exists(store, rel, ends, src, dst, owner=owner, osc=osc) else None
    (sl, sp), (dl, dp) = ends
    own = f" AND a.owner_id = $owner AND b.owner_id = $owner" if osc else ""
    rows = store.run(f"MATCH (a:{sl})-[r:{rel}]->(b:{dl}) "
                     f"WHERE a.{sp} = $s AND b.{dp} = $d{own} "
                     "RETURN r.evidence AS ev, r.confidence AS conf",
                     {"s": src, "d": dst, **({"owner": owner} if osc else {})})
    if not rows:
        return None
    return {"evid": rows[0].get("ev"), "conf": rows[0].get("conf")}


def _edge_values_change(stored: dict | None, ev_p: dict) -> bool:
    if stored is None:
        return True
    if "evid" in ev_p and (ev_p["evid"] or "") != (stored.get("evid") or ""):
        return True
    if "conf" in ev_p:
        held = stored.get("conf")
        return held is None or float(held) != ev_p["conf"]
    return False


def stamp_edge_endpoints(store, rel: str, ends: _Ends, src: str, dst: str,
                         owner: str, *, osc: bool = False,
                         warnings: list[str] | None = None) -> None:
    own = " AND n.owner_id = $owner" if osc else ""
    op = {"owner": owner} if osc else {}
    batched = write_batch.current(store) is not None
    for (label, pk), nid in zip(ends, (src, dst)):
        if batched:
            seq = revstamp.next_seq(store, owner)
            rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id{own} "
                             "SET n.updated_at = $ua, n.rev = coalesce(n.rev, 0) + 1, "
                             "n.sync_seq = $seq RETURN n.rev AS rev",
                             {"id": nid, "ua": revstamp.hlc_now(store), "seq": seq, **op})
            if not rows:
                revstamp.give_back_seq(store, owner, seq)
        else:
            rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id{own} RETURN n.rev AS rev",
                             {"id": nid, **op})
        if not rows:
            if osc and warnings is not None:
                warnings.append(
                    f"edge endpoint not stamped — {nid} is not yours, so its revision "
                    "was left alone (the edge itself merged). Cross-owner edges do not "
                    "propagate: the other side never sees it")
            continue
        if batched:
            continue
        store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id{own} "
                  "SET n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
                  {"id": nid, "ua": revstamp.hlc_now(store),
                   "rev": int(rows[0].get("rev") or 0) + 1,
                   "seq": revstamp.next_seq(store, owner), **op})
    _drop_edge_tombstone(store, pkns.ekey(owner, src, rel, dst), osc=osc, op=op)


_stamp_edge_endpoints = stamp_edge_endpoints


def _edge_changed(store, rel: str, ends: _Ends, src: str, dst: str, owner: str, *, osc: bool,
                  warnings: list[str], stamp: bool, changed: list | None) -> None:
    if stamp:
        _stamp_edge_endpoints(store, rel, ends, src, dst, owner, osc=osc, warnings=warnings)
    if changed is not None:
        changed.extend((label, pk, nid) for (label, pk), nid in zip(ends, (src, dst)))


def _drop_edge_tombstone(store, ekey: str, *, osc: bool, op: dict) -> None:
    batch = write_batch.current(store)
    if batch is not None:
        key = ("edge_tombstones", op.get("owner") if osc else None)
        if key not in batch.memo:
            rows = store.run("MATCH (t:_EdgeTombstone)"
                             + (" WHERE t.owner_id = $owner" if osc else "")
                             + " RETURN count(t) AS c", op if osc else {})
            batch.memo[key] = bool(rows and int(rows[0].get("c") or 0))
        if not batch.memo[key]:
            return
    store.run("MATCH (t:_EdgeTombstone) WHERE t.ekey = $k"
              + (" AND t.owner_id = $owner" if osc else "") + " DELETE t",
              {"k": ekey, **op})


def _resolve_endpoint_type(store, nid: str, *, owner: str | None,
                           osc: bool) -> str:
    prefix = nid.split(":", 1)[0] if ":" in nid else ""
    if prefix == "domain":
        return ""
    own = " AND n.owner_id = $owner" if osc else ""
    params = {"id": _key(owner, nid), **({"owner": owner} if osc else {})}
    try:
        if not prefix or prefix in _NODE_MAP:
            ntype = prefix or "concept"
            label, pk = _NODE_MAP[ntype]
            rows = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} = $id{own} RETURN count(n) AS c",
                params)
            return ntype if (rows and rows[0].get("c")) else ""
        rows = store.run(
            f"MATCH (n:{_ENTITY_LABEL}) WHERE n.{_ENTITY_ID} = $id{own} "
            "RETURN n.type AS t", params)
        return str(rows[0].get("t") or "") if rows else ""
    except Exception:
        return ""


class _EdgeCall:

    def __init__(self, store, edge: dict, warnings: list[str], etype: str, src: str, dst: str, *,
                 owner: str | None, owner_explicit: bool, stamp_edges: bool,
                 changed: list | None, born, keep_origin: bool = False,
                 typed_seen: dict | None = None, bulk: BulkWrites | None = None):
        self.store, self.edge, self.warnings = store, edge, warnings
        self.bulk = bulk
        self.etype, self.src, self.dst = etype, src, dst
        self.owner, self.stamp_edges, self.changed = owner, stamp_edges, changed
        self.osc = osc = bool(owner_explicit and owner)
        self.eowner = eowner = owner or DEFAULT_OWNER
        self.ksrc, self.kdst = _key(eowner, src), _key(eowner, dst)
        self.born = born or (lambda: revstamp.hlc_now(store))
        self.op = {"owner": owner} if osc else {}
        self.keep_origin = keep_origin
        self.typed_seen = {} if typed_seen is None else typed_seen
        self.unchanged = False
        self.typed = False
        self.probe: list | None = None

    def o(self, var: str) -> str:
        return f" AND {var}.owner_id = $owner" if self.osc else ""

    def birth_set(self, rel_var: str) -> tuple[str, dict]:
        return (f" ON CREATE SET {rel_var}.created = $ecreated",
                {"ecreated": str(self.edge.get("created") or "") or self.born()})

    def ev_set(self, rel_var: str, rel: str) -> tuple[str, dict]:
        edge, warnings, src, dst = self.edge, self.warnings, self.src, self.dst
        ev, conf = edge.get("evidence"), edge.get("confidence")
        if rel != _TYPED_REL and edge.get("props") is not None:
            warnings.append(_Dropped(
                f"edge props not stored on {rel} — kept only on TYPED ({src}→{dst})"))
        if rel not in EDGE_EVIDENCE_RELS:
            unkept = [n for n, v in (("evidence", ev), ("confidence", conf))
                      if v is not None]
            if unkept:
                warnings.append(_Dropped(
                    f"edge {' and '.join(unkept)} not stored on {rel} — that relation "
                    f"has no such column ({src}→{dst}); kept only on "
                    f"{', '.join(EDGE_EVIDENCE_RELS)}"))
            return "", {}
        sets, p = [], {}
        if ev is not None:
            sets.append(f"{rel_var}.evidence = $evid"); p["evid"] = str(ev)
        if conf is not None:
            try:
                p["conf"] = float(conf); sets.append(f"{rel_var}.confidence = $conf")
            except (TypeError, ValueError):
                warnings.append(_Dropped(f"edge confidence not a number — ignored ({src}→{dst})"))
        origin = edge.get("origin")
        if self.keep_origin and isinstance(origin, str) and rel in EDGE_ORIGIN_RELS:
            sets.append(f"{rel_var}.origin = $eorigin"); p["eorigin"] = origin
        return ((" SET " + ", ".join(sets)) if sets else ""), p


def _edge_end(ntype: str) -> tuple[str, str]:
    return _NODE_MAP[ntype]


def _edge_screen(edge: dict, warnings: list[str]) -> tuple[str, str, str] | None:
    etype = (edge.get("type") or "").strip()
    src, dst = (edge.get("from") or "").strip(), (edge.get("to") or "").strip()
    if pkns.has_sep(edge):
        warnings.append(
            f"edge contains U+001F (reserved for PK namespacing) — skipped ({src}→{dst})")
        return None
    return etype, src, dst


def _edge_endpoint_types(c: _EdgeCall, types: dict[str, str],
                         declared: set[str] | None) -> tuple[str, str]:
    src, dst = c.src, c.dst
    st, dt = types.get(src, ""), types.get(dst, "")
    if src and not st and not (declared and src in declared):
        st = _endpoint_type(c, src)
    if dst and not dt and not (declared and dst in declared):
        dt = _endpoint_type(c, dst)
    return st, dt


def _endpoint_type(c: _EdgeCall, nid: str) -> str:
    if c.bulk is not None and nid in c.bulk.resolved:
        return c.bulk.resolved[nid]
    if c.probe is not None:
        return ""
    return _resolve_endpoint_type(c.store, nid, owner=c.eowner, osc=c.osc)


def _typed_end(ntype: str) -> tuple[str, str]:
    return (_ENTITY_LABEL, _ENTITY_ID) if _is_open(ntype) else _edge_end(ntype)


def _merge_typed_edge(c: _EdgeCall, st: str, dt: str) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    ksrc, kdst, op = c.ksrc, c.kdst, c.op
    _o, _birth_set, _ev_set = c.o, c.birth_set, c.ev_set
    if not etype:
        warnings.append(f"edge without type — skipped ({src}→{dst})")
        return None
    (sl, sp), (dl, dp) = _typed_end(st), _typed_end(dt)
    raw_props = edge.get("props")
    if raw_props is None:
        in_props: dict = {}
    elif isinstance(raw_props, dict):
        in_props = dict(raw_props)
    else:
        warnings.append(_Dropped(f"edge props must be an object — ignored ({src}→{dst})"))
        in_props = {}
    params = {"s": ksrc, "d": kdst, "t": etype, **op}
    held = store.run(
        f"MATCH (a:{sl})-[r:{_TYPED_REL}]->(b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d AND r.type = $t{_o('a')}{_o('b')} "
        "RETURN r.evidence AS ev, r.confidence AS conf, r.props AS props, r.origin AS origin", params)
    c.typed = True
    if held:
        row = held[0]
        old_props = _props_to_obj(row.get("props"))
        old_ev = str(row.get("ev") or "")
        old_conf = row.get("conf")
        old_origin = str(row.get("origin") or "")
        merged_props = {**old_props, **in_props} if in_props else dict(old_props)
        ev_in = edge.get("evidence")
        conf_in = edge.get("confidence")
        origin_in = edge.get("origin")
        ev_changed = ev_in is not None and str(ev_in) != old_ev
        conf_changed = False
        if conf_in is not None:
            try:
                conf_changed = old_conf is None or abs(float(conf_in) - float(old_conf)) > 1e-12
            except (TypeError, ValueError):
                conf_changed = False
        origin_changed = c.keep_origin and isinstance(origin_in, str) and origin_in != old_origin
        props_changed = merged_props != old_props
        if not (props_changed or ev_changed or conf_changed or origin_changed):
            return "unchanged"
        ev_set, ev_p = _ev_set("r", _TYPED_REL)
        set_parts: list[str] = []
        upd_p: dict = {**params, **ev_p}
        if ev_set:
            set_parts.append(ev_set[len(" SET "):])
        if props_changed:
            set_parts.append("r.props = $eprops")
            upd_p["eprops"] = json.dumps(merged_props, ensure_ascii=False, sort_keys=True)
        if set_parts:
            store.run(
                f"MATCH (a:{sl})-[r:{_TYPED_REL}]->(b:{dl}) "
                f"WHERE a.{sp} = $s AND b.{dp} = $d AND r.type = $t{_o('a')}{_o('b')} "
                "SET " + ", ".join(set_parts), upd_p)
        detail = (f"props merged ({', '.join(sorted(merged_props))})" if merged_props
                  else ("evidence, confidence, or origin updated" if origin_changed
                        else "evidence or confidence updated"))
        warnings.append(
            f"edge merged into the existing {etype} edge ({src}→{dst}) — TYPED keeps one "
            f"edge per type between a pair; {detail}")
        return "merged"
    b_set, b_p = _birth_set("r")
    ev_set, ev_p = _ev_set("r", _TYPED_REL)
    prop_val = json.dumps(in_props, ensure_ascii=False, sort_keys=True) if in_props else ""
    if ev_set:
        tail = f"{ev_set}, r.props = $eprops"
    else:
        tail = " SET r.props = $eprops"
    store.run(
        f"MATCH (a:{sl}), (b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
        f"MERGE (a)-[r:{_TYPED_REL} {{type: $t}}]->(b){b_set}{tail}",
        {**params, **b_p, **ev_p, "eprops": prop_val})
    return "created"


_EDGE_KEYS = frozenset({"type", "from", "to", "evidence", "confidence", "created", "role", "props"})


def _warn_ignored_edge_keys(edge, warned: set[str], warnings: list[str], *,
                            keep_origin: bool) -> None:
    if not isinstance(edge, dict):
        return
    known = _EDGE_KEYS | {"origin"} if keep_origin else _EDGE_KEYS
    for k in edge:
        if k in known or k in warned:
            continue
        warned.add(k)
        src, dst = str(edge.get("from") or "").strip(), str(edge.get("to") or "").strip()
        warnings.append(_Dropped(
            f"edge key '{k}' ignored — the write path does not store it (first seen on "
            f"{src}→{dst}); edges keep only type, from, to, created and, on some "
            "relations, evidence, confidence and role"))


def _edge_unresolved(c: _EdgeCall, st: str, dt: str, declared: set[str] | None,
                     rollup: dict[str, list[str]] | None) -> bool:
    warnings, etype, src, dst = c.warnings, c.etype, c.src, c.dst
    unresolved = [n for n, t in ((src, st), (dst, dt)) if n and not t]
    if unresolved:
        reason = ("skipped_endpoint"
                  if declared and any(n in declared for n in unresolved)
                  else "undeclared_endpoint")
        _warn_edge(warnings, rollup, reason, ", ".join(unresolved),
                   f"edge '{etype}' skipped — {', '.join(unresolved)} "
                   f"({st or '?'}→{dt or '?'}): {_EDGE_WARN_REASONS[reason]}")
        return True
    return False


_REFUSAL_WARNINGS = {
    "unsupported_type": "unsupported edge type '{etype}' — skipped ({src}→{dst}); {hint}",
    "returns_to_pair": "returns_to expects distinct role concepts and nonempty evidence; "
                       "skipped ({src}→{dst})",
    "connects_pair": "{err}: connects_via expects bridge→concept|decision — "
                     "skipped ({sq}→{dq}); {hint}",
    "supersedes_pair": "{err}: supersedes expects two distinct nodes of the same "
                       "kind (record, decision, or concept:doc.* document mirrors) and nonempty "
                       "evidence — skipped ({sq}→{dq})",
    "about_pair": "{err}: about expects episode|decision→concept|decision — "
                  "skipped ({sq}→{dq}); {hint}",
    "record_relation_pair": "{err}: {etype} between records expects two distinct records "
                            "and nonempty evidence — skipped ({src}→{dst})",
    "relates_to_decision": "{err}: relates_to is concept→concept only — skipped "
                           "({st}→{dt}); for a decision use `about` (decision→concept) or "
                           "`derives_from`/`prerequisite_of` (decision lineage)",
    "disallowed_pair": "{err}: edge '{etype}' between {st}→{dt} 미지원 — skipped; {hint}",
}


def _warn_refused(c: _EdgeCall, st: str, dt: str, reason: str,
                  rollup: dict[str, list[str]] | None) -> None:
    full = _REFUSAL_WARNINGS[reason].format(
        etype=c.etype, src=c.src, dst=c.dst, st=st, dt=dt, sq=st or "?", dq=dt or "?",
        err=_ERR_DISALLOWED_PAIR, hint=_ALLOWED_PAIRS_HINT)
    if reason == "unsupported_type":
        _warn_edge(c.warnings, rollup, reason, f"{c.src}→{c.dst} ({c.etype})", full)
    else:
        c.warnings.append(full)


def _returns_to_refused(c: _EdgeCall) -> bool:
    edge, src, dst = c.edge, c.src, c.dst
    return (src == dst or not role_contract.is_role_id(src) or not role_contract.is_role_id(dst)
            or not isinstance(edge.get("evidence"), str) or not edge["evidence"].strip())


def _record_relation_refused(c: _EdgeCall) -> bool:
    evidence = c.edge.get("evidence")
    return c.src == c.dst or not isinstance(evidence, str) or not evidence.strip()


def _merge_connects_edge(c: _EdgeCall, st: str, dt: str) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    owner, eowner, osc, ksrc, kdst, op = c.owner, c.eowner, c.osc, c.ksrc, c.kdst, c.op
    stamp_edges, changed = c.stamp_edges, c.changed
    _o, _birth_set, _ev_set, _end = c.o, c.birth_set, c.ev_set, _edge_end
    (dl, dp) = _end(dt)
    role = (edge.get("role") or "").strip()
    _ev_set("r", "CONNECTS")
    b_set, b_p = _birth_set("r")
    if role:
        store.run(
            f"MATCH (a:Bridge), (b:{dl}) "
            f"WHERE a.bridge_id = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
            f"MERGE (a)-[r:CONNECTS {{role: $role}}]->(b){b_set}",
            {"s": ksrc, "d": kdst, "role": role, **op, **b_p})
    else:
        store.run(
            f"MATCH (a:Bridge), (b:{dl}) "
            f"WHERE a.bridge_id = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
            f"MERGE (a)-[r:CONNECTS]->(b){b_set}",
            {"s": ksrc, "d": kdst, **op, **b_p})
    return "created"


def _supersedes_ok(c: _EdgeCall, st: str) -> bool:
    edge, src, dst = c.edge, c.src, c.dst
    return bool(src != dst
                and (st != "concept" or (src.startswith(_qb.DOC_MIRROR_PREFIX)
                                         and dst.startswith(_qb.DOC_MIRROR_PREFIX)))
                and isinstance(edge.get("evidence"), str) and edge["evidence"].strip())


def _merge_supersedes_edge(c: _EdgeCall, st: str, dt: str) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    owner, eowner, osc, ksrc, kdst, op = c.owner, c.eowner, c.osc, c.ksrc, c.kdst, c.op
    stamp_edges, changed = c.stamp_edges, c.changed
    _o, _birth_set, _ev_set, _end = c.o, c.birth_set, c.ev_set, _edge_end
    if not _supersedes_ok(c, st):
        _warn_refused(c, st, dt, "supersedes_pair", None)
        return None
    ends = (_end(st), _end(dt))
    (sl, sp), (dl, dp) = ends
    if _bulk_edge(c, _SUPERSEDES_REL, ends, st, dt):
        _warn_supersede_interval(store, st, ends, ksrc, kdst, src, dst, warnings, c.bulk)
        return "created"
    was = _edge_values(store, _SUPERSEDES_REL, ends, ksrc, kdst, owner=owner, osc=osc)
    ev_set, ev_p = _ev_set("r", _SUPERSEDES_REL)
    b_set, b_p = _birth_set("r")
    store.run(
        f"MATCH (a:{sl}), (b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
        f"MERGE (a)-[r:{_SUPERSEDES_REL}]->(b){b_set}{ev_set}",
        {"s": ksrc, "d": kdst, **op, **ev_p, **b_p})
    if _edge_values_change(was, ev_p):
        _edge_changed(store, _SUPERSEDES_REL, ends, ksrc, kdst, eowner, osc=osc,
                      warnings=warnings, stamp=stamp_edges, changed=changed)
    else:
        c.unchanged = True
    _warn_supersede_interval(store, st, ends, ksrc, kdst, src, dst, warnings)
    return "created"


def _merge_about_edge(c: _EdgeCall, st: str, dt: str) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    owner, eowner, osc, ksrc, kdst, op = c.owner, c.eowner, c.osc, c.ksrc, c.kdst, c.op
    stamp_edges, changed = c.stamp_edges, c.changed
    _o, _birth_set, _ev_set, _end = c.o, c.birth_set, c.ev_set, _edge_end
    rel = _EC_EDGES[etype]
    (sl, sp), (dl, dp) = ends = (_end(st), _end(dt))
    if _bulk_edge(c, rel, ends, st, dt):
        return "created"
    was = _edge_values(store, rel, ends, ksrc, kdst, owner=owner, osc=osc)
    ev_set, ev_p = _ev_set("r", rel)
    b_set, b_p = _birth_set("r")
    store.run(
        f"MATCH (a:{sl}), (b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
        f"MERGE (a)-[r:{rel}]->(b){b_set}{ev_set}",
        {"s": ksrc, "d": kdst, **op, **ev_p, **b_p})
    if _edge_values_change(was, ev_p):
        _edge_changed(store, rel, ends, ksrc, kdst, eowner, osc=osc,
                      warnings=warnings, stamp=stamp_edges, changed=changed)
    else:
        c.unchanged = True
    return "created"


def _bulk_edge(c: _EdgeCall, rel: str, ends: _Ends, st: str, dt: str, *,
               symmetric: bool = False, etype: str = "") -> bool:
    bulk = c.bulk
    if bulk is None:
        return False
    name = edge_name(rel, etype)
    fresh = bulk.partner(c.src, st, c.dst, dt)
    stored = not fresh and bulk.stored_pair(c.src, st, c.dst, dt)
    if c.probe is not None:
        if stored:
            c.probe.append((rel, ends, etype, c.ksrc, c.kdst, symmetric))
        return True
    if not (fresh or stored) or bulk.holds(name, c.ksrc, c.kdst, symmetric=symmetric):
        bulk.flush()
        return False
    was = bulk.take(name, c.ksrc, c.kdst, symmetric=symmetric) if stored else None
    if was is MISS:
        bulk.flush()
        return False
    _ev_set, ev_p = c.ev_set("r", rel)
    _b_set, b_p = c.birth_set("r")
    bulk.add(rel, ends, c.ksrc, c.kdst, created=b_p["ecreated"], ev_set=_ev_set, ev_params=ev_p, etype=etype)
    changes = _edge_values_change(was, ev_p)
    if c.stamp_edges and (changes or etype):
        bulk.stamp(ends, c.ksrc, c.kdst)
        _drop_edge_tombstone(c.store, pkns.ekey(c.eowner, c.ksrc, name, c.kdst), osc=c.osc, op=c.op)
    if changes:
        if c.changed is not None:
            c.changed.extend((label, pk, nid) for (label, pk), nid in zip(ends, (c.ksrc, c.kdst)))
    elif not etype:
        c.unchanged = True
    return True


def _merge_semantic_edge(c: _EdgeCall, st: str, dt: str, wiki: bool) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    owner, eowner, osc, ksrc, kdst, op = c.owner, c.eowner, c.osc, c.ksrc, c.kdst, c.op
    stamp_edges, changed = c.stamp_edges, c.changed
    _o, _birth_set, _ev_set, _end = c.o, c.birth_set, c.ev_set, _edge_end
    (sl, sp), (dl, dp) = ends = (_end(st), _end(dt))
    if _bulk_edge(c, _CC_EDGES[etype], ends, st, dt, symmetric=etype == "relates_to"):
        return "created"
    if etype == "relates_to":
        rev = store.run(
            f"MATCH (b:{dl})-[:RELATED_TO]->(a:{sl}) "
            f"WHERE b.{dp} = $d AND a.{sp} = $s{_o('b')}{_o('a')} "
            "RETURN count(*) AS c",
            {"s": ksrc, "d": kdst, **op})
        if rev and rev[0].get("c"):
            ev_set, ev_p = _ev_set("r", "RELATED_TO")
            if ev_set:
                rends = ((dl, dp), (sl, sp))
                held = _edge_values(store, "RELATED_TO", rends, kdst, ksrc,
                                    owner=owner, osc=osc)
                store.run(
                    f"MATCH (b:{dl})-[r:RELATED_TO]->(a:{sl}) "
                    f"WHERE b.{dp} = $d AND a.{sp} = $s{_o('b')}{_o('a')}{ev_set}",
                    {"s": ksrc, "d": kdst, **op, **ev_p})
                if _edge_values_change(held, ev_p):
                    _edge_changed(store, "RELATED_TO", rends, kdst, ksrc, eowner, osc=osc,
                                  warnings=warnings, stamp=stamp_edges, changed=changed)
            return "skipped_duplicate"
    rel = _CC_EDGES[etype]
    was = _edge_values(store, rel, ends, ksrc, kdst, owner=owner, osc=osc)
    ev_set, ev_p = _ev_set("r", rel)
    b_set, b_p = _birth_set("r")
    store.run(
        f"MATCH (a:{sl}), (b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
        f"MERGE (a)-[r:{rel}]->(b){b_set}{ev_set}",
        {"s": ksrc, "d": kdst, **op, **ev_p, **b_p})
    if _edge_values_change(was, ev_p):
        _edge_changed(store, rel, ends, ksrc, kdst, eowner, osc=osc,
                      warnings=warnings, stamp=stamp_edges, changed=changed)
    else:
        c.unchanged = True
    return "created"


def _merge_record_edge(c: _EdgeCall, dt: str) -> str | None:
    store, edge, warnings, etype, src, dst = c.store, c.edge, c.warnings, c.etype, c.src, c.dst
    owner, eowner, osc, ksrc, kdst, op = c.owner, c.eowner, c.osc, c.ksrc, c.kdst, c.op
    stamp_edges, changed = c.stamp_edges, c.changed
    _o, _birth_set, _ev_set, _end = c.o, c.birth_set, c.ev_set, _edge_end
    (dl, dp) = _end(dt)
    if _bulk_edge(c, "ATTACHES_TO", (_end("record"), (dl, dp)), "record", dt, etype=etype):
        return "created"
    ev_set, ev_p = _ev_set("r", "ATTACHES_TO")
    b_set, b_p = _birth_set("r")
    held = None
    if changed is not None:
        rows = store.run(
            f"MATCH (a:Record)-[r:ATTACHES_TO]->(b:{dl}) "
            f"WHERE a.record_id = $s AND b.{dp} = $d AND r.type = $t{_o('a')}{_o('b')} "
            "RETURN r.evidence AS ev, r.confidence AS conf",
            {"s": ksrc, "d": kdst, "t": etype, **op})
        held = {"evid": rows[0].get("ev"), "conf": rows[0].get("conf")} if rows else None
    store.run(
        f"MATCH (a:Record), (b:{dl}) "
        f"WHERE a.record_id = $s AND b.{dp} = $d{_o('a')}{_o('b')} "
        f"MERGE (a)-[r:ATTACHES_TO {{type: $t}}]->(b){b_set}{ev_set}",
        {"s": ksrc, "d": kdst, "t": etype, **op, **ev_p, **b_p})
    if changed is not None and _edge_values_change(held, ev_p):
        _edge_changed(store, "ATTACHES_TO", (("Record", "record_id"), (dl, dp)), ksrc, kdst,
                      eowner, osc=osc, warnings=warnings, stamp=False, changed=changed)
    if stamp_edges:
        _stamp_edge_endpoints(store, "ATTACHES_TO", (("Record", "record_id"), (dl, dp)),
                              ksrc, kdst, eowner, osc=osc, warnings=warnings)
        _drop_edge_tombstone(store, pkns.ekey(eowner, ksrc, "ATTACHES_TO:" + etype, kdst),
                             osc=osc, op=op)
    return "created"


def _merge_edge(store, edge: dict, types: dict[str, str], warnings: list[str],
                *, owner: str | None = None, owner_explicit: bool = False,
                stamp_edges: bool = True,
                rollup: dict[str, list[str]] | None = None,
                declared: set[str] | None = None,
                born=None, changed: list | None = None,
                keep_origin: bool = False, unchanged: list | None = None,
                typed_seen: dict | None = None, typed: list | None = None,
                bulk: BulkWrites | None = None, probe: list | None = None) -> str | None:
    screened = _edge_screen(edge, warnings)
    if screened is None:
        return None
    etype, src, dst = screened
    c = _EdgeCall(store, edge, warnings, etype, src, dst, owner=owner,
                  owner_explicit=owner_explicit, stamp_edges=stamp_edges, changed=changed,
                  born=born, keep_origin=keep_origin, typed_seen=typed_seen, bulk=bulk)
    c.probe = probe
    if bulk is not None and probe is None and not bulk.bulkable(
            src, types.get(src, "") or bulk.resolved.get(src, ""), dst, types.get(dst, "") or bulk.resolved.get(dst, "")):
        bulk.settle(c.ksrc, c.kdst)
    result = _merge_edge_kind(c, types, declared, rollup)
    if unchanged is not None and result == "created" and c.unchanged:
        unchanged.append(edge)
    if typed is not None and c.typed:
        typed.append(etype)
    return result


_BULK_NODE_TYPES = frozenset({"record", "concept", "bridge", "episode", "decision"})
_BULK_ROUTES = frozenset({edge_routing.SEMANTIC, edge_routing.RECORD_RELATION, edge_routing.ABOUT,
                          edge_routing.SUPERSEDES, edge_routing.RECORD})


def _merge_edge_kind(c: _EdgeCall, types: dict[str, str], declared: set[str] | None,
                     rollup: dict[str, list[str]] | None) -> str | None:
    st, dt = _edge_endpoint_types(c, types, declared)
    if _edge_unresolved(c, st, dt, declared, rollup):
        return None
    route = edge_routing.edge_route(st, dt, c.etype, wiki=wiki_pairs_open(c.owner))
    if isinstance(route, edge_routing.EdgeRefusal):
        _warn_refused(c, st, dt, route.reason, rollup)
        return None
    if c.probe is not None and route.route not in _BULK_ROUTES:
        return None
    if c.bulk is not None and route.route not in _BULK_ROUTES:
        c.bulk.settle(c.ksrc, c.kdst)
    if route.route == edge_routing.TYPED:
        return _merge_typed_edge(c, st, dt)
    if c.etype == edge_routing.RETURNS_TO_EDGE and _returns_to_refused(c):
        _warn_refused(c, st, dt, "returns_to_pair", rollup)
        return None
    if route.route == edge_routing.CONNECTS:
        return _merge_connects_edge(c, st, dt)
    if route.route == edge_routing.SUPERSEDES:
        return _merge_supersedes_edge(c, st, dt)
    if route.route == edge_routing.ABOUT:
        return _merge_about_edge(c, st, dt)
    if route.route == edge_routing.SEMANTIC:
        return _merge_semantic_edge(c, st, dt, route.wiki)
    if route.route == edge_routing.RECORD_RELATION:
        if _record_relation_refused(c):
            _warn_refused(c, st, dt, "record_relation_pair", rollup)
            return None
        return _merge_semantic_edge(c, st, dt, False)
    return _merge_record_edge(c, dt)


def edge_key(edge: dict) -> str:
    return "|".join(str(edge.get(k) or "").strip() for k in ("from", "type", "to"))


def _held_state(stored: dict | None, ev_p: dict) -> str:
    if stored is None:
        return "new"
    return "changed" if _edge_values_change(stored, ev_p) else "exists"


def _typed_state(c: _EdgeCall, st: str, dt: str) -> str:
    (sl, sp), (dl, dp) = _typed_end(st), _typed_end(dt)
    held = c.store.run(
        f"MATCH (a:{sl})-[r:{_TYPED_REL}]->(b:{dl}) "
        f"WHERE a.{sp} = $s AND b.{dp} = $d AND r.type = $t{c.o('a')}{c.o('b')} "
        "RETURN r.evidence AS ev, r.confidence AS conf, r.props AS props",
        {"s": c.ksrc, "d": c.kdst, "t": c.etype, **c.op})
    if not held:
        return "new"
    old_props = _props_to_obj(held[0].get("props"))
    in_props = c.edge.get("props") if isinstance(c.edge.get("props"), dict) else {}
    if in_props and {**old_props, **in_props} != old_props:
        return "changed"
    stored = {"evid": held[0].get("ev"), "conf": held[0].get("conf")}
    return _held_state(stored, _plain_ev(c.edge))


def _plain_ev(edge: dict) -> dict:
    out: dict = {}
    if edge.get("evidence") is not None:
        out["evid"] = str(edge["evidence"])
    if edge.get("confidence") is not None:
        try:
            out["conf"] = float(edge["confidence"])
        except (TypeError, ValueError):
            pass
    return out


def _routed_state(c: _EdgeCall, route, st: str, dt: str) -> str:
    store, ksrc, kdst, osc, owner = c.store, c.ksrc, c.kdst, c.osc, c.owner
    ev_p = _plain_ev(c.edge)
    if route.route == edge_routing.CONNECTS:
        (dl, dp) = _edge_end(dt)
        role = (c.edge.get("role") or "").strip()
        rows = store.run(
            f"MATCH (a:Bridge)-[r:CONNECTS]->(b:{dl}) "
            f"WHERE a.bridge_id = $s AND b.{dp} = $d{c.o('a')}{c.o('b')}"
            + (" AND r.role = $role" if role else "") + " RETURN count(*) AS c",
            {"s": ksrc, "d": kdst, **c.op, **({"role": role} if role else {})})
        return "exists" if rows and rows[0].get("c") else "new"
    if route.route == edge_routing.RECORD:
        (dl, dp) = _edge_end(dt)
        rows = store.run(
            f"MATCH (a:Record)-[r:ATTACHES_TO]->(b:{dl}) "
            f"WHERE a.record_id = $s AND b.{dp} = $d AND r.type = $t{c.o('a')}{c.o('b')} "
            "RETURN r.evidence AS ev, r.confidence AS conf",
            {"s": ksrc, "d": kdst, "t": c.etype, **c.op})
        return _held_state({"evid": rows[0].get("ev"), "conf": rows[0].get("conf")} if rows else None,
                           ev_p)
    ends = (_edge_end(st), _edge_end(dt))
    if route.route == edge_routing.SUPERSEDES:
        rel = _SUPERSEDES_REL
    elif route.route == edge_routing.ABOUT:
        rel = _EC_EDGES[c.etype]
    else:
        if c.etype == "relates_to":
            rends = (ends[1], ends[0])
            held = _edge_values(store, "RELATED_TO", rends, kdst, ksrc, owner=owner, osc=osc)
            if held is not None:
                return _held_state(held, ev_p if "RELATED_TO" in EDGE_EVIDENCE_RELS else {})
        rel = _CC_EDGES[c.etype]
    return _held_state(_edge_values(store, rel, ends, ksrc, kdst, owner=owner, osc=osc),
                       ev_p if rel in EDGE_EVIDENCE_RELS else {})


def edge_state(store, edge: dict, types: dict[str, str], *, owner: str,
               owner_explicit: bool, declared: set[str] | None = None,
               fresh: set[str] = frozenset()) -> tuple[str, str]:
    if not isinstance(edge, dict) or pkns.has_sep(edge):
        return "skipped", "invalid"
    etype = (edge.get("type") or "").strip()
    src, dst = (edge.get("from") or "").strip(), (edge.get("to") or "").strip()
    if not etype:
        return "skipped", "invalid"
    c = _EdgeCall(store, edge, [], etype, src, dst, owner=owner, owner_explicit=owner_explicit,
                  stamp_edges=False, changed=None, born=lambda: "")
    st, dt = _edge_endpoint_types(c, types, declared)
    if not (src and dst and st and dt):
        return "skipped", "endpoint_missing"
    route = edge_routing.edge_route(st, dt, etype, wiki=wiki_pairs_open(owner))
    if isinstance(route, edge_routing.EdgeRefusal):
        return "skipped", "refused"
    if route.route != edge_routing.TYPED:
        if etype == edge_routing.RETURNS_TO_EDGE and _returns_to_refused(c):
            return "skipped", "refused"
        if route.route == edge_routing.SUPERSEDES and not _supersedes_ok(c, st):
            return "skipped", "refused"
        if route.route == edge_routing.RECORD_RELATION and _record_relation_refused(c):
            return "skipped", "refused"
    if src in fresh or dst in fresh:
        return "new", ""
    if route.route == edge_routing.TYPED:
        state = _typed_state(c, st, dt)
    else:
        state = _routed_state(c, route, st, dt)
    return state, ("exists" if state == "exists" else "")


def _interval_of(store, kind: str, label_pk: tuple[str, str], key: str,
                 bulk: BulkWrites | None = None) -> tuple[str, str] | None:
    label, pk = label_pk
    if kind == "concept" and pkns.strip(key).startswith(_qb.DOC_MIRROR_PREFIX):
        return None
    if kind in ("record", "concept", "decision"):
        held = bulk.intervals.get((label, key)) if bulk is not None else None
        if held is not None:
            return held
        rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $k "
                         "RETURN " + validity.expr("n", "from") + " AS vf, " + validity.expr("n", "until") + " AS vu", {"k": key})
        return (str(rows[0].get("vf") or ""), str(rows[0].get("vu") or "")) if rows else None
    return None


def _warn_supersede_interval(store, kind, ends, ksrc, kdst, src, dst, warnings,
                             bulk: BulkWrites | None = None) -> None:
    new, old = (_interval_of(store, kind, ends[0], ksrc, bulk),
                _interval_of(store, kind, ends[1], kdst, bulk))
    if new is None or old is None:
        return
    vf, vu = _INTERVAL_FIELDS[kind]
    if not old[1]:
        how = (" (send props_patch with expected_rev so the other props stay)"
               if kind == "decision" else "")
        warnings.append(f"supersedes {src}→{dst}: the old {kind} has no {vu}; "
                        f"set {vu} to the date the new one starts{how} so it leaves "
                        "the current read")
    elif new[0] and old[1] != new[0]:
        warnings.append(f"supersedes {src}→{dst}: old {vu} {old[1]} differs from "
                        f"new {vf} {new[0]}")


def _about_target(store, nid: str, types: dict[str, str], owner: str | None,
                  rules: dict | None) -> str | None:
    from store.querybase import DOC_MIRROR_PREFIX
    from .space_policy import POLICY_ID
    for row in (rules or {}).get("auto_rules") or []:
        if (row.get("from") == nid and row.get("state") == "suggested" and row.get("type") == "about"
                and not str(row.get("to") or "").startswith(DOC_MIRROR_PREFIX)):
            return row["to"]
    got = store.run("MATCH (a:Decision) WHERE a.decision_id = $id RETURN a.domain AS d",
                    {"id": _key(owner, nid)}) or []
    domain = (got[0].get("d") or "") if got else ""
    same_call = [c for c, t in types.items()
                 if t == "concept" and c != POLICY_ID and not c.startswith(DOC_MIRROR_PREFIX)]
    if same_call:
        rows = store.run("MATCH (c:Concept) WHERE c.concept_id IN $ids RETURN c.concept_id AS id, "
                         "c.domain AS d", {"ids": [_key(owner, c) for c in same_call]}) or []
        in_domain = {pkns.strip(r["id"]) for r in rows if domain and r.get("d") == domain}
        return next((c for c in same_call if c in in_domain), same_call[0])
    if not domain:
        return None
    rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.domain = $d AND NOT "
                     "c.concept_id CONTAINS $p RETURN c.concept_id AS id ORDER BY id LIMIT 5",
                     {"o": owner or "", "d": domain, "p": DOC_MIRROR_PREFIX}) or []
    ids = [pkns.strip(r["id"]) for r in rows if r.get("id")]
    return next((c for c in ids if c != POLICY_ID), None)


def _about_concepts(store, owner: str | None, ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {i: [] for i in ids}
    keys = [_key(owner, i) for i in ids]
    for start in range(0, len(keys), 500):
        rows = store.run("MATCH (a:Decision)-[:ABOUT]->(c:Concept) WHERE a.decision_id IN $ids "
                         "RETURN a.decision_id AS d, c.concept_id AS c UNION ALL "
                         "MATCH (a:Decision)-[r:TYPED]->(e:Entity) WHERE a.decision_id IN $ids AND r.type = 'about' "
                         "RETURN a.decision_id AS d, e.entity_id AS c", {"ids": keys[start:start + 500]}) or []
        for r in rows:
            out.setdefault(pkns.strip(str(r.get("d") or "")), []).append(pkns.strip(str(r.get("c") or "")))
    return out


def _warn_orphan_decisions(store, types: dict[str, str], warnings: list[str],
                           *, owner: str | None = None, rules: dict | None = None,
                           hits: list | None = None) -> list[dict]:
    suggested: list[dict] = []
    if wiki_pairs_open(owner):
        return suggested
    concept_ends = (_about_concepts(store, owner, [n for n, t in types.items() if t == "decision"])
                    if hits is not None else {})
    for nid, ntype in types.items():
        if ntype != "decision":
            continue
        r = store.run("MATCH (a:Decision)-[:ABOUT]->() WHERE a.decision_id = $id "
                      "RETURN count(*) AS c", {"id": _key(owner, nid)})
        total = int(r[0].get("c") or 0) if r else 0
        r = None if total else store.run("MATCH (a:Decision)-[t:TYPED]->(:Entity) WHERE a.decision_id = $id AND t.type = 'about' "
                      "RETURN count(*) AS c", {"id": _key(owner, nid)})
        total += int(r[0].get("c") or 0) if r else 0
        head = (f"{nid} has no 'about' edge, so vinc_decide on a concept will never reach it "
                "(only naming the decision itself does).")
        if total:
            if hits is None:
                continue
            ends = concept_ends.get(nid, [])
            verdict, mirrors, _ = space_shape.subject_gap(ends)
            if verdict == "ok":
                continue
            hits.append(space_shape.Hit("S3", nid, space_shape.subject_line(nid, mirrors, total - len(ends))))
            continue
        try:
            target = _about_target(store, nid, types, owner, rules)
        except Exception:
            target = None
        if target:
            item = {"from": nid, "to": target, "type": "about"}
            suggested.append(item)
            line = f"{head} Send this edges item as is (also in suggested_edges): {json.dumps(item)}."
        else:
            line = (f"{head} There is no concept in this call or in its topic to suggest: "
                    "send the concept it decides and an about edge to it in one call.")
        warnings.append(line)
    return suggested


def _island_hits(store, edges: list, types: dict[str, str], owner: str) -> list:
    from .neighbors import node_edges
    candidates: list[str] = []
    for e in edges:
        if not isinstance(e, dict) or str(e.get("type") or "").strip().lower() != "derives_from":
            continue
        src, dst = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
        if types.get(src) == "concept" and space_shape.is_mirror(dst) and src not in candidates:
            candidates.append(src)
    candidates = candidates[:space_shape.PER_CALL]
    if not candidates:
        return []
    res = node_edges(nodes=candidates, owner=owner, dir="both", limit=5000, store=store)
    if not res.get("executed"):
        return []
    ends: dict[str, set[str]] = {c: set() for c in candidates}
    for e in res.get("edges") or []:
        for a, b in ((e.get("from"), e.get("to")), (e.get("to"), e.get("from"))):
            if a in ends and isinstance(b, str) and not b.startswith("domain:"):
                ends[a].add(b)
    out: list = []
    for nid in candidates:
        out += space_shape.island_hit(nid, sorted(ends[nid]))
    return out


def _subject_hits(store, nodes: list, types: dict[str, str], applied: dict, owner: str, lint: dict) -> list:
    wanted = {nid: p for nid, p in applied.items() if types.get(nid) == "decision" and p.subjects}
    if not wanted or not space_profile.on(lint, "P1"):
        return []
    ends = {nid: [t for t in targets if not space_shape.is_mirror(t)]
            for nid, targets in _about_concepts(store, owner, list(wanted)).items()}
    ids = sorted({t for targets in ends.values() for t in targets})
    if not ids:
        return []
    sent = {str(n.get("id") or "").strip(): n.get("props") for n in nodes if isinstance(n, dict)}
    kinds = {i: space_profile.kind_of(sent[i]) for i in ids if isinstance(sent.get(i), dict)}
    unread = [i for i in ids if i not in kinds]
    if unread:
        rows = store.run("MATCH (c:Concept) WHERE c.concept_id IN $ids RETURN c.concept_id AS id, c.props AS p",
                         {"ids": [_key(owner, i) for i in unread]}) or []
        kinds.update({pkns.strip(str(r.get("id") or "")): space_profile.kind_of(r.get("p")) for r in rows})
    out: list = []
    for nid, profile in wanted.items():
        out += space_profile.subject_hits(nid, profile, {t: kinds.get(t, "") for t in ends.get(nid, [])}, lint)
    return out


_DOMAIN_LABELS = {"decision": "Decision", "record": "Record", "concept": "Concept", "episode": "Episode"}


def _stored_domains(store, owner: str, wanted: dict[str, str]) -> dict[str, str]:
    groups: dict[str, list[str]] = {}
    for nid, ntype in wanted.items():
        groups.setdefault(_DOMAIN_LABELS.get(ntype, "Entity"), []).append(nid)
    out: dict[str, str] = {}
    for label, ids in groups.items():
        pk = domain_hierarchy.DOMAIN_LABELS[label]
        rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} IN $ids RETURN n.{pk} AS id, n.domain AS d",
                         {"ids": [_key(owner, i) for i in ids]}) or []
        out.update({pkns.strip(str(r.get("id") or "")): r.get("d") or "" for r in rows})
    return out


def _profile_hits(store, nodes: list, last: dict, types: dict[str, str], born: set, owner: str, lint: dict,
                  deciders: tuple, profiles: tuple) -> list:
    out: list = []
    stored: dict[str, str] = {}
    if profiles:
        bare = {nid: types[nid] for nid, n in last.items() if nid in types and nid not in born
                and not (isinstance(n.get("domain"), str) and n["domain"].strip())}
        stored = _stored_domains(store, owner, bare) if bare else {}
    applied: dict = {}
    for nid, n in last.items():
        if nid not in types:
            continue
        profile = space_profile.match(profiles, n.get("domain") or stored.get(nid)) if profiles else None
        if profile is not None:
            applied[nid] = profile
            tightened = space_profile.narrowed(lint, profile)
            if tightened != lint:
                out += space_shape.node_hits(n, types[nid], created=nid in born, lint=tightened, deciders=deciders)
            out += space_profile.node_hits(n, types[nid], profile, created=nid in born, lint=lint)
        out += space_profile.written_hits(n, space_deciders=deciders, lint=lint)
    for profile in {p.id: p for p in applied.values()}.values():
        out += space_profile.problem_hits(profile, lint)
    return out + _subject_hits(store, nodes, types, applied, owner, lint)


def _shape_warnings(store, nodes: list, edges: list, types: dict[str, str], born_ids: list[str], owner: str,
                    lint: dict, deciders: tuple, hits: list, profiles: tuple = ()) -> list[str]:
    born = set(born_ids)
    last = {str(n.get("id") or "").strip(): n for n in nodes if isinstance(n, dict)}
    out = list(hits)
    for nid, n in last.items():
        if nid in types:
            out += space_shape.node_hits(n, types[nid], created=nid in born, lint=lint, deciders=deciders)
    try:
        out += _profile_hits(store, nodes, last, types, born, owner, lint, deciders, profiles)
    except Exception as exc:
        print(f"[space_profile] profile checks not run: {exc}", file=sys.stderr)
    if space_shape.enabled(lint, "S11"):
        out += _island_hits(store, edges, types, owner)
    return space_shape.render(out)


def _finalize(result: dict, warnings: list[str], *, skipped: int | None = None) -> dict:
    result["warnings"] = warnings
    if (skipped > 0) if skipped is not None else bool(warnings):
        result["partial"] = True
    return result


def _domain_gate(fragment_nodes: list[dict], *, store, owner: str,
                 max_domains: int) -> dict | None:
    incoming = {d for d in ((n.get("domain") or "").strip() for n in fragment_nodes) if d}
    incoming = {d for d in incoming if not domain_hierarchy.is_reserved(d)}
    if not incoming:
        return None
    existing = domain_names(owner=owner, store=store)
    if existing is None:
        return None
    existing = {d for d in existing if not domain_hierarchy.is_reserved(d)}
    fresh = incoming - existing
    if not fresh or len(existing) + len(fresh) <= max_domains:
        return None
    return {"error": "domain_limit_reached", "limit": max_domains,
            "current": len(existing), "attempted": sorted(fresh)}


def _mention_fields(store, owner: str, ids: list[str]) -> dict | None:
    if not ids:
        return {}
    try:
        from engines.mentions_link import link_fields
        return link_fields(store, owner, ids)
    except Exception:
        return None


_BULK_READ_CHUNK = 1000


def _bulk_node_ok(node: dict, ntype: str, nid: str) -> bool:
    if ntype not in ("concept", "record") or not nid or nid.startswith(_qb.DOC_MIRROR_PREFIX):
        return False
    if ntype == "concept" and role_contract.is_role_id(nid):
        return False
    props = node.get("props")
    return not (isinstance(props, dict) and "subject_path" in props)


def _bulk_preload(bulk: BulkWrites, nodes: list[dict], owner: str) -> None:
    seen: dict[str, int] = {}
    for n in nodes:
        nid = (n.get("id") or "").strip()
        seen[nid] = seen.get(nid, 0) + 1
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for n in nodes:
        ntype, nid = (n.get("type") or "").strip(), (n.get("id") or "").strip()
        if seen[nid] > 1 or not _bulk_node_ok(n, ntype, nid):
            continue
        label, pk = _NODE_MAP[ntype]
        if revstamp.tracked_fields(label):
            groups.setdefault((label, pk), []).append((nid, _key(owner, nid)))
    for (label, pk), items in groups.items():
        cols = ", ".join(_current_columns(label, label in _OWNER_SCOPED_LABELS))
        for start in range(0, len(items), _BULK_READ_CHUNK):
            chunk = items[start:start + _BULK_READ_CHUNK]
            rows = bulk.store.run(f"UNWIND $ids AS k MATCH (n:{label} {{{pk}: k}}) RETURN n.{pk} AS _k, {cols}",
                                  {"ids": [key for _nid, key in chunk]})
            found = {pkns.strip(r.pop("_k")): r for r in rows}
            for nid, _ in chunk:
                bulk.known[(label, nid)] = found.get(nid, {})
                bulk.eligible.add(nid)


def _bulk_resolve(bulk: BulkWrites, edges: list, declared: set[str], owner: str) -> None:
    wanted: dict[tuple[str, str, str], dict[str, None]] = {}
    supersedes = any(isinstance(e, dict) and str(e.get("type") or "").strip() == _SUPERSEDES_EDGE for e in edges)
    for e in edges:
        if not isinstance(e, dict):
            continue
        for end in ("from", "to"):
            nid = str(e.get(end) or "").strip()
            prefix = nid.split(":", 1)[0] if ":" in nid else ""
            if not nid or nid in declared or pkns.has_sep(nid) or prefix == "domain" \
                    or (prefix and prefix not in _NODE_MAP):
                continue
            ntype = prefix or "concept"
            label, pk = _NODE_MAP[ntype]
            wanted.setdefault((label, pk, ntype), {})[nid] = None
    own = " WHERE n.owner_id = $owner" if bulk.osc else ""
    for (label, pk, ntype), ids in wanted.items():
        names = list(ids)
        spans = supersedes and ntype in ("record", "concept", "decision")
        extra = ", " + validity.expr("n", "from") + " AS _vf, " + validity.expr("n", "until") + " AS _vu" if spans else ""
        for start in range(0, len(names), _BULK_READ_CHUNK):
            chunk = names[start:start + _BULK_READ_CHUNK]
            rows = bulk.store.run(f"UNWIND $ids AS k MATCH (n:{label} {{{pk}: k}}){own} RETURN n.{pk} AS _k{extra}",
                                  {"ids": [_key(owner, nid) for nid in chunk],
                                   **({"owner": owner} if bulk.osc else {})})
            found = {pkns.strip(r["_k"]) for r in rows}
            if spans:
                for r in rows:
                    bulk.intervals[(label, _key(owner, pkns.strip(r["_k"])))] = (
                        str(r.get("_vf") or ""), str(r.get("_vu") or ""))
            for nid in chunk:
                bulk.resolved[nid] = ntype if nid in found else ""


def _bulk_held(bulk: BulkWrites, edges: list, types: dict[str, str], declared: set[str], owner: str, *,
               owner_explicit: bool, stamp_edges: bool, keep_origin: bool) -> None:
    def stored(nid: str) -> bool:
        return nid in bulk.stored or bool(bulk.resolved.get(nid))

    probes: list[tuple] = []
    for e in edges:
        if isinstance(e, dict) and stored(str(e.get("from") or "").strip()) and stored(str(e.get("to") or "").strip()):
            _merge_edge(bulk.store, e, types, [], owner=owner, owner_explicit=owner_explicit,
                        stamp_edges=stamp_edges, declared=declared, keep_origin=keep_origin, bulk=bulk,
                        probe=probes)
    if probes:
        bulk.prefetch(probes)


def _link_mentions(store, owner: str, ids: list[str], before: dict | None) -> None:
    if not ids:
        return
    try:
        from engines.mentions_link import link_fields, link_nodes
        after = link_fields(store, owner, ids)
        changed = [i for i in ids if before is None or after.get(i) != before.get(i)]
        if changed:
            link_nodes(store, owner=owner, ids=changed)
    except Exception as exc:
        import sys
        print(f"[fragment] mentions not linked ({len(ids)} nodes): {exc}", file=sys.stderr)


BATCH_MAX_ITEMS = 20_000


def _item_count(fragment) -> int:
    if not isinstance(fragment, dict):
        return 0
    return sum(len(v) for v in (fragment.get("nodes"), fragment.get("edges")) if isinstance(v, list))


def _without_template_marks(nodes: list) -> list:
    from .space_templates.provenance import TAG
    out = []
    for n in nodes:
        tags = n.get("tags") if isinstance(n, dict) else None
        if isinstance(tags, list) and any(isinstance(t, str) and t.startswith(TAG) for t in tags):
            n = {**n, "tags": [t for t in tags if not (isinstance(t, str) and t.startswith(TAG))]}
        out.append(n)
    return out


def merge_fragment(fragment: dict, *, store,
                   stamp_edges: bool = True,
                   max_domains: int | None = None,
                   read_back: bool = False,
                   authored: bool = False,
                   edge_ends: list | None = None,
                   keep_origin: bool = False,
                   token_import: bool = False,
                   template_provenance: bool = False,
                   trusted_sender: bool = False,
                   ratify_origin: str = "",
                   arrival: str = "",
                   type_restore: frozenset = frozenset(),
                   include_written: bool = False) -> dict:
    kwargs = dict(store=store, stamp_edges=stamp_edges, max_domains=max_domains,
                  read_back=read_back, authored=authored, edge_ends=edge_ends,
                  keep_origin=keep_origin, token_import=token_import,
                  template_provenance=template_provenance, trusted_sender=trusted_sender,
                  ratify_origin=ratify_origin, arrival=arrival or ("template" if template_provenance else "import" if token_import else ""),
                  type_restore=type_restore,
                  include_written=include_written)
    path = arrival or ("template" if template_provenance else "import" if token_import else "")
    from . import type_review
    type_review.stamp_arrivals(store, fragment, path)
    if _item_count(fragment) > BATCH_MAX_ITEMS:
        return _with_proposals(_merge_fragment_once(fragment, **kwargs))
    result, _first = write_batch.run_batched(
        store, lambda: _merge_fragment_once(fragment, **kwargs), what="fragment")
    return _with_proposals(result)


def _with_proposals(result: dict) -> dict:
    fold = result.pop("_fold", None)
    if fold is not None and result.get("executed") and fold.propose():
        result["proposed_types"] = list(fold.proposed)
    return result


def _merge_fragment_once(fragment: dict, *, store,
                         stamp_edges: bool = True,
                         max_domains: int | None = None,
                         read_back: bool = False,
                         authored: bool = False,
                         edge_ends: list | None = None,
                         keep_origin: bool = False,
                         token_import: bool = False,
                         template_provenance: bool = False,
                         trusted_sender: bool = False,
                         ratify_origin: str = "",
                         arrival: str = "",
                         type_restore: frozenset = frozenset(),
                         include_written: bool = False) -> dict:
    warnings: list[str] = []
    if edge_ends is not None:
        edge_ends.clear()
    if store is None:
        return _finalize({"merged": None, "executed": False}, warnings + ["no reachable store"])
    created = matched = e_created = e_skipped_dup = e_merged = skipped = 0
    e_unchanged: list = []
    nodes = list(fragment.get("nodes") or [])
    edges = list(fragment.get("edges") or [])
    review_claims = fragment.get("review_claims", False) if authored else False
    if type(review_claims) is not bool:
        return _finalize({"merged": None, "executed": False, "error": "review_claims must be a boolean"},
                         ["review_claims must be a boolean"])
    owner_explicit = bool((fragment.get("owner") or "").strip())
    owner = (fragment.get("owner") or "").strip() or DEFAULT_OWNER
    from .mutation_contract import prepare_fragment, MutationConflict
    try:
        fragment = prepare_fragment(store, fragment, owner)
        nodes = list(fragment.get("nodes") or [])
        edges = list(fragment.get("edges") or [])
    except MutationConflict as exc:
        return _finalize({"merged": None, **exc.result}, [exc.result["error"]])
    if not template_provenance:
        nodes = _without_template_marks(nodes)
    nodes = [write_required.with_entity_type(n) for n in nodes]
    if authored and not token_import:
        from . import dtcg_mirror
        refused = dtcg_mirror.refusal(store, nodes, owner, owner_explicit=owner_explicit)
        if refused:
            return _finalize({"merged": None, **refused}, [refused["error"]])
    if guard_active(store):
        from .topic_conversion import check_write
        check_write(store, owner, fragment)
    beliefs = []
    if authored:
        from .package_contract import validate_nodes
        denial = validate_nodes(nodes, store=store, owner=owner)
        if denial:
            return _finalize({"merged": None, "executed": False,
                              "error": "invalid_package", "note": denial},
                             ["invalid_package: " + denial])
        from .spec_contract import validate_nodes as validate_spec_nodes
        denial = validate_spec_nodes(nodes, store=store, owner=owner)
        if denial:
            return _finalize({"merged": None, "executed": False,
                              "error": "invalid_spec_record", "note": denial},
                             ["invalid_spec_record: " + denial])
        from . import belief_contract
        try:
            nodes, edges, beliefs = belief_contract.prepare(nodes, edges, store=store, owner=owner)
        except belief_contract.InvalidBelief as exc:
            return _finalize({"merged": None, "executed": False,
                              "error": "invalid_belief", "note": str(exc)},
                             ["invalid_belief: " + str(exc)])
    type_repairs: list = []
    repairs_truncated = 0
    if authored and not token_import:
        from . import type_contract
        typed_screen = type_contract.screen(store, nodes, edges, owner=owner,
                                            host_admin=fragment.get(role_contract.HOST_ADMIN_FLAG) is True,
                                            origin=ratify_origin)
        nodes, edges = typed_screen.nodes, typed_screen.edges
        skipped += typed_screen.refused
        from . import type_axioms, type_repair
        axiom_screen = type_axioms.check(store, nodes, edges, owner=owner,
                                         refuse=space_policy.type_checks(store, owner) == "refuse")
        nodes, edges = axiom_screen.nodes, axiom_screen.edges
        skipped += axiom_screen.refused
        type_repairs, repairs_truncated, type_warnings = type_repair.cap(
            typed_screen.repairs + axiom_screen.repairs,
            typed_screen.warnings + axiom_screen.warnings,
        )
        warnings.extend(type_warnings)
    if not authored or token_import:
        from . import type_contract, type_axioms, type_repair
        typed_screen = type_contract.guard_unauthored(nodes, edges, trusted_sender=trusted_sender,
                                                      store=store, owner=owner)
        nodes, edges = typed_screen.nodes, typed_screen.edges
        skipped += typed_screen.refused
        axiom_screen = type_axioms.check(store, nodes, edges, owner=owner, refuse=False)
        type_repairs, repairs_truncated, type_warnings = type_repair.cap(
            typed_screen.repairs + axiom_screen.repairs,
            typed_screen.warnings + axiom_screen.warnings,
        )
        warnings.extend(type_warnings)
    from . import type_activation
    revivals = type_activation.refusals(store, owner, nodes, type_restore)
    if revivals and authored and not token_import:
        return _finalize({"merged": None, "executed": False, "error": "retired_type_write_refused",
                          "note": " ".join(revivals.values())}, warnings + list(revivals.values()))
    if revivals:
        nodes = [n for n in nodes if not (isinstance(n, dict)
                                          and pkns.strip(str(n.get("id") or "").strip()) in revivals)]
        warnings.extend(revivals.values())
        skipped += len(revivals)
    vocab_before = type_activation.state(store, owner, nodes, edges)
    if max_domains is not None and owner_explicit:
        denial = _domain_gate(nodes, store=store, owner=owner, max_domains=max_domains)
        if denial:
            return _finalize({"merged": None, "executed": False, **denial}, warnings + [
                f"topic limit reached ({denial['current']}/{max_domains}) — "
                f"new topics rejected: {', '.join(denial['attempted'])}. "
                "Existing topics keep working."])
    required_filled: list = []
    required_gaps: list = []
    if authored:
        nodes, required_filled, required_gaps = write_required.prepare(
            store, nodes, owner=owner, day=_kind_default_day(authored=authored, owner=owner))
        if required_gaps and write_required.strict():
            refused = write_required.refusal(required_gaps)
            return _finalize(refused, warnings + [write_required.MESSAGE])
    fold = _OpenTypes(fragment)
    fold.seed_known(vocab_before)
    topics_before = write_hints.topics_before(store, owner) if authored else None
    mention_ids = sorted({(n.get("id") or "").strip() for n in nodes
                          if (n.get("type") or "").strip() in _SEMANTIC_TYPES} - {""})
    mention_before = _mention_fields(store, owner, mention_ids)
    types: dict[str, str] = {}
    declared = {(n.get("id") or "").strip() for n in nodes}
    id_conflicts: list[str] = []
    born_ids: list[str] = []
    activated: list[str] = []
    kept_nodes: list = []
    node_changes: list[dict] = []
    kept_edges: list = []
    default_day = _kind_default_day(authored=authored, owner=owner)
    need_person = authored and space_policy.read(store, owner)[space_policy.DECISIONS_NEED_PERSON_SOURCE]
    host_admin = fragment.get(role_contract.HOST_ADMIN_FLAG) is True
    ceilings = _policy_ceilings(store, nodes, edges, owner)
    bulk = BulkWrites(store, owner, owner_explicit=owner_explicit) if write_batch.current(store) is not None else None
    repeated = {i for i, k in Counter((n.get("id") or "").strip() for n in nodes).items() if k > 1}
    if bulk is not None:
        _bulk_preload(bulk, nodes, owner)
        _bulk_resolve(bulk, edges, declared, owner)
    for n in nodes:
        ntype = (n.get("type") or "").strip()
        batched = bulk is not None and (n.get("id") or "").strip() in bulk.eligible
        if bulk is not None and not batched:
            bulk.flush()
        refused = need_person and ntype == "decision" and space_policy.refusal(store, n, owner)
        if not refused and not host_admin:
            refused = role_contract.host_owner_refusal(n, owner)
        if refused:
            warnings.append(refused)
            skipped += 1
            continue
        if (n.get("id") or "").strip() == space_policy.POLICY_ID \
                or (n.get("id") or "").strip().startswith(space_profile.PROFILE_PREFIX):
            space_policy.forget(store, owner)
        r = _merge_node(store, n, owner, warnings, owner_explicit=owner_explicit,
                        theme_id=fold.theme_id, theme_explicit=bool(fold.theme_id),
                        conflicts=id_conflicts, default_day=default_day,
                        policy_budget=ceilings.get((n.get("id") or "").strip()),
                        bulk=bulk if batched else None, changes=node_changes)
        if r is not None:
            kept_nodes.append(n)
        created += (r == "created")
        matched += (r == "matched")
        skipped += (r is None)
        if r is not None:
            types[(n.get("id") or "").strip()] = ntype
            if _is_open(ntype):
                fold.fold("node", ntype)
        if r == "created":
            born_ids.append((n.get("id") or "").strip())
            if bulk is not None and ntype in _BULK_NODE_TYPES and (n.get("id") or "").strip() not in repeated:
                bulk.mark_fresh((n.get("id") or "").strip(), ntype)
        elif r == "matched" and bulk is not None and ntype in _BULK_NODE_TYPES \
                and (n.get("id") or "").strip() not in repeated:
            bulk.mark_stored((n.get("id") or "").strip(), ntype)
    edge_rollup: dict[str, list[str]] = {}
    _born_cache: list[str] = []

    def _born() -> str:
        if not _born_cache:
            _born_cache.append(revstamp.hlc_now(store))
        return _born_cache[0]

    typed_seen: dict = {}
    warned_keys: set[str] = set()
    if bulk is not None and (bulk.stored or bulk.resolved):
        _bulk_held(bulk, edges, types, declared, owner, owner_explicit=owner_explicit,
                   stamp_edges=stamp_edges, keep_origin=keep_origin)
    for e in edges:
        _warn_ignored_edge_keys(e, warned_keys, warnings, keep_origin=keep_origin)
        typed: list[str] = []
        r = _merge_edge(store, e, types, warnings, owner=owner,
                        owner_explicit=owner_explicit, stamp_edges=stamp_edges,
                        rollup=edge_rollup, declared=declared, born=_born, changed=edge_ends,
                        keep_origin=keep_origin, unchanged=e_unchanged,
                        typed_seen=typed_seen, typed=typed, bulk=bulk)
        e_created += (r == "created")
        e_skipped_dup += (r == "skipped_duplicate")
        e_merged += (r == "merged")
        if r == "unchanged":
            e_unchanged.append(e)
        skipped += (r is None)
        if r is not None:
            kept_edges.append(e)
        for etype in typed:
            fold.fold("edge", etype)
    if bulk is not None:
        bulk.flush()
    grown, activation_notes, _ids = type_activation.activate(
        store, kept_nodes, kept_edges, owner=owner, path=type_activation.path_of(arrival, ratify_origin),
        sent=declared, before=vocab_before,
        asked={str(n.get("id") or "").strip() for n in fragment.get("nodes") or [] if isinstance(n, dict)})
    warnings.extend(n for n in activation_notes
                    if (authored and not token_import) or n.startswith(type_activation.RETIRED_NOTE))
    for n in type_activation.extra_nodes(grown, kept_nodes):
        if _merge_node(store, n, owner, warnings, owner_explicit=owner_explicit, theme_id=fold.theme_id,
                       theme_explicit=bool(fold.theme_id), conflicts=id_conflicts, default_day=default_day) == "created":
            activated.append((n.get("id") or "").strip())
    _flush_edge_warnings(edge_rollup, warnings)
    if authored and edges:
        from . import belief_write
        skipped += belief_write.apply(beliefs, edges, store=store, owner=owner, warnings=warnings)
    rules = None
    if authored and not wiki_pairs_open(owner):
        from . import write_rules
        rules = write_rules.decision_rules(store, types, warnings, owner=owner,
                                           owner_explicit=owner_explicit, born=_born,
                                           changed=edge_ends)
    shape_on = authored and not token_import and not wiki_pairs_open(owner)
    shape_lint, shape_deciders = space_policy.shape(store, owner) if shape_on else ({}, ())
    shape_profiles = space_policy.profiles(store, owner) if shape_on else ()
    shape_hits: list = []
    suggested_edges = _warn_orphan_decisions(
        store, types, warnings, owner=owner, rules=rules,
        hits=shape_hits if shape_on and space_shape.enabled(shape_lint, "S3") else None)
    if rules is not None:
        write_rules.warn_unconnected(store, born_ids, types, warnings, rules, owner=owner)
    _link_mentions(store, owner, [i for i in mention_ids if i in types], mention_before)
    edges_out = {"created": e_created}
    if e_skipped_dup:
        edges_out["skipped_duplicate"] = e_skipped_dup
    if e_unchanged:
        edges_out["unchanged"] = len(e_unchanged)
    if e_merged:
        edges_out["merged"] = e_merged
    result = {"merged": {"nodes": {"created": created, "matched": matched}, "edges": edges_out},
              "executed": True, "owner": owner}
    if include_written:
        result["written_nodes"] = sorted({(n.get("id") or "").strip() for n in kept_nodes} - {""})
    if activated:
        result["activated"] = sorted(i for i in activated if i.startswith(type_activation.CREATED_PREFIX))
    if rules and rules.get("auto_rules"):
        result["auto_rules"] = rules["auto_rules"]
    if rules and rules.get("unconnected"):
        result["unconnected"] = rules["unconnected"]
    if suggested_edges:
        result["suggested_edges"] = suggested_edges
    if rules is not None and born_ids:
        tie = write_rules.tie_hint(store, born_ids, types, owner=owner)
        if tie:
            result["tie_hint"] = tie
    if authored:
        hints, hint_lines = write_hints.write_hints(store, nodes, edges, types, born_ids,
                                                    topics_before, owner=owner)
        result.update(hints)
        warnings.extend(hint_lines)
    if shape_on:
        try:
            warnings.extend(_shape_warnings(store, nodes, edges, types, born_ids, owner,
                                            shape_lint, shape_deciders, shape_hits, shape_profiles))
        except Exception as exc:
            print(f"[space_shape] shape checks not run: {exc}", file=sys.stderr)
    if any(role_contract.is_role_id(i) for i in types):
        fixes = [w for n in nodes if isinstance(n, dict) and str(n.get("id") or "").strip() in types
                 for w in role_contract.repairs(n)]
        if fixes:
            result["role_repairs"] = fixes
        result["next"] = "A role was written: " + role_contract.READBACK
    if fold.stored:
        result["_fold"] = fold
    if read_back and types:
        stored, truncated = _stored_nodes(store, types, owner, warnings)
        result["stored"] = stored
        result["changes"] = node_changes
        if truncated:
            result["stored_truncated"] = truncated
    if id_conflicts:
        result["id_conflicts"] = id_conflicts
    if authored and read_back and types:
        from . import authoring
        result["retrieval"] = authoring.node_retrieval()
        try:
            review = authoring.review(store, result.get("stored") or [], owner=owner,
                                      compare_claims=review_claims)
            if review:
                result.update(review)
        except Exception:
            result["advisory_review"] = {"state": "unavailable"}
        if result.get("stored_truncated") and result.get("advisory_review", {}).get("state") != "unavailable":
            result.setdefault("advisory_review", {})["state"] = "limited"
        if any(w.startswith("read-back") for w in warnings):
            result.setdefault("advisory_review", {})["state"] = "unavailable"
    write_required.advise(result, required_filled, required_gaps)
    if type_repairs:
        result["repairs"] = type_repairs
    if repairs_truncated:
        result["repairs_truncated"] = repairs_truncated
    return _finalize(result, warnings, skipped=skipped + sum(isinstance(w, _Dropped) for w in warnings))
