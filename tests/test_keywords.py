"""Pruebas de palabras clave: el párrafo no debe partirse en varios <p>."""

from __future__ import annotations

import unittest

from normalizer import _html_plain, _merge_keyword_paragraphs


KW = '<p class="mt-1 no-indent"><strong>Palabras clave:</strong><em> %s</em></p>\n'
PB = (
    '<span data-epub-type="pagebreak" role="doc-pagebreak" '
    'aria-label="Página 50" id="pag-cap-50" title="50"></span>'
)


class TestKeywordParagraphs(unittest.TestCase):
    def test_split_after_comma_is_joined(self):
        frags = [
            KW % "Régimen Simplificado de Confianza (RESICO), arrendamiento, ",
            "<p><em>personas físicas, carga tributaria, impuesto sobre la renta.</em></p>\n",
        ]
        out = "".join(_merge_keyword_paragraphs(frags))
        plain = _html_plain(out)
        self.assertEqual(out.count("<p"), 1)
        self.assertIn("arrendamiento, personas físicas", plain)
        self.assertIn("impuesto sobre la renta.", plain)

    def test_split_word_across_page_is_joined(self):
        frags = [
            KW % "gases de efecto invernadero, sustentabilidad, sistema agro-",
            PB,
            "<p><em>forestal.</em></p>\n",
        ]
        out = "".join(_merge_keyword_paragraphs(frags))
        plain = _html_plain(out)
        self.assertEqual(out.count("<p"), 1)
        self.assertIn("sistema agroforestal.", plain)
        self.assertNotIn("agro-", plain)
        self.assertIn("Página 50", out)

    def test_complete_keywords_do_not_absorb_next_paragraph(self):
        frags = [
            KW % "historia, caficultura, cafetales.",
            "<p>La caficultura en Nayarit inició entre principios del siglo xix.</p>\n",
        ]
        out = _merge_keyword_paragraphs(frags)
        self.assertEqual(out, frags)

    def test_class_order_does_not_matter(self):
        frags = [
            '<p class="no-indent mt-1"><strong>Palabras clave:</strong> <em>uno, dos</em></p>\n',
            "<p><em>, tres.</em></p>\n",
        ]
        out = "".join(_merge_keyword_paragraphs(frags))
        self.assertEqual(out.count("<p"), 1)


if __name__ == "__main__":
    unittest.main()
