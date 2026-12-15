"""Pruebas del piloto LaTeX → MathML y de la detección."""

from __future__ import annotations

import unittest
from pathlib import Path

from latex_mathml import latex_to_mathml
from math_detect import detect
from mathml_builder import math_block_html, math_inline_html

ROOT = Path(__file__).resolve().parent.parent


class TestLatexMathML(unittest.TestCase):
    def test_inline_mathml_has_alttext_and_annotation(self):
        mathml, issues = latex_to_mathml(
            r"A \cup B = \{x \mid x \in A \text{ o } x \in B\}",
            display="inline",
            alttext="A unión B",
        )
        self.assertEqual(issues, [])
        self.assertIn('display="inline"', mathml)
        self.assertIn('alttext="A unión B"', mathml)
        self.assertIn('encoding="application/x-tex"', mathml)
        self.assertIn("∪", mathml)

    def test_block_mathml(self):
        mathml, issues = latex_to_mathml(r"S_n = \frac{n(n+1)}{2}", display="display")
        self.assertEqual(issues, [])
        self.assertIn('display="block"', mathml)
        self.assertIn("<mfrac>", mathml)

    def test_overline_uses_menclose(self):
        mathml, issues = latex_to_mathml(r"\overline{x \cdot y \cdot z}", display="block")
        self.assertEqual(issues, [])
        self.assertIn('<menclose notation="top">', mathml)
        self.assertNotIn("<mover", mathml)

    def test_double_overline_is_nested(self):
        mathml, issues = latex_to_mathml(r"\overline{\overline{x}} = x", display="block")
        self.assertEqual(issues, [])
        self.assertEqual(mathml.count('notation="top"'), 2)

    def test_block_wrapper_scrollable(self):
        html = math_block_html("<math/>", scrollable=True, label="Fórmula desplegada")
        self.assertIn('tabindex="0"', html)
        self.assertIn('aria-label="Fórmula desplegada"', html)

    def test_inline_wrapper_formula_id(self):
        html = math_inline_html("<math/>", "cc440-p046-i01")
        self.assertIn('data-formula-id="cc440-p046-i01"', html)


class TestMathDetect(unittest.TestCase):
    @unittest.skipUnless((ROOT / "ccpdfs" / "cc440.pdf").exists(), "Falta cc440.pdf")
    def test_detect_sets_formula(self):
        data = detect(ROOT / "ccpdfs" / "cc440.pdf", range(46, 47), min_confidence=0.45)
        texts = " ".join(item["text_normalized"] for item in data["candidates"])
        self.assertIn("A ∪ B", texts)
        self.assertGreaterEqual(data["count"], 3)


if __name__ == "__main__":
    unittest.main()
