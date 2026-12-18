# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys

from .bridge import Bridge
from .rpc import Dispatcher


def serve(bridge: Bridge) -> int:
    dispatcher = Dispatcher(bridge)
    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                print("vinc-mcp: skipping non-JSON line", file=sys.stderr)
                continue
            reply = dispatcher.handle(msg)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    finally:
        bridge.close()
    return 0
