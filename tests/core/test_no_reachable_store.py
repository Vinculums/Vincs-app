from __future__ import annotations

from contextlib import ExitStack
from unittest import mock

import pytest

from api import decide_read, diagnose, graph_edit, merge_candidates, nav, neighbors, node_read
from store import querybase
from store.config import load_config
from vinc_rag import retrieval

OWNER = "user:no-store"
MSG = "no reachable store"

_OPENERS = (graph_edit, neighbors, node_read, nav, diagnose, merge_candidates, decide_read,
            querybase, retrieval)

NOTE = ("note", {"executed": False, "note": MSG}, ("error",))
NOTE_ERROR = ("note+error", {"executed": False, "note": MSG, "error": MSG}, ())
ERROR = ("error", {"executed": False, "error": MSG}, ("note",))


def _ledger_tail(**kw):
    by_id = {"concept:a": {"domain": "d", "ts": "", "episodic": True, "record": False,
                           "degree": 0, "gateway": False}}
    with mock.patch.object(nav, "_ledger_classify", return_value=(by_id, "domain", None)):
        return nav.ledger_drilldown(owner=OWNER, domain="d", mark="episodic", **kw)


def _search_with_rows(**kw):
    with mock.patch.object(node_read._retrieval, "search",
                           return_value={"rows": [{"doc_id": "d1"}], "node_hits": []}):
        return node_read.search("q", owner=OWNER, **kw)


SURFACES = {
    "graph_edit.rename_domain": (
        lambda **kw: graph_edit.rename_domain(owner=OWNER, old="a", new="b", **kw), ERROR, 1),
    "graph_edit.delete_edge": (
        lambda **kw: graph_edit.delete_edge("concept:a", "relates_to", "concept:b",
                                            owner=OWNER, **kw), NOTE_ERROR, 1),
    "graph_edit.delete_node": (
        lambda **kw: graph_edit.delete_node("concept:a", owner=OWNER, **kw), NOTE_ERROR, 1),
    "graph_edit.merge_nodes": (
        lambda **kw: graph_edit.merge_nodes("concept:a", "concept:b", owner=OWNER, **kw),
        NOTE_ERROR, 1),
    "graph_edit.purge_owner": (
        lambda **kw: graph_edit.purge_owner(OWNER, **kw), NOTE_ERROR, 1),
    "graph_edit.owner_stats": (
        lambda **kw: graph_edit.owner_stats(**kw), NOTE_ERROR, 1),
    "neighbors._domain_neighbors": (
        lambda **kw: neighbors._domain_neighbors("domain:x", owner=OWNER, limit=None, **kw),
        NOTE_ERROR, 1),
    "neighbors.node_edges": (
        lambda **kw: neighbors.node_edges(node="concept:a", owner=OWNER, **kw), NOTE, 1),
    "node_read.node_context": (
        lambda **kw: node_read.node_context(owner=OWNER, node="concept:a", **kw), NOTE, 2),
    "node_read._node_context": (
        lambda **kw: node_read._node_context(owner=OWNER, node="concept:a", **kw), NOTE, 1),
    "nav.edge_context": (
        lambda **kw: nav.edge_context(owner=OWNER, src="concept:a", dst="concept:b",
                                      etype="RELATED_TO", **kw), NOTE, 1),
    "nav.nav_tree": (lambda **kw: nav.nav_tree(owner=OWNER, **kw), NOTE, 1),
    "nav.docs_in_range": (
        lambda **kw: nav.docs_in_range(owner=OWNER, start="2026-01-01", end="2026-02-01", **kw),
        NOTE, 1),
    "nav._ledger_by_concept": (
        lambda cfg=None, store=None: nav._ledger_by_concept(
            {"c": {"domain": "d"}}, owner=OWNER, scope="all", cfg=cfg, store=store),
        NOTE, 1),
    "nav.ledger_drilldown": (_ledger_tail, NOTE, 1),
    "diagnose.component_diagnosis": (
        lambda **kw: diagnose.component_diagnosis(owner=OWNER, **kw), NOTE, 1),
    "diagnose.claim_diagnosis": (
        lambda **kw: diagnose.claim_diagnosis(owner=OWNER, **kw), NOTE, 1),
    "diagnose.communities": (lambda **kw: diagnose.communities(owner=OWNER, **kw), NOTE, 1),
    "diagnose.community_context": (
        lambda **kw: diagnose.community_context(owner=OWNER, node="concept:a", **kw), NOTE, 1),
    "merge_candidates.list_merge_rejections": (
        lambda **kw: merge_candidates.list_merge_rejections(owner=OWNER, **kw), NOTE, 1),
    "merge_candidates.reject_merge_pair": (
        lambda **kw: merge_candidates.reject_merge_pair(owner=OWNER, a_id="concept:a",
                                                        b_id="concept:b", **kw), NOTE_ERROR, 1),
    "merge_candidates.suggest_merge_candidates": (
        lambda **kw: merge_candidates.suggest_merge_candidates(owner=OWNER, **kw), NOTE, 2),
    "decide_read.decide_paths": (
        lambda **kw: decide_read.decide_paths(["repo:path"], owner=OWNER, **kw), NOTE, 1),
    "node_read.search": (_search_with_rows, ("cited", None, None), 1),
}


class _Store:

    def __init__(self) -> None:
        self.closed = 0

    def run(self, *_args, **_kwargs):
        return []

    def close(self) -> None:
        self.closed += 1


def _patch_openers(stack: ExitStack, make):
    opened: list = []

    def opener(*_a, **_k):
        store = make()
        opened.append(store)
        return store

    for mod in _OPENERS:
        stack.enter_context(mock.patch.object(mod, "open_store", opener))
    return opened


@pytest.mark.parametrize("name", list(SURFACES))
def test_no_reachable_store_answers(name):
    call, shape, opens = SURFACES[name]
    with ExitStack() as stack:
        opened = _patch_openers(stack, lambda: None)
        got = call()
        if shape[0] == "cited":
            assert got["rows"] == [{"doc_id": "d1", "cite_id": None,
                                    "cite_unavailable": "document mirror missing or unreadable"}]
            assert "citation_error" not in got
        else:
            _, present, absent = shape
            for key, value in present.items():
                assert got.get(key) == value, (name, key, got)
            for key in absent:
                assert key not in got, (name, key, got)
    assert len(opened) == opens, (name, len(opened))


@pytest.mark.parametrize("name", list(SURFACES))
def test_injected_store_is_never_closed(name, tmp_path):
    call, _shape, _opens = SURFACES[name]
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    store = _Store()
    with ExitStack() as stack:
        _patch_openers(stack, _Store)
        try:
            call(cfg=cfg, store=store)
        except Exception:
            pass
    assert store.closed == 0, name


@pytest.mark.parametrize("name", list(SURFACES))
def test_opened_store_is_closed_exactly_once(name, tmp_path):
    call, _shape, _opens = SURFACES[name]
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    with ExitStack() as stack:
        opened = _patch_openers(stack, _Store)
        try:
            call(cfg=cfg)
        except Exception:
            pass
    assert opened, name
    assert [s.closed for s in opened] == [1] * len(opened), name
