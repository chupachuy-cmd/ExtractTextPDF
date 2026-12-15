"""Pruebas de las etiquetas fijas de interfaz (portada, índice, inicio)."""

from __future__ import annotations

import unittest
from pathlib import Path

from epub_builder import BookInfo, DocInfo, build_opf, build_toc_xhtml
from extractor import build_toc_html
from ui_labels import language_key, ui_label


class TestUiLabels(unittest.TestCase):
    def test_spanish_default(self):
        self.assertEqual(ui_label("es", "cover"), "Portada")
        self.assertEqual(ui_label("es", "toc"), "Índice")
        self.assertEqual(ui_label("es", "start"), "Inicio")

    def test_english(self):
        self.assertEqual(ui_label("en", "cover"), "Cover")
        self.assertEqual(ui_label("en", "toc"), "Contents")
        self.assertEqual(ui_label("en", "start"), "Start")
        self.assertEqual(ui_label("en", "page", 12), "Page 12")

    def test_variant_and_fallback(self):
        self.assertEqual(language_key("en-GB"), "en")
        self.assertEqual(ui_label("en-GB", "toc"), "Contents")
        self.assertEqual(ui_label("xx", "cover"), "Portada")

    def test_cover_alt(self):
        self.assertEqual(ui_label("fr", "cover_alt", "Livre"), "Couverture de Livre")


class TestTocLabels(unittest.TestCase):
    def _book(self, language: str) -> BookInfo:
        return BookInfo(
            source_dir=Path("."),
            title="Título",
            language=language,
            cover=Path("cover.jpg"),
            documents=[DocInfo(href="body.xhtml", kind="body", title="Capítulo 1")],
        )

    def test_epub_toc_english(self):
        toc = build_toc_xhtml(self._book("en"))
        self.assertIn("Contents", toc)
        self.assertIn("Cover", toc)
        self.assertIn("Start", toc)

    def test_epub_toc_spanish_unchanged(self):
        toc = build_toc_xhtml(self._book("es"))
        self.assertIn("Índice", toc)
        self.assertIn("Portada", toc)
        self.assertIn("Inicio", toc)

    def test_opf_guide_english(self):
        opf = build_opf(self._book("en"))
        self.assertIn("Cover", opf)
        self.assertIn("Contents", opf)
        self.assertIn("Start", opf)

    def test_source_toc_english(self):
        html = build_toc_html(
            [{"name": "Book", "results": [{"filename": "c1.html", "title": "Chapter 1", "start": 1}]}],
            language="en",
        )
        self.assertIn("<title>Contents</title>", html)
        self.assertIn("<h1>Contents</h1>", html)
        self.assertIn('aria-label="Chapter contents"', html)


if __name__ == "__main__":
    unittest.main()
