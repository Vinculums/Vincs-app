from __future__ import annotations

from . import dtcg
from .graph_read import topic_nodes

PAGE = 1000
MAX_NODES = 20_000


def export_topic(topic: str, *, owner: str | None = None, store=None) -> dict:
    rows: list[dict] = []
    offset = 0
    base: dict = {}
    while True:
        page = topic_nodes(topic, kind="concept", exact=True, owner=owner, limit=PAGE,
                           offset=offset, props=True, store=store)
        if page.get("executed") is not True:
            return {"kind": "tokens_export", **page}
        base = {"topic": page.get("topic", topic)}
        rows.extend(row for row in page.get("rows", [])
                    if isinstance(row.get("props"), dict) and "dtcg" in row["props"])
        if not page.get("truncated"):
            break
        offset = page["next_offset"]
        if offset >= MAX_NODES:
            return {"kind": "tokens_export", "executed": False, **base, "error": "too_many_tokens",
                    "note": f"the topic holds more than {MAX_NODES} nodes; export reads at most that many"}
    try:
        built = dtcg.from_nodes(rows)
    except dtcg.DtcgError as exc:
        return {"kind": "tokens_export", **base, **exc.body()}
    warnings = [f"{item['path']} has no stored value for {item['file']}; left out of the file"
                for item in built["missing"]]
    warnings.extend(f"{path} is stored under this topic but no file lists it; left out" for path in built["stale"])
    return {"kind": "tokens_export", "executed": True, **base, "set": built["set"],
            "files": built["files"], "sources": built["sources"], "tokens": built["tokens"],
            "missing": built["missing"], "stale": built["stale"], "warnings": warnings}
