# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import urllib.parse

from . import selfhost

DEFAULT_DIR = "/srv/vinc/web"
PREFIX = "/app/"

_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")

_TYPES = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json", ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf",
    ".wasm": "application/wasm", ".map": "application/json", ".txt": "text/plain; charset=utf-8",
}


def web_dir() -> str:
    return os.path.realpath(os.environ.get("VINC_WEB_DIR") or DEFAULT_DIR)


def resolve(path: str, root: str | None = None) -> tuple[str | None, bool]:
    root = root or web_dir()
    rel = urllib.parse.unquote(path[len(PREFIX):]) if path.startswith(PREFIX) else ""
    if "\x00" in rel or "\\" in rel:
        return None, False
    target = os.path.realpath(os.path.join(root, rel)) if rel else os.path.join(root, "index.html")
    if target != root and not target.startswith(root + os.sep):
        return None, False
    if os.path.isfile(target):
        return target, False
    last = rel.rstrip("/").rsplit("/", 1)[-1]
    if "." in last:
        return None, False
    index = os.path.join(root, "index.html")
    return (index, True) if os.path.isfile(index) else (None, False)


def _headers(file: str, root: str) -> dict:
    rel = os.path.relpath(file, root).replace(os.sep, "/")
    name = rel.rsplit("/", 1)[-1]
    if rel == "index.html":
        cache = "no-store"
    elif rel.startswith("assets/"):
        cache = "public, max-age=31536000, immutable"
    else:
        cache = "no-cache"
    ext = os.path.splitext(name)[1].lower()
    return {"Content-Type": _TYPES.get(ext, "application/octet-stream"), "Cache-Control": cache,
            "Content-Security-Policy": _CSP, "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}


def _send(handler, code: int, body: bytes, headers: dict, *, head: bool = False) -> None:
    handler.send_response(code)
    for k, v in headers.items():
        handler.send_header(k, v)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    if not head:
        handler.wfile.write(body)


def handle(handler, method: str) -> bool:
    if not selfhost.enabled() or method not in ("GET", "HEAD"):
        return False
    path = urllib.parse.urlparse(handler.path).path
    head = method == "HEAD"
    if path in ("/", "/app"):
        _send(handler, 308, b"", {"Location": PREFIX, "Cache-Control": "no-store"}, head=head)
        return True
    if not path.startswith(PREFIX):
        return False
    root = web_dir()
    if not os.path.isfile(os.path.join(root, "index.html")):
        _send(handler, 503, b"the web app is not in this image (VINC_WEB_DIR has no index.html)",
              {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}, head=head)
        return True
    file, _fallback = resolve(path, root)
    if file is None:
        _send(handler, 404, b"not found", {"Content-Type": "text/plain; charset=utf-8",
                                           "Cache-Control": "no-store"}, head=head)
        return True
    with open(file, "rb") as fh:
        body = fh.read()
    _send(handler, 200, body, _headers(file, root), head=head)
    return True
