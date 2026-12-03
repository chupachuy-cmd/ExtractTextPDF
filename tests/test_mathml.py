"""Pruebas de extracción y saneamiento MathML."""

from __future__ import annotations

import unittest
from pathlib import Path

import pymupdf
from lxml import etree

from mathml_builder import (
    MATHML_NS,
    math_block_html,
    math_inline_html,
    sanitize_mathml,
    strip_equation_number,
)
from pdf_math_extract import extract_math_formulas

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "301.-PDF-Fisica-de-reactores-nucleares.pdf"


class TestMathML(unittest.TestCase):
    def test_sanitize_mathml(self):
        source = (
            '<math display="block" mathcolor="#000000">'
            '<maligngroup/><msup><mi>x</mi><mn>2</mn></msup>'
            '<malignmark/></math>'
        )
        cleaned, issues = sanitize_mathml(source)
        self.assertIsNotNone(cleaned)
        root = etree.fromstring(cleaned.encode("utf-8"))
        self.assertEqual(root.tag, "{%s}math" % MATHML_NS)
        self.assertNotIn("mathcolor", cleaned)
        self.assertNotIn("maligngroup", cleaned)
        self.assertTrue(issues)

    def test_math_layout_markup(self):
        block = math_block_html(
            '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block">'
            "<mi>x</mi></math>",
            number="1.1",
            eq_id="eq-1-1",
        )
        self.assertIn('class="math-block has-number"', block)
        self.assertIn('id="eq-1-1"', block)
        self.assertIn('role="group"', block)
        self.assertNotIn('tabindex="0"', block)
        self.assertIn('aria-label="Ecuación (1.1)"', block)
        self.assertIn('<span class="eq-number">(1.1)</span>', block)

        inline = math_inline_html(
            '<math xmlns="http://www.w3.org/1998/Math/MathML" display="inline">'
            "<mi>E</mi></math>"
        )
        self.assertIn('class="math-inline"', inline)
        self.assertNotIn("math-block", inline)

    def test_math_layout_styles(self):
        css = (ROOT / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".math-inline", css)
        self.assertIn("display: inline math", css)
        self.assertIn(".math-block", css)
        self.assertIn("display: inline math", css)
        self.assertIn("text-align: center", css)
        self.assertIn("position: absolute", css)

    def test_strip_duplicate_equation_number(self):
        source = (
            '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block">'
            "<mi>x</mi><mo>=</mo><mn>1</mn>"
            '<mo fence="false">(</mo><mn>1</mn><mo>.</mo><mn>2</mn>'
            '<mo fence="false">)</mo></math>'
        )
        cleaned = strip_equation_number(source, "1.2")
        self.assertNotIn("(1.2)", "".join(etree.fromstring(cleaned.encode()).itertext()))
        self.assertIn("x", "".join(etree.fromstring(cleaned.encode()).itertext()))

    def test_strip_nested_equation_number(self):
        source = (
            '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block">'
            '<mi>p</mi><mo>=</mo><mrow><mi>exp</mi><mrow><mo>(</mo><mn>9</mn>'
            '<mo>.</mo><mn>58</mn><mo>)</mo></mrow></mrow></math>'
        )
        cleaned = strip_equation_number(source, "9.58")
        self.assertNotIn("9.58", "".join(etree.fromstring(cleaned.encode()).itertext()))
        self.assertIn("exp", "".join(etree.fromstring(cleaned.encode()).itertext()))

    @unittest.skipUnless(SOURCE.is_file(), "Se necesita la muestra 301")
    def test_extract_301_formulas(self):
        doc = pymupdf.open(SOURCE)
        try:
            formulas = extract_math_formulas(doc)
        finally:
            doc.close()
        self.assertGreater(len(formulas), 2500)
        self.assertGreater(sum(1 for f in formulas if f["mathml"]), 2400)
        self.assertGreater(sum(1 for f in formulas if f["is_display"]), 100)
        self.assertTrue(any(f["page"] == 16 and f["is_display"] for f in formulas))

    @unittest.skipUnless(SOURCE.is_file(), "Se necesita la muestra 301")
    def test_render_page_with_mathml(self):
        from normalizer import render_page

        doc = pymupdf.open(SOURCE)
        try:
            formulas = extract_math_formulas(doc)
            page_formulas = [f for f in formulas if f["page"] == 16]
            frags, _pending = render_page(
                doc[15],
                {},
                None,
                None,
                None,
                [],
                [0],
                "test",
                {"h2": 0, "h3": 0, "h4": 0, "headings": []},
                [False],
                page_formulas,
            )
        finally:
            doc.close()
        self.assertTrue(any("<math" in fragment for fragment in frags))
        self.assertTrue(any('id="eq-test-1.1"' in fragment for fragment in frags))
