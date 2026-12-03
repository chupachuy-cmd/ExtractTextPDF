"""Pruebas de la Fase 1: detección de portadillas de sección.

La fuente de verdad es la página física: una página casi vacía con etiqueta
pequeña centrada ("Segunda Sección", "Sección I", "Parte I", "Eje 1:") y un
título mayor. El TOC no se usa porque en cc432/cc429 no lista las secciones y
en 383 apunta a la introducción.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import pymupdf

from extractor import (
    _back_matter_start,
    build_sections,
    build_toc_html,
    detect_section_dividers,
    get_entries,
    process_pdf,
)
from normalizer import section_html
from rules import parse_section_label

ROOT = Path(__file__).resolve().parents[1]
PDFS = ROOT / "ccpdfs"


def _dividers(filename):
    path = PDFS / filename
    doc = pymupdf.open(path)
    try:
        return detect_section_dividers(doc)
    finally:
        doc.close()


class TestParseSectionLabel(unittest.TestCase):
    def test_ordinal(self):
        parsed = parse_section_label("Segunda Sección")
        self.assertEqual(parsed["label"], "Segunda Sección")
        self.assertEqual(parsed["rest"], "")
        self.assertEqual(parsed["kind"], "seccion")
        self.assertEqual(parsed["number"], "2")

    def test_roman(self):
        parsed = parse_section_label("Sección IV")
        self.assertEqual(parsed["label"], "Sección IV")
        self.assertEqual(parsed["kind"], "seccion")
        self.assertEqual(parsed["number"], "4")

    def test_arabic(self):
        parsed = parse_section_label("Sección 1")
        self.assertEqual(parsed["number"], "1")

    def test_part_with_title_on_same_line(self):
        parsed = parse_section_label("Parte I PERSPECTIVA GENERAL")
        self.assertEqual(parsed["label"], "Parte I")
        self.assertEqual(parsed["rest"], "PERSPECTIVA GENERAL")
        self.assertEqual(parsed["kind"], "parte")
        self.assertEqual(parsed["number"], "1")

    def test_eje_with_colon(self):
        parsed = parse_section_label("EJE 1: PEDAGOGÍA CRÍTICA")
        self.assertEqual(parsed["label"], "EJE 1")
        self.assertEqual(parsed["rest"], "PEDAGOGÍA CRÍTICA")
        self.assertEqual(parsed["kind"], "eje")
        self.assertEqual(parsed["number"], "1")

    def test_eje_with_period(self):
        parsed = parse_section_label("Eje 1. Políticas, currículo y prácticas")
        self.assertEqual(parsed["label"], "Eje 1")
        self.assertEqual(parsed["rest"], "Políticas, currículo y prácticas")

    def test_chapter_is_not_a_section(self):
        self.assertIsNone(parse_section_label("Capítulo 1. Conceptos básicos"))


class TestSectionRanges(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_cc461_sections_and_assignment(self):
        doc = pymupdf.open(PDFS / "cc461.pdf")
        try:
            entries = get_entries(doc)
            dividers = detect_section_dividers(doc)
            sections = build_sections(
                dividers, entries, doc,
                _back_matter_start(doc, dividers[0]["page"]),
            )
        finally:
            doc.close()

        self.assertEqual(
            [s["section_id"] for s in sections],
            ["seccion-1", "seccion-2", "seccion-3", "seccion-4", "seccion-5"],
        )
        self.assertEqual(
            [s["start"] + 1 for s in sections],
            [23, 55, 101, 131, 215],
        )
        by_start = {e["start"]: e for e in entries}
        self.assertNotIn(22, by_start)  # entrada del TOC sustituida por la portadilla
        self.assertEqual(by_start[24]["section_id"], "seccion-1")
        self.assertEqual(by_start[56]["section_id"], "seccion-2")
        self.assertEqual(by_start[216]["section_id"], "seccion-5")

    @unittest.skipUnless((PDFS / "cc432.pdf").is_file(), "Se necesita cc432")
    def test_cc432_clips_chapter_before_divider(self):
        doc = pymupdf.open(PDFS / "cc432.pdf")
        try:
            entries = get_entries(doc)
            dividers = detect_section_dividers(doc)
            sections = build_sections(
                dividers, entries, doc,
                _back_matter_start(doc, dividers[0]["page"]),
            )
        finally:
            doc.close()

        chapter8 = next(e for e in entries if e["title"].startswith("8."))
        # La portadilla está en la página 169: el capítulo 8 termina en la 168.
        self.assertEqual(chapter8["end"] + 1, 168)
        self.assertEqual(sections[1]["start"] + 1, 169)
        self.assertEqual(chapter8["section_id"], "seccion-1")


class TestSectionHtml(unittest.TestCase):
    def test_heading_and_semantics(self):
        html = section_html({
            "section_id": "seccion-1",
            "label": "Primera Sección",
            "title": "ORÍGENES Y LEGADO",
            "display_title": "Primera Sección. ORÍGENES Y LEGADO",
        })
        self.assertIn(
            '<h1 id="seccion-1"><small>Primera Sección</small>'
            '<br />ORÍGENES Y LEGADO</h1>',
            html,
        )
        self.assertIn('data-epub-type="part"', html)
        self.assertIn('role="doc-part"', html)


class TestSectionPipeline(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_default_pipeline_keeps_sections(self):
        data = (PDFS / "cc461.pdf").read_bytes()
        results, _images = process_pdf(data, name="cc461.pdf")
        filenames = {r["filename"] for r in results}

        for number in range(1, 6):
            self.assertIn("cc.461.seccion-%d.html" % number, filenames)

        toc = build_toc_html([{"name": "cc461.pdf", "results": results}])
        self.assertIn(
            '<a href="cc.461.seccion-1.html">Primera Sección. ORÍGENES Y LEGADO</a>',
            toc,
        )
        self.assertIn('<a href="cc.461.01.html">1. Fundadores', toc)


class TestSectionDetector(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc432.pdf").is_file(), "Se necesita cc432")
    def test_cc432(self):
        dividers = _dividers("cc432.pdf")
        self.assertEqual(len(dividers), 2)
        self.assertEqual([d["page_number"] for d in dividers], [21, 169])
        self.assertEqual([d["label"] for d in dividers], ["Primera Sección", "Segunda Sección"])
        self.assertEqual(
            [d["title"] for d in dividers],
            ["HUERTOS TERAPÉUTICOS", "HUERTOS EDUCATIVOS"],
        )
        self.assertEqual(dividers[1]["number"], "2")

    @unittest.skipUnless((PDFS / "cc392.pdf").is_file(), "Se necesita cc392")
    def test_cc392(self):
        dividers = _dividers("cc392.pdf")
        self.assertEqual(len(dividers), 2)
        self.assertEqual([d["page_number"] for d in dividers], [13, 101])
        self.assertEqual([d["label"] for d in dividers], ["Sección 1", "Sección 2"])
        self.assertEqual(
            [d["title"] for d in dividers],
            ["INVESTIGACIÓN SOCIAL", "INVESTIGACIÓN EXPERIMENTAL"],
        )

    @unittest.skipUnless(
        (PDFS / "383_PDF_Innovacion-escolar-1.pdf").is_file(), "Se necesita 383"
    )
    def test_383_uses_body_pages_not_toc_pages(self):
        dividers = _dividers("383_PDF_Innovacion-escolar-1.pdf")
        self.assertEqual(len(dividers), 4)
        self.assertEqual([d["page_number"] for d in dividers], [27, 91, 139, 203])
        # El TOC apunta a 24-26 (introducción); no deben aparecer.
        self.assertNotIn(24, [d["page_number"] for d in dividers])

    @unittest.skipUnless(
        (PDFS / "299-PDF-Topicos-selectos.pdf").is_file(), "Se necesita 299"
    )
    def test_299(self):
        dividers = _dividers("299-PDF-Topicos-selectos.pdf")
        self.assertEqual(len(dividers), 3)
        self.assertEqual([d["page_number"] for d in dividers], [17, 183, 297])
        self.assertEqual(
            [d["label"] for d in dividers],
            ["Sección I", "Sección II", "Sección III"],
        )

    @unittest.skipUnless(
        (PDFS / "cc324.pdf").is_file(), "Se necesita cc324"
    )
    def test_parte_variant(self):
        dividers = _dividers("cc324.pdf")
        self.assertEqual(len(dividers), 3)
        self.assertEqual([d["kind"] for d in dividers], ["parte", "parte", "parte"])

    @unittest.skipUnless(
        (PDFS / "340-PDF_3_Dialogos-multidisciplinarios.pdf").is_file(),
        "Se necesita 340",
    )
    def test_eje_same_line_variant(self):
        dividers = _dividers("340-PDF_3_Dialogos-multidisciplinarios.pdf")
        self.assertEqual(len(dividers), 4)
        self.assertEqual([d["number"] for d in dividers], ["1", "2", "3", "4"])
        self.assertTrue(dividers[0]["title"].startswith("PEDAGOGÍA CRÍTICA"))

    @unittest.skipUnless((PDFS / "cc448.pdf").is_file(), "Se necesita cc448")
    def test_book_without_sections(self):
        self.assertEqual(_dividers("cc448.pdf"), [])


if __name__ == "__main__":
    unittest.main()
