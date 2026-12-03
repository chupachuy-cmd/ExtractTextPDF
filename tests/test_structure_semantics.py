"""Pruebas de semántica estructural (capítulos, front matter y bibliografía)."""

from __future__ import annotations

import unittest

from normalizer import (
    _chapter_body_semantic,
    _chapter_semantic,
    _is_bibliography_heading,
    _is_keywords_block,
    _render_block,
    _title_document,
    _wrap_bibliography,
)
from rules import (
    is_bibliography_heading_text,
    is_endmatter_title,
    is_frontmatter_title,
    is_known_matter_title,
)


class TestStructureSemantics(unittest.TestCase):
    def test_title_document_is_frontmatter_titlepage(self):
        html = _title_document(
            "Título",
            "title-page",
            '<h1 id="titulo-libro">Título</h1>',
            semantic="titlepage",
            detect_languages=False,
        )
        self.assertIn('data-epub-type="frontmatter"', html)
        self.assertIn('data-epub-type="titlepage"', html)

    def test_bibliography_becomes_list_with_semantics(self):
        frags = [
            '<h2 id="ref">Referencias</h2>\n',
            '<p class="referencia">Uno.</p>\n',
            '<p class="referencia">Dos.</p>\n',
        ]
        out = "".join(_wrap_bibliography(frags))
        self.assertIn('class="bibliografia" data-epub-type="bibliography" role="doc-bibliography"', out)
        self.assertIn('<ol class="bibliografia-lista">', out)
        self.assertEqual(out.count('data-epub-type="biblioentry"'), 2)
        self.assertNotIn('role="doc-biblioentry"', out)
        self.assertIn('<p class="referencia">Uno.</p>', out)

    def test_bibliography_fallback_without_role_when_structure_unknown(self):
        frags = [
            '<h2 id="ref">Referencias</h2>\n',
            "<p>Texto no reconocido.</p>\n",
        ]
        out = "".join(_wrap_bibliography(frags))
        self.assertIn('class="bibliografia" data-epub-type="bibliography"', out)
        self.assertNotIn('role="doc-bibliography"', out)
        self.assertNotIn("<ol", out)

    def test_bibliography_heading_is_always_h2(self):
        counters = {"h2": 2, "h3": 1, "h4": 0, "headings": []}
        for text in (
            "Referencias",
            "Bibliografía",
            "Referencias adicionales",
            "Fuentes consultadas",
        ):
            block = {
                "lines": [{"spans": [{"text": text, "size": 10.0,
                                      "font": "MyriadPro-Semibold"}]}],
                "bbox": (0, 0, 100, 20),
            }
            html = _render_block(
                block, "heading", {}, 12, "cap1", dict(counters)
            )[0]
            self.assertTrue(html.startswith("<h2"), text)
            self.assertNotIn("<h3", html)
            self.assertNotIn("<h4", html)

    def test_bibliography_heading_rule_homologa_fuentes(self):
        valid = (
            "Referencias",
            "Bibliografía",
            "Referencias bibliográficas",
            "Referencias adicionales",
            "Referencias:",
            "Referencias: estado del arte",
            "Referencias bibliográficas y documentales",
            "Referencias y bibliografía",
            "Referencias de la obra",
            "Referencias clave",
            "Obras citadas",
            "Works cited",
            "Fuentes",
            "Fuentes consultadas",
            "FUENTES DE INFORMACIÓN",
            "Fuentes documentales",
        )
        for text in valid:
            self.assertTrue(is_bibliography_heading_text(text), text)
            self.assertTrue(
                _is_bibliography_heading("<h2>%s</h2>\n" % text), text
            )

        invalid = (
            "Fuentes de datos",
            "Fuentes de variación genética",
            "Fuentes y técnicas de recolección de información",
            "Fuentes (2004) define el confort térmico",
            "Fuentes: Aguilar (2023, p. 34.)",
            "fuentes no reguladas, como pozos o manantiales",
            "fuentes renovables. Sin embargo, la forma",
            "Referencias científicas en pro de las alianzas",
            "Referencias cruzadas",
            "Referencias personales",
            "Referencias . . . . . . 499",
            "References . . . .",
        )
        for text in invalid:
            self.assertFalse(is_bibliography_heading_text(text), text)
            self.assertFalse(
                _is_bibliography_heading("<h2>%s</h2>\n" % text), text
            )

    def test_keywords_paragraph_gets_mt1_no_indent(self):
        for label in ("Palabras clave:", "Keywords:"):
            block = {
                "lines": [{"spans": [
                    {"text": label + " ", "size": 12.0, "font": "MinionPro-Bold"},
                    {"text": "café, salud, territorio.", "size": 12.0,
                     "font": "MinionPro-It"},
                ]}],
                "bbox": (0, 0, 100, 20),
            }
            self.assertTrue(_is_keywords_block(block))
            html = _render_block(block, "paragraph", {}, 12.0, "cap", None)[0]
            self.assertTrue(
                html.startswith('<p class="mt-1 no-indent">'), html
            )
            self.assertIn(label, html)

    def test_normal_paragraph_keeps_no_keywords_class(self):
        block = {
            "lines": [{"spans": [
                {"text": "Este es un párrafo normal.", "size": 12.0,
                 "font": "MinionPro-Regular"},
            ]}],
            "bbox": (0, 0, 100, 20),
        }
        self.assertFalse(_is_keywords_block(block))
        html = _render_block(block, "paragraph", {}, 12.0, "cap", None)[0]
        self.assertNotIn("mt-1", html)

    def test_chapter_semantic_detection(self):
        self.assertEqual(_chapter_semantic("PARTE I Fundamentos"), "part")
        self.assertEqual(_chapter_semantic("Glosario"), "glossary")
        self.assertEqual(_chapter_semantic("Índice analítico"), "index")
        self.assertEqual(_chapter_semantic("Índice"), "toc")
        self.assertEqual(_chapter_semantic("Sobre los autores"), "contributors")
        self.assertEqual(_chapter_semantic("Conclusiones generales"), "conclusion")
        self.assertEqual(_chapter_semantic("Introducción"), "introduction")
        self.assertEqual(_chapter_semantic("8. Producto territorial"), "chapter")
        self.assertEqual(_chapter_semantic("Agradecimientos"), "acknowledgments")
        self.assertEqual(_chapter_semantic("Agradecimiento"), "acknowledgments")
        self.assertEqual(_chapter_semantic("Reconocimientos"), "acknowledgments")
        self.assertEqual(_chapter_semantic("Comité editorial IV"), "other-credits")
        self.assertEqual(_chapter_semantic("Directorio del CETYS"), "other-credits")
        self.assertEqual(_chapter_semantic("Colofón"), "colophon")
        self.assertEqual(_chapter_semantic("Presentación"), "preface")

    def test_known_matter_titles(self):
        self.assertTrue(is_frontmatter_title("Agradecimientos"))
        self.assertTrue(is_frontmatter_title("Comité editorial IV: Ciencias Sociales"))
        self.assertTrue(is_frontmatter_title("Presentación"))
        self.assertTrue(is_frontmatter_title("Créditos"))
        self.assertTrue(is_frontmatter_title("Dedicatoria"))
        self.assertFalse(is_frontmatter_title("La presentación de resultados fue…"))
        self.assertTrue(is_endmatter_title("Glosario de la teoría administrativa"))
        self.assertTrue(is_endmatter_title("Anexo 1. Caso Fray Junípero"))
        self.assertTrue(is_endmatter_title("Epílogo"))
        self.assertFalse(is_endmatter_title("5. Análisis de resultados"))
        self.assertTrue(is_known_matter_title("Agradecimientos"))

    def test_chapter_body_partition(self):
        self.assertEqual(_chapter_body_semantic("introduction", "Introducción"), "frontmatter")
        self.assertEqual(_chapter_body_semantic("prologue", "Prólogo"), "frontmatter")
        self.assertEqual(_chapter_body_semantic("appendix", "Anexos"), "backmatter")
        self.assertEqual(_chapter_body_semantic("contributors", "Sobre los autores"), "backmatter")
        self.assertEqual(_chapter_body_semantic("other-credits", "Comité editorial"), "frontmatter")
        self.assertEqual(_chapter_body_semantic("chapter", "Referencias"), "backmatter")
        self.assertEqual(_chapter_body_semantic("chapter", "1. La historia"), "bodymatter")


if __name__ == "__main__":
    unittest.main()
