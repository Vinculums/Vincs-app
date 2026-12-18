from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store.backend import capabilities, lacks  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from _pkseed import _seed  # noqa: E402

CONCEPT_EDGES = (("s", "a"), ("a", "b"), ("b", "c"), ("s", "y"), ("y", "c"), ("s", "z"),
                 ("z", "c"), ("s", "h"), ("h", "x1"), ("h", "x2"), ("h", "x3"))
U_CONCEPTS = ("s", "a", "b", "c", "y", "z", "h", "x1", "x2", "x3")
U_ENTITIES = (("bldg", "building"), ("floor", "floor"), ("room", "room"), ("desk", "desk"),
              ("lamp", "lamp"), ("bot", "robot"))
ENTITY_EDGES = (("floor", "bldg", "located_in"), ("room", "floor", "located_in"),
                ("desk", "room", "located_in"), ("lamp", "desk", "located_in"),
                ("bot", "bldg", "near"), ("lamp", "bot", "near"))
ENGINES = ["embedded", "relate"] + (["neo4j"] if os.environ.get("VINC_CONFORMANCE_NEO4J_URI") else [])
if os.environ.get("VINC_CONTRACT_ENGINES"):
    ENGINES = [e.strip() for e in os.environ["VINC_CONTRACT_ENGINES"].split(",") if e.strip()]


def seed_graph(run) -> None:
    for owner, ids in (("u", U_CONCEPTS), ("v", ("vs",))):
        for cid in ids:
            _seed(run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id=$o, n.title=$id, "
                  "n.domain='m'", owner=owner, id=cid, o=owner)
    for a, b in CONCEPT_EDGES:
        _seed(run, "MATCH (p:Concept {concept_id:$a}), (t:Concept {concept_id:$b}) "
              "MERGE (p)-[:RELATED_TO]->(t)", a=a, b=b)
    _seed(run, "MATCH (p:Concept {concept_id:$a}) MATCH (t:Concept) WHERE t.owner_id = 'v' "
          "MERGE (p)-[:RELATED_TO]->(t)", a="s")
    for eid, etype in U_ENTITIES:
        _seed(run, "MERGE (n:Entity {entity_id:$id}) SET n.owner_id='u', n.title=$id, n.type=$t, "
              "n.types=[$t], n.domain='m'", id=eid, t=etype)
    for a, b, rel in ENTITY_EDGES:
        _seed(run, "MATCH (p:Entity {entity_id:$a}), (t:Entity {entity_id:$b}) "
              "MERGE (p)-[r:TYPED]->(t) SET r.type=$rel", a=a, b=b, rel=rel)


def _open_embedded(tmp: str):
    if import_driver()[0] is None:
        pytest.fail("the embedded driver is required for the store contract suite")
    saved = {}
    for k, val in {"MEMORY_STORE_BACKEND": "embedded",
                   "MEMORY_DATA_DIR": os.path.join(tmp, "store"),
                   "MEMORY_EMBEDDING_MODEL": "local-en",
                   "VINC_QPLAN_DIR": os.path.join(tmp, "qplan")}.items():
        saved[k] = os.environ.get(k)
        os.environ[k] = val
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    with store.session() as s:
        seed_graph(lambda q, **p: s.run(q, **p))
    return store, cfg, saved


def _open_neo4j(tmp: str):
    pytest.importorskip("neo4j", reason="the neo4j driver is not installed")
    saved = {}
    for k, val in {"MEMORY_DATA_DIR": os.path.join(tmp, "store"),
                   "MEMORY_EMBEDDING_MODEL": "local-en",
                   "VINC_QPLAN_DIR": os.path.join(tmp, "qplan")}.items():
        saved[k] = os.environ.get(k)
        os.environ[k] = val
    from store.config import load_config
    from store.neo4j_backend import Neo4jBackend
    cfg = load_config()
    store = Neo4jBackend(os.environ["VINC_CONFORMANCE_NEO4J_URI"],
                         user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                         password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"])
    store.run("MATCH (n) WHERE NOT n:_VincWriterLease CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS")
    for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
        store.run(f"DROP INDEX {_index} IF EXISTS")
    store.provision(dim=cfg.embedding_dim)
    with store.session() as s:
        seed_graph(lambda q, **p: s.run(q, **p))
    return store, cfg, saved


def _open_relate(tmp: str):
    pytest.importorskip("relate", reason="the relate package is not installed")
    from store.config import load_config
    from store.relate_backend import RelateBackend
    saved = {}
    for k, val in {"MEMORY_DATA_DIR": os.path.join(tmp, "store"),
                   "MEMORY_EMBEDDING_MODEL": "local-en"}.items():
        saved[k] = os.environ.get(k)
        os.environ[k] = val
    cfg = load_config()
    store = RelateBackend.open(cfg)
    store.provision(dim=cfg.embedding_dim)
    with store.session() as s:
        seed_graph(lambda q, **p: s.run(q, **p))
    return store, cfg, saved


OPENERS = {"embedded": _open_embedded, "relate": _open_relate, "neo4j": _open_neo4j}


@pytest.fixture(scope="module", params=ENGINES)
def store(request):
    if request.param not in OPENERS:
        pytest.fail(f"no contract adapter wired for {request.param}")
    tmp = tempfile.mkdtemp(prefix="store-contract-")
    st, cfg, saved = OPENERS[request.param](tmp)
    st.contract_engine = request.param
    st.contract_cfg = cfg
    st.contract_tmp = tmp
    yield st
    st.close()
    for k, val in saved.items():
        if val is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = val


@pytest.fixture
def read_only_twin(request, store, requires):
    def open_twin(name: str):
        if store.contract_engine == "neo4j":
            from store.neo4j_backend import Neo4jBackend
            return Neo4jBackend(os.environ["VINC_CONFORMANCE_NEO4J_URI"],
                                user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                                password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"], writer=False)
        requires("snapshot")
        dest = store.snapshot(os.path.join(store.contract_tmp, name))
        cfg = type(store.contract_cfg)(**{**store.contract_cfg.__dict__, "data_dir": dest})
        return type(store).open(cfg, read_only=True)
    return open_twin


@pytest.fixture
def requires(request, store):
    def need(*ops: str) -> None:
        missing = [op for op in ops if lacks(store, op)]
        if missing:
            request.applymarker(pytest.mark.xfail(
                strict=True, reason=f"engine declares it lacks {missing} in capabilities()"))
    return need


def caps(store) -> frozenset:
    return capabilities(store)


def pytest_collection_modifyitems(config, items):
    if "relate" in ENGINES:
        return
    dropped = [i for i in items if "pair" in getattr(i, "fixturenames", ())]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = [i for i in items if i not in dropped]
