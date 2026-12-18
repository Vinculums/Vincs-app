# -*- coding: utf-8 -*-
from __future__ import annotations

from store.procutil import pid_alive
from store.querybase import split_csv as _csv

import base64
from contextlib import nullcontext
import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import signal
import sys
import inspect
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 256 * 1024 * 1024
FINAL_SNAPSHOT_WAIT_S = 20.0

from store.config import load_config
from store import graph_access
from store import httpbody
from store import request_timing
from store import memwatch
from store import topic_conversion_guard
from store.write_waits import WRITE_WAITS
from store import search_temporal
from store.backend import flag, open_store, operation
from store.envflag import truthy
from store.embedded_backend import DdlGuardTimeout

from .graph_loading import GraphWire
from . import type_contract, type_ratify, type_review, type_vocab
from . import query as q
from . import preference as pref
from . import activate as act
from . import fragment as frag
from . import share
from . import spaceproxy
from . import changes
from .graph_cache import GraphResultCache, cache_key as _graph_cache_key
from store import read_projection
from . import sync
from . import revstamp
from . import docstore
from . import node_mirror
from . import config_routes
from .connect_mailbox import ConnectMailbox
from . import topic_conversion_routes
from . import routes
from .routes import store_unavailable  # noqa: F401  재수출(`api.server.store_unavailable`)
from .encoder_client import (  # noqa: F401  재수출
    EncoderClient, _ENCODER_BUILD, _ENCODER_BUILD_REQUIRED, _ENCODER_RESPONSE_COLBERT,
    _ENCODER_RESPONSE_INSTANCE, _ENCODER_RESPONSE_MODEL, _ENCODER_RESPONSE_RUNTIME,
    _ENCODER_RUNTIME, _QVEC_COLD_COOLDOWN, _QVEC_COLD_TIMEOUT, _QVEC_TIMEOUT, _QVEC_WARM_WINDOW,
    _colbert, _colbert_rescore_on, _encode_call, _encode_post, _is_timeout)
from .node_mirror import (  # noqa: F401  재수출
    _COLBERT_BATCH, _COLBERT_FILL_MAX, _MIRROR_BATCH, _MIRROR_ENCODE_TIMEOUT, _MIRROR_REPLACE_TIMEOUT)
from .config_routes import _check_database  # noqa: F401  재수출
from . import docsync
from . import graphmd
from . import textextract
from .auth import SessionAuth
from .backup import make_backup
from .jobs import EXPIRED, Job, JobQueue, JobError
from store.persistence import (DurableAck, DurableAckError, SnapshotPolicy, chunk_writer_enabled, claim_writer,
                               durable_ack_enabled, resolve_snapshot_every, resolve_snapshot_path,
                               save_chunk_snapshot, save_snapshot)


def _ingest_recall(store, body: dict) -> dict:
    episodes = body.get("episodes") or []
    if store is None:
        return {"engine": "recall", "executed": False, "ingested": 0,
                "note": "no reachable store"}
    from engines.recall_ingest import merge_episode
    n = 0
    with store.session() as s:
        for ep in episodes:
            merge_episode(s, ep)
            n += 1
    return {"engine": "recall", "executed": True, "ingested": n}


DEFAULT_INGEST = {"recall": _ingest_recall}


_TEAM_OWNER_PREFIX = "team:"
_COMMUNITY_OWNER_PREFIX = "community:"
_PERSONAL_OWNER_PREFIX = "user:"


def _owner_scope(owner: str | None) -> str:
    if not owner:
        return "unscoped"
    if owner.startswith(_COMMUNITY_OWNER_PREFIX):
        return "community"
    if owner.startswith(_TEAM_OWNER_PREFIX):
        return "team"
    return "personal" if owner.startswith(_PERSONAL_OWNER_PREFIX) else "unscoped"


_APP_ORIGINS = (
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
_TAURI_PORT_ORIGIN = re.compile(r"^https?://tauri\.localhost(?::[0-9]+)?$")


def connect_origins() -> list[str]:
    return [o.strip() for o in os.environ.get(
        "VINC_CONNECT_ORIGINS", "https://vincs.app,https://vincs.io").split(",") if o.strip()]


def allowed_cors_origins() -> set[str]:
    return set(_APP_ORIGINS) | set(connect_origins())


def _is_allowed_cors_origin(origin: str) -> bool:
    return origin in allowed_cors_origins() or bool(_TAURI_PORT_ORIGIN.fullmatch(origin))


def _omit_absent_rows(res: dict) -> dict:
    rows = res.get("rows")
    if isinstance(rows, list):
        res["rows"] = [{k: v for k, v in row.items() if v is not None}
                       if isinstance(row, dict) else row for row in rows]
    return res


def _timed(kind: str, p: dict, store, res, *, seed=None):
    from . import temporal_read
    if kind in ("search", "brief"):
        return res
    return temporal_read.apply(kind, res, store=store, owner=p.get("owner") or None,
                               as_of=p.get("as_of"), known_at=p.get("known_at"), seed=seed)


def _as_of_scope(p: dict, store):
    from store import path_index
    from store.querybase import time_scope
    value = (p.get("as_of") or "").strip() if isinstance(p.get("as_of"), str) else ""
    if not value or not path_index.enabled(store):
        return None
    return time_scope(value)


def _type_read_args(p: dict, *, as_of: bool = True) -> dict:
    from .type_reads import PARAMS
    out = {k: p[k] for k in PARAMS if p.get(k) not in (None, "")}
    if out and as_of and isinstance(p.get("as_of"), str) and p["as_of"].strip():
        out["as_of"] = p["as_of"].strip()
    return out


def _projected(kind: str, p: dict, res):
    detail = p.get("detail")
    if detail in (None, ""):
        return res
    if isinstance(res, tuple) and len(res) == 2:
        return res[0], read_projection.project(kind, detail, res[1])
    return read_projection.project(kind, detail, res)

def _take_snapshot(app, final: bool) -> str:
    if final or not chunk_writer_enabled() or not app.cfg.data_dir:
        return save_snapshot(app.store)
    durable = app._durable or app._conversion_durable
    if durable is not None:
        return durable.begin_chunks(stop=app._closing.is_set, on_done=app._chunks_published)
    return save_chunk_snapshot(app.store, app.cfg.data_dir, stop=app._closing.is_set)[0]


def _durable_for(app, job, result):
    durable = getattr(app, "_durable", None)
    if durable is not None:
        return durable
    if job.kind in ("topic-conversion.stage", "topic-conversion.release",
                    "topic-conversion.cancel") or (
            isinstance(result, dict) and result.get("receipt")):
        return getattr(app, "_conversion_durable", None)
    return None


class VincApp:

    def __init__(self, cfg=None, *, store=None, auth=None, jobs=None,
                 packs_dir=None, profile_path=None, ingest=None,
                 provision_error=None, quiet_boot=False):
        self.quiet_boot = quiet_boot
        self.cfg = cfg or load_config()
        self.store = store
        self.provision_error = provision_error
        self.store_note = ""
        self.auth = auth or SessionAuth()
        self._snapshot_lock = threading.Lock()
        self._closing = threading.Event()
        self._snapshots = SnapshotPolicy()
        if getattr(self.cfg, "backend", "") == "neo4j" and self._snapshots.last_state != "off":
            print("vinc: VINC_STORE_SNAPSHOT is set but the store is a database; "
                  "snapshots are off (back it up with Neo4j's own tools)", file=sys.stderr, flush=True)
            self._snapshots = SnapshotPolicy(every=0)
            self._snapshots.last_state = "off"
        tick_s = (self._snapshots.every / 10.0
                  if self._snapshots.last_state != "off" else 0.0)
        self._durable = (DurableAck(lambda: self.store, self.cfg.data_dir)
                         if durable_ack_enabled() and self.cfg.data_dir else None)
        self._conversion_durable = self._durable or (
            DurableAck(lambda: self.store, self.cfg.data_dir)
            if (topic_conversion_guard.enabled_by_env() or
                topic_conversion_guard.guard_active(store)) and
            resolve_snapshot_path() and self.cfg.data_dir else None)
        if store is not None and topic_conversion_guard.guard_active(store):
            from .topic_conversion_batches import restore_terminal_visibility
            from store.persistence import generations_root
            root = (self._conversion_durable.root if self._conversion_durable is not None else
                    generations_root(resolve_snapshot_path()) if resolve_snapshot_path() else None)
            self._conversion_restored = restore_terminal_visibility(store, root)
        self.jobs = jobs or JobQueue(on_idle=self._maybe_snapshot,
                                     on_before_done=self._ack_before_done if (
                                         self._durable or self._conversion_durable) else None,
                                     defer_ack=self._ack_waits_on_publish if (
                                         self._durable or self._conversion_durable) else None,
                                     on_before_run=self._conversion_write_guard,
                                     tick_s=tick_s or None, owner_of=_request_owner)
        self.packs_dir = packs_dir
        self.profile_path = profile_path
        self.ingest = ingest if ingest is not None else dict(DEFAULT_INGEST)
        self._sync_job = None
        self._sync_lock = threading.Lock()
        self.changes = changes.ChangeMarker()
        self._graph_results = GraphResultCache()
        from .graph_loading import GraphReads
        self._graph_reads = GraphReads()
        self._conn_lock = threading.Lock()
        self._inventory_jobs_lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._index_job = None
        self._mirror_lock = threading.Lock()
        self._bg_jobs_lock = threading.Lock()
        self._bg_jobs: dict[str, dict] = {
            "tombstone_gc": {"failure_count": 0, "consecutive_failures": 0,
                             "last_failure": None, "last_failure_at": None},
            "node_mirror": {"failure_count": 0, "consecutive_failures": 0,
                            "last_failure": None, "last_failure_at": None},
        }
        self.boot_failures: list[dict] = []
        self._reader_takes_writer: bool | None = None
        self.encoder = EncoderClient(reader=lambda: self._reader())
        self.connect_mailbox = ConnectMailbox(origins=lambda: connect_origins())

    @classmethod
    def open(cls, cfg=None, *, guard_wal: bool = False, **kw) -> "VincApp":
        cfg = cfg or load_config()
        guarded = None
        if guard_wal and cfg.data_dir:
            from store import wal_guard
            guarded = wal_guard.guard(cfg.data_dir)
            if guarded.note:
                print(f"vinc: {guarded.note}", file=sys.stderr, flush=True)
        if guarded is not None and not guarded.open:
            store = None
            from store.embedded_backend import EmbeddedBackend
            EmbeddedBackend.last_open_error = guarded.note
        else:
            store = open_store(cfg)
        provision_error = None
        if store is not None:
            try:
                store.provision(dim=cfg.embedding_dim)
            except Exception as exc:
                provision_error = f"{type(exc).__name__}: {exc}"
                print(f"vinc: provision failed — {provision_error}", file=sys.stderr)
        boot_failures: list[dict] = []
        if store is not None and provision_error is None:
            boot_failures = _heal_search_indexes(store, cfg.embedding_dim, quiet=kw.get("quiet_boot", False))
        app = cls(cfg, store=store, provision_error=provision_error, **kw)
        if boot_failures:
            app.boot_failures.extend(boot_failures)
        if guarded is not None:
            app.store_note = guarded.note
        if store is not None and provision_error is None:
            if guard_wal:
                app._fold_owner()
            app._activate_existing_types()
            app._schedule_mentions_rule()
            app._schedule_lex_index()
        return app

    def _activate_existing_types(self):
        from . import type_activation
        store = self.store

        def _run() -> dict:
            res = type_activation.migrate_all(
                store, log=lambda line: print(f"vinc: type activation: {line}", file=sys.stderr))
            if res["activated"]:
                print(f"vinc: type activation: {res['activated']} type(s) in {res['owners']} space(s) are active",
                      file=sys.stderr)
            return res

        try:
            return self.jobs.submit("types.activate", _run)
        except Exception as exc:  # noqa: BLE001
            self._record_boot_failure("types.activate", exc)
            print(f"vinc: type activation not started: {exc}", file=sys.stderr)
            return None

    def _fold_owner(self) -> None:
        store = self.store

        def _run() -> dict:
            from api.owner_fold import fold_legacy_owner
            res = fold_legacy_owner(store)
            if res.get("moved"):
                print(f"vinc: 로컬 소유자 접기 {res['from']} → {res['to']} · {res['moved']}",
                      file=sys.stderr)
            if res.get("ownerless"):
                print(f"vinc: 소유자 없는 노드 접기 → {res['to']} · {res['ownerless']}",
                      file=sys.stderr)
            if res.get("deferred"):
                print(f"vinc: 로컬 소유자 접기 일부 보류(벡터 색인 잔해) · {res['deferred']}",
                      file=sys.stderr)
            return res

        try:
            self.jobs.run_sync("owner.fold", _run, timeout=120.0)
        except JobError as exc:
            self._record_boot_failure("owner.fold", exc)
            if exc.timed_out:
                if exc.write_may_have_applied:
                    print(f"vinc: owner fold timed out — still running ({exc.job_id}); "
                          "write_may_have_applied=True", file=sys.stderr)
                else:
                    print(f"vinc: owner fold timed out before start ({exc.job_id}); "
                          "write_may_have_applied=False", file=sys.stderr)
            else:
                print(f"vinc: owner fold failed ({exc.job_id}) — {exc}", file=sys.stderr)
        except Exception as exc:      # noqa: BLE001 — 기동 경로, 죽이지 않는다
            self._record_boot_failure("owner.fold", exc)
            print(f"vinc: owner fold skipped — {exc}", file=sys.stderr)

    def _schedule_mentions_rule(self) -> None:
        store = self.store

        def _run() -> dict:
            from engines.mentions_link import ensure_rule
            res = ensure_rule(store)
            if res.get("changed") and not self.quiet_boot:
                print(f"vinc: MENTIONS 재링크 — 규칙 {res.get('previous') or '(없음)'}"
                      f" → {res.get('rule')} · {res.get('owners')}", file=sys.stderr)
            if (res.get("ownerless_remaining") or 0) > 0:
                print(f"vinc: ⚠ owner 없는 청크 {res['ownerless_remaining']}개 — "
                      "재링크가 건너뛴다(문서 메타가 없는 고아)", file=sys.stderr)
            from engines.mentions_link import ensure_late_links
            late = ensure_late_links(store)
            if late.get("changed") and late.get("owners") and not self.quiet_boot:
                print(f"vinc: MENTIONS 빈틈 메우기 — 소유자 {len(late['owners'])}곳 · "
                      f"링크 {sum(late['owners'].values())}개", file=sys.stderr)
            res["late"] = late
            return res

        try:
            self.jobs.submit("mentions.rule", _run)
        except Exception as exc:      # noqa: BLE001 — 기동 경로, 죽이지 않는다
            self._record_boot_failure("mentions.rule", exc)
            print(f"vinc: mentions rule check skipped — {exc}", file=sys.stderr)

    lex_migration: dict | None = None
    lex_migration_result: dict | None = None

    def _schedule_lex_index(self) -> None:
        if (os.environ.get("VINC_LEX_BACKFILL") or "defer").strip().lower() != "background":
            return
        store = self.store
        if operation(store, "migrate_lex_index") is None or store.lex_ready():
            return

        def _run() -> dict:
            try:
                res = store.migrate_lex_index()
                print(f"vinc: 검색 색인 이관 — {res}", file=sys.stderr)
                self.lex_migration_result = res
                return res
            except Exception as exc:          # noqa: BLE001 — 다음 기동이 다시 한다
                self.lex_migration_result = {"error": f"{type(exc).__name__}: {exc}"}
                print(f"vinc: ⚠ 검색 색인 이관 실패(다음 기동이 다시 한다) — {exc}",
                      file=sys.stderr)
                raise
            finally:
                self.lex_migration = None

        self.lex_migration = {"step": "search-index",
                              "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        try:
            self.jobs.submit("lex.index", _run)
        except Exception as exc:      # noqa: BLE001 — 기동 경로, 죽이지 않는다
            self.lex_migration = None
            self._record_boot_failure("lex.index", exc)
            print(f"vinc: search index migration skipped — {exc}", file=sys.stderr)

    def _record_boot_failure(self, name: str, exc: Exception) -> None:
        msg = str(exc) if type(exc).__name__ == "JobError" else f"{type(exc).__name__}: {exc}"
        self.boot_failures.append({"name": name, "error": msg})

    def _maybe_snapshot(self, *, force: bool = False, wrote: bool = True,
                        final: bool = False) -> str | None:
        if not force:
            if wrote:
                self._snapshots.mark_dirty()
            if not self._snapshots.due():
                return None
        durable = getattr(self, "_durable", None) or getattr(self, "_conversion_durable", None)
        if durable is not None and durable.pending() is True:
            if not final:
                return None
            if not durable.wait_background(FINAL_SNAPSHOT_WAIT_S):
                state = (f"error: a chunk publish was still running after "
                         f"{FINAL_SNAPSHOT_WAIT_S:.0f}s")
                print(f"vinc: store snapshot — {state}", file=sys.stderr, flush=True)
                return state
        wait_s = FINAL_SNAPSHOT_WAIT_S if final else None
        t0 = time.monotonic()
        if not self._snapshot_lock.acquire(timeout=-1 if wait_s is None else wait_s):
            state = f"error: a periodic snapshot was still running after {wait_s:.0f}s"
            print(f"vinc: store snapshot — {state}", file=sys.stderr, flush=True)
            return state
        try:
            waited = time.monotonic() - t0
            if final and waited >= 0.5:
                print(f"vinc: final snapshot waited {waited:.1f}s for a periodic snapshot",
                      file=sys.stderr, flush=True)
            with memwatch.phase("snapshot", forced=force) as note:
                state = _take_snapshot(self, final)
                note["state"] = state.split(":")[0]
            if state == "started":
                self._snapshots.started()
                return state
            self._snapshots.done(state)
            if state == "ok" and not final and not self._closing.is_set():
                self._rebase_durable_chain()
        finally:
            self._snapshot_lock.release()
        if state.startswith("error"):
            print(f"vinc: store snapshot — {state}", file=sys.stderr, flush=True)
        elif not force and state != "off":
            print(f"vinc: store snapshot — {state} (every {self._snapshots.every:.0f}s)",
                  file=sys.stderr, flush=True)
        return state

    def _chunks_published(self, state: str) -> None:
        self._snapshots.finished(state)
        if state.startswith("error"):
            print(f"vinc: store snapshot — {state}", file=sys.stderr, flush=True)
        else:
            print(f"vinc: store snapshot — {state} (every {self._snapshots.every:.0f}s)",
                  file=sys.stderr, flush=True)
        wake = getattr(self.jobs, "wake", None)
        if callable(wake):
            wake()

    def _ack_waits_on_publish(self, job, result) -> bool:
        durable = _durable_for(self, job, result)
        return durable is not None and durable.pending() is True

    def _rebase_durable_chain(self) -> str | None:
        durable = self._durable or self._conversion_durable
        if durable is None or not truthy(os.environ.get("VINC_SNAPSHOT_REBASES_CHAIN"), default=True):
            return None
        with memwatch.phase("durable-rebase"):
            return durable.rebase(stop=self._closing.is_set)

    def _reader(self):
        if self.store is None:
            return None
        with request_timing.wait("reader_lock", self._conn_lock):
            if self._reader_takes_writer is None:
                self._reader_takes_writer = _accepts_kw(self.store.reader_view, "writer")
            if self._reader_takes_writer:
                return self.store.reader_view(writer=self._at_write_point)
            return self.store.reader_view()

    def _at_write_point(self, label, fn, timeout):
        if timeout is not None and timeout <= 0:
            if label == "search.index":
                with self._index_lock:
                    if self._index_job is None or self._index_job.status not in ("queued", "running"):
                        self._index_job = self.jobs.submit(label, fn, owner=None)
                    return self._index_job.to_dict()
            return self.jobs.submit(label, fn, owner=None).to_dict()
        return self.jobs.run_sync(label, fn, timeout=timeout, owner=None)

    def _read(self, fn):
        with request_timing.measure("reader"):
            r = self._reader()
        if r is None:
            return 503, {"executed": False, **store_unavailable()}
        try:
            scope = getattr(r, "request_read_scope", None)
            with (scope() if callable(scope) else nullcontext()), request_timing.measure("query"):
                if topic_conversion_guard.guard_active(getattr(self, "store", None)):
                    from . import topic_conversion as conversion
                    conversion.check_read(r, conversion.request_owner.get())
                return 200, fn(r)
        except (ValueError, DdlGuardTimeout) as exc:
            code, obj, _kind, _jid, _hdrs, _detail = _map_request_exception(exc, op="read")
            return code, obj
        finally:
            with request_timing.measure("reader_close"):
                r.close()

    def _ack_before_done(self, job, result):
        durable = _durable_for(self, job, result)
        closing = getattr(self, "_closing", None)
        if (durable is not None and closing is not None and closing.is_set()
                and (durable.background_state or "").startswith("error")):
            raise DurableAckError(
                "commit uncertain: the chunk publish stopped at shutdown before this write "
                f"was published ({durable.background_state})")
        if durable is not None:
            durable(job, result)
            if isinstance(result, dict) and result.get("receipt"):
                receipt = result["receipt"]
                if (receipt.get("operation") == "community-agent-import"
                        and receipt.get("state") == "committed" and receipt.get("applied") is True):
                    from . import operation_receipts
                    marked, changed = operation_receipts.mark_agent_durable(self.store,
                        owner=result["owner"], operation_id=result["operation_id"], sequence=durable.sequence)
                    if changed:
                        durable(job, result)
                    result["receipt"] = marked
                result["durability"] = "published_generation"
                result["durable_sequence"] = durable.sequence

    def _run_mutation(self, kind, body, apply, *, required=()):
        from . import mutation_preview, operation_receipts
        if type(body.get("dry_run", False)) is not bool:
            return {"executed": False, "error": "invalid_dry_run"}
        if body.get("dry_run"):
            return self._read(lambda r: mutation_preview.preview(r, owner=body.get("owner"),
                operation=kind, arguments=body))[1]
        digest = body.get("preview_digest")
        if digest is not None and (not isinstance(digest, str) or len(digest) != 64):
            return {"executed": False, "error": "invalid_preview_digest"}
        for key in required:
            _req(body, key)
        def checked():
            if digest is not None:
                return mutation_preview.apply_checked(self.store, owner=body.get("owner"),
                    operation=kind, arguments=body, digest=digest, apply=apply)
            return apply()
        def run():
            if "operation_id" not in body:
                return checked()
            arguments = {k: v for k, v in body.items() if k != "operation_id"}
            return operation_receipts.execute(self.store, owner=body.get("owner"),
                operation=kind, arguments=arguments, operation_id=body["operation_id"], apply=checked)
        result = self._receipted_job(kind, body.get("owner"), body.get("operation_id"), run)
        if "operation_id" in body:
            result.setdefault("durability", "graph_commit_only")
        return result

    def _receipted_job(self, kind, owner, operation_id, run):
        from . import operation_receipts
        if operation_id is None:
            return self.jobs.run_sync(kind, run)
        entry = operation_receipts.accept(owner=owner, operation_id=operation_id, operation=kind)
        try:
            return self.jobs.run_sync(kind, run, on_queued=lambda job: operation_receipts.bind(entry, job))
        finally:
            operation_receipts.withdraw(entry)

    def read_events(self, p):
        from . import events
        try:
            since = events.parse_cursor(p.get("since"))
            kinds = events.parse_kinds(p.get("kinds"))
            limit = events.clamp_limit(p.get("limit"))
        except ValueError as exc:
            return 400, {"kind": "events", "executed": False, "error": str(exc)}
        return self._read(lambda r: events.scan(r, owner=_req(p, "owner"), since=since,
                                                limit=limit, role=p.get("role"), kinds=kinds))

    def read_runs(self, p):
        from . import runs
        try:
            cited = runs.parse_cited(p.get("cited"))
            flagged = runs.parse_flagged(p.get("flagged"))
            limit = runs.clamp_limit(p.get("limit"))
        except ValueError as exc:
            return 400, {"kind": "runs", "executed": False, "error": str(exc)}
        return self._read(lambda r: runs.list_runs(r, owner=_req(p, "owner"), cited=cited,
                                                   role=p.get("role"), run=p.get("run") or None,
                                                   flagged=flagged, limit=limit,
                                                   stored=p.get("stored") in ("1", "true", True)))

    def read_person_waits(self, p):
        from . import runs
        try:
            limit = runs.clamp_limit(p.get("limit"))
        except ValueError as exc:
            return 400, {"kind": "runs.person_waits", "executed": False, "error": str(exc)}
        try:
            owners = json.loads(p["owners"]) if p.get("owners") else None
        except ValueError:
            return 400, {"kind": "runs.person_waits", "executed": False,
                         "error": "invalid_owners: expected a JSON list of owner ids"}
        after_owner = p.get("after_owner") or ""
        after_id = p.get("after_id") or ""
        if bool(after_owner) != bool(after_id):
            return 400, {"kind": "runs.person_waits", "executed": False,
                         "error": "invalid_cursor: expected both after_owner and after_id"}
        after = (after_owner, after_id) if after_owner else None
        return self._read(lambda r: runs.person_waits(r, owners=owners, limit=limit, after=after))

    def read_agent_writes(self, p):
        from . import agent_writes
        try:
            days = agent_writes.clamp_days(p.get("days"))
        except ValueError as exc:
            return 400, {"kind": "agent_writes", "executed": False, "error": str(exc)}
        return self._read(lambda r: agent_writes.scan(r, owner=_req(p, "owner"), days=days))

    def read_eval_cards(self, p):
        from . import eval_cards
        try:
            limit = eval_cards.clamp_limit(p.get("limit"))
        except ValueError as exc:
            return 400, {"kind": "eval_cards", "executed": False, "error": str(exc)}
        return self._read(lambda r: eval_cards.list_cards(r, owner=_req(p, "owner"),
                                                          role=p.get("role"), limit=limit))

    def read_operation_status(self, p):
        from . import operation_receipts
        return self._read(lambda r: operation_receipts.status(r, owner=_req(p, "owner"),
            operation_id=_req(p, "operation_id")))

    def check_role_output(self, body):
        from vinc_mcp.tool_handlers import role_check
        owner = _req(body, "owner")
        read_roles, read_node_edges = self.read_roles, self.read_node_edges

        class _Here:
            def request(self, method, path, params=None, body=None, **_):
                read = read_node_edges if path == "/node-edges" else read_roles
                code, got = read(dict(params or {}))
                return got if isinstance(got, dict) else {"executed": False, "error": str(code)}

        _Here.owner = owner
        return 200, role_check(body.get("role"), body.get("output"), _Here(), owner=owner,
                               person_only_requests=body.get("person_only_requests"),
                               self_authored=body.get("self_authored"))

    def render_community_agent(self, body):
        from . import community_agents, packfile
        from vinc_mcp.roles import render_community_export
        snapshot, source = _req(body, "snapshot"), _req(body, "source")
        community_agents.validate(snapshot, source)
        return 200, render_community_export(snapshot, source, _req(body, "format"), pack_encoder=packfile.to_bytes)

    def inspect_community_pack(self, body):
        from . import community_agents
        return 200, community_agents.inspect_pack(_req(body, "pack"))

    def preview_community_agent(self, body):
        from . import community_agents
        try:
            return self._read(lambda r: community_agents.preview(r, owner=_req(body, "owner"),
                snapshot=_req(body, "snapshot"), source=_req(body, "source"), target_id=body.get("target_id")))
        except ValueError as exc:
            return 400, {"executed": False, "error": str(exc)}

    def import_community_agent(self, body):
        from . import community_agents, operation_receipts
        allowed = {"owner", "snapshot", "source", "mutation_id", "mode", "expected_target"}
        if set(body) - allowed:
            raise ValueError("invalid_agent_import_arguments")
        owner, mutation_id = _req(body, "owner"), _req(body, "mutation_id")
        snapshot, source = _req(body, "snapshot"), _req(body, "source")
        try:
            community_agents.validate_import(owner=owner, snapshot=snapshot, source=source,
                mode=body.get("mode", "separate"), expected_target=body.get("expected_target"))
        except ValueError as exc:
            return 400, {"executed": False, "error": str(exc)}
        arguments = {k: v for k, v in body.items() if k not in {"mutation_id", "owner"}}
        def apply():
            try:
                return community_agents.apply_import(self.store, owner=owner,
                    snapshot=snapshot, source=source, mode=body.get("mode", "separate"),
                    expected_target=body.get("expected_target"))
            except ValueError as exc:
                return {"executed": False, "error": str(exc)}
        res = self._receipted_job("community-agent-import", owner, mutation_id,
            lambda: operation_receipts.execute(self.store, owner=owner, operation="community-agent-import",
                arguments=arguments, operation_id=mutation_id, apply=apply))
        res.setdefault("durability", "graph_commit_only")
        return 200, res

    def read_community_agent_result(self, p):
        from . import community_agents
        durable = self._durable or self._conversion_durable
        try:
            return self._read(lambda r: community_agents.import_result(r, owner=_req(p, "owner"),
                mutation_id=_req(p, "mutation_id"), durability_root=durable.root if durable else None))
        except ValueError as exc:
            return 400, {"executed": False, "error": str(exc)}

    def _conversion_write_guard(self, job):
        if self.store is not None and topic_conversion_guard.guard_active(self.store) \
                and not job.kind.startswith("topic-conversion."):
            from . import topic_conversion as conversion
            conversion.check_write(self.store, conversion.request_owner.get(),
                                   conversion.request_payload.get())
            if job.kind == 'search.index':
                conversion.check_index_write(self.store)

    def invalidate_owner(self, owner) -> None:
        self._graph_results.clear_owner(owner)
        self._graph_reads.invalidate_owner(owner)
        getattr(self.store, "runtime_stamps", {}).pop(owner, None)
        self.changes.bump(owner)

    def write_topic_conversion(self, body):
        return topic_conversion_routes.write_topic_conversion(self, body)

    def _resume_bounded_conversion(self, action, args, expected, conventions_policy="retain",
                                   allow_new=False):
        return topic_conversion_routes.resume_bounded_conversion(self, action, args, expected,
                                                                 conventions_policy, allow_new)

    def close(self):
        if hasattr(self, "_conversion_jobs"):
            self._conversion_jobs.close()
        self._graph_reads.close()
        self._closing.set()
        self.jobs.shutdown(drain=True)
        if self.store is not None:
            from store.handoff import final_snapshot, mark_release_failed, mark_released
            state, tries = final_snapshot(lambda: self._maybe_snapshot(force=True, final=True),
                                          retryable=lambda st: "still running after" not in st)
            if state and state != "off":
                print(f"vinc: final snapshot — {state}" + (f" (attempt {tries})" if tries > 1 else ""),
                      file=sys.stderr, flush=True)
            released = "off"
            if state == "ok":
                released = mark_released()
            elif state and state.startswith("error"):
                released = mark_release_failed(state, attempts=tries,
                                               last_ok_age_s=self._snapshots.detail().get("age_s"))
            if released != "off":
                print(f"vinc: writer handoff — {released}", file=sys.stderr, flush=True)
            self.store.close()
            self.store = None

    def read_recall(self, p) -> tuple[int, dict]:
        return self._read(lambda r: _timed("recall", p, r, _omit_absent_rows(q.recall(
            p.get("query", ""), owner=p.get("owner"), domain=p.get("domain"),
            tenant=p.get("tenant"), workspace=p.get("workspace"),
            rank=p.get("rank", "recency"), tags=_csv(p.get("tags")),
            limit=_int(p.get("limit"), 10), store=r, debug=truthy(p.get("debug")),
            page=truthy(p.get("page")), cursor=p.get("cursor") or None))))

    def read_domains(self, p):
        return _projected("domains", p, self._read(lambda r: q.domains(
            owner=p.get("owner"), store=r, debug=truthy(p.get("debug")))))

    def read_topic_nodes(self, p):
        topic = p.get("topic")
        unfiled = truthy(p.get("unfiled"))
        if not unfiled and (not isinstance(topic, str) or not topic.strip()):
            return 400, {"kind": "topic_nodes", "executed": False, "topic": "", "rows": [],
                         "total": 0, "offset": 0, "truncated": False, "next_offset": None,
                         "error": "invalid_topic: topic is required unless unfiled is true"}
        try:
            raw_limit = p.get("limit")
            if isinstance(raw_limit, bool):
                raise ValueError
            limit = int(raw_limit) if raw_limit not in (None, "") else 100
        except (TypeError, ValueError):
            return 400, {"kind": "topic_nodes", "executed": False,
                         "error": "invalid_limit: expected an integer"}
        try:
            raw_offset = p.get("offset")
            if isinstance(raw_offset, bool):
                raise ValueError
            offset = int(raw_offset) if raw_offset not in (None, "") else 0
        except (TypeError, ValueError):
            return 400, {"kind": "topic_nodes", "executed": False,
                         "error": "invalid_offset: expected an integer"}
        kind = p.get("kind")
        if kind == "":
            kind = None
        code, res = self._read(lambda r: q.topic_nodes(
            topic, kind=kind, exact=truthy(p.get("exact")),
            owner=p.get("owner") or None, limit=limit, offset=offset,
            props=truthy(p.get("props")), unfiled=unfiled, store=r))
        if isinstance(res, dict) and str(res.get("error") or "").startswith(
                ("invalid_topic", "invalid_kind", "invalid_limit", "invalid_offset")):
            code = 400
        return code, res

    def read_tokens_export(self, p):
        topic = p.get("topic")
        if not isinstance(topic, str) or not topic.strip():
            return 400, {"kind": "tokens_export", "executed": False,
                         "error": "invalid_topic: topic is required"}
        from . import dtcg_export
        code, res = self._read(lambda r: dtcg_export.export_topic(
            topic, owner=p.get("owner") or None, store=r))
        if isinstance(res, dict) and str(res.get("error") or "").startswith("invalid_topic"):
            code = 400
        return code, res

    def read_situation(self, p):
        from .situation import situation
        owner = _req(p, "owner")
        return self._read(lambda r: situation(owner=owner, store=r))

    def read_starter_offer(self, p):
        from . import starter_offer
        owner = _req(p, "owner")
        return self._read(lambda r: starter_offer.read(r, owner))

    def read_owner_stats(self, p):
        return self._read(lambda r: q.owner_stats(store=r))

    def read_learner(self, p):
        return self._read(lambda r: q.learner_model(owner=_req(p, "owner"), store=r))

    def read_graph(self, p, *, wire=False):
        owner = _req(p, "owner")
        stage = p.get("stage")
        if stage in ("preview", "complete", "cancel"):
            scope = json.dumps({k: v for k, v in p.items() if k not in ("stage", "snapshot")},
                               sort_keys=True, separators=(",", ":"))
        if stage == "complete":
            return self._graph_reads.finish(owner, scope, p.get("snapshot") or "", wire=wire)
        if stage == "cancel":
            return self._graph_reads.cancel(owner, scope, p.get("snapshot") or "")
        if (stage == "preview" and not p.get("seed") and not p.get("review_mirror")
                and not p.get("max_nodes") and (p.get("layout") or "radial") in ("hub", "radial")):
            def produce(publish, control):
                def read(r):
                    snapshot = getattr(r, "graph_snapshot_scope", None)
                    if not callable(snapshot):
                        return self._query_graph(p, r)
                    with snapshot(control):
                        preview = q.graph_preview(owner=owner, domains=_domains(p.get("domains"))
                            or ([p["domain"]] if p.get("domain") else None),
                            layout=p.get("layout") or "radial", cone=_float(p.get("cone"), 1.0),
                            basis=p.get("basis") or q.BASIS_RECORDED, store=r)
                        control.check()
                        publish(preview)
                        result = self._query_graph(p, r)
                        control.check()
                        return result
                return self._read(read)
            response = self._graph_reads.start(owner, scope, produce, wire=wire)
            if response is not None:
                return response
        return _projected("graph", p, self._read(lambda r: self._query_graph(p, r)))

    def read_graph_roots(self, p):
        _req(p, "owner")
        return 200, {"executed": True, "state": "off"}

    def _query_graph(self, p, r):
        key = _graph_cache_key(p)
        want = truthy(p.get("marker"))
        owner = _req(p, "owner") if (key or want) else None
        marker = self.changes.read(owner) if (key or want) else None
        if key:
            hit = self._graph_results.get(owner, key, marker)
            if hit is not None:
                found = json.loads(hit)
                if want and isinstance(found, dict):
                    found["marker"] = marker
                return found
        result = self._compute_graph(p, r)
        if want and isinstance(result, dict) and result.get("executed") is True:
            result["marker"] = marker
        if key and isinstance(result, dict) and result.get("executed") is True:
            try:
                self._graph_results.put(owner, key, marker,
                                        json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            except (TypeError, ValueError):
                pass
        return result

    def _compute_graph(self, p, r):
        from .mirror_provenance import graph_with_mirror_review
        return _timed("graph", p, r, graph_with_mirror_review(owner=_req(p, "owner"),
                                            domain=p.get("domain"), seed=p.get("seed"),
                                            domains=_domains(p.get("domains")),
                                            depth=_int(p.get("depth"), 2),
                                            layout=p.get("layout") or "radial",
                                            cone=_float(p.get("cone"), 1.0),
                                            basis=p.get("basis") or q.BASIS_RECORDED,
                                            max_nodes=_int(p.get("max_nodes"), 0) or None,
                                            select=p.get("select") or "layers",
                                            review_mirror=p.get("review_mirror", False),
                                            store=r, **_type_read_args(p)), seed=p.get("seed"))

    def read_view(self, p):
        return self._read(lambda r: q.view_l0(owner=_req(p, "owner"), store=r))

    def read_ledger(self, p):
        return self._read(lambda r: q.ledger(owner=_req(p, "owner"),
                                             domain=p.get("domain"),
                                             seed=p.get("seed"),
                                             depth=_int(p.get("depth"), 2),
                                             by=p.get("by") or "domain", store=r))

    def read_promote(self, p):
        return self._read(lambda r: q.promote_candidates(
            owner=_req(p, "owner"), min_access=_int(p.get("min_access"), 3), store=r))

    def read_suggest(self, p):
        return self._read(lambda r: q.suggest_ties(
            owner=_req(p, "owner"), node=_req(p, "node"),
            limit=_int(p.get("limit"), 5), store=r))

    def read_coupling(self, p):
        return self._read(lambda r: q.coupling(owner=_req(p, "owner"),
                                               a=_req(p, "a"), b=_req(p, "b"), store=r))

    def read_neighbors(self, p):
        return self._read(lambda r: _timed("neighbors", p, r, q.neighbors(
            _req(p, "node"), owner=_req(p, "owner"),
            limit=_int(p.get("limit"), 50), store=r,
            as_of_scope=_as_of_scope(p, r), **_type_read_args(p)), seed=p.get("node")))

    def read_node_edges(self, p):
        nodes = p.get("nodes")
        if isinstance(nodes, str):
            try:
                nodes = json.loads(nodes)
            except ValueError:
                return 400, {"executed": False, "error": "invalid nodes JSON array"}
        return self._read(lambda r: q.node_edges(
            p.get("node"), nodes=nodes, owner=_req(p, "owner"),
            type=p.get("type"), dir=p.get("dir", "both"),
            limit=_int(p.get("limit"), 500), offset=_int(p.get("offset"), 0),
            store=r, **_type_read_args(p)))

    def read_roles(self, p):
        from .roles import read, read_many
        if p.get("roles") is not None:
            return self._read(lambda r: read_many(str(p["roles"]).split(","), owner=_req(p, "owner"), store=r,
                                                  detail=p.get("detail") == "procedures"))
        from .roles import clamp_limit
        try:
            limit = clamp_limit(p.get("limit"))
            offset = int(p.get("offset", 0))
        except (TypeError, ValueError):
            return 400, {"executed": False, "error": "invalid role pagination"}
        return self._read(lambda r: read(p.get("role"), owner=_req(p, "owner"), store=r,
            limit=limit, offset=offset,
            roster=p.get("roster") == "1", detail=p.get("detail") == "procedures"))

    def _read_part(self, kind, p):
        from .procedures import clamp_limit, read
        try:
            limit = clamp_limit(p.get("limit"))
            offset = int(p.get("offset", 0))
        except (TypeError, ValueError):
            return 400, {"executed": False, "error": f"invalid {kind} pagination"}
        return self._read(lambda r: read(kind, p.get(kind), owner=_req(p, "owner"), store=r,
                                         limit=limit, offset=offset))

    def read_procedures(self, p):
        return self._read_part("procedure", p)

    def read_policies(self, p):
        return self._read_part("policy", p)

    def read_role_hosts(self, p):
        from .roles import hosts
        return self._read(lambda r: hosts(p.get("host") or None, owner=_req(p, "owner"), store=r))

    def read_role_rules(self, p):
        from .roles import rules
        return self._read(lambda r: rules(p.get("role") or None, owner=_req(p, "owner"),
                                          host=p.get("host") or None, store=r))

    def read_role_export(self, p):
        from . import packfile
        from .roles import hosts, read
        from vinc_mcp import host_adapters
        from vinc_mcp.roles import render_role_export
        from vinc_mcp.roles import render_team_export
        owner = _req(p, "owner")
        fmt = p.get("format") or "skill"
        if p.get("roles") is not None:
            names = [n.strip() for n in str(p["roles"]).split(",") if n.strip()]
            if fmt not in ("grokbot", "agents-md-router") or not 0 < len(names) <= 32:
                return 200, {"kind": "role_export", "executed": False, "error": "invalid_team_export",
                             "note": "roles takes 1 to 32 comma separated roles, with format grokbot or agents-md-router"}
            gots = []
            for name in names:
                code, got = self._read(lambda r, n=name: read(n, owner=owner, store=r))
                if code != 200:
                    return code, got
                gots.append(got)
            roster = self._router_roster(owner) if fmt == "agents-md-router" else self._roster(owner)
            return 200, render_team_export(gots, owner=owner, format=fmt, roster=roster)
        code, got = self._read(lambda r: read(_req(p, "role"), owner=owner, store=r))
        if code != 200:
            return code, got
        host = host_adapters.FORMAT_HOSTS.get(fmt)
        adapter = None
        if host:
            hcode, held = self._read(lambda r: hosts(host, owner=owner, store=r))
            if hcode == 200 and held.get("found") and held.get("hosts"):
                adapter = held["hosts"][0]
        roster = (self._router_roster(owner) if fmt == "agents-md-router" and got.get("found")
                  else self._roster(owner) if fmt == "grokbot" and got.get("found") else None)
        return 200, render_role_export(got, fmt, owner=owner, pack_encoder=packfile.to_bytes,
                                       vinc_servers=p.get("vinc_servers") or None, adapter=adapter,
                                       roster=roster)

    def _roster(self, owner):
        from .roles import titles
        code, got = self._read(lambda r: titles(owner=owner, store=r))
        return got if code == 200 and isinstance(got, list) else []

    def _router_roster(self, owner):
        from .roles import read
        out, offset = [], 0
        while True:
            code, got = self._read(lambda r, off=offset: read(None, owner=owner, store=r, limit=1000, offset=off))
            if code != 200 or not isinstance(got, dict) or not got.get("executed"):
                return out
            out.extend(got.get("roles") or [])
            nxt = got.get("next_offset")
            if not nxt or type(nxt) is not int or nxt <= offset:
                return out
            offset = nxt

    def read_path(self, p):
        return self._read(lambda r: _timed("path", p, r, q.shortest_path(
            _req(p, "a"), _req(p, "b"), max_depth=_int(p.get("max_depth"), 6),
            owner=_req(p, "owner"), weight=p.get("weight") or q.WEIGHT_HOPS, store=r,
            **_type_read_args(p))))

    def read_merge_candidates(self, p):
        return self._read(lambda r: q.suggest_merge_candidates(
            owner=_req(p, "owner"), min_score=float(p.get("min_score") or 0.6),
            limit=_int(p.get("limit"), 20),
            include_structural=truthy(p.get("include_structural")), store=r))

    def read_merge_rejections(self, p):
        return self._read(lambda r: q.list_merge_rejections(owner=_req(p, "owner"), store=r))

    def read_diagnose(self, p):
        kind = (p.get("kind") or "components").lower()
        owner = _req(p, "owner")
        if kind == "domain_roots":
            return self._read(lambda r: q.domain_root_diagnosis(
                owner=owner, store=r, member_limit=_int(p.get("member_limit"), 0) or None))
        if kind == "axioms":
            return self._read(lambda r: q.axiom_diagnosis(
                owner=owner, store=r, member_limit=_int(p.get("member_limit"), 0) or None,
                as_of=p.get("as_of") or None))
        if kind == "community_context":
            return self._read(lambda r: q.community_context(
                owner=owner, node=_req(p, "node"), store=r,
                member_limit=_int(p.get("member_limit"), 0) or None))
        if kind == "claims":
            return self._read(lambda r: q.claim_diagnosis(
                owner=owner, store=r, limit=_int(p.get("member_limit"), 0) or None))
        if kind == "communities":
            return self._read(lambda r: q.communities(
                owner=owner, store=r, member_limit=_int(p.get("member_limit"), 0) or None))
        if kind == "type_reasoning":
            return 200, self._reasoning_jobs().report(owner)
        if kind == "entities":
            return self._read(lambda r: q.entity_list(
                owner=owner, store=r, limit=_int(p.get("member_limit"), 0) or None,
                cursor=p.get("cursor") or None))
        if kind != "components":
            return 400, {"executed": False,
                         "note": f"unknown diagnose kind: {kind}",
                         "kinds": ["components", "communities", "community_context",
                                   "claims", "domain_roots", "axioms", "type_reasoning",
                                   "entities"]}
        return self._read(lambda r: q.component_diagnosis(
            owner=owner, store=r, member_limit=_int(p.get("member_limit"), 0) or None))

    def read_decide_paths(self, p):
        paths = p.get("paths")
        if isinstance(paths, str):
            try:
                paths = json.loads(paths)
            except ValueError:
                return 400, {"kind": "decide_paths", "executed": False,
                             "error": "invalid paths: expected a JSON array of repo:path strings"}
        return self._read(lambda r: q.decide_paths(
            paths, owner=_req(p, "owner"), store=r,
            limit=_int(p.get("member_limit"), 0) or None))

    def read_share(self, p):
        return self._read(lambda r: share.build_share_pack(
            owner=_req(p, "owner"), domain=p.get("domain"), tags=_csv(p.get("tags")),
            seed=p.get("seed"), ids=_csv(p.get("ids")), depth=_int(p.get("depth"), 2),
            include_records=not p.get("no_records"), store=r,
            doc_refs=True))

    def read_search(self, p):
        filters = {k: v for k, v in
                   (("layer", p.get("layer")), ("doc_id", p.get("doc"))) if v}
        query = _req(p, "query")
        qvec, vnote = self._query_embedding(query)
        qcol = _ENCODER_RESPONSE_COLBERT.get() if qvec is not None else ""
        code, res = self._read(lambda r: _timed("search", p, r, q.search(
            query, query_embedding=qvec, query_colbert=qcol or None,
            query_runtime=(_ENCODER_RESPONSE_RUNTIME.get() if qvec is not None else None),
            query_model=(_ENCODER_RESPONSE_MODEL.get() if qvec is not None else None),
            top_k=_int(p.get("top_k"), 5), filters=filters or None,
            cursor=p.get("cursor") or None, detail=p.get("detail") or "summary",
            historical=truthy(p.get("historical")), as_of=p.get("as_of") or None,
            mode=p.get("mode") or None, known_at=p.get("known_at") or None,
            owner=p.get("owner") or None, store=r, **_type_read_args(p, as_of=False),
            **({"kinds": p["kinds"]} if p.get("kinds") else {}))))
        if isinstance(res, dict) and str(res.get("error") or "").startswith(
                ("invalid_cursor", "stale_cursor", "invalid_as_of", "invalid_time_scope", "invalid_temporal_mode",
                 "invalid_kinds")):
            code = 400
        if vnote and isinstance(res, dict):
            res["vector_note"] = vnote
            if self.encoder.migration_pending:
                res["embed_migration"] = {"pending": self.encoder.migration_pending}
            from store import arm_errors
            kind = ("embed_state_unavailable" if vnote.startswith("embed_state_unavailable")
                    else "embed_model_mismatch" if "differs from the stored vectors' model" in vnote
                    else "embed_migration" if "migration in progress" in vnote
                    else "vector_encode_failed")
            entries = res.setdefault("degraded_arms", [])
            arm_errors.record_degraded(entries, arm="vector", error=kind, detail=vnote,
                                       owner=p.get("owner") or None)
        if isinstance(res, dict):
            search_temporal.drop_flat(res)
        return code, res

    def _embed_migrating(self) -> str:
        return self.encoder.embed_migrating()

    def _query_embedding(self, text: str):
        return self.encoder.query_embedding(text)

    def _encode_query(self, url: str, text: str, timeout: float):
        return self.encoder.encode_query(url, text, timeout)

    def _claim_cold_retry(self) -> bool:
        return self.encoder.claim_cold_retry()


    def read_decide(self, p):
        return self._read(lambda r: q.decide(_req(p, "topic"),
                                             depth=_int(p.get("depth"), 2),
                                             owner=p.get("owner") or None, store=r))

    def read_plan(self, kind, p):
        if kind == "recall":
            return 200, q.recall_plan(p.get("query", "")).to_dict()
        if kind == "decide":
            return 200, q.decide_plan(p.get("topic", "")).to_dict()
        if kind == "search":
            import inspect
            from vinc_rag import retrieval as _r
            node_k = inspect.signature(_r.rrf_fuse).parameters["k"].default
            return 200, {"kind": "search", "arms": ["fulltext(BM25)", "vector(주입 시)"],
                         "fusion": f"RRF(k={_r.CHUNK_RRF_K})",
                         "keyword_gate": {
                             "threshold": _r.KEYWORD_GATE, "rows": _r.GATE_TOP,
                             "note": "drops the keyword list from fusion when the vector arm "
                                     "returned rows and the best of the top keyword rows "
                                     "covers less of the query than the threshold"},
                         "node_arms": ["title", "graph", "semantic"],
                         "node_fusion": f"RRF(k={node_k})",
                         "note": "store 메서드 경유 — 단일 Cypher 아님"}
        return 400, {"error": f"unknown plan kind: {kind}"}

    def write_pin(self, body):
        ep = _req(body, "episode")
        owner = body.get("owner") or None
        res = self.jobs.run_sync("pin", lambda: pref.pin(
            ep, pinned=not bool(body.get("off")), owner=owner, store=self.store))
        return 200, res

    def write_tag(self, body):
        ep = _req(body, "episode")
        owner = body.get("owner") or None
        tags = body.get("tags") or []
        if isinstance(tags, str):
            tags = _csv(tags) or []
        res = self.jobs.run_sync("tag",
                                 lambda: pref.tag(ep, list(tags), owner=owner, store=self.store))
        return 200, res

    def write_touch(self, body):
        ep = _req(body, "episode")
        owner = body.get("owner") or None
        res = self.jobs.run_sync("touch", lambda: pref.touch(
            ep, now=body.get("now"), owner=owner, store=self.store))
        return 200, res

    def write_activate(self, body):
        return self._read(lambda r: act.activate(
            body.get("query", ""), owner=_req(body, "owner"), domain=body.get("domain"),
            tenant=body.get("tenant"), workspace=body.get("workspace"),
            rank=body.get("rank", "preference"), tags=body.get("tags"),
            limit=_int(body.get("limit"), 20), include_model=not bool(body.get("no_model")),
            generated_at=body.get("now"), out_dir=body.get("out"), store=r))

    def _ingest_pack(self, body):
        from . import import_plan, operation_receipts
        owner = _req(body, "owner")
        cap = _pop_max_domains(body)
        try:
            mode, replace_ids = import_plan.pack_mode(body)
        except import_plan.ImportRequestError as exc:
            return 400, {"executed": False, "error": str(exc)}
        pack = body.get("pack") or {}

        def apply():
            return share.import_share_pack(pack, owner=owner, store=self.store, max_domains=cap,
                                           mode=mode, replace_ids=replace_ids, landed=True)
        if "operation_id" not in body:
            return 200, self.jobs.run_sync("ingest:pack", apply)
        arguments = {"import_mode": mode, "replace_ids": replace_ids,
                     "pack_sha256": import_plan.digest(pack)}
        res = self._receipted_job("ingest:pack", owner, body["operation_id"],
                                  lambda: operation_receipts.execute(
                                      self.store, owner=owner, operation="ingest:pack",
                                      arguments=arguments, operation_id=body["operation_id"],
                                      apply=apply))
        res.setdefault("durability", "graph_commit_only")
        return 200, res

    def _fragment_import(self, body, cap):
        from . import import_plan
        mode, replace_ids = import_plan.pack_mode(body)
        fragment = {k: v for k, v in body.items() if k not in ("import_mode", "replace_ids")}
        owner = (fragment.get("owner") or "").strip() or frag.DEFAULT_OWNER
        planned = import_plan.classify(self.store, fragment, owner=owner,
                                       owner_explicit=bool((body.get("owner") or "").strip()),
                                       authored=True)
        nodes, edges = import_plan.select(planned, mode=mode, replace_ids=replace_ids)
        fragment = {**fragment, "nodes": nodes, "edges": edges}
        res = frag.merge_fragment(fragment, store=self.store,
                                  max_domains=cap, read_back=True, authored=True, arrival="person")
        res["import_mode"] = mode
        if res.get("executed") is True and not res.get("error"):
            res["landed"] = import_plan.landed(planned, mode=mode, replace_ids=replace_ids)
        return res

    def write_ingest(self, body):
        cap = _pop_max_domains(body)
        if "import_mode" in body or "replace_ids" in body:
            from . import import_plan
            try:
                import_plan.pack_mode(body)
            except import_plan.ImportRequestError as exc:
                return 400, {"executed": False, "error": str(exc)}
            res = self._run_mutation("ingest:fragment", body,
                                     lambda: self._fragment_import(body, cap))
            return _write_status(res), res
        res = self._run_mutation("ingest:fragment", body,
                                 lambda: frag.merge_fragment(body, store=self.store,
                                                             max_domains=cap,
                                                             read_back=True, authored=True, arrival="person"))
        return _write_status(res), res

    def _rows_type(self, req, owner):
        from store import entity_types

        from . import node_schema, space_policy, type_contract, type_repair
        name = str(req["map"].get("type") or "").strip()
        names = [name] if name else []
        for n in req["map"].get("fragment", {}).get("nodes", []):
            kind = str(n.get("type") or "").strip()
            if kind and kind not in node_schema.NODE_MAP:
                sent = n.get("types") if isinstance(n.get("types"), list) else []
                names += [t for t in entity_types.members(sent, kind) if t not in names]
        rels = []
        for e in req["map"].get("fragment", {}).get("edges", []):
            rel = type_contract.open_relation(e)
            if rel and rel not in rels:
                rels.append(rel)
        if not names and not rels:
            return {}
        owner = (owner or "").strip() or frag.DEFAULT_OWNER
        got = {t: type_contract.standing(self.store, owner, t) for t in names}
        bad = [t for t in names if not got[t]["ratified"]]
        for rel in rels:
            seen = type_contract.standing(self.store, owner, rel, relation=True)
            if not seen["ratified"] and rel not in bad:
                bad.append(rel)
        out = {"type": {"name": name, **got[name]}} if name else {}
        if name and not got[name]["ratified"] and req["map"].get("align") == "strict" and got[name]["nearest"]:
            return {"executed": False, "error": "type_not_aligned", **out,
                    "repairs": [type_repair.make("type_not_aligned", "retype", [type_contract.type_id(name)],
                                                 nearest=got[name]["nearest"])],
                    "note": f"type {name!r} is not ratified and is close to {', '.join(got[name]['nearest'])}; "
                            "send one of those, or align suggest to write it as a new type"}
        return {**out, **({"unratified": bad} if bad else {})}

    def write_ingest_rows(self, body):
        from . import row_ingest
        cap = _pop_max_domains(body)
        try:
            req = row_ingest.request(body)
            converted = row_ingest.convert(req)
        except row_ingest.Refusal as refusal:
            return 200, {"kind": "ingest:rows", **refusal.body}
        report = converted["rows"]
        if report["rejected_count"] and (req["on_bad_row"] == "refuse" or not report["written"]):
            return 200, {"kind": "ingest:rows", **row_ingest.refused(report),
                         **({"dry_run": True} if req.get("dry_run") else {})}
        fragment = converted["fragment"]
        typed = self._rows_type(req, body.get("owner"))
        if typed.get("error"):
            return 200, {"kind": "ingest:rows", **typed, **({"dry_run": True} if req.get("dry_run") else {})}
        if req.pop("dry_run", False):
            return 200, {"kind": "ingest:rows", "executed": True, "dry_run": True, "rows": report,
                         "would_write": {"nodes": len(fragment["nodes"]), "edges": len(fragment["edges"])},
                         "sample": fragment["nodes"][:row_ingest.SAMPLE_NODES], **typed}
        args = {"owner": body.get("owner"), **req}
        if "operation_id" in body:
            args["operation_id"] = body["operation_id"]
        write = {"owner": args["owner"], **fragment,
                 **{k: req[k] for k in ("create_only", "review_claims") if k in req}}
        res = self._run_mutation("ingest:rows", args,
                                 lambda: frag.merge_fragment(write, store=self.store,
                                                             max_domains=cap, read_back=True,
                                                             authored=True, arrival="person"))
        if not res.get("error"):
            res["rows"] = report
            if typed.get("type"):
                res["type"] = typed["type"]
            if report["rejected_count"]:
                res["partial"] = True
        return _write_status(res), res

    def write_ingest_tokens(self, body):
        from . import dtcg, dtcg_import
        cap = _pop_max_domains(body)
        try:
            req = dtcg_import.request(body)
            converted = dtcg_import.convert(req)
        except dtcg_import.Refusal as refusal:
            return 200, {"kind": dtcg_import.KIND, **refusal.body}
        except dtcg.DtcgError as exc:
            return 200, {"kind": dtcg_import.KIND, **exc.body()}
        owner = (body.get("owner") or "").strip() or frag.DEFAULT_OWNER

        def answer(run):
            try:
                return run()
            except dtcg_import.Refusal as refusal:
                return {"kind": dtcg_import.KIND, **refusal.body}
            except dtcg.DtcgError as exc:
                return {"kind": dtcg_import.KIND, **exc.body()}

        if req["dry_run"]:
            code, res = self._read(lambda r: answer(lambda: dtcg_import.preview(r, req, converted, owner)))
            return code, ({**res, "dry_run": True} if res.get("executed") is False else res)
        args = {"owner": body.get("owner"), **dtcg_import.receipt_arguments(req)}
        if "operation_id" in body:
            args["operation_id"] = body["operation_id"]
        res = self._run_mutation(dtcg_import.KIND, args, lambda: answer(lambda: dtcg_import.apply(
            self.store, req, converted, owner=owner, owner_arg=body.get("owner"), max_domains=cap)))
        res.setdefault("kind", dtcg_import.KIND)
        return 200, res

    def read_import_preview(self, body):
        from . import import_plan
        owner = body.get("owner")
        if not isinstance(owner, str) or not owner.strip():
            return 400, {"executed": False, "error": "missing field: owner"}
        cap = _pop_max_domains(body)
        return self._read(lambda r: import_plan.preview(r, body, owner=owner.strip(),
                                                        max_domains=cap))

    def write_import_folder_preview(self, body):
        from . import folder_import
        return folder_import.preview_folder(self, body)

    def submit_import_folder_apply(self, body):
        from . import folder_import
        return folder_import.apply_folder(self, body)

    def write_import_graph(self, body):
        from . import folder_import
        cap = _pop_max_domains(body)
        return folder_import.import_graph(self, body, max_domains=cap)

    def write_connect_start(self, body):
        return self.connect_mailbox.start()

    def connect_callback(self, body, origin):
        return self.connect_mailbox.callback(body, origin)

    def read_connect_status(self, p):
        return self.connect_mailbox.status(_req(p, "state"))

    def write_delete(self, body):
        node = _req(body, "node")
        owner = body.get("owner") or None
        preview = body.get("dry_run", False)
        if type(preview) is not bool:
            raise ValueError("dry_run must be a boolean")
        stray = body.get("stray_type")
        if stray is not None and not isinstance(stray, str):
            raise ValueError("stray_type must be a string")
        if preview and not owner:
            return 200, q.delete_node(node, owner=owner, store=self.store, dry_run=True,
                                      stray_type=stray)
        res = self._run_mutation("delete", body,
                                 lambda: q.delete_node(node, owner=owner, store=self.store,
                                                       stray_type=stray))
        return 200, res

    def write_delete_edge(self, body):
        src, dst = _req(body, "from"), _req(body, "to")
        etype = _req(body, "type")
        owner = body.get("owner") or None
        subtype = body.get("subtype") or None
        res = self._run_mutation("delete_edge", body,
                                 lambda: q.delete_edge(src, etype, dst, owner=owner,
                                                       subtype=subtype, store=self.store))
        return 200, res

    def write_merge(self, body):
        keep, drop = _req(body, "keep"), _req(body, "drop")
        owner = body.get("owner") or None
        res = self._run_mutation("merge_nodes", body,
                                 lambda: q.merge_nodes(keep, drop, owner=owner, store=self.store))
        return 200, res

    def write_merge_reject(self, body):
        a, b = _req(body, "a"), _req(body, "b")
        owner = body.get("owner") or ""
        res = self._run_mutation("merge_reject", body, lambda: q.reject_merge_pair(
            owner=owner, a_id=a, b_id=b, note=body.get("note") or "",
            undo=bool(body.get("undo")), store=self.store))
        return 200, res

    def read_doc(self, p):
        return self._read(lambda r: docstore.get_doc(r, _req(p, "id"),
                                                     owner=p.get("owner") or None))

    def read_node(self, p):
        return self._read(lambda r: q.node(
            _req(p, "node_id"), owner=_req(p, "owner"), store=r))

    def read_node_context(self, p):
        return self._read(lambda r: q.node_context(
            owner=_req(p, "owner"), node=_req(p, "node"),
            limit=_int(p.get("limit"), 4),
            with_evidence=truthy(p.get("evidence")),
            links_offset=_int(p.get("links_offset"), 0),
            sources_offset=_int(p.get("sources_offset"), 0), store=r))

    def read_brief(self, p):
        query = _req(p, "query")
        qvec, vnote = ((None, "") if q.brief_reads_by_id(query)
                       else self._query_embedding(query))
        qcol = _ENCODER_RESPONSE_COLBERT.get() if qvec is not None else ""
        code, res = self._read(lambda r: _timed("brief", p, r, q.brief(
            query, owner=_req(p, "owner"), query_embedding=qvec, query_colbert=qcol or None,
            query_runtime=(_ENCODER_RESPONSE_RUNTIME.get() if qvec is not None else None),
            query_model=(_ENCODER_RESPONSE_MODEL.get() if qvec is not None else None),
            max_excerpts=_int(p.get("max_excerpts"), 3),
            historical=truthy(p.get("historical")), as_of=p.get("as_of") or None,
            mode=p.get("mode") or None, known_at=p.get("known_at") or None, store=r,
            **_type_read_args(p, as_of=False), **({"kinds": p["kinds"]} if p.get("kinds") else {}))))
        if isinstance(res, dict) and str(res.get("error") or "").startswith(
                ("invalid_as_of", "invalid_time_scope", "invalid_temporal_mode", "invalid_kinds")):
            code = 400
        if vnote and isinstance(res, dict):
            res["vector_note"] = vnote
            from store import arm_errors
            kind = ("embed_state_unavailable" if vnote.startswith("embed_state_unavailable")
                    else "embed_model_mismatch" if "differs from the stored vectors' model" in vnote
                    else "embed_migration" if "migration in progress" in vnote
                    else "vector_encode_failed")
            entries = res.setdefault("degraded_arms", [])
            arm_errors.record_degraded(entries, arm="vector", error=kind, detail=vnote,
                                       owner=p.get("owner") or None)
        return code, res

    def read_doc_highlights(self, p):
        return self._read(lambda r: docstore.doc_highlights(
            r, _req(p, "doc_id"), _req(p, "concept_id"),
            owner=p.get("owner") or None))

    def read_doc_context(self, p):
        return self._read(lambda r: docstore.doc_context(
            r, _req(p, "doc_id"), owner=p.get("owner") or None))

    def read_edge_context(self, p):
        return self._read(lambda r: q.edge_context(
            owner=_req(p, "owner"), src=_req(p, "src"), dst=_req(p, "dst"),
            etype=_req(p, "type"), store=r))

    def read_ledger_drilldown(self, p):
        return self._read(lambda r: q.ledger_drilldown(
            owner=_req(p, "owner"), domain=p.get("domain") or "", mark=_req(p, "mark"),
            seed=p.get("seed") or None, depth=_int(p.get("depth"), 2),
            subtree=str(p.get("subtree") or "").lower() in ("1", "true"), store=r))

    def read_docs_in_range(self, p):
        return self._read(lambda r: q.docs_in_range(
            owner=_req(p, "owner"), start=_req(p, "start"), end=_req(p, "end"),
            domain=p.get("domain") or None, limit=_int(p.get("limit"), 200),
            basis=p.get("basis") or q.BASIS_RECORDED, store=r))

    def read_docs(self, p):
        lim = _int(p.get("limit"), 0) or None

        def _list(r):
            try:
                return docstore.list_docs(
                    r, owner=p.get("owner") or None, limit=lim,
                    cursor=p.get("cursor") or None,
                    detail=(p.get("detail") or "full"), title=p.get("title"))
            except ValueError as exc:
                if not str(exc).startswith("invalid_cursor"):
                    raise
                return {"kind": "doc.list", "executed": False, "docs": [], "count": 0,
                        "error": str(exc), "note": str(exc)}

        return self._read(_list)

    def read_changes(self, p):
        return 200, {"executed": True, "marker": self.changes.read(p.get("owner"))}

    def read_write_waits(self, p):
        return 200, {"executed": True, **WRITE_WAITS.snapshot()}

    def note_write(self, path: str, owner, code: int, obj) -> None:
        if code >= 400 or not changes.counts(path):
            return
        owner = owner if isinstance(owner, str) and owner else None
        if code == 202 and isinstance(obj, dict) and obj.get("job_id"):
            pred = changes.sync_brought_something if path == "/sync" else None
            job = self.jobs.get(str(obj["job_id"]))
            self.changes.bump_when_done(owner, job if isinstance(job, Job) else None, pred)
            return
        self.changes.bump(owner)

    def read_conventions(self, p):
        owner = p.get("owner") or None
        lang = p.get("lang") or None
        topic = p.get("topic") if isinstance(p.get("topic"), str) else ""
        topic = " ".join(topic.split()) if topic else ""

        def _run(r):
            out = _conventions(r)
            if topic and out.get("executed"):
                from . import space_policy, space_profile
                found = space_profile.match(space_policy.fresh(r, owner).profiles if owner else (), topic)
                out = {**out, "text": space_profile.with_section(out["text"], found, topic),
                       "topic": topic, "profile": found.id if found else ""}
            return out

        def _conventions(r):
            doc_id = docstore.resolve_conventions_doc_id(r, owner)
            got = docstore.get_doc(r, doc_id, owner=owner)
            if got.get("executed") and (got.get("text") or "").strip():
                roles_default = not any(graphmd._is_heading(ln, "roles")
                                        for ln in got["text"].splitlines())
                fresh = graphmd.build(r, owner=owner,
                                      existing=got["text"], restamp=False)
                text = fresh["text"] if fresh.get("executed") else got["text"]
                text = graphmd.in_language(got["text"], r, owner=owner, lang=lang,
                                           facts=fresh.get("facts") if fresh.get("executed") else None) or text
                text, _inserted = graphmd.with_schema_sections(text)
                return {"kind": "conventions", "executed": True, "source": "doc",
                        "owner": owner or "", "scope": _owner_scope(owner),
                        "doc_id": doc_id, "text": text,
                        "generated_recomputed": bool(fresh.get("executed")),
                        "roles_section": "default" if roles_default else "own",
                        "schema_sections": "generated",
                        "updated_at": got.get("updated_at") or "",
                        **({"template": fresh["template"]} if fresh.get("template") else {})}
            built = graphmd.build(r, owner=owner, lang=lang,
                                  day=_dt.date.today().isoformat())
            return {"kind": "conventions", "executed": True, "source": "default",
                    "owner": owner or "", "scope": _owner_scope(owner),
                    "missing": True, "doc_id": doc_id,
                    "text": built.get("text") or ""}
        return self._read(_run)

    def read_templates(self, p):
        from . import space_templates
        return 200, {"kind": "templates", "executed": True, "default": space_templates.GENERAL,
                     "templates": space_templates.listing()}

    def write_template_apply(self, body):
        from .space_templates import apply as template_apply
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required"}
        template = body.get("template")
        if not isinstance(template, str) or not template.strip():
            return 400, {"executed": False, "error": "invalid_template_request"}

        def _apply():
            try:
                return template_apply.apply(self.store, owner=owner, template=template.strip(),
                                            lang=body.get("lang") or None,
                                            day=_dt.date.today().isoformat())
            except template_apply.TemplateRefusal as exc:
                return {"kind": "template.apply", "executed": False, "error": str(exc)}
        res = self.jobs.run_sync("template.apply", _apply)
        refused = res.get("error") == "unknown_template"
        return (400 if refused else 200), res

    def read_nav_tree(self, p):
        return self._read(lambda r: q.nav_tree(
            owner=_req(p, "owner"), nodes=truthy(p.get("nodes")),
            kind=p.get("kind"), domain=p.get("domain"),
            domains=_domains(p.get("domains")), store=r))

    def write_doc_put(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 정본은 무소유로 두지 않는다(SEC-1)"}
        text = body.get("text")
        if not isinstance(text, str):
            return 400, {"executed": False, "error": "text must be a string"}
        empty_title = body.get("title") is not None and not str(body["title"]).strip()
        if not body.get("id") and empty_title:
            return 400, {"executed": False, "error": "title must not be empty"}
        ctime = body.get("content_time")
        btitle = body.get("title")
        if "expected_content_hash" in body and not isinstance(body["expected_content_hash"], str):
            return 400, {"executed": False, "error": "invalid_expected_content_hash"}

        def _put():
            if empty_title:
                meta = docstore._meta(self.store, body.get("id"), owner=owner)
                if not meta or meta.get("owner_id") != owner:
                    return {"executed": False, "error": "title must not be empty"}
            return docstore.put_doc(
                self.store, owner=owner, text=text,
                doc_id=body.get("id") or None,
                title=None if btitle is None else str(btitle),
                origin=body.get("origin"),
                content_time=None if ctime is None else str(ctime),
                topic=body.get("topic") or None,
                expected_content_hash=body.get("expected_content_hash"),
                create_only=body.get("create_only", False), mirror=True, rules=True,
                **{k: str(body[k]) for k in ("valid_from", "valid_until", "superseded_by")
                   if body.get(k) is not None})
        res = self._run_mutation("doc.put", body, _put)
        self._doc_shape_warnings(owner, body.get("id"), res, body.get("topic"))
        return (400 if res.get("error") == "title must not be empty" else 200), res

    def _doc_shape_warnings(self, owner, doc_id, res, topic=None):
        if not (doc_id and isinstance(res, dict) and res.get("executed") and res.get("created")):
            return res
        try:
            from engines import domain_hierarchy
            from . import space_policy, space_profile, space_shape, write_hints
            if str(owner).lower().startswith("community:"):
                return res
            lint, _ = space_policy.shape(self.store, owner)
            names = write_hints.topics_before(self.store, owner) or set()
            topics = {n.split(domain_hierarchy.SEP)[0] for n in names}
            conventions_id = docstore.resolve_conventions_doc_id(self.store, owner)
            meta = docstore.doc_meta(self.store, conventions_id, owner=owner)
            if meta and meta.get("owner_id") == owner:
                conventions = docstore.get_doc(self.store, conventions_id, owner=owner)
                topics |= space_shape.declared_topics(conventions.get("text") if conventions.get("executed") else None)
            profile = space_profile.match(space_policy.profiles(self.store, owner),
                                          topic if isinstance(topic, str) and topic.strip() else str(doc_id).split(".")[0])
            lines = space_shape.render(space_shape.doc_hits(str(doc_id), topics, lint)
                                       + space_profile.doc_hits(str(doc_id), profile, lint))
            if lines:
                res["warnings"] = [*(res.get("warnings") or []), *lines]
        except Exception as exc:
            print(f"[space_shape] document id not checked: {exc}", file=sys.stderr)
        return res

    def write_topic_description(self, body):
        from api import topic_description
        if not body.get("owner") or not isinstance(body.get("text"), str) \
                or not isinstance(body.get("expected_content_hash"), str):
            return 400, {"executed": False, "status": "invalid_request"}
        result = self.jobs.run_sync("topic.description", lambda: topic_description.put(
            self.store, owner=body["owner"], node=body.get("node"), text=body["text"],
            expected_content_hash=body["expected_content_hash"]))
        return 200, result

    def write_conventions_build(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 정본은 무소유로 두지 않는다(SEC-1)"}
        lang = body.get("lang") or None

        def _job():
            doc_id = docstore.resolve_conventions_doc_id(self.store, owner)
            got = docstore.get_doc(self.store, doc_id, owner=owner)
            existing = got.get("text") if got.get("executed") else None
            built = graphmd.build(self.store, owner=owner,
                                  existing=existing, lang=lang,
                                  day=_dt.date.today().isoformat())
            if not built.get("executed"):
                return built
            put = docstore.put_doc(self.store, owner=owner, text=built["text"],
                                   doc_id=doc_id, title="GRAPH.md",
                                   origin=graphmd.CONVENTIONS_ORIGIN)
            return {"kind": "conventions.build", "executed": True, "text": built["text"],
                    "replaced": bool(built.get("replaced")), "doc": put}

        res = self.jobs.run_sync("conventions.build", _job)
        return (200, res) if res.get("executed") else (400, res)

    def write_doc_put_file(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 정본은 무소유로 두지 않는다(SEC-1)"}
        filename = body.get("filename") or ""
        try:
            data = base64.b64decode(body.get("data_b64") or "", validate=True)
        except Exception:
            return 400, {"error": "data_b64 must be valid base64"}
        if not data:
            return 400, {"error": "empty file"}
        got = textextract.extract_text(filename, data)
        if not got.get("executed"):
            return 200, got
        create_only = body.get("create_only", False)
        if type(create_only) is not bool:
            return 400, {"executed": False, "error": "invalid_create_only"}
        title = body.get("title") or os.path.splitext(os.path.basename(filename))[0]
        res = self.jobs.run_sync("doc.put-file", lambda: docstore.put_doc(
            self.store, owner=owner, text=got["text"],
            doc_id=body.get("id") or None, title=title,
            origin=body.get("origin") or filename, mirror=True, rules=True,
            create_only=create_only))
        res["source_format"] = got.get("format") or ""
        self._doc_shape_warnings(owner, body.get("id"), res)
        return 200, res

    def write_doc_delete(self, body):
        res = self._run_mutation("doc.delete", body, lambda: docstore.delete_doc(
            self.store, _req(body, "id"), owner=body.get("owner") or None), required=("id",))
        return 200, res

    def write_doc_reembed(self, body):
        owner = body.get("owner") or None
        did = body.get("id") or None

        def _run():
            targets = [did] if did else docstore.stale_docs(self.store, owner=owner)
            queued = sum(1 for t in targets
                         if docstore.reembed_doc(self.store, t, owner=owner).get("executed"))
            return {"kind": "doc.reembed", "executed": True, "queued": queued,
                    "total": len(targets),
                    "note": "queued for the embedding worker; vectors are not written here"}

        return 200, self.jobs.run_sync("doc.reembed", _run)

    def write_doc_extract(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 추출·반영은 소유 스코프(SEC-1)"}
        res = self._run_mutation("doc.extract", body, lambda: docstore.extract_doc(
            self.store, _req(body, "id"), owner=owner,
            apply=bool(body.get("apply")), candidates=body.get("candidates"),
            approved_candidate_ids=body.get("approved_candidate_ids")), required=("id",))
        return 200, res

    def write_evidence_backfill(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 근거 저작은 소유 스코프(SEC-1)"}
        res = self.jobs.run_sync("evidence.backfill", lambda: docstore.backfill_evidence(
            self.store, owner=owner, doc_id=body.get("doc_id") or None,
            cursor=body.get("cursor") or None))
        bad = str(res.get("error") or "").startswith("invalid_cursor")
        return (400 if bad else 200), res

    def write_domain_rename(self, body):
        owner = body.get("owner") or None
        if not owner:
            return 400, {"error": "owner required — 도메인 변경은 소유 스코프(SEC-1)"}
        _req(body, "old")
        res = self.jobs.run_sync("domain.rename", lambda: q.rename_domain(
            owner=owner, old=_req(body, "old"), new=body.get("new") or "",
            store=self.store))
        return 200, res

    def read_embed_pending(self, p):
        model = (p.get("model") or "").strip()
        if model and self._stored_embed_model() != model:
            try:
                self.jobs.run_sync(
                    "embed.model", lambda: docstore.switch_embed_model(self.store, model),
                    timeout=120.0)
            except Exception as exc:
                print(f"vinc: embed model switch failed — {exc}", file=sys.stderr)
        return self._read(lambda r: {
            "kind": "embed.pending",
            "chunks": docstore.pending_embed_chunks(r, limit=_int(p.get("limit"), 256))})

    def _stored_embed_model(self) -> str | None:
        r = self._reader()
        if r is None:
            return None
        try:
            return docstore.stored_embed_model(r)
        finally:
            r.close()

    def embed_health(self) -> dict:
        r = self._reader()
        if r is None:
            return {"error": "no reachable store"}
        try:
            return docstore.embed_model_state(r)
        finally:
            r.close()

    def _mirror_parts(self) -> dict:
        return {"jobs": self.jobs, "reader": self._reader, "store": lambda: self.store,
                "lock": self._mirror_lock, "unavailable": store_unavailable}

    def _record_bg_failure(self, name: str, reason: str) -> None:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        text = str(reason).replace("\n", " ").strip()[:200]
        with self._bg_jobs_lock:
            entry = self._bg_jobs.setdefault(
                name, {"failure_count": 0, "consecutive_failures": 0,
                       "last_failure": None, "last_failure_at": None})
            entry["failure_count"] += 1
            entry["consecutive_failures"] += 1
            entry["last_failure"] = text
            entry["last_failure_at"] = now

    def _record_bg_success(self, name: str) -> None:
        with self._bg_jobs_lock:
            entry = self._bg_jobs.get(name)
            if entry is not None:
                entry["consecutive_failures"] = 0

    def _bg_job_detail(self, name: str, *, failing_after: int = 3) -> dict:
        with self._bg_jobs_lock:
            entry = self._bg_jobs.get(name) or {
                "failure_count": 0, "consecutive_failures": 0,
                "last_failure": None, "last_failure_at": None}
            out: dict = {
                "failure_count": entry["failure_count"],
                "last_failure": entry["last_failure"],
            }
            if entry["last_failure_at"] is not None:
                out["last_failure_at"] = entry["last_failure_at"]
            if entry["consecutive_failures"]:
                out["consecutive_failures"] = entry["consecutive_failures"]
            if failing_after and entry["consecutive_failures"] >= failing_after:
                out["failing"] = True
            return out

    def write_node_mirror_rebuild(self, body):
        try:
            status, payload = node_mirror.rebuild(body, **self._mirror_parts())
        except Exception as exc:
            self._record_bg_failure("node_mirror", type(exc).__name__)
            raise
        ok = (status == 200 and isinstance(payload, dict)
              and ((payload.get("index_ok") is True
                    and (payload.get("executed") is True
                         or (payload.get("executed") is False and payload.get("unchanged") is True)))
                   or (payload.get("executed") is False and payload.get("rows") == 0
                       and not payload.get("error"))))
        if ok:
            self._record_bg_success("node_mirror")
        else:
            if status != 200:
                reason = f"status_{status}"
            elif isinstance(payload, dict) and payload.get("executed") is not True:
                reason = "not_executed"
            else:
                reason = "index_unavailable"
            self._record_bg_failure("node_mirror", reason)
        return status, payload

    def _node_mirror_colbert(self, body) -> dict:
        return node_mirror.rebuild_colbert(body, **self._mirror_parts())

    def _node_mirror_dense(self, body):
        return node_mirror.rebuild_dense(body, **self._mirror_parts())

    def write_embed_apply(self, body):
        if embed_apply_paused():
            return 503, {"executed": False, "error": "embedding_apply_paused"}
        doc_id = _req(body, "doc_id")
        embeddings = body.get("embeddings") or {}
        content_hash = body.get("content_hash")
        model = (body.get("model") or "").strip() or None
        res = self.jobs.run_sync("embed.apply", lambda: docstore.apply_embeddings(
            self.store, doc_id, embeddings, str(body.get("encoder_runtime") or ""),
            content_hash=content_hash, model=model, owner=body.get("owner") or None))
        return 200, res

    def read_types(self, p):
        kind = p.get("kind") or None
        status = p.get("status") or None
        return 200, {"types": type_vocab.list_types(self.store, self._types_owner(p),
                                                    kind=kind, status=status)}

    def read_type_review(self, p):
        owner = self._types_owner(p)
        res = type_review.review(self.store, owner)
        return 200, {"executed": True, "owner": owner, **res}

    def _merge_args(self, body) -> tuple:
        from . import role_contract
        origin = body.pop("_ratify_origin", None)
        origin = type_contract.missing_origin() if origin is None else str(origin)
        host_admin = body.pop(role_contract.HOST_ADMIN_FLAG, None) is True
        return self._types_owner(body), origin, host_admin

    def write_type_merge(self, body):
        owner, origin, host_admin = self._merge_args(body)
        from_name, into = _req(body, "from_name"), _req(body, "into")
        res = self.jobs.run_sync("type_merge", lambda: type_review.merge(
            self.store, owner, from_name, into, why=str(body.get("why") or ""),
            decided_by=str(body.get("decided_by") or "owner"), origin=origin, host_admin=host_admin))
        return 200, res

    def write_type_unmerge(self, body):
        owner, origin, host_admin = self._merge_args(body)
        decision = _req(body, "decision")
        res = self.jobs.run_sync("type_unmerge", lambda: type_review.undo_merge(
            self.store, owner, decision, why=str(body.get("why") or "undo merge"),
            decided_by=str(body.get("decided_by") or "owner"), origin=origin, host_admin=host_admin))
        return 200, res

    def read_type_export(self, p):
        import datetime
        from . import type_export
        fmt = str(p.get("format") or "json").strip().lower()
        if fmt not in type_export.FORMATS:
            return 400, {"error": f"format must be one of {', '.join(type_export.FORMATS)}"}
        as_of = str(p.get("as_of") or "").strip() or None
        if as_of is not None:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
                    raise ValueError(as_of)
                as_of = datetime.date.fromisoformat(as_of).isoformat()
            except ValueError:
                return 400, {"error": "as_of must be YYYY-MM-DD"}
        owner = self._types_owner(p)
        if not owner:
            return 400, {"error": "owner required"}
        return 200, type_export.read(self.store, owner, fmt, as_of)

    def _reasoning_jobs(self):
        from . import type_reasoning
        jobs = getattr(self, "_type_reasoning", None)
        if jobs is None:
            jobs = self._type_reasoning = type_reasoning.Jobs(getattr(self.cfg, "data_dir", None))
        return jobs

    def _open_reader(self):
        app = self

        class _Open:
            def __enter__(self):
                self.r = app._reader()
                if self.r is None:
                    raise RuntimeError("no reachable store")
                return self.r

            def __exit__(self, *exc):
                self.r.close()

        return _Open()

    def write_type_reason(self, body):
        owner = self._types_owner(body)
        if not owner:
            return 400, {"error": "owner required"}
        if self.store is None:
            return 503, {"executed": False, **store_unavailable()}
        return 200, self._reasoning_jobs().start(self._open_reader, owner, as_of=body.get("as_of") or None,
                                                 max_nodes=_int(body.get("max_nodes"), 0) or None,
                                                 max_seconds=_int(body.get("max_seconds"), 0) or None)

    def read_type_reason(self, p):
        owner = self._types_owner(p)
        if not owner:
            return 400, {"error": "owner required"}
        return 200, self._reasoning_jobs().report(owner)

    def _types_owner(self, body) -> str:
        from store import qplan
        owner = str(body.get("owner") or "").strip()
        return owner or ("" if qplan._hub() else type_vocab.LOCAL_OWNER)

    def _type_row(self, body, name: str) -> dict | None:
        owner = self._types_owner(body)
        for row in type_vocab.list_types(self.store, owner):
            if row["name"] == name:
                return row
        if self.store is None or not owner:
            return None
        for row in type_review.review(self.store, owner)["rows"]:
            if row["name"] == name:
                return {"name": name, "kind": row["kind"], "scope": "theme", "status": "proposed",
                        "provenance": "review"}
        return None

    def write_type_ratify(self, body):
        origin = body.pop("_ratify_origin", None)
        origin = type_contract.missing_origin() if origin is None else str(origin)
        if not type_ratify.wants_decision(body):
            return 400, {"executed": False, "error": "why_required",
                         "note": "a type is ratified with a why; send why (and decided_by) with the name"}
        if not str(body.get("owner") or "").strip():
            body["owner"] = self._types_owner(body)
        row = self._type_row(body, str(body.get("name") or ""))
        if row is not None and "kind" not in body:
            body["kind"] = "relation" if row["kind"] == "edge" else "type"

        def _run() -> dict:
            kind = "edge" if body.get("kind") == "relation" else "node"
            concept = None
            if row is not None and row["status"] == "proposed" and self.store is not None:
                concept = type_vocab.ratify_concept(self.store, body["owner"], row["name"], kind)
            out = type_ratify.ratify(self.store, body, origin=origin, concept=concept)
            if row is not None and not out.get("partial") and self.store is not None:
                type_vocab.close_proposal(self.store, body["owner"], row["name"], kind, status="ratified")
            return out
        res = self.jobs.run_sync("type_ratify", _run)
        if res.get("type") is None and row is not None and not res.get("partial"):
            res["type"] = {**row, "status": "authored"}
        return 200, res

    def write_type_reject(self, body):
        origin = body.pop("_ratify_origin", None)
        origin = type_contract.missing_origin() if origin is None else str(origin)
        if origin not in type_contract.RATIFY_ORIGINS:
            return 403, {"error": type_contract.APP_ONLY,
                         "note": "a type is retired only by a person in the Vinc app, not by an agent or an API key"}
        name = _req(body, "name")
        owner = self._types_owner(body)
        row = self._type_row(body, name)

        def _run() -> dict:
            ok = False
            if row is not None and self.store is not None and owner:
                ok = type_vocab.reject(self.store, owner, name, row["kind"])
            return {"removed": bool(ok)}
        res = self.jobs.run_sync("type_reject", _run)
        return 200, {"removed": bool(res.get("removed")), "name": name}

    def write_type_rename(self, body):
        from . import role_contract
        origin = body.pop("_ratify_origin", None)
        origin = type_contract.missing_origin() if origin is None else str(origin)
        host_admin = body.pop(role_contract.HOST_ADMIN_FLAG, None) is True
        from_name, to_name = _req(body, "from_name"), _req(body, "to_name")
        row = self._type_row(body, from_name)
        if row is None:
            return 404, {"error": f"type not found: {from_name}"}
        owner = self._types_owner(body)
        renamed = {"name": to_name, "kind": row["kind"], "scope": "theme", "status": "authored",
                   "provenance": "user", "renamed_from": [from_name]}

        def _run() -> dict:
            if self.store is None or not owner:
                return {"executed": False, "error": "no_reachable_store"}
            return type_vocab.rename(self.store, owner, from_name, to_name, row["kind"], origin=origin,
                                     decided_by=str(body.get("decided_by") or "owner"),
                                     why=str(body.get("why") or f"renamed from {from_name}"),
                                     was_proposed=row["status"] == "proposed", host_admin=host_admin)
        res = self.jobs.run_sync("type_rename", _run)
        if res.get("partial") or res.get("error") or res.get("executed") is False:
            err = {"executed": False, "type": None, "warnings": res.get("warnings") or [], "error": res.get("error")}
            for key in ("reasons", "note", "undo_failed", "undo_error", "repair_needed"):
                if key in res:
                    err[key] = res[key]
            return 200, err
        return 200, {"type": renamed}

    def submit_ingest(self, engine, body):
        if engine == "inbox":
            path, owner = _req(body, "path"), _req(body, "owner")
            job = self.jobs.submit("ingest:inbox",
                                   lambda: share.scan_inbox(path, owner=owner, store=self.store))
            return 202, job.to_dict()
        if engine == "pack":
            return self._ingest_pack(body)
        if engine == "fragment":
            return self.write_ingest(body)
        if engine == "rows":
            return self.write_ingest_rows(body)
        if engine == "tokens":
            return self.write_ingest_tokens(body)
        fn = self.ingest.get(engine)
        if fn is None:
            return 400, {"error": f"unknown ingest engine: {engine}"}
        job = self.jobs.submit(f"ingest:{engine}", lambda: fn(self.store, body))
        return 202, job.to_dict()

    def read_sync_domains(self, p):
        owner = _req(p, "owner")
        return self._read(lambda r: {
            "executed": True,
            "selected": sync.get_selected_domains(r),
            "domains": q.domains(owner=owner, store=r).get("rows", []),
        })

    def write_sync_domains(self, body):
        doms = body.get("domains")
        if not isinstance(doms, list):
            return 400, {"error": "missing field: domains (list)"}
        res = self.jobs.run_sync(
            "sync:domains", lambda: {"executed": True,
                                     "selected": sync.set_selected_domains(self.store, doms)})
        return 200, res

    def read_sync_pull_delta(self, p):
        owner = _req(p, "owner")
        entity = truthy(p.get("entity"))
        only_entity = entity and p.get("only") == sync.ENTITY
        if truthy(p.get("all")):
            return self._read(lambda r: revstamp.with_clock(sync.export_delta(
                owner=owner, since=_int(p.get("since"), 0), everything=True,
                cfg=self.cfg, store=r)))
        return self._read(lambda r: revstamp.with_clock(sync.export_delta(
            owner=owner, since=_int(p.get("since"), 0),
            domains=[row["domain"] for row in q.domains(owner=owner, store=r).get("rows", [])
                     if row.get("domain")],
            entity=entity, only_entity=only_entity, cfg=self.cfg, store=r)))

    def write_sync_apply_delta(self, body):
        owner = _req(body, "owner")
        bundle = body.get("bundle") or {}
        res = self.jobs.run_sync("sync:apply", lambda: sync.apply_upload(
            owner=owner, bundle=bundle, cfg=self.cfg, store=self.store))
        return 200, res

    def read_sync_docs_export(self, p):
        owner = _req(p, "owner")
        return self._read(lambda r: revstamp.with_clock(docsync.export_docs(
            r, owner=owner, since=_int(p.get("since"), 0), everything=truthy(p.get("all")))))

    def write_sync_docs_apply(self, body):
        owner = _req(body, "owner")
        payload = body.get("payload") or {}
        res = self.jobs.run_sync("sync:docs-apply", lambda: docsync.import_upload(
            self.store, owner=owner, payload=payload))
        return 200, res

    def write_sync_purge_owner(self, body):
        owner = _req(body, "owner")
        res = self.jobs.run_sync("sync:purge", lambda: q.purge_owner(
            owner, cfg=self.cfg, store=self.store))
        return 200, res

    def write_space_proxy(self, body):
        st, out = spaceproxy.call(
            token=str(body.get("token") or ""),
            team=str(body.get("team") or ""),
            method=str(body.get("method") or "GET"),
            path=str(body.get("path") or ""),
            params=body.get("params") or {},
            body=body.get("body"),
            base=body.get("base"),
        )
        return st, out

    def submit_sync(self, body):
        token = body.get("token")
        if not token:
            return 400, {"error": "missing field: token (member key)"}
        owner = body.get("owner") or "user:local"
        hub, refused = sync.trusted_hub(body.get("base"))
        if refused:
            return 400, refused
        remote = sync.RemoteHTTP(token, hub)
        return self._submit_exclusive(
            "sync", lambda: sync.run(self.store, self.cfg, owner=owner, remote=remote),
            "a sync is already in progress")

    data_pinned = False

    def _data_pinned(self) -> bool:
        return bool(self.data_pinned or os.environ.get("MEMORY_DATA_DIR"))

    def _config_view(self) -> dict:
        return config_routes.config_view(self)

    def read_config(self, p):
        return config_routes.read_config(self, p)

    def read_config_inspect(self, p):
        return config_routes.read_config_inspect(self, p)

    def write_config_inspect_database(self, body):
        return config_routes.write_config_inspect_database(self, body)

    def write_config(self, body):
        return config_routes.write_config(self, body)

    _request_stop = None

    def write_shutdown(self, body):
        stop = self._request_stop
        if stop is None:
            return 409, {"error": "this process was not started by serve"}
        threading.Timer(0.2, stop).start()
        return 202, {"executed": True, "note": "stopping"}

    def _submit_move(self, name: str, fn):
        return self._submit_exclusive(name, fn, "a sync or move is already in progress")

    def _submit_exclusive(self, name: str, fn, busy: str):
        with self._sync_lock:
            held = self._sync_job
            if held is not None and not held._done.is_set():
                return 409, {"error": busy}
            self._sync_job = job = self.jobs.submit(name, fn)
        return 202, job.to_dict()

    def submit_config_move(self, body):
        return config_routes.submit_config_move(self, body)

    def _switch_to(self, updates: dict) -> dict:
        return config_routes.switch_to(self, updates)

    def _move_to_database(self, to, password: str, *, source, body: dict,
                          copy_only: bool = False, hub: str | None = None) -> dict:
        return config_routes.move_to_database(self, to, password, source=source, body=body,
                                              copy_only=copy_only, hub=hub)

    def _move_to_folder(self, to, info: dict, target_file: str) -> dict:
        return config_routes.move_to_folder(self, to, info, target_file)

    def submit_sync_push_all(self, body):
        return config_routes.submit_sync_push_all(self, body)

    def submit_sync_pull_all(self, body):
        return config_routes.submit_sync_pull_all(self, body)

    def submit_backup(self, body):
        out = body.get("out")
        if not out:
            return 400, {"error": "missing field: out"}
        job = self.jobs.submit("backup", lambda: make_backup(
            self.store, out, packs_dir=self.packs_dir, profile_path=self.profile_path))
        return 202, job.to_dict()

    def get_job(self, job_id, p=None):
        if p is not None and "owner" in p:
            job = self.jobs.get(job_id, owner=p["owner"])
        else:
            job = self.jobs.get(job_id)
        if job == EXPIRED:
            return 410, {"job_id": job_id, "status": EXPIRED, "error": f"job expired: {job_id}"}
        if job is None:
            return 404, {"error": f"no such job: {job_id}"}
        return 200, job.to_dict()


class _Missing(KeyError):
    pass


def _req(p: dict, key: str):
    val = p.get(key)
    if val in (None, ""):
        raise _Missing(key)
    return val


def _accepts_kw(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _domains(val) -> list[str] | None:
    if not val:
        return None
    out = [d.strip() for d in str(val).split(",")]
    return [d for d in out if d] or None


def _float(val, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _int(val, default: int) -> int:
    try:
        return int(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def embed_apply_paused() -> bool:
    return truthy(os.environ.get("VINC_EMBED_APPLY_PAUSED"))


_BOOT_HEALS = (("heal_fts_index", "full-text index (Chunk)"),
               ("drop_hnsw_indexes", "HNSW vector indexes (ChunkVec, NodeVec)"))


def _heal_search_indexes(store, dim: int, *, quiet=False) -> list[dict]:
    failures: list[dict] = []
    for name, what in _BOOT_HEALS:
        heal = operation(store, name)
        if heal is None:
            continue
        try:
            res = heal(dim=dim)
        except Exception as exc:     # noqa: BLE001 — 기동 경로, 죽이지 않는다
            err = f"{type(exc).__name__}: {exc}"
            failures.append({"name": name, "error": err})
            print(f"vinc: ⚠ {what} heal failed — {err}",
                  file=sys.stderr, flush=True)
            continue
        if res.get("state") == "dropped":
            print(f"vinc: {what} dropped at boot ({', '.join(res['tables'])}, "
                  f"{res.get('seconds')}s)", file=sys.stderr, flush=True)
        elif res.get("state") in ("built", "repaired") and not quiet:
            rows = f"{res['rows']} rows, " if res.get("rows") is not None else ""
            print(f"vinc: {what} {res['state']} at boot ({rows}{res.get('seconds')}s)",
                  file=sys.stderr, flush=True)
    return failures


def _read_embed_supervisor_state() -> dict | None:
    path = (os.environ.get("VINC_EMBED_STATE_FILE") or "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _request_owner() -> str | None:
    from .topic_conversion import request_owner
    return request_owner.get()


_LOG_UNSAFE = re.compile(r"[^\x21-\x7e]")


def _log_field(value: str, limit: int) -> str:
    return _LOG_UNSAFE.sub("?", value)[:limit].replace("\\", "\\\\").replace('"', '\\"')


def _write_status(res) -> int:
    from . import write_required
    return write_required.STATUS if isinstance(res, dict) and res.get("error") == write_required.CODE else 200


def _pop_max_domains(body) -> int | None:
    if not isinstance(body, dict):
        return None
    ent = body.pop("_entitlements", None)
    if not isinstance(ent, dict):
        return None
    v = ent.get("max_domains")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def health_minimal(app) -> dict:
    from vinc_mcp import __version__
    degraded = bool(getattr(app, "provision_error", None)) or app.store is None
    return {"status": "degraded" if degraded else "ok", "version": __version__}


def health(app, query: str = "") -> dict:
    from vinc_mcp import __version__
    body = {"status": "ok", "version": __version__}
    if getattr(app, "provision_error", None):
        body = {"status": "degraded", "version": __version__,
                "provision_error": app.provision_error}
    elif app.store is None:
        body = {"status": "degraded", "version": __version__, **store_unavailable()}
        body.pop("note", None)
    else:
        if getattr(app, "store_note", ""):
            body["store_note"] = app.store_note
        migrating = getattr(app, "lex_migration", None)
        if migrating:
            body["migrating"] = dict(migrating)
        if not migrating and not truthy(
                urllib.parse.parse_qs(query).get("live", [""])[0]):
            try:
                body["embed"] = app.embed_health()
            except Exception as exc:   # noqa: BLE001
                body["embed"] = {"error": f"{type(exc).__name__}: {exc}"}
        snaps = getattr(app, "_snapshots", None)
        if snaps is not None:
            det = getattr(snaps, "detail", None)
            body["snapshot"] = (det() if callable(det)
                                else getattr(snaps, "last_state", "unknown"))
            if isinstance(body["snapshot"], dict) and body["snapshot"].get("failing"):
                body["snapshot_failing"] = True
        durable = getattr(app, "_durable", None)
        if durable is not None:
            body["durable_ack"] = durable.detail()
        seen = getattr(app.store, "schema_version_seen", None)
        if isinstance(seen, int):
            body["schema"] = {"version": seen}
    if embed_apply_paused():
        body["embed_apply_paused"] = True
    body["retrieval_switches"] = q.retrieval_switches()
    if flag(app.store, "fts_index_remnant"):
        body["fts_index"] = "remnant"
    from .mirror_status import read_status
    mirror = read_status()
    body["node_mirror"] = mirror
    bg_detail = getattr(app, "_bg_job_detail", None)
    tombstone_gc = bg_detail("tombstone_gc") if callable(bg_detail) else {
        "failure_count": 0, "last_failure": None}
    node_mirror_bg = bg_detail("node_mirror") if callable(bg_detail) else {
        "failure_count": 0, "last_failure": None}
    if isinstance(mirror, dict) and mirror.get("state") == "failed" and node_mirror_bg["failure_count"] == 0:
        node_mirror_bg = {
            **node_mirror_bg,
            "failure_count": 1,
            "consecutive_failures": 1,
            "last_failure": mirror.get("reason") or "failed",
        }
    jobs = getattr(app, "jobs", None)
    idle_health = getattr(jobs, "idle_health", None)
    idle_tick = idle_health() if callable(idle_health) else {
        "failure_count": 0, "last_failure": None}
    snap_raw = body.get("snapshot")
    if isinstance(snap_raw, dict):
        snap_bg: dict = {
            "failure_count": int(snap_raw.get("failure_count") or 0),
            "last_failure": snap_raw.get("last_failure"),
        }
        if snap_raw.get("last_failure_at") is not None:
            snap_bg["last_failure_at"] = snap_raw["last_failure_at"]
        if snap_raw.get("consecutive_failures"):
            snap_bg["consecutive_failures"] = snap_raw["consecutive_failures"]
        if snap_raw.get("failing"):
            snap_bg["failing"] = True
    else:
        snap_bg = {"failure_count": 0, "last_failure": None}
    bg_jobs = {
        "tombstone_gc": tombstone_gc,
        "idle_tick": idle_tick,
        "node_mirror": node_mirror_bg,
        "snapshot": snap_bg,
    }
    body["background_jobs"] = bg_jobs
    if any(isinstance(v, dict) and v.get("failing") for v in bg_jobs.values()):
        body["background_jobs_failing"] = True
    boot_failures = list(getattr(app, "boot_failures", None) or [])
    if boot_failures:
        body["boot_failures"] = boot_failures
    if not getattr(app, "lex_migration", None):
        sup_embed = _read_embed_supervisor_state()
        if sup_embed is not None:
            if isinstance(body.get("embed"), dict):
                body["embed"] = {**body["embed"], **sup_embed}
            else:
                body["embed"] = sup_embed
    return body


def _owner_hash(owner: str | None) -> str:
    if not isinstance(owner, str) or not owner:
        return "-"
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:12]


def _map_request_exception(
    exc: BaseException, *, op: str = "request", request_id: str | None = None
) -> tuple[int, dict, str, str | None, dict[str, str], str | None]:
    from store.topic_transfer import TransferRefused

    job_id = exc.job_id if isinstance(exc, JobError) else None
    maybe = bool(exc.write_may_have_applied) if isinstance(exc, JobError) else False
    req = {"request_id": request_id} if request_id else {}

    if isinstance(exc, JobError) and exc.timed_out:
        if not maybe:
            body = {"executed": False, "error": "write_timeout_not_started",
                    "code": "write_timeout_not_started", "retryable": True,
                    "write_may_have_applied": False, "retry_after_s": 1,
                    "job_id": job_id, **req}
            return 503, body, "JobTimeoutNotStarted", job_id, {"Retry-After": "1"}, str(exc)
        body = {"executed": False, "error": "write_timeout", "code": "write_timeout",
                "retryable": False, "write_may_have_applied": True, "job_id": job_id, **req}
        return 500, body, "JobTimeout", job_id, {}, str(exc)

    target = exc.cause if isinstance(exc, JobError) and exc.cause is not None else exc
    kind = type(target).__name__

    if isinstance(target, TransferRefused):
        return 409, {"executed": False, "error": str(target), "code": "transfer_refused", **req}, kind, job_id, {}, None
    if isinstance(target, ValueError):
        return 400, {"executed": False, "error": str(target), "code": "invalid_argument", **req}, kind, job_id, {}, None
    if isinstance(target, DdlGuardTimeout):
        WRITE_WAITS.store_busy(op)
        body = {"executed": False, "error": "store_busy", "code": "store_busy",
                "note": "Index or schema maintenance is in progress. Retry shortly.",
                "retry_after_s": 1, **req}
        return 503, body, kind, job_id, {"Retry-After": "1"}, None

    body = {"executed": False, "error": "internal_error", "code": "internal_error", **req}
    if maybe:
        body.update(retryable=False, write_may_have_applied=True, job_id=job_id)
    detail = str(exc) if isinstance(exc, JobError) and exc.cause is None else f"{kind}: {target}"
    return 500, body, kind, job_id, {}, detail


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def log_request(self, code="-", size="-"):
        started, self._started = getattr(self, "_started", None), None
        owner_hash = _owner_hash(getattr(self, "_log_owner", None))
        job_id = _log_field(getattr(self, "_log_job_id", None) or "-", 64)
        err_kind = _log_field((getattr(self, "_log_error_kind", None) or "-").replace(" ", "_"), 64)
        req_id = _log_field(getattr(self, "_log_request_id", None) or "-", 64)
        self._log_owner = None
        self._log_job_id = None
        self._log_error_kind = None
        self._log_request_id = None
        try:
            status = int(code)
        except (TypeError, ValueError):
            return
        if status < 500:
            return
        path = _log_field((vars(self).get("path", "") or "").split("?", 1)[0], 200) or "-"
        method = _log_field(self.command or "-", 16)
        took = f"{(time.perf_counter() - started) * 1000:.0f}ms" if started is not None else "-"
        sys.stderr.write(
            f'[sidecar] "{method} {path}" {status} {took} '
            f'owner={owner_hash} job={job_id} error={err_kind} request_id={req_id}\n'
        )
        sys.stderr.flush()

    @property
    def app(self) -> VincApp:
        return self.server.app   # type: ignore[attr-defined]

    def _cors_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if origin and _is_allowed_cors_origin(origin):
            return origin
        return None

    def _allowed_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return False
        port = getattr(self.server, "server_port", None)
        if port is None:
            addr = getattr(self.server, "server_address", None)
            port = addr[1] if isinstance(addr, tuple) and len(addr) >= 2 else None
        if port is None:
            return False
        return host in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _send(self, code: int, obj: dict, extra_headers: dict[str, str] | None = None):
        body = obj if isinstance(obj, GraphWire) else (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        req_id = getattr(self, "_log_request_id", None)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if req_id:
            self.send_header("Vinc-Request-Id", req_id)
        for hk, hv in (extra_headers or {}).items():
            self.send_header(hk, str(hv))
        if code != 401:
            timing = ", ".join(part for part in (request_timing.header("sidecar"),
                                                 graph_access.header()) if part)
            if timing:
                self.send_header("Server-Timing", timing)
        origin = self._cors_origin()
        if origin is not None:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        try:
            raw = httpbody.read_body(self.headers, self.rfile, MAX_BODY)
        except (httpbody.BodyTooLarge, httpbody.BadContentLength):
            self.close_connection = True
            raise
        return httpbody.parse_json(raw)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_OPTIONS(self):
        if not self._allowed_host():
            return self._send(403, {"error": "forbidden host"})
        self.send_response(204)
        origin = self._cors_origin()
        if origin is not None:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "authorization, content-type")
        if self.headers.get("Access-Control-Request-Private-Network") == "true" \
                and self.headers.get("Origin") in connect_origins():
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _dispatch(self, method: str):
        self._started = time.perf_counter()
        self._log_owner = None
        self._log_job_id = None
        self._log_error_kind = None
        self._log_request_id = "req_" + secrets.token_hex(12)
        from store import arm_errors
        req_id = (self.headers.get("X-Request-Id") or self.headers.get("Vinc-Request-Id")
                  or self._log_request_id)
        tok = arm_errors.set_request_id(req_id)
        try:
            with graph_access.capture():
                if method in ("GET", "POST") and self.headers.get(request_timing.HEADER) == request_timing.VALUE:
                    with request_timing.capture():
                        return self._dispatch_request(method)
                return self._dispatch_request(method)
        finally:
            arm_errors.reset_request_id(tok)

    def _dispatch_request(self, method: str):
        if not self._allowed_host():
            return self._send(403, {"error": "forbidden host"})
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if method == "GET" and path == "/health":
            if self.app.auth.check_header(self.headers.get("Authorization")):
                return self._send(200, health(self.app, parsed.query))
            return self._send(200, health_minimal(self.app))

        if method == "POST" and path == "/connect/callback":
            try:
                code, obj = self.app.connect_callback(self._body(), self.headers.get("Origin"))
            except json.JSONDecodeError as exc:
                code, obj = 400, {"error": f"invalid JSON body: {exc}"}
            except httpbody.BodyTooLarge as exc:
                code, obj = 413, {"error": str(exc)}
            except httpbody.BadContentLength as exc:
                code, obj = 400, {"error": str(exc)}
            return self._send(code, obj)

        if not self.app.auth.check_header(self.headers.get("Authorization")):
            return self._send(401, {"error": "unauthorized"})

        extra_headers: dict[str, str] = {}
        op = "read" if method == "GET" else "write"
        try:
            if method == "GET":
                params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                self._log_owner = params.get("owner")
                from .topic_conversion import request_owner
                token = request_owner.set(params.get("owner"))
                try:
                    code, obj = self._route_get(path, params)
                finally:
                    request_owner.reset(token)
            else:
                body = self._body()
                owner = body.get("owner") if isinstance(body, dict) else None
                self._log_owner = owner
                from .topic_conversion import request_owner, request_payload
                token = request_owner.set(owner)
                payload_token = request_payload.set(body)
                try:
                    code, obj = self._route_post(path, body)
                finally:
                    request_payload.reset(payload_token)
                    request_owner.reset(token)
                self.app.note_write(path, owner, code, obj)
            if isinstance(obj, dict):
                if obj.get("job_id") and not self._log_job_id:
                    self._log_job_id = str(obj["job_id"])
                if code >= 500 and not self._log_error_kind:
                    self._log_error_kind = str(obj.get("code") or obj.get("error") or "http_5xx")
                if code == 503 and obj.get("retry_after_s") and "Retry-After" not in extra_headers:
                    extra_headers["Retry-After"] = str(obj["retry_after_s"])
                if code >= 400 and "code" in obj and "request_id" not in obj and self._log_request_id:
                    obj = {**obj, "request_id": self._log_request_id}
        except _Missing as exc:
            code, obj = 400, {"error": f"missing field: {exc.args[0]}"}
        except json.JSONDecodeError as exc:
            code, obj = 400, {"error": f"invalid JSON body: {exc}"}
        except httpbody.BodyTooLarge as exc:
            code, obj = 413, {"error": str(exc)}
        except httpbody.BadContentLength as exc:
            code, obj = 400, {"error": str(exc)}
        except Exception as exc:   # noqa: BLE001 — 요청 격리(한 요청 오류가 서버를 안 죽임)
            code, obj, err_kind, job_id, hdrs, log_detail = _map_request_exception(
                exc, op=op, request_id=self._log_request_id)
            self._log_error_kind = err_kind
            self._log_job_id = job_id
            extra_headers.update(hdrs)
            if log_detail:
                sys.stderr.write(
                    f"[sidecar] error request_id={self._log_request_id} "
                    f"owner={_owner_hash(self._log_owner)} job={job_id or '-'} "
                    f"error={err_kind}: {log_detail}\n"
                )
                sys.stderr.flush()
        self._send(code, obj, extra_headers or None)

    _POST_WITHOUT_STORE = routes.POST_WITHOUT_STORE

    def _route_get(self, path: str, p: dict):
        return routes.route_get(self.app, path, p)

    def _route_post(self, path: str, body: dict):
        return routes.route_post(self.app, path, body)


def make_server(app: VincApp, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), _Handler)
    httpd.app = app
    httpd.daemon_threads = True
    return httpd


def _heartbeat(parent_pid: int, stop: threading.Event, interval: float = 1.0):
    while not stop.wait(interval):
        if not pid_alive(parent_pid):
            stop.set()
            return


def _gc_tombstones_loop(app: VincApp, stop: threading.Event, interval: float = 86400.0):
    while True:
        try:
            n = app.jobs.run_sync("gc.tombstones",
                                  lambda: {"removed": sync.gc_tombstones(app.store)})
            record_ok = getattr(app, "_record_bg_success", None)
            if callable(record_ok):
                record_ok("tombstone_gc")
            print(f"vinc: gc tombstones — removed {n.get('removed', 0)}",
                  file=sys.stderr, flush=True)
        except Exception as exc:
            record_fail = getattr(app, "_record_bg_failure", None)
            if callable(record_fail):
                msg = str(exc) if type(exc).__name__ == "JobError" else f"{type(exc).__name__}: {exc}"
                record_fail("tombstone_gc", msg)
            print(f"vinc: gc tombstones failed — {exc}",
                  file=sys.stderr, flush=True)
        if stop.wait(interval):
            return


def serve(cfg=None, *, host: str = "127.0.0.1", port: int = 0, parent_pid: int | None = None,
          token: str | None = None, packs_dir=None, profile_path=None,
          print_info: bool = True, data_pinned: bool = False) -> dict:
    memwatch.start_from_env()
    app = VincApp.open(cfg, auth=SessionAuth(token), packs_dir=packs_dir,
                       profile_path=profile_path, guard_wal=parent_pid is not None)
    app.data_pinned = data_pinned
    WRITE_WAITS.enable_log()
    httpd = make_server(app, host, port)
    bound_host, bound_port = httpd.server_address[:2]
    shown = f"<supplied:{len(app.auth.token)}ch>" if token else app.auth.token
    info = {"host": bound_host, "port": bound_port, "token": shown,
            "driver": getattr(app.store, "driver_name", None),
            "snapshot": resolve_snapshot_path(), "snapshot_every": resolve_snapshot_every(),
            "durable_ack": app._durable is not None}
    if print_info:
        sys.stdout.write(json.dumps(info, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    stop = threading.Event()
    app._request_stop = stop.set
    signal_requested = False

    def request_signal_stop(*_):
        nonlocal signal_requested
        signal_requested = True

    signal.signal(signal.SIGTERM, request_signal_stop)
    signal.signal(signal.SIGINT, request_signal_stop)
    type_contract.mark_device_sidecar(parent_pid is not None)
    if parent_pid:
        threading.Thread(target=_heartbeat, args=(parent_pid, stop), daemon=True).start()
    threading.Thread(target=_gc_tombstones_loop, args=(app, stop), daemon=True).start()

    writer = claim_writer()
    if writer != "off":
        print(f"vinc: store writer — {writer}", file=sys.stderr, flush=True)
    alive = threading.Event()
    if writer == "claimed":
        from store.handoff import beat_until
        threading.Thread(target=beat_until, args=(alive,), name="vinc-writer-beat", daemon=True).start()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        while not signal_requested and not stop.wait(0.1):
            pass
    finally:
        stop.set()
        httpd.shutdown()
        try:
            app.close()
        finally:
            alive.set()
            memwatch.stop()
    return info
