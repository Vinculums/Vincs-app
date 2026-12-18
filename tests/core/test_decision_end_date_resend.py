from api import fragment, type_contract
from store import pkns
from tests.core.test_type_cache import seeded, ratify, T  # noqa: F401
from tests.core.test_space_shape_write import env, store  # noqa: F401
from tests.core.test_type_contract import OWNER, RATIFY, about, decision, tconcept, write


def _vu(st, nid):
    r = st.run("MATCH (d:Decision) WHERE d.decision_id = $i RETURN d.valid_until_date AS vu",
               {"i": pkns.key(OWNER, nid)})
    return r[0].get("vu") if r else "MISSING"


def _put(st, title, props):
    return fragment.merge_fragment({"owner": OWNER, "nodes": [{"id": "decision:plain-x", "type": "decision",
                                                               "title": title,
                                                               "props": {"valid_from": "2026-12-01", **props}}],
                                    "edges": []},
                                   store=st, authored=True)


def test_resend_without_valid_until_keeps_end_date(store):
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    assert _vu(store, "decision:plain-x") is not None
    _put(store, "Plain x edited", {"why": "w2"})
    assert str(_vu(store, "decision:plain-x")) == "2026-12-03"


def test_explicit_null_or_empty_clears_end_date(store):
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    _put(store, "Plain x", {"why": "w", "valid_until": None})
    assert _vu(store, "decision:plain-x") is None
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    _put(store, "Plain x", {"why": "w", "valid_until": ""})
    assert _vu(store, "decision:plain-x") is None


def test_new_date_replaces_end_date(store):
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-09"})
    assert str(_vu(store, "decision:plain-x")) == "2026-12-09"


def test_refused_supersede_drops_resent_old_decision(seeded):
    write(seeded, [tconcept("old")])
    ratify(seeded, "decision:type-old", T("old"), valid_until="2026-12-03")
    old = decision("decision:type-old", **RATIFY)
    old["title"] = "changed by the refused write"
    res = fragment.merge_fragment({"owner": OWNER, "nodes": [decision("decision:type-old-v2", **RATIFY), old],
                                   "edges": [about("decision:type-old-v2", T("old")),
                                             {"from": "decision:type-old-v2", "to": "decision:type-old",
                                              "type": "supersedes"}]},
                                  store=seeded, authored=True, ratify_origin="local_owner")
    warns = res.get("warnings", [])
    assert [w for w in warns if w.startswith("type_decision_refused: decision:type-old:")], warns
    row = seeded.run("MATCH (d:Decision) WHERE d.decision_id = $i RETURN d.title AS t",
                     {"i": pkns.key(OWNER, "decision:type-old")})
    assert row[0]["t"] != "changed by the refused write"
    assert _vu(seeded, "decision:type-old") is not None
    assert not type_contract.decision_open(seeded, OWNER, "decision:type-old")


def test_sync_snapshot_without_end_date_clears_it(store):
    from api import sync
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    node = sync._merged_fragment_node("Decision", "decision:plain-x", "decision",
                                      {"title": "Plain x", "props": {"why": "w"}})
    fragment.merge_fragment({"owner": OWNER, "nodes": [node], "edges": []}, store=store,
                            stamp_edges=False, keep_origin=True)
    assert _vu(store, "decision:plain-x") is None


def test_share_import_without_end_date_clears_it(store):
    from api import share
    _put(store, "Plain x", {"why": "w", "valid_until": "2026-12-03"})
    pack = {"vinc_pack": share.PACK_VERSION,
            "fragment": {"nodes": [{"id": "decision:plain-x", "type": "decision", "title": "Plain x",
                                    "props": {"why": "w"}}], "edges": []}}
    res = share.import_share_pack(pack, owner=OWNER, store=store)
    assert res.get("executed") is not False, res
    assert _vu(store, "decision:plain-x") is None


def test_share_import_without_props_clears_end_date(store):
    from api import share
    _put(store, "Plain x", {"valid_until": "2026-12-03"})
    pack = {"vinc_pack": share.PACK_VERSION,
            "fragment": {"nodes": [{"id": "decision:plain-x", "type": "decision", "title": "Plain x"}],
                         "edges": []}}
    res = share.import_share_pack(pack, owner=OWNER, store=store)
    assert res.get("executed") is not False, res
    assert _vu(store, "decision:plain-x") is None


def test_share_export_carries_props_for_a_decision_without_props(store):
    from api import share
    _put(store, "Plain x", {"valid_until": "2026-12-03"})
    _put(store, "Plain x", {"valid_until": None})
    pack = share.build_share_pack(owner=OWNER, ids=["decision:plain-x"], store=store)
    found = [n for n in pack["fragment"]["nodes"] if n["id"] == "decision:plain-x"]
    assert found and isinstance(found[0].get("props"), dict), pack["fragment"]["nodes"]
