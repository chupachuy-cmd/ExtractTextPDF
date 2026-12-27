"""Compatibilidad de los módulos extraídos de normalizer."""

from __future__ import annotations

import unittest

import normalizer
import normalizer_alt
import normalizer_citations
import normalizer_document
import normalizer_frontmatter
import normalizer_images
import normalizer_math
import normalizer_render
import normalizer_sc
import normalizer_tables


class TestNormalizerSplit(unittest.TestCase):
    def test_reexports_stay_available_from_normalizer(self):
        pairs = [
            ("_escape", normalizer_math),
            ("_block_text", normalizer_math),
            ("_detect_triple_bonds", normalizer_math),
            ("_inject_triple_bonds", normalizer_math),
            ("_approved_display_math_blocks", normalizer_math),
            ("_native_math_formula_blocks", normalizer_math),
            ("_apply_inline_math_fragments", normalizer_math),
            ("_block_mode_size", normalizer_math),
            ("_line_mode_size", normalizer_math),
            ("_build_alt_text", normalizer_alt),
            ("_build_aria_description", normalizer_alt),
            ("_clean_alt_text", normalizer_alt),
            ("_find_alt_context", normalizer_alt),
            ("_is_citation_text", normalizer_citations),
            ("_citation_author", normalizer_citations),
            ("_split_inline_citations", normalizer_citations),
            ("_mark_citations", normalizer_citations),
            ("_render_citation", normalizer_citations),
            ("_is_reference_block", normalizer_citations),
            ("_split_reference_html", normalizer_citations),
            ("_render_references", normalizer_citations),
            ("is_bold", normalizer_math),
            ("is_italic", normalizer_math),
            ("_wrap_siglo_romans", normalizer_math),
            ("_wrap_subsup_unicode", normalizer_math),
            ("_text_in_rect", normalizer_tables),
            ("_text_in_rect_lines", normalizer_tables),
            ("_table_rulings", normalizer_tables),
            ("_external_table_header", normalizer_tables),
            ("_render_ruled_table", normalizer_tables),
            ("_render_table", normalizer_tables),
            ("_render_block_inner", normalizer_images),
            ("cover_image", normalizer_images),
            ("detect_image_page", normalizer_images),
            ("image_page_html", normalizer_images),
            ("_detect_figures", normalizer_images),
            ("_render_figure", normalizer_images),
            ("_title_page_lines", normalizer_frontmatter),
            ("_title_norm", normalizer_frontmatter),
            ("_title_split", normalizer_frontmatter),
            ("_title_document", normalizer_frontmatter),
            ("find_title2_page", normalizer_frontmatter),
            ("section_html", normalizer_frontmatter),
            ("title_html", normalizer_frontmatter),
            ("title2_html", normalizer_frontmatter),
            ("legales_html", normalizer_frontmatter),
            ("disclaimer_html", normalizer_frontmatter),
            ("render_page", normalizer_document),
            ("chapter_html", normalizer_document),
            ("_chapter_semantic", normalizer_document),
            ("_chapter_body_semantic", normalizer_document),
            ("_semantic_html_attrs", normalizer_math),
            ("_attr_escape", normalizer_math),
            ("_render_inline", normalizer_render),
            ("_render_paragraph", normalizer_render),
            ("_render_heading", normalizer_render),
            ("_render_list", normalizer_render),
            ("_block_kind", normalizer_render),
            ("_merge_blocks", normalizer_render),
            ("_reflow_lists", normalizer_render),
            ("clear_sc_cache", normalizer_sc),
            ("_page_sc_bboxes", normalizer_sc),
        ]
        for name, source in pairs:
            with self.subTest(name=name):
                self.assertIs(getattr(normalizer, name), getattr(source, name))

    def test_alt_text_helpers_work_from_extracted_module(self):
        alt, source = normalizer_alt._build_alt_text(
            "Figura 2. Mapa de la región.",
            "",
            "",
            "figura",
            7,
            policy="always",
        )
        self.assertEqual(source, "caption")
        self.assertIn("Mapa de la región", alt)

    def test_math_line_helpers_work_from_extracted_module(self):
        line = {"spans": [{"text": "x + 1", "font": "CambriaMath"}]}
        self.assertEqual(normalizer_math._line_text(line), "x + 1")
        self.assertTrue(normalizer_math._is_formula_line(line))

    def test_table_helpers_work_from_extracted_module(self):
        spans = [
            {
                "text": "Celda",
                "bbox": (12, 12, 42, 24),
                "font": "MinionPro-Semibold",
                "flags": 0,
            }
        ]
        self.assertEqual(
            normalizer_tables._text_in_rect(spans, (10, 10, 50, 30)),
            "Celda",
        )
        self.assertTrue(
            normalizer_tables._rect_has_bold(spans, (10, 10, 50, 30))
        )

    def test_frontmatter_helpers_work_from_extracted_module(self):
        self.assertEqual(
            normalizer_frontmatter._title_norm("Título Árbol"),
            "tituloarbol",
        )
        lines = [
            {"text": "Título", "size": 20.0, "x": 0, "y": 0},
            {"text": "Subtítulo", "size": 12.0, "x": 0, "y": 30},
        ]
        main, sub = normalizer_frontmatter._title_split(lines)
        self.assertEqual([line["text"] for line in main], ["Título"])
        self.assertEqual([line["text"] for line in sub], ["Subtítulo"])

    def test_image_helpers_work_from_extracted_module(self):
        self.assertTrue(normalizer_images._page_number_text("12"))
        self.assertFalse(normalizer_images._page_number_text("Capítulo 12"))
        self.assertTrue(
            normalizer_images._looks_like_running_header("A B C D")
        )

    def test_citation_helpers_work_from_extracted_module(self):
        self.assertTrue(
            normalizer_citations._is_citation_text(
                "“Una cita suficientemente larga para superar el mínimo de caracteres exigido.”"
            )
        )
        self.assertEqual(
            normalizer_citations._citation_author("(Allende, 1970)"),
            "(Allende, 1970)",
        )
        self.assertEqual(
            normalizer_citations._split_reference_html(
                "Ferreyra, N. (2012). El suicidio. Letra Viva. "
                "Freud, S. (1895/1999). Proyecto de psicología. Amorrortu."
            ),
            [
                "Ferreyra, N. (2012). El suicidio. Letra Viva.",
                "Freud, S. (1895/1999). Proyecto de psicología. Amorrortu.",
            ],
        )


if __name__ == "__main__":
    unittest.main()
