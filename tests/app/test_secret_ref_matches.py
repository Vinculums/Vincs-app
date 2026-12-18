# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
import sys
import unittest
from dataclasses import dataclass

from _src import ROOT

sys.path.insert(0, str(ROOT))
from store import location  # noqa: E402

RUST = ROOT / "app" / "src-tauri" / "src" / "storage_secret.rs"

VALID = [
    "a",
    "0",
    "vinc-database:graph.example.com/vinc",
    "A.b_c:d/e@f-g",
    "env:VINC_DATABASE_SECRET",
    "a" * 200,
]
INVALID = [
    "",
    "a" * 201,
    "has space",
    "tab\there",
    "inner\nnewline",
    "한글",
    "é",
    "ａ",
    "a;b",
    "a\\b",
    "a#b",
    "a?b",
    "a+b",
    "a=b",
    "a%b",
    "a!b",
    "a'b",
    'a"b',
]
NOT_TEXT = [None, 123, ["x"], {"x": 1}, True]

KNOWN_DIFFERENT = {
    " padded ": ("padded", None),
    "padded\n": ("padded", None),
    "\tpadded": ("padded", None),
}


@dataclass(frozen=True)
class RustRule:
    mode_key: str
    mode_value: str
    database_key: str
    ref_key: str
    max_len: int
    extra_chars: str


def rust_rule() -> RustRule:
    src = RUST.read_text(encoding="utf-8")
    found = re.search(r"pub fn secret_ref\(config: &str\) -> Option<String> \{\n(.*?)\n\}\n", src, re.S)
    if found is None:
        raise AssertionError(f"pub fn secret_ref not found in {RUST}")
    body = found.group(1)
    mode = re.search(r'serde_json::from_str\(config\)\.ok\(\)\?;\s*'
                     r'if v\.get\("(\w+)"\)\?\.as_str\(\)\? != "(\w+)" \{\s*return None;\s*\}', body)
    ref = re.search(r'let name = v\.get\("(\w+)"\)\?\.get\("(\w+)"\)\?\.as_str\(\)\?;', body)
    rule = re.search(r"let ok = !name\.is_empty\(\)\s*&& name\.len\(\) <= (\d+)\s*"
                     r'&& name\s*\.chars\(\)\s*\.all\(\|c\| c\.is_ascii_alphanumeric\(\) \|\| "([^"]*)"\.contains\(c\)\);',
                     body)
    tail = re.search(r"if ok \{\s*Some\(name\.to_string\(\)\)\s*\} else \{\s*None\s*\}", body)
    missing = [what for what, hit in (("mode check", mode), ("name lookup", ref),
                                      ("name rule", rule), ("result", tail)) if hit is None]
    if missing:
        raise AssertionError(
            f"secret_ref in {RUST.name} no longer has the shape this test models ({', '.join(missing)}); "
            "update rust_rule() and rust_secret_ref() together with the Rust function")
    return RustRule(mode_key=mode.group(1), mode_value=mode.group(2), database_key=ref.group(1),
                    ref_key=ref.group(2), max_len=int(rule.group(1)), extra_chars=rule.group(2))


def rust_secret_ref(text: str, rule: RustRule) -> str | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    mode = value.get(rule.mode_key)
    if not isinstance(mode, str) or mode != rule.mode_value:
        return None
    database = value.get(rule.database_key)
    if not isinstance(database, dict):
        return None
    name = database.get(rule.ref_key)
    if not isinstance(name, str):
        return None
    ok = (name != "" and len(name.encode("utf-8")) <= rule.max_len
          and all((c.isascii() and c.isalnum()) or c in rule.extra_chars for c in name))
    return name if ok else None


def config_with(rule: RustRule, ref, mode: str | None = None) -> dict:
    return {rule.mode_key: mode or rule.mode_value,
            rule.database_key: {"engine": "neo4j", "uri": "neo4j+s://graph.example.com:7687",
                                "database": "vinc", "user": "vinc", rule.ref_key: ref}}


def python_secret_ref(conf: dict) -> str | None:
    try:
        loc = location.read_location(conf)
    except location.LocationError:
        return None
    return loc.secret_ref if isinstance(loc, location.DatabaseLocation) else None


class SecretRefMatchesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rule = rust_rule()

    def both(self, ref, mode: str | None = None) -> tuple[str | None, str | None]:
        conf = config_with(self.rule, ref, mode)
        return python_secret_ref(conf), rust_secret_ref(json.dumps(conf), self.rule)

    def test_the_name_the_shell_hands_over_is_the_one_the_parser_accepts(self) -> None:
        for ref in VALID:
            with self.subTest(ref=ref[:40]):
                self.assertEqual(self.both(ref), (ref, ref))

    def test_both_refuse_the_same_names(self) -> None:
        for ref in INVALID:
            with self.subTest(ref=ref[:40]):
                self.assertEqual(self.both(ref), (None, None))

    def test_both_refuse_a_name_that_is_not_text(self) -> None:
        for ref in NOT_TEXT:
            with self.subTest(ref=ref):
                self.assertEqual(self.both(ref), (None, None))

    def test_only_the_database_mode_has_a_name(self) -> None:
        for mode in ("local", "account", "none", "Database"):
            with self.subTest(mode=mode):
                self.assertEqual(self.both("vinc-database:x", mode=mode), (None, None))
        no_block = {self.rule.mode_key: self.rule.mode_value}
        self.assertEqual((python_secret_ref(no_block), rust_secret_ref(json.dumps(no_block), self.rule)),
                         (None, None))

    def test_rust_reads_no_name_from_text_that_is_not_a_database_config(self) -> None:
        for text in ("not json", "", "[]", "null", '"database"', "{}"):
            with self.subTest(text=text):
                self.assertIsNone(rust_secret_ref(text, self.rule))

    def test_known_difference_is_still_a_difference(self) -> None:
        for ref, expected in KNOWN_DIFFERENT.items():
            with self.subTest(ref=ref):
                self.assertEqual(self.both(ref), expected,
                                 "the two sides now answer alike: move this sample to VALID and drop it here")

    def test_the_environment_variable_has_one_name(self) -> None:
        src = RUST.read_text(encoding="utf-8")
        found = re.search(r'pub const SECRET_ENV: &str = "(\w+)";', src)
        self.assertIsNotNone(found, f"SECRET_ENV not found in {RUST.name}")
        self.assertEqual(found.group(1), location.SECRET_ENV)


if __name__ == "__main__":
    unittest.main()
