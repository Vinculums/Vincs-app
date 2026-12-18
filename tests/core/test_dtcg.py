from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import pytest

from api import dtcg

SPROUT = Path(__file__).resolve().parents[1] / "fixtures" / "dtcg" / "sprout"
TOPIC = "sprout/design/tokens"
PREFIX = "sprout-design-tokens"
NAMES = ("resolver.json", "base.tokens.json", "light.tokens.json", "dark.tokens.json")


def sprout_files() -> list[dict]:
    return [{"name": name, "text": (SPROUT / name).read_text(encoding="utf-8")} for name in NAMES]


def put(files: list[dict], name: str, obj) -> list[dict]:
    text = obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False)
    return [{"name": f["name"], "text": text} if f["name"] == name else f for f in files]


def load(files: list[dict], name: str):
    return json.loads(next(f["text"] for f in files if f["name"] == name))


def stored(fragment: dict) -> list[dict]:
    return [{**node, "props": json.loads(json.dumps(node["props"], sort_keys=True, ensure_ascii=False))}
            for node in fragment["nodes"]]


def roundtrip(files: list[dict], entry: str = "resolver.json") -> dict:
    parsed = dtcg.parse(files, entry)
    return dtcg.from_nodes(stored(dtcg.to_fragment(parsed, TOPIC)))


def line_of(text: str, needle: str) -> int:
    return next(i for i, line in enumerate(text.splitlines(), 1) if needle in line)


def mini(tokens: dict, name: str = "t.json") -> list[dict]:
    resolver = {"version": "2025.10", "sets": {"s": {"sources": [{"$ref": name}]}},
                "resolutionOrder": [{"$ref": "#/sets/s"}]}
    return [{"name": "resolver.json", "text": json.dumps(resolver, indent=2)},
            {"name": name, "text": json.dumps(tokens, indent=2, ensure_ascii=False)}]


def refused(files: list[dict], code: str, feature: str, file: str, line: int | None = None) -> dtcg.DtcgError:
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.parse(files)
    err = caught.value
    assert err.code == code, err.note
    assert feature in err.feature or feature in err.note, err.note
    assert err.file == file
    if line is not None:
        assert err.line == line
        assert f"{file}:L{line}" in err.note
    assert err.body()["executed"] is False and err.body()["error"] == code
    if code == dtcg.INVALID:
        assert "unsupported by Vinc" not in err.note, err.note
    else:
        assert "unsupported by Vinc" in err.note, err.note
    return err


def test_the_sprout_files_become_one_concept_per_token_path_plus_the_set_root():
    fragment = dtcg.to_fragment(dtcg.parse(sprout_files()), TOPIC)
    nodes = {n["id"]: n for n in fragment["nodes"]}
    assert len(nodes) == 22 and fragment["warnings"] == []
    roots = [n for n in fragment["nodes"] if n["props"]["dtcg"].get("role") == "set"]
    assert [r["id"] for r in roots] == [f"concept:{PREFIX}"]
    semantic = [n for n in fragment["nodes"] if n["title"].startswith("semantic.")]
    primitives = [n for n in fragment["nodes"] if n["props"]["dtcg"].get("path") and n not in semantic]
    assert (len(primitives), len(semantic)) == (16, 5)
    assert all(n["type"] == "concept" and n["domain"] == TOPIC for n in fragment["nodes"])
    assert nodes[f"concept:{PREFIX}.color.leaf.600"]["props"]["code_ref"] == "base.tokens.json#color.leaf.600"
    accent = nodes[f"concept:{PREFIX}.semantic.accent"]["props"]
    assert accent["code_ref"] == "light.tokens.json#semantic.accent"
    assert accent["dtcg"]["contexts"] == {"theme/light": "{color.leaf.600}", "theme/dark": "{color.leaf.300}"}
    assert "value" not in accent["dtcg"] and accent["dtcg"]["type"] == "color"
    assert [f["name"] for f in accent["dtcg"]["files"]] == ["light.tokens.json", "dark.tokens.json"]
    leaf = nodes[f"concept:{PREFIX}.color.leaf.600"]["props"]["dtcg"]
    assert leaf["value"]["hex"] == "#2E7D32" and "contexts" not in leaf and leaf["type"] == "color"


def test_the_set_root_keeps_the_resolver_each_file_skeleton_and_source_hash():
    files = sprout_files()
    root = dtcg.to_fragment(dtcg.parse(files), TOPIC)["nodes"][0]["props"]["dtcg"]
    assert root["format"] == "2025.10" and root["tokens"] == 21 and root["prefix"] == PREFIX
    assert dtcg.same(root["resolver"]["value"], load(files, "resolver.json"))
    assert root["resolver"]["sha256"] == hashlib.sha256(files[0]["text"].encode()).hexdigest()
    by_name = {f["name"]: f for f in root["files"]}
    assert list(by_name) == ["base.tokens.json", "light.tokens.json", "dark.tokens.json"]
    for name, spec in by_name.items():
        text = next(f["text"] for f in files if f["name"] == name)
        assert spec["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert by_name["base.tokens.json"]["scopes"] == [{"set": "base"}]
    assert by_name["dark.tokens.json"]["scopes"] == [{"modifier": "theme", "context": "dark"}]
    light = by_name["light.tokens.json"]["skeleton"]
    assert light == [["g", "semantic", [["m", "$type", "color"], ["t", "surface"], ["t", "text"], ["t", "accent"],
                                        ["t", "water"], ["t", "moisture-low"]]]]


def test_each_alias_gives_one_derives_from_per_distinct_target_with_file_and_line():
    fragment = dtcg.to_fragment(dtcg.parse(sprout_files()), TOPIC)
    edges = fragment["edges"]
    assert len(edges) == 8
    assert all(e["type"] == "derives_from" for e in edges)
    pairs = [(e["from"], e["to"]) for e in edges]
    assert len(set(pairs)) == len(pairs)
    sem = f"concept:{PREFIX}.semantic."
    col = f"concept:{PREFIX}.color."
    by = {(e["from"], e["to"]): e["evidence"] for e in edges}
    assert by[(sem + "surface", col + "sand.50")] == "light.tokens.json:L2 semantic.surface = {color.sand.50}"
    assert by[(sem + "surface", col + "soil.900")] == "dark.tokens.json:L2 semantic.surface = {color.soil.900}"
    shared = by[(sem + "water", col + "water.500")]
    assert shared == ("light.tokens.json:L5 semantic.water = {color.water.500}; "
                      "dark.tokens.json:L5 semantic.water = {color.water.500}")
    assert [e for e in edges if e["from"] == sem + "moisture-low"] == [{
        "from": sem + "moisture-low", "to": col + "alert.600", "type": "derives_from",
        "evidence": ("light.tokens.json:L6 semantic.moisture-low = {color.alert.600}; "
                     "dark.tokens.json:L6 semantic.moisture-low = {color.alert.600}")}]


def test_a_round_trip_gives_files_equal_by_parsed_value_and_key_order():
    files = sprout_files()
    out = roundtrip(files)
    assert [f["name"] for f in out["files"]] == list(NAMES)
    assert out["tokens"] == 21 and out["missing"] == [] and out["stale"] == []
    for original, exported in zip(files, out["files"]):
        assert dtcg.same(json.loads(original["text"]), json.loads(exported["text"])), original["name"]
        assert exported["text"] == dtcg.render(json.loads(original["text"]))
    base = json.loads(out["files"][1]["text"])
    assert list(base["color"]["leaf"]) == ["600", "300", "200"]
    assert list(base["space"]["1"]["$value"]) == ["value", "unit"]
    assert list(base["color"]["alert"]) == ["600", "800", "300"]


def test_a_round_trip_does_not_depend_on_how_the_source_was_formatted():
    files = sprout_files()
    squeezed = [{"name": f["name"], "text": json.dumps(json.loads(f["text"]), separators=(",", ":"))}
                for f in files]
    out = roundtrip(squeezed)
    for original, exported in zip(files, out["files"]):
        assert dtcg.same(json.loads(original["text"]), json.loads(exported["text"]))


def test_everything_a_token_carries_survives_the_round_trip_verbatim():
    tokens = {
        "$schema": "https://example.com/tokens.json",
        "$description": "Root note",
        "brand": {
            "$type": "color",
            "$description": "Brand colours",
            "$extensions": {"com.zed": {"b": 1, "a": 2}, "com.acme": [3, {"y": 1, "x": 2}]},
            "$x-group-flag": {"z": True, "a": None},
            "primary": {
                "$value": {"hex": "#112233", "components": [0.0, 0.5, 1.0], "colorSpace": "srgb", "alpha": 1},
                "$description": "The main colour",
                "$type": "color",
                "$deprecated": "use brand.accent",
                "$extensions": {"figma": {"id": "1:2", "mode": "light"}, "com.acme": {"z": 1, "m": 2}},
                "$x-tool": {"k": [1, 2, {"b": 1, "a": 2}]},
            },
            "accent": {"$deprecated": True, "$value": "{brand.primary}"},
            "empty": {},
            "nested": {"$description": "only metadata"},
        },
        "dim": {"$type": "dimension", "space": {"$value": {"unit": "rem", "value": 0.0}},
                "gap": {"$value": {"value": 0, "unit": "px"}}},
        "ünï cödé": {"$type": "number", "Mixed Case": {"$value": 1e-7}, "big": {"$value": 12345678901234567890}},
    }
    files = mini(tokens)
    out = roundtrip(files)
    exported = json.loads(out["files"][1]["text"])
    assert dtcg.same(exported, tokens)
    assert list(exported["brand"]["primary"]) == ["$value", "$description", "$type", "$deprecated", "$extensions", "$x-tool"]
    assert list(exported["brand"]["primary"]["$value"]) == ["hex", "components", "colorSpace", "alpha"]
    assert list(exported["brand"]["$extensions"]["com.zed"]) == ["b", "a"]
    assert exported["brand"]["empty"] == {} and list(exported) == list(tokens)


def test_sameness_is_strict_about_order_and_booleans_but_not_about_zero_forms():
    assert dtcg.same(0.0, 0) and dtcg.same({"a": 1.0}, {"a": 1})
    assert not dtcg.same(True, 1) and not dtcg.same({"a": True}, {"a": 1})
    assert not dtcg.same({"a": 1, "b": 2}, {"b": 2, "a": 1})
    assert not dtcg.same([1, 2], [2, 1]) and not dtcg.same("1", 1) and not dtcg.same(None, 0)


def test_the_first_occurrence_description_extensions_and_deprecated_are_mirrored_for_readers():
    tokens = {"c": {"$type": "color", "x": {"$value": "#fff", "$description": "White",
                                            "$extensions": {"k": 1}, "$deprecated": True}}}
    fragment = dtcg.to_fragment(dtcg.parse(mini(tokens)), TOPIC)
    node = next(n for n in fragment["nodes"] if n["title"] == "c.x")
    assert (node["props"]["dtcg"]["description"], node["props"]["dtcg"]["extensions"],
            node["props"]["dtcg"]["deprecated"]) == ("White", {"k": 1}, True)
    assert node["one_liner"] == "White"


def test_a_token_in_a_set_and_a_modifier_context_keeps_both_values():
    files = sprout_files()
    base = load(files, "base.tokens.json")
    dark = load(files, "dark.tokens.json")
    dark["color"] = {"$type": "color", "leaf": {"600": {"$value": {"colorSpace": "srgb", "components": [0, 0, 0], "hex": "#000000"}}}}
    files = put(put(files, "dark.tokens.json", dark), "base.tokens.json", base)
    out = roundtrip(files)
    exported = json.loads(out["files"][3]["text"])
    assert exported["color"]["leaf"]["600"]["$value"]["hex"] == "#000000"
    node = next(n for n in dtcg.to_fragment(dtcg.parse(files), TOPIC)["nodes"] if n["title"] == "color.leaf.600")
    assert node["props"]["dtcg"]["value"]["hex"] == "#2E7D32"
    assert node["props"]["dtcg"]["contexts"]["theme/dark"]["hex"] == "#000000"
    assert [f["name"] for f in node["props"]["dtcg"]["files"]] == ["base.tokens.json", "dark.tokens.json"]


def test_alias_type_comes_from_the_target_when_nothing_declares_it():
    tokens = {"a": {"$type": "number", "one": {"$value": 1}}, "b": {"two": {"$value": "{a.one}"}}}
    parsed = dtcg.parse(mini(tokens))
    assert parsed.tokens["b.two"].type == "number"


def test_an_alias_with_a_different_type_than_its_target_warns_and_still_stores():
    tokens = {"a": {"$type": "number", "one": {"$value": 1}}, "b": {"$type": "dimension", "two": {"$value": "{a.one}"}}}
    fragment = dtcg.to_fragment(dtcg.parse(mini(tokens)), TOPIC)
    assert any("b.two is dimension but {a.one} is number" in w for w in fragment["warnings"])
    assert len(fragment["edges"]) == 1


def test_an_unknown_alias_target_warns_and_keeps_the_value_without_an_edge():
    tokens = {"c": {"$type": "color", "x": {"$value": "{c.missing}"}, "y": {"$value": "#fff"}}}
    fragment = dtcg.to_fragment(dtcg.parse(mini(tokens)), TOPIC)
    assert fragment["edges"] == []
    assert any("{c.missing}, which no token file defines" in w and "t.json:L" in w for w in fragment["warnings"])
    node = next(n for n in fragment["nodes"] if n["title"] == "c.x")
    assert node["props"]["dtcg"]["value"] == "{c.missing}"


def test_aliases_inside_composite_values_give_edges():
    tokens = {
        "color": {"$type": "color", "edge": {"$value": "#000"}},
        "space": {"$type": "dimension", "one": {"$value": {"value": 1, "unit": "px"}}},
        "ui": {"border": {"$type": "border", "$value": {
            "color": "{color.edge}", "width": "{space.one}", "style": "solid"}},
               "shadow": {"$type": "shadow", "$value": [{"color": "{color.edge}", "offsetX": "{space.one}"}]}},
    }
    fragment = dtcg.to_fragment(dtcg.parse(mini(tokens)), TOPIC)
    edges = {(e["from"].split(".", 1)[1], e["to"].split(".", 1)[1]): e["evidence"] for e in fragment["edges"]}
    assert set(edges) == {("ui.border", "color.edge"), ("ui.border", "space.one"),
                          ("ui.shadow", "color.edge"), ("ui.shadow", "space.one")}
    text = mini(tokens)[1]["text"]
    assert edges[("ui.border", "color.edge")] == f"t.json:L{line_of(text, '\"color\": \"{color.edge}\"')} ui.border = {{color.edge}}"
    assert dtcg.same(json.loads(roundtrip(mini(tokens))["files"][1]["text"]), tokens)


TYPED_RING = {"a": {"$type": "color", "x": {"$value": "{a.y}"}, "y": {"$value": "{a.x}"}}}


CYCLE_CASES = [
    ("self alias", {"a": {"$type": "color", "x": {"$value": "{a.x}"}}}, "a.x -> a.x"),
    ("two tokens", TYPED_RING, "a.x -> a.y -> a.x"),
    ("three tokens", {"a": {"$type": "color", "x": {"$value": "{a.y}"}, "y": {"$value": "{a.z}"},
                            "z": {"$value": "{a.x}"}}}, "a.x -> a.y -> a.z -> a.x"),
    ("tail into a ring", {"a": {"$type": "color", "w": {"$value": "{a.x}"}, "x": {"$value": "{a.y}"},
                                "y": {"$value": "{a.x}"}}}, "a.x -> a.y -> a.x"),
    ("through a composite value", {"a": {"$type": "border", "x": {"$value": {"color": "{a.y}"}},
                                        "y": {"$value": {"width": "{a.x}"}}}}, "a.x -> a.y -> a.x"),
    ("untyped", {"a": {"x": {"$value": "{a.y}"}, "y": {"$value": "{a.x}"}}}, "a.x -> a.y -> a.x"),
]


@pytest.mark.parametrize("label,tokens,cycle", CYCLE_CASES, ids=[c[0] for c in CYCLE_CASES])
def test_an_alias_cycle_is_invalid_even_when_every_token_declares_its_type(label, tokens, cycle):
    text = json.dumps(tokens, indent=2)
    err = refused(mini(tokens), dtcg.INVALID, f"alias cycle: {cycle}", "t.json")
    assert err.line == line_of(text, "{" + cycle.split(" -> ")[1] + "}")


def test_a_typed_alias_cycle_a_three_ring_and_a_self_alias_are_invalid():
    typed = {"a": {"$type": "color", "x": {"$value": "{a.y}"}, "y": {"$value": "{a.x}"}}}
    text = json.dumps(typed, indent=2)
    err = refused(mini(typed), dtcg.INVALID, "alias cycle: a.x -> a.y -> a.x", "t.json", line_of(text, "{a.y}"))
    assert "unsupported" not in err.note
    ring = {"a": {"$type": "color", "x": {"$value": "{a.y}"}, "y": {"$value": "{a.z}"}, "z": {"$value": "{a.x}"}}}
    refused(mini(ring), dtcg.INVALID, "alias cycle: a.x -> a.y -> a.z -> a.x", "t.json")
    own = {"a": {"$type": "color", "x": {"$value": "{a.x}"}}}
    refused(mini(own), dtcg.INVALID, "alias cycle: a.x -> a.x", "t.json")
    fine = {"a": {"$type": "color", "x": {"$value": "{a.y}"}, "y": {"$value": "#000"}}}
    assert len(dtcg.to_fragment(dtcg.parse(mini(fine)), TOPIC)["edges"]) == 1


def two_contexts(light: dict, dark: dict, base: dict | None = None, *, extra=None) -> list[dict]:
    files = [
        {"name": "base.json", "text": json.dumps(base or {"c": {"$type": "color", "a": {"$value": "#111"}, "b": {"$value": "#222"}}})},
        {"name": "light.json", "text": json.dumps(light)},
        {"name": "dark.json", "text": json.dumps(dark)},
    ]
    resolver = {"version": "2025.10", "sets": {"base": {"sources": [{"$ref": "base.json"}]}},
                "modifiers": {"theme": {"contexts": {"light": [{"$ref": "light.json"}], "dark": [{"$ref": "dark.json"}]}}},
                "resolutionOrder": [{"$ref": "#/sets/base"}, {"$ref": "#/modifiers/theme"}]}
    if extra:
        resolver["modifiers"]["density"] = {"contexts": {"tight": [{"$ref": "tight.json"}], "loose": []}}
        resolver["resolutionOrder"].append({"$ref": "#/modifiers/density"})
        files.append({"name": "tight.json", "text": json.dumps(extra)})
    return [{"name": "resolver.json", "text": json.dumps(resolver)}, *files]


def test_a_cycle_that_only_appears_when_contexts_that_never_apply_together_are_added_up_is_accepted():
    files = two_contexts({"c": {"$type": "color", "a": {"$value": "{c.b}"}}}, {"c": {"$type": "color", "b": {"$value": "{c.a}"}}})
    parsed = dtcg.parse(files)
    assert sorted(parsed.tokens) == ["c.a", "c.b"]
    assert len(dtcg.to_fragment(parsed, TOPIC)["edges"]) == 2


def test_a_cycle_inside_one_context_is_invalid():
    files = two_contexts({"c": {"$type": "color", "a": {"$value": "{c.b}"}, "b": {"$value": "{c.a}"}}},
                         {"c": {"$type": "color", "a": {"$value": "#333"}}})
    refused(files, dtcg.INVALID, "alias cycle: c.a -> c.b -> c.a", "light.json")


def test_a_cycle_across_two_modifiers_that_apply_together_is_invalid():
    files = two_contexts({"c": {"$type": "color", "a": {"$value": "{c.b}"}}}, {"c": {"$type": "color", "a": {"$value": "#333"}}},
                         extra={"c": {"$type": "color", "b": {"$value": "{c.a}"}}})
    refused(files, dtcg.INVALID, "alias cycle: c.a -> c.b -> c.a", "light.json")


def test_with_too_many_context_combinations_a_cycle_that_cannot_be_ruled_out_is_refused_as_unsupported(monkeypatch):
    files = two_contexts({"c": {"$type": "color", "a": {"$value": "{c.b}"}}}, {"c": {"$type": "color", "b": {"$value": "{c.a}"}}})
    monkeypatch.setattr(dtcg, "MAX_PROFILES", 1)
    err = refused(files, dtcg.UNSUPPORTED_RESOLVER, "too many context combinations (3 > 1) to prove there is no alias cycle",
                  "light.json")
    assert "Vinc refuses it" in err.note and "c.a -> c.b -> c.a" in err.note
    assert "valid DTCG 2025.10" not in err.note


def test_with_too_many_context_combinations_a_cycle_in_every_resolution_stays_invalid(monkeypatch):
    base = {"c": {"$type": "color", "a": {"$value": "{c.b}"}, "b": {"$value": "{c.a}"}}}
    files = two_contexts({"c": {"$type": "color", "z": {"$value": "#333"}}}, {"c": {"$type": "color", "z": {"$value": "#444"}}},
                         base=base)
    monkeypatch.setattr(dtcg, "MAX_PROFILES", 1)
    refused(files, dtcg.INVALID, "alias cycle: c.a -> c.b -> c.a", "base.json")


def test_ids_are_slugged_and_gain_a_hash_when_slugging_loses_information_or_collides():
    ids = dtcg.token_ids("p", ["color.leaf.600", "Color.Primary", "color.primary", "ünï.x", "a b.c", "a-b.c"])
    assert ids["color.leaf.600"] == "concept:p.color.leaf.600"
    assert ids["a-b.c"] == "concept:p.a-b.c"
    digest = lambda path: hashlib.sha256(path.encode()).hexdigest()[:6]
    assert ids["Color.Primary"] == f"concept:p.color.primary-{digest('Color.Primary')}"
    assert ids["color.primary"] == "concept:p.color.primary"
    assert ids["ünï.x"] == f"concept:p.n.x-{digest('ünï.x')}"
    assert ids["a b.c"] == f"concept:p.a-b.c-{digest('a b.c')}"
    assert len(set(ids.values())) == len(ids)


def test_two_paths_that_slug_to_the_same_id_both_get_a_hash():
    ids = dtcg.token_ids("p", ["A.b", "a.B"])
    assert len(set(ids.values())) == 2 and all(i.rsplit("-", 1)[1].isalnum() and len(i.rsplit("-", 1)[1]) == 6
                                                for i in ids.values())


def test_the_default_prefix_comes_from_the_topic_and_a_bad_prefix_is_refused():
    assert dtcg.default_prefix("sprout/design/tokens") == "sprout-design-tokens"
    assert dtcg.default_prefix("Vinc Design/2026") == "vinc-design-2026"
    assert dtcg.default_prefix("///") == "tokens"
    parsed = dtcg.parse(sprout_files())
    assert dtcg.to_fragment(parsed, TOPIC, "sprout-token")["nodes"][0]["id"] == "concept:sprout-token"
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.to_fragment(parsed, TOPIC, "Bad Prefix")
    assert caught.value.code == dtcg.INVALID


@pytest.mark.parametrize("key,feature", [("$extends", "$extends"), ("$root", "$root")])
def test_group_extends_and_root_are_refused_by_name_with_file_and_line(key, feature):
    tokens = {"a": {"$type": "color", key: "b" if key == "$extends" else {"$value": "#fff"},
                    "x": {"$value": "#000"}}, "b": {"$type": "color", "y": {"$value": "#111"}}}
    text = json.dumps(tokens, indent=2)
    err = refused(mini(tokens), dtcg.UNSUPPORTED_FEATURE, feature, "t.json", line_of(text, f'"{key}"'))
    assert "is valid DTCG 2025.10 but unsupported by Vinc" in err.note


def test_a_json_pointer_ref_inside_a_value_is_refused():
    tokens = {"a": {"$type": "color", "x": {"$value": "#000"},
                    "y": {"$value": {"$ref": "#/a/x/$value"}}}}
    text = json.dumps(tokens, indent=2)
    refused(mini(tokens), dtcg.UNSUPPORTED_FEATURE, "$ref", "t.json", line_of(text, '"$ref"'))


def test_a_ref_nested_in_a_composite_value_is_refused_too():
    tokens = {"a": {"$type": "shadow", "x": {"$value": [{"color": {"$ref": "#/b"}}]}}}
    refused(mini(tokens), dtcg.UNSUPPORTED_FEATURE, "$ref", "t.json")


def test_a_partial_reference_is_refused_and_a_whole_alias_is_not():
    tokens = {"a": {"$type": "color", "x": {"$value": "#000"}},
              "b": {"$type": "string", "y": {"$value": "1px solid {a.x}"}}}
    text = json.dumps(tokens, indent=2)
    refused(mini(tokens), dtcg.UNSUPPORTED_FEATURE, "partial reference", "t.json", line_of(text, "1px solid"))
    ok = {"a": {"$type": "color", "x": {"$value": "#000"}}, "b": {"$type": "color", "y": {"$value": "{a.x}"}}}
    assert dtcg.parse(mini(ok)).tokens["b.y"].type == "color"


def test_a_curly_reference_into_a_token_is_invalid_not_merely_unsupported():
    tokens = {"a": {"$type": "color", "x": {"$value": {"hex": "#000"}}, "arr": {"$value": [1, 2]}},
              "b": {"$type": "string", "y": {"$value": "{a.x.hex}"}}}
    text = json.dumps(tokens, indent=2)
    refused(mini(tokens), dtcg.INVALID, "{a.x.hex} points inside the token a.x", "t.json", line_of(text, "{a.x.hex}"))
    tokens["b"]["y"]["$value"] = "{a.arr.0}"
    text = json.dumps(tokens, indent=2)
    refused(mini(tokens), dtcg.INVALID, "{a.arr.0} points inside the token a.arr", "t.json", line_of(text, "{a.arr.0}"))


def test_two_modifiers_that_define_the_same_token_are_refused_as_non_orthogonal():
    files = sprout_files()
    resolver = load(files, "resolver.json")
    resolver["modifiers"]["density"] = {"contexts": {"tight": [{"$ref": "tight.tokens.json"}]}}
    resolver["resolutionOrder"].append({"$ref": "#/modifiers/density"})
    files = put(files, "resolver.json", resolver)
    files.append({"name": "tight.tokens.json", "text": json.dumps(
        {"semantic": {"$type": "color", "accent": {"$value": "{color.leaf.200}"}}})})
    err = refused(files, dtcg.UNSUPPORTED_RESOLVER, "non-orthogonal modifiers density, theme", "tight.tokens.json")
    assert "semantic.accent" in err.note


def test_independent_modifiers_that_define_different_tokens_are_accepted():
    files = sprout_files()
    resolver = load(files, "resolver.json")
    resolver["modifiers"]["density"] = {"contexts": {"tight": [{"$ref": "tight.tokens.json"}]}, "default": "tight"}
    resolver["resolutionOrder"].append({"$ref": "#/modifiers/density"})
    files = put(files, "resolver.json", resolver)
    files.append({"name": "tight.tokens.json", "text": json.dumps(
        {"space": {"$type": "dimension", "1": {"$value": {"value": 2, "unit": "px"}}}})})
    out = roundtrip(files)
    assert dtcg.same(json.loads(out["files"][-1]["text"]), json.loads(files[-1]["text"]))
    space = next(n for n in dtcg.to_fragment(dtcg.parse(files), TOPIC)["nodes"] if n["title"] == "space.1")
    assert space["props"]["dtcg"]["value"]["value"] == 4
    assert space["props"]["dtcg"]["contexts"]["density/tight"]["value"] == 2


def test_a_token_defined_by_two_sets_or_twice_in_one_context_is_refused():
    files = sprout_files()
    resolver = load(files, "resolver.json")
    resolver["sets"]["extra"] = {"sources": [{"$ref": "extra.tokens.json"}]}
    resolver["resolutionOrder"].append({"$ref": "#/sets/extra"})
    extra = {"color": {"$type": "color", "leaf": {"600": {"$value": "#000000"}}}}
    twice = put(files, "resolver.json", resolver) + [{"name": "extra.tokens.json", "text": json.dumps(extra)}]
    refused(twice, dtcg.UNSUPPORTED_RESOLVER, "token color.leaf.600 defined twice", "extra.tokens.json")
    resolver = load(files, "resolver.json")
    resolver["modifiers"]["theme"]["contexts"]["light"].append({"$ref": "light2.tokens.json"})
    light2 = {"semantic": {"$type": "color", "accent": {"$value": "{color.leaf.200}"}}}
    again = put(files, "resolver.json", resolver) + [{"name": "light2.tokens.json", "text": json.dumps(light2)}]
    refused(again, dtcg.UNSUPPORTED_RESOLVER, "token semantic.accent defined twice", "light2.tokens.json")


def test_a_ref_with_keys_beside_it_is_unsupported_not_invalid():
    cases = [
        edit_resolver(lambda r: r["sets"]["base"]["sources"].append({"$ref": "base.tokens.json", "description": "x"})),
        edit_resolver(lambda r: r["resolutionOrder"].append({"$ref": "#/sets/base", "description": "x"})),
        edit_resolver(lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append({"$ref": "#/sets/base", "x": 1})),
    ]
    wheres = ["set 'base'", "resolutionOrder", "context theme/dark"]
    for files, where in zip(cases, wheres):
        err = refused(files, dtcg.UNSUPPORTED_RESOLVER, f"$ref with keys beside it in {where} (shallow override)",
                      "resolver.json")
        assert "is valid DTCG 2025.10 but unsupported by Vinc" in err.note
        assert err.body()["error"] == dtcg.UNSUPPORTED_RESOLVER and err.body()["file"] == "resolver.json"


def edit_resolver(change) -> list[dict]:
    files = sprout_files()
    resolver = load(files, "resolver.json")
    change(resolver)
    return put(files, "resolver.json", resolver)


RESOLVER_CASES = [
    ("version", lambda r: r.update(version="2025.9"), "resolver version '2025.9'"),
    ("top-level extensions", lambda r: r.update({"$extensions": {"a": 1}}), "resolver key '$extensions'"),
    ("unknown key", lambda r: r.update(imports=[]), "resolver key 'imports'"),
    ("inline source", lambda r: r["sets"]["base"]["sources"].append({"color": {"$value": "#fff"}}),
     "inline source in set 'base'"),
    ("keys beside a source ref", lambda r: r["sets"]["base"]["sources"].append(
        {"$ref": "base.tokens.json", "description": "x"}), "$ref with keys beside it in set 'base' (shallow override)"),
    ("keys beside an order ref", lambda r: r["resolutionOrder"].append({"$ref": "#/sets/base", "description": "x"}),
     "$ref with keys beside it in resolutionOrder (shallow override)"),
    ("keys beside a set ref", lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append(
        {"$ref": "#/sets/base", "x": 1}), "$ref with keys beside it in context theme/dark (shallow override)"),
    ("pointer to defs", lambda r: r["sets"]["base"]["sources"].append({"$ref": "#/$defs/x"}),
     "pointer source '#/$defs/x'"),
    ("pointer into a set", lambda r: r["sets"]["base"]["sources"].append({"$ref": "#/sets/base/sources/0"}),
     "pointer source '#/sets/base/sources/0'"),
    ("remote source", lambda r: r["sets"]["base"]["sources"].append({"$ref": "https://x.test/a.json"}),
     "remote or partial file reference"),
    ("file fragment", lambda r: r["sets"]["base"]["sources"].append({"$ref": "base.tokens.json#/color"}),
     "remote or partial file reference"),
    ("set key", lambda r: r["sets"]["base"].update(extends="x"), "key 'extends' on set 'base'"),
    ("modifier key", lambda r: r["modifiers"]["theme"].update(mode="x"), "key 'mode' on modifier 'theme'"),
    ("set extension key", lambda r: r["sets"]["base"].update({"$custom": 1}), "key '$custom' on set 'base'"),
    ("slash in name", lambda r: r["modifiers"].update({"a/b": {"contexts": {"x": []}}}), "modifier name 'a/b'"),
    ("inline order", lambda r: r["resolutionOrder"].append({"type": "set", "name": "x", "sources": []}),
     "inline set or modifier in resolutionOrder"),
]


@pytest.mark.parametrize("label,change,feature", RESOLVER_CASES, ids=[c[0] for c in RESOLVER_CASES])
def test_unsupported_resolver_features_are_refused_by_name_with_a_line(label, change, feature):
    files = edit_resolver(change)
    err = refused(files, dtcg.UNSUPPORTED_RESOLVER, feature, "resolver.json")
    assert err.line >= 1 and f"resolver.json:L{err.line}" in err.note and err.feature
    assert err.body()["file"] == "resolver.json" and err.body()["line"] == err.line


def test_a_resolver_the_spec_allows_but_the_codec_reads_verbatim_is_accepted():
    def decorate(r):
        r.update({"name": "Sprout", "description": "d", "$schema": "https://example.com/resolver.json"})
        r["sets"]["base"]["description"] = "base set"
        r["sets"]["base"]["$extensions"] = {"z": 1, "a": {"y": 1, "x": 2}}
        r["modifiers"]["theme"]["description"] = "theme"
        r["modifiers"]["theme"]["$extensions"] = {"b": 1, "a": 2}
        r["modifiers"]["theme"]["contexts"]["none"] = []
    files = edit_resolver(decorate)
    out = roundtrip(files)
    assert dtcg.same(json.loads(out["files"][0]["text"]), load(files, "resolver.json"))


def test_the_resolver_defs_key_is_ignored_with_a_warning_and_kept_verbatim():
    def add_defs(r):
        r["$defs"] = {"zeta": {"b": 1, "a": [1, {"d": 1, "c": 2}]}, "alpha": {}}
        r["name"] = "Sprout"
    files = edit_resolver(add_defs)
    parsed = dtcg.parse(files)
    assert len(parsed.warnings) == 1
    assert "resolver.json:L" in parsed.warnings[0] and "$defs is not used" in parsed.warnings[0]
    assert len(parsed.tokens) == 21
    fragment = dtcg.to_fragment(parsed, TOPIC)
    assert fragment["warnings"] == parsed.warnings
    assert fragment["nodes"][0]["props"]["dtcg"]["resolver"]["value"]["$defs"]["zeta"]["a"][1] == {"d": 1, "c": 2}
    out = roundtrip(files)
    assert dtcg.same(json.loads(out["files"][0]["text"]), load(files, "resolver.json"))
    assert list(json.loads(out["files"][0]["text"])["$defs"]) == ["zeta", "alpha"]


def test_the_resolver_may_carry_name_description_schema_and_extensions_on_sets_and_modifiers():
    def decorate(r):
        r.update({"name": "Sprout", "description": "d", "$schema": "https://example.com/r.json"})
        r["sets"]["base"].update({"description": "s", "$extensions": {"k": 1}})
        r["modifiers"]["theme"].update({"description": "m", "$extensions": {"k": 2}})
    parsed = dtcg.parse(edit_resolver(decorate))
    assert parsed.warnings == []
    assert parsed.resolver["name"] == "Sprout"
    for key, value in (("name", 5), ("description", []), ("$schema", {})):
        refused(edit_resolver(lambda r, k=key, v=value: r.update({k: v})), dtcg.INVALID, f"{key} of the resolver must be a string",
                "resolver.json")
    refused(edit_resolver(lambda r: r["sets"]["base"].update({"$extensions": 5})), dtcg.INVALID,
            "$extensions of set 'base' must be an object", "resolver.json")
    refused(edit_resolver(lambda r: r["modifiers"]["theme"].update({"description": 5})), dtcg.INVALID,
            "description of modifier 'theme' must be a string", "resolver.json")


def test_version_and_resolution_order_are_required():
    refused(edit_resolver(lambda r: r.pop("version")), dtcg.INVALID, "needs a version", "resolver.json")
    refused(edit_resolver(lambda r: r.pop("resolutionOrder")), dtcg.INVALID, "needs a resolutionOrder", "resolver.json")
    refused(edit_resolver(lambda r: r.update(resolutionOrder={})), dtcg.INVALID, "must be an array", "resolver.json")


def test_a_modifier_needs_a_context_and_a_default_must_name_one():
    def no_contexts(r):
        r["modifiers"]["theme"].pop("default")
        r["modifiers"]["theme"]["contexts"] = {}
    refused(edit_resolver(no_contexts), dtcg.INVALID, "needs at least one context", "resolver.json")
    refused(edit_resolver(lambda r: r["modifiers"]["theme"].update(default=5)), dtcg.INVALID, "default 5", "resolver.json")
    ok = edit_resolver(lambda r: r["modifiers"]["theme"].pop("default"))
    assert len(dtcg.parse(ok).tokens) == 21


def test_an_inline_resolution_order_entry_needs_a_name_and_a_type_and_is_then_unsupported():
    for entry in ({"type": "set", "sources": []}, {"name": "x", "sources": []}, {"name": 5, "type": "set"}):
        refused(edit_resolver(lambda r, e=entry: r["resolutionOrder"].append(e)), dtcg.INVALID,
                "needs a name and a type", "resolver.json")
    refused(edit_resolver(lambda r: r["resolutionOrder"].append("x")), dtcg.INVALID, "must be an object", "resolver.json")
    refused(edit_resolver(lambda r: r["resolutionOrder"].append({"$ref": 5})), dtcg.INVALID,
            "$ref in resolutionOrder must be a string", "resolver.json")
    refused(edit_resolver(lambda r: r["resolutionOrder"].append({"$ref": "#/sets/base/sources/0"})), dtcg.INVALID,
            "names no set or modifier", "resolver.json")
    inline = {"name": "i", "type": "set", "sources": []}
    err = refused(edit_resolver(lambda r: r["resolutionOrder"].append(inline)), dtcg.UNSUPPORTED_RESOLVER,
                  "inline set or modifier in resolutionOrder", "resolver.json")
    assert "valid DTCG 2025.10 but unsupported by Vinc" in err.note
    err = refused(edit_resolver(lambda r: r["resolutionOrder"].extend([inline, dict(inline)])), dtcg.INVALID,
                  "the inline resolutionOrder name 'i' is used twice", "resolver.json")
    assert int(re.search(r"also at resolver.json:L(\d+)", err.note).group(1)) < err.line
    refused(edit_resolver(lambda r: r["resolutionOrder"].extend([{"name": "i", "type": "foo", "sources": []}])), dtcg.INVALID,
            "has the type 'foo'; it must be 'set' or 'modifier'", "resolver.json")
    refused(edit_resolver(lambda r: r["resolutionOrder"].extend([{"name": "i", "type": "foo"}, dict(inline)])), dtcg.INVALID,
            "has the type 'foo'", "resolver.json")
    two = [{"name": "i", "type": "set", "sources": []}, {"name": "j", "type": "modifier", "contexts": {}}]
    refused(edit_resolver(lambda r: r["resolutionOrder"].extend(two)), dtcg.UNSUPPORTED_RESOLVER,
            "inline set or modifier in resolutionOrder", "resolver.json")


def split_resolver_files() -> list[dict]:
    files = sprout_files()
    resolver = {
        "version": "2025.10",
        "sets": {
            "base": {"sources": [{"$ref": "base.tokens.json"}]},
            "light-colors": {"sources": [{"$ref": "light.tokens.json"}]},
            "dark-colors": {"description": "dark", "sources": [{"$ref": "dark.tokens.json"}]},
        },
        "modifiers": {"theme": {"contexts": {"light": [{"$ref": "#/sets/light-colors"}],
                                              "dark": [{"$ref": "#/sets/dark-colors"}]}, "default": "light"}},
        "resolutionOrder": [{"$ref": "#/sets/base"}, {"$ref": "#/modifiers/theme"}],
    }
    return put(files, "resolver.json", resolver)


def test_a_context_may_reference_a_set_and_that_equals_inlining_its_sources():
    files = split_resolver_files()
    parsed = dtcg.parse(files)
    assert parsed.warnings == []
    assert [f.name for f in parsed.files] == ["base.tokens.json", "light.tokens.json", "dark.tokens.json"]
    assert [f.scopes for f in parsed.files] == [[("set", "base")], [("modifier", "theme", "light")],
                                                  [("modifier", "theme", "dark")]]
    reference = dtcg.parse(sprout_files())
    assert {p: [(o.file, o.scopes) for o in t.occurrences] for p, t in parsed.tokens.items()} == {
        p: [(o.file, o.scopes) for o in t.occurrences] for p, t in reference.tokens.items()}
    out = roundtrip(files)
    for original, exported in zip(files, out["files"]):
        assert dtcg.same(json.loads(original["text"]), json.loads(exported["text"])), original["name"]
    accent = next(n for n in dtcg.to_fragment(parsed, TOPIC)["nodes"] if n["title"] == "semantic.accent")
    assert accent["props"]["dtcg"]["contexts"] == {"theme/light": "{color.leaf.600}", "theme/dark": "{color.leaf.300}"}


def test_a_set_listed_in_resolution_order_and_in_a_context_keeps_one_file_and_both_scopes():
    files = sprout_files()
    resolver = load(files, "resolver.json")
    resolver["modifiers"]["theme"]["contexts"]["light"].append({"$ref": "#/sets/base"})
    files = put(files, "resolver.json", resolver)
    parsed = dtcg.parse(files)
    base = next(f for f in parsed.files if f.name == "base.tokens.json")
    assert base.scopes == [("set", "base"), ("modifier", "theme", "light")]
    leaf = parsed.tokens["color.leaf.600"]
    assert len(leaf.occurrences) == 1 and leaf.occurrences[0].scopes == base.scopes
    node = next(n for n in dtcg.to_fragment(parsed, TOPIC)["nodes"] if n["title"] == "color.leaf.600")
    assert node["props"]["dtcg"]["value"] == node["props"]["dtcg"]["contexts"]["theme/light"]
    out = roundtrip(files)
    assert dtcg.same(json.loads(out["files"][1]["text"]), load(files, "base.tokens.json"))
    root = dtcg.to_fragment(parsed, TOPIC)["nodes"][0]["props"]["dtcg"]
    assert root["files"][0]["scopes"] == [{"set": "base"}, {"modifier": "theme", "context": "light"}]


def test_a_set_may_reference_another_set_and_the_same_file_is_not_a_redefinition():
    files = sprout_files()
    resolver = load(files, "resolver.json")
    resolver["sets"]["all"] = {"sources": [{"$ref": "#/sets/base"}, {"$ref": "base.tokens.json"}]}
    resolver["resolutionOrder"].insert(1, {"$ref": "#/sets/all"})
    parsed = dtcg.parse(put(files, "resolver.json", resolver))
    base = next(f for f in parsed.files if f.name == "base.tokens.json")
    assert base.scopes == [("set", "base"), ("set", "all")]
    assert len(parsed.tokens) == 21 and parsed.warnings == []


def test_sets_and_modifiers_nobody_reaches_are_warned_about_and_their_files_are_ignored():
    def add_unreached(r):
        r["sets"]["spare"] = {"sources": [{"$ref": "missing-spare.json"}]}
        r["modifiers"]["density"] = {"contexts": {"tight": [{"$ref": "tight.json"}]}}
    parsed = dtcg.parse(edit_resolver(add_unreached))
    assert len(parsed.tokens) == 21
    assert any("set 'spare' is neither in resolutionOrder nor referenced" in w for w in parsed.warnings)
    assert any("modifier 'density' is not in resolutionOrder" in w for w in parsed.warnings)


@pytest.mark.parametrize("label,change,message", [
    ("set cycle", lambda r: r["sets"].update(
        a={"sources": [{"$ref": "#/sets/b"}]}, b={"sources": [{"$ref": "#/sets/a"}]}) or
        r["resolutionOrder"].append({"$ref": "#/sets/a"}), "circular reference through set"),
    ("self cycle", lambda r: r["sets"].update(a={"sources": [{"$ref": "#/sets/a"}]}) or
        r["resolutionOrder"].append({"$ref": "#/sets/a"}), "circular reference through set 'a'"),
    ("context to modifier", lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append({"$ref": "#/modifiers/theme"}),
     "a source cannot reference a modifier"),
    ("set to modifier", lambda r: r["sets"]["base"]["sources"].append({"$ref": "#/modifiers/theme"}),
     "a source cannot reference a modifier"),
    ("unknown set", lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append({"$ref": "#/sets/nope"}),
     "names no set"),
    ("into resolution order", lambda r: r["sets"]["base"]["sources"].append({"$ref": "#/resolutionOrder/0"}),
     "a source cannot point into resolutionOrder"),
    ("into resolution order itself", lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append(
        {"$ref": "#/resolutionOrder"}), "a source cannot point into resolutionOrder"),
    ("non object", lambda r: r["sets"]["base"]["sources"].append("base.tokens.json"), "must be an object"),
    ("ref type", lambda r: r["sets"]["base"]["sources"].append({"$ref": 5}), "must be a string"),
    ("path escape", lambda r: r["sets"]["base"]["sources"].append({"$ref": "../x.json"}), "plain relative path"),
])
def test_invalid_same_document_references_are_invalid_dtcg(label, change, message):
    refused(edit_resolver(change), dtcg.INVALID, message, "resolver.json")


def test_a_ref_into_resolution_order_a_duplicate_inline_name_and_a_bad_inline_type_are_invalid():
    for pointer in ("#/resolutionOrder/0", "#/resolutionOrder"):
        err = refused(edit_resolver(lambda r, p=pointer: r["sets"]["base"]["sources"].append({"$ref": p})),
                      dtcg.INVALID, "a source cannot point into resolutionOrder", "resolver.json")
        assert pointer in err.note
    err = refused(edit_resolver(lambda r: r["modifiers"]["theme"]["contexts"]["dark"].append({"$ref": "#/resolutionOrder/1"})),
                  dtcg.INVALID, "a source cannot point into resolutionOrder", "resolver.json")
    inline = {"name": "i", "type": "set", "sources": []}
    err = refused(edit_resolver(lambda r: r["resolutionOrder"].extend([inline, dict(inline)])), dtcg.INVALID,
                  "the inline resolutionOrder name 'i' is used twice", "resolver.json")
    assert "unsupported" not in err.note
    err = refused(edit_resolver(lambda r: r["resolutionOrder"].append({"name": "i", "type": "foo", "sources": []})),
                  dtcg.INVALID, "has the type 'foo'; it must be 'set' or 'modifier'", "resolver.json")
    assert "unsupported" not in err.note


def test_a_dollar_name_that_holds_tokens_is_invalid_and_plain_dollar_metadata_is_kept():
    nested = {"$foo": {"x": {"$value": 1, "$type": "number"}}}
    text = json.dumps(nested, indent=2)
    err = refused(mini(nested), dtcg.INVALID, "'$foo' holds tokens, but names must not begin with $", "t.json",
                  line_of(text, '"$foo"'))
    assert "unsupported" not in err.note
    kept = {"$vendor": {"setting": 1}, "g": {"$type": "number", "x": {"$value": 1}}}
    assert dtcg.same(json.loads(roundtrip(mini(kept))["files"][1]["text"]), kept)


def test_the_resolver_cannot_reference_itself_and_a_missing_file_names_its_line():
    err = refused(edit_resolver(lambda r: r["sets"]["base"]["sources"].append({"$ref": "resolver.json"})),
                  dtcg.INVALID, "cannot reference itself", "resolver.json")
    assert err.line > 1


def test_spec_valid_features_are_unsupported_by_vinc_and_invalid_input_is_not_called_that():
    tokens_ref = {"a": {"$type": "color", "x": {"$value": "#000"}, "y": {"$value": {"$ref": "#/a/x/$value"}}}}
    unsupported = [
        (mini(tokens_ref), "JSON Pointer $ref reference"),
        (mini({"a": {"$type": "color", "$extends": "b", "x": {"$value": "#000"}}}), "group $extends"),
        (mini({"a": {"$type": "color", "$root": {"$value": "#000"}}}), "group $root"),
        (edit_resolver(lambda r: r["sets"]["base"]["sources"].append({"color": {}})), "inline source"),
        (edit_resolver(lambda r: r["sets"]["base"]["sources"].append({"$ref": "a.json#/b"})), "remote or partial file reference"),
        (edit_resolver(lambda r: r["sets"]["base"]["sources"].append({"$ref": "https://x.test/a.json"})),
         "remote or partial file reference"),
    ]
    for files, feature in unsupported:
        with pytest.raises(dtcg.DtcgError) as caught:
            dtcg.parse(files)
        note = caught.value.note
        assert caught.value.code in (dtcg.UNSUPPORTED_FEATURE, dtcg.UNSUPPORTED_RESOLVER)
        assert feature in note and "is valid DTCG 2025.10 but unsupported by Vinc" in note
        assert "invalid" not in note.lower()
    two_sets = sprout_files()
    resolver = load(two_sets, "resolver.json")
    resolver["sets"]["extra"] = {"sources": [{"$ref": "extra.tokens.json"}]}
    resolver["resolutionOrder"].append({"$ref": "#/sets/extra"})
    two_sets = put(two_sets, "resolver.json", resolver) + [{"name": "extra.tokens.json", "text": json.dumps(
        {"color": {"$type": "color", "leaf": {"600": {"$value": "#000000"}}}})}]
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.parse(two_sets)
    assert "the spec lets the later source win" in caught.value.note.lower()
    assert "unsupported by Vinc" in caught.value.note and "invalid" not in caught.value.note.lower()
    for files in (mini({"a": {"x": {"$value": 1}}}), mini({"a.b": {"$type": "number", "x": {"$value": 1}}})):
        with pytest.raises(dtcg.DtcgError) as caught:
            dtcg.parse(files)
        assert caught.value.code == dtcg.INVALID and "unsupported" not in caught.value.note.lower()


def test_names_may_hold_spaces_and_slashes_but_not_dots_braces_or_a_leading_dollar():
    tokens = {"my group": {"$type": "number", "a/b c": {"$value": 1}, "plain": {"$value": 2}}, "x/y": {"$type": "number", "z": {"$value": 3}}}
    out = roundtrip(mini(tokens))
    assert dtcg.same(json.loads(out["files"][1]["text"]), tokens)
    fragment = dtcg.to_fragment(dtcg.parse(mini(tokens)), TOPIC)
    ids = {n["title"]: n["id"] for n in fragment["nodes"]}
    assert ids["my group.a/b c"].startswith("concept:sprout-design-tokens.my-group.a-b-c-")
    assert ids["my group.plain"].startswith("concept:sprout-design-tokens.my-group.plain-")
    for name in ("a.b", "a{b", "a}b", ""):
        refused(mini({name: {"$type": "number", "x": {"$value": 1}}}), dtcg.INVALID, "must be non-empty", "t.json")
    refused(mini({"$bad": {"$value": 1, "$type": "number"}}), dtcg.INVALID, "names must not begin with $", "t.json")
    refused(mini({"g": {"$type": "number", "$tok": {"$value": 1}}}), dtcg.INVALID, "names must not begin with $", "t.json")
    assert dtcg.parse(mini({"g": {"$type": "number", "$tool": {"setting": 1}, "x": {"$value": 1}}})).tokens["g.x"].type == "number"


@pytest.mark.parametrize("tokens", [
    {"$foo": {"x": {"$value": 1, "$type": "number"}}},
    {"g": {"$foo": {"deep": {"er": {"x": {"$value": 1, "$type": "number"}}}}}},
    {"g": {"$foo": [{"x": {"$value": 1}}]}},
    {"$foo": {"$type": "number", "x": {"$value": 1}}},
])
def test_a_dollar_name_that_holds_tokens_anywhere_inside_is_invalid_not_stored_silently(tokens):
    text = json.dumps(tokens, indent=2)
    err = refused(mini(tokens), dtcg.INVALID, "'$foo' holds tokens, but names must not begin with $", "t.json",
                  line_of(text, '"$foo"'))
    assert err.code == dtcg.INVALID


def test_other_dollar_metadata_is_still_stored_verbatim():
    tokens = {"$vendor": {"setting": {"b": 1, "a": [1, 2]}, "flag": True}, "$note": "n",
              "g": {"$type": "number", "$extensions": {"k": {"$value": "opaque"}}, "x": {"$value": 1}}}
    out = roundtrip(mini(tokens))
    assert dtcg.same(json.loads(out["files"][1]["text"]), tokens)


def test_the_resolver_default_must_name_a_context_and_order_entries_must_exist():
    invalid = edit_resolver(lambda r: r["modifiers"]["theme"].update(default="sepia"))
    refused(invalid, dtcg.INVALID, "default 'sepia'", "resolver.json")
    invalid = edit_resolver(lambda r: r["resolutionOrder"].append({"$ref": "#/sets/nope"}))
    refused(invalid, dtcg.INVALID, "names no set or modifier", "resolver.json")


def test_malformed_input_is_refused_with_file_and_line():
    files = sprout_files()
    text = files[1]["text"].replace('"hex": "#2E7D32"', '"hex": "#2E7D32",')
    err = refused(put(files, "base.tokens.json", text), dtcg.INVALID, "invalid JSON", "base.tokens.json")
    assert err.line == line_of(text, '"hex": "#2E7D32",')
    dup = '{"a": {"$value": 1, "$type": "number"},\n "a": {"$value": 2}}'
    files = mini({})
    files[1]["text"] = dup
    refused(files, dtcg.INVALID, "duplicate key 'a'", "t.json", 2)
    files[1]["text"] = '{"a": {"$type": "number", "$value": NaN}}'
    refused(files, dtcg.INVALID, "invalid JSON", "t.json")
    files[1]["text"] = '{"a": {"$type": "number", "$value": 1e999}}'
    refused(files, dtcg.INVALID, "invalid JSON", "t.json")
    files[1]["text"] = "[1]"
    refused(files, dtcg.INVALID, "must be a JSON object", "t.json", 1)


def test_missing_untyped_cyclic_and_badly_named_things_are_refused():
    files = sprout_files()
    refused([f for f in files if f["name"] != "dark.tokens.json"], dtcg.INVALID,
            "the file 'dark.tokens.json' is not among the files", "resolver.json")
    refused(mini({"a": {"x": {"$value": 1}}}), dtcg.INVALID, "token a.x has no $type", "t.json")
    cyc = {"a": {"x": {"$value": "{a.y}"}, "y": {"$value": "{a.x}"}}}
    refused(mini(cyc), dtcg.INVALID, "alias cycle", "t.json")
    refused(mini({"a.b": {"$type": "number", "x": {"$value": 1}}}), dtcg.INVALID, "name 'a.b'", "t.json")
    refused(mini({"a": {"$type": "number", "x": {"$value": 1, "child": {"$value": 2}}}}),
            dtcg.INVALID, "token a.x has a child 'child'", "t.json")
    refused(mini({"a": {"$type": "number", "x": 5}}), dtcg.INVALID, "must be an object", "t.json")
    refused(mini({"a": {"$type": 5, "x": {"$value": 1}}}), dtcg.INVALID, "$type of a must be a string", "t.json")
    refused(mini({"a": {"$type": "number", "x": {"$value": 1, "$deprecated": 3}}}), dtcg.INVALID,
            "$deprecated", "t.json")
    refused(mini({"a": {"$type": "number", "x\u001fy": {"$value": 1}}}), dtcg.INVALID, "U+001F", "t.json")
    refused(mini({"a": {"$type": "number", "x": {"$value": "\ud800"}}}), dtcg.INVALID, "lone surrogate", "t.json")


def test_conflicting_types_or_a_token_inside_a_token_path_are_refused():
    files = sprout_files()
    dark = load(files, "dark.tokens.json")
    dark["semantic"]["surface"]["$type"] = "dimension"
    refused(put(files, "dark.tokens.json", dark), dtcg.INVALID, "token semantic.surface has the types", "dark.tokens.json")
    clash = put(files, "light.tokens.json", {"color": {"$type": "color", "leaf": {"$value": "#000"}}})
    refused(clash, dtcg.INVALID, "color.leaf.600 sits inside the token color.leaf", "base.tokens.json")


def test_extra_files_not_named_by_the_resolver_are_ignored_with_a_warning():
    files = sprout_files() + [{"name": "notes.json", "text": "{}"}]
    parsed = dtcg.parse(files)
    assert parsed.warnings == ["notes.json: not referenced by the resolver; ignored"]
    refused(files[:1] + [{"name": "../escape.json", "text": "{}"}], dtcg.INVALID, "plain relative paths", "../escape.json")
    refused(files + [files[1]], dtcg.INVALID, "file given twice", "base.tokens.json")
    refused(files[1:], dtcg.INVALID, "the resolver file 'resolver.json' is not among the files", "resolver.json")


def test_oversized_input_and_oversized_nodes_are_refused(monkeypatch):
    monkeypatch.setattr(dtcg, "MAX_TEXT_BYTES", 200)
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.parse(sprout_files())
    assert caught.value.code == dtcg.TOO_LARGE
    monkeypatch.setattr(dtcg, "MAX_TEXT_BYTES", 4 * 1024 * 1024)
    parsed = dtcg.parse(sprout_files())
    monkeypatch.setattr(dtcg, "MAX_PROPS_CHARS", 300)
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.to_fragment(parsed, TOPIC)
    assert caught.value.code == dtcg.TOO_LARGE


def test_the_fragment_is_a_valid_write_shape_for_the_graph_merge():
    fragment = dtcg.to_fragment(dtcg.parse(sprout_files()), TOPIC)
    assert set(fragment) == {"nodes", "edges", "warnings"}
    for node in fragment["nodes"]:
        assert set(node) <= {"id", "type", "title", "domain", "tags", "props", "one_liner"}
        assert node["id"].startswith("concept:")
    ids = {n["id"] for n in fragment["nodes"]}
    assert all(e["from"] in ids and e["to"] in ids for e in fragment["edges"])


def test_from_nodes_names_a_missing_token_a_stale_token_and_a_malformed_set():
    nodes = stored(dtcg.to_fragment(dtcg.parse(sprout_files()), TOPIC))
    gone = [n for n in nodes if n["title"] != "semantic.accent"]
    out = dtcg.from_nodes(gone)
    assert out["tokens"] == 20
    assert out["missing"] == [{"path": "semantic.accent", "file": "light.tokens.json"},
                              {"path": "semantic.accent", "file": "dark.tokens.json"}]
    assert "accent" not in json.loads(out["files"][2]["text"])["semantic"]
    removed = copy.deepcopy(nodes)
    root = removed[0]["props"]["dtcg"]
    for spec in root["files"][1:]:
        spec["skeleton"][0][2] = [e for e in spec["skeleton"][0][2] if e[1] != "text"]
    assert dtcg.from_nodes(removed)["stale"] == ["semantic.text"]
    broken = copy.deepcopy(nodes)
    del broken[0]["props"]["dtcg"]["files"][0]["skeleton"]
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.from_nodes(broken)
    assert caught.value.code == dtcg.INCONSISTENT_SET and "KeyError" in caught.value.note


def test_from_nodes_refuses_no_set_two_sets_and_duplicate_paths():
    nodes = stored(dtcg.to_fragment(dtcg.parse(sprout_files()), TOPIC))
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.from_nodes(nodes[1:])
    assert caught.value.code == dtcg.NO_SET
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.from_nodes([])
    assert caught.value.code == dtcg.NO_SET
    second = copy.deepcopy(nodes[0])
    second["id"] = "concept:other"
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.from_nodes([*nodes, second])
    assert caught.value.code == dtcg.AMBIGUOUS_SET and "concept:other" in caught.value.note
    twin = copy.deepcopy(nodes[1])
    twin["id"] = "concept:twin"
    with pytest.raises(dtcg.DtcgError) as caught:
        dtcg.from_nodes([*nodes, twin])
    assert caught.value.code == dtcg.INCONSISTENT_SET and "concept:twin" in caught.value.note


def exported() -> list[dict]:
    return roundtrip(sprout_files())["files"]


def local(files: list[dict], **changes) -> dict:
    out = {f["name"]: f["text"] for f in files}
    out.update(changes)
    return out


def test_a_folder_equal_to_the_export_has_no_drift_even_when_formatted_differently():
    files = exported()
    assert dtcg.diff_files(files, local(files)) == []
    squeezed = {f["name"]: json.dumps(json.loads(f["text"]), separators=(",", ":")) for f in files}
    assert dtcg.diff_files(files, squeezed) == []


def test_editing_a_semantic_token_in_the_file_names_that_token_as_drift():
    files = exported()
    light = json.loads(files[2]["text"])
    light["semantic"]["moisture-low"]["$value"] = "{color.alert.800}"
    drift = dtcg.diff_files(files, local(files, **{"light.tokens.json": json.dumps(light)}))
    assert drift == [{"file": "light.tokens.json", "path": "semantic.moisture-low", "token": True,
                      "kind": "changed", "detail": "differs in $value"}]


def test_drift_names_added_removed_reordered_and_changed_things():
    files = exported()
    base = json.loads(files[1]["text"])
    base["color"]["leaf"]["700"] = {"$value": {"colorSpace": "srgb", "components": [0, 0, 0], "hex": "#000000"}}
    del base["space"]["2"]
    base["color"]["alert"] = {k: base["color"]["alert"][k] for k in ("800", "600", "300")}
    base["font-size"]["$type"] = "number"
    base["color"]["soil"]["900"]["$value"]["hex"] = "#000000"
    base["extra"] = {"a": {"$value": 1}, "b": {}}
    drift = dtcg.diff_files(files, local(files, **{"base.tokens.json": json.dumps(base)}))
    by = {(d["path"], d["kind"]): d for d in drift}
    assert ("color.leaf.700", "missing_in_graph") in by and by[("color.leaf.700", "missing_in_graph")]["token"]
    assert ("space.2", "missing_in_file") in by
    assert ("color.alert", "order") in by
    assert by[("font-size.$type", "changed")]["detail"] == 'graph "dimension" but file "number"'
    assert by[("color.soil.900", "changed")]["detail"] == "differs in $value"
    assert ("extra.a", "missing_in_graph") in by and ("extra.b", "missing_in_graph") in by
    assert not by[("extra.b", "missing_in_graph")]["token"]
    assert all(d["file"] == "base.tokens.json" for d in drift)


def test_a_key_order_change_inside_a_token_is_drift_and_named():
    files = exported()
    base = json.loads(files[1]["text"])
    value = base["space"]["1"]["$value"]
    base["space"]["1"]["$value"] = {"unit": value["unit"], "value": value["value"]}
    drift = dtcg.diff_files(files, local(files, **{"base.tokens.json": json.dumps(base)}))
    assert [(d["path"], d["kind"]) for d in drift] == [("space.1", "changed")]
    assert drift[0]["detail"] == "differs in $value"


def test_a_missing_file_and_an_unreadable_file_are_drift_by_name():
    files = exported()
    actual = local(files)
    del actual["dark.tokens.json"]
    actual["light.tokens.json"] = "{ not json"
    drift = dtcg.diff_files(files, actual)
    assert {(d["file"], d["kind"]) for d in drift} == {("dark.tokens.json", "file_missing"),
                                                      ("light.tokens.json", "invalid_file")}
    assert "invalid JSON" in next(d for d in drift if d["kind"] == "invalid_file")["detail"]
    actual = local(files)
    actual["resolver.json"] = actual["resolver.json"].replace('"default": "light"', '"default": "dark"')
    drift = dtcg.diff_files(files, actual)
    assert [(d["file"], d["path"], d["kind"]) for d in drift] == [("resolver.json", "modifiers.theme.default", "changed")]


def test_safe_names_exclude_paths_that_leave_the_folder():
    for good in ("a.json", "dir/a.json", "a b.json"):
        assert dtcg.safe_name(good)
    for bad in ("", "/a.json", "../a.json", "a/../b.json", "./a.json", "a//b.json", "a\\b.json", "c:/a.json",
                "a#b.json", "a\x00.json", None, 5):
        assert not dtcg.safe_name(bad)


def test_order_hints_record_only_objects_that_are_not_in_sorted_order():
    value = {"b": {"y": 1, "x": 2}, "a": [{"d": 1, "c": 2}, {"e": 1}]}
    hints = dtcg.order_hints(value, "/v")
    assert hints == {"/v": ["b", "a"], "/v/b": ["y", "x"], "/v/a/0": ["d", "c"]}
    assert dtcg.same(dtcg.ordered(json.loads(json.dumps(value, sort_keys=True)), hints, "/v"), value)
    assert dtcg.order_hints({"a": 1, "b": {"c": 1}}) == {}
    assert list(dtcg.ordered({"b": 1, "a": 2, "c": 3}, {"": ["c", "ghost", "b"]})) == ["c", "b", "a"]
