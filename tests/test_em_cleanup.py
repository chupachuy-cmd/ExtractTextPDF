"""Pruebas de eliminación de cursivas redundantes (<em> consecutivas)."""

from __future__ import annotations

import unittest

from epub_builder import convert_html_to_xhtml
from rules import merge_adjacent_em


class TestMergeAdjacentEm(unittest.TestCase):
    def test_without_separator(self):
        self.assertEqual(
            merge_adjacent_em("<p><em>hash</em><em>tags</em></p>"),
            "<p><em>hashtags</em></p>",
        )

    def test_with_space(self):
        self.assertEqual(
            merge_adjacent_em("<p><em>et </em> <em>al.</em></p>"),
            "<p><em>et  al.</em></p>",
        )

    def test_comma_and_space(self):
        self.assertEqual(
            merge_adjacent_em("<p><em>uno</em>, <em>dos</em></p>"),
            "<p><em>uno, dos</em></p>",
        )

    def test_space_and_comma(self):
        self.assertEqual(
            merge_adjacent_em("<p><em>uno</em> ,<em>dos</em></p>"),
            "<p><em>uno ,dos</em></p>",
        )

    def test_chain_of_fragments(self):
        self.assertEqual(
            merge_adjacent_em(
                "<p><em>Coffe ara</em><em>bica</em> <em>L.</em></p>"
            ),
            "<p><em>Coffe arabica L.</em></p>",
        )

    def test_text_between_italics_is_not_merged(self):
        html = "<p><em>uno</em> texto <em>dos</em></p>"
        self.assertEqual(merge_adjacent_em(html), html)

    def test_empty_em_is_unwrapped(self):
        self.assertEqual(merge_adjacent_em("<p>a<em></em>b</p>"), "<p>ab</p>")
        self.assertEqual(merge_adjacent_em("<p>a<em> </em>b</p>"), "<p>a b</p>")


class TestCleanupOnEpubConversion(unittest.TestCase):
    def test_legacy_html_is_cleaned(self):
        html = (
            '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            "<title>Prueba</title></head><body><main><article><h1>Capítulo</h1>"
            "<p><em>et </em> <em>al.</em></p>"
            "</article></main></body></html>"
        )
        xhtml, _issues = convert_html_to_xhtml(html, tag_languages=False)
        self.assertIn("<em>et  al.</em>", xhtml)
        self.assertNotIn("</em> <em>", xhtml)


if __name__ == "__main__":
    unittest.main()
