"""Pruebas de enlaces externos: target=_blank en <a href="https://…">."""

from __future__ import annotations

import unittest

from epub_builder import convert_html_to_xhtml
from rules import external_links_new_tab


class TestExternalLinks(unittest.TestCase):
    def test_https_gets_target_and_rel(self):
        out = external_links_new_tab('<a href="https://doi.org/10.1/x">DOI</a>')
        self.assertIn('target="_blank"', out)
        self.assertIn('rel="noopener noreferrer"', out)

    def test_http_is_not_modified(self):
        html = '<a href="http://example.com">x</a>'
        self.assertEqual(external_links_new_tab(html), html)

    def test_internal_and_mailto_are_not_modified(self):
        for html in (
            '<a href="#nota-1">nota</a>',
            '<a href="mailto:a@b.c">correo</a>',
        ):
            self.assertEqual(external_links_new_tab(html), html)

    def test_existing_target_is_replaced(self):
        out = external_links_new_tab('<a href="https://x" target="_self">x</a>')
        self.assertIn('target="_blank"', out)
        self.assertNotIn('target="_self"', out)

    def test_existing_rel_keeps_other_tokens(self):
        out = external_links_new_tab('<a href="https://x" rel="nofollow">x</a>')
        self.assertIn("nofollow", out)
        self.assertIn("noopener", out)
        self.assertIn("noreferrer", out)

    def test_epub_conversion_preserves_target(self):
        html = (
            '<html lang="es"><head><title>x</title></head><body><main>'
            '<p><a href="https://x">x</a></p>'
            "</main></body></html>"
        )
        out, _issues = convert_html_to_xhtml(html)
        self.assertIn('target="_blank"', out)
        self.assertIn('rel="noopener noreferrer"', out)


if __name__ == "__main__":
    unittest.main()
