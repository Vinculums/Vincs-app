# -*- coding: utf-8 -*-
from __future__ import annotations

import pytest

from api import sync
from api import fragment as frag
from store.embedded_backend import import_driver
from tests.mcp.test_sync_chunk_every_part import (  # noqa: F401  (모듈 픽스처와 헬퍼)
    OWNER, export, has_base, hub_edge_pairs, hub_nodes, push, put_nodes, shrink, sync_cursor, wire)
from tests.mcp.test_sync_over_limit import DOMAIN, KEY, STAMP, World, world  # noqa: F401
from vinc_mcp import http_server

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="임베디드 드라이버(ladybug) 미설치")

BIG, SMALL = "concept:big-a", "concept:big-b"
EDGE = f"{BIG} -relates_to-> {SMALL}"


def join(world) -> None:
    res = frag.merge_fragment({"owner": OWNER, "nodes": [], "edges": [
        {"from": BIG, "to": SMALL, "type": "relates_to"}]}, store=world.dev)
    assert res["executed"], res


def two_big_ends(world, monkeypatch) -> None:
    shrink(monkeypatch, 6000)
    put_nodes(world, [BIG, SMALL], pad=2300)
    join(world)
    chunks = sync.chunk_bundle(export(world, 0))
    assert len(chunks) == 3 and max(wire(c) for c in chunks[:2]) <= http_server.MAX_BODY < wire(chunks[2])


def test_an_edge_chunk_the_hub_cannot_take_is_named_and_the_sync_goes_on(world, monkeypatch):
    two_big_ends(world, monkeypatch)
    put_nodes(world, ["concept:small"])
    world.reached.clear()
    out = push(world)
    assert len(out["held"]) == 1 and out["held"][0]["edges"] == [EDGE], out
    assert out["held"][0]["bytes"] > http_server.MAX_BODY == out["held"][0]["limit"]
    assert any(EDGE in w and "stays queued" in w for w in out["warnings"])
    assert hub_nodes(world) == {BIG, SMALL, "concept:small"} and hub_edge_pairs(world) == set()
    assert out["remote"]["chunks"] == 3
    assert sync_cursor(world) == out["cursor"] > 0
    assert has_base(world, BIG) and has_base(world, SMALL) and has_base(world, "concept:small")


def test_the_held_ends_come_again_and_the_edge_lands_once_they_fit(world, monkeypatch):
    two_big_ends(world, monkeypatch)
    first = push(world)
    cursor = sync_cursor(world)
    again = export(world)
    assert {BIG, SMALL} <= {n["id"] for n in again["nodes"]}, "보내지 않은 청크의 노드가 다음 델타에 없다"
    assert again["next_cursor"] > cursor and len(first["held"]) == 1

    second = push(world)
    assert len(second["held"]) == 1 and hub_edge_pairs(world) == set()

    put_nodes(world, [BIG, SMALL], pad=100)
    third = push(world)
    assert "held" not in third, third
    assert hub_edge_pairs(world) == {frozenset((BIG, SMALL))}


def test_a_node_that_reached_no_chunk_keeps_its_base(world, monkeypatch):
    shrink(monkeypatch, 3000)
    put_nodes(world, ["concept:huge"], pad=4000)
    put_nodes(world, ["concept:fine"])
    out = push(world)
    assert [h["nodes"] for h in out["held"]] == [["concept:huge"]]
    assert hub_nodes(world) == {"concept:fine"}
    assert has_base(world, "concept:fine") and not has_base(world, "concept:huge")
    assert "concept:huge" in {n["id"] for n in export(world)["nodes"]}, "다음 델타에 다시 실려야 한다"


def test_push_everything_counts_a_held_chunk_as_missing(world, monkeypatch):
    two_big_ends(world, monkeypatch)
    rep = sync.push_everything(world.dev, world.dev_cfg, owners=[OWNER], remote=world.remote)
    assert len(rep["held"]) == 1 and rep["held"][0]["edges"] == [EDGE]
    assert rep["missing"] >= 1 and any(EDGE in w for w in rep["warnings"])
    assert hub_nodes(world) == {BIG, SMALL}
