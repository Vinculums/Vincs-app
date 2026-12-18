# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import textextract as tx  # noqa: E402

try:
    import pypdf                         # noqa: F401
    _HAS_PYPDF = True
except Exception:
    _HAS_PYPDF = False


class SniffTests(unittest.TestCase):
    def test_extension_routing(self):
        for name in ("a.md", "a.markdown", "a.txt", "a.text", "a.rst", "A.MD"):
            self.assertEqual(tx.sniff(name, b"hello"), "text", name)
        self.assertEqual(tx.sniff("a.pdf", b""), "pdf")
        self.assertEqual(tx.sniff("a.docx", b"PK\x03\x04"), "")
        self.assertEqual(tx.sniff("noext", b"plain"), "")

    def test_magic_beats_extension(self):
        self.assertEqual(tx.sniff("report.txt", b"%PDF-1.7\n%..."), "pdf")


class DecodeLadderTests(unittest.TestCase):
    def test_plain_utf8(self):
        self.assertEqual(tx.decode_text("한글 본문\n".encode("utf-8")), "한글 본문\n")

    def test_utf8_bom_stripped(self):
        self.assertEqual(tx.decode_text("﻿제목".encode("utf-8")), "제목")

    def test_utf16_bom(self):
        self.assertEqual(tx.decode_text("한글".encode("utf-16")), "한글")

    def test_cp949_fallback(self):
        self.assertEqual(tx.decode_text("메모 한 줄".encode("cp949")), "메모 한 줄")

    def test_undecodable_is_visible_not_plausible(self):
        out = tx.decode_text(b"ok \xff\xfe\xfd tail")
        self.assertIn("�", out)
        self.assertTrue(out.startswith("ok "))

    def test_crlf_and_bytes_preserved(self):
        self.assertEqual(tx.decode_text(b"a\r\nb\r\n"), "a\r\nb\r\n")

    def test_empty(self):
        self.assertEqual(tx.decode_text(b""), "")


class ExtractTests(unittest.TestCase):
    def test_text_roundtrip(self):
        res = tx.extract_text("note.md", "# 제목\n\n본문.\n".encode("utf-8"))
        self.assertTrue(res["executed"])
        self.assertEqual(res["format"], "text")
        self.assertEqual(res["text"], "# 제목\n\n본문.\n")

    def test_unsupported_format_degrades(self):
        res = tx.extract_text("sheet.xlsx", b"PK\x03\x04rest")
        self.assertFalse(res["executed"])
        self.assertEqual(res["error"], "unsupported_format")
        self.assertTrue(res["note"])

    def test_rejects_str_input(self):
        with self.assertRaises(TypeError):
            tx.extract_text("a.md", "이미 문자열")   # type: ignore[arg-type]

    def test_pdf_degrades_or_extracts(self):
        res = tx.extract_text("broken.pdf", b"%PDF-1.4\nnot really a pdf")
        self.assertFalse(res["executed"])
        self.assertEqual(res["format"], "pdf")
        self.assertIn(res["error"], ("pdf_support_missing", "pdf_unreadable"))
        if not _HAS_PYPDF:
            self.assertEqual(res["error"], "pdf_support_missing")

    @unittest.skipUnless(_HAS_PYPDF, "pypdf 미설치 — PDF 추출 경로 skip")
    def test_pdf_text_extraction(self):
        from pypdf import PdfWriter
        buf = _one_page_pdf("Vinc 문서 정본")
        res = tx.extract_text("doc.pdf", buf)
        self.assertTrue(PdfWriter is not None)
        self.assertTrue(res["executed"], res)
        self.assertIn("Vinc", res["text"])

    @unittest.skipUnless(_HAS_PYPDF, "pypdf 미설치 — PDF 추출 경로 skip")
    def test_pdf_without_text_is_a_failure_not_an_empty_doc(self):
        from pypdf import PdfWriter
        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        import io as _io
        b = _io.BytesIO()
        w.write(b)
        res = tx.extract_text("scan.pdf", b.getvalue())
        self.assertFalse(res["executed"])
        self.assertEqual(res["error"], "pdf_no_text")


_PAGES = [
    "The graph store keeps every node in one table.",
    "Chunk boundaries follow paragraphs so a page stays whole.",
    "Owner scope hides every row that belongs to someone else.",
]
_OUTLINE = [
    ("Graph Store", 0, None),
    ("Chunk Boundaries", 1, None),
    ("Page Joins", 1, 1),
    ("Blank Lines", 2, 2),
    ("Owner Scope", 2, None),
]


@unittest.skipUnless(_HAS_PYPDF, "pypdf 미설치: PDF 목차 경로 skip")
class PdfOutlineTests(unittest.TestCase):

    def test_no_outline_output_is_the_plain_page_join(self):
        data = _pdf(_PAGES)
        res = tx.extract_text("plain.pdf", data)
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["text"], "\n\n".join(_page_texts(data)).strip())
        self.assertNotIn("#", res["text"])

    def test_outline_titles_become_headings_in_front_of_their_pages(self):
        data = _outlined(_pdf(_PAGES), _OUTLINE)
        p = _page_texts(data)
        res = tx.extract_text("outlined.pdf", data)
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["text"], "\n\n".join([
            "## Graph Store", p[0],
            "## Chunk Boundaries", "### Page Joins", p[1],
            "#### Blank Lines", "## Owner Scope", p[2],
        ]))

    def test_headings_count_toward_the_character_cap(self):
        data = _outlined(_pdf(_PAGES), _OUTLINE)
        plain = "\n\n".join(_page_texts(data)).strip()
        old = tx.MAX_PDF_CHARS
        tx.MAX_PDF_CHARS = len(plain) + 10
        try:
            res = tx.extract_text("outlined.pdf", data)
        finally:
            tx.MAX_PDF_CHARS = old
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["text"], plain)

    def test_heading_level_stops_at_six(self):
        chain = [(f"Level {k}", 0, k - 1 if k else None) for k in range(7)]
        res = tx.extract_text("deep.pdf", _outlined(_pdf(_PAGES[:1]), chain))
        lines = res["text"].split("\n\n")
        self.assertEqual(lines[0], "## Level 0")
        self.assertEqual(lines[4], "###### Level 4")
        self.assertEqual(lines[6], "###### Level 6")

    def test_dest_array_named_destination_and_group_entries(self):
        from pypdf.generic import (ArrayObject, DictionaryObject, NameObject,
                                   TextStringObject)

        def mutate(w, refs):
            w.add_named_destination("owner-scope", 2)
            first = refs[0].get_object()
            del first["/A"]
            first[NameObject("/Dest")] = ArrayObject(
                [w.pages[0].indirect_reference, NameObject("/Fit")])
            del refs[1].get_object()["/A"]
            refs[4].get_object()[NameObject("/A")] = DictionaryObject({
                NameObject("/S"): NameObject("/GoTo"),
                NameObject("/D"): TextStringObject("owner-scope")})

        data = _outlined(_pdf(_PAGES), _OUTLINE, mutate)
        p = _page_texts(data)
        res = tx.extract_text("forms.pdf", data)
        self.assertEqual(res["text"], "\n\n".join([
            "## Graph Store", p[0], "### Page Joins", p[1],
            "#### Blank Lines", "## Owner Scope", p[2],
        ]))

    def test_broken_outline_falls_back_to_the_plain_page_join(self):
        from pypdf.generic import ArrayObject, NameObject, TextStringObject

        def cycle(w, refs):
            refs[4].get_object()[NameObject("/Next")] = refs[0]

        def no_title(w, refs):
            del refs[2].get_object()["/Title"]

        def not_a_page(w, refs):
            item = refs[3].get_object()
            del item["/A"]
            item[NameObject("/Dest")] = ArrayObject([refs[0], NameObject("/Fit")])

        def unknown_name(w, refs):
            item = refs[3].get_object()
            del item["/A"]
            item[NameObject("/Dest")] = TextStringObject("nowhere")

        def oversized_title(w, refs):
            refs[1].get_object()[NameObject("/Title")] = TextStringObject(
                "x" * (tx.MAX_OUTLINE_TITLE + 1))

        for mutate in (cycle, no_title, not_a_page, unknown_name, oversized_title):
            with self.subTest(case=mutate.__name__):
                data = _outlined(_pdf(_PAGES), _OUTLINE, mutate)
                res = tx.extract_text("broken.pdf", data)
                self.assertTrue(res["executed"], res)
                self.assertEqual(res["text"], "\n\n".join(_page_texts(data)).strip())

    def test_too_many_entries_falls_back(self):
        data = _outlined(_pdf(_PAGES), _OUTLINE)
        with unittest.mock.patch.object(tx, "MAX_OUTLINE_ENTRIES", len(_OUTLINE) - 1):
            res = tx.extract_text("many.pdf", data)
        self.assertEqual(res["text"], "\n\n".join(_page_texts(data)).strip())

    def test_page_limit_drops_entries_past_the_cut(self):
        data = _outlined(_pdf(_PAGES), _OUTLINE)
        with unittest.mock.patch.object(tx, "MAX_PDF_PAGES", 1):
            res = tx.extract_text("cut.pdf", data)
        self.assertTrue(res["executed"], res)
        self.assertTrue(res["text"].startswith("## Graph Store\n\n" + _page_texts(data)[0]))
        self.assertIn("[truncated: PDF exceeded 1 pages", res["text"])
        self.assertNotIn("Chunk Boundaries", res["text"])

    def test_outline_does_not_hide_a_scan(self):
        res = tx.extract_text("scan.pdf", _outlined(_pdf(["", "", ""]), _OUTLINE))
        self.assertFalse(res["executed"])
        self.assertEqual(res["error"], "pdf_no_text")

    def test_outlined_pdf_yields_concept_candidates(self):
        from api import docstore
        plain = tx.extract_text("plain.pdf", _pdf(_PAGES))["text"]
        self.assertEqual(docstore.extract_concepts(plain), [])
        outlined = tx.extract_text("outlined.pdf", _outlined(_pdf(_PAGES), _OUTLINE))["text"]
        cands = docstore.extract_concepts(outlined)
        self.assertEqual([c["title"] for c in cands],
                         ["Graph Store", "Page Joins", "Owner Scope"])
        self.assertEqual(cands[0]["one_liner"], _PAGES[0])
        self.assertEqual(cands, docstore.extract_concepts(outlined))


class ReadFileTests(unittest.TestCase):
    def test_missing_path_degrades(self):
        res = tx.read_file(str(Path(__file__).parent / "no-such-file.md"))
        self.assertFalse(res["executed"])
        self.assertEqual(res["error"], "unreadable_file")

    def test_reads_this_repo_file(self):
        res = tx.read_file(str(Path(__file__).resolve().parents[2] / "README.md"))
        self.assertTrue(res["executed"])
        self.assertGreater(len(res["text"]), 0)


def _one_page_pdf(text: str) -> bytes:
    return _pdf([text])


def _pdf(texts: list[str]) -> bytes:
    kids = " ".join(f"{4 + 2 * k} 0 R" for k in range(len(texts)))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for k, text in enumerate(texts):
        line = text.encode("ascii", "replace").decode()
        body = f"BT /F1 10 Tf 10 100 Td ({line}) Tj ET".encode("ascii") if text else b""
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] "
                    f"/Resources << /Font << /F1 3 0 R >> >> "
                    f"/Contents {5 + 2 * k} 0 R >>".encode())
        objs.append(b"<< /Length " + str(len(body)).encode() + b" >>\nstream\n"
                    + body + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def _outlined(data: bytes, entries, mutate=None) -> bytes:
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    refs = []
    for title, page, parent in entries:
        refs.append(w.add_outline_item(
            title, page, parent=refs[parent] if parent is not None else None))
    if mutate:
        mutate(w, refs)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def _page_texts(data: bytes) -> list[str]:
    from pypdf import PdfReader
    return [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]


if __name__ == "__main__":
    unittest.main()
