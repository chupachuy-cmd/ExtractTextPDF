"""Pruebas de segmentación de capítulos cuando el PDF no trae TOC ni DOI.

La obra 301 (Física de reactores nucleares) es el caso real: no tiene
marcadores, ni índice embebido, ni DOIs por capítulo. Antes se generaban cero
secciones; ahora debe detectar los capítulos por encabezados tipográficos.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import pymupdf

from extractor import _apply_pdf_title, get_entries_from_headings

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "301.-PDF-Fisica-de-reactores-nucleares.pdf"


class TestChapterHeadings(unittest.TestCase):
    @unittest.skipUnless(SOURCE.is_file(), "Se necesita la muestra 301")
    def test_301_chapters_from_headings(self):
        doc = pymupdf.open(SOURCE)
        try:
            entries = get_entries_from_headings(doc)
        finally:
            doc.close()

        self.assertEqual(len(entries), 15)
        titles = [entry["title"] for entry in entries]
        self.assertEqual(titles[0], "Resumen")
        self.assertIn(
            "Capítulo 1. Conceptos básicos de física de reactores", titles
        )
        self.assertIn("Capítulo 9. Ecuación de difusión en una celda unitaria cilíndrica", titles)
        self.assertEqual(titles[-1], "Sobre los autores")

        chapter1 = next(e for e in entries if e["title"].startswith("Capítulo 1."))
        self.assertEqual(chapter1["start"], 14)  # página 15, índice 0
        self.assertEqual(chapter1["end"], 29)  # página 30, índice 29
        self.assertTrue(all(e["start"] <= e["end"] for e in entries))


class TestPdfTitle(unittest.TestCase):
    def _doc_with_title(self, text):
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=600)
        page.insert_text((50, 80), text, fontsize=18, fontname="helv")
        return doc

    def test_uses_pdf_title_without_adding_number(self):
        doc = self._doc_with_title("Título sin número")
        try:
            chapter = {
                "title": "1. Título sin número",
                "doi": "10.52501/cc.999.01",
                "start": 0,
            }
            _apply_pdf_title(doc, chapter)
        finally:
            doc.close()
        self.assertEqual(chapter["title"], "Título sin número")

    def test_keeps_number_when_pdf_has_it(self):
        doc = self._doc_with_title("2. Título con número")
        try:
            chapter = {
                "title": "Título con número",
                "doi": "10.52501/cc.999.02",
                "start": 0,
            }
            _apply_pdf_title(doc, chapter)
        finally:
            doc.close()
        self.assertEqual(chapter["title"], "2. Título con número")


if __name__ == "__main__":
    unittest.main()
