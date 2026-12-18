from __future__ import annotations

import difflib
import sys

from store import domain_hierarchy
from store import pkns
from store.querybase import DOC_MIRROR_PREFIX, domain_names

from . import node_schema, space_profile
from .merge_candidates import _merge_rejection_rows, _norm_title, pair_score

CHECK_MAX = 20

NEAREST_MAX = 3

DUPLICATE_MIN = 0.6

DUPLICATE_KINDS = ("concept", "decision")

TOPIC_KINDS = ("concept", "record", "decision", "episode")

CANDIDATE_MAX = 5000


def topics_before(store, owner: str) -> set[str] | None:
    try:
        names = domain_names(owner=owner, store=store)
    except Exception:
        return None
    if names is None:
        return None
    return {d for d in (domain_hierarchy.normalize(n) for n in names)
            if d and not space_profile.is_starter_topic(d)}


def nearest_topics(topic: str, existing) -> list[str]:
    segs = set(topic.split(domain_hierarchy.SEP))

    def rank(d: str):
        shared = len(segs & set(d.split(domain_hierarchy.SEP)))
        return (-shared, -difflib.SequenceMatcher(None, topic, d).ratio(), d)

    return sorted(existing, key=rank)[:NEAREST_MAX]


def topic_hints(nodes: list, types: dict[str, str], before: set[str] | None) -> list[dict]:
    if not before:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or "").strip()
        if types.get(nid) not in TOPIC_KINDS or not isinstance(n.get("domain"), str):
            continue
        topic = domain_hierarchy.normalize(n["domain"])
        if not topic or topic in before or topic in seen or space_profile.is_starter_topic(topic):
            continue
        seen.add(topic)
        out.append({"topic": topic, "nearest": nearest_topics(topic, before)})
    return out


def _topic_line(hint: dict) -> str:
    near = ", ".join(f"`{d}`" for d in hint["nearest"])
    return (f"new topic `{hint['topic']}` created; existing topics nearby: {near}. "
            "Reuse one if it is the same subject (vinc_domains lists them).")


def _superseded_pairs(edges: list) -> set[frozenset]:
    return {frozenset((str(e.get("from") or "").strip(), str(e.get("to") or "").strip()))
            for e in edges if isinstance(e, dict)
            and str(e.get("type") or "").strip().lower() == "supersedes"}


def _rejected_pairs(store, owner: str) -> set[frozenset]:
    return {frozenset((pkns.strip(str(r.get("a_id") or "")), pkns.strip(str(r.get("b_id") or ""))))
            for r in _merge_rejection_rows(store, owner)}


def _is_mirror(nid: str) -> bool:
    return nid.startswith(DOC_MIRROR_PREFIX)


def _probe_tokens(toks: frozenset) -> set[str]:
    keep = {t for t in toks if len(t) > 1 or not t.isascii()}
    return keep or set(toks)


_TABLES = {"concept": ("Concept", "concept_id"), "decision": ("Decision", "decision_id"),
           "entity": ("Entity", "entity_id")}

CROSS_LAYER = {"concept": "entity", "entity": "concept"}


def _layer(kind: str) -> str:
    if kind in CROSS_LAYER:
        return kind
    return "entity" if kind and kind not in node_schema.NODE_MAP else ""


def _typed(kind: str) -> bool:
    return _layer(kind) == "entity" and kind != "entity"


CROSS_MAX = 20

LAYER_BOUNDARY = "decision:outside-parties-are-entities-and-our-own-product-parts-are-concepts"


def _candidates(store, kind: str, tokens: set[str], *, owner: str) -> list[dict]:
    label, pk = _TABLES[kind]
    params: dict = {"owner": owner, "cap": CANDIDATE_MAX}
    ors = []
    for i, tok in enumerate(sorted(tokens)):
        params[f"t{i}"] = tok
        ors.append(f"lower(coalesce(n.title, '')) CONTAINS $t{i}")
    rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $owner AND ({' OR '.join(ors)}) "
                     f"RETURN n.{pk} AS id, n.title AS title LIMIT $cap", params) or []
    out = []
    for r in rows:
        title = str(r.get("title") or "")
        shape = _norm_title(title)
        if shape[1]:
            out.append({"id": pkns.strip(str(r.get("id") or "")), "title": title, "shape": shape})
    return out


def _best_match(nid: str, shape: tuple[str, frozenset], pool: list[dict], *, skip: set[str],
                pairs: set[frozenset]) -> dict | None:
    best = None
    for h in pool:
        cid = h["id"]
        if not cid or cid in skip or _is_mirror(cid) or frozenset((nid, cid)) in pairs:
            continue
        score, reason = pair_score(shape, h["shape"], min_score=DUPLICATE_MIN)
        if not reason:
            continue
        key = (-score, cid)
        if best is None or key < best[0]:
            best = (key, {"id": nid, "existing_id": cid, "title": h["title"]})
    return best[1] if best else None


def possible_duplicates(store, nodes: list, edges: list, born_ids: list[str],
                        types: dict[str, str], *, owner: str,
                        rejected=None) -> list[dict]:
    shapes = {str(n.get("id") or "").strip(): _norm_title(str(n.get("title") or ""))
              for n in nodes if isinstance(n, dict)}
    picked = [nid for nid in born_ids
              if (types.get(nid) in DUPLICATE_KINDS or _typed(types.get(nid, "")))
              and not _is_mirror(nid) and shapes.get(nid, ("", frozenset()))[1]][:CHECK_MAX]
    if not picked:
        return []
    pools: dict[str, list[dict]] = {}
    for kind in DUPLICATE_KINDS:
        mine = [n for n in picked if types[n] == kind]
        if mine:
            tokens = set().union(*(_probe_tokens(shapes[n][1]) for n in mine))
            pools[kind] = _candidates(store, kind, tokens, owner=owner)
    typed = [n for n in picked if _typed(types[n])]
    if typed:
        tokens = set().union(*(_probe_tokens(shapes[n][1]) for n in typed))
        exacts = {shapes[n][0] for n in typed}
        for h in _ranked_candidates(store, "entity", exacts, tokens, owner=owner,
                                    kinds={types[n] for n in typed}, cap=CROSS_MAX * len(typed)):
            pools.setdefault(h["type"], []).append(h)
    born = set(born_ids)
    pairs = _superseded_pairs(edges) | (rejected() if rejected else _rejected_pairs(store, owner))
    out: list[dict] = []
    earlier: set[str] = set()
    for nid in picked:
        skip = born - earlier if _typed(types[nid]) else born
        hit = _best_match(nid, shapes[nid], pools.get(types[nid], []), skip=skip, pairs=pairs)
        earlier.add(nid)
        if hit:
            out.append(hit)
    return out


_NON_TOKEN = "[^0-9a-z가-힣]"


def _ranked_candidates(store, kind: str, exacts: set[str], tokens: set[str], *,
                       owner: str, kinds: set[str] | None = None, cap: int = CROSS_MAX) -> list[dict]:
    label, pk = _TABLES[kind]
    params: dict = {"owner": owner, "cap": cap, "exacts": sorted(exacts)}
    typed = ""
    if kinds:
        params["kinds"] = sorted(kinds)
        typed = "n.type IN $kinds AND "
    norm = f"regexp_replace(lower(coalesce(n.title, '')), '{_NON_TOKEN}', '', 'g')"
    hits, ors = [], [f"{norm} IN $exacts"]
    for i, tok in enumerate(sorted(tokens)):
        params[f"t{i}"] = tok
        cond = f"lower(coalesce(n.title, '')) CONTAINS $t{i}"
        ors.append(cond)
        hits.append(f"(CASE WHEN {cond} THEN 1 ELSE 0 END)")
    rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $owner AND {typed}({' OR '.join(ors)}) "
                     f"WITH n, (CASE WHEN {norm} IN $exacts THEN 1 ELSE 0 END) AS exact, "
                     f"{' + '.join(hits) or '0'} AS hits "
                     f"RETURN n.{pk} AS id, n.title AS title{', n.type AS type' if kinds else ''} "
                     f"ORDER BY exact DESC, hits DESC, id LIMIT $cap", params) or []
    out = []
    for r in rows:
        title = str(r.get("title") or "")
        shape = _norm_title(title)
        if shape[1]:
            out.append({"id": pkns.strip(str(r.get("id") or "")), "title": title, "shape": shape,
                        "type": str(r.get("type") or "")})
    return out


def cross_layer_duplicates(store, nodes: list, edges: list, born_ids: list[str],
                           types: dict[str, str], *, owner: str,
                           rejected=None) -> list[dict]:
    shapes = {str(n.get("id") or "").strip(): _norm_title(str(n.get("title") or ""))
              for n in nodes if isinstance(n, dict)}
    picked = [nid for nid in born_ids
              if _layer(types.get(nid, "")) in CROSS_LAYER and not _is_mirror(nid)
              and shapes.get(nid, ("", frozenset()))[1]][:CHECK_MAX]
    if not picked:
        return []
    pools: dict[str, list[dict]] = {}
    for kind, other in CROSS_LAYER.items():
        mine = [n for n in picked if _layer(types[n]) == kind]
        if mine:
            exacts = {shapes[n][0] for n in mine}
            tokens = set().union(*(_probe_tokens(shapes[n][1]) for n in mine))
            pools[other] = _ranked_candidates(store, other, exacts, tokens, owner=owner)
    if not any(pools.values()):
        return []
    born = set(born_ids)
    pairs = _superseded_pairs(edges) | (rejected() if rejected else _rejected_pairs(store, owner))
    out: list[dict] = []
    for nid in picked:
        hit = _best_match(nid, shapes[nid], pools.get(CROSS_LAYER[_layer(types[nid])], []), skip=born,
                          pairs=pairs)
        if hit:
            out.append(hit)
    return out


def _cross_layer_line(hit: dict) -> str:
    return (f"`{hit['id']}` looks like `{hit['existing_id']}` in the other layer; an outside party "
            f"is an Entity and a part of our own product is a Concept (see `{LAYER_BOUNDARY}`). "
            "Keep one of them or tie the two.")


def _duplicate_line(hit: dict) -> str:
    return (f"`{hit['id']}` looks like the existing `{hit['existing_id']}`; reuse that id or merge "
            "with vinc_merge_nodes.")


def write_hints(store, nodes: list, edges: list, types: dict[str, str], born_ids: list[str],
                before: set[str] | None, *, owner: str) -> tuple[dict, list[str]]:
    out: dict = {}
    lines: list[str] = []
    try:
        topics = topic_hints(nodes, types, before)
        if topics:
            out["topic_hints"] = topics
            lines += [_topic_line(h) for h in topics]
    except Exception as exc:
        print(f"[write_hints] topic hint not computed: {exc}", file=sys.stderr)
    memo: dict = {}

    def rejected() -> set[frozenset]:
        if "r" not in memo:
            memo["r"] = _rejected_pairs(store, owner)
        return memo["r"]

    try:
        dups = possible_duplicates(store, nodes, edges, born_ids, types, owner=owner,
                                   rejected=rejected)
        if dups:
            out["possible_duplicates"] = dups
            lines += [_duplicate_line(h) for h in dups]
    except Exception as exc:
        print(f"[write_hints] duplicate hint not computed: {exc}", file=sys.stderr)
    try:
        cross = cross_layer_duplicates(store, nodes, edges, born_ids, types, owner=owner,
                                       rejected=rejected)
        if cross:
            out["cross_layer_duplicates"] = cross
            lines += [_cross_layer_line(h) for h in cross]
    except Exception as exc:
        print(f"[write_hints] cross-layer duplicate hint not computed: {exc}", file=sys.stderr)
    return out, lines
