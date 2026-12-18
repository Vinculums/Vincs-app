# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN_RS = os.path.join(ROOT, "app", "src-tauri", "src", "main.rs")

HUB_ONLY_BY_DECISION: dict[str, str] = {
    "schema": "compares the schema file with a store catalog, which operators run on a store copy or the hub",
    "migrate-lex": "rebuilds the text index on an offline copy of a store before a hub switches to it",
    "migrate-body-mentions": "opt-in schema change an operator runs against a store file",
    "migrate-starter-roles": "data migration an operator runs against a hub store file",
    "migrate-identifiers": "identifier index backfill an operator runs against a store file",
    "store-probe": "child the engine starts on itself to open and close a store before WAL replay",
    "store-rebuild": "rebuilds a read-only store into an empty directory during a hub migration",
    "selfhost": "passwords, people and seats of a self-hosted hub, run inside the hub container",
}


def python_parser() -> argparse.ArgumentParser:
    from api import cli
    return cli.build_parser()


def python_verbs(parser: argparse.ArgumentParser) -> set[str]:
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if len(actions) != 1:
        raise AssertionError(f"expected one top-level subparsers action, found {len(actions)}")
    return set(actions[0].choices)


def rust_cli_verbs() -> list[str]:
    with open(MAIN_RS, encoding="utf-8") as fh:
        src = fh.read()
    found = re.search(r"const CLI_VERBS: \[&str; \d+\] = \[(.*?)\];", src, re.S)
    if found is None:
        raise AssertionError(f"CLI_VERBS array not found in {MAIN_RS}")
    return re.findall(r'"([^"]*)"', found.group(1))


class CliVerbsMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.parser = python_parser()
        cls.python = python_verbs(cls.parser)
        entries = rust_cli_verbs()
        cls.rust_flags = {e for e in entries if e.startswith("-")}
        cls.rust_verbs = {e for e in entries if not e.startswith("-")}

    def _no_entries(self, entries: list[str]) -> None:
        if entries:
            self.fail("\n".join(entries))

    def test_every_python_verb_is_listed_or_hub_only(self) -> None:
        self._no_entries([
            f"python CLI verb {verb!r} is neither in CLI_VERBS (app/src-tauri/src/main.rs) nor in "
            "HUB_ONLY_BY_DECISION; decide whether the desktop binary forwards it"
            for verb in sorted(self.python - self.rust_verbs - set(HUB_ONLY_BY_DECISION))])

    def test_rust_names_only_python_verbs(self) -> None:
        self._no_entries([
            f"CLI_VERBS names {verb!r}, which the python CLI parser does not have"
            for verb in sorted(self.rust_verbs - self.python)])

    def test_rust_flags_are_root_options(self) -> None:
        options = set(self.parser._option_string_actions)
        self._no_entries([
            f"CLI_VERBS names {flag!r}, which is not an option of the python CLI root parser"
            for flag in sorted(self.rust_flags - options)])

    def test_no_verb_is_both_listed_and_hub_only(self) -> None:
        self._no_entries([
            f"{verb!r} is in CLI_VERBS and in HUB_ONLY_BY_DECISION; keep it in one of them"
            for verb in sorted(self.rust_verbs & set(HUB_ONLY_BY_DECISION))])

    def test_hub_only_verbs_still_exist(self) -> None:
        self._no_entries([
            f"hub-only verb {verb!r} is no longer a python CLI verb; remove it from the set"
            for verb in sorted(set(HUB_ONLY_BY_DECISION) - self.python)])

    def test_every_hub_only_verb_has_a_reason(self) -> None:
        self._no_entries([
            f"hub-only verb {verb!r} has no reason; write one line saying why it stays off the desktop"
            for verb, reason in sorted(HUB_ONLY_BY_DECISION.items()) if not reason.strip()])


if __name__ == "__main__":
    unittest.main()
