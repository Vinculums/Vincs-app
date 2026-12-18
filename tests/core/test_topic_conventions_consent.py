import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_topic_transfer import SOURCE, TARGET, TOPIC, RawStore, seed, insert
from test_topic_transfer_boundaries import add_row
from api import graphmd
from store.embedded_schema import render_embedded_ddl
from store.scoped_topic_inventory import read_scoped_inventory
from store.topic_transfer import plan_transfer, TransferRefused


def test_default_and_invalid_consent_never_authorize_move():
    data = json.loads(json.dumps(seed()).replace("doc1", "graph.md"))
    assert not plan_transfer(data, source=SOURCE, target=TARGET, topic=TOPIC).ready
    for choice in (True, None, "copy", ""):
        with pytest.raises(TransferRefused, match="invalid_conventions_policy"):
            plan_transfer(data, source=SOURCE, target=TARGET, topic=TOPIC, conventions_policy=choice)


def test_second_personal_conventions_outside_topic_blocks_full_and_scoped(tmp_path):
    store = RawStore(tmp_path / "ambiguous.db")
    try:
        for ddl in render_embedded_ddl(dim=4):
            store.run(ddl)
        data = json.loads(json.dumps(seed()).replace("doc1", "graph.md"))
        add_row(data, "_DocMeta", doc_id=graphmd.conventions_doc_id(SOURCE), owner_id=SOURCE,
                origin="vinc:conventions", chunk_count=0)
        insert(store, data)
        full = plan_transfer(data, source=SOURCE, target=TARGET, topic=TOPIC, conventions_policy="move_original")
        assert "ambiguous_owner_conventions" in full.blockers
        scoped = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC)
        assert "ambiguous_owner_conventions" in scoped.blockers
    finally:
        store.close()
