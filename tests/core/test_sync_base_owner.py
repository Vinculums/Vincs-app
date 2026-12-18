# -*- coding: utf-8 -*-
from __future__ import annotations

import json

import pytest

from api import sync
from store import pkns
from store.embedded_backend import import_driver
from tests.core.test_sync_edge_reaches_every_device import (  # noqa: F401  (모듈 픽스처와 헬퍼)
    A, DOMAIN, SECOND, _run, _write, net)

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="임베디드 드라이버(ladybug) 미설치")

NID = "concept:m"


def remote():
    return sync.RemoteHTTP("vinc_sk_personal", "http://hub.test")


def node(title: str, **extra) -> dict:
    return {"id": NID, "type": "concept", "title": title, "domain": DOMAIN, **extra}


def props_of(st) -> dict:
    rows = st.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o RETURN c.title AS t, c.props AS p",
                  {"id": pkns.key(A, NID), "o": A})
    raw = rows[0]["p"]
    return {"title": rows[0]["t"], "props": json.loads(raw) if isinstance(raw, str) and raw else (raw or {})}


def rows_at(st, key: str) -> int:
    return int(st.run("MATCH (b:_SyncBase) WHERE b.node_id = $k RETURN count(b) AS c", {"k": key})[0]["c"])


def test_push_writes_the_base_under_the_key_the_merge_reads(net):
    _write(net.dev, [node("t0")])
    net.clocks.hub += SECOND
    out = sync.push_local(net.dev, None, owner=A, remote=remote())
    assert out["sent"] == 1
    assert rows_at(net.dev, pkns.key(A, NID)) == 1
    base = sync.get_base(net.dev, NID, A)
    assert base is not None and base["fields"]["title"] == "t0"
    if pkns.enabled():
        assert pkns.key(A, NID) != NID, "켜진 스토어의 키는 소유자를 안아야 한다"
        assert rows_at(net.dev, NID) == 0, "소유자 없는 행이 같이 생겼다"
    else:
        assert pkns.key(A, NID) == NID, "꺼진 스토어에서는 두 키가 같은 문자열이다"


def test_a_pull_after_a_push_merges_three_way_with_the_pushed_base(net):
    _write(net.hub, [node("t0", props={"a": 1})])
    _run(net, net.dev)
    _run(net, net.dev2)
    assert props_of(net.dev) == {"title": "t0", "props": {"a": 1}}

    net.clocks.hub += 2 * SECOND
    _write(net.dev, [node("dev-title")])
    net.clocks.hub += SECOND
    sync.push_local(net.dev, None, owner=A, remote=remote())
    assert sync.get_base(net.dev, NID, A)["fields"]["title"] == "dev-title"

    net.clocks.hub += SECOND
    _write(net.dev, [node("dev-title", props={"a": 2})])
    net.clocks.hub += 5 * SECOND
    _run(net, net.dev2)
    _write(net.dev2, [node("hub-title")])
    _run(net, net.dev2)

    net.clocks.hub += SECOND
    sync.pull_apply(net.dev, None, owner=A, remote=remote())
    assert props_of(net.dev) == {"title": "hub-title", "props": {"a": 2}}


@pytest.mark.skipif(not pkns.enabled(), reason="키가 갈리는 것은 PK 네임스페이싱이 켜진 스토어뿐이다")
def test_a_base_row_without_the_owner_is_not_read_as_an_ancestor(net):
    sync.set_base(net.dev, NID, "Concept", {"title": "someone else's"}, 1, "2026-11-14T00:00:00.000Z")
    assert rows_at(net.dev, NID) == 1 and rows_at(net.dev, pkns.key(A, NID)) == 0
    assert sync.get_base(net.dev, NID, A) is None
    assert sync.get_base(net.dev, NID, "") is not None
