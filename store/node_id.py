from __future__ import annotations

ID_LIMIT = 80


def id_body(nid: str) -> str:
    return nid.split(":", 1)[1] if ":" in nid else nid
