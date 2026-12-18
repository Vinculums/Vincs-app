from __future__ import annotations

import json
import random

import pytest

from api import refs

SEED = 1146
INPUTS = 2000
PIECES = ["[[", "]]", "[", "]", "vinc.", "spec", ".", "-", "_", "concept:", "decision:", "record:",
          "episode:", "§", "#", "§7", " ", "\n", "\r\n", "\t", "a", "z9", "0123456789abcdef0", "한글",
          ":", "/", "|", "\x00", "�", " ", "VINC", "x" * 12]


def text(rng: random.Random, lo: int = 0, hi: int = 24) -> str:
    return "".join(rng.choice(PIECES) for _ in range(rng.randint(lo, hi)))


def value(rng: random.Random, depth: int = 0):
    kinds = ["str", "int", "float", "bool", "none", "list", "dict"] if depth < 3 else ["str", "int", "none"]
    kind = rng.choice(kinds)
    if kind == "str":
        return text(rng, 0, 6)
    if kind == "int":
        return rng.randint(-5, 5)
    if kind == "float":
        return rng.choice([0.5, -1.0, 1e308])
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "none":
        return None
    if kind == "list":
        return [value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    keys = ["docs", "nodes", "validity", "superseded_by", "node", "temporal", "props", "found",
            "historical", "current"]
    return {rng.choice(keys) if rng.random() < 0.7 else text(rng, 1, 3): value(rng, depth + 1)
            for _ in range(rng.randint(0, 4))}


def twice(fn, *args):
    first = fn(*args)
    assert fn(*args) == first
    return first


def test_scan_file_survives_random_text(tmp_path):
    rng = random.Random(SEED)
    path = tmp_path / "probe.py"
    for _ in range(INPUTS):
        path.write_bytes(text(rng, 0, 60).encode("utf-8", "surrogatepass") + rng.randbytes(rng.randint(0, 3)))
        hits = twice(refs.scan_file, str(path))
        for line, ref in hits:
            assert isinstance(line, int) and line >= 1
            assert refs.is_citation(ref) or refs.is_not_graph_id(ref)
            assert refs.normalize(ref) == ref


def test_findings_survive_random_hits_manifest_and_validity():
    rng = random.Random(SEED + 1)
    for _ in range(INPUTS):
        refs_seen = [refs.normalize(text(rng, 1, 8)) for _ in range(rng.randint(0, 6))]
        hits = [("f.py", rng.randint(1, 9), ref) for ref in refs_seen]
        known = {ref for ref in refs_seen if rng.random() < 0.5}
        validity = {ref: {"validity": rng.choice(["current", "historical", None, 3]),
                          "superseded_by": rng.choice(["", None, "concept:next", ["x"], 0])}
                    for ref in refs_seen if rng.random() < 0.5}
        out = twice(refs.findings, hits, known, validity)
        assert all(item["reason"] in ("missing", "not_graph_id", "superseded", "historical") for item in out)


def test_citable_survives_random_ids_with_every_forbidden_rule():
    rng = random.Random(SEED + 2)
    for _ in range(INPUTS):
        ident = text(rng, 0, 10)
        assert isinstance(twice(refs._citable, ident), bool)


def test_manifest_readers_survive_random_json(tmp_path):
    rng = random.Random(SEED + 3)
    path = tmp_path / "manifest.json"
    for k in range(INPUTS):
        raw = json.dumps(value(rng)) if k % 4 else text(rng, 0, 12)
        path.write_text(raw, encoding="utf-8")
        validity = twice(refs.load_validity, str(path))
        assert isinstance(validity, dict)
        assert all(isinstance(key, str) and isinstance(v, dict) for key, v in validity.items())
        try:
            known = refs.load_manifest(str(path))
        except ValueError:
            with pytest.raises(ValueError):
                refs.load_manifest(str(path))
        else:
            assert known == refs.load_manifest(str(path))
            assert all(isinstance(ident, str) for ident in known)


def test_validity_of_survives_random_node_responses():
    rng = random.Random(SEED + 4)
    for _ in range(INPUTS):
        res = value(rng)
        if not isinstance(res, dict):
            res = {"node": res}
        entry = twice(refs._validity_of, res)
        assert set(entry) <= {"validity", "superseded_by"}
        assert isinstance(entry.get("superseded_by", ""), str)
