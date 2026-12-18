from __future__ import annotations

import re

CLAIM, DRIFT, VERIFY = "vinc.specclaim.v1", "vinc.specdrift.v1", "vinc.specverify.v1"
PREFIX = {CLAIM: "record:specclaim-", DRIFT: "record:specdrift-", VERIFY: "record:specverify-"}
REVIEW = ("candidate", "verified", "approved", "rejected")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REPO_PATH = re.compile(r"^[A-Za-z0-9_.-]+:[^\s]+$")


class InvalidSpecRecord(ValueError):
    pass


def _text(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _need(props: dict, keys, schema: str) -> None:
    missing = [k for k in keys if not _text(props.get(k))]
    if missing:
        raise InvalidSpecRecord(f"{schema} requires {', '.join(missing)}")


def _day(props: dict, key: str, schema: str) -> None:
    if not _DAY.match(str(props.get(key) or "")):
        raise InvalidSpecRecord(f"{schema} {key} must be YYYY-MM-DD")


def _review(props: dict, schema: str, allowed=REVIEW) -> str:
    review = props.get("review")
    if review not in allowed:
        raise InvalidSpecRecord(f"{schema} review must be one of {', '.join(allowed)}")
    if review == "approved":
        _need(props, ("approved_by",), schema)
        _day(props, "approved_at", schema)
    return review


def validate(node: dict, *, existing: bool = False) -> str | None:
    nid = str(node.get("id") or "").strip()
    if "props" not in node and existing:
        return None
    props = node.get("props")
    schema = props.get("spec_schema") if isinstance(props, dict) else None
    if schema is None:
        if any(nid.startswith(p) for p in PREFIX.values()):
            raise InvalidSpecRecord(f"{nid} uses a reserved spec id prefix without props.spec_schema")
        return None
    if schema not in PREFIX:
        raise InvalidSpecRecord(f"unknown spec_schema {schema!r}; expected one of {', '.join(PREFIX)}")
    if node.get("type") != "record" or not nid.startswith(PREFIX[schema]):
        raise InvalidSpecRecord(f"{schema} requires a record carrier and a {PREFIX[schema]} id")
    if schema == CLAIM:
        _need(props, ("feature", "doc_id", "text", "subject_path", "measured_ref"), schema)
        if not str(props["feature"]).startswith(("concept:", "decision:")):
            raise InvalidSpecRecord(f"{schema} feature must be a concept: or decision: id")
        _day(props, "measured_at", schema)
        _review(props, schema)
    elif schema == DRIFT:
        _need(props, ("claim", "evidence", "observed", "generated_by"), schema)
        if props["generated_by"] not in ("rule", "model"):
            raise InvalidSpecRecord(f"{schema} generated_by must be rule or model")
        review = _review(props, schema, ("candidate", "approved", "rejected"))
        if review == "candidate" and props["generated_by"] == "model" and "p" in props:
            p = props["p"]
            if type(p) not in (int, float) or not 0 <= p <= 1:
                raise InvalidSpecRecord(f"{schema} p must be a number in [0, 1]")
    else:
        _need(props, ("claim", "check", "run_ref", "measured_ref", "result"), schema)
        if props["result"] not in ("pass", "fail"):
            raise InvalidSpecRecord(f"{schema} result must be pass or fail")
        _day(props, "measured_at", schema)
    if schema in (CLAIM, VERIFY) and _text(props.get("subject_path")) \
            and not _REPO_PATH.match(props["subject_path"].strip()):
        raise InvalidSpecRecord(f"{schema} subject_path must be repo:path")
    return schema


def _existing_records(store, ids: list[str], owner: str | None) -> set[str]:
    if store is None or not ids:
        return set()
    from store import pkns
    scope = " AND r.owner_id = $owner" if owner else ""
    rows = store.run(f"MATCH (r:Record) WHERE r.record_id IN $ids{scope} "
                     "RETURN r.record_id AS id",
                     {"ids": pkns.keys(owner, ids), "owner": owner or ""}) or []
    return {pkns.strip(r.get("id") or "") for r in rows}


def validate_nodes(nodes: list[dict], *, store=None, owner: str | None = None) -> str | None:
    bare = [str(n.get("id") or "").strip() for n in nodes
            if "props" not in n and n.get("type") == "record"
            and any(str(n.get("id") or "").strip().startswith(p) for p in PREFIX.values())]
    existing = _existing_records(store, bare, owner)
    for node in nodes:
        try:
            validate(node, existing=str(node.get("id") or "").strip() in existing
                     and node.get("type") == "record")
        except InvalidSpecRecord as exc:
            return f"{node.get('id') or '?'}: {exc}"
    return None
