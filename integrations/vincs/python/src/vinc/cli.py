from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:2] == ["eval", "run"]:
        from .kit.cli import eval_main
        return eval_main(args[1:])
    if args[:1] == ["agent"]:
        from .kit.cli import main as agent_main
        return agent_main(args[1:])
    runtime = Path(__file__).resolve().parent / "_runtime"
    code = (
        "import sys; sys.path.insert(0, sys.argv.pop(1)); sys.argv[0] = 'vinc'; "
        "from api.cli import main; raise SystemExit(main())"
    )
    command = [sys.executable, "-I", "-c", code, str(runtime),
               *(sys.argv[1:] if argv is None else argv)]
    try:
        return subprocess.call(command)
    except KeyboardInterrupt:
        return 130
