from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import tools

FILE = Path(__file__).with_name("tool_reference.json")


def serialized() -> str:
    return json.dumps({"version": 1, "tools": tools.reference_export(hub=True)},
                      ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    expected = serialized()
    if args.check:
        if not FILE.exists() or FILE.read_text(encoding="utf-8") != expected:
            print("tool reference drift: run python -m vinc_mcp.tool_reference", file=sys.stderr)
            return 1
        return 0
    FILE.write_text(expected, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
