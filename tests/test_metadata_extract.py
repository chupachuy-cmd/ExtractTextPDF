"""Pruebas de detección de página de legales y metadatos editoriales."""

from __future__ import annotations

import unittest

from metadata_extract import (
    DEFAULT_LEGAL_PAGE,
    detect_legal_page,
    parse_legales_metadata,
)


LEGAL_PAGE_TEXT = """\
La titularidad de los derechos patrimoniales y morales de esta obra pertenece
a los coordinadores. Su uso se rige por una licencia Creative Commons
BY-NC-ND 4.0 Internacional.
Primera edición en Ediciones Comunicación Científica, 2026
ISBN: 978-968-9774-03-7
DOI: 10.52501/cc.448
Esta obra fue dictaminada mediante el sistema de pares ciegos externos.
Café de Nayarit : sostenibilidad, biodiversidad y patrimonio socioeconómico /
coordinadores Susana María Lorena Marceleño Flores, Oyolsi Nájera González,
Areli Nájera González. — Ciudad de México : Comunicación Científica, 2026.
(Colección Ciencia e Investigación).
"""

OTHER_PAGE = "Contenido normal de un capítulo sin datos editoriales."


class TestLegalPageDetection(unittest.TestCase):
    def _pages(self, legal_page: int, total: int = 20) -> list[str]:
        pages = [OTHER_PAGE for _ in range(total)]
        pages[legal_page - 1] = LEGAL_PAGE_TEXT
        return pages

    def test_prefers_visible_page_6(self):
        result = detect_legal_page(self._pages(6))
        self.assertEqual(result["page_number"], 6)
        self.assertEqual(result["source"], "default_page_6")
        self.assertGreaterEqual(result["score"], 3)

    def test_finds_moved_legal_page_automatically(self):
        result = detect_legal_page(self._pages(8))
        self.assertEqual(result["page_number"], 8)
        self.assertEqual(result["source"], "auto_search")
        self.assertEqual(result["warnings"], [])

    def test_manual_page_override_and_warning(self):
        result = detect_legal_page(self._pages(8), manual_page=8)
        self.assertEqual(result["page_number"], 8)
        self.assertEqual(result["source"], "manual")
        self.assertEqual(result["warnings"], [])

        bad = detect_legal_page(self._pages(8), manual_page=5)
        self.assertEqual(bad["page_number"], 5)
        self.assertEqual(bad["source"], "manual")
        self.assertTrue(any("no parece una página de legales" in w for w in bad["warnings"]))

    def test_page_out_of_range(self):
        result = detect_legal_page(self._pages(6), manual_page=99)
        self.assertIsNone(result["page_number"])
        self.assertTrue(any("fuera de rango" in w for w in result["warnings"]))

    def test_no_legal_page_found(self):
        pages = [OTHER_PAGE for _ in range(20)]
        result = detect_legal_page(pages)
        self.assertIsNone(result["page_number"])
        self.assertIsNone(result["source"])
        self.assertTrue(any("No se detectó" in w for w in result["warnings"]))

    def test_total_pages_allows_partial_texts(self):
        result = detect_legal_page(self._pages(6)[:12], total_pages=200)
        self.assertEqual(result["page_number"], 6)
        self.assertEqual(DEFAULT_LEGAL_PAGE, 6)


class TestLegalMetadataParsing(unittest.TestCase):
    def test_ficha_with_role_before_authors(self):
        meta = parse_legales_metadata(LEGAL_PAGE_TEXT)
        self.assertEqual(meta["title"], "Café de Nayarit")
        self.assertEqual(
            meta["subtitle"],
            "sostenibilidad, biodiversidad y patrimonio socioeconómico",
        )
        self.assertEqual(meta["role"], "coordinadores")
        self.assertEqual(
            meta["creators"],
            [
                "Susana María Lorena Marceleño Flores",
                "Oyolsi Nájera González",
                "Areli Nájera González",
            ],
        )
        self.assertEqual(meta["publisher"], "Ediciones Comunicación Científica")
        self.assertEqual(meta["collection"], "Ciencia e Investigación")
        self.assertEqual(meta["date"], "2026")
        self.assertEqual(meta["doi"], "10.52501/cc.448")
        self.assertEqual(meta["isbn"], "978-968-9774-03-7")
        self.assertEqual(meta["rights"], "CC BY-NC-ND 4.0")

    def test_role_after_authors_and_soft_hyphen(self):
        text = (
            "ISBN 978-968-9803-20-1\nDOI 10.52501/cc.401\n"
            "Problemáticas urbanas y sociales en ciudades mexicanas : Un "
            "acercamiento a su con\xad\nfiguración urbana / José Juan Méndez "
            "Ramírez (coordinador). — Ciudad de México : Comunicación "
            "Científica, 2026. (Colección Ciencia e Investigación).\n"
        )
        meta = parse_legales_metadata(text)
        self.assertEqual(
            meta["title"], "Problemáticas urbanas y sociales en ciudades mexicanas"
        )
        self.assertEqual(
            meta["subtitle"],
            "Un acercamiento a su configuración urbana",
        )
        self.assertEqual(meta["role"], "coordinador")
        self.assertEqual(meta["creators"], ["José Juan Méndez Ramírez"])

    def test_multiple_isbns_prefers_electronic(self):
        text = (
            "ISBN UG: 978-607-580-274-9 (impreso) ; 978-607-580-273-2 (electrónico)\n"
            "ISBN CC: 978-968-9803-44-7 (impreso) ; 978-968-9803-43-0 (electrónico)\n"
            "DOI: 10.52501/cc.452\n"
        )
        meta = parse_legales_metadata(text)
        self.assertEqual(len(meta["isbns"]), 4)
        self.assertEqual(meta["isbn"], "978-607-580-273-2")

    def test_doi_typo_is_fixed(self):
        meta = parse_legales_metadata("DOI: 1052501/cc.448\nISBN: 978-968-9774-03-7")
        self.assertEqual(meta["doi"], "10.52501/cc.448")

    def test_leading_author_heading_in_ficha(self):
        text = (
            "Ortega Martínez, María Cristina, Estudios sobre la idea de muerte "
            "y los suicidios : De las psicologías al psicoanálisis / María "
            "Cristina Ortega Martínez. — Ciudad de México : Comunicación "
            "Científica, 2026. (Colección Ciencia e Investigación).\n"
        )
        meta = parse_legales_metadata(text)
        self.assertEqual(meta["title"], "Estudios sobre la idea de muerte y los suicidios")
        self.assertEqual(meta["subtitle"], "De las psicologías al psicoanálisis")
        self.assertEqual(meta["creators"], ["María Cristina Ortega Martínez"])


if __name__ == "__main__":
    unittest.main()
