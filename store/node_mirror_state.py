import json

from store import pkns

EXTRA_CHARS = 300
EXTRA_CHARS_BY_KIND = {"episode": 600}
SPEC = {
    "concept": ("Concept", "concept_id", "one_liner"),
    "record": ("Record", "record_id", "props"),
    "decision": ("Decision", "decision_id", "props"),
    "episode": ("Episode", "episode_id", "summary"),
    "entity": ("Entity", "entity_id", "props"),
}

_BODY_KEYS = ("note", "summary", "one_liner", "description", "desc")
_NOT_BODY = frozenset({
    "subject_path", "measured_ref", "measured_at", "reviewed_at", "claim_kind", "run_dir",
    "source", "source_doc", "source_file", "policy_ref", "episode", "plan", "status",
    "authority", "decided_by", "url", "path", "commit", "pr", "issue",
    "valid_from", "valid_until"})
_MIN_BODY = 12


def props_body(props) -> str:
    if isinstance(props, str):
        try:
            props = json.loads(props) if props.strip() else {}
        except ValueError:
            return ""
    if not isinstance(props, dict):
        return ""
    for k in _BODY_KEYS:
        v = props.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    rest = sorted(((k, v.strip()) for k, v in props.items()
                   if isinstance(v, str) and k not in _NOT_BODY and len(v.strip()) > _MIN_BODY),
                  key=lambda kv: (-len(kv[1]), kv[0]))
    return rest[0][1] if rest else ""


def extra_text(kind: str, raw) -> str:
    if (SPEC.get(kind) or (None, None, None))[2] == "props":
        return props_body(raw)
    return str(raw or "")


def mirror_text(title: str, extra: str, kind: str = "") -> str:
    title = " ".join(str(title or "").split())
    extra = " ".join(str(extra or "").split())[:EXTRA_CHARS_BY_KIND.get(kind, EXTRA_CHARS)]
    return f"{title}. {extra}".strip(". ") if extra else title


def validate(run, hits: list[dict], *, owner: str | None) -> tuple[list[dict], dict]:
    state = {"freshness": "not_checked", "stale_candidates": 0, "missing_candidates": 0}
    if not owner:
        return hits, state
    sources = {}
    for kind, (label, pk, extra) in SPEC.items():
        ids = sorted({h["id"] for h in hits if h.get("kind") == kind and h.get("id")})
        if not ids:
            continue
        extra_col = f"n.{extra}" if extra else "''"
        rows = run(f"MATCH (n:{label}) WHERE n.{pk} IN $ids AND n.owner_id=$owner "
                   f"RETURN n.{pk} AS id, n.title AS title, {extra_col} AS extra",
                   {"ids": pkns.keys(owner, ids), "owner": owner}) or []
        for row in rows:
            sources[(kind, pkns.strip(row.get("id") or ""))] = row
    kept = []
    for hit in hits:
        source = sources.get((hit.get("kind"), hit.get("id")))
        if source is None:
            state["missing_candidates"] += 1
        elif hit.get("text") != mirror_text(source.get("title"),
                                                extra_text(hit.get("kind"), source.get("extra")),
                                                hit.get("kind") or ""):
            state["stale_candidates"] += 1
        else:
            kept.append({**hit, "title": source.get("title") or ""})
    state["freshness"] = "checked_candidates"
    state["check"] = "source_text"
    return kept, state
