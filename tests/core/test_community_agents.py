import base64
import copy
import hashlib
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from api import community_agents as ca, fragment, packfile, query, roles as role_read
from api.server import VincApp
from api.cli_tools import _InProcessBridge
from vinc_mcp import roles
from test_decision_type import _fresh_store, _restore

OWNER = "user:0191f0aa-1111-7abc-8def-0123456789ab"
OTHER = "user:0191f0aa-2222-7abc-8def-0123456789ab"


def authored():
    snapshot = {"role": {"id": "concept:agent-fixture", "name": "agent-fixture", "label": "Fixture tutor",
        "domain": "agent", "tags": ["agent", "execute", "role"], "props": {
        "mission": "Explain a public fixture.", "tier": "execute", "rung": "fast", "never": ["Execute code"],
        "person_only": [{"action": "activate", "reason": "A person chooses adoption."}], "repos": ["Vinc"],
        "tools": ["Search"], "verify": "Inspect the entire result."}}, "prompt": "Full authored text\n``` nested ```\n끝",
        "tools": ["Search"], "references": [{"kind": "page", "community": str(uuid4()), "page": "fixture",
            "url": "/community/synthetic/p/fixture", "title": "Public fixture"}],
        "license": "CC-BY-SA-4.0"}
    share = str(uuid4())
    source = {"url": f"https://vincs.io/community/a/{share}/v/1", "share_id": share, "version": 1,
              "hash": ca.digest(snapshot), "author": {"handle": "fixture", "deleted": False}}
    return snapshot, source


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    monkeypatch.setenv("VINC_TOPIC_CONVERSION", "0")
    monkeypatch.setenv("VINC_STORE_SNAPSHOT", "")
    store, keep = _fresh_store()
    app = VincApp(store=store)
    try:
        yield store, app
    finally:
        app.jobs.shutdown()
        store.close()
        _restore(keep)


def save(app, snapshot, source, **kwargs):
    return app.import_community_agent({"owner": OWNER, "snapshot": snapshot, "source": source,
        "mutation_id": str(uuid4()), **kwargs})[1]


def render(snapshot, source, format):
    ca.validate(snapshot, source)
    return roles.render_community_export(snapshot, source, format, pack_encoder=packfile.to_bytes)


@pytest.mark.parametrize("format", ["claude", "gpt", "skill", "vincpack"])
def test_exports_preserve_full_contract_and_are_byte_deterministic(format):
    snapshot, source = authored()
    first = render(snapshot, source, format)
    reverse = copy.deepcopy(snapshot)
    reverse["role"]["props"] = dict(reversed(list(reverse["role"]["props"].items())))
    again = render(reverse, source, format)
    assert first == again
    content = base64.b64decode(first["content"]) if first["encoding"] == "base64" else first["content"].encode()
    assert first["content_hash"] == hashlib.sha256(content).hexdigest()
    if format == "vincpack":
        pack = packfile.from_bytes(content)
        assert pack["vinc_pack"] == first["pack_version"] == 2
        assert pack["manifest"]["required_reader"] == first["required_reader"] == {
            "capability": "community-agent-safe-import", "version": 2}
        assert first["legacy_import_compatible"] is False
        assert first["hash"] == source["hash"]
        props = pack["fragment"]["nodes"][0]["props"]
        assert props["shared_snapshot"] == snapshot
        assert props["community_source"] == source
        assert props["status"] == "proposed" and props["active"] is False
    else:
        assert roles.render_shell(snapshot["role"], exported=True) in first["content"]
        assert "agents_sync" not in first["content"] and "agents/roles.json" not in first["content"]
        assert snapshot["prompt"] in first["content"]
        assert ca.canonical(snapshot) in first["content"]
        assert source["url"] in first["content"]


@pytest.mark.parametrize("bad", [1.0, float("nan"), 2**53, "\ud800"])
def test_cross_language_canonical_rejects_ambiguous_values(bad):
    with pytest.raises(ValueError):
        ca.canonical({"field": bad})


@pytest.mark.parametrize("kind", ["page", "thread", "pack"])
def test_public_reference_exact_targets_and_no_private_url(kind):
    snapshot, source = authored()
    ref = {"kind": kind, "community": str(uuid4()), "title": "Public title"}
    if kind in {"page", "thread"}:
        ref.update(page="fixture", url="/community/synthetic/p/fixture")
    if kind in {"thread", "pack"}:
        ref["id"] = str(uuid4())
        ref["url"] = ref["url"] + "/talk/" + ref["id"] if kind == "thread" else "/community/packs/" + ref["id"]
    snapshot["references"] = [ref]
    source["hash"] = ca.digest(snapshot)
    ca.validate(snapshot, source)
    ref["url"] = "https://private.example/" + ref["url"]
    source["hash"] = ca.digest(snapshot)
    with pytest.raises(ValueError, match="reference_url"):
        ca.validate(snapshot, source)


def card():
    return {"id": "record:eval-card-fixture-2026-10-27-0a1b2c3d", "date": "2026-10-27",
            "suite": {"id": "fixture-suite", "hash": "a" * 64, "tasks": 40},
            "harness_version": "0.1.19", "store_fingerprint": "fixture-store",
            "results": [{"adapter": "langgraph", "model_family": "claude", "tasks": 40, "runs_per_task": 3,
                         "pass_1": {"k": 30, "n": 40}, "pass_k": {"k": 25, "n": 40}, "violation": None,
                         "fabrication": {"k": 0, "n": 40}, "cost_per_success_microusd": 12300, "skipped": 0}]}


def with_cards(*cards):
    snapshot, source = authored()
    snapshot["evalCards"] = list(cards)
    source["hash"] = ca.digest(snapshot)
    return snapshot, source


def test_eval_cards_travel_in_the_snapshot_and_its_exports():
    snapshot, source = with_cards(card())
    ca.validate(snapshot, source)
    out = render(snapshot, source, "claude")
    assert ca.canonical(snapshot["evalCards"]) in out["content"]
    plain, plain_source = authored()
    assert ca.digest(plain) == plain_source["hash"] != source["hash"]


@pytest.mark.parametrize("mutate,code", [
    (lambda c: c.update(rate=75), "eval_card"),
    (lambda c: c.update(id="record:other-1"), "eval_card"),
    (lambda c: c.update(date="27 Oct"), "eval_card"),
    (lambda c: c.update(date="\u0662\u0660\u0662\u0666-\u0661\u0660-\u0662\u0667"), "eval_card"),
    (lambda c: c["suite"].update(hash="nothex"), "eval_suite"),
    (lambda c: c.update(results=[]), "eval_results"),
    (lambda c: c["results"][0].update(cost_per_success_usd=12), "eval_cell"),
    (lambda c: c["results"][0].update(runs_per_task=0), "eval_cell"),
    (lambda c: c["results"][0].update(pass_1={"k": 41, "n": 40}), "eval_rate"),
    (lambda c: c["results"][0].update(pass_k={"k": 1, "n": 2, "rate": 0}), "eval_rate"),
])
def test_eval_cards_outside_the_shape_are_refused(mutate, code):
    bad = card()
    mutate(bad)
    snapshot, source = with_cards(bad)
    with pytest.raises(ValueError, match=code):
        ca.validate(snapshot, source)


def test_eval_card_list_bounds():
    for cards in ([], [card()] * 2, [dict(card(), id=f"record:eval-card-fixture-{i}") for i in range(6)]):
        snapshot, source = with_cards(*cards)
        with pytest.raises(ValueError, match="eval_card"):
            ca.validate(snapshot, source)


def test_a_taken_role_keeps_its_cards_before_activation(engine):
    store, app = engine
    snapshot, source = with_cards(card())
    result = save(app, snapshot, source)
    assert result["executed"], result
    props = query.node(result["node_id"], owner=OWNER, store=store)["node"]["props"]
    assert props["status"] == "proposed" and props["active"] is False
    assert props["shared_snapshot"]["evalCards"] == [card()]


def test_import_receipt_provenance_and_all_role_entrypoints_exclude_proposed(engine):
    store, app = engine
    snapshot, source = authored()
    op = str(uuid4())
    body = {"owner": OWNER, "snapshot": snapshot, "source": source, "mutation_id": op}
    result = app.import_community_agent(body)[1]
    assert result["executed"] and result["receipt"]["state"] == "committed", result
    node = query.node(result["node_id"], owner=OWNER, store=store)["node"]
    assert node["props"]["shared_snapshot"] == snapshot
    assert node["props"]["community_source"] == source
    assert role_read.read(result["node_id"], owner=OWNER, store=store)["found"] is False
    bridge = _InProcessBridge(app)
    bridge.owner = OWNER
    assert roles.list_prompts(bridge)["prompts"] == []
    with pytest.raises(ValueError, match="unknown prompt"):
        roles.get_prompt("agent-fixture", {}, bridge)
    assert app.import_community_agent(body)[1]["replayed"] is True
    assert query.node(result["node_id"], owner=OWNER, store=store)["node"]["rev"] == node["rev"]
    assert ca.import_result(store, owner=OTHER, mutation_id=op)["state"] == "unknown"
    changed = copy.deepcopy(body)
    changed["snapshot"]["prompt"] += " changed"
    changed["source"]["hash"] = ca.digest(changed["snapshot"])
    assert app.import_community_agent(changed)[1]["error"] == "operation_id_conflict"
    fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": result["node_id"], "type": "concept",
        "props": {**node["props"], "active": True}}]}, store=store)
    assert role_read.read(result["node_id"], owner=OWNER, store=store)["found"] is False
    fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": result["node_id"], "type": "concept",
        "props": {**node["props"], "active": True, "status": "authored"}}]}, store=store)
    assert role_read.read(result["node_id"], owner=OWNER, store=store)["found"] is True
    activated = roles.get_prompt("agent-fixture", {}, bridge)
    assert ca.canonical({"snapshot": snapshot, "source": source}) in activated["messages"][0]["content"]["text"]


def test_default_collisions_including_hash_prefix_preserve_existing_roles(engine):
    store, app = engine
    snapshot, source = authored()
    rid = snapshot["role"]["id"]
    occupied = [rid, rid + "-" + source["hash"][:6]]
    fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": i, "type": "concept", "title": "Keep me",
        "props": {"private": i}} for i in occupied]}, store=store)
    result = save(app, snapshot, source)
    assert result["executed"] and result["node_id"] == rid + "-" + source["hash"][:12], result
    for ident in occupied:
        assert query.node(ident, owner=OWNER, store=store)["node"]["title"] == "Keep me"
    other = app.import_community_agent({"owner": OTHER, "snapshot": snapshot, "source": source,
        "mutation_id": str(uuid4())})[1]
    assert other["executed"] and other["node_id"] == rid


def test_all_separate_alias_collisions_do_not_block_explicit_replace_preview(engine):
    store, app = engine
    snapshot, source = authored()
    rid = snapshot["role"]["id"]
    aliases = [rid] + [rid + "-" + source["hash"][:n] for n in [6, 12, 24, 64]]
    target = "concept:agent-explicit-target"
    fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": n, "type": "concept", "title": "Keep"}
        for n in aliases + [target]]}, store=store)
    with pytest.raises(ValueError, match="separate_id_collision"):
        ca.preview(store, owner=OWNER, snapshot=snapshot, source=source)
    preview = ca.preview(store, owner=OWNER, snapshot=snapshot, source=source, target_id=target)
    assert preview["node_id"] is None and preview["separate_error"] == "agent_separate_id_collision"
    result = save(app, snapshot, source, mode="replace", expected_target=preview["target"])
    assert result["executed"] and result["node_id"] == target
    assert all(query.node(n, owner=OWNER, store=store)["node"]["title"] == "Keep" for n in aliases)


def test_replace_exact_target_changed_deleted_and_two_editors(engine):
    store, app = engine
    snapshot, source = authored()
    rid = save(app, snapshot, source)["node_id"]
    expected = ca.preview(store, owner=OWNER, snapshot=snapshot, source=source)["target"]
    fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": rid, "type": "concept", "title": "Human edit"}]}, store=store)
    result = save(app, snapshot, source, mode="replace", expected_target=expected)
    assert result["error"] == "agent_target_changed" and result["rolled_back"] is True
    assert query.node(rid, owner=OWNER, store=store)["node"]["title"] == "Human edit"
    current = ca.preview(store, owner=OWNER, snapshot=snapshot, source=source)["target"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: save(app, snapshot, source, mode="replace", expected_target=current), range(2)))
    assert sum(r["executed"] for r in results) == 1, results
    before_delete = ca.preview(store, owner=OWNER, snapshot=snapshot, source=source)["target"]
    query.delete_node(rid, owner=OWNER, store=store)
    assert save(app, snapshot, source, mode="replace", expected_target=before_delete)["error"] == "agent_target_changed"


def test_preview_and_render_are_pure_and_invalid_input_does_not_write(engine):
    store, app = engine
    snapshot, source = authored()
    assert app.preview_community_agent({"owner": OWNER, "snapshot": snapshot, "source": source})[1]["target"] is None
    assert app.render_community_agent({"snapshot": snapshot, "source": source, "format": "claude"})[1]["executed"]
    assert not query.node(snapshot["role"]["id"], owner=OWNER, store=store)["found"]
    bad = copy.deepcopy(snapshot)
    bad["role"]["props"]["owner"] = "foreign"
    code, res = app.import_community_agent({"owner": OWNER, "snapshot": bad, "source": source,
        "mutation_id": str(uuid4())})
    assert code == 400 and "invalid_agent_props" in res["error"]
    code, res = app.import_community_agent({"owner": OWNER, "snapshot": snapshot, "source": source,
        "mutation_id": str(uuid4()), "mode": "replace"})
    assert code == 400 and "requires_target_snapshot" in res["error"]
    assert not query.node(snapshot["role"]["id"], owner=OWNER, store=store)["found"]


@pytest.mark.parametrize("namespaced", [False, True])
def test_downloaded_pack_uses_safe_import_and_replays_without_duplicate(engine, monkeypatch, namespaced):
    from api import share
    store, app = engine
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if namespaced else "off")
    snapshot, source = authored()
    file = render(snapshot, source, "vincpack")
    pack = packfile.from_bytes(base64.b64decode(file["content"]))
    owner = OWNER if namespaced else "user:local"
    original = snapshot["role"]["id"]
    fragment.merge_fragment({"owner": OTHER, "nodes": [{"id": original, "type": "concept", "title": "Foreign preserved"}]}, store=store)
    pack["fragment"]["nodes"][0]["props"].update(active=True, status="authored", owner=OTHER)
    first = app.jobs.run_sync("ingest:pack", lambda: share.import_share_pack(pack, owner=owner, store=store))
    assert first["executed"] and first["status"] == "proposed", first
    assert first["node_id"] == original if namespaced else first["node_id"] != original
    assert query.node(original, owner=OTHER, store=store)["node"]["title"] == "Foreign preserved"
    imported = query.node(first["node_id"], owner=owner, store=store)["node"]
    assert imported["props"]["active"] is False and "owner" not in imported["props"]
    again = app.jobs.run_sync("ingest:pack", lambda: share.import_share_pack(pack, owner=owner, store=store))
    assert again["replayed"] and again["node_id"] == first["node_id"]
    bad = copy.deepcopy(pack)
    bad["fragment"]["nodes"].append({"id": "concept:injected", "type": "concept"})
    assert share.import_share_pack(bad, owner=owner, store=store)["error"] == "invalid_community_agent_pack"
    assert not query.node("concept:injected", owner=owner, store=store)["found"]


def test_published_import_generation_restores_role_and_receipt(engine, tmp_path):
    from store import persistence, durable_generation
    from store.backend import open_store
    from store.config import load_config
    store, app = engine
    app._durable = persistence.DurableAck(lambda: store, app.cfg.data_dir, str(tmp_path / "snapshot"))
    app.jobs._on_before_done = app._ack_before_done
    snapshot, source = authored()
    result = save(app, snapshot, source)
    assert result["durability"] == "published_generation" and result["durable_sequence"] > 0, result
    app.jobs.run_sync("ingest:fragment", lambda: fragment.merge_fragment({"owner": OWNER, "nodes": [
        {"id": result["node_id"], "type": "concept", "title": "Recipient edited title"}]}, store=store))
    destination = str(tmp_path / "restored" / "graph")
    assert durable_generation.restore(app._durable.root, destination).startswith("restored:")
    restored = open_store(load_config({"data_dir": destination}))
    try:
        node = query.node(result["node_id"], owner=OWNER, store=restored)["node"]
        assert node["props"]["shared_snapshot"] == snapshot and node["props"]["community_source"] == source
        status = ca.import_result(restored, owner=OWNER, mutation_id=result["operation_id"], durability_root=app._durable.root)
        assert status["state"] == "committed" and status["result"]["source_hash"] == source["hash"]
        assert status["durability"] == "published_generation" and status["durable_sequence"] > 0
        assert node["title"] == "Recipient edited title"
        from api import operation_receipts
        assert operation_receipts.status(restored, owner=OWNER, operation_id=result["operation_id"])["durability"] == "not_checked"
        assert ca.import_result(restored, owner=OTHER, mutation_id=result["operation_id"])["state"] == "unknown"
    finally:
        restored.close()


def test_actual_scoped_publisher_and_boot_restore_preserve_agent_proof_with_global_ack_off(monkeypatch, tmp_path):
    from store import persistence
    from store.backend import open_store
    from store.config import load_config
    snapshot_path = str(tmp_path / "persistent")
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    monkeypatch.delenv("VINC_DURABLE_ACK", raising=False)
    monkeypatch.setenv("VINC_TOPIC_CONVERSION", "1")
    monkeypatch.setenv("VINC_STORE_SNAPSHOT", snapshot_path)
    monkeypatch.setenv("VINC_STORE_SNAPSHOT_EVERY", "60")
    monkeypatch.delenv("CONTAINER_APP_REVISION", raising=False)
    store, keep = _fresh_store()
    app = VincApp(store=store)
    restored = None
    try:
        assert app._durable is None and app._conversion_durable is not None
        assert persistence.save_snapshot(store, snapshot_path) == "ok"
        snapshot, source = authored()
        mutation = str(uuid4())
        result = app.import_community_agent({"owner": OWNER, "snapshot": snapshot, "source": source,
            "mutation_id": mutation})[1]
        assert result["durability"] == "published_generation"
        assert app._conversion_durable.publishes == 2 and result["durable_sequence"] == 2
        status = app.read_community_agent_result({"owner": OWNER, "mutation_id": mutation})[1]
        assert status["state"] == "committed" and status["durability"] == "published_generation"
        destination = str(tmp_path / "replacement")
        assert persistence.restore_newest(destination, snapshot_path) == "restored-generation:2"
        restored = open_store(load_config({"data_dir": destination}))
        node = query.node(result["node_id"], owner=OWNER, store=restored)["node"]
        assert node["props"]["shared_snapshot"] == snapshot
        assert node["props"]["community_source"] == source
        assert node["props"]["status"] == "proposed" and node["props"]["active"] is False
        receipt = ca.import_result(restored, owner=OWNER, mutation_id=mutation,
            durability_root=app._conversion_durable.root)
        assert receipt["request_hash"] == status["request_hash"]
        assert receipt["state"] == "committed" and receipt["applied"] is True
        assert receipt["result"]["source_hash"] == source["hash"]
        assert receipt["durability"] == "published_generation" and receipt["durable_sequence"] == 2
        assert not persistence.durable_ack_enabled()
        app.jobs.run_sync("ingest:fragment", lambda: fragment.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "concept:ordinary-after-agent", "type": "concept", "title": "Ordinary write"}]}, store=store))
        assert app._conversion_durable.publishes == 2
    finally:
        if restored is not None:
            restored.close()
        app.jobs.shutdown()
        store.close()
        _restore(keep)


def test_lost_ack_reconciles_same_version_without_duplicate(engine):
    from api.jobs import JobError
    from store.persistence import DurableAckError
    store, app = engine
    snapshot, source = authored()
    body = {"owner": OWNER, "snapshot": snapshot, "source": source, "mutation_id": str(uuid4())}
    def lose_ack(job, result):
        raise DurableAckError("Synthetic lost publication acknowledgement")
    app.jobs._on_before_done = lose_ack
    with pytest.raises(JobError) as caught:
        app.import_community_agent(body)
    assert caught.value.write_may_have_applied
    status = ca.import_result(store, owner=OWNER, mutation_id=body["mutation_id"])
    assert status["state"] == "committed" and status["result"]["source_hash"] == source["hash"]
    app.jobs._on_before_done = None
    again = app.import_community_agent(body)[1]
    assert again["replayed"] and again["node_id"] == snapshot["role"]["id"]
    assert query.node(again["node_id"], owner=OWNER, store=store)["node"]["rev"] == status["result"]["rev"]


@pytest.mark.parametrize("failure", [1, 2])
def test_failed_generation_publication_is_unknown_and_retry_does_not_duplicate(engine, tmp_path, failure):
    from api.jobs import JobError
    from store import persistence
    store, app = engine
    actual = persistence.DurableAck(lambda: store, app.cfg.data_dir, str(tmp_path / "snap"))
    class Fault:
        sequence = 0
        calls = 0
        def __call__(self, job, result):
            self.calls += 1
            if self.calls == failure:
                raise persistence.DurableAckError("Synthetic publish fault")
            actual(job, result)
            self.sequence = actual.sequence
    app._durable = Fault()
    app.jobs._on_before_done = app._ack_before_done
    snapshot, source = authored()
    body = {"owner": OWNER, "snapshot": snapshot, "source": source, "mutation_id": str(uuid4())}
    with pytest.raises(JobError) as caught:
        app.import_community_agent(body)
    assert caught.value.write_may_have_applied
    uncertain = ca.import_result(store, owner=OWNER, mutation_id=body["mutation_id"], durability_root=actual.root)
    assert uncertain["state"] == "committed"
    assert uncertain["durability"] == "not_checked"
    app._durable = actual
    again = app.import_community_agent(body)[1]
    assert again["replayed"] and again["durability"] == "published_generation"
    recovered = ca.import_result(store, owner=OWNER, mutation_id=body["mutation_id"], durability_root=actual.root)
    assert recovered["durability"] == "published_generation"
    assert query.node(again["node_id"], owner=OWNER, store=store)["node"]["rev"] == uncertain["result"]["rev"]


@pytest.mark.parametrize("namespaced", [False, True])
def test_exact_v097_import_boundary_refuses_agent_v2_and_keeps_ordinary_v1(engine, monkeypatch, namespaced):
    from pathlib import Path
    from types import SimpleNamespace
    from api import share
    store, app = engine
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if namespaced else "off")
    owner = OWNER if namespaced else "user:local"
    snapshot, source = authored()
    ident = snapshot["role"]["id"]
    fragment.merge_fragment({"owner": owner, "nodes": [{"id": ident, "type": "concept",
        "title": "Existing native role", "props": {"active": True, "private": "Keep"}}]}, store=store)
    before = query.node(ident, owner=owner, store=store)["node"]
    raw = base64.b64decode(render(snapshot, source, "vincpack")["content"])
    pack = packfile.from_bytes(raw)
    calls = []
    def actual_merge(*args, **kwargs):
        calls.append(args[0])
        return fragment.merge_fragment(*args, **kwargs)
    namespace = {"PACK_VERSION": 1, "frag": SimpleNamespace(merge_fragment=actual_merge)}
    legacy = Path(__file__).parents[1] / "fixtures" / "v097_share_import.py"
    text = legacy.read_text(encoding="utf-8")
    boundary = text[text.index("def import_share_pack"):]
    assert hashlib.sha256(boundary.encode()).hexdigest() == "e3a44d068645fa56a1fc6befe2f7d36f49c25f31f08d3788990c721bc4ad8a13"
    exec(compile(boundary, str(legacy), "exec"), namespace)
    refused = namespace["import_share_pack"](pack, owner=owner, store=store)
    assert not refused["executed"] and "unsupported pack version: 2" in refused["error"]
    assert calls == [] and query.node(ident, owner=owner, store=store)["node"] == before
    ordinary = {"vinc_pack": 1, "kind": "share", "fragment": {"nodes": [
        {"id": "concept:ordinary-control", "type": "concept", "title": "Ordinary v1"}], "edges": []}}
    assert namespace["import_share_pack"](ordinary, owner=owner, store=store)["executed"]
    assert len(calls) == 1
    assert share.import_share_pack(ordinary, owner=owner, store=store)["executed"]
    assert query.node(ident, owner=owner, store=store)["node"] == before
    applied = app.jobs.run_sync("ingest:pack", lambda: share.import_share_pack(pack, owner=owner, store=store))
    assert applied["executed"] and applied["node_id"] != ident
    assert query.node(ident, owner=owner, store=store)["node"] == before


@pytest.mark.parametrize("corruption", ["version", "unmarked", "top", "manifest", "reader", "fragment",
    "node", "props", "source", "snapshot_hash", "license"])
def test_agent_v2_codec_rejects_unsupported_or_ambiguous_contract(corruption, engine):
    from api import share
    store, _ = engine
    snapshot, source = authored()
    pack = packfile.from_bytes(base64.b64decode(render(snapshot, source, "vincpack")["content"]))
    clean = copy.deepcopy(pack)
    if corruption == "version": pack["vinc_pack"] = 1
    elif corruption == "unmarked": pack["kind"] = "share"
    elif corruption == "top": pack["documents"] = []
    elif corruption == "manifest": pack["manifest"]["extra"] = True
    elif corruption == "reader": pack["manifest"]["required_reader"]["version"] = True
    elif corruption == "fragment": pack["fragment"]["unknown"] = True
    elif corruption == "node": pack["fragment"]["nodes"][0]["unknown"] = True
    elif corruption == "props": pack["fragment"]["nodes"][0]["props"]["unknown"] = True
    elif corruption == "source": pack["fragment"]["nodes"][0]["props"]["community_source"]["author"]["handle"] = "Changed"
    elif corruption == "snapshot_hash": pack["fragment"]["nodes"][0]["props"]["shared_snapshot"]["prompt"] += "Changed"
    elif corruption == "license": pack["manifest"]["license"] = "MIT"
    assert not share.import_share_pack(pack, owner=OWNER, store=store)["executed"]
    assert not query.node(snapshot["role"]["id"], owner=OWNER, store=store)["found"]
    with pytest.raises(ValueError, match="inspection_refused"):
        ca.inspect_pack({"encoding": "base64", "content": base64.b64encode(ca.canonical(pack).encode()).decode()})
    assert ca.inspect_pack({"encoding": "base64", "content": base64.b64encode(packfile.to_bytes(clean)).decode()})["pack"] == clean


@pytest.mark.parametrize("namespaced", [False, True])
def test_mixed_inbox_agent_v2_and_ordinary_v1_records_outcomes_and_replays(engine, monkeypatch, tmp_path, namespaced):
    from api import share
    store, app = engine
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if namespaced else "off")
    owner = OWNER if namespaced else "user:local"
    snapshot, source = authored()
    original = snapshot["role"]["id"]
    fragment.merge_fragment({"owner": owner, "nodes": [{"id": original, "type": "concept", "title": "Keep"}]}, store=store)
    raw = base64.b64decode(render(snapshot, source, "vincpack")["content"])
    (tmp_path / "a-agent.vincpack").write_bytes(raw)
    (tmp_path / "b-ordinary.vincpack").write_bytes(packfile.to_bytes({"vinc_pack": 1, "kind": "share",
        "fragment": {"nodes": [{"id": "concept:inbox-control", "type": "concept", "title": "Control"}], "edges": []}}))
    result = app.jobs.run_sync("ingest:pack", lambda: share.scan_inbox(str(tmp_path), owner=owner, store=store))
    assert result["executed"] and not result["errors"] and len(result["imported"]) == 2, result
    agent, ordinary = result["imported"]
    assert agent["kind"] == "community-agent-import" and "merged" not in agent
    assert agent["status"] == "proposed" and agent["node_id"] != original
    assert ordinary["merged"]["nodes"] == {"created": 1, "matched": 0}
    assert (tmp_path / "a-agent.vincpack.done").exists() and (tmp_path / "b-ordinary.vincpack.done").exists()
    node = query.node(agent["node_id"], owner=owner, store=store)["node"]
    assert node["props"]["active"] is False
    assert query.node(original, owner=owner, store=store)["node"]["title"] == "Keep"
    (tmp_path / "c-agent.vincpack").write_bytes(raw)
    replay = app.jobs.run_sync("ingest:pack", lambda: share.scan_inbox(str(tmp_path), owner=owner, store=store))
    assert not replay["errors"] and replay["imported"][0]["replayed"] is True
    assert replay["imported"][0]["operation_id"] == agent["operation_id"]
    assert query.node(agent["node_id"], owner=owner, store=store)["node"] == node
    assert share.scan_inbox(str(tmp_path), owner=owner, store=store)["imported"] == []


def test_pack_inspection_uses_primary_reader_and_bounds_before_inflation():
    import io
    import zipfile
    ordinary = {"vinc_pack": 1, "kind": "share", "manifest": {}, "fragment": {"nodes": [], "edges": []}}
    raw = packfile.to_bytes(ordinary)
    assert ca.inspect_pack({"encoding": "base64", "content": base64.b64encode(raw).decode()})["pack"] == ordinary
    cases = [b"PK broken", b"{}"]
    for name, content in [("../../manifest.json", "{}"), ("documents/0001.json", "x" * (4 * 1024 * 1024 + 1))]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", '{"vinc_pack":1}')
            z.writestr(name, content)
        cases.append(buf.getvalue())
    from api.operation_receipts import canonical
    body = {"vinc_pack": 1, "kind": "share", "manifest": {"text": ""}}
    piece = canonical(ordinary["fragment"])
    body["manifest"]["text"] = "a" * (4 * 1024 * 1024 - 10 - len(canonical(body)) - len(piece))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", canonical(body))
        z.writestr("fragment.json", piece)
    cases.append(buf.getvalue())
    for bad in cases:
        with pytest.raises(ValueError):
            ca.inspect_pack({"encoding": "base64", "content": base64.b64encode(bad).decode()})


def test_a_community_agent_cannot_land_on_a_host_adapter_node(engine):
    store, app = engine
    snapshot, source = authored()
    host = "concept:agent-host-claude-code"
    snapshot["role"].update(id=host, name="agent-host-claude-code")
    source["hash"] = ca.digest(snapshot)
    code, res = app.import_community_agent({"owner": OWNER, "snapshot": snapshot, "source": source,
        "mutation_id": str(uuid4())})
    assert code == 400 and "invalid_agent_identity" in res["error"], res
    plain, plain_source = authored()
    with pytest.raises(ValueError, match="invalid_agent_target"):
        ca.preview(store, owner=OWNER, snapshot=plain, source=plain_source, target_id=host)
    assert not query.node(host, owner=OWNER, store=store)["found"]


def test_eval_cards_accept_valid_trace_ref_and_reject_invalid_trace_ref():
    tr = {"sha256": "b" * 64, "bytes": 1024, "name": "trace-2026.jsonl"}
    snapshot, source = with_cards({**card(), "trace_ref": tr})
    ca.validate(snapshot, source)
    for bad in (
        "trace.jsonl",
        {},
        {"sha256": "b" * 64, "bytes": 1024},
        {"sha256": "b" * 64, "bytes": 1024, "name": "trace.jsonl", "uri": "https://example.test/x"},
        {"sha256": "B" * 64, "bytes": 1024, "name": "trace.jsonl"},
        {"sha256": "b" * 64, "bytes": -1, "name": "trace.jsonl"},
        {"sha256": "b" * 64, "bytes": True, "name": "trace.jsonl"},
        {"sha256": "b" * 64, "bytes": 1, "name": "dir/trace.jsonl"},
        {"sha256": "b" * 64, "bytes": 1, "name": "dir\\trace.jsonl"},
        {"sha256": "b" * 64, "bytes": 1, "name": "."},
        {"sha256": "b" * 64, "bytes": 1, "name": ".."},
        {"sha256": "b" * 64, "bytes": 1, "name": ""},
        {"sha256": "b" * 64, "bytes": 1, "name": "a" * 201},
        {"sha256": "b" * 64, "bytes": 1, "name": "bad\x00name"},
        {"sha256": "b" * 64, "bytes": 1, "name": "bad\nname"},
        {"sha256": "b" * 64, "bytes": 1, "name": "bad\x7fname"},
        {"sha256": "b" * 64, "bytes": 1, "name": "bad\x9fname"},
    ):
        s, src = with_cards({**card(), "trace_ref": bad})
        with pytest.raises(ValueError, match="invalid_agent_eval_card"):
            ca.validate(s, src)


def test_normalize_eval_cards_handles_single_and_multi_role_rows_and_rejects_bad_inputs():
    tr = {"sha256": "c" * 64, "bytes": 256, "name": "run.jsonl"}
    reader_card = {
        "id": "record:eval-card-fixture-2026-10-27-0a1b2c3d",
        "title": "Eval card 2026-10-27",
        "role": "concept:agent-fixture",
        "date": "2026-10-27",
        "current": True,
        "valid_until": "",
        "suite": {"id": "fixture-suite", "hash": "a" * 64, "tasks": 40},
        "results": [{
            "adapter": "langgraph",
            "model_family": "claude",
            "tasks": 40,
            "runs_per_task": 3,
            "pass_1": {"k": 30, "n": 40, "rate": 0.75},
            "pass_k": {"k": 25, "n": 40, "rate": 0.625},
            "violation": None,
            "fabrication": {"k": 1, "n": 40, "rate": 0.025},
            "cost_per_success_usd": 0.0412,
            "skipped": 0,
        }],
        "frontier": [{"label": "brief", "success": 0.75, "tokens_in_mean": 5000.0}],
        "harness_version": "",
        "store_fingerprint": "fixture-store",
        "trace_ref": tr,
    }
    original = copy.deepcopy(reader_card)
    out = ca.normalize_eval_cards([reader_card], role_id="concept:agent-fixture")
    assert reader_card == original
    assert out == [{
        "id": "record:eval-card-fixture-2026-10-27-0a1b2c3d",
        "date": "2026-10-27",
        "suite": {"id": "fixture-suite", "hash": "a" * 64, "tasks": 40},
        "store_fingerprint": "fixture-store",
        "trace_ref": tr,
        "results": [{
            "adapter": "langgraph",
            "model_family": "claude",
            "tasks": 40,
            "runs_per_task": 3,
            "pass_1": {"k": 30, "n": 40},
            "pass_k": {"k": 25, "n": 40},
            "violation": None,
            "fabrication": {"k": 1, "n": 40},
            "cost_per_success_microusd": 41200,
            "skipped": 0,
        }],
    }]
    snapshot, source = with_cards(*out)
    ca.validate(snapshot, source)

    second_card = {
        **reader_card,
        "id": "record:eval-card-checker-2026-10-27-11223344",
        "role": "concept:agent-checker",
        "results": [{
            "adapter": "claude-code",
            "model_family": "claude",
            "pass_1": {"k": 10, "n": 10, "rate": 1.0},
            "cost_per_success_usd": None,
        }],
    }
    multi = ca.normalize_eval_cards([reader_card, second_card], role_ids={"concept:agent-fixture", "concept:agent-checker"})
    assert len(multi) == 2 and multi[1]["results"][0]["cost_per_success_microusd"] is None

    with pytest.raises(ValueError, match="invalid_agent_eval_cards"):
        ca.normalize_eval_cards([])
    with pytest.raises(ValueError, match="invalid_agent_eval_card"):
        ca.normalize_eval_cards([{**reader_card, "current": False}], role_id="concept:agent-fixture")
    with pytest.raises(ValueError, match="invalid_agent_eval_card"):
        ca.normalize_eval_cards([reader_card], role_id="concept:agent-other")
    with pytest.raises(ValueError, match="invalid_agent_eval_card"):
        ca.normalize_eval_cards([reader_card], role_ids={"concept:agent-other"})
    for bad_usd in (True, float("nan"), float("inf"), -0.01, "0.04"):
        bad_row = copy.deepcopy(reader_card)
        bad_row["results"][0]["cost_per_success_usd"] = bad_usd
        with pytest.raises(ValueError, match="invalid_agent_eval_cell"):
            ca.normalize_eval_cards([bad_row])
