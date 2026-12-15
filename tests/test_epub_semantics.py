"""Pruebas de la tabla central de semántica EPUB 3."""

from __future__ import annotations

import unittest

from epub_semantics import (
    SEMANTICS,
    allowed_terms,
    deprecated_terms,
    elements_for,
    get_semantic,
    is_deprecated,
    replacement_for,
    requires_name,
    role_for,
    semantic_attrs,
    validate_semantic,
)


class TestEpubSemantics(unittest.TestCase):
    def test_current_allowlist_terms_are_present(self):
        expected = {
            "afterword", "appendix", "backlink", "bibliography", "bodymatter",
            "chapter", "colophon", "conclusion", "contributors", "copyright-page",
            "cover", "dedication", "endnotes", "epigraph", "footnote",
            "frontmatter", "glossary", "halftitlepage", "imprint", "index",
            "introduction", "landmarks", "loi", "lot", "noteref", "page-list",
            "pagebreak", "part", "preface", "rearnotes", "toc", "titlepage",
        }
        self.assertTrue(expected.issubset(allowed_terms()))

    def test_pagebreak_mapping(self):
        self.assertEqual(role_for("pagebreak", "span"), "doc-pagebreak")
        self.assertTrue(requires_name("pagebreak"))
        self.assertEqual(elements_for("pagebreak", "html"), frozenset({"span", "div"}))
        self.assertEqual(elements_for("pagebreak", "xhtml"), frozenset({"span", "div"}))

    def test_chapter_mapping(self):
        self.assertEqual(role_for("chapter", "section"), "doc-chapter")
        self.assertIsNone(role_for("chapter", "body"))
        self.assertEqual(semantic_attrs("chapter", "section", "html"), {
            "data-epub-type": "chapter",
            "role": "doc-chapter",
        })
        self.assertEqual(semantic_attrs("chapter", "section", "xhtml"), {
            "epub:type": "chapter",
            "role": "doc-chapter",
        })

    def test_cover_role_only_on_cover_image(self):
        self.assertEqual(role_for("cover", "img"), "doc-cover")
        self.assertIsNone(role_for("cover", "section"))

    def test_wrong_element_is_reported(self):
        self.assertTrue(validate_semantic("pagebreak", "p", "html"))
        self.assertFalse(validate_semantic("pagebreak", "span", "html"))
        self.assertTrue(validate_semantic("noteref", "span", "xhtml"))

    def test_unknown_term_is_reported(self):
        self.assertTrue(validate_semantic("no-existe", "section", "html"))

    def test_terms_with_role_have_role_elements(self):
        for term, semantic in SEMANTICS.items():
            if semantic.role:
                self.assertTrue(
                    semantic.role_elements,
                    "%s tiene role pero no role_elements" % term,
                )

    def test_requires_name_is_boolean(self):
        self.assertTrue(requires_name("noteref"))
        self.assertTrue(requires_name("backlink"))
        self.assertFalse(requires_name("chapter"))

    def test_semantic_attrs_rejects_wrong_element(self):
        with self.assertRaises(ValueError):
            semantic_attrs("pagebreak", "p", "html")

    def test_deprecated_notes_terms(self):
        self.assertTrue(is_deprecated("rearnotes"))
        self.assertTrue(is_deprecated("endnote"))
        self.assertEqual(replacement_for("rearnotes"), "endnotes")
        self.assertEqual(replacement_for("endnote"), "endnotes")
        self.assertIn("rearnotes", deprecated_terms())
        self.assertIn("endnote", deprecated_terms())
        self.assertTrue(any("deprecado" in p for p in validate_semantic("rearnotes", "section", "html")))
        self.assertFalse(validate_semantic("endnotes", "section", "html"))

    def test_semantic_attrs_rejects_deprecated_term(self):
        with self.assertRaises(ValueError):
            semantic_attrs("rearnotes", "section", "html")


if __name__ == "__main__":
    unittest.main()
