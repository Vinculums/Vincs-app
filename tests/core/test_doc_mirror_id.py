# -*- coding: utf-8 -*-
from __future__ import annotations

import pytest

from store import pkns
from store.querybase import DOC_MIRROR_PREFIX, doc_id_of, mirror_id

DOC_IDS = ["", "a", "note.md", "notes/2026/plan.md", "회의록.md", "a.b.c", "x" * 200, "concept:doc.nested",
           "graph.md~0123456789abcdef"]
NODE_IDS = ["concept:doc.note.md", "concept:doc.", "concept:doc.회의록.md", "concept:doc.concept:doc.x",
            "concept:topic", "record:x", "doc:note.md", "", "concept:doc", "concept:do", "Concept:doc.x",
            "user:abc" + pkns.SEP + "concept:doc.note.md", "domain:vinc/a"]


def test_prefix_is_the_stored_convention_byte_for_byte():
    assert DOC_MIRROR_PREFIX == "concept:doc."
    assert len(DOC_MIRROR_PREFIX) == 12


@pytest.mark.parametrize("doc_id", DOC_IDS)
def test_mirror_id_equals_the_old_concatenation_and_fstring(doc_id):
    assert mirror_id(doc_id) == "concept:doc." + doc_id
    assert mirror_id(doc_id) == f"concept:doc.{doc_id}"


@pytest.mark.parametrize("node_id", NODE_IDS)
def test_doc_id_of_equals_the_old_slice_for_every_input(node_id):
    assert doc_id_of(node_id) == node_id[len("concept:doc."):]


@pytest.mark.parametrize("node_id", NODE_IDS)
def test_doc_id_of_on_ids_without_the_prefix_is_the_old_blind_slice(node_id):
    if node_id.startswith("concept:doc."):
        return
    assert doc_id_of(node_id) == node_id[12:]


@pytest.mark.parametrize("doc_id", DOC_IDS)
def test_round_trip(doc_id):
    assert doc_id_of(mirror_id(doc_id)) == doc_id
    assert mirror_id(doc_id).startswith(DOC_MIRROR_PREFIX)


def test_mirror_id_takes_strings_only_as_the_old_plus_did():
    with pytest.raises(TypeError):
        mirror_id(5)
    with pytest.raises(TypeError):
        "concept:doc." + 5


def test_namespaced_key_wraps_the_same_logical_id():
    assert pkns.strip(pkns.key("user:abc", mirror_id("n.md"))) == mirror_id("n.md")
    assert pkns.key("user:abc", DOC_MIRROR_PREFIX) == pkns.key("user:abc", "concept:doc.")
