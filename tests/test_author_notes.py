"""Pruebas del nombre accesible de las notas de autor."""

from __future__ import annotations

import unittest
from pathlib import Path

import pymupdf

from epub_builder import convert_html_to_xhtml
from normalizer import (
    _author_line,
    _extract_authors,
    _page_footnotes,
    _render_authors,
    _render_notes,
)

ROOT = Path(__file__).resolve().parents[1]
CC461 = ROOT / "ccpdfs" / "cc461.pdf"
CC370 = ROOT / "ccpdfs" / "cc370.pdf"
CC429 = ROOT / "ccpdfs" / "cc429.pdf"
CC444 = ROOT / "ccpdfs" / "cc444.pdf"
CC391 = ROOT / "ccpdfs" / "cc391.pdf"


class TestAuthorNoteLabels(unittest.TestCase):
    def test_forward_link_includes_author_name(self):
        html = _render_authors(
            [("Carlos Enrique Ahuactzin Martínez", "*")],
            {"*": "nota-1"},
        )
        self.assertIn(
            'aria-label="Ir a la nota del autor: Carlos Enrique Ahuactzin Martínez"',
            html,
        )
        self.assertIn('id="nota-1-back"', html)

    def test_backlink_includes_author_name(self):
        html = _render_notes(
            [("*", [("Doctor en Ciencias.", False)])],
            {"*": "nota-1"},
            {"*"},
            {"nota-1"},
            {"*": "Carlos Enrique Ahuactzin Martínez"},
        )
        self.assertIn(
            'aria-label="Volver a la referencia de la nota del autor: '
            'Carlos Enrique Ahuactzin Martínez"',
            html,
        )


class TestNumericAuthorNoteMarker(unittest.TestCase):
    """Algunos libros marcan la nota del autor con un número (cc461, cap. 1)."""

    def test_superscript_number_is_separated_from_name(self):
        line = {
            "spans": [
                {"text": "Juan Vega Carre", "size": 11.0, "flags": 4,
                 "font": "MyriadPro-Regular-SC700"},
                {"text": "ón", "size": 7.7, "flags": 4,
                 "font": "MyriadPro-Regular-SC700"},
                {"text": "1", "size": 6.41, "flags": 5,
                 "font": "MyriadPro-Regular-SC700"},
            ]
        }
        self.assertEqual(_author_line(line), ("Juan Vega Carreón", "1"))

    def test_number_inside_name_is_kept(self):
        line = {
            "spans": [
                {"text": "Juan Vega Carreón1", "size": 11.0, "flags": 4,
                 "font": "MyriadPro-Regular-SC700"},
            ]
        }
        self.assertEqual(_author_line(line), ("Juan Vega Carreón1", None))

    def test_numeric_marker_renders_as_author_note(self):
        html = _render_authors(
            [("Juan Vega Carreón", "1")],
            {"1": "nota-1"},
        )
        self.assertIn(
            'aria-label="Ir a la nota del autor: Juan Vega Carreón"',
            html,
        )
        self.assertIn('id="nota-1-back"', html)

    @unittest.skipUnless(CC461.is_file(), "Se necesita la muestra cc461")
    def test_cc461_chapter_1_author(self):
        doc = pymupdf.open(CC461)
        try:
            authors = _extract_authors(doc[24])  # página 25, capítulo 1
        finally:
            doc.close()
        self.assertEqual(authors, [("Juan Vega Carreón", "1")])


class TestSmallAsteriskAuthorNotes(unittest.TestCase):
    """cc370, cc429 y cc444 usan asteriscos de 5.25 pt en un span propio."""

    def _notes(self, path: Path, page_index: int):
        doc = pymupdf.open(path)
        try:
            authors = _extract_authors(doc[page_index])
            markers = {marker for _name, marker in authors if marker}
            leading, notes = _page_footnotes(doc[page_index], markers)
        finally:
            doc.close()
        return authors, markers, leading, notes

    @unittest.skipUnless(CC370.is_file(), "Se necesita la muestra cc370")
    def test_cc370_chapter_1_author_notes(self):
        authors, markers, leading, notes = self._notes(CC370, 20)
        self.assertEqual(
            [marker for _name, marker in authors],
            ["**", "***", "****"],
        )
        self.assertEqual(markers, {"**", "***", "****"})
        self.assertEqual(leading, [])
        self.assertEqual(
            [note["marker"] for note in notes],
            ["*", "**", "***", "****"],
        )
        body = " ".join(
            text for note in notes for text, _sc in note["fragments"]
        )
        self.assertIn("Doctora en Políticas Públicas", body)
        self.assertIn("Maestro en Ciencias en Estudios Ambientales", body)

    @unittest.skipUnless(CC370.is_file(), "Se necesita la muestra cc370")
    def test_cc370_chapter_1_links_author_notes(self):
        from extractor import get_entries, open_pdf
        from normalizer import chapter_html

        doc = open_pdf(CC370.read_bytes())
        try:
            chapter = get_entries(doc)[1]
            chapter["chapter_id"] = "cap-1"
            html, _images, _headings = chapter_html(
                doc,
                chapter,
                language="es",
                detect_languages=False,
            )
        finally:
            doc.close()
        self.assertIn(
            'aria-label="Ir a la nota del autor: '
            "María Concepción Martínez Rodríguez\"",
            html,
        )
        self.assertIn("Doctora en Políticas Públicas", html)
        self.assertGreaterEqual(html.count('<li id="nota-'), 4)

    @unittest.skipUnless(CC429.is_file(), "Se necesita la muestra cc429")
    def test_cc429_small_asterisk(self):
        _authors, _markers, leading, notes = self._notes(CC429, 78)
        self.assertEqual(leading, [])
        self.assertEqual([note["marker"] for note in notes], ["*"])

    @unittest.skipUnless(CC444.is_file(), "Se necesita la muestra cc444")
    def test_cc444_small_asterisk(self):
        _authors, _markers, leading, notes = self._notes(CC444, 40)
        self.assertEqual(leading, [])
        self.assertEqual([note["marker"] for note in notes], ["*"])


class TestNumericMarkerWithText(unittest.TestCase):
    @unittest.skipUnless(CC391.is_file(), "Se necesita la muestra cc391")
    def test_cc391_numeric_marker_and_text_in_one_span(self):
        doc = pymupdf.open(CC391)
        try:
            authors = _extract_authors(doc[136])
            leading, notes = _page_footnotes(doc[136], {"1"})
        finally:
            doc.close()
        self.assertEqual(authors, [("Carlos Enrique Silva Ríos", "1")])
        self.assertEqual(leading, [])
        self.assertEqual([note["marker"] for note in notes], ["1"])
        body = " ".join(
            text for note in notes for text, _sc in note["fragments"]
        )
        self.assertIn("Doctor en Psicología Social", body)


class TestLegacyAuthorNoteLabels(unittest.TestCase):
    def _convert(self, html: str) -> str:
        xhtml, _issues = convert_html_to_xhtml(html, tag_languages=False)
        return xhtml

    def test_generic_label_is_completed_with_author_name(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
            '<p class="versalitas">Carlos Enrique Ahuactzin Martínez'
            '<a class="header-notes" href="#nota-1" '
            'aria-label="Ir a la nota del autor"><sup>*</sup></a></p>'
            '<p id="nota-1"><sup><a href="#nota-1-back" '
            'aria-label="Volver a la referencia de la nota del autor">*</a></sup>'
            " Doctor en Ciencias.</p>"
            "</article></main></body></html>"
        )
        xhtml = self._convert(html)
        self.assertIn(
            'aria-label="Ir a la nota del autor: Carlos Enrique Ahuactzin Martínez"',
            xhtml,
        )
        self.assertIn(
            'aria-label="Volver a la referencia de la nota del autor: '
            'Carlos Enrique Ahuactzin Martínez"',
            xhtml,
        )

    def test_specific_label_is_preserved(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
            '<p>Texto<a class="header-notes" href="#nota-2" '
            'aria-label="Ir a la nota 2"><sup>2</sup></a></p>'
            "</article></main></body></html>"
        )
        self.assertIn('aria-label="Ir a la nota 2"', self._convert(html))


if __name__ == "__main__":
    unittest.main()
