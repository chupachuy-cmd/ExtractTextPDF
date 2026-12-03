"""Pruebas del conversor HTML -> EPUB."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from lxml import etree

from epub_builder import analyze_folder, build_book, convert_html_to_xhtml
from epub_validate import find_epubcheck_jar, run_epubcheck, validate_epub_file, validate_folder

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "cc448"
XHTML_NS = "http://www.w3.org/1999/xhtml"


@unittest.skipUnless(SOURCE.is_dir(), "Se necesita la muestra cc448")
class TestEpubBuilder(unittest.TestCase):
    def test_metadata(self):
        book = analyze_folder(SOURCE)
        self.assertEqual(book.title, "Café de Nayarit")
        self.assertEqual(book.subtitle, "sostenibilidad, biodiversidad y patrimonio socioeconómico")
        self.assertEqual(len(book.creators), 3)
        self.assertEqual(book.role, "coordinadores")
        self.assertEqual(book.doi, "10.52501/cc.448")
        self.assertEqual(book.isbn, "978-968-9774-03-7")
        self.assertEqual(book.rights, "CC BY-NC-ND 4.0")
        self.assertEqual(book.collection, "Ciencia e Investigación")
        self.assertIsNotNone(book.cover)
        self.assertTrue(book.cover.is_file())
        self.assertEqual(len(book.images), 11)
        self.assertEqual(sum(1 for d in book.documents if d.kind == "body"), 10)

    def test_html_to_xhtml(self):
        book = analyze_folder(SOURCE)
        chapter = next(d for d in book.documents if d.href == "cc.448.01.xhtml")
        html, issues = convert_html_to_xhtml(
            chapter.source.read_text(encoding="utf-8"),
            css_href="css/styles.css",
            lang=book.language,
        )
        root = etree.fromstring(html.encode("utf-8"))
        self.assertEqual(root.tag, "{%s}html" % XHTML_NS)
        # No deben quedar enlaces internos .html.
        for href in root.xpath("//@href"):
            if href.startswith(("http://", "https://", "mailto:", "#")):
                continue
            self.assertFalse(href.lower().endswith(".html"), href)
        # El id duplicado del generador se corrige.
        ids = root.xpath("//@id")
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([i for i in issues if i.level == "error"], [])

    def test_build_epub(self):
        book = analyze_folder(SOURCE)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            folder, epub, issues = build_book(
                book,
                tmp / "cc448_epub",
                tmp / "cc448.epub",
                overwrite=True,
            )
            self.assertTrue((folder / "mimetype").is_file())
            self.assertTrue((folder / "META-INF" / "container.xml").is_file())
            self.assertTrue((folder / "OEBPS" / "content.opf").is_file())
            self.assertTrue((folder / "OEBPS" / "cover.xhtml").is_file())
            self.assertTrue((folder / "OEBPS" / "image" / "cover.jpg").is_file())
            self.assertTrue((folder / "OEBPS" / "toc.xhtml").is_file())

            mimetype = (folder / "mimetype").read_bytes()
            self.assertEqual(mimetype, b"application/epub+zip")

            with zipfile.ZipFile(epub) as zf:
                first = zf.infolist()[0]
                self.assertEqual(first.filename, "mimetype")
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.read("mimetype"), b"application/epub+zip")

            errors = [i for i in validate_folder(folder) if i.level == "error"]
            self.assertEqual(errors, [])
            errors = [i for i in validate_epub_file(epub) if i.level == "error"]
            self.assertEqual(errors, [])

            opf = etree.parse(str(folder / "OEBPS" / "content.opf"))
            spine = opf.xpath(
                "//opf:spine/opf:itemref",
                namespaces={"opf": "http://www.idpf.org/2007/opf"},
            )
            self.assertEqual(spine[0].get("idref"), "cover")

    def test_epubcheck(self):
        jar = find_epubcheck_jar()
        if jar is None:
            self.skipTest("EPUBCheck no disponible")
        book = analyze_folder(SOURCE)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            folder, _epub, _issues = build_book(
                book,
                tmp / "cc448_epub",
                None,
                overwrite=True,
            )
            result = run_epubcheck(folder, jar)
            self.assertTrue(result.available)
            self.assertTrue(result.ok, result.output)


if __name__ == "__main__":
    unittest.main()
