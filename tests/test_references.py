"""Pruebas de segmentación de bibliografía y reparación de URLs."""

from __future__ import annotations

import unittest

from normalizer import (
    _join_broken_url_fragments,
    _repair_split_url_links,
    _split_reference_html,
)


class TestReferenceSplitting(unittest.TestCase):
    def test_split_after_url(self):
        inner = (
            "Ferreyra, N. (2012). El suicidio. Letra Viva. "
            "Freud, S. (1895/1999). Proyecto de psicología. Amorrortu."
        )
        parts = _split_reference_html(inner)
        self.assertEqual(len(parts), 2)
        self.assertIn("Freud, S. (1895/1999)", parts[1])

    def test_split_institution_with_acronym(self):
        inner = (
            "Procuraduría de la Defensa del Contribuyente. (2022). Manual. "
            "https://archivos.juridicas.unam.mx/3.pdf "
            "Secretaría de Hacienda y Crédito Público (SHCP). (2022). "
            "Régimen simplificado de confianza."
        )
        parts = _split_reference_html(inner)
        self.assertEqual(len(parts), 2)
        self.assertIn("Secretaría de Hacienda", parts[1])

    def test_title_is_not_split_from_its_author(self):
        inner = (
            "Barthes, R. (1957). Mythologies. Seuil. "
            "Baudrillard, J. (1970). La sociedad de consumo."
        )
        parts = _split_reference_html(inner)
        self.assertEqual(len(parts), 2)
        self.assertIn("Mythologies. Seuil.", parts[0])

    def test_publisher_is_not_split_from_its_author(self):
        inner = (
            "Kagan, S. (1994). Cooperative learning. Kagan Cooperative Learning. "
            "Ríos Castillo, A. C. (2019). La importancia de la reflexión."
        )
        parts = _split_reference_html(inner)
        self.assertEqual(len(parts), 2)
        self.assertIn("Kagan Cooperative Learning.", parts[0])

    def test_dash_author_is_separate_reference(self):
        inner = (
            "Foucault, M. (1972). The Archaeology of Knowledge. Pantheon. "
            "—. (1978). Microfísica del poder. La Piqueta."
        )
        parts = _split_reference_html(inner)
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[1].startswith("—."))

    def test_conjunction_keeps_next_author_in_same_reference(self):
        inner = (
            "Chung, H. y. Lippe, T. (2020). Flexible working: Introduction. "
            "Social Indicators Research, 365-381."
        )
        self.assertEqual(len(_split_reference_html(inner)), 1)


class TestUrlRepair(unittest.TestCase):
    def test_join_url_broken_by_space(self):
        html = "https://doi.org/10.1212/ WNL.0000000000209201 Zhu, Y."
        self.assertIn(
            "https://doi.org/10.1212/WNL.0000000000209201",
            _join_broken_url_fragments(html),
        )

    def test_repair_split_link(self):
        html = (
            'https://doi.org/10.1212/ '
            '<a href="https://doi.org/10.1212/">https://doi.org/10.1212/</a> '
            "WNL.0000000000209201"
        )
        repaired = _repair_split_url_links(html)
        self.assertIn(
            '<a href="https://doi.org/10.1212/WNL.0000000000209201">'
            "https://doi.org/10.1212/WNL.0000000000209201</a>",
            repaired,
        )


if __name__ == "__main__":
    unittest.main()
