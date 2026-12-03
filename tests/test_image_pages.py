"""Pruebas de páginas-lámina: fotos/escaneos a página completa sin pie "Figura N"."""

from __future__ import annotations

import unittest
from pathlib import Path

import pymupdf

from normalizer import chapter_html, detect_image_page, image_page_html

ROOT = Path(__file__).resolve().parents[1]
PDFS = ROOT / "ccpdfs"


def _page(filename, page_number):
    doc = pymupdf.open(PDFS / filename)
    try:
        info = detect_image_page(doc[page_number - 1])
    finally:
        doc.close()
    return info


class TestImagePageDetector(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_cc461_page_22_is_a_plate(self):
        info = _page("cc461.pdf", 22)
        self.assertIsNotNone(info)
        self.assertAlmostEqual(info["coverage"], 0.59, places=1)
        self.assertEqual(info["text"], "")

    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_text_page_is_not_a_plate(self):
        self.assertIsNone(_page("cc461.pdf", 21))

    @unittest.skipUnless(
        (PDFS / "393.-PDF-Los-espectros-diagnosticos-en-salud-mentalF.pdf").is_file(),
        "Se necesita 393",
    )
    def test_caption_plate_is_detected(self):
        info = _page(
            "393.-PDF-Los-espectros-diagnosticos-en-salud-mentalF.pdf", 151
        )
        self.assertIsNotNone(info)
        self.assertIn("Guadalajara", info["text"])

    @unittest.skipUnless(
        (PDFS / "299-PDF-Topicos-selectos.pdf").is_file(), "Se necesita 299"
    )
    def test_figure_with_caption_is_not_a_plate(self):
        # Página 81: "Gráfica 4.2..." ya la maneja el detector de figuras.
        self.assertIsNone(_page("299-PDF-Topicos-selectos.pdf", 81))

    @unittest.skipUnless((PDFS / "cc475.pdf").is_file(), "Se necesita cc475")
    def test_prose_with_image_is_not_a_plate(self):
        # Página 145: párrafo de 4 líneas + fotos; no es una lámina.
        self.assertIsNone(_page("cc475.pdf", 145))

    @unittest.skipUnless(
        (PDFS / "361Interiores-con-forros.pdf").is_file(), "Se necesita 361"
    )
    def test_rotated_caption_is_detected(self):
        info = _page("361Interiores-con-forros.pdf", 20)
        self.assertIsNotNone(info)
        self.assertIn("Participantes", info["text"])


class TestImagePageRendering(unittest.TestCase):
    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_prologue_embeds_the_plate(self):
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
            html, images, _headings = chapter_html(
                doc, chapter, image_stem="cc.461.00.02"
            )
        finally:
            doc.close()

        self.assertIn("imagen-pagina", html)
        self.assertIn("cc.461.00.02-lamina-22.png", html)
        self.assertIn(
            "cc.461.00.02-lamina-22.png", [name for name, _data in images]
        )
        self.assertIn(
            '<figcaption class="sr-only">Página 22</figcaption>', html
        )

    @unittest.skipUnless((PDFS / "cc461.pdf").is_file(), "Se necesita cc461")
    def test_standalone_plate_document(self):
        doc = pymupdf.open(PDFS / "cc461.pdf")
        try:
            page = doc[21]
            info = detect_image_page(page)
            images = []
            html, images = image_page_html(
                page, info, "cc.461", title="Lámina: página 22",
                images_list=images,
            )
        finally:
            doc.close()

        self.assertIn('<h1 id="lamina-22" class="sr-only">', html)
        self.assertIn('src="image/cc.461-lamina-22.png"', html)
        self.assertIn("cc.461-lamina-22.png", [name for name, _data in images])


if __name__ == "__main__":
    unittest.main()
