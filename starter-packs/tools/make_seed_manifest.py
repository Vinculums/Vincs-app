# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
PACKS = TOOLS.parent
sys.path.insert(0, str(TOOLS.parents[1]))
from api import packfile                   # noqa: E402

MAX_PACK_BYTES = 2 * 1024 * 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PACKS / "seed-json"),
                    help="JSON 팩과 매니페스트를 낼 디렉터리(기본: starter-packs/seed-json)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    src = json.loads((PACKS / "official-packs.json").read_text(encoding="utf-8"))
    manifest, over = [], []
    for e in src:
        zpath = PACKS / e["file"]
        if not zpath.exists():
            print(f"  MISSING {e['file']}", file=sys.stderr)
            return 1
        pack = packfile.from_bytes(zpath.read_bytes())
        name = Path(e["file"]).name.replace(".vincpack", ".json.vincpack")
        text = json.dumps(pack, ensure_ascii=False, indent=2) + "\n"
        size = len(text.encode("utf-8"))
        (out / name).write_text(text, encoding="utf-8")
        entry = dict(e); entry["file"] = name
        manifest.append(entry)
        flag = "  ⚠ 2MB 초과 — 시딩이 SKIP 한다" if size > MAX_PACK_BYTES else ""
        if size > MAX_PACK_BYTES:
            over.append(name)
        print(f"  {e['file']:34} -> {name}  {size/1024/1024:.2f}MB  "
              f"docs={len(pack.get('documents') or [])}{flag}")

    (out / "official-packs.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\n매니페스트: {out / 'official-packs.json'} ({len(manifest)}개)")
    if over:
        print(f"⚠ 상한 초과 {len(over)}건 — 시딩 전에 해결할 것: {', '.join(over)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
