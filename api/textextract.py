# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import os

TEXT_EXTS = (".md", ".markdown", ".txt", ".text", ".rst")
PDF_EXTS = (".pdf",)

_PDF_MAGIC = b"%PDF-"
_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def ext_of(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower()


def sniff(filename: str, data: bytes = b"") -> str:
    if data[:5] == _PDF_MAGIC:
        return "pdf"
    ext = ext_of(filename)
    if ext in PDF_EXTS:
        return "pdf"
    if ext in TEXT_EXTS:
        return "text"
    return ""


def decode_text(data: bytes) -> str:
    if data[:3] == _UTF8_BOM:
        return data[3:].decode("utf-8", errors="replace")
    if data[:2] in _UTF16_BOMS:
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


MAX_PDF_PAGES = 2000
MAX_PDF_CHARS = 8 * 1024 * 1024

MAX_OUTLINE_ENTRIES = 10_000
MAX_OUTLINE_TITLE = 300
_OUTLINE_TOP_LEVEL = 2
_MAX_HEADING_LEVEL = 6


class _BrokenOutline(ValueError):
    pass


def _resolve(raw):
    from pypdf.generic import NullObject
    obj = raw.get_object() if raw is not None else None
    return None if obj is None or isinstance(obj, NullObject) else obj


def _outline_page_ref(reader, node, named: dict):
    from pypdf.generic import ArrayObject, DictionaryObject
    dest = node.get("/Dest")
    if dest is None:
        action = _resolve(node.get("/A"))
        if action is None:
            return None
        if not isinstance(action, DictionaryObject):
            raise _BrokenOutline("action is not a dictionary")
        if _resolve(action.get("/S")) != "/GoTo":
            return None
        dest = action.get("/D")
    dest = _resolve(dest)
    if isinstance(dest, DictionaryObject):
        dest = _resolve(dest.get("/D"))
    if isinstance(dest, str):
        if "map" not in named:
            named["map"] = reader.named_destinations
        found = named["map"].get(dest)
        if found is None:
            raise _BrokenOutline("unknown named destination")
        return found.page
    if isinstance(dest, ArrayObject) and len(dest) > 0:
        return dest[0]
    raise _BrokenOutline("unreadable destination")


def _outline_headings(reader, page_ids: dict, truncated: bool) -> dict:
    from pypdf.generic import DictionaryObject, IndirectObject
    outlines = _resolve(reader.root_object.get("/Outlines"))
    if outlines is None:
        return {}
    if not isinstance(outlines, DictionaryObject):
        raise _BrokenOutline("outlines is not a dictionary")
    heads: dict = {}
    named: dict = {}
    seen: set = set()
    stack = [(outlines.get("/First"), 0)]
    while stack:
        raw, depth = stack.pop()
        if raw is None:
            continue
        node = _resolve(raw)
        if not isinstance(node, DictionaryObject) or id(node) in seen:
            raise _BrokenOutline("cycle or non-dictionary entry")
        seen.add(id(node))
        if len(seen) > MAX_OUTLINE_ENTRIES:
            raise _BrokenOutline("too many outline entries")
        stack.append((node.get("/Next"), depth))
        stack.append((node.get("/First"), depth + 1))
        title = _resolve(node.get("/Title"))
        if not isinstance(title, str) or len(title) > MAX_OUTLINE_TITLE:
            raise _BrokenOutline("missing or oversized title")
        title = " ".join(title.split())
        if not title:
            raise _BrokenOutline("empty title")
        ref = _outline_page_ref(reader, node, named)
        if ref is None:
            continue
        if not isinstance(ref, IndirectObject):
            ref = getattr(ref, "indirect_reference", None)
        idx = page_ids.get(ref.idnum) if isinstance(ref, IndirectObject) else None
        if idx is None:
            if truncated:
                continue
            raise _BrokenOutline("destination is not a page of this document")
        level = min(_OUTLINE_TOP_LEVEL + depth, _MAX_HEADING_LEVEL)
        heads.setdefault(idx, []).append("#" * level + " " + title)
    return heads


def _extract_pdf(data: bytes) -> dict:
    try:
        from pypdf import PdfReader
    except Exception:
        return _fail("pdf", "pdf_support_missing",
                     "이 빌드에는 PDF 추출기가 포함돼 있지 않습니다.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise ValueError("empty password rejected")
            except Exception:
                return _fail("pdf", "pdf_encrypted",
                             "암호가 걸린 PDF 는 가져올 수 없습니다.")
        pages = []
        page_ids: dict = {}
        total = 0
        truncated = False
        for i, page in enumerate(reader.pages):
            if i >= MAX_PDF_PAGES or total > MAX_PDF_CHARS:
                truncated = True
                break
            t = page.extract_text() or ""
            pages.append(t)
            total += len(t)
            ref = getattr(page, "indirect_reference", None)
            if ref is not None:
                page_ids.setdefault(ref.idnum, i)
    except Exception as exc:
        return _fail("pdf", "pdf_unreadable", f"{type(exc).__name__}: {exc}")
    if truncated:
        pages.append(f"\n\n[truncated: PDF exceeded {MAX_PDF_PAGES} pages / "
                     f"{MAX_PDF_CHARS} chars]")
    text = "\n\n".join(pages).strip()
    if not text:
        return _fail("pdf", "pdf_no_text",
                     "이 PDF 에서 텍스트를 찾지 못했습니다(스캔 이미지일 수 있습니다).")
    try:
        heads = _outline_headings(reader, page_ids, truncated)
    except Exception:
        heads = {}
    if total + sum(len(line) + 2 for lines in heads.values() for line in lines) > MAX_PDF_CHARS:
        heads = {}
    if heads:
        for i, lines in heads.items():
            body = pages[i]
            pages[i] = "\n\n".join(lines + ([body] if body.strip() else []))
        text = "\n\n".join(pages).strip()
    return {"kind": "text.extract", "executed": True, "format": "pdf", "text": text}


def _fail(fmt: str, code: str, note: str) -> dict:
    return {"kind": "text.extract", "executed": False, "format": fmt,
            "error": code, "note": note}


def extract_text(filename: str, data: bytes) -> dict:
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("data must be bytes")
    data = bytes(data)
    fmt = sniff(filename, data)
    if fmt == "text":
        return {"kind": "text.extract", "executed": True, "format": "text",
                "text": decode_text(data)}
    if fmt == "pdf":
        return _extract_pdf(data)
    return _fail("", "unsupported_format",
                 f"가져올 수 없는 형식입니다: {ext_of(filename) or filename!r}")


def read_file(path: str) -> dict:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return _fail("", "unreadable_file", f"{type(exc).__name__}: {exc}")
    return extract_text(os.path.basename(path), data)
