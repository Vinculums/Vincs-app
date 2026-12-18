import ast
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_topic_conversion_batches_indexed import indexed, prepared
from test_topic_transfer import SOURCE, TARGET, TOPIC
from test_topic_batch_manifest import RUN
from api.topic_conversion_batches import Batches
from store.config import load_config

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = json.loads((Path(__file__).with_name("topic-conversion-statuses.json")).read_text(encoding="utf-8"))
MODULES = ("topic_conversion", "topic_conversion_batches", "topic_conversion_jobs", "topic_conversion_routes")


def _literals(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, (ast.IfExp, ast.Tuple, ast.List, ast.BoolOp)):
        for child in ast.iter_child_nodes(node):
            if child is not getattr(node, "test", None):
                yield from _literals(child)
    elif isinstance(node, ast.Subscript):
        yield from _literals(node.value)


def _hub_statuses():
    found = set()
    for name in MODULES:
        tree = ast.parse((ROOT / "api" / (name + ".py")).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "status":
                        found.update(_literals(value))
            elif isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id in ("status", "PHASES") for t in node.targets):
                found.update(_literals(node.value))
    return found


def test_snapshot_lists_every_status_literal_the_hub_conversion_modules_return():
    listed = set(SNAPSHOT["statuses"]) | set(SNAPSHOT["refused"])
    assert not set(SNAPSHOT["statuses"]) & set(SNAPSHOT["refused"])
    assert SNAPSHOT["statuses"] == sorted(SNAPSHOT["statuses"])
    assert _hub_statuses() == listed, "update tests/core/topic-conversion-statuses.json and the account copy"


def test_status_after_a_hub_restart_between_commit_and_receipt_reports_durability_pending(indexed, tmp_path, monkeypatch):
    from api.server import VincApp
    store, durable, publish = indexed
    plan, path, sealed = prepared(store, tmp_path)
    flow = Batches(store, root=durable.root, publisher=publish, run=RUN, source=SOURCE,
                   target=TARGET, topic=TOPIC, qualified_indexes=True)
    flow.initialize(path, sealed["sha256"], plan.before_hash)
    with pytest.raises(RuntimeError, match="injected"):
        flow.step(fail_at="after_commit")
    monkeypatch.setenv("VINC_STORE_SNAPSHOT", durable.snapshot_path)
    app = VincApp(load_config({"data_dir": durable.live_path, "buffer_pool_mb": 256}), store=store)
    body = dict(owner=SOURCE, target=TARGET, topic=TOPIC, run=RUN, fingerprint=plan.before_hash)
    try:
        code, result = app.write_topic_conversion({**body, "action": "status"})
        assert code == 200 and result["status"] == "durability_pending", result
        assert result["status"] in SNAPSHOT["statuses"]
        code, result = app.write_topic_conversion({**body, "action": "stage"})
        assert code == 200 and result["status"] == "pending", result
        app._conversion_jobs._runs[RUN].thread.join(180)
        code, result = app.write_topic_conversion({**body, "action": "status"})
        assert code == 200 and result["status"] == "graph_committed", result
    finally:
        app.close()
