# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore, fragment, revstamp, sync  # noqa: E402
from api import server as sidecar  # noqa: E402
from api.auth import SessionAuth  # noqa: E402
from store import pkns  # noqa: E402
from store.backend import open_store  # noqa: E402
from store.config import load_config  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from vinc_mcp import edverify as ev  # noqa: E402
from vinc_mcp import http_server as hub  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402

pytestmark = pytest.mark.skipif(import_driver()[0] is None,
                                reason="임베디드 드라이버(ladybug) 미설치")

ALICE, BOB = "user:alice-e2e", "user:bob-e2e"
KEYS = {"vinc_sk_alice": ALICE, "vinc_sk_bob": BOB}
SIDECAR_TOKEN = "sidecar-session-token"
SHARED_WORD = "zanzibarquill"
BOB_MARKS = ("bobexcerptmark", "bobtitlemark", "doc-bob-private")
ALICE_MARKS = ("aliceexcerptmark", "doc-alice-own")
ACCT_SEED = bytes((i * 11 + 5) & 0xFF for i in range(32))


def _serve(httpd):
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return t


def _call(base, method, path, *, key=None, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", **(headers or {})}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as exc:
        resp = exc
    with resp:
        return resp.status, resp.read().decode("utf-8")


@pytest.fixture(params=["0", "1"], ids=["pk-flat", "pk-namespaced"])
def stack(tmp_path, monkeypatch, request):
    monkeypatch.setenv("VINC_PK_NAMESPACED", request.param)
    monkeypatch.delenv("VINC_EMBED_ENCODE", raising=False)
    cfg = load_config({"data_dir": str(tmp_path / "db"), "embedding_dim": 4,
                       "embedding_model": "local-en", "buffer_pool_mb": 128})
    store = open_store(cfg)
    assert store is not None
    store.provision(dim=4)

    app = sidecar.VincApp(cfg, store=store, auth=SessionAuth(SIDECAR_TOKEN), quiet_boot=True)
    side = sidecar.make_server(app)
    side_thread = _serve(side)
    side_base = f"http://127.0.0.1:{side.server_address[1]}"

    def verify(token, team=None):
        owner = KEYS.get(token)
        if owner is None or team:
            return None
        return {"owner": owner, "scope": "full", "plan": "free"}

    hub_app = hub.MCPHTTPApp(Bridge(base=side_base, token=SIDECAR_TOKEN, owner="user:local"),
                             verify_key=verify, account_public=ev.secret_to_public(ACCT_SEED))
    front = hub.make_server(hub_app, "127.0.0.1", 0)
    front_thread = _serve(front)
    hub_base = f"http://127.0.0.1:{front.server_address[1]}"
    yield {"store": store, "app": app, "hub_app": hub_app,
           "side": side_base, "hub": hub_base}
    for httpd, thread in ((front, front_thread), (side, side_thread)):
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    app.jobs.shutdown(drain=True)
    store.close()


def _seed_search(store):
    shared = pkns.enabled()
    for owner, doc_id, mark, slug, title in (
            (ALICE, "doc-alice-own", "aliceexcerptmark", "concept:quill-note",
             f"Alice {SHARED_WORD} note"),
            (BOB, "doc-bob-private", "bobexcerptmark",
             "concept:quill-note" if shared else "concept:quill-note-bob",
             f"Bob {SHARED_WORD} bobtitlemark")):
        put = docstore.put_doc(store, owner=owner, doc_id=doc_id, title=f"{owner} notes",
                               text=f"{SHARED_WORD} appears here next to {mark} in a sentence.",
                               topic="vinc/test/isolation")
        assert put["executed"], put
        res = fragment.merge_fragment({"owner": owner, "nodes": [
            {"id": slug, "type": "concept", "title": title,
             "domain": "vinc/test/isolation"}]}, store=store)
        assert res["executed"] and not res.get("partial"), res


def _assert_alice_only(text: str, surface: str):
    leaked = [m for m in BOB_MARKS if m in text]
    assert not leaked, f"{surface}: 앨리스의 검색에 밥의 내용이 실렸다 {leaked}: {text[:800]}"
    assert "aliceexcerptmark" in text, f"{surface}: 앨리스 자신의 문서가 없다(검색이 비었다): {text[:800]}"


def test_search_never_returns_another_owners_rows_or_nodes(stack):
    store = stack["store"]
    _seed_search(store)

    status, bob_view = _call(stack["side"], "GET",
                             f"/search?query={SHARED_WORD}&owner={BOB}&top_k=20", key=SIDECAR_TOKEN)
    assert status == 200, bob_view
    assert "bobexcerptmark" in bob_view and "aliceexcerptmark" not in bob_view, bob_view[:800]

    status, body = _call(stack["side"], "GET",
                         f"/search?query={SHARED_WORD}&owner={ALICE}&top_k=20", key=SIDECAR_TOKEN)
    assert status == 200, body
    _assert_alice_only(body, "sidecar /search")

    status, body = _call(stack["hub"], "POST", "/mcp", key="vinc_sk_alice", body={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "vinc_search",
                   "arguments": {"query": SHARED_WORD, "owner": BOB, "limit": 20}}})
    assert status == 200, body
    assert '"isError": true' not in body.replace('"isError":true', '"isError": true'), body[:800]
    _assert_alice_only(body, "hub MCP vinc_search")

    status, body = _call(stack["hub"], "POST", "/v1/search", key="vinc_sk_alice",
                         body={"query": SHARED_WORD, "limit": 20})
    assert status == 200, body
    _assert_alice_only(body, "REST /v1/search")

    out = stack["hub_app"].proxy_op("search", {"query": SHARED_WORD, "owner": BOB, "top_k": 20},
                                    ALICE, actor=ALICE)
    _assert_alice_only(json.dumps(out, ensure_ascii=False), "web proxy search")


VICTIM, PEER = "concept:victim-node", "concept:victim-peer"


def _bob_row(store, nid):
    rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o "
                     "RETURN c.title AS title, c.rev AS rev, c.sync_seq AS seq, "
                     "c.updated_at AS ua, c.created AS created",
                     {"id": pkns.key(BOB, nid), "o": BOB})
    return rows[0] if rows else None


def _bob_edges(store):
    rows = store.run("MATCH (a:Concept)-[r]->(b:Concept) WHERE a.concept_id = $s "
                     "AND b.concept_id = $d RETURN count(r) AS c",
                     {"s": pkns.key(BOB, VICTIM), "d": pkns.key(BOB, PEER)})
    return int(rows[0]["c"]) if rows else 0


def _push(stack, key, bundle):
    status, body = _call(stack["hub"], "POST", "/sync/push", key=key, body={"bundle": bundle})
    assert status == 200, body
    return json.loads(body)


def test_sync_push_from_another_member_cannot_touch_the_owners_nodes_or_edges(stack):
    store = stack["store"]
    res = fragment.merge_fragment({"owner": BOB, "nodes": [
        {"id": VICTIM, "type": "concept", "title": "Bob keeps this", "domain": "vinc/test/sync"},
        {"id": PEER, "type": "concept", "title": "Bob peer", "domain": "vinc/test/sync"},
    ], "edges": [{"from": VICTIM, "to": PEER, "type": "relates_to"}]}, store=store)
    assert res["executed"] and not res.get("partial"), res
    before = _bob_row(store, VICTIM)
    assert before is not None and _bob_edges(store) == 1

    rel = next(r for r, ft in sync._REL_TO_FRAGMENT.items() if ft == "relates_to")
    assert sync.q.sync_edge_spec(rel) is not None, rel

    now = revstamp.hlc_now(store)
    _push(stack, "vinc_sk_alice", {
        "tombstones": [{"node_id": VICTIM, "label": "Concept", "deleted_at": now, "rev": 99}],
        "edge_tombstones": [{"src": VICTIM, "rel": rel, "dst": PEER, "deleted_at": now}]})
    after = _bob_row(store, VICTIM)
    assert after is not None, "앨리스의 묘비가 밥의 노드를 지웠다"
    assert _bob_edges(store) == 1, "앨리스의 엣지 묘비가 밥의 관계를 지웠다"
    assert (after["title"], after["rev"], after["seq"]) == \
        (before["title"], before["rev"], before["seq"]), (before, after)

    later = revstamp.hlc_now(store)
    _push(stack, "vinc_sk_alice", {"nodes": [
        {"id": VICTIM, "type": "concept", "title": "Hijacked by alice", "domain": "vinc/test/sync",
         "_rev": 500, "_updated_at": later, "_created": "2000-01-01T00:00:00.000Z"}]})
    final = _bob_row(store, VICTIM)
    assert final == after, (after, final)
    assert _bob_edges(store) == 1

    last = revstamp.hlc_now(store)
    _push(stack, "vinc_sk_bob", {
        "edge_tombstones": [{"src": VICTIM, "rel": rel, "dst": PEER, "deleted_at": last}]})
    assert _bob_edges(store) == 0, "밥 자신의 엣지 묘비가 적용되지 않았다(묘비 꼴이 틀렸다)"
    last = revstamp.hlc_now(store)
    _push(stack, "vinc_sk_bob", {
        "tombstones": [{"node_id": VICTIM, "label": "Concept", "deleted_at": last, "rev": 99}]})
    assert _bob_row(store, VICTIM) is None, "밥 자신의 묘비가 적용되지 않았다(묘비 꼴이 틀렸다)"


JOB_MARK = "alicejobmark"
TEAM = "team:0b7e3f52-6c1d-4a8e-9f00-2d5c8b1a4e77"
OTHER_TEAM = "team:1c8f4063-7d2e-4b9f-a011-3e6d9c2b5f88"
COMMUNITY = "community:0b7e3f52-6c1d-4a8e-9f00-2d5c8b1a4e77"
UNKNOWN_JOB = "job-987654"


def _account_plane(stack, op, sub, args, **claims):
    raw = json.dumps(args).encode()
    now = int(time.time())
    payload = {"typ": "proxy", "iss": "account", "aud": "mcp", "sub": sub, "op": op,
               "iat": now, "exp": now + 120, "jti": uuid.uuid4().hex,
               "bh": base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode(),
               **claims}
    return _call(stack["hub"], "POST", "/internal/graph-owner", body=args,
                 headers={"X-Vinc-Assertion": ev.sign_assertion(ACCT_SEED, payload)})


def _alice_makes_jobs(stack, tmp_path) -> int:
    status, body = _call(stack["hub"], "POST", "/mcp", key="vinc_sk_alice", body={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "vinc_ingest", "arguments": {"nodes": [
            {"id": f"concept:{JOB_MARK}-mcp", "type": "concept", "title": f"Alice {JOB_MARK} mcp",
             "domain": "vinc/test/jobs"}]}}})
    assert status == 200 and JOB_MARK in body, body[:800]
    status, body = _account_plane(stack, "ingest-fragment", ALICE.split(":", 1)[1], {"nodes": [
        {"id": f"concept:{JOB_MARK}-web", "type": "concept", "title": f"Alice {JOB_MARK} web",
         "domain": "vinc/test/jobs"}]})
    assert status == 200 and JOB_MARK in body, body[:800]
    inbox = tmp_path / f"{JOB_MARK}-inbox"
    inbox.mkdir()
    (inbox / "broken.json").write_text("{", encoding="utf-8")
    status, body = _call(stack["side"], "POST", "/ingest/inbox", key=SIDECAR_TOKEN,
                         body={"path": str(inbox), "owner": ALICE})
    assert status == 202, body
    job_id = json.loads(body)["job_id"]
    for _ in range(200):
        status, polled = _call(stack["side"], "GET", f"/jobs/{job_id}?owner={ALICE}", key=SIDECAR_TOKEN)
        if json.loads(polled).get("status") in ("done", "error"):
            break
        time.sleep(0.05)
    assert status == 200 and json.loads(polled)["status"] == "done", polled
    return int(job_id.rsplit("-", 1)[1])


def _same_answer(status: int, body: str, jid: str) -> tuple[int, str]:
    body = re.sub(r'"request_id": ?"[^"]*"', '"request_id": ""', body.replace(jid, UNKNOWN_JOB))
    return status, body


def _surfaces(stack):
    bob_sub = BOB.split(":", 1)[1]
    return [
        ("sidecar /jobs owner=bob", lambda jid: _call(
            stack["side"], "GET", f"/jobs/{jid}?owner={BOB}", key=SIDECAR_TOKEN)),
        ("account plane, personal", lambda jid: _account_plane(stack, "job", bob_sub, {"id": jid})),
        ("account plane, team viewer", lambda jid: _account_plane(
            stack, "job", bob_sub, {"id": jid}, typ="proxy-team", graph_owner=TEAM, role="viewer")),
        ("REST /v1/jobs", lambda jid: _call(stack["hub"], "GET", f"/v1/jobs/{jid}", key="vinc_sk_bob")),
    ]


def test_another_owner_cannot_read_or_probe_a_job_by_counting_ids(stack, tmp_path):
    last = _alice_makes_jobs(stack, tmp_path)

    own = [_account_plane(stack, "job", ALICE.split(":", 1)[1], {"id": f"job-{n}"})
           for n in range(1, last + 1)]
    assert any(JOB_MARK in body and '"status":"done"' in body.replace(" ", "") for _, body in own), own

    for name, ask in _surfaces(stack):
        unknown = _same_answer(*ask(UNKNOWN_JOB), UNKNOWN_JOB)
        for n in range(1, last + 3):
            jid = f"job-{n}"
            status, body = ask(jid)
            assert JOB_MARK not in body, f"{name}: 밥이 앨리스의 잡 {jid} 를 읽었다: {body[:400]}"
            assert _same_answer(status, body, jid) == unknown, \
                f"{name}: {jid} 의 답이 없는 id 의 답과 다르다(id 로 더듬을 수 있다): {status} {body[:400]}"


def test_a_team_job_answers_that_team_and_nobody_else(stack):
    alice, bob = ALICE.split(":", 1)[1], BOB.split(":", 1)[1]
    mark = f"{JOB_MARK}team"
    status, body = _account_plane(stack, "ingest-fragment", alice, {"nodes": [
        {"id": f"concept:{mark}", "type": "concept", "title": f"Team {mark}", "domain": "vinc/test/jobs"}]},
        typ="proxy-team", graph_owner=TEAM, role="editor")
    assert status == 200 and mark in body, body[:800]
    jobs = stack["app"].jobs
    team_jobs = [jid for jid in (f"job-{n}" for n in range(1, 50))
                 if (job := jobs.get(jid)) is not None and job.owner == TEAM]
    assert len(team_jobs) == 1, team_jobs
    jid = team_jobs[0]

    def ask(sub, **claims):
        return _account_plane(stack, "job", sub, {"id": jid}, **claims)

    for role in ("viewer", "editor"):
        status, body = ask(bob, typ="proxy-team", graph_owner=TEAM, role=role)
        assert status == 200 and mark in body, f"팀 {role} 가 팀의 잡을 못 읽었다: {status} {body[:400]}"
        assert json.loads(body)["status"] == "done", body[:400]

    unknown = _account_plane(stack, "job", bob, {"id": UNKNOWN_JOB},
                             typ="proxy-team", graph_owner=TEAM, role="viewer")
    assert json.loads(unknown[1]) == {"error": f"no such job: {UNKNOWN_JOB}"}, unknown
    for name, (status, body) in {
        "다른 팀의 보기 멤버": ask(bob, typ="proxy-team", graph_owner=OTHER_TEAM, role="viewer"),
        "밥의 개인 평면": ask(bob),
        "앨리스의 개인 평면": ask(alice),
    }.items():
        assert (status, json.loads(body)) == (unknown[0], {"error": f"no such job: {jid}"}), \
            f"{name}: 팀의 잡 {jid} 의 답이 없는 id 의 답과 다르다: {status} {body[:400]}"

    status, body = ask(bob, typ="proxy-community", graph_owner=COMMUNITY)
    assert status == 401 and mark not in body, (status, body[:400])


def test_no_mcp_tool_reads_a_job_by_id(stack):
    status, body = _call(stack["hub"], "POST", "/mcp", key="vinc_sk_bob", body={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert status == 200, body
    tools = json.loads(body)["result"]["tools"]
    assert tools, body[:400]
    hits = [t["name"] for t in tools
            if "job" in t["name"] or "job_id" in json.dumps(t.get("inputSchema") or {})]
    assert hits == [], hits
