from __future__ import annotations

import io
import json
import zipfile

MANIFEST_NAME = "manifest.json"
FRAGMENT_NAME = "fragment.json"
DOC_DIR = "documents/"

MAX_ENTRIES = 10_000
MAX_UNCOMPRESSED = 64 * 1024 * 1024

__all__ = [
    "DOC_DIR",
    "FRAGMENT_NAME",
    "MANIFEST_NAME",
    "MAX_ENTRIES",
    "MAX_UNCOMPRESSED",
    "from_bytes",
    "is_zip",
    "read_file",
    "to_bytes",
    "write_file",
]


def is_zip(data: bytes) -> bool:
    return data[:2] == b"PK"


def to_bytes(pack: dict) -> bytes:
    body = dict(pack)
    documents = body.pop("documents", None) or []
    fragment = body.pop("fragment", None) or {"nodes": [], "edges": []}
    body.pop("executed", None)
    buf = io.BytesIO()
    fixed = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        def put(name: str, obj) -> None:
            zi = zipfile.ZipInfo(name, date_time=fixed)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, json.dumps(obj, ensure_ascii=False, indent=2))
        put(MANIFEST_NAME, body)
        put(FRAGMENT_NAME, fragment)
        for i, doc in enumerate(documents, 1):
            put(f"{DOC_DIR}{i:04d}.json", doc)
    return buf.getvalue()


def from_bytes(data: bytes) -> dict:
    if not is_zip(data):
        return json.loads(data.decode("utf-8"))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError(f"not a vinc pack: too many entries ({len(infos)} > {MAX_ENTRIES})")
        total = sum(i.file_size for i in infos)
        if total > MAX_UNCOMPRESSED:
            raise ValueError(
                f"vinc pack inflates past the {MAX_UNCOMPRESSED}-byte limit "
                f"(declares {total} bytes uncompressed) — refused")
        names = set(z.namelist())
        if MANIFEST_NAME not in names:
            raise ValueError("not a vinc pack: manifest.json missing")
        pack = json.loads(z.read(MANIFEST_NAME).decode("utf-8"))
        pack["fragment"] = (json.loads(z.read(FRAGMENT_NAME).decode("utf-8"))
                            if FRAGMENT_NAME in names else {"nodes": [], "edges": []})
        docs = sorted(n for n in names
                      if n.startswith(DOC_DIR) and n.endswith(".json"))
        if docs:
            pack["documents"] = [json.loads(z.read(n).decode("utf-8")) for n in docs]
    return pack


def read_file(path) -> dict:
    with open(path, "rb") as f:
        return from_bytes(f.read())


def write_file(path, pack: dict) -> int:
    data = to_bytes(pack)
    with open(path, "wb") as f:
        f.write(data)
    return len(data)
