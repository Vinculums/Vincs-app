# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import tools  # noqa: E402

PROFILES = {
    "hosted": lambda: tools.specs(hub=True),
    "local": lambda: tools.specs(),
}

DASHES = ("—", "–")
INTERNAL = re.compile(r"\bE-G\d+\b|\bD45(?:-V)?\b|\bDEC\b|Chunk=SSoT|Search-on-Graph")


def _texts(spec: dict):
    yield f"{spec['name']}:description", spec["description"]

    def walk(node, path):
        if isinstance(node, dict):
            if isinstance(node.get("description"), str):
                yield f"{spec['name']}:{path or '$'}", node["description"]
            for key, value in node.items():
                if key != "description":
                    yield from walk(value, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from walk(value, f"{path}[{i}]")

    yield from walk(spec.get("inputSchema") or {}, "inputSchema")
    yield from walk(spec.get("outputSchema") or {}, "outputSchema")


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_served_text_has_no_em_or_en_dash(profile):
    bad = [(where, ch) for spec in PROFILES[profile]()
           for where, text in _texts(spec) for ch in DASHES if ch in text]
    assert not bad, f"{profile}: 대시가 남았다 {bad[:10]}"


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_served_text_has_no_internal_codes_warning_sign_or_korean(profile):
    bad = []
    for spec in PROFILES[profile]():
        for where, text in _texts(spec):
            if "⚠" in text:
                bad.append((where, "⚠"))
            if re.search(r"[가-힣]", text):
                bad.append((where, "korean"))
            bad += [(where, m.group(0)) for m in INTERNAL.finditer(text)]
    assert not bad, f"{profile}: 내부 표기가 호스트 문장에 남았다 {bad[:10]}"


def test_reference_text_follows_the_same_rules():
    bad = []
    for row in tools.reference_export():
        texts = [("reference", row["reference"]), ("summary", row["summary"])]
        texts += [(p["name"], p.get("reference") or "") for p in row["params"]]
        for where, text in texts:
            if any(ch in text for ch in DASHES) or "⚠" in text or re.search(r"[가-힣]", text):
                bad.append((row["name"], where))
            bad += [(row["name"], m.group(0)) for m in INTERNAL.finditer(text)]
    assert not bad, f"참조문에 대시·내부 표기가 있다 {bad[:10]}"


def test_the_walk_reaches_nested_parameter_text():
    ingest = next(s for s in tools.specs(hub=True) if s["name"] == "vinc_ingest")
    places = {where for where, _ in _texts(ingest)}
    assert "vinc_ingest:inputSchema.properties.nodes.items.properties.valid_until" in places
    assert "vinc_ingest:inputSchema.properties.edges.items.properties.evidence" in places
