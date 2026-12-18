from __future__ import annotations

from store import pkns

from . import fragment
from .belief_contract import ENDS, RELATIONS, belief_key, belief_subject, current, edge_key, load


def apply(added, edges, *, store, owner, warnings):
    skipped = 0
    rows = load(store, owner, attached=True)
    subjects = {belief_subject(r) for r in rows if any(e.get("from") == r["id"] for e in edges)}
    subjects.update(belief_subject(r) for r in added)
    for subject in subjects:
        chain = sorted([r for r in rows if belief_subject(r) == subject],
                       key=lambda r: (r["valid_from"], r.get("created") or "", r["id"]))
        for prior, following in zip(chain, chain[1:]):
            end = following["valid_from"]
            if not prior["valid_until"] or prior["valid_until"] > end:
                if fragment.merge_node(store, {"id": prior["id"], "type": "record", "valid_until": end},
                                       owner, warnings, owner_explicit=True) is None:
                    skipped += 1
                prior["valid_until"] = end
    latest = {belief_key(r): r for r in current(rows)}
    touched = {edge_key(e.get("from"), RELATIONS.get(e.get("type"), ""), e.get("to")) for e in edges}
    touched.update(belief_key(r) for r in added)
    touched.update(belief_key(r) for r in rows if belief_subject(r) in subjects)
    for key in touched & latest.keys():
        src, rel, dst = key
        belief = latest[key]
        sl, sp = ENDS[src.split(":", 1)[0]]
        dl, dp = ENDS[dst.split(":", 1)[0]]
        params = {"s": pkns.key(owner, src), "d": pkns.key(owner, dst),
                  "owner": owner, "p": belief["props"]["p"]}
        patterns = [f"(a:{sl})-[r:{rel}]->(b:{dl})"]
        if rel == "RELATED_TO":
            patterns.append(f"(b:{dl})-[r:{rel}]->(a:{sl})")
        changed = False
        for pattern in patterns:
            match = (f"MATCH {pattern} WHERE a.{sp} = $s AND b.{dp} = $d "
                     "AND a.owner_id = $owner AND b.owner_id = $owner ")
            found = store.run(match + "RETURN r.confidence AS confidence", params)
            if any(r["confidence"] != params["p"] for r in found):
                store.run(match + "SET r.confidence = $p", params)
                changed = True
        if changed:
            fragment.stamp_edge_endpoints(store, rel, ((sl, sp), (dl, dp)), params["s"], params["d"],
                                          owner, osc=True, warnings=warnings)
    return skipped
