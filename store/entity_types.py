from __future__ import annotations


def members(types, type_) -> list[str]:
    out: list[str] = []
    for t in [type_] + list(types or []):
        t = str(t or "").strip()
        if t and t not in out:
            out.append(t)
    return out


def backfill(store) -> int:
    rows = store.run("MATCH (e:Entity) WHERE e.types IS NULL AND coalesce(e.type, '') <> '' "
                     "SET e.types = [e.type] RETURN count(e) AS c")
    store.run("MATCH (e:Entity) WHERE e.types IS NULL SET e.types = $empty", {"empty": []})
    return int(rows[0]["c"]) if rows else 0
