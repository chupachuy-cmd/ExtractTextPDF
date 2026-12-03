"""Pruebas del texto ALT y de las descripciones ARIA de imágenes."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import pymupdf

from normalizer import (
    _build_alt_text,
    _build_aria_description,
    _clean_alt_text,
    _detect_figures,
    _find_alt_context,
    _merge_blocks,
    _page_get_text,
    _render_figure,
    chapter_html,
    detect_image_page,
)

ROOT = Path(__file__).resolve().parents[1]
PDFS = ROOT / "ccpdfs"


class TestAltTextHelpers(unittest.TestCase):
    def test_clean_removes_label_page_and_source(self):
        text = "12 Figura 4.2. Interacción genotipo por dosis de N. Fuente: elaboración propia."
        self.assertEqual(
            _clean_alt_text(text),
            "Interacción genotipo por dosis de N",
        )

    def test_always_policy_keeps_alt_distinct_from_caption(self):
        caption = "Guadalajara, octubre, 1998"
        alt, source = _build_alt_text(
            caption, "", "", "lamina", 151,
            policy="always", has_figcaption=True, language="es",
        )
        self.assertEqual(source, "caption")
        self.assertTrue(alt)
        self.assertNotEqual(alt, caption)

    def test_accessible_policy_empties_alt_with_figcaption(self):
        alt, source = _build_alt_text(
            "Participantes en el VIII Foro Universitario de Sustentabilidad",
            "", "", "lamina", 20,
            policy="accessible", has_figcaption=True, language="es",
        )
        self.assertEqual((alt, source), ("", "caption"))

    def test_credit_only_uses_heading_fallback(self):
        alt, source = _build_alt_text(
            "Archivo GSS.", "", "Prólogo", "lamina", 22,
            policy="always", has_figcaption=False, language="es",
        )
        self.assertEqual(source, "fallback")
        self.assertIn("Prólogo", alt)

    def test_aria_description_and_details(self):
        context = (
            "La gráfica 4.2 compara la fibra insoluble, soluble y total. "
            "El eje horizontal muestra la dosis de nitrógeno y el vertical la concentración."
        )
        desc, details = _build_aria_description(
            "Gráfica 4.2. Interacción genotipo", context, "Interacción genotipo"
        )
        self.assertIn("fibra insoluble", desc)
        self.assertIsNotNone(details)
        self.assertIn("eje horizontal", details)

    def test_context_search_by_figure_number(self):
        page_texts = [
            "Texto de relleno suficientemente largo para no ser descartado.",
            "Como se observa en la figura 4.2, la concentración aumenta con la dosis de nitrógeno.",
        ]
        found = _find_alt_context(
            page_texts, 1, "4.2", "Gráfica 4.2. Interacción", "es"
        )
        self.assertIn("figura 4.2", found)
        self.assertIn("concentración", found)


class TestAltTextRealSamples(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_cc461_plate_uses_heading_fallback(self):
        doc = pymupdf.open(PDFS / "cc461.pdf")
        try:
            chapter = {
                "title": "Prólogo",
                "start": 18,
                "end": 21,
                "doi": "10.52501/cc.461.00.02",
                "chapter_id": "prologo",
                "title_footnotes": [],
            }
            html, _images, _headings = chapter_html(
                doc, chapter, image_stem="cc.461.00.02"
            )
        finally:
            doc.close()
        self.assertIn('alt="Lámina del apartado «Prólogo»"', html)
        self.assertNotIn('alt=""', html)

    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_accessible_policy_on_captioned_plate(self):
        doc = pymupdf.open(
            PDFS / "393.-PDF-Los-espectros-diagnosticos-en-salud-mentalF.pdf"
        )
        try:
            chapter = {
                "title": "9. Los intercambios franco-mexicanos en psiquiatría",
                "start": 140,
                "end": 161,
                "doi": "10.52501/cc.393.09",
                "chapter_id": "cap9",
                "title_footnotes": [],
            }
            html, _images, _headings = chapter_html(
                doc, chapter, image_stem="cc.393.09",
                alt_policy="accessible",
            )
        finally:
            doc.close()
        # Las láminas con pie visible quedan con alt=""; las que no tienen
        # caption conservan un alt de respaldo no vacío.
        self.assertIn('alt=""', html)
        self.assertIn("imagen-pagina", html)

    @unittest.skipUnless(
        (PDFS / "299-PDF-Topicos-selectos.pdf").is_file(), "Se necesita 299"
    )
    def test_figure_renders_aria_description_and_details(self):
        doc = pymupdf.open(PDFS / "299-PDF-Topicos-selectos.pdf")
        try:
            page = doc[79]
            blocks = [
                b for b in _page_get_text(page, "dict").get("blocks", [])
                if b.get("type", 0) == 0
            ]
            blocks = _merge_blocks(blocks)
            figures = _detect_figures(page, blocks)
            figure = next(
                f for f in figures
                if "4.1" in re.sub(r"<[^>]+>", "", _render_caption(f))
            )
            context = {
                "page_texts": [
                    "Como se observa en la figura 4.1, la interacción genotipo por "
                    "dosis de nitrógeno modifica la concentración de β-glucanos. "
                    "El eje horizontal muestra la dosis de N.",
                ],
                "first_page": 79,
                "heading": "Resultados y discusión",
            }
            html = _render_figure(
                page, figure, "test", [], [0],
                context=context, language="es", alt_policy="always",
            )
        finally:
            doc.close()

        self.assertIn('aria-describedby="test-fig-1-desc"', html)
        self.assertIn('aria-details="test-fig-1-detalle"', html)
        self.assertIn('class="sr-only" id="test-fig-1-desc"', html)
        self.assertIn(
            '<div class="descripcion-larga" id="test-fig-1-detalle">', html
        )
        self.assertNotIn("<details", html)


def _render_caption(figure):
    from normalizer import _render_block_inner
    return _render_block_inner(figure["caption"], {})


if __name__ == "__main__":
    unittest.main()
