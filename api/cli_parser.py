# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import math
from importlib.metadata import PackageNotFoundError, version as _dist_version
from pathlib import Path

from vinc_mcp import __version__

from store import run_state as _run_state


_OWNER_HELP = ("local owner_id (default tenant:local; linked accounts use user:<uuid>). "
               "Use domains to inspect topics in this store")


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise _UsageError(message)


EXIT_CODES = """exit codes:
  0  success
  1  the tool answered with an error, or found nothing
  2  the command was used wrongly, or a delete was not confirmed
  4  account target: the key is missing or refused
  5  account target: the API could not be reached or failed, and no write applied:
     the command was a read, or the API says the write was not applied
  6  account target: the daily limit is used up; wait for Retry-After
  7  account target: a write got no answer in time, an unreadable answer or a
     server error (HTTP 5xx), and may have applied; run the printed
     `vinc operation status <operation id>` before retrying"""


def seconds(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number of seconds: {value!r}") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(f"not a positive number of seconds: {value!r}")
    return number


def _add_output_options(parser: argparse.ArgumentParser, *, root: bool = False) -> None:
    default = None if root else argparse.SUPPRESS
    parser.add_argument("--target", choices=("local", "account"), default=default,
                        help="graph target (local or account)")
    parser.add_argument("--space", default=default,
                        help="account graph space (personal or team id)")
    if not parser.prog.endswith(" export"):
        parser.add_argument("--format", choices=("human", "json", "ndjson"),
                            dest="console_format", default=default,
                            help="console result format")
    parser.add_argument("--json", action="store_const", const="json",
                        dest="console_format", default=default,
                        help="alias for --format json")
    parser.add_argument("--timeout", type=seconds, metavar="SECONDS", default=default,
                        help="account target: seconds to wait for the API "
                             "(default VINC_API_TIMEOUT, else 30)")
    parser.add_argument("--debug", action="store_true", default=False if root else argparse.SUPPRESS,
                        help='trace sanitized request routes and unexpected errors on stderr')
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in {id(c): c for c in action.choices.values()}.values():
                _add_output_options(child)


def _add_time_options(parser) -> None:
    parser.add_argument("--mode", choices=["general", "current", "historical"], default=None)
    parser.add_argument("--historical", action="store_true", default=None,
                        help="include expired evidence (legacy option)")
    parser.add_argument("--as-of", default=None, help="ISO date or period overlap")
    parser.add_argument("--known-at", default=None,
                        help="initial creation cutoff; does not restore past revisions")


def _add_operation_id(parser) -> None:
    parser.add_argument("--operation-id", default=None, help="UUID for identical retry and result lookup")


def _add_mutation_options(parser) -> None:
    parser.add_argument("--dry-run", action="store_true", default=None,
                        help="read a complete bounded preview without applying")
    parser.add_argument("--preview-digest", default=None, help="apply only the state in a complete preview")
    _add_operation_id(parser)


def add_recall(sub) -> None:
    r = sub.add_parser("recall", help='read recent episodes in the graph')
    r.add_argument("--query", default="")
    r.add_argument("--owner", default=None, help=_OWNER_HELP)
    r.add_argument("--domain", default=None, help='learning domain (free/user-defined: physics, math, art, ...)')
    r.add_argument("--tenant", default=None, help="tenant_id scope (governance boundary)")
    r.add_argument("--workspace", default=None)
    r.add_argument("--rank", choices=["recency", "preference"], default="recency",
                   help="recency (default) or owner preference-aligned ranking")
    r.add_argument("--tags", default=None, help="comma-separated tags to boost (rank=preference)")
    r.add_argument("--limit", type=int, default=10)


def add_domains(sub) -> None:
    dm = sub.add_parser("domains", help='list topics present in the graph')
    dm.add_argument("--owner", default=None, help='local owner scope (omit for all local owners)')
    dm.add_argument("--detail", choices=("summary", "full"), default=None,
                    help="full adds the per-kind counts; summary (default) is domain and total")


def add_topic(sub) -> None:
    tp = sub.add_parser("topic", help="inspect one topic")
    tps = tp.add_subparsers(dest="topiccmd", required=True)
    tpl = tps.add_parser("ls", help="list nodes under a topic path")
    tpl.add_argument("path", nargs="?", default=None,
                     help="topic path (for example vinc/design); omit it with --unfiled")
    tpl.add_argument("--unfiled", action="store_true", default=False,
                     help="list the nodes that have no topic (the '(none)' row of vinc domains)")
    tpl.add_argument("--kind", choices=("concept", "episode", "record", "decision", "entity"),
                     default=None, help="filter to one node kind")
    tpl.add_argument("--exact", action="store_true", default=False,
                     help="match only nodes on this exact topic (exclude subtopics)")
    tpl.add_argument("--limit", type=int, default=None,
                     help="page size, 1 to 1000 (default 100); follow next_offset")
    tpl.add_argument("--offset", type=int, default=None,
                     help="offset from next_offset (default 0)")
    tpl.add_argument("--props", action="store_true", default=False,
                     help="also read each node's props, one_liner and validity dates for the page")
    tpl.add_argument("--owner", default=None, help=_OWNER_HELP)
    tpe = tps.add_parser("export", help="rebuild a topic's design token files, or check a folder against them")
    tpe.add_argument("--dtcg", action="store_true", required=True,
                     help="DTCG token files: Format 2025.10 values and Resolver 2025.10 sets and modifiers")
    tpe.add_argument("--topic", required=True, help="topic path that holds the token set")
    tpe.add_argument("--out", default=None, metavar="DIR", help="write the files into this folder")
    tpe.add_argument("--check", default=None, metavar="DIR",
                     help="compare this folder with the graph; exit 1 and name each token or file that differs")
    tpe.add_argument("--owner", default=None, help=_OWNER_HELP)
    tpi = tps.add_parser("import", help="write design token files into a topic as one token set")
    tpi.add_argument("--dtcg", required=True, metavar="RESOLVER",
                     help="the DTCG resolver file; the token files it references are read from beside it")
    tpi.add_argument("--topic", required=True, help="topic path that holds the token set")
    tpi.add_argument("--prefix", default=None, help="id prefix of the set and its tokens (default from the topic)")
    tpi.add_argument("--update", action="store_true", default=False,
                     help="refresh an existing set from the files instead of creating it")
    tpi.add_argument("--retire-missing", action="store_true", default=False,
                     help="with --update: end the validity today of stored tokens the files no longer have")
    tpi.add_argument("--dry-run", action="store_true", default=False,
                     help="report what would be created, changed and pruned without writing")
    tpi.add_argument("--yes", action="store_true",
                     help="confirm retiring missing tokens")
    tpi.add_argument("--owner", default=None, help=_OWNER_HELP)
    _add_operation_id(tpi)


def add_domain_backfill(sub) -> None:
    dh_ = sub.add_parser("domain-backfill",
                         help="move topics under a parent and re-derive the hierarchy "
                              "(--rename design=vinc/design). Store must not be locked "
                              "by a running sidecar or app.")
    dh_.add_argument("--owner", default=None, help="owner_id scope (omit for every owner)")
    dh_.add_argument("--rename", default=None, metavar="OLD=NEW",
                     action="append",
                     help="also move a topic, column and edges together "
                          "(e.g. --rename design=vinc/design). Repeatable.")
    dh_.add_argument("--dry-run", action="store_true",
                     help="report what would change without writing")


def add_schema(sub) -> None:
    sc = sub.add_parser("schema", help="compare the schema file with this store, or rewrite the file")
    sc.add_argument("schemacmd", choices=("check", "write"))


def add_learner(sub) -> None:
    lm = sub.add_parser("learner", help='read local activity patterns')
    lm.add_argument("--owner", required=True, help=_OWNER_HELP)


def add_graph(sub) -> None:
    gr = sub.add_parser("graph", help='read the local graph of concepts and relations')
    gr.add_argument("--owner", required=True, help=_OWNER_HELP)
    gr.add_argument("--domain", default=None, help="narrow to one open/user-defined domain")


def add_pin(sub) -> None:
    pn = sub.add_parser("pin", help="pin/unpin an Episode (preference signal)")
    pn.add_argument("--episode", required=True)
    pn.add_argument("--owner", default=None, help='local owner scope (required for namespaced stores)')
    pn.add_argument("--off", action="store_true", help="unpin instead of pin")


def add_tag(sub) -> None:
    tg = sub.add_parser("tag", help="add owner tags to an Episode (preference signal)")
    tg.add_argument("--episode", required=True)
    tg.add_argument("--owner", default=None, help='local owner scope (required for namespaced stores)')
    tg.add_argument("--tags", required=True, help="comma-separated tags")


def add_touch(sub) -> None:
    tc = sub.add_parser("touch", help="record a recall hit (access-frequency signal)")
    tc.add_argument("--episode", required=True)
    tc.add_argument("--owner", default=None, help='local owner scope (required for namespaced stores)')
    tc.add_argument("--now", default=None, help="ISO-8601 timestamp for last_access (optional)")


def add_activate(sub) -> None:
    av = sub.add_parser("activate", help="export owned memory as a portable context pack (+ MCP manifest)")
    av.add_argument("--query", default="")
    av.add_argument("--owner", required=True, help="owner_id to export ('my memory')")
    av.add_argument("--domain", default=None, help='learning domain (free/user-defined): omit to export all domains')
    av.add_argument("--tenant", default=None)
    av.add_argument("--workspace", default=None)
    av.add_argument("--rank", choices=["recency", "preference"], default="preference")
    av.add_argument("--tags", default=None, help="comma-separated tags to boost (rank=preference)")
    av.add_argument("--limit", type=int, default=20)
    av.add_argument("--now", default=None, help="ISO-8601 generated_at stamp (optional)")
    av.add_argument("--no-model", action="store_true", help="exclude the learning method (LearnerPattern) from the pack")
    av.add_argument("--out", default=None, help="dir to write pack.md/pack.json/mcp.json (else emit inline)")


def add_search(sub) -> None:
    s = sub.add_parser("search", help="hybrid vector+BM25 search")
    s.add_argument("--query", required=True)
    s.add_argument("--top-k", type=int, default=5)
    s.add_argument("--cursor", default=None, help="continue from a previous page's next_cursor")
    s.add_argument("--detail", choices=["summary", "full"], default="summary",
                   help="summary = snippet rows (default); full = whole chunk text")
    _add_time_options(s)
    add_type_read(s)


def add_brief(sub) -> None:
    b = sub.add_parser("brief", help="one question in, joined answer material out")
    b.add_argument("--query", required=True)
    b.add_argument("--owner", default=None)
    b.add_argument("--max-excerpts", type=int, default=3)
    _add_time_options(b)
    add_type_read(b)


def add_decide(sub) -> None:
    d = sub.add_parser("decide", help="decision-support graph traversal")
    d.add_argument("--topic", required=True)
    d.add_argument("--depth", type=int, default=2)


def add_decide_paths(sub) -> None:
    dp = sub.add_parser("decide-paths", help="list the Decisions and Records that govern repo:path entries")
    dp.add_argument("paths", nargs="*", default=None, metavar="REPO:PATH",
                    help="touched files or folders as repo:path")
    dp.add_argument("--id", action="append", default=None, dest="path_ids", metavar="REPO:PATH",
                    help="one more repo:path; repeat for more")
    dp.add_argument("--member-limit", type=int, default=None, dest="member_limit",
                    help="most items listed per path (default 50)")
    dp.add_argument("--owner", default=None)


def add_plan(sub) -> None:
    p = sub.add_parser("plan", help="print a query plan without executing")
    p.add_argument("plankind", choices=["recall", "search", "decide"])
    p.add_argument("--query", default="")
    p.add_argument("--topic", default="")


def add_share(sub) -> None:
    sh = sub.add_parser("share", help='build a share pack: hand your data to someone else')
    sh.add_argument("--owner", required=True, help="origin owner scope (whose data to pack)")
    sh.add_argument("--domain", default=None, help="scope: one dataset partition")
    sh.add_argument("--tags", default=None, help="scope: comma-separated tag filter (any-overlap)")
    sh.add_argument("--seed", default=None, help="scope: pack only the seed's neighborhood (View L2)")
    sh.add_argument("--depth", type=int, default=2, help='seed neighborhood depth 1-4 (default 2)')
    sh.add_argument("--no-records", action="store_true", help="concepts/edges only (skip Episode records)")
    sh.add_argument("--out", required=True, help="pack file to write (JSON)")


def add_import(sub) -> None:
    im = sub.add_parser("import", help="import a share pack under YOUR owner scope (adds only new items; "
                                       "--replace also overwrites existing ones), "
                                       "a Markdown folder with `import markdown <folder>`, or a foreign "
                                       "graph folder with `import graph <folder>`")
    im.add_argument("--pack", default=None, help="pack file (JSON) to import")
    im.add_argument("--owner", default=None, help="recipient owner scope to stamp")
    im.add_argument("--replace", action="store_true",
                    help="also overwrite existing nodes and edges with the pack's values")
    im.add_argument("--bulk", action="store_true", default=False,
                    help="local offline bulk CSV COPY FROM import (bypasses per-row Cypher merge for new PKs)")
    im.add_argument("--strict-empty", action="store_true", default=False,
                    help="with --bulk, refuse to import if the target owner space already contains nodes")
    im.add_argument("--relink", action="store_true", default=False,
                    help="with --bulk, rebuild Chunk MENTIONS links via bulk CSV COPY FROM after import")
    im.add_argument("--relink-entities", action="store_true", default=False,
                    help="with --bulk --relink, also build Chunk -> Entity MENTIONS links")
    im.add_argument("--mirror", action="store_true", default=False,
                    help="with --bulk, build NodeVec dense (+ optional ColBERT) mirror via single-pass CSV COPY FROM")
    im.add_argument("--no-colbert", action="store_true", default=False,
                    help="with --bulk --mirror, skip ColBERT token-code encoding")
    im.add_argument("--mirror-batch", type=int, default=32,
                    help="with --bulk --mirror, length-sorted encoding batch size (default 32)")
    im.add_argument("--mirror-threads", type=int, default=4,
                    help="with --bulk --mirror, local thread pool workers for fork-free ONNX encoding (default 4)")
    im.add_argument("--mirror-model", default=None,
                    help="with --bulk --mirror, embedding model name (default: VINC_EMBED_MODEL)")
    im.add_argument("--mirror-onnx", default=None,
                    help="with --bulk --mirror, local ONNX encoder file path")
    im.add_argument("--data", default=None,
                    help="database file path for local --bulk import (default: MEMORY_DATA_DIR or ~/.vinc/db)")
    isub = im.add_subparsers(dest="importcmd", metavar="{markdown,graph}")
    md = isub.add_parser("markdown", help="bring a folder of Markdown notes with [[links]], front matter "
                                          "and #tags in: one document per note, its wikilinks as edges")
    md.add_argument("folder", help="folder of Markdown notes")
    md.add_argument("--dry-run", action="store_true", default=False,
                    help="write nothing and print the counts")
    gr = isub.add_parser("graph", help="bring a folder of nodes and relations (CSV, JSON node-link or "
                                       "database CSV exports) in through a JSON mapping file")
    gr.add_argument("folder", help="folder containing the source files")
    gr.add_argument("--mapping", default=None, help="JSON mapping file path")
    gr.add_argument("--draft-mapping", action="store_true", default=False,
                    help="write a deterministic mapping skeleton without writing to the store; "
                         "a source type with no mapping becomes an Entity of that type "
                         "(code modules become Concepts)")
    gr.add_argument("--dry-run", action="store_true", default=False,
                    help="write nothing and report counts, refusals, dropped fields, quota fit and "
                         "the Entity types the import would create")


def add_serve(sub) -> None:
    sv = sub.add_parser("serve", help='run the loopback sidecar HTTP server')
    sv.add_argument("--host", default="127.0.0.1", help='bind host (loopback only)')
    sv.add_argument("--port", type=int, default=0, help="bind port (0 = ephemeral)")
    sv.add_argument("--parent-pid", type=int, default=None,
                    help='watch this PID; clean-shutdown when it exits')
    sv.add_argument("--token", default=None, help="session token (default: generate)")
    sv.add_argument("--profile", default=None, help='profile.yml path to include in backups')
    sv.add_argument("--data", default=None,
                    help='database file path (default: MEMORY_DATA_DIR or ~/.vinc/db); not a directory')
    sv.add_argument("--packs", default=None, help='exported packs directory to include in backups')


def add_store_probe(sub) -> None:
    sp = sub.add_parser("store-probe",
                        help='maintenance: open and close a store to check startup')
    sp.add_argument("--data", required=True, help='database file path')


def add_migrate_dim(sub) -> None:
    md = sub.add_parser("migrate-dim",
                        help='maintenance: rebuild vector columns when model dimensions differ')
    md.add_argument("--data", default=None, help='database file path (same default as serve)')


def add_migrate_lex(sub) -> None:
    ml = sub.add_parser("migrate-lex",
                        help='maintenance: migrate the text index on an offline store copy')
    ml.add_argument("--data", required=True, help='database file path of an offline copy')
    ml.add_argument("--batch", type=int, default=200, help='text index backfill batch size')


def add_migrate_body_mentions(sub) -> None:
    mb = sub.add_parser("migrate-body-mentions",
                        help='maintenance: add body span columns to mentions (opt-in schema change)')
    mb.add_argument("--data", required=True, help='database file path')
    mb.add_argument("--approve", action="store_true",
                    help='confirm the schema change; without it nothing is written')


def add_migrate_starter_roles(sub) -> None:
    ms = sub.add_parser("migrate-starter-roles",
                        help='maintenance: move unedited legacy starter roles to the current role contract')
    ms.add_argument("--data", required=True, help='database file path')
    ms.add_argument("--owner", default=None, help='only this account (owner id); default every account')
    ms.add_argument("--apply", action="store_true",
                    help='write the upgrade; without it the command only reports what it would change')
    ms.add_argument("--pack", action="store_true",
                    help='report or apply the current Default Agents pack offer instead: unedited keys move to '
                         'the pack, edited keys and nodes the person added are never touched')
    ms.add_argument("--ids", default=None,
                    help='with --pack: only these node ids, comma separated; an edited node then takes its '
                         'unedited keys only')
    ms.add_argument("--include-new", action="store_true",
                    help='with --pack --apply: also add the pack nodes the space does not hold')


def add_migrate_identifiers(sub) -> None:
    mi = sub.add_parser("migrate-identifiers",
                        help='maintenance: backfill the write-time identifier index')
    mi.add_argument("--data", required=True, help='database file path')
    mi.add_argument("--owner", default=None, help='only this account (owner id); default every account')
    mi.add_argument("--dry-run", action="store_true",
                    help='report what would be indexed without writing')
    mi.add_argument("--apply", action="store_true",
                    help='write the identifier index rows; without it the command only reports counts')


def add_store_rebuild(sub) -> None:
    sr = sub.add_parser("store-rebuild",
                        help='maintenance: rebuild a read-only source into an empty destination')
    sr.add_argument("--out", required=True, help='empty destination data directory')
    sr.add_argument("--model", required=True, help='embedding model identifier for the rebuilt store')


def add_backup(sub) -> None:
    bk = sub.add_parser("backup", help='consistent snapshot + packs/profile archive')
    bk.add_argument("--out", required=True, help="archive output dir")
    bk.add_argument("--data", default=None,
                    help="data home to back up (default: MEMORY_DATA_DIR or ~/.vinc/db)")
    bk.add_argument("--packs", default=None, help="exported packs dir to include")
    bk.add_argument("--profile", default=None, help="domain profile.yml to include")


def add_doc(sub) -> None:
    dc = sub.add_parser("doc", help='document SSoT: put/get/rm/ls raw text as chunks')
    dsub = dc.add_subparsers(dest="doccmd", required=True)
    dp = dsub.add_parser("put", help="ingest/update a document from raw text (stdin or --file)")
    dp.add_argument("--owner", default=None,
                    help="local owner_id (account target uses the API key)")
    dp.add_argument("--id", default=None, help='doc_id (omit on create: returned; pass to edit)')
    dp.add_argument("--title", default=None,
                    help="document title (omit to preserve an existing title; pass --title '' to clear)")
    dp.add_argument("--origin", default=None,
                    help="source label for display; not an identity key "
                         "(omit to preserve; pass --origin '' to clear)")
    dp.add_argument("--topic", default=None, help="authored topic path; omit to preserve")
    dp.add_argument("--content-time", default=None, help="when the described event or measurement happened YYYY[-MM[-DD]]; omit to preserve")
    dp.add_argument("--valid-from", default=None, help="effective start YYYY[-MM[-DD]]; omit to preserve")
    dp.add_argument("--valid-until", default=None, help="effective end (half-open); empty string clears")
    dp.add_argument("--superseded-by", default=None, help="successor document id; omit to preserve")
    dp.add_argument("--expected-content-hash", default=None, help="require the document hash read before editing")
    dp.add_argument("--create-only", action="store_true", default=None, help="refuse an existing document id")
    dp.add_argument("--operation-id", default=None, help="UUID for result lookup and identical retry")
    dp.add_argument("--file", default=None,
                    help="read .md/.txt/.rst/.pdf; on create (no --id, or --create-only) "
                         "title and origin default to the filename, on edit they are kept")
    dp.add_argument("--data", default=None, help="data home (default: MEMORY_DATA_DIR or ~/.vinc/db)")
    dg = dsub.add_parser("get", help="reconstruct a document from its chunks (+hash verify)")
    dg.add_argument("--id", required=True)
    dg.add_argument("--owner", default=None, help='local owner scope')
    dg.add_argument("--data", default=None)
    dr = dsub.add_parser("rm", help="delete a document (chunks + identity)")
    dr.add_argument("--id", required=True)
    dr.add_argument("--owner", default=None, help='local owner scope')
    dr.add_argument("--data", default=None)
    dr.add_argument("--yes", action="store_true", help="confirm deletion")
    _add_mutation_options(dr)
    dl = dsub.add_parser("ls", help="list documents")
    dl.add_argument("--owner", default=None)
    dl.add_argument("--data", default=None)
    dx = dsub.add_parser("extract", help="extract nodes from a canonical document")
    dx.add_argument("id")
    dx.add_argument("--apply", action="store_true")
    dx.add_argument("--owner", default=None)
    _add_operation_id(dx)


def add_whoami(sub) -> None:
    wi = sub.add_parser("whoami", help='show graph identity, target and accessible spaces')
    wi.add_argument("--owner", default=None)


def add_operation(sub) -> None:
    op = sub.add_parser("operation", help="check a mutation receipt without applying again")
    ops = op.add_subparsers(dest="operationcmd", required=True)
    ost = ops.add_parser("status")
    ost.add_argument("operation_id")
    ost.add_argument("--owner", default=None)


def add_conventions(sub) -> None:
    cv = sub.add_parser("conventions", help="read graph conventions")
    cv.add_argument("--lang", default=None)
    cv.add_argument("--topic", default=None)
    cv.add_argument("--types", choices=("list", "owl", "shacl"), default=None,
                    help="read the types and relations, or their OWL or SHACL export, instead")
    cv.add_argument("--as-of", dest="as_of", default=None, help="YYYY-MM-DD for --types")
    cv.add_argument("--owner", default=None)


def add_node(sub) -> None:
    nd = sub.add_parser("node", help="read a graph node")
    nds = nd.add_subparsers(dest="nodecmd", required=True)
    for verb in ("get", "neighbors", "graph"):
        child = nds.add_parser(verb)
        child.add_argument("id")
        child.add_argument("--owner", default=None)
        if verb in ("neighbors", "graph"):
            add_type_read(child)
        if verb == "neighbors":
            child.add_argument("--limit", type=int, default=50)
        if verb == "graph":
            child.add_argument("--depth", type=int, default=2)
            child.add_argument("--detail", choices=("summary", "full"), default=None,
                               help="full returns every node's whole body; summary (default) "
                                    "keeps the seed whole and the rest as id, label, kind, domain")
            child.add_argument("--review-mirror", action="store_true",
                               help="include read-only provenance for one document mirror")


def add_edges(sub) -> None:
    eg = sub.add_parser("edges", help="read directed incident edges with evidence")
    eg.add_argument("id", nargs="?", default=None, help="exact node id or domain:<name>")
    eg.add_argument("--nodes", nargs="+", default=None, metavar="ID",
                    help="read 1..100 exact ids in one call instead of one node")
    eg.add_argument("--type", default=None, help="relation label or authored subtype")
    eg.add_argument("--dir", choices=("in", "out", "both"), default=None,
                    help="edge direction relative to the node (default both)")
    eg.add_argument("--limit", type=int, default=None, help="max edges returned (default 500)")
    eg.add_argument("--offset", type=int, default=None, help="offset for paging through edges (follow next_offset)")
    eg.add_argument("--owner", default=None)
    add_type_read(eg)


def add_type_read(parser) -> None:
    parser.add_argument("--entity-type", default=None, help="keep only this kind of node")
    parser.add_argument("--rel-type", default=None, help="keep only this relation")
    parser.add_argument("--infer", action="store_true", default=None,
                        help="add rows that follow from the space's kinds, marked inferred")
    parser.add_argument("--no-inferred", dest="include_inferred", action="store_false", default=None,
                        help="with --infer, drop the inferred rows")


def _add_part(sub, name: str, prefix: str, example: str, what: str) -> None:
    pt = sub.add_parser(name, help=f"list or read the {what} of the space")
    pts = pt.add_subparsers(dest="partcmd", required=True)
    ptl = pts.add_parser("ls", aliases=["list"], help=f"list the {what} of the space")
    ptl.add_argument("--limit", type=int, default=None, help="page size, 1 to 1000; follow next_offset")
    ptl.add_argument("--offset", type=int, default=None, help="offset from next_offset (default 0)")
    ptl.add_argument("--owner", default=None)
    ptg = pts.add_parser("get", help=f"read one {name} with its rev and hash")
    ptg.add_argument("id", help=f"{name} slug ({example}) or exact {prefix} id")
    ptg.add_argument("--owner", default=None)


def add_procedure(sub) -> None:
    _add_part(sub, "procedure", "concept:procedure-", "build-a-package", "procedures")


def add_policy(sub) -> None:
    _add_part(sub, "policy", "decision:policy-", "route-work-by-size-and-risk", "policies")


def add_role(sub) -> None:
    rl = sub.add_parser("role", help="read a role contract or check an output against it")
    rls = rl.add_subparsers(dest="rolecmd", required=True)
    rlg = rls.add_parser("get", help="read one role contract")
    rlg.add_argument("id", help="role slug (agent-maker) or exact concept:agent- id")
    rlg.add_argument("--compact", action="store_true", default=None,
                     help="leave relation evidence sentences out (for a role over the read limit)")
    rlg.add_argument("--owner", default=None)
    rll = rls.add_parser("ls", aliases=["list"], help="list the roster: every active role of the space")
    rll.add_argument("--limit", type=int, default=None, help="page size, 1 to 1000; follow next_offset")
    rll.add_argument("--offset", type=int, default=None, help="offset from next_offset (default 0)")
    rll.add_argument("--owner", default=None)
    rle = rls.add_parser("export", help="export one role as a file for an agent host")
    rle.add_argument("id", nargs="?", default=None, help="role slug (agent-maker) or exact concept:agent- id")
    rle.add_argument("--format", default="skill",
                     choices=("skill", "claude", "gpt", "agents-md", "vincpack", "mcp", "codex", "cursor", "antigravity",
                              "grokbot", "agents-md-router"),
                     help="skill (SKILL.md), claude, gpt, agents-md, vincpack, mcp, codex, cursor, antigravity, "
                          "grokbot or agents-md-router (default skill)")
    rle.add_argument("--roles", default=None, metavar="A,B",
                     help="with --format grokbot or agents-md-router, export these roles as one team file")
    rle.add_argument("--host", default=None,
                     choices=("claude-code", "skill", "gpt", "agents-md", "vincpack", "mcp", "codex", "cursor", "antigravity",
                              "grokbot", "agents-md-router"),
                     help="host adapter to render for; claude-code is the same as --format claude")
    rle.add_argument("--out", default=None, metavar="DIR",
                     help="write the file into DIR instead of printing the result")
    rle.add_argument("--vinc-server", action="append", default=None, metavar="NAME", dest="vinc_server",
                     help="name the host gave the Vinc MCP server, repeatable, case kept "
                          "(default vinc and claude_ai_Vinc)")
    rle.add_argument("--owner", default=None)
    rsy = rls.add_parser("sync", help="write every role to every host turned on for this machine")
    rsy.add_argument("--host", action="append", default=None, metavar="HOST",
                     help="sync only this enabled host, repeatable (default every enabled host)")
    rsy.add_argument("--check", action="store_true", default=None,
                     help="write nothing; report drift per host and exit 1 on drift")
    rsy.add_argument("--prune", action="store_true", default=None,
                     help="allow removing more than half of the synced files in one run")
    rsy.add_argument("--vinc-server", action="append", default=None, metavar="NAME", dest="vinc_server",
                     help="name the host gave the Vinc MCP server, repeatable")
    rsy.add_argument("--owner", default=None)
    rrs = rls.add_parser("resolve", help="print the model, effort and limits a role resolves to per host")
    rrs.add_argument("id", help="role slug (agent-maker) or exact concept:agent- id")
    rrs.add_argument("--host", action="append", default=None, metavar="HOST",
                     help="host to resolve for, repeatable (default enabled hosts, else every adapter)")
    rrs.add_argument("--owner", default=None)
    rru = rls.add_parser("rules", help="print a role's rule lines and how each is blocked per host")
    rru.add_argument("id", nargs="?", default=None, help="role slug or concept:agent- id (default the rule catalog)")
    rru.add_argument("--host", action="append", default=None, metavar="HOST",
                     help="host to show, repeatable (default enabled hosts, else every adapter)")
    rru.add_argument("--owner", default=None)
    rmg = rls.add_parser("migrate", help="report what the current role contract would change in old roles")
    rmg.add_argument("id", nargs="?", default=None, help="one role (default every role)")
    rmg.add_argument("--dry-run", action="store_true", default=None, dest="dry_run",
                     help="report only; required, the command writes nothing")
    rmg.add_argument("--owner", default=None)
    rlc = rls.add_parser("check", help="check one final output against the role's structured checks")
    rlc.add_argument("id", help="role slug (agent-maker) or exact concept:agent- id")
    rlc.add_argument("--output", required=True, metavar="FILE",
                     help="file holding the complete output, or - for stdin")
    rlc.add_argument("--person-only-requests", default=None, metavar="JSON",
                     help='JSON array of {"action": ..., "reason": ...} requests for a person')
    rlc.add_argument("--self-authored", action="store_true", default=None,
                     help="the output is a diff this role wrote; removed lines are not proposals")
    rlc.add_argument("--owner", default=None)


def add_host(sub) -> None:
    hs = sub.add_parser("host", help="turn agent hosts on or off for this machine")
    hss = hs.add_subparsers(dest="hostcmd", required=True)
    hss.add_parser("ls", help="list host adapters, which are on here and their folders")
    hon = hss.add_parser("on", help="turn a host on for this machine")
    hon.add_argument("host", help="host adapter id, such as claude-code")
    hon.add_argument("--dir", action="append", default=None, metavar="DIR",
                     help="folder role sync writes into, repeatable, such as --dir .cursor/agents --dir .grok/agents for Grok Build")
    hon.add_argument("--outside-home", action="store_true", default=None, dest="outside_home",
                     help="allow a folder outside your home folder")
    hof = hss.add_parser("off", help="turn a host off for this machine")
    hof.add_argument("host", help="host adapter id")


def add_gate(sub) -> None:
    gt = sub.add_parser("gate", help="list recorded decisions that govern the files a change touches")
    gts = gt.add_subparsers(dest="gatecmd", required=True)
    gtc = gts.add_parser("check", help="decision gate over a diff or a list of paths (no model)")
    gtc.add_argument("--diff", default=None, metavar="REF",
                     help="read touched files with git diff --name-only REF...HEAD")
    gtc.add_argument("--paths", nargs="+", default=None, metavar="PATH",
                     help="touched files as repo:path or path, instead of --diff")
    gtc.add_argument("--repo", default=None,
                     help="repository for paths without one (default: the origin remote's name)")
    gtc.add_argument("--member-limit", type=int, default=None, dest="member_limit",
                     help="most items listed per path (default 50)")
    gtc.add_argument("--summary", default=None, metavar="FILE",
                     help="append a Markdown summary to FILE (for example $GITHUB_STEP_SUMMARY)")
    gtc.add_argument("--trace", default=None, metavar="FILE",
                     help="write the full result to FILE; a run record cites it by hash")
    gtc.add_argument("--run-id", default=None, dest="run_id",
                     help="record this verdict as one run of concept:agent-decision-gate "
                          "(account target with a write key only)")
    gtc.add_argument("--task-ref", default=None, dest="task_ref",
                     help="what the run checked, for the run record (for example a PR URL)")
    gtc.add_argument("--host", default=None, help="where the run ran, for the run record")
    gtc.add_argument("--owner", default=None)


def add_events(sub) -> None:
    ev = sub.add_parser("events", help="read change events for roles, for hosts without MCP events")
    ev.add_argument("--since", default=None, metavar="CURSOR",
                    help="cursor from the last result, or 0 for the beginning (default: from now)")
    ev.add_argument("--role", default=None, help="only events for this role (slug or concept:agent- id)")
    ev.add_argument("--kinds", default=None, metavar="K1,K2", help="only these event names, comma separated")
    ev.add_argument("--limit", type=int, default=None, help="changed rows read (1..500)")
    ev.add_argument("--owner", default=None)
    evs = ev.add_subparsers(dest="eventscmd")
    evt = evs.add_parser("tail", help="print one JSON line per event as changes arrive")
    evt.add_argument("--since", default=None, metavar="CURSOR",
                     help="cursor to resume from, or 0 for the beginning (default: from now)")
    evt.add_argument("--role", default=None, help="only events for this role (slug or concept:agent- id)")
    evt.add_argument("--kind", action="append", default=None, dest="kind",
                     choices=("role.reading_changed", "run.citation_superseded", "role.lesson_added",
                              "run.answered"),
                     help="only this event name; repeat for more")
    evt.add_argument("--kinds", default=None, metavar="K1,K2", help="only these event names, comma separated")
    evt.add_argument("--limit", type=int, default=None, help="changed rows read per page (1..500)")
    evt.add_argument("--interval", type=float, default=30.0,
                     help="seconds between polls when nothing is pending (default 30, at least 5)")
    evt.add_argument("--once", action="store_true",
                     help="read one page, print it as one result and exit")
    evt.add_argument("--cursor-file", default=None, metavar="FILE",
                     help="start from the cursor in this file and write each new cursor to it")
    evt.add_argument("--forward", default=None, metavar="URL",
                     help="POST each event as JSON to this https URL (a Grok Bot routine webhook, "
                          "for example); the bearer token is read from VINC_FORWARD_TOKEN")
    evt.add_argument("--owner", default=None)


def add_runs(sub) -> None:
    rs = sub.add_parser("runs", help="list recorded agent runs, or read one run")
    rs.add_argument("id", nargs="?", default=None, metavar="RUN",
                    help="one run by its episode id or run id (same as --run)")
    rs.add_argument("--run", "--id", default=None, dest="run", help="one run by its episode id or run id")
    rs.add_argument("--role", default=None, help="only runs of this role (slug or concept:agent- id)")
    rs.add_argument("--cited", default=None, metavar="ID",
                    help="graph id with its type prefix (record:, decision: or doc:)")
    rs.add_argument("--flagged", action="store_true", default=None,
                    help="keep only runs with capability flags")
    rs.add_argument("--limit", type=int, default=None, help="most runs to list (1..200)")
    rs.add_argument("--owner", default=None)


def add_run(sub) -> None:
    rn = sub.add_parser("run", help="run an Agent role step by step, or list recorded runs")
    rns = rn.add_subparsers(dest="runcmd", required=True)
    rnl = rns.add_parser("ls", help="list runs, newest first; --cited keeps the ones that cited a claim")
    rnl.add_argument("--cited", default=None, metavar="ID",
                     help="graph id with its type prefix (record:, decision: or doc:); the result "
                          "says whether that claim was retired")
    rnl.add_argument("--role", default=None, help="only runs of this role (slug or concept:agent- id)")
    rnl.add_argument("--flagged", action="store_true", default=None,
                     help="keep only runs with capability flags")
    rnl.add_argument("--limit", type=int, default=None, help="most runs to list (1..200)")
    rnl.add_argument("--owner", default=None)
    rns_start = rns.add_parser("start", help="open a run of a role; prints the first step")
    rns_start.add_argument("role", help="agent slug or concept:agent- id")
    rns_start.add_argument("--task", required=True, help="what this run is for")
    rns_start.add_argument("--subject", default=None, help="what it works on, such as a PR URL")
    rns_start.add_argument("--run-id", default=None, dest="run_id",
                           help="your own id; a retry with the same id returns the same run")
    rns_start.add_argument("--host", default=None,
                           help="the agent host that runs the role, with its version")
    rns_start.add_argument("--model-family", default=None, dest="model_family",
                           help="model family that runs the role, such as claude or gpt")
    rns_start.add_argument("--owner", default=None)
    rns_sub = rns.add_parser("submit", help="submit one step: output, an answer, or abandon")
    rns_sub.add_argument("run", help="the run id `vinc run start` printed")
    rns_sub.add_argument("--output", default=None, metavar="FILE",
                         help="the step's output; - reads stdin")
    rns_sub.add_argument("--answer", default=None, choices=("approve", "decline"),
                         help="answer the question of a waiting run")
    rns_sub.add_argument("--abandon", action="store_true", help="end the run as abandoned")
    rns_sub.add_argument("--owner-close", action="store_true", dest="owner_close",
                         help="with --abandon: close, as the space owner, a working run whose host "
                              "is gone or whose role was deleted or changed")
    rns_sub.add_argument("--close-reason", default=None, dest="close_reason", metavar="TEXT",
                         help="why the owner closes the run (required with --owner-close)")
    rns_sub.add_argument("--yes", action="store_true",
                         help="confirm --owner-close")
    rns_sub.add_argument("--person-only-requests", default=None, metavar="JSON",
                         dest="person_only_requests",
                         help='JSON array of {"action","reason"} you are about to take')
    rns_sub.add_argument("--cited", action="append", default=None, dest="cited",
                         metavar="ID", help="a graph id the output rests on; repeat for more")
    rns_sub.add_argument("--usage", default=None, metavar="JSON",
                         help='JSON like {"tool_calls":3,"tokens_in":900,"cost_usd":0.02}')
    rns_sub.add_argument("--verdict", default=None, choices=_run_state.VERDICTS,
                         help="with the final output: what the work concluded")
    rns_sub.add_argument("--verdict-note", default=None, dest="verdict_note", metavar="TEXT",
                         help="one line; required with blocked: what blocked it")
    rns_sub.add_argument("--host", default=None,
                         help="the agent host that runs the role, with its version")
    rns_sub.add_argument("--model-family", default=None, dest="model_family",
                         help="model family that runs the role, such as claude or gpt")
    trace_group = rns_sub.add_mutually_exclusive_group()
    trace_group.add_argument("--trace", default=None, metavar="FILE",
                             help="local trace file; records sha256, bytes and basename only")
    trace_group.add_argument("--trace-ref", default=None, metavar="JSON", dest="trace_ref",
                             help='JSON object {"sha256","bytes","name"} pointing to the raw trace')
    rns_sub.add_argument("--owner", default=None)
    rns_show = rns.add_parser("show", help="print one run with its state and question")
    rns_show.add_argument("run", help="episode id or the run id")
    rns_show.add_argument("--owner", default=None)


def add_eval(sub) -> None:
    evc = sub.add_parser("eval", help="read the evaluation cards of an Agent role")
    evcs = evc.add_subparsers(dest="evalcmd", required=True)
    evcc = evcs.add_parser("cards", help="print a role's evaluation cards, newest first")
    evcc.add_argument("role", help="agent slug or concept:agent- id")
    evcc.add_argument("--limit", type=int, default=None, help="most cards to list (1..100)")
    evcc.add_argument("--owner", default=None)


def add_shim(sub) -> None:
    sh = sub.add_parser("shim", help="list harness shims or draft the retirement of ones that stopped firing")
    shs = sh.add_subparsers(dest="shimcmd", required=True)
    shl = shs.add_parser("ls", help="list current shims with their mechanism and reason")
    shl.add_argument("--role", default=None, help="one role slug or concept:agent- id (default every role)")
    shl.add_argument("--model-family", dest="model_family", default=None,
                     help="keep only shims that apply to this model family")
    shw = shs.add_parser("watch", help="draft retirement decisions for shims with no firings in a window")
    shw.add_argument("--window-days", dest="window_days", type=int, required=True,
                     help="read runs from this many days back")
    shw.add_argument("--min-runs", dest="min_runs", type=int, required=True,
                     help="runs needed on every model family before a shim is proposed")
    shw.add_argument("--families", default=None,
                     help="comma separated model families in use (default the families in the window)")
    shw.add_argument("--write", action="store_true",
                     help="write the drafts (needs a full-access key); without it nothing is written")
    for child in (shl, shw):
        child.add_argument("--today", default=None, help="evaluate on this day, YYYY-MM-DD (default today, UTC)")
        child.add_argument("--owner", default=None)


def add_path(sub) -> None:
    pa = sub.add_parser("path", help="find a graph path")
    pa.add_argument("a")
    pa.add_argument("b")
    pa.add_argument("--max-depth", type=int, default=6)
    pa.add_argument("--owner", default=None)
    add_type_read(pa)


def add_ties(sub) -> None:
    ti = sub.add_parser("ties", help="suggest graph ties")
    ti.add_argument("id")
    ti.add_argument("--limit", type=int, default=5)
    ti.add_argument("--owner", default=None)


def add_diagnose(sub) -> None:
    di = sub.add_parser("diagnose", help="diagnose graph structure")
    di.add_argument("what", nargs="?", choices=("qplan", "reason"), default=None,
                    help="qplan: p50/p95 per query plan and lint notifications from the local log; "
                         "reason: the offline type reasoning report (--start runs it)")
    di.add_argument("--start", action="store_true", help="with reason: start a run")
    di.add_argument("--max-nodes", type=int, default=None)
    di.add_argument("--max-seconds", type=int, default=None)
    di.add_argument("--kind", default="components")
    di.add_argument("--node", default=None)
    di.add_argument("--member-limit", type=int, default=None)
    di.add_argument("--cursor", default=None, help="with --kind entities: continue from next_cursor")
    di.add_argument("--owner", default=None)


def add_ingest(sub) -> None:
    ig = sub.add_parser("ingest", help="ingest a graph fragment, or CSV or NDJSON rows as Records")
    src = ig.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", help="a JSON fragment of nodes and edges")
    src.add_argument("--csv", help="a CSV file with a header row; needs --map")
    src.add_argument("--ndjson", help="an NDJSON file, one object per line; needs --map")
    ig.add_argument("--map", help="JSON column map for --csv or --ndjson")
    ig.add_argument("--delimiter", default=None, help="CSV delimiter character (default ,)")
    ig.add_argument("--skip-bad-rows", action="store_true", help="write the good rows when some are bad")
    ig.add_argument("--dry-run", action="store_true", default=None,
                    help="with --csv or --ndjson: report the rows and a sample without writing")
    ig.add_argument("--owner", default=None)
    ig.add_argument("--review-claims", action="store_true", help="request bounded comparable-claim review")
    _add_operation_id(ig)
    ig.add_argument("--create-only", action="store_true", default=None, help="refuse existing node ids")


def add_delete(sub) -> None:
    de = sub.add_parser("delete", help="delete one node")
    de.add_argument("id")
    de.add_argument("--owner", default=None)
    de.add_argument("--yes", action="store_true")
    _add_mutation_options(de)


def add_edge(sub) -> None:
    ed = sub.add_parser("edge", help="graph edge operations")
    eds = ed.add_subparsers(dest="edgecmd", required=True)
    edel = eds.add_parser("delete")
    edel.add_argument("--from", dest="from_id", required=True)
    edel.add_argument("--to", dest="to_id", required=True)
    edel.add_argument("--type", required=True)
    edel.add_argument("--owner", default=None)
    edel.add_argument("--yes", action="store_true")
    _add_mutation_options(edel)


def add_merge(sub) -> None:
    mg = sub.add_parser("merge", help="merge and review graph nodes")
    mgs = mg.add_subparsers(dest="mergecmd", required=True)
    mgo = mgs.add_parser("nodes")
    mgo.add_argument("keep")
    mgo.add_argument("drop")
    mgo.add_argument("--owner", default=None)
    mgo.add_argument("--yes", action="store_true")
    _add_mutation_options(mgo)
    mgc = mgs.add_parser("candidates")
    mgc.add_argument("--limit", type=int, default=20)
    mgc.add_argument("--owner", default=None)
    mgr = mgs.add_parser("reject")
    mgr.add_argument("a")
    mgr.add_argument("b")
    mgr.add_argument("--note", default="")
    mgr.add_argument("--undo", action="store_true")
    mgr.add_argument("--owner", default=None)
    _add_operation_id(mgr)
    mgx = mgs.add_parser("rejections")
    mgx.add_argument("--owner", default=None)


def add_call(sub) -> None:
    ca = sub.add_parser("call", help='call a registered MCP tool')
    ca.add_argument("tool")
    source = ca.add_mutually_exclusive_group()
    source.add_argument("--args", default=None, help="JSON object")
    source.add_argument("--args-file", default=None, help="JSON file or - for stdin")
    ca.add_argument("--yes", action="store_true")


def add_export(sub) -> None:
    ex = sub.add_parser("export", help="export a local graph as Markdown or CSV")
    ex.add_argument("--format", dest="file_format", choices=("md", "csv"), required=True,
                    help="file format; the root --format controls console output")
    ex.add_argument("--out", required=True, help="output directory")
    ex.add_argument("--owner", required=True, help="owner scope")
    ex.add_argument("--domain", default=None, help="topic and its descendants")
    ex.add_argument("--excel", action="store_true", help="write a UTF-8 BOM to CSV files")


def add_refs(sub) -> None:
    rf = sub.add_parser("refs", help="check or refresh graph citations")
    rfsub = rf.add_subparsers(dest="refscmd", required=True)
    for verb in ("check", "refresh"):
        child = rfsub.add_parser(verb)
        child.add_argument("--manifest", default=None, help="manifest path (default: <root>/scripts/graph-refs.json)")
        child.add_argument("--root", dest="roots", action="append", default=None)


def add_graph_md(sub) -> None:
    gm = sub.add_parser("graph-md", help='assistant writing conventions: build/check GRAPH.md')
    gmsub = gm.add_subparsers(dest="gmcmd", required=True)
    gb = gmsub.add_parser("build", help="local only: write the generated region from the store (prose untouched)")
    gb.add_argument("--owner", default=None, help="owner scope for the domain census")
    gb.add_argument("--file", default=None,
                    help="existing GRAPH.md to refresh in place; omit to print a new one")
    gb.add_argument("--out", default=None, help="write to this path instead of stdout")
    gb.add_argument("--doc", action="store_true",
                    help='read/write the conventions document in the store (its doc_id is derived from the owner) instead of a file: needs --owner')
    gb.add_argument("--lang", choices=("en", "ko"), default=None,
                    help="template language for a new file (default en; refresh keeps the file's own)")
    gb.add_argument("--data", default=None)
    gc = gmsub.add_parser("check", help='check shape rules (0 pass, 1 fix, 2 blocked)')
    gc.add_argument("--file", default=None)
    gc.add_argument("--doc", action="store_true",
                    help="check the conventions document in the store instead of a file")
    gc.add_argument("--owner", default=None)
    gc.add_argument("--no-store", action="store_true",
                    help='shape only: skip the rules that compare against the store')
    gc.add_argument("--data", default=None)


def add_onboard(sub) -> None:
    ob = sub.add_parser("onboard", help="create the local credential (argon2id passphrase)")
    ob.add_argument("--profile", required=True, help="credential file path (auth.json)")
    ob.add_argument("--passphrase", default=None,
                    help='passphrase (omit to read from stdin/getpass: non-echoing)')
    ob.add_argument("--force", action="store_true", help="overwrite an existing credential")


def add_mcp(sub) -> None:
    mc = sub.add_parser("mcp", help="connect an AI assistant to this store (MCP)")
    msub = mc.add_subparsers(dest="mcpcmd", required=True)
    for name, hint in (("serve", "stdio transport for MCP hosts"),
                       ("serve-http", "Streamable HTTP transport for a hosted profile")):
        mp = msub.add_parser(name, help=hint)
        mp.add_argument("--base", default=None, help="sidecar base URL (default 127.0.0.1:8787)")
        mp.add_argument("--token", default=None, help="sidecar session token")
        mp.add_argument("--owner", default=None, help="default owner scope (default tenant:local)")
        mp.add_argument("--no-spawn", action="store_true",
                        help="fail instead of starting a sidecar when none is running")
        if name == "serve-http":
            mp.add_argument("--host", default="127.0.0.1", help='bind host (loopback only)')
            mp.add_argument("--port", type=int, default=8790)
            mp.add_argument("--auth-token", default=None,
                            help="static bearer token (default: env VINC_MCP_TOKEN)")
            mp.add_argument("--oauth", action="store_true",
                            help="enable the OAuth gate (admin key from env VINC_OAUTH_ADMIN_KEY)")
            mp.add_argument("--issuer", default=None,
                            help="public issuer URL for OAuth metadata (e.g. https://mcp.example.com)")
    from vinc_mcp.install import CLIENTS as _MCP_CLIENTS
    for name, hint in (("install", "register this server with a local MCP host"),
                       ("uninstall", "remove this server from a local MCP host")):
        mx = msub.add_parser(name, help=hint)
        mx.add_argument("--client", choices=list(_MCP_CLIENTS), required=True)
        mx.add_argument("--config-path", dest="config_path",
                        default=None,
                        help="override the host config path (tests/portable installs)")
    msub.add_parser("repair",
                    help="point host configs back at this binary after it moved or was renamed")
    msub.add_parser("manual",
                    help="print a paste-ready stdio entry for hosts without an installer")


def version_line() -> str:
    line = f"vinc {__version__}"
    if Path(__file__).resolve().parent.parent.name != "_runtime":
        return line
    try:
        return f"{line} (vincs {_dist_version('vincs')})"
    except PackageNotFoundError:
        return line


def build_parser() -> _Parser:
    ap = _Parser(description='Vinc command line interface', epilog=EXIT_CODES,
                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", "-V", action="version", version=version_line(),
                    help="show the installed version and exit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    add_recall(sub)
    add_domains(sub)
    add_topic(sub)
    add_domain_backfill(sub)
    add_schema(sub)
    add_learner(sub)
    add_graph(sub)
    add_pin(sub)
    add_tag(sub)
    add_touch(sub)
    add_activate(sub)
    add_search(sub)
    add_brief(sub)
    add_decide(sub)
    add_decide_paths(sub)
    add_plan(sub)
    add_share(sub)
    add_import(sub)
    from . import cli_storage
    cli_storage.add_parser(sub)
    from . import cli_selfhost
    cli_selfhost.add_parser(sub)
    add_serve(sub)
    add_store_probe(sub)
    add_migrate_dim(sub)
    add_migrate_lex(sub)
    add_migrate_body_mentions(sub)
    add_migrate_starter_roles(sub)
    add_migrate_identifiers(sub)
    add_store_rebuild(sub)
    add_backup(sub)
    add_doc(sub)
    add_whoami(sub)
    add_operation(sub)
    add_conventions(sub)
    add_node(sub)
    add_edges(sub)
    add_role(sub)
    add_host(sub)
    add_procedure(sub)
    add_policy(sub)
    add_gate(sub)
    add_events(sub)
    add_run(sub)
    add_runs(sub)
    add_eval(sub)
    add_shim(sub)
    add_path(sub)
    add_ties(sub)
    add_diagnose(sub)
    add_ingest(sub)
    add_delete(sub)
    add_edge(sub)
    add_merge(sub)
    add_call(sub)
    add_export(sub)
    add_refs(sub)
    add_graph_md(sub)
    add_onboard(sub)
    add_mcp(sub)
    _add_output_options(ap, root=True)
    return ap
