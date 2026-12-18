from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_topic_transfer import RawStore, SOURCE, TARGET, TOPIC, STAMP, seed, insert
from store.embedded_schema import render_embedded_ddl
from store.topic_transfer import TransferRefused, fingerprint, plan_transfer, read_snapshot
from api import topic_conversion as tc

RUN = "00000000-0000-4000-8000-000000000099"


@pytest.fixture
def native(tmp_path):
    store = RawStore(tmp_path / "synthetic.db")
    store._FTS_INDEX, store._VEC_INDEX, store._NODE_VEC_INDEX = "chunk_ft", "chunk_vec", "node_vec"
    for stmt in render_embedded_ddl(dim=4):
        store.run(stmt)
    insert(store, seed())
    yield store
    store.close()


def test_paged_source_dependency_scan_blocks_incoming_reference(native):
    for index in range(130):
        native.run("CREATE (c:Concept {concept_id:$id, owner_id:$owner, domain:'other', title:$title})",
                   {"id": SOURCE + f"\x1fconcept:outside-{index:04d}", "owner": SOURCE,
                    "title": "unrelated"})
    assert tc.preflight(native, SOURCE, TOPIC)["ready"]
    native.run("MATCH (c:Concept) WHERE c.concept_id=$id SET c.title=$title",
               {"id": SOURCE + "\x1fconcept:outside-0129",
                "title": "[" + "[concept:a]]"})
    before = fingerprint(read_snapshot(native))
    check = tc.preflight(native, SOURCE, TOPIC)
    assert not check["ready"] and "incoming_reference" in check["blockers"]
    assert check["inspected_rows"] > 130
    assert fingerprint(read_snapshot(native)) == before
    assert not tc.journals(native)


@pytest.mark.parametrize("budget", [{"MAX_INVENTORY_ROWS": 10}, {"MAX_INVENTORY_BYTES": 100}])
def test_selected_closure_beyond_legacy_cap_is_ready_for_the_bounded_executor(native, monkeypatch, budget):
    import store.scoped_topic_inventory as scoped
    for key, value in budget.items():
        monkeypatch.setattr(scoped, key, value)
    before = fingerprint(read_snapshot(native))
    check = tc.preflight(native, SOURCE, TOPIC)
    assert check["ready"] and check["blockers"] == [] and check["inventory_version"] == 3
    assert check["counts_known"] is True and not check["diagnostic_only"]
    assert check["fingerprint"] == check["inventory_hash"]
    assert fingerprint(read_snapshot(native)) == before
    assert not tc.journals(native)


def test_scoped_scan_keeps_source_history_blockers(native):
    native.run("CREATE (r:_MergeRejection {pair_key:$key, owner_id:$owner, "
               "a_id:'concept:a', b_id:'concept:other'})", {"owner": SOURCE, "key": SOURCE + "|concept:a|concept:other"})
    check = tc.preflight(native, SOURCE, TOPIC)
    assert not check["ready"] and "merge_rejection_history_not_supported" in check["blockers"]
    assert not tc.journals(native)


def test_boundary_codes_do_not_disclose_foreign_identifiers(native):
    native.run("CREATE (c:Concept {concept_id:'user:foreign\u001fconcept:private', owner_id:'user:foreign', domain:'private'})")
    native.run("MATCH (a:Concept), (b:Concept) WHERE a.concept_id=$src AND b.concept_id=$dst CREATE (a)-[:DERIVES_FROM]->(b)",
               {"src": SOURCE + "\x1fconcept:a", "dst": "user:foreign\x1fconcept:private"})
    result = tc.preflight(native, SOURCE, TOPIC)
    assert not result["ready"]
    assert "foreign" not in str(result) and "private" not in str(result)


def test_live_document_and_global_tombstone_conflict_is_blocked_in_preflight(native):
    native.run("CREATE (t:_DocTombstone {doc_id:'doc1', owner_id:$owner, deleted_at:'2020-01-01', sync_seq:1})",
               {"owner": SOURCE})
    before = fingerprint(read_snapshot(native))
    result = tc.preflight(native, SOURCE, TOPIC)
    assert not result["ready"]
    assert "document_tombstone_conflicts_with_live_doc" in result["blockers"]
    assert fingerprint(read_snapshot(native)) == before


def test_index_remnant_is_refused_before_a_team_can_be_reserved(native):
    native.fts_index_remnant = True
    result = tc.preflight(native, SOURCE, TOPIC)
    assert not result["ready"]
    assert result["blockers"] == ["search_index_repair_required"]


def test_inventory_limits_fail_closed_without_changes(native):
    before = fingerprint(read_snapshot(native))
    for limit in ({"max_rows": 1}, {"max_bytes": 100}):
        with pytest.raises(TransferRefused, match="conversion_inventory_limit"):
            read_snapshot(native, **limit)
    assert fingerprint(read_snapshot(native)) == before


def test_inventory_budget_includes_unrelated_owners(native):
    before = read_snapshot(native)
    base_rows = len(before["edges"]) + sum(len(rows) for group in ("nodes", "meta")
                                            for rows in before[group].values())
    selected = plan_transfer(before, source=SOURCE, target=TARGET, topic=TOPIC).selected
    for index in range(4):
        native.run("CREATE (c:Concept {concept_id:$id, owner_id:'user:other', domain:'other'})",
                   {"id": f"user:other\x1fconcept:extra-{index}"})
    assert plan_transfer(read_snapshot(native), source=SOURCE, target=TARGET, topic=TOPIC).selected == selected
    with pytest.raises(TransferRefused, match="conversion_inventory_limit"):
        read_snapshot(native, max_rows=base_rows + 3)


def test_large_inventory_diagnostic_is_read_only_and_never_reserves(native, monkeypatch):
    import store.scoped_topic_inventory as reader
    before = fingerprint(read_snapshot(native))
    monkeypatch.setattr(reader, "MAX_INVENTORY_ROWS", 2)
    result = tc.preflight(native, SOURCE, TOPIC)
    assert result["ready"] and not result["diagnostic_only"]
    assert result["counts_known"] and result["documents"] == 1
    assert result["counts"]["Concept"] == 3
    assert "conversion_bounded_executor_required" not in result["blockers"]
    assert result["inventory_rows"] > 2
    assert len(result["inventory_hash"]) == 64
    assert fingerprint(read_snapshot(native)) == before
    assert not tc.journals(native)


def test_diagnostic_reports_dependency_codes_without_foreign_identities(native):
    native.run("CREATE (n:Concept {concept_id:$id, owner_id:'user:foreign', domain:'foreign'})",
               {"id": "user:foreign\x1fconcept:private"})
    native.run("MATCH (a:Concept), (b:Concept) WHERE a.concept_id=$a AND b.concept_id=$b "
               "CREATE (a)-[:DERIVES_FROM]->(b)",
               {"a": SOURCE + "\x1fconcept:a", "b": "user:foreign\x1fconcept:private"})
    result = tc.inventory_diagnostics(native, SOURCE, TOPIC)
    assert result["counts_known"] and not result["ready"]
    assert "boundary_relation" in result["blockers"]
    assert "foreign" not in str(result) and "private" not in str(result)


def test_diagnostic_incomplete_scan_keeps_counts_unknown(native, monkeypatch):
    from store.topic_manifest import ManifestLimit
    def fail(*args, **kwargs):
        raise ManifestLimit("scan_seconds", observed=121, limit=120)
    monkeypatch.setattr(tc, "read_scoped_inventory", fail)
    result = tc.inventory_diagnostics(native, SOURCE, TOPIC)
    assert not result["counts_known"] and result["counts"] is None
    assert result["limit"] == {"reason": "scan_seconds", "observed": 121, "limit": 120}


@pytest.mark.parametrize("diagnostic", [False, True])
def test_foreign_document_payload_does_not_disclose_counts_or_sizes(native, diagnostic):
    native.run("MATCH (c:Chunk) WHERE c.doc_id='doc1' SET c.owner_id='user:private-owner'")
    result = (tc.inventory_diagnostics if diagnostic else tc.preflight)(native, SOURCE, TOPIC)
    assert not result["ready"] and not result["counts_known"]
    assert result["counts"] is None and result["documents"] is None
    assert "conversion_scope_inconsistent" in result["blockers"]
    assert not ({"inventory_hash", "inventory_rows", "inventory_bytes", "fingerprint"} & set(result))
    assert "private-owner" not in str(result)


def test_http_preflight_requires_durable_ack_configuration(monkeypatch):
    from types import SimpleNamespace
    from api.server import VincApp
    monkeypatch.setenv("VINC_TOPIC_CONVERSION", "1")
    app = SimpleNamespace(_durable=None)
    code, result = VincApp.write_topic_conversion(app, {"owner": SOURCE, "action": "preflight"})
    assert code == 503 and result["error"] == "conversion_requires_durable_ack"


def test_conversion_ack_does_not_enable_durability_for_ordinary_writes():
    from types import SimpleNamespace
    from api.server import VincApp
    calls = []
    app = SimpleNamespace(_durable=None, _conversion_durable=lambda job, result: calls.append(job.kind))
    for kind in ("ingest", "topic-conversion.preflight", "topic-conversion.status",
                 "topic-conversion.stage", "topic-conversion.release", "topic-conversion.cancel"):
        VincApp._ack_before_done(app, SimpleNamespace(kind=kind), {})
    assert calls == ["topic-conversion.stage", "topic-conversion.release", "topic-conversion.cancel"]


def test_existing_global_ack_is_not_published_twice_for_conversion():
    from types import SimpleNamespace
    from api.server import VincApp
    calls = []
    app = SimpleNamespace(_durable=lambda job, result: calls.append(job.kind),
                          _conversion_durable=lambda *args: pytest.fail("duplicate ACK"))
    for kind in ("ingest", "topic-conversion.stage"):
        VincApp._ack_before_done(app, SimpleNamespace(kind=kind), {})
    assert calls == ["ingest", "topic-conversion.stage"]


def test_failed_conversion_publication_never_reports_done():
    from types import SimpleNamespace
    from api.server import VincApp
    from api.jobs import JobQueue
    from store.persistence import DurableAckError
    def failed_publication(job, result):
        raise DurableAckError("synthetic publication failure")
    app = SimpleNamespace(_durable=None, _conversion_durable=failed_publication)
    queue = JobQueue(on_before_done=lambda job, result: VincApp._ack_before_done(app, job, result))
    try:
        job = queue.submit("topic-conversion.stage", lambda: {"status": "graph_committed"})
        assert job._done.wait(5)
        assert job.status == "error" and job.write_may_have_applied
    finally:
        queue.shutdown()

def conversion_app(store, bounded=None):
    from types import SimpleNamespace
    return SimpleNamespace(_durable=object(), store=store,
                           jobs=SimpleNamespace(run_sync=lambda kind, work: work()),
                           invalidate_owner=lambda owner: None,
                           _resume_bounded_conversion=bounded or (lambda *a, **k: pytest.fail("bounded executor reached")))


def route(app, action, **extra):
    from api.server import VincApp
    body = dict(owner=SOURCE, target=TARGET, topic=TOPIC, run=RUN, fingerprint="0" * 64, action=action, **extra)
    return VincApp.write_topic_conversion(app, body)


RETIRED = [(version, status, stamped) for version in (1, 2)
           for status in ("prepared", "graph_committed", "active", "cancelled")
           for stamped in ((True, False) if version == 1 else (True,))]


@pytest.mark.parametrize("version,status,stamped", RETIRED)
def test_retired_journal_is_refused_by_version_without_change(native, version, status, stamped):
    journal = {"source": SOURCE, "target": TARGET, "topic": TOPIC, "expected": "0" * 64,
               "indexes": [], "status": status}
    if stamped:
        journal["inventory_version"] = version
    tc._save(native, RUN, journal)
    before = fingerprint(read_snapshot(native))
    fenced = tc.fenced(native, SOURCE)
    assert fenced == (status not in ("active", "cancelled"))
    app = conversion_app(native)
    for action in ("stage", "status", "release", "cancel"):
        code, result = route(app, action)
        assert (code, result) == (409, {"status": "blocked", "error": f"conversion_journal_v{version}_retired"})
    with pytest.raises(TransferRefused) as refused:
        tc.check_supported(tc._get(native, RUN))
    message = str(refused.value)
    assert message.startswith(f"conversion_journal_v{version}_retired:")
    assert f"protocol {version} is retired" in message and "topic_journal_inventory" in message
    assert tc._get(native, RUN) == journal
    assert fingerprint(read_snapshot(native)) == before
    assert tc.fenced(native, SOURCE) == fenced and tc.fenced(native, TARGET) == fenced


@pytest.mark.parametrize("version", [1, 2])
def test_open_retired_journal_refuses_a_new_bounded_run_by_version(native, tmp_path, version):
    from types import SimpleNamespace
    from api.topic_conversion_jobs import bounded_step
    tc._save(native, "00000000-0000-4000-8000-000000000098",
             {"source": "user:elsewhere", "target": "team:00000000-0000-4000-8000-000000000003",
              "topic": "other", "expected": "0" * 64, "indexes": [], "status": "prepared",
              "inventory_version": version})
    before = fingerprint(read_snapshot(native))
    with pytest.raises(TransferRefused, match=f"conversion_journal_v{version}_retired"):
        bounded_step(native, SimpleNamespace(root=tmp_path / "durable", sequence=1), source=SOURCE,
                     target=TARGET, topic=TOPIC, run=RUN, expected="0" * 64, stamp=STAMP, allow_new=True)
    assert fingerprint(read_snapshot(native)) == before
    assert tc._get(native, RUN) is None


def test_current_version_has_no_single_transaction_executor():
    for name in ("stage", "release", "scoped_hash", "read_inventory", "exceeds_single_transaction"):
        assert not hasattr(tc, name)
    from api import topic_conversion_routes
    assert not hasattr(topic_conversion_routes, "exceeds_single_transaction")


def test_small_topic_preflight_signs_the_bounded_manifest_hash(native):
    from store.scoped_topic_inventory import read_scoped_inventory
    from store.topic_batch_manifest import authorized_hash
    check = tc.preflight(native, SOURCE, TOPIC)
    assert check["ready"] and check["inventory_version"] == 3 and check["documents"] == 1
    plan = tc.plan_conversion(read_scoped_inventory(native, source=SOURCE, target=tc.PREFLIGHT_TARGET, topic=TOPIC),
                              SOURCE, tc.PREFLIGHT_TARGET, TOPIC)
    assert check["fingerprint"] == authorized_hash(plan.before_hash, "retain")


def test_small_topic_stage_goes_to_the_bounded_executor(native):
    calls = []
    app = conversion_app(native, lambda *args, **kwargs: calls.append((args, kwargs)) or {"status": "pending", "run": RUN})
    assert route(app, "stage") == (200, {"status": "pending", "run": RUN})
    assert calls and calls[0][1] == {"allow_new": True}
    assert not tc.journals(native)


def test_cancel_before_stage_leaves_a_current_version_barrier(native, tmp_path):
    from types import SimpleNamespace
    from api.topic_conversion_batches import restore_terminal_visibility
    from api.topic_conversion_jobs import bounded_step
    before = fingerprint(read_snapshot(native))
    app = conversion_app(native)
    assert route(app, "cancel") == (200, {"status": "cancelled", "run": RUN})
    barrier = tc._get(native, RUN)
    assert barrier["inventory_version"] == 3 and barrier["status"] == "cancelled"
    assert tc.cancelled_before_stage(barrier)
    assert route(app, "stage") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "status") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "cancel") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "release") == (409, {"status": "blocked", "error": "run_not_committed"})
    assert bounded_step(native, SimpleNamespace(root=tmp_path / "durable", sequence=1), source=SOURCE,
                        target=TARGET, topic=TOPIC, run=RUN, expected="0" * 64, stamp=STAMP,
                        allow_new=True) == {"status": "cancelled", "run": RUN}
    assert restore_terminal_visibility(native, tmp_path / "durable") == {"verified": 0, "blocked": 0}
    assert not tc.fenced(native, SOURCE) and not tc.fenced(native, TARGET)
    assert tc._get(native, RUN) == barrier
    observed = read_snapshot(native)
    observed["meta"]["_SyncMeta"] = [r for r in observed["meta"]["_SyncMeta"] if not r["key"].startswith(tc.PREFIX)]
    assert fingerprint(observed) == before


def old_barrier_bytes():
    import json
    return json.dumps({"source": SOURCE, "target": TARGET, "topic": TOPIC, "indexes": [],
                       "expected": None, "status": "cancelled"}, sort_keys=True)


def test_barrier_written_before_retirement_still_reads_as_cancelled(native, tmp_path):
    from types import SimpleNamespace
    from api.topic_conversion_batches import restore_terminal_visibility
    from api.topic_conversion_jobs import bounded_step
    raw = old_barrier_bytes()
    assert raw == ('{"expected": null, "indexes": [], "source": "' + SOURCE + '", "status": "cancelled", '
                   '"target": "' + TARGET + '", "topic": "' + TOPIC + '"}')
    native.run("CREATE (m:_SyncMeta {key:$key, value:$value})", {"key": tc.PREFIX + RUN, "value": raw})
    before = fingerprint(read_snapshot(native))
    barrier = tc._get(native, RUN)
    assert tc.journal_protocol(barrier) == tc.PROTOCOL_V1 and tc.cancelled_before_stage(barrier)
    app = conversion_app(native)
    assert route(app, "cancel") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "stage") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "status") == (200, {"status": "cancelled", "run": RUN})
    assert route(app, "release") == (409, {"status": "blocked", "error": "run_not_committed"})
    assert tc.cancel(native, source=SOURCE, target=TARGET, topic=TOPIC, run=RUN) == {"status": "cancelled", "run": RUN}
    assert tc.status(native, source=SOURCE, target=TARGET, topic=TOPIC, run=RUN) == {"run": RUN, "status": "cancelled"}
    durable = SimpleNamespace(root=tmp_path / "durable", sequence=1)
    assert bounded_step(native, durable, source=SOURCE, target=TARGET, topic=TOPIC, run=RUN,
                        expected="0" * 64, stamp=STAMP, allow_new=True) == {"status": "cancelled", "run": RUN}
    with pytest.raises(TransferRefused, match="plan_stale"):
        bounded_step(native, durable, source=SOURCE, target=TARGET, topic=TOPIC,
                     run="00000000-0000-4000-8000-000000000098", expected="0" * 64, stamp=STAMP, allow_new=True)
    assert restore_terminal_visibility(native, tmp_path / "durable") == {"verified": 0, "blocked": 0}
    assert not tc.fenced(native, SOURCE) and not tc.fenced(native, TARGET)
    assert native.run("MATCH (m:_SyncMeta) WHERE m.key=$key RETURN m.value AS value",
                      {"key": tc.PREFIX + RUN})[0]["value"] == raw
    assert fingerprint(read_snapshot(native)) == before


@pytest.mark.parametrize("change", [{"expected": "0" * 64}, {"indexes": ["Chunk"]}, {"inventory_version": 1},
                                    {"inventory_version": 2}, {"after_hash": "0" * 64}, {"status": "prepared"}])
def test_near_barrier_retired_journal_stays_refused(native, change):
    import json
    journal = {**json.loads(old_barrier_bytes()), **change}
    tc._save(native, RUN, journal)
    before = fingerprint(read_snapshot(native))
    version = journal.get("inventory_version", 1)
    app = conversion_app(native)
    for action in ("stage", "status", "release", "cancel"):
        assert route(app, action) == (409, {"status": "blocked", "error": f"conversion_journal_v{version}_retired"})
    assert tc._get(native, RUN) == journal
    assert fingerprint(read_snapshot(native)) == before
