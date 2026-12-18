# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns, write_batch

SEP = "/"

MAX_DEPTH = 8

RESERVED_TOPICS: tuple[str, ...] = ("agent", "vinc/agent")


def is_reserved(domain: str | None) -> bool:
    d = normalize(domain)
    return any(d == r or d.startswith(r + SEP) for r in RESERVED_TOPICS)

DOMAIN_LABELS: dict[str, str] = {
    "Concept": "concept_id",
    "Record": "record_id",
    "Episode": "episode_id",
    "Decision": "decision_id",
    "Entity": "entity_id",
}


def normalize(domain: str | None) -> str:
    if not domain:
        return ""
    parts = [p.strip() for p in str(domain).split(SEP)]
    return SEP.join(p for p in parts if p)


def parse_chain(domain: str | None) -> list[str]:
    norm = normalize(domain)
    if not norm:
        return []
    segs = norm.split(SEP)
    return [SEP.join(segs[: i + 1]) for i in range(len(segs))]


def ensure_chain(store, domain: str | None) -> list[str]:
    chain = parse_chain(domain)
    batch = write_batch.current(store)
    done = batch.domains if batch is not None else set()
    links = batch.domain_links if batch is not None else set()
    for name in chain:
        if name in done:
            continue
        store.run("MERGE (:Domain {name: $n})", {"n": name})
        done.add(name)
    for parent, child in zip(chain, chain[1:]):
        if (parent, child) in links:
            continue
        store.run("MATCH (p:Domain {name: $p}), (c:Domain {name: $c}) "
                  "MERGE (p)-[:PARENT_OF]->(c)", {"p": parent, "c": child})
        links.add((parent, child))
    return chain


def link_node(store, label: str, node_id: str, domain: str | None) -> str:
    pk = DOMAIN_LABELS.get(label)
    if not pk:
        return ""
    norm = normalize(domain)
    batch = write_batch.current(store)
    if batch is not None:
        if norm:
            ensure_chain(store, norm)
        batch.links_pending.append((label, pk, node_id, norm))
        return norm
    store.run(f"MATCH (n:{label} {{{pk}: $id}})-[r:IN_DOMAIN]->(:Domain) DELETE r",
              {"id": node_id})
    if not norm:
        return ""
    ensure_chain(store, norm)
    store.run(f"MATCH (n:{label} {{{pk}: $id}}), (d:Domain {{name: $d}}) "
              "MERGE (n)-[:IN_DOMAIN]->(d)", {"id": node_id, "d": norm})
    return norm


ID_PREFIX = "domain:"


def parse_id(node_id: str | None) -> str | None:
    if not node_id or not str(node_id).startswith(ID_PREFIX):
        return None
    return normalize(str(node_id)[len(ID_PREFIX):]) or None


def make_id(domain: str) -> str:
    return ID_PREFIX + normalize(domain)


def _union_all(parts: list[str]) -> str:
    return " UNION ALL ".join(parts)


def members_cypher() -> str:
    return _union_all([
        f"MATCH (:Domain {{name: $domain}})<-[:IN_DOMAIN]-(n:{lbl}) "
        f"WHERE n.owner_id = $owner "
        f"RETURN 'IN_DOMAIN' AS rel, n.{pk} AS id, n.title AS title, n.domain AS domain"
        for lbl, pk in DOMAIN_LABELS.items()])


def scoped_counts_cypher() -> str:
    return _union_all([
        f"MATCH (n:{label}) WHERE n.owner_id = $owner "
        "AND (n.domain = $domain OR n.domain STARTS WITH $prefix) "
        "RETURN n.domain AS domain, count(n) AS total"
        for label in DOMAIN_LABELS])


def child_domains_cypher(*, depth: int = MAX_DEPTH) -> str:
    return ("MATCH (:Domain {name: $domain})-[:PARENT_OF]->(c:Domain)"
            f"-[:PARENT_OF*0..{depth}]->(:Domain)<-[:IN_DOMAIN]-(n) "
            "WHERE n.owner_id = $owner RETURN DISTINCT c.name AS child")


def backfill(store, *, owner: str | None = None, rename: dict | None = None) -> dict:
    rename = rename or {}
    out: dict = {"scanned": 0, "linked": 0, "renamed": 0, "by_label": {}}
    for label, pk in DOMAIN_LABELS.items():
        where = "WHERE n.domain IS NOT NULL AND n.domain <> ''"
        params: dict = {}
        if owner:
            where += " AND n.owner_id = $owner"
            params["owner"] = owner
        groups = store.run(f"MATCH (n:{label}) {where} "
                           "RETURN n.domain AS domain, count(n) AS n", params) or []
        n_link = 0
        for g in groups:
            cur = g.get("domain") or ""
            cnt = int(g.get("n") or 0)
            out["scanned"] += cnt
            target = normalize(rename.get(cur, cur))
            if not target:
                continue
            scope = " AND n.owner_id = $owner" if owner else ""
            if target != cur:
                store.run(f"MATCH (n:{label}) WHERE n.domain = $old{scope} "
                          "SET n.domain = $new",
                          {**params, "old": cur, "new": target})
                out["renamed"] += cnt
            ensure_chain(store, target)
            store.run(f"MATCH (n:{label})-[r:IN_DOMAIN]->(:Domain) "
                      f"WHERE n.domain = $d{scope} DELETE r", {**params, "d": target})
            store.run(f"MATCH (n:{label}), (d:Domain {{name: $d}}) "
                      f"WHERE n.domain = $d{scope} MERGE (n)-[:IN_DOMAIN]->(d)",
                      {**params, "d": target})
            n_link += cnt
        if n_link:
            out["by_label"][label] = n_link
        out["linked"] += n_link
    edges = store.run("MATCH ()-[r:IN_DOMAIN]->() RETURN count(r) AS c") or []
    out["edges"] = int(edges[0]["c"]) if edges else 0
    out["domains"] = len(store.run("MATCH (d:Domain)<-[:IN_DOMAIN]-() "
                                   "RETURN DISTINCT d.name AS name") or [])
    return out


def drift(store, *, owner: str | None = None) -> list[dict]:
    out: list[dict] = []
    for label, pk in DOMAIN_LABELS.items():
        where = "WHERE n.owner_id = $owner" if owner else ""
        params: dict = {"owner": owner} if owner else {}
        cols = store.run(f"MATCH (n:{label}) {where} "
                         f"RETURN n.{pk} AS id, n.owner_id AS owner, n.domain AS domain",
                         params) or []
        edges = store.run(f"MATCH (n:{label})-[:IN_DOMAIN]->(d:Domain) {where} "
                          f"RETURN n.{pk} AS id, n.owner_id AS owner, d.name AS d",
                          params) or []
        have: dict[tuple, list[str]] = {}
        for e in edges:
            have.setdefault((e.get("owner"), e.get("id")), []).append(e.get("d") or "")
        for r in cols:
            want = normalize(r.get("domain"))
            got = sorted(have.get((r.get("owner"), r.get("id")), []))
            if got == ([want] if want else []):
                continue
            kind = "stray" if not want else ("missing" if not got else "stale")
            key = pkns.key(r.get("owner") or "", r.get("id"))
            out.append({"label": label, "key": key,
                        "column": r.get("domain") or "", "domain": want,
                        "edges": got, "kind": kind})
    return out


def relink(store, rows: list[dict]) -> int:
    n = 0
    for r in rows:
        link_node(store, r["label"], r["key"], r.get("domain"))
        n += 1
    return n


def subtree_scoped_cypher(label: str, *, depth: int = MAX_DEPTH) -> str:
    pk = DOMAIN_LABELS[label]
    return (f"MATCH (root:Domain {{name: $domain}})-[:PARENT_OF*0..{depth}]->(d:Domain)"
            f"<-[:IN_DOMAIN]-(n:{label}) WHERE n.owner_id = $owner "
            f"RETURN n.{pk} AS id, n.title AS title, d.name AS domain")
