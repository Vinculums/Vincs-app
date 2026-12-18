# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from api import docstore as ds
from store.backend import open_store
from store.config import StoreConfig
from store.embedded_backend import import_driver

DRIVER, DRIVER_NAME = import_driver()
pytestmark = pytest.mark.skipif(DRIVER is None, reason="임베디드 드라이버 미설치")
OWNER, DOC = "failure-test-owner", "failure-test-doc"
OLD = "이전 합성 본문입니다.\n" * 5
NEW = "새로운 합성 문서 내용을 기록합니다.\n" * 40
STAGES = ["delete_before", "delete_after", "insert_before", "insert_after", "insert_middle", "meta_before", "meta_after"]


def make_store(path):
    store = open_store(StoreConfig(data_dir=str(path), max_db_size=1024**3, buffer_pool_mb=256))
    assert store is not None, "합성 임시 스토어를 열지 못함"
    def no_extensions(*args, **kwargs):
        raise RuntimeError("failure test: extensions disabled, no download")
    store._load_ext = no_extensions
    return store


def chunks(store):
    from store import pkns
    return store.run("MATCH (c:Chunk) WHERE c.doc_id = $d "
                     "RETURN c.text AS text ORDER BY c.chunk_index", {"d": pkns.key(OWNER, DOC)})


class InjectedFailure(RuntimeError):
    pass


class FailingStore:
    def __init__(self, store, stage, *, abrupt=False):
        self.store, self.stage, self.abrupt = store, stage, abrupt
        self.hit = False
        self.inserts = 0

    def __getattr__(self, name):
        return getattr(self.store, name)

    def fail(self):
        self.hit = True
        if self.abrupt:
            os._exit(23)
        raise InjectedFailure(self.stage)

    def run(self, query, params=None, **kwargs):
        delete = query.startswith("MATCH (c:Chunk)") and "DETACH DELETE c" in query
        insert = query.startswith("MERGE (c:Chunk")
        meta = query.startswith("MERGE (d:_DocMeta")
        if insert:
            self.inserts += 1
        before = ((delete and self.stage == "delete_before") or
                  (insert and self.stage == "insert_before" and self.inserts == 1) or
                  (insert and self.stage == "insert_middle" and self.inserts == 2) or
                  (meta and self.stage == "meta_before"))
        after = ((delete and self.stage == "delete_after") or
                 (insert and self.stage == "insert_after" and self.inserts == 1) or
                 (meta and self.stage == "meta_after"))
        if before:
            self.fail()
        result = self.store.run(query, params, **kwargs)
        if after:
            self.fail()
        return result


def write(store, text):
    return ds.put_doc(store, owner=OWNER, doc_id=DOC, text=text, title="합성 문서", max_chars=120, link=False)


def check_interrupted(store, stage, old_chunks, *, batched=True):
    current = chunks(store)
    result = ds.get_doc(store, DOC, owner=OWNER)
    if batched:
        assert current == old_chunks
        assert result["executed"] and result["verified"] and result["text"] == OLD
        return {"stage": stage, "old_chunks_preserved": True,
                "read_executed": True, "live_chunks": len(current)}
    if stage == "delete_before":
        assert current == old_chunks
    else:
        assert current != old_chunks
    if stage == "meta_after":
        assert result["executed"] and result["verified"] and result["text"] == NEW
    else:
        assert result["executed"] is False and "text" not in result
        assert result["chunk_count"] == -1
    return {"stage": stage, "old_chunks_preserved": current == old_chunks,
            "read_executed": result["executed"], "live_chunks": len(current)}


@pytest.mark.parametrize("batch", ["on", "off"])
@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("retry_text", [OLD, NEW], ids=["retry_original", "retry_replacement"])
def test_exception_reopen_and_full_text_retry(tmp_path, stage, retry_text, batch, monkeypatch):
    monkeypatch.setenv("VINC_FRAGMENT_BATCH", batch)
    batched = batch == "on"
    path = tmp_path / "synthetic-store"
    store = make_store(path)
    try:
        store.provision(dim=4)
        assert write(store, OLD)["executed"]
        old_chunks = chunks(store)
        injected = FailingStore(store, stage)
        with pytest.raises(InjectedFailure):
            write(injected, NEW)
        assert injected.hit
        before = check_interrupted(store, stage, old_chunks, batched=batched)
    finally:
        store.close()
    store = make_store(path)
    try:
        assert check_interrupted(store, stage, old_chunks, batched=batched) == before
        assert write(store, retry_text)["executed"]
        result = ds.get_doc(store, DOC, owner=OWNER)
        assert result["executed"] and result["verified"] and result["text"] == retry_text
        assert ds.chunks_intact(store, DOC, owner=OWNER)
    finally:
        store.close()


@pytest.mark.parametrize("stage", STAGES)
def test_abrupt_process_restart_and_full_text_retry(tmp_path, stage):
    path = tmp_path / "synthetic-store"
    store = make_store(path)
    try:
        store.provision(dim=4)
        assert write(store, OLD)["executed"]
        old_chunks = chunks(store)
    finally:
        store.close()
    child = subprocess.run([sys.executable, "-E", "-X", "utf8", str(Path(__file__)),
                            "--child-fail", str(path), stage], cwd=ROOT,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert child.returncode == 23, child.stderr
    store = make_store(path)
    try:
        observation = check_interrupted(store, stage, old_chunks)
        assert write(store, NEW)["executed"]
        result = ds.get_doc(store, DOC, owner=OWNER)
        assert result["executed"] and result["verified"] and result["text"] == NEW
        print(json.dumps({**observation, "restart": "abrupt_child_exit", "full_text_retry_verified": True}))
    finally:
        store.close()


if __name__ == "__main__":
    assert len(sys.argv) == 4 and sys.argv[1] == "--child-fail"
    child_store = make_store(sys.argv[2])
    write(FailingStore(child_store, sys.argv[3], abrupt=True), NEW)
    raise RuntimeError("failure injection did not fire")
